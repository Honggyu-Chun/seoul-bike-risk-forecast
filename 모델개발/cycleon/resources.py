"""Conservative launch gates and Windows child-process memory measurements."""
from __future__ import annotations

import ctypes
import math
import os
from pathlib import Path


def linux_memory_snapshot(text):
    fields={}
    for line in text.splitlines():
        key,_,value=line.partition(':')
        parts=value.split()
        if parts and parts[0].isdigit():fields[key]=int(parts[0])*1024
    required=('MemTotal','MemAvailable','CommitLimit','Committed_AS')
    if any(key not in fields for key in required):raise ValueError('Incomplete Linux memory accounting')
    return {'available_physical_GiB':fields['MemAvailable']/2**30,
        'available_commit_GiB':max(0,fields['CommitLimit']-fields['Committed_AS'])/2**30,
        'total_physical_GiB':fields['MemTotal']/2**30,'total_commit_GiB':fields['CommitLimit']/2**30,
        'memory_accounting':'Linux MemAvailable and conservative kernel CommitLimit minus Committed_AS'}


def system_memory():
    if os.name!='nt':return linux_memory_snapshot(Path('/proc/meminfo').read_text())
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in (
            "total_phys", "avail_phys", "total_commit", "avail_commit", "total_virtual", "avail_virtual", "extended")]
    status = MemoryStatus(); status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise ctypes.WinError()
    return {"available_physical_GiB": status.avail_phys / 2**30, "available_commit_GiB": status.avail_commit / 2**30,
            "total_physical_GiB": status.total_phys / 2**30, "total_commit_GiB": status.total_commit / 2**30}


def fit_requirements(learner, rows, width):
    if learner not in ("lightgbm", "catboost") or rows <= 0 or width <= 0:
        raise ValueError("Invalid resource estimate")
    # A 41.6M-row CatBoost inner fit previously consumed 9.34 GiB. The later
    # 48.5M-row T h1 full refit hit bad allocation after system commit headroom
    # fell from 15.06 GiB to 0.38 GiB (14.68 GiB total-system consumption).
    # Use that observed lower bound plus 2 GiB reserve; it is intentionally a
    # conservative whole-system gate, not an isolated process peak measurement.
    per_row = max(325, width * 4 + 128) if learner == "catboost" else width * 1.5 + 32
    projected = rows * per_row / 2**30 + 2
    return {"physical": max(10, projected), "commit": max(8, projected),
            "basis": "full_refit_rows_projection_plus_2GiB_calibrated_after_bad_allocation" if learner == "catboost" else "full_refit_rows_conservative_projection_plus_2GiB",
            "bytes_per_row_projection": per_row}


def choose_feasible(candidates, measured):
    """Keep matrix order among feasible fits; blocked fits stay pending."""
    return next((c for c in candidates if measured["available_physical_GiB"] >= c["requirements"]["physical"]
                 and measured["available_commit_GiB"] >= c["requirements"]["commit"]), None)


def capacity_status(requirements, measured):
    """A projection exceeding total capacity cannot be solved by waiting.

    The projection is conservative, not proof that the algorithm needs exactly
    this much RAM. Unknown totals must not be reported as sufficient capacity.
    """
    reasons = []
    known = True
    for kind in ("physical", "commit"):
        required = requirements[kind]
        if not math.isfinite(required) or required <= 0:
            raise ValueError("Invalid resource requirement")
        total = measured.get(f"total_{kind}_GiB")
        if total is None:
            known = False
        elif required > total:
            reasons.append(f"projected_{kind}_exceeds_host_total")
    if reasons:
        status = "blocked_by_projected_host_capacity"
    elif not known:
        status = "host_capacity_unknown"
    elif all(measured.get(f"available_{k}_GiB", 0) >= requirements[k] for k in ("physical", "commit")):
        status = "feasible_now_requires_consecutive_gate"
    else:
        status = "waiting_for_available_memory"
    return {"status": status, "reasons": reasons, "projection_is_not_measured_peak": True}


def process_memory(handle):
    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)] + [
            (key, ctypes.c_size_t) for key in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage",
                "PeakPagefileUsage", "PrivateUsage")]
    value = Counters(); value.cb = ctypes.sizeof(value)
    api = ctypes.windll.psapi.GetProcessMemoryInfo
    api.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    api.restype = ctypes.c_int
    if not api(int(handle), ctypes.byref(value), value.cb):
        return {}
    return {"private_GiB": value.PrivateUsage / 2**30, "working_GiB": value.WorkingSetSize / 2**30,
            "peak_private_GiB": value.PeakPagefileUsage / 2**30,
            "peak_working_GiB": value.PeakWorkingSetSize / 2**30}


def process_tree_memory(parent_pid):
    """Include the real interpreter behind Windows venv's small redirector."""
    if os.name!='nt':
        statuses={}
        for item in Path('/proc').iterdir():
            if not item.name.isdigit():continue
            try:
                fields={line.partition(':')[0]:line.partition(':')[2].strip().split() for line in (item/'status').read_text().splitlines()}
                statuses[int(item.name)]=fields
            except (OSError,ValueError):continue
        descendants={parent_pid}
        while True:
            expanded=descendants|{pid for pid,fields in statuses.items() if int(fields.get('PPid',['0'])[0]) in descendants}
            if expanded==descendants:break
            descendants=expanded
        aggregate={key:0. for key in ('private_GiB','working_GiB','peak_working_GiB')}
        for pid in descendants:
            fields=statuses.get(pid,{})
            number=lambda key:int(fields.get(key,['0'])[0])*1024/2**30
            aggregate['private_GiB']+=number('VmData')+number('VmStk')
            aggregate['working_GiB']+=number('VmRSS')
            aggregate['peak_working_GiB']+=number('VmHWM')
        return {'pids':sorted(descendants),'aggregate':aggregate,
            'private_metric':'Linux VmData+VmStk virtual private data estimate; not Windows private-commit metric'}
    from ctypes import wintypes
    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]
    # Reuse the DLL handle but bind private function objects for this call's Entry type.
    api = ctypes.WinDLL("kernel32", handle=ctypes.windll.kernel32._handle)
    api.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    api.Process32FirstW.argtypes = api.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = api.CreateToolhelp32Snapshot(2, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        return {"pids": [], "aggregate": {}}
    parents = {}
    entry = Entry(); entry.dwSize = ctypes.sizeof(entry)
    try:
        more = api.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            more = api.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        api.CloseHandle(snapshot)
    descendants = {parent_pid}
    while True:
        expanded = descendants | {pid for pid, pp in parents.items() if pp in descendants}
        if expanded == descendants:
            break
        descendants = expanded
    aggregate = {}
    for pid in descendants:
        handle = api.OpenProcess(0x1000 | 0x0010, False, pid)
        if not handle:
            continue
        try:
            for key, value in process_memory(handle).items():
                aggregate[key] = aggregate.get(key, 0) + value
        finally:
            api.CloseHandle(handle)
    return {"pids": sorted(descendants), "aggregate": aggregate}

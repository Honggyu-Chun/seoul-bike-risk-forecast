"""Full-row historical ingestion and disk-backed shared training features.

The default preparation explicitly excludes 2025 H2. It scans every source row,
keeps the first row in headerless 2023 files and permanently excludes conflicts.
No existing fixed-cohort panels or cached target-aware features are reused.
"""
from __future__ import annotations

import csv
import gc
import json
from pathlib import Path
import zipfile

import numpy as np
import pandas as pd

from .common import KST, ROOT, digest, now, save_json, stamp
from .features import FEATURE_COLUMNS, kernel

EXPERIMENT = ROOT / "experiments/20261026_CycleOn_서비스연동"
OUT = ROOT / "artifacts/cycleon_service_v1"
DATA = OUT / "data"


def raw_sources(year):
    if year not in (2022, 2023, 2024, 2025):
        raise ValueError("Unsupported year")
    if year in (2022, 2023):
        return [ROOT / f"data/raw/research_20261021/availability_{year}q{q}.zip" for q in (1, 2, 3, 4)]
    if year == 2024:
        return [ROOT / f"data/raw/research_20261020/availability_2024q{q}.zip" for q in (1, 2, 3, 4)]
    # The final-test files are not even enumerated by development preparation.
    return [ROOT / "data/raw/availability_2025q1.zip", ROOT / "data/raw/improvement/availability_2025q2.zip"]


def csv_options(first_line):
    row = next(csv.reader([first_line.lstrip("\ufeff")]))
    if row[0] == "일시":
        return {"header": 0}
    if len(row) != 5:
        raise ValueError("Unexpected headerless source")
    pd.Timestamp(row[0])
    return {"header": None, "names": ["일시", "대여소번호", "대여소명", "시간대", "거치대수량"]}


def chunks(path, columns):
    with zipfile.ZipFile(path) as z:
        for member in sorted(n for n in z.namelist() if n.lower().endswith(".csv")):
            with z.open(member) as f:
                options = csv_options(f.readline().decode("cp949"))
            with z.open(member) as f:
                for frame in pd.read_csv(f, encoding="cp949", usecols=columns, chunksize=200000, **options):
                    yield member, options["header"] == 0, frame


def station_registry():
    path = DATA / "station_registry.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    ids, source_audits = set(), []
    for year in (2022, 2023, 2024, 2025):
        for source in raw_sources(year):
            rows, invalid_id = 0, 0
            for _, _, frame in chunks(source, ["대여소번호"]):
                raw = pd.to_numeric(frame["대여소번호"], errors="coerce").to_numpy(dtype=np.float64)
                valid = np.isfinite(raw) & (raw > 0) & (raw < 2**24) & (raw == np.floor(raw))
                ids.update(raw[valid].astype(int).tolist())
                rows += len(frame); invalid_id += int((~valid).sum())
            source_audits.append({"path": str(source.relative_to(ROOT)), "sha256": digest(source), "source_rows": rows, "invalid_station_id_rows": invalid_id})
            save_json(DATA / "registry_progress.json", {"updated_at": stamp(now()), "sources_done": source_audits, "station_count_so_far": len(ids)})
            print("REGISTRY", source.name, rows, len(ids), flush=True)
    registry = {"station_ids": sorted(ids), "sources": source_audits, "id_type": "historical_numeric_station_id",
                "api_identity_crosswalk": "requires_verified_prefix_and_station_metadata_match",
                "coordinate_history": "not_in_quantity_source; never filled with present coordinates silently", "final_H2_opened": False}
    save_json(path, registry)
    return registry


def build_panel(year, registry):
    final = DATA / f"inventory_{year}.npy"
    audit_path = DATA / f"inventory_{year}_audit.json"
    if final.exists() and audit_path.exists():
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        if digest(final) != audit["panel_sha256"]:
            raise RuntimeError("Prepared panel hash changed")
        return final
    ids = pd.Index(registry["station_ids"])
    end = f"{year + 1}-01-01" if year < 2025 else "2025-07-01"
    times = pd.date_range(f"{year}-01-01", end, inclusive="left", freq="h")
    shape = len(times), len(ids)
    partial = final.with_suffix(".partial.npy")
    panel = np.lib.format.open_memmap(partial, mode="w+", dtype=np.float32, shape=shape)
    panel[:] = np.nan
    seen = np.zeros(panel.size, bool); conflict = np.zeros(panel.size, bool)
    flat = panel.reshape(-1)
    audits = []
    for source in raw_sources(year):
        by_member = {}
        for member, header_present, frame in chunks(source, ["일시", "대여소번호", "시간대", "거치대수량"]):
            stats = by_member.setdefault(member, {"member": member, "source": str(source.relative_to(ROOT)), "header_present": header_present,
                "source_rows": 0, "valid_raw_rows": 0, "invalid_time": 0, "invalid_station_id": 0, "invalid_quantity": 0, "duplicate_rows": 0, "new_conflicting_keys": 0})
            date = pd.to_datetime(frame["일시"], errors="coerce", format="mixed")
            hour = pd.to_numeric(frame["시간대"], errors="coerce")
            ti = times.get_indexer(date + pd.to_timedelta(hour, unit="h"))
            sid = ids.get_indexer(pd.to_numeric(frame["대여소번호"], errors="coerce"))
            values = pd.to_numeric(frame["거치대수량"], errors="coerce").to_numpy(np.float32)
            vt = (ti >= 0) & hour.between(0, 23).to_numpy() & hour.mod(1).eq(0).to_numpy()
            vq = np.isfinite(values) & (values >= 0) & (values == np.floor(values))
            valid = vt & vq & (sid >= 0)
            keys = ti[valid].astype(np.int64) * len(ids) + sid[valid]
            vals = values[valid]
            stats["source_rows"] += len(frame); stats["valid_raw_rows"] += len(keys)
            stats["invalid_time"] += int((~vt).sum()); stats["invalid_station_id"] += int((sid < 0).sum()); stats["invalid_quantity"] += int((~vq).sum())
            if not len(keys):
                continue
            order = np.argsort(keys, kind="stable"); keys, vals = keys[order], vals[order]
            unique, first, count = np.unique(keys, return_index=True, return_counts=True)
            low, high = np.minimum.reduceat(vals, first), np.maximum.reduceat(vals, first)
            prior = seen[unique]
            bad = (low != high) | (prior & ~conflict[unique] & (flat[unique] != low))
            stats["duplicate_rows"] += int(np.maximum(count - 1, 0).sum() + prior.sum())
            stats["new_conflicting_keys"] += int((bad & ~conflict[unique]).sum())
            conflict[unique] |= bad; flat[unique] = low; flat[unique[conflict[unique]]] = np.nan; seen[unique] = True
        audits.extend(by_member.values())
        panel.flush()
        save_json(DATA / f"panel_progress_{year}.json", {"updated_at": stamp(now()), "members": audits})
        print("PANEL", year, source.name, sum(s["source_rows"] for s in by_member.values()), flush=True)
    observed = int(np.isfinite(panel).sum())
    panel.flush(); del flat, panel
    partial.replace(final)
    audit = {"year": year, "station_count": len(ids), "hours": len(times), "members": audits, "observed_cells": observed,
             "conflicting_keys_excluded": int(conflict.sum()), "unseen_cells": int((~seen).sum()), "panel_sha256": digest(final),
             "first_data_row_preserved": True, "all_registry_stations_used": True, "missing_not_zero": True,
             "historical_receipt_timestamps": "not_provided_by_hourly_source", "historical_time_basis": "recorded_hour_proxy_not_verified_live_receipt",
             "coordinates_added": False, "completed_at": stamp(now())}
    save_json(audit_path, audit)
    del seen, conflict; gc.collect()
    return final


def prepare_inventory():
    DATA.mkdir(parents=True, exist_ok=True)
    registry = station_registry()
    panels = [build_panel(year, registry) for year in (2022, 2023, 2024, 2025)]
    final, audit_path = DATA / "inventory_development.npy", DATA / "inventory_development.json"
    if final.exists() and audit_path.exists():
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        if digest(final) != audit["sha256"]:
            raise RuntimeError("Combined panel hash changed")
        return
    arrays = [np.load(p, mmap_mode="r") for p in panels]
    partial = final.with_suffix(".partial.npy")
    q = np.lib.format.open_memmap(partial, mode="w+", dtype=np.float32, shape=(sum(a.shape[0] for a in arrays), arrays[0].shape[1]))
    offset = 0
    for a in arrays:
        q[offset:offset + len(a)] = a; offset += len(a)
    shape = q.shape; q.flush(); del q, arrays; partial.replace(final)
    save_json(audit_path, {"sha256": digest(final), "shape": shape, "first_hour_kst": "2022-01-01T00:00:00+09:00",
        "last_hour_kst": "2025-06-30T23:00:00+09:00", "sources": [{"path": p.name, "sha256": digest(p)} for p in panels],
        "registry_sha256": digest(DATA / "station_registry.json"), "H2_opened": False})


def prepare_features():
    final, audit_path = DATA / "features_T.npy", DATA / "features_T.json"
    if final.exists() and audit_path.exists():
        if digest(final) != json.loads(audit_path.read_text())["sha256"]:
            raise RuntimeError("Feature hash changed")
        return
    q = np.load(DATA / "inventory_development.npy", mmap_mode="r")
    registry = json.loads((DATA / "station_registry.json").read_text(encoding="utf-8"))
    ids = np.array(registry["station_ids"], np.float32)
    partial = final.with_suffix(".partial.npy")
    x = np.lib.format.open_memmap(partial, mode="w+", dtype=np.float32, shape=(q.size, len(FEATURE_COLUMNS["T"])))
    start = pd.Timestamp("2022-01-01", tz=KST)
    for t in range(len(q)):
        history = q[max(0, t - 168):t + 1]
        x[t * len(ids):(t + 1) * len(ids)] = kernel(history, (start + pd.Timedelta(hours=t)).to_pydatetime(), ids, 1, "T")
        if t % 168 == 0:
            x.flush()
            save_json(DATA / "feature_progress.json", {"hour": t, "total_hours": len(q), "updated_at": stamp(now()), "all_training_rows_retained": True})
    x.flush(); shape = x.shape; del x; partial.replace(final)
    save_json(audit_path, {"sha256": digest(final), "shape": shape, "columns": FEATURE_COLUMNS["T"],
        "C_is_first_columns": FEATURE_COLUMNS["C"], "horizon_overridden_per_sample": True,
        "input_inventory_sha256": digest(DATA / "inventory_development.npy"), "feature_kernel_sha256": digest(ROOT / "cycleon/features.py"),
        "historical_time_basis": "hourly_source_proxy; no live acquisition timestamp available", "all_rows_materialized": True})


def split_hours(first, end):
    origin = pd.Timestamp("2022-01-01")
    return int((pd.Timestamp(first) - origin) / pd.Timedelta(hours=1)), int((pd.Timestamp(end) - origin) / pd.Timedelta(hours=1))


def build_rows(split, bounds, horizon):
    final, audit_path = DATA / f"rows_{split}_h{horizon}.npy", DATA / f"rows_{split}_h{horizon}.json"
    if final.exists() and audit_path.exists():
        return
    q = np.load(DATA / "inventory_development.npy", mmap_mode="r")
    first, end = split_hours(*bounds)
    if end > len(q):
        raise ValueError("Final period unavailable to development builder")
    n = q.shape[1]
    def indices():
        for t in range(first, max(first, end - horizon), 168):
            stop = min(t + 168, end - horizon)
            a, b = q[t:stop], q[t + horizon:stop + horizon]
            valid = np.isfinite(a) & np.isfinite(b)
            yield t * n + np.flatnonzero(valid.ravel())
    count = sum(len(idx) for idx in indices())
    partial = final.with_suffix(".partial.npy")
    result = np.lib.format.open_memmap(partial, mode="w+", dtype=np.uint32, shape=(count,))
    offset = 0
    for idx in indices():
        result[offset:offset + len(idx)] = idx; offset += len(idx)
    assert offset == count
    result.flush(); del result; partial.replace(final)
    save_json(audit_path, {"split": split, "base_and_target_bounds_kst": bounds, "horizon": horizon, "rows": count,
        "sha256": digest(final), "all_valid_pairs_retained": True, "boundary_labels_purged": True})


def prepare():
    protocol = json.loads((EXPERIMENT / "protocol.json").read_text(encoding="utf-8"))
    prepare_inventory(); prepare_features()
    for split, bounds in protocol["splits"].items():
        if split == "final_once_after_freeze":
            continue
        for horizon in (1, 2, 3):
            build_rows(split, bounds, horizon)
    save_json(OUT / "data_preparation_complete.json", {"at": stamp(now()), "all_valid_rows": True, "H2_opened": False,
        "groups_prepared": ["T", "C"], "groups_pending_external_inputs": ["S", "W", "F", "E"],
        "history_timing_limitation": "hourly archive has no acquisition timestamp; historical evaluation is a recorded-hour simulation"})


if __name__ == "__main__":
    prepare()

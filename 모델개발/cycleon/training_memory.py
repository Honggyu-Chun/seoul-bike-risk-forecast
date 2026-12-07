"""Stage-local memory observations, distinct from process lifetime peaks."""
from __future__ import annotations

from contextlib import contextmanager
import os
import threading
import time

from .common import now, save_json, stamp
from .resources import process_tree_memory, system_memory


class StageRecorder:
    def __init__(self, path, interval=0.25):
        self.path, self.interval = path, interval
        self.records = []

    @contextmanager
    def stage(self, name, **metadata):
        started = time.perf_counter()
        record = {"stage": name, "pid": os.getpid(), "started_at": stamp(now()),
                  "metadata": metadata, "sampling_interval_seconds": self.interval,
                  "observed_peaks": {}, "minimum_system_available": {}, "samples": 0}
        def sample():
            process = process_tree_memory(os.getpid())["aggregate"]
            system = system_memory()
            record["samples"] += 1
            for key in ("private_GiB", "working_GiB"):
                if key in process:
                    record["observed_peaks"][key] = max(record["observed_peaks"].get(key, 0), process[key])
            for key in ("available_physical_GiB", "available_commit_GiB"):
                record["minimum_system_available"][key] = min(record["minimum_system_available"].get(key, float("inf")), system[key])
            return {"process": process, "system": system}
        record["before"] = sample()
        stop = threading.Event()
        def monitor():
            while not stop.wait(self.interval):
                try:
                    sample()
                except OSError as error:
                    record["sampling_error"] = type(error).__name__
        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        record["status"] = "running"
        self.records.append(record)
        self._save()
        try:
            yield record
        except BaseException:
            record["status"] = "failed"
            raise
        else:
            record["status"] = "completed"
        finally:
            stop.set(); thread.join(timeout=max(1, self.interval * 2))
            record["after"] = sample()
            record["ended_at"] = stamp(now())
            record["elapsed_seconds"] = time.perf_counter() - started
            record["peak_scope"] = "sampled_current_values_during_this_stage_not_lifetime_peak"
            self._save()

    def _save(self):
        save_json(self.path, {"pid": os.getpid(), "at": stamp(now()), "stages": self.records,
            "sampling_may_miss_short_transient_peaks": True,
            "system_memory_includes_unrelated_processes": True})

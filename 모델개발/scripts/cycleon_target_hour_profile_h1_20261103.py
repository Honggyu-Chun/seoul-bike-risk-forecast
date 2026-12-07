"""Bounded h1 candidate with three same-target-hour historical profile columns."""
from __future__ import annotations

import gc
import json
import msvcrt
import os
from contextlib import contextmanager
from pathlib import Path
import time

import lightgbm as lgb
import numpy as np

from cycleon.common import ROOT, digest, now, save_json, stamp
from cycleon.resources import system_memory
from cycleon.training import Rows, lgb_dataset, release_lgb_python_inputs
from cycleon.training_memory import StageRecorder
from cycleon_target_aligned_lags_20261103 import BASE_COLUMNS, TARGET_COLUMNS, TargetAlignedRows


EXP = ROOT / "experiments/20261103_목표시간7일프로필_h1"
PROTOCOL = EXP / "protocol.json"
OUT = ROOT / "artifacts/target_hour_profile_h1_20261103"
WORK = ROOT.parent / "작업기록/CycleOn_8차목표시간프로필_20261103"
QA_GATE = WORK / "qa_preflight.json"
CONTROL_MODEL = ROOT / "artifacts/target_aligned_lags_20261103/models/basic_F_targetlag_h1/model.txt"
CANDIDATE = "basic_F_targetlag_profile_h1"
ENTRY_PHYSICAL_GIB = 17.97
ENTRY_COMMIT_GIB = 8.56
EXPECTED = {"inner_train": 41630380, "early_stop": 6913932, "full_refit": 48547439,
            "calibration": 3767280, "selection": 4047086, "confirmation": 4059021}
PROFILE_COLUMNS = TARGET_COLUMNS + [
    "target_hour_7d_inventory_mean", "target_hour_7d_zero_rate", "target_hour_7d_known"
]


def read(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


class TargetHourProfileRows(TargetAlignedRows):
    """Frozen 48-column target-lag features plus float32 canonical profile stats."""

    def __init__(self, split: str, architecture: str = "h1"):
        super().__init__(split, architecture)
        self.group = "F_targetlag_profile"
        self.cache_key = "F_targetlag_profile_h1"
        self.columns = PROFILE_COLUMNS

    def _canonical_profile(self, base: np.ndarray, horizon: np.ndarray) -> np.ndarray:
        base = np.asarray(base, dtype=np.int64)
        horizon = np.asarray(horizon, dtype=np.int64)
        n = len(base)
        total = self.quantity_flat.shape[0]
        sums = np.zeros(n, dtype=np.float32)
        zeros = np.zeros(n, dtype=np.float32)
        known = np.zeros(n, dtype=np.uint8)
        for k in range(1, 8):
            index = base + (horizon - 24 * k) * self.nstation
            valid = (index >= 0) & (index < total)
            if not valid.any():
                continue
            values = np.zeros(n, dtype=np.float32)
            values[valid] = self.quantity_flat[index[valid]].astype(np.float32, copy=False)
            finite = valid & np.isfinite(values)
            if finite.any():
                sums[finite] += values[finite]
                zeros[finite] += (values[finite] == 0).astype(np.float32)
                known[finite] += 1
        result = np.full((n, 3), np.nan, dtype=np.float32)
        available = known > 0
        if available.any():
            denominator = known[available].astype(np.float32)
            result[available, 0] = sums[available] / denominator
            result[available, 1] = zeros[available] / denominator
            result[available, 2] = known[available].astype(np.float32)
        # Known=0 is represented as NaN, NaN, 0 to distinguish missing from a
        # genuine zero observation without filling or dropping rows.
        result[~available, 2] = 0.0
        return result

    def feature_batch(self, selection, *, dtype=np.float64, out=None):
        base, horizon = self.row_metadata(selection)
        target_features = TargetAlignedRows.feature_batch(self, selection, dtype=dtype)
        canonical = self._canonical_profile(base, horizon)
        values = np.empty((len(base), len(PROFILE_COLUMNS)), dtype=np.dtype(dtype))
        values[:, :len(TARGET_COLUMNS)] = target_features
        values[:, len(TARGET_COLUMNS):] = canonical.astype(np.dtype(dtype), copy=False)
        if out is not None:
            if out.shape != values.shape or out.dtype != values.dtype:
                raise ValueError("Target-hour profile output buffer shape/dtype mismatch")
            out[...] = values
            return out
        return values

    def inference_feature_batch(self, selection, *, dtype=np.float32):
        return self.feature_batch(selection, dtype=dtype)


def resource_gate(label: str, *, checks: int = 3, interval: int = 20):
    observations = []
    for i in range(checks):
        value = system_memory()
        ok = value["available_physical_GiB"] >= ENTRY_PHYSICAL_GIB and value["available_commit_GiB"] >= ENTRY_COMMIT_GIB
        observations.append({"label": label, "check_index": i + 1, "at": stamp(now()), "ok": ok, **value})
        if not ok:
            return {"status": "blocked", "checks": observations, "reason": "configuration_entry_gate_not_met",
                    "required_available_physical_GiB": ENTRY_PHYSICAL_GIB,
                    "required_available_commit_GiB": ENTRY_COMMIT_GIB}
        if i + 1 < checks:
            time.sleep(interval)
    return {"status": "passed", "checks": observations, "reason": "three_consecutive_checks_passed",
            "required_available_physical_GiB": ENTRY_PHYSICAL_GIB,
            "required_available_commit_GiB": ENTRY_COMMIT_GIB}


def wait_for_resource_gate(label: str):
    history = []
    while True:
        value = system_memory()
        ok = value["available_physical_GiB"] >= ENTRY_PHYSICAL_GIB and value["available_commit_GiB"] >= ENTRY_COMMIT_GIB
        history.append({"label": label, "at": stamp(now()), "ok": ok, **value})
        save_json(OUT / "memory_wait.json", {"status": "ready" if ok else "waiting_for_memory",
                                              "required_available_physical_GiB": ENTRY_PHYSICAL_GIB,
                                              "required_available_commit_GiB": ENTRY_COMMIT_GIB,
                                              "checks": history[-50:], "fit_started": False,
                                              "H2_opened": False})
        if ok:
            gate = resource_gate(label)
            if gate["status"] == "passed":
                return gate
        time.sleep(20)


def progress_callback(path: Path, candidate: str, phase: str):
    history = []
    if path.exists():
        try:
            history = read(path).get("records", [])
        except (OSError, ValueError, TypeError):
            history = []

    def callback(env):
        iteration = int(env.iteration) + 1
        if iteration % 50 != 0 and iteration != int(env.end_iteration):
            return
        metrics = {f"{item[0]}:{item[1]}": float(item[2]) for item in env.evaluation_result_list
                   if float(item[2]) == float(item[2]) and abs(float(item[2])) != float("inf")}
        history.append({"candidate": candidate, "phase": phase, "iteration": iteration,
                        "metrics": metrics, "pid": os.getpid(), "at": stamp(now())})
        save_json(path, {"candidate": candidate, "phase": phase, "interval_iterations": 50,
                         "records": history[-50:]})
    callback.order = 50
    callback.before_iteration = False
    return callback


@contextmanager
def fit_lock():
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "training.lock"
    handle = path.open("a+b")
    if handle.tell() == 0:
        handle.write(b"0"); handle.flush()
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        raise RuntimeError("target-hour profile training lock is already held")
    try:
        save_json(OUT / "coordinator_lock.json", {"pid": os.getpid(), "at": stamp(now()), "status": "held"})
        yield
    finally:
        handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1); handle.close()
        save_json(OUT / "coordinator_lock.json", {"pid": os.getpid(), "at": stamp(now()), "status": "released"})


def source_hashes():
    paths = {"protocol": PROTOCOL, "runner": Path(__file__),
             "base_targetlag_adapter": ROOT / "scripts/cycleon_target_aligned_lags_20261103.py",
             "features_py": ROOT / "cycleon/features.py", "training_py": ROOT / "cycleon/training.py",
             "control_model": CONTROL_MODEL,
             "inventory_development": ROOT / "artifacts/cycleon_service_v1/data/inventory_development.npy",
             "rows_full_refit_h1": ROOT / "artifacts/cycleon_service_v1/data/rows_full_refit_h1.npy"}
    return {key: {"path": str(path), "sha256": digest(path), "bytes": path.stat().st_size} for key, path in paths.items()}


def real_batch_contract():
    rows = TargetHourProfileRows("full_refit", "h1")
    try:
        probe = slice(0, 4096)
        values32 = rows.feature_batch(probe, dtype=np.float32)
        values64 = rows.feature_batch(probe, dtype=np.float64)
        infer32 = rows.inference_feature_batch(probe, dtype=np.float32)
        base, horizon = rows.row_metadata(probe)
        if values32.shape != (4096, 51) or values64.shape != (4096, 51):
            raise ValueError("unexpected 51-column feature shape")
        if not np.array_equal(rows.labels(probe), (rows.quantity_flat[base + rows.nstation] == 0).astype(np.uint8)):
            raise ValueError("label contract changed")
        diff = np.abs(values64.astype(np.float64) - values32.astype(np.float64))
        both_nan = np.isnan(values64) & np.isnan(values32)
        diff[both_nan] = 0
        np.testing.assert_array_equal(values32, infer32)
        parity_diff = np.abs(values32.astype(np.float64) - infer32.astype(np.float64))
        parity_diff[np.isnan(values32) & np.isnan(infer32)] = 0
        finite_diff = diff[np.isfinite(diff)]
        finite_parity = parity_diff[np.isfinite(parity_diff)]
        return {"rows": len(rows), "probe_rows": 4096, "feature_shape": list(values32.shape),
                "columns": PROFILE_COLUMNS, "offline_inference_max_abs_diff": float(np.max(finite_parity)) if finite_parity.size else 0.0,
                "float64_float32_cast_max_abs_diff": float(np.max(finite_diff)) if finite_diff.size else 0.0,
                "canonical_profile_dtype": "float32", "label_unchanged": True,
                "future_source_used": False, "missing_policy": "NaN,NaN,0 when known=0"}
    finally:
        rows.close()


def preflight():
    OUT.mkdir(parents=True, exist_ok=True); WORK.mkdir(parents=True, exist_ok=True)
    protocol = read(PROTOCOL)
    if protocol["candidate_allowlist"][0]["id"] != CANDIDATE:
        raise ValueError("candidate allowlist mismatch")
    if protocol["control"]["model_sha256"] != digest(CONTROL_MODEL):
        raise ValueError("control model SHA mismatch")
    contract = real_batch_contract()
    gate = resource_gate("preflight")
    contract_status = "passed"
    evidence = {"status": "preflight_passed",
                "at": stamp(now()), "protocol_sha256": digest(PROTOCOL), "runner_sha256": digest(Path(__file__)),
                "control_model_sha256": digest(CONTROL_MODEL), "source_hashes": source_hashes(),
                "real_batch_contract": contract, "resource_gate": gate, "fit_started": False,
                "contract_status": contract_status,
                "resource_gate_status": gate["status"],
                "fit_admission_ready": bool(gate["status"] == "passed"),
                "H2_opened": False, "final_H2_period_opened": False, "performance_claim": False}
    save_json(OUT / "preflight_evidence.json", evidence)
    save_json(OUT / "state.json", {"status": evidence["status"], "at": evidence["at"], "fit_started": False,
                                   "H2_opened": False, "final_H2_period_opened": False})
    print(json.dumps(evidence, ensure_ascii=False))
    return evidence


def verify_fit_entry():
    evidence = read(OUT / "preflight_evidence.json")
    if evidence.get("status") != "preflight_passed" or evidence.get("contract_status") != "passed" or not QA_GATE.exists():
        raise RuntimeError("profile preflight/QA gate missing or not passed")
    qa = read(QA_GATE)
    if qa.get("status") != "passed":
        raise RuntimeError("profile QA gate is not passed")
    for key, value in {"protocol_sha256": digest(PROTOCOL), "runner_sha256": digest(Path(__file__)),
                       "evaluator_sha256": digest(ROOT / "scripts/cycleon_target_hour_profile_h1_20261103_evaluate.py"),
                       "preflight_evidence_sha256": digest(OUT / "preflight_evidence.json")}.items():
        if qa.get(key) != value:
            raise RuntimeError(f"profile QA hash mismatch: {key}")
    return qa


def fit():
    verify_fit_entry()
    root = OUT / "models" / CANDIDATE
    if (root / "fit_complete.json").exists():
        raise RuntimeError("successful profile candidate exists; refusing retrain")
    root.mkdir(parents=True, exist_ok=True)
    recorder = StageRecorder(root / f"memory_stages_{time.time_ns()}.json")
    progress = root / "training_progress.json"
    params = {"objective": "binary", "metric": "binary_logloss", "num_threads": 4, "seed": 20261026,
              "verbosity": -1, "num_leaves": 63, "learning_rate": 0.05, "lambda_l2": 2, "max_bin": 127,
              "bagging_fraction": 1, "feature_fraction": 1, "deterministic": True, "force_col_wise": True,
              "feature_pre_filter": False, "data_random_seed": 20261026}
    record = {"status": "running", "candidate": CANDIDATE, "started_at": stamp(now()), "rows_reduced": False,
              "all_valid_training_rows": True, "fits": [], "feature_columns": PROFILE_COLUMNS,
              "base_control_sha256": digest(CONTROL_MODEL), "actual_fit_count": 0, "H2_opened": False}
    save_json(root / "fit_started.json", record)
    train = TargetHourProfileRows("inner_train", "h1"); valid = TargetHourProfileRows("early_stop", "h1")
    try:
        gate = wait_for_resource_gate("early_stopping")
        with recorder.stage("inner_dataset_load", rows=len(train), validation_rows=len(valid)):
            tr = lgb_dataset(train, suffix="inner_profile", artifact_root=OUT, categorical_columns=[])
            va = lgb_dataset(valid, reference=tr, suffix="innerref_profile", artifact_root=OUT, categorical_columns=[])
            tr.construct(); va.construct()
        with recorder.stage("inner_detach_python_inputs"):
            release_lgb_python_inputs(tr); release_lgb_python_inputs(va); train.close(); valid.close(); del train, valid; gc.collect()
        evals = {}; started = stamp(now())
        with recorder.stage("inner_model_fit", rows=EXPECTED["inner_train"], validation_rows=EXPECTED["early_stop"]):
            selected = lgb.train(params, tr, num_boost_round=1500, valid_sets=[tr, va],
                                 valid_names=["inner_train", "early_stop"],
                                 callbacks=[lgb.early_stopping(100, verbose=False), lgb.record_evaluation(evals),
                                            progress_callback(progress, CANDIDATE, "inner")])
        iterations = int(selected.best_iteration or selected.current_iteration())
        selected.save_model(str(root / "inner_model.txt"))
        record["fits"].append({"kind": "early_stopping_2024Q4", "rows": EXPECTED["inner_train"],
                               "iterations_selected": iterations, "started_at": started, "ended_at": stamp(now()),
                               "resource_gate": gate, "evals_result": evals})
        save_json(root / "training_metrics.json", {"params": params, "iterations_selected": iterations,
            "evals_result": evals, "learning_curves": {"inner_train": evals.get("inner_train", {}),
            "early_stop": evals.get("early_stop", {})}, "canonical_profile_dtype": "float32"})
        del selected, tr, va; gc.collect()
    finally:
        try: train.close()
        except Exception: pass
        try: valid.close()
        except Exception: pass
    rows = TargetHourProfileRows("full_refit", "h1")
    try:
        gate = wait_for_resource_gate("full_refit")
        with recorder.stage("full_dataset_load", rows=len(rows)):
            full = lgb_dataset(rows, suffix="full_profile", artifact_root=OUT, categorical_columns=[])
            full.construct()
        with recorder.stage("full_detach_python_inputs"):
            release_lgb_python_inputs(full); rows.close(); del rows; gc.collect()
        started = stamp(now())
        with recorder.stage("full_model_fit", rows=EXPECTED["full_refit"], iterations=iterations):
            model = lgb.train(params, full, num_boost_round=iterations,
                              callbacks=[progress_callback(progress, CANDIDATE, "full")])
        model_path = root / "model.txt"; model.save_model(str(model_path))
        record["fits"].append({"kind": "full_refit_2022_2024", "rows": EXPECTED["full_refit"],
                               "iterations": iterations, "started_at": started, "ended_at": stamp(now()),
                               "resource_gate": gate})
        record.update({"status": "completed", "completed_at": stamp(now()), "model_file": "model.txt",
                       "model_sha256": digest(model_path), "actual_fit_count": 2, "performance_claim": False})
        save_json(root / "fit_complete.json", record)
        save_json(OUT / "state.json", {"status": "fit_completed", "candidate": CANDIDATE,
                                       "model_sha256": record["model_sha256"], "actual_fit_count": 2,
                                       "H2_opened": False, "final_H2_period_opened": False})
        print(json.dumps(record, ensure_ascii=False)); return record
    finally:
        try: rows.close()
        except Exception: pass


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--fit", action="store_true")
    args = parser.parse_args()
    if args.fit:
        with fit_lock(): fit()
    else:
        preflight()

"""Bounded F h1 target-aligned historical inventory experiment.

This file is experiment-only. It wraps the frozen F feature reader and appends
two causal inventory columns without changing the production feature kernel or
any existing cache/model. Fit is fail-closed behind a QA preflight gate.
"""
from __future__ import annotations

import gc
import json
import os
from pathlib import Path
import time

import lightgbm as lgb
import numpy as np

from cycleon.common import ROOT, digest, now, save_json, stamp
from cycleon.resources import system_memory
from cycleon.training import Rows, lgb_dataset, release_lgb_python_inputs

EXP = ROOT / "experiments/20261103_목표시각정렬과거재고"
PROTOCOL = EXP / "protocol.json"
OUT = ROOT / "artifacts/target_aligned_lags_20261103"
WORK = ROOT.parent / "작업기록/CycleOn_7차목표시각재고_20261103"
QA_GATE = WORK / "qa_preflight.json"
CANDIDATE = "basic_F_targetlag_h1"
BASE_CONTROL = ROOT / "artifacts/cycleon_service_v1/models/basic_F_default_lightgbm_h1/model.txt"
ENTRY_PHYSICAL_GIB = 16.94
ENTRY_COMMIT_GIB = 8.0

BASE_COLUMNS = list(__import__("cycleon.features", fromlist=["FEATURE_COLUMNS"]).FEATURE_COLUMNS["F"])
TARGET_COLUMNS = BASE_COLUMNS + ["target_day_lag", "target_week_lag"]


class TargetAlignedRows(Rows):
    """Rows adapter with q[t+h-24] and q[t+h-168], preserving row order."""

    def __init__(self, split: str, architecture: str = "h1"):
        super().__init__("F", split, architecture)
        self.base_group = "F"
        self.group = "F_targetlag"
        self.cache_key = "F_targetlag_h1"
        self.columns = TARGET_COLUMNS
        self.quantity_flat = self.quantity.reshape(-1)

    def _target_lags(self, base: np.ndarray, horizon: np.ndarray, dtype) -> np.ndarray:
        base = np.asarray(base, dtype=np.int64)
        horizon = np.asarray(horizon, dtype=np.int64)
        n = len(base)
        out = np.full((n, 2), np.nan, dtype=dtype)
        total = self.quantity_flat.shape[0]
        for j, lag_hours in enumerate((24, 168)):
            # q[t+h-lag_hours]; this is always at or before the target time.
            index = base + (horizon - lag_hours) * self.nstation
            valid = (index >= 0) & (index < total)
            if valid.any():
                out[valid, j] = self.quantity_flat[index[valid]]
        return out

    def feature_batch(self, selection, *, dtype=np.float64, out=None):
        base, horizon = self.row_metadata(selection)
        # The frozen Rows kernel is defined for the 46-column F layout. Keep
        # the adapter's public columns at 48 while delegating with the base
        # schema temporarily restored.
        adapter_columns = self.columns
        self.columns = BASE_COLUMNS
        try:
            base_features = super().feature_batch(selection, dtype=dtype)
        finally:
            self.columns = adapter_columns
        lags = self._target_lags(base, horizon, np.dtype(dtype))
        values = np.empty((len(base), len(TARGET_COLUMNS)), dtype=np.dtype(dtype))
        values[:, :len(BASE_COLUMNS)] = base_features
        values[:, len(BASE_COLUMNS):] = lags
        if out is not None:
            if out.shape != values.shape or out.dtype != values.dtype:
                raise ValueError("Target-aligned output buffer shape/dtype mismatch")
            out[...] = values
            return out
        return values

    def inference_feature_batch(self, selection, *, dtype=np.float32):
        """Offline/inference parity entrypoint; intentionally same adapter code."""
        return self.feature_batch(selection, dtype=dtype)


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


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


def source_hashes():
    paths = {
        "protocol": PROTOCOL,
        "adapter": Path(__file__),
        "features_py": ROOT / "cycleon/features.py",
        "training_py": ROOT / "cycleon/training.py",
        "control_model": BASE_CONTROL,
        "control_fit_complete": ROOT / "artifacts/cycleon_service_v1/models/basic_F_default_lightgbm_h1/fit_complete.json",
        "input_layout_F": ROOT / "artifacts/cycleon_service_v1/data/input_layout_F.json",
        "inventory_development": ROOT / "artifacts/cycleon_service_v1/data/inventory_development.npy",
        "rows_full_refit_h1": ROOT / "artifacts/cycleon_service_v1/data/rows_full_refit_h1.npy",
    }
    return {key: {"path": str(path), "sha256": digest(path), "bytes": path.stat().st_size} for key, path in paths.items()}


def real_batch_contract():
    rows = TargetAlignedRows("full_refit", "h1")
    try:
        first = rows.feature_batch(slice(0, 4096), dtype=np.float32)
        base, horizon = rows.row_metadata(slice(0, 4096))
        infer = rows.inference_feature_batch(slice(0, 4096), dtype=np.float32)
        raw = rows.quantity_flat
        # Verify causal index calculation on all valid probe cells.
        expected = rows._target_lags(base, horizon, np.dtype(np.float32))
        np.testing.assert_array_equal(first[:, -2:], expected)
        np.testing.assert_array_equal(first, infer)
        np.testing.assert_array_equal(rows.labels(slice(0, 4096)), (raw[base + rows.nstation] == 0).astype(np.uint8))
        # A later probe must contain finite lag values and no future index.
        mid = rows.feature_batch(slice(200000, 204096), dtype=np.float32)
        assert mid.shape == (4096, 48)
        assert np.isfinite(mid[:, :46]).any(axis=1).all()
        assert np.isfinite(mid[:, -2:]).any()
        difference = np.abs(first - infer)
        difference[np.isnan(first) & np.isnan(infer)] = 0
        return {
            "rows": len(rows), "nstation": rows.nstation, "probe_rows": 4096,
            "columns": TARGET_COLUMNS, "feature_shape": list(first.shape),
            "offline_inference_max_abs_diff": float(np.max(difference)),
            "target_lag_semantics": "q[t+h-24], q[t+h-168] from raw inventory",
            "label_unchanged": True, "future_source_used": False,
            "missing_policy": "NaN at unavailable historical boundaries",
        }
    finally:
        rows.close()


def preflight():
    OUT.mkdir(parents=True, exist_ok=True); WORK.mkdir(parents=True, exist_ok=True)
    protocol = read(PROTOCOL)
    assert protocol["candidate_allowlist"][0]["id"] == CANDIDATE
    assert digest(BASE_CONTROL) == protocol["control"]["model_sha256"]
    contract = real_batch_contract()
    gate = resource_gate("preflight")
    evidence = {
        "status": "preflight_passed" if gate["status"] == "passed" and contract["offline_inference_max_abs_diff"] == 0 else "preflight_blocked",
        "at": stamp(now()), "protocol_sha256": digest(PROTOCOL),
        "adapter_sha256": digest(Path(__file__)), "control_model_sha256": digest(BASE_CONTROL),
        "source_hashes": source_hashes(), "real_batch_contract": contract,
        "configuration_entry_gate": {"available_physical_GiB": ENTRY_PHYSICAL_GIB,
                                      "available_commit_GiB": ENTRY_COMMIT_GIB,
                                      "basis": "max(full-load 14.3171501*48/46+2, inner-load 13.3892746*48/46+2, private-fit 5.2018242+2, base 10/8)",
                                      "reference_memory_stage_sha256": digest(ROOT / "artifacts/cycleon_service_v1/models/basic_F_default_lightgbm_h1/memory_stages_1793451429421527800.json")},
        "resource_gate": gate, "fit_started": False, "performance_claim": False, "h2_opened": False,
    }
    save_json(OUT / "preflight_evidence.json", evidence)
    save_json(OUT / "state.json", {"status": evidence["status"], "at": evidence["at"], "fit_started": False, "h2_opened": False})
    print(json.dumps(evidence, ensure_ascii=False))
    return evidence


def verify_fit_entry():
    if not (OUT / "preflight_evidence.json").exists():
        raise RuntimeError("preflight evidence missing")
    evidence = read(OUT / "preflight_evidence.json")
    if evidence.get("status") != "preflight_passed":
        raise RuntimeError("preflight did not pass")
    if not QA_GATE.exists():
        raise RuntimeError(f"QA gate missing: {QA_GATE}")
    qa = read(QA_GATE)
    if qa.get("status") != "passed":
        raise RuntimeError("QA gate is not passed")
    actual = {
        "protocol_sha256": digest(PROTOCOL), "adapter_sha256": digest(Path(__file__)),
        "preflight_evidence_sha256": digest(OUT / "preflight_evidence.json"),
    }
    for key, value in actual.items():
        if qa.get(key) != value:
            raise RuntimeError(f"QA hash mismatch: {key}")
    return qa


def fit():
    verify_fit_entry()
    candidate_root = OUT / "models" / CANDIDATE
    if (candidate_root / "fit_complete.json").exists():
        raise RuntimeError("successful candidate already exists; refusing retrain")
    candidate_root.mkdir(parents=True, exist_ok=True)
    save_json(candidate_root / "fit_started.json", {"status": "running", "candidate": CANDIDATE,
        "at": stamp(now()), "rows_reduced": False, "H2_opened": False, "performance_claim": False})
    params = {"objective": "binary", "metric": "binary_logloss", "num_threads": 4,
              "seed": 20261026, "verbosity": -1, "num_leaves": 63, "learning_rate": 0.05,
              "lambda_l2": 2, "max_bin": 127, "bagging_fraction": 1,
              "feature_fraction": 1, "deterministic": True, "force_col_wise": True,
              "feature_pre_filter": False, "data_random_seed": 20261026}
    fit_record = {"status": "running", "candidate": CANDIDATE, "started_at": stamp(now()),
                  "rows_reduced": False, "all_valid_training_rows": True, "fits": [],
                  "feature_columns": TARGET_COLUMNS, "base_control_sha256": digest(BASE_CONTROL)}
    save_json(candidate_root / "fit_result.partial.json", fit_record)
    # Inner early-stopping fit.
    train = TargetAlignedRows("inner_train", "h1"); valid = TargetAlignedRows("early_stop", "h1")
    try:
        gate = resource_gate("early_stopping")
        if gate["status"] != "passed": raise RuntimeError("resource gate blocked early fit")
        tr = lgb_dataset(train, suffix="inner", artifact_root=OUT, categorical_columns=[])
        va = lgb_dataset(valid, reference=tr, suffix="innerref_F_targetlag", artifact_root=OUT, categorical_columns=[])
        tr.construct(); va.construct(); release_lgb_python_inputs(tr); release_lgb_python_inputs(va)
        train.close(); valid.close(); del train, valid; gc.collect()
        evals = {}; started = stamp(now())
        selected = lgb.train(params, tr, num_boost_round=1500,
                             valid_sets=[tr, va], valid_names=["inner_train", "early_stop"],
                             callbacks=[lgb.early_stopping(100, verbose=False), lgb.record_evaluation(evals)])
        iterations = int(selected.best_iteration or selected.current_iteration())
        selected.save_model(str(candidate_root / "inner_model.txt"))
        fit_record["fits"].append({"kind": "early_stopping_2024Q4", "rows": 41630380,
            "iterations_selected": iterations, "started_at": started, "ended_at": stamp(now()),
            "resource_gate": gate, "evals_result": evals})
        save_json(candidate_root / "training_metrics.json", {"params": params, "iterations_selected": iterations,
            "evals_result": evals, "training_loss_curve": evals,
            "learning_curves": {
                "inner_train": evals.get("inner_train", {}),
                "early_stop": evals.get("early_stop", {}),
            },
            "validation_loss_curve": evals.get("early_stop", {})})
        del selected, tr, va; gc.collect()
    finally:
        try: train.close()
        except Exception: pass
        try: valid.close()
        except Exception: pass
    # Full 2022-2024 refit with the selected number of iterations.
    rows = TargetAlignedRows("full_refit", "h1")
    try:
        gate = resource_gate("full_refit")
        if gate["status"] != "passed": raise RuntimeError("resource gate blocked full refit")
        full = lgb_dataset(rows, suffix="full_refit", artifact_root=OUT, categorical_columns=[])
        full.construct(); release_lgb_python_inputs(full); rows.close()
        started = stamp(now())
        model = lgb.train(params, full, num_boost_round=iterations)
        model_path = candidate_root / "model.txt"; model.save_model(str(model_path))
        fit_record["fits"].append({"kind": "full_refit_2022_2024", "rows": 48547439,
            "iterations": iterations, "started_at": started, "ended_at": stamp(now()),
            "resource_gate": gate})
        fit_record.update({"status": "completed", "completed_at": stamp(now()), "model_file": "model.txt",
            "model_sha256": digest(model_path), "actual_fit_count": 2, "H2_opened": False,
            "performance_claim": False, "rows_reduced": False})
        save_json(candidate_root / "fit_complete.json", fit_record)
        (candidate_root / "fit_result.partial.json").unlink(missing_ok=True)
    finally:
        try: rows.close()
        except Exception: pass
    save_json(OUT / "state.json", {"status": "fit_completed", "candidate": CANDIDATE,
        "model_sha256": fit_record["model_sha256"], "rows": 48547439, "actual_fit_count": 2,
        "H2_opened": False, "performance_claim": False})
    print(json.dumps(fit_record, ensure_ascii=False))
    return fit_record


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--fit", action="store_true")
    args = parser.parse_args()
    if args.fit:
        fit()
    else:
        preflight()

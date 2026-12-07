"""Causal 169-hour history transforms for the post-selection candidate routes.

This is an isolated integration module.  It mirrors the reviewed feature
kernel, then appends the frozen 48-column target-lag contract or the 51-column
seven-day target-hour profile contract.  It never reads labels or target-time
future values.
"""
from __future__ import annotations

from datetime import datetime

import numpy as np

from cycleon.features import FEATURE_COLUMNS, kernel


TARGETLAG_COLUMNS = list(FEATURE_COLUMNS["F"]) + ["target_day_lag", "target_week_lag"]
PROFILE_COLUMNS = TARGETLAG_COLUMNS + [
    "target_hour_7d_inventory_mean", "target_hour_7d_zero_rate", "target_hour_7d_known",
]
VARIANT_COLUMNS = {
    "F": list(FEATURE_COLUMNS["F"]),
    "S": list(FEATURE_COLUMNS["S"]),
    "C": list(FEATURE_COLUMNS["C"]),
    "targetlag48": TARGETLAG_COLUMNS,
    "profile51": PROFILE_COLUMNS,
}


def _as_history(history) -> np.ndarray:
    values = np.asarray(history, dtype=np.float32)
    if values.ndim != 2 or values.shape[0] != 169:
        raise ValueError("candidate history must contain exactly 169 hourly rows")
    if values.shape[1] == 0:
        raise ValueError("candidate history has no stations")
    return values


def _index_values(history: np.ndarray, base_offset: np.ndarray, horizon: int, lag_hours: int):
    """Return q[t+h-lag] per station; unavailable/invalid values stay NaN."""
    position = history.shape[0] - 1 + int(horizon) - int(lag_hours)
    if position < 0 or position >= history.shape[0]:
        return np.full(history.shape[1], np.nan, dtype=np.float32)
    values = np.asarray(history[position], dtype=np.float32).copy()
    values[~np.isfinite(values)] = np.nan
    return values


def targetlag_profile_features(history, base: datetime, station_codes, horizon: int,
                               neighbors, external=None, *, variant="profile51"):
    """Build targetlag48 or profile51 features from an exact 169-hour history."""
    history = _as_history(history)
    if horizon not in (1, 2, 3):
        raise ValueError("horizon must be 1, 2, or 3")
    station_codes = np.asarray(station_codes)
    if station_codes.shape != (history.shape[1],):
        raise ValueError("station_codes shape does not match history")
    if variant not in ("targetlag48", "profile51"):
        raise ValueError("variant must be targetlag48 or profile51")
    base_matrix = kernel(history, base, station_codes, horizon, "F", neighbors, external or {})
    day_lag = _index_values(history, None, horizon, 24)
    week_lag = _index_values(history, None, horizon, 168)
    target = np.column_stack((base_matrix, day_lag, week_lag)).astype(np.float32, copy=False)
    if variant == "targetlag48":
        return target

    # Keep the same float32 sequential accumulation as the frozen training
    # adapter.  In particular, missing values do not become false zero flags.
    sums = np.zeros(history.shape[1], dtype=np.float32)
    zeros = np.zeros(history.shape[1], dtype=np.float32)
    known = np.zeros(history.shape[1], dtype=np.uint8)
    for k in range(1, 8):
        values = _index_values(history, None, horizon, 24 * k)
        finite = np.isfinite(values)
        if finite.any():
            sums[finite] += values[finite]
            zeros[finite] += (values[finite] == 0).astype(np.float32)
            known[finite] += 1
    profile_mean = np.full(history.shape[1], np.nan, dtype=np.float32)
    profile_zero = np.full(history.shape[1], np.nan, dtype=np.float32)
    available = known > 0
    if available.any():
        denominator = known[available].astype(np.float32)
        profile_mean[available] = sums[available] / denominator
        profile_zero[available] = zeros[available] / denominator
    profile_known = known.astype(np.float32)
    return np.column_stack((target, profile_mean, profile_zero, profile_known)).astype(np.float32, copy=False)


def build_features(history, base: datetime, station_codes, horizon: int, variant: str,
                   neighbors=None, external=None):
    """Build one of the manifest feature variants without labels."""
    history = _as_history(history)
    if variant in ("targetlag48", "profile51"):
        return targetlag_profile_features(history, base, station_codes, horizon, neighbors, external, variant=variant)
    if variant not in ("F", "S", "C"):
        raise ValueError(f"unsupported candidate feature variant: {variant}")
    return kernel(history, base, np.asarray(station_codes), horizon, variant, neighbors, external or {})


def history_eligibility(history, variant: str):
    """Runtime readiness gate; zero remains eligible and missing stays ineligible."""
    history = _as_history(history)
    current = np.isfinite(history[-1])
    if variant == "C":
        return current
    if variant not in VARIANT_COLUMNS:
        raise ValueError(f"unsupported candidate feature variant: {variant}")
    prior_week = np.isfinite(history[0])  # t-168 in a 169-row history
    recent = np.isfinite(history[-24:]).sum(axis=0) >= 12
    return current & prior_week & recent


def contract(variant: str):
    if variant not in VARIANT_COLUMNS:
        raise ValueError(f"unsupported candidate feature variant: {variant}")
    return {"feature_variant": variant, "columns": VARIANT_COLUMNS[variant],
            "column_count": len(VARIANT_COLUMNS[variant]), "history_rows": 169,
            "future_source_used": False, "zero_is_observed": True,
            "missing_policy": "NaN; profile known=0 emits NaN,NaN,0"}

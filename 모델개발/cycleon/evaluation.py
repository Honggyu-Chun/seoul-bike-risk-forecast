"""Development/final metrics share denominators and report worse outcomes too."""
from __future__ import annotations

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss


def calibrate_fit(labels, probabilities, seed=20261026):
    p = np.clip(probabilities, 1e-7, 1 - 1e-7)
    if len(np.unique(labels)) < 2:
        raise ValueError("Calibration needs both classes")
    model = LogisticRegression(random_state=seed, solver="lbfgs", max_iter=1000)
    model.fit(np.log(p / (1 - p)).reshape(-1, 1), labels)
    return {"coefficient": float(model.coef_[0, 0]), "intercept": float(model.intercept_[0]),
            "rows": len(labels), "method": "logistic_on_logodds"}


def calibrated(probabilities, parameters):
    p = np.clip(probabilities, 1e-7, 1 - 1e-7)
    z = np.clip(parameters["coefficient"] * np.log(p / (1 - p)) + parameters["intercept"], -50, 50)
    return 1 / (1 + np.exp(-z))


def confusion(labels, predicted):
    y, p = np.asarray(labels, bool), np.asarray(predicted, bool)
    return np.array([(y & p).sum(), (~y & p).sum(), (y & ~p).sum(), (~y & ~p).sum()], dtype=np.int64)


def f1_from_counts(counts):
    tp, fp, fn = np.asarray(counts)[..., :3].T if np.asarray(counts).ndim > 1 else np.asarray(counts)[:3]
    return np.divide(2 * tp, 2 * tp + fp + fn, out=np.zeros_like(tp, dtype=float), where=(2 * tp + fp + fn) > 0)


def choose_threshold(labels, probabilities):
    # Fixed grid and tie-break are frozen in the protocol.
    scores = [(float(f1_from_counts(confusion(labels, probabilities >= t))), t) for t in np.arange(1, 100) / 100]
    return max(scores)[1]


def metrics(labels, probabilities, threshold, current_inventory=None):
    y, p = np.asarray(labels, bool), np.asarray(probabilities)
    if y.shape != p.shape or not len(y) or not np.isfinite(p).all() or np.any((p < 0) | (p > 1)):
        raise ValueError("Invalid evaluation cohort/probabilities")
    counts = confusion(y, p >= threshold)
    tp, fp, fn, tn = map(int, counts)
    out = {"rows": len(y), "positives": int(y.sum()), "threshold": float(threshold), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "F1": float(f1_from_counts(counts)), "precision": tp / (tp + fp) if tp + fp else 0,
        "recall": tp / (tp + fn) if tp + fn else None, "false_positive_rate": fp / (fp + tn) if fp + tn else None,
        "AP": float(average_precision_score(y, p)) if y.any() else None, "Brier": float(brier_score_loss(y, p))}
    if current_inventory is not None:
        mask = (np.asarray(current_inventory) > 0) & y
        numerator = int(((p >= threshold) & mask).sum()); denominator = int(mask.sum())
        out.update(new_zero_transition_total=denominator, new_zero_transition_detected=numerator,
                   new_zero_transition_recall=numerator / denominator if denominator else None)
    return out


def paired_block_interval(daily_baseline, daily_proposed, repeats=2000, block_days=7, seed=20261026):
    """Arrays (days,3 horizons,4 confusion cells); paired moving-day blocks."""
    a, b = np.asarray(daily_baseline), np.asarray(daily_proposed)
    if a.shape != b.shape or a.ndim != 3 or a.shape[1:] != (3, 4) or len(a) < block_days:
        raise ValueError("Need aligned full daily three-horizon counts")
    rng = np.random.default_rng(seed)
    differences = np.empty(repeats)
    for i in range(repeats):
        starts = rng.integers(0, len(a) - block_days + 1, size=int(np.ceil(len(a) / block_days)))
        days = (starts[:, None] + np.arange(block_days)).reshape(-1)[:len(a)]
        differences[i] = np.mean(f1_from_counts(b[days].sum(axis=0))) - np.mean(f1_from_counts(a[days].sum(axis=0)))
    low, high = np.quantile(differences, [.025, .975])
    return {"difference_95CI": [float(low), float(high)], "block_days": block_days, "repeats": repeats, "paired": True, "seed": seed}


def adoption(baseline, proposed, interval):
    a = np.array([baseline[str(h)]["F1"] for h in (1, 2, 3)])
    b = np.array([proposed[str(h)]["F1"] for h in (1, 2, 3)])
    recalls_ok = all(baseline[str(h)]["new_zero_transition_recall"] is not None and proposed[str(h)]["new_zero_transition_recall"] is not None
        and proposed[str(h)]["new_zero_transition_recall"] >= baseline[str(h)]["new_zero_transition_recall"] for h in (1, 2, 3))
    flags = {"all_horizon_F1_improved": bool(np.all(b > a)), "mean_F1_improved": bool(b.mean() > a.mean()),
             "paired_block_interval_lower_positive": interval["difference_95CI"][0] > 0, "all_horizon_new_zero_recall_non_degraded": recalls_ok}
    return {"adopt": all(flags.values()), "checks": flags, "mean_F1_difference_pp": float((b.mean() - a.mean()) * 100),
            "per_horizon_F1_difference_pp": ((b - a) * 100).tolist()}

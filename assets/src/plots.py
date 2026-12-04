"""README·Wiki 그래프를 실제 집계 자료로 그린다.

    python assets/src/plots.py             # assets/*.csv 집계에서 그림만 다시 그린다 (누구나 가능)
    python assets/src/plots.py --extract   # 소유자 PC의 원본 평가 파일에서 집계 CSV를 다시 만든 뒤 그린다

--extract는 Git에서 제외한 평가 원본(작업기록, 모델개발/artifacts)이 있어야 한다.
집계 CSV에는 행 단위 정답이나 원본 이력을 넣지 않는다.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from matplotlib import colors, ticker
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from figstyle import (ASSETS, AQUA, BLUE, BLUE_DARK, BLUE_RAMP, BLUE_SEQ, GRAY, GRAY_LIGHT, GRID,  # noqa: E402
                      INK, INK2, ORANGE, WIDTH, grid, panel, save, setup)

REPO = ASSETS.parent
OWNER = Path("D:/P실무")
EDA = REPO / "모델개발/experiments/20261020_후속실험_v4/E2E/02_탐색"
SOURCES = {
    "dayP": OWNER / "모델개발/artifacts/older_weekly_complete3_h1_20261106/evaluation_complete3_h1_run01/f1_daily.csv",
    "dayW": OWNER / "모델개발/artifacts/low_stock_weighted_h1_reuse_v3_20261107/evaluation_lowstock_h1_run01/f1_daily.csv",
    "dayX": OWNER / "모델개발/artifacts/xgboost_h1_extmem_fit_run01/evaluation_xgboost_h1_run01/f1_daily.csv",
    "metricP": OWNER / "모델개발/artifacts/older_weekly_complete3_h1_20261106/evaluation_complete3_h1_run01/metrics.csv",
    "metricW": OWNER / "모델개발/artifacts/low_stock_weighted_h1_reuse_v3_20261107/evaluation_lowstock_h1_run01/metrics.csv",
    "metricX": OWNER / "모델개발/artifacts/xgboost_h1_extmem_fit_run01/evaluation_xgboost_h1_run01/metrics.csv",
    "fixed": OWNER / "작업기록/CycleOn_기준선전량비교_20261106/report_run01/fixed_method_metrics.csv",
    "baselineDays": OWNER / "작업기록/CycleOn_기준선전량비교_20261106/report_run01/daily_confusion.csv",
    "bins": OWNER / "작업기록/CycleOn_확률서비스_최종선정검증_20261109/data_probability/reliability_bins.csv",
    "qa": OWNER / "작업기록/CycleOn_Chrome_정밀QA_20261202/API_검증결과.json",
    "before": OWNER / "작업기록/CycleOn_모델API_잠금개선_20261203/before.json",
    "after": OWNER / "작업기록/CycleOn_모델API_잠금개선_20261203/after.json",
    "reg": OWNER / "작업기록/모델전체비교_20261109/workbook_data.json",
    "release": OWNER / "모델개발/artifacts/team_model/cdce471f0ad7ede0/models",
    "results": REPO / "모델개발/docs/cycleon/RESULTS_20261110.md",
}
PROPOSED = "profile51_profile51_targetlag48"  # 2·3시간 선택 조합(P51/P48)
H_MODEL = {1: "P53", 2: "P51", 3: "P48"}


# ---------------------------------------------------------------- 입출력
def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(name: str, rows: list[dict]) -> None:
    with open(ASSETS / name, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def asset(name: str) -> list[dict]:
    return read_csv(ASSETS / name)


def f1(tp, fp, fn) -> float:
    return 2 * tp / (2 * tp + fp + fn)


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------- 집계 추출 (소유자 PC)
def extract() -> None:
    fixed = read_csv(SOURCES["fixed"])
    mp = read_csv(SOURCES["metricP"])

    def fixed_row(split, h, method):
        op = "stored_model" if method in (PROPOSED, "existing_F") else "selected"
        rows = [r for r in fixed if r["split"] == split and int(r["horizon"]) == h
                and r["method"] == method and r["operating_point"] == op]
        assert len(rows) == 1, (split, h, method)
        return rows[0]

    def p53(stratum="all", split="confirmation"):
        rows = [r for r in mp if (r["split"], r["model"], r["operating_point"], r["stratum"])
                == (split, "older_weekly_complete3_h1", "main", stratum)]
        assert len(rows) == 1
        return rows[0]

    # 1) 간격별 기준 방법과 선택 모델의 F1
    methods = [("persistence", "현재 재고 유지"), ("ols_trend", "최근 선형 추세"),
               ("last_week_target_hour", "전주 같은 시각"), (PROPOSED, "선택 모델")]
    hm = []
    for split in ("selection", "confirmation"):
        for h in (1, 2, 3):
            for key, label in methods:
                r = p53(split=split) if (key == PROPOSED and h == 1) else fixed_row(split, h, key)
                tp, fp, fn = (int(r[k]) for k in ("tp", "fp", "fn"))
                hm.append(dict(split=split, horizon=h, method=key, label=label,
                               model=H_MODEL[h] if key == PROPOSED else "", rows=int(r["rows"]),
                               tp=tp, fp=fp, fn=fn, F1=round(f1(tp, fp, fn), 9),
                               precision=round(tp / (tp + fp), 9), recall=round(tp / (tp + fn), 9)))
                assert abs(f1(tp, fp, fn) - float(r["F1"])) < 1e-9
            rows = {x["rows"] for x in hm if x["split"] == split and x["horizon"] == h}
            assert len(rows) == 1, ("같은 행 비교가 아님", split, h, rows)
    write_csv("horizon-methods.csv", hm)

    # 2) 61일 일별 F1: P51/P51/P48 조합 - 현재 재고 유지 (같은 기준일 묶음)
    # 1시간 P53의 일별 파일은 목표일 기준으로 묶여 있어 기준일로 묶은 기준선과 같은 날끼리 짝지을 수 없다.
    # 그래서 이 그림의 1시간은 같은 파일에 기준일 집계가 있는 P51을 쓴다.
    days = read_csv(SOURCES["baselineDays"])
    gain = []
    for h in (1, 2, 3):
        pick = lambda method, op: {r["base_date_kst"]: r for r in days if r["split"] == "confirmation"
                                   and int(r["horizon"]) == h and r["method"] == method and r["operating_point"] == op}
        base, model = pick("persistence", "selected"), pick(PROPOSED, "stored_model")
        assert sorted(base) == sorted(model) and len(base) == 61
        for d in sorted(base):
            b = [int(base[d][k]) for k in ("tp", "fp", "fn", "tn")]
            m = [int(model[d][k]) for k in ("tp", "fp", "fn", "tn")]
            assert sum(b) == sum(m) and b[0] + b[2] == m[0] + m[2], ("일별 분모 불일치", h, d)
            gain.append(dict(date=d, horizon=h, model="P51" if h < 3 else "P48", rows=sum(b), positives=b[0] + b[2],
                             persistence_F1=round(f1(*b[:3]), 9), model_F1=round(f1(*m[:3]), 9)))
        tot = [sum(int(model[d][k]) for d in model) for k in ("tp", "fp", "fn")]
        ref = fixed_row("confirmation", h, PROPOSED)
        assert tot == [int(ref[k]) for k in ("tp", "fp", "fn")]
    write_csv("daily-gain.csv", gain)

    # 3) 목표 정각 0대의 구성(이미 0대 / 새로 고갈)과 상태별 재현율
    strata = []
    for h in (1, 2, 3):
        for key in ("persistence", PROPOSED):
            r = fixed_row("confirmation", h, key)
            if key == PROPOSED and h == 1:
                q = p53()
                cz_pos, cz_tp = int(q["current_zero_positive_denominator"]), int(q["current_zero_tp"])
                new_total, new_tp = int(q["new_zero_transition_total"]), int(q["new_zero_transition_detected"])
                pos_fp = int(q["current_positive_fp"])
                positives = int(q["positives"])
            else:
                cz_pos, cz_tp = int(r["current_zero_actual_zero"]), int(r["current_zero_tp"])
                new_total, new_tp = int(r["new_zero_total"]), int(r["new_zero_detected"])
                pos_fp = int(r["current_positive_fp"])
                positives = int(r["tp"]) + int(r["fn"])
            assert cz_pos + new_total == positives, (h, key)
            strata.append(dict(horizon=h, method=key, model=H_MODEL[h] if key == PROPOSED else "현재 재고 유지",
                               positives=positives, current_zero_positives=cz_pos, current_zero_tp=cz_tp,
                               new_depletion_total=new_total, new_depletion_tp=new_tp, current_positive_fp=pos_fp))
    write_csv("depletion-strata.csv", strata)

    # 4) 1·2·3시간 확률 보정 구간
    bins = read_csv(SOURCES["bins"])
    rel = []
    for h, label in H_MODEL.items():
        rs = sorted([r for r in bins if r["label"] == label and int(r["horizon"]) == h and r["split"] == "confirmation"
                     and r["group"] == "all" and r["method"] == "equal_width"], key=lambda r: int(r["bin"]))
        assert len(rs) == 10
        n = sum(int(r["rows"]) for r in rs)
        assert n == next(x["rows"] for x in hm if x["split"] == "confirmation" and x["horizon"] == h)
        for r in rs:
            rel.append(dict(horizon=h, model=label, bin=int(r["bin"]), left=float(r["left"]), right=float(r["right"]),
                            rows=int(r["rows"]), share=round(int(r["rows"]) / n, 9),
                            mean_available_probability=float(r["mean_available_probability"]),
                            actual_available_rate=float(r["actual_available_rate"]),
                            actual_rate_ci_low=float(r["actual_rate_ci_low"]),
                            actual_rate_ci_high=float(r["actual_rate_ci_high"])))
    write_csv("reliability.csv", rel)

    # 5) 배포 모델의 특징 묶음별 gain
    import lightgbm as lgb
    groups = [("current", "현재 재고"), ("history", "최근 재고 이력"), ("target", "목표 시각 패턴"),
              ("nearby", "주변 대여소"), ("calendar", "시각·달력·대여소 ID"), ("weather", "기상 예보")]

    def group_of(name: str) -> str:
        if name in ("inventory", "log_inventory"):
            return "current"
        if name.startswith(("lag_", "delta_", "past_")):
            return "history"
        if name.startswith("target_"):
            return "target"
        if name.startswith(("near5_", "radius500_")):
            return "nearby"
        if name.startswith("forecast_"):
            return "weather"
        assert name in ("hour", "weekday", "month", "weekend", "station_code", "horizon"), name
        return "calendar"

    fg = []
    for h, fname in ((1, "P53_h1.txt"), (2, "profile51_h2.txt"), (3, "targetlag48_h3.txt")):
        b = lgb.Booster(model_file=str(SOURCES["release"] / fname))
        names, gains = b.feature_name(), b.feature_importance("gain")
        total = gains.sum()
        for key, label in groups:
            members = [i for i, n in enumerate(names) if group_of(n) == key]
            top = max(members, key=lambda i: gains[i]) if members else None
            fg.append(dict(horizon=h, model=H_MODEL[h], group=key, label=label, features=len(members),
                           gain_share=round(float(gains[members].sum() / total), 9) if members else 0.0,
                           top_feature=names[top] if top is not None else ""))
    write_csv("feature-gain.csv", fg)

    # 6) 1시간 후보 4종의 일별 F1과 운영점 (이전 게시 집계와 같은 정의)
    models = [("P51", "basic_F_targetlag_profile_h1", "dayP", "metricP"),
              ("P51 가중", "lowstock_positive_weight2_h1", "dayW", "metricW"),
              ("XGBoost", "xgboost_h1", "dayX", "metricX"),
              ("P53", "older_weekly_complete3_h1", "dayP", "metricP")]
    daily, ops = [], []
    for label, mid, dk, mk in models:
        ds = sorted([r for r in read_csv(SOURCES[dk]) if r["model"] == mid and r.get("operating_point", "main") == "main"],
                    key=lambda r: r["date_kst"])
        assert len(ds) == 61
        m = [r for r in read_csv(SOURCES[mk]) if (r["model"], r["split"], r["operating_point"], r["stratum"])
             == (mid, "confirmation", "main", "all")]
        assert len(m) == 1
        m = m[0]
        nums = np.array([[int(r[k]) for k in ("tp", "fp", "fn", "tn")] for r in ds])
        assert list(nums.sum(axis=0)) == [int(m[k]) for k in ("tp", "fp", "fn", "tn")]
        for r, v in zip(ds, nums):
            daily.append(dict(date=r["date_kst"], model=label, tp=int(v[0]), fp=int(v[1]), fn=int(v[2]), tn=int(v[3]),
                              F1=round(f1(*v[:3]), 9)))
        ops.append(dict(model=label, threshold=float(m["threshold"]), rows=int(m["rows"]), F1=float(m["F1"]),
                        new_total=int(m["new_zero_transition_total"]), new_TP=int(m["new_zero_transition_detected"]),
                        positive_FP=int(m["current_positive_fp"]), Brier=float(m["Brier"])))
    write_csv("daily-f1.csv", daily)
    write_csv("model-operating-points.csv", ops)

    # 7) 1시간 대표 8개 실험
    fam = [("T · 시간·재고 이력", "basic_T_default_lightgbm_h1"), ("S · T + 주변 대여소", "basic_S_default_lightgbm_h1"),
           ("W · S + 기상 실황", "basic_W_default_lightgbm_h1"), ("P48 · S + 예보·목표시각 이력", "basic_F_targetlag_h1"),
           ("P51 · P48 + 최근 7일 같은 시각", "basic_F_targetlag_profile_h1"),
           ("P53 · P51 + 3주 전 같은 요일", "older_weekly_complete3_h1"),
           ("XGBoost · P51 입력", "xgboost_h1"), ("TabM · S 입력, 가중 단일 출력", "bounded_S_tabm_weighted_single_ft_h1_20261102")]
    reg = json.loads(SOURCES["reg"].read_text(encoding="utf-8-sig"))["currentH1"]
    ex = []
    for label, mid in fam:
        sel = [r for r in reg if r["model"] == mid and r["operating_point"] == "주 규칙" and r["rows"] == 4059021
               and r["split"] == "confirmation"]
        assert len(sel) == 1
        r = sel[0]
        assert abs(f1(r["tp"], r["fp"], r["fn"]) - r["F1"]) < 1e-10
        algo = "TabM" if "tabm" in mid else ("XGBoost" if "xgboost" in mid else "LightGBM")
        ex.append(dict(experiment=label, algorithm=algo, id=mid, rows=r["rows"], F1=r["F1"], AP=r["AP"], Brier=r["Brier"]))
    write_csv("experiment-families.csv", ex)

    # 8) 추천 재생 (공개 결과 문서의 표)
    text = SOURCES["results"].read_text(encoding="utf-8")

    def pair(label):
        row = next(l for l in text.splitlines() if l.startswith(f"| {label} |"))
        return [int(t.strip().replace(",", "")) for t in row.strip().strip("|").split("|")[1:]]

    issued, held, empty, unknown = pair("추천"), pair("보류"), pair("목표 재고 0대 추천"), pair("목표 재고 미확인")
    extra = float(re.search(r"\| 평균 추가 직선거리 \| 기준 \| ([\d.]+)m", text).group(1))
    n = issued[0] + held[0]
    assert n == 190080 and empty == [12800, 5280]
    write_csv("recommendation-replay.csv", [
        dict(policy=p, requests=n, issued=issued[i], held=held[i], known_empty=empty[i], missing_target=unknown[i],
             known_positive=issued[i] - unknown[i] - empty[i], mean_extra_distance_m=extra if i else 0.0)
        for i, p in enumerate(["현재 양수 최근접", "CycleOn"])])

    # 9) 웹 QA와 갱신 중 응답 시간
    qa = json.loads(SOURCES["qa"].read_text(encoding="utf-8-sig"))["runs"]
    qr = [dict(location=r["label"], radius_m=r["radius"], nearby_stations=r["stations"], horizon=t["horizon_hours"],
               http=t["http"], cards=len(t["items"]), elapsed_ms=t["ms"]) for r in qa for t in r["rec"]]
    assert len(qr) == 48 and all(r["http"] == 200 and r["cards"] == 3 for r in qr)
    write_csv("web-qa.csv", qr)
    old = json.loads(SOURCES["before"].read_text(encoding="utf-8-sig"))["overlap"]
    new = json.loads(SOURCES["after"].read_text(encoding="utf-8-sig"))["overlap"]
    assert old["injected_pause_ms"] == new["injected_pause_ms"] == 350
    write_csv("api-overlap.csv", [dict(endpoint=k, pause_ms=350, before_ms=old["http"][k]["ms"], after_ms=new["http"][k]["ms"])
                                  for k in ("/v1/status", "/v1/predictions", "/v1/recommendations")])

    manifest = {k: dict(path=str(v.relative_to(OWNER if str(v).startswith(str(OWNER)) else REPO)).replace("\\", "/"),
                        sha256=sha(v) if v.is_file() else None) for k, v in SOURCES.items()}
    (ASSETS / "src" / "sources.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- 그림
def fig_horizon():
    hm = [r for r in asset("horizon-methods.csv") if r["split"] == "confirmation"]
    gain = asset("daily-gain.csv")
    fig, (a, b) = plt.subplots(1, 2, figsize=(WIDTH, 2.7), gridspec_kw=dict(width_ratios=[1.05, 1], wspace=0.55))
    style = {"선택 모델": dict(color=BLUE, marker="o", lw=1.8, z=4),
             "현재 재고 유지": dict(color=INK2, marker="s", lw=1.3, z=3),
             "최근 선형 추세": dict(color=GRAY, marker="^", lw=1.1, z=2),
             "전주 같은 시각": dict(color=GRAY_LIGHT, marker="D", lw=1.1, z=1)}
    for label, s in style.items():
        rs = sorted([r for r in hm if r["label"] == label], key=lambda r: int(r["horizon"]))
        y = [float(r["F1"]) * 100 for r in rs]
        a.plot([1, 2, 3], y, color=s["color"], marker=s["marker"], lw=s["lw"], ms=4.2, zorder=s["z"],
               markeredgecolor="white", markeredgewidth=0.6)
        name = "선택 모델" if label == "선택 모델" else label
        a.text(3.16, y[-1], name, va="center", fontsize=7.6, color=BLUE_DARK if label == "선택 모델" else INK)
    for h in (1, 2, 3):
        sel = next(r for r in hm if r["label"] == "선택 모델" and int(r["horizon"]) == h)
        per = next(r for r in hm if r["label"] == "현재 재고 유지" and int(r["horizon"]) == h)
        d = (float(sel["F1"]) - float(per["F1"])) * 100
        a.annotate(f"+{d:.2f}%p", (h, float(sel["F1"]) * 100), xytext=(0, 6), textcoords="offset points",
                   ha="center", fontsize=7.4, color=BLUE_DARK)
    a.set_xticks([1, 2, 3], ["1시간\nP53", "2시간\nP51", "3시간\nP48"])
    a.set_xlim(0.75, 3.15)
    a.set_ylim(38, 82)
    a.set_ylabel("F1 (%)")
    a.set_xlabel("예측 간격")
    grid(a)
    a.spines["right"].set_visible(False)
    panel(a, "a")

    for i, h in enumerate((1, 2, 3)):
        d = np.array([(float(r["model_F1"]) - float(r["persistence_F1"])) * 100 for r in gain if int(r["horizon"]) == h])
        bp = b.boxplot(d, positions=[i], widths=0.42, showfliers=False, patch_artist=True,
                       medianprops=dict(color=INK, lw=1.2), whiskerprops=dict(color=INK2, lw=0.7),
                       capprops=dict(color=INK2, lw=0.7), boxprops=dict(lw=0.7))
        bp["boxes"][0].set(facecolor="white", edgecolor=INK2)
        jitter = (np.arange(len(d)) * 0.61803398875 % 1 - 0.5) * 0.30
        b.scatter(i + jitter, d, s=7, color=BLUE_RAMP[i], alpha=0.85, linewidths=0, zorder=3)
        b.text(i, d.max() + 0.6, f"{(d > 0).sum()}/{len(d)}일 개선", ha="center", fontsize=7.3, color=INK)
    b.axhline(0, color=INK2, lw=0.7)
    b.set_xticks([0, 1, 2], ["1시간\nP51*", "2시간\nP51", "3시간\nP48"])
    b.set_xlim(-0.6, 2.6)
    b.set_ylabel("일별 F1 차이 (%p)")
    grid(b)
    panel(b, "b")
    return save(fig, "horizon-f1")


def fig_replay():
    rows = asset("recommendation-replay.csv")
    fig, ax = plt.subplots(figsize=(WIDTH, 1.75))
    cats = [("known_positive", "목표 정각 1대 이상", "#dfe3e8"), ("known_empty", "목표 정각 0대", ORANGE),
            ("missing_target", "목표 정각 재고 미확인", GRAY), ("held", "추천 보류", "white")]
    for y, r in zip((1, 0), rows):
        n = int(r["requests"])
        left = 0.0
        for key, label, c in cats:
            v = int(r[key]) / n * 100
            ax.barh(y, v, left=left, height=0.52, color=c, edgecolor=INK2 if key == "held" else "white",
                    linewidth=0.5 if key == "held" else 0.8, hatch="////" if key == "held" else None, zorder=2)
            if key == "known_positive":
                ax.text(left + 1.2, y, f"{int(r[key]):,}건 ({v:.2f}%)", va="center", fontsize=7.6, color=INK)
            if key == "known_empty":
                ax.annotate(f"0대 추천 {int(r[key]):,}건 ({v:.2f}%)", (left + v / 2, y + 0.26), xytext=(-6, 9),
                            textcoords="offset points", ha="right", fontsize=7.6, color=INK,
                            arrowprops=dict(arrowstyle="-", lw=0.6, color=INK2))
            left += v
    ax.set_yticks([1, 0], [rows[0]["policy"], "CycleOn\n(위험·거리 점수)"])
    ax.set_xlim(0, 100)
    ax.set_ylim(-0.45, 1.75)
    ax.xaxis.set_major_formatter(ticker.PercentFormatter(decimals=0))
    ax.set_xlabel(f"고정 추천 요청 {int(rows[0]['requests']):,}건 대비 비율")
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    handles = [Patch(facecolor=c, edgecolor=INK2 if k == "held" else "none", hatch="////" if k == "held" else None,
                     label=l, linewidth=0.5) for k, l, c in cats]
    ax.legend(handles=handles, ncol=4, loc="lower left", bbox_to_anchor=(0, 1.0), fontsize=7.4, handlelength=1.2,
              columnspacing=1.2)
    return save(fig, "recommendation-replay")


def fig_reliability():
    rel = asset("reliability.csv")
    fig, axes = plt.subplots(2, 3, figsize=(WIDTH, 3.9), sharex=True,
                             gridspec_kw=dict(height_ratios=[2.2, 1], hspace=0.22, wspace=0.18))
    for j, h in enumerate((1, 2, 3)):
        rs = sorted([r for r in rel if int(r["horizon"]) == h], key=lambda r: int(r["bin"]))
        x = np.array([float(r["mean_available_probability"]) for r in rs]) * 100
        y = np.array([float(r["actual_available_rate"]) for r in rs]) * 100
        lo = np.array([float(r["actual_rate_ci_low"]) for r in rs]) * 100
        hi = np.array([float(r["actual_rate_ci_high"]) for r in rs]) * 100
        a, b = axes[0, j], axes[1, j]
        a.plot([0, 100], [0, 100], color=GRAY_LIGHT, lw=0.8, zorder=1)
        a.errorbar(x, y, yerr=[np.maximum(0, y - lo), np.maximum(0, hi - y)],  # 7일 블록 부트스트랩 95% 구간 fmt="o-", color=BLUE_RAMP[j], ms=3.6, lw=1.2, elinewidth=0.8,
                   capsize=1.6, markeredgecolor="white", markeredgewidth=0.5, zorder=3)
        gap = np.max(np.abs(x - y))
        a.text(0.04, 0.96, f"{h}시간 · {rs[0]['model']}\n최대 |예측-관측| {gap:.1f}%p", transform=a.transAxes,
               va="top", fontsize=7.4)
        a.set_xlim(0, 100)
        a.set_ylim(0, 100)
        a.set_aspect("auto")
        grid(a, "both")
        share = np.array([float(r["share"]) for r in rs]) * 100
        centers = np.array([(float(r["left"]) + float(r["right"])) / 2 for r in rs]) * 100
        b.bar(centers, share, width=8.6, color=BLUE_RAMP[j], zorder=2)
        b.set_yscale("log")
        b.set_ylim(0.5, 150)
        b.yaxis.set_major_formatter(ticker.FuncFormatter(lambda v, _: f"{v:g}%"))
        b.text(centers[-1], share[-1] * 1.25, f"{share[-1]:.1f}%", ha="center", fontsize=7, color=INK)
        grid(b)
        b.set_xticks([0, 20, 40, 60, 80, 100])
        if j == 0:
            a.set_ylabel("실제 1대 이상 비율 (%)")
            b.set_ylabel("관측 비중")
            panel(a, "a")
            panel(b, "b")
        else:
            a.tick_params(labelleft=False)
            b.tick_params(labelleft=False)
    fig.text(0.5, 0.0, "예측한 가용 확률 (%)  ·  10%p 구간", ha="center", fontsize=8.5)
    return save(fig, "reliability")


def fig_strata():
    st = asset("depletion-strata.csv")
    fig, (a, b) = plt.subplots(1, 2, figsize=(WIDTH, 2.45), gridspec_kw=dict(width_ratios=[1, 1.15], wspace=0.62))
    for i, h in enumerate((1, 2, 3)):
        r = next(x for x in st if int(x["horizon"]) == h and x["method"] != "persistence")
        cz, nw = int(r["current_zero_positives"]), int(r["new_depletion_total"])
        tot = cz + nw
        y = 2 - i
        a.barh(y, cz / tot * 100, height=0.55, color=GRAY_LIGHT, edgecolor="white", zorder=2)
        a.barh(y, nw / tot * 100, left=cz / tot * 100, height=0.55, color=ORANGE, edgecolor="white", zorder=2)
        a.text(1.5, y, f"이미 0대 {cz / tot * 100:.0f}%", va="center", fontsize=7.4)
        a.text(99, y, f"{nw / tot * 100:.0f}%", va="center", ha="right", fontsize=7.4, color="white", fontweight="bold")
        a.text(101, y, f"{tot:,}", va="center", fontsize=7, color=INK2)
    a.set_yticks([2, 1, 0], ["1시간", "2시간", "3시간"])
    a.set_xlim(0, 100)
    a.xaxis.set_major_formatter(ticker.PercentFormatter(decimals=0))
    a.set_xlabel("목표 정각 0대 사례의 구성")
    a.tick_params(axis="y", length=0)
    a.spines["left"].set_visible(False)
    a.legend(handles=[Patch(color=GRAY_LIGHT, label="현재도 0대"), Patch(color=ORANGE, label="현재 1대 이상 → 새로 고갈")],
             loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, fontsize=7.2, handlelength=1.1)
    panel(a, "a", x=-0.13, y=1.13)

    x = np.arange(3)
    w = 0.36
    for k, (key, label, c) in enumerate([("persistence", "현재 재고 유지", GRAY), ("model", "선택 모델", BLUE)]):
        vals = []
        for h in (1, 2, 3):
            r = next(q for q in st if int(q["horizon"]) == h and ((q["method"] == "persistence") == (key == "persistence")))
            vals.append(int(r["new_depletion_tp"]) / int(r["new_depletion_total"]) * 100)
        bars = b.bar(x + (k - 0.5) * w, vals, width=w - 0.04, color=c, label=label, zorder=2)
        for bar, v in zip(bars, vals):
            b.text(bar.get_x() + bar.get_width() / 2, v + 0.6, f"{v:.1f}", ha="center", fontsize=7, color=INK)
    b.set_xticks(x, ["1시간\nP53", "2시간\nP51", "3시간\nP48"])
    b.set_ylabel("새로 고갈된 사례 재현율 (%)")
    b.set_ylim(0, max(30, b.get_ylim()[1] * 1.12))
    grid(b)
    b.legend(loc="upper left", ncol=1, fontsize=7.2)
    panel(b, "b", x=-0.13, y=1.13)
    return save(fig, "depletion-strata")


def fig_feature_gain():
    fg = asset("feature-gain.csv")
    order = [r["label"] for r in sorted([r for r in fg if int(r["horizon"]) == 1], key=lambda r: -float(r["gain_share"]))]
    fig, ax = plt.subplots(figsize=(WIDTH * 0.78, 2.55))
    hgt = 0.26
    for j, h in enumerate((1, 2, 3)):
        for i, lab in enumerate(order):
            r = next(x for x in fg if int(x["horizon"]) == h and x["label"] == lab)
            v = float(r["gain_share"]) * 100
            y = len(order) - 1 - i + (1 - j) * hgt
            ax.barh(y, v, height=hgt - 0.03, color=BLUE_RAMP[j], zorder=2,
                    label=f"{h}시간 · {r['model']}" if i == 0 else None)
            ax.text(v * 1.12, y, f"{v:.1f}%" if v >= 1 else f"{v:.2f}%", va="center", fontsize=6.6, color=INK)
    ax.set_xscale("log")
    ax.set_xlim(0.01, 400)
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(lambda v, _: f"{v:g}%"))
    ax.set_yticks(range(len(order))[::-1], order)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_xlabel("LightGBM gain 비중 (로그 축)")
    grid(ax, "x")
    ax.legend(loc="lower right", fontsize=7.2)
    return save(fig, "feature-gain")


def fig_experiments():
    ex = asset("experiment-families.csv")
    fig, axes = plt.subplots(1, 3, figsize=(WIDTH, 2.65), sharey=True, gridspec_kw=dict(wspace=0.12))
    y = np.arange(len(ex))[::-1]
    specs = [("F1", "F1 (%) →", 100, "{:.2f}"), ("AP", "평균 정밀도 AP (%) →", 100, "{:.2f}"),
             ("Brier", "← Brier 점수", 1, "{:.4f}")]
    for ax, (key, label, scale, fmt) in zip(axes, specs):
        v = np.array([float(r[key]) * scale for r in ex])
        best = int(np.argmin(v) if key == "Brier" else np.argmax(v))
        for i, (yy, vv) in enumerate(zip(y, v)):
            sel = ex[i]["id"] == "older_weekly_complete3_h1"
            c = BLUE if sel else (ORANGE if ex[i]["algorithm"] != "LightGBM" else INK2)
            ax.plot([v.min() - (v.max() - v.min()) * 0.15, vv], [yy, yy], color=GRID, lw=0.8, zorder=1)
            ax.scatter(vv, yy, s=26 if sel else 18, color=c, zorder=3, edgecolors="white", linewidths=0.5,
                       marker="o" if ex[i]["algorithm"] == "LightGBM" else "D")
            if i == best:
                ax.text(vv, yy + 0.38, fmt.format(vv), ha="center", fontsize=6.8, color=INK)
        pad = (v.max() - v.min()) * 0.15
        ax.set_xlim(v.min() - pad, v.max() + pad)
        ax.set_xlabel(label)
        ax.tick_params(axis="y", length=0)
        ax.spines["left"].set_visible(False)
        ax.xaxis.set_major_locator(ticker.MaxNLocator(4))
    axes[0].set_yticks(y, [r["experiment"] for r in ex])
    for ax in axes:
        ax.axhline(y[5] - 0.5, color=GRAY_LIGHT, lw=0.6)
    handles = [Line2D([], [], marker="o", ls="", color=INK2, label="LightGBM"),
               Line2D([], [], marker="D", ls="", color=ORANGE, label="다른 학습기"),
               Line2D([], [], marker="o", ls="", color=BLUE, label="선택(P53)")]
    axes[2].legend(handles=handles, loc="lower right", fontsize=7, handletextpad=0.2)
    return save(fig, "experiment-families")


def fig_daily():
    daily = asset("daily-f1.csv")
    names = ["P51", "P51 가중", "XGBoost", "P53"]
    col = {"P51": INK2, "P51 가중": ORANGE, "XGBoost": AQUA, "P53": BLUE}
    by = {n: {r["date"]: float(r["F1"]) * 100 for r in daily if r["model"] == n} for n in names}
    dates = sorted(by["P51"])
    fig, (a, b) = plt.subplots(1, 2, figsize=(WIDTH, 2.6), gridspec_kw=dict(width_ratios=[1.25, 1], wspace=0.35))
    for i, n in enumerate(names):
        d = np.array([by[n][x] for x in dates])
        bp = a.boxplot(d, positions=[i], widths=0.45, showfliers=False, patch_artist=True,
                       medianprops=dict(color=INK, lw=1.2), whiskerprops=dict(color=INK2, lw=0.7),
                       capprops=dict(color=INK2, lw=0.7), boxprops=dict(lw=0.7))
        bp["boxes"][0].set(facecolor="white", edgecolor=INK2)
        jit = (np.arange(len(d)) * 0.61803398875 % 1 - 0.5) * 0.32
        a.scatter(i + jit, d, s=6, color=col[n], alpha=0.8, linewidths=0, zorder=3)
        a.text(i, np.median(d) , "", fontsize=6)
    a.set_xticks(range(4), names)
    a.set_ylabel("일별 F1 (%)")
    grid(a)
    panel(a, "a")
    top = max(by[n][x] - by["P51"][x] for n in names[1:] for x in dates)
    for i, n in enumerate(names[1:]):
        d = np.array([by[n][x] - by["P51"][x] for x in dates])
        bp = b.boxplot(d, positions=[i], widths=0.45, showfliers=False, patch_artist=True,
                       medianprops=dict(color=INK, lw=1.2), whiskerprops=dict(color=INK2, lw=0.7),
                       capprops=dict(color=INK2, lw=0.7), boxprops=dict(lw=0.7))
        bp["boxes"][0].set(facecolor="white", edgecolor=INK2)
        jit = (np.arange(len(d)) * 0.61803398875 % 1 - 0.5) * 0.32
        b.scatter(i + jit, d, s=6, color=col[n], alpha=0.85, linewidths=0, zorder=3)
        b.text(i, top + 0.15, f"높은 날 {(d > 0).sum()}/{len(d)}", ha="center", fontsize=7, color=INK)
    b.axhline(0, color=INK2, lw=0.7)
    b.set_xticks(range(3), names[1:])
    b.set_ylabel("같은 날 P51 대비 F1 차이 (%p)")
    grid(b)
    panel(b, "b")
    return save(fig, "daily-f1-boxplot")


def fig_tradeoffs():
    ops = asset("model-operating-points.csv")
    col = {"P51": INK2, "P51 가중": ORANGE, "XGBoost": AQUA, "P53": BLUE}
    off = {"P51": (16, -16, "left"), "P51 가중": (-9, 0, "right"), "XGBoost": (18, -1, "left"), "P53": (8, 24, "left")}
    fig, ax = plt.subplots(figsize=(WIDTH * 0.62, 2.6))
    for r in ops:
        x, y = int(r["positive_FP"]) / 1000, int(r["new_TP"]) / int(r["new_total"]) * 100
        ax.scatter(x, y, s=34, color=col[r["model"]], zorder=3, edgecolors="white", linewidths=0.6)
        dx, dy, ha = off[r["model"]]
        ax.annotate(f"{r['model']}  (F1 {float(r['F1']) * 100:.2f}%)", (x, y), xytext=(dx, dy),
                    textcoords="offset points", ha=ha, va="center", fontsize=7.3,
                    arrowprops=None if r["model"] == "P51 가중" else dict(arrowstyle="-", lw=0.5, color=INK2))
    ax.set_xlabel("현재 1대 이상인 곳의 오경보 (천 건)")
    ax.set_ylabel("신규 고갈 재현율 (%)")
    ax.set_xlim(20, 60)
    ax.set_ylim(14, 34)
    grid(ax, "both")
    return save(fig, "model-tradeoffs")


def fig_data_overview():
    st = read_csv(EDA / "대여소별관측과0대비율.csv")
    hr = read_csv(EDA / "시간대별위험.csv")
    fig = plt.figure(figsize=(WIDTH, 3.35))
    gs = fig.add_gridspec(2, 2, width_ratios=[1.2, 1], hspace=0.62, wspace=0.28)
    m = fig.add_subplot(gs[:, 0])
    lat = np.array([float(r["latitude"]) for r in st])
    lon = np.array([float(r["longitude"]) for r in st])
    z = np.array([float(r["zero_fraction"]) for r in st]) * 100
    ok = (lat > 37.3) & (lat < 37.8) & (lon > 126.7) & (lon < 127.3)
    order = np.argsort(z[ok])
    cmap = colors.LinearSegmentedColormap.from_list("seq", BLUE_SEQ[1:])
    sc = m.scatter(lon[ok][order], lat[ok][order], c=z[ok][order], s=2.2, cmap=cmap,
                   norm=colors.PowerNorm(0.5, vmin=0, vmax=60), linewidths=0, rasterized=True)
    m.set_aspect(1 / math.cos(math.radians(37.55)))
    m.set_xticks([])
    m.set_yticks([])
    for s in m.spines.values():
        s.set_visible(False)
    cb = fig.colorbar(sc, ax=m, orientation="horizontal", fraction=0.045, pad=0.02, aspect=30)
    cb.set_label("관측 시간 중 0대 비율 (%)", fontsize=7.6)
    cb.ax.tick_params(labelsize=7, length=2)
    cb.outline.set_linewidth(0.4)
    # 축척 막대 5 km
    km = 5 / (111.32 * math.cos(math.radians(37.55)))
    x0, y0 = lon[ok].min() + 0.005, lat[ok].min() + 0.005
    m.plot([x0, x0 + km], [y0, y0], color=INK, lw=1.2)
    m.text(x0 + km / 2, y0 + 0.006, "5 km", ha="center", fontsize=7)
    m.text(0.0, 1.0, f"대여소 {ok.sum():,}곳", transform=m.transAxes, fontsize=7.4, va="top")
    panel(m, "a", x=0.0, y=1.02)
    m.texts[-1].set_ha("left")

    a = fig.add_subplot(gs[0, 1])
    h = [int(r["hour"]) for r in hr]
    a.plot(h, [float(r["next_zero_rate"]) * 100 for r in hr], color=INK2, marker="s", ms=2.6, lw=1.1)
    a.plot(h, [float(r["transition_rate"]) * 100 for r in hr], color=ORANGE, marker="o", ms=2.6, lw=1.3)
    a.text(23.5, float(hr[-1]["next_zero_rate"]) * 100 + 0.9, "1시간 뒤 0대", fontsize=7, ha="right")
    a.text(23.5, float(hr[-1]["transition_rate"]) * 100 - 1.9, "현재 1대 이상 중 1시간 뒤 0대", fontsize=7,
           ha="right", color=INK)
    a.set_xticks([0, 6, 12, 18, 23])
    a.set_xlim(-0.5, 23.5)
    a.set_ylim(0, 13)
    a.set_xlabel("기준 시각 (시)")
    a.set_ylabel("비율 (%)")
    grid(a)
    panel(a, "b")

    c = fig.add_subplot(gs[1, 1])
    zh = np.sort(np.array([float(r["observed_hours"]) * float(r["zero_fraction"]) for r in st]))[::-1]
    cum = np.concatenate([[0], np.cumsum(zh) / zh.sum() * 100])
    xs = np.linspace(0, 100, len(cum))
    c.plot(xs, cum, color=BLUE, lw=1.5)
    c.plot([0, 100], [0, 100], color=GRAY_LIGHT, lw=0.8)
    k = int(round(len(zh) * 0.1))
    c.scatter([10], [cum[k]], s=14, color=BLUE, zorder=3)
    c.annotate(f"상위 10% 대여소가\n0대 시간의 {cum[k]:.0f}%", (10, cum[k]), xytext=(34, -10), textcoords="offset points",
               fontsize=7, arrowprops=dict(arrowstyle="-", lw=0.5, color=INK2))
    c.set_xlim(0, 100)
    c.set_ylim(0, 100)
    c.set_xlabel("0대 시간이 많은 순 대여소 누적 (%)")
    c.set_ylabel("0대 시간 누적 (%)")
    grid(c, "both")
    panel(c, "c")
    return save(fig, "data-overview")


def fig_timeline():
    from datetime import date
    import matplotlib.dates as mdates
    phases = [(date(2022, 1, 1), date(2025, 1, 1), "학습", "2022~2024 재고·좌표·예보", BLUE_SEQ[3]),
              (date(2025, 1, 1), date(2025, 3, 1), "확률 보정", "", BLUE_SEQ[4]),
              (date(2025, 3, 1), date(2025, 5, 1), "기준·정책 선택", "", BLUE_SEQ[5]),
              (date(2025, 5, 1), date(2025, 7, 1), "개발 확인", "", BLUE_SEQ[6]),
              (date(2025, 7, 1), date(2026, 1, 1), "동결 후 평가", "고정 요청 재생", ORANGE)]
    fig, ax = plt.subplots(figsize=(WIDTH, 1.45))
    for i, (s, e, name, sub, c) in enumerate(phases):
        ax.barh(0, (e - s).days, left=mdates.date2num(s), height=0.42, color=c, edgecolor="white", lw=1.0)
        mid = mdates.date2num(s) + (e - s).days / 2
        if i == 0:
            ax.text(mid, 0, f"{name}  ·  {sub}", ha="center", va="center", fontsize=7.6, color="white")
        elif i == 4:
            ax.text(mid, 0, name, ha="center", va="center", fontsize=7.4, color="white")
        else:
            dx, dy, ha = {1: (-14, 10, "right"), 2: (0, 24, "center"), 3: (14, 10, "left")}[i]
            ax.annotate(f"{name} ({s.month}~{e.month - 1}월)", (mid, 0.21), xytext=(dx, dy), textcoords="offset points",
                        ha=ha, fontsize=7.2, arrowprops=dict(arrowstyle="-", lw=0.5, color=INK2))
    fz = mdates.date2num(date(2025, 7, 1))
    ax.plot([fz, fz], [-0.34, 0.34], color=INK, lw=1.0)
    ax.text(fz, -0.42, "모델·임계값·추천 정책 동결", ha="center", va="top", fontsize=7.2)
    ax.set_ylim(-0.75, 0.75)
    ax.set_yticks([])
    ax.xaxis.set_major_locator(mdates.YearLocator())
    ax.xaxis.set_minor_locator(mdates.MonthLocator((1, 4, 7, 10)))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax.set_xlim(mdates.date2num(date(2021, 12, 1)), mdates.date2num(date(2026, 1, 20)))
    ax.spines["left"].set_visible(False)
    return save(fig, "evaluation-timeline")


def fig_web_qa():
    qa = asset("web-qa.csv")
    locs = list(dict.fromkeys(r["location"] for r in qa))
    short = [l.replace("서울특별시청", "서울시청").replace("서울대입구역", "서울대입구") for l in locs]
    radius = [500, 1000, 1500]
    v = np.full((3, len(locs)), np.nan)
    for r in qa:
        v[radius.index(int(r["radius_m"])), locs.index(r["location"])] = int(r["nearby_stations"])
    fig, (a, b) = plt.subplots(2, 1, figsize=(WIDTH, 3.2), gridspec_kw=dict(height_ratios=[1.25, 1], hspace=0.55))
    cmap = colors.LinearSegmentedColormap.from_list("seq", BLUE_SEQ[:7])
    cmap.set_bad("white")
    a.imshow(np.ma.masked_invalid(v), cmap=cmap, aspect="auto", vmin=0, vmax=100)
    for i in range(3):
        for j in range(len(locs)):
            x = v[i, j]
            if np.isnan(x):
                a.text(j, i, "미시험", ha="center", va="center", fontsize=6.5, color=GRAY)
            else:
                a.text(j, i, f"{int(x)}", ha="center", va="center", fontsize=7.6, color="white" if x > 45 else INK)
    a.set_xticks(range(len(locs)), short, fontsize=7.4)
    a.set_yticks(range(3), ["500 m", "1,000 m", "1,500 m"])
    a.set_xticks(np.arange(-0.5, len(locs), 1), minor=True)
    a.set_yticks(np.arange(-0.5, 3, 1), minor=True)
    a.grid(which="minor", color=GRID, lw=0.6)
    a.tick_params(which="both", length=0)
    for s in a.spines.values():
        s.set_visible(False)
    a.set_ylabel("탐색 반경")
    panel(a, "a")

    mk = {500: ("o", BLUE), 1000: ("s", ORANGE), 1500: ("D", AQUA)}
    for r in qa:
        j = locs.index(r["location"])
        off = (int(r["horizon"]) - 2) * 0.12 + (radius.index(int(r["radius_m"])) - 1) * 0.04
        m, c = mk[int(r["radius_m"])]
        b.scatter(j + off, float(r["elapsed_ms"]), marker=m, s=12, color=c, linewidths=0, zorder=3)
    b.set_xticks(range(len(locs)), short, fontsize=7.4)
    b.set_xlim(-0.5, len(locs) - 0.5)
    b.set_ylim(0, max(float(r["elapsed_ms"]) for r in qa) * 1.5)
    b.set_ylabel("추천 응답 (ms)")
    grid(b)
    b.legend(handles=[Line2D([], [], marker=mk[k][0], ls="", color=mk[k][1], label=f"{k:,} m") for k in radius],
             ncol=3, loc="upper right", fontsize=7)
    panel(b, "b")
    return save(fig, "web-qa-matrix")


def fig_api_overlap():
    rows = asset("api-overlap.csv")
    label = {"/v1/status": "상태 조회\n/v1/status", "/v1/predictions": "확률 예측\n/v1/predictions",
             "/v1/recommendations": "대여소 추천\n/v1/recommendations"}
    fig, ax = plt.subplots(figsize=(WIDTH * 0.7, 1.9))
    for i, r in enumerate(rows):
        y = len(rows) - 1 - i
        b0, a0 = float(r["before_ms"]), float(r["after_ms"])
        ax.annotate("", (a0, y), (b0, y), arrowprops=dict(arrowstyle="-|>", lw=0.8, color=GRAY, shrinkA=4, shrinkB=4,
                                                          mutation_scale=8))
        ax.scatter(b0, y, s=28, color=GRAY, zorder=3, label="수정 전" if i == 0 else None)
        ax.scatter(a0, y, s=28, color=BLUE, zorder=3, label="수정 후" if i == 0 else None)
        ax.text(b0 * 1.12, y, f"{b0:.1f}", va="center", fontsize=7.2)
        ax.text(a0 / 1.12, y, f"{a0:.1f}", va="center", ha="right", fontsize=7.2)
    ax.axvline(float(rows[0]["pause_ms"]), color=GRID, lw=0.8, zorder=0)
    ax.text(float(rows[0]["pause_ms"]), len(rows) - 0.45, "주입한 대기 350 ms", fontsize=6.8, ha="center", color=INK2)
    ax.set_xscale("log")
    ax.set_xlim(2, 2000)
    ax.xaxis.set_major_formatter(ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax.set_yticks(range(len(rows))[::-1], [label[r["endpoint"]] for r in rows], fontsize=7.4)
    ax.set_ylim(-0.6, len(rows) - 0.2)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_xlabel("응답 시간 (ms, 로그 축)")
    grid(ax, "x")
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, fontsize=7.2)
    return save(fig, "api-overlap")


FIGURES = [fig_horizon, fig_replay, fig_reliability, fig_strata, fig_feature_gain, fig_experiments, fig_daily,
           fig_tradeoffs, fig_data_overview, fig_timeline, fig_web_qa, fig_api_overlap]

if __name__ == "__main__":
    setup()
    if "--extract" in sys.argv:
        extract()
    only = [a for a in sys.argv[1:] if not a.startswith("--")]
    for fn in FIGURES:
        if not only or fn.__name__ in only:
            print(fn.__name__, "->", fn().name)

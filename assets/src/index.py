"""assets/figure-index.json을 다시 만든다: 그림마다 집계 CSV, 생성 코드, 원본 출처와 SHA-256.

    python assets/src/index.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1]

FIGURES = [
    # (그림, 집계 CSV 또는 None, 생성 함수, 원본 키)
    ("system-architecture.png", None, "diagrams.py:architecture", ["code"]),
    ("model-pipeline.png", None, "diagrams.py:pipeline", ["code"]),
    ("horizon-f1.png", ["horizon-methods.csv", "daily-gain.csv"], "plots.py:fig_horizon", ["fixed", "metricP", "baselineDays"]),
    ("recommendation-replay.png", ["recommendation-replay.csv"], "plots.py:fig_replay", ["results"]),
    ("reliability.png", ["reliability.csv"], "plots.py:fig_reliability", ["bins"]),
    ("depletion-strata.png", ["depletion-strata.csv"], "plots.py:fig_strata", ["fixed", "metricP"]),
    ("feature-gain.png", ["feature-gain.csv"], "plots.py:fig_feature_gain", ["release"]),
    ("experiment-families.png", ["experiment-families.csv"], "plots.py:fig_experiments", ["reg"]),
    ("daily-f1-boxplot.png", ["daily-f1.csv"], "plots.py:fig_daily", ["dayP", "dayW", "dayX", "metricP", "metricW", "metricX"]),
    ("model-tradeoffs.png", ["model-operating-points.csv"], "plots.py:fig_tradeoffs", ["metricP", "metricW", "metricX"]),
    ("data-overview.png", None, "plots.py:fig_data_overview", ["eda"]),
    ("evaluation-timeline.png", None, "plots.py:fig_timeline", ["results"]),
    ("web-qa-matrix.png", ["web-qa.csv"], "plots.py:fig_web_qa", ["qa"]),
    ("api-overlap.png", ["api-overlap.csv"], "plots.py:fig_api_overlap", ["before", "after"]),
    ("cycleon-recommendation.png", None, "화면 캡처 (2026-12-04 13:18, 연구실 Chrome)", []),
    ("service-search.png", None, "화면 캡처 (2026-12-04 13:29, 연구실 Chrome)", []),
    ("service-detail.png", None, "화면 캡처 (2026-12-04 13:29, 연구실 Chrome)", []),
]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    sources = json.loads((ASSETS / "src" / "sources.json").read_text(encoding="utf-8"))
    sources["eda"] = {"path": "모델개발/experiments/20261020_후속실험_v4/E2E/02_탐색 (저장소 포함)", "sha256": None}
    sources["code"] = {"path": "frontend/main.js, backend/README.md, backend/app/services/ai_relay.py, "
                               "backend/app/clients/ai.py, 모델개발/team_model/service.py", "sha256": None}
    figures = []
    for image, data, generator, keys in FIGURES:
        entry = {"image": image, "image_sha256": sha(ASSETS / image), "generator": generator, "source_keys": keys}
        if data:
            entry["data"] = [{"file": d, "sha256": sha(ASSETS / d)} for d in data]
        figures.append(entry)
    out = {"note": "그래프는 assets/src의 matplotlib 코드로 생성. 원본 평가 파일은 소유자 PC에만 있고 집계 CSV만 저장소에 둔다.",
           "sources": sources, "figures": figures}
    (ASSETS / "figure-index.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

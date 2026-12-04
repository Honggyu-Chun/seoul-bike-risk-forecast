"""README·Wiki 그림의 공통 스타일.

논문 그림 형식을 따른다. 그림 안에는 제목을 넣지 않고(설명은 Markdown 캡션),
여러 패널은 (a), (b)로 구분한다. 색은 선택 모델 1색 + 비교 기준 회색을 기본으로 하고,
범주가 더 필요할 때만 주황·청록을 쓴다.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ASSETS = Path(__file__).resolve().parents[1]

# 색: 검증된 기본 팔레트의 앞 세 슬롯 + 회색 계열
BLUE = "#257de0"       # 선택 모델(CycleOn)
BLUE_DARK = "#1757ac"  # 같은 색상의 진한 단계(강조선·텍스트 옆 표식)
ORANGE = "#f47230"     # 두 번째 비교 대상
AQUA = "#00b894"       # 세 번째 비교 대상
GRAY = "#8a8a8a"       # 단순 기준(현재 재고 유지 등)
GRAY_LIGHT = "#c9c9c9"
INK = "#191919"
INK2 = "#555555"
GRID = "#e7e7e7"
# 순서형(1·2·3시간) 파란 단계
BLUE_RAMP = ["#84b9f3", "#338ced", "#1757ac"]
# 연속 크기(히트맵·지도)용 파란 단계
BLUE_SEQ = ["#eaf3fe", "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]

WIDTH = 7.0  # inch, 논문 2단 전체 폭 기준
DPI = 220


def _font() -> str:
    for path, name in [
        ("C:/Windows/Fonts/NanumGothic.ttf", "NanumGothic"),
        ("C:/Windows/Fonts/malgun.ttf", "Malgun Gothic"),
    ]:
        if Path(path).exists():
            font_manager.fontManager.addfont(path)
            bold = path.replace(".ttf", "Bold.ttf") if "Nanum" in path else path.replace(".ttf", "bd.ttf")
            if Path(bold).exists():
                font_manager.fontManager.addfont(bold)
            return name
    return "DejaVu Sans"


def setup() -> None:
    plt.rcParams.update({
        "font.family": _font(),
        "font.size": 8.5,
        "axes.titlesize": 8.5,
        "axes.labelsize": 8.5,
        "xtick.labelsize": 7.8,
        "ytick.labelsize": 7.8,
        "legend.fontsize": 7.8,
        "axes.unicode_minus": False,
        "axes.edgecolor": INK2,
        "axes.linewidth": 0.6,
        "axes.labelcolor": INK,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "xtick.color": INK2,
        "ytick.color": INK2,
        "xtick.labelcolor": INK,
        "ytick.labelcolor": INK,
        "xtick.major.width": 0.6,
        "ytick.major.width": 0.6,
        "xtick.major.size": 2.5,
        "ytick.major.size": 2.5,
        "xtick.direction": "out",
        "ytick.direction": "out",
        "text.color": INK,
        "legend.frameon": False,
        "legend.handlelength": 1.6,
        "lines.linewidth": 1.4,
        "lines.markersize": 4,
        "savefig.facecolor": "white",
        "figure.facecolor": "white",
        "svg.fonttype": "none",
    })


def grid(ax, axis: str = "y") -> None:
    ax.set_axisbelow(True)
    ax.grid(axis=axis, color=GRID, linewidth=0.5)


def panel(ax, label: str, x: float = -0.02, y: float = 1.04) -> None:
    """패널 번호 (a), (b)를 축 왼쪽 위에 붙인다."""
    ax.text(x, y, f"({label})", transform=ax.transAxes, fontsize=9, fontweight="bold",
            ha="right", va="bottom")


def save(fig, name: str) -> Path:
    out = ASSETS / f"{name}.png"
    fig.savefig(out, dpi=DPI, bbox_inches="tight", pad_inches=0.04)
    plt.close(fig)
    return out

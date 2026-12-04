"""시스템 구조와 모델 추론 경로 도식(논문 그림 형식).

    python assets/src/diagrams.py

구성 요소와 연결은 다음 코드에서 확인한 내용만 그린다.
  frontend/main.js, backend/README.md, backend/app/services/ai_relay.py,
  backend/app/clients/ai.py, 모델개발/team_model/service.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Ellipse, FancyArrowPatch, FancyBboxPatch, Polygon, Rectangle

sys.path.insert(0, str(Path(__file__).resolve().parent))
from figstyle import BLUE, BLUE_DARK, GRAY, INK, INK2, ORANGE, WIDTH, save, setup  # noqa: E402

EDGE = "#333333"
FILL = "white"
FILL_EXT = "#f2f2f2"
FILL_KEY = "#eaf3fe"


def canvas(w, h, xmax=100.0, ymax=None):
    fig = plt.figure(figsize=(w, h))
    ax = fig.add_axes([0, 0, 1, 1])
    ymax = ymax or xmax * h / w
    ax.set_xlim(0, xmax)
    ax.set_ylim(0, ymax)
    ax.axis("off")
    return fig, ax


def box(ax, x, y, w, h, title, sub="", fill=FILL, edge=EDGE, lw=0.7, title_size=7.8, sub_size=6.8, bold=True):
    ax.add_patch(Rectangle((x, y), w, h, facecolor=fill, edgecolor=edge, linewidth=lw, zorder=3))
    if sub:
        ax.text(x + w / 2, y + h * 0.64, title, ha="center", va="center", fontsize=title_size,
                fontweight="bold" if bold else "normal", zorder=4)
        ax.text(x + w / 2, y + h * 0.29, sub, ha="center", va="center", fontsize=sub_size, color=INK2,
                zorder=4, linespacing=1.25)
    else:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center", fontsize=title_size,
                fontweight="bold" if bold else "normal", zorder=4)
    return dict(x=x, y=y, w=w, h=h, cx=x + w / 2, cy=y + h / 2, top=y + h, right=x + w)


def cylinder(ax, x, y, w, h, title, sub=""):
    e = h * 0.18
    ax.add_patch(Ellipse((x + w / 2, y + e / 2), w, e, facecolor=FILL, edgecolor=EDGE, linewidth=0.7, zorder=3))
    ax.add_patch(Rectangle((x, y + e / 2), w, h - e, facecolor=FILL, edgecolor="none", zorder=3.1))
    ax.plot([x, x], [y + e / 2, y + h - e / 2], color=EDGE, lw=0.7, zorder=3.2)
    ax.plot([x + w, x + w], [y + e / 2, y + h - e / 2], color=EDGE, lw=0.7, zorder=3.2)
    ax.add_patch(Ellipse((x + w / 2, y + h - e / 2), w, e, facecolor=FILL, edgecolor=EDGE, linewidth=0.7, zorder=3.3))
    ax.text(x + w / 2, y + h * 0.52, title, ha="center", va="center", fontsize=7.8, fontweight="bold", zorder=5)
    ax.text(x + w / 2, y + h * 0.27, sub, ha="center", va="center", fontsize=6.8, color=INK2, zorder=5)
    return dict(x=x, y=y, w=w, h=h, cx=x + w / 2, cy=y + h / 2, top=y + h, right=x + w)


def group(ax, x, y, w, h, label):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.2", facecolor="none",
                                edgecolor=GRAY, linewidth=0.7, linestyle=(0, (4, 2.5)), zorder=1))
    ax.text(x + 1.0, y + h - 1.1, label, ha="left", va="top", fontsize=7.4, fontweight="bold", color=INK2, zorder=2)


def arrow(ax, a, b, kind="call", both=False, rad=0.0, color=None, lw=0.8):
    style = ("<|-|>" if both else "-|>")
    ls = "-" if kind == "call" else (0, (3, 2))
    c = color or (INK if kind == "call" else INK2)
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle=style, mutation_scale=7, linewidth=lw, color=c, linestyle=ls,
                                 shrinkA=0, shrinkB=0, connectionstyle=f"arc3,rad={rad}", zorder=2))


def label(ax, x, y, text, ha="center", va="center", size=6.6, color=INK2, bg=True):
    ax.text(x, y, text, ha=ha, va=va, fontsize=size, color=color, zorder=6, linespacing=1.2,
            bbox=dict(facecolor="white", edgecolor="none", pad=0.6) if bg else None)


def step(ax, x, y, n):
    ax.add_patch(plt.Circle((x, y), 1.25, facecolor=INK, edgecolor="none", zorder=7))
    ax.text(x, y - 0.05, str(n), ha="center", va="center", fontsize=6.4, color="white", fontweight="bold", zorder=8)


def architecture():
    fig, ax = canvas(WIDTH, 3.75, 100, 53.6)
    # 묶음
    group(ax, 0.8, 17.0, 21.0, 31.0, "사용자 브라우저")
    group(ax, 25.0, 17.0, 31.5, 31.0, "앱 서버")
    group(ax, 60.0, 11.0, 39.2, 37.0, "연구실 PC · CycleOn 모델 API")
    group(ax, 0.8, 0.4, 98.4, 10.0, "외부 공공 API")

    web = box(ax, 3.0, 30.0, 16.6, 10.0, "웹 프론트엔드", "검색 · 지도 · 추천 카드\n대여소 상세")
    sdk = box(ax, 3.0, 20.0, 16.6, 6.0, "카카오 지도 SDK", bold=False, title_size=7.0)
    be = box(ax, 27.5, 30.0, 26.5, 10.0, "앱 백엔드 (FastAPI)", "기준 정각 확인 · 응답 중계\n계정 · 즐겨찾기")
    db = cylinder(ax, 27.5, 18.6, 12.0, 8.6, "PostgreSQL", "대여소 · 재고 · 회원")
    col = box(ax, 42.0, 19.0, 12.0, 7.6, "재고 수집기", "앱 DB용", title_size=7.4)

    api = box(ax, 62.5, 35.6, 34.2, 7.6, "모델 API (FastAPI)", "/v1/status · /v1/predictions · /v1/recommendations")
    pre = box(ax, 62.5, 24.6, 16.4, 8.6, "정각별 사전 계산", "LightGBM 0대 확률\n1h P53 · 2h P51 · 3h P48", fill=FILL_KEY)
    rank = box(ax, 80.3, 24.6, 16.4, 8.6, "추천 정렬", "위험 + 0.05 × 거리/반경\n추천 1 + 대안 2", fill=FILL_KEY)
    inp = box(ax, 62.5, 12.6, 34.2, 9.2, "정각 입력 수집 · 검수",
              "재고 이력(최대 671 h) · 대여소 좌표\n기준 시각 이전에 발표된 기상 예보")

    kakao = box(ax, 3.0, 1.2, 21.0, 4.8, "카카오 지도 · 로컬 API", fill=FILL_EXT, bold=False, title_size=7.0)
    seoul = box(ax, 33.0, 1.2, 30.0, 4.8, "서울 열린데이터광장 · 따릉이 실시간 대여정보", fill=FILL_EXT, bold=False,
                title_size=7.0)
    kma = box(ax, 70.0, 1.2, 26.7, 4.8, "기상청 API허브 · 초단기예보 격자", fill=FILL_EXT, bold=False, title_size=7.0)

    # 조회 경로 (실선, 번호 = 추천 조회 순서)
    arrow(ax, (web["right"], 35.0), (be["x"], 35.0), both=True)
    label(ax, 23.3, 37.1, "REST /api")
    step(ax, 23.3, 33.0, 1)
    arrow(ax, (be["right"], 37.5), (api["x"], 39.4), both=True)
    label(ax, 58.2, 32.6, "SSH 터널\n서비스 토큰")
    step(ax, 58.2, 41.6, 2)
    arrow(ax, (pre["cx"], pre["top"]), (pre["cx"], api["y"]))
    arrow(ax, (rank["cx"], rank["top"]), (rank["cx"], api["y"]), both=True)
    arrow(ax, (pre["right"], pre["cy"]), (rank["x"], rank["cy"]))
    step(ax, 88.5, 34.7, 3)
    arrow(ax, (db["cx"], db["top"]), (db["cx"], be["y"]), both=True)
    arrow(ax, (be["x"], be["y"] + 1.5), (kakao["right"] - 1.0, kakao["top"]), rad=0.0)
    label(ax, 24.6, 13.2, "장소 검색")
    arrow(ax, (16.5, kakao["top"]), (16.5, sdk["y"]), kind="data")
    label(ax, 16.0, 13.2, "지도 로드", ha="right")

    # 수집 경로 (점선)
    arrow(ax, (col["x"], col["cy"]), (db["right"], col["cy"]), kind="data")
    arrow(ax, (col["cx"] - 1.0, seoul["top"]), (col["cx"] - 1.0, col["y"]), kind="data")
    arrow(ax, (seoul["right"] - 2.0, seoul["top"]), (inp["x"] + 2.0, inp["y"]), kind="data")
    arrow(ax, (kma["cx"] + 3.0, kma["top"]), (kma["cx"] + 3.0, inp["y"]), kind="data")
    arrow(ax, (pre["cx"], inp["top"]), (pre["cx"], pre["y"]), kind="data")

    # 범례
    lx, ly = 61.0, 51.6
    ax.add_line(Line2D([lx, lx + 4], [ly, ly], color=INK, lw=0.8))
    ax.text(lx + 5, ly, "조회 요청 · 응답", va="center", fontsize=6.8)
    ax.add_line(Line2D([lx + 18, lx + 22], [ly, ly], color=INK2, lw=0.8, ls=(0, (3, 2))))
    ax.text(lx + 23, ly, "주기 수집", va="center", fontsize=6.8)
    step(ax, lx + 33.5, ly, 1)
    ax.text(lx + 35.3, ly, "추천 조회 순서", va="center", fontsize=6.8)
    return save(fig, "system-architecture")


def diamond(ax, cx, cy, w, h, text):
    ax.add_patch(Polygon([(cx - w / 2, cy), (cx, cy + h / 2), (cx + w / 2, cy), (cx, cy - h / 2)], closed=True,
                         facecolor=FILL, edgecolor=EDGE, linewidth=0.7, zorder=3))
    ax.text(cx, cy, text, ha="center", va="center", fontsize=6.6, zorder=4, linespacing=1.2)
    return dict(cx=cx, cy=cy, l=cx - w / 2, r=cx + w / 2, t=cy + h / 2, b=cy - h / 2)


def pipeline():
    fig, ax = canvas(WIDTH, 2.75, 100, 39.3)
    inp = box(ax, 0.8, 15.5, 13.5, 10.5, "정각 t의 입력", "대여소별 기준 재고\n재고 이력 · 예보")
    d1 = diamond(ax, 25.0, 20.75, 15.5, 13.5, "대여소 신원 확인,\n기준 재고가\n5분 이내 수신?")
    d2 = diamond(ax, 44.5, 27.5, 15.0, 12.0, "이력 · 예보\n입력 완비?")
    prim = box(ax, 56.5, 29.0, 17.0, 8.6, "주 모델", "P53 · P51 · P48\n(48~53개 특징)", fill=FILL_KEY)
    fb = box(ax, 56.5, 17.6, 17.0, 8.6, "C 대체 모델", "현재 재고 · 시각 · 요일 ·\n월 · 주말 · 간격 (8개)")
    hold = box(ax, 56.5, 3.2, 17.0, 7.2, "예측 보류", "확률 null + 사유")
    out = box(ax, 78.0, 21.0, 20.8, 12.6, "간격 h별 0대 확률 r", "화면: 가용 확률 1 - r\n추천: 반경 안, 현재 1대 이상,\n수신 5분 미만 후보만")

    arrow(ax, (inp["right"], inp["cy"]), (d1["l"], d1["cy"]))
    arrow(ax, (d1["cx"], d1["t"]), (d1["cx"], d2["cy"]), rad=0)
    ax.add_line(Line2D([d1["cx"], d1["cx"]], [d1["t"], d2["cy"]], color=INK, lw=0.8))
    arrow(ax, (d1["cx"], d2["cy"]), (d2["l"], d2["cy"]))
    label(ax, d1["cx"] + 2.6, d1["t"] + 2.2, "예", ha="left", bg=False)
    ax.add_line(Line2D([d1["cx"], d1["cx"]], [d1["b"], hold["cy"]], color=INK, lw=0.8))
    arrow(ax, (d1["cx"], hold["cy"]), (hold["x"], hold["cy"]))
    label(ax, d1["cx"] + 1.0, d1["b"] - 2.0, "아니요", ha="left", bg=False)
    ax.add_line(Line2D([d2["cx"], d2["cx"]], [d2["t"], prim["cy"]], color=INK, lw=0.8))
    arrow(ax, (d2["cx"], prim["cy"]), (prim["x"], prim["cy"]))
    label(ax, d2["cx"] + 1.0, d2["t"] + 1.6, "예", ha="left", bg=False)
    ax.add_line(Line2D([d2["cx"], d2["cx"]], [d2["b"], fb["cy"]], color=INK, lw=0.8))
    arrow(ax, (d2["cx"], fb["cy"]), (fb["x"], fb["cy"]))
    label(ax, d2["cx"] + 1.0, d2["b"] - 1.7, "아니요", ha="left", bg=False)
    arrow(ax, (prim["right"], prim["cy"]), (out["x"], out["y"] + out["h"] * 0.72))
    arrow(ax, (fb["right"], fb["cy"]), (out["x"], out["y"] + out["h"] * 0.3))
    ax.text(out["cx"], out["y"] - 2.6, "추천 점수 = r + 0.05 × 거리 / 반경\n작은 순으로 추천 1곳 + 대안 2곳",
            ha="center", va="top", fontsize=6.6, color=INK)
    ax.text(inp["cx"], inp["y"] - 2.2, "정각마다 1회 계산,\n조회 시 재학습·재계산 없음", ha="center", va="top",
            fontsize=6.4, color=INK2)
    return save(fig, "model-pipeline")


if __name__ == "__main__":
    setup()
    for fn in (architecture, pipeline):
        print(fn.__name__, "->", fn().name)

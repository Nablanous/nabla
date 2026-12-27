"""CLI 의 ∇ 로고와 팔레트(D124) — 웹과 같은 사진에서 뽑은 글리프 아트(`backend/brand_art.py`)를 rich 줄로 그린다.

사진의 ∇ 는 반전된 터미널 글자(흰 칸 안의 어두운 글자)로 되어 있고 칸 비율(5.8×11)이 터미널 글자 칸과 같다. 그래서
큰 판(LARGE, 51×19)은 칸 하나를 글자 하나로, 궤도·입자·별은 가운뎃점으로 옮겼다. 중간 판(MEDIUM)은 1.5 칸을, 작은 판
(SMALL)은 두 칸씩을 글자 하나로 합친다. 셋 다 안 들어가면 빈 목록을 돌려준다 — 로고를 뺄지는 부르는 쪽이 정한다.
`max_height` 로 판을 고르므로, 사용자가 준 화면처럼 로고 높이를 글 덩어리에 맞추려면 그 줄 수를 넘기면 된다.

팔레트는 사용자가 준 CLI 화면에서 잰 색이다(2026-09-27): 제목·선택 항목 흰색, 태그라인 하늘색, 나머지 메뉴는 푸른 회색,
바닥글은 한 단 더 어둡다. 웹 토큰(`frontend/src/index.css`)과 같은 값을 쓴다.
"""
from __future__ import annotations

from typing import Iterable

from backend import brand_art

INK = "#ffffff"          # 제목 `N A B L A` · 선택된 메뉴
ACCENT = "#a8c8f0"       # 태그라인 `Your AI workspace, redefined.`
MUTED = "#9aa3ba"        # 선택 안 된 메뉴
DIM = "#8a91a6"          # 버전 · `Built for what's next.`
BG = "#090909"

TAGLINE = "Your AI workspace, redefined."
MOTTO = "Built for what's next."

# 아트 코드 → rich 스타일. 칸은 반전(흰 바탕 어두운 글자), 흐린 칸은 회색 바탕, 궤도는 앞쪽이 밝다.
STYLES = {
    "T": "bold #0a0a0a on #f2f2f2",
    "t": "#0a0a0a on #8c919c",
    "O": "#eef2f7",
    "o": "#6f7687",
    "P": "#dfe6f0",
    "S": "#5f6675",
    " ": "",
}


def _cells(row: str) -> Iterable[tuple[str, str]]:
    for i in range(0, len(row), 2):
        yield row[i], row[i + 1]


def art_size(art: tuple[str, ...]) -> tuple[int, int]:
    """(열, 줄) — 한 칸이 두 글자로 저장돼 있다."""
    return (len(art[0]) // 2 if art else 0), len(art)


def pick_art(max_width: int, max_height: int) -> tuple[str, ...]:
    for art in (brand_art.LARGE, brand_art.MEDIUM, brand_art.SMALL):
        w, h = art_size(art)
        if w <= max_width and h <= max_height:
            return art
    return ()


def logo_lines(max_width: int, max_height: int):
    """들어가는 가장 큰 로고를 rich `Text` 줄 목록으로. 안 들어가면 []."""
    from rich.text import Text

    lines = []
    for row in pick_art(max_width, max_height):
        line = Text(no_wrap=True, overflow="crop")
        run_style, run = None, []
        for code, ch in _cells(row):
            style = STYLES.get(code, "")
            if style != run_style and run:
                line.append("".join(run), style=run_style or None)
                run = []
            run_style = style
            run.append(ch)
        if run:
            line.append("".join(run), style=run_style or None)
        lines.append(line)
    return lines

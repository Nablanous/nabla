"""Nabla 터미널 표면 — `nabla list`·`nabla runs` 의 표와 팔레트, 그리고 대화형 채팅 TUI(`backend/tui/app.py`).

이 모듈은 textual 을 부르지 않는다 — 비대화 하위 명령(`nabla list`·`runs`)이 TUI 의존성을 끌어오지 않게, 채팅 앱은
`backend.tui.app` 을 부를 때만 임포트된다. rich 가 없거나 비-TTY(파이프)면 cli.py 가 plain 폴백을 쓴다.

색은 D124 팔레트(`backend/brand.py` — 사용자가 준 CLI 화면에서 잰 값)다. 웹·CLI 첫 화면·표가 한 제품으로 보이게, 억양은
하늘색 하나이고 초록·빨강은 상태(성공·실패)에만 쓴다. 표의 열·글자는 예전 그대로다(색만 바뀌었다).
"""
from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.style import Style
from rich.table import Table
from rich.text import Text

from backend import brand

# ── D124 팔레트 — 옛 이름(ACC·DIM …)은 cli.py 와 옛 소비자를 위해 남긴다 ──────────────────
INK = brand.INK
ACCENT = brand.ACCENT
MUTED = brand.MUTED
DIM = brand.DIM
FAINT = "#5f6675"          # 장식·보조 열(웹 --color-faint 보다 한 단 밝다 — 터미널에서 읽혀야 한다)
RULE = "#37373d"
OK = "#6fcf97"             # 상태에만
ERR = "#eb7a7a"            # 상태에만
WARN = "#e3b341"           # 경고 줄에만
ACC = ACCENT               # 옛 이름
ACC2 = "#c3e4f7"
GRAY = RULE


def console() -> Console:
    return Console(highlight=False, emoji=False)


def structures_table(rows: list[dict[str, Any]]) -> Table:
    tb = Table(box=None, pad_edge=False, header_style=Style(color=DIM))
    tb.add_column("structure", style=Style(color=ACCENT))
    tb.add_column("status", style=Style(color=FAINT))
    tb.add_column("name", style=Style(color=INK))
    tb.add_column("tags", style=Style(color=FAINT))
    for r in rows:
        m = r["meta"]
        stat = m.get("status", "")
        sc = OK if stat == "verified" else MUTED
        tb.add_row(m["id"], Text(stat, style=Style(color=sc)), m.get("name", ""),
                   ",".join(m.get("task_tags") or []))
    return tb


def runs_table(rows: list[dict[str, Any]]) -> Table:
    tb = Table(box=None, pad_edge=False, header_style=Style(color=DIM))
    for c in ("run_id", "time", "structure", "status", "calls", "rating"):
        tb.add_column(c, style=Style(color=MUTED) if c != "run_id" else Style(color=ACCENT))
    for r in rows:
        st = r.get("status", "")
        sc = OK if st == "completed" else ERR
        tb.add_row(r.get("run_id", ""), str(r.get("timestamp", ""))[:16],
                   r.get("structure_id", ""), Text(st, style=Style(color=sc)),
                   str(r.get("calls") or 0), "★" * (r.get("rating") or 0) or "—")
    return tb

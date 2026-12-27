"""골라 보기 창(/workflows · /agents · /sessions · /model · /effort · /permission · /runs · /folder)과 도움말.

골라 보기는 한 벌이다 — 위에 거르는 입력칸, 아래 목록. 글자를 치면 거르고, ↑↓ 로 옮기고, Enter 로 고르고, Esc 로 닫는다.
고른 것의 id 를 돌려준다(닫으면 None).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from backend.tui import model as M
from backend.tui.widgets import ACCENT, BG, DIM, FAINT, INK, LINE, LINE2, MUTED, TEXT, MarkedList


@dataclass(frozen=True)
class PickItem:
    id: str
    label: Text
    search: str = ""
    disabled: bool = False


class Picker(ModalScreen[Optional[str]]):
    DEFAULT_CSS = f"""
    Picker {{ align: center middle; background: #000000 60%; }}
    Picker > #box {{ width: 92; max-width: 96%; height: auto; max-height: 86%; padding: 1 2;
                     border: round {LINE2}; background: {BG}; }}
    Picker #p-title {{ height: 1; }}
    Picker #p-hint {{ height: auto; color: {DIM}; }}
    Picker Input {{ margin: 1 0 0 0; border: round {LINE}; background: {BG}; padding: 0 1; }}
    Picker Input:focus {{ border: round {ACCENT} 60%; background-tint: $foreground 0%; }}
    Picker MarkedList {{ height: auto; max-height: 22; margin: 1 0 0 0; border: none; background: {BG};
                         padding: 0; }}
    Picker MarkedList > .option-list--option-highlighted {{ background: #1b1b1f; }}
    Picker #p-empty {{ color: {DIM}; margin: 1 0 0 0; }}
    """
    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("down", "move(1)", show=False, priority=True),
        Binding("up", "move(-1)", show=False, priority=True),
        Binding("pagedown", "move(8)", show=False, priority=True),
        Binding("pageup", "move(-8)", show=False, priority=True),
        Binding("enter", "choose", show=False, priority=True),
    ]

    def __init__(self, title: str, items: list[PickItem], *, hint: str = "", filterable: bool = True,
                 selected: Optional[str] = None, empty: str = "nothing here yet"):
        super().__init__()
        self.title_ = title
        self.items = items
        self.hint = hint
        self.filterable = filterable
        self.selected = selected
        self.empty = empty
        self.shown: list[PickItem] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(Text(self.title_, style=f"bold {INK}"), id="p-title")
            if self.hint:
                yield Static(Text(self.hint, style=DIM), id="p-hint")
            if self.filterable:
                yield Input(placeholder="type to filter", id="p-filter")
            yield MarkedList(id="p-list")
            yield Static(Text(self.empty, style=DIM), id="p-empty")

    def on_mount(self) -> None:
        self._fill("")
        if self.filterable:
            self.query_one("#p-filter", Input).focus()
        else:
            self.query_one("#p-list", MarkedList).focus()

    def _fill(self, query: str) -> None:
        q = query.strip().lower()
        self.shown = [it for it in self.items if not q or q in (it.search or it.label.plain).lower()]
        ol = self.query_one("#p-list", MarkedList)
        ol.set_items([it.label for it in self.shown], [it.disabled for it in self.shown])
        empty = self.query_one("#p-empty", Static)
        empty.display = not self.shown
        ol.display = bool(self.shown)
        if self.shown:
            start = 0
            if self.selected is not None:
                start = next((i for i, it in enumerate(self.shown) if it.id == self.selected), 0)
            if self.shown[start].disabled:
                start = next((i for i, it in enumerate(self.shown) if not it.disabled), start)
            ol.highlighted = start

    def on_input_changed(self, event: Input.Changed) -> None:
        self._fill(event.value)

    def action_move(self, delta: int) -> None:
        ol = self.query_one("#p-list", MarkedList)
        if not self.shown:
            return
        i = ol.highlighted if ol.highlighted is not None else 0
        n = len(self.shown)
        j = max(0, min(n - 1, i + delta)) if abs(delta) > 1 else (i + delta) % n
        for _ in range(n):
            if not self.shown[j].disabled:
                break
            j = (j + (1 if delta > 0 else -1)) % n
        ol.highlighted = j

    def action_choose(self) -> None:
        ol = self.query_one("#p-list", MarkedList)
        i = ol.highlighted
        if i is None or not (0 <= i < len(self.shown)) or self.shown[i].disabled:
            return
        self.dismiss(self.shown[i].id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.action_choose()

    def action_cancel(self) -> None:
        self.dismiss(None)


def row(glyph: str, name: str, detail: str = "", tail: str = "", *, tail_style: str = DIM, width: int = 30) -> Text:
    """목록 한 줄 — `∇ 이름 ······ 설명 ··· 꼬리`."""
    t = Text.assemble((f"{glyph} " if glyph else "", ACCENT), (name, f"bold {TEXT}"))
    pad = max(2, width - t.cell_len)
    t.append(" " * pad)
    t.append(detail, style=MUTED)
    if tail:
        t.append(f"   {tail}", style=tail_style)
    return t


class HelpScreen(ModalScreen[None]):
    DEFAULT_CSS = f"""
    HelpScreen {{ align: center middle; background: #000000 60%; }}
    HelpScreen > #box {{ width: 96; max-width: 96%; height: auto; max-height: 90%; padding: 1 2;
                         border: round {LINE2}; background: {BG}; overflow-y: auto; }}
    """
    BINDINGS = [Binding("escape", "close", show=False), Binding("enter", "close", show=False),
                Binding("q", "close", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(help_renderable())

    def action_close(self) -> None:
        self.dismiss(None)


KEYS = (
    ("enter", "send"),
    ("ctrl+j", "new line"),
    ("↑ ↓", "earlier prompts (when the box is empty)"),
    ("/", "commands — tab or enter completes"),
    ("esc", "close a list · stop the running turn"),
    ("ctrl+c", "stop the running turn · twice to quit"),
    ("ctrl+p", "command palette"),
    ("ctrl+n", "new conversation"),
    ("ctrl+l", "clear the screen"),
    ("pgup pgdn", "scroll"),
)


def help_renderable() -> Table:
    tb = Table.grid(padding=(0, 3))
    tb.add_column(no_wrap=True)
    tb.add_column()
    tb.add_row(Text("N A B L A", style=f"bold {INK}"), Text("one chat — a single agent, or a whole team", style=ACCENT))
    tb.add_row("", "")
    for c in M.COMMANDS:
        name = Text.assemble((f"/{c.name}", f"bold {ACCENT}"), (f" {c.args}" if c.args else "", DIM))
        what = Text(c.help, style=TEXT)
        if c.aliases:
            what.append("   " + " ".join(f"/{a}" for a in c.aliases), style=FAINT)
        tb.add_row(name, what)
    tb.add_row("", "")
    for k, what in KEYS:
        tb.add_row(Text(k, style=ACCENT), Text(what, style=MUTED))
    tb.add_row("", "")
    tb.add_row(Text("default", style=DIM),
               Text("without /workflows you talk to one agent; after /workflows every prompt runs that team",
                    style=MUTED))
    return tb

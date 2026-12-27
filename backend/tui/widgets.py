"""채팅 TUI 의 조각들 — 움직이는 ∇ 로고와 첫 화면, 말풍선·팀 실행 카드·계획·게이트 · 엔진 요청 카드, 명령 창, 입력칸, 상태줄.

모양은 D124(사용자가 준 CLI 화면): 거의 검은 바탕, 흰 제목, 하늘색 억양 하나, 푸른 회색 보조 글, 선택은 `❯`. 초록·빨강·호박색은
상태(성공·실패·사람을 기다림)에만 쓴다. 로고는 `backend/brand_motion.py` 가 사진과 같은 장면을 프레임마다 그리고, 여기서는
그것을 첫 화면이 보이는 동안만 돌린다.
"""
from __future__ import annotations

import time
from typing import Any, Optional

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Markdown, OptionList, Static, TextArea
from textual.widgets.option_list import Option

from backend import brand, brand_motion
from backend.tui import model as M

INK = brand.INK
TEXT = "#eef0f4"
ACCENT = brand.ACCENT
MUTED = brand.MUTED
DIM = brand.DIM
FAINT = "#5f6675"
LINE = "#2a2a2f"
LINE2 = "#37373d"
BG = brand.BG
PANEL = "#0e0e10"
OK = "#6fcf97"
ERR = "#eb7a7a"
WARN = "#e3b341"
STYLE = {"accent": ACCENT, "ok": OK, "err": ERR, "warn": WARN, "muted": MUTED, "dim": DIM}
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def spinner_frame(t: float) -> str:
    return SPINNER[int(t * 10) % len(SPINNER)]


# ── 로고 ──────────────────────────────────────────────────────────────────
class LogoView(Static):
    """움직이는 ∇ — `LogoScene.frame(t, intro)` 를 FPS 로 다시 그린다. 가려져 있으면(모달) 그리지 않는다."""

    DEFAULT_CSS = "LogoView { width: auto; height: auto; }"

    def __init__(self, scene: "brand_motion.LogoScene", *, motion: bool, started: float, intro: bool, **kw: Any):
        super().__init__(**kw)
        self.scene = scene
        self.motion = motion
        self.started = started
        self.intro_done = not (motion and intro)
        cols, rows = scene.size
        self.styles.width = cols
        self.styles.height = rows

    def on_mount(self) -> None:
        self.draw()
        if self.motion:
            self.set_interval(1 / brand_motion.FPS, self.draw)

    def skip_intro(self) -> None:
        self.intro_done = True

    def frame_lines(self) -> list[Text]:
        if not self.motion:
            return self.scene.frame(brand_motion.STILL_T)
        t = time.monotonic() - self.started
        intro = 1.0 if self.intro_done else min(1.0, t / brand_motion.INTRO_SECONDS)
        if intro >= 1.0:
            self.intro_done = True
        return self.scene.frame(t, intro)

    def draw(self) -> None:
        if self.motion and self.is_mounted and self.app.screen is not self.screen:
            return                                   # 모달(골라 보기·도움말)에 가려져 있다 — 그릴 필요가 없다
        self.update(Text("\n").join(self.frame_lines()))


TEXT_COLS = 44          # 오른쪽 글 덩어리 폭(태그라인 29 · 팁 한 줄 40)
TEXT_ROWS = 13


class Welcome(Vertical):
    """빈 대화의 첫 화면 — 사용자가 준 CLI 화면 그대로: 왼쪽 로고, 오른쪽 `N A B L A`·태그라인·팁, 바닥글은 덩어리 오른쪽 끝."""

    DEFAULT_CSS = f"""
    Welcome {{ width: 100%; height: 100%; align: center middle; padding: 1 0; }}
    Welcome > #w-row {{ width: auto; height: auto; align: center middle; }}
    Welcome #w-text {{ width: {TEXT_COLS}; height: auto; margin: 0 0 0 4; align: left middle; }}
    Welcome #w-text.stacked {{ margin: 1 0 0 0; }}
    Welcome .w-gap {{ height: 1; }}
    Welcome #w-foot {{ width: 100%; text-align: right; color: {DIM}; }}
    """

    def __init__(self, *, version: str, target_line: Text, motion: bool, started: float, intro: bool,
                 size: tuple[int, int], **kw: Any):
        super().__init__(**kw)
        self.version = version
        self.target_line = target_line
        self.motion = motion
        self.started = started
        self.intro = intro
        self.term_size = size

    @staticmethod
    def fit(size: tuple[int, int]) -> tuple[Optional["brand_motion.LogoScene"], bool]:
        """터미널 크기 → (로고 장면, 위아래로 쌓는가). 넓으면 로고 왼쪽·글 오른쪽, 좁으면 로고를 위로, 더 좁으면 로고 없이."""
        cols, rows = size
        avail_rows = max(0, rows - 7)                         # 입력칸·상태줄·여백
        wide = brand_motion.LogoScene.fit(cols - 6 - 4 - TEXT_COLS, min(20, avail_rows))
        if wide is not None:
            return wide, False
        stacked = brand_motion.LogoScene.fit(cols - 6, max(0, min(14, avail_rows - TEXT_ROWS - 1)))
        return stacked, True

    @staticmethod
    def layout_key(size: tuple[int, int]) -> tuple[Any, bool]:
        scene, stacked = Welcome.fit(size)
        return (scene.size if scene is not None else None), stacked

    def compose(self) -> ComposeResult:
        scene, stacked = self.fit(self.term_size)
        self.fit_key = ((scene.size if scene is not None else None), stacked)
        container = Vertical(id="w-row") if stacked else Horizontal(id="w-row")
        with container:
            if scene is not None:
                yield LogoView(scene, motion=self.motion, started=self.started, intro=self.intro, id="w-logo")
            text_col = Vertical(id="w-text", classes="stacked" if stacked else "")
            if scene is not None and not stacked:
                text_col.styles.height = max(scene.size[1], TEXT_ROWS)    # 로고 옆 세로 가운데
            with text_col:
                yield Static(Text("N A B L A", style=f"bold {INK}"))
                yield Static(Text(brand.TAGLINE, style=ACCENT))
                yield Static(classes="w-gap")
                yield Static(tips_table())
                yield Static(classes="w-gap")
                yield Static(self.target_line, id="w-target")
                yield Static(classes="w-gap")
                yield Static(Text(f"v{self.version}\n{brand.MOTTO}"), id="w-foot")

    def set_target(self, line: Text) -> None:
        self.target_line = line
        try:
            self.query_one("#w-target", Static).update(line)
        except Exception:  # noqa: BLE001 — 아직 안 그려졌다
            pass

    def skip_intro(self) -> None:
        for logo in self.query(LogoView):
            logo.skip_intro()


def tips_table() -> Table:
    tb = Table.grid(padding=(0, 2))
    tb.add_column(style=ACCENT, no_wrap=True)
    tb.add_column(style=MUTED)
    for name, what in (("/workflows", "run a team from Agent Teams"), ("/agents", "talk to one agent"),
                       ("/sessions", "open a conversation again"), ("/help", "commands and keys")):
        tb.add_row(name, what)
    return tb


def target_line(target: Optional[M.Target], model: str = "", *, empty: str = "connecting…") -> Text:
    """첫 화면의 한 줄 — 누구와 말하는가(또는 어느 팀이 도는가). 엔진에서 지금 돌 수 없는 에이전트는 그 까닭을 붙인다."""
    if target is None:
        return Text(empty, style=DIM)
    verb = "running" if target.kind == M.WORKFLOW else "talking to"
    line = Text.assemble((f"{verb}  ", DIM), (f"{target.glyph} ", ACCENT), (target.name, f"bold {INK}"))
    tail = target.detail if target.kind == M.WORKFLOW else model
    if tail:
        line.append(f"  {tail}", style=MUTED)
    if target.kind == M.AGENT and target.available is False:
        line.append(f"  — {target.reason or 'not available in chat'}", style=WARN)
    return line


# ── 대화 ──────────────────────────────────────────────────────────────────
class UserMessage(Static):
    DEFAULT_CSS = f"""
    UserMessage {{ height: auto; margin: 1 0 0 0; padding: 0 1; border-left: outer {ACCENT}; color: {TEXT}; }}
    """

    def __init__(self, text: str, attachments: tuple[str, ...] = (), note: str = ""):
        body = Text(text)
        for name in attachments:
            body.append(f"\n+ {name}", style=DIM)
        if note:
            body.append(f"\n{note}", style=DIM)
        super().__init__(body)


class AssistantMessage(Vertical):
    """에이전트의 답 — 머리(누구 · 모델), 진행 한 줄(도구·생각 — 끝나면 사라진다), 본문(마크다운, 흘러 들어온다), 바닥(시간·토큰)."""

    DEFAULT_CSS = f"""
    AssistantMessage {{ height: auto; margin: 1 0 0 0; padding: 0 0 0 2; }}
    AssistantMessage > .a-head {{ height: 1; }}
    AssistantMessage > .a-act {{ height: auto; color: {DIM}; }}
    AssistantMessage > Markdown {{ height: auto; margin: 0; padding: 0; background: {BG}; }}
    AssistantMessage > .a-extra {{ height: auto; }}
    AssistantMessage > .a-foot {{ height: 1; color: {FAINT}; }}
    """

    def __init__(self, name: str, model: str = "", glyph: str = "∇"):
        super().__init__()
        self.name_ = name
        self.model = model
        self.glyph = glyph
        self.started = time.monotonic()
        self.activity = ""
        self.streamed = False
        self.done = False
        self.text = ""

    def compose(self) -> ComposeResult:
        yield Static(self._head(), classes="a-head")
        yield Static(Text(""), classes="a-act")
        yield Markdown("")
        yield Vertical(classes="a-extra")
        yield Static(Text(""), classes="a-foot")

    def _head(self) -> Text:
        head = Text.assemble((f"{self.glyph} ", ACCENT), (self.name_, f"bold {INK}"))
        if self.model:
            head.append(f"  {self.model}", style=MUTED)
        return head

    def set_model(self, model: str) -> None:
        self.model = model
        self.query_one(".a-head", Static).update(self._head())

    def tick(self) -> None:
        """도는 동안 0.1초마다 — 스피너와 경과 시간, 마지막 진행 한 줄."""
        if self.done:
            return
        secs = time.monotonic() - self.started
        line = Text.assemble((spinner_frame(secs) + " ", ACCENT), (f"{secs:.0f}s", DIM))
        if self.activity:
            line.append(f"  {self.activity}", style=DIM)
        elif not self.streamed:
            line.append("  working", style=DIM)
        self.query_one(".a-act", Static).update(line)

    def set_activity(self, line: str) -> None:
        self.activity = line

    async def append_text(self, delta: str) -> None:
        self.streamed = True
        self.text += delta
        await self.query_one(Markdown).append(delta)

    async def set_body(self, text: str) -> None:
        self.text = text
        await self.query_one(Markdown).update(text)

    async def show_text(self, text: str) -> None:
        """엔진 대화의 답 - 읽을 때마다 그 차례의 글 전체가 온다(흘러 들어오는 항목은 다시 읽어 갈아 끼운다). 바뀌었을 때만 다시 그린다."""
        if text != self.text:
            self.streamed = self.streamed or bool(text)
            await self.set_body(text)

    async def add_extra(self, widget: Any) -> None:
        await self.query_one(".a-extra", Vertical).mount(widget)

    def finish(self, meta: str, *, ok: bool = True, error: str = "") -> None:
        self.done = True
        act = self.query_one(".a-act", Static)
        if ok:
            act.update(Text(""))
            act.display = False
        else:
            act.update(Text(f"✗ {error or 'failed'}", style=ERR))
        self.query_one(".a-foot", Static).update(Text(meta, style=FAINT))


class RunCard(Vertical):
    """워크플로(팀) 실행 한 번. 노드마다 한 줄 — 도는 동안 스피너와 경과 초, 끝나면 그 자리에서 ✓·✗ 와 걸린 시간으로 바뀐다.
    루프·분기·폴백·관문은 그 사이에 끼는 한 줄. 끝나면 최종 출력(마크다운)과 요약(상태 · 호출 · 시간 · 토큰 · run id)."""

    DEFAULT_CSS = f"""
    RunCard {{ height: auto; margin: 1 0 0 0; padding: 0 1; border: round {LINE2}; }}
    RunCard.failed {{ border: round {ERR} 60%; }}
    RunCard > .r-head {{ height: 1; }}
    RunCard > .r-lines {{ height: auto; padding: 0 0 0 2; }}
    RunCard > Markdown {{ display: none; height: auto; margin: 0; padding: 0; background: {BG}; }}
    RunCard > Markdown.shown {{ display: block; }}
    RunCard > Markdown > *:first-child {{ margin: 1 0 1 0; }}   /* margin-top 만 쓰면 아래 여백까지 0 이 된다 */
    RunCard > .r-foot {{ height: 1; margin: 1 0 0 0; color: {FAINT}; }}
    RunCard.has-output > .r-foot {{ margin: 0; }}
    """

    def __init__(self, team: M.Target):
        super().__init__()
        self.team = team
        self.rows: list[dict[str, Any]] = []
        self.started = time.monotonic()
        self.done = False

    def compose(self) -> ComposeResult:
        head = Text.assemble(("⧉ ", ACCENT), (self.team.name, f"bold {INK}"))
        if self.team.detail:
            head.append(f"  {self.team.detail}", style=MUTED)
        yield Static(head, classes="r-head")
        yield Static(Text(""), classes="r-lines")
        yield Markdown("")
        yield Static(Text(""), classes="r-foot")

    def _open_row(self, node: str) -> Optional[dict[str, Any]]:
        return next((r for r in reversed(self.rows) if r.get("node") == node and r.get("open")), None)

    def add_event(self, e: dict[str, Any]) -> None:
        """실행 이벤트 하나를 흐름에 반영한다. 노드의 시작·끝은 같은 줄을 고치고, 나머지는 `event_line` 한 줄을 붙인다."""
        kind = e.get("event")
        node = str(e.get("node") or "")
        it = e.get("iteration")
        it = it if isinstance(it, int) and it > 1 else None
        if kind == "node_start" and node:
            self.rows.append({"node": node, "iter": it, "who": str(e.get("model_label") or e.get("model") or ""),
                              "open": True, "t0": time.monotonic(), "glyph": "▸", "style": "accent", "tail": ""})
        elif kind in ("node_end", "node_skipped") and node:
            row = self._open_row(node)
            if row is None:                                   # 시작을 못 봤다(늦게 붙음·지난 run) — 새 줄로
                row = {"node": node, "iter": it, "who": ""}
                self.rows.append(row)
            self._close_row(row, e)
        else:
            line = M.event_line(e)
            if line is None:
                return
            row = {"glyph": line[0], "text": line[1], "style": line[2]}
            if kind == "approval_required" and node:
                row["gate"] = node
            self.rows.append(row)
        self._draw()

    @staticmethod
    def _close_row(row: dict[str, Any], e: dict[str, Any]) -> None:
        if e.get("event") == "node_skipped":
            row.update(open=False, glyph="·", style="dim", tail="skipped")
            return
        okay = e.get("status") == "ok"
        row.update(open=False, glyph="✓" if okay else "✗", style="ok" if okay else "err",
                   who=str(e.get("model_label") or row.get("who") or e.get("model") or ""), tail=M.node_end_tail(e))

    def add_execution(self, ex: dict[str, Any]) -> None:
        """지난 run 의 `node_executions` 한 칸 → 끝난 노드 한 줄(/runs 로 연 run)."""
        self.add_event(_execution_end(ex))

    def reconcile(self, executions: list[Any]) -> None:
        """끝난 run.json 의 `node_executions` 로 흐름을 맞춘다.

        run 이 끝나면 `GET /runs/{id}?since=` 는 커서를 무시하고 run.json 만 준다 — 마지막 폴링 뒤에 난 이벤트(마지막 노드의
        `node_end` 등)는 오지 않는다(웹 폴링 폴백도 끝난 응답은 갈아 끼운다). 노드별 n번째 기록을 그 노드의 n번째 줄에 대 보고,
        열린 줄은 기록으로 닫고 줄이 모자라면 붙인다.
        """
        seen: dict[str, int] = {}
        for ex in executions:
            if not isinstance(ex, dict) or not ex.get("node"):
                continue
            node = str(ex["node"])
            k = seen.get(node, 0)
            seen[node] = k + 1
            rows = [r for r in self.rows if r.get("node") == node]
            if k >= len(rows):
                self.rows.append({"node": node, "iter": None, "who": ""})
                rows.append(self.rows[-1])
            if rows[k].get("open", True):
                self._close_row(rows[k], _execution_end(ex))
        self._draw()

    def gate_update(self, node: str, glyph: str, text: str, style: str) -> None:
        """기다리던 게이트 줄(⚠ … is waiting for you)을 결말로 바꾼다 — approved · rejected · 다른 곳에서 답함 · 답 없이 끝남.
        게이트 카드는 답이 서버에 닿으면 사라지므로 이 줄이 기록으로 남는다."""
        row = next((r for r in reversed(self.rows) if r.get("gate") == node and r.get("waiting", True)), None)
        if row is None:
            return
        row.update(glyph=glyph, text=text, style=style, waiting=False)
        self._draw()

    def _draw(self) -> None:
        nodes = [r for r in self.rows if "node" in r]
        name_w = min(24, max((cell_len(self._row_name(r)) for r in nodes), default=0))
        who_w = min(28, max((cell_len(r.get("who") or "") for r in nodes), default=0))
        now = time.monotonic()
        t = Text()
        for i, r in enumerate(self.rows):
            if i:
                t.append("\n")
            if "node" not in r:
                color = STYLE.get(r["style"], MUTED)
                t.append(f"{r['glyph']} ", style=color)
                t.append(r["text"], style=color)
                continue
            if r.get("open"):
                t.append(spinner_frame(now - self.started) + " ", style=ACCENT)
            else:
                t.append(f"{r['glyph']} ", style=STYLE.get(r["style"], MUTED))
            name = self._row_name(r)
            t.append(name, style=f"bold {TEXT}")
            t.append(" " * max(2, name_w - cell_len(name) + 2))
            who = r.get("who") or ""
            t.append(who, style=MUTED)
            tail = f"{now - r['t0']:.0f}s" if r.get("open") else (r.get("tail") or "")
            if tail:
                t.append(" " * max(2, who_w - cell_len(who) + 2))
                t.append(tail, style=ERR if r.get("style") == "err" else DIM)
        self.query_one(".r-lines", Static).update(t)

    @staticmethod
    def _row_name(r: dict[str, Any]) -> str:
        return r["node"] + (f" #{r['iter']}" if r.get("iter") else "")

    def tick(self) -> None:
        if self.done:
            return
        secs = time.monotonic() - self.started
        if any(r.get("open") for r in self.rows):
            self._draw()
        self.query_one(".r-foot", Static).update(
            Text.assemble((spinner_frame(secs) + " ", ACCENT), (f"{secs:.0f}s  running", DIM)))

    async def set_output(self, text: str) -> None:
        md = self.query_one(Markdown)
        await md.update(text or "")
        shown = bool((text or "").strip())
        md.set_class(shown, "shown")
        self.set_class(shown, "has-output")                  # 본문 마지막 블록의 아래 여백이 바닥글과의 한 줄이 된다

    def finish(self, meta: str, *, ok: bool) -> None:
        self.done = True
        for r in self.rows:                                   # 끝났는데 열린 줄(멈춤·서버 사라짐)은 멈춘 채로 닫는다
            if r.get("open"):
                r.update(open=False, glyph="■", style="dim", tail="stopped")
        self._draw()
        self.set_class(not ok, "failed")
        self.query_one(".r-foot", Static).update(Text(meta, style=FAINT if ok else ERR))


def _execution_end(ex: dict[str, Any]) -> dict[str, Any]:
    """`node_executions` 한 칸 → 같은 뜻의 `node_end` 이벤트(모델 이름은 기록의 서브모델을 먼저)."""
    ref = ex.get("model_ref") if isinstance(ex.get("model_ref"), dict) else {}
    return {"event": "node_end", "node": ex.get("node"), "status": ex.get("status"), "seconds": ex.get("seconds"),
            "model": ex.get("model"), "model_label": ref.get("submodel") or ex.get("model"),
            "iteration": ex.get("iteration"), "error": ex.get("error")}


def plan_renderable(plan: dict[str, Any]) -> RenderableType:
    """Del 의 계획(엔진의 계획 길 `GET /api/engine/design/plans` 의 한 줄, D652) → 카드 본문(제목 · 목표 · 단계 · 예산 · 열린 질문 · 승인 질문). JSON 은 보이지
    않는다. 승인은 이 카드의 판 · 지문에 묶인다 - Inbox 의 Design plans 카드와 같은 계획이다."""
    rows: list[RenderableType] = [Text.assemble(("∇ plan  ", ACCENT), (str(plan.get("title") or "plan"), f"bold {INK}"))]
    goal = str(plan.get("goal") or "").strip()
    if goal:
        rows.append(Text(goal, style=MUTED))
    # 새 에이전트는 Agent Hub 의 특화 에이전트처럼 개인 설정으로 돈다(D657) - 승인이 그 기본을 덮으므로 웹 계획 카드와 같은 글로 말한다
    rows.extend(Text(line, style=DIM) for line in M.harness_lines(plan))
    target = M.plan_target(plan)
    if target["mode"] == "update":
        # 고치는 계획(D125) — 승인하면 저장된 것을 덮어쓴다. 무엇을 덮는지 카드가 말한다(웹 계획 카드의 `Updates <id>` 와 같은 줄)
        rows.append(Text.assemble(("updates ", WARN), (str(target["id"] or "?"), f"bold {INK}"),
                                  (" — approving overwrites it; a copy is kept", MUTED)))
    steps = [s for s in (plan.get("steps") or []) if isinstance(s, dict)] if isinstance(plan.get("steps"), list) else []
    if steps:
        tb = Table.grid(padding=(0, 2))
        tb.add_column(style=DIM, no_wrap=True)
        tb.add_column(style=f"bold {TEXT}", no_wrap=True)
        tb.add_column(style=ACCENT, no_wrap=True)
        tb.add_column(style=MUTED)
        for i, s in enumerate(steps, 1):
            model = " · ".join(str(x) for x in (s.get("agent_id"), s.get("submodel") or s.get("model_id")) if x)
            tb.add_row(str(i), str(s.get("id") or "?"), model, str(s.get("purpose") or ""))
        rows.append(Text(""))
        rows.append(tb)
    budget = plan.get("budget") if isinstance(plan.get("budget"), dict) else {}
    if budget:
        rows.append(Text(f"budget  {budget.get('max_calls', '?')} calls · {budget.get('max_parallel', '?')} parallel",
                         style=DIM))
    for q in M.listed(plan.get("open_questions")):
        rows.append(Text(f"? {q}", style=WARN))
    ask = str(plan.get("approval_question") or "").strip()
    if ask:
        rows.append(Text(""))
        rows.append(Text(ask, style=TEXT))
    return Group(*rows)


class PlanCard(Static):
    """Del 이 승인을 청한 계획 한 장 — `row` 는 엔진의 계획 길의 줄(`threadId` · `revision` · `planHash` · `plan`)이다. y · /approve 가 그 판 · 지문으로 승인하고
    (`POST /api/engine/design/plans/{thread}/approve`), /reject 가 계획을 돌려보낸다."""

    DEFAULT_CSS = f"""
    PlanCard {{ height: auto; margin: 1 0 0 0; padding: 0 1; border: round {ACCENT} 70%; }}
    PlanCard.settled {{ border: round {LINE2}; }}
    """

    def __init__(self, row: dict[str, Any], *, approvable: bool = True):
        self.row = row
        self.plan = row.get("plan") if isinstance(row.get("plan"), dict) else {}
        self.approvable = approvable
        super().__init__(self._body())

    def _body(self, status: str = "") -> RenderableType:
        hint: Text
        if status:
            hint = Text(status, style=DIM)
        elif self.approvable:
            does = " overwrites the saved one" if M.plan_target(self.plan)["mode"] == "update" else " builds it"
            hint = Text.assemble(("y", f"bold {ACCENT}"), (" or ", DIM), ("/approve", ACCENT), (f"{does} · ", DIM),
                                 ("/reject", ACCENT), (" sends it back · reply to change the plan", DIM))
        else:
            hint = Text("answer the open questions to continue", style=DIM)
        return Group(plan_renderable(self.plan), Text(""), hint)

    def settle(self, status: str) -> None:
        self.add_class("settled")
        self.update(self._body(status))

    def reopen(self) -> None:
        self.remove_class("settled")
        self.update(self._body())


class RequestCard(Static):
    """엔진 대화 안에서 사람의 답을 기다리는 요청 하나(명령 · 파일 · 권한 · 질문 - 계약 6a 의 `pendingRequests`). 승인류는 여기서 y · n 으로 답하고, 글 답이
    필요한 질문과 엔진 화면에서만 답할 수 있는 요청은 Chat 탭을 가리킨다. 요청 글은 화면에만 보인다(Nabla 의 감사에는 요청 id · 종류만 남는다)."""

    DEFAULT_CSS = f"""
    RequestCard {{ height: auto; margin: 1 0 0 0; padding: 0 1; border: round {WARN} 70%; }}
    RequestCard.settled {{ border: round {LINE2}; }}
    """

    def __init__(self, request: dict[str, Any], who: str = ""):
        self.request = request
        self.request_id = str(request.get("requestId") or "")
        self.who = who
        self.thread_id = ""                                   # 그 요청이 선 대화 - 답은 그 대화로 간다
        super().__init__(self._body())

    @property
    def answerable(self) -> bool:
        """여기서 승인 · 거절로 답할 수 있는가 - 글 답(`questions`)과 엔진 화면 전용(`none`)은 아니다."""
        return self.request.get("answer") == "approve"

    def _body(self, status: str = "") -> RenderableType:
        r = self.request
        title = " ".join(str(r.get("title") or r.get("kind") or "A request").split())
        head = Text.assemble(("⚠ ", WARN), (title, f"bold {INK}"))
        if self.who:
            head.append(f"  {self.who} is waiting for you", style=DIM)
        rows: list[RenderableType] = [head]
        detail = str(r.get("detail") or "").strip()
        if detail:
            lines = detail.splitlines()
            rows.append(Text("\n".join(lines[:14]) + ("\n…" if len(lines) > 14 else ""), style=MUTED))
        rows.append(Text(""))
        if status:
            rows.append(Text(status, style=DIM))
        elif self.answerable:
            rows.append(Text.assemble(("y", f"bold {ACCENT}"), (" approve · ", DIM), ("n", f"bold {ACCENT}"),
                                      (" decline · ", DIM), ("/reject", ACCENT), (" with a note", DIM)))
        else:
            rows.append(Text("Answer it in the Chat tab of the web app (/web).", style=DIM))
        return Group(*rows)

    def settle(self, status: str) -> None:
        self.add_class("settled")
        self.update(self._body(status))

    def reopen(self) -> None:
        self.remove_class("settled")
        self.update(self._body())


class GateCard(Static):
    """사람을 기다리는 노드(엣지 승인 게이트 D109 · human 노드 D108) — 인계 앞부분과 답하는 법."""

    DEFAULT_CSS = f"""
    GateCard {{ height: auto; margin: 1 0 0 0; padding: 0 1; border: round {WARN} 70%; }}
    GateCard.settled {{ border: round {LINE2}; }}
    """

    def __init__(self, event: dict[str, Any], run_id: str, card: Optional["RunCard"] = None):
        self.event = event
        self.run_id = run_id
        self.card = card                                     # 이 게이트가 선 실행 카드 — 답의 결말을 그 흐름 줄에 적는다
        self.node = str(event.get("node") or "")
        super().__init__(self._body())

    def _body(self, status: str = "") -> RenderableType:
        e = self.event
        where = f"  edge {e.get('edge')}" if e.get("edge") else ""
        rows: list[RenderableType] = [Text.assemble(("⚠ ", WARN), (f"{self.node} is waiting for you", f"bold {INK}"),
                                                    (where, DIM))]
        prompt = str(e.get("prompt") or "").strip()
        if prompt:
            rows.append(Text(prompt, style=TEXT))
        preview = str(e.get("context_preview") or "").strip()
        if preview:
            lines = preview.splitlines()
            shown = "\n".join(lines[:14])
            more = len(lines) > 14 or int(e.get("context_chars") or 0) > len(preview)
            rows.append(Text(""))
            rows.append(Text(shown + ("\n…" if more else ""), style=MUTED))
        rows.append(Text(""))
        if status:
            rows.append(Text(status, style=DIM))
        else:
            rows.append(Text.assemble(("y", f"bold {ACCENT}"), (" approve · ", DIM), ("n", f"bold {ACCENT}"),
                                      (" reject · ", DIM), ("/approve", ACCENT), (" or ", DIM), ("/reject", ACCENT),
                                      (" with a note", DIM)))
        return Group(*rows)

    def settle(self, status: str) -> None:
        self.add_class("settled")
        self.update(self._body(status))

    def reopen(self) -> None:
        self.remove_class("settled")
        self.update(self._body())


class Note(Static):
    """시스템 한 줄 — info(흐림) · ok · err · warn."""

    DEFAULT_CSS = f"""
    Note {{ height: auto; margin: 1 0 0 0; padding: 0 2; color: {DIM}; }}
    Note.ok {{ color: {OK}; }}
    Note.err {{ color: {ERR}; }}
    Note.warn {{ color: {WARN}; }}
    """

    def __init__(self, body: RenderableType, kind: str = "info"):
        super().__init__(body, classes=kind if kind != "info" else "")


# ── 입력 ──────────────────────────────────────────────────────────────────
class MarkedList(OptionList):
    """강조된 줄 앞에 하늘색 `❯` 를 세우는 목록(D124 — 선택은 ❯). 나머지 줄은 같은 폭의 빈칸으로 맞춘다."""

    def __init__(self, **kw: Any):
        super().__init__(**kw)
        self.labels: list[Text] = []
        self._marked: Optional[int] = None

    @staticmethod
    def _fmt(label: Text, on: bool) -> Text:
        return Text.assemble(("❯ " if on else "  ", f"bold {ACCENT}"), label)

    def set_items(self, labels: list[Text], disabled: Optional[list[bool]] = None) -> None:
        self.labels = list(labels)
        self._marked = None
        self.clear_options()
        for i, label in enumerate(self.labels):
            self.add_option(Option(self._fmt(label, False), disabled=bool(disabled and disabled[i])))

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        i = event.option_index
        if self._marked is not None and self._marked != i and 0 <= self._marked < len(self.labels):
            self.replace_option_prompt_at_index(self._marked, self._fmt(self.labels[self._marked], False))
        if 0 <= i < len(self.labels):
            self.replace_option_prompt_at_index(i, self._fmt(self.labels[i], True))
        self._marked = i


class CommandPopup(MarkedList):
    """입력이 `/` 로 시작하면 입력칸 위에 뜨는 명령 목록 — ↑↓ 로 고르고 Tab·Enter 로 채운다."""

    DEFAULT_CSS = f"""
    CommandPopup {{ display: none; height: auto; max-height: 12; margin: 0 2; padding: 0 1;
                    border: round {LINE2}; background: {BG}; }}
    CommandPopup > .option-list--option-highlighted {{ background: #1b1b1f; }}
    """

    def __init__(self, **kw: Any):
        super().__init__(**kw)
        self.names: list[str] = []

    def show_for(self, text: str) -> bool:
        s = text.lstrip()
        if not s.startswith("/") or "\n" in s or " " in s:          # 이름 뒤에 빈칸이면 이름은 끝났다 — 창을 닫는다
            self.hide()
            return False
        found = M.match_commands(s)
        if not found:
            self.hide()
            return False
        names = [c.name for c in found]
        if names != self.names or not self.display:
            self.names = names
            labels = []
            for c in found:
                label = Text.assemble((f"/{c.name}", f"bold {ACCENT}"), (f" {c.args}" if c.args else "", DIM))
                label.append(" " * max(1, 18 - label.cell_len))
                label.append(c.help, style=MUTED)
                if c.aliases:
                    label.append("  " + " ".join(f"/{a}" for a in c.aliases), style=FAINT)
                labels.append(label)
            self.set_items(labels)
            self.highlighted = 0
        self.display = True
        return True

    def hide(self) -> None:
        self.display = False
        self.names = []

    @property
    def active(self) -> bool:
        return bool(self.display) and bool(self.names)

    def current(self) -> Optional[str]:
        if not self.active:
            return None
        i = self.highlighted if self.highlighted is not None else 0
        return self.names[i] if 0 <= i < len(self.names) else None

    def move(self, delta: int) -> None:
        if not self.names:
            return
        i = self.highlighted if self.highlighted is not None else 0
        self.highlighted = (i + delta) % len(self.names)


class PromptInput(TextArea):
    """입력칸 — Enter 보내기, Ctrl+J 줄바꿈, 비어 있을 때 ↑↓ 는 이전 입력, `/` 로 시작하면 명령 창과 함께 움직인다."""

    class Submitted(Message):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    def __init__(self, **kw: Any):
        super().__init__(soft_wrap=True, show_line_numbers=False, tab_behavior="focus", compact=True,
                         highlight_cursor_line=False, **kw)
        self.sent: list[str] = []
        self.sent_pos: Optional[int] = None

    def _popup(self) -> Optional[CommandPopup]:
        try:
            return self.app.query_one(CommandPopup)
        except Exception:  # noqa: BLE001
            return None

    async def _on_key(self, event: Any) -> None:
        skip = getattr(self.app, "skip_intro", None)
        if callable(skip):
            skip()
        if self.read_only:
            await super()._on_key(event)
            return
        popup = self._popup()
        key = event.key
        if popup is not None and popup.active and key in ("up", "down", "tab", "enter"):
            event.prevent_default()
            event.stop()
            if key == "up":
                popup.move(-1)
            elif key == "down":
                popup.move(1)
            else:
                name = popup.current()
                if name:
                    typed = self.text.strip().lstrip("/")
                    if key == "enter" and typed == name:
                        popup.hide()
                        self._submit()
                        return
                    self.load_text(f"/{name} ")
                    self.move_cursor(self.document.end)
                    popup.hide()
            return
        if key == "enter":
            event.prevent_default()
            event.stop()
            self._submit()
            return
        if key in ("ctrl+j", "shift+enter"):
            event.prevent_default()
            event.stop()
            self.insert("\n")
            return
        if key in ("up", "down") and self.sent and (not self.text or self.sent_pos is not None) \
                and "\n" not in self.text:
            event.prevent_default()
            event.stop()
            self._walk_history(-1 if key == "up" else 1)
            return
        await super()._on_key(event)

    def _walk_history(self, step: int) -> None:
        if self.sent_pos is None:
            self.sent_pos = len(self.sent)
        pos = self.sent_pos + step
        if pos >= len(self.sent):
            self.sent_pos = None
            self.load_text("")
            return
        self.sent_pos = max(0, pos)
        self.load_text(self.sent[self.sent_pos])
        self.move_cursor(self.document.end)

    def _submit(self) -> None:
        if self.read_only:
            return
        text = self.text
        if not text.strip():
            return
        if not self.sent or self.sent[-1] != text:
            self.sent.append(text)
        self.sent_pos = None
        self.load_text("")
        self.post_message(self.Submitted(text))


class StatusBar(Static):
    """한 줄 상태 — 대상 · 모델 · 작업 폴더 · 대화 · 서버 · 채팅 엔진 | 지금 하는 일 또는 키 도움말."""

    DEFAULT_CSS = f"StatusBar {{ height: 1; padding: 0 2; color: {DIM}; background: {BG}; }}"

    def show(self, *, target: Optional[M.Target], model: str, folder: Optional[str], session: Optional[str],
             online: Optional[bool], busy: str = "", width: int = 120, engine: Optional[bool] = None,
             read_only: bool = False) -> None:
        left = Text()
        if target is not None:
            left.append(f"{target.glyph} ", style=ACCENT)
            left.append(target.name, style=f"bold {TEXT}")
            tail = target.detail if target.kind == M.WORKFLOW else model
            if tail:
                left.append(f" · {tail}", style=MUTED)
        else:
            left.append("no target", style=DIM)
        if folder:
            name = folder.replace("\\", "/").rstrip("/").split("/")[-1] or folder
            left.append(f"   ⌂ {name}", style=DIM)
        if session:
            left.append(f"   ◷ {session[:13]}" + (" (read-only)" if read_only else ""), style=FAINT)
        if online is None:
            left.append("   ○ connecting", style=FAINT)
        elif online:
            left.append("   ● server", style=OK)
        else:
            left.append("   ● offline", style=ERR)
        if online and engine is False:
            left.append("   ○ chat engine off", style=WARN)
        right = Text(busy, style=ACCENT) if busy else Text.assemble(("/ ", ACCENT), ("commands  ", DIM),
                                                                     ("ctrl+p ", ACCENT), ("palette  ", DIM),
                                                                     ("esc ", ACCENT), ("stop", DIM))
        gap = max(2, width - 4 - left.cell_len - right.cell_len)
        self.update(Text.assemble(left, " " * gap, right))

"""Nabla 채팅 TUI — 인자 없는 `nabla` 가 여는 한 개의 채팅 화면.

기본은 에이전트 하나와의 대화이고, 그 대화는 채팅 엔진 스레드다(D651 3단계). 상대는 엔진이 돌릴 수 있는 에이전트다 - 설계 어시스턴트 Del,
Use in chat 이 켜진 특화 에이전트, 기본 Claude Code · Codex(그 계정). TUI 는 Nabla 의 주인 라우트(`/api/engine/threads*`)를 이 PC 주인의 토큰으로 부르는
사람의 대화이고(설계 §8 결정 4), 같은 대화가 웹 Chat 사이드바에 선다. `/workflows` 로 Team 의 팀을 고르면 그 뒤로 치는 프롬프트마다 그 팀이
돈다 - 엔진 없이 Nabla 의 run 이다. 모든 판정은 서버에 있고(`backend/tui/service.py`), 여기는 보이고 받는 일만 한다. 모양은 D124 — 빈 대화에는 사용자가 준
CLI 화면(움직이는 ∇ · `N A B L A` · 태그라인)이 뜬다. 엔진이 구성되지 않았거나 꺼졌으면 첫 화면이 준비 안내를 보인다(설계 §5.9).

흐름: 입력 → (명령이면) 명령 → (사람의 답을 기다리는 엔진 요청 · 게이트 · 계획이 있고 짧은 답이면) 답 → 대상에 따라 엔진 대화의 다음 말 또는 워크플로
실행. 엔진 대화는 묻기(polling)로 흘려 보인다 - 도는 차례의 시간선을 읽어 답 · 진행 한 줄 · 사람을 기다리는 요청 카드를 그린다(설계 §4.11). Del 이 승인을
청한 계획은 엔진의 계획 길(`/api/engine/design/plans*`)에서 읽어 카드로 세우고 `/approve` 가 그 길로 승인한다. 옛 대화(`runs/chat/sessions`)는 읽기만 한다.
네트워크는 전부 스레드 워커에서 돌고 화면 갱신은 `call_from_thread` 로 돌아온다.
"""
from __future__ import annotations

import json
import os
import sys
import time
from functools import partial
from typing import Any, Optional

from rich.text import Text
from textual import on, work
from textual.worker import get_current_worker
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.command import DiscoveryHit, Hit, Hits, Provider
from textual.containers import Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.theme import Theme

from backend import cli_api
from backend.tui import model as M
from backend.tui.screens import HelpScreen, PickItem, Picker, row
from backend.tui.service import Service
from backend.tui.widgets import (ACCENT, BG, DIM, ERR, FAINT, INK, LINE, MUTED, OK, PANEL, TEXT, WARN, AssistantMessage,
                                 CommandPopup, GateCard, Note, PlanCard, PromptInput, RequestCard, RunCard, StatusBar,
                                 UserMessage, Welcome, spinner_frame, target_line)

# 마크다운 머리글은 흰 굵은 글자(밑줄·억양 없이) — 답의 제목이 링크처럼 보이지 않게
THEME = Theme(name="nabla", primary=ACCENT, secondary=MUTED, accent=ACCENT, warning=WARN, error=ERR, success=OK,
              foreground=TEXT, background=BG, surface=PANEL, panel="#141417", boost="#1b1b1f", dark=True,
              variables={**{f"markdown-h{i}-color": INK for i in range(1, 7)},
                         **{f"markdown-h{i}-text-style": "bold" for i in range(1, 7)},
                         **{f"markdown-h{i}-background": "transparent" for i in range(1, 7)}})
SHORT_YES = frozenset({"y", "a", "yes"})
SHORT_NO = frozenset({"n", "no"})
#: 첨부(`/attach`)는 이번에 엔진의 첨부 길을 잇지 못했다(설계 §5.4 - 일정이 밀리면 첨부만 다음으로) - Chat 탭에서 붙인다
ATTACH_LATER = "Attaching files from the terminal isn't available yet. Attach files in the Chat tab of the web app (/web)."
READ_ONLY = "This is an older chat, so it is read-only. /new starts a new conversation in the chat engine."
HISTORY_PAGES = 20               # 다시 연 대화의 시간선을 읽는 쪽수의 상한(한 쪽 100 항목)


def app_version() -> str:
    from backend.version import app_version as _version  # 판의 정본 한 곳(D145)

    return _version()


class NablaCommands(Provider):
    """Ctrl+P 명령 팔레트 — 슬래시 명령과 같은 목록."""

    async def discover(self) -> Hits:
        for c in M.COMMANDS:
            yield DiscoveryHit(f"/{c.name}", partial(self.app.run_command, c.name, ""), help=c.help)

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        for c in M.COMMANDS:
            label = f"/{c.name}"
            score = matcher.match(f"{label} {c.help}")
            if score > 0:
                yield Hit(score, matcher.highlight(label), partial(self.app.run_command, c.name, ""), help=c.help)


class NablaChat(App[int]):
    TITLE = "nabla"
    COMMANDS = {NablaCommands}
    ENABLE_COMMAND_PALETTE = True
    CSS = f"""
    Screen {{ background: {BG}; color: {TEXT}; }}
    #log {{ height: 1fr; padding: 0 2 1 2; background: {BG};
            scrollbar-size-vertical: 1; scrollbar-color: {LINE}; scrollbar-color-hover: #37373d;
            scrollbar-color-active: {ACCENT}; scrollbar-background: {BG}; scrollbar-background-hover: {BG}; }}
    #bottom {{ height: auto; dock: bottom; background: {BG}; }}
    #composer {{ height: auto; margin: 0 2; padding: 0 1; border: round {LINE}; background: {BG};
                 border-title-color: {ACCENT}; border-title-style: bold; border-subtitle-color: {FAINT}; }}
    #composer:focus-within {{ border: round {ACCENT} 55%; }}
    #prompt {{ height: auto; min-height: 1; max-height: 8; background: {BG}; border: none; padding: 0; }}
    #prompt > .text-area--placeholder {{ color: {FAINT}; }}
    #prompt > .text-area--cursor {{ background: {ACCENT}; color: {BG}; }}
    Markdown {{ background: {BG}; }}
    MarkdownH1 {{ content-align: left middle; }}
    MarkdownFence {{ background: {PANEL}; }}
    """
    BINDINGS = [
        Binding("ctrl+c", "ctrl_c", show=False, priority=True),
        Binding("escape", "escape", show=False),
        Binding("ctrl+n", "new", show=False, priority=True),
        Binding("ctrl+l", "clear", show=False, priority=True),
        Binding("pageup", "scroll(-1)", show=False, priority=True),
        Binding("pagedown", "scroll(1)", show=False, priority=True),
    ]

    def __init__(self, service: Optional[Service] = None, *, motion: bool = True, version: Optional[str] = None,
                 state: Optional[M.CliState] = None, poll: float = 0.5, save_state: bool = True):
        super().__init__()
        self.svc = service or Service()
        self.motion = motion
        self.version = version or app_version()
        self.state = state if state is not None else M.CliState.load()
        self.save_state = save_state
        self.poll = poll
        self.started = time.monotonic()
        self.agents: list[M.Target] = []
        self.workflows: list[M.Target] = []
        self.target: Optional[M.Target] = None
        self.online: Optional[bool] = None
        # 채팅 엔진 — None 은 아직 모름, False 면 `engine_problem` 이 (까닭, 고치는 법)이다(첫 화면 · /agents · 보내기가 그것을 말한다)
        self.engine: Optional[bool] = None
        self.engine_problem: Optional[tuple[str, str]] = None
        self._engine_told = False
        # 지금 대화 — 엔진 스레드 하나(Nabla 가 지은 id). 대화는 한 상대의 것이다: 다른 에이전트를 고르면 다음 말이 새 대화를 연다
        self.thread_id: Optional[str] = None
        self.thread_agent: Optional[str] = None
        self.thread_title = ""
        self.thread_model = ""
        self.reader = M.ThreadReader()
        self.old_chat_id: Optional[str] = None             # 읽기만 하는 옛 대화(`/sessions` 의 Older chats)
        self.permission: Optional[str] = None              # 새 대화의 권한(/permission) — None 이면 서버의 기본(가장 좁은 모드)
        self.folder: Optional[str] = self.state.folder
        self.busy = False
        self.busy_label = ""
        self.busy_since = 0.0
        self.stop_requested = False
        self.live: Optional[Any] = None                     # 지금 도는 말풍선·카드(스피너)
        self.run_id: Optional[str] = None                   # 지금 따라 읽는 엔진 run
        self.pending_plan: Optional[tuple[dict[str, Any], PlanCard]] = None
        self.pending_gates: list[GateCard] = []
        self.pending_requests: list[RequestCard] = []
        self._request_cards: dict[str, RequestCard] = {}    # 이 대화에서 세운 요청 카드 전부 — 답한 요청이 다음 읽기에 잠깐 남아도 다시 세우지 않는다
        self.last_answer = ""
        self.has_content = False
        self._fit_told: set[tuple[str, str]] = set()        # 이 창에서 이미 말한 "기억한 선택을 맞췄다" 한 마디
        self._open_ticket = 0                               # `/sessions` 로 고를 때마다 하나씩 — 늦게 끝난 앞의 열기가 나중에 고른 대화를 덮지 않게
        self._ctrl_c_at = 0.0
        self._intro_skipped = not motion

    # ── 화면 ──────────────────────────────────────────────────────────
    def compose(self) -> ComposeResult:
        yield VerticalScroll(id="log")
        with Vertical(id="bottom"):
            yield CommandPopup(id="popup")
            with Vertical(id="composer"):
                yield PromptInput(id="prompt", placeholder="Ask anything  ·  / for commands  ·  ctrl+j new line")
            yield StatusBar(id="status")

    def on_mount(self) -> None:
        self.register_theme(THEME)
        self.theme = "nabla"
        self.show_welcome(intro=self.motion)
        self.query_one(PromptInput).focus()
        self.refresh_status()
        self.set_interval(0.1, self._tick)
        self.load_targets()

    @property
    def log_view(self) -> VerticalScroll:
        return self.query_one("#log", VerticalScroll)

    def _welcome_line(self) -> Text:
        empty = "connecting…" if self.online is None else ("chat engine off — /workflows runs teams" if self.engine is False
                                                         else "pick an agent with /agents or a team with /workflows")
        return target_line(self.target, self.model_label(), empty=empty)

    def show_welcome(self, *, intro: bool = False) -> None:
        log = self.log_view
        log.remove_children()
        log.mount(Welcome(version=self.version, target_line=self._welcome_line(),
                          motion=self.motion, started=self.started, intro=intro and not self._intro_skipped,
                          size=(self.size.width, self.size.height), id="welcome"))

    def hide_welcome(self) -> None:
        for w in self.query(Welcome):
            w.remove()

    def skip_intro(self) -> None:
        if self._intro_skipped:
            return
        self._intro_skipped = True
        for w in self.query(Welcome):
            w.skip_intro()

    def on_resize(self, event: Any) -> None:
        """크기가 바뀌어 로고 판이 달라질 때만 첫 화면을 다시 짓는다 — 시작할 때 오는 Resize 가 소개를 끊지 않게."""
        welcome = next(iter(self.query(Welcome)), None)
        if welcome is None or self.has_content:
            return
        if Welcome.layout_key((self.size.width, self.size.height)) != getattr(welcome, "fit_key", None):
            self.show_welcome(intro=not self._intro_skipped)

    async def mount_log(self, widget: Any) -> None:
        self.hide_welcome()
        log = self.log_view
        await log.mount(widget)
        log.scroll_end(animate=False)
        log.anchor()

    def note(self, body: Any, kind: str = "info") -> None:
        self.call_later(self.mount_log, Note(body if not isinstance(body, str) else Text(body), kind))

    def _engine_note(self) -> None:
        """채팅 엔진의 준비 안내 한 줄 — 무엇이 문제인가와 고치는 법(웹 Chat 탭의 준비 안내와 같은 명령)."""
        why, hint = self.engine_problem or ("The chat engine isn't ready, and agent chats run in it.", M.START_HINT)
        self.note(Text.assemble(("● ", WARN), (why + " ", TEXT), (hint, MUTED)), "warn")

    def model_label(self) -> str:
        """상태줄·첫 화면·말풍선 머리의 `모델 · 강도` — 열린 대화면 그 대화의 모델, 아니면 새 대화가 싣는 것. 특화 에이전트 · Del 은 엔진이 묶은 것이다."""
        t = self.target
        if t is None or t.kind != M.AGENT:
            return ""
        if self.thread_id and self.thread_agent == t.id and self.thread_model:
            return t.shown_model(self.thread_model)
        model, effort = self._new_pick(t)
        return " · ".join(x for x in (model, effort) if x)

    def _open_model(self) -> str:
        """열린 대화의 모델 - 말풍선의 머리와 꼬리에 쓰는 이름"""
        t = self._find(M.AGENT, self.thread_agent or "")
        return t.shown_model(self.thread_model) if t is not None else self.thread_model

    def _new_pick(self, t: M.Target, info: Optional[M.ModelInfo] = None) -> tuple[Optional[str], Optional[str]]:
        """새 대화가 싣는 (모델, 강도). 특화 에이전트 · Del 은 엔진이 묶은 것(보이기만 하고 싣지 않는다). 기본 에이전트는 기억한 선택을 카탈로그에 맞춘 것이고
        고르지 않은 칸은 그 에이전트의 기본(`resolved_default` - 로스터 · 카탈로그 기본, Nabla 의 다른 화면과 같은 이름)이다. 카탈로그를 아직 못 읽었으면
        고른 그대로이고 고르지 않은 칸은 엔진이 그 대상에 거는 것이다."""
        if t.locked:
            return t.shown_model(t.bound_model), t.bound_effort
        pref = dict(self.state.models.get(t.id) or {})
        info = info if info is not None else self.svc.cached_models_for(t)
        if info is None:
            sub = _submodel_of(pref)
            return (sub or t.bound_model), (pref.get("effort") or (None if sub else t.bound_effort))
        fitted = M.reconcile_pick(info, t, pref)[0]
        r = M.resolved_default(info, t, submodel=_submodel_of(fitted), effort=fitted.get("effort") or None)
        return (r["submodel"] or None), (r["effort"] or None)

    def refresh_status(self) -> None:
        busy = ""
        if self.busy:
            secs = time.monotonic() - self.busy_since
            label = "waiting for you" if (self.pending_gates or self._waiting_requests()) else self.busy_label
            busy = f"{spinner_frame(secs)} {label} {secs:.0f}s · esc to stop" if not self.stop_requested \
                else f"{spinner_frame(secs)} stopping…"
        try:
            bar, composer = self.query_one(StatusBar), self.query_one("#composer", Vertical)
        except NoMatches:
            return                                      # 화면이 닫히는 중이다(도는 차례의 박자가 늦게 왔다)
        bar.show(target=self.target, model=self.model_label(), folder=self.folder, session=self.thread_id or self.old_chat_id,
                 online=self.online, busy=busy, width=self.size.width, engine=self.engine, read_only=self.old_chat_id is not None)
        if self.target is not None:
            composer.border_title = f"{self.target.glyph} {self.target.name}"
            if self.old_chat_id:
                subtitle = "older chat — read-only · /new starts a conversation"
            elif self.target.kind == M.WORKFLOW:
                subtitle = "every prompt runs this team"
            elif self.thread_id and self.thread_agent == self.target.id:
                subtitle = self.thread_title[:60]
            else:
                subtitle = ""
            composer.border_subtitle = subtitle
        for w in self.query(Welcome):
            w.set_target(self._welcome_line())

    def _tick(self) -> None:
        if self.busy:
            live = self.live
            if live is not None and hasattr(live, "tick") and live.is_mounted:
                try:
                    live.tick()
                except NoMatches:                          # 아직 자식이 다 안 붙었다(붙이는 중) — 다음 박자에
                    pass
            self.refresh_status()

    # ── 대상 불러오기 ──────────────────────────────────────────────────
    @work(thread=True, exclusive=True, group="load")
    def load_targets(self) -> None:
        online = self.svc.online()
        settings = self.svc.settings() if online else {}
        engine, problem, agents = (self._read_engine() if online else (None, None, []))
        workflows = self.svc.workflows()
        self.call_from_thread(self._targets_loaded, online, settings, engine, problem, agents, workflows)

    def _read_engine(self) -> tuple[bool, Optional[tuple[str, str]], list[M.Target]]:
        """(워커에서) 채팅 엔진의 준비와 상대 목록 — (준비됐나, 까닭과 고치는 법, 상대들). 상대 목록은 엔진에 물어 지금 돌 수 있는가를 줄마다 붙인다."""
        problem = M.engine_problem(self.svc.engine_status())
        if problem is not None:
            return False, problem, []
        try:
            rows = self.svc.engine_targets()
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            detail = exc.detail if isinstance(exc, cli_api.ApiError) else str(exc)
            return False, (f"The chat engine could not list agents: {' '.join(detail.split())[:200]}", M.START_HINT), []
        return True, None, M.targets_from(rows, self.svc.roster())

    def _targets_loaded(self, online: bool, settings: dict[str, Any], engine: Optional[bool], problem: Optional[tuple[str, str]],
                        agents: list[M.Target], workflows: list[M.Target]) -> None:
        was_online = self.online
        self.online = online
        self._settings = settings if isinstance(settings, dict) else {}
        self.engine, self.engine_problem = engine, problem
        self.agents = agents
        self.workflows = workflows
        if self.target is None:
            self.target = M.default_target(settings, self.state, agents, workflows)
        else:
            self.target = self._find(self.target.kind, self.target.id) or self.target
        self.refresh_status()
        if not online and was_online is not False:
            self.note(Text.assemble(("● ", ERR), (f"Nabla server is not reachable at {self.svc.base}. ", TEXT),
                                    ("Chats need it — start the resident server (or `python -m backend.serve --port 8000`). "
                                     "Saved teams still show in /workflows; run one with `nabla run <team> \"<prompt>\"`.",
                                     MUTED)), "err")
        elif online and engine is False and not self._engine_told:
            self._engine_told = True
            self._engine_note()

    def _find(self, kind: str, tid: str) -> Optional[M.Target]:
        pool = self.agents if kind == M.AGENT else self.workflows
        return next((t for t in pool if t.id == tid), None)

    # ── 입력 ──────────────────────────────────────────────────────────
    @on(PromptInput.Changed, "#prompt")
    def _prompt_changed(self, event: PromptInput.Changed) -> None:
        self.query_one(CommandPopup).show_for(event.text_area.text)

    @on(PromptInput.Submitted)
    def _prompt_submitted(self, event: PromptInput.Submitted) -> None:
        self.query_one(CommandPopup).hide()
        self.handle_input(event.text)

    def handle_input(self, text: str) -> None:
        s = text.strip()
        if not s:
            return
        parsed = M.parse_command(s)
        if parsed is not None:
            self.run_command(*parsed)
            return
        if s.startswith("/") and not s.startswith("//"):
            self.note(f"unknown command {s.split()[0]} — /help lists them", "warn")
            return
        if s.startswith("//"):
            s = s[1:]                                 # `//…` 는 슬래시로 시작하는 보통 메시지
        low = s.lower()
        if self._waiting_requests() and (low in SHORT_YES or low in SHORT_NO):
            self.answer_request(low in SHORT_YES, "")
            return
        if self.pending_gates and (low in SHORT_YES or low in SHORT_NO):
            self.answer_gate(low in SHORT_YES, "")
            return
        if self.pending_plan is not None and not self.busy and low in SHORT_YES:
            self.approve_plan(said=s)
            return
        if self.busy:
            self.note("a turn is still running — wait, or press esc to stop it", "warn")
            return
        if self.old_chat_id:
            self.note(READ_ONLY, "warn")
            self._refill(text)
            return
        if self.target is None:
            if self.engine is False:
                self._engine_note()
            else:
                self.note("no agent or workflow yet — pick one with /agents or /workflows", "warn")
            return
        if self.target.kind == M.WORKFLOW:
            self.start_workflow(s)
        else:
            self.start_agent_turn(s)

    def _refill(self, text: str) -> None:
        """보내지 않은 글을 입력칸에 돌려놓는다 — 그사이 쓴 글은 그 뒤에 남긴다."""
        try:
            prompt = self.query_one(PromptInput)
        except NoMatches:
            return
        prompt.load_text("\n\n".join(t for t in (text, prompt.text) if t.strip()))

    # ── 에이전트 대화(엔진 스레드) ─────────────────────────────────────
    def _begin(self, label: str, live: Any) -> None:
        self.busy = True
        self.busy_label = label
        self.busy_since = time.monotonic()
        self.stop_requested = False
        self.live = live
        self.refresh_status()

    def _end(self) -> None:
        self.busy = False
        self.stop_requested = False
        self.live = None
        self.refresh_status()

    def start_agent_turn(self, text: str, *, said: Optional[str] = None, note: str = "", same_thread: bool = False) -> None:
        """한 차례를 보낸다 - 열린 대화가 이 상대의 것이면 그 대화의 다음 말, 아니면 새 대화다(`same_thread` 는 열린 대화에 늘 보낸다 - 승인 뒤의 제작).
        새 대화의 작업 폴더 · 권한은 보내는 때의 것이다."""
        target = self.target
        assert target is not None
        if same_thread and self.thread_id:
            target = self._find(M.AGENT, self.thread_agent or "") or target
        new = not (self.thread_id and (same_thread or self.thread_agent == target.id))
        if new and target.available is False:
            self.note(f"{target.name} can't chat right now — {target.reason or 'it is not available in the chat engine'}", "warn")
            self._refill(said or text)
            return
        if new and self.engine is False:
            self._engine_note()
            self._refill(said or text)
            return
        if self.pending_plan is not None and not same_thread:
            self.pending_plan[1].settle("the conversation moved on")
            self.pending_plan = None
        user = UserMessage(said or text, note=note)
        msg = AssistantMessage(target.name, self.model_label() if not new else " · ".join(x for x in self._new_pick(target) if x))
        self._begin("thinking", msg)
        snap = (self.folder, self.permission)
        self.call_later(self._mount_turn, (user, msg), partial(self._agent_worker, text, target, msg, new, snap))

    async def _mount_turn(self, widgets: tuple[Any, ...], start: Any) -> None:
        """말풍선·카드를 **다 붙인 뒤에** 워커를 띄운다 — 답이 먼저 오면(빠른 서버·가짜) 아직 없는 본문에 쓰려다 깨진다."""
        for w in widgets:
            await self.mount_log(w)
        start()

    @work(thread=True, group="turn")
    def _agent_worker(self, text: str, target: M.Target, msg: AssistantMessage, new: bool,
                      snap: tuple[Optional[str], Optional[str]]) -> None:
        folder, permission = snap
        started = time.monotonic()
        try:
            if new:
                model, effort = self._fit_new_pick(target, msg)
                if self.stop_requested:
                    self.call_from_thread(self._agent_failed, msg, "stopped before starting")
                    return
                res = self.svc.start_thread(M.thread_body(target, text, folder=folder, permission=permission, model=model, effort=effort))
                self.call_from_thread(self._thread_started, target, res)
                thread_id = str(res["threadId"])
            else:
                thread_id = str(self.thread_id)
                if self.stop_requested:
                    self.call_from_thread(self._agent_failed, msg, "stopped before starting")
                    return
                res = self.svc.send(thread_id, text)
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            if new and isinstance(exc, cli_api.ApiError) and exc.status == 400 and not target.locked:
                self.svc.forget_models()       # 기억한 카탈로그로 고른 모델 · 강도를 엔진이 거절했다 — 목록이 바뀌었으니 다음에 새로 읽는다
            self.call_from_thread(self._agent_failed, msg, str(exc))
            return
        self._follow(target, msg, thread_id, res.get("runId") if isinstance(res.get("runId"), str) else None, started)

    def _follow(self, target: M.Target, msg: AssistantMessage, thread_id: str, run_id: Optional[str], started: float) -> None:
        """(워커에서) 그 차례가 끝날 때까지 대화를 읽어 흘려 보인다. 화면이 닫히면 놓는다 — 차례는 엔진에서 계속 돌고 대화는 Chat 탭에 남는다."""
        worker = get_current_worker()
        self.call_from_thread(self._set_run, run_id)
        try:
            view = self.svc.follow_thread(thread_id, run_id, self.reader, partial(self._turn_view_bg, msg, thread_id, run_id),
                                          should_stop=lambda: self.stop_requested, poll=self.poll, abandon=lambda: worker.is_cancelled)
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self._agent_failed, msg, str(exc))
            return
        if worker.is_cancelled or view.get("abandoned"):
            return
        self.call_from_thread(self._agent_done, msg, target, thread_id, run_id, view, time.monotonic() - started)

    def _set_run(self, run_id: Optional[str]) -> None:
        self.run_id = run_id

    def _fit_new_pick(self, target: M.Target, msg: AssistantMessage) -> tuple[Optional[str], Optional[str]]:
        """(워커에서) 새 대화의 모델 · 강도 — 기본 에이전트는 기억한 선택을 보내기 전에 지금 카탈로그에 맞춘다(낡은 선택은 엔진이 400 으로 거절한다).
        카탈로그를 못 읽으면 기억한 그대로다."""
        if target.locked:
            return None, None
        try:
            info = self.svc.models_for(target)
        except (cli_api.ServerUnavailable, cli_api.ApiError):
            info = None
        pref = dict(self.state.models.get(target.id) or {})
        if info is not None and (pref.get("model") or pref.get("effort")):
            fitted, said = M.reconcile_pick(info, target, pref)
            if said:
                self.call_from_thread(self._pick_fitted, target, pref, M.lasting_pick(info, target, pref), said)
        model, effort = self._new_pick(target, info)
        label = " · ".join(x for x in (model, effort) if x)
        if label:
            self.call_from_thread(msg.set_model, label)
        return model, effort

    def _pick_fitted(self, t: M.Target, stored: dict[str, Any], lasting: dict[str, Any], said: list[str]) -> None:
        """기억한 선택을 맞춘 것을 한 창에서 한 번만 한 줄로 알린다. 기억(config/cli.json)에서는 다시 올 수 없는 것(`lasting` — 은퇴 · 로스터 목록 밖)만
        지운다 — 한 세션이 읽은 목록 하나로 사람이 고른 것을 지우지 않는다. 그사이 사람이 새로 골랐으면 옛 선택의 일은 쓰지도 말하지도 않는다."""
        if dict(self.state.models.get(t.id) or {}) != stored:
            return
        if lasting != stored:
            self._set_roster_pref(t, lasting)
        told = (t.id, json.dumps(stored, sort_keys=True, default=str))
        if told not in self._fit_told:
            self._fit_told.add(told)
            self.note(f"{t.name} · " + " · ".join(said))

    def _thread_started(self, target: M.Target, res: dict[str, Any]) -> None:
        """새 대화가 엔진에 섰다 — 이 화면의 대화가 그 스레드가 된다(Chat 탭의 사이드바에도 선다)."""
        thread = res.get("thread") if isinstance(res.get("thread"), dict) else {}
        self.thread_id = str(res["threadId"])
        self.thread_agent = target.id
        self.thread_title = str(thread.get("title") or "")
        self.thread_model = " · ".join(x for x in (res.get("model"),) if isinstance(x, str) and x)
        self.reader = M.ThreadReader()
        self._request_cards = {}
        self.old_chat_id = None
        self.state.remember(target)
        self._persist_state()
        self.refresh_status()

    def _turn_view_bg(self, msg: AssistantMessage, thread_id: str, run_id: Optional[str], view: dict[str, Any]) -> None:
        self.call_from_thread(self._turn_view, msg, thread_id, run_id, view)

    async def _turn_view(self, msg: AssistantMessage, thread_id: str, run_id: Optional[str], view: dict[str, Any]) -> None:
        """읽기 한 번 — 그 차례의 답을 갈아 끼우고, 진행 한 줄과 사람을 기다리는 요청 카드를 맞춘다."""
        if thread_id != self.thread_id:
            return
        model = view["thread"].get("model")
        if isinstance(model, str) and model:
            self.thread_model = model
        answer = self.reader.answer(run_id)
        if answer != msg.text:
            await msg.show_text(answer)
            self.log_view.scroll_end(animate=False)
        msg.set_activity(self.reader.activity(run_id))
        await self._sync_requests(thread_id, view, msg.name_)

    async def _sync_requests(self, thread_id: str, view: dict[str, Any], who: str = "") -> None:
        """기다리는 요청 카드를 엔진의 읽기에 맞춘다 — 새 요청은 카드로 세우고(벨), 읽기에서 사라진 요청(엔진 화면에서 답했다 · 그 차례가 끝났다)은 카드를 걷는다."""
        rows = M.pending_requests(view)
        live = {r["requestId"] for r in rows}
        for r in rows:
            if r["requestId"] in self._request_cards:
                continue
            card = RequestCard(r, who)
            card.thread_id = thread_id
            self._request_cards[r["requestId"]] = card
            self.pending_requests.append(card)
            await self.mount_log(card)
            self.bell()
        for card in list(self.pending_requests):
            if card.request_id not in live:
                self.pending_requests.remove(card)
                run = M.run_of(view, card.request.get("runId"))
                ended = run is not None and run.get("status") in M.RUN_DONE
                card.settle("not answered — the turn ended" if ended else "answered elsewhere")
        self.refresh_status()

    def _waiting_requests(self) -> list[RequestCard]:
        return [c for c in self.pending_requests if c.answerable]

    async def _agent_done(self, msg: AssistantMessage, target: M.Target, thread_id: str, run_id: Optional[str],
                          view: dict[str, Any], seconds: float) -> None:
        run = M.run_of(view, run_id) or {}
        status = str(run.get("status") or "")
        text = self.reader.answer(run_id) or str(run.get("finalText") or "")
        await msg.show_text(text)
        ok = status == "completed"
        if ok:
            error = ""
        elif view.get("gaveUp") or status in M.RUN_STOPPED:
            error = "stopped"
        elif status in M.RUN_FAILED:
            error = f"{status} — open the conversation in the Chat tab to see why"
        else:
            error = status or "the turn did not finish"
        msg.finish(M.run_meta(run or {"status": "stopped" if view.get("gaveUp") else status}, seconds, self._open_model() or None),
                   ok=ok, error=error)
        if text:
            self.last_answer = text
        self.has_content = True
        for card in list(self.pending_requests):
            if card.request.get("runId") == run_id:
                self.pending_requests.remove(card)
                card.settle("not answered — the turn ended")
        self.run_id = None
        self._end()
        if target.platform and ok:
            self._plans_worker(thread_id, msg)
        self.log_view.scroll_end(animate=False)

    def _agent_failed(self, msg: AssistantMessage, error: str) -> None:
        msg.finish("", ok=False, error=error)
        self.run_id = None
        self._end()

    # ── 엔진 요청(명령 · 파일 · 권한 승인 - 설계 §4.8) ─────────────────────
    def answer_request(self, approve: bool, note: str) -> None:
        waiting = self._waiting_requests()
        if not waiting:
            self.note("nothing is waiting for an answer here", "warn")
            return
        card = waiting[0]
        self.pending_requests.remove(card)
        card.settle(("approving" if approve else "declining") + " …")
        self.refresh_status()
        self._request_worker(card, approve, note)

    @work(thread=True, group="aux")
    def _request_worker(self, card: RequestCard, approve: bool, note: str) -> None:
        try:
            noted = self.svc.answer_request(card.thread_id, card.request_id, "accept" if approve else "decline", note)
        except cli_api.ApiError as exc:
            if exc.status in (404, 409):
                self.call_from_thread(card.settle, "answered elsewhere")      # 엔진 화면에서 먼저 답했다 · 그 요청이 없어졌다
                return
            self.call_from_thread(self._request_failed, card, str(exc))
            return
        except cli_api.ServerUnavailable as exc:
            self.call_from_thread(self._request_failed, card, str(exc))
            return
        word = "approved" if approve else "declined"
        dropped = bool(note.strip()) and not approve and not noted
        self.call_from_thread(card.settle, word + (f" — {note.strip()}" if noted else "") +
                              (" — this request takes no note; tell the agent in your next message" if dropped else ""))

    def _request_failed(self, card: RequestCard, error: str) -> None:
        """답이 닿지 않았다 — 카드를 다시 열어 한 번 더 답할 수 있게 한다."""
        if card.is_mounted and card not in self.pending_requests:
            card.reopen()
            self.pending_requests.insert(0, card)
        self.refresh_status()
        self.note(f"✗ could not answer the request — {error}", "err")

    # ── 계획 승인(Del, D652 - 엔진의 계획 길) ────────────────────────────
    @work(thread=True, group="aux")
    def _plans_worker(self, thread_id: str, msg: Optional[AssistantMessage] = None) -> None:
        row = M.plan_row_for(self.svc.design_plans(), thread_id)
        if row is not None:
            self.call_from_thread(self._show_plan, thread_id, row, msg)

    async def _show_plan(self, thread_id: str, row: dict[str, Any], msg: Optional[AssistantMessage] = None) -> None:
        if thread_id != self.thread_id:
            return
        if self.pending_plan is not None:
            if self.pending_plan[0].get("planHash") == row.get("planHash"):
                return
            self.pending_plan[1].settle("replaced by a newer plan")
        card = PlanCard(row, approvable=not row.get("approved"))
        if msg is not None and msg.is_mounted:
            await msg.add_extra(card)
            self.log_view.scroll_end(animate=False)
        else:
            await self.mount_log(card)
        if card.approvable:
            self.pending_plan = (row, card)

    def approve_plan(self, said: Optional[str] = None) -> None:
        if self.pending_plan is None:
            self.note("there is no plan waiting — ask Del to design something first", "warn")
            return
        if self.busy:
            self.note("wait for the running turn to finish", "warn")
            return
        row, card = self.pending_plan
        self.pending_plan = None
        card.settle("approving …")
        self._approve_worker(row, card, said)

    @work(thread=True, group="aux")
    def _approve_worker(self, row: dict[str, Any], card: PlanCard, said: Optional[str]) -> None:
        try:
            self.svc.approve_plan(str(row["threadId"]), int(row["revision"]), str(row["planHash"]))
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self._plan_not_decided, row, card, "approve", str(exc))
            return
        self.call_from_thread(self._plan_approved, row, card, said)

    def _plan_approved(self, row: dict[str, Any], card: PlanCard, said: Optional[str]) -> None:
        """승인이 섰다 — Del 에게 지으라고 보낸다(그 대화의 다음 말). Del 은 승인을 도구로 다시 확인한 뒤 짓는다."""
        card.settle("approved — building it now")
        if self.thread_id != row.get("threadId"):
            self.note("the plan is approved — open its conversation with /sessions and ask Del to build it")
            return
        if self.busy:
            self.note("the plan is approved — tell Del to build it when the running turn ends")
            return
        self.start_agent_turn(M.BUILD_REQUEST, said=said, note="approved the plan above — building it now", same_thread=True)

    def reject_plan(self) -> None:
        if self.pending_plan is None:
            self.note("nothing is waiting for an answer", "warn")
            return
        row, card = self.pending_plan
        self.pending_plan = None
        card.settle("sending it back …")
        self._reject_worker(row, card)

    @work(thread=True, group="aux")
    def _reject_worker(self, row: dict[str, Any], card: PlanCard) -> None:
        try:
            self.svc.reject_plan(str(row["threadId"]), int(row["revision"]), str(row["planHash"]))
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self._plan_not_decided, row, card, "send back", str(exc))
            return
        self.call_from_thread(card.settle, "not built — reply to change the plan")

    def _plan_not_decided(self, row: dict[str, Any], card: PlanCard, verb: str, error: str) -> None:
        """승인 · 거절이 서지 않았다(정책이 웹 승인을 요구한다 · 계획이 그새 바뀌었다 409 등) — 카드를 다시 열어 한 번 더 할 수 있게 하고, 바뀐 계획이면 다시 읽는다."""
        if self.pending_plan is None and card.is_mounted:
            card.reopen()
            self.pending_plan = (row, card)
        self.note(f"✗ could not {verb} the plan — {error}", "err")
        if self.thread_id == row.get("threadId"):
            self._plans_worker(str(row["threadId"]))

    # ── 워크플로(팀 run - 엔진 없이) ──────────────────────────────
    def start_workflow(self, text: str) -> None:
        team = self.target
        assert team is not None
        if not self.online:
            self.note(Text.assemble(("the server is offline — run it here with  ", MUTED),
                                    (f'nabla run {team.id} "{text}"', f"bold {TEXT}")), "warn")
            return
        if team.workspace_policy == "required" and not self.folder:
            self.note(f"{team.name} works in a git repo — pick one with /folder first", "warn")
            return
        user = UserMessage(text)
        card = RunCard(team)
        self._begin("running", card)
        self.call_later(self._mount_turn, (user, card), partial(self._workflow_worker, text, team, card))

    @work(thread=True, group="turn")
    def _workflow_worker(self, text: str, team: M.Target, card: RunCard) -> None:
        try:
            workspace = self.folder if team.workspace_policy != "none" else None
            res = self.svc.run_workflow(team.id, text, workspace)
            run_id = str(res["run_id"])
            worker = get_current_worker()
            run = self.svc.follow(run_id, partial(self._workflow_event_bg, card, run_id),
                                  should_stop=lambda: self.stop_requested, poll=self.poll,
                                  abandon=lambda: worker.is_cancelled)
            if worker.is_cancelled:
                return
            self.call_from_thread(self._workflow_done, card, team, text, run)
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self._workflow_failed, card, str(exc))

    def _workflow_event_bg(self, card: RunCard, run_id: str, e: dict[str, Any]) -> None:
        self.call_from_thread(self._workflow_event, card, run_id, e)

    async def _workflow_event(self, card: RunCard, run_id: str, e: dict[str, Any]) -> None:
        kind = e.get("event")
        if kind == "approval_required":
            gate = GateCard(e, run_id, card)
            self.pending_gates.append(gate)
            await self.mount_log(gate)
            self.refresh_status()
            self.bell()
        elif kind in ("node_end", "node_state") and self.pending_gates:
            node = str(e.get("node") or "")
            state = e.get("state")
            if kind == "node_end" or state in ("running", "done", "failed", "stopped", "skipped"):
                for gate in list(self.pending_gates):
                    if gate.node == node:                     # 웹(또는 다른 창)에서 답했다
                        self.pending_gates.remove(gate)
                        card.gate_update(node, "·", f"{node} answered elsewhere", "dim")
                        await gate.remove()
        card.add_event(e)

    async def _workflow_done(self, card: RunCard, team: M.Target, text: str, run: dict[str, Any]) -> None:
        out = str(run.get("final_output") or "")
        status = str(run.get("status") or "")
        ok = status in ("completed", "done")
        await card.set_output(out)
        meta = M.team_meta(run)
        if not ok and run.get("error"):
            meta += f" — {' '.join(str(run['error']).split())[:160]}"
        card.reconcile(run.get("node_executions") or [])   # 마지막 폴링 뒤의 노드 끝은 run.json 에만 있다
        card.finish(meta + f" · {cli_api.web_url()}", ok=ok)
        for gate in self.pending_gates:
            card.gate_update(gate.node, "⚠", f"{gate.node} was not answered", "warn")
            await gate.remove()
        self.pending_gates = []
        if out:
            self.last_answer = out
        self.has_content = True
        self._end()
        self.log_view.scroll_end(animate=False)

    def _workflow_failed(self, card: RunCard, error: str) -> None:
        card.finish(f"✗ {error}", ok=False)
        self._end()

    # ── 게이트(D109 · D121) ───────────────────────────────────────────
    def answer_gate(self, approve: bool, note: str) -> None:
        if not self.pending_gates:
            self.note("nothing is waiting for an answer", "warn")
            return
        gate = self.pending_gates.pop(0)
        gate.settle(("approving" if approve else "rejecting") + (f" — {note}" if note else "") + " …")
        self.refresh_status()
        self._gate_worker(gate, approve, note)

    @work(thread=True, group="aux")
    def _gate_worker(self, gate: GateCard, approve: bool, note: str) -> None:
        try:
            self.svc.answer_gate(gate.run_id, gate.node, approve, note)
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self._gate_failed, gate, str(exc))
            return
        self.call_from_thread(self._gate_done, gate, approve, note)

    async def _gate_done(self, gate: GateCard, approve: bool, note: str) -> None:
        """서버가 답을 받았다 — 카드는 걷고 흐름 줄에 결말을 남긴다(최종 출력이 대화의 마지막에 오게)."""
        if gate.card is not None:
            word = "approved" if approve else "rejected"
            gate.card.gate_update(gate.node, "✓" if approve else "✗", f"{gate.node} {word}" + (f" — {note}" if note else ""),
                                  "ok" if approve else "err")
        if gate.is_mounted:
            await gate.remove()

    def _gate_failed(self, gate: GateCard, error: str) -> None:
        """답이 서버에 닿지 않았다 — 카드를 다시 열어 한 번 더 답할 수 있게 한다."""
        if gate.is_mounted and gate not in self.pending_gates:
            gate.reopen()
            self.pending_gates.insert(0, gate)
        self.note(f"✗ could not answer {gate.node} — {error}", "err")

    # ── 대화 ──────────────────────────────────────────────────────────
    def reset_conversation(self) -> None:
        """새 대화(/new · ctrl+n · /sessions 로 다른 대화를 열 때) — 다음 말이 새 엔진 대화를 연다."""
        self.thread_id = None
        self.thread_agent = None
        self.thread_title = ""
        self.thread_model = ""
        self.reader = M.ThreadReader()
        self.old_chat_id = None
        self.pending_plan = None
        self.pending_gates = []
        self.pending_requests = []
        self._request_cards = {}
        self.last_answer = ""
        self.has_content = False

    # ── 명령 ──────────────────────────────────────────────────────────
    def run_command(self, name: str, arg: str = "") -> None:
        handler = getattr(self, f"cmd_{name}", None)
        if handler is None:
            self.note(f"/{name} is not available", "warn")
            return
        handler(arg)

    def cmd_help(self, arg: str) -> None:
        self.push_screen(HelpScreen())

    def cmd_exit(self, arg: str) -> None:
        self.exit(0)

    def cmd_new(self, arg: str) -> None:
        if self.busy:
            self.note("stop the running turn first (esc)", "warn")
            return
        self.reset_conversation()
        self.show_welcome(intro=False)
        self.refresh_status()

    def cmd_clear(self, arg: str) -> None:
        self.log_view.remove_children()
        if not self.has_content:
            self.show_welcome(intro=False)
        else:
            self.note("cleared — the conversation continues (/new starts over)")

    def cmd_stop(self, arg: str) -> None:
        if not self.busy:
            self.note("nothing is running")
            return
        self.stop_requested = True
        self.refresh_status()

    def cmd_approve(self, arg: str) -> None:
        if self._waiting_requests():
            self.answer_request(True, arg)
        elif self.pending_gates:
            self.answer_gate(True, arg)
        elif self.pending_plan is not None:
            self.approve_plan(said=arg or None)
        else:
            self.note("nothing is waiting for approval", "warn")

    def cmd_reject(self, arg: str) -> None:
        if self._waiting_requests():
            self.answer_request(False, arg)
        elif self.pending_gates:
            self.answer_gate(False, arg)
        elif self.pending_plan is not None:
            self.reject_plan()
        else:
            self.note("nothing is waiting for an answer", "warn")

    def cmd_copy(self, arg: str) -> None:
        if not self.last_answer:
            self.note("no answer to copy yet")
            return
        self.copy_to_clipboard(self.last_answer)
        self.note(f"copied {len(self.last_answer)} characters")

    def cmd_web(self, arg: str) -> None:
        url = cli_api.web_url()
        try:
            self.open_url(url)
        except Exception:  # noqa: BLE001 — 브라우저를 못 열어도 주소는 보인다
            pass
        self.note(Text.assemble(("web  ", DIM), (url, f"bold {ACCENT}")))

    def cmd_attach(self, arg: str) -> None:
        self.note(ATTACH_LATER, "warn")

    def cmd_status(self, arg: str) -> None:
        t = self.target
        if t is not None and t.kind == M.AGENT and not t.locked:
            self._status_worker(t)          # 고르지 않은 칸의 이름은 카탈로그를 읽어야 안다 — 짐작하지 않는다
        else:
            self._show_status()

    @work(thread=True, group="aux")
    def _status_worker(self, t: M.Target) -> None:
        try:
            self.svc.models_for(t)
        except (cli_api.ServerUnavailable, cli_api.ApiError):
            pass                            # 못 읽으면 아는 만큼만
        self.call_from_thread(self._show_status)

    def _show_status(self) -> None:
        t = self.target
        model = self.model_label()
        if t is not None and t.kind == M.AGENT and t.locked:
            model = (model or "the chat engine's choice") + (" (set for the agent)" if not t.platform else "")
        elif t is not None and t.kind == M.AGENT:
            note = self._model_source_note(t)
            model = (model or "the chat engine's default") + (f" ({note})" if note and not self.thread_id else "")
        else:
            model = model or "none"
        if self.engine is None:
            engine = "unknown"
        elif self.engine:
            engine = "ready"
        else:
            engine = (self.engine_problem or ("not ready", ""))[0]
        permission = self.permission or M.DEFAULT_PERMISSION
        if self.old_chat_id:
            conversation = f"older chat {self.old_chat_id} (read-only)"
        elif self.thread_id:
            conversation = f"{self.thread_title or 'conversation'} · {self.thread_id[:8]} (in the Chat tab too)"
        else:
            conversation = "new (starts with your next message)"
        rows = [("server", f"{self.svc.base}  " + ("online" if self.online else "offline")),
                ("engine", engine),
                ("target", f"{t.glyph} {t.name} ({t.kind} · {t.id})" if t else "none"),
                ("model", model),
                ("access", f"{permission} — {M.PERMISSION_NOTES[permission]}" + ("" if self.permission else " (default)")),
                ("folder", self.folder or "none — agents work in the chat engine's scratch folder"),
                ("chat", conversation),
                ("version", f"v{self.version}")]
        body = Text()
        for i, (k, v) in enumerate(rows):
            if i:
                body.append("\n")
            body.append(f"{k:9}", style=DIM)
            body.append(v, style=TEXT)
        self.note(body)

    def _model_source_note(self, t: Optional[M.Target]) -> str:
        """/status 꼬리 — 고르지 않은 모델 칸이 어디서 왔나(로스터 · 카탈로그 기본). 웹 칩 툴팁과 같은 말(`M.FROM_NOTE`). 모델을 골랐거나 모르면 빈 글."""
        if t is None or t.kind != M.AGENT or t.locked or _submodel_of(dict(self.state.models.get(t.id) or {})):
            return ""
        info = self.svc.cached_models_for(t)
        if info is None:
            return ""
        return M.FROM_NOTE.get(M.resolved_default(info, t)["model_from"], "")

    def cmd_agents(self, arg: str) -> None:
        self._agents_worker()

    @work(thread=True, exclusive=True, group="list")
    def _agents_worker(self) -> None:
        """상대 목록을 엔진에 다시 묻는다 - 엔진이 뜨고 지거나 Agent Hub 에서 Use in chat 을 켜고 끄면 목록이 바뀐다."""
        online = self.svc.online()
        engine, problem, agents = self._read_engine() if online else (None, None, [])
        self.call_from_thread(self._show_agents, online, engine, problem, agents)

    def _show_agents(self, online: bool, engine: Optional[bool], problem: Optional[tuple[str, str]], agents: list[M.Target]) -> None:
        self.online = online
        self.engine, self.engine_problem = engine, problem
        self.agents = agents
        if self.target is None:
            self.target = M.default_target(getattr(self, "_settings", {}), self.state, agents, self.workflows)
        elif self.target.kind == M.AGENT:
            self.target = self._find(M.AGENT, self.target.id) or self.target
        self.refresh_status()
        if not agents:
            if not online:
                self.note(f"✗ Nabla server is not reachable at {self.svc.base}", "err")
            elif engine is False:
                self._engine_note()
            else:
                self.note("no agents can chat in the chat engine yet — turn one on for Chat in Agent Hub", "warn")
            return
        items = []
        for t in self.agents:
            if t.available is False:
                tail, style = (t.reason or "not available"), ERR
            else:
                tail, style = ("design assistant", ACCENT) if t.platform else ("ready", OK)
            items.append(PickItem(f"agent:{t.id}", row(t.glyph, t.name, "" if t.platform else t.detail, tail, tail_style=style),
                                  f"{t.name} {t.id} {t.detail}", disabled=t.available is False))
        current = f"agent:{self.target.id}" if self.target and self.target.kind == M.AGENT else None
        self.push_screen(Picker("Agents", items, hint="agents in the chat engine — Del designs agents and teams",
                                selected=current), self._picked_target)

    def cmd_workflows(self, arg: str) -> None:
        self._workflows_worker()

    @work(thread=True, exclusive=True, group="list")
    def _workflows_worker(self) -> None:
        workflows = self.svc.workflows()
        self.call_from_thread(self._show_workflows, workflows)

    def _show_workflows(self, workflows: list[M.Target]) -> None:
        self.workflows = workflows
        if not workflows:
            self.note("no teams yet — design one with Del (/agents → Del) or in the web app", "warn")
            return
        items = [PickItem(f"workflow:{t.id}", row(t.glyph, t.name, t.detail, t.id), f"{t.name} {t.id}")
                 for t in workflows]
        current = f"workflow:{self.target.id}" if self.target and self.target.kind == M.WORKFLOW else None
        self.push_screen(Picker("Workflows", items, hint="teams from Agent Teams — after choosing, every prompt runs the team",
                                selected=current), self._picked_target)

    def _picked_target(self, choice: Optional[str]) -> None:
        if not choice:
            return
        kind, _, tid = choice.partition(":")
        t = self._find(kind, tid)
        if t is None:
            return
        changed = self.target is None or (self.target.kind, self.target.id) != (t.kind, t.id)
        self.target = t
        if changed and self.pending_plan is not None:
            self.pending_plan[1].settle("the conversation moved to another target")
            self.pending_plan = None
        # 고르기만으로는 아무 일도 없다 — 다른 에이전트에게 보내는 다음 말이 새 대화를 연다(대화는 한 상대의 것이다)
        ahead = kind == M.AGENT and ((self.thread_id is not None and self.thread_agent != t.id) or self.old_chat_id is not None)
        self.state.remember(t)
        self._persist_state()
        self.refresh_status()
        if kind == M.WORKFLOW:
            self.note(Text.assemble(("now running  ", DIM), ("⧉ ", ACCENT), (t.name, f"bold {INK}"),
                                    (f"  {t.detail} — every prompt runs this team · /agents to go back to a chat", MUTED)))
        else:
            self.note(Text.assemble(("now talking to  ", DIM), ("∇ ", ACCENT), (t.name, f"bold {INK}"),
                                    *((("  — your next message starts a new conversation", MUTED),) if ahead else ())))

    def _persist_state(self) -> None:
        self.state.folder = self.folder
        if self.save_state:
            self.state.save()

    # ── 모델·강도(/model · /effort - 기본 에이전트) ───────────────────────
    # 기본 에이전트는 카탈로그 한 행을 읽는다(config/cli.json 에 기억). 고른 것은 새 대화가 실는다 - 엔진 대화는 연 뒤에 모델을 바꾸지 않는다(그 대화는 그 모델로
    # 이어 간다). 특화 에이전트 · Del 은 엔진이 모델 · 강도를 묶는다. 인자를 주면 창 없이 그 이름을 맞춘다 — `/model sonnet` · `/effort high` · `/model default`.
    def cmd_model(self, arg: str) -> None:
        self._dial("model", arg)

    def cmd_effort(self, arg: str) -> None:
        self._dial("effort", arg)

    def _dial(self, what: str, arg: str) -> None:
        t = self.target
        if t is None or t.kind != M.AGENT:
            self.note(f"/{what} is for a single agent — pick one with /agents", "warn")
        elif t.locked:
            runs = " · ".join(x for x in (t.shown_model(t.bound_model), t.bound_effort) if x) or "the model set for it"
            where = "" if t.platform else " — change it in Agent Hub"
            self.note(f"{t.name} runs on {runs} in chat{where}", "warn")
        else:
            self._model_worker(t, what, arg)

    def _for_next(self, t: M.Target) -> str:
        """열린 대화가 이 에이전트의 것이면 고른 것은 다음 새 대화부터라는 꼬리."""
        return " — for your next conversation (/new)" if self.thread_id and self.thread_agent == t.id else ""

    @work(thread=True, group="list")
    def _model_worker(self, t: M.Target, what: str, arg: str) -> None:
        try:
            info = self.svc.models_for(t)
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self.note, f"✗ could not read the model list — {exc}", "err")
            return
        self.call_from_thread(self.refresh_status)       # 목록을 읽었으니 상태줄이 고르지 않은 칸의 이름(해석값)을 말할 수 있다
        self.call_from_thread(self._show_models if what == "model" else self._show_efforts, t, info, arg)

    def _pref(self, t: M.Target) -> dict[str, Any]:
        return dict(self.state.models.get(t.id) or {})

    def _show_models(self, t: M.Target, info: Optional[M.ModelInfo], arg: str) -> None:
        current = _submodel_of(M.reconcile_pick(info, t, self._pref(t))[0]) or ""    # 지금 실제로 싣는 서브모델
        subs = M.submodel_choices(info, t.engine_submodels)
        default = M.agent_submodel(info, t) or (info.running_default if info is not None else "")
        if info is None or not (current or any(s != default for s in subs)):
            self.note(f"{t.name} has no model list — it uses its own setting", "warn")
            return
        if arg:
            choices = [M.Choice(s, info.label(s), s) for s in subs]
            m = M.match_choice(arg, choices)
            if m.clear or m.hit is not None:
                self._picked_model(t, info, "" if m.clear else m.hit.key)
            else:
                self._no_match(f"{t.name} has no model '{arg}'", arg, m, choices)
            return
        r = M.resolved_default(info, t)
        runs = " · ".join(x for x in (info.label(r["submodel"]) if r["submodel"] else "", r["effort"]) if x)
        items = [PickItem("", row("", M.first_model_label(info, t), f"runs {runs}" if runs
                                  else "whatever the chat engine starts with"))]
        items += [PickItem(s, row("", info.label(s), "may bill usage credits" if s in info.billing
                                  else (s if info.label(s) != s else "")), f"{info.label(s)} {s}")
                  for s in subs]
        self.push_screen(Picker(f"Model · {t.name}", items, selected=current, hint="a new conversation starts with it"),
                         partial(self._picked_model, t, info))

    def _show_efforts(self, t: M.Target, info: Optional[M.ModelInfo], arg: str) -> None:
        stored = self._pref(t)
        pref = M.reconcile_pick(info, t, stored)[0]      # 지금 실제로 싣는 선택 — 기준과 목록은 이것으로 본다
        basis = M.effort_basis(info, _submodel_of(pref), engine_submodel=M.agent_submodel(info, t), harness_mode=t.harness_mode)
        levels = M.engine_efforts(info, basis)
        what = info.label(basis) if info is not None and basis else t.name
        if info is None or not levels:
            # 목록이 없어도 기억한 강도는 지운다 — 남겨 두면 기억에 남는다(정확히 맞는 이름이 있을 수 없으니 지우는 말이 이긴다)
            if stored.get("effort") and _clears(arg):
                self._picked_effort(t, info, "")
            else:
                self.note(f"{what} has no reasoning-effort levels" + _stale_tail(stored.get("effort")), "warn")
            return
        current = pref.get("effort") or ""
        if arg:
            self._typed_effort(arg, levels, info.aliases, partial(self._picked_effort, t, info))
            return
        unpicked = M.resolved_default(info, t, submodel=_submodel_of(pref))["effort"]
        items = [PickItem("", row("", M.own_effort_label(t, info, _submodel_of(pref)),
                                  f"sends {unpicked}" if unpicked else "sends no effort — the model decides"))]
        items += [PickItem(e, row("", e, _effort_note(e, info.aliases))) for e in M.visible_efforts(levels, info.aliases, current)]
        self.push_screen(Picker(f"Reasoning effort · {what}", items, selected=current, hint="a new conversation starts with it"),
                         partial(self._picked_effort, t, info))

    def _typed_effort(self, arg: str, levels: list[str], aliases: dict[str, str], apply: Any) -> None:
        m = M.match_effort(arg, levels, aliases)
        if m.clear or m.hit is not None:
            apply("" if m.clear else m.hit)
            return
        head = f"'{arg}' matches {', '.join(m.ambiguous)}" if m.ambiguous else f"no reasoning effort '{arg}'"
        self.note(f"{head} — levels: {', '.join(M.visible_efforts(levels, aliases))} · or default", "warn")

    def _no_match(self, missing: str, arg: str, m: M.Match, choices: list[M.Choice]) -> None:
        """친 이름이 하나로 안 맞았다 — 여럿이면 그것들을, 없으면 고를 수 있는 이름을 보인다."""
        if m.ambiguous:
            names = [c.label for c in m.ambiguous]
            self.note(f"'{arg}' matches {len(names)}: {', '.join(names[:8])}" + (" …" if len(names) > 8 else "")
                      + " — type more of the name", "warn")
            return
        names = [c.label for c in choices if not c.disabled]
        self.note(f"{missing} — choose: {', '.join(names[:12])}" + (" …" if len(names) > 12 else "") + " · or default",
                  "warn")

    def _set_roster_pref(self, t: M.Target, pref: dict[str, Any]) -> None:
        clean = {k: v for k, v in pref.items() if v}
        if clean:
            self.state.models[t.id] = clean
        else:
            self.state.models.pop(t.id, None)
        self._persist_state()
        self.refresh_status()

    def _picked_model(self, t: M.Target, info: Optional[M.ModelInfo], choice: Optional[str]) -> None:
        if choice is None:
            return
        # 사람이 고르면 지금 실제로 싣는 선택에서 시작한다(웹 rosterPickModel 과 같다) — 기억에 남은 낡은 것이 되살아나지 않게
        pref = M.reconcile_pick(info, t, self._pref(t))[0]
        pref["model"] = {"id": t.model_key, "submodel": choice} if choice else None
        # 새 모델이 모르는 강도는 버린다 — 엔진이 그 대화를 거절한다(400 `effort_not_allowed`)
        basis = M.effort_basis(info, choice or None, engine_submodel=M.agent_submodel(info, t), harness_mode=t.harness_mode)
        dropped = pref.get("effort") if pref.get("effort") and pref["effort"] not in M.engine_efforts(info, basis) else None
        if dropped:
            pref["effort"] = None
        self._set_roster_pref(t, pref)
        name = info.label(choice) if info is not None and choice else M.first_model_label(info, t).replace("Agent's", "agent's", 1)
        where = info.label(basis) if info is not None and basis else "this model"
        self.note(f"{t.name} · {name}" + (f" — effort {dropped} dropped: {where} has no {dropped}" if dropped else "") + self._for_next(t))

    def _picked_effort(self, t: M.Target, info: Optional[M.ModelInfo], choice: Optional[str]) -> None:
        if choice is None:
            return
        pref = M.reconcile_pick(info, t, self._pref(t))[0]      # 웹 rosterPickEffort 처럼 실제로 싣는 선택에서 시작한다
        pref["effort"] = choice or None
        self._set_roster_pref(t, pref)
        label = f"effort {choice}" if choice else M.own_effort_label(t, info, _submodel_of(pref)).replace("Agent's", "agent's", 1)
        self.note(f"{t.name} · {label}" + _alias_tail(choice, info.aliases if info else {}) + self._for_next(t))

    # ── 권한(/permission) ─────────────────────────────────────────────
    def cmd_permission(self, arg: str) -> None:
        t = self.target
        levels = M.permissions_within(t.ceiling if t is not None and t.kind == M.AGENT else None)
        if arg:
            word = arg.strip().lower()
            hits = [p for p in levels if p == word] or [p for p in levels if p.startswith(word)]
            if word in M.CLEAR_WORDS and word not in levels:
                self._picked_permission("")
            elif len(hits) == 1:
                self._picked_permission(hits[0])
            else:
                above = [p for p in M.PERMISSIONS if p.startswith(word) and p not in levels]
                why = f" — {t.name} may run with at most {t.ceiling}" if above and t is not None else ""
                self.note(f"no access level '{arg}'{why} — levels: {', '.join(levels)} · or default", "warn")
            return
        items = [PickItem("", row("", f"Default ({M.DEFAULT_PERMISSION})", M.PERMISSION_NOTES[M.DEFAULT_PERMISSION]))]
        items += [PickItem(p, row("", p, M.PERMISSION_NOTES[p])) for p in levels]
        self.push_screen(Picker("Access for a new conversation", items, selected=self.permission or "", filterable=False,
                                hint="what the agent may do without asking — a conversation keeps the access it started with"),
                         self._picked_permission)

    def _picked_permission(self, choice: Optional[str]) -> None:
        if choice is None:
            return
        self.permission = choice or None
        self.refresh_status()
        level = self.permission or M.DEFAULT_PERMISSION
        tail = " — for your next conversation (/new)" if self.thread_id else ""
        self.note(f"access · {level}" + ("" if self.permission else " (default)") + f" — {M.PERMISSION_NOTES[level]}{tail}")

    # ── 작업 폴더 ────────────────────────────────────────────────────
    def cmd_folder(self, arg: str) -> None:
        if arg:
            self._folder_worker(arg)
        else:
            self._folder_list_worker()

    @work(thread=True, group="list")
    def _folder_list_worker(self) -> None:
        choices = self.svc.folder_choices()
        self.call_from_thread(self._show_folders, choices)

    def _show_folders(self, choices: list[str]) -> None:
        items = [PickItem("__none__", row("", "No folder", "agents work in the chat engine's scratch folder"))]
        if self.folder:
            items.append(PickItem(self.folder, row("⌂", self.folder, "current")))
        items += [PickItem(p, row("⌂", p)) for p in choices if p != self.folder]
        self.push_screen(Picker("Working folder", items, hint="a git repo — or type /folder <path>",
                                selected=self.folder or "__none__"), self._picked_folder)

    def _picked_folder(self, choice: Optional[str]) -> None:
        if choice is None:
            return
        if choice == "__none__":
            self._set_folder(None)
            return
        self._folder_worker(choice)

    @work(thread=True, group="list")
    def _folder_worker(self, path: str) -> None:
        ok, real, why = self.svc.check_folder(path)
        if ok:
            self.call_from_thread(self._set_folder, real)
        else:
            self.call_from_thread(self.note, f"✗ {real}: {why}", "err")

    def _set_folder(self, path: Optional[str]) -> None:
        self.folder = path
        self._persist_state()
        self.refresh_status()
        tail = " — for your next conversation (this one keeps its folder)" if self.thread_id else ""
        self.note(Text.assemble(("folder  ", DIM), (path or "none — scratch", f"bold {TEXT}"), (tail, DIM)))

    # ── 대화 열기(/sessions) ──────────────────────────────────────────
    def cmd_sessions(self, arg: str) -> None:
        self._sessions_worker()

    @work(thread=True, exclusive=True, group="list")
    def _sessions_worker(self) -> None:
        error: Optional[Exception] = None
        try:
            threads = self.svc.threads()
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            threads, error = [], exc
        try:
            older = self.svc.old_chats()
        except (cli_api.ServerUnavailable, cli_api.ApiError):
            older = []
        self.call_from_thread(self._show_sessions, threads, older, error)

    def _show_sessions(self, threads: list[dict[str, Any]], older: list[dict[str, Any]], error: Optional[Exception]) -> None:
        if error is not None and not older:
            self.note(f"✗ {error}", "err")
            return
        if not threads and not older:
            self.note("no conversations yet")
            return
        items = []
        for r in threads[:200]:
            agent = M.thread_agent(r)
            who = next((t.name for t in self.agents if t.id == agent), None) or str((r.get("target") or {}).get("name") or agent or "")
            when = str(r.get("lastActivityAt") or r.get("createdAt") or "")[:16].replace("T", " ")
            engine = r.get("engine") if isinstance(r.get("engine"), dict) else {}
            state = " · waiting for you" if (engine.get("pendingRequestCount") or 0) > 0 else (" · running" if engine.get("activeRunId") else "")
            title = str(r.get("title") or "conversation")
            items.append(PickItem(f"thread:{r['threadId']}", row("∇", title[:48], "", f"{when}" + (f" · {who}" if who else "") + state),
                                  f"{title} {who} {when}"))
        if older:
            items.append(PickItem("", Text("older chats — read-only", style=DIM), "older chats", disabled=True))
            for r in older[:200]:
                who = r.get("agent") or (f"team {r['structure']}" if r.get("structure") else "")
                when = str(r.get("updated_at") or "")[:16].replace("T", " ")
                turns = r.get("turns")
                tail = f"{when}" + (f" · {turns} turns" if isinstance(turns, int) else "") + (f" · {who}" if who else "")
                title = str(r.get("title") or r["id"])
                items.append(PickItem(f"old:{r['id']}", row("◷", title[:48], "", tail), f"{title} {who} {when} older"))
        current = f"thread:{self.thread_id}" if self.thread_id else (f"old:{self.old_chat_id}" if self.old_chat_id else None)
        self.push_screen(Picker("Conversations", items, selected=current,
                                hint="your terminal conversations — the Chat tab shows them too · older chats open read-only"),
                         self._picked_session)

    def _picked_session(self, choice: Optional[str]) -> None:
        if not choice:
            return
        if self.busy:
            self.note("stop the running turn first (esc)", "warn")
            return
        kind, _, ident = choice.partition(":")
        self._open_ticket += 1
        if kind == "thread":
            self._open_thread_worker(ident, self._open_ticket)
        elif kind == "old":
            self._open_old_worker(ident, self._open_ticket)

    @work(thread=True, group="list")
    def _open_thread_worker(self, thread_id: str, ticket: int) -> None:
        """대화 하나를 처음부터 읽는다(쪽마다 `nextPosition` 으로 잇는다) — Del 의 대화면 기다리는 계획도 읽는다."""
        reader = M.ThreadReader()
        try:
            view = self.svc.read_thread(thread_id, -1)
            reader.apply(view.get("items"))
            pages = 1
            while view.get("hasMore") and isinstance(view.get("nextPosition"), int) and pages < HISTORY_PAGES:
                view = {**self.svc.read_thread(thread_id, int(view["nextPosition"])), "nabla": view.get("nabla")}
                reader.apply(view.get("items"))
                pages += 1
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self.note, f"✗ {exc}", "err")
            return
        agent = M.thread_agent(view.get("nabla"))
        plan = M.plan_row_for(self.svc.design_plans(), thread_id) if agent in M.PLATFORM_IDS else None
        if ticket != self._open_ticket:
            return                                     # 늦게 끝난 이 읽기가 나중에 고른 대화를 덮지 않게
        self.call_from_thread(self._restore_thread, thread_id, view, reader, plan, ticket)

    async def _restore_thread(self, thread_id: str, view: dict[str, Any], reader: M.ThreadReader, plan: Optional[dict[str, Any]],
                              ticket: int) -> None:
        if ticket != self._open_ticket:
            return
        if self.busy:
            self.note("a turn started while the conversation was opening — open it again", "warn")
            return
        row_ = view.get("nabla") if isinstance(view.get("nabla"), dict) else {}
        agent = M.thread_agent(row_)
        self.reset_conversation()
        t = self._find(M.AGENT, agent) if agent else None
        if t is None and agent:
            t = M.Target(M.AGENT, agent, str((row_.get("target") or {}).get("name") or agent), available=False,
                         reason="This agent is not in the chat engine's list now. Start a new conversation with another agent.")
        if t is not None:
            self.target = t
            self.state.remember(t)
        thread = view["thread"]
        self.thread_id, self.thread_agent = thread_id, agent
        self.thread_title = str(thread.get("title") or row_.get("title") or "")       # 대화 이름은 엔진이 쥔다 - Nabla 의 목록은 중립 이름이다
        self.thread_model = str(thread.get("model") or "")
        self.reader = reader
        workspace = row_.get("workspace") if isinstance(row_.get("workspace"), dict) else {}
        self.folder = workspace.get("path") if isinstance(workspace.get("path"), str) and workspace.get("path") else None
        self._persist_state()
        log = self.log_view
        await log.remove_children()
        name = t.name if t is not None else "Agent"
        shown = reader.messages()
        for item in shown:
            if item.get("type") == "user_message":
                await log.mount(UserMessage(str(item.get("text") or "")))
            else:
                bubble = AssistantMessage(name, self._open_model())
                await log.mount(bubble)
                await bubble.set_body(str(item.get("text") or ""))
                bubble.finish("", ok=True)
        self.has_content = bool(shown)
        if not shown:
            self.show_welcome(intro=False)
        log.scroll_end(animate=False)
        log.anchor()
        self.refresh_status()
        self.note(Text.assemble(("opened  ", DIM), (self.thread_title or thread_id[:8], f"bold {TEXT}"),
                                ("  — your next message continues it", MUTED)))
        if plan is not None:
            await self._show_plan(thread_id, plan)
        await self._sync_requests(thread_id, view, name)
        active = thread.get("activeRunId")
        if isinstance(active, str) and active and t is not None:
            # 그 대화의 차례가 아직 돈다(웹 Chat 에서 보냈거나 앞 창이 닫혔다) — 끝까지 이어 본다
            msg = AssistantMessage(t.name, self._open_model())
            self._begin("thinking", msg)
            await self.mount_log(msg)
            self._attach_worker(t, msg, thread_id, active)

    @work(thread=True, group="turn")
    def _attach_worker(self, t: M.Target, msg: AssistantMessage, thread_id: str, run_id: str) -> None:
        self._follow(t, msg, thread_id, run_id, time.monotonic())

    @work(thread=True, group="list")
    def _open_old_worker(self, sid: str, ticket: int) -> None:
        try:
            doc = self.svc.old_chat(sid)
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self.note, f"✗ {exc}", "err")
            return
        if ticket != self._open_ticket:
            return
        self.call_from_thread(self._restore_old, sid, doc, M.old_chat(doc), ticket)

    async def _restore_old(self, sid: str, doc: dict[str, Any], rows: list[dict[str, Any]], ticket: int) -> None:
        """옛 대화를 읽기만 하게 연다(설계 §8 결정 7 - 엔진으로 가져오지 않는다). 이어 쓰지 않는다 - /new 가 엔진의 새 대화를 연다."""
        if ticket != self._open_ticket:
            return
        if self.busy:
            self.note("a turn started while the chat was opening — open it again", "warn")
            return
        self.reset_conversation()
        self.old_chat_id = sid
        log = self.log_view
        await log.remove_children()
        for m in rows:
            if m["role"] == "user":
                await log.mount(UserMessage(m["text"], note=f"relayed from {m['relayed']}" if m.get("relayed") else ""))
            else:
                speaker = str(m.get("speaker") or "")
                bubble = AssistantMessage(M.speaker_name(speaker, self.agents), glyph="⧉" if speaker.startswith("team:") else "∇")
                await log.mount(bubble)
                await bubble.set_body(m["text"])
                bubble.finish(f"run {str(m.get('run_id'))[:8]}" if m.get("run_id") else "", ok=True)
                self.last_answer = m["text"]
        self.has_content = bool(rows)
        if not rows:
            self.show_welcome(intro=False)
        log.scroll_end(animate=False)
        log.anchor()
        self.refresh_status()
        title = str(doc.get("title") or sid) if isinstance(doc, dict) else sid
        self.note(Text.assemble(("older chat  ", DIM), (title, f"bold {TEXT}"), (f"  — {READ_ONLY}", MUTED)))

    # ── 기록(/runs) ───────────────────────────────────────────────────
    def cmd_runs(self, arg: str) -> None:
        self._runs_worker()

    @work(thread=True, exclusive=True, group="list")
    def _runs_worker(self) -> None:
        try:
            rows = self.svc.recent_runs(30)
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self.note, f"✗ {exc}", "err")
            return
        self.call_from_thread(self._show_runs, rows)

    def _show_runs(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            self.note("no runs yet")
            return
        items = []
        for r in rows:
            st = str(r.get("status") or "")
            when = str(r.get("timestamp") or "")[:16].replace("T", " ")
            secs = r.get("seconds")
            tail = f"{when} · {r.get('calls') or 0} calls" + (f" · {secs:.0f}s" if isinstance(secs, (int, float)) else "")
            items.append(PickItem(str(r["run_id"]),
                                  row("✓" if st == "completed" else "✗", str(r.get("structure_name") or r.get("structure_id") or "")[:34],
                                      str(r.get("query") or "")[:36], f"{st} · {tail}",
                                      tail_style=DIM, width=38),
                                  f"{r.get('structure_name')} {r.get('query')} {st}"))
        self.push_screen(Picker("Recent runs", items, hint="enter shows the summary"), self._picked_run)

    def _picked_run(self, run_id: Optional[str]) -> None:
        if run_id:
            self._run_detail_worker(run_id)

    @work(thread=True, group="list")
    def _run_detail_worker(self, run_id: str) -> None:
        try:
            run = self.svc.run(run_id)
        except (cli_api.ServerUnavailable, cli_api.ApiError) as exc:
            self.call_from_thread(self.note, f"✗ {exc}", "err")
            return
        self.call_from_thread(self._show_run, run)

    async def _show_run(self, run: dict[str, Any]) -> None:
        name = (run.get("structure") or {}).get("meta", {}).get("name") if isinstance(run.get("structure"), dict) else None
        team = M.Target(M.WORKFLOW, str(run.get("run_id") or ""), str(name or run.get("structure_id") or "run"),
                         detail=str(run.get("query") or "")[:60])
        card = RunCard(team)
        await self.mount_log(card)
        for ex in run.get("node_executions") or []:
            if isinstance(ex, dict):
                card.add_execution(ex)
        out = str(run.get("final_output") or "")
        await card.set_output(out[:6000] + ("\n\n…" if len(out) > 6000 else ""))
        card.finish(M.team_meta(run) + f" · {cli_api.web_url()}", ok=run.get("status") == "completed")

    # ── 키 ────────────────────────────────────────────────────────────
    def action_ctrl_c(self) -> None:
        if self.busy:
            self.cmd_stop("")
            return
        now = time.monotonic()
        if now - self._ctrl_c_at < 2.0:
            self.exit(0)
            return
        self._ctrl_c_at = now
        self.note("press ctrl+c again to quit")

    def action_escape(self) -> None:
        popup = self.query_one(CommandPopup)
        if popup.active:
            popup.hide()
        elif self.busy:
            self.cmd_stop("")

    def action_new(self) -> None:
        self.cmd_new("")

    def action_clear(self) -> None:
        self.cmd_clear("")

    def action_scroll(self, direction: int) -> None:
        log = self.log_view
        if direction < 0:
            log.scroll_page_up(animate=False)
        else:
            log.scroll_page_down(animate=False)


def _submodel_of(pref: dict[str, Any]) -> Optional[str]:
    model = pref.get("model")
    return model.get("submodel") if isinstance(model, dict) else None


def _clears(arg: str) -> bool:
    """친 인자가 고른 것을 지우는 말(`default`·`auto`·`own`)인가."""
    return (arg or "").strip().lower() in M.CLEAR_WORDS


def _stale_tail(effort: Optional[str]) -> str:
    """강도 목록을 못 보일 때 남아 있는 고른 강도를 말하는 꼬리 — 그것은 새 대화마다 실린다."""
    return f" · /effort default clears effort {effort}" if effort else ""


def _effort_note(effort: str, aliases: dict[str, str]) -> str:
    """강도 줄의 설명 — 별칭은 실제로 도는 값."""
    return f"runs as {aliases[effort]}" if effort in aliases else ""


def _alias_tail(effort: Optional[str], aliases: dict[str, str]) -> str:
    """별칭을 쳤을 때의 한 마디(`— medium runs as high`) — 받되 벤더가 다른 값으로 돈다는 것을 말한다."""
    return f" — {effort} runs as {aliases[effort]}" if effort and effort in aliases else ""


def interactive() -> bool:
    """홈을 띄울 수 있나 — 입출력이 둘 다 터미널이고 TERM 이 dumb 가 아니다."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    except (AttributeError, ValueError):
        return False


def motion_enabled(flag_off: bool = False) -> bool:
    return not flag_off and os.environ.get("NABLA_NO_MOTION", "").strip() not in ("1", "true", "yes")


def main(*, no_motion: bool = False) -> int:
    app = NablaChat(motion=motion_enabled(no_motion))
    code = app.run()
    return int(code or 0)

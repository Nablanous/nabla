"""인자 없는 `nabla` 의 채팅 TUI — Textual 을 머리 없이 띄워(`App.run_test` + Pilot) 가짜 HTTP 로 흐름 전체를 잰다.

에이전트 대화는 채팅 엔진 스레드다(D651 3단계): TUI 는 Nabla 의 주인 라우트(`/api/engine/threads*` · `/api/engine/targets`)를 부르고, Del 의 계획은
엔진의 계획 길(`/api/engine/design/plans*`)로 승인한다. 그래서 여기서 재는 것은 **어떤 요청을 어떤 모양으로 보내는가**와 그 답이 화면에 어떻게 서는가다 —
첫 화면과 엔진의 준비 안내, 상대 목록(엔진이 돌릴 수 있는 에이전트), 새 대화 · 다음 말 · 흘려 보이기, 사람을 기다리는 요청 카드, Del 의 계획 승인과 제작,
멈춤, 대화 목록 · 다시 열기 · 옛 대화(읽기만), 모델 · 강도 · 권한 · 폴더(새 대화에 실린다), 팀(`/workflows` - 엔진 없이)와 게이트, 서버가 없을 때.
대부분은 주인 라우트를 흉내 내는 메모리 가짜(`tests/_cli_fakes.FakeThreads`)로 재고, 끝의 몇은 진짜 앱 · 진짜 라우트 · 엔진 가짜(`tests/_engine_fake.py`)를 지나
끝에서 끝까지 잰다(TUI 의 차례는 사람의 차례다 - 설계 §8 결정 4). 언제 채팅이 뜨는가(터미널일 때만)는 맨 아래에서 잰다 — `nabla run … --json` 과 stderr
글리프의 계약은 test_cli_contract 가 따로 잰다.
"""
from __future__ import annotations

import io
import time
from typing import Any, Callable

import pytest
from rich.console import Console
from textual.widgets import Static
from textual.widgets._markdown import MarkdownBlock

from backend import brand, brand_motion, cli, cli_api
from backend.tui import app as tui_app
from backend.tui import model as M
from backend.tui import service as tui_service
from backend.tui.app import NablaChat
from backend.tui.screens import HelpScreen, Picker
from backend.tui.service import Service
from backend.tui.widgets import (AssistantMessage, CommandPopup, GateCard, LogoView, PlanCard, PromptInput, RequestCard, RunCard,
                                 StatusBar, UserMessage, Welcome)

from _cli_fakes import FakeClient, FakeThreads
from _optional import has, needs

TEAM = {"meta": {"id": "research", "name": "Research"}, "policy": {"workspace": "optional"},
         "graph": {"nodes": [{"id": "a"}, {"id": "b"}]}, "source": "user"}
# 카탈로그는 `GET /api/registry/models`(가용성·강도를 얹은 목록), 하네스 모드는 로스터 파생 칸 effective_harness_mode 다
MODELS = [
    {"id": "claude-code", "interface": "cli", "cli_model": "claude-fable-5-1",
     "submodels": ["claude-fable-5-1", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5"],
     "efforts": ["low", "medium", "high", "xhigh", "max", "ultracode"],
     "submodel_efforts": {"claude-haiku-4-5": ["low", "medium", "high", "max"]},
     "dynamic_workflow": {"effort": "ultracode", "requires_effort": "xhigh"},
     "default_submodel": "claude-sonnet-5-5", "default_effort": "medium"},
]
ROSTER = [{"id": "claude", "name": "Claude Code", "runtime": "cli", "engine": {"model_id": "claude-code"}, "effective_harness_mode": "inherit"},
          {"id": "reviewer", "name": "Reviewer", "runtime": "cli", "engine": {"model_id": "claude-code"}, "effective_harness_mode": "inherit"}]
PLAN = {"kind": "team", "title": "Review team", "goal": "Review pull requests", "steps": [{"id": "read", "purpose": "read the diff",
        "agent_id": "claude", "model_id": "claude-code"}], "budget": {"max_calls": 4, "max_parallel": 1}, "open_questions": [],
        "approval_question": "Build this team?"}


def routes(extra: dict[tuple[str, str], list[Any]] | None = None) -> dict[tuple[str, str], list[Any]]:
    base: dict[tuple[str, str], list[Any]] = {
        ("GET", "/api/settings"): [{"chat_defaults": {"agent": None}}],
        ("GET", "/api/registry/roster"): [ROSTER],
        ("GET", "/api/registry/models"): [MODELS],
        ("GET", "/api/structures"): [[TEAM]],
    }
    base.update(extra or {})
    return base


def world(extra: dict[tuple[str, str], list[Any]] | None = None, **kw: Any) -> tuple[FakeThreads, FakeClient]:
    """주인 라우트의 메모리 가짜와 그것을 처리기로 끼운 HTTP 가짜."""
    fake = FakeThreads(**kw)
    return fake, fake.client(routes(extra))


def chat(client: Any, **kw: Any) -> NablaChat:
    kw.setdefault("state", M.CliState())
    return NablaChat(Service(client), motion=kw.pop("motion", False), version="9.9.9", save_state=False, poll=0.01, **kw)


async def until(pilot: Any, cond: Callable[[], Any], timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            # 조건이 참이 된 바로 그 순간에는 방금 띄운 화면의 자식 위젯이 아직 붙기 전일 수 있다 - 골라 보기 창(`Picker`)은 줄이 목록에 붙기 *전에* 먼저 뜬다. 대기 중인 메시지를 비워
            # 다음 줄이 읽는 화면이 다 그려진 뒤의 것이 되게 한다. CPU 가 포화되면(xdist 워커를 코어 수보다 많이 띄운 실행) 이 틈이 보인다.
            await pilot.pause()
            return
        await pilot.pause(0.05)
    raise AssertionError("condition not met in time")


async def submit(pilot: Any, text: str) -> None:
    """입력칸에 글을 넣고 Enter — 사람이 치는 것과 같은 길(명령 창·Enter 처리)을 지난다."""
    prompt = pilot.app.query_one(PromptInput)
    prompt.load_text(text)
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


def _plain(obj: Any) -> str:
    if obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    plain = getattr(obj, "plain", None)
    if isinstance(plain, str):
        return plain
    con = Console(width=240, record=True, file=io.StringIO(), color_system=None, force_terminal=False)
    con.print(obj)
    return con.export_text()


def screen_text(app: NablaChat) -> str:
    """지금 화면(맨 위 스크린)의 글 — Static 의 내용과 마크다운 블록의 글을 모은다."""
    parts = []
    for w in app.screen.query("*"):
        if isinstance(w, MarkdownBlock):
            parts.append(_plain(getattr(w, "_content", None)))
        elif isinstance(w, Static):
            parts.append(_plain(w.content))
    return "\n".join(parts)


def status_text(app: NablaChat) -> str:
    return _plain(app.query_one(StatusBar).content)


def picker_rows(app: NablaChat) -> list[tuple[str, str]]:
    """열린 골라 보기 창의 (id, 줄 글) — 거르지 않은 지금 보이는 줄."""
    labels = app.screen.query_one("#p-list").labels
    return [(it.id, _plain(label)) for it, label in zip(app.screen.shown, labels)]


async def choose(pilot: Any, key: str) -> None:
    """골라 보기 창에서 id 가 key 인 줄로 옮겨 Enter — ↑↓ 로 옮겨 고르는 것과 같은 길(창의 Enter 처리)을 지난다."""
    picker = pilot.app.screen
    picker.query_one("#p-list").highlighted = next(i for i, it in enumerate(picker.shown) if it.id == key)
    await pilot.pause()
    await pilot.press("enter")
    await until(pilot, lambda: pilot.app.screen is not picker)


def act_line(msg: AssistantMessage) -> str:
    return _plain(msg.query_one(".a-act", Static).content)


def foot_line(msg: AssistantMessage) -> str:
    return _plain(msg.query_one(".a-foot", Static).content)


async def started(pilot: Any, fake: FakeThreads, count: int = 1) -> str:
    """새 대화가 엔진에 섰다(그 대화의 id)."""
    await until(pilot, lambda: len(fake.order) >= count)
    return fake.order[count - 1]


async def ready(pilot: Any, app: NablaChat, agent: str = "del") -> None:
    await until(pilot, lambda: app.target is not None and app.target.id == agent and app.engine is True)


# ── 첫 화면 ───────────────────────────────────────────────────────────
async def test_welcome_shows_the_logo_title_tips_and_del_from_the_chat_engine():
    _, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        assert app.query(Welcome) and app.query(LogoView)            # 넓으면 로고가 왼쪽
        text = screen_text(app)
        for s in ("N A B L A", brand.TAGLINE, "/workflows", "/agents", "/sessions", "/help", "v9.9.9", brand.MOTTO):
            assert s in text
        assert app.target.platform and app.target.role == M.ASSISTANT    # 기본은 설계 어시스턴트 Del(엔진의 nabla-del)
        assert "talking to  ∇ Del  claude-sonnet-5-5" in text            # 엔진이 Del 에 묶은 모델
        assert "∇ Del" in status_text(app) and "● server" in status_text(app) and "chat engine off" not in status_text(app)
        assert app.query_one("#composer").border_title == "∇ Del"
        # 상대 목록은 엔진에 물어 왔다 - 옛 Nabla 채팅의 목록(`/api/platform-agents`)은 읽지 않는다
        assert client.paths("GET", "/api/engine/targets") and not client.paths("GET", "/api/platform-agents")


async def test_motion_plays_the_intro_until_a_key_and_still_mode_draws_one_frame(monkeypatch):
    # 느린 CI 에서도 키를 누르기 전에 소개가 자연 종료되지 않게 한다.
    monkeypatch.setattr(brand_motion, "INTRO_SECONDS", float("inf"))
    _, client = world()
    app = chat(client, motion=True)
    async with app.run_test(size=(120, 40)) as pilot:
        logo = app.query_one(LogoView)
        assert logo.motion and not logo.intro_done
        await pilot.press("x")                                         # 아무 키나 소개를 건너뛴다
        assert logo.intro_done
    _, client = world()
    still = chat(client)
    async with still.run_test(size=(120, 40)):
        logo = still.query_one(LogoView)
        assert not logo.motion and logo.frame_lines() == logo.scene.frame(brand_motion.STILL_T)
    monkeypatch.setenv("NABLA_NO_MOTION", "1")
    assert tui_app.motion_enabled() is False
    monkeypatch.delenv("NABLA_NO_MOTION")
    assert tui_app.motion_enabled() is True and tui_app.motion_enabled(True) is False


async def test_slash_opens_the_command_popup_and_tab_completes():
    _, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("/")
        popup = app.query_one(CommandPopup)
        assert popup.active and popup.names == [c.name for c in M.COMMANDS]
        await pilot.press("w")
        assert popup.names == ["workflows", "web"] and popup.current() == "workflows"
        await pilot.press("down")
        assert popup.current() == "web"
        await pilot.press("tab")
        assert app.query_one(PromptInput).text == "/web " and not popup.active
        app.query_one(PromptInput).load_text("/he")
        await pilot.pause()
        await pilot.press("enter")                                     # 덜 친 이름은 채우기만 한다
        assert app.query_one(PromptInput).text == "/help "
        await pilot.press("enter")
        await until(pilot, lambda: isinstance(app.screen, HelpScreen))
        await pilot.press("escape")
        await until(pilot, lambda: not isinstance(app.screen, HelpScreen))


# ── 채팅 엔진의 준비(설계 §5.9) ───────────────────────────────────────
@pytest.mark.parametrize("status,said,hint", [
    ({"configured": False, "reachable": False, "problems": ["The embed secret file is missing"]},
     "The chat engine isn't set up on this computer (The embed secret file is missing)", "nabla engine setup"),
    ({"configured": True, "reachable": False, "problems": []}, "The chat engine isn't running", "serve-engine.ps1"),
])
async def test_without_the_engine_the_first_screen_says_how_to_set_it_up_and_teams_still_run(status, said, hint):
    fake, client = world({("POST", "/api/runs"): [{"run_id": "r1"}],
                          ("GET", "/api/runs/r1?since=0"): [{"run_id": "r1", "status": "completed", "final_output": "team answer"}]},
                         status=status)
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: app.engine is False)
        await until(pilot, lambda: said in screen_text(app))
        text = screen_text(app)
        assert hint in text and "/workflows runs teams without it" in text and "serve-engine.ps1" in text
        assert "chat engine off" in status_text(app) and app.target is None and not app.agents
        assert not client.paths("GET", "/api/engine/targets")                         # 엔진이 없으면 상대 목록을 묻지 않는다
        await submit(pilot, "hello")                                                     # 에이전트가 없으니 보내지 않고 안내를 다시 보인다
        await until(pilot, lambda: screen_text(app).count(hint) >= 2)
        assert not fake.created
        await submit(pilot, "/workflows")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await pilot.press("enter")
        await until(pilot, lambda: app.target is not None and app.target.kind == M.WORKFLOW)
        await submit(pilot, "summarize")
        await until(pilot, lambda: app.query(RunCard) and app.query_one(RunCard).done and not app.busy)
        assert "team answer" in screen_text(app)


async def test_an_engine_that_cannot_list_agents_is_reported_and_agents_tries_again():
    fake, client = world()
    fake.targets_error = cli_api.ApiError(503, "The chat engine isn't running, so Nabla could not reach it.")
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: app.engine is False)
        await until(pilot, lambda: "could not list agents: The chat engine isn't running" in screen_text(app))
        fake.targets_error = None
        await submit(pilot, "/agents")                                                  # 목록이 없으면 다시 읽는다
        await until(pilot, lambda: app.engine is True and app.agents)
        assert app.target is not None and app.target.id == "del"


# ── 상대 목록 ─────────────────────────────────────────────────────────
async def test_agents_lists_what_the_engine_can_run_and_explains_what_it_cannot():
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "/agents")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        rows = dict(picker_rows(app))
        assert list(rows) == ["agent:del", "agent:reviewer", "agent:claude", "agent:kimi"]
        assert "design assistant" in rows["agent:del"]
        assert "Claude Code · claude-opus-5-5" in rows["agent:reviewer"] and "ready" in rows["agent:reviewer"]
        assert "The chat engine runs Claude Code and Codex" in rows["agent:kimi"]
        assert [it.disabled for it in app.screen.shown] == [False, False, False, True]   # 엔진에서 돌 수 없는 줄은 고를 수 없다
        await choose(pilot, "agent:claude")
        assert app.target.id == "claude" and app.state.target == {"kind": "agent", "id": "claude"}
        assert "now talking to  ∇ Claude Code" in screen_text(app)
        # /agents 는 엔진에 다시 묻는다 - 그사이 엔진에서 돌 수 있게 된 에이전트가 고를 수 있는 줄이 된다
        with fake._lock:
            kimi = next(t for t in fake.targets if t["id"] == "kimi")
            kimi.update(refusal=None, available=True, driver="codex", model="gpt-5.5-codex")
        await submit(pilot, "/agents")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        assert [it.disabled for it in app.screen.shown] == [False, False, False, False]
        assert len(client.paths("GET", "/api/engine/targets")) == 3                    # 처음 · /agents 마다


# ── 엔진 대화 ─────────────────────────────────────────────────────────
async def test_a_message_starts_an_engine_conversation_and_streams_the_answer():
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "design a review team")
        tid = await started(pilot, fake)
        # Del 은 엔진이 모델 · 강도를 묶는다 - 본문에 싣지 않는다. 권한을 고르지 않았으면 싣지 않는다(서버의 기본이 가장 좁은 모드다)
        assert fake.created == [{"agent": "del", "workspace": {"scratch": True}, "text": "design a review team"}]
        await until(pilot, lambda: app.thread_id == tid)
        assert app.busy and "◷ " + tid[:13] in status_text(app)
        fake.stream(tid, "Here is a first")
        await until(pilot, lambda: "Here is a first" in screen_text(app))
        fake.stream(tid, "thinking about teams", kind="reasoning")
        msg = app.query(AssistantMessage).last()
        await until(pilot, lambda: "thinking  thinking about teams" in act_line(msg))
        fake.finish(tid, "Here is a first draft of the team.")
        await until(pilot, lambda: not app.busy)
        text = screen_text(app)
        assert "Here is a first draft of the team." in text
        assert msg.done and foot_line(msg).startswith("completed · ") and foot_line(msg).endswith("claude-sonnet-5-5 · turn 1")
        assert app.last_answer == "Here is a first draft of the team."
        # 다음 말은 같은 대화다 - 새 대화를 열지 않는다
        await submit(pilot, "make it smaller")
        await until(pilot, lambda: fake.sent)
        assert fake.sent == [(tid, {"text": "make it smaller"})] and len(fake.order) == 1
        fake.finish(tid, "Smaller now.")
        await until(pilot, lambda: not app.busy)
        assert "Smaller now." in screen_text(app) and foot_line(app.query(AssistantMessage).last()).endswith("turn 2")
        # 읽기는 끝난 항목 뒤부터다 - 흘러 들어오던 항목만 다시 읽었다
        reads = client.paths("GET", f"/api/engine/threads/{tid}?")
        assert reads[0] == f"/api/engine/threads/{tid}?afterPosition=-1&limit=100&maxCharsPerItem=20000"
        assert reads[-1] != reads[0]


async def test_another_agent_starts_a_new_conversation_and_coming_back_keeps_the_first():
    fake, client = world()
    fake.reply = lambda text: f"answer to {text}"
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "first")
        first = await started(pilot, fake)
        await until(pilot, lambda: not app.busy and "answer to first" in screen_text(app))
        await submit(pilot, "/agents")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await choose(pilot, "agent:reviewer")
        assert "your next message starts a new conversation" in screen_text(app)
        assert app.thread_id == first                                                 # 고르기만으로는 아무 일도 없다
        await submit(pilot, "/agents")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await choose(pilot, "agent:del")                                                # 돌아오면 그 대화가 그대로다
        await submit(pilot, "again")
        await until(pilot, lambda: fake.sent and not app.busy)
        assert fake.sent == [(first, {"text": "again"})] and len(fake.order) == 1
        await submit(pilot, "/agents")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await choose(pilot, "agent:reviewer")
        await submit(pilot, "second")
        second = await started(pilot, fake, 2)
        await until(pilot, lambda: not app.busy and app.thread_id == second)
        assert fake.created[1]["agent"] == "reviewer" and "model" not in fake.created[1]   # 특화 에이전트도 엔진이 모델을 묶는다
        assert [c["agent"] for c in fake.created] == ["del", "reviewer"]


async def test_an_agent_the_engine_cannot_run_keeps_the_message_and_says_why():
    fake, client = world()
    app = chat(client, state=M.CliState(target={"kind": "agent", "id": "kimi"}))
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)                                                        # 돌 수 없는 마지막 상대는 건너뛰고 Del 로 연다
        app.target = app._find(M.AGENT, "kimi")
        app.refresh_status()
        await submit(pilot, "hello kimi")
        await until(pilot, lambda: "Kimi can't chat right now — The chat engine runs Claude Code and Codex" in screen_text(app))
        assert not fake.created and app.query_one(PromptInput).text == "hello kimi"   # 보낸 글이 돌아온다


async def test_a_conversation_the_server_refuses_shows_the_reason_and_starts_nothing():
    fake, client = world()
    fake.refuse["create"] = cli_api.ApiError(400, "Del may run with at most approval-required access.")
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "hello")
        await until(pilot, lambda: not app.busy and app.query(AssistantMessage))
        msg = app.query(AssistantMessage).last()
        assert msg.done and "400: Del may run with at most approval-required access." in act_line(msg)
        assert app.thread_id is None and not fake.order


@pytest.mark.parametrize("status,shown", [("failed", "failed — open the conversation in the Chat tab to see why"),
                                          ("interrupted", "stopped")])
async def test_a_turn_that_does_not_complete_says_so(status, shown):
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "hello")
        tid = await started(pilot, fake)
        fake.finish(tid, "", status=status)
        await until(pilot, lambda: not app.busy)
        msg = app.query(AssistantMessage).last()
        assert shown in act_line(msg) and foot_line(msg).startswith(status)


# ── 멈춤 ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("how", ["/stop", "escape", "ctrl+c"])
async def test_stop_interrupts_the_running_turn_and_ends_it(how):
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "a long task")
        tid = await started(pilot, fake)
        await until(pilot, lambda: app.busy and app.run_id)
        if how.startswith("/"):
            await submit(pilot, how)
        else:
            await pilot.press(how)
        await until(pilot, lambda: not app.busy)
        # 그 차례만 멈춘다(Esc - 설계 §4.9). 대화의 대기열 · 위임한 일까지 멈추는 Stop 이 아니다
        assert fake.stops == [(tid, {"runId": f"run:thread:{tid}:ordinal:1"})]
        msg = app.query_one(AssistantMessage)
        assert msg.done and "stopped" in act_line(msg)
        assert app.is_running                                          # 도는 턴이 있을 때 ctrl+c 는 멈춤이지 종료가 아니다


# ── 사람을 기다리는 엔진 요청(설계 §4.8) ──────────────────────────────
@pytest.mark.parametrize("said,decision,note", [
    ("y", "accept", None),
    ("/approve", "accept", None),
    ("n", "decline", None),
    ("/reject not on main", "decline", "not on main"),
])
async def test_an_engine_request_is_answered_from_the_terminal(said, decision, note):
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "run the tests")
        tid = await started(pilot, fake)
        rid = fake.ask(tid, title="Run a command", detail="npm test --watch=false")
        await until(pilot, lambda: app.pending_requests)
        text = screen_text(app)
        assert "Run a command" in text and "npm test --watch=false" in text and "Del is waiting for you" in text
        await until(pilot, lambda: "waiting for you" in status_text(app))
        await submit(pilot, said)
        await until(pilot, lambda: fake.answers)
        assert fake.answers == [(tid, rid, {"decision": decision, **({"feedback": note} if note else {})})]
        card = app.query_one(RequestCard)
        word = "approved" if decision == "accept" else "declined"
        await until(pilot, lambda: word in _plain(card.content))
        assert not app.pending_requests and "settled" in card.classes
        fake.finish(tid, "Tests pass.")
        await until(pilot, lambda: not app.busy)
        assert "Tests pass." in screen_text(app)


async def test_a_request_answered_in_the_chat_tab_closes_here_and_a_late_answer_is_harmless():
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "go")
        tid = await started(pilot, fake)
        first = fake.ask(tid)
        await until(pilot, lambda: app.pending_requests)
        fake.resolve(tid, first)                                                       # 엔진 화면에서 먼저 답했다
        await until(pilot, lambda: not app.pending_requests)
        assert "answered elsewhere" in _plain(app.query_one(RequestCard).content)
        fake.ask(tid, title="Edit a file", detail="src/app.py", kind="file-change")
        await until(pilot, lambda: len(app.pending_requests) == 1)
        fake.refuse["answer"] = cli_api.ApiError(409, "This request is no longer waiting.")   # 그새 엔진 화면에서 답했다(아직 읽지 않았다)
        await submit(pilot, "y")
        await until(pilot, lambda: len(fake.answers) == 1)
        card = app.query(RequestCard).last()
        await until(pilot, lambda: "answered elsewhere" in _plain(card.content))    # 늦은 답은 409 - 카드를 걷는다
        assert not app.pending_requests
        del fake.refuse["answer"]
        fake.finish(tid)
        await until(pilot, lambda: not app.busy)


async def test_an_approval_the_policy_keeps_for_the_web_points_there_and_can_be_answered_again(monkeypatch):
    monkeypatch.setenv("NABLA_WEB_URL", "http://localhost:5194")
    fake, client = world()
    fake.refuse["answer"] = cli_api.ApiError(403, "This needs a browser session")
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "go")
        tid = await started(pilot, fake)
        rid = fake.ask(tid)
        await until(pilot, lambda: app.pending_requests)
        await submit(pilot, "y")
        await until(pilot, lambda: "Approve this in the web app: http://localhost:5194 (Inbox › Agents waiting for you)" in screen_text(app))
        card = app.query_one(RequestCard)
        assert app.pending_requests == [card] and "settled" not in card.classes   # 다시 열렸다 - 거절(n)은 토큰으로도 된다
        del fake.refuse["answer"]
        await submit(pilot, "n")
        await until(pilot, lambda: len(fake.answers) == 2)
        assert fake.answers[-1] == (tid, rid, {"decision": "decline"})
        fake.finish(tid)
        await until(pilot, lambda: not app.busy)


async def test_a_question_the_terminal_cannot_answer_points_to_the_chat_tab():
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "go")
        tid = await started(pilot, fake)
        fake.ask(tid, title="Which branch?", detail="Which branch should I use?", kind="user_input", answer="questions")
        await until(pilot, lambda: app.pending_requests)
        assert "Answer it in the Chat tab of the web app (/web)." in screen_text(app)
        await submit(pilot, "y")                                                         # 승인으로 답할 수 없다 - 도는 차례라 보내지도 않는다
        await until(pilot, lambda: "a turn is still running" in screen_text(app))
        assert not fake.answers and not fake.sent
        fake.finish(tid)
        await until(pilot, lambda: not app.busy)
        assert "not answered — the turn ended" in _plain(app.query_one(RequestCard).content)


async def test_a_note_the_request_does_not_take_is_dropped_and_said():
    fake, client = world()
    calls: list[Any] = []

    def picky(body: Any) -> Any:
        calls.append(body)
        if "feedback" in body:
            raise cli_api.ApiError(400, "Feedback goes only with a decline, on an approval that takes it.")
        return {"requestId": "req-1", "status": "resolved"}

    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "go")
        tid = await started(pilot, fake)
        fake.ask(tid)
        client.routes[("POST", f"/api/engine/threads/{tid}/requests/req-1")] = [picky]
        await until(pilot, lambda: app.pending_requests)
        await submit(pilot, "/reject use yarn")
        await until(pilot, lambda: len(calls) == 2)
        assert calls == [{"decision": "decline", "feedback": "use yarn"}, {"decision": "decline"}]
        await until(pilot, lambda: "this request takes no note; tell the agent in your next message" in _plain(app.query_one(RequestCard).content))
        fake.finish(tid)
        await until(pilot, lambda: not app.busy)


# ── Del 의 계획 승인(D652 - 엔진의 계획 길) ─────────────────────────────
async def test_del_s_plan_is_approved_through_the_engine_plan_route_and_del_is_told_to_build():
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "design a review team")
        tid = await started(pilot, fake)
        fake.plan(tid, PLAN, revision=3, plan_hash="a" * 64)                           # Del 이 request_plan_approval 로 올렸다
        fake.finish(tid, "Here is the plan. Approve it in Nabla.")
        await until(pilot, lambda: app.pending_plan is not None)
        text = screen_text(app)
        assert "∇ plan  Review team" in text and "Build this team?" in text and "/approve builds it" in text and "/reject sends it back" in text
        await submit(pilot, "y")
        await until(pilot, lambda: fake.sent)
        assert fake.decisions == [(tid, "approve", {"revision": 3, "planHash": "a" * 64})]
        # 승인이 선 뒤 같은 대화로 지으라고 보낸다 - Del 은 도구로 승인을 다시 확인하고 짓는다
        assert fake.sent == [(tid, {"text": M.BUILD_REQUEST})]
        user = app.query(UserMessage).last()
        assert _plain(user.content).startswith("y") and "approved the plan above — building it now" in _plain(user.content)
        assert "approved — building it now" in _plain(app.query_one(PlanCard).content)
        fake.finish(tid, "Saved the team review-team.")
        await until(pilot, lambda: not app.busy)
        assert "Saved the team review-team." in screen_text(app) and app.pending_plan is None


async def test_a_plan_the_policy_keeps_for_the_inbox_points_there_and_reject_sends_it_back(monkeypatch):
    monkeypatch.setenv("NABLA_WEB_URL", "http://localhost:5194")
    fake, client = world()
    fake.refuse["approve"] = cli_api.ApiError(403, "This needs a browser session")
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "design something")
        tid = await started(pilot, fake)
        fake.plan(tid, PLAN)
        fake.finish(tid, "Plan above.")
        await until(pilot, lambda: app.pending_plan is not None)
        await submit(pilot, "/approve")
        await until(pilot, lambda: "Approve this in the web app: http://localhost:5194 (Inbox › Design plans)" in screen_text(app))
        assert app.pending_plan is not None and not fake.sent                         # 승인이 서지 않았으니 지으라고 보내지 않는다
        await submit(pilot, "/reject")
        await until(pilot, lambda: len(fake.decisions) == 2)
        assert [d[1] for d in fake.decisions] == ["approve", "reject"]
        await until(pilot, lambda: "not built — reply to change the plan" in _plain(app.query_one(PlanCard).content))
        assert app.pending_plan is None and not fake.sent


async def test_a_reply_instead_of_an_approval_leaves_the_plan_and_goes_to_del():
    fake, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "design")
        tid = await started(pilot, fake)
        fake.plan(tid, {**PLAN, "target": {"mode": "update", "id": "review-team"}})
        fake.finish(tid, "Plan.")
        await until(pilot, lambda: app.pending_plan is not None)
        assert "updates review-team — approving overwrites it; a copy is kept" in screen_text(app)
        assert "overwrites the saved one" in screen_text(app)
        await submit(pilot, "use two reviewers instead")
        await until(pilot, lambda: fake.sent)
        assert fake.sent == [(tid, {"text": "use two reviewers instead"})] and not fake.decisions
        assert "the conversation moved on" in _plain(app.query_one(PlanCard).content) and app.pending_plan is None
        fake.finish(tid)
        await until(pilot, lambda: not app.busy)


# ── 새 대화의 모델 · 강도 · 권한 · 폴더 ─────────────────────────────────
async def test_a_basic_agent_starts_on_its_default_and_a_pick_goes_with_the_next_new_conversation():
    fake, client = world()
    app = chat(client, state=M.CliState(target={"kind": "agent", "id": "claude"}))
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app, "claude")
        await submit(pilot, "hi")
        await started(pilot, fake)
        # 고르지 않은 칸은 그 에이전트의 기본이다 - 상속 에이전트는 카탈로그 기본 짝(Nabla 의 다른 화면이 말하는 이름)
        assert fake.created[0] == {"agent": "claude", "workspace": {"scratch": True}, "text": "hi", "model": "claude-sonnet-5-5", "effort": "medium"}
        fake.finish(fake.last_id())
        await until(pilot, lambda: not app.busy)
        await submit(pilot, "/model")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        rows = picker_rows(app)
        assert rows[0][0] == "" and "Agent's setting (claude-sonnet-5-5)" in rows[0][1] and "runs claude-sonnet-5-5 · medium" in rows[0][1]
        assert [k for k, _ in rows[1:]] == ["claude-fable-5-1", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5"]
        await choose(pilot, "claude-opus-5-5")
        assert app.state.models["claude"] == {"model": {"id": "claude-code", "submodel": "claude-opus-5-5"}}
        assert "Claude Code · claude-opus-5-5 — for your next conversation (/new)" in screen_text(app)   # 열린 대화는 그 모델로 이어 간다
        await submit(pilot, "/effort")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        # 동적 워크플로 이름(ultracode)은 Nabla 실행기의 실행 방식이라 엔진 대화에는 없다
        assert [k for k, _ in picker_rows(app)] == ["", "low", "medium", "high", "xhigh", "max"]
        await choose(pilot, "max")
        await submit(pilot, "/effort ultracode")
        await until(pilot, lambda: "no reasoning effort 'ultracode' — levels: low, medium, high, xhigh, max" in screen_text(app))
        await submit(pilot, "more")                                                      # 열린 대화의 다음 말 - 모델을 바꾸지 않는다
        await until(pilot, lambda: fake.sent)
        fake.finish(fake.last_id())
        await until(pilot, lambda: not app.busy)
        await submit(pilot, "/new")
        await submit(pilot, "fresh start")
        await started(pilot, fake, 2)
        assert fake.created[1] == {"agent": "claude", "workspace": {"scratch": True}, "text": "fresh start", "model": "claude-opus-5-5", "effort": "max"}
        fake.finish(fake.last_id())
        await until(pilot, lambda: not app.busy)
        # 모델을 바꾸면 그 모델이 받지 않는 강도는 버린다
        await submit(pilot, "/model haiku")
        await until(pilot, lambda: (app.state.models.get("claude") or {}).get("model", {}).get("submodel") == "claude-haiku-4-5")
        assert app.state.models["claude"].get("effort") == "max"                          # haiku 도 max 를 받는다
        await submit(pilot, "/effort xhigh")
        await until(pilot, lambda: "no reasoning effort 'xhigh' — levels: low, medium, high, max" in screen_text(app))


async def test_agents_with_an_engine_bound_model_explain_it():
    _, client = world()
    app = chat(client)
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "/model")
        await until(pilot, lambda: "Del runs on claude-sonnet-5-5 in chat" in screen_text(app))
        await submit(pilot, "/agents")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await choose(pilot, "agent:reviewer")
        await submit(pilot, "/effort")
        await until(pilot, lambda: "Reviewer runs on claude-opus-5-5 · high in chat — change it in Agent Hub" in screen_text(app))
        assert not isinstance(app.screen, Picker) and not client.paths("GET", "/api/registry/models")


async def test_an_agent_on_a_local_model_is_shown_by_the_models_name():
    """상태줄 · /model · 답의 꼬리 · 다시 연 대화가 모두 모델의 이름을 쓴다 - Nabla Labs 의 id 는 어디에도 서지 않는다."""
    fake, client = world({("GET", "/api/chat/sessions"): [{"sessions": []}]})
    fake.reply = lambda text: f"answer to {text}"
    fake.targets.append({"id": "sorter", "kind": "specialized", "name": "Ticket helper", "agentId": "sorter", "rosterAgent": "sorter", "driver": "localModel",
                         "model": "ep_0123456789abcdef", "modelLabel": "Ticket sorter", "effort": None, "runtimeModeCeiling": None, "refusal": None,
                         "instanceId": "nabla-sorter", "available": True})
    app = chat(client)
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "/agents")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        assert "Local model · Ticket sorter" in dict(picker_rows(app))["agent:sorter"]
        await choose(pilot, "agent:sorter")
        assert "Ticket sorter" in status_text(app)
        await submit(pilot, "/model")
        await until(pilot, lambda: "Ticket helper runs on Ticket sorter in chat — change it in Agent Hub" in screen_text(app))
        await submit(pilot, "sort this")
        tid = await started(pilot, fake)
        await until(pilot, lambda: not app.busy and "answer to sort this" in screen_text(app))
        assert fake.created == [{"agent": "sorter", "workspace": {"scratch": True}, "text": "sort this"}]      # 묶인 모델은 싣지 않는다
        assert foot_line(app.query(AssistantMessage).last()).endswith("Ticket sorter · turn 1") and "Ticket sorter" in status_text(app)
        await submit(pilot, "/new")
        await submit(pilot, "/sessions")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await choose(pilot, f"thread:{tid}")
        await until(pilot, lambda: app.thread_id == tid and app.query(AssistantMessage))
        assert "Ticket sorter" in status_text(app) and "ep_0123" not in screen_text(app) + status_text(app)


async def test_permission_and_folder_go_with_a_new_conversation_within_the_agents_ceiling():
    fake, client = world({("GET", "/api/folders?path=C%3A%2Frepo"): [{"path": "C:\\repo", "is_git": True, "selectable": True}],
                          ("GET", "/api/folders/recent"): [{"recent": []}], ("GET", "/api/folders/projects"): [{"projects": []}]})
    app = chat(client)
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "/permission")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        assert [k for k, _ in picker_rows(app)] == ["", "plan", "research"]               # Del 의 상한(approval-required) 위는 없다
        await pilot.press("escape")
        await until(pilot, lambda: not isinstance(app.screen, Picker))
        await submit(pilot, "/permission edits")
        await until(pilot, lambda: "no access level 'edits' — Del may run with at most approval-required" in screen_text(app))
        await submit(pilot, "/permission plan")
        assert app.permission == "plan"
        await submit(pilot, "/folder C:/repo")
        await until(pilot, lambda: app.folder == "C:\\repo")
        await submit(pilot, "plan the refactor")
        await started(pilot, fake)
        assert fake.created[0] == {"agent": "del", "workspace": {"path": "C:\\repo"}, "text": "plan the refactor", "permission": "plan"}
        assert fake.thread()["interactionMode"] == "plan"
        fake.finish(fake.last_id())
        await until(pilot, lambda: not app.busy)
        await submit(pilot, "/agents")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await choose(pilot, "agent:claude")
        await submit(pilot, "/permission")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        assert [k for k, _ in picker_rows(app)] == ["", "plan", "research", "edits", "full"]   # 기본 에이전트는 상한이 없다
        await choose(pilot, "edits")
        await submit(pilot, "/folder")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await choose(pilot, "__none__")
        await submit(pilot, "fix it")
        await started(pilot, fake, 2)
        assert fake.created[1]["permission"] == "edits" and fake.created[1]["workspace"] == {"scratch": True}
        fake.finish(fake.last_id())
        await until(pilot, lambda: not app.busy)
        await submit(pilot, "/status")
        await until(pilot, lambda: "access   edits — edits files on its own and asks before commands" in screen_text(app))
        text = screen_text(app)
        assert "engine   ready" in text and "folder   none — agents work in the chat engine's scratch folder" in text
        assert f"{fake.last_id()[:8]} (in the Chat tab too)" in text


async def test_attach_points_to_the_chat_tab_for_now():
    _, client = world()
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "/attach C:/notes.txt")
        await until(pilot, lambda: "Attach files in the Chat tab of the web app (/web)." in screen_text(app))


# ── 대화 열기(/sessions) · 옛 대화 ─────────────────────────────────────
OLD_CHATS = {"sessions": [{"id": "20261101-120000-abcd", "title": "Old talk", "agent": "claude", "updated_at": "2026-11-01T12:00:00Z", "turns": 1},
                          {"id": "20261102-120000-bot1", "title": "Bot chat", "agent": "claude", "operator": {"name": "Grok Bot"}}]}
OLD_DOC = {"id": "20261101-120000-abcd", "title": "Old talk", "agent": "nabla",
           "messages": [{"role": "user", "text": "old question"}, {"role": "assistant", "text": "old answer", "speaker": "nabla", "run_id": "r-old-1234"},
                        {"role": "user", "text": "relayed note", "speaker": "agent:codex"}]}


async def test_sessions_lists_terminal_conversations_and_older_chats_and_reopens_a_conversation():
    fake, client = world({("GET", "/api/chat/sessions"): [OLD_CHATS], ("GET", "/api/chat/sessions/20261101-120000-abcd"): [OLD_DOC]})
    fake.reply = lambda text: f"answer to {text}"
    app = chat(client)
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "first question")
        tid = await started(pilot, fake)
        await until(pilot, lambda: not app.busy)
        await submit(pilot, "/new")
        assert app.thread_id is None
        await submit(pilot, "/sessions")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        rows = picker_rows(app)
        assert [k for k, _ in rows] == [f"thread:{tid}", "", "old:20261101-120000-abcd"]      # 봇 대화는 Inbox 가 자리다
        assert "first question" in rows[0][1] and "Del" in rows[0][1] and "older chats — read-only" in rows[1][1]
        await choose(pilot, f"thread:{tid}")
        await until(pilot, lambda: app.thread_id == tid)
        text = screen_text(app)
        assert "first question" in text and "answer to first question" in text and "your next message continues it" in text
        await submit(pilot, "follow up")
        await until(pilot, lambda: fake.sent and not app.busy)
        assert fake.sent == [(tid, {"text": "follow up"})] and len(fake.order) == 1
        assert "answer to follow up" in screen_text(app)
        # 옛 대화는 읽기만 한다 - 이어 쓰지 않는다
        await submit(pilot, "/sessions")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await choose(pilot, "old:20261101-120000-abcd")
        await until(pilot, lambda: app.old_chat_id == "20261101-120000-abcd")
        text = screen_text(app)
        assert "old question" in text and "old answer" in text and "run r-old-12" in text and "relayed from codex" in text
        assert "Del" in text and "(read-only)" in status_text(app)                       # 옛 Nabla 어시스턴트의 대화는 Del 로 읽는다
        await submit(pilot, "can I continue?")
        await until(pilot, lambda: "This is an older chat, so it is read-only." in screen_text(app))
        assert app.query_one(PromptInput).text == "can I continue?" and len(fake.sent) == 1 and len(fake.order) == 1
        await submit(pilot, "/new")
        await submit(pilot, "a new one")
        await started(pilot, fake, 2)
        await until(pilot, lambda: not app.busy)
        assert not [c for c in client.calls if c[0] in ("POST", "PUT") and c[1].startswith("/api/chat/sessions")]


async def test_reopening_a_conversation_whose_turn_still_runs_follows_it_and_shows_its_requests():
    fake, client = world({("GET", "/api/chat/sessions"): [{"sessions": []}]})
    # 앞 창(또는 웹 Chat)에서 보낸 차례가 아직 돌고 사람의 답을 기다린다
    tid = fake.handle("POST", "/api/engine/threads", {"agent": "del", "workspace": {"scratch": True}, "text": "long job"})["threadId"]
    fake.ask(tid)
    other = chat(client)
    async with other.run_test(size=(140, 44)) as pilot:
        await ready(pilot, other)
        await submit(pilot, "/sessions")
        await until(pilot, lambda: isinstance(other.screen, Picker))
        assert "waiting for you" in picker_rows(other)[0][1]
        await choose(pilot, f"thread:{tid}")
        await until(pilot, lambda: other.thread_id == tid and other.busy and other.pending_requests)
        await submit(pilot, "y")
        await until(pilot, lambda: fake.answers)
        fake.finish(tid, "Finished the long job.")
        await until(pilot, lambda: not other.busy)
        assert "Finished the long job." in screen_text(other)


# ── 워크플로(팀 run - 엔진 없이) ────────────────────────────────────
async def test_workflows_picker_selects_a_team_and_every_prompt_runs_it():
    fake, client = world({
        ("POST", "/api/runs"): [{"run_id": "r1"}],
        ("GET", "/api/runs/r1?since=0"): [{"status": "running", "next": 3, "events": [
            {"event": "node_start", "node": "a", "model": "claude-code"},
            {"event": "node_end", "node": "a", "status": "ok", "seconds": 1.5, "model_label": "Claude"},
            {"event": "node_start", "node": "b", "model": "codex"}]}],
        # 끝난 run 은 커서를 무시하고 run.json 만 준다 — b 의 node_end 는 오지 않고 기록에만 있다
        ("GET", "/api/runs/r1?since=3"): [{"run_id": "r1", "status": "completed", "final_output": "## Done\n\nforty-two",
                                           "totals": {"calls": 2, "seconds": 3.5},
                                           "node_executions": [
                                               {"node": "a", "status": "ok", "seconds": 1.5, "model": "claude-code"},
                                               {"node": "b", "status": "ok", "seconds": 2.0, "model": "codex",
                                                "model_ref": {"id": "codex", "submodel": "gpt-5.5"}}]}],
    })
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, "/workflows")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        assert [it.id for it in app.screen.shown] == ["workflow:research"]
        await pilot.press("enter")
        await until(pilot, lambda: app.target.kind == M.WORKFLOW)
        assert "⧉ Research · 2 nodes" in status_text(app)
        assert app.query_one("#composer").border_subtitle == "every prompt runs this team"
        assert app.state.target == {"kind": "workflow", "id": "research"}
        await submit(pilot, "summarize the gradient")
        await until(pilot, lambda: app.query(RunCard) and app.query_one(RunCard).done and not app.busy)
        assert client.bodies("POST", "/api/runs") == [{"structure_id": "research", "query": "summarize the gradient"}]
        card = app.query_one(RunCard)
        assert [(r["node"], r["glyph"], r["who"], r["tail"]) for r in card.rows] == [
            ("a", "✓", "Claude", "1.5s"), ("b", "✓", "gpt-5.5", "2.0s")]      # b 는 run.json 으로 닫혔다
        text = screen_text(app)
        assert "Done" in text and "forty-two" in text and "completed · 2 calls · 3.5s · run r1" in text
        assert app.last_answer == "## Done\n\nforty-two"
        # 팀 run 은 Runs 에 남는다 - 옛 대화 저장소(`/api/chat/sessions`)에 쓰지 않고 엔진 대화도 열지 않는다
        assert not client.paths("POST", "/api/chat/sessions") and not client.paths("PUT", "/api/chat/sessions") and not fake.created


async def test_a_team_that_needs_a_folder_asks_for_it_and_then_sends_the_workspace():
    team = {**TEAM, "policy": {"workspace": "required"}}
    _, client = world({
        ("GET", "/api/structures"): [[team]],
        ("GET", "/api/folders?path=C%3A%2Frepo"): [{"path": "C:\\repo", "is_git": True, "selectable": True}],
        ("GET", "/api/folders?path=C%3A%2Fplain"): [{"path": "C:\\plain", "is_git": False}],
        ("POST", "/api/runs"): [{"run_id": "r2"}],
        ("GET", "/api/runs/r2?since=0"): [{"run_id": "r2", "status": "completed", "final_output": "ok"}],
    })
    app = chat(client, state=M.CliState(target={"kind": "workflow", "id": "research"}))
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: app.target is not None and app.target.kind == M.WORKFLOW)
        await submit(pilot, "fix the bug")
        await until(pilot, lambda: "works in a git repo — pick one with /folder first" in screen_text(app))
        assert not client.bodies("POST", "/api/runs")
        await submit(pilot, "/folder C:/plain")
        await until(pilot, lambda: "not a git repository" in screen_text(app))
        assert app.folder is None
        await submit(pilot, "/folder C:/repo")
        await until(pilot, lambda: app.folder == "C:\\repo")
        assert "⌂ repo" in status_text(app)
        await submit(pilot, "fix the bug")
        await until(pilot, lambda: client.bodies("POST", "/api/runs") and not app.busy)
        assert client.bodies("POST", "/api/runs") == [{"structure_id": "research", "query": "fix the bug",
                                                       "workspace": "C:\\repo"}]


# ── 사람 게이트(팀 run) ───────────────────────────────────────────
@pytest.mark.parametrize("said,verb,note", [
    ("y", "approve", ""),
    ("/approve looks good", "approve", "looks good"),
    ("n", "reject", ""),
    ("/reject needs more sources", "reject", "needs more sources"),
])
async def test_gates_are_answered_through_the_web_api(said, verb, note):
    answered: dict[str, Any] = {}

    def poll(_body: Any) -> dict[str, Any]:
        if answered:
            return {"run_id": "g1", "status": "completed", "final_output": "shipped"}
        return {"status": "running", "next": 1, "events": []}

    def answer(body: Any) -> dict[str, Any]:
        answered["body"] = body
        return {"ok": True}

    _, client = world({
        ("POST", "/api/runs"): [{"run_id": "g1"}],
        ("GET", "/api/runs/g1?since=0"): [{"status": "running", "next": 1, "events": [
            {"event": "approval_required", "node": "review", "iteration": 1, "prompt": "Check the draft",
             "context_preview": "draft line one\ndraft line two", "context_chars": 29}]}],
        ("GET", "/api/runs/g1?since=1"): [poll],
        ("POST", f"/api/runs/g1/nodes/review/{verb}"): [answer],
    })
    app = chat(client, state=M.CliState(target={"kind": "workflow", "id": "research"}))
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: app.target is not None and app.target.kind == M.WORKFLOW)
        await submit(pilot, "ship it")
        await until(pilot, lambda: app.pending_gates)
        text = screen_text(app)
        assert "review is waiting for you" in text and "Check the draft" in text and "draft line two" in text
        await until(pilot, lambda: "waiting for you" in status_text(app))
        await submit(pilot, said)
        await until(pilot, lambda: not app.busy and not app.query(GateCard))   # 답이 서버에 닿으면 카드는 걷힌다
        assert answered["body"] == {"text": note} and not app.pending_gates
        assert "shipped" in screen_text(app)
        row = next(r for r in app.query_one(RunCard).rows if r.get("gate") == "review")     # ⚠ 줄이 결말로 바뀐다
        word = "approved" if verb == "approve" else "rejected"
        assert (row["glyph"], row["text"]) == ("✓" if verb == "approve" else "✗",
                                               f"review {word}" + (f" — {note}" if note else ""))


async def test_a_gate_answer_that_does_not_reach_the_server_can_be_retried():
    answered: list[Any] = []

    def poll(_body: Any) -> dict[str, Any]:
        if answered:
            return {"run_id": "g2", "status": "completed", "final_output": "done"}
        return {"status": "running", "next": 1, "events": []}

    _, client = world({
        ("POST", "/api/runs"): [{"run_id": "g2"}],
        ("GET", "/api/runs/g2?since=0"): [{"status": "running", "next": 1, "events": [
            {"event": "approval_required", "node": "review", "iteration": 1}]}],
        ("GET", "/api/runs/g2?since=1"): [poll],
        ("POST", "/api/runs/g2/nodes/review/approve"): [cli_api.ApiError(409, "not waiting yet"),
                                                         lambda body: answered.append(body) or {"ok": True}],
    })
    app = chat(client, state=M.CliState(target={"kind": "workflow", "id": "research"}))
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: app.target is not None and app.target.kind == M.WORKFLOW)
        await submit(pilot, "ship it")
        await until(pilot, lambda: app.pending_gates)
        await submit(pilot, "y")
        await until(pilot, lambda: "could not answer review — 409: not waiting yet" in screen_text(app))
        gate = app.query_one(GateCard)
        assert app.pending_gates == [gate] and "settled" not in gate.classes     # 다시 열렸다
        await submit(pilot, "y")
        await until(pilot, lambda: not app.busy and not app.query(GateCard))
        assert answered == [{"text": ""}]


async def test_a_gate_answered_in_the_web_closes_here_too():
    _, client = world({
        ("POST", "/api/runs"): [{"run_id": "g3"}],
        ("GET", "/api/runs/g3?since=0"): [{"status": "running", "next": 1, "events": [
            {"event": "approval_required", "node": "review", "iteration": 1}]}],
        ("GET", "/api/runs/g3?since=1"): [{"status": "running", "next": 2, "events": [
            {"event": "node_state", "node": "review", "state": "running"}]}],
        ("GET", "/api/runs/g3?since=2"): [{"run_id": "g3", "status": "completed", "final_output": "done"}],
    })
    app = chat(client, state=M.CliState(target={"kind": "workflow", "id": "research"}))
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: app.target is not None and app.target.kind == M.WORKFLOW)
        await submit(pilot, "ship it")
        await until(pilot, lambda: not app.busy)
        assert not app.query(GateCard) and not app.pending_gates
        row = next(r for r in app.query_one(RunCard).rows if r.get("gate") == "review")
        assert (row["glyph"], row["text"]) == ("·", "review answered elsewhere")
        assert not [c for c in client.calls if "/nodes/" in c[1]]              # 여기서는 답하지 않았다


# ── 서버가 없을 때 ────────────────────────────────────────────────────
async def test_offline_shows_a_banner_and_points_teams_to_nabla_run(monkeypatch):
    monkeypatch.setattr(tui_service, "_local_structures", lambda: [TEAM])
    client = FakeClient(offline=True)
    app = chat(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: app.online is False)
        await until(pilot, lambda: "Nabla server is not reachable at http://fake:8000" in screen_text(app))
        assert "● offline" in status_text(app) and app.target is None
        await submit(pilot, "/workflows")                                            # 저장된 팀은 이 레포에서 읽힌다
        await until(pilot, lambda: isinstance(app.screen, Picker))
        await pilot.press("enter")
        await until(pilot, lambda: app.target is not None and app.target.id == "research")
        await submit(pilot, "go")
        await until(pilot, lambda: 'nabla run research "go"' in screen_text(app))
        assert not [c for c in client.calls if c[0] != "GET"]


# ── 끝에서 끝까지 — 진짜 앱 · 진짜 주인 라우트 · 엔진 가짜(`tests/_engine_fake.py`) ─────────
class AppClient:
    """TUI 의 HTTP 클라이언트(`cli_api.Client` - 이 PC 주인의 토큰)를 진짜 앱에 잇는다. TestClient 의 전송층을 그대로 써서 상대가 이 PC 의 루프백이다
    (주인 라우트의 만들기 · 보내기 · 멈춤은 루프백만 받는다)."""

    base = "http://127.0.0.1:8100"

    def __init__(self, http: Any):
        self.real = cli_api.Client(base=self.base, transport=http._transport)

    def get(self, path: str) -> Any:
        return self.real.get(path)

    def post(self, path: str, body: Any = None) -> Any:
        return self.real.post(path, body)

    def put(self, path: str, body: Any) -> Any:
        return self.real.put(path, body)

    def delete(self, path: str) -> Any:
        return self.real.delete(path)


@pytest.fixture
def live(tmp_path, monkeypatch):
    """엔진 세계(`nabla engine setup` 을 마친 데이터 뿌리) 위의 진짜 앱 - 엔진 자리의 가짜는 Nabla 의 비용 문(`spend_chat_engine.admit`)을 진짜로 부른다."""
    from starlette.testclient import TestClient

    from backend.main import create_app
    from _engine_fake import engine_world, nabla_door

    root, fake = engine_world(tmp_path, monkeypatch, admit=nabla_door())
    return root, fake, TestClient(create_app(), base_url=AppClient.base, client=("127.0.0.1", 50000))


def _calls(fake: Any, suffix: str) -> list[Any]:
    return [body for method, path, body in fake.calls if method == "POST" and path.endswith(suffix)]


async def test_the_terminal_talks_through_nablas_engine_routes_as_the_person_at_this_computer(live):
    """설계 §8 결정 4 - TUI 의 차례는 토큰을 쥔 이 PC 주인의 차례다: 엔진 도장은 사람의 것 `(user, server)`, Nabla 의 기록은 호출자 tui, 비용 문은 그 차례를
    허용한다. 엔진의 요청은 승인 정책이 꺼진 판(기본)에서 토큰으로 승인되고, Esc 는 그 차례만 멈춘다."""
    from backend import engine_threads

    _, fake, http = live
    picked = {"claude": {"model": {"id": "claude-code", "submodel": "claude-opus-5-5"}, "effort": "high"}}
    app = chat(AppClient(http), state=M.CliState(target={"kind": "agent", "id": "claude"}, models=picked))
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app, "claude")
        if has("backend.del_assistant"):                                          # Del 이 없는 판(공개판)에는 그 줄도 없다(D663)
            assert app._find(M.AGENT, "del").available is False                   # Del 은 이 엔진에 아직 없다 - 까닭과 함께 목록에 선다
        # D672 - Antigravity 에도 엔진 드라이버가 있다(chat_engines.engine_driver). 이 엔진에 그 기본 instance 가 켜져 있지 않으면 대상의 까닭은
        # Agent Hub 의 Use in Chat 이다(engine_threads.NO_INSTANCE_ON) - 옛 "Claude Code 와 Codex 만" 은 N6 뒤에 맞지 않는다
        assert app._find(M.AGENT, "agy").reason.startswith("Chat has this agent turned off")
        await submit(pilot, "hello engine")
        await until(pilot, lambda: fake.threads and app.thread_id in fake.threads)
        tid = app.thread_id
        [sent] = _calls(fake, "/api/nabla/threads")
        assert (sent["sender"], sent["target"], sent["runtimeMode"]) == ("person", {"driver": "claudeAgent", "homePath": None}, "approval-required")
        assert (sent["model"], sent["effort"]) == ("claude-opus-5-5", "high")                      # 고른 모델 · 강도가 엔진에 닿는다(엔진이 광고하는 이름)
        thread = fake.threads[tid]
        assert (thread["createdBy"], thread["creationSource"]) == ("user", "server")
        assert engine_threads.read_record(tid)["caller"]["kind"] == "tui"
        assert fake.admissions[-1]["messageId"] == sent["message"]["messageId"] and thread["runs"][0]["status"] == "running"   # 문이 허용했다
        fake.finish(tid, "Hello from the engine.")
        await until(pilot, lambda: not app.busy)
        assert "Hello from the engine." in screen_text(app)
        await submit(pilot, "run the tests")
        await until(pilot, lambda: len(thread["runs"]) == 2 and thread["runs"][-1]["status"] == "running")
        assert _calls(fake, "/messages")[-1]["sender"] == "person"
        rid = fake.ask(tid, detail="npm test")
        await until(pilot, lambda: app.pending_requests)
        await submit(pilot, "y")
        await until(pilot, lambda: thread["requests"][rid]["status"] == "resolved")
        assert thread["requests"][rid]["decision"] == "accept"
        await pilot.press("escape")
        await until(pilot, lambda: not app.busy)
        assert thread["runs"][-1]["status"] == "interrupted"
        assert _calls(fake, "/interrupt")[-1] == {"commandId": _calls(fake, "/interrupt")[-1]["commandId"], "runId": thread["runs"][-1]["runId"]}
        await submit(pilot, "/sessions")
        await until(pilot, lambda: isinstance(app.screen, Picker))
        assert picker_rows(app)[0][0] == f"thread:{tid}"


async def test_an_engine_request_the_policy_keeps_for_a_session_points_to_the_web_and_decline_still_works(live, monkeypatch):
    from backend import approval_policy, atomic_io

    monkeypatch.setenv("NABLA_WEB_URL", "http://localhost:5194")
    _, fake, http = live
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "all"})
    app = chat(AppClient(http), state=M.CliState(target={"kind": "agent", "id": "claude"}))
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app, "claude")
        await submit(pilot, "go")
        await until(pilot, lambda: app.thread_id in fake.threads)
        tid = app.thread_id
        rid = fake.ask(tid)
        await until(pilot, lambda: app.pending_requests)
        await submit(pilot, "y")
        await until(pilot, lambda: "Approve this in the web app: http://localhost:5194 (Inbox › Agents waiting for you)" in screen_text(app))
        assert fake.threads[tid]["requests"][rid]["status"] == "pending"
        await submit(pilot, "n")
        await until(pilot, lambda: fake.threads[tid]["requests"][rid]["status"] == "resolved")
        assert fake.threads[tid]["requests"][rid]["decision"] == "decline"
        fake.finish(tid)
        await until(pilot, lambda: not app.busy)


@needs("backend.platform_api")
async def test_del_in_the_terminal_runs_on_the_engine_and_its_plan_is_approved_through_the_plan_route(live, monkeypatch):
    """TUI 의 Del 은 엔진의 nabla-del 이다(D650). Del 이 `request_plan_approval` 로 올린 계획을 TUI 가 엔진의 계획 길에서 읽어 카드로 세우고, y 가 그 판 · 지문으로
    승인한다(기본 정책 - D654 「옮기지 못한 것」 첫 줄). 승인 뒤 TUI 가 지으라고 보내면 Del 의 도구가 승인을 읽는다."""
    from backend import chat_engine, connection_keys, platform_agents, platform_api
    from _chat_engine_world import del_on_openrouter

    _, fake, http = live
    del_on_openrouter(monkeypatch)                         # D673 - Del 은 Codex 위에서 Nabla 의 중계로 고정 모델에 돈다(그 카탈로그 행과 지어낸 열쇠)
    fake.agent("del", driver="codex", model=platform_agents.manifest()["chat_engine"]["codex_model"])
    key = connection_keys.read_key_file(chat_engine.key_file())                # `nabla engine setup` 이 이 시험 세계에 둔 열쇠(엔진이 쥐는 것)
    app = chat(AppClient(http))
    async with app.run_test(size=(140, 44)) as pilot:
        await ready(pilot, app, "del")
        await submit(pilot, "design a reviewer")
        await until(pilot, lambda: app.thread_id in fake.threads)
        tid = app.thread_id
        [sent] = _calls(fake, "/api/nabla/threads")
        assert sent["target"] == {"agentId": "del"} and sent["model"] is None and sent["effort"] is None
        plan = {"kind": "agent", "title": "PR reviewer", "goal": "Review pull requests", "requirements": ["reads diffs"], "deliverables": ["notes"],
                "success_criteria": ["finds bugs"], "constraints": [], "open_questions": [],
                "steps": [{"id": "s1", "purpose": "review", "agent_id": "claude", "model_id": "claude-code", "domain": "general",
                           "rationale": "it reads code", "tools": []}],
                "tradeoffs": ["slower"], "budget": {"max_calls": 4, "max_parallel": 1}, "approval_question": "Build this reviewer?"}
        asked = http.post(f"/api/connections/{chat_engine.CONNECTION_ID}/engine/design/tools/request_plan_approval",
                          headers={"Authorization": "", connection_keys.HEADER: key},                 # 엔진의 부름 - 연결 열쇠만(시험 앱의 기본 토큰을 비운다)
                          json={"threadId": tid, "agentId": "del", "arguments": {"plan": plan}})
        assert asked.status_code == 200, asked.text
        fake.finish(tid, "Here is the plan.")
        await until(pilot, lambda: app.pending_plan is not None)
        assert "∇ plan  PR reviewer" in screen_text(app)
        for line in M.HARNESS_LINES_NOT_IN_CHAT:                # 승인을 묻기 전에 Chat 에서 무엇이 빠지는지까지 보인다
            assert line in screen_text(app)
        await submit(pilot, "y")
        await until(pilot, lambda: len(fake.threads[tid]["runs"]) == 2
                    and fake.threads[tid]["runs"][1]["status"] == "running"
                    and app.run_id == fake.threads[tid]["runs"][1]["runId"])
        assert platform_api.design_state("del", "engine:" + tid)["stage"] == "approved"
        assert _calls(fake, "/messages")[-1]["text"] == M.BUILD_REQUEST
        fake.finish(tid, "Saved pr-reviewer.")
        await until(pilot, lambda: not app.busy)
        assert "Saved pr-reviewer." in screen_text(app)


# ── 언제 채팅이 뜨는가 ────────────────────────────────────────────────
@pytest.fixture
def chat_spy(monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(tui_app, "main", lambda *, no_motion=False: calls.append(no_motion) or 7)
    return calls


def test_no_subcommand_in_a_terminal_opens_the_chat(monkeypatch, chat_spy):
    monkeypatch.setattr(tui_app, "interactive", lambda: True)
    assert cli.main([]) == 7 and chat_spy == [False]
    assert cli.main(["--no-motion"]) == 7 and chat_spy == [False, True]


def test_no_subcommand_off_a_terminal_prints_help_as_before(monkeypatch, chat_spy, capsys):
    monkeypatch.setattr(tui_app, "interactive", lambda: False)
    assert cli.main([]) == 0 and chat_spy == []
    out = capsys.readouterr().out
    assert out.startswith("usage: nabla") and "run" in out and "resume" in out


def test_plain_flag_prints_help_even_in_a_terminal(monkeypatch, chat_spy, capsys):
    monkeypatch.setattr(tui_app, "interactive", lambda: True)
    assert cli.main(["--plain"]) == 0 and chat_spy == []
    assert capsys.readouterr().out.startswith("usage: nabla")


@pytest.mark.parametrize("argv,no_motion", [(["chat"], False), (["home"], False), (["chat", "--no-motion"], True),
                                            (["--no-motion", "chat"], True)])
def test_chat_and_home_open_it(monkeypatch, chat_spy, argv, no_motion):
    monkeypatch.setattr(tui_app, "interactive", lambda: True)
    assert cli.main(argv) == 7 and chat_spy == [no_motion]


def test_the_chat_needs_a_terminal(monkeypatch, chat_spy, capsys):
    monkeypatch.setattr(tui_app, "interactive", lambda: False)
    assert cli.main(["chat"]) == 2 and chat_spy == []
    assert "the chat needs a terminal" in capsys.readouterr().err


def test_subcommands_never_touch_the_chat(monkeypatch, chat_spy, capsys):
    monkeypatch.setattr(tui_app, "interactive", lambda: True)
    assert cli.main(["list"]) == 0 and chat_spy == []


def test_follow_lets_go_without_stopping_when_the_screen_closes():
    """화면이 닫히면(워커 취소) 폴링을 놓는다 — 정지를 보내지 않는다(run 은 서버에서 계속, 웹 탭을 닫을 때와 같다)."""
    client = FakeClient(routes({("GET", "/api/runs/z1?since=0"): [{"status": "running", "next": 0, "events": []}]}))
    flags = iter([False, False, True])
    run = Service(client).follow("z1", lambda e: None, should_stop=lambda: False, poll=0,
                                 abandon=lambda: next(flags))
    assert run == {"run_id": "z1", "status": "abandoned"}
    assert [c[:2] for c in client.calls] == [("GET", "/api/runs/z1?since=0")] * 2


def test_following_a_conversation_lets_go_without_stopping_when_the_screen_closes():
    """엔진 대화도 같다 — 화면이 닫히면 멈춤 없이 놓는다(차례는 엔진에서 계속 돌고 대화는 Chat 탭에 남는다)."""
    fake, client = world()
    res = Service(client).start_thread({"agent": "del", "workspace": {"scratch": True}, "text": "go"})
    flags = iter([False, False, True])
    out = Service(client).follow_thread(res["threadId"], res["runId"], M.ThreadReader(), lambda view: None, should_stop=lambda: False,
                                        poll=0, abandon=lambda: next(flags))
    assert out == {"abandoned": True} and not fake.stops


def test_folder_choices_combines_recent_and_registered_projects_skipping_unavailable():
    """/folder 자동완성 후보(`Service.folder_choices`)는 최근 폴더와 등록 프로젝트를 합치되 중복·없는 폴더·비 git·WSL 은 뺀다."""
    client = FakeClient(routes({
        ("GET", "/api/folders/recent"): [{"recent": [
            {"name": "alpha", "path": "C:\\work\\alpha", "is_git": True},
            {"name": "plain-recent", "path": "C:\\work\\plain", "is_git": False},
        ]}],
        ("GET", "/api/folders/projects"): [{"projects": [
            {"name": "alpha", "path": "C:\\work\\alpha", "is_git": True, "wsl": False, "exists": True},
            {"name": "beta", "path": "C:\\work\\beta", "is_git": True, "wsl": False, "exists": True},
            {"name": "missing", "path": "C:\\work\\missing", "is_git": False, "wsl": False, "exists": False},
            {"name": "no-git", "path": "C:\\work\\no-git", "is_git": False, "wsl": False, "exists": True},
            {"name": "linux", "path": "\\\\wsl.localhost\\Ubuntu\\home\\u\\proj", "is_git": True, "wsl": True, "exists": True},
        ]}],
    }))
    assert Service(client).folder_choices() == ["C:\\work\\alpha", "C:\\work\\beta"]

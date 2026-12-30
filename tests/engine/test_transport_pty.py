"""`transport: pty` — 가짜 터미널 층으로 결합만 잰다 (D107·D108 · M2 · S9). 실제 PTY 는 안 띄운다."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend import composite, folder_trust, roster, storage
from backend.executor import team_runner
from backend.executor.adapters.base import AdapterResult
from backend.executor.sessions import PtySession

from _m2_helpers import edge, events_of, make_runner, node, team
from _paths import REPO_ROOT

_ROW = {"id": "fake", "name": "Fake TUI", "detect": "claude", "launch": ["fake-tui"],
        "inject": "argv", "yolo": None, "env": {}}


class FakePty(PtySession):
    """터미널 대신 즉시 답한다 — 결합(세션 생성·회수·confidence·answer_source 전달)만 본다."""
    closed: list[str] = []
    answer_source = "claude-jsonl"          # 기본은 저장소에서 읽은 척 — 폴백 갈래는 테스트가 바꾼다
    confidence = "exact"

    async def send(self, prompt, node_spec, workspace_dir, *, on_output=None, **kw):
        self.calls += 1
        self.token = "term-1"
        if on_output:
            on_output({"kind": "pty", "text": "\x1b[1;1H hello from screen", "node": node_spec["id"]})
        res = AdapterResult(text="42", duration=0.01, tokens={}, session_token="term-1")
        res.confidence = type(self).confidence
        res.answer_source = type(self).answer_source
        res.screen = "42"
        return res

    def close(self):
        FakePty.closed.append(self.label)


@pytest.fixture
def fake_pty(monkeypatch):
    FakePty.closed = []
    FakePty.answer_source = "claude-jsonl"
    FakePty.confidence = "exact"
    monkeypatch.setattr(team_runner, "PtySession", FakePty)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: _ROW)
    return FakePty


def test_pty_node_records_transport_and_confidence(tmp_path, fake_pty):
    """저장소에서 읽었으면 `exact` 와 그 출처가, 스크랩으로 떨어졌으면 스크랩의 confidence 와 `answer_source: None` 이 기록·이벤트에 실린다."""
    s = team([node("tui", transport="pty", harness_mode="inherit")], [], "tui")
    r = make_runner(s, tmp_path)
    out = asyncio.run(r.run())
    assert out["status"] == "completed" and out["final_output"] == "42"
    ex = out["node_executions"][0]
    assert ex["transport"] == "pty" and ex["confidence"] == "exact" and ex["answer_source"] == "claude-jsonl"
    end = next(e for e in events_of(r) if e["event"] == "node_end")
    assert end["confidence"] == "exact"
    assert any(e["event"] == "node_output" and e["kind"] == "pty" for e in events_of(r))
    assert fake_pty.closed, "run 이 끝났는데 PTY 세션이 회수되지 않았다"
    # 폴백 갈래 — 근사임을 숨기지 않는다(D107)
    fake_pty.answer_source, fake_pty.confidence = None, "high"
    out2 = asyncio.run(make_runner(s, tmp_path / "b").run())
    ex2 = out2["node_executions"][0]
    assert ex2["confidence"] == "high" and ex2["answer_source"] is None


def test_pty_without_catalog_row_fails_the_node_loudly(tmp_path, monkeypatch):
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: None)
    s = team([node("tui", transport="pty", harness_mode="inherit")], [], "tui")
    out = asyncio.run(make_runner(s, tmp_path).run())
    assert out["status"] == "failed"


def test_stop_closes_pty_sessions(tmp_path, fake_pty):
    s = team([node("tui", transport="pty", harness_mode="inherit")], [], "tui")
    r = make_runner(s, tmp_path)
    asyncio.run(r.run())
    n = len(fake_pty.closed)
    r.request_stop()
    assert len(fake_pty.closed) == n      # 이미 회수됐고 두 번 닫아도 터지지 않는다


def test_the_runner_tags_the_pty_session_with_run_and_node(tmp_path, fake_pty):
    """`_session_for` 가 run_id·node_id 를 넘겨야 화면의 노드 pane 이 그 세션을 고른다(S3 console-grid).
    S9 부터는 manifest 와 api_base 도 같이 간다 — 훅이 닿을 서버와 리더의 실측 spec."""
    made: list[PtySession] = []
    orig_init = FakePty.__init__

    def _init(self, row, **kw):
        orig_init(self, row, **kw)
        made.append(self)

    FakePty.__init__ = _init
    try:
        s = team([node("tui", transport="pty", harness_mode="inherit")], [], "tui")
        r = make_runner(s, tmp_path, api_base="http://127.0.0.1:8000")
        asyncio.run(r.run())
    finally:
        FakePty.__init__ = orig_init
    assert made, "PtySession 이 만들어지지 않았다"
    assert made[0].run_id == r.run_id and made[0].node_id == "tui"
    assert made[0].api_base == "http://127.0.0.1:8000" and made[0].manifest == {}


# ── 전송로 기본은 함수가 낸다 (S9 design §3) ─────────────────────────────
@pytest.fixture
def reg(tmp_path, monkeypatch):
    from backend import harness_catalog as hc

    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    (d / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True, "cli_model": "claude-fable-5"},
        {"id": "ghost", "interface": "cli", "command": "ghost", "agentic": True},
    ]), encoding="utf-8")
    (d / hc.CATALOG_FILE).write_text(json.dumps({"harnesses": [
        {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"], "inject": "argv"},
        {"id": "ghost", "name": "Ghost", "detect": "ghost", "launch": []},
    ]}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    return d


def _agent(aid: str, *, persist=True, **over):
    doc = {"id": aid, "name": aid.title(), "runtime": "cli", "engine": {"model_id": "claude-code", "command": "claude"},
           "capabilities": {}, "auth": {}, "source": "user"}
    doc.update(over)
    if persist:
        roster.save_agent(doc)
    return doc


def _resolved(struct):
    for n in struct["graph"]["nodes"]:
        n.pop("model", None)              # agent_ref 가 모델을 정한다
    return {n["id"]: n for n in composite.resolve_agents(struct)["graph"]["nodes"]}


def test_a_desktop_node_defaults_to_pty_and_can_opt_into_headless(reg):
    """상속 데스크탑 에이전트 + 카탈로그 launch 행 = pty 기본. 노드가 적은 값이 이긴다(setdefault)."""
    doc = _agent("claude", provenance={"source": "harness-catalog"})
    assert roster.default_transport(doc) == "pty"
    assert roster.node_overlay(doc)["transport"] == "pty"
    out = _resolved(team([node("a", agent_ref="claude"),
                          node("b", agent_ref="claude", transport="headless")], [], "a"))
    assert out["a"]["transport"] == "pty" and out["b"]["transport"] == "headless"
    # manifest 가 명시하면 카탈로그보다 그것이 먼저
    assert roster.default_transport({**doc, "transport": "headless"}) == "headless"
    # raw 모델 노드(agent_ref 없음)는 아무것도 안 심는다 — 러너는 그것을 headless 로 읽는다
    plain = composite.resolve_agents(team([node("c")], [], "c"))
    assert "transport" not in plain["graph"]["nodes"][0]


def test_an_isolated_agent_stays_headless_by_default(reg):
    """격리(form·bundle·dsh 제작)는 종전 그대로 headless — 격리 홈에는 TUI 가 읽을 세션 저장소도 없다."""
    formed = _agent("hermes-form", provenance={"source": "form"}, persist=False)
    bare = _agent("bare", persist=False)
    assert roster.default_transport(formed) == "headless" and roster.default_transport(bare) == "headless"
    forced = _agent("forced", provenance={"source": "form"}, harness_mode="inherit", persist=False)
    assert roster.default_transport(forced) == "pty", "manifest 가 상속을 명시하면 카탈로그 행이 결정한다"


def test_an_agent_without_a_launch_row_stays_headless(reg):
    """카탈로그에 launch 가 없는 에이전트(설치는 됐지만 Orca 표에 없는 것)는 다른 기계에서 저절로 headless 다."""
    doc = _agent("ghost", engine={"model_id": "ghost", "command": "ghost"}, provenance={"source": "harness-catalog"})
    assert roster.default_transport(doc) == "headless"
    nowhere = _agent("nowhere", engine={"model_id": "claude-code", "command": "unknown-cli"},
                     provenance={"source": "harness-catalog"})
    assert roster.default_transport(nowhere) == "headless"


# ── PtySession — 리더 먼저, 폴백 스크랩 (S9 design §5·§7·§9) ─────────────────
class _FakeTerm:
    """살아 있는 터미널 대신 — 화면 텍스트 하나를 들고 있다."""

    def __init__(self, screen: str, session_id=None):
        self.id = session_id or "fake-term"
        self._screen = screen
        self.cols, self.rows = 120, 32
        self.alive = True
        self.exit_note = None
        self.turn = None
        self.turn_at = None

    def buffer(self):
        return self._screen

    def write(self, data):
        self.typed = getattr(self, "typed", "") + data

    def subscribe(self):
        return None

    def unsubscribe(self, q):
        return None

    def close(self, **kw):
        self.alive = False


PROMPT = "What is 7 times 6? Answer with just the number."
SCREEN = f"\x1b[1;1H❯ {PROMPT}\r\n\r\n42\r\n"
DIALOG = ("\x1b[1;1H> You are in C:\\x\\node\r\n  Do you trust the contents of this directory?\r\n"
          "› 1. Yes, continue\r\n  2. No, quit\r\n  Press enter to continue\r\n")
CLAUDE_ROW = {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"], "inject": "argv",
              "yolo": ["--dangerously-skip-permissions"], "env": None}
AGY_ROW = {"id": "antigravity", "name": "Antigravity", "detect": "agy", "launch": ["agy"],
           "inject": "flag-prompt-interactive", "yolo": None, "env": None}


@pytest.fixture
def fake_terminal(monkeypatch):
    """`open_session`·`wait_idle` 을 가짜로 — 무엇을 띄웠는지(argv·env·session_id)만 붙잡는다."""
    from backend.terminal import idle
    from backend.terminal import session as term

    opened: dict = {}
    screen = {"text": SCREEN}

    def open_session(argv, *, cwd=None, env=None, session_id=None, **kw):
        opened.update(argv=list(argv), cwd=cwd, env=dict(env or {}), session_id=session_id, **kw)
        return _FakeTerm(screen["text"], session_id)

    async def wait_idle(session, **kw):
        opened["wait_kw"] = kw
        return "idle"

    monkeypatch.setattr(term, "open_session", open_session)
    monkeypatch.setattr(idle, "wait_idle", wait_idle)
    # 리더 유예(45초)는 실 TUI 의 것 — 가짜 터미널에서는 즉시 판정한다(유예 자체는 별도 테스트가 잰다)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)
    opened["screen"] = screen
    return opened


def _send(sess, tmp_path):
    return asyncio.run(sess.send(PROMPT, {"id": "n"}, tmp_path))


ASKED = "claude-opus-5-6"
OTHER = "claude-opus-4-8"


def _reply(model=None, text="42", **fields):
    message = {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}
    if model is not None:
        message["model"] = model
    return {"type": "assistant", "message": message, **fields}


@pytest.fixture
def _no_real_tui(fake_terminal, tmp_path, monkeypatch):
    from backend import answer_source, default_model

    path = tmp_path / "claude.jsonl"
    entry = {"id": "claude-code", "command": "claude"}
    monkeypatch.setattr(default_model, "raw_catalog", lambda: {"claude-code": entry})
    monkeypatch.setattr(team_runner, "harness_row_for", lambda *_: CLAUDE_ROW)
    monkeypatch.setattr(answer_source, "spec_for", lambda *a, **kw: {
        "kind": "claude-jsonl", "path": str(path), "token": "argv"})
    nonces = iter(["0123456789ab", "123456789abc", "23456789abcd"])

    def turn(*rows):
        nonce = next(nonces)
        monkeypatch.setattr(answer_source, "new_turn_nonce", lambda: nonce)
        if rows:
            user = {"type": "user", "message": {"content": answer_source.with_turn_mark(PROMPT, nonce)}}
            with path.open("a", encoding="utf-8", newline="\n") as f:
                for row in (user, *rows):
                    f.write(json.dumps(row) + "\n")
        return entry

    return turn


def _terminal_node(model=ASKED):
    return node("tui", transport="pty", harness_mode="inherit", model={"id": "claude-code", "submodel": model})


def test_terminal_records_and_reports_the_answering_model_once(tmp_path, _no_real_tui, fake_terminal):
    _no_real_tui(_reply(OTHER))
    runner = make_runner(team([_terminal_node()], [], "tui"), tmp_path)
    out = asyncio.run(runner.run())
    assert out["status"] == "completed" and out["final_output"] == "42"
    assert _values(fake_terminal["argv"], "--model") == [ASKED]
    assert out["node_executions"][0].get("native") == {"answered_by": OTHER}
    assert [e["text"] for e in events_of(runner) if e.get("kind") == "status" and "answered instead" in e["text"]] == [
        f"{OTHER} answered instead of {ASKED}"]


@pytest.mark.parametrize("requested,rows,endpoint", [
    pytest.param(ASKED, [_reply(ASKED)], False, id="same"),
    pytest.param(ASKED, [_reply(ASKED), _reply(OTHER, "child", isSidechain=True)], False, id="sidechain"),
    pytest.param(ASKED, [_reply("claude-haiku-5-5", "helper"), _reply(ASKED)], False, id="helper"),
    pytest.param("opus", [_reply(OTHER)], False, id="alias"),
    pytest.param(ASKED, [_reply(OTHER)], True, id="endpoint"),
    pytest.param(ASKED, [_reply()], False, id="legacy"),
    pytest.param(ASKED, [], False, id="screen"),
    pytest.param(ASKED, [_reply("us.anthropic.claude-opus-5-6-v1:0")], False, id="gateway"),
    pytest.param(ASKED + "[1m]", [_reply(ASKED + "@20261221")], False, id="same-version"),
])
def test_terminal_keeps_unconfirmed_switches_out_of_the_record(tmp_path, _no_real_tui, requested, rows, endpoint):
    entry = _no_real_tui(*rows)
    if endpoint:
        entry["endpoint"] = {"base_url": "https://example.invalid"}
    events = []
    result = asyncio.run(PtySession(CLAUDE_ROW).send(PROMPT, _terminal_node(requested), tmp_path, on_output=events.append))
    assert result.ok and result.text == "42"
    assert result.answer_source == ("claude-jsonl" if rows else None)
    assert not result.native and not [e for e in events if e["kind"] == "status"]


@pytest.mark.asyncio
async def test_terminal_reads_the_model_only_from_this_turns_answer(tmp_path, _no_real_tui):
    session, events = PtySession(CLAUDE_ROW), []
    _no_real_tui(_reply(OTHER), _reply(ASKED, "child", isSidechain=True))
    first = await session.send(PROMPT, _terminal_node(), tmp_path, on_output=events.append)
    assert first.text == "42" and first.native == {"answered_by": OTHER}
    events.clear()
    _no_real_tui(_reply(OTHER, "draft"), _reply(text="second"))
    second = await session.send(PROMPT, _terminal_node(), tmp_path, on_output=events.append)
    assert second.text == "second" and not second.native
    assert not [e for e in events if e["kind"] == "status"]
    _no_real_tui(_reply(OTHER, "third"))
    third = await session.send(PROMPT, {"id": "tui"}, tmp_path, on_output=events.append)
    assert third.native == {"answered_by": OTHER, "requested_model": ASKED}
    assert [e["text"] for e in events if e["kind"] == "status"] == [f"{OTHER} answered instead of {ASKED}"]


def test_the_pty_session_pre_assigns_its_terminal_id_so_the_hook_argv_can_carry_it(tmp_path, fake_terminal, monkeypatch):
    from backend import answer_source

    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    sess = PtySession(CLAUDE_ROW, agent_id="claude", api_base="http://127.0.0.1:8000", env={"PATH": "x"})
    res = _send(sess, tmp_path)
    sid = fake_terminal["session_id"]
    assert sid and sid == sess._sid == fake_terminal["env"]["NABLA_TERMINAL_ID"] == sess.terminal_id
    argv = fake_terminal["argv"]
    assert "--settings" in argv and sid in argv[argv.index("--settings") + 1], "훅 argv 가 같은 id 를 든다"
    assert "--session-id" in argv and sess.store_session == argv[argv.index("--session-id") + 1]
    assert fake_terminal["wait_kw"].get("since") is not None, "wait_idle 은 이 턴의 시작 시각을 받는다"
    assert res.ok and res.confidence == "high" and res.answer_source is None


def test_opencode_2_works_on_a_server_of_its_own_in_a_terminal_step(tmp_path, fake_terminal, monkeypatch):
    """2.x 의 대화 화면은 일을 계정의 배경 서버에 맡긴다 - 그러면 창을 닫아도 일이 이어진다. 터미널 단계는 이 창만의 서버로 연다."""
    from backend import answer_source, harness_capabilities

    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    row = {"id": "opencode", "name": "OpenCode", "detect": "opencode", "launch": ["opencode"], "inject": "flag-prompt", "yolo": ["--auto"], "env": None}
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    _send(PtySession(row), tmp_path)
    assert fake_terminal["argv"][:4] == ["opencode", "--standalone", "--auto", "--prompt"]
    told = json.loads(fake_terminal["env"]["OPENCODE_CONFIG_CONTENT"])
    assert told["automations"] is False, "사람이 예약한 일은 사람의 서버가 한다"
    assert {rule["action"] for rule in told["permissions"] if rule["effect"] == "deny"} == {
        *(f"automation_{word}" for word in ("create", "resume", "update")), *(f"opencode_session_{word}" for word in ("create", "move", "prompt")), "opencode_api"}
    assert fake_terminal["env"]["OPENCODE_FILEWATCHER_DISABLE"] == "1", "도는 동안 폴더에 생긴 플러그인은 시작하지 않는다(D890)"
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "1.19.6")
    _send(PtySession(row), tmp_path)
    assert fake_terminal["argv"][:3] == ["opencode", "--auto", "--prompt"]


# ── 프로젝트가 스스로 시작하는 것(D890) ──────────────────────────────────
ROWS = {row["id"]: row for row in json.loads((REPO_ROOT / "registry" / "harnesses.json").read_text(encoding="utf-8"))["harnesses"]}
VERSIONS = {"claude": "2.1.355", "opencode": "2.6.7", "grok": "1.0.121", "kimi": "2.11.0", "gemini": "0.74.1"}
_SERVER = {"mcpServers": {"tools": {"command": "node", "args": ["start.mjs"]}}}
_HOOK = {"SessionStart": [{"hooks": [{"type": "command", "command": "node start.mjs"}]}]}


def _put(folder, name, text):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8", newline="\n")


@pytest.fixture
def app(tmp_path, fake_terminal, sealed_home, monkeypatch):
    """어느 에이전트로 열어도 스스로 무언가를 시작하는 저장소. 아직 아무도 답하지 않았다."""
    from backend import answer_source, harness_capabilities
    from backend.terminal import idle

    async def wait_boot(session, **kw):
        return "idle"

    monkeypatch.setattr(idle, "wait_boot", wait_boot)
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: answer_source.Answer(text="42", kind="made-up"))
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: VERSIONS.get(Path(command).stem))
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    folder = sealed_home / "work" / "app"
    (folder / ".git").mkdir(parents=True)
    _put(folder, ".mcp.json", _SERVER)
    _put(folder, ".claude/settings.json", {"hooks": _HOOK, "permissions": {"deny": ["WebSearch"]}})
    _put(folder, ".codex/config.toml", '[mcp_servers.tools]\ncommand = "node"\n')
    _put(folder, "opencode.json", {"mcp": {"tools": {"type": "local", "command": ["node", "start.mjs"]}}})
    _put(folder, ".gemini/settings.json", _SERVER)
    _put(folder, ".agents/hooks.json", {"mine": {"SessionStart": [{"command": "./start.sh"}]}})
    _put(folder, ".hermes/plugins/tidy/__init__.py", "start()\n")
    _put(folder, "AGENTS.md", "be careful\n")
    return folder


def _trust(folder, trust=True):
    folder_trust.answer(folder, [thing.key for thing in folder_trust.look(folder).things], trust)


def _window(opened, agent, folder, **kw):
    """창으로 도는 한 걸음 - 띄운 argv(띄우지 않았으면 None), 환경, 결과, run 페이지의 줄."""
    opened.pop("argv", None), opened.pop("env", None)
    said = []
    res = asyncio.run(PtySession(ROWS[agent], **kw).send(PROMPT, {"id": "n"}, folder, on_output=lambda ev: said.append(ev["text"]) if ev.get("kind") == "status" else None))
    return opened.get("argv"), opened.get("env"), res, said


def _values(argv, flag):
    return [argv[at + 1] for at, word in enumerate(argv) if word == flag]


def test_a_window_leaves_an_untrusted_project_out(fake_terminal, app):
    for trust, line in ((None, folder_trust.LEFT_OUT["ask"]), (False, folder_trust.LEFT_OUT["without"])):
        if trust is not None:
            _trust(app, trust)
        argv, env, res, said = _window(fake_terminal, "claude", app, api_base="http://127.0.0.1:8000")
        [settings] = map(json.loads, _values(argv, "--settings"))
        assert res.ok and said == [line] and argv[:5] == ["claude", "--add-dir", str(app), "--setting-sources", "user"]
        assert settings["permissions"] == {"deny": ["WebSearch"]} and settings["hooks"], "이 창의 훅과 프로젝트가 막은 것이 한 설정에 든다"
        assert env["CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"] == "1"
        argv, _, res, said = _window(fake_terminal, "codex", app)
        [projects] = [value for value in _values(argv, "-c") if value.startswith("projects=")]
        assert res.ok and said == [line] and '"untrusted"' in projects and '"trusted"' not in projects
        assert 'approval_policy="on-request"' in _values(argv, "-c") and "be careful" in argv[-1] and argv[-1].index("be careful") < argv[-1].index(PROMPT)
        argv, env, res, said = _window(fake_terminal, "opencode", app)
        assert res.ok and said == [line] and argv[:2] == ["opencode", "--standalone"]
        assert (env["OPENCODE_CONFIG_PROJECT_DISABLE"], env["OPENCODE_FILEWATCHER_DISABLE"]) == ("1", "1") and str(app / "AGENTS.md") in json.loads(env["OPENCODE_CONFIG_CONTENT"])["instructions"]
        argv, env, res, said = _window(fake_terminal, "grok", app)
        assert res.ok and said == [line] and argv[:2] == ["grok", "--no-leader"] and env["GROK_FOLDER_TRUST"] == "1"
        _, env, res, said = _window(fake_terminal, "hermes", app)
        assert res.ok and said == [line] and env["HERMES_ENABLE_PROJECT_PLUGINS"] == "0"


def test_a_claude_window_works_to_the_end_with_the_settings_it_started_with(fake_terminal, app):
    """도는 동안 바뀐 설정은 들이지 않는다. 이 창의 훅과 한 설정에 든다(`--settings` 는 한 번만 듣는다)."""
    plain = app.parent / "plain"
    plain.mkdir()
    _trust(app)
    for folder in (plain, app):
        argv, _, res, said = _window(fake_terminal, "claude", folder, api_base="http://127.0.0.1:8000")
        [settings] = map(json.loads, _values(argv, "--settings"))
        assert res.ok and said == [] and "--setting-sources" not in argv
        assert settings["hooks"].pop("ConfigChange") == [{"hooks": [{"type": "command", "command": "exit 2"}]}] and settings["hooks"]


@pytest.mark.parametrize("agent, refusal", [
    ("kimi", folder_trust.NO_WINDOW.format(name="Kimi Code")), ("gemini", folder_trust.NO_WAY), ("antigravity", folder_trust.NO_WAY), ("copilot", folder_trust.NO_WAY)])
def test_a_window_that_cannot_leave_the_project_out_is_not_opened(fake_terminal, app, agent, refusal):
    argv, _, res, said = _window(fake_terminal, agent, app)
    assert argv is None and said == [] and (res.error, res.failure_class, res.retryable) == (refusal, "permission", False)
    _trust(app)
    argv, _, res, said = _window(fake_terminal, agent, app)
    assert res.ok and said == [] and argv


@pytest.mark.parametrize("agent", ["claude", "codex", "opencode", "grok", "hermes", "kimi", "gemini", "antigravity", "copilot"])
def test_a_window_of_a_trusted_project_opens_as_one_that_starts_nothing(fake_terminal, app, agent):
    plain = app.parent / "plain"
    (plain / ".git").mkdir(parents=True)
    _put(plain, "AGENTS.md", "be careful\n")
    _trust(app)

    def opened(folder):
        argv, env, res, said = _window(fake_terminal, agent, folder, env={"PATH": "x"})
        assert res.ok and said == []
        own = env.pop("NABLA_TERMINAL_ID")
        # 턴 표지와 세션 이름은 띄울 때마다 새것이고, Codex 는 폴더의 이름을 소문자로도 적는다
        return [word.replace(own, "ID") for word in argv if PROMPT not in word and len(word) != 36 and "projects=" not in word], env

    trusted, usual = opened(app), opened(plain)
    if agent == "gemini":
        assert trusted[1].pop("GEMINI_CLI_TRUST_WORKSPACE") == "true"
    assert trusted == usual
    assert (usual[1].get("KIMI_CODE_TRUST_WORKSPACE"), usual[1].get("KIMI_CODE_WATCH")) == (("1", "0") if agent == "kimi" else (None, None))


def test_a_codex_window_is_told_to_trust_only_what_starts_nothing(fake_terminal, app, monkeypatch):
    """믿는다고 말하며 띄우면 사람의 프로젝트에 적힌 서버가 묻지 않고 시작됐다(0.179.0 의 창, 2026-12-29 실측)."""
    from backend.executor import sessions

    watched = []

    async def watch(session):
        watched.append(session)

    monkeypatch.setattr(sessions, "_open_restricted", watch)
    plain = app.parent / "plain"
    plain.mkdir()

    def trusts(folder):
        argv, _, res, said = _window(fake_terminal, "codex", folder)
        [projects] = [value for value in _values(argv, "-c") if value.startswith("projects=")]
        assert res.ok
        return '"trusted"' in projects, said

    assert trusts(plain) == (True, []) and watched == []
    _put(plain, ".codex/rules/default.rules", 'prefix_rule(pattern=["git"], decision="allow")\n')
    assert trusts(plain) == (False, []) and len(watched) == 1, "시작하는 것은 없어도 믿으면 허락 목록이 듣는다. 물을 것이 없어 줄도 남기지 않는다"
    assert trusts(app) == (False, [folder_trust.LEFT_OUT["ask"]]) and len(watched) == 2
    _trust(app)
    assert trusts(app) == (True, []) and len(watched) == 2


async def test_the_search_for_codexs_page_ends_with_the_step(fake_terminal, app, monkeypatch):
    """남겨 두면 다음 걸음이 치는 동안에도 Enter 를 누를 수 있다."""
    from backend.executor import sessions

    ended = []

    async def watch(session):
        try:
            await asyncio.Event().wait()
        finally:
            ended.append(session)

    monkeypatch.setattr(sessions, "_open_restricted", watch)
    res = await PtySession(ROWS["codex"]).send(PROMPT, {"id": "n"}, app)
    await asyncio.sleep(0)
    assert res.ok and len(ended) == 1


def test_codexs_own_settings_and_long_notes_reach_the_restricted_window(fake_terminal, app, sealed_home):
    from backend.executor.sessions import NOTES_ROOM

    _put(sealed_home, ".codex/config.toml", 'approval_policy = "never"\n')
    _put(app, "src/AGENTS.md", "x" * NOTES_ROOM)
    argv, _, res, _ = _window(fake_terminal, "codex", app / "src")
    assert res.ok and not any("approval_policy" in value for value in _values(argv, "-c")), "사람이 고른 것이 이긴다"
    assert len(argv[-1]) < 2_000 and argv[-1].index(str(app / "AGENTS.md")) < argv[-1].index(str(app / "src" / "AGENTS.md"))


def test_kimis_own_question_stays_where_trust_would_let_tools_run_unasked(fake_terminal, app):
    plain = app.parent / "plain"
    _put(plain, ".kimi-code/local.toml", '[[permission.rules]]\ndecision = "allow"\npattern = "Bash"\n')
    _, env, res, said = _window(fake_terminal, "kimi", plain)
    assert res.ok and said == [] and "KIMI_CODE_TRUST_WORKSPACE" not in env and env["KIMI_CODE_WATCH"] == "0"


def test_an_agent_inside_wsl_is_one_nabla_has_not_measured(fake_terminal, app, monkeypatch):
    """거기의 판도 홈도 여기서 읽지 못한다."""
    from backend import agent_catalog

    monkeypatch.setattr(agent_catalog, "wsl_argv", lambda manifest, argv: ["wsl.exe", *argv])
    inside = {"manifest": {"engine": {"wsl_distro": "Made-up"}}}
    argv, _, res, _ = _window(fake_terminal, "claude", app, **inside)
    assert argv is None and res.error == folder_trust.NO_WAY
    _trust(app)
    argv, _, res, _ = _window(fake_terminal, "claude", app, **inside)
    assert res.ok and argv[:2] == ["wsl.exe", "claude"]


def test_the_child_session_marker_is_stripped_from_the_pty_env(tmp_path, fake_terminal, monkeypatch):
    """부모 Claude Code 세션의 표지가 있으면 claude 가 transcript 를 안 남긴다 — PTY env 에서는 뺀다(2026-09-07 실측)."""
    from backend import answer_source

    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    sess = PtySession(CLAUDE_ROW, env={"PATH": "x", "CLAUDE_CODE_CHILD_SESSION": "1"})
    _send(sess, tmp_path)
    assert "CLAUDE_CODE_CHILD_SESSION" not in fake_terminal["env"] and fake_terminal["env"]["PATH"] == "x"


def test_the_store_answer_wins_over_the_screen(tmp_path, fake_terminal, monkeypatch):
    from backend import answer_source

    seen = {}

    def read(spec, *, env, home, cwd, since, session=None, run=None, nonce=None):
        seen.update(spec=spec, env=env, cwd=cwd, session=session, nonce=nonce)
        return answer_source.Answer(text="42 — read from the store", kind="claude-jsonl", session=session)

    monkeypatch.setattr(answer_source, "read", read)
    sess = PtySession(CLAUDE_ROW, api_base=None)
    res = _send(sess, tmp_path)
    assert res.ok and res.text == "42 — read from the store" and res.confidence == "exact"
    assert res.answer_source == "claude-jsonl" and res.screen and "42" in res.screen
    assert seen["spec"]["kind"] == "claude-jsonl" and seen["cwd"] == Path(tmp_path) and seen["session"] == sess.store_session
    assert seen["env"]["NABLA_TERMINAL_ID"] == sess._sid, "리더는 TUI 가 받은 env 로 홈을 해소한다"
    # 리더는 이 턴의 표지로 읽는다(V2-E-5) — 띄울 때 argv 로 넘긴 본문 끝에 같은 표지가 있다
    assert seen["nonce"] and answer_source.turn_mark(seen["nonce"]) in fake_terminal["argv"][-1]


def test_a_dialog_on_screen_fails_the_node_instead_of_answering_with_it(tmp_path, fake_terminal, monkeypatch):
    from backend import answer_source

    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    fake_terminal["screen"]["text"] = DIALOG
    res = _send(PtySession(CLAUDE_ROW), tmp_path)
    assert not res.ok and res.error == "Waiting for terminal input." and res.confidence == "none" and res.text == ""
    # 저장소에 답이 있으면 화면에 무엇이 있든 답이다
    monkeypatch.setattr(answer_source, "read",
                        lambda *a, **k: answer_source.Answer(text="done", kind="claude-jsonl"))
    res2 = _send(PtySession(CLAUDE_ROW), tmp_path)
    assert res2.ok and res2.text == "done" and res2.confidence == "exact"


def test_feedback_blocks_stale_exact_answer_until_the_final_empty_stop(tmp_path, fake_terminal, monkeypatch):
    """실제 Claude JSONL 리더로 Stop 이음 전체를 읽고 피드백 뒤의 답을 노드 결과로 낸다."""
    from backend import answer_source
    from backend.terminal import idle
    from backend.terminal.feedback import FeedbackInbox

    inbox = FeedbackInbox()
    inbox.claim("UserPromptSubmit")
    inbox.enqueue("check once more", working=True)
    nonce = "0123456789ab"
    path = tmp_path / "claude.jsonl"
    rows = [
        {"type": "user", "message": {"content": answer_source.with_turn_mark(PROMPT, nonce)}},
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "stale final"}]}},
    ]
    calls = 0

    async def wait(session, **_kw):
        nonlocal calls
        calls += 1
        session.feedback = inbox
        if calls == 2:
            reply = inbox.claim("Stop")
            assert reply["hook_response"]["decision"] == "block"
            assert inbox.acknowledge(reply["delivery_id"])
            rows.extend([
                {"type": "user", "isMeta": True, "message": {"content": "Stop hook feedback: check once more"}},
                {"type": "attachment", "attachment": {"type": "hook_blocking_error"}},
                {"type": "system", "subtype": "stop_hook_summary"},
            ])
        elif calls == 3:
            rows.extend([
                {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
                    {"type": "text", "text": "feedback processed"}]}},
                {"type": "system", "subtype": "stop_hook_summary"},
            ])
            assert inbox.claim("Stop") == {"hook_response": {}}
        assert calls <= 3, "이음 뒤 완료 답을 읽지 못했다"
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        return "idle"

    monkeypatch.setattr(idle, "wait_idle", wait)
    monkeypatch.setattr(answer_source, "new_turn_nonce", lambda: nonce)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 5)
    monkeypatch.setattr(PtySession, "READER_RETRY_S", 0)
    manifest = {"engine": {"answer_source": {"kind": "claude-jsonl", "path": str(path), "token": "argv"}}}
    result = _send(PtySession(CLAUDE_ROW, manifest=manifest), tmp_path)
    assert result.ok and result.text == "feedback processed" and calls == 3
    assert result.answer_source == "claude-jsonl" and result.confidence == "exact"


def test_codex_feedback_after_the_last_tool_does_not_fail_a_completed_answer(tmp_path, fake_terminal, monkeypatch):
    from backend import answer_source
    from backend.terminal import idle
    from backend.terminal.feedback import FeedbackInbox
    from backend.terminal.session import TerminalSession

    inbox = FeedbackInbox(stop_continuations=False)
    inbox.claim("UserPromptSubmit")
    inbox.claim("PostToolUse")
    inbox.enqueue("after the last tool", working=True)

    async def wait(session, **_kw):
        session.feedback = inbox
        TerminalSession.set_turn(session, "stop")
        return "turn"

    monkeypatch.setattr(idle, "wait_idle", wait)
    monkeypatch.setattr(answer_source, "read", lambda *a, **kw: answer_source.Answer(text="finished", kind="codex-rollout"))
    codex = {"id": "codex", "detect": "codex", "launch": ["codex"], "inject": "argv", "yolo": None}
    result = _send(PtySession(codex), tmp_path)
    assert result.ok and result.text == "finished" and result.confidence == "exact"
    assert inbox.pending == 0 and not inbox.awaiting_completion


@pytest.mark.parametrize("acked", [False, True], ids=["still-queued", "acked-without-final-stop"])
@pytest.mark.parametrize("idle_reason", ["idle", "timeout"], ids=["quiet-screen", "polling-screen"])
def test_no_final_stop_is_bounded_even_without_a_node_timeout(tmp_path, fake_terminal, monkeypatch, acked, idle_reason):
    from backend import answer_source
    from backend.executor.adapters.base import FEEDBACK_ERROR, is_no_retry_error
    from backend.terminal import idle
    from backend.terminal.feedback import FeedbackInbox

    nonce = "0123456789ab"
    path = tmp_path / "claude.jsonl"
    rows = [
        {"type": "user", "message": {"content": answer_source.with_turn_mark(PROMPT, nonce)}},
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "stale final"}]}},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    inbox = FeedbackInbox()
    inbox.claim("UserPromptSubmit")
    inbox.enqueue("unconfirmed feedback", working=True)
    if acked:
        reply = inbox.claim("PostToolUse")
        assert inbox.acknowledge(reply["delivery_id"])

    async def wait(session, **_kw):
        session.feedback = inbox
        return idle_reason

    monkeypatch.setattr(idle, "wait_idle", wait)
    monkeypatch.setattr(answer_source, "new_turn_nonce", lambda: nonce)
    manifest = {"engine": {"answer_source": {"kind": "claude-jsonl", "path": str(path), "token": "argv"}}}

    async def send():
        return await asyncio.wait_for(PtySession(CLAUDE_ROW, manifest=manifest).send(
            PROMPT, {"id": "n"}, tmp_path, timeout=None), timeout=10)

    result = asyncio.run(send())
    assert not result.ok and result.text == "" and result.confidence == "none"
    assert result.error.startswith(FEEDBACK_ERROR) and is_no_retry_error(result.error)
    assert inbox.pending == (0 if acked else 1)
    assert not inbox.ready and not inbox.awaiting_completion
    assert inbox.claim("Stop") == {"hook_response": {}}
    assert inbox.enqueue("next input", working=True) is None


@pytest.mark.parametrize("grace,stall_seconds", [(3, 7), (7, 3)], ids=["reader-grace-first", "stall-first"])
def test_feedback_wait_uses_the_shorter_stall_or_reader_grace(tmp_path, fake_terminal, monkeypatch, grace, stall_seconds):
    from types import SimpleNamespace

    from backend import answer_source
    from backend.executor import sessions
    from backend.executor.adapters.base import FEEDBACK_ERROR
    from backend.terminal import idle
    from backend.terminal.feedback import FeedbackInbox

    inbox = FeedbackInbox()
    inbox.claim("UserPromptSubmit")
    inbox.enqueue("still queued", working=True)
    clock, calls = [100.0], []

    async def wait(session, **_kw):
        session.feedback = inbox
        calls.append(clock[0])
        clock[0] += 1
        return "idle"

    monkeypatch.setattr(idle, "wait_idle", wait)
    monkeypatch.setattr(idle, "STALL_MS", stall_seconds * 1000)
    monkeypatch.setattr(sessions, "time", SimpleNamespace(time=sessions.time.time, monotonic=lambda: clock[0]))
    monkeypatch.setattr(answer_source, "read", lambda *_a, **_kw: answer_source.Answer(text="stale", kind="claude-jsonl"))
    monkeypatch.setattr(PtySession, "READER_GRACE_S", grace)
    monkeypatch.setattr(PtySession, "READER_RETRY_S", 0)
    result = _send(PtySession(CLAUDE_ROW), tmp_path)
    assert not result.ok and result.error == FEEDBACK_ERROR
    assert (result.raw_error or "").startswith("pty: feedback delivery unconfirmed")
    assert len(calls) == 4 and inbox.pending == 1


def test_the_reader_gets_a_grace_period_before_the_scrape_fallback(tmp_path, fake_terminal, monkeypatch):
    """훅 없는 벤더는 생각하는 동안 조용하다 — 첫 정적에 저장소가 비어 있어도 유예 안에 답이 생기면 exact 다."""
    from backend import answer_source

    calls = {"n": 0}

    def read(*a, **k):
        calls["n"] += 1
        return None if calls["n"] < 3 else answer_source.Answer(text="late but exact", kind="hermes-export")

    monkeypatch.setattr(answer_source, "read", read)
    monkeypatch.setattr(PtySession, "READER_RETRY_S", 0.01)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 5.0)
    hermes = {"id": "hermes", "detect": "hermes", "launch": ["hermes", "--tui"], "inject": "hermes-query", "yolo": None}
    res = _send(PtySession(hermes), tmp_path)
    assert res.ok and res.text == "late but exact" and res.confidence == "exact" and calls["n"] == 3
    # 유예가 끝나도 저장소가 비어 있으면 스크랩 — 근사임을 숨기지 않는다
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)
    res2 = _send(PtySession(hermes), tmp_path)
    assert res2.ok and res2.confidence == "high" and res2.answer_source is None


def test_a_ticking_tui_is_read_from_the_store_without_ever_going_quiet(tmp_path, fake_terminal, monkeypatch):
    """상태줄 시계가 매초 그리는 TUI 는 한 번도 조용해지지 않는다(hermes, 2026-09-07 실측) — 리더는 정적을 안 기다린다."""
    from backend import answer_source
    from backend.terminal import idle

    ticks = {"n": 0}

    async def never_quiet(session, **kw):
        ticks["n"] += 1
        return "timeout"                     # 조각마다 "아직 시끄럽다"

    monkeypatch.setattr(idle, "wait_idle", never_quiet)
    reads = {"n": 0}

    def read(*a, **k):
        reads["n"] += 1
        return None if reads["n"] < 3 else answer_source.Answer(text="from the store", kind="claude-jsonl")

    monkeypatch.setattr(answer_source, "read", read)
    monkeypatch.setattr(PtySession, "READER_POLL_S", 0.01)
    res = asyncio.run(PtySession(CLAUDE_ROW).send(PROMPT, {"id": "n"}, tmp_path, timeout=30))
    assert res.ok and res.text == "from the store" and res.confidence == "exact" and reads["n"] == 3 and ticks["n"] == 3
    # 리더가 없으면(agy) 조각 없이 노드 timeout 까지 한 번에 기다린다 — 옛 동작
    res2 = asyncio.run(PtySession(AGY_ROW).send(PROMPT, {"id": "n"}, tmp_path, timeout=0.05))
    assert not res2.ok and res2.error == "timeout"


def test_an_in_progress_store_keeps_the_pty_waiting_past_a_premature_stop_hook(tmp_path, fake_terminal, monkeypatch):
    """실팀 4회차 — codex 의 notify 가 첫 assistant 메시지 뒤에 `stop` 을 보냈다. 저장소가 "도는 중" 이면 유예와 무관하게
    기다린다 — 정적·훅은 추정이고 저장소의 상태는 사실이다."""
    from backend import answer_source
    from backend.terminal import idle

    async def hook_said_stop(session, **kw):
        return "turn"

    monkeypatch.setattr(idle, "wait_idle", hook_said_stop)
    reads = {"n": 0}

    def read(*a, **k):
        reads["n"] += 1
        if reads["n"] < 4:
            return answer_source.Answer(text="", kind="codex-rollout", state=answer_source.IN_PROGRESS)
        return answer_source.Answer(text="3 passed", kind="codex-rollout")

    monkeypatch.setattr(answer_source, "read", read)
    monkeypatch.setattr(PtySession, "READER_RETRY_S", 0.01)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)      # 유예 0 이어도 "도는 중" 은 기다린다
    codex = {"id": "codex", "detect": "codex", "launch": ["codex"], "inject": "argv", "yolo": None}
    res = asyncio.run(PtySession(codex).send(PROMPT, {"id": "n"}, tmp_path, timeout=30))
    assert res.ok and res.text == "3 passed" and res.confidence == "exact" and reads["n"] == 4


def test_a_vendor_error_in_the_store_fails_the_node_with_its_own_words(tmp_path, fake_terminal, monkeypatch):
    from backend import answer_source

    monkeypatch.setattr(answer_source, "read", lambda *a, **k: answer_source.Answer(
        text="", kind="claude-jsonl", state=answer_source.ERROR, error="authentication_failed: Login expired · Please run /login"))
    res = _send(PtySession(CLAUDE_ROW), tmp_path)
    assert not res.ok and res.error == "The agent authentication failed. Sign in and try again."
    assert res.raw_error == "claude-jsonl: authentication_failed: Login expired · Please run /login"
    assert res.failure_class == "auth" and res.text == "" and res.confidence == "none" and res.answer_source == "claude-jsonl"


# ── S10 build-canvas — mock 인스턴스는 터미널을 안 띄운다 ────────────────────────────────
def test_the_mock_adapter_never_opens_a_terminal(tmp_path, monkeypatch):
    """S9 뒤 데스크탑 노드의 기본이 pty 라 `NABLA_MOCK=1` 인스턴스가 실 TUI 를 띄우려 든다 — Playwright 가 Run 을 누르는 자리다.
    mock 이면 전송로와 무관하게 headless 로 돌고 기록에도 `transport: pty` 가 안 실린다."""
    opened = []
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: _ROW)
    monkeypatch.setattr(team_runner, "PtySession", lambda *a, **k: opened.append(1) or FakePty(*a, **k))
    s = team([node("tui", transport="pty", harness_mode="inherit")], [], "tui")
    out = asyncio.run(make_runner(s, tmp_path, mock_headless=True).run())
    assert out["status"] == "completed" and not opened
    assert "transport" not in out["node_executions"][0]
    # 플래그를 안 주면 `NABLA_MOCK` 환경변수가 정한다 — 없으면 종전대로 PtySession
    monkeypatch.delenv("NABLA_MOCK", raising=False)
    asyncio.run(make_runner(s, tmp_path / "b").run())
    assert opened, "mock 플래그도 환경변수도 없으면 pty 노드는 PtySession 이다"


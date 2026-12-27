"""로그인 터미널 경계(D474). 실제 CLI·자격·터미널은 열지 않고 argv·cwd·env 와 PTY 세션을 여는 방식을 확인한다.

이전 판(PR #62, 7c62d879)은 별도 호스트 콘솔에 띄우고 표준 입출력을 연결하지 않는다는 것을 잠갔다. 그 전송 경계는 D474 가 바꿨다 —
고정 argv·계정 프로필·manifest 무시는 그대로 잠그고, 새 경계(`terminal.session.open_session` 을 지나는 `login` 세션, 셸 없음, 디버그 로그 거부)를 더한다.
"""
import asyncio
import json
import logging
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from backend import agent_login, agent_logout, harness_capabilities
from backend.agent_installers import LOGIN_COMMANDS, LOGOUT_COMMANDS
from backend.terminal import session as term


@pytest.fixture
def login_world(monkeypatch):
    from backend import roster
    from backend.executor.adapters import cli_common

    opened = []
    monkeypatch.setattr(agent_login, "WINDOWS", True)
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry, cmd: {"id": doc["family"]})
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: f"C:/official/{cmd}.exe")
    monkeypatch.setattr(cli_common, "clean_env", lambda: {"PATH": "test-path"})
    monkeypatch.setattr(agent_login, "frame_logging_on", lambda: False)
    monkeypatch.setattr(term.registry, "close_login", lambda agent_id: 0)
    monkeypatch.setattr(term, "open_session", lambda argv, **kwargs: opened.append((argv, kwargs)) or object())
    return opened


def _registered_plan(monkeypatch, doc):
    from backend import roster

    monkeypatch.setattr(roster, "get_agent", lambda agent_id: doc if agent_id == doc["id"] else None)
    return agent_login.plan(doc)


@pytest.mark.parametrize("family", LOGIN_COMMANDS)
def test_plan_uses_catalog_argv_and_ignores_the_manifest(login_world, family):
    plan = agent_login.plan({"id": "custom", "family": family, "runtime": "cli",
                             "engine": {"command": "evil & other-command", "args": ["--malicious"]}})
    assert list(plan.argv) == [f"C:/official/{LOGIN_COMMANDS[family][0][0]}.exe", *LOGIN_COMMANDS[family][0][1:]]
    assert plan.cwd == Path.home()
    quiet = {"antigravity": {"AGY_CLI_DISABLE_AUTO_UPDATE": "true"}, "grok": {"GROK_DISABLE_AUTOUPDATER": "1", "GROK_REMOTE_CONTROL": "0"}}
    assert plan.env == {"PATH": "test-path", **quiet.get(family, {})}
    assert plan.vendor == family and plan.agent_id == "custom"
    assert login_world == []                       # 계획을 세우는 것만으로는 아무것도 열리지 않는다


@pytest.mark.parametrize("family", LOGIN_COMMANDS)
def test_start_opens_a_login_pty_session_with_the_planned_argv(login_world, family, monkeypatch):
    plan = _registered_plan(monkeypatch, {"id": "custom", "family": family, "runtime": "cli", "name": "Custom CLI"})
    agent_login.start(plan, cols=90, rows=30)
    (argv, kwargs), = login_world
    assert argv == list(plan.argv)
    # 로그인 카드(D640) - 세션마다 새 감시자 하나와 카드의 모양(벤더 표의 사실)을 받는다
    watch = kwargs.pop("login_watch")
    assert isinstance(watch, agent_login.PromptWatcher) and watch.vendor == family and watch.prompt is None
    assert kwargs.pop("sign_in") == agent_login.sign_in_kind(family) == plan.sign_in
    assert callable(kwargs.pop("on_login_finished"))
    # 로그인 표지는 에이전트 id 이고 `agent_id` 는 비워 둔다 — 화면이 agent_id 로 세션을 폴백 매칭해 노드의 터미널에 붙지 않게.
    assert kwargs == {"cwd": Path.home(), "env": dict(plan.env), "label": "Sign in · Custom CLI",
                      "cols": 90, "rows": 30, "login": "custom"}
    assert "agent_id" not in kwargs and "shell" not in kwargs


def test_each_login_session_gets_its_own_watcher(login_world, monkeypatch):
    """앞 세션이 찾은 주소 · 코드가 뒤 세션(같은 에이전트의 Retry · 다른 에이전트)의 카드에 넘어가지 않는다."""
    plan = _registered_plan(monkeypatch, {"id": "custom", "family": "kimi", "runtime": "cli"})
    agent_login.start(plan)
    agent_login.start(plan)
    first, second = (kwargs["login_watch"] for _, kwargs in login_world)
    assert first is not second
    first.feed("open https://www.kimi.ai/code/authorize_device?user_code=ABCD-EFGH and enter code: ABCD-EFGH\r\n")
    assert first.prompt and second.prompt is None


def test_plan_re_reads_the_saved_path_before_it_looks_for_the_cli(login_world, monkeypatch):
    """앱을 켠 채 깐 CLI 도 로그인 창이 찾는다 - 연결의 셸 · 셸 모드와 같은 순서(PATH 다시 읽기 → 찾기, D640)."""
    calls = []
    monkeypatch.setattr(agent_login.hostpath, "refresh_path", lambda: calls.append("refresh") or {"changed": False, "added": 0})
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: calls.append("which") or f"C:/official/{cmd}.exe")
    agent_login.plan({"id": "custom", "family": "claude", "runtime": "cli"})
    assert calls == ["refresh", "which"]


def test_start_defaults_to_the_terminal_default_size(login_world, monkeypatch):
    plan = _registered_plan(monkeypatch, {"id": "custom", "family": "claude", "runtime": "cli"})
    agent_login.start(plan)
    assert (login_world[0][1]["cols"], login_world[0][1]["rows"]) == (term.DEFAULT_COLS, term.DEFAULT_ROWS)


@pytest.mark.parametrize("family, env_name", [("claude", "CLAUDE_CONFIG_DIR"), ("codex", "CODEX_HOME"),
                                             ("hermes", "HERMES_HOME"), ("kimi", "KIMI_CODE_HOME")])
def test_login_preserves_only_selected_profile_env(login_world, tmp_path, family, env_name):
    profile = str(tmp_path / "profile with spaces & punctuation")
    plan = agent_login.plan({"id": "custom", "family": family, "runtime": "cli",
                             "engine": {"env": {env_name: profile, "NABLA_API_TOKEN": "do-not-forward",
                                                "SOME_API_KEY": "do-not-forward"}}})
    assert plan.env == {"PATH": "test-path", env_name: profile}


def test_account_metadata_selects_profile(login_world, tmp_path):
    profile = str(tmp_path / "account")
    plan = agent_login.plan({"id": "custom", "family": "codex", "runtime": "cli", "engine": {},
                             "account": {"vendor": "codex", "label": "Test", "config_dir": profile,
                                         "credentials_ref": str(tmp_path / "account" / "auth.json")}})
    assert plan.env["CODEX_HOME"] == profile


# droid 는 로그인 하위 명령이 없다(공식 문서는 TUI 안의 `/login` 만 적는다 — 2026-10-29). devin 은 D519 부터 공식 `devin auth login` 이 있다(아래)
@pytest.mark.parametrize("patch", [{"runtime": "openai_compat"}, {"family": "droid"},
                                   {"engine": {"wsl_distro": "Ubuntu"}}])
def test_unsupported_agents_never_plan_or_spawn(login_world, patch):
    with pytest.raises(ValueError, match="No documented"):
        agent_login.plan({"id": "custom", "family": "claude", "runtime": "cli", **patch})
    assert login_world == []


def test_devin_signs_in_with_its_documented_auth_login_subcommand(login_world):
    """D519 — Devin 의 공식 로그인은 `devin auth login`(docs.devin.ai/cli/reference/commands, 2026-10-29). 브라우저 흐름이라
    수동 토큰 붙여넣기 플래그(`--force-manual-token-flow`)는 싣지 않는다."""
    assert LOGIN_COMMANDS["devin"][0] == ("devin", "auth", "login")
    plan = agent_login.plan({"id": "devin", "family": "devin", "runtime": "cli", "name": "Devin"})
    assert list(plan.argv) == ["C:/official/devin.exe", "auth", "login"] and plan.vendor == "devin"
    assert login_world == []


def test_non_windows_keeps_returning_the_existing_error(login_world, monkeypatch):
    monkeypatch.setattr(agent_login, "WINDOWS", False)
    with pytest.raises(ValueError, match="No documented"):
        agent_login.plan({"id": "custom", "family": "claude", "runtime": "cli"})
    assert login_world == []


def test_unknown_cmd_shim_uses_only_fixed_catalog_text(login_world, monkeypatch, tmp_path):
    monkeypatch.setenv("SystemRoot", str(tmp_path / "windows"))
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: "C:/untrusted & path/custom.cmd")
    monkeypatch.setattr(agent_login._winexec, "unwrap", lambda argv: None)
    plan = agent_login.plan({"id": "custom", "family": "claude", "runtime": "cli",
                             "engine": {"command": "evil & command", "args": ["ignored"]}})
    system = tmp_path / "windows" / "System32"
    # `/c` — 명령이 끝나면 셸도 끝나야 세션이 끝났다고 말한다. 별도 콘솔 판의 `/k` 는 창을 남기려던 것이다.
    assert list(plan.argv) == [str(system / "cmd.exe"), "/d", "/v:off", "/c", "claude auth login"]
    assert plan.cwd == system


def test_opencode_2_signs_in_with_a_server_of_its_own(login_world, monkeypatch, tmp_path):
    """2.x 는 로그인도 계정의 배경 서버에 맡긴다. Nabla 의 환경(키가 없다)으로 그 서버를 띄우지 않게 이 명령만의 서버로 열고, 펴지 못하는 shim 의 길도 같은 문장이다."""
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    doc = {"id": "opencode", "family": "opencode", "runtime": "cli"}
    plan = agent_login.plan(doc)
    assert list(plan.argv) == ["C:/official/opencode.exe", "auth", "login", "--standalone"]
    assert json.loads(plan.env["OPENCODE_CONFIG_CONTENT"]) == {"automations": False}, "로그인하는 사이에 사람이 예약한 일을 시작하지 않는다"
    monkeypatch.setenv("SystemRoot", str(tmp_path / "windows"))
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: "C:/untrusted & path/opencode.cmd")
    monkeypatch.setattr(agent_login._winexec, "unwrap", lambda argv: None)
    assert agent_login.plan(doc).argv[1:] == ("/d", "/v:off", "/c", "opencode auth login --standalone")


def test_known_cmd_shim_runs_direct_executable(login_world, monkeypatch):
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: "C:/official/codex.cmd")
    monkeypatch.setattr(agent_login._winexec, "unwrap", lambda argv: ["C:/official/node.exe", "codex.js", *argv[1:]])
    plan = agent_login.plan({"id": "custom", "family": "codex", "runtime": "cli"})
    assert list(plan.argv) == ["C:/official/node.exe", "codex.js", "login"]


def test_missing_cli_asks_to_install_it_first(login_world, monkeypatch):
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: None)
    with pytest.raises(ValueError, match="Install this agent's official CLI"):
        agent_login.plan({"id": "custom", "family": "claude", "runtime": "cli"})


@pytest.mark.parametrize("profile", ["relative", "C:/profile\nother", r"\\remote\share\profile"])
def test_invalid_profile_never_plans_or_spawns(login_world, profile):
    with pytest.raises(ValueError):
        agent_login.plan({"id": "custom", "family": "claude", "runtime": "cli",
                          "engine": {"env": {"CLAUDE_CONFIG_DIR": profile}}})
    assert login_world == []


def test_start_refuses_while_the_server_logs_websocket_frames(login_world, monkeypatch):
    """`uvicorn.error` 가 DEBUG 이하면 WS 라이브러리가 프레임(키 입력)을 로그에 남긴다 — 그때는 로그인을 열지 않는다."""
    plan = agent_login.plan({"id": "custom", "family": "claude", "runtime": "cli"})
    monkeypatch.setattr(agent_login, "frame_logging_on", lambda: True)
    with pytest.raises(ValueError, match="debug level"):
        agent_login.start(plan)
    assert login_world == []


def test_frame_logging_follows_the_uvicorn_error_logger_level():
    log = logging.getLogger("uvicorn.error")
    before = log.level
    try:
        log.setLevel(logging.INFO)
        assert agent_login.frame_logging_on() is False
        log.setLevel(logging.DEBUG)
        assert agent_login.frame_logging_on() is True
        log.setLevel(5)                             # uvicorn 의 trace
        assert agent_login.frame_logging_on() is True
    finally:
        log.setLevel(before)


def test_login_is_a_pty_session_not_a_subprocess_or_a_console():
    """전송 경계의 회귀 가드 — 이 모듈이 프로세스를 직접 띄우거나 새 콘솔을 만들면 입출력이 서버 밖으로 나간다."""
    src = Path(agent_login.__file__).read_text(encoding="utf-8")
    for needle in ("subprocess", "Popen", "CREATE_NEW_CONSOLE", "creationflags", "os.system", "shell=True"):
        assert needle not in src, needle
    assert "open_session" in src


def test_agent_login_does_not_import_roster_api():
    from backend import roster, roster_api

    src = Path(agent_login.__file__).read_text(encoding="utf-8")
    assert "roster_api" not in src
    assert roster_api._model_entry is roster.model_entry
    assert roster_api.command_of is roster.command_of
    assert roster_api._harness_row is roster.harness_row
    assert roster_api.harness_of is roster.harness_of
    assert roster_api.with_harness is roster.with_harness


# ── 닫힌 로그인 세션은 화면 조각을 다시 받지 않는다 · 일괄 닫기의 범위 ─────────────────────────────
class _FakePty:
    """읽기 스레드 없는 가짜 PTY - 닫기 · 링버퍼 규칙만 결정적으로 잰다(진짜 자식도 셸도 띄우지 않는다)."""

    def __init__(self):
        self.running = True
        self.written = []

    def isalive(self):
        return self.running

    def write(self, data):
        self.written.append(data)

    def terminate(self, force=False):
        self.running = False


def _fake_session(tmp_path, *, login, loop=None):
    s = term.TerminalSession([sys.executable], cwd=tmp_path, env={}, login=login, loop=loop)
    s._pty = _FakePty()
    return s


def test_output_queued_before_a_login_closed_cannot_refill_its_buffer(tmp_path):
    """읽기 스레드가 `call_soon_threadsafe` 로 예약해 둔 콜백은 `close()` 가 링버퍼를 비운 **뒤에** 돈다 - 닫힌 로그인 세션은 그 조각을 받지 않는다(리뷰 P1)."""
    async def go():
        s = _fake_session(tmp_path, login="fake-agent", loop=asyncio.get_running_loop())
        s._emit("prompt> ")
        q = s.subscribe()
        s._deliver(s._emit, "synthetic echoed input")      # 예약만 된다 - 이 코루틴이 양보하기 전에는 돌지 않는다
        s.close(wait=True)
        assert s.buffer() == ""                             # 닫는 순간 비었다
        await asyncio.sleep(0)                              # 이제 예약된 콜백이 돈다
        assert s.buffer() == ""                             # ... 그래도 다시 차지 않는다
        assert q.empty()                                    # 닫힌 세션은 뷰어에게도 더 내보내지 않는다
        s._emit("direct call after close")                  # 닫힌 뒤 직접 불려도 마찬가지다
        assert s.buffer() == ""
    asyncio.run(go())


def test_an_ordinary_terminal_still_takes_its_last_chunk_after_close(tmp_path):
    """막는 것은 로그인 세션뿐이다 - 일반 터미널은 닫혀도 마지막 조각을 받는 종전 그대로다(링버퍼를 안 비우므로 되감기에 쓰인다)."""
    async def go():
        s = _fake_session(tmp_path, login=None, loop=asyncio.get_running_loop())
        s._deliver(s._emit, "last words")
        s.close(wait=True)
        await asyncio.sleep(0)
        assert s.buffer() == "last words"
    asyncio.run(go())


def test_concurrent_emits_and_close_leave_no_login_pieces_behind(tmp_path):
    """닫힘 표지 · 비우기와 `_emit` 의 검사 · 추가가 같은 락 안이라, 닫는 순간에 다른 스레드가 방출 중이어도 끝에는 아무것도 남지 않는다."""
    for _ in range(40):
        s = _fake_session(tmp_path, login="fake-agent")
        stop = threading.Event()

        def spam():
            while not stop.is_set():
                s._emit("x" * 64)

        threads = [threading.Thread(target=spam) for _ in range(3)]
        for t in threads:
            t.start()
        time.sleep(0.002)
        s.close(wait=True)
        time.sleep(0.002)                                   # 닫힌 뒤에도 방출은 계속된다
        stop.set()
        for t in threads:
            t.join()
        assert s.buffer() == ""
        assert s._buf_chars == 0


def test_close_all_can_leave_login_sessions_out(tmp_path):
    """기본은 로그인 세션까지 전부다(서버 종료 정리가 이 길로 PTY 를 남기지 않는다) - 라우트는 로컬 UI 가 아닌 호출자에게 `include_login=False` 를 넘긴다."""
    reg = term._Registry()
    plain = reg.add(_fake_session(tmp_path, login=None))
    login = reg.add(_fake_session(tmp_path, login="fake-agent"))
    assert reg.close_all(include_login=False) == 1
    assert plain._closed and not login._closed and reg.get(login.id) is login
    assert reg.close_all(agent_id="fake-agent", include_login=True) == 0     # 로그인 세션은 agent_id 가 비어 에이전트 단위 회수가 모른다
    assert reg.close_all() == 1
    assert login._closed and reg.get(login.id) is None


# ── 로그인 카드(D640): 승인 페이지 허용 목록 · 화면 조각에서 찾기 · 세션 메모리 ────────────────────────────
# 주소 · 코드는 꾸민 값이다(실제 벤더 출력의 질의 값은 시험에 옮기지 않는다) - 모양만 이 PC 의 실측(2026-11-13)과 같다.
from backend.agent_installers import LOGIN_FLOWS  # noqa: E402

CLAUDE_URL = ("https://claude.com/cai/oauth/authorize?code=true&client_id=SYNTHETIC-CLIENT&response_type=code"
              "&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback&scope=user%3Ainference"
              "&code_challenge=SYNTHETIC-CHALLENGE&code_challenge_method=S256&state=SYNTHETIC-STATE")
CODEX_URL = ("https://auth.openai.com/oauth/authorize?response_type=code&client_id=SYNTHETIC-CLIENT"
             "&redirect_uri=http%3A%2F%2F127.0.0.1%3A1455%2Fauth%2Fcallback&state=SYNTHETIC-STATE")
KIMI_URL = "https://www.kimi.ai/code/authorize_device?user_code=WXYZ-2468"
GROK_URL = "https://accounts.x.ai/oauth2/device?user_code=WXYZ-2468"
AGY_URL = ("https://accounts.google.com/o/oauth2/auth?access_type=offline&client_id=SYNTHETIC-CLIENT&code_challenge=SYNTHETIC-CHALLENGE"
           "&code_challenge_method=S256&prompt=consent&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback&response_type=code"
           "&scope=SYNTHETIC-SCOPE&state=SYNTHETIC-STATE")


@pytest.mark.parametrize("vendor, url", [
    ("claude", CLAUDE_URL), ("claude", "https://claude.ai/oauth/authorize?state=x"), ("codex", CODEX_URL),
    ("kimi", KIMI_URL), ("kimi", "https://www.kimi.com/code/authorize_device?user_code=WXYZ-2468"),
    ("codex", "https://auth.openai.com:443/oauth/authorize?state=x"), ("copilot", "https://github.com/login/device"),
    ("claude", "HTTPS://Claude.COM/cai/oauth/authorize?state=x"),             # 스킴 · 호스트는 대소문자를 가리지 않는다(경로는 가린다)
    ("grok", "https://auth.x.ai/oauth2/authorize?state=synthetic"), ("grok", GROK_URL), ("antigravity", AGY_URL),
    ("cursor", "https://cursor.com/loginDeepControl?challenge=synthetic&mode=login"),
])
def test_only_the_vendors_own_sign_in_page_passes(vendor, url):
    assert agent_login.sign_in_page(vendor, url) == url


@pytest.mark.parametrize("vendor, url", [
    ("claude", CODEX_URL),                                                    # 다른 벤더의 페이지
    ("claude", CLAUDE_URL.replace("https://", "http://")),                    # https 만
    ("claude", CLAUDE_URL.replace("claude.com", "claude.com.evil.example")),  # 접미사 속임
    ("claude", CLAUDE_URL.replace("claude.com", "evilclaude.com")),
    ("claude", CLAUDE_URL.replace("claude.com", "login.claude.com")),         # 하위 도메인도 아니다 - 정확한 호스트만
    ("claude", CLAUDE_URL.replace("claude.com", "claude.com.")),              # 끝의 점
    ("claude", CLAUDE_URL.replace("claude.com", "CLAUDE.com:8443")),          # 다른 포트
    ("claude", CLAUDE_URL.replace("https://", "https://user:pw@")),           # 사용자 정보
    ("claude", CLAUDE_URL.replace("https://", "https://claude.com@")),
    ("claude", "https://claude.com/cai/oauth/authorize/../../logout"),        # 경로가 다르다
    ("claude", "https://claude.com/docs?state=x"),
    ("claude", CLAUDE_URL + "#fragment"),
    ("claude", CLAUDE_URL.replace("state=", "st\x07ate=")),                    # 제어 문자
    ("claude", CLAUDE_URL.replace("state=", "st\\ate=")),
    ("claude", "https://claude.com/cai/oauth/authorize?x=" + "a" * 5000),     # 너무 길다
    ("claude", "https://cláude.com/cai/oauth/authorize"),                      # ASCII 가 아닌 호스트
    ("claude", "https://ｃlaude.com/cai/oauth/authorize"),                 # 전각 글자 - 파서는 ASCII 로 접어 읽는다
    ("claude", CLAUDE_URL.replace("state=", "stéate=")),                  # ASCII 가 아닌 질의
    ("claude", CLAUDE_URL.replace("claude.com", "claude%2Ecom")),              # 인코딩된 호스트 - 파서는 풀어 읽는다
    ("claude", CLAUDE_URL.replace("claude.com", "claude.com:")),               # 빈 포트
    ("claude", CLAUDE_URL.replace("claude.com", "claude.com:0443")),
    ("claude", "https://claude.com/cai/x/../oauth/authorize"),                 # 점 조각 - 파서는 접어 읽는다
    ("claude", "https://claude.com/cai/./oauth/authorize"),
    ("claude", "https://claude.com/cai/oauth/authorize/"),
    ("claude", "https://claude.com/CAI/oauth/authorize"),                     # 경로는 대소문자를 가린다
    ("claude", "https://claude.com?/cai/oauth/authorize"),
    ("claude", CLAUDE_URL + "#"),                                             # 빈 조각도
    ("claude", "https:\\\\claude.com/cai/oauth/authorize"),
    ("claude", "https:/claude.com/cai/oauth/authorize"),
    ("claude", "javascript:alert(1)//https://claude.com/cai/oauth/authorize"),
    ("cursor", "https://cursor.com/login"),
    ("devin", "https://app.devin.ai/login"),                                  # 페이지를 확인하지 못한 CLI - 아무것도 넘기지 않는다
    ("hermes", CLAUDE_URL), ("unknown", CLAUDE_URL), ("claude", None), ("claude", ""),
    ("antigravity", AGY_URL.replace("/o/oauth2/auth", "/o/oauth2/v2/auth")), ("antigravity", "https://accounts.google.com/Logout"),
])
def test_anything_else_the_cli_prints_is_dropped(vendor, url):
    assert agent_login.sign_in_page(vendor, url) is None


def test_the_flow_table_only_names_login_commands_and_plain_https_pages():
    for vendor, flow in LOGIN_FLOWS.items():
        assert vendor in LOGIN_COMMANDS, vendor
        assert set(flow) <= {"pages", "code", "paste", "menu", "choose", "rejected"}, vendor
        for host, path in flow.get("pages") or ():
            assert host == host.lower() and host.isascii() and "/" not in host and ":" not in host, host
            assert path.startswith("/") and "?" not in path and "#" not in path, path
        assert not (flow.get("pages") and flow.get("menu")), vendor
    kinds = {vendor: agent_login.sign_in_kind(vendor)["kind"] for vendor in LOGIN_COMMANDS}
    assert kinds["claude"] == kinds["codex"] == kinds["kimi"] == kinds["grok"] == kinds["cursor"] == kinds["antigravity"] == "page"
    assert kinds["hermes"] == kinds["opencode"] == "menu"
    assert kinds["devin"] == "terminal"


def _feed(watcher, *chunks):
    return [watcher.feed(chunk) for chunk in chunks]


def test_claude_s_page_and_its_paste_prompt_are_found_across_chunks_and_colours():
    w = agent_login.PromptWatcher("claude")
    half = len(CLAUDE_URL) // 2
    out = _feed(w, "\x1b[?25lOpening browser to sign in…\r\nIf the browser didn't open, visit: \x1b[4m",
                CLAUDE_URL[:half],                                     # 주소가 조각 둘로 갈렸다 - 아직 넘기지 않는다
                CLAUDE_URL[half:] + "\x1b[24m\r\n",
                "\x1b[2K\x1b[1G\x1b[1mPaste code here if prompted >\x1b[22m ")
    assert out[0] is None and out[1] is None
    assert out[2] == {"url": CLAUDE_URL, "code": None, "paste": False}
    assert out[3] == {"url": CLAUDE_URL, "code": None, "paste": True}
    assert w.prompt == out[3]
    assert w.feed("more output\r\n") is None

    # claude 2.1.353 의 짧은 물음(`Paste code here > `, `if prompted` 없음)도 받는다
    short = agent_login.PromptWatcher("claude")
    assert short.feed(f"If the browser didn't open, visit:\r\n{CLAUDE_URL}\r\nPaste code here > ") == {
        "url": CLAUDE_URL, "code": None, "paste": True,
    }


# agy 1.5.21 · 1.6.1 의 로그인 화면(실측 - 값은 꾸민 것이다). 1.6.1 은 메뉴가 `Continue with Google` 로 바뀌었고 공식 `agy login --no-browser` 가 생겼다.
AGY_MENU = "\x1b[1mSelect login method:\x1b[m\r\n\x1b[36m > 1. Google OAuth\x1b[m\n\x1b[4G2. Use a Google Cloud project\r\n"
AGY_MENU_16 = "\x1b[1mSelect login method:\x1b[m\r\n\x1b[36m > 1. Continue with Google\x1b[m\r\n   2. Use enterprise SSO\r\n"


def _agy_page(url=AGY_URL, width=96):
    rows = [url[i:i + width] for i in range(0, len(url), width)]
    return ("\x1b[2K\r\x1b[3A Signing in...\r\nYour browser should open automatically. If not:\r\n"
            + "".join(f"\x1b]8;id=synthetic;{url}\x07{row}\x1b[m\x1b]8;;\x07\r\n" for row in rows))


@pytest.mark.parametrize("menu", [AGY_MENU, AGY_MENU_16], ids=["v1.5", "v1.6"])
def test_antigravity_picks_its_google_sign_in_once_and_takes_a_code(menu):
    w = agent_login.PromptWatcher("antigravity", cols=100)
    assert _feed(w, "\x1b[2J\x1b[H", menu[:40]) == [None, None] and w.take_keys() == ""
    assert w.feed(menu[40:]) is None
    assert w.take_keys() == "\r"
    assert w.feed(menu) is None and w.take_keys() == ""
    page = _agy_page()
    cut = page.index("SYNTHETIC-SCOPE")
    assert _feed(w, page[:cut], page[cut:]) == [None, {"url": AGY_URL, "code": None, "paste": True}]
    assert w.take_keys() == ""


def test_antigravity_login_no_browser_extracts_folded_url_and_reports_rejection():
    rows = _rows(f"  {AGY_URL}", 80)
    w = agent_login.PromptWatcher("antigravity", cols=80)
    got = w.feed("Open this URL in a browser to sign in with Google:\r\n\n" + "\r\n".join(rows)
                 + "\r\n\nPaste the authorization code (or full callback URL) and press Enter:\r\n")
    assert got == {"url": AGY_URL, "code": None, "paste": True}
    assert w.take_keys() == ""
    refused = w.feed('Error: token exchange failed: oauth2: "invalid_grant" "Malformed auth code."\r\n')
    assert refused == {"url": AGY_URL, "code": None, "paste": True, "rejected": True}


def test_a_login_that_asks_nothing_first_gets_no_keys():
    for vendor, url in (("claude", CLAUDE_URL), ("codex", CODEX_URL), ("kimi", KIMI_URL)):
        w = agent_login.PromptWatcher(vendor)
        w.feed(AGY_MENU + f"visit: {url}\r\n")
        assert w.take_keys() == "", vendor


@pytest.mark.parametrize("vendor, screen, refusal", [
    ("antigravity", _agy_page(), ("\x1b[31mGot an er", "ror:\x1b[m token exchange failed\r\nPress any key to go back.")),
    *[("claude", f"visit: {CLAUDE_URL}\r\nPaste code here if prompted > ", (f"\r\n{said[:15]}", f"{said[15:]}\r\nPaste code here if prompted > "))
      for said in ("That doesn't look like the full code. Copy all of it.", "That's a web address, not the code.",
                   "That address only works in a browser on this machine.", "That looks like a verification code.")],
], ids=["antigravity", "claude-part-of-a-code", "claude-web-address", "claude-local-address", "claude-verification-code"])
def test_a_rejected_code_reaches_the_card_while_the_cli_keeps_running(vendor, screen, refusal):
    w = agent_login.PromptWatcher(vendor)
    asked = w.feed(screen)
    assert asked["paste"] is True and "rejected" not in asked
    assert _feed(w, "SYNTHETIC-PASTED-CODE", *refusal) == [None, None, {**asked, "rejected": True}]
    assert w.feed("more output\r\n") is None and w._tail == ""


def test_codex_skips_the_local_callback_and_takes_the_sign_in_page():
    w = agent_login.PromptWatcher("codex")
    got = w.feed("Starting local login server on http://localhost:1455.\r\nIf your browser did not open, navigate to this URL to "
                 f"authenticate:\r\n\n{CODEX_URL}\r\n\nOn a remote or headless machine? Use `codex login --device-auth` instead.\r\n")
    assert got == {"url": CODEX_URL, "code": None, "paste": False}


def test_kimi_s_device_code_is_found_and_the_first_page_sticks():
    w = agent_login.PromptWatcher("kimi")
    first = w.feed(f"\r\nOpening browser for Kimi device login: {KIMI_URL}\r\n")
    assert first == {"url": KIMI_URL, "code": None, "paste": False}
    later = w.feed("If the browser did not open, paste the URL above and enter code: WXYZ-2468\r\n"
                   "https://www.kimi.com/code/authorize_device?user_code=OTHR-0000\r\n")
    assert later == {"url": KIMI_URL, "code": "WXYZ-2468", "paste": False}   # 뒤에 찍힌 다른 주소가 바꾸지 못한다


def test_grok_s_device_code_stands_on_the_line_after_its_prompt():
    w = agent_login.PromptWatcher("grok")
    assert w.feed(f"To sign in, open this URL in your browser:\r\n\n  {GROK_URL}\r\n") == {"url": GROK_URL, "code": None, "paste": False}
    assert w.feed("\nConfirm this code in your browser:\r\n\n  WXYZ-2468\r\n") == {"url": GROK_URL, "code": "WXYZ-2468", "paste": False}


def test_the_first_page_sticks_even_after_it_scrolls_out_of_the_watch_window():
    """뒤에 찍힌 다른 허용 주소는 앞 주소가 감시 창(`WATCH_CHARS`) 밖으로 밀려난 뒤에도 바꾸지 못한다 - 창을 다시 훑어 첫 주소를 찾는 것만으로는 이 규칙이 아니다."""
    w = agent_login.PromptWatcher("claude")
    assert w.feed(f"visit: {CLAUDE_URL}\r\n") == {"url": CLAUDE_URL, "code": None, "paste": False}
    other = "https://claude.ai/oauth/authorize?state=SYNTHETIC-OTHER"
    got = w.feed("x" * (agent_login.WATCH_CHARS + 100) + f"\r\nvisit: {other}\r\nPaste code here if prompted > ")
    assert got == {"url": CLAUDE_URL, "code": None, "paste": True}


def test_a_cursor_move_right_after_the_page_does_not_glue_the_next_words_on():
    w = agent_login.PromptWatcher("codex")
    got = w.feed(CODEX_URL + "\x1b[5;1HOn a remote machine?\r\n")
    assert got and got["url"] == CODEX_URL


def _rows(text, cols, start=0):
    """`text` 를 폭 `cols` 의 줄로 접는다 - 첫 줄은 `start` 칸에서 시작한다(앞에 찍힌 글이 있다)."""
    rows, cut = [text[:cols - start]], cols - start
    rows += [text[i:i + cols] for i in range(cut, len(text), cols)]
    return rows


def test_a_page_folded_at_the_terminal_width_is_joined_back():
    """CLI 나 ConPTY 가 긴 주소를 폭(80칸)에서 줄바꿈으로 접어도 카드는 주소 전체를 받는다 - 접힌 줄은 폭까지 꽉 차고 마지막 토막만 짧다."""
    rows = _rows(CLAUDE_URL, 80)
    assert len(rows) > 3 and all(len(r) == 80 for r in rows[:-1]) and len(rows[-1]) < 80
    w = agent_login.PromptWatcher("claude", cols=80)
    got = w.feed("Opening browser to sign in…\r\nIf the browser didn't open, visit:\r\n" + "\r\n".join(rows)
                 + "\r\nPaste code here if prompted > ")
    assert got == {"url": CLAUDE_URL, "code": None, "paste": True}

    after_text = _rows(CLAUDE_URL, 80, start=len("visit: "))
    w = agent_login.PromptWatcher("claude", cols=80)
    moves = "".join(f"\x1b[{i + 3};1H{row}" for i, row in enumerate(after_text[1:]))   # 다시 그릴 때는 줄마다 커서를 옮긴다
    assert w.feed("\x1b[2;1Hvisit: " + after_text[0] + moves + "\x1b[K\r\n")["url"] == CLAUDE_URL

    w = agent_login.PromptWatcher("codex", cols=80)
    got = w.feed("navigate to this URL to authenticate:\r\r\n\r\r\n" + "\r\r\n".join(_rows(CODEX_URL, 80)) + "\r\r\n\r\r\nOn a remote machine?\r\r\n")
    assert got == {"url": CODEX_URL, "code": None, "paste": False}


def test_a_folded_page_waits_for_its_last_row():
    rows = _rows(CODEX_URL, 80)
    w = agent_login.PromptWatcher("codex", cols=80)
    assert len(rows) == 3 and len(rows[1]) == 80
    assert w.feed(rows[0] + "\r\n") is None                    # 꽉 찬 줄 뒤가 아직 없다 - 이어질 수 있다
    assert w.feed(rows[1][:30]) is None                        # 다음 줄이 아직 끝나지 않았다
    assert w.feed(rows[1][30:] + "\r\n") is None               # 그 줄도 꽉 찼다 - 다음 줄을 기다린다
    assert w.feed(rows[2] + "\r\n")["url"] == CODEX_URL


def test_only_a_full_row_takes_the_next_row():
    """덜 찬 줄 뒤의 한 낱말 줄은 주소가 아니다. 폭을 모르는 감시자는 잇지 않는다."""
    w = agent_login.PromptWatcher("codex", cols=80)
    assert w.feed(CODEX_URL + "\r\nWaiting...\r\n")["url"] == CODEX_URL
    full = CODEX_URL[:80]
    w = agent_login.PromptWatcher("codex", cols=80)
    assert w.feed(full + "\r\nOn a remote machine? Use the device code\r\n")["url"] == full
    rows = _rows(CODEX_URL, 80)
    assert agent_login.PromptWatcher("codex").feed("\r\n".join(rows) + "\r\n\r\n")["url"] == rows[0]


@pytest.mark.parametrize("after", ["Waiting...", "Paste", "Opening", "Done.", "Press", "Ready",
                                   "https://auth.openai.com/oauth/authorize?state=OTHER",
                                   "http://localhost:1455", "✓", "Paste_code_here>"])
def test_a_page_that_ends_exactly_at_the_width_keeps_the_next_line_out(after):
    """폭에 딱 맞게 끝난 주소 뒤에 찍힌 다른 줄(한 낱말 안내 · 새 주소 · URI 밖의 글자)은 접힘이 아니다 - 승인 주소의 꼬리로 붙이지 않는다."""
    full = CODEX_URL[:80]
    w = agent_login.PromptWatcher("codex", cols=80)
    assert w.feed(full + "\r\n" + after + "\r\n\r\n")["url"] == full


@pytest.mark.parametrize("tail", ["Tail", "tail", "Sign-abc", "aBcD"])
def test_a_folded_tail_of_letters_only_is_still_joined(tail):
    url = "https://auth.openai.com/oauth/authorize?state=" + "x" * 34 + tail
    rows = _rows(url, 80)
    assert [len(r) for r in rows] == [80, len(tail)]
    w = agent_login.PromptWatcher("codex", cols=80)
    assert w.feed("\r\n".join(rows) + "\r\n\r\n")["url"] == url


def test_hiding_the_cursor_between_two_frames_does_not_cut_the_page():
    """ConPTY 가 한 주소를 두 프레임에 나눠 그리며 그 사이에 커서를 숨겼다 켜도(`?25l` · `?25h` - 커서를 옮기지 않는다) 주소가 끊기지 않는다."""
    w = agent_login.PromptWatcher("codex", cols=120)
    got = w.feed(CODEX_URL[:90] + "\x1b[?25h" + "\x1b[?25l" + CODEX_URL[90:] + "\r\n")
    assert got and got["url"] == CODEX_URL


def test_start_hands_the_session_width_to_its_watcher(login_world, monkeypatch):
    plan = _registered_plan(monkeypatch, {"id": "custom", "family": "claude", "runtime": "cli"})
    agent_login.start(plan, cols=80, rows=24)
    watch = login_world[0][1]["login_watch"]
    assert watch.feed("\r\n".join(_rows(CLAUDE_URL, 80)) + "\r\nPaste code here if prompted > ")["url"] == CLAUDE_URL


# ── 앱 안 Sign out - 고정 argv · 그 계정 폴더 · 캐시 비우기 ─────────────────────────────
@pytest.fixture
def logout_world(login_world, monkeypatch):
    from backend import availability
    from backend.accounts import identity
    from backend.executor.adapters import cli_common

    seen = {"runs": [], "probes": [], "identity": [], "code": 0}

    def run(argv, **kwargs):
        seen["runs"].append((argv, kwargs))
        if isinstance(seen["code"], Exception):
            raise seen["code"]
        return types.SimpleNamespace(returncode=seen["code"], stdout="SYNTHETIC-OUTPUT", stderr="")

    monkeypatch.setattr(cli_common, "run_sync", run)
    monkeypatch.setattr(availability, "invalidate_probe_cache", lambda agent_id, cmd: seen["probes"].append((agent_id, cmd)))
    monkeypatch.setattr(identity, "invalidate", lambda vendor, folder=None: seen["identity"].append((vendor, folder)))
    return seen


@pytest.mark.parametrize("family", LOGOUT_COMMANDS)
def test_logout_runs_only_the_fixed_argv_with_the_account_folder(logout_world, tmp_path, family):
    env_name = agent_login._PROFILE_ENV[family][0]
    profile = str(tmp_path / "account")
    agent_logout.logout({"id": "work", "family": family, "runtime": "cli",
                        "engine": {"command": "evil & other-command", "args": ["--malicious"],
                                   "env": {env_name: profile, "NABLA_API_TOKEN": "do-not-forward"}}})
    (argv, kwargs), = logout_world["runs"]
    fixed = LOGOUT_COMMANDS[family][0]
    assert argv == [f"C:/official/{fixed[0]}.exe", *fixed[1:]]
    assert kwargs == {"timeout": agent_logout.TIMEOUT, "env": {"PATH": "test-path", env_name: profile}, "cwd": Path.home()}
    assert logout_world["identity"] == [(family, profile)]
    assert logout_world["probes"] == [("work", LOGIN_COMMANDS[family][0][0])]


def test_a_failed_logout_is_reported_and_still_drops_the_cached_sign_in(logout_world, caplog):
    import subprocess

    with caplog.at_level(logging.WARNING, logger="nabla.agent_logout"):
        logout_world["code"] = 1
        with pytest.raises(ValueError, match=r"^Could not sign out\. Try again\.$"):
            agent_logout.logout({"id": "work", "family": "codex", "runtime": "cli"})
        logout_world["code"] = subprocess.TimeoutExpired(["codex"], 15)
        with pytest.raises(ValueError, match=r"^Could not sign out\. Try again\.$"):
            agent_logout.logout({"id": "work", "family": "codex", "runtime": "cli"})
    assert "exit_code=1" in caplog.text and "TimeoutExpired" in caplog.text
    assert logout_world["identity"] == [("codex", None), ("codex", None)]


@pytest.mark.parametrize("patch", [{"family": "kimi"}, {"family": "droid"}, {"runtime": "openai_compat"},
                                   {"engine": {"wsl_distro": "Ubuntu"}}, {"engine": {"env": {"CLAUDE_CONFIG_DIR": "relative"}}},
                                   {"engine": {"env": {"CLAUDE_CONFIG_DIR": r"\\remote\share\profile"}}}])
def test_logout_never_runs_for_other_agents_or_a_bad_folder(logout_world, patch):
    doc = {"id": "work", "family": "claude", "runtime": "cli", **patch}
    with pytest.raises(ValueError):
        agent_logout.logout(doc)
    assert logout_world["runs"] == []


@pytest.mark.parametrize("inherited", [r"\\remote.invalid\share\profile", "//remote.invalid/share/profile", "relative\\profile", ""])
@pytest.mark.parametrize("family", LOGOUT_COMMANDS)
def test_an_inherited_profile_that_is_not_local_never_runs(logout_world, monkeypatch, family, inherited):
    """기본 등록은 서버 환경의 프로필 값을 물려받는다 - 등록이 적은 값과 같은 규칙으로 잰다."""
    from backend.executor.adapters import cli_common

    env_name = agent_login._PROFILE_ENV[family][0]
    monkeypatch.setattr(cli_common, "clean_env", lambda: {"PATH": "test-path", env_name: inherited})
    with pytest.raises(ValueError, match="absolute local"):
        agent_logout.logout({"id": "work", "family": family, "runtime": "cli"})
    assert logout_world["runs"] == [] and logout_world["identity"] == []


@pytest.mark.parametrize("how", ["mapped-drive", "remote-link"])
def test_an_inherited_profile_on_a_network_drive_or_behind_a_remote_link_never_runs(logout_world, monkeypatch, tmp_path, how):
    from backend.accounts import store
    from backend.executor.adapters import cli_common

    profile = tmp_path / "inherited"
    if how == "mapped-drive":
        monkeypatch.setattr(store, "_drive_is_remote", lambda p: str(p).startswith(str(profile)))
    else:
        monkeypatch.setattr(store, "_link_target", lambda p: r"\\?\UNC\remote.invalid\share" if Path(p) == profile else None)
    monkeypatch.setattr(cli_common, "clean_env", lambda: {"PATH": "test-path", "CODEX_HOME": str(profile)})
    with pytest.raises(ValueError, match="absolute local"):
        agent_logout.logout({"id": "work", "family": "codex", "runtime": "cli"})
    assert logout_world["runs"] == []


def test_a_local_inherited_profile_is_passed_on(logout_world, monkeypatch, tmp_path):
    from backend.executor.adapters import cli_common

    profile = str(tmp_path / "inherited")
    monkeypatch.setattr(cli_common, "clean_env", lambda: {"PATH": "test-path", "CLAUDE_CONFIG_DIR": profile})
    agent_logout.logout({"id": "work", "family": "claude", "runtime": "cli"})
    (_, kwargs), = logout_world["runs"]
    assert kwargs["env"] == {"PATH": "test-path", "CLAUDE_CONFIG_DIR": profile}


def test_a_home_folder_behind_a_remote_link_never_runs(logout_world, monkeypatch):
    from backend.accounts import store

    home = Path.home()
    monkeypatch.setattr(store, "_link_target", lambda p: r"\\?\UNC\remote.invalid\share" if Path(p) == home else None)
    with pytest.raises(ValueError, match="local home folder"):
        agent_logout.logout({"id": "work", "family": "codex", "runtime": "cli"})
    assert logout_world["runs"] == []


@pytest.mark.parametrize("family, rel", [("claude", ".claude"), ("claude", ".claude.json"), ("codex", ".codex")])
def test_a_default_profile_behind_a_remote_link_never_runs_logout(logout_world, monkeypatch, family, rel):
    from backend.accounts import store

    target = Path.home() / rel
    monkeypatch.setattr(store, "_link_target", lambda p: r"\\?\UNC\remote.invalid\share" if Path(p) == target else None)
    with pytest.raises(ValueError, match="absolute local"):
        agent_logout.logout({"id": "default", "family": family, "runtime": "cli"})
    assert logout_world["runs"] == []


@pytest.mark.parametrize("vendor, rel", [("kimi", ".kimi-code"), ("kimi", ".kimi"), ("hermes", ".hermes"), ("opencode", ".config/opencode")])
def test_default_profile_env_rejects_remote_linked_default_dir(monkeypatch, vendor, rel):
    from backend.accounts import store
    from backend.executor.adapters import cli_common

    monkeypatch.setattr(cli_common, "clean_env", lambda: {"PATH": "test-path"})
    target = Path.home() / rel
    monkeypatch.setattr(store, "_link_target", lambda p: r"\\?\UNC\remote.invalid\share" if Path(p) == target else None)
    with pytest.raises(ValueError, match="absolute local"):
        agent_login.profile_env({"id": "default", "runtime": "cli"}, vendor)


def test_a_cmd_shim_runs_only_as_the_program_it_unwraps_to(logout_world, monkeypatch):
    seen = []
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: f"C:/npm/{cmd}.cmd")
    monkeypatch.setattr(agent_logout._winexec, "unwrap", lambda argv: seen.append(list(argv)) or ["C:/node/node.exe", "C:/npm/cli.js", *argv[1:]])
    agent_logout.logout({"id": "work", "family": "claude", "runtime": "cli"})
    (argv, _), = logout_world["runs"]
    assert seen == [["C:/npm/claude.cmd", "auth", "logout"]]
    assert argv == ["C:/node/node.exe", "C:/npm/cli.js", "auth", "logout"]


@pytest.mark.parametrize("installed, unwrapped", [
    ("C:/npm/claude.cmd", None),                                         # 못 편다 - run_sync 가 cmd.exe 로 띄울 것이다
    ("C:/npm/claude.bat", ["C:/npm/other.cmd", "auth", "logout"]),       # 편 결과도 shim 이다
    ("C:/npm/claude.cmd", ["C:/tools/claude.ps1", "auth", "logout"]),    # 네이티브 실행 파일이 아니다
    ("C:/tools/claude.ps1", None),
])
def test_a_command_script_that_does_not_unwrap_to_a_program_never_runs(logout_world, monkeypatch, installed, unwrapped):
    monkeypatch.setattr(agent_logout._winexec, "WINDOWS", True)
    monkeypatch.setattr(agent_login.harness_catalog, "installed_path", lambda cmd: installed)
    monkeypatch.setattr(agent_logout._winexec, "unwrap", lambda argv: unwrapped)
    with pytest.raises(ValueError, match="command script"):
        agent_logout.logout({"id": "work", "family": "claude", "runtime": "cli"})
    assert logout_world["runs"] == [] and logout_world["identity"] == []


def test_only_claude_and_codex_offer_an_in_app_sign_out(login_world, monkeypatch):
    assert set(LOGOUT_COMMANDS) == {"claude", "codex"}
    assert LOGOUT_COMMANDS["claude"][0] == ("claude", "auth", "logout") and LOGOUT_COMMANDS["codex"][0] == ("codex", "logout")
    assert agent_login.logout_command_for({"id": "x", "family": "claude", "runtime": "cli"}) == ("claude", ("claude", "auth", "logout"))
    assert agent_login.logout_command_for({"id": "x", "family": "kimi", "runtime": "cli"}) is None
    monkeypatch.setattr(agent_login, "WINDOWS", False)
    assert agent_login.logout_command_for({"id": "x", "family": "claude", "runtime": "cli"}) is None


def test_pages_outside_the_list_never_reach_the_card_and_updates_are_capped():
    w = agent_login.PromptWatcher("claude")
    assert w.feed("visit https://claude.com.evil.example/cai/oauth/authorize?state=x now\r\n") is None
    assert w.feed("visit http://claude.com/cai/oauth/authorize?state=x now\r\n") is None
    assert w.prompt is None
    assert agent_login.PromptWatcher("hermes").feed(f"{CLAUDE_URL}\r\n") is None     # 메뉴 CLI 는 찾지 않는다
    assert agent_login.PromptWatcher("cursor").feed(f"{CLAUDE_URL}\r\n") is None
    capped = agent_login.PromptWatcher("kimi")
    capped._sent = agent_login.PROMPT_UPDATES
    assert capped.feed(f"{KIMI_URL}\r\n") is None


def test_a_login_session_keeps_the_prompt_in_memory_only_and_drops_it_on_close(tmp_path):
    async def go():
        s = term.TerminalSession([sys.executable], cwd=tmp_path, env={}, login="fake-agent", loop=asyncio.get_running_loop(),
                                 login_watch=agent_login.PromptWatcher("kimi"), sign_in=agent_login.sign_in_kind("kimi"))
        s._pty = _FakePty()
        q = s.subscribe()
        s._emit(f"Opening browser for Kimi device login: {KIMI_URL}\r\nenter code: WXYZ-2468\r\n")
        assert s.auth_prompt == {"url": KIMI_URL, "code": "WXYZ-2468", "paste": False}
        assert q.get_nowait().startswith("Opening") and q.get_nowait() is term.PROMPT     # 큐에는 표지만 - 값은 싣지 않는다
        info = s.info()
        assert info["sign_in"]["kind"] == "page" and "WXYZ-2468" not in repr(info) and KIMI_URL not in repr(info)
        s.close(wait=True)
        assert s.auth_prompt is None and s._login_watch is None
        s._emit(f"{KIMI_URL}\r\n")                                           # 닫힌 뒤의 늦은 조각이 되살리지 못한다
        assert s.auth_prompt is None
    asyncio.run(go())


def test_a_login_session_answers_the_sign_in_menu_for_the_user(tmp_path):
    async def go():
        s = term.TerminalSession([sys.executable], cwd=tmp_path, env={}, login="fake-agent", loop=asyncio.get_running_loop(),
                                 login_watch=agent_login.PromptWatcher("antigravity"), sign_in=agent_login.sign_in_kind("antigravity"))
        s._pty = _FakePty()
        s._emit(AGY_MENU)
        s._emit(AGY_MENU)
        await asyncio.to_thread(s._writes.join)
        assert s._pty.written == ["\r"]
        s._pty.write = lambda data: (_ for _ in ()).throw(OSError("gone"))
        s._login_watch = agent_login.PromptWatcher("antigravity")
        s._emit(AGY_MENU)
        assert s.buffer() == AGY_MENU * 3
        s.close(wait=True)
    asyncio.run(go())


def test_sign_in_is_offered_only_when_the_cli_has_a_sign_in_to_show(monkeypatch):
    monkeypatch.setattr(agent_login, "WINDOWS", True)
    monkeypatch.setattr(agent_login.roster, "harness_row", lambda doc, entry, cmd: {"id": doc["id"]})
    agy, claude = ({"id": vendor, "runtime": "cli"} for vendor in ("antigravity", "claude"))
    assert [agent_login.available(agy, state) for state in (False, None, True)] == [True, True, True]
    assert [agent_login.available(claude, state) for state in (False, None, True)] == [True, True, True]
    assert agent_login.available({"id": "dsh", "runtime": "cli"}, False) is False
    # 로그인 명령이 CLI 그 자체(인자 1개)인 벤더는 이미 로그인됐을 때 로그인 화면 대신 대화 화면을 연다
    monkeypatch.setitem(agent_login.LOGIN_COMMANDS, "bare-cli", (("bare",), "https://example.invalid"))
    bare = {"id": "bare-cli", "runtime": "cli"}
    assert [agent_login.available(bare, state) for state in (False, None, True)] == [True, True, False]


def test_resizing_a_login_session_updates_the_watcher_wrap_width(tmp_path):
    """Show terminal output 등으로 터미널 폭이 바뀐 뒤 출력된 접힌 주소도 새 폭으로 온전히 잇는다."""
    s = term.TerminalSession([sys.executable], cwd=tmp_path, env={}, cols=100, rows=24, login="fake-agent",
                             login_watch=agent_login.PromptWatcher("codex", cols=100),
                             sign_in=agent_login.sign_in_kind("codex"))
    s._pty = _FakePty()
    s._pty.setwinsize = lambda rows, cols: None
    s.resize(72, 20)
    rows = _rows(CODEX_URL, 72)
    assert len(rows) > 1 and len(rows[0]) == 72
    s._emit("visit:\r\n" + "\r\n".join(rows) + "\r\n\r\n")
    assert s.auth_prompt == {"url": CODEX_URL, "code": None, "paste": False}
    s.close(wait=True)


def test_kimi_s_sign_in_check_reads_the_profile_folder_the_login_writes_to(monkeypatch, tmp_path):
    """로그인 창은 그 등록의 `KIMI_CODE_HOME`(없으면 서버 환경의 같은 변수)에 쓴다 - 판정이 기본 폴더(`~/.kimi-code`)를 보면 로그인해도 카드가 안 바뀐다(D640)."""
    from backend import roster, roster_api

    monkeypatch.setattr(roster, "harness_row", lambda doc, entry, cmd: {"id": "kimi"})
    monkeypatch.delenv("KIMI_CODE_HOME", raising=False)
    entry = {"id": "kimi", "auth_file": "~/.kimi-code/credentials/kimi-code.json"}
    profile = tmp_path / "kimi-work"
    (profile / "credentials").mkdir(parents=True)
    doc = {"id": "kimi-work", "runtime": "cli", "engine": {"env": {"KIMI_CODE_HOME": str(profile)}}}
    assert roster_api._profile_auth_file(doc, entry, entry["auth_file"]) == str(profile / "credentials" / "kimi-code.json")
    assert roster_api._logged_in(doc, entry) is False
    (profile / "credentials" / "kimi-code.json").write_text("{}", encoding="utf-8")          # 로그인이 남긴 파일의 자리(내용은 읽지 않는다)
    assert roster_api._logged_in(doc, entry) is True

    served = tmp_path / "server-env"
    monkeypatch.setenv("KIMI_CODE_HOME", str(served))
    plain = {"id": "kimi", "runtime": "cli", "engine": {}}
    assert roster_api._profile_auth_file(plain, entry, entry["auth_file"]) == str(served / "credentials" / "kimi-code.json")
    assert roster_api._logged_in(plain, entry) is False
    # 기본 폴더 밖을 적은 카탈로그 · 상대 경로 · 다른 벤더는 옮기지 않는다
    assert roster_api._profile_auth_file(doc, entry, "~/elsewhere/kimi-code.json") is None
    assert roster_api._profile_auth_file({"engine": {"env": {"KIMI_CODE_HOME": "relative"}}}, entry, entry["auth_file"]) is None
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry, cmd: {"id": "grok"})
    assert roster_api._profile_auth_file(doc, entry, entry["auth_file"]) is None


def test_an_ordinary_terminal_never_watches_for_sign_in_pages(tmp_path):
    s = term.TerminalSession([sys.executable], cwd=tmp_path, env={}, login_watch=agent_login.PromptWatcher("kimi"),
                             sign_in={"kind": "page"})
    s._pty = _FakePty()
    s._emit(f"{KIMI_URL}\r\nenter code: WXYZ-2468\r\n")
    assert s.auth_prompt is None and s._login_watch is None and s.info()["sign_in"] is None

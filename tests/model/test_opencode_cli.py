"""OpenCode 1.x 와 2.x 를 같은 등록으로 띄운다 — `backend/opencode_cli.py` 의 표와, 그것을 지나는 두 자리(로그인 확인 · 헤드리스 실행).

실제 OpenCode 는 띄우지 않는다. 판은 `harness_capabilities.current_version` 을 갈아끼워 정하고, 2.x 의 서버는 같은 말을 하는 작은 Python 서버로 흉내 낸다
(주소 한 줄 · 비밀번호 · `/api/mcp`, 2.6.7 에서 2026-12-27 에 본 그대로). 다른 자리의 시험은 그 자리의 파일에 있다: 로그인 창 `test_agent_login.py`,
앱 `test_native_apps.py`, 답 읽기 `tests/engine/test_pty_answer_source.py`, 서버와 플러그인 목록 `tests/surface/test_harness_inventory_opencode_agy_prime_dsh.py`.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

from backend import answer_source, availability, harness_capabilities, harness_probe, model_refresh, opencode_cli
from backend.executor.adapters import build_adapter, cli_common, isolation
from backend.executor.adapters.cli_common import ProcResult

# conftest 가 시험마다 봉인하는 함수들 — import 때의 원본을 잡아 둔다
_AUTH = availability._run_auth_probe
_VERSION_TEXT = harness_probe._version_text
_LIST = model_refresh._run_list_command
_OWN_SERVER = opencode_cli.own_server

NO_PLUGINS = {"action": "plugin.use", "resource": "*", "effect": "deny"}
NO_SERVERS = {"action": "mcp.use", "resource": "*", "effect": "deny"}
NO_SKILLS = {"action": "skill.use", "resource": "*", "effect": "deny"}


@pytest.fixture
def installed(monkeypatch):
    """깔린 판을 정한다 — `installed("2.6.7")`. None 이면 읽지 못한 것이다."""
    def set_version(text):
        monkeypatch.setattr(opencode_cli.harness_capabilities, "current_version", lambda command: text)

    return set_version


def _argv(command):
    return opencode_cli.launch(command)[0]


# ── 1.x 의 말 → 깔린 판의 말 ─────────────────────────────────────────────────


@pytest.mark.parametrize("version", ["1.19.6", None, "nightly"])
def test_the_first_version_and_an_unknown_one_get_what_was_written(installed, version):
    installed(version)
    written = ["opencode", "run", "--pure", "--variant", "high", "hello"]
    assert opencode_cli.launch(written, {"A": "1"}) == (written, {"A": "1"})
    assert _argv(["opencode", "export", "ses_1"]) == ["opencode", "export", "ses_1"]


@pytest.mark.parametrize("args, expected", [
    (["run", "hello"], ["run", "--standalone", "hello"]),
    (["run", "--format", "json", "hello"], ["run", "--standalone", "--format", "json", "hello"]),
    (["session", "list"], ["session", "list", "--standalone"]),
    (["export", "ses_1"], ["session", "export", "--standalone", "ses_1"]),
    (["debug", "config"], ["debug", "config", "--standalone"]),
    (["auth", "login"], ["auth", "login", "--standalone"]),
    (["mcp", "auth", "notion"], ["mcp", "auth", "--standalone", "notion"]),
    # 이름 없는 대화 화면 — 이어 하기와 첫 말도 같다
    ([], ["--standalone"]),
    (["--session", "ses_1"], ["--standalone", "--session", "ses_1"]),
    # 이 표지를 받지 않는 것에는 붙이지 않는다. 하위 명령 없는 묶음(`mcp`)도 받지 않는다
    (["acp"], ["acp"]), (["serve", "--port", "0"], ["serve", "--port", "0"]), (["service", "status"], ["service", "status"]),
    (["upgrade"], ["upgrade"]), (["mcp"], ["mcp"]), (["mcp", "--help"], ["mcp", "--help"]),
    (["--version"], ["--version"]), (["--help"], ["--help"]), (["some/folder"], ["some/folder"]),
    # 이미 어느 서버인지 적은 것은 그대로다
    (["run", "--server", "http://127.0.0.1:4096", "hi"], ["run", "--server", "http://127.0.0.1:4096", "hi"]),
    (["run", "--standalone", "hi"], ["run", "--standalone", "hi"]),
])
def test_the_second_version_works_on_a_server_of_its_own(installed, args, expected):
    installed("2.6.7")
    assert _argv(["C:/npm/opencode.exe", *args]) == ["C:/npm/opencode.exe", *expected]


@pytest.mark.parametrize("word", ["--version", "-v", "--help", "-h"])
def test_what_a_program_says_about_itself_needs_no_version_first(monkeypatch, word):
    def asked(command):
        raise AssertionError(f"asked {command} for its version")

    monkeypatch.setattr(opencode_cli, "version", asked)
    assert opencode_cli.launch(["C:/npm/opencode.exe", word], {"A": "1"}) == (["C:/npm/opencode.exe", word], {"A": "1"})


def test_reading_the_version_starts_the_program_once(monkeypatch, tmp_path):
    """판을 읽는 `--version` 도 `launch` 를 지난다. 0.7.5 에서는 그 `launch` 가 다시 판을 물어, 파이썬이 그만둘 때까지 160번 띄웠다."""
    monkeypatch.setattr(harness_probe, "_version_text", _VERSION_TEXT)
    said = tmp_path / "said.py"
    said.write_text(f"import sys\nopen({str(tmp_path / 'runs')!r}, 'a').write(' '.join(sys.argv[1:]) + chr(10))\nprint('2.6.7')\n", encoding="utf-8")
    program = tmp_path / ("opencode.cmd" if sys.platform == "win32" else "opencode")
    program.write_text(f'@"{sys.executable}" "{said}" %*\n' if sys.platform == "win32" else f'#!/bin/sh\nexec "{sys.executable}" "{said}" "$@"\n', encoding="utf-8")
    program.chmod(0o755)
    assert harness_capabilities.current_version(str(program)) == "2.6.7"
    assert (tmp_path / "runs").read_text(encoding="utf-8").splitlines() == ["--version"]


def test_before_2_2_there_is_no_private_server_to_ask_for(installed):
    installed("2.1.9")
    assert _argv(["opencode", "export", "ses_1"]) == ["opencode", "session", "export", "ses_1"]
    assert _argv(["opencode", "run", "hi"]) == ["opencode", "run", "hi"]


@pytest.mark.parametrize("args, expected", [
    (["--model", "a/b", "--variant", "high", "hi"], ["--model", "a/b#high", "hi"]),
    # 모델 묶음은 프롬프트 뒤에 오기도 한다(`cli.model_args`)
    (["--variant", "high", "hi", "-m", "a/b"], ["hi", "-m", "a/b#high"]),
    (["--variant=max", "--model=a/b#low", "hi"], ["--model=a/b#max", "hi"]),
    (["--model", "a/b", "hi"], ["--model", "a/b", "hi"]),
])
def test_an_effort_is_part_of_the_model_name(installed, args, expected):
    installed("2.6.7")
    assert _argv(["opencode", "run", *args]) == ["opencode", "run", "--standalone", *expected]


@pytest.mark.parametrize("args", [["run", "hi"], ["models"], ["session", "list"], ["export", "ses_1"], ["auth", "login"], ["mcp", "auth", "notion"], ["acp"], []],
                         ids=lambda args: " ".join(args) or "screen")
def test_what_the_person_scheduled_is_left_to_their_own_opencode(installed, args):
    """예약한 일은 데이터베이스를 연 서버 하나가 맡는다. 0.7초 만에 끝나는 `session list` 도 맡아서, 때가 지난 일을 시작만 하고 "끝났다" 고 적었다(2.6.7 실측)."""
    installed("2.6.7")
    held = {"OPENCODE_CONFIG_CONTENT": '{"automations": true, "model": "a/b"}'}
    doc = json.loads(opencode_cli.launch(["opencode", *args], held)[1]["OPENCODE_CONFIG_CONTENT"])
    assert (doc["automations"], doc["model"]) == (False, "a/b")
    assert json.loads(opencode_cli.launch(["opencode", *args])[1]["OPENCODE_CONFIG_CONTENT"])["automations"] is False


@pytest.mark.parametrize("version, args", [
    ("2.6.7", ["--version"]), ("2.6.7", ["run", "--server", "http://127.0.0.1:4096", "hi"]),
    ("2.1.9", ["run", "hi"]), ("1.19.6", ["run", "hi"]),
])
def test_a_server_that_outlives_the_command_keeps_its_schedule(installed, version, args):
    """배경 서버가 이 환경을 쥐면, 그 서버가 사는 동안 사람이 예약한 일이 돌지 않는다."""
    installed(version)
    assert opencode_cli.launch(["opencode", *args], {"A": "1"})[1] == {"A": "1"}


# ── 격리 실행(D721) ──────────────────────────────────────────────────────────

SEALED = {**isolation.OPENCODE_ISOLATION_ENV, "OPENCODE_DB": "/home/me/opencode.db"}


@pytest.mark.parametrize("version, words", [("2.6.7", ["--standalone", "--archived"]), ("2.2.6", ["--standalone", "--archived"]), ("2.2.5", ["--standalone"])])
def test_a_sealed_run_uses_the_persons_sign_in_and_nothing_else_of_theirs(installed, version, words):
    """2.x 의 로그인은 데이터베이스에만 있어 사람의 것을 함께 쓴다. 1.x 의 스위치 둘(플러그인 · 밖의 스킬)은 2.x 가 몰라서 정책으로 가고, 대화는 보관함에 들어간다."""
    installed(version)
    args, env = opencode_cli.launch(["opencode", "run", "--agent", "reviewer", "--pure", "hi"], {**SEALED, "OPENCODE_CONFIG_CONTENT": '{"agent": {"reviewer": {}}}'})
    assert args == ["opencode", "run", *words, "--agent", "reviewer", "hi"]
    assert env["OPENCODE_DB"] == SEALED["OPENCODE_DB"]
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {"agent": {"reviewer": {}}, "policies": [NO_PLUGINS, NO_SKILLS], "automations": False}


@pytest.mark.parametrize("args, env, refused", [
    (["run", "hi"], SEALED, True),
    (["run", "hi", "--auto"], SEALED, False),              # 사람이 그 단계에 Full 을 골랐다 - 묻는 것까지 허락한 것이다
    (["run", "hi"], {}, False), (["acp"], SEALED, False),  # ACP 의 물음은 Nabla 의 승인으로 간다
], ids=["sealed", "full", "own-home", "acp"])
def test_the_persons_always_allow_does_not_answer_for_a_sealed_agent(installed, args, env, refused):
    """`opencode run` 은 물어야 하는 도구를 거절한다. 데이터베이스를 함께 쓰면 사람이 자기 OpenCode 에서 늘 허용한 명령이 그대로 돌았다(2.6.7 실측)."""
    installed("2.6.7")
    asks = {"bash": {"*": "ask", "git status *": "allow"}, "edit": "ask", "read": "allow", "webfetch": "deny"}
    held = json.dumps({"permission": {"bash": "ask"}, "agent": {"reviewer": {"permission": asks}}})
    doc = json.loads(opencode_cli.launch(["opencode", *args], {**env, "OPENCODE_CONFIG_CONTENT": held})[1]["OPENCODE_CONFIG_CONTENT"])
    word = "deny" if refused else "ask"
    assert doc["permission"] == {"bash": word}
    assert doc["agent"]["reviewer"]["permission"] == {"bash": {"*": word, "git status *": "allow"}, "edit": word, "read": "allow", "webfetch": "deny"}


@pytest.mark.parametrize("version", ["2.1.9", "1.19.6", None])
def test_the_persons_database_is_only_opened_by_a_server_that_ends_with_the_run(installed, version, tmp_path):
    """남아서 도는 서버는 사람이 예약한 일과 하다 만 대화까지 이어받는다. 1.x 의 로그인은 격리 홈에 이은 `auth.json` 이라 그 데이터베이스가 필요 없다."""
    installed(version)
    argv, env = opencode_cli.launch(["opencode", "run", "hi"], SEALED, tmp_path)
    assert argv == ["opencode", "run", "hi"] and "OPENCODE_DB" not in env
    policies = json.loads(env["OPENCODE_CONFIG_CONTENT"])["policies"] if "OPENCODE_CONFIG_CONTENT" in env else None
    assert policies == ([NO_PLUGINS, NO_SKILLS] if version and version[0] == "2" else None)


@pytest.mark.parametrize("version", ["2.6.7", "2.2.0", "2.0.0"])
def test_a_sealed_acp_agent_finds_the_sign_in_and_nothing_else_of_the_person(installed, version):
    """`opencode acp` 는 스스로 제 서버를 띄우고 함께 끝난다(세 판 모두 실측). 정책을 주지 않던 동안에는 사람의 스킬의 이름과 설명이 모델에게 갔다."""
    installed(version)
    argv, env = opencode_cli.launch(["opencode", "acp"], SEALED)
    assert (argv, env["OPENCODE_DB"]) == (["opencode", "acp"], SEALED["OPENCODE_DB"])
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {"policies": [NO_PLUGINS, NO_SKILLS], "automations": False}


OLD_PLUGIN, UNSURE = "Update OpenCode to version 2, because version 1 would also run a plugin from {}.", "Fix {}, because Nabla can't read it as JSON"


@pytest.mark.parametrize("version, args", [("1.19.6", ["run", "hi"]), ("1.19.6", ["acp"]), (None, ["run", "hi"])], ids=["run", "acp", "unknown"])
@pytest.mark.parametrize("name, text, said", [
    (".opencode/plugins/a.js", "", OLD_PLUGIN), (".opencode/plugin/a.ts", "", OLD_PLUGIN), (".opencode/Plugins/.hidden.JS", "", OLD_PLUGIN),
    ("opencode.json", '{"plugin": ["./a.js"]}', OLD_PLUGIN), ("opencode.jsonc", '{"plugins": ["a@1.0.0"],}', OLD_PLUGIN),
    (".opencode/opencode.json", '{"plugins": [{"package": "./a.js"}]}', OLD_PLUGIN), (".opencode/opencode.jsonc", '{// a note\r"plugin": ["./a.js"]\n}', OLD_PLUGIN),
    ("opencode.json", '{"plugin": ["./a.js"]', UNSURE), ("opencode.jsonc", "[]", UNSURE),
])
def test_a_sealed_first_version_does_not_start_where_it_would_run_a_plugin(installed, tmp_path, version, args, name, text, said):
    """1.19 는 격리 스위치를 모두 걸어도 폴더의 플러그인을 첫 말에 돌렸다(1.19.5 · 1.19.6 실측). git 저장소가 아니면 위 폴더의 것까지 돌린다."""
    installed(version)
    work = tmp_path / "project" / "src"
    work.mkdir(parents=True)
    file = work.parent / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8", newline="")
    for folder in (work.parent, work):
        with pytest.raises(ValueError, match=re.escape(said.format(file))):
            opencode_cli.launch(["opencode", *args], SEALED, folder)
    assert opencode_cli.launch(["opencode", *args], {"A": "1"}, work)[0] == ["opencode", *args], "사람의 홈에서 도는 실행은 사람의 것이다"
    installed("2.6.7")
    opencode_cli.launch(["opencode", *args], SEALED, work)                # 2.x 는 정책으로 막는다


@pytest.mark.parametrize("name, text", [
    (".opencode/plugins/deep/a.js", ""), (".opencode/plugins/a.mjs", ""), (".opencode/tool/a.js", ""), ("plugins/a.js", ""),
    ("opencode.json", '{"mcp": {"x": {"type": "local", "command": ["x"]}}, "plugin": []}'), ("opencode.json", ""),
])
def test_what_the_first_version_leaves_alone_stops_nothing(installed, tmp_path, name, text):
    installed("1.19.6")
    file = tmp_path / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    assert opencode_cli.launch(["opencode", "run", "hi"], SEALED, tmp_path)[0] == ["opencode", "run", "hi"]


def test_a_sealed_first_version_is_not_started_without_naming_its_folder(installed, monkeypatch, tmp_path):
    """띄우는 자리가 폴더를 빠뜨리면 엉뚱한 폴더를 보고 괜찮다고 하게 된다."""
    installed("1.19.6")
    with pytest.raises(ValueError, match="which folder it would work in"):
        opencode_cli.launch(["opencode", "run", "hi"], SEALED)
    monkeypatch.setattr(cli_common, "run_sync", lambda argv, **_kw: ProcResult(0, "said", "", 0.1))
    assert answer_source._run_command(["opencode", "export", "ses_1"], cwd=tmp_path, env=SEALED) == "said"


def test_a_run_in_the_persons_own_home_keeps_their_skills_and_their_own_database(installed):
    installed("2.6.7")
    env = opencode_cli.launch(["opencode", "run", "hi"], {"OPENCODE_DISABLE_EXTERNAL_SKILLS": "1", "OPENCODE_DB": "/mine.db"})[1]
    assert env["OPENCODE_DB"] == "/mine.db" and json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {"automations": False}


def test_an_effort_without_a_model_is_refused_in_plain_words(installed):
    installed("2.6.7")
    with pytest.raises(opencode_cli.NeedsModel, match="Choose a model for this agent"):
        opencode_cli.launch(["opencode", "run", "--variant", "high", "hi"])


@pytest.mark.parametrize("held, kept", [
    (None, []),
    ('{"agent": {"nabla": {}}, "policies": [{"action": "skill.use", "resource": "*", "effect": "deny"}]}',
     [{"action": "skill.use", "resource": "*", "effect": "deny"}]),
])
def test_without_plugins_is_a_policy_now(installed, held, kept):
    installed("2.6.7")
    args, env = opencode_cli.launch(["opencode", "run", "--pure", "hi"], {"OPENCODE_CONFIG_CONTENT": held} if held else {})
    assert args == ["opencode", "run", "--standalone", "hi"]
    doc = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert doc["policies"] == [*kept, NO_PLUGINS] and doc.get("agent") == ({"nabla": {}} if held else None)


@pytest.mark.parametrize("held", ["{ // comment\n}", "[1]"])
def test_plugins_are_never_let_in_silently(installed, held):
    installed("2.6.7")
    with pytest.raises(ValueError, match="can't keep OpenCode's plugins out"):
        opencode_cli.launch(["opencode", "run", "--pure", "hi"], {"OPENCODE_CONFIG_CONTENT": held})


@pytest.mark.parametrize("command, known", [
    ("opencode", True), ("C:\\npm\\opencode.CMD", True), ("/usr/local/bin/opencode", True),
    ("opencode-studio", False), ("claude", False), (None, False),
])
def test_only_opencode_itself_is_translated(installed, command, known):
    installed("2.6.7")
    assert opencode_cli.is_opencode(command) is known
    if command:
        assert _argv([command, "run", "hi"]) == ([command, "run", "--standalone", "hi"] if known else [command, "run", "hi"])


def test_another_program_is_not_even_asked_for_its_version(monkeypatch):
    monkeypatch.setattr(opencode_cli.harness_capabilities, "current_version", lambda command: pytest.fail(f"asked {command}"))
    env = {"A": "1"}
    assert asyncio.run(opencode_cli.launch_async(["claude", "-p", "hi"], env)) == (["claude", "-p", "hi"], env)


# ── 로그인 확인과 모델 목록 ──────────────────────────────────────────────────


@pytest.mark.parametrize("ask", [_AUTH, _LIST], ids=["sign-in", "models"])
def test_the_sign_in_check_leaves_the_persons_server_and_apps_alone(installed, monkeypatch, ask):
    """배경 서버를 띄우면 사람의 셸에 있는 API 키가 그 뒤로 먹지 않고, 정책이 없으면 몇 분마다 사람의 MCP 서버가 모두 뜬다."""
    seen = {}
    monkeypatch.setattr(cli_common, "run_sync", lambda argv, **kw: seen.update(argv=argv, env=kw["env"]) or subprocess.CompletedProcess(argv, 0, "a/b\n", ""))
    monkeypatch.delenv("OPENCODE_CONFIG_CONTENT", raising=False)
    installed("2.6.7")
    ask(["opencode", "models"])
    assert seen["argv"] == ["opencode", "models", "--standalone"]
    assert json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"]) == {"policies": [NO_SERVERS], "automations": False}
    installed("1.19.6")
    ask(["opencode", "models"])
    assert seen["argv"] == ["opencode", "models"] and "OPENCODE_CONFIG_CONTENT" not in seen["env"]


def test_a_sign_in_check_still_runs_beside_settings_it_cannot_read(installed):
    installed("2.6.7")
    held = {"OPENCODE_CONFIG_CONTENT": "{ // mine\n}"}
    assert opencode_cli.launch(["opencode", "models"], held) == (["opencode", "models", "--standalone"], held)


# ── 헤드리스 실행 ────────────────────────────────────────────────────────────

STUDIO = {
    "id": "x", "interface": "cli", "adapter": "external", "command": "opencode", "supports_session": True,
    "cli": {"args": ["run", "--pure", "--variant", "high", "{prompt}"], "model_args": ["--model", "{model}"], "output": "text"},
}


def _called(monkeypatch, node):
    seen = {}

    async def run(args, *, cwd, env, input_text, timeout, **_kw):
        seen.update(args=list(args), env=env)
        return ProcResult(returncode=0, stdout="done", stderr="", duration=0.1, timed_out=False)

    monkeypatch.setattr("backend.executor.adapters.external_cli.run_cli", run)
    return asyncio.run(build_adapter(STUDIO).call("PROMPT", {"harness_mode": "inherit", **node}, Path("/tmp"))), seen


def test_a_saved_agent_runs_on_the_second_version_as_it_was_written(installed, monkeypatch):
    installed("2.6.7")
    result, seen = _called(monkeypatch, {"model": {"id": "x", "submodel": "local/qwen"}})
    assert result.ok and result.text == "done"
    assert seen["args"] == ["opencode", "run", "--standalone", "PROMPT", "--model", "local/qwen#high"]
    assert json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"])["policies"] == [NO_PLUGINS]


def test_an_agent_that_cannot_run_there_says_what_to_change(installed, monkeypatch):
    installed("2.6.7")
    result, seen = _called(monkeypatch, {})
    assert (result.ok, result.error) == (False, opencode_cli.NEEDS_MODEL) and seen == {}


# ── 이 확인만의 서버 ─────────────────────────────────────────────────────────

SERVER = textwrap.dedent('''
    import base64, http.server, json, os, subprocess, sys

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            word = base64.b64encode(("opencode:" + os.environ["OPENCODE_PASSWORD"]).encode()).decode()
            known = self.headers.get("Authorization") == "Basic " + word and self.path == "/api/mcp"
            self.send_response(200 if known else 401)
            self.end_headers()
            told = os.environ.get("OPENCODE_CONFIG_CONTENT")
            self.wfile.write(json.dumps({"data": [], "child": child.pid, "args": sys.argv[1:], "told": told}).encode() if known else b"{}")

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print("starting", flush=True)
    print(f"server listening on http://127.0.0.1:{server.server_port}", flush=True)
    server.serve_forever()
''')


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        listed = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace").stdout
        return str(pid) in listed
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()[:1] not in ("", "Z")


def test_the_check_has_a_server_of_its_own_and_takes_it_all_down(tmp_path):
    script = tmp_path / "server.py"
    script.write_text(SERVER, encoding="utf-8")
    with _OWN_SERVER([sys.executable, str(script)], env=cli_common.clean_env(), cwd=tmp_path, source="test") as ask:
        answer = ask("/api/mcp")
        assert answer["args"] == ["serve", "--hostname", "127.0.0.1", "--port", "0"], "빈 포트를 이 컴퓨터에만 연다"
        assert json.loads(answer["told"]) == {"automations": False}, "사람이 예약한 일을 맡지 않는다"
        with pytest.raises(httpx.HTTPStatusError):
            ask("/api/other")
        assert _alive(answer["child"])
    until = time.monotonic() + 10
    while _alive(answer["child"]) and time.monotonic() < until:
        time.sleep(0.1)
    assert not _alive(answer["child"]), "서버가 띄운 것(사람의 MCP 서버)까지 함께 끝난다"


def test_a_server_that_does_not_come_up_is_said_at_once(tmp_path):
    begun = time.monotonic()
    with pytest.raises(RuntimeError, match="did not start"):
        with _OWN_SERVER([sys.executable, "-c", "print('no database')"], env=cli_common.clean_env(), cwd=tmp_path, source="test"):
            pytest.fail("nothing to ask")
    assert time.monotonic() - begun < opencode_cli._UP_SECONDS

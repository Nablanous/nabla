"""OpenCode 1.x 와 2.x 를 같은 등록으로 띄운다 — `backend/opencode_cli.py` 의 표와, 그것을 지나는 두 자리(로그인 확인 · 헤드리스 실행).

실제 OpenCode 는 띄우지 않는다. 판은 `harness_capabilities.current_version` 을 갈아끼워 정하고, 2.x 의 서버는 같은 말을 하는 작은 Python 서버로 흉내 낸다
(주소 한 줄 · 비밀번호 · `/api/mcp`, 2.6.7 에서 2026-12-27 에 본 그대로). 다른 자리의 시험은 그 자리의 파일에 있다: 로그인 창 `test_agent_login.py`,
앱 `test_native_apps.py`, 답 읽기 `tests/engine/test_pty_answer_source.py`, 서버와 플러그인 목록 `tests/surface/test_harness_inventory_opencode_agy_prime_dsh.py`.
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

from backend import answer_source, availability, folder_trust, harness_capabilities, harness_probe, model_refresh, opencode_cli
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
#: 그 명령만의 서버에 늘 건네는 말 - 예약한 일을 맡지 않고, 다른 폴더의 대화에 손대지 않는다(D890)
OTHER_FOLDERS = ("automation_create", "automation_resume", "automation_update", "opencode_session_create", "opencode_session_move", "opencode_session_prompt", "opencode_api")
ALONE = {"automations": False, "permissions": [{"action": action, "resource": "*", "effect": "deny"} for action in OTHER_FOLDERS]}
APART = {"permission": {action: {"*": "deny"} for action in OTHER_FOLDERS}}          # 1.x 의 이름으로 적은 에이전트에게
NO_WATCH = {"OPENCODE_FILEWATCHER_DISABLE": "1", "OPENCODE_DISABLE_FILEWATCHER": "1"}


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


@pytest.mark.parametrize("args", [["run", "hi"], ["run", "--standalone", "hi"], ["models"], ["session", "list"], ["export", "ses_1"], ["auth", "login"], ["mcp", "auth", "notion"],
                                  ["acp"], []], ids=lambda args: " ".join(args) or "screen")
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


# ── 다른 폴더와 믿지 않은 프로젝트(D890) ─────────────────────────────────────


@pytest.mark.parametrize("env", [{}, {"OPENCODE_DISABLE_FILEWATCHER": "0"}], ids=["unset", "set-by-the-person"])
@pytest.mark.parametrize("version, args", [("2.6.7", ["run", "hi"]), ("2.6.7", ["run", "--standalone", "hi"]), ("2.6.7", ["export", "ses_1"]), ("2.6.7", []), ("2.6.7", ["acp"]),
                                           ("2.0.0", ["acp"])],
                         ids=lambda value: value if isinstance(value, str) else " ".join(value) or "screen")
def test_what_an_agent_writes_into_the_folder_does_not_start_while_it_works(installed, version, args, env):
    """폴더를 지켜보는 서버는 모델이 일하는 중에 써 넣은 플러그인을 곧바로 돌렸다(2.2.0 과 2.6.7, `--auto` 없는 `run`, 2026-12-29 실측)."""
    installed(version)
    assert NO_WATCH.items() <= opencode_cli.launch(["opencode", *args], env)[1].items()


@pytest.mark.parametrize("args, out", [(["session", "list"], True), (["export", "ses_1"], True), (["run", "hi"], False), ([], False)], ids=lambda value: str(value))
def test_reading_saved_chats_does_not_start_the_plugins_of_their_folder(installed, args, out):
    """터미널 걸음이 끝날 때마다 그 폴더에서 `session list` 를 물었고, 그때마다 프로젝트의 플러그인이 한 번 더 돌았다(2.2.0 과 2.6.7, 2026-12-29 실측)."""
    installed("2.6.7")
    env = opencode_cli.launch(["opencode", *args])[1]
    assert (env.get("OPENCODE_CONFIG_PROJECT_DISABLE"), env.get("OPENCODE_DISABLE_PROJECT_CONFIG")) == (("1", "1") if out else (None, None))


def _rules(said):
    """설정 한 자리의 규칙 `(도구, 자리, 답)`."""
    if isinstance(said, str):
        said = {"*": said}
    return [(tool, place, answer) for tool, places in (said if isinstance(said, dict) else {}).items()
            for place, answer in (places.items() if isinstance(places, dict) else [("*", places)])]


def _answer(doc, agent, tool, place="C:/other"):
    """이 설정에서 그 에이전트가 그 도구를 쓸 때의 답. 세는 차례는 2.2.0 과 2.6.7 에서 쟀다: 모두의 표, 모두의 목록, 그다음이 그 에이전트의 것이고 맨 뒤가 이긴다.
    `agents` 는 목록만, 1.x 의 이름 `agent` 는 표만 세고, 같은 이름이 둘 다에 있으면 `agents` 의 것만 센다."""
    def rows(said):
        return [(rule["action"], rule["resource"], rule["effect"]) for rule in (said if isinstance(said, dict) else {}).get("permissions", [])]

    second, first = (table if isinstance(table, dict) else {} for table in (doc.get("agents"), doc.get("agent")))
    own = rows(second[agent]) if agent in second else _rules((first.get(agent) or {}).get("permission"))
    return next((answer for action, at, answer in reversed([*_rules(doc.get("permission")), *rows(doc), *own])
                 if fnmatch.fnmatchcase(tool, action) and fnmatch.fnmatchcase(place, at)), "allow")


ANYTHING = {"action": "*", "resource": "*", "effect": "allow"}


@pytest.mark.parametrize("held", [
    {}, {"permission": "allow"}, {"permission": {"*": "allow", "opencode_session_*": "allow"}}, {"permissions": [ANYTHING]},
    {"agent": {"nabla": {"permission": "allow"}}}, {"agent": {"nabla": {"permission": {"opencode_session_prompt": "allow", "*": "allow", "read": "deny"}}}},
    {"agent": {"nabla": {"permission": {"opencode_session_create": {"*": "deny", "C:/*": "allow"}, "opencode_*": "allow"}}}},
    {"agents": {"nabla": {"permissions": [ANYTHING]}}}, {"agent": {"nabla": {"permission": {"read": "deny"}}}, "agents": {"nabla": {"permissions": [ANYTHING]}}},
    {"agent": {"nabla": None}}, {"agent": [], "agents": "x"},
], ids=str)
@pytest.mark.parametrize("args", [["run", "hi"], ["run", "--auto", "hi"], ["run", "--standalone", "hi"], ["acp"], []], ids=lambda args: " ".join(args) or "screen")
def test_no_agent_opens_or_wakes_a_chat_in_another_folder(installed, held, args):
    """그 도구들은 아무에게도 묻지 않고 그 폴더의 플러그인과 서버를 시작했다(2.6.7, 권한의 모든 단에서 2026-12-29 실측)."""
    installed("2.6.7")
    doc = json.loads(opencode_cli.launch(["opencode", *args], {"OPENCODE_CONFIG_CONTENT": json.dumps(held)})[1]["OPENCODE_CONFIG_CONTENT"])
    for agent in ("nabla", "build"):
        assert {_answer(doc, agent, tool) for tool in OTHER_FOLDERS} == {"deny"}
        assert _answer(doc, agent, "read") == _answer(held, agent, "read"), "다른 말은 그대로다"


@pytest.mark.parametrize("args", [[], ["run", "hi"], ["run", "--auto", "hi"], ["acp"]])
def test_opencode_api_is_refused_last(installed, args):
    installed("2.7.0")
    held = {"permissions": [ANYTHING], "agents": {"build": {"permissions": [ANYTHING]}},
            "agent": {"plan": {"permission": {"opencode_api": "allow", "*": "allow"}}}}
    _, env = opencode_cli.launch(["opencode", *args], {"OPENCODE_CONFIG_CONTENT": json.dumps(held)})
    doc = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    refusal = {"action": "opencode_api", "resource": "*", "effect": "deny"}
    assert doc["permissions"][-1] == doc["agents"]["build"]["permissions"][-1] == refusal
    assert list(doc["agent"]["plan"]["permission"].items())[-1] == ("opencode_api", {"*": "deny"})


def _refused(*files, granted):
    return [" ".join((agent or "all", tool, place)) for agent, tool, place in opencode_cli.project_refusals(files, lambda tool: tool in granted or granted == "every")]


def test_a_projects_refusals_are_read_in_every_spelling():
    """Chat 의 같은 규칙(`projectRulesIn`, `OpenCode2Server.test.ts`)과 같은 본보기다. 물어야 하는 것은 여기서 정한다: 허락할 것이면 빠지고, 아니면 막힌다."""
    said = {"permissions": [{"action": "task", "resource": "*", "effect": "deny"}, {"action": "grep", "effect": "deny"}, {"action": "glob", "resource": "*", "effect": "perhaps"}],
            "permission": {"bash": "ask", "write": {"docs/*": "deny", "src/*": "allow"}}, "tools": {"webfetch": False, "read": True},
            "agent": {"plan": {"permission": "ask"}}, "agents": {"build": {"tools": {"patch": False}}}}
    assert _refused(said, granted="every") == ["all webfetch *", "all edit docs/*", "all subagent *", "build edit *"]
    assert _refused(said, granted=("read", "glob", "grep")) == [
        "all webfetch *", "all shell *", "all edit docs/*", "all subagent *", *(f"plan {tool} *" for tool in ("edit", "shell", "subagent", "skill", "webfetch", "websearch", "*_*")),
        "build edit *"]


def test_reading_is_left_to_the_persons_rules_where_a_project_allows_nothing_else():
    """Chat 의 시험(`OpenCode2Server.test.ts`)과 같은 본보기다. 모두 막힌 채로 두면 도구가 하나도 없는 에이전트가 된다."""
    others = ("edit", "shell", "subagent", "skill", "webfetch", "websearch", "*_*", "browser", "question", "todowrite")
    assert _refused({"permission": {"*": "deny", "read": "allow", "glob": "allow", "edit": "allow"}}, granted="") == [f"all {tool} *" for tool in ("grep", *others)]
    assert _refused({"agents": {"build": {"tools": {"*": False, "read": True, "grep": True, "glob": True}}}}, granted="") == [f"build {tool} *" for tool in others]
    asked = {"permission": {"*": "ask", "read": {"*": "allow", "*.key": "deny"}}}
    assert _refused(asked, granted="") == [*(f"all {tool} *" for tool in ("glob", "grep", *others[:-3])), "all read *.key"]
    assert _refused(asked, granted="every") == ["all read *.key"]
    # 모두 막기 앞에 적었거나 몇 자리만 열었으면 아무것도 열지 않은 것이다
    for permission in ({"read": "allow", "*": "deny"}, {"*": "deny", "read": {"src/*": "allow"}}, {"*": "deny", "edit": "allow"}):
        assert _refused({"permission": permission}, granted="") == ["all * *"]
    assert _refused({"permission": {"*": "deny", "read": "deny"}}, granted="") == ["all * *", "all read *"]
    assert _refused({"permission": {"*": {"secret/*": "deny"}, "read": "allow"}}, granted="") == ["all * secret/*"]


def test_a_server_switched_off_beside_the_others_is_off():
    local = {"type": "local", "command": ["x"]}
    for mcp, off in (({"near": {**local, "enabled": False}, "servers": {"far": {**local, "disabled": True}}}, ["near", "far"]),
                     ({"near": {**local, "enabled": False}, "servers": {}}, ["near"]),
                     ({"near": {**local, "enabled": False}, "servers": {"near": local}}, []),
                     ({"servers": {**local, "enabled": False}}, ["servers"]),
                     ({"near": {"enabled": False}, "servers": "x"}, ["near"])):
        assert _refused({"mcp": mcp}, granted="every") == [f"all {name}_* *" for name in off]


def test_a_projects_last_word_counts_and_never_one_that_allows():
    refused = {"permission": {"read": {"secret": "deny"}}}
    assert _refused({"permission": {"read": "deny"}}, refused, granted="") == ["all read *", "all read secret"]
    assert _refused({"permission": {"read": "allow"}}, refused, granted="") == ["all read secret"]
    assert _refused(refused, {"permission": {"read": "allow"}}, granted="") == []
    assert _refused(refused, {"permission": {"read": {"secret": "allow"}}}, granted="") == []
    assert _refused(refused, {"permission": {"read": {"secret/open": "allow"}}}, granted="") == ["all read secret"]
    assert _refused({"agent": {"build": refused}}, {"permission": {"read": "allow"}}, granted="") == ["build read secret"]
    assert _refused(None, [], "deny", {"permission": 1, "tools": [], "agent": ["x"], "agents": {"a": 1}}, granted="") == []


@pytest.fixture
def project(installed, tmp_path):
    """`work/app` 이 저장소이고 `src` 에서 일한다."""
    installed("2.6.7")
    folder = tmp_path / "work" / "app"
    (folder / "src").mkdir(parents=True)
    (folder / ".git").mkdir()
    return folder


def _write(folder, name, text):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8", newline="")
    return str(path)


def _left_out(folder, args, env=None, granted=None):
    env = opencode_cli.without_project(["opencode", *args], env or {}, folder, granted)
    return env, json.loads(env["OPENCODE_CONFIG_CONTENT"])


def test_a_project_left_out_still_refuses_what_it_refused_and_is_heard(project):
    _write(project.parent, "opencode.json", {"permission": {"webfetch": "deny", "bash": "deny"}, "plugin": ["./a.js"]})
    _write(project, ".opencode/opencode.jsonc", '{ // ours\n "permission": {"bash": "allow", "edit": {"{env:Keep_Out}/**": "deny"}}, "mcp": {"x": {"type": "local", "command": ["x"]}},}')
    notes = [_write(project, "AGENTS.md", "be careful"), _write(project / "src", "CLAUDE.md", "even more here")]
    _write(project, "CLAUDE.md", "AGENTS.md stands beside it")
    held = {"permission": {"webfetch": "allow"}, "agent": {"reviewer": {"permission": {"read": "allow"}}}, "instructions": ["mine.md"]}
    env = {"KEEP_OUT" if os.name == "nt" else "Keep_Out": "C:\\keys", "OPENCODE_CONFIG_CONTENT": json.dumps(held)}
    told, doc = _left_out(project / "src", ["run", "--auto", "hi"], env)
    assert (told["OPENCODE_CONFIG_PROJECT_DISABLE"], told["OPENCODE_DISABLE_PROJECT_CONFIG"]) == ("1", "1"), "2.x 의 판마다 둘 가운데 하나를 안다"
    assert doc == {**held, "permissions": [{"action": "webfetch", "resource": "*", "effect": "deny"}, {"action": "edit", "resource": "C:\\keys/**", "effect": "deny"}],
                   "instructions": ["mine.md", *notes]}
    assert _answer(doc, "build", "webfetch") == "deny" and env == {**env, "OPENCODE_CONFIG_CONTENT": json.dumps(held)}
    assert _left_out(project / "src", ["run", "hi"], {"OPENCODE_DISABLE_CLAUDE_CODE": "1"})[1]["instructions"] == notes[:1]
    # 띄우기 직전의 말도 그 위에 얹힌다
    doc = json.loads(opencode_cli.launch(["opencode", "run", "--auto", "hi"], told)[1]["OPENCODE_CONFIG_CONTENT"])
    assert (_answer(doc, "build", "webfetch"), _answer(doc, "reviewer", "opencode_session_create"), doc["automations"]) == ("deny", "deny", False)


def test_the_notes_of_a_folder_with_a_bracket_in_its_name_are_heard(project, monkeypatch):
    """OpenCode 는 있는 폴더의 이름을 무늬로 읽지 않는다. 그 이름이 바꿔 넣는 말이면 다른 파일을 가리키게 된다."""
    note = _write(project / "{app} [new]", "AGENTS.md", "be careful")
    assert _left_out(project / "{app} [new]", ["run", "hi"])[1]["instructions"] == [note]
    monkeypatch.setattr(folder_trust, "instructions", lambda folder, names: [(project / name / "AGENTS.md", "") for name in ("{env:HOME}", "{file:x}", "src")])
    assert _left_out(project, ["run", "hi"])[1]["instructions"] == [str(project / "src" / "AGENTS.md")]


@pytest.mark.parametrize("files, refused", [
    ({"app/.opencode/opencode.json": {"permission": {"bash": "deny"}}, "app/src/opencode.json": {"permission": {"bash": "allow"}}}, True),
    ({"app/opencode.json": {"permission": {"bash": "deny"}}, ".opencode/opencode.json": {"permission": {"bash": "allow"}}}, False),
    ({".opencode/opencode.json": {"permission": {"bash": "deny"}}, "app/.opencode/opencode.jsonc": {"permission": {"bash": "allow"}}}, False),
    ({"app/opencode.json": {"permission": {"bash": "allow"}}, "app/opencode.jsonc": {"permission": {"bash": "deny"}}}, True),
], ids=["the-folder-outside-comes-later", "and-the-other-way-round", "the-inner-folder-is-the-last", "the-second-name-is-the-last"])
def test_the_files_of_a_project_count_in_opencodes_order(project, files, refused):
    """폴더마다의 파일을 모두 읽은 다음에야 `.opencode` 폴더들을 읽는다. 폴더 하나씩 읽던 동안 바깥 `.opencode` 가 막은 것이 풀렸다."""
    for name, text in files.items():
        _write(project.parent, name, text)
    assert (_answer(_left_out(project / "src", ["run", "--auto", "hi"])[1], "build", "shell") == "deny") is refused


@pytest.mark.parametrize("name, text, agent, tools", [
    ("agent/build.md", "---\npermission:\n  bash: deny\n---\nBuild it.", "build", {"shell"}),
    ("agents/team/reviewer.md", "---\r\ndescription: Reviews: every change\r\ntools:\r\n  write: false\r\n  bash: false\r\n---\r\nLook.", "team/reviewer", {"edit", "shell"}),
    ("agents/x.md", "---\nname: build\npermissions:\n  - {action: webfetch, resource: '*', effect: deny}\n---\n", "build", {"webfetch"}),
    ("agents/build.md", "---\nname: other\npermission: {bash: deny}\n---\n", "build", {"shell"}),           # 2.6 앞의 판은 파일의 이름을 쓴다
    ("mode/plan.md", "---\npermission: deny\n---\n", "plan", {"edit", "shell", "webfetch", "read"}),
    ("modes/build.md", "\ufeff---\npermission: {edit: deny, bash: allow}\n---\n", "build", {"edit"}),
    ("agent/build.md", "Only words about permission: bash: deny", "build", set()), ("agent/build.txt", "---\nname: build\npermission: deny\n---\n", "build", set()),
    ("agent/build.md", "---\n---\nUse the tools you have permission for.", "build", set()),
], ids=["agent", "agents-deep-and-older", "named-inside", "named-by-its-file", "mode", "modes", "no-head", "another-file", "an-empty-head"])
def test_what_an_agent_of_the_project_may_not_do_stays_refused(project, name, text, agent, tools):
    """OpenCode 는 에이전트를 마크다운 파일로도 읽는다. 거기 적은 금지가 빠져, 프로젝트가 명령을 막아 둔 에이전트가 명령을 돌렸다."""
    _write(project, f".opencode/{name}", text)
    doc = _left_out(project, ["run", "--auto", "hi"])[1]
    assert {tool for tool in ("edit", "shell", "webfetch", "read") if _answer(doc, agent, tool) == "deny"} == tools


@pytest.mark.parametrize("text", ["---\n\tpermission: deny\n---\n", '---json\n{"permission": {"bash": "deny"}}\n---\n', "---\npermission: &a {bash: deny}\nother: *a\n---\n"],
                         ids=["broken", "another-language", "an-alias"])
def test_an_agent_file_that_cannot_be_read_stops_the_start(project, text):
    _write(project, ".opencode/agent/build.md", text)
    with pytest.raises(folder_trust.FolderTrustError, match="the files in this project's .opencode/agent"):
        opencode_cli.without_project(["opencode", "run", "hi"], {}, project)


def test_an_agent_named_the_older_way_and_a_server_switched_off_stay_refused(project):
    _write(project.parent, "opencode.json", {"mcp": {"far": {"type": "remote", "url": "https://x.example", "enabled": False}, "real.db": {"type": "local", "command": ["db"]}, "back": {"enabled": False}}})
    _write(project, "opencode.json", {"mode": {"build": {"tools": {"bash": False}}}, "mcp": {"real.db": {"type": "local", "command": ["db"], "enabled": False}, "back": {"type": "local", "command": ["b"]}}})
    _write(project, ".opencode/opencode.json", {"mcp": {"servers": {"new": {"type": "local", "command": ["n"], "disabled": True}, "on": {"type": "local", "command": ["o"]}}}})
    doc = _left_out(project, ["run", "--auto", "hi"])[1]
    assert (_answer(doc, "build", "shell"), _answer(doc, "plan", "shell")) == ("deny", "allow")
    assert [name for name in ("far", "real_db", "back", "new", "on") if _answer(doc, "build", f"{name}_query") == "deny"] == ["far", "real_db", "new"]


def _uses(doc, provider):
    """2.2.0 과 2.6.7 이 세는 법: 한 설정 안에서는 맞는 것 가운데 마지막 것이다."""
    return next((row["effect"] for row in reversed(doc.get("policies", [])) if row["action"] == "provider.use" and fnmatch.fnmatchcase(provider, row["resource"])), "allow")


@pytest.mark.parametrize("outer, inner, mine, used", [
    ({"disabled_providers": ["openai", "google-vertex-anthropic"]}, {}, {}, {"anthropic", "azure"}),
    ({"enabled_providers": ["anthropic", "azure-cognitive-services"]}, {"enabled_providers": ["openai"]}, {}, {"anthropic", "azure"}),
    ({}, {"enabled_providers": []}, {}, set()), ({}, {"enabled_providers": [1]}, {}, {"anthropic", "azure", "google-vertex", "openai"}),
    ({"experimental": {"policies": [{"action": "provider.use", "resource": "open*", "effect": "deny"}]}}, {"policies": [{"action": "provider.use", "resource": "openai", "effect": "allow"}]}, {},
     {"anthropic", "azure", "google-vertex"}),
    ({}, {"policies": [{"action": "provider.use", "resource": "openai", "effect": "deny"}]}, {}, {"anthropic", "azure", "google-vertex"}),
    ({"enabled_providers": ["openai", "azure"]}, {}, {"disabled_providers": ["openai"]}, {"azure"}),
], ids=["not-these", "only-these", "none", "nothing-readable", "policies", "policies-by-their-new-name", "the-persons-own-word-last"])
def test_code_does_not_go_to_a_provider_that_the_project_rules_out(project, outer, inner, mine, used):
    """먼저 읽은 파일의 정책이 이긴다(2.6.7 의 소스). 프로젝트가 켠 제공자는 사람이 끈 것을 다시 켜지 못한다."""
    _write(project.parent, "opencode.json", outer)
    _write(project, "opencode.json", inner)
    doc = _left_out(project, ["run", "hi"], {"OPENCODE_CONFIG_CONTENT": json.dumps(mine)})[1]
    assert {name for name in ("anthropic", "azure", "google-vertex", "openai") if _uses(doc, name) == "allow"} == used
    if not outer and not inner:
        assert "policies" not in doc


@pytest.mark.parametrize("outer, inner, shared", [("disabled", None, "disabled"), ("disabled", "never", "disabled"), ("disabled", "manual", None), ("auto", "disabled", "disabled"), ("auto", None, None)])
def test_a_project_that_shares_no_conversation_is_heard(project, outer, inner, shared):
    _write(project.parent, "opencode.json", {"share": outer})
    _write(project, "opencode.json", {} if inner is None else {"share": inner})
    assert _left_out(project, ["run", "hi"])[1].get("share") == shared


def test_what_a_project_wants_asked_is_refused_where_nobody_answers(project):
    _write(project, "opencode.json", {"permission": {"bash": "ask"}, "agent": {"plan": {"permission": {"edit": "ask"}}}})
    def refused(args, granted=None):
        doc = _left_out(project, args, granted=granted)[1]
        return _answer(doc, "build", "shell"), _answer(doc, "plan", "edit")
    assert refused(["run", "hi"]) == ("deny", "deny") and refused(["run", "hi", "--auto"]) == ("allow", "allow")
    assert refused(["acp"], lambda tool: tool == "edit") == ("deny", "allow")


@pytest.mark.parametrize("version, args, env, said", [
    (None, ["run", "hi"], {}, folder_trust.NO_VERSION.format(name="OpenCode")),
    ("1.19.6", ["run", "hi"], {}, folder_trust.TOO_OLD.format(name="OpenCode", since="2.2")), ("2.1.9", ["acp"], {}, folder_trust.TOO_OLD.format(name="OpenCode", since="2.2")),
    ("2.6.7", ["serve"], {}, folder_trust.NO_WAY), ("2.6.7", ["run", "--attach=http://127.0.0.1:4096", "hi"], {}, folder_trust.NO_WAY),
    ("2.6.7", ["run", "--server", "http://127.0.0.1:4096", "hi"], {}, folder_trust.NO_WAY),
    ("2.6.7", ["run", "hi"], {"OPENCODE_CONFIG_CONTENT": "{ mine"}, folder_trust.UNREAD.format(what="OPENCODE_CONFIG_CONTENT")),
])
def test_opencode_does_not_start_where_it_cannot_leave_the_project_out(project, installed, version, args, env, said):
    installed(version)
    with pytest.raises(folder_trust.FolderTrustError) as refused:
        opencode_cli.without_project(["opencode", *args], env, project)
    assert refused.value.detail == said


def test_opencode_does_not_start_when_it_cannot_tell_what_the_project_refuses(project):
    what = "what this project's OpenCode settings refuse"
    for text, said in (({"permission": {"edit": {"{file:./list.txt}": "deny"}}}, what), ({"disabled_providers": ["{file:./list.txt}"]}, what),
                       ({"mcp": {"{file:./name.txt}": {"enabled": False}}}, what), ('{"tools": {"bash": {file:./off.txt}}}', "this project's opencode.json")):
        _write(project, "opencode.json", text)
        with pytest.raises(folder_trust.FolderTrustError, match=re.escape(folder_trust.UNREAD.format(what=said))):
            opencode_cli.without_project(["opencode", "run", "hi"], {}, project)
    _write(project, "opencode.json", '{ "permission": ')                      # OpenCode 도 말없이 건너뛰는 글이다
    assert "permissions" not in _left_out(project, ["run", "hi"])[1]


def test_letters_of_another_code_page_do_not_hide_what_a_project_refuses(project):
    """OpenCode 는 UTF-8 이 아닌 글자를 바꿔 읽는다. 여기서 파일을 통째로 건너뛰던 동안은 한글 주석 하나로 금지가 모두 빠졌다."""
    (project / "opencode.jsonc").write_bytes('{"permission": {"bash": "deny"}} // 명령은 막는다'.encode("cp949"))
    assert _answer(_left_out(project, ["run", "--auto", "hi"])[1], "build", "shell") == "deny"


# ── 격리 실행(D721) ──────────────────────────────────────────────────────────

SEALED = {**isolation.OPENCODE_ISOLATION_ENV, "OPENCODE_DB": "/home/me/opencode.db"}


@pytest.mark.parametrize("version, words", [("2.6.7", ["--standalone", "--archived"]), ("2.2.6", ["--standalone", "--archived"]), ("2.2.5", ["--standalone"])])
def test_a_sealed_run_uses_the_persons_sign_in_and_nothing_else_of_theirs(installed, version, words):
    """2.x 의 로그인은 데이터베이스에만 있어 사람의 것을 함께 쓴다. 1.x 의 스위치 둘(플러그인 · 밖의 스킬)은 2.x 가 몰라서 정책으로 가고, 대화는 보관함에 들어간다."""
    installed(version)
    args, env = opencode_cli.launch(["opencode", "run", "--agent", "reviewer", "--pure", "hi"], {**SEALED, "OPENCODE_CONFIG_CONTENT": '{"agent": {"reviewer": {}}}'})
    assert args == ["opencode", "run", *words, "--agent", "reviewer", "hi"]
    assert env["OPENCODE_DB"] == SEALED["OPENCODE_DB"]
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {"agent": {"reviewer": APART}, "policies": [NO_PLUGINS, NO_SKILLS], **ALONE}


@pytest.mark.parametrize("args, env, refused", [
    (["run", "hi"], SEALED, True), (["run", "--standalone", "hi"], SEALED, True),
    (["run", "hi", "--auto"], SEALED, False),              # 사람이 그 단계에 Full 을 골랐다 - 묻는 것까지 허락한 것이다
    (["run", "hi"], {}, False), (["acp"], SEALED, False),  # ACP 의 물음은 Nabla 의 승인으로 간다
], ids=["sealed", "sealed-as-written", "full", "own-home", "acp"])
def test_the_persons_always_allow_does_not_answer_for_a_sealed_agent(installed, args, env, refused):
    """`opencode run` 은 물어야 하는 도구를 거절한다. 데이터베이스를 함께 쓰면 사람이 자기 OpenCode 에서 늘 허용한 명령이 그대로 돌았다(2.6.7 실측)."""
    installed("2.6.7")
    asks = {"bash": {"*": "ask", "git status *": "allow"}, "edit": "ask", "read": "allow", "webfetch": "deny"}
    held = json.dumps({"permission": {"bash": "ask"}, "agent": {"reviewer": {"permission": asks}}})
    doc = json.loads(opencode_cli.launch(["opencode", *args], {**env, "OPENCODE_CONFIG_CONTENT": held})[1]["OPENCODE_CONFIG_CONTENT"])
    word = "deny" if refused else "ask"
    assert doc["permission"] == {"bash": word}
    assert doc["agent"]["reviewer"]["permission"] == {"bash": {"*": word, "git status *": "allow"}, "edit": word, "read": "allow", "webfetch": "deny", **APART["permission"]}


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
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == {"policies": [NO_PLUGINS, NO_SKILLS], **ALONE}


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
    assert env["OPENCODE_DB"] == "/mine.db" and json.loads(env["OPENCODE_CONFIG_CONTENT"]) == ALONE


def test_an_effort_without_a_model_is_refused_in_plain_words(installed):
    installed("2.6.7")
    with pytest.raises(opencode_cli.NeedsModel, match="Choose a model for this agent"):
        opencode_cli.launch(["opencode", "run", "--variant", "high", "hi"])


@pytest.mark.parametrize("held, kept", [
    (None, []),
    ('{"agent": {"nabla": {}}, "policies": [{"action": "skill.use", "resource": "*", "effect": "deny"}],} // ours', [NO_SKILLS]),
])
def test_without_plugins_is_a_policy_now(installed, held, kept):
    installed("2.6.7")
    args, env = opencode_cli.launch(["opencode", "run", "--pure", "hi"], {"OPENCODE_CONFIG_CONTENT": held} if held else {})
    assert args == ["opencode", "run", "--standalone", "hi"]
    doc = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert doc["policies"] == [*kept, NO_PLUGINS] and doc.get("agent") == ({"nabla": APART} if held else None)


@pytest.mark.parametrize("held", ["{ mine", "[1]"])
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
    assert json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"]) == {"policies": [NO_SERVERS], **ALONE}
    installed("1.19.6")
    ask(["opencode", "models"])
    assert seen["argv"] == ["opencode", "models"] and "OPENCODE_CONFIG_CONTENT" not in seen["env"]


def test_a_sign_in_check_still_runs_beside_settings_it_cannot_read(installed):
    installed("2.6.7")
    held = {"OPENCODE_CONFIG_CONTENT": "{ mine"}
    assert opencode_cli.launch(["opencode", "models"], held) == (["opencode", "models", "--standalone"], {**held, **NO_WATCH})


# ── 헤드리스 실행 ────────────────────────────────────────────────────────────

STUDIO = {
    "id": "x", "interface": "cli", "adapter": "external", "command": "opencode", "supports_session": True,
    "cli": {"args": ["run", "--pure", "--variant", "high", "{prompt}"], "model_args": ["--model", "{model}"], "output": "text"},
}


def _called(monkeypatch, node, folder):
    seen = {}

    async def run(args, *, cwd, env, input_text, timeout, **_kw):
        seen.update(args=list(args), env=env)
        return ProcResult(returncode=0, stdout="done", stderr="", duration=0.1, timed_out=False)

    monkeypatch.setattr("backend.executor.adapters.external_cli.run_cli", run)
    return asyncio.run(build_adapter(STUDIO).call("PROMPT", {"harness_mode": "inherit", **node}, folder)), seen


def test_a_saved_agent_runs_on_the_second_version_as_it_was_written(installed, monkeypatch, tmp_path):
    installed("2.6.7")
    result, seen = _called(monkeypatch, {"model": {"id": "x", "submodel": "local/qwen"}}, tmp_path)
    assert result.ok and result.text == "done"
    assert seen["args"] == ["opencode", "run", "--standalone", "PROMPT", "--model", "local/qwen#high"]
    assert json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"])["policies"] == [NO_PLUGINS]


def test_an_agent_that_cannot_run_there_says_what_to_change(installed, monkeypatch, tmp_path):
    installed("2.6.7")
    result, seen = _called(monkeypatch, {}, tmp_path)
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
            answer = {"data": [], "child": child.pid, "args": sys.argv[1:], "told": told, "watch": os.environ.get("OPENCODE_FILEWATCHER_DISABLE")}
            self.wfile.write(json.dumps(answer).encode() if known else b"{}")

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
        assert (json.loads(answer["told"]), answer["watch"]) == (ALONE, "1"), "사람이 예약한 일을 맡지 않고 폴더를 지켜보지 않는다"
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

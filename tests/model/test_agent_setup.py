"""설치 · 갱신 창의 계획(D519) — 문장은 고정 표에서만, 사용자의 셸에 `-Command` 로, 실행 정책 · 프로필 플래그 없이 넘긴다.

실 PTY · 실 설치 · 실 CLI 는 열지 않는다(`term.open_session` · `installed_path` · `_version_text` 를 갈아끼운다).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend import agent_setup, harness_probe
from backend.agent_installers import CATALOG, UPDATE_COMMANDS
from backend.terminal import session as term

ROWS = {r["id"]: r for r in CATALOG}
REAL_HELP_TEXT = agent_setup._help_text           # conftest 가 시험마다 봉인하기 전의 진짜 읽기(수집 때 잡는다)


@pytest.fixture
def setup_world(monkeypatch):
    from backend import hostpath
    from backend.executor.adapters import cli_common

    opened, refreshed = [], []
    monkeypatch.setattr(agent_setup, "WINDOWS", True)
    monkeypatch.setattr(agent_setup.harness_catalog, "installed_path", lambda cmd: f"C:/official/{cmd}.exe")
    monkeypatch.setattr(cli_common, "clean_env", lambda: {"PATH": "test-path"})
    monkeypatch.setattr(hostpath, "refresh_path", lambda: refreshed.append(True))
    monkeypatch.setattr(term, "open_session", lambda argv, **kwargs: opened.append((argv, kwargs)) or object())
    # 갱신 전 지원 확인(리뷰 P1)이 읽는 도움말 — 표의 모든 갱신 낱말을 그 행의 명령 절에 적은 요즘 판의 모양(argparse 의 Hermes 는 positional arguments)
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env: "Commands:\n  update     Update it\n  upgrade    Upgrade it\n\n"
                        "positional arguments:\n  {chat,update}\n")
    return {"opened": opened, "refreshed": refreshed}


def test_install_runs_the_fixed_windows_sentence_in_the_users_powershell(setup_world):
    plan = agent_setup.plan("codex", "install")
    assert plan.argv == ("powershell", "-NoLogo", "-Command", ROWS["codex"]["windows"])
    assert plan.command == ROWS["codex"]["windows"] and plan.source == ROWS["codex"]["source"]
    assert plan.cwd == Path.home() and plan.env == {"PATH": "test-path"}
    assert plan.label == "Install · Codex" and plan.action == "install" and plan.harness_id == "codex"
    assert setup_world["refreshed"], "방금 깐 node 의 npm 을 찾게 저장된 PATH 를 다시 읽는다"
    assert setup_world["opened"] == []                       # 계획을 세우는 것만으로는 아무것도 열리지 않는다


@pytest.mark.parametrize("hid", [r["id"] for r in CATALOG if r.get("windows")])
def test_the_sentence_reaches_the_shell_exactly_as_the_table_has_it(setup_world, hid):
    """문장 앞뒤에 실행 정책 · 프로필 같은 플래그를 더하지 않는다 — 사람이 그 셸에 직접 칠 때와 같은 조건이다(aider 처럼 문서의 문장 자체에 든 것은 그대로)."""
    plan = agent_setup.plan(hid, "install")
    assert list(plan.argv) == ["powershell", "-NoLogo", "-Command", ROWS[hid]["windows"]]


@pytest.mark.parametrize("hid", sorted(UPDATE_COMMANDS))
def test_update_runs_the_documented_self_update_command(setup_world, hid):
    plan = agent_setup.plan(hid, "update")
    assert plan.argv[-1] == UPDATE_COMMANDS[hid][0] and plan.source == UPDATE_COMMANDS[hid][1]
    assert plan.label == f"Update · {ROWS[hid]['name']}"


# 옛 Codex(v0.100 대)의 도움말 — `update` 하위 명령이 없다. 그 판은 `codex update` 의 낱말을 첫 프롬프트로 받아 모델 대화를 시작할 수 있다(리뷰 P1)
OLD_CODEX_HELP = """Codex CLI

Usage: codex [OPTIONS] [PROMPT]
       codex [OPTIONS] <COMMAND> [ARGS]

Commands:
  exec        Run Codex non-interactively [aliases: e]
  login       Manage login
  logout      Remove stored authentication credentials
  mcp         [experimental] Run Codex as an MCP server and manage MCP servers
  help        Print this message or the help of the given subcommand(s)

Arguments:
  [PROMPT]  Optional user prompt to start the session
"""


def test_an_old_version_without_the_update_command_is_never_run(setup_world, monkeypatch):
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env: OLD_CODEX_HELP)
    with pytest.raises(ValueError, match="This version of Codex has no `update` command"):
        agent_setup.plan("codex", "update")
    assert setup_world["opened"] == []


def test_an_unreadable_help_refuses_the_update(setup_world, monkeypatch):
    seen = []
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env: seen.append((path, env)) or "  \n")
    with pytest.raises(ValueError, match="could not read Codex's help"):
        agent_setup.plan("codex", "update")
    assert seen == [("C:/official/codex.exe", {"PATH": "test-path"})]       # 그 행이 찾은 실행 파일을 clean_env 로 읽는다
    assert setup_world["opened"] == []


def test_install_does_not_read_the_help(setup_world, monkeypatch):
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env: pytest.fail("install must not run the CLI"))
    agent_setup.plan("codex", "install")


def test_the_help_is_read_with_a_fixed_argv_outside_the_home_tree(monkeypatch):
    """`<CLI> --help` 한 줄 — 모델을 부르지 않는 고정 argv, 홈 트리 밖의 스크래치 폴더(불변식 7), 시간 상한, stdout 과 stderr 둘 다(OpenCode 는 stderr 로 낸다)."""
    import subprocess

    from backend.executor.adapters import cli_common

    seen = []

    def fake_run_sync(argv, *, timeout, env=None, cwd=None):
        seen.append((argv, timeout, env, Path(cwd)))
        return subprocess.CompletedProcess(argv, 0, "Commands:\n  update  Update it\n", "warning: on stderr\n")

    monkeypatch.setattr(cli_common, "run_sync", fake_run_sync)
    text = REAL_HELP_TEXT("C:/official/codex.exe", {"PATH": "x"})
    assert "update  Update it" in text and "warning: on stderr" in text
    (argv, timeout, env, cwd), = seen
    assert argv == ["C:/official/codex.exe", "--help"] and timeout == agent_setup.HELP_TIMEOUT and env == {"PATH": "x"}
    assert Path.home() not in cwd.parents and cwd != Path.home()


@pytest.mark.parametrize("error", [OSError("missing"), RuntimeError("unsafe shim"), ValueError("bad"), "timeout"])
def test_a_help_that_cannot_be_read_is_an_empty_string(monkeypatch, error):
    import subprocess

    from backend.executor.adapters import cli_common

    def fake_run_sync(argv, *, timeout, env=None, cwd=None):
        raise subprocess.TimeoutExpired(argv, timeout) if error == "timeout" else error

    monkeypatch.setattr(cli_common, "run_sync", fake_run_sync)
    assert REAL_HELP_TEXT("C:/official/codex.exe", {}) == ""


# 갱신 안내가 붙은 옛 Codex 의 도움말 — 명령 절에는 여전히 `update` 가 없다. 절을 가리지 않던 판정은 이 한 줄의 첫 낱말을 하위 명령으로 읽었다(PR #284 병합 뒤 리뷰 P1)
OLD_CODEX_HELP_WITH_NOTICE = OLD_CODEX_HELP.replace("Codex CLI\n", "Codex CLI\nUpdate available: install the latest package.\n", 1)
# 설명을 줄바꿈한 다음 줄에 고름 목록이 있는 도움말 — 최상위 `update` 는 없다. 절 안의 어느 줄이든 `{…}` 를 세던 판정은 이것을 지원으로 읽었다(PR #291 리뷰 P1, 리뷰어의 재현 그대로)
CHOICES_IN_A_DESCRIPTION = ("Commands:\n  exec        Run non-interactively; allowed modes:\n                {new,update}\n"
                            "  help        Print help\n")
HERMES = "positional arguments:"
OPENCODE = ("Commands:", "SUBCOMMANDS")            # 1.x 와 2.x 는 절 머리가 다르다
OPENCODE_1 = ("Commands:\n  opencode completion          generate shell completion script\n"
              "  opencode providers           manage AI providers and credentials                   [aliases: auth]\n"
              "  opencode upgrade [target]    upgrade opencode to the latest or a specific version\n\nOptions:\n  -h, --help          show help\n")
OPENCODE_2 = ("FLAGS\n  --standalone            Run with a private server instead of the background service\n  --continue, -c          Continue the last session\n\n"
              "SUBCOMMANDS\n  upgrade, update    Upgrade OpenCode to the latest or a specific version\n"
              "  uninstall          Uninstall OpenCode, keeping session data, configuration, and state\n  reload             Reload configuration\n")


# 이 PC 에 깔린 판들의 `--help` 원문 조각(2026-10-29, 갱신 표의 열 행 전부) — 그 CLI 의 명령 절 안의 여러 항목 모양과, 근거가 아닌 줄
@pytest.mark.parametrize("help_text, binary, word, section, expected", [
    ("Commands:\n  update            Update Codex to the latest version\n", "codex", "update", "Commands:", True),
    ("Commands:\n  upgrade|update [options]      Upgrade Kimi Code to the latest version.\n", "kimi", "upgrade", "Commands:", True),
    (OPENCODE_1, "opencode", "upgrade", OPENCODE, True),                  # 1.19.6, stderr 로 낸다
    (OPENCODE_1, "opencode", "update", OPENCODE, False),                  # 1.x 에는 이 별칭이 없다
    (OPENCODE_2, "opencode", "upgrade", OPENCODE, True),                  # 2.6.7(2026-12-27) - 별칭을 쉼표로 잇는다
    (OPENCODE_2, "opencode", "update", OPENCODE, True),
    (OPENCODE_2, "opencode", "continue", OPENCODE, False),                # 다른 절의 플래그다
    (OPENCODE_2.replace("  upgrade, update    ", "  reinstall          "), "opencode", "upgrade", OPENCODE, False),
    (f"{HERMES}\n  {{chat,model,setup,login,logout,auth,status,update}}\n", "hermes", "update", HERMES, True),
    (f"{HERMES}\n  {{chat,model}}\n    model               Select default model and provider\n    update              Update Hermes Agent to the latest version\n",
     "hermes", "update", HERMES, True),                                   # argparse 의 항목 줄(고름 목록보다 깊게 들여 쓴다)
    ("Commands:\n  update|upgrade                        Check for updates and install if\n"
     "                                        update through the package manager\n", "claude", "update", "Commands:", True),
    ("Commands:\n  update                      Update Cursor Agent to the latest version\n", "cursor-agent", "update", "Commands:", True),
    ("Commands:\n  update     Check for updates and optionally install them\n", "devin", "update", "Commands:", True),
    ("Commands:\n  update [options]                          Check for and install Droid updates\n", "droid", "update", "Commands:", True),
    ("Commands:\n  update       Check for updates or install a specific version\n", "grok", "update", "Commands:", True),
    ("Commands:\n  update    Update Prime Agent\n", "prime-agent", "update", "Commands:", True),
    (OLD_CODEX_HELP, "codex", "update", "Commands:", False),
    (OLD_CODEX_HELP_WITH_NOTICE, "codex", "update", "Commands:", False),      # 절 밖의 갱신 안내
    ("Commands:\n  exec        Run Codex non-interactively\n  Update available: install the latest package.\n",
     "codex", "update", "Commands:", False),                              # 절 안이라도 항목의 꼴이 아니다(낱말 뒤 한 칸 띄움)
    ("Commands:\n  exec        Run Codex non-interactively and\n      update the session when it finishes\n",
     "codex", "update", "Commands:", False),                              # 얕게 줄바꿈한 설명 — 첫 항목과 들여쓰기가 다르다
    ("Commands:\n  exec        Run it\n\nExamples:\n  codex update        Update Codex\n", "codex", "update", "Commands:", False),   # 예시 절
    ("Commands:\n  update     Update it\n", "hermes", "update", HERMES, False),          # 그 CLI 의 명령 절이 아니다
    (f"usage: hermes {{chat,update}}\n\n{HERMES}\n  {{chat}}\n", "hermes", "update", HERMES, False),   # 사용법 줄의 고름 목록
    # 고름 목록은 그 절의 첫 줄(argparse 의 최상위 하위 명령 목록 자리)일 때만이다 — 설명을 줄바꿈한 다음 줄의 `{…}` 는 하위 명령이 아니다(PR #291 리뷰 P1)
    (CHOICES_IN_A_DESCRIPTION, "codex", "update", "Commands:", False),
    ("Commands:\n  exec        Run it\n  {new,update}\n", "codex", "update", "Commands:", False),       # 첫 항목 뒤의 `{…}` 줄
    (f"{HERMES}\n  {{chat,model}}\n    model               Pick a mode, one of\n                        {{fast,update}}\n",
     "hermes", "update", HERMES, False),                                  # argparse 하위 명령 설명 속의 고름 목록
    ("Commands:\n  plugins    Manage plugins (install, list, info, update, remove)\n", "devin", "update", "Commands:", False),   # 설명 속 낱말
    ("Options:\n  --model <name>\n                                        update through the package manager\n", "claude", "update", "Commands:", False),
    ("Commands:\n  updates     Show recent updates\n", "x", "update", "Commands:", False),
    ("Run `x update` to update.\n", "x", "update", "Commands:", False),
    ("", "codex", "update", "Commands:", False),
])
def test_update_supported_reads_the_command_list_not_the_prose(help_text, binary, word, section, expected):
    """그 CLI 의 명령 절 안에 항목으로 적힌 것만 센다 — 절 밖의 갱신 안내 · 예시 · 사용법 줄, 줄바꿈한 설명, 비슷한 낱말, 문장 속 언급은 지원의 근거가 아니다."""
    assert agent_setup.update_supported(help_text, binary, word, section) is expected


@pytest.mark.parametrize("help_text", [OPENCODE_1, OPENCODE_2], ids=["1.x", "2.x"])
def test_opencode_is_updated_in_both_major_versions(setup_world, monkeypatch, help_text):
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env: help_text)
    assert agent_setup.plan("opencode", "update").command == "opencode upgrade"


def test_an_update_notice_on_an_old_version_never_runs_the_update(setup_world, monkeypatch):
    """리뷰가 재현한 길 그대로 — 옛 Codex 의 도움말에 갱신 안내 한 줄이 붙어도 `codex update` 를 실행하지 않는다(그 판에서는 모델 프롬프트가 된다)."""
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env: OLD_CODEX_HELP_WITH_NOTICE)
    with pytest.raises(ValueError, match="This version of Codex has no `update` command"):
        agent_setup.plan("codex", "update")
    assert setup_world["opened"] == []


def test_a_choices_list_inside_a_description_never_runs_the_update(setup_world, monkeypatch):
    """리뷰가 재현한 길 그대로 — 설명 속의 `{new,update}` 만 있는 도움말로는 `codex update` 를 실행하지 않는다(그 판에서는 모델 프롬프트가 된다)."""
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env: CHOICES_IN_A_DESCRIPTION)
    with pytest.raises(ValueError, match="This version of Codex has no `update` command"):
        agent_setup.plan("codex", "update")
    assert setup_world["opened"] == []


def test_a_help_that_exits_with_an_error_is_unreadable(monkeypatch):
    """실패한 `--help` 의 출력은 근거가 아니다 — 0 이 아닌 종료 코드면 stdout 에 명령 목록처럼 보이는 글이 있어도 빈 문자열이고, 창은 실행하지 않는다."""
    import subprocess

    from backend.executor.adapters import cli_common

    monkeypatch.setattr(cli_common, "run_sync", lambda argv, *, timeout, env=None, cwd=None: subprocess.CompletedProcess(
        argv, 2, "Commands:\n  update  Update it\n", "error: unexpected argument '--help' found\n"))
    assert REAL_HELP_TEXT("C:/official/codex.exe", {}) == ""


def test_a_failed_help_refuses_the_update(setup_world, monkeypatch):
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env: "")
    with pytest.raises(ValueError, match="could not read Codex's help"):
        agent_setup.plan("codex", "update")
    assert setup_world["opened"] == []


def test_every_update_row_names_the_help_section_measured_for_it():
    """판정의 근거가 되는 절은 행마다 고정이다(이 PC 의 판에서 2026-10-29 에 잰 머리) — 나머지는 `Commands:`, argparse 의 Hermes 는 `positional arguments:`, OpenCode 는 두 판의 것 둘."""
    sections = {hid: entry[2] for hid, entry in UPDATE_COMMANDS.items()}
    assert sections == {hid: {"hermes": HERMES, "opencode": OPENCODE}.get(hid, "Commands:") for hid in UPDATE_COMMANDS}


def test_the_help_section_header_must_start_the_line():
    """머리는 들여쓰기 없는 줄이어야 한다 — 설명 속의 `Commands:` 낱말이 절을 열지 않는다."""
    text = "Options:\n  --list   Commands:\n  update   Update it\n"
    assert agent_setup.update_supported(text, "x", "update") is False


def test_update_needs_the_cli_installed_first(setup_world, monkeypatch):
    monkeypatch.setattr(agent_setup.harness_catalog, "installed_path", lambda cmd: None)
    with pytest.raises(ValueError, match="Install Codex first"):
        agent_setup.plan("codex", "update")
    assert setup_world["opened"] == []


@pytest.mark.parametrize("hid, action, error", [
    ("no-such-cli", "install", KeyError),
    ("codex", "delete", ValueError),
    ("codex", None, ValueError),
    (None, "install", KeyError),
])
def test_unknown_rows_and_actions_are_refused(setup_world, hid, action, error):
    with pytest.raises(error):
        agent_setup.plan(hid, action)
    assert setup_world["opened"] == []


def test_rows_without_a_documented_sentence_point_to_the_guide(setup_world):
    """Antigravity 의 공식 문서에는 갱신 명령이 없다(백그라운드 자기 갱신기) — 짐작한 `agy update` 를 싣지 않는다."""
    assert "antigravity" not in UPDATE_COMMANDS
    with pytest.raises(ValueError, match="no documented update command"):
        agent_setup.plan("antigravity", "update")
    with pytest.raises(ValueError, match="no documented install command"):
        agent_setup.plan("claude-agent-teams", "install")


def test_a_sentence_with_control_characters_is_refused(setup_world, monkeypatch):
    rows = [dict(r, windows="npm install -g x\r\nrm -rf ~") if r["id"] == "codex" else r for r in CATALOG]
    monkeypatch.setattr(agent_setup, "CATALOG", tuple(rows))
    with pytest.raises(ValueError, match="Invalid setup command"):
        agent_setup.plan("codex", "install")


def test_start_opens_a_plain_terminal_session_not_a_login(setup_world):
    plan = agent_setup.plan("claude", "update")
    agent_setup.start(plan, cols=90, rows=30)
    (argv, kwargs), = setup_world["opened"]
    assert argv == list(plan.argv)
    # 끝난 뒤의 결과를 Reconnect 가 다시 읽게 보관 기한을 준다(PR #284 리뷰) — 그 밖에는 보통 세션 그대로다
    assert kwargs == {"cwd": Path.home(), "env": {"PATH": "test-path"}, "label": "Update · Claude Code", "cols": 90, "rows": 30,
                      "keep_exited": agent_setup.EXIT_KEEP, "keep_background": True, "load_exempt": True}
    assert "login" not in kwargs                      # 자격을 다루지 않는다 — 로그인 표지가 없는 보통 세션이다


def test_start_defaults_to_the_terminal_default_size(setup_world):
    agent_setup.start(agent_setup.plan("codex", "install"))
    (_, kwargs), = setup_world["opened"]
    assert (kwargs["cols"], kwargs["rows"]) == (term.DEFAULT_COLS, term.DEFAULT_ROWS)


def test_other_systems_take_the_unix_sentence_through_a_login_shell(setup_world, monkeypatch):
    monkeypatch.setattr(agent_setup, "WINDOWS", False)
    monkeypatch.setenv("SHELL", "/bin/bash")
    plan = agent_setup.plan("kimi", "install")
    assert plan.argv == ("/bin/bash", "-lc", ROWS["kimi"]["unix"])
    assert ROWS["kimi"]["unix"] != ROWS["kimi"]["windows"]


def test_offer_lists_both_sentences_and_the_guide(setup_world):
    assert agent_setup.offer("codex") == {"harness_id": "codex", "name": "Codex", "install": ROWS["codex"]["windows"],
                                          "update": "codex update", "guide": ROWS["codex"]["source"], "note": None}
    assert agent_setup.offer("antigravity")["update"] is None
    # 행의 경고 한 줄(D523)이 창에 간다 — Hermes 가 먼저 있어야 하는 oh-my-hermes
    assert "Needs Hermes first" in agent_setup.offer("oh-my-hermes")["note"]
    assert agent_setup.offer("no-such-cli") is None and agent_setup.offer(None) is None


def test_an_npm_install_says_when_node_is_missing(setup_world, monkeypatch):
    """새 PC 에는 Node.js 가 없다. `npm` 으로 까는 행은 누르기 전에 그렇다고 말하고, 제 설치 프로그램이 있는 행(Claude Code, Codex)은 아무 말이 없다."""
    assert agent_setup.offer("opencode")["note"] is None
    monkeypatch.setattr(agent_setup.harness_catalog, "installed_path", lambda cmd: None)
    assert agent_setup.offer("opencode")["note"] == agent_setup.NEEDS_NODE and len(agent_setup.NEEDS_NODE) <= 140
    assert [agent_setup.offer(hid)["note"] for hid in ("claude", "codex", "antigravity")] == [None, None, None]


@pytest.mark.parametrize("system", ["windows", "unix"])
def test_the_agents_a_new_person_starts_with_install_without_node(system):
    """첫 화면이 권하는 셋은 만든 회사의 설치 프로그램으로 깐다. Codex 의 것은 끝에 "Start Codex now?" 를 물어, 묻지 않게 하는 변수를 함께 준다."""
    for hid in ("claude", "codex", "antigravity"):
        assert "npm" not in ROWS[hid][system] and "https://" in ROWS[hid][system]
    assert "CODEX_NON_INTERACTIVE" in ROWS["codex"][system]


def test_version_reads_the_cli_through_the_probes_sealed_seam(setup_world, monkeypatch):
    seen = []
    monkeypatch.setattr(harness_probe, "_version_text", lambda command, env, cwd: seen.append((command, env, cwd)) or "codex-cli 0.165.0\n")
    assert agent_setup.version("codex") == {"harness_id": "codex", "installed": True, "path": "C:/official/codex.exe", "version": "0.165.0"}
    assert seen == [("C:/official/codex.exe", {"PATH": "test-path"}, Path.home())]
    assert setup_world["refreshed"], "설치 프로그램이 PATH 에 더한 폴더를 설치 뒤의 판 읽기가 본다(스캔과 같은 답)"
    monkeypatch.setattr(agent_setup.harness_catalog, "installed_path", lambda cmd: None)
    assert agent_setup.version("codex") == {"harness_id": "codex", "installed": False, "path": None, "version": None}
    with pytest.raises(KeyError):
        agent_setup.version("no-such-cli")


# ── 표 자체 ─────────────────────────────────────────────────────────────
def test_every_update_sentence_belongs_to_a_catalog_row_and_runs_that_rows_cli():
    """갱신 문장은 그 행이 찾는 실행 파일로 시작한다 — 다른 CLI 를 갱신하는 문장이 끼면 창이 엉뚱한 프로그램을 돌린다."""
    for hid, (command, source, section) in UPDATE_COMMANDS.items():
        assert hid in ROWS, hid
        assert command.strip() == command and not any(ord(c) < 32 for c in command)
        heads = (section,) if isinstance(section, str) else section
        assert source.startswith("https://") and heads and all(head.endswith(":") or head.isupper() for head in heads)
        assert command.split()[0] == ROWS[hid]["bins"][0], (hid, command)

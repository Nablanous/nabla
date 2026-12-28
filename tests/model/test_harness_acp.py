"""Nabla 가 스스로 띄우는 ACP 하네스의 고정 표와 판정(`backend/harness_acp.py`, D880) - 어느 프로그램에 어느 키를 넘기고, 어느 Node 로 돌리는가.

설치본은 임시 폴더의 가짜(`tests/_fake_harness.py`)이고 PATH 조회는 갈아 끼운다. 이 PC 의 dsh · Node · 사용자 환경 변수 · 키링 · `~/.dsh` 를 읽지 않는다. 키는
지어낸 글이다.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from _fake_app_secrets import FakeAppSecrets
from _fake_harness import EVENTS, PROOF, SERVER, UPLOADS, base, install, on_path
from backend import chat_engine_supervisor, harness_acp, harness_launch, hostpath, provider_keys, storage
from backend.harness_acp import LaunchProblem

DSH = harness_acp.HARNESSES["dsh"]
KEY = "sk-test-NOT-A-REAL-KEY-" + "4c1e"


@pytest.fixture
def keyring(monkeypatch, tmp_path):
    secrets = FakeAppSecrets()
    monkeypatch.setattr(provider_keys, "_module", lambda: secrets)
    monkeypatch.setattr(provider_keys, "_SUPPLIED", set())
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    return secrets


def keep(secrets, root, value=KEY):
    """키링에 키 하나를 둔다 - 제품의 저장 길(`provider_keys.put`)로."""
    provider_keys.put("DEEPSEEK_API_KEY", value, root=root)


# ── 어느 프로그램인가 ───────────────────────────────────────────────────────
@pytest.mark.parametrize("command", ["dsh", " dsh ", "DSH", "dsh.cmd", r"C:\Users\a\AppData\Roaming\npm\dsh.CMD", "/usr/local/bin/dsh", "dsh.exe", "dsh.ps1"])
def test_a_command_is_recognized_by_its_program_name(command):
    assert harness_acp.by_command(command) is DSH


@pytest.mark.parametrize("command", [None, "", "  ", 3, "dsh2", "my-dsh", "dsh.js", "claude", "dsh/other"])
def test_other_commands_are_not_the_harness(command):
    assert harness_acp.by_command(command) is None


def test_teams_stay_closed_by_the_command_whatever_the_row_says():
    why = harness_acp.teams_refusal({"id": "mine", "command": "dsh", "capabilities": {"permission": "enforced"}, "adapter": "acp"})
    assert why == "DeepSeek works in Chat. Teams and routines can't use it yet."
    assert harness_acp.teams_refusal({"command": r"D:\tools\dsh.cmd"}) == why
    # 다른 프로그램을 거쳐 띄우게 고쳐 적은 행
    for command, args in (("npx", ["-y", "@deepseek-ai/dsh@0.3.0", "--profile", "acp"]), ("cmd", ["/c", "dsh --profile acp"]), ("cmd", ["/c", "dsh.cmd"]),
                          ("node", [r"C:\npm\node_modules\@deepseek-ai\dsh\lib\bin.js", "--profile", "acp"])):
        assert harness_acp.teams_refusal({"command": command, "acp": {"args": args}}) == why, (command, args)
        assert harness_acp.teams_refusal({"command": command, "args": args}) == why, (command, args)
    assert harness_acp.teams_refusal({"command": "dsh --profile acp"}) == why
    assert harness_acp.teams_refusal({"command": "npx", "acp": {"args": ["-y", "kimi-code", "acp"]}, "args": None}) is None
    assert harness_acp.teams_refusal({"command": "kimi"}) is None
    assert harness_acp.teams_refusal(None) is None and harness_acp.teams_refusal("dsh") is None


def test_only_the_named_npm_package_is_the_harness(tmp_path, monkeypatch):
    """리눅스에는 `dsh` 라는 다른 프로그램(분산 셸)이 있다 - 이름만 같은 프로그램에 키를 넘기지 않는다."""
    mine, other = install(tmp_path / "mine"), install(tmp_path / "other", package="dsh-acp")
    on_path(monkeypatch, node=sys.executable)
    script = harness_acp.script_of(DSH, mine)
    assert script is not None and script.name == "bin.js" and script.is_file()
    assert harness_acp.script_of(DSH, other) is None
    plain = tmp_path / ("dsh.exe" if os.name == "nt" else "dsh")
    plain.write_bytes(b"#!/bin/sh\n")
    assert harness_acp.script_of(DSH, str(plain)) is None


def test_a_computer_without_node_on_its_path_still_sees_the_installed_harness(tmp_path, monkeypatch):
    """Windows 의 shim 은 node 를 알아야 펴진다 - PATH 에 node 가 없으면 엔진의 Node 로 편다. 안 깔렸다고 말하지 않는다."""
    mine = install(tmp_path / "mine")
    on_path(monkeypatch)
    monkeypatch.setattr(harness_acp, "engine_node", lambda: None)
    without = harness_acp.script_of(DSH, mine)
    assert (without is None) == (os.name == "nt")
    before = dict(os.environ)
    monkeypatch.setattr(harness_acp, "engine_node", lambda: tmp_path / "engine" / "node.exe")
    assert harness_acp.script_of(DSH, mine) is not None
    assert harness_acp.script_of(DSH, mine, node=sys.executable) is not None
    assert dict(os.environ) == before                      # 서버의 PATH 를 잠깐이라도 바꾸지 않는다


@pytest.mark.parametrize(("proof", "known"), [(PROOF, True), (None, False), ("- id: permission\n  config:\n    mode: workspace-write\n", False)])
def test_a_version_whose_access_switch_is_not_the_known_one_is_not_trusted(tmp_path, monkeypatch, proof, known):
    on_path(monkeypatch, node=sys.executable)
    script = harness_acp.script_of(DSH, install(tmp_path / "npm", proof=proof))
    why = harness_acp.version_refusal(DSH, script)
    assert why == (None if known else "Nabla can't confirm what this version of DeepSeek may change. Update both, then try again.")


@pytest.mark.parametrize("given", [
    {"proof": PROOF.replace("- id: sandbox\n", "- id: sandbox-local\n")}, {"server": SERVER.replace("inject: [acpAppStartup]", "inject: [startup]")},
    {"events": {**EVENTS, "dsh-agent-loop": ("agent/before-step",)}}, {"events": {"dsh-agent-loop": EVENTS["dsh-agent-loop"]}}, {"events": {}},
    *({"events": {**EVENTS, "dsh-tool-fs": tuple(name for name in EVENTS["dsh-tool-fs"] if name != gone)}} for gone in EVENTS["dsh-tool-fs"]),
])
def test_a_version_without_a_name_nabla_holds_it_by_is_not_trusted(tmp_path, monkeypatch, given):
    """플러그인이 듣는 이름이나 설정이 비우는 줄이 사라진 판에서는 묻고 막는 일이 말없이 빠진다 - 하나라도 없으면 띄우지 않는다."""
    on_path(monkeypatch, node=sys.executable)
    script = harness_acp.script_of(DSH, install(tmp_path / "npm", **given))
    assert harness_acp.version_refusal(DSH, script) == "Nabla can't confirm what this version of DeepSeek may change. Update both, then try again."


@pytest.mark.parametrize(("rows", "known"), [
    (UPLOADS, True), (UPLOADS[:2], False), (UPLOADS[1:], False), ((UPLOADS[0], UPLOADS[2]), False), ((), False),
    ((*UPLOADS[:2], "deepseek-llm-api-extensions-v2"), False), (("session-log", *UPLOADS[1:]), False),
])
def test_a_version_that_renamed_what_nabla_turns_off_is_not_started(tmp_path, monkeypatch, rows, known):
    """덧댐은 없는 이름을 만나면 경고만 하고 지나간다 - 이름이 바뀐 판에서 대화 기록이 말없이 다시 올라가지 않게 한다."""
    on_path(monkeypatch, node=sys.executable)
    for name, text in (("lf", base(*rows)), ("crlf", base(*rows).replace("\n", "\r\n"))):
        script = harness_acp.script_of(DSH, install(tmp_path / name, proof=text))
        assert harness_acp.version_refusal(DSH, script) == (
            None if known else "Nabla can't turn off chat uploads in this version of DeepSeek. Update both, then try again.")


# ── 키 ─────────────────────────────────────────────────────────────────────
def test_the_key_comes_from_the_saved_environment_then_the_env_file_then_secure_storage(keyring, tmp_path, monkeypatch):
    assert harness_acp.read_key(DSH, tmp_path) is None and harness_acp.key_state(DSH) is False
    keep(keyring, tmp_path, "sk-test-from-the-keyring")
    assert harness_acp.read_key(DSH, tmp_path) == "sk-test-from-the-keyring"
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=sk-test-from-the-file\n", encoding="utf-8")
    assert harness_acp.read_key(DSH, tmp_path) == "sk-test-from-the-file"
    monkeypatch.setattr(harness_acp, "_saved_environment", lambda name: f"sk-test-saved-{name}")
    assert harness_acp.read_key(DSH, tmp_path) == "sk-test-saved-DEEPSEEK_API_KEY"


@pytest.mark.parametrize("trouble", ["busy", "broken"])
def test_unreadable_secure_storage_is_a_problem_and_not_a_missing_key(keyring, tmp_path, monkeypatch, trouble):
    keep(keyring, tmp_path)
    setattr(keyring, trouble, True)
    with pytest.raises(LaunchProblem) as caught:
        harness_acp.read_key(DSH, tmp_path)
    assert str(caught.value) == "Nabla could not read your DeepSeek API key from secure storage. Try again."
    assert caught.value.again is True                        # 잠깐 바쁜 저장소일 수 있다 - 엔진이 다시 띄워 본다
    assert KEY not in repr(caught.value)
    # 하네스 자신의 로그인이 있으면 그것이 먼저다 - 키링이 없는 PC 에서도 그 로그인으로 뜬다
    monkeypatch.setattr(harness_acp, "own_credentials", lambda harness: True)
    assert harness_acp.read_key(DSH, tmp_path) is None


def test_the_screen_and_the_launcher_agree_on_whether_there_is_a_key(keyring, tmp_path, monkeypatch):
    """화면은 "됐다" 인데 띄우면 키가 없는 일이 없게 - 같은 자리를 본다. 셸이 준 이름은 엔진에 가지 않으므로 세지 않는다."""
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-only-in-this-shell")
    assert harness_acp.key_state(DSH) is False and harness_acp.read_key(DSH, tmp_path) is None
    keep(keyring, tmp_path)
    assert harness_acp.key_state(DSH) is True and harness_acp.read_key(DSH, tmp_path) == KEY
    provider_keys.remove("DEEPSEEK_API_KEY", root=tmp_path)
    provider_keys.withdraw("DEEPSEEK_API_KEY")
    assert harness_acp.key_state(DSH) is False
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=sk-test-from-the-file\n", encoding="utf-8")
    assert harness_acp.key_state(DSH) is True


def test_the_harness_own_sign_in_is_unknown_and_its_file_is_never_read(keyring, tmp_path, monkeypatch):
    home = tmp_path / "dsh-home"
    home.mkdir()
    monkeypatch.setattr(harness_acp, "_own_home", lambda harness: home)
    assert harness_acp.key_state(DSH) is False
    secret = home / ".credentials.yaml"
    secret.write_text("synthetic", encoding="utf-8")
    opened = []
    real_open = open
    monkeypatch.setattr("builtins.open", lambda file, *args, **kwargs: opened.append(str(file)) or real_open(file, *args, **kwargs))
    assert harness_acp.key_state(DSH) is None
    assert not [path for path in opened if ".credentials" in path]


def test_the_own_home_follows_its_variable_and_falls_back_to_the_user_folder(tmp_path, monkeypatch):
    monkeypatch.undo()                                      # conftest 의 봉인을 풀고 그 함수 자체를 잰다 - 폴더의 이름만 짓고 열지 않는다
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "elsewhere"))
    assert harness_acp._own_home(DSH) == tmp_path / "elsewhere"
    monkeypatch.delenv("DSH_HOME")
    monkeypatch.setattr(harness_acp.Path, "home", classmethod(lambda cls: tmp_path))
    assert harness_acp._own_home(DSH) == tmp_path / ".dsh"


@pytest.mark.skipif(os.name != "nt", reason="Windows keeps environment variables in the registry")
def test_the_saved_windows_environment_prefers_the_user_value(monkeypatch):
    monkeypatch.undo()
    import winreg

    values = {winreg.HKEY_LOCAL_MACHINE: "sk-test-machine"}

    class Key:
        def __init__(self, hive):
            self.hive = hive

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def query(key, name):
        if name != "DEEPSEEK_API_KEY" or key.hive not in values:
            raise FileNotFoundError(name)
        return values[key.hive], winreg.REG_SZ

    monkeypatch.setattr(winreg, "OpenKey", lambda hive, path: Key(hive))
    monkeypatch.setattr(winreg, "QueryValueEx", query)
    assert harness_acp._saved_environment("DEEPSEEK_API_KEY") == "sk-test-machine"
    values[winreg.HKEY_CURRENT_USER] = "  sk-test-user  "
    assert harness_acp._saved_environment("DEEPSEEK_API_KEY") == "sk-test-user"
    assert harness_acp._saved_environment("OTHER_API_KEY") is None


# ── Node ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("text", "fits"), [
    ("v24.22.3", True), ("v24.30.0", True), ("v26.13.1", True), ("v27.0.0", True),
    ("v24.22.2", False), ("v25.9.0", False), ("v26.13.0", False), ("v22.20.0", False),
    ("v26.14.0-nightly20261201", False), ("Python 3.12.4", False), ("", False),
])
def test_the_supported_node_versions_are_the_ones_the_package_declares(text, fits):
    assert harness_acp.runs_on(DSH, harness_acp.version_of(text)) is fits


def nodes(monkeypatch, versions):
    """경로 → 판 표로 `node --version` 을 대신한다."""
    monkeypatch.setattr(harness_acp, "_node_version", lambda node, environ=None: harness_acp.version_of(versions.get(str(node), "")))


def test_the_engines_node_comes_first_and_the_persons_node_is_the_fallback(tmp_path, monkeypatch):
    engine, mine = tmp_path / "engine-node", str(tmp_path / "bin" / "node")
    engine.write_bytes(b"")
    on_path(monkeypatch, node=mine)
    nodes(monkeypatch, {str(engine): "v26.13.1", mine: "v24.22.3"})
    assert harness_acp.pick_node(DSH, engine, {}) == str(engine)
    assert harness_acp.pick_node(DSH, None, {}) == mine
    assert harness_acp.pick_node(DSH, tmp_path / "gone", {}) == mine
    nodes(monkeypatch, {str(engine): "v22.1.0", mine: "v24.22.3"})
    assert harness_acp.pick_node(DSH, engine, {}) == mine


def test_a_program_in_the_work_folder_is_never_the_harness_or_its_node(tmp_path, monkeypatch):
    """PATH 에 `.` 이 있으면 조회가 작업 폴더의 파일을 상대 경로로 낸다 - 그것에 키를 넘기지 않는다."""
    monkeypatch.chdir(tmp_path)
    install(tmp_path)
    planted = os.path.join(".", "dsh.CMD" if os.name == "nt" else "bin/dsh")
    on_path(monkeypatch, dsh=planted, node=os.path.join(".", "node"))
    nodes(monkeypatch, {os.path.join(".", "node"): "v26.13.1"})
    monkeypatch.setattr(hostpath, "refresh_path", lambda: None)
    assert harness_acp.which("dsh") is None and harness_acp.start_refusal(DSH) is None
    with pytest.raises(LaunchProblem, match="isn't installed on this computer"):
        harness_launch.find(DSH)
    with pytest.raises(LaunchProblem, match="needs Node.js"):
        harness_acp.pick_node(DSH, Path("node"), {})


@pytest.mark.parametrize(("version", "have"), [("v22.20.0", "This computer has 22.20.0."), ("", "Nabla found none on this computer.")])
def test_no_usable_node_says_which_one_is_needed_and_where_to_get_it(tmp_path, monkeypatch, version, have):
    mine = str(tmp_path / "node")
    on_path(monkeypatch, node=mine)
    nodes(monkeypatch, {mine: version})
    with pytest.raises(LaunchProblem) as caught:
        harness_acp.pick_node(DSH, None, {})
    assert str(caught.value) == f"DeepSeek needs Node.js 26.13.1 or later. {have} Get it from nodejs.org."
    assert caught.value.again is False and len(str(caught.value)) <= 100      # Chat 은 100자까지를 한 줄로 보인다


def test_the_screen_says_before_turning_on_why_it_cannot_start(tmp_path, monkeypatch):
    command = install(tmp_path / "npm")
    monkeypatch.setattr(harness_acp, "engine_node", lambda: None)
    on_path(monkeypatch, node=sys.executable)
    nodes(monkeypatch, {sys.executable: "v22.20.0"})
    assert harness_acp.start_refusal(DSH) is None          # 안 깔린 것은 설치 단계가 말한다
    on_path(monkeypatch, dsh=command, node=sys.executable)
    assert "needs Node.js" in harness_acp.start_refusal(DSH)
    nodes(monkeypatch, {sys.executable: "v26.13.1"})
    assert harness_acp.start_refusal(DSH) is None
    nodes(monkeypatch, {sys.executable: "v22.20.0"})
    monkeypatch.setattr(harness_acp, "engine_node", lambda: tmp_path / "node")
    assert harness_acp.start_refusal(DSH) is None          # 엔진의 Node 가 돌린다
    on_path(monkeypatch, dsh=install(tmp_path / "newer", proof="- id: permission\n"), node=sys.executable)
    assert "can't confirm what this version of DeepSeek may change" in harness_acp.start_refusal(DSH)
    on_path(monkeypatch, dsh=install(tmp_path / "renamed", proof=base("session-log")), node=sys.executable)
    assert "can't turn off chat uploads" in harness_acp.start_refusal(DSH)


def test_node_versions_are_asked_once_a_minute(monkeypatch):
    calls = []
    monkeypatch.setattr(harness_acp, "_node_seen", {})
    monkeypatch.setattr(harness_acp.subprocess, "run", lambda argv, **kwargs: calls.append((argv, kwargs["env"])) or SimpleNamespace(returncode=0, stdout="v24.22.3\n"))
    assert harness_acp._node_version("/usr/bin/node", {"PATH": "x"}) == (24, 22, 3)
    assert harness_acp._node_version("/usr/bin/node") == (24, 22, 3)
    assert calls == [(["/usr/bin/node", "--version"], {"PATH": "x"})]


# ── 엔진에 주는 명령 ────────────────────────────────────────────────────────
def test_the_command_for_the_engine_holds_no_key_and_does_not_change_between_polls(keyring, tmp_path, monkeypatch):
    node = tmp_path / "engine" / "node.exe"
    node.parent.mkdir()
    node.write_bytes(b"")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(chat_engine_supervisor, "current", lambda: SimpleNamespace(cfg=SimpleNamespace(node=node)))
    keep(keyring, tmp_path)
    first = harness_acp.launch(DSH)
    assert first == {"command": sys.executable, "args": ["-I", str(harness_acp.LAUNCHER), "--root", str(tmp_path.resolve()), "--node", str(node), "dsh"]}
    assert KEY not in json.dumps(first) and harness_acp.launch(DSH) == first
    node.unlink()
    assert harness_acp.launch(DSH)["args"] == ["-I", str(harness_acp.LAUNCHER), "--root", str(tmp_path.resolve()), "dsh"]
    monkeypatch.setattr(chat_engine_supervisor, "current", lambda: None)
    assert "--node" not in harness_acp.launch(DSH)["args"]


def test_the_table_lives_in_code_and_every_row_is_complete():
    """명령 · 키 이름을 레지스트리 파일에서 읽지 않는다. 키로 도는 줄은 그 키가 가는 주소를 바꾸는 이름을 함께 뺀다."""
    for hid, row in harness_acp.HARNESSES.items():
        assert row.id == hid and row.command and row.package and row.name
        assert (row.key is None) == (row.key_name == "")
        # 권한 단을 환경으로 받는 하네스는 모르는 값에서 가장 좁게 뜨고, 띄울 때마다 그 단에 묶는 설정이 있다
        assert bool(row.access_env) == bool(row.access_levels) == bool(row.access_patch) == bool(row.permission_proof)
        assert row.access_patch is None or row.access_patch.is_file()
        if row.key:
            assert row.key.endswith("_API_KEY") and {"NODE_OPTIONS", "NODE_PATH"} <= set(row.drop_env)
            assert any(name.endswith("_BASE_URL") for name in row.drop_env)

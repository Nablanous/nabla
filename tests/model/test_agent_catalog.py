"""정적 설치 표·위치 탐지·등록 토글을 고립된 레지스트리에서 검사한다."""
import json
import os
from types import SimpleNamespace

import pytest

from backend import agent_catalog as catalog, harness_catalog, hostpath, roster, storage
from backend.agent_installers import CATALOG
from tests._paths import REPO_ROOT

REAL_NO_WSL_DISTRO = hostpath.no_wsl_distro       # `conftest` 가 시험마다 봉인하기 전의 제품 함수


@pytest.fixture
def registry(tmp_path, monkeypatch):
    root = tmp_path / "registry"
    (root / "roster").mkdir(parents=True)
    (root / "models.json").write_text("[]", encoding="utf-8")
    (root / "harnesses.json").write_text(json.dumps({"harnesses": [
        {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"],
         "inject": "argv", "orca_hosted": False, "headless": None, "measured": False}]}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: root)
    monkeypatch.setattr(catalog, "_SCAN_CACHE", None)
    monkeypatch.setattr(catalog.hostpath, "refresh_path", lambda: None)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda binary: "/fake/claude" if binary == "claude" else None)
    monkeypatch.setattr(catalog, "wsl_distros", lambda: [])
    return root


def test_catalog_has_required_unique_rows_and_vetted_single_line_commands():
    required = {"claude", "codex", "cursor", "kimi", "antigravity", "grok", "claude-agent-teams",
                "openclaude", "copilot", "opencode", "aider", "goose", "amp", "kiro", "cline",
                "continue", "qwen-code", "rovo", "devin", "gemini", "mistral-vibe", "droid", "codebuff",
                # D523 — 하네스 카탈로그에 설치 문장이 없던 행과 oh-my-hermes
                "hermes", "prime-agent", "omp", "pi", "oh-my-hermes", "ante", "aug", "command-code", "crush", "kilo",
                "mimo-code", "openclaw", "trae", "autohand"}
    assert required <= {row["id"] for row in CATALOG}
    assert len({r["id"] for r in CATALOG}) == len(CATALOG)
    for row in CATALOG:
        assert row["source"].startswith("https://") and row["website"] == row["source"]
        for command in (row["windows"], row["unix"]):
            assert command is None or (command.strip() == command and not any(ord(c) < 32 for c in command))
    teams = next(r for r in CATALOG if r["id"] == "claude-agent-teams")
    assert teams["bins"] == [] and teams["windows"] is None and teams["unix"] is None


# 설치 스크립트가 있는 npm 패키지(2026-12-27, npm 등록부의 `scripts`). 나머지 npm 행에는 없다
OWN_SCRIPT = {"opencode": "@opencode/cli", "amp": "@ampcode/cli", "cline": "cline", "crush": "@charmland/crush", "kilo": "@kilocode/cli"}


def test_npm_sentences_allow_only_the_programs_own_script():
    """npm 12 는 전역 설치의 스크립트를 막는다 - 그 프로그램의 것 하나만 허락하고, 필요 없는 행에는 아무것도 허락하지 않는다."""
    allowed = {}
    for row in CATALOG:
        for sentence in filter(None, (row["windows"], row["unix"])):
            words = sentence.split()
            if words[0] == "npm":
                flags = [w.partition("=")[2] for w in words if w.startswith("--allow-scripts")]
                assert flags == ([words[-1]] if row["id"] in OWN_SCRIPT else []), sentence
                allowed.update({row["id"]: flag for flag in flags})
    assert allowed == OWN_SCRIPT


def test_opencode_is_installed_as_its_docs_say_now():
    """공식 문서는 2026-09-11 부터 2.x(`@opencode/cli`)를 깐다. 1.x 의 이름(`opencode-ai`)을 치면 Chat 이 `Limited support` 라고 말하는 판이 깔린다."""
    rows = json.loads((REPO_ROOT / "registry" / "harnesses.json").read_text(encoding="utf-8"))["harnesses"]
    typed = next(r for r in rows if r["id"] == "opencode")["install"].values()
    opencode = next(r for r in CATALOG if r["id"] == "opencode")
    assert {s.replace("npm i ", "npm install ") for s in typed} == {opencode["windows"], opencode["unix"]}
    assert opencode["windows"].endswith(" @opencode/cli")


def test_detection_separates_windows_and_wsl_and_caches(registry, monkeypatch):
    monkeypatch.setattr(catalog, "IS_WINDOWS", True)
    monkeypatch.setattr(catalog, "wsl_distros", lambda: ["Ubuntu"])
    calls = []
    monkeypatch.setattr(catalog, "_wsl_paths", lambda distro, bins: calls.append(distro) or ({"claude": "/bin/claude"}, None))
    value = catalog.snapshot()
    assert [(r["location"], r["path"]) for r in value["installed"]] == [
        ("Windows", "/fake/claude"), ("WSL Ubuntu", "/bin/claude")]
    assert all(not r["enabled"] for r in value["installed"])
    value["installed"].clear()
    assert len(catalog.snapshot()["installed"]) == 2 and calls == ["Ubuntu"]
    catalog.snapshot(True)
    assert calls == ["Ubuntu", "Ubuntu"]


def test_a_harness_nabla_starts_itself_is_only_found_on_this_computer(registry, monkeypatch):
    """리눅스의 `dsh` 는 다른 프로그램(분산 셸)일 수 있고 WSL 안에서는 띄우지 않는다(D880) - 같은 배포판의 다른 CLI 는 그대로 찾는다."""
    monkeypatch.setattr(catalog, "IS_WINDOWS", True)
    monkeypatch.setattr(catalog, "wsl_distros", lambda: ["Ubuntu"])
    monkeypatch.setattr(catalog, "_wsl_paths", lambda distro, bins: ({"dsh": "/usr/bin/dsh", "claude": "/bin/claude"}, None))
    assert [(r["id"], r["location"]) for r in catalog.detections(True)["installed"]] == [("claude", "Windows"), ("claude", "WSL Ubuntu")]
    monkeypatch.setattr(harness_catalog, "installed_path", lambda binary: "C:/npm/dsh.cmd" if binary == "dsh" else None)
    assert [(r["id"], r["location"]) for r in catalog.detections(True)["installed"]] == [("claude", "WSL Ubuntu"), ("dsh", "Windows")]


def test_wsl_output_utf16_and_system_distros_filtered(monkeypatch, unsealed_wsl_distros):
    monkeypatch.setattr(catalog, "IS_WINDOWS", True)
    monkeypatch.setattr(catalog.shutil, "which", lambda b: "wsl.exe")
    monkeypatch.setattr(catalog, "_run", lambda argv: SimpleNamespace(returncode=0,
        stdout="Ubuntu\r\n\r\n  \r\ndocker-desktop\r\n/mnt/c/noise\r\nDebian\r\n".encode("utf-16-le")))
    assert catalog.wsl_distros() == ["Ubuntu", "Debian"]


def test_a_pc_without_a_registered_distro_never_starts_wsl(monkeypatch, unsealed_wsl_distros):
    """등록된 배포판이 없다고 확인되면 `wsl.exe` 를 띄우지 않는다 - WSL 이 없는 PC 의 그 명령은 키 입력을 기다리며 화면을 8초 세웠다."""
    monkeypatch.setattr(catalog, "IS_WINDOWS", True)
    monkeypatch.setattr(catalog.shutil, "which", lambda b: "wsl.exe")
    monkeypatch.setattr(catalog, "_run", lambda argv: pytest.fail("wsl.exe was started"))
    monkeypatch.setattr(catalog.hostpath, "no_wsl_distro", lambda: True)
    assert catalog.wsl_distros() == []


@pytest.mark.parametrize("subkeys,expected", [(0, True), (2, False), (FileNotFoundError(), True), (PermissionError(), False)])
def test_only_a_confirmed_absence_counts_as_no_distro(monkeypatch, subkeys, expected):
    """열쇠가 없거나 비었으면 없다고 확인된 것이고, 읽지 못하면 모르는 것이다(`wsl.exe` 에 묻는다)."""
    import contextlib
    import sys

    opened = []

    def open_key(root, path):
        opened.append((root, path))
        if isinstance(subkeys, OSError):
            raise subkeys
        return contextlib.nullcontext("key")

    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(HKEY_CURRENT_USER="HKCU", OpenKey=open_key, QueryInfoKey=lambda key: (subkeys, 0, 0)))
    assert REAL_NO_WSL_DISTRO() is expected
    assert opened == [("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Lxss")]


def test_a_host_without_a_registry_asks_wsl(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "winreg", None)
    assert REAL_NO_WSL_DISTRO() is False


def test_catalog_commands_never_wait_for_a_key(monkeypatch):
    """물려받은 콘솔에서 입력을 기다리는 명령이 없게 표준 입력은 늘 NUL 이다."""
    seen = {}
    monkeypatch.setattr(catalog.subprocess, "run", lambda argv, **kw: seen.update(kw) or SimpleNamespace(returncode=0, stdout=b""))
    catalog._run(["wsl.exe", "-l", "-q"])
    assert seen["stdin"] is catalog.subprocess.DEVNULL and seen["timeout"] == 8


def test_rescans_asked_during_a_scan_share_the_next_one(registry, monkeypatch):
    """도는 훑기가 있는 동안 들어온 다시 찾기 셋은 그 뒤의 훑기 하나를 나눠 쓴다. 부르기 전에 시작한 훑기의 답은 쓰지 않는다 -
    그 훑기가 지나간 뒤에 깔린 CLI 를 놓쳤을 수 있다."""
    import threading

    entered, go = threading.Event(), threading.Event()
    scans = []

    def distros():
        scans.append(threading.get_ident())
        if len(scans) == 1:
            entered.set()
            assert go.wait(10)
        return ["Ubuntu"]

    monkeypatch.setattr(catalog, "wsl_distros", distros)
    monkeypatch.setattr(catalog, "_wsl_paths", lambda distro, bins: ({"claude": f"/scan/{len(scans)}"}, None))
    found = {}

    def ask(name):
        found[name] = next(r["path"] for r in catalog.detections(True)["installed"] if r["distro"])

    waiting = threading.Semaphore(0)

    class Gate:
        """`_SCAN_LOCK` 대역 - 누가 잠금 앞에서 기다리기 시작하면 센다(시간으로 짐작하지 않는다)."""

        lock = threading.Lock()

        def __enter__(self):
            if not self.lock.acquire(blocking=False):
                waiting.release()
                self.lock.acquire()

        def __exit__(self, *exc):
            self.lock.release()

    monkeypatch.setattr(catalog, "_SCAN_LOCK", Gate())
    first = threading.Thread(target=ask, args=("first",))
    first.start()
    assert entered.wait(10)
    late = [threading.Thread(target=ask, args=(f"late-{i}",)) for i in range(3)]
    for t in late:
        t.start()
    for _ in late:
        assert waiting.acquire(timeout=10)
    go.set()
    for t in [first, *late]:
        t.join(10)
        assert not t.is_alive()
    assert len(scans) == 2
    assert found == {"first": "/scan/1", "late-0": "/scan/2", "late-1": "/scan/2", "late-2": "/scan/2"}
    catalog.detections(True)
    assert len(scans) == 3                            # 끝난 뒤의 다시 찾기는 새로 훑는다


def test_distros_are_inspected_together_and_keep_their_order(registry, monkeypatch):
    import threading

    together = threading.Barrier(3, timeout=10)       # 셋이 함께 들어와야 풀린다 - 하나씩 돌면 여기서 깨진다

    def paths(distro, bins):
        together.wait()
        return ({"claude": f"/{distro}/claude"}, "Could not inspect WSL B" if distro == "B" else None)

    monkeypatch.setattr(catalog, "wsl_distros", lambda: ["A", "B", "C"])
    monkeypatch.setattr(catalog, "_wsl_paths", paths)
    value = catalog.detections(True)
    assert [r["distro"] for r in value["installed"]] == [None, "A", "B", "C"]
    assert value["errors"] == ["Could not inspect WSL B"]


def test_wsl_detection_never_interpolates_distro_or_untrusted_binary(monkeypatch):
    argv = []
    monkeypatch.setattr(catalog, "_run", lambda args: argv.append(args) or SimpleNamespace(
        returncode=0, stdout=b"claude\t/home/u/.local/bin/claude\n"))
    paths, error = catalog._wsl_paths("Ubuntu'; bad", ["claude", "bad;touch"])
    assert paths == {"claude": "/home/u/.local/bin/claude"} and error is None
    assert argv[0][2] == "Ubuntu'; bad" and "Ubuntu" not in argv[0][-1]
    assert argv[0][3:6] == ["--exec", "/bin/sh", "-lc"]
    assert "bad;touch" not in argv[0][-1]


def test_wsl_detection_filters_windows_interop_and_relative_paths(monkeypatch):
    monkeypatch.setattr(catalog, "_run", lambda args: SimpleNamespace(returncode=0, stdout=(
        b"claude\t/home/u/.local/bin/claude\n"
        b"codex\t/mnt/c/Users/u/npm/codex\n"
        b"grok\t../bin/grok\n"
        b"\t/bin/empty-name\n"
        b"unexpected\t/bin/unexpected\n")))
    assert catalog._wsl_paths("Ubuntu", ["claude", "codex", "grok"]) == (
        {"claude": "/home/u/.local/bin/claude"}, None)


def test_wsl_detection_skips_an_empty_binary_list(monkeypatch):
    monkeypatch.setattr(catalog, "_run", lambda args: pytest.fail("empty scan must not spawn WSL"))
    assert catalog._wsl_paths("Ubuntu", ["", "bad;touch"]) == ({}, None)


def test_wsl_argv_uses_the_registered_absolute_path_and_preserves_arguments(monkeypatch):
    monkeypatch.setattr(catalog, "_wsl_paths", lambda *a: pytest.fail("registered path must not be rescanned"))
    doc = {"engine": {"command": "claude", "wsl_distro": "Ubuntu"},
           "provenance": {"origin": "/home/u/my tools/claude"}}
    args = ["claude", "hello $(echo injected) world", "`echo bad`", "x;echo bad", "$HOME", "/home/u/work"]
    assert catalog.wsl_argv(doc, args) == ["wsl.exe", "-d", "Ubuntu", "--exec", "/home/u/my tools/claude", *args[1:]]
    assert args[0] == "claude"
    assert catalog.wsl_argv({"engine": {}}, args) is args


def test_wsl_argv_resolves_legacy_names_and_rejects_non_linux_paths(monkeypatch):
    doc = {"engine": {"command": "claude", "wsl_distro": "Ubuntu"}}
    monkeypatch.setattr(catalog, "_wsl_paths", lambda d, bins: ({"claude": "/usr/bin/claude"}, None))
    assert catalog.wsl_argv(doc, ["claude", "q"])[4:] == ["/usr/bin/claude", "q"]
    monkeypatch.setattr(catalog, "_wsl_paths", lambda *a: ({"claude": "/mnt/c/npm/claude"}, None))
    with pytest.raises(ValueError, match="native Linux executable"):
        catalog.wsl_argv(doc, ["claude", "q"])


@pytest.mark.skipif(os.name != "nt" or os.environ.get("NABLA_TEST_WSL") != "1",
                    reason="opt-in Windows WSL argv integration")
def test_wsl_argv_keeps_shell_metacharacters_literal_on_windows():
    distros = catalog.wsl_distros()
    if not distros:
        pytest.skip("no WSL distribution available")
    paths, error = catalog._wsl_paths(distros[0], ["sh"])
    assert error is None and paths["sh"].startswith("/") and not paths["sh"].startswith("/mnt/")
    doc = {"engine": {"wsl_distro": distros[0], "command": "/usr/bin/printf"}}
    args = ["hello $(echo injected) world", "`echo bad`", "x;echo bad", "$HOME", "a|b", "a&b", "a<b", "a>b"]
    result = catalog._run(catalog.wsl_argv(doc, ["printf", "%s\n", *args]))
    assert result.returncode == 0, catalog._decode(result.stderr)
    assert catalog._decode(result.stdout).splitlines() == args


def test_installer_rejects_unknown_and_uses_static_wsl_command(monkeypatch):
    monkeypatch.setattr(catalog, "IS_WINDOWS", True)
    monkeypatch.setattr(catalog, "wsl_distros", lambda: ["Ubuntu"])
    argv, command = catalog.installer("kimi", "Ubuntu")
    assert argv == ["wsl.exe", "-d", "Ubuntu", "--", "bash", "-l"]
    assert command == next(r["unix"] for r in CATALOG if r["id"] == "kimi")
    for hid, distro in [("injected;command", None), ("kimi", "missing"), ("rovo", None), ("cursor", "Ubuntu")]:
        with pytest.raises(ValueError):
            catalog.installer(hid, distro)


def test_toggle_registers_wsl_without_creating_a_headless_declaration(registry, monkeypatch):
    monkeypatch.setattr(catalog, "IS_WINDOWS", True)
    monkeypatch.setattr(catalog, "wsl_distros", lambda: ["Ubuntu"])
    monkeypatch.setattr(catalog, "_wsl_paths", lambda *a: ({"claude": "/bin/claude"}, None))
    value = catalog.set_enabled("claude", "Ubuntu", True)
    doc = roster.get_agent("claude-ubuntu")
    assert doc["enabled"] and doc["surface"] == "pty" and doc["harness_mode"] == "inherit"
    assert doc["engine"] == {"command": "claude", "wsl_distro": "Ubuntu"}
    assert doc["provenance"]["origin"] == "/bin/claude"
    assert storage.list_models() == []
    found = next(r for r in value["installed"] if r["distro"] == "Ubuntu")
    assert found["enabled"] and found["agent_id"] == "claude-ubuntu"
    assert catalog.wsl_argv(doc, ["claude", "a; b"]) == ["wsl.exe", "-d", "Ubuntu", "--exec", "/bin/claude", "a; b"]
    catalog.set_default("claude-ubuntu")
    assert storage.app_settings()["chat_defaults"]["agent"] == "claude-ubuntu"
    catalog.set_enabled("claude", "Ubuntu", False)
    assert roster.get_agent("claude-ubuntu")["enabled"] is False
    assert storage.app_settings()["chat_defaults"]["agent"] is None
    with pytest.raises(ValueError, match="Enable"):
        catalog.set_default("claude-ubuntu")
    assert roster.node_overlay(roster.get_agent("claude-ubuntu")) == roster.node_overlay(doc)


def test_what_a_chat_can_ask_to_connect_follows_where_each_cli_works(registry, monkeypatch):
    """팀에서만 도는 CLI 는 Chat 에 없다는 거절만 남아도 이어진 것이고, Chat 에서 도는 CLI 는 아니다. 등록이 없는 옛 Cursor 와 띄울 길이 없는 행은 내놓지 않는다(D862, D880)."""
    here = {"claude", "goose"}
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: f"/fake/{command}" if command in here else None)
    rows = [{"id": hid, "name": hid, "detect": hid, "launch": launch, "inject": "argv", "orca_hosted": False, "headless": None, "measured": False, **more}
            for hid, launch, more in (("claude", ["claude"], {}), ("goose", ["goose"], {}), ("amp", ["amp"], {}), ("crush", [], {}),
                                      ("cursor", ["cursor-agent"], {"successor": "claude"}))]
    (registry / "harnesses.json").write_text(json.dumps({"harnesses": rows}), encoding="utf-8")
    for aid in ("claude", "goose"):
        roster.save_agent(harness_catalog._pty_manifest(harness_catalog.get(aid), {"command": aid, "path": f"/fake/{aid}"}, aid))

    def connected(**refusals):
        got = catalog.connectable([{"agentId": aid, "refusal": code and {"code": code, "message": "Why."}} for aid, code in refusals.items()])
        assert [row["id"] for row in got] == ["claude", "goose", "amp"]
        return {row["id"]: (row["agentId"], row["connected"]) for row in got}

    assert connected() == {"claude": (None, False), "goose": (None, False), "amp": (None, False)}
    assert connected(claude="unsupported_base", goose="unsupported_base") == {"claude": ("claude", False), "goose": ("goose", True), "amp": (None, False)}
    assert connected(claude=None, goose="disabled") == {"claude": ("claude", True), "goose": ("goose", False), "amp": (None, False)}


def test_a_cli_outside_chat_is_connected_only_while_it_can_run(registry, monkeypatch):
    """Chat 은 제 자리가 아닌 CLI 에게 늘 같은 말만 한다. 지운 프로그램, 끈 에이전트, 로그아웃을 이어졌다고 말하지 않는다(D880)."""
    from backend import agent_status

    (registry / "harnesses.json").write_text(json.dumps({"harnesses": [
        {"id": "kimi", "name": "Kimi", "detect": "kimi", "launch": ["kimi"], "inject": "argv", "orca_hosted": False, "headless": None, "measured": False}]}), encoding="utf-8")
    roster.save_agent(harness_catalog._pty_manifest(harness_catalog.get("kimi"), {"command": "kimi", "path": "/fake/kimi"}, "kimi"))
    pc = {"path": "/fake/kimi", "auth": "authenticated"}
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: pc["path"])
    monkeypatch.setattr(agent_status, "auth_status", lambda *a, **kw: agent_status.AuthEvidence(agent_status.AuthStatus(pc["auth"], "auth_file")))

    def connected():
        return catalog.connectable([{"agentId": "kimi", "refusal": {"code": "unsupported_base", "message": "Why."}}])[0]["connected"]

    assert connected() is True
    pc["auth"] = "unauthenticated"
    assert connected() is False
    pc["auth"] = "unknown"                      # 물을 길이 없는 CLI 는 깔린 것으로 본다
    assert connected() is True
    pc["path"] = None
    assert connected() is False
    pc["path"] = "/fake/kimi"
    roster.save_agent({**roster.get_agent("kimi"), "enabled": False})
    assert connected() is False


def test_toggle_rejects_stale_detection_and_non_boolean(registry):
    with pytest.raises(ValueError, match="no longer installed"):
        catalog.set_enabled("codex", None, True)
    with pytest.raises(ValueError, match="true or false"):
        catalog.set_enabled("claude", None, "false")


def test_default_choice_skips_disabled_registrations_of_the_same_cli(registry, monkeypatch):
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    row = harness_catalog.get("claude")
    for aid, enabled in [("a-disabled", False), ("z-enabled", True)]:
        doc = harness_catalog._pty_manifest(row, {"command": "claude", "path": "/fake/claude"}, aid)
        doc["engine"]["env"] = {"CLAUDE_CONFIG_DIR": str(registry.parent / f"profile-{aid}")}
        roster.save_agent({**doc, "enabled": enabled})
    for preferred in (None, "a-disabled"):
        monkeypatch.setattr(storage, "app_settings", lambda: {"chat_defaults": {"agent": preferred}})
        found = catalog.snapshot()["installed"][0]
        assert found["enabled"] and found["agent_id"] == "z-enabled"
        assert found["default"] is False


def test_the_cli_s_own_registration_stands_for_its_row_before_a_second_account(registry, monkeypatch):
    """로스터는 파일 이름 차례라 `claude-work.json` 이 `claude.json` 앞에 온다 - 그래도 줄은 그 CLI 자신의 등록이고, 사람이 고른 Chat 기본은 그 앞에 선다."""
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    row = harness_catalog.get("claude")
    for aid in ("claude-work", "claude"):
        doc = harness_catalog._pty_manifest(row, {"command": "claude", "path": "/fake/claude"}, aid)
        if aid != "claude":
            doc["engine"]["env"] = {"CLAUDE_CONFIG_DIR": str(registry.parent / "profile-work")}
        roster.save_agent({**doc, "enabled": True})
    assert [a["id"] for a in roster.list_agents()] == ["claude-work", "claude"]
    for preferred, stands in ((None, "claude"), ("claude-work", "claude-work")):
        monkeypatch.setattr(storage, "app_settings", lambda: {"chat_defaults": {"agent": preferred}})
        found = catalog.snapshot()["installed"][0]
        assert (found["agent_id"], found["default"]) == (stands, bool(preferred))
        assert {a["id"]: a["account_explicit"] for a in found["agents"]} == {"claude-work": True, "claude": False}


def test_harnesses_json_preserves_vetted_rovo_launch_and_docs_urls():
    from backend import harness_catalog

    rows = harness_catalog.rows()
    assert rows and all(isinstance(r.get("docs_url"), str) and r["docs_url"].startswith("https://") for r in rows)
    rovo = next(r for r in rows if r["id"] == "rovo")
    assert rovo["launch"] == ["acli", "rovodev", "run"]


class _TracedLock:
    """`_ADOPT_LOCK` 대역 - 다른 스레드가 쥐고 있어 기다리기 시작하면 `waiting` 을 세운다(시간으로 짐작하지 않는다)."""

    def __init__(self):
        import threading

        self._lock = threading.Lock()
        self.waiting = threading.Event()

    def __enter__(self):
        if not self._lock.acquire(blocking=False):
            self.waiting.set()
            self._lock.acquire()
        return self

    def __exit__(self, *exc):
        self._lock.release()


def _interleave(monkeypatch, *, driver, other, at):
    """`driver` 가 `roster.list_agents` 를 `at` 번째 부르기 직전에 `other` 를 다른 스레드에서 띄운다. `other` 가 끝나거나 잠금 앞에서 기다리기
    시작할 때까지만 멈춘다 - 잠금이 맞으면 `other` 는 `driver` 가 끝난 뒤에 돈다. 반환은 `driver` 가 부른 횟수(탐색의 끝을 안다)."""
    import threading

    lock = _TracedLock()
    monkeypatch.setattr(harness_catalog, "_ADOPT_LOCK", lock)
    real = roster.list_agents
    me = threading.get_ident()
    seen = {"n": 0}
    worker: list[threading.Thread] = []
    errors: list[BaseException] = []

    def run_other(progress):
        try:
            other()
        except BaseException as e:  # noqa: BLE001 - 시험이 아래에서 다시 낸다
            errors.append(e)
        finally:
            progress.set()

    def traced():
        if threading.get_ident() == me:
            if seen["n"] == at and not worker:
                progress = threading.Event()
                t = threading.Thread(target=run_other, args=(progress,), daemon=True)
                worker.append(t)
                t.start()
                while not progress.wait(0.005):
                    if lock.waiting.is_set():
                        break
                assert progress.is_set() or lock.waiting.is_set(), "the other caller neither finished nor waited"
            seen["n"] += 1
        return real()

    monkeypatch.setattr(roster, "list_agents", traced)
    driver()
    for t in worker:
        t.join(10)
        assert not t.is_alive()
    monkeypatch.setattr(roster, "list_agents", real)
    if errors:
        raise errors[0]
    return seen["n"], bool(worker)


def _registrations():
    return sorted(a["id"] for a in roster.list_agents() if (a.get("engine") or {}).get("command") == "claude")


@pytest.mark.parametrize("driver_name", ["set_enabled", "adopt_all"])
def test_toggle_racing_the_auto_registration_never_registers_twice(registry, monkeypatch, driver_name):
    """Settings 의 켜기(`set_enabled`)와 앱이 열릴 때의 자동 등록(`adopt_all`)이 겹쳐도 같은 CLI 는 한 번만 등록된다(`claude-2` 0건).
    한쪽이 `roster.list_agents` 를 부르는 모든 지점에 다른 쪽을 끼워 넣어 전수로 탐색한다 - 그 앞뒤가 "아직 없다" 를 보고 쓰는 창이다."""
    toggle = lambda: catalog.set_enabled("claude", None, True)                    # noqa: E731
    adopt = lambda: harness_catalog.adopt_all()                                    # noqa: E731
    driver, other = (toggle, adopt) if driver_name == "set_enabled" else (adopt, toggle)
    at = 0
    while True:
        for doc in roster.list_agents():
            (registry / "roster" / f"{doc['id']}.json").unlink()
        catalog._SCAN_CACHE = None
        calls, interleaved = _interleave(monkeypatch, driver=driver, other=other, at=at)
        assert _registrations() == ["claude"], f"interleaving at list_agents call #{at} registered {_registrations()}"
        assert roster.get_agent("claude").get("enabled") is True or driver_name == "adopt_all" and not interleaved
        if not interleaved:
            break                                         # 끼울 자리를 다 지났다
        at += 1
    assert at >= 2, "the search must cover the window between the check and the write"

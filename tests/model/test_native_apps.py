"""에이전트 자기 설정 경로(`backend/native_apps.py`) — 하네스마다 공식 argv · 설정 파일 모양, 선택값 검증, 상태 판정, 쓰기 규칙.

실제 에이전트 CLI 는 띄우지 않는다. 명령 이음매(`harness_inventory.context.run_command`)를 가짜로 바꿔 argv 를 적고, 실행 파일은
`C:\\fake\\<이름>.exe` 로 푼다(PATH 를 보지 않는다). 설정 파일은 모두 tmp 홈 아래다.
"""
from __future__ import annotations

import json
import logging
import subprocess
import threading

import pytest

from backend import agent_login, app_catalog, app_directory, audit, harness_capabilities, harness_catalog, native_apps, roster
from backend.harness_inventory import safe
from backend.harness_inventory.model import Server
from backend.native_apps import Edit, NativeError, Pending

NOTION = "https://mcp.notion.com/mcp"
FAMILIES = {"claude": "claude", "codex": "codex", "grok": "grok", "agy": "agy", "kimi": "kimi", "opencode": "opencode",
            "cursor": "cursor-agent", "hermes": "hermes", "gemini": "gemini"}


class Shell:
    """가짜 명령 이음매. 읽기 명령에는 지금 상태를 답하고, 쓰기(`source="native_apps"`)는 적어 두고 정한 대로 답한다."""

    def __init__(self, home):
        self.home = home
        self.writes: list[tuple[str, ...]] = []
        self.envs: list[dict] = []          # 쓰기 명령마다 받은 환경(writes 와 같은 순서)
        self.sources: list[str] = []
        self.answers: dict[tuple[str, ...], tuple[int, str, str]] = {}
        self.hooks: dict[tuple[str, ...], object] = {}
        self.codex: list[dict] = []
        self.grok: list[dict] = []
        self.claude_plugins: list[dict] = []

    def __call__(self, argv, *, env, cwd, timeout, source="harness_inventory"):
        call = (safe.exe_name(argv[0]), *argv[1:])
        self.sources.append(source)
        reads = {
            ("claude", "plugin", "list", "--json"): lambda: json.dumps(self.claude_plugins),
            ("codex", "mcp", "list", "--json"): lambda: json.dumps(self.codex),
            ("codex", "plugin", "list", "--json"): lambda: '{"installed": []}',
            ("grok", "inspect", "--json"): lambda: json.dumps({"mcpServers": self.grok, "plugins": []}),
            ("grok", "mcp", "list", "--json"): lambda: "[]",
            ("grok", "plugin", "list", "--json"): lambda: "[]",
            ("hermes", "plugins", "list", "--json"): lambda: "[]",
            ("opencode", "debug", "config"): self._opencode,
            ("opencode", "debug", "config", "--standalone"): self._opencode,
        }
        if call in reads:
            assert source == "harness_inventory"
            return subprocess.CompletedProcess(argv, 0, reads[call](), "")
        assert source == "native_apps", call
        assert timeout == 60 and cwd.is_dir()
        self.writes.append(call)
        self.envs.append(dict(env))
        hook = self.hooks.get(call)
        if hook:
            hook()
        rc, out, err = self.answers.get(call, (0, "", ""))
        return subprocess.CompletedProcess(argv, rc, out, err)

    def _opencode(self) -> str:
        path = self.home / ".config" / "opencode" / "opencode.json"
        return path.read_text(encoding="utf-8") if path.exists() else "{}"


def _doc(agent_id: str, command: str, **engine) -> dict:
    return {"id": agent_id, "name": agent_id.title(), "runtime": "cli", "provenance": {"source": "harness-catalog"},
            "engine": {"model_id": agent_id, "command": command, **engine}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    local = tmp_path / "local"
    # Hermes 기본 루트는 Windows 에서 %LOCALAPPDATA%\hermes, 그 밖에서 ~/.hermes 다 — 둘 다 둔다
    for root in (local / "hermes", home / ".hermes"):
        (root / "profiles" / "work").mkdir(parents=True)
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME", "KIMI_CODE_HOME", "XDG_CONFIG_HOME", "GEMINI_CLI_HOME",
                 "HERMES_HOME", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    docs = {family: _doc(family, exe) for family, exe in FAMILIES.items()}
    docs["hermes-work"] = _doc("hermes-work", "hermes", args=["--profile", "work"])
    docs["wsl"] = _doc("wsl", "claude", wsl_distro="Ubuntu")
    docs["droid"] = _doc("droid", "droid")
    docs["endpoint"] = {"id": "endpoint", "runtime": "openai_compat", "engine": {"model_id": "x"}}
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda name: f"C:\\fake\\{name}.exe")
    shell = Shell(home)
    monkeypatch.setattr(native_apps.context, "run_command", shell)
    folder = tmp_path / "project"
    folder.mkdir()
    return {"home": home, "local": local, "docs": docs, "shell": shell, "folder": folder, "tmp": tmp_path}


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _argv(pending: Pending) -> tuple[str, ...]:
    return (safe.exe_name(pending.plan.argv[0]), *pending.plan.argv[1:])


def _row(view, app):
    return next(r for r in view["apps"] if r["app"] == app)


# ── 공식 argv · 파일 모양 ────────────────────────────────────────────────────


@pytest.mark.parametrize(("agent", "app", "options", "argv"), [
    ("claude", "notion", None, ("claude", "mcp", "add", "-s", "user", "-t", "http", "notion", NOTION)),
    ("claude", "slack", None, ("claude", "mcp", "add", "-s", "user", "-t", "http", "slack", "https://mcp.slack.com/mcp",
                               "--client-id", "1601185624273.8899143856786", "--callback-port", "3118")),
    ("claude", "playwright", None, ("claude", "mcp", "add", "-s", "user", "playwright", "--", "npx", "@playwright/mcp@latest", "--isolated", "--headless")),
    ("codex", "playwright", None, ("codex", "mcp", "add", "playwright", "--", "npx", "@playwright/mcp@latest", "--isolated", "--headless")),
    ("grok", "notion", None, ("grok", "mcp", "add", "-s", "user", "-t", "http", "notion", NOTION)),
    ("grok", "playwright", None, ("grok", "mcp", "add", "-s", "user", "playwright", "--", "npx", "@playwright/mcp@latest", "--isolated", "--headless")),
    # Antigravity 는 2026-11-05 결정으로 CLI 다 — 플래그는 이름 앞, `-` 로 시작하는 인자는 명령 앞의 `--` 뒤(1.3.4 도움말)
    ("agy", "notion", None, ("agy", "mcp", "add", "--type", "http", "notion", NOTION)),
    ("agy", "playwright", None, ("agy", "mcp", "add", "--type", "stdio", "playwright", "--", "npx", "@playwright/mcp@latest", "--isolated", "--headless")),
    ("claude", "linear", {"access": "write"}, ("claude", "mcp", "add", "-s", "user", "-t", "http", "linear", "https://mcp.linear.app/mcp")),
    ("claude", "supabase", {"project_ref": "abcdefghijklmnopqrst"},
     ("claude", "mcp", "add", "-s", "user", "-t", "http", "supabase",
      "https://mcp.supabase.com/mcp?read_only=true&project_ref=abcdefghijklmnopqrst")),
])
def test_cli_routes_run_the_official_add_command(world, agent, app, options, argv):
    view = native_apps.add(agent, app, options)
    assert world["shell"].writes == [argv]
    assert view["agent_id"] == agent and view["supported"] is True


def test_filesystem_folder_reaches_the_argv_unchanged(world):
    folder = str(world["folder"])
    native_apps.add("claude", "filesystem", {"folder": folder})
    assert world["shell"].writes == [("claude", "mcp", "add", "-s", "user", "filesystem", "--", "npx", "-y",
                                      "@modelcontextprotocol/server-filesystem", folder)]


@pytest.mark.parametrize(("agent", "app", "options", "argv"), [
    ("codex", "notion", None, ("codex", "mcp", "add", "notion", "--url", NOTION)),
    ("hermes", "notion", None, ("hermes", "mcp", "add", "notion", "--url", NOTION, "--auth", "oauth")),
    ("hermes-work", "notion", None, ("hermes", "--profile", "work", "mcp", "add", "notion", "--url", NOTION, "--auth", "oauth")),
    ("hermes", "playwright", None, ("hermes", "mcp", "add", "playwright", "--command", "npx", "--args", "@playwright/mcp@latest", "--isolated", "--headless")),
])
def test_interactive_adds_become_terminal_plans_and_run_nothing(world, agent, app, options, argv):
    pending = native_apps.add(agent, app, options)
    assert isinstance(pending, Pending) and pending.kind == "apps.native_add"
    assert _argv(pending) == argv
    assert pending.plan.agent_id == agent and pending.plan.cwd.is_absolute()
    assert world["shell"].writes == []


def test_hermes_stdio_args_follow_the_args_flag_last(world):
    folder = str(world["folder"])
    pending = native_apps.add("hermes", "filesystem", {"folder": folder})
    assert _argv(pending) == ("hermes", "mcp", "add", "filesystem", "--command", "npx", "--args", "-y",
                              "@modelcontextprotocol/server-filesystem", folder)


@pytest.mark.parametrize(("agent", "path", "container", "notion", "playwright"), [
    ("kimi", ".kimi-code/mcp.json", "mcpServers", {"url": NOTION}, {"command": "npx", "args": ["@playwright/mcp@latest", "--isolated", "--headless"]}),
    ("opencode", ".config/opencode/opencode.json", "mcp", {"type": "remote", "url": NOTION, "enabled": True},
     {"type": "local", "command": ["npx", "@playwright/mcp@latest", "--isolated", "--headless"], "enabled": True}),
    ("gemini", ".gemini/settings.json", "mcpServers", {"httpUrl": NOTION}, {"command": "npx", "args": ["@playwright/mcp@latest", "--isolated", "--headless"]}),
    ("cursor", ".cursor/mcp.json", "mcpServers", {"url": NOTION}, {"command": "npx", "args": ["@playwright/mcp@latest", "--isolated", "--headless"]}),
])
def test_file_routes_write_the_documented_entry(world, agent, path, container, notion, playwright):
    native_apps.add(agent, "notion")
    native_apps.add(agent, "playwright")
    assert _json(world["home"] / path) == {container: {"notion": notion, "playwright": playwright}}
    # 파일 경로는 어느 CLI 도 띄우지 않는다 - Cursor 의 `mcp enable` 도 돌리지 않는다(승인이 어느 폴더에 묶이는지 문서가 말하지 않는다)
    assert world["shell"].writes == []


AGY_FILE = (".gemini", "config", "mcp_config.json")


def test_agy_runs_in_the_agents_home_with_self_update_off(world, monkeypatch):
    """agy 는 홈을 USERPROFILE 에서 찾는다 — 그 에이전트의 환경으로 띄워야 수집기가 읽는 파일에 쓴다. 업데이터는 새 콘솔 창을 띄우므로
    agy 에는 `AGY_CLI_DISABLE_AUTO_UPDATE=true` 를 싣고(S19, 다른 가족에는 싣지 않는다) 사용자가 둔 값은 덮지 않는다."""
    from backend.executor.adapters.cli_common import AGY_SELF_UPDATE_ENV

    monkeypatch.delenv(AGY_SELF_UPDATE_ENV, raising=False)
    native_apps.add("agy", "notion")
    native_apps.add("claude", "notion")
    (agy_env, claude_env) = world["shell"].envs
    assert agy_env["USERPROFILE"] == str(world["home"]) and agy_env[AGY_SELF_UPDATE_ENV] == "true"
    assert AGY_SELF_UPDATE_ENV not in claude_env
    monkeypatch.setenv(AGY_SELF_UPDATE_ENV, "false")
    native_apps.add("agy", "playwright")
    assert world["shell"].envs[-1][AGY_SELF_UPDATE_ENV] == "false"


def _taken_elsewhere(path) -> bool:
    """그 파일의 잠금을 다른 스레드가 지금 잡을 수 없는가(재진입 잠금이라 잡은 스레드 안에서는 잴 수 없다)."""
    lock = native_apps._files.get(native_apps.os.path.normcase(native_apps.os.path.abspath(path)))
    if lock is None:
        return False
    got: list[bool] = []

    def attempt():
        ok = lock.acquire(blocking=False)
        got.append(ok)
        if ok:
            lock.release()

    worker = threading.Thread(target=attempt)
    worker.start()
    worker.join(5)
    return got == [False]


def test_agy_commands_hold_the_config_file_lock(world):
    """같은 홈을 쓰는 Antigravity 에이전트 둘이 동시에 쓰면 한쪽 쓰기를 잃는다 — 명령은 그 파일의 잠금(편집과 같은 잠금) 안에서 돈다."""
    path = world["home"].joinpath(*AGY_FILE)
    held = []
    world["shell"].hooks[("agy", "mcp", "add", "--type", "http", "notion", NOTION)] = lambda: held.append(_taken_elsewhere(path))
    native_apps.add("agy", "notion")
    _write(path, {"mcpServers": {"notion": {"serverUrl": NOTION, "disabled": False}}})
    world["shell"].hooks[("agy", "mcp", "remove", "notion")] = lambda: held.append(_taken_elsewhere(path))
    native_apps.remove("agy", "notion")
    assert held == [True, True]
    assert not _taken_elsewhere(path)


def test_two_agy_agents_on_one_home_never_overwrite_each_other(world, monkeypatch):
    """4회차 교차 리뷰의 P2 — 판정이 잠금 밖이면 같은 홈의 에이전트 둘이 둘 다 비었다고 읽고, "Add or update" 인 나중 명령이 앞의 폴더를
    덮어쓴다. 판정부터 명령 끝까지 그 파일의 잠금 안이라 나중 것은 이미 들어간 앱을 보고 아무것도 돌리지 않는다."""
    import contextlib

    world["docs"]["agy-two"] = _doc("agy-two", "agy")
    path = world["home"].joinpath(*AGY_FILE)
    first_folder, second_folder = world["folder"], world["tmp"] / "second-project"
    second_folder.mkdir()

    def argv(folder):
        return ("agy", "mcp", "add", "--type", "stdio", "filesystem", "--", "npx", "-y", "@modelcontextprotocol/server-filesystem", str(folder))

    started, release, waiting = threading.Event(), threading.Event(), threading.Event()

    def agy_writes(folder, *, hold=False):
        def hook():             # 진짜 agy 처럼 그 파일에 쓴다 - 첫 명령은 쓰기 전에 멈춰 둘째가 끼어들 틈을 만든다
            if hold:
                started.set()
                assert release.wait(10)
            _write(path, {"mcpServers": {"filesystem": {"command": "npx", "disabled": False,
                                                        "args": ["-y", "@modelcontextprotocol/server-filesystem", str(folder)]}}})
        return hook

    world["shell"].hooks[argv(first_folder)] = agy_writes(first_folder, hold=True)
    world["shell"].hooks[argv(second_folder)] = agy_writes(second_folder)
    real_lock = native_apps._file_lock

    @contextlib.contextmanager
    def spying(p):              # 둘째가 그 파일의 잠금에 닿은 순간을 안다 - 고치기 전에는 판정을 이미 마친 뒤였다
        if threading.current_thread().name == "second":
            waiting.set()
        with real_lock(p):
            yield

    monkeypatch.setattr(native_apps, "_file_lock", spying)
    first = threading.Thread(target=native_apps.add, args=("agy", "filesystem", {"folder": str(first_folder)}), name="first")
    second = threading.Thread(target=native_apps.add, args=("agy-two", "filesystem", {"folder": str(second_folder)}), name="second")
    first.start()
    try:
        assert started.wait(10)
        second.start()
        assert waiting.wait(10)
    finally:
        release.set()
        first.join(10)
        second.join(10)
    assert _json(path)["mcpServers"]["filesystem"]["args"][-1] == str(first_folder)
    assert argv(second_folder) not in world["shell"].writes


def test_agy_add_never_runs_over_a_same_named_server(world):
    """`agy mcp add` 는 "Add or update" 라 같은 이름이 있으면 덮어쓴다 — 다른 대상의 같은 이름이면 명령 전에 409 다."""
    path = world["home"].joinpath(*AGY_FILE)
    _write(path, {"mcpServers": {"notion": {"serverUrl": "https://other.example/mcp", "disabled": False}}})
    with pytest.raises(NativeError) as err:
        native_apps.add("agy", "notion")
    assert err.value.status == 409 and world["shell"].writes == []
    assert _json(path) == {"mcpServers": {"notion": {"serverUrl": "https://other.example/mcp", "disabled": False}}}


def test_agy_preview_is_the_cli_command(world):
    row = _row(native_apps.view("agy"), "notion")
    assert row["add"] == {"kind": "run", "preview": f"agy mcp add --type http notion {NOTION}", "downloads": None,
                          "signs_in": False, "note": None}
    assert row["remove"] == {"kind": "run", "preview": "agy mcp remove notion"}
    assert native_apps.view("agy")["route"]["where"] == "~/.gemini/config/mcp_config.json"


def test_plugin_rows_name_the_plugin_and_refuse_writes(world):
    world["shell"].claude_plugins.append({"id": "notion@claude-plugins-official", "name": "notion", "enabled": True,
                                          "mcpServers": {"notion": {"type": "http", "url": NOTION}}})
    row = _row(native_apps.view("claude"), "notion")
    assert (row["state"], row["plugin"], row["detail"]) == ("plugin", "notion", None)
    with pytest.raises(NativeError) as add:
        native_apps.add("claude", "notion")
    with pytest.raises(NativeError) as remove:
        native_apps.remove("claude", "notion")
    assert (add.value.status, remove.value.status) == (409, 409) and world["shell"].writes == []


def test_cursor_slack_carries_slacks_cursor_client_id(world):
    native_apps.add("cursor", "slack")
    assert _json(world["home"] / ".cursor" / "mcp.json")["mcpServers"]["slack"] == {
        "url": "https://mcp.slack.com/mcp", "auth": {"CLIENT_ID": "3660753192626.8903469228982"}}


def test_vercel_on_gemini_uses_mcp_remote(world):
    native_apps.add("gemini", "vercel")
    assert _json(world["home"] / ".gemini" / "settings.json")["mcpServers"]["vercel"] == {
        "command": "npx", "args": ["mcp-remote", "https://mcp.vercel.com"]}


def test_kimi_code_home_moves_the_file_the_inventory_also_reads(world, monkeypatch):
    other = world["tmp"] / "kimi-home"
    monkeypatch.setenv("KIMI_CODE_HOME", str(other))
    native_apps.add("kimi", "notion")
    assert _json(other / "mcp.json") == {"mcpServers": {"notion": {"url": NOTION}}}
    assert _row(native_apps.view("kimi"), "notion")["state"] == "added"


@pytest.mark.parametrize(("agent", "setup", "writes"), [
    ("claude", lambda w: _write(w["home"] / ".claude.json", {"mcpServers": {"notion": {"type": "http", "url": NOTION}}}),
     [("claude", "mcp", "logout", "notion"), ("claude", "mcp", "remove", "-s", "user", "notion")]),
    ("codex", lambda w: w["shell"].codex.append({"name": "notion", "enabled": True, "transport": {"type": "streamable_http", "url": NOTION}}),
     [("codex", "mcp", "logout", "notion"), ("codex", "mcp", "remove", "notion")]),
    ("grok", lambda w: w["shell"].grok.append({"name": "notion", "transport": "http", "target": NOTION, "source": {"type": "configToml"}}),
     [("grok", "mcp", "remove", "-s", "user", "notion")]),
    ("agy", lambda w: _write(w["home"].joinpath(*AGY_FILE), {"mcpServers": {"notion": {"serverUrl": NOTION, "disabled": False}}}),
     [("agy", "mcp", "remove", "notion")]),
])
def test_cli_routes_run_the_official_remove_command(world, agent, setup, writes):
    setup(world)
    native_apps.remove(agent, "notion")
    assert world["shell"].writes == writes


def test_stdio_apps_are_removed_without_a_logout(world):
    _write(world["home"] / ".claude.json", {"mcpServers": {"playwright": {"command": "npx", "args": ["@playwright/mcp@latest", "--isolated", "--headless"]}}})
    native_apps.remove("claude", "playwright")
    assert world["shell"].writes == [("claude", "mcp", "remove", "-s", "user", "playwright")]


def test_hermes_remove_is_a_terminal_plan(world):
    for root in (world["local"] / "hermes", world["home"] / ".hermes"):
        (root / "config.yaml").write_text("mcp_servers:\n  notion:\n    url: https://mcp.notion.com/mcp\n", encoding="utf-8")
    pending = native_apps.remove("hermes", "notion")
    assert isinstance(pending, Pending) and _argv(pending) == ("hermes", "mcp", "remove", "notion")


@pytest.mark.parametrize(("agent", "argv"), [
    ("claude", ("claude", "mcp", "login", "notion")),
    ("codex", ("codex", "mcp", "login", "notion")),
    ("opencode", ("opencode", "mcp", "auth", "notion")),
    ("cursor", ("cursor-agent", "mcp", "login", "notion")),
    ("hermes-work", ("hermes", "--profile", "work", "mcp", "login", "notion")),
])
def test_terminal_sign_in_uses_the_official_login_command(world, agent, argv):
    _write(world["home"] / ".claude.json", {"mcpServers": {"notion": {"type": "http", "url": NOTION}}})
    world["shell"].codex.append({"name": "notion", "enabled": True, "transport": {"type": "streamable_http", "url": NOTION}})
    _write(world["home"] / ".config" / "opencode" / "opencode.json", {"mcp": {"notion": {"type": "remote", "url": NOTION}}})
    _write(world["home"] / ".cursor" / "mcp.json", {"mcpServers": {"notion": {"url": NOTION}}})
    for root in (world["local"] / "hermes", world["home"] / ".hermes"):
        (root / "profiles" / "work" / "config.yaml").write_text(
            "mcp_servers:\n  notion:\n    url: https://mcp.notion.com/mcp\n", encoding="utf-8")
    pending = native_apps.sign_in(agent, "notion")
    assert isinstance(pending, Pending) and pending.kind == "apps.native_sign_in"
    assert _argv(pending) == argv and world["shell"].writes == []


@pytest.mark.parametrize(("agent", "words"), [
    ("grok", "/mcps"), ("kimi", "/mcp-config login notion"), ("gemini", "/mcp auth notion"), ("agy", "Customizations"),
])
def test_agents_without_a_sign_in_command_get_one_note(world, agent, words):
    note = native_apps.sign_in(agent, "notion")
    assert isinstance(note, str) and words in note and "Notion" in note and len(note) <= 100
    assert world["shell"].writes == []


def test_sign_in_terminal_needs_the_app_added_first(world):
    with pytest.raises(NativeError) as err:
        native_apps.sign_in("claude", "notion")
    assert err.value.status == 409


def test_apps_without_sign_in_refuse_a_sign_in(world):
    with pytest.raises(NativeError) as err:
        native_apps.sign_in("claude", "playwright")
    assert err.value.status == 400


def test_terminal_plan_carries_only_clean_env_and_the_profile_folder(world, monkeypatch):
    account = world["tmp"] / "codex-account"
    account.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(account))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake-not-real")
    pending = native_apps.add("codex", "notion")
    assert pending.plan.env["CODEX_HOME"] == str(account)
    assert "OPENAI_API_KEY" not in pending.plan.env
    monkeypatch.setenv("CODEX_HOME", "\\\\server\\share\\codex")
    with pytest.raises(NativeError) as err:
        native_apps.add("codex", "notion")
    assert err.value.status == 400


# ── 하네스별 제안 ───────────────────────────────────────────────────────────


def test_route_table_covers_the_contract_families_and_names_match_the_inventory():
    from backend import harness_inventory

    assert {route.family for route in native_apps.ROUTES.values()} == set(FAMILIES)
    for family, route in native_apps.ROUTES.items():
        assert route.name == harness_inventory.module_for(family).NAME
        # Grok 은 2.x 에서 다시 쟀다(D862) - 나머지는 처음 잰 날이다
        assert route.docs and all(url.startswith("https://") for url in route.docs)
        assert route.checked == ("2026-12-25" if family == "grok" else "2026-11-04")


def test_every_catalog_offer_builds_ops_on_every_route(world):
    from backend import harness_inventory

    for family, route in native_apps.ROUTES.items():
        agent = next(a for a, exe in FAMILIES.items() if exe == family)
        with harness_inventory.context_for(world["docs"][agent]) as ctx:
            for app in (*app_catalog.list_apps(), *app_directory.list_apps()):
                assert native_apps.NAME.fullmatch(app["id"])
                offer = native_apps.offer_for(app, route.family)
                if offer is None:
                    continue
                server = offer.server(offer.preview_values())
                assert server.key, (family, app["id"])
                for ops in (route.add(ctx, server), route.remove(ctx, server)):
                    assert ops and {op.kind for op in ops} <= {"run", "edit", "terminal"}
                route.sign_in(ctx, server.name, offer.title)


@pytest.mark.parametrize(("app", "offered"), [
    ("slack", {"claude", "cursor"}),
    ("vercel", {"claude", "codex", "cursor", "opencode", "gemini"}),
    ("notion", set(FAMILIES)),
    ("github", set()),
    ("google-drive", set()),
    ("stripe", set(FAMILIES)),
    ("figma", {"claude", "codex", "cursor", "gemini"}),
])
def test_partner_only_apps_are_offered_only_to_their_families(app, offered):
    row = app_catalog.get(app) or app_directory.get(app)
    assert {family for family in FAMILIES if native_apps.offer_for(row, family)} == offered


def test_family_overrides_change_only_that_family():
    slack = app_catalog.get("slack")
    assert native_apps.offer_for(slack, "claude").endpoint.client_id == "1601185624273.8899143856786"
    assert native_apps.offer_for(slack, "claude").endpoint.callback_port == 3118
    assert native_apps.offer_for(slack, "cursor").endpoint.callback_port is None
    vercel = app_catalog.get("vercel")
    assert native_apps.offer_for(vercel, "gemini").endpoint == native_apps.Stdio("npx", ("mcp-remote", "https://mcp.vercel.com"))
    assert native_apps.offer_for(vercel, "gemini").downloads == "mcp-remote"
    assert native_apps.offer_for(vercel, "codex").endpoint == native_apps.Http("https://mcp.vercel.com")
    assert native_apps.offer_for(vercel, "codex").downloads is None


def test_the_apps_an_agent_cannot_take_are_known_without_reading_its_settings(world):
    for agent, doc in world["docs"].items():
        refused = {row["app"]: row["reason"] for row in native_apps.view(agent)["apps"] if row["state"] == "unavailable"}
        assert native_apps.unusable_apps(doc) == refused, agent


def test_view_shows_why_a_family_is_not_offered(world):
    rows = {r["app"]: r for r in native_apps.view("grok")["apps"]}
    assert (rows["slack"]["state"], rows["slack"]["reason"]) == ("unavailable", "Slack only works with the partner clients it lists")
    assert rows["vercel"]["reason"] == "Vercel doesn't list this agent as a supported client"
    assert rows["github"]["reason"] == "Needs a personal access token that the agent would save in plain text"
    assert rows["notion"]["state"] == "available"
    with pytest.raises(NativeError) as err:
        native_apps.add("grok", "slack")
    assert err.value.status == 400 and "partner" in str(err.value)


# ── 선택값 ───────────────────────────────────────────────────────────────────


def _filesystem():
    return native_apps.offer_for(app_catalog.get("filesystem"), "claude")


def test_folder_must_be_an_existing_local_folder(world):
    offer = _filesystem()
    folder = world["folder"]
    assert offer.values({"folder": f"  {folder}  "}) == {"folder": str(folder)}
    a_file = world["tmp"] / "file.txt"
    a_file.write_text("x", encoding="utf-8")
    special = world["tmp"] / "a&b"
    special.mkdir()
    bad = ["", None, "relative\\path", str(world["tmp"] / "missing"), str(a_file), str(special),
           "\\\\server\\share\\folder", "//server/share/folder", "\\\\?\\C:\\Windows", f"{folder}\x01",
           str(folder) + "\\" + "x" * 300]
    for value in bad:
        with pytest.raises(NativeError) as err:
            offer.values({"folder": value})
        assert err.value.status == 400, value
    with pytest.raises(NativeError):
        offer.values({"folder": 42})


def test_project_ref_must_match_the_catalog_pattern():
    offer = native_apps.offer_for(app_catalog.get("supabase"), "claude")
    assert offer.values({"project_ref": "abcdefghijklmnopqrst"}) == {"project_ref": "abcdefghijklmnopqrst"}
    for value in ("ABCDEFGHIJKLMNOPQRST", "abcdefghijklmnopqrs", "abcdefghijklmnopqrstu", "abcdefghij0123456789",
                  "abcdefghijklmnopqrst&x=1", None, ""):
        with pytest.raises(NativeError) as err:
            offer.values({"project_ref": value})
        assert err.value.status == 400, value


def test_access_choice_maps_to_the_catalog_url_and_defaults_to_read_only():
    offer = native_apps.offer_for(app_catalog.get("linear"), "claude")
    assert offer.values(None) == {"access": "https://mcp.linear.app/mcp/readonly"}
    assert offer.values({"access": "write"}) == {"access": "https://mcp.linear.app/mcp"}
    for value in ("admin", "https://evil.example/mcp", 1):
        with pytest.raises(NativeError):
            offer.values({"access": value})


def test_unknown_options_and_non_object_options_are_refused():
    offer = native_apps.offer_for(app_catalog.get("notion"), "claude")
    for raw in ({"url": "https://evil.example"}, ["x"], "x"):
        with pytest.raises(NativeError) as err:
            offer.values(raw)
        assert err.value.status == 400


def test_preview_shows_placeholders_until_chosen(world):
    rows = {r["app"]: r for r in native_apps.view("claude")["apps"]}
    assert rows["filesystem"]["add"]["preview"] == \
        "claude mcp add -s user filesystem -- npx -y @modelcontextprotocol/server-filesystem <folder>"
    assert rows["supabase"]["add"]["preview"] == \
        'claude mcp add -s user -t http supabase "https://mcp.supabase.com/mcp?read_only=true&project_ref=<project ref>"'
    assert rows["linear"]["add"]["preview"].endswith("linear https://mcp.linear.app/mcp/readonly")
    assert rows["notion"]["add"] == {"kind": "run", "preview": f"claude mcp add -s user -t http notion {NOTION}",
                                     "downloads": None, "signs_in": False, "note": None}
    assert rows["notion"]["remove"] == {"kind": "run",
                                        "preview": "claude mcp logout notion, then claude mcp remove -s user notion"}
    assert rows["notion"]["sign_in"] == {"kind": "terminal", "preview": "claude mcp login notion", "note": None}
    assert rows["playwright"]["add"]["downloads"] == "@playwright/mcp" and rows["playwright"]["sign_in"] is None


def test_previews_for_file_routes_name_the_file(world):
    cursor = _row(native_apps.view("cursor"), "notion")
    assert cursor["add"] == {"kind": "edit", "preview": "Edits ~/.cursor/mcp.json", "downloads": None, "signs_in": False,
                             "note": "Cursor Agent asks you to approve Notion before it first uses it."}
    assert cursor["remove"] == {"kind": "edit", "preview": "Edits ~/.cursor/mcp.json"}
    codex = _row(native_apps.view("codex"), "notion")
    assert codex["add"]["kind"] == "terminal" and codex["add"]["signs_in"] is True


# ── 상태 판정 ────────────────────────────────────────────────────────────────


def _server(name, target, source="user", status="configured"):
    return Server(name=name, transport="http", target=target, source=source, status=status)


NOTION_KEY = "https://mcp.notion.com"


@pytest.mark.parametrize(("servers", "state", "name"), [
    ([], "available", "notion"),
    ([_server("notion", NOTION_KEY)], "added", "notion"),
    ([_server("notion", "HTTPS://MCP.NOTION.COM")], "added", "notion"),
    ([_server("notion", NOTION_KEY, source=None)], "added", "notion"),
    ([_server("plugin:notion:notion", NOTION_KEY, source="plugin notion")], "plugin", "plugin:notion:notion"),
    ([_server("work-notion", NOTION_KEY)], "elsewhere", "work-notion"),
    ([_server("notion", NOTION_KEY, source="from Claude Code")], "elsewhere", "notion"),
    ([_server("notion", "https://other.example")], "conflict", "notion"),
    ([_server("notion", "https://other.example"), _server("notion-2", NOTION_KEY)], "elsewhere", "notion-2"),
    ([_server("notion", NOTION_KEY), _server("plugin:x:notion", NOTION_KEY, source="plugin x")], "added", "notion"),
])
def test_classify_table(servers, state, name):
    placement = native_apps.classify("notion", NOTION_KEY, servers)
    assert (placement.state, placement.name) == (state, name)


def test_classify_unavailable_when_the_family_has_no_offer():
    assert native_apps.classify("slack", None, [_server("slack", "https://mcp.slack.com")]).state == "unavailable"
    assert set(native_apps.STATES) == {"available", "added", "plugin", "elsewhere", "conflict", "unavailable"}


def test_classify_stdio_matches_the_package_whatever_its_version_or_launcher():
    key = "pkg:@playwright/mcp"
    rows = [Server(name="pw", transport="stdio", target="bunx @playwright/mcp@1.2.3")]
    assert native_apps.classify("playwright", key, rows).state == "elsewhere"
    rows = [Server(name="playwright", transport="stdio", target="npx @playwright/mcp")]
    assert native_apps.classify("playwright", key, rows).state == "added"
    rows = [Server(name="playwright", transport="stdio", target="node")]
    assert native_apps.classify("playwright", key, rows).state == "conflict"


def test_a_generic_proxy_package_matches_only_by_name():
    key = "pkg:mcp-remote"
    other = [Server(name="figma", transport="stdio", target="npx mcp-remote")]
    assert native_apps.classify("vercel", key, other).state == "available"
    mine = [Server(name="vercel", transport="stdio", target="npx mcp-remote")]
    assert native_apps.classify("vercel", key, mine).state == "added"


def test_view_states_and_status_come_from_config_then_live(world):
    _write(world["home"] / ".claude.json", {"mcpServers": {
        "notion": {"type": "http", "url": NOTION}, "linear-work": {"type": "http", "url": "https://mcp.linear.app/mcp"},
        "supabase": {"type": "http", "url": "https://elsewhere.example/mcp"}}})
    view = native_apps.view("claude")
    rows = {r["app"]: r for r in view["apps"]}
    assert (rows["notion"]["state"], rows["notion"]["status"]) == ("added", "configured")
    assert (rows["linear"]["state"], rows["linear"]["name"]) == ("elsewhere", "linear-work")
    assert rows["supabase"]["state"] == "conflict" and rows["playwright"]["state"] == "available"
    assert view["route"] == {"name": "Claude Code", "docs": ["https://code.claude.com/docs/en/mcp"], "checked": "2026-11-04",
                             "cli": "2.1.318", "where": "~/.claude.json (user scope)"}
    assert view["live"] == {"available": True, "checked_at": None, "error": None} and view["error"] is None


def test_the_apps_view_reads_only_the_mcp_layer_and_never_waits_for_the_plugin_list(world, monkeypatch):
    # Codex 의 `plugin list` 는 쉬던 PC 에서 처음 한 번 40 초를 넘겼다(2026-11-19 실측 43 s, 다음은 0.6 s) - Apps 보기는 플러그인을 쓰지 않으므로 부르지 않는다
    from backend import harness_inventory

    calls = []
    shell = world["shell"]

    def recording(argv, **kw):
        calls.append((safe.exe_name(argv[0]), *argv[1:]))
        return shell(argv, **kw)

    monkeypatch.setattr(native_apps.context, "run_command", recording)
    shell.codex = [{"name": "notion", "enabled": True, "transport": {"type": "streamable_http", "url": NOTION}}]
    for agent in ("codex", "claude"):
        view = native_apps.view(agent)
        assert view["supported"] is True and view["error"] is None
    assert {r["app"]: r["state"] for r in native_apps.view("codex")["apps"]}["notion"] == "added"
    # Claude 의 MCP 층은 플러그인이 낸 서버(`plugin:<이름>:<서버>`)를 위해 `claude plugin list` 를 그대로 읽는다 - Codex 의 MCP 층은 플러그인을 보지 않는다
    assert ("codex", "plugin", "list", "--json") not in calls
    assert calls.count(("codex", "mcp", "list", "--json")) == 1          # 짧은 캐시 안의 두 번째 보기는 다시 읽지 않는다
    # 바꾼 뒤(invalidate)에는 MCP 층만의 캐시도 버린다 - 넣은 앱이 낡은 보기로 남지 않는다
    shell.codex = []
    harness_inventory.invalidate("codex")
    assert {r["app"]: r["state"] for r in native_apps.view("codex")["apps"]}["notion"] == "available"
    # MCP & plugins 보기의 전체 인벤토리는 그대로 플러그인까지 읽고, 그 캐시가 살아 있으면 Apps 보기는 그것을 쓴다
    calls.clear()
    harness_inventory.invalidate("codex")
    assert harness_inventory.inventory("codex")["plugins"] is not None
    native_apps.view("codex")
    assert calls == [("codex", "mcp", "list", "--json"), ("codex", "plugin", "list", "--json")]


@pytest.mark.parametrize(("agent", "reason"), [
    ("wsl", "Agents that run inside WSL aren't supported yet"),
    ("droid", native_apps.NO_ROUTE),
    ("endpoint", "This agent is a model endpoint without a tool of its own"),
])
def test_unsupported_agents_say_why_and_every_row_is_unavailable(world, agent, reason):
    view = native_apps.view(agent)
    assert (view["supported"], view["reason"], view["route"]) == (False, reason, None)
    assert {r["state"] for r in view["apps"]} == {"unavailable"}
    with pytest.raises(NativeError) as err:
        native_apps.add(agent, "notion")
    assert err.value.status == 400


def test_unknown_agent_and_app_are_404(world):
    for call in (lambda: native_apps.view("nobody"), lambda: native_apps.add("nobody", "notion"),
                 lambda: native_apps.add("claude", "no-such-app"), lambda: native_apps.remove("claude", "../notion")):
        with pytest.raises(NativeError) as err:
            call()
        assert err.value.status == 404


# ── 쓰기 규칙 ────────────────────────────────────────────────────────────────


def test_add_is_idempotent_and_refuses_other_states(world):
    _write(world["home"] / ".claude.json", {"mcpServers": {"notion": {"type": "http", "url": NOTION},
                                                           "supabase": {"type": "http", "url": "https://other.example"}}})
    native_apps.add("claude", "notion")
    assert world["shell"].writes == []
    with pytest.raises(NativeError) as err:
        native_apps.add("claude", "supabase", {"project_ref": "abcdefghijklmnopqrst"})
    assert err.value.status == 409 and world["shell"].writes == []


def test_remove_refuses_a_same_named_server_with_another_target(world):
    _write(world["home"] / ".claude.json", {"mcpServers": {"notion": {"type": "http", "url": "https://other.example/mcp"}}})
    with pytest.raises(NativeError) as err:
        native_apps.remove("claude", "notion")
    assert err.value.status == 409 and world["shell"].writes == []


def test_remove_of_an_absent_app_does_nothing(world):
    native_apps.remove("claude", "notion")
    native_apps.remove("kimi", "notion")
    assert world["shell"].writes == [] and not (world["home"] / ".kimi-code" / "mcp.json").exists()


def test_a_failed_command_is_one_safe_line(world):
    secret_url = "https://mcp.notion.com/mcp/path-fake-secret-quux?token=fake-secret-quux"
    world["shell"].answers[("claude", "mcp", "add", "-s", "user", "-t", "http", "notion", NOTION)] = (
        1, "", f"Error: could not reach {secret_url}\nTraceback line 2\n")
    with pytest.raises(native_apps.CommandFailed) as err:
        native_apps.add("claude", "notion")
    message = str(err.value)
    assert err.value.status == 502 and err.value.code == 1
    assert message == "Setup failed. Try again."
    assert "\n" not in message and "fake-secret-quux" not in message and "exited with code" not in message
    assert err.value.diagnostic.startswith("`claude mcp add` exited with code 1: ")
    assert "\n" not in err.value.diagnostic and "fake-secret-quux" not in err.value.diagnostic
    assert err.value.diagnostic.partition("could not reach ")[2].partition(" ")[0] == "https://mcp.notion.com"


def test_remove_succeeds_when_the_server_is_already_gone_after_a_failure(world):
    path = world["home"] / ".claude.json"
    _write(path, {"mcpServers": {"playwright": {"command": "npx", "args": ["@playwright/mcp@latest", "--isolated", "--headless"]}}})
    remove = ("claude", "mcp", "remove", "-s", "user", "playwright")
    world["shell"].hooks[remove] = lambda: _write(path, {"mcpServers": {}})       # 사람이 그 사이에 TUI 에서 지웠다
    world["shell"].answers[remove] = (1, "", "No MCP server named playwright\n")
    view = native_apps.remove("claude", "playwright")
    assert _row(view, "playwright")["state"] == "available"


def test_remove_failure_is_reported_when_the_server_is_still_there(world):
    _write(world["home"] / ".claude.json", {"mcpServers": {"playwright": {"command": "npx", "args": ["@playwright/mcp@latest", "--isolated", "--headless"]}}})
    world["shell"].answers[("claude", "mcp", "remove", "-s", "user", "playwright")] = (1, "", "permission denied\n")
    with pytest.raises(native_apps.CommandFailed):
        native_apps.remove("claude", "playwright")


def test_a_failed_logout_does_not_stop_the_remove(world):
    _write(world["home"] / ".claude.json", {"mcpServers": {"notion": {"type": "http", "url": NOTION}}})
    world["shell"].answers[("claude", "mcp", "logout", "notion")] = (1, "", "never signed in\n")
    native_apps.remove("claude", "notion")
    assert world["shell"].writes[-1] == ("claude", "mcp", "remove", "-s", "user", "notion")


def test_missing_cli_is_a_400_before_anything_runs(world, monkeypatch):
    monkeypatch.setattr(harness_catalog, "installed_path", lambda name: None)
    with pytest.raises(NativeError) as err:
        native_apps.add("claude", "notion")
    assert err.value.status == 400 and world["shell"].writes == []


def test_unreadable_agent_config_refuses_before_writing(world):
    path = world["home"] / ".kimi-code" / "mcp.json"
    path.parent.mkdir(parents=True)
    path.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(NativeError) as err:
        native_apps.add("kimi", "notion")
    assert err.value.status == 502
    assert path.read_text(encoding="utf-8") == "[1, 2]"


def test_one_write_at_a_time_per_agent(world):
    started, release = threading.Event(), threading.Event()
    add = ("claude", "mcp", "add", "-s", "user", "-t", "http", "notion", NOTION)

    def block():
        started.set()
        assert release.wait(10)

    world["shell"].hooks[add] = block
    worker = threading.Thread(target=native_apps.add, args=("claude", "notion"))
    worker.start()
    try:
        assert started.wait(10)
        with pytest.raises(NativeError) as err:
            native_apps.add("claude", "playwright")
        assert err.value.status == 409
        native_apps.add("codex", "playwright")          # 다른 에이전트는 막히지 않는다
    finally:
        release.set()
        worker.join(10)
    assert ("claude", "mcp", "add", "-s", "user", "playwright", "--", "npx", "@playwright/mcp@latest", "--isolated", "--headless") not in world["shell"].writes


def test_writes_drop_the_inventory_cache(world):
    from backend import harness_inventory

    assert _row(native_apps.view("kimi"), "notion")["state"] == "available"
    native_apps.add("kimi", "notion")
    assert harness_inventory.inventory("kimi")["mcp"]["items"][0]["name"] == "notion"


# ── 설정 파일 고치기 ─────────────────────────────────────────────────────────


def _op(path, value, *, expect=None, container=("mcpServers",)):
    return Edit(path=path, label="~/x/mcp.json", container=container, name="notion", value=value, expect=expect)


def test_edit_creates_a_missing_file_without_a_backup(tmp_path):
    path = tmp_path / "deep" / "mcp.json"
    assert native_apps.apply_edit(_op(path, {"url": NOTION})) is True
    assert _json(path) == {"mcpServers": {"notion": {"url": NOTION}}}
    assert not path.with_name("mcp.json.nabla.bak").exists()


def test_edit_merges_keeps_other_keys_and_backs_up_the_old_file(tmp_path):
    path = tmp_path / "mcp.json"
    before = {"theme": "dark", "mcpServers": {"mine": {"command": "x", "env": {"K": "v"}}}, "z": [1, 2]}
    raw = ("\ufeff" + json.dumps(before)).encode("utf-8")
    path.write_bytes(raw)
    assert native_apps.apply_edit(_op(path, {"url": NOTION})) is True
    assert _json(path) == {"theme": "dark", "mcpServers": {"mine": {"command": "x", "env": {"K": "v"}}, "notion": {"url": NOTION}},
                           "z": [1, 2]}
    assert path.with_name("mcp.json.nabla.bak").read_bytes() == raw


@pytest.mark.parametrize("content", [
    "{ not json", "[]", '"text"', '{"a": 1, "a": 2}', '{"a": NaN}', '{"mcpServers": []}', b"\xff\xfe{}",
    '// comment\n{"mcpServers": {}}',
])
def test_edit_refuses_anything_but_a_plain_json_object(tmp_path, content):
    path = tmp_path / "mcp.json"
    raw = content if isinstance(content, bytes) else content.encode("utf-8")
    path.write_bytes(raw)
    with pytest.raises(NativeError) as err:
        native_apps.apply_edit(_op(path, {"url": NOTION}))
    assert err.value.status == 409 and str(err.value) == "Nabla can't safely edit ~/x/mcp.json"
    assert path.read_bytes() == raw and not path.with_name("mcp.json.nabla.bak").exists()


def test_edit_refuses_a_file_over_one_megabyte(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"pad": "x" * (1024 * 1024)}), encoding="utf-8")
    with pytest.raises(NativeError):
        native_apps.apply_edit(_op(path, {"url": NOTION}))


def test_edit_add_refuses_an_existing_name(tmp_path):
    path = tmp_path / "mcp.json"
    _write(path, {"mcpServers": {"notion": {"url": "https://other.example"}}})
    with pytest.raises(NativeError) as err:
        native_apps.apply_edit(_op(path, {"url": NOTION}))
    assert err.value.status == 409
    assert _json(path) == {"mcpServers": {"notion": {"url": "https://other.example"}}}


def test_edit_remove_refuses_an_entry_with_another_target(tmp_path):
    path = tmp_path / "mcp.json"
    _write(path, {"mcpServers": {"notion": {"url": "https://other.example/mcp"}}})
    with pytest.raises(NativeError) as err:
        native_apps.apply_edit(_op(path, None, expect=NOTION_KEY))
    assert err.value.status == 409 and "notion" in _json(path)["mcpServers"]


@pytest.mark.parametrize(("entry", "container"), [
    ({"url": NOTION}, ("mcpServers",)),
    ({"httpUrl": NOTION}, ("mcpServers",)),
    ({"type": "remote", "url": NOTION, "enabled": True}, ("mcp",)),
])
def test_edit_remove_deletes_only_the_matching_entry_and_is_idempotent(tmp_path, entry, container):
    path = tmp_path / "mcp.json"
    _write(path, {container[0]: {"notion": entry, "keep": {"command": "x"}}, "other": True})
    assert native_apps.apply_edit(_op(path, None, expect=NOTION_KEY, container=container)) is True
    assert _json(path) == {container[0]: {"keep": {"command": "x"}}, "other": True}
    assert native_apps.apply_edit(_op(path, None, expect=NOTION_KEY, container=container)) is False
    assert native_apps.apply_edit(_op(tmp_path / "absent.json", None, expect=NOTION_KEY)) is False
    assert not (tmp_path / "absent.json").exists()


def test_edit_remove_matches_stdio_entries_by_package(tmp_path):
    path = tmp_path / "opencode.json"
    _write(path, {"mcp": {"notion": {"type": "local", "command": ["npx", "-y", "@playwright/mcp@latest", "--isolated", "--headless"]}}})
    with pytest.raises(NativeError):
        native_apps.apply_edit(_op(path, None, expect=NOTION_KEY, container=("mcp",)))
    assert native_apps.apply_edit(_op(path, None, expect="pkg:@playwright/mcp", container=("mcp",))) is True


# ── 감사 · 로그 ──────────────────────────────────────────────────────────────


def _audit_rows(world):
    audit.flush()
    rows = []
    for path in sorted((world["tmp"] / "data" / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if r["kind"].startswith("apps.native")]


def test_native_app_terminal_cannot_open_a_stale_account_plan(world, monkeypatch):
    from backend import repository_edit
    from backend.terminal import session as term

    pending = native_apps.add("codex", "notion")
    assert isinstance(pending, Pending)
    assert pending.plan.registration_version == repository_edit.version_of(world["docs"]["codex"])
    opened = []
    monkeypatch.setattr(term, "open_session", lambda *args, **kwargs: opened.append(1))
    world["docs"].pop("codex")
    with pytest.raises(KeyError):
        native_apps.open_terminal(pending)
    assert opened == []


def test_audit_records_ids_and_kinds_only(world, monkeypatch):
    folder = str(world["folder"])
    native_apps.add("claude", "filesystem", {"folder": folder})
    _write(world["home"] / ".claude.json", {"mcpServers": {"notion": {"type": "http", "url": NOTION}}})
    native_apps.remove("claude", "notion")
    world["shell"].answers[("claude", "mcp", "add", "-s", "user", "-t", "http", "linear", "https://mcp.linear.app/mcp/readonly")] = \
        (2, "", "boom")
    with pytest.raises(native_apps.CommandFailed):
        native_apps.add("claude", "linear")

    class Session:
        def info(self):
            return {"id": "t1", "login": "claude"}

    monkeypatch.setattr(agent_login, "start", lambda plan, cols=None, rows=None: Session())
    native_apps.open_terminal(native_apps.add("codex", "notion"))
    rows = _audit_rows(world)
    details = [(r["kind"], json.loads(r["detail"])) for r in rows]
    assert details == [
        ("apps.native_add", {"agent_id": "claude", "app": "filesystem", "family": "claude", "op": "run", "result": "added",
                             "exit_code": 0}),
        ("apps.native_remove", {"agent_id": "claude", "app": "notion", "family": "claude", "op": "run+run", "result": "removed",
                                "exit_code": 0}),
        ("apps.native_add", {"agent_id": "claude", "app": "linear", "family": "claude", "op": "run", "result": "failed",
                             "exit_code": 2}),
        ("apps.native_add", {"agent_id": "codex", "app": "notion", "family": "codex", "op": "terminal", "result": "opened"}),
    ]
    text = json.dumps(rows)
    assert folder not in text and "mcp.notion.com" not in text and "boom" not in text


def test_logs_carry_no_url_folder_or_cli_output(world, caplog):
    caplog.set_level(logging.DEBUG)
    folder = str(world["folder"])
    output = "unique-cli-output-marker"
    native_apps.add("claude", "filesystem", {"folder": folder})
    native_apps.add("claude", "slack")
    native_apps.add("kimi", "supabase", {"project_ref": "abcdefghijklmnopqrst"})
    world["shell"].answers[("claude", "mcp", "add", "-s", "user", "-t", "http", "notion", NOTION)] = (1, output, output)
    with pytest.raises(native_apps.CommandFailed):
        native_apps.add("claude", "notion")
    messages = [record.getMessage() for record in caplog.records]
    assert any("native apps" in m for m in messages)
    for message in messages:
        assert "://" not in message and folder not in message and output not in message
        assert "abcdefghijklmnopqrst" not in message and "1601185624273" not in message


# ── 1회차 교차 리뷰의 지적(권한 · 바깥 저장 · 다른 설정 층 · 오류 전달 · 격리 · 안내) ──


def test_edit_keeps_the_file_mode_and_writes_the_backup_owner_only(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    path.write_text('{"mcpServers": {}}', encoding="utf-8")
    seen = []
    real_bytes = native_apps.atomic_io.write_bytes      # write_json 도 결국 이 함수로 쓴다
    monkeypatch.setattr(native_apps.atomic_io, "write_bytes", lambda p, data, **kw: (seen.append((p.name, kw.get("mode"))), real_bytes(p, data, **kw))[1])
    mode = native_apps.stat.S_IMODE(path.stat().st_mode)
    assert native_apps.apply_edit(_op(path, {"url": NOTION})) is True
    assert seen == [("mcp.json.nabla.bak", 0o600), ("mcp.json", mode)]


def test_a_new_file_is_owner_only(tmp_path, monkeypatch):
    seen = []
    real_json = native_apps.atomic_io.write_json
    monkeypatch.setattr(native_apps.atomic_io, "write_json", lambda p, doc, **kw: (seen.append(kw.get("mode")), real_json(p, doc, **kw))[1])
    native_apps.apply_edit(_op(tmp_path / "new" / "mcp.json", {"url": NOTION}))
    assert seen == [0o600]


@pytest.mark.skipif(native_apps.os.name == "nt", reason="POSIX permission bits")
def test_edit_does_not_widen_a_private_file_on_posix(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text('{"mcpServers": {"mine": {"command": "x"}}}', encoding="utf-8")
    path.chmod(0o600)
    native_apps.apply_edit(_op(path, {"url": NOTION}))
    assert native_apps.stat.S_IMODE(path.stat().st_mode) == 0o600
    assert native_apps.stat.S_IMODE(path.with_name("mcp.json.nabla.bak").stat().st_mode) == 0o600


def test_edit_merges_again_when_the_agent_saves_between_read_and_write(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    path.write_text('{"mcpServers": {"mine": {"command": "x"}}}', encoding="utf-8")
    real_load, calls = native_apps._load, []

    def load(op):
        out = real_load(op)
        calls.append(1)
        if len(calls) == 1:     # 에이전트가 그 사이에 자기 서버를 하나 더 저장한다
            path.write_text('{"mcpServers": {"mine": {"command": "x"}, "theirs": {"url": "https://example.org/mcp"}}}', encoding="utf-8")
        return out

    monkeypatch.setattr(native_apps, "_load", load)
    assert native_apps.apply_edit(_op(path, {"url": NOTION})) is True
    assert _json(path)["mcpServers"] == {"mine": {"command": "x"}, "theirs": {"url": "https://example.org/mcp"}, "notion": {"url": NOTION}}
    assert len(calls) == 2


def test_edit_gives_up_with_409_when_the_file_keeps_changing(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    path.write_text('{"mcpServers": {}}', encoding="utf-8")
    monkeypatch.setattr(native_apps, "_raw", lambda op: b"changed again")
    with pytest.raises(NativeError) as e:
        native_apps.apply_edit(_op(path, {"url": NOTION}))
    assert e.value.status == 409 and _json(path) == {"mcpServers": {}}


def test_opencode_app_in_another_config_layer_is_elsewhere_and_not_removed(world):
    # 합쳐 읽은 설정(`opencode debug config`)에는 있지만 Nabla 가 고치는 전역 opencode.json 에는 없다
    world["shell"]._opencode = lambda: json.dumps({"mcp": {"notion": {"type": "remote", "url": NOTION}}})
    row = _row(native_apps.view("opencode"), "notion")
    assert (row["state"], row["name"]) == ("elsewhere", "notion")
    with pytest.raises(NativeError) as e:
        native_apps.remove("opencode", "notion")
    assert e.value.status == 409 and not (world["home"] / ".config" / "opencode" / "opencode.json").exists()


@pytest.mark.parametrize("held, left", [
    ({"servers": {"notion": {"type": "remote", "url": NOTION}, "mine": {"type": "local", "command": ["x"]}}}, {"servers": {"mine": {"type": "local", "command": ["x"]}}}),
    ({"notion": {"type": "remote", "url": NOTION}, "servers": {"mine": {"type": "local", "command": ["x"]}}}, {"servers": {"mine": {"type": "local", "command": ["x"]}}}),
], ids=["2.x", "mixed"])
def test_opencode_2_settings_lose_the_app_where_it_is_written(world, monkeypatch, held, left):
    """2.x 로 옮긴 설정은 서버를 `mcp.servers` 아래에 적는다. 보이는 앱은 적힌 그 자리에서 지우고, 로그인 창은 사람과 함께 쓰는 배경 서버를 띄우지 않는다."""
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    path = world["home"] / ".config" / "opencode" / "opencode.json"
    _write(path, {"mcp": held})

    def layers() -> str:                              # 2.x 의 `debug config` 는 합친 결과가 아니라 층의 목록이고, 1.x 꼴도 2.x 꼴로 옮겨 낸다
        now = _json(path).get("mcp") or {}
        servers = {**{name: spec for name, spec in now.items() if name != "servers"}, **(now.get("servers") or {})}
        return json.dumps([{"type": "document", "path": str(path), "info": {"mcp": {"servers": servers}}}])

    world["shell"]._opencode = layers
    pending = native_apps.sign_in("opencode", "notion")
    assert _argv(pending) == ("opencode", "mcp", "auth", "--standalone", "notion")
    assert json.loads(pending.plan.env["OPENCODE_CONFIG_CONTENT"]) == {"automations": False}
    native_apps.remove("opencode", "notion")
    assert _json(path) == {"mcp": left} and world["shell"].writes == []


def test_unreadable_settings_are_not_shown_as_empty(world):
    (world["home"] / ".claude.json").write_text("{ not json", encoding="utf-8")
    view = native_apps.view("claude")
    assert view["error"] and _row(view, "notion")["state"] == "unavailable"
    assert _row(view, "notion")["reason"] == "Nabla couldn't read Claude Code's settings"
    assert _row(view, "github")["reason"] == app_catalog.get("github")["native_unavailable"]


def test_a_failed_connection_check_reaches_the_view(world, monkeypatch):
    shell = world["shell"]

    def run(argv, **kw):
        if tuple(argv[1:]) == ("mcp", "list"):
            raise subprocess.TimeoutExpired(argv, 90)
        return shell(argv, **kw)

    monkeypatch.setattr(native_apps.context, "run_command", run)
    view = native_apps.check("claude")
    assert "timed out" in view["live"]["error"] and view["live"]["available"] is True


@pytest.mark.parametrize(("agent", "mode", "isolation"), [
    ("claude", "inherit", None), ("claude", "isolated", "strips"), ("opencode", "isolated", "strips"), ("cursor", "isolated", "keeps"),
])
def test_view_says_what_isolated_runs_do_with_these_apps(world, agent, mode, isolation):
    world["docs"][agent]["harness_mode"] = mode
    assert native_apps.view(agent)["isolation"] == isolation


def test_cursor_add_carries_the_approval_note(world):
    row = _row(native_apps.view("cursor"), "notion")
    assert row["add"]["note"] == "Cursor Agent asks you to approve Notion before it first uses it."
    assert _row(native_apps.view("claude"), "notion")["add"]["note"] is None

"""하네스 인벤토리 수집기 셋 — Cursor Agent · Factory Droid · Devin(`backend/harness_inventory/{cursor,droid,devin}.py`).

벤더 출력은 2026-10-28 이 기계에서 잰 모양(Cursor 2026.10.01 · Droid 0.243.0 · Devin 3000.11.3)과 번들 코드에서 읽은 상태 어휘를
옮긴 것이다. 모든 시험은 env · 헤더 · 인자 · URL 경로 · URL 쿼리에 같은 표지(`SECRET`)를 심고 결과 JSON 어디에도 그 표지가
없다고 잰다. 연결 확인 층은 이 기계의 하네스를 띄우지 않고 응답표의 글로만 잰다.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from backend import harness_inventory, roster
from backend.harness_inventory import context, safe

#: 키 꼴이 아닌 지어낸 표지(숫자도 `sk-` 같은 토큰 접두도 없다) — 비밀 검사가 키로 읽지 않고, `sanitize_field` 의 꼴 가리기도 못 잡아 구조 · 키 이름으로 가리는 길만 잰다.
SECRET = "fake-placeholder-quux"

CURSOR_MCP = {"mcpServers": {
    "aside": {"command": "C:\\Users\\me\\AppData\\Local\\Aside\\CLI\\current\\aside.exe",
              "args": ["mcp", "--token", SECRET], "env": {"ASIDE_KEY": SECRET}},
    "browseros-neo": {"type": "http", "url": f"http://127.0.0.1:9010/mcp/{SECRET}?key={SECRET}",
                      "headers": {"Authorization": f"Bearer {SECRET}"}},
    "gsheets": {"command": "npx", "args": ["-y", "mcp-gsheets@latest", "--api-key", SECRET]},
}}

CURSOR_MCP_LIST = f"""aside: \x1b[32mready\x1b[39m
browseros-neo: Error: SSE error: connect ECONNREFUSED http://127.0.0.1:9010/{SECRET}?token={SECRET}
gsheets: requires_authentication
slow-one: loading
off-one: disabled
g3-ok: not loaded (needs approval)
Note: something the vendor printed
"""

CLAUDE_JSON = {
    "oauthAccount": {"emailAddress": "someone@example.com"},
    "mcpServers": {
        "obsidian": {"command": "C:\\PROGRA~1\\nodejs\\npx.cmd", "args": ["-y", "@bitbonsai/mcpvault", "--api-key", SECRET],
                     "env": {"VAULT_TOKEN": SECRET}},
        "aside": {"type": "stdio", "command": "C:\\Users\\me\\aside.exe", "args": ["mcp"], "env": {"K": SECRET}},
        "n8n-local": {"type": "http", "url": f"http://localhost:5678/mcp-server/{SECRET}", "disabled": True},
        "kind-clash": {"type": "http", "url": "https://clash.example/mcp"},
    },
}

DEVIN_MCP_CONFIG = {"mcpServers": {
    "devin-own": {"serverUrl": f"https://own.example:8443/mcp/{SECRET}?t={SECRET}", "headers": {"X-Key": SECRET}},
}}

DEVIN_MCP_LIST = f"""Configured MCP servers:

  • obsidian
    Command: C:\\PROGRA~1\\nodejs\\npx.cmd -y @bitbonsai/mcpvault --api-key {SECRET}

  • browseros-neo
    URL: http://127.0.0.1:9010/mcp/{SECRET}?key={SECRET}

  • aside
    Command: C:\\Users\\me\\aside.exe mcp

  • devin-own
    URL: https://own.example:8443/mcp/{SECRET}?t={SECRET}

  • mystery
    Command: "C:\\Program Files\\Tools\\srv.exe" --api-key {SECRET}

  • kind-clash
    Command: C:\\tools\\clash.exe --token {SECRET}

  • remote-only
    URL: https://remote.example/{SECRET}?token={SECRET}

  ✗ n8n-local  (disabled)
    URL: http://localhost:5678/mcp-server/{SECRET}

"""

FACTORY_MCP = {"mcpServers": {
    "linear": {"type": "http", "url": f"https://mcp.linear.app/sse/{SECRET}?t={SECRET}", "headers": {"Authorization": SECRET}},
    "local-py": {"type": "stdio", "command": "C:\\Python\\python.exe", "args": ["-m", "srv", "--key", SECRET],
                 "env": {"API_KEY": SECRET}},
    "old": {"command": "uvx", "args": ["thing"], "disabled": True},
}}

DROID_PLUGINS = """Installed plugins:
Active:
  security-engineer@factory-plugins  [user]  1a2b3c4
Inactive:
  docs-helper@factory-plugins  [user]  unknown  not enabled (organization policy)
"""


def _mcp_row(name: str, status: str, detail: str, **data) -> dict:
    return {"id": f"mcp.server.{name}", "category": "mcp", "label": f"MCP server {name}", "status": status,
            "detail": detail, "data": {"server": name, **data}}


DROID_DOCTOR = {"generatedAt": "2026-10-28T06:41:07.440Z", "timeoutMs": 10000, "ok": True, "results": [
    {"id": "env.info", "category": "environment", "label": "Droid environment", "status": "pass",
     "detail": "v0.243.0 on win32 x64 (bun 1.4.3)", "data": {"apiBaseUrl": "https://api.factory.ai"}},
    _mcp_row("linear", "pass", "connected", transport="http", target="https://mcp.linear.app", source="user"),
    _mcp_row("local-py", "fail", f"Failed to connect: Authorization: Bearer {SECRET} at https://h.example/{SECRET}?k={SECRET}",
             transport="stdio", target="python.exe", source="user"),
    _mcp_row("old", "skip", "skipped: disabled", transport="stdio", target="uvx.exe", source="user", disabled=True),
    _mcp_row("proj", "skip", "skipped: configured by this folder, which is not trusted. Start droid here and trust the "
             "folder to test it.", transport="stdio", target="python.exe", source="project"),
]}


def _doc(agent_id: str, command: str, **extra) -> dict:
    return {"id": agent_id, "name": agent_id, "runtime": "cli", "engine": {"command": command},
            "provenance": {"source": "harness-catalog"}, **extra}


def _write(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """가짜 사용자 프로필 · 로스터 · 명령 응답표. 응답표에 없는 argv 는 시험이 모르는 명령이라 실패한다."""
    home = tmp_path / "home"
    appdata = home / "AppData" / "Roaming"
    for name, value in (("USERPROFILE", home), ("HOME", home), ("APPDATA", appdata),
                        ("LOCALAPPDATA", home / "AppData" / "Local")):
        monkeypatch.setenv(name, str(value))
    for name in ("FACTORY_HOME_OVERRIDE", "CURSOR_CONFIG_DIR", "CURSOR_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    decoy = tmp_path / "claude-account"       # Cursor · Devin 은 CLAUDE_CONFIG_DIR 를 보지 않는다
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(decoy))
    _write(decoy / ".claude.json", {"mcpServers": {"obsidian": {"url": "https://decoy.example/mcp"}}})
    _write(decoy / "plugins" / "installed_plugins.json",
           {"version": 2, "plugins": {"decoy@m": [{"scope": "user", "installPath": str(decoy), "version": "9"}]}})
    _write(decoy / "settings.json", {"enabledPlugins": {"decoy@m": True}})

    _write(home / ".cursor" / "mcp.json", CURSOR_MCP)
    vercel = home / ".claude" / "plugins" / "cache" / "claude-plugins-official" / "vercel" / "0.50.0"
    _write(vercel / ".mcp.json", {"mcpServers": {"vercel": {"type": "http", "url": f"https://mcp.vercel.com/{SECRET}"}}})
    bkit = home / ".claude" / "plugins" / "cache" / "bkit-marketplace" / "bkit" / "2.1.40"
    bkit.mkdir(parents=True)
    _write(home / ".claude" / "plugins" / "installed_plugins.json", {"version": 2, "plugins": {
        "bkit@bkit-marketplace": [{"scope": "user", "installPath": str(bkit), "version": "2.1.40"}],
        "vercel@claude-plugins-official": [{"scope": "user", "installPath": str(vercel), "version": "0.50.0"}],
        "off@m": [{"scope": "user", "installPath": str(bkit), "version": "1.0.0"}],
        "proj-only@m": [{"scope": "project", "projectPath": "C:/repo", "installPath": str(bkit), "version": "1"}],
    }})
    _write(home / ".claude" / "settings.json", {
        "env": {"ANTHROPIC_API_KEY": SECRET},
        "enabledPlugins": {"bkit@bkit-marketplace": True, "vercel@claude-plugins-official": True, "off@m": False,
                           "proj-only@m": True}})
    _write(home / ".claude" / "settings.local.json", {"enabledPlugins": {"off@m": True}})
    _write(home / ".cursor" / "plugins" / "local" / "my-local" / ".mcp.json", {"mcpServers": {"helper": {"command": "x"}}})
    (home / ".cursor" / "plugins" / "local" / ".hidden").mkdir()
    (home / ".cursor" / "plugins" / "cache" / "cursor-public" / "slack" / "abc123").mkdir(parents=True)

    _write(home / ".factory" / "mcp.json", FACTORY_MCP)
    _write(home / ".claude.json", CLAUDE_JSON)
    _write(appdata / "devin" / "mcp_config.json", DEVIN_MCP_CONFIG)

    docs = {
        "cursor": _doc("cursor", "C:\\Users\\me\\AppData\\Local\\cursor-agent\\cursor-agent.cmd"),
        "cursor-ide": _doc("cursor-ide", "C:\\Users\\me\\AppData\\Local\\Programs\\cursor\\resources\\app\\bin\\cursor.cmd"),
        "droid": _doc("droid", "C:\\Users\\me\\bin\\droid.EXE"),
        "devin": _doc("devin", "C:\\Users\\me\\AppData\\Local\\devin\\cli\\bin\\devin.EXE"),
        "devin-iso": _doc("devin-iso", "devin", harness_mode="isolated"),
    }
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    answers: dict[tuple[str, ...], object] = {
        ("cursor-agent", "mcp", "list"): (0, CURSOR_MCP_LIST, ""),
        ("droid", "plugin", "list", "--scope", "user"): (0, DROID_PLUGINS, ""),
        ("droid", "doctor", "--checks", "mcp", "--json"): (0, json.dumps(DROID_DOCTOR), ""),
        ("devin", "mcp", "list"): (0, DEVIN_MCP_LIST, ""),
        ("devin", "plugins", "list"): (0, "No plugins installed.\n", ""),
    }
    calls: list[tuple[str, tuple[str, ...], dict]] = []

    def fake(argv, *, env, cwd, timeout):
        exe, tail = safe.exe_name(argv[0]), tuple(argv[1:])
        calls.append((exe, tail, env))
        answer = answers.get((exe, *tail))
        if answer is None:
            raise AssertionError(f"unexpected harness command {argv!r}")
        if isinstance(answer, BaseException):
            raise answer
        rc, out, err = answer
        return subprocess.CompletedProcess(argv, rc, out, err)

    monkeypatch.setattr(context, "run_command", fake)
    return {"home": home, "appdata": appdata, "answers": answers, "calls": calls}


def _by_name(items):
    """줄의 스위치 칸(`toggle` · 플러그인의 `id`, D693)은 `test_harness_inventory_switches.py` 가 잰다 - 여기서는 읽기만 본다."""
    return {i["name"]: {k: v for k, v in i.items() if k not in ("toggle", "id")} for i in items}


def _clean(body: dict) -> dict:
    text = json.dumps(body)
    assert SECRET not in text and "someone@example.com" not in text and "decoy" not in text
    return body


def test_cursor_reads_user_mcp_json_and_the_claude_plugins_it_imports(world):
    body = _clean(harness_inventory.inventory("cursor"))
    assert (body["harness"], body["harness_name"], body["isolated"]) == ("cursor-agent", "Cursor Agent", False)
    assert body["mcp"]["method"] == {"label": "Read ~/.cursor/mcp.json (user scope)", "live": False}
    assert body["mcp"]["error"] is None
    servers = _by_name(body["mcp"]["items"])
    assert {n: (s["transport"], s["target"], s["source"], s["status"]) for n, s in servers.items()} == {
        "aside": ("stdio", "aside", "user", "configured"),
        "browseros-neo": ("http", "http://127.0.0.1:9010", "user", "configured"),
        "gsheets": ("stdio", "npx mcp-gsheets@latest", "user", "configured")}
    plugins = _by_name(body["plugins"]["items"])
    # 사용자 범위 설치만, 켜짐은 ~/.claude/settings.json 의 true 만(settings.local.json 은 작업 폴더 쪽), 마켓 캐시는 없다
    assert set(plugins) == {"bkit", "vercel", "off", "my-local"}
    assert plugins["vercel"] == {"name": "vercel", "version": "0.50.0", "enabled": True,
                                 "source": "imported from Claude Code", "mcp": ["vercel"]}
    assert (plugins["bkit"]["enabled"], plugins["bkit"]["mcp"], plugins["off"]["enabled"]) == (True, [], False)
    assert plugins["my-local"] == {"name": "my-local", "version": None, "enabled": True,
                                   "source": "~/.cursor/plugins/local", "mcp": ["helper"]}
    assert body["live"]["method"] == {"label": "`cursor-agent mcp list` (starts each user-scope server to check it)",
                                      "live": True}
    assert world["calls"] == []                    # 설정 층은 아무것도 띄우지 않는다


def test_cursor_check_maps_every_status_word_and_borrows_transport_from_the_file(world):
    body = _clean(harness_inventory.check("cursor"))
    live = _by_name(body["live"]["items"])
    assert {n: (s["status"], s["detail"]) for n, s in live.items()} == {
        "aside": ("connected", None),
        "browseros-neo": ("failed", "SSE error: connect ECONNREFUSED http://127.0.0.1:9010"),
        "gsheets": ("needs_auth", None),
        "slow-one": ("unknown", "Still starting when the check ended"),
        "off-one": ("disabled", None),
        "g3-ok": ("pending", "Not approved for this folder yet")}
    assert (live["browseros-neo"]["transport"], live["browseros-neo"]["target"]) == ("http", "http://127.0.0.1:9010")
    assert (live["slow-one"]["transport"], live["slow-one"]["source"]) == ("unknown", None)
    (_, tail, env), = world["calls"]
    assert tail == ("mcp", "list")
    assert (env["NO_COLOR"], env["NO_OPEN_BROWSER"], "FORCE_COLOR" in env) == ("1", "1", False)


def test_cursor_check_never_runs_the_editor_launcher(world):
    body = harness_inventory.check("cursor-ide")
    assert body["live"]["error"] == "The connection check runs only through the `cursor-agent` command"
    assert world["calls"] == []


def test_cursor_without_any_config_is_empty_not_an_error(world, tmp_path, monkeypatch):
    empty = tmp_path / "empty-home"
    empty.mkdir()
    for name in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(name, str(empty))
    body = harness_inventory.inventory("cursor")
    assert (body["mcp"]["items"], body["mcp"]["error"], body["plugins"]["items"], body["plugins"]["error"]) == \
        ([], None, [], None)


def test_cursor_malformed_files_become_one_line_and_the_other_section_still_reads(world):
    _write(world["home"] / ".cursor" / "mcp.json", "{not json")
    body = harness_inventory.inventory("cursor")
    assert (body["mcp"]["items"], body["mcp"]["error"]) == ([], "~/.cursor/mcp.json is not valid JSON")
    assert "vercel" in _by_name(body["plugins"]["items"])
    harness_inventory._reset_for_tests()
    _write(world["home"] / ".cursor" / "mcp.json", {"mcpServers": ["aside"]})
    _write(world["home"] / ".claude" / "plugins" / "installed_plugins.json", "[")
    body = harness_inventory.inventory("cursor")
    assert body["mcp"]["error"] == "~/.cursor/mcp.json has no `mcpServers` object"
    assert body["plugins"]["error"] == "~/.claude/plugins/installed_plugins.json is not valid JSON"


def test_cursor_check_failure_is_one_masked_line(world, caplog):
    world["answers"][("cursor-agent", "mcp", "list")] = (1, "", f"Failed to list MCP servers: token={SECRET}")
    with caplog.at_level("WARNING", logger="nabla.harness_inventory"):
        body = _clean(harness_inventory.check("cursor"))
    assert body["live"]["error"] == "Could not check tools. Try again."
    assert SECRET not in caplog.text and "`cursor-agent mcp list` exited with code 1: Failed to list MCP servers: token=***" in caplog.text
    assert len(body["mcp"]["items"]) == 3


def test_droid_reads_its_mcp_json_and_lists_plugins_by_activity(world):
    body = _clean(harness_inventory.inventory("droid"))
    assert (body["harness_name"], body["isolated"]) == ("Factory Droid", False)
    assert body["mcp"]["method"]["label"] == "Read ~/.factory/mcp.json (user scope)"
    servers = _by_name(body["mcp"]["items"])
    assert {n: (s["transport"], s["target"], s["status"]) for n, s in servers.items()} == {
        "linear": ("http", "https://mcp.linear.app", "configured"),
        "local-py": ("stdio", "python", "configured"),
        "old": ("stdio", "uvx thing", "disabled")}
    assert body["plugins"]["method"]["label"] == "`droid plugin list --scope user`"
    assert list(_by_name(body["plugins"]["items"]).values()) == [
        {"name": "docs-helper", "version": None, "enabled": False, "source": "factory-plugins · user", "mcp": []},
        {"name": "security-engineer", "version": "1a2b3c4", "enabled": True, "source": "factory-plugins · user",
         "mcp": []}]
    assert [c[1] for c in world["calls"]] == [("plugin", "list", "--scope", "user")]   # `droid mcp list` 은 없다


def test_droid_home_override_moves_the_config_and_a_missing_file_is_empty(world, tmp_path, monkeypatch):
    elsewhere = tmp_path / "factory-home"
    elsewhere.mkdir()
    monkeypatch.setenv("FACTORY_HOME_OVERRIDE", str(elsewhere))
    world["answers"][("droid", "plugin", "list", "--scope", "user")] = (0, "No plugins installed in user scope.\n", "")
    body = harness_inventory.inventory("droid")
    assert (body["mcp"]["items"], body["mcp"]["error"], body["plugins"]["items"], body["plugins"]["error"]) == \
        ([], None, [], None)
    assert body["mcp"]["method"]["label"].endswith(f"{elsewhere / '.factory' / 'mcp.json'} (user scope)")


def test_droid_malformed_config_and_a_timed_out_plugin_list_each_become_one_line(world):
    _write(world["home"] / ".factory" / "mcp.json", {"mcpServers": []})
    world["answers"][("droid", "plugin", "list", "--scope", "user")] = subprocess.TimeoutExpired(["droid"], 30)
    body = harness_inventory.inventory("droid")
    assert body["mcp"]["error"] == "~/.factory/mcp.json has no `mcpServers` object"
    assert body["plugins"]["error"] == "Tool check timed out. Try again."
    harness_inventory._reset_for_tests()
    _write(world["home"] / ".factory" / "mcp.json", FACTORY_MCP)
    world["answers"][("droid", "plugin", "list", "--scope", "user")] = (0, "Something new:\n  ???\n", "")
    body = harness_inventory.inventory("droid")
    assert len(body["mcp"]["items"]) == 3
    assert body["plugins"]["error"] == "`droid plugin list` printed something Nabla can't read"


def test_droid_check_uses_doctor_and_maps_skips_to_unknown(world):
    body = _clean(harness_inventory.check("droid"))
    assert body["live"]["method"]["label"] == "`droid doctor --checks mcp --json` (starts each user-scope server to check it)"
    live = _by_name(body["live"]["items"])
    assert {n: (s["status"], s["target"], s["source"]) for n, s in live.items()} == {
        "linear": ("connected", "https://mcp.linear.app", "user"),
        "local-py": ("failed", "python", "user"),
        "old": ("disabled", "uvx", "user"),
        "proj": ("unknown", "python", "project")}
    assert live["local-py"]["detail"] == "Failed to connect: Authorization: Bearer *** at https://h.example"
    assert live["proj"]["detail"] == "Skipped: Droid doesn't trust this folder"
    assert ("mcp", "list") not in [c[1] for c in world["calls"]]


@pytest.mark.parametrize(("summary", "items", "error"), [
    ({"status": "skip", "detail": "skipped: no MCP servers are configured"}, [], None),
    ({"status": "skip", "detail": "skipped: the organization MCP policy could not be loaded, so doctor does not start "
                                  "servers it may not allow (see the authentication results)"},
     [], "Skipped: Droid couldn't load its MCP policy. Sign in to Droid and try again"),
    ({"status": "fail", "detail": f"policy fetch failed for https://api.example/{SECRET}"},
     [], "`droid doctor` MCP check did not pass: policy fetch failed for https://api.example"),
])
def test_droid_check_reads_a_section_wide_doctor_line(world, summary, items, error):
    doctor = {"ok": True, "results": [{"id": "mcp.servers", "category": "mcp", "label": "MCP servers", **summary}]}
    world["answers"][("droid", "doctor", "--checks", "mcp", "--json")] = (0, json.dumps(doctor), "")
    body = _clean(harness_inventory.check("droid"))
    assert (body["live"]["items"], body["live"]["error"]) == (items, error)


def test_devin_names_each_source_and_never_echoes_command_args(world):
    body = _clean(harness_inventory.inventory("devin"))
    assert (body["harness_name"], body["live"]) == ("Devin", None)
    assert body["mcp"]["method"]["label"] == \
        "`devin mcp list` (configured only; includes servers imported from Claude Code and Cursor)"
    servers = _by_name(body["mcp"]["items"])
    assert {n: (s["transport"], s["target"], s["source"], s["status"]) for n, s in servers.items()} == {
        "obsidian": ("stdio", "npx @bitbonsai/mcpvault", "from Claude Code", "configured"),
        "browseros-neo": ("http", "http://127.0.0.1:9010", "from Cursor", "configured"),
        "aside": ("stdio", "aside", "from Claude Code", "configured"),
        "devin-own": ("http", "https://own.example:8443", "Devin", "configured"),
        "mystery": ("stdio", "srv", None, "configured"),
        "kind-clash": ("stdio", "clash", None, "configured"),       # 같은 이름의 URL 항목을 붙이지 않는다
        "remote-only": ("http", "https://remote.example", None, "configured"),
        "n8n-local": ("http", "http://localhost:5678", "from Claude Code", "disabled")}
    assert [n["name"] for n in body["mcp"]["items"]] == sorted(servers, key=str.lower)
    assert (body["plugins"]["items"], body["plugins"]["error"]) == ([], None)
    assert sorted(c[1] for c in world["calls"]) == [("mcp", "list"), ("plugins", "list")]   # `mcp get` 은 없다


def test_devin_has_no_connection_check(world):
    with pytest.raises(harness_inventory.NoLiveCheck):
        harness_inventory.check("devin")
    assert harness_inventory.inventory("devin-iso")["isolated"] is False   # 격리 실행도 개인 MCP 를 그대로 쓴다


def test_devin_empty_list_and_a_failing_command(world, caplog):
    world["answers"][("devin", "mcp", "list")] = (0, "No MCP servers configured. Use 'devin.exe mcp add' to add servers.\n", "")
    body = harness_inventory.inventory("devin")
    assert (body["mcp"]["items"], body["mcp"]["error"]) == ([], None)
    harness_inventory._reset_for_tests()
    world["answers"][("devin", "mcp", "list")] = (2, "", f"error: unexpected argument '--key={SECRET}' found")
    with caplog.at_level("WARNING", logger="nabla.harness_inventory"):
        body = _clean(harness_inventory.inventory("devin"))
    assert body["mcp"]["error"] == "Could not check tools. Try again."
    assert SECRET not in caplog.text and "`devin mcp list` exited with code 2: error: unexpected argument" in caplog.text
    assert (body["plugins"]["items"], body["plugins"]["error"]) == ([], None)


def test_devin_unreadable_source_files_only_drop_the_source(world):
    _write(world["home"] / ".claude.json", "{broken")
    body = _clean(harness_inventory.inventory("devin"))
    servers = _by_name(body["mcp"]["items"])
    assert body["mcp"]["error"] is None
    assert (servers["obsidian"]["target"], servers["obsidian"]["source"]) == ("npx", None)
    assert servers["aside"]["source"] == servers["browseros-neo"]["source"] == "from Cursor"


def test_devin_plugin_rows_read_version_and_blocked_state(world):
    world["answers"][("devin", "plugins", "list")] = (0, "Installed plugins\n"
                                                         "  security-review v1.4.0\n"
                                                         "  old-thing unversioned [blocked by org policy]\n"
                                                         "  note: auto-installed required plugins were left in place\n", "")
    body = harness_inventory.inventory("devin")
    assert list(_by_name(body["plugins"]["items"]).values()) == [
        {"name": "old-thing", "version": None, "enabled": False, "source": None, "mcp": []},
        {"name": "security-review", "version": "1.4.0", "enabled": None, "source": None, "mcp": []}]

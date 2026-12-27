"""하네스 인벤토리의 Grok · Kimi · Hermes 수집기(`backend/harness_inventory/{grok,kimi,hermes}.py`).

벤더 출력과 파일 모양은 2026-10-28 이 기계에서 잰 것을 옮겼다(grok 1.0.13 · Kimi Code 2.2.0 · Hermes v0.20.2, 조사 보고 group2).
수집기 단위로 `harness_inventory.inventory` · `check` 를 부르고 명령은 `context.run_command` 를 가짜로 바꿔 응답표로만 답한다.
모든 시험은 env · 헤더 · 인자 · URL 경로 · URL 쿼리에 같은 표지(`SECRET`)를 심고 결과 JSON 에 그 표지가 없다고 잰다.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from backend import harness_inventory, roster
from backend.harness_inventory import context, safe

#: 키 꼴이 아닌 지어낸 표지(숫자도 `sk-` 같은 토큰 접두도 없다) — 비밀 검사가 키로 읽지 않고, `sanitize_field` 의 꼴 가리기도 못 잡아 구조 · 키 이름으로 가리는 길만 잰다.
#: 끝 네 글자도 `_clean` 이 따로 찾으니 출력에 나올 글자면 안 된다 — `value` 로 끝나면 `ValueError` 같은 이유 문장과 겹친다.
SECRET = "fake-placeholder-quux"
#: `hermes mcp test` 가 헤더 값을 가린다며 찍는 앞 4 · 뒤 4 글자.
PARTIAL = f"{SECRET[:4]}***{SECRET[-4:]}"
HERMES_EXE = "C:\\Users\\me\\AppData\\Local\\hermes\\hermes-agent\\bin\\hermes.EXE"


def _doc(agent_id: str, command: str, mode: str | None = None, **engine) -> dict:
    return {"id": agent_id, "name": agent_id, "runtime": "cli", "harness_mode": mode,
            "engine": {"model_id": agent_id, "command": command, **engine}, "provenance": {"source": "harness-catalog"}}


def _write(path: Path, body) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    return path


def _by_name(items):
    """줄의 스위치 칸(`toggle` · 플러그인의 `id`, D693)은 `test_harness_inventory_switches.py` 가 잰다 - 여기서는 읽기만 본다."""
    return {i["name"]: {k: v for k, v in i.items() if k not in ("toggle", "id")} for i in items}


def _clean(body: dict) -> dict:
    text = json.dumps(body)
    assert SECRET not in text and PARTIAL not in text and SECRET[-4:] not in text
    return body


GROK_INSPECT = {
    "grokVersion": "1.0.13",
    "mcpServers": [
        {"name": "fusion", "transport": "http", "target": f"http://127.0.0.1:27182/mcp/{SECRET}?k={SECRET}",
         "source": {"type": "configToml", "path": "C:\\Users\\me\\.grok\\config.toml"}},
        {"name": "obsidian", "transport": "stdio", "target": "C:\\PROGRA~1\\nodejs\\npx.cmd",
         "source": {"type": "claudeJson", "path": "C:\\Users\\me\\.claude.json"}, "compatibilityStatus": "enabled", "vendor": "claude"},
        {"name": "figma", "transport": "http", "target": f"https://mcp.figma.com/mcp?token={SECRET}",
         "source": {"type": "claudeJson", "path": "C:\\Users\\me\\.claude.json"}, "disabled": True,
         "compatibilityStatus": "disabled", "vendor": "claude"},
        {"name": "bkit-pdca", "transport": "stdio", "target": f"node --key={SECRET}",
         "source": {"type": "plugin", "plugin_name": "bkit", "path": "C:\\x"}},
        {"name": "vercel", "transport": "http", "target": "https://mcp.vercel.com",
         "source": {"type": "plugin", "plugin_name": "vercel", "path": "C:\\x"}},
        {"name": "dotmcp", "transport": "stdio", "target": f'"C:\\Program Files\\tool\\srv.exe" --token {SECRET}',
         "source": {"type": "mcpJson", "path": "C:\\proj\\.mcp.json"}},
    ],
    "plugins": [],   # 시험마다 home 아래 경로로 채운다
    "skills": [{"name": "s", "source": {"type": "plugin", "plugin_name": "pstack"}}],
    "agents": [], "hooks": [],
}

GROK_MCP_LIST = [
    {"url": f"http://127.0.0.1:27182/mcp/{SECRET}", "headers": {"Authorization": SECRET}, "enabled": True,
     "name": "fusion", "scope": "user"},
    {"command": "npx", "args": ["-y", "@scope/pkg", "--token", SECRET], "env": {"K": SECRET}, "enabled": False,
     "name": "local-off", "scope": "user"},
]

GROK_DOCTOR = {
    "sources": [{"path": "~/.grok/config.toml", "status": {"status": "found", "server_count": 1}}],
    "servers": [
        {"name": "fusion", "transport": "http", "target": f"http://127.0.0.1:27182/mcp/{SECRET}", "source": "config",
         "checks": [{"label": "server started", "passed": True, "detail": "5.0s"},
                    {"label": "handshake failed", "passed": False,
                     "detail": f"error sending request for url (http://127.0.0.1:27182/mcp/{SECRET}?k={SECRET})",
                     "hint": "check server logs"}], "healthy": False},
        {"name": "obsidian", "transport": "stdio", "target": f"C:\\PROGRA~1\\nodejs\\npx.cmd -y x --api-key {SECRET}",
         "source": "config", "checks": [{"label": "command found", "passed": True, "detail": "C:\\x"},
                                        {"label": "handshake OK", "passed": True, "detail": "protocol 2025-11-25"},
                                        {"label": "3 tools discovered", "passed": True, "detail": ""}], "healthy": True},
        {"name": "bkit-pdca", "transport": "stdio", "target": f"node --key={SECRET}", "source": "config",
         "checks": [{"label": "command not found", "passed": False, "detail": SECRET,
                     "hint": "verify the binary exists and is in PATH"}], "healthy": False},
        {"name": "dotmcp", "transport": "stdio", "target": "srv", "source": "config",
         "checks": [{"label": "folder untrusted", "passed": False, "detail": "",
                     "hint": "re-run with --trust to allow repo-local servers"}], "healthy": False},
        {"name": "doctor-only", "transport": "stdio", "target": f"C:\\x\\python.exe -I C:\\s\\{SECRET}.py grok",
         "source": "config", "checks": [{"label": "1 tool discovered", "passed": True, "detail": ""}], "healthy": True},
    ],
    "healthy_count": 2, "failing_count": 3,
}

KIMI_MCP = {"mcpServers": {
    "fusion": {"url": f"http://127.0.0.1:27182/mcp/{SECRET}?token={SECRET}", "headers": {"Authorization": f"Bearer {SECRET}"}},
    "cad-ir": {"command": "uv", "args": ["run", "--token", SECRET], "env": {"API_KEY": SECRET}},
    "off-one": {"transport": "sse", "url": "https://sse.example/mcp", "enabled": False},
}}

HERMES_CONFIG = f"""
model:
  default: some-model
mcp_servers:
  aside:
    command: 'C:\\Users\\me\\AppData\\Local\\Aside\\CLI\\current\\aside.exe'
    args: [mcp]
    connect_timeout: 60
  gcal:
    command: npx
    args: ['-y', '@cocal/google-calendar-mcp@2.6.2']
    env:
      GOOGLE_OAUTH_CREDENTIALS: '{SECRET}'
    connect_timeout: 120
  remote:
    url: 'https://r.example/{SECRET}?key={SECRET}'
    transport: sse
    headers:
      Authorization: 'Bearer {SECRET}'
  retired:
    command: x
    enabled: 'no'
  stringy-on:
    command: y
    enabled: 'yes'
  oauth-srv:
    url: https://o.example/mcp
    auth: oauth
  'bad name':
    command: z
  '-flag':
    command: z
plugins:
  enabled: [platforms/buzz]
"""

HERMES_PLUGINS = [
    {"name": "buzz-platform", "status": "enabled", "version": "1.0.0", "description": "x", "source": "bundled"},
    {"name": "epsilon", "status": "enabled", "version": "0.1.0", "description": f"key {SECRET}", "source": "git"},
    {"name": "browser-use", "status": "not enabled", "version": "1.0.0", "description": "y", "source": "bundled"},
    {"name": "old", "status": "disabled", "source": f"C:\\{SECRET}"},
]


def _hermes_test(lines: list[str]) -> str:
    return "\n" + "\n".join(f"  {line}" for line in lines) + "\n"


HERMES_TESTS = {
    "aside": _hermes_test(["Testing 'aside'...", "Transport: stdio → C:\\x\\aside.exe", "Auth: none",
                           "✓ Connected (1296ms)", "✓ Tools discovered: 2", "", f"  open_url    opens {SECRET}"]),
    "gcal": _hermes_test(["Testing 'gcal'...", "Transport: stdio → npx", "Auth: none",
                          f"✗ Connection failed (11160ms): ConnectError: refused by https://g.example/{SECRET}?token={SECRET}"]),
    "remote": _hermes_test(["Testing 'remote'...", f"Transport: HTTP → https://r.example/{SECRET}?key={SECRET}",
                            f"  Authorization: {PARTIAL}", "✓ Connected (80ms)", "✓ Tools discovered: 5"]),
    "stringy-on": "\n  ✗ Server 'stringy-on' not found in config.\n  Available: aside, gcal\n",
}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """가짜 사용자 프로필 · 로스터 · 명령 응답표. 응답표에 없는 argv 는 시험이 모르는 명령이라 실패한다."""
    home, local = tmp_path / "home", tmp_path / "local"
    home.mkdir()
    local.mkdir()
    for name, value in (("USERPROFILE", home), ("HOME", home), ("LOCALAPPDATA", local), ("APPDATA", tmp_path / "roaming")):
        monkeypatch.setenv(name, str(value))
    for name in ("GROK_HOME", "KIMI_CODE_HOME", "HERMES_HOME", "HERMES_SAFE_MODE", "HERMES_YOLO_MODE",
                 "HERMES_ACCEPT_HOOKS", "RUST_LOG", "NABLA_HERMES_ROOT"):
        monkeypatch.delenv(name, raising=False)
    hermes_root = local / "hermes" if sys.platform == "win32" else home / ".hermes"
    personal = hermes_root / "profiles" / "personal"
    _write(hermes_root / "active_profile", "personal\n")
    _write(personal / "config.yaml", HERMES_CONFIG)
    _write(personal / "cache" / "plugin_toolset_keys.json", {"toolset_keys": [], "portable_mcp": ["epsilon__quotes", "aside"]})
    (hermes_root / "profiles" / "nabla-worker").mkdir(parents=True)

    inspect = {**GROK_INSPECT, "plugins": [
        {"name": "pstack", "scope": "user", "path": str(home / ".claude" / "plugins" / "cache" / "pstack"), "enabled": True,
         "provides": {"skills": 65, "agents": 1, "hooks": True, "mcpServers": 0}},
        {"name": "bkit", "scope": "user", "path": str(home / ".claude" / "plugins" / "cache" / "bkit"), "enabled": True,
         "provides": {"skills": 44, "agents": 1, "hooks": True, "mcpServers": 0}},
        {"name": "dummy", "scope": "user", "path": str(home / ".grok" / "plugins" / "dummy"), "enabled": True,
         "provides": {"skills": 0, "agents": 0, "hooks": False, "mcpServers": 1}},
        {"name": "empty", "scope": "user", "path": str(home / ".grok" / "plugins" / "empty"), "enabled": True,
         "provides": {"skills": 0, "agents": 0, "hooks": False, "mcpServers": 0}},
    ]}
    docs = {
        "grok": _doc("grok", "C:\\Users\\me\\AppData\\Roaming\\npm\\grok.CMD"),
        "kimi": _doc("kimi", "C:\\Users\\me\\.kimi-code\\bin\\kimi.EXE"),
        "hermes": _doc("hermes", HERMES_EXE, headless={"args": ["--profile", "personal", "-z", "{prompt}"]}),
        "hermes-worker": _doc("hermes-worker", HERMES_EXE, args=["chat", "-q", "{prompt}"],
                              env={"HERMES_HOME": str(hermes_root / "profiles" / "nabla-worker")}),
        "hermes-active": _doc("hermes-active", HERMES_EXE),
        "hermes-ghost": _doc("hermes-ghost", HERMES_EXE, headless={"args": ["--profile", "ghost", "-z", "{prompt}"]}),
        "grok-iso": _doc("grok-iso", "grok", mode="isolated"),
        "hermes-iso": _doc("hermes-iso", HERMES_EXE, mode="isolated", headless={"args": ["-p", "personal"]}),
    }
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    answers: dict[tuple[str, ...], object] = {
        ("grok", "inspect", "--json"): (0, json.dumps(inspect), ""),
        ("grok", "mcp", "list", "--json"): (0, json.dumps(GROK_MCP_LIST), ""),
        ("grok", "plugin", "list", "--json"): (0, json.dumps([{"name": "market-plug", "version": "1.2.0", "enabled": True}]), ""),
        ("grok", "mcp", "doctor", "--json"): (1, json.dumps(GROK_DOCTOR),
                                              f"\x1b[31mERROR\x1b[0m worker quit http://127.0.0.1:27182/mcp/{SECRET}"),
        ("hermes", "plugins", "list", "--json"): (0, json.dumps(HERMES_PLUGINS), ""),
        **{("hermes", "mcp", "test", name): (0, text, "") for name, text in HERMES_TESTS.items()},
    }
    calls: list[tuple[str, tuple[str, ...], dict, str]] = []

    def fake(argv, *, env, cwd, timeout):
        exe, tail = safe.exe_name(argv[0]), tuple(argv[1:])
        calls.append((exe, tail, env, argv[0]))
        answer = answers.get((exe, *tail))
        if answer is None:
            raise AssertionError(f"unexpected harness command {argv!r}")
        if isinstance(answer, BaseException):
            raise answer
        rc, out, err = answer
        return subprocess.CompletedProcess(argv, rc, out, err)

    monkeypatch.setattr(context, "run_command", fake)
    return {"home": home, "hermes_root": hermes_root, "personal": personal, "docs": docs, "answers": answers,
            "calls": calls, "inspect": inspect}


# ── Grok ──────────────────────────────────────────────────────────────────────────────────────────────

def test_grok_lists_attached_and_switched_off_servers_with_their_origin(world):
    body = _clean(harness_inventory.inventory("grok"))
    assert (body["harness_name"], body["isolated"], body["mcp"]["error"]) == ("Grok Build", False, None)
    servers = _by_name(body["mcp"]["items"])
    assert set(servers) == {"fusion", "obsidian", "bkit-pdca", "vercel", "dotmcp", "local-off"}   # 호환 층을 끈 figma 는 없다
    assert servers["fusion"] == {"name": "fusion", "transport": "http", "target": "http://127.0.0.1:27182", "source": "user",
                                 "status": "configured", "detail": None, "tools": None}
    assert (servers["obsidian"]["target"], servers["obsidian"]["source"]) == ("npx", "from Claude Code")
    assert (servers["bkit-pdca"]["target"], servers["bkit-pdca"]["source"]) == ("node", "plugin bkit")
    assert (servers["vercel"]["target"], servers["vercel"]["source"]) == ("https://mcp.vercel.com", "plugin vercel")
    assert (servers["dotmcp"]["target"], servers["dotmcp"]["source"]) == ("srv", ".mcp.json")
    assert {k: servers["local-off"][k] for k in ("status", "target", "source")} == \
        {"status": "disabled", "target": "npx @scope/pkg", "source": "user"}
    assert body["mcp"]["method"]["label"].startswith("`grok inspect --json`")
    assert body["live"] == {"method": {"label": "`grok mcp doctor --json` (starts each server to check it)", "live": True},
                            "items": [], "error": None, "checked_at": None}


def test_grok_plugins_count_servers_by_origin_and_only_call_loaded_ones_enabled(world):
    plugins = _by_name(_clean(harness_inventory.inventory("grok"))["plugins"]["items"])
    assert plugins["bkit"] == {"name": "bkit", "version": None, "enabled": True, "source": "from Claude Code · user",
                               "mcp": ["bkit-pdca"]}                  # `provides` 는 0 이라고 쓴다 — 출처로 센다
    assert plugins["pstack"]["enabled"] is True                       # 스킬이 실렸다
    assert plugins["dummy"]["enabled"] is False and plugins["dummy"]["source"] == "user"   # 낼 것이 있는데 아무것도 안 실렸다
    assert plugins["empty"]["enabled"] is None
    assert plugins["market-plug"] == {"name": "market-plug", "version": "1.2.0", "enabled": True, "source": None, "mcp": []}


def test_grok_calls_the_real_binary_with_tracing_off_and_shares_one_inspect(world):
    exe = world["home"] / ".grok" / "bin" / ("grok.exe" if sys.platform == "win32" else "grok")
    _write(exe, "")
    harness_inventory.inventory("grok")
    assert sorted(c[1] for c in world["calls"]) == [("inspect", "--json"), ("mcp", "list", "--json"),
                                                    ("plugin", "list", "--json")]
    assert all(c[3] == str(exe) and c[2]["RUST_LOG"] == "off" and c[2]["NO_COLOR"] == "1" for c in world["calls"])


def test_grok_account_home_without_a_binary_borrows_the_default_one_instead_of_the_shim(world, tmp_path, monkeypatch):
    account = tmp_path / "grok-account"
    account.mkdir()
    monkeypatch.setenv("GROK_HOME", str(account))
    harness_inventory.inventory("grok")
    assert {c[3] for c in world["calls"]} == {"C:\\Users\\me\\AppData\\Roaming\\npm\\grok.CMD"}   # 어느 쪽에도 없으면 shim
    harness_inventory._reset_for_tests()
    world["calls"].clear()
    _write(world["home"] / ".grok" / "bin" / ("grok.exe" if sys.platform == "win32" else "grok"), "")
    harness_inventory.inventory("grok")
    assert {Path(c[3]).parent.parent for c in world["calls"]} == {world["home"] / ".grok"}
    assert all(c[2]["GROK_HOME"] == str(account) for c in world["calls"])


def test_grok_with_nothing_configured_is_empty_without_errors(world):
    world["answers"][("grok", "inspect", "--json")] = (0, json.dumps({"mcpServers": [], "plugins": []}), "")
    world["answers"][("grok", "mcp", "list", "--json")] = (0, "[]", "")
    world["answers"][("grok", "plugin", "list", "--json")] = (0, "[]", "")
    body = harness_inventory.inventory("grok")
    assert (body["mcp"]["items"], body["mcp"]["error"], body["plugins"]["items"], body["plugins"]["error"]) == ([], None, [], None)


def test_grok_unreadable_output_and_failed_commands_become_one_masked_line(world):
    world["answers"][("grok", "mcp", "list", "--json")] = (1, "", f"Error: token={SECRET} at https://x.example/{SECRET}")
    world["answers"][("grok", "plugin", "list", "--json")] = subprocess.TimeoutExpired(["grok"], 20)
    body = _clean(harness_inventory.inventory("grok"))
    assert "local-off" not in _by_name(body["mcp"]["items"]) and "fusion" in _by_name(body["mcp"]["items"])
    assert "market-plug" not in _by_name(body["plugins"]["items"]) and body["plugins"]["error"] is None
    harness_inventory._reset_for_tests()
    world["answers"][("grok", "inspect", "--json")] = (0, f"not json {SECRET}", "")
    body = _clean(harness_inventory.inventory("grok"))
    assert body["mcp"]["error"] == body["plugins"]["error"] == "Could not read tool list."
    harness_inventory._reset_for_tests()
    world["answers"][("grok", "inspect", "--json")] = subprocess.TimeoutExpired(["grok"], 30)
    assert harness_inventory.inventory("grok")["mcp"]["error"] == "Tool check timed out. Try again."


def test_grok_check_reads_doctor_statuses_and_keeps_configured_targets(world):
    body = _clean(harness_inventory.check("grok"))
    live = _by_name(body["live"]["items"])
    assert {n: (s["status"], s["tools"]) for n, s in live.items()} == {
        "fusion": ("failed", None), "obsidian": ("connected", 3), "bkit-pdca": ("failed", None),
        "dotmcp": ("pending", None), "doctor-only": ("connected", 1), "vercel": ("unknown", None),
        "local-off": ("disabled", None)}
    assert live["fusion"]["detail"] == "handshake failed (check server logs)"
    assert live["bkit-pdca"]["detail"] == "command not found (verify the binary exists and is in PATH)"
    assert live["dotmcp"]["detail"].startswith("folder untrusted")
    assert (live["fusion"]["target"], live["fusion"]["source"]) == ("http://127.0.0.1:27182", "user")
    assert (live["obsidian"]["source"], live["doctor-only"]["target"]) == ("from Claude Code", "python")
    assert live["vercel"]["detail"] == "`grok mcp doctor` did not check this server"
    assert ("mcp", "doctor", "--json") in [c[1] for c in world["calls"]]
    assert all("--trust" not in c[1] for c in world["calls"])


def test_isolated_grok_runs_drop_personal_servers(world):
    assert harness_inventory.inventory("grok-iso")["isolated"] is True


# ── Kimi ──────────────────────────────────────────────────────────────────────────────────────────────

def _kimi_plugins(home: Path, tmp_path: Path) -> None:
    tools, off, broken = tmp_path / "p-tools", tmp_path / "p-off", tmp_path / "p-broken"
    _write(tools / "kimi.plugin.json", {"name": "tools", "version": "0.2.0", "mcpServers": {
        "search": {"url": f"https://s.example/{SECRET}?q={SECRET}", "headers": {"X-Key": SECRET}},
        "quiet": {"command": "node", "args": [SECRET], "env": {"T": SECRET}}}})
    _write(off / ".kimi-plugin" / "plugin.json", {"name": "off-plug", "version": "1.0.0", "mcpServers": {"x": {"command": "y"}}})
    broken.mkdir()
    _write(home / "plugins" / "installed.json", {"version": 1, "plugins": [
        {"id": "tools", "root": str(tools), "source": "github", "enabled": True, "originalSource": f"https://github.com/{SECRET}",
         "capabilities": {"mcpServers": {"quiet": {"enabled": False}}}},
        {"id": "off-plug", "root": str(off), "source": "local-path", "enabled": False},
        {"id": "broken", "root": str(broken), "source": f"C:\\{SECRET}", "enabled": True},
    ]})


def test_kimi_reads_user_mcp_json_and_enabled_plugin_servers_without_running_anything(world, tmp_path):
    kimi_home = world["home"] / ".kimi-code"
    _write(kimi_home / "mcp.json", KIMI_MCP)
    _kimi_plugins(kimi_home, tmp_path)
    body = _clean(harness_inventory.inventory("kimi"))
    servers = _by_name(body["mcp"]["items"])
    assert set(servers) == {"fusion", "cad-ir", "off-one", "plugin-tools:search", "plugin-tools:quiet"}
    assert servers["fusion"] == {"name": "fusion", "transport": "http", "target": "http://127.0.0.1:27182", "source": "user",
                                 "status": "configured", "detail": None, "tools": None}
    assert (servers["cad-ir"]["transport"], servers["cad-ir"]["target"]) == ("stdio", "uv")
    assert (servers["off-one"]["transport"], servers["off-one"]["status"]) == ("sse", "disabled")
    assert {k: servers["plugin-tools:search"][k] for k in ("target", "source", "status")} == \
        {"target": "https://s.example", "source": "plugin tools", "status": "configured"}
    assert servers["plugin-tools:quiet"]["status"] == "disabled"
    plugins = _by_name(body["plugins"]["items"])
    assert plugins["tools"] == {"name": "tools", "version": "0.2.0", "enabled": True, "source": "github", "mcp": ["quiet", "search"]}
    assert plugins["off-plug"] == {"name": "off-plug", "version": "1.0.0", "enabled": False, "source": "local-path", "mcp": ["x"]}
    assert plugins["broken"] == {"name": "broken", "version": None, "enabled": True, "source": None, "mcp": []}
    assert body["mcp"]["method"]["label"] == ("Read ~/.kimi-code/mcp.json (user scope) and plugin servers from "
                                              "~/.kimi-code/plugins/installed.json")
    assert (body["live"], body["isolated"], world["calls"]) == (None, False, [])
    with pytest.raises(harness_inventory.NoLiveCheck):
        harness_inventory.check("kimi")


def test_kimi_home_follows_kimi_code_home(world, tmp_path, monkeypatch):
    other = tmp_path / "kimi-account"
    _write(other / "mcp.json", {"mcpServers": {"only-here": {"command": "x"}}})
    monkeypatch.setenv("KIMI_CODE_HOME", str(other))
    assert set(_by_name(harness_inventory.inventory("kimi")["mcp"]["items"])) == {"only-here"}


def test_kimi_without_files_is_empty_and_a_broken_file_is_one_line(world):
    body = harness_inventory.inventory("kimi")
    assert (body["mcp"]["items"], body["mcp"]["error"], body["plugins"]["items"], body["plugins"]["error"]) == ([], None, [], None)
    harness_inventory._reset_for_tests()
    kimi_home = world["home"] / ".kimi-code"
    _write(kimi_home / "mcp.json", f'{{"mcpServers": {{"x": "{SECRET}"')
    _write(kimi_home / "plugins" / "installed.json", {"version": 1, "plugins": "nope"})
    body = _clean(harness_inventory.inventory("kimi"))
    assert body["mcp"]["error"] == "~/.kimi-code/mcp.json is not valid JSON"
    assert body["plugins"]["error"] == "~/.kimi-code/plugins/installed.json has no `plugins` list"
    harness_inventory._reset_for_tests()
    _write(kimi_home / "mcp.json", {"mcpServers": {"x": SECRET}})
    assert _clean(harness_inventory.inventory("kimi"))["mcp"]["error"] == "~/.kimi-code/mcp.json has no valid `mcpServers` object"


# ── Hermes ────────────────────────────────────────────────────────────────────────────────────────────

def test_hermes_reads_the_profile_config_and_the_plugin_cache(world):
    body = _clean(harness_inventory.inventory("hermes"))
    servers = _by_name(body["mcp"]["items"])
    assert set(servers) == {"aside", "gcal", "remote", "retired", "stringy-on", "oauth-srv", "bad name", "-flag", "epsilon__quotes"}
    assert servers["aside"] == {"name": "aside", "transport": "stdio", "target": "aside", "source": "user",
                                "status": "configured", "detail": None, "tools": None}
    assert servers["gcal"]["target"] == "npx @cocal/google-calendar-mcp@2.6.2"
    assert (servers["remote"]["transport"], servers["remote"]["target"]) == ("sse", "https://r.example")
    assert (servers["retired"]["status"], servers["stringy-on"]["status"]) == ("disabled", "configured")
    assert servers["epsilon__quotes"] == {"name": "epsilon__quotes", "transport": "unknown", "target": None, "source": "plugin",
                                          "status": "configured", "detail": "From Hermes plugin cache", "tools": None}
    label = body["mcp"]["method"]["label"]
    assert "(profile personal)" in label and label.startswith("Read ") and "config.yaml" in label
    assert body["plugins"]["method"]["label"] == "`hermes plugins list --json` (profile personal)"
    assert body["isolated"] is False


def test_hermes_plugins_run_against_the_resolved_home_without_hook_switches(world, monkeypatch):
    monkeypatch.setenv("HERMES_YOLO_MODE", "1")
    monkeypatch.setenv("HERMES_ACCEPT_HOOKS", "1")
    plugins = _by_name(_clean(harness_inventory.inventory("hermes"))["plugins"]["items"])
    assert plugins["buzz-platform"] == {"name": "buzz-platform", "version": "1.0.0", "enabled": True, "source": "bundled", "mcp": []}
    assert (plugins["browser-use"]["enabled"], plugins["old"]["enabled"], plugins["old"]["source"]) == (False, False, None)
    (call,) = world["calls"]
    assert call[1] == ("plugins", "list", "--json")
    assert call[2]["HERMES_HOME"] == str(world["personal"])
    assert "HERMES_YOLO_MODE" not in call[2] and "HERMES_ACCEPT_HOOKS" not in call[2]


def test_hermes_home_comes_from_profile_flag_env_home_or_active_profile(world):
    worker = harness_inventory.inventory("hermes-worker")
    assert (worker["mcp"]["items"], worker["mcp"]["error"]) == ([], None)        # config.yaml 이 없는 프로필
    assert worker["plugins"]["method"]["label"] == "`hermes plugins list --json` (profile nabla-worker)"
    active = harness_inventory.inventory("hermes-active")
    assert "(profile personal)" in active["mcp"]["method"]["label"] and len(active["mcp"]["items"]) == 9
    homes = [c[2]["HERMES_HOME"] for c in world["calls"]]
    assert homes == [str(world["hermes_root"] / "profiles" / "nabla-worker"), str(world["personal"])]


def test_hermes_home_from_the_users_own_environment_beats_the_active_profile(world, tmp_path, monkeypatch):
    worker = world["hermes_root"] / "profiles" / "nabla-worker"
    _write(worker / "config.yaml", "mcp_servers:\n  only-worker:\n    command: w\n")
    monkeypatch.setenv("HERMES_HOME", str(worker))
    assert set(_by_name(harness_inventory.inventory("hermes-active")["mcp"]["items"])) == {"only-worker"}
    harness_inventory._reset_for_tests()
    custom = tmp_path / "srv-data"                  # 기본 루트 밖의 홈은 그 자체가 루트다 — active_profile 이 없으면 그대로
    _write(custom / "config.yaml", "mcp_servers:\n  only-custom:\n    url: http://localhost:1/mcp\n")
    monkeypatch.setenv("HERMES_HOME", str(custom))
    body = harness_inventory.inventory("hermes-active")
    assert set(_by_name(body["mcp"]["items"])) == {"only-custom"} and "(profile default)" in body["mcp"]["method"]["label"]


def test_hermes_never_runs_against_a_profile_folder_that_does_not_exist(world):
    body = harness_inventory.inventory("hermes-ghost")
    ghost = world["hermes_root"] / "profiles" / "ghost"
    assert body["mcp"]["error"].startswith("Hermes profile ghost has no folder at")
    assert body["plugins"]["error"] == body["mcp"]["error"]
    assert world["calls"] == [] and not ghost.exists()


def test_hermes_safe_mode_switches_every_server_off(world, monkeypatch):
    monkeypatch.setenv("HERMES_SAFE_MODE", "true")
    servers = harness_inventory.inventory("hermes")["mcp"]["items"]
    assert {s["status"] for s in servers} == {"disabled"}
    assert {s["detail"] for s in servers} == {"Safe mode is on (HERMES_SAFE_MODE), so Hermes loads no MCP servers"}
    live = harness_inventory.check("hermes")["live"]["items"]
    assert {s["status"] for s in live} == {"disabled"}
    assert not [c for c in world["calls"] if c[1][:2] == ("mcp", "test")]


def test_hermes_broken_yaml_is_one_line_and_plugins_still_show(world):
    _write(world["personal"] / "config.yaml", f"mcp_servers: [unclosed {SECRET}\n  - :")
    body = _clean(harness_inventory.inventory("hermes"))
    assert body["mcp"]["error"].endswith("config.yaml is not valid YAML")
    assert len(body["plugins"]["items"]) == 4


def test_hermes_failing_plugin_command_is_masked_and_servers_still_show(world, caplog):
    world["answers"][("hermes", "plugins", "list", "--json")] = (1, "", f"Error: key={SECRET} https://x.example/{SECRET}")
    with caplog.at_level("WARNING", logger="nabla.harness_inventory"):
        body = _clean(harness_inventory.inventory("hermes"))
    assert body["plugins"]["error"] == "Could not check tools. Try again."
    assert SECRET not in caplog.text and "`hermes plugins list` exited with code 1: Error: key=***" in caplog.text
    assert len(body["mcp"]["items"]) == 9


def test_hermes_check_tests_each_safe_server_once_and_keeps_only_the_result_lines(world):
    body = _clean(harness_inventory.check("hermes"))
    live = _by_name(body["live"]["items"])
    assert {n: (s["status"], s["tools"]) for n, s in live.items()} == {
        "aside": ("connected", 2), "gcal": ("failed", None), "remote": ("connected", 5), "retired": ("disabled", None),
        "stringy-on": ("unknown", None), "oauth-srv": ("unknown", None), "bad name": ("unknown", None),
        "-flag": ("unknown", None), "epsilon__quotes": ("unknown", None)}
    assert live["gcal"]["detail"] == "ConnectError: refused by https://g.example"
    assert live["oauth-srv"]["detail"] == "Skipped: OAuth sign-in would open a browser"
    assert live["bad name"]["detail"] == live["-flag"]["detail"] == "Skipped: Nabla won't put this server name on a command line"
    assert live["stringy-on"]["detail"] == "Hermes did not find this server in config.yaml"
    assert live["epsilon__quotes"]["detail"] == "Skipped: `hermes mcp test` only checks servers in config.yaml"
    tested = [c for c in world["calls"] if c[1][:2] == ("mcp", "test")]
    assert sorted(c[1][2] for c in tested) == ["aside", "gcal", "remote", "stringy-on"]
    assert all(c[2]["HERMES_HOME"] == str(world["personal"]) and "HERMES_YOLO_MODE" not in c[2] for c in tested)
    assert body["live"]["method"]["live"] is True


def test_hermes_check_turns_a_hung_test_into_an_unknown_line(world):
    world["answers"][("hermes", "mcp", "test", "aside")] = subprocess.TimeoutExpired(["hermes"], 75)
    world["answers"][("hermes", "mcp", "test", "stringy-on")] = (0, "", "")
    live = _by_name(harness_inventory.check("hermes")["live"]["items"])
    assert (live["aside"]["status"], live["aside"]["detail"]) == ("unknown", "Tool check timed out. Try again.")
    assert (live["stringy-on"]["status"], live["stringy-on"]["detail"]) == ("unknown", "Hermes printed no result")
    assert live["remote"]["status"] == "connected"


def test_hermes_isolated_runs_strip_the_personal_servers(world):
    # D721 - 격리 Hermes 홈은 config.yaml 의 모델 · 제공자 키만 옮기고 HERMES_SAFE_MODE 를 건다
    assert harness_inventory.inventory("hermes-iso")["isolated"] is True

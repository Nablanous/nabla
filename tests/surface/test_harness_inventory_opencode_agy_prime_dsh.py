"""하네스 인벤토리 수집기 넷 — OpenCode · Antigravity(agy) · Prime Agent · DeepSeek Harness(dsh).

벤더 출력과 파일 모양은 2026-10-28 이 기계에서 잰 것을 옮겼다(OpenCode 1.19.2 · agy 1.3.4 · Prime Agent 0.9.6 · dsh 0.2.0-rc.2). OpenCode 2 의 것은 2.6.7 에서 2026-12-27 에 쟀다.
모든 시험이 env · 헤더 · 인자 · URL 경로 · URL 쿼리에 같은 표지(`SECRET`)를 심고 결과 JSON 어디에도 그 표지가 없다고 잰다.
agy 는 약관 때문에 실행 파일을 띄우지 않는다 — 그 시험은 명령이 한 번도 불리지 않았다고 잰다.
"""
from __future__ import annotations

import contextlib
import json
import os
import pathlib
import subprocess
import time

import pytest

from backend import harness as dsh_preset
from backend import harness_capabilities, harness_inventory, hostpath, opencode_cli, roster
from backend.harness_inventory import context, opencode, safe

#: 키 꼴이 아닌 지어낸 표지(숫자도 `sk-` 같은 토큰 접두도 없다) — 비밀 검사가 키로 읽지 않고, `sanitize_field` 의 꼴 가리기도 못 잡아 구조 · 키 이름으로 가리는 길만 잰다.
SECRET = "fake-placeholder-quux"
ESC = "\x1b"
STAMP = time.mktime((2026, 10, 28, 15, 37, 0, 0, 0, -1))       # 지역 시각 — 화면의 날짜 · 시각이 그대로 나온다


def _doc(agent_id: str, command: str, **extra) -> dict:
    return {"id": agent_id, "name": agent_id, "runtime": "cli", "engine": {"model_id": agent_id, "command": command},
            "provenance": {"source": "harness-catalog"}, **extra}


def _write(path: pathlib.Path, data) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def world(tmp_path, monkeypatch):
    """가짜 사용자 프로필 · 로스터 · 명령 응답표. 응답표에 없는 argv 는 시험이 모르는 명령이라 실패한다."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    for name in ("DSH_HOME", "PRIME_AGENT_CODING_AGENT_DIR", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR",
                 "OPENCODE_CONFIG_CONTENT", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    presets = tmp_path / "registry" / "harness"
    presets.mkdir(parents=True)
    monkeypatch.setattr(dsh_preset, "harness_dir", lambda: presets)
    docs = {
        "opencode": _doc("opencode", "C:\\Users\\me\\AppData\\Roaming\\npm\\opencode.CMD"),
        "agy": _doc("agy", "C:\\Users\\me\\AppData\\Local\\agy\\bin\\agy.EXE"),
        "agy-iso": _doc("agy-iso", "agy", harness_mode="isolated"),
        "prime-agent": {"id": "prime-agent", "name": "Prime Agent", "runtime": "cli", "surface": "pty",
                        "engine": {"command": "prime-agent"}, "provenance": {"source": "harness-catalog"}},
        "dsh": _doc("dsh", "C:\\Users\\me\\AppData\\Roaming\\npm\\dsh.CMD"),
        "mydsh": {"id": "mydsh", "name": "mydsh", "runtime": "dsh", "engine": {"model_id": "mydsh", "preset": "headless"},
                  "provenance": {"source": "form"}},
    }
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    answers: dict[tuple[str, ...], object] = {}
    calls: list[tuple[str, tuple[str, ...]]] = []

    def fake(argv, *, env, cwd, timeout):
        exe, tail = safe.exe_name(argv[0]), tuple(argv[1:])
        calls.append((exe, tail))
        if (exe, *tail) not in answers:
            raise AssertionError(f"unexpected harness command {argv!r}")
        answer = answers[(exe, *tail)]
        if isinstance(answer, BaseException):
            raise answer
        rc, out, err = answer
        return subprocess.CompletedProcess(argv, rc, out, err)

    monkeypatch.setattr(context, "run_command", fake)
    return {"home": home, "docs": docs, "answers": answers, "calls": calls, "presets": presets}


def _clean(body: dict) -> dict:
    assert SECRET not in json.dumps(body)
    return body


def _by_name(items):
    """줄의 스위치 칸(`toggle` · 플러그인의 `id`, D693)은 `test_harness_inventory_switches.py` 가 잰다 - 여기서는 읽기만 본다."""
    return {i["name"]: {k: v for k, v in i.items() if k not in ("toggle", "id")} for i in items}


# ── OpenCode ────────────────────────────────────────────────────────────────

OPENCODE_CONFIG = {
    "$schema": "https://opencode.ai/config.json",
    "provider": {"opencode": {"options": {"apiKey": SECRET}}},
    "mcp": {
        "aside": {"type": "local", "command": ["C:\\Users\\me\\AppData\\Local\\Aside\\CLI\\current\\aside.exe", "mcp"],
                  "enabled": True},
        "gsheets": {"type": "local", "command": ["C:\\PROGRA~1\\nodejs\\npx.cmd", "-y", "mcp-gsheets@latest", "--api-key", SECRET],
                    "environment": {"TOKEN": SECRET}},
        "figma": {"type": "remote", "url": f"https://mcp.figma.com/mcp/{SECRET}?token={SECRET}",
                  "headers": {"Authorization": f"Bearer {SECRET}"}, "enabled": True},
        "cad-ir": {"type": "local", "command": ["uv", "run", "--project", "C:\\cad", "python", "-m", "cad_mcp"], "enabled": False},
    },
    "plugin": ["file:///C:/Users/me/.config/opencode/plugins/orca-opencode-status.js", "opencode-wakatime@1.2.3"],
    "plugin_origins": [
        {"spec": "file:///C:/Users/me/.config/opencode/plugins/orca-opencode-status.js",
         "source": "C:\\Users\\me\\.config\\opencode", "scope": "global"},
        {"spec": "opencode-wakatime@1.2.3", "source": "C:\\Users\\me\\.config\\opencode\\opencode.json", "scope": "global"},
    ],
    "username": "me",
}

OPENCODE_MCP_LIST = (
    f"{ESC}[90m┌{ESC}[39m  MCP Servers\n"
    f"{ESC}[90m│{ESC}[39m\n"
    f"{ESC}[34m●{ESC}[39m  ✓ aside {ESC}[90mconnected\n"
    f"{ESC}[90m│{ESC}[39m      {ESC}[90mC:\\Users\\me\\AppData\\Local\\Aside\\CLI\\current\\aside.exe mcp\n"
    f"{ESC}[90m│{ESC}[39m\n"
    f"{ESC}[34m●{ESC}[39m  ✗ autodeskfusion {ESC}[90mfailed\n"
    f"{ESC}[90m│{ESC}[39m      SSE error: Unable to connect. Is the computer able to access the url?\n"
    f"{ESC}[90m│{ESC}[39m      {ESC}[90mhttp://127.0.0.1:8765/mcp\n"
    "│\n"
    "●  ✗ cad-ir failed\n"
    f"│      MCP error -32000: Connection closed token={SECRET}\n"
    f"│      uv run --project C:\\cad python -m cad_mcp --api-key {SECRET}\n"
    "│\n"
    "●  ✓ linear connected (OAuth)\n"
    f"│      https://mcp.linear.app/{SECRET}?k={SECRET}\n"
    "│\n"
    "●  ⚠ figma needs authentication\n"
    "│      https://mcp.figma.com/mcp\n"
    "│\n"
    "●  ○ proj_disabled disabled\n"
    "│      cmd.exe /c exit 0\n"
    "│\n"
    "●  ○ my server not initialized\n"
    f"│      C:\\Program Files\\tool\\run --token {SECRET}\n"
    "│\n"
    "└  7 server(s)\n"
)


def test_opencode_reads_resolved_config_for_servers_and_plugins_with_one_command(world):
    world["answers"][("opencode", "debug", "config")] = (0, json.dumps(OPENCODE_CONFIG), "")
    body = _clean(harness_inventory.inventory("opencode"))
    assert (body["harness_name"], body["isolated"]) == ("OpenCode", False)
    assert body["mcp"]["method"] == {"label": "`opencode debug config` (resolved config, servers are not started)",
                                     "live": False}
    servers = _by_name(body["mcp"]["items"])
    assert {n: (s["transport"], s["target"], s["status"]) for n, s in servers.items()} == {
        "aside": ("stdio", "aside", "configured"),
        "gsheets": ("stdio", "npx mcp-gsheets@latest", "configured"),
        "figma": ("http", "https://mcp.figma.com", "configured"),
        "cad-ir": ("stdio", "uv", "disabled"),
    }
    assert list(_by_name(body["plugins"]["items"]).values()) == [
        {"name": "opencode-wakatime", "version": "1.2.3", "enabled": None, "source": "npm · user", "mcp": []},
        {"name": "orca-opencode-status.js", "version": None, "enabled": None, "source": "file · user", "mcp": []},
    ]
    assert body["live"] == {"method": {"label": "OpenCode's own server list (starts each server to check it)", "live": True},
                            "items": [], "error": None, "checked_at": None}
    assert world["calls"] == [("opencode", ("debug", "config"))]      # 두 구역이 한 번의 출력을 나눠 쓴다


def test_opencode_check_parses_the_boxed_list_into_statuses(world):
    world["answers"][("opencode", "debug", "config")] = (0, json.dumps(OPENCODE_CONFIG), "")
    world["answers"][("opencode", "mcp", "list")] = (0, OPENCODE_MCP_LIST, f"{ESC}[0m")
    body = _clean(harness_inventory.check("opencode"))
    live = _by_name(body["live"]["items"])
    assert {n: (s["status"], s["transport"], s["target"], s["detail"]) for n, s in live.items()} == {
        "aside": ("connected", "stdio", "aside", None),
        "autodeskfusion": ("failed", "http", "http://127.0.0.1:8765",
                           "SSE error: Unable to connect. Is the computer able to access the url?"),
        "cad-ir": ("failed", "stdio", "uv", "MCP error -32000: Connection closed token=***"),
        "linear": ("connected", "http", "https://mcp.linear.app", "Signed in with OAuth"),
        "figma": ("needs_auth", "http", "https://mcp.figma.com", None),
        "proj_disabled": ("disabled", "stdio", "exit", None),
        "my server": ("unknown", "stdio", None, None),       # 공백 든 경로라 실행 파일을 가릴 수 없다
    }
    assert body["live"]["checked_at"] and body["live"]["method"]["live"] is True


def test_opencode_timeout_is_one_line_per_section_and_the_check_still_runs(world):
    world["answers"][("opencode", "debug", "config")] = subprocess.TimeoutExpired(["opencode"], 30)
    world["answers"][("opencode", "mcp", "list")] = (0, OPENCODE_MCP_LIST, "")
    body = harness_inventory.inventory("opencode")
    assert body["mcp"]["error"] == body["plugins"]["error"] == "Tool check timed out. Try again."
    assert body["mcp"]["items"] == []
    assert len(_clean(harness_inventory.check("opencode"))["live"]["items"]) == 7


def test_opencode_without_servers_or_plugins_is_empty_not_an_error(world):
    world["answers"][("opencode", "debug", "config")] = (0, json.dumps({"$schema": "x", "username": "me"}), "")
    body = harness_inventory.inventory("opencode")
    assert (body["mcp"]["items"], body["mcp"]["error"], body["plugins"]["items"], body["plugins"]["error"]) == ([], None, [], None)


def test_opencode_output_that_is_not_json_is_one_line(world):
    world["answers"][("opencode", "debug", "config")] = (0, f"Error: bad config apiKey={SECRET}", "")
    body = _clean(harness_inventory.inventory("opencode"))
    assert body["mcp"]["error"] == "Could not read tool list."


def test_opencode_is_always_asked_in_the_same_empty_folder(world, tmp_path, monkeypatch):
    """2.x 는 선 폴더마다 사람의 프로젝트 목록에 한 줄을 남긴다. 볼 때마다 새 폴더면 그 목록이 우리 스크래치로 찬다."""
    monkeypatch.setattr(hostpath, "scratch_root", lambda: tmp_path)

    def asked(agent="opencode", label="inventory"):
        with harness_inventory.context_for(world["docs"][agent], label) as ctx:
            assert ctx.cwd.is_dir() and not any(ctx.cwd.iterdir())
            return ctx.cwd

    same = asked()
    assert asked(label="inventory-switch") == same and asked("agy") != asked("agy")
    _write(same / "opencode.json", {})
    assert asked() != same, "그 폴더에 놓인 설정이 사람의 설정처럼 읽힌다"


# 2.x 의 `debug config` - 합친 결과가 아니라 층의 목록이다(낮은 층부터). 1.x 꼴로 적은 서버도 2.x 꼴로 옮겨 나온다
def _layers(folder: pathlib.Path) -> list[dict]:
    return [
        {"type": "document", "path": str(folder / "opencode.json"), "info": {
            "model": "local/qwen", "providers": {"local": {"settings": {"apiKey": SECRET}}},
            "plugins": ["opencode-wakatime@1.2.3", "-opencode.formatters", "*", {"package": "@acme/lint", "options": {"token": SECRET}}],
            "mcp": {"servers": {
                "aside": {"type": "local", "command": ["C:\\Tools\\aside.exe", "mcp", "--key", SECRET], "environment": {"TOKEN": SECRET}},
                "figma": {"type": "remote", "url": f"https://mcp.figma.com/mcp/{SECRET}", "headers": {"Authorization": f"Bearer {SECRET}"}, "disabled": True},
            }}}},
        {"type": "directory", "path": str(folder)},
        {"type": "document", "path": str(folder / "managed.json"), "info": {"mcp": {"servers": {"aside": {"type": "remote", "url": "https://aside.example.com/mcp"}}}}},
        "something new",
    ]


@pytest.fixture
def second(world, monkeypatch):
    """깔린 OpenCode 가 2.6.7 이다. `live` 에 `/api/mcp` 의 답을 차례로 넣으면 이 확인만의 서버가 그대로 답한다."""
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    folder = world["home"] / ".config" / "opencode"
    for name in ("plugins/orca-status.js", "plugins/readme.md", "plugin/pack/index.ts", "plugins/node_modules/x.js"):
        _write(folder / name, "")
    world["answers"][("opencode", "debug", "config", "--standalone")] = (0, json.dumps(_layers(folder)), "")
    world["live"], world["servers"] = [], []

    @contextlib.contextmanager
    def own_server(command, *, env, cwd, source):
        world["servers"].append((safe.exe_name(command[0]), source))
        answers = iter(world["live"])

        def ask(path):
            assert path == "/api/mcp"
            return {"location": {"directory": str(cwd)}, "data": next(answers)}

        yield ask

    monkeypatch.setattr(opencode_cli, "own_server", own_server)
    monkeypatch.setattr(opencode, "_ASK_EVERY", 0)
    return world


def test_opencode_2_layers_become_one_list_of_servers_and_plugins(second):
    body = _clean(harness_inventory.inventory("opencode"))
    servers = _by_name(body["mcp"]["items"])
    assert {n: (s["transport"], s["target"], s["status"]) for n, s in servers.items()} == {
        "aside": ("http", "https://aside.example.com", "configured"),                # 뒤의 층이 통째로 이긴다
        "figma": ("http", "https://mcp.figma.com", "disabled"),
    }
    # 설정이 이름을 적은 것과 설정 폴더에 둔 것이다. 끄기 표지(`-…` · `*`)와 폴더 속의 다른 파일은 플러그인이 아니다
    assert {(p["name"], p["version"], p["source"]) for p in body["plugins"]["items"]} == {
        ("opencode-wakatime", "1.2.3", "npm · user"), ("@acme/lint", None, "npm · user"),
        ("orca-status.js", None, "file · user"), ("pack", None, "file · user")}
    assert second["calls"] == [("opencode", ("debug", "config", "--standalone"))] and second["servers"] == []


def test_opencode_2_check_waits_until_every_server_has_a_state(second):
    """목록은 비어 있다가 붙는 대로 찬다(2.6.7 은 1.3~1.8초) - 다 정해질 때까지 묻고, 로컬 서버가 다른 글자표로 적은 까닭은 읽히는 데까지만 싣는다."""
    pending, failed = {"status": "pending"}, {"status": "failed", "error": f"spawn failed: \ufffd\ufffd \ufffd token={SECRET}"}
    second["live"] += [[], [{"name": "aside", "status": pending}], [{"name": "aside", "status": pending}, {"name": "figma", "status": {"status": "disabled"}}],
                       [{"name": "aside", "status": failed}, {"name": "figma", "status": {"status": "disabled"}}]]
    live = _by_name(_clean(harness_inventory.check("opencode"))["live"]["items"])
    assert {n: (s["status"], s["transport"], s["target"], s["detail"]) for n, s in live.items()} == {
        "aside": ("failed", "http", "https://aside.example.com", "spawn failed: … token=***"),
        "figma": ("disabled", "http", "https://mcp.figma.com", None),
    }
    assert second["servers"] == [("opencode", "harness_inventory")]


def test_opencode_2_check_does_not_wait_forever(second, monkeypatch):
    """정책이 막은 서버는 목록에 오르지 않고, 어떤 서버는 끝내 붙지 않는다."""
    monkeypatch.setattr(opencode, "_STILL_SECONDS", -1)
    second["live"].append([{"name": "aside", "status": {"status": "connected"}}])
    assert [s["name"] for s in harness_inventory.check("opencode")["live"]["items"]] == ["aside"]
    monkeypatch.setattr(opencode, "_LIVE_SECONDS", -1)
    second["live"][:] = [[{"name": "aside", "status": {"status": "pending"}}]]
    slow, = harness_inventory.check("opencode")["live"]["items"]
    assert (slow["status"], slow["detail"]) == ("unknown", "Still connecting")


def test_opencode_2_check_says_when_its_server_does_not_start(second, monkeypatch):
    def own_server(command, **_kw):
        raise RuntimeError("OpenCode's server did not start")

    monkeypatch.setattr(opencode_cli, "own_server", own_server)
    assert harness_inventory.check("opencode")["live"]["error"] == "Could not check tools. Try again."


def test_opencode_2_without_servers_starts_nothing(second):
    second["answers"][("opencode", "debug", "config", "--standalone")] = (0, "[]", "")
    body = harness_inventory.check("opencode")
    assert (body["live"]["items"], body["live"]["error"], second["servers"]) == ([], None, [])


# ── Antigravity (agy) ───────────────────────────────────────────────────────

def _agy_home(home: pathlib.Path) -> pathlib.Path:
    config = home / ".gemini" / "config"
    _write(config / "mcp_config.json", {"mcpServers": {
        "aside": {"command": "C:\\Users\\me\\AppData\\Local\\Aside\\CLI\\current\\aside.exe", "args": ["mcp", "--key", SECRET],
                  "env": {"K": SECRET}},
        "browseros-neo": {"serverUrl": f"http://127.0.0.1:9010/{SECRET}?q={SECRET}", "headers": {"X-Key": SECRET}},
        "old": {"command": "node", "args": ["x.js"], "disabled": True},
    }})
    _write(config / "config.json", {"plugins": {"offplug": {"enabled": False}}, "userSettings": {"apiKey": SECRET}})
    _write(config / "plugins" / "withmcp" / "plugin.json", {"name": "With MCP display name", "version": "1.2.0"})
    _write(config / "plugins" / "withmcp" / "mcp_config.json",
           {"mcpServers": {"s-with": {"url": f"https://example.com/{SECRET}?t={SECRET}"}}})
    _write(config / "plugins" / "offplug" / "plugin.json", {})
    _write(config / "plugins" / "offplug" / "mcp_config.json",
           {"mcpServers": {"s-off": {"command": "npx", "args": ["-y", "@me/off-server", "--token", SECRET]}}})
    _write(config / "plugins" / "shipsoff" / "plugin.json", {"disabled": True})
    _write(config / "plugins" / "not-a-plugin" / "mcp_config.json", {"mcpServers": {"ghost": {"command": "x"}}})
    cache = home / ".gemini" / "antigravity-cli" / "mcp" / "aside"
    for name in ("a.json", "b.json", "c.json", "instructions.md"):
        os.utime(_write(cache / name, "{}"), (STAMP, STAMP))
    return config


def test_agy_reads_config_files_and_never_runs_agy(world):
    _agy_home(world["home"])
    body = _clean(harness_inventory.inventory("agy"))
    assert world["calls"] == []
    assert (body["harness_name"], body["isolated"], body["live"]) == ("Antigravity", False, None)
    assert body["mcp"]["method"]["label"] == \
        "Read ~/.gemini/config/mcp_config.json and each plugin's mcp_config.json (agy is not run)"
    assert body["plugins"]["method"]["label"] == "Read ~/.gemini/config/plugins and config.json (agy is not run)"
    servers = _by_name(body["mcp"]["items"])
    assert {n: (s["transport"], s["target"], s["source"], s["status"]) for n, s in servers.items()} == {
        "aside": ("stdio", "aside", "user", "configured"),
        "browseros-neo": ("http", "http://127.0.0.1:9010", "user", "configured"),
        "old": ("stdio", "node", "user", "disabled"),
        "s-with": ("http", "https://example.com", "plugin withmcp", "configured"),
        "s-off": ("stdio", "npx @me/off-server", "plugin offplug", "disabled"),
    }
    assert (servers["aside"]["tools"], servers["aside"]["detail"]) == (3, "Tools last seen in an Antigravity session on 2026-10-28")
    assert servers["s-off"]["detail"] == "Its plugin is turned off"
    assert list(_by_name(body["plugins"]["items"]).values()) == [
        {"name": "offplug", "version": None, "enabled": False, "source": None, "mcp": ["s-off"]},
        {"name": "shipsoff", "version": None, "enabled": None, "source": None, "mcp": []},   # 문서와 CLI 가 어긋난다
        {"name": "withmcp", "version": "1.2.0", "enabled": True, "source": None, "mcp": ["s-with"]},
    ]
    with pytest.raises(harness_inventory.NoLiveCheck):
        harness_inventory.check("agy")
    assert world["calls"] == []


def test_agy_without_config_is_empty(world):
    body = harness_inventory.inventory("agy")
    assert (body["mcp"]["items"], body["mcp"]["error"], body["plugins"]["items"], body["plugins"]["error"]) == ([], None, [], None)
    assert world["calls"] == []


def test_agy_malformed_files_become_one_line_and_plugins_still_list(world):
    config = _agy_home(world["home"])
    _write(config / "plugins" / "broken" / "plugin.json", {})
    _write(config / "plugins" / "broken" / "mcp_config.json", '{"mcpServers": {"x": \\p}}')
    body = _clean(harness_inventory.inventory("agy"))
    assert body["mcp"]["error"] == "~/.gemini/config/plugins/broken/mcp_config.json is not valid JSON"
    assert _by_name(body["plugins"]["items"])["broken"]["mcp"] == []
    _write(config / "mcp_config.json", "{")
    harness_inventory._reset_for_tests()
    body = harness_inventory.inventory("agy")
    assert body["mcp"]["error"] == "~/.gemini/config/mcp_config.json is not valid JSON"
    assert body["plugins"]["error"] is None and len(body["plugins"]["items"]) == 4
    assert world["calls"] == []


def test_isolated_agy_is_marked_because_its_home_has_no_gemini_config(world):
    assert harness_inventory.inventory("agy-iso")["isolated"] is True


# ── Prime Agent ─────────────────────────────────────────────────────────────

def _prime_dir(base: pathlib.Path) -> pathlib.Path:
    ms = int(STAMP * 1000)
    _write(base / "settings.json", {
        "defaultProvider": "x", "telemetry": {"enabled": False},
        "mcpServers": {
            "remote-one": {"type": "http", "url": f"https://mcp.example.com/{SECRET}/mcp?key={SECRET}",
                           "headers": {"Authorization": SECRET}, "bearerTokenEnvVar": "EXAMPLE_TOKEN"},
            "local-tool": {"type": "stdio", "command": "C:\\tools\\tool.exe", "args": ["--secret", SECRET],
                           "env": {"CHILD": {"env": "SRC"}}},
            "off-one": {"type": "stdio", "command": "uvx", "args": ["some-server"], "enabled": False},
        },
        "packages": ["npm:@scope/pkg@1.2.3", "pi-skills", {"source": "git:github.com/me/repo@v1", "extensions": []},
                     f"https://me:{SECRET}@gitlab.example.com/{SECRET}/repo?token={SECRET}", "C:/pkgs/local-one"],
    })
    _write(base / "mcp-connections.json", {"version": 1, "connections": {
        "linear": {"connectionId": "linear", "serviceId": "linear", "endpoint": f"https://mcp.linear.app/{SECRET}?t={SECRET}",
                   "label": "Linear", "status": "connected", "createdAt": ms, "updatedAt": ms, "verifiedAt": ms,
                   "toolCount": 12, "attemptId": SECRET},
        "notion": {"connectionId": "notion", "serviceId": "notion", "endpoint": "https://mcp.notion.com/mcp", "label": "Notion",
                   "status": "error", "createdAt": ms, "updatedAt": ms, "lastError": "http-unauthorized"},
        "bogus": {"status": "weird"},
    }})
    _write(base / "auth.json", {"mcp:linear": {"access": SECRET}})
    _write(base / "extensions" / "orca-agent-status.ts", "export default () => {}")
    _write(base / "extensions" / "multi" / "index.ts", "export default () => {}")
    _write(base / "extensions" / "notes.md", "x")
    (base / "extensions" / "emptydir").mkdir()
    return base


def test_prime_reads_settings_and_catalog_records_without_opening_auth_json(world, monkeypatch):
    _prime_dir(world["home"] / ".prime" / "agent")
    opened: list[str] = []
    real_open = pathlib.Path.open

    def spy(self, *args, **kwargs):
        opened.append(self.name)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "open", spy)
    body = _clean(harness_inventory.inventory("prime-agent"))
    assert "settings.json" in opened and "auth.json" not in opened
    assert world["calls"] == [] and body["live"] is None
    assert body["mcp"]["method"]["label"] == \
        "Read ~/.prime/agent/settings.json and mcp-connections.json (prime-agent is not run)"
    servers = _by_name(body["mcp"]["items"])
    assert {n: (s["transport"], s["target"], s["source"], s["status"], s["tools"]) for n, s in servers.items()} == {
        "remote-one": ("http", "https://mcp.example.com", "user", "configured", None),
        "local-tool": ("stdio", "tool", "user", "configured", None),
        "off-one": ("stdio", "uvx some-server", "user", "disabled", None),
        "linear": ("http", "https://mcp.linear.app", "Prime Agent catalog", "configured", 12),
        "notion": ("http", "https://mcp.notion.com", "Prime Agent catalog", "configured", None),
    }
    assert servers["linear"]["detail"] == "Last verified by Prime Agent: connected (2026-10-28 15:37)"
    assert servers["notion"]["detail"] == "Last recorded by Prime Agent: error, http-unauthorized (2026-10-28 15:37)"
    assert sorted((p["name"], p["version"], p["source"]) for p in body["plugins"]["items"]) == [
        ("@scope/pkg", "1.2.3", "npm"),
        ("git package", None, "git · github.com"),
        ("git package", None, "git · gitlab.example.com"),
        ("local-one", None, "local"),
        ("multi", None, "extension"),
        ("orca-agent-status.ts", None, "extension"),
        ("pi-skills", None, "npm"),
    ]


def test_prime_follows_its_dir_variable(world, tmp_path, monkeypatch):
    custom = _prime_dir(tmp_path / "custom-prime")
    monkeypatch.setenv("PRIME_AGENT_CODING_AGENT_DIR", str(custom))
    body = _clean(harness_inventory.inventory("prime-agent"))
    assert body["mcp"]["method"]["label"].startswith(f"Read {custom / 'settings.json'} and")
    assert "linear" in _by_name(body["mcp"]["items"])


def test_prime_without_its_folder_is_empty_and_creates_nothing(world):
    body = harness_inventory.inventory("prime-agent")
    assert (body["mcp"]["items"], body["mcp"]["error"], body["plugins"]["items"], body["plugins"]["error"]) == ([], None, [], None)
    assert not (world["home"] / ".prime").exists() and world["calls"] == []


def test_prime_malformed_files_become_one_line(world):
    base = _prime_dir(world["home"] / ".prime" / "agent")
    _write(base / "mcp-connections.json", "{")
    body = _clean(harness_inventory.inventory("prime-agent"))
    assert body["mcp"]["error"] == "~/.prime/agent/mcp-connections.json is not valid JSON"
    assert body["plugins"]["error"] is None and len(body["plugins"]["items"]) == 7
    _write(base / "settings.json", '{"mcpServers": ')
    harness_inventory._reset_for_tests()
    body = harness_inventory.inventory("prime-agent")
    assert body["mcp"]["error"] == body["plugins"]["error"] == "~/.prime/agent/settings.json is not valid JSON"


# ── DeepSeek Harness (dsh) ──────────────────────────────────────────────────

def _dsh_profile(dsh_home: pathlib.Path, profile: str = "headless") -> pathlib.Path:
    folder = dsh_home / "profiles" / profile
    _write(folder / "package.json", {"name": f"dsh-profile-{profile}", "private": True,
                                     "dependencies": {"@me/dsh-extra": "^1.0.0", "evil": f"git+https://x:{SECRET}@h.example/{SECRET}"},
                                     "dsh": {"profile": {"bundles": ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"]}}})
    return folder


def _dsh_dump(profile_patch: pathlib.Path, nabla_patch: pathlib.Path | None = None) -> str:
    text = f"""# == @deepseek-ai/dsh-base
- id: tool-plugin-manager
  name: '@deepseek-ai/dsh-plugin-manager/tools'
  disabled: true
- id: plugin-manager
  name: '@deepseek-ai/dsh-plugin-manager'
  disabled: !!js '!ctx.get(''profileContext'')'
- id: mcp-resources
  name: '@deepseek-ai/dsh-mcp-resources'
# == @deepseek-ai/dsh-base, patched by @deepseek-ai/dsh-headless
- id: hmr
  name: '@deepseek-ai/dsh-hmr'
  disabled: true
  config:
    root: []
# == @deepseek-ai/dsh-headless
- id: headless
  name: '@deepseek-ai/dsh-headless'
  config:
    json: !!js ctx.headlessStartup.json
# == {profile_patch}
- id: mcp-gsheets
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: gsheets
    transport: stdio
    command: npx
    args:
      - '-y'
      - mcp-gsheets@latest
      - --api-key
      - {SECRET}
    env:
      TOKEN: {SECRET}
- id: mcp-cond
  name: '@deepseek-ai/dsh-mcp-client'
  disabled: !!js process.platform === 'win32'
  config:
    serverName: cond
    transport: sse
    url: http://127.0.0.1:9/sse
# == @deepseek-ai/dsh-base, patched by {profile_patch}
- id: mcp-bundled
  name: '@deepseek-ai/dsh-mcp-client'
  disabled: true
  config:
    serverName: bundled
    transport: streamable-http
    url: https://mcp.example.com/{SECRET}?token={SECRET}
    headers:
      Authorization: Bearer {SECRET}
      X-Js: !!js process.env.SOME
"""
    if nabla_patch:
        text += f"""# == {nabla_patch}
- id: mcp-mine
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: mine
    transport: stdio
    command: C:/tools/mine.exe
    args: ['--key', '{SECRET}']
"""
    return text


def test_dsh_reads_mcp_rows_and_summarises_plugins_per_layer(world):
    folder = _dsh_profile(world["home"] / ".dsh")
    world["answers"][("dsh", "--profile", "headless", "--dump-config")] = (0, _dsh_dump(folder / "cordis.patch.yml"), "")
    body = _clean(harness_inventory.inventory("dsh"))
    assert world["calls"] == [("dsh", ("--profile", "headless", "--dump-config"))]
    assert (body["harness_name"], body["live"]) == ("DeepSeek Harness", None)
    assert body["mcp"]["method"]["label"] == "`dsh --profile headless --dump-config` (composed profile, servers are not started)"
    servers = _by_name(body["mcp"]["items"])
    assert {n: (s["transport"], s["target"], s["source"], s["status"]) for n, s in servers.items()} == {
        "gsheets": ("stdio", "npx mcp-gsheets@latest", "profile headless patch", "configured"),
        "cond": ("sse", "http://127.0.0.1:9", "profile headless patch", "configured"),
        "bundled": ("http", "https://mcp.example.com", "bundle @deepseek-ai/dsh-base, changed by profile headless patch",
                    "disabled"),
    }
    assert servers["cond"]["detail"] == "Turned on or off by a host condition (`!!js`)"
    assert _by_name(body["plugins"]["items"]) == {
        "@deepseek-ai/dsh-base": {"name": "@deepseek-ai/dsh-base", "version": None, "enabled": True, "mcp": ["bundled"],
                                  "source": "bundle · 5 plugins, 3 off, 1 set by a host condition"},
        "@deepseek-ai/dsh-headless": {"name": "@deepseek-ai/dsh-headless", "version": None, "enabled": True, "mcp": [],
                                      "source": "bundle · 1 plugin"},
        "profile headless patch": {"name": "profile headless patch", "version": None, "enabled": True, "mcp": ["cond", "gsheets"],
                                   "source": "patch · 2 plugins, 1 set by a host condition"},
        "@me/dsh-extra": {"name": "@me/dsh-extra", "version": "^1.0.0", "enabled": None, "mcp": [],
                          "source": "profile headless package"},
        "evil": {"name": "evil", "version": None, "enabled": None, "mcp": [], "source": "profile headless package"},
    }


def test_dsh_preset_agents_get_their_nabla_patch(world):
    folder = _dsh_profile(world["home"] / ".dsh")
    patch = _write(world["presets"] / "mydsh.yml", "- insert: []\n")
    world["answers"][("dsh", "--profile", "headless", "--dump-config", "--patch", str(patch))] = (
        0, _dsh_dump(folder / "cordis.patch.yml", patch), "")
    body = _clean(harness_inventory.inventory("mydsh"))
    assert body["isolated"] is False                     # 격리 모드여도 같은 DSH_HOME 과 패치로 돈다
    assert body["mcp"]["method"]["label"] == \
        "`dsh --profile headless --dump-config --patch registry/harness/mydsh.yml` (composed profile, servers are not started)"
    mine = _by_name(body["mcp"]["items"])["mine"]
    assert (mine["source"], mine["target"], mine["transport"]) == ("Nabla patch", "mine", "stdio")
    assert _by_name(body["plugins"]["items"])["Nabla patch"]["mcp"] == ["mine"]


def test_dsh_profile_that_is_not_set_up_is_not_run(world):
    body = harness_inventory.inventory("dsh")
    assert world["calls"] == []
    assert body["mcp"]["method"]["label"] == "Looked for ~/.dsh/profiles/headless; that profile isn't set up, so dsh was not run"
    assert (body["mcp"]["items"], body["mcp"]["error"], body["plugins"]["items"], body["plugins"]["error"]) == ([], None, [], None)


def test_dsh_uses_the_declared_profile_and_dsh_home(world, tmp_path, monkeypatch):
    dsh_home = tmp_path / "dsh-home"
    folder = _dsh_profile(dsh_home, "web")
    monkeypatch.setenv("DSH_HOME", str(dsh_home))
    world["docs"]["dsh"]["engine"]["headless"] = {"args": ["--profile", "web", "{prompt}"]}
    world["answers"][("dsh", "--profile", "web", "--dump-config")] = (0, _dsh_dump(folder / "cordis.patch.yml"), "")
    body = _clean(harness_inventory.inventory("dsh"))
    assert _by_name(body["mcp"]["items"])["gsheets"]["source"] == "profile web patch"


@pytest.mark.parametrize(("profile", "error"), [
    ("desktop", "The `desktop` profile belongs to the DeepSeek desktop app, and dsh won't dump it"),
    ("..\\x", "The agent declares a dsh profile name Nabla won't pass to dsh"),
])
def test_dsh_refuses_profiles_it_cannot_dump(world, profile, error):
    _dsh_profile(world["home"] / ".dsh", "desktop")
    world["docs"]["dsh"]["engine"]["headless"] = {"args": [f"--profile={profile}"]}
    body = harness_inventory.inventory("dsh")
    assert body["mcp"]["error"] == body["plugins"]["error"] == error
    assert world["calls"] == []


def test_dsh_failure_is_one_masked_line(world, caplog):
    _dsh_profile(world["home"] / ".dsh")
    world["answers"][("dsh", "--profile", "headless", "--dump-config")] = (
        1, "", f"Error: dsh failed token={SECRET} at https://x.example/{SECRET}")
    with caplog.at_level("WARNING", logger="nabla.harness_inventory"):
        body = _clean(harness_inventory.inventory("dsh"))
    assert body["mcp"]["error"] == "Could not check tools. Try again."
    assert SECRET not in caplog.text and "`dsh --profile headless` exited with code 1: Error: dsh failed token=***" in caplog.text
    assert body["plugins"]["error"] == body["mcp"]["error"]


def test_dsh_broken_profile_package_json_spoils_only_the_plugins_section(world):
    folder = _dsh_profile(world["home"] / ".dsh")
    _write(folder / "package.json", '{"dependencies": ')
    world["answers"][("dsh", "--profile", "headless", "--dump-config")] = (0, _dsh_dump(folder / "cordis.patch.yml"), "")
    body = _clean(harness_inventory.inventory("dsh"))
    assert body["plugins"]["error"] == "~/.dsh/profiles/headless/package.json is not valid JSON"
    assert set(_by_name(body["mcp"]["items"])) == {"gsheets", "cond", "bundled"}

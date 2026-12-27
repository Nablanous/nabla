"""`MCP & plugins` 의 스위치(D693) - 서버 · 플러그인 한 줄을 그 CLI 자기 설정에서 켜고 끄는 길과, 그 길이 기대는 읽기 셋.

설정 홈은 모두 tmp 다(USERPROFILE · HOME · CLAUDE_CONFIG_DIR · CODEX_HOME … 를 시험마다 돌린다). 명령 가족은 가짜 실행 파일
(`context.run_command`)이 tmp 의 설정을 읽고 고쳐 진짜 CLI 처럼 다음 목록에 반영한다 - 스위치가 다시 읽어 확인하는 길까지 잰다.
쓰는 시험은 `human_api`(실제 브라우저 세션)로 라우트를 부른다. 라우트가 화면이 쓰는 문이다.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import tomllib
from pathlib import Path

import pytest
import yaml
from starlette.testclient import TestClient

from backend import harness_capabilities, harness_inventory, roster
from backend.harness_inventory import context, safe
from backend.main import create_app

SECRET = "synthetic-placeholder-quux"

CODEX_TOML = """# Codex settings - kept by hand
model = "gpt-5"

[mcp_servers.posthog]   # analytics
command = "npx"
args = ["-y", "posthog-mcp"]
env = { POSTHOG_KEY = "synthetic-placeholder-quux" }

[mcp_servers.cad-ir]
command = "uv"
enabled = true # keep this comment

[plugins."github@openai-curated-remote"]
enabled = true
"""

HERMES_YAML = """# Hermes settings - kept by hand
model: x   # the default model

# MCP servers
mcp_servers:
  probe:            # a probe
    command: node
    args: ["-e", "0"]
    enabled: true   # keep this comment
  other:
    url: https://mcp.example.com/mcp
    headers:
      Authorization: Bearer synthetic-placeholder-quux
# end
"""


def _comments(text: str) -> list[str]:
    return [line.split("#", 1)[1] for line in text.splitlines() if "#" in line]


def _doc(agent_id: str, command: str, **extra) -> dict:
    return {"id": agent_id, "name": agent_id, "runtime": "cli", "engine": {"model_id": agent_id, "command": command},
            "provenance": {"source": "harness-catalog"}, **extra}


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _json(path: Path, obj, indent=2) -> Path:
    return _write(path, json.dumps(obj, indent=indent) + "\n")


class Cli:
    """가짜 하네스 CLI 들. 손으로 적은 응답표가 아니라 tmp 설정을 읽고 고친다 - 스위치 뒤의 다시 읽기가 진짜 CLI 처럼 바뀐 상태를 본다."""

    def __init__(self, world: dict):
        self.w = world
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.claude_plugins = {"bkit@bkit-marketplace": True, "figma@claude-plugins-official": False}
        self.hermes_plugins = {"memory-plus": "enabled"}
        self.opencode_ignores_files = False
        self.opencode_drops_all = False
        self.claude_write_delay = 0.0
        #: (실행 파일, argv) → 남은 성공 횟수. 0 이 되면 그 명령은 시간 초과로 끝난다(스위치 뒤의 다시 읽기가 실패하는 경우)
        self.succeed: dict[tuple[str, tuple[str, ...]], int] = {}

    def __call__(self, argv, *, env, cwd, timeout):
        exe, args = safe.exe_name(argv[0]), list(argv[1:])
        self.calls.append((exe, tuple(args)))
        left = self.succeed.get((exe, tuple(args)))
        if left is not None:
            if left <= 0:
                raise subprocess.TimeoutExpired(argv, timeout)
            self.succeed[(exe, tuple(args))] = left - 1
        out = getattr(self, exe.replace("-", "_"))(args, env)
        if out is None:
            raise AssertionError(f"unexpected harness command {argv!r}")
        rc, stdout = out
        return subprocess.CompletedProcess(argv, rc, stdout, "")

    # ── Claude Code ──
    def claude(self, args, env):
        if args == ["plugin", "list", "--json"]:
            servers = {"bkit@bkit-marketplace": {"bkit-pdca": {"command": "node", "args": [f"--key={SECRET}"]}}}
            rows = [{"id": i, "version": "1.0.0", "scope": "user", "enabled": on, **({"mcpServers": servers[i]} if i in servers else {})}
                    for i, on in self.claude_plugins.items()]
            return 0, json.dumps(rows)
        if args[:2] in (["plugin", "enable"], ["plugin", "disable"]) and args[3:] == ["--scope", "user"]:
            state = dict(self.claude_plugins)                       # settings.json 을 통째로 읽고 다시 쓰는 CLI 처럼
            time.sleep(self.claude_write_delay)
            state[args[2]] = args[1] == "enable"
            self.claude_plugins = state
            return 0, ""
        return None

    # ── Codex ──
    def codex(self, args, env):
        doc = tomllib.loads((Path(env["CODEX_HOME"]) / "config.toml").read_text(encoding="utf-8"))
        if args == ["mcp", "list", "--json"]:
            rows = [{"name": n, "enabled": s.get("enabled", True), "transport": {"type": "stdio", "command": s.get("command")}}
                    for n, s in doc.get("mcp_servers", {}).items()]
            rows.append({"name": "from-a-plugin", "enabled": True, "transport": {"type": "stdio", "command": "node"}})
            return 0, json.dumps(rows)
        if args == ["plugin", "list", "--json"]:
            ids = ("github@openai-curated-remote", "figma@claude-plugins-official")
            return 0, json.dumps({"installed": [{"pluginId": i, "name": i.split("@")[0], "marketplaceName": i.split("@")[1],
                                                  "enabled": doc.get("plugins", {}).get(i, {}).get("enabled", True)} for i in ids]})
        return None

    # ── OpenCode ──
    def opencode(self, args, env):
        if args == ["debug", "config", "--standalone"]:                # 2.x - 파일마다 한 층이고, 1.x 꼴의 서버도 2.x 꼴로 옮겨 낸다(2.6.7 실측)
            path = Path(env["XDG_CONFIG_HOME"]) / "opencode" / "opencode.json"
            held = json.loads(path.read_text(encoding="utf-8"))["mcp"]
            servers = {name: {**spec, "disabled": spec.get("enabled") is False} for name, spec in held.items() if name != "servers"}
            return 0, json.dumps([{"type": "document", "path": str(path), "info": {"mcp": {"servers": {**servers, **held.get("servers", {})}}}}])
        if args != ["debug", "config"]:
            return None
        merged: dict = {}
        if self.opencode_drops_all:
            pass
        elif not self.opencode_ignores_files:
            for name in ("config.json", "opencode.json", "opencode.jsonc"):
                path = Path(env["XDG_CONFIG_HOME"]) / "opencode" / name
                if path.is_file():
                    try:
                        merged.update(json.loads(path.read_text(encoding="utf-8")).get("mcp", {}))
                    except json.JSONDecodeError:
                        merged["remote"] = {"type": "remote", "url": "https://mcp.example.com"}
        else:
            merged = {"probe": {"type": "local", "command": ["node"]}}
        return 0, json.dumps({"mcp": merged, "plugin_origins": []})

    # ── Factory Droid ──
    def droid(self, args, env):
        if args != ["plugin", "list", "--scope", "user"]:
            return None
        path = self.w["home"] / ".factory" / "settings.json"
        switches = json.loads(path.read_text(encoding="utf-8")).get("enabledPlugins", {}) if path.is_file() else {}
        active = [i for i in ("probe-plug@mkt",) if switches.get(i, True)]
        inactive = [i for i in ("probe-plug@mkt",) if not switches.get(i, True)]
        lines = ["Active:", *(f"  {i}  [user]  abc1234" for i in active), "Inactive:", *(f"  {i}  [user]  abc1234" for i in inactive)]
        return 0, "\n".join(lines) + "\n"

    # ── Antigravity ──
    def agy(self, args, env):
        config = self.w["home"] / ".gemini" / "config"
        if args[:2] in (["mcp", "enable"], ["mcp", "disable"]) and len(args) == 3:
            path = config / "mcp_config.json"
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc["mcpServers"].setdefault(args[2], {})["disabled"] = args[1] == "disable"      # 모르는 이름이면 빈 항목을 만든다(실측)
            _json(path, doc)
            return 0, ""
        if args[:2] in (["plugin", "enable"], ["plugin", "disable"]) and len(args) == 3:
            path = config / "config.json"
            doc = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            doc.setdefault("plugins", {}).setdefault(args[2], {})["enabled"] = args[1] == "enable"
            _json(path, doc)
            return 0, ""
        return None

    # ── Grok ──
    def _grok_toml(self) -> dict:
        path = self.w["grok"] / "config.toml"
        return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def _grok_save(self, doc: dict) -> None:
        lines = [f"disabled_mcp_servers = {json.dumps(doc.get('disabled_mcp_servers', []))}"]
        for name, spec in doc.get("mcp_servers", {}).items():
            lines += ["", f"[mcp_servers.{name}]", 'command = "node"', f"enabled = {'true' if spec.get('enabled', True) else 'false'}"]
        plugins = doc.get("plugins", {})
        lines += ["", "[plugins]", f"enabled = {json.dumps(plugins.get('enabled', []))}", f"disabled = {json.dumps(plugins.get('disabled', []))}"]
        _write(self.w["grok"] / "config.toml", "\n".join(lines) + "\n")

    def grok(self, args, env):
        doc = self._grok_toml()
        if args == ["inspect", "--json"]:
            rows = [{"name": "reason", "transport": "stdio", "target": "node reason.js", "source": {"type": "claudeJson"},
                     "compatibilityStatus": "enabled"},
                    {"name": "bkit-pdca", "transport": "stdio", "target": "node", "source": {"type": "plugin", "plugin_name": "bkit"}}]
            rows += [{"name": n, "transport": "stdio", "target": "node", "source": {"type": "configToml"}}
                     for n, s in doc.get("mcp_servers", {}).items() if s.get("enabled", True)]
            return 0, json.dumps({"mcpServers": rows, "plugins": [{"name": "probe", "provides": {"skills": 1}}],
                                  "skills": [{"name": "s", "source": {"type": "plugin", "plugin_name": "probe"}}]
                                  if "probe" not in doc.get("plugins", {}).get("disabled", []) else []})
        if args == ["mcp", "list", "--json"]:
            return 0, json.dumps([{"name": n, "command": "node", "enabled": s.get("enabled", True), "scope": "user"}
                                  for n, s in doc.get("mcp_servers", {}).items()])
        if args == ["plugin", "list", "--json"]:
            off = doc.get("plugins", {}).get("disabled", [])
            return 0, json.dumps([{"name": "probe", "version": "0.1.0", "enabled": "probe" not in off}])
        if args[:2] in (["mcp", "enable"], ["mcp", "disable"]) and len(args) == 3:
            name, on = args[2], args[1] == "enable"
            if name in doc.get("mcp_servers", {}):
                doc["mcp_servers"][name]["enabled"] = on
            elif name in ("reason", "bkit-pdca"):
                names = [n for n in doc.get("disabled_mcp_servers", []) if n != name]
                doc["disabled_mcp_servers"] = names if on else [*names, name]
            else:
                return 1, f"No MCP server named '{name}'."
            self._grok_save(doc)
            return 0, ""
        if args[:2] in (["plugin", "enable"], ["plugin", "disable"]) and len(args) == 3:
            plugins = doc.setdefault("plugins", {})
            off = [n for n in plugins.get("disabled", []) if n != args[2]]
            plugins["disabled"] = off if args[1] == "enable" else [*off, args[2]]
            self._grok_save(doc)
            return 0, ""
        return None

    # ── Hermes ──
    def hermes(self, args, env):
        # `config set` · `plugins enable|disable` 는 config.yaml 을 주석 없이 다시 쓴다(v0.20.2 임시 홈 실측) - 스위치가 띄우면 안 된다
        if args == ["plugins", "list", "--json"]:
            return 0, json.dumps([{"name": n, "status": s, "source": "bundled"} for n, s in self.hermes_plugins.items()])
        return None

    # ── Devin ──
    def devin(self, args, env):
        own = Path(env["APPDATA"]) / "devin" / "mcp_config.json"
        if args == ["mcp", "list"]:
            lines = ["MCP servers:"]
            servers = json.loads(own.read_text(encoding="utf-8"))["mcpServers"]
            servers = {**json.loads((self.w["home"] / ".claude.json").read_text(encoding="utf-8"))["mcpServers"], **servers}
            for name, spec in servers.items():
                off = spec.get("disabled") is True
                lines += [f"  {'✗' if off else '•'} {name}{' (disabled)' if off else ''}", f"    Command: {spec['command']}"]
            return 0, "\n".join(lines) + "\n"
        if args == ["plugins", "list"]:
            return 0, "No plugins installed.\n"
        if args[:2] in (["mcp", "enable"], ["mcp", "disable"]) and args[3:] == ["--scope", "user"]:
            doc = json.loads(own.read_text(encoding="utf-8"))
            if args[2] not in doc["mcpServers"]:
                return 1, f"Server '{args[2]}' not found in user config"
            doc["mcpServers"][args[2]]["disabled"] = args[1] == "disable"
            _json(own, doc)
            return 0, ""
        return None

    # ── 띄우면 안 되는 것 ──
    def cursor_agent(self, args, env):
        return None

    def dsh(self, args, env):
        return None

    def gemini(self, args, env):
        return None

    def pi(self, args, env):
        return None

    def prime_agent(self, args, env):
        return None

    def kimi(self, args, env):
        return None


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "nabla-root"
    w = {"home": home, "root": root, "claude": tmp_path / "claude-config", "codex": tmp_path / "codex-home",
         "grok": tmp_path / "grok-home", "hermes": tmp_path / "hermes-home", "xdg": tmp_path / "xdg",
         "pi": tmp_path / "pi-agent", "prime": tmp_path / "prime-agent", "kimi": tmp_path / "kimi-home",
         "appdata": tmp_path / "appdata"}
    for name, value in (("USERPROFILE", home), ("HOME", home), ("NABLA_ROOT", root), ("CLAUDE_CONFIG_DIR", w["claude"]),
                        ("CODEX_HOME", w["codex"]), ("GROK_HOME", w["grok"]), ("HERMES_HOME", w["hermes"]),
                        ("XDG_CONFIG_HOME", w["xdg"]), ("PI_CODING_AGENT_DIR", w["pi"]),
                        ("PRIME_AGENT_CODING_AGENT_DIR", w["prime"]), ("KIMI_CODE_HOME", w["kimi"]),
                        ("APPDATA", w["appdata"]), ("LOCALAPPDATA", tmp_path / "localappdata")):
        monkeypatch.setenv(name, str(value))
    monkeypatch.delenv("FACTORY_HOME_OVERRIDE", raising=False)
    monkeypatch.delenv("HERMES_SAFE_MODE", raising=False)

    _json(w["claude"] / ".claude.json", {"oauthAccount": {"emailAddress": "someone@example.com"}, "mcpServers": {
        "figma": {"type": "http", "url": f"https://mcp.figma.com/mcp?token={SECRET}"},
        "obsidian": {"command": "npx", "args": ["-y", "@bitbonsai/mcpvault"], "env": {"VAULT_TOKEN": SECRET}}}})
    _write(w["codex"] / "config.toml", CODEX_TOML)
    _json(w["xdg"] / "opencode" / "opencode.json", {"$schema": "https://opencode.ai/config.json",
                                                   "mcp": {"probe": {"type": "local", "command": ["node", "probe.js"]}}})
    _json(home / ".factory" / "mcp.json", {"mcpServers": {"probe": {"type": "stdio", "command": "node", "args": ["-e", "0"]}}})
    _json(home / ".factory" / "settings.json", {"hooks": {"PreToolUse": [{"matcher": "x", "hooks": []}]},
                                                "enabledPlugins": {"probe-plug@mkt": True}})
    _json(home / ".gemini" / "config" / "mcp_config.json", {"mcpServers": {"probe": {"command": "node"}}})
    _json(home / ".gemini" / "config" / "plugins" / "pack" / "plugin.json", {"name": "pack", "version": "1.0.0"})
    _json(home / ".gemini" / "config" / "plugins" / "pack" / "mcp_config.json", {"mcpServers": {"pack-server": {"command": "node"}}})
    _write(w["grok"] / "config.toml", '[mcp_servers.own]\ncommand = "node"\nenabled = true\n')
    _write(w["hermes"] / "config.yaml", yaml.safe_dump({"model": "x", "mcp_servers": {"probe": {"command": "node", "enabled": True}}}))
    _json(w["appdata"] / "devin" / "mcp_config.json", {"mcpServers": {"own": {"command": "node"}}})
    _json(home / ".claude.json", {"mcpServers": {"imported": {"command": "npx"}}})
    _json(w["kimi"] / "mcp.json", {"mcpServers": {"probe": {"command": "node", "args": ["-e", "0"]}}}, indent=None)
    plugin_root = tmp_path / "kimi-plugin"
    _json(plugin_root / "kimi.plugin.json", {"name": "kp", "version": "0.2.0", "mcpServers": {"kp-server": {"command": "node"}}})
    _json(w["kimi"] / "plugins" / "installed.json", {"version": 1, "plugins": [{"id": "kp", "enabled": True, "root": str(plugin_root),
                                                                                 "source": "local"}]})
    _json(w["prime"] / "settings.json", {"mcpServers": {"probe": {"type": "stdio", "command": "node"}}, "packages": ["npm:pi-x"]})
    _json(w["pi"] / "mcp.json", {"mcpServers": {"probe": {"command": "node", "args": ["-e", "0"]},
                                               "off": {"url": f"https://mcp.example.com/{SECRET}", "enabled": False}}})

    docs = {name: _doc(name, command) for name, command in (
        ("claude", "C:\\Users\\me\\.local\\bin\\claude.EXE"), ("codex", "codex"), ("opencode", "opencode"), ("droid", "droid"),
        ("agy", "agy"), ("grok", "grok"), ("hermes", "hermes"), ("devin", "devin"), ("kimi", "kimi"),
        ("prime", "prime-agent"), ("pi", "pi"), ("cursor", "cursor-agent"), ("gemini", "gemini"))}
    docs["claude-2"] = _doc("claude-2", "C:\\Users\\me\\.local\\bin\\claude.EXE")            # 같은 설정 홈을 나눠 쓰는 둘째 에이전트
    docs["dsh"] = {"id": "dsh", "name": "dsh", "runtime": "dsh", "engine": {"model_id": "dsh", "command": "dsh"}}
    docs["deepseek"] = {"id": "deepseek", "runtime": "openai_compat", "engine": {"model_id": "deepseek"}}
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    cli = Cli(w)
    monkeypatch.setattr(context, "run_command", cli)
    w["cli"] = cli
    return w


@pytest.fixture
def client(world):
    with TestClient(create_app()) as c:
        yield c


def _rows(body: dict, kind: str) -> dict:
    return {i["name"]: i for i in body[kind]["items"]}


def _put(client, agent: str, kind: str, name: str, enabled: bool):
    return client.put(f"/api/registry/roster/{agent}/inventory/{kind}/{name}", json={"enabled": enabled})


def _backups(world, agent: str) -> list[Path]:
    folder = world["root"] / "backups" / "harness-config" / agent
    return sorted(folder.iterdir()) if folder.is_dir() else []


def _audit(world) -> list[dict]:
    from backend import audit

    audit.flush()
    rows = []
    for path in sorted((world["root"] / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if r.get("kind") == "harness.tool_switch"]


# ── 읽기의 맞춤 ────────────────────────────────────────────────────────────────

def test_claude_lists_a_server_in_denied_mcp_servers_as_disabled(client, world):
    _json(world["claude"] / "settings.json", {"deniedMcpServers": [{"serverName": "figma"}]})
    servers = _rows(client.get("/api/registry/roster/claude/inventory").json(), "mcp")
    assert (servers["figma"]["status"], servers["obsidian"]["status"]) == ("disabled", "configured")


def test_grok_shows_servers_turned_off_in_its_config_as_disabled_including_imports(client, world):
    _write(world["grok"] / "config.toml", 'disabled_mcp_servers = ["reason", "vanished"]\n\n[mcp_servers.own]\ncommand = "node"\nenabled = false\n')
    servers = _rows(client.get("/api/registry/roster/grok/inventory").json(), "mcp")
    assert {n: s["status"] for n, s in servers.items()} == {"reason": "disabled", "vanished": "disabled", "own": "disabled",
                                                           "bkit-pdca": "configured"}
    assert servers["reason"]["source"] == "from Claude Code"


def test_pi_reads_its_mcp_json_without_starting_pi(client, world):
    body = client.get("/api/registry/roster/pi/inventory").json()
    assert SECRET not in json.dumps(body)
    servers = _rows(body, "mcp")
    assert {n: (s["status"], s["transport"], s["target"]) for n, s in servers.items()} == {
        "probe": ("configured", "stdio", "node"), "off": ("disabled", "http", "https://mcp.example.com")}
    assert all(exe != "pi" for exe, _ in world["cli"].calls)


# ── 줄마다의 스위치 ────────────────────────────────────────────────────────────

def test_rows_carry_a_toggle_and_each_list_says_how_a_switch_changes_it(client, world):
    body = client.get("/api/registry/roster/claude/inventory").json()
    servers, plugins = _rows(body, "mcp"), _rows(body, "plugins")
    assert servers["figma"]["toggle"] == {"available": True, "reason": None}
    assert servers["plugin:bkit:bkit-pdca"]["toggle"] == {"available": False, "reason": "Turn the bkit plugin off under Plugins"}
    assert plugins["figma"]["toggle"] == {"available": True, "reason": None}
    assert body["mcp"]["change"]["available"] is True and "deniedMcpServers" in body["mcp"]["change"]["label"]
    assert "claude plugin" in body["plugins"]["change"]["label"]
    assert SECRET not in json.dumps(body) and str(world["home"]) not in body["mcp"]["change"]["label"]


@pytest.mark.human_api
def test_two_plugins_with_one_name_switch_by_the_id_each_row_carries(client, world):
    world["cli"].claude_plugins["figma@another-market"] = True
    items = client.get("/api/registry/roster/claude/inventory").json()["plugins"]["items"]
    assert sorted((p["name"], p["id"]) for p in items if p["name"] == "figma") == [
        ("figma", "figma@another-market"), ("figma", "figma@claude-plugins-official")]
    response = client.put("/api/registry/roster/claude/inventory/plugins/figma%40another-market", json={"enabled": False})
    assert response.status_code == 200, response.text
    assert world["cli"].claude_plugins == {"bkit@bkit-marketplace": True, "figma@claude-plugins-official": False,
                                           "figma@another-market": False}
    shown = {p["id"]: p["enabled"] for p in response.json()["plugins"]["items"]}
    assert shown["figma@another-market"] is False and shown["figma@claude-plugins-official"] is False


@pytest.mark.parametrize("name", ["team/probe", ".."])
def test_a_name_that_cannot_be_a_web_address_segment_has_no_switch(client, world, name):
    _json(world["home"] / ".factory" / "mcp.json", {"mcpServers": {name: {"type": "stdio", "command": "node"}}})
    toggle = _rows(client.get("/api/registry/roster/droid/inventory").json(), "mcp")[name]["toggle"]
    assert toggle["available"] is False and "web address" in toggle["reason"]


@pytest.mark.parametrize("agent", ["cursor", "gemini"])
def test_tools_without_a_global_switch_show_why_on_every_row(client, world, agent):
    _json(world["home"] / ".cursor" / "mcp.json", {"mcpServers": {"probe": {"command": "node"}}})
    _json(world["home"] / ".gemini" / "settings.json", {"mcpServers": {"probe": {"command": "node"}}})
    body = client.get(f"/api/registry/roster/{agent}/inventory").json()
    change = body["mcp"]["change"]
    assert change["available"] is False and change["reason"]
    assert _rows(body, "mcp")["probe"]["toggle"] == {"available": False, "reason": change["reason"]}


# ── 파일로 바꾸는 가족 ─────────────────────────────────────────────────────────

@pytest.mark.human_api
def test_claude_server_switch_edits_only_denied_mcp_servers_in_settings_json(client, world):
    settings = _write(world["claude"] / "settings.json",
                      '{\r\n    "theme": "dark",\r\n    "enabledPlugins": {\r\n        "bkit@bkit-marketplace": true\r\n    }\r\n}\r\n')
    before, claude_json = settings.read_bytes(), (world["claude"] / ".claude.json").read_bytes()
    off = _put(client, "claude", "servers", "figma", False)
    assert off.status_code == 200, off.text
    assert _rows(off.json(), "mcp")["figma"]["status"] == "disabled"
    text = settings.read_bytes().decode("utf-8")
    assert "\r\n" in text and "\n    \"theme\"" in text.replace("\r\n", "\n")          # 줄 끝 · 들여쓰기를 읽은 대로 둔다
    assert json.loads(text) == {"theme": "dark", "enabledPlugins": {"bkit@bkit-marketplace": True},
                                "deniedMcpServers": [{"serverName": "figma"}]}
    assert (world["claude"] / ".claude.json").read_bytes() == claude_json                 # 도는 Claude Code 가 다시 쓰는 파일은 건드리지 않는다
    on = _put(client, "claude", "servers", "figma", True)
    assert _rows(on.json(), "mcp")["figma"]["status"] == "configured"
    assert settings.read_bytes() == before
    assert [p.name.split("-", 1)[1] for p in _backups(world, "claude")] == ["settings.json", "settings.json"]


@pytest.mark.human_api
def test_codex_switch_changes_one_toml_line_and_keeps_comments(client, world):
    path = world["codex"] / "config.toml"
    assert _put(client, "codex", "servers", "cad-ir", False).status_code == 200
    assert path.read_text(encoding="utf-8") == CODEX_TOML.replace("enabled = true # keep this comment", "enabled = false # keep this comment")
    response = _put(client, "codex", "servers", "posthog", False)
    assert _rows(response.json(), "mcp")["posthog"]["status"] == "disabled"
    text = path.read_text(encoding="utf-8")
    assert "# Codex settings - kept by hand" in text and "[mcp_servers.posthog]   # analytics" in text
    doc = tomllib.loads(text)
    assert doc["mcp_servers"]["posthog"] == {"command": "npx", "args": ["-y", "posthog-mcp"], "env": {"POSTHOG_KEY": SECRET},
                                             "enabled": False}
    plugin = _put(client, "codex", "plugins", "github@openai-curated-remote", False)
    assert _rows(plugin.json(), "plugins")["github"]["enabled"] is False
    assert tomllib.loads(path.read_text(encoding="utf-8"))["plugins"]["github@openai-curated-remote"] == {"enabled": False}
    added = _put(client, "codex", "plugins", "figma@claude-plugins-official", False)    # 표가 없던 플러그인은 끝에 표를 더한다
    assert _rows(added.json(), "plugins")["figma"]["enabled"] is False
    assert path.read_text(encoding="utf-8").startswith(CODEX_TOML.split("[mcp_servers.posthog]")[0])


def test_codex_server_outside_config_toml_has_no_switch(client, world):
    body = client.get("/api/registry/roster/codex/inventory").json()
    toggle = _rows(body, "mcp")["from-a-plugin"]["toggle"]
    assert toggle["available"] is False and "config.toml" in toggle["reason"]


@pytest.mark.parametrize("text, name", [
    ('[mcp_servers.implicit.env]\nK = "v"\n', "implicit"),
    ('mcp_servers = { inline = { command = "node" } }\n', "inline"),
    ('mcp_servers.dotted.command = "node"\n', "dotted"),
], ids=["implicit-table", "inline-table", "dotted-key"])
def test_codex_servers_it_cannot_edit_line_by_line_have_no_switch_up_front(client, world, text, name):
    _write(world["codex"] / "config.toml", text)
    toggle = _rows(client.get("/api/registry/roster/codex/inventory").json(), "mcp")[name]["toggle"]
    assert toggle["available"] is False and "config.toml" in toggle["reason"]


def test_codex_plugin_in_an_inline_table_has_no_switch_up_front(client, world):
    _write(world["codex"] / "config.toml", '[plugins]\n"github@openai-curated-remote" = { enabled = true }\n')
    toggle = _rows(client.get("/api/registry/roster/codex/inventory").json(), "plugins")["github"]["toggle"]
    assert toggle["available"] is False and "config.toml" in toggle["reason"]


def test_hermes_flow_style_server_has_no_switch_up_front(client, world):
    _write(world["hermes"] / "config.yaml", HERMES_YAML.replace("# end\n", "  flow: {command: node}\n# end\n"))
    servers = _rows(client.get("/api/registry/roster/hermes/inventory").json(), "mcp")
    assert servers["probe"]["toggle"] == {"available": True, "reason": None}
    assert servers["flow"]["toggle"]["available"] is False and "config.yaml" in servers["flow"]["toggle"]["reason"]


def test_a_refusal_check_that_crashes_marks_that_row_and_keeps_the_list(client, world, monkeypatch):
    from backend.harness_inventory import droid

    def crash(ctx, server):
        raise RuntimeError("vendor output changed")

    monkeypatch.setattr(droid, "refuse_mcp", crash, raising=False)
    response = client.get("/api/registry/roster/droid/inventory")
    assert response.status_code == 200
    toggle = _rows(response.json(), "mcp")["probe"]["toggle"]
    assert toggle == {"available": False, "reason": "Nabla couldn't check this switch (RuntimeError)"}


@pytest.mark.human_api
def test_codex_refuses_an_entry_it_cannot_edit_line_by_line(client, world):
    path = _write(world["codex"] / "config.toml", 'mcp_servers = { inline = { command = "node" } }\n')
    response = _put(client, "codex", "servers", "inline", False)
    assert response.status_code == 409
    assert path.read_text(encoding="utf-8") == 'mcp_servers = { inline = { command = "node" } }\n'
    assert _backups(world, "codex") == []


@pytest.mark.human_api
def test_opencode_switch_edits_the_global_file_and_refuses_jsonc(client, world):
    path = world["xdg"] / "opencode" / "opencode.json"
    response = _put(client, "opencode", "servers", "probe", False)
    assert response.status_code == 200, response.text
    assert json.loads(path.read_text(encoding="utf-8"))["mcp"]["probe"]["enabled"] is False
    assert _rows(response.json(), "mcp")["probe"]["status"] == "disabled"
    jsonc = '{\n  // my servers\n  "mcp": {"remote": {"type": "remote", "url": "https://mcp.example.com"}}\n}\n'
    _write(world["xdg"] / "opencode" / "opencode.jsonc", jsonc)
    harness_inventory.invalidate("opencode")                                              # 사람이 다른 창에서 고친 뒤 다음 읽기
    body = client.get("/api/registry/roster/opencode/inventory").json()
    assert "comments" in _rows(body, "mcp")["remote"]["toggle"]["reason"]
    refused = _put(client, "opencode", "servers", "remote", False)
    assert refused.status_code == 409 and "comments" in refused.json()["detail"]
    assert (world["xdg"] / "opencode" / "opencode.jsonc").read_text(encoding="utf-8") == jsonc


@pytest.mark.human_api
@pytest.mark.parametrize("held, off", [
    ({"probe": {"type": "local", "command": ["node"], "enabled": True}}, {"probe": {"type": "local", "command": ["node"], "enabled": False}}),
    ({"servers": {"probe": {"type": "local", "command": ["node"]}}}, {"servers": {"probe": {"type": "local", "command": ["node"], "disabled": True}}}),
], ids=["1.x file", "2.x file"])
def test_opencode_2_switch_edits_the_form_the_file_has(client, world, monkeypatch, held, off):
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    path = _json(world["xdg"] / "opencode" / "opencode.json", {"mcp": held})
    response = _put(client, "opencode", "servers", "probe", False)
    assert response.status_code == 200, response.text
    assert json.loads(path.read_text(encoding="utf-8")) == {"mcp": off}
    assert _rows(response.json(), "mcp")["probe"]["status"] == "disabled"
    assert _rows(_put(client, "opencode", "servers", "probe", True).json(), "mcp")["probe"]["status"] == "configured"


def test_opencode_has_no_plugin_switch(client, world):
    change = client.get("/api/registry/roster/opencode/inventory").json()["plugins"]["change"]
    assert change["available"] is False and "OpenCode" in change["reason"]


@pytest.mark.human_api
def test_droid_switches_edit_mcp_json_and_enabled_plugins_and_keep_hooks(client, world):
    server = _put(client, "droid", "servers", "probe", False)
    assert _rows(server.json(), "mcp")["probe"]["status"] == "disabled"
    assert json.loads((world["home"] / ".factory" / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["probe"]["disabled"] is True
    plugin = _put(client, "droid", "plugins", "probe-plug@mkt", False)
    assert _rows(plugin.json(), "plugins")["probe-plug"]["enabled"] is False
    settings = json.loads((world["home"] / ".factory" / "settings.json").read_text(encoding="utf-8"))
    assert settings == {"hooks": {"PreToolUse": [{"matcher": "x", "hooks": []}]}, "enabledPlugins": {"probe-plug@mkt": False}}


@pytest.mark.human_api
def test_kimi_has_no_switch_because_nabla_could_not_confirm_kimi_honors_it(client, world):
    why = "Nabla could not confirm that Kimi honors this setting."
    body = client.get("/api/registry/roster/kimi/inventory").json()
    for section in ("mcp", "plugins"):
        assert body[section]["change"] == {"available": False, "label": None, "reason": why}
        assert {r["toggle"]["reason"] for r in body[section]["items"]} == {why}
    files = [world["kimi"] / "mcp.json", world["kimi"] / "plugins" / "installed.json"]
    before = [p.read_bytes() for p in files]
    assert _put(client, "kimi", "servers", "probe", False).status_code == 409
    assert _put(client, "kimi", "plugins", "kp", False).status_code == 409
    assert [p.read_bytes() for p in files] == before and _backups(world, "kimi") == []


@pytest.mark.human_api
def test_prime_agent_takes_its_settings_lock_and_refuses_while_another_holds_it(client, world):
    path, lock = world["prime"] / "settings.json", world["prime"] / "settings.json.lock"
    lock.mkdir()
    before = path.read_bytes()
    refused = _put(client, "prime", "servers", "probe", False)
    assert refused.status_code == 409 and "Prime Agent" in refused.json()["detail"]
    assert path.read_bytes() == before
    lock.rmdir()
    done = _put(client, "prime", "servers", "probe", False)
    assert _rows(done.json(), "mcp")["probe"]["status"] == "disabled"
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["probe"]["enabled"] is False
    assert not lock.exists()


@pytest.mark.human_api
def test_prime_agent_treats_a_lock_older_than_proper_lockfiles_stale_window_as_stale(client, world):
    import os
    import time

    path, lock = world["prime"] / "settings.json", world["prime"] / "settings.json.lock"
    lock.mkdir()
    old = time.time() - 11                                                                  # proper-lockfile 4.1.2 의 기본 stale 은 10 초다
    os.utime(lock, (old, old))
    done = _put(client, "prime", "servers", "probe", False)
    assert done.status_code == 200, done.text
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["probe"]["enabled"] is False
    assert not lock.exists()


def _prime_reads_the_old_state_after_the_switch(monkeypatch, then=None):
    """Prime 이 그 칸을 따르지 않는 판 - 스위치 뒤의 다시 읽기가 앞 상태를 보여 `no_effect` 로 되돌린다."""
    import dataclasses

    from backend.harness_inventory import prime_agent

    real, calls = prime_agent.mcp, []

    def mcp(ctx):
        calls.append(1)
        rows = real(ctx)
        if len(calls) < 2:
            return rows
        if then:
            then()
        return [dataclasses.replace(r, status="configured") for r in rows]

    monkeypatch.setattr(prime_agent, "mcp", mcp)


@pytest.mark.human_api
def test_prime_agent_restore_takes_the_same_lock(client, world, monkeypatch):
    from backend import atomic_io

    path, lock = world["prime"] / "settings.json", world["prime"] / "settings.json.lock"
    before = path.read_bytes()
    _prime_reads_the_old_state_after_the_switch(monkeypatch)
    real, held = atomic_io.write_bytes, []

    def write_bytes(target, data, **kw):
        if Path(target) == path:
            held.append(lock.is_dir())
        return real(target, data, **kw)

    monkeypatch.setattr(atomic_io, "write_bytes", write_bytes)
    response = _put(client, "prime", "servers", "probe", False)
    assert (response.status_code, response.json()["detail"]) == (409, "The change did not take effect. Nabla put the file back.")
    assert path.read_bytes() == before
    assert held == [True, True] and not lock.exists()                                       # 쓰기와 되돌리기 모두 잠금 안에서


@pytest.mark.human_api
def test_prime_agent_restore_waits_for_nothing_and_leaves_the_file_while_prime_holds_the_lock(client, world, monkeypatch):
    path, lock = world["prime"] / "settings.json", world["prime"] / "settings.json.lock"
    _prime_reads_the_old_state_after_the_switch(monkeypatch, then=lambda: lock.mkdir(exist_ok=True))
    response = _put(client, "prime", "servers", "probe", False)
    assert (response.status_code, response.json()["detail"]) == (409, "The change did not take effect.")
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["probe"]["enabled"] is False
    assert lock.is_dir()                                                                    # Prime 의 잠금은 건드리지 않는다


@pytest.mark.human_api
def test_pi_switch_edits_its_mcp_json(client, world):
    response = _put(client, "pi", "servers", "off", True)
    assert _rows(response.json(), "mcp")["off"]["status"] == "configured"
    assert json.loads((world["pi"] / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["off"]["enabled"] is True
    assert all(exe != "pi" for exe, _ in world["cli"].calls)


# ── 명령으로 바꾸는 가족 ───────────────────────────────────────────────────────

@pytest.mark.human_api
@pytest.mark.parametrize("agent, kind, name, argv, read", [
    ("claude", "plugins", "figma", ("plugin", "enable", "figma@claude-plugins-official", "--scope", "user"), lambda r: r["enabled"]),
    ("agy", "servers", "probe", ("mcp", "disable", "probe"), lambda r: r["status"] != "disabled"),
    ("agy", "plugins", "pack", ("plugin", "disable", "pack"), lambda r: r["enabled"]),
    ("grok", "servers", "reason", ("mcp", "disable", "reason"), lambda r: r["status"] != "disabled"),
    ("grok", "servers", "own", ("mcp", "disable", "own"), lambda r: r["status"] != "disabled"),
    ("grok", "plugins", "probe", ("plugin", "disable", "probe"), lambda r: r["enabled"]),
    ("devin", "servers", "own", ("mcp", "disable", "own", "--scope", "user"), lambda r: r["status"] != "disabled"),
])
def test_vendor_command_families_run_their_own_command_and_the_list_follows(client, world, agent, kind, name, argv, read):
    first = _rows(client.get(f"/api/registry/roster/{agent}/inventory").json(), "mcp" if kind == "servers" else "plugins")[name]
    want = not read(first)
    response = _put(client, agent, kind, first.get("id", name), want)
    assert response.status_code == 200, response.text
    assert read(_rows(response.json(), "mcp" if kind == "servers" else "plugins")[name]) is want
    assert argv in [args for _, args in world["cli"].calls]
    assert _backups(world, agent) == []
    back = _put(client, agent, kind, first.get("id", name), not want)
    assert read(_rows(back.json(), "mcp" if kind == "servers" else "plugins")[name]) is (not want)


def test_two_agents_that_share_a_settings_home_switch_one_at_a_time(client, world):
    from backend.harness_inventory import switches

    world["cli"].claude_write_delay = 0.5
    errors: list[BaseException] = []

    def flip(agent, ident, on):
        try:
            switches.set_enabled(agent, "plugins", ident, on)
        except BaseException as e:      # noqa: BLE001 - 스레드의 실패를 시험으로 옮긴다
            errors.append(e)

    threads = [threading.Thread(target=flip, args=("claude", "bkit@bkit-marketplace", False)),
               threading.Thread(target=flip, args=("claude-2", "figma@claude-plugins-official", True))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert errors == []
    assert world["cli"].claude_plugins == {"bkit@bkit-marketplace": False, "figma@claude-plugins-official": True}


@pytest.mark.human_api
def test_hermes_passes_the_agent_profile_home(client, world):
    _put(client, "hermes", "servers", "probe", False)
    assert yaml.safe_load((world["hermes"] / "config.yaml").read_text(encoding="utf-8"))["mcp_servers"]["probe"]["enabled"] is False


@pytest.mark.human_api
def test_hermes_server_switch_edits_one_line_keeps_every_comment_and_backs_up(client, world):
    import difflib

    path = _write(world["hermes"] / "config.yaml", HERMES_YAML)
    off = _put(client, "hermes", "servers", "probe", False)
    assert off.status_code == 200, off.text
    assert _rows(off.json(), "mcp")["probe"]["status"] == "disabled"
    assert path.read_text(encoding="utf-8") == HERMES_YAML.replace("enabled: true   # keep", "enabled: false   # keep")
    assert [p.read_text(encoding="utf-8") for p in _backups(world, "hermes")] == [HERMES_YAML]
    assert not [args for exe, args in world["cli"].calls if exe == "hermes" and args[:1] != ("plugins",)]

    before = path.read_text(encoding="utf-8")
    other = _put(client, "hermes", "servers", "other", False)                             # `enabled` 가 없던 서버는 그 줄 하나를 더한다
    assert _rows(other.json(), "mcp")["other"]["status"] == "disabled"
    after = path.read_text(encoding="utf-8")
    added = [line for line in difflib.ndiff(before.splitlines(), after.splitlines()) if line[:1] in "+-"]
    assert len(added) == 1 and added[0].startswith("+ ") and added[0].split() == ["+", "enabled:", "false"]
    assert _comments(after) == _comments(HERMES_YAML)
    want = yaml.safe_load(before)
    want["mcp_servers"]["other"]["enabled"] = False
    assert yaml.safe_load(after) == want


@pytest.mark.human_api
def test_hermes_keeps_a_byte_order_mark(client, world):
    import codecs

    path = world["hermes"] / "config.yaml"
    path.write_bytes(codecs.BOM_UTF8 + HERMES_YAML.encode("utf-8"))
    assert _put(client, "hermes", "servers", "probe", False).status_code == 200
    want = HERMES_YAML.replace("enabled: true   # keep", "enabled: false   # keep")
    assert path.read_bytes() == codecs.BOM_UTF8 + want.encode("utf-8")


@pytest.mark.human_api
def test_hermes_refuses_a_server_it_cannot_prove_and_leaves_the_file_alone(client, world):
    text = HERMES_YAML.replace("# end\n", "  flow: {command: node}   # one line\n# end\n")
    path = _write(world["hermes"] / "config.yaml", text)
    refused = _put(client, "hermes", "servers", "flow", False)
    assert refused.status_code == 409 and "config.yaml" in refused.json()["detail"]
    assert path.read_text(encoding="utf-8") == text
    assert _backups(world, "hermes") == []


@pytest.mark.human_api
def test_hermes_plugins_have_no_switch_because_its_command_drops_comments(client, world):
    body = client.get("/api/registry/roster/hermes/inventory").json()
    change = body["plugins"]["change"]
    assert change["available"] is False and "comments" in change["reason"]
    assert _rows(body, "plugins")["memory-plus"]["toggle"] == {"available": False, "reason": change["reason"]}
    assert _put(client, "hermes", "plugins", "memory-plus", False).status_code == 409
    assert not [args for exe, args in world["cli"].calls if exe == "hermes" and args[:2] == ("plugins", "disable")]


# ── 거절 ──────────────────────────────────────────────────────────────────────

@pytest.mark.human_api
def test_a_server_from_a_claude_plugin_points_to_the_plugin_switch(client, world):
    response = _put(client, "claude", "servers", "plugin:bkit:bkit-pdca", False)
    assert (response.status_code, response.json()["detail"]) == (409, "Turn the bkit plugin off under Plugins")
    assert not (world["claude"] / "settings.json").exists()


@pytest.mark.human_api
def test_devin_imports_say_where_to_turn_them_off(client, world):
    body = client.get("/api/registry/roster/devin/inventory").json()
    assert _rows(body, "mcp")["imported"]["toggle"] == {"available": False, "reason": "Imported from Claude Code. Turn it off there."}
    response = _put(client, "devin", "servers", "imported", False)
    assert response.status_code == 409
    assert not [args for exe, args in world["cli"].calls if args[:2] == ("mcp", "disable")]


@pytest.mark.human_api
def test_an_unknown_name_is_refused_before_any_command_runs(client, world):
    response = _put(client, "agy", "servers", "nope", False)
    assert response.status_code == 404
    assert not [args for _, args in world["cli"].calls if "nope" in args]
    assert "nope" not in (world["home"] / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8")


@pytest.mark.human_api
def test_an_antigravity_plugin_server_points_to_the_plugin_switch(client, world):
    response = _put(client, "agy", "servers", "pack-server", False)
    assert (response.status_code, response.json()["detail"]) == (409, "Turn the pack plugin off under Plugins")


@pytest.mark.human_api
@pytest.mark.parametrize("agent", ["cursor", "gemini", "dsh", "deepseek"])
def test_agents_without_a_global_switch_are_refused_with_the_reason(client, world, agent):
    response = _put(client, agent, "servers", "probe", False)
    assert response.status_code == 409 and response.json()["detail"]
    assert world["cli"].calls == []


# ── 쓰기 안전 ─────────────────────────────────────────────────────────────────

@pytest.mark.human_api
def test_a_change_that_does_not_take_effect_puts_the_file_back(client, world):
    path = world["xdg"] / "opencode" / "opencode.json"
    before = path.read_bytes()
    world["cli"].opencode_ignores_files = True
    response = _put(client, "opencode", "servers", "probe", False)
    assert response.status_code == 409
    assert response.json()["detail"].startswith("The change did not take effect")
    assert path.read_bytes() == before
    assert [p.read_bytes() for p in _backups(world, "opencode")] == [before]


@pytest.mark.human_api
def test_a_file_change_that_cannot_be_read_back_is_kept_and_reported_unverified(client, world, caplog):
    path = world["codex"] / "config.toml"
    world["cli"].succeed[("codex", ("mcp", "list", "--json"))] = 1                           # 스위치 앞의 읽기만 된다
    with caplog.at_level("WARNING", logger="nabla.harness_inventory"):
        response = _put(client, "codex", "servers", "cad-ir", False)
    assert response.status_code == 200, response.text
    assert response.json()["note"] == "Saved, but Nabla could not read Codex's setup back: Tool check timed out. Try again."
    assert "`codex mcp list` timed out after 20 s" in caplog.text
    assert tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]["cad-ir"]["enabled"] is False
    assert [json.loads(r["detail"])["result"] for r in _audit(world)] == ["unverified"]


@pytest.mark.human_api
def test_a_command_change_that_cannot_be_read_back_is_reported_unverified_not_no_effect(client, world):
    world["cli"].succeed[("claude", ("plugin", "list", "--json"))] = 1
    response = _put(client, "claude", "plugins", "figma@claude-plugins-official", True)
    assert response.status_code == 200, response.text
    assert response.json()["note"].startswith("Saved, but Nabla could not read Claude Code's setup back: ")
    assert world["cli"].claude_plugins["figma@claude-plugins-official"] is True
    assert [json.loads(r["detail"])["result"] for r in _audit(world)] == ["unverified"]


@pytest.mark.human_api
def test_a_row_that_is_gone_after_the_change_is_reported_unverified_and_kept(client, world):
    path = world["xdg"] / "opencode" / "opencode.json"
    real = world["cli"].opencode

    def then_drop(args, env):
        out = real(args, env)
        world["cli"].opencode_drops_all = True
        return out

    world["cli"].opencode = then_drop
    response = _put(client, "opencode", "servers", "probe", False)
    assert response.status_code == 200, response.text
    assert response.json()["note"] == "Saved, but Nabla could not read OpenCode's setup back: it no longer lists a server named probe"
    assert json.loads(path.read_text(encoding="utf-8"))["mcp"]["probe"]["enabled"] is False


@pytest.mark.human_api
def test_backups_keep_the_newest_twenty(client, world):
    for i in range(11):
        assert _put(client, "droid", "servers", "probe", False).status_code == 200
        assert _put(client, "droid", "servers", "probe", True).status_code == 200
    names = [p.name for p in _backups(world, "droid")]
    assert len(names) == 20 and names == sorted(names)


@pytest.mark.human_api
def test_a_linked_settings_file_is_refused_and_stays_a_link(client, world, tmp_path):
    target = _json(tmp_path / "elsewhere" / "settings.json", {"theme": "dark"})
    link = world["claude"] / "settings.json"
    try:
        link.symlink_to(target)
    except OSError as e:
        pytest.skip(f"this machine can't make a file link: {e}")
    before = target.read_bytes()
    response = _put(client, "claude", "servers", "figma", False)
    assert (response.status_code, response.json()["detail"]) == (409, "This file is a link. Change it where it points.")
    assert link.is_symlink() and target.read_bytes() == before
    assert _backups(world, "claude") == []


@pytest.mark.human_api
def test_a_read_only_settings_file_is_refused_without_leaving_a_temp_file(client, world):
    import stat

    path = world["home"] / ".factory" / "mcp.json"
    before = path.read_bytes()
    path.chmod(stat.S_IREAD)
    try:
        response = _put(client, "droid", "servers", "probe", False)
        assert response.status_code == 409 and "read-only" in response.json()["detail"]
        assert path.read_bytes() == before
        assert sorted(p.name for p in path.parent.iterdir()) == ["mcp.json", "settings.json"]
        assert _backups(world, "droid") == []
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)


@pytest.mark.human_api
@pytest.mark.parametrize("raw", [b'{\n  "big": 1e400\n}\n', b'{\n  "k": "\\ud800"\n}\n'], ids=["overflow", "lone-surrogate"])
def test_a_json_value_that_cannot_be_written_back_exactly_is_refused(client, world, raw):
    path = world["claude"] / "settings.json"
    path.write_bytes(raw)
    response = _put(client, "claude", "servers", "figma", False)
    assert response.status_code == 409 and "settings.json" in response.json()["detail"]
    assert path.read_bytes() == raw


@pytest.mark.human_api
def test_a_write_that_lands_while_nabla_backs_up_is_kept(client, world, monkeypatch):
    from backend.harness_inventory import write

    path = world["home"] / ".factory" / "mcp.json"
    real, seen = write._backup, []

    def backup_then_another_writer(agent_id, target, data):
        made = real(agent_id, target, data)
        if not seen:
            seen.append(target)
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc["mcpServers"]["added-by-droid"] = {"command": "node"}
            _json(path, doc)
        return made

    monkeypatch.setattr(write, "_backup", backup_then_another_writer)
    response = _put(client, "droid", "servers", "probe", False)
    assert response.status_code == 200, response.text
    servers = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["probe"]["disabled"] is True and "added-by-droid" in servers


@pytest.mark.human_api
def test_a_file_that_keeps_changing_is_left_to_the_other_writer(client, world, monkeypatch):
    from backend.harness_inventory import write

    path = world["home"] / ".factory" / "mcp.json"
    real = write._read

    def busy(target):
        got = real(target)
        if Path(target) == path:
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc.setdefault("touched", 0)
            doc["touched"] += 1
            _json(path, doc)
        return got

    monkeypatch.setattr(write, "_read", busy)
    response = _put(client, "droid", "servers", "probe", False)
    assert response.status_code == 409 and "kept changing" in response.json()["detail"]
    assert "disabled" not in json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["probe"]


# ── 문과 기록 ─────────────────────────────────────────────────────────────────

def test_a_machine_token_cannot_switch_tools(client, world):
    before = (world["home"] / ".factory" / "mcp.json").read_bytes()
    for kind, name in (("servers", "probe"), ("plugins", "probe-plug")):
        assert _put(client, "droid", kind, name, False).status_code == 403
    assert (world["home"] / ".factory" / "mcp.json").read_bytes() == before


@pytest.mark.human_api
@pytest.mark.parametrize("body", [{"enabled": "false"}, {}, {"enabled": False, "name": "x"}, ["enabled"], None])
def test_only_the_enabled_field_is_taken(client, world, body):
    assert client.put("/api/registry/roster/droid/inventory/servers/probe", json=body).status_code == 400
    assert _backups(world, "droid") == []


@pytest.mark.human_api
def test_unknown_agents_are_not_found(client, world):
    assert _put(client, "ghost", "servers", "probe", False).status_code == 404


@pytest.mark.human_api
def test_each_change_writes_one_audit_row_without_paths_or_values(client, world):
    assert _put(client, "droid", "servers", "probe", False).status_code == 200
    assert _put(client, "droid", "servers", "probe", False).status_code == 200            # 이미 꺼졌다 - 아무것도 쓰지 않는다
    rows = _audit(world)
    assert len(rows) == 1 and len(_backups(world, "droid")) == 1
    detail = json.loads(rows[0]["detail"])
    assert detail == {"agent_id": "droid", "kind": "server", "item": "probe", "enabled": False, "result": "changed",
                      "method": detail["method"]}
    text = json.dumps(rows[0])
    assert str(world["home"]) not in text and "~/" not in text and "node" not in text


def test_the_switch_routes_are_host_only():
    from backend.route_capabilities import HOST, ROUTE_CAPABILITIES

    for tail in ("servers/{name}", "plugins/{plugin_id}"):
        assert ROUTE_CAPABILITIES[("PUT", f"/api/registry/roster/{{agent_id}}/inventory/{tail}")] is HOST


# ── 2차 검토(r2)의 막음 ──────────────────────────────────────────────────────────

@pytest.mark.human_api
def test_hermes_with_yaml_aliases_has_no_switch_and_a_put_changes_nothing(client, world):
    """앵커가 붙은 한 자리를 고치면 별칭마다 같이 바뀐다 - 그 파일의 서버 줄은 누르기 전에 잠기고, 눌러도 파일은 그대로다."""
    text = "mcp_servers:\n  a: &s\n    command: node\n    enabled: true\n  b: *s\n"
    path = _write(world["hermes"] / "config.yaml", text)
    servers = _rows(client.get("/api/registry/roster/hermes/inventory").json(), "mcp")
    assert servers["a"]["toggle"]["available"] is False and "aliases" in servers["a"]["toggle"]["reason"]
    response = _put(client, "hermes", "servers", "a", False)
    assert response.status_code == 409 and "aliases" in response.json()["detail"]
    assert path.read_text(encoding="utf-8") == text
    assert _backups(world, "hermes") == []


@pytest.mark.human_api
def test_a_hard_linked_config_is_refused_and_both_names_keep_their_content(client, world):
    path = world["pi"] / "mcp.json"
    twin = world["pi"] / "mcp-twin.json"
    os.link(path, twin)
    before = path.read_bytes()
    response = _put(client, "pi", "servers", "probe", False)
    assert response.status_code == 409 and "hard link" in response.json()["detail"]
    assert path.read_bytes() == before and twin.read_bytes() == before
    assert os.stat(path).st_nlink == 2


def test_two_rows_with_one_plugin_id_have_no_switch_up_front(client, world, monkeypatch):
    """같은 플러그인이 사용자 · 프로젝트 범위에 둘 다 깔리면 `claude plugin list --json` 은 같은 id 의 줄 둘을 낸다 - 라우트가 가를 수 없어 둘 다 잠근다."""
    from backend.harness_inventory import claude

    rows = [{"id": "demo@mkt", "version": "1.0.0", "scope": scope, "enabled": True} for scope in ("user", "project")]
    monkeypatch.setattr(claude, "_plugin_rows", lambda ctx: rows)
    items = client.get("/api/registry/roster/claude/inventory").json()["plugins"]["items"]
    demo = [p for p in items if p["id"] == "demo@mkt"]
    assert len(demo) == 2
    assert all(p["toggle"]["available"] is False and "more than one plugin with the id demo@mkt" in p["toggle"]["reason"]
               for p in demo)

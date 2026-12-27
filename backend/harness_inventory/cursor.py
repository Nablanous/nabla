"""Cursor Agent — 설정 층은 `~/.cursor/mcp.json`, 플러그인은 Cursor 가 들여오는 Claude Code 플러그인과 `~/.cursor/plugins/local`,
연결 확인은 `cursor-agent mcp list`(2026.10.01, 2026-10-28 이 기계 실측과 번들 `index.js`).

- 사용자 `mcp.json` 은 `os.homedir()` 기준이라 USERPROFILE 만 따른다(HOME · `CURSOR_CONFIG_DIR` 는 안 옮긴다). 꺼짐
  (`mcp-disabled.json`)과 승인(`mcp-approvals.json`)은 `~/.cursor/projects/<폴더>/` 의 폴더별 상태라 사용자 범위에는 없다 —
  그래서 설정 층의 줄은 모두 `configured` 다.
- 플러그인 목록 명령이 없다(`plugin` 아래는 `marketplace` 뿐). 번들 코드가 Claude Code 의 `~/.claude/plugins/installed_plugins.json`
  을 읽어, 사용자 범위 설치이고 `~/.claude/settings.json` 의 `enabledPlugins[id]` 가 정확히 `true` 인 것만 싣는다. 이 경로도
  홈 기준이라 `CLAUDE_CONFIG_DIR` 를 보지 않는다. `settings.local.json` 은 작업 폴더의 `.claude/` 에서만 읽히므로 사용자 범위에서는
  읽지 않는다. 마켓 캐시(`~/.cursor/plugins/cache`)는 켜짐이 계정 쪽에서 정해져 확인할 수 없으니 설치로 그리지 않는다.
- 플러그인이 낸 MCP 서버는 `mcp list` 에 안 나온다. 그래서 플러그인 줄의 `mcp` 에 그 플러그인 폴더 `.mcp.json` 의 이름만 싣는다 —
  에이전트 세션에서 실제로 붙는지는 모델 호출이 필요해 확인하지 못했다.
- `mcp list` 는 사용자 범위 stdio 서버를 띄우고 HTTP 서버에 붙는다. 서버가 실패해도 종료 코드 0 이고 줄마다 `<이름>: <상태>` 뿐이라
  전송 · 대상은 설정 파일에서 이름으로 붙인다. 매달린 서버 하나가 60초쯤 먹어 한도를 90초로 둔다.
- `cursor` 는 편집기 실행기라 `cursor mcp list` 는 창을 연다. 연결 확인은 `cursor-agent` 일 때만 띄운다. `.cmd` shim 은
  `run_sync` → `_winexec._cursor_unwrap` 이 번들 node 로 편다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from backend.executor.adapters.cli_common import strip_ansi
from backend.harness_inventory import safe
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of

NAME = "Cursor Agent"
# 외부 에이전트 어댑터(ExternalCLIAdapter)는 격리 모드에서도 HOME 을 옮기지 않는다(D62) — 개인 MCP 가 그대로 붙는다
ISOLATION_STRIPS_MCP = False

MCP = Method("Read ~/.cursor/mcp.json (user scope)")
PLUGINS = Method("Read ~/.claude/plugins/installed_plugins.json with ~/.claude/settings.json "
                 "(Claude Code plugins Cursor imports) and ~/.cursor/plugins/local")
LIVE = Method("`cursor-agent mcp list` (starts each user-scope server to check it)", live=True)
# D693 - 끄기는 폴더마다의 `mcp-disabled.json` 뿐이고, 플러그인은 Claude Code 의 설정을 들여온 것이다
SET_MCP = None
SET_PLUGIN = None
NO_SWITCH = "Cursor Agent turns tools off per project folder only, so it has no switch for all of Cursor"

_PLUGIN_MCP_FILES = (".mcp.json", "mcp.json")
_LINE = re.compile(r"^(?P<name>.+?): (?P<status>ready|requires_authentication|loading|disabled"
                   r"|not loaded \(needs approval\)|Error: .*)$")
_ANY_LINE = re.compile(r"^(?P<name>[^:]+): (?P<status>\S.*)$")


def _args(spec: dict) -> list:
    return spec["args"] if isinstance(spec.get("args"), list) else []


def _server(name: str, spec: dict, *, status: str = "configured", detail: Optional[str] = None) -> Server:
    return Server(name=name, transport=transport_of(spec.get("type"), command=spec.get("command"), url=spec.get("url")),
                  target=safe.target(command=spec.get("command"), args=_args(spec), url=spec.get("url")),
                  source="user", status=status, detail=detail)


def _configured(ctx: Ctx) -> dict[str, dict]:
    path = ctx.home / ".cursor" / "mcp.json"
    data = ctx.read_json(path)
    if data is None:
        return {}
    servers = data.get("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise InventoryError(f"{ctx.label(path)} has no `mcpServers` object")
    return {str(n): s if isinstance(s, dict) else {} for n, s in servers.items()}


def mcp(ctx: Ctx) -> list[Server]:
    return [_server(name, spec) for name, spec in _configured(ctx).items()]


def _plugin_mcp(ctx: Ctx, root: object) -> tuple[str, ...]:
    if not isinstance(root, str) or not Path(root).is_absolute():
        return ()
    for name in _PLUGIN_MCP_FILES:
        try:
            data = ctx.read_json(Path(root) / name)
        except InventoryError:
            continue        # 플러그인 하나의 깨진 파일 때문에 플러그인 목록을 잃지 않는다
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if isinstance(servers, dict):
            return tuple(sorted(str(n) for n in servers))
    return ()


def _claude_plugins(ctx: Ctx) -> list[Plugin]:
    base = ctx.home / ".claude"
    data = ctx.read_json(base / "plugins" / "installed_plugins.json")
    rows = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(rows, dict):
        return []
    settings = ctx.read_json(base / "settings.json")
    switches = settings.get("enabledPlugins") if isinstance(settings, dict) else None
    switches = switches if isinstance(switches, dict) else {}
    out = []
    for ident, installs in rows.items():
        user = next((r for r in installs if isinstance(r, dict) and r.get("scope") == "user"), None) \
            if isinstance(installs, list) else None
        if user is None:
            continue        # 프로젝트 범위 설치는 그 폴더에서만 실린다
        out.append(Plugin(name=str(ident).split("@", 1)[0], version=str(user["version"]) if user.get("version") else None,
                          enabled=switches.get(ident) is True, source="imported from Claude Code",
                          mcp=_plugin_mcp(ctx, user.get("installPath"))))
    return out


def _local_plugins(ctx: Ctx) -> list[Plugin]:
    root = ctx.home / ".cursor" / "plugins" / "local"
    try:
        folders = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return []
    # 이 폴더의 플러그인은 켜고 끄는 스위치 없이 모두 실린다(번들 코드의 loadUserLocalPlugins)
    return [Plugin(name=p.name, enabled=True, source="~/.cursor/plugins/local", mcp=_plugin_mcp(ctx, str(p)))
            for p in folders]


def plugins(ctx: Ctx) -> list[Plugin]:
    return _claude_plugins(ctx) + _local_plugins(ctx)


def _status(text: str) -> tuple[str, Optional[str]]:
    if text == "ready":
        return "connected", None
    if text == "requires_authentication":
        return "needs_auth", None
    if text == "disabled":
        return "disabled", None
    if text.startswith("not loaded"):
        return "pending", "Not approved for this folder yet"
    if text == "loading":
        return "unknown", "Still starting when the check ended"
    if text.startswith("Error:"):
        return "failed", safe.reason(text[len("Error:"):])
    return "unknown", safe.reason(text)


def live(ctx: Ctx) -> list[Server]:
    if (safe.exe_name(ctx.command) or "").lower() != "cursor-agent":
        raise InventoryError("The connection check runs only through the `cursor-agent` command")
    text = strip_ansi(ctx.run("mcp", "list", timeout=90, extra_env={"NO_OPEN_BROWSER": "1"}))
    try:
        known = _configured(ctx)
    except InventoryError:
        known = {}          # 설정 층이 그 이유를 보인다 — 연결 결과까지 잃지 않는다
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        m = _LINE.match(line)
        if m is None:
            # 모르는 상태 글은 설정에 있는 이름일 때만 줄로 받는다 — 다른 안내 줄을 서버로 만들지 않게
            m = _ANY_LINE.match(line)
            if m is None or m["name"].strip() not in known:
                continue
        name = m["name"].strip()
        status, detail = _status(m["status"].strip())
        spec = known.get(name)
        out.append(_server(name, spec, status=status, detail=detail) if spec is not None
                   else Server(name=name, status=status, detail=detail))
    return out

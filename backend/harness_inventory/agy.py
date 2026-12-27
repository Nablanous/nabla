"""Antigravity(agy) — 실행 파일을 한 번도 띄우지 않고 설정 파일만 읽는다.

Antigravity 약관은 소비자 요금제에서 다른 앱이 agy 를 감싸 부리는 것을 막는다(`registry/harness_capabilities.json` 의 `blocked`).
`agy mcp list` · `agy plugin list --json` 은 네트워크도 계정도 쓰지 않지만(1.3.4, 2026-10-28 실측) 띄우는 것 자체가 감싸기로 읽힐 수
있어 여기서는 부르지 않는다. 대신 그 두 명령이 읽는 파일을 같은 규칙으로 읽는다. 쓰기는 다르다 — Apps 의 더하기 · 빼기는 2026-11-05
owner 결정으로 `agy mcp add` · `agy mcp remove` 를 돌린다(`native_apps`, D583 의 6). 읽기는 그대로 이 파일 읽기다.

- MCP — `~/.gemini/config/mcp_config.json` 의 `mcpServers`. 종류는 저장되지 않아 `url`(옛 키 `serverUrl`)이 있으면 http, 없으면
  stdio 다. `"disabled": true` 는 CLI 목록도 disabled 로 낸다. Gemini CLI 의 `~/.gemini/settings.json` 은 agy 가 읽지 않는다.
- 플러그인 — `~/.gemini/config/plugins/<폴더>/plugin.json` 이 있는 폴더. 이름은 폴더 이름이고 켜짐은 `config.json` 의
  `plugins.<폴더>.enabled` 가 정한다(없으면 켜짐). 매니페스트의 `"disabled": true` 는 CLI 목록이 무시하는데 번들 문서는 꺼진 채
  온다고 적는다 — 둘이 어긋나 그 경우만 모름(None)으로 둔다. 플러그인의 `mcp_config.json` 서버는 MCP 목록에도 싣는다. CLI 는 그
  파일이 깨져 있으면 조용히 빼지만 여기서는 MCP 구역의 오류 한 줄로 알린다.
- 도구 수 — `~/.gemini/antigravity-cli/mcp/<서버>/*.json` 은 세션이 그 서버에 붙었을 때 남긴 도구 캐시다. 파일 수와 가장 새 수정
  날짜만 보고 내용은 열지 않는다. 옆의 `antigravity-cli/log/` 는 파일이 수만 개라 건드리지 않는다.

격리 모드의 agy 는 `~/.gemini/antigravity-cli` 만 복사한 격리 홈으로 돌아 `~/.gemini/config` 가 없다 — MCP 도 플러그인도 0 이다.
"""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Optional

from backend.harness_inventory import safe, switches, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server

NAME = "Antigravity"
ISOLATION_STRIPS_MCP = True
LIVE = None
# D693 - 켜고 끄기는 Apps 의 더하기 · 빼기(D583 의 6)와 같은 문의 설정 명령이다. 모르는 이름에도 0 으로 끝나며 빈 항목을 만들어,
# 이름은 지금 목록의 사용자 서버만 받는다(`switches.set_enabled`)
SET_MCP = Method("`agy mcp disable` or `agy mcp enable`")
SET_PLUGIN = Method("`agy plugin disable` or `agy plugin enable`")

_FOLDER_NAME = re.compile(r"^(?!\.+$)[A-Za-z0-9_.@-]{1,64}$")
_VERSION = re.compile(r"^[\w.+-]{1,40}$")


def _home(ctx: Ctx) -> Path:
    return ctx.env_path("USERPROFILE") or ctx.env_path("HOME") or ctx.home


def _config_dir(ctx: Ctx) -> Path:
    return _home(ctx) / ".gemini" / "config"


def MCP(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(_config_dir(ctx) / 'mcp_config.json')} and each plugin's mcp_config.json (agy is not run)")


def PLUGINS(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(_config_dir(ctx) / 'plugins')} and config.json (agy is not run)")


def _plugin_dirs(ctx: Ctx) -> list[Path]:
    try:
        return sorted(p for p in (_config_dir(ctx) / "plugins").iterdir() if (p / "plugin.json").is_file())
    except OSError:
        return []


def _switches(ctx: Ctx) -> dict:
    data = ctx.read_json(_config_dir(ctx) / "config.json")
    table = data.get("plugins") if isinstance(data, dict) else None
    return table if isinstance(table, dict) else {}


def _quiet_json(ctx: Ctx, path: Path) -> object:
    """플러그인 구역에서 쓴다 — 깨진 파일 이름은 MCP 구역이 오류로 보이니 여기서는 없는 셈 친다."""
    try:
        return ctx.read_json(path)
    except InventoryError:
        return None


def _enabled(ctx: Ctx, folder: Path, switched: dict) -> Optional[bool]:
    entry = switched.get(folder.name)
    if isinstance(entry, dict) and isinstance(entry.get("enabled"), bool):
        return entry["enabled"]
    manifest = _quiet_json(ctx, folder / "plugin.json")
    return None if isinstance(manifest, dict) and manifest.get("disabled") is True else True


def _servers(ctx: Ctx, path: Path, source: str, *, plugin_off: bool = False) -> list[Server]:
    data = ctx.read_json(path)
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    out = []
    for name, spec in servers.items() if isinstance(servers, dict) else ():
        spec = spec if isinstance(spec, dict) else {}
        url = spec.get("url") or spec.get("serverUrl")
        args = spec.get("args") if isinstance(spec.get("args"), list) else ()
        off = spec.get("disabled") is True
        out.append(Server(name=str(name), transport="http" if url else "stdio",
                          target=safe.target(command=spec.get("command"), args=args, url=url), source=source,
                          status="disabled" if off or plugin_off else "configured",
                          detail="Its plugin is turned off" if plugin_off and not off else None))
    return out


def _tools_seen(ctx: Ctx, server: Server) -> Server:
    if not _FOLDER_NAME.match(server.name):
        return server
    try:
        stamps = [p.stat().st_mtime for p in (_home(ctx) / ".gemini" / "antigravity-cli" / "mcp" / server.name).glob("*.json")
                  if p.is_file()]
    except OSError:
        return server
    if not stamps:
        return server
    day = datetime.fromtimestamp(max(stamps)).date().isoformat()
    return replace(server, tools=len(stamps),
                   detail=server.detail or f"Tools last seen in an Antigravity session on {day}")


def mcp(ctx: Ctx) -> list[Server]:
    out = _servers(ctx, _config_dir(ctx) / "mcp_config.json", "user")
    switched = _switches(ctx)
    for folder in _plugin_dirs(ctx):
        out += _servers(ctx, folder / "mcp_config.json", f"plugin {folder.name}",
                        plugin_off=_enabled(ctx, folder, switched) is False)
    return [_tools_seen(ctx, s) for s in out]


def plugins(ctx: Ctx) -> list[Plugin]:
    switched = _switches(ctx)
    out = []
    for folder in _plugin_dirs(ctx):
        manifest, servers = _quiet_json(ctx, folder / "plugin.json"), _quiet_json(ctx, folder / "mcp_config.json")
        version = manifest.get("version") if isinstance(manifest, dict) else None
        table = servers.get("mcpServers") if isinstance(servers, dict) else None
        out.append(Plugin(name=folder.name, enabled=_enabled(ctx, folder, switched),
                          version=version if isinstance(version, str) and _VERSION.match(version) else None,
                          mcp=tuple(sorted(str(n) for n in table)) if isinstance(table, dict) else ()))
    return out


def _env(ctx: Ctx) -> dict[str, str | None]:
    """agy 를 부르는 모든 자리가 지나는 자기 업데이트 끄기(`cli_common.agy_env`) - 그 에이전트 환경에 없는 것만 더한다."""
    from backend.executor.adapters.cli_common import agy_env

    return {k: v for k, v in agy_env(dict(ctx.env)).items() if ctx.env.get(k) != v}


def refuse_mcp(ctx: Ctx, server: Server) -> str | None:
    return switches.plugin_refusal(server.source) or write.name_refusal(server.name)


def set_mcp(ctx: Ctx, server: Server, enabled: bool) -> None:
    write.run(ctx, "mcp", "enable" if enabled else "disable", server.name, names=(server.name,), extra_env=_env(ctx))


def refuse_plugin(ctx: Ctx, plugin: Plugin) -> str | None:
    return write.name_refusal(plugin.name)


def set_plugin(ctx: Ctx, plugin: Plugin, enabled: bool) -> None:
    write.run(ctx, "plugin", "enable" if enabled else "disable", plugin.name, names=(plugin.name,), extra_env=_env(ctx))

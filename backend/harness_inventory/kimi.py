"""Kimi — 목록 명령이 없어서(2.2.0 의 `kimi mcp --help` 는 최상위 도움말로 떨어진다) Kimi 가 읽는 파일을 직접 읽는다.

사용자 층은 `<KIMI_CODE_HOME 또는 ~/.kimi-code>\\mcp.json` 의 `mcpServers` 하나다(사용자 범위만 — 프로젝트 `.mcp.json` ·
`.kimi-code/mcp.json` 은 읽지 않는다). `config.toml` 에는 서버 정의가 없다. 켜진 플러그인(`plugins\\installed.json` 의
`enabled`, 매니페스트를 읽을 수 있는 것 — Kimi 의 `state == "ok"`)의 매니페스트 `mcpServers` 를 더하고, 이름은 Kimi 가 쓰는
`plugin-<id>:<서버>` 로 적는다. 아래 규칙은 설치본 바이너리의 `readMcpJson` · `parseManifest` · `isMcpServerEnabled` 를 따른 것이다.

연결 상태는 TUI · ACP 의 `/mcp` 에만 있고 그 길은 프롬프트 세션이라 싣지 않는다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from backend.harness_inventory import safe
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of

NAME = "Kimi"
ISOLATION_STRIPS_MCP = True
LIVE = None
# D693 - Kimi 문서의 `enabled` 칸(`mcp.json` · `plugins/installed.json`)은 이 PC 에서 Kimi 가 따르는지 재지 못했다(2.4.1). 잰 뒤에 연다
SET_MCP = None
SET_PLUGIN = None
NO_SWITCH = "Nabla could not confirm that Kimi honors this setting."

_SOURCE_KIND = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def _home(ctx: Ctx) -> Path:
    return ctx.env_path("KIMI_CODE_HOME") or ctx.home / ".kimi-code"


def _installed(ctx: Ctx) -> Path:
    return _home(ctx) / "plugins" / "installed.json"


def MCP(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(_home(ctx) / 'mcp.json')} (user scope) and plugin servers from "
                  f"{ctx.label(_installed(ctx))}")


def PLUGINS(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(_installed(ctx))}")


def _server(name: str, spec: dict, source: str, enabled: bool) -> Server:
    return Server(name=name, transport=transport_of(spec.get("transport"), command=spec.get("command"), url=spec.get("url")),
                  target=safe.target(command=spec.get("command"), args=spec.get("args") or (), url=spec.get("url")),
                  source=source, status="configured" if enabled else "disabled")


def _records(ctx: Ctx) -> list[dict]:
    path = _installed(ctx)
    data = ctx.read_json(path)
    if data is None:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("plugins"), list):
        raise InventoryError(f"{ctx.label(path)} has no `plugins` list")
    return [r for r in data["plugins"] if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"]]


def _manifest(ctx: Ctx, record: dict) -> Optional[dict]:
    """`kimi.plugin.json` 이 있으면 그것, 없으면 `.kimi-plugin/plugin.json`. 못 읽거나 `name` 이 없으면 None(Kimi 의 state "error")."""
    root = record.get("root")
    if not isinstance(root, str) or not root:
        return None
    try:
        path = next((p for p in (Path(root) / "kimi.plugin.json", Path(root) / ".kimi-plugin" / "plugin.json")
                     if p.is_file()), None)
        data = ctx.read_json(path) if path else None
    except (OSError, InventoryError):
        return None
    ok = isinstance(data, dict) and isinstance(data.get("name"), str) and data["name"].strip()
    return data if ok else None


def _specs(manifest: Optional[dict]) -> dict[str, dict]:
    raw = (manifest or {}).get("mcpServers")
    if not isinstance(raw, dict):
        return {}
    return {str(n).strip(): s for n, s in raw.items() if str(n).strip() and isinstance(s, dict)}


def _plugin_servers(ctx: Ctx) -> list[Server]:
    out = []
    for record in _records(ctx):
        if record.get("enabled") is not True or record.get("state", "ok") != "ok":
            continue
        caps = (record.get("capabilities") or {}).get("mcpServers") if isinstance(record.get("capabilities"), dict) else None
        for name, spec in _specs(_manifest(ctx, record)).items():
            cap = caps.get(name) if isinstance(caps, dict) else None
            on = cap["enabled"] if isinstance(cap, dict) and isinstance(cap.get("enabled"), bool) else spec.get("enabled") is not False
            out.append(_server(f"plugin-{record['id']}:{name}", spec, f"plugin {record['id']}", on))
    return out


def mcp(ctx: Ctx) -> list[Server]:
    path = _home(ctx) / "mcp.json"
    data = ctx.read_json(path)
    servers = {} if data is None else data.get("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict) or not all(isinstance(s, dict) for s in servers.values()):
        raise InventoryError(f"{ctx.label(path)} has no valid `mcpServers` object")
    out = [_server(str(n), s, "user", s.get("enabled") is not False) for n, s in servers.items()]
    try:
        out += _plugin_servers(ctx)
    except InventoryError:
        pass       # 플러그인 구역이 그 이유를 보인다 — 사용자 서버까지 잃지 않는다
    return out


def plugins(ctx: Ctx) -> list[Plugin]:
    out = []
    for record in _records(ctx):
        manifest = _manifest(ctx, record) or {}
        version = manifest.get("version")
        kind = record.get("source")
        out.append(Plugin(name=record["id"], version=version if isinstance(version, str) and version else None,
                          enabled=record["enabled"] if isinstance(record.get("enabled"), bool) else None,
                          source=kind if isinstance(kind, str) and _SOURCE_KIND.match(kind) else None,
                          mcp=tuple(sorted(_specs(manifest)))))
    return out

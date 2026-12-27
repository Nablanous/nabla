"""Pi — 설정 파일만 읽는다. `pi` 는 띄우지 않는다.

`pi mcp list` 는 조회가 아니라 실행이다 — 켜진 서버를 모두 띄워 붙어 본다(1.4.0, 2026-11-23 임시 홈 실측). 그래서 그 명령이 읽는 파일을
직접 읽는다. 폴더는 `PI_CODING_AGENT_DIR`, 없으면 `~/.pi/agent` 다. 그 안의 `auth.json` 은 자격 증명이라 열지 않는다.

- MCP — `mcp.json` 의 `mcpServers`. `"enabled": false` 면 `pi mcp list --json` 도 `state: "disabled"` 로 낸다(같은 실측). 키가 없으면 켜짐이다.
- 플러그인 — Prime Agent 가 이 CLI 의 갈래라 같은 규칙이다: `settings.json` 의 `packages` 와 자동 발견 확장 `extensions/*.ts` · `extensions/*/index.ts`,
  이름만(`prime_agent` 의 읽기를 그대로 쓴다). 패키지 자원을 켜고 끄는 길은 TUI(`pi config`)뿐이다.

Pi 는 Nabla 에서 사용자 홈 그대로 돈다(전용 어댑터가 없어 `ExternalCLIAdapter`) — 격리 모드 실행도 이 MCP 를 받는다.
"""
from __future__ import annotations

from pathlib import Path

from backend.harness_inventory import prime_agent, safe, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of
from backend.harness_inventory.write import Edited

NAME = "Pi"
ISOLATION_STRIPS_MCP = False
LIVE = None
# D693 - 끄는 명령이 없어(`pi mcp` 는 확인 · 로그인뿐) `mcp.json` 의 `enabled` 를 고친다(1.4.0 임시 홈 실측)
SET_MCP = Method("Sets `enabled` for the server in Pi's mcp.json")
SET_PLUGIN = None
NO_SWITCH = "Pi turns packages on and off only in its own `pi config` screen"


def _dir(ctx: Ctx) -> Path:
    return ctx.env_path("PI_CODING_AGENT_DIR") or ctx.home / ".pi" / "agent"


def _mcp_file(ctx: Ctx) -> Path:
    return _dir(ctx) / "mcp.json"


def MCP(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(_mcp_file(ctx))} (pi is not run: `pi mcp list` starts each server)")


def PLUGINS(ctx: Ctx) -> Method:
    return Method(f"Read `packages` in {ctx.label(_dir(ctx) / 'settings.json')} and {ctx.label(_dir(ctx) / 'extensions')} "
                  "(pi is not run)")


def mcp(ctx: Ctx) -> list[Server]:
    path = _mcp_file(ctx)
    data = ctx.read_json(path)
    if data is None:
        return []
    servers = data.get("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise InventoryError(f"{ctx.label(path)} has no `mcpServers` object")
    out = []
    for name, spec in servers.items():
        spec = spec if isinstance(spec, dict) else {}
        args = spec.get("args") if isinstance(spec.get("args"), list) else ()
        out.append(Server(name=str(name), transport=transport_of(spec.get("type"), command=spec.get("command"), url=spec.get("url")),
                          target=safe.target(command=spec.get("command"), args=args, url=spec.get("url")), source="user",
                          status="disabled" if spec.get("enabled") is False else "configured"))
    return out


def plugins(ctx: Ctx) -> list[Plugin]:
    data = ctx.read_json(_dir(ctx) / "settings.json")
    packages = data.get("packages") if isinstance(data, dict) else None
    out = [p for p in (prime_agent.package(i) for i in packages) if p] if isinstance(packages, list) else []
    return out + prime_agent.extensions(_dir(ctx) / "extensions")


def set_mcp(ctx: Ctx, server: Server, enabled: bool) -> Edited | None:
    return write.set_field(ctx, _mcp_file(ctx), ("mcpServers", server.name), "enabled", enabled)

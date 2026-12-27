"""Gemini CLI — 실행 파일을 띄우지 않고 사용자 `settings.json` 의 `mcpServers` 를 읽는다.

파일은 `<GEMINI_CLI_HOME 또는 홈>/.gemini/settings.json` 이다(`GEMINI_CLI_HOME` 은 Gemini CLI 의 사용자 설정 · 저장소 뿌리를 옮긴다).
전송은 키가 가른다 — `httpUrl` 은 streamable HTTP, `url` 은 SSE, `command` 는 stdio. `mcp.excluded` 에 든 이름과, `mcp.allowed` 목록이
있을 때 거기 없는 이름은 Gemini CLI 가 싣지 않으므로 꺼짐으로 그린다(2026-11-04 공식 configuration 문서). 사용자 범위만 읽는다 — 확장
(`extensions/`)이 낸 서버와 프로젝트 `.gemini/settings.json` 은 보지 않는다. 연결 확인 명령은 아직 싣지 않았다.

Nabla 는 gemini 를 격리 홈 없이 띄운다(전용 어댑터가 없어 `ExternalCLIAdapter.isolates_home = False`) — 격리 모드 실행도 이 MCP 를 받는다.
"""
from __future__ import annotations

from pathlib import Path

from backend.harness_inventory import safe
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Server, transport_of

NAME = "Gemini CLI"
ISOLATION_STRIPS_MCP = False
PLUGINS = None
LIVE = None
# D693 - `gemini mcp enable|disable` 은 문서에만 있고 이 PC 에 Gemini CLI 가 없어 재지 못했다
SET_MCP = None
SET_PLUGIN = None
NO_SWITCH = "Nabla hasn't checked Gemini CLI's switches on this computer yet"


def settings_file(ctx: Ctx) -> Path:
    return (ctx.env_path("GEMINI_CLI_HOME") or ctx.home) / ".gemini" / "settings.json"


def MCP(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(settings_file(ctx))} (user scope)")


def _names(value: object) -> set[str]:
    return {str(n) for n in value if isinstance(n, str)} if isinstance(value, list) else set()


def mcp(ctx: Ctx) -> list[Server]:
    path = settings_file(ctx)
    data = ctx.read_json(path)
    if data is None:
        return []
    servers = data.get("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise InventoryError(f"{ctx.label(path)} has no valid `mcpServers` object")
    gate = data.get("mcp") if isinstance(data.get("mcp"), dict) else {}
    excluded = _names(gate.get("excluded"))
    allowed = _names(gate.get("allowed")) if isinstance(gate.get("allowed"), list) else None
    out = []
    for name, spec in servers.items():
        spec = spec if isinstance(spec, dict) else {}
        url = spec.get("httpUrl") or spec.get("url")
        declared = "http" if spec.get("httpUrl") else "sse" if spec.get("url") else spec.get("type")
        args = spec["args"] if isinstance(spec.get("args"), list) else []
        off = str(name) in excluded or (allowed is not None and str(name) not in allowed)
        out.append(Server(name=str(name), transport=transport_of(declared, command=spec.get("command"), url=url),
                          target=safe.target(command=spec.get("command"), args=args, url=url), source="user",
                          status="disabled" if off else "configured"))
    return out

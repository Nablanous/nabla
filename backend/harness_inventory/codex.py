"""Codex — `codex mcp list --json` 과 `codex plugin list --json`. 둘 다 설정만 읽는다(0.165.0, 2026-10-28 실측 0.2 · 1.1초).

`mcp list --json` 은 텍스트 모드와 달리 stdio 서버의 `env` 값을 원문으로 낸다. 받는 자리에서 이름 · 전송 · 대상만 꺼내고
나머지는 버린다. 범위 표시가 없어 사용자 설정 · 플러그인이 낸 서버가 한 목록에 섞인다.

비대화형 연결 확인은 실험 기능인 `codex app-server` 의 `mcpServerStatus/list` 뿐이라 싣지 않는다(서버를 실제로 띄우고,
데스크톱 앱의 computer-use 런타임 서버까지 헤드리스로 띄운다). `CODEX_HOME` 이 임시 폴더 아래면 stderr 에 WARNING 이 붙지만
종료 코드는 0 이다 — 성패는 종료 코드로만 가른다.
"""
from __future__ import annotations

from pathlib import Path

from backend.harness_inventory import safe, write
from backend.harness_inventory.context import Ctx
from backend.harness_inventory.model import Method, Plugin, Server, transport_of
from backend.harness_inventory.write import Edited

NAME = "Codex"
ISOLATION_STRIPS_MCP = True

MCP = Method("`codex mcp list --json` (configured only)")
PLUGINS = Method("`codex plugin list --json`")
LIVE = None
# D693 - 끄는 명령이 없어 `config.toml` 의 `enabled` 한 줄을 고친다. 앱이 쓰고 주석이 있는 파일이라 그 줄만 바꾸고 `tomllib` 으로 증명한다(`write`)
SET_MCP = Method("Sets `enabled` under the server's table in Codex's config.toml")
SET_PLUGIN = Method("Sets `enabled` under the plugin's table in Codex's config.toml")


def config_file(ctx: Ctx) -> Path:
    return (ctx.env_path("CODEX_HOME") or ctx.home / ".codex") / "config.toml"


def mcp(ctx: Ctx) -> list[Server]:
    data = ctx.run_json("mcp", "list", "--json", timeout=20)
    out = []
    for row in data if isinstance(data, list) else []:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        spec = row.get("transport") if isinstance(row.get("transport"), dict) else {}
        enabled = row.get("enabled") is not False
        if not enabled:
            detail = safe.reason(row.get("disabled_reason"))
        elif str(row.get("auth_status") or "").replace("_", "").lower() == "notloggedin":
            detail = "Not signed in"
        else:
            detail = None
        out.append(Server(name=str(row["name"]),
                          transport=transport_of(spec.get("type"), command=spec.get("command"), url=spec.get("url")),
                          target=safe.target(command=spec.get("command"), args=spec.get("args") or (), url=spec.get("url")),
                          status="configured" if enabled else "disabled", detail=detail))
    return out


def plugins(ctx: Ctx) -> list[Plugin]:
    data = ctx.run_json("plugin", "list", "--json", timeout=30)
    rows = data.get("installed") if isinstance(data, dict) else None
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not (row.get("name") or row.get("pluginId")):
            continue
        name = str(row.get("name") or row.get("pluginId"))
        market = str(row["marketplaceName"]) if row.get("marketplaceName") else None
        out.append(Plugin(name=name, version=str(row["version"]) if row.get("version") else None,
                          enabled=row["enabled"] if isinstance(row.get("enabled"), bool) else None, source=market,
                          key=str(row.get("pluginId") or (f"{name}@{market}" if market else name))))
    return out


def refuse_mcp(ctx: Ctx, server: Server) -> str | None:
    """`mcp list --json` 은 플러그인이 낸 서버도 섞어 낸다 - `config.toml` 에 그 표가 없으면 고칠 자리가 없다. 표가 있어도 한 줄 편집이
    증명되지 않는 꼴(암묵 표 · 인라인 표 · 점 키)이면 스위치를 누르기 전에 같은 편집을 쓰지 않고 돌려 그 까닭을 낸다."""
    if write.toml_table(ctx, config_file(ctx), "mcp_servers", server.name) is None:
        return f"Codex reads this server from outside {ctx.label(config_file(ctx))}, so it has no switch here"
    set_mcp(ctx, server, server.status == "disabled", dry_run=True)
    return None


def set_mcp(ctx: Ctx, server: Server, enabled: bool, *, dry_run: bool = False) -> Edited | None:
    return write.edit_toml_bool(ctx, config_file(ctx), ("mcp_servers", server.name), "enabled", enabled, dry_run=dry_run)


def refuse_plugin(ctx: Ctx, plugin: Plugin) -> str | None:
    set_plugin(ctx, plugin, not plugin.enabled, dry_run=True)
    return None


def set_plugin(ctx: Ctx, plugin: Plugin, enabled: bool, *, dry_run: bool = False) -> Edited | None:
    """설치만 하고 표가 없는 플러그인이 있다 - 그때는 파일 끝에 그 표를 더한다(증명은 같다)."""
    return write.edit_toml_bool(ctx, config_file(ctx), ("plugins", plugin.key), "enabled", enabled, create=True, dry_run=dry_run)

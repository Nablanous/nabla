"""Claude Code — 설정 층은 `.claude.json` 의 사용자 범위 `mcpServers` 와 설치된 플러그인이 낸 서버, 연결 확인은 `claude mcp list`.

`claude mcp list` 는 조회가 아니라 실행이다. 등록된 stdio 서버를 모두 띄우고 HTTP 서버에 붙어 보며, 돌 때마다 설정 폴더의
`.credentials.json` · `mcp-needs-auth-cache.json` 을 다시 쓴다(2026-10-28, 2.1.312 실측). 그래서 연결 확인 층에만 둔다.
`--json` 이 없어 줄 정규식으로 읽고, 줄의 대상 칸은 인자를 원문으로 싣기 때문에 URL 의 origin 말고는 버린다.

`.claude.json` 의 `"disabled": true` 는 Claude Code 스키마가 아니어서 무시된다(같은 실측 — 그 키가 붙은 서버도 떴다). 그래서
여기서도 꺼짐으로 그리지 않는다. 사용자 범위에서 서버를 끄는 길은 `settings.json` 의 `deniedMcpServers`(`{"serverName": …}`) 하나다
(2.1.330, 2026-11-23 임시 홈 실측 — `claude mcp list` 에서 빠진다). 그 이름의 사용자 서버는 빼지 않고 꺼짐으로 그린다(D693 의 스위치가
켜 되돌릴 줄이 남게). claude.ai 커넥터는 설정 파일에 없고 연결 확인 결과에만 나온다.
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

from backend.executor.adapters.cli_common import strip_ansi
from backend.harness_inventory import safe, switches, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of
from backend.harness_inventory.write import Edited, SwitchError

NAME = "Claude Code"
ISOLATION_STRIPS_MCP = True


def _config_file(ctx: Ctx) -> Path:
    base = ctx.env_path("CLAUDE_CONFIG_DIR")
    return base / ".claude.json" if base else ctx.home / ".claude.json"


def settings_file(ctx: Ctx) -> Path:
    return (ctx.env_path("CLAUDE_CONFIG_DIR") or ctx.home / ".claude") / "settings.json"


def MCP(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(_config_file(ctx))} (user scope), `deniedMcpServers` in {ctx.label(settings_file(ctx))} "
                  "and `claude plugin list --json`")


PLUGINS = Method("`claude plugin list --json`")
LIVE = Method("`claude mcp list` (starts each server to check it)", live=True)
# D693 - 서버는 `deniedMcpServers` 만 사용자 범위 전역이다(`.claude.json` 의 `disabledMcpServers` 는 프로젝트마다다). 도는 Claude Code 가
# `.claude.json` 을 늘 다시 써서 그 파일은 쓰지 않는다. `settings.json` 은 Orca · bkit · figma 도 쓰는 파일이라 그 칸 하나만 병합한다
SET_MCP = Method("Adds or removes the server in `deniedMcpServers` in Claude Code's settings.json")
SET_PLUGIN = Method("`claude plugin disable` or `claude plugin enable` with `--scope user`")


def _server(name: str, spec: object, source: str) -> Server:
    spec = spec if isinstance(spec, dict) else {}
    return Server(name=name, transport=transport_of(spec.get("type"), command=spec.get("command"), url=spec.get("url")),
                  target=safe.target(command=spec.get("command"), args=spec.get("args") or (), url=spec.get("url")),
                  source=source)


def _plugin_name(row: dict) -> str:
    return str(row.get("name") or row.get("id") or "").split("@", 1)[0]


def _plugin_rows(ctx: Ctx) -> list[dict]:
    def load():
        try:
            data = ctx.run_json("plugin", "list", "--json", timeout=30)
        except InventoryError as e:
            return e
        if not isinstance(data, list):
            return InventoryError("`claude plugin list --json` printed an unexpected shape")
        return [r for r in data if isinstance(r, dict)]

    got = ctx.memo("plugin-list", load)
    if isinstance(got, InventoryError):
        raise got
    return got


def denied(ctx: Ctx) -> set[str]:
    """`settings.json` 의 `deniedMcpServers` 가 이름으로 막은 서버. 명령 · URL 꼴 항목(관리 설정에서 쓰는 것)은 이름이 없어 세지 않는다."""
    data = ctx.read_json(settings_file(ctx))
    rows = data.get("deniedMcpServers") if isinstance(data, dict) else None
    return {r["serverName"] for r in rows if isinstance(r, dict) and isinstance(r.get("serverName"), str)}         if isinstance(rows, list) else set()


def mcp(ctx: Ctx) -> list[Server]:
    data = ctx.read_json(_config_file(ctx))
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    off = denied(ctx)
    out = [dataclasses.replace(s, status="disabled", detail="Turned off with deniedMcpServers") if s.name in off else s
           for s in (_server(str(n), spec, "user") for n, spec in (servers.items() if isinstance(servers, dict) else ()))]
    try:
        rows = _plugin_rows(ctx)
    except InventoryError:
        rows = []      # 플러그인 구역이 그 이유를 보인다 — 사용자 서버까지 잃지 않는다
    for row in rows:
        if row.get("enabled") is False or not isinstance(row.get("mcpServers"), dict):
            continue
        name = _plugin_name(row)
        out += [_server(f"plugin:{name}:{n}", s, f"plugin {name}") for n, s in row["mcpServers"].items()]
    return out


def plugins(ctx: Ctx) -> list[Plugin]:
    out = []
    for row in _plugin_rows(ctx):
        ident = str(row.get("id") or "")
        market = ident.split("@", 1)[1] if "@" in ident else None
        scope = row.get("scope") if isinstance(row.get("scope"), str) else None
        servers = row.get("mcpServers") if isinstance(row.get("mcpServers"), dict) else {}
        out.append(Plugin(name=_plugin_name(row), version=str(row["version"]) if row.get("version") else None,
                          enabled=row["enabled"] if isinstance(row.get("enabled"), bool) else None,
                          source=" · ".join(p for p in (market, scope) if p) or None,
                          mcp=tuple(sorted(str(n) for n in servers)), key=ident or None))
    return out


def refuse_mcp(ctx: Ctx, server: Server) -> str | None:
    return switches.plugin_refusal(server.source)


def set_mcp(ctx: Ctx, server: Server, enabled: bool) -> Edited | None:
    path = settings_file(ctx)

    def change(doc: dict) -> None:
        rows = doc.get("deniedMcpServers", [])
        if not isinstance(rows, list):
            raise SwitchError(409, f"`deniedMcpServers` in {ctx.label(path)} isn't a list, so Nabla won't rewrite it")
        mine = [r for r in rows if isinstance(r, dict) and r.get("serverName") == server.name]
        if enabled and mine:
            kept = [r for r in rows if not (isinstance(r, dict) and r.get("serverName") == server.name)]
            if kept:
                doc["deniedMcpServers"] = kept
            else:
                del doc["deniedMcpServers"]
        elif not enabled and not mine:
            doc["deniedMcpServers"] = [*rows, {"serverName": server.name}]

    return write.edit_json(ctx, path, change)


def refuse_plugin(ctx: Ctx, plugin: Plugin) -> str | None:
    if not plugin.key:
        return "Claude Code didn't say this plugin's id, so Nabla can't switch it"
    row = next((r for r in _plugin_rows(ctx) if r.get("id") == plugin.key), {})
    if row.get("scope") not in (None, "user"):
        return "Installed for one project folder, so it has no switch for all of Claude Code"
    return write.name_refusal(plugin.key)


def set_plugin(ctx: Ctx, plugin: Plugin, enabled: bool) -> None:
    write.run(ctx, "plugin", "enable" if enabled else "disable", plugin.key, "--scope", "user", names=(plugin.key,))


_LINE = re.compile(r"^(?P<name>.+?): (?P<target>.*) - (?P<status>[✔✓!✘✗⊘⏸].*)$")


def _status(text: str) -> tuple[str, str | None]:
    head, _, tail = text.partition("—")
    if text.startswith(("✔", "✓")):
        return "connected", None
    if text.startswith("!"):
        return "needs_auth", None
    if text.startswith("⊘"):
        return "disabled", safe.reason(text[1:])
    if text.startswith("⏸"):
        return "pending", safe.reason(text[1:])
    if "Rejected" in head:
        return "disabled", safe.reason(text[1:])
    return "failed", safe.reason(tail) if tail else safe.reason(text[1:])


def live(ctx: Ctx) -> list[Server]:
    out = []
    for line in strip_ansi(ctx.run("mcp", "list", timeout=90)).splitlines():
        m = _LINE.match(line.strip())
        if not m:
            continue
        name, where = m["name"].strip(), m["target"].strip()
        status, detail = _status(m["status"].strip())
        if name.startswith("claude.ai "):
            source = "claude.ai"
        elif name.startswith("plugin:") and name.count(":") >= 2:
            source = f"plugin {name.split(':')[1]}"
        else:
            source = None
        is_url = "://" in where
        out.append(Server(name=name, transport="http" if is_url else ("stdio" if where else "unknown"),
                          target=safe.url_target(where) if is_url else None, source=source, status=status, detail=detail))
    return out

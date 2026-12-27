"""Factory Droid — 설정 층은 `~/.factory/mcp.json`, 플러그인은 `droid plugin list --scope user`, 연결 확인은
`droid doctor --checks mcp --json`(0.243.0, 2026-10-28 이 기계 실측과 바이너리 안의 코드).

- 설정 폴더는 `FACTORY_HOME_OVERRIDE` 가 있으면 `<그 폴더>/.factory`, 없으면 USERPROFILE 아래다(HOME 만으로는 안 옮긴다).
  이 기계에는 그 파일이 없다 — 빈 목록이 맞는 답이다. 다른 하네스 설정(`~/.claude.json` · `~/.cursor/mcp.json`)은 들여오지 않는다.
- **`droid mcp list` 는 쓰지 않는다.** 신뢰하지 않은 작업 폴더의 `.factory/mcp.json` 명령까지 띄운다(실측). `doctor` 는 신뢰하지
  않은 폴더의 서버를 건너뛰고, 사용자 범위 서버만 띄워 붙어 본다. 건너뛴 줄은 `unknown` 과 짧은 이유다. 로그인이 없으면 조직
  MCP 정책을 못 읽어 전부 건너뛴다. 실제 사용자 범위 서버의 pass · fail 모양은 이 기계에 서버가 없어 확인하지 못했다.
- 플러그인은 목록 명령을 쓴다. 파일(`~/.factory/plugins/installed_plugins.json`)을 읽으면 켜짐을 정하는 조직 · 프로젝트 · 사용자
  설정 층과 정책 차단을 여기서 다시 짜야 한다 — 명령의 `Active:` · `Inactive:` 가 그 판정이다. 줄 모양
  (`  <id>  [<범위>]  <판 7자|unknown>[  <이유>]`)은 바이너리 안의 출력 코드에서 읽었고, 설치된 플러그인이 없어 실제 출력으로는
  빈 경우만 확인했다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from backend.executor.adapters.cli_common import strip_ansi
from backend.harness_inventory import safe, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of
from backend.harness_inventory.write import Edited, SwitchError

NAME = "Factory Droid"
# 외부 에이전트 어댑터(ExternalCLIAdapter)는 격리 모드에서도 HOME 을 옮기지 않는다(D62) — 개인 MCP 가 그대로 붙는다
ISOLATION_STRIPS_MCP = False


def _config_file(ctx: Ctx) -> Path:
    return (ctx.env_path("FACTORY_HOME_OVERRIDE") or ctx.home) / ".factory" / "mcp.json"


def MCP(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(_config_file(ctx))} (user scope)")


PLUGINS = Method("`droid plugin list --scope user`")
LIVE = Method("`droid doctor --checks mcp --json` (starts each user-scope server to check it)", live=True)
# D693 - 끄는 명령이 없어 파일 칸을 고친다(0.243.0 임시 홈 실측). `settings.json` 은 훅도 든 파일이라 그 칸 하나만 병합한다
SET_MCP = Method("Sets `disabled` for the server in Droid's mcp.json")
SET_PLUGIN = Method("Sets the plugin in `enabledPlugins` in Droid's settings.json")


def _settings_file(ctx: Ctx) -> Path:
    return (ctx.env_path("FACTORY_HOME_OVERRIDE") or ctx.home) / ".factory" / "settings.json"

_PLUGIN_ROW = re.compile(r"^ {2}(?P<id>\S+) {2}\[(?P<scope>[a-z]+)\] {2}(?P<version>\S+)(?: {2}.*)?$")
_NO_SERVERS = "Skipped: no MCP servers are configured"
_SKIPS = (
    ("not trusted", "Skipped: Droid doesn't trust this folder"),
    ("organization MCP policy", "Skipped: Droid couldn't load its MCP policy. Sign in to Droid and try again"),
    ("no MCP servers", _NO_SERVERS),
)


def _args(spec: dict) -> list:
    return spec["args"] if isinstance(spec.get("args"), list) else []


def mcp(ctx: Ctx) -> list[Server]:
    path = _config_file(ctx)
    data = ctx.read_json(path)
    if data is None:
        return []
    servers = data.get("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise InventoryError(f"{ctx.label(path)} has no `mcpServers` object")
    out = []
    for name, spec in servers.items():
        spec = spec if isinstance(spec, dict) else {}
        out.append(Server(name=str(name),
                          transport=transport_of(spec.get("type"), command=spec.get("command"), url=spec.get("url")),
                          target=safe.target(command=spec.get("command"), args=_args(spec), url=spec.get("url")),
                          source="user", status="disabled" if spec.get("disabled") is True else "configured"))
    return out


def plugins(ctx: Ctx) -> list[Plugin]:
    text = strip_ansi(ctx.run("plugin", "list", "--scope", "user", timeout=30))
    out: list[Plugin] = []
    active: Optional[bool] = None
    for line in text.splitlines():
        head = line.strip()
        if head in ("Active:", "Inactive:"):
            active = head == "Active:"
            continue
        m = _PLUGIN_ROW.match(line.rstrip())
        if m is None:
            continue
        name, _, market = m["id"].partition("@")
        out.append(Plugin(name=name, version=None if m["version"] == "unknown" else m["version"], enabled=active,
                          source=" · ".join(p for p in (market, m["scope"]) if p), key=m["id"]))
    if not out and not text.strip().startswith("No plugins installed"):
        raise InventoryError("`droid plugin list` printed something Nabla can't read")
    return out


def _skipped(detail: object) -> str:
    text = str(detail or "")
    return next((shown for key, shown in _SKIPS if key in text), "Skipped by `droid doctor`")


def _status(row: dict, info: dict) -> tuple[str, Optional[str]]:
    if info.get("disabled") is True:
        return "disabled", None
    status = row.get("status")
    if status == "pass":
        return "connected", None
    if status == "fail":
        return "failed", safe.reason(row.get("detail"))
    if status == "skip":
        return "unknown", _skipped(row.get("detail"))
    return "unknown", safe.reason(row.get("detail"))


def live(ctx: Ctx) -> list[Server]:
    data = ctx.run_json("doctor", "--checks", "mcp", "--json", timeout=60)
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise InventoryError("`droid doctor` printed an unexpected shape")
    out, summary = [], None
    for row in results:
        if not isinstance(row, dict) or row.get("category") != "mcp":
            continue
        info = row.get("data") if isinstance(row.get("data"), dict) else {}
        if not info.get("server"):
            summary = row           # `mcp.servers` — 서버 줄 없이 구역 전체를 건너뛸 때의 한 줄
            continue
        where = str(info.get("target") or "")
        status, detail = _status(row, info)
        out.append(Server(name=str(info["server"]), transport=transport_of(info.get("transport")),
                          target=safe.url_target(where) if "://" in where else safe.command_target(where),
                          source=safe.reason(info.get("source"), 40), status=status, detail=detail))
    if out or summary is None or summary.get("status") == "pass":
        return out
    if summary.get("status") != "skip":
        raise InventoryError(f"`droid doctor` MCP check did not pass: {safe.reason(summary.get('detail')) or 'no detail'}")
    shown = _skipped(summary.get("detail"))
    if shown == _NO_SERVERS:
        return []
    raise InventoryError(shown)


def set_mcp(ctx: Ctx, server: Server, enabled: bool) -> Edited | None:
    return write.set_field(ctx, _config_file(ctx), ("mcpServers", server.name), "disabled", not enabled)


def set_plugin(ctx: Ctx, plugin: Plugin, enabled: bool) -> Edited | None:
    path = _settings_file(ctx)

    def change(doc: dict) -> None:
        table = doc.setdefault("enabledPlugins", {})
        if not isinstance(table, dict):
            raise SwitchError(409, f"`enabledPlugins` in {ctx.label(path)} isn't an object, so Nabla won't rewrite it")
        table[plugin.key] = enabled

    return write.edit_json(ctx, path, change)

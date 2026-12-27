"""Grok — 설정 층은 `grok inspect --json` 에 `grok mcp list --json` 을 합친 것, 연결 확인은 `grok mcp doctor --json`.

`inspect` 가 실제로 세션에 붙는 서버를 낸다. Grok 자기 TOML 말고도 `~/.claude.json` · `.mcp.json` · Claude 플러그인에서 가져온
서버가 여기만 나온다(2026-10-28 이 기계 12개 대 `mcp list` 1개, 1.0.13 실측). 대신 끈 서버는 `inspect` 에서 아예 빠지고 TOML 서버의
범위도 틀리게 찍혀서, 끈 서버와 사용자 · 프로젝트 범위는 `mcp list` 에서 받는다. 호환 층을 끈 가져오기는 사라지지 않고
`compatibilityStatus: "disabled"` 로 남으므로 거른다. `grok mcp disable <이름>` 은 Grok 자기 TOML 서버면 그 표의 `enabled` 를, 들여온
서버면 최상위 `disabled_mcp_servers` 를 쓴다(2026-11-23 임시 GROK_HOME 실측 — Claude Code 의 파일은 그대로다). 들여온 서버는 그 뒤에도
`inspect` 가 그대로 붙은 것으로 냈다(조사 때는 빠지기도 했다). 그래서 그 목록은 `config.toml` 에서 직접 읽어 꺼짐으로 그리고, 빠진 이름은
꺼진 줄로 다시 싣는다(D693 의 스위치가 켜 되돌릴 줄이 남게).

npm shim 대신 `<GROK_HOME>\\bin\\grok.exe` 를 직접 부른다. shim 의 트램펄린은 GROK_HOME 에 바이너리가 없으면 약 140 MB 를 그
자리에 풀어 놓는다. tracing 로그는 파이프여도 ANSI 를 단 채 stderr 로 나오고 `NO_COLOR` 로는 안 꺼져 `RUST_LOG=off` 를 준다.
`mcp doctor` 는 실패한 서버가 하나라도 있으면 종료 코드 1 이다(오류가 아니다). 숨은 `--trust` 플래그는 신뢰를 저장하는지 몰라 쓰지 않는다.

2.x(Grok Build)도 같은 명령이 같은 꼴로 답한다(2.0.25, 2026-12-25 임시 GROK_HOME 실측: `inspect` 의 칸과 `externalCompat`, `mcp add` · `list` · `enable` · `disable` ·
`remove` · `doctor`, `plugin list`). 새 설치 스크립트도 실행 파일을 같은 `<GROK_HOME>\\bin` 에 둔다.
"""
from __future__ import annotations

import dataclasses
import re
import sys
from pathlib import Path
from typing import Optional

from backend.harness_inventory import safe, switches, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of

NAME = "Grok Build"
ISOLATION_STRIPS_MCP = True

MCP = Method("`grok inspect --json` (includes servers imported from Claude Code) and `grok mcp list --json`")
PLUGINS = Method("`grok inspect --json` (includes Claude Code plugins) and `grok plugin list --json`")
LIVE = Method("`grok mcp doctor --json` (starts each server to check it)", live=True)
# D693 - 둘 다 전역 명령이다(1.0.13 임시 GROK_HOME 실측). 모르는 이름이면 종료 코드 1 이다
SET_MCP = Method("`grok mcp disable` or `grok mcp enable`")
SET_PLUGIN = Method("`grok plugin disable` or `grok plugin enable`")

#: 목록을 읽는 사이에 CLI 가 자기 실행 파일을 갈지 않게 한다(`cli_common.grok_env` 와 같은 스위치, D862)
_ENV = {"RUST_LOG": "off", "GROK_DISABLE_AUTOUPDATER": "1"}
_BIN = "grok.exe" if sys.platform == "win32" else "grok"
_SOURCES = {"configToml": "user", "claudeJson": "from Claude Code", "mcpJson": ".mcp.json"}
_TOOLS = re.compile(r"^(\d+) tools? discovered$")
#: `doctor` 의 대상 칸은 실행 줄 전체다. 빈칸이 든 경로는 따옴표로 묶였거나 드라이브 경로일 때만 한 덩어리로 읽는다 —
#: 그 밖에는 첫 낱말만 실행 파일이다(인자를 실행 파일 이름으로 잘못 읽으면 그 인자가 화면에 나간다).
_HEAD = re.compile(r'^(?:"([^"]+)"|([A-Za-z]:[\\/].*?\.(?:exe|cmd|bat|ps1))(?=\s|$))', re.IGNORECASE)


def _grok(ctx: Ctx) -> Ctx:
    """계정 GROK_HOME 에 바이너리가 없으면 기본 `~/.grok` 의 것을 쓴다 — 바이너리는 GROK_HOME 환경값을 읽으니 홈은 그대로다."""
    for home in (ctx.env_path("GROK_HOME"), ctx.home / ".grok"):
        if home is not None and (home / "bin" / _BIN).is_file():
            return dataclasses.replace(ctx, command=str(home / "bin" / _BIN))
    return ctx


def _json(ctx: Ctx, *args: str, shape: type, timeout: float = 30) -> object:
    def load():
        try:
            data = _grok(ctx).run_json(*args, timeout=timeout, extra_env=_ENV)
        except InventoryError as e:
            return e
        return data if isinstance(data, shape) else InventoryError(f"`grok {' '.join(args)}` printed an unexpected shape")

    got = ctx.memo(" ".join(args), load)
    if isinstance(got, InventoryError):
        raise got
    return got


def _line_target(text: object) -> Optional[str]:
    text = str(text or "").strip()
    if "://" in text:
        return safe.url_target(text.split()[0])
    m = _HEAD.match(text)
    head, rest = (m[1] or m[2], text[m.end():]) if m else text.partition(" ")[::2]
    return safe.command_target(head, rest.split())


def _spec_target(spec: dict) -> Optional[str]:
    return safe.target(command=spec.get("command"), args=spec.get("args") or (), url=spec.get("url"))


def _scope(spec: dict) -> str:
    return spec["scope"] if spec.get("scope") in ("user", "project") else "user"


def _listed(ctx: Ctx) -> dict[str, dict]:
    try:
        rows = _json(ctx, "mcp", "list", "--json", shape=list, timeout=20)
    except InventoryError:
        return {}      # 끈 서버만 못 보일 뿐이다 — 붙는 서버는 `inspect` 가 다 낸다
    return {str(r["name"]): r for r in rows if isinstance(r, dict) and r.get("name")}


def config_file(ctx: Ctx) -> Path:
    return (ctx.env_path("GROK_HOME") or ctx.home / ".grok") / "config.toml"


def _turned_off(ctx: Ctx) -> set[str]:
    """`config.toml` 의 `disabled_mcp_servers`. 못 읽으면 빈 집합이다 - 붙는 서버는 `inspect` 가 다 낸다."""
    import tomllib

    try:
        text = ctx.read_text(config_file(ctx))
        names = tomllib.loads(text).get("disabled_mcp_servers") if text else None
    except (InventoryError, tomllib.TOMLDecodeError):
        return set()
    return {n for n in names if isinstance(n, str)} if isinstance(names, list) else set()


def _attached(data: dict) -> list[dict]:
    return [r for r in data.get("mcpServers") or () if isinstance(r, dict) and r.get("name")
            and r.get("compatibilityStatus") != "disabled" and r.get("disabled") is not True]


def _origin(row: dict) -> dict:
    return row["source"] if isinstance(row.get("source"), dict) else {}


def mcp(ctx: Ctx) -> list[Server]:
    data = _json(ctx, "inspect", "--json", shape=dict)
    listed = _listed(ctx)
    out = []
    for row in _attached(data):
        name, src = str(row["name"]), _origin(row)
        spec = listed.pop(name, None)
        spec = spec if src.get("type") == "configToml" else None      # 같은 이름의 가져오기면 TOML 칸을 빌리지 않는다
        if src.get("type") == "plugin":
            source = f"plugin {src['plugin_name']}" if src.get("plugin_name") else "plugin"
        else:
            source = _scope(spec) if spec else _SOURCES.get(str(src.get("type")))
        out.append(Server(name=name, transport=transport_of(row.get("transport")),
                          target=_spec_target(spec) if spec else _line_target(row.get("target")), source=source))
    for name, spec in listed.items():
        on = spec.get("enabled") is not False
        out.append(Server(name=name, transport=transport_of(spec.get("transport") or spec.get("type"),
                                                             command=spec.get("command"), url=spec.get("url")),
                          target=_spec_target(spec), source=_scope(spec), status="unknown" if on else "disabled",
                          detail="Listed by `grok mcp list` but not attached by `grok inspect`" if on else None))
    off = _turned_off(ctx)
    out = [dataclasses.replace(s, status="disabled", detail="Turned off in Grok Build's config.toml") if s.name in off else s for s in out]
    out += [Server(name=n, status="disabled", detail="Turned off in Grok Build's config.toml") for n in sorted(off - {s.name for s in out})]
    return out


def _uses(data: dict) -> tuple[set[str], dict[str, list[str]]]:
    """플러그인 이름 → 그 플러그인이 실제로 실은 것. 플러그인별 MCP 는 `provides` 가 아니라 서버의 출처로 센다(bkit 은 0 이라고 쓰고 둘을 낸다)."""
    loaded: set[str] = set()
    for key in ("skills", "agents", "hooks", "mcpServers"):
        for row in data.get(key) or ():
            src = _origin(row) if isinstance(row, dict) else {}
            if src.get("type") == "plugin" and src.get("plugin_name"):
                loaded.add(str(src["plugin_name"]))
    servers: dict[str, list[str]] = {}
    for row in _attached(data):
        src = _origin(row)
        if src.get("type") == "plugin" and src.get("plugin_name"):
            servers.setdefault(str(src["plugin_name"]), []).append(str(row["name"]))
    return loaded, servers


def _enabled(row: dict, native: dict, loaded: set[str]) -> Optional[bool]:
    """`inspect` 의 `enabled` 는 grok 이 싣지 않은 플러그인에도 true 다(기본 꺼짐 · `[plugins].disabled` 둘 다, 가짜 홈 실측).
    그래서 실은 것이 있으면 켜짐, 낼 것이 있는데 아무것도 안 실었으면 꺼짐, 낼 것이 없으면 모름이다."""
    if isinstance(native.get("enabled"), bool):
        return native["enabled"]
    if str(row["name"]) in loaded:
        return True
    provides = row["provides"] if isinstance(row.get("provides"), dict) else {}
    return False if row.get("enabled") is False or any(provides.values()) else None


def _under(path: object, base: Path) -> bool:
    if not isinstance(path, str) or not path:
        return False
    try:
        Path(path).resolve().relative_to(base.resolve())
    except (ValueError, OSError):
        return False
    return True


def plugins(ctx: Ctx) -> list[Plugin]:
    data = _json(ctx, "inspect", "--json", shape=dict)
    try:
        native = {str(r["name"]): r for r in _json(ctx, "plugin", "list", "--json", shape=list, timeout=20)
                  if isinstance(r, dict) and r.get("name")}
    except InventoryError:
        native = {}
    loaded, servers = _uses(data)
    rows = [r for r in data.get("plugins") or () if isinstance(r, dict) and r.get("name")]
    rows += [r for n, r in native.items() if n not in {str(x["name"]) for x in rows}]
    out = []
    for row in rows:
        name = str(row["name"])
        extra = native.get(name, {})
        version = extra.get("version") or row.get("version")
        scope = safe.reason(row.get("scope"), 60) if isinstance(row.get("scope"), str) else None
        origin = "from Claude Code" if _under(row.get("path"), ctx.home / ".claude") else None
        out.append(Plugin(name=name, version=str(version) if version else None, enabled=_enabled(row, extra, loaded),
                          source=" · ".join(p for p in (origin, scope) if p) or None,
                          mcp=tuple(sorted(servers.get(name, ())))))
    return out


def _checked(row: dict) -> tuple[str, Optional[str], Optional[int]]:
    checks = [c for c in row.get("checks") or () if isinstance(c, dict)]
    tools = None
    for check in checks:
        m = _TOOLS.match(str(check.get("label") or ""))
        if m and check.get("passed") is True:
            tools = int(m[1])
    if row.get("healthy") is True:
        return "connected", None, tools
    failed = next((c for c in checks if c.get("passed") is False), None)
    if row.get("healthy") is not False and failed is None:
        return "unknown", None, tools
    label = str((failed or {}).get("label") or "")
    hint = (failed or {}).get("hint")
    detail = safe.reason(f"{label} ({hint})" if label and hint else label or hint)
    return ("pending" if label == "folder untrusted" else "failed"), detail, tools


def live(ctx: Ctx) -> list[Server]:
    data = _grok(ctx).run_json("mcp", "doctor", "--json", timeout=180, ok_codes=(0, 1), extra_env=_ENV)
    if not isinstance(data, dict):
        raise InventoryError("`grok mcp doctor --json` printed an unexpected shape")
    try:
        known = {s.name: s for s in mcp(ctx)}      # 대상 · 출처를 설정 층과 같게 — `doctor` 의 출처 칸은 "config" 뿐이다
    except InventoryError:
        known = {}
    out = []
    for row in data.get("servers") or ():
        if not isinstance(row, dict) or not row.get("name"):
            continue
        name = str(row["name"])
        status, detail, tools = _checked(row)
        base = known.pop(name, None) or Server(name=name, transport=transport_of(row.get("transport")),
                                               target=_line_target(row.get("target")))
        out.append(dataclasses.replace(base, status=status, detail=detail, tools=tools))
    out += [s if s.status == "disabled" else
            dataclasses.replace(s, status="unknown", detail="`grok mcp doctor` did not check this server")
            for s in known.values()]
    return out


def refuse_mcp(ctx: Ctx, server: Server) -> Optional[str]:
    if server.source == ".mcp.json":
        return "Comes from a project folder's .mcp.json, so it has no switch for all of Grok Build"
    return switches.plugin_refusal(server.source) or write.name_refusal(server.name)


def set_mcp(ctx: Ctx, server: Server, enabled: bool) -> None:
    write.run(_grok(ctx), "mcp", "enable" if enabled else "disable", server.name, names=(server.name,), extra_env=_ENV)


def refuse_plugin(ctx: Ctx, plugin: Plugin) -> Optional[str]:
    return write.name_refusal(plugin.name)


def set_plugin(ctx: Ctx, plugin: Plugin, enabled: bool) -> None:
    write.run(_grok(ctx), "plugin", "enable" if enabled else "disable", plugin.name, names=(plugin.name,), extra_env=_ENV)

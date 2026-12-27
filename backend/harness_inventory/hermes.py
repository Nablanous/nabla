"""Hermes — 설정 층은 그 프로필 `config.yaml` 의 `mcp_servers` 와 플러그인 캐시의 portable MCP 이름, 플러그인은
`hermes plugins list --json`, 연결 확인은 서버마다 `hermes mcp test <name>`(v0.20.2, 2026-10-28 실측 · 설치본 소스).

어느 홈을 읽는가가 먼저다. `hermes_cli/main.py::_apply_profile_override` 와 `hermes_constants.get_default_hermes_root` 를 그대로 옮겼다:
`--profile` 이 있으면 그 프로필, 없고 `HERMES_HOME` 의 부모가 `profiles` 면 그 폴더, 아니면 루트의 `active_profile`. 기본 루트는
Windows 에서 `%LOCALAPPDATA%\\hermes` 다(`~/.hermes` 가 아니다). 로스터에 Hermes 에이전트가 둘(프로필이 다를 수 있다)이라 라벨에
프로필 이름을 싣는다. Hermes 는 없는 HERMES_HOME 을 받으면 그 자리에 홈 골격을 만들므로 폴더가 없으면 아무것도 띄우지 않는다.

`hermes mcp list` 는 표가 28자에서 잘리고 플러그인 서버를 빼서 `config.yaml` 을 직접 읽는다. `hermes mcp test` 는 실패해도
종료 코드 0 이고 헤더 비밀의 앞뒤 네 글자를 찍는다 — 결과 줄 셋(`✓ Connected` · `✓ Tools discovered` · `✗ Connection failed`)만 받고
나머지 줄은 버린다. OAuth 서버는 브라우저를 띄울 수 있어 건너뛴다. Nabla 격리 모드는 격리 Hermes 홈(모델 · 제공자 키만 옮긴 `config.yaml`)과
`HERMES_SAFE_MODE` 로 돌아 이 MCP 를 받지 않는다(D721) — 상속 모드 실행만 받는다.
"""
from __future__ import annotations

import dataclasses
import re
import sys
from pathlib import Path
from typing import Callable, Optional

from backend import roster
from backend.executor.adapters.cli_common import strip_ansi
from backend.harness_inventory import safe, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of
from backend.harness_inventory.write import Edited

NAME = "Hermes"
ISOLATION_STRIPS_MCP = True
LIVE = Method("`hermes mcp test <name>` for each server, one at a time (starts each server to check it)", live=True)
# D693 - `hermes config set` · `hermes plugins enable|disable` 는 config.yaml 을 주석 없이 다시 쓴다(v0.20.2 임시 HERMES_HOME 실측 -
# `save_config` 가 문서 전체를 다시 덤프한다). 그래서 서버는 그 프로필 config.yaml 의 `enabled` 한 자리를 `write` 가 고치고 증명한다.
# 플러그인은 켜기 목록 · 끄기 목록 · 별칭을 함께 고치는 일이라 한 자리 편집으로 옮기지 않는다
SET_MCP = Method("Sets `enabled` under the server in the profile's config.yaml")
SET_PLUGIN = None
NO_SWITCH = "Hermes rewrites config.yaml without its comments when it switches a plugin, so Nabla has no plugin switch here"

_PROFILE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
#: argv 에 싣는 서버 이름. 공통 규칙에서 앞자리 `-` 만 더 막는다 — argparse 가 플래그로 읽는다.
_ARGV_NAME = re.compile(r"^[A-Za-z0-9_.:@][A-Za-z0-9_.:@-]{0,63}$")
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})
#: Nabla 의 Hermes 실행 경로처럼 훅 · 승인을 건너뛰는 스위치를 벗긴다.
_DROP = {"HERMES_YOLO_MODE": None, "HERMES_ACCEPT_HOOKS": None}
_SAFE = "Safe mode is on (HERMES_SAFE_MODE), so Hermes loads no MCP servers"
_TOOLS = re.compile(r"^✓ Tools discovered: (\d+)$")
_SOURCE_KIND = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def _native_root(ctx: Ctx) -> Path:
    if sys.platform == "win32":
        return (ctx.env_path("LOCALAPPDATA") or ctx.home / "AppData" / "Local") / "hermes"
    return ctx.home / ".hermes"


def _profile_dir_of(env_home: Optional[Path]) -> bool:
    return env_home is not None and env_home.parent.name == "profiles"


def _root(native: Path, env_home: Optional[Path]) -> Path:
    """`get_default_hermes_root` — 기본 루트 안이면 기본 루트, 밖이면 HERMES_HOME 이나 그 조부모."""
    root = native
    if env_home is not None:
        try:
            env_home.resolve().relative_to(native.resolve())
        except (ValueError, OSError):
            root = env_home.parent.parent if _profile_dir_of(env_home) else env_home
    return root


def _active_profile(ctx: Ctx, native: Path, env_home: Optional[Path], *,
                    read_text: Callable[[Path], Optional[str]] | None = None) -> Optional[str]:
    """`get_default_hermes_root` 의 루트(`_root`)에서 `active_profile` 을 읽는다."""
    root = _root(native, env_home)
    try:
        name = ((read_text or ctx.read_text)(root / "active_profile") or "").strip()
    except InventoryError:
        return None       # Hermes 도 못 읽는 active_profile 은 건너뛴다
    if not name or name == "default":
        return None
    if not _PROFILE.match(name):
        raise InventoryError(f"{ctx.label(root / 'active_profile')} names a profile Hermes won't accept")
    return name


#: `_home` 의 프로필을 그 에이전트의 문서에서 고른다(인벤토리의 기본) — 과금 판정은 호출 형태마다의 프로필을 명시해 넘긴다
_FROM_DOC = object()
#: 명시한 기본 프로필(`--profile default`) — 프로필 폴더가 아니라 루트 홈이다(Hermes `profiles.get_profile_dir` 는 `default` 를 기본 홈으로 푼다)
DEFAULT_PROFILE = "default"


def _home(ctx: Ctx, profile=_FROM_DOC, *, read_text: Callable[[Path], Optional[str]] | None = None) -> Path:
    env_home, native = ctx.env_path("HERMES_HOME"), _native_root(ctx)
    if profile is _FROM_DOC:
        profile = roster.hermes_profile_of_agent(ctx.doc)   # `--profile` 이든 `HERMES_HOME=…/profiles/<p>` 든 같은 폴더에 닿는다
    if profile == DEFAULT_PROFILE:
        return _root(native, env_home)
    if profile is None and _profile_dir_of(env_home):
        return env_home
    profile = profile or _active_profile(ctx, native, env_home, read_text=read_text)
    if profile is None:
        return env_home or native
    if env_home is None:
        return native / "profiles" / profile
    return (env_home.parent.parent if _profile_dir_of(env_home) else env_home) / "profiles" / profile


def profile_home(doc: dict, profile=_FROM_DOC, env: Optional[dict] = None) -> Optional[Path]:
    """그 에이전트가 읽는 Hermes 프로필 폴더 — `_home` 과 같은 규칙이다. 연결 방식의 과금 판정(`backend.agent_billing`, D527)이 이 폴더에서
    `config.yaml` 의 제공자 이름과 `auth.json` 이 있는지만 본다. 정하지 못하거나 폴더가 없으면 None — Hermes 처럼 빈 골격을 만들지 않는다.
    `profile` 을 주면 그 호출 형태의 프로필이다(그 argv 의 `--profile`, 없으면 None — `HERMES_HOME` 의 프로필 폴더나 `active_profile` 로 간다).
    `env` 를 주면 그 실행의 실제 자식 환경으로 홈을 푼다(어댑터의 `run_env` · `acp_env` — 인벤토리의 `_env` 가 아니라)."""
    from backend import harness_inventory

    try:
        ctx = harness_inventory._ctx(doc, "hermes", Path.home())
        if env is not None:
            own = env.get("USERPROFILE") if sys.platform == "win32" else env.get("HOME")
            ctx = dataclasses.replace(ctx, env=dict(env), home=Path(own) if own else ctx.home)
        home = _home(ctx, profile)
    except InventoryError:
        return None
    return home if home.is_dir() else None


def _profile_name(home: Path) -> str:
    return home.name if home.parent.name == "profiles" else "default"


def _shown(ctx: Ctx) -> tuple[str, str]:
    """라벨용 (config.yaml 위치, 프로필 이름). 홈을 못 정하면 그 이유는 목록의 오류 줄이 보인다."""
    try:
        home = _home(ctx)
    except InventoryError:
        return "config.yaml", "unknown"
    return ctx.label(home / "config.yaml"), _profile_name(home)


def MCP(ctx: Ctx) -> Method:
    config, profile = _shown(ctx)
    return Method(f"Read {config} (profile {profile}) and plugin servers from cache/plugin_toolset_keys.json")


def PLUGINS(ctx: Ctx) -> Method:
    return Method(f"`hermes plugins list --json` (profile {_shown(ctx)[1]})")


def _existing_home(ctx: Ctx) -> Path:
    home = _home(ctx)
    if not home.is_dir():
        raise InventoryError(f"Hermes profile {_profile_name(home)} has no folder at {ctx.label(home)}")
    return home


def _specs(ctx: Ctx, home: Path) -> dict[str, dict]:
    path = home / "config.yaml"
    text = ctx.read_text(path)
    if text is None:
        return {}
    try:
        import yaml       # pyproject 에 적은 런타임 의존성이다 — config.yaml 을 읽을 때만 쓰여 늦게 부른다
    except ImportError:
        raise InventoryError("PyYAML isn't installed, so Nabla can't read Hermes config.yaml") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise InventoryError(f"{ctx.label(path)} is not valid YAML") from None
    if data is not None and not isinstance(data, dict):
        raise InventoryError(f"{ctx.label(path)} is not a YAML mapping")
    servers = (data or {}).get("mcp_servers")
    return {str(n): s for n, s in servers.items() if isinstance(s, dict)} if isinstance(servers, dict) else {}


def _portable(ctx: Ctx, home: Path, specs: dict) -> list[str]:
    """플러그인이 기여한 서버 이름의 캐시. 낡을 수 있고, 같은 이름이면 config.yaml 이 이긴다(런타임 `_load_mcp_config`)."""
    try:
        data = ctx.read_json(home / "cache" / "plugin_toolset_keys.json")
    except InventoryError:
        return []
    names = data.get("portable_mcp") if isinstance(data, dict) else None
    return [n for n in names if isinstance(n, str) and n and n not in specs] if isinstance(names, list) else []


def _safe_mode(ctx: Ctx) -> bool:
    engine = ctx.doc.get("engine") if isinstance(ctx.doc.get("engine"), dict) else {}
    headless = engine.get("headless") if isinstance(engine.get("headless"), dict) else {}
    args = [a for block in (headless.get("args"), engine.get("args")) if isinstance(block, list) for a in block]
    return str(ctx.env.get("HERMES_SAFE_MODE") or "").strip().lower() in _TRUE or "--safe-mode" in args


def _enabled(value: object) -> bool:
    """런타임 `_parse_boolish(cfg.get("enabled", True), default=True)` 와 같다 — 모르는 값은 켜짐이다."""
    if isinstance(value, bool):
        return value
    word = str(value).strip().lower() if isinstance(value, str) else None
    return word not in _FALSE


def _server(name: str, spec: dict, safe_mode: bool) -> Server:
    """`url` 키가 있으면 HTTP(`transport: sse` 면 SSE), 없으면 stdio — 런타임과 같은 판정이다."""
    remote = "url" in spec
    return Server(name=name,
                  transport=transport_of(spec.get("transport") or "http") if remote else transport_of(None, command=spec.get("command")),
                  target=safe.target(command=spec.get("command"), args=spec.get("args") or (), url=spec.get("url")),
                  source="user", status="disabled" if safe_mode or not _enabled(spec.get("enabled")) else "configured",
                  detail=_SAFE if safe_mode else None)


def _plugin_server(name: str, safe_mode: bool, status: str, detail: str) -> Server:
    return Server(name=name, source="plugin", status="disabled" if safe_mode else status, detail=_SAFE if safe_mode else detail)


def mcp(ctx: Ctx) -> list[Server]:
    home = _existing_home(ctx)
    specs, safe_mode = _specs(ctx, home), _safe_mode(ctx)
    return [*(_server(n, s, safe_mode) for n, s in specs.items()),
            *(_plugin_server(n, safe_mode, "configured", "From Hermes plugin cache") for n in _portable(ctx, home, specs))]


def _run_env(home: Path) -> dict[str, Optional[str]]:
    return {"HERMES_HOME": str(home), **_DROP}


_PLUGIN_STATES = {"enabled": True, "disabled": False, "not enabled": False}


def plugins(ctx: Ctx) -> list[Plugin]:
    home = _existing_home(ctx)
    data = ctx.run_json("plugins", "list", "--json", timeout=30, extra_env=_run_env(home))
    if not isinstance(data, list):
        raise InventoryError("`hermes plugins list --json` printed an unexpected shape")
    out = []
    for row in data:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        kind = row.get("source")
        out.append(Plugin(name=str(row["name"]), version=str(row["version"]) if row.get("version") else None,
                          enabled=_PLUGIN_STATES.get(str(row.get("status") or "")),
                          source=kind if isinstance(kind, str) and _SOURCE_KIND.match(kind) else None))
    return out


def _tested(text: str) -> dict:
    status, detail, tools = "unknown", "Hermes printed no result", None
    for line in strip_ansi(text).splitlines():
        line = line.strip()
        m = _TOOLS.match(line)
        if m:
            tools = int(m[1])
        elif line.startswith("✓ Connected"):
            status, detail = "connected", None
        elif line.startswith("✗ Connection failed"):
            status, detail = "failed", safe.reason(line.partition("): ")[2]) or "Connection failed"
        elif line.startswith("✗ Server '") and "not found" in line:
            status, detail = "unknown", "Hermes did not find this server in config.yaml"
    return {"status": status, "detail": detail, "tools": tools}


def _wait(spec: dict) -> float:
    try:
        connect = float(spec.get("connect_timeout") or 30)
    except (TypeError, ValueError):
        connect = 30.0
    return min(max(connect, 30.0) + 15.0, 180.0)


def live(ctx: Ctx) -> list[Server]:
    home = _existing_home(ctx)
    specs, safe_mode = _specs(ctx, home), _safe_mode(ctx)
    out = []
    for name, spec in specs.items():
        base = _server(name, spec, safe_mode)
        if base.status == "disabled":
            out.append(base)
        elif not _ARGV_NAME.match(name):
            out.append(dataclasses.replace(base, status="unknown", detail="Skipped: Nabla won't put this server name on a command line"))
        elif str(spec.get("auth") or "").strip().lower() == "oauth":
            out.append(dataclasses.replace(base, status="unknown", detail="Skipped: OAuth sign-in would open a browser"))
        else:
            try:
                text = ctx.run("mcp", "test", name, timeout=_wait(spec), extra_env=_run_env(home))
            except InventoryError as e:
                out.append(dataclasses.replace(base, status="unknown", detail=str(e)))
                continue
            out.append(dataclasses.replace(base, **_tested(text)))
    out += [_plugin_server(n, safe_mode, "unknown", "Skipped: `hermes mcp test` only checks servers in config.yaml")
            for n in _portable(ctx, home, specs)]
    return out


def refuse_mcp(ctx: Ctx, server: Server) -> Optional[str]:
    if _safe_mode(ctx):
        return _SAFE
    if server.source != "user":
        return "Comes from a Hermes plugin. Turn the plugin off in Hermes"
    set_mcp(ctx, server, server.status == "disabled", dry_run=True)       # 흐름 꼴(`{…}`) 서버는 누르기 전에 까닭을 낸다
    return None


def set_mcp(ctx: Ctx, server: Server, enabled: bool, *, dry_run: bool = False) -> Edited | None:
    return write.edit_yaml_bool(ctx, _existing_home(ctx) / "config.yaml", ("mcp_servers", server.name), "enabled", enabled,
                                dry_run=dry_run)

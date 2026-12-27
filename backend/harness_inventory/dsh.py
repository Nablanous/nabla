"""DeepSeek Harness(dsh) — `dsh --profile <p> --dump-config` 한 번으로 MCP 와 플러그인을 같이 읽는다.

dsh 에는 `mcp` 하위 명령이 없다. MCP 서버는 `@deepseek-ai/dsh-mcp-client` 패키지를 싣는 플러그인 행 하나이고, 프로필의 층
(번들 → 프로필 `cordis.patch.yml` → `$DSH_HOME/cordis.patch.yml` → `--patch`)을 합친 트리를 `--dump-config` 가 YAML 로 낸다
(0.2.0-rc.2, 2026-10-28 실측 0.2~0.35초, 서버를 띄우지 않는다). 다만 돌 때마다 `profiles/<p>/cordis.yml`(내용이 늘 같은 빈 뿌리
파일)을 다시 쓴다 — 같은 날 이 수집기로 잰 수정 시각이다(조사 보고의 "쓰기 없음" 은 그 폴더를 감시하지 못했다). 층마다
`# == <번들 이름 또는 패치 파일 경로>` 머리가 붙고, 다른 층이
고친 행은 `# == <원래 층>, patched by <고친 층>` 이다. `!!js` 태그가 섞여 일반 YAML 파서가 걸리므로 `harness._parse_stack` 처럼
줄로 읽는다. 그 출력은 MCP 행의 `env` · `headers` 값을 원문으로 싣는다 — 이름 · 전송 · 대상 · 꺼짐 · 층만 꺼내고 나머지 줄은 버린다.

프로필은 그 에이전트의 선언(`models.json` 행 · 로스터 `engine.headless` 의 `--profile` 인자, dsh 빌더의 `engine.preset`)에서, 없으면
`headless`. Nabla 의 dsh 프리셋 에이전트는 실행 때 `--patch registry/harness/<id>.yml` 을 얹으므로 그 파일이 있으면 같이 넘긴다.
없는 프로필을 부르면 dsh 가 그 폴더를 새로 만들므로(같은 실측) `$DSH_HOME/profiles/<p>/package.json` 이 있을 때만 부르고, 없으면
설정이 없는 것으로 보고 빈 목록을 낸다. `desktop` 프로필은 데스크톱 앱 전용이라 dsh 가 거절한다.

플러그인 구역은 행 하나하나(headless 96행)가 아니라 층마다 한 줄로 접는다 — 행 수 · 꺼진 수 · 호스트 조건(`!!js`)으로 갈리는 수와
그 층이 낸 MCP 서버. 프로필 `package.json` 의 `dependencies` 는 사용자가 더한 패키지라 따로 한 줄씩 낸다.

Nabla 는 dsh 를 격리 홈 없이 띄운다(`ExternalCLIAdapter.isolates_home = False`) — 격리 모드 실행도 같은 `DSH_HOME` 을 읽는다.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from backend import harness as dsh_preset
from backend import roster
from backend.harness_inventory import safe
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of

NAME = "DeepSeek Harness"
ISOLATION_STRIPS_MCP = False
LIVE = None
# D693 - 끄기는 에이전트마다의 패치(`registry/harness/<id>.yml` 의 `disabled: true`)이고 그 파일은 Nabla 의 것이라 이 스위치의 길이 아니다
SET_MCP = None
SET_PLUGIN = None
NO_SWITCH = "DeepSeek Harness turns tools off in each agent's own patch file, which Nabla doesn't change yet"

_DEFAULT_PROFILE = "headless"
_DESKTOP = "desktop"
_MCP_CLIENT = "@deepseek-ai/dsh-mcp-client"
_MCP_KEYS = frozenset({"serverName", "transport", "url", "command", "args"})
_PROFILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_PACKAGE = re.compile(r"^@?[A-Za-z0-9][\w.-]*(?:/[\w.-]+)*$")
_VERSION = re.compile(r"^[\^~]?\d[\w.+-]{0,39}$")


@dataclass(frozen=True)
class _Plan:
    profile: str
    folder: Path                 # $DSH_HOME/profiles/<p>
    home: Path                   # $DSH_HOME
    patch: Optional[Path]        # Nabla 프리셋 패치(있을 때만)

    def argv(self) -> tuple[str, ...]:
        return ("--profile", self.profile, "--dump-config", *(("--patch", str(self.patch)) if self.patch else ()))


@dataclass
class _Row:
    id: str
    origin: str                  # 층 머리의 앞부분 — 번들 이름 또는 패치 파일 경로
    patched_by: Optional[str]
    name: str = ""
    off: Optional[bool] = False  # None = 호스트 조건(`!!js`)으로 갈린다
    config: dict = field(default_factory=dict)


def _declared_profile(ctx: Ctx) -> str:
    entry = roster.model_entry(ctx.doc) or {}
    engine = ctx.doc.get("engine") or {}
    for args in ((entry.get("cli") or {}).get("args"), (engine.get("headless") or {}).get("args")):
        for i, arg in enumerate(args if isinstance(args, list) else ()):
            arg = str(arg)
            if arg == "--profile" and i + 1 < len(args):
                return str(args[i + 1])
            if arg.startswith("--profile="):
                return arg.split("=", 1)[1]
    if ctx.doc.get("runtime") == "dsh" and isinstance(engine.get("preset"), str):
        return engine["preset"]
    return _DEFAULT_PROFILE


def _preset_patch(ctx: Ctx) -> Optional[Path]:
    if ctx.doc.get("runtime") != "dsh":
        return None
    try:
        path = dsh_preset.patch_path(ctx.agent_id)
    except ValueError:
        return None
    return path if path.is_file() else None


def _plan(ctx: Ctx) -> _Plan:
    def make() -> _Plan:
        profile = _declared_profile(ctx)
        if not _PROFILE.match(profile):
            raise InventoryError("The agent declares a dsh profile name Nabla won't pass to dsh")
        home = ctx.env_path("DSH_HOME") or ctx.home / ".dsh"
        return _Plan(profile, home / "profiles" / profile, home, _preset_patch(ctx))

    return ctx.memo("plan", make)


def _ready(plan: _Plan) -> bool:
    return (plan.folder / "package.json").is_file()


def _label(ctx: Ctx, tail: str) -> Method:
    try:
        plan = _plan(ctx)
    except InventoryError:
        return Method("`dsh --dump-config`")
    if plan.profile != _DESKTOP and not _ready(plan):
        return Method(f"Looked for {ctx.label(plan.folder)}; that profile isn't set up, so dsh was not run")
    patch = f" --patch registry/harness/{ctx.agent_id}.yml" if plan.patch else ""
    return Method(f"`dsh --profile {plan.profile} --dump-config{patch}` {tail}")


def MCP(ctx: Ctx) -> Method:
    return _label(ctx, "(composed profile, servers are not started)")


def PLUGINS(ctx: Ctx) -> Method:
    return _label(ctx, "(one line per layer) and the profile's package.json dependencies")


def _scalar(value: str) -> Optional[str]:
    v = value.strip()
    if not v or v.startswith("!!") or v in ("null", "~"):
        return None
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    if len(v) >= 2 and v[0] == v[-1] == '"':
        try:
            return json.loads(v)
        except ValueError:
            return v[1:-1]
    return v


def _rows(text: str) -> list[_Row]:
    """`--dump-config` 출력 → 행. 행의 `config` 에서는 MCP 를 그리는 데 필요한 키(`_MCP_KEYS`)만 담는다."""
    rows: list[_Row] = []
    origin, by = "", None
    cur: Optional[_Row] = None
    in_config, key = False, None
    for line in text.splitlines():
        if line.startswith("# == "):
            head, _, tail = line[5:].strip().partition(", patched by ")
            origin, by, cur = head.strip(), tail.strip() or None, None
        elif line.startswith("- id: "):
            cur = _Row(id=_scalar(line[6:]) or "", origin=origin, patched_by=by)
            rows.append(cur)
            in_config, key = False, None
        elif cur is None or not line.startswith("  "):
            continue
        elif line.startswith("  name:"):
            cur.name = _scalar(line[7:]) or ""
        elif line.startswith("  disabled:"):
            v = line[11:].strip()
            cur.off = None if v.startswith("!!") else v == "true"
        elif line.startswith("  config:"):
            in_config, key = True, None
        elif not line.startswith("    "):
            in_config, key = False, None
        elif in_config and not line.startswith("     "):
            name, _, value = line[4:].partition(":")
            key = name.strip() if name.strip() in _MCP_KEYS else None
            value = value.strip()
            if key == "args":
                cur.config["args"] = [_scalar(a) for a in value.strip("[]").split(",") if a.strip()] if value else []
            elif key:
                cur.config[key] = _scalar(value)
        elif in_config and key == "args" and line.startswith("      - "):
            cur.config["args"].append(_scalar(line[8:]))
    return rows


def _dump(ctx: Ctx) -> Optional[list[_Row]]:
    """합친 프로필의 행. 프로필이 아직 없으면 None — 부르면 dsh 가 그 폴더를 만든다."""
    def load():
        try:
            plan = _plan(ctx)
            if plan.profile == _DESKTOP:
                raise InventoryError("The `desktop` profile belongs to the DeepSeek desktop app, and dsh won't dump it")
            if not _ready(plan):
                return None
            return _rows(ctx.run(*plan.argv(), timeout=30))
        except InventoryError as e:
            return e

    got = ctx.memo("dump", load)
    if isinstance(got, InventoryError):
        raise got
    return got


def _layers(ctx: Ctx) -> Callable[[str], str]:
    """층 머리 → 화면 이름. 패치 파일 경로는 우리가 아는 셋만 이름을 붙이고 그 밖의 경로는 싣지 않는다."""
    plan = _plan(ctx)
    known = {plan.folder / "cordis.patch.yml": f"profile {plan.profile} patch", plan.home / "cordis.patch.yml": "dsh home patch"}
    if plan.patch:
        known[plan.patch] = "Nabla patch"
    known = {os.path.normcase(os.path.normpath(str(k))): v for k, v in known.items()}

    def name(head: str) -> str:
        hit = known.get(os.path.normcase(os.path.normpath(head))) if head else None
        if hit:
            return hit
        return f"bundle {head}" if _PACKAGE.match(head) else "another patch file"

    return name


def _source(row: _Row, layer: Callable[[str], str]) -> str:
    return layer(row.origin) + (f", changed by {layer(row.patched_by)}" if row.patched_by else "")


def _server_name(row: _Row) -> str:
    return str(row.config.get("serverName") or row.id)


def mcp(ctx: Ctx) -> list[Server]:
    rows = _dump(ctx)
    if rows is None:
        return []
    layer = _layers(ctx)
    out = []
    for row in rows:
        if row.name != _MCP_CLIENT:
            continue
        cfg = row.config
        args = [a for a in cfg.get("args") or () if a is not None]
        out.append(Server(name=_server_name(row),
                          transport=transport_of(cfg.get("transport"), command=cfg.get("command"), url=cfg.get("url")),
                          target=safe.target(command=cfg.get("command"), args=args, url=cfg.get("url")),
                          source=_source(row, layer), status="disabled" if row.off else "configured",
                          detail="Turned on or off by a host condition (`!!js`)" if row.off is None else None))
    return out


def _counts(rows: list[_Row]) -> str:
    off, conditional = sum(r.off is True for r in rows), sum(r.off is None for r in rows)
    return ", ".join([f"{len(rows)} plugin{'' if len(rows) == 1 else 's'}", *([f"{off} off"] if off else []),
                      *([f"{conditional} set by a host condition"] if conditional else [])])


def _dependencies(ctx: Ctx) -> dict:
    data = ctx.read_json(_plan(ctx).folder / "package.json")
    deps = data.get("dependencies") if isinstance(data, dict) else None
    return deps if isinstance(deps, dict) else {}


def plugins(ctx: Ctx) -> list[Plugin]:
    rows = _dump(ctx)
    if rows is None:
        return []
    layer = _layers(ctx)
    groups: dict[str, list[_Row]] = {}
    for row in rows:
        groups.setdefault(layer(row.origin), []).append(row)
    out: dict[str, Plugin] = {}
    for name, group in groups.items():
        kind, _, label = name.partition(" ") if name.startswith("bundle ") else ("patch", "", name)
        out[label] = Plugin(name=label, enabled=True, source=f"{kind} · {_counts(group)}",
                            mcp=tuple(sorted({_server_name(r) for r in group if r.name == _MCP_CLIENT})))
    profile = _plan(ctx).profile
    for pkg, spec in _dependencies(ctx).items():
        if not isinstance(pkg, str) or not _PACKAGE.match(pkg):
            continue
        version = spec if isinstance(spec, str) and _VERSION.match(spec) else None
        known = out.get(pkg)
        out[pkg] = Plugin(name=pkg, version=version, enabled=known.enabled if known else None,
                          source=known.source if known else f"profile {profile} package", mcp=known.mcp if known else ())
    return list(out.values())

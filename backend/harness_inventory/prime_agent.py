"""Prime Agent — 설정 파일만 읽는다. `prime-agent` 는 띄우지 않는다.

`prime-agent mcp list` 는 `name: type` 만 내고(0.9.6, 2026-10-28 실측) 꺼진 서버도 똑같이 적으며, 깨진 `settings.json` 에도
"No user-configured MCP servers." 와 종료 코드 0 을 낸다. 설정 폴더가 없으면 그 폴더와 `auth.json` 을 새로 만든다. 그래서 그 명령이
읽는 파일을 직접 읽는다.

- 폴더 — `PRIME_AGENT_CODING_AGENT_DIR`(`agent_identity._prime` 과 같은 해석), 없으면 `~/.prime/agent`. 그 안의 `auth.json` 은
  자격 증명(`mcp:<서비스>` OAuth 토큰 포함)이라 열지 않는다.
- MCP — `settings.json` 의 `mcpServers`(`type` http · stdio, `enabled` 기본 켜짐). 프로젝트 `settings.json` 의 MCP 는 Prime 이
  실행에 쓰지 않는다. `/plugins` 로 붙인 카탈로그 서비스는 `mcp-connections.json`(`{version: 1, connections}`)에만 있고 Prime 이
  마지막으로 잰 상태 · 시각 · 도구 수가 같이 있다. 그것은 지금의 연결이 아니라 기록이라 설명으로만 싣고 상태는 `configured` 로 둔다.
  기록의 `lastError` 는 Prime 이 고정 범주로만 남긴다(URL · 서버 글 없음). 로그인 소유 표지 `attemptId` 는 읽지 않는다.
- 플러그인 — `settings.json` 의 `packages`(npm · git · 로컬 경로)와 자동 발견 확장 `extensions/*.ts` · `extensions/*/index.ts`, 이름만.
  확장 목록을 내는 비대화형 명령은 없다(`prime-agent config` 는 TUI 다). git 원본은 저장소 이름이 URL 경로에 있어 호스트만 보인다.

Prime Agent 는 Nabla 에서 사용자 홈 그대로 돈다 — pty 전송로는 격리 모드를 거절하고 headless 는 `ExternalCLIAdapter` 다.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from backend.harness_inventory import safe, write
from backend.harness_inventory.context import Ctx
from backend.harness_inventory.model import Method, Plugin, Server, transport_of
from backend.harness_inventory.write import Edited

NAME = "Prime Agent"
ISOLATION_STRIPS_MCP = False
LIVE = None
# D693 - 문서와 설치본 소스(`rlm/mcp.py`)의 `enabled` 칸이다. CLI 는 `proper-lockfile`(`settings.json.lock` 폴더) 안에서 쓰므로 같은 잠금을 잡는다
SET_MCP = Method("Sets `enabled` for the server in Prime Agent's settings.json")
SET_PLUGIN = None
NO_SWITCH = "Prime Agent turns plugins on and off only in its own app"
_BUSY = "Prime Agent is saving its settings right now. Try again in a moment"

_RECORDED = ("connected", "pending", "error")
_NPM_SPEC = re.compile(r"^(?P<name>@?[A-Za-z0-9][\w.-]*(?:/[\w.-]+)?)(?:@(?P<version>[\w.^~*<>=+-]{1,40}))?$")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_LOCAL = re.compile(r"^(?:[A-Za-z]:[\\/]|[.~\\/])")


def _dir(ctx: Ctx) -> Path:
    return ctx.env_path("PRIME_AGENT_CODING_AGENT_DIR") or ctx.home / ".prime" / "agent"


def MCP(ctx: Ctx) -> Method:
    return Method(f"Read {ctx.label(_dir(ctx) / 'settings.json')} and mcp-connections.json (prime-agent is not run)")


def PLUGINS(ctx: Ctx) -> Method:
    return Method(f"Read `packages` in {ctx.label(_dir(ctx) / 'settings.json')} and {ctx.label(_dir(ctx) / 'extensions')} "
                  "(prime-agent is not run)")


def _settings(ctx: Ctx) -> dict:
    data = ctx.read_json(_dir(ctx) / "settings.json")
    return data if isinstance(data, dict) else {}


def _when(stamp: object) -> Optional[str]:
    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(stamp / 1000).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return None


def _catalog(ctx: Ctx) -> list[Server]:
    data = ctx.read_json(_dir(ctx) / "mcp-connections.json")
    rows = data.get("connections") if isinstance(data, dict) and data.get("version") == 1 else None
    out = []
    for key, rec in rows.items() if isinstance(rows, dict) else ():
        if not isinstance(rec, dict) or rec.get("status") not in _RECORDED:
            continue
        status = rec["status"]
        why = safe.reason(rec.get("lastError")) if status == "error" else None
        when = _when(rec.get("verifiedAt") if status == "connected" else rec.get("updatedAt"))
        verb = "verified" if status == "connected" else "recorded"
        count = rec.get("toolCount")
        out.append(Server(name=str(key), transport="http", target=safe.url_target(rec.get("endpoint")),
                          source="Prime Agent catalog",
                          detail=f"Last {verb} by Prime Agent: {status}{f', {why}' if why else ''}{f' ({when})' if when else ''}",
                          tools=count if isinstance(count, int) and not isinstance(count, bool) else None))
    return out


def mcp(ctx: Ctx) -> list[Server]:
    servers = _settings(ctx).get("mcpServers")
    out = []
    for name, spec in servers.items() if isinstance(servers, dict) else ():
        spec = spec if isinstance(spec, dict) else {}
        args = spec.get("args") if isinstance(spec.get("args"), list) else ()
        out.append(Server(name=str(name), transport=transport_of(spec.get("type"), command=spec.get("command"), url=spec.get("url")),
                          target=safe.target(command=spec.get("command"), args=args, url=spec.get("url")), source="user",
                          status="disabled" if spec.get("enabled") is False else "configured"))
    return out + _catalog(ctx)


def package(item: object) -> Optional[Plugin]:
    spec = item.get("source") if isinstance(item, dict) else item
    text = spec.strip() if isinstance(spec, str) else ""
    if not text:
        return None
    if text.startswith("git:") or "://" in text or text.startswith("git@"):
        rest = text[4:] if text.startswith("git:") else text
        if "://" in rest:
            host = urlsplit(rest).hostname
        elif rest.startswith("git@"):
            host = rest[4:].split(":", 1)[0]
        else:
            host = rest.split("/", 1)[0]
        return Plugin(name="git package", source=f"git · {host}" if host and _HOST.match(host) else "git")
    if _LOCAL.match(text) or "\\" in text:
        return Plugin(name=re.split(r"[\\/]", text.rstrip("\\/"))[-1] or "local package", source="local")
    m = _NPM_SPEC.match(text[4:] if text.startswith("npm:") else text)
    return Plugin(name=m["name"], version=m["version"], source="npm") if m else Plugin(name="unrecognized package entry")


def extensions(folder: Path) -> list[Plugin]:
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return []
    return [Plugin(name=p.name, source="extension") for p in entries
            if (p.is_file() and p.suffix.lower() == ".ts") or (p.is_dir() and (p / "index.ts").is_file())]


def plugins(ctx: Ctx) -> list[Plugin]:
    packages = _settings(ctx).get("packages")
    out = [p for p in (package(i) for i in packages) if p] if isinstance(packages, list) else []
    return out + extensions(_dir(ctx) / "extensions")


def refuse_mcp(ctx: Ctx, server: Server) -> Optional[str]:
    return None if server.source == "user" else "Comes from Prime Agent's catalog. Change it in Prime Agent"


def set_mcp(ctx: Ctx, server: Server, enabled: bool) -> Edited | None:
    path = _dir(ctx) / "settings.json"
    lock = path.with_name(path.name + ".lock")
    return write.set_field(ctx, path, ("mcpServers", server.name), "enabled", enabled, guard=lambda: write.lock_dir(ctx, lock, _BUSY))

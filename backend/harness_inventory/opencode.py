"""OpenCode — 설정 층은 `opencode debug config`, 연결 확인은 1.x 의 `opencode mcp list` 와 2.x 가 자기 서버로 주는 목록(`/api/mcp`).

`debug config` 는 층(전역 · `OPENCODE_CONFIG*` · 관리 설정)을 병합한 결과를 JSON 으로 낸다(1.19.2, 2026-10-28 실측 1.2~2.3초).
서버를 띄우지 않지만 `provider` 아래에 API 키가 실릴 수 있어 `mcp` · `plugin` · `plugin_origins` 말고는 보지 않고, `mcp` 안에서도
`environment` · `headers` 는 읽지 않는다. 돌 때마다 데이터 폴더의 `opencode.db` 를 다시 쓴다(같은 실측) — 읽기 명령이지만 무쓰기는 아니다.
플러그인은 켜고 끄는 스위치가 없어(설정에 있으면 싣는다) `enabled` 를 비워 둔다. TUI 플러그인(`tui.json`)은 이 출력에 없다.

`mcp list` 는 조회가 아니라 실행이다. 로컬 서버를 띄우고 원격 서버에 붙어 보며 실패해도 종료 코드는 0 이다. JSON 이 없고 파이프로
받아도 ANSI 색이 남아 색을 지운 뒤 줄로 읽는다. 서버 줄의 상태 글은 설치본 렌더러의 여섯 가지이고, 아래 들여쓴 줄은 (실패면) 원인 몇 줄 →
명령 · URL 원문 한 줄이다. 원인은 가려 싣고 명령 줄은 실행 파일 이름만 남긴다.

2.x(2.6.7, 2026-12-27 실측)는 둘이 다르다.

- `debug config` 가 합친 결과가 아니라 층의 목록을 낸다. 낮은 층부터 `{"type": "document", "path", "info"}` 와 `{"type": "directory", "path"}` 이고, 이름이 같은 서버는
  뒤의 것이 통째로 이긴다. 파일이 1.x 꼴(`mcp.<이름>.enabled`)이든 2.x 꼴(`mcp.servers.<이름>.disabled`)이든, 한 파일에 섞여 있든 벤더가 2.x 꼴로 옮겨 낸다. 폴더의
  `plugin/` · `plugins/` 에 둔 플러그인은 `info` 에 없어 그 폴더를 본다. 서버도 플러그인도 띄우지 않는다.
- `mcp list` 는 서버들이 붙기 전에 답해 비어 있다. 이 확인만의 서버(`opencode_cli.own_server`)에 다 붙을 때까지 묻고, 끝나면 트리째 끝낸다.

격리 모드의 Nabla 실행은 격리 XDG 폴더와 정제한 설정(모델 · 제공자 키만)으로 돈다(`cli.family` · `acp.family` = opencode, D721) —
이 MCP 와 플러그인은 상속 모드 실행만 받는다.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import replace
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlsplit

import httpx

from backend import opencode_cli
from backend.executor.adapters.cli_common import strip_ansi
from backend.harness_inventory import safe, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of
from backend.harness_inventory.write import Edited, SwitchError

_log = logging.getLogger("nabla.harness_inventory")

NAME = "OpenCode"
ISOLATION_STRIPS_MCP = True

MCP = Method("`opencode debug config` (resolved config, servers are not started)")
PLUGINS = Method("`opencode debug config` (the plugins its config names)")
LIVE = Method("OpenCode's own server list (starts each server to check it)", live=True)
# D693 - 서버는 전역 설정 폴더에서 그 서버를 적은 파일의 `mcp.<이름>.enabled`(2.x 꼴이면 `mcp.servers.<이름>.disabled`)를 고친다(1.19.6 · 2.6.7 임시 홈 실측). 다른 층(`OPENCODE_CONFIG` ·
# 프로젝트 · 관리 설정)이 덮으면 다시 읽기의 확인이 실패해 되돌린다. 전역 파일 하나라도 JSONC 면 고치지 않는다 - 그 파일이 이길 수 있다
SET_MCP = Method("Turns the server on or off in OpenCode's global config file")
SET_PLUGIN = None
NO_SWITCH = "OpenCode's own config file decides which plugins load"

_NPM_SPEC = re.compile(r"^(?P<name>@?[A-Za-z0-9][\w.-]*(?:/[\w.-]+)?)(?:@(?P<version>[\w.^~*<>=+-]{1,40}))?$")
_PATH_SPEC = re.compile(r"^(?:\.{1,2}|~|[A-Za-z]:)?[\\/]")
_SCOPES = {"global": "user", "local": "project"}
#: 2.x 의 `plugins` 에 섞이는 스위치 - `-<id>` 는 끄기, `*` 는 모두, `opencode.` 로 시작하는 것은 내장 플러그인의 id 다. 설치한 것이 아니다
_PLUGIN_RULE = re.compile(r"^-|^opencode\.|^[\w.-]*\*$")


def _config(ctx: Ctx) -> dict:
    """1.x 의 꼴(`mcp` · `plugin_origins`)로 고른 설정."""
    def load():
        try:
            data = ctx.run_json("debug", "config", timeout=30)
        except InventoryError as e:
            return e
        if isinstance(data, list):
            return _merged(data)
        return data if isinstance(data, dict) else InventoryError("`opencode debug config` printed an unexpected shape")

    got = ctx.memo("debug-config", load)
    if isinstance(got, InventoryError):
        raise got
    return got


def _merged(layers: list) -> dict:
    """2.x 의 층들을 1.x 의 꼴 하나로 - 서버는 이름마다 뒤의 층이 이기고, 플러그인은 층마다 더해진다."""
    servers: dict[str, dict] = {}
    plugins: list[object] = []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        if layer.get("type") == "directory":
            plugins += _in_folder(Path(str(layer.get("path") or "")))
            continue
        info = layer.get("info") if isinstance(layer.get("info"), dict) else {}
        held = info.get("mcp").get("servers") if isinstance(info.get("mcp"), dict) else None
        for name, spec in held.items() if isinstance(held, dict) else ():
            if isinstance(spec, dict):
                servers[str(name)] = {**spec, "enabled": spec.get("disabled") is not True}
        for entry in info.get("plugins") if isinstance(info.get("plugins"), list) else ():
            spec = str((entry.get("package") if isinstance(entry, dict) else entry) or "")
            if not _PLUGIN_RULE.search(spec):
                plugins.append(spec)
    return {"mcp": servers, "plugin_origins": [{"spec": spec, "scope": "global"} for spec in dict.fromkeys(plugins)]}


def _in_folder(folder: Path) -> list[str]:
    """설정 폴더에 둔 플러그인 - `plugin/` · `plugins/` 바로 아래의 `.ts` · `.js` 와 꾸러미 폴더다(공식 문서의 Discover)."""
    found = []
    for name in ("plugin", "plugins"):
        try:
            here = sorted((folder / name).iterdir())
        except OSError:
            continue
        found += [entry.as_uri() for entry in here if entry.suffix in (".ts", ".js") or (entry.is_dir() and entry.name[0] != "." and entry.name != "node_modules")]
    return found


def mcp(ctx: Ctx) -> list[Server]:
    servers = _config(ctx).get("mcp")
    out = []
    for name, spec in servers.items() if isinstance(servers, dict) else ():
        if not isinstance(spec, dict):
            continue
        argv = spec.get("command") if isinstance(spec.get("command"), list) else []
        url = spec.get("url")
        out.append(Server(name=str(name), transport=transport_of(spec.get("type"), command=argv, url=url),
                          target=safe.target(command=argv[0] if argv else None, args=argv[1:], url=url),
                          status="disabled" if spec.get("enabled") is False else "configured"))
    return out


def _plugin(spec: object, scope: object) -> Optional[Plugin]:
    text = str(spec or "").strip()
    if not text:
        return None
    where = _SCOPES.get(str(scope)) if scope else None
    if text.lower().startswith("file:") or _PATH_SPEC.match(text):
        path = unquote(urlsplit(text).path) if text.lower().startswith("file:") else text
        name = re.split(r"[\\/]", path.rstrip("\\/"))[-1]
        return Plugin(name=name or "local file", source=" · ".join(p for p in ("file", where) if p))
    m = _NPM_SPEC.match(text)
    if m:
        return Plugin(name=m["name"], version=m["version"], source=" · ".join(p for p in ("npm", where) if p))
    return Plugin(name=safe.url_target(text) or "unrecognized plugin entry", source=where)


def plugins(ctx: Ctx) -> list[Plugin]:
    data = _config(ctx)
    origins = data.get("plugin_origins")
    if isinstance(origins, list):
        rows = [(o.get("spec"), o.get("scope")) for o in origins if isinstance(o, dict)]
    else:
        rows = [(s, None) for s in data.get("plugin") or () if isinstance(s, str)]
    return [p for p in (_plugin(spec, scope) for spec, scope in rows) if p]


def _global_dir(ctx: Ctx) -> Path:
    return (ctx.env_path("XDG_CONFIG_HOME") or ctx.home / ".config") / "opencode"


def keys_of(doc: Optional[dict], name: str) -> Optional[tuple[str, ...]]:
    """설정 파일이 그 서버를 적은 자리 - 2.x 꼴은 `mcp.servers` 아래, 1.x 꼴은 `mcp` 바로 아래다. 둘 다 있으면 2.x 는 앞의 것을 쓴다. 없으면 None."""
    held = doc.get("mcp") if doc else None
    if not isinstance(held, dict):
        return None
    grouped = held.get("servers")
    # `servers` 라는 이름의 1.x 서버는 자기 `type` 을 갖는다 - 2.x 의 묶음이 아니다
    if isinstance(grouped, dict) and not isinstance(grouped.get("type"), str) and isinstance(grouped.get(name), dict):
        return "mcp", "servers"
    return ("mcp",) if isinstance(held.get(name), dict) else None


def _defining_file(ctx: Ctx, name: str) -> tuple[Path, tuple[str, ...]]:
    """(전역 파일 가운데 그 서버를 적은 마지막 파일, 그 안의 자리). 뒤 파일이 앞 파일을 덮는다. 없으면 409, JSONC 가 하나라도 있으면 409."""
    found = None
    for file_name in opencode_cli.SETTINGS_FILES:
        path = _global_dir(ctx) / file_name
        keys = keys_of(write.read_json(ctx, path), name)
        if keys:
            found = (path, keys)
    if found is None:
        raise SwitchError(409, "OpenCode reads this server from a file other than its global config, so it has no switch here")
    return found


def refuse_mcp(ctx: Ctx, server: Server) -> str | None:
    _defining_file(ctx, server.name)
    return None


def set_mcp(ctx: Ctx, server: Server, enabled: bool) -> Edited | None:
    path, keys = _defining_file(ctx, server.name)
    field, value = ("disabled", not enabled) if len(keys) > 1 else ("enabled", enabled)
    return write.set_field(ctx, path, (*keys, server.name), field, value)


_ROW = re.compile(r"^●\s+[✓○⚠✗]?\s*(?P<name>.+?)\s+(?P<status>connected(?: \(OAuth\))?|disabled|needs authentication|"
                  r"needs client registration|failed|not initialized)$")
_STATUS = {"connected": "connected", "connected (OAuth)": "connected", "disabled": "disabled",
           "needs authentication": "needs_auth", "needs client registration": "needs_auth", "failed": "failed",
           "not initialized": "unknown"}
_EXE_SUFFIX = re.compile(r"\.(exe|cmd|bat|ps1)$", re.IGNORECASE)
#: 2.x 는 로컬 서버가 콘솔 코드 페이지로 적은 말을 UTF-8 로 읽어 깨진 글자로 싣는다(한국어 Windows 실측) - 깨진 토막은 줄임표 하나로 접는다
_UNREADABLE = re.compile(r"\ufffd(?:[^A-Za-z0-9]*\ufffd)*")


def _line_target(line: str) -> Optional[str]:
    words = line.split()
    if not words:
        return None
    if re.search(r"[\\/]", words[0]) and not _EXE_SUFFIX.search(words[0]):
        return None      # 공백 든 경로가 낱말로 갈렸을 수 있다 — 어디까지가 실행 파일인지 모른다
    return safe.command_target(words[0], words[1:])


#: 2.x 가 서버 하나를 기다리는 시간은 30초다(`mcp.timeout.startup` 의 기본값). 그것을 두 번 넘기면 붙는 중이라고 말하고 끝낸다
_LIVE_SECONDS = 75.0
#: 설정에 있는데 목록에 오르지 않는 서버(`mcp.use` 정책이 막은 것)는 목록이 이만큼 그대로면 더 기다리지 않는다
_STILL_SECONDS = 5.0
_ASK_EVERY = 0.4
_SECOND_STATUS = {"connected": "connected", "disabled": "disabled", "needs_auth": "needs_auth", "failed": "failed"}


def _asked(ctx: Ctx, names: set[str]) -> list[dict]:
    """이 확인만의 서버에 모든 서버의 상태가 정해질 때까지 묻는다."""
    try:
        with opencode_cli.own_server([ctx.command], env=ctx.env, cwd=ctx.cwd, source="harness_inventory") as ask:
            begin = changed = time.monotonic()
            seen: Optional[list[dict]] = None
            while True:
                answer = ask("/api/mcp")
                rows = [row for row in answer.get("data") or [] if isinstance(row, dict) and isinstance(row.get("status"), dict)]
                now = time.monotonic()
                if rows != seen:
                    seen, changed = rows, now
                settled = all(row["status"].get("status") != "pending" for row in rows)
                known = names <= {str(row.get("name")) for row in rows}
                if (settled and (known or now - changed > _STILL_SECONDS)) or now - begin > _LIVE_SECONDS:
                    return rows
                time.sleep(_ASK_EVERY)
    except (OSError, ValueError, RuntimeError, httpx.HTTPError) as e:
        _log.warning("opencode server check failed (%s): %s", ctx.agent_id, type(e).__name__)
        raise InventoryError("Could not check tools. Try again.", diagnostic=type(e).__name__) from None


def _live_second(ctx: Ctx) -> list[Server]:
    configured = {server.name: server for server in mcp(ctx)}
    if not configured:
        return []        # 띄워 볼 것이 없다 - 서버도 띄우지 않는다
    out = []
    for row in _asked(ctx, set(configured)):
        name, state = str(row.get("name") or ""), row["status"]
        status = _SECOND_STATUS.get(str(state.get("status")), "unknown")
        detail = safe.reason(_UNREADABLE.sub("…", str(state.get("error") or ""))) if status in ("failed", "needs_auth") else None
        if state.get("status") == "pending":
            detail = "Still connecting"
        out.append(replace(configured.get(name) or Server(name=name), status=status, detail=detail))
    return out


def live(ctx: Ctx) -> list[Server]:
    if opencode_cli.is_second(ctx.command):
        return _live_second(ctx)
    rows: list[tuple[str, str, list[str]]] = []
    for raw in strip_ansi(ctx.run("mcp", "list", timeout=90)).splitlines():
        line = raw.strip()
        m = _ROW.match(line)
        if m:
            rows.append((m["name"], m["status"], []))
        elif rows and line.startswith("│") and line[1:].strip():
            rows[-1][2].append(line[1:].strip())
    out = []
    for name, word, lines in rows:
        where = lines[-1] if lines else ""
        status = _STATUS[word]
        if word == "connected (OAuth)":
            detail = "Signed in with OAuth"
        elif status in ("failed", "needs_auth") and len(lines) > 1:
            detail = safe.reason(" ".join(lines[:-1]))
        else:
            detail = None
        is_url = "://" in where
        out.append(Server(name=name, transport="http" if is_url else ("stdio" if where else "unknown"),
                          target=safe.url_target(where) if is_url else _line_target(where),
                          status=status, detail=detail))
    return out

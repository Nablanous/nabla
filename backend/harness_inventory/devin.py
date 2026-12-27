"""Devin — `devin mcp list` 와 `devin plugins list`(3000.11.3, 2026-10-28 이 기계 실측). 둘 다 설정만 읽는다(0.2초, 서버를 안 띄운다).

- 목록은 Devin 자기 설정(`%APPDATA%\\devin\\mcp_config.json`)에 Claude Code 의 `~/.claude.json` 최상위 `mcpServers`(그 파일의
  `"disabled": true` 도 따른다)와 `~/.cursor/mcp.json` 을 합친 것이다. 이 기계의 여덟 줄은 모두 들여온 것이다. 출처를 찍지 않으므로
  이름으로 세 파일에 맞춰 보고 맞은 파일의 항목에서 전송 · 대상 · 출처를 꺼낸다. 들여오기는 OS 프로필 폴더 기준이라 환경 변수로
  안 옮겨진다 — 그래서 `CLAUDE_CONFIG_DIR` 가 아니라 홈의 `.claude.json` 을 본다. 같은 이름이 여러 파일에 있을 때 어느 쪽이
  이기는지는 확인하지 못해 Devin · Claude Code · Cursor 순으로 고른다.
- `Command:` 줄은 인자를 원문으로 싣는다(`--api-key …`). 파일에 맞는 항목이 없으면 URL 은 origin 만, 명령은 첫 낱말의 실행 파일
  이름만 쓴다. `devin mcp get` 은 env · 헤더 값을 찍으므로 부르지 않는다. 줄 순서는 돌 때마다 바뀐다(이름순은 오케스트레이터가 맞춘다).
- 비대화형 연결 확인이 없다(`doctor --json` 에 MCP 검사가 없다). 부를 때마다 `%APPDATA%\\devin\\cli\\logs` 에 2 KB 짜리 기록이 생긴다.
- `plugins list` 는 빈 경우(`No plugins installed.`)만 실제로 확인했다. 줄 모양은 바이너리 안의 글 조각(`v<판>` · `unversioned` ·
  `[blocked by …]`)으로 짐작한 것이라 차단 표시만 꺼짐으로 읽고 나머지 켜짐은 모름으로 둔다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from backend.executor.adapters.cli_common import strip_ansi
from backend.harness_inventory import safe, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Method, Plugin, Server, transport_of

NAME = "Devin"
# 외부 에이전트 어댑터(ExternalCLIAdapter)는 격리 모드에서도 HOME 을 옮기지 않는다(D62) — 개인 MCP 가 그대로 붙는다
ISOLATION_STRIPS_MCP = False

MCP = Method("`devin mcp list` (configured only; includes servers imported from Claude Code and Cursor)")
PLUGINS = Method("`devin plugins list`")
LIVE = None
# D693 - Devin 자기 설정의 서버만 끈다. 들여온 서버에는 "not found in user config" 로 실패한다(3000.11.3 임시 홈 실측)
SET_MCP = Method("`devin mcp disable` or `devin mcp enable` with `--scope user`")
SET_PLUGIN = None
NO_SWITCH = "Devin has no command to turn plugins off"
_IMPORTED = {"from Claude Code": "Claude Code", "from Cursor": "Cursor"}

_ROW = re.compile(r"^ {2}(?P<mark>[•✗])\s+(?P<name>.+?)(?P<off>\s+\(disabled\))?\s*$")
_FIELD = re.compile(r"^ {4}(?P<key>Command|URL):\s*(?P<value>.*)$")
_PLUGIN_ROW = re.compile(r"^ {2}(?! )[•*-]?\s*(?P<name>[A-Za-z0-9][\w.@/:-]*)(?P<rest>.*)$")
_VERSION = re.compile(r"(?:^|\s)v(?P<v>\d[\w.+-]*)")


def _sources(ctx: Ctx) -> list[tuple[str, dict]]:
    appdata = ctx.env_path("APPDATA") or ctx.home / "AppData" / "Roaming"
    files = ((appdata / "devin" / "mcp_config.json", "Devin"),
             (ctx.home / ".claude.json", "from Claude Code"),
             (ctx.home / ".cursor" / "mcp.json", "from Cursor"))
    out = []
    for path, label in files:
        try:
            data = ctx.read_json(path)
        except InventoryError:
            continue        # 목록은 Devin 이 낸 것이다 — 그 파일을 못 읽으면 출처만 비운다
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if isinstance(servers, dict):
            out.append((label, servers))
    return out


def _url(spec: dict) -> object:
    return spec.get("url") or spec.get("serverUrl")


def _match(sources: list[tuple[str, dict]], name: str, kind: Optional[str]) -> Optional[tuple[str, dict]]:
    """줄의 종류(`Command` · `URL`)와 같은 종류의 항목만 받는다 — 같은 이름의 다른 서버를 붙이지 않게."""
    for label, servers in sources:
        spec = servers.get(name)
        if not isinstance(spec, dict):
            continue
        if (kind == "URL" and _url(spec)) or (kind == "Command" and spec.get("command")):
            return label, spec
    return None


def _first_word(text: str) -> str:
    text = text.strip()
    if text.startswith('"'):
        return text[1:].split('"', 1)[0]
    return text.split(None, 1)[0] if text else ""


def _rows(text: str) -> list[dict]:
    rows: list[dict] = []
    for line in text.splitlines():
        m = _ROW.match(line)
        if m:
            rows.append({"name": m["name"], "off": m["mark"] == "✗" or bool(m["off"]), "kind": None, "value": ""})
            continue
        f = _FIELD.match(line)
        if f and rows and rows[-1]["kind"] is None:
            rows[-1]["kind"], rows[-1]["value"] = f["key"], f["value"]
    return rows


def mcp(ctx: Ctx) -> list[Server]:
    text = strip_ansi(ctx.run("mcp", "list", timeout=20))
    if not text.strip() or text.strip().startswith("No MCP servers configured"):
        return []
    rows = _rows(text)
    if not rows:
        raise InventoryError("`devin mcp list` printed something Nabla can't read")
    sources = _sources(ctx)
    out = []
    for row in rows:
        status = "disabled" if row["off"] else "configured"
        hit = _match(sources, row["name"], row["kind"])
        if hit is not None:
            label, spec = hit
            out.append(Server(name=row["name"], status=status, source=label,
                              transport=transport_of(spec.get("type") or spec.get("transport"),
                                                     command=spec.get("command"), url=_url(spec)),
                              target=safe.target(command=spec.get("command"),
                                                 args=spec["args"] if isinstance(spec.get("args"), list) else (),
                                                 url=_url(spec))))
        elif row["kind"] == "URL":
            out.append(Server(name=row["name"], status=status, transport=transport_of(None, url=row["value"]),
                              target=safe.url_target(row["value"])))
        elif row["kind"] == "Command":
            out.append(Server(name=row["name"], status=status, transport="stdio",
                              target=safe.command_target(_first_word(row["value"]))))
        else:
            out.append(Server(name=row["name"], status=status))
    return out


def plugins(ctx: Ctx) -> list[Plugin]:
    text = strip_ansi(ctx.run("plugins", "list", timeout=20))
    if not text.strip() or text.strip().startswith("No plugins installed"):
        return []
    out = []
    for line in text.splitlines():
        m = _PLUGIN_ROW.match(line.rstrip())
        if m is None or m["name"].endswith(":") or line.strip().lower().startswith("installed plugins"):
            continue        # 머리줄 · `note:` 같은 안내 줄
        version = _VERSION.search(m["rest"])
        out.append(Plugin(name=m["name"], version=version["v"] if version else None,
                          enabled=False if "[blocked" in m["rest"] else None))
    if not out:
        raise InventoryError("`devin plugins list` printed something Nabla can't read")
    return out


def refuse_mcp(ctx: Ctx, server: Server) -> Optional[str]:
    if server.source in _IMPORTED:
        return f"Imported from {_IMPORTED[server.source]}. Turn it off there."
    if server.source != "Devin":
        return "Nabla can't tell which file Devin read this server from, so it has no switch here"
    return write.name_refusal(server.name)


def set_mcp(ctx: Ctx, server: Server, enabled: bool) -> None:
    write.run(ctx, "mcp", "enable" if enabled else "disable", server.name, "--scope", "user", names=(server.name,))

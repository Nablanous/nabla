"""사람의 화면이 열쇠 대신 읽는 이름(D770) - Settings › Memory 와 Agent Hub 의 기억 줄.

- `place_name`: 그 기억이 속한 프로젝트 · Agent Team · 개인 에이전트의 이름.
- `agent_name`: 저장한 에이전트의 이름 - 채팅 엔진의 계정(`basic:<instance>`) · Chat 의 팀(`squad--<토큰>`) · 바깥 MCP 앱(`basic:mcp-<앱>`) · 개인 에이전트 · 연결. 에이전트가 곁에
  두는 노트(D546)에는 그 주인의 이름이다.

모르는 이름은 싣지 않는다 - 화면이 일반 낱말로 쓴다. 로스터 에이전트의 이름은 화면이 이미 읽어 둔 로스터에서 찾는다. 파일만 읽고, 읽기가 실패해도 검색을 막지 않는다.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from backend.memory import contexts

_OUTSIDE_APP = "basic:mcp-"


def _quiet(read: Callable[[], Any], default: Any) -> Any:
    try:
        return read()
    except Exception:  # noqa: BLE001 - 이름은 덤이다. 등록부 · 로스터의 어떤 실패도 검색을 막지 않는다
        return default


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _places(keys: set[str]) -> dict[str, str]:
    from backend import projects, storage

    out: dict[str, str] = {}
    if any(k.startswith(contexts.PROJECT) for k in keys):
        for row in _quiet(lambda: projects.list_projects(include_hidden=True), []):
            out[contexts.PROJECT + row["project_id"]] = _text(row.get("name"))
    teams = {k[len(contexts.TEAM):] for k in keys if k.startswith(contexts.TEAM)}
    if teams:
        for sid, doc in _quiet(lambda: storage.structure_snapshot(teams), {}).items():
            out[contexts.TEAM + sid] = _text(((doc or {}).get("meta") or {}).get("name"))
    return out


class _Agents:
    """한 읽기 안에서 쓰는 이름표 - id 마다 한 번만 찾는다."""

    def __init__(self) -> None:
        self._found: dict[str, str] = {}
        self._chat: Optional[Callable[[Any], str]] = None
        self._teams: Optional[dict[str, str]] = None

    def name(self, ref: Any) -> str:
        if not isinstance(ref, str) or not ref or ref.startswith(("nabla:", "roster:")):
            return ""
        if ref not in self._found:
            self._found[ref] = _quiet(lambda: self._look_up(ref), "")
        return self._found[ref]

    def anyone(self, ref: Any) -> str:
        """로스터 에이전트의 이름도 여기서 찾는다 — 팀 기억을 읽는 사람은 로스터를 읽을 수 없는 동료일 수 있다."""
        from backend.chat_transcript import agent_name

        name = self.name(ref) or (_quiet(lambda: agent_name(ref), "") if ref else "")
        return "" if name == ref else name

    def _look_up(self, ref: str) -> str:
        from backend import chat_engine_leads, chat_engines, reports, tasks

        if ref.startswith(_OUTSIDE_APP):
            return ref[len(_OUTSIDE_APP):].replace("-", " ").strip().title()
        if chat_engine_leads.TEAM_AGENT_RE.fullmatch(ref):
            self._teams = chat_engine_leads.team_names() if self._teams is None else self._teams
            return self._teams.get(ref, "")
        if ref.startswith("basic:"):
            self._chat = self._chat or chat_engines.display_namer()
            return _text(self._chat(ref[len("basic:"):]))
        ident = ref.removeprefix("personal:")
        return _text((reports.get_agent(ident) or {}).get("name")) or _text((tasks.get_connection(ident) or {}).get("name"))


def namer() -> Callable[[Any], str]:
    """한 읽기 안에서 여러 번 부르는 이름 - 에이전트, 팀, 개인 에이전트, 연결의 id 를 받는다. 모르면 빈 글이다."""
    return _Agents().anyone


def with_agent(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """잠근 기억의 요청(D785)에 청한 에이전트의 이름을 더한다 — 이름을 모르면 id 다(누구의 청인지는 있어야 답한다)."""
    agents = _Agents()
    return [{**row, "agent_name": agents.anyone(row["agent"]) or row["agent"]} for row in rows]


def with_author(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """팀 기억의 줄에 저장한 에이전트의 이름을 더한다 — 모르면 더하지 않는다."""
    agents = _Agents()
    named = [(row, agents.anyone((row.get("provenance") or {}).get("agent"))) for row in rows]
    return [{**row, "agent_name": name} if name else row for row, name in named]


def with_owner(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """에이전트가 곁에 두는 노트(core 블록, D546)에 그 에이전트의 이름을 더한다 — 모르면 더하지 않는다."""
    agents = _Agents()
    named = [(block, agents.name(block.get("agent_id"))) for block in blocks]
    return [{**block, "agent_name": name} if name else block for block, name in named]


def attach(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """아는 이름을 더한 새 줄들."""
    keys = {contexts.canonical(row["task_id"]) for row in rows if contexts.is_context(row.get("task_id"))}
    places, agents = _places(keys), _Agents()
    out = []
    for row in rows:
        prov = row.get("provenance") or {}
        key = row.get("task_id")
        place = places.get(contexts.canonical(key), "") if contexts.is_context(key) else agents.name(row.get("owner_agent_id"))
        agent = agents.name(prov.get("agent") or prov.get("connection"))
        out.append({**row, **({"place_name": place} if place else {}), **({"agent_name": agent} if agent else {})})
    return out

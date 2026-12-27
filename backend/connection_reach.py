"""개인 에이전트의 연결이 닿는 것(D813) - 이 PC 의 켜 둔 에이전트, 저장된 팀, 등록된 프로젝트 전부다.

연결 문서의 `allow.all` 이 그 표지다. 목록은 적어 두지 않고 읽을 때마다 지금 있는 것으로 편다. 그래서 에이전트 · 팀 · 프로젝트를 새로 만들면 곧바로 쓸 수 있고, 연결마다 고를 것이
없다. 무엇을 할 수 있는가는 그대로 따로다 - 능력(`can`), 권한 상한(`allow.max_permission`), 먼저 묻기(`pa_confirmation`).

- **켤 수 있는 연결.** 이 PC 주인의 개인 에이전트(구역이 없는 `personal`)와, 원격 앱들이 지나는 이 PC 의 연결(`HOME`)이다. 공개 게이트웨이의 연결처럼 구역이 있는 것에는 없다.
- **표지가 없는 연결은 적힌 목록만 쓴다.** 주인이 일부러 좁혀 둔 것일 수 있어 저절로 넓히지 않는다. 화면이 얼마나 좁은지(`limits`)를 말하고 한 번에 푼다.
- **읽는 문은 `allow` 하나다.** 연결의 범위를 재는 코드는 문서의 칸을 직접 읽지 않는다. 문서를 통째로 넘기는 자리는 `opened` 의 사본을 넘긴다 - 그 사본은 저장하지 않는다.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Mapping, Optional

HOME = "pc-home"                              # 원격 앱들이 지나는 이 PC 의 연결(D754) - 짝짓기가 만든다
HINT = "allow.all is only for personal agents of this computer's owner"


def may_open(conn_id: Any, kind: Any, tenant: Any) -> bool:
    """`allow.all` 을 켤 수 있는 연결인가."""
    return tenant is None and (kind == "personal" or conn_id == HOME)


def is_open(conn: Any) -> bool:
    """이 연결이 이 PC 의 것을 모두 쓰는가."""
    allow = conn.get("allow") if isinstance(conn, Mapping) else None
    return isinstance(allow, Mapping) and allow.get("all") is True and may_open(conn.get("id"), conn.get("kind"), conn.get("tenant"))


def _given(conn: Any) -> dict[str, Any]:
    return conn["allow"] if isinstance(conn, Mapping) and isinstance(conn.get("allow"), dict) else {}


def allow(conn: Any) -> dict[str, Any]:
    """집행할 범위 - 적힌 `allow` 이고, 모두 쓰는 연결이면 에이전트 · 팀 · 폴더가 지금 있는 것 전부다."""
    given = _given(conn)
    return {**given, "agents": _agents(conn), "teams": _teams(), "workspace_roots": folders(conn)} if is_open(conn) else given


def folders(conn: Any) -> list[dict[str, Any]]:
    """작업 폴더만 - `{name, path}`. 적힌 폴더의 이름은 그대로이고, 모두 쓰는 연결이면 등록된 프로젝트의 클론이 더 선다."""
    own = _written(_given(conn))
    if not is_open(conn):
        return own
    paths = {os.path.normcase(root["path"]) for root in own}
    return [*own, *(root for root in _projects({root["name"] for root in own}) if os.path.normcase(root["path"]) not in paths)]


def opened(conn: dict[str, Any]) -> dict[str, Any]:
    """범위를 편 사본. 표지를 떼므로 받은 쪽이 거기서 더 좁힐 수 있다(`pc_home_callers.scoped_pc_connection`)."""
    if not is_open(conn):
        return conn
    return {**conn, "allow": {key: value for key, value in allow(conn).items() if key != "all"}}


def widened(given: Mapping[str, Any]) -> dict[str, Any]:
    """`allow` 를 "모두"로 바꾼 것. 이제 뜻이 없는 목록과 등록된 프로젝트의 폴더는 걷고, 사람이 따로 더한 폴더만 남긴다."""
    projects = {os.path.normcase(root["path"]) for root in _projects(set())}
    kept = [root for root in _written(given) if os.path.normcase(root["path"]) not in projects]
    return {**given, "all": True, "agents": [], "teams": [], "workspace_roots": kept}


def limits(conn: Any, scope: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, list[int]]]:
    """얼마나 좁은가 - 좁은 것마다 `[쓸 수 있는 수, 전체]` 이고 모두 쓰면 None 이다. `scope` 는 그 위에 더 좁힌 범위(원격 앱 하나의 것)다."""
    if not isinstance(conn, Mapping) or not may_open(conn.get("id"), conn.get("kind"), conn.get("tenant")):
        return None
    now = allow(conn) if scope is None else scope
    everything = allow({**conn, "allow": {"all": True}})
    roots = [Path(root["path"]) for root in _written(now)]
    held = {"projects": ([root for root in everything["workspace_roots"] if _inside(root["path"], roots)], everything["workspace_roots"]),
            "agents": ([one for one in everything["agents"] if one in (now.get("agents") or [])], everything["agents"]),
            "teams": ([one for one in everything["teams"] if one in (now.get("teams") or [])], everything["teams"])}
    return {name: [len(some), len(every)] for name, (some, every) in held.items() if len(some) < len(every)} or None


def covers_projects(conn: Mapping[str, Any]) -> bool:
    """적힌 폴더가 등록된 프로젝트를 모두 품는가 - 주인이 폴더를 좁히지 않은 연결이다. 등록부를 읽지 못하면 그 실패를 올린다 - 모른 채 "모두" 라고 답하지 않는다."""
    from backend import projects

    roots = [Path(root["path"]) for root in _written(_given(conn))]
    return all(_inside(root["path"], roots) for root in _clones(projects.list_projects(), set()))


def _agents(conn: Mapping[str, Any]) -> list[str]:
    """켜 둔 에이전트. Del 과 그 식구, 그리고 이 연결을 쓰는 개인 에이전트 자신은 뺀다 - 제가 저에게 일을 맡기지 않는다."""
    from backend import reports, roster, tasks
    from backend.agent_ids import is_reserved

    itself = (reports.agent_for_connection(conn.get("id")) or {}).get("runtime_agent")
    hermes = conn.get("service") == "hermes"
    return [doc["id"] for doc in roster.list_agents()
            if isinstance(doc, dict) and isinstance(doc.get("id"), str) and tasks._AGENT_ID.fullmatch(doc["id"]) and doc["id"] != itself
            and doc.get("enabled") is not False and doc.get("platform_agent") is not True and not is_reserved(doc["id"])
            and not (hermes and roster.hermes_profile_of_agent(doc))]


def _teams() -> list[str]:
    from backend import chat_engine_leads

    return [team["meta"]["id"] for team in chat_engine_leads._saved_teams()]


def _written(given: Mapping[str, Any]) -> list[dict[str, Any]]:
    """문서에 적힌 폴더 가운데 이름과 경로가 있는 것."""
    rows = given.get("workspace_roots")
    return [root for root in rows if isinstance(root, dict) and isinstance(root.get("name"), str)
            and isinstance(root.get("path"), str)] if isinstance(rows, list) else []


def _projects(taken: set[str]) -> list[dict[str, str]]:
    """등록된 프로젝트의 폴더(`_clones`). 등록부를 읽지 못하면 하나도 없다(좁은 쪽)."""
    from backend import projects

    try:
        return _clones(projects.list_projects(), taken)
    except (projects.ProjectError, OSError):
        return []


def _clones(found: list[dict[str, Any]], taken: set[str]) -> list[dict[str, str]]:
    """프로젝트의 클론마다 `{name, path}` - 이름은 프로젝트의 이름에서 짓고 `taken` 과 겹치지 않는다. 지금 없는 폴더는 뺀다. 숨긴 프로젝트는 `found` 에 없다."""
    from backend import tasks

    names, places, out = set(taken), set(), []
    for project in found:
        for clone in project.get("clones") or []:
            try:
                path = tasks._root_path(clone.get("path"))
            except tasks.Invalid:
                continue
            if os.path.normcase(path) in places or not Path(path).is_dir():
                continue
            name = _free_name(next(filter(None, map(_slug, (project.get("name"), project.get("project_key"), Path(path).name))), "project"), names)
            names.add(name)
            places.add(os.path.normcase(path))
            out.append({"name": name, "path": path})
    return out


def _slug(label: Any) -> str:
    """작업 폴더의 별칭 꼴 - 소문자 · 숫자 · `.` · `_` · `-` 뿐이다. 남는 글자가 없으면 빈 글이다."""
    return re.sub(r"[^a-z0-9._-]+", "-", label.lower()).strip("-._")[:56].rstrip("-._") if isinstance(label, str) else ""


def _free_name(base: str, taken: set[str]) -> str:
    return base if base not in taken else next(name for n in range(2, len(taken) + 3) if (name := f"{base}-{n}") not in taken)


def _inside(path: str, roots: list[Path]) -> bool:
    from backend import safepath

    return any(safepath.inside(root, Path(path)) for root in roots)

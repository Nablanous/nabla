"""run 을 넘어 이어지는 과제 열쇠 — 컨텍스트 열쇠(D715).

과제 기억의 열쇠는 원래 한 번의 일에 묶였다(`task_…` · `run:<id>` · `chat:<id>` · `engine:<스레드>`). 컨텍스트 열쇠는 같은 과제 범위에 두
이름공간을 더해 여러 일이 한 기억을 나누게 한다.

- `team:<structure_id>` — 저장된 Agent Team 하나. 그 팀의 run · 재개 · Routine 회차가 같은 기억을 읽고 쓴다.
- `project:<project_id>` — 등록한 프로젝트 하나(`backend/projects.py` 의 `project_id`). 그 프로젝트 폴더에서 도는 노드(팀 · 에이전트 하나 ·
  단발 실행)와 그 프로젝트의 채팅 엔진 스레드가 같은 기억을 읽는다.

한 번의 일의 열쇠와 달리 컨텍스트 열쇠는 여러 사람의 일이 같은 값을 가질 수 있다. 그래서 이 열쇠로 쓴 행에는 주인(`owner_id`)을 찍고
에이전트는 자기 주인의 행만 읽는다(`policy.TaskPolicy`). 바깥 연결은 그에 더해 Workspace 가 적히지 않은 행만이다. 스키마는
그대로다 — 과제 칸(`task_id`, 160자)에 든 글이 늘었을 뿐이다.

러너 · 채팅 엔진 · 사람이 열쇠를 묶은 바깥 연결(`of_connection`, D719)은 이 열쇠를 호출자의 묶인 과제(`Caller.task_ids`)에 더한다. 과제 기억의 기본 열쇠(`Caller.primary_task`)로는 고르지 않는다.
범위를 주지 않은 쓰기는 Nabla 의 세션이면 그 프로젝트의 열쇠로 간다(`policy.with_default_scope`, D770) — 팀의 열쇠는 에이전트가 `task_id` 로 고른다. 이 모듈의 조회는 실패하면 열쇠를
더하지 않는다(닫는 쪽). 확인하지 못한 것과 프로젝트가 아닌 것을 가르는 쪽은 `look_up` 을 부른다.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Iterable, Optional

_log = logging.getLogger("nabla.memory")

TEAM = "team:"
PROJECT = "project:"
_LEGACY_TEAM = "squad:"
PREFIXES = (TEAM, _LEGACY_TEAM, PROJECT)


def canonical(key: str) -> str:
    return TEAM + key[len(_LEGACY_TEAM):] if isinstance(key, str) and key.startswith(_LEGACY_TEAM) else key


def spellings(key: str) -> tuple[str, ...]:
    """이전 행도 같은 팀의 과제 기억이다. 소유자와 작업 폴더의 범위는 그대로 둔다."""
    name = canonical(key)
    if isinstance(name, str) and name.startswith(TEAM):
        return name, _LEGACY_TEAM + name[len(TEAM):]
    return (name,)



#: `backend/storage.py` 의 구조 id(`_SID_RE`)와 같은 글자
_TEAM_ID = re.compile(r"^[A-Za-z0-9가-힣_.-]{1,80}$")
#: `backend/projects.py` 의 `project_id`(sha256 앞 16자)
_PROJECT_ID = re.compile(r"^[0-9a-f]{16}$")
#: 재개의 재개를 거슬러 올라가는 깊이 — 러너의 `_RESUME_LINEAGE_MAX` 와 같은 뜻의 바닥
LINEAGE_MAX = 16


def is_context(task_id: Any) -> bool:
    """컨텍스트 열쇠인가 — 여러 일과 여러 사람이 같은 값을 가질 수 있는 과제 열쇠."""
    return isinstance(task_id, str) and task_id.startswith(PREFIXES)


def team(structure_id: Any) -> Optional[str]:
    """구조 id → `team:<id>`. 구조 id 의 꼴이 아니면 None."""
    return TEAM + structure_id if isinstance(structure_id, str) and _TEAM_ID.fullmatch(structure_id) else None


def project(project_id: Any) -> Optional[str]:
    """프로젝트 id → `project:<id>`. 프로젝트 id 의 꼴이 아니면 None."""
    return PROJECT + project_id if isinstance(project_id, str) and _PROJECT_ID.fullmatch(project_id) else None


def project_of_key(project_key: Any) -> Optional[str]:
    """프로젝트 열쇠(`project_key`) → `project:<project_id>`."""
    if not isinstance(project_key, str) or not project_key:
        return None
    from backend import projects

    try:
        return project(projects.project_id(project_key))
    except Exception:  # noqa: BLE001 — 꼴이 틀린 열쇠는 프로젝트가 없는 것이다
        return None


def key_of(folder: Any) -> tuple[Optional[str], bool]:
    """그 폴더가 든 등록 프로젝트의 `project_key` 와 그것을 확인했는가 — 저장소 신원으로 잰다(`projects.key_for_path`). 폴더가 없거나 프로젝트가 아니면 `(None, True)`,
    등록부 · git 이 답하지 않으면 `(None, False)` 다."""
    if not folder:
        return None, True
    from backend import projects

    try:
        return projects.key_for_path(Path(folder)), True
    except Exception as exc:  # noqa: BLE001 — 등록부 · git 의 어떤 실패든 이 폴더의 프로젝트를 모르는 것이다
        _log.info("memory: the project of a folder could not be looked up (%s)", type(exc).__name__)
        return None, False


def look_up(folder: Any) -> tuple[Optional[str], bool]:
    """`key_of` 의 답을 컨텍스트 열쇠(`project:<id>`)로."""
    key, known = key_of(folder)
    return project_of_key(key), known


def project_of_path(folder: Any) -> Optional[str]:
    """`look_up` 의 열쇠만 — 공유 범위의 자리 판정(`policy.project_for`, D599)과 달리 실패가 기억을 막지 않는다. 이 열쇠는 더할 뿐이라 더하지 않는 것이 닫는 쪽이다."""
    return look_up(folder)[0]


def saved_team(structure: Any) -> Optional[str]:
    """이 run 의 구조가 저장된 Agent Team 면 `team:<id>`. 에이전트 하나와 직접 대화하는 즉석 구조(`agent_…`)와 단발 실행의 구조(`single_…`)는
    저장되지 않아 None 이다 — 그 일들은 프로젝트 열쇠로 나눈다. 저장 파일의 있음만 본다(읽지 않는다)."""
    sid = ((structure or {}).get("meta") or {}).get("id") if isinstance(structure, dict) else None
    key = team(sid)
    if key is None:
        return None
    from backend import storage

    try:
        return key if (storage.structures_dir() / f"{sid}.json").is_file() else None
    except OSError:
        return None


def for_run(structure: Any, workspace: Any, *, project_key: Optional[str] = None) -> frozenset[str]:
    """run 의 노드 세션이 묶이는 컨텍스트 열쇠 — 저장된 팀이면 `team:`, 작업 폴더가 등록 프로젝트에 들었으면 `project:`. 공유 범위의
    자리 판정이 이미 프로젝트 열쇠를 얻었으면(`project_key`) 다시 git 을 부르지 않는다. 파일 · git 을 만지므로 이벤트 루프 밖에서 부른다."""
    keys = {saved_team(structure), project_of_key(project_key) if project_key else project_of_path(workspace)}
    return frozenset(k for k in keys if k)


def lineage(prev: Any, read_run: Any) -> list[str]:
    """재개한 run 의 조상 run id — 바로 앞 run 부터 `resumed_from` 을 거슬러 간다(순환 · 깊이 상한 · 읽지 못한 조상에서 멈춘다). 조상이 쓴
    `run:<id>` 과제 기억을 재개한 run 이 이어 읽게 한다. `read_run(run_id)` 은 그 run 의 기록(dict) 또는 None."""
    out: list[str] = []
    doc = prev if isinstance(prev, dict) else None
    while doc is not None and len(out) < LINEAGE_MAX:
        rid = doc.get("run_id")
        if not isinstance(rid, str) or not rid or rid in out:
            break
        out.append(rid)
        parent = doc.get("resumed_from")
        if not isinstance(parent, str) or not parent or parent in out:
            break
        try:
            doc = read_run(parent)
        except Exception:  # noqa: BLE001 — 읽지 못한 조상에서 멈춘다
            doc = None
        if doc is None:
            out.append(parent)
    return out


#: 연결 하나에 묶는 컨텍스트 열쇠의 상한(`allow.memory_contexts`, D719)
CONNECTION_MAX = 20


def valid(key: Any) -> bool:
    """컨텍스트 열쇠의 꼴인가 — `team:<구조 id>` 또는 `project:<16자 hex>`. 그 팀 · 프로젝트가 지금 있는지는 묻지 않는다."""
    if not isinstance(key, str):
        return False
    key = canonical(key)
    if key.startswith(TEAM):
        return team(key[len(TEAM):]) is not None
    return key.startswith(PROJECT) and project(key[len(PROJECT):]) is not None


def of_connection(conn: Any) -> frozenset[str]:
    """바깥 연결에 사람이 묶은 컨텍스트 열쇠(`allow.memory_contexts`, D719) — 그 연결의 MCP 클라이언트가 이 열쇠의 과제 기억을 읽고 쓴다.
    구역(`tenant`)이 있는 연결은 묶지 않는다(이 PC 주인의 팀 · 프로젝트다 - 저장이 거절하고 손으로 고친 파일도 여기서 닫는다). 꼴이 틀린 칸 · 열쇠는
    넓게 읽지 않고 빼며 상한을 넘는 꼬리도 뺀다."""
    if not isinstance(conn, dict) or conn.get("tenant") is not None:
        return frozenset()
    allow = conn.get("allow") if isinstance(conn.get("allow"), dict) else {}
    keys = allow.get("memory_contexts")
    if not isinstance(keys, list):
        return frozenset()
    return frozenset([canonical(k) for k in keys if valid(k)][:CONNECTION_MAX])


HOME_NOTE = ("A memory you save without a scope belongs to this project, and its other sessions read it. "
             "Use scope personal only for what is true of the person you work for in every project.")


def note(task_ids: Iterable[str], *, home: Optional[str] = None) -> Optional[str]:
    """세션 꾸러미의 한 줄 — 이 세션이 쓸 수 있는 컨텍스트 열쇠와 누가 그것을 읽는지. 없으면 None. `home` 은 범위를 주지 않은 쓰기가 가는 프로젝트의
    열쇠다(`policy.default_project`, D770)."""
    keys = sorted({canonical(t) for t in task_ids if is_context(t)})
    if not keys:
        return None
    parts = []
    for key in keys:
        if key == home:
            continue
        if key.startswith(TEAM):
            parts.append(f"task_id {key} for later runs of this team")
        else:
            parts.append(f"task_id {key} for other sessions in this project")
    lines = [HOME_NOTE] if home in keys else []
    if parts:
        lines.append("To share a memory beyond this run, call memory_write with scope task and " + "; or ".join(parts) + ".")
    return " ".join([*lines, "Only the person you work for reads these."])

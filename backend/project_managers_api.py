"""프로젝트를 맡은 비서(D813)의 라우트.

- **주인의 길**(`/api/project-managers` · `/api/projects/{id}/manager*`). 누가 맡았는지 보고, 거두고, 할 말을 남긴다. 맡기는 라우트는 없다 - 사람은 제 비서에게 말로 맡긴다(`project_manage`).
- **비서의 길**(`/api/connections/{conn_id}/managed-projects*`). 도구 `project_manage` · `project_status` · `project_report`와 조직의 할 일 도구 둘이 부른다. 코딩 스레드와 같은 문
  (`assistant_threads_api._serve`)이라 연결의 철회와 능력을 다시 재고, 짝지은 PC 가 있으면 그 PC 의 비서로 답한다.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from fastapi import APIRouter, Body, HTTPException, Request

from backend import api_errors, audit, chat_operate, project_room, projects, reports, storage, tasks
from backend.api_auth import require_human, require_session
from backend.assistant_threads_api import _serve
from backend.project_managers import desk, facts, store, who

router = APIRouter()
_log = logging.getLogger("nabla.project_managers")
NOBODY = "No personal agent manages this project"


def _answer(work: Callable[[], Any]) -> Any:
    try:
        return work()
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except projects.ProjectError as exc:
        missing = str(exc).startswith("Project not found;")
        raise HTTPException(404 if missing else 400, "Project not found" if missing else api_errors.safe_api_detail(
            exc, fallback="Could not read the manager", logger=_log, context="project manager")) from None
    except TimeoutError:
        raise HTTPException(409, "Another save is in progress. Try again") from None


def _view(project: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    seen = store.last_check(project["project_id"], record["assistant"])
    return {"project_id": project["project_id"], "project": project["name"], "assistant": {**who.of(record), "bot": (record["bot"] or {}).get("id")},
            "goal": record["goal"], "check": record["check"], "last_check_at": seen,
            "report": desk.timing(project["project_id"], record, now=reports.utc_now()), "since": record["created_at"],
            "notes": [{**note, "read": seen is not None and facts.after(seen, reports.parse_stamp(note["at"]))} for note in record["notes"]],
            "stage": project["autonomy"]["stage"], "paused": project["autonomy"]["paused"]}


@router.get("/project-managers")
def list_project_managers():
    """맡긴 프로젝트 전부 - 프로젝트의 이름 순서다."""
    def rows() -> dict[str, Any]:
        records = store.load()
        found = [project for project in projects.list_projects(include_hidden=True) if project["project_id"] in records] if records else []
        return {"managers": [_view(project, records[project["project_id"]]) for project in sorted(found, key=lambda one: one["name"].casefold())]}
    return _answer(rows)


@router.get("/projects/{project_id}/manager")
def get_project_manager(project_id: str):
    """이 프로젝트를 맡은 비서 `{manager}` - 없으면 null."""
    def one() -> dict[str, Any]:
        project = projects.get_project(project_id)
        record = store.load().get(project["project_id"])
        return {"manager": _view(project, record) if record else None}
    return _answer(one)


@router.post("/projects/{project_id}/manager/notes")
def note_project_manager(project_id: str, request: Request, body: Any = Body(None)):
    """맡은 비서에게 말 하나를 남긴다 `{text}` - 비서가 다음 확인 때 읽는다(`project_status` 의 `owner_notes`). Nabla 가 비서를 깨우지는 않는다."""
    require_human(request)
    require_session(request)

    def note() -> dict[str, Any]:
        project, asked = projects.get_project(project_id), chat_operate._only(body, ("text",), ("text",))
        record = store.note(project["project_id"], asked["text"], now=reports.utc_now())
        if record is None:
            raise tasks.Conflict(NOBODY)
        return {"manager": _view(project, record)}
    return _answer(note)


@router.delete("/projects/{project_id}/manager")
def delete_project_manager(project_id: str, request: Request):
    """맡은 것을 거둔다 - 그 순간부터 비서는 이 프로젝트에서도 다시 묻는다. 보고와 스레드는 남는다."""
    require_human(request)
    require_session(request)

    def drop() -> dict[str, Any]:
        project = projects.get_project(project_id)
        before = store.drop(project["project_id"])
        if before is not None:
            project_room.poke(project["project_id"])
            audit.record("project_manager_removed", "A personal agent stopped managing a project", data_root=storage.root(),
                         detail={"project": project["project_id"], "assistant": before["assistant"]})
        return {"manager": None}
    return _answer(drop)


# ── 비서의 길 ─────────────────────────────────────────────────────────────────
@router.get("/connections/{conn_id}/managed-projects")
async def managed_projects(conn_id: str, computer: Optional[str] = None):
    """`project_status` - 이 비서가 맡은 프로젝트들과, 맡을 수 있는 그 밖의 프로젝트들."""
    return await _serve(conn_id, "project_status", {}, computer=computer)


@router.post("/connections/{conn_id}/managed-projects")
async def manage_project(conn_id: str, body: Any = Body(None)):
    """`project_manage` - 사람이 말로 맡긴 프로젝트를 맡거나, 목표 · 주기를 고치거나, 놓는다. 처음에는 비서가 사람에게 물을 말과 확인 번호를 준다."""
    return await _serve(conn_id, "project_manage", {"body": body}, request_id=body.get("request_id") if isinstance(body, dict) else None)


@router.get("/connections/{conn_id}/managed-projects/{project_id}")
async def managed_project(conn_id: str, project_id: str, computer: Optional[str] = None):
    """`project_status` - 맡은 프로젝트 하나의 지금. 읽은 때를 적는다."""
    return await _serve(conn_id, "project_status", {"project_id": project_id}, computer=computer)


@router.post("/connections/{conn_id}/managed-projects/{project_id}/reports")
async def report_managed_project(conn_id: str, project_id: str, body: Any = Body(None)):
    """`project_report` - 주인에게 보고한다. 같은 request_id 의 같은 보고는 한 번이다."""
    request_id: Optional[Any] = body.get("request_id") if isinstance(body, dict) else None
    return await _serve(conn_id, "project_report", {"project_id": project_id, "body": body}, request_id=request_id)


@router.get("/connections/{conn_id}/managed-projects/{project_id}/todos")
async def project_todos(conn_id: str, project_id: str, request: Request, subproject_id: Optional[str] = None,
                        state: str = "open", computer: Optional[str] = None):
    return await _serve(conn_id, "project_todos", {"project_id": project_id, "subproject_id": subproject_id, "state": state},
                        computer=computer, recheck=getattr(request.state, "nabla_recheck", None))


@router.post("/connections/{conn_id}/managed-projects/{project_id}/todos")
async def project_todo_add(conn_id: str, project_id: str, request: Request, body: Any = Body(None)):
    return await _serve(conn_id, "project_todo_add", {"project_id": project_id, "body": body},
                        request_id=body.get("request_id") if isinstance(body, dict) else None,
                        recheck=getattr(request.state, "nabla_recheck", None))

"""dev loop(D629)의 라우트 — 연결 범위 `/api/connections/{conn_id}/projects*` 넷과 `/api/connections/{conn_id}/worktrees` 하나.

판정은 `backend/dev_loop.py` 한 곳이고, 이 파일은 HTTP 를 잇는다. MCP 다리(`nabla mcp` · `nabla mcp call` · loopback HTTP)의 도구 넷(`project_list` · `project_get` ·
`project_add` · `worktree_create`)이 부른다. 연결 열쇠는 경로의 `conn_id` 가 자기 연결일 때만 열리고(`connection_keys.ROUTES` 의 `dev_loop` 줄) 전역 토큰으로 온 다리 호출도
처리기가 연결 · 철회 · 능력 · 종류를 다시 잰다(`dev_loop.connection`). 다른 연결의 잡은 없는 것과 같은 404 다.

사람의 라우트(`/api/projects*` · `/api/worktrees`)는 그대로 `projects_api` · `worktrees_api` 다 — 같은 서비스 함수를 부르되 연결에게는 소스 셋 · 새 브랜치의 worktree 만
열고, GitHub 저장소 만들기 · 준비 명령 · worktree 뿌리 설정 · worktree 지우기는 여기에 없다(사람의 브라우저 세션만). `require_human` 은 사람의 문이라 연결 라우트에는 없다 — 연결의
문은 능력 `dev_loop` 를 사람이 브라우저 세션에서 켠 것이다.

본문은 어떤 JSON 이든 받아(`Body(None)` 의 `Any`) `dev_loop` 가 손으로 검증한다 — pydantic 의 422 가 입력을 되비추지 않게. 오류 문장은 영어 고정이다.
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import dev_loop, project_add, projects, tasks, worktrees

router = APIRouter()


def _http(exc: tasks.TaskError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _worktree_http(exc: BaseException) -> HTTPException:
    """worktree 만들기의 실패 → 상태와 문장. `worktrees_api` 와 같은 상태(거절 409 · 입력 400)이고 문장은 서비스 함수의 영어 고정 문장이다. 그 밖의 예외는 값을 싣지 않는다."""
    if isinstance(exc, worktrees.WorktreeError):
        if str(exc).startswith("Project not found;"):
            return HTTPException(404, dev_loop.PROJECT_NOT_FOUND)
        text = str(exc) + (f" (worktree {exc.worktree_id})" if exc.worktree_id else "")
        return HTTPException(exc.status_code, text)
    if isinstance(exc, projects.ProjectError):
        return _http(dev_loop._project_error(exc))
    if isinstance(exc, tasks.TaskError):
        return _http(exc)
    if isinstance(exc, OSError):
        return HTTPException(409, "Could not access this project's worktree files")
    return HTTPException(500, "Could not prepare the new worktree")


@router.get("/connections/{conn_id}/projects")
async def project_list(conn_id: str):
    """`project_list` — 숨기지 않은 프로젝트 전부(에이전트 청중의 보기)."""
    try:
        conn = await asyncio.to_thread(dev_loop.connection, conn_id)
        return await asyncio.to_thread(dev_loop.list_projects, conn)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/connections/{conn_id}/projects", status_code=202)
async def project_add_route(conn_id: str, request: Request, body: Any = Body(None)):
    """`project_add` — 폴더 등록 · 클론을 배경 잡으로 시작한다(`projects_api.add_project` 와 같은 `ProjectAddManager`). 같은 request_id 의 같은 요청은 처음 시작한 잡이다."""
    try:
        conn = await asyncio.to_thread(dev_loop.connection, conn_id)
        return await dev_loop.add_project(conn, body, request.app.state.project_add_manager, dev_loop.store(request.app))
    except tasks.TaskError as exc:
        raise _http(exc) from None
    except (project_add.ProjectAddError, projects.ProjectError) as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/connections/{conn_id}/projects/jobs/{job_id}")
async def project_job(conn_id: str, job_id: str, request: Request):
    """`project_add` 의 뒤따르기 — 이 연결이 시작한 잡의 지금 상태. `/projects/{project_id}` 보다 먼저 선언한다(`jobs` 가 프로젝트 참조로 읽히지 않게)."""
    try:
        conn = await asyncio.to_thread(dev_loop.connection, conn_id)
        return dev_loop.get_job(conn, job_id, request.app.state.project_add_manager, dev_loop.store(request.app))
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.get("/connections/{conn_id}/projects/{project_id}")
async def project_get(conn_id: str, project_id: str):
    """`project_get` — project_id 또는 이름 하나."""
    try:
        conn = await asyncio.to_thread(dev_loop.connection, conn_id)
        return await asyncio.to_thread(dev_loop.get_project, conn, project_id)
    except tasks.TaskError as exc:
        raise _http(exc) from None


@router.post("/connections/{conn_id}/worktrees")
async def worktree_create(conn_id: str, request: Request, body: Any = Body(None)):
    """`worktree_create` — 새 브랜치의 worktree 하나. `WORKTREE_WAIT` 초까지 기다리고 아직이면 202 `creating` 이다(같은 request_id 의 다음 호출이 이어 기다린다)."""
    try:
        conn = await asyncio.to_thread(dev_loop.connection, conn_id)
        pending = dev_loop.start_worktree(conn, body, dev_loop.store(request.app))
    except tasks.TaskError as exc:
        raise _http(exc) from None
    await asyncio.to_thread(pending.done.wait, dev_loop.WORKTREE_WAIT)
    request_id = body["request_id"] if isinstance(body, dict) else ""
    try:
        status, answer = dev_loop.outcome(pending, request_id)
    except Exception as exc:  # noqa: BLE001 - 배경 스레드의 실패를 그 상태 · 문장으로 옮긴다
        raise _worktree_http(exc) from None
    return JSONResponse(answer, status_code=status)

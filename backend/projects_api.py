"""프로젝트 등록과 추가 작업의 HTTP 표면. 자격과 승인 정책은 기존 앱 경계를 따른다."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import subprocess

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from backend import (api_errors, chat_engine_remote, ingress, owner_identity, project_add, project_pictures, project_room, project_sessions, projects, storage,
                     task_board, workspace)
from backend.api_auth import own_device, require_human, require_session
from backend.chat_engine import EngineError

router = APIRouter()
_log = logging.getLogger("nabla.projects")


def _problem(exc: projects.ProjectError) -> HTTPException:
    status = 404 if str(exc).startswith("Project not found;") else 400
    detail = api_errors.safe_api_detail(
        exc,
        fallback="Project not found" if status == 404 else "Could not complete the project request",
        logger=_log,
        context="projects API",
    )
    return HTTPException(status_code=status, detail=detail)


@router.get("/projects")
async def list_projects(include_hidden: bool = False):
    try:
        return await asyncio.to_thread(projects.list_projects, include_hidden=include_hidden)
    except projects.ProjectError as exc:
        raise _problem(exc) from None


def _managed(request: Request, payload: dict) -> JSONResponse:
    if payload.keys() - {"source", "request_id", "org_id"}:
        raise HTTPException(400, "Managed projects take only request_id and optional org_id")
    org_id = payload.get("org_id")
    assign = None
    if org_id is not None:
        prepare = getattr(owner_identity.current(), "managed_assignment", None)
        if prepare is None:
            raise HTTPException(404, "Organizations are unavailable")
        assign = prepare(request, org_id)
    try:
        row = project_add.managed_project(payload.get("request_id"), org_id, assign)
    except project_add.ProjectAddError as exc:
        raise HTTPException(400, str(exc)) from None
    except projects.ProjectError:
        raise HTTPException(409, "Cannot register this managed project in the requested scope") from None
    except (OSError, subprocess.SubprocessError):
        raise HTTPException(503, "Could not create the managed project. Retry with the same request_id.") from None
    return JSONResponse({"project": row}, status_code=200)


@router.post("/projects", status_code=202, responses={200: {"description": "Managed project registered"}})
async def add_project(request: Request, payload: dict = Body(...)):
    require_human(request)
    if payload.get("source") == "managed":
        require_session(request)
        return await asyncio.to_thread(_managed, request, payload)
    external = payload.get("create_github") is True
    settings = payload.get("settings")
    if external or (isinstance(settings, dict) and {"setup", "worktree_root"} & settings.keys()):
        require_session(request)
    try:
        if external:
            return await request.app.state.project_add_manager.start(payload, allow_external=True)
        return await request.app.state.project_add_manager.start(payload)
    except (project_add.ProjectAddError, projects.ProjectError) as exc:
        raise HTTPException(
            400,
            api_errors.safe_api_detail(
                exc, fallback="Could not add the project",
                logger=_log, context="add project",
            ),
        ) from None


@router.get("/projects/sources")
async def sources(defer_github: bool = False):
    # 로컬 기능은 이 서버가 안다. gh 인증은 요청한 클라이언트만 별도로 읽고 기존 호출은 완전한 답을 받는다.
    github = {"available": False, "reason": None} if defer_github else await project_add.github_status()
    return {
        "git_ready": await asyncio.to_thread(workspace.find_git) is not None,
        "location": await asyncio.to_thread(project_add.default_location),
        **({"github_pending": True} if defer_github else {}),
        "sources": {
            "local": {"available": True, "reason": None},
            "github": github,
            "url": {"available": True, "reason": None},
            "new": {"available": True, "reason": None},
        },
        "create_github": {
            **github,
            "requires_session": True,
            "default_visibility": "private",
        },
    }


@router.get("/projects/github/repositories")
async def github_repositories(q: str = Query("", max_length=200),
                              owner: str | None = Query(None, max_length=100)):
    try:
        return await project_add.github_repositories(query=q, owner=owner)
    except project_add.ProjectAddError as exc:
        raise HTTPException(
            400,
            api_errors.safe_api_detail(
                exc, fallback="Could not list GitHub repositories",
                logger=_log, context="list github repositories",
            ),
        ) from None


# ── 프로젝트의 엔진 세션(Workspace 의 Sessions · Overview · Activity, D669 - backend/project_sessions.py) ──
# 모두 이 PC 주인의 길이다(route_capabilities 의 host). 엔진의 거절은 계약의 오류 꼴 `{"error": {code, message, hint?}, "detail"}` 그대로다.
def _engine_fail(exc: EngineError) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status)


def _owner_only(request: Request) -> None:
    """주인의 자격(토큰 · 브라우저 세션 · D180 tailnet · 본인의 다른 컴퓨터 D885)만 - 계정 세션 · 연결 열쇠는 이 문을 쓰지 않는다(능력 표가 먼저 닫는다)."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") not in ("session", "token", "tailnet") and own_device(request) is None:
        raise EngineError(403, "owner_only", "Only this computer's owner can manage project sessions")


def _shown(request: Request, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """부탁한 쪽에 보이는 프로젝트. 본인의 다른 컴퓨터에 여는 것은 조직의 방이라(D885) 조직에 든 것만이다 - 판정은 보드와 같은 한 곳이고, 모르면 아무것도 보이지 않는다."""
    if own_device(request) is None:
        return rows
    places = task_board.read_scopes(storage.root()).places
    return [row for row in rows if row.get("project_id") in places]


def _asked(request: Request, project_id: str) -> dict[str, Any]:
    """부탁한 그 프로젝트. 보이지 않는 것은 없는 것과 같게 답한다."""
    project = project_sessions.project_or_404(project_id)
    if not _shown(request, [project]):
        raise EngineError(404, "project_not_found", "Project not found; use nabla projects list")
    return project


def _scope(request: Request, project_id: str, *, write: bool = False):
    if "org_id" not in request.query_params and "child" not in request.query_params:
        return {} if write else ("", None)
    prepare = getattr(owner_identity.current(), "session_scope", None)
    if prepare is None:
        raise EngineError(404, "not_found", "Not found")
    return prepare(request, project_id, write=write)


#: 쓰는 길(New session · Message · Stop · Archive · Restore)이 이 PC 밖에서 왔을 때의 말
NOT_HERE = "Start, message, stop and archive project sessions from this computer"


def _here(request: Request, message: str = NOT_HERE) -> None:
    """엔진 세션을 움직이는 길은 이 PC 의 루프백에서만이다 - Nabla 의 다른 엔진 스레드 쓰기(`engine_threads_api._here`)와 같은 규칙이다. LAN · tailnet 리스너가 넘긴
    요청과 프록시 · 터널(`tailscale serve` 의 D180 tailnet 신원)의 흔적이 있는 요청은 주인의 자격이어도 403 이다 - 그 브라우저가 이 PC 에서 에이전트 차례를 돌리는
    길은 원격 Chat(D667)의 허용 목록뿐이다. 판정은 `chat_engine_api._on_this_computer` 와 같은 세 줄을 다시 적은 것이다(D610 - 가드를 품은 도우미를 파일 너머로
    부르지 않는다). 두 판정이 같다는 것은 시험이 잰다. 읽기(목록 · 서랍 · Overview · Activity)는 주인의 자격이면 된다."""
    scope = request.scope
    try:
        loopback = ipaddress.ip_address(ingress.peer(scope)).is_loopback
    except ValueError:
        loopback = False
    if not loopback or ingress.is_lan(scope) or ingress.forwarded_trace(scope):
        raise EngineError(403, "loopback_only", message)


def _here_or_remote_owner(request: Request, message: str = NOT_HERE) -> None:
    """이 PC 의 루프백, 또는 원격 Chat(D667) · 단일 출처(D685 M2) 허용 목록을 지난 주인의 tailnet 브라우저 세션만 연다.
    기본(원격 Chat 꺼짐)은 `_here` 와 똑같이 403 `loopback_only` 다. LAN · 미허용 로그인 · Bearer 토큰 · 관리 모드는
    `chat_engine_remote.remote_embed_origin` 이 그대로 거절한다. 승인된 본인의 다른 컴퓨터는 이 PC 의 Chat 을 이미 쓰므로(D870) 여기도 연다(D885)."""
    if own_device(request) is not None:
        return
    try:
        _here(request, message)
        return
    except EngineError:
        pass
    remote, reason = chat_engine_remote.remote_embed_origin(request)
    if remote is None:
        _log.info("Remote workspace session write refused (%s)", reason)
        raise EngineError(403, "loopback_only", message) from None


def _object(body: Any, keys: set[str]) -> dict[str, Any]:
    if body is None:
        body = {}
    if not isinstance(body, dict) or set(body) - keys:
        raise EngineError(400, "invalid_request", "The request holds " + ", ".join(sorted(keys)))
    return body


@router.get("/projects/session-counts")
def project_session_counts(request: Request):
    """목록의 Sessions 칸 - 보이는 프로젝트마다 엔진 스레드의 `{working, waiting, total, lastActivityAt}`(10초 동안 같은 답)."""
    try:
        _owner_only(request)
        return project_sessions.session_counts(_shown(request, projects.list_projects()))
    except EngineError as exc:
        return _engine_fail(exc)
    except projects.ProjectError as exc:
        raise _problem(exc) from None


@router.get("/projects/pictures")
def project_picture_list(request: Request):
    """목록의 사진(D813) `{project_id: {image, chosen}}` - 사람이 올린 그림(`chosen`)이나 그 폴더의 아이콘이다. 그림이 없는 프로젝트는 빠지고 화면이 이름의 첫 글자로 그린다."""
    try:
        _owner_only(request)
        return project_pictures.for_projects(projects.list_projects())
    except EngineError as exc:
        return _engine_fail(exc)
    except projects.ProjectError as exc:
        raise _problem(exc) from None


@router.get("/projects/jobs/{job_id}")
async def get_job(request: Request, job_id: str, wait_ms: int = Query(0, ge=0, le=1500)):
    try:
        manager = request.app.state.project_add_manager
        if wait_ms:
            return await manager.wait(job_id, timeout=wait_ms / 1000)
        return manager.get(job_id)
    except KeyError:
        raise HTTPException(404, "Project job not found") from None


@router.delete("/projects/jobs/{job_id}")
async def cancel_job(request: Request, job_id: str):
    try:
        return await request.app.state.project_add_manager.cancel(job_id)
    except KeyError:
        raise HTTPException(404, "Project job not found") from None


@router.get("/projects/{project_id}")
async def get_project(project_id: str):
    try:
        return await asyncio.to_thread(projects.get_project, project_id)
    except projects.ProjectError as exc:
        raise _problem(exc) from None


@router.patch("/projects/{project_id}")
async def update_project(request: Request, project_id: str, changes: dict = Body(...)):
    require_human(request)
    if {"setup", "worktree_root"} & changes.keys():
        require_session(request)
    try:
        if set(changes) == {"first_prompt"}:
            require_session(request)
            return await asyncio.to_thread(projects.suggest_name, project_id, changes["first_prompt"])
        return await asyncio.to_thread(projects.update_project, project_id, changes)
    except projects.ProjectError as exc:
        raise _problem(exc) from None


@router.put("/projects/{project_id}/picture")
def save_project_picture(project_id: str, request: Request, body: Any = Body(None)):
    """프로젝트의 사진 `{picture: {image}}`(D813) - null 이면 거둔다. 답의 `picture` 는 그 뒤에 보일 그림이다(폴더의 아이콘, 그것도 없으면 null)."""
    try:
        _owner_only(request)
        require_human(request)
        args = _object(body, {"picture"})
        if "picture" not in args:
            raise EngineError(400, "invalid_request", "Send picture")
        project = project_sessions.project_or_404(project_id)
        return {"project_id": project["project_id"], "picture": project_pictures.save(project, args["picture"])}
    except project_pictures.PictureError as exc:
        detail = api_errors.known_detail(exc, "That project can't hold a picture", fallback=project_pictures.HINT)
        return _engine_fail(EngineError(400, "invalid_picture", detail))
    except EngineError as exc:
        return _engine_fail(exc)


@router.get("/projects/{project_id}/room")
async def project_room_read(project_id: str, request: Request, after: str = Query("", max_length=64),
                            wait_ms: int = Query(0, ge=0, le=project_room.WAIT_MAX_MS)):
    """Workspace 의 방 `{cursor, engine, sessions}`(D766). `after` 가 지금과 같으면 바뀔 때까지 `wait_ms` 를 기다리고, 그대로면 `{cursor, unchanged: true}` 다."""
    try:
        _owner_only(request)
        project = await asyncio.to_thread(_asked, request, project_id)
        if "org_id" not in request.query_params and "child" not in request.query_params:
            return await project_room.read(project, after=after, wait_ms=wait_ms, gone=request.is_disconnected)
        # 스레드 배정만 바뀌어도 방은 달라진다. 기다리는 사이의 배정과 접근 권한도 다시 읽는다.
        suffix, _ = await asyncio.to_thread(_scope, request, project_id)
        cursor = after.removesuffix(suffix) if after.endswith(suffix) else ""
        doc = await project_room.read(project, after=cursor, wait_ms=wait_ms, gone=request.is_disconnected)
        current, select = await asyncio.to_thread(_scope, request, project_id)
        if current != suffix and doc.get("unchanged"):
            doc = await project_room.read(project)
        return select({**doc, "cursor": doc["cursor"] + current})
    except EngineError as exc:
        return _engine_fail(exc)


@router.get("/projects/{project_id}/sessions")
def project_session_list(project_id: str, request: Request):
    """그 프로젝트 폴더의 엔진 스레드 `{state, message, rows, archived, truncated}` - state off 는 Chat 이 이 PC 에 설정되지 않았다는 뜻이다."""
    try:
        _owner_only(request)
        _, select = _scope(request, project_id)
        doc = project_sessions.engine_sessions(_asked(request, project_id))
        return select(doc) if select else doc
    except EngineError as exc:
        return _engine_fail(exc)


@router.post("/projects/{project_id}/sessions")
def project_session_create(project_id: str, request: Request, body: Any = Body(None)):
    """New session `{agent, where: root | worktree, text?, requestKey}` - 그 폴더에서 새 엔진 스레드를 열고 `{threadId, …}` 를 돌려준다(화면이 Chat 에서 연다)."""
    try:
        _owner_only(request)
        _here_or_remote_owner(request)
        if own_device(request) is None:         # 본인의 다른 컴퓨터는 그 창에서 사람이 누른 것만 부탁한다(`computers_api` 의 `require_session`)
            require_human(request)
        args = _object(body, {"agent", "where", "text", "requestKey"})
        return project_sessions.create(_asked(request, project_id), agent=args.get("agent"), where=args.get("where") or "root",
                                       text=args.get("text"), request_key=args.get("requestKey"),
                                       **_scope(request, project_id, write=True))
    except EngineError as exc:
        return _engine_fail(exc)


@router.get("/projects/{project_id}/sessions/{thread_id}")
def project_session_detail(project_id: str, thread_id: str, request: Request):
    """서랍 - 그 줄 · 마지막 run 셋의 끝 글(잘라서) · 기다리는 요청 수."""
    try:
        _owner_only(request)
        return project_sessions.peek(_asked(request, project_id), thread_id)
    except EngineError as exc:
        return _engine_fail(exc)


@router.post("/projects/{project_id}/sessions/{thread_id}/stop")
def project_session_stop(project_id: str, thread_id: str, request: Request, body: Any = Body(None)):
    """Stop `{requestKey}` - 이 PC 의 루프백 또는 원격 Chat(D667 · D685 M2) 주인 브라우저 세션에서. 답 `{runId, status}`."""
    try:
        _owner_only(request)
        _here_or_remote_owner(request)
        args = _object(body, {"requestKey"})
        return project_sessions.stop(_asked(request, project_id), thread_id, request_key=args.get("requestKey"))
    except EngineError as exc:
        return _engine_fail(exc)


@router.post("/projects/{project_id}/sessions/{thread_id}/archive")
def project_session_archive(project_id: str, thread_id: str, request: Request, body: Any = Body(None)):
    """Archive · Restore `{archived, requestKey}` - 도는 세션은 먼저 멈춘다. 답 `{threadId, archived, replayed}`.
    Archive 는 Stop 과 같이 사람의 문 없이 든다(멈춤은 누구의 권리다). Restore(`archived: false`)는 멈춤이 아니라 그 세션을 다시 목록에 세우는 일이라 사람의 문
    (`require_human`)을 지난다(세 번째 독립 검토 5, D669)."""
    try:
        _owner_only(request)
        _here_or_remote_owner(request)
        args = _object(body, {"archived", "requestKey"})
        if args.get("archived") is False and own_device(request) is None:       # 다른 컴퓨터의 것은 그 창에서 사람이 눌렀다(`project_session_create`)
            require_human(request)
        return project_sessions.archive(_asked(request, project_id), thread_id, archived=args.get("archived"),
                                        request_key=args.get("requestKey"))
    except EngineError as exc:
        return _engine_fail(exc)


@router.post("/projects/{project_id}/sessions/{thread_id}/messages")
def project_session_message(project_id: str, thread_id: str, request: Request, body: Any = Body(None)):
    """Message `{text, requestKey}` - 주인의 말 한 줄을 그 세션의 대기열에 넣는다. 답 `{messageId, runId, status, delivery, replayed}`."""
    try:
        _owner_only(request)
        _here_or_remote_owner(request)
        if own_device(request) is None:         # 다른 컴퓨터의 것은 그 창에서 사람이 눌렀다(`project_session_create`)
            require_human(request)
        args = _object(body, {"text", "requestKey"})
        return project_sessions.message(_asked(request, project_id), thread_id, text=args.get("text"),
                                        request_key=args.get("requestKey"))
    except EngineError as exc:
        return _engine_fail(exc)


@router.get("/projects/{project_id}/overview")
def project_overview(project_id: str, request: Request):
    """Overview 의 수 `{sessions: {working, waiting, total, lastActivityAt} | null, sessionsState, spend: {tokens, usd}, lastActivityAt}`."""
    try:
        _owner_only(request)
        return project_sessions.overview(_asked(request, project_id))
    except EngineError as exc:
        return _engine_fail(exc)


@router.get("/projects/{project_id}/activity")
def project_activity(project_id: str, request: Request):
    """Activity - 이 프로젝트의 기록 `{rows: [{id, at, kind, text, agent, person, threadId, taskId}], sessions}`, 새로운 것부터."""
    try:
        _owner_only(request)
        _, select = _scope(request, project_id)
        doc = project_sessions.activity(_asked(request, project_id))
        return select(doc) if select else doc
    except EngineError as exc:
        return _engine_fail(exc)


@router.post("/projects/{project_id}/open-folder")
def project_open_folder(project_id: str, request: Request):
    """Overview 의 Open folder - 이 PC 의 파일 관리자로 첫 클론을 연다. 이 PC 의 루프백에서만이다(LAN · tailnet · 프록시를 지난 요청은 403 - 그 화면은 이 PC 가 아니다).
    이 PC 의 화면에 창을 띄우는 일이라 사람의 문(`require_human`)을 지난다(세 번째 독립 검토 5, D669)."""
    try:
        _owner_only(request)
        _here(request, "Open the folder from this computer")
        require_human(request)
        return project_sessions.open_folder(project_sessions.project_or_404(project_id))
    except EngineError as exc:
        return _engine_fail(exc)

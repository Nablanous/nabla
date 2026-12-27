"""연결 초안 팀 라우트 — `/api/connections/{conn_id}/teams*`(orchestration PRD §13, AM1).

판정은 `backend/team_drafts.py` 에 있고 이 파일은 HTTP 로 옮길 뿐이다. 모든 라우트는 먼저 연결을 잰다(`team_drafts.connection_for` —
없으면 404, 철회됐거나 능력이 꺼졌으면 403). 이 라우트들은 사람의 허락이 아니라 **연결의 범위 안의 쓰기**라 `require_human` 을 걸지 않는다
(함수 이름에 허락을 뜻하는 낱말을 쓰지 않는다 - `tests/surface/test_approval_human.py` 의 전수가 그 낱말로 찾는다).

본문은 어떤 JSON 이든 받아(`Body(...)` 의 `Any`) 손으로 검증한다 - 객체가 아니어도 400 이고, pydantic 의 422 가 긴 입력을 그대로 되비추지
않는다(`tasks_api` 와 같은 까닭). 저장이 규칙에 걸리면 400 이고 `detail` 은 문자열이 아니라 **객체**(`message` · `errors` · `warnings` ·
`normalized` · `next`)다. 그 밖의 거절은 문자열 `detail` 이다.

**실행 요청 라우트(D472)** `POST …/teams/{team_id}/run-requests` 는 personal 연결이 자기 초안 팀의 실행을 사람에게 청하는 문이다 - Task 하나를 승인 대기로 쓸 뿐
run 을 만들지 않는다(승인은 `tasks_api` 의 사람 문, 브라우저 세션만). 본문은 `connection_keys.BODY_LIMIT` 까지만 읽는다(넘으면 413). 이 문은 **그 연결의 열쇠 자격만**
연다 - 전역 토큰 · 세션 · tailnet 신원은 403 이다(사람은 이 문으로 팀을 돌리지 않는다. 사람의 자격으로 열리면 감사의 actor `connection` 이 거짓이 되고, 로컬 명령으로
토큰을 읽은 에이전트가 열쇠 없이 요청을 낼 수 있다). 열쇠의 연결이 경로의 연결과 같은지도 한 번 더 잰다(허용표 `connection_keys.ROUTES` 가 이미 하는 결속의 이중 방어 -
표가 바뀌어도 닫힌다).

⚠️ `main.py` 가 이 라우터를 기존 라우트 **전부 뒤에** include 한다 - 라우트 골든은 뒤에 더하기만 한다.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Callable
from urllib.parse import quote

from fastapi import APIRouter, Body, HTTPException, Request, Response

from backend import connection_keys, pa_confirmation, repository_edit, team_compat, team_drafts, tasks

router = APIRouter()
# 옛 `…/squads*` 주소(D501)의 라우터 - `main.py` 가 모든 라우터 맨 뒤에 붙인다(라우트 골든은 뒤에 더하기만 한다)
legacy_router = APIRouter()

# 실행 요청 문의 거절 문장(D472) - 연결의 열쇠가 아닌 자격(전역 토큰 · 세션 · tailnet)에게. 값(연결 id)을 싣지 않는다
RUN_REQUEST_KEY_ONLY = "A team run request must be made with the connection's own key"


async def _run(fn: Callable[..., Any], *args: Any) -> Any:
    """블로킹 일(파일 읽기 · 검증 · 저장)을 스레드에서 돌리고 오류를 HTTP 로 옮긴다."""
    try:
        return await asyncio.to_thread(fn, *args)
    except team_drafts.DraftRejected as exc:
        raise HTTPException(exc.status, exc.payload) from None
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except repository_edit.DocumentConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except TimeoutError:
        raise HTTPException(409, team_drafts.BUSY) from None


def _list_teams(conn_id: str) -> dict[str, Any]:
    return team_drafts.list_for(team_drafts.connection_for(conn_id))


def _get_team(conn_id: str, team_id: str) -> dict[str, Any]:
    return team_drafts.get_for(team_drafts.connection_for(conn_id), team_id)


def _validate_team(conn_id: str, body: Any) -> dict[str, Any]:
    return team_drafts.validate_request(team_drafts.connection_for(conn_id), body)


def _save_team(conn_id: str, body: Any) -> dict[str, Any]:
    return team_drafts.save(team_drafts.connection_for(conn_id), body)


@router.get("/connections/{conn_id}/teams")
async def list_connection_teams(conn_id: str):
    """맡길 수 있는 팀 - 사람이 `allow.teams` 에 넣은 팀과 이 연결의 초안(`source` 로 가른다)."""
    return await _run(_list_teams, conn_id)


@router.get("/connections/{conn_id}/teams/{team_id}")
async def get_connection_team(conn_id: str, team_id: str):
    """이 연결의 초안은 저장한 문서 그대로(`base_version` 과 함께), 사람의 팀은 모양만. 다른 연결의 초안은 404."""
    return await _run(_get_team, conn_id, team_id)


@router.post("/connections/{conn_id}/teams/validate")
async def validate_connection_team(conn_id: str, body: Any = Body(...)):
    """저장하지 않고 규칙만 잰다 - 문제는 전부 한 번에 돌려준다(위치와 고칠 방법 포함)."""
    return await _run(_validate_team, conn_id, body)


@router.post("/connections/{conn_id}/teams")
async def save_connection_team(conn_id: str, body: Any = Body(...)):
    """초안 저장 - 새 초안(`request_id` + `team`) 또는 고치기(`team_id` + `base_version` 을 더한다). 규칙 거절은 400 + 객체 `detail`."""
    return await _run(_save_team, conn_id, body)


async def _json_body(request: Request) -> Any:
    """본문을 `connection_keys.BODY_LIMIT` 까지만 읽어 JSON 으로 만든다 - 한도를 넘는 청크가 오는 즉시 멈춘다(413). 읽을 수 없는 JSON 은 400 이다(요청의 값을 되비추지 않는다)."""
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > connection_keys.BODY_LIMIT:
        raise HTTPException(413, "The request body is too large")
    size, chunks = 0, []
    async for chunk in request.stream():
        size += len(chunk)
        if size > connection_keys.BODY_LIMIT:
            raise HTTPException(413, "The request body is too large")
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks))
    except (ValueError, RecursionError):
        raise HTTPException(400, "The body must be valid JSON") from None


@router.post("/connections/{conn_id}/teams/{team_id}/run-requests")
async def request_connection_team_run(conn_id: str, team_id: str, request: Request):
    """personal 연결이 자기 초안 팀의 실행을 사람에게 청한다(D472) - `request_id` + `task`(+ `context` · `completion_criteria` · `workspace` · `permission`).
    Task 하나를 `requested` / `pending` 으로 쓰고 돌려줄 뿐 **run 을 만들지 않는다** - 사람이 Inbox 에서 브라우저 세션으로 승인해야만 시작한다. 같은 `request_id` 의
    재시도는 그 Task 다. 응답은 접수증이다(`tasks.run_request_receipt`) - Task 문서를 그대로 돌려주지 않는다: 재시도는 run 이 끝난 뒤에도 같은 Task 를 만나므로 결과 요약(사람이 공유를
    껐을 수 있다) · 승인한 세션 · 반려 글 · run id · 시작 오류(절대 경로)가 요청한 쪽에 새지 않게, 결정 · 진행 · 결과는 `get_updates` 로만 간다. 이 PC 의 절대 경로도 나가지 않는다."""
    return await _request_team_run(conn_id, team_id, request)


async def _request_team_run(conn_id: str, team_id: str, request: Request) -> dict[str, Any]:
    """`request_connection_team_run` 의 몸 - 옛 `…/squads/{squad_id}/run-requests` 라우트도 같은 몸을 부른다(D501)."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") not in {"connection", "oauth"}:
        raise HTTPException(403, RUN_REQUEST_KEY_ONLY)
    if auth.get("connection") != conn_id:
        raise HTTPException(403, connection_keys.WRONG_CONNECTION)
    body = await _json_body(request)
    try:
        task = await request.app.state.manager.task_service.request_run(conn_id, team_id, body)
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response
    except tasks.CostError:
        raise                                       # 비용 문의 거절은 사유(`code`)와 카드의 칸을 싣는 응답이다 - 서버의 예외 처리기가 옮긴다(Nebula N1 design §6.4)
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except repository_edit.DocumentConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except TimeoutError:
        raise HTTPException(409, team_drafts.BUSY) from None
    return tasks.run_request_receipt(task)


# ── 옛 이름(deprecated) - `…/squads*` ────────────────────────────────────────────────────────────────────
# 팀으로 이름이 바뀌기 전(D501)의 주소다. 같은 처리기를 부르고 응답에 `Deprecation` 머리와 새 주소(`Link: …; rel="successor-version"`)를 달며 로그에 경고를
# 남긴다. 옛 클라이언트가 읽던 키(`squad_id` · `squads` · `squad`)로 되돌려 주고(`team_compat.legacy_response`) 옛 본문 키(`squad` · `squad_id`)를 받는다.
# 제거 목표는 `team_compat.REMOVAL_TARGET` - 그때 이 절을 지운다. 허용표(`connection_keys.ROUTES`)에도 같은 주소가 올라 있다.
def _deprecated(request: Request, response: Response, template: str) -> None:
    successor = quote(re.sub(r"(/api/connections/[^/]+)/squads", r"\1/teams", request.url.path, count=1), safe="/")
    for name, value in team_compat.deprecation_headers(successor).items():
        response.headers[name] = value
    team_compat.warn_once(f"{request.method} {template}", f"{request.method} {template.replace('/squads', '/teams').replace('{squad_id}', '{team_id}')}")


@legacy_router.get("/connections/{conn_id}/squads", deprecated=True)
async def list_connection_squads(conn_id: str, request: Request, response: Response):
    """DEPRECATED - `GET …/teams`."""
    _deprecated(request, response, "/api/connections/{conn_id}/squads")
    return team_compat.legacy_response(await _run(_list_teams, conn_id))


@legacy_router.get("/connections/{conn_id}/squads/{squad_id}", deprecated=True)
async def get_connection_squad(conn_id: str, squad_id: str, request: Request, response: Response):
    """DEPRECATED - `GET …/teams/{team_id}`."""
    _deprecated(request, response, "/api/connections/{conn_id}/squads/{squad_id}")
    return team_compat.legacy_response(await _run(_get_team, conn_id, squad_id))


@legacy_router.post("/connections/{conn_id}/squads/validate", deprecated=True)
async def validate_connection_squad(conn_id: str, request: Request, response: Response, body: Any = Body(...)):
    """DEPRECATED - `POST …/teams/validate`."""
    _deprecated(request, response, "/api/connections/{conn_id}/squads/validate")
    return team_compat.legacy_response(await _run(_validate_team, conn_id, team_compat.legacy_team_body(body)))


@legacy_router.post("/connections/{conn_id}/squads", deprecated=True)
async def save_connection_squad(conn_id: str, request: Request, response: Response, body: Any = Body(...)):
    """DEPRECATED - `POST …/teams`."""
    _deprecated(request, response, "/api/connections/{conn_id}/squads")
    return team_compat.legacy_response(await _run(_save_team, conn_id, team_compat.legacy_team_body(body)))


@legacy_router.post("/connections/{conn_id}/squads/{squad_id}/run-requests", deprecated=True)
async def request_connection_squad_run(conn_id: str, squad_id: str, request: Request, response: Response):
    """DEPRECATED - `POST …/teams/{team_id}/run-requests`."""
    _deprecated(request, response, "/api/connections/{conn_id}/squads/{squad_id}/run-requests")
    return team_compat.legacy_response(await _request_team_run(conn_id, squad_id, request))

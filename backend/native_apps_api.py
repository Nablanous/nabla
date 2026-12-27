"""에이전트 자기 설정의 앱(`native_apps`) REST.

읽기는 전역 인증만, 넣기 · 로그인은 브라우저 세션(`require_session`), 빼기 · 연결 확인은 사람 확인(`require_human`)이다. 앱 안 터미널로
이어 가는 단계는 로그인 창(D474)과 같은 문(`terminal.api.login_denied`)을 더 지난다. 이벤트 루프를 세션에 넘기고 터미널 열기까지 스레드에서 돈다.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from backend import native_apps, repository_edit
from backend.api_auth import require_human, require_session

router = APIRouter(prefix="/apps/native")


async def _call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except native_apps.NativeError as exc:
        raise HTTPException(exc.status, str(exc)) from None


def _login_gate(request: Request) -> None:
    from backend.terminal.api import login_denied

    reason = login_denied(request.scope, request.headers)
    if reason:
        raise HTTPException(403, reason)


def _dim(value: Any) -> Optional[int]:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


async def _open(request: Request, pending: native_apps.Pending, size: dict) -> dict:
    """이벤트 루프를 넘겨 스레드에서 연다. 본문은 창 크기만 읽는다 — 명령 · 환경은 받지 않는다."""
    from backend.terminal import session as term

    _login_gate(request)
    try:
        return await asyncio.to_thread(native_apps.open_terminal, pending, cols=_dim(size.get("cols")),
                                       rows=_dim(size.get("rows")), loop=asyncio.get_running_loop())
    except KeyError:
        raise HTTPException(404, "Agent not found") from None
    except repository_edit.DocumentConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, term.SessionError):
        raise HTTPException(503, "Could not open the local terminal") from None


def _body(body: Any) -> dict:
    return body if isinstance(body, dict) else {}


@router.get("/{agent}")
async def native_view(agent: str):
    return await _call(native_apps.view, agent)


# 구체 경로(`/check`)를 `/{agent}/{app}` 보다 먼저 둔다 — 등록 순서대로 맞추므로 뒤에 두면 `check` 가 앱 id 로 읽힌다
@router.post("/{agent}/check")
async def native_check(agent: str, proof: dict = Depends(require_human)):
    return {"view": await _call(native_apps.check, agent)}


@router.post("/{agent}/{app}")
async def native_add(agent: str, app: str, request: Request, body: Any = Body(None),
                     session: str = Depends(require_session)):
    data = _body(body)
    outcome = await _call(native_apps.add, agent, app, data.get("options"))
    if isinstance(outcome, native_apps.Pending):
        return {"terminal": await _open(request, outcome, data)}
    return {"view": outcome}


@router.delete("/{agent}/{app}")
async def native_remove(agent: str, app: str, request: Request, proof: dict = Depends(require_human)):
    outcome = await _call(native_apps.remove, agent, app)
    if isinstance(outcome, native_apps.Pending):
        return {"terminal": await _open(request, outcome, {})}
    return {"view": outcome}


@router.post("/{agent}/{app}/sign-in")
async def native_sign_in(agent: str, app: str, request: Request, body: Any = Body(None),
                         session: str = Depends(require_session)):
    _login_gate(request)
    outcome = await _call(native_apps.sign_in, agent, app)
    if isinstance(outcome, native_apps.Pending):
        return {"terminal": await _open(request, outcome, _body(body))}
    return {"note": outcome}

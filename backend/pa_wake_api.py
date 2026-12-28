"""개인 에이전트 깨우기(D497 · D499)의 라우트 — Settings › `Personal agent wake` 의 사람 라우트와, 개인 에이전트가 MCP Events 로 부르는 구독 라우트.

**앱에 달렸다**(D499 「미룬 것」 1 · 2). `backend/main.py` 가 이 `router` 를 include 목록 끝에 달고 `app.state.pa_wake`(`WakeService`)를 두며, 기동이 `start`, 종료가
`close` 를 부른다. 구독 라우트 셋의 열쇠 표 줄은 `connection_keys.ROUTES` 에 있다(`KEY_ROUTES` 는 그 셋을 가리킨다). Lab 입구 대장(4)은 #260 의 Lab 제거로 없어졌고,
교차 리뷰 후속 셋은 #527 이 고쳤다. 남은 것은 신호 둘(3 — 메모 라우트의 `nudge` · 연결 열쇠의 `note_answer`)과 화면(5 — WP59)이다.

- **사람의 쓰기는 브라우저 세션만이다**(`api_auth.require_session` — 승인 정책이 Off 여도 토큰 · tailnet · 연결 열쇠는 403 `needs: "session"`). 받는 쪽 주소와 비밀을
  에이전트가 바꾸지 못하게 하는 경계다(D497 · OQ-W28 · OQ-W29 · OQ-W33). 읽기(`GET /api/pa-wake`)는 보통의 API 자격이다.
- **구독 라우트는 그 연결의 자격만 받는다** — 연결 열쇠(D201)이고 그 열쇠의 연결이 경로의 연결이어야 한다. 토큰 · 세션 · tailnet 은 403 이다(구독은 그 PA 의 것이다 —
  D472 의 실행 요청 라우트와 같은 꼴). 능력 `events` 는 열쇠의 라우트 표(`connection_keys.ROUTES` 의 세 줄)가 먼저 잰다.
- LAN 요청은 닿지 못한다(D473 — `ApiAuth` 가 LAN 에 자격을 하나도 주지 않는다).
- 몸은 pydantic 모델로 받지 않고 직접 읽는다 — 검증 실패(422)가 몸 전체(주소 · 비밀)를 되비추지 않게. 오류 문장은 영어이고 값을 싣지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import audit, connection_keys, credentials, pa_wake, tasks
from backend.api_auth import require_session
from backend.optional_modules import present

router = APIRouter()
_log = logging.getLogger("nabla.pa_wake")

#: 연결 열쇠가 여는 구독 라우트 셋 — 능력 `events`(OQ-W29). 행은 열쇠 표 한 곳(`connection_keys.ROUTES`)에 있고 이 이름은 그 셋을 가리킨다(템플릿은 앱의 라우트와
#: 글자까지 같다 — 시험이 잰다)
KEY_ROUTES = tuple(route for route in connection_keys.ROUTES if route.capabilities == ("events",))
_BODY_LIMIT = 16_384


def _refused(exc: pa_wake.Refused) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status)


def _problem(exc: Exception) -> JSONResponse:
    if isinstance(exc, pa_wake.Refused):
        return _refused(exc)
    if isinstance(exc, pa_wake.StateError):
        return JSONResponse({"detail": pa_wake.STATE_UNREADABLE, "code": "conflict"}, status_code=409)
    if isinstance(exc, TimeoutError):
        return JSONResponse({"detail": "Personal agent wake settings are busy — try again", "code": "conflict"}, status_code=409)
    if isinstance(exc, credentials.CredentialError):
        return JSONResponse({"detail": "The wake secret could not be saved", "code": "invalid"}, status_code=400)
    _log.warning("Personal agent wake request failed (%s)", type(exc).__name__)
    return JSONResponse({"detail": "Personal agent wake settings could not be saved", "code": "internal"}, status_code=500)


def _reject_json_constant(constant: str) -> Any:
    raise ValueError(f"non-finite JSON constant: {constant}")


async def _body(request: Request) -> Any:
    """JSON 몸 하나 — 크기 상한 안에서. 읽을 수 없으면 400(값을 되비추지 않는다)."""
    raw = await request.body()
    if len(raw) > _BODY_LIMIT:
        raise pa_wake.Refused(413, "invalid", "The request body is too large")
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeError, ValueError):
        raise pa_wake.Refused(400, "invalid", "Send a JSON object") from None


def _service(request: Request):
    service = getattr(request.app.state, "pa_wake", None)
    if service is None:
        raise HTTPException(503, "Personal agent wake is not running")
    return service


def _own_connection(request: Request, conn_id: str) -> dict[str, Any]:
    """구독 라우트의 자격 — 그 연결의 열쇠 또는 원격 OAuth 토큰이고 그 자격의 연결이 경로의 연결이다. 토큰 · 세션 · tailnet 은 403(구독은 그 PA 의 것이다)."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") not in ("connection", "oauth") or auth.get("connection") != conn_id:
        raise pa_wake.Refused(403, "forbidden", "Only this connection's own key can manage its event subscriptions")
    conn = tasks.get_connection(conn_id)
    if conn is None or conn.get("revoked_at") or conn.get("kind") != "personal":
        raise pa_wake.Refused(403, "forbidden", "This connection cannot subscribe to events")
    return conn


# ── 사람(Settings · Inbox) ────────────────────────────────────────────
@router.get("/pa-wake")
async def get_wake():
    return await asyncio.to_thread(pa_wake.view)


@router.put("/pa-wake/connections/{conn_id}/webhook")
async def put_webhook(conn_id: str, request: Request, session: str = Depends(require_session)):
    try:
        body = await _body(request)
        return await asyncio.to_thread(pa_wake.register_webhook, conn_id, body, actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001 — 문장을 고른 뒤 내보낸다
        return _problem(exc)


@router.patch("/pa-wake/connections/{conn_id}/webhook")
async def patch_webhook(conn_id: str, request: Request, session: str = Depends(require_session)):
    try:
        body = await _body(request)
        return await asyncio.to_thread(pa_wake.update_webhook, conn_id, body, actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.delete("/pa-wake/connections/{conn_id}/webhook")
async def delete_webhook(conn_id: str, session: str = Depends(require_session)):
    try:
        return await asyncio.to_thread(pa_wake.remove_webhook, conn_id, actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.post("/pa-wake/connections/{conn_id}/webhook/rotate")
async def rotate_webhook(conn_id: str, request: Request, session: str = Depends(require_session)):
    try:
        body = await _body(request)
        return await asyncio.to_thread(pa_wake.rotate_webhook, conn_id, body, actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.post("/pa-wake/connections/{conn_id}/webhook/finish-rotation")
async def finish_rotation(conn_id: str, session: str = Depends(require_session)):
    try:
        return await asyncio.to_thread(pa_wake.finish_rotation, conn_id, actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.post("/pa-wake/connections/{conn_id}/webhook/resume")
async def resume_webhook(conn_id: str, session: str = Depends(require_session)):
    try:
        return await asyncio.to_thread(pa_wake.resume_webhook, conn_id, actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.post("/pa-wake/connections/{conn_id}/webhook/test")
async def test_webhook(conn_id: str, request: Request, session: str = Depends(require_session)):
    try:
        return {"test": await _service(request).send_test(conn_id)}
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.put("/pa-wake/connections/{conn_id}/events")
async def put_events(conn_id: str, request: Request, session: str = Depends(require_session)):
    try:
        body = await _body(request)
        if not isinstance(body, dict) or set(body) != {"enabled"}:
            raise pa_wake.Refused(400, "invalid", "Send enabled true or false")
        return await asyncio.to_thread(pa_wake.set_events, conn_id, body["enabled"], actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.post("/pa-wake/connections/{conn_id}/hosts")
async def allow_host(conn_id: str, request: Request, session: str = Depends(require_session)):
    try:
        body = await _body(request)
        if not isinstance(body, dict) or set(body) != {"host"}:
            raise pa_wake.Refused(400, "invalid", "Send the host to allow")
        return await asyncio.to_thread(pa_wake.approve_host, conn_id, body["host"], actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.delete("/pa-wake/connections/{conn_id}/hosts/{host}")
async def forget_host(conn_id: str, host: str, session: str = Depends(require_session)):
    try:
        return await asyncio.to_thread(pa_wake.forget_host, conn_id, host, actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.delete("/pa-wake/subscriptions/{sub_id}")
async def delete_subscription(sub_id: str, session: str = Depends(require_session)):
    try:
        return await asyncio.to_thread(pa_wake.remove_subscription, sub_id, actor=audit.current_actor())
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


# ── 개인 에이전트(MCP Events — 그 연결의 열쇠만) ─────────────────────────
@router.get("/connections/{conn_id}/event-types")
async def event_types(conn_id: str, request: Request):
    try:
        conn = _own_connection(request, conn_id)
        return {"events": pa_wake.event_types(conn)}
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


def _subscription_auth(request: Request, conn_id: str) -> dict[str, Any]:
    """구독 생성 · 갱신의 자격 출처 — 정적 연결 열쇠(`connection`) 또는 원격 OAuth family/주체(`oauth`)."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    kind = auth.get("kind")
    if kind == "connection":
        return {"kind": "connection"}
    if kind == "oauth":
        if not present("backend.mcp_oauth"):
            raise pa_wake.Refused(403, "forbidden", "OAuth is not available on this host")
        from backend import mcp_oauth

        raw_token = request.headers.get(connection_keys.HEADER, "")
        principal = mcp_oauth.verify(raw_token) if raw_token else None
        if not isinstance(principal, dict):
            raise pa_wake.Refused(403, "forbidden", "This OAuth token is no longer active")
        conn = principal.get("connection")
        if not isinstance(conn, dict) or conn.get("id") != conn_id:
            raise pa_wake.Refused(403, "forbidden", "Only this connection's own key can manage its event subscriptions")
        family_id = principal.get("family")
        subject = principal.get("subject")
        issuer = principal.get("issuer")
        if not isinstance(family_id, str) or not family_id or not isinstance(subject, str) or not subject:
            raise pa_wake.Refused(403, "forbidden", "This OAuth grant cannot be bound to an event subscription")
        return {
            "kind": "oauth",
            "oauth_family_id": family_id,
            "oauth_subject": subject,
            "oauth_issuer": issuer if isinstance(issuer, str) and issuer else None,
        }
    raise pa_wake.Refused(403, "forbidden", "Only this connection's own key can manage its event subscriptions")


@router.put("/connections/{conn_id}/event-subscriptions")
async def subscribe(conn_id: str, request: Request):
    try:
        conn = _own_connection(request, conn_id)
        auth = await asyncio.to_thread(_subscription_auth, request, conn_id)
        body = await _body(request)
        return await _service(request).subscribe(conn, body, auth=auth)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)


@router.post("/connections/{conn_id}/event-subscriptions/remove")
async def unsubscribe(conn_id: str, request: Request):
    try:
        conn = _own_connection(request, conn_id)
        auth = await asyncio.to_thread(_subscription_auth, request, conn_id)
        body = await _body(request)
        return await asyncio.to_thread(pa_wake.unsubscribe, conn, body, auth=auth)
    except Exception as exc:  # noqa: BLE001
        return _problem(exc)

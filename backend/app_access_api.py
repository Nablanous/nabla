"""앱 연결 요청 · 승인 · 로그인 라우트(Apps — agent-apps-gallery PRD §7 의 MK3 줄).

문(PRD §6.1-3 · 4)은 셋이다.

- **넓히는 동작은 브라우저 세션만**(`api_auth.require_session`) — 승인(`Connect`) · 로그인 열기 · 키 넣기. 승인 정책이 Off 여도 그렇다. API 토큰 ·
  tailnet · 연결 열쇠 · 다리는 누를 수 없다(D472 의 실행 요청과 같은 문). LAN 요청은 자격을 받지 못하므로(D473) 여기 닿지 못한다.
- **좁히는 동작은 `require_human`** — 거절(`Deny`) · 끊기(`Disconnect`).
- **콜백은 `state` 만**(`GET /api/apps/oauth/callback`) — 제공자의 창은 앱과 남남인 웹 칸 프로필이라 세션 쿠키가 없다(D189 · D193). 그래서 `ApiAuth` 의 면제
  입구 하나이고(LAN 은 면제하지 않는다), 응답은 값을 되비추지 않는 고정 글에 `Cache-Control: no-store` · `Referrer-Policy: no-referrer` 를 단다.

개인 연결의 요청 라우트(`POST /api/connections/{conn_id}/app-requests`)는 그 연결의 **열쇠 자격만** 받는다(D472 의 실행 요청과 같다) — 토큰 · 세션 ·
tailnet 이 그 연결을 흉내 내 요청을 쌓지 못하게. 원격 OAuth 가 켜진 설치에서는 그 연결에 묶인 `nabla:write` OAuth 자격도 같은 연결의 자격으로 받는다
(실행 요청 문과 같다 — scope · 도구 표는 `backend/mcp/oauth_scopes.py`, 능력 · 소유권은 `connection_keys.authorize`). 요청 기록은 `app_requests`, 로그인 흐름은 `app_sign_in` 이 갖고 이 파일은 HTTP 만 잇는다.
오류 문장은 영어 한 줄이고 요청의 값(키 · 사유 · 경로)을 되비추지 않는다. 본문은 어떤 JSON 이든 받아(`Body(None)` 의 `Any`) 손으로 검증한다 —
pydantic 의 422 가 값을 되비추지 않게.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from backend import app_connections, app_oauth, app_requests, app_secrets, app_sign_in, connection_keys
from backend.api_auth import require_human, require_session

router = APIRouter()

KEY_ONLY = ("An app request from a personal connection needs that connection's own key "
            "(nabla connections key issue <connection-id>)")
NOT_PERSONAL = "Only a personal-agent connection can request apps"
NOT_ENABLED = "This connection cannot request apps. A person can turn it on in Nabla"
NOT_SELF = "A personal agent cannot request apps for itself in this version — it runs outside Nabla"
NOT_IN_TEAMS = "Ask only for agents in the teams this connection can see (list_teams)"
NEXT = ("A person decides in Nabla's Inbox. Nothing connects until they approve it and sign in. "
        "Do not ask again while it is waiting")
_BODY_FIELDS = {"agent_id", "app", "reason", "scopes"}

_PAGE_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache", "Referrer-Policy": "no-referrer",
                 "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                 "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}


async def _thread(fn, *args, **kwargs):
    """동기 몸을 스레드에서 — 세 모듈의 거절(문장 한 줄 · 상태 코드)을 HTTP 로 옮긴다. 문장은 값을 싣지 않는다."""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except (app_sign_in.SignInError, app_requests.RequestError, app_connections.AppError) as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except app_secrets.SecureStorageUnavailable:
        raise HTTPException(503, app_secrets.UNAVAILABLE_MESSAGE) from None
    except TimeoutError:
        raise HTTPException(409, "Apps are busy. Try again") from None


def _redirect_uri(request: Request) -> str:
    """루프백 리디렉트 — 이 서버가 듣는 포트로(`http://127.0.0.1:<port>/api/apps/oauth/callback`). 화면이 Vite 를 거쳐 왔어도 콜백은 서버로 곧장 온다."""
    server = request.scope.get("server") or ("127.0.0.1", 80)
    host = "::1" if server[0] == "::1" else "127.0.0.1"
    try:
        return app_oauth.redirect_uri(int(server[1]), host)
    except (TypeError, ValueError):
        raise HTTPException(409, "Nabla cannot tell which port to sign in on") from None


# ── 요청 읽기 ────────────────────────────────────────────────────────────────

@router.get("/apps/requests")
async def list_app_requests(state: Optional[str] = None, agent: Optional[str] = None, app: Optional[str] = None,
                            origin: Optional[str] = None, chat: Optional[str] = None, run: Optional[str] = None,
                            limit: int = app_requests.LIST_MAX):
    """요청 목록(새것부터) — `state` 는 쉼표로 여럿, `agent`(대상) · `app` · `origin`(출처 종류) · `chat` · `run` 으로 거른다. `pending` 은 사람을 기다리는
    요청 수(Inbox 개수)다. 기한이 지난 대기 요청은 읽으면서 `expired` 로 닫힌다."""
    states = [s.strip() for s in state.split(",") if s.strip()] if isinstance(state, str) else None
    rows = await _thread(app_requests.list_requests, states=states, agent_id=agent, app=app, origin_kind=origin,
                         chat_id=chat, run_id=run, limit=limit)
    pending = await _thread(app_requests.pending_count)
    return {"requests": rows, "pending": pending}


@router.get("/apps/requests/{request_id}")
async def get_app_request(request_id: str):
    doc = await _thread(app_requests.get, request_id)
    if doc is None:
        raise HTTPException(404, app_requests.NOT_FOUND)
    return doc


# ── 승인 · 거절 ──────────────────────────────────────────────────────────────

@router.post("/apps/requests/{request_id}/approve")
async def approve_app_request(request_id: str, request: Request, session: str = Depends(require_session)):
    """사람의 `Connect` — 브라우저 세션만(승인 정책과 상관없이). 그 에이전트에 앱을 더하거나 켜고 로그인을 연다:
    `{request, sign_in: {kind: "oauth", url} | {kind: "key"} | {kind: "client"} | {kind: "values"} | null}`. `null` 이면 로그인할 것이 없어 이미 연결됐다."""
    return await _thread(app_sign_in.approve, request_id, session=session, redirect_uri=_redirect_uri(request))


@router.post("/apps/requests/{request_id}/deny")
async def deny_app_request(request_id: str, body: Any = Body(None), proof: dict = Depends(require_human)):
    """사람의 `Deny` — 좁히는 동작이라 `require_human`. 본문의 `note`(선택)는 사람이 쓴 글이고 글로만 그린다."""
    note = body.get("note", "") if isinstance(body, dict) else ""
    if isinstance(body, dict) and set(body) - {"note"}:
        raise HTTPException(400, "A denial takes only a note")
    return await _thread(app_sign_in.deny, request_id, by=proof, note=note)


# ── 로그인 ───────────────────────────────────────────────────────────────────

@router.post("/apps/agents/{agent}/connections/{app}/sign-in")
async def sign_in_app(agent: str, app: str, request: Request, session: str = Depends(require_session)):
    """사람이 Apps(Installed · 앱 상세)에서 누른 `Sign in` — 요청 만들기와 승인이 한 동작이다. 응답은 승인과 같다."""
    return await _thread(app_sign_in.start_for_connection, agent, app, session=session, redirect_uri=_redirect_uri(request))


@router.post("/apps/agents/{agent}/connections/{app}/key")
async def enter_app_key(agent: str, app: str, body: Any = Body(None), session: str = Depends(require_session)):
    """키 넣기 — 브라우저 세션만. 값은 본문으로만 받고 응답에 돌려주지 않는다. 확정은 `app_connections.commit_secret` 이다."""
    return await _thread(app_sign_in.enter_key, agent, app, body, session=session)


@router.post("/apps/agents/{agent}/connections/{app}/disconnect")
async def disconnect_app(agent: str, app: str, proof: dict = Depends(require_human)):
    """`Disconnect` — 좁히는 동작이라 `require_human`. 세대를 올리고 키링을 비우고 제공자 철회를 부른다(실패하면 `warning`)."""
    return await _thread(app_sign_in.disconnect, agent, app)


@router.get("/apps/oauth/callback")
async def oauth_callback(request: Request):
    """제공자가 돌려보내는 루프백 콜백 — 자격은 `state` 하나다(면제 입구, LAN 은 401). 응답은 결과마다 고정된 글이고 요청의 값을 싣지 않는다."""
    query = request.query_params
    values = {name: query.getlist(name) for name in ("state", "code", "iss", "error")}
    if any(len(found) > 1 for found in values.values()):
        outcome = "invalid"                              # 같은 이름을 둘 보낸 콜백은 받지 않는다
    else:
        first = {name: (found[0] if found else None) for name, found in values.items()}
        url = request.url
        port = url.port or (443 if url.scheme == "https" else 80)
        outcome = await asyncio.to_thread(app_sign_in.complete, state=first["state"], code=first["code"], iss=first["iss"],
                                          error=first["error"], host=url.hostname, port=port)
    title, line = app_sign_in.PAGES[outcome]
    html = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width\">"
            f"<title>Nabla — {title}</title></head><body><h1>{title}</h1><p>{line}</p></body></html>")
    return HTMLResponse(html, status_code=200 if outcome == "connected" else 400, headers=_PAGE_HEADERS)


# ── 개인 연결의 요청(PRD §5.1 의 요청자 표) ─────────────────────────────────────

async def _json_body(request: Request) -> Any:
    """본문 — 상한(`connection_keys.BODY_LIMIT`) 안에서만 읽는다."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > connection_keys.BODY_LIMIT):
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


def _connection_request(conn_id: str, body: Any) -> dict[str, Any]:
    """개인 연결의 요청 — 연결 · 능력 · 대상(그 연결이 볼 수 있는 팀의 구성원, 자기 자신 아님 — O3) · 닿는가를 재고 대기 기록 하나를 쓴다."""
    from backend import permissions, tasks, team_drafts
    from backend import connection_capabilities as groups

    conn = tasks.get_connection(conn_id)
    if conn is None:
        raise app_requests.RequestError("Connection not found. Create it in Nabla first (nabla connections add)", 404)
    if conn.get("revoked_at"):
        raise app_requests.RequestError("This connection was revoked in Nabla", 403)
    if conn.get("kind") != "personal":
        raise app_requests.RequestError(NOT_PERSONAL, 403)
    if not groups.capability_on(conn.get("can"), conn.get("kind"), "apps_request"):
        raise app_requests.RequestError(NOT_ENABLED, 403)
    if not isinstance(body, dict) or set(body) - _BODY_FIELDS or not {"agent_id", "app", "reason"} <= set(body):
        raise app_requests.RequestError("An app request holds agent_id, app, reason and optional scopes")
    target = body.get("agent_id")
    if not isinstance(target, str) or target == conn_id:
        raise app_requests.RequestError(NOT_SELF, 403)
    members = {agent for row in team_drafts.list_for(conn).get("teams") or [] for agent in row.get("agents") or []}
    if target not in members:
        raise app_requests.RequestError(NOT_IN_TEAMS, 403)
    try:
        verdict = app_connections.reachable(target)
    except app_connections.AppError as exc:
        raise app_requests.RequestError(str(exc), exc.status) from None
    if not verdict["reachable"]:
        raise app_requests.RequestError(str(verdict["reason"] or "This agent cannot use apps"), 409)
    limit = tasks.connection_limit(conn)
    # 연결의 권한 상한이 편집(`edits`) 이상일 때만 쓰기 범위를 청할 수 있다 — 아니면 읽기 요청(범위 `["read"]` 고정, §5.3)
    access = app_requests.WRITE if limit and permissions.breadth(limit) >= permissions.breadth("edits") else app_requests.READ
    out = app_requests.create(agent_id=target, app=body.get("app"), reason=body.get("reason"), scopes=body.get("scopes"),
                              access=access, origin={"kind": "connection", "connection_id": conn_id},
                              requested_by=f"connection:{conn_id}")
    doc = out["request"]
    return {"request_id": doc["id"], "state": doc["state"], "merged": out["merged"], "agent_id": doc["agent_id"],
            "app": doc["app"], "scopes": doc["scopes"], "expires_at": doc.get("expires_at"), "next": NEXT}


@router.post("/connections/{conn_id}/app-requests")
async def request_app_from_connection(conn_id: str, request: Request):
    """개인 연결이 사람에게 앱 연결을 청한다 — 그 연결의 열쇠 자격만(D472 의 실행 요청과 같은 문 — 그 연결에 묶인 OAuth 자격도 받는다). 대기 기록 하나를 쓰고 접수증을 돌려준다.
    응답은 요청 문서를 그대로 돌려주지 않는다(승인한 세션 꼬리 · 사람의 메모가 요청한 쪽에 새지 않게)."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") not in {"connection", "oauth"}:
        raise HTTPException(403, KEY_ONLY)
    if auth.get("connection") != conn_id:
        raise HTTPException(403, connection_keys.WRONG_CONNECTION)
    body = await _json_body(request)
    return await _thread(_connection_request, conn_id, body)

"""에이전트 Nostr 신원의 라우트(D589) — `/api/agent-identities`. 동작은 `backend.nostr_identity` 에 있고 이 모듈은 문만 지킨다.

- **읽기** — 목록(`GET /api/agent-identities`)은 만들지 않고 키링을 열지 않는다. 한 줄(`GET …/{kind}/{subject_id}`)은 신원이 없으면 그
  자리에서 만든다(lazy, owner 결정 Q2) — 키링을 쓸 수 없으면 만들지 않고 상태 `unavailable` 이다. 한 줄 읽기는 연결 열쇠도 연다
  (`connection_keys.ROUTES` 의 `agent` 묶기 — 허락된 로스터 에이전트만, 다리의 `list_agents` 가 부른다). 연결 · OAuth 자격은 로스터
  에이전트만 읽는다.
- **쓰기** — 앞당겨 만들기 · 바꾸기 · 백업 · 되살리기 · 다시 잇기 · 다시 쓰기 · 지우기는 승인 정책과 무관하게 브라우저 세션만이다
  (`api_auth.require_session` — 토큰 · tailnet 신원 · 연결 열쇠는 403, D500 · D525 의 비밀 넣기 문). 백업 · 되살리기는 이 PC 의 세션만
  받는다 — 원격 owner 세션(D510)과 tailnet 브라우저 세션도 거절한다(owner 결정 Q8).
- **본문** — `Any = Body(None)` 으로 받는다. FastAPI 의 422 는 요청 본문(`input`)을 되비추므로 백업 암호가 응답에 실릴 수 있다 — 꼴이
  틀리면 이 모듈이 값 없는 400 을 낸다.
- **응답에 비밀이 없다** — 백업은 NIP-49 암호문(`ncryptsec`)이고, 신원 응답은 모두 `Cache-Control: no-store` 다.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import api_auth, nostr_identity
from backend.nostr_identity import IdentityError

router = APIRouter()

SESSION_NEEDED = "Changing an agent's Nostr identity needs a browser session. Sign in to Nabla in this browser and try again."
THIS_PC_ONLY = "Backing up or restoring an agent's Nostr key works only in a browser on this computer"
BAD_BODY = "Invalid request"


def _no_store(doc: Any) -> JSONResponse:
    return JSONResponse(doc, headers={"Cache-Control": "no-store"})


def _this_pc(request: Request) -> None:
    """백업 · 되살리기는 이 PC 앞의 브라우저 세션만이다(owner 결정 Q8) — 원격 owner 세션(D510) · tailnet 브라우저 세션 · LAN 요청 ·
    전달 흔적 있는 요청을 거절한다. 전송 판정은 PC 로그인 터미널의 문(`terminal.api.login_denied`)과 같은 `http_guard.local_ui_verdict`
    (루프백 상대 · 서버 포트 Host · 루프백 Origin)이고 Host 이름 검사로 대신하지 않는다. 그 문과 달리 원격 owner 세션의 예외는 없다."""
    from backend import http_guard, ingress

    auth = getattr(request.state, "nabla_auth", None) or {}
    if (api_auth.remote_owner_session(auth) or auth.get("tailnet") or ingress.is_lan(request.scope)
            or http_guard.local_ui_verdict(request.scope, request.headers) is not None):
        raise HTTPException(403, THIS_PC_ONLY)


def _fields(body: Any, allowed: set[str]) -> dict[str, Any]:
    if body is None:
        return {}
    if not isinstance(body, dict) or set(body) - allowed:
        raise HTTPException(400, BAD_BODY)
    return body


def _subject(kind: str, subject_id: str) -> nostr_identity.Subject:
    try:
        return nostr_identity.subject(kind, subject_id)
    except IdentityError as exc:
        raise HTTPException(exc.status, str(exc)) from None


def _recorded(kind: str, subject_id: str) -> nostr_identity.Subject:
    """백업 · 지우기의 대상 — 로스터 편이 지워져도 그 신원의 기록이 남아 있으면 연다(Settings › Agent identities 의 지워진 에이전트 줄). 둘 다 없으면 404."""
    try:
        subj = nostr_identity.subject(kind, subject_id, must_exist=False)
    except IdentityError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    if not nostr_identity.known(subj):
        raise HTTPException(404, nostr_identity.NOT_FOUND)
    return subj


def _run(call):
    try:
        return call()
    except IdentityError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.get("/agent-identities")
def list_nostr_identities():
    return _no_store(_run(nostr_identity.list_all))


@router.post("/agent-identities/create-missing")
def create_missing_nostr_identities(request: Request):
    api_auth.require_session(request, SESSION_NEEDED)
    return _no_store(_run(nostr_identity.create_missing))


@router.post("/agent-identities/export")
def export_nostr_identities(request: Request, body: Any = Body(None)):
    api_auth.require_session(request, SESSION_NEEDED)
    _this_pc(request)
    data = _fields(body, {"passphrase", "log_n"})
    return _no_store(_run(lambda: nostr_identity.export_all(data.get("passphrase"), log_n=data.get("log_n"))))


@router.post("/agent-identities/restore")
def restore_nostr_identities(request: Request, body: Any = Body(None)):
    api_auth.require_session(request, SESSION_NEEDED)
    _this_pc(request)
    data = _fields(body, {"backup", "passphrase", "kind", "subject_id"})
    return _no_store(_run(lambda: nostr_identity.restore(data.get("backup"), data.get("passphrase"),
                                                         kind=data.get("kind"), subject_id=data.get("subject_id"))))


@router.get("/agent-identities/{kind}/{subject_id}")
def read_nostr_identity(kind: str, subject_id: str, request: Request, check: bool = True):
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") in ("connection", "oauth") and kind != "roster":
        raise HTTPException(404, nostr_identity.NOT_FOUND)
    subj = _subject(kind, subject_id)
    return _no_store(_run(lambda: nostr_identity.ensure(subj, check=check)))


@router.post("/agent-identities/{kind}/{subject_id}")
def create_nostr_identity(kind: str, subject_id: str, request: Request):
    api_auth.require_session(request, SESSION_NEEDED)
    subj = _subject(kind, subject_id)
    return _no_store(_run(lambda: nostr_identity.create(subj)))


@router.post("/agent-identities/{kind}/{subject_id}/rotate")
def rotate_nostr_identity(kind: str, subject_id: str, request: Request, body: Any = Body(None)):
    api_auth.require_session(request, SESSION_NEEDED)
    data = _fields(body, {"confirm"})
    subj = _subject(kind, subject_id)
    return _no_store(_run(lambda: nostr_identity.rotate(subj, confirm=data.get("confirm"))))


@router.post("/agent-identities/{kind}/{subject_id}/export")
def export_nostr_identity(kind: str, subject_id: str, request: Request, body: Any = Body(None)):
    api_auth.require_session(request, SESSION_NEEDED)
    _this_pc(request)
    data = _fields(body, {"passphrase", "log_n"})
    subj = _recorded(kind, subject_id)
    return _no_store(_run(lambda: nostr_identity.export_backup(subj, data.get("passphrase"), log_n=data.get("log_n"))))


@router.post("/agent-identities/{kind}/{subject_id}/relink")
def relink_nostr_identity(kind: str, subject_id: str, request: Request):
    api_auth.require_session(request, SESSION_NEEDED)
    subj = _subject(kind, subject_id)
    return _no_store(_run(lambda: nostr_identity.relink(subj)))


@router.post("/agent-identities/{kind}/{subject_id}/adopt")
def adopt_nostr_identity(kind: str, subject_id: str, request: Request):
    api_auth.require_session(request, SESSION_NEEDED)
    subj = _subject(kind, subject_id)
    return _no_store(_run(lambda: nostr_identity.adopt(subj)))


@router.delete("/agent-identities/{kind}/{subject_id}")
def delete_nostr_identity(kind: str, subject_id: str, request: Request, confirm: Optional[str] = None):
    api_auth.require_session(request, SESSION_NEEDED)
    subj = _recorded(kind, subject_id)
    return _no_store(_run(lambda: nostr_identity.delete(subj, confirm=confirm)))

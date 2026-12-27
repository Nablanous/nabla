"""브라우저 세션과 승인 정책 라우트. PIN은 사용하지 않는다.

LAN 리스너가 넘긴 요청(`ingress.is_lan`, LP1)은 익명 bootstrap 도 기계 토큰 로그인도 받지 못한다 - `ApiAuth` 가 두 입구를 면제 목록에 남겨 두는 까닭은 로그인 화면이 403 의
이유를 읽게 하려는 것뿐이다. 세션 쿠키의 `secure` 는 `ingress.cookie_secure` 한 곳이 정한다.

**Nabla 계정 로그인(LP2, D482)**: `POST /auth/google/start` · `GET /auth/callback` · `GET /auth/me` · `POST /auth/team-mode/leave` 가 여기 있다. 그 요청이 온 쪽(`account_login.side` - 원격 · 이 PC)에서
계정 로그인이 닫혀 있으면 시작 · 콜백은 404 다. 이 PC 의 Google 로그인은 Supabase 설정만 있으면 공유 모드와 무관하게 열리고(D507), 다른 기기의 로그인은 사람 여럿 모드에서만 열린다. 계정 로그인 설정이
하나도 없는 설치의 한 사람 모드 `status` · `bootstrap` · `login` 은 바이트 단위로 그대로다. 이 PC 에서 들어온 owner 는 owner 브라우저 세션을, 그 밖은 계정 세션을 받는다 - 둘 다 쿠키는 `SameSite=Lax` 이고
만료까지의 남은 시간이 `Max-Age` 다(토큰 · bootstrap 세션의 쿠키는 예전 그대로 `Strict` · 30일). 흐름 쿠키(`nabla_oauth_<접미사>`)는 `Path=/api/auth/callback` · 10분 · `Lax` 다 - Supabase 에서
돌아오는 cross-site 이동에 실려야 한다.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend import account_login, ingress, owner_identity
from backend.api_auth import SESSION_TTL, TeamModeError, is_local_owner, require_human

router = APIRouter()
_log = logging.getLogger("nabla.account")


class LoginBody(BaseModel):
    token: str


def _refuse_lan(request: Request) -> None:
    if ingress.is_lan(request.scope):
        raise HTTPException(403, ingress.SIGN_IN)


@router.post("/auth/bootstrap")
def bootstrap(request: Request, response: Response):
    _refuse_lan(request)
    from backend.http_guard import local_ui_verdict, tailnet_ui_verdict

    auth = getattr(request.state, "nabla_auth", None) or {}
    # opt-in tailnet 신원(NABLA_TRUST_TAILSCALE=1 + 허용 사용자, `ApiAuth` 가 전송 경계를 쟀다)은 토큰 입력 없이 그 로그인에 묶인 브라우저 세션을 연다 - tailnet 이 본인 전용일 때의 선택이다.
    # 루프백 판정 대신 브라우저 fetch 모양만 본다. 루프백 자동 세션(`local_ui`)의 문은 그대로다.
    tailnet = auth.get("login") if auth.get("kind") == "tailnet" else auth.get("tailnet")
    why = tailnet_ui_verdict(request.scope, request.headers) if tailnet else local_ui_verdict(request.scope, request.headers, bootstrap=True)
    if why:
        raise HTTPException(403, why)
    response.headers["Cache-Control"] = "no-store"
    if auth.get("kind") == "session":
        return {"ok": True}            # 이미 유효한 세션(같은 로그인의 tailnet 세션 포함)은 그대로 쓴다 - 새 쿠키를 내지 않는다
    store = request.app.state.api_auth
    try:
        session = store.bootstrap(request.headers.get("user-agent", ""), tailnet=tailnet)
    except TeamModeError as exc:
        raise HTTPException(403, str(exc)) from None
    except OSError as exc:
        raise HTTPException(503, "Session storage is busy — try again") from exc
    response.set_cookie(store.cookie_name, session, max_age=SESSION_TTL, httponly=True,
                        samesite="strict", path="/", secure=ingress.cookie_secure(request.scope))
    from backend import audit

    audit.record("login", "Tailnet browser session opened" if tailnet else "Local browser session opened",
                 actor={"type": "session", "id": store.session(session)[:8]})
    return {"ok": True}


def _owner_person(store, owner) -> dict:
    """이 PC 의 owner - 부르는 쪽은 owner 세션(토큰 · owner 브라우저 세션)뿐이라 메일(`NABLA_OWNER_EMAIL`)도 그 자신에게만 나간다(D537)."""
    summary = store.people().owner_summary(owner)
    person = {"id": summary["id"], "name": summary["name"], "access_role": "owner"}
    if summary.get("email"):
        person["email"] = summary["email"]
    return person


def _session_record(store, auth: dict | None) -> dict | None:
    key = (auth or {}).get("session")
    return store.record(key) if isinstance(key, str) else None


def _with_picture(store, owner, person: dict, record: dict | None) -> dict:
    """그 세션이 Google 로 들어올 때 받은 사진 주소를 얹는다(D537) - 세션 기록의 것을 읽을 때 다시 잰다. 기록에 없으면(토큰으로 들어온 세션 · 사진을 싣기 전의 판이 낸 세션)
    그 사람의 Google 계정이 마지막 로그인에서 남긴 사진이다(D539) - 지금의 바인딩 참조로만 찾아 다른 사람 · 옮긴 owner 자리의 지난 계정 사진은 나오지 않는다. 사진 없는 계정에는 없다."""
    picture = owner_identity.clean_picture(record.get("picture")) if record else ""
    if not picture:
        bound = store.people().person(person["id"], owner)
        picture = store.remembered_picture(bound.get("binding_ref")) if bound else ""
    return {**person, "picture": picture} if picture else person


def _team_extras(request: Request, store, auth: dict | None) -> dict:
    """사람 여럿 모드의 상태 칸 - `team`(로그인 가능한 길 · 이 PC 의 토큰 Unlock 이 있는가 · 닫혀 있다면 까닭)과, 인증됐다면 `person` · `server`. 값을 못 읽어도 `status` 는 죽지 않는다."""
    lan = ingress.is_lan(request.scope)
    config, reason = account_login.availability(store, where=account_login.side(request.scope))
    team: dict = {"sign_in": ["google"] if config is not None else [], "token": not lan}
    if config is None:
        team["reason"] = account_login.public_reason(reason) if lan else reason       # 설정 이름이 든 까닭은 이 PC 앞에서만
    extras: dict = {"team": team}
    if auth and auth.get("kind") in {"account", "session", "token"}:
        try:
            identity = owner_identity.current()
            owner = identity.owner()
            if auth["kind"] == "account":
                person = store.people().person(auth["user_id"], owner)
                person = {"id": person["id"], "name": person["name"], "access_role": person["access_role"]} if person else None
                if person and "project_scope" in auth:
                    person["project_scope"] = auth["project_scope"]
            else:
                person = _owner_person(store, owner) if owner is not None else None        # 토큰 세션은 이 PC 의 주인(owner)이다
            if person is not None:
                extras["person"] = _with_picture(store, owner, person, _session_record(store, auth))
                extras["server"] = identity.server_info()
        except Exception as exc:  # noqa: BLE001 - 상태 응답은 사람 파일 · 테넌시 문제로 죽지 않는다
            _log.warning("Status could not describe the signed-in person (%s)", type(exc).__name__)
    return extras


def _local_owner_person(store, auth: dict | None) -> dict | None:
    """이 PC 앞의 owner 세션(`is_local_owner`)이 받는 `person` 표지 - Members · People on this computer 를 여는 근거다(D508)."""
    if not is_local_owner(auth):
        return None
    try:
        owner = owner_identity.current().owner()
        if owner is not None:
            return _with_picture(store, owner, _owner_person(store, owner), _session_record(store, auth))
    except Exception as exc:  # noqa: BLE001 - 상태 응답은 사람 파일 · 테넌시 문제로 죽지 않는다
        _log.warning("Status could not describe the signed-in person (%s)", type(exc).__name__)
    return None


def _sign_in_extras(store, auth: dict | None) -> dict:
    """한 사람 모드에서 이 PC 의 요청이 받는 로그인 칸(D507) - Google 로그인이 열렸으면 `sign_in: ["google"]`, 아니면 빈 목록과 까닭(`sign_in_reason`, 설정 이름만 - 이 PC 앞이라 이름을 보여도 된다).
    이 PC 앞의 owner 세션(`api_auth.is_local_owner` - 관리 문과 같은 판정)이면 `person`(owner) 도 싣는다 - 화면이 공유 모드 없이 Members 를 여는 표지다(D508). 자동 로그인 세션에는 싣지 않는다.
    owner 를 모르는 설치(팀 모듈이 없는 공개판 - `owner_identity`)는 싣지 않는다."""
    config, reason = account_login.availability(store, where=account_login.LOCAL)
    out: dict = {"sign_in": ["google"]} if config is not None else {"sign_in": [], "sign_in_reason": reason}
    person = _local_owner_person(store, auth)
    if person is not None:
        out["person"] = person
    return out


def _auth_origin() -> str:
    """서버가 검증한 Supabase 인증 출처(`account_login.Config.url` - 기본 `<ref>.supabase.co` 또는 사용자 지정 도메인). 데스크톱 셸이 토큰으로 읽어 시스템 브라우저로 여는 주소의 호스트를 이것과
    정확히 맞춘다(D507, `desktop/src/signin.js`). 설정이 없거나 틀렸으면 빈 글이다."""
    config, _problems = account_login.load_config()
    return config.url if config is not None else ""


@router.get("/auth/status")
def status(request: Request):
    """로그인 상태. 사람 여럿 모드면 `team` 칸(`_team_extras`)이, 한 사람 모드에서 계정 로그인 설정을 둔 설치의 이 PC 요청이면 `sign_in`(+ 닫혔으면 `sign_in_reason`, owner 세션이면 `person`)이
    붙는다(D507 · D508) - 설정이 없는 설치는 예전 모양 그대로다. `person` 은 owner 세션(토큰 · owner 브라우저 세션)이면 owner 메일을, Google 로 들어온 세션이면 그 로그인의 사진(`picture`)을 함께 싣는다(D537) - 계정 세션의 메일은
    owner 의 것이라도(사무실 LAN 리스너로 들어온 owner) 예전처럼 `/api/auth/me` 에만 있다.
    이 PC 에서 곧바로 온 Bearer 토큰 호출자(CLI · 데스크톱 셸)에게만 서버가 검증한 인증 출처(`auth_origin`)를 싣는다.
    쿠키의 세션은 있으나 이 설치가 닫은 요청(Free 의 멤버 세션, D548 - `ApiAuth` 가 로그인 입구에만 들여보낸다)은 로그인하지 않은 모양에 `refused: "needs_pro"` 가 붙는다 - 사람 · 서버
    칸 없이 로그인 길만 말해 화면이 로그아웃을 내밀고 owner 가 같은 자리에서 다시 들어오게 한다."""
    auth = getattr(request.state, "nabla_auth", None)
    out = {"authenticated": True, "via": auth["kind"]} if auth else {"authenticated": False, "via": None}
    refused = getattr(request.state, "nabla_refused", None)
    if refused:
        out["refused"] = refused
    if ingress.is_lan(request.scope):
        out["remote"] = True      # 화면이 이 PC 의 길 대신 계정 로그인 안내를 보인다(이 PC 의 토큰 · 자동 로그인은 LAN 에 없다)
    store = request.app.state.api_auth
    if store.team_mode():
        out.update(_team_extras(request, store, auth))
    elif account_login.side(request.scope) == account_login.LOCAL:
        if account_login.configured():
            out.update(_sign_in_extras(store, auth))
        elif store.people().exists() or getattr(owner_identity.current(), "has_organizations", lambda _root: False)(store.root):
            person = _local_owner_person(store, auth)
            if person is not None:
                out["person"] = person
    if auth and auth.get("kind") == "token" and account_login.side(request.scope) == account_login.LOCAL:
        origin = _auth_origin()                                    # 셸은 루프백에서 곧바로 묻는다 - 전달 흔적이 있는 요청에는 싣지 않는다
        if origin:
            out["auth_origin"] = origin
    return out


@router.post("/auth/login")
def login(body: LoginBody, request: Request, response: Response):
    _refuse_lan(request)
    store = request.app.state.api_auth
    try:
        code, session = store.login(body.token, request.headers.get("user-agent", ""))
    except OSError as exc:
        raise HTTPException(503, "Session storage is busy — try again") from exc
    if code != 200:
        raise HTTPException(code, "Wrong token" if code == 401 else "Too many attempts — wait a minute")
    response.set_cookie(store.cookie_name, session, max_age=SESSION_TTL, httponly=True,
                        samesite="strict", path="/", secure=ingress.cookie_secure(request.scope))
    from backend import audit

    audit.record("login", "Browser session opened", actor={"type": "session", "id": store.session(session)[:8]})
    return {"ok": True}


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    store = request.app.state.api_auth
    lan = ingress.is_lan(request.scope)
    try:
        # 원격 요청은 원격에서 만든 계정 세션 자기 것만 닫는다 - 이 PC 의 토큰 · `local_ui` 세션은 폐기하지 못하고 브라우저의 쿠키만 지운다(`AuthStore.close`).
        found = store.close(request.cookies.get(store.cookie_name, ""), remote=lan)
    except OSError as exc:
        raise HTTPException(503, "Session storage is busy — try again") from exc
    response.delete_cookie(store.cookie_name, path="/", httponly=True,
                           samesite="strict", secure=ingress.cookie_secure(request.scope))
    from backend import audit

    if found:
        key, record = found
        if record.get("user_id") is not None:
            audit.record("logout", "Account session closed", actor=audit.member_actor(str(record["user_id"])), data_root=store.root)
            owner_identity.current().presence(store.root).forget(str(record["user_id"]))
        else:
            audit.record("logout", "Browser session closed", actor={"type": "session", "id": key[:8]})
    return {"ok": True}


# ── Nabla 계정 로그인(LP2) ───────────────────────────────────────────────────────────────────────
def _off() -> HTTPException:
    return HTTPException(404, "Not Found")


def _google_start_config(request: Request):
    """동기 설정 · 출처 검사 - `(설정, 요청이 온 쪽, 되돌림 출처)`. 파일 IO 와 잠금 대기는 스레드풀에서 처리한다. 되돌림 주소는 요청에서 짓지 않는다(`account_login.return_origin`):
    원격은 리스너가 이미 잰 공유 출처(`ingress.lan_origins`) 가운데 요청의 Origin 과 같은 것, 이 PC 는 신뢰한 앱 출처(`http_guard.ALLOWED_ORIGINS`) 가운데 같은 것이다. 원격의 다른 Origin 은 403,
    이 PC 의 그 밖의 Origin(없음 · 중복 · 허용 출처 밖)은 400 - 흐름 쿠키가 콜백이 오지 않을 호스트에 남는 길을 미리 막는다."""
    store = request.app.state.api_auth
    where = account_login.side(request.scope)
    config, _reason = account_login.availability(store, where=where)
    if config is None:
        raise _off()
    origin = account_login.return_origin(config, where, account_login.request_origin(request.scope))
    if origin is None and where == account_login.REMOTE:
        raise HTTPException(403, ingress.ORIGIN_REFUSED)           # 흐름은 공유 출처에서만 시작한다 - 다른 출처의 쿠키로는 콜백이 닿지 않는다
    if origin is None:
        raise HTTPException(400, account_login.local_origin_refused())
    return config, where, origin


@router.post("/auth/google/start")
async def google_start(request: Request, response: Response):
    """흐름을 시작하고 Supabase 의 Google authorize 주소를 준다. 그 쪽에서 꺼져 있으면 404 이다(출처 규칙은 `_google_start_config`).

    본문은 `_start_body` 가 판정한다: `invite_token` 은 초대 링크로 들어오는 흐름이고, `{"handoff": true}` 는 데스크톱 창의 넘겨받기 흐름이다(D506, 이 PC 의 요청만) - 흐름 쿠키 대신
    넘겨받기 쿠키(`Path=/api/auth/google/handoff`, Strict)를 내고 일회용 값을 함께 돌려준다. 창은 주소를 셸에 넘겨 시스템 브라우저로 열고, 끝나면 그 둘로
    `POST /api/auth/google/handoff` 에서 세션을 가져간다."""
    config, where, origin = await run_in_threadpool(_google_start_config, request)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 4096:
            raise HTTPException(400, "The sign-in request is too large")
    return await run_in_threadpool(_google_start_response, request, response, raw, config, where, origin)


def _google_start_response(request: Request, response: Response, raw: bytearray, config: account_login.Config, where: str, origin: str):
    """본문 판독 · 흐름 발급 · 응답 준비도 이벤트 루프 밖에서 실행한다."""
    from backend import invite_links

    store = request.app.state.api_auth
    body = _start_body(raw)
    handoff = body.get("handoff") is True
    if handoff and where != account_login.LOCAL:
        raise HTTPException(403, account_login.HANDOFF_LOCAL_ONLY)
    invite_hash = None
    if "invite_token" in body:
        invite_hash = invite_links.digest(body["invite_token"])
        if invite_hash is None:
            raise HTTPException(400, "This invite link is invalid")
    service = account_login.service_for(store)
    secure = ingress.cookie_secure(request.scope)
    response.headers["Cache-Control"] = "no-store"
    if handoff:
        flow_id, nonce, url = service.start_handoff(config, origin=origin, invite_hash=invite_hash)
        response.set_cookie(store.handoff_cookie_name, flow_id, max_age=int(account_login.FLOW_TTL), httponly=True, samesite="strict",
                            path=account_login.HANDOFF_PATH, secure=secure)
        return {"url": url, "handoff": nonce}
    flow_id, url = service.start(config, remote=where == account_login.REMOTE, origin=origin, invite_hash=invite_hash)
    response.set_cookie(store.flow_cookie_name, flow_id, max_age=int(account_login.FLOW_TTL), httponly=True, samesite="lax",
                        path=account_login.CALLBACK_PATH, secure=secure)
    return {"url": url}


def _start_body(raw: bytearray) -> dict[str, Any]:
    """시작 본문 - 없음 · `{}` · 초대 링크 토큰(`invite_token`) · 넘겨받기 표시(`handoff`, boolean, D506)만 받는다. 그 밖은(객체가 아닌 JSON 도) 400 이고 값을 되비추지 않는다 -
    본문을 직접 읽어 여기서 판정하는 까닭이다(FastAPI 의 422 는 받은 값을 `input` 으로 되돌려 준다)."""
    try:
        body = json.loads(raw) if raw else {}
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(400, "The sign-in request must be a JSON object") from None
    if not isinstance(body, dict) or not set(body) <= {"invite_token", "handoff"} or not isinstance(body.get("handoff", False), bool):
        raise HTTPException(400, "The sign-in request must be a JSON object with an optional invite_token and handoff flag")
    return body


def _arrive(request: Request, store, location: str, *, session: str = "", expires: float = 0.0) -> RedirectResponse:
    """콜백의 응답 - 고정된 상대 주소로 303, 흐름 쿠키 지우기, 세션 쿠키(성공일 때), 캐시 · Referer 끄기. 주소는 요청에서 짓지 않는다."""
    secure = ingress.cookie_secure(request.scope)
    redirect = RedirectResponse(location, status_code=303)
    redirect.headers["Cache-Control"] = "no-store"
    redirect.headers["Referrer-Policy"] = "no-referrer"
    redirect.delete_cookie(store.flow_cookie_name, path=account_login.CALLBACK_PATH, httponly=True, samesite="lax", secure=secure)
    if session:
        redirect.set_cookie(store.cookie_name, session, max_age=max(1, int(expires - time.time())), httponly=True, samesite="lax", path="/", secure=secure)
    return redirect


@router.get("/auth/callback")
def google_callback(request: Request):
    """Supabase 에서 돌아오는 최상위 이동. 흐름 쿠키의 흐름을 **먼저 지우고**(한 번만) 교환 → 검증 → 사람 판정 → 세션을 한다. 성공은 `303 /` + 세션 쿠키, 실패는 `303 /#login-error=<코드>`
    (`not_invited` · `email_unverified` · `expired` · `unavailable` · `failed`)이고 세션 · 사람 기록은 없다. 흐름은 그것을 시작한 쪽(원격 · 이 PC)으로 돌아와야 쓰인다.
    질의에 `handoff` 가 있으면 데스크톱 창의 넘겨받기 흐름의 콜백(시스템 브라우저)이다(`_handoff_arrive`, D506)."""
    store = request.app.state.api_auth
    where = account_login.side(request.scope)
    config, _reason = account_login.availability(store, where=where)
    if config is None:
        raise _off()
    if account_login.HANDOFF_PARAM in request.query_params:
        return _handoff_arrive(request, store, config, where)
    remote = where == account_login.REMOTE
    flow = account_login.service_for(store).flows.take(request.cookies.get(store.flow_cookie_name))
    if flow is None or flow.remote != remote:
        return _arrive(request, store, "/#login-error=expired")          # 쿠키가 없다 · 10분을 넘겼다 · 이미 썼다 · 다른 쪽에서 시작했다 - 감사에 남길 시도가 아니다
    try:
        outcome = account_login.complete(store, config, flow, _callback_code(request), request.scope, request.headers.get("user-agent", ""))
    except Exception as exc:  # noqa: BLE001 - 어떤 뜻밖의 오류도 사람에게는 로그인 실패 한 가지다(값 없이 종류만 남긴다)
        _log.warning("Account sign-in failed unexpectedly (%s)", type(exc).__name__)
        return _arrive(request, store, "/#login-error=failed")
    if outcome.error:
        return _arrive(request, store, f"/#login-error={outcome.error}")
    location = "/"
    if outcome.project_scope:
        location += "#" + urlencode({k: v for k, v in outcome.project_scope.items() if v is not None})
    return _arrive(request, store, location, session=outcome.cookie, expires=outcome.expires)


def _callback_code(request: Request) -> str | None:
    """콜백의 코드 - 정확히 하나이고 Supabase 가 `error` 로 돌려보내지 않았고 코드의 모양일 때만. 값은 어디에도 싣지 않는다."""
    codes = request.query_params.getlist("code")
    return codes[0] if len(codes) == 1 and "error" not in request.query_params and account_login.valid_code(codes[0]) else None


# ── 데스크톱 창의 넘겨받기(D506) ─────────────────────────────────────────────────────────────────
_HANDOFF_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "DENY",
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"}
_HANDOFF_PAGE = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                 '<meta name="color-scheme" content="light dark"><title>Nabla sign-in</title>'
                 '<style>body{{font:16px/1.5 system-ui,sans-serif;margin:0;min-height:100vh;display:grid;place-items:center}}main{{max-width:30rem;padding:2rem}}</style>'
                 '</head><body><main><h1>{title}</h1><p>{line}</p></main></body></html>')
_HANDOFF_DONE = ("You're signed in to Nabla", "Go back to the Nabla window. You can close this tab.")
_HANDOFF_NOT_DONE = ("Sign-in did not finish", "Go back to the Nabla window to see why and try again. You can close this tab.")


def _handoff_page(*, done: bool) -> HTMLResponse:
    """시스템 브라우저에 남는 고정된 안내 한 장 - 요청의 값은 하나도 싣지 않고(되비추지 않는다) 스크립트 · 바깥 자원 · 쿠키가 없다."""
    title, line = _HANDOFF_DONE if done else _HANDOFF_NOT_DONE
    return HTMLResponse(_HANDOFF_PAGE.format(title=title, line=line), headers=_HANDOFF_HEADERS)


def _handoff_arrive(request: Request, store, config, where) -> HTMLResponse:
    """넘겨받기 흐름의 콜백(시스템 브라우저). 공개 표지는 한 번만 쓰이고 이 PC 의 요청에서만 받는다. 교환 · 검증 · 사람 판정까지 하고 결과를 흐름에 둔다 - 세션도 흐름 쿠키도 이 브라우저에
    내지 않는다(세션은 그 창이 가져간다). 표지가 맞지 않는 콜백은 감사에 남길 시도가 아니다(익명이 두들긴 것)."""
    refs = request.query_params.getlist(account_login.HANDOFF_PARAM)
    service = account_login.service_for(store)
    found = service.flows.take_ref(refs[0]) if len(refs) == 1 and where == account_login.LOCAL else None
    if found is None:
        return _handoff_page(done=False)
    key, flow = found
    try:
        result = account_login.complete_handoff(store, config, flow, _callback_code(request), request.scope)
    except Exception as exc:  # noqa: BLE001 - 어떤 뜻밖의 오류도 그 창에는 로그인 실패 한 가지다(값 없이 종류만 남긴다)
        _log.warning("Account sign-in failed unexpectedly (%s)", type(exc).__name__)
        result = account_login.Handoff(error="failed")
    service.flows.finish(key, result)
    return _handoff_page(done=not result.error)


@router.post("/auth/google/handoff")
def google_handoff(request: Request, response: Response, body: Any = Body(None)):
    """데스크톱 창이 넘겨받기 흐름의 결과를 가져간다(D506). 이 PC 의 요청만이고, 창의 넘겨받기 쿠키(흐름 id) · 본문의 일회용 값 · 시작과 같은 Origin 이 다 맞아야 한다.
    답은 `{"state": "pending"}` · `{"state": "signed_in"}`(그 창에 계정 세션 쿠키) · `{"state": "failed", "error": <화면 코드>}` 셋이고, 결과는 한 번만 가져간다. 맞지 않는 물음은
    흐름을 지우지 않고 `expired` 로 답한다(없는 흐름과 구별하지 않는다)."""
    store = request.app.state.api_auth
    where = account_login.side(request.scope)
    config, _reason = account_login.availability(store, where=where)
    if config is None:
        raise _off()
    if where != account_login.LOCAL:
        raise HTTPException(403, account_login.HANDOFF_LOCAL_ONLY)
    nonce = body.get("handoff") if isinstance(body, dict) and set(body) == {"handoff"} else None
    if not isinstance(nonce, str):
        raise HTTPException(400, "The handoff request must be a JSON object with the handoff value")
    response.headers["Cache-Control"] = "no-store"
    service = account_login.service_for(store)
    state, flow = service.flows.claim(request.cookies.get(store.handoff_cookie_name), nonce, account_login.request_origin(request.scope))
    if state == "pending":
        return {"state": "pending"}
    if state != "done" or flow is None:
        return {"state": "failed", "error": "expired"}
    secure = ingress.cookie_secure(request.scope)
    response.delete_cookie(store.handoff_cookie_name, path=account_login.HANDOFF_PATH, httponly=True, samesite="strict", secure=secure)
    outcome = account_login.claim_handoff(store, flow.result, request.headers.get("user-agent", ""))
    if outcome.error:
        return {"state": "failed", "error": outcome.error}
    response.set_cookie(store.cookie_name, outcome.cookie, max_age=max(1, int(outcome.expires - time.time())), httponly=True, samesite="lax", path="/",
                        secure=secure)
    return {"state": "signed_in", **({"project_scope": outcome.project_scope} if outcome.project_scope else {})}


@router.get("/auth/me")
def me(request: Request):
    """계정 세션의 사람 - 자기 메일은 자기에게만 나간다(그 로그인의 Google 사진이 있으면 `picture` 도, D537). 이 PC 의 계정 세션은 한 사람 모드에도 있다(D507) - 계정 세션이 아닌 호출자는
    예전처럼 한 사람 모드에서 404, 사람 여럿 모드에서 403 이다."""
    store = request.app.state.api_auth
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") != "account":
        if not store.team_mode():
            raise _off()
        raise HTTPException(403, "Sign in with your Nabla account to see this")
    owner = owner_identity.current().owner()
    person = store.people().person(auth["user_id"], owner)
    record = store.record(auth["session"])
    if person is None or record is None:
        raise HTTPException(401, "Authentication required")
    return _with_picture(store, owner, {"id": person["id"], "name": person["name"], "email": person["email"], "access_role": person["access_role"],
                                        **({"project_scope": auth["project_scope"]} if "project_scope" in auth else {}),
                                        "via": record.get("via", "google"), "remote": bool(record.get("remote")),
                                        "expires": owner_identity.iso(float(record["expires"]))}, record)


@router.post("/auth/team-mode/leave")
def leave_team_mode(request: Request):
    """공유 끝내기(Stop sharing) - 사람 여럿 모드의 일이라 몸은 팀 구현에 있다(`people_api.leave_team_mode`: 이 PC 앞의 토큰 세션만 · 스위치가 켜져 있으면 409).
    라우트는 등록 순서(`route_order.golden.json`)를 지키려고 여기 남는다. 팀 모듈이 없는 설치는 끝낼 공유가 없어 404 다(`owner_identity.SingleOwner`)."""
    return owner_identity.current().leave_team_mode(request)


@router.get("/approvals/policy")
def approval_policy():
    from backend import approval_policy

    return approval_policy.load()


@router.put("/approvals/policy")
def put_approval_policy(body: dict, request: Request):
    from backend import approval_policy

    proof = require_human(request)
    try:
        return approval_policy.save(body, proof)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

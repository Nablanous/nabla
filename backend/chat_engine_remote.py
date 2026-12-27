"""원격 Chat(D667 → D685 M3) - 주인의 다른 기기(같은 tailnet)의 브라우저가 연 Nabla 화면이 Chat 의 일회용 로그인 주소를 받는 길의 판정.

그 화면은 Nabla 의 네이티브 런타임이다 - 엔진 웹을 따로 열지 않고 이 백엔드의 `/api/runtime` 하나로 엔진에 닿는다(둘째 포트의 엔진 웹은 없다).
그래서 받는 이는 둘뿐이다: D180 이 인증한 tailnet 브라우저 세션 가운데 `NABLA_ENGINE_REMOTE_LOGINS`(쉼표로 가른 정확한 로그인, 비면 꺼짐)에 든 로그인,
그리고 자기 호스팅 tailnet 리스너(D510)에서 발급된 살아 있는 owner 세션이다. 데스크톱 감독의 엔진(관리 모드)은 늘 거절이다.
기본은 닫혀 있다 - 목록이 없고 D510 리스너가 아니면 지금처럼 403 `loopback_only` 다. 값은 요청마다 읽고, 값이 틀리면 꺼짐이다(기동 오류가 아니다 - 이 PC 의
Chat 은 그대로 돈다). 경고는 프로세스마다 한 번이고 변수 이름만 적는다.
예외는 하나다(2026-11-19 핫픽스): 원격 Chat 의 이름 둘(`api_auth.REMOTE_CHAT_ENVS` - 옛 둘째 포트 `NABLA_ENGINE_REMOTE_WEB_ORIGIN` 은 이제 아무것도 열지
않지만 켜려는 뜻으로는 센다) 중 하나라도 놓였는데 D180 이 허용 목록 없이 켜져 있으면(`NABLA_TRUST_TAILSCALE=1`, `NABLA_TRUST_TAILSCALE_USERS` 비었음 - 그 판은
tailnet 의 아무 로그인에게나 Nabla 세션을 낸다) 앱 공장과 lifespan 이 기동을 멈추고(`refuse_open_tailnet_trust`), 기동 거절을 지나친 판에서는 D180
자신(`api_auth.tailnet_login`)이 아무 로그인도 믿지 않으며 이 길도 요청마다 꺼짐이다.

이 모듈은 tailnet 판정을 새로 짓지 않는다(D667 R3). 신원은 D180 의 `api_auth.tailnet_login` · D510 의 `api_auth.remote_owner_session`, 브라우저의 fetch
모양은 `http_guard.tailnet_ui_verdict`, LAN · LP2 리스너는 `ingress.is_lan` · `ingress.via_tailnet_listener`, 데스크톱 감독은 `chat_engine._managed` 를 그대로
부른다. 거절은 닫힌 까닭 낱말 하나로만 말하고(로그에도 그 낱말뿐이다) 응답은 지금의 403 `loopback_only` 그대로다 - 어느 규칙이 걸렸는지 밖에 알리지 않는다.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional
from urllib.parse import urlsplit

from backend import api_auth, audit, chat_engine, http_guard, ingress

WEB_ORIGIN_ENV, LOGINS_ENV = api_auth.REMOTE_CHAT_ENVS   # NABLA_ENGINE_REMOTE_WEB_ORIGIN · NABLA_ENGINE_REMOTE_LOGINS - D180 의 신뢰도 이 둘을 본다
#: 원격 발급 한 번의 감사 종류 - 로그인 · 주소 · 경로는 싣지 않는다(R7)
GRANT_KIND = "engine.embed.remote"
GRANT_SUMMARY = "Remote Chat sign-in issued"
GRANTED = "granted"
#: 거절의 까닭 낱말 - 닫힌 표이고 로그에 남는 것은 이 낱말뿐이다(D667 C3)
REASONS = ("remote_off", "managed", "lan", "not_tailnet", "not_tailnet_session", "login_not_allowed", "browser_shape", "origin_mismatch")

_LOGIN_MAX = ingress.TAILNET_LOGIN_MAX
_log = logging.getLogger("nabla.engine")
_warned: set[str] = set()


def _warn(name: str, problem: str = "is not valid") -> None:
    """설정 탓에 원격 Chat 이 꺼졌다는 경고 - 변수 이름과 닫힌 문구만(값은 싣지 않는다), 이름마다 프로세스에서 한 번."""
    if name not in _warned:
        _warned.add(name)
        _log.warning("Remote Chat is off: %s %s", name, problem)


def _login_shape(value: str) -> bool:
    """로그인 한 줄의 꼴 - 출력 가능한 ASCII 1 ~ 320자, 빈칸 · 쉼표 없음(`ingress._login_shape` 의 꼴에서 빈칸을 뺐다)."""
    return 0 < len(value) <= _LOGIN_MAX and all(0x21 <= ord(ch) <= 0x7E and ch != "," for ch in value)


def remote_logins() -> frozenset[str]:
    """`NABLA_ENGINE_REMOTE_LOGINS` 의 정확한 로그인들 - 없으면 빈 집합(조용히). 꼴이 틀린 줄이 하나라도 있으면 전부 빈 집합과 경고 한 번이다."""
    raw = os.environ.get(LOGINS_ENV)
    if raw is None:
        return frozenset()
    found = [part.strip() for part in raw.split(",") if part.strip()]
    if not all(_login_shape(login) for login in found):
        _warn(LOGINS_ENV)
        return frozenset()
    return frozenset(found)


def _open_tailnet_trust() -> bool:
    """D180 신뢰가 켜졌는데(`NABLA_TRUST_TAILSCALE=1`) 그 허용 목록(`NABLA_TRUST_TAILSCALE_USERS`)이 비었는가 - 원격 이름이 없는 D180 은 그때 **아무 로그인이나** 받는다.
    목록은 `api_auth.tailnet_users` 로 읽는다(`tailnet_login` 과 같은 읽기)."""
    return os.environ.get(api_auth.TAILNET_ENV) == "1" and not api_auth.tailnet_users()


#: 기동 거절의 문장 - 이름만 싣고 값은 싣지 않는다(R7)
OPEN_TRUST_PROBLEM = (f"Remote Chat needs {api_auth.TAILNET_USERS_ENV}: with {api_auth.TAILNET_ENV}=1 and that list empty, "
                      f"every tailnet login gets a Nabla session. List your tailnet logins there, or unset "
                      f"{WEB_ORIGIN_ENV} and {LOGINS_ENV}.")


def startup_problem() -> Optional[str]:
    """기동을 멈춰야 할 설정이면 그 문장, 아니면 None. 원격 Chat 의 이름을 놓았는데 D180 의 허용 목록이 비어 있으면 거절한다(2026-11-19 핫픽스 P0) -
    그 판의 개발판은 tailnet 의 어느 로그인에게나 Nabla 세션을 냈다. 원격 이름이 없으면 오늘의 판 그대로라 아무것도 하지 않는다(R1).
    이 거절을 지나친 판(앱을 이 이름 없이 지은 뒤 이름이 놓인 판)은 `api_auth.tailnet_login` 이 같은 조건에서 아무 로그인도 믿지 않는다(R5 P1)."""
    if api_auth.remote_chat_named() and _open_tailnet_trust():
        return OPEN_TRUST_PROBLEM
    return None


def refuse_open_tailnet_trust() -> None:
    """`startup_problem` 이 문장을 내면 기동을 멈춘다. 앱 공장(`main.create_app`)이 설정을 읽은 바로 뒤에 부르고(lifespan 을 돌리지 않는 실행기도
    앱은 지어야 서빙한다 - R5 P1), lifespan 첫머리에서 한 번 더 부른다(그 사이에 바뀐 환경). 이 모듈의 오류 기록은 그 문장 하나이고,
    uvicorn 이 그 뒤에 붙이는 traceback 에도 설정 값은 없다."""
    problem = startup_problem()
    if problem is not None:
        _log.error(problem)
        raise RuntimeError(problem)


def _first_headers(scope: dict[str, Any]) -> dict[str, str]:
    """`BrowserGuard` 와 같은 머리 표 - 소문자 이름 → 첫 값. 중복은 `tailnet_ui_verdict` 가 원시 목록으로 따로 잰다."""
    headers: dict[str, str] = {}
    for name, value in scope.get("headers") or []:
        headers.setdefault(name.decode("latin-1").lower(), value.decode("latin-1"))
    return headers


def remote_embed_origin(request: Any) -> tuple[Optional[str], str]:
    """이 PC 의 루프백이 아닌 브라우저의 embed 가 원격 Chat 의 표를 받는가 - `(그 화면의 출처, "granted")` 또는 `(None, 까닭)`. 차례는 D667 C3 를 따른다."""
    scope = request.scope
    if chat_engine._managed() is not None:
        return None, "managed"
    auth = getattr(request.state, "nabla_auth", None) or {}
    headers = _first_headers(scope)
    if api_auth.remote_owner_session(auth):
        if not ingress.via_tailnet_listener(scope):
            return None, "lan"
        public = ingress.public_origin()
        if not public:
            return None, "remote_off"
        names = [name.lower() for name, _ in scope.get("headers") or []]
        if names.count(b"host") > 1 or names.count(b"origin") > 1:
            return None, "browser_shape"
        if (headers.get("origin") != public
                or headers.get("sec-fetch-site") != "same-origin"
                or headers.get("sec-fetch-mode") != "cors"
                or headers.get("sec-fetch-dest") != "empty"):
            return None, "browser_shape"
        return public, GRANTED
    if ingress.is_lan(scope):
        return None, "lan"
    if startup_problem() is not None:
        _warn(api_auth.TAILNET_USERS_ENV, "is empty")
        return None, "remote_off"
    logins = remote_logins()
    if not logins:
        return None, "remote_off"
    login = api_auth.tailnet_login(scope)
    if login is None:
        return None, "not_tailnet"
    if auth.get("kind") != "session" or auth.get("tailnet") != login:
        return None, "not_tailnet_session"
    if login not in logins:
        return None, "login_not_allowed"
    if http_guard.tailnet_ui_verdict(scope, headers) is not None:
        return None, "browser_shape"
    try:
        page = urlsplit(headers.get("origin", ""))
    except ValueError:
        return None, "origin_mismatch"
    if page.scheme != "https" or not page.hostname:
        return None, "origin_mismatch"
    return f"{page.scheme}://{page.netloc}", GRANTED


def audit_grant(thread: bool, page: Optional[str] = None) -> None:
    """원격 발급 한 번의 감사 줄 - 스레드로 바로 여는가와, Settings 칸이 틀에 넣는 엔진 설정 페이지의 발급이면 그 페이지 이름(`chat_engine.SETTINGS_PAGES` 의 닫힌
    목록 - `embed_request` 가 이미 걸렀다)을 싣는다. 로그인 · 주소 · 경로 · 자격은 싣지 않는다(R7). 페이지 발급도 엔진의 보통 세션 하나를 낸다 - 그 페이지만 보인다는
    것은 화면의 성질이고 세션의 성질이 아니다(D670 결정 11, 세 번째 독립 검토 8)."""
    detail: dict[str, Any] = {"thread": bool(thread)}
    if page:
        detail["page"] = str(page)
    audit.record(GRANT_KIND, GRANT_SUMMARY, detail=detail)

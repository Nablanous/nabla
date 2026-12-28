"""Nabla 계정 로그인(LP2, D482) - Supabase Auth 의 Google 을 **서버 쪽 PKCE** 로 한 번 검증하고 자기 세션을 낸다.

흐름은 이렇다. 브라우저가 `POST /api/auth/google/start` 를 부르면 서버가 흐름(32바이트 난수 id + PKCE 검증자)을 **메모리에만** 만들고 Supabase `/auth/v1/authorize` 주소를 준다.
Google → Supabase → `GET /api/auth/callback?code=…` 로 돌아오면 서버가 흐름을 **한 번만** 쓰고(`Flows.take`) 코드를 검증자와 바꾸고(`/auth/v1/token?grant_type=pkce`), 접근 토큰을
**JWKS 공개 키로만** 검증한다(ES256 · RS256, `none` · HS* 거절 - 공유 비밀을 조정자에 두지 않는다, PRD §5.1). 통과하면 사람 판정(`people.admit`)과 세션 발급(`AuthStore.issue_account_session`)을 하고,
Supabase 쪽 세션을 바로 끊고(`/auth/v1/logout?scope=local`, 실패해도 로그인은 유지) 두 토큰을 **버린다** - 접근 토큰 · 갱신 토큰 · 코드 · 검증자 · publishable 키는 세션 기록 · 감사 · 로그 · 응답
어디에도 싣지 않는다(시험이 카나리아 값으로 잰다).

- **이 PC 의 Google 로그인은 공유 모드와 무관하다**(D507). Supabase 설정(`NABLA_SUPABASE_URL` · `NABLA_SUPABASE_PUBLISHABLE_KEY` · `NABLA_OWNER_EMAIL`)이 온전하면 이 PC 의 요청에서 열리고,
  들어오는 계정은 owner · 초대 · 허용 목록뿐이다. 스위치(`NABLA_ACCOUNT_LOGIN=google`)와 그 표지(사람 여럿 모드)는 **다른 기기**의 로그인만 연다. 이 PC 에서 들어온 owner 는 계정 세션이 아니라
  이 PC 의 owner 브라우저 세션을 받는다(`AuthStore.issue_owner_session` - 토큰 세션과 같은 자리, 그 Google 바인딩에 묶여 요청마다 다시 잰다). 그 밖의 사람과 다른 기기의 세션은 계정 세션이다.
- **되돌림 주소는 요청에서 짓지 않는다**(`return_origin`, D505 · D507). 설정이 정한 출처 가운데 요청의 Origin 과 글자 그대로 같은 것 하나다 - 원격은 리스너가 이미 잰 공유 출처(`remote_origins` -
  `NABLA_PUBLIC_ORIGIN` · `NABLA_LAN_ORIGINS`), 이 PC 는 신뢰한 앱 출처(`local_origins` - BrowserGuard 의 허용 출처: dev 출처 · 데스크톱 셸이 올린 자기 출처 · `NABLA_ALLOWED_ORIGINS`, 공유 출처는 뺀다)다.
  이 PC 의 출처는 서버가 본 TCP 상대가 루프백이고 원격 신호 · 전달 흔적이 없는 요청(`side`)에서만 받는다. Host · `X-Forwarded-Host` · 질의 칸은 쓰지 않는다.
- **`user_metadata` 는 판정에 쓰지 않는다**(사용자가 직접 고칠 수 있다). 표시 이름(`full_name` · `name`)만 거기서 읽고 `owner_identity.clean_name` 으로 거른 글자로만 쓴다.
  프로필 사진은 Google identity 의 `identity_data`(`picture`, 없으면 `avatar_url`)에서만 읽어 `owner_identity.clean_picture` 를 지난 Google 사진 주소만 그 로그인의 세션 기록에 싣는다(D537) -
  사람 파일에는 쓰지 않고 판정에도 쓰지 않는다.
- **사람을 알아보는 값은 Google 계정 고유 번호(`sub`) 하나다**(D486). Supabase 사용자 응답의 `identities[]` 에서 공급자가 `google` 인 identity 가 **정확히 하나**여야 하고, 그 identity 가 실은 Google `sub`
  (`identity_data.sub`, 없으면 identity `id`)가 비어 있지 않아야 한다. 메일은 바인딩이 없는 초대 · 허용 목록 · owner 를 처음 한 번 찾을 때만 쓰고(`people.admit`), 그 메일은 **Google 이 확인한 메일**이다:
  Google identity 의 `identity_data.email` 이 있어야 하고 `identity_data.email_verified` 가 boolean 참이어야 한다(아니면 `email_unverified`, D505). 이 칸은 로그인 때마다 Supabase 가 공급자의 답으로
  다시 쓰는 칸이다 - Supabase 의 대표 메일(`user.email`)은 관리 API 나 메일 바꾸기로 바뀔 수 있어 판정에 쓰지 않는다. `email_confirmed_at` 도 판정 근거가 아니다 - 과거의 메일 확인은 지금 그 메일함의
  주인이라는 증명이 아니고, 프로젝트가 메일 확인을 끄면 Google 이 확인하지 않은 메일에도 찍힌다. Supabase 사용자 UUID(`user.id`)와 발급자(`iss`)는 기록용이다.
- **데스크톱 창은 넘겨받기 흐름이다**(D506, RFC 8252 의 루프백 되돌림). 창은 앱 문서 밖으로 이동하지 못하므로 셸이 로그인 주소를 시스템 브라우저로 열고, 시스템 브라우저는 이 PC 의
  콜백(`…/api/auth/callback?handoff=<공개 표지>`)으로 돌아온다. 콜백은 교환 · 검증 · 사람 판정까지만 하고 **시스템 브라우저에는 아무 쿠키도 내지 않는다.** 세션은 그 창이 가져간다
  (`POST /api/auth/google/handoff`): 창의 쿠키 저장소에만 있는 넘겨받기 쿠키(흐름 id) + 창의 문서만 쥔 일회용 값 + 시작과 같은 Origin 이 다 맞아야 하고, 결과는 한 번만 · 2분 안에 가져간다.
  공개 표지는 콜백이 한 번 쓰면 지워지고 그것만으로는 아무것도 가져가지 못한다. 넘겨받기는 이 PC 의 요청(`side` 가 `LOCAL`)에서만 열린다.
- **인터넷이나 Supabase 가 끊기면 새 로그인만 안 된다**(`unavailable`). 이미 받은 세션은 만료까지 산다 - 요청마다 Supabase 를 부르지 않는다.
- PyJWT 는 **늦게** 임포트한다 - 없으면 서버는 뜨고 계정 로그인만 닫힌다(한 줄 로그).
- Supabase 로 나가는 HTTP 는 `_transport`(시험이 `httpx.MockTransport` 로 바꿔 끼운다)를 지난다. 시험은 네트워크를 쓰지 않는다.
- owner 의 정체와 사람 판정(사람 파일의 `admit`)은 `owner_identity` 를 지난다 - 이 모듈은 팀 모듈(`people`)을 import 하지 않는다(리팩터 A1). 팀 모듈이 없는 설치에는 사람 파일이
  없어 계정 로그인이 닫힌다(`availability`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from backend import api_auth, audit, http_guard, ingress, invite_links, owner_identity

_log = logging.getLogger("nabla.account")

URL_ENV = "NABLA_SUPABASE_URL"
KEY_ENV = "NABLA_SUPABASE_PUBLISHABLE_KEY"
FLOW_TTL = 600.0                      # 흐름은 10분 - 코드는 Supabase 쪽에서 5분 한 번이다
MAX_FLOWS = 64                        # 프로세스당 - 넘치면 가장 오래된 것부터 버린다
EXCHANGE_TIMEOUT = 10.0               # 코드 교환 · JWKS - 재시도 없음
LOGOUT_TIMEOUT = 5.0
READY_TIMEOUT = 3.0                   # 인증이 답하는지 묻는 한 번(`Service.ready`)의 연결 · 읽기마다 - 원격 게이트웨이는 시작점을 10초 기다린다
READY_TTL = 10.0                      # 답한다는 결과를 다시 쓰는 시간 - 방금 답한 프로젝트는 그사이 다시 쉬지 않는다
NOT_READY_TTL = 2.0                   # 답하지 않는다는 결과를 다시 쓰는 시간 - 기다리는 화면이 몰려도 Supabase 는 2초에 한 번만 부른다
JWKS_TTL = 600.0                      # Supabase 가 그 끝점을 10분 캐시한다
JWKS_REFETCH_GAP = 60.0               # 모르는 `kid` 때문에 다시 받는 것은 60초에 한 번까지
LEEWAY = 60                           # `exp` · `iat` 시계 여유(초)
BODY_LIMIT = 262144
CALLBACK_PATH = http_guard.CALLBACK_PATH           # `BrowserGuard` 의 cross-site 예외와 같은 한 경로
ERRORS = ("not_invited", owner_identity.NEEDS_PRO, owner_identity.NO_SEAT, "email_unverified", "expired", "unavailable", "failed")      # Pro 의 문의 두 코드(D548)
REMOTE, LOCAL = "remote", "local"                  # 요청이 온 쪽(`side`) - 원격 리스너가 넘긴 요청 · 이 PC 의 루프백에서 온 요청
HANDOFF_PARAM = "handoff"                          # 넘겨받기 흐름이 되돌림 주소에 싣는 공개 표지의 이름(D506) - 시스템 브라우저가 들고 돌아온다
HANDOFF_PATH = "/api/auth/google/handoff"          # 창이 결과를 가져가는 한 경로 - 넘겨받기 쿠키는 이 경로에만 실린다
HANDOFF_TTL = 120.0                                # 콜백이 끝낸 결과를 창이 가져가야 하는 시간(초) - 창은 몇 초마다 묻는다
HANDOFF_LOCAL_ONLY = "Signing in through your web browser works only on this computer"
REMOTE_APP_ENV = "NABLA_REMOTE_APP"                # 다른 기기의 owner 가 이 PC 와 같은 앱을 받는가(D510) - 없거나 비었거나 정확히 `owner` 면 받는다, 그 밖의 값은 닫힌 쪽

#: 시험이 `httpx.MockTransport` 로 바꿔 끼운다(`aa_bench._transport` 와 같은 관례). None 이면 실제 전송이다.
_transport: httpx.BaseTransport | None = None

_KEY_SHAPE = re.compile(r"[\x21-\x7e]{8,1024}")
_FLOW_ID = re.compile(r"[A-Za-z0-9_-]{43}")
_CODE = re.compile(r"[A-Za-z0-9._~-]{1,512}")
_ALG_FOR_KTY = {"EC": "ES256", "RSA": "RS256"}
# OIDC 의 `sub` 는 ASCII 255자 이하다(Google 은 숫자 글자열). 공백 · 제어 문자 없는 출력 가능한 ASCII 로 받는다.
_GOOGLE_SUB = re.compile(r"[!-~]{1,255}")
# 되돌림 출처가 될 수 있는 앱 출처 - `http(s)://<호스트>[:<포트>]` 꼴 하나(경로 · 사용자 정보 · 질의 없음, 소문자). 호스트는 DNS 라벨(IPv4 포함) 또는 대괄호 IPv6 이다.
# 브라우저가 싣는 Origin 의 꼴과 같다 - 설정의 글이 이 꼴이 아니면 어느 브라우저의 Origin 과도 같지 않으므로 고르지 않는다.
_APP_ORIGIN = re.compile(r"(https?)://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*|\[[0-9a-f:.]{2,45}\])(?::([0-9]{1,5}))?")
# 계정 로그인 설정을 손댔는가 - 셋 가운데 하나라도 있으면 상태가 로그인 방식(`sign_in`)을 말한다(D507). 하나도 없는 설치의 상태는 예전 모양 그대로다.
CONFIG_ENVS = (URL_ENV, KEY_ENV, owner_identity.OWNER_EMAIL_ENV)


class Unavailable(Exception):
    """Supabase 에 닿지 못했거나 5xx · 540 이다 - 화면에는 `unavailable`."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Rejected(Exception):
    """교환 · 검증이 거절했다 - 화면에는 `failed`. `code` 는 값이 없는 짧은 이름이다."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Unverified(Exception):
    """Google 이 그 계정의 메일을 확인하지 않았다(`identity_data.email_verified` 가 참이 아니다) - 화면에는 `email_unverified`(D505). 사람 판정에 쓸 메일이 없으니 사람 기록 · 세션을 만들지 않는다."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Config:
    """검증을 마친 설정. publishable 키는 `apikey` 머리로만 나가며 `repr` 에 싣지 않는다."""

    url: str                                   # `https://<project-ref>.supabase.co` 또는 사용자 지정 인증 도메인 - 끝 슬래시 없음
    public_origin: str                         # `https://<pc>.<tailnet>.ts.net` (`ingress.public_origin`) - 기록용. 원격의 되돌림 출처는 `remote_origins` 가 고른다(D507)
    owner_email: str
    key: str = field(repr=False)

    @property
    def issuer(self) -> str:
        return self.url + "/auth/v1"


# ── 설정 ────────────────────────────────────────────────────────────────────────────────────────
def _supabase_url(raw: str) -> str | None:
    """`https://<호스트>` 하나 - 경로 · 질의 · 조각 · 사용자 정보가 없어야 한다. 모양이 아니면 None."""
    try:
        parts = urlsplit(raw.strip())
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if (parts.scheme != "https" or not host or ":" in host or parts.username or parts.password or parts.query or parts.fragment
            or parts.path not in ("", "/")):
        return None
    return f"https://{host}" + (f":{port}" if port else "")


def _service_role(key: str) -> bool:
    """legacy `service_role` JWT 인가 - 서명은 보지 않고 가운데 조각의 `role` 만 본다(이 키는 어디에도 두지 않는다)."""
    parts = key.split(".")
    if len(parts) != 3:
        return False
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, UnicodeError):
        return False
    return isinstance(payload, dict) and payload.get("role") == "service_role"


def load_config() -> tuple[Config | None, list[str]]:
    """환경에서 설정을 읽는다. 모자라거나 틀린 것은 **이름만** 적은 문장 목록으로 돌려준다 - 값은 싣지 않는다. 공개 출처(`NABLA_PUBLIC_ORIGIN`)는 다른 기기의 로그인에만 필요해서 여기서
    요구하지 않는다 - 비었거나 모양이 아니면 `public_origin` 이 빈 글이고 `availability` 가 원격 요청에만 닫는다(D505)."""
    problems: list[str] = []
    url = _supabase_url(os.environ.get(URL_ENV, ""))
    if url is None:
        problems.append(f"{URL_ENV} must be the project address (https://<project-ref>.supabase.co) with no path")
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        problems.append(f"{KEY_ENV} is not set")
    elif not _KEY_SHAPE.fullmatch(key):
        problems.append(f"{KEY_ENV} is not a valid key")
    elif key.startswith("sb_secret_") or _service_role(key):
        problems.append(f"{KEY_ENV} must be the publishable (anon) key, never a secret or service_role key")
    owner = owner_identity.owner_email()
    if not owner:
        problems.append(f"{owner_identity.OWNER_EMAIL_ENV} must be the owner's Google account email")
    if problems:
        return None, problems
    return Config(url=url or "", public_origin=ingress.public_origin(), owner_email=owner, key=key), []


_jwt_warned = False


def _jwt():
    """PyJWT 를 늦게 읽는다 - 없거나 cryptography 가 없으면 None 이고 한 줄만 남긴다(서버는 뜬다)."""
    global _jwt_warned
    try:
        import jwt
        from jwt import algorithms

        if not algorithms.has_crypto:
            raise ImportError("cryptography")
        return jwt
    except ImportError:
        if not _jwt_warned:
            _jwt_warned = True
            _log.warning("Account sign-in is unavailable: install PyJWT with its crypto extra (pip install 'PyJWT[crypto]')")
        return None


PUBLIC_REASON = "Account sign-in is not available on this computer right now"
_UNAVAILABLE = "Account sign-in is unavailable"                       # 설정 이름이 든 까닭의 머리 - 이 PC 앞에서만 보인다(`public_reason`)
_REMOTE_OFF = "Account sign-in from other devices is unavailable"
_remote_warned = False


def configured() -> bool:
    """계정 로그인 설정(`CONFIG_ENVS`)을 하나라도 둔 설치인가 - 상태가 로그인 방식을 말할지를 가른다(D507). 값은 보지 않고 비어 있는지만 본다."""
    return any(os.environ.get(name, "").strip() for name in CONFIG_ENVS)


def availability(store: api_auth.AuthStore, *, where: str | None) -> tuple[Config | None, str]:
    """계정 로그인을 **지금, 이 요청이 온 쪽에서** 시작할 수 있는가 - `(설정, "")` 또는 `(None, 까닭)`. `where` 는 `side(scope)` 다. 까닭은 영어 한 문장이고 환경변수 **이름**만 말한다(값은 싣지 않는다).

    - **이 PC 의 요청**(D507): 설정이 온전하고 PyJWT 가 있고 테넌시를 읽을 수 있고 신뢰한 앱 출처(`local_origins`)가 하나라도 있으면 열린다 - 스위치(`NABLA_ACCOUNT_LOGIN`)와 사람 여럿 모드의
      표지와는 무관하다. owner 는 언제나 이 길로 들어오고, 그 밖의 사람은 owner 가 허락한 계정(초대 · 허용 목록)일 때만이다(`people.admit`).
    - **원격 요청**(다른 기기 - 리스너가 넘긴 요청): 그 위에 스위치가 정확히 `google` 이고 사람 여럿 모드의 표지가 있고 공유 출처(`remote_origins`)가 하나라도 있어야 한다 - 다른 기기를 들이는
      것이 공유 모드다.
    - 어느 쪽도 아닌 요청(루프백이 아닌 상대 · 표식 없는 전달 흔적)은 닫힌다.
    - 사람 파일이 없는 설치(팀 모듈이 빠진 공개판 - `owner_identity.SingleOwner`)는 어느 쪽에서도 닫힌다 - 들일 사람 판정이 없다."""
    if where == REMOTE:
        if not api_auth.account_login_on():
            return None, "Account sign-in is switched off on this computer"
        if not store.team_mode():
            return None, "Account sign-in is starting — shared mode is not on yet"
    elif where != LOCAL:
        return None, "Account sign-in works only from this computer's own address or the shared address"
    if not owner_identity.current().accounts:
        return None, f"{_UNAVAILABLE}: this edition of Nabla does not include it"
    config, problems = load_config()
    if config is None:
        return None, f"{_UNAVAILABLE}: " + "; ".join(problems)
    if _jwt() is None:
        return None, f"{_UNAVAILABLE}: the PyJWT package is not installed"
    try:
        if owner_identity.current().owner() is None:
            return None, f"{_UNAVAILABLE}: this computer's identity file cannot be read"
    except Exception:  # noqa: BLE001 - 읽기 실패도 같은 까닭이다
        return None, f"{_UNAVAILABLE}: this computer's identity file cannot be read"
    if where == REMOTE and not remote_origins():
        _warn_remote_off()
        return None, f"{_REMOTE_OFF}: {ingress.PUBLIC_ORIGIN_ENV} must be the shared address (https://<pc>.<tailnet>.ts.net) or {ingress.ORIGINS_ENV} must list it"
    if where == LOCAL and not local_origins():
        return None, f"{_UNAVAILABLE}: none of the allowed origins is an address of this app (NABLA_ALLOWED_ORIGINS)"
    return config, ""


def _warn_remote_off() -> None:
    """공유 출처가 없어 원격 요청의 로그인이 닫혔다는 것을 프로세스에 한 번만 말한다(이름만, 값 없이) - 이 PC 의 로그인은 열려 있어 주인이 화면에서는 알아채기 어렵다."""
    global _remote_warned
    if not _remote_warned:
        _remote_warned = True
        _log.warning("Account sign-in from other devices is off: %s must be the shared address (https://<pc>.<tailnet>.ts.net) or %s must list it",
                     ingress.PUBLIC_ORIGIN_ENV, ingress.ORIGINS_ENV)


def public_reason(reason: str) -> str:
    """원격에 보이는 까닭 - 설정 이름이 든 문장(`unavailable: …`)은 이 PC 앞에서만 보이고, 원격에는 일반 문장 하나가 나간다. '꺼짐' 같은 이름 없는 까닭은 그대로다."""
    return PUBLIC_REASON if reason.startswith((_UNAVAILABLE, _REMOTE_OFF)) else reason


def valid_code(value: object) -> bool:
    """콜백의 `code` 질의 값이 코드의 모양인가(토큰 문자 1 ~ 512자) - 아니면 교환하지 않는다. 값은 어디에도 싣지 않는다."""
    return isinstance(value, str) and _CODE.fullmatch(value) is not None


# ── 요청이 온 쪽과 되돌림 출처(D505) ──────────────────────────────────────────────────────────────
def side(scope: dict[str, Any]) -> str | None:
    """요청이 온 쪽 - 원격 리스너가 넘긴 요청(`ingress.is_lan`)이면 `REMOTE`, 이 PC 의 루프백에서 온 요청이면 `LOCAL`, 어느 쪽도 아니면 None.
    `LOCAL` 은 원격 신호도 전달 · 신원 흔적(`ingress.forwarded_trace`)도 없고 서버가 본 TCP 상대가 루프백 주소일 때뿐이다 - 이 PC 의 개발 서버 프록시(:5173 → :8000)를 거친 요청도 그렇다.
    Host · Origin 같은 머리로는 정하지 않는다(머리는 누구나 지어 붙인다). 루프백 출처가 루프백에서 온 요청에서만 통하는 것은 이 판정 덕이다."""
    if ingress.is_lan(scope):
        return REMOTE
    if ingress.forwarded_trace(scope):
        return None
    try:
        return LOCAL if ipaddress.ip_address(ingress.peer(scope)).is_loopback else None
    except ValueError:
        return None


def request_origin(scope: dict[str, Any]) -> str | None:
    """요청의 Origin - 정확히 하나일 때만 그 글, 없거나 둘 이상이면 None(중복 Origin 은 앞단과 앱이 서로 다른 값을 고를 수 있는 위조의 흔적이다)."""
    values = [value for name, value in scope.get("headers") or [] if name.lower() == b"origin"]
    return values[0].decode("latin-1") if len(values) == 1 else None


def _app_origin(value: object, *, https_only: bool = False) -> bool:
    """`value` 가 되돌림 출처가 될 수 있는 앱 출처의 꼴인가(`_APP_ORIGIN` - 소문자, 경로 · 사용자 정보 없음, 포트는 1 ~ 65535, 대괄호 안은 IPv6 주소)."""
    match = _APP_ORIGIN.fullmatch(value) if isinstance(value, str) else None
    if match is None or (https_only and match.group(1) != "https"):
        return False
    if match.group(3) is not None and not 0 < int(match.group(3)) < 65536:
        return False
    host = match.group(2)
    if host.startswith("["):
        try:
            ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            return False
    return True


def remote_origins() -> tuple[str, ...]:
    """다른 기기의 로그인이 돌아올 수 있는 공유 출처 - 리스너가 받는 출처(`ingress.lan_origins`: `NABLA_LAN_ORIGINS` 의 https 출처 + `NABLA_PUBLIC_ORIGIN`) 가운데 앱 출처 꼴인 것, 이름 순서로(D507).
    원격 요청의 Origin 은 리스너 모양 검사(`ingress.refusal`)가 이미 이 목록과 맞췄다 - 이것이 신뢰한 프록시 길이다. 요청마다 읽는다."""
    return tuple(sorted(value for value in ingress.lan_origins() if _app_origin(value, https_only=True)))


def local_origins() -> tuple[str, ...]:
    """이 PC 에서 계정 로그인을 시작할 수 있는 신뢰한 앱 출처(D507) - BrowserGuard 의 허용 출처(`http_guard.ALLOWED_ORIGINS`: 기본 dev 출처 `http://localhost:5173` · `http://127.0.0.1:5173`,
    데스크톱 셸이 올린 백엔드 자기 출처, 주인이 `NABLA_ALLOWED_ORIGINS` 에 적은 출처 - 이 PC 의 역방향 프록시가 내는 이름도) 가운데 앱 출처 꼴인 것, 설정의 순서대로. 공유 출처(`remote_origins`)는 뺀다 -
    그 출처는 리스너가 내는 화면이라 그 요청은 원격으로 오고, 이 PC 의 요청이 그 Origin 을 싣는 것은 위조이거나 길을 잘못 탄 것이다. 허용 출처 밖의 Origin 은 BrowserGuard 가 먼저 거절하므로
    두 목록이 갈라지지 않는다 - 그래서 BrowserGuard 처럼 글자 그대로 본다(공백 · 대문자가 섞인 항목은 어느 브라우저의 Origin 과도 같지 않다). 요청마다 읽는다(시험 · 운영이 목록을 바꿀 수 있다)."""
    shared = set(ingress.lan_origins())
    found: list[str] = []
    for value in http_guard.ALLOWED_ORIGINS:
        if _app_origin(value) and value not in shared and value not in found:
            found.append(value)
    return tuple(found)


def return_origin(config: Config, where: str | None, origin: str | None) -> str | None:
    """흐름의 되돌림 출처 - 설정이 정한 출처 가운데 요청의 Origin 과 **글자 그대로 같은** 것, 없으면 None. 원격 요청은 `remote_origins()` 의 하나, 이 PC 의 요청은 `local_origins()` 의 하나다 -
    두 목록은 겹치지 않는다. 돌려주는 값은 설정의 글자이고 요청의 글자를 되비추지 않는다(Origin 없음 · 중복 Origin 은 `request_origin` 이 이미 None 으로 만든다)."""
    if not origin:
        return None
    if where == REMOTE:
        return next((allowed for allowed in remote_origins() if allowed == origin), None)
    if where == LOCAL:
        return next((allowed for allowed in local_origins() if allowed == origin), None)
    return None


def local_origin_refused() -> str:
    """이 PC 의 요청이 이 PC 의 출처가 아닌 곳에서 시작됐을 때의 400 문장 - 설정된 이 PC 의 출처 하나를 예로 든다(요청의 값은 싣지 않는다)."""
    found = local_origins()
    return f"Open Nabla at {found[0]} to sign in with Google" if found else "Open Nabla at this computer's own address to sign in with Google"


def callback_url(origin: str) -> str:
    """되돌림 주소 - `return_origin` 이 고른 설정의 출처 + 고정된 콜백 경로."""
    return origin + CALLBACK_PATH


def pkce_challenge(verifier: str) -> str:
    """S256 도전 - `base64url(sha256(verifier))`, 패딩 없음."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


# ── 흐름(메모리) ─────────────────────────────────────────────────────────────────────────────────
@dataclass
class Handoff:
    """넘겨받기 흐름(D506)의 결과 - 시스템 브라우저의 콜백이 교환 · 검증 · 사람 판정까지 하고 여기에 둔다. 세션은 창이 가져갈 때(`claim_handoff`) 그 창에 낸다.
    `person` 은 `people.admit` 의 결과(세션을 낼 사람), `error` 는 화면 코드(`ERRORS`)다. 값은 `repr` 에 싣지 않는다."""

    person: dict[str, Any] | None = field(default=None, repr=False)
    error: str = ""
    supabase_logout: bool = False


@dataclass
class Flow:
    verifier: str = field(repr=False)
    created: float
    remote: bool
    invite_hash: str | None = field(default=None, repr=False)
    origin: str = ""                                          # 넘겨받기 흐름을 시작한 출처(설정의 글자) - 가져가는 요청의 Origin 이 정확히 이것이어야 한다
    nonce: str = field(default="", repr=False)                # 넘겨받기 흐름의 일회용 값의 sha256 - 값 자체는 창의 문서만 쥔다
    result: Handoff | None = field(default=None, repr=False)  # 콜백이 끝낸 결과 - 창이 가져가기 전까지
    finished: float = 0.0


class Flows:
    """진행 중인 로그인 흐름 - 해시(sha256(흐름 id))로 찾는다. 10분 · 종류마다 프로세스당 64개 · 한 번만 쓴다. 디스크에 쓰지 않는다.

    보통 흐름(`start` · `take`)은 콜백에 실린 흐름 쿠키로 찾는다. 넘겨받기 흐름(`start_handoff`, D506)은 따로 둔다: 콜백(시스템 브라우저)은 공개 표지(`take_ref` - 한 번만)로 찾고,
    결과(`finish`)는 창이 넘겨받기 쿠키 + 일회용 값 + 시작 출처로 가져간다(`claim` - 한 번만, 끝난 뒤 2분 안). 두 종류는 서로의 문으로 꺼내지지 않는다."""

    def __init__(self, ttl: float = FLOW_TTL, cap: int = MAX_FLOWS, handoff_ttl: float = HANDOFF_TTL):
        self.ttl, self.cap, self.handoff_ttl = ttl, cap, handoff_ttl
        self._lock = threading.Lock()
        self._items: OrderedDict[str, Flow] = OrderedDict()
        self._handoffs: OrderedDict[str, Flow] = OrderedDict()     # 넘겨받기 흐름 - 넘겨받기 쿠키(흐름 id)의 해시로 찾는다
        self._refs: dict[str, str] = {}                            # 공개 표지의 해시 -> 넘겨받기 흐름의 열쇠. 콜백이 한 번 쓰면 지운다

    @staticmethod
    def _key(flow_id: str) -> str:
        return hashlib.sha256(flow_id.encode("ascii")).hexdigest()

    def _stale(self, flow: Flow, now: float) -> bool:
        """끝난 넘겨받기는 끝난 때부터 2분, 그 밖은 만든 때부터 10분."""
        return now - flow.finished > self.handoff_ttl if flow.result is not None else now - flow.created > self.ttl

    def _drop(self, key: str) -> None:
        self._handoffs.pop(key, None)
        for ref in [r for r, owner in self._refs.items() if owner == key]:
            del self._refs[ref]

    def _purge(self, now: float) -> None:
        for key in [k for k, flow in self._items.items() if now - flow.created > self.ttl]:
            del self._items[key]
        for key in [k for k, flow in self._handoffs.items() if self._stale(flow, now)]:
            self._drop(key)

    def start(self, *, remote: bool, invite_hash: str | None = None) -> tuple[str, str]:
        """새 흐름 - `(흐름 id, S256 도전)`. 흐름 id 는 쿠키로만 나가고 검증자는 서버를 떠나지 않는다."""
        flow_id, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            self._purge(now)
            self._items[self._key(flow_id)] = Flow(verifier=verifier, created=now, remote=remote, invite_hash=invite_hash)
            while len(self._items) > self.cap:
                self._items.popitem(last=False)
        return flow_id, pkce_challenge(verifier)

    def take(self, flow_id: str | None) -> Flow | None:
        """흐름을 **꺼내며 지운다**(한 번만). 없거나 모양이 아니거나 10분을 넘겼으면 None - 넘긴 것도 이미 지워졌다."""
        if not flow_id or not _FLOW_ID.fullmatch(flow_id):
            return None
        with self._lock:
            flow = self._items.pop(self._key(flow_id), None)
        return flow if flow is not None and time.time() - flow.created <= self.ttl else None

    def start_handoff(self, *, origin: str, invite_hash: str | None = None) -> tuple[str, str, str, str]:
        """넘겨받기 흐름(D506) - `(흐름 id, S256 도전, 공개 표지, 일회용 값)`. 흐름 id 는 창의 넘겨받기 쿠키로만, 일회용 값은 창의 문서에만 가고, 공개 표지만 되돌림 주소에 실려
        시스템 브라우저로 간다(그것만으로는 아무것도 가져가지 못한다). 검증자는 서버를 떠나지 않는다. 넘겨받기는 이 PC 의 흐름이다(`remote` 는 거짓)."""
        flow_id, verifier, ref, nonce = (secrets.token_urlsafe(32) for _ in range(4))
        now = time.time()
        key = self._key(flow_id)
        with self._lock:
            self._purge(now)
            self._handoffs[key] = Flow(verifier=verifier, created=now, remote=False, invite_hash=invite_hash, origin=origin, nonce=self._key(nonce))
            self._refs[self._key(ref)] = key
            while len(self._handoffs) > self.cap:
                self._drop(next(iter(self._handoffs)))
        return flow_id, pkce_challenge(verifier), ref, nonce

    def take_ref(self, ref: str | None) -> tuple[str, Flow] | None:
        """콜백(시스템 브라우저)이 들고 온 공개 표지로 넘겨받기 흐름을 찾는다 - `(흐름의 열쇠, 흐름)`. 표지는 **한 번만** 쓰인다(꺼내며 지운다). 없거나 모양이 아니거나 10분을 넘겼거나
        이미 끝난 흐름이면 None."""
        if not ref or not _FLOW_ID.fullmatch(ref):
            return None
        now = time.time()
        with self._lock:
            key = self._refs.pop(self._key(ref), None)
            flow = self._handoffs.get(key) if key is not None else None
            if flow is None or flow.result is not None or self._stale(flow, now):
                return None
            return key, flow

    def finish(self, key: str, result: Handoff) -> None:
        """콜백이 끝낸 결과를 창이 가져가도록 둔다 - 그사이 흐름이 밀려났거나 이미 끝났으면 아무것도 하지 않는다."""
        with self._lock:
            flow = self._handoffs.get(key)
            if flow is not None and flow.result is None:
                flow.result, flow.finished = result, time.time()

    def claim(self, flow_id: object, nonce: object, origin: str | None) -> tuple[str, Flow | None]:
        """창이 묻는다 - 넘겨받기 쿠키(흐름 id) · 일회용 값 · 시작 출처가 다 맞아야 한다. `("pending", None)` · `("done", 흐름)`(꺼내며 지운다 - 한 번만) ·
        `("missing", None)`(없음 · 값이나 출처가 다름 · 시간이 지남). 값이나 출처가 다른 물음은 흐름을 지우지 않는다 - 그 창의 다음 물음을 막지 않는다."""
        # 흐름 id 도 글인지 먼저 본다 - 창의 JSON 몸에서 오면 수 · 목록일 수 있고, 정규식은 글이 아닌 값에 TypeError 를 던진다(R4)
        if (not isinstance(flow_id, str) or not _FLOW_ID.fullmatch(flow_id) or not isinstance(nonce, str) or not _FLOW_ID.fullmatch(nonce)
                or not isinstance(origin, str) or not origin):
            return "missing", None
        now = time.time()
        key = self._key(flow_id)
        with self._lock:
            flow = self._handoffs.get(key)
            # 출처는 비밀이 아니라 그냥 비교한다(`compare_digest` 는 ASCII 밖의 글을 받지 않는다). 일회용 값은 해시끼리 시간 일정하게 비교한다
            if flow is None or flow.origin != origin or not hmac.compare_digest(flow.nonce, self._key(nonce)):
                return "missing", None
            if self._stale(flow, now):
                self._drop(key)
                return "missing", None
            if flow.result is None:
                return "pending", None
            self._drop(key)
            return "done", flow

    def __len__(self) -> int:
        with self._lock:
            return len(self._items) + len(self._handoffs)


# ── 신원 ─────────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Identity:
    """검증을 마친 신원(D486). 사람을 알아보는 값은 `google_sub`(Google 계정 고유 번호) 하나다. `iss` · `supabase_user_id`(정규형 UUID)는 기록용이고, `email`(접힌 값)은 바인딩이 없는 초대 · owner 를
    처음 한 번 찾을 때만 쓰며, `name` 과 `picture`(Google 사진 주소, 없으면 빈 글, D537)는 표시용이다. 값은 로그 · 오류 문장에 새지 않게 `repr` 에서 뺀다."""

    iss: str
    google_sub: str = field(repr=False)
    supabase_user_id: str = field(repr=False)
    email: str = field(repr=False)
    name: str = field(repr=False, default="")
    picture: str = field(repr=False, default="")


def _google_sub(identity: dict[str, Any]) -> str | None:
    """Google identity 가 싣는 Google 계정 고유 번호(D486). `identity_data.sub` 가 정본이고 identity 의 `id`(공급자 쪽 사용자 번호)는 같은 값이어야 한다 - 하나만 있으면 그것을 쓰고, 둘이 다르거나
    글이 아니거나 OIDC `sub` 의 모양(출력 가능한 ASCII 255자 이하)이 아니면 None(모르는 계정으로 닫는다). 이 칸들은 공급자가 채운다 - 사용자가 고치는 `user_metadata` 가 아니다."""
    data = identity.get("identity_data")
    found: list[str] = []
    for value in (data.get("sub") if isinstance(data, dict) else None, identity.get("id")):
        if value is None or value == "":
            continue
        if not isinstance(value, str):
            return None
        found.append(value)
    if not found or any(value != found[0] for value in found):
        return None
    return found[0] if _GOOGLE_SUB.fullmatch(found[0]) else None


def _client(timeout: float) -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(timeout), transport=_transport, follow_redirects=False)


def _json_object(response: httpx.Response) -> dict[str, Any]:
    """200 응답의 본문 - 크기 한도 안의 JSON 객체여야 한다."""
    if len(response.content) > BODY_LIMIT:
        raise Rejected("response_too_large")
    try:
        body = response.json()
    except ValueError:
        raise Rejected("response_not_json") from None
    if not isinstance(body, dict):
        raise Rejected("response_not_object")
    return body


class Service:
    """한 서버(`AuthStore`)의 로그인 서비스 - 흐름과 JWKS 캐시를 쥔다. 시험마다 새 앱이 새 서비스를 받는다."""

    def __init__(self) -> None:
        self.flows = Flows()
        self._jwks_lock = threading.Lock()
        self._keys: dict[str, tuple[str, Any]] = {}      # kid -> (알고리즘, 공개 키 객체)
        self._fetched = 0.0                              # 마지막으로 JWKS 를 **받은** 때
        self._refetch = 0.0                              # 모르는 kid 때문에 다시 받은 마지막 때(60초에 한 번까지)
        self._ready_lock = threading.Lock()
        self._ready = (float("-inf"), False)             # (잰 때 `time.monotonic`, 인증이 답했는가)

    # ── 준비 ────────────────────────────────────────────────────────────────────────────────────
    def ready(self, config: Config) -> bool:
        """Supabase 의 인증이 지금 답하는가 - 브라우저를 `/auth/v1/authorize` 로 보내기 전에 묻는다(D738). 쉬던 프로젝트는 깨어나는 동안 그 주소에서 Cloudflare 의 5xx 화면만
        내고(2026-12-12 에 526), 프로젝트를 깨우는 것은 그리로 간 요청이다 - 이 물음이 그 요청이 된다고 본다. 아니라고 답하는 것은 5xx 와 연결 실패뿐이다: 그 밖의 답은 인증이 서 있다는
        뜻이고 로그인의 판정은 교환과 검증이 한다. 결과는 잠깐 다시 쓰고(`READY_TTL` · `NOT_READY_TTL`) 한 번에 하나만 묻는다. 다른 요청이 묻는 중이면 그 답을 기다리지 않고 아니라고
        답한다 - 답이 늦는 Supabase 뒤에 요청이 줄 서지 않는다."""
        known = self._known_ready()
        if known is not None:
            return known
        if not self._ready_lock.acquire(blocking=False):
            return False
        try:
            known = self._known_ready()
            if known is not None:
                return known
            try:
                with _client(READY_TIMEOUT) as client:
                    response = client.get(f"{config.url}/auth/v1/health", headers={"apikey": config.key, "Accept": "application/json"})
                reason = f"health_{response.status_code}" if response.status_code >= 500 else ""
            except (httpx.HTTPError, OSError):
                reason = "health_unreachable"
            if reason:
                _log.warning("Supabase Auth is not answering yet (%s)", reason)
            self._ready = (time.monotonic(), not reason)
            return not reason
        finally:
            self._ready_lock.release()

    def _known_ready(self) -> bool | None:
        """아직 다시 쓸 수 있는 지난 답 - 없으면 None."""
        checked, ready = self._ready
        return ready if time.monotonic() - checked < (READY_TTL if ready else NOT_READY_TTL) else None

    # ── 시작 ────────────────────────────────────────────────────────────────────────────────────
    def start(self, config: Config, *, remote: bool, origin: str, invite_hash: str | None = None) -> tuple[str, str]:
        """`(흐름 id, Supabase authorize 주소)`. 주소에는 PKCE 도전과 `return_origin` 이 설정에서 고른 되돌림 주소만 든다. 초대 링크로 시작하면 흐름이 그 토큰의 해시만 쥔다."""
        flow_id, challenge = self.flows.start(remote=remote, invite_hash=invite_hash)
        query = urlencode([("provider", "google"), ("redirect_to", callback_url(origin)),
                           ("code_challenge", challenge), ("code_challenge_method", "s256")])
        return flow_id, f"{config.url}/auth/v1/authorize?{query}"

    def start_handoff(self, config: Config, *, origin: str, invite_hash: str | None = None) -> tuple[str, str, str]:
        """넘겨받기 흐름(D506) - `(흐름 id, 일회용 값, Supabase authorize 주소)`. 되돌림 주소는 창의 출처의 콜백에 `?handoff=<공개 표지>` 하나를 더한 것이다 - Supabase 는 돌아올 때 그 질의를
        지키고 `code` 를 더한다(`prepPKCERedirectURL`). 주소의 모양은 셸의 허용 목록(`desktop/src/signin.js` 의 `signInTarget`)이 받는 꼴과 같다."""
        flow_id, challenge, ref, nonce = self.flows.start_handoff(origin=origin, invite_hash=invite_hash)
        redirect = callback_url(origin) + "?" + urlencode([(HANDOFF_PARAM, ref)])
        query = urlencode([("provider", "google"), ("redirect_to", redirect), ("code_challenge", challenge), ("code_challenge_method", "s256")])
        return flow_id, nonce, f"{config.url}/auth/v1/authorize?{query}"

    # ── 교환 ────────────────────────────────────────────────────────────────────────────────────
    def exchange(self, config: Config, code: str, verifier: str) -> dict[str, Any]:
        """코드를 검증자와 바꾼다 - 연결 실패 · 5xx · 540 은 `Unavailable`, 그 밖의 거절은 `Rejected`. 재시도하지 않는다."""
        try:
            with _client(EXCHANGE_TIMEOUT) as client:
                response = client.post(f"{config.url}/auth/v1/token", params={"grant_type": "pkce"},
                                       headers={"apikey": config.key, "Accept": "application/json"},
                                       json={"auth_code": code, "code_verifier": verifier})
        except (httpx.HTTPError, OSError):
            raise Unavailable("exchange_unreachable") from None
        if response.status_code >= 500:
            raise Unavailable(f"exchange_{response.status_code}")
        if response.status_code != 200:
            raise Rejected(f"exchange_{response.status_code}")
        body = _json_object(response)
        if not isinstance(body.get("access_token"), str) or not body["access_token"] or not isinstance(body.get("user"), dict):
            raise Rejected("exchange_shape")
        return body

    # ── JWKS ────────────────────────────────────────────────────────────────────────────────────
    def _fetch_keys(self, config: Config) -> None:
        """JWKS 를 받아 쓸 수 있는 키(EC P-256 → ES256, RSA → RS256)만 캐시에 올린다. 실패하면 `Unavailable` 이고 앞 캐시는 그대로다."""
        jwt = _jwt()
        try:
            with _client(EXCHANGE_TIMEOUT) as client:
                response = client.get(f"{config.url}/auth/v1/.well-known/jwks.json", headers={"apikey": config.key, "Accept": "application/json"})
        except (httpx.HTTPError, OSError):
            raise Unavailable("jwks_unreachable") from None
        if response.status_code != 200:
            raise Unavailable(f"jwks_{response.status_code}")
        try:
            listed = _json_object(response).get("keys")
        except Rejected:
            raise Unavailable("jwks_unreadable") from None
        if not isinstance(listed, list) or len(listed) > 32:
            raise Unavailable("jwks_shape")
        usable: dict[str, tuple[str, Any]] = {}
        for jwk in listed:
            if not isinstance(jwk, dict) or not isinstance(jwk.get("kid"), str) or jwk.get("use") not in (None, "sig"):
                continue
            algorithm = _ALG_FOR_KTY.get(jwk.get("kty"))
            if algorithm is None or (algorithm == "ES256" and jwk.get("crv") != "P-256") or jwk.get("alg") not in (None, algorithm):
                continue
            try:
                usable[jwk["kid"]] = (algorithm, jwt.PyJWK.from_dict(jwk, algorithm=algorithm).key)
            except Exception:  # noqa: BLE001 - 읽을 수 없는 키 하나가 나머지를 막지 않는다
                continue
        self._keys, self._fetched = usable, time.time()

    def _key_for(self, config: Config, kid: str) -> tuple[str, Any]:
        """토큰 머리의 `kid` 에 맞는 `(알고리즘, 키)`. 캐시는 10분이고, 모르는 `kid` 는 한 번 다시 받는다(60초에 한 번까지)."""
        with self._jwks_lock:
            now = time.time()
            stale = now - self._fetched >= JWKS_TTL
            if kid in self._keys and not stale:
                return self._keys[kid]
            if stale:
                self._fetch_keys(config)
            elif now - self._refetch >= JWKS_REFETCH_GAP:
                self._refetch = now
                self._fetch_keys(config)
            if kid not in self._keys:
                raise Rejected("unknown_kid")
            return self._keys[kid]

    # ── 검증 ────────────────────────────────────────────────────────────────────────────────────
    def verify(self, config: Config, token_response: dict[str, Any]) -> Identity:
        """접근 토큰을 JWKS 로 검증하고 응답의 `user` 와 교차 확인한다. 하나라도 어긋나면 `Rejected`(`Unavailable` 은 JWKS 를 못 받았을 때). 값은 예외에 싣지 않는다."""
        jwt = _jwt()
        if jwt is None:
            raise Unavailable("jwt_missing")
        token, user = token_response["access_token"], token_response["user"]
        if len(token) > 8192:
            raise Rejected("token_size")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise Rejected("token_header") from None
        algorithm, kid = header.get("alg"), header.get("kid")
        if algorithm not in ("ES256", "RS256") or not isinstance(kid, str) or not kid:
            raise Rejected("token_alg")                      # none · HS* · 모르는 알고리즘 · kid 없음
        key_algorithm, key = self._key_for(config, kid)
        if algorithm != key_algorithm:
            raise Rejected("token_alg_mismatch")
        try:
            claims = jwt.decode(token, key, algorithms=[key_algorithm], audience="authenticated", issuer=config.issuer, leeway=LEEWAY,
                                options={"require": ["exp", "iat", "iss", "aud", "sub"]})
        except jwt.PyJWTError as exc:
            raise Rejected(f"claims_{type(exc).__name__}") from None
        sub = claims.get("sub")
        try:
            canonical = str(uuid.UUID(sub)) if isinstance(sub, str) else ""
        except ValueError:
            canonical = ""
        if not canonical or canonical != sub.lower():
            raise Rejected("claims_sub")
        if claims.get("role") != "authenticated" or claims.get("is_anonymous") not in (None, False):
            raise Rejected("claims_role")
        amr = claims.get("amr")
        if not isinstance(amr, list) or not any(isinstance(item, dict) and item.get("method") == "oauth" for item in amr):
            raise Rejected("claims_amr")
        claimed = claims.get("email")
        address = user.get("email")
        if not isinstance(claimed, str) or not isinstance(address, str) or not claimed.strip() or claimed.strip().lower() != address.strip().lower():
            raise Rejected("user_email")
        if str(user.get("id") or "").lower() != canonical or user.get("is_anonymous") not in (None, False):
            raise Rejected("user_mismatch")
        identities = user.get("identities")
        google = [item for item in identities if isinstance(item, dict) and item.get("provider") == "google"] if isinstance(identities, list) else []
        if len(google) != 1:
            raise Rejected("user_identity")                  # Google identity 가 없거나 둘 이상 - 어느 계정인지 알 수 없다
        google_sub = _google_sub(google[0])
        if google_sub is None:
            raise Rejected("user_google_sub")                # Google `sub` 가 없거나 서로 어긋나거나 모양이 아니다
        # 사람 판정에 쓰는 메일은 Google 이 확인한 메일 하나다(D505). Supabase 의 대표 메일(`user.email`)은 관리 API · 메일 바꾸기로 바뀔 수 있고 `email_confirmed_at` 은 프로젝트 설정에 따라
        # Google 의 확인 없이도 찍힌다 - Google identity 의 `identity_data`(로그인마다 Supabase 가 공급자의 답으로 다시 쓰는 칸)만 믿는다.
        data = google[0].get("identity_data")
        stated = owner_identity.normalize_email(data.get("email")) if isinstance(data, dict) else None
        if stated is None:
            raise Rejected("user_google_email")              # Google 이 메일을 싣지 않았거나 메일의 모양이 아니다 - 맞춰 볼 메일이 없다
        if data.get("email_verified") is not True:
            raise Unverified("email_unverified")             # 확인되지 않은 메일(`false` · 칸 없음 · 글자 "true" 따위)
        metadata = user.get("user_metadata")
        shown = ""
        if isinstance(metadata, dict):               # 표시 이름만 - 어떤 판정에도 쓰지 않는다
            shown = owner_identity.clean_name(metadata.get("full_name") or metadata.get("name"))
        # 사진은 공급자가 채우는 칸에서만(D537) - 사용자가 고치는 `user_metadata` 의 주소는 읽지 않는다
        picture = owner_identity.clean_picture(data.get("picture")) or owner_identity.clean_picture(data.get("avatar_url"))
        return Identity(iss=config.issuer, google_sub=google_sub, supabase_user_id=canonical, email=stated, name=shown, picture=picture)

    # ── Supabase 쪽 세션 끊기 ────────────────────────────────────────────────────────────────────
    def supabase_logout(self, config: Config, access_token: str) -> bool:
        """`/auth/v1/logout?scope=local` 을 한 번 부른다(Q7) - 실패해도 로그인에는 영향이 없고 결과만 돌려준다. 그래서 Supabase 의 갱신 토큰이 어디에도 살아 있지 않다."""
        try:
            with _client(LOGOUT_TIMEOUT) as client:
                response = client.post(f"{config.url}/auth/v1/logout", params={"scope": "local"},
                                       headers={"apikey": config.key, "Authorization": f"Bearer {access_token}"})
        except (httpx.HTTPError, OSError):
            return False
        return 200 <= response.status_code < 300


#: 접근 기록에서 질의를 가리는 경로 - 계정 로그인(D482)과 Apps 의 앱 로그인(`http_guard.SIGN_IN_CALLBACK`)의 콜백은 질의에 한 번 쓰는 코드와 `state` 가, 원격 MCP 의
#: 공개 동의 화면(D553)의 콜백 · 화면 · 요청은 코드와 동의 요청의 표가 든다
QUIET_CALLBACKS = (CALLBACK_PATH, http_guard.SIGN_IN_CALLBACK, "/api/mcp-oauth/public/consent-callback", "/api/mcp-oauth/public/consent",
                   "/api/mcp-oauth/public/consent-request",
                   "/api/mcp-oauth/public/consent-start",     # 시작점도 표를 싣고, 기다리는 화면(D738)이 그 요청을 몇 초마다 되풀이한다
                   http_guard.PLAN_SIGN_IN_CALLBACK)          # Nabla 계정 로그인(D664)의 콜백 - 질의에 한 번 쓰는 코드와 공개 표지가 든다


#: 사람이나 에이전트가 친 찾는 말이 드는 질의 칸 - 원격 MCP 서버에서는 기억 검색(`/api/memory/search?q=`)의 말이 그 서버의 기록에 남게 되므로 값을 가린다
_SEARCH_WORDS = re.compile(r"([?&](?:q|filter)=)[^&#\s]+")


#: 본인의 다른 컴퓨터에 묻는 길(D883)에서 첫 조각 뒤의 것 - 그 컴퓨터의 루틴 · 팀 · 대화 · 카드의 id 라 이 컴퓨터의 기록에 남기지 않는다
_OTHER_COMPUTER = re.compile(r"^(/api/computers/[^/?]+/api/[^/?]+)[/?].*", re.DOTALL)


class AccessLogFilter(logging.Filter):
    """uvicorn 의 접근 기록은 요청 줄(경로 + 질의)을 그대로 찍는다 - 콜백의 질의에는 **한 번 쓰는 코드**가 든다. 검증자 없이는 바꿀 수 없고 5분이면 죽는 코드지만 "코드는 어디에도 싣지 않는다" 를
    지키려고 콜백 경로(`QUIET_CALLBACKS`)의 질의를 통째로 가리고, 경로에 상관없이 찾는 말(`_SEARCH_WORDS`)과 초대 토큰 원문, 다른 컴퓨터에 물은 것(`_OTHER_COMPUTER`)도 가린다. uvicorn 의 기록 인자는 `(상대, 메서드, 경로+질의, HTTP 판, 상태)` 다."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            for path in QUIET_CALLBACKS:
                if args[2].startswith(path + "?"):
                    record.args = (*args[:2], path + "?<redacted>", *args[3:])
                    break
            else:
                record.args = (*args[:2], _OTHER_COMPUTER.sub(r"\1/<redacted>", _SEARCH_WORDS.sub(r"\1<redacted>", args[2])), *args[3:])
        # 조각은 HTTP 로 오지 않지만 잘못 붙인 질의/경로도 접근 기록에 원문을 남기지 않는다.
        if isinstance(record.msg, str):
            record.msg = invite_links.TOKEN.sub("<redacted>", record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(invite_links.TOKEN.sub("<redacted>", arg) if isinstance(arg, str) else arg for arg in record.args)
        return True


def install_access_log_filter() -> None:
    """앱을 만들 때 한 번 건다 - 이미 걸려 있으면 더하지 않는다."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(existing, AccessLogFilter) for existing in access.filters):
        access.addFilter(AccessLogFilter())


_SERVICES_LOCK = threading.Lock()


def service_for(store: api_auth.AuthStore) -> Service:
    """서버(`AuthStore`)마다 서비스 하나 - 흐름과 JWKS 캐시는 그 서버의 것이다."""
    with _SERVICES_LOCK:
        service = getattr(store, "_account_service", None)
        if service is None:
            service = store._account_service = Service()
        return service


# ── 로그인 마무리 ────────────────────────────────────────────────────────────────────────────────
@dataclass
class Outcome:
    """콜백의 결과. 성공이면 `cookie`(세션 쿠키 값)와 `expires`(만료 시각, epoch 초)가 있고, 아니면 `error`(화면 코드 `ERRORS` 중 하나)와 감사에 남긴 `reason` 이 있다.
    `owner` 는 낸 세션이 이 PC 의 owner 브라우저 세션인가다(D507) - 아니면 계정 세션이다."""

    error: str = ""
    reason: str = ""
    cookie: str = ""
    expires: float = 0.0
    user_id: str = ""
    tailnet: str | None = None
    owner: bool = False
    project_scope: dict[str, str | None] | None = None


def tailnet_signal(scope: dict[str, Any], email: str) -> str:
    """리스너가 옮겨 실은 `Tailscale-User-Login` 과 Google 메일의 대조 - `match` · `differs` · `absent`. **기록만 한다** - 인증 · 거절 · 역할에 쓰지 않는다."""
    login = ingress.advisory_login(scope)
    if login is None:
        return "absent"
    return "match" if login.strip().lower() == email.strip().lower() else "differs"


def complete(store: api_auth.AuthStore, config: Config, flow: Flow, code: str | None, scope: dict[str, Any], label: str) -> Outcome:
    """흐름을 쓴 콜백을 마무리한다: 교환 → 검증 → 사람 판정 → 세션. 어느 단계든 실패하면 세션 · 사람 기록 없이 `Outcome(error=…)` 이다.
    교환이 성공했으면 결과와 무관하게 Supabase 쪽 세션을 끊는다(접근 토큰이 있는 한, 실패해도 결과는 그대로) - 토큰은 이 함수를 벗어나지 않는다."""
    service = service_for(store)
    if not code:
        # Supabase 가 `error=…` 로 돌려보냈거나 코드가 없다 - 흐름은 이미 썼다. 교환할 것이 없다.
        return _refused(store, "failed", "callback_error", flow.remote)
    try:
        tokens = service.exchange(config, code, flow.verifier)
    except Unavailable as exc:
        return _refused(store, "unavailable", exc.code, flow.remote)
    except Rejected as exc:
        return _refused(store, "failed", exc.code, flow.remote)
    try:
        outcome = _admit(store, service, config, flow, tokens, scope, label)
    finally:
        closed = service.supabase_logout(config, tokens["access_token"])
    if not outcome.error:
        audit.record("login", "Account session opened", actor=audit.member_actor(outcome.user_id), data_root=store.root,
                     detail={"via": "google", "remote": flow.remote, "tailnet": outcome.tailnet, "supabase_logout": "ok" if closed else "failed",
                             "session": "owner" if outcome.owner else "account"})
    return outcome


def _admit(store: api_auth.AuthStore, service: Service, config: Config, flow: Flow, tokens: dict[str, Any],
           scope: dict[str, Any], label: str) -> Outcome:
    """토큰 검증 → 사람 판정 → 세션 발급. 거절은 `_refused`(감사에 까닭만)로 돌아간다."""
    person, tailnet, refused = _judge(store, service, config, flow.remote, tokens, scope, invite_hash=flow.invite_hash)
    if refused is not None:
        return refused
    # 다른 기기의 owner 가 전권 세션을 받는 길은 tailnet 리스너 하나다(D510) - 콜백이 지난 리스너를 설정과 표식으로 잰다(보조 로그인 머리는 보지 않는다)
    return _issue(store, person, remote=flow.remote, tailnet=tailnet, label=label,
                  tailnet_listener=flow.remote and ingress.via_tailnet_listener(scope))


def _judge(store: api_auth.AuthStore, service: Service, config: Config, remote: bool, tokens: dict[str, Any],
           scope: dict[str, Any], *, invite_hash: str | None = None) -> tuple[dict[str, Any] | None, str | None, Outcome | None]:
    """토큰 검증 → 사람 판정까지(세션은 내지 않는다). 들어오면 `(사람, tailnet 대조, None)`, 아니면 `(None, None, 거절)` 이다. 사람 파일을 바꿨으면(들어옴 · 다시 묶임) 감사가 말한다.
    `invite_hash` 는 흐름이 쥔 초대 링크 토큰의 해시다 - 있으면 사람 판정이 그 링크로만 들인다(`people.admit`)."""
    try:
        identity = service.verify(config, tokens)
    except Unavailable as exc:
        return None, None, _refused(store, "unavailable", exc.code, remote)
    except Unverified as exc:
        return None, None, _refused(store, "email_unverified", exc.code, remote)
    except Rejected as exc:
        return None, None, _refused(store, "failed", exc.code, remote)
    tailnet = tailnet_signal(scope, identity.email) if remote else None
    try:
        owner = owner_identity.current().owner()
    except Exception:  # noqa: BLE001 - 테넌시를 못 읽으면 계정 로그인은 닫힌다
        owner = None
    if owner is None:
        return None, None, _refused(store, "unavailable", "identity_unreadable", remote)
    try:
        # Pro · Free 1좌석 문(D548 · D702) - 사람 파일 잠금을 얻은 직후의 활성 인원 · 시각으로 플랜과 좌석 한도를 다시 잰다.
        # Pro 만료 · 로그아웃과 로그인이 겹쳐도 이전 Pro 한도로 활성화하지 못한다. 링크 · 초대 · 허용 목록 · 데스크톱 창의 넘겨받기가 모두 이 한 줄을 지난다.
        provider = owner_identity.current()

        def current_allowance(active_seats: int, stamp: float) -> owner_identity.MemberAllowance:
            try:
                return provider.member_allowance(store.root, active_seats=active_seats, now=stamp)
            except TypeError:
                return provider.member_allowance(store.root)

        person = store.people().admit(iss=identity.iss, google_sub=identity.google_sub, supabase_user_id=identity.supabase_user_id,
                                      email=identity.email, name=identity.name, owner=owner, tailnet=tailnet, invite_hash=invite_hash,
                                      allowance=current_allowance)
    except owner_identity.Refused as exc:
        return None, None, _refused(store, exc.code, exc.reason, remote)
    except (owner_identity.PeopleError, OSError) as exc:
        return None, None, _refused(store, "unavailable", f"people_{getattr(exc, 'status', type(exc).__name__)}", remote)
    if person["rebound"]:
        # 같은 Google 계정이 다른 발급자 · Supabase 사용자로 돌아왔다(프로젝트를 옮겼거나 사용자를 다시 만들었다) - 바인딩의 기록 칸을 고쳤다. 감사에는 바뀐 칸의 이름만 싣는다(D486).
        audit.record("member_rebound", "Sign-in moved to a new Supabase identity of the same Google account", actor=audit.member_actor(person["id"]),
                     data_root=store.root, detail={"changed": person["rebound"]})
    if person["joined"]:
        # 사람 파일이 바뀐 것을 감사가 말하게 한다 - 세션 발급이 실패해도 활성이 된 사실은 남는다.
        audit.record("member_joined", "Invited person joined", actor=audit.member_actor(person["id"]), data_root=store.root,
                     detail={"access_role": person["access_role"], "source": person.get("source", "invite")})       # 누가 들였는가 - Members 의 초대 · 허용 목록(D505)
    if identity.picture:
        person = {**person, "picture": identity.picture}       # 표시용 - 세션 발급이 그 세션 기록에 싣는다(D537). 넘겨받기 흐름은 이 사람을 그대로 들고 간다
    return person, tailnet, None


def remote_owner_app() -> bool:
    """다른 기기(공유 주소)에서 Google 로 들어온 owner 가 이 PC 와 같은 owner 브라우저 세션을 받는가(D510). 기본은 받는다 - `NABLA_REMOTE_APP` 이 없거나 비었거나
    정확히 `owner` 일 때. 그 밖의 값(`off` · 대소문자가 다른 값 포함)은 닫힌 쪽이라 owner 도 지금까지처럼 계정 세션(LP2 표면 · 공유 로비)이다. 발급과 읽기가 요청마다 이것을 본다 -
    값을 바꾸고 백엔드를 다시 시작하면 이미 낸 원격 owner 세션도 다음 요청부터 자격이 아니다."""
    return os.environ.get(REMOTE_APP_ENV, "") in {"", "owner"}


def owner_here(person: dict[str, Any], *, remote: bool, tailnet_listener: bool = False) -> bool:
    """owner 브라우저 세션(계정 세션이 아니다)을 받는 owner 인가 - 이 PC 에서 들어온 owner(D507), 그리고 스위치가 열려 있으면(`remote_owner_app`) 다른 기기에서
    tailnet 모드 리스너로 들어온 owner(D510 - 이 PC 와 같은 앱, 자기 호스팅 설정). `tailnet_listener` 는 그 요청이 `ingress.via_tailnet_listener` 를 지났는가다 - 사무실 LAN 리스너(LP1)로
    들어온 owner 는 지금처럼 계정 세션이다. 멤버(Editor · Viewer)는 어디서 들어오든 계정 세션이다."""
    return person.get("access_role") == "owner" and (not remote or (tailnet_listener and remote_owner_app()))


def _issue(store: api_auth.AuthStore, person: dict[str, Any], *, remote: bool, tailnet: str | None, label: str,
           tailnet_listener: bool = False) -> Outcome:
    """판정을 마친 사람에게 세션을 낸다 - owner 는 owner 브라우저 세션(`AuthStore.issue_owner_session`, D507 · 다른 기기는 tailnet 리스너에서만 D510), 그 밖은 계정 세션
    (`AuthStore.issue_account_session`)이다. 둘 다 잠금 안에서 그 사람이 지금도 같은 바인딩인지 다시 본다."""
    full = owner_here(person, remote=remote, tailnet_listener=tailnet_listener)
    try:
        if full:
            cookie, record = store.issue_owner_session(person, label=label, remote=remote)
        else:
            cookie, record = store.issue_account_session(person, remote=remote, tailnet=tailnet, label=label)
    except owner_identity.Refused as exc:
        return _refused(store, "not_invited", exc.reason, remote)           # 판정과 세션 사이에 사람이 빠졌거나 다른 Google 계정에 묶였다
    except (OSError, api_auth.TeamModeError) as exc:
        return _refused(store, "unavailable", f"session_{type(exc).__name__}", remote)
    return Outcome(cookie=cookie, expires=record["expires"], user_id=person["id"], tailnet=tailnet, owner=full,
                   project_scope=person.get("project_scope"))


# ── 넘겨받기 흐름(D506) ─────────────────────────────────────────────────────────────────────────
def complete_handoff(store: api_auth.AuthStore, config: Config, flow: Flow, code: str | None, scope: dict[str, Any]) -> Handoff:
    """넘겨받기 흐름의 콜백(시스템 브라우저): 교환 → 검증 → 사람 판정까지 하고 세션은 내지 않는다 - 세션은 그 창이 가져갈 때(`claim_handoff`) 그 창에 낸다. 그래서 시스템 브라우저에는 아무
    쿠키도 남지 않는다. 교환이 성공했으면 결과와 무관하게 Supabase 쪽 세션을 끊는다 - 토큰은 이 함수를 벗어나지 않는다. 실패는 화면 코드로 돌려주고 감사에 까닭만 남긴다."""
    service = service_for(store)
    if not code:
        return Handoff(error=_refused(store, "failed", "callback_error", False).error)
    try:
        tokens = service.exchange(config, code, flow.verifier)
    except Unavailable as exc:
        return Handoff(error=_refused(store, "unavailable", exc.code, False).error)
    except Rejected as exc:
        return Handoff(error=_refused(store, "failed", exc.code, False).error)
    try:
        person, _tailnet, refused = _judge(store, service, config, False, tokens, scope, invite_hash=flow.invite_hash)
    finally:
        closed = service.supabase_logout(config, tokens["access_token"])
    if refused is not None:
        return Handoff(error=refused.error)
    return Handoff(person=person, supabase_logout=closed)


def claim_handoff(store: api_auth.AuthStore, result: Handoff | None, label: str) -> Outcome:
    """창이 가져간다 - 판정을 마친 사람에게 **그 창의** 계정 세션을 내고(이 PC 의 세션, 잠금 안에서 지금도 같은 바인딩인지 다시 본다) 감사에 `login` 을 남긴다. 실패는 화면 코드다."""
    if result is None or result.error or result.person is None:
        return Outcome(error=(result.error if result is not None else "") or "failed")
    outcome = _issue(store, result.person, remote=False, tailnet=None, label=label)
    if not outcome.error:
        audit.record("login", "Account session opened", actor=audit.member_actor(outcome.user_id), data_root=store.root,
                     detail={"via": "google", "remote": False, "tailnet": None, "supabase_logout": "ok" if result.supabase_logout else "failed",
                             "handoff": "window", "session": "owner" if outcome.owner else "account"})
    return outcome


def _refused(store: api_auth.AuthStore, error: str, reason: str, remote: bool) -> Outcome:
    """실패의 한 곳 - 감사에 **까닭만**(메일 · `sub` · 이름 없이) 남기고 서버 로그에 값 없는 한 줄을 남긴다."""
    audit.record("login_refused", "Account sign-in refused", data_root=store.root, detail={"reason": reason, "remote": remote})
    _log.warning("Account sign-in refused (%s)", reason)
    return Outcome(error=error, reason=reason)

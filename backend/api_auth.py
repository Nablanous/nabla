"""로컬 API 자격 — Bearer 토큰과 뿌리별 브라우저 세션. DB 의존성이 없다.

**이 PC 의 Google 로그인(D507).** Supabase 설정이 있으면 이 PC 의 요청은 공유 모드와 무관하게 Google 로 들어온다. 이 PC 에서 들어온 owner 는 계정 세션이 아니라 **owner 브라우저 세션**
(`issue_owner_session` - 기록에 `user_id` 가 없고 `via: "google"` · `owner_ref`(그 Google 바인딩의 한 방향 참조) · 7일 고정 `expires` 가 있다)을 받는다: 토큰 로그인 세션과 같은 `kind: "session"` 이라
앱 전체가 열리고, 요청마다 owner 의 바인딩이 지금도 그 참조와 같은지 다시 잰다(`credentials`). 원격 요청은 이 세션을 읽지 않는다. 그 밖의 사람은 이 PC 에서도 계정 세션(능력 표)이다.

**사람 여럿 모드(`team_mode`, LP2 · D482).** `NABLA_ACCOUNT_LOGIN=google` 로 기동하면 `AuthStore.initialize` 가 영속 표지 `config/team-mode.json` 을 먼저 쓰고 `local_ui` · tailnet 브라우저 세션을 지운다. 그 뒤로
(스위치를 꺼도 표지는 남는다) 익명 bootstrap · `local_ui` 쿠키 · D180 tailnet 헤더 인증과 tailnet 브라우저 세션은 HTTP · WS 모두 자격이 아니고, 표식 없이 전달 흔적만 있는 요청은 403 이다. 원격 요청(`ingress.is_lan`)이 받는 자격은
**계정 세션 하나**(`kind: "account"`)뿐이고, 그 세션은 `route_capabilities` 의 명시적 능력 표로 가른다. Owner 계정의 LP2 범위와 모든 WS 거절은 유지한다. **`account` 는 기존의 어떤 `kind` 검사
(`require_session` · `require_human` · `login_denied` · 승인 · 기억 · 레지스트리 · 스쿼드 초안)도 지나지 못하는 새 이름이다.** 새 권한 코드는 `kind == "session"` 을 흉내 내지 말고 계정 세션을 명시적으로 정한다."""
from __future__ import annotations

import hashlib
import hmac
import importlib
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import deque
from contextvars import ContextVar
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from typing import Any

from starlette.requests import Request

from backend import atomic_io, filelock, ingress, owner_identity

TOKEN_ENV = "NABLA_API_TOKEN"
# 실행 태스크에도 요청 출처의 판정만 잇는다. 원격 주인도 이 PC 의 키로 Decision 을 부르지 못한다.
local_decision_access = ContextVar("local_decision_access", default=False)
local_decision_session = ContextVar("local_decision_session", default=False)
SESSION_TTL = 30 * 24 * 60 * 60
SESSION_TOUCH = 10 * 60
MAX_SESSIONS = 50                                     # 계정 세션(초대받은 사람 · 멤버)은 세지 않는다 - 그것은 사람마다 `MAX_PER_PERSON` 이 센다
ACCOUNT_LOGIN_ENV = "NABLA_ACCOUNT_LOGIN"             # 정확히 `google` 일 때만 계정 로그인이 켜지고 사람 여럿 모드로 들어간다(Q6 - 쉼표 목록은 나중)
ACCOUNT_SESSION_TTL = 7 * 24 * 60 * 60                # 계정 세션은 7일 고정 - 활동으로 늘리지 않는다(Q3). 30일 슬라이딩은 토큰 세션에 그대로
MAX_PER_PERSON = 5                                    # 한 사람이 로그인을 되풀이해 남의 세션을 밀어내지 못하게
PICTURES_FILE = "account-pictures.json"               # Google 계정(바인딩 참조)마다 마지막 로그인의 사진 주소(D539)
PICTURE_TTL = SESSION_TTL                             # 그 기억을 읽는 것은 마지막 Google 로그인에서 30일까지 - 이 PC 의 토큰 세션이 쉬어도 사는 기간이다
# 기억의 열쇠 꼴 - `people.binding_ref` 가 내는 sha256 16진수 앞 32자. 코어는 팀 모듈을 부르지 않아 꼴만 적는다
_BINDING_REF = re.compile(r"[0-9a-f]{32}")
TEAM_MODE_FILE = "team-mode.json"
TEAM_MODE_ON = "Automatic sign-in is off while this computer is shared — sign in with Google"
NO_TOKEN = ("No Nabla API token — start the Nabla server once (it writes config/api-token) "
            "or set NABLA_API_TOKEN")
TAILNET_ENV = "NABLA_TRUST_TAILSCALE"
TAILNET_USERS_ENV = "NABLA_TRUST_TAILSCALE_USERS"
# 원격 Chat(D667)의 두 스위치 - `chat_engine_remote` 가 이 이름을 그대로 쓴다. 신뢰를 정하는 이 파일이 둘을 보는 까닭: 하나라도 놓인 판의 빈 D180 목록은
# "아무 로그인이나" 가 아니라 "아무 로그인도 아니다" 다(R5 P1 - 기동 거절은 앱을 짓거나 lifespan 을 도는 길에만 서므로, 거절을 지나친 판도 여기서 닫힌다)
REMOTE_CHAT_ENVS = ("NABLA_ENGINE_REMOTE_WEB_ORIGIN", "NABLA_ENGINE_REMOTE_LOGINS")
OPEN_TRUST_WARNING = (f"Tailnet trust refused every login: {TAILNET_USERS_ENV} is empty while remote Chat is configured")
# tailscale serve 가 붙이는 X-Forwarded-For 는 접속한 기기의 tailnet 주소 하나다(D180).
_TAILNET_NETS = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
# tailscale serve 가 붙이지 않는 다른 프록시·터널·Funnel 의 흔적. 하나라도 있으면 tailnet 신원을 믿지 않는다.
_FOREIGN_PROXY = frozenset({"forwarded", "x-real-ip", "cf-connecting-ip", "cf-ray", "via", "tailscale-funnel-request"})
_FOREIGN_PREFIX = ("x-original-", "ngrok-")
# 앱 로그인의 루프백 콜백 경로 — `app_oauth.CALLBACK_PATH` 와 같은 글이다(시험이 잰다). 이 모듈은 import 때 앱 모듈을 끌어오지 않으려고 글로 적는다
APP_SIGN_IN_CALLBACK = "/api/apps/oauth/callback"
# Nabla 계정으로 Pro 를 여는 로그인(D664)의 루프백 콜백 - `http_guard.PLAN_SIGN_IN_CALLBACK` 와 같은 글이다(시험이 잰다). 시스템 브라우저에는 세션이 없고, 라우트가 서버 메모리의
# 공개 표지(한 번 쓰기 · 10 분)로만 흐름을 찾는다. 라우트가 없는 설치(공개판)에서는 404 다
PLAN_SIGN_IN_CALLBACK = "/api/plan/callback"
# 설계 어시스턴트의 모델 중계(D673) - 처리기가 자기 토큰으로 문을 보는 두 길(`backend/del_relay.py`). Del 이 없는 판(공개판)에는 이 길의 처리기가 없어 404 다
DEL_RELAY_ENTRANCES = frozenset({("POST", "/api/del-relay/v1/responses"), ("GET", "/api/del-relay/v1/models")})
# 로그인 그 자체인 입구 - 자격 없이 닿는다(그 쪽에서 로그인이 꺼져 있으면 라우트가 404 로 닫는다). Free 설치가 닫은 멤버의 계정 세션(D548)도 이 입구만은 지난다 - 상태가 거절을 말하고
# 그 브라우저가 로그아웃으로 쿠키를 거두거나 같은 자리에서 owner 로 다시 들어온다. 데이터 라우트는 하나도 없다
LOGIN_ENTRANCES = frozenset({("GET", "/api/auth/status"), ("POST", "/api/auth/login"), ("POST", "/api/auth/bootstrap"), ("POST", "/api/auth/logout"),
                             ("POST", "/api/auth/google/start"), ("GET", "/api/auth/callback"), ("POST", "/api/auth/google/handoff")})
# 프로젝트 링크로 가입하면 일반 계정 능력과 이 목록의 교집합만 쓴다. 실제 프로젝트 대조는 공유 세션 처리기가 맡는다.
PROJECT_GUEST_ROUTES = LOGIN_ENTRANCES | {
    ("GET", "/api/auth/me"), ("GET", "/api/shared-sessions"), ("GET", "/api/shared-sessions/{sid}"),
    ("POST", "/api/shared-sessions/{sid}/messages"),
}
_log = logging.getLogger("nabla.auth")
_tailnet_warned = False
_open_trust_warned = False


class TokenError(ValueError):
    """자격을 찾지 못했거나 안전한 길이가 아니다 — 값 자체는 오류에 싣지 않는다."""


class HumanRequired(Exception):
    """켜진 승인 정책이 요구하는 브라우저 세션을 표면에 알린다. `detail` 을 주면 그 문장이 기본 안내 대신 나간다 - 정책이 Off 여도 세션만 받는 문(personal 연결의 실행
    요청 승인, D472)이 "승인 정책이 켜져 있다" 고 잘못 말하지 않게 한다. `needs` 는 그대로 `session` 이라 화면의 Unlock 흐름이 같다."""

    def __init__(self, status: int, needs: str, detail: str | None = None):
        self.status, self.needs, self.detail = status, needs, detail


class TeamModeError(Exception):
    """사람 여럿 모드의 규칙이 이 동작을 막았다 - 문장은 영어 한 줄이고 값을 싣지 않는다(예: 모드가 켜진 뒤의 익명 bootstrap)."""


def _tailnet_session(record: dict[str, Any]) -> bool:
    """신뢰된 tailnet 요청에 bootstrap 이 낸 브라우저 세션(`via: "tailnet"`)인가 - 묶인 로그인은 `tailnet` 칸이다. 계정 기록(`user_id`)의 `tailnet` 칸은 보조 신호일 뿐이라 여기 들지 않는다."""
    return record.get("via") == "tailnet" and record.get("user_id") is None


def account_login_on() -> bool:
    """`NABLA_ACCOUNT_LOGIN` 이 **정확히** `google` 인가 - 계정 로그인 스위치. 다른 값(빈 값 · 대소문자가 다른 값 · 쉼표 목록)은 꺼짐이다."""
    return os.environ.get(ACCOUNT_LOGIN_ENV) == "google"


def remote_owner_session(auth: dict[str, Any] | None) -> bool:
    """자격이 다른 기기의 공유 주소에서 Google 로 들어온 owner 의 세션인가(D510 - `AuthStore._remote_owner_auth` 가 낸 것). 그 세션은 이 PC 의 owner 세션과 같은 `kind: "session"` 이라
    문이 따로 가르지 않는다 - 원격 요청이라는 까닭 하나로 사람을 거절하던 문(Members · PC 로그인 터미널)이 이것으로 그 세션을 이 PC 의 owner 와 같게 받는다."""
    auth = auth or {}
    return auth.get("kind") == "session" and auth.get("remote") is True


def is_local_owner(auth: dict[str, Any] | None) -> bool:
    """이 PC 앞의 owner 세션인가 - Bearer 토큰 · 토큰 로그인 세션 · 이 PC 에서 Google 로 들어온 owner 브라우저 세션(D507). 자동 로그인(`local_ui`) · tailnet 브라우저 세션 · 계정 세션은 아니다.
    관리 문(`people_api.require_local_owner`)과 상태가 화면에 Members 를 열지 말하는 칸(`auth_api.status` 의 `person`)이 같은 판정을 쓴다 - 자격의 모양만 보는 판정이라 코어에 둔다(리팩터 A1)."""
    auth = auth or {}
    kind = auth.get("kind")
    return kind == "token" or (kind == "session" and not auth.get("local_ui") and not auth.get("tailnet") and auth.get("user_id") is None)


def require_session(request: Request, detail: str | None = None) -> str:
    """승인 정책과 무관하게 브라우저 세션만 연다. `detail` 은 이 문을 부른 동작에 맞춘 안내문이다."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") != "session":
        raise HumanRequired(403, "session", detail)
    return auth["session"]


def own_device(request: Request) -> ingress.Device | None:
    """본인의 다른 컴퓨터가 터널로 한 부탁(D883)이면 그 컴퓨터, 아니면 None. 부탁받는 길을 정하는 것은 표(`route_capabilities.DEVICE_ROUTES`) 하나다.
    `require_session` · `login_denied` 처럼 누구인지 묻는 문은 이 자격의 이름(`kind: "device"`)을 몰라 닫힌 채이므로, 그런 처리기를 그 컴퓨터에 열 때 이것을 부른다."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    return ingress.device(request.scope) if auth.get("kind") == "device" else None


def require_human(request: Request) -> dict:
    """허락 경계 한 곳. 켠 정책에서는 Bearer가 세션 쿠키와 함께 있어도 세션으로 올리지 않는다."""
    from backend import approval_policy

    auth = getattr(request.state, "nabla_auth", None) or {}
    if approval_policy.load()["mode"] != "none":
        require_session(request)
    # tailnet 신원은 토큰과 같은 자리다 — 승인이 Off 일 때만 통과하고 켜진 정책은 세션을 요구한다(D180).
    if auth.get("kind") not in {"session", "token", "tailnet"}:
        raise HumanRequired(403, "session")
    return {"by": auth["kind"], "proof": auth["kind"], "session": str(auth.get("session") or "")[:8], "at": time.time()}


_DEFAULT_ROOT = Path(__file__).resolve().parents[1]


def root() -> Path:
    """storage.root 와 같은 규칙. CLI 가 SQLAlchemy 를 임포트하지 않게 독립한다."""
    raw = os.environ.get("NABLA_ROOT")
    return Path(raw) if raw is not None else _DEFAULT_ROOT


def token_path(data_root: Path | None = None) -> Path:
    return (data_root if data_root is not None else root()) / "config" / "api-token"


def _valid(token: str) -> str:
    if len(token) < 24:
        raise TokenError("Nabla API token must contain at least 24 characters")
    try:
        token.encode("utf-8")
    except UnicodeError as exc:
        raise TokenError("Nabla API token must contain valid UTF-8 text") from exc
    return token


def read_token(token_file: str | Path | None = None, *, data_root: Path | None = None) -> str:
    """환경 → 명시 파일 → 뿌리 파일. 클라이언트는 토큰을 만들지 않는다."""
    env = os.environ.get(TOKEN_ENV)
    if env:
        return _valid(env)
    try:
        return _valid(Path(token_file or token_path(data_root)).read_text(encoding="utf-8").strip())
    except (OSError, UnicodeError) as exc:
        raise TokenError(NO_TOKEN) from exc


def bearer_headers(token_file: str | Path | None = None) -> dict[str, str]:
    return {"Authorization": "Bearer " + read_token(token_file)}


def ensure_token(data_root: Path | None = None, *, rotate: bool = False) -> str:
    """서버·CLI 공용 생성/회전. 세션과 같은 락으로 로그인과 회전을 직렬화한다."""
    if os.environ.get(TOKEN_ENV):
        if rotate:
            raise TokenError("Cannot rotate an environment token — change NABLA_API_TOKEN instead")
        return read_token(data_root=data_root)
    data_root = data_root if data_root is not None else root()
    from backend.private_paths import private_directory

    private_directory(data_root / "config")
    path = token_path(data_root)
    with filelock.exclusive(path.parent / "auth.lock"):
        if not rotate and path.exists():
            return read_token(data_root=data_root)
        token = secrets.token_urlsafe(32)
        atomic_io.write_text(path, token + "\n", mode=0o600)
        if rotate:
            atomic_io.write_json(path.parent / "sessions.json", {}, mode=0o600)
        if rotate:
            from backend import audit

            audit.record("token_rotated", "API token rotated; browser sessions revoked", data_root=data_root)
        return token


def matches(value: str, expected: str) -> bool:
    try:
        return hmac.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))
    except UnicodeError:
        return False


class AuthStore:
    """아직 모르는 세션 필드는 유지한다 — 다음 승인 단계가 같은 레코드를 확장한다."""

    def __init__(self, data_root: Path | None = None):
        self.root = data_root if data_root is not None else root()
        self.path = token_path(self.root)
        self.sessions_path = self.path.parent / "sessions.json"
        self.lock_path = self.path.parent / "auth.lock"
        identity = os.path.normcase(os.path.abspath(self.root))
        suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:10]
        self.cookie_name = "nabla_session_" + suffix
        # 로그인 흐름 쿠키(`Path=/api/auth/callback`) - 세션 쿠키와 같은 10자 접미사라 뿌리마다 갈린다(D482)
        self.flow_cookie_name = "nabla_oauth_" + suffix
        # 데스크톱 창의 넘겨받기 쿠키(`Path=/api/auth/google/handoff`, SameSite=Strict) - 시스템 브라우저에서 끝난 로그인을 그 창이 가져갈 때만 실린다(D506)
        self.handoff_cookie_name = "nabla_handoff_" + suffix
        self.marker_path = self.path.parent / TEAM_MODE_FILE
        self.pictures_path = self.path.parent / PICTURES_FILE
        self._stamp: tuple[int, int, int] | None = None
        self._token = ""
        self._sessions_stamp: tuple[int, int, int] | None = None
        self._sessions: dict[str, dict] = {}
        self._sessions_lock = threading.RLock()
        self._failures: deque[float] = deque()
        self._blocked_until = 0.0
        self._attempt_lock = threading.Lock()
        self._marker_warned = False

    def initialize(self) -> None:
        try:
            ensure_token(self.root)
        except TokenError as exc:
            _log.error("API authentication cannot start: %s", exc)
            raise
        # 스위치를 켜고 기동하면 사람 여럿 모드로 들어간다. 이미 있는 기동 작업(`initialize`)에서 한다 - 새 lifespan 작업을 만들지 않는다. 두 번 불려도(`create_app` 과 lifespan) 같은 결과다.
        if account_login_on():
            self._enter_team_mode()
        if self.team_mode() or self.people().exists():
            self._sync_owner()       # 이 PC 의 Google 로그인(D507)은 한 사람 모드에서도 owner 를 묶는다 - 사람 파일이 있으면 언제나 맞춘다

    # ── 사람 여럿 모드(LP2) ─────────────────────────────────────────────────────────────────────
    def people(self) -> owner_identity.Directory:
        """이 뿌리의 사람 파일 - 팀 구현의 것(`people.PeopleStore`), 팀 모듈이 없는 설치는 아무도 없는 빈 파일이다(`owner_identity`)."""
        return owner_identity.current().directory(self.root)

    def team_mode(self) -> bool:
        """영속 표지 `config/team-mode.json` 이 있는가 - 요청마다 stat 한 번이다. 스위치를 꺼도 표지는 남는다(익명 문이 저절로 다시 열리지 않는다). 읽을 수 없는 표지도 표지다(닫힌 채 둔다):
        stat 이 '없음' 이외의 이유로 실패하면 사람 여럿 모드로 본다."""
        try:
            os.stat(self.marker_path)
        except FileNotFoundError:
            return False
        except OSError as exc:
            if not self._marker_warned:
                self._marker_warned = True
                _log.warning("Shared-mode marker could not be checked (%s); treating this computer as shared", type(exc).__name__)
            return True
        return True

    def _enter_team_mode(self) -> bool:
        """같은 잠금(`auth.lock`) 안에서 ① 표지를 **먼저** 쓰고 ② `local_ui` 세션과 tailnet 브라우저 세션을 모두 지우고 ③ 감사를 남긴다 - 표지가 먼저라 이 사이에 들어온 bootstrap 은 거절되고(`bootstrap` 이
        같은 잠금 안에서 표지를 본다), 잠금 앞에서 발급된 익명 세션은 ② 가 지운다. 표지를 처음 쓴 호출이면 True(감사는 그때만)."""
        from backend import audit

        self._prepare_write()
        created = False
        with filelock.exclusive(self.lock_path):
            if not self.marker_path.exists():
                atomic_io.write_json(self.marker_path, {"schema": 1, "since": owner_identity.iso(time.time()), "sign_in": ["google"]}, mode=0o600)
                created = True
            doc, dirty = self._load_sessions(time.time(), for_write=True)
            local = [key for key, record in doc.items() if record.get("local_ui")]
            tailnet = [key for key, record in doc.items() if _tailnet_session(record)]
            for key in local + tailnet:
                del doc[key]
            if local or tailnet or dirty:
                self._save_sessions(doc)
        if created:
            audit.record("team_mode_entered", "Shared mode switched on; automatic local sign-in is closed",
                         actor={"type": "system", "id": "startup"}, data_root=self.root,
                         detail={"local_sessions_closed": len(local), "tailnet_sessions_closed": len(tailnet)})
        return created

    def _sync_owner(self) -> None:
        """`NABLA_OWNER_EMAIL` 이 바뀌었으면 owner 바인딩을 버리고 owner 의 계정 세션과 Google 로 들어온 owner 브라우저 세션(D507)도 지운다(다음 Google 로그인이 새 메일로 잇는다).
        실패는 기동을 막지 않는다."""
        try:
            owner = owner_identity.current().owner()
            if owner is not None and self.people().sync_owner(owner[1]):
                self.revoke_person(owner[0])
                self.revoke_owner_sessions()
        except Exception as exc:  # noqa: BLE001 - 테넌시 · 사람 파일의 문제는 기동을 막지 않는다(계정 로그인은 닫힌 채 남는다)
            _log.warning("Owner binding check skipped (%s)", type(exc).__name__)

    def leave_team_mode(self) -> dict[str, int]:
        """공유 끝내기 - 같은 잠금 안에서 계정 세션과 Google 로 들어온 owner 브라우저 세션(owner 바인딩도 비우므로 그 세션은 어차피 죽는다, D507)을 모두 지우고, 초대 · 멤버를 `removed` 로 바꾸고,
        접속 표시를 비운 **뒤에** 표지를 지운다. 표지가 마지막이라 중간에 끊겨도 사람 여럿 모드로 남아
        다시 부르면 마저 끝난다. 이미 한 사람 모드면 아무것도 하지 않는다. 스위치(`NABLA_ACCOUNT_LOGIN`)가 아직 켜져 있는지는 부르는 쪽이 본다."""
        identity = owner_identity.current()
        self._prepare_write()
        with filelock.exclusive(self.lock_path):
            if not self.team_mode():
                return {"sessions": 0, "people": 0}
            doc, dirty = self._load_sessions(time.time(), for_write=True)
            accounts = [key for key, record in doc.items() if record.get("user_id") is not None or record.get("owner_ref") is not None]
            for key in accounts:
                del doc[key]
            if accounts or dirty:
                self._save_sessions(doc)
            removed = identity.directory(self.root).remove_everyone()
            identity.presence(self.root).clear()
            atomic_io.unlink(self.marker_path, missing_ok=True)
        return {"sessions": len(accounts), "people": len(removed)}

    def revoke_person(self, user_id: str) -> int:
        """그 사람의 세션을 모두 지운다(사람을 뺐거나 owner 메일이 바뀜). 지운 개수."""
        return self._revoke(lambda record: record.get("user_id") == user_id)

    def revoke_owner_sessions(self) -> int:
        """Google 로 들어온 owner 브라우저 세션(D507)을 모두 지운다(owner 메일이 바뀌어 바인딩을 버렸다). 지운 개수."""
        return self._revoke(lambda record: record.get("owner_ref") is not None)

    def _revoke(self, match) -> int:
        self._prepare_write()
        with filelock.exclusive(self.lock_path):
            doc, dirty = self._load_sessions(time.time(), for_write=True)
            gone = [key for key, record in doc.items() if match(record)]
            for key in gone:
                del doc[key]
            if gone or dirty:
                self._save_sessions(doc)
            return len(gone)

    def _prepare_write(self) -> None:
        from backend.private_paths import private_directory

        private_directory(self.path.parent)

    def token(self) -> str:
        if os.environ.get(TOKEN_ENV):
            return read_token(data_root=self.root)
        stat = self.path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if stamp != self._stamp:
            # 읽는 사이 회전돼도 다음 요청이 새 stamp 를 보고 다시 읽는다.
            self._token = read_token(data_root=self.root)
            self._stamp = stamp
        return self._token

    def accepts(self, token: str) -> bool:
        try:
            return matches(token, self.token())
        except (OSError, TokenError):
            return False

    def _load_sessions(self, now: float, *, for_write: bool = False) -> tuple[dict[str, dict], bool]:
        # 읽기는 원자 교체의 스냅샷만 본다. 실패한 stamp 는 기억하지 않아 다음 요청에서 재시도한다.
        # 쓰기는 교차 프로세스 락 안에서 다시 읽는다 — 낡은 캐시로 폐기된 세션을 되살리지 않는다.
        with self._sessions_lock:
            recovered = False
            try:
                stat = self.sessions_path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
                if for_write or stamp != self._sessions_stamp:
                    doc = json.loads(self.sessions_path.read_text(encoding="utf-8"))
                    if not isinstance(doc, dict):
                        raise ValueError("Invalid session document")
                    self._sessions = doc
                    self._sessions_stamp = stamp
            except FileNotFoundError:
                # 이름의 삭제는 세션 전체 폐기다. 원자 교체는 파일이 없는 순간을 만들지 않는다.
                self._sessions = {}
                self._sessions_stamp = None
            except ValueError:
                if for_write:
                    _log.warning("Reset corrupt session storage: all previous sessions are revoked")
                    self._sessions = {}
                    self._sessions_stamp = None
                    recovered = True
            except OSError:
                if for_write:
                    raise
            doc = {key: record.copy() if isinstance(record, dict) else record
                   for key, record in self._sessions.items()}
        live = {}
        for key, record in doc.items():
            if not isinstance(record, dict):
                continue
            seen = record.get("last_seen", record.get("created", 0))
            if not (isinstance(seen, (int, float)) and now - seen < SESSION_TTL):
                continue
            if record.get("user_id") is not None or record.get("owner_ref") is not None:
                # 계정 세션(LP2)과 Google 로 들어온 owner 브라우저 세션(D507)은 만든 때부터 7일 고정이다 - `expires` 가 숫자가 아니면 읽을 수 없는 기록이라 닫힌 채 둔다.
                expires = record.get("expires")
                if not isinstance(expires, (int, float)) or expires <= now:
                    continue
            live[key] = record
        return live, recovered or live != doc

    def _save_sessions(self, doc: dict) -> None:
        with self._sessions_lock:
            atomic_io.write_json(self.sessions_path, doc, mode=0o600)
            self._sessions = {key: record.copy() for key, record in doc.items()}
            try:
                stat = self.sessions_path.stat()
                self._sessions_stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            except OSError:
                self._sessions_stamp = None

    def session(self, raw: str) -> str | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", raw or ""):
            return None
        key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        now = time.time()
        doc, dirty = self._load_sessions(now)
        record = doc.get(key)
        touch = record is not None and now - record.get("last_seen", record.get("created", 0)) >= SESSION_TOUCH
        if dirty or touch:
            try:
                self._prepare_write()
                with filelock.exclusive(self.lock_path):
                    doc, dirty = self._load_sessions(now, for_write=True)
                    record = doc.get(key)
                    if record is not None and now - record.get("last_seen", record.get("created", 0)) >= SESSION_TOUCH:
                        record["last_seen"] = now
                        dirty = True
                    if dirty:
                        self._save_sessions(doc)
            except (OSError, ValueError):
                # 유지 보수만 미룬다. 읽기 실패 한 번이 살아 있는 캐시의 자격을 없애지 않는다.
                _log.warning("Session maintenance postponed: session storage is unavailable")
        return key if record is not None else None

    def login(self, token: str, label: str) -> tuple[int, str | None]:
        # 같은 프로세스의 요청들이 실패 한도를 동시에 통과하지 않게 한다.
        with self._attempt_lock:
            now = time.monotonic()
            if now < self._blocked_until:
                return 429, None
            while self._failures and self._failures[0] <= now - 60:
                self._failures.popleft()
            self._prepare_write()
            with filelock.exclusive(self.lock_path):
                if not self.accepts(token):
                    self._failures.append(now)
                    if len(self._failures) >= 10:
                        self._blocked_until = now + 60
                        self._failures.clear()
                    return 401, None
                return 200, self._issue_session(label, via="token")

    def bootstrap(self, label: str, *, tailnet: str | None = None) -> str:
        """호출자가 브라우저 경계를 확인한 뒤 현재 승인 정책을 따르는 UI 세션을 만든다. **사람 여럿 모드에서는 거절한다** - 표지를 같은 잠금 안에서 보므로 전환과 동시에 와도 익명 세션이 남지 않는다.

        `tailnet` 은 신뢰된 tailnet 요청(D180)의 로그인이다. 주면 `local_ui` 가 아니라 그 로그인에 묶인 세션(`via: "tailnet"`)을 내고, `credentials` 는 그것을 같은 로그인의 신뢰된 tailnet 요청에서만
        세션으로 읽는다. 로그인마다 `MAX_PER_PERSON` 개까지라 쿠키를 버리는 클라이언트가 되풀이해도 다른 세션을 밀어내지 못한다."""
        self._prepare_write()
        with filelock.exclusive(self.lock_path):
            if self.team_mode():
                raise TeamModeError(TEAM_MODE_ON)
            if tailnet is not None:
                return self._new_session(label, via="tailnet", tailnet=tailnet)[0]
            return self._issue_session(label, local_ui=True, via="local_ui")

    def issue_account_session(self, person: dict[str, Any], *, remote: bool, tailnet: str | None, label: str,
                              relay: bool = False) -> tuple[str, dict[str, Any]]:
        """검증을 마친 사람에게 계정 세션을 낸다 - `(쿠키 값, 기록)`. 원격 세션은 사람 여럿 모드에서만 낸다(다른 기기를 들이는 것이 공유 모드다). 이 PC 의 계정 세션은 공유 모드와 무관하다(D507).
        사람마다 5개(넘치면 그 사람의 가장 오래된 것부터 지운다), 7일 고정.
        `relay` 는 릴레이로 들어온 초대받은 사람(D780)이다 - 공유 모드와 무관하고, 그 세션은 릴레이로 온 요청에서만 읽힌다(`_account_auth`)."""
        remote = remote or relay
        self._prepare_write()
        with filelock.exclusive(self.lock_path):
            if remote and not relay and not self.team_mode():
                raise TeamModeError("Account sessions from other devices exist only while this computer is shared")
            # 판정(`admit`)과 이 잠금 사이에 사람이 빠졌거나 다른 Google 계정에 묶였을 수 있다 - 세션은 지금도 같은 바인딩일 때만 낸다(D486).
            try:
                owner = owner_identity.current().owner()
            except Exception:  # noqa: BLE001 - 테넌시를 못 읽으면 닫힌 채다
                raise TeamModeError("The owner identity cannot be read") from None
            current = self.people().person(person["id"], owner)
            if current is None:
                raise owner_identity.Refused("removed")
            if not person.get("binding_ref") or current.get("binding_ref") != person["binding_ref"]:
                raise owner_identity.Refused("google_sub_mismatch")
            if current.get("project_invite_id") != person.get("project_invite_id"):
                raise owner_identity.Refused("invite_unavailable")
            account = {"user_id": person["id"], "remote": bool(remote), "binding_ref": person["binding_ref"]}
            if relay:
                account["relay"] = True
            if "project_invite_id" in current:
                account["project_invite_id"] = current["project_invite_id"]
            if remote and tailnet is not None:
                account["tailnet"] = tailnet
            self._remember_picture(person["binding_ref"], person.get("picture") or "")
            return self._new_session(label, via="google", account=account, picture=person.get("picture") or "")

    def issue_owner_session(self, person: dict[str, Any], *, label: str, remote: bool = False) -> tuple[str, dict[str, Any]]:
        """Google 로 들어온 owner 에게 owner 브라우저 세션을 낸다(D507) - `(쿠키 값, 기록)`. 계정 세션이 아니다: 기록에 `user_id` 가 없어 토큰 로그인 세션과 같은 `kind: "session"` 으로 읽힌다
        (앱 전체 · 사람 확인 · 관리 문). 기록은 `via: "google"` 과 그 Google 바인딩의 한 방향 참조(`owner_ref` - `people.binding_ref`)를 싣고 7일 고정이다. `remote` 면 다른 기기의 tailnet 리스너에서 낸
        세션(D510)이라 기록에 `remote: true` · `listener: "tailnet"` 을 적는다 - 그 기록은 원격 요청에서만, 이 PC 에서 낸 기록은 이 PC 의 전송에서만 읽힌다(`credentials`). 원격 세션은 계정 세션처럼 사람 여럿 모드에서만 낸다.
        잠금 안에서 그 사람이 지금도 owner 이고 같은 바인딩인지 다시 본다(판정과 이 사이에 owner 메일이 바뀌었으면 `Refused`). owner 의 Google 세션은 이 PC · 다른 기기를 합쳐 5개까지다."""
        self._prepare_write()
        with filelock.exclusive(self.lock_path):
            if remote and not self.team_mode():
                raise TeamModeError("Account sessions from other devices exist only while this computer is shared")
            try:
                owner = owner_identity.current().owner()
            except Exception:  # noqa: BLE001 - 테넌시를 못 읽으면 닫힌 채다
                raise TeamModeError("The owner identity cannot be read") from None
            if owner is None or person.get("id") != owner[0] or person.get("access_role") != "owner":
                raise owner_identity.Refused("not_owner")
            current = self.people().person(owner[0], owner)
            if current is None:
                raise owner_identity.Refused("removed")
            if not person.get("binding_ref") or current.get("binding_ref") != person["binding_ref"]:
                raise owner_identity.Refused("google_sub_mismatch")
            self._remember_picture(person["binding_ref"], person.get("picture") or "")
            return self._new_session(label, via="google", owner_ref=person["binding_ref"], owner_remote=remote, picture=person.get("picture") or "")

    def _remember_picture(self, ref: str, picture: str) -> None:
        """Google 로그인이 받은 사진 주소를 그 바인딩 참조에 기억한다(D539) - 사진 없이 들어왔으면 지우고, 30일이 지났거나 읽을 수 없는 다른 기억은 이때 파일에서 걷는다.
        세션 발급이 `auth.lock` 안에서 부른다. 표시용이라 쓰지 못해도 로그인은 이어진다(값 없이 한 줄 로그)."""
        now = time.time()
        pictures = {key: entry for key, entry in self._read_pictures(now).items() if key != ref}
        if picture:
            pictures[ref] = {"picture": picture, "at": now}
        try:
            atomic_io.write_json(self.pictures_path, {"schema": 1, "pictures": pictures}, mode=0o600)
        except OSError as exc:
            _log.warning("The account picture memo could not be written (%s)", type(exc).__name__)

    def _read_pictures(self, now: float) -> dict[str, dict[str, Any]]:
        """기억 파일에서 지금 쓸 수 있는 항목만 - 열쇠는 바인딩 참조 꼴이고, 주소는 `clean_picture` 를 다시 지나고, 시각은 `now` 에서 30일 안의 숫자여야 한다. 범위를 float 로
        바꾸기 **전에** 재므로 넘치는 정수 · 무한대 · NaN · 앞날은 그 항목만 버려지고, 남는 항목은 모두 ASCII 라 고쳐 쓰기가 인코딩에서 죽지 않는다. 파일이 없거나 깨졌거나
        파서의 한계를 넘거나(깊은 중첩의 `RecursionError`) 모르는 판이면 빈 표다 - 표시용 기억이 로그인 · 상태 응답을 막지 않는다."""
        try:
            doc = json.loads(self.pictures_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return {}
        pictures = doc.get("pictures") if isinstance(doc, dict) and doc.get("schema") == 1 else None
        found: dict[str, dict[str, Any]] = {}
        for ref, entry in (pictures.items() if isinstance(pictures, dict) else ()):
            at = entry.get("at") if isinstance(entry, dict) else None
            picture = owner_identity.clean_picture(entry.get("picture")) if isinstance(entry, dict) else ""
            if _BINDING_REF.fullmatch(ref) and picture and isinstance(at, (int, float)) and now - PICTURE_TTL < at <= now:
                found[ref] = {"picture": picture, "at": float(at)}
        return found

    def remembered_picture(self, ref: Any) -> str:
        """그 바인딩 참조가 마지막 Google 로그인에서 남긴 사진 주소 - 30일 안의 것만, 없으면 빈 글. 세션 기록에 사진이 없을 때 상태 응답과 `/api/auth/me` 가 읽는다(D539)."""
        entry = self._read_pictures(time.time()).get(ref) if isinstance(ref, str) and ref else None
        return entry["picture"] if entry else ""

    def _owner_ref_live(self, ref: Any) -> bool:
        """Google 로 들어온 owner 브라우저 세션(D507)이 지금도 자격인가 - owner 의 바인딩이 `NABLA_OWNER_EMAIL` 에 살아 있고 그 참조가 세션의 것과 같아야 한다(owner 메일이 바뀌었거나 공유 끝내기로
        바인딩을 비웠거나 다른 Google 계정에 묶였으면 닫힌다). 요청마다 사람 파일을 다시 본다(stat 캐시)."""
        if not isinstance(ref, str) or not ref:
            return False
        try:
            owner = owner_identity.current().owner()
        except Exception:  # noqa: BLE001 - 테넌시를 못 읽으면 닫힌 채다
            return False
        if owner is None:
            return False
        current = self.people().person(owner[0], owner)
        return current is not None and current.get("binding_ref") == ref

    def _issue_session(self, label: str, *, local_ui: bool = False, via: str | None = None) -> str:
        # 로그인·bootstrap 이 같은 교차 프로세스 락 안에서 부른다.
        return self._new_session(label, local_ui=local_ui, via=via)[0]

    def _new_session(self, label: str, *, local_ui: bool = False, via: str | None = None,
                     account: dict[str, Any] | None = None, tailnet: str | None = None, owner_ref: str | None = None,
                     owner_remote: bool = False, picture: str = "") -> tuple[str, dict[str, Any]]:
        raw = secrets.token_urlsafe(32)
        wall = time.time()
        doc, _ = self._load_sessions(wall, for_write=True)
        record: dict[str, Any] = {"created": wall, "last_seen": wall, "label": label[:80]}
        if via:
            record["via"] = via
        if picture:
            record["picture"] = picture          # 그 Google 로그인의 사진 주소(D537) - 상태 응답이 그 세션 자신에게만 싣는다. 옛 판은 모르는 칸이라 읽지 않는다
        if local_ui:
            record["local_ui"] = True
        if tailnet is not None:
            record["tailnet"] = tailnet
        if account:
            record.update(account)
            record["expires"] = wall + ACCOUNT_SESSION_TTL
        if owner_ref is not None:
            record["owner_ref"] = owner_ref
            record["expires"] = wall + ACCOUNT_SESSION_TTL
            if owner_remote:
                record["remote"] = True          # 다른 기기의 공유 주소에서 낸 owner 세션(D510) - 원격 요청에서만 읽는다
                record["listener"] = "tailnet"   # 낸 길 - tailnet 리스너에서만 낸다(`account_login.owner_here`) · 읽을 때도 그 길이어야 한다(`_remote_owner_auth`)
        doc[hashlib.sha256(raw.encode("utf-8")).hexdigest()] = record
        if account:
            # 한 사람이 로그인을 되풀이해 남의 세션을 밀어내지 못하게 - 그 사람의 것만 센다.
            mine = [key for key, other in doc.items() if other.get("user_id") == account["user_id"]]
        elif owner_ref is not None:
            # owner 의 Google 세션도 owner 의 것만 센다 - 토큰 · `local_ui` · 계정 세션은 밀려나지 않는다.
            mine = [key for key, other in doc.items() if other.get("owner_ref") is not None]
        elif tailnet is not None:
            # tailnet bootstrap 도 그 로그인의 tailnet 세션만 센다 - 토큰 · local_ui · 계정 세션은 밀려나지 않는다.
            mine = [key for key, other in doc.items() if _tailnet_session(other) and other.get("tailnet") == tailnet]
        else:
            mine = []

        def keep_latest(keys: list[str], most: int) -> None:
            for key in sorted(keys, key=lambda k: doc[k].get("last_seen", doc[k].get("created", 0)))[:max(0, len(keys) - most)]:
                del doc[key]

        keep_latest(mine, MAX_PER_PERSON)
        keep_latest([key for key, other in doc.items() if other.get("user_id") is None], MAX_SESSIONS)
        self._save_sessions(doc)
        return raw, record

    def close(self, raw: str, *, remote: bool = False) -> tuple[str, dict[str, Any]] | None:
        """쿠키가 가리키는 세션을 닫는다 - `(키, 기록)`, 없으면 None. **원격 요청**(`remote=True`)은 원격에서 만든 세션 자기 것(계정 세션 · 다른 기기의 owner 세션, D510)만 닫는다 - 이 PC 의
        토큰 · `local_ui` 세션과 이 PC 에서 만든 세션은 건드리지 못한다(LP1 의 규칙이 원격 세션 밖에 그대로다)."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", raw or ""):
            return None
        key = hashlib.sha256(raw.encode("utf-8")).hexdigest()

        def closable(record: dict[str, Any] | None) -> bool:
            return record is not None and (not remote or (record.get("remote") is True
                                                          and (record.get("user_id") is not None or record.get("owner_ref") is not None)))

        if not closable(self._load_sessions(time.time())[0].get(key)):
            return None
        self._prepare_write()
        with filelock.exclusive(self.lock_path):
            doc, dirty = self._load_sessions(time.time(), for_write=True)
            record = doc.get(key)
            removed = closable(record)
            if removed:
                del doc[key]
            if removed or dirty:
                self._save_sessions(doc)
            return (key, record) if removed else None

    def logout(self, raw: str) -> str | None:
        found = self.close(raw)
        return found[0] if found else None

    def _cookie(self, headers: dict[str, str]) -> str | None:
        cookie = SimpleCookie()
        try:
            cookie.load(headers.get("cookie", ""))
        except CookieError:
            return None
        found = cookie.get(self.cookie_name)
        return found.value if found else None

    def _peek(self, raw: str | None) -> tuple[str, dict[str, Any]] | None:
        """쿠키 값이 가리키는 살아 있는 세션 기록을 **읽기만** 한다(`last_seen` 도 건드리지 않는다). 모양이 아니거나 없으면 None."""
        if not raw or not re.fullmatch(r"[A-Za-z0-9_-]{43}", raw):
            return None
        key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        record = self._load_sessions(time.time())[0].get(key)
        return (key, record) if record is not None else None

    def record(self, key: str) -> dict[str, Any] | None:
        """세션 키(해시)의 살아 있는 기록 사본 - 없으면 None. 쿠키 값이 아니라 `credentials` 가 돌려준 `auth["session"]` 키를 받는다."""
        found = self._load_sessions(time.time())[0].get(key)
        return dict(found) if found is not None else None

    def relay_credentials(self, headers: dict[str, str], *, _snapshot: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """릴레이로 온 요청(D780)의 자격 - 릴레이에서 낸 계정 세션 하나뿐이다. 토큰 · 주인 세션 · 공유 주소의 계정 세션은 읽지 않는다."""
        raw = self._cookie(headers)
        peeked = self._peek(raw)
        if peeked is None or peeked[1].get("user_id") is None:
            return None
        return self._account_auth(raw or "", peeked[0], peeked[1], remote=True, relay=True, _snapshot=_snapshot)

    def _account_auth(self, raw: str, key: str, record: dict[str, Any], *, remote: bool, relay: bool = False,
                      _snapshot: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """계정 세션 기록이 지금도 자격인가: 구글로 만든 기록이고 · **요청의 분류와 같은 쪽에서 만든** 것이고(원격에서 받은 값을 이 PC 의 프로세스가 되쓰거나 그 반대로 쓰는 길을 닫는다) ·
        만료 전이고 · 그 사람이 지금도 활성이다(요청마다 사람 파일을 다시 본다 - 뺀 사람은 다음 요청부터 401). 역할은 세션이 아니라 사람 파일에서 읽는다. 이 PC 의 기록을 이 PC 의 전송으로
        온 요청에서만 읽는 것은 부르는 쪽(`credentials` 의 `local`)이 먼저 본다."""
        if record.get("via") != "google" or record.get("remote") is not remote or (record.get("relay") is True) is not relay:
            return None            # 릴레이의 세션을 공유 주소로, 공유 주소의 세션을 릴레이로 되쓰지 못한다(D780)
        expires = record.get("expires")
        if not isinstance(expires, (int, float)) or expires <= time.time():
            return None
        try:
            owner = owner_identity.current().owner()
        except Exception:  # noqa: BLE001 - 테넌시를 못 읽으면 계정 세션은 닫힌 채다
            return None
        directory = self.people()
        if hasattr(directory, "person_with_seats"):
            person, active_seats = directory.person_with_seats(str(record.get("user_id")), owner)
        else:
            person, active_seats = directory.person(str(record.get("user_id")), owner), None
        if person is None:
            return None
        ref = record.get("binding_ref")
        if not isinstance(ref, str) or ref != person.get("binding_ref"):
            return None            # 이 세션을 낸 Google 계정이 지금의 바인딩이 아니다(같은 id 로 다시 초대된 다른 계정 · 옛 owner 계정) - 자격이 아니다(D486)
        if record.get("project_invite_id") != person.get("project_invite_id"):
            return None            # 같은 계정이 재초대돼도 지난 프로젝트의 쿠키를 이어 쓰지 않는다.
        if _snapshot is not None and active_seats is not None:
            _snapshot["active_seats"] = active_seats
        self.session(raw)            # `last_seen` 갱신(10분마다) - 수명(`expires`)은 늘지 않는다
        return {"kind": "account", "session": key, "user_id": person["id"], "access_role": person["access_role"], "remote": remote,
                **({"relay": True} if relay else {}),
                **({"project_scope": person["project_scope"], "project_invite_id": person["project_invite_id"]}
                   if "project_scope" in person else {})}

    def _remote_owner_auth(self, raw: str, key: str, record: dict[str, Any], *, tailnet_listener: bool) -> dict[str, Any] | None:
        """원격 요청이 실은 owner 세션 기록이 지금도 자격인가(D510): 다른 기기에서 tailnet 리스너로 Google 로 낸 기록이고(`remote: true` · `listener: "tailnet"` - 이 PC 에서 낸 기록은 원격에서
        읽지 않는다, D508) · 이 요청도 tailnet 리스너를 지났고(`tailnet_listener` - `ingress.via_tailnet_listener`, 사무실 LAN 리스너는 아니다) ·
        스위치가 지금도 열려 있고(`account_login.remote_owner_app`) · owner 의 바인딩이 지금도 그 참조다(`_owner_ref_live`). 그러면 이 PC 의 owner 세션과 같은 `kind: "session"` 이다 -
        원격 owner 층은 없다. `remote: True` 는 감사 · 접속 표시와, 원격 요청을 거절하던 사람 문 둘(`people_api.require_local_owner` · `terminal.api.login_denied`)이 이 세션을 알아보는 표지일 뿐이다."""
        from backend import account_login

        if record.get("remote") is not True or record.get("via") != "google" or "owner_ref" not in record:
            return None
        # tailnet 리스너에서 낸 기록이고 이 요청도 그 리스너를 지났을 때만 - 사무실 LAN 리스너(LP1)로 같은 쿠키를 내밀어도 자격이 아니다(D510)
        if not tailnet_listener or record.get("listener") != "tailnet":
            return None
        if not account_login.remote_owner_app() or not self._owner_ref_live(record.get("owner_ref")):
            return None
        if not self.session(raw):        # 만료 · `last_seen` (10분마다) - 수명(`expires`)은 늘지 않는다
            return None
        return {"kind": "session", "session": key, "remote": True}

    def credentials(self, headers: dict[str, str], *, remote: bool = False, team: bool | None = None,
                    tailnet: str | None = None, local: bool = False, tailnet_listener: bool = False,
                    _snapshot: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """요청의 자격. `remote` 는 LAN · tailnet 리스너가 넘긴 원격 요청(`ingress.is_lan`)이고, `team` 은 사람 여럿 모드다(생략하면 표지를 본다).
        `tailnet` 은 이 요청의 신뢰된 tailnet 로그인(`tailnet_login(scope)`, 한 사람 모드의 비 LAN 요청에서만 잰 값)이다. `local` 은 이 요청이 이 PC 의 전송으로 곧바로 왔는가다 -
        이 PC 의 Google 세션을 **낼 때** 쓰는 판정(`account_login.side(scope)` 가 `LOCAL`: 서버가 본 TCP 상대가 루프백이고 원격 신호 · 전달 흔적이 없다)과 같은 값이어야 한다(`ApiAuth._resolve` 가 잰다).
        넘기지 않으면 거짓이라 이 PC 의 Google 세션은 닫힌 채다.

        - 원격 요청은 사람 여럿 모드에서 **계정 세션 쿠키 하나**만 받는다 - Bearer 토큰은 비교하지도 않고, 토큰 · `local_ui` 세션 쿠키는 읽지도 않는다(LP1 의 선언이 계정 세션 하나로 좁아졌다).
        - 루프백은 토큰(Bearer · 토큰 로그인 세션) · 이 PC 에서 만든 계정 세션(D507 - 공유 모드와 무관) · Google 로 들어온 owner 브라우저 세션을 받는다. 사람 여럿 모드에서는 `local_ui` 세션을 받지 않는다.
        - **이 PC 에서 Google 로 낸 세션(owner 브라우저 세션 · 이 PC 의 계정 세션)은 `local` 일 때만 읽는다**(D508) - 발급이 거절하는 전송(리스너 표식 없는 루프백 밖의 상대 · 전달 흔적이 있는
          요청)이 이미 받은 쿠키를 되써도 자격이 아니다. 판정은 Host 이름이 아니라 전송이라, 주인이 허용 출처에 적은 루프백이 아닌 앱 출처도 루프백 TCP 로 오면 그대로 된다.
        - 계정 기록(`user_id` 가 있는 기록)은 **계정 길로만** 읽는다 - 계정 기록이 `session` 종류로 읽혀 전권이 되는 일이 없다.
        - owner 브라우저 세션(`owner_ref` 가 있는 기록, D507)은 owner 의 바인딩이 지금도 그 참조일 때만 `session` 이다(`_owner_ref_live`). 원격 요청은 읽지 않는다.
        - tailnet 브라우저 세션은 **이 요청이 지금도 그 로그인의 신뢰된 tailnet 요청일 때만** 세션이다(`auth["tailnet"]` 에 로그인을 싣는다). 신뢰 스위치를 껐거나 · 허용 목록에서 빠졌거나 · 로그인이
          다르거나 · Funnel · 다른 프록시 흔적이 있거나 · LAN · 사람 여럿 모드면 자격이 아니고, `tailnet` 을 넘기지 않는 호출자에게도 닫혀 있다."""
        team = self.team_mode() if team is None else team
        if remote:
            raw = self._cookie(headers) if team else None
            peeked = self._peek(raw)
            if peeked is None:
                return None
            if peeked[1].get("user_id") is None:
                return self._remote_owner_auth(raw or "", peeked[0], peeked[1], tailnet_listener=tailnet_listener)
            return self._account_auth(raw or "", peeked[0], peeked[1], remote=True, _snapshot=_snapshot)
        scheme, _, value = headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and self.accepts(value):
            return {"kind": "token"}
        raw = self._cookie(headers)
        peeked = self._peek(raw)
        if peeked is None:
            if raw:
                self.session(raw)            # 예전 동작 그대로 - 만료된 기록은 이 호출이 치운다(쓰기는 낡은 기록이 있을 때만)
            return None
        if peeked[1].get("user_id") is not None:
            return self._account_auth(raw or "", peeked[0], peeked[1], remote=False, _snapshot=_snapshot) if local else None
        if peeked[1].get("remote") is True:
            return None              # 다른 기기의 공유 주소에서 낸 owner 세션(D510)은 이 PC 의 전송에서 읽지 않는다 - 거꾸로의 되쓰기(D508 의 대칭)
        if team and peeked[1].get("local_ui"):
            return None
        if "owner_ref" in peeked[1] and not (local and self._owner_ref_live(peeked[1].get("owner_ref"))):
            return None
        bound = _tailnet_session(peeked[1])
        if bound and (team or tailnet is None or peeked[1].get("tailnet") != tailnet):
            return None
        key = self.session(raw or "")
        if not key:
            return None
        auth = {"kind": "session", "session": key}
        sessions, _ = self._load_sessions(time.time())
        if sessions.get(key, {}).get("local_ui"):
            auth["local_ui"] = True
        if bound:
            auth["tailnet"] = tailnet
        return auth


def tailnet_users() -> frozenset[str]:
    """`NABLA_TRUST_TAILSCALE_USERS` 의 로그인 - 쉼표로 가르고 빈칸을 떼고 빈 줄은 버린다(없음 · 빈 값 · 쉼표뿐은 빈 집합)."""
    return frozenset(u.strip() for u in os.environ.get(TAILNET_USERS_ENV, "").split(",") if u.strip())


def remote_chat_named() -> bool:
    """원격 Chat(D667)의 이름 둘 중 하나라도 빈칸이 아닌 값으로 놓였는가 - 켜려는 뜻만 잰다(값이 바른지는 `chat_engine_remote` 가 본다)."""
    return any(os.environ.get(name, "").strip() for name in REMOTE_CHAT_ENVS)


def tailnet_login(scope: dict[str, Any]) -> str | None:
    """`tailscale serve` 가 루프백으로 넘긴 요청의 tailnet 로그인(D180). 꺼져 있거나 모양이 다르면 None.

    헤더는 루프백의 모든 프로세스가 흉내 낼 수 있다 — 이 신뢰는 D162 의 루프백 모델을 넘지 않는다.
    상대 주소는 서버가 본 TCP 상대여야 한다. uvicorn 의 proxy headers(기본 켬)가 연결 상대를 믿으면(FORWARDED_ALLOW_IPS,
    CLI 기본 127.0.0.1 · ::1) 그것을 tailscale 이 붙인 X-Forwarded-For 로 바꾸므로 신뢰가 닫힌 채로 남는다 — `--no-proxy-headers` 로 띄운다.
    빈 허용 목록은 아무 로그인이나 받지만, 원격 Chat 의 이름을 놓은 판에서는 아무 로그인도 받지 않는다(D667 결정 9, R5 P1).
    """
    global _tailnet_warned, _open_trust_warned
    if os.environ.get(TAILNET_ENV) != "1":
        return None
    if account_login_on():
        # 사람 여럿 모드(D482)에서는 tailnet 헤더 신원이 자격이 아니다 - `ApiAuth` 가 표지로 이 함수를 아예 부르지 않고(스위치를 꺼도 표지는 남는다), 여기는 스위치로 한 번 더 막는다.
        return None
    values: dict[str, list[str]] = {}
    for k, v in scope.get("headers") or []:
        values.setdefault(k.decode("latin-1").lower(), []).append(v.decode("latin-1").strip())
    logins = values.get("tailscale-user-login", [])
    if len(logins) != 1 or not logins[0]:
        return None
    if any(name in _FOREIGN_PROXY or name.startswith(_FOREIGN_PREFIX) for name in values):
        return None
    forwarded = values.get("x-forwarded-for", [])
    try:
        peer = ipaddress.ip_address((scope.get("client") or ("",))[0])
        source = ipaddress.ip_address(forwarded[0]) if len(forwarded) == 1 else None
    except ValueError:
        return None
    if not (getattr(peer, "ipv4_mapped", None) or peer).is_loopback:
        if not _tailnet_warned:
            _tailnet_warned = True
            _log.warning("Tailnet trust ignored a request from a non-loopback client; if the server runs "
                         "behind tailscale serve, start uvicorn with --no-proxy-headers")
        return None
    if source is None or not any(source in net for net in _TAILNET_NETS):
        return None
    allowed = tailnet_users()
    if not allowed and remote_chat_named():
        if not _open_trust_warned:
            _open_trust_warned = True
            _log.warning(OPEN_TRUST_WARNING)
        return None
    if allowed and logins[0] not in allowed:
        return None
    return logins[0]


class _BodyTooLarge(Exception):
    """연결 열쇠 요청의 본문이 `connection_keys.BODY_LIMIT` 를 넘었다(D201)."""


class _ClientGone(Exception):
    """본문을 다 받기 전에 클라이언트가 끊었다(D201)."""


async def _read_body(receive, limit: int) -> bytes:
    """본문 전체를 메모리에 모은다 - 한도를 넘는 청크가 오는 즉시 멈춘다(그 뒤로는 `receive` 를 부르지 않는다). 연결 열쇠는 본문의 `connection` 을 봐야 허용
    여부가 정해지는 라우트(`connection_keys.needs_body`)에서만 이것을 쓴다. 값은 로그에도 예외에도 싣지 않는다."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message.get("type") != "http.request":      # http.disconnect (ASGI 가 http scope 에 보내는 다른 종류는 이것뿐이다)
            raise _ClientGone
        chunk = message.get("body") or b""
        size += len(chunk)
        if size > limit:
            raise _BodyTooLarge
        chunks.append(chunk)
        if not message.get("more_body"):
            return b"".join(chunks)


def _replay(body: bytes, receive):
    """이미 읽은 본문을 앱에 되돌려 주는 `receive` - 첫 호출은 본문 전체 한 덩어리, 그 뒤는 원래 `receive`(연결 끊김 감시 등)로 넘긴다."""
    sent = False

    async def replay() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


def _note_answer(scope: dict[str, Any], conn_id: Any) -> None:
    """연결의 자격(연결 열쇠 · 그 연결의 OAuth 접근 토큰)이 판정을 지난 요청 - 개인 에이전트 깨우기(D499)에 그 연결이 자기 자격으로 불렀다고 알린다
    (`WakeService.note_answer`, 설계 §9.9 의 `Answered`). 판정이 끝난 뒤의 부수 호출이라 판정 · 응답을 바꾸지 않는다: 서비스는 막지 않고 기록을 스레드로 넘기며,
    깨우기가 없는 앱(시험 앱)이면 아무것도 하지 않고, 신호의 실패는 경고 한 줄로 접는다. 깨운 적이 없거나 이미 답한 연결이면 `pa_wake.note_answer` 가 쓰지 않는다."""
    try:
        wake = getattr(getattr(scope.get("app"), "state", None), "pa_wake", None)
        if wake is not None:
            wake.note_answer(conn_id)
    except Exception as exc:  # noqa: BLE001 - 깨우기의 기록이 자격 판정을 깨지 않는다
        _log.warning("A wake answer could not be signalled (%s)", type(exc).__name__)


class ApiAuth:
    """HTTP API·문서와 모든 WS 의 자격을 accept 전에 판정하는 순수 ASGI 미들웨어.

    HTTP 에는 토큰·세션 말고 연결 열쇠(`X-Nabla-Connection-Key`, D201)가 하나 더 있다 - 열쇠는 자기 연결의 문(`connection_keys.ROUTES`)만 열고 사람의 허락
    (`require_human`)은 지나지 못한다. WebSocket 은 열쇠를 보지 않는다.

    **LAN 요청(`ingress.is_lan`, LP1)은 이 PC 의 자격을 하나도 받지 못한다.** 순서는 (0) 위조 거절(`ingress.refusal` - 지우고 계속하지 않는다) → (1) 자격 계산 -
    LAN 이면 토큰 · 세션(`local_ui` 포함) · 승인 키 · 기억 키 · 연결 열쇠 · tailnet 을 모두 건너뛴다 → (2) `exempt` - LAN 은 로그인 복구 입구(상태 · 로그인 · bootstrap ·
    로그아웃)와 OPTIONS 만 남고, 앞의 둘은 라우트가 403 으로 닫는다. LAN 표식이 붙은 요청은 `/api` 밖(`/health`)도 보지 못한다.
    LAN 이 아닌 요청에만 있는 면제 입구는 셋이 더 있다 — 터미널 턴 훅(자기 열쇠) · 원격 MCP OAuth 의 공개 입구(`remote_oauth` 일 때, `mcp_oauth_api.public_request`) ·
    앱 로그인 콜백(`APP_SIGN_IN_CALLBACK` — `state` 하나). 셋 다 LAN 에서는 면제하지 않는다.

    **LP2(D482)가 (1) 을 "사람 여럿 모드(`team_mode`)의 원격 요청은 계정 세션 하나" 로 좁힌다.** 계정 로그인 설정이 없는 한 사람 모드는 바이트 단위로 그대로다(설정이 있으면 이 PC 의 Google
    로그인이 열리고 그 세션도 아래 계정 문 · owner 세션 규칙을 따른다, D507). 사람 여럿 모드에서는: 표식 없이 전달 흔적만 있는 요청은
    403 `Use the shared address`, D180 tailnet 헤더 인증은 HTTP · WS 모두 꺼진다. **`tailnet` 로그인 머리(`Tailscale-User-Login` · `X-Nabla-Tailnet-Login`)는 어떤 자격도 주지 못한다 - 보조 신호다.**
    그리고 `account` 자격은 명시적 능력 표로 가른다(Viewer 읽기, Editor 읽기+실행, 다른 기기의 Owner 계정은 기존 LP2 범위 - 이 PC 에서 Google 로 들어온 owner 는 계정이 아니라 owner 브라우저 세션이다, D507). 표 밖 HTTP 는 403 이고 문장은 `route_capabilities.refusal` 이 고른다(Viewer 는 화면과 같은 Viewer 의 말, 그 밖은 `Not available on the shared network yet`), 어떤 WS 도 1008 이다. 로컬 실행은 PC 주인만이다. 계정 세션 쿠키가 요청의 분류와 같은 쪽에서
    만든 것인지는 `AuthStore.credentials` 가 본다. 시작과 콜백(`/api/auth/google/start` · `/api/auth/callback`), 데스크톱 창의 가져가기(`/api/auth/google/handoff`, D506)는 로그인 그 자체라 자격 없이 닿는다(라우트가 꺼짐이면 404)."""

    def __init__(self, app, *, store: AuthStore):
        self.app = app
        self.store = store

    def _resolve(self, headers: dict[str, str], scope: dict[str, Any], lan: bool) -> tuple[dict[str, Any] | None, bool, bool, str | None, int | None]:
        """`(자격, 사람 여럿 모드인가, 표식 없는 전달 요청인가, 신뢰된 tailnet 로그인, 같은 스냅샷의 활성 좌석 수)`. 파일을 만지므로 이벤트 루프 밖에서 한 번에 부른다. 한 사람 모드의 LAN 요청은 세션 파일도 건드리지 않는다
        (`last_seen` 쓰기 포함). tailnet 로그인(D180)은 한 사람 모드의 비 LAN 요청에서만 재고, tailnet 브라우저 세션도 같은 값일 때만 자격이다(`AuthStore.credentials`).
        이 PC 의 Google 세션을 읽어도 되는 전송인가(`local`)는 발급과 **같은 판정**(`account_login.side`)으로 잰다 - HTTP 와 WS 가 이 한 곳을 지난다(D508)."""
        from backend import account_login                    # 늦게 읽는다 - account_login 이 이 모듈을 먼저 읽는다

        team = self.store.team_mode()
        device = ingress.device(scope)
        if device is not None:                                # 본인의 다른 컴퓨터(D883) - 승인은 넘긴 쪽(`HostTunnelRunner._own_device`)이 방금 보았다. 머리의 쿠키 · 토큰은 읽지 않는다
            return {"kind": "device", "label": device.label}, team, False, None, None
        if ingress.is_relay(scope):
            seats: dict[str, Any] = {}
            return self.store.relay_credentials(headers, _snapshot=seats), team, False, None, seats.get("active_seats")
        if team and not lan and ingress.forwarded_trace(scope):
            return None, team, True, None, None
        if lan and not team:
            return None, team, False, None, None
        login = None if lan or team else tailnet_login(scope)
        local = not lan and account_login.side(scope) == account_login.LOCAL
        snapshot: dict[str, Any] = {}
        # 다른 기기의 owner 세션(D510)은 tailnet 리스너를 지난 요청에서만 읽는다 - 설정(`NABLA_LAN_MODE=tailnet`)과 리스너의 표식으로 잰다(`ingress.via_tailnet_listener`)
        auth = self.store.credentials(headers, remote=lan, team=team, tailnet=login, local=local,
                                      tailnet_listener=lan and ingress.via_tailnet_listener(scope), _snapshot=snapshot)
        return auth, team, False, login, snapshot.get("active_seats")

    @staticmethod
    async def _refuse(
        kind: str,
        scope: dict[str, Any],
        receive,
        send,
        detail: str,
        status: int = 403,
        *,
        refused: str | None = None,
        headers: dict[str, str] | None = None,
        error_code: str | None = None,
    ) -> None:
        """HTTP 는 JSON 오류로, WS 는 accept 전에 닫아 handshake 를 거절한다. `refused` 는 자격은 있으나 이 설치가 세션 자체를 닫은 까닭(D548)이다 - 상태(`/api/auth/status`)의
        `refused` 와 같은 낱말로 본문에 실어 열린 화면이 그 답을 로그인 다시 확인의 길로 보낸다. `error_code` 를 주면 조직의 `error` 도 싣는다(D898)."""
        if kind == "websocket":
            msg = await receive()
            if msg.get("type") == "websocket.connect":
                await send({"type": "websocket.close", "code": 1008})
            return
        from starlette.responses import JSONResponse

        body: dict[str, Any] = {"detail": detail}
        if error_code:
            body["error"] = {"code": error_code, "message": detail}
        if refused:
            body["refused"] = refused
        await JSONResponse(body, status_code=status, headers=headers or None)(scope, receive, send)

    async def __call__(self, scope: dict[str, Any], receive, send) -> None:
        kind = scope.get("type")
        if kind not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        lan = ingress.is_lan(scope)
        protected = kind == "websocket" or path == "/api" or path.startswith("/api/") or path in {
            "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
        if not protected:
            if lan:
                # 리스너는 /api 밖(인증 없는 /health 가 데이터 뿌리 · pid · 커밋을 돌려준다)을 넘기지 않는다. 백엔드도 같은 선을 긋는다.
                await self._refuse(kind, scope, receive, send, ingress.NOT_FOUND, 404)
                return
            # 사람 여럿 모드: 표식 없이 전달 흔적이 있는 요청은 `/api` 밖(데이터 뿌리 · pid · 커밋을 돌려주는 `/health`)도 닫는다(설계 §3.4). 흔적이 없는 요청은 표지 파일을 보지 않는다.
            if ingress.forwarded_trace(scope):
                from starlette.concurrency import run_in_threadpool

                if await run_in_threadpool(self.store.team_mode):
                    await self._refuse(kind, scope, receive, send, ingress.SHARED_ADDRESS)
                    return
            await self.app(scope, receive, send)
            return
        if lan and not ingress.is_relay(scope) and ingress.device(scope) is None:
            why = ingress.refusal(scope)
            if why:
                await self._refuse(kind, scope, receive, send, why)
                return
        headers = {}
        for k, v in scope.get("headers", []):
            headers.setdefault(k.decode("latin-1").lower(), v.decode("latin-1"))
        # 파일 락·원자 쓰기는 이벤트 루프 밖으로 보낸다. 한 사람 모드의 LAN 요청은 세션 파일도 건드리지 않는다(last_seen 쓰기 포함).
        from starlette.concurrency import run_in_threadpool

        auth, team, forwarded, login, active_seats = await run_in_threadpool(self._resolve, headers, scope, lan)
        if forwarded:
            # 사람 여럿 모드: 표식 없는 전달 · 신원 흔적(옛 `tailscale serve → 5173 dev 서버` 길 등)은 자격을 보기 전에 닫는다.
            await self._refuse(kind, scope, receive, send, ingress.SHARED_ADDRESS)
            return
        # 노드 키는 발급한 노드의 요청 생성·자기 요청 읽기만 된다. 허락·목록·다른 API에는 쓸 수 없다.
        manager = getattr(scope.get("app").state, "manager", None) if scope.get("app") else None
        approvals = getattr(manager, "approvals", None)
        key_context = approvals.key_context(headers.get("x-nabla-approval-key", "")) if approvals and not lan else None
        if not auth and key_context and kind == "http":
            if scope.get("method") == "POST" and path in {"/api/approvals", "/api/approvals/keys", "/api/approvals/keys/revoke"}:
                auth = {"kind": "approval_key"}
            elif scope.get("method") == "GET" and re.fullmatch(r"/api/approvals/[a-f0-9]{32}", path):
                try:
                    item = approvals.get(path.rsplit("/", 1)[-1])
                    if approvals.owns_request(headers.get("x-nabla-approval-key", ""), item["id"]):
                        auth = {"kind": "approval_key"}
                except KeyError:
                    pass
        # 기억 열쇠(D175)는 Nabla 가 띄운 에이전트 세션의 것이다 — `/api/memory` 아래만 열고(열쇠 발급은 빼고) 그 세션의 문맥을 싣는다.
        memory_keys = getattr(manager, "memory_keys", None) if manager is not None else None
        memory_ctx = memory_keys.context(headers.get("x-nabla-memory-key", "")) if memory_keys and not lan else None
        if (not auth and memory_ctx and kind == "http" and path != "/api/memory/keys"
                and (path == "/api/memory" or path.startswith("/api/memory/"))):
            auth = {"kind": "memory_key", "memory": memory_ctx}
        method = scope.get("method", "")
        # 연결 열쇠(D201) - 위 자격이 하나도 없을 때만 본다. 열쇠는 자기 연결의 문(`connection_keys.ROUTES`)만 열고 그 밖은 403 이다. 열쇠가 틀렸거나 거둬졌으면
        # (회전 · 철회 · 철회된 연결 · 다시 만든 연결) 자격이 없는 것과 같다 - 아래의 tailnet / 401 길이 그대로 간다. 헤더 값은 어디에도 싣지 않는다.
        # LAN 요청에서는 열쇠가 자격이 아니다(연결은 이 PC 안의 에이전트 · CLI 의 것이다) - 그래서 본문 버퍼(`_read_body`)도 돌지 않는다.
        connection_key = headers.get("x-nabla-connection-key", "") if kind == "http" and not auth and not lan else ""
        connection_key_stamp = None
        credential_recheck = None
        if connection_key:
            from starlette.responses import JSONResponse

            from backend import connection_keys

            from backend import optional_modules

            # 원격 MCP 의 OAuth 토큰(D553)은 MCP 처리 코드가 있는 설치에만 있다 - 없는 설치(공개판, D663)에서는 모든 열쇠가 연결 열쇠이고 그 판정 그대로다
            oauth_scopes = (importlib.import_module("backend.mcp.oauth_scopes") if optional_modules.present("backend.mcp.oauth_scopes") else None)
            oauth_shaped = oauth_scopes is not None and connection_key.startswith(oauth_scopes.ACCESS_PREFIX)
            oauth_principal = None
            if oauth_shaped:
                from backend import mcp_oauth

                if getattr(getattr(scope.get("app"), "state", None), "remote_oauth", False):
                    oauth_principal, oauth_unreadable = await run_in_threadpool(mcp_oauth.verify_checked, connection_key)
                    if oauth_unreadable:
                        await JSONResponse(
                            {"detail": "OAuth token verification is temporarily unavailable"},
                            status_code=503,
                        )(scope, receive, send)
                        return
                conn = oauth_principal["connection"] if oauth_principal else None
            else:
                conn = await run_in_threadpool(connection_keys.verify, connection_key)
                if conn is not None:
                    connection_key_stamp = connection_keys.stamp_for_verified(conn, connection_key)
            if conn is not None:
                found = connection_keys.dispatched_route(scope)
                context_route = method == "GET" and path == "/api/mcp-oauth/context"
                if oauth_principal and not context_route and not oauth_scopes.permits(found, oauth_principal):
                    await JSONResponse({"detail": "Insufficient OAuth scope"}, status_code=403)(scope, receive, send)
                    return
                body = None
                if connection_keys.needs_body(found):
                    # 본문의 `connection` 을 봐야 허용 여부가 정해지는 라우트 - 한도까지만 읽고, 앱에는 읽은 본문을 되돌려 준다.
                    try:
                        body = await _read_body(receive, connection_keys.BODY_LIMIT)
                    except _ClientGone:
                        return
                    except _BodyTooLarge:
                        await JSONResponse({"detail": "The request body is too large"}, status_code=413)(scope, receive, send)
                        return
                    receive = _replay(body, receive)
                query_bytes = scope.get("query_string", b"")
                detail = None if oauth_principal and context_route else connection_keys.authorize(found, query_bytes, conn, body)
                if detail:
                    await JSONResponse({"detail": detail}, status_code=403)(scope, receive, send)
                    return
                if oauth_principal:
                    auth = {"kind": "oauth", "connection": conn["id"], "tools": oauth_principal["tools"], "can": conn.get("can"),
                            "scope": oauth_principal["scope"], "resource": oauth_principal["resource"]}
                    if oauth_principal.get("person"):
                        auth["person"] = oauth_principal["person"]         # 앱 자리(D753) - 게이트웨이가 그 사람의 줄로 연다
                    if context_route and oauth_principal.get("missing"):
                        auth["missing"] = oauth_principal["missing"]       # 이 로그인에 없던 도구(D793) - 게이트웨이가 앱에 허락을 더 받게 한다
                    if context_route and oauth_principal.get("engine_binding"):
                        auth["engine_binding"] = oauth_principal["engine_binding"]
                        auth["engine_operations"] = oauth_principal["engine_operations"]
                        auth["engine_app"] = oauth_principal["engine_app"]
                    app_ref = scope.get("app")

                    def _recheck_oauth(_key=connection_key, _found=found, _qs=query_bytes, _body=body,
                                       _ctx=context_route, _scopes=oauth_scopes, _app=app_ref):
                        if not getattr(getattr(_app, "state", None), "remote_oauth", False):
                            return 401, "Invalid OAuth token"
                        live_principal, live_unreadable = mcp_oauth.verify_checked(_key)
                        if live_unreadable:
                            return 503, "OAuth token verification is temporarily unavailable"
                        if not live_principal:
                            return 401, "Invalid OAuth token"
                        if not _ctx and not _scopes.permits(_found, live_principal):
                            return 403, "Insufficient OAuth scope"
                        if not _ctx:
                            err = connection_keys.authorize(_found, _qs, live_principal["connection"], _body)
                            if err:
                                return 403, err
                        return None

                    credential_recheck = _recheck_oauth
                else:
                    auth = {"kind": "connection", "connection": conn["id"]}

                    def _recheck_key(_key=connection_key, _found=found, _qs=query_bytes, _body=body):
                        live_conn = connection_keys.verify(_key)
                        if live_conn is None:
                            return 401, "Authentication required"
                        err = connection_keys.authorize(_found, _qs, live_conn, _body)
                        if err:
                            return 403, err
                        return None

                    credential_recheck = _recheck_key
                _note_answer(scope, conn["id"])
            elif oauth_shaped:
                # 실패한 OAuth를 쿠키나 tailnet 자격으로 다시 해석하지 않는다.
                await JSONResponse({"detail": "Invalid OAuth token"}, status_code=401)(scope, receive, send)
                return
        if auth and auth.get("local_ui"):
            from backend.http_guard import local_ui_verdict

            why = local_ui_verdict(scope, headers)
            if why:
                # 쿠키를 자격으로 쓰지 않는다. 로그인·상태·로그아웃은 복구하고 보호 API 는 401 로 돌아간다.
                auth = None
        if not auth and login:
            # 토큰·세션이 먼저다. opt-in tailnet 신원은 HTTP 와 WS 에 같이 적용한다(D180). LAN 요청은 tailnet 신원도 받지 못하고, 사람 여럿 모드에서는 D180 자체가 꺼진다(`_resolve` 가 재지 않는다).
            auth = {"kind": "tailnet", "login": login}
        if auth and auth.get("kind") == "device":
            # 본인의 다른 컴퓨터(D883)는 이름을 적은 길만 연다. 로그인 입구도 WS 도 그 밖이다
            from backend import connection_keys, route_capabilities

            if kind == "websocket" or not route_capabilities.device_route_allowed(connection_keys.dispatched_route(scope)):
                await self._refuse(kind, scope, receive, send, route_capabilities.NOT_FROM_COMPUTER)
                return
        refused = None                                  # 자격은 있으나 이 설치가 닫은 세션의 까닭 - 로그인 입구에서만 상태(`nabla_refused`)가 말한다
        if auth and auth.get("kind") == "account":
            # 실제 디스패치 템플릿과 현재 사람 역할로 판정한다. GET 이라도 폴더·키·Probe 는 host 다. 표 밖은 기본 거절이며 WS 의 기존 경계도 유지한다.
            # OPTIONS 는 어떤 라우트도 돌리지 않는 사전 흐름이라 이 문 밖이다(CORS 미들웨어가 답한다).
            from backend import connection_keys, route_capabilities

            if kind == "websocket":
                await self._refuse(kind, scope, receive, send, route_capabilities.NOT_ON_SHARED)
                return
            if method != "OPTIONS":
                # Free 설치(D548 · D702)는 초과 좌석 멤버의 계정 세션을 요청마다 닫는다 - 멤버 바인딩을 확인한 같은 사람 파일 스냅샷의 좌석 수(`active_seats`)로 판정해
                # 방금 제거된 멤버의 요청이 감소한 좌석 수와 조합돼 통과하지 못하게 한다. 로그인 입구(`LOGIN_ENTRANCES`)만 자격 없이 지나게 두어 상태가 거절을 말한다.
                def _member_allowed() -> bool:
                    provider = owner_identity.current()
                    if active_seats is not None:
                        try:
                            return provider.member_allowance(self.store.root, active_seats=active_seats).allowed
                        except TypeError:
                            pass
                    return provider.member_allowance(self.store.root).allowed

                def _access_ver() -> str | None:
                    fn = getattr(owner_identity.current(), "access_version", None)
                    return fn(self.store.root, auth) if callable(fn) else None

                if auth.get("access_role") != "owner" and not await run_in_threadpool(_member_allowed):
                    if (method, path) not in LOGIN_ENTRANCES:
                        ver = await run_in_threadpool(_access_ver)
                        lost_hdrs = {"X-Nabla-Access-Lost": "1", "X-Nabla-Access-Lost-Code": owner_identity.NEEDS_PRO,
                                     **({"X-Nabla-Access-Version": ver} if ver else {})}
                        await self._refuse(kind, scope, receive, send, route_capabilities.MEMBERS_NEED_PRO,
                                           refused=owner_identity.NEEDS_PRO, headers=lost_hdrs)
                        return
                    auth, refused = None, owner_identity.NEEDS_PRO
                else:
                    found = connection_keys.dispatched_route(scope)
                    if (not route_capabilities.account_route_allowed(found, access_role=auth.get("access_role"))
                            or auth.get("relay") and not route_capabilities.relay_route_allowed(found)
                            or "project_scope" in auth and (found[0], found[1]) not in PROJECT_GUEST_ROUTES):
                        row = route_capabilities.lookup(found)
                        lost_hdrs = None
                        if auth.get("access_role") == "viewer" and row is not None and row.capability == route_capabilities.RUN.capability:
                            ver = await run_in_threadpool(_access_ver)
                            lost_hdrs = {"X-Nabla-Access-Lost": "1", "X-Nabla-Access-Lost-Code": "role_reduced",
                                         **({"X-Nabla-Access-Version": ver} if ver else {})}
                        # 이미 거절한 Viewer 에게만 새 조직 프로젝트의 오류 꼴을 싣는다(D898).
                        code = "viewer_only" if lost_hdrs and (found[0], found[1]) in route_capabilities.ORG_PROJECT_WRITES else None
                        await self._refuse(kind, scope, receive, send, route_capabilities.refusal(found, auth.get("access_role")),
                                           headers=lost_hdrs, error_code=code)
                        return
                    row = route_capabilities.lookup(found)
                    if row is not None and row.local_runner:
                        # run 능력은 남의 PC 실행 허락이 아니다(PRD §5.3). 공유 러너 정책을 제공하기 전까지 기본 PC 주인 전용을 지킨다.
                        await self._refuse(kind, scope, receive, send, route_capabilities.LOCAL_RUNNER_REQUIRED)
                        return
        scope.setdefault("state", {})["nabla_auth"] = auth
        if connection_key_stamp:
            scope["state"]["nabla_connection_key_stamp"] = connection_key_stamp
        if credential_recheck is not None:
            scope["state"]["nabla_recheck"] = credential_recheck
        if refused:
            scope["state"]["nabla_refused"] = refused
        # 터미널 턴 훅은 라우트가 자기 열쇠(`X-Nabla-Hook-Key`)를 따로 보는 입구다. LAN 요청에서는 그 열쇠도 자격이 아니므로 면제하지 않는다.
        # 앱 로그인의 루프백 콜백(Apps — agent-apps-gallery PRD §6.2)도 같다 — 제공자의 창은 앱과 남남인 웹 칸 프로필이라 세션 쿠키가 없고, 라우트가 서버 메모리의
        # `state`(한 번 쓰기 · 10 분)로만 확인한다. LAN 요청에서는 면제하지 않는다(401).
        # 계정 로그인의 시작 · 콜백 · 창의 가져가기(D506)는 로그인 그 자체라 자격 없이 닿는다(그 쪽에서 계정 로그인이 닫혀 있으면 라우트가 404 로 닫는다).
        remote_oauth = bool(scope.get("app") and getattr(scope["app"].state, "remote_oauth", False))
        # 원격 OAuth 의 공개 입구 판정은 그것이 켜진 앱에서만 읽는다 — MCP 처리 코드가 없는 설치(공개판)는 그 모듈을 import 할 수 없다(2026-11-14 결정)
        if remote_oauth:
            from backend.mcp_oauth_api import public_request
        # 설계 어시스턴트의 모델 중계(D673 - `backend/del_relay.py`)도 자기 문을 본다 - 엔진의 Codex 가 Nabla 가 낸 짧은 토큰(`Authorization: Bearer ndr_…`)만 싣고,
        # 처리기가 이 PC 의 루프백 · 살아 있는 토큰 · 그 토큰을 낸 연결을 잰다. 토큰은 그 길 둘만 연다. LAN 요청에서는 면제하지 않는다(401)
        exempt = kind == "http" and (method == "OPTIONS" or (not lan and remote_oauth and public_request(method, path)) or
            (method, path) in LOGIN_ENTRANCES or
            (method == "POST" and not lan and re.fullmatch(r"/api/terminals/[^/]+/turn", path)) or
            (method == "GET" and not lan and path == APP_SIGN_IN_CALLBACK) or
            (method == "GET" and not lan and path == PLAN_SIGN_IN_CALLBACK) or
            (not lan and (method, path) in DEL_RELAY_ENTRANCES))
        if auth or exempt:
            from backend import audit

            context = audit.bind(auth)
            access = local_decision_access.set(
                bool(auth and auth.get("kind") in ("session", "token") and not auth.get("remote") and not auth.get("tailnet")
                     and not lan and not ingress.forwarded_trace(scope) and ingress.peer(scope) in ("127.0.0.1", "::1")))
            person = local_decision_session.set(local_decision_access.get() and auth.get("kind") == "session")
            try:
                await self.app(scope, receive, send)
            finally:
                local_decision_session.reset(person)
                local_decision_access.reset(access)
                audit.reset(context)
        elif kind == "websocket":
            msg = await receive()
            if msg.get("type") == "websocket.connect":
                await send({"type": "websocket.close", "code": 1008})
        else:
            from starlette.responses import JSONResponse

            response = JSONResponse({"detail": "Authentication required"}, status_code=401,
                                    headers={"WWW-Authenticate": 'Bearer realm="nabla"'})
            await response(scope, receive, send)

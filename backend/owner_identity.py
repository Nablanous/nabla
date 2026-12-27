"""이 PC 의 주인 · 사람 · 접속 표시를 코어 인증이 묻는 한 자리(리팩터 A1) - 프로토콜과 한 사람 기본값.

코어 인증(`api_auth` · `auth_api` · `account_login` · `account_run_scope` · `audit_api`)과 `main` 은 사람 파일(`people`) · 사람 관리 라우트(`people_api`) ·
접속 표시(`presence`)를 import 하지 않고 이 모듈만 부른다. 그 셋은 공개(OSS)판에서 빠지는 팀 모듈(LP2, D482)이다 - `scripts/check_import_boundaries.py` 가 지킨다.

- **팀 구현**(`people_api.TEAM`)은 `people_api` 가 import 될 때 `register` 로 붙는다. 코어는 그 모듈을 이름으로만 부른다(`current` 가 처음 불릴 때 한 번 -
  `memory.policy.load_shared` 와 같은 꼴). 팀 모듈이 있는 설치의 판정 · 응답은 이 이음매를 두기 전과 같다.
- **한 사람 기본값**(`SingleOwner`)은 팀 모듈이 없을 때의 답이다. 이 PC 의 주인 한 사람이 토큰 · 이 PC 의 브라우저 세션으로 들어오고 다른 사람은 없다: owner 의 정체(`owner`)를 모르니
  계정 세션은 하나도 자격이 아니고, Google 로그인은 닫히고(`accounts` 거짓), 사람 관리 · 접속 표시 · 공유 끝내기는 없다(404). 빈 사람 파일(`directory`)과 빈 접속 표시(`presence`)가
  같은 물음에 "아무도 없다" 로 답한다 - 파일은 만들지 않는다.
- **멤버를 들일 수 있는가와 좌석**(`member_allowance` → `MemberAllowance`)은 Nabla Pro 의 문(D548)이다. 코어는 라이선스 파일을 읽지 않고 이 물음 하나로 묻는다 - 팀 구현은 비공개
  `tenancy_license` 로 답하고(Pro 면 그 라이선스의 좌석 수) 한 사람 기본값은 언제나 `NO_MEMBERS` 다. 좌석을 세는 일은 코어의 몫이다 - 사람을 활성으로 바꾸는 트랜잭션 안에서
  (`Directory.admit`) 활성 멤버 수를 상한에 견주므로 마지막 좌석을 두 로그인이 같이 차지하지 못한다. owner 자신의 Google 로그인(D507 · D510)은 이 물음과 무관하다.
- 메일 · 이름 · 사진 · 시각의 값 도우미와 사람 판정의 예외(`Refused` · `PeopleError`)는 여기가 정본이다. 코어의 Google 로그인(`account_login`)이 쓰고 `people` 은 같은 이름을 다시 내보낸다.

팀 모듈이 빠졌는지는 그 모듈 이름을 단 `ModuleNotFoundError` 로만 가른다 - 팀 모듈 안의 다른 import 실패는 감추지 않는다.
"""
from __future__ import annotations

import importlib
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

TEAM_MODULE = "backend.people_api"
# 팀 구현이 기대는 모듈 - 이 가운데 하나가 없는 설치(공개판)는 한 사람 기본값이다(라이선스 판정 `tenancy_license` 도 팀 구현의 것이다, D548)
TEAM_MODULES = frozenset({"backend.people", "backend.people_api", "backend.presence", "backend.tenancy_license", "backend.tenancy_account"})
OWNER_EMAIL_ENV = "NABLA_OWNER_EMAIL"
DEFAULT_OWNER_NAME = "Owner"
NAME_MAX = 80
EMAIL_MAX = 254
PICTURE_MAX = 2048

# 로컬 파트는 넓게(`+` · `.` · `'` …), 도메인은 ASCII 라벨 둘 이상. 따옴표 · 공백 · 쉼표 · 꺾쇠는 받지 않는다.
_EMAIL = re.compile(r"[^@\s,;<>()\[\]\\\"]{1,64}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
_SPACES = re.compile(r"\s+")
# Google 사진 호스트(`googleusercontent.com` 과 그 아래)의 https 주소 - 호스트 자리에 사용자 정보 · 다른 포트가 들 수 없고, 경로에는 역슬래시 · 공백 · 따옴표 · 꺾쇠가 없다.
# 글자는 ASCII 만이다(`re.ASCII` - 없으면 대소문자 무시가 `ſ` · `K`(켈빈) 같은 글자를 라틴 글자로 받는다).
# 화면의 `safePicture`(frontend/src/features/profile/profile.js)보다 좁다 - 여기를 지난 주소는 그쪽도 지난다.
_PICTURE = re.compile(r"https://(?:[a-z0-9-]+\.)*googleusercontent\.com(?::443)?/[A-Za-z0-9._~%!$&()*+,;=:@/?#-]*", re.IGNORECASE | re.ASCII)

Owner = tuple[str, str]                          # (owner id, owner 메일)
NEEDS_PRO, NO_SEAT = "needs_pro", "no_seat"      # Pro 의 문이 로그인을 거절하는 두 까닭(D548) - 화면 코드(`#login-error=`)로도 이 이름 그대로 나간다


@dataclass(frozen=True)
class MemberAllowance:
    """멤버(owner 가 아닌 사람)를 들일 수 있는가와 그 좌석 - D548 · D702 에 정체의 이음매가 내는 답.
    팀 모듈이 없는 공개판(`SingleOwner`)과 초과 좌석 Free 는 `NO_MEMBERS`, 공식 Free(활성 멤버 <= 1)는 `MemberAllowance(True, 1, pro=False)`,
    Pro 는 그 라이선스의 좌석 수와 `pro=True` 다(`seats` 가 None 이면 상한이 없다 - 시험 · 직접 부르는 쪽의 기본값 `UNLIMITED`).
    좌석은 활성 멤버(owner 는 세지 않는다)의 수에 견주고, 세는 일은 사람을 활성으로 바꾸는 트랜잭션 안에서 한다(`Directory.admit`)."""

    allowed: bool
    seats: int | None = None
    pro: bool = False

    def __post_init__(self) -> None:
        if not self.allowed and (self.seats is not None or self.pro):
            raise ValueError("A closed allowance has no seats")


NO_MEMBERS = MemberAllowance(False)
UNLIMITED = MemberAllowance(True, None, pro=True)
AllowanceSource = MemberAllowance | Callable[[int, float], MemberAllowance]


class PeopleError(Exception):
    """호출자에게 돌려줄 오류 - `status` 와 영어 문장 하나. 값(메일 · 이름)은 문장에 싣지 않는다."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


class Refused(Exception):
    """로그인 판정이 거절한 까닭(`not_invited` · `removed` · `invite_expired` · `google_sub_mismatch` - 메일은 맞지만 이미 다른 Google 계정에 묶여 있다 · `not_allowlisted` - 허용 목록이 들인 사람인데
    목록에서 빠졌다 · `needs_pro` - Free 설치라 owner 가 아닌 사람은 들어오지 못한다 · `no_seat` - 좌석이 다 차 새 사람이 활성이 되지 못한다, D548). 화면에는 Pro 의 두 까닭만 그 이름으로
    (`code`), 나머지는 모두 `not_invited` 로 나가고 감사에는 이 까닭만 남는다."""

    SHOWN = frozenset({NEEDS_PRO, NO_SEAT})

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason

    @property
    def code(self) -> str:
        """화면으로 나가는 코드 - 초대 · 바인딩의 까닭은 전부 `not_invited` 로 뭉친다(초대받지 않은 사람이 기록의 상태를 알아내지 못하게)."""
        return self.reason if self.reason in self.SHOWN else "not_invited"


# ── 값 도우미 ───────────────────────────────────────────────────────────────────────────────────
def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize_email(value: Any) -> str | None:
    """앞뒤 공백을 걷고 소문자로 접은 메일. 모양이 아니면 None. 점 · `+` 는 풀지 않는다."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    return text if len(text) <= EMAIL_MAX and _EMAIL.fullmatch(text) else None


def clean_name(value: Any) -> str:
    """표시 이름 - 공백 덩어리는 한 칸으로, 제어 문자 · 서식 문자(RTL 덮어쓰기 포함)는 걷고, 80자로 자른다. 판정에는 쓰지 않는 글이다."""
    if not isinstance(value, str):
        return ""
    text = "".join(ch for ch in _SPACES.sub(" ", value) if ch.isprintable())
    return text.strip()[:NAME_MAX]


def clean_picture(value: Any) -> str:
    """Google 프로필 사진 주소 - `_PICTURE` 꼴이고 2048자 이하일 때만 그대로, 아니면 빈 글(화면은 머리글자를 그린다). 표시용이다 - 어떤 판정에도 쓰지 않는다."""
    return value if isinstance(value, str) and len(value) <= PICTURE_MAX and _PICTURE.fullmatch(value) else ""


def owner_email() -> str:
    """`NABLA_OWNER_EMAIL` 을 접은 값. 비었거나 메일 모양이 아니면 빈 문자열(owner 로 들어오는 길이 닫힌다)."""
    return normalize_email(os.environ.get(OWNER_EMAIL_ENV)) or ""


# ── 프로토콜 ──────────────────────────────────────────────────────────────────────────────────────
class Directory(Protocol):
    """한 데이터 뿌리의 사람 파일 - 계정 세션의 자격과 Google 로그인의 판정이 묻는다(팀 구현은 `people.PeopleStore`)."""

    def exists(self) -> bool:
        """이 뿌리에 사람 파일이 있는가 - 기동이 owner 의 바인딩을 맞출지 가른다."""

    def person(self, user_id: str, owner: Owner | None) -> dict[str, Any] | None:
        """그 사람이 **지금도** 들어올 수 있으면 `{id, access_role, name, email, binding_ref}`, 아니면 None."""

    def owner_summary(self, owner: Owner | None) -> dict[str, str]:
        """owner 의 `{id, email, name}` - 상태 응답이 이 PC 앞의 owner 를 사람으로 보일 때 쓴다."""

    def display_name(self, user_id: str, owner: Owner | None) -> str | None:
        """감사 원장의 id 에 붙일 이름 - 모르는 id 는 None."""

    def admit(self, *, iss: str, google_sub: str, supabase_user_id: str, email: str, name: str, owner: Owner, tailnet: str | None,
              invite_hash: str | None = None, allowance: AllowanceSource = UNLIMITED) -> dict[str, Any]:
        """검증을 마친 Google 신원이 들어올 수 있는가 - 들어오면 사람(`{id, access_role, …, joined, rebound, binding_ref}`), 아니면 `Refused`.
        `allowance` 는 `MemberAllowance` 값 또는 사람 파일 잠금 안에서 `(활성 멤버 수, 시각)` 으로 `Identity.member_allowance` 를 다시 재는 함수다(D548 · D702):
        들이지 않는 설치(초과 좌석 Free · 공개판)에서 owner 가 아닌 사람은 `Refused("needs_pro")`, 좌석이 다 찬 설치에서 새로 활성이 될 사람은 `Refused("no_seat")` 이고
        둘 다 아무것도 쓰지 않는다 - 이미 활성인 사람의 로그인은 좌석을 보지 않는다."""

    def sync_owner(self, email: str) -> bool:
        """owner 메일이 바뀌었으면 바인딩을 버린다 - 버렸으면 True."""

    def remove_everyone(self) -> list[str]:
        """공유 끝내기 - 초대와 멤버를 모두 뺀다. 바뀐 id 목록."""


class Presence(Protocol):
    """한 데이터 뿌리의 접속 표시(메모리) - 코어는 빼기와 비우기만 부른다."""

    def forget(self, user_id: str) -> None: ...

    def clear(self) -> int: ...


class Identity(Protocol):
    """코어가 묻는 정체의 구현 하나 - 팀 구현(`people_api.TEAM`) 또는 한 사람 기본값(`SingleOwner`)."""

    #: 사람 파일이 있어 Google 계정 로그인 · 계정 세션을 받을 수 있는가
    accounts: bool

    def owner(self) -> Owner | None:
        """이 PC 의 owner `(id, 메일)` - 모르거나 읽을 수 없으면 None(계정 로그인 · 계정 세션이 닫힌다)."""

    def member_allowance(self, root: Path) -> MemberAllowance:
        """이 뿌리가 멤버(owner 가 아닌 사람)를 들이고 쓸 수 있는가와 그 좌석 - Nabla Pro 의 문(D548). `NO_MEMBERS` 면 멤버의 로그인 · 계정 세션이 닫히고, 좌석이 다 찼으면 새 사람이
        활성이 되지 못한다. 코어는 이 물음으로만 묻고 라이선스 파일을 읽지 않는다."""

    def directory(self, root: Path) -> Directory: ...

    def has_organizations(self, root: Path) -> bool:
        """이 뿌리에 조직 파일이 있는가 - 한 사람 모드에서 사람 관리 표면과 상태를 열지 가른다."""

    def presence(self, root: Path) -> Presence: ...

    def server_info(self) -> dict[str, str]:
        """로그인 뒤 화면 머리의 서버 표시 `{id, host, version}`."""

    def routers(self) -> tuple[Any, ...]:
        """`/api` 아래에 붙일 라우터 - `main` 이 기존 순서의 그 자리에 붙인다."""

    def leave_team_mode(self, request: Any) -> dict[str, Any]:
        """`POST /api/auth/team-mode/leave`(공유 끝내기)의 몸 - 라우트는 등록 순서를 지키려고 `auth_api` 에 있다."""

    def guests(self, app: Any) -> Any:
        """릴레이로 들어온 초대받은 사람을 맞는 처리기(`connect_guest.GuestHandler`, D780). 멤버를 들이지 않는 설치는 None 이고 그 문이 열리지 않는다."""


# ── 한 사람 기본값 ───────────────────────────────────────────────────────────────────────────────
class _NoPeople:
    """팀 모듈이 없는 설치의 사람 파일 - 비어 있고 아무도 들이지 않는다. 파일을 읽지도 만들지도 않는다."""

    def exists(self) -> bool:
        return False

    def person(self, user_id: str, owner: Owner | None, *, allowed: frozenset[str] | None = None) -> dict[str, Any] | None:
        return None

    def owner_summary(self, owner: Owner | None) -> dict[str, str]:
        return {"id": owner[0] if owner else "", "email": owner[1] if owner else "", "name": DEFAULT_OWNER_NAME}

    def display_name(self, user_id: str, owner: Owner | None) -> str | None:
        return None

    def admit(self, **identity: Any) -> dict[str, Any]:
        raise Refused("not_invited")

    def sync_owner(self, email: str) -> bool:
        return False

    def remove_everyone(self, *, now: float | None = None) -> list[str]:
        return []


class _Nobody:
    """팀 모듈이 없는 설치의 접속 표시 - 적은 사람이 없다."""

    def forget(self, user_id: str) -> None:
        return None

    def clear(self) -> int:
        return 0


class SingleOwner:
    """팀 모듈이 없는 설치(공개 코어)의 기본값 - 이 PC 의 주인 한 사람뿐이다(모듈 docstring)."""

    accounts = False

    def owner(self) -> Owner | None:
        return None

    def member_allowance(self, root: Path) -> MemberAllowance:
        return NO_MEMBERS                             # 들일 사람도, 라이선스 판정도 없다 - 한 사람뿐이다

    def directory(self, root: Path) -> Directory:
        return _NO_PEOPLE

    def has_organizations(self, root: Path) -> bool:
        return False

    def presence(self, root: Path) -> Presence:
        return _NOBODY

    def server_info(self) -> dict[str, str]:
        from backend.version import app_version

        return {"id": "", "host": "", "version": app_version()}

    def routers(self) -> tuple[Any, ...]:
        return ()

    def access_version(self, root: Path, auth: dict[str, Any]) -> str | None:
        return None

    def leave_team_mode(self, request: Any) -> dict[str, Any]:
        from fastapi import HTTPException

        raise HTTPException(404, "Not Found")             # 끝낼 공유가 없다 - 예전 한 사람 모드의 응답과 같다

    def guests(self, app: Any) -> Any:
        return None


_NO_PEOPLE = _NoPeople()
_NOBODY = _Nobody()
SINGLE_OWNER = SingleOwner()


# ── 등록 ──────────────────────────────────────────────────────────────────────────────────────────
_impl: Identity | None = None
_load_lock = threading.RLock()                    # `_load` 안에서 import 된 팀 모듈이 `register` 를 다시 부른다


def register(implementation: Identity) -> None:
    """구현을 붙인다 - 팀 구현은 `people_api` 가 import 될 때 스스로 부른다. 마지막에 붙인 것이 이긴다."""
    global _impl
    _impl = implementation


def current() -> Identity:
    """지금의 구현. 처음 불릴 때 팀 모듈을 이름으로 한 번 부르고, 그 모듈이 없으면 한 사람 기본값이다."""
    found = _impl
    return found if found is not None else _load()


def _load() -> Identity:
    global _impl
    with _load_lock:
        if _impl is None:
            try:
                module = importlib.import_module(TEAM_MODULE)
            except ModuleNotFoundError as exc:
                if exc.name not in TEAM_MODULES:
                    raise
                _impl = SINGLE_OWNER
            else:
                # 처음 import 면 모듈이 이미 붙였다. 앞서 import 된 모듈이면 다시 돌지 않으니 그 구현을 직접 읽는다.
                _impl = _impl or module.TEAM
        return _impl

"""앱 비밀의 OS 키링 저장소(Apps — agent-apps-gallery PRD §6) — 앱 토큰 · 키 · 비밀 머리 · 비밀 env 의 값은 이 모듈만 지난다.

값은 OS 키링에만 둔다(Windows Credential Manager · macOS Keychain · Secret Service). `.env` · 데이터 뿌리의 파일 · 로그 · 감사 ·
응답 · 예외 문장 어디에도 값이 없다. 이 모듈이 내는 예외 문장에는 값은 물론 id · 칸 이름도 싣지 않는다 — 인자 순서를 바꿔 부른
쪽의 실수가 값을 문장에 옮기지 않게 한다.

**열쇠** — `nabla:<root_id>:<agent_id>:<app_id>:<field>`.

- `root_id` — 데이터 뿌리 경로의 해시(16진 16자, `root_id()`). 같은 OS 사용자 아래의 개발 체크아웃 · 설치본 · 시험판 · 격리 미리
  보기 인스턴스가 서로의 항목을 읽지 않는다.
- `agent_id` — 로스터 id 꼴(`^[a-z][a-z0-9_-]{0,63}$`) 또는 예약 이름 셋. `APP_CLIENT`(`_client`)는 사람이 넣는 앱별 OAuth client
  자격(Slack · Google)의 자리다 — 그 자격으로 받은 토큰은 다시 에이전트마다다. `APP_PROVIDER`(`_provider`)는 사람이 Settings ›
  Connections 에 넣는 데이터 뿌리 전체의 API 키 · MCP 토큰의 자리다(`backend.provider_keys` — 앱 칸 `api-keys` · `mcp`).
  `APP_PLATFORM`(`_platform`)은 로스터 편이 아닌 내장 플랫폼 에이전트(Del)의 자리다 — 사용자가 `del` 이라는 로스터 편을 만들어도
  섞이지 않게 따로 둔다(D589). 에이전트 id 는 글자로 시작하므로 겹치지 않는다. 예약 이름도 잠금 · 쓰기 규칙이 같다(잠금 파일
  `secrets-_provider.lock` · `secrets-_platform.lock`).
- `app_id` — `^[a-z][a-z0-9_-]{0,63}$`(카탈로그 id · Custom 앱 id) 또는 예약 앱 이름 `APP_IDENTITY`(`_identity`) — 에이전트의 Nostr 신원
  열쇠의 자리다(D589, `backend.agent_identity` 만 쓴다). 카탈로그 · Custom 앱 id 는 글자로 시작하므로 겹치지 않는다 — 같은 이름의 앱을
  끊는 `delete_all` 이 신원 열쇠를 지우는 일이 없다.
- `field` — `^[a-z][a-z0-9._-]{0,79}$`. **소문자만** 받는다 — Credential Manager 의 대상 이름은 대소문자를 가리지 않으므로, 대소문자를
  가리는 Keychain · Secret Service 와 같은 열쇠를 보게 한다.

**칸 관례** — 부르는 쪽(백엔드 바탕 · 요청 · 승인 · 다리)이 같은 이름을 쓴다.

- `FIELD_BEARER`(`bearer`) — 사람이 넣은 키 · PAT. 다리가 `Authorization: Bearer <값>` 으로 쓴다.
- `FIELD_OAUTH_TOKENS`(`oauth_tokens`) · `FIELD_OAUTH_CLIENT`(`oauth_client`) — `backend.app_oauth` 만 읽고 쓰는 JSON 이다. 다른
  모듈은 `has` 로 있는지만 본다.
- `header_field(name)` → `header.<소문자 머리 이름>` — Custom MCP 의 비밀 머리(`secret_headers`).
- `env_field(name)` → `env.<소문자 변수 이름>` — Custom MCP 의 비밀 env(`secret_env`). 대소문자만 다른 두 이름은 같은 칸이 되므로
  Custom 폼이 그런 쌍을 거절한다.

**나누기** — Credential Manager 는 항목 하나의 비밀이 `CRED_MAX_CREDENTIAL_BLOB_SIZE`(2,560 바이트)까지이고 라이브러리가 글을 UTF-16
으로 담아 1,280 자 남짓이다. 값은 조각 항목 `<열쇠>:<i>`(i = 1..n)에 나눠 담고, 머리 항목 `<열쇠>` 에 조각 수와 지문(값의 SHA-256
앞부분)을 둔다. 쓰기는 조각을 앞에서부터 쓰고 앞 값의 남은 조각을 지운 뒤 머리를 마지막에, 지우기는 머리를 먼저 · 조각을
뒤에서부터 지운다. 남은 조각은 빈 자리에서 멈추지 않고 64 번째 자리까지 찾는다 — 쓰다 끊긴 자리 위에 남은 조각도 지운다(값 하나를
지우거나 다시 쓸 때마다 자리 64 개를 읽는다). 읽을 때 조각이 빠졌거나 지문이 안 맞으면(쓰다 끊긴 값) 없는 것으로 본다. 모든 백엔드가
같은 꼴이다.

**색인** — 키링은 항목을 훑을 수 없다. 에이전트마다 예약 항목이 그 에이전트의 앱 · 칸 **이름**(값이 아니다)을 들고,
`delete_all` · `delete_agent` · `apps` · `fields` 가 그것을 읽는다. 색인은 값을 쓰기 **전에** 늘리고 값을 지운 **뒤에** 줄인다 —
끊겨도 색인이 실제를 덮는다(색인 ⊇ 실제). `delete_all` 은 색인에 없어도 알려진 칸(`bearer` · `oauth_tokens` · `oauth_client`)을 한
번 더 지운다.

색인은 같은 목록의 두 사본(`nabla:<root_id>:<agent_id>:_index.a` · `_index.b`, 나눠 담기는 값과 같다)이다. 쓰기는 두 판을 차례로
끝까지 쓴다 — 목록을 증명하는 판이 아닌 쪽을 먼저, 그 판을 마지막에. 값은 두 판을 다 쓴 뒤에야 쓰고, 지울 때는 값을 먼저 지운다.
그래서 읽을 수 있는 판(머리 · 조각 · 지문이 맞는 온전한 판, 또는 머리만 없고 조각이 색인으로 읽히는 판)은 어느 것이든 실제를 덮고,
한 판이 쓰다 끊기거나 바깥에서 망가져도(조각 · 머리를 잃거나 바뀌어도) 다른 판으로 지울 목록을 안다. 온전한 판이 있으면 차례
수(`seq`)가 큰 것을, 없으면 머리 없이 읽히는 판들을 합쳐 읽는다 — 다시 쓸 때는 합친 목록을 혼자 덮는 판을 마지막에 써서 남은
하나뿐인 판을 다른 판을 끝까지 쓰기 전에 덮어쓰지 않고, 그런 판이 없으면 색인을 늘리거나 줄이는 쓰기는 키링을 만지기 전에
`SecureStorageUnavailable` 이다. 이 모듈의 쓰기는 판을 사라지게 하지 않는다 — 머리 없이 남은 판을 다시 쓸 때는 머리를 먼저 써서,
끊겨도 머리가 남은 망가진 판이 된다(판을 지우는 것은 값을 다 지운 뒤뿐이다). 읽을 수 있는 판이 하나도 없는데 판의 흔적(머리 ·
조각)이 있으면 색인을 쓰는 동작은 `SecureStorageUnavailable` 이다: 지울 목록을 모르는 채로 다 지웠다고 하지 않고, 남은 앱을 잊은 새
색인으로 덮지 않는다. 흔적도 없으면 빈 색인이다 — 두 판을 바깥에서 통째로 지우면 이 모듈은 알 길이 없다(키링은 항목을 훑을 수
없다).

**잠금** — `lock(agent_id)` 는 데이터 뿌리의 `config/apps/locks/secrets-<agent_id>.lock`(`backend.filelock`)이다. 쓰기 · 지우기
(`put` · `delete` · `delete_all` · `delete_agent`)는 그 잠금을 쥔 채로만 부른다 — 밖에서 부르면 `LockNotHeld` 다(PRD §6.2 · §7).
부르는 쪽(백엔드 바탕의 확정 `commit_secret` · 끊기 `close`, 다리의 새로 고침)이 같은 잠금 안에서 연결 기록의 `record_id` · 세대를
다시 읽고 같을 때만 쓰게 하려는 것이다 — 잠금이 이 모듈 안에만 있으면 그 대조와 쓰기 사이에 끊기 · 지우기가 끼어든다. Settings ›
Connections 의 키(`provider_keys`)도 `APP_PROVIDER` 의 잠금 안에서 쓰고, 지우기와 다시 읽는 확인을 한 잠금 안에서 한다. 같은
프로세스의 같은 스레드(돌고 있으면 asyncio 과제까지)가 다시 잡으면 기다리지 않고 들어가므로, 잠금 안에서 이 모듈의 읽기 · 쓰기를
그대로 부른다. 읽기(`get` · `has` · `fields` · `apps`)는 잠금 밖에서도 되고 그때는 스스로 잠금을 잡는다 — 쓰는 중인 조각을 섞어
읽지 않게. 다른 스레드 · 과제 · 프로세스와는 배타이고 쥔 프로세스가 죽으면 OS 가 푼다. 잠금을 쥔 채 fork 한 자식은 그 잠금을
물려받지 않는다 — 쥔 쪽에 프로세스 id 가 들고, 자식은 기록을 비우고 물려받은 잠금 파일 번호를 닫은 채 시작하며(새 번호를 받지 않아
번호가 모자라도 된다), 잠금 파일을 놓고 닫는 것은 그 파일을 연 프로세스뿐이다. fork 는 다른 스레드가 잠금 파일을 열고 그 번호를
적는 동안 기다린다. 그래서 자식이 쓰려면 파일 잠금에서 기다리고, 자식이 부모의 with 블록을 빠져나가도 부모의 잠금이 풀리지 않으며,
부모가 죽으면 자식이 살아 있어도 풀린다. 못 잡으면 `TimeoutError` 다. 잠금을 쥔 채 `await` 하지 않는다 — 같은 스레드의 다른 과제가
그 잠금을 기다리며 이벤트 루프를 멈춘다.

**백엔드 허용 목록** — Windows Credential Manager(`keyring.backends.Windows.WinVaultKeyring`) · macOS Keychain
(`keyring.backends.macOS.Keyring`) · Secret Service(`keyring.backends.SecretService.Keyring` · `keyring.backends.libsecret.Keyring`)
만 받는다. `keyrings.alt` 의 평문 · 파일 백엔드, `fail` · `null` 백엔드(`PYTHON_KEYRING_BACKEND` · `keyringrc.cfg` 로 고른 것 포함)면
`SecureStorageUnavailable` 이다 — 파일로 떨어지는 길은 없다. 여러 백엔드를 잇는 `ChainerBackend` 면 그 안에서 허용된 것 하나만 쓴다.
Windows 는 보존 범위를 `CRED_PERSIST_LOCAL_MACHINE`(이 PC 에만)으로 고정한다 — 라이브러리 기본은 로밍 프로필을 따라가는
`CRED_PERSIST_ENTERPRISE` 다.

**남는 위험** — 같은 OS 사용자의 프로세스는 키링을 읽을 수 있다(Credential Manager 에는 프로세스별 접근 제어가 없다). 에이전트마다
열쇠를 나누는 것은 Nabla 가 넘기는 길의 경계이지 OS 의 경계가 아니다(PRD §6.3).

시험은 실제 OS 키링을 만지지 않는다 — `tests/conftest.py` 의 봉인(`_hermetic_keyring`)이 `_load_backend` 를 메모리 가짜로 바꾸고 실제
백엔드의 읽기 · 쓰기 · 지우기를 막는다.
"""
from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import logging
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, NamedTuple, Optional, Union

from backend import filelock

APP_CLIENT = "_client"
APP_PROVIDER = "_provider"
APP_PLATFORM = "_platform"
APP_IDENTITY = "_identity"
FIELD_BEARER = "bearer"
FIELD_OAUTH_TOKENS = "oauth_tokens"
FIELD_OAUTH_CLIENT = "oauth_client"
KNOWN_FIELDS = (FIELD_BEARER, FIELD_OAUTH_TOKENS, FIELD_OAUTH_CLIENT)

# 화면에 그대로 보이는 문장(PRD §6.2) — 표시면이라 영어다.
UNAVAILABLE_MESSAGE = "Secure storage is not available on this computer"
# 잠금 밖의 쓰기 · 지우기 — 부르는 쪽의 결함이다(화면에 나올 일이 없다). 값 · id 를 싣지 않는 고정 글이다.
LOCK_MESSAGE = "App secrets can be changed only inside app_secrets.lock"

PREFIX = "nabla"
_AGENT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_APP_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_FIELD_RE = re.compile(r"^[a-z][a-z0-9._-]{0,79}$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
# 에이전트 id 자리의 예약 이름 — 로스터 id 는 글자로 시작하므로 겹치지 않는다. 이 셋 말고 `_` 로 시작하는 이름은 받지 않는다.
_RESERVED_AGENTS = (APP_CLIENT, APP_PROVIDER, APP_PLATFORM)
# 앱 id 자리의 예약 이름 — 카탈로그 · Custom 앱 id 는 글자로 시작하므로 겹치지 않는다. 이것 말고 `_` 로 시작하는 앱 이름은 받지 않는다.
_RESERVED_APPS = (APP_IDENTITY,)
_ROOT_ID_RE = re.compile(r"^[0-9a-f]{16}$")

RootLike = Union[Path, str, None]

# 키링 항목의 사용자 칸 — 열쇠마다 같은 하나다. 대상(서비스) 이름 하나에 사용자가 둘이면 keyring 의 Windows 백엔드가 앞 것을
# `<user>@<대상>` 으로 옮기므로, 사용자를 늘 같게 두고 쓰기 전에 지워 그 사본이 생기지 않게 한다(`_raw_set`).
_USER = "nabla"
# 색인의 두 판 — 쓰는 쪽은 늘 가장 새 판이 아닌 쪽에 쓴다(앞의 판이 다음 판이 확정될 때까지 남는다).
_INDEX_SLOTS = ("_index.a", "_index.b")
# 조각 하나의 상한 — UTF-16 으로 1,000 단위(2,000 바이트). Credential Manager 의 2,560 바이트 한도 안쪽에 여유를 둔다.
_CHUNK_UNITS = 1000
_MAX_VALUE_BYTES = 32 * 1024
_MAX_CHUNKS = 64
_HEAD_VERSION = 1
_FP_HEX = 32
_FP_RE = re.compile(r"^[0-9a-f]{32}$")

# 받는 백엔드 — 정확한 `모듈.이름` 으로 견준다(하위 클래스 · 이름만 닮은 다른 모듈은 받지 않는다).
_ALLOWED_BACKENDS = {
    "keyring.backends.Windows.WinVaultKeyring": "windows",
    "keyring.backends.macOS.Keyring": "macos",
    "keyring.backends.SecretService.Keyring": "secret_service",
    "keyring.backends.libsecret.Keyring": "secret_service",
}
_CHAINER = "keyring.backends.chainer.ChainerBackend"

_log = logging.getLogger("nabla.app_secrets")


class SecureStorageUnavailable(RuntimeError):
    """허용 목록의 OS 키링을 쓸 수 없다 — 백엔드가 없거나, 허용 목록 밖이거나, 백엔드가 읽기 · 쓰기 · 지우기를 거절했거나, 색인을
    읽을 수 없다(지울 목록을 모른다).

    문장은 늘 `UNAVAILABLE_MESSAGE` 이고 원래 예외를 잇지 않는다 — `__cause__` 도 `__context__` 도 비어 있다(이 모듈의 예외는
    `except` 밖에서 낸다. `from None` 은 표시만 끄고 원래 예외를 `__context__` 에 남긴다). 백엔드의 문장이 무엇을 싣는지 이 모듈이
    정할 수 없기 때문이다."""

    def __init__(self) -> None:
        super().__init__(UNAVAILABLE_MESSAGE)


class LockNotHeld(RuntimeError):
    """쓰기 · 지우기를 그 에이전트의 잠금(`lock`) 밖에서 불렀다 — 문장은 늘 `LOCK_MESSAGE` 다. 키링은 만지지 않았다.

    `app_oauth.refresh` 도 잠금 밖에서 부르면 이것을 낸다(제공자에 요청하기 전에)."""

    def __init__(self) -> None:
        super().__init__(LOCK_MESSAGE)


def header_field(name: str) -> str:
    """Custom MCP 비밀 머리 `name`(예 `Authorization`)의 칸 이름 — `header.authorization`. 머리 이름 꼴이 아니면 `ValueError`."""
    if not isinstance(name, str) or not _HEADER_NAME_RE.fullmatch(name):
        raise ValueError("invalid header name")
    return f"header.{name.lower()}"


def env_field(name: str) -> str:
    """Custom MCP 비밀 env `name`(예 `API_KEY`)의 칸 이름 — `env.api_key`. 변수 이름 꼴이 아니면 `ValueError`."""
    if not isinstance(name, str) or not _ENV_NAME_RE.fullmatch(name):
        raise ValueError("invalid environment variable name")
    return f"env.{name.lower()}"


def root_path(root: RootLike = None) -> Path:
    """데이터 뿌리 — `root` 를 주면 그것, 아니면 `storage.root()`.

    연결 기록과 같은 뿌리여야 하므로 `storage.root()` 를 부른다(시험이 그 함수를 바꿔 끼우면 여기도 따라간다). storage 는 DB 층까지
    끌어오므로 부를 때만 읽는다 — 다리처럼 가볍게 떠야 하는 쪽은 `root=` 를 넘긴다."""
    if root is not None:
        return Path(root)
    from backend import storage

    return Path(storage.root())


def locks_dir(root: Path) -> Path:
    """잠금 파일의 자리 — `<데이터 뿌리>/config/apps/locks`. 에이전트마다의 잠금(`lock` — `secrets-<agent_id>.lock`) 하나가 여기에
    있다(새로 고침도 그 잠금을 쓴다). 시험 봉인이 이 함수 하나를 바꾼다 — 잠금 경로를 따로 짓지 마라."""
    return Path(root) / "config" / "apps" / "locks"


def _canonical_root(root: RootLike) -> str:
    text = str(root_path(root).resolve())
    if os.name == "nt":
        # 같은 위치가 늘 같은 글이 되게 — `\\?\` 확장 접두사를 걷고(safepath._resolved 와 같은 까닭) 대소문자를 접는다.
        if text.startswith("\\\\?\\UNC\\"):
            text = "\\\\" + text[8:]
        elif text.startswith("\\\\?\\") and text[5:6] == ":":
            text = text[4:]
        text = os.path.normcase(text)
    return text


def root_id(root: RootLike = None) -> str:
    """데이터 뿌리 `root`(생략하면 `storage.root()`) 경로의 해시 — 16진 16자. 열쇠의 둘째 조각이다.

    경로를 해석해(`resolve`) Windows 에서는 대소문자를 접은 뒤 잰다 — 같은 폴더를 다른 철자로 가리켜도 같은 값이다."""
    digest = hashlib.sha256(b"nabla-app-secrets-root\0" + _canonical_root(root).encode("utf-8")).hexdigest()
    return digest[:16]


def _load_backend():
    """허용 목록을 지난 키링 백엔드 하나 — 부를 때마다 고른다(캐시하지 않는다). 못 고르면 `SecureStorageUnavailable`.

    시험 봉인(`tests/conftest.py` 의 `_hermetic_keyring`)이 이 함수를 메모리 가짜로 바꾼다 — 백엔드를 얻는 다른 길을 짓지 마라."""
    import keyring

    current = failed = None
    try:
        current = keyring.get_keyring()
    except Exception:
        failed = True
    if failed:
        raise SecureStorageUnavailable()
    return _resolve_backend(current)


def _resolve_backend(current):
    """keyring 이 고른 백엔드 `current` 를 허용 목록으로 거른다 — 정확한 클래스 이름(모듈 + 이름)으로 견준다(하위 클래스는 받지 않는다).

    `ChainerBackend` 면 그 안에서 허용된 것 중 우선순위가 가장 높은 하나만 쓴다. Windows 면 보존 범위를 `CRED_PERSIST_LOCAL_MACHINE`
    으로 고정한 **새 인스턴스**를 돌려준다(프로세스 전역의 백엔드는 바꾸지 않는다). 밖이면 `SecureStorageUnavailable`. 저장소는 읽지도
    쓰지도 않는다."""
    if _class_name(current) == _CHAINER:
        chained = None
        try:
            chained = list(current.backends)   # 우선순위가 높은 것부터다(keyring 이 그렇게 늘어놓는다)
        except Exception:
            pass
        if chained is None:
            raise SecureStorageUnavailable()
        allowed = [candidate for candidate in chained if _class_name(candidate) in _ALLOWED_BACKENDS]
        if not allowed:
            raise SecureStorageUnavailable()
        current = allowed[0]
    kind = _ALLOWED_BACKENDS.get(_class_name(current))
    if kind is None:
        raise SecureStorageUnavailable()
    if kind == "windows":
        return _pinned_windows(current)
    return current


def _class_name(obj) -> str:
    cls = type(obj)
    return f"{getattr(cls, '__module__', '')}.{getattr(cls, '__qualname__', '')}"


def _pinned_windows(current):
    # 새 인스턴스에만 고정한다 — keyring 이 프로세스 전역으로 쥔 백엔드는 다른 쓰임이 있을 수 있어 건드리지 않는다. 생성자는
    # `KEYRING_PROPERTY_PERSIST` 같은 환경변수로 속성을 올리므로 고정은 그 뒤에 하고, 실제로 이 PC 범위가 됐는지 다시 읽어 본다.
    fresh = None
    pinned = False
    try:
        from keyring.backends import Windows as windows

        fresh = type(current)()
        fresh.persist = "local machine"
        pinned = fresh.persist == windows.win32cred.CRED_PERSIST_LOCAL_MACHINE
    except Exception:
        pinned = False
    if not pinned:
        raise SecureStorageUnavailable()
    return fresh


def available() -> bool:
    """허용 목록의 OS 키링을 지금 쓸 수 있는가 — 예외를 내지 않는다. 화면의 상태 줄 · 비밀이 필요한 앱의 거절에 쓴다.

    백엔드를 고르기만 하고 항목을 읽거나 쓰지 않는다(시험용 항목을 써 보는 탐침 금지)."""
    try:
        _load_backend()
    except Exception:
        return False
    return True


def backend_name() -> Optional[str]:
    """쓰는 키링의 이름 — `"windows"` · `"macos"` · `"secret_service"`, 쓸 수 없으면 `None`. 예외를 내지 않는다(화면 표시용).
    시험 봉인의 가짜 키링이면 `"hermetic"` 이다(실제 실행에서는 나오지 않는다)."""
    try:
        backend = _load_backend()
    except Exception:
        return None
    # 시험 봉인의 가짜는 허용 목록에 없다 — 이름이 있어야 화면 · 상태 시험이 "쓸 수 있음" 을 그린다.
    if getattr(backend, "hermetic", False) is True:
        return "hermetic"
    return _ALLOWED_BACKENDS.get(_class_name(backend))


# ── 검사 ─────────────────────────────────────────────────────────────────
# 문장에 입력을 싣지 않는다 — 인자 순서를 바꿔 부른 쪽이 값을 문장에 옮기지 않게.

def _check_agent(agent_id: object) -> None:
    if not isinstance(agent_id, str) or not (agent_id in _RESERVED_AGENTS or _AGENT_RE.fullmatch(agent_id)):
        raise ValueError("invalid agent id")


def _app_name(app_id: object) -> bool:
    return isinstance(app_id, str) and (app_id in _RESERVED_APPS or bool(_APP_RE.fullmatch(app_id)))


def _check_app(app_id: object) -> None:
    if not _app_name(app_id):
        raise ValueError("invalid app id")


def _check_field(field: object) -> None:
    if not isinstance(field, str) or not _FIELD_RE.fullmatch(field):
        raise ValueError("invalid field name")


def _check_value(value: object) -> None:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("an app secret must be a non-empty string")
    size = None
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:   # 짝 없는 서로게이트 — 어느 키링도 그대로 담지 못한다
        pass
    if size is None:
        # except 밖에서 낸다 — UnicodeEncodeError 는 `.object` 에 값 전체를 들고 `__context__` 로 따라간다.
        raise ValueError("an app secret must be valid text")
    if size > _MAX_VALUE_BYTES:
        raise ValueError("an app secret is too large")


# ── 열쇠 · 잠금 ────────────────────────────────────────────────────────────

def _head_key(rid: str, agent_id: str, app_id: str, field: str) -> str:
    return f"{PREFIX}:{rid}:{agent_id}:{app_id}:{field}"


def _index_key(rid: str, agent_id: str, slot: str) -> str:
    # 앱 id 는 글자로 시작하므로 `_index.*` 와 겹치지 않는다.
    return f"{PREFIX}:{rid}:{agent_id}:{slot}"


def _chunk_key(head: str, i: int) -> str:
    # 칸 이름에는 `:` 가 없으므로 조각(여섯째 조각이 숫자)은 어느 머리 열쇠와도 겹치지 않는다.
    return f"{head}:{i}"


# 이 프로세스에서 쥔 잠금 — (쥔 쪽, root_id, agent_id) → 다시 들어간 깊이. 파일 잠금은 바깥 한 번만 잡는다.
_held: dict[tuple[tuple[int, int, int], str, str], int] = {}
# 잠금 기록 · 잠금 파일 번호의 가드 — fork 는 이 가드를 쥔 채 일어난다(`_fork_waits`). 다시 들어갈 수 있는 가드라 fork 하는 스레드가
# 이미 쥐고 있어도(시그널 처리기) 막히지 않는다.
_held_guard = threading.RLock()
# 이 프로세스가 연 잠금 파일의 번호 — fork 한 자식은 물려받은 이 번호들을 닫는다(`_forget_inherited_locks`).
_held_fds: set[int] = set()
# 잠금 파일을 여는 꼴 — `open(경로, "a")` 와 같다(없으면 만들고 내용은 건드리지 않는다).
_LOCK_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)


def _owner() -> tuple[int, int, int]:
    """잠금을 쥔 쪽 — 프로세스 · 스레드와, 그 스레드에서 돌고 있으면 asyncio 과제. 한 스레드의 다른 과제가 남의 잠금에 다시 들어가지
    않게 과제까지 가른다(쥔 과제가 살아 있는 동안 그 id 는 다른 과제에 가지 않는다). fork 한 자식은 부모의 스레드 id 를 그대로
    물려받으므로 프로세스까지 가른다 — 자식은 부모가 쥔 잠금에 다시 들어가지 않고 파일 잠금에서 기다린다."""
    try:
        task = asyncio.current_task()
    except RuntimeError:   # 이 스레드에 도는 이벤트 루프가 없다
        task = None
    return os.getpid(), threading.get_ident(), (id(task) if task is not None else 0)


def _fork_waits() -> None:
    """fork 하기 전에(부모에서) — 잠금 기록의 가드를 쥔다. 다른 스레드가 잠금 파일을 열고 그 번호를 적는 사이면 끝날 때까지 기다린다:
    그 사이에 fork 하면 자식은 적히지 않은 번호를 물려받아 닫지 못하고, 그 번호에 잡힌 잠금이 쥔 부모가 죽은 뒤에도 자식이 살아 있는
    동안 남는다."""
    _held_guard.acquire()


def _fork_done() -> None:
    """fork 한 뒤(부모에서) — `_fork_waits` 가 쥔 가드를 놓는다."""
    try:
        _held_guard.release()
    except RuntimeError:   # `_fork_waits` 가 시그널로 끊겨 쥐지 못했다
        pass


def _forget_inherited_locks() -> None:
    """fork 한 자식에서 — 물려받은 잠금 파일 번호를 닫고 기록 · 가드를 새로 둔다. 자식은 잠금을 하나도 쥐지 않은 채로 시작한다.

    잠금 파일 번호는 부모와 같은 열린 파일 설명자를 가리키는데 POSIX 의 `flock` 은 그 설명자에 붙는다 — 자식이 번호를 쥐고 있는
    동안에는 쥔 부모가 죽어도 잠금이 남는다. 그래서 닫는다. 닫기는 새 번호를 받지 않으므로 번호가 모자라도(EMFILE) 된다. 닫은 번호를
    자식이 새 파일에 다시 받아도 괜찮다 — 부모의 with 블록을 빠져나가는 자식의 놓기 · 닫기는 그 파일을 연 프로세스에서만 돌기
    때문이다(`_exclusive`). 닫지 못한 번호가 있으면(이미 닫혀 있던 것은 빼고) 값 없이 경고한다 — 그래도 자식은 그 번호로 부모의 잠금을
    풀지 않는다.

    가드는 fork 가 쥐고 일어나므로(`_fork_waits`) 자식에는 잠긴 채로 온다 — 자식에는 그것을 놓을 차례가 없어 새로 둔다."""
    global _held, _held_guard, _held_fds
    inherited, _held_fds = _held_fds, set()
    unclosed = 0
    for fd in inherited:
        try:
            os.close(fd)
        except OSError as exc:
            if exc.errno != errno.EBADF:
                unclosed += 1
    _held = {}
    _held_guard = threading.RLock()
    if unclosed:
        _log.warning("a lock file inherited across fork could not be closed")


if hasattr(os, "register_at_fork"):   # POSIX 만 — Windows 에는 fork 가 없다
    os.register_at_fork(before=_fork_waits, after_in_parent=_fork_done, after_in_child=_forget_inherited_locks)


def _held_key(base: Path, agent_id: str) -> tuple[tuple[int, int, int], str, str]:
    return _owner(), root_id(base), agent_id


@contextmanager
def _exclusive(path: Path, timeout: Optional[float]) -> Iterator[None]:
    """`path` 의 배타 파일 잠금 — `filelock.exclusive` 와 같은 잠금이고 잡고 놓는 것도 그 모듈의 것(`_acquire` · `_release`)을 그대로
    쓴다. 다른 것은 파일 번호를 이 모듈이 쥐는 것이다:

    - 연 번호를 적어 둔다 — fork 한 자식은 물려받은 그 번호를 닫는다(`_forget_inherited_locks`). 열기와 적기는 가드 안에서 하고 fork
      는 그 가드를 기다리므로(`_fork_waits`) 자식은 연 번호를 늘 안다.
    - 놓기 · 닫기는 그 파일을 연 프로세스에서만 한다 — 부모가 쥔 채 fork 한 자식이 부모의 with 블록을 빠져나가도 부모의 잠금을
      풀지 않고(자식이 물려받은 번호를 닫지 못했어도), 자식이 그 번호에 새로 받은 다른 파일을 닫지 않는다. 그래서 파일 객체는 번호를
      닫지 않는 꼴(`closefd=False`)이고 번호는 이 함수가 닫는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = os.getpid()
    with _held_guard:
        fd = os.open(path, _LOCK_FLAGS, 0o666)
        _held_fds.add(fd)
    try:
        with open(fd, "ab", buffering=0, closefd=False) as handle:
            handle.name = str(path)   # 못 잡았을 때의 문장이 `filelock.exclusive` 와 같게
            filelock._acquire(handle, timeout)
            try:
                yield
            finally:
                if os.getpid() == opener:
                    try:
                        filelock._release(handle)
                    except OSError:
                        pass   # 번호가 이미 닫히는 중이면 OS 가 알아서 푼다(`filelock.exclusive` 와 같다)
    finally:
        if os.getpid() == opener:
            with _held_guard:   # 지우기와 닫기 사이에 fork 가 끼면 자식이 적히지 않은 번호를 물려받는다(놓기가 실패했으면 잠긴 채로)
                _held_fds.discard(fd)
                os.close(fd)


def _leave(key: tuple[tuple[int, int, int], str, str]) -> None:
    with _held_guard:
        depth = _held.get(key, 0) - 1
        if depth > 0:
            _held[key] = depth
        else:
            _held.pop(key, None)


@contextmanager
def lock(agent_id: str, *, root: RootLike = None, timeout: Optional[float] = None) -> Iterator[None]:
    """그 에이전트의 잠금 — 데이터 뿌리의 `config/apps/locks/secrets-<agent_id>.lock` 파일 잠금(`backend.filelock`, 프로세스를 넘는다).

    쓰기 · 지우기는 이 안에서만 된다(밖이면 `LockNotHeld`). 같은 프로세스의 같은 스레드(asyncio 과제)가 다시 잡으면 기다리지 않고
    들어간다 — 그래서 부르는 쪽이 잠금 안에서 연결 기록을 대조하고 `put` · `delete_all` 을 그대로 부른다. 다른 스레드 · 과제 ·
    프로세스(잠금을 쥔 채 fork 한 자식 포함)와는 배타이고 쥔 프로세스가 죽으면 OS 가 푼다. `timeout` 초(생략하면 `filelock` 의 기본)
    안에 못 잡으면 `TimeoutError` 다. 키링 백엔드를 고르지 않는다 — 키링을 쓸 수 없어도 끊기는 기록의 세대를 이 잠금 안에서 올린다."""
    _check_agent(agent_id)
    base = root_path(root)
    key = _held_key(base, agent_id)
    with _held_guard:
        reentered = _held.get(key, 0) > 0
        if reentered:
            _held[key] += 1
    if reentered:
        try:
            yield
        finally:
            _leave(key)
        return
    # `locks_dir` 는 모듈 속성으로 부른다 — 시험 봉인이 그 함수를 바꿔 끼운다.
    with _exclusive(locks_dir(base) / f"secrets-{agent_id}.lock", timeout):
        with _held_guard:
            _held[key] = 1
        try:
            yield
        finally:
            _leave(key)


def held(agent_id: str, *, root: RootLike = None) -> bool:
    """지금 이 프로세스의 이 스레드(asyncio 과제)가 그 에이전트의 잠금(`lock`)을 쥐고 있는가 — 확정 · 새로 고침이 잠금 안인지 스스로
    잴 때 쓴다. 부모가 쥔 채 fork 한 자식에서는 거짓이다."""
    _check_agent(agent_id)
    key = _held_key(root_path(root), agent_id)
    with _held_guard:
        return _held.get(key, 0) > 0


def _require_held(base: Path, agent_id: str) -> None:
    if not held(agent_id, root=base):
        raise LockNotHeld()


def _store(agent_id: str, root: RootLike) -> tuple[Path, str, object]:
    """(뿌리, root_id, 백엔드) — 백엔드를 먼저 골라 키링을 쓸 수 없으면 잠금 파일도 만들지 않는다."""
    base = root_path(root)
    rid = root_id(base)
    return base, rid, _load_backend()


# ── 백엔드 호출 — 어떤 예외든 값 없는 `SecureStorageUnavailable` 로 ─────────────────────

def _raw_get(kr, target: str) -> Optional[str]:
    value = None
    failed = False
    try:
        value = kr.get_password(target, _USER)
    except Exception:
        failed = True
    if failed or (value is not None and not isinstance(value, str)):
        raise SecureStorageUnavailable()
    return value


def _raw_delete(kr, target: str) -> bool:
    """대상 하나를 지운다 — 지웠으면 True, 정말 없었으면 False. 지우지 못했으면 값 없는 `SecureStorageUnavailable`.

    `PasswordDeleteError` 는 "없다" 만이 아니다 — keyring 의 macOS 백엔드는 항목 없음뿐 아니라 접근 거절 · 인증 실패까지 모든
    Keychain 오류를 그것으로 감싼다(Windows · Secret Service 는 없을 때만 낸다). 그래서 그 예외가 오면 다시 읽어, 읽기가 되고
    값이 없을 때만 지울 것이 없던 것으로 친다 — 값이 남았거나 읽기도 실패하면 지우지 못한 것이다."""
    from keyring.errors import PasswordDeleteError

    outcome = "failed"
    try:
        kr.delete_password(target, _USER)
        outcome = "deleted"
    except PasswordDeleteError:
        outcome = "refused"
    except Exception:
        outcome = "failed"
    if outcome == "refused":
        # except 밖에서 다시 읽는다 — 읽기 실패의 예외(_raw_get 이 내는 것)가 백엔드 예외를 `__context__` 로 잇지 않게.
        outcome = "missing" if _raw_get(kr, target) is None else "failed"
    if outcome == "failed":
        raise SecureStorageUnavailable()
    return outcome == "deleted"


def _raw_set(kr, target: str, text: str) -> None:
    # 지우고 쓴다 — keyring 의 Windows 백엔드는 같은 대상에 다시 쓸 때 앞 값을 `<user>@<대상>` 으로 옮겨 남긴다. 지우기는 그 사본까지
    # 지우므로, 덮어쓴 옛 토큰이 키링 어딘가에 남지 않는다.
    _raw_delete(kr, target)
    failed = False
    try:
        kr.set_password(target, _USER, text)
    except Exception:
        failed = True
    if failed:
        raise SecureStorageUnavailable()


# ── 나눠 담기 ──────────────────────────────────────────────────────────────

def _split(value: str) -> list[str]:
    """UTF-16 으로 `_CHUNK_UNITS` 단위를 넘지 않는 연속 조각들 — 글자(코드 포인트) 경계에서만 자른다(U+FFFF 위 글자는 2 단위)."""
    chunks: list[str] = []
    start = units = 0
    for i, ch in enumerate(value):
        width = 2 if ord(ch) > 0xFFFF else 1
        if units + width > _CHUNK_UNITS:
            chunks.append(value[start:i])
            start, units = i, 0
        units += width
    chunks.append(value[start:])
    return chunks


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:_FP_HEX]


def _parse_head(text: str) -> Optional[tuple[int, str]]:
    try:
        doc = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("v") != _HEAD_VERSION:
        return None
    count, fp = doc.get("n"), doc.get("fp")
    if type(count) is not int or not 1 <= count <= _MAX_CHUNKS:   # bool 은 int 의 하위형이라 type 으로 거른다
        return None
    if not isinstance(fp, str) or not _FP_RE.fullmatch(fp):
        return None
    return count, fp


def _torn() -> None:
    _log.warning("an app secret in the OS keyring could not be read in full and is treated as missing")


def _read_value(kr, head: str) -> Optional[str]:
    raw = _raw_get(kr, head)
    return None if raw is None else _assemble(kr, head, raw)


def _assemble(kr, head: str, raw: str) -> Optional[str]:
    """머리 글 `raw` 를 읽은 값 하나의 조각을 모은다 — 조각이 빠졌거나 지문이 안 맞으면(쓰다 끊긴 값) None."""
    parsed = _parse_head(raw)
    if parsed is None:
        _torn()
        return None
    count, fp = parsed
    parts = []
    for i in range(1, count + 1):
        part = _raw_get(kr, _chunk_key(head, i))
        if part is None:
            _torn()
            return None
        parts.append(part)
    value = "".join(parts)
    try:
        intact = _fingerprint(value) == fp
    except UnicodeEncodeError:
        intact = False
    if not intact:
        _torn()
        return None
    return value


def _chunk_entries(kr, head: str, start: int = 1) -> dict[int, str]:
    """그 열쇠의 조각 중 지금 있는 것(번호 → 글) — `start` 부터 `_MAX_CHUNKS` 까지 빈 자리에서 멈추지 않고 끝까지 본다.

    조각을 지운 뒤 쓰기가 거절된 자리(`_raw_set`)는 비고 그 위의 조각은 남는다. 머리가 말하는 수나 이어진 조각에 기대면, 머리를 먼저
    잃은 값(지우다 끊긴 값 · 머리 쓰기가 끊긴 값)의 그 위 조각을 지우기 · 덮어쓰기가 영영 못 찾는다 — 토큰의 조각이 지웠다고 한 뒤에도
    키링에 남는다. 값 하나를 지우거나 다시 쓸 때마다 자리 64 개를 읽는 값이다."""
    found: dict[int, str] = {}
    for i in range(start, _MAX_CHUNKS + 1):
        part = _raw_get(kr, _chunk_key(head, i))
        if part is not None:
            found[i] = part
    return found


def _head_text(value: str, count: int) -> str:
    return json.dumps({"v": _HEAD_VERSION, "n": count, "fp": _fingerprint(value)}, separators=(",", ":"))


def _write_value(kr, head: str, value: str) -> None:
    chunks = _split(value)
    if len(chunks) > _MAX_CHUNKS:
        raise ValueError("an app secret is too large")
    for i, part in enumerate(chunks, 1):   # 조각을 앞에서부터
        _raw_set(kr, _chunk_key(head, i), part)
    # 새 값보다 높은 자리에 남은 조각(앞 값이 더 길었거나 쓰다 끊긴 옛 조각)을 위에서부터 지운다 — 머리를 쓰기 **전에**. 머리 쓰기가
    # 끊기면(머리를 지운 뒤 쓰기가 거절되면) 머리 없이 남는 것이 새 값의 조각뿐이라 색인의 판이면 그대로 읽힌다(옛 조각이 뒤에 붙으면
    # 색인 글이 깨진다). 빈 자리 위의 조각도 찾는다(`_chunk_entries`).
    for i in sorted(_chunk_entries(kr, head, len(chunks) + 1), reverse=True):
        _raw_delete(kr, _chunk_key(head, i))
    _raw_set(kr, head, _head_text(value, len(chunks)))   # 머리는 마지막에


def _delete_value(kr, head: str) -> bool:
    removed = _raw_delete(kr, head)   # 머리를 먼저 — 그 뒤로는 아무도 이 값을 온전하다고 읽지 않는다
    # 조각은 있는 것을 모두 위에서부터 — 머리가 말하던 수에 기대지 않는다(빈 자리 위의 조각도 찾는다, `_chunk_entries`).
    for i in sorted(_chunk_entries(kr, head), reverse=True):
        removed = _raw_delete(kr, _chunk_key(head, i)) or removed
    return removed


# ── 제 이름을 가진 값 — 에이전트의 것도 앱의 것도 아니다 ─────────────────────────────
# Nabla Connect 의 로그인(`backend.connect_store`)이 쓴다. 허용 목록과 나눠 담는 꼴은 같고, 색인과 에이전트 잠금은 없다 — 이름을 아는
# 것도 잠그는 것도 부르는 쪽이다. `kr` 은 `open_store` 가 준 것이다.

def open_store():
    """허용 목록의 OS 키링 — 쓸 수 없으면 `SecureStorageUnavailable`."""
    return _load_backend()


def read_named(kr, name: str) -> Optional[str]:
    return _read_value(kr, name)


def write_named(kr, name: str, value: str) -> None:
    _check_value(value)
    _write_value(kr, name, value)


def delete_named(kr, name: str) -> bool:
    return _delete_value(kr, name)


# ── 색인 — 이름만 든다 ──────────────────────────────────────────────────────

class _Index(NamedTuple):
    apps: dict[str, list[str]]   # 앱 id → 칸 이름들(정렬)
    seq: int                     # 그 판의 차례 수 — 색인이 없으면 0
    # 목록을 증명하는 판 — 다시 쓸 때 마지막에 쓴다. 온전한 판이 있으면 고른 판, 머리 없이 남은 판에서 읽었으면 합친 목록을 혼자
    # 덮는 판이다. 색인이 아예 없으면(seq 0) None, 남은 두 판이 서로를 덮지 못해도 None 이다(그때는 색인을 다시 쓰지 않는다).
    slot: Optional[str]
    settled: bool                # 두 판이 같은 차례 · 같은 목록으로 온전하다(색인이 아예 없어도 참) — 새로 쓸 것이 없다


def _parse_index(text: Optional[str]) -> Optional[tuple[int, dict[str, list[str]]]]:
    if text is None:
        return None
    try:
        doc = json.loads(text)
    except ValueError:
        return None
    if not isinstance(doc, dict) or doc.get("v") != _HEAD_VERSION:
        return None
    seq, listed = doc.get("seq"), doc.get("apps")
    if type(seq) is not int or seq < 1 or not isinstance(listed, dict):   # bool 은 int 의 하위형이라 type 으로 거른다
        return None
    index: dict[str, list[str]] = {}
    for app_id, names in listed.items():
        if _app_name(app_id) and isinstance(names, list):
            kept = sorted({name for name in names if isinstance(name, str) and _FIELD_RE.fullmatch(name)})
            if kept:
                index[app_id] = kept
    return seq, index


def _leftover(kr, head: str) -> tuple[bool, Optional[tuple[int, dict[str, list[str]]]]]:
    """머리 없이 남은 판 — (조각이 남았나, 색인으로 읽힌 것). `<머리>:1` 부터 이어진 조각들의 앞부분 중 색인 꼴로 읽히는 것을 찾는다.

    지문을 잴 머리가 없으니 글의 꼴로 가른다. 색인 글은 `}` 로 끝나므로 읽히는 앞부분은 많아야 하나다 — 뒤에 옛 조각이 붙어 있어도
    새 목록을 읽는다. 조각이 남았는데 어느 앞부분도 읽히지 않으면(조각이 덜 남았거나 첫 조각을 잃었다) 읽힌 것은 None 이다. 조각이
    남았는지는 빈 자리에서 멈추지 않고 끝까지 본다(`_chunk_entries`) — 첫 조각만 잃은 판을 "흔적 없음" 으로 읽으면, 다른 판마저 잃었을
    때 빈 색인이 되어 남은 비밀을 두고 다 지웠다고 한다."""
    found = _chunk_entries(kr, head)
    parts: list[str] = []
    for i in range(1, _MAX_CHUNKS + 1):   # 1 부터 이어진 조각
        if i not in found:
            break
        parts.append(found[i])
    for end in range(1, len(parts) + 1):
        parsed = _parse_index("".join(parts[:end]))
        if parsed is not None:
            return True, parsed
    return bool(found), None


def _read_index(kr, rid: str, agent_id: str) -> _Index:
    """색인 — 읽을 수 있는 판의 목록. 온전한 판(머리 · 조각 · 지문이 맞는 판)이 있으면 그중 차례 수가 가장 큰 것이고, 없으면 머리
    없이 남은 조각 중 색인으로 읽히는 판들(쓰다 끊긴 판이거나 머리만 잃은 판)을 합친 것이다.

    읽을 수 있는 판은 어느 것이든 실제를 덮는다 — 이 모듈이 끝까지 쓴 글(머리가 맞거나, 머리만 없는 같은 글)이고, 값은 두 판이 다
    적은 뒤에야 쓰고 두 판이 지우기 전에 지우기 때문이다(한 판이 어느 쓰기에 멈춰 있으면 그 뒤로 값이 늘지 않았다 — 값을 늘리는
    쓰기는 그 판도 끝까지 다시 쓴다). 그래서 다른 판이 망가져 있어도(머리가 남은 망가진 판 · 색인으로 읽히지 않는 조각) 읽을 수 있는
    판으로 읽는다. 머리 없이 읽은 판은 그 자리도 버리지 않는다 — 합친 목록을 혼자 덮는 판이 `slot` 이라, 다시 쓸 때 다른 판을 먼저
    끝까지 쓰고 그 판을 마지막에 쓴다(남은 하나뿐인 판을 먼저 덮어쓰다 끊기면 목록이 통째로 사라진다). 남은 두 판이 서로를 덮지
    못하면 `slot` 은 None 이고 색인을 다시 쓰지 않는다(`_write_index`).

    읽을 수 있는 판이 하나도 없는데 판의 흔적(머리 · 조각)이 있으면 `SecureStorageUnavailable` 이다 — 지울 목록을 모르는 채로 다
    지웠다고 하지 않고, 남은 앱을 잊은 새 색인으로 덮지 않는다. 이 모듈의 쓰기 · 지우기가 끊겨서는 그렇게 되지 않는다: 한 판을 쓰는
    동안 다른 판은 그대로이고, 판을 사라지게 하지 않으며(`_write_index_copy`), 옛 조각은 머리를 쓰기 전에 지우고, 색인을 지울 때는
    한 조각짜리 빈 목록으로 다시 쓴 뒤 지운다(`_erase_index`). 흔적도 없으면 빈 색인이다."""
    intact: list[tuple[int, dict[str, list[str]], str]] = []
    leftovers: list[tuple[int, dict[str, list[str]], str]] = []
    headed = unreadable = False
    for slot in _INDEX_SLOTS:
        head = _index_key(rid, agent_id, slot)
        raw = _raw_get(kr, head)
        if raw is None:
            present, parsed = _leftover(kr, head)
            if parsed is not None:
                leftovers.append((parsed[0], parsed[1], slot))
            elif present:
                unreadable = True
            continue
        headed = True
        parsed = _parse_index(_assemble(kr, head, raw))
        if parsed is not None:
            intact.append((parsed[0], parsed[1], slot))
    if intact:
        seq, listed, slot = max(intact, key=lambda copy: copy[0])   # 같으면 앞 칸(a)
        settled = len(intact) == len(_INDEX_SLOTS) and all(other[:2] == (seq, listed) for other in intact)
        return _Index(listed, seq, slot, settled)
    if leftovers:
        merged: dict[str, set[str]] = {}
        for _seq, listed, _slot in leftovers:
            for app_id, names in listed.items():
                merged.setdefault(app_id, set()).update(names)
        apps = {app_id: sorted(names) for app_id, names in merged.items()}
        # 합친 목록을 혼자 덮는 판 — 둘이면 차례 수가 큰 쪽, 같으면 앞 칸(a). 이 모듈이 남기는 두 판은 늘 한 번의 쓰기만큼 다르므로
        # (늘리는 쓰기면 새 판, 줄이는 쓰기면 옛 판이 다른 판을 덮는다) 하나는 있다 — 없으면 바깥에서 고쳐 쓴 판이다.
        covering = [(seq, slot) for seq, listed, slot in leftovers if listed == apps]
        source = max(covering, key=lambda copy: copy[0])[1] if covering else None
        return _Index(apps, max(seq for seq, _apps, _slot in leftovers), source, False)
    if headed or unreadable:
        raise SecureStorageUnavailable()
    return _Index({}, 0, None, True)


def _chosen_last(chosen: Optional[str]) -> tuple[str, ...]:
    """두 판 — 목록을 증명하는 판(`_read_index` 의 `slot`)을 마지막에. 쓰기 · 지우기가 어느 판에서 끊겨도 그 판은 다른 판을 끝까지 쓴
    뒤에야 만진다(머리 없이 남은 판이어도)."""
    return tuple(sorted(_INDEX_SLOTS, key=lambda slot: slot == chosen))


def _index_text(seq: int, apps: dict[str, list[str]]) -> str:
    return json.dumps({"v": _HEAD_VERSION, "seq": seq, "apps": apps}, separators=(",", ":"), sort_keys=True)


def _write_index_copy(kr, head: str, text: str) -> None:
    """색인의 한 판을 쓴다 — 값과 같은 꼴(`_write_value`)이고 하나만 다르다: 머리 없이 조각이 남은 판(머리 쓰기가 끊겼거나 머리를
    잃은 판)이면 새 머리를 먼저 쓴다. 그런 판의 첫 조각을 지운 뒤 쓰기가 끊기면 머리도 첫 조각도 없어 판이 통째로 사라진다 — "판이
    없었다" 와 가릴 수 없어, 남은 판마저 잃으면 빈 색인으로 읽힌다. 머리가 먼저 있으면 끊긴 판은 머리가 남은 망가진 판이다(읽을 판이
    없으면 거절이다). 그래서 이 모듈의 쓰기는 색인의 판을 사라지게 하지 않는다 — 판을 지우는 것은 값을 다 지운 뒤의 `_erase_index`
    뿐이다."""
    if _raw_get(kr, head) is None and _raw_get(kr, _chunk_key(head, 1)) is not None:
        _raw_set(kr, head, _head_text(text, len(_split(text))))
    _write_value(kr, head, text)


def _write_index(kr, rid: str, agent_id: str, current: _Index, apps: dict[str, list[str]]) -> None:
    """`apps` 를 두 판에 같은 차례 수(`current.seq + 1`)로 쓴다 — 목록을 증명하는 판(`current.slot`)이 아닌 쪽을 먼저 끝까지, 그 판을
    마지막에. 한 판을 쓰는 동안 다른 판은 그대로이므로 어디서 끊겨도 목록을 증명하는 판이 하나는 남는다. 부르는 쪽은 이것이 돌아온
    뒤에야 값을 쓴다. 비었으면 두 판을 지운다(`_erase_index`).

    머리 없이 남은 두 판이 서로를 덮지 못하면(`slot` 이 None 인데 색인이 있다) 키링을 만지기 전에 `SecureStorageUnavailable` 이다 —
    어느 판을 먼저 덮어써도 끊기는 순간 그 판에만 적힌 이름을 잃는다. 읽기와 `delete_agent` 는 그대로 된다(합친 목록을 쓴다)."""
    tidy = {app_id: sorted(set(names)) for app_id, names in sorted(apps.items()) if names}
    if not tidy:
        _erase_index(kr, rid, agent_id, current)
        return
    if current.slot is None and current.seq:
        raise SecureStorageUnavailable()
    text = _index_text(current.seq + 1, tidy)
    for slot in _chosen_last(current.slot):
        _write_index_copy(kr, _index_key(rid, agent_id, slot), text)


def _erase_index(kr, rid: str, agent_id: str, current: _Index) -> None:
    """두 판을 지운다 — 값은 이미 다 지웠다(색인은 값을 지운 뒤에 줄인다). 먼저 두 판을 한 조각짜리 빈 목록으로 다시 쓴 뒤 지운다:
    여러 조각짜리 판을 바로 지우다 끊기면 머리 없이 앞 조각만 남아 색인으로 읽히지 않고(읽을 판이 그것뿐이면 `_read_index` 는
    거절한다), 한 조각짜리 빈 목록은 어디서 끊겨도 빈 색인으로 읽힌다. 판이 하나도 없으면 다시 쓸 것이 없다. 남은 두 판이 서로를 덮지 못해도
    (`slot` 이 None) 지운다 — 적힌 값을 이미 다 지웠으니 지킬 것이 없다."""
    order = _chosen_last(current.slot)
    if not (current.slot is None and current.settled):
        empty = _index_text(current.seq + 1, {})
        for slot in order:
            _write_index_copy(kr, _index_key(rid, agent_id, slot), empty)
    for slot in order:
        _delete_value(kr, _index_key(rid, agent_id, slot))


def _index_add(kr, rid: str, agent_id: str, app_id: str, field: str) -> None:
    index = _read_index(kr, rid, agent_id)
    if index.settled and field in index.apps.get(app_id, ()):
        return
    apps = {name: list(fields) for name, fields in index.apps.items()}
    if field not in apps.setdefault(app_id, []):
        apps[app_id].append(field)
    # 두 판이 맞지 않으면(쓰다 끊긴 판 · 망가진 판) 이미 적힌 칸이어도 두 판을 다시 쓴다 — 값은 두 판이 다 적은 뒤에야 쓴다.
    _write_index(kr, rid, agent_id, index, apps)


def _index_drop(kr, rid: str, agent_id: str, app_id: str, dropped: set[str]) -> None:
    index = _read_index(kr, rid, agent_id)
    current = index.apps.get(app_id, [])
    remaining = [name for name in current if name not in dropped]
    if index.settled and remaining == current:
        return
    apps = {name: list(fields) for name, fields in index.apps.items() if name != app_id}
    if remaining:
        apps[app_id] = remaining
    _write_index(kr, rid, agent_id, index, apps)


# ── 공개 동작 ──────────────────────────────────────────────────────────────

def _writer(agent_id: str, root: RootLike) -> tuple[Path, str, object]:
    """쓰기 · 지우기의 (뿌리, root_id, 백엔드) — 잠금부터 본다(잠금 밖이면 키링을 고르지도 않는다)."""
    base = root_path(root)
    _require_held(base, agent_id)
    return base, root_id(base), _load_backend()


def put(agent_id: str, app_id: str, field: str, value: str, *, root: RootLike = None) -> None:
    """(에이전트, 앱, 칸)에 `value` 를 둔다 — 있으면 바꾼다. 2,560 바이트를 넘는 값은 나눠 담는다. 그 에이전트의 `lock` 안에서만 부른다.

    `value` 는 비어 있지 않은 글(NUL 없음, UTF-8 로 32 KiB 까지)이다. 꼴이 틀린 id · 칸 · 값은 `ValueError`, 잠금 밖이면
    `LockNotHeld`, 키링을 쓸 수 없으면 `SecureStorageUnavailable`."""
    _check_agent(agent_id)
    _check_app(app_id)
    _check_field(field)
    _check_value(value)
    _base, rid, kr = _writer(agent_id, root)
    _index_add(kr, rid, agent_id, app_id, field)   # 색인을 먼저 — 끊겨도 색인이 실제를 덮는다
    _write_value(kr, _head_key(rid, agent_id, app_id, field), value)


def get(agent_id: str, app_id: str, field: str, *, root: RootLike = None) -> Optional[str]:
    """(에이전트, 앱, 칸)의 값 — 없거나 쓰다 끊긴 값(조각 빠짐 · 지문 불일치)이면 `None`. 잠금 안이든 밖이든 부른다(밖이면 잠금을
    스스로 잡는다). 꼴이 틀린 입력은 `ValueError`, 키링을 쓸 수 없으면 `SecureStorageUnavailable`, 잠금을 못 잡으면 `TimeoutError`."""
    _check_agent(agent_id)
    _check_app(app_id)
    _check_field(field)
    base, rid, kr = _store(agent_id, root)
    with lock(agent_id, root=base):
        return _read_value(kr, _head_key(rid, agent_id, app_id, field))


def has(agent_id: str, app_id: str, field: str, *, root: RootLike = None) -> bool:
    """(에이전트, 앱, 칸)에 읽을 수 있는 값이 있는가 — `get(...) is not None` 과 같다(값을 돌려주지 않는다). 예외는 `get` 과 같다."""
    return get(agent_id, app_id, field, root=root) is not None


def get_at_root_id(root_id: str, agent_id: str, app_id: str, field: str) -> Optional[str]:
    """다른 데이터 뿌리(`root_id` — 그 뿌리 경로의 해시, `root_id()` 의 값)에 둔 (에이전트, 앱, 칸)의 값 — 읽기만 한다. 없거나 쓰다 끊긴
    값이면 `None`.

    옮긴 데이터 뿌리의 신원 열쇠를 지금 뿌리로 다시 잇는 자리(`backend.nostr_identity.relink`) 하나가 부른다. 그 뿌리의 경로를 모르므로
    잠금을 잡지 않는다 — 쓰는 중인 조각을 읽으면 지문이 안 맞아 `None` 이다. 지우거나 쓰는 짝은 일부러 두지 않는다: 뿌리를 옮긴 것이
    아니라 복사해 두 판이 함께 돌 수 있어, 옛 뿌리의 칸을 지우면 다른 설치의 비밀을 지운다. 꼴이 틀린 입력은 `ValueError`, 키링을 쓸
    수 없으면 `SecureStorageUnavailable`."""
    if not isinstance(root_id, str) or not _ROOT_ID_RE.fullmatch(root_id):
        raise ValueError("invalid root id")
    _check_agent(agent_id)
    _check_app(app_id)
    _check_field(field)
    return _read_value(_load_backend(), _head_key(root_id, agent_id, app_id, field))


def delete(agent_id: str, app_id: str, field: str, *, root: RootLike = None) -> bool:
    """(에이전트, 앱, 칸) 하나를 지운다 — 무언가 지웠으면 True. 그 에이전트의 `lock` 안에서만 부른다. 예외는 `put` 과 같다."""
    _check_agent(agent_id)
    _check_app(app_id)
    _check_field(field)
    _base, rid, kr = _writer(agent_id, root)
    removed = _delete_value(kr, _head_key(rid, agent_id, app_id, field))
    _index_drop(kr, rid, agent_id, app_id, {field})   # 색인은 마지막에
    return removed


def fields(agent_id: str, app_id: str, *, root: RootLike = None) -> list[str]:
    """색인에 적힌 (에이전트, 앱)의 칸 이름들(정렬). 값은 읽지 않는다. 예외는 `get` 과 같다."""
    _check_agent(agent_id)
    _check_app(app_id)
    base, rid, kr = _store(agent_id, root)
    with lock(agent_id, root=base):
        return list(_read_index(kr, rid, agent_id).apps.get(app_id, ()))


def apps(agent_id: str, *, root: RootLike = None) -> list[str]:
    """색인에 적힌 에이전트의 앱 id 들(정렬) — 에이전트를 지우기 전에 앱마다 `app_oauth.revoke` 를 부를 목록이다. 예외는 `get` 과 같다."""
    _check_agent(agent_id)
    base, rid, kr = _store(agent_id, root)
    with lock(agent_id, root=base):
        return sorted(_read_index(kr, rid, agent_id).apps)


def delete_all(agent_id: str, app_id: str, *, root: RootLike = None) -> int:
    """(에이전트, 앱)의 칸을 모두 지운다 — 색인의 칸과 알려진 칸(`KNOWN_FIELDS`). 지운 칸 수를 돌려준다(없으면 0). 그 에이전트의
    `lock` 안에서만 부른다.

    `Disconnect` · `Remove` 가 `app_oauth.revoke` 다음에 부른다 — 철회가 실패해도 부른다. `APP_CLIENT` 를 주면 그 앱의 사람이 넣은
    OAuth client 자격을 지운다. 예외는 `put` 과 같다."""
    _check_agent(agent_id)
    _check_app(app_id)
    _base, rid, kr = _writer(agent_id, root)
    names = set(_read_index(kr, rid, agent_id).apps.get(app_id, ())) | set(KNOWN_FIELDS)
    removed = sum(1 for name in sorted(names) if _delete_value(kr, _head_key(rid, agent_id, app_id, name)))
    _index_drop(kr, rid, agent_id, app_id, names)
    return removed


def delete_agent(agent_id: str, *, root: RootLike = None) -> int:
    """에이전트의 항목을 모두 지운다(색인의 모든 앱 → 색인 자신). 지운 칸 수를 돌려준다. 그 에이전트의 `lock` 안에서만 부른다. 예외는
    `put` 과 같다.

    제공자 쪽 철회는 하지 않는다 — 부르는 쪽이 먼저 `apps(agent_id)` 의 앱마다 `app_oauth.revoke` 를 부른다."""
    _check_agent(agent_id)
    _base, rid, kr = _writer(agent_id, root)
    index = _read_index(kr, rid, agent_id)   # 읽히지 않는 색인이면 여기서 멈춘다 — 지울 목록을 모른 채 끝났다고 하지 않는다
    removed = 0
    for app_id in sorted(index.apps):
        for name in sorted(set(index.apps[app_id]) | set(KNOWN_FIELDS)):
            if _delete_value(kr, _head_key(rid, agent_id, app_id, name)):
                removed += 1
    _erase_index(kr, rid, agent_id, index)   # 색인은 마지막에 — 끊기면 다음 호출이 남은 판으로 남은 것을 다시 찾는다
    return removed

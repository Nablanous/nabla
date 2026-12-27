"""Settings › Connections 의 서버 쪽 — API 키를 OS 키링에 넣고 빼는 일과, 개인 에이전트가 붙을 원격 MCP 주소 읽기.

화면(`frontend/src/features/settings-connect/`)은 새 라우트 없이 이미 있는 라우트를 읽고 쓴다 — 만들 때(2026-10-23)는 새 라우트를 더하면
내부 미리보기 앱 Lab 의 라우트 대장에도 줄이 필요했고 그 대장이 보류 중이었다. Lab 이 있던 때의 이유이고 Lab 은 2026-10-26 에 없어졌다(#260, 분야 12).

- **API 키**: `PUT /api/settings/api-keys` 가 `store: "keyring"` 을 받으면 이 모듈의 `save_key` · `remove_key` 를 지난다. 새 값은 OS 키링에만
  간다(`provider_keys` → MK2 의 `app_secrets`) — `.env` 는 옛 자리라 읽고(어디서 왔는지 알리려고) 지우기만 하고 쓰지 않는다. 키링을 쓸 수
  없으면 503 이고 아무것도 바뀌지 않는다. `store` 를 빼면 그 라우트는 예전처럼 `.env` 를 쓴다(다른 호출자 — 설치본 업데이트 스모크 — 를 위해 둔다).
  MCP 서버만 받는 토큰(등록표 · Bundle 의 `secret_env`, 슬롯의 `mcp_only`)은 키링의 `mcp` 칸에 두고 이 프로세스 환경에 올리지 않는다 — MCP 서버를
  띄우기 직전에 읽어 그 자식 프로세스의 환경에만 싣고, CLI 노드의 설정 파일(`nabla-mcp-*.json`)에는 `${...}` 자리표시자만 쓴다(`mcp.registry.SecretHandoff`).
- **구독**: 로그인 명령은 `agent_installers.LOGIN_COMMANDS`(공식 고정 argv, D474)이고 화면은 `GET /api/agent-catalog` 의 `logins` 로 그것을
  읽는다. 로그인은 기존 앱 안 로그인 창(`POST /api/registry/roster/{id}/login`)이 열고, 상태는 `GET /api/registry/roster/{id}/status` 다.
- **개인 에이전트**: 원격 MCP 주소는 사람이 설정한 것만 보인다. 지금 그런 설정은 #205(dot OAuth)가 `nabla mcp serve-remote --oauth-issuer`
  로 남기는 `config/mcp-oauth/state.json` 의 `settings.resource` 하나다 — 그 파일의 `settings` 만 읽고 쓰지 않는다. 없으면 "설정 안 됨" 이고
  주소를 짓지 않는다. 그 주소는 게이트웨이의 공개 이름 하나의 HTTPS 출처(`https://mcp.nablanous.com/mcp` 꼴, D553)여야 보인다. 화면은 `GET /api/connections` 의 `remote_mcp` 로 읽는다.

값은 어떤 응답 · 감사 기록 · 오류 문장에도 실리지 않는다.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from backend import storage

VALUE_MAX = 8192          # 붙여 넣는 키 하나의 상한(글자) — MK2 의 값 상한(32 KiB)보다 좁다

# 화면에 그대로 가는 문장(표시면이라 영어다) — 값 · 이름을 싣지 않는다
NOT_A_SLOT = "Nabla doesn't use a key by that name"
BAD_VALUE = "Paste the key on one line, without spaces"
SHELL_ONLY = "This key comes from your shell environment. Remove it there to disconnect."
ONE_AT_A_TIME = "Send one key at a time"
BAD_STORE = "store must be keyring"

_CONNECTION_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
NOT_CONFIGURED = {"configured": False, "url": None, "source": None, "oauth_connections": []}


class ConnectError(ValueError):
    """라우트가 `status` 로 옮기는 거절 — 문장은 표시면이라 영어이고 값을 싣지 않는다."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ── API 키 ──────────────────────────────────────────────────────────────

_MAX_COPIES = 256         # `.env` 에서 한 이름의 줄을 지우는 되풀이의 상한 — 줄이 매번 하나씩 줄어 끝나지만, 쓰기가 먹지 않는 파일에서 돌지 않게


def old_copy(name: str) -> Optional[bool]:
    """`.env` 에 이 이름의 값이 남아 있는가 — 다음 기동에 `env.load_env` 가 올릴 줄이 하나라도 있으면 True, 없으면 False, 파일을 못 읽으면 None(모른다).
    값은 이 함수 안에서만 읽고 버린다.

    `load_env` 와 같은 규칙으로 읽는다(`env.iter_dotenv` — U+2028 류에서도 줄을 나눈다). 이름은 `env` 의 정규화로 견준다 — Windows 에서는
    `openai_api_key=` 줄도 같은 변수로 올라간다. 같은 이름의 줄이 여럿이면 어느 것이든 평문이고, `load_env` 는 그중 첫 줄을 올린다."""
    from backend import api_keys
    from backend.env import _norm, iter_dotenv

    path = api_keys.env_path()
    try:
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    want = _norm(name)
    return any(value and _norm(key) == want for key, value in iter_dotenv(text))


def _drop_old_copies(name: str) -> Optional[bool]:
    """`.env` 에서 이 이름의 줄을 모두 지우고 다시 읽어 확인한다 — 돌려주는 값은 `old_copy` 의 것(False 면 다 지웠다).

    `credentials.edit_dotenv` 는 이름이 맞는 첫 줄만 지우므로 바뀌는 것이 없을 때까지 부른다. 그 함수가 지우지 못하는 꼴(소문자 이름 · U+2028 뒤에
    숨은 줄)이나 쓰기 실패가 남긴 줄은 확인에서 드러난다 — 남은 줄은 다음 기동에 키링보다 먼저 올라오므로(셸 > `.env` > 키링) 부르는 쪽이 사람에게 알린다."""
    from backend import api_keys, credentials

    path = api_keys.env_path()
    for _ in range(_MAX_COPIES):
        try:
            if not credentials.edit_dotenv(path, {name: ""}):
                break
        except (OSError, ValueError):         # 잠긴 파일 · UTF-8 이 아닌 파일(UnicodeDecodeError 도 ValueError 다)
            break
    return old_copy(name)


def _forget_process_copy(name: str) -> None:
    """이 프로세스의 환경에서 키를 치우고, 키링이 올렸다는 기억(`provider_keys.supplied`)도 같은 자리에서 잊는다(`provider_keys.withdraw` — 한
    잠금 안에서) — 둘을 떼어 놓으면 사본이 남은 채 출처만 잊혀 다음 끊기가 그 사본을 셸의 키로 읽는다. `.env` 는 열지 않는다(키가 키링에만
    있었으면 그 파일의 문제가 끊기를 막지 않는다)."""
    from backend import availability, provider_keys

    provider_keys.withdraw(name)
    availability.forget_checks()


# 넣기와 끊기는 이 프로세스 안에서 차례로 돈다(#293 리뷰) — 겹치면 끊긴 키가 이 프로세스에 남거나 넣은 키가 빠진다. 키링 I/O 를 품어 길지만
# 상태 읽기는 이 잠금을 쥐지 않는다(값과 출처의 짝은 `provider_keys._PROCESS_LOCK` 이 지킨다).
_CHANGING = threading.RLock()


def _mcp_changed() -> None:
    """MCP 서버의 연결 판정 캐시를 잊는다 — 토큰이 생기거나 없어지면 그 판정(`mcp.registry.check_connectable`, 15초)이 바로 바뀌어야 한다."""
    from backend import optional_modules

    if not optional_modules.present("backend.mcp.registry"):
        return                              # MCP 처리 코드가 없는 설치(공개판, D663) - 잊을 판정이 없다
    from backend.mcp import registry as mcp_registry

    mcp_registry.clear_cache()


def _apps_for(slot: dict[str, Any]) -> tuple[str, str]:
    """(이 키를 두는 키링 칸, 다른 칸). MCP 서버만 받는 키는 `mcp`(프로세스 환경에 올리지 않는다), 나머지는 `api-keys`."""
    from backend import provider_keys

    if slot.get("mcp_only"):
        return provider_keys.MCP_APP, provider_keys.APP
    return provider_keys.APP, provider_keys.MCP_APP


def _clean_value(value: Any) -> str:
    from backend import credentials

    if not isinstance(value, str):
        raise ConnectError(BAD_VALUE)
    text = value.strip()
    if (not text or len(text) > VALUE_MAX or "\x00" in text or credentials.has_line_break(text)
            or any(ch.isspace() for ch in text)):
        raise ConnectError(BAD_VALUE)
    return text


def _slot(name: Any) -> dict[str, Any]:
    """열쇠 구멍(`api_keys.slots()`) 하나 — 키 이름으로 쓸 수 없거나 구멍이 아니면 404 `NOT_A_SLOT`."""
    from backend import api_keys, credentials

    if isinstance(name, str) and credentials.is_env_name(name):
        for slot in api_keys.slots():
            if slot.get("env") == name:
                return slot
    raise ConnectError(NOT_A_SLOT, 404)


def check_name(name: Any) -> str:
    """열쇠 구멍의 이름이고 키 이름으로 쓸 수 있는가 — 아니면 404 `NOT_A_SLOT`."""
    return _slot(name)["env"]


OLD_COPY_LEFT = "Saved in secure storage, but the old line in the .env file couldn't be removed. Delete it by hand."
OLD_COPY_UNREAD = "Saved in secure storage, but the .env file couldn't be read. Delete any line for this key from it by hand."
OLD_SECURE_COPY = "Saved in secure storage, but an older copy kept there for another use couldn't be removed. Save the key again."
REMOVED_COPY_LEFT = "Disconnected, but a line for this key is still in the .env file. Delete it by hand, or it comes back when Nabla restarts."
REMOVED_COPY_UNREAD = "Disconnected, but the .env file couldn't be read. Delete any line for this key from it by hand."


class OldCopyLeft(ConnectError):
    """키링 쪽 일(넣기 · 지우기)은 끝났는데 옛 사본(`.env` 의 줄 · 키링의 다른 칸)이 남았거나 그것을 확인하지 못했다 — 일은 일어났으므로(라우트가
    감사에 적는다) 실패가 아니라 남은 일을 알리는 409 다. 응답의 `code`(`CODE`)로 화면이 "저장 · 끊기는 됐다" 를 안다(문장을 맞대 보지 않게)."""

    CODE = "old_copy_left"

    def __init__(self, message: str = OLD_COPY_LEFT, *, changed: bool = True):
        super().__init__(message, 409)
        self.changed = changed       # 이번 요청이 무언가 바꿨는가 — 아니면(확인만 못 한 다시 끊기) 감사에 또 적지 않는다


def save_key(name: Any, value: Any) -> None:
    """키 하나를 OS 키링에 둔다 — 끊기와 겹치지 않게 차례로 돈다(`_CHANGING`). 하는 일은 `_save_key` 다."""
    with _CHANGING:
        _save_key(name, value)


def _save_key(name: Any, value: Any) -> None:
    """키 하나를 OS 키링에 둔다. `.env` 에 같은 이름의 줄이 있으면 모두 지운다(키링이 유일한 자리가 된다).

    두는 칸은 슬롯이 정한다(`_apps_for`). Nabla 프로세스 안에서 쓰는 키(`api-keys`)는 이 프로세스가 바로 쓰게 환경에 올린다. MCP 서버만 받는 키
    (`mcp`, 슬롯의 `mcp_only`)는 올리지 않는다 — 서버를 띄울 때 그 자식 환경에만 간다(`mcp.registry.SecretHandoff`). 그 이름의 옛 사본(`.env` 나
    옛 `api-keys` 칸에서 올라온 값)이 이 프로세스에 남아 있으면 치운다 — MCP 쪽은 환경의 값을 먼저 쓰므로 남기면 옛 토큰이 쓰인다.

    순서가 중요하다 — 키링에 먼저 쓰고(실패하면 아무것도 바꾸지 않는다), 이 프로세스의 환경을 맞춘 뒤 옛 사본을 지운다: `.env` 의 모든 줄, 그리고
    키링의 다른 칸에 남은 같은 이름(슬롯의 쓰임이 바뀐 뒤의 사본). 그 지우기만 실패하면 키는 이미 들어갔으므로 500 이 아니라 그 사실을 말하는
    `OldCopyLeft`(409)다 — 그대로 두면 다음 기동에 옛 값이 먼저 올라온다(셸 > `.env` > 키링)."""
    from backend import availability, provider_keys
    from backend.env import is_nabla_env

    slot = _slot(name)
    name = slot["env"]
    text = _clean_value(value)
    mcp_registry = importlib.import_module("backend.mcp.registry") if slot.get("mcp") else None     # MCP 가 받는 칸만(공개판에는 없다, D663)
    if slot.get("mcp") and len(text) < mcp_registry.REDACT_MIN:
        # MCP 서버가 받는 값은 출력에서 가려야 하는데 이보다 짧은 값은 가릴 수 없다 — 넘길 때도 같은 하한으로 거절한다(`ShortSecret`, #219 리뷰 e P2)
        raise ConnectError(mcp_registry.SHORT_TOKEN)
    app, other = _apps_for(slot)
    try:
        provider_keys.put(name, text, root=storage.root(), app=app)
    except provider_keys.Unavailable as exc:
        raise ConnectError(str(exc), 503) from None
    except provider_keys.Busy as exc:
        raise ConnectError(str(exc), 409) from None
    except ValueError as exc:
        raise ConnectError(str(exc)) from None
    if app == provider_keys.APP:
        provider_keys.publish(name, text)     # 값과 출처를 한 잠금 안에서 함께 올린다
        availability.forget_checks()
    elif name in provider_keys.supplied() or is_nabla_env(name):
        _forget_process_copy(name)
    _mcp_changed()
    old = old_copy(name)
    left = _drop_old_copies(name) if old else old
    try:
        provider_keys.remove(name, root=storage.root(), app=other)
        stale_checked = True
    except (provider_keys.Unavailable, provider_keys.Busy):
        stale_checked = False
    if left is not False:
        raise OldCopyLeft(OLD_COPY_LEFT if left else OLD_COPY_UNREAD)
    if not stale_checked:
        raise OldCopyLeft(OLD_SECURE_COPY)


def remove_key(name: Any) -> bool:
    """키 하나를 끊는다 — 넣기와 겹치지 않게 차례로 돈다(`_CHANGING`). 하는 일은 `_remove_key` 다."""
    with _CHANGING:
        return _remove_key(name)


def _remove_key(name: Any) -> bool:
    """키 하나를 끊는다 — 키링(두 칸 모두) · `.env` 의 모든 줄 · 이 프로세스의 환경에서. 무언가 끊었으면 True(없던 것을 끊으면 False — 두 번 불러도 같다).

    순서가 약속이다.
    1. 키링의 두 칸에서 지우고 다시 읽어 확인한다(`provider_keys.remove`). 쓸 수 없거나 바쁘면 503 · 409 이고 이 프로세스의 사본 · `.env` 는
       바꾸지 않는다 — 지웠는지 모르는 채 끊었다고 하면 다음 기동의 `hydrate` 나 다음 MCP 기동이 되살린다. 그래서 키링이 바쁘면 `.env` 에만 있는
       키도 기다린다(키링에 사본이 없다고 확인할 수 없다). 첫 칸을 지운 뒤 둘째 칸에서 실패하면 다시 누르는 것으로 끝난다.
    2. `.env` 에 이 키의 줄이 있으면 모두 지운다. 키가 키링에만 있었으면 `.env` 를 열지 않는다.
    3. 이 프로세스의 사본과 그 출처를 함께 치운다(`_forget_process_copy`). 2 가 다 지우지 못했어도 치우고 남은 줄을 409(`OldCopyLeft`)로 알린다 —
       끊기는 일어났으므로 라우트가 감사에 적고, 다시 누르면 남은 줄만 다시 지운다.

    셸이 정한 값은 Nabla 가 지울 수 없어 거절한다(`SHELL_ONLY`) — 이 프로세스의 사본만 지우면 화면은 끊긴 것처럼 보이다가 재시작에 되살아난다.
    `.env` 를 읽을 수 없으면 줄이 남았는지 모르므로, 그 파일이 확인될 때까지 다시 끊어도 성공이 아니라 `OldCopyLeft`(`REMOVED_COPY_UNREAD`)다."""
    from backend import provider_keys
    from backend.env import is_nabla_env

    slot = _slot(name)
    name = slot["env"]
    old = old_copy(name)
    secure = False
    for app in _apps_for(slot):
        try:
            secure = provider_keys.remove(name, root=storage.root(), app=app) or secure
        except provider_keys.Unavailable as exc:
            raise ConnectError(str(exc), 503) from None
        except provider_keys.Busy as exc:
            raise ConnectError(str(exc), 409) from None
    if not (old or secure or name in provider_keys.supplied()):
        live = os.environ.get(name)
        if old is None and not (live and not is_nabla_env(name)):
            # `.env` 를 읽을 수 없다 — 줄이 남았는지 모르므로 끊었다고 하지 않는다. 앞선 끊기가 키링 · 이 프로세스의 사본을 이미 치웠어도 그 파일이
            # 확인될 때까지 다시 누를 때마다 같은 알림이다 — 성공으로 답하면 파일이 다시 읽힐 때 다음 기동이 옛 값을 되살린다(#219 리뷰 d P2).
            # 이 프로세스에 `.env` 가 올린 사본이 남았으면 그것만 치운다(그때만 끊기가 일어난 것이라 감사에 적는다)
            if live:
                _forget_process_copy(name)
                _mcp_changed()
            raise OldCopyLeft(REMOVED_COPY_UNREAD, changed=bool(live))
        if live:
            raise ConnectError(SHELL_ONLY, 409)
        return False
    left = _drop_old_copies(name) if old else old
    _forget_process_copy(name)
    _mcp_changed()
    if left is not False:
        raise OldCopyLeft(REMOVED_COPY_LEFT if left else REMOVED_COPY_UNREAD)
    return True


# ── 개인 에이전트의 원격 MCP 주소 ─────────────────────────────────────────────

def oauth_state_path() -> Path:
    """#205 의 OAuth 상태 파일 자리(`mcp_oauth.store_path()` 와 같다 — 그 모듈이 생기면 시험이 둘을 맞대 본다)."""
    return storage.root() / "config" / "mcp-oauth" / "state.json"


def _public_resource(settings: Any) -> Optional[str]:
    if not isinstance(settings, dict):
        return None
    issuer, resource = settings.get("issuer"), settings.get("resource")
    if not isinstance(issuer, str) or not isinstance(resource, str) or resource != issuer + "/mcp" or len(issuer) > 300:
        return None
    try:
        parts = urlsplit(issuer)
        port = parts.port
    except ValueError:
        return None
    from backend import optional_modules

    if not optional_modules.present("backend.mcp.public_host"):
        return None                         # 원격 MCP 게이트웨이가 없는 설치(공개판, D663) - 원격 주소가 없다
    from backend.mcp.public_host import public_name

    try:
        host = public_name(parts.hostname or "")              # `mcp_oauth.configure` 와 같은 규칙 - 공개 이름 하나, 포트 · 경로 없음(D553)
    except ValueError:
        return None
    if (parts.scheme != "https" or issuer != "https://" + host or port is not None or parts.path or parts.query or parts.fragment
            or parts.username is not None or parts.password is not None):
        return None
    return resource


def _remote_access(doc: dict, user: dict, conn: dict, now: float) -> dict | None:
    """이미 읽은 설정에서 유효한 승인들의 공통 도구만 남긴다. 키 · 토큰 · 해시를 조회하지 않는다."""
    profile = user.get("tools")
    families, access = doc.get("families"), doc.get("access")
    if (not isinstance(profile, list) or not all(isinstance(tool, str) for tool in profile)
            or not isinstance(families, dict) or not isinstance(access, dict)
            or not isinstance(user.get("email"), str) or not user["email"] or not conn.get("created_at")
            or (user.get("tenant") and user["tenant"] != conn["tenant"])):
        return None
    try:
        from backend import mcp_oauth, network_mail
        from backend.mcp import oauth_scopes
    except ImportError:
        return None

    grants = []
    reconnect = False
    for item in access.values():
        if not isinstance(item, dict) or not isinstance(item.get("family"), str):
            return None
        family = families.get(item["family"])
        if not isinstance(family, dict) or family.get("connection") != conn["id"]:
            continue
        if (not mcp_oauth._is_number(family.get("expires")) or not mcp_oauth._is_number(item.get("expires"))
                or not isinstance(item.get("scope"), str) or not isinstance(family.get("revoked"), bool)):
            return None
        if (family["revoked"] or family["expires"] <= now
                or not mcp_oauth._family_matches_user(doc, family, user)):
            reconnect = True
            continue
        if item["expires"] > now:
            grants.append(oauth_scopes.served(item["scope"], profile, conn))
    if grants:
        tools = frozenset.intersection(*grants)
        # 보낼 상대가 없으면 `send_message` 는 열려 있어도 쓸 수 없다. 상대는 보내기와 같은 판정으로 센다 - 명시적 짝만이 아니라
        # 주인의 신뢰 정책이 연 같은 주인의 비서도 든다(D741). 짝 목록만 세면 정책이 켜져 있어도 Agent messages 줄이 Read only 로 보인다
        if "send_message" in tools and not network_mail.has_reachable_peer(conn):
            tools = tools - {"send_message"}
        return {"tools": sorted(tools)}
    return {"reconnect": True} if reconnect else None


def remote_mcp() -> dict[str, Any]:
    """개인 에이전트가 붙을 원격 MCP 주소 — 사람이 설정한 것만. 설정이 없거나 꼴이 틀리면 `NOT_CONFIGURED`.

    `oauth_connections` 는 OAuth 로 붙을 수 있는 사람의 연결 가운데 지금도 살아 있는 같은 연결이고 구역이 있는 것이다(`mcp_oauth._user` 판정과 공개 입구의 구역 규칙, D553). 파일의 다른 칸
    (메일 · 클라이언트 · 토큰 해시)은 읽어도 돌려주지 않는다."""
    from backend import tasks

    path = oauth_state_path()
    try:
        raw = path.read_text(encoding="utf-8") if path.is_file() else ""
    except (OSError, UnicodeDecodeError):
        raw = ""
    if not raw:
        return dict(NOT_CONFIGURED)
    try:
        doc = json.loads(raw)
    except ValueError:
        return dict(NOT_CONFIGURED)
    settings = doc.get("settings") if isinstance(doc, dict) else None
    url = _public_resource(settings)
    if not url:
        return dict(NOT_CONFIGURED)
    users = settings.get("users")
    ready = []
    access = {}
    live_base_users: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    now = time.time()
    for conn_id, user in sorted(users.items()) if isinstance(users, dict) else ():
        if not isinstance(conn_id, str) or not _CONNECTION_ID.fullmatch(conn_id) or not isinstance(user, dict):
            continue
        try:
            conn = tasks.get_connection(conn_id)
        except Exception:  # noqa: BLE001 — 읽지 못한 연결은 준비되지 않은 연결이다
            conn = None
        if (conn and conn.get("kind") == "personal" and not conn.get("revoked_at") and conn.get("tenant")
                and conn.get("created_at") == user.get("created_at")):
            ready.append(conn_id)
            live_base_users[conn_id] = (user, conn)
            try:
                summary = _remote_access(doc, user, conn, now)
            except (KeyError, TypeError, ValueError, OSError):
                summary = None
            if summary is not None:
                access[conn_id] = summary
    # 자리 연결(`seat_of`, D753)도 부모 사람 연결이 살아 있으면 OAuth 준비 목록 · 접근 요약에 싣는다
    if live_base_users:
        try:
            all_conns = tasks.list_connections()
        except Exception:  # noqa: BLE001
            all_conns = []
        for seat in sorted((c for c in all_conns if isinstance(c, dict) and c.get("seat_of")), key=lambda c: str(c.get("id") or "")):
            seat_id = seat.get("id")
            parent_id = seat.get("seat_of")
            if (
                not isinstance(seat_id, str)
                or seat_id in ready
                or parent_id not in live_base_users
                or seat.get("kind") != "personal"
                or seat.get("revoked_at")
                or not seat.get("tenant")
            ):
                continue
            parent_user, parent_conn = live_base_users[parent_id]
            if seat.get("tenant") != parent_conn.get("tenant"):
                continue
            ready.append(seat_id)
            try:
                seat_summary = _remote_access(doc, parent_user, seat, now)
            except (KeyError, TypeError, ValueError, OSError):
                seat_summary = None
            if seat_summary is not None:
                access[seat_id] = seat_summary
    return {"configured": True, "url": url, "source": "oauth", "oauth_connections": ready,
            **({"access": access} if access else {})}

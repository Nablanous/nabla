"""Settings › Connections 의 키 — 값은 OS 키링에만 두고 `.env` 에는 쓰지 않는다.

키링 코드는 MK2 의 것이다(`backend.app_secrets`, agent-apps-gallery PRD #213 §6 · §7). 이 모듈은 그 함수 계약(`put` · `get` · `has` ·
`delete` · `fields` · `lock` · `env_field` · `backend_name`)을 부르기만 하고 이름공간 · 나눠 담기 · 백엔드 허용 목록 · 잠금은 다시 짓지 않는다.

**열쇠** — `nabla:<root_id>:_provider:<앱>:env.<소문자 변수 이름>`. 범위 `_provider` 는 사람이 넣는 데이터 뿌리 전체의 자격이라
에이전트마다(`<agent_id>`)가 아니다 — MK2 의 예약 범위 `APP_PROVIDER` 다(`APP_CLIENT` 옆). MK2 를 읽지 못하거나 그 이름이 없는 판이면
키링을 쓰지 않고 "준비되지 않았다"(`NOT_READY`)고 말한다 — `.env` 로 떨어지는 길은 없다.

**잠금** — MK2 의 쓰기 · 지우기는 그 범위의 잠금(`app_secrets.lock`) 안에서만 된다(밖이면 `LockNotHeld`). 그래서 `put` 은 쓰기를, `remove` 는
지우기와 다시 읽는 확인을 `_provider` 잠금 하나 안에서 한다 — 같은 스레드가 다시 잡으면 기다리지 않으므로 MK2 의 읽기가 스스로 잡는 잠금도
그대로 들어간다. 잠금을 제때 못 잡으면(`TimeoutError`) `Busy` 다. 잠금 밖의 쓰기는 이 모듈의 결함이라 고쳐 쓰지 않고 그대로 낸다 — "키링을 쓸
수 없다"(`Unavailable`, 503)로 가리지 않는다(#219: 잠금 없이 쓰던 넣기 · 끊기가 MK2 에서 늘 503 이었는데 그 `LockNotHeld` 를 `Unavailable` 로
읽어 고장처럼 보였다).

**앱 칸이 둘이다.**
- `api-keys`(`APP`) — Nabla 프로세스 안에서 쓰는 키(모델 · 로스터 에이전트 · 벤치마크). `env.load_env` 가 `.env` 를 올린 뒤 `hydrate` 가 이 칸의 값을
  **아직 없는 이름에만** 프로세스 환경으로 올리고 `env.mark_nabla` 로 적는다 — 그래서 자식 프로세스 환경에서는 `cli_common.clean_env` 가 벗긴다(D117).
  셸이 이미 정한 이름은 덮지 않는다(그 사람의 환경이다 — `.env` 와 같은 규칙).
- `mcp`(`MCP_APP`) — MCP 서버만 받는 토큰. **프로세스 환경으로 올리지 않는다** — `hydrate` 는 이 칸을 읽지 않는다. MCP 서버를 띄우기 직전에
  `secret` 으로 하나씩 읽어 그 자식 프로세스의 환경(사본)에만 싣는다(`mcp.registry` 의 `SecretHandoff`).

값은 이 모듈 밖으로 나가지 않는다 — 돌려주는 것은 이름 · bool 뿐이고(`secret` 만 값을 돌려준다 — 띄우기 직전의 한 자리), 예외 문장에도 값 · 이름을
싣지 않는다(고정 문장).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Mapping, MutableMapping, Optional

from backend import env as _env
from backend.decision_providers import KEYRING_ONLY

APP = "api-keys"
MCP_APP = "mcp"
APPS = (APP, MCP_APP)
SCOPE_ATTR = "APP_PROVIDER"
FIELD_PREFIX = "env."

# 화면에 그대로 가는 문장(표시면이라 영어다)
NOT_READY = "Secure storage for API keys isn't available in this version of Nabla yet"
BUSY = "Secure storage is busy — try again"
REFUSED = "That key can't be stored"
NOT_REMOVED = "Secure storage still has the key after removing it. Try again."

_log = logging.getLogger("nabla.provider_keys")

# 이 프로세스에서 키링(`api-keys` 칸)이 공급한 이름 — 화면의 출처(`keyring`) 판정에 쓴다. 값은 담지 않는다.
_SUPPLIED: set[str] = set()
# 이 프로세스의 사본(환경의 값)과 그 출처 기억(`_SUPPLIED`)은 이 잠금 안에서만 함께 바꾸고 함께 읽는다(#293 리뷰) — 따로 바꾸면 넣기와 끊기가
# 엇갈려 키링의 값이 출처 없이 남고, 상태 읽기가 그것을 셸의 값으로 보고 꼬리를 낸다. 키링 I/O 는 이 잠금 밖이라 짧게만 쥔다. Nabla 의 이름
# 기록과 같은 잠금(`env.PRIVATE_LOCK`)이다 — 자식 환경을 거르는 쪽(`env.private_view`)이 반쯤 올린 키를 보지 않게(#295 리뷰).
_PROCESS_LOCK = _env.PRIVATE_LOCK


class Unavailable(RuntimeError):
    """키링을 쓸 수 없다 — MK2 를 읽지 못했거나 `_provider` 범위가 없거나 OS 키링을 쓸 수 없다. 문장은 고정 문장 하나다."""


class NotReady(Unavailable):
    """키링 층이 이 판에 아예 없다(MK2 를 읽지 못했거나 `_provider` 범위가 없다) — 이 판의 Nabla 는 키를 둘 수도 올릴 수도 없다.
    `Unavailable` 의 하위형이라 넣기 쪽은 그대로 503 이고, 끊기만 "키링에는 없다" 로 읽는다(`remove`)."""


class Busy(RuntimeError):
    """키링 잠금(`_provider` 의 `app_secrets.lock`, 또는 MK2 의 읽기가 스스로 잡는 잠금)을 제때 못 잡았다(`TimeoutError`)."""


def _module():
    """MK2 모듈 — 아직 없으면 None. 시험은 이 함수를 가짜 모듈로 바꾼다(실제 OS 키링에 닿지 않게)."""
    try:
        from backend import app_secrets
    except ImportError:
        return None
    return app_secrets


def _secrets() -> tuple[Any, str]:
    """(모듈, 범위) — 쓸 수 없으면 `NotReady(NOT_READY)`. 모듈을 읽다 깨져도(의존성 없음 등) 같은 답이다."""
    try:
        module = _module()
    except Exception:  # noqa: BLE001 — 읽지 못한 모듈은 없는 모듈이다
        module = None
    scope = getattr(module, SCOPE_ATTR, None) if module is not None else None
    if module is None or not isinstance(scope, str) or not scope:
        raise NotReady(NOT_READY)
    return module, scope


def _unavailable_message(module: Any) -> str:
    text = getattr(module, "UNAVAILABLE_MESSAGE", None)
    return text if isinstance(text, str) and text else NOT_READY


def _translate(module: Any, exc: BaseException) -> BaseException:
    """MK2 의 예외를 이 모듈의 고정 문장 예외로 — 원래 예외를 잇지 않는다(그 문장이 무엇을 싣는지 이 모듈이 정할 수 없다).

    잠금 밖의 쓰기(MK2 의 `LockNotHeld`)만은 바꾸지 않고 그대로 돌려준다 — 키링의 고장이 아니라 이 모듈의 결함이고, 문장은 MK2 의 고정
    글(`LOCK_MESSAGE`)이라 값도 이름도 없다. `Unavailable` 로 바꾸면 결함이 503 "쓸 수 없다" 로 숨는다(#219)."""
    not_held = getattr(module, "LockNotHeld", None)
    if isinstance(not_held, type) and isinstance(exc, not_held):
        return exc
    unavailable = getattr(module, "SecureStorageUnavailable", None)
    if isinstance(unavailable, type) and isinstance(exc, unavailable):
        return Unavailable(_unavailable_message(module))
    if isinstance(exc, TimeoutError):
        return Busy(BUSY)
    if isinstance(exc, ValueError):
        return ValueError(REFUSED)
    return Unavailable(_unavailable_message(module))


def _app(app: str) -> str:
    if app not in APPS:
        raise ValueError(REFUSED)
    return app


def status() -> dict[str, Any]:
    """화면의 상태 줄 — `{"available", "backend", "reason"}`. 예외를 내지 않고 항목을 읽지도 쓰지도 않는다.

    `backend` 는 MK2 의 `backend_name()`(`windows` · `macos` · `secret_service`, 시험의 가짜는 `hermetic`)이다."""
    try:
        module, _scope = _secrets()
    except Unavailable:
        return {"available": False, "backend": None, "reason": NOT_READY}
    name = None
    try:
        name = module.backend_name()
    except Exception:  # noqa: BLE001 — 상태 줄은 어떤 실패에도 "쓸 수 없음" 이다
        name = None
    if not name:
        return {"available": False, "backend": None, "reason": _unavailable_message(module)}
    return {"available": True, "backend": str(name), "reason": None}


def _field(module: Any, name: str) -> str:
    return module.env_field(name)


def name_of(field: Any) -> Optional[str]:
    """키링의 칸 이름(`env.anthropic_api_key`) → 변수 이름(`ANTHROPIC_API_KEY`). 키 이름으로 쓸 수 없는 것(예약 · 소유 이름)이면 None."""
    from backend import credentials

    if not isinstance(field, str) or not field.startswith(FIELD_PREFIX):
        return None
    name = field[len(FIELD_PREFIX):].upper()
    return name if credentials.is_env_name(name) else None


def stored(*, root: Any = None, app: str = APP) -> set[str]:
    """그 앱 칸에 읽을 수 있는 값이 있는 이름들(대문자). 쓸 수 없거나 잠금이 바쁘면 빈 집합 — 값은 돌려주지 않는다.

    목록 화면의 표시용이다 — 실패를 "없음" 으로 읽으므로 지울지 · 지워졌는지의 판정에 쓰지 않는다(그건 `remove` 가 실패를 그대로 낸다).
    색인(`fields`)은 실제를 덮으므로(쓰다 끊긴 칸이 남을 수 있다) 칸마다 `has` 로 다시 확인한다."""
    try:
        app = _app(app)
        module, scope = _secrets()
        fields = module.fields(scope, app, root=root)
    except Exception:  # noqa: BLE001 — 목록 읽기는 실패를 "없음" 으로 읽는다(화면의 상태 줄이 까닭을 따로 말한다)
        return set()
    names: set[str] = set()
    for field in fields:
        name = name_of(field)
        if not name:
            continue
        try:
            if module.has(scope, app, field, root=root):
                names.add(name)
        except Exception:  # noqa: BLE001
            continue
    return names


def supplied() -> frozenset[str]:
    """이 프로세스에서 키링(`api-keys` 칸)이 `os.environ` 에 올린 이름들 — 화면의 출처 판정용. `mcp` 칸은 올리지 않으므로 여기 없다."""
    with _PROCESS_LOCK:
        return frozenset(_SUPPLIED)


def process_copy(name: str, *, environ: Optional[Mapping[str, str]] = None) -> tuple[str, bool]:
    """이 프로세스 환경의 값과 그 값이 키링에서 왔는가를 한 짝으로 읽는다 — `(값, 키링이 올렸나)`. 값은 부르는 쪽이 꼬리를 낼지 정하는 데만 쓴다.

    값과 출처를 바꾸는 쪽(`publish` · `withdraw` · `hydrate`)과 같은 잠금 안에서 읽으므로 반쯤 바뀐 짝을 보지 않는다(#293 리뷰) — 따로 읽으면
    그 사이에 끼어든 끊기나 넣기가 키링의 값을 셸의 값으로 보이게 해 꼬리를 내게 한다."""
    target = os.environ if environ is None else environ
    with _PROCESS_LOCK:
        return target.get(name) or "", name in _SUPPLIED


def publish(name: str, value: str, *, environ: Optional[MutableMapping[str, str]] = None) -> None:
    """키링에 둔 값을 이 프로세스 환경에 올리고 그 출처를 적는다 — 한 잠금 안에서(`process_copy` 가 반쯤 올린 짝을 보지 않게). 올린 이름은
    자식 환경에서 벗긴다(`env.set_private` — 이름을 값보다 먼저 적는다). 부르는 쪽은 `settings_connect.save_key`(넣기)와 `hydrate`(기동)다."""
    if name in KEYRING_ONLY:
        return
    target = os.environ if environ is None else environ
    with _PROCESS_LOCK:
        _SUPPLIED.add(name)
        _env.set_private(name, value, environ=target)


def withdraw(name: str, *, environ: Optional[MutableMapping[str, str]] = None) -> None:
    """이 프로세스 환경의 사본을 내리고 출처를 잊는다 — 한 잠금 안에서. 둘을 떼어 놓으면 사본이 남은 채 출처만 잊혀 다음 끊기가 그 사본을
    셸의 키로 읽고, 상태 읽기가 그 꼬리를 낸다. 부르는 쪽은 `settings_connect._forget_process_copy` 다."""
    target = os.environ if environ is None else environ
    with _PROCESS_LOCK:
        target.pop(name, None)
        _SUPPLIED.discard(name)


def forget(name: str) -> None:
    """키링이 올렸던 이름만 잊는다(환경의 사본은 그대로) — 사본까지 내리는 끊기는 `withdraw` 다."""
    with _PROCESS_LOCK:
        _SUPPLIED.discard(name)


def put(name: str, value: str, *, root: Any = None, app: str = APP) -> None:
    """키 하나를 그 앱 칸에 둔다(있으면 바꾼다). 이름 · 값 검사는 부르는 쪽(`settings_connect.save_key`)이 먼저 한다. 쓰기는 `_provider`
    잠금 안에서 한다(MK2 의 쓰기 규칙).

    실패는 `Unavailable` · `Busy`(잠금을 제때 못 잡았다) · `ValueError(REFUSED)` — 문장에 값도 이름도 없다. `api-keys` 칸만 출처
    기억(`supplied`)에 적는다 — 부르는 쪽이 같은 값을 이 프로세스 환경에 올리는 칸이 그것뿐이다."""
    app = _app(app)
    module, scope = _secrets()
    failure: Optional[BaseException] = None
    try:
        field = _field(module, name)
        with module.lock(scope, root=root):
            module.put(scope, app, field, value, root=root)
    except Exception as exc:  # noqa: BLE001 — 아래에서 고정 문장 예외로 바꾼다
        failure = _translate(module, exc)
    if failure is not None:
        # except 밖에서 낸다 — 원래 예외가 `__context__` 로 따라가지 않게(그 문장에 무엇이 있을지 이 모듈이 정할 수 없다)
        raise failure
    if app == APP and name not in KEYRING_ONLY:
        with _PROCESS_LOCK:
            _SUPPLIED.add(name)


def remove(name: str, *, root: Any = None, app: str = APP) -> bool:
    """키 하나를 그 앱 칸에서 지우고 다시 읽어 없어졌는지 확인한다 — 무언가 지웠으면 True, 원래 없었으면 False.

    지웠는지 모르는 채 끊었다고 말하지 않는다 — 그러면 다음 기동의 `hydrate`(또는 다음 MCP 기동의 `secret`)가 그 키를 되살린다. 그래서 실패는
    그대로 낸다: 쓸 수 없으면 `Unavailable`, 바쁘면(잠금을 제때 못 잡았다) `Busy`, 지웠다는데 다시 읽으니 남아 있으면 `Unavailable(NOT_REMOVED)`.
    지우기와 확인은 `_provider` 잠금 하나 안에서 한다 — 그 사이에 다른 창 · 프로세스의 넣기가 끼어 "남았다" 를 지우기의 실패로 읽지 않게. 키링 층이
    이 판에 아예 없으면(`NotReady`) 이 판은 키를 둘 수도 읽을 수도 없으므로 False 다. 이 프로세스가 기억한 출처(`supplied`)는 건드리지 않는다 —
    환경의 사본을 지우는 쪽이 함께 잊는다(`forget`)."""
    app = _app(app)
    try:
        module, scope = _secrets()
    except NotReady:
        return False
    failure: Optional[BaseException] = None
    removed = left = False
    try:
        field = _field(module, name)
        with module.lock(scope, root=root):
            removed = bool(module.delete(scope, app, field, root=root))
            left = bool(module.has(scope, app, field, root=root))
    except Exception as exc:  # noqa: BLE001
        failure = _translate(module, exc)
    if failure is not None:
        raise failure
    if left:
        raise Unavailable(NOT_REMOVED)
    return removed


def secret(name: str, *, root: Any = None, app: str = MCP_APP) -> Optional[str]:
    """그 앱 칸의 값 하나 — 없으면 None. MCP 서버를 띄우기 직전에만 부른다(`mcp.registry`): 돌려받은 값은 그 자식 프로세스의 환경 사본에만
    싣고 이 프로세스 환경 · 파일 · 로그에 남기지 않는다.

    키링 층이 이 판에 없으면(`NotReady`) 둘 수도 없었으므로 None 이다. 쓸 수 없거나 바쁘면 `Unavailable` · `Busy` 를 낸다 — 토큰이 있는지 모르는
    채 서버를 토큰 없이 띄우지 않게(부르는 쪽이 그 실행을 멈추고 까닭을 말한다)."""
    app = _app(app)
    try:
        module, scope = _secrets()
    except NotReady:
        return None
    failure: Optional[BaseException] = None
    value = None
    try:
        value = module.get(scope, app, _field(module, name), root=root)
    except Exception as exc:  # noqa: BLE001
        failure = _translate(module, exc)
    if failure is not None:
        raise failure
    return value if isinstance(value, str) and value else None


def hydrate(*, root: Any = None, environ: Optional[MutableMapping[str, str]] = None) -> list[str]:
    """키링 `api-keys` 칸의 키를 **아직 없는** 이름에만 프로세스 환경으로 올린다 — 올린 이름 목록(값 없음). 쓸 수 없으면 빈 목록이고 예외를 내지 않는다.

    `env.load_env` 가 `.env` 를 올린 바로 뒤에 한 번 부른다. 올린 이름은 `env.mark_nabla` 로 적어 자식 환경에서 벗긴다. `mcp` 칸은 읽지 않는다 —
    MCP 토큰은 서버를 띄울 때 그 자식 환경에만 간다."""
    target = os.environ if environ is None else environ
    try:
        module, scope = _secrets()
        fields = module.fields(scope, APP, root=root)
    except Exception:  # noqa: BLE001 — 키링이 없는 기계(헤드리스 리눅스 · 옛 판)에서도 서버는 뜬다
        return []
    loaded: list[str] = []
    for field in fields:
        name = name_of(field)
        if not name or name in KEYRING_ONLY or target.get(name):
            continue
        value = None
        try:
            value = module.get(scope, APP, field, root=root)
        except Exception:  # noqa: BLE001 — 한 칸의 실패가 나머지를 막지 않는다
            value = None
        if not value:
            continue
        publish(name, value, environ=target)  # 값과 출처를 한 잠금 안에서 함께 올린다(`process_copy`)
        loaded.append(name)
    if loaded:
        _log.info("loaded %d API key(s) from secure storage", len(loaded))
    return loaded

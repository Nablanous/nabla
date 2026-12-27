"""시험용 `backend.app_secrets` 흉내 — MK2(#216)의 함수 계약(PRD #213 §7)과 같은 모양을 메모리에서 낸다. 실제 OS 키링에 닿지 않는다.

settings-connect 의 시험이 `provider_keys._module` 을 이 객체로 바꾼다 — 동작 하나만 망가뜨리는 시험을 실제 모듈로는 짓기 어려워서다. 실제
모듈과의 계약 시험(`tests/surface/test_settings_connect_api.py` 의 `test_contract_with_the_real_app_secrets` 와 그 곁)은 conftest 의 키링
봉인(`_hermetic_keyring`) 아래에서 함께 돈다.

검사 규칙은 MK2 의 것을 옮겼다(에이전트 id 는 예약 범위 둘 또는 로스터 꼴, 칸은 소문자) — 꼴이 틀리면 `ValueError`. **잠금도 MK2 처럼 잰다**:
`put` · `delete` 는 그 범위 · 뿌리의 `lock` 을 이 스레드가 쥐었을 때만 되고, 밖이면 키링을 만지기 전에 `LockNotHeld` 다(`calls` 에도 남지
않는다). 같은 스레드가 다시 잡으면 기다리지 않는다. #219 — 이 가짜가 잠금을 재지 않아서, 잠금 없이 쓰던 `provider_keys` 가 실제 MK2 에서만
503 이었다. 시험이 값을 직접 심을 때는 `plant` 를 쓴다(MK2 의 시험이 `locked.put` 으로 하듯).

망가뜨리기 — `broken` 이면 키링을 만지는 동작이 `SecureStorageUnavailable` 이다(잠금은 키링을 만지지 않으므로 그대로 된다). `busy` 면 잠금을
기다리는 자리가 `TimeoutError` 다: `lock`, 그리고 잠금 밖에서 부른 읽기(MK2 의 읽기는 스스로 잠금을 잡는다 — 쥔 스레드의 읽기는 기다리지
않는다). 한 자리만 망가뜨리려면 `fail_ops`(키링 동작 `get` · `delete` · `fields` · `put`) · `busy_ops`(기다리는 자리 `lock` · `get` ·
`fields`)에 그 이름을 넣는다(`has` 는 MK2 처럼 `get` 을 지난다). `sticky` 면 `delete` 가 지웠다고 답하고 실제로는 남긴다(지우기가 먹지 않는
백엔드). `calls` 에는 (동작, 범위, 앱, 칸)만 남기고 값은 적지 않는다 — 바깥 잠금은 잡을 때 `("lock", 범위, "", "")`, 놓을 때
`("unlock", 범위, "", "")` 다.
"""
from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Optional

UNAVAILABLE_MESSAGE = "Secure storage is not available on this computer"
LOCK_MESSAGE = "App secrets can be changed only inside app_secrets.lock"

_AGENT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_APP_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_FIELD_RE = re.compile(r"^[a-z][a-z0-9._-]{0,79}$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class SecureStorageUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(UNAVAILABLE_MESSAGE)


class LockNotHeld(RuntimeError):
    def __init__(self) -> None:
        super().__init__(LOCK_MESSAGE)


class FakeAppSecrets:
    """모듈처럼 쓰는 객체 — `provider_keys._module` 이 돌려준다."""

    APP_CLIENT = "_client"
    UNAVAILABLE_MESSAGE = UNAVAILABLE_MESSAGE
    LOCK_MESSAGE = LOCK_MESSAGE
    SecureStorageUnavailable = SecureStorageUnavailable
    LockNotHeld = LockNotHeld

    def __init__(self, *, provider_scope: bool = True) -> None:
        if provider_scope:
            self.APP_PROVIDER = "_provider"
        self.entries: dict[tuple[str, str, str, str], str] = {}   # (root, agent, app, field) → 값
        self.calls: list[tuple[str, str, str, str]] = []
        self._held: dict[tuple[str, str, int], int] = {}            # (root, agent, 스레드) → 다시 들어간 깊이
        self.broken = False
        self.busy = False
        self.fail_ops: set[str] = set()
        self.busy_ops: set[str] = set()
        self.sticky = False
        self.backend = "hermetic"

    # ── 검사 ────────────────────────────────────────────────────────────
    def _check_agent(self, agent_id: Any) -> None:
        reserved = {self.APP_CLIENT, getattr(self, "APP_PROVIDER", None)} - {None}
        if not isinstance(agent_id, str) or not (agent_id in reserved or _AGENT_RE.fullmatch(agent_id)):
            raise ValueError("invalid agent id")

    def _check(self, op: str, agent_id: Any, app_id: Any, field: Any = "", *, root: Any = None, write: bool = False) -> None:
        self._check_agent(agent_id)
        if not isinstance(app_id, str) or not _APP_RE.fullmatch(app_id):
            raise ValueError("invalid app id")
        if op not in {"fields"} and (not isinstance(field, str) or not _FIELD_RE.fullmatch(field)):
            raise ValueError("invalid field name")
        held = self.held(agent_id, root=root)
        if write and not held:
            raise LockNotHeld()                   # MK2 처럼 키링을 만지기 전에 — 고르지도 않는다
        self.calls.append((op, agent_id, app_id, field))
        if self.broken or op in self.fail_ops:
            raise SecureStorageUnavailable()
        if not held and (self.busy or op in self.busy_ops):
            raise TimeoutError("lock")            # 잠금 밖의 읽기는 스스로 잠금을 기다린다

    @staticmethod
    def _root(root: Any) -> str:
        # MK2 처럼 생략하면 `storage.root()` 다 — 같은 뿌리를 다른 철자로 주어도 같은 열쇠가 되게 해석해서 견준다
        from pathlib import Path

        from backend import storage

        return str(Path(root if root is not None else storage.root()).resolve())

    def _owner(self, agent_id: str, root: Any) -> tuple[str, str, int]:
        return self._root(root), agent_id, threading.get_ident()

    # ── 잠금 ────────────────────────────────────────────────────────────
    @contextmanager
    def lock(self, agent_id: str, *, root: Any = None, timeout: Optional[float] = None) -> Iterator[None]:
        self._check_agent(agent_id)
        key = self._owner(agent_id, root)
        if not self._held.get(key):
            self.calls.append(("lock", agent_id, "", ""))
            if self.busy or "lock" in self.busy_ops:
                raise TimeoutError("lock")
        self._held[key] = self._held.get(key, 0) + 1
        try:
            yield
        finally:
            depth = self._held[key] - 1
            if depth:
                self._held[key] = depth
            else:
                del self._held[key]
                self.calls.append(("unlock", agent_id, "", ""))

    def held(self, agent_id: str, *, root: Any = None) -> bool:
        self._check_agent(agent_id)
        return self._held.get(self._owner(agent_id, root), 0) > 0

    # ── 계약 ────────────────────────────────────────────────────────────
    def available(self) -> bool:
        return not self.broken

    def backend_name(self) -> Optional[str]:
        return None if self.broken else self.backend

    @staticmethod
    def env_field(name: str) -> str:
        if not isinstance(name, str) or not _ENV_NAME_RE.fullmatch(name):
            raise ValueError("invalid environment variable name")
        return f"env.{name.lower()}"

    def put(self, agent_id: str, app_id: str, field: str, value: str, *, root: Any = None) -> None:
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ValueError("an app secret must be a non-empty string")
        self._check("put", agent_id, app_id, field, root=root, write=True)
        self.entries[(self._root(root), agent_id, app_id, field)] = value

    def get(self, agent_id: str, app_id: str, field: str, *, root: Any = None) -> Optional[str]:
        self._check("get", agent_id, app_id, field, root=root)
        return self.entries.get((self._root(root), agent_id, app_id, field))

    def has(self, agent_id: str, app_id: str, field: str, *, root: Any = None) -> bool:
        return self.get(agent_id, app_id, field, root=root) is not None

    def delete(self, agent_id: str, app_id: str, field: str, *, root: Any = None) -> bool:
        self._check("delete", agent_id, app_id, field, root=root, write=True)
        key = (self._root(root), agent_id, app_id, field)
        if self.sticky:
            return key in self.entries
        return self.entries.pop(key, None) is not None

    def fields(self, agent_id: str, app_id: str, *, root: Any = None) -> list[str]:
        self._check("fields", agent_id, app_id, root=root)
        r = self._root(root)
        return sorted(f for (rr, a, p, f) in self.entries if (rr, a, p) == (r, agent_id, app_id))

    # 시험용 — 잠금을 잡고 값을 심는다(바깥에서 키링에 넣어 둔 것처럼)
    def plant(self, agent_id: str, app_id: str, field: str, value: str, *, root: Any = None) -> None:
        with self.lock(agent_id, root=root):
            self.put(agent_id, app_id, field, value, root=root)

    # 시험용 — 값을 보지 않고 무엇이 있는지만
    def stored_fields(self) -> list[str]:
        return sorted(f for (_r, _a, _p, f) in self.entries)

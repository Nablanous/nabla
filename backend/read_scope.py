"""요청 하나 안의 되풀이 읽기를 한 번으로 줄인다.

목록 라우트는 에이전트마다 `storage.list_models()` · `usage.snapshot()` · `shutil.which()` 를 다시 부른다. 에이전트 16명이면 같은 파일을 수십 번 읽고 같은
집계를 열여섯 번 낸다. 읽기 라우트는 `with scope():` 로 범위를 열고, 비싼 읽기는 `once(열쇠, 읽기)` 를 지난다.

범위 밖의 `once` 는 읽기를 그대로 돌린다 - 아무것도 기억하지 않으므로 쓰기 경로와 다른 요청의 신선도는 그대로다. 범위 안의 값은 나눠 쓰는 객체라 읽기만 한다.

요청 사이의 되풀이는 둘이 줄인다: `together` 는 같은 것을 한꺼번에 읽으려는 스레드들이 읽기 한 번을 나누고, `Lane` 은 한꺼번에 온 비슷한 요청들을 한 스레드에
세워 범위 하나를 나눈다.
"""
from __future__ import annotations

import asyncio
import functools
import threading
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar

T = TypeVar("T")

_memo: ContextVar[dict[Hashable, Any] | None] = ContextVar("nabla_read_scope", default=None)


@contextmanager
def scope() -> Iterator[None]:
    """범위를 연다. 이미 범위 안이면 바깥 범위를 그대로 쓴다."""
    if _memo.get() is not None:
        yield
        return
    token = _memo.set({})
    try:
        yield
    finally:
        _memo.reset(token)


def scoped(fn: Callable[..., T]) -> Callable[..., T]:
    """동기 함수 전체를 범위 안에서 돌린다. 라우트 함수에는 쓰지 않는다 - FastAPI 가 감싼 함수의 전역에서 문자열 주석을 푼다."""
    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> T:
        with scope():
            return fn(*args, **kwargs)
    return run


def once(key: Hashable, read: Callable[[], T]) -> T:
    """범위 안에서는 열쇠마다 한 번만 읽는다. 범위 밖에서는 늘 읽는다."""
    memo = _memo.get()
    if memo is None:
        return read()
    if key not in memo:
        memo[key] = read()
    return memo[key]


def peek(key: Hashable, default: Any = None) -> Any:
    """범위 안에 이미 기억된 값이 있으면 돌려준다(없거나 범위 밖이면 `default`, D927)."""
    memo = _memo.get()
    return default if memo is None else memo.get(key, default)


class _Reading:
    """줄을 선 읽기 하나. 먼저 온 스레드가 읽고 나머지는 그 값을 받는다."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.value: Any = None
        self.failed = False


_guard = threading.Lock()
_next: dict[Hashable, _Reading] = {}             # 아직 시작하지 않은 읽기 - 지금 온 사람은 이것을 함께 쓴다
_turns: dict[Hashable, threading.Lock] = {}      # 같은 것을 읽는 차례


def together(key: Hashable, read: Callable[[], T]) -> T:
    """같은 열쇠를 한꺼번에 읽는 스레드들이 읽기 한 번을 나눈다. 부른 **뒤에 시작한** 읽기만 나누므로 값이 부르기 전의 것일 수 없다 -
    이미 도는 읽기는 기다렸다가 그다음 것을 함께 쓴다. 서른 곳이 동시에 불러도 읽기는 두 번이다. 나눠 쓰는 객체라 받은 쪽은 읽기만 한다.
    `read` 는 같은 열쇠로 이 함수를 다시 부르지 않아야 한다."""
    with _guard:
        mine = _next.get(key)
        first = mine is None
        if mine is None:
            mine = _next[key] = _Reading()
        turn = _turns.setdefault(key, threading.Lock())
    if not first:
        mine.done.wait()
        return read() if mine.failed else mine.value
    try:
        with turn:
            with _guard:
                _next.pop(key, None)             # 이제부터 온 사람은 다음 읽기의 몫이다
            mine.value = read()
    except BaseException:
        mine.failed = True
        raise
    finally:
        mine.done.set()
    return mine.value


class Lane:
    """한꺼번에 온 비슷한 읽기를 한 스레드가 차례로 돌리는 줄. 줄에 서 있던 것들은 읽기 범위 하나를 나눈다.

    화면은 에이전트마다 상태를 하나씩 청한다. 서른 요청이 스레드 서른 개에서 같은 파일을 저마다 읽으면 계산도 서른 번이고, 스레드들이 파이썬의 실행 차례(GIL)를
    다투느라 그림 파일 같은 다른 답까지 몇 초씩 밀린다. 범위는 함께 돌 것들이 모두 온 뒤에 열리므로 부르기 전에 읽은 값을 보지 않는다. 기다리는 일(명령 실행 · 통신)은
    넣지 않는다 - 뒤에 선 읽기가 모두 기다린다."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._guard = threading.Lock()
        self._waiting: list[tuple[Callable[[], Any], asyncio.AbstractEventLoop, asyncio.Future[Any]]] = []
        self._working = False

    async def run(self, read: Callable[[], T]) -> T:
        loop = asyncio.get_running_loop()
        answer: asyncio.Future[T] = loop.create_future()
        with self._guard:
            self._waiting.append((read, loop, answer))
            start, self._working = not self._working, True
        if start:
            try:
                threading.Thread(target=self._work, daemon=True, name=self._name).start()
            except RuntimeError as exc:                  # 스레드를 더 만들 수 없는 PC - 줄에 선 모두에게 알리고, 다음 요청이 다시 띄운다
                with self._guard:
                    left, self._waiting, self._working = self._waiting, [], False
                for _, waiter, waiting in left:
                    waiter.call_soon_threadsafe(_deliver, waiting, None, exc)
        return await answer

    def _work(self) -> None:
        while True:
            with self._guard:
                turn, self._waiting = self._waiting, []
                if not turn:
                    self._working = False
                    return
            with scope():
                for read, loop, answer in turn:
                    if answer.cancelled():               # 청한 화면이 이미 떠났다
                        continue
                    try:
                        value, error = read(), None
                    except Exception as exc:  # noqa: BLE001 - 청한 쪽이 받는다
                        value, error = None, exc
                    try:
                        loop.call_soon_threadsafe(_deliver, answer, value, error)
                    except RuntimeError:                 # 닫힌 루프 - 기다리던 요청은 이미 없다
                        pass


def _deliver(answer: asyncio.Future[Any], value: Any, error: Exception | None) -> None:
    if answer.done():
        return
    if error is None:
        answer.set_result(value)
    else:
        answer.set_exception(error)

"""단계의 시간 한도를 재는 시계 — 사람의 허락을 기다린 시간은 세지 않는다(D160 의 2026-12-27 개정).

러너가 모델 호출마다 시계를 걸고(`StepClocks.step`), 승인 카드가 떠 있는 동안 멈춘다(`hold`). 한도를 거는 자리 셋(러너의 바깥 감시 · `cli_common` 의 자식 프로세스 · ACP 의 턴)은
`wait_for` 로 기다린다. 시계가 없는 호출(연결 시험 · 노드 대화)에서는 `asyncio.wait_for` 그대로다. 기다림의 끝은 승인 정책의 `timeout_sec` 이 따로 정한다.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import time
from typing import Any, Awaitable, Iterator, Optional

_current: contextvars.ContextVar[Optional["StepClock"]] = contextvars.ContextVar("nabla_step_clock", default=None)


class StepClock:
    """걸린 한도들을 함께 멈추고 함께 다시 돌린다. 이벤트 루프 안에서만 부른다."""

    def __init__(self, held: bool = False) -> None:
        self._since: Optional[float] = time.monotonic() if held else None       # 멈춰 있으면 멈춘 때
        self._past = 0.0                                                        # 끝난 기다림의 합(초)
        self._limits: dict[asyncio.Timeout, float] = {}                         # 걸린 한도 → 멈춘 때에 남아 있던 초

    @property
    def held(self) -> bool:
        return self._since is not None

    def waited(self) -> float:
        """지금까지 사람을 기다린 시간(초). 기다리는 중이면 지금까지의 몫도 든다."""
        return self._past + (time.monotonic() - self._since if self._since is not None else 0.0)

    def hold(self, waiting: bool) -> None:
        """사람의 답을 기다리기 시작했으면 True, 기다리는 것이 더 없으면 False. 같은 말을 거듭해도 된다."""
        if waiting == self.held:
            return
        self._past, self._since = self.waited(), time.monotonic() if waiting else None
        for limit in list(self._limits):
            self._stop(limit) if waiting else self._go(limit)

    def _stop(self, limit: asyncio.Timeout) -> None:
        if not limit.expired():
            self._limits[limit] = (limit.when() or 0.0) - asyncio.get_running_loop().time()
            limit.reschedule(None)

    def _go(self, limit: asyncio.Timeout) -> None:
        if not limit.expired():
            limit.reschedule(asyncio.get_running_loop().time() + self._limits[limit])

    @contextlib.contextmanager
    def _on(self, limit: asyncio.Timeout) -> Iterator[None]:
        self._limits[limit] = 0.0
        if self.held:
            self._stop(limit)
        try:
            yield
        finally:
            del self._limits[limit]


class StepClocks:
    """run 하나의 시계들. `whole` 은 어느 단계든 사람을 기다리는 동안 멈춘다 - 팀 Routine 의 전체 기한이 읽는다."""

    def __init__(self) -> None:
        self.whole = StepClock()
        self._waiting: set[Any] = set()
        self._steps: dict[Any, set[StepClock]] = {}

    @contextlib.contextmanager
    def step(self, key: Any) -> Iterator[None]:
        """이 단계의 호출 하나 — 안에서 거는 한도가 이 단계의 승인에 맞춰 멈춘다."""
        clock = StepClock(held=key in self._waiting)
        self._steps.setdefault(key, set()).add(clock)
        token = _current.set(clock)
        try:
            yield
        finally:
            _current.reset(token)
            self._steps[key].discard(clock)
            if not self._steps[key]:
                del self._steps[key]

    def hold(self, key: Any, waiting: bool) -> None:
        self._waiting.add(key) if waiting else self._waiting.discard(key)
        self.whole.hold(bool(self._waiting))
        for clock in self._steps.get(key, ()):
            clock.hold(waiting)


async def wait_for(work: Awaitable[Any], timeout: Optional[float]) -> Any:
    """`asyncio.wait_for` 와 같되, 이 호출의 시계가 멈춘 동안은 한도도 멈춘다."""
    clock = _current.get()
    if timeout is None or clock is None:
        return await asyncio.wait_for(work, timeout=timeout)
    async with asyncio.timeout(timeout) as limit:
        with clock._on(limit):
            return await work

"""벡터 채우기의 수명 작업(D175 — 의미 검색은 opt-in, 나중에 켜면 backfill) — DB 없이. 남은 것이 있으면 곧 다음 차례, 없거나 실패하면 쉰다.
실제 채우기(`MemoryStore.backfill`)는 실 Postgres 시험(`test_db_memory_store.py`)이 잰다."""
from __future__ import annotations

import asyncio

import pytest

from backend.memory import backfill


class Store:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    def backfill(self):
        self.calls += 1
        answer = self.answers.pop(0) if self.answers else {"embedded": 0, "more": False}
        if isinstance(answer, Exception):
            raise answer
        return answer


async def _run_until(store, calls, *, timeout=2.0):
    task = asyncio.create_task(backfill.run_forever(store, first=0.0, busy=0.0, idle=0.05))
    try:
        deadline = asyncio.get_running_loop().time() + timeout
        while store.calls < calls and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.005)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


def test_it_keeps_going_while_entries_are_left_and_survives_failures():
    store = Store([{"embedded": 64, "more": True, "model": "m"}, {"embedded": 10, "more": False, "model": "m"},
                   RuntimeError("database is down"), {"embedded": 0, "more": False}])
    asyncio.run(_run_until(store, 4))
    assert store.calls >= 4                    # 실패한 차례 뒤에도 다음 차례가 온다


def test_it_rests_when_nothing_is_left():
    async def scenario():
        store = Store([{"embedded": 0, "more": False}])
        task = asyncio.create_task(backfill.run_forever(store, first=0.0, busy=0.0, idle=60.0))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return store.calls

    assert asyncio.run(scenario()) == 1        # 남은 것이 없으면 긴 쉼 — 같은 차례를 되풀이하지 않는다

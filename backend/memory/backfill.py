"""제공자를 켠 뒤의 벡터 채우기 — 서버의 수명 작업 하나(D175, 2026-10-13 제품 결정: 의미 검색은 opt-in, 나중에 켜면 backfill. D544 부터 한 차례가 작업 큐를 지난다).

`backend/main.py` 의 lifespan 이 임베딩 제공자를 고른(`embeddings.opted_in`) 설치에서만 띄운다 — 기본 `none` 에서는 돌지 않는다. Settings 에서 제공자를 켜면 저장 라우트가 재시작 없이 띄운다(`ensure_running`, U9). 한 차례는
`MemoryStore.backfill` 한 번(항목 `BACKFILL_BATCH` 개)이고, 남은 것이 있으면 곧 다음 차례를, 없으면 한참 쉰 뒤 다시 본다(끝점이 쓰기 때
답하지 않아 벡터 없이 남은 항목도 그때 채워진다). 실패는 기록만 하고 다음 차례로 미룬다 — 서버를 멈추지 않는다.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

_log = logging.getLogger("nabla.memory")

FIRST_DELAY = 30.0     # 기동 직후의 마이그레이션 · 인덱스 sync(`db_keeper`)가 먼저 돌게
BUSY_DELAY = 1.0       # 남은 항목이 있을 때 다음 차례까지
IDLE_DELAY = 600.0     # 남은 것이 없거나 실패했을 때 다음 확인까지


async def run_forever(store: Optional[Any] = None, *, first: float = FIRST_DELAY, busy: float = BUSY_DELAY,
                      idle: float = IDLE_DELAY) -> None:
    """취소될 때까지 돈다. 한 차례의 DB · 끝점 작업은 스레드에서 한다 — 이벤트 루프를 붙잡지 않는다."""
    delay = first
    while True:
        await asyncio.sleep(delay)
        try:
            from backend.memory.store import default_store

            out = await asyncio.to_thread((store or default_store()).backfill)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — DB 가 없거나 죽었어도 다음 차례에 다시 본다
            _log.info("memory backfill deferred: %s", type(exc).__name__)
            delay = idle
            continue
        if out.get("embedded"):
            _log.info("memory backfill: %s entries embedded with %s", out["embedded"], out.get("model"))
        delay = busy if out.get("more") else idle


def ensure_running(app: Any) -> bool:
    """제공자를 고른 설치에서 작업이 돌고 있게 한다 — 도는 중이면 그대로. 고르지 않았으면 아무것도 띄우지 않는다(기본 설치의 모델 호출 0). lifespan 밖(시험 클라이언트의 요청)에서는 조용히 넘어간다."""
    from backend.memory import embeddings

    if not embeddings.opted_in():
        return False
    task = getattr(app.state, "memory_backfill", None)
    if task is not None and not task.done():
        return True
    try:
        app.state.memory_backfill = asyncio.get_running_loop().create_task(run_forever(first=0.0))
    except RuntimeError:
        return False
    return True

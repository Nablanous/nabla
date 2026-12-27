"""기억 전용 예산 — 호출 **전에** 원자적으로 잡고 답을 받은 뒤 정산한다(D544, PRD §10 · U8). 실행 예산(`policy.max_total_calls`)과 따로다 — 그 카운터를 읽지도 올리지도 않고, 부족해도 run 을 멈추지 않는다.

값은 정수 micro-USD 다. **잡는 일은 쓰기 트랜잭션 안에서 한다** — SQLite 는 `BEGIN IMMEDIATE` 로, PostgreSQL 은 하루 행의 `FOR UPDATE` 로 줄을 세워 병렬 작업이 상한을 넘지 못한다. 하루 상한의 끝 10% 는 사람이 기다리는 질의의 몫이다 —
일괄 채우기가 그 몫을 먼저 쓰지 못한다(PRD §10). 답이 없던 시도는 비용을 0 으로 치지 않고 잡은 액수를 그대로 든 채 `unknown` 이 된다. 금액이 0 인 호출(로컬 제공자)은 여기를 지나지 않는다.

비용 문(D320)과의 관계: 종량 임베딩은 지금도 소스에서 닫혀 있다(`embeddings.CLOSE_PAID_PROVIDERS`) — 이 장부가 그 문을 대신하지 않는다. 그 문을 여는 일(N1b-1b)은 사람의 결정이고 이 장부는 그때 쓸 상한이다.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.db import memory_budget_days as D
from backend.db import memory_budget_reservations as B

PAYER = "owner"                        # 지불 주체 — 지금은 이 설치의 주인 하나다. 요청 본문에서 고르지 못한다
MICROS = 1_000_000
INTERACTIVE_SHARE = 0.10
HELD, SETTLED, RELEASED, UNKNOWN = "held", "settled", "released", "unknown"


def micros(usd: float) -> int:
    return int(round(float(usd) * MICROS))


def day_of(now: datetime) -> str:
    return now.date().isoformat()


def _day_row(c: sa.Connection, payer: str, day: str, now: datetime) -> Any:
    # 그날의 첫 예약이 겹쳐도 한 줄이다 — 먼저 넣고(있으면 아무 일 없다) 잠근다. 잠근 뒤의 값이 곧 커밋된 값이다
    insert = pg_insert(D) if c.dialect.name == "postgresql" else sqlite_insert(D)
    c.execute(insert.values(payer=payer, day=day, reserved_micros=0, spent_micros=0, updated_at=now).on_conflict_do_nothing(index_elements=["payer", "day"]))
    return c.execute(sa.select(D).where(D.c.payer == payer, D.c.day == day).with_for_update()).first()


def reserve(c: sa.Connection, *, amount: int, now: datetime, daily_usd: float, job_usd: float, interactive: bool = False,
            job_id: Optional[str] = None, payer: str = PAYER, job_spent: int = 0) -> Optional[str]:
    """`amount` micro-USD 를 잡는다. 작업 상한 · 하루 상한(일괄이면 끝 10% 를 뺀 것)을 넘으면 None — 호출하지 않는다. 작업 상한은 작업 전체의 것이다 — `job_spent` 는 그 작업의 앞선 시도가 쓴 몫이다."""
    if amount <= 0:
        raise ValueError("a reservation needs a positive amount")
    day = day_of(now)
    row = _day_row(c, payer, day, now)
    cap = micros(daily_usd)
    if not interactive:
        cap -= int(cap * INTERACTIVE_SHARE)
    if amount + max(0, job_spent) > micros(job_usd) or int(row.reserved_micros) + int(row.spent_micros) + amount > cap:
        return None
    reservation = "bud_" + uuid.uuid4().hex
    c.execute(sa.update(D).where(D.c.payer == payer, D.c.day == day).values(reserved_micros=D.c.reserved_micros + amount, updated_at=now))
    c.execute(sa.insert(B).values(reservation_id=reservation, payer=payer, day=day, job_id=job_id, amount_micros=amount, state=HELD, created_at=now))
    return reservation


def settle(c: sa.Connection, reservation: Optional[str], *, cost: Optional[int], now: datetime) -> None:
    """정산 — `cost` 를 하루 합계로 옮기고 차액을 푼다. `cost` 가 None 이면 답을 못 받은 시도다: 잡은 액수가 그대로 쓰인 것으로 남고 상태는 `unknown` 이다(0 으로 치지 않는다). 한 번만 적용된다."""
    if not reservation:
        return
    row = c.execute(sa.select(B).where(B.c.reservation_id == reservation).with_for_update()).first()
    if row is None or row.state != HELD:
        return
    amount = int(row.amount_micros)
    spent = amount if cost is None else max(0, int(cost))
    _day_row(c, row.payer, row.day, now)
    c.execute(sa.update(D).where(D.c.payer == row.payer, D.c.day == row.day).values(
        reserved_micros=D.c.reserved_micros - amount, spent_micros=D.c.spent_micros + spent, updated_at=now))
    c.execute(sa.update(B).where(B.c.reservation_id == reservation).values(state=UNKNOWN if cost is None else SETTLED, settled_at=now))


def release(c: sa.Connection, reservation: Optional[str], *, now: datetime) -> None:
    """보내지 않은 호출의 예약을 그대로 푼다."""
    if not reservation:
        return
    row = c.execute(sa.select(B).where(B.c.reservation_id == reservation).with_for_update()).first()
    if row is None or row.state != HELD:
        return
    _day_row(c, row.payer, row.day, now)
    c.execute(sa.update(D).where(D.c.payer == row.payer, D.c.day == row.day).values(
        reserved_micros=D.c.reserved_micros - int(row.amount_micros), updated_at=now))
    c.execute(sa.update(B).where(B.c.reservation_id == reservation).values(state=RELEASED, settled_at=now))


def today(c: sa.Connection, now: datetime, *, payer: str = PAYER) -> dict[str, float]:
    """상태 라우트의 칸 — 오늘 잡힌 금액과 쓴 금액(USD)."""
    row = c.execute(sa.select(D).where(D.c.payer == payer, D.c.day == day_of(now))).first()
    reserved, spent = (int(row.reserved_micros), int(row.spent_micros)) if row is not None else (0, 0)
    return {"reserved_usd": reserved / MICROS, "spent_usd": spent / MICROS}

"""기억의 작업 큐와 전송 원장 — 기억 본문을 모델로 보내는 일은 여기만 지난다(D544, PRD §5.1 · §5.2 · §6).

한 작업은 세 걸음이고 **HTTP 는 두 트랜잭션 사이에 있다**(연결을 쥔 채 끝점을 기다리지 않는다).
1. `claim` — 작업을 잠그고, 원문이 그대로인지 다시 재고, 예산을 잡고, 어느 revision 을 어느 제공자로 보내는지(`memory_job_inputs`) 원장에 적고 커밋한다. **원장에 적지 못하면 호출도 없다.** 원장에는 본문 · 키 · 응답이 없다.
2. 호출 — 1 에서 읽어 얼린 본문만 보낸다.
3. `publish` — 다시 잠그고, 내 lease 가 살아 있고 원문이 그대로일 때만 결과를 쓴다. 잊힌 기억의 결과는 되살아나지 않는다.

**결과의 뜻을 뭉개지 않는다.** 제공자 실패는 `error` 시도와 재시도이고 "끝남" 이 아니다. lease 를 잃은 호출의 결과는 버리고 그 시도의 비용은 `unknown` 으로 남긴다(TencentDB 재확인, PRD §14) — 답이 왔어도 그 사이에 다른 작업자가
같은 일을 맡았을 수 있다. 답이 없던 시도도 0 으로 치지 않는다. 시도는 `MAX_ATTEMPTS` 까지이고, 그 뒤 `failed` 는 `RETRY_FAILED` 뒤에 한 번 더 기회를 받는다(끝점이 돌아오면 채워지게, 그러나 쉬지 않고 부르지 않게).

**기본 설치에서는 아무것도 돌지 않는다** — 제공자를 고르지 않으면 작업을 내지도 부르지도 않는다(HTTP 0). 공유 범위의 본문도, Workspace · 조직의 자리에 쓴 본문도(`owner_place`), 공유 세션 · 봇 대화가 쓴 본문도(`chat_sendable`) 대상이 아니다 — 주인이 고른 끝점은 주인의 것이다. 작업 하나는 revision + 제공자 지문 하나다 — 같은 판을 같은 제공자로 두 번 내지 않는다(`dedupe_key`).
"""
from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Optional, Sequence
from urllib.parse import urlsplit

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.db import memory_entries as E
from backend.db import memory_budget_reservations as B
from backend.db import memory_job_attempts as A
from backend.db import memory_job_inputs as I
from backend.db import memory_jobs as J
from backend.db import memory_revisions as R
from backend.memory import budget as budget_book
from backend.memory import database as memdb
from backend.memory import embeddings, revisions
from backend.memory import settings as memory_settings
from backend.memory.models import CORE_SCOPES

_log = logging.getLogger("nabla.memory")

EMBEDDING = "embedding"
QUEUED, LEASED, DONE, FAILED, PAUSED, CANCELLED = "queued", "leased", "done", "failed", "paused", "cancelled"
OPEN = (QUEUED, LEASED, PAUSED)
ALL_STATES = (QUEUED, LEASED, DONE, FAILED, PAUSED, CANCELLED)
MAX_ATTEMPTS = 2
LEASE = timedelta(seconds=120)
RETRY_SOON = timedelta(seconds=30)
RETRY_FAILED = timedelta(minutes=10)
PAUSE_CHECK = timedelta(minutes=10)
NOT_OWNER_ONLY = "not_owner_only"      # 주인만 읽지 않는 대화가 쓴 본문이라 붙잡아 둔 작업(D599) — 닫힌 상태로 두고 `PAUSE_CHECK` 마다 다시 잰다
QUEUE_MAX = 1000                       # 대기 상한 — 넘으면 새 작업을 내지 않고 벡터 없이 둔다(원문은 저장됐다). 빈자리가 나면 채우기가 다시 찾는다
BACKFILL_MAX = QUEUE_MAX // 2          # 채우기가 쓰는 몫 — 새 쓰기의 자리를 뺏지 않는다
RECHECK_SHARE = 4                      # 채우기 한 차례의 빈자리 가운데 다시 재어 보낼 수 있게 된 붙잡힌 작업(D599)에 먼저 주는 몫의 분모 — 4분의 1, 적어도 하나


def _insert(c: sa.Connection, values: dict[str, Any]) -> bool:
    # 넣었는가는 RETURNING 으로 잰다 — INSERT 의 `rowcount` 는 드라이버마다 다르다(psycopg 는 닫힌 커서에서 -1 이라 겹침도 "넣음" 으로 읽혔다)
    statement = (pg_insert(J) if c.dialect.name == "postgresql" else sqlite_insert(J)).values(**values)
    return c.execute(statement.on_conflict_do_nothing(index_elements=["dedupe_key"]).returning(J.c.job_id)).first() is not None


def _open_count(c: sa.Connection) -> int:
    return int(c.execute(sa.select(sa.func.count()).select_from(J).where(J.c.state.in_(OPEN))).scalar() or 0)


def enqueue_embedding(c: sa.Connection, *, memory_id: str, revision_id: str, fingerprint: str, now: datetime, generation: Optional[int] = None) -> Optional[str]:
    """문서 임베딩 작업 하나 — 쓰기와 같은 트랜잭션에서 낸다(outbox). 이미 있거나 큐가 꽉 찼으면 None."""
    if _open_count(c) >= QUEUE_MAX:
        return None
    job_id = "job_" + uuid.uuid4().hex
    done = _insert(c, {"job_id": job_id, "kind": EMBEDDING, "dedupe_key": f"{EMBEDDING}:{revision_id}:{fingerprint}", "memory_id": memory_id,
                       "revision_id": revision_id, "fingerprint": fingerprint, "state": QUEUED, "attempts": 0, "next_attempt_at": now,
                       "generation": memory_settings.load()["generation"] if generation is None else generation, "created_at": now, "updated_at": now})
    return job_id if done else None


def owner_place() -> list[sa.ColumnElement]:
    """주인의 자리에 쓴 행만 — 임베딩 끝점은 주인이 고른 주인의 것이라, Workspace · 조직의 자리에 쓴 본문은 그리로 보내지 않는다(D598, D564 「남은 것」).
    범위가 아니라 행의 자리 칸으로 잰다: Workspace 세션이 과제 범위로 쓴 본문에도 자리(`workspace_id`)가 찍히고(D564 의 6), 범위 칸이 어긋난 행도 자리로 걸러진다.
    그런 본문은 다른 끝점으로 돌리지 않고 벡터 없이 남는다 — 키워드로만 찾힌다."""
    return [E.c.workspace_id.is_(None), E.c.org_id.is_(None)]


def sendable_place(workspace_id: Optional[str], org_id: Optional[str]) -> bool:
    """쓰기 때의 같은 규칙(`MemoryStore._embedding_target`) — 자리가 없는 쓰기만 주인의 끝점으로 보낸다. `owner_place` 와 같이 None 만 "자리 없음" 이다(빈 글자도 자리로 친다)."""
    return workspace_id is None and org_id is None


def chat_sendable(session_id: Optional[str]) -> bool:
    """그 판을 쓴 세션이 Chat 대화의 차례면, 그 대화가 주인만 읽는 대화일 때만 주인의 끝점으로 보낸다(D599). 공유 세션(D582) · 봇 대화(D587)의 본문은 자리 칸이
    없어도 다른 이가 읽는 대화의 글이다. 문서를 못 읽거나 없는 대화(지운 대화 · 아직 저장 전인 새 대화)도 지금은 보내지 않는다 — 누락된 공유 문맥을 개인으로 풀지
    않는다. 새 대화는 문서가 생긴 뒤 채우기(`memory.backfill`)가 다시 잰다. Chat 이 아닌 세션(run 의 노드 · 연결 · 사람)은 여기서 막지 않는다."""
    if not session_id or not str(session_id).startswith("chat:"):
        return True
    from backend import sessions

    return sessions.owner_only(str(session_id)[len("chat:"):])


def body_sendable(c: sa.Connection, memory_id: str, body_hash: str) -> bool:
    """그 본문을 쓴 판들 — 같은 기억 · 같은 본문 해시의 모든 판 — 가운데 주인의 끝점으로 보내지 않을 대화(`chat_sendable`)가 쓴 판이 없는가(D599).
    마지막 판만 보면 안 된다: 확정 · 되살리기 · 꼬리표 · 합치기가 만든 판은 본문을 그대로 두고 고친 사람의 출처를 단다(교차 리뷰 P1)."""
    writers = c.execute(sa.select(R.c.session_id).where(R.c.memory_id == memory_id, R.c.body_hash == body_hash,
                                                        R.c.session_id.like("chat:%")).distinct()).scalars().all()
    return all(chat_sendable(s) for s in writers)


def _job_key(fingerprint: str) -> sa.ColumnElement:
    """그 판 · 그 제공자의 작업 열쇠(`dedupe_key`, `enqueue_embedding` 과 같은 꼴)를 판 칸으로 짓는다 — 작업을 유일 색인으로 찾는다. 판 · 지문 칸으로 재면
    색인이 없어 후보마다 작업 표를 훑는다(교차 리뷰 4회차 P2 — 쓰기 잠금 안에서 붙잡힌 판이 많을 때)."""
    return sa.literal(f"{EMBEDDING}:") + R.c.revision_id + sa.literal(f":{fingerprint}")


def not_held(fingerprint: str) -> sa.ColumnElement:
    """주인만 읽지 않는 대화가 쓴 본문이라 `claim` 이 붙잡아 둔 판(`NOT_OWNER_ONLY`)이 아니다 — 상태의 `vectors_pending` 이 그 판을 기다리는 것으로 세지
    않는다(D599). 판단을 작업 행에 적으므로 막힌 대화마다 `IN` 목록을 짓지 않는다(교차 리뷰 2회차 P2 — 변수 상한)."""
    return ~sa.exists().where(J.c.dedupe_key == _job_key(fingerprint), J.c.state == CANCELLED, J.c.error_code == NOT_OWNER_ONLY)


def eligible(fingerprint: str, model: str, now: datetime) -> list[sa.ColumnElement]:
    """임베딩할 것이 남은 지금의 판 — 살아 있고, 코어 범위이고 주인의 자리에 썼고(공유 범위 · Workspace 에 쓴 본문은 대상이 아니다), 그 모델 · 지금 본문의 벡터가 없다. 지문이 다른 벡터가 있어도 없는 것이다(PRD §5.1)."""
    from backend.db import memory_vectors as V

    return [E.c.purged_at.is_(None), E.c.status.in_(("inferred", "confirmed")), E.c.scope.in_(CORE_SCOPES), *owner_place(), revisions.current(now),
            ~sa.exists().where(V.c.memory_id == E.c.id, V.c.model == model, V.c.body_hash == R.c.body_hash,
                               sa.or_(V.c.fingerprint == fingerprint, V.c.fingerprint.is_(None)))]


def register_missing(c: sa.Connection, *, fingerprint: str, model: str, now: datetime, limit: int) -> int:
    """벡터가 없는 판의 작업을 낸다(U9 — 제공자를 켜면 저절로 채운다). 한 번에 `limit` 개, 큐의 절반까지만. 시간이 된 `failed` 는 다시 줄을 세운다. 내지 못한 것은 다음 차례에 다시 찾는다(이어 갈 위치는 "아직 벡터가 없다" 자체다)."""
    # 제공자를 바꿨다 — 옛 제공자로 줄 선 작업은 새 계정으로 옮기지 않고 닫는다(PRD §10). 되돌리면 아래에서 다시 줄을 세운다
    c.execute(sa.update(J).where(J.c.kind == EMBEDDING, J.c.state.in_(OPEN), J.c.fingerprint != fingerprint, sa.or_(J.c.state != LEASED, J.c.lease_until < now))
              .values(state=CANCELLED, error_code="provider_changed", lease_owner=None, lease_until=None, updated_at=now, finished_at=now))
    c.execute(sa.update(J).where(J.c.kind == EMBEDDING, J.c.state == FAILED, J.c.fingerprint == fingerprint, J.c.next_attempt_at <= now)
              .values(state=QUEUED, attempts=0, error_code=None, updated_at=now, finished_at=None))
    room = min(limit, BACKFILL_MAX - _open_count(c))
    if room <= 0:
        return 0
    # 주인만 읽지 않는 대화가 쓴 본문으로 붙잡아 둔 작업(D599, `claim`) 가운데 다시 잴 때가 된 것을 여기서 바로 잰다 — 지금도 채울 판(`eligible`)의 것만, 다시 잴
    # 시각 · id 가 이른 것부터 한 차례에 `limit` 개까지. 본문이 바뀌어 지난 판이 된 작업은 닫힌 채 두고, 돌아가는 자리를 차지하지 않는다.
    # 아직 막힌 작업은 다음 잴 시각만 뒤로 민다(돌아가며 잰다) — 줄에 넣지 않으니 큐 자리를 쓰지 않고, 새 판의 자리도 빼앗지 않는다(교차 리뷰 7회차 P2).
    # 막힌 채 줄에 넣으면 `claim` 의 순서(`created_at`)에서 보낼 수 있게 된 오래된 작업이 굶는다(5회차 P2). 고칠 때는 아직 붙잡힌 채 시각이 된 작업만 고친다 —
    # 그 사이 다른 일꾼이 줄에 넣고 맡은 작업의 임대를 되돌리지 않는다(5회차 P2)
    held = sa.and_(J.c.state == CANCELLED, J.c.error_code == NOT_OWNER_ONLY)
    due = c.execute(sa.select(J.c.job_id, J.c.next_attempt_at, E.c.id.label("memory_id"), R.c.body_hash)
                    .select_from(J.join(R, R.c.revision_id == J.c.revision_id).join(E, E.c.id == R.c.memory_id))
                    .where(J.c.kind == EMBEDDING, J.c.fingerprint == fingerprint, held, J.c.next_attempt_at <= now, *eligible(fingerprint, model, now))
                    .order_by(J.c.next_attempt_at, J.c.job_id).limit(limit)).all()
    sendable = []
    for job in due:
        still_held = (J.c.job_id == job.job_id, J.c.fingerprint == fingerprint, held, J.c.next_attempt_at <= now)
        if body_sendable(c, job.memory_id, job.body_hash):
            sendable.append((job.next_attempt_at, still_held))
        else:
            c.execute(sa.update(J).where(*still_held).values(next_attempt_at=now + PAUSE_CHECK, updated_at=now))
    # 줄 서 있거나 쉬는 중인 작업이 있는 판은 건너뛴다. 끝났거나 닫힌 작업뿐인데 벡터가 없으면(벡터 표를 다시 만들었거나 제공자를 되돌렸다) 그 작업을 다시 세운다.
    # 붙잡아 둔 판도 건너뛴다(위에서 잰다). 작업은 유일 색인으로 찾는다(`_job_key`). 보낼 수 있게 된 작업이 있으면 빈자리의 몫(`RECHECK_SHARE`)은 이 판들이 쓰지
    # 못한다 — 막힌 새 판이 깨어날 때마다 자리를 다 채우면 그 작업이 끝없이 밀린다(교차 리뷰 6회차 P2)
    waiting = sa.exists().where(J.c.dedupe_key == _job_key(fingerprint), sa.or_(J.c.state.in_((*OPEN, FAILED)), held))
    share = min(len(sendable), max(1, room // RECHECK_SHARE))
    fresh = sa.select(E.c.id, R.c.revision_id, E.c.updated_at).select_from(E.join(R, R.c.memory_id == E.c.id)).where(*eligible(fingerprint, model, now), ~waiting)
    if share < room:
        rows = c.execute(fresh.order_by(E.c.updated_at.desc(), E.c.id).limit(room - share)).all()
    else:
        # 빈자리가 하나뿐이고 보낼 수 있게 된 작업이 기다린다 — 가장 오래 기다린 새 판과 가장 먼저 다시 잴 때가 된 작업 가운데 더 오래 기다린 쪽이 그 자리를 쓴다.
        # 새 판은 그 기억을 고친 시각, 작업은 다시 잴 시각으로 잰다. 늘 작업에 주면 보낼 수 있게 된 작업이 잇따를 때 새 판이 굶고(교차 리뷰 8회차 P2), 늘 새 판에 주면
        # 막힌 새 판이 잇따를 때 그 작업이 굶는다(6회차 P2). 가장 새 판과 견주면 더 새 판이 차례마다 들어올 때 오래 기다린 새 판이 가려진다(9회차 P2).
        # 빈자리가 둘 이상이면 몫이 `room - 1` 을 넘지 않아 새 판도 하나는 받는다
        oldest = c.execute(fresh.order_by(E.c.updated_at, E.c.id).limit(1)).all()
        if oldest and revisions.aware(oldest[0].updated_at) < revisions.aware(sendable[0][0]):
            rows, share = oldest, 0
        else:
            rows = []
    generation = memory_settings.load()["generation"]
    count = 0
    for r in rows:
        if enqueue_embedding(c, memory_id=r.id, revision_id=r.revision_id, fingerprint=fingerprint, now=now, generation=generation):
            count += 1
            continue
        count += c.execute(sa.update(J).where(J.c.dedupe_key == f"{EMBEDDING}:{r.revision_id}:{fingerprint}", J.c.state.in_((DONE, CANCELLED))).values(
            state=QUEUED, attempts=0, error_code=None, next_attempt_at=now, updated_at=now, finished_at=None)).rowcount or 0
    # 보낼 수 있게 된 작업은 몫과, 새 판이 쓰고 남은 자리에서 줄에 넣는다. 넘친 것은 붙잡힌 채 그 시각으로 남아 다음 차례에 먼저 잰다
    for _, still_held in sendable[:room - len(rows)]:
        count += c.execute(sa.update(J).where(*still_held).values(state=QUEUED, attempts=0, error_code=None, next_attempt_at=now,
                                                                updated_at=now, finished_at=None)).rowcount or 0
    return count


@dataclass
class Claim:
    job_id: str
    memory_id: str
    revision_id: str
    attempt_no: int
    body: str
    body_hash: str
    reservation: Optional[str]
    reserved: int


def _host(base_url: Optional[str]) -> Optional[str]:
    return urlsplit(base_url).hostname if base_url else None


def _job_spent(c: sa.Connection, job_id: str) -> int:
    """이 작업의 앞선 시도가 쓴 몫 — 답이 있었으면 그 비용, 없었으면 잡은 액수다(0 으로 치지 않는다, PRD §10)."""
    return int(c.execute(sa.select(sa.func.coalesce(sa.func.sum(sa.func.coalesce(A.c.cost_micros, A.c.reserved_micros)), 0)).where(A.c.job_id == job_id)).scalar() or 0)


def _quote(sel: embeddings.Selection, body: str, attempts_left: int, now: datetime) -> Optional[int]:
    """이 호출의 최악 금액(micro-USD). 로컬은 0, 가격을 모르면 None(보류). 토큰 수의 상한은 UTF-8 바이트 수다 — 토큰 하나는 1바이트보다 작을 수 없는 byte-BPE 모델의 상한이고, 그 밖의 모델은 사람이 적은 가격에 그 여유를 넣는다."""
    if embeddings.is_local(sel):
        return 0
    price = memory_settings.price_for(embeddings.fingerprint(sel), now=now)
    if price is None:
        return None
    return max(1, int(len(body.encode("utf-8")) * price["input_usd_per_mtok"] * attempts_left))


def _finish_attempt(c: sa.Connection, job_id: str, attempt_no: int, *, status: str, now: datetime, error: Optional[str] = None,
                    cost: Optional[int] = None, usage: Optional[str] = None) -> None:
    c.execute(sa.update(A).where(A.c.job_id == job_id, A.c.attempt_no == attempt_no, A.c.status == "intent").values(
        status=status, error_code=error, ended_at=now, cost_micros=cost, usage_kind=usage))


def _retry_or_fail(c: sa.Connection, job_id: str, attempts: int, *, error: str, now: datetime) -> None:
    """실패한 시도 뒤 — 시도가 남았으면 곧 다시, 다 썼으면 `failed`. 어느 쪽도 끝난 일이 아니다."""
    if attempts < MAX_ATTEMPTS:
        values: dict[str, Any] = {"state": QUEUED, "next_attempt_at": now + RETRY_SOON}
    else:
        values = {"state": FAILED, "next_attempt_at": now + RETRY_FAILED, "finished_at": now}
    c.execute(sa.update(J).where(J.c.job_id == job_id).values(lease_owner=None, lease_until=None, error_code=error, updated_at=now, **values))


def _last_attempt(c: sa.Connection, job_id: str) -> int:
    return int(c.execute(sa.select(sa.func.max(A.c.attempt_no)).where(A.c.job_id == job_id)).scalar() or 0)


def _settle_abandoned(c: sa.Connection, now: datetime) -> None:
    """닫힌 작업에 남은 주인 없는 예약을 정산한다 — 작업을 닫으면(잊기 · 제공자 바꿈) `claim` 이 그 작업을 다시 집지 않으므로, 맡았던 작업자가 사라지면 예약이 그날 내내 묶여 뒤의 호출을 막는다. 보냈는지 모르니 푸는 대신 잡은 액수를 쓴 것으로 친다(PRD §10). 기한 안의 작업자와 lease 가 끝난 작업(작업 행을 쥔 `claim` 의 몫)은 건드리지 않는다.
    잠금 순서는 시도 → 예약 → 하루 합계다(`_publish` 와 같다). 시도를 먼저 모두 잡고 날짜 순서로 정산한다(D544) — 하루 합계를 쥔 채 다음 시도를 기다리거나 날짜를 거슬러 쥐면 교착이다. 답을 쓰는 작업자가 쥔 시도는 기다리지 않고 건너뛴다: 그 작업자가 정산한다."""
    held = c.execute(sa.select(B.c.reservation_id, A.c.job_id, A.c.attempt_no).select_from(B.join(A, A.c.reservation_id == B.c.reservation_id).join(J, J.c.job_id == A.c.job_id)).where(
        B.c.state == budget_book.HELD, B.c.created_at < now - LEASE, J.c.state != LEASED).order_by(B.c.payer, B.c.day, A.c.job_id, A.c.attempt_no)).all()
    mine = [row for row in held if c.execute(sa.select(A.c.job_id).where(A.c.job_id == row.job_id, A.c.attempt_no == row.attempt_no).with_for_update(skip_locked=True)).first() is not None]
    for row in mine:
        _finish_attempt(c, row.job_id, row.attempt_no, status="unknown", now=now, error="lease_expired", usage="unknown")
        budget_book.settle(c, row.reservation_id, cost=None, now=now)


def _close_expired(c: sa.Connection, expired: Sequence[Any], now: datetime) -> None:
    """맡았던 작업자가 사라졌다 — 그 시도는 보냈는지 모른다. 0 으로 치지 않는다(PRD §10). 오늘 몫을 잡기 전에 날짜 순서로 모두 닫는다(D544) — 작업 순서로 쥐면 다른 `claim` 과 서로의 하루 합계를 기다린다."""
    rows = [c.execute(sa.select(A.c.job_id, A.c.attempt_no, A.c.reservation_id, B.c.payer, B.c.day).select_from(A.outerjoin(B, B.c.reservation_id == A.c.reservation_id)).where(
        A.c.job_id == job.job_id, A.c.attempt_no == _last_attempt(c, job.job_id))).first() for job in expired]
    for row in sorted(filter(None, rows), key=lambda r: (r.payer or "", r.day or "", r.job_id)):
        _finish_attempt(c, row.job_id, row.attempt_no, status="unknown", now=now, error="lease_expired", usage="unknown")
        budget_book.settle(c, row.reservation_id, cost=None, now=now)


def claim(store: Any, sel: embeddings.Selection, *, owner: str, limit: int, only: Optional[Sequence[str]] = None) -> list[Claim]:
    """1 — 작업을 맡고 원장을 적는다. 커밋이 끝난 것만 호출한다."""
    fingerprint = embeddings.fingerprint(sel)
    now = store.now()
    settings = memory_settings.load()
    claims: list[Claim] = []
    # 닫힌 작업의 정산은 따로 커밋한다 — 뒤에서 쥐는 하루 합계가 날짜를 거슬러 가지 않게(D544)
    with memdb.writing(store.engine()).begin() as c:
        _settle_abandoned(c, now)
    with memdb.writing(store.engine()).begin() as c:
        ready = sa.or_(sa.and_(J.c.state.in_((QUEUED, PAUSED)), J.c.next_attempt_at <= now), sa.and_(J.c.state == LEASED, J.c.lease_until < now))
        query = sa.select(J).where(J.c.kind == EMBEDDING, J.c.fingerprint == fingerprint, ready)
        if only is not None:
            query = query.where(J.c.job_id.in_(list(only)))
        query = query.order_by(J.c.created_at.desc(), J.c.job_id).limit(limit)
        if c.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        taken = c.execute(query).all()
        _close_expired(c, [job for job in taken if job.state == LEASED], now)
        for job in taken:
            if job.state == LEASED and int(job.attempts) >= MAX_ATTEMPTS:
                _retry_or_fail(c, job.job_id, int(job.attempts), error="lease_expired", now=now)
                continue
            source = c.execute(sa.select(R.c.body, R.c.body_hash, R.c.version).select_from(E.join(R, R.c.memory_id == E.c.id)).where(
                R.c.revision_id == job.revision_id, *eligible_source(now))).first()
            if source is None or source.body is None:
                c.execute(sa.update(J).where(J.c.job_id == job.job_id).values(state=CANCELLED, error_code="source_changed", lease_owner=None, lease_until=None,
                                                                              updated_at=now, finished_at=now))
                continue
            if not body_sendable(c, job.memory_id, source.body_hash):
                # 공유 세션 · 봇 대화가 쓴 본문(D599) — 이 규칙 앞에 줄 선 작업 · 재시도 · 재시작 뒤의 작업도 호출 전에 걸린다. 원장에 시도도 입력도 남기지 않고
                # 붙잡아 두며, `PAUSE_CHECK` 뒤에 채우기가 다시 잰다(문서가 아직 없던 새 대화는 그때 보낸다)
                c.execute(sa.update(J).where(J.c.job_id == job.job_id).values(state=CANCELLED, error_code=NOT_OWNER_ONLY, next_attempt_at=now + PAUSE_CHECK,
                                                                              lease_owner=None, lease_until=None, updated_at=now, finished_at=now))
                continue
            # 시도 번호는 원장의 것이라 줄지 않는다 — `attempts` 는 이번 차례의 수이고 `failed` 를 다시 세울 때 0 이 된다
            attempt_no = _last_attempt(c, job.job_id) + 1
            quote = _quote(sel, source.body, MAX_ATTEMPTS - int(job.attempts), now)
            if quote is None:
                c.execute(sa.update(J).where(J.c.job_id == job.job_id).values(state=PAUSED, error_code="price_unknown", next_attempt_at=now + PAUSE_CHECK, lease_owner=None,
                                                                              lease_until=None, updated_at=now))
                continue
            reservation = None
            if quote > 0:
                reservation = budget_book.reserve(c, amount=quote, now=now, daily_usd=settings["budget"]["daily_usd"], job_usd=settings["budget"]["job_usd"], job_id=job.job_id,
                                                  job_spent=_job_spent(c, job.job_id))
                if reservation is None:
                    c.execute(sa.update(J).where(J.c.job_id == job.job_id).values(state=PAUSED, error_code="budget", next_attempt_at=now + PAUSE_CHECK, lease_owner=None,
                                                                                  lease_until=None, updated_at=now))
                    continue
            c.execute(sa.insert(A).values(job_id=job.job_id, attempt_no=attempt_no, provider=sel.provider, model=sel.model, endpoint_host=_host(sel.base_url),
                                          generation=settings["generation"], status="intent", started_at=now, reservation_id=reservation, reserved_micros=quote))
            c.execute(sa.insert(I).values(job_id=job.job_id, attempt_no=attempt_no, ordinal=0, memory_id=job.memory_id, revision_id=job.revision_id,
                                          version=source.version, role="document"))
            c.execute(sa.update(J).where(J.c.job_id == job.job_id).values(state=LEASED, attempts=int(job.attempts) + 1, lease_owner=owner, lease_until=now + LEASE, error_code=None, updated_at=now))
            claims.append(Claim(job.job_id, job.memory_id, job.revision_id, attempt_no, source.body, source.body_hash, reservation, quote))
    return claims


def eligible_source(now: datetime) -> list[sa.ColumnElement]:
    """그 판이 지금도 보낼 만한가 — 닫히지 않았고 지금 유효하고 항목이 살아 있고 코어 범위이고 주인의 자리다. 호출 직전(`claim`)과 결과를 쓰기 직전(`_publish`)에 다시 잰다 —
    이 규칙 앞에 줄 선 작업 · 재시도 · lease 가 끝나 다시 맡은 작업도 여기서 닫힌다(`source_changed`, 원장에 시도가 남지 않고 호출도 없다)."""
    return [E.c.purged_at.is_(None), E.c.status.in_(("inferred", "confirmed")), E.c.scope.in_(CORE_SCOPES), *owner_place(), revisions.current(now)]


def _publish(store: Any, sel: embeddings.Selection, *, owner: str, claims: list[Claim], vectors: Optional[list[Any]], error: Optional[str]) -> dict[str, int]:
    """3 — 결과를 쓴다. `vectors` 가 None 이면 호출이 실패했다(`error`)."""
    now = store.now()
    fingerprint = embeddings.fingerprint(sel)
    model = sel.model or ""
    out = {"embedded": 0, "failed": 0, "dropped": 0}
    dims: set[int] = set()
    # 한 건에 한 트랜잭션, 잠금은 머리 → 작업 → 시도 → 예약 → 하루 합계 순서다(앞은 `forget`, 뒤는 `claim` · `_settle_abandoned` 와 같다). 순서가 갈리면 PostgreSQL 이 한쪽을 교착으로 끊고, 머리를 여럿 쥐면 머리 여럿을 잠그는 쇠퇴와 갈린다
    for index, item in enumerate(claims):
        with memdb.writing(store.engine()).begin() as c:
            c.execute(sa.select(E.c.id).where(E.c.id == item.memory_id).with_for_update()).first()
            job = c.execute(sa.select(J).where(J.c.job_id == item.job_id).with_for_update()).first()
            c.execute(sa.select(A.c.job_id).where(A.c.job_id == item.job_id, A.c.attempt_no == item.attempt_no).with_for_update()).first()
            lease_kept = job is not None and job.state == LEASED and job.lease_owner == owner       # 맡을 때마다 새 이름이다 — 같은 이름이면 그 사이 아무도 맡지 않았다
            if not lease_kept:
                # lease 를 잃었다 — 답이 왔어도 쓰지 않는다. 그 사이 다른 작업자가 맡았을 수 있다. 비용은 모름이다(잡은 액수가 그대로 남는다)
                _finish_attempt(c, item.job_id, item.attempt_no, status="unknown", now=now, error="lease_lost", usage="unknown")
                budget_book.settle(c, item.reservation, cost=None, now=now)
                out["dropped"] += 1
                continue
            cost = item.reserved or 0
            usage = "none" if not item.reserved else "estimate"
            if vectors is None:
                # 호출이 실패했다 — 제공자가 답하지 않은 것을 "끝남, 자료 없음" 으로 적지 않는다
                _finish_attempt(c, item.job_id, item.attempt_no, status="error", now=now, error=error, usage="unknown")
                budget_book.settle(c, item.reservation, cost=None, now=now)
                _retry_or_fail(c, item.job_id, int(job.attempts), error=error or "endpoint", now=now)
                out["failed"] += 1
                continue
            budget_book.settle(c, item.reservation, cost=cost, now=now)
            vec = vectors[index]
            if not embeddings.valid_vector(vec):
                _finish_attempt(c, item.job_id, item.attempt_no, status="error", now=now, error="invalid_vector", cost=cost, usage=usage)
                _retry_or_fail(c, item.job_id, int(job.attempts), error="invalid_vector", now=now)
                out["failed"] += 1
                continue
            # 머리 행을 잠근 **뒤의** 새 문장이라 판이 지금 것이다 — 잠금을 기다린 한 문장의 판 칸은 문장을 시작할 때의 것이다(`MemoryStore._locked`). 늦게 온 벡터가 더 새 벡터를 덮지 못하게
            still = c.execute(sa.select(R.c.revision_id).select_from(E.join(R, R.c.memory_id == E.c.id)).where(
                R.c.revision_id == item.revision_id, R.c.body_hash == item.body_hash, *eligible_source(now))).first()
            if still is None or not body_sendable(c, item.memory_id, item.body_hash):
                # 호출하는 사이에 잊히거나 바뀌었다 — 되살리지 않는다. 보낸 사실은 원장에 남는다
                _finish_attempt(c, item.job_id, item.attempt_no, status="ok", now=now, cost=cost, usage=usage)
                c.execute(sa.update(J).where(J.c.job_id == item.job_id).values(state=CANCELLED, error_code="source_changed", lease_owner=None, lease_until=None,
                                                                               updated_at=now, finished_at=now))
                continue
            if not store._replace_vector(c, item.memory_id, model, vec, now, body_hash=item.body_hash, fingerprint=fingerprint):
                _finish_attempt(c, item.job_id, item.attempt_no, status="error", now=now, error="invalid_vector", cost=cost, usage=usage)
                _retry_or_fail(c, item.job_id, int(job.attempts), error="invalid_vector", now=now)
                out["failed"] += 1
                continue
            _finish_attempt(c, item.job_id, item.attempt_no, status="ok", now=now, cost=cost, usage=usage)
            c.execute(sa.update(J).where(J.c.job_id == item.job_id).values(state=DONE, lease_owner=None, lease_until=None, error_code=None, updated_at=now, finished_at=now))
            out["embedded"] += 1
            dims.add(len(vec))
    for dim in dims:
        store._ensure_vector_index(store.engine(), dim)
    return out


def run_once(store: Any, *, limit: int, only: Optional[Sequence[str]] = None) -> dict[str, Any]:
    """한 차례 — 맡고, 부르고, 쓴다. 맡은 것이 없으면 끝점을 부르지 않는다."""
    sel = store.selection()
    if sel.embedder is None:
        return {"embedded": 0, "failed": 0, "claimed": 0}
    owner = f"{os.getpid()}:{uuid.uuid4().hex[:12]}"
    claims = claim(store, sel, owner=owner, limit=limit, only=only)
    if not claims:
        return {"embedded": 0, "failed": 0, "claimed": 0}
    vectors: Optional[list[Any]] = None
    error: Optional[str] = None
    reason: Optional[str] = None
    try:
        vectors = sel.embedder.embed([item.body for item in claims])
        if not isinstance(vectors, list) or len(vectors) != len(claims):
            vectors, error, reason = None, "wrong_count", "the embedding endpoint returned the wrong number of vectors"
    except Exception as exc:  # noqa: BLE001 — 끝점의 실패는 재시도로 미룬다(키 · 원문은 싣지 않는다)
        _log.warning("memory embedding failed: %s", exc if isinstance(exc, embeddings.EmbeddingError) else type(exc).__name__)
        error, reason = "endpoint", "the embedding endpoint did not answer"
    done = _publish(store, sel, owner=owner, claims=claims, vectors=vectors, error=error)
    return {**done, "claimed": len(claims), **({"reason": reason} if reason else {})}


def cancel_for(c: sa.Connection, memory_id: str, *, now: datetime) -> None:
    """잊은 기억의 작업을 닫는다 — 진행 중이어도 publish 가 원문을 다시 재어 쓰지 않는다. 시도 · 입력 원장은 본문 없는 묘비로 남는다(PRD §11)."""
    c.execute(sa.update(J).where(J.c.memory_id == memory_id, J.c.state.in_(OPEN)).values(
        state=CANCELLED, error_code="source_forgotten", lease_owner=None, lease_until=None, updated_at=now, finished_at=now))


def queue_status(c: sa.Connection) -> dict[str, Any]:
    """상태 라우트의 칸 — 쌓인 수 · 실패 수 · 보류와 그 까닭 · 가장 오래된 대기."""
    counts = dict(c.execute(sa.select(J.c.state, sa.func.count()).group_by(J.c.state)).all())
    oldest = c.execute(sa.select(sa.func.min(J.c.created_at)).where(J.c.state.in_(OPEN))).scalar()
    paused = [row[0] for row in c.execute(sa.select(J.c.error_code).where(J.c.state == PAUSED).distinct().limit(5)).all() if row[0]]
    return {"pending": int(counts.get(QUEUED, 0)) + int(counts.get(LEASED, 0)), "paused": int(counts.get(PAUSED, 0)), "failed": int(counts.get(FAILED, 0)),
            **({"paused_reasons": sorted(paused)} if paused else {}), "oldest_at": oldest}


def _row(job: Any) -> dict[str, Any]:
    return {"id": job.job_id, "kind": job.kind, "memory_id": job.memory_id, "revision_id": job.revision_id, "state": job.state, "attempts": int(job.attempts),
            "error_code": job.error_code, "generation": int(job.generation)}


def listing(c: sa.Connection, *, state: Optional[str], input_memory_id: Optional[str], limit: int) -> list[sa.Row]:
    """작업 목록 — 최근 것부터. `input_memory_id` 는 그 기억을 입력으로 보낸 작업만이다(PRD §8 의 역조회 — 잊은 기억의 id 도 묘비로 답한다)."""
    query = sa.select(J)
    if state:
        query = query.where(J.c.state == state)
    if input_memory_id:
        query = query.where(sa.exists().where(I.c.job_id == J.c.job_id, I.c.memory_id == input_memory_id))
    return c.execute(query.order_by(J.c.created_at.desc(), J.c.job_id).limit(limit)).all()


def detail(c: sa.Connection, job_id: str) -> Optional[dict[str, Any]]:
    """작업 하나와 시도마다의 입력 — 본문 · 해시 · 키 · 모델 응답은 어디에도 없다. 입력이 지금 없는 기억이면 그렇게 말한다(`forgotten`)."""
    job = c.execute(sa.select(J).where(J.c.job_id == job_id)).first()
    if job is None:
        return None
    attempts = c.execute(sa.select(A).where(A.c.job_id == job_id).order_by(A.c.attempt_no)).all()
    inputs = c.execute(sa.select(I).where(I.c.job_id == job_id).order_by(I.c.attempt_no, I.c.ordinal)).all()
    alive = {r[0] for r in c.execute(sa.select(E.c.id).where(E.c.id.in_({i.memory_id for i in inputs}))).all()} if inputs else set()
    return {**_row(job), "attempts_detail": [
        {"attempt": a.attempt_no, "provider": a.provider, "model": a.model, "endpoint_host": a.endpoint_host, "generation": int(a.generation), "status": a.status,
         "error_code": a.error_code, "started_at": a.started_at, "ended_at": a.ended_at, "reserved_usd": int(a.reserved_micros) / budget_book.MICROS,
         "cost_usd": None if a.cost_micros is None else int(a.cost_micros) / budget_book.MICROS, "usage": a.usage_kind,
         "inputs": [{"memory_id": i.memory_id, "revision_id": i.revision_id, "version": i.version, "role": i.role, "forgotten": i.memory_id not in alive}
                    for i in inputs if i.attempt_no == a.attempt_no]} for a in attempts]}

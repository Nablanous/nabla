"""기억의 두 시간축 — 사건 시간(`valid_from` · `valid_to`, 언제 맞았는가)과 시스템 시간(`recorded_at` · `invalidated_at`, Nabla 가 언제 그렇게 알았는가)(D544, PRD §5 · §7).

항목(`memory_entries`)은 논리 id 와 운영 칸(support · 사용 시각 · 쇠퇴)의 자리이고, 본문 · 상태 · 꼬리표 · 중요도의 정본은 revision(`memory_revisions`)이다. **바꾸면 행을 고치지 않고 닫고 새 행을 더한다** —
옛 행의 `valid_to` 만 바꾸면 그때의 관점을 되살릴 수 없다. 예외는 둘이다: 닫는 `invalidated_at` 과, 본문을 지우는 purge(복원할 수 없는 쪽이 사람의 뜻이다).

구간은 `[시작, 끝)` 이다. `valid_from` 의 NULL 은 시작을 모르는 과거, `valid_to` · `invalidated_at` 의 NULL 은 열린 끝이다. 시스템 시각은 호출자가 고를 수 없고, 잠금을 얻은 뒤 정하며 같은 항목 안에서 줄지 않는다
(`commit_time` — 시계가 뒤로 가도 이전 시각 + 1µs). "지금" 은 그 행을 적은 시각보다 이를 수 없으므로 행마다 `max(시계, recorded_at)` 로 잰다(`current`) — 시계가 되돌아가거나 같은 순간에 고쳐도 방금 쓴 사실이 숨거나 옛 값과 겹쳐 보이지 않는다.

이 모듈은 트랜잭션 안에서만 부르고 HTTP · 파일을 만지지 않는다. 인가는 부르는 쪽(`store` · `policy`)이 먼저 한다.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Optional

import sqlalchemy as sa

from backend.db import memory_entries as E
from backend.db import memory_revisions as R

TICK = timedelta(microseconds=1)
#: 여러 항목을 한 번에 물을 때 한 문장에 싣는 id 의 수 — 어느 백엔드의 바인드 상한에도 한참 못 미친다
MANY = 500
_NEWEST = R.alias("newest_revision")     # 항목의 마지막 시스템 시각을 재는 판 — 바깥 판과 묶이지 않게 별칭을 쓴다
#: revision 이 싣는 값 — 다음 판으로 이어지는 칸
PAYLOAD = ("body", "body_hash", "status", "tags", "importance")
#: 쓴 쪽 — 서버가 찍는다
ACTOR = ("by_agent", "by_user", "connection", "session_id", "run_id")


def aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def new_id() -> str:
    return "rev_" + uuid.uuid4().hex


def current(at: datetime) -> sa.ColumnElement:
    """지금 유효한 행 — 시스템에서 닫히지 않았고 사건 구간이 지금을 품는다. 항목의 지금은 `max(at, 그 항목의 마지막 recorded_at)` 이다(PRD §7 의 clamp): 방금 쓴 판이 숨지 않고, 한 항목의 판을 모두 같은 지금으로 재므로 현재 판은 많아야 하나다. 행마다 재면 시계가 되돌아갔을 때 손대지 않은 옛 구간과 최신 구간이 함께 현재가 된다."""
    last = sa.select(sa.func.max(_NEWEST.c.recorded_at)).where(_NEWEST.c.memory_id == R.c.memory_id).correlate(R).scalar_subquery()
    return sa.and_(R.c.invalidated_at.is_(None),
                   sa.or_(R.c.valid_from.is_(None), R.c.valid_from <= at, R.c.valid_from <= last),
                   sa.or_(R.c.valid_to.is_(None), sa.and_(at < R.c.valid_to, last < R.c.valid_to)))


def at_time(as_of: datetime, known_at: Optional[datetime]) -> sa.ColumnElement:
    """`known_at` 에 Nabla 가 알던 것 가운데 `as_of` 에 맞았던 행(PRD §7 의 식). `known_at` 이 없으면 지금 아는 것이다 — 시계와 비교하지 않아 방금 쓴 판이 숨지 않는다."""
    event = sa.and_(sa.or_(R.c.valid_from.is_(None), R.c.valid_from <= as_of), sa.or_(R.c.valid_to.is_(None), as_of < R.c.valid_to))
    if known_at is None:
        return sa.and_(event, R.c.invalidated_at.is_(None))
    return sa.and_(event, R.c.recorded_at <= known_at, sa.or_(R.c.invalidated_at.is_(None), known_at < R.c.invalidated_at))


def commit_time(c: sa.Connection, memory_id: str, now: datetime) -> datetime:
    """이 항목의 다음 시스템 시각 — 잠금을 얻은 뒤에 부른다. 이전 시각보다 언제나 크다(CHECK `recorded_at < invalidated_at` 의 근거)."""
    last = aware(c.execute(sa.select(sa.func.max(R.c.recorded_at)).where(R.c.memory_id == memory_id)).scalar())
    return now if last is None or now > last else last + TICK


def live(c: sa.Connection, memory_id: str) -> list[sa.Row]:
    """시스템에서 닫히지 않은 행 — 사건 시작 순(시작을 모르면 맨 앞)."""
    rows = c.execute(sa.select(R).where(R.c.memory_id == memory_id, R.c.invalidated_at.is_(None))).all()
    return sorted(rows, key=lambda r: (aware(r.valid_from) or datetime.min.replace(tzinfo=timezone.utc), r.revision_id))


def visible(c: sa.Connection, memory_id: str, at: datetime) -> Optional[sa.Row]:
    return c.execute(sa.select(R).where(R.c.memory_id == memory_id, current(at)).order_by(R.c.recorded_at.desc()).limit(1)).first()


def visible_many(c: sa.Connection, memory_ids: Iterable[str], at: datetime) -> dict[str, sa.Row]:
    """`visible` 의 여러 항목 판 — 항목마다 묻지 않고 `MANY` 개씩 한 문장으로 읽는다(기억 그래프의 노드처럼 한 번에 여럿을 보일 때). 지금 유효한 판이
    없는 항목은 답에 없다. 같은 식(`current`)으로 재고, 한 항목에 현재 판이 둘이면(있어서는 안 된다) `visible` 처럼 가장 늦게 적힌 것이다."""
    ids = list(dict.fromkeys(memory_ids))
    out: dict[str, sa.Row] = {}
    for start in range(0, len(ids), MANY):
        for row in c.execute(sa.select(R).where(R.c.memory_id.in_(ids[start:start + MANY]), current(at)).order_by(R.c.recorded_at.desc())):
            out.setdefault(row.memory_id, row)
    return out


def append(c: sa.Connection, memory_id: str, *, version: int, values: Mapping[str, Any], valid_from: Optional[datetime], valid_to: Optional[datetime],
           recorded_at: datetime, origin: str, operation: str, actor: Mapping[str, Any], supersedes: Optional[str] = None) -> str:
    """새 행 하나. 닫는 일은 부르는 쪽이 한다."""
    revision_id = new_id()
    c.execute(sa.insert(R).values(revision_id=revision_id, memory_id=memory_id, version=version, valid_from=valid_from, valid_to=valid_to,
                                  recorded_at=recorded_at, temporal_origin=origin, operation=operation, supersedes_revision_id=supersedes,
                                  **{k: values[k] for k in PAYLOAD}, **{k: actor.get(k) for k in ACTOR}))
    return revision_id


def close(c: sa.Connection, revision_ids: list[str], at: datetime) -> None:
    if revision_ids:
        c.execute(sa.update(R).where(R.c.revision_id.in_(revision_ids), R.c.invalidated_at.is_(None)).values(invalidated_at=at))


def payload(row: Any) -> dict[str, Any]:
    return {k: getattr(row, k) for k in PAYLOAD}


def snapshot(c: sa.Connection, row: Any, *, recorded_at: datetime, version: int, operation: str, actor: Mapping[str, Any], **changes: Any) -> str:
    """같은 사건 구간 그대로 값만 바꾼 새 판 — 상태 바꿈 · 합치기의 꼬리표 · 쇠퇴. 그 시각 전의 관점은 옛 행에 남는다(PRD §5.1 의 시스템 시간 축 변경)."""
    close(c, [row.revision_id], recorded_at)
    return append(c, row.memory_id, version=version, values={**payload(row), **changes}, valid_from=row.valid_from, valid_to=row.valid_to,
                  recorded_at=recorded_at, origin=row.temporal_origin, operation=operation, actor=actor, supersedes=row.revision_id)


def retire_all(c: sa.Connection, memory_id: str, changed: Any, *, recorded_at: datetime, version: int, operation: str, actor: Mapping[str, Any]) -> str:
    """폐기는 항목 전체의 일이다 — 지금 판과 아직 끝나지 않은 구간(예약)을 모두 폐기로 덮는다. 지금 판만 덮으면 예약이 발효될 때 id 읽기와 `as_of` 검색에 옛 상태로 되살아난다. 이미 끝난 구간은 그때의 모습으로 남고, 폐기 전 시각의 관점(`known_at`)도 그대로다. `changed` 의 새 판 id 를 돌려준다."""
    revision = snapshot(c, changed, recorded_at=recorded_at, version=version, operation=operation, actor=actor, status="retired")
    for row in live(c, memory_id):
        if row.status != "retired" and (row.valid_to is None or aware(row.valid_to) > recorded_at):
            snapshot(c, row, recorded_at=recorded_at, version=version, operation=operation, actor=actor, status="retired")
    return revision


def restore_all(c: sa.Connection, memory_id: str, changed: Any, *, recorded_at: datetime, version: int, operation: str, actor: Mapping[str, Any], status: str) -> str:
    """되살리기 — `changed`(지금 판)는 `status` 로, 폐기로 덮였던 다른 구간은 덮이기 전 상태로 돌린다. 사람이 예약한 확정은 확정으로 돌아온다. `changed` 의 새 판 id 를 돌려준다."""
    revision = snapshot(c, changed, recorded_at=recorded_at, version=version, operation=operation, actor=actor, status=status)
    for row in live(c, memory_id):
        if row.status == "retired":
            before = c.execute(sa.select(R.c.status).where(R.c.revision_id == row.supersedes_revision_id)).scalar()
            snapshot(c, row, recorded_at=recorded_at, version=version, operation=operation, actor=actor, status=before if before in ("inferred", "confirmed") else status)
    return revision


def splice(c: sa.Connection, memory_id: str, *, start: datetime, end: Optional[datetime], version: int, values: Mapping[str, Any], recorded_at: datetime,
           origin: str, operation: str, actor: Mapping[str, Any]) -> str:
    """사건 구간 `[start, end)` 에 새 값을 넣는다 — 겹치는 현재 행을 닫고 겹치지 않는 앞 · 뒤 조각을 같은 값으로 다시 더한다. 같은 항목의 현재 행끼리 구간이 겹치지 않는 규칙은 여기서 지킨다(PRD §5.1 끝 —
    PostgreSQL 전용 exclusion constraint 에 맡기지 않는다). 새 행의 id 를 돌려준다."""
    closed: list[str] = []
    pieces: list[tuple[Any, Optional[datetime], Optional[datetime]]] = []
    for row in live(c, memory_id):
        left, right = aware(row.valid_from), aware(row.valid_to)
        if not ((right is None or start < right) and (end is None or left is None or left < end)):
            continue                                                 # 겹치지 않는 행은 그대로 둔다 — 미래 예약도 여기 든다
        closed.append(row.revision_id)
        if left is None or left < start:
            pieces.append((row, left, start))
        if end is not None and (right is None or end < right):
            pieces.append((row, end, right))
    close(c, closed, recorded_at)
    for row, piece_from, piece_to in pieces:
        append(c, memory_id, version=version, values=payload(row), valid_from=piece_from, valid_to=piece_to, recorded_at=recorded_at,
               origin=row.temporal_origin, operation="split", actor=actor, supersedes=row.revision_id)
    return append(c, memory_id, version=version, values=values, valid_from=start, valid_to=end, recorded_at=recorded_at, origin=origin,
                  operation=operation, actor=actor, supersedes=closed[-1] if closed else None)


def next_boundary(c: sa.Connection, memory_id: str, after: datetime) -> Optional[datetime]:
    """`after` 뒤의 다음 사건 경계 — 날짜 없는 교체가 미래 예약을 건드리지 않게 그 앞에서 멈춘다(PRD §7). 지금 행의 끝이나 다음 행의 시작 가운데 이른 쪽이다."""
    bounds = []
    for row in live(c, memory_id):
        for edge in (aware(row.valid_from), aware(row.valid_to)):
            if edge is not None and edge > after:
                bounds.append(edge)
    return min(bounds) if bounds else None


def project(c: sa.Connection, memory_id: str, at: datetime, latest: str, **extra: Any) -> None:
    """항목의 머리 칸을 지금 유효한 판으로 맞춘다(없으면 마지막에 낸 판). 머리는 관리 표시와 옛 독자의 자리이고 읽기의 정본은 revision 이다. 같은 트랜잭션에서만 부른다."""
    row = visible(c, memory_id, at) or c.execute(sa.select(R).where(R.c.revision_id == latest)).first()
    values = {"latest_revision_id": latest, **extra}
    if row is not None and row.body is not None:
        values.update(body=row.body, body_hash=row.body_hash, status=row.status, tags=row.tags, importance=row.importance)
    elif row is not None:
        values.update(status=row.status)
    c.execute(sa.update(E).where(E.c.id == memory_id).values(**values))


def purge(c: sa.Connection, memory_ids: list[str]) -> None:
    """본문 제거 — 모든 판의 본문 · 해시 · 꼬리표를 지운다. 과거 시점으로도 복원하지 못한다(PRD §5.1)."""
    if memory_ids:
        c.execute(sa.update(R).where(R.c.memory_id.in_(memory_ids)).values(body=None, body_hash=None, tags=[]))

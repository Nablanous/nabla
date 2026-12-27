"""기억 그래프 — 항목 사이의 링크와 그 이웃 조회(D716, Nabla Memory 로드맵 PR-2).

링크는 `memory_links` 의 한 줄이다(마이그레이션 0007). 두 끝(`source_id` → `target_id`)과 관계(`RELATIONS`)와 출처(`human` · `agent` · `auto`)를 갖는다.
범위 칸은 따로 없다 — **링크는 양 끝을 모두 읽을 수 있는 호출자에게만 있다.** 그래서 경계는 항목의 정책(`backend/memory/policy.py`)이 그대로 정한다:

- 만들기 · 자동 잇기는 두 끝을 모두 읽을 수 있어야 하고(`require_read` — 읽을 수 없는 끝은 그 항목의 읽기와 같은 403 · 404), 읽기 전용 호출자는 못 한다.
  잊어 본문이 지워진 항목(묘비)은 잇지 않는다.
- 조회는 시작 항목을 읽을 수 있어야 하고, 이웃은 호출자가 읽을 수 있는 항목만 싣는다. 읽을 수 없는 항목은 **지나가지도 않는다** — 그 너머의 항목과 그 항목에
  닿는 링크의 존재를 말하지 않는다. 공유 범위(Pro)가 닫혔거나 명부를 못 읽으면 그 항목은 읽을 수 없는 것이다(닫는 쪽).
- 지우기는 사람이면 두 끝을 읽을 수 있는 링크, 에이전트는 자기가 만든 링크만이다(`can_forget` 의 "자기 후보만" 과 같은 결). 읽을 수 없는 링크는 없는 것이다(404).

중복과 오염을 표와 서버가 함께 막는다. 같은 두 끝 · 같은 관계는 한 줄이고(UNIQUE), 자기 자신은 표가 거절한다. 방향 없는 관계(`SYMMETRIC`)는 두 끝을 id 순으로
적어 거꾸로 된 중복도 한 줄이다. 한 항목에 닿는 링크는 `MAX_LINKS` 를 넘지 않는다. 두 끝은 id 순으로 잠그고 판단한다 — 같은 쌍을 동시에 이어도 한 줄이다
(Postgres `FOR UPDATE`, SQLite `BEGIN IMMEDIATE`). 항목을 잊으면 외래 키(`ON DELETE CASCADE`)가, 폐기 30일 뒤의 묘비는 쇠퇴(`MemoryStore.decay`)가 그 링크를 지운다.

자동 잇기(`auto_link`)는 요청한 항목 하나에 대해서만 돈다 — 쓰기마다 몰래 돌지 않는다. 같은 칸(범위 · 주인 · 과제 · Workspace · 조직)이 모두 같은 살아 있는
항목만 후보이고, 저장된 본문의 낱말 겹침(Jaccard)이 `AUTO_MIN` 이상인 것 가운데 `AUTO_LIMIT` 개까지 `related` 로 잇는다. 이미 어떤 관계로든 이어진 쌍은 건너뛴다.
임베딩 끝점을 부르지 않는다 — 본문이 어디로도 나가지 않고(D599), 같은 입력이면 같은 결과다.
"""
from __future__ import annotations

import re
import uuid
from collections import deque
from datetime import datetime
from typing import Any, Callable, Iterable, Optional, Sequence

import sqlalchemy as sa

from backend import audit
from backend.db import MEMORY_LINK_RELATIONS
from backend.db import memory_entries as E
from backend.db import memory_links as L
from backend.db import memory_revisions as R
from backend.memory import database as memdb
from backend.memory import kg, locks, policy, revisions
from backend.memory.models import READ_ONLY, Caller, MemoryDenied, MemoryInvalid, MemoryNotFound, MemoryUnavailable, ScopeNotEnabled, SearchQuery, valid_id
from backend.memory.store import _HANGUL_WORD, _ROW, _VIEW, _db_errors, _expiry_reason, _iso, _korean_stem, _words

import logging

_log = logging.getLogger("nabla.memory")

RELATIONS = MEMORY_LINK_RELATIONS
#: 방향 없는 관계 — 두 끝을 id 순으로 적는다(거꾸로 된 중복이 한 줄이 되게)
SYMMETRIC = frozenset({"related", "contradicts"})
DIRECTIONS = ("both", "out", "in")
MAX_DEPTH = 3
MAX_NODES = 200
OVERVIEW_MAX_NODES = 400
OVERVIEW_DEFAULT_NODES = 200
OVERVIEW_BODY_CHARS = 600
DEFAULT_NODES = 50
#: 한 항목에 닿는 링크의 상한 — 한 항목이 그래프 전체를 끌어당기지 못하게
MAX_LINKS = 64
AUTO_LIMIT = 3
AUTO_MIN = 0.32
#: 자동 잇기가 견주는 같은 칸의 최근 항목 수
AUTO_POOL = 200
_LINK_ID = re.compile(r"lnk_[0-9a-f]{32}")
_HEAD = list(E.c)
CHANGED = "The memories changed while linking. Try again"


def new_link_id() -> str:
    return "lnk_" + uuid.uuid4().hex


def valid_link_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_LINK_ID.fullmatch(value))


def check_relation(value: Any) -> str:
    if value is None:
        return "related"
    if value not in RELATIONS:
        raise MemoryInvalid("relation must be one of " + ", ".join(RELATIONS))
    return value


def check_relations(values: Optional[Iterable[Any]]) -> Optional[list[str]]:
    if not values:
        return None
    return sorted({check_relation(v) for v in values})


def _check_id(value: Any, what: str) -> str:
    if not valid_id(value):
        raise MemoryInvalid(f"{what} must be a memory id (mem_ followed by 32 hex characters)")
    return value


def _ends(source: str, target: str, relation: str) -> tuple[str, str]:
    if source == target:
        raise MemoryInvalid("A memory cannot link to itself")
    return (min(source, target), max(source, target)) if relation in SYMMETRIC else (source, target)


def _check_writable(caller: Caller) -> None:
    if caller.read_only:
        raise MemoryDenied(READ_ONLY)


def _readable(caller: Caller, row: Any, can_read: Optional[Callable[[Any], bool]] = None) -> bool:
    """이 호출자가 그 항목을 읽을 수 있는가 — 범위가 닫혔거나(Pro 가 꺼짐) 명부를 못 읽으면 읽을 수 없는 것이다(닫는 쪽). 잠근 기억(D785)은 그래프에 없다. `can_read` 는 같은 묶음의 행이
    함께 쓰는 판정(`policy.row_reader`)이다 — 주지 않으면 이 행만의 판정을 새로 한다."""
    if policy.locked(row):
        return False
    try:
        return can_read(row) if can_read is not None else policy.policy(row.scope).can_read(caller, row)
    except (ScopeNotEnabled, MemoryUnavailable):
        return False


def _lock(c: sa.Connection, ids: Sequence[str]) -> dict[str, Any]:
    """항목들을 id 순으로 잠그고 머리 행을 돌려준다 — 두 쓰기가 같은 쌍을 거꾸로 잠가 서로 기다리지 않게. 없는 id 는 빠진다."""
    out: dict[str, Any] = {}
    for mid in sorted(set(ids)):
        row = c.execute(sa.select(*_HEAD).where(E.c.id == mid).with_for_update()).first()
        if row is not None:
            out[mid] = row
    return out


def _degree(c: sa.Connection, mid: str) -> int:
    return int(c.execute(sa.select(sa.func.count()).select_from(L).where(sa.or_(L.c.source_id == mid, L.c.target_id == mid))).scalar() or 0)


def _linked(c: sa.Connection, a: str, b: str) -> bool:
    """두 항목이 어떤 관계 · 방향으로든 이미 이어져 있는가."""
    return c.execute(sa.select(L.c.link_id).where(sa.or_(sa.and_(L.c.source_id == a, L.c.target_id == b),
                                                         sa.and_(L.c.source_id == b, L.c.target_id == a))).limit(1)).first() is not None


def _insert(c: sa.Connection, caller: Caller, source: str, target: str, relation: str, origin: str, now: datetime) -> dict[str, Any]:
    values = {"link_id": new_link_id(), "source_id": source, "target_id": target, "relation": relation, "origin": origin,
              "by_agent": caller.agent_id if caller.is_agent else None, "by_user": caller.owner_id, "connection": caller.connection,
              "session_id": caller.session_id, "run_id": caller.run_id, "created_at": now}
    c.execute(sa.insert(L).values(**values))
    return _link(values)


def _link(row: Any) -> dict[str, Any]:
    get = row.get if isinstance(row, dict) else lambda k: getattr(row, k)
    return {"id": get("link_id"), "source": get("source_id"), "target": get("target_id"), "relation": get("relation"), "origin": get("origin"),
            "agent": get("by_agent"), "connection": get("connection"), "created_at": _iso(get("created_at"))}


def _audit(kind: str, caller: Caller, link: dict[str, Any], *, summary: str) -> None:
    """추적만(D165) — 링크의 id 와 두 끝 · 관계만 남긴다. 본문은 싣지 않는다."""
    audit.record(kind, summary, actor=caller.actor() if caller.is_agent else None,
                 detail={k: link.get(k) for k in ("id", "source", "target", "relation", "origin")},
                 agent=caller.agent_id if caller.is_agent else None, run_id=caller.run_id, connection=caller.connection)


def _link_in_tx(c: sa.Connection, caller: Caller, source: Any, target: Any, relation: Any, now: datetime) -> dict[str, Any]:
    """쓰기 트랜잭션 안에서 두 항목을 잇는다 — `link` · `curator.apply` · `MemoryStore.share_to_task` 가 같은 길을 쓴다."""
    _check_writable(caller)
    source, target = _check_id(source, "source"), _check_id(target, "target")
    relation = check_relation(relation)
    source, target = _ends(source, target, relation)
    rows = _lock(c, (source, target))
    for mid in (source, target):
        row = rows.get(mid)
        if row is None:
            raise MemoryNotFound("No memory with that id")
        policy.policy(row.scope).require_read(caller, row)
        if row.purged_at is not None:
            raise MemoryInvalid("A forgotten memory cannot be linked")
    found = c.execute(sa.select(L).where(L.c.source_id == source, L.c.target_id == target, L.c.relation == relation)).first()
    if found is not None:
        if not caller.is_agent and found.origin == "auto":
            c.execute(sa.update(L).where(L.c.link_id == found.link_id).values(
                origin="human", by_agent=None, by_user=caller.owner_id, connection=None, session_id=caller.session_id, run_id=caller.run_id
            ))
            found = c.execute(sa.select(L).where(L.c.link_id == found.link_id)).first()
        return {**_link(found), "created": False}
    if _degree(c, source) >= MAX_LINKS or _degree(c, target) >= MAX_LINKS:
        raise MemoryInvalid(f"A memory can have at most {MAX_LINKS} links. Remove one first")
    out = _insert(c, caller, source, target, relation, "agent" if caller.is_agent else "human", now)
    return {**out, "created": True}


# ── 만들기 · 지우기 ────────────────────────────────────────────────
@_db_errors
def link(store: Any, caller: Caller, source: Any, target: Any, relation: Any = None) -> dict[str, Any]:
    """두 항목을 잇는다. 같은 링크가 이미 있으면 그것을 돌려준다(`created: False`) — 같은 호출을 되풀이해도 한 줄이다."""
    _check_writable(caller)
    relation_checked = check_relation(relation)
    try:
        with memdb.writing(store.engine()).begin() as c:
            out = _link_in_tx(c, caller, source, target, relation_checked, store.now())
    except sa.exc.IntegrityError:
        raise MemoryInvalid(CHANGED) from None          # 잠금 밖의 경합(한 끝이 지워졌다) — 다시 부르면 지금 상태로 답한다
    if out.get("created"):
        _audit("memory_linked", caller, out, summary=f"Memories linked ({relation_checked})")
    return out


@_db_errors
def unlink(store: Any, caller: Caller, link_id: Any) -> dict[str, Any]:
    """링크 하나를 지운다. 두 끝을 모두 읽을 수 없으면 없는 링크다(404). 에이전트는 자기가 만든 링크만 지운다."""
    _check_writable(caller)
    if not valid_link_id(link_id):
        raise MemoryInvalid("Link ids look like lnk_ followed by 32 hex characters")
    with memdb.writing(store.engine()).begin() as c:
        found = c.execute(sa.select(L).where(L.c.link_id == link_id)).first()
        if found is None:
            raise MemoryNotFound("No link with that id")
        rows = _lock(c, (found.source_id, found.target_id))
        if len(rows) < 2 or not all(_readable(caller, r) for r in rows.values()):
            raise MemoryNotFound("No link with that id")
        if caller.is_agent and not _made_by(caller, found):
            raise MemoryDenied("Agents can remove only the links they made")
        c.execute(sa.delete(L).where(L.c.link_id == link_id))
    out = _link(found)
    _audit("memory_unlinked", caller, out, summary=f"Memory link removed ({found.relation})")
    return {"id": link_id, "removed": True}


def _made_by(caller: Caller, row: Any) -> bool:
    if caller.connection:
        return row.connection == caller.connection
    return bool(caller.agent_id) and row.by_agent == caller.agent_id and not row.connection


# ── 자동 잇기 ──────────────────────────────────────────────────────
def _terms(text: Optional[str]) -> set[str]:
    return {(_korean_stem(w) if _HANGUL_WORD.fullmatch(w) else w) for w in _words(text or "") if len(w) > 1}


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


@_db_errors
def auto_link(store: Any, caller: Caller, mid: Any, *, limit: int = AUTO_LIMIT) -> dict[str, Any]:
    """그 항목과 같은 칸의 비슷한 항목을 `related` 로 잇는다(모듈 설명). 새로 만든 링크만 돌려준다 — 이미 이어진 쌍 · 상한에 찬 항목은 건너뛴다."""
    _check_writable(caller)
    mid = _check_id(mid, "id")
    limit = max(1, min(int(limit), AUTO_LIMIT))
    now = store.now()
    created: list[dict[str, Any]] = []
    try:
        with memdb.writing(store.engine()).begin() as c:
            head = c.execute(sa.select(*_HEAD).where(E.c.id == mid)).first()
            if head is None:
                raise MemoryNotFound("No memory with that id")
            policy.policy(head.scope).require_read(caller, head)
            if head.purged_at is not None or head.status == "retired":
                return {"id": mid, "links": []}
            mine = revisions.visible(c, mid, now)
            mine_body = mine.body if mine is not None else None
            mine_tags = list(mine.tags or []) if mine is not None else []
            if not kg.content_terms(mine_body) and not kg.extract_concepts(mine_body, mine_tags):
                return {"id": mid, "links": []}
            same = [E.c.scope == head.scope, E.c.id != mid, E.c.status != "retired", E.c.purged_at.is_(None), revisions.current(now)]
            for col in ("owner_id", "task_id", "owner_agent_id", "workspace_id", "org_id"):
                value = getattr(head, col)
                same.append(E.c[col].is_(None) if value is None else E.c[col] == value)
            pool = c.execute(sa.select(*_HEAD, R.c.body.label("current_body"), R.c.tags.label("current_tags")).select_from(E.join(R, R.c.memory_id == E.c.id))
                             .where(*same).order_by(E.c.updated_at.desc(), E.c.id).limit(AUTO_POOL)).all()
            scored = sorted(((score, r.id) for r in pool if _readable(caller, r)
                             and (score := kg.similarity(mine_body, mine_tags, r.current_body, list(r.current_tags or []))) >= AUTO_MIN),
                            key=lambda x: (-x[0], x[1]))
            chosen = [rid for _, rid in scored if not _linked(c, mid, rid)][:limit]
            if not chosen:
                return {"id": mid, "links": []}
            rows = _lock(c, (mid, *chosen))
            if mid not in rows:
                raise MemoryNotFound("No memory with that id")
            for rid in chosen:
                if rid not in rows or _linked(c, mid, rid) or _degree(c, mid) >= MAX_LINKS or _degree(c, rid) >= MAX_LINKS:
                    continue
                source, target = _ends(mid, rid, "related")
                created.append(_insert(c, caller, source, target, "related", "auto", now))
    except sa.exc.IntegrityError:
        raise MemoryInvalid(CHANGED) from None
    for out in created:
        _audit("memory_linked", caller, out, summary="Memories linked automatically (related)")
    return {"id": mid, "links": created}


def auto_link_silent(store: Any, caller: Caller, mid: Any, *, limit: int = AUTO_LIMIT) -> list[dict[str, Any]]:
    """쓰기 · 자동 캡처 직후 같은 칸의 관련 기억을 결정론적으로 자동 연결한다.
    읽기 전용이거나 잠금 경합 · 상한에 걸려도 쓰기 자체를 실패시키지 않는다."""
    if caller.read_only or not valid_id(mid):
        return []
    try:
        out = auto_link(store, caller, mid, limit=limit)
        return list(out.get("links") or [])
    except Exception as exc:  # noqa: BLE001 — 자동 지식 그래프 연결은 저장 경로를 막지 않는다
        _log.debug("memory auto_link skipped for %s (%s)", mid, type(exc).__name__)
        return []


# ── 조회 ──────────────────────────────────────────────────────────
_EDGE_FACTOR = 8
_VISIBLE_CHUNK = 500


@_db_errors
def subgraph(store: Any, caller: Caller, mid: Any, *, depth: int = 1, relations: Optional[Iterable[Any]] = None, direction: str = "both",
             limit: int = DEFAULT_NODES, include_retired: bool = False, body_chars: Optional[int] = None) -> dict[str, Any]:
    """시작 항목에서 `depth` 걸음 안의 이웃과 그 사이 링크. 읽을 수 없는 항목은 싣지도 지나가지도 않는다. 노드가 `limit` 에 차면 `truncated` 다.
    읽기만 한다 — 사용 시각을 적지 않고 기한이 지난 후보를 폐기하지도 않는다(그런 항목은 보이지 않을 뿐이다)."""
    mid = _check_id(mid, "id")
    depth = int(depth)
    if not 1 <= depth <= MAX_DEPTH:
        raise MemoryInvalid(f"depth must be 1 to {MAX_DEPTH}")
    if direction not in DIRECTIONS:
        raise MemoryInvalid("direction must be both, out or in")
    limit = max(1, min(int(limit), MAX_NODES))
    wanted = check_relations(relations)
    now = store.now()
    view = store._inbox_view(now)
    closed = None if view is None else view[0]
    with store.engine().connect() as c:
        root = c.execute(sa.select(*_HEAD).where(E.c.id == mid)).first()
        if root is None:
            raise MemoryNotFound("No memory with that id")
        policy.policy(root.scope).require_read(caller, root)
        if _held_back(caller, root, view):
            raise MemoryUnavailable("The Inbox could not be read, so this task memory is held back until it can be")
        if not _lifetime_visible(c, store, root, now, closed, include_retired):
            return {"root": mid, "depth": depth, "nodes": [], "links": [], "truncated": False}
        hops = {mid: 0}
        frontier = [mid]
        truncated = False
        for step in range(1, depth + 1):
            if not frontier or (len(hops) >= limit and truncated):
                break
            fresh = _neighbor_ids(c, frontier, direction, wanted, hops)
            nxt = []
            for start in range(0, len(fresh), _VISIBLE_CHUNK):
                batch = fresh[start:start + _VISIBLE_CHUNK]
                kept = _visible(c, store, caller, batch, now, view, closed, include_retired)
                for nid in batch:
                    if nid not in kept:
                        continue
                    if len(hops) >= limit:
                        truncated = True
                        break
                    hops[nid] = step
                    nxt.append(nid)
                if truncated:
                    break
            frontier = nxt
        # 실린 노드 사이의 링크는 모두 싣는다 — 방향은 걸어 나가는 길만 고른다. 읽을 수 없는 끝에 닿는 링크는 노드가 없어 빠진다
        among = sorted(hops)
        q = sa.select(L).where(L.c.source_id.in_(among), L.c.target_id.in_(among))
        if wanted:
            q = q.where(L.c.relation.in_(wanted))
        edge_limit = limit * _EDGE_FACTOR
        edges = c.execute(q.order_by(L.c.created_at, L.c.link_id).limit(edge_limit + 1)).all()
        if len(edges) > edge_limit:
            truncated = True
            edges = edges[:edge_limit]
        # 실린 노드의 모습은 한 번에 읽는다 — 노드마다 머리와 판을 따로 물으면 노드 수의 두 배만큼 문장이 나간다
        shown = store._shown_many(c, hops, now)
        if mid not in shown:
            raise MemoryNotFound("No memory with that id")      # 걷는 사이 시작 항목이 지워졌다 — 지워진 뒤에 온 요청과 같은 답이다
        shown[mid] = locks.fill(c, [shown[mid]])[0]             # 잠근 기억에서 시작한 것은 화면 앞의 사람뿐이다(`require_read`, D785)
        nodes = [_node(nid, hops[nid], shown[nid], body_chars) for nid in sorted(hops, key=lambda n: (hops[n], n)) if nid in shown]
    # 걷는 사이 지워진 이웃은 싣지 않고, 그 항목에 닿는 링크도 뺀다(노드 없는 링크를 내지 않는다)
    links = [_link(e) for e in edges if e.source_id in shown and e.target_id in shown]
    return {"root": mid, "depth": depth, "nodes": nodes, "links": links, "truncated": truncated}


def _neighbor_ids(c: sa.Connection, frontier: Sequence[str], direction: str, wanted: Optional[list[str]], seen: dict[str, int]) -> list[str]:
    """`frontier` 에서 `direction` · `wanted` 로 한 걸음에 닿는 아직 방문하지 않은 이웃 id 목록.
    보이지 않는 관계 · 이웃이 가시 결과의 `limit` 몫을 깎지 않도록 미리 자르지 않고 고유 id 를 모은다."""
    queries = []
    if direction in ("both", "out"):
        q = sa.select(L.c.target_id.label("nid")).where(L.c.source_id.in_(frontier))
        if wanted:
            q = q.where(L.c.relation.in_(wanted))
        queries.append(q)
    if direction in ("both", "in"):
        q = sa.select(L.c.source_id.label("nid")).where(L.c.target_id.in_(frontier))
        if wanted:
            q = q.where(L.c.relation.in_(wanted))
        queries.append(q)
    stmt = queries[0].distinct() if len(queries) == 1 else sa.union(*queries)
    return sorted({nid for nid in c.execute(stmt).scalars() if nid not in seen})


def _held_back(caller: Caller, row: Any, view: Optional[tuple[list[str], list[str]]]) -> bool:
    """에이전트에게 보류하는 과제 후보 — 어느 Inbox Task 가 닫혔는지 모르면 그 Task 의 후보는 검색 · 꾸러미 · id 읽기처럼 보이지 않는다(`MemoryStore.read`)."""
    return (caller.is_agent and row.status == "inferred" and row.scope == "task" and str(row.task_id or "").startswith("task_")
            and (view is None or row.task_id in set(view[1])))


def _lifetime(row: Any, now: datetime, closed: Any, include_retired: bool) -> Optional[bool]:
    """생애 규칙 가운데 머리만 보고 정해지는 몫 — 묘비 · 폐기(요청하지 않으면)는 보이지 않고(False), 기한이 남은 항목은 보인다(True). 기한이 지난 후보는
    사람이 확정한 판이 살아 있을 때만 보이므로 여기서는 모른다(None) — 부르는 쪽이 판을 묻는다."""
    if row.purged_at is not None or (row.status == "retired" and not include_retired):
        return False
    return None if _expiry_reason(row, now, closed) else True


def _lifetime_visible(c: sa.Connection, store: Any, row: Any, now: datetime, closed: Any, include_retired: bool) -> bool:
    """시작 항목과 이웃이 함께 따르는 생애 규칙 — 묘비 · 폐기(요청하지 않으면) · 기한이 지난 후보는 보이지 않는다(그래프는 고치지 않는다)."""
    known = _lifetime(row, now, closed, include_retired)
    return store._confirmed_by_person(c, row.id) if known is None else known


def _visible(c: sa.Connection, store: Any, caller: Caller, ids: Sequence[str], now: datetime, view: Any, closed: Any,
             include_retired: bool) -> set[str]:
    """`ids` 가운데 이 호출자에게 보이는 항목. 판정의 순서는 항목마다 그대로다(읽을 수 있는가 → 보류 → 생애) — 읽을 수 없는 항목은 판을 묻는 데까지 가지
    않는다. 기한이 지난 후보의 "사람이 확정한 판이 있는가" 만 후보마다 묻지 않고 한 번에 묻는다."""
    if not ids:
        return set()
    out = set()
    expired = []
    rows = c.execute(sa.select(*_HEAD).where(E.c.id.in_(ids))).all()
    can_read = policy.row_reader(caller)        # 이 묶음의 행을 읽은 뒤에 만든다 — 묶음마다 새로 만들고 넘겨 쓰지 않는다
    for row in rows:
        if not _readable(caller, row, can_read) or _held_back(caller, row, view):
            continue
        known = _lifetime(row, now, closed, include_retired)
        if known is None:
            expired.append(row.id)
        elif known:
            out.add(row.id)
    if expired:
        out |= store._confirmed_by_person_many(c, expired)
    return out


def _node(mid: str, hop: int, shown: Any, body_chars: Optional[int]) -> dict[str, Any]:
    """노드 하나 — `shown` 은 그 항목의 지금 모습(`MemoryStore._shown_many` 의 한 칸)이다."""
    body = None if shown.purged_at else shown.body
    out: dict[str, Any] = {"id": mid, "hop": hop, "scope": shown.scope, "kind": shown.kind, "status": shown.status, "tags": list(shown.tags or []),
                           "task_id": shown.task_id, "importance": float(shown.importance)}
    if body is not None and body_chars is not None and len(body) > body_chars:
        out["body"], out["body_truncated"] = body[:body_chars], True
    else:
        out["body"] = body
    if getattr(shown, "not_current", False):
        out["current"] = False
    for key in ("owner_agent_id", "workspace_id", "org_id"):
        if getattr(shown, key):
            out[key] = getattr(shown, key)
    return out


@_db_errors
def overview(
    store: Any,
    caller: Caller,
    *,
    scopes: Optional[list[str]] = None,
    query: str = "",
    tags: Optional[list[str]] = None,
    agent: Optional[str] = None,
    place: Optional[str] = None,
    include_retired: bool = False,
    include_concepts: bool = True,
    limit: int = OVERVIEW_DEFAULT_NODES,
) -> dict[str, Any]:
    """호출자가 읽을 수 있는 전체 지식 그래프 개요(Obsidian 스타일 그래프 뷰용).

    `MemoryStore._filters` 의 범위 · 만료 · 조직 격리 조건을 그대로 써서 읽지 못하는 항목의
    본문 · 링크 · 추출 개념이 단 하나도 섞이지 않는다. 읽기 전용이며 DB 를 고치지 않는다.
    """
    cap = max(1, min(int(limit), OVERVIEW_MAX_NODES))
    statuses = ["inferred", "confirmed", "retired"] if include_retired else ["inferred", "confirmed"]
    sq = SearchQuery(
        query="",
        scopes=scopes,
        agent=agent or None,
        place=place,
        tags=list(tags or []),
        statuses=statuses,
        mode="keyword",
        limit=cap,
    )
    eng = store.engine()
    now = store.now()
    where = store._filters(caller, sq, now, eng.dialect.name)
    text = (query or "").strip()

    with eng.connect() as c:
        rows = c.execute(
            sa.select(*_ROW)
            .select_from(_VIEW)
            .where(*where)
            .order_by(E.c.updated_at.desc(), E.c.id)
            .limit(cap + 1)
        ).all()
        truncated = len(rows) > cap
        rows = rows[:cap]

        visible_ids = [r.id for r in rows]
        visible_set = set(visible_ids)
        matched_ids: list[str] = []
        if text and visible_ids:
            hits = store._keyword_recall(c, where, text, min(cap, 200))
            matched_ids = [r.id for r in hits if r.id in visible_set]

        raw_links = (
            c.execute(
                sa.select(L)
                .where(L.c.source_id.in_(visible_ids), L.c.target_id.in_(visible_ids))
                .order_by(L.c.created_at, L.c.link_id)
                .limit(cap * _EDGE_FACTOR)
            ).all()
            if visible_ids
            else []
        )

    memory_nodes: list[dict[str, Any]] = []
    mem_degree: dict[str, int] = dict.fromkeys(visible_ids, 0)
    memory_links: list[dict[str, Any]] = []
    for edge in raw_links:
        if edge.source_id not in visible_set or edge.target_id not in visible_set:
            continue
        mem_degree[edge.source_id] = mem_degree.get(edge.source_id, 0) + 1
        mem_degree[edge.target_id] = mem_degree.get(edge.target_id, 0) + 1
        memory_links.append({**_link(edge), "edge_type": "memory"})

    for r in rows:
        body = None if r.purged_at else r.body
        row_tags = list(r.tags or [])
        concepts = kg.extract_concepts(body, row_tags, max_concepts=10)
        node: dict[str, Any] = {
            "id": r.id,
            "node_type": "memory",
            "label": kg.short_label(body),
            "body": body[:OVERVIEW_BODY_CHARS] if isinstance(body, str) and len(body) > OVERVIEW_BODY_CHARS else body,
            "scope": r.scope,
            "kind": r.kind,
            "status": r.status,
            "tags": row_tags,
            "concepts": concepts,
            "task_id": r.task_id,
            "importance": float(r.importance),
            "support": int(r.support),
            "memory_degree": mem_degree.get(r.id, 0),
            "degree": mem_degree.get(r.id, 0),
            "provenance": {
                "origin": r.origin,
                "agent": r.by_agent,
                "person": r.by_user,
                "connection": r.connection,
                "task_id": r.task_id,
                "session_id": r.session_id,
                "run_id": r.run_id,
            },
            "created_at": _iso(r.created_at),
            "updated_at": _iso(r.updated_at),
        }
        if isinstance(body, str) and len(body) > OVERVIEW_BODY_CHARS:
            node["body_truncated"] = True
        for key in ("owner_agent_id", "workspace_id", "org_id"):
            if getattr(r, key):
                node[key] = getattr(r, key)
        memory_nodes.append(node)

    concept_nodes: list[dict[str, Any]] = []
    concept_links: list[dict[str, Any]] = []
    if include_concepts:
        concept_nodes, concept_links = kg.build_concept_hubs(memory_nodes)
        by_id = {n["id"]: n for n in memory_nodes}
        for cl in concept_links:
            src = by_id.get(cl["source"])
            if src is not None:
                src["degree"] += 1

    orphans = sum(1 for n in memory_nodes if n["degree"] == 0)
    # 클라이언트 응답 크기 절약: concepts 는 짧은 라벨 목록으로 정돈
    for n in memory_nodes:
        n["concepts"] = [c["label"] for c in n["concepts"]]

    return {
        "nodes": [*memory_nodes, *concept_nodes],
        "links": [*memory_links, *concept_links],
        "matched_ids": matched_ids,
        "stats": {
            "memories": len(memory_nodes),
            "concepts": len(concept_nodes),
            "memory_links": len(memory_links),
            "concept_links": len(concept_links),
            "orphans": orphans,
            "truncated": truncated,
        },
    }

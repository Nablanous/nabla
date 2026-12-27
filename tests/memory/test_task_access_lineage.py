"""Task 공유 컨텍스트의 계보 조회표(`task_access.Lineage`) — 같은 판정, 닫는 쪽, 일의 양.

위임 Task 의 권한은 디스크의 Task 문서 계보(`parent_task`)에서 판정마다 다시 잰다. 그 계산은 root 를 물을 때마다 사슬을 처음부터 걷고 root 마다 모든 문서의
사슬을 다시 걸어서, 읽을 수 있는 과제를 모으는 판정이 문서 수의 제곱으로 자랐다. 지금은 문서 한 벌에서 조회표를 한 번 짓는다. **규칙은 그대로다.**
이 파일이 그것을 세 가지로 잠근다.

1. **같은 판정** — 고치기 전의 계산을 이 파일에 그대로 옮겨 두고(`_old_*`), 지어낸 Task 숲과 호출자 스물몇에 대해 root · 권한 요약 · 판정 · 읽을 수 있는 과제
   집합이 한 칸도 다르지 않은지 견준다. 숲에는 끊긴 사슬 · 도는 사슬 · 틀린 부모 · 어긋난 소유 구역 · 철회된 연결 · 끝난 run 이 섞여 있다.
2. **닫는 쪽** — 경계마다 기대값을 손으로 적는다: 없는 부모, 자기 자신, 순환, `CHAIN_MAX`, 빈 글 · 0 같은 틀린 부모, 구역 불일치, 철회된 연결, 끝난 run,
   읽기 전용, 관리 책임 이전, 다른 계보.
3. **일의 양** — 사슬 걷기(문서의 `parent_task` 를 읽는 횟수)와 연결 문서를 읽는 횟수가 문서 수에 비례한다. 벽시계를 재지 않는다.

기억 DB 는 쓰지 않는다 — 조회(검색 · 그래프)까지 잇는 시험은 `test_db_memory_task_lineage.py` 에 있다.
"""
from __future__ import annotations

import json
import random
import re
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from backend import db, tasks
from backend.memory import policy, task_access
from backend.memory.models import Caller
from backend.memory.task_access import TaskAccessDecision, TaskPermissions


def tid(n: int) -> str:
    return "task_" + format(n, "032x")


def _agent(ref: Optional[str] = None, **kw: Any) -> Caller:
    base = {"kind": "agent", "agent_id": ref.split(":", 1)[1] if ref else "anon", "owner_agent_id": ref, "session_id": "sess"}
    return Caller(**{**base, **kw})


def _task(task_id: str, **kw: Any) -> dict[str, Any]:
    return {"id": task_id, "status": "running", **kw}


AGENTS = ("personal:alpha", "personal:beta", "roster:codex", "roster:helper", "roster:claude")
HUMAN = Caller()
MEMBER = Caller(kind="member", owner_id="usr_" + "a" * 32, access_role="editor")
ALPHA, BETA, CODEX = _agent("personal:alpha"), _agent("personal:beta"), _agent("roster:codex")
CLOSED = TaskAccessDecision(can_read=False, can_write=False)
A, B, C, D, E_, F = (tid(n) for n in range(1, 7))

CONNECTIONS = {"conn-a": {}, "conn-b": {}, "conn-gone": {"revoked_at": "2026-10-01T00:00:00Z"}, "conn-acme": {"tenant": "acme"},
               "conn-bad": {"tenant": "Not A Tenant"}}


def _via(connection: str, **kw: Any) -> Caller:
    return _agent(None, agent_id="ext", connection=connection, session_id="mcp", **kw)


@pytest.fixture(autouse=True)
def connections(monkeypatch):
    """연결 문서 — 디스크 대신 이 표에서 읽는다(없는 id 는 없는 연결). 읽은 id 를 순서대로 적어 둔다."""
    table = {cid: {"id": cid, "kind": "local", **doc} for cid, doc in CONNECTIONS.items()}
    reads: list[Any] = []

    def get_connection(conn_id: Any) -> Optional[dict[str, Any]]:
        reads.append(conn_id)
        return table.get(conn_id) if isinstance(conn_id, str) else None

    monkeypatch.setattr(tasks, "get_connection", get_connection)
    return SimpleNamespace(table=table, reads=reads)


# ── 고치기 전의 계산 — 그대로 옮겨 둔 기준이다. 제품 코드가 바뀌어도 여기는 고치지 않는다 ────────────
def _old_root_in_map(task_id, docs):
    if task_id not in docs:
        return None
    cur = task_id
    seen = {cur}
    for _ in range(task_access.CHAIN_MAX):
        parent = docs[cur].get("parent_task")
        if parent is None:
            return cur
        if not task_access.is_delegated_task(parent) or parent in seen or parent not in docs:
            return None
        seen.add(parent)
        cur = parent
    return None


def _old_task_permissions(task_id, docs):
    if not task_access.is_delegated_task(task_id):
        return None
    root_id = _old_root_in_map(task_id, docs)
    if root_id is None:
        return None
    lineage = [doc for tid_, doc in docs.items() if _old_root_in_map(tid_, docs) == root_id]
    root_doc = docs[root_id]
    owner_id, tenant_invalid = task_access.task_owner_id(root_doc)
    for doc in lineage:
        if doc is root_doc:
            continue
        doc_owner, doc_invalid = task_access.task_owner_id(doc)
        if doc_invalid or doc_owner != owner_id:
            tenant_invalid = True
            break
    manager = task_access.extract_agent_ref(root_doc.get("manager"), default_kind="personal")
    executors, active_run_ids, inactive_run_ids = task_access._active_executors(lineage)
    explicit_read, explicit_write = task_access._parse_participants(root_doc)
    requesters = frozenset(
        str(d["connection"]) for d in lineage if isinstance(d.get("connection"), str) and d.get("connection")
    )
    return TaskPermissions(
        root_id=root_id,
        lineage_ids=frozenset(str(d["id"]) for d in lineage if d.get("id")),
        manager=manager,
        executors=executors,
        explicit_read=explicit_read,
        explicit_write=explicit_write,
        requester_connections=requesters,
        active_run_ids=active_run_ids,
        inactive_run_ids=inactive_run_ids,
        active_engine_tasks=frozenset(binding for doc in lineage if (binding := task_access._active_engine_executor(doc)) is not None),
        owner_id=owner_id,
        tenant_invalid=tenant_invalid,
    )


def _old_evaluate(task_id, caller, docs):
    if not task_access.is_delegated_task(task_id):
        return TaskAccessDecision(can_read=False, can_write=False)
    perms = _old_task_permissions(task_id, docs)
    if perms is None or perms.tenant_invalid:
        return TaskAccessDecision(can_read=False, can_write=False)
    if caller.is_owner:
        return TaskAccessDecision(can_read=True, can_write=not caller.read_only, role="owner", root_id=perms.root_id)
    if not caller.is_agent:
        return TaskAccessDecision(can_read=False, can_write=False, root_id=perms.root_id)
    if caller.owner_id != perms.owner_id:
        return TaskAccessDecision(can_read=False, can_write=False, root_id=perms.root_id)
    if caller.run_id and caller.run_id in perms.inactive_run_ids:
        return TaskAccessDecision(can_read=False, can_write=False, root_id=perms.root_id)

    agent_ref = caller.canonical_agent_id
    can_write_flag = not caller.read_only
    if caller.engine_task_id and caller.agent_id and (caller.engine_task_id, caller.agent_id) in perms.active_engine_tasks:
        return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="executor", root_id=perms.root_id)
    if agent_ref:
        if perms.manager and agent_ref == perms.manager:
            return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="manager", root_id=perms.root_id)
        if agent_ref in perms.executors:
            return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="executor", root_id=perms.root_id)
        if agent_ref in perms.explicit_write:
            return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="participant", root_id=perms.root_id)
        if agent_ref in perms.explicit_read:
            return TaskAccessDecision(can_read=True, can_write=False, role="participant", root_id=perms.root_id)

    if caller.run_id and caller.run_id in perms.active_run_ids:
        return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="executor", root_id=perms.root_id)

    if (caller.connection and not (caller.session_id or "").startswith("engine:")
            and caller.connection in perms.requester_connections and not task_access._connection_revoked(caller.connection)):
        if perms.manager is None:
            return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="requester", root_id=perms.root_id)
        return TaskAccessDecision(can_read=True, can_write=False, role="requester", root_id=perms.root_id)

    return TaskAccessDecision(can_read=False, can_write=False, root_id=perms.root_id)


def _old_authorized(caller, docs):
    if not caller.is_agent:
        return frozenset()
    if not docs:
        return frozenset()
    roots = {rid for tid_ in docs if (rid := _old_root_in_map(tid_, docs)) is not None}
    allowed: set[str] = set()
    for root_id in roots:
        decision = _old_evaluate(root_id, caller, docs)
        if decision.can_read:
            perms = _old_task_permissions(root_id, docs)
            if perms is not None:
                allowed.update(perms.lineage_ids)
            else:
                allowed.add(root_id)
    return frozenset(allowed)


# ── 지어낸 숲 ──────────────────────────────────────────────────────
_BAD_PARENTS = ("", 0, False, "task_short", "run:abc", 7, ["x"], {"id": "x"}, "TASK_" + "0" * 32, " " + tid(0))
CALLERS = (
    HUMAN, Caller(read_only=True), MEMBER,
    *(_agent(ref) for ref in AGENTS), _agent("personal:alpha", read_only=True),
    *(_agent(None, agent_id="claude", run_id=f"r{n}") for n in (0, 3, 7)), _agent("personal:alpha", run_id="r3"),
    *(_via(c) for c in ("conn-a", "conn-b", "conn-gone", "conn-acme", "conn-none")),
    _agent(None, agent_id="ext", connection="conn-a", session_id="engine:thread-1"),
    _via("conn-acme", owner_id="tenant:acme"), _agent("personal:alpha", owner_id="tenant:acme"),
    _agent(None, agent_id="codex", engine_task_id=tid(0), session_id="engine:t"), _agent(None, agent_id="nobody"),
)


def _forest(seed: int, size: int) -> dict[str, dict[str, Any]]:
    """Task 문서 `size` 개 — 부모는 없거나, 아무 문서이거나(사슬도 순환도 생긴다), 없는 문서이거나, 틀린 값이다. 나머지 칸도 맞는 꼴과 틀린 꼴을 섞는다."""
    rng = random.Random(seed)
    ids = [tid(i) for i in range(size)]
    docs: dict[str, dict[str, Any]] = {}
    for i, mine in enumerate(ids):
        doc = _task(mine, status=rng.choice(("running", "running", "waiting", "requested", "completed", "failed", "stopped", "rejected", "withdrawn")))
        roll = rng.random()
        if roll < 0.25:
            pass                                             # 칸이 없다 — root
        elif roll < 0.35:
            doc["parent_task"] = None
        elif roll < 0.80:
            doc["parent_task"] = rng.choice(ids)
        elif roll < 0.88:
            doc["parent_task"] = tid(10_000 + i)
        else:
            doc["parent_task"] = rng.choice(_BAD_PARENTS)
        if rng.random() < 0.55:
            doc["manager"] = rng.choice(("personal:alpha", "personal:beta", {"kind": "personal_agent", "id": "beta"},
                                         {"kind": "agent", "id": "codex"}, "alpha", {"ref": "roster:helper"}, None, 5))
        if rng.random() < 0.35:
            doc["executor"] = rng.choice((*AGENTS, {"agent_id": "codex"}, "helper"))
        if rng.random() < 0.25:
            doc["assignee"] = rng.choice(AGENTS)
        if rng.random() < 0.25:
            doc["target"] = {"agent_id": rng.choice(("codex", "claude", "helper"))}
        if rng.random() < 0.3:
            doc["participants"] = [rng.choice(("personal:alpha", "roster:helper", {"ref": "personal:beta", "access": "read"},
                                               {"ref": "roster:claude", "access": "write"}, {"ref": "roster:codex", "revoked": True},
                                               {"ref": "personal:alpha", "read_only": True},
                                               {"agent_id": "helper", "access": "read", "revoked_at": "2026-10-01"}, 7))
                                   for _ in range(rng.randint(0, 3))]
        if rng.random() < 0.5:
            doc["connection"] = rng.choice(("conn-a", "conn-a", "conn-b", "conn-gone", "conn-acme", "conn-bad", "conn-none", 5))
        if rng.random() < 0.12:
            doc["owner_id"] = rng.choice(("tenant:acme", "", 5, None, "tenant:other"))
        if rng.random() < 0.12:
            doc["tenant"] = rng.choice(("acme", "Not A Tenant", None, "other"))
        if rng.random() < 0.5:
            doc["runs"] = [rng.choice(({"run_id": f"r{rng.randint(0, 9)}"}, {"run_id": f"r{rng.randint(0, 9)}", "status": "completed"},
                                       {"run_id": f"r{rng.randint(0, 9)}", "stop_requested_at": "2026-10-01T00:00:00Z"},
                                       {"run_id": f"r{rng.randint(0, 9)}", "executor": "codex"}, {"agent_id": "claude"}, "junk"))
                           for _ in range(rng.randint(0, 3))]
        if rng.random() < 0.1:
            doc["handed_off_to"] = tid(1)
        if rng.random() < 0.15:
            doc["runner"] = rng.choice(({"kind": "engine", "target": {"agent_id": "codex"}}, {"kind": "engine", "instance_id": "i1"},
                                        {"kind": "local"}, "junk"))
        docs[mine] = doc
    return docs


SEEDS = range(36)


def _size(seed: int) -> int:
    return 1 + (seed * 11) % 48


# ── 1. 같은 판정 ───────────────────────────────────────────────────
@pytest.mark.parametrize("seed", SEEDS)
def test_every_answer_is_the_one_the_old_walk_gave(seed):
    docs = _forest(seed, _size(seed))
    table = task_access.Lineage(docs)                        # 판정 여럿이 표 하나를 함께 쓴다
    for task_id in (*docs, tid(99_999), "run:r1", "task_short"):
        root = _old_root_in_map(task_id, docs)
        assert table.root_of(task_id) == root
        assert task_access._root_in_map(task_id, docs) == root
        assert task_access.root_task_id(task_id, _all=docs) == (root if task_access.is_delegated_task(task_id) else None)
        perms = _old_task_permissions(task_id, docs)
        assert task_access.task_permissions(task_id, _all=docs) == perms
        assert table.permissions(task_id) == perms
        for caller in CALLERS:
            want = _old_evaluate(task_id, caller, docs)
            assert task_access.evaluate_task_access(task_id, caller, _all=docs) == want, (task_id, caller)
            assert table.evaluate(task_id, caller) == want, (task_id, caller)
    for caller in CALLERS:
        want_ids = _old_authorized(caller, docs)
        assert task_access.authorized_read_task_ids(caller, _all=docs) == want_ids, caller
        assert table.readable_ids(caller) == want_ids, caller


def test_the_sample_is_not_one_sided():
    """견주는 숲이 한쪽으로 쏠리지 않았다 — 모든 역할이 열리는 경우와 사슬이 끊긴 · 구역이 어긋난 경우가 함께 들어 있다."""
    roles: set[Optional[str]] = set()
    rootless = mixed = read_only = sound = 0
    for seed in SEEDS:
        docs = _forest(seed, _size(seed))
        for task_id in docs:
            perms = _old_task_permissions(task_id, docs)
            rootless += perms is None
            mixed += perms is not None and perms.tenant_invalid
            sound += perms is not None and not perms.tenant_invalid and len(perms.lineage_ids) > 1
            for caller in CALLERS:
                decision = _old_evaluate(task_id, caller, docs)
                if decision.can_read:
                    roles.add(decision.role)
                    read_only += not decision.can_write
    assert roles == {"owner", "manager", "executor", "participant", "requester"}
    assert min(rootless, mixed, read_only, sound) >= 20, (rootless, mixed, read_only, sound)


@pytest.mark.parametrize("seed", [3, 17, 29])
def test_the_order_of_questions_does_not_change_an_answer(seed):
    docs = _forest(seed, 48)
    want = {task_id: _old_root_in_map(task_id, docs) for task_id in docs}
    rng = random.Random(seed)
    for _ in range(8):
        order = list(docs)
        rng.shuffle(order)
        table = task_access.Lineage(docs)
        assert {task_id: table.root_of(task_id) for task_id in order} == want
        assert {root: frozenset(d["id"] for d in members) for root, members in table.members().items()} == {
            root: frozenset(t for t, r in want.items() if r == root) for root in set(want.values()) - {None}}


# ── 2. 닫는 쪽 ─────────────────────────────────────────────────────
def _chain(hops: int, **root: Any) -> dict[str, dict[str, Any]]:
    """root(`tid(0)`)에서 한 줄로 `hops` 걸음 내려가는 계보."""
    docs = {tid(0): _task(tid(0), **root)}
    for n in range(1, hops + 1):
        docs[tid(n)] = _task(tid(n), parent_task=tid(n - 1))
    return docs


@pytest.mark.parametrize("hops", [1, 48, 49, 50, 51, 120])
def test_the_chain_limit_is_where_it_was(hops):
    """root 까지 `CHAIN_MAX - 1` 걸음 안의 Task 만 그 계보다 — 그보다 깊은 Task 는 사슬이 멀쩡해도 root 가 없고 누구에게도 닫힌다."""
    assert task_access.CHAIN_MAX == 50
    reach = task_access.CHAIN_MAX - 1
    docs = _chain(hops, manager="personal:alpha")
    table = task_access.Lineage(docs)
    for n in range(hops + 1):
        expected = tid(0) if n <= reach else None
        assert _old_root_in_map(tid(n), docs) == expected
        assert table.root_of(tid(n)) == expected
        decision = task_access.evaluate_task_access(tid(n), ALPHA, _all=docs)
        assert decision == (TaskAccessDecision(True, True, role="manager", root_id=tid(0)) if n <= reach else CLOSED)
        assert task_access.evaluate_task_access(tid(n), HUMAN, _all=docs).can_read is (n <= reach)      # 사람 주인에게도 같다
    inside = frozenset(tid(n) for n in range(min(hops, reach) + 1))
    assert task_access.authorized_read_task_ids(ALPHA, _all=docs) == inside
    assert task_access.task_permissions(tid(0), _all=docs).lineage_ids == inside
    for order in (range(hops, -1, -1), range(hops + 1)):     # 맨 아래부터 물어도, 위에서부터 물어도
        fresh = task_access.Lineage(docs)
        assert [fresh.root_of(tid(n)) for n in order] == [tid(0) if n <= reach else None for n in order]


_OWNED = {"manager": "personal:alpha", "connection": "conn-a", "executor": "roster:codex", "runs": [{"run_id": "r1"}]}
BROKEN = {
    "a missing parent": {A: _task(A, parent_task=tid(404), **_OWNED)},
    "its own parent": {A: _task(A, parent_task=A, **_OWNED)},
    "a loop of two": {A: _task(A, parent_task=B, **_OWNED), B: _task(B, parent_task=A, **_OWNED)},
    "a loop of three": {A: _task(A, parent_task=B, **_OWNED), B: _task(B, parent_task=C, **_OWNED), C: _task(C, parent_task=A, **_OWNED)},
    "a tail into a loop": {A: _task(A, parent_task=B, **_OWNED), B: _task(B, parent_task=C), C: _task(C, parent_task=B)},
    "a broken grandparent": {A: _task(A, parent_task=B, **_OWNED), B: _task(B, parent_task=tid(404), **_OWNED)},
    "an empty parent": {A: _task(A, parent_task="", **_OWNED)},
    "a zero parent": {A: _task(A, parent_task=0, **_OWNED)},
    "a false parent": {A: _task(A, parent_task=False, **_OWNED)},
    "a run key as parent": {A: _task(A, parent_task="run:r1", **_OWNED)},
    "a list as parent": {A: _task(A, parent_task=[B], **_OWNED), B: _task(B, **_OWNED)},
    "an object as parent": {A: _task(A, parent_task={"id": B}, **_OWNED), B: _task(B, **_OWNED)},
    "a parent in the wrong case": {A: _task(A, parent_task=B.upper(), **_OWNED), B: _task(B, **_OWNED)},
    "a parent with a space": {A: _task(A, parent_task=B + " ", **_OWNED), B: _task(B, **_OWNED)},
}


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_a_task_without_a_sound_chain_is_closed_to_everyone(name):
    """끊긴 · 도는 · 틀린 사슬의 Task 는 문서가 누구를 관리자 · 실행자 · 요청자로 적었든 열리지 않는다 — 사람 주인에게도."""
    docs = BROKEN[name]
    callers = (HUMAN, ALPHA, CODEX, _via("conn-a"), _agent(None, agent_id="claude", run_id="r1"))
    for task_id in (A, *(t for t in docs if docs[t].get("parent_task") is not None)):
        assert task_access.root_task_id(task_id, _all=docs) is None
        assert task_access.task_permissions(task_id, _all=docs) is None
        for caller in callers:
            assert task_access.evaluate_task_access(task_id, caller, _all=docs) == CLOSED, (task_id, caller)
    sound = frozenset(t for t in docs if docs[t].get("parent_task") is None)     # 틀린 부모를 가리킨 쪽만 닫힌다 — 가리킨 대상은 멀쩡하다
    for caller in callers[1:]:
        assert task_access.authorized_read_task_ids(caller, _all=docs) == sound
    assert A not in sound


def test_a_broken_task_neither_joins_nor_spoils_the_lineage_it_points_at():
    docs = {
        A: _task(A, manager="personal:alpha"), B: _task(B, parent_task=A), C: _task(C, parent_task=B),
        D: _task(D, parent_task=tid(404), manager="personal:alpha"),        # 없는 부모
        E_: _task(E_, parent_task=D, manager="personal:alpha"),              # 끊긴 Task 의 자식
        F: _task(F, parent_task=F, manager="personal:alpha"),                # 자기 자신
    }
    assert task_access.authorized_read_task_ids(ALPHA, _all=docs) == {A, B, C}
    assert task_access.task_permissions(C, _all=docs).lineage_ids == {A, B, C}
    for task_id in (D, E_, F):
        assert task_access.evaluate_task_access(task_id, ALPHA, _all=docs) == CLOSED
        assert task_access.evaluate_task_access(task_id, HUMAN, _all=docs) == CLOSED
    assert task_access.evaluate_task_access(C, ALPHA, _all=docs) == TaskAccessDecision(True, True, role="manager", root_id=A)


def test_one_lineage_never_opens_another():
    docs = {
        A: _task(A, manager="personal:alpha"), B: _task(B, parent_task=A), C: _task(C, parent_task=B),
        D: _task(D, manager="personal:beta"), E_: _task(E_, parent_task=D),
        F: _task(F, executor="roster:codex"),
    }
    mine = {ALPHA: {A, B, C}, BETA: {D, E_}, CODEX: {F}, _agent("roster:helper"): set()}
    for caller, own in mine.items():
        assert task_access.authorized_read_task_ids(caller, _all=docs) == own
        for task_id in docs:
            decision = task_access.evaluate_task_access(task_id, caller, _all=docs)
            assert (decision.can_read, decision.can_write) == ((True, True) if task_id in own else (False, False)), (caller, task_id)
    assert task_access.task_permissions(C, _all=docs).root_id == A and task_access.task_permissions(E_, _all=docs).root_id == D
    assert task_access.authorized_read_task_ids(HUMAN, _all=docs) == frozenset()       # 사람은 이 집합을 쓰지 않는다(과제 범위 전체를 읽는다)
    assert task_access.authorized_read_task_ids(MEMBER, _all=docs) == frozenset()
    assert task_access.evaluate_task_access(A, MEMBER, _all=docs) == TaskAccessDecision(False, False, root_id=A)


def test_a_lineage_that_mixes_owner_zones_is_closed_to_everyone():
    """D550 — 계보 안에 다른 소유 구역의 Task 가 하나라도 있으면 그 계보 전체가 닫힌다. 사람 주인에게도."""
    docs = {A: _task(A, connection="conn-acme", manager="personal:alpha"), B: _task(B, parent_task=A, connection="conn-a")}
    perms = task_access.task_permissions(A, _all=docs)
    assert perms.tenant_invalid is True and perms.owner_id == "tenant:acme" and perms.lineage_ids == {A, B}
    for caller in (HUMAN, ALPHA, _agent("personal:alpha", owner_id="tenant:acme"), _via("conn-acme", owner_id="tenant:acme"), _via("conn-a")):
        for task_id in (A, B):
            assert task_access.evaluate_task_access(task_id, caller, _all=docs) == CLOSED
        assert task_access.authorized_read_task_ids(caller, _all=docs) == frozenset()
    for bad in ({"connection": "conn-none"}, {"connection": "conn-bad"}, {"owner_id": ""}, {"owner_id": 5}, {"tenant": "Not A Tenant"},
                {"connection": "conn-a", "owner_id": "tenant:acme"}, {"connection": "conn-acme", "tenant": "other"}):
        lone = {A: _task(A, manager="personal:alpha", **bad)}
        assert task_access.task_permissions(A, _all=lone).tenant_invalid is True, bad
        assert task_access.evaluate_task_access(A, HUMAN, _all=lone) == CLOSED, bad
        assert task_access.authorized_read_task_ids(ALPHA, _all=lone) == frozenset(), bad


def test_a_caller_from_another_owner_zone_reads_nothing():
    docs = {A: _task(A, connection="conn-acme", manager="personal:alpha"), B: _task(B, manager="personal:alpha")}
    local, acme = ALPHA, _agent("personal:alpha", owner_id="tenant:acme")
    assert task_access.evaluate_task_access(A, local, _all=docs) == TaskAccessDecision(False, False, root_id=A)
    assert task_access.evaluate_task_access(A, acme, _all=docs) == TaskAccessDecision(True, True, role="manager", root_id=A)
    assert task_access.evaluate_task_access(B, acme, _all=docs) == TaskAccessDecision(False, False, root_id=B)
    assert task_access.authorized_read_task_ids(local, _all=docs) == {B}
    assert task_access.authorized_read_task_ids(acme, _all=docs) == {A}


def test_a_revoked_or_unknown_connection_has_no_requester_view():
    docs = {A: _task(A, connection="conn-gone"), B: _task(B, connection="conn-a"), C: _task(C, connection="conn-a", manager="personal:beta")}
    gone, live = _via("conn-gone"), _via("conn-a")
    assert task_access.evaluate_task_access(A, gone, _all=docs) == TaskAccessDecision(False, False, root_id=A)
    assert task_access.evaluate_task_access(B, live, _all=docs) == TaskAccessDecision(True, True, role="requester", root_id=B)
    assert task_access.evaluate_task_access(C, live, _all=docs) == TaskAccessDecision(True, False, role="requester", root_id=C)   # 다른 관리자가 서면 읽기만
    assert task_access.evaluate_task_access(B, _via("conn-a", read_only=True), _all=docs) == TaskAccessDecision(True, False, role="requester", root_id=B)
    engine = _agent(None, agent_id="ext", connection="conn-a", session_id="engine:thread-1")
    assert task_access.evaluate_task_access(B, engine, _all=docs) == TaskAccessDecision(False, False, root_id=B)   # 엔진 연결은 요청자 길로 열리지 않는다
    assert task_access.evaluate_task_access(B, _via("conn-b"), _all=docs) == TaskAccessDecision(False, False, root_id=B)
    assert task_access.authorized_read_task_ids(gone, _all=docs) == frozenset()
    assert task_access.authorized_read_task_ids(live, _all=docs) == {B, C}


def test_the_connection_is_looked_up_again_for_every_decision(connections):
    """철회는 기억해 두지 않는다 — 같은 조회표를 든 채로 연결이 철회되면 바로 다음 판정부터 닫힌다."""
    docs = {tid(n): _task(tid(n), connection="conn-a") for n in range(6)}
    live = _via("conn-a")
    table = task_access.Lineage(docs)
    assert table.readable_ids(live) == frozenset(docs) and table.evaluate(tid(0), live).can_read is True
    connections.table["conn-a"]["revoked_at"] = "2026-10-02T00:00:00Z"
    assert table.evaluate(tid(0), live) == TaskAccessDecision(False, False, root_id=tid(0))
    assert table.readable_ids(live) == frozenset()
    assert task_access.authorized_read_task_ids(live, _all=docs) == frozenset()


def test_a_finished_or_stopped_run_keeps_no_access():
    docs = {A: _task(A, manager="personal:alpha", runs=[{"run_id": "r1", "status": "completed"}, {"run_id": "r2"}]),
            B: _task(B, parent_task=A, runs=[{"run_id": "r3", "stop_requested_at": "2026-10-01T00:00:00Z"}]),
            C: _task(C, parent_task=A, status="completed", runs=[{"run_id": "r4"}])}
    run = lambda rid, ref=None: _agent(ref, agent_id="claude", run_id=rid)   # noqa: E731
    assert task_access.evaluate_task_access(A, run("r2"), _all=docs) == TaskAccessDecision(True, True, role="executor", root_id=A)
    assert task_access.evaluate_task_access(B, run("r2"), _all=docs) == TaskAccessDecision(True, True, role="executor", root_id=A)   # 같은 계보
    for ended in ("r1", "r3", "r4"):
        assert task_access.evaluate_task_access(A, run(ended), _all=docs) == TaskAccessDecision(False, False, root_id=A), ended
        # 끝난 run 은 그 에이전트가 관리자여도 닫힌다 — 관리자 판정보다 먼저다
        assert task_access.evaluate_task_access(A, run(ended, "personal:alpha"), _all=docs) == TaskAccessDecision(False, False, root_id=A), ended
    assert task_access.evaluate_task_access(A, run("r9"), _all=docs) == TaskAccessDecision(False, False, root_id=A)
    assert task_access.evaluate_task_access(A, run("r2", "personal:alpha"), _all=docs).role == "manager"


def test_read_only_stays_read_only():
    docs = {A: _task(A, manager="personal:alpha", participants=[{"ref": "personal:observer", "access": "read"}, {"ref": "roster:helper", "access": "write"},
                                                               {"ref": "roster:left", "revoked": True}, "roster:plain"])}
    want = {
        _agent("personal:observer"): TaskAccessDecision(True, False, role="participant", root_id=A),
        _agent("roster:helper"): TaskAccessDecision(True, True, role="participant", root_id=A),
        _agent("roster:plain"): TaskAccessDecision(True, True, role="participant", root_id=A),
        _agent("roster:left"): TaskAccessDecision(False, False, root_id=A),
        _agent("roster:helper", read_only=True): TaskAccessDecision(True, False, role="participant", root_id=A),
        _agent("personal:alpha", read_only=True): TaskAccessDecision(True, False, role="manager", root_id=A),
        Caller(read_only=True): TaskAccessDecision(True, False, role="owner", root_id=A),
        HUMAN: TaskAccessDecision(True, True, role="owner", root_id=A),
        MEMBER: TaskAccessDecision(False, False, root_id=A),
    }
    table = task_access.Lineage(docs)
    for caller, decision in want.items():
        assert task_access.evaluate_task_access(A, caller, _all=docs) == decision, caller
        assert table.evaluate(A, caller) == decision, caller


def test_a_transfer_of_management_takes_effect_on_the_next_decision():
    docs = {A: _task(A, manager="personal:alpha"), B: _task(B, parent_task=A)}
    assert task_access.authorized_read_task_ids(ALPHA, _all=docs) == {A, B}
    assert task_access.authorized_read_task_ids(BETA, _all=docs) == frozenset()
    docs[A]["manager"] = "personal:beta"
    assert task_access.authorized_read_task_ids(ALPHA, _all=docs) == frozenset()
    assert task_access.authorized_read_task_ids(BETA, _all=docs) == {A, B}
    assert task_access.evaluate_task_access(B, ALPHA, _all=docs) == TaskAccessDecision(False, False, root_id=A)
    docs[B]["parent_task"] = tid(404)                                   # 자식이 계보에서 떨어져 나갔다
    assert task_access.authorized_read_task_ids(BETA, _all=docs) == {A}
    assert task_access.evaluate_task_access(B, BETA, _all=docs) == CLOSED


def test_ids_that_are_not_delegated_tasks_never_open():
    docs = {"run:r1": _task("run:r1", manager="personal:alpha"), "task_short": _task("task_short", manager="personal:alpha"),
            A: _task(A, manager="personal:alpha")}
    table = task_access.Lineage(docs)
    for bad in ("run:r1", "task_short", None, 5, "", A.upper()):
        assert task_access.task_permissions(bad, _all=docs) is None and table.permissions(bad) is None
        assert task_access.root_task_id(bad, _all=docs) is None
        for caller in (HUMAN, ALPHA):
            assert task_access.evaluate_task_access(bad, caller, _all=docs) == CLOSED
            assert table.evaluate(bad, caller) == CLOSED
    assert task_access.authorized_read_task_ids(ALPHA, _all=docs) == {A}
    assert task_access.authorized_read_task_ids(ALPHA, _all={}) == frozenset()


# ── 3. 일의 양 ─────────────────────────────────────────────────────
class _Counted(dict):
    """`parent_task` 를 읽을 때마다 세는 Task 문서 — 사슬 걷기의 한 걸음이 이 읽기 하나다."""
    walked = [0]

    def get(self, key, default=None):
        if key == "parent_task":
            _Counted.walked[0] += 1
        return super().get(key, default)


def _walks(fn) -> int:
    _Counted.walked[0] = 0
    fn()
    return _Counted.walked[0]


def _families(roots: int, children: int) -> dict[str, dict[str, Any]]:
    """root 마다 자식 `children` 개가 한 줄로 달린 숲 — root 의 관리자는 alpha, 요청한 연결은 conn-a."""
    docs: dict[str, dict[str, Any]] = {}
    for r in range(roots):
        base = r * (children + 1)
        docs[tid(base)] = _Counted(_task(tid(base), manager="personal:alpha", connection="conn-a"))
        for k in range(1, children + 1):
            docs[tid(base + k)] = _Counted(_task(tid(base + k), parent_task=tid(base + k - 1)))
    return docs


@pytest.mark.parametrize("roots, children", [(40, 0), (160, 0), (40, 3), (10, 30)])
def test_collecting_the_readable_tasks_walks_each_task_once(roots, children):
    """예전에는 root 마다 모든 문서의 사슬을 두 번씩 다시 걸었다 — root 160개면 5만 걸음이다. 지금은 문서마다 한 걸음이다."""
    docs = _families(roots, children)
    assert _walks(lambda: task_access.authorized_read_task_ids(ALPHA, _all=docs)) == len(docs)
    assert task_access.authorized_read_task_ids(ALPHA, _all=docs) == frozenset(docs)
    assert task_access.authorized_read_task_ids(BETA, _all=docs) == frozenset()
    assert _walks(lambda: task_access.authorized_read_task_ids(BETA, _all=docs)) == len(docs)     # 아무것도 못 읽는 호출자도 같은 일이다


def test_the_walk_grows_with_the_tasks_not_with_their_square():
    small = _walks(lambda: task_access.authorized_read_task_ids(ALPHA, _all=_families(50, 1)))
    large = _walks(lambda: task_access.authorized_read_task_ids(ALPHA, _all=_families(400, 1)))
    assert (small, large) == (100, 800)


def test_one_decision_walks_each_task_at_most_once():
    docs = _families(30, 4)
    leaf = tid(4)
    assert _walks(lambda: task_access.evaluate_task_access(leaf, ALPHA, _all=docs)) == len(docs) == 150
    assert _walks(lambda: task_access.task_permissions(leaf, _all=docs)) == len(docs)
    assert _walks(lambda: task_access.root_task_id(leaf, _all=docs)) == 5      # root 만 물으면 그 사슬만 걷는다


def test_a_shared_table_is_walked_once_however_many_decisions_use_it():
    docs = _families(30, 4)
    table = task_access.Lineage(docs)
    walked = _walks(lambda: [table.evaluate(task_id, caller) for task_id in docs for caller in (ALPHA, BETA, HUMAN)])
    assert walked == len(docs)
    assert _walks(lambda: (table.readable_ids(ALPHA), table.members(), table.permissions(tid(0)))) == 0


def test_the_owner_zone_of_a_lineage_is_read_once_for_one_collection(connections):
    """소유 구역(연결 문서)은 계보마다 한 번, 철회는 판정마다 한 번 읽는다 — 예전에는 읽을 수 있는 계보마다 권한 요약을 두 번 지어 구역을 두 번 읽었다."""
    docs = _families(20, 2)
    requester = _via("conn-a")
    connections.reads.clear()
    assert task_access.authorized_read_task_ids(requester, _all=docs) == frozenset(docs)
    assert connections.reads == ["conn-a"] * (20 * 2)


# ── 정책까지 — Task 폴더의 파일로 ────────────────────────────────────
@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "inbox-tasks"
    path.mkdir()
    monkeypatch.setattr(tasks, "tasks_dir", lambda: path)
    return path


def _save(folder, *docs: dict[str, Any]) -> None:
    for doc in docs:
        (folder / f"{doc['id']}.json").write_bytes(json.dumps(doc).encode("utf-8"))


def _row(task_id: Any, scope: str = "task", **kw: Any) -> SimpleNamespace:
    return SimpleNamespace(**{"scope": scope, "task_id": task_id, "workspace_id": None, "owner_id": None, **kw})


@pytest.fixture
def loads(monkeypatch):
    """Task 폴더를 통째로 읽은 횟수."""
    seen: list[int] = []
    real = task_access._load_all_tasks

    def counted():
        docs = real()
        seen.append(len(docs))
        return docs

    monkeypatch.setattr(task_access, "_load_all_tasks", counted)
    return seen


def _listed(clause: Any) -> set[str]:
    return set(re.findall(r"task_[0-9a-f]{32}", str(clause.compile(compile_kwargs={"literal_binds": True}))))


def test_the_search_clause_lists_exactly_the_lineages_the_caller_may_read(folder, loads):
    _save(folder, _task(A, manager="personal:alpha"), _task(B, parent_task=A), _task(C, parent_task=B),
          _task(D, manager="personal:beta"), _task(E_, parent_task=tid(404), manager="personal:alpha"))
    (folder / f"{F}.json").write_bytes(b"{not json")                     # 못 읽는 문서는 없는 Task 다
    scope = policy.policy("task")
    assert _listed(scope.read_clause(ALPHA, db.memory_entries)) == {A, B, C}
    assert _listed(scope.read_clause(BETA, db.memory_entries)) == {D}
    assert scope.read_clause(_agent("roster:helper"), db.memory_entries) is None
    assert loads == [5, 5, 5]                                            # 판정마다 폴더를 한 번 — 다시 읽는다
    # 묶인 열쇠(`Caller.task_ids`)에 위임 Task id 를 적어 와도 서버가 확인한 것만 실린다
    forged = _agent("roster:helper", task_ids=frozenset({A, "run:r1"}))
    assert _listed(scope.read_clause(forged, db.memory_entries)) == set()
    assert "run:r1" in str(scope.read_clause(forged, db.memory_entries).compile(compile_kwargs={"literal_binds": True}))


def test_the_policy_reads_the_task_folder_again_for_every_decision(folder, loads):
    _save(folder, _task(A, manager="personal:alpha"), _task(B, parent_task=A))
    scope = policy.policy("task")
    assert scope.can_read(ALPHA, _row(B)) is True and scope.can_read(BETA, _row(B)) is False
    _save(folder, _task(A, manager="personal:beta"))                     # 관리 책임이 넘어갔다
    assert scope.can_read(ALPHA, _row(B)) is False and scope.can_read(BETA, _row(B)) is True
    (folder / f"{A}.json").unlink()                                      # root 문서가 사라졌다 — 자식은 계보가 끊긴다
    assert scope.can_read(BETA, _row(B)) is False and scope.can_read(BETA, _row(A)) is False
    assert scope.can_read(HUMAN, _row(B)) is True                        # 사람 주인은 과제 범위를 그대로 읽는다
    assert len(loads) == 6                                               # 에이전트의 판정 여섯 번 — 한 번도 건너뛰지 않았다


def test_a_row_reader_answers_like_the_policy_and_reads_the_folder_once(folder, loads):
    _save(folder, _task(A, manager="personal:alpha"), _task(B, parent_task=A), _task(D, manager="personal:beta"))
    rows = [_row(A), _row(B), _row(D), _row(tid(404)), _row("run:r1"), _row("run:r9"), _row(None, scope="personal"),
            _row(B, workspace_id="ws_elsewhere"), _row(A), _row(D)]
    for caller in (ALPHA, BETA, _agent("roster:helper", task_ids=frozenset({"run:r1"})), HUMAN, MEMBER):
        each = [policy.policy(row.scope).can_read(caller, row) for row in rows]
        del loads[:]
        reader = policy.row_reader(caller)
        assert [reader(row) for row in rows] == each, caller
        assert len(loads) == (1 if caller.is_agent else 0), caller         # 에이전트만 Task 폴더를 본다 — 묶음에 한 번
    assert [policy.row_reader(ALPHA)(row) for row in rows] == [True, True, False, False, False, False, True, False, True, False]
    del loads[:]
    plain = policy.row_reader(ALPHA)
    assert [plain(row) for row in (_row("run:r1"), _row(None, scope="personal"))] == [False, True] and loads == []   # 위임 Task 가 없으면 읽지 않는다


def test_a_row_reader_is_for_one_batch_and_the_next_batch_reads_again(folder, loads):
    """판정 함수는 묶음 하나의 것이다 — 다음 묶음은 새로 만들고, 새로 만든 것은 폴더를 다시 읽어 그사이의 이전 · 철회를 본다."""
    _save(folder, _task(A, manager="personal:alpha"))
    first = policy.row_reader(ALPHA)
    assert first(_row(A)) is True and first(_row(A)) is True and len(loads) == 1
    _save(folder, _task(A, manager="personal:beta"))
    second = policy.row_reader(ALPHA)
    assert second(_row(A)) is False and len(loads) == 2
    assert policy.row_reader(BETA)(_row(A)) is True

"""위임 Task 의 기억이 낀 조회가 Task 폴더를 행마다 다시 읽지 않는다 — 두 백엔드.

에이전트가 위임 Task 의 기억을 읽을 수 있는지는 디스크의 Task 문서에서 그때그때 잰다(`task_access`). 그래프 조회는 이웃마다 그 판정을 하므로, 이웃이 Task 과제의
기억이면 이웃마다 Task 폴더 전체를 다시 읽고 계보를 다시 걸었다. 지금은 이웃 한 묶음이 폴더를 한 번 읽는다(`policy.row_reader`). 이 파일이 잠그는 것은 넷이다.

1. 폴더를 읽는 횟수가 이웃 수와 무관하다 — 시작 항목의 판정에 한 번, 이웃 묶음마다 한 번.
2. 묶음은 문서를 서로 물려 쓰지 않는다 — 두 묶음 사이에 관리 책임이 넘어가면 뒤의 묶음부터 닫힌다. 다음 요청은 말할 것도 없다.
3. 묶어서 재도 답은 행마다 잰 것과 같다 — 남의 계보 · 끊긴 계보 · 소유 구역이 어긋난 계보의 기억은 실리지 않는다.
4. 검색이 내는 것은 그 호출자가 읽을 수 있는 계보의 기억뿐이고, 검색 한 번은 폴더를 한 번 읽는다.

규칙 자체(root · 사슬 상한 · 소유 구역 · 철회 · 끝난 run)는 `test_task_access_lineage.py` 가 DB 없이 잠근다.
"""
from __future__ import annotations

import json
from typing import Any

import pytest
import sqlalchemy as sa

from backend import tasks
from backend.memory import graph, task_access
from backend.memory.models import Caller, MemoryDenied, SearchQuery, WriteRequest
from backend.memory.store import MemoryStore

HUMAN = Caller()
MINE, CHILD, ALSO_MINE, THEIRS, BROKEN, ZONE = ("task_" + str(n) * 32 for n in range(1, 7))
GONE = "task_" + "f" * 32


def _agent(ref: str, **kw: Any) -> Caller:
    return Caller(**{"kind": "agent", "agent_id": ref.split(":", 1)[1], "owner_agent_id": ref, "session_id": f"sess:{ref}", **kw})


ALPHA, BETA, CODEX, HELPER = (_agent(ref) for ref in ("personal:alpha", "personal:beta", "roster:codex", "roster:helper"))


@pytest.fixture
def store(memdb, clock):
    return MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)


def _save(task_id: str, **doc: Any) -> None:
    folder = tasks.tasks_dir()
    folder.mkdir(parents=True, exist_ok=True)
    payload = {"id": task_id, "status": "running", "created_at": "2026-10-12T00:00:00Z", **doc}
    (folder / f"{task_id}.json").write_bytes(json.dumps(payload).encode("utf-8"))


def _note(store, task_id: str, body: str) -> str:
    return store.write(HUMAN, WriteRequest(scope="task", task_id=task_id, body=body))["id"]


def _linked(store, hub: str, ids: list[str]) -> None:
    for mid in ids:
        graph.link(store, HUMAN, hub, mid, "supports")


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


def _each_alone(store, caller: Caller, ids: list[str]) -> set[str]:
    """고치기 전의 판정 — 행마다 Task 폴더를 새로 읽어 잰다(`graph._readable` 에 묶음의 판정을 주지 않는다)."""
    with store.engine().connect() as c:
        rows = c.execute(sa.select(*graph._HEAD).where(graph.E.c.id.in_(ids))).all()
    return {row.id for row in rows if graph._readable(caller, row)}


def _ids(doc: dict[str, Any]) -> set[str]:
    return {node["id"] for node in doc["nodes"]}


# ── 1. 폴더를 읽는 횟수 ────────────────────────────────────────────
@pytest.mark.parametrize("spokes", [6, 48])
def test_a_walk_reads_the_task_folder_once_however_many_task_memories_it_meets(store, loads, spokes):
    """이웃이 6개든 48개든 읽기는 둘이다 — 시작 항목의 판정 하나, 이웃 묶음 하나. 예전에는 이웃마다 하나씩 더 읽었다(7 · 49)."""
    _save(MINE, manager="personal:alpha")
    _save(ALSO_MINE, manager="personal:alpha")
    _save(THEIRS, manager="personal:beta")
    hub = _note(store, MINE, "Hub decision of the migration plan.")
    mine = [_note(store, MINE if i % 2 else ALSO_MINE, f"My lineage finding number {i}.") for i in range(spokes - 2)]
    theirs = [_note(store, THEIRS, f"Their lineage finding number {i}.") for i in range(2)]
    _linked(store, hub, [*mine, *theirs])
    del loads[:]
    doc = graph.subgraph(store, ALPHA, hub, limit=200)
    assert _ids(doc) == {hub, *mine} and len(doc["links"]) == len(mine)
    assert len(loads) == 2, loads
    del loads[:]
    assert _ids(graph.subgraph(store, BETA, theirs[0], limit=200)) == {theirs[0]}       # 남의 계보로는 한 걸음도 나가지 않는다
    assert len(loads) == 2, loads


def test_a_walk_that_meets_no_delegated_task_memory_does_not_read_the_folder(store, loads):
    _save(MINE, manager="personal:alpha")
    hub = store.write(ALPHA, WriteRequest(scope="agent", body="Alpha keeps this note to itself."))["id"]
    other = store.write(ALPHA, WriteRequest(scope="agent", body="Alpha keeps a second note to itself."))["id"]
    graph.link(store, ALPHA, hub, other, "related")
    del loads[:]
    assert _ids(graph.subgraph(store, ALPHA, hub)) == {hub, other}
    assert loads == []


def test_every_step_of_a_walk_reads_the_folder_once(store, loads):
    _save(MINE, manager="personal:alpha")
    hub = _note(store, MINE, "Root decision of the walk.")
    near = [_note(store, MINE, f"First ring finding {i}.") for i in range(3)]
    far = [_note(store, MINE, f"Second ring finding {i}.") for i in range(6)]
    _linked(store, hub, near)
    for i, mid in enumerate(far):
        graph.link(store, HUMAN, near[i % 3], mid, "supports")
    del loads[:]
    doc = graph.subgraph(store, ALPHA, hub, depth=2, limit=200)
    assert _ids(doc) == {hub, *near, *far} and [n["hop"] for n in doc["nodes"]] == [0] + [1] * 3 + [2] * 6
    assert len(loads) == 3, loads                         # 시작 항목 · 첫 걸음 · 둘째 걸음


# ── 2. 묶음은 문서를 물려 쓰지 않는다 ────────────────────────────────
def test_a_transfer_between_two_batches_closes_the_later_batch(store, loads, monkeypatch):
    """이웃을 넷씩 끊어 잰다. 첫 묶음을 잰 뒤 관리 책임이 넘어가면 둘째 묶음은 폴더를 다시 읽고 닫는다 — 첫 묶음의 문서로 재지 않는다."""
    monkeypatch.setattr(graph, "_VISIBLE_CHUNK", 4)
    _save(MINE, manager="personal:alpha")
    _save(ALSO_MINE, manager="personal:alpha")
    hub = _note(store, ALSO_MINE, "Hub that stays with alpha.")
    spokes = sorted(_note(store, MINE, f"Finding number {i} of the task that changes hands.") for i in range(10))
    _linked(store, hub, spokes)
    counted = task_access._load_all_tasks

    def handed_over_before_the_third_read():
        if len(loads) == 2:                               # 시작 항목과 첫 묶음은 이미 읽었다 — 둘째 묶음이 읽기 직전이다
            _save(MINE, manager="personal:beta")
        return counted()

    monkeypatch.setattr(task_access, "_load_all_tasks", handed_over_before_the_third_read)
    del loads[:]
    doc = graph.subgraph(store, ALPHA, hub, limit=200)
    assert [n["id"] for n in doc["nodes"]] == [hub, *spokes[:4]]
    assert {(link["source"], link["target"]) for link in doc["links"]} == {(hub, mid) for mid in spokes[:4]}
    assert len(loads) == 4, loads                         # 시작 항목 + 묶음 셋(4 · 4 · 2)
    again = graph.subgraph(store, ALPHA, hub, limit=200)    # 다음 요청 — 넘어간 Task 의 기억은 하나도 없다
    assert _ids(again) == {hub} and again["links"] == []
    # 새 관리자에게는 열려 있다 — 다만 살을 잇는 허브가 alpha 의 것이라 걸어서는 닿지 않는다
    assert [store.read(BETA, mid)["id"] for mid in spokes] == spokes
    assert _ids(graph.subgraph(store, BETA, spokes[0], limit=200)) == {spokes[0]}


def test_the_next_request_sees_a_transfer_a_revocation_and_a_broken_lineage(store, loads):
    _save(MINE, manager="personal:alpha", participants=[{"ref": "roster:helper", "access": "read"}])
    _save(CHILD, parent_task=MINE, target={"agent_id": "codex"})
    hub = _note(store, MINE, "Shared plan of the task.")
    spokes = [_note(store, CHILD if i % 2 else MINE, f"Shared finding number {i}.") for i in range(6)]      # 자식에 쓴 것도 root 로 모인다
    _linked(store, hub, spokes)
    everything = {hub, *spokes}
    for caller in (ALPHA, CODEX, HELPER):
        assert _ids(graph.subgraph(store, caller, hub)) == everything, caller
    with pytest.raises(MemoryDenied):
        graph.subgraph(store, BETA, hub)

    _save(MINE, manager="personal:beta", participants=[{"ref": "roster:helper", "access": "read", "revoked": True}])     # 이전 + 철회
    for caller in (ALPHA, HELPER):
        with pytest.raises(MemoryDenied):
            graph.subgraph(store, caller, hub)
    assert _ids(graph.subgraph(store, BETA, hub)) == everything
    assert _ids(graph.subgraph(store, CODEX, hub)) == everything                       # 살아 있는 자식의 실행자는 그대로다

    _save(CHILD, parent_task=MINE, target={"agent_id": "codex"}, status="completed")   # 실행이 끝났다
    with pytest.raises(MemoryDenied):
        graph.subgraph(store, CODEX, hub)

    _save(MINE, manager="personal:beta", parent_task=GONE)                             # root 가 없는 부모를 가리킨다 — 계보가 끊겼다
    for caller in (ALPHA, BETA, CODEX, HELPER):
        with pytest.raises(MemoryDenied):
            graph.subgraph(store, caller, hub)
    assert _ids(graph.subgraph(store, HUMAN, hub)) == everything                       # 사람 주인은 과제 범위를 그대로 읽는다


# ── 3. 묶어서 재도 같은 답 ──────────────────────────────────────────
@pytest.fixture
def mixed(store):
    """alpha 의 메모 하나에 여러 계보의 기억이 달려 있다 — 읽을 수 있는 것, 남의 것, 끊긴 것, 소유 구역이 어긋난 것, run 과제의 것, 주인의 개인 범위의 것
    (개인 범위는 같은 주인의 에이전트가 모두 읽는다 — Task 문서와 무관하다)."""
    for task_id in (MINE, ALSO_MINE, THEIRS, BROKEN, ZONE):
        _save(task_id, manager="personal:alpha" if task_id != THEIRS else "personal:beta")
    _save(CHILD, parent_task=MINE, target={"agent_id": "codex"})
    hub = store.write(ALPHA, WriteRequest(scope="agent", body="Alpha working note that ties the findings together."))["id"]
    group = {
        "mine": [_note(store, MINE, f"Finding {i} of the first lineage.") for i in range(3)],
        "child": [_note(store, CHILD, "Finding written through the child task.")],
        "also": [_note(store, ALSO_MINE, f"Finding {i} of the second lineage.") for i in range(2)],
        "theirs": [_note(store, THEIRS, f"Finding {i} of another manager.") for i in range(2)],
        "broken": [_note(store, BROKEN, "Finding of a task whose chain breaks later.")],
        "zone": [_note(store, ZONE, "Finding of a task whose connection disappears later.")],
        "run": [_note(store, "run:r1", "Finding of a team run.")],
        "personal": [store.write(HUMAN, WriteRequest(scope="personal", body="The owner keeps this for themselves."))["id"]],
    }
    _linked(store, hub, [mid for ids in group.values() for mid in ids])
    _save(BROKEN, manager="personal:alpha", parent_task=GONE)             # 사슬이 끊긴다
    _save(ZONE, manager="personal:alpha", connection="conn-nowhere")       # 없는 연결 — 소유 구역을 알 수 없다
    return hub, group


def test_a_batch_answers_like_one_decision_per_memory(store, mixed):
    hub, group = mixed
    spokes = [mid for ids in group.values() for mid in ids]
    personal = set(group["personal"])
    readable = {*group["mine"], *group["child"], *group["also"], *personal}
    callers = {
        "alpha": (ALPHA, readable),
        "alpha, read only": (_agent("personal:alpha", read_only=True), readable),
        "alpha on a run": (_agent("personal:alpha", task_ids=frozenset({"run:r1"}), run_id="r1"), readable | set(group["run"])),
        "alpha with forged task ids": (_agent("personal:alpha", task_ids=frozenset({THEIRS, BROKEN, ZONE})), readable),
    }
    for name, (caller, expected) in callers.items():
        doc = graph.subgraph(store, caller, hub, limit=200)
        assert _ids(doc) - {hub} == expected, name
        assert _each_alone(store, caller, spokes) == expected, name       # 행마다 폴더를 새로 읽어 재도 같다
        assert {(link["source"], link["target"]) for link in doc["links"]} == {(hub, mid) for mid in expected}, name
    # 시작 항목을 읽을 수 없는 호출자는 이웃을 볼 길이 없다 — 이웃만 견준다
    for name, caller, expected in (("beta", BETA, set(group["theirs"])), ("codex", CODEX, set(group["mine"]) | set(group["child"])),
                                   ("helper", HELPER, set())):
        assert _each_alone(store, caller, spokes) == expected | personal, name
    assert _ids(graph.subgraph(store, HUMAN, hub, limit=200)) == {hub, *spokes}


def test_a_closed_lineage_stays_closed_inside_a_batch_of_open_ones(store, mixed, loads):
    """끊긴 계보 · 구역이 어긋난 계보의 기억이 읽을 수 있는 기억과 같은 묶음에 섞여 있어도 열리지 않는다 — 묶음의 판정은 계보마다 따로다."""
    hub, group = mixed
    del loads[:]
    doc = graph.subgraph(store, ALPHA, hub, limit=200)
    closed = {*group["theirs"], *group["broken"], *group["zone"], *group["run"]}
    assert not (_ids(doc) & closed)
    assert _ids(doc) == {hub, *group["mine"], *group["child"], *group["also"], *group["personal"]}
    assert all(link["target"] not in closed and link["source"] not in closed for link in doc["links"])
    assert len(loads) == 1, loads                         # 시작 항목은 에이전트 범위라 폴더를 보지 않는다 — 이웃 묶음의 한 번뿐이다
    for mid in (*group["broken"], *group["zone"], *group["theirs"]):
        with pytest.raises(MemoryDenied):
            store.read(ALPHA, mid)


# ── 4. 검색 ────────────────────────────────────────────────────────
def test_a_search_returns_only_the_lineages_the_caller_may_read(store, mixed, loads):
    hub, group = mixed
    readable = {*group["mine"], *group["child"], *group["also"]}

    def found(caller: Caller) -> set[str]:
        del loads[:]
        out = store.search(caller, SearchQuery(query="finding", scopes=["task"], mode="keyword", limit=50))
        assert len(loads) == 1, loads                     # 검색 한 번에 폴더 한 번
        return {row["id"] for row in out["results"]}

    assert found(ALPHA) == readable
    assert found(BETA) == set(group["theirs"])
    assert found(CODEX) == {*group["mine"], *group["child"]}
    assert found(HELPER) == set()
    assert found(_agent("personal:alpha", task_ids=frozenset({THEIRS, BROKEN, ZONE}))) == readable       # 적어 온 Task id 는 아무것도 열지 않는다
    everything = store.search(HUMAN, SearchQuery(query="finding", scopes=["task"], mode="keyword", limit=50))
    assert {row["id"] for row in everything["results"]} == {mid for name, ids in group.items() if name != "personal" for mid in ids}

    _save(MINE, manager="personal:beta")                  # 첫 계보의 관리 책임이 넘어간다 — 다음 검색부터다
    assert found(ALPHA) == set(group["also"])
    assert found(BETA) == {*group["theirs"], *group["mine"], *group["child"]}


def test_many_tasks_do_not_change_what_a_search_returns(store, loads):
    """Task 가 수백 개여도 검색이 내는 것은 읽을 수 있는 계보의 기억뿐이고 폴더는 한 번 읽는다."""
    for n in range(240):
        task_id = "task_" + format(0xA000 + n, "032x")
        _save(task_id, manager="personal:alpha" if n % 3 == 0 else "personal:beta", **({"parent_task": "task_" + format(0xA000 + n - 1, "032x")} if n % 4 == 3 else {}))
    mine = "task_" + format(0xA000, "032x")
    theirs = "task_" + format(0xA001, "032x")
    kept = [_note(store, mine, f"Kept finding number {i}.") for i in range(3)]
    hidden = [_note(store, theirs, f"Hidden finding number {i}.") for i in range(3)]
    del loads[:]
    out = store.search(ALPHA, SearchQuery(query="finding", scopes=["task"], mode="keyword", limit=50))
    assert {row["id"] for row in out["results"]} == set(kept) and loads == [240]
    assert not ({row["id"] for row in out["results"]} & set(hidden))

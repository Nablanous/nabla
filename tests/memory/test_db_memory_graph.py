"""기억 그래프(D716) — 두 백엔드. 링크의 중복 · 자기참조 · 경계, 이웃 조회가 읽을 수 없는 항목을 싣지도 지나가지도 않는 것, 잊기 · 묘비의 정합, 자동 잇기, REST.

호출자는 PR-1(D715)의 시험과 같은 꼴이다 — 러너의 노드(묶인 run · 컨텍스트 열쇠), 채팅 엔진 연결, 공유 세션의 차례, 읽기 전용 열쇠.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa

from backend import db
from backend.memory import database as memory_database
from backend.memory import graph
from backend.memory.models import Caller, MemoryDenied, MemoryInvalid, MemoryNotFound, WriteRequest
from backend.memory.store import MemoryStore

HUMAN = Caller()
ALICE = "usr_" + "a" * 32
BOB = "usr_" + "b" * 32
TEAM = "team:research-team"


def _run(run: str, *contexts: str, owner: str | None = None, agent: str = "claude", read_only: bool = False) -> Caller:
    return Caller(kind="agent", owner_id=owner, agent_id=agent, task_ids=frozenset({f"run:{run}", *contexts}),
                  session_id=f"run:{run}/n1", run_id=run, read_only=read_only)


@pytest.fixture
def store(memdb, clock):
    return MemoryStore(clock=clock, decay_every=0, closed_tasks=lambda: {}, embedder=None)


def _task(store, caller, body, task_id=None):
    return store.write(caller, WriteRequest(scope="task", body=body, task_id=task_id))["id"]


def _personal(store, caller, body):
    return store.write(caller, WriteRequest(scope="personal", body=body))["id"]


def _links() -> list:
    with memory_database.engine().connect() as c:
        return c.execute(sa.select(db.memory_links).order_by(db.memory_links.c.created_at, db.memory_links.c.link_id)).all()


def _ids(doc) -> set[str]:
    return {n["id"] for n in doc["nodes"]}


def _entry_row(mid: str):
    with memory_database.engine().connect() as c:
        return c.execute(sa.select(db.memory_entries).where(db.memory_entries.c.id == mid)).one()


def _rev_count(mid: str) -> int:
    with memory_database.engine().connect() as c:
        return int(c.execute(sa.select(sa.func.count()).select_from(db.memory_revisions)
                             .where(db.memory_revisions.c.memory_id == mid)).scalar() or 0)


# ── 만들기: 중복 · 자기참조 · 관계 ───────────────────────────────────
def test_a_link_is_one_row_however_often_and_whichever_way_it_is_made(store):
    a = _personal(store, HUMAN, "The deploy window is Friday.")
    b = _personal(store, HUMAN, "Staging mirrors production.")
    first = graph.link(store, HUMAN, a, b)
    assert first["created"] is True and first["relation"] == "related" and first["origin"] == "human" and first["id"].startswith("lnk_")
    again = graph.link(store, HUMAN, a, b)
    backwards = graph.link(store, HUMAN, b, a, "related")                  # 방향 없는 관계 — 거꾸로도 같은 한 줄
    assert again == {**first, "created": False} and backwards["id"] == first["id"]
    directed = graph.link(store, HUMAN, b, a, "supersedes")                # 방향 있는 관계는 다른 줄이다
    assert directed["created"] is True and (directed["source"], directed["target"]) == (b, a)
    assert len(_links()) == 2


def test_self_links_unknown_relations_and_bad_ids_are_refused(store):
    a = _personal(store, HUMAN, "One fact.")
    with pytest.raises(MemoryInvalid, match="itself"):
        graph.link(store, HUMAN, a, a)
    with pytest.raises(MemoryInvalid, match="relation must be one of"):
        graph.link(store, HUMAN, a, _personal(store, HUMAN, "Another fact."), "causes")
    with pytest.raises(MemoryInvalid, match="memory id"):
        graph.link(store, HUMAN, a, "mem_nothex")
    with pytest.raises(MemoryNotFound):
        graph.link(store, HUMAN, a, "mem_" + "0" * 32)
    with memory_database.engine().begin() as c, pytest.raises(sa.exc.IntegrityError):
        c.execute(sa.insert(db.memory_links).values(link_id="lnk_" + "1" * 32, source_id=a, target_id=a, relation="related",
                                                    origin="human", created_at=store.now()))   # 표의 CHECK 도 같은 일을 한다
    assert _links() == []


def test_a_memory_holds_at_most_the_link_limit(store, monkeypatch):
    monkeypatch.setattr(graph, "MAX_LINKS", 2)
    hub = _personal(store, HUMAN, "Hub fact.")
    for i in range(2):
        graph.link(store, HUMAN, hub, _personal(store, HUMAN, f"Spoke fact number {i}."))
    with pytest.raises(MemoryInvalid, match="at most 2 links"):
        graph.link(store, HUMAN, hub, _personal(store, HUMAN, "One spoke too many."))


# ── 경계: 읽을 수 있는 것만 잇는다 ──────────────────────────────────────
def test_an_agent_links_only_memories_it_can_read(store):
    mine = _task(store, _run("r1"), "Run r1 found the flaky test.")
    other_run = _task(store, _run("r2"), "Run r2 notes.")
    bobs = _personal(store, _run("r9", owner=BOB), "Bob's private preference.")
    agent = _run("r1")
    with pytest.raises((MemoryDenied, MemoryNotFound)):
        graph.link(store, agent, mine, other_run)                          # 묶이지 않은 과제
    with pytest.raises((MemoryDenied, MemoryNotFound)):
        graph.link(store, agent, mine, bobs)                               # 다른 주인의 개인 기억
    with pytest.raises(MemoryDenied, match="read-only|read only|Read-only"):
        graph.link(store, _run("r1", read_only=True), mine, _personal(store, agent, "Owner fact."))
    made = graph.link(store, agent, mine, _personal(store, agent, "The owner prefers pytest -x."))
    assert made["origin"] == "agent" and made["agent"] == "claude"
    assert len(_links()) == 1


def test_a_forgotten_body_cannot_be_linked(store, clock):
    a = _personal(store, HUMAN, "Old fact that will be purged.")
    b = _personal(store, HUMAN, "Fresh fact.")
    store.set_status(HUMAN, a, "retired")
    clock.advance(days=31)
    store.decay()
    with pytest.raises(MemoryInvalid, match="forgotten"):
        graph.link(store, HUMAN, a, b)


# ── 조회: 읽을 수 없는 항목은 싣지도 지나가지도 않는다 ─────────────────────
def test_the_neighbourhood_walks_hops_and_filters_by_relation_and_direction(store):
    a, b, c, d = (_personal(store, HUMAN, f"Chain fact {x}.") for x in "abcd")
    graph.link(store, HUMAN, a, b, "supports")
    graph.link(store, HUMAN, b, c, "supports")
    graph.link(store, HUMAN, c, d, "contradicts")
    one = graph.subgraph(store, HUMAN, a)
    assert _ids(one) == {a, b} and [n["hop"] for n in one["nodes"]] == [0, 1] and one["nodes"][0]["body"] == "Chain fact a."
    three = graph.subgraph(store, HUMAN, a, depth=3)
    assert _ids(three) == {a, b, c, d} and len(three["links"]) == 3 and three["truncated"] is False
    assert _ids(graph.subgraph(store, HUMAN, a, depth=3, relations=["supports"])) == {a, b, c}
    assert _ids(graph.subgraph(store, HUMAN, b, direction="out")) == {b, c}
    assert _ids(graph.subgraph(store, HUMAN, b, direction="in")) == {a, b}
    capped = graph.subgraph(store, HUMAN, a, depth=3, limit=2)
    assert _ids(capped) == {a, b} and capped["truncated"] is True
    with pytest.raises(MemoryInvalid, match="depth"):
        graph.subgraph(store, HUMAN, a, depth=4)


def test_links_among_the_shown_memories_are_all_shown(store):
    a, b, c = (_personal(store, HUMAN, f"Triangle fact {x}.") for x in "abc")
    graph.link(store, HUMAN, a, b)
    graph.link(store, HUMAN, a, c)
    side = graph.link(store, HUMAN, b, c, "supports")
    doc = graph.subgraph(store, HUMAN, a)
    assert _ids(doc) == {a, b, c} and side["id"] in {e["id"] for e in doc["links"]}


def test_an_agent_never_sees_or_walks_through_a_memory_it_cannot_read(store):
    """사람이 이은 사슬 A(과제 r1) → B(과제 r2) → C(과제 r1) — r1 의 노드는 B 를 못 읽으므로 C 도 그 길로는 닿지 않고, B 에 닿는 링크도 보이지 않는다."""
    a = _task(store, HUMAN, "Visible start.", task_id="run:r1")
    b = _task(store, HUMAN, "Hidden middle.", task_id="run:r2")
    c = _task(store, HUMAN, "Visible end.", task_id="run:r1")
    graph.link(store, HUMAN, a, b, "supports")
    graph.link(store, HUMAN, b, c, "supports")
    agent = _run("r1")
    doc = graph.subgraph(store, agent, a, depth=3)
    assert _ids(doc) == {a} and doc["links"] == []
    assert _ids(graph.subgraph(store, HUMAN, a, depth=3)) == {a, b, c}
    with pytest.raises((MemoryDenied, MemoryNotFound)):
        graph.subgraph(store, agent, b)


def test_other_owners_and_shared_session_turns_do_not_see_context_key_links(store, monkeypatch):
    """컨텍스트 열쇠(D715)의 행은 주인 본인의 것이다 — 같은 팀의 다른 주인 run 도, 공유 세션(D582)의 차례도 그 링크를 보지 못한다."""
    alice = _run("r1", TEAM, owner=ALICE)
    a = _task(store, alice, "Team fact one about the parser.", task_id=TEAM)
    b = _task(store, alice, "Team fact two about the parser.", task_id=TEAM)
    graph.link(store, alice, a, b)
    assert _ids(graph.subgraph(store, _run("r2", TEAM, owner=ALICE), a)) == {a, b}
    with pytest.raises((MemoryDenied, MemoryNotFound)):
        graph.subgraph(store, _run("r3", TEAM, owner=BOB), a)
    from backend.memory import policy

    monkeypatch.setattr(policy, "shared_session", lambda caller: caller.is_agent)
    with pytest.raises((MemoryDenied, MemoryNotFound)):
        graph.subgraph(store, _run("r4", TEAM, owner=ALICE), a)


def test_retired_memories_are_left_out_unless_asked_for(store):
    a = _personal(store, HUMAN, "Current approach.")
    b = _personal(store, HUMAN, "Old approach.")
    graph.link(store, HUMAN, a, b, "supersedes")
    store.set_status(HUMAN, b, "retired")
    assert _ids(graph.subgraph(store, HUMAN, a)) == {a}
    shown = graph.subgraph(store, HUMAN, a, include_retired=True)
    assert _ids(shown) == {a, b} and [e["relation"] for e in shown["links"]] == ["supersedes"]


def test_expired_candidate_as_start_node_is_hidden_without_mutating_db(store, clock):
    """MEM-1: 기한이 지난 후보가 시작 노드여도 이웃과 같은 만료 규칙을 적용하고, 읽기 전용으로 DB 를 고치지 않는다."""
    agent = _run("r1")
    expired = _personal(store, agent, "Expired candidate start body.")
    neighbor = _personal(store, HUMAN, "Active linked neighbor.")
    graph.link(store, HUMAN, expired, neighbor, "supports")
    clock.advance(days=31)
    before = _entry_row(expired)
    revs_before = _rev_count(expired)

    for caller in (HUMAN, agent):
        doc = graph.subgraph(store, caller, expired)
        assert doc == {"root": expired, "depth": 1, "nodes": [], "links": [], "truncated": False}

    after = _entry_row(expired)
    assert (after.status, after.last_used_at, after.retired_at, after.retired_reason, after.version) == (
        "inferred", None, None, None, before.version
    )
    assert _rev_count(expired) == revs_before
    # 이웃으로 마주쳐도 같은 규칙이다
    assert _ids(graph.subgraph(store, HUMAN, neighbor)) == {neighbor}
    # 권한 검사는 만료 판정보다 먼저다 — 남의 주인은 200 빈 그래프가 아니라 거절이다
    with pytest.raises((MemoryDenied, MemoryNotFound)):
        graph.subgraph(store, _run("r2", owner=BOB), expired)
    # 폐기된 시작 노드도 기본 조회에서는 숨기고 include_retired=True 일 때만 싣는다
    store.set_status(HUMAN, neighbor, "retired")
    assert graph.subgraph(store, HUMAN, neighbor) == {"root": neighbor, "depth": 1, "nodes": [], "links": [], "truncated": False}
    assert _ids(graph.subgraph(store, HUMAN, neighbor, include_retired=True)) == {neighbor}


def test_closed_task_expired_candidate_as_start_node_is_hidden_and_read_only(memdb, clock, tmp_path, monkeypatch):
    """MEM-1: 닫힌 Inbox Task 의 기한(14일)이 지난 후보가 시작 노드여도 숨기고 쓰기 부작용을 남기지 않는다."""
    import json
    from backend import tasks

    folder = tmp_path / "inbox-tasks"
    folder.mkdir()
    monkeypatch.setattr(tasks, "tasks_dir", lambda: folder)
    task = "task_" + "c" * 32
    (folder / f"{task}.json").write_text(json.dumps({
        "id": task, "status": "running", "manager": {"kind": "agent", "id": "codex"},
    }), encoding="utf-8")
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t1")
    closed_at = clock.at + timedelta(days=5)
    store = MemoryStore(clock=clock, decay_every=0, closed_tasks=lambda: {task: closed_at}, embedder=None)
    cand = _task(store, agent, "Closed task expired candidate.", task_id=task)
    kept = _task(store, HUMAN, "Confirmed note on the same task.", task_id=task)
    graph.link(store, HUMAN, cand, kept, "related")

    clock.advance(days=18)
    store.read(HUMAN, cand)                                         # 최근 사용 — 일반 30일 쇠퇴가 아니라 task_closed 규칙만 걸린다
    before = _entry_row(cand)
    clock.advance(days=2)                                           # task 닫힌 지 15일

    for caller in (HUMAN, agent):
        doc = graph.subgraph(store, caller, cand)
        assert doc == {"root": cand, "depth": 1, "nodes": [], "links": [], "truncated": False}

    after = _entry_row(cand)
    assert (after.status, after.last_used_at, after.retired_at, after.retired_reason, after.version) == (
        "inferred", before.last_used_at, None, None, before.version
    )


def test_person_confirmed_revision_keeps_start_node_visible_past_candidate_expiry(store, clock):
    """사람이 확정한 판이 살아 있는 후보는 시작 노드여도 만료로 숨기지 않는다(D545)."""
    cand = _personal(store, _run("r1"), "Initial candidate text.")
    store.write(HUMAN, WriteRequest(
        scope="personal", operation="replace", memory_id=cand, expected_version=1,
        body="Scheduled confirmed update.", temporal_mode="explicit",
        valid_from=clock.at + timedelta(days=60),
    ))
    clock.advance(days=35)
    doc = graph.subgraph(store, HUMAN, cand)
    assert _ids(doc) == {cand} and doc["nodes"][0]["body"] == "Initial candidate text."


def test_invisible_neighbors_do_not_consume_visible_quota_or_falsely_truncate(store, clock):
    """MEM-2: 보이지 않는 이웃(권한 없음 · 폐기 · 만료)이 limit 몫을 깎거나 truncated 를 잘못 참으로 두지 않는다."""
    a = _task(store, HUMAN, "Visible root.", task_id="run:r1")
    agent = _run("r1")
    # limit=2 일 때 옛 edge cap(limit * 8 = 16) 을 넘도록 보이지 않는 이웃 18개를 먼저 잇는다
    for i in range(6):
        hidden = _task(store, HUMAN, f"Other run hidden neighbor {i}.", task_id="run:r2")
        graph.link(store, HUMAN, a, hidden, "supports")
    for i in range(6):
        retired = _personal(store, HUMAN, f"Retired hidden neighbor {i}.")
        graph.link(store, HUMAN, a, retired, "supports")
        store.set_status(HUMAN, retired, "retired")
    for i in range(6):
        expired = _personal(store, agent, f"Expired candidate neighbor {i}.")
        graph.link(store, HUMAN, a, expired, "supports")
    clock.advance(days=31)

    # 보이는 이웃이 0개이면 truncated 는 거짓이어야 한다
    none_visible = graph.subgraph(store, agent, a, limit=2)
    assert _ids(none_visible) == {a} and none_visible["links"] == [] and none_visible["truncated"] is False

    # 보이는 이웃 1개를 19번째 링크로 잇는다 — limit=2 몫에 그대로 담기고 truncated 는 거짓이다
    v1 = _task(store, HUMAN, "First visible neighbor.", task_id="run:r1")
    graph.link(store, HUMAN, a, v1, "supports")
    one_visible = graph.subgraph(store, agent, a, limit=2)
    assert _ids(one_visible) == {a, v1} and len(one_visible["links"]) == 1 and one_visible["truncated"] is False
    out_visible = graph.subgraph(store, agent, a, direction="out", limit=2)
    assert _ids(out_visible) == {a, v1} and len(out_visible["links"]) == 1 and out_visible["truncated"] is False

    # 보이는 이웃 2개째를 이으면 limit=2 에서는 1개가 잘려 truncated=True, limit=3 에서는 둘 다 실리고 truncated=False 다
    v2 = _task(store, HUMAN, "Second visible neighbor.", task_id="run:r1")
    graph.link(store, HUMAN, a, v2, "supports")
    capped = graph.subgraph(store, agent, a, limit=2)
    assert len(capped["nodes"]) == 2 and a in _ids(capped) and (_ids(capped) - {a}) <= {v1, v2} and capped["truncated"] is True
    full = graph.subgraph(store, agent, a, limit=3)
    assert _ids(full) == {a, v1, v2} and len(full["links"]) == 2 and full["truncated"] is False


def test_invisible_neighbors_at_deeper_hop_do_not_cut_off_visible_nodes_or_falsely_truncate(store):
    """MEM-2: 2걸음 이웃에서도 보이지 않는 이웃이 가시 몫과 truncated 판정을 흔들지 않는다."""
    a = _task(store, HUMAN, "Hop 0 root.", task_id="run:r1")
    b = _task(store, HUMAN, "Hop 1 bridge.", task_id="run:r1")
    graph.link(store, HUMAN, a, b, "supports")
    for i in range(25):
        hidden = _task(store, HUMAN, f"Hop 2 hidden neighbor {i}.", task_id="run:r2")
        graph.link(store, HUMAN, b, hidden, "supports")
    agent = _run("r1")

    no_hop2 = graph.subgraph(store, agent, a, depth=2, limit=2)
    assert _ids(no_hop2) == {a, b} and no_hop2["truncated"] is False

    c = _task(store, HUMAN, "Hop 2 visible leaf.", task_id="run:r1")
    graph.link(store, HUMAN, b, c, "supports")
    capped = graph.subgraph(store, agent, a, depth=2, limit=2)
    assert _ids(capped) == {a, b} and capped["truncated"] is True
    full = graph.subgraph(store, agent, a, depth=2, limit=3)
    assert _ids(full) == {a, b, c} and len(full["links"]) == 2 and full["truncated"] is False


def test_edge_cap_sets_truncated_only_when_visible_links_are_omitted(store):
    """MEM-2: 실린 노드 사이의 가시 링크가 상한(limit * 8)에 정확히 맞으면 truncated=False, 넘쳐 빠지면 truncated=True 다."""
    a, b, c = (_personal(store, HUMAN, f"Dense triangle fact {x}.") for x in "abc")
    pairs = ((a, b), (a, c), (b, c))
    for u, v in pairs:
        for rel in ("related", "contradicts"):
            graph.link(store, HUMAN, u, v, rel)
        for rel in ("supports", "supersedes", "derived_from"):
            graph.link(store, HUMAN, u, v, rel)
            graph.link(store, HUMAN, v, u, rel)
    # 3쌍 * (대칭 2 + 양방향 유향 6) = 24개 == limit(3) * 8
    exact = graph.subgraph(store, HUMAN, a, depth=1, limit=3)
    assert _ids(exact) == {a, b, c} and len(exact["links"]) == 24 and exact["truncated"] is False

    graph.link(store, HUMAN, a, b, "part_of")                       # 25번째 가시 링크 — 상한에 걸려 빠진다
    over = graph.subgraph(store, HUMAN, a, depth=1, limit=3)
    assert _ids(over) == {a, b, c} and len(over["links"]) == 24 and over["truncated"] is True


# ── 지우기 · 정합 ──────────────────────────────────────────────────
def test_an_agent_removes_only_its_own_links_and_a_person_removes_any(store):
    agent = _run("r1")
    a = _personal(store, agent, "Owner likes tabs.")
    b = _personal(store, agent, "Owner likes dark mode.")
    c = _personal(store, HUMAN, "Owner lives in Seoul.")
    own = graph.link(store, agent, a, b)
    theirs = graph.link(store, HUMAN, a, c)
    with pytest.raises(MemoryDenied, match="only the links they made"):
        graph.unlink(store, _run("r2", agent="codex"), own["id"])
    with pytest.raises(MemoryDenied, match="only the links they made"):
        graph.unlink(store, agent, theirs["id"])
    with pytest.raises(MemoryDenied):
        graph.unlink(store, _run("r1", read_only=True), own["id"])
    assert graph.unlink(store, _run("r5"), own["id"]) == {"id": own["id"], "removed": True}   # 같은 에이전트 id 의 다른 run
    assert graph.unlink(store, HUMAN, theirs["id"])["removed"] is True
    with pytest.raises(MemoryNotFound):
        graph.unlink(store, HUMAN, theirs["id"])
    assert _links() == []


def test_a_link_with_an_end_the_caller_cannot_read_does_not_exist_for_it(store):
    a = _task(store, HUMAN, "r1 fact.", task_id="run:r1")
    b = _task(store, HUMAN, "r2 fact.", task_id="run:r2")
    made = graph.link(store, HUMAN, a, b)
    with pytest.raises(MemoryNotFound, match="No link"):
        graph.unlink(store, _run("r1"), made["id"])
    assert len(_links()) == 1


def test_forgetting_a_memory_removes_its_links_and_the_purge_does_too(store, clock):
    a, b, c = (_personal(store, HUMAN, f"Linked fact {x}.") for x in "abc")
    graph.link(store, HUMAN, a, b)
    graph.link(store, HUMAN, c, b, "supports")
    store.forget(HUMAN, a)                                                  # 외래 키 ON DELETE CASCADE
    assert [(r.source_id, r.target_id) for r in _links()] == [(c, b)]
    store.set_status(HUMAN, c, "retired")
    clock.advance(days=31)
    assert store.decay()["purged"] == 1                                     # 묘비는 행이 남는다 — 쇠퇴가 링크를 지운다
    assert _links() == []


# ── 자동 잇기 ──────────────────────────────────────────────────────
def test_auto_link_joins_similar_memories_in_the_same_place_once(store):
    agent = _run("r1")
    a = _task(store, agent, "The parser fails on empty YAML front matter in docs files.")
    b = _task(store, agent, "Empty YAML front matter in docs files breaks the parser.")
    unrelated = _task(store, agent, "Lunch is at noon.")
    elsewhere = _task(store, HUMAN, "The parser fails on empty YAML front matter in docs files today.", task_id="run:r2")
    made = graph.auto_link(store, agent, a)
    assert [(e["relation"], e["origin"], {e["source"], e["target"]}) for e in made["links"]] == [("related", "auto", {a, b})]
    assert graph.auto_link(store, agent, a)["links"] == []                  # 이미 이어진 쌍은 건너뛴다
    assert graph.auto_link(store, agent, b)["links"] == []
    linked = {frozenset((r.source_id, r.target_id)) for r in _links()}
    assert frozenset((a, unrelated)) not in linked and frozenset((a, elsewhere)) not in linked
    with pytest.raises(MemoryDenied):
        graph.auto_link(store, _run("r1", read_only=True), a)


def test_auto_link_never_crosses_owners_on_a_shared_key(store):
    alice = _run("r1", TEAM, owner=ALICE)
    bob = _run("r2", TEAM, owner=BOB)
    a = _task(store, alice, "The team deploys with blue green switching.", task_id=TEAM)
    _task(store, bob, "The team deploys with blue green switching on Mondays.", task_id=TEAM)
    assert graph.auto_link(store, alice, a)["links"] == []


# ── REST ──────────────────────────────────────────────────────────
@pytest.fixture
def api(memdb, tmp_path, monkeypatch):
    import shutil

    from fastapi.testclient import TestClient

    from backend import storage
    from backend.main import create_app

    from _paths import REPO_ROOT

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setenv("NABLA_MOCK", "1")
    return TestClient(create_app())


def test_the_rest_routes_link_walk_and_unlink(api):
    a = api.post("/api/memory", json={"scope": "personal", "body": "REST fact one about caching."}).json()["id"]
    b = api.post("/api/memory", json={"scope": "personal", "body": "REST fact two about caching."}).json()["id"]
    made = api.post("/api/memory/graph/links", json={"source": a, "target": b, "relation": "supports"})
    assert made.status_code == 200 and made.json()["created"] is True
    walked = api.get("/api/memory/graph", params={"id": a, "depth": 2, "relation": "supports"})
    assert walked.status_code == 200 and {n["id"] for n in walked.json()["nodes"]} == {a, b}
    assert api.get("/api/memory/graph", params={"id": a, "depth": 9}).status_code == 422
    assert api.post("/api/memory/graph/links", json={"source": a, "target": a}).status_code == 400
    assert api.post("/api/memory/graph/links", json={"source": a, "target": b, "extra": 1}).status_code == 400
    assert api.post("/api/memory/graph/links", json={"source": a, "auto": True, "target": b}).status_code == 400
    auto = api.post("/api/memory/graph/links", json={"source": a, "auto": True})
    assert auto.status_code == 200 and auto.json() == {"id": a, "links": []}      # supports 로 이미 이어진 쌍
    gone = api.delete(f"/api/memory/graph/links/{made.json()['id']}")
    assert gone.status_code == 200 and gone.json()["removed"] is True
    assert api.delete(f"/api/memory/graph/links/{made.json()['id']}").status_code == 404
    assert api.get("/api/memory/graph", params={"id": "mem_" + "0" * 32}).status_code == 404


@pytest.mark.no_api_auth
def test_a_read_only_memory_key_reads_the_graph_but_cannot_link(api):
    token = {"Authorization": "Bearer nabla-test-api-token-0123456789abcdefghijklm"}
    a = api.post("/api/memory", headers=token, json={"scope": "task", "task_id": "run:r1", "body": "Key fact one."}).json()["id"]
    b = api.post("/api/memory", headers=token, json={"scope": "task", "task_id": "run:r1", "body": "Key fact two."}).json()["id"]
    assert api.post("/api/memory/graph/links", headers=token, json={"source": a, "target": b}).status_code == 200
    key = api.post("/api/memory/keys", headers=token, json={"run_id": "r1", "agent_id": "claude", "task_ids": ["run:r1"],
                                                            "session_id": "run:r1/n1", "access": "read"})
    assert key.status_code == 200, key.text
    headers = {"X-Nabla-Memory-Key": key.json()["key"]}
    assert {n["id"] for n in api.get("/api/memory/graph", params={"id": a}, headers=headers).json()["nodes"]} == {a, b}
    assert api.post("/api/memory/graph/links", headers=headers, json={"source": a, "target": b, "relation": "supports"}).status_code == 403


def test_the_graph_routes_are_classified_for_every_door():
    from backend import connection_keys, route_capabilities

    oauth_scopes = pytest.importorskip("backend.mcp.oauth_scopes")         # 공개판에는 원격 MCP 가 없다(D663)

    for method, path in (("GET", "/api/memory/graph"), ("POST", "/api/memory/graph/links"), ("DELETE", "/api/memory/graph/links/{link_id}")):
        assert (method, path) in route_capabilities.ROUTE_CAPABILITIES
        assert any(r.method == method and r.template == path for r in connection_keys.ROUTES)
    assert oauth_scopes.ROUTE_TOOLS[("GET", "/api/memory/graph")] == {"memory_read"}
    assert oauth_scopes.ROUTE_TOOLS[("POST", "/api/memory/graph/links")] == {"memory_write"}
    assert ("DELETE", "/api/memory/graph/links/{link_id}") not in oauth_scopes.ROUTE_SCOPES   # 원격 OAuth 는 지우지 못한다(memory_forget 과 같다)


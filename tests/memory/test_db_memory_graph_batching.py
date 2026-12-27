"""기억 그래프 조회가 노드 수만큼 문장을 내지 않는다 — 두 백엔드.

`graph.subgraph` 는 실린 노드마다 머리와 지금 유효한 판을 따로 읽었다(노드 N 개에 문장 2N 개). 기한이 지난 후보를 만나면 사람이 확정한 판이 있는지도
후보마다 한 번씩 물었다. 지금은 실린 노드 전체를 머리 한 번 · 판 한 번으로 읽고, 확정 검사도 묶음마다 한 번이다. 이 파일이 잠그는 것은 셋이다.

1. 문장 수가 노드 수 · 후보 수와 무관하다.
2. 내는 문서가 항목을 하나씩 읽던 때와 칸 하나 · 순서 하나 다르지 않다 — 고치기 전의 노드 짓기를 `_each_alone` 으로 그대로 두고 견준다.
3. 묶음 읽기(`MemoryStore._shown_many` · `revisions.visible_many`)가 한 항목 판(`_shown` · `visible`)과 같은 답을 낸다.

경계(읽을 수 없는 항목은 싣지도 지나가지도 않는다)는 `test_db_memory_graph.py` 가 잠근다 — 여기서는 묶음으로 바꾼 자리만 다시 잰다.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta

import pytest
import sqlalchemy as sa

from backend.memory import database as memory_database
from backend.memory import graph, revisions
from backend.memory.models import Caller, MemoryNotFound, WriteRequest, write_request
from backend.memory.store import MemoryStore

HUMAN = Caller()
ALPHA = Caller(kind="agent", agent_id="claude-code", owner_agent_id="personal:alpha", session_id="sess:personal:alpha:claude-code")
#: 한 번의 조회가 내는 문장의 상한 — 시작 항목 1 · 걸음마다 이웃 1 + 머리 1(+ 확정 검사 1) · 링크 1 · 노드의 머리 1 + 판 1
FLAT_MAX = 8
MISSING = "mem_" + "0" * 32


def _run(run: str, *, read_only: bool = False) -> Caller:
    return Caller(kind="agent", agent_id="claude", task_ids=frozenset({f"run:{run}"}), session_id=f"run:{run}/n1", run_id=run, read_only=read_only)


@pytest.fixture
def store(memdb, clock):
    return MemoryStore(clock=clock, decay_every=0, closed_tasks=lambda: {}, embedder=None)


def _personal(store, caller, body, **kw):
    return store.write(caller, WriteRequest(scope="personal", body=body, **kw))["id"]


def _task(store, caller, body, task_id):
    return store.write(caller, WriteRequest(scope="task", body=body, task_id=task_id))["id"]


def _confirm_later(store, clock, mid, body):
    """사람이 60일 뒤부터 맞는 판을 예약한다 — 머리는 후보로 남고 확정한 판이 하나 산다(D545)."""
    store.write(HUMAN, WriteRequest(scope="personal", operation="replace", memory_id=mid, expected_version=1, body=body,
                                    temporal_mode="explicit", valid_from=clock.at + timedelta(days=60)))


@contextmanager
def _statements(store):
    """이 블록 안에서 기억 DB 로 나간 문장 — 조회가 낸 것만 센다. 트랜잭션을 여닫는 문장(SQLite 는 `BEGIN` 을 스스로 보낸다)과 풀이 연결을 꺼낼 때 보내는
    생존 확인(`SELECT 1`, Postgres)은 조회의 것이 아니다."""
    seen: list[str] = []
    eng = store.engine()

    def _on(conn, cursor, statement, parameters, context, executemany):
        text = " ".join(statement.split())
        if text.upper() not in ("BEGIN", "BEGIN IMMEDIATE", "COMMIT", "ROLLBACK", "SELECT 1"):
            seen.append(text)

    sa.event.listen(eng, "before_cursor_execute", _on)
    try:
        yield seen
    finally:
        sa.event.remove(eng, "before_cursor_execute", _on)


def _star(store, spokes: int, name: str) -> tuple[str, list[str]]:
    hub = _personal(store, HUMAN, f"{name} hub fact.")
    out = []
    for i in range(spokes):
        out.append(_personal(store, HUMAN, f"{name} spoke fact number {i}."))
        graph.link(store, HUMAN, hub, out[-1], "supports")
    return hub, out


def _each_alone(store, doc, body_chars=None) -> list[dict]:
    """고치기 전의 노드 짓기 — 실린 노드마다 머리와 지금 유효한 판을 따로 읽는다(`MemoryStore._shown`). 칸의 순서까지 그때 그대로다."""
    now = store.now()
    out = []
    with store.engine().connect() as c:
        for seen in doc["nodes"]:
            shown = store._shown(c, seen["id"], now)
            body = None if shown.purged_at else shown.body
            node = {"id": seen["id"], "hop": seen["hop"], "scope": shown.scope, "kind": shown.kind, "status": shown.status,
                    "tags": list(shown.tags or []), "task_id": shown.task_id, "importance": float(shown.importance)}
            if body is not None and body_chars is not None and len(body) > body_chars:
                node["body"], node["body_truncated"] = body[:body_chars], True
            else:
                node["body"] = body
            if getattr(shown, "not_current", False):
                node["current"] = False
            for key in ("owner_agent_id", "workspace_id", "org_id"):
                if getattr(shown, key):
                    node[key] = getattr(shown, key)
            out.append(node)
    return out


def _same(doc, expected) -> bool:
    """칸의 값과 순서가 모두 같은가."""
    return [list(n.items()) for n in doc["nodes"]] == [list(n.items()) for n in expected]


# ── 문장 수 ────────────────────────────────────────────────────────
def test_the_walk_sends_the_same_statements_for_ten_neighbours_and_for_sixty(store):
    small_hub, small = _star(store, 10, "Small")
    big_hub, big = _star(store, 60, "Big")
    with _statements(store) as few:
        small_doc = graph.subgraph(store, HUMAN, small_hub, limit=200)
    with _statements(store) as many:
        big_doc = graph.subgraph(store, HUMAN, big_hub, limit=200)
    assert {n["id"] for n in small_doc["nodes"]} == {small_hub, *small} and len(small_doc["links"]) == 10
    assert {n["id"] for n in big_doc["nodes"]} == {big_hub, *big} and len(big_doc["links"]) == 60
    assert len(few) == len(many), (len(few), len(many))
    assert len(many) <= FLAT_MAX, many


def test_a_two_step_walk_over_a_hundred_memories_stays_within_the_same_handful(store):
    root = _personal(store, HUMAN, "Wide root fact.")
    total = 1
    for i in range(6):
        mid, leaves = _star(store, 18, f"Branch {i}")
        graph.link(store, HUMAN, root, mid, "related")
        total += 1 + len(leaves)
    with _statements(store) as sent:
        doc = graph.subgraph(store, HUMAN, root, depth=2, limit=200)
    assert len(doc["nodes"]) == total == 115 and doc["truncated"] is False
    assert [n["hop"] for n in doc["nodes"]] == [0] + [1] * 6 + [2] * 108
    assert len(sent) <= FLAT_MAX, sent
    assert _same(doc, _each_alone(store, doc))


def test_expired_candidates_are_checked_for_a_confirmed_revision_together(store, clock):
    """기한이 지난 후보가 몇이든 "사람이 확정한 판이 있는가" 는 한 번에 묻는다 — 그리고 답은 후보마다 묻던 때와 같다."""
    agent = _run("r1")

    def _hub(candidates: int, confirmed: int, name: str):
        hub = _personal(store, HUMAN, f"{name} hub the person wrote.")
        kept = []
        for i in range(candidates):
            cand = _personal(store, agent, f"{name} candidate number {i}.")
            graph.link(store, HUMAN, hub, cand, "supports")
            if i < confirmed:
                _confirm_later(store, clock, cand, f"{name} scheduled wording {i}.")
                kept.append(cand)
        return hub, kept

    few_hub, few_kept = _hub(6, 2, "Few")
    many_hub, many_kept = _hub(40, 10, "Many")
    clock.advance(days=35)                                           # 후보의 30일 기한이 지났다
    with _statements(store) as few:
        few_doc = graph.subgraph(store, HUMAN, few_hub, limit=200)
    with _statements(store) as many:
        many_doc = graph.subgraph(store, HUMAN, many_hub, limit=200)
    assert {n["id"] for n in few_doc["nodes"]} == {few_hub, *few_kept}
    assert {n["id"] for n in many_doc["nodes"]} == {many_hub, *many_kept}
    assert {n["body"] for n in many_doc["nodes"] if n["hop"]} == {f"Many candidate number {i}." for i in range(10)}   # 예약은 아직 발효 전이다
    assert len(few) == len(many) <= FLAT_MAX, (few, many)
    asked = [s for s in many if "FROM memory_revisions" in s and "max(" not in s.lower()]   # 지금 유효한 판을 읽는 문장에는 max() 가 든다
    assert len(asked) == 1, many                                     # 확정 검사는 한 문장이다
    # 에이전트에게도 같다 — 자기 개인 범위의 후보이고 규칙은 호출자를 가리지 않는다
    assert {n["id"] for n in graph.subgraph(store, agent, many_hub, limit=200)["nodes"]} == {many_hub, *many_kept}


def test_the_visibility_chunks_each_ask_once(store, clock, monkeypatch):
    """이웃이 묶음 크기를 넘으면 묶음마다 머리 한 번(기한이 지난 후보가 든 묶음은 확정 검사 한 번 더) — 항목마다가 아니다."""
    monkeypatch.setattr(graph, "_VISIBLE_CHUNK", 10)
    agent = _run("r1")
    hub = _personal(store, HUMAN, "Chunked hub fact.")
    kept = []
    for i in range(30):
        cand = _personal(store, agent, f"Chunked candidate number {i}.")
        graph.link(store, HUMAN, hub, cand, "supports")
        if i % 3 == 0:
            _confirm_later(store, clock, cand, f"Chunked scheduled wording {i}.")
            kept.append(cand)
    clock.advance(days=35)
    with _statements(store) as sent:
        doc = graph.subgraph(store, HUMAN, hub, limit=200)
    assert {n["id"] for n in doc["nodes"]} == {hub, *kept} and len(kept) == 10
    # 시작 1 · 이웃 1 · (머리 1 + 확정 1) × 묶음 3 · 링크 1 · 노드의 머리 1 + 판 1
    assert len(sent) == 1 + 1 + 2 * 3 + 1 + 2, sent


# ── 내는 문서 ──────────────────────────────────────────────────────
@pytest.fixture
def mixed(store, clock):
    """모습이 서로 다른 항목들의 이웃 — 꼬리표 · 중요도, 과제 범위, 긴 본문, 폐기, 교체된 판, 끝난 사건 구간, 예약된 판, 에이전트 범위, 후보."""
    made = {
        "root": _personal(store, HUMAN, "Root fact about the release train.", tags=["release", "train"], importance=0.9),
        "task": _task(store, HUMAN, "Task fact about the flaky parser.", "run:r1"),
        "long": _personal(store, HUMAN, "Long fact " + "x" * 400),
        "retired": _personal(store, HUMAN, "Old approach that was retired."),
        "replaced": _personal(store, HUMAN, "First wording."),
        "ended": store.write(HUMAN, write_request({"scope": "personal", "body": "Valid for a day.", "valid_from": clock.at.isoformat(),
                                                   "valid_to": (clock.at + timedelta(days=1)).isoformat()}))["id"],
        "scheduled": _personal(store, HUMAN, "Present wording."),
        "agent": store.write(ALPHA, WriteRequest(scope="agent", body="Alpha keeps weekly digests short.", tags=["prefs"]))["id"],
        "candidate": _personal(store, _run("r1"), "The agent thinks the owner likes tabs."),
        "far": _task(store, HUMAN, "Two steps away, another run.", "run:r2"),
    }
    store.write(HUMAN, WriteRequest(scope="personal", operation="replace", memory_id=made["replaced"], expected_version=1,
                                    body="Second wording.", tags=["v2"], given=frozenset({"tags"})))
    store.write(HUMAN, WriteRequest(scope="personal", operation="replace", memory_id=made["scheduled"], expected_version=1,
                                    body="Future wording.", temporal_mode="explicit", valid_from=clock.at + timedelta(days=60)))
    for name in ("task", "long", "retired", "replaced", "ended", "scheduled", "agent", "candidate"):
        graph.link(store, HUMAN, made["root"], made[name], "supports")
    graph.link(store, HUMAN, made["replaced"], made["ended"], "related")
    graph.link(store, HUMAN, made["task"], made["far"], "derived_from")
    store.set_status(HUMAN, made["retired"], "retired")
    clock.advance(days=2)                                            # `ended` 의 사건 구간이 끝났다
    return made


def test_the_nodes_are_what_reading_each_memory_alone_gave(store, mixed):
    doc = graph.subgraph(store, HUMAN, mixed["root"], depth=2, limit=200, include_retired=True, body_chars=40)
    by_id = {n["id"]: n for n in doc["nodes"]}
    assert set(by_id) == set(mixed.values())
    assert [(n["hop"], n["id"]) for n in doc["nodes"]] == sorted((n["hop"], n["id"]) for n in doc["nodes"])
    assert _same(doc, _each_alone(store, doc, body_chars=40))
    # 그리고 그 값이 맞는 값이다 — 견준 두 쪽이 함께 틀리지 않게 손으로 적는다
    root = by_id[mixed["root"]]
    assert list(root) == ["id", "hop", "scope", "kind", "status", "tags", "task_id", "importance", "body"]
    assert (root["hop"], root["scope"], root["status"], root["tags"], root["importance"], root["task_id"]) == (
        0, "personal", "confirmed", ["release", "train"], 0.9, None)
    assert root["body"] == "Root fact about the release train."
    assert by_id[mixed["task"]]["task_id"] == "run:r1" and by_id[mixed["task"]]["scope"] == "task"
    long = by_id[mixed["long"]]
    assert long["body"] == ("Long fact " + "x" * 400)[:40] and long["body_truncated"] is True
    assert by_id[mixed["retired"]]["status"] == "retired"
    assert (by_id[mixed["replaced"]]["body"], by_id[mixed["replaced"]]["tags"]) == ("Second wording.", ["v2"])
    ended = by_id[mixed["ended"]]
    assert ended["body"] is None and ended["current"] is False and list(ended)[-1] == "current"
    assert by_id[mixed["scheduled"]]["body"] == "Present wording." and "current" not in by_id[mixed["scheduled"]]
    agent = by_id[mixed["agent"]]
    assert agent["owner_agent_id"] == "personal:alpha" and agent["scope"] == "agent" and list(agent)[-1] == "owner_agent_id"
    assert by_id[mixed["candidate"]]["status"] == "inferred"
    assert by_id[mixed["far"]]["hop"] == 2
    assert all("body_truncated" not in n for n in doc["nodes"] if n["id"] != mixed["long"])


@pytest.mark.parametrize("options", [
    {},
    {"depth": 2},
    {"depth": 3, "include_retired": True},
    {"depth": 2, "body_chars": 5},
    {"depth": 2, "body_chars": 0, "include_retired": True},
    {"depth": 2, "limit": 4},
    {"depth": 2, "relations": ["supports"]},
    {"depth": 2, "direction": "out", "relations": ["supports", "derived_from"]},
    {"depth": 2, "direction": "in"},
], ids=lambda o: ",".join(f"{k}={v}" for k, v in o.items()) or "defaults")
def test_every_way_of_asking_gives_the_nodes_reading_each_alone_gave(store, mixed, options):
    for caller, start in ((HUMAN, "root"), (_run("r1"), "root"), (_run("r1", read_only=True), "task"), (HUMAN, "ended"), (ALPHA, "agent")):
        doc = graph.subgraph(store, caller, mixed[start], **options)
        assert _same(doc, _each_alone(store, doc, body_chars=options.get("body_chars"))), (caller, start)
        shown = {n["id"] for n in doc["nodes"]}
        assert all(e["source"] in shown and e["target"] in shown for e in doc["links"])
        if doc["nodes"]:
            assert doc["nodes"][0]["id"] == mixed[start] and doc["nodes"][0]["hop"] == 0


def test_an_agent_still_sees_only_what_it_can_read_in_the_mixed_neighbourhood(store, mixed):
    """묶음으로 읽어도 경계는 그대로다 — r1 의 노드는 다른 에이전트의 범위(`agent`)와 다른 run 의 과제를 싣지 않고, 본문도 새지 않는다."""
    doc = graph.subgraph(store, _run("r1"), mixed["root"], depth=3, limit=200, include_retired=True)
    shown = {n["id"] for n in doc["nodes"]}
    assert mixed["agent"] not in shown and mixed["far"] not in shown
    assert shown == set(mixed.values()) - {mixed["agent"], mixed["far"]}
    assert "Alpha keeps weekly digests short." not in str(doc) and "another run" not in str(doc)
    assert all(mixed["agent"] not in (e["source"], e["target"]) and mixed["far"] not in (e["source"], e["target"]) for e in doc["links"])


# ── 묶음 읽기 ──────────────────────────────────────────────────────
def test_reading_many_memories_at_once_gives_what_reading_each_gives(store, mixed, clock, monkeypatch):
    ids = sorted(mixed.values())
    for chunk in (500, 3, 1):
        monkeypatch.setattr(revisions, "MANY", chunk)
        for at in (clock.at - timedelta(days=30), clock.at - timedelta(days=2), clock.at, clock.at + timedelta(days=90)):
            with store.engine().connect() as c:
                many = store._shown_many(c, [*ids, MISSING, ids[0]], at)          # 없는 id 는 빠지고 겹친 id 는 한 번이다
                assert sorted(many) == ids
                for mid in ids:
                    assert vars(many[mid]) == vars(store._shown(c, mid, at)), (mid, at, chunk)
                current = revisions.visible_many(c, [*ids, MISSING], at)
                for mid in ids:
                    alone = revisions.visible(c, mid, at)
                    assert (current.get(mid) is None) == (alone is None)
                    if alone is not None:
                        assert tuple(current[mid]) == tuple(alone)
                assert MISSING not in current
    with store.engine().connect() as c:
        assert store._shown_many(c, [], clock.at) == {} and revisions.visible_many(c, [], clock.at) == {}


def test_many_ids_are_read_in_a_few_statements_not_one_each(store, mixed, clock, monkeypatch):
    ids = sorted(mixed.values())
    with store.engine().connect() as c:
        with _statements(store) as sent:
            store._shown_many(c, ids, clock.at)
        assert len(sent) == 2, sent                                  # 머리 한 번 · 판 한 번
        monkeypatch.setattr(revisions, "MANY", 4)
        with _statements(store) as sent:
            store._shown_many(c, ids, clock.at)
        assert len(sent) == 2 * 3, sent                              # 열 개를 넷씩 — 세 묶음


def test_the_confirmed_check_answers_for_all_at_once_what_it_answers_for_each(store, clock):
    agent = _run("r1")
    ids = [_personal(store, agent, f"Candidate to check number {i}.") for i in range(7)]
    for mid in ids[::2]:
        _confirm_later(store, clock, mid, f"Scheduled wording for {mid}.")
    plain = _personal(store, HUMAN, "A fact the person wrote.")
    with store.engine().connect() as c:
        with _statements(store) as sent:
            together = store._confirmed_by_person_many(c, [*ids, plain, MISSING])
        assert len(sent) == 1
        assert together == {mid for mid in (*ids, plain, MISSING) if store._confirmed_by_person(c, mid)}
        assert together == {*ids[::2], plain}
        assert store._confirmed_by_person_many(c, []) == set()


# ── 조회 사이에 사라진 항목 ────────────────────────────────────────
def test_a_memory_that_goes_away_during_the_walk_is_left_out_with_its_links(store, monkeypatch):
    """걷는 동안 잊힌 항목 — 머리가 없으니 싣지 않고 그 항목에 닿는 링크도 뺀다. 예전에는 없는 머리를 읽다 500 이었다."""
    a, b, c = (_personal(store, HUMAN, f"Fact that may vanish {x}.") for x in "abc")
    graph.link(store, HUMAN, a, b, "supports")
    graph.link(store, HUMAN, a, c, "supports")
    graph.link(store, HUMAN, b, c, "related")
    real = MemoryStore._shown_many

    def _without(gone):
        def _read(conn, ids, now):
            out = real(conn, ids, now)
            out.pop(gone, None)
            return out
        return staticmethod(_read)

    monkeypatch.setattr(MemoryStore, "_shown_many", _without(b))
    doc = graph.subgraph(store, HUMAN, a)
    assert [n["id"] for n in doc["nodes"]] == [a, c]
    assert [(e["source"], e["target"]) for e in doc["links"]] == [(a, c)]
    monkeypatch.setattr(MemoryStore, "_shown_many", _without(a))
    with pytest.raises(MemoryNotFound, match="No memory with that id"):
        graph.subgraph(store, HUMAN, a)


def test_the_walk_still_writes_nothing(store, clock):
    agent = _run("r1")
    hub = _personal(store, HUMAN, "Read-only hub fact.")
    cand = _personal(store, agent, "Read-only candidate.")
    graph.link(store, HUMAN, hub, cand, "supports")
    clock.advance(days=35)
    with _statements(store) as sent:
        graph.subgraph(store, HUMAN, hub, depth=3, include_retired=True)
        graph.subgraph(store, agent, hub)
    assert sent and all(s.lstrip().upper().startswith("SELECT") for s in sent), sent
    with memory_database.engine().connect() as c:
        from backend import db

        row = c.execute(sa.select(db.memory_entries).where(db.memory_entries.c.id == cand)).one()
    assert (row.status, row.last_used_at, row.retired_at) == ("inferred", None, None)

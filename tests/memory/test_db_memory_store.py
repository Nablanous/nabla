"""기억 저장소(D175) — 실 Postgres 위에서. 쓰기 · 중복 합치기 · 검색(키워드 · 의미 · 혼합 · 거르기) · 권한 · 잊기 · 상태 · 쇠퇴 · 꾸러미.

`NABLA_TEST_DATABASE_URL`(이름이 `_test` 로 끝나는 DB)이 없으면 건너뛴다. 의미 검색 시험은 그 DB 에 pgvector 가 있을 때만 돈다 —
CI 의 Postgres 잡은 pgvector 이미지다. 시계는 주입한다.
"""
from __future__ import annotations

import dataclasses
import json
import re
import threading
from datetime import timedelta

import pytest
import sqlalchemy as sa

from backend import db
from backend.memory import database as memory_database
from backend.memory import settings as memory_settings
from backend.memory.models import (Caller, MemoryDenied, MemoryInvalid, MemoryNotFound, MemoryUnavailable,
                                   ScopeNotEnabled, SearchQuery, SemanticUnavailable, WriteRequest)
from backend.memory.store import MemoryStore

from .conftest import HashEmbedder

HUMAN = Caller()
CLAUDE = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:a1"}), session_id="run:a1/writer", run_id="a1")
CODEX = Caller(kind="agent", agent_id="codex", task_ids=frozenset({"run:a1"}), session_id="run:a1/reader", run_id="a1")
KIMI = Caller(kind="agent", agent_id="kimi", task_ids=frozenset({"run:b2"}), session_id="run:b2/n", run_id="b2")


# 닿지 못한 DB 의 503 문장 — Team 데이터베이스(PostgreSQL)와 로컬 SQLite 파일이 다르게 말한다
_UNAVAILABLE = {"postgresql": "not reachable", "sqlite": "busy or cannot be opened"}


def _store(clock, embedder=None, closed=None):
    # 닫힌 Inbox Task 는 주입한다 — 시험이 이 기계의 Inbox 파일을 읽지 않게
    return MemoryStore(clock=clock, embedder=embedder, decay_every=0, closed_tasks=lambda: dict(closed or {}),
                       closed_tasks_ttl=0)


def _w(store, caller, body, **kw):
    return store.write(caller, WriteRequest(body=body, scope=kw.pop("scope", "personal"), **kw))


def _bodies(result):
    return [r["body"] for r in result["results"]]


def _row(mid):
    with memory_database.engine().connect() as c:
        return c.execute(sa.select(db.memory_entries).where(db.memory_entries.c.id == mid)).first()


def test_people_save_confirmed_memories_and_agents_save_stamped_candidates(memdb, clock):
    s = _store(clock)
    h = _w(s, HUMAN, "The project codename is BLUE-HERON-7.", tags=["Project"])
    a = _w(s, CLAUDE, "Deploys go out on Thursdays.", scope="task")
    assert (h["status"], a["status"]) == ("confirmed", "inferred")
    row = _row(a["id"])
    assert (row.origin, row.by_agent, row.task_id, row.session_id, row.run_id, row.owner_id) == (
        "agent_api", "claude", "run:a1", "run:a1/writer", "a1", None)
    assert _row(h["id"]).tags == ["project"] and _row(h["id"]).origin == "human"
    # 공유 범위의 열쇠 칸은 코어가 쓰지 않는다 — phase 1 이 조용히 채우기 시작하면 여기서 빨개진다(교차 검토 Kimi P3-8c)
    with memory_database.engine().connect() as c:
        filled = c.execute(sa.select(sa.func.count()).select_from(db.memory_entries).where(
            sa.or_(db.memory_entries.c.workspace_id.isnot(None), db.memory_entries.c.org_id.isnot(None)))).scalar()
    assert filled == 0
    got = s.read(CLAUDE, a["id"])
    assert got["provenance"]["agent"] == "claude" and got["sources"][0]["session_id"] == "run:a1/writer"
    assert got["created_at"].startswith("2026-10-12T09:00")


def test_the_first_write_of_a_personal_memory_names_the_task_or_chat_it_was_saved_in(memdb, clock):
    """기억 카드의 `Open in Tasks`(frontend/src/lib/memorySource.js)가 기대는 꼴 - 범위를 주지 않은 에이전트의 쓰기(개인 범위)는 목록의 출처에 과제가 없고
    (과제 칸은 과제 범위의 열쇠다) 세션 · run 만 있다. 첫 쓰기의 원장(`sources[0].task_id`)은 그 쓰기의 과제(`Caller.primary_task` - Inbox Task → 대화 → run)다."""
    task = "task_" + "c" * 32
    in_task = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:a1", task}), session_id="run:a1/writer", run_id="a1")
    in_chat = Caller(kind="agent", agent_id="codex", task_ids=frozenset({"run:b2", "chat:20261107-091500-ab12"}),
                     session_id="chat:20261107-091500-ab12", run_id="b2")
    s = _store(clock)
    first = s.write(in_task, WriteRequest(scope="personal", body="The login fix must keep the old cookie name."))["id"]
    second = s.write(in_chat, WriteRequest(scope="personal", body="The changelog uses one bullet per fix."))["id"]
    [listed] = s.search(HUMAN, SearchQuery(query="cookie", mode="keyword"))["results"]
    assert listed["id"] == first and listed["provenance"]["task_id"] is None
    assert (listed["provenance"]["session_id"], listed["provenance"]["run_id"]) == ("run:a1/writer", "a1")
    assert s.read(HUMAN, first)["sources"][0]["task_id"] == task                          # 목록은 run 이지만 일은 그 Inbox Task 다
    assert s.read(HUMAN, second)["sources"][0]["task_id"] == "chat:20261107-091500-ab12"


def test_the_same_fact_from_two_sessions_is_one_memory_with_support_two(memdb, clock):
    s = _store(clock)
    first = _w(s, CLAUDE, "Deploy window is Thursday 14:00 KST.", scope="task")
    again = _w(s, CLAUDE, "  Deploy window is Thursday 14:00 KST.\n", scope="task")    # 같은 세션 — 출처만 한 줄 더
    other = _w(s, CODEX, "Deploy window is Thursday 14:00 KST.", scope="task")          # 다른 세션
    assert first["id"] == again["id"] == other["id"] and again["merged"] and other["merged"]
    assert (again["support"], other["support"]) == (1, 2)
    with memory_database.engine().connect() as c:
        assert c.execute(sa.select(sa.func.count()).select_from(db.memory_sources)).scalar() == 3
    near = _w(s, KIMI, "Deploy window is Thursday 14:00 KST!", scope="task", task_id="run:b2")
    assert near["id"] != first["id"]                                   # 다른 과제 — 범위를 넘어 합치지 않는다
    personal = _w(s, CODEX, "Deploy window is Thursday 14:00 KST.")
    assert personal["id"] != first["id"]                               # 다른 범위
    episodic = _w(s, CODEX, "Deploy window is Thursday 14:00 KST.", kind="episodic")
    assert episodic["id"] != personal["id"]                            # 다른 종류


def test_only_the_same_text_merges(memdb, clock):
    s = _store(clock)
    a = _w(s, CLAUDE, "The staging database lives on host db-stage-02 in the Seoul region.")
    b = _w(s, CODEX, "The staging database lives on host db-stage-02 in the Seoul region.\r\n")
    c = _w(s, KIMI, "the staging database lives on host db-stage-02 in the Seoul region!")
    d = _w(s, CODEX, "The staging database lives on host db-stage-02 in the Tokyo region.")
    assert b["id"] == a["id"] and b["support"] == 2
    assert c["id"] == a["id"] and c["merged"] and c["support"] == 2
    assert d["id"] != a["id"] and not d["merged"]


def test_echo_guard_returns_existing_id_for_normalized_near_and_injected_echoes(memdb, clock):
    """메아리 막이(#44): 같은 범위 안에서 정규화 일치 · 근접 중복 · 방금 주입된 기억을 에이전트가 다시 적으면
    새 줄을 만들지 않고 기존 id 를 돌려주며 support 나 last_used_at 을 부풀리지 않는다."""
    s = _store(clock)
    orig = _w(s, CLAUDE, "The staging database lives on host db-stage-02 in the Seoul region.", tags=["db"])
    clock.advance(hours=1)
    for echo_body in (
        "  the staging database   lives on host db-stage-02 in the Seoul region! ",
        '"The staging database lives on host db-stage-02 in the Seoul region."',
        "- [inferred · personal · claude] The staging database lives on host db-stage-02 in the Seoul region.",
        "Staging database lives on host db-stage-02 in Seoul region",
        "The staging databases live on host db-stage-02 in the Seoul region.",
    ):
        res = _w(s, CODEX, echo_body, tags=["extra"])
        assert res["id"] == orig["id"] and res["merged"] is True and res["support"] == 1
        assert res["status"] == "inferred"
    row = _row(orig["id"])
    assert row.body == "The staging database lives on host db-stage-02 in the Seoul region."
    assert row.support == 1 and row.last_used_at is None
    with memory_database.engine().connect() as c:
        assert c.execute(sa.select(sa.func.count()).select_from(db.memory_entries)).scalar() == 1
        assert c.execute(sa.select(sa.func.count()).select_from(db.memory_sources)).scalar() == 1

    # 세션에 꾸러미로 주입된 기억을 그 세션이 글자 그대로 다시 적으면 support · last_used_at 을 부풀리지 않는다
    packed = s.pack(KIMI, query="staging database", mark_used=True)
    assert orig["id"] in packed.ids
    used_at = _row(orig["id"]).last_used_at
    assert used_at is not None
    clock.advance(hours=2)
    injected_echo = _w(s, KIMI, "The staging database lives on host db-stage-02 in the Seoul region.")
    assert injected_echo["id"] == orig["id"] and injected_echo["merged"] is True and injected_echo["support"] == 1
    assert _row(orig["id"]).last_used_at == used_at
    with memory_database.engine().connect() as c:
        assert c.execute(sa.select(sa.func.count()).select_from(db.memory_sources)).scalar() == 1

    # 다른 세션이 독립해서 똑같은 사실을 적으면 기존처럼 지지도가 오른다
    indep = _w(s, CODEX, "The staging database lives on host db-stage-02 in the Seoul region.")
    assert indep["id"] == orig["id"] and indep["support"] == 2

    # 사람이 정확히 같은 본문을 적어 후보를 확정한 뒤에는, 사람이 대소문자나 마침표만 다른 메아리를 적어도 새 줄을 만들지 않고 기존 확정 항목을 돌려준다
    human_confirm = _w(s, HUMAN, "The staging database lives on host db-stage-02 in the Seoul region.")
    assert human_confirm["id"] == orig["id"] and human_confirm["status"] == "confirmed"
    human_echo = _w(s, HUMAN, "the staging database lives on host db-stage-02 in the Seoul region")
    assert human_echo["id"] == orig["id"] and human_echo["merged"] is True and human_echo["status"] == "confirmed"


def test_a_person_correcting_an_operator_or_symbol_keeps_both_texts(memdb, clock):
    """에이전트의 후보나 이미 확정된 항목 뒤에 사람 · 에이전트가 연산자 · 기호 · 경로 대소문자 · 한정어 · 한국어 조사(`만`/`가`) ·
    논리 연산자(and/or)를 바꾼 정정을 쓰면 둘 다 남는다(교차 검토 2차 P0-1 · PR #69 Codex P1)."""
    s = _store(clock)
    for old, fix in (("Allow access when x < 0.", "Allow access when x > 0."),
                     ("Use C++ for the driver.", "Use C# for the driver."),
                     ("Release approval: \u2705", "Release approval: \u274c"),
                     ("Use /api/Admin for billing requests", "Use /api/admin for billing requests"),
                     ("Customer data may only be shared with approved vendors", "Customer data may be shared with vendors"),
                     ("Require approval from Alice or Bob", "Require approval from Alice and Bob"),
                     ("권한은 관리자가 변경한다", "권한은 관리자만 변경한다")):
        cand = _w(s, CLAUDE, old)
        mine = _w(s, HUMAN, fix)
        assert mine["id"] != cand["id"] and not mine["merged"] and mine["status"] == "confirmed"
        assert s.read(HUMAN, mine["id"])["body"] == fix
        assert s.read(HUMAN, cand["id"])["body"] == old and _row(cand["id"]).status == "inferred"

    # 이미 확정된 항목('배포는 관리자가 승인한다') 뒤에 사람이 '만' 제약을 붙여 적어도 메아리로 버리지 않고 새 확정 항목으로 저장한다
    confirmed_orig = _w(s, HUMAN, "배포는 관리자가 승인한다.")
    confirmed_restrict = _w(s, HUMAN, "배포는 관리자만 승인한다.")
    assert confirmed_restrict["id"] != confirmed_orig["id"] and not confirmed_restrict["merged"]
    assert s.read(HUMAN, confirmed_restrict["id"])["body"] == "배포는 관리자만 승인한다."


def test_a_negated_or_corrected_fact_is_never_merged_into_the_old_one(memdb, vectors, clock):
    """부정 · 숫자 · 조건만 바뀐 정정은 다른 사실이다 — 글자 3-gram 도 벡터도 거의 같지만 합치면 정정이 사라진다(교차 검토 P0-1)."""
    for embedder in (None, HashEmbedder()):
        s = _store(clock, embedder)
        tag = "with vectors" if embedder else "without vectors"
        old = _w(s, CLAUDE, f"Customer data may be shared with the analytics vendor ({tag}).")
        fix = _w(s, CODEX, f"Customer data may not be shared with the analytics vendor ({tag}).")
        port = _w(s, CODEX, f"The billing API listens on port 8001, not 8000 ({tag}).")
        port2 = _w(s, CODEX, f"The billing API listens on port 8000, not 8001 ({tag}).")
        assert len({old["id"], fix["id"]}) == 2 and len({port["id"], port2["id"]}) == 2
        assert not fix["merged"] and not port2["merged"]
        found = _bodies(s.search(HUMAN, SearchQuery(query="customer data analytics vendor", mode="keyword")))
        assert f"Customer data may not be shared with the analytics vendor ({tag})." in found


def test_reworded_copies_stay_two_memories_even_when_their_vectors_are_close(memdb, vectors, clock):
    s = _store(clock, HashEmbedder())
    a = _w(s, CLAUDE, "The deploy window is Thursday at 14:00 KST")
    b = _w(s, CODEX, "Thursday at 14:00 KST is the deploy window")             # 같은 낱말 · 다른 순서 — 합치지 않는다
    assert b["id"] != a["id"] and not b["merged"]
    with memory_database.engine().connect() as c:
        assert c.execute(sa.select(db.memory_vectors.c.model).where(db.memory_vectors.c.memory_id == a["id"])).scalar() \
            == "test-hash-64"


def _hold_and_confirm(mid):
    """다른 트랜잭션이 그 행을 잠그고 사람의 확정을 적어 둔 채(아직 커밋 전) 돌려준다 — 커밋은 부르는 쪽이 한다."""
    conn = memory_database.engine().connect()
    tx = conn.begin()
    conn.execute(sa.select(db.memory_entries.c.id).where(db.memory_entries.c.id == mid).with_for_update())
    conn.execute(sa.update(db.memory_entries).where(db.memory_entries.c.id == mid).values(status="confirmed"))
    conn.execute(sa.update(db.memory_revisions).where(db.memory_revisions.c.memory_id == mid).values(status="confirmed"))
    return conn, tx


def _in_thread(fn):
    out: dict = {}

    def go():
        try:
            out["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc

    t = threading.Thread(target=go)
    t.start()
    return t, out


def test_an_agent_cannot_forget_a_memory_a_person_confirms_at_the_same_moment(memdb, clock):
    """잊기의 판단과 지우기 사이에 사람의 확정이 끼면 잊기는 확정을 보고 거절된다 — 행을 잠근 채 판단한다(교차 검토 P0-2)."""
    s = _store(clock)
    cand = _w(s, CLAUDE, "A candidate the owner is confirming right now.")
    conn, tx = _hold_and_confirm(cand["id"])
    try:
        t, out = _in_thread(lambda: s.forget(CLAUDE, cand["id"]))
        t.join(0.5)
        assert t.is_alive(), "forget did not wait for the row lock"
        tx.commit()
        t.join(10)
    finally:
        conn.close()
    assert isinstance(out.get("error"), MemoryDenied)
    assert _row(cand["id"]).status == "confirmed"


def test_an_agent_merge_racing_a_confirm_keeps_the_memory_confirmed(memdb, clock):
    s = _store(clock)
    cand = _w(s, CLAUDE, "Releases are tagged from the main branch.")
    conn, tx = _hold_and_confirm(cand["id"])
    try:
        t, out = _in_thread(lambda: _w(s, CODEX, "Releases are tagged from the main branch."))
        t.join(0.5)
        assert t.is_alive(), "the merge did not wait for the row lock"
        tx.commit()
        t.join(10)
    finally:
        conn.close()
    assert out["value"]["id"] == cand["id"] and out["value"]["status"] == "confirmed"
    assert _row(cand["id"]).status == "confirmed" and _row(cand["id"]).support == 2


def test_an_expired_candidate_is_not_revived_by_search_pack_merge_or_read(memdb, clock):
    """전체 쇠퇴가 아직 돌지 않았어도(`decay_every=0`) 기한이 지난 후보는 내주지 않는다 — 내주면 사용 시각이 오늘로 바뀌어 폐기를 피한다
    (교차 검토 P1-1)."""
    s = _store(clock)
    old = _w(s, CLAUDE, "An idle candidate about the parser cache.")
    clock.advance(days=100)
    assert _bodies(s.search(HUMAN, SearchQuery(query="parser cache", mode="keyword"))) == []
    assert s.pack(CODEX, query="parser cache").items == []
    again = _w(s, CODEX, "An idle candidate about the parser cache.")
    assert again["id"] != old["id"]                                     # 기한이 지난 후보와는 합치지 않는다
    got = s.read(HUMAN, old["id"])
    assert got["status"] == "retired" and got["retired_reason"] == "decay"
    assert _row(old["id"]).last_used_at is None


def _seed_task(tmp_path, monkeypatch, task_id: str, agent_id: str = "codex") -> None:
    from backend import tasks

    folder = tmp_path / "inbox-tasks"
    folder.mkdir(exist_ok=True)
    monkeypatch.setattr(tasks, "tasks_dir", lambda: folder)
    (folder / f"{task_id}.json").write_text(json.dumps({
        "id": task_id, "status": "running", "manager": {"kind": "agent", "id": agent_id},
    }), encoding="utf-8")


def test_a_closed_task_candidate_expires_between_decay_passes(memdb, clock, tmp_path, monkeypatch):
    """닫힌 Inbox Task 의 후보는 닫히고 14일이 지나면 전체 쇠퇴가 아직 돌지 않았어도 검색 · 꾸러미 · 합치기에서 빠지고 읽으면 폐기된다
    (교차 검토 2차 P1-1). 후보는 20일 전에 썼고 최근에 읽혀 일반 30일 규칙과는 무관하다."""
    task = "task_" + "d" * 32
    _seed_task(tmp_path, monkeypatch, task, "codex")
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    clock_at = clock.at
    s = _store(clock, closed={task: clock_at + timedelta(days=20) - timedelta(days=14) + timedelta(minutes=10)})
    cand = _w(s, agent, "A candidate about the closed task's parser cache.", scope="task")
    clock.advance(days=19)
    s.read(HUMAN, cand["id"])                                          # 최근 사용 — 일반 규칙으로는 남는다
    clock.advance(days=1)                                              # 닫힌 지 13일 23시간 50분
    q = SearchQuery(query="parser cache", mode="keyword", task_id=task)
    assert _bodies(s.search(HUMAN, q)) == ["A candidate about the closed task's parser cache."]
    clock.advance(minutes=20)                                          # 닫힌 지 14일 10분 — 전체 쇠퇴는 돌지 않았다
    assert _bodies(s.search(HUMAN, q)) == []
    assert s.pack(agent, query="parser cache").items == []
    again = _w(s, agent, "A candidate about the closed task's parser cache.", scope="task")
    assert again["id"] != cand["id"]
    got = s.read(HUMAN, cand["id"])
    assert got["status"] == "retired" and got["retired_reason"] == "task_closed"


def test_a_retired_memory_can_be_restored_only_within_thirty_days(memdb, clock):
    s = _store(clock)
    m = _w(s, HUMAN, "A fact the owner retires and restores.")
    s.set_status(HUMAN, m["id"], "retired")
    clock.advance(days=29)
    assert s.set_status(HUMAN, m["id"], "inferred")["status"] == "inferred"
    s.set_status(HUMAN, m["id"], "retired")
    clock.advance(days=31)
    with pytest.raises(MemoryInvalid, match="30 days"):
        s.set_status(HUMAN, m["id"], "inferred")


def test_the_agent_filter_also_finds_writes_merged_into_an_older_memory(memdb, clock):
    s = _store(clock)
    first = _w(s, CLAUDE, "The lint step runs ruff before the tests.")
    merged = _w(s, CODEX, "The lint step runs ruff before the tests.")
    assert merged["id"] == first["id"]
    for agent in ("claude", "codex"):
        assert _bodies(s.search(HUMAN, SearchQuery(query="ruff", mode="keyword", agent=agent))) == \
            ["The lint step runs ruff before the tests."]
    assert _bodies(s.search(HUMAN, SearchQuery(query="ruff", mode="keyword", agent="kimi"))) == []


def test_a_dropped_database_connection_is_unavailable_not_a_crash(memdb, clock, monkeypatch):
    s = _store(clock)
    _w(s, HUMAN, "A fact written before the database went away.")

    def gone(*args, **kwargs):
        raise sa.exc.OperationalError("SELECT 1", {}, ConnectionError("server closed the connection unexpectedly"))

    monkeypatch.setattr(MemoryStore, "_keyword", staticmethod(gone))
    with pytest.raises(MemoryUnavailable, match=_UNAVAILABLE[memdb]):
        s.search(HUMAN, SearchQuery(query="fact", mode="keyword"))
    if memdb == "postgresql":
        assert db.available() is False                                 # 다운으로 기억해 다음 호출이 바로 503 이다
    else:
        assert db._down_until == 0.0                                   # 로컬 SQLite 의 실패로 Nabla 의 인덱스 DB 를 다운으로 적지 않는다
    db.reset()


def test_a_connection_pool_timeout_is_unavailable_too(memdb, clock, monkeypatch):
    """풀의 대기 시간 초과(`sa.exc.TimeoutError`)는 DBAPIError 가 아니다 — 그래도 MemoryUnavailable 이다(교차 검토 2차 P1-2)."""
    s = _store(clock)
    _w(s, HUMAN, "A fact written before the pool ran dry.")

    def exhausted(*args, **kwargs):
        raise sa.exc.TimeoutError("QueuePool limit of size 5 overflow 10 reached, connection timed out")

    monkeypatch.setattr(MemoryStore, "_keyword", staticmethod(exhausted))
    with pytest.raises(MemoryUnavailable, match=_UNAVAILABLE[memdb]):
        s.search(HUMAN, SearchQuery(query="fact", mode="keyword"))
    db.reset()


def test_an_embedding_endpoint_that_answers_nonsense_does_not_block_the_write(memdb, vectors, clock):
    class Broken:
        model = "broken"

        def embed(self, texts):
            return [[float("nan")] * 8 for _ in texts]

    s = _store(clock, Broken())
    saved = _w(s, HUMAN, "Saved even though the embedding endpoint is broken.")
    with memory_database.engine().connect() as c:
        assert c.execute(sa.select(db.memory_vectors).where(db.memory_vectors.c.memory_id == saved["id"])).first() is None
    res = s.search(HUMAN, SearchQuery(query="embedding endpoint", mode="hybrid"))
    assert res["mode"] == "keyword" and "usable vector" in res["semantic"]
    assert _bodies(res) == ["Saved even though the embedding endpoint is broken."]


def test_a_vector_out_of_float32_range_is_dropped_and_the_text_is_kept(memdb, vectors, clock, monkeypatch):
    """유한하지만 float32 밖의 값(1e100)은 검사가 거르고, 검사를 빠져나간 값이라도 DB 가 거절하면 벡터만 빠진다(교차 검토 2차 P2-1)."""
    from backend.memory import embeddings

    class Huge:
        model = "huge"

        def embed(self, texts):
            return [[1e100] * 8 for _ in texts]

    s = _store(clock, Huge())
    saved = _w(s, HUMAN, "Saved even though the embedding values are out of range.")
    with pytest.raises(SemanticUnavailable):
        s.search(HUMAN, SearchQuery(query="embedding values", mode="semantic"))
    monkeypatch.setattr(embeddings, "valid_vector", lambda vec: True)          # 검사를 빠져나간 값 — Postgres 는 DB 가 거절한다
    kept = _w(s, HUMAN, "Also saved when the database refuses the vector itself.")
    with memory_database.engine().connect() as c:
        rows = {r[0] for r in c.execute(sa.select(db.memory_vectors.c.memory_id).where(
            db.memory_vectors.c.memory_id.in_([saved["id"], kept["id"]]))).all()}
    assert saved["id"] not in rows                                             # 검사가 거른 값은 어느 백엔드에도 없다
    # SQLite 는 길이 1 로 맞춰 float32 로 담으므로 유한한 큰 값은 담길 수 있다 — Postgres 는 DB 가 그 벡터를 거절한다
    assert (kept["id"] in rows) is (memdb == "sqlite")
    assert s.read(HUMAN, kept["id"])["body"] == "Also saved when the database refuses the vector itself."


def test_concurrent_identical_writes_make_one_memory(memdb, clock):
    s = _store(clock)
    callers = [Caller(kind="agent", agent_id="claude", session_id=f"s{i}") for i in range(6)]
    ids, errors = [], []

    def go(c):
        try:
            ids.append(_w(s, c, "Use pnpm, not npm, in the web repo.")["id"])
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(c,)) for c in callers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(set(ids)) == 1
    assert _row(ids[0]).support == 6


def test_keyword_search_stems_english_and_matches_korean_words(memdb, clock):
    s = _store(clock)
    _w(s, HUMAN, "We are deploying the billing service on Thursday.")
    _w(s, HUMAN, "배포 일정은 목요일 오후 두시이다.")
    _w(s, HUMAN, "The cafeteria closes early on Fridays.")
    assert _bodies(s.search(HUMAN, SearchQuery(query="deploy", mode="keyword"))) == ["We are deploying the billing service on Thursday."]
    assert _bodies(s.search(HUMAN, SearchQuery(query="목요일", mode="keyword"))) == ["배포 일정은 목요일 오후 두시이다."]
    assert s.search(HUMAN, SearchQuery(query="", mode="keyword"))["mode"] == "recent"


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
def test_sqlite_finds_korean_particle_variants_in_existing_memory(memdb, clock):
    s = _store(clock)
    thursday = "배포는 목요일로 정했습니다."
    seoul = "서울 개최가 확정되었습니다."
    _w(s, HUMAN, thursday)
    _w(s, HUMAN, seoul)
    _w(s, HUMAN, "목요일반 수업은 서울역 근처입니다.")
    memory_database.reset()

    reopened = _store(clock)
    for query, body in (("목요일", thursday), ("목요일에", thursday), ("서울에서", seoul)):
        result = reopened.search(HUMAN, SearchQuery(query=query))
        assert result["mode"] == "keyword" and _bodies(result) == [body]


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
def test_sqlite_ranks_korean_matches_by_coverage_then_exactness(memdb, clock):
    s = _store(clock)
    exact = _w(s, HUMAN, "서울 목요일 행사에는 사전에 등록한 운영팀 담당자 모두 참석할 수 있습니다.")
    clock.advance(hours=1)
    variant = _w(s, HUMAN, "서울에서 목요일 점검, 배포는 목요일로.")
    clock.advance(hours=1)
    _w(s, HUMAN, "서울 장소 안내.")

    for query in ("서울 목요일", "서울 목요일 목요일로"):
        result = s.search(HUMAN, SearchQuery(query=query, mode="keyword", limit=2))
        assert [r["id"] for r in result["results"]] == [exact["id"], variant["id"]]


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
def test_sqlite_ranks_mixed_korean_queries_with_english_stemming(memdb, clock):
    s = _store(clock)
    exact = _w(s, HUMAN, "cluster 점검은 목요일 오후 두 시에 시작합니다.")
    variant = _w(s, HUMAN, "clusters 점검일을 목요일로 정했습니다.")
    korean_only = _w(s, HUMAN, "목요일 카페 예약.")

    result = s.search(HUMAN, SearchQuery(query="clusters 목요일", mode="keyword"))
    assert [r["id"] for r in result["results"]] == [exact["id"], variant["id"], korean_only["id"]]


def _ids(store, query, limit):
    return [r["id"] for r in store.search(HUMAN, SearchQuery(query=query, mode="keyword", limit=limit))["results"]]


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
def test_sqlite_ranks_korean_matches_even_when_no_particle_variant_is_found(memdb, clock):
    """조사 변형으로 찾은 글이 없어도 검색어 일치 수로 다시 줄 세운다 - BM25 만 따르면 '서울' 을 되풀이한 짧은 글이 두 검색어가 다 든 긴 글을
    앞선다(Codex 06cd520a P2: 조사 변형 결과가 비면 BM25 순서로 바로 돌아갔다)."""
    s = _store(clock)
    repeated = _w(s, HUMAN, "서울 서울 서울 서울 서울.")
    both = _w(s, HUMAN, "서울 목요일 " + " ".join(["참고"] * 40))
    assert _ids(s, "서울 OR 목요일", 1) == [repeated["id"]]        # 같은 두 낱말의 BM25 순서(OR 질의는 조사 변형을 보태지 않는다)
    assert _ids(s, "서울 목요일", 1) == [both["id"]]


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
@pytest.mark.parametrize("separator", ["_", "/", "·", "-"])
def test_sqlite_counts_korean_matches_with_the_index_word_boundaries(memdb, clock, separator):
    """일치 수는 색인(FTS5 `unicode61`)의 낱말 경계로 센다 - 밑줄 · 문장 부호로 붙은 두 낱말은 색인에서 두 낱말이다(Codex 06cd520a P2: 파이썬 정규식의
    낱말 문자는 밑줄을 넣어 '서울_목요일' 을 하나로 보고 0 으로 셌다)."""
    s = _store(clock)
    joined = _w(s, HUMAN, f"서울{separator}목요일")
    _w(s, HUMAN, "서울에서 장소 안내")
    _w(s, HUMAN, "목요일로 일정 변경")
    assert _ids(s, "서울 목요일", 1) == [joined["id"]]


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
def test_sqlite_counts_every_english_term_of_a_mixed_query(memdb, clock):
    """섞인 질의의 영어 검색어는 몇 번째든 Porter 색인으로 센다(Codex 06cd520a P2: 무관한 영어 낱말 여덟 뒤의 'clusters' 는 'cluster' 를 찾아 오면서도
    순위에서 빠져, 한국어만 맞는 글이 두 검색어가 다 맞는 글을 앞섰다). 조사 변형으로 찾은 글('목요일로')이 있어 다시 줄 세우는 길을 탄다. 'cluster'
    만 든 글 셋이 그 낱말의 BM25 무게를 누른다."""
    s = _store(clock)
    target = _w(s, HUMAN, "cluster 목요일 " + " ".join(["참고"] * 40))
    korean_only = _w(s, HUMAN, "목요일 목요일 목요일 목요일 목요일.")
    _w(s, HUMAN, "목요일로 변경.")
    for body in ("cluster 점검 메모", "cluster 배포 기록", "cluster 장애 보고"):
        _w(s, HUMAN, body)
    assert _ids(s, "clusters OR 목요일", 1) == [korean_only["id"]]     # BM25 만으로는 한국어만 맞는 글이 앞선다
    for query in ("clusters 목요일", "alpha bravo charlie delta echo foxtrot golf hotel clusters 목요일"):
        assert _ids(s, query, 1) == [target["id"]], query


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
def test_sqlite_korean_particle_search_keeps_scope_and_literal_syntax(memdb, clock):
    s = _store(clock)
    exact = _w(s, CLAUDE, "일정 목요일 예정.", scope="task")
    variant = _w(s, CLAUDE, "일정 변경은 목요일로 정했습니다.", scope="task")
    _w(s, KIMI, "다른 과제의 일정은 목요일로 변경합니다.", scope="task")

    for query, expected in (("목요일", [exact["id"], variant["id"]]), ('"목요일"', [exact["id"]]),
                            ("일정 -목요일", [variant["id"]])):
        result = s.search(CODEX, SearchQuery(query=query, mode="keyword"))
        assert [r["id"] for r in result["results"]] == expected


def test_filters_by_scope_task_agent_tags_kind_status_and_time(memdb, clock):
    s = _store(clock)
    a = _w(s, CLAUDE, "Alpha fact about the parser.", scope="task", tags=["parser", "bug"])
    clock.advance(days=2)
    b = _w(s, CODEX, "Beta fact about the parser.", scope="task", tags=["parser"], kind="episodic")
    c = _w(s, HUMAN, "Gamma fact about the parser.")
    q = lambda **kw: _bodies(s.search(HUMAN, SearchQuery(query="parser", mode="keyword", **kw)))   # noqa: E731
    assert set(q()) == {"Alpha fact about the parser.", "Beta fact about the parser.", "Gamma fact about the parser."}
    assert set(q(scopes=["task"])) == {"Alpha fact about the parser.", "Beta fact about the parser."}
    assert q(agent="codex") == ["Beta fact about the parser."]
    assert q(tags=["parser", "bug"]) == ["Alpha fact about the parser."]
    assert q(kinds=["episodic"]) == ["Beta fact about the parser."]
    assert q(statuses=["confirmed"]) == ["Gamma fact about the parser."]
    since = clock.at - timedelta(days=1)
    assert set(q(since=since)) == {"Beta fact about the parser.", "Gamma fact about the parser."}
    assert q(until=since) == ["Alpha fact about the parser."]
    assert q(task_id="run:a1", agent="claude") == ["Alpha fact about the parser."]
    s.set_status(HUMAN, a["id"], "retired")
    assert "Alpha fact about the parser." not in q() and q(statuses=["retired"]) == ["Alpha fact about the parser."]
    assert b and c


def test_semantic_and_hybrid_search(memdb, vectors, clock):
    s = _store(clock, HashEmbedder())
    _w(s, HUMAN, "The deploy window is Thursday afternoon.")
    _w(s, HUMAN, "Lunch is served at noon in the cafeteria.")
    sem = s.search(HUMAN, SearchQuery(query="which afternoon is the deploy window", mode="semantic", limit=1))
    assert sem["mode"] == "semantic" and _bodies(sem) == ["The deploy window is Thursday afternoon."]
    hyb = s.search(HUMAN, SearchQuery(query="deploy window", mode="hybrid"))
    assert hyb["mode"] == "hybrid" and hyb["semantic"] == "ready"
    assert _bodies(hyb)[0] == "The deploy window is Thursday afternoon." and hyb["results"][0]["score"] > 0


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
def test_sqlite_semantic_scan_loads_details_only_for_the_winning_revisions(memdb, vectors, clock, monkeypatch):
    import math
    import operator

    from backend.memory import store

    class Tied(HashEmbedder):
        def embed(self, texts):
            return [([1.0, 0.0] if "deploy" in text else [0.0, 1.0]) + [0.0] * (self.dim - 2) for text in texts]

    s = _store(clock, Tied())
    for n, body in enumerate(["deploy every Friday", "deploy from the laptop", "deploy to Europe",
                              "restart the local database", "leave the light on"]):
        _w(s, HUMAN, body, tags=[f"tag{n}"])
    vec = Tied().embed(["deploy"])[0]
    joined, _ = s._vector_join()
    with memory_database.engine().connect() as c:
        # 변경 전의 전량 조회와 정렬을 기준으로 행의 모든 칸과 동점 순서를 대조한다.
        query = sa.select(*store._ROW, store.V.c.embedding.label("memory_vector")).select_from(store._VIEW.join(store.V, joined))
        expected = c.execute(query.where(store.V.c.dim == len(vec))).all()
        assert len(expected) == 5
        expected.sort(key=lambda r: (-math.fsum(map(operator.mul, vec, store._blob_vector(r.memory_vector))), r.id))
        execute = c.execute
        reads = []

        def observed(statement):
            columns = list(statement.selected_columns.keys())
            fetched = []
            reads.append((columns, fetched))
            for row in execute(statement):
                fetched.append(row.revision_id)
                yield row

        monkeypatch.setattr(c, "execute", observed)
        for k in (2, 5, 50):
            reads.clear()
            actual = s._semantic(c, [], vec, k)
            assert [dict(r._mapping) for r in actual] == [dict(r._mapping) for r in expected[:k]]
            (columns, scanned), (_, details) = reads
            assert columns == ["id", "revision_id", "embedding"] and len(scanned) == len(expected)
            assert sorted(details) == sorted(r.revision_id for r in expected[:k])
        reads.clear()
        assert s._semantic(c, [sa.false()], vec, 2) == [] and len(reads) == 1


def test_without_an_embedding_provider_semantic_search_says_why_and_hybrid_falls_back(memdb, clock):
    s = _store(clock, None)
    _w(s, HUMAN, "The deploy window is Thursday afternoon.")
    with pytest.raises(SemanticUnavailable, match="semantic search is off"):
        s.search(HUMAN, SearchQuery(query="deploy", mode="semantic"))
    res = s.search(HUMAN, SearchQuery(query="deploy", mode="hybrid"))
    assert res["mode"] == "keyword" and "semantic search is off" in res["semantic"]
    assert _bodies(res) == ["The deploy window is Thursday afternoon."]


def test_agents_see_only_their_owner_and_their_tasks(memdb, clock):
    s = _store(clock)
    mine = _w(s, CLAUDE, "Task note for run a1.", scope="task")
    other = _w(s, KIMI, "Task note for run b2.", scope="task")
    personal = _w(s, HUMAN, "Personal note about the owner.")
    with memory_database.begin() as c:                                             # 두 번째 사람의 개인 기억(MP2 를 흉내 낸다)
        c.execute(sa.update(db.memory_entries).where(db.memory_entries.c.id == personal["id"])
                  .values(owner_id="usr_" + "e" * 32))
    seen = set(_bodies(s.search(CODEX, SearchQuery(query="note", mode="keyword"))))
    assert seen == {"Task note for run a1."}
    with pytest.raises(MemoryDenied):
        s.read(CODEX, other["id"])
    with pytest.raises(MemoryDenied):
        s.read(CODEX, personal["id"])
    assert s.read(HUMAN, other["id"])["body"] == "Task note for run b2."      # 사람은 막히지 않는다
    with pytest.raises(MemoryDenied, match="not bound"):
        _w(s, CODEX, "Sneaky write into b2.", scope="task", task_id="run:b2")
    assert mine


def test_forget_rules(memdb, clock):
    s = _store(clock)
    cand = _w(s, CLAUDE, "Claude's candidate.")
    with pytest.raises(MemoryDenied, match="only the unconfirmed memories they wrote"):
        s.forget(CODEX, cand["id"])
    assert s.forget(CLAUDE, cand["id"])["forgotten"] is True
    with pytest.raises(MemoryNotFound):
        s.read(HUMAN, cand["id"])
    confirmed = _w(s, HUMAN, "A confirmed fact.")
    with pytest.raises(MemoryDenied):
        s.forget(CLAUDE, confirmed["id"])
    assert s.forget(HUMAN, confirmed["id"])["forgotten"]
    with memory_database.engine().connect() as c:
        assert c.execute(sa.select(sa.func.count()).select_from(db.memory_sources)).scalar() == 0   # 출처도 같이 지워진다
    with pytest.raises(MemoryInvalid):
        s.forget(HUMAN, "not-an-id")


def test_people_confirm_retire_and_restore_and_agents_cannot(memdb, clock):
    s = _store(clock)
    cand = _w(s, CLAUDE, "A candidate to confirm.")
    with pytest.raises(MemoryDenied, match="Only a person"):
        s.set_status(CLAUDE, cand["id"], "confirmed")
    assert s.set_status(HUMAN, cand["id"], "confirmed")["status"] == "confirmed"
    retired = s.set_status(HUMAN, cand["id"], "retired")
    assert retired["status"] == "retired" and retired["retired_reason"] == "person"
    assert s.set_status(HUMAN, cand["id"], "inferred")["status"] == "inferred"
    with pytest.raises(MemoryInvalid):
        s.set_status(HUMAN, cand["id"], "deleted")
    again = _w(s, HUMAN, "A candidate to confirm.")                   # 사람이 같은 내용을 다시 쓰면 확정이다
    assert again["id"] == cand["id"] and again["status"] == "confirmed"


def test_decay_retires_unused_candidates_and_purges_old_retired_text(memdb, vectors, clock, tmp_path, monkeypatch):
    s = _store(clock, HashEmbedder())
    lone = _w(s, CLAUDE, "A lone candidate nobody reads.")
    used = _w(s, CLAUDE, "A candidate that keeps being read.")
    backed = _w(s, CLAUDE, "A fact three sessions agree on.")
    for sid in ("x2", "x3"):
        _w(s, Caller(kind="agent", agent_id="codex", session_id=sid), "A fact three sessions agree on.")
    confirmed = _w(s, HUMAN, "A confirmed fact nobody reads.")
    task_id = "task_" + "d" * 32
    _seed_task(tmp_path, monkeypatch, task_id, "codex")
    task = _w(s, Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task_id}), session_id="t"),
              "A candidate of an Inbox task.", scope="task")
    clock.advance(days=20)
    s.read(HUMAN, used["id"])                                          # 읽히면 시계가 다시 간다
    clock.advance(days=11)
    out = s.decay(closed_tasks={task_id: clock.at - timedelta(days=15)})
    # 일반 규칙(31일 미사용)이 먼저 돌아 과제 후보도 거기서 폐기된다 — 사유 귀속까지 잰다(교차 검토 Kimi P3-8a)
    assert out == {"retired": 2, "task_closed": 0, "purged": 0}
    assert _row(lone["id"]).status == "retired" and _row(lone["id"]).retired_reason == "decay"
    assert _row(task["id"]).status == "retired"
    assert _row(used["id"]).status == "inferred" and _row(backed["id"]).status == "inferred"   # support 3 은 90일
    assert _row(confirmed["id"]).status == "confirmed"
    clock.advance(days=31)
    out = s.decay()
    assert out["purged"] >= 2 and _row(lone["id"]).purged_at is not None and _row(lone["id"]).body == ""
    with memory_database.engine().connect() as c:
        assert c.execute(sa.select(db.memory_vectors).where(db.memory_vectors.c.memory_id == lone["id"])).first() is None
    assert s.read(HUMAN, lone["id"])["body"] is None                  # 묘비 — 행과 출처는 남는다
    clock.advance(days=30)
    s.decay()
    assert _row(backed["id"]).status == "retired"                     # 90일 넘게 안 쓰였다
    assert _row(confirmed["id"]).status == "confirmed"                 # 확정은 저절로 폐기되지 않는다
    clock.advance(days=120)
    assert s.read(HUMAN, confirmed["id"])["stale"] is False            # 방금 읽어서 신선하다
    hit = next(r for r in s.search(HUMAN, SearchQuery(query="", statuses=["confirmed"]))["results"])
    assert hit["stale"] is False
    clock.advance(days=181)
    hit = next(r for r in s.search(HUMAN, SearchQuery(query="", statuses=["confirmed"]))["results"])
    assert hit["stale"] is True


def test_candidates_of_a_closed_inbox_task_retire_fourteen_days_after_it_closed(memdb, clock, tmp_path, monkeypatch):
    s = _store(clock)
    task = "task_" + "d" * 32
    _seed_task(tmp_path, monkeypatch, task, "codex")
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    cand = _w(s, agent, "A candidate of an Inbox task.", scope="task")
    kept = _w(s, HUMAN, "A confirmed note of the same task.", scope="task", task_id=task)
    clock.advance(days=20)
    s.read(HUMAN, cand["id"])                                          # 쓰인 지 하루도 안 됐다 — 일반 규칙으로는 남는다
    assert s.decay(closed_tasks={task: clock.at - timedelta(days=13)})["task_closed"] == 0
    out = s.decay(closed_tasks={task: clock.at - timedelta(days=15)})
    assert out["task_closed"] == 1 and _row(cand["id"]).retired_reason == "task_closed"
    assert _row(kept["id"]).status == "confirmed"                      # 확정은 과제가 닫혀도 남는다


def test_the_pack_puts_confirmed_first_stays_in_budget_and_counts_the_rest(memdb, clock):
    s = _store(clock)
    for i in range(5):
        _w(s, HUMAN, f"Confirmed fact number {i} about the release.")
    for i in range(5):
        _w(s, CLAUDE, f"Candidate note number {i} about the release.", scope="task")
    pack = s.pack(CODEX, query="release", limit=7, budget=4000)
    statuses = [i.entry["status"] for i in pack.items]
    assert statuses[:5] == ["confirmed"] * 5 and statuses[5:] == ["inferred"] * 2 and pack.dropped == 3
    small = s.pack(CODEX, query="release", limit=12, budget=60)
    assert len(small.items) == 1 and small.dropped == 9
    with memory_database.engine().connect() as c:
        used = c.execute(sa.select(sa.func.count()).select_from(db.memory_entries)
                         .where(db.memory_entries.c.last_used_at.isnot(None))).scalar()
    assert used == 7                                                    # 실린 항목만 쓰인 것으로 센다
    assert [i.entry["scope"] for i in s.pack(KIMI, query="release").items] == ["personal"] * 5   # 남의 과제 후보는 없다


@pytest.mark.free_plan
def test_workspace_and_org_are_not_enabled(memdb, clock):
    s = _store(clock)
    saved = _w(s, HUMAN, "Personal fact for mixed search.")
    for scope in ("workspace", "org"):
        with pytest.raises(ScopeNotEnabled, match="Pro"):
            _w(s, HUMAN, "Shared fact.", scope=scope)
        with pytest.raises(ScopeNotEnabled):
            s.search(HUMAN, SearchQuery(query="x", scopes=[scope]))
    with pytest.raises(ScopeNotEnabled):
        s.search(HUMAN, SearchQuery(query="x", scopes=["workspace", "org"]))
    mixed = s.search(HUMAN, SearchQuery(query="mixed search", scopes=["personal", "workspace", "org"], mode="keyword"))
    assert [r["id"] for r in mixed["results"]] == [saved["id"]]
    assert set(mixed["skipped_scopes"]) == {"workspace", "org"}


def test_without_a_team_database_memory_lives_in_a_local_sqlite_file(monkeypatch, tmp_path, clock, memory_on):
    """기본 저장소는 데이터 뿌리의 SQLite 파일이다(2026-10-13 제품 결정) — 설정도 설치도 없이 처음 쓸 때 생기고, Nabla 의 인덱스가 SQLite 여도
    기억은 그 파일에 산다(PostgreSQL 만 Team 데이터베이스다). 파일을 열 수 없으면 기억만 꺼지고 까닭을 말한다."""
    from backend import storage

    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setenv(db.ENV_URL, "")
    memory_database.reset()
    try:
        s = _store(clock)
        saved = _w(s, HUMAN, "Memory works with nothing installed.")
        assert (tmp_path / "memory" / "memory.sqlite").is_file()
        st = s.status()
        assert st["available"] is True and st["storage"] == {"backend": "sqlite", "path": str(tmp_path / "memory" / "memory.sqlite"), "exists": True}
        monkeypatch.setenv(db.ENV_URL, f"sqlite:///{(tmp_path / 'idx.db').as_posix()}")     # 인덱스가 SQLite 인 개발 설정
        db.reset()
        assert s.read(HUMAN, saved["id"])["body"] == "Memory works with nothing installed."
        assert memory_database.describe()["backend"] == "sqlite"
    finally:
        db.reset()
        memory_database.reset()
    blocked = tmp_path / "blocked"
    (blocked / "memory" / "memory.sqlite").mkdir(parents=True)               # 파일 자리에 폴더 — SQLite 가 열지 못한다
    monkeypatch.setattr(storage, "root", lambda: blocked)
    monkeypatch.setenv(db.ENV_URL, "")
    try:
        with pytest.raises(MemoryUnavailable, match="local memory database could not be opened|cannot be opened"):
            _store(clock).write(HUMAN, WriteRequest(scope="personal", body="x"))
        blocked_status = _store(clock).status()
        assert blocked_status["available"] is False and re.search(r"(could not|cannot) be opened", blocked_status["reason"])
        assert blocked_status["storage"]["exists"] is False           # 파일이 아니라 폴더가 막고 있다 — Memory 탭이 파일이 없다(`that is missing`)고 말한다(D470)
    finally:
        memory_database.reset()


def test_candidates_reach_the_pack_even_where_an_old_file_turned_confirmed_only_on(memdb, clock):
    """D616 — 확정만 싣는 설정은 없다. #357 의 스위치를 켜 둔 설치도 세션 꾸러미에 후보가 함께 실리고(확정이 먼저), 사람의 확정은 그대로 된다."""
    path = memory_settings._path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"confirmed_only": True}), encoding="utf-8")
    store = _store(clock)
    _w(store, HUMAN, "A confirmed deploy note")
    candidate = _w(store, CLAUDE, "An unconfirmed deploy note")
    pack = store.pack(CODEX, query="deploy", limit=10, budget=4000, mark_used=False)
    assert [i.entry["body"] for i in pack.items] == ["A confirmed deploy note", "An unconfirmed deploy note"] and pack.dropped == 0
    assert [i.entry["status"] for i in pack.items] == ["confirmed", "inferred"]
    assert store.set_status(HUMAN, candidate["id"], "confirmed")["status"] == "confirmed"
    pack = store.pack(CODEX, query="deploy", limit=10, budget=4000, mark_used=False)
    assert {i.entry["status"] for i in pack.items} == {"confirmed"} and len(pack.items) == 2


def test_choosing_a_pack_and_marking_it_used_are_separate(memdb, clock):
    """러너는 고르기만 하고(`mark_used=False`) 실제로 실은 항목만 `mark_used` 로 적는다(교차 검토 3차 P2-1)."""
    s = _store(clock)
    m = _w(s, CLAUDE, "A candidate the runner may or may not send.")
    clock.advance(days=1)
    pack = s.pack(CODEX, query="candidate", mark_used=False)
    assert pack.ids == [m["id"]] and _row(m["id"]).last_used_at is None
    assert s.mark_used(pack.ids) == 1
    assert _row(m["id"]).last_used_at is not None
    assert s.mark_used(["not-an-id"]) == 0


def test_a_statement_deadline_is_not_a_database_outage(postgres, clock):
    """호출에 건 문장 · 잠금 시간 제한(`bound`)이 끊은 것은 "다운" 이 아니다 — DB 를 다운으로 기억하면 인덱스까지 파일 모드로 내려간다
    (교차 검토 3차 P1-1)."""
    import time

    s = _store(clock)
    m = _w(s, CLAUDE, "A candidate another transaction is holding.")
    conn = memory_database.engine().connect()
    tx = conn.begin()
    conn.execute(sa.select(db.memory_entries.c.id).where(db.memory_entries.c.id == m["id"]).with_for_update())
    try:
        started = time.monotonic()
        with pytest.raises(MemoryUnavailable, match="did not answer in time"):
            s.mark_used([m["id"]], bound=0.3)
        assert time.monotonic() - started < 5
        assert db.available() is True
    finally:
        tx.rollback()
        conn.close()


def test_an_inbox_read_failure_keeps_the_closed_tasks_it_already_knew(memdb, clock, tmp_path, monkeypatch):
    """Inbox 를 한 번 읽은 뒤의 읽기 실패는 마지막 표를 지킨다 — 빈 표로 덮으면 기한이 지난 후보가 되살아났다(교차 검토 3차 P2-2)."""
    task = "task_" + "e" * 32
    _seed_task(tmp_path, monkeypatch, task, "codex")
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    state = {"fail": False}
    closed_at = clock.at + timedelta(days=6)

    def inbox():
        if state["fail"]:
            raise OSError("the Inbox folder is not readable")
        return {task: closed_at}

    s = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=inbox, closed_tasks_ttl=0)
    body = "A candidate of a task that closed on day six."
    cand = _w(s, agent, body, scope="task")
    clock.advance(days=19)
    s.read(HUMAN, cand["id"])                                          # 닫힌 지 13일 — 아직 남는다(최근 사용)
    clock.advance(days=2)                                              # 닫힌 지 15일
    q = SearchQuery(query="candidate task closed", mode="keyword", task_id=task)
    assert _bodies(s.search(HUMAN, q)) == []
    state["fail"] = True                                               # 이제 Inbox 를 못 읽는다
    assert _bodies(s.search(HUMAN, q)) == []
    assert s.pack(agent, query="candidate").items == []
    assert _w(s, agent, body, scope="task")["id"] != cand["id"]
    got = s.read(HUMAN, cand["id"])
    assert got["status"] == "retired" and got["retired_reason"] == "task_closed"


def test_without_any_inbox_reading_inbox_task_candidates_are_held_back_not_retired(memdb, clock, tmp_path, monkeypatch):
    """Inbox 를 한 번도 못 읽었으면 어느 Task 가 닫혔는지 모른다 — Inbox Task 의 후보는 내주지 않되 폐기하지도 않는다(증명할 수 없다).
    run · chat 과제와 개인 기억은 그대로다."""
    task = "task_" + "f" * 32
    _seed_task(tmp_path, monkeypatch, task, "codex")

    def broken():
        raise OSError("the Inbox folder is not readable")

    s = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=broken, closed_tasks_ttl=0)
    inbox_agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    held = _w(s, inbox_agent, "An Inbox task candidate about the cache.", scope="task")
    shown = _w(s, CLAUDE, "A run task candidate about the cache.", scope="task")
    assert set(_bodies(s.search(HUMAN, SearchQuery(query="cache", mode="keyword")))) == {"A run task candidate about the cache."}
    assert s.read(HUMAN, held["id"])["status"] == "inferred"            # 읽기는 폐기하지 않는다
    assert shown


def test_a_bounded_pack_is_not_held_by_a_decay_blocked_on_a_row_lock(postgres, clock):
    """꾸러미 앞의 쇠퇴에도 상한이 걸린다 — 행 잠금에 막힌 쇠퇴 UPDATE 가 러너의 꾸러미와 그 연결을 붙잡지 않는다(교차 검토 4차 P1-1)."""
    s = MemoryStore(clock=clock, embedder=None, decay_every=3600, closed_tasks=dict, closed_tasks_ttl=0)
    old = _w(s, CLAUDE, "An idle candidate the decay wants to retire.")
    clock.advance(days=31)
    conn = memory_database.engine().connect()
    tx = conn.begin()
    conn.execute(sa.select(db.memory_entries.c.id).where(db.memory_entries.c.id == old["id"]).with_for_update())
    try:
        s._decay_at = 0.0                                              # 이번 꾸러미가 쇠퇴를 돌린다
        t, out = _in_thread(lambda: s.pack(CODEX, query="", mark_used=False, bound=0.3))
        t.join(3)
        finished = not t.is_alive()
    finally:
        tx.rollback()
        conn.close()
    t.join(10)
    assert finished, "a decay blocked by a row lock held the bounded pack"
    assert out["value"].items == []                                     # 기한이 지난 후보는 내주지 않는다
    assert _row(old["id"]).status == "inferred"                         # 막힌 쇠퇴는 롤백됐다 — 다음 차례에 다시 돈다
    assert db.available() is True


def test_one_unreadable_inbox_file_keeps_its_known_closure(memdb, clock, tmp_path, monkeypatch):
    """Inbox 파일 하나를 못 읽어도 그 Task 의 종료 정보는 남는다 — `tasks.list_tasks` 는 그 파일을 조용히 건너뛰어 종료 정보를 지웠다
    (교차 검토 4차 P2-3). 기본 공급자(실제 Inbox 읽기)를 쓴다."""
    import json
    from backend import tasks

    folder = tmp_path / "tasks"
    folder.mkdir()
    monkeypatch.setattr(tasks, "tasks_dir", lambda: folder)
    task = "task_" + "c" * 32
    (folder / f"{task}.json").write_text(json.dumps({"id": task, "status": "completed",
                                                     "manager": {"kind": "agent", "id": "codex"},
                                                     "updated_at": (clock.at + timedelta(days=6)).isoformat()}),
                                         encoding="utf-8")
    s = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks_ttl=0)
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    cand = _w(s, agent, "A candidate of a task whose file later cannot be read.", scope="task")
    clock.advance(days=19)
    s.read(HUMAN, cand["id"])                                           # 닫힌 지 13일 — 아직 남는다
    clock.advance(days=2)                                               # 닫힌 지 15일
    q = SearchQuery(query="candidate task file", mode="keyword", task_id=task)
    assert _bodies(s.search(HUMAN, q)) == []
    _locked_task_file(monkeypatch, task)
    assert _bodies(s.search(HUMAN, q)) == []
    assert s.pack(agent, query="candidate").items == []


def test_an_agent_cannot_read_around_the_hold_on_unknown_inbox_tasks(memdb, clock, tmp_path, monkeypatch):
    """Inbox 를 못 읽어 종료를 모르는 동안 에이전트의 id 읽기도 보류된다 — 본문을 주지 않고 사용 시각도 그대로다. 사람은 관리용으로 읽는다
    (교차 검토 4차 P2-4)."""
    task = "task_" + "a" * 32
    _seed_task(tmp_path, monkeypatch, task, "codex")

    def broken():
        raise OSError("the Inbox folder is not readable")

    s = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=broken, closed_tasks_ttl=0)
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    held = _w(s, agent, "An Inbox task candidate the agent tries to read by id.", scope="task")
    clock.advance(days=20)
    with pytest.raises(MemoryUnavailable, match="Inbox could not be read"):
        s.read(agent, held["id"])
    assert _row(held["id"]).last_used_at is None and _row(held["id"]).status == "inferred"
    assert s.read(HUMAN, held["id"])["status"] == "inferred"


def _closed_task_file(folder, task, closed_at, *, raw=None):
    import json

    data = raw if raw is not None else json.dumps({"id": task, "status": "completed",
                                                   "manager": {"kind": "agent", "id": "codex"},
                                                   "updated_at": closed_at.isoformat()}).encode("utf-8")
    (folder / f"{task}.json").write_bytes(data)


def _locked_task_file(monkeypatch, task):
    """다른 프로세스가 쥔 Task 파일 — Task 문서는 모두 이 자리로 읽힌다(`task_files`)."""
    from backend import task_files

    real_read, refused = task_files._read, []

    def locked(path):
        if path.endswith(f"{task}.json"):
            refused.append(path)
            raise PermissionError("the file is locked by another process")
        return real_read(path)

    monkeypatch.setattr(task_files, "_read", locked)
    return refused


def _inbox_store(monkeypatch, tmp_path, clock):
    from backend import tasks

    folder = tmp_path / "inbox-tasks"
    folder.mkdir()
    monkeypatch.setattr(tasks, "tasks_dir", lambda: folder)
    return folder, MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks_ttl=0)


def test_a_folder_listing_error_keeps_the_last_closed_tasks(memdb, clock, tmp_path, monkeypatch):
    """`Path.glob` 은 폴더 열거의 권한 오류를 빈 결과로 숨겨 종료 캐시를 지웠다 — scandir 로 열거하고 그 오류에는 마지막 표를 지킨다
    (교차 검토 5차 P2-1)."""
    import os

    folder, s = _inbox_store(monkeypatch, tmp_path, clock)
    task = "task_" + "b" * 32
    _closed_task_file(folder, task, clock.at + timedelta(days=6))
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    _w(s, agent, "A candidate whose Inbox folder later cannot be listed.", scope="task")
    clock.advance(days=21)
    q = SearchQuery(query="candidate inbox folder", mode="keyword", task_id=task)
    assert _bodies(s.search(HUMAN, q)) == []
    real_scandir = os.scandir

    def denied(path=".", *args, **kwargs):
        if not isinstance(path, int) and os.path.normcase(os.fspath(path)) == os.path.normcase(os.fspath(folder)):
            raise PermissionError("access denied")
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", denied)
    assert _bodies(s.search(HUMAN, q)) == []
    assert s.pack(agent, query="candidate").items == []


@pytest.mark.parametrize("damage", ["locked", "not-utf8"])
def test_a_task_file_unreadable_from_the_start_holds_its_candidates_back(memdb, clock, tmp_path, monkeypatch, damage):
    """처음부터 읽지 못한 Task 파일은 열린 Task 가 아니라 모르는 Task 다 — 그 후보는 검색 · 꾸러미 · 에이전트 읽기에서 보류되고 폐기되지
    않는다(교차 검토 5차 P2-2)."""
    folder, s = _inbox_store(monkeypatch, tmp_path, clock)
    task = "task_" + "d" * 32
    # 후보는 파일이 손상되기 전 유효했던 Task 에 저장돼 있었고, 새 Store 인스턴스가 처음부터 읽지 못하는 상황을 재현한다.
    _closed_task_file(folder, task, clock.at + timedelta(days=6))
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    held = _w(MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=dict), agent,
              "A candidate of a task nobody can read yet.", scope="task")
    refused = [task]
    if damage == "not-utf8":
        _closed_task_file(folder, task, clock.at, raw=b'{"id": "\xff\xfe broken')
    else:
        refused = _locked_task_file(monkeypatch, task)
    clock.advance(days=21)
    assert _bodies(s.search(HUMAN, SearchQuery(query="candidate task", mode="keyword", task_id=task))) == []
    assert s.pack(agent, query="candidate").items == []
    with pytest.raises(MemoryDenied):
        s.read(agent, held["id"])
    assert _row(held["id"]).status == "inferred" and _row(held["id"]).last_used_at is None and refused
    assert s.read(HUMAN, held["id"])["status"] == "inferred"


def test_a_task_file_with_a_utf8_bom_is_read(memdb, clock, tmp_path, monkeypatch):
    """PowerShell 5.1 의 UTF-8 쓰기는 BOM 을 붙인다 — 그 Task 도 정상으로 읽혀 닫힌 지 14일 뒤 후보가 폐기된다."""
    import json

    folder, s = _inbox_store(monkeypatch, tmp_path, clock)
    task = "task_" + "e" * 32
    body = json.dumps({"id": task, "status": "completed", "manager": {"kind": "agent", "id": "codex"},
                       "updated_at": (clock.at + timedelta(days=6)).isoformat()})
    _closed_task_file(folder, task, clock.at, raw=b"\xef\xbb\xbf" + body.encode("utf-8"))
    agent = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({task}), session_id="t")
    cand = _w(s, agent, "A candidate of a task written with a byte order mark.", scope="task")
    clock.advance(days=21)
    got = s.read(agent, cand["id"])
    assert got["status"] == "retired" and got["retired_reason"] == "task_closed"


# ── 의미 검색은 opt-in(2026-10-13 결정) · plan 노드는 읽기만 ─────────────────────────────────
_PROVIDER_ENVS = ("NABLA_MEMORY_EMBEDDINGS_PROVIDER", "NABLA_MEMORY_EMBEDDINGS_MODEL", "NABLA_MEMORY_EMBEDDINGS_BASE_URL",
                  "NABLA_MEMORY_EMBEDDINGS_API_KEY_ENV", "OPENAI_API_KEY", "OPENROUTER_API_KEY")


def _vector_rows(model=None):
    V = db.memory_vectors
    with memory_database.engine().connect() as c:
        q = sa.select(V.c.memory_id, V.c.model, V.c.dim)
        return c.execute(q.where(V.c.model == model) if model else q).all()


def test_by_default_nothing_is_embedded_and_search_is_keyword_only(memdb, vectors, clock, monkeypatch):
    """제공자의 기본은 none — 벡터 표가 있어도 쓰기는 끝점을 부르지 않고 벡터를 남기지 않으며 검색은 키워드다."""
    for name in _PROVIDER_ENVS:
        monkeypatch.delenv(name, raising=False)
    s = MemoryStore(clock=clock, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)      # 설정에서 고른다
    saved = _w(s, HUMAN, "The deploy window is Thursday afternoon.")
    assert not [r for r in _vector_rows() if r.memory_id == saved["id"]]
    st = s.status()
    assert st["embeddings"] == {"provider": "none", "model": None, "base_url": None, "enabled": False,
                                "reason": st["semantic"]} and "semantic search is off" in st["semantic"]
    res = s.search(HUMAN, SearchQuery(query="deploy window", mode="hybrid"))
    assert res["mode"] == "keyword" and _bodies(res) == ["The deploy window is Thursday afternoon."]


def test_a_read_only_caller_cannot_write_forget_or_change_status(memdb, clock):
    s = _store(clock)
    mine = _w(s, CLAUDE, "Deploys go out on Thursdays.", scope="task")
    reader = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:a1"}), session_id="run:a1/planner",
                    run_id="a1", read_only=True)
    for call in (lambda: _w(s, reader, "A new fact.", scope="task"), lambda: s.forget(reader, mine["id"]),
                 lambda: s.set_status(reader, mine["id"], "retired")):
        with pytest.raises(MemoryDenied, match="only read memory"):
            call()
    assert s.read(reader, mine["id"])["body"] == "Deploys go out on Thursdays."                 # 읽기는 된다
    assert _bodies(s.search(reader, SearchQuery(query="deploys", mode="keyword"))) == ["Deploys go out on Thursdays."]


class _PoolWatchingEmbedder(HashEmbedder):
    """끝점을 기다리는 동안 DB 연결을 쥐고 있지 않은지 잰다(교차 검토 10차 R10-P3-1)."""
    def __init__(self, model="test-hash-64"):
        super().__init__()
        self.model = model
        self.checked_out = []

    def embed(self, texts):
        self.checked_out.append(memory_database.engine().pool.checkedout())
        return super().embed(texts)


def test_turning_a_provider_on_later_backfills_the_entries_written_before(memdb, vectors, clock):
    before = _store(clock, None)                                              # 제공자 none 일 때 쓴 기억
    ids = [_w(before, HUMAN, body)["id"] for body in ("The deploy window is Thursday afternoon.",
                                                       "Reports go to the ops channel.",
                                                       "The staging database runs Postgres 17.")]
    gone = _w(before, HUMAN, "An old preference that was retired.")["id"]
    before.set_status(HUMAN, gone, "retired")
    assert not _vector_rows()
    emb = _PoolWatchingEmbedder()
    s = _store(clock, emb)
    assert s.status()["vectors_pending"] == 3                                 # 폐기한 항목은 채우지 않는다
    assert s.backfill(limit=2) == {"embedded": 2, "more": True, "model": "test-hash-64"}
    assert s.backfill(limit=2) == {"embedded": 1, "more": False, "model": "test-hash-64"}
    assert s.backfill(limit=2) == {"embedded": 0, "more": False, "model": "test-hash-64"}
    assert sorted(r.memory_id for r in _vector_rows("test-hash-64")) == sorted(ids)
    assert emb.checked_out and all(n == 0 for n in emb.checked_out)          # 끝점을 기다리는 동안 연결 0
    assert s.status()["vectors_pending"] == 0 and s.status()["semantic"] == "ready"
    res = s.search(HUMAN, SearchQuery(query="when is the deploy window", mode="semantic"))
    assert res["mode"] == "semantic" and _bodies(res)[0] == "The deploy window is Thursday afternoon."
    # 모델을 바꾸면 그 모델의 벡터를 다시 채운다(옛 모델의 줄은 남는다)
    other = _store(clock, _PoolWatchingEmbedder(model="test-hash-64-b"))
    assert other.backfill(limit=10)["embedded"] == 3 and len(_vector_rows("test-hash-64")) == 3


def test_a_backfill_writes_nothing_when_the_endpoint_fails_or_an_entry_changes_meanwhile(memdb, vectors, clock):
    before = _store(clock, None)
    keep = _w(before, HUMAN, "Reports go to the ops channel.")["id"]
    purged = _w(before, HUMAN, "A fact that is forgotten while the endpoint answers.")["id"]

    class Down(HashEmbedder):
        def embed(self, texts):
            raise RuntimeError("endpoint down")

    out = _store(clock, Down()).backfill()
    assert out["embedded"] == 0 and out["more"] is False and "did not answer" in out["reason"] and not _vector_rows()
    clock.advance(minutes=1)                                                         # 재시도는 곧이지만 바로는 아니다(`jobs.RETRY_SOON`)

    class Racing(HashEmbedder):
        def embed(self, texts):
            with memory_database.begin() as c:                                             # 끝점이 답하는 사이 다른 쪽이 그 항목을 지운다
                c.execute(sa.update(db.memory_entries).where(db.memory_entries.c.id == purged).values(
                    body="", purged_at=clock()))
            return super().embed(texts)

    assert _store(clock, Racing()).backfill()["embedded"] == 1
    assert [r.memory_id for r in _vector_rows()] == [keep]                    # 바뀐 항목의 벡터는 쓰지 않았다


def test_pgvector_is_left_alone_until_a_provider_is_chosen(postgres, monkeypatch):
    """제공자가 none 이면 기동의 확인이 확장도 표도 건드리지 않는다 — 고르면 표가 생긴다. DROP 은 트랜잭션 안이라 되돌린다."""
    for name in _PROVIDER_ENVS:
        monkeypatch.delenv(name, raising=False)
    with memory_database.engine().connect() as c:
        tx = c.begin()
        try:
            c.execute(sa.text("DROP TABLE IF EXISTS memory_vectors"))
            assert db.ensure_memory_vectors(c) == "off" and db.ensure_memory_vectors(c, enabled=False) == "off"
            assert c.execute(sa.text("SELECT to_regclass('memory_vectors')")).scalar() is None
            monkeypatch.setenv("NABLA_MEMORY_EMBEDDINGS_PROVIDER", "ollama")
            got = db.ensure_memory_vectors(c)
            assert got in ("ready", "missing", "denied")
            if got == "ready":
                assert c.execute(sa.text("SELECT to_regclass('memory_vectors')")).scalar() is not None
        finally:
            tx.rollback()


def test_an_openai_compatible_endpoint_like_openrouter_embeds_writes_and_semantic_search(memdb, vectors, clock, monkeypatch):
    """`openai` 제공자는 OpenAI 호환 끝점 하나다 — OpenRouter 를 바탕 주소 · 모델 · 키 이름만으로 쓴다(2026-10-13 결정). 흉내 낸
    `/embeddings` 가 받은 요청의 꼴, 저장된 벡터, 그 벡터를 쓴 의미 검색을 잰다."""
    import json

    import httpx

    from backend.memory import embeddings

    key = "or-test-" + "k" * 24
    for name in _PROVIDER_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NABLA_MEMORY_EMBEDDINGS_PROVIDER", "openai")
    monkeypatch.setenv("NABLA_MEMORY_EMBEDDINGS_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("NABLA_MEMORY_EMBEDDINGS_MODEL", "openai/text-embedding-3-small")
    monkeypatch.setenv("NABLA_MEMORY_EMBEDDINGS_API_KEY_ENV", "OPENROUTER_API_KEY")
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    hasher = HashEmbedder()
    seen = []

    def endpoint(request):
        seen.append(request)
        body = json.loads(request.content)
        vecs = hasher.embed(body["input"])
        return httpx.Response(200, json={"object": "list", "model": body["model"],
                                         "data": [{"object": "embedding", "index": i, "embedding": v}
                                                  for i, v in enumerate(vecs)]})

    monkeypatch.setattr(embeddings, "TRANSPORT", httpx.MockTransport(endpoint))
    s = MemoryStore(clock=clock, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)       # 설정에서 고른다
    from backend.memory import settings as memory_settings

    # 돈이 나가는 끝점은 사람이 적은 가격이 있어야 부른다(가격을 모르면 보류 — 그 쪽은 test_db_memory_jobs.py 가 잰다)
    memory_settings.save({"prices": {embeddings.fingerprint(s.selection()): {
        "input_usd_per_mtok": 0.02, "source_url": "https://example.test/pricing", "checked_at": clock().isoformat(),
        "expires_at": (clock() + timedelta(days=365)).isoformat()}}})
    bodies = ["The deploy window is Thursday afternoon.", "Reports go to the ops channel.",
              "The staging database runs Postgres 17."]
    ids = [_w(s, HUMAN, b)["id"] for b in bodies]
    assert len(seen) == 3
    for request, body in zip(seen, bodies):
        assert request.method == "POST" and str(request.url) == "https://openrouter.ai/api/v1/embeddings"
        assert request.headers["authorization"] == f"Bearer {key}"
        assert json.loads(request.content) == {"model": "openai/text-embedding-3-small", "input": [body]}
    rows = _vector_rows("openai/text-embedding-3-small")
    assert sorted(r.memory_id for r in rows) == sorted(ids) and {r.dim for r in rows} == {64}
    res = s.search(HUMAN, SearchQuery(query="which channel do reports go to", mode="semantic"))
    assert res["mode"] == "semantic" and _bodies(res)[0] == "Reports go to the ops channel."
    assert json.loads(seen[-1].content) == {"model": "openai/text-embedding-3-small",
                                            "input": ["which channel do reports go to"]}
    st = s.status()
    assert st["semantic"] == "ready" and st["vectors_pending"] == 0 and st["embeddings"] == {
        "provider": "openai", "model": "openai/text-embedding-3-small", "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY", "enabled": True}
    assert key not in json.dumps(st)


_KEYWORD_BODIES = {"A": "The deploy window is Thursday afternoon.", "B": "Deploys are frozen during the holidays.",
                   "C": "Reports go to the ops channel.", "D": "The launch is ready for review.",
                   "E": "Launch ready status is green."}


@pytest.mark.parametrize("query,expected", [
    ("deploy", {"A", "B"}), ("when is the deploy window", {"A", "B"}), ("deploy -holidays", {"A"}),
    ("deploy window -holidays", {"A"}),
    ('"deploy window"', {"A"}), ("ops or holidays", {"B", "C"}), ("the", set()),
    # 구 가운데의 불용어 — Postgres 는 'launch' <2> 'readi'(그 자리를 지킨다), FTS5 는 그 낱말 그대로(교차 검토 12차 P2-1)
    ('"launch is ready"', {"D"}), ('"the launch is ready"', {"D"}), ('"launch ready"', {"E"}),
    ('launch -"launch is ready"', {"E"}),                                  # 구 빼기는 구 전체를 뺀다(launch 만이 아니라)
    # 요구하는 낱말이 없는 무리는 두 백엔드 모두 버린다 — Postgres 는 그 무리를 "그 낱말이 없는 모든 항목" 으로 읽었다(교차 검토 Codex P3-2)
    ('-"launch is ready"', set()), ("-holidays", set()), ("the -holidays", set()),
    ('"launch" or -"launch is ready"', {"D", "E"}), ("ops or -holidays", {"C"}),
])
def test_keyword_search_speaks_the_same_query_language_on_both_backends(memdb, clock, query, expected):
    """기본 SQLite(FTS5 + porter)와 Team 의 PostgreSQL(전문 검색, english)이 같은 질의에 같은 항목을 찾는다 — 여러 낱말은 OR 로 찾되
    BM25 / `ts_rank_cd` 로 많이 겹치는 항목을 위에 올리고, `"구"` 는 이어진 낱말, `-낱말` 은 빼기, 불용어만이면 없음. 영어 낱말은 다른 꼴도 찾는다(deploys)."""
    s = _store(clock)
    for body in _KEYWORD_BODIES.values():
        _w(s, HUMAN, body)
    got = set(_bodies(s.search(HUMAN, SearchQuery(query=query, mode="keyword"))))
    assert got == {_KEYWORD_BODIES[k] for k in expected}


def test_keyword_search_matches_or_terms_and_ranks_by_bm25_on_both_backends(memdb, clock):
    """긴 자연어 질의에서 모든 낱말이 들어 있지 않은 기억도 OR 로 건져 올리고, BM25(SQLite FTS5) / `ts_rank_cd`(PostgreSQL)로
    질의 낱말이 더 많이 겹치는 기억을 최신순보다 먼저 위에 올린다(#44)."""
    s = _store(clock)
    best = _w(s, HUMAN, "The staging billing database runs in the Seoul region.")
    clock.advance(hours=1)
    mid = _w(s, HUMAN, "The staging database backups run nightly.")
    clock.advance(hours=1)
    low = _w(s, HUMAN, "Staging environment uses mocked payments.")
    clock.advance(hours=1)
    _w(s, HUMAN, "Reports go to the ops channel.")
    # 질의에 기억에 없는 낱말(traffic, spikes)이 섞여 있어도 OR 매칭으로 세 기억을 모두 찾고, 가장 최신인 low 가 아니라 가장 많이 겹치는 best 가 맨 위다
    res = s.search(HUMAN, SearchQuery(
        query="where does the staging billing database run in seoul when traffic spikes",
        mode="keyword",
    ))
    assert [r["id"] for r in res["results"]] == [best["id"], mid["id"], low["id"]]


def test_since_and_until_with_a_time_zone_mean_the_same_instant_on_both_backends(memdb, clock):
    """`since` · `until` 은 시간대가 있는 시각이다 — SQLite 는 시각을 시간대 없는 글자로 비교하므로 UTC 로 바꿔 건다(두 백엔드가 같은 순간을
    본다). 시계는 2026-10-12 09:00Z 에서 한 시간씩 간다."""
    from datetime import timezone as tz

    s = _store(clock)
    first = _w(s, HUMAN, "Written at nine in the morning UTC.")
    clock.advance(hours=2)
    second = _w(s, HUMAN, "Written at eleven in the morning UTC.")
    kst = tz(timedelta(hours=9))
    after_ten = clock.at.replace(hour=10).astimezone(kst)                  # 10:00Z = 19:00+09:00
    got = s.search(HUMAN, SearchQuery(query="", since=after_ten))
    assert [r["id"] for r in got["results"]] == [second["id"]]
    got = s.search(HUMAN, SearchQuery(query="", until=after_ten))
    assert [r["id"] for r in got["results"]] == [first["id"]]


def test_a_failed_status_read_on_the_sqlite_store_leaves_the_index_alone(memdb, clock, monkeypatch):
    """상태 라우트의 조회가 DB 오류로 실패해도 — SQLite 기억 파일이면 Nabla 의 인덱스 DB 를 "다운" 으로 적지 않는다(둘은 다른 데이터베이스다,
    교차 검토 12차 P3-2). Team 의 PostgreSQL 이면 인덱스와 같은 DB 라 적는다."""
    noted: list[str] = []
    monkeypatch.setattr(db, "note_failure", lambda exc, what: noted.append(what))
    s = _store(clock)
    s.status()                                                            # 표 확인을 먼저 지나게

    def broken(conn):
        raise sa.exc.OperationalError("SELECT count(*) FROM memory_entries", {}, Exception("disk I/O error"))

    monkeypatch.setattr(s, "vectors_ready", broken)
    st = s.status()
    assert st["available"] is False
    if memdb == "sqlite":
        assert noted == [] and st["reason"] == "The memory database is busy or cannot be opened right now"
    else:
        assert noted == ["memory status"] and st["reason"] == "The Nabla database is not reachable right now"


def test_category_is_stored_in_tags_and_filters_search_without_schema_change(memdb, clock):
    """지식의 성격(decision · fact · procedure)은 DB 열을 바꾸지 않고 태그(`category:*`)로 저장하고 검색에서 거른다."""
    from backend.memory.models import write_request

    s = _store(clock)
    dec = s.write(CLAUDE, write_request({"scope": "personal", "body": "Use SQLite WAL mode for local memory.", "category": "decision", "tags": ["sqlite"]}))
    fact = s.write(CLAUDE, write_request({"scope": "personal", "body": "The SQLite file lives under memory/.", "category": "fact"}))
    proc = s.write(CLAUDE, write_request({"scope": "personal", "body": "Run SQLite integrity_check before backup.", "category": "procedure"}))
    plain = s.write(CLAUDE, write_request({"scope": "personal", "body": "SQLite handles single-user workloads."}))

    assert dec["category"] == "decision" and fact["category"] == "fact" and proc["category"] == "procedure"
    assert "category" not in plain
    assert _row(dec["id"]).kind == "semantic" and "category:decision" in _row(dec["id"]).tags
    assert s.read(CLAUDE, dec["id"])["category"] == "decision"

    only_dec = s.search(HUMAN, SearchQuery(query="sqlite", categories=["decision"], mode="keyword"))
    assert [r["id"] for r in only_dec["results"]] == [dec["id"]]
    dec_or_proc = s.search(HUMAN, SearchQuery(query="sqlite", categories=["decision", "procedure"], mode="keyword"))
    assert {r["id"] for r in dec_or_proc["results"]} == {dec["id"], proc["id"]}

    # 에이전트에게는 성격이 적히지 않은 옛 기억도 뒤에 선다(D916) - 다른 성격의 것은 서지 않고, 자리가 없으면 싣지 않는다
    asked = SearchQuery(query="sqlite", categories=["decision"])
    assert [r["id"] for r in s.search(CLAUDE, asked)["results"]] == [dec["id"], plain["id"]]
    assert [r["id"] for r in s.search(CLAUDE, dataclasses.replace(asked, limit=1))["results"]] == [dec["id"]]
    assert [r["id"] for r in s.search(CLAUDE, dataclasses.replace(asked, query=""))["results"]] == [dec["id"], plain["id"]]

    # 교체 때 category 를 바꾸거나 생략해도 의도대로 유지 · 갱신된다
    updated = s.write(CLAUDE, write_request({"operation": "replace", "id": dec["id"], "expected_version": 1,
                                             "body": "Use SQLite WAL mode for local memory.", "category": "procedure"}))
    assert updated["changed"] is True and updated["category"] == "procedure"
    assert s.read(CLAUDE, dec["id"])["tags"] == ["sqlite", "category:procedure"]

    with pytest.raises(MemoryInvalid, match="category must be"):
        s.write(CLAUDE, write_request({"scope": "personal", "body": "Bad category.", "category": "opinion"}))
    with pytest.raises(MemoryInvalid, match="different category"):
        s.write(CLAUDE, write_request({"scope": "personal", "body": "Conflict.", "category": "decision", "tags": ["category:fact"]}))


def test_replaces_supersedes_links_and_retires_old_memory_without_deleting_it(memdb, clock):
    """`replaces` 는 새 기억을 쓰고 `supersedes` 링크를 만든 뒤 옛 기억을 지우지 않고 폐기한다. 기본 검색에서는 빠지고, 폐기 포함 검색에서는 새것 뒤로 간다."""
    from backend.memory import graph as memory_graph
    from backend.memory.models import write_request

    s = _store(clock)
    old = s.write(CLAUDE, write_request({"scope": "personal", "body": "Release deploys happen on Tuesdays.", "category": "decision"}))
    clock.advance(hours=1)
    # 비슷한 문장(근접 중복)이어도 `replaces` 대상에 합쳐지지 않고 새 기억으로 대체한다
    new = s.write(CLAUDE, write_request({"scope": "personal", "body": "Release deploys happen on Wednesdays.",
                                         "category": "decision", "replaces": old["id"], "request_id": "rep-1"}))
    assert new["id"] != old["id"] and new["replaces"] == old["id"]
    assert new["supersedes_link"]["relation"] == "supersedes"
    assert (new["supersedes_link"]["source"], new["supersedes_link"]["target"]) == (new["id"], old["id"])

    # 같은 request_id 의 재전송은 옛 기억이 이미 폐기됐어도 처음 답을 그대로 돌려준다
    assert s.write(CLAUDE, write_request({"scope": "personal", "body": "Release deploys happen on Wednesdays.",
                                          "category": "decision", "replaces": old["id"], "request_id": "rep-1"}))["id"] == new["id"]

    # 옛 기억은 지워지지 않고 읽기와 이력과 그래프에 남는다
    old_read = s.read(CLAUDE, old["id"])
    assert old_read["status"] == "retired" and old_read["retired_reason"] == "superseded" and "Tuesdays" in old_read["body"]
    sub = memory_graph.subgraph(s, CLAUDE, new["id"], include_retired=True)
    assert any(e["relation"] == "supersedes" and e["source"] == new["id"] and e["target"] == old["id"] for e in sub["links"])

    # 기본 찾기에서는 옛 기억이 빠지고, 폐기를 포함해 찾아도 새 기억 뒤에 선다
    live = s.search(CLAUDE, SearchQuery(query="release deploys", mode="keyword"))
    assert [r["id"] for r in live["results"]] == [new["id"]]
    with_retired = s.search(CLAUDE, SearchQuery(query="release deploys Tuesdays", statuses=["inferred", "confirmed", "retired"], mode="keyword"))
    ids = [r["id"] for r in with_retired["results"]]
    assert new["id"] in ids and old["id"] in ids and ids.index(new["id"]) < ids.index(old["id"])


def test_replaces_enforces_write_permissions_and_blocks_confirmed_or_others(memdb, clock):
    """에이전트는 사람이 확정한 기억이나 남의 기억을 대신한 것으로 만들 수 없고, 거절 시 새 기억도 쓰지 않는다."""
    from backend.memory.models import write_request

    s = _store(clock)
    confirmed = s.write(HUMAN, write_request({"scope": "personal", "body": "Confirmed billing rule."}))
    claude_note = s.write(CLAUDE, write_request({"scope": "personal", "body": "Claude draft billing rule."}))
    chat_a = Caller(kind="agent", agent_id="agent-a", connection="chat-engine", at_home=True, session_id="engine:t1")
    chat_b = Caller(kind="agent", agent_id="agent-b", connection="chat-engine", at_home=True, session_id="engine:t2")
    chat_note = s.write(chat_a, write_request({"scope": "personal", "body": "Chat A billing note."}))

    with pytest.raises(MemoryDenied):
        s.write(CLAUDE, write_request({"scope": "personal", "body": "Override confirmed.", "replaces": confirmed["id"]}))
    with pytest.raises(MemoryDenied):
        s.write(CODEX, write_request({"scope": "personal", "body": "Override Claude.", "replaces": claude_note["id"]}))
    with pytest.raises(MemoryDenied):
        s.write(chat_b, write_request({"scope": "personal", "body": "Override Chat A.", "replaces": chat_note["id"]}))

    # 거절된 시도에서는 새 기억이 한 건도 남지 않는다(원자적 롤백)
    assert s.search(HUMAN, SearchQuery(query="Override", mode="keyword"))["results"] == []
    assert _row(confirmed["id"]).status == "confirmed"
    assert _row(claude_note["id"]).status == "inferred"
    assert _row(chat_note["id"]).status == "inferred"

    # 사람은 자신이 읽을 수 있는 확정 기억을 대신할 수 있고, 이미 폐기된 기억을 다시 대신하려는 요청은 거절한다
    replaced = s.write(HUMAN, write_request({"scope": "personal", "body": "Updated billing rule.", "replaces": confirmed["id"]}))
    assert _row(confirmed["id"]).status == "retired" and replaced["replaces"] == confirmed["id"]
    with pytest.raises(MemoryInvalid, match="retired"):
        s.write(HUMAN, write_request({"scope": "personal", "body": "Again.", "replaces": confirmed["id"]}))


def test_manual_supersedes_link_demotes_superseded_entry_behind_replacement_in_search(memdb, clock):
    """폐기되지 않고 `supersedes` 링크만 있는 옛 기억도 찾기의 답에서 새것 뒤로 간다."""
    from backend.memory import graph as memory_graph

    s = _store(clock)
    old = _w(s, HUMAN, "Cache policy: cache cache cache TTL is 60 seconds.")
    new = _w(s, HUMAN, "Cache TTL is 300 seconds.")
    memory_graph.link(s, HUMAN, new["id"], old["id"], "supersedes")

    res = s.search(HUMAN, SearchQuery(query="cache TTL", mode="keyword"))
    ids = [r["id"] for r in res["results"]]
    assert ids == [new["id"], old["id"]]

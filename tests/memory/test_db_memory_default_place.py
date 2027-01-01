"""범위를 주지 않은 쓰기의 자리(D770, `policy.with_default_scope`) — 프로젝트의 세션은 그 프로젝트, 그 밖은 주인의 개인 기억이다.

표면(REST · MCP)과 같은 길로 쓴다(`models.write_request` — 요청이 준 칸을 `given` 에 남긴다). 회사 Workspace 의 세션은 `test_db_memory_shared_workspace_isolation.py`,
채팅 엔진은 `test_db_memory_context_bindings.py` 가 잰다.
"""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from backend import db, sessions
from backend.memory import database as memory_database
from backend.memory.models import Caller, SearchQuery, write_request
from backend.memory.store import MemoryStore

PROJECT = "project:0123456789abcdef"
OTHER_PROJECT = "project:fedcba9876543210"
ALICE = "usr_" + "a" * 32


def _session(run: str, *contexts: str, owner: str | None = None, agent: str = "claude", session: str | None = None) -> Caller:
    """러너의 노드 호출자(`TeamRunner._memory_caller`)의 꼴이다."""
    return Caller(kind="agent", owner_id=owner, agent_id=agent, task_ids=frozenset({f"run:{run}", *contexts}),
                  session_id=session or f"run:{run}/n1", run_id=run)


@pytest.fixture
def store(memdb, clock):
    return MemoryStore(clock=clock, decay_every=0, closed_tasks=lambda: {}, embedder=None)


def _row(mid: str):
    with memory_database.engine().connect() as c:
        return c.execute(sa.select(db.memory_entries).where(db.memory_entries.c.id == mid)).first()


def _save(store: MemoryStore, caller: Caller, **given):
    return _row(store.write(caller, write_request(given))["id"])


def _bodies(store: MemoryStore, caller: Caller) -> set[str]:
    return {e["body"] for e in store.search(caller, SearchQuery(mode="keyword", limit=50))["results"]}


def test_what_a_session_learns_in_a_project_stays_with_that_project(store):
    body = "The build needs Node 24."
    row = _save(store, _session("r1", PROJECT, "team:release"), body=body)
    assert (row.scope, row.task_id, row.owner_id, row.status) == ("task", PROJECT, None, "inferred")
    assert _bodies(store, _session("r2", PROJECT)) == {body}
    for elsewhere in (_session("r3"), _session("r4", OTHER_PROJECT), _session("r5", PROJECT, owner=ALICE)):
        assert _bodies(store, elsewhere) == set()


def test_a_session_still_chooses_where_to_save(store):
    session = _session("r1", PROJECT)
    everywhere = _save(store, session, body="Prefers answers in Korean.", scope="personal")
    assert (everywhere.scope, everywhere.task_id) == ("personal", None)
    assert _bodies(store, _session("r2")) == {"Prefers answers in Korean."}
    # 과제 열쇠를 주면 과제 기억이다 - scope 를 함께 말하지 않아도 된다
    assert (row := _save(store, session, body="Half done.", task_id="run:r1")).scope == "task" and row.task_id == "run:r1"
    assert _save(store, session, body="Only this run.", scope="task").task_id == "run:r1"


@pytest.mark.parametrize("caller", [
    _session("r1"),                                                                     # 프로젝트가 아닌 폴더
    _session("r1", PROJECT, agent="del"),                                               # Del 의 설계 턴(D580)
    Caller(kind="agent", agent_id="dot", connection="dot", task_ids=frozenset({PROJECT}), session_id="connection:dot"),   # 사람이 읽으라고 묶어 준 열쇠(D719)
    Caller(),                                                                           # 사람
], ids=["outside-a-project", "designer", "connection", "person"])
def test_everyone_else_writes_about_the_person(store, caller):
    row = _save(store, caller, body="Works from Seoul.")
    assert (row.scope, row.task_id) == ("personal", None)


def test_a_shared_session_keeps_its_notes_in_that_chat(store, monkeypatch):
    """공유 세션의 차례(D582)는 프로젝트보다 먼저다 - 프로젝트의 기억은 주인 본인의 것이라 그 차례에 닫혀 있다."""
    monkeypatch.setattr(sessions, "shared_or_unreadable", lambda sid: sid == "team-chat")
    row = _save(store, _session("r1", PROJECT, "chat:team-chat", session="chat:team-chat"), body="The demo is on Friday.")
    assert (row.scope, row.task_id) == ("task", "chat:team-chat")


def test_only_what_an_agent_looks_for_counts_as_used(store):
    session = _session("r1", PROJECT)
    kept = _save(store, session, body="The build needs Node 24.").id

    def search(caller: Caller, **query):
        asked = SearchQuery(mode="keyword", **query)
        found = store.search(caller, asked)
        store.note_found(caller, asked, found)
        return [e["id"] for e in found["results"]]

    assert search(session) == [kept] and _row(kept).last_used_at is None                 # 목록을 훑었다
    assert search(Caller(), query="build") == [kept] and _row(kept).last_used_at is None   # 사람이 찾았다
    assert search(session, query="build") == [kept] and _row(kept).last_used_at is not None


def test_a_search_answers_even_when_it_cannot_mark_what_it_found(store, monkeypatch):
    session = _session("r1", PROJECT)
    _save(store, session, body="The build needs Node 24.")

    def busy(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(store, "mark_used", busy)
    asked = SearchQuery(query="build", mode="keyword")
    found = store.search(session, asked)
    store.note_found(session, asked, found)
    assert len(found["results"]) == 1


def test_snippet_only_search_does_not_mark_long_memory_used_until_read(store):
    """D908: 본문이 통째로 보인 짧은 기억은 검색만으로 쓰인 것이 되지만, 긴 기억이 대목만 스친 것은 열었을 때(`read`)만 쓰인 것으로 적는다."""
    session = _session("r1", PROJECT)
    short_id = _save(store, session, body="The deploy window opens on Tuesday.").id
    titled_short_id = _save(store, session, body="Deploy note\n\n" + "Keep the deploy canary at 10%. " * 4).id
    long_id = _save(store, session, body="Deploy checklist\n\n" + "Verify the deploy dashboard metrics carefully. " * 8).id

    asked = SearchQuery(query="deploy", mode="keyword")
    found = store.search(session, asked)
    store.note_found(session, asked, found)

    assert _row(short_id).last_used_at is not None
    assert _row(titled_short_id).last_used_at is not None
    assert _row(long_id).last_used_at is None                                  # 긴 기억은 대목만 스쳐 쓰인 것으로 적지 않는다

    store.read(session, long_id)
    assert _row(long_id).last_used_at is not None                              # 실제로 열었을 때 비로소 쓰인 것으로 적는다


def test_existing_last_used_at_prevents_sudden_decay_after_d908(store, clock):
    """D908 이전에 검색으로 `last_used_at` 이 찍힌 오래된 긴 기억이 이 변경 때문에 한꺼번에 쇠퇴하지 않는다."""
    session = _session("r1", PROJECT)
    long_unopened = _save(store, session, body="Legacy architecture guide\n\n" + "Detailed migration notes for cluster alpha. " * 8).id
    long_opened = _save(store, session, body="Legacy runbook\n\n" + "Detailed recovery steps for cluster alpha. " * 8).id
    short_active = _save(store, session, body="Cluster alpha uses port 9443.").id

    # D908 이전(day 25)에 검색으로 세 행 모두 `last_used_at` 이 찍혀 있던 상태를 재현한다
    clock.advance(days=25)
    stamped_at = store.now()
    store.mark_used([long_unopened, long_opened, short_active])

    # day 35(생성 후 35일, 이전 사용 표시 후 10일): D908 이후 대목만 스친 검색이 기존 `last_used_at` 을 지우지도, 앞당기지도 않는다
    clock.advance(days=10)
    asked = SearchQuery(query="cluster alpha", mode="keyword")
    found = store.search(session, asked)
    store.note_found(session, asked, found)
    assert _row(long_unopened).last_used_at.replace(tzinfo=None) == stamped_at.replace(tzinfo=None)
    assert _row(short_active).last_used_at.replace(tzinfo=None) == store.now().replace(tzinfo=None)
    assert store.decay() == {"retired": 0, "task_closed": 0, "purged": 0}      # 기존 행이 한꺼번에 쇠퇴하지 않는다

    # day 50(이전 사용 표시 후 25일): 아직 유예 창 안이라 모두 살아 있고, 이 시점에 연 긴 기억과 검색한 짧은 기억은 시계가 연장된다
    clock.advance(days=15)
    assert store.decay() == {"retired": 0, "task_closed": 0, "purged": 0}
    store.read(session, long_opened)
    store.note_found(session, asked, store.search(session, asked))

    # day 60(이전 사용 표시 후 35일): 30일 넘게 한 번도 열리지 않은 긴 기억만 폐기(본문은 30일 보존)되고, 연 긴 기억과 짧은 기억은 살아 남는다
    clock.advance(days=10)
    assert store.decay()["retired"] == 1
    assert _row(long_unopened).status == "retired" and _row(long_unopened).purged_at is None
    assert _row(long_opened).status == "inferred" and _row(short_active).status == "inferred"

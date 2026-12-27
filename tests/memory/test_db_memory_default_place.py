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

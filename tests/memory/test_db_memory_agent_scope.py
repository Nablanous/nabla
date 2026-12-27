"""Persistent Agent v2 Phase 2 — Agent-specific Memory (`agent` scope) 및 Task Shared Context.

다음을 검증한다:
1. `agent` scope 격리(Agent A ↔ Agent B 읽기·검색·수정·삭제·이력·그래프·공유 차단 + 404 존재 은폐).
2. `owner_agent_id` 와 `by_agent` 분리 및 하네스 전환 후 기억 유지(동일 소유자 연속성, 실행 하네스 자체의 무단 접근 차단).
3. 기존 엔진(중복 합치기·판/CAS·시간 이력·그래프 링크) 재사용.
4. Task 공유 컨텍스트: 안정적인 root Task ID 정규화, 서버 확인 참여자(`manager`·활성 `executor`·명시적 `participants`)만 허용,
   Task ID 를 안다는 이유만으로(또는 낡은 `Caller.task_ids` 로) 접근 불가.
5. Agent Memory → Task Memory 명시적 공유(선택 항목만 복사 + `derived_from` 링크 + 타 참여자에게 원본 은폐).
6. 관리 책임(`manager`) 이전 시 이전 관리자의 `agent` 메모리 및 다른 Task 메모리 비이전.
7. 새 에이전트(Personal · Roster)의 기본 `memory_provider == "nabla"` 및 기존 에이전트 설정 보존.
8. DB 마이그레이션 `0007 -> 0008 -> 0007`: 기존 `personal`/`task`/`workspace`/`org` 데이터·출처·판·링크·벡터·FTS5 보존 및 FK 정합성.
9. Agent Hub REST API, MCP 도구, CLI 동등성 및 #892 `prompt_only` 안전장치 비우회.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from backend import cli, cli_api, db, reports, roster, storage, tasks
from backend.main import create_app
from backend.memory import database as memory_database
from backend.memory import graph as memory_graph
from backend.memory.models import (
    Caller,
    MemoryConflict,
    MemoryDenied,
    MemoryInvalid,
    MemoryNotFound,
    SearchQuery,
    WriteRequest,
)
from backend.memory.store import MemoryStore

from _paths import REPO_ROOT

HUMAN = Caller(kind="human")
ROOT_TASK = "task_" + "1" * 32
CHILD_TASK = "task_" + "2" * 32
OTHER_TASK = "task_" + "3" * 32
MISSING_ID = "mem_" + "0" * 32


def _store(clock) -> MemoryStore:
    return MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)


def _write_task(task_id: str, doc: dict) -> Path:
    tasks.tasks_dir().mkdir(parents=True, exist_ok=True)
    path = tasks.tasks_dir() / f"{task_id}.json"
    payload = {"id": task_id, "status": "running", "created_at": "2026-10-12T00:00:00Z", **doc}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.fixture
def local_task_connections(memdb):
    for connection in ("conn-a", "conn-alpha"):
        tasks.put_connection(connection, {"kind": "local", "service": "other", "can": {}})


def _agent_caller(owner_agent_id: str, *, by_agent: str = "claude-code", connection: str | None = None,
                  task_ids: frozenset[str] = frozenset(), run_id: str | None = None,
                  read_only: bool = False) -> Caller:
    return Caller(
        kind="agent",
        agent_id=by_agent,
        owner_agent_id=owner_agent_id,
        connection=connection,
        task_ids=task_ids,
        session_id=f"sess:{owner_agent_id}:{by_agent}",
        run_id=run_id,
        read_only=read_only,
    )


# ── 1. Agent-specific memory isolation & existence concealment ────────────────

def test_agent_scope_isolates_agents_and_conceals_existence(memdb, clock):
    s = _store(clock)
    alpha = _agent_caller("personal:alpha", by_agent="claude-code")
    beta = _agent_caller("personal:beta", by_agent="claude-code")

    saved = s.write(alpha, WriteRequest(scope="agent", body="Alpha private strategy note.", tags=["strategy"]))
    assert saved["scope"] == "agent" and saved["owner_agent_id"] == "personal:alpha"
    mid = saved["id"]

    # Alpha reads & searches its own agent memory
    got = s.read(alpha, mid)
    assert got["owner_agent_id"] == "personal:alpha" and got["provenance"]["agent"] == "claude-code"
    res = s.search(alpha, SearchQuery(query="strategy", scopes=["agent"], mode="keyword"))
    assert [r["id"] for r in res["results"]] == [mid]

    # Beta cannot read, search, edit, forget, inspect history, traverse graph, link, or share Alpha's memory
    with pytest.raises(MemoryNotFound) as e_real:
        s.read(beta, mid)
    with pytest.raises(MemoryNotFound) as e_missing:
        s.read(beta, MISSING_ID)
    assert str(e_real.value) == str(e_missing.value)

    assert s.search(beta, SearchQuery(query="strategy", mode="keyword"))["results"] == []
    assert s.search(beta, SearchQuery(query="strategy", scopes=["agent"], owner_agent_id="personal:alpha", mode="keyword"))["results"] == []

    with pytest.raises(MemoryNotFound):
        s.write(beta, WriteRequest(scope="agent", owner_agent_id="personal:alpha", body="Injected into alpha"))
    with pytest.raises(MemoryNotFound):
        s.write(beta, WriteRequest(operation="replace", memory_id=mid, scope="agent", body="Tampered", expected_version=1))
    with pytest.raises(MemoryNotFound):
        s.forget(beta, mid)
    with pytest.raises(MemoryNotFound):
        s.history(beta, mid)
    with pytest.raises(MemoryNotFound):
        memory_graph.subgraph(s, beta, mid)

    beta_mem = s.write(beta, WriteRequest(scope="agent", body="Beta own note."))
    with pytest.raises(MemoryNotFound):
        memory_graph.link(s, beta, beta_mem["id"], mid, "related")

    # Same body written by Beta does NOT merge with Alpha's memory (no existence oracle)
    beta_same = s.write(beta, WriteRequest(scope="agent", body="Alpha private strategy note."))
    assert beta_same["id"] != mid and beta_same["merged"] is False and beta_same["owner_agent_id"] == "personal:beta"


# ── 2. owner_agent_id vs by_agent separation & harness switch continuity ──────

def test_owner_agent_id_survives_harness_switch_and_blocks_raw_harness(memdb, clock):
    s = _store(clock)
    alpha_claude = _agent_caller("personal:alpha", by_agent="claude-code")
    alpha_codex = _agent_caller("personal:alpha", by_agent="codex-cli")
    raw_claude = _agent_caller("roster:claude-code", by_agent="claude-code")

    # Human authors an agent memory for personal:alpha (owner_agent_id != by_agent)
    human_note = s.write(HUMAN, WriteRequest(scope="agent", owner_agent_id="personal:alpha",
                                             body="Human seeded preference for Alpha."))
    assert human_note["status"] == "confirmed" and human_note["owner_agent_id"] == "personal:alpha"
    assert s.read(HUMAN, human_note["id"])["provenance"]["agent"] is None

    # Alpha writes on claude-code harness
    m1 = s.write(alpha_claude, WriteRequest(scope="agent", body="Prefer concise weekly digests.", tags=["prefs"]))
    assert m1["owner_agent_id"] == "personal:alpha"
    assert s.read(alpha_claude, m1["id"])["provenance"]["agent"] == "claude-code"

    # Alpha switches harness to codex-cli -> retains read, dedupe, replace, history, and forget
    assert s.read(alpha_codex, human_note["id"])["body"] == "Human seeded preference for Alpha."
    dedup = s.write(alpha_codex, WriteRequest(scope="agent", body="Prefer concise weekly digests."))
    assert dedup["id"] == m1["id"] and dedup["merged"] is True and dedup["support"] == 2

    cur_ver = s.read(alpha_codex, m1["id"])["version"]
    replaced = s.write(alpha_codex, WriteRequest(operation="replace", memory_id=m1["id"], scope="agent",
                                                 body="Prefer concise daily digests.", expected_version=cur_ver))
    assert replaced["version"] == cur_ver + 1 and replaced["owner_agent_id"] == "personal:alpha"
    assert s.read(alpha_codex, m1["id"])["body"] == "Prefer concise daily digests."
    hist = s.history(alpha_codex, m1["id"])
    assert hist["revisions"][0]["provenance"]["agent"] == "codex-cli"

    # CAS conflict still works in agent scope
    with pytest.raises(MemoryConflict):
        s.write(alpha_codex, WriteRequest(operation="replace", memory_id=m1["id"], scope="agent",
                                          body="Stale edit", expected_version=cur_ver))

    # Execution harness roster:claude-code cannot read/edit/forget personal:alpha's memory even though by_agent matched
    with pytest.raises(MemoryNotFound):
        s.read(raw_claude, m1["id"])
    with pytest.raises(MemoryNotFound):
        s.forget(raw_claude, m1["id"])
    assert s.search(raw_claude, SearchQuery(query="digests", mode="keyword"))["results"] == []

    # Alpha on new harness can forget its own unconfirmed memory
    assert s.forget(alpha_codex, m1["id"])["forgotten"] is True

    # owner_agent_id is rejected on non-agent scopes
    with pytest.raises(MemoryInvalid):
        s.write(HUMAN, WriteRequest(scope="personal", owner_agent_id="personal:alpha", body="Wrong scope"))


def test_agent_scope_reuses_graph_auto_link_within_same_agent_only(memdb, clock):
    s = _store(clock)
    alpha = _agent_caller("roster:planner", by_agent="planner")
    beta = _agent_caller("roster:reviewer", by_agent="reviewer")

    a1 = s.write(alpha, WriteRequest(scope="agent", body="Deploy checklist verifies migrations before restart."))
    a2 = s.write(alpha, WriteRequest(scope="agent", body="Deploy checklist verifies migrations and rollback before restart."))
    b1 = s.write(beta, WriteRequest(scope="agent", body="Deploy checklist verifies migrations before restart."))

    linked = memory_graph.auto_link(s, alpha, a1["id"])
    endpoints = {eid for edge in linked["links"] for eid in (edge["source"], edge["target"])}
    assert a2["id"] in endpoints and b1["id"] not in endpoints


# ── 3. Task Shared Context: server-verified participant contract ──────────────

@pytest.mark.usefixtures("local_task_connections")
def test_task_shared_context_requires_server_verified_participation(memdb, clock):
    s = _store(clock)
    _write_task(ROOT_TASK, {
        "connection": "conn-alpha",
        "manager": "personal:alpha",
        "target": {"agent_id": "codex"},
        "participants": [
            {"ref": "personal:observer", "access": "read"},
            {"ref": "roster:helper", "access": "write"},
        ],
    })
    _write_task(CHILD_TASK, {
        "parent_task": ROOT_TASK,
        "connection": "conn-alpha",
        "target": {"agent_id": "claude"},
    })
    # Superseded task whose previous executor handed off
    superseded = "task_" + "4" * 32
    _write_task(superseded, {
        "parent_task": ROOT_TASK,
        "connection": "conn-alpha",
        "target": {"agent_id": "former-exec"},
        "handed_off_to": CHILD_TASK,
    })

    manager = _agent_caller("personal:alpha", by_agent="alpha")
    active_exec = _agent_caller("roster:claude", by_agent="claude")
    former_exec = _agent_caller("roster:former-exec", by_agent="former-exec", task_ids=frozenset({ROOT_TASK, superseded}))
    reader = _agent_caller("personal:observer", by_agent="observer")
    writer = _agent_caller("roster:helper", by_agent="helper")
    # Non-participant knows ROOT_TASK and even carries stale/forged task_ids
    intruder = _agent_caller("personal:intruder", by_agent="intruder", task_ids=frozenset({ROOT_TASK, CHILD_TASK}))

    # Writing to CHILD_TASK normalizes onto stable ROOT_TASK
    w1 = s.write(active_exec, WriteRequest(scope="task", task_id=CHILD_TASK, body="Root schema decision: keep FTS5 triggers."))
    assert w1["task_id"] == ROOT_TASK

    # Manager, active executor, and explicit write participant can read & write
    assert s.read(manager, w1["id"])["body"].startswith("Root schema")
    w2 = s.write(manager, WriteRequest(scope="task", task_id=ROOT_TASK, body="Manager approved migration window."))
    assert w2["task_id"] == ROOT_TASK
    w3 = s.write(writer, WriteRequest(scope="task", task_id=ROOT_TASK, body="Helper verified PostgreSQL DDL."))
    assert w3["task_id"] == ROOT_TASK

    # Read-only explicit participant can read & search, but CANNOT write
    assert s.read(reader, w1["id"])["id"] == w1["id"]
    with pytest.raises(MemoryDenied):
        s.write(reader, WriteRequest(scope="task", task_id=ROOT_TASK, body="Observer should not write."))

    # Non-participant & superseded former executor are blocked despite knowing ROOT_TASK / holding stale task_ids
    for denied in (intruder, former_exec):
        with pytest.raises(MemoryDenied):
            s.read(denied, w1["id"])
        assert s.search(denied, SearchQuery(query="schema migration", scopes=["task"], task_id=ROOT_TASK, mode="keyword"))["results"] == []
        with pytest.raises(MemoryDenied):
            s.write(denied, WriteRequest(scope="task", task_id=ROOT_TASK, body="Unauthorized context injection."))


# ── 4. Explicit Agent -> Task sharing & Management transfer boundary ──────────

@pytest.mark.usefixtures("local_task_connections")
def test_explicit_share_to_task_and_manager_transfer_boundaries(memdb, clock):
    s = _store(clock)
    _write_task(ROOT_TASK, {
        "connection": "conn-alpha",
        "manager": "personal:alpha",
        "target": {"agent_id": "codex"},
    })
    _write_task(CHILD_TASK, {
        "parent_task": ROOT_TASK,
        "connection": "conn-alpha",
        "target": {"agent_id": "codex"},
    })
    _write_task(OTHER_TASK, {
        "connection": "conn-alpha",
        "manager": "personal:alpha",
        "target": {"agent_id": "codex"},
    })

    alpha = _agent_caller("personal:alpha", by_agent="alpha")
    beta = _agent_caller("personal:beta", by_agent="beta")
    executor = _agent_caller("roster:codex", by_agent="codex")

    # Alpha keeps two private agent memories + one memory on OTHER_TASK
    to_share = s.write(alpha, WriteRequest(scope="agent", body="API rate limit is 60 req/min.", tags=["api"]))
    kept_private = s.write(alpha, WriteRequest(scope="agent", body="Alpha private diary: never share."))
    other_ctx = s.write(alpha, WriteRequest(scope="task", task_id=OTHER_TASK, body="Unrelated task secret."))

    # Non-agent memory cannot be shared via share_to_task
    personal_note = s.write(HUMAN, WriteRequest(scope="personal", body="Owner personal note."))
    with pytest.raises(MemoryInvalid):
        s.share_to_task(HUMAN, personal_note["id"], ROOT_TASK)

    # Beta cannot share Alpha's memory (404 concealment)
    with pytest.raises(MemoryNotFound):
        s.share_to_task(beta, to_share["id"], ROOT_TASK)

    # Alpha explicitly shares ONLY `to_share` via CHILD_TASK -> stored under ROOT_TASK with derived_from link
    shared = s.share_to_task(alpha, to_share["id"], CHILD_TASK, tags=["shared-fact"])
    assert shared["scope"] == "task" and shared["task_id"] == ROOT_TASK and shared["root_task_id"] == ROOT_TASK
    assert shared["source_memory_id"] == to_share["id"] and shared["link"]["relation"] == "derived_from"

    # Executor sees the shared Task Context item, NOT Alpha's private memory or link target
    assert s.read(executor, shared["id"])["body"] == "API rate limit is 60 req/min."
    with pytest.raises(MemoryNotFound):
        s.read(executor, to_share["id"])
    with pytest.raises(MemoryNotFound):
        s.read(executor, kept_private["id"])
    g_exec = memory_graph.subgraph(s, executor, shared["id"], depth=1)
    assert [n["id"] for n in g_exec["nodes"]] == [shared["id"]] and g_exec["links"] == []
    # Owner & Alpha see the derived_from link
    g_alpha = memory_graph.subgraph(s, alpha, shared["id"], depth=1)
    assert any(e["relation"] == "derived_from" and e["target"] == to_share["id"] for e in g_alpha["links"])

    # Transfer management of ROOT_TASK from personal:alpha to personal:beta
    _write_task(ROOT_TASK, {
        "connection": "conn-alpha",
        "manager": "personal:beta",
        "target": {"agent_id": "codex"},
    })

    # New manager Beta gains access ONLY to ROOT_TASK's shared context
    assert s.read(beta, shared["id"])["body"] == "API rate limit is 60 req/min."
    beta_write = s.write(beta, WriteRequest(scope="task", task_id=ROOT_TASK, body="Beta took over management."))
    assert beta_write["task_id"] == ROOT_TASK

    # Beta does NOT receive Alpha's agent memories or OTHER_TASK memories
    for forbidden_id in (to_share["id"], kept_private["id"]):
        with pytest.raises(MemoryNotFound):
            s.read(beta, forbidden_id)
    with pytest.raises(MemoryDenied):
        s.read(beta, other_ctx["id"])
    assert s.search(beta, SearchQuery(query="private diary", mode="keyword"))["results"] == []
    assert s.search(beta, SearchQuery(query="Unrelated task", mode="keyword"))["results"] == []

    # Previous manager Alpha loses manager access to ROOT_TASK (and cannot write)
    with pytest.raises(MemoryDenied):
        s.read(alpha, beta_write["id"])
    with pytest.raises(MemoryDenied):
        s.write(alpha, WriteRequest(scope="task", task_id=ROOT_TASK, body="Alpha after transfer."))


# ── 5. Default memory_provider = "nabla" for new agents (preserve existing) ───

def test_new_agents_default_memory_provider_to_nabla_and_preserve_existing(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    now = datetime(2026, 10, 12, 9, 0, tzinfo=timezone.utc)

    # Personal agent: new defaults to "nabla"
    tasks.put_connection("c-new", {"kind": "personal", "service": "other", "can": {"report": True}})
    created = reports.put_agent("pa-new", {"name": "New Agent", "service": "other", "connection": "c-new"}, now=now)
    assert created["memory_provider"] == "nabla"

    # Personal agent: explicit "native" is honored and preserved when omitted on later PUT
    tasks.put_connection("c-nat", {"kind": "personal", "service": "other", "can": {"report": True}})
    native = reports.put_agent("pa-nat", {"name": "Native Agent", "service": "other", "connection": "c-nat",
                                          "memory_provider": "native"}, now=now)
    assert native["memory_provider"] == "native"
    updated = reports.put_agent("pa-nat", {"name": "Native Agent v2", "service": "other", "connection": "c-nat"}, now=now)
    assert updated["memory_provider"] == "native"

    # Legacy Personal agent file without memory_provider preserves absence on update
    tasks.put_connection("c-old", {"kind": "personal", "service": "other", "can": {"report": True}})
    legacy_path = reports.agent_path("pa-old")
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text(json.dumps({
        "schema": 1, "id": "pa-old", "name": "Legacy", "service": "other", "connection": "c-old",
        "duties": [], "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
    }), encoding="utf-8")
    kept = reports.put_agent("pa-old", {"name": "Legacy Renamed", "service": "other", "connection": "c-old"}, now=now)
    assert "memory_provider" not in kept

    # Roster agent: new user agent defaults to "nabla"
    base_doc = {"id": "custom_a", "name": "Custom A", "runtime": "cli",
                "engine": {"command": "echo", "args": ["{prompt}"]}}
    saved_r = roster.save_agent(base_doc)
    assert saved_r["memory_provider"] == "nabla"

    # Roster agent: explicit "hybrid" is honored and preserved on edit without memory_provider
    saved_h = roster.save_agent({**base_doc, "id": "custom_h", "memory_provider": "hybrid"})
    assert saved_h["memory_provider"] == "hybrid"
    edited_h = roster.save_agent({**base_doc, "id": "custom_h", "name": "Custom H2"})
    assert edited_h["memory_provider"] == "hybrid"

    # Legacy Roster agent without memory_provider preserves absence on edit
    r_dir = storage.registry_dir() / "roster"
    r_dir.mkdir(parents=True, exist_ok=True)
    (r_dir / "legacy_r.json").write_text(json.dumps({**base_doc, "id": "legacy_r", "source": "user"}), encoding="utf-8")
    edited_legacy = roster.save_agent({**base_doc, "id": "legacy_r", "name": "Legacy R2"})
    assert "memory_provider" not in edited_legacy


# ── 6. Migration 0007 -> 0008 -> 0007 data preservation & constraints ─────────

def _alembic_cfg(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.mark.parametrize("mode", ["default_off", "fk_on_default_iso", "fk_on_configured"])
def test_migration_0007_to_0008_to_0009_preserves_data_captures_fk_and_fts(tmp_path, mode):
    """0007 -> 0008(memory_captures) -> 0009(memory_agent_scope) -> 0008 연속 업그레이드 · 다운그레이드에서
    기본 연결(foreign_keys=OFF)과 foreign_keys=ON(기본/configure_sqlite) 모두 기존 데이터 · memory_captures ·
    외래 키 무결성(PRAGMA foreign_key_check == []) · FTS5 무결성을 보존한다."""
    db_file = tmp_path / f"upgrade_{mode}.db"
    url = f"sqlite:///{db_file.as_posix()}"

    def _run(fn, rev: str, *, fail_rebuild: bool = False) -> None:
        cfg = _alembic_cfg(url)
        if mode == "default_off" and not fail_rebuild:
            fn(cfg, rev)
            return
        eng = sa.create_engine(url, future=True)
        if mode == "fk_on_default_iso":
            @sa.event.listens_for(eng, "connect")
            def _on_connect(dbapi, _record):
                dbapi.execute("PRAGMA foreign_keys = ON")
        elif mode == "fk_on_configured":
            memory_database.configure_sqlite(eng)
        if fail_rebuild:
            @sa.event.listens_for(eng, "before_cursor_execute")
            def _fail(_conn, _cursor, statement, *_args):
                if statement.startswith("CREATE INDEX ix_memory_entries_scope_owner"):
                    raise RuntimeError("injected rebuild failure")
        try:
            with eng.connect() as conn:
                cfg.attributes["connection"] = conn
                try:
                    fn(cfg, rev)
                finally:
                    raw = conn.connection.dbapi_connection
                    assert not raw.in_transaction
                    assert raw.execute("PRAGMA foreign_keys").fetchone()[0] == (mode != "default_off")
        finally:
            eng.dispose()

    def _snapshot() -> list[str]:
        with sqlite3.connect(db_file) as conn:
            return list(conn.iterdump())

    def _assert_atomic_failure(fn, rev: str) -> None:
        snapshot = _snapshot()
        with pytest.raises(RuntimeError, match="injected rebuild failure"):
            _run(fn, rev, fail_rebuild=True)
        assert _snapshot() == snapshot

        with sqlite3.connect(db_file) as conn:
            conn.execute(
                "CREATE TRIGGER fail_revision BEFORE UPDATE ON alembic_version "
                "BEGIN SELECT RAISE(ABORT, 'injected version failure'); END"
            )
        snapshot = _snapshot()
        with pytest.raises(sa.exc.IntegrityError, match="injected version failure"):
            _run(fn, rev)
        assert _snapshot() == snapshot
        with sqlite3.connect(db_file) as conn:
            conn.execute("DROP TRIGGER fail_revision")

    # Step 1: Start at revision 0007 and seed all 4 existing scopes + sources + revisions + links + vectors
    command.upgrade(_alembic_cfg(url), "0007")
    eng0 = sa.create_engine(url, future=True)
    with eng0.begin() as c0:
        db.ensure_memory_vectors(c0, enabled=True)
    eng0.dispose()

    con = sqlite3.connect(db_file)
    con.execute("PRAGMA foreign_keys = ON")
    now = "2026-10-12T09:00:00Z"
    rows = [
        ("mem_" + "1" * 32, "personal", None, None, None, None, "Existing personal fact about coffee."),
        ("mem_" + "2" * 32, "task", ROOT_TASK, None, None, None, "Existing task fact about API."),
        ("mem_" + "3" * 32, "workspace", None, None, "ws_" + "a" * 32, "org_" + "a" * 32, "Existing workspace convention."),
        ("mem_" + "4" * 32, "org", None, None, None, "org_" + "a" * 32, "Existing org policy."),
    ]
    for mid, scope, tid, owner_id, ws_id, org_id, body in rows:
        con.execute(
            "INSERT INTO memory_entries (id, scope, kind, status, body, body_hash, tags, importance, support, "
            "owner_id, task_id, workspace_id, org_id, origin, by_agent, connection, by_user, session_id, run_id, "
            "created_at, updated_at, version) VALUES "
            "(?, ?, 'semantic', 'confirmed', ?, ?, '[]', 0.5, 1, ?, ?, ?, ?, 'human', NULL, NULL, NULL, NULL, NULL, ?, ?, 1)",
            (mid, scope, body, mid[-16:], owner_id, tid, ws_id, org_id, now, now),
        )
        con.execute("INSERT INTO memory_sources (memory_id, origin, created_at) VALUES (?, 'human', ?)", (mid, now))
        con.execute(
            "INSERT INTO memory_revisions (revision_id, memory_id, version, operation, status, body, body_hash, tags, "
            "importance, valid_from, valid_to, recorded_at, temporal_origin) VALUES "
            "(?, ?, 1, 'add', 'confirmed', ?, ?, '[]', 0.5, ?, NULL, ?, 'write_time')",
            ("rev_" + mid[4:], mid, body, mid[-16:], now, now),
        )
        con.execute(
            "INSERT INTO memory_vectors (memory_id, model, dim, embedding, created_at) VALUES (?, 'test-m', 2, ?, ?)",
            (mid, b"\x00" * 8, now),
        )
    con.execute(
        "INSERT INTO memory_links (link_id, source_id, target_id, relation, origin, created_at) VALUES (?, ?, ?, 'related', 'human', ?)",
        ("lnk_" + "9" * 32, rows[0][0], rows[1][0], now),
    )
    con.commit()
    con.close()

    # Step 2: Upgrade 0007 -> 0008 (memory_captures) and seed a capture row referencing existing task memory
    _run(command.upgrade, "0008")
    con = sqlite3.connect(db_file)
    con.execute("PRAGMA foreign_keys = ON")
    con.execute(
        "INSERT INTO memory_captures (capture_id, run_id, memory_id, task_id, state, attempts, written, linked, created_at, updated_at) "
        "VALUES (?, 'run-keep', ?, ?, 'queued', 0, 0, 0, ?, ?)",
        ("cap_" + "1" * 32, rows[1][0], ROOT_TASK, now, now),
    )
    con.commit()
    con.close()

    # Step 3: Upgrade 0008 -> 0009 (memory_agent_scope) under the parametrized FK/tx mode
    _assert_atomic_failure(command.upgrade, "0009")
    _run(command.upgrade, "0009")

    con = sqlite3.connect(db_file)
    con.execute("PRAGMA foreign_keys = ON")
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    got = {r[0]: (r[1], r[2], r[3]) for r in con.execute("SELECT id, scope, owner_agent_id, body FROM memory_entries")}
    assert len(got) == 4
    for mid, scope, *_rest, body in rows:
        assert got[mid] == (scope, None, body)
    assert con.execute("SELECT count(*) FROM memory_sources").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM memory_revisions").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM memory_links").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM memory_vectors").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM memory_captures").fetchone()[0] == 1
    assert [r[0] for r in con.execute("SELECT id FROM memory_fts WHERE memory_fts MATCH 'coffee'")] == [rows[0][0]]
    assert [r[0] for r in con.execute("SELECT revision_id FROM memory_revision_fts WHERE memory_revision_fts MATCH 'coffee'")] == ["rev_" + rows[0][0][4:]]

    # CHECK constraints enforced on 0009
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "INSERT INTO memory_entries (id, scope, kind, status, body, body_hash, tags, importance, support, "
            "owner_agent_id, origin, created_at, updated_at, version) VALUES "
            "(?, 'agent', 'semantic', 'confirmed', 'Missing owner', 'h1', '[]', 0.5, 1, NULL, 'human', ?, ?, 1)",
            ("mem_" + "5" * 32, now, now),
        )
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "INSERT INTO memory_entries (id, scope, kind, status, body, body_hash, tags, importance, support, "
            "owner_agent_id, origin, created_at, updated_at, version) VALUES "
            "(?, 'personal', 'semantic', 'confirmed', 'Extra owner', 'h2', '[]', 0.5, 1, 'personal:alpha', 'human', ?, ?, 1)",
            ("mem_" + "6" * 32, now, now),
        )

    # Insert an agent memory + source + revision + vector + link + capture row
    agent_mid = "mem_" + "7" * 32
    con.execute(
        "INSERT INTO memory_entries (id, scope, kind, status, body, body_hash, tags, importance, support, "
        "owner_agent_id, origin, created_at, updated_at, version) VALUES "
        "(?, 'agent', 'semantic', 'confirmed', 'Agent obsidian memory', 'h3', '[]', 0.5, 1, 'personal:alpha', 'human', ?, ?, 1)",
        (agent_mid, now, now),
    )
    con.execute("INSERT INTO memory_sources (memory_id, origin, created_at) VALUES (?, 'human', ?)", (agent_mid, now))
    con.execute(
        "INSERT INTO memory_revisions (revision_id, memory_id, version, operation, status, body, body_hash, tags, "
        "importance, valid_from, valid_to, recorded_at, temporal_origin) VALUES "
        "(?, ?, 1, 'add', 'confirmed', 'Agent obsidian memory', 'h3', '[]', 0.5, ?, NULL, ?, 'write_time')",
        ("rev_" + agent_mid[4:], agent_mid, now, now),
    )
    con.execute("INSERT INTO memory_vectors (memory_id, model, dim, embedding, created_at) VALUES (?, 'test-m', 2, ?, ?)", (agent_mid, b"\x00" * 8, now))
    con.execute("INSERT INTO memory_links (link_id, source_id, target_id, relation, origin, created_at) VALUES (?, ?, ?, 'derived_from', 'human', ?)", ("lnk_" + "8" * 32, rows[1][0], agent_mid, now))
    con.execute(
        "INSERT INTO memory_captures (capture_id, run_id, memory_id, task_id, state, attempts, written, linked, created_at, updated_at) "
        "VALUES (?, 'run-agent', ?, ?, 'queued', 0, 0, 0, ?, ?)",
        ("cap_" + "2" * 32, agent_mid, ROOT_TASK, now, now),
    )
    con.commit()
    assert [r[0] for r in con.execute("SELECT id FROM memory_fts WHERE memory_fts MATCH 'obsidian'")] == [agent_mid]
    assert [r[0] for r in con.execute("SELECT revision_id FROM memory_revision_fts WHERE memory_revision_fts MATCH 'obsidian'")] == ["rev_" + agent_mid[4:]]
    con.close()

    # Step 4: Downgrade 0009 -> 0008 preserves pre-existing rows + memory_captures with 0 FK violations & clean FTS
    _assert_atomic_failure(command.downgrade, "0008")
    _run(command.downgrade, "0008")
    con = sqlite3.connect(db_file)
    con.execute("PRAGMA foreign_keys = ON")
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    assert con.execute("SELECT count(*) FROM memory_entries").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM memory_sources").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM memory_revisions").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM memory_links").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM memory_vectors").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM memory_captures").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM memory_fts WHERE memory_fts MATCH 'obsidian'").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM memory_revision_fts WHERE memory_revision_fts MATCH 'obsidian'").fetchone()[0] == 0
    assert [r[0] for r in con.execute("SELECT id FROM memory_fts WHERE memory_fts MATCH 'coffee'")] == [rows[0][0]]
    assert [r[0] for r in con.execute("SELECT revision_id FROM memory_revision_fts WHERE memory_revision_fts MATCH 'coffee'")] == ["rev_" + rows[0][0][4:]]
    cols = {r[1] for r in con.execute("PRAGMA table_info(memory_entries)")}
    assert "owner_agent_id" not in cols
    con.close()


# ── 7. REST Agent Hub API, MCP Parity, CLI Parity, and #892 Safety ───────────

@pytest.fixture
def api_client(memdb, tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    return TestClient(create_app())


TOKEN = {"Authorization": "Bearer nabla-test-api-token-0123456789abcdefghijklm"}


@pytest.mark.no_api_auth
@pytest.mark.usefixtures("local_task_connections")
def test_agent_hub_rest_api_crud_isolation_share_and_task_context(api_client):
    _write_task(ROOT_TASK, {"connection": "conn-a", "manager": "personal:alpha", "target": {"agent_id": "codex"}})
    _write_task(CHILD_TASK, {"parent_task": ROOT_TASK, "connection": "conn-a", "target": {"agent_id": "codex"}})

    # Owner creates, lists/searches, reads, edits (body + status), and shares via Agent Hub routes
    created = api_client.post("/api/memory/agents/personal:alpha", headers=TOKEN,
                              json={"body": "Alpha prefers pytest over unittest.", "tags": ["testing"]})
    assert created.status_code == 200, created.text
    mid = created.json()["id"]
    assert created.json()["scope"] == "agent" and created.json()["owner_agent_id"] == "personal:alpha"

    listed = api_client.get("/api/memory/agents/personal:alpha", headers=TOKEN, params={"q": "pytest", "mode": "keyword"})
    assert listed.status_code == 200 and [r["id"] for r in listed.json()["results"]] == [mid]
    assert api_client.get("/api/memory/agents/personal:beta", headers=TOKEN, params={"q": "pytest", "mode": "keyword"}).json()["results"] == []

    # Cross-agent path returns 404
    assert api_client.get(f"/api/memory/agents/personal:beta/{mid}", headers=TOKEN).status_code == 404
    assert api_client.patch(f"/api/memory/agents/personal:beta/{mid}", headers=TOKEN, json={"body": "nope"}).status_code == 404
    assert api_client.delete(f"/api/memory/agents/personal:beta/{mid}", headers=TOKEN).status_code == 404

    # Edit body and verify revision
    edited = api_client.patch(f"/api/memory/agents/personal:alpha/{mid}", headers=TOKEN,
                              json={"body": "Alpha prefers pytest -q for fast runs.", "expected_version": 1})
    assert edited.status_code == 200 and edited.json()["version"] == 2
    assert api_client.get(f"/api/memory/agents/personal:alpha/{mid}", headers=TOKEN).json()["body"] == "Alpha prefers pytest -q for fast runs."

    # Share into CHILD_TASK -> stored under ROOT_TASK and visible via task context endpoint
    shared = api_client.post(f"/api/memory/agents/personal:alpha/{mid}/share", headers=TOKEN, json={"task_id": CHILD_TASK})
    assert shared.status_code == 200 and shared.json()["root_task_id"] == ROOT_TASK

    ctx = api_client.get(f"/api/memory/tasks/{CHILD_TASK}/context", headers=TOKEN, params={"mode": "keyword"})
    assert ctx.status_code == 200
    body = ctx.json()
    assert body["root_task_id"] == ROOT_TASK and len(body["results"]) == 1
    assert body["participants"]["manager"] == "personal:alpha"

    # Memory key for Agent Beta gets 404 on Alpha's agent routes and on unauthorized task context
    keys = api_client.app.state.manager.memory_keys
    beta_key = keys.issue(run_id="run-beta", agent_id="beta", owner_agent_id="personal:beta",
                          task_ids=[], session_id="s-beta")
    hdr = {"x-nabla-memory-key": beta_key}
    assert api_client.get(f"/api/memory/agents/personal:alpha/{mid}", headers=hdr).status_code == 404
    assert api_client.get("/api/memory/agents/personal:alpha", headers=hdr).json()["results"] == []
    assert api_client.get(f"/api/memory/tasks/{ROOT_TASK}/context", headers=hdr).status_code == 404

    # Owner deletes Alpha's agent memory
    deleted = api_client.delete(f"/api/memory/agents/personal:alpha/{mid}", headers=TOKEN)
    assert deleted.status_code == 200 and deleted.json()["forgotten"] is True
    assert api_client.get(f"/api/memory/agents/personal:alpha/{mid}", headers=TOKEN).status_code == 404


def test_cli_parity_for_agent_memory_share_and_task_context(monkeypatch, capsys):
    calls: list[tuple] = []

    class _FakeClient:
        def _go(self, *c):
            calls.append(c)
            return self.reply

        def get(self, p):
            return self._go("GET", p)

        def post(self, p, b=None):
            return self._go("POST", p, b)

        def patch(self, p, b):
            return self._go("PATCH", p, b)

        def delete(self, p):
            return self._go("DELETE", p)

        def close(self):
            pass

    fake = _FakeClient()
    monkeypatch.setattr(cli_api, "Client", lambda: fake)
    mid = "mem_" + "a" * 32

    fake.reply = {"owner_agent_id": "personal:alpha", "results": [{"id": mid, "status": "confirmed", "body": "hi"}]}
    assert cli.main(["memory", "agent", "search", "personal:alpha", "hi", "--json"]) == 0
    assert calls[-1] == ("GET", "/api/memory/agents/personal%3Aalpha?limit=20&q=hi")

    fake.reply = {"id": mid, "scope": "agent", "owner_agent_id": "personal:alpha"}
    assert cli.main(["memory", "agent", "add", "personal:alpha", "Remember this", "--tags", "ops"]) == 0
    assert calls[-1] == ("POST", "/api/memory/agents/personal%3Aalpha", {"body": "Remember this", "kind": "semantic", "tags": ["ops"]})

    fake.reply = {"id": mid, "version": 2}
    assert cli.main(["memory", "agent", "edit", "personal:alpha", mid, "Updated body", "--expected-version", "1"]) == 0
    assert calls[-1] == ("PATCH", f"/api/memory/agents/personal%3Aalpha/{mid}", {"body": "Updated body", "expected_version": 1})

    fake.reply = {"id": mid, "forgotten": True}
    assert cli.main(["memory", "agent", "delete", "personal:alpha", mid]) == 0
    assert calls[-1] == ("DELETE", f"/api/memory/agents/personal%3Aalpha/{mid}")

    fake.reply = {"id": "mem_" + "b" * 32, "root_task_id": ROOT_TASK}
    assert cli.main(["memory", "share", mid, ROOT_TASK]) == 0
    assert calls[-1] == ("POST", f"/api/memory/{mid}/share", {"task_id": ROOT_TASK})

    fake.reply = {"root_task_id": ROOT_TASK, "results": []}
    assert cli.main(["memory", "task-context", ROOT_TASK, "schema"]) == 0
    assert calls[-1] == ("GET", f"/api/memory/tasks/{ROOT_TASK}/context?limit=20&q=schema")


# ── 8. Review P1/P2 regression tests ──────────────────────────────────────────

@pytest.mark.usefixtures("local_task_connections")
def test_phase1_personal_agent_manager_and_terminal_executor_revocation(memdb, clock):
    """P1-2 & P1-3: Phase 1 의 `kind: 'personal_agent'` 관리자 형식 호환 및 완료·실패·거절·중단 실행자 권한 회수."""
    s = _store(clock)
    _write_task(ROOT_TASK, {
        "connection": "conn-a",
        "status": "completed",
        "manager": {"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        "target": {"agent_id": "done-exec"},
    })
    failed_child = "task_" + "5" * 32
    rejected_child = "task_" + "6" * 32
    _write_task(failed_child, {"parent_task": ROOT_TASK, "connection": "conn-a", "status": "failed", "target": {"agent_id": "fail-exec"}})
    _write_task(rejected_child, {"parent_task": ROOT_TASK, "connection": "conn-a", "status": "rejected", "target": {"agent_id": "rej-exec"}})
    _write_task(CHILD_TASK, {"parent_task": ROOT_TASK, "connection": "conn-a", "status": "running", "target": {"agent_id": "live-exec"}})

    mgr = _agent_caller("personal:alpha", by_agent="alpha")
    live = _agent_caller("roster:live-exec", by_agent="live-exec")
    done = _agent_caller("roster:done-exec", by_agent="done-exec", task_ids=frozenset({ROOT_TASK}))
    failed = _agent_caller("roster:fail-exec", by_agent="fail-exec", task_ids=frozenset({ROOT_TASK, failed_child}))
    rejected = _agent_caller("roster:rej-exec", by_agent="rej-exec", task_ids=frozenset({ROOT_TASK, rejected_child}))

    # Phase 1 `personal_agent` manager and active executor can write & read
    w = s.write(mgr, WriteRequest(scope="task", task_id=ROOT_TASK, body="Phase 1 manager wrote context."))
    assert w["task_id"] == ROOT_TASK
    assert s.read(live, w["id"])["body"] == "Phase 1 manager wrote context."

    # Completed, failed, and rejected executors lose access even without `handed_off_to`
    for former in (done, failed, rejected):
        with pytest.raises(MemoryDenied):
            s.read(former, w["id"])
        with pytest.raises(MemoryDenied):
            s.write(former, WriteRequest(scope="task", task_id=ROOT_TASK, body="Former executor write."))


def test_task_policy_and_core_blocks_fail_closed_and_enforce_d550_tenant(memdb, clock):
    """P1-4, P1-5 & P2-5(core): 문서 부재 시 fail-closed, D550 테넌트 격리, Task Core Block 권한 검증."""
    from backend.memory import core as core_memory

    s = _store(clock)
    # P1-4: Delegated task not on disk -> fail-closed even when Caller.task_ids contains it
    ghost_task = "task_" + "f" * 32
    owner_ghost = s.write(HUMAN, WriteRequest(scope="task", task_id=ghost_task, body="Ghost task memory."))
    ghost_agent = _agent_caller("roster:codex", by_agent="codex", task_ids=frozenset({ghost_task}))
    with pytest.raises(MemoryDenied):
        s.write(ghost_agent, WriteRequest(scope="task", task_id=ghost_task, body="Must fail closed."))
    with pytest.raises(MemoryDenied):
        s.read(ghost_agent, owner_ghost["id"])
    assert s.search(ghost_agent, SearchQuery(query="Ghost", scopes=["task"], mode="keyword"))["results"] == []

    # P1-5: D550 tenant isolation across Task Shared Context
    tasks.put_connection("conn-t1", {"kind": "personal", "service": "other", "tenant": "alice", "can": {"memory_read": True, "memory_write": True}})
    _write_task(ROOT_TASK, {
        "connection": "conn-t1",
        "status": "running",
        "manager": {"kind": "personal_agent", "id": "alpha"},
        "target": {"agent_id": "codex"},
        "participants": [{"ref": "personal:reader", "access": "read"}],
    })
    alice_mgr = Caller(kind="agent", owner_id="tenant:alice", agent_id="alpha", owner_agent_id="personal:alpha", session_id="s-a")
    bob_mgr = Caller(kind="agent", owner_id="tenant:bob", agent_id="alpha", owner_agent_id="personal:alpha", session_id="s-b")
    local_exec = Caller(kind="agent", owner_id=None, agent_id="codex", owner_agent_id="roster:codex", session_id="s-l")
    alice_reader = Caller(kind="agent", owner_id="tenant:alice", agent_id="reader", owner_agent_id="personal:reader", session_id="s-r")

    t_mem = s.write(alice_mgr, WriteRequest(scope="task", task_id=ROOT_TASK, body="Tenant Alice task context."))
    assert t_mem["task_id"] == ROOT_TASK
    for wrong_tenant in (bob_mgr, local_exec):
        with pytest.raises(MemoryDenied):
            s.read(wrong_tenant, t_mem["id"])
        with pytest.raises(MemoryDenied):
            s.write(wrong_tenant, WriteRequest(scope="task", task_id=ROOT_TASK, body="Cross-tenant write."))
        assert s.search(wrong_tenant, SearchQuery(query="Alice", scopes=["task"], mode="keyword"))["results"] == []

    # P2-5: Task Core Block enforces server-verified delegated task permissions (read-only & missing task fail-closed)
    blk = core_memory.write(s, alice_mgr, {"target": "core", "scope": "task", "task_id": ROOT_TASK,
                                           "label": "plan", "body": "Initial plan", "expected_version": 0})
    assert blk["created"] is True
    with pytest.raises(MemoryDenied):
        core_memory.write(s, alice_reader, {"target": "core", "scope": "task", "task_id": ROOT_TASK,
                                            "label": "ro", "body": "Read-only should fail", "expected_version": 0})
    with pytest.raises(MemoryDenied):
        core_memory.write(s, ghost_agent, {"target": "core", "scope": "task", "task_id": ghost_task,
                                           "label": "ghost", "body": "Fail closed", "expected_version": 0})


@pytest.mark.usefixtures("local_task_connections")
def test_root_task_lineage_query_decay_atomicity_and_idempotency_compat(memdb, clock):
    """P2-1(계보 조회·쇠퇴 일관성), P2-2(share_to_task 원자성), P2-3(request_id 멱등 호환성), P1-6(canonical_agent_id 비추론)."""
    from datetime import timedelta
    from backend.memory import graph as memory_graph

    # P1-6: canonical_agent_id NEVER infers from by_agent (`agent_id`)
    inferred = Caller(kind="agent", agent_id="personal:alpha", owner_agent_id=None)
    assert inferred.canonical_agent_id is None

    # P2-3: _writer_key & _payload_hash match pre-Phase-2 4-field format for existing scopes
    c = Caller(kind="agent", owner_id="tenant:alice", agent_id="codex", owner_agent_id="roster:codex", connection="c1")
    assert MemoryStore._writer_key(c) == "agent|tenant:alice|codex|c1"
    r_legacy = WriteRequest(scope="personal", body="hello")
    assert MemoryStore._payload_hash(r_legacy) == MemoryStore._payload_hash(WriteRequest(scope="personal", body="hello", owner_agent_id=None))

    # P2-1: Root task query includes legacy child-task memory AND active child prevents premature root decay
    s = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks_ttl=0)
    _write_task(ROOT_TASK, {
        "connection": "conn-a",
        "status": "completed",
        "updated_at": (clock.at - timedelta(days=20)).isoformat().replace("+00:00", "Z"),
        "manager": {"kind": "personal_agent", "id": "alpha"},
    })
    _write_task(CHILD_TASK, {
        "parent_task": ROOT_TASK,
        "connection": "conn-a",
        "status": "running",
        "updated_at": clock.at.isoformat().replace("+00:00", "Z"),
        "target": {"agent_id": "codex"},
    })
    # Seed a legacy child-task row directly via owner + a root-task candidate via active executor
    child_row = s.write(HUMAN, WriteRequest(scope="task", task_id=ROOT_TASK, body="Root context stays alive."))
    # Simulate pre-Phase-2 legacy row stored under CHILD_TASK id
    legacy_id = s.write(HUMAN, WriteRequest(scope="task", task_id=ROOT_TASK, body="Legacy child note."))["id"]
    with memory_database.begin() as conn:
        conn.execute(sa.update(db.memory_entries).where(db.memory_entries.c.id == legacy_id).values(task_id=CHILD_TASK))
    exec_caller = _agent_caller("roster:codex", by_agent="codex")
    cand = s.write(exec_caller, WriteRequest(scope="task", task_id=CHILD_TASK, body="Active follow-up finding."))
    assert cand["task_id"] == ROOT_TASK
    # Querying ROOT_TASK returns BOTH root and legacy child rows, and active child keeps candidate alive!
    found = s.search(exec_caller, SearchQuery(scopes=["task"], task_id=ROOT_TASK, mode="keyword"))
    found_ids = {r["id"] for r in found["results"]}
    assert {child_row["id"], legacy_id, cand["id"]} <= found_ids
    assert s.read(exec_caller, cand["id"])["status"] == "inferred"

    # P2-2: Atomicity of share_to_task — if link creation hits MAX_LINKS, task memory write rolls back completely
    alpha = _agent_caller("personal:alpha", by_agent="alpha")
    src = s.write(alpha, WriteRequest(scope="agent", body="Atomic share rollback probe."))
    for i in range(memory_graph.MAX_LINKS):
        peer = s.write(alpha, WriteRequest(scope="agent", body=f"Filler link target {i}."))
        memory_graph.link(s, alpha, src["id"], peer["id"], "related")
    before_count = len(s.search(HUMAN, SearchQuery(scopes=["task"], task_id=ROOT_TASK, mode="keyword", limit=50))["results"])
    with pytest.raises(MemoryInvalid, match="at most"):
        s.share_to_task(alpha, src["id"], ROOT_TASK)
    after_count = len(s.search(HUMAN, SearchQuery(scopes=["task"], task_id=ROOT_TASK, mode="keyword", limit=50))["results"])
    assert after_count == before_count


@pytest.mark.no_api_auth
def test_chat_engine_agent_scope_root_task_and_agent_rest_replace_guard(api_client):
    """P1-6(Chat 엔진 agent scope + 위임 스레드 root Task 저장) & P2-5(Agent REST cross-replace 404)."""
    from backend import chat_engine, engine_threads, task_threads

    # P2-5: POST /api/memory/agents/personal:alpha with operation=replace targeting beta's memory must return 404
    beta_mem = api_client.post("/api/memory/agents/personal:beta", headers=TOKEN,
                               json={"body": "Beta owned memory."}).json()
    cross = api_client.post("/api/memory/agents/personal:alpha", headers=TOKEN, json={
        "operation": "replace", "id": beta_mem["id"], "body": "Cross overwrite", "expected_version": 1,
    })
    assert cross.status_code == 404

    # P1-6: Chat engine writes `kind="agent"` and writes `kind="task"` to root Task ID on delegated task thread
    roster.save_agent({
        "id": "eng_rev", "name": "Engine Reviewer", "runtime": "cli", "harness_mode": "inherit",
        "engine": {"model_id": "claude-code"}, "harness": {},
        "capabilities": {"agentic": True, "permission": "enforced"}, "source": "user",
        "provenance": {"source": "form", "imported_at": None, "origin": "Agent Hub", "checksum": None, "made_as": "custom"},
    })
    chat_engine.write_setting("eng_rev", enabled=True)
    conn = tasks.put_connection(chat_engine.CONNECTION_ID, {
        "kind": "local",
        "can": {"chat_engine": True, "memory_read": True, "memory_write": True},
    })
    tid_uuid = "11111111-1111-4111-8111-111111111111"
    _write_task(ROOT_TASK, {"connection": chat_engine.CONNECTION_ID, "status": "running", "target": {"agent_id": "eng_rev"}})
    _write_task(CHILD_TASK, {
        "parent_task": ROOT_TASK,
        "connection": chat_engine.CONNECTION_ID,
        "status": "running",
        "target": {"agent_id": "eng_rev"},
        "runs": [task_threads._entry(tid_uuid, "m1", "r1")],
    })
    engine_threads._write({
        "schema": engine_threads.SCHEMA,
        "thread_id": tid_uuid,
        "caller": {"kind": "task", "key": CHILD_TASK},
        "dispatches": [],
    })
    # Specialized agent writes to its own agent scope via chat engine
    a_res = chat_engine.memory_write(conn, {"threadId": tid_uuid, "agentId": "eng_rev",
                                            "kind": "agent", "body": "Engine agent private heuristic."})
    assert a_res["entry"]["kind"] == "agent" and a_res["entry"]["ownerAgentId"] == "roster:eng_rev"
    # Same agent writing `kind="task"` on a delegated task thread stores on ROOT_TASK, not `engine:<thread>`
    t_res = chat_engine.memory_write(conn, {"threadId": tid_uuid, "agentId": "eng_rev",
                                            "kind": "task", "body": "Shared root task finding from engine."})
    saved_t = api_client.get(f"/api/memory/{t_res['entry']['id']}", headers=TOKEN).json()
    assert saved_t["task_id"] == ROOT_TASK


def test_task_retry_revokes_the_previous_run_even_when_its_record_has_no_status(memdb, clock):
    s = _store(clock)
    _write_task(ROOT_TASK, {"status": "failed", "runs": [{"run_id": "run-old", "kind": "initial"}]})
    old = _agent_caller("roster:codex", run_id="run-old", task_ids=frozenset({ROOT_TASK}))
    new = _agent_caller("roster:codex", run_id="run-new")
    req = WriteRequest(scope="task", task_id=ROOT_TASK, body="A finding from the current run.")
    with pytest.raises(MemoryDenied):
        s.write(old, req)
    _write_task(ROOT_TASK, {
        "status": "running", "assignee": {"agent_id": "codex"},
        "runs": [{"run_id": "run-old"}, {"run_id": "run-new", "retry_of": "run-old", "kind": "retry"}],
    })
    assert s.write(new, req)["task_id"] == ROOT_TASK
    with pytest.raises(MemoryDenied):
        s.write(old, req)


@pytest.mark.parametrize("broken", ["missing_parent", "cycle", "missing_connection", "unreadable_connection"])
def test_broken_task_documents_do_not_grant_roster_agents_access(memdb, clock, monkeypatch, broken):
    s = _store(clock)
    original = {"status": "running", "target": {"agent_id": "codex"}}
    _write_task(ROOT_TASK, original)
    row = s.write(HUMAN, WriteRequest(scope="task", task_id=ROOT_TASK, body="Original task context."))
    if broken == "missing_parent":
        _write_task(ROOT_TASK, {**original, "parent_task": CHILD_TASK})
    elif broken == "cycle":
        _write_task(CHILD_TASK, {"parent_task": ROOT_TASK})
        _write_task(ROOT_TASK, {**original, "parent_task": CHILD_TASK})
    else:
        _write_task(ROOT_TASK, {**original, "connection": "missing"})
        if broken == "unreadable_connection":
            def unreadable(_connection):
                raise PermissionError("cannot read connection")
            monkeypatch.setattr(tasks, "get_connection", unreadable)
    agent = _agent_caller("roster:codex", task_ids=frozenset({ROOT_TASK}))
    with pytest.raises(MemoryDenied):
        s.read(agent, row["id"])
    with pytest.raises(MemoryDenied):
        s.write(agent, WriteRequest(scope="task", task_id=ROOT_TASK, body="Must stay private."))
    assert s.search(agent, SearchQuery(scopes=["task"]))["results"] == []


@pytest.mark.parametrize("status", ["rejected", "withdrawn"])
def test_closed_child_no_longer_holds_root_task_memory_open(memdb, clock, status):
    from datetime import timedelta

    s = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks_ttl=0)
    _write_task(ROOT_TASK, {"manager": "personal:alpha"})
    writer = _agent_caller("personal:alpha")
    row = s.write(writer, WriteRequest(scope="task", task_id=ROOT_TASK, body="An unconfirmed finding."))
    closed_at = clock.at.isoformat()
    _write_task(ROOT_TASK, {"manager": "personal:alpha", "status": "completed", "updated_at": closed_at})
    _write_task(CHILD_TASK, {"status": status, "parent_task": ROOT_TASK, "updated_at": closed_at})
    clock.at += timedelta(days=15)
    assert s.decay()["task_closed"] == 1
    assert s.read(HUMAN, row["id"])["status"] == "retired"


@pytest.mark.parametrize("explicit", [True, False])
def test_pre_root_request_id_replays_saved_entry_and_core_block(memdb, clock, explicit):
    from backend.memory import core as core_memory

    s = _store(clock)
    agent = _agent_caller("personal:alpha", task_ids=frozenset({CHILD_TASK}))
    _write_task(ROOT_TASK, {"manager": "personal:alpha"})
    _write_task(CHILD_TASK, {"manager": "personal:alpha"})
    destination = CHILD_TASK if explicit else None
    entry_req = WriteRequest(scope="task", task_id=destination, body="Legacy child context.", request_id="legacy-entry")
    core_req = {"target": "core", "scope": "task", "task_id": destination, "label": "notes",
                "body": "Legacy child notes.", "expected_version": 0, "request_id": "legacy-core"}
    entry = s.write(agent, entry_req)
    block = core_memory.write(s, agent, core_req)
    _write_task(CHILD_TASK, {"parent_task": ROOT_TASK})
    assert s.write(agent, entry_req) == entry
    assert core_memory.write(s, agent, core_req) == block
    with pytest.raises(MemoryConflict):
        s.write(agent, WriteRequest(scope="task", task_id=destination, body="Changed text.", request_id="legacy-entry"))

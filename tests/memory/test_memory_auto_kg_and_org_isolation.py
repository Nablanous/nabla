"""자동 지식 그래프(KG) · 그래프 확장 검색 · 개인 기본 기억 · 외부 연결 격리(코어 OSS 호환) 통합 시험."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from backend import chat_engine, projects, tasks
from backend.db import memory_entries as E
from backend.memory import capture, contexts, database as memdb_mod, graph, kg
from backend.memory.models import Caller, MemoryDenied, MemoryNotFound, SearchQuery, write_request
from backend.memory.store import MemoryStore


def _store(clock) -> MemoryStore:
    return MemoryStore(clock=clock, decay_every=0, closed_tasks=lambda: {}, embedder=None)


# ── 1. 결정적 제로-LLM 지식 그래프 추출 및 유사도 ────────────────────────────
def test_kg_extract_concepts_filters_secrets_and_ids_and_bridges_short_to_long():
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    body = (
        f"Migrated `memory.sqlite` with SQLite WAL mode in backend/memory/database.py "
        f"for mem_{'a' * 32} and usr_{'b' * 32}. Never keep {secret} or <redacted>."
    )
    concepts = kg.extract_concepts(body, tags=["auto-capture", "chat-episode", "sqlite", "storage"])
    ids = {c["id"] for c in concepts}
    assert "concept:sqlite" in ids and "concept:storage" in ids and "concept:database.py" in ids
    assert "concept:auto-capture" not in ids and "concept:chat-episode" not in ids
    assert not any("ghp_" in c["id"] or "mem_" in c["id"] or "usr_" in c["id"] or "redacted" in c["id"] for c in concepts)

    # 짧은 결정 사항과 긴 Chat 에피소드 사이를 개체·파일·태그 겹침으로 자동 연결한다
    short_fact = "SQLite WAL mode is enabled in database.py for memory.sqlite storage."
    long_episode = (
        'Chat episode: "Fix SQLite storage" completed.\n'
        "Task: Fix memory.sqlite empty view on Windows.\n"
        "Outcome: Switched backend/memory/database.py to memory.sqlite with WAL mode enabled and migrated legacy memory.db rows cleanly.\n"
        "Changed files: backend/memory/database.py, tests/memory/test_memory_database.py"
    )
    assert kg.similarity(short_fact, ["sqlite"], long_episode, ["chat-episode", "auto-capture"]) >= graph.AUTO_MIN

    # 한국어 어간 인식(메모리 · 데이터베이스 · 지식그래프)도 자동으로 이어진다
    ko_a = "메모리 데이터베이스를 SQLite WAL 모드로 설정해서 지식그래프를 저장한다."
    ko_b = "SQLite WAL 메모리 데이터베이스에 지식그래프 노드가 자동으로 기록된다."
    assert kg.similarity(ko_a, [], ko_b, []) >= graph.AUTO_MIN

    # 무관한 두 문장이 일반 명사 하나(cluster)만 겹쳐도 오탐 링크를 만들지 않는다
    assert kg.similarity("Alpha cluster sits in Seoul.", [], "Beta cluster sits in Busan.", []) < graph.AUTO_MIN


# ── 2. 자동 링크 생성 + 글로벌 그래프 개요 + ACL 동등성 ──────────────────────
def test_auto_linking_and_graph_overview_enforce_strict_acl(memdb, clock):
    store = _store(clock)
    owner = Caller()
    other_owner = Caller(owner_id="usr_someone_else")
    agent_a = Caller(kind="agent", agent_id="claude", owner_agent_id="roster:claude", task_ids=frozenset({"run:r1"}), session_id="run:r1/n1")
    agent_b = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({"run:r2"}), session_id="run:r2/n1")

    m1 = store.write(owner, write_request({
        "body": "SQLite WAL mode in database.py stores memory.sqlite locally.",
        "tags": ["sqlite", "storage"],
    }))
    m2 = store.write(owner, write_request({
        "body": "Migrated memory.sqlite schema in database.py with WAL checkpointing.",
        "tags": ["sqlite"],
    }))
    created_links = graph.auto_link_silent(store, owner, m2["id"])
    assert any({lnk["source"], lnk["target"]} == {m1["id"], m2["id"]} and lnk["origin"] == "auto" for lnk in created_links)

    # 에이전트 전용 비공개 기억과 다른 소유자의 기억은 각자 허가된 호출자에게만 보인다
    priv_a = store.write(agent_a, write_request({
        "scope": "agent",
        "body": "PrivateSecretTokenAlpha workflow note for agent_a only.",
        "tags": ["secret-only-tag"],
    }))
    other_m = store.write(other_owner, write_request({
        "scope": "personal",
        "body": "OtherOwnerPrivateNote about QuantumReactor design.",
        "tags": ["quantum-private"],
    }))

    # 소유자 개요: m1, m2, priv_a 포함, other_m 및 그 개념 허브는 절대 노출되지 않는다
    ov_owner = graph.overview(store, owner, include_concepts=True)
    owner_ids = {n["id"] for n in ov_owner["nodes"]}
    assert m1["id"] in owner_ids and m2["id"] in owner_ids and priv_a["id"] in owner_ids
    assert other_m["id"] not in owner_ids
    assert not any("quantum" in n["id"] for n in ov_owner["nodes"])
    assert ov_owner["stats"]["memory_links"] >= 1
    assert ov_owner["stats"]["concepts"] >= 1

    # agent_b 개요: 공용 personal 기억(m1, m2)은 보이지만 agent_a 의 비공개 기억과 그 개념 허브는 숨겨진다
    ov_b = graph.overview(store, agent_b, include_concepts=True)
    b_ids = {n["id"] for n in ov_b["nodes"]}
    assert m1["id"] in b_ids and m2["id"] in b_ids
    assert priv_a["id"] not in b_ids and other_m["id"] not in b_ids
    assert not any("secret-only-tag" in n["id"] for n in ov_b["nodes"])


# ── 3. HippoRAG 스타일 1-홉 그래프 확장 검색 ─────────────────────────────────
def test_graph_augmented_search_surfaces_1hop_neighbor_without_leaking_unreadable(memdb, clock):
    store = _store(clock)
    owner = Caller()
    agent_a = Caller(kind="agent", agent_id="claude", owner_agent_id="roster:claude", task_ids=frozenset({"run:r1"}), session_id="run:r1/n1")
    agent_b = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex", task_ids=frozenset({"run:r2"}), session_id="run:r2/n1")

    m_gateway = store.write(owner, write_request({
        "body": "Atlas billing gateway routes checkout callbacks through Stripe.",
    }))
    m_rotation = store.write(owner, write_request({
        "body": "Production signing key rotates every Monday morning via Vault.",
    }))
    m_private = store.write(agent_a, write_request({
        "scope": "agent",
        "body": "Claude private draft key rotation note.",
    }))
    graph.link(store, owner, source=m_gateway["id"], target=m_rotation["id"], relation="related")
    graph.link(store, agent_a, source=m_gateway["id"], target=m_private["id"], relation="supports")

    # agent_b 가 "Atlas" 로 검색하면 직접 일치(m_gateway) + 1-홉 연결 기억(m_rotation)을 함께 받고,
    # 직접 일치가 먼저 오며, 권한 없는 agent_a 의 비공개 기억(m_private)은 절대 섞이지 않는다
    res = store.search(agent_b, SearchQuery(query="Atlas", mode="keyword", limit=10))
    ids = [r["id"] for r in res["results"]]
    assert ids[0] == m_gateway["id"]
    assert m_rotation["id"] in ids
    assert m_private["id"] not in ids


# ── 4. Chat 자동 캡처 -> 다른 에이전트 공유 + 자동 링크 + 등록 프로젝트 분리 ────
def test_chat_capture_shares_personal_and_project_memories_and_auto_links(memdb, tmp_path, monkeypatch):
    conn = {"id": "chat-engine", "kind": "local", "can": {"chat_engine": True, "memory_read": True, "memory_write": True}}

    store = MemoryStore(decay_every=0, closed_tasks=lambda: {}, embedder=None)
    existing = store.write(Caller(), write_request({
        "body": "Deployment pipeline uses Vite build and Playwright Chromium E2E tests in frontend/tests.",
        "tags": ["playwright", "vite"],
    }))

    captured = chat_engine.memory_capture(conn, {
        "threadId": "thr-alpha",
        "turnId": "turn-1",
        "agentId": "basic:claude",
        "title": "Verify Playwright Chromium E2E",
        "prompt": "Run Vite build and Playwright Chromium E2E tests in frontend/tests.",
        "finalOutput": "Decisions:\n- Keep isolated Playwright Chromium E2E tests running against Vite build on port 18922.\nVerified all suites pass cleanly.",
        "changedFiles": ["frontend/tests/memory-graph.spec.js"],
    })
    assert captured["status"] == capture.SAVED and captured["scope"] == "personal"

    # 다른 스레드의 다른 에이전트 + 외부 personal MCP 연결 모두 즉시 조회 가능
    other_thread = Caller(kind="agent", agent_id="basic:codex", connection="chat-engine",
                          task_ids=frozenset({"engine:thr-beta"}), session_id="engine:thr-beta")
    ext_conn = Caller(kind="agent", agent_id="grok-bot", connection="grok-bot", session_id="connection:grok-bot")
    for reader in (other_thread, ext_conn):
        found = store.search(reader, SearchQuery(query="Playwright", mode="keyword", limit=10))
        assert any(r["id"] == captured["id"] for r in found["results"])

    # 자동 링크가 기존 기억과 새 Chat 에피소드를 연결했다
    nbrs = graph.subgraph(store, Caller(), captured["id"], depth=1)
    assert any(n["id"] == existing["id"] for n in nbrs["nodes"])

    # 등록된 개인 프로젝트 작업 폴더에서는 project:<id> 범위로 저장된다
    proj_dir = tmp_path / "my-personal-app"
    proj_dir.mkdir()
    monkeypatch.setattr(projects, "key_for_path", lambda p: "p-personal-app" if str(p) == str(proj_dir) else None)
    proj_cap = chat_engine.memory_capture(conn, {
        "threadId": "thr-proj-1",
        "turnId": "turn-proj-1",
        "agentId": "basic:claude",
        "title": "Configure cache",
        "prompt": "Add Redis caching to the personal app API.",
        "finalOutput": "Decisions:\n- Added Redis TTL cache with 120s expiration for catalog queries in app/cache.py and verified unit tests.",
        "workspacePath": str(proj_dir),
    })
    assert proj_cap["status"] == capture.SAVED and proj_cap["taskId"] == contexts.project_of_key("p-personal-app")


# ── 5. 외부 개인 연결의 workspace/org 행 완전 차단 + 연구 연결 독립 유지 ────────
def test_personal_policy_blocks_external_connection_from_any_org_or_workspace_row(memdb, clock):
    """외부 개인 연결은 scope 값과 무관하게 workspace_id 또는 org_id 가 달린 어떤 행도 읽을 수 없다."""
    store = _store(clock)
    row = store.write(Caller(), write_request({"body": "Sensitive company roadmap Q4."}))
    with memdb_mod.writing(store.engine()).begin() as c:
        c.execute(sa.update(E).where(E.c.id == row["id"]).values(workspace_id="ws_" + "1" * 32, org_id="org_" + "1" * 32))

    ext_conn = Caller(kind="agent", agent_id="grok-bot", connection="grok-bot", session_id="connection:grok-bot")
    assert store.search(ext_conn, SearchQuery(query="roadmap", mode="keyword", limit=10))["results"] == []
    with pytest.raises((MemoryDenied, MemoryNotFound)):
        store.read(ext_conn, row["id"])


def test_research_connection_stays_isolated_even_with_memory_default_on():
    from backend import research_connection as rc

    doc = tasks.normalize_connection(
        rc.ID_EXAMPLE,
        {"kind": "local", "can": {rc.CAPABILITY: True, "delegate": False}, "allow": rc.envelope_allow(), "auto_accept": []},
    )
    assert doc["can"]["research_scan"] is True
    assert doc["can"]["memory_read"] is False and doc["can"]["memory_write"] is False
    with pytest.raises(tasks.Invalid, match="stands alone"):
        tasks.normalize_connection(
            rc.ID_EXAMPLE,
            {"kind": "local", "can": {rc.CAPABILITY: True, "delegate": False, "memory_read": True}, "allow": rc.envelope_allow(), "auto_accept": []},
        )

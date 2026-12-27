"""Persistent Agent v2 Phase 4 — 구조화 인수인계 · 단계별 체크포인트 · 침묵 감지 핵심 모델 시험.

다음을 검증한다:
1. 세 인수인계 유형(`share_context`, `transfer_manager`, `hand_off_execution`) 분리와 `proposed` 기본 생성.
2. 명시적 상태 전이(`accepted`, `declined`, `cancelled`, `superseded`) 및 종결 상태 불변성(409).
3. 동일 대상 중복·동시 활성 제안 방지(직렬화, 409) 및 권한 있는 `supersede_existing=True` 원자적 대체,
   `request_id` 멱등성.
4. `share_context` 승인 시 관리자·실행자 불변 + 선택적 root Task `participants` 부여.
5. `transfer_manager` 승인 시 Phase 1 `manager_revision` CAS(409), 실행 중 Task 거절(409),
   append-only `assignment_history`(`handoff_id`), 이전 관리자의 관리자급/참여자 권한 회수 + 이력 보존,
   Phase 2 `TaskPolicy`/`AgentPolicy` fail-closed 및 D550 테넌트 격리(이전 관리자의 `agent` 메모리와
   다른 Task 메모리는 비노출·비이전).
6. `hand_off_execution` 승인 시 `start_approval=True` 위임 Task 생성(자동 실행 없음) + `assignment_history` 기록.
7. 단계별 상시 체크포인트 기록·조회·멱등성·충돌(409)·root Task 정규화·fail-closed 접근 통제·중단 후 `get_handoff_pack` 재개.
8. 어시스턴트 침묵 감지(임계값 설정, `handoff.silence_detected` 1회 발행, dismiss, 체크포인트 복구, 자동 실행 0).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from backend import (
    audit,
    db,
    handoff_packs,
    handoff_silence,
    reports,
    roster,
    storage,
    task_checkpoints,
    tasks,
)
from backend.memory import database as memory_database
from backend.memory import store as store_mod
from backend.memory import task_access
from backend.memory.models import Caller, MemoryNotFound, WriteRequest
from backend.memory.store import MemoryStore

REV_STALE = "9999999999999999"


@pytest.fixture
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(tasks, "START_APPROVAL", True)
    return tmp_path


@pytest.fixture
def memdb(tmp_data, tmp_path_factory, monkeypatch, memory_on):
    from _memory_template import fresh_memory_db

    monkeypatch.setenv(db.ENV_URL, "")
    db.reset()
    fresh_memory_db(tmp_path_factory, tmp_data)
    memory_database.reset()
    monkeypatch.setattr(store_mod, "_store", None)
    yield tmp_data
    memory_database.reset()
    db.reset()


@pytest.fixture
def clock():
    t0 = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
    return lambda: t0


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _seed_agents(tmp_data) -> tuple[dict, dict]:
    """두 개인 에이전트(alpha, beta)와 로스터 실행 에이전트(codex-worker)를 등록한다."""
    tasks.put_connection("conn-req", {
        "kind": "local",
        "service": "other",
        "can": {"handoffs": True, "delegate": True},
        "allow": {"agents": ["codex-worker", "claude-worker"]},
    })
    tasks.put_connection("conn-alpha", {"kind": "personal", "service": "other", "can": {"handoffs": True, "memory_read": True}})
    tasks.put_connection("conn-beta", {"kind": "personal", "service": "other", "can": {"handoffs": True, "memory_read": True}})
    tasks.put_connection("conn-beta-nomem", {"kind": "personal", "service": "other", "can": {"handoffs": True, "memory_read": False}})
    tasks.put_connection("conn-outsider", {"kind": "personal", "service": "other", "can": {"handoffs": True}})
    tasks.put_connection("conn-tenant-b", {"kind": "personal", "service": "other", "tenant": "tenant-b", "can": {"handoffs": True}})

    alpha = reports.put_agent("alpha", {
        "name": "Alpha",
        "service": "dot",
        "connection": "conn-alpha",
    }, now=reports.utc_now())
    beta = reports.put_agent("beta", {
        "name": "Beta",
        "service": "hermes",
        "connection": "conn-beta",
    }, now=reports.utc_now())
    roster_dir = roster.roster_dir()
    roster_dir.mkdir(parents=True, exist_ok=True)
    for agent_id, name, model_id in (
        ("codex-worker", "Codex Worker", "codex"),
        ("claude-worker", "Claude Worker", "claude"),
    ):
        (roster_dir / f"{agent_id}.json").write_text(
            json.dumps({
                "id": agent_id,
                "name": name,
                "runtime": "cli",
                "engine": {"model_id": model_id},
            }),
            encoding="utf-8",
        )
    return alpha, beta


def _make_task(
    task_id: str,
    *,
    status: str = "completed",
    manager: dict | None = None,
    assignee: dict | None = None,
    participants: list | None = None,
    connection: str = "conn-alpha",
    created_at: str = "2026-10-12T00:00:00Z",
    updated_at: str | None = None,
    tenant: str | None = None,
    parent_task: str | None = None,
    goal: str = "Ship persistent agent structured handoff",
) -> dict:
    doc = {
        "id": task_id,
        "status": status,
        "connection": connection,
        "permission": "plan",
        "brief": {
            "task": goal,
            "context": "Phase 4 structured handoff task context",
            "completion_criteria": ["Verify handoff pack", "Resume cleanly"],
        },
        "created_at": created_at,
        "updated_at": updated_at or created_at,
        "runs": [],
    }
    if manager is not None:
        doc["manager"] = manager
        doc["manager_version"] = 1
        doc["assignment_history"] = [{
            "at": created_at,
            "role": "manager",
            "action": "assigned",
            "from": None,
            "to": manager,
            "by": {"kind": "human", "id": "owner"},
            "reason": "initial",
        }]
    if assignee is not None:
        doc["assignee"] = assignee
    if participants is not None:
        doc["participants"] = participants
    if tenant is not None:
        doc["tenant"] = tenant
    if parent_task is not None:
        doc["parent_task"] = parent_task
    tasks.tasks_dir().mkdir(parents=True, exist_ok=True)
    path = tasks.tasks_dir() / f"{task_id}.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return doc


# ── 1. Lifecycle, separation of 3 types, conflict prevention, idempotency ────

def test_structured_handoff_lifecycle_conflict_and_idempotency(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "a" * 32
    doc = _make_task(
        tid,
        status="completed",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    rev1 = tasks.manager_revision_of(doc)
    conn_alpha = tasks.get_connection("conn-alpha")
    conn_beta = tasks.get_connection("conn-beta")

    # Proposed-first default: submitting never mutates manager or starts execution
    payload = {
        "request_id": "req-transfer-1",
        "ref": tid,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "beta"},
        "base_manager_revision": rev1,
        "goal": "Transfer manager from Alpha to Beta",
        "completed": ["Finished initial plan"],
        "remaining": ["Verify integration"],
        "open_questions": ["Should we keep threshold at 15m?"],
        "blockers": ["Waiting for schema sign-off"],
    }
    created, is_new = handoff_packs.submit_pack(conn_alpha, payload)
    assert is_new is True
    assert created["status"] == "proposed"
    assert created["handoff_type"] == "transfer_manager"
    assert created["target_manager"]["id"] == "beta"
    assert created["expected_manager_revision"] == rev1
    assert tasks.manager_of(tasks.read_task(tid))["id"] == "alpha"

    # Idempotency: identical request_id returns existing handoff
    replay, is_new2 = handoff_packs.submit_pack(conn_alpha, payload)
    assert is_new2 is False
    assert replay["already_submitted"] is True
    assert replay["handoff_id"] == created["handoff_id"]

    # Duplicate active proposal on same target & type is rejected (409 Conflict)
    with pytest.raises(tasks.Conflict):
        handoff_packs.submit_pack(conn_alpha, {
            "request_id": "req-transfer-2",
            "ref": tid,
            "handoff_type": "transfer_manager",
            "target_manager": {"kind": "personal_agent", "id": "beta"},
            "goal": "Duplicate transfer proposal",
            "completed": [],
            "remaining": [],
        })

    # Unrelated peer cannot supersede Alpha's active proposal (403 Forbidden)
    tasks.grant_task_participant(tid, {"kind": "personal_agent", "id": "beta"}, access="read")
    with pytest.raises(tasks.Forbidden):
        handoff_packs.submit_pack(conn_beta, {
            "request_id": "req-transfer-hijack",
            "ref": tid,
            "handoff_type": "transfer_manager",
            "target_manager": {"kind": "personal_agent", "id": "beta"},
            "goal": "Hijack attempt",
            "completed": [],
            "remaining": [],
            "supersede_existing": True,
        })

    # Original proposer CAN atomically supersede with supersede_existing=True
    replacement, is_new3 = handoff_packs.submit_pack(conn_alpha, {
        "request_id": "req-transfer-3",
        "ref": tid,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "beta"},
        "base_manager_revision": rev1,
        "goal": "Updated transfer manager proposal",
        "completed": ["Finished initial plan"],
        "remaining": ["Verify integration"],
        "supersede_existing": True,
    })
    assert is_new3 is True
    assert replacement["status"] == "proposed"
    assert created["handoff_id"] in replacement["superseded"]

    old_view = handoff_packs.owner_get_pack(handoff_id=created["handoff_id"])["handoff"]
    assert old_view["status"] == "superseded"
    assert old_view["superseded_by"] == replacement["handoff_id"]

    # Terminal state immutability: superseded handoff cannot be decided again (409)
    with pytest.raises(tasks.Conflict):
        asyncio.run(handoff_packs.decide_handoff_async(created["handoff_id"], "accept"))

    # Decline & cancel explicit transitions work and become terminal
    declined = asyncio.run(handoff_packs.decide_handoff_async(
        replacement["handoff_id"], "decline", note="Not ready yet",
    ))
    assert declined["handoff"]["status"] == "declined"
    assert declined["handoff"]["decision_note"] == "Not ready yet"
    with pytest.raises(tasks.Conflict):
        asyncio.run(handoff_packs.decide_handoff_async(replacement["handoff_id"], "cancel"))

    cancel_prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "req-cancel-1",
        "ref": tid,
        "handoff_type": "share_context",
        "target_agent": {"kind": "personal_agent", "id": "beta"},
        "goal": "Share context draft",
        "completed": [],
        "remaining": [],
    })
    cancelled = asyncio.run(handoff_packs.decide_handoff_async(
        cancel_prop["handoff_id"], "cancel", note="No longer needed",
    ))
    assert cancelled["handoff"]["status"] == "cancelled"


# ── 2. share_context keeps manager/executor intact & grants participants ─────

def test_share_context_accept_preserves_manager_and_executor_and_grants_participant(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "b" * 32
    doc = _make_task(
        tid,
        status="completed",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        assignee={"agent_id": "codex-worker"},
    )
    rev1 = tasks.manager_revision_of(doc)
    prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "req-share-1",
        "ref": tid,
        "handoff_type": "share_context",
        "target_agent": {"kind": "personal_agent", "id": "beta"},
        "goal": "Share findings with Beta without changing manager or executor",
        "completed": ["Collected baseline metrics"],
        "remaining": ["Review metrics"],
    })
    assert prop["status"] == "proposed"

    # Before accept, Beta cannot read the task pack (fail-closed)
    conn_beta = tasks.get_connection("conn-beta")
    with pytest.raises(tasks.Forbidden):
        handoff_packs.get_pack(conn_beta, ref=tid)

    res = asyncio.run(handoff_packs.decide_handoff_async(prop["handoff_id"], "accept"))
    assert res["handoff"]["status"] == "accepted"
    assert res["effect"]["manager_preserved"] is True
    assert res["effect"]["executor_preserved"] is True
    assert res["effect"]["participant_granted"]["id"] == "beta"

    updated = tasks.read_task(tid)
    assert tasks.manager_of(updated)["id"] == "alpha"
    assert tasks.manager_revision_of(updated) == rev1
    assert updated["assignee"] == {"agent_id": "codex-worker"}
    assert any(p["id"] == "beta" and p["kind"] == "personal_agent" and not p.get("revoked") for p in updated.get("participants", []))

    # Now Beta CAN read the one-click handoff pack for the task
    pack = handoff_packs.get_pack(conn_beta, ref=tid)
    assert pack["task_pack"]["manager"]["id"] == "alpha"
    assert pack["task_pack"]["executor"]["id"] == "codex-worker"
    assert pack["task_pack"]["read_only"] is True
    assert pack["task_pack"]["auto_executed"] is False


# ── 3. transfer_manager CAS, running 409, revocation & Phase 2 memory isolation ─

def test_transfer_manager_cas_running_guard_revocation_and_memory_isolation(memdb, clock):
    _seed_agents(memdb)
    tid_a = "task_" + "c" * 32
    tid_b = "task_" + "d" * 32
    doc_a_init = _make_task(
        tid_a,
        status="running",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        participants=[{"kind": "personal_agent", "id": "alpha", "access": "write"}],
        goal="Migrate billing pipeline",
    )
    rev1 = tasks.manager_revision_of(doc_a_init)
    _make_task(
        tid_b,
        status="completed",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        goal="Unrelated secret task B",
    )

    store = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)
    alpha_caller = Caller(kind="agent", agent_id="claude-code", owner_agent_id="personal:alpha", connection="conn-alpha")
    alpha_agent_mem = store.write(alpha_caller, WriteRequest(scope="agent", body="Alpha private heuristic — must never transfer"))
    task_a_mem = store.write(alpha_caller, WriteRequest(scope="task", task_id=tid_a, body="Task A shared decision: use WAL mode"))
    task_b_mem = store.write(alpha_caller, WriteRequest(scope="task", task_id=tid_b, body="Task B confidential architecture"))

    # Propose transfer while task A is running
    prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "req-tm-1",
        "ref": tid_a,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "beta"},
        "base_manager_revision": rev1,
        "goal": "Transfer manager to Beta once stopped",
        "completed": ["Drafted rollout"],
        "remaining": ["Finish billing cutover"],
    })

    # Cannot accept transfer while task A is running (409 Conflict; handoff remains proposed)
    with pytest.raises(tasks.Conflict):
        asyncio.run(handoff_packs.decide_handoff_async(prop["handoff_id"], "accept"))
    assert handoff_packs.owner_get_pack(handoff_id=prop["handoff_id"])["handoff"]["status"] == "proposed"

    # Mark task A completed, then test stale manager_revision CAS failure at decide time
    doc_a = tasks.read_task(tid_a)
    doc_a["status"] = "completed"
    (tasks.tasks_dir() / f"{tid_a}.json").write_text(json.dumps(doc_a), encoding="utf-8")

    # Submitting with stale revision raises StaleManagerRevision (409)
    with pytest.raises(tasks.StaleManagerRevision):
        handoff_packs.owner_submit_pack({
            "request_id": "req-tm-stale",
            "ref": tid_a,
            "handoff_type": "transfer_manager",
            "target_manager": {"kind": "personal_agent", "id": "beta"},
            "base_manager_revision": REV_STALE,
            "goal": "Stale revision proposal",
            "completed": [],
            "remaining": [],
            "supersede_existing": True,
        })

    # Deciding with stale base_manager_revision also fails CAS (409)
    with pytest.raises(tasks.StaleManagerRevision):
        asyncio.run(handoff_packs.decide_handoff_async(
            prop["handoff_id"], "accept", base_manager_revision=REV_STALE,
        ))

    # Accepting valid proposal succeeds
    accepted = asyncio.run(handoff_packs.decide_handoff_async(prop["handoff_id"], "accept"))
    assert accepted["handoff"]["status"] == "accepted"
    assert accepted["effect"]["root_task_id"] == tid_a
    assert accepted["effect"]["manager"]["id"] == "beta"
    assert accepted["effect"]["manager_revision"] != rev1
    assert accepted["effect"]["previous_manager"]["id"] == "alpha"

    # Verify append-only assignment_history records handoff_id and preserves history
    doc_after = tasks.read_task(tid_a)
    history = tasks.assignment_history_of(doc_after)
    assert len(history) == 2
    assert history[-1]["role"] == "manager"
    assert history[-1]["from"]["id"] == "alpha"
    assert history[-1]["to"]["id"] == "beta"
    assert history[-1]["handoff_id"] == prop["handoff_id"]

    # Previous manager's participant entry was revoked (preserving history)
    alpha_parts = [p for p in doc_after.get("participants", []) if p.get("id") == "alpha"]
    assert alpha_parts and alpha_parts[0]["revoked"] is True and alpha_parts[0].get("revoked_at")

    # Previous manager (Alpha) now loses elevated access to Task A (fail-closed 403)
    conn_alpha = tasks.get_connection("conn-alpha")
    with pytest.raises(tasks.Forbidden):
        handoff_packs.get_pack(conn_alpha, ref=tid_a)
    # Original requester connection keeps read-only visibility but cannot write checkpoints/memories
    req_caller = task_checkpoints.caller_for_connection(tasks.get_connection("conn-req"))
    with pytest.raises(tasks.Forbidden):
        task_checkpoints.record_checkpoint(tid_a, {"current_state": "Requester write blocked"}, caller=req_caller)

    # New manager (Beta) gets one-click handoff pack with ONLY Task A shared memory (and read-only: maybe_decay is NOT called)
    decay_calls = []
    orig_decay = MemoryStore.maybe_decay

    def _spy_decay(self):
        decay_calls.append(1)
        return orig_decay(self)

    MemoryStore.maybe_decay = _spy_decay
    try:
        conn_beta = tasks.get_connection("conn-beta")
        beta_pack = handoff_packs.get_pack(conn_beta, ref=tid_a)
    finally:
        MemoryStore.maybe_decay = orig_decay
    assert decay_calls == [], "get_handoff_pack must be strictly read-only and never invoke maybe_decay()"
    tpack = beta_pack["task_pack"]
    assert tpack["manager"]["id"] == "beta"
    mem_ids = [m["id"] for m in tpack["shared_context"]]
    assert task_a_mem["id"] in mem_ids
    assert alpha_agent_mem["id"] not in mem_ids
    assert task_b_mem["id"] not in mem_ids
    assert "WAL mode" in tpack["resume_summary"]
    assert "Alpha private heuristic" not in tpack["resume_summary"]
    assert "Task B confidential" not in tpack["resume_summary"]
    assert tid_a not in tpack["resume_summary"]

    # P1-3: A connection without memory_read capability gets NO Task memories even if it has Task access
    conn_beta_nomem = {**conn_beta, "can": {**(conn_beta.get("can") or {}), "memory_read": False}}
    nomem_pack = handoff_packs.get_pack(conn_beta_nomem, ref=tid_a)
    assert nomem_pack["task_pack"]["shared_context"] == []
    assert nomem_pack["task_pack"]["memory_available"] is False

    # P1-3 (OAuth scope): An OAuth caller lacking memory_read scope gets NO Task memories even when conn.can.memory_read is True
    oauth_nomem_pack = handoff_packs.get_pack(conn_beta, ref=tid_a, oauth_allows_memory_read=False)
    assert oauth_nomem_pack["task_pack"]["shared_context"] == []
    assert oauth_nomem_pack["task_pack"]["memory_available"] is False

    # Alpha's own agent memory and Task B memory remain intact & accessible to Alpha
    assert store.read(alpha_caller, alpha_agent_mem["id"])["body"].startswith("Alpha private")
    assert store.read(alpha_caller, task_b_mem["id"])["body"].startswith("Task B confidential")

    # Beta cannot read Alpha's agent memory or Task B
    beta_caller = Caller(kind="agent", agent_id="claude-code", owner_agent_id="personal:beta", connection="conn-beta")
    with pytest.raises(MemoryNotFound):
        store.read(beta_caller, alpha_agent_mem["id"])
    with pytest.raises(tasks.Forbidden):
        handoff_packs.get_pack(conn_beta, ref=tid_b)

    # Cross-tenant / outsider connection is denied fail-closed (D550)
    with pytest.raises(tasks.Forbidden):
        handoff_packs.get_pack(tasks.get_connection("conn-outsider"), ref=tid_a)
    with pytest.raises(tasks.Forbidden):
        handoff_packs.get_pack(tasks.get_connection("conn-tenant-b"), ref=tid_a)


# ── 4. hand_off_execution creates start_approval task (no auto-execution) ────

def test_hand_off_execution_creates_approval_gated_child_without_auto_execution(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "e" * 32
    _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        assignee={"agent_id": "codex-worker"},
    )
    prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "req-exec-1",
        "ref": tid,
        "handoff_type": "hand_off_execution",
        "target_executor": {"kind": "agent", "id": "claude-worker"},
        "goal": "Hand off execution of remaining verification step",
        "completed": ["Wrote implementation"],
        "remaining": ["Run full regression suite and collect report"],
    })
    assert prop["status"] == "proposed"

    class _NoAutoExecPort:
        def __init__(self) -> None:
            self.starts = 0

        async def start_run(self, *args, **kwargs):
            self.starts += 1
            raise AssertionError("hand_off_execution must NEVER auto-execute")

        def view(self, run_id: str):
            return None

        def run_state(self, run_id: str):
            return None

    port = _NoAutoExecPort()
    svc = tasks.TaskService(port)

    res = asyncio.run(handoff_packs.decide_handoff_async(prop["handoff_id"], "accept", task_service=svc))
    assert port.starts == 0
    assert res["handoff"]["status"] == "accepted"
    assert res["effect"]["auto_executed"] is False
    assert res["effect"]["start_approval"] is True
    child_id = res["effect"]["handed_off_task_id"]
    child = tasks.read_task(child_id)
    assert child is not None
    assert child["status"] == "requested"
    assert child["start_approval"] is True
    assert child["parent_task"] == tid

    root_after = tasks.read_task(tid)
    assert any(
        entry.get("role") == "assignee" and entry.get("handoff_id") == prop["handoff_id"]
        for entry in tasks.assignment_history_of(root_after)
    )


# ── 5. Step-by-step continuous checkpoints & interrupted resume ──────────────

def test_continuous_step_checkpoints_and_lossless_resume_pack(tmp_data):
    _seed_agents(tmp_data)
    root_id = "task_" + "1" * 32
    child_id = "task_" + "2" * 32
    _make_task(
        root_id,
        status="running",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        assignee={"agent_id": "codex-worker"},
        goal="Build zero-downtime migration script",
    )
    _make_task(
        child_id,
        status="running",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        assignee={"agent_id": "codex-worker"},
        parent_task=root_id,
        goal="Child execution step",
    )

    alpha_caller = task_checkpoints.caller_for_connection(tasks.get_connection("conn-alpha"))
    outsider_caller = task_checkpoints.caller_for_connection(tasks.get_connection("conn-outsider"))

    cp1_body = {
        "step": "schema-audit",
        "completed": ["Audited alembic revisions 0001..0009"],
        "current_state": "Verified existing schema covers agent and task scopes",
        "artifacts": [{"title": "Audit notes", "url": "https://example.com/audit"}],
        "decisions": ["Keep Phase 4 state file-backed under inbox/"],
        "remaining": ["Implement handoff pack builder", "Add silence detector"],
        "blockers": [],
        "open_questions": ["Default silence threshold 15m?"],
        "actor": {"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        "model": "gpt-5.4",
        "request_id": "cp-step-1",
    }
    cp1, created1 = task_checkpoints.record_checkpoint(root_id, cp1_body, caller=alpha_caller)
    assert created1 is True
    assert cp1["root_task_id"] == root_id

    # Idempotent replay with same (actor, request_id) & fingerprint returns existing checkpoint
    cp1_dup, created1_dup = task_checkpoints.record_checkpoint(root_id, cp1_body, caller=alpha_caller)
    assert created1_dup is False
    assert cp1_dup["checkpoint_id"] == cp1["checkpoint_id"]

    # Conflicting replay with same (actor, request_id) but different payload raises 409
    with pytest.raises(tasks.Conflict):
        task_checkpoints.record_checkpoint(root_id, {
            **cp1_body,
            "current_state": "Tampered state on reused request_id",
        }, caller=alpha_caller)

    # Record step 2 via child_id — normalized into same root_id timeline!
    cp2, created2 = task_checkpoints.record_checkpoint(child_id, {
        "step": "pack-builder",
        "completed": ["Audited alembic revisions", "Implemented build_task_pack"],
        "current_state": "Stopped right before silence detector due to rate limit",
        "decisions": ["Return read_only=true and auto_executed=false"],
        "remaining": ["Wire Inbox takeover card"],
        "blockers": ["Assistant session disconnected"],
        "open_questions": ["Confirm light/dark card spacing"],
        "model": "claude-sonnet-4-6",
        "request_id": "cp-step-2",
    }, caller=alpha_caller)
    assert created2 is True
    assert cp2["root_task_id"] == root_id

    # Non-participant cannot read or write checkpoints (fail-closed)
    with pytest.raises(tasks.Forbidden):
        task_checkpoints.list_checkpoints(root_id, caller=outsider_caller)
    with pytest.raises(tasks.Forbidden):
        task_checkpoints.record_checkpoint(root_id, {"current_state": "Unauthorized"}, caller=outsider_caller)

    # Owner or authorized peer calls get_handoff_pack on child_id -> gets full timeline & resume_summary
    pack = handoff_packs.owner_get_pack(ref=child_id)
    tpack = pack["task_pack"]
    assert tpack["task"]["root_task_id"] == root_id
    assert len(tpack["checkpoints"]) == 2
    assert tpack["latest_checkpoint"]["checkpoint_id"] == cp2["checkpoint_id"]
    assert "Assistant session disconnected" in tpack["blockers"]
    assert "Confirm light/dark card spacing" in tpack["open_questions"]
    assert "Wire Inbox takeover card" in tpack["resume_summary"]
    assert tpack["latest_checkpoint"]["model"] == "claude-sonnet-4-6"


# ── 6. Silence detection, audit dedup, dismiss & checkpoint recovery ─────────

def test_silence_detection_threshold_audit_dedup_dismiss_and_recovery(tmp_data):
    _seed_agents(tmp_data)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
    stale_time = _iso(now - timedelta(minutes=25))
    fresh_time = _iso(now - timedelta(minutes=3))

    silent_tid = "task_" + "f" * 32
    active_tid = "task_" + "9" * 32
    done_tid = "task_" + "8" * 32

    _make_task(
        silent_tid,
        status="running",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        assignee={"agent_id": "codex-worker"},
        created_at=stale_time,
        updated_at=stale_time,
        goal="Long-running refactor stuck silently",
    )
    _make_task(
        active_tid,
        status="running",
        manager={"kind": "personal_agent", "id": "beta", "name": "Beta"},
        created_at=fresh_time,
        updated_at=fresh_time,
        goal="Recently active task",
    )
    _make_task(
        done_tid,
        status="completed",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        created_at=stale_time,
        updated_at=stale_time,
        goal="Already finished task",
    )

    # Configure threshold = 600s (10 min)
    cfg = handoff_silence.set_config({"enabled": True, "threshold_seconds": 600})
    assert cfg["enabled"] is True
    assert cfg["threshold_seconds"] == 600

    with pytest.raises(tasks.Invalid):
        handoff_silence.set_config({"threshold_seconds": 5})

    # First scan detects ONLY silent_tid and emits 1 audit event
    first = handoff_silence.detect_silent_tasks(now=now, record_events=True)
    assert len(first["alerts"]) == 1
    assert first["alerts"][0]["ref"] == silent_tid
    assert first["alerts"][0]["silent_seconds"] == 1500
    assert first["alerts"][0]["manager"]["id"] == "alpha"

    # Second scan at same watermark does NOT duplicate audit event
    second = handoff_silence.detect_silent_tasks(now=now + timedelta(seconds=30), record_events=True)
    assert len(second["alerts"]) == 1
    audit.flush()
    audit_files = list((tmp_data / "audit").glob("*.jsonl"))
    events = [
        json.loads(line) for path in audit_files
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line).get("kind") == "handoff.silence_detected"
    ]
    assert len(events) == 1

    # Dismiss hides the card for the current watermark
    dismissed = handoff_silence.dismiss(silent_tid, now=now)
    assert dismissed["dismissed"] is True
    after_dismiss = handoff_silence.detect_silent_tasks(now=now + timedelta(minutes=1), record_events=False)
    assert after_dismiss["alerts"] == []

    # Recording a fresh checkpoint clears silence completely
    task_checkpoints.record_checkpoint(silent_tid, {
        "step": "resumed",
        "current_state": "Assistant came back online",
    }, caller=Caller(kind="human"))
    real_now = datetime.now(timezone.utc)
    recovered = handoff_silence.detect_silent_tasks(now=real_now + timedelta(seconds=10), record_events=False)
    assert all(item["ref"] != silent_tid for item in recovered["alerts"])

    # Disabling silence detection returns empty list
    handoff_silence.set_config({"enabled": False})
    disabled = handoff_silence.detect_silent_tasks(now=now + timedelta(hours=2), record_events=False)
    assert disabled["alerts"] == []
    assert disabled["enabled"] is False


def test_the_silence_check_opens_only_what_could_be_silent(tmp_data, monkeypatch):
    """열어 둔 Inbox 가 3초마다 부른다(D827) - 어떤 체크포인트로도 경보가 되지 않을 Task 는 그 파일을 열지 않고, 같은 연결의 문서는 한 번만 읽는다."""
    _seed_agents(tmp_data)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
    long_ago, alpha = _iso(now - timedelta(minutes=25)), {"kind": "personal_agent", "id": "alpha", "name": "Alpha"}
    shapes = {"a": ("running", alpha), "b": ("running", alpha), "c": ("requested", alpha), "d": ("failed", None),       # c 와 d 는 남은 일을 적은 체크포인트가 있으면 경보다
              "1": ("completed", alpha), "2": ("declined", alpha), "3": ("requested", None)}
    ids = {name: "task_" + name * 32 for name in shapes}
    for name, (status, manager) in shapes.items():
        _make_task(ids[name], status=status, manager=manager, created_at=long_ago, updated_at=long_ago, goal=name)
    task_checkpoints.record_checkpoint(ids["c"], {"step": "s", "current_state": "half way", "remaining": ["the rest"]}, caller=Caller(kind="human"))
    handoff_silence.set_config({"enabled": True, "threshold_seconds": 600})
    opened, connections = [], []
    checkpoint, connection = task_checkpoints.latest_checkpoint_for_root, tasks.get_connection
    monkeypatch.setattr(task_checkpoints, "latest_checkpoint_for_root", lambda root_id, **kw: opened.append(root_id) or checkpoint(root_id, **kw))
    monkeypatch.setattr(tasks, "get_connection", lambda conn_id: connections.append(conn_id) or connection(conn_id))
    found = handoff_silence.detect_silent_tasks(now=datetime.now(timezone.utc) + timedelta(hours=1), record_events=False)
    assert {alert["ref"] for alert in found["alerts"]} == {ids["a"], ids["b"], ids["c"]}
    assert set(opened) == {ids[name] for name in "abcd"}
    assert len(connections) == len(set(connections))


# ── 7. P1/P2 review regressions: concurrency, scoping, revocations, atomicity ─

def test_p1_1_in_flight_accept_blocks_supersede_and_recovers_after_crash(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "5" * 32
    doc = _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    rev1 = tasks.manager_revision_of(doc)
    prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "req-race-1",
        "ref": tid,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "beta"},
        "base_manager_revision": rev1,
        "goal": "Transfer with durable claim",
        "completed": [],
        "remaining": [],
    })
    hid = prop["handoff_id"]

    # Simulate an active in-flight decision_pending claim written on disk before side effect finishes
    folder, path = handoff_packs._find_pack_folder(hid)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["decision_pending"] = {
        "token": "inflight-tok",
        "action": "accept",
        "by": "human:owner",
        "at": _iso(datetime.now(timezone.utc)),
    }
    path.write_text(json.dumps(raw), encoding="utf-8")

    # Concurrent supersede MUST be refused with 409 Conflict while decision_pending is held
    with pytest.raises(tasks.Conflict):
        handoff_packs.owner_submit_pack({
            "request_id": "req-race-supersede",
            "ref": tid,
            "handoff_type": "transfer_manager",
            "target_manager": {"kind": "personal_agent", "id": "beta"},
            "base_manager_revision": rev1,
            "goal": "Competing supersede",
            "completed": [],
            "remaining": [],
            "supersede_existing": True,
        })

    # Simulate crash AFTER manager transfer already applied on Task with handoff_id, and stale claim (> 60s old)
    handoff_packs._apply_manager_transfer_sync(
        tid,
        {"kind": "personal_agent", "id": "beta"},
        base_rev=rev1,
        actor={"kind": "human", "id": "owner"},
        reason="crash-sim",
        handoff_id=hid,
    )
    raw["decision_pending"]["at"] = _iso(datetime.now(timezone.utc) - timedelta(seconds=120))
    path.write_text(json.dumps(raw), encoding="utf-8")

    # Re-invoking accept recovers the already-applied effect and finalizes accepted cleanly without failing CAS!
    recovered = asyncio.run(handoff_packs.decide_handoff_async(hid, "accept"))
    assert recovered["handoff"]["status"] == "accepted"
    assert recovered["effect"]["manager"]["id"] == "beta"
    assert len(tasks.assignment_history_of(tasks.read_task(tid))) == 2


def test_p1_2_directed_handoff_checkpoints_are_invisible_to_unrelated_same_tenant_peer(tmp_data):
    _seed_agents(tmp_data)
    conn_alpha = tasks.get_connection("conn-alpha")
    conn_beta = tasks.get_connection("conn-beta")
    conn_outsider = tasks.get_connection("conn-outsider")

    sub, created = handoff_packs.submit_pack(conn_alpha, {
        "request_id": "req-directed-cp-1",
        "to": "conn-beta",
        "ref": "chat-private-thread",
        "goal": "Private Alpha-to-Beta context",
        "completed": ["Audited private thread"],
        "remaining": ["Reply privately"],
        "checkpoint": {
            "step": "private-step",
            "current_state": "Secret intermediate note for Beta only",
        },
    })
    assert created is True
    assert sub["checkpoint_id"].startswith("chk_")

    # Beta (intended recipient) sees both the handoff and the checkpoint
    beta_view = handoff_packs.get_pack(conn_beta, ref="chat-private-thread")
    assert len(beta_view["handoffs"]) == 1
    assert len(beta_view["checkpoints"]) == 1
    assert "Secret intermediate note" in beta_view["latest_checkpoint"]["current_state"]

    # Outsider in the SAME tenant sees NEITHER the handoff NOR the checkpoint!
    outsider_view = handoff_packs.get_pack(conn_outsider, ref="chat-private-thread")
    assert outsider_view["handoffs"] == []
    assert "checkpoints" not in outsider_view

    # Direct checkpoint query on hpk_* ref is 403 Forbidden for outsider
    outsider_caller = task_checkpoints.caller_for_connection(conn_outsider)
    with pytest.raises(tasks.Forbidden):
        task_checkpoints.list_checkpoints(sub["handoff_id"], caller=outsider_caller)


def test_p1_4_revokes_previous_manager_across_all_three_participant_fields(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "4" * 32
    doc = _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        participants=[{"kind": "personal_agent", "id": "alpha", "access": "write"}],
    )
    # Also place Alpha in shared_context_participants (dict) and context_participants (string)
    doc["shared_context_participants"] = [{"kind": "personal_agent", "id": "alpha", "access": "write"}]
    doc["context_participants"] = ["personal:alpha"]
    (tasks.tasks_dir() / f"{tid}.json").write_text(json.dumps(doc), encoding="utf-8")
    rev1 = tasks.manager_revision_of(doc)

    prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "req-revoke-all-3",
        "ref": tid,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "beta"},
        "base_manager_revision": rev1,
        "goal": "Transfer manager and revoke all 3 participant lists",
        "completed": [],
        "remaining": [],
    })
    asyncio.run(handoff_packs.decide_handoff_async(prop["handoff_id"], "accept"))

    after = tasks.read_task(tid)
    for field in ("participants", "shared_context_participants", "context_participants"):
        assert after[field][0]["revoked"] is True
        assert after[field][0].get("revoked_at")

    # Alpha must have ZERO read/write access after transfer
    with pytest.raises(tasks.Forbidden):
        handoff_packs.get_pack(tasks.get_connection("conn-alpha"), ref=tid)


def test_p1_5_failed_checkpoint_leaves_no_orphan_proposal_and_allows_clean_retry(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "6" * 32
    _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    conn_alpha = tasks.get_connection("conn-alpha")

    # Invalid artifact URL in checkpoint must fail BEFORE writing handoff pack or idempotency ledger
    with pytest.raises(tasks.Invalid):
        handoff_packs.submit_pack(conn_alpha, {
            "request_id": "req-cp-atomic-1",
            "ref": tid,
            "goal": "Submit with bad checkpoint artifact URL",
            "completed": [],
            "remaining": [],
            "checkpoint": {
                "step": "bad-step",
                "current_state": "Has invalid http URL",
                "artifacts": [{"title": "Local", "url": "http://127.0.0.1/secret"}],
            },
        })

    # Zero orphan handoff packs exist
    assert handoff_packs.owner_list_packs(ref=tid)["total"] == 0

    # Retrying with the EXACT same request_id and valid checkpoint succeeds cleanly
    ok, is_new = handoff_packs.submit_pack(conn_alpha, {
        "request_id": "req-cp-atomic-1",
        "ref": tid,
        "goal": "Submit with valid checkpoint artifact URL",
        "completed": [],
        "remaining": [],
        "checkpoint": {
            "step": "good-step",
            "current_state": "Valid HTTPS artifact",
            "artifacts": [{"title": "Doc", "url": "https://example.com/doc"}],
        },
    })
    assert is_new is True
    assert ok["checkpoint_id"].startswith("chk_")


def test_p1_6_owner_same_request_id_across_tenants_has_distinct_ids(tmp_data):
    _seed_agents(tmp_data)
    local_pack, _ = handoff_packs.owner_submit_pack({
        "request_id": "shared-owner-req-1",
        "goal": "Local scope handoff",
        "completed": [],
        "remaining": [],
    }, tenant=None)
    tenant_pack, _ = handoff_packs.owner_submit_pack({
        "request_id": "shared-owner-req-1",
        "goal": "Tenant B scope handoff",
        "completed": [],
        "remaining": [],
    }, tenant="tenant-b")
    assert local_pack["handoff_id"] != tenant_pack["handoff_id"]
    assert handoff_packs.owner_get_pack(handoff_id=local_pack["handoff_id"])["handoff"]["goal"] == "Local scope handoff"
    assert handoff_packs.owner_get_pack(handoff_id=tenant_pack["handoff_id"])["handoff"]["goal"] == "Tenant B scope handoff"


def test_p1_7_auto_run_step_checkpoints_and_merged_run_projections(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "3" * 32
    # Seed a completed historical run in runs/ (read-only projection target)
    run_old = "old00001"
    run_new = "new00002"
    day_dir = storage.runs_dir() / "2026-12-12" / f"run_{run_old}"
    day_dir.mkdir(parents=True, exist_ok=True)
    (day_dir / "run.json").write_text(json.dumps({
        "run_id": run_old,
        "status": "stopped",
        "finished_at": "2026-12-12T08:00:00Z",
        "node_executions": [{"node": "planner", "status": "ok", "model": "gpt-5.4"}],
    }), encoding="utf-8")

    doc = _make_task(
        tid,
        status="running",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        assignee={"agent_id": "codex-worker"},
    )
    doc["runs"] = [{"run_id": run_old, "started_at": "2026-12-12T07:55:00Z"}]
    (tasks.tasks_dir() / f"{tid}.json").write_text(json.dumps(doc), encoding="utf-8")

    # Record an automatic step checkpoint from a live node_end event
    auto_cp = task_checkpoints.record_run_step_checkpoint(
        tid,
        run_id=run_new,
        event={
            "node": "coder",
            "iteration": 1,
            "status": "ok",
            "model": "gpt-5.4",
            "output_preview": "Implemented WAL migration helper",
            "changed_files": ["backend/migrator.py"],
        },
        structure={
            "graph": {
                "nodes": [{"id": "coder", "agent_ref": "codex-worker"}],
                "edges": [{"from": "coder", "to": "verifier"}],
            }
        },
        now=datetime(2026, 12, 12, 9, 0, 0, tzinfo=timezone.utc),
    )
    assert auto_cp is not None
    assert auto_cp["step"] == "coder"
    assert auto_cp["artifacts"] == [{"title": "backend/migrator.py", "kind": "file"}]
    assert "Run downstream step verifier" in auto_cp["remaining"]

    # list_checkpoints MUST merge BOTH the projected old run AND the new explicit/auto checkpoint!
    listed = task_checkpoints.list_checkpoints(tid, caller=Caller(kind="human"))
    assert len(listed["checkpoints"]) == 2
    assert listed["checkpoints"][0]["run_id"] == run_old
    assert listed["checkpoints"][0]["derived_from_run"] is True
    assert listed["checkpoints"][1]["run_id"] == run_new


def test_p2_legacy_fingerprint_cas_retry_pinned_revision_share_conflict_actor_and_live_silence(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "7" * 32
    doc = _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    rev1 = tasks.manager_revision_of(doc)

    # P2-1a: Legacy share_context fingerprint matches exact origin/dev formula
    conn_alpha = tasks.get_connection("conn-alpha")
    legacy_norm = handoff_packs._normalize_submit(conn_alpha, {
        "request_id": "leg-1",
        "goal": "Legacy goal",
        "completed": ["a"],
        "remaining": ["b"],
    })
    import hashlib
    expected_legacy = hashlib.sha256(json.dumps({
        "goal": "Legacy goal",
        "completed": ["a"],
        "remaining": ["b"],
        "result_links": [],
        "constraints": [],
        "to": None,
        "to_since": None,
        "ref": None,
        "title": None,
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:32]
    assert handoff_packs._fingerprint(legacy_norm) == expected_legacy

    # P2-3: share_context via to="conn-beta" conflicts with share_context via target_agent=personal_agent:beta
    handoff_packs.owner_submit_pack({
        "request_id": "sc-canon-1",
        "ref": tid,
        "handoff_type": "share_context",
        "to": "conn-beta",
        "goal": "Share via connection",
        "completed": [],
        "remaining": [],
    })
    with pytest.raises(tasks.Conflict):
        handoff_packs.owner_submit_pack({
            "request_id": "sc-canon-2",
            "ref": tid,
            "handoff_type": "share_context",
            "target_agent": {"kind": "personal_agent", "id": "beta"},
            "goal": "Duplicate share via target_agent",
            "completed": [],
            "remaining": [],
        })

    # P2-1b & P2-2: transfer_manager retry after acceptance returns already_submitted=True;
    # and stale proposal's expected_manager_revision cannot be bypassed at decide time
    tm_body = {
        "request_id": "tm-retry-1",
        "ref": tid,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "beta"},
        "base_manager_revision": rev1,
        "goal": "Transfer manager",
        "completed": [],
        "remaining": [],
    }
    tm_prop, _ = handoff_packs.owner_submit_pack(tm_body)
    asyncio.run(handoff_packs.decide_handoff_async(tm_prop["handoff_id"], "accept"))
    # Retrying exact same submit AFTER manager already changed MUST return already_submitted=True (not 409)
    tm_replay, is_new = handoff_packs.owner_submit_pack(tm_body)
    assert is_new is False
    assert tm_replay["already_submitted"] is True
    assert tm_replay["handoff_id"] == tm_prop["handoff_id"]

    # P2-2: Create a proposal pinned to rev2, mutate manager to rev3, then try accepting by passing rev3 -> MUST fail CAS!
    rev2 = tasks.manager_revision_of(tasks.read_task(tid))
    stale_prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "tm-pinned-1",
        "ref": tid,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "alpha"},
        "base_manager_revision": rev2,
        "goal": "Transfer back to Alpha",
        "completed": [],
        "remaining": [],
    })
    # Mutate manager directly to advance revision to rev3
    handoff_packs._apply_manager_transfer_sync(
        tid, {"kind": "personal_agent", "id": "alpha"}, base_rev=rev2,
        actor={"kind": "human", "id": "owner"}, reason="direct", handoff_id="hpk_" + "0" * 32,
    )
    rev3 = tasks.manager_revision_of(tasks.read_task(tid))
    assert rev3 != rev2
    with pytest.raises(tasks.StaleManagerRevision):
        asyncio.run(handoff_packs.decide_handoff_async(stale_prop["handoff_id"], "accept", base_manager_revision=rev3))

    # P2-4: Non-owner actor spoofing blocked (403); actor.name change still idempotent; corrupt file raises 503
    alpha_caller = task_checkpoints.caller_for_connection(conn_alpha)
    with pytest.raises(tasks.Forbidden):
        task_checkpoints.record_checkpoint(tid, {
            "current_state": "Spoofing Beta",
            "actor": {"kind": "personal_agent", "id": "beta"},
        }, caller=alpha_caller)
    c1, created1 = task_checkpoints.record_checkpoint(tid, {
        "current_state": "Same state",
        "actor": {"kind": "personal_agent", "id": "alpha", "name": "Alpha One"},
        "request_id": "cp-name-idem",
    }, caller=alpha_caller)
    c2, created2 = task_checkpoints.record_checkpoint(tid, {
        "current_state": "Same state",
        "actor": {"kind": "personal_agent", "id": "alpha", "name": "Alpha Two"},
        "request_id": "cp-name-idem",
    }, caller=alpha_caller)
    assert created1 is True and created2 is False and c1["checkpoint_id"] == c2["checkpoint_id"]

    cp_path = task_checkpoints._store_path(None, tid)
    cp_path.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(tasks.StartRefused):
        task_checkpoints.record_checkpoint(tid, {"current_state": "Must not overwrite corrupt store"}, caller=Caller(kind="human"))

    # P2-5: Live handle.events timestamp prevents false silence alerts & dismiss aligns with live watermark
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
    stale_ts = _iso(now - timedelta(minutes=30))
    live_tid = "task_" + "0" * 32
    live_doc = _make_task(
        live_tid,
        status="running",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        created_at=stale_ts,
        updated_at=stale_ts,
    )
    live_doc["runs"] = [{"run_id": "run_live_ev", "started_at": stale_ts}]
    (tasks.tasks_dir() / f"{live_tid}.json").write_text(json.dumps(live_doc), encoding="utf-8")

    class _FakeHandle:
        def __init__(self, events):
            self.events = events

    class _FakeMgr:
        def __init__(self, handles):
            self.handles = handles

    handoff_silence.set_config({"enabled": True, "threshold_seconds": 600})
    fresh_ev_ts = _iso(now - timedelta(seconds=30))
    mgr_fresh = _FakeMgr({"run_live_ev": _FakeHandle([{"event": "node_output", "ts": fresh_ev_ts}])})
    assert handoff_silence.detect_silent_tasks(manager=mgr_fresh, now=now, record_events=False)["alerts"] == []

    # When live event itself is older than threshold, alert triggers and dismiss(manager=...) uses that exact watermark
    old_ev_ts = _iso(now - timedelta(minutes=15))
    mgr_old = _FakeMgr({"run_live_ev": _FakeHandle([{"event": "node_output", "ts": old_ev_ts}])})
    det = handoff_silence.detect_silent_tasks(manager=mgr_old, now=now, record_events=False)
    assert len(det["alerts"]) == 1 and det["alerts"][0]["last_activity_at"] == old_ev_ts
    dis = handoff_silence.dismiss(live_tid, manager=mgr_old, now=now)
    assert dis["last_activity_at"] == old_ev_ts
    assert handoff_silence.detect_silent_tasks(manager=mgr_old, now=now + timedelta(seconds=10), record_events=False)["alerts"] == []


# ── Round 2 Codex review regressions (P1-2, P1-3, P1-4, P1-5, P1-6, P2-1, P2-4) ──

def test_round2_p1_2_stale_claim_cannot_cancel_applied_effect_claim_token_and_eviction(tmp_data, monkeypatch):
    _seed_agents(tmp_data)
    tid = "task_" + "d" * 32
    doc = _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    rev1 = tasks.manager_revision_of(doc)

    # 1) Stale claim (>60s) AFTER transfer_manager effect was already applied:
    #    cancel / decline MUST NOT end proposal as cancelled/declined; MUST reconcile to accepted & raise 409!
    prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "r2-stale-cancel",
        "ref": tid,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "beta"},
        "base_manager_revision": rev1,
        "goal": "Transfer to Beta",
        "completed": [],
        "remaining": [],
    })
    hid = prop["handoff_id"]
    # Simulate effect applied + process crash leaving stale decision_pending (>60s old)
    handoff_packs._apply_manager_transfer_sync(
        tid,
        {"kind": "personal_agent", "id": "beta"},
        base_rev=rev1,
        actor={"kind": "human", "id": "owner"},
        reason="crash-sim",
        handoff_id=hid,
    )
    located = handoff_packs._find_pack_folder(hid)
    assert located is not None
    _folder, pack_path = located
    raw = json.loads(pack_path.read_text(encoding="utf-8"))
    raw["decision_pending"] = {
        "token": "deadbeef" * 4,
        "action": "accept",
        "by": "human:owner",
        "at": _iso(datetime.now(timezone.utc) - timedelta(seconds=120)),
    }
    pack_path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(tasks.Conflict, match="already applied"):
        asyncio.run(handoff_packs.decide_handoff_async(hid, "cancel"))
    after = handoff_packs.owner_get_pack(handoff_id=hid)["handoff"]
    assert after["status"] == "accepted"

    # 2) Claim token verification on commit_accepted: if token changed mid-accept, commit MUST raise 409
    tid2 = "task_" + "e" * 32
    _make_task(tid2, status="completed", connection="conn-req", manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"})
    p2, _ = handoff_packs.owner_submit_pack({
        "request_id": "r2-claim-lost",
        "ref": tid2,
        "handoff_type": "share_context",
        "target_agent": {"kind": "personal_agent", "id": "beta"},
        "goal": "Share with Beta",
        "completed": [],
        "remaining": [],
    })
    hid2 = p2["handoff_id"]
    orig_grant = tasks.grant_task_participant

    def _steal_claim_during_grant(*args, **kwargs):
        res = orig_grant(*args, **kwargs)
        loc = handoff_packs._find_pack_folder(hid2)
        assert loc is not None
        d = json.loads(loc[1].read_text(encoding="utf-8"))
        d["decision_pending"]["token"] = "hijacked" * 4
        loc[1].write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
        return res

    monkeypatch.setattr(tasks, "grant_task_participant", _steal_claim_during_grant)
    with pytest.raises(tasks.Conflict, match="claim was lost"):
        asyncio.run(handoff_packs.decide_handoff_async(hid2, "accept"))
    monkeypatch.setattr(tasks, "grant_task_participant", orig_grant)

    # 3) Eviction MUST skip decision_pending packs and refuse with STORAGE_FULL if none are evictable
    monkeypatch.setattr(handoff_packs, "PACKS_PER_SENDER_MAX", 2)
    conn_alpha = tasks.get_connection("conn-alpha")
    e1, _ = handoff_packs.submit_pack(conn_alpha, {"request_id": "ev-1", "goal": "First", "completed": [], "remaining": []})
    e2, _ = handoff_packs.submit_pack(conn_alpha, {"request_id": "ev-2", "goal": "Second", "completed": [], "remaining": []})
    # Mark oldest pack e1 as decision_pending -> e2 should be evicted instead of e1!
    loc1 = handoff_packs._find_pack_folder(e1["handoff_id"])
    assert loc1 is not None
    d1 = json.loads(loc1[1].read_text(encoding="utf-8"))
    d1["decision_pending"] = {"token": "aa" * 16, "action": "accept", "by": "human:owner", "at": _iso(datetime.now(timezone.utc))}
    loc1[1].write_text(json.dumps(d1, indent=2) + "\n", encoding="utf-8")

    e3, _ = handoff_packs.submit_pack(conn_alpha, {"request_id": "ev-3", "goal": "Third", "completed": [], "remaining": []})
    assert handoff_packs._find_pack_folder(e1["handoff_id"]) is not None  # protected!
    assert handoff_packs._find_pack_folder(e2["handoff_id"]) is None      # evicted instead
    assert handoff_packs._find_pack_folder(e3["handoff_id"]) is not None

    # Mark e3 as decision_pending too -> now ZERO packs are evictable -> must fail with STORAGE_FULL
    loc3 = handoff_packs._find_pack_folder(e3["handoff_id"])
    assert loc3 is not None
    d3 = json.loads(loc3[1].read_text(encoding="utf-8"))
    d3["decision_pending"] = {"token": "bb" * 16, "action": "accept", "by": "human:owner", "at": _iso(datetime.now(timezone.utc))}
    loc3[1].write_text(json.dumps(d3, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(tasks.Forbidden):
        handoff_packs.submit_pack(conn_alpha, {"request_id": "ev-4", "goal": "Fourth", "completed": [], "remaining": []})


def test_round2_p1_3_share_context_recovery_preserves_subsequent_revocation(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "f" * 32
    _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    prop, _ = handoff_packs.owner_submit_pack({
        "request_id": "r2-share-revoked",
        "ref": tid,
        "handoff_type": "share_context",
        "target_agent": {"kind": "personal_agent", "id": "beta"},
        "access": "write",
        "goal": "Share with Beta",
        "completed": [],
        "remaining": [],
    })
    hid = prop["handoff_id"]

    # Simulate: accept granted Beta participant, crashed before committing accepted, then Beta's access was revoked!
    tasks.grant_task_participant(
        tid,
        {"kind": "personal_agent", "id": "beta"},
        access="write",
        handoff_id=hid,
        by={"kind": "human", "id": "owner"},
    )
    tasks._patch(
        tid,
        lambda cur: tasks._revoke_participant_entries(
            cur, {"kind": "personal_agent", "id": "beta"}, at=_iso(datetime.now(timezone.utc)), reason="manager_transferred"
        ),
    )

    # Retrying accept MUST recover the prior grant, commit accepted, and NOT re-grant revoked access!
    res = asyncio.run(handoff_packs.decide_handoff_async(hid, "accept"))
    assert res["handoff"]["status"] == "accepted"
    assert res["effect"].get("subsequently_revoked") is True
    beta_caller = task_checkpoints.caller_for_connection(tasks.get_connection("conn-beta"))
    assert task_access.evaluate_task_access(tid, beta_caller).can_read is False
    assert task_access.evaluate_task_access(tid, beta_caller).can_write is False


def test_round2_p1_4_owner_private_non_delegated_checkpoints_hidden_from_connections(tmp_data):
    _seed_agents(tmp_data)
    conn_alpha = tasks.get_connection("conn-alpha")
    conn_beta = tasks.get_connection("conn-beta")

    # Owner records private checkpoints directly on chat-* and run-* (no to, no from_connection)
    task_checkpoints.record_checkpoint(
        "chat-owner-secret",
        {"step": "private-note", "current_state": "Owner confidential chat checkpoint"},
        caller=Caller(kind="human"),
    )
    task_checkpoints.record_checkpoint(
        "run-owner-secret",
        {"step": "private-run", "current_state": "Owner confidential run checkpoint"},
        caller=Caller(kind="human"),
    )

    # Owner sees them; local connections MUST NOT see them
    assert len(task_checkpoints.list_checkpoints("chat-owner-secret", caller=Caller(kind="human"))["checkpoints"]) == 1
    assert len(task_checkpoints.list_checkpoints("run-owner-secret", caller=Caller(kind="human"))["checkpoints"]) == 1
    alpha_caller = task_checkpoints.caller_for_connection(conn_alpha)
    assert task_checkpoints.list_checkpoints("chat-owner-secret", caller=alpha_caller)["checkpoints"] == []
    assert task_checkpoints.list_checkpoints("run-owner-secret", caller=alpha_caller)["checkpoints"] == []
    alpha_pack = handoff_packs.get_pack(conn_alpha, ref="chat-owner-secret")
    assert alpha_pack.get("checkpoints") in (None, [])

    # Connection-authored broadcast handoff on chat-shared remains visible to same-tenant peer
    handoff_packs.submit_pack(conn_alpha, {
        "request_id": "r2-broadcast-chat",
        "ref": "chat-shared-room",
        "goal": "Shared room update",
        "completed": [],
        "remaining": [],
        "checkpoint": {"step": "sync", "current_state": "Broadcast checkpoint for team"},
    })
    beta_pack = handoff_packs.get_pack(conn_beta, ref="chat-shared-room")
    assert len(beta_pack.get("checkpoints") or []) == 1


def test_round2_p1_5_companion_checkpoint_failure_and_pack_write_failure_leave_no_partial_state(tmp_data, monkeypatch):
    _seed_agents(tmp_data)
    tid = "task_" + "a" * 31 + "1"
    _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    h1, _ = handoff_packs.owner_submit_pack({
        "request_id": "r2-base-1",
        "ref": tid,
        "handoff_type": "share_context",
        "target_agent": {"kind": "personal_agent", "id": "beta"},
        "goal": "Original active proposal",
        "completed": [],
        "remaining": [],
    })

    # 1) If checkpoint commit fails after new pack write, new pack MUST be unlinked and h1 MUST stay proposed (not superseded)!
    def _boom_cp(*args, **kwargs):
        raise RuntimeError("simulated checkpoint write failure")

    monkeypatch.setattr(task_checkpoints, "commit_prepared_checkpoint", _boom_cp)
    with pytest.raises(RuntimeError, match="simulated checkpoint write failure"):
        handoff_packs.owner_submit_pack({
            "request_id": "r2-super-fail-cp",
            "ref": tid,
            "handoff_type": "share_context",
            "target_agent": {"kind": "personal_agent", "id": "beta"},
            "supersede_existing": True,
            "goal": "Replacement that fails checkpoint",
            "completed": [],
            "remaining": [],
            "checkpoint": {"step": "fail-step", "current_state": "Should roll back"},
        })
    assert handoff_packs.owner_get_pack(handoff_id=h1["handoff_id"])["handoff"]["status"] == "proposed"
    # Verify no stray new pack file was left behind
    all_packs = handoff_packs.owner_list_packs(ref=tid)["handoffs"]
    assert [p["handoff_id"] for p in all_packs] == [h1["handoff_id"]]


def test_round2_p1_6_engine_thread_auto_checkpoint_and_step_level_run_projection(tmp_data):
    _seed_agents(tmp_data)
    # 1) Engine-thread delegated task auto-records step checkpoint on _refresh_engine transition
    eng_tid = "task_" + "a" * 31 + "2"
    eng_entry = {
        "engine": {"thread_id": "thr-r2-1", "message_id": "msg-r2-1", "run_id": "er-r2-1"},
        "kind": "initial",
        "started_at": "2026-12-12T10:00:00Z",
    }
    eng_doc = _make_task(
        eng_tid,
        status="running",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
        assignee={"agent_id": "codex-worker"},
    )
    eng_doc["runner"] = {"kind": "engine", "target": {"model": "gpt-5.4"}}
    eng_doc["runs"] = [eng_entry]
    (tasks.tasks_dir() / f"{eng_tid}.json").write_text(json.dumps(eng_doc), encoding="utf-8")

    # Simulate engine completing turn via tasks._refresh_engine
    updated = tasks._refresh_engine(
        eng_doc,
        eng_entry,
        lambda _e: {"status": "completed", "final_text": "Engine finished auditing all migrations"},
    )
    assert updated["status"] == "completed"
    eng_cps = task_checkpoints.list_checkpoints(eng_tid, caller=Caller(kind="human"))
    assert len(eng_cps["checkpoints"]) == 1
    assert eng_cps["checkpoints"][0]["step"] == "engine:initial"
    assert "auditing all migrations" in eng_cps["checkpoints"][0]["current_state"]
    assert eng_cps["checkpoints"][0]["model"] == "gpt-5.4"
    assert not eng_cps["checkpoints"][0].get("derived_from_run")

    # 2) Local multi-step run where step 1 saved an explicit checkpoint and step 2 failed to save ->
    #    _project_run_checkpoints supplements ONLY the missing step 2 from run.json without duplicating step 1!
    local_tid = "task_" + "a" * 31 + "3"
    rid = "multi001"
    run_dir = storage.runs_dir() / "2026-12-12" / f"run_{rid}"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(json.dumps({
        "run_id": rid,
        "status": "stopped",
        "finished_at": "2026-12-12T11:05:00Z",
        "node_executions": [
            {"node": "planner", "status": "ok", "model": "gpt-5.4", "finished_at": "2026-12-12T11:01:00Z"},
            {"node": "coder", "status": "stopped", "model": "gpt-5.4", "finished_at": "2026-12-12T11:05:00Z", "output_preview": "Wrote partial patch"},
        ],
    }), encoding="utf-8")
    local_doc = _make_task(
        local_tid,
        status="stopped",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    local_doc["runs"] = [{"run_id": rid, "started_at": "2026-12-12T11:00:00Z"}]
    (tasks.tasks_dir() / f"{local_tid}.json").write_text(json.dumps(local_doc), encoding="utf-8")

    # Save explicit checkpoint for ONLY step 1 ("planner")
    task_checkpoints.record_run_step_checkpoint(
        local_tid,
        run_id=rid,
        event={"node": "planner", "iteration": 0, "status": "ok", "model": "gpt-5.4", "output_preview": "Plan ready"},
        now=datetime(2026, 12, 12, 11, 1, 0, tzinfo=timezone.utc),
    )

    listed = task_checkpoints.list_checkpoints(local_tid, caller=Caller(kind="human"))
    steps = [(c["step"], bool(c.get("derived_from_run"))) for c in listed["checkpoints"]]
    assert steps == [("planner", False), ("coder", True)]
    assert "Wrote partial patch" in listed["checkpoints"][1]["current_state"]


def test_round2_p2_1_previous_manager_can_idempotently_retry_after_losing_task_access(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "a" * 31 + "4"
    doc = _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    rev1 = tasks.manager_revision_of(doc)
    conn_alpha = tasks.get_connection("conn-alpha")

    body = {
        "request_id": "r2-alpha-transfer-retry",
        "ref": tid,
        "handoff_type": "transfer_manager",
        "target_manager": {"kind": "personal_agent", "id": "beta"},
        "base_manager_revision": rev1,
        "goal": "Transfer task from Alpha to Beta",
        "completed": ["Draft complete"],
        "remaining": ["Beta review"],
        "checkpoint": {
            "step": "handoff-prep",
            "current_state": "Ready for Beta takeover",
            "decisions": ["Transfer manager"],
        },
    }
    first, created1 = handoff_packs.submit_pack(conn_alpha, body)
    assert created1 is True
    # Owner accepts -> Alpha loses Task read/write access!
    asyncio.run(handoff_packs.decide_handoff_async(first["handoff_id"], "accept"))
    alpha_caller = task_checkpoints.caller_for_connection(conn_alpha)
    assert task_access.evaluate_task_access(tid, alpha_caller).can_read is False

    # Retrying the EXACT same request MUST return already_submitted=True (NOT 403!)
    replay, created2 = handoff_packs.submit_pack(conn_alpha, body)
    assert created2 is False
    assert replay["already_submitted"] is True
    assert replay["handoff_id"] == first["handoff_id"]

    # Reusing same request_id with a different body MUST still return 409 Conflict
    with pytest.raises(tasks.Conflict):
        handoff_packs.submit_pack(conn_alpha, {**body, "goal": "Mutated goal"})

    # Submitting a NEW request_id after losing access MUST still fail-closed with 403 Forbidden
    with pytest.raises(tasks.Forbidden):
        handoff_packs.submit_pack(conn_alpha, {**body, "request_id": "r2-alpha-new-req"})


def test_round2_p2_4_single_malformed_checkpoint_entry_refuses_503_without_overwriting(tmp_data):
    _seed_agents(tmp_data)
    tid = "task_" + "a" * 31 + "5"
    _make_task(
        tid,
        status="completed",
        connection="conn-req",
        manager={"kind": "personal_agent", "id": "alpha", "name": "Alpha"},
    )
    task_checkpoints.record_checkpoint(tid, {"current_state": "Valid step 1"}, caller=Caller(kind="human"))
    cp_path = task_checkpoints._store_path(None, tid)
    store_doc = json.loads(cp_path.read_text(encoding="utf-8"))
    # Inject a single malformed entry alongside the valid entry
    store_doc["checkpoints"].append({"checkpoint_id": "not-valid-id", "current_state": "Corrupt"})
    before_text = json.dumps(store_doc, indent=2) + "\n"
    cp_path.write_text(before_text, encoding="utf-8")

    # Both read and write MUST fail closed with 503 and leave the file intact (no silent data loss)
    with pytest.raises(tasks.StartRefused) as exc_read:
        task_checkpoints.list_checkpoints(tid, caller=Caller(kind="human"))
    assert exc_read.value.status == 503
    with pytest.raises(tasks.StartRefused) as exc_write:
        task_checkpoints.record_checkpoint(tid, {"current_state": "Step 2 must not wipe history"}, caller=Caller(kind="human"))
    assert exc_write.value.status == 503
    assert cp_path.read_text(encoding="utf-8") == before_text

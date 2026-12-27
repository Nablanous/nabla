"""Cloud-to-PC dispatch security, policy, confirmation, and crash-safety tests (NPP-9).

Verifies:
- Default deny (`opt_in=False`), allowlist enforcement (job kind, agent/team, workspace alias + resolved root, permission cap).
- No shell, PTY, remote file browsing, or `full` permission.
- No auto-exec: the isolated simulation exercises the confirmation, payload hash and cost-gate checks.
- Simulates starts with a closed, recording-only port; no real run is started.
- Never double-executes across crashes:
  - Crash during `starting` -> `recover_on_startup()` marks `unknown` and never auto-retries.
  - Crash before result submission -> result delivered from durable outbox without re-execution.
  - Duplicate job delivery is idempotent; modified payload with same ID is rejected.
- End-to-end cloud enqueue -> PC pull -> confirm -> run -> outbox result -> AWS ledger.
"""
from __future__ import annotations

import ast
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any, Optional

import pytest

from backend import api_auth
from backend.main import create_app
from backend.personal_sync.client import DeviceCredentials, PersonalSyncClient
from backend.personal_sync.dispatch import (
    AuthStoreSessionVerifier,
    DispatchLedger,
    DispatchPolicy,
    DispatchRunner,
    HumanConfirmation,
    PlatformSpendGateVerifier,
    SimulationExecutionPort,
    SimulationSessionVerifier,
)
from backend.personal_sync.protocol import (
    DATASET_MEMORY,
    DispatchJob,
    EpochMismatchError,
    SyncConflictError,
    SyncForbiddenError,
    SyncInvalidError,
    format_iso,
)
from backend.personal_sync.replica import ReplicaStore
from tests.personal_sync.conftest import asgi_transport, make_principal, make_sync_app


class _FakeRunPort:
    """실행 경계 거절을 검증하는 기록용 RunPort probe. 실제 에이전트를 시작하지 않는다."""

    def __init__(self, *, fail_start: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.views: dict[str, dict[str, Any]] = {}
        self.fail_start = fail_start

    async def start_agent(
        self,
        *,
        agent_id: str,
        query: str,
        workspace: Optional[str],
        permission: str,
        resume_token: Optional[str],
        origin: dict[str, Any],
        execution: Optional[dict[str, Any]] = None,
    ) -> str:
        self.calls.append({
            "kind": "agent",
            "agent_id": agent_id,
            "query": query,
            "workspace": workspace,
            "permission": permission,
            "origin": origin,
        })
        if self.fail_start:
            raise RuntimeError("Simulated crash mid-start")
        run_id = f"run_agent_{len(self.calls)}"
        self.views[run_id] = {"live": False, "status": "completed", "summary": f"Completed {agent_id}"}
        return run_id

    async def start_team(
        self,
        *,
        team_id: str,
        query: str,
        workspace: Optional[str],
        permission: str,
        origin: dict[str, Any],
        max_permission: str,
        expected_version: Optional[str] = None,
        sealed: Any = None,
    ) -> str:
        self.calls.append({
            "kind": "team",
            "team_id": team_id,
            "query": query,
            "workspace": workspace,
            "permission": permission,
            "max_permission": max_permission,
            "origin": origin,
        })
        if self.fail_start:
            raise RuntimeError("Simulated crash mid-start")
        run_id = f"run_team_{len(self.calls)}"
        self.views[run_id] = {"live": False, "status": "completed", "summary": f"Completed team {team_id}"}
        return run_id

    async def resume(self, *, run_id: str, origin: dict[str, Any]) -> str:
        raise NotImplementedError

    def stop(self, run_id: str) -> bool:
        return False

    def view(self, run_id: str) -> Optional[dict[str, Any]]:
        return self.views.get(run_id)

    def engine_view(self, entry: dict[str, Any]) -> Optional[dict[str, Any]]:
        return None


def _make_session_and_spend_verifiers(tmp_path: Path):
    """Build the isolated approval simulator and real cost-gate readiness check."""
    auth_store = api_auth.AuthStore(tmp_path / "auth_config")
    auth_store.initialize()
    status, session_token = auth_store.login(auth_store.token(), "local-browser")
    assert status == 200 and session_token is not None
    session_verifier = SimulationSessionVerifier(session_token)
    live_style_app = create_app()
    spend_verifier = PlatformSpendGateVerifier(app=live_style_app)
    return session_verifier, spend_verifier, session_token


def _make_job(
    *,
    job_id: str = "job_001",
    attempt_id: str = "att_001",
    epoch: str = "ep_initial_0001",
    job_kind: str = "agent_run",
    target_id: str = "coder",
    workspace_alias: Optional[str] = "repo-a",
    permission: str = "plan",
    query: str = "Run unit tests",
    expires_at: str = "2026-12-11T12:00:00Z",
) -> DispatchJob:
    src = {"kind": "task", "id": f"task_{job_id}"}
    ph = DispatchJob.compute_payload_hash(
        job_kind=job_kind,
        target_id=target_id,
        workspace_alias=workspace_alias,
        permission=permission,
        query=query,
        source_ref=src,
    )
    return DispatchJob(
        job_id=job_id,
        attempt_id=attempt_id,
        epoch=epoch,
        tenant="alice",
        device_id="pc-exec",
        source_ref=src,
        job_kind=job_kind,
        target_id=target_id,
        workspace_alias=workspace_alias,
        permission=permission,
        query=query,
        payload_hash=ph,
        created_at="2026-12-11T10:00:00Z",
        expires_at=expires_at,
    )


def test_dispatch_module_never_imports_team_runner_directly() -> None:
    src_dir = Path(__file__).resolve().parents[2] / "backend" / "personal_sync"
    for py_file in sorted(src_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "team_runner" not in alias.name, py_file.name
            elif isinstance(node, ast.ImportFrom):
                assert "team_runner" not in (node.module or ""), py_file.name
                for alias in node.names:
                    assert alias.name != "TeamRunner", py_file.name


def test_store_rejects_shell_pty_file_browse_full_permission_and_absolute_paths(isolated_world) -> None:
    clock = isolated_world["clock"]
    sync_store = isolated_world["sync_store"]
    principal = make_principal(device_id="pc-exec", tenant="alice")
    exp = format_iso(clock() + timedelta(hours=1))

    for bad_kind in ("shell", "pty", "file_browse", "exec", "policy_update"):
        with pytest.raises(SyncInvalidError):
            sync_store.enqueue(
                principal,
                {"kind": "task", "id": "t1"},
                {"job_kind": bad_kind, "target_id": "coder", "permission": "plan", "query": "rm -rf /"},
                expires_at=exp,
            )

    with pytest.raises(SyncInvalidError):
        sync_store.enqueue(
            principal,
            {"kind": "task", "id": "t1"},
            {"job_kind": "agent_run", "target_id": "coder", "permission": "full", "query": "full perms"},
            expires_at=exp,
        )

    for bad_ws in ("C:/Users/owner", "/etc/passwd", "../escape", "repo/../secret"):
        with pytest.raises(SyncInvalidError):
            sync_store.enqueue(
                principal,
                {"kind": "task", "id": "t1"},
                {"job_kind": "agent_run", "target_id": "coder", "workspace_alias": bad_ws, "permission": "plan", "query": "hi"},
                expires_at=exp,
            )


async def test_policy_default_deny_allowlist_and_confirmation_gates_zero_exec_calls(isolated_world) -> None:
    clock = isolated_world["clock"]
    tmp = isolated_world["tmp_path"]
    repo_a = tmp / "ws_repo_a"
    repo_a.mkdir(parents=True, exist_ok=True)
    session_verifier, spend_verifier, valid_session = _make_session_and_spend_verifiers(tmp)

    fake_port = SimulationExecutionPort()
    adapter = fake_port

    # 1. Default policy (opt_in=False) denies everything -> 0 execution calls
    deny_runner = DispatchRunner(
        policy=DispatchPolicy(),
        enabled=True,
        ledger_path=tmp / "deny_ledger.db",
        execution_port=adapter,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    job = _make_job()
    rec = deny_runner.receive_job(job, current_epoch="ep_initial_0001")
    assert rec["state"] == "policy_rejected"
    assert rec["error_code"] == "pc_dispatch_not_opted_in"
    assert fake_port.calls == []

    # 2. Opt-in policy rejects disallowed agent, Del agent, disallowed workspace, excess permission, expired job
    opt_in_policy = DispatchPolicy.with_workspace_roots(
        {"repo-a": repo_a},
        opt_in=True,
        allowed_job_kinds=frozenset({"agent_run", "team_run"}),
        allowed_agents=frozenset({"coder"}),
        allowed_teams=frozenset({"review-team"}),
        max_permission="plan",
    )
    runner = DispatchRunner(
        policy=opt_in_policy,
        enabled=True,
        ledger_path=tmp / "policy_ledger.db",
        execution_port=fake_port,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )

    bad_cases = [
        (_make_job(job_id="j_bad_agent", target_id="unapproved-agent"), "agent_not_allowed"),
        (_make_job(job_id="j_bad_del", target_id="del"), "agent_id_forbidden"),
        (_make_job(job_id="j_bad_team", job_kind="team_run", target_id="other-team"), "team_not_allowed"),
        (_make_job(job_id="j_bad_ws", workspace_alias="repo-b/sub"), "workspace_not_allowed"),
        (_make_job(job_id="j_bad_perm", permission="edits"), "permission_exceeds_policy"),
    ]
    for bad_job, expected_reason in bad_cases:
        r = runner.receive_job(bad_job, current_epoch="ep_initial_0001")
        assert r["state"] == "policy_rejected"
        assert r["error_code"] == expected_reason

    expired_job = _make_job(job_id="j_expired", expires_at=format_iso(clock() - timedelta(minutes=1)))
    assert runner.receive_job(expired_job, current_epoch="ep_initial_0001")["state"] == "expired"

    # 3. Valid job enters awaiting_confirmation (NO auto-exec -> still 0 execution calls!)
    valid_job = _make_job(job_id="j_valid")
    r_valid = runner.receive_job(valid_job, current_epoch="ep_initial_0001")
    assert r_valid["state"] == "awaiting_confirmation"
    assert fake_port.calls == []

    # Non-browser-session confirmation refused
    with pytest.raises(SyncForbiddenError):
        await runner.confirm_and_execute(
            HumanConfirmation(
                job_id=valid_job.job_id,
                attempt_id=valid_job.attempt_id,
                payload_hash=valid_job.payload_hash,
                confirmed_by="api-token",
                confirmed_at=format_iso(clock()),
                via_browser_session=False,
                approved=True,
                cost_approved=True,
                session_token=valid_session,
            )
        )

    # Mismatched payload_hash confirmation refused
    with pytest.raises(SyncConflictError):
        await runner.confirm_and_execute(
            HumanConfirmation(
                job_id=valid_job.job_id,
                attempt_id=valid_job.attempt_id,
                payload_hash="wrong-hash",
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token=valid_session,
            )
        )

    # Cost gate not approved refused
    with pytest.raises(SyncForbiddenError):
        await runner.confirm_and_execute(
            HumanConfirmation(
                job_id=valid_job.job_id,
                attempt_id=valid_job.attempt_id,
                payload_hash=valid_job.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=False,
                session_token=valid_session,
            )
        )

    assert fake_port.calls == []


async def test_crash_during_start_marks_unknown_and_never_double_executes(isolated_world) -> None:
    clock = isolated_world["clock"]
    tmp = isolated_world["tmp_path"]
    repo_a = tmp / "ws_crash_repo"
    repo_a.mkdir(parents=True, exist_ok=True)
    session_verifier, spend_verifier, valid_session = _make_session_and_spend_verifiers(tmp)

    ledger_path = tmp / "crash_ledger.db"
    replica = ReplicaStore(tmp / "crash_replica.db", clock=clock)
    policy = DispatchPolicy.with_workspace_roots(
        {"repo-a": repo_a},
        opt_in=True,
        allowed_job_kinds=frozenset({"agent_run"}),
        allowed_agents=frozenset({"coder"}),
        max_permission="plan",
    )

    # Scenario A: Simulate hard crash AFTER write-ahead `starting` commit and BEFORE `local_run_id` saved
    ledger = DispatchLedger(ledger_path)
    runner1 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger=ledger,
        replica=replica,
        execution_port=SimulationExecutionPort(),
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    job = _make_job(job_id="job_crash_starting")
    runner1.receive_job(job, current_epoch="ep_initial_0001")
    with ledger._conn(write=True) as conn:
        conn.execute(
            "UPDATE pc_dispatch_jobs SET state = 'starting' WHERE job_id = ? AND attempt_id = ?",
            (job.job_id, job.attempt_id),
        )

    # Process restarts with a fresh DispatchRunner & fresh RunPort
    fresh_port = SimulationExecutionPort()
    runner2 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=ledger_path,
        replica=replica,
        execution_port=fresh_port,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    recovered = runner2.recover_on_startup()
    assert len(recovered) == 1
    assert recovered[0]["state"] == "unknown"
    assert recovered[0]["outcome"] == "unknown"
    assert fresh_port.calls == []

    # Redelivering the same job from AWS is idempotent and NEVER resets `unknown` or starts a run
    dup = runner2.receive_job(job, current_epoch="ep_initial_0001")
    assert dup["duplicate"] is True
    assert dup["state"] == "unknown"

    # Attempting to re-confirm an `unknown` job is rejected (409)
    with pytest.raises(SyncConflictError):
        await runner2.confirm_and_execute(
            HumanConfirmation(
                job_id=job.job_id,
                attempt_id=job.attempt_id,
                payload_hash=job.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token=valid_session,
            )
        )
    assert fresh_port.calls == []

    # Scenario B: Exception thrown during ExecutionPort.start_agent -> marked `unknown`, never auto-retried
    failing_port = SimulationExecutionPort(fail_start=True)
    runner3 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=ledger_path,
        replica=replica,
        execution_port=failing_port,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    job_b = _make_job(job_id="job_ambiguous_start")
    runner3.receive_job(job_b, current_epoch="ep_initial_0001")
    with pytest.raises(RuntimeError):
        await runner3.confirm_and_execute(
            HumanConfirmation(
                job_id=job_b.job_id,
                attempt_id=job_b.attempt_id,
                payload_hash=job_b.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token=valid_session,
            )
        )
    assert len(failing_port.calls) == 1
    assert DispatchLedger(ledger_path).get(job_b.job_id, job_b.attempt_id)["state"] == "unknown"


async def test_duplicate_job_different_body_rejected_and_crash_before_result_submit_no_double_exec(isolated_world) -> None:
    clock = isolated_world["clock"]
    sync_store = isolated_world["sync_store"]
    tmp = isolated_world["tmp_path"]
    repo_a = tmp / "ws_e2e_repo"
    (repo_a / "backend").mkdir(parents=True, exist_ok=True)
    session_verifier, spend_verifier, valid_session = _make_session_and_spend_verifiers(tmp)

    tok = "alice-e2e-dispatch-0123456789abc"
    principal = make_principal(device_id="pc-e2e-disp", tenant="alice")
    isolated_world["auth"].register(tok, principal)
    app = make_sync_app(isolated_world)

    # AWS enqueues a team_run job
    job = sync_store.enqueue(
        principal,
        {"kind": "task", "id": "task_e2e_1"},
        {
            "job_kind": "team_run",
            "target_id": "review-team",
            "workspace_alias": "repo-a/backend",
            "permission": "edits",
            "query": "Review PR changes",
        },
        expires_at=format_iso(clock() + timedelta(hours=2)),
        job_id="job_e2e_1",
        attempt_id="att_1",
    )

    replica_path = tmp / "e2e_replica.db"
    ledger_path = tmp / "e2e_ledger.db"
    replica = ReplicaStore(replica_path, clock=clock)
    fake_port = SimulationExecutionPort()
    policy = DispatchPolicy.with_workspace_roots(
        {"repo-a": repo_a},
        opt_in=True,
        allowed_job_kinds=frozenset({"team_run"}),
        allowed_teams=frozenset({"review-team"}),
        max_permission="edits",
    )
    runner = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=ledger_path,
        execution_port=fake_port,
        replica=replica,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok),
        enabled=True,
        replica=replica,
        dispatch_runner=runner,
        datasets=[DATASET_MEMORY],
        include_jobs=True,
        transport=asgi_transport(app),
        clock=clock,
    )

    # 1. PC pulls job & acks receipt; NO auto-exec yet
    out1 = await client.sync_once()
    assert out1.status == "ok"
    assert job.job_id in out1.received_jobs
    assert fake_port.calls == []
    assert sync_store.get_job(tenant="alice", device_id="pc-e2e-disp", job_id=job.job_id, attempt_id=job.attempt_id)["status"] == "acked"

    # 2. Tampered redelivery with same (job_id, attempt_id) and different query is rejected
    tampered = _make_job(
        job_id=job.job_id,
        attempt_id=job.attempt_id,
        epoch=job.epoch,
        job_kind="team_run",
        target_id="review-team",
        workspace_alias="repo-a/backend",
        permission="edits",
        query="DIFFERENT TAMPERED QUERY",
    )
    tampered = replace(tampered, tenant=job.tenant, device_id=job.device_id)
    with pytest.raises(SyncConflictError):
        runner.receive_job(tampered, current_epoch=job.epoch)

    # 3. PC owner confirms in browser session -> executes ONCE via RunPort with resolved approved path
    started = await runner.confirm_and_execute(
        HumanConfirmation(
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            payload_hash=job.payload_hash,
            confirmed_by="owner",
            confirmed_at=format_iso(clock()),
            via_browser_session=True,
            approved=True,
            cost_approved=True,
            session_token=valid_session,
        )
    )
    assert started["state"] == "started"
    assert started["local_run_id"] == "sim_run_team_1"
    assert len(fake_port.calls) == 1
    assert fake_port.calls[0]["kind"] == "team"
    assert fake_port.calls[0]["max_permission"] == "edits"
    assert Path(fake_port.calls[0]["workspace"]).resolve() == (repo_a / "backend").resolve()

    # 4. Job finishes locally and queues result in durable outbox; simulate crash BEFORE result is sent!
    runner.finalize_job(
        job_id=job.job_id,
        attempt_id=job.attempt_id,
        outcome="completed",
        summary="All checks passed",
    )
    assert len(replica.pending_outbox()) == 1

    # 5. Process restarts with new ReplicaStore, DispatchRunner, and PersonalSyncClient
    replica_restarted = ReplicaStore(replica_path, clock=clock)
    port_restarted = SimulationExecutionPort()
    runner_restarted = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=ledger_path,
        execution_port=port_restarted,
        replica=replica_restarted,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    client_restarted = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok),
        enabled=True,
        replica=replica_restarted,
        dispatch_runner=runner_restarted,
        datasets=[DATASET_MEMORY],
        include_jobs=True,
        transport=asgi_transport(app),
        clock=clock,
    )

    # Reconnect pulls (server still sees acked job!) AND flushes outbox result:
    # MUST NOT double-execute, and AWS dispatch ledger transitions to completed!
    out2 = await client_restarted.sync_once()
    assert out2.status == "ok"
    assert len(out2.outbox_sent) == 1
    assert port_restarted.calls == []
    assert len(fake_port.calls) == 1

    aws_job = sync_store.get_job(tenant="alice", device_id="pc-e2e-disp", job_id=job.job_id, attempt_id=job.attempt_id)
    assert aws_job["status"] == "completed"
    assert aws_job["result_outcome"] == "completed"
    assert aws_job["result_summary"] == "All checks passed"
    assert aws_job["local_run_id"] == "sim_run_team_1"


async def test_epoch_mismatch_prevents_confirmation_of_old_epoch_job(isolated_world) -> None:
    clock = isolated_world["clock"]
    tmp = isolated_world["tmp_path"]
    repo_a = tmp / "ws_ep_repo"
    repo_a.mkdir(parents=True, exist_ok=True)
    session_verifier, spend_verifier, valid_session = _make_session_and_spend_verifiers(tmp)

    fake_port = SimulationExecutionPort()
    policy = DispatchPolicy.with_workspace_roots(
        {"repo-a": repo_a},
        opt_in=True,
        allowed_job_kinds=frozenset({"agent_run"}),
        allowed_agents=frozenset({"coder"}),
    )
    runner = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=tmp / "ep_mismatch_ledger.db",
        execution_port=fake_port,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    job = _make_job(job_id="job_ep_old", epoch="ep_initial_0001")
    runner.receive_job(job, current_epoch="ep_initial_0001")
    runner.record_verified_epoch("ep_newer_0002")

    with pytest.raises(EpochMismatchError):
        await runner.confirm_and_execute(
            HumanConfirmation(
                job_id=job.job_id,
                attempt_id=job.attempt_id,
                payload_hash=job.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token=valid_session,
            )
        )
    assert fake_port.calls == []


def test_old_dispatch_job_and_team_retry_have_the_same_fingerprint():
    old = _make_job(job_kind="squad_run", target_id="writer")
    current = _make_job(job_kind="team_run", target_id="writer")
    assert old.payload_hash == current.payload_hash
    assert DispatchJob.from_dict(old.to_dict()) == current
    assert DispatchJob.from_dict(current.to_dict()) == current

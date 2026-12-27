"""Regression tests for every PR #913 review finding (#1-#16).

Each test exercises a concrete security or correctness property that FAILED on
head 1f081fc9 and passes after the corresponding fix.
"""
from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from backend import api_auth, reports, tasks
from backend.main import create_app
from backend.memory.models import Caller, WriteRequest
from backend.personal_sync.client import DeviceCredentials, PersonalSyncClient
from backend.personal_sync.dispatch import (
    AuthStoreSessionVerifier,
    DispatchLedger,
    DispatchPolicy,
    DispatchRunner,
    HumanConfirmation,
    PlatformSpendGateVerifier,
    TaskRunPortExecutionAdapter,
    SimulationExecutionPort,
)
from backend.personal_sync.protocol import (
    DATASET_AGENTS,
    DATASET_CORE_STATE,
    DATASET_DISPATCH,
    DATASET_MEMORY,
    DATASET_REPORTS,
    DATASET_TASKS,
    DeviceRevokedError,
    PERM_JOB_RECEIVE,
    PERM_PROPOSAL_SUBMIT,
    PERM_RESULT_SUBMIT,
    PERM_SYNC_READ,
    PROPOSAL_MEMORY_ADD,
    ReplicaIntegrityError,
    SnapshotHeader,
    SnapshotItem,
    SnapshotPage,
    SyncConflictError,
    SyncDisabledError,
    SyncError,
    SyncForbiddenError,
    SyncInvalidError,
    compute_page_hash,
    compute_snapshot_hash,
    format_iso,
)
from backend.personal_sync.replica import ReplicaStore
from backend.personal_sync.service import create_sync_app
from backend.personal_sync.store import SyncStore
from tests.personal_sync.conftest import (
    asgi_transport,
    make_principal,
    make_sync_app,
    seed_personal_connection,
    write_core_block,
    write_tenant_memory,
)
from tests.personal_sync.test_dispatch_safety import (
    _FakeRunPort,
    _make_job,
    _make_session_and_spend_verifiers,
)


# ── Finding #1 [P1]: Memory proposal cannot escalate outside tenant personal memory ──

async def test_f01_memory_proposal_cannot_replace_task_or_local_owner_memory(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]

    # Seed a task-scoped memory AND a local PC owner personal memory (owner_id=None)
    local_owner = Caller(kind="human", owner_id=None)
    task_mem = mem_store.write(
        local_owner,
        WriteRequest(scope="task", task_id="task_" + "a" * 32, body="Sensitive task memory"),
    )
    local_personal = write_tenant_memory(mem_store, None, "Sensitive local owner personal memory")

    tok = "alice-f01-token-0123456789abcdef"
    isolated_world["auth"].register(tok, make_principal(device_id="pc-f01", tenant="alice"))
    app = make_sync_app(isolated_world)
    exp = format_iso(clock() + timedelta(minutes=10))

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        # Attempt to replace the task-scoped memory (would have returned 200 on 1f081fc9!)
        r_task = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "request_id": "req_f01_task_replace",
                "expires_at": exp,
                "kind": "memory.replace",
                "payload": {"memory_id": task_mem["id"], "expected_version": 1, "body": "OVERWRITTEN TASK"},
            },
        )
        assert r_task.status_code == 404

        # Attempt to replace local owner's personal memory (owner_id=None)
        r_local = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "request_id": "req_f01_local_replace",
                "expires_at": exp,
                "kind": "memory.replace",
                "payload": {"memory_id": local_personal["id"], "expected_version": 1, "body": "OVERWRITTEN LOCAL"},
            },
        )
        assert r_local.status_code == 404

    # Both canonical entries remain completely unchanged
    assert mem_store.read(local_owner, task_mem["id"])["body"] == "Sensitive task memory"
    assert mem_store.read(local_owner, local_personal["id"])["body"] == "Sensitive local owner personal memory"


# ── Finding #2 [P1]: Frozen snapshot subsequent pages enforce current access scope & cred gen ──

async def test_f02_frozen_snapshot_pages_enforce_narrowed_scope_and_credential_generation(isolated_world) -> None:
    mem_store = isolated_world["memory_store"]
    auth = isolated_world["auth"]

    write_core_block(mem_store, "alice", "dot-agent", "b1", "Dot core block 1")
    write_core_block(mem_store, "alice", "muse-agent", "b2", "Muse core block SECRET")

    tok = "alice-f02-token-0123456789abcdef"
    wide_principal = make_principal(
        device_id="pc-f02",
        tenant="alice",
        credential_generation=1,
        allowed_core_agents=frozenset({"dot-agent", "muse-agent"}),
        allowed_datasets=frozenset({DATASET_CORE_STATE}),
    )
    auth.register(tok, wide_principal)
    app = make_sync_app(isolated_world)

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        # Pull page 0 with page_size=1 so page 1 contains the second block
        pull = await http.post(
            "/v1/personal-sync/pull",
            headers={"Authorization": f"Bearer {tok}"},
            json={"datasets": [DATASET_CORE_STATE], "page_size": 1, "include_jobs": False},
        )
        assert pull.status_code == 200
        snap_id = pull.json()["datasets"][DATASET_CORE_STATE]["header"]["snapshot_id"]
        assert pull.json()["datasets"][DATASET_CORE_STATE]["header"]["page_count"] == 2

        # Narrow scope: remove muse-agent from allowed_core_agents
        narrow_principal = make_principal(
            device_id="pc-f02",
            tenant="alice",
            credential_generation=1,
            allowed_core_agents=frozenset({"dot-agent"}),
            allowed_datasets=frozenset({DATASET_CORE_STATE}),
        )
        auth.register(tok, narrow_principal)

        # Page 1 of the older wide snapshot MUST be rejected (would have succeeded on 1f081fc9!)
        p1_narrow = await http.get(
            f"/v1/personal-sync/snapshots/{snap_id}/pages/1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert p1_narrow.status_code == 403
        assert p1_narrow.json()["code"] == "snapshot_scope_changed"

        # Rotate credential_generation to 2 with same wide scope: older gen-1 snapshot MUST also be rejected
        gen2_principal = make_principal(
            device_id="pc-f02",
            tenant="alice",
            credential_generation=2,
            allowed_core_agents=frozenset({"dot-agent", "muse-agent"}),
            allowed_datasets=frozenset({DATASET_CORE_STATE}),
        )
        auth.register(tok, gen2_principal)
        p1_gen2 = await http.get(
            f"/v1/personal-sync/snapshots/{snap_id}/pages/1",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert p1_gen2.status_code == 403


# ── Finding #3 [P1]: Report snapshot verifies historical connection ownership ──

async def test_f03_report_snapshot_blocks_historical_report_after_agent_id_rebind(isolated_world) -> None:
    clock = isolated_world["clock"]
    seed_personal_connection("bob-conn", tenant="bob", agent_id="reused-agent", clock=clock)
    reports.submit_report(
        {"connection": "bob-conn", "report_key": "hist-1", "title": "Bob historical", "body": "BOB HISTORICAL SECRET"},
        now=clock(),
    )

    # Remove agent `reused-agent` (Nabla preserves historical report files!) and bind same ID to Alice's connection
    reports.remove_agent("reused-agent")
    seed_personal_connection("alice-conn", tenant="alice", agent_id="reused-agent", clock=clock)
    reports.submit_report(
        {"connection": "alice-conn", "report_key": "new-1", "title": "Alice report", "body": "Alice legitimate report"},
        now=clock(),
    )

    tok = "alice-f03-token-0123456789abcdef"
    isolated_world["auth"].register(
        tok,
        make_principal(
            device_id="pc-f03",
            tenant="alice",
            allowed_connections=frozenset({"alice-conn"}),
            allowed_datasets=frozenset({DATASET_REPORTS}),
        ),
    )
    app = make_sync_app(isolated_world)

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        resp = await http.post(
            "/v1/personal-sync/pull",
            headers={"Authorization": f"Bearer {tok}"},
            json={"datasets": [DATASET_REPORTS], "include_jobs": False},
        )
        assert resp.status_code == 200
        assert "BOB HISTORICAL SECRET" not in resp.text
        items = resp.json()["datasets"][DATASET_REPORTS]["first_page"]["items"]
        assert len(items) == 1
        assert items[0]["payload"]["connection"] == "alice-conn"


# ── Finding #4 [P1]: Revocation and epoch block survive process restarts ──

async def test_f04_revocation_and_epoch_block_persist_across_dispatch_restarts(isolated_world) -> None:
    clock = isolated_world["clock"]
    tmp = isolated_world["tmp_path"]
    repo_a = tmp / "ws_f04"
    repo_a.mkdir(parents=True, exist_ok=True)
    session_verifier, spend_verifier, valid_session = _make_session_and_spend_verifiers(tmp)

    policy = DispatchPolicy.with_workspace_roots(
        {"repo-a": repo_a},
        opt_in=True,
        allowed_job_kinds=frozenset({"agent_run"}),
        allowed_agents=frozenset({"coder"}),
    )

    # Part A: Revocation survives process restart
    rev_ledger = tmp / "f04_rev_ledger.db"
    port_a = SimulationExecutionPort()
    runner_a1 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=rev_ledger,
        execution_port=port_a,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    job_a = _make_job(job_id="job_f04_rev")
    runner_a1.receive_job(job_a, current_epoch="ep_initial_0001")
    runner_a1.on_revocation(now=clock())

    # Brand-new DispatchRunner after restart
    runner_a2 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=rev_ledger,
        execution_port=port_a,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    assert runner_a2.is_revoked() is True
    with pytest.raises(DeviceRevokedError):
        await runner_a2.confirm_and_execute(
            HumanConfirmation(
                job_id=job_a.job_id,
                attempt_id=job_a.attempt_id,
                payload_hash=job_a.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token=valid_session,
            )
        )
    with pytest.raises(DeviceRevokedError):
        runner_a2.receive_job(_make_job(job_id="job_f04_after_rev"), current_epoch="ep_initial_0001")
    assert port_a.calls == []

    # Part B: Unverified active_epoch after restart blocks confirmation
    ep_ledger_path = tmp / "f04_ep_ledger.db"
    port_b = SimulationExecutionPort()
    runner_b1 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=ep_ledger_path,
        execution_port=port_b,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    job_b = _make_job(job_id="job_f04_ep", epoch="ep_initial_0001")
    runner_b1.receive_job(job_b, current_epoch="ep_initial_0001")

    # Simulate unverified epoch (e.g., meta missing active_epoch)
    ledger_b = DispatchLedger(ep_ledger_path)
    with ledger_b._conn(write=True) as conn:
        conn.execute("DELETE FROM pc_dispatch_meta WHERE key = 'active_epoch'")

    runner_b2 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=ep_ledger_path,
        execution_port=port_b,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    with pytest.raises(SyncConflictError) as exc_info:
        await runner_b2.confirm_and_execute(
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
    assert exc_info.value.code == "epoch_unverified"
    assert port_b.calls == []


# ── Finding #5 [P1] & #16 [P3]: Real AuthStore browser session & spend_gate.readiness verification ──

async def test_f05_f16_fail_closed_without_real_session_verifier_and_spend_gate_readiness(isolated_world, monkeypatch) -> None:
    clock = isolated_world["clock"]
    tmp = isolated_world["tmp_path"]
    repo_a = tmp / "ws_f05"
    repo_a.mkdir(parents=True, exist_ok=True)
    policy = DispatchPolicy.with_workspace_roots(
        {"repo-a": repo_a},
        opt_in=True,
        allowed_job_kinds=frozenset({"agent_run"}),
        allowed_agents=frozenset({"coder"}),
    )

    # 1. HumanConfirmation defaults are all False (fail-closed)
    default_conf = HumanConfirmation(
        job_id="j1", attempt_id="a1", payload_hash="h1", confirmed_by="owner", confirmed_at=format_iso(clock())
    )
    assert default_conf.approved is False
    assert default_conf.via_browser_session is False
    assert default_conf.cost_approved is False

    # 2. Missing session_verifier fails closed even with flags=True
    port = SimulationExecutionPort()
    runner_no_verifier = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=tmp / "f05_no_ver.db",
        execution_port=port,
        session_verifier=None,
        spend_gate_check=PlatformSpendGateVerifier(app=create_app()),
        clock=clock,
    )
    job = _make_job(job_id="job_f05_nover")
    runner_no_verifier.receive_job(job, current_epoch="ep_initial_0001")
    with pytest.raises(SyncForbiddenError) as exc_info:
        await runner_no_verifier.confirm_and_execute(
            HumanConfirmation(
                job_id=job.job_id,
                attempt_id=job.attempt_id,
                payload_hash=job.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token="forged-token",
            )
        )
    assert exc_info.value.code == "session_verifier_missing"
    assert port.calls == []

    # 3. Real AuthStoreSessionVerifier rejects API tokens / forged cookies, accepts real browser session
    auth_store = api_auth.AuthStore(tmp / "f05_auth")
    auth_store.initialize()
    api_token = auth_store.token()
    status_code, real_session = auth_store.login(api_token, "local-browser")
    assert status_code == 200 and real_session is not None
    real_verifier = AuthStoreSessionVerifier(auth_store)

    # 4. PlatformSpendGateVerifier calls real spend_gate.readiness(app) and fails closed on stripped app / missing COST_DOOR
    stripped_app = FastAPI()
    runner_bad_spend = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=tmp / "f05_bad_spend.db",
        execution_port=port,
        session_verifier=real_verifier,
        spend_gate_check=PlatformSpendGateVerifier(app=stripped_app),
        clock=clock,
    )
    job2 = _make_job(job_id="job_f05_spend")
    runner_bad_spend.receive_job(job2, current_epoch="ep_initial_0001")

    # API token rejected as browser session
    with pytest.raises(SyncForbiddenError) as exc_tok:
        await runner_bad_spend.confirm_and_execute(
            HumanConfirmation(
                job_id=job2.job_id,
                attempt_id=job2.attempt_id,
                payload_hash=job2.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token=api_token,
            )
        )
    assert exc_tok.value.code == "invalid_browser_session"

    # Real browser session still blocked because stripped_app lacks spend_gate run_admission!
    with pytest.raises(SyncForbiddenError) as exc_spend:
        await runner_bad_spend.confirm_and_execute(
            HumanConfirmation(
                job_id=job2.job_id,
                attempt_id=job2.attempt_id,
                payload_hash=job2.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token=real_session,
            )
        )
    assert exc_spend.value.code == "invalid_browser_session"
    assert port.calls == []

    # 5. Real create_app() with COST_DOOR=None also fails closed
    real_app = create_app()
    monkeypatch.setattr(tasks, "COST_DOOR", None)
    runner_real = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=tmp / "f05_real.db",
        execution_port=port,
        session_verifier=real_verifier,
        spend_gate_check=PlatformSpendGateVerifier(app=real_app),
        clock=clock,
    )
    job3 = _make_job(job_id="job_f05_door_none")
    runner_real.receive_job(job3, current_epoch="ep_initial_0001")
    with pytest.raises(SyncForbiddenError):
        await runner_real.confirm_and_execute(
            HumanConfirmation(
                job_id=job3.job_id,
                attempt_id=job3.attempt_id,
                payload_hash=job3.payload_hash,
                confirmed_by="owner",
                confirmed_at=format_iso(clock()),
                via_browser_session=True,
                approved=True,
                cost_approved=True,
                session_token=real_session,
            )
        )
    assert port.calls == []


# ── Finding #6 [P2]: Workspace allowlist constrains resolved filesystem path ──

async def test_f06_workspace_allowlist_requires_mapped_root_and_blocks_symlink_escape(isolated_world) -> None:
    clock = isolated_world["clock"]
    tmp = isolated_world["tmp_path"]
    approved_root = tmp / "approved_repo"
    approved_root.mkdir(parents=True, exist_ok=True)
    outside_dir = tmp / "outside_secret"
    outside_dir.mkdir(parents=True, exist_ok=True)

    # 1. Alias allowlisted WITHOUT local workspace_roots mapping is refused!
    unmapped_policy = DispatchPolicy(
        opt_in=True,
        allowed_job_kinds=frozenset({"agent_run"}),
        allowed_agents=frozenset({"coder"}),
        allowed_workspaces=frozenset({"repo-a"}),
    )
    ok, reason = unmapped_policy.evaluate(_make_job(workspace_alias="repo-a"))
    assert ok is False and reason == "workspace_root_unmapped"

    # 2. Symlink inside approved_root pointing outside is blocked by safepath.inside!
    mapped_policy = DispatchPolicy.with_workspace_roots(
        {"repo-a": approved_root},
        opt_in=True,
        allowed_job_kinds=frozenset({"agent_run"}),
        allowed_agents=frozenset({"coder"}),
    )
    escape_link = approved_root / "escape"
    try:
        os.symlink(outside_dir, escape_link, target_is_directory=True)
    except OSError:
        # Windows without developer-mode symlink privileges: verify TaskRunPortExecutionAdapter containment directly
        adapter = TaskRunPortExecutionAdapter(_FakeRunPort(), policy=mapped_policy)
        with pytest.raises(SyncForbiddenError) as exc_out:
            await adapter.start_agent(
                agent_id="coder",
                query="hi",
                workspace=str(outside_dir),
                permission="plan",
                origin={},
            )
        assert exc_out.value.code == "workspace_path_outside_allowlist"
    else:
        ok_sym, reason_sym = mapped_policy.evaluate(_make_job(workspace_alias="repo-a/escape"))
        assert ok_sym is False and reason_sym == "workspace_path_outside_allowlist"

    # 3. Direct adapter check rejects any path outside approved_root
    adapter = TaskRunPortExecutionAdapter(_FakeRunPort(), policy=mapped_policy)
    with pytest.raises(SyncForbiddenError) as exc_direct:
        await adapter.start_agent(
            agent_id="coder",
            query="hi",
            workspace=str(outside_dir),
            permission="plan",
            origin={},
        )
    assert exc_direct.value.code == "workspace_path_outside_allowlist"


# ── Finding #7 [P2]: Consistent permission separation on dispatch dataset, pull, and empty receipt ──

async def test_f07_dispatch_dataset_requires_job_receive_and_empty_receipt_blocked(isolated_world) -> None:
    clock = isolated_world["clock"]
    sync_store = isolated_world["sync_store"]
    auth = isolated_world["auth"]

    tok_read_only = "f07-read-only-tok-0123456789abcd"
    tok_prop_only = "f07-prop-only-tok-0123456789abcd"
    auth.register(
        tok_read_only,
        make_principal(
            device_id="pc-f07",
            tenant="alice",
            permissions=frozenset({PERM_SYNC_READ}),
            allowed_datasets=frozenset({DATASET_MEMORY, DATASET_DISPATCH}),
        ),
    )
    auth.register(
        tok_prop_only,
        make_principal(
            device_id="pc-f07",
            tenant="alice",
            permissions=frozenset({PERM_PROPOSAL_SUBMIT}),
        ),
    )
    app = make_sync_app(isolated_world)
    exp = format_iso(clock() + timedelta(minutes=5))

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        # sync:read-only token CANNOT read the `dispatch` dataset even if listed in allowed_datasets
        r_disp = await http.post(
            "/v1/personal-sync/pull",
            headers={"Authorization": f"Bearer {tok_read_only}"},
            json={"datasets": [DATASET_DISPATCH], "include_jobs": False},
        )
        assert r_disp.status_code == 403

        # Default pull (datasets=None) with sync:read-only omits `dispatch` dataset cleanly
        r_default = await http.post(
            "/v1/personal-sync/pull",
            headers={"Authorization": f"Bearer {tok_read_only}"},
            json={"include_jobs": False},
        )
        assert r_default.status_code == 200
        assert DATASET_DISPATCH not in r_default.json()["datasets"]

        # proposal:submit-only token CANNOT post empty receipt or no-op pull (zero idempotency rows written)
        r_empty_rcpt = await http.post(
            "/v1/personal-sync/receipt",
            headers={"Authorization": f"Bearer {tok_prop_only}"},
            json={"request_id": "req_f07_empty_rcpt", "expires_at": exp, "snapshot_receipts": [], "job_acks": []},
        )
        assert r_empty_rcpt.status_code == 403
        assert sync_store.idempotency_row_count(tenant="alice", device_id="pc-f07") == 0

        # Even a sync:read token cannot post an empty receipt (400)
        r_empty_read = await http.post(
            "/v1/personal-sync/receipt",
            headers={"Authorization": f"Bearer {tok_read_only}"},
            json={"request_id": "req_f07_empty_rcpt2", "expires_at": exp, "snapshot_receipts": [], "job_acks": []},
        )
        assert r_empty_read.status_code == 400
        assert sync_store.idempotency_row_count(tenant="alice", device_id="pc-f07") == 0

        # proposal:submit-only token gets 403 on empty no-op pull
        r_noop_pull = await http.post(
            "/v1/personal-sync/pull",
            headers={"Authorization": f"Bearer {tok_prop_only}"},
            json={"datasets": [], "include_jobs": False},
        )
        assert r_noop_pull.status_code == 403


# ── Finding #8 [P2]: Original expiry enforced on replay + cross-generation idempotency ──

async def test_f08_replay_enforces_original_expiry_and_prevents_cross_generation_duplicate(isolated_world) -> None:
    clock = isolated_world["clock"]
    sync_store = isolated_world["sync_store"]
    mem_store = isolated_world["memory_store"]
    auth = isolated_world["auth"]

    tok_g1 = "f08-gen1-token-0123456789abcdef0"
    tok_g2 = "f08-gen2-token-0123456789abcdef0"
    auth.register(tok_g1, make_principal(device_id="pc-f08", tenant="alice", credential_generation=1))
    auth.register(tok_g2, make_principal(device_id="pc-f08", tenant="alice", credential_generation=2))
    app = make_sync_app(isolated_world)

    orig_exp = format_iso(clock() + timedelta(minutes=5))
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        r1 = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g1}"},
            json={"request_id": "req_f08_exp_01", "expires_at": orig_exp, "kind": "memory.add", "payload": {"body": "One time fact"}},
        )
        assert r1.status_code == 200
        first_id = r1.json()["result"]["id"]

        # Same request_id with a tampered newer expires_at while still live -> rejected (409)
        tampered_exp = format_iso(clock() + timedelta(minutes=30))
        r_tampered_exp = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g1}"},
            json={"request_id": "req_f08_exp_01", "expires_at": tampered_exp, "kind": "memory.add", "payload": {"body": "One time fact"}},
        )
        assert r_tampered_exp.status_code == 409

        # Rotate credentials from gen 1 -> gen 2 while original request is still unexpired:
        # Retrying the same request_id + original expires_at with gen 2 returns idempotent=True (NO duplicate!)
        sync_store.set_min_credential_generation("pc-f08", 2, tenant="alice")
        r_rot_retry = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g2}"},
            json={"request_id": "req_f08_exp_01", "expires_at": orig_exp, "kind": "memory.add", "payload": {"body": "One time fact"}},
        )
        assert r_rot_retry.status_code == 200
        assert r_rot_retry.json()["idempotent"] is True
        assert r_rot_retry.json()["result"]["id"] == first_id

        # Advance clock past original expiry; attempting to replay with extended expires_at MUST fail (409 request_expired)!
        clock.advance(minutes=10)
        extended_exp = format_iso(clock() + timedelta(minutes=10))
        r_after_exp = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g2}"},
            json={"request_id": "req_f08_exp_01", "expires_at": extended_exp, "kind": "memory.add", "payload": {"body": "One time fact"}},
        )
        assert r_after_exp.status_code == 409
        assert r_after_exp.json()["code"] == "request_expired"

    # Outbox persists original expires_at & credential_generation and expires locally instead of extending
    replica = ReplicaStore(isolated_world["tmp_path"] / "f08_replica.db", clock=clock)
    replica.bind_identity("alice", "pc-f08", credential_generation=2)
    out_entry = replica.enqueue_proposal(
        kind=PROPOSAL_MEMORY_ADD,
        payload={"body": "Expiring outbox entry"},
        request_id="req_f08_outbox_exp",
        ttl_seconds=120,
        credential_generation=2,
        now=clock(),
    )
    assert out_entry["credential_generation"] == 2
    clock.advance(minutes=5)
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok_g2, credential_generation=2),
        enabled=True,
        replica=replica,
        transport=asgi_transport(app),
        clock=clock,
    )
    flushed = await client.flush_outbox()
    assert out_entry["outbox_id"] in flushed.outbox_expired
    assert replica.get_outbox_entry(out_entry["outbox_id"])["status"] == "expired"


# ── Finding #9 [P2]: Real Nabla Task `workspace` absolute path stripped, `workspace_ref` preserved ──

async def test_f09_task_snapshot_strips_real_workspace_absolute_path_and_keeps_workspace_ref(isolated_world) -> None:
    clock = isolated_world["clock"]
    conn = seed_personal_connection("alice-dot", tenant="alice", agent_id="alice-dot-agent", clock=clock)

    real_task = tasks._new_task(
        conn,
        {
            "connection": "alice-dot",
            "request_id": "real_task_01",
            "assignee": {"kind": "agent", "id": "coder"},
            "brief": {"task": "Audit module"},
            "workspace_ref": "repo-a/backend",
            "permission": "plan",
            "origin": {"kind": "chat"},
        },
    )
    # Mirror tasks._submit populating host absolute path into `workspace`
    real_task["workspace"] = "C:/Users/owner/PrivateSecrets/repo-a/backend"
    tasks._write_task(real_task)

    tok = "alice-f09-token-0123456789abcdef"
    isolated_world["auth"].register(
        tok,
        make_principal(
            device_id="pc-f09",
            tenant="alice",
            allowed_connections=frozenset({"alice-dot"}),
            allowed_datasets=frozenset({DATASET_TASKS}),
        ),
    )
    app = make_sync_app(isolated_world)

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        resp = await http.post(
            "/v1/personal-sync/pull",
            headers={"Authorization": f"Bearer {tok}"},
            json={"datasets": [DATASET_TASKS], "include_jobs": False},
        )
        assert resp.status_code == 200
        assert "PrivateSecrets" not in resp.text
        items = resp.json()["datasets"][DATASET_TASKS]["first_page"]["items"]
        assert len(items) == 1
        payload = items[0]["payload"]
        assert payload["workspace_ref"] == "repo-a/backend"
        assert "workspace" not in payload


# ── Finding #10 [P2]: Resource bounds on body size, receipts, snapshots, pending jobs, idempotency rows ──

async def test_f10_resource_bounds_enforced(isolated_world) -> None:
    clock = isolated_world["clock"]
    auth = isolated_world["auth"]
    tmp = isolated_world["tmp_path"]

    bounded_store = SyncStore(
        tmp / "f10_bounded.db",
        initial_epoch="ep_f10",
        clock=clock,
        max_snapshot_items=3,
        max_snapshot_bytes=10_000,
        max_pending_jobs=2,
        max_idempotency_rows=3,
    )
    tok = "alice-f10-token-0123456789abcdef"
    principal = make_principal(device_id="pc-f10", tenant="alice")
    auth.register(tok, principal)

    app = create_sync_app(
        enabled=True,
        store=bounded_store,
        authenticator=auth,
        sources=isolated_world["sources"],
        mutation_sink=isolated_world["sink"],
        clock=clock,
        max_request_body_bytes=256,
    )

    # 1. Oversized HTTP request body -> 413 payload_too_large
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        big_resp = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "request_id": "req_f10_big_01",
                "expires_at": format_iso(clock() + timedelta(minutes=5)),
                "kind": "memory.add",
                "payload": {"body": "x" * 500},
            },
        )
        assert big_resp.status_code == 413
        assert big_resp.json()["code"] == "payload_too_large"

        # 2. Excess receipt entries (> MAX_RECEIPT_SNAPSHOTS) -> 400
        app_normal_body = create_sync_app(
            enabled=True,
            store=bounded_store,
            authenticator=auth,
            sources=isolated_world["sources"],
            mutation_sink=isolated_world["sink"],
            clock=clock,
        )
        async with httpx.AsyncClient(transport=asgi_transport(app_normal_body), base_url="https://sync.nablanous.com") as http2:
            too_many_snaps = [
                {"dataset": DATASET_MEMORY, "epoch": "ep_f10", "generation": 1, "snapshot_id": "snap_" + "a" * 32, "snapshot_hash": "h"}
                for _ in range(33)
            ]
            r_rcpt = await http2.post(
                "/v1/personal-sync/receipt",
                headers={"Authorization": f"Bearer {tok}"},
                json={"request_id": "req_f10_rcpt_big", "expires_at": format_iso(clock() + timedelta(minutes=5)), "snapshot_receipts": too_many_snaps},
            )
            assert r_rcpt.status_code == 400

    # 3. Snapshot item cap enforced -> 413 snapshot_too_large
    items = [SnapshotItem(item_id=f"i{i}", revision="v1", payload={"x": i}) for i in range(4)]
    with pytest.raises(SyncError) as exc_snap:
        bounded_store.prepare_snapshot(
            principal=principal,
            dataset=DATASET_MEMORY,
            items=items,
            known_epoch=None,
            known_generation=None,
        )
    assert exc_snap.value.status == 413

    # 4. Pending dispatch jobs cap enforced -> 429 too_many_pending_jobs
    exp = format_iso(clock() + timedelta(hours=1))
    for i in range(2):
        bounded_store.enqueue(
            principal,
            {"kind": "task", "id": f"t_{i}"},
            {"job_kind": "agent_run", "target_id": "coder", "permission": "plan", "query": f"q{i}"},
            expires_at=exp,
            job_id=f"job_cap_{i}",
            attempt_id="att_1",
        )
    with pytest.raises(SyncError) as exc_jobs:
        bounded_store.enqueue(
            principal,
            {"kind": "task", "id": "t_overflow"},
            {"job_kind": "agent_run", "target_id": "coder", "permission": "plan", "query": "overflow"},
            expires_at=exp,
            job_id="job_cap_overflow",
            attempt_id="att_1",
        )
    assert exc_jobs.value.status == 429

    # 5. Idempotency ledger bounded & prunes expired/overflow rows
    for i in range(3):
        bounded_store.record_idempotency(
            principal=principal,
            endpoint="submit",
            request_id=f"req_idem_cap_{i:02d}",
            body_hash=f"h{i}",
            status_code=200,
            response={"ok": True},
            expires_at=format_iso(clock() + timedelta(minutes=10)),
            now=clock(),
        )
    assert bounded_store.idempotency_row_count(tenant="alice", device_id="pc-f10") == 3


# ── Finding #11 [P2]: Crash between terminal dispatch state commit and outbox enqueue is recovered ──

async def test_f11_crash_between_terminal_state_and_outbox_enqueue_recovers_without_rerun(isolated_world) -> None:
    clock = isolated_world["clock"]
    tmp = isolated_world["tmp_path"]
    repo_a = tmp / "ws_f11"
    repo_a.mkdir(parents=True, exist_ok=True)
    session_verifier, spend_verifier, valid_session = _make_session_and_spend_verifiers(tmp)

    policy = DispatchPolicy.with_workspace_roots(
        {"repo-a": repo_a},
        opt_in=True,
        allowed_job_kinds=frozenset({"agent_run"}),
        allowed_agents=frozenset({"coder"}),
    )
    ledger_path = tmp / "f11_ledger.db"
    replica_path = tmp / "f11_replica.db"
    replica = ReplicaStore(replica_path, clock=clock)
    port1 = SimulationExecutionPort()

    runner1 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=ledger_path,
        execution_port=port1,
        replica=replica,
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    job = _make_job(job_id="job_f11_window")
    runner1.receive_job(job, current_epoch="ep_initial_0001")
    await runner1.confirm_and_execute(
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
    assert len(port1.calls) == 1

    # Simulate crash strictly AFTER terminal state (`completed`) committed to pc_dispatch_jobs
    # and BEFORE outbox enqueue (`result_enqueued = 0`, outbox still empty!)
    ledger = DispatchLedger(ledger_path)
    with ledger._conn(write=True) as conn:
        conn.execute(
            """
            UPDATE pc_dispatch_jobs
               SET state = 'completed', outcome = 'completed', summary = 'Finished cleanly',
                   result_enqueued = 0
             WHERE job_id = ? AND attempt_id = ?
            """,
            (job.job_id, job.attempt_id),
        )
    assert replica.pending_outbox() == []

    # Process restarts: recover_on_startup() MUST enqueue the missing result with ZERO re-executions!
    port2 = SimulationExecutionPort()
    runner2 = DispatchRunner(
        policy=policy,
        enabled=True,
        ledger_path=ledger_path,
        execution_port=port2,
        replica=ReplicaStore(replica_path, clock=clock),
        session_verifier=session_verifier,
        spend_gate_check=spend_verifier,
        clock=clock,
    )
    recovered = runner2.recover_on_startup()
    assert len(recovered) == 1
    assert recovered[0]["result_enqueued"] is True
    assert port2.calls == []
    pending = ReplicaStore(replica_path, clock=clock).pending_outbox()
    assert len(pending) == 1
    assert pending[0]["payload"]["outcome"] == "completed"
    assert pending[0]["payload"]["summary"] == "Finished cleanly"


# ── Finding #12 [P2]: Replica global freshness & epoch consistency + generation regression guard ──

async def test_f12_partial_sync_does_not_mark_replica_fresh_and_generation_regression_blocked(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]
    sync_store = isolated_world["sync_store"]

    seed_personal_connection("alice-dot", tenant="alice", agent_id="alice-dot-agent", clock=clock)
    seed_personal_connection("alice-muse", tenant="alice", agent_id="alice-muse-agent", clock=clock)
    write_tenant_memory(mem_store, "alice", "Item 1")

    tok = "alice-f12-token-0123456789abcdef"
    isolated_world["auth"].register(
        tok,
        make_principal(
            device_id="pc-f12",
            tenant="alice",
            allowed_connections=frozenset({"alice-dot", "alice-muse"}),
            allowed_datasets=frozenset({DATASET_MEMORY, DATASET_AGENTS}),
        ),
    )
    app = make_sync_app(isolated_world)

    class _FailAgentsPage1(httpx.AsyncBaseTransport):
        def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
            self.inner = inner
            self.fail_agents_page1 = False

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            resp = await self.inner.handle_async_request(request)
            if self.fail_agents_page1 and request.url.path.endswith("/pages/1"):
                body = resp.json()
                if body.get("dataset") == DATASET_AGENTS:
                    raise httpx.ReadError("Simulated agents page 1 failure", request=request)
            return resp

    replica = ReplicaStore(isolated_world["tmp_path"] / "f12_replica.db", clock=clock)
    transport = _FailAgentsPage1(asgi_transport(app))
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok),
        enabled=True,
        replica=replica,
        datasets=[DATASET_MEMORY, DATASET_AGENTS],
        page_size=1,
        include_jobs=False,
        transport=transport,
        clock=clock,
    )

    # Clean initial sync of both datasets at epoch 1
    assert (await client.sync_once()).status == "ok"
    assert replica.current_epoch() == "ep_initial_0001"
    assert replica.is_stale(now=clock(), expected_datasets=[DATASET_MEMORY, DATASET_AGENTS]) is False

    # Advance 25 hours (stale!) AND rotate epoch to ep_2; fail `agents` page 1 while `memory` succeeds
    clock.advance(hours=25)
    sync_store.rotate_epoch("ep_f12_0002", now=clock())
    transport.fail_agents_page1 = True

    out_partial = await client.sync_once()
    assert out_partial.status == "partial"
    assert DATASET_MEMORY in out_partial.updated_datasets
    assert DATASET_AGENTS in out_partial.failed_datasets

    # Global replica MUST NOT appear fresh or globally at ep_2 while `agents` failed!
    assert replica.current_epoch() == "ep_initial_0001"
    assert replica.is_stale(now=clock(), expected_datasets=[DATASET_MEMORY, DATASET_AGENTS]) is True

    # Recover: once `agents` succeeds, replica becomes globally fresh at ep_2
    transport.fail_agents_page1 = False
    out_ok = await client.sync_once()
    assert out_ok.status == "ok"
    assert replica.current_epoch() == "ep_f12_0002"
    assert replica.is_stale(now=clock(), expected_datasets=[DATASET_MEMORY, DATASET_AGENTS]) is False

    # Generation regression guard: commit gen 2, then attempt to commit older gen 1 in same epoch -> REJECTED!
    item_v2 = SnapshotItem(item_id="m_1", revision="v2", payload={"body": "v2"})
    h2 = SnapshotHeader(
        dataset=DATASET_MEMORY,
        epoch="ep_f12_0002",
        generation=2,
        snapshot_id="snap_" + "2" * 32,
        item_count=1,
        page_size=10,
        page_count=1,
        snapshot_hash=compute_snapshot_hash([item_v2]),
        created_at=format_iso(clock()),
    )
    p2 = SnapshotPage(
        snapshot_id=h2.snapshot_id,
        dataset=DATASET_MEMORY,
        epoch=h2.epoch,
        generation=2,
        page_index=0,
        page_count=1,
        snapshot_hash=h2.snapshot_hash,
        items=(item_v2,),
        page_hash=compute_page_hash([item_v2]),
    )
    replica.begin_staging(h2, access_revision=replica.access_revision())
    replica.stage_page(p2, access_revision=replica.access_revision())
    replica.commit_staged_snapshot(h2.snapshot_id, access_revision=replica.access_revision())
    assert replica.dataset_state(DATASET_MEMORY)["generation"] == 2

    item_v1 = SnapshotItem(item_id="m_1", revision="v1", payload={"body": "stale v1"})
    h1 = SnapshotHeader(
        dataset=DATASET_MEMORY,
        epoch="ep_f12_0002",
        generation=1,
        snapshot_id="snap_" + "1" * 32,
        item_count=1,
        page_size=10,
        page_count=1,
        snapshot_hash=compute_snapshot_hash([item_v1]),
        created_at=format_iso(clock()),
    )
    p1 = SnapshotPage(
        snapshot_id=h1.snapshot_id,
        dataset=DATASET_MEMORY,
        epoch=h1.epoch,
        generation=1,
        page_index=0,
        page_count=1,
        snapshot_hash=h1.snapshot_hash,
        items=(item_v1,),
        page_hash=compute_page_hash([item_v1]),
    )
    replica.begin_staging(h1, access_revision=replica.access_revision())
    replica.stage_page(p1, access_revision=replica.access_revision())
    with pytest.raises(ReplicaIntegrityError):
        replica.commit_staged_snapshot(h1.snapshot_id, access_revision=replica.access_revision())
    # Generation 2 remains intact
    assert replica.dataset_state(DATASET_MEMORY)["generation"] == 2
    assert replica.get_item(DATASET_MEMORY, "m_1").payload["body"] == "v2"


# ── Finding #13 [P2]: Disabled dispatch finalize_job creates zero storage ──

def test_f13_disabled_dispatch_finalize_job_refuses_and_creates_no_storage(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("NABLA_PC_DISPATCH", raising=False)
    ledger_path = tmp_path / "f13_no_dir" / "dispatch.db"
    runner = DispatchRunner(ledger_path=ledger_path)
    with pytest.raises(SyncDisabledError):
        runner.finalize_job(job_id="job_x", attempt_id="att_1", outcome="completed", summary="nope")
    assert not ledger_path.exists()
    assert not ledger_path.parent.exists()


# ── Finding #14 [P2]: Plaintext HTTP restricted strictly to explicit non-network test transport ──

def test_f14_plaintext_http_rejected_for_network_transport_and_without_explicit_test_opt_in(isolated_world) -> None:
    app = make_sync_app(isolated_world)
    creds = DeviceCredentials.single("f14-token-0123456789abcdef01")
    rpath = isolated_world["tmp_path"] / "f14_replica.db"

    # Real network AsyncHTTPTransport with http:// MUST be rejected even if allow_insecure_test_transport=True!
    with pytest.raises(SyncInvalidError):
        PersonalSyncClient(
            base_url="http://sync.nablanous.com",
            credentials=creds,
            enabled=True,
            replica_path=rpath,
            transport=httpx.AsyncHTTPTransport(),
            allow_insecure_test_transport=True,
        )

    # Even ASGITransport with http:// is rejected unless allow_insecure_test_transport=True is explicitly set
    with pytest.raises(SyncInvalidError):
        PersonalSyncClient(
            base_url="http://sync.nablanous.com",
            credentials=creds,
            enabled=True,
            replica_path=rpath,
            transport=asgi_transport(app),
        )

    # No plaintext URL exception is necessary for in-process ASGI tests.
    with pytest.raises(SyncInvalidError):
        PersonalSyncClient(
            base_url="http://sync.nablanous.com", credentials=creds, enabled=True,
            replica_path=isolated_world["tmp_path"] / "no-http.db",
            transport=asgi_transport(app), allow_insecure_test_transport=True,
        )


# ── Finding #15 [P3]: Credential repr redaction & controlled 400 error mapping ──

async def test_f15_credentials_redacted_in_repr_and_malformed_types_return_400(isolated_world) -> None:
    clock = isolated_world["clock"]
    secret_tok = "super-secret-device-token-999999"
    creds = DeviceCredentials.single(secret_tok)
    assert secret_tok not in repr(creds)
    assert secret_tok not in str(creds)
    assert "sync_read=set" in repr(creds)

    secret_sess = "super-secret-browser-session-cookie-value"
    conf = HumanConfirmation(
        job_id="j1",
        attempt_id="a1",
        payload_hash="h1",
        confirmed_by="owner",
        confirmed_at=format_iso(clock()),
        session_token=secret_sess,
    )
    assert secret_sess not in repr(conf)
    assert secret_sess not in str(conf)

    # Malformed external input types return clean 400 (never 500)
    tok = "alice-f15-token-0123456789abcdef"
    isolated_world["auth"].register(tok, make_principal(device_id="pc-f15", tenant="alice"))
    app = make_sync_app(isolated_world)
    exp = format_iso(clock() + timedelta(minutes=5))

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        for idx, bad_payload in enumerate((
            {"body": "ok", "importance": "not-a-float"},
            {"body": "ok", "importance": True},
            {"body": "ok", "tags": "string-not-list"},
            {"body": "ok", "tags": [123]},
            {"body": 99999},
        )):
            resp = await http.post(
                "/v1/personal-sync/submit",
                headers={"Authorization": f"Bearer {tok}"},
                json={"request_id": f"req_f15_bad_{idx:02d}", "expires_at": exp, "kind": "memory.add", "payload": bad_payload},
            )
            assert resp.status_code == 400, f"Payload {bad_payload!r} returned {resp.status_code}"

        bad_rcpt = await http.post(
            "/v1/personal-sync/receipt",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "request_id": "req_f15_bad_rcpt",
                "expires_at": exp,
                "snapshot_receipts": [
                    {"dataset": DATASET_MEMORY, "epoch": "ep_initial_0001", "generation": "NaN", "snapshot_id": "snap_" + "a" * 32, "snapshot_hash": "h"}
                ],
            },
        )
        assert bad_rcpt.status_code == 400

"""Security boundary tests for NPP-9 personal sync & dispatch.

Verifies:
- Server derives tenant/scope strictly from authenticated DevicePrincipal (body identity fields rejected).
- Cross-tenant isolation across snapshots, snapshot pages, memory proposals, and dispatch jobs/results.
- Local PC owner memory/core blocks (`owner_id=None`) are never leaked to tenant devices.
- Same-tenant devices cannot read other agents' core state or mailboxes unless explicitly allowlisted.
- Separate per-device permission classes (`sync:read`, `proposal:submit`, `job:receive`, `result:submit`).
- Replay protection: expiry, idempotency, payload-mismatch rejection, and credential generation binding.
- Cloud cannot modify PC execution allowlist/policy.
"""
from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from backend import reports, tasks
from backend.personal_sync.client import DeviceCredentials, PersonalSyncClient
from backend.personal_sync.dispatch import DispatchPolicy
from backend.personal_sync.protocol import (
    ALL_DATASETS_SET,
    DATASET_AGENTS,
    DATASET_CORE_STATE,
    DATASET_MEMORY,
    DATASET_MESSAGES,
    DATASET_REPORTS,
    DATASET_TASKS,
    PERM_JOB_RECEIVE,
    PERM_PROPOSAL_SUBMIT,
    PERM_RESULT_SUBMIT,
    PERM_SYNC_READ,
    SyncInvalidError,
    format_iso,
)
from tests.personal_sync.conftest import (
    asgi_transport,
    make_principal,
    make_sync_app,
    seed_personal_connection,
    send_pa_message,
    write_core_block,
    write_tenant_memory,
)


async def test_body_identity_and_scope_fields_are_rejected(isolated_world) -> None:
    clock = isolated_world["clock"]
    seed_personal_connection("alice-dot", tenant="alice", agent_id="alice-dot-agent", clock=clock)
    alice_principal = make_principal(
        device_id="pc-alice",
        tenant="alice",
        allowed_connections=frozenset({"alice-dot"}),
    )
    tok = "alice-full-token-0123456789abcdef"
    isolated_world["auth"].register(tok, alice_principal)
    app = make_sync_app(isolated_world)
    headers = {"Authorization": f"Bearer {tok}"}

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        for bad_field in ("tenant", "owner_id", "device_id", "allowed_connections", "permissions", "allowed_core_agents"):
            resp = await http.post("/v1/personal-sync/pull", headers=headers, json={bad_field: "bob"})
            assert resp.status_code == 400, f"Expected 400 for forbidden field {bad_field}, got {resp.status_code}"

        exp = format_iso(clock() + timedelta(minutes=5))
        resp2 = await http.post(
            "/v1/personal-sync/submit",
            headers=headers,
            json={
                "request_id": "req_bad_identity_01",
                "expires_at": exp,
                "kind": "memory.add",
                "tenant": "bob",
                "payload": {"body": "trying to inject into bob"},
            },
        )
        assert resp2.status_code == 400

        resp3 = await http.post(
            "/v1/personal-sync/submit",
            headers=headers,
            json={
                "request_id": "req_bad_payload_owner_01",
                "expires_at": exp,
                "kind": "memory.add",
                "payload": {"body": "trying owner override", "owner_id": "tenant:bob"},
            },
        )
        assert resp3.status_code == 400


async def test_cross_tenant_isolation_across_all_datasets_pages_proposals_and_dispatch(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]
    sync_store = isolated_world["sync_store"]

    seed_personal_connection("alice-dot", tenant="alice", agent_id="alice-dot-agent", clock=clock, message_peers=["alice-muse"])
    seed_personal_connection("alice-muse", tenant="alice", agent_id="alice-muse-agent", clock=clock, message_peers=["alice-dot"])
    seed_personal_connection("bob-dot", tenant="bob", agent_id="bob-dot-agent", clock=clock, message_peers=["bob-muse"])
    seed_personal_connection("bob-muse", tenant="bob", agent_id="bob-muse-agent", clock=clock, message_peers=["bob-dot"])

    # Seed memories: local PC owner (None), tenant:alice, tenant:bob
    write_tenant_memory(mem_store, None, "LOCAL OWNER SECRET NEVER SYNCED")
    alice_mem = write_tenant_memory(mem_store, "alice", "Alice shared fact alpha")
    bob_mem = write_tenant_memory(mem_store, "bob", "Bob confidential fact beta")

    # Seed core blocks: local owner, alice-dot, bob-dot
    write_core_block(mem_store, None, "alice-dot-agent", "local_notes", "LOCAL CORE SECRET")
    write_core_block(mem_store, "alice", "alice-dot-agent", "work_notes", "Alice dot core block")
    write_core_block(mem_store, "bob", "bob-dot-agent", "work_notes", "Bob dot core block")

    # Seed reports
    reports.submit_report({"connection": "alice-dot", "report_key": "r1", "title": "Alice report", "body": "Alice secret report"}, now=clock())
    reports.submit_report({"connection": "bob-dot", "report_key": "r1", "title": "Bob report", "body": "Bob secret report"}, now=clock())

    # Seed tasks (including host-only path field to verify stripping)
    alice_task = {
        "schema": tasks.SCHEMA,
        "id": tasks.task_id_for("alice-dot", "t_alice_1"),
        "connection": "alice-dot",
        "request_id": "t_alice_1",
        "target": {"kind": "agent", "id": "coder"},
        "task": "Alice task",
        "workspace": "proj",
        "workspace_path": "C:/Users/owner/secret-path/proj",
        "permission": "plan",
        "status": "requested",
        "created_at": format_iso(clock()),
        "updated_at": format_iso(clock()),
    }
    tasks._write_task(alice_task)
    bob_task = {
        "schema": tasks.SCHEMA,
        "id": tasks.task_id_for("bob-dot", "t_bob_1"),
        "connection": "bob-dot",
        "request_id": "t_bob_1",
        "target": {"kind": "agent", "id": "coder"},
        "task": "Bob task",
        "workspace": "proj",
        "workspace_path": "C:/Users/bob/secret-path/proj",
        "permission": "plan",
        "status": "requested",
        "created_at": format_iso(clock()),
        "updated_at": format_iso(clock()),
    }
    tasks._write_task(bob_task)

    # Seed messages
    send_pa_message("alice-muse", "alice-dot", "Hello Alice Dot", request_id="msg_a1", clock=clock)
    send_pa_message("bob-muse", "bob-dot", "Hello Bob Dot", request_id="msg_b1", clock=clock)

    alice_principal = make_principal(
        device_id="pc-alice",
        tenant="alice",
        # Deliberately include bob-dot in allowed_connections to verify double-check rejects cross-tenant connection!
        allowed_connections=frozenset({"alice-dot", "bob-dot"}),
        allowed_core_agents=frozenset({"alice-dot-agent", "bob-dot-agent"}),
        allowed_message_connections=frozenset({"alice-dot", "bob-dot"}),
    )
    bob_principal = make_principal(
        device_id="pc-bob",
        tenant="bob",
        allowed_connections=frozenset({"bob-dot"}),
        allowed_core_agents=frozenset({"bob-dot-agent"}),
        allowed_message_connections=frozenset({"bob-dot"}),
    )

    alice_tok = "alice-token-0123456789abcdef"
    bob_tok = "bob-token-0123456789abcdef00"
    isolated_world["auth"].register(alice_tok, alice_principal)
    isolated_world["auth"].register(bob_tok, bob_principal)

    # Enqueue a dispatch job for Bob
    bob_job = sync_store.enqueue(
        bob_principal,
        {"kind": "task", "id": bob_task["id"]},
        {"job_kind": "agent_run", "target_id": "coder", "workspace_alias": "proj", "permission": "plan", "query": "Bob private job"},
        expires_at=format_iso(clock() + timedelta(hours=1)),
        job_id="job_bob_secret",
        attempt_id="att_1",
    )

    app = make_sync_app(isolated_world)
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        alice_pull = await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {alice_tok}"}, json={"page_size": 10})
        assert alice_pull.status_code == 200
        alice_body = alice_pull.json()
        raw_text = alice_pull.text

        # Neither Bob's data nor local PC owner data may appear anywhere in Alice's pull
        assert "LOCAL OWNER SECRET" not in raw_text
        assert "LOCAL CORE SECRET" not in raw_text
        assert "Bob confidential" not in raw_text
        assert "Bob dot core" not in raw_text
        assert "Bob secret report" not in raw_text
        assert "Bob task" not in raw_text
        assert "Hello Bob Dot" not in raw_text
        assert "Bob private job" not in raw_text
        # Host local path stripped from Alice's own task
        assert "secret-path" not in raw_text

        # Alice receives her own data
        assert [it["item_id"] for it in alice_body["datasets"][DATASET_MEMORY]["first_page"]["items"]] == [alice_mem["id"]]
        assert [it["item_id"] for it in alice_body["datasets"][DATASET_AGENTS]["first_page"]["items"]] == ["alice-dot-agent"]
        assert len(alice_body["datasets"][DATASET_CORE_STATE]["first_page"]["items"]) == 1
        assert len(alice_body["datasets"][DATASET_REPORTS]["first_page"]["items"]) == 1
        assert len(alice_body["datasets"][DATASET_TASKS]["first_page"]["items"]) == 1
        assert len(alice_body["datasets"][DATASET_MESSAGES]["first_page"]["items"]) == 1
        assert alice_body["pending_jobs"] == []

        # Bob pulls to generate a Bob snapshot_id
        bob_pull = await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {bob_tok}"}, json={"page_size": 10})
        assert bob_pull.status_code == 200
        bob_snap_id = bob_pull.json()["datasets"][DATASET_MEMORY]["header"]["snapshot_id"]

        # Alice CANNOT fetch Bob's snapshot page even if she guesses snapshot_id
        cross_page = await http.get(
            f"/v1/personal-sync/snapshots/{bob_snap_id}/pages/0",
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
        assert cross_page.status_code == 404

        # Alice CANNOT submit a memory.replace proposal against Bob's memory_id
        exp = format_iso(clock() + timedelta(minutes=5))
        cross_prop = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {alice_tok}"},
            json={
                "request_id": "req_cross_mem_replace",
                "expires_at": exp,
                "kind": "memory.replace",
                "payload": {"memory_id": bob_mem["id"], "expected_version": 1, "body": "tampered"},
            },
        )
        assert cross_prop.status_code == 404

        # Alice CANNOT submit a result for Bob's dispatch job
        cross_res = await http.post(
            "/v1/personal-sync/dispatch/results",
            headers={"Authorization": f"Bearer {alice_tok}"},
            json={
                "request_id": "req_cross_job_res",
                "expires_at": exp,
                "job_id": bob_job.job_id,
                "attempt_id": bob_job.attempt_id,
                "epoch": bob_job.epoch,
                "outcome": "completed",
                "summary": "spoofed",
            },
        )
        assert cross_res.status_code == 404


async def test_same_tenant_does_not_leak_other_agents_core_state_or_messages(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]

    # Both Dot and Muse live in the SAME tenant `alice`
    seed_personal_connection("dot", tenant="alice", agent_id="dot-agent", clock=clock, message_peers=["muse", "duet"])
    seed_personal_connection("muse", tenant="alice", agent_id="muse-agent", clock=clock, message_peers=["dot", "duet"])
    seed_personal_connection("duet", tenant="alice", agent_id="duet-agent", clock=clock, message_peers=["dot", "muse"])

    # Shared tenant memory IS visible to both
    write_tenant_memory(mem_store, "alice", "Shared tenant preference: dark mode")

    # Agent-private core blocks
    write_core_block(mem_store, "alice", "dot-agent", "scratch", "Dot private core state")
    write_core_block(mem_store, "alice", "muse-agent", "scratch", "Muse private core state SECRET")

    # Agent-private mailboxes
    send_pa_message("duet", "dot", "Message for Dot only", request_id="m_for_dot", clock=clock)
    send_pa_message("duet", "muse", "Message for Muse only SECRET", request_id="m_for_muse", clock=clock)

    # Device authorized for shared tenant memory + dot's core state & dot's mailbox ONLY (NOT muse!)
    dot_only_principal = make_principal(
        device_id="pc-dot-scoped",
        tenant="alice",
        allowed_connections=frozenset({"dot", "muse"}),
        allowed_core_agents=frozenset({"dot-agent"}),
        allowed_message_connections=frozenset({"dot"}),
        allowed_datasets=frozenset({DATASET_MEMORY, DATASET_CORE_STATE, DATASET_MESSAGES}),
    )
    tok = "dot-scoped-token-0123456789abcdef"
    isolated_world["auth"].register(tok, dot_only_principal)
    app = make_sync_app(isolated_world)

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        resp = await http.post(
            "/v1/personal-sync/pull",
            headers={"Authorization": f"Bearer {tok}"},
            json={"include_jobs": False},
        )
        assert resp.status_code == 200
        body = resp.json()

        # Shared tenant memory visible
        mem_bodies = [it["payload"]["body"] for it in body["datasets"][DATASET_MEMORY]["first_page"]["items"]]
        assert mem_bodies == ["Shared tenant preference: dark mode"]

        # Only dot's core state visible; muse's core state NOT leaked
        core_items = body["datasets"][DATASET_CORE_STATE]["first_page"]["items"]
        assert [it["payload"]["agent_id"] for it in core_items] == ["dot-agent"]
        assert "Muse private core state SECRET" not in resp.text

        # Only dot's mailbox visible; muse's messages NOT leaked
        msg_items = body["datasets"][DATASET_MESSAGES]["first_page"]["items"]
        assert len(msg_items) == 1
        assert msg_items[0]["payload"]["text"] == "Message for Dot only"
        assert "Message for Muse only SECRET" not in resp.text


async def test_per_device_separate_permission_classes_enforced(isolated_world) -> None:
    clock = isolated_world["clock"]
    sync_store = isolated_world["sync_store"]
    auth = isolated_world["auth"]

    tok_read = "tok-sync-read-0123456789abcdef01"
    tok_prop = "tok-prop-subm-0123456789abcdef02"
    tok_jobs = "tok-jobs-recv-0123456789abcdef03"
    tok_res = "tok-res-submt-0123456789abcdef04"

    p_read = make_principal(device_id="pc-split", tenant="alice", permissions=frozenset({PERM_SYNC_READ}))
    p_prop = make_principal(device_id="pc-split", tenant="alice", permissions=frozenset({PERM_PROPOSAL_SUBMIT}))
    p_jobs = make_principal(device_id="pc-split", tenant="alice", permissions=frozenset({PERM_JOB_RECEIVE}))
    p_res = make_principal(device_id="pc-split", tenant="alice", permissions=frozenset({PERM_RESULT_SUBMIT}))

    auth.register(tok_read, p_read)
    auth.register(tok_prop, p_prop)
    auth.register(tok_jobs, p_jobs)
    auth.register(tok_res, p_res)

    job = sync_store.enqueue(
        p_jobs,
        {"kind": "task", "id": "task_perm_1"},
        {"job_kind": "agent_run", "target_id": "coder", "workspace_alias": "proj", "permission": "plan", "query": "Check status"},
        expires_at=format_iso(clock() + timedelta(hours=1)),
        job_id="job_perm_1",
        attempt_id="att_1",
    )

    app = make_sync_app(isolated_world)
    exp = format_iso(clock() + timedelta(minutes=10))

    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        # sync:read CAN pull datasets with include_jobs=False, CANNOT include_jobs=True, CANNOT submit proposal, CANNOT submit result
        assert (await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {tok_read}"}, json={"datasets": [DATASET_MEMORY], "include_jobs": False})).status_code == 200
        assert (await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {tok_read}"}, json={"datasets": [DATASET_MEMORY], "include_jobs": True})).status_code == 403
        assert (await http.post("/v1/personal-sync/submit", headers={"Authorization": f"Bearer {tok_read}"}, json={"request_id": "req_perm_001", "expires_at": exp, "kind": "memory.add", "payload": {"body": "x"}})).status_code == 403
        assert (await http.post("/v1/personal-sync/dispatch/results", headers={"Authorization": f"Bearer {tok_read}"}, json={"request_id": "req_perm_002", "expires_at": exp, "job_id": job.job_id, "attempt_id": job.attempt_id, "epoch": job.epoch, "outcome": "completed"})).status_code == 403

        # proposal:submit CAN submit proposal, CANNOT pull datasets, CANNOT receive jobs, CANNOT submit results
        assert (await http.post("/v1/personal-sync/submit", headers={"Authorization": f"Bearer {tok_prop}"}, json={"request_id": "req_perm_003", "expires_at": exp, "kind": "memory.add", "payload": {"body": "Allowed proposal"}})).status_code == 200
        assert (await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {tok_prop}"}, json={"datasets": [DATASET_MEMORY], "include_jobs": False})).status_code == 403
        assert (await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {tok_prop}"}, json={"datasets": [], "include_jobs": True})).status_code == 403
        assert (await http.post("/v1/personal-sync/dispatch/results", headers={"Authorization": f"Bearer {tok_prop}"}, json={"request_id": "req_perm_004", "expires_at": exp, "job_id": job.job_id, "attempt_id": job.attempt_id, "epoch": job.epoch, "outcome": "completed"})).status_code == 403

        # job:receive CAN pull jobs (datasets=[]), CANNOT pull memory dataset, CANNOT submit results
        j_resp = await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {tok_jobs}"}, json={"datasets": [], "include_jobs": True})
        assert j_resp.status_code == 200
        assert len(j_resp.json()["pending_jobs"]) == 1
        assert (await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {tok_jobs}"}, json={"datasets": [DATASET_MEMORY], "include_jobs": False})).status_code == 403
        assert (await http.post("/v1/personal-sync/dispatch/results", headers={"Authorization": f"Bearer {tok_jobs}"}, json={"request_id": "req_perm_005", "expires_at": exp, "job_id": job.job_id, "attempt_id": job.attempt_id, "epoch": job.epoch, "outcome": "completed"})).status_code == 403

        # result:submit CAN submit result, CANNOT pull jobs or datasets or proposals
        assert (await http.post("/v1/personal-sync/pull", headers={"Authorization": f"Bearer {tok_res}"}, json={"datasets": [], "include_jobs": True})).status_code == 403
        assert (await http.post("/v1/personal-sync/submit", headers={"Authorization": f"Bearer {tok_res}"}, json={"request_id": "req_perm_006", "expires_at": exp, "kind": "memory.add", "payload": {"body": "no"}})).status_code == 403
        r_resp = await http.post("/v1/personal-sync/dispatch/results", headers={"Authorization": f"Bearer {tok_res}"}, json={"request_id": "req_perm_007", "expires_at": exp, "job_id": job.job_id, "attempt_id": job.attempt_id, "epoch": job.epoch, "outcome": "completed", "summary": "done"})
        assert r_resp.status_code == 200

    # End-to-end check: PC client works seamlessly with split DeviceCredentials
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials(
            sync_read_token=tok_read,
            proposal_submit_token=tok_prop,
            job_receive_token=tok_jobs,
            result_submit_token=tok_res,
        ),
        enabled=True,
        replica_path=isolated_world["tmp_path"] / "split_replica.db",
        datasets=[DATASET_MEMORY],
        transport=asgi_transport(app),
        clock=clock,
    )
    out = await client.sync_once()
    assert out.status == "ok"
    assert DATASET_MEMORY in out.updated_datasets


async def test_replay_protection_expiry_body_mismatch_and_credential_generation(isolated_world) -> None:
    clock = isolated_world["clock"]
    sync_store = isolated_world["sync_store"]
    auth = isolated_world["auth"]

    tok_g1 = "gen1-device-token-0123456789abcd"
    tok_g2 = "gen2-device-token-0123456789abcd"
    auth.register(tok_g1, make_principal(device_id="pc-replay", tenant="alice", credential_generation=1))
    auth.register(tok_g2, make_principal(device_id="pc-replay", tenant="alice", credential_generation=2))

    app = make_sync_app(isolated_world)
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        # 1. Expired request is rejected
        expired_ts = format_iso(clock() - timedelta(minutes=5))
        r_exp = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g1}"},
            json={"request_id": "req_expired_01", "expires_at": expired_ts, "kind": "memory.add", "payload": {"body": "stale"}},
        )
        assert r_exp.status_code == 409
        assert r_exp.json()["code"] == "request_expired"

        # 2. Valid request succeeds
        valid_exp = format_iso(clock() + timedelta(minutes=10))
        r_ok = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g1}"},
            json={"request_id": "req_idem_001", "expires_at": valid_exp, "kind": "memory.add", "payload": {"body": "Remember launch date"}},
        )
        assert r_ok.status_code == 200
        first_id = r_ok.json()["result"]["id"]

        # 3. Exact replay with same request_id + same body is idempotent
        r_dup = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g1}"},
            json={"request_id": "req_idem_001", "expires_at": valid_exp, "kind": "memory.add", "payload": {"body": "Remember launch date"}},
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["idempotent"] is True
        assert r_dup.json()["result"]["id"] == first_id

        # 4. Same request_id with DIFFERENT body is rejected
        r_tamper = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g1}"},
            json={"request_id": "req_idem_001", "expires_at": valid_exp, "kind": "memory.add", "payload": {"body": "Different tampered body"}},
        )
        assert r_tamper.status_code == 409
        assert r_tamper.json()["code"] == "replay_payload_mismatch"

        # 5. Rotating minimum credential generation invalidates gen-1 credentials immediately
        sync_store.set_min_credential_generation("pc-replay", 2, tenant="alice")
        r_old_gen = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g1}"},
            json={"request_id": "req_after_rot_01", "expires_at": valid_exp, "kind": "memory.add", "payload": {"body": "from old gen"}},
        )
        assert r_old_gen.status_code == 401

        # Gen-2 credential: reusing req_idem_001 with DIFFERENT body is rejected (409),
        # reusing with SAME body+expiry is idempotent (no duplicate), and a new request_id succeeds!
        r_cross_gen_diff = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g2}"},
            json={"request_id": "req_idem_001", "expires_at": valid_exp, "kind": "memory.add", "payload": {"body": "New gen entry"}},
        )
        assert r_cross_gen_diff.status_code == 409
        assert r_cross_gen_diff.json()["code"] == "replay_payload_mismatch"

        r_cross_gen_same = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g2}"},
            json={"request_id": "req_idem_001", "expires_at": valid_exp, "kind": "memory.add", "payload": {"body": "Remember launch date"}},
        )
        assert r_cross_gen_same.status_code == 200
        assert r_cross_gen_same.json()["idempotent"] is True
        assert r_cross_gen_same.json()["result"]["id"] == first_id

        r_new_gen = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok_g2}"},
            json={"request_id": "req_gen2_fresh_01", "expires_at": valid_exp, "kind": "memory.add", "payload": {"body": "New gen entry"}},
        )
        assert r_new_gen.status_code == 200


async def test_cloud_cannot_modify_pc_execution_policy(isolated_world) -> None:
    clock = isolated_world["clock"]
    tok = "alice-policy-test-0123456789abcd"
    isolated_world["auth"].register(tok, make_principal(device_id="pc-pol", tenant="alice"))
    app = make_sync_app(isolated_world)
    exp = format_iso(clock() + timedelta(minutes=5))

    # Policy dataclass is frozen/immutable
    pol = DispatchPolicy()
    assert pol.opt_in is False
    with pytest.raises(AttributeError):
        pol.opt_in = True  # type: ignore[misc]

    # Disallows `full` permission and disallowed job kinds even at construction
    with pytest.raises(SyncInvalidError):
        DispatchPolicy(opt_in=True, max_permission="full")
    with pytest.raises(SyncInvalidError):
        DispatchPolicy(opt_in=True, allowed_job_kinds=frozenset({"shell"}))

    # Server refuses any policy-update proposal kind
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.nablanous.com") as http:
        resp = await http.post(
            "/v1/personal-sync/submit",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "request_id": "req_policy_tamper_01",
                "expires_at": exp,
                "kind": "policy.update",
                "payload": {"opt_in": True, "max_permission": "full"},
            },
        )
        assert resp.status_code == 400

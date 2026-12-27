"""Sync correctness tests for NPP-9 personal sync.

Verifies:
- Initial snapshot, no-change pull, update, delete, multi-page snapshots.
- Atomic replica swap only after full page set + integrity verification.
- Interrupted / corrupted snapshot download preserves prior committed replica.
- Stale memory version conflict is explicit (409) and never auto-overwrites.
- Duplicate proposal is idempotent across retries (including post-commit network drop).
- Offline staleness window (24h default).
- Epoch rotation forces full resync and expires old-epoch jobs.
- Device revocation blocks further access and removes local replica file.
- Polling loop & immediate reconnect wakeup.
"""
from __future__ import annotations

import asyncio
import json
from datetime import timedelta

import httpx
import pytest

from backend.memory.models import Caller
from backend.personal_sync.client import DeviceCredentials, PersonalSyncClient
from backend.personal_sync.dispatch import DispatchPolicy, DispatchRunner
from backend.personal_sync.protocol import (
    DATASET_MEMORY,
    DeviceRevokedError,
    PROPOSAL_MEMORY_ADD,
    PROPOSAL_MEMORY_REPLACE,
    format_iso,
)
from backend.personal_sync.replica import ReplicaStore
from tests.personal_sync.conftest import (
    asgi_transport,
    make_principal,
    make_sync_app,
    write_tenant_memory,
)


class _FaultInjectingTransport(httpx.AsyncBaseTransport):
    """Wraps an ASGI transport to inject page drop, corruption, or post-commit drop faults."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.fail_on_page_index: int | None = None
        self.corrupt_page_index: int | None = None
        self.drop_after_submit_once: bool = False
        self.offline: bool = False
        self.request_log: list[tuple[str, str]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.request_log.append((request.method, request.url.path))
        if self.offline:
            raise httpx.ConnectError("Simulated network outage", request=request)

        if self.fail_on_page_index is not None and request.url.path.endswith(f"/pages/{self.fail_on_page_index}"):
            raise httpx.ReadError("Simulated mid-snapshot disconnect", request=request)

        resp = await self.inner.handle_async_request(request)

        if self.corrupt_page_index is not None and request.url.path.endswith(f"/pages/{self.corrupt_page_index}"):
            data = json.loads(resp.content.decode("utf-8"))
            if data.get("items"):
                data["items"][0]["payload"]["body"] = "CORRUPTED IN TRANSIT"
            return httpx.Response(200, json=data, request=request)

        if self.drop_after_submit_once and request.url.path == "/v1/personal-sync/submit":
            self.drop_after_submit_once = False
            raise httpx.ReadTimeout("Dropped response after server committed", request=request)

        return resp


async def test_initial_no_change_update_delete_and_multipage_sync(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]
    sync_store = isolated_world["sync_store"]

    tok = "alice-sync-correct-0123456789abc"
    isolated_world["auth"].register(tok, make_principal(device_id="pc-sync-1", tenant="alice"))
    app = make_sync_app(isolated_world)

    # Seed 7 memory entries so page_size=2 requires 4 pages!
    created = [write_tenant_memory(mem_store, "alice", f"Fact number {i}") for i in range(7)]

    replica = ReplicaStore(isolated_world["tmp_path"] / "pc_replica.db", clock=clock)
    transport = _FaultInjectingTransport(asgi_transport(app))
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok),
        enabled=True,
        replica=replica,
        datasets=[DATASET_MEMORY],
        page_size=2,
        include_jobs=False,
        transport=transport,
        clock=clock,
    )

    # 1. Initial multi-page snapshot
    out1 = await client.sync_once()
    assert out1.status == "ok"
    assert out1.updated_datasets == [DATASET_MEMORY]
    assert len(replica.list_items(DATASET_MEMORY)) == 7
    assert replica.dataset_state(DATASET_MEMORY)["generation"] == 1
    # 메타데이터만 포함한 pull 이후 page 0부터 모두 별도 요청한다.
    page_fetches = [path for method, path in transport.request_log if method == "GET" and "/pages/" in path]
    assert len(page_fetches) == 4
    # Verify server recorded the snapshot receipt
    receipt = sync_store.get_snapshot_receipt("alice", "pc-sync-1", DATASET_MEMORY)
    assert receipt is not None and receipt["generation"] == 1

    # 2. No-change pull transfers zero pages and keeps generation 1
    transport.request_log.clear()
    out2 = await client.sync_once()
    assert out2.status == "ok"
    assert out2.updated_datasets == []
    assert out2.unchanged_datasets == [DATASET_MEMORY]
    assert not any("/pages/" in path for _, path in transport.request_log)
    assert replica.dataset_state(DATASET_MEMORY)["generation"] == 1

    # 3. Update one memory entry on AWS -> generation increments to 2 and replica updates
    from backend.memory.models import WriteRequest

    caller = Caller(kind="human", owner_id="tenant:alice")
    mem_store.write(
        caller,
        WriteRequest(
            scope="personal",
            operation="replace",
            memory_id=created[0]["id"],
            expected_version=1,
            body="Fact number 0 UPDATED",
        ),
    )
    out3 = await client.sync_once()
    assert out3.status == "ok"
    assert out3.updated_datasets == [DATASET_MEMORY]
    assert replica.dataset_state(DATASET_MEMORY)["generation"] == 2
    assert replica.get_item(DATASET_MEMORY, created[0]["id"]).payload["body"] == "Fact number 0 UPDATED"

    # 4. Delete two entries on AWS -> generation increments to 3 and deleted items vanish atomically
    mem_store.forget(caller, created[1]["id"])
    mem_store.forget(caller, created[2]["id"])
    out4 = await client.sync_once()
    assert out4.status == "ok"
    assert replica.dataset_state(DATASET_MEMORY)["generation"] == 3
    assert len(replica.list_items(DATASET_MEMORY)) == 5
    assert replica.get_item(DATASET_MEMORY, created[1]["id"]) is None
    assert replica.get_item(DATASET_MEMORY, created[2]["id"]) is None


async def test_interrupted_and_corrupted_snapshots_preserve_prior_replica(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]

    tok = "alice-atomic-test-0123456789abcd"
    isolated_world["auth"].register(tok, make_principal(device_id="pc-atomic", tenant="alice"))
    app = make_sync_app(isolated_world)

    entries = [write_tenant_memory(mem_store, "alice", f"Initial v1 item {i}") for i in range(5)]

    replica = ReplicaStore(isolated_world["tmp_path"] / "atomic_replica.db", clock=clock)
    faulty = _FaultInjectingTransport(asgi_transport(app))
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok),
        enabled=True,
        replica=replica,
        datasets=[DATASET_MEMORY],
        page_size=2,
        include_jobs=False,
        transport=faulty,
        clock=clock,
    )

    # Commit clean initial replica (generation 1, 5 items)
    assert (await client.sync_once()).status == "ok"
    before_ids = [it.item_id for it in replica.list_items(DATASET_MEMORY)]
    assert len(before_ids) == 5

    # Add a 6th item on AWS so a new 3-page snapshot (gen 2) is produced
    extra = write_tenant_memory(mem_store, "alice", "New v2 item 5")

    # Fault 1: Mid-download disconnect on page 1 -> prior replica MUST stay untouched at gen 1!
    faulty.fail_on_page_index = 1
    out_interrupted = await client.sync_once()
    assert out_interrupted.status == "partial"
    assert DATASET_MEMORY in out_interrupted.failed_datasets
    assert replica.dataset_state(DATASET_MEMORY)["generation"] == 1
    assert [it.item_id for it in replica.list_items(DATASET_MEMORY)] == before_ids
    assert replica.get_item(DATASET_MEMORY, extra["id"]) is None

    # Fault 2: Corrupted page 2 content (hash mismatch) -> prior replica MUST STILL stay untouched!
    faulty.fail_on_page_index = None
    faulty.corrupt_page_index = 2
    out_corrupt = await client.sync_once()
    assert out_corrupt.status == "partial"
    assert DATASET_MEMORY in out_corrupt.failed_datasets
    assert replica.dataset_state(DATASET_MEMORY)["generation"] == 1
    assert [it.item_id for it in replica.list_items(DATASET_MEMORY)] == before_ids

    # Recovery: Once transport is healthy, full snapshot commits atomically
    faulty.corrupt_page_index = None
    out_recovered = await client.sync_once()
    assert out_recovered.status == "ok"
    assert len(replica.list_items(DATASET_MEMORY)) == 6
    assert replica.get_item(DATASET_MEMORY, extra["id"]) is not None


async def test_outbox_idempotency_stale_version_conflict_and_24h_staleness(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]

    tok = "alice-outbox-test-0123456789abcd"
    isolated_world["auth"].register(tok, make_principal(device_id="pc-outbox", tenant="alice"))
    app = make_sync_app(isolated_world)

    base_entry = write_tenant_memory(mem_store, "alice", "Original preference")

    replica = ReplicaStore(isolated_world["tmp_path"] / "outbox_replica.db", clock=clock)
    faulty = _FaultInjectingTransport(asgi_transport(app))
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok),
        enabled=True,
        replica=replica,
        datasets=[DATASET_MEMORY],
        include_jobs=False,
        transport=faulty,
        clock=clock,
    )
    assert (await client.sync_once()).status == "ok"
    assert replica.is_stale(now=clock()) is False

    # Simulate offline for 25 hours -> replica remains readable but is marked stale
    clock.advance(hours=25)
    assert replica.is_stale(now=clock()) is True
    assert replica.get_item(DATASET_MEMORY, base_entry["id"]).payload["body"] == "Original preference"

    # While offline, PC queues a new memory proposal
    add_entry = replica.enqueue_proposal(
        kind=PROPOSAL_MEMORY_ADD,
        payload={"body": "Queued while offline"},
        request_id="prop_offline_idem_01",
    )
    faulty.offline = True
    out_off = await client.sync_once()
    assert out_off.status == "offline"
    assert replica.get_outbox_entry(add_entry["outbox_id"])["status"] == "pending"

    # Reconnect, but drop the HTTP response right AFTER AWS commits the proposal!
    faulty.offline = False
    faulty.drop_after_submit_once = True
    out_drop = await client.sync_once()
    assert add_entry["outbox_id"] in out_drop.outbox_pending
    assert replica.get_outbox_entry(add_entry["outbox_id"])["status"] == "pending"

    # Retry on next sync uses the EXACT SAME request_id -> idempotent, zero duplicate memories
    out_retry = await client.sync_once()
    assert add_entry["outbox_id"] in out_retry.outbox_sent
    sent_rec = replica.get_outbox_entry(add_entry["outbox_id"])
    assert sent_rec["status"] == "sent"
    assert sent_rec["response"]["idempotent"] is True

    # Pull confirms only 2 memories total (original + 1 queued, NOT 2 copies)
    await client.sync_once()
    assert len(replica.list_items(DATASET_MEMORY)) == 2
    assert replica.is_stale(now=clock()) is False

    # Now test stale memory version conflict:
    # AWS advances base_entry from v1 -> v2 independently
    from backend.memory.models import WriteRequest

    mem_store.write(
        Caller(kind="human", owner_id="tenant:alice"),
        WriteRequest(
            scope="personal",
            operation="replace",
            memory_id=base_entry["id"],
            expected_version=1,
            body="AWS canonical v2 text",
        ),
    )

    # PC proposes a replace with stale expected_version=1
    stale_entry = replica.enqueue_proposal(
        kind=PROPOSAL_MEMORY_REPLACE,
        payload={"memory_id": base_entry["id"], "expected_version": 1, "body": "Stale PC overwrite attempt"},
        request_id="prop_stale_conflict_01",
    )
    out_conflict = await client.flush_outbox()
    assert stale_entry["outbox_id"] in out_conflict.outbox_conflicts

    conflict_rec = replica.get_outbox_entry(stale_entry["outbox_id"])
    assert conflict_rec["status"] == "conflict"
    assert conflict_rec["conflict_detail"]["current_version"] == 2
    # Outbox no longer auto-retries conflicted entry
    assert replica.pending_outbox() == []
    # AWS canonical value was NOT overwritten!
    await client.sync_once()
    assert replica.get_item(DATASET_MEMORY, base_entry["id"]).payload["body"] == "AWS canonical v2 text"


async def test_epoch_rotation_forces_full_resync_and_never_replays_old_epoch_jobs(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]
    sync_store = isolated_world["sync_store"]

    tok = "alice-epoch-test-0123456789abcde"
    principal = make_principal(device_id="pc-epoch", tenant="alice")
    isolated_world["auth"].register(tok, principal)
    app = make_sync_app(isolated_world)

    write_tenant_memory(mem_store, "alice", "Epoch 1 data")
    old_job = sync_store.enqueue(
        principal,
        {"kind": "task", "id": "task_ep1"},
        {"job_kind": "agent_run", "target_id": "coder", "workspace_alias": "proj", "permission": "plan", "query": "Old epoch job"},
        expires_at=format_iso(clock() + timedelta(hours=2)),
        job_id="job_old_epoch",
        attempt_id="att_1",
    )

    proj_dir = isolated_world["tmp_path"] / "ws_proj"
    proj_dir.mkdir(parents=True, exist_ok=True)
    replica = ReplicaStore(isolated_world["tmp_path"] / "epoch_replica.db", clock=clock)
    runner = DispatchRunner(
        policy=DispatchPolicy.with_workspace_roots(
            {"proj": proj_dir},
            opt_in=True,
            allowed_job_kinds=frozenset({"agent_run"}),
            allowed_agents=frozenset({"coder"}),
        ),
        enabled=True,
        ledger_path=isolated_world["tmp_path"] / "epoch_dispatch.db",
        replica=replica,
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

    # Sync under epoch 1: receives memory + old_job (awaiting_confirmation)
    out1 = await client.sync_once()
    assert out1.status == "ok"
    assert out1.epoch == "ep_initial_0001"
    assert old_job.job_id in out1.received_jobs
    assert runner._require_ledger().get(old_job.job_id, old_job.attempt_id)["state"] == "awaiting_confirmation"

    # Rotate AWS epoch (simulating AWS restore / epoch bump) without changing memory content
    new_epoch = sync_store.rotate_epoch("ep_restored_0002", now=clock())

    # Sync after epoch change: MUST detect epoch_changed, force full resync, return ZERO old-epoch jobs,
    # and invalidate the unstarted old-epoch job on PC!
    out2 = await client.sync_once()
    assert out2.status == "ok"
    assert out2.epoch == new_epoch
    assert out2.epoch_changed is True
    assert DATASET_MEMORY in out2.updated_datasets
    assert out2.received_jobs == []
    assert replica.current_epoch() == new_epoch
    assert runner._require_ledger().get(old_job.job_id, old_job.attempt_id)["state"] == "expired_epoch"
    assert sync_store.get_job(tenant="alice", device_id="pc-epoch", job_id=old_job.job_id, attempt_id=old_job.attempt_id)["status"] == "expired_epoch"


async def test_revocation_blocks_access_and_removes_local_replica(isolated_world) -> None:
    clock = isolated_world["clock"]
    mem_store = isolated_world["memory_store"]
    sync_store = isolated_world["sync_store"]

    tok = "alice-revoke-test-0123456789abcd"
    isolated_world["auth"].register(tok, make_principal(device_id="pc-revoke", tenant="alice"))
    app = make_sync_app(isolated_world)

    write_tenant_memory(mem_store, "alice", "Sensitive tenant memory")
    replica_path = isolated_world["tmp_path"] / "revoke_replica.db"
    replica = ReplicaStore(replica_path, clock=clock)
    runner = DispatchRunner(
        policy=DispatchPolicy(opt_in=True, allowed_job_kinds=frozenset({"agent_run"}), allowed_agents=frozenset({"coder"})),
        enabled=True,
        ledger_path=isolated_world["tmp_path"] / "revoke_dispatch.db",
        replica=replica,
        clock=clock,
    )
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok),
        enabled=True,
        replica=replica,
        dispatch_runner=runner,
        datasets=[DATASET_MEMORY],
        include_jobs=False,
        transport=asgi_transport(app),
        clock=clock,
    )

    assert (await client.sync_once()).status == "ok"
    assert replica_path.exists()
    assert len(replica.list_items(DATASET_MEMORY)) == 1

    # Owner revokes the PC device on AWS
    sync_store.revoke_device("pc-revoke", "alice", reason="lost laptop", now=clock())

    # Next outbound sync observes 403 device_revoked -> wipes & deletes replica file, blocks dispatch
    out_revoked = await client.sync_once()
    assert out_revoked.status == "revoked"
    assert client.revoked is True
    assert runner.revoked is True
    assert replica.is_revoked() is True
    assert not replica_path.exists()

    # Subsequent reads on replica are blocked
    with pytest.raises(DeviceRevokedError):
        replica.list_items(DATASET_MEMORY)

    # Subsequent sync_once returns revoked immediately without recreating the file
    assert (await client.sync_once()).status == "revoked"
    assert not replica_path.exists()


async def test_poll_loop_wakes_immediately_on_reconnect_signal(isolated_world) -> None:
    clock = isolated_world["clock"]
    tok = "alice-poll-test-0123456789abcdef"
    isolated_world["auth"].register(tok, make_principal(device_id="pc-poll", tenant="alice"))
    app = make_sync_app(isolated_world)

    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single(tok),
        enabled=True,
        replica_path=isolated_world["tmp_path"] / "poll_replica.db",
        datasets=[DATASET_MEMORY],
        include_jobs=False,
        transport=asgi_transport(app),
        clock=clock,
    )

    stop = asyncio.Event()
    reconnect = asyncio.Event()
    cycles = []

    def on_cycle(outcome):
        cycles.append(outcome.status)
        if len(cycles) == 1:
            reconnect.set()
        elif len(cycles) >= 2:
            stop.set()

    await asyncio.wait_for(
        client.poll_loop(stop_event=stop, reconnect_event=reconnect, interval_seconds=60.0, on_cycle=on_cycle),
        timeout=5.0,
    )
    assert cycles == ["ok", "ok"]

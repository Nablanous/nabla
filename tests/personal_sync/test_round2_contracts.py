"""NPP-9 재리뷰: 실제 격리 정본과 SQLite를 대상으로 하는 회귀 시험."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest
import sqlalchemy as sa

from backend import api_auth, reports, tasks
from backend.main import create_app
from backend.personal_sync.client import DeviceCredentials, PersonalSyncClient
from backend.personal_sync.dispatch import (
    AuthStoreSessionVerifier, DispatchLedger, DispatchRunner, HumanConfirmation,
    PlatformSpendGateVerifier, SimulationExecutionPort,
)
from backend.personal_sync.protocol import (
    DATASET_AGENTS, DATASET_MEMORY, DATASET_UPDATES,
    DispatchResultSubmission, SnapshotHeader, SnapshotItem, SnapshotPage,
    PERM_JOB_RECEIVE, PERM_SYNC_READ,
    SyncError, SyncForbiddenError, SyncInvalidError, ReplicaIntegrityError, compute_page_hash,
    compute_snapshot_hash, format_iso,
)
from backend.personal_sync.replica import ReplicaStore
from backend.personal_sync.service import create_sync_app
from backend.personal_sync.sources import _sanitize_task
from tests.personal_sync.conftest import (
    asgi_transport, make_principal, make_sync_app, seed_personal_connection,
    write_tenant_memory,
)
from tests.personal_sync.test_dispatch_safety import _make_job


def _device(world, *, tenant="alice", device="pc-round2", suffix="main", **kwargs):
    token = f"isolated-round2-{suffix}-credential"
    principal = make_principal(tenant=tenant, device_id=device, **kwargs)
    world["auth"].register(token, principal)
    return token, principal


def _http(world, token, app=None):
    return httpx.AsyncClient(
        transport=asgi_transport(app if app is not None else make_sync_app(world)),
        base_url="https://sync.test",
        headers={"Authorization": f"Bearer {token}"},
    )


def _client(world, token, replica, **kwargs):
    return PersonalSyncClient(
        base_url="https://sync.test", credentials=DeviceCredentials.single(token),
        enabled=True, replica=replica, clock=world["clock"],
        transport=kwargs.pop("transport", asgi_transport(make_sync_app(world))),
        datasets=kwargs.pop("datasets", [DATASET_MEMORY]), include_jobs=kwargs.pop("include_jobs", False),
        **kwargs,
    )


def test_r2_01_session_string_is_not_local_owner_request(tmp_path, clock):
    auth = api_auth.AuthStore(tmp_path / "auth")
    auth.initialize()
    status, session = auth.login(auth.token(), "isolated-browser")
    assert status == 200 and session
    verifier = AuthStoreSessionVerifier(auth)
    approval = HumanConfirmation(
        job_id="job_01", attempt_id="att_01", payload_hash="hash",
        confirmed_by="owner", confirmed_at=format_iso(clock()),
        via_browser_session=True, approved=True, cost_approved=True, session_token=session,
    )
    # Phase B의 로컬 owner 요청 표면 없이는 발급된 세션도 승인이 아니다.
    assert verifier.verify_browser_session(approval) is False


async def test_r2_02_device_lifecycle_rechecked_after_body_receipt(isolated_world):
    world = isolated_world
    token, principal = _device(world)
    store = world["sync_store"]
    body = json.dumps({
        "request_id": "round2-request", "expires_at": format_iso(world["clock"]() + timedelta(minutes=5)),
        "kind": "memory.add", "payload": {"body": "local fixture"},
    }).encode()

    async def body_stream():
        yield body[:10]
        store.revoke_device(principal.device_id, principal.tenant)
        yield body[10:]

    async with _http(world, token) as http:
        response = await http.post("/v1/personal-sync/submit", content=body_stream())
    assert response.status_code == 403
    assert store.idempotency_row_count(tenant=principal.tenant, device_id=principal.device_id) == 0


async def test_r2_03_pages_follow_canonical_connection_lifecycle(isolated_world):
    world = isolated_world
    for name in ("round2-one", "round2-two"):
        seed_personal_connection(name, tenant="alice", clock=world["clock"])
    token, _ = _device(world, allowed_connections=frozenset({"round2-one", "round2-two"}))
    async with _http(world, token) as http:
        first = await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_AGENTS], "page_size": 1})
        assert first.status_code == 200
        header = first.json()["datasets"][DATASET_AGENTS]["header"]
        assert header["page_count"] == 2
        tasks.revoke_connection("round2-one")
        page = await http.get(f"/v1/personal-sync/snapshots/{header['snapshot_id']}/pages/1")
        assert page.status_code == 403


async def test_r2_04_replica_registration_and_scope_are_enforced(isolated_world):
    world = isolated_world
    token, principal = _device(world)
    other_token, _ = _device(world, tenant="bob", suffix="other")
    write_tenant_memory(world["memory_store"], "alice", "Alice fixture")
    replica = ReplicaStore(world["tmp_path"] / "registered.db", clock=world["clock"])
    assert (await _client(world, token, replica).sync_once()).status == "ok"
    assert len(replica.list_items(DATASET_MEMORY)) == 1
    # 같은 파일을 다른 등록 주체가 인수할 수 없다.
    assert (await _client(world, other_token, replica).sync_once()).status == "partial"
    assert len(replica.list_items(DATASET_MEMORY)) == 1
    world["auth"].register(token, replace(principal, allowed_datasets=frozenset()))
    await _client(world, token, replica).sync_once()
    assert replica.list_items(DATASET_MEMORY) == []


async def test_r2_04_mixed_registration_does_not_flush_local_queue(isolated_world):
    world = isolated_world
    token, _ = _device(world)
    other, _ = _device(world, tenant="bob", suffix="bob")
    replica = ReplicaStore(world["tmp_path"] / "mixed.db", clock=world["clock"])
    assert (await _client(world, token, replica).sync_once()).status == "ok"
    queued = replica.enqueue_proposal(kind="memory.add", payload={"body": "Local fixture"})
    client = PersonalSyncClient(
        base_url="https://sync.test",
        credentials=DeviceCredentials(sync_read_token=token, proposal_submit_token=other),
        enabled=True, replica=replica, clock=world["clock"], transport=asgi_transport(make_sync_app(world)),
    )
    assert (await client.flush_outbox()).status == "partial"
    assert replica.get_outbox_entry(queued["outbox_id"])["status"] == "pending"


async def test_r2_05_revocation_cleanup_resumes_after_failure(isolated_world, monkeypatch):
    world = isolated_world
    token, principal = _device(world)
    path = world["tmp_path"] / "revoked.db"
    ledger_path = world["tmp_path"] / "dispatch.db"
    replica = ReplicaStore(path, clock=world["clock"])
    runner = DispatchRunner(enabled=True, ledger_path=ledger_path, replica=replica, clock=world["clock"])
    client = _client(world, token, replica, dispatch_runner=runner)
    assert (await client.sync_once()).status == "ok"
    world["sync_store"].revoke_device(principal.device_id, principal.tenant)
    # 두 저장 단계 중 정리 단계의 중단을 시험한다. 실제 파일과 ledger를 쓴다.
    with monkeypatch.context() as patch:
        def interrupted(**_kwargs):
            raise OSError("isolated cleanup interruption")
        patch.setattr(replica, "wipe_on_revocation", interrupted)
        with pytest.raises(OSError):
            await client.sync_once()
    reopened = ReplicaStore(path, clock=world["clock"])
    restarted = DispatchRunner(enabled=True, ledger_path=ledger_path, replica=reopened, clock=world["clock"])
    assert restarted.is_revoked()
    assert (await _client(world, token, reopened, dispatch_runner=restarted).sync_once()).status == "revoked"
    assert not path.exists()
    assert ReplicaStore(path, clock=world["clock"]).is_revoked()


async def test_r2_05_separate_job_pull_observes_epoch_transition(isolated_world):
    world = isolated_world
    read, _ = _device(world, permissions=frozenset({PERM_SYNC_READ}))
    jobs, _ = _device(world, suffix="jobs", permissions=frozenset({PERM_JOB_RECEIVE}))
    replica = ReplicaStore(world["tmp_path"] / "split-epoch.db", clock=world["clock"])
    runner = DispatchRunner(enabled=True, ledger_path=world["tmp_path"] / "split-jobs.db",
                            replica=replica, clock=world["clock"])
    app = make_sync_app(world)
    turned = False
    def transform(request, response):
        nonlocal turned
        if request.url.path == "/v1/personal-sync/pull" and not turned:
            world["sync_store"].rotate_epoch("ep_second")
            turned = True
        return response
    client = PersonalSyncClient(
        base_url="https://sync.test", credentials=DeviceCredentials(sync_read_token=read, job_receive_token=jobs),
        enabled=True, replica=replica, dispatch_runner=runner, clock=world["clock"], datasets=[DATASET_MEMORY],
        transport=_ResponseFilter(asgi_transport(app), transform),
    )
    outcome = await client.sync_once()
    assert outcome.status == "partial"
    assert replica.observed_epoch() == "ep_second"
    assert runner.active_epoch() == "ep_second"
    assert replica.is_stale()


async def test_r2_06_capacity_preserves_committed_requests(isolated_world, monkeypatch):
    world = isolated_world
    token, principal = _device(world)
    store = world["sync_store"]
    store.max_idempotency_rows = 1
    body = {"request_id": "round2-capacity", "expires_at": format_iso(world["clock"]() + timedelta(minutes=5)),
            "kind": "memory.add", "payload": {"body": "one committed entry"}}
    app = make_sync_app(world)
    async with _http(world, token, app) as http:
        # 정본 쓰기와 sidecar 기록 사이의 실제 저장 장애.
        with monkeypatch.context() as patch:
            def interrupted(**_kwargs):
                raise RuntimeError("isolated ledger interruption")
            patch.setattr(store, "record_idempotency", interrupted)
            with pytest.raises(RuntimeError):
                await http.post("/v1/personal-sync/submit", json=body)
        recovered = await http.post("/v1/personal-sync/submit", json=body)
        assert recovered.status_code == 200
        new_request = {**body, "request_id": "round2-capacity-next"}
        assert (await http.post("/v1/personal-sync/submit", json=new_request)).status_code == 429
        assert (await http.post("/v1/personal-sync/submit", json=body)).json()["idempotent"] is True
        pull = await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_MEMORY]})
        assert pull.json()["datasets"][DATASET_MEMORY]["header"]["item_count"] == 1
    assert store.idempotency_row_count(tenant=principal.tenant, device_id=principal.device_id) == 1


async def test_r2_07_stream_budget_stops_receiving_before_whole_body(isolated_world):
    world = isolated_world
    token, _ = _device(world)
    app = create_sync_app(enabled=True, store=world["sync_store"], authenticator=world["auth"],
                          sources=world["sources"], max_request_body_bytes=32)
    consumed = []
    async def chunks():
        for n in range(5):
            consumed.append(n)
            yield b" " * 20
    async with _http(world, token, app) as http:
        response = await http.post("/v1/personal-sync/pull", content=chunks())
    assert response.status_code == 413
    assert consumed == [0, 1]


async def test_r2_07_canonical_sql_read_and_terminal_history_have_bounds(isolated_world):
    world = isolated_world
    token, principal = _device(world)
    store = world["sync_store"]
    store.max_snapshot_items = 1
    store.max_idempotency_rows = 1
    for body in ("first fixture", "second fixture"):
        write_tenant_memory(world["memory_store"], "alice", body)
    selected = []
    engine = world["memory_engine"]
    def observe(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "SELECT" in statement.upper() and "memory_entries" in statement:
            selected.append(statement)
    sa.event.listen(engine, "before_cursor_execute", observe)
    try:
        async with _http(world, token) as http:
            response = await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_MEMORY]})
        assert response.status_code == 413
        assert selected and all("LIMIT" in stmt.upper() for stmt in selected)
    finally:
        sa.event.remove(engine, "before_cursor_execute", observe)
    intent = {"job_kind": "agent_run", "target_id": "coder", "query": "Fixture"}
    expires = format_iso(world["clock"]() + timedelta(minutes=5))
    job = store.enqueue(principal, {"kind": "task"}, intent, expires_at=expires)
    store.record_result(tenant=principal.tenant, device_id=principal.device_id, submission=DispatchResultSubmission(
        request_id="round2-terminal", expires_at=expires, job_id=job.job_id, attempt_id=job.attempt_id,
        epoch=job.epoch, outcome="completed",
    ))
    with pytest.raises(SyncError) as exc:
        store.enqueue(principal, {"kind": "task"}, intent, expires_at=expires)
    assert exc.value.status == 429


async def test_r2_07_bounded_updates_preserve_canonical_rows(isolated_world):
    world = isolated_world
    clock = world["clock"]
    conn = seed_personal_connection("round2-updates", tenant="alice", clock=clock)
    report, _ = reports.submit_report({
        "connection": conn["id"], "report_key": "round2-note", "title": "Fixture", "body": "Fixture body",
    }, now=clock())
    reports.add_note(report["id"], "Local note", now=clock())
    task = tasks._new_task(conn, {
        "connection": conn["id"], "request_id": "round2-update-task",
        "assignee": {"agent_id": "coder"}, "brief": {"task": "Fixture"}, "permission": "plan",
        "origin": {"kind": "chat"}, "source": {"kind": "report", "report_id": report["id"]},
    })
    tasks._write_task(task)
    agent = reports.get_agent("round2-updates-agent")
    expected = {row["key"]: _sanitize_task(row) for row in reports.collect_updates(agent)}
    assert len(expected) == 2
    token, _ = _device(world, allowed_connections=frozenset({conn["id"]}))
    async with _http(world, token) as http:
        response = await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_UPDATES]})
    assert response.status_code == 200
    items = response.json()["datasets"][DATASET_UPDATES]["first_page"]["items"]
    actual = {item["payload"]["key"]: {k: v for k, v in item["payload"].items() if k != "personal_agent"}
              for item in items}
    assert actual == expected


def test_r2_08_terminal_result_supports_full_valid_identifier_lengths(tmp_path, clock):
    replica = ReplicaStore(tmp_path / "result.db", clock=clock)
    runner = DispatchRunner(enabled=True, ledger_path=tmp_path / "jobs.db", replica=replica, clock=clock)
    job = _make_job(job_id="j" * 96, attempt_id="a" * 96)
    # 기본 정책은 거부 결과를 생성하며 실제 실행은 하지 않는다.
    assert runner.receive_job(job, current_epoch=job.epoch)["state"] == "policy_rejected"
    entries = replica.pending_outbox()
    assert len(entries) == 1
    submission = DispatchResultSubmission.from_dict({
        "request_id": entries[0]["request_id"], "expires_at": entries[0]["expires_at"], **entries[0]["payload"],
    })
    assert (submission.job_id, submission.attempt_id) == (job.job_id, job.attempt_id)
    restarted = DispatchRunner(enabled=True, ledger_path=tmp_path / "jobs.db", replica=replica, clock=clock)
    restarted.recover_on_startup()
    assert len(replica.pending_outbox()) == 1


async def test_r2_08_result_preserves_registered_credential_generation(isolated_world):
    world = isolated_world
    token, principal = _device(world, credential_generation=2)
    job = world["sync_store"].enqueue(
        principal, {"kind": "task"}, {"job_kind": "agent_run", "target_id": "coder", "query": "Fixture"},
        expires_at=format_iso(world["clock"]() + timedelta(minutes=5)),
    )
    replica = ReplicaStore(world["tmp_path"] / "gen2.db", clock=world["clock"])
    runner = DispatchRunner(enabled=True, ledger_path=world["tmp_path"] / "gen2-jobs.db",
                            replica=replica, clock=world["clock"])
    client = PersonalSyncClient(
        base_url="https://sync.test", credentials=DeviceCredentials.single(token, credential_generation=2),
        enabled=True, replica=replica, dispatch_runner=runner, clock=world["clock"],
        datasets=[DATASET_MEMORY], transport=asgi_transport(make_sync_app(world)),
    )
    outcome = await client.sync_once()
    assert outcome.status == "ok"
    stored = world["sync_store"].get_job(tenant=principal.tenant, device_id=principal.device_id,
                                         job_id=job.job_id, attempt_id=job.attempt_id)
    assert stored["result_outcome"] == "rejected"


class _ResponseFilter(httpx.AsyncBaseTransport):
    """인프로세스 ASGI 응답의 전달 실패를 시험하는 transport."""
    def __init__(self, inner, transform):
        self.inner, self.transform = inner, transform

    async def handle_async_request(self, request):
        response = await self.inner.handle_async_request(request)
        await response.aread()
        return self.transform(request, response)


async def test_r2_09_missing_dataset_cannot_mark_complete(isolated_world):
    world = isolated_world
    token, _ = _device(world)
    replica = ReplicaStore(world["tmp_path"] / "fresh.db", clock=world["clock"])
    def transform(request, response):
        if request.url.path == "/v1/personal-sync/pull":
            doc = response.json()
            doc["datasets"].pop(DATASET_MEMORY, None)
            return httpx.Response(200, json=doc)
        return response
    result = await _client(world, token, replica, transport=_ResponseFilter(
        asgi_transport(make_sync_app(world)), transform,
    )).sync_once()
    assert result.status == "partial"
    assert replica.current_epoch() is None
    assert replica.is_stale()


def test_r2_09_epoch_revision_cannot_go_back(tmp_path, clock):
    replica = ReplicaStore(tmp_path / "epoch.db", clock=clock)
    def stage(epoch, sid, value):
        item = SnapshotItem("one", value, {"body": value})
        header = SnapshotHeader(DATASET_MEMORY, epoch, 1, sid, 1, 1, 1,
                                compute_snapshot_hash([item]), format_iso(clock()))
        replica.begin_staging(header)
        replica.stage_page(SnapshotPage(sid, DATASET_MEMORY, epoch, 1, 0, 1,
                                       header.snapshot_hash, (item,), compute_page_hash([item])))
        replica.commit_staged_snapshot(sid)
        replica.mark_sync_complete(epoch=epoch)
    stage("ep_first", "snap_" + "1" * 32, "first")
    stage("ep_second", "snap_" + "2" * 32, "second")
    with pytest.raises(ReplicaIntegrityError):
        stage("ep_first", "snap_" + "3" * 32, "first")
    assert replica.current_epoch() == "ep_second"


def test_r2_10_no_plaintext_exception_for_any_transport(isolated_world):
    with pytest.raises(SyncInvalidError):
        PersonalSyncClient(
            base_url="http://sync.test", credentials=DeviceCredentials(),
            enabled=True, replica_path=isolated_world["tmp_path"] / "no-http.db",
            transport=asgi_transport(make_sync_app(isolated_world)), allow_insecure_test_transport=True,
        )


async def test_r2_11_lifecycle_keys_include_the_tenant(isolated_world):
    world = isolated_world
    a, alice = _device(world, tenant="alice", suffix="alice")
    b, bob = _device(world, tenant="bob", suffix="bob")
    store = world["sync_store"]
    store.revoke_device(alice.device_id, alice.tenant)
    async with _http(world, a) as http:
        assert (await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_MEMORY]})).status_code == 403
    async with _http(world, b) as http:
        assert (await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_MEMORY]})).status_code == 200
    store.set_min_credential_generation(alice.device_id, 2, tenant=alice.tenant)
    assert store.min_credential_generation(bob.device_id, bob.tenant) == 1


async def test_r2_12_receipt_failure_rolls_back_whole_batch_and_retries(isolated_world):
    world = isolated_world
    token, principal = _device(world)
    app = make_sync_app(world)
    replica = ReplicaStore(world["tmp_path"] / "receipts.db", clock=world["clock"])
    def transform(request, response):
        if request.url.path == "/v1/personal-sync/receipt":
            return httpx.Response(503, json={"detail": "isolated response failure"})
        return response
    outcome = await _client(world, token, replica, transport=_ResponseFilter(
        asgi_transport(app), transform,
    )).sync_once()
    assert outcome.status == "partial"
    assert replica.is_stale()
    pending = replica.pending_outbox()
    assert len(pending) == 1 and pending[0]["entry_type"] == "receipt"
    reopened = ReplicaStore(replica.db_path, clock=world["clock"])
    assert (await _client(world, token, reopened).sync_once()).status == "ok"
    assert reopened.pending_outbox() == []
    assert world["sync_store"].get_snapshot_receipt(principal.tenant, principal.device_id, DATASET_MEMORY)


async def test_r2_12_invalid_receipt_batch_does_not_partially_commit(isolated_world):
    world = isolated_world
    token, principal = _device(world)
    async with _http(world, token) as http:
        result = await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_MEMORY, DATASET_AGENTS]})
        headers = [result.json()["datasets"][ds]["header"] for ds in (DATASET_MEMORY, DATASET_AGENTS)]
        receipts = [{key: header[key] for key in ("dataset", "epoch", "generation", "snapshot_id", "snapshot_hash")}
                    for header in headers]
        receipts[1]["snapshot_hash"] = "0" * 64
        response = await http.post("/v1/personal-sync/receipt", json={
            "request_id": "round2-batch", "expires_at": format_iso(world["clock"]() + timedelta(minutes=5)),
            "snapshot_receipts": receipts,
        })
        assert response.status_code == 409
    assert world["sync_store"].get_snapshot_receipt(principal.tenant, principal.device_id, DATASET_MEMORY) is None


def test_r2_13_disabled_revocation_does_not_change_existing_ledger(tmp_path, clock):
    path = tmp_path / "existing.db"
    live = DispatchRunner(enabled=True, ledger_path=path, clock=clock)
    job = _make_job()
    live.receive_job(job, current_epoch=job.epoch)
    ledger = DispatchLedger(path)
    before = ledger.list_all()
    disabled = DispatchRunner(enabled=False, ledger_path=path, clock=clock)
    disabled.on_revocation()
    assert ledger.get_meta("revoked") is None
    assert ledger.list_all() == before


async def test_r2_14_malformed_number_and_snapshot_are_controlled(isolated_world):
    world = isolated_world
    token, _ = _device(world)
    async with _http(world, token) as http:
        response = await http.post("/v1/personal-sync/submit", json={
            "request_id": "round2-number", "expires_at": format_iso(world["clock"]() + timedelta(minutes=5)),
            "kind": "memory.add", "payload": {"body": "fixture", "importance": 10 ** 400},
        })
        assert response.status_code == 400
    replica = ReplicaStore(world["tmp_path"] / "malformed.db", clock=world["clock"])
    def transform(request, response):
        if request.url.path == "/v1/personal-sync/pull":
            doc = response.json()
            doc["datasets"][DATASET_MEMORY]["header"]["generation"] = "invalid"
            return httpx.Response(200, json=doc)
        return response
    outcome = await _client(world, token, replica, transport=_ResponseFilter(
        asgi_transport(make_sync_app(world)), transform,
    )).sync_once()
    assert outcome.status == "partial"
    assert replica.dataset_state(DATASET_MEMORY) is None


async def test_r2_15_real_session_and_cost_readiness_are_independent(tmp_path, clock):
    auth = api_auth.AuthStore(tmp_path / "auth")
    auth.initialize()
    status, session = auth.login(auth.token(), "isolated-browser")
    assert status == 200 and session
    job = _make_job()
    confirmation = HumanConfirmation(
        job_id=job.job_id, attempt_id=job.attempt_id, payload_hash=job.payload_hash,
        confirmed_by="owner", confirmed_at=format_iso(clock()), session_token=session,
        approved=True, via_browser_session=True, cost_approved=True,
    )
    # 기존 비용 문 readiness 자체는 실제 app에서 확인할 수 있다.
    PlatformSpendGateVerifier(create_app())(job, confirmation)
    runner = DispatchRunner(enabled=True, ledger_path=tmp_path / "dispatch.db",
                            session_verifier=AuthStoreSessionVerifier(auth), execution_port=SimulationExecutionPort(), clock=clock)
    runner.receive_job(job, current_epoch=job.epoch)
    with pytest.raises(SyncForbiddenError) as rejected:
        await runner.confirm_and_execute(confirmation)
    assert rejected.value.code == "invalid_browser_session"

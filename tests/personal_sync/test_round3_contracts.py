"""Phase A 실행 금지와 R3 동기화 계약의 격리 회귀 시험."""
from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from backend import reports, tasks
from backend.main import create_app
from backend.memory.models import MemoryUnavailable
from backend.personal_sync.client import DeviceCredentials, PersonalSyncClient
from backend.personal_sync.dispatch import (
    DispatchLedger, DispatchPolicy, DispatchRunner, HumanConfirmation,
    PlatformSpendGateVerifier, TaskRunPortExecutionAdapter,
)
from backend.personal_sync.protocol import (
    DATASET_AGENTS, DATASET_MEMORY, DATASET_REPORTS, DATASET_TASKS, DATASET_UPDATES,
    SnapshotHeader, SnapshotItem, SnapshotPage, SyncForbiddenError,
    compute_page_hash, compute_snapshot_hash, format_iso,
)
from backend.personal_sync.replica import ReplicaStore
from backend.personal_sync import sources
from tests.personal_sync.conftest import (
    asgi_transport, make_principal, make_sync_app, seed_personal_connection, write_tenant_memory,
)
from tests.personal_sync.test_dispatch_safety import _FakeRunPort, _make_job


def _authorized_confirmation(job, clock):
    return HumanConfirmation(
        job_id=job.job_id, attempt_id=job.attempt_id, payload_hash=job.payload_hash,
        confirmed_by="fixture", confirmed_at=format_iso(clock()),
        via_browser_session=True, approved=True, cost_approved=True,
    )


class _ApprovalProbe:
    """외부 승인 인터페이스를 호출하는지 확인만 한다."""

    def __init__(self):
        self.calls = 0

    def verify_browser_session(self, confirmation):
        self.calls += 1
        return True


def _policy(tmp):
    root = tmp / "workspace"
    root.mkdir(exist_ok=True)
    return DispatchPolicy.with_workspace_roots(
        {"repo-a": root}, opt_in=True, allowed_job_kinds=frozenset({"agent_run", "team_run"}),
        allowed_agents=frozenset({"coder"}), allowed_teams=frozenset({"review-team"}),
    )


@pytest.mark.parametrize("kind,target", [("agent_run", "coder"), ("team_run", "review-team")])
async def test_r3_01_phase_a_runner_never_forwards_to_run_port(isolated_world, kind, target):
    world = isolated_world
    tmp, clock = world["tmp_path"], world["clock"]
    policy = _policy(tmp)
    probe = _FakeRunPort()
    approval = _ApprovalProbe()
    path = tmp / "phase-a.db"
    runner = DispatchRunner(
        enabled=True, policy=policy, ledger_path=path,
        execution_port=TaskRunPortExecutionAdapter(probe, policy=policy),
        session_verifier=approval, spend_gate_check=PlatformSpendGateVerifier(create_app()),
        clock=clock,
    )
    job = _make_job(job_kind=kind, target_id=target)
    assert runner.receive_job(job, current_epoch=job.epoch)["state"] == "awaiting_confirmation"
    with pytest.raises(SyncForbiddenError) as rejected:
        await runner.confirm_and_execute(_authorized_confirmation(job, clock))
    assert rejected.value.code == "phase_a_execution_disabled"
    assert probe.calls == []
    assert approval.calls == 0
    assert DispatchLedger(path).get(job.job_id, job.attempt_id)["state"] == "awaiting_confirmation"


async def test_r3_07_direct_adapter_and_arbitrary_execution_seams_are_closed(isolated_world):
    world = isolated_world
    tmp, clock = world["tmp_path"], world["clock"]
    policy = _policy(tmp)
    probe = _FakeRunPort()
    adapter = TaskRunPortExecutionAdapter(probe, policy=policy)
    workspace = str(tmp / "workspace")
    with pytest.raises(SyncForbiddenError) as rejected:
        await adapter.start_agent(agent_id="coder", query="Fixture", workspace=workspace,
                                  permission="plan", origin={})
    assert rejected.value.code == "phase_a_execution_disabled"
    with pytest.raises(SyncForbiddenError):
        await adapter.start_team(team_id="review-team", query="Fixture", workspace=workspace,
                                  permission="plan", max_permission="plan", origin={})
    assert adapter.view("fixture") is None
    assert probe.calls == []

    class ExternalPortProbe:
        def __init__(self):
            self.calls = []

        async def start_agent(self, **kwargs):
            self.calls.append("start_agent")
            return "fixture"

        async def start_team(self, **kwargs):
            self.calls.append("start_team")
            return "fixture"

        def view(self, run_id):
            self.calls.append("view")
            return None

    external = ExternalPortProbe()
    path = tmp / "external.db"
    runner = DispatchRunner(
        enabled=True, policy=policy, ledger_path=path, execution_port=external,
        session_verifier=_ApprovalProbe(), spend_gate_check=PlatformSpendGateVerifier(create_app()), clock=clock,
    )
    job = _make_job()
    runner.receive_job(job, current_epoch=job.epoch)
    with pytest.raises(SyncForbiddenError) as refused:
        await runner.confirm_and_execute(_authorized_confirmation(job, clock))
    assert refused.value.code == "phase_a_execution_disabled"
    # 이전 저장소에 started 기록이 남아 있어도 외부 실행 포트에 접근하지 않는다.
    with DispatchLedger(path)._conn(write=True) as conn:
        conn.execute("UPDATE pc_dispatch_jobs SET state = 'started', local_run_id = 'fixture'")
    assert runner.recover_on_startup()[0]["state"] == "unknown"
    assert external.calls == []


def _principal(world, *, token="round3-isolated-credential", generation=1, **kwargs):
    principal = make_principal(device_id="pc-round3", tenant="alice",
                               credential_generation=generation, **kwargs)
    world["auth"].register(token, principal)
    return token, principal


def _client(world, token, replica, *, generation=1, transport=None, datasets=(DATASET_MEMORY,), **kwargs):
    return PersonalSyncClient(
        base_url="https://sync.test", credentials=DeviceCredentials.single(token, credential_generation=generation),
        enabled=True, replica=replica, datasets=datasets, include_jobs=False, clock=world["clock"],
        transport=transport if transport is not None else asgi_transport(make_sync_app(world)), **kwargs,
    )


class _Intercept(httpx.AsyncBaseTransport):
    def __init__(self, inner, transform):
        self.inner, self.transform = inner, transform
        self.paths = []

    async def handle_async_request(self, request):
        self.paths.append(request.url.path)
        return await self.transform(request, self.inner)


async def test_r3_02_scope_denial_aborts_the_entire_pull(isolated_world):
    world = isolated_world
    for cid in ("round3-one", "round3-two"):
        seed_personal_connection(cid, tenant="alice", clock=world["clock"])
    write_tenant_memory(world["memory_store"], "alice", "Local fixture")
    token, _ = _principal(world, allowed_connections=frozenset({"round3-one", "round3-two"}))
    replica = ReplicaStore(world["tmp_path"] / "scope.db", clock=world["clock"])
    app = make_sync_app(world)
    changed = False

    async def transform(request, inner):
        nonlocal changed
        response = await inner.handle_async_request(request)
        if request.url.path == "/v1/personal-sync/pull" and not changed:
            await response.aread()
            # 정본 연결 수명주기가 첫 pull과 다음 페이지 사이에 변경된다.
            tasks.revoke_connection("round3-one")
            changed = True
        return response

    transport = _Intercept(asgi_transport(app), transform)
    result = await _client(world, token, replica, datasets=(DATASET_AGENTS, DATASET_MEMORY),
                           page_size=1, transport=transport).sync_once()
    assert result.status == "partial"
    assert replica.list_items(DATASET_AGENTS) == []
    assert replica.list_items(DATASET_MEMORY) == []
    assert replica.dataset_state(DATASET_MEMORY) is None
    assert result.updated_datasets == []
    assert "/v1/personal-sync/receipt" not in transport.paths
    assert replica.is_stale()


def test_r3_02_replica_cannot_stage_after_access_invalidation(tmp_path, clock):
    replica = ReplicaStore(tmp_path / "fenced.db", clock=clock)
    replica.bind_identity("alice", "pc-round3")
    replica.restrict_access({})
    item = SnapshotItem("fixture", "v1", {"body": "fixture"})
    header = SnapshotHeader(DATASET_MEMORY, "ep_fixture", 1, "snap_" + "a" * 32,
                            1, 1, 1, compute_snapshot_hash([item]), format_iso(clock()))
    with pytest.raises(SyncForbiddenError):
        replica.begin_staging(header)
    assert replica.list_items(DATASET_MEMORY) == []


def test_r3_02_stale_access_revision_cannot_be_reused_after_reauthorization(tmp_path, clock):
    replica = ReplicaStore(tmp_path / "revision.db", clock=clock)
    replica.bind_identity("alice", "pc-round3", credential_generation=1)
    original = replica.restrict_access({DATASET_MEMORY: "fixture-scope"})
    item = SnapshotItem("fixture", "v1", {"body": "fixture"})
    header = SnapshotHeader(DATASET_MEMORY, "ep_fixture", 1, "snap_" + "a" * 32,
                            1, 1, 1, compute_snapshot_hash([item]), format_iso(clock()))
    page = SnapshotPage(header.snapshot_id, DATASET_MEMORY, header.epoch, 1, 0, 1,
                        header.snapshot_hash, (item,), compute_page_hash([item]))
    replica.begin_staging(header, access_revision=original)
    replica.stage_page(page, access_revision=original)
    # 같은 파일을 연 별도 replica 인스턴스에서 권한을 폐기했다가 재검증한다.
    reopened = ReplicaStore(replica.db_path, clock=clock)
    reopened.invalidate_access(expected_revision=original)
    current = reopened.restrict_access({DATASET_MEMORY: "fixture-scope"})
    assert current > original
    with pytest.raises(SyncForbiddenError):
        replica.begin_staging(header, access_revision=original)
    reopened.begin_staging(header, access_revision=current)
    with pytest.raises(SyncForbiddenError):
        replica.stage_page(page, access_revision=original)
    reopened.stage_page(page, access_revision=current)
    with pytest.raises(SyncForbiddenError):
        replica.commit_staged_snapshot(header.snapshot_id, access_revision=original)
    replica.abort_staging(header.snapshot_id, access_revision=original)
    # 이전 cycle이 새 staging을 지우거나 커밋할 수 없고, 새 cycle은 정상 완료된다.
    assert replica.list_items(DATASET_MEMORY) == []
    reopened.commit_staged_snapshot(header.snapshot_id, access_revision=current)
    assert len(reopened.list_items(DATASET_MEMORY)) == 1


class _CountingStream(httpx.AsyncByteStream):
    def __init__(self, chunk_size, count):
        self.chunk = b" " * chunk_size
        self.count = count
        self.consumed = 0
        self.closed = False

    async def __aiter__(self):
        for _ in range(self.count):
            self.consumed += 1
            yield self.chunk

    async def aclose(self):
        self.closed = True


async def test_r3_03_response_budget_stops_stream_before_entire_body(isolated_world):
    world = isolated_world
    token, _ = _principal(world)
    # 기본 상한을 실제 스트림 경계에서 검사한다. 재사용되는 chunk는 네트워크를 사용하지 않는다.
    stream = _CountingStream(8 * 1024 * 1024, 6)
    async def transform(request, inner):
        if request.url.path == "/v1/personal-sync/pull":
            return httpx.Response(200, stream=stream)
        return await inner.handle_async_request(request)
    replica = ReplicaStore(world["tmp_path"] / "response.db", clock=world["clock"])
    outcome = await _client(world, token, replica, transport=_Intercept(
        asgi_transport(make_sync_app(world)), transform,
    )).sync_once()
    assert outcome.status == "partial"
    assert stream.consumed == 5
    assert stream.closed
    assert replica.dataset_state(DATASET_MEMORY) is None


@pytest.mark.parametrize("headers", [{"Content-Length": str(33 * 1024 * 1024)}, {"Content-Encoding": "gzip"}])
async def test_r3_03_response_header_limits_stop_before_reading(isolated_world, headers):
    world = isolated_world
    token, _ = _principal(world)
    stream = _CountingStream(10, 3)
    async def transform(request, inner):
        if request.url.path == "/v1/personal-sync/pull":
            return httpx.Response(200, stream=stream, headers=headers)
        return await inner.handle_async_request(request)
    replica = ReplicaStore(world["tmp_path"] / "headers.db", clock=world["clock"])
    await _client(world, token, replica, transport=_Intercept(
        asgi_transport(make_sync_app(world)), transform,
    )).sync_once()
    assert stream.consumed == 0
    assert stream.closed


async def test_r3_04_transient_canonical_failure_retries_same_proposal(isolated_world, monkeypatch):
    world = isolated_world
    token, _ = _principal(world)
    replica = ReplicaStore(world["tmp_path"] / "retry.db", clock=world["clock"])
    client = _client(world, token, replica)
    assert (await client.sync_once()).status == "ok"
    queued = replica.enqueue_proposal(kind="memory.add", payload={"body": "Recovered fixture"})
    with monkeypatch.context() as patch:
        def temporarily_unavailable(*_args, **_kwargs):
            raise MemoryUnavailable("Isolated canonical failure")
        patch.setattr(world["memory_store"], "write", temporarily_unavailable)
        first = await client.flush_outbox()
        assert queued["outbox_id"] in first.outbox_pending
        assert replica.get_outbox_entry(queued["outbox_id"])["status"] == "pending"
    # 실제 정본 저장소가 다시 쓰기 가능해지면 동일 ID/만료로 완료한다.
    second = await client.flush_outbox()
    assert queued["outbox_id"] in second.outbox_sent
    sent = replica.get_outbox_entry(queued["outbox_id"])
    assert sent["request_id"] == queued["request_id"]
    assert sent["expires_at"] == queued["expires_at"]
    await client.sync_once()
    assert len(replica.list_items(DATASET_MEMORY)) == 1


async def test_r3_05_new_proposals_use_persisted_rotated_generation(isolated_world):
    world = isolated_world
    token1, principal = _principal(world)
    path = world["tmp_path"] / "generation.db"
    replica = ReplicaStore(path, clock=world["clock"])
    assert (await _client(world, token1, replica).sync_once()).status == "ok"
    prior = replica.enqueue_proposal(kind="memory.add", payload={"body": "Prior registration fixture"})
    token2, _ = _principal(world, token="round3-rotated-credential", generation=2)
    world["sync_store"].set_min_credential_generation(principal.device_id, 2, tenant=principal.tenant)
    rotated = _client(world, token2, replica, generation=2)
    await rotated.sync_once()
    assert replica.get_outbox_entry(prior["outbox_id"])["status"] == "conflict"
    reopened = ReplicaStore(path, clock=world["clock"])
    current = reopened.enqueue_proposal(kind="memory.add", payload={"body": "Current registration fixture"})
    assert current["credential_generation"] == 2
    client = _client(world, token2, reopened, generation=2)
    assert current["outbox_id"] in (await client.flush_outbox()).outbox_sent
    await client.sync_once()
    assert len(reopened.list_items(DATASET_MEMORY)) == 1


def _seed_report_and_task(world, cid, tenant):
    clock = world["clock"]
    conn = seed_personal_connection(cid, tenant=tenant, clock=clock)
    report, _ = reports.submit_report({
        "connection": cid, "report_key": f"fixture-{cid}", "title": "Fixture", "body": "Fixture report",
    }, now=clock())
    reports.add_note(report["id"], "Fixture note", now=clock())
    task = tasks._new_task(conn, {
        "connection": cid, "request_id": f"fixture-{cid}", "assignee": {"agent_id": "coder"},
        "brief": {"task": "Fixture"}, "permission": "plan", "origin": {"kind": "chat"},
        "source": {"kind": "report", "report_id": report["id"]},
    })
    tasks._write_task(task)


async def test_r3_06_tenant_file_budget_ignores_other_tenants_records(isolated_world):
    world = isolated_world
    _seed_report_and_task(world, "round3-alice", "alice")
    for n in range(5):
        _seed_report_and_task(world, f"round3-bob-{n}", "bob")
    world["sync_store"].max_snapshot_items = 2
    world["sync_store"].max_snapshot_bytes = 4096
    token, principal = _principal(world, allowed_connections=frozenset({"round3-alice"}))
    app = make_sync_app(world)
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://sync.test",
                                 headers={"Authorization": f"Bearer {token}"}) as http:
        result = await http.post("/v1/personal-sync/pull", json={
            "datasets": [DATASET_AGENTS, DATASET_REPORTS, DATASET_TASKS, DATASET_UPDATES],
        })
        assert result.status_code == 200
        expected = {DATASET_AGENTS: 1, DATASET_REPORTS: 1, DATASET_TASKS: 1, DATASET_UPDATES: 2}
        assert {ds: entry["header"]["item_count"] for ds, entry in result.json()["datasets"].items()} == expected
        # 같은 테넌트의 실제 허용 데이터가 상한에 도달하면 여전히 거절한다.
        for n in range(2):
            cid = f"round3-alice-{n}"
            _seed_report_and_task(world, cid, "alice")
            principal = replace(principal, allowed_connections=principal.allowed_connections | {cid})
        world["auth"].register(token, principal)
        exceeded = await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_AGENTS]})
        assert exceeded.status_code == 413


async def test_r3_06_global_scan_guard_is_independent_of_tenant_quota(isolated_world, monkeypatch):
    world = isolated_world
    _seed_report_and_task(world, "round3-alice", "alice")
    _seed_report_and_task(world, "round3-bob", "bob")
    token, _ = _principal(world, allowed_connections=frozenset({"round3-alice"}))
    monkeypatch.setattr(sources, "MAX_CANONICAL_SCAN_FILES", 1)
    async with httpx.AsyncClient(transport=asgi_transport(make_sync_app(world)), base_url="https://sync.test",
                                 headers={"Authorization": f"Bearer {token}"}) as http:
        result = await http.post("/v1/personal-sync/pull", json={"datasets": [DATASET_AGENTS]})
    assert result.status_code == 503
    assert result.json()["code"] == "canonical_scan_limit"

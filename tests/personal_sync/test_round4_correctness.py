"""R4 응답 크기 계약 및 terminal outbox 거절 처리 회귀 시험."""
from __future__ import annotations

import httpx

from backend.personal_sync.client import DeviceCredentials, PersonalSyncClient
from backend.personal_sync.protocol import (
    DATASET_AGENTS, DATASET_MEMORY, DATASET_REPORTS, MAX_RESPONSE_BODY_BYTES,
    PERM_SYNC_READ, SnapshotItem,
)
from backend.personal_sync.replica import ReplicaStore
from backend.personal_sync.service import create_sync_app
from backend.personal_sync.sources import SourceRegistry
from tests.personal_sync.conftest import (
    asgi_transport, make_principal, make_sync_app, write_tenant_memory,
)


class _RecordingTransport(httpx.AsyncBaseTransport):
    """실제 인프로세스 서비스 응답의 길이와 endpoint를 기록한다."""

    def __init__(self, inner):
        self.inner = inner
        self.responses = []

    async def handle_async_request(self, request):
        response = await self.inner.handle_async_request(request)
        self.responses.append((request.url.path, response.status_code, int(response.headers.get("content-length", "0"))))
        return response


def _client(world, replica, credentials, transport, datasets, **kwargs):
    return PersonalSyncClient(
        base_url="https://sync.test", credentials=credentials, enabled=True, replica=replica,
        datasets=datasets, include_jobs=False, transport=transport, clock=world["clock"], **kwargs,
    )


async def test_r4_01_default_response_limit_handles_large_independent_snapshots(isolated_world):
    world = isolated_world
    datasets = (DATASET_AGENTS, DATASET_MEMORY, DATASET_REPORTS)
    # 각 dataset은 canonical snapshot 한도 안에 있지만 합계는 PC의 응답 상한을 넘는다.
    # 실제 서버 저장 및 replica 교체 경로를 사용하고 데이터 제공 seam만 격리한다.
    payload = "x" * (12 * 1024 * 1024)

    class FixtureSource:
        def __init__(self, dataset):
            self.dataset = dataset

        def read(self, scope):
            assert scope.tenant == "alice"
            return [SnapshotItem("fixture", "v1", {"body": payload})]

    token = "round4-isolated-read-credential"
    principal = make_principal(device_id="pc-round4", tenant="alice", allowed_datasets=frozenset(datasets))
    world["auth"].register(token, principal)
    app = create_sync_app(enabled=True, store=world["sync_store"], authenticator=world["auth"],
                          sources=SourceRegistry({ds: FixtureSource(ds) for ds in datasets}), clock=world["clock"])
    replica = ReplicaStore(world["tmp_path"] / "large-replica.db", clock=world["clock"])
    transport = _RecordingTransport(asgi_transport(app))
    client = _client(world, replica, DeviceCredentials.single(token), transport, datasets)
    outcome = await client.sync_once()
    assert outcome.status == "ok"
    assert set(outcome.updated_datasets) == set(datasets)
    assert not replica.is_stale(expected_datasets=datasets)
    assert all(replica.dataset_state(ds)["item_count"] == 1 for ds in datasets)
    pages = [size for path, code, size in transport.responses if "/pages/" in path and code == 200]
    assert len(pages) == len(datasets)
    assert sum(pages) > MAX_RESPONSE_BODY_BYTES
    assert all(0 < size <= MAX_RESPONSE_BODY_BYTES for _, code, size in transport.responses if code == 200)


async def test_r4_01_server_negotiates_page_count_for_smaller_client_budget(isolated_world):
    world = isolated_world
    token = "round4-small-budget-credential"
    world["auth"].register(token, make_principal(device_id="pc-round4", tenant="alice"))
    for n in range(6):
        write_tenant_memory(world["memory_store"], "alice", f"Fixture {n} " + ("a" * 3000))
    cap = 8 * 1024
    replica = ReplicaStore(world["tmp_path"] / "small-budget.db", clock=world["clock"])
    transport = _RecordingTransport(asgi_transport(make_sync_app(world)))
    client = _client(world, replica, DeviceCredentials.single(token), transport, [DATASET_MEMORY],
                     page_size=100, max_response_body_bytes=cap)
    outcome = await client.sync_once()
    assert outcome.status == "ok"
    assert len(replica.list_items(DATASET_MEMORY)) == 6
    pages = [size for path, code, size in transport.responses if "/pages/" in path and code == 200]
    assert len(pages) > 1
    assert all(0 < size <= cap for _, code, size in transport.responses if code == 200)
    # 동일 cap의 후속 polling도 변경 없는 데이터는 재다운로드하지 않는다.
    transport.responses.clear()
    unchanged = await client.sync_once()
    assert unchanged.status == "ok" and unchanged.unchanged_datasets == [DATASET_MEMORY]
    assert not any("/pages/" in path for path, _, _ in transport.responses)


async def test_r4_02_denied_proposal_ends_cycle_and_is_not_retried(isolated_world):
    world = isolated_world
    read_token = "round4-read-only-credential"
    proposal_token = "round4-denied-proposal-credential"
    # 서로 같은 등록 주체이되 proposal 권한만 없는 실제 서버 인증 상태.
    read_principal = make_principal(device_id="pc-round4", tenant="alice", permissions=frozenset({PERM_SYNC_READ}))
    world["auth"].register(read_token, read_principal)
    world["auth"].register(proposal_token, read_principal)
    write_tenant_memory(world["memory_store"], "alice", "Existing fixture")
    path = world["tmp_path"] / "denied.db"
    replica = ReplicaStore(path, clock=world["clock"])
    credentials = DeviceCredentials(sync_read_token=read_token, proposal_submit_token=proposal_token)
    app = make_sync_app(world)
    transport = _RecordingTransport(asgi_transport(app))
    client = _client(world, replica, credentials, transport, [DATASET_MEMORY])
    assert (await client.sync_once()).status == "ok"
    queued = replica.enqueue_proposal(kind="memory.add", payload={"body": "Rejected fixture"})
    denied = await client.sync_once()
    assert denied.status == "partial"
    assert denied.error == "sync_access_changed"
    assert denied.outbox_conflicts == [queued["outbox_id"]]
    assert replica.is_stale()
    assert replica.list_items(DATASET_MEMORY) == []
    assert replica.dataset_state(DATASET_MEMORY) is None
    entry = replica.get_outbox_entry(queued["outbox_id"])
    assert entry["status"] == "conflict"
    assert entry["request_id"] == queued["request_id"]
    assert entry["expires_at"] == queued["expires_at"]
    assert entry["credential_generation"] == queued["credential_generation"]
    assert entry["conflict_detail"]["code"] == "outbox_permission_denied"
    assert [code for path, code, _ in transport.responses if path == "/v1/personal-sync/submit"] == [403]
    # 재시작 이후에도 항목은 terminal이다. 읽기 권한 재검증으로 정상 replica를 복원한다.
    reopened = ReplicaStore(path, clock=world["clock"])
    transport.responses.clear()
    restart = _client(world, reopened, credentials, transport, [DATASET_MEMORY])
    assert (await restart.sync_once()).status == "ok"
    assert len(reopened.list_items(DATASET_MEMORY)) == 1
    assert not reopened.is_stale()
    assert not any(path == "/v1/personal-sync/submit" for path, _, _ in transport.responses)
    assert reopened.get_outbox_entry(queued["outbox_id"])["status"] == "conflict"


async def test_r4_02_temporary_unauthorized_response_aborts_but_preserves_pending_request(isolated_world):
    world = isolated_world
    token = "round4-temporary-credential"
    principal = make_principal(device_id="pc-round4", tenant="alice")
    world["auth"].register(token, principal)
    replica = ReplicaStore(world["tmp_path"] / "temporary.db", clock=world["clock"])
    credentials = DeviceCredentials.single(token)
    app = make_sync_app(world)
    transport = _RecordingTransport(asgi_transport(app))
    assert (await _client(world, replica, credentials, transport, [DATASET_MEMORY]).sync_once()).status == "ok"
    queued = replica.enqueue_proposal(kind="memory.add", payload={"body": "Recovered fixture"})

    class TemporaryDenialTransport(_RecordingTransport):
        async def handle_async_request(self, request):
            if request.url.path == "/v1/personal-sync/submit":
                # 요청이 접수되기 직전 자격 인식이 일시적으로 끊긴다.
                world["auth"].revoke_token(token)
            return await super().handle_async_request(request)

    interrupted = TemporaryDenialTransport(asgi_transport(app))
    denied = await _client(world, replica, credentials, interrupted, [DATASET_MEMORY]).sync_once()
    assert denied.status == "partial" and denied.error == "sync_access_changed"
    assert [code for path, code, _ in interrupted.responses if path == "/v1/personal-sync/submit"] == [401]
    assert replica.get_outbox_entry(queued["outbox_id"])["status"] == "pending"
    assert replica.list_items(DATASET_MEMORY) == []
    world["auth"].register(token, principal)
    restored = _client(world, replica, credentials, transport, [DATASET_MEMORY])
    assert queued["outbox_id"] in (await restored.sync_once()).outbox_sent
    assert (await restored.sync_once()).status == "ok"
    assert len(replica.list_items(DATASET_MEMORY)) == 1

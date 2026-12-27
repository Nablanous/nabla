"""Tests proving default-off behavior: zero network calls, zero storage created, zero live wiring."""
from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from backend.main import create_app
from backend.personal_sync import (
    ENV_PC_DISPATCH,
    ENV_PERSONAL_SYNC,
    dispatch_enabled,
    sync_enabled,
)
from backend.personal_sync.client import DeviceCredentials, PersonalSyncClient
from backend.personal_sync.dispatch import DispatchPolicy, DispatchRunner
from backend.personal_sync.protocol import (
    DispatchJob,
    SyncDisabledError,
    SyncInvalidError,
)
from backend.personal_sync.service import create_sync_app


class _ExplodingTransport(httpx.AsyncBaseTransport):
    """Fails immediately if any network request is ever attempted."""

    def __init__(self) -> None:
        self.calls = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        raise AssertionError(f"Unexpected network call while disabled: {request.method} {request.url}")


def test_feature_flags_are_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_PERSONAL_SYNC, raising=False)
    monkeypatch.delenv(ENV_PC_DISPATCH, raising=False)
    assert sync_enabled() is False
    assert dispatch_enabled() is False

    assert sync_enabled({ENV_PERSONAL_SYNC: "0"}) is False
    assert dispatch_enabled({ENV_PC_DISPATCH: "0"}) is False
    assert sync_enabled({ENV_PERSONAL_SYNC: "1"}) is True
    assert dispatch_enabled({ENV_PC_DISPATCH: "true"}) is True


async def test_disabled_sync_service_creates_no_storage_and_returns_503(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_PERSONAL_SYNC, raising=False)
    store_path = tmp_path / "should_not_exist" / "personal_sync.db"
    app = create_sync_app(store_path=store_path)

    assert app.state.personal_sync_enabled is False
    assert app.state.personal_sync_store is None
    assert not store_path.exists()
    assert not store_path.parent.exists()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://sync.nablanous.com") as http:
        health = await http.get("/v1/personal-sync/health")
        assert health.status_code == 200
        assert health.json()["status"] == "disabled"

        for method, path, body in (
            ("POST", "/v1/personal-sync/pull", {}),
            ("GET", "/v1/personal-sync/snapshots/snap_" + "a" * 32 + "/pages/0", None),
            ("POST", "/v1/personal-sync/submit", {}),
            ("POST", "/v1/personal-sync/receipt", {}),
            ("POST", "/v1/personal-sync/dispatch/results", {}),
        ):
            resp = await http.request(method, path, json=body)
            assert resp.status_code == 503
            assert resp.json()["code"] == "personal_sync_disabled"

    assert not store_path.exists()


async def test_disabled_pc_client_makes_zero_network_calls_and_creates_no_replica(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_PERSONAL_SYNC, raising=False)
    replica_path = tmp_path / "pc_replica_not_created" / "replica.db"
    transport = _ExplodingTransport()
    client = PersonalSyncClient(
        base_url="https://sync.nablanous.com",
        credentials=DeviceCredentials.single("dev-token-0123456789abcdef"),
        replica_path=replica_path,
        transport=transport,
    )

    assert client.enabled is False
    out_sync = await client.sync_once()
    out_flush = await client.flush_outbox()
    assert out_sync.status == "disabled"
    assert out_flush.status == "disabled"
    assert transport.calls == 0
    assert not replica_path.exists()
    assert not replica_path.parent.exists()


def test_disabled_dispatch_runner_creates_no_ledger_and_refuses_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_PC_DISPATCH, raising=False)
    ledger_path = tmp_path / "pc_dispatch_not_created" / "dispatch.db"
    runner = DispatchRunner(
        policy=DispatchPolicy(opt_in=True, allowed_job_kinds=frozenset({"agent_run"}), allowed_agents=frozenset({"coder"})),
        ledger_path=ledger_path,
    )
    assert runner.enabled is False

    payload_hash = DispatchJob.compute_payload_hash(
        job_kind="agent_run",
        target_id="coder",
        workspace_alias="proj",
        permission="plan",
        query="Run tests",
        source_ref={"kind": "task", "id": "task_1"},
    )
    job = DispatchJob(
        job_id="job_disabled_01",
        attempt_id="att_01",
        epoch="ep_0001",
        tenant="alice",
        device_id="pc-main",
        source_ref={"kind": "task", "id": "task_1"},
        job_kind="agent_run",
        target_id="coder",
        workspace_alias="proj",
        permission="plan",
        query="Run tests",
        payload_hash=payload_hash,
        created_at="2026-12-11T10:00:00Z",
        expires_at="2026-12-11T11:00:00Z",
    )

    with pytest.raises(SyncDisabledError):
        runner.receive_job(job, current_epoch="ep_0001")

    assert runner.recover_on_startup() == []
    assert not ledger_path.exists()
    assert not ledger_path.parent.exists()


def test_pc_client_rejects_plaintext_http_without_custom_transport(tmp_path: Path) -> None:
    with pytest.raises(SyncInvalidError):
        PersonalSyncClient(
            base_url="http://sync.nablanous.com",
            credentials=DeviceCredentials.single("dev-token-0123456789abcdef"),
            enabled=True,
            replica_path=tmp_path / "replica.db",
        )


def test_live_main_app_does_not_wire_personal_sync_routes() -> None:
    app = create_app()
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not any("personal-sync" in p for p in paths)

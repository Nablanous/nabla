"""Isolated fixtures for personal sync & dispatch tests (no live servers, no live DBs)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest
import sqlalchemy as sa

from backend import db, network_mail, reports, storage, tasks
from backend.memory import database as memdb
from backend.memory.models import Caller, WriteRequest
from backend.memory.store import MemoryStore
from backend.personal_sync.protocol import (
    ALL_DATASETS_SET,
    ALL_PERMISSIONS,
    DevicePrincipal,
)
from backend.personal_sync.service import StaticDeviceAuthenticator, create_sync_app
from backend.personal_sync.sources import MemoryMutationSink, build_default_sources
from backend.personal_sync.store import SyncStore


class FakeClock:
    def __init__(self, start: Optional[datetime] = None) -> None:
        self.current = start or datetime(2026, 12, 11, 10, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: Any) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def isolated_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: FakeClock, memory_on):
    """Create a completely isolated Nabla root + SQLite MemoryStore + AWS SyncStore."""
    root = tmp_path / "aws_nabla_root"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "root", lambda: root)
    monkeypatch.setattr(storage, "registry_dir", lambda: root / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: root / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: root / "runs")
    monkeypatch.delenv("NABLA_DATABASE_URL", raising=False)
    monkeypatch.delenv("NABLA_PERSONAL_SYNC", raising=False)
    monkeypatch.delenv("NABLA_PC_DISPATCH", raising=False)

    memdb.reset()
    mem_store = MemoryStore(clock=clock, embedder=None)
    eng = mem_store.engine()

    sync_db_path = tmp_path / "aws_sync" / "personal_sync.db"
    sync_store = SyncStore(sync_db_path, initial_epoch="ep_initial_0001", clock=clock)

    sources = build_default_sources(memory_store=mem_store, sync_store=sync_store)
    sink = MemoryMutationSink(mem_store)
    auth = StaticDeviceAuthenticator()

    yield {
        "tmp_path": tmp_path,
        "root": root,
        "memory_store": mem_store,
        "memory_engine": eng,
        "sync_store": sync_store,
        "sources": sources,
        "sink": sink,
        "auth": auth,
        "clock": clock,
    }

    memdb.reset()


def seed_personal_connection(
    conn_id: str,
    *,
    tenant: Optional[str],
    agent_id: Optional[str] = None,
    clock: FakeClock,
    message_peers: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Create a personal connection + bound Personal Agent in the isolated inbox."""
    doc: dict[str, Any] = {
        "kind": "personal",
        "service": "dot",
        "can": {
            "memory_read": True,
            "memory_write": True,
            "report": True,
            "messages": True,
        },
        "allow": {
            "max_permission": "edits",
            **({"message_peers": list(message_peers)} if message_peers else {}),
        },
    }
    if tenant is not None:
        doc["tenant"] = tenant
    conn = tasks.put_connection(conn_id, doc)
    aid = agent_id or f"{conn_id}-agent"
    reports.put_agent(
        aid,
        {
            "name": f"Agent {aid}",
            "service": "dot",
            "connection": conn_id,
            "duties": [
                {
                    "id": "daily-brief",
                    "title": "Daily briefing",
                    "instructions": "Summarize updates",
                    "cadence": "P1D",
                }
            ],
        },
        now=clock(),
    )
    return conn


def make_principal(
    *,
    device_id: str = "pc-main-01",
    tenant: str = "alice",
    credential_generation: int = 1,
    permissions: frozenset[str] = ALL_PERMISSIONS,
    allowed_connections: frozenset[str] = frozenset(),
    allowed_core_agents: frozenset[str] = frozenset(),
    allowed_message_connections: frozenset[str] = frozenset(),
    allowed_datasets: frozenset[str] = ALL_DATASETS_SET,
    revoked: bool = False,
) -> DevicePrincipal:
    return DevicePrincipal(
        device_id=device_id,
        tenant=tenant,
        credential_generation=credential_generation,
        permissions=permissions,
        allowed_connections=allowed_connections,
        allowed_core_agents=allowed_core_agents,
        allowed_message_connections=allowed_message_connections,
        allowed_datasets=allowed_datasets,
        revoked=revoked,
    )


def make_sync_app(world: dict[str, Any], *, enabled: bool = True):
    return create_sync_app(
        enabled=enabled,
        store=world["sync_store"],
        authenticator=world["auth"],
        sources=world["sources"],
        mutation_sink=world["sink"],
        clock=world["clock"],
    )


def asgi_transport(app) -> httpx.ASGITransport:
    return httpx.ASGITransport(app=app)


def write_tenant_memory(mem_store: MemoryStore, tenant: Optional[str], body: str, *, tags: Optional[list[str]] = None) -> dict[str, Any]:
    owner = f"tenant:{tenant}" if tenant is not None else None
    caller = Caller(kind="human", owner_id=owner)
    return mem_store.write(caller, WriteRequest(scope="personal", body=body, tags=tags or []))


def write_core_block(mem_store: MemoryStore, tenant: Optional[str], agent_id: str, label: str, body: str) -> dict[str, Any]:
    from backend.memory import core as core_mem

    owner = f"tenant:{tenant}" if tenant is not None else None
    caller = Caller(kind="agent", owner_id=owner, agent_id=agent_id, connection=agent_id)
    return core_mem.write(
        mem_store,
        caller,
        {"label": label, "body": body, "expected_version": 0, "operation": "replace", "scope": "personal"},
    )


def send_pa_message(from_conn: str, to_conn: str, body: str, *, request_id: str, clock: FakeClock) -> dict[str, Any]:
    sender = network_mail.connection(from_conn)
    res, _created = network_mail.send(
        sender,
        {"to": f"pa:{to_conn}", "message": body, "request_id": request_id},
    )
    return res

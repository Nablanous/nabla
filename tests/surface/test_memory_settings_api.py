"""기억 설정 · 전송 원장의 라우트(D544) — 사람만 설정을 바꾸고, 원장은 주인만 읽는다."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from _surface_helpers import isolate_storage
from backend.main import create_app
from backend.memory import keys as memory_keys


@pytest.fixture
def client(tmp_path, monkeypatch, memory_on):
    isolate_storage(tmp_path, monkeypatch, set_root=True)
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


def test_temporal_and_core_default_on_and_a_save_merges(client):
    doc = client.get("/api/settings/memory").json()
    assert (doc["temporal"], doc["core"], doc["extraction"]) == (True, True, False)
    assert doc["budget"] == {"daily_usd": 1.0, "job_usd": 0.01}
    saved = client.put("/api/settings/memory", json={"temporal": False})
    assert saved.status_code == 200 and saved.json()["temporal"] is False and saved.json()["generation"] == 1
    status = client.get("/api/memory/status").json()
    assert status["tiers"] == {"temporal": False, "core": True, "capture": True, "curator": False, "extraction": False} and status["settings_generation"] == 1
    assert status["budget_limits"] == {"daily_usd": 1.0, "job_usd": 0.01}


@pytest.mark.parametrize("body", [{"extraction": True}, {"unknown": 1}, {"temporal": "yes"}, ["x"]])
def test_refused_settings_change_nothing(client, body):
    assert client.put("/api/settings/memory", json=body).status_code == 400
    assert client.get("/api/settings/memory").json()["generation"] == 0


def test_confirmed_only_is_refused_with_its_reason_and_off_is_a_no_op(client):
    """D616 — 확정만 싣는 스위치는 없다. 켜는 저장은 400 과 까닭, 옛 화면의 끄는 저장은 받아 다른 칸을 바꾸지 않는다."""
    assert "confirmed_only" not in client.get("/api/settings/memory").json()
    refused = client.put("/api/settings/memory", json={"confirmed_only": True})
    assert refused.status_code == 400 and "no longer a setting" in refused.json()["detail"]
    assert client.get("/api/settings/memory").json()["generation"] == 0
    off = client.put("/api/settings/memory", json={"confirmed_only": False})
    assert off.status_code == 200 and "confirmed_only" not in off.json() and off.json()["temporal"] is True


def test_settings_refuse_a_body_that_is_not_json(client):
    assert client.put("/api/settings/memory", content=b"{broken", headers={"content-type": "application/json"}).status_code == 400


def test_an_agents_memory_key_cannot_read_the_ledger(client):
    keys = client.app.state.manager.memory_keys
    key = keys.issue(run_id="r1", agent_id="claude", task_ids=["run:r1"], session_id="run:r1/n")
    plain = TestClient(client.app, headers={memory_keys.HEADER: key, "Authorization": ""})
    assert plain.get("/api/memory/jobs").status_code == 403
    assert plain.get("/api/memory/jobs/job_x").status_code == 403
    assert plain.put("/api/settings/memory", json={"core": True}).status_code == 401
    assert client.get("/api/memory/jobs").json() == {"jobs": []}
    assert client.get("/api/memory/jobs/job_x").status_code == 404


def test_turning_a_provider_on_needs_no_restart(client, monkeypatch):
    """U9 — 저장 한 번으로 채우기가 뜬다. 고르지 않은 저장은 아무것도 띄우지 않는다."""
    from backend.memory import backfill

    started = []

    async def fake_run_forever(*_a, **_k):
        started.append(True)

    monkeypatch.setattr(backfill, "run_forever", fake_run_forever)
    assert client.put("/api/settings/memory-embeddings", json={"provider": "none"}).status_code == 200
    assert client.app.state.memory_backfill is None
    assert client.put("/api/settings/memory-embeddings", json={"provider": "ollama"}).status_code == 200
    assert client.app.state.memory_backfill is not None

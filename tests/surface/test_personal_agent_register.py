"""이미 있는 에이전트를 갈아 끼우지 않는 "만들기만" 등록(D634) - `PUT /api/personal-agents/{id}` 의 본문 `create_only: true` · `reports.put_agent(create_only=True)`.

검토(PR #531 1회차 P0)가 찾은 일: 개요를 늦게 읽었거나 못 읽어 화면이 등록을 모르면 Register 가 서고, 그 PUT 이 `duties: []` 에 `runtime_agent` 없이 이미 있는 에이전트를
통째로 갈아 끼웠다. 잠그는 것:

1. `create_only: true` 인 PUT 은 이미 있는 id 를 409 로 거절하고 문서(담당 업무 · 런타임 · 만든 시각)를 한 바이트도 바꾸지 않는다. 없는 id 는 만든다.
2. 표지는 저장되지 않고, 참 · 거짓이 아니면 값을 되비추지 않는 400 이다. 표지가 없는 PUT 은 지금처럼 고친다(기존 편집의 뜻은 그대로).
3. 판정은 보고 잠금 안이다 - 표지가 있는 두 요청이 겹쳐도 하나만 만든다.
"""
from __future__ import annotations

import shutil
import threading
from datetime import datetime, timezone

import pytest
from starlette.testclient import TestClient

from backend import reports, tasks
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _optional import needs_seed_roster

T0 = datetime(2026, 11, 13, 9, 0, 0, tzinfo=timezone.utc)
DUTY = {"id": "daily", "title": "Daily summary", "instructions": "Summarize the day.", "cadence": "P1D"}
REGISTER = {"name": "Muse", "service": "other", "connection": "muse", "duties": [], "create_only": True}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setattr(RunManager, "start", lambda self, *a, **k: pytest.fail("registering must never start a run"))
    monkeypatch.setattr(reports, "utc_now", lambda: T0)
    tasks.put_connection("muse", {"kind": "personal", "service": "muse", "tenant": "muse", "allow": {"agents": ["codex"], "max_permission": "plan"}})
    return tmp_path


@pytest.fixture
def client(hub):
    with TestClient(create_app()) as c:
        yield c


@needs_seed_roster
def test_register_creates_only_and_never_replaces_an_existing_agent(hub, client):
    existing = reports.put_agent("muse", {"name": "Muse (mine)", "service": "other", "connection": "muse", "duties": [DUTY], "runtime_agent": "hermes"}, now=T0)
    before = reports.agent_path("muse").read_bytes()
    refused = client.put("/api/personal-agents/muse", json=REGISTER)
    assert refused.status_code == 409 and "already exists" in refused.json()["detail"]
    assert reports.agent_path("muse").read_bytes() == before                     # 담당 업무 · 런타임 · 만든 시각이 그대로다
    assert reports.get_agent("muse")["duties"][0]["id"] == "daily" and reports.get_agent("muse")["runtime_agent"] == "hermes"
    assert existing["created_at"] == reports.get_agent("muse")["created_at"]


def test_register_creates_a_new_agent_and_does_not_store_the_flag(hub, client):
    made = client.put("/api/personal-agents/muse", json=REGISTER)
    assert made.status_code == 200, made.text
    doc = reports.get_agent("muse")
    assert (doc["name"], doc["service"], doc["connection"], doc["duties"]) == ("Muse", "other", "muse", [])
    assert "create_only" not in doc and "create_only" not in made.json()


def test_a_bad_flag_is_a_400_and_a_plain_put_still_edits(hub, client):
    for flag in ("yes", 1, None, "SECRET-VALUE-42"):
        response = client.put("/api/personal-agents/muse", json={**REGISTER, "create_only": flag})
        assert response.status_code == 400 and "SECRET-VALUE-42" not in response.text, flag
    assert reports.get_agent("muse") is None
    reports.put_agent("muse", {"name": "Muse", "service": "other", "connection": "muse", "duties": [DUTY]}, now=T0)
    edited = client.put("/api/personal-agents/muse", json={"name": "Muse renamed", "service": "other", "connection": "muse", "duties": [DUTY]})
    assert edited.status_code == 200 and reports.get_agent("muse")["name"] == "Muse renamed"      # 표지가 없으면 지금처럼 고친다
    explicit = client.put("/api/personal-agents/muse", json={"name": "Muse again", "service": "other", "connection": "muse", "duties": [DUTY], "create_only": False})
    assert explicit.status_code == 200 and reports.get_agent("muse")["name"] == "Muse again"


def test_two_overlapping_registers_make_one_agent(hub):
    results = []

    def register():
        try:
            reports.put_agent("muse", dict(REGISTER), now=T0)
            results.append("made")
        except tasks.Conflict:
            results.append("refused")

    threads = [threading.Thread(target=register) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["made", "refused", "refused", "refused"]

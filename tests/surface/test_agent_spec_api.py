"""Builder Studio 에이전트의 라우트(D195 · AP1) — 쓰기 넷과 켜짐 판정 조회, 옛 로스터 라우트의 거절, Chat 의 거절.

`require_human` 의 정책 셋은 `test_approval_human.py` 의 표가 잰다(새 쓰기 넷을 그 표에 넣었다). 여기서는 HTTP 의 계약 —
왕복 · 낡은 판 409 · 빠진 판 400 · 없는 편 404 · 거절 문구 — 과, 덮개 함수가 없는 이 판(AP1)에서 화면이 읽는 판정의 모양을 잰다.
"""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from backend import harness_capabilities as caps, roster
from backend.main import create_app

from _agent_specs import body, make_world


@pytest.fixture
def client(tmp_path, monkeypatch):
    make_world(tmp_path, monkeypatch)
    with TestClient(create_app()) as c:
        yield c


def test_create_read_update_undo_and_delete_over_http(client):
    made = client.post("/api/registry/agent-specs", json=body(harness={"effort": "high"}))
    assert made.status_code == 200, made.text
    aid, revision = made.json()["agent"]["id"], made.json()["revision"]
    assert (aid, revision) == ("personal_assistant", 1)
    assert client.get(f"/api/registry/agent-specs/{aid}").json() == made.json()
    updated = client.put(f"/api/registry/agent-specs/{aid}", json={**body(persona="Second."), "base_revision": 1})
    assert updated.status_code == 200 and updated.json()["revision"] == 2
    stale = client.put(f"/api/registry/agent-specs/{aid}", json={**body(), "base_revision": 1})
    assert stale.status_code == 409 and "changed" in stale.json()["detail"]
    missing = client.put(f"/api/registry/agent-specs/{aid}", json=body())
    assert missing.status_code == 400 and "base_revision is required" in missing.json()["detail"]
    undone = client.post(f"/api/registry/agent-specs/{aid}/undo", json={"base_revision": 2})
    assert undone.status_code == 200 and (undone.json()["revision"], undone.json()["persona"]) == (3, "You are a careful assistant.")
    assert client.delete(f"/api/registry/agent-specs/{aid}").status_code == 400            # 판 없이 지우지 않는다
    assert client.delete(f"/api/registry/agent-specs/{aid}?base_revision=2").status_code == 409
    assert client.delete(f"/api/registry/agent-specs/{aid}?base_revision=3").json() == {"deleted": True, "id": aid}
    assert client.get(f"/api/registry/agent-specs/{aid}").status_code == 404
    assert client.put("/api/registry/agent-specs/nope", json={**body(), "base_revision": 1}).status_code == 404


def test_refusals_come_back_as_400_with_the_reason(client):
    refused = client.post("/api/registry/agent-specs", json={**body(), "id": "mine"})
    assert refused.status_code == 400 and "Nabla chooses the id from the name" in refused.json()["detail"]
    refused = client.post("/api/registry/agent-specs", json=body(engine={"model_id": "claude-code", "command": "claude"}))
    assert refused.status_code == 400 and "engine takes model_id and submodel only" in refused.json()["detail"]
    installed = client.put("/api/registry/agent-specs/claude", json={**body(), "base_revision": 0})
    assert installed.status_code == 400 and "is an installed agent" in installed.json()["detail"]
    assert client.get("/api/registry/agent-specs/claude").status_code == 404


def test_the_old_roster_routes_do_not_write_studio_agents(client):
    made = client.post("/api/registry/agent-specs", json=body()).json()
    aid = made["agent"]["id"]
    current = client.get(f"/api/registry/roster/{aid}").json()
    again = client.post("/api/registry/roster", json={**current, "name": "Renamed behind the door"})
    assert again.status_code == 400 and "edit it there" in again.json()["detail"]
    assert client.delete(f"/api/registry/roster/{aid}").status_code == 400
    attach = client.post(f"/api/registry/roster/{aid}/repository-attachments",
                         json={"base_version": current["base_version"], "field": "evals", "value": "x"})
    assert attach.status_code == 400
    assert roster.get_agent(aid)["name"] == "Personal assistant"


def test_an_agent_run_refuses_a_studio_agent_that_cannot_run_on_this_version(client, monkeypatch):
    aid = client.post("/api/registry/agent-specs", json=body()).json()["agent"]["id"]
    monkeypatch.setattr(caps, "OVERLAY_HARNESSES", frozenset())          # 이 판(AP1)에는 덮개 함수가 없다
    refused = client.post("/api/runs", json={"query": "hello", "agent": {"id": aid}})
    assert refused.status_code == 400
    assert refused.json()["detail"] == f"Agent '{aid}' can't run: Claude Code: Not available on this version"


def test_the_capability_view_is_what_the_screen_reads(client, monkeypatch):
    monkeypatch.setattr(caps, "OVERLAY_HARNESSES", frozenset())
    view = client.get("/api/registry/harness-capabilities").json()["harnesses"]
    assert [h["id"] for h in view] == list(caps.HARNESSES)
    by_id = {h["id"]: h for h in view}
    assert by_id["claude"]["unavailable"] == caps.NOT_AVAILABLE
    assert by_id["antigravity"]["unavailable"] == caps.NOT_AVAILABLE
    agy = {f["id"]: f for f in by_id["antigravity"]["fields"]}
    assert agy["model"] == {**agy["model"], "status": "D", "enabled": False, "reason": caps.NOT_VERIFIED}
    assert agy["mcp"]["status"] == "P" and agy["mcp"]["enabled"] is False
    claude = {f["id"]: f for f in by_id["claude"]["fields"]}
    assert [f["id"] for f in by_id["claude"]["fields"]] == list(caps.FIELD_IDS)
    assert claude["model"]["enabled"] is True and claude["model"]["status"] == "D"   # 이 세계의 행렬은 Claude 칸을 쟀다
    assert claude["model"]["source_url"].startswith("https://code.claude.com/")
    codex = {f["id"]: f for f in by_id["codex"]["fields"]}
    assert codex["model"] == {**codex["model"], "enabled": False, "reason": caps.NOT_VERIFIED}
    assert codex["hooks"]["reason"] == "Codex reads hooks only from your account folder — Nabla won't edit them"

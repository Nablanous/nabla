"""채팅 엔진 에이전트의 팀 실행 요청(계약 4.6, D655)과 Nabla 의 종량 비용 문(Nebula N1 design §6.4 - 모두 밀폐).

엔진의 요청은 D472 의 실행 요청 Task 그대로라 Task 의 비용 문(`tasks.COST_DOOR`)을 쓰기 전에 지난다: 상한을 구할 수 없는 종량 팀은 아무것도 쓰기 전에 422 이고, 구할 수
있으면 요청이 비용 승인도 기다린다. 사람의 보통 승인은 비용 승인 전에는 409 이고, 브라우저 세션의 비용 승인 한 번이 그 run 을 시작한다(D320 그대로 - 엔진 턴의 D649 는 팀에
걸리지 않는다). `test_spend_gate_run_requests.py` 의 세계를 줄여 다시 쓴다.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime, timezone

import pytest
from starlette.testclient import TestClient

from backend import connection_keys, spend_gate as gate, spend_ledger as ledger, storage, tasks
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _chat_engine_world import engine_connection
from _spend_helpers import agent_doc, evidence_row, install, paid_entry

pytestmark = [pytest.mark.no_api_auth, pytest.mark.spend_gate]

CONN = "chat-engine"
LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
ENTRY = paid_entry(max_tokens=1000)
TEAM = "paid-review"
THREAD = "645a16f7-8041-4811-a71a-737bc359317d"
T0 = datetime(2026, 10, 10, 9, 0, 0, tzinfo=timezone.utc)


def token() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    install(tmp_path, entries=[ENTRY], agents=[agent_doc("paid-agent")], evidence=[evidence_row(ENTRY)])
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_SPEND_GATE", "on")
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    started: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        started.append({"struct": struct, "query": query, "mode": mode, **kwargs})
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    monkeypatch.setattr(tasks, "_now", lambda: T0.isoformat(timespec="seconds").replace("+00:00", "Z"))
    return type("Hub", (), {"root": tmp_path, "started": started})()


@pytest.fixture
def client(hub):
    with TestClient(create_app(), **LOCAL) as c:
        yield c


@pytest.fixture
def key(hub, client):
    """엔진 연결 + 그 열쇠, 그리고 사람이 그 연결에 허락한 종량 에이전트의 팀 하나."""
    issued = engine_connection()
    storage.save_structure({"meta": {"id": TEAM, "name": "Paid review", "version": 1, "status": "draft"},
                            "graph": {"nodes": [{"id": "reviewer", "agent_ref": "paid-agent", "role": {"title": "Reviewer"},
                                                 "role_prompt": "Review the work and report."}], "edges": [], "final_output": "reviewer"},
                            "policy": {}})
    conn = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {"kind": "local", "service": "other", "can": conn["can"], "allow": {"teams": [TEAM], "max_permission": "plan"}})
    return issued


def ask(client, key):
    return client.post(f"/api/connections/{CONN}/engine/teams/{TEAM}/run-requests", headers={connection_keys.HEADER: key},
                       json={"threadId": THREAD, "agentId": "basic:claudeAgent", "query": "Check the leads", "workspace": None, "permission": "plan"})


def status_of(client, key, request_id):
    return client.get(f"/api/connections/{CONN}/engine/run-requests/{request_id}", headers={connection_keys.HEADER: key},
                      params={"threadId": THREAD, "agentId": "basic:claudeAgent"})


def test_a_paid_team_whose_cap_cannot_be_proved_is_refused_before_anything_is_written(hub, client, key):
    install(hub.root, evidence=[])
    reply = ask(client, key)
    assert reply.status_code == 422, reply.text
    assert reply.json()["error"]["code"] == "cost_bound_unavailable" and reply.json()["error"]["hint"]
    assert tasks.list_tasks(connection=CONN) == [] and gate.list_approvals() == [] and hub.started == []


def test_a_paid_team_request_waits_for_a_cost_approval_and_one_session_press_starts_it(hub, client, key):
    reply = ask(client, key)
    assert reply.status_code == 200, reply.text
    request_id = reply.json()["requestId"]
    assert reply.json()["status"] == "pending_approval"
    cards = [card for card in client.get("/api/spend/approvals", headers=token()).json()["approvals"] if card["scope"] == "task"]
    assert len(cards) == 1 and cards[0]["state"] == "pending" and cards[0]["task"]["id"] == request_id and cards[0]["task"]["source"] == "run_request"
    plain = client.post(f"/api/tasks/{request_id}/approve", headers=person(client), json={})
    assert plain.status_code == 409 and "cost approval" in plain.json()["detail"] and hub.started == []
    assert status_of(client, key, request_id).json()["status"] == "pending_approval"
    done = client.post(f"/api/spend/approvals/{cards[0]['approval_id']}/approve", headers=person(client), json={"approved_usd": 1.5})
    assert done.status_code == 200, done.text
    [started] = hub.started
    assert started["origin"]["task_id"] == request_id and ledger.status(cards[0]["approval_id"])["R"] == 1500
    decided = status_of(client, key, request_id).json()
    assert decided["status"] == "approved" and decided["runId"] == started["run_id"]

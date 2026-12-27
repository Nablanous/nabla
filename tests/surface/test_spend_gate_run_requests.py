"""personal 연결의 팀 실행 요청(D472)과 종량 비용 문 (Nebula N1 design §6.4 의 ⑫, 모두 밀폐).

personal 연결이 자기 초안 팀의 실행을 청하면 비서가 제 대화에서 먼저 묻고 답이 오면 곧바로 돈다(D763). 그 팀이 종량 API 에이전트를 쓰면 묻는 대신 같은 요청이 **비용 승인**도 기다린다 -
상한을 구할 수 없으면 쓰기 전에 거절, 구할 수 있으면 비용 대기(접수증에는 견적 · 하루 합계가 없다). 사람이 Inbox 의 비용 승인 카드에서 누르는 한 번이 실행의 승인이기도 하다 - 그 누름은 요청 때의
팀 판에 붙고 `share_result` 도 함께 싣는다. 이 파일은 `test_personal_team_runs.py` 의 도우미 일부를 줄여 다시 쓴다.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from backend import connection_keys, reports, spend_gate as gate, spend_ledger as ledger, tasks, team_drafts
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _spend_helpers import Clock, agent_doc, evidence_row, install, paid_entry
from _optional import needs_seed_roster

pytestmark = [pytest.mark.no_api_auth, pytest.mark.spend_gate]

A = "conn-a"
ENTRY = paid_entry(max_tokens=1000)
T0 = datetime(2026, 10, 10, 9, 0, 0, tzinfo=timezone.utc)
RECEIPT_KEYS = {"id", "connection", "source", "assignee", "status", "approval", "permission", "workspace_ref", "expires_at", "created_at", "updated_at",
                "team_version", "squad_version"}


def token() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


class TaskClock:
    """`tasks._now` 와 장부 시계를 한꺼번에 움직이는 시계 - Task 의 만료와 승인의 기한이 같은 시각을 본다."""

    def __init__(self, at: datetime):
        self.at = at
        self.ledger = Clock(2026, 10, 10, 18, 0, 0)

    def __call__(self) -> str:
        return self.at.isoformat(timespec="seconds").replace("+00:00", "Z")

    def advance(self, **delta) -> None:
        self.at += timedelta(**delta)
        self.ledger.advance(**delta)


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
    clock = TaskClock(T0)
    monkeypatch.setattr(tasks, "_now", clock)
    monkeypatch.setattr(ledger, "clock", clock.ledger)
    return type("Hub", (), {"root": tmp_path, "started": started, "clock": clock})()


@pytest.fixture
def client(hub):
    with TestClient(create_app()) as c:
        yield c


def team_doc(agent="paid-agent", prompt="Review the work and report.") -> dict:
    return {"meta": {"name": "Reviewer"}, "graph": {"nodes": [{"id": "reviewer", "agent_ref": agent, "role": {"title": "Reviewer"}, "role_prompt": prompt}],
                                                   "edges": [], "final_output": "reviewer"}, "policy": {}}


@pytest.fixture
def bot(hub, client):
    tasks.put_connection(A, {"kind": "personal", "service": "grok-bot", "can": {"team_drafts": True},
                             "allow": {"agents": ["paid-agent"], "teams": [], "workspace_roots": [], "max_permission": "plan"}})
    reports.put_agent(f"{A}-bot", {"name": "Grok Bot (ops)", "service": "grok-bot", "connection": A,
                                   "duties": [{"id": "daily-leads", "title": "Daily leads", "instructions": "Find five leads.", "cadence": "P1D", "expected_at": "09:00"}]},
                      now=T0)
    key = client.post(f"/api/connections/{A}/key", headers=token()).json()["key"]
    return key


def save(prompt="Review the work and report.", request_id="save-1", team_id=None, base_version=None) -> tuple[str, str]:
    payload = {"request_id": request_id, "team": team_doc(prompt=prompt)}
    if team_id:
        payload.update(team_id=team_id, base_version=base_version)
    saved = team_drafts.save(tasks.get_connection(A), payload)
    return saved["team_id"], saved["base_version"]


def ask(client, key, team_id, request_id="run-1", **more):
    return client.post(f"/api/connections/{A}/teams/{team_id}/run-requests", headers={connection_keys.HEADER: key},
                       json={"request_id": request_id, "task": "Check the leads", **more})


def cost_card(client):
    cards = client.get("/api/spend/approvals", headers=token()).json()["approvals"]
    return [c for c in cards if c["scope"] == "task"]


def test_a_paid_team_whose_cap_cannot_be_proved_is_refused_before_anything_is_written(hub, client, bot):
    install(hub.root, evidence=[])
    team_id, _ = save()
    reply = ask(client, bot, team_id)
    assert reply.status_code == 422 and reply.json()["code"] == "cost_bound_unavailable" and reply.json()["reason"] == "output_cap"
    assert list((hub.root / "inbox" / "tasks").glob("task_*.json")) == [] and gate.list_approvals() == [] and hub.started == []


def test_a_paid_team_run_request_waits_for_a_cost_approval_and_the_receipt_carries_no_amounts(hub, client, bot):
    team_id, version = save()
    reply = ask(client, bot, team_id)
    assert reply.status_code == 200, reply.text
    receipt = reply.json()
    assert set(receipt) == RECEIPT_KEYS | {"execution", "report_line"} and receipt["approval"] == {"state": "pending"}      # 접수증이다 - 견적 · 하루 합계 · 비용 칸이 없다
    assert receipt["status"] == "requested" and "paid-agent" in receipt["execution"]["agent"] and "$" not in reply.text          # 비서가 사람에게 말할 에이전트 · 모델뿐이다
    assert receipt["team_version"] == receipt["squad_version"] == version
    assert receipt["assignee"] == {"team_id": team_id, "squad_id": team_id}
    assert "cost" not in receipt and "estimate" not in receipt and "daily" not in receipt
    cards = cost_card(client)
    assert len(cards) == 1 and cards[0]["state"] == "pending" and cards[0]["task"]["source"] == "run_request" and cards[0]["task"]["id"] == receipt["id"]
    assert hub.started == [] and ledger.today_summary()["reserved_usd_milli"] == 0
    replay = ask(client, bot, team_id)                                                                    # 같은 request_id 는 같은 요청이다
    assert replay.status_code == 200 and replay.json()["id"] == receipt["id"] and len(gate.list_approvals()) == 1


def test_the_plain_approval_of_a_paid_run_request_is_a_409_even_with_a_session(hub, client, bot):
    team_id, _ = save()
    task_id = ask(client, bot, team_id).json()["id"]
    plain = client.post(f"/api/tasks/{task_id}/approve", headers=person(client), json={})
    assert plain.status_code == 409 and "cost approval" in plain.json()["detail"] and hub.started == []


def test_a_cost_approval_starts_the_run_at_the_requested_team_version_and_records_the_share_choice(hub, client, bot):
    team_id, base = save()
    task_id = ask(client, bot, team_id).json()["id"]
    aid = cost_card(client)[0]["approval_id"]
    done = client.post(f"/api/spend/approvals/{aid}/approve", headers=person(client), json={"approved_usd": 1.5, "share_result": False})
    assert done.status_code == 200, done.text
    stored = tasks.read_task(task_id)
    assert stored["status"] == "running" and stored["share_result"] is False and stored["team_version"] == base and len(hub.started) == 1
    assert gate.read_approval(aid)["state"] == "approved" and ledger.status(aid)["R"] == 1500
    assert done.json()["cost"]["state"] == "approved"


def test_a_session_is_required_for_the_cost_approval_of_a_run_request_under_every_policy(hub, client, bot):
    team_id, _ = save()
    ask(client, bot, team_id)
    aid = cost_card(client)[0]["approval_id"]
    for headers in (token(), {connection_keys.HEADER: bot}):
        reply = client.post(f"/api/spend/approvals/{aid}/approve", headers=headers, json={"approved_usd": 1.0})
        assert reply.status_code == 403, reply.text
    assert gate.read_approval(aid)["state"] == "pending" and hub.started == []


def test_a_team_that_changed_after_the_request_is_not_started_and_its_approval_is_released(hub, client, bot):
    team_id, base = save()
    task_id = ask(client, bot, team_id).json()["id"]
    aid = cost_card(client)[0]["approval_id"]
    save(prompt="A different instruction", request_id="save-2", team_id=team_id, base_version=base)      # 에이전트가 팀을 다시 저장했다
    refused = client.post(f"/api/spend/approvals/{aid}/approve", headers=person(client), json={"approved_usd": 1.0})
    assert refused.status_code == 409 and refused.json()["detail"] == "This team changed after the run was requested. Ask the agent to request it again"
    assert hub.started == [] and ledger.today_summary()["reserved_usd_milli"] == 0                       # 시작 0 · 걸린 몫 0
    closed = tasks.read_task(task_id)
    assert gate.read_approval(aid)["state"] == "withdrawn" and closed["status"] == "withdrawn" and closed["approval"]["reason"] == "team_changed"
    again = client.post(f"/api/spend/approvals/{aid}/approve", headers=person(client), json={"approved_usd": 1.0})
    assert again.status_code == 409 and hub.started == []                                                 # 닫힌 승인은 다시 눌리지 않는다


def test_a_request_nobody_approved_in_a_day_expires_and_frees_everything(hub, client, bot):
    team_id, _ = save()
    task_id = ask(client, bot, team_id).json()["id"]
    aid = cost_card(client)[0]["approval_id"]
    hub.clock.advance(hours=25)
    late = client.post(f"/api/spend/approvals/{aid}/approve", headers=person(client), json={"approved_usd": 1.0})
    assert late.status_code == 409 and hub.started == []
    assert gate.read_approval(aid)["state"] == "expired" and tasks.read_task(task_id)["status"] == "withdrawn"
    assert ledger.today_summary()["reserved_usd_milli"] == 0


def test_rejecting_the_cost_card_rejects_the_run_request_and_the_agent_sees_the_comment(hub, client, bot):
    team_id, _ = save()
    task_id = ask(client, bot, team_id).json()["id"]
    aid = cost_card(client)[0]["approval_id"]
    done = client.post(f"/api/spend/approvals/{aid}/reject", headers=person(client), json={"comment": "Too expensive today"})
    assert done.status_code == 200 and done.json()["task"]["status"] == "rejected"
    assert tasks.read_task(task_id)["status"] == "rejected" and gate.read_approval(aid)["state"] == "denied" and hub.started == []


@needs_seed_roster
def test_a_free_team_is_asked_about_in_the_bots_chat_and_never_meets_a_cost_approval(hub, client, bot, monkeypatch):
    """종량이 아닌 팀은 비서의 물음 하나다(D763) - 비용 승인도 Nabla 의 승인 카드도 없이 답이 곧바로 run 을 만든다."""
    from backend.accounts import identity

    monkeypatch.setattr(identity, "status", lambda vendor, folder=None, **kw: {"logged_in": True, "auth_method": "claude.ai", "plan": "max", "email": None, "org": None})
    tasks.put_connection(A, {**tasks.get_connection(A), "allow": {"agents": ["claude"], "teams": [], "workspace_roots": [], "max_permission": "plan"}})
    team = team_drafts.save(tasks.get_connection(A), {"request_id": "save-claude", "team": team_doc(agent="claude")})
    asked = ask(client, bot, team["team_id"]).json()
    assert asked["status"] == "confirmation_required" and hub.started == []
    done = ask(client, bot, team["team_id"], confirmation_id=asked["confirmation_id"])
    assert done.status_code == 200 and done.json()["status"] == "running" and len(hub.started) == 1
    assert gate.list_approvals() == [] and "cost" not in tasks.read_task(done.json()["id"])


def test_a_paid_team_is_decided_once_on_its_cost_card_and_not_asked_about_in_the_chat_as_well(hub, client, bot):
    """사람은 한 번만 답한다(D763) - 비용 카드가 그 실행의 승인이라 비서는 묻지 않는다. 이미 답을 실어 왔어도(그 사이 유료가 됐다) 비용은 카드에서 정한다."""
    from backend import pa_confirmation

    team_id, _ = save()
    first = ask(client, bot, team_id).json()
    assert first["status"] == "requested" and "question" not in first and "pa_confirmation" not in tasks.read_task(first["id"])
    assert len(cost_card(client)) == 1 and hub.started == []

    conn = tasks.get_connection(A)
    with pytest.raises(pa_confirmation.ConfirmationRequired) as asked:                # 유료가 되기 전에 물어 둔 답
        pa_confirmation.enforce_pa_gate(conn, tool="request_team_run", args_for_hash={
            "team_id": team_id, "team_version": team_drafts.current_version(team_id), "task": "Check the leads", "context": "",
            "completion_criteria": [], "workspace": None, "permission": "plan"},
            execution=pa_confirmation.resolve_task_execution(tasks.read_task(first["id"])))
    second = ask(client, bot, team_id, request_id="run-2", confirmation_id=asked.value.response["confirmation_id"])
    assert second.status_code == 200 and second.json()["status"] == "requested", second.text
    assert len(cost_card(client)) == 2 and hub.started == []

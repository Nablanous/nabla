"""`/api/spend/*` 의 읽기 계약 - Inbox 의 비용 승인 카드와 Settings 의 Spend 가 읽는 모양 (Nebula N1 design §6.4 · §6.8, 모두 밀폐).

쓰기(승인 · 거절 · 정책 · 과금 선언)의 자격은 `test_spend_gate_auth.py`, 흐름은 `test_spend_gate_tasks.py` 가 잰다. 여기서는 화면이 기대는 칸을 잠근다: 카드의 제안 최대 지출 · 만료 · 시작 전 표지 ·
Task 요약, 정책의 범위, 오늘의 합계, 열린 목록의 거름, 정책 바꿈의 미리보기와 확정.
"""
from __future__ import annotations

import os
import shutil
from datetime import timedelta

import pytest
from starlette.testclient import TestClient

from backend import spend_gate as gate
from backend import spend_ledger as ledger
from backend import tasks
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _spend_helpers import Clock, agent_doc, evidence_row, install, make_approval, paid_entry
from _optional import needs_seed_roster

pytestmark = [pytest.mark.no_api_auth, pytest.mark.spend_gate]

ENTRY = paid_entry(max_tokens=1000)
CONN = "local-bot"


def token() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    install(tmp_path, entries=[ENTRY], agents=[agent_doc("paid-agent")], evidence=[evidence_row(ENTRY)])
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_SPEND_GATE", "on")
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setattr(RunManager, "start", lambda self, struct, query, mode, **kw: (kw["reservation"].release(), kw["run_id"])[1])
    with TestClient(create_app()) as c:
        yield c


def delegate(client, rid="r-1"):
    tasks.put_connection(CONN, {"kind": "local", "service": "claude", "transport": "stdio",
                                "allow": {"agents": ["paid-agent"], "teams": [], "workspace_roots": [], "max_permission": "plan"}, "auto_accept": []})
    reply = client.post("/api/tasks", headers=token(), json={"connection": CONN, "request_id": rid, "agent_id": "paid-agent", "task": "Check the leads", "permission": "plan"})
    assert reply.status_code == 202, reply.text
    return reply.json()


def test_the_policy_view_carries_the_limits_the_form_needs(client):
    policy = client.get("/api/spend/policy", headers=token()).json()
    assert policy["daily_cap_usd"] == 5.0 and policy["cap_usd_milli"] == 5000 and policy["day_boundary"] == "local" and policy["boundaries"] == ["local", "utc"]
    assert policy["limits"] == {"daily_cap_usd": [0.0, 1000.0], "reapprove_growth_percent": [0, 500], "approval_ttl_hours": [1, 168], "nebula_session_budget_usd": [0.0, 2.0]}
    assert "This data folder only" in policy["scope"]
    assert {"reapprove_growth_percent", "approval_ttl_hours", "nebula_session_budget_usd"} <= set(policy)


def test_the_policy_can_be_saved_by_a_session_and_bad_values_are_400(client):
    cookie = person(client)
    saved = client.put("/api/spend/policy", headers=cookie, json={"daily_cap_usd": 8, "reapprove_growth_percent": 10, "approval_ttl_hours": 12,
                                                                    "nebula_session_budget_usd": 1.5, "day_boundary": "utc"})
    assert saved.status_code == 200 and saved.json()["policy"]["day_boundary"] == "utc" and saved.json()["cap_usd_milli"] == 8000 and saved.json()["shrunk_usd_milli"] == 0
    assert client.get("/api/spend/today", headers=token()).json()["cap_usd"] == 8.0
    for bad in ({"daily_cap_usd": 1001}, {"daily_cap_usd": -1}, {"approval_ttl_hours": 0}, {"approval_ttl_hours": 1.5}, {"nebula_session_budget_usd": 3},
                {"day_boundary": "mars"}, {"nope": 1}, {}):
        assert client.put("/api/spend/policy", headers=cookie, json=bad).status_code == 400, bad
    assert client.get("/api/spend/policy", headers=token()).json()["daily_cap_usd"] == 8


def test_lowering_the_cap_shrinks_live_approvals_newest_first_and_the_preview_shows_it_before_the_put(client):
    old = make_approval(scope="chat_session", approved_milli=3000, key="old")
    new = make_approval(scope="chat_session", approved_milli=1500, key="new")
    preview = client.post("/api/spend/policy/preview", headers=token(), json={"daily_cap_usd": 2.0}).json()
    assert preview["shrinks"][0]["approval_id"] == new["approval_id"] and preview["shrunk_usd_milli"] == 2500 and ledger.status(new["approval_id"])["R"] == 1500
    saved = client.put("/api/spend/policy", headers=person(client), json={"daily_cap_usd": 2.0}).json()
    assert saved["shrunk_usd_milli"] == 2500 and [s["approval_id"] for s in saved["shrinks"]] == [new["approval_id"], old["approval_id"]][:len(saved["shrinks"])]
    assert ledger.status(new["approval_id"])["state"] == "depleted" and ledger.status(old["approval_id"])["R"] == 2000


def test_today_reports_spent_reserved_and_remaining(client):
    make_approval(scope="chat_session", approved_milli=1200, key="a")
    today = client.get("/api/spend/today", headers=token()).json()
    assert today["cap_usd"] == 5.0 and today["reserved_usd"] == 1.2 and today["spent_usd"] == 0 and today["remaining_usd"] == 3.8
    assert today["remaining_usd_milli"] == 3800 and today["policy"]["daily_cap_usd"] == 5.0 and today["day"] == ledger.day_of(ledger.now())


def test_the_open_list_has_everything_the_card_draws(client):
    shown = delegate(client)
    cards = client.get("/api/spend/approvals", headers=token()).json()
    assert cards["daily"]["cap_usd"] == 5.0 and cards["policy"]["daily_cap_usd"] == 5.0
    card = next(c for c in cards["approvals"] if c["approval_id"] == shown["approval_id"])
    assert card["scope"] == "task" and card["state"] == "pending" and card["expired"] is False and card["not_started"] is False
    assert card["ledger"] == {"state": "never_reserved", "remaining_usd_milli": 0}
    assert card["suggested_max_usd_milli"] == min(gate.default_max_milli(card), 5000) > 0
    assert card["task"] == {"id": shown["task_id"], "status": "requested", "connection": CONN, "assignee": {"agent_id": "paid-agent"}, "task": "Check the leads",
                            "workspace": None, "permission": "plan", "source": card["task"]["source"], "has_run": False, "created_at": card["task"]["created_at"]}
    assert [p["role"] for p in card["pairs"]] == ["start"] and card["estimate"]["usd_milli"] > 0
    assert "Check the leads" not in str({k: v for k, v in card.items() if k != "task"})                         # 지시 본문은 카드의 `task` 칸에만 있다(절대 경로 · 결과는 없다)


def test_the_list_filters_by_state_and_scope_and_hides_diagnostics_by_default(client):
    delegate(client)
    done = make_approval(scope="chat_session", approved_milli=300, key="done")
    gate.close_approval(done["approval_id"], state="withdrawn", reason="x")
    live = make_approval(scope="node_chat", approved_milli=200, key="live")
    diagnostic = make_approval(scope="diagnostic", approved_milli=100, key="diag")
    default = client.get("/api/spend/approvals", headers=token()).json()["approvals"]
    ids = {c["approval_id"] for c in default}
    assert live["approval_id"] in ids and done["approval_id"] not in ids and any(c["scope"] == "task" for c in default)
    assert diagnostic["approval_id"] in ids                                                                       # 진단 승인은 일회용이라 화면이 거른다(서버는 열린 것을 그대로 준다)
    everything = {c["approval_id"] for c in client.get("/api/spend/approvals?state=all", headers=token()).json()["approvals"]}
    assert done["approval_id"] in everything
    only = client.get("/api/spend/approvals?scope=node_chat", headers=token()).json()["approvals"]
    assert [c["approval_id"] for c in only] == [live["approval_id"]]
    closed = client.get("/api/spend/approvals?state=withdrawn,denied", headers=token()).json()["approvals"]
    assert [c["approval_id"] for c in closed] == [done["approval_id"]]
    assert client.get("/api/spend/approvals?scope=bogus", headers=token()).status_code == 200


def test_an_expired_pending_approval_is_flagged_and_a_task_wait_is_swept_when_the_list_is_read(client, monkeypatch):
    clock = Clock(2026, 10, 20, 9, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    waiting = delegate(client)
    run_wait = gate.request_approval(scope="run", key="r", fingerprint="fp", items=[], estimate_doc={"usd_milli": 100})
    clock.advance(hours=30)
    listed = client.get("/api/spend/approvals", headers=token()).json()["approvals"]
    by_id = {c["approval_id"]: c for c in listed}
    assert by_id[run_wait["approval_id"]]["expired"] is True and by_id[run_wait["approval_id"]]["state"] == "pending"      # 대기 중인데 기한이 지났다 - 화면이 Approve 를 끈다
    assert waiting["approval_id"] not in by_id                                                                              # Task 의 대기는 읽는 김에 만료로 닫혔다
    assert gate.read_approval(waiting["approval_id"])["state"] == "expired" and tasks.read_task(waiting["task_id"])["status"] == "withdrawn"


def test_reading_the_list_closes_an_expired_conversation_budget_and_frees_what_it_held(client, monkeypatch):
    """기동 때 한 번뿐인 훑기로는 서버가 오래 떠 있는 사이 기한이 지난 대화 승인의 예약이 걸린 채 남는다(1회차 리뷰 P0 의 곁가지) - 읽는 김에 닫는다. 기한 지난 대기 승인은 그대로 보인다."""
    clock = Clock(2026, 10, 20, 9, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    budget = make_approval(scope="chat_session", approved_milli=1200, key="chat-a")
    clock.advance(hours=1)
    fresh = make_approval(scope="chat_session", approved_milli=300, key="chat-b")
    assert ledger.today_summary()["reserved_usd_milli"] == 1500
    clock.advance(hours=23, minutes=30)                                        # 다음 날 09:30 - 첫 승인(09:00 + 24시간)은 기한을 넘겼고 둘째(10:00 + 24시간)는 아직이다
    listed = {c["approval_id"] for c in client.get("/api/spend/approvals", headers=token()).json()["approvals"]}
    assert budget["approval_id"] not in listed and fresh["approval_id"] in listed
    closed = gate.read_approval(budget["approval_id"])
    assert closed["state"] == "expired" and ledger.status(budget["approval_id"], since=gate.since_day(budget) or None)["state"] == "released"
    assert gate.read_approval(fresh["approval_id"])["state"] == "approved"


def test_approving_with_another_amount_than_an_interrupted_press_reserved_is_a_409_that_names_the_reserved_amount(client):
    """끊긴 누름(장부 예약은 적혔고 승인 파일은 `pending`)을 다른 금액으로 다시 누르면 라우트는 409 `reservation_differs` 와 걸린 금액(`reserved_usd_milli`)을 돌려준다(PR #158 4회차 P1).
    카드는 그 문장을 그대로 보인다. 걸린 금액으로 다시 누르면 끝나고, 장부와 승인 파일의 금액은 같다."""
    waiting = make_approval(scope="chat_session", state="pending", entry=ENTRY, key="interrupted")
    aid = waiting["approval_id"]
    assert ledger.approve_reserve(aid, 700, since=gate.since_day(waiting) or None)["ok"]                    # 끊긴 누름이 남긴 예약
    cookie = person(client)
    refused = client.post(f"/api/spend/approvals/{aid}/approve", headers=cookie, json={"approved_usd": 0.01})
    body = refused.json()
    assert refused.status_code == 409 and body["code"] == "reservation_differs" and body["reserved_usd_milli"] == 700
    assert "0.7" in body["detail"] and "reject" in body["detail"].lower()                                    # 걸린 금액과 갈 길(같은 금액으로 승인하거나 거절)을 말한다
    assert gate.read_approval(aid)["state"] == "pending" and ledger.status(aid)["state"] == "live" and ledger.status(aid)["R"] == 700
    done = client.post(f"/api/spend/approvals/{aid}/approve", headers=cookie, json={"approved_usd": 0.7})
    assert done.status_code == 200 and done.json()["state"] == "approved" and done.json()["approved_usd_milli"] == 700
    assert gate.read_approval(aid)["approved_usd_milli"] == 700 and ledger.status(aid)["R"] == 700 and ledger.today_summary()["reserved_usd_milli"] == 700


@needs_seed_roster
def test_the_agents_view_names_each_agents_class_and_declaration(client):
    listed = {a["agent_id"]: a for a in client.get("/api/spend/agents", headers=token()).json()["agents"]}
    assert listed["paid-agent"]["billing"] == {"class": "metered", "basis": "api_row"} and listed["paid-agent"]["declared"] is None
    assert listed["codex"]["billing"] == {"class": "metered", "basis": "unknown"} and listed["codex"]["harness"] == "codex"
    assert all(set(a) == {"agent_id", "name", "billing", "declared", "harness", "ask", "measure"} for a in listed.values())
    # 잴 것은 Nabla 가 요청을 직접 보내는 종량 모델뿐이다
    assert [m["name"] for m in listed["paid-agent"]["measure"]] == [None] and listed["codex"]["measure"] == []
    assert listed["codex"]["ask"] == "codex" and listed["paid-agent"]["ask"] is None      # 종량이라고 아는 것은 묻지 않는다


@needs_seed_roster
def test_one_agent_is_judged_as_a_start_would_and_the_rest_are_not_asked_about(client, monkeypatch):
    seen = []
    real = gate.classify_pair
    monkeypatch.setattr(gate, "classify_pair", lambda pair, entry, **kw: seen.append((pair["agent_id"], kw)) or real(pair, entry, **kw))
    rows = client.get("/api/spend/agents?agent=codex", headers=token()).json()["agents"]
    assert [r["agent_id"] for r in rows] == ["codex"] and seen == [("codex", {"cached_only": False})]
    assert client.get("/api/spend/agents?agent=nobody", headers=token()).json() == {"agents": []}

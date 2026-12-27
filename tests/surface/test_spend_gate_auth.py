"""비용 승인의 자격 - 브라우저 세션만이다 (Nebula N1 design §6.4 의 7, 모두 밀폐).

승인 정책이 Off 일 때 `require_human` 은 전역 토큰과 tailnet 신원도 통과시킨다. 비용 승인은 그 문을 쓰지 않는다 - 개인 에이전트(토큰을 쥔 로컬 프로세스 · MCP 연결 · 연결 열쇠)가 자기 요청의 비용을
스스로 승인하거나 하루 상한을 올리는 길이 없어야 하기 때문이다. 이 파일은 실제 대기 승인 하나를 두고 세 자격(토큰 · 연결 열쇠 · 브라우저 세션)을 세 정책(none · auto · all)에서 모두 눌러 본다.
"""
from __future__ import annotations

import os
import shutil

import pytest
from starlette.testclient import TestClient

from backend import api_auth, approval_policy, atomic_io, connection_keys, spend_diagnostic, spend_gate as gate, spend_ledger as ledger, storage, tasks
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _spend_helpers import agent_doc, endpoint_agent_doc, evidence_row, install, paid_entry

pytestmark = [pytest.mark.no_api_auth, pytest.mark.spend_gate]

CONN = "local-bot"
ENTRY = paid_entry(max_tokens=1000)


def token() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def policy(mode: str) -> None:
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


@pytest.fixture
def started(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    install(tmp_path, entries=[ENTRY], agents=[agent_doc("paid-agent")], evidence=[evidence_row(ENTRY)])
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_SPEND_GATE", "on")
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    calls: list[dict] = []

    def fake_start(self, struct, query, mode, **kwargs):
        calls.append({"query": query})
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", fake_start)
    return calls


@pytest.fixture
def client(started):
    with TestClient(create_app()) as c:
        yield c


def waiting_task(client) -> tuple[str, str]:
    tasks.put_connection(CONN, {"kind": "local", "service": "claude", "transport": "stdio",
                                "allow": {"agents": ["paid-agent"], "teams": [], "workspace_roots": [], "max_permission": "plan"}, "auto_accept": []})
    body = {"connection": CONN, "request_id": "r-1", "agent_id": "paid-agent", "task": "Check the leads", "permission": "plan"}
    reply = client.post("/api/tasks", json=body, headers=token())
    assert reply.status_code == 202, reply.text
    return reply.json()["task_id"], reply.json()["approval_id"]


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_a_token_can_never_approve_a_cost_and_a_session_always_can(client, started, mode):
    policy(mode)
    task_id, aid = waiting_task(client)
    refused = client.post(f"/api/spend/approvals/{aid}/approve", headers=token(), json={"approved_usd": 1.0})
    assert refused.status_code == 403 and refused.json()["needs"] == "session"                      # Off 에서도 토큰은 이 문을 못 지난다
    assert gate.read_approval(aid)["state"] == "pending" and started == [] and ledger.today_summary()["reserved_usd_milli"] == 0
    denied = client.post(f"/api/spend/approvals/{aid}/reject", headers=token(), json={})
    assert denied.status_code == 403 and gate.read_approval(aid)["state"] == "pending"
    ok = client.post(f"/api/spend/approvals/{aid}/approve", headers=person(client), json={"approved_usd": 1.0})
    assert ok.status_code == 200 and ok.json()["status"] == "running" and len(started) == 1


def test_the_plain_task_approval_with_a_token_cannot_start_it_either(client, started):
    policy("none")                                                                                    # 정책이 Off 라 토큰이 지나는 문이어도
    task_id, aid = waiting_task(client)
    reply = client.post(f"/api/tasks/{task_id}/approve", headers=token(), json={})
    assert reply.status_code == 409 and "cost approval" in reply.json()["detail"] and started == []   # 비용 승인이 눌리기 전에는 시작하지 못한다


def test_a_connection_key_cannot_approve_reject_or_change_the_policy(client, started):
    policy("none")
    task_id, aid = waiting_task(client)
    key = client.post(f"/api/connections/{CONN}/key", headers=token()).json()["key"]
    header = {connection_keys.HEADER: key}
    for method, path in (("POST", f"/api/spend/approvals/{aid}/approve"), ("POST", f"/api/spend/approvals/{aid}/reject"),
                         ("PUT", "/api/spend/policy"), ("PUT", "/api/spend/billing/paid-agent"), ("POST", "/api/spend/bounds"), ("GET", "/api/spend/approvals"), ("GET", "/api/spend/today")):
        reply = client.request(method, path, headers=header, json={"daily_cap_usd": 1000} if method == "PUT" else {})
        assert reply.status_code == 403, (method, path, reply.status_code)                            # 열쇠의 허용표 밖이다 - 읽기도 못 한다
    assert gate.read_approval(aid)["state"] == "pending" and ledger.load_policy()["daily_cap_usd"] == 5.0 and started == []


def test_a_token_cannot_raise_the_cap_or_declare_billing_but_a_session_can(client):
    policy("none")
    assert client.put("/api/spend/policy", headers=token(), json={"daily_cap_usd": 1000}).status_code == 403
    assert client.put("/api/spend/billing/paid-agent", headers=token(), json={"billing": "subscription"}).status_code == 403
    assert ledger.load_policy()["daily_cap_usd"] == 5.0
    ok = client.put("/api/spend/policy", headers=person(client), json={"daily_cap_usd": 7.5})
    assert ok.status_code == 200 and ok.json()["policy"]["daily_cap_usd"] == 7.5 and ledger.load_policy()["daily_cap_usd"] == 7.5
    # 읽기는 일반 인증이면 된다
    assert client.get("/api/spend/policy", headers=token()).status_code == 200 and client.get("/api/spend/today", headers=token()).status_code == 200


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_only_a_browser_session_saves_a_measured_cap(client, tmp_path, mode):
    """상한 증거는 유료 모델의 시작을 여는 조건 하나다 - 토큰 · 연결 열쇠를 쥔 에이전트가 스스로 더하지 못한다(D835)."""
    policy(mode)
    install(tmp_path, evidence=[])
    tasks.put_connection(CONN, {"kind": "local", "service": "claude", "transport": "stdio",
                                "allow": {"agents": ["paid-agent"], "teams": [], "workspace_roots": [], "max_permission": "plan"}, "auto_accept": []})
    key = client.post(f"/api/connections/{CONN}/key", headers=token() if mode == "none" else person(client)).json()["key"]
    body = {"measurement": spend_diagnostic._remember(evidence_row(ENTRY))}                            # 세션이면 그대로 저장되는 번호다
    client.cookies.clear()
    assert client.post("/api/spend/bounds", json=body).status_code == 401
    refused = client.post("/api/spend/bounds", headers=token(), json=body)
    assert refused.status_code == 403 and refused.json()["needs"] == "session"
    assert client.post("/api/spend/bounds", headers={connection_keys.HEADER: key}, json=body).status_code == 403
    assert gate.load_bounds() == []
    assert client.post("/api/spend/bounds", headers=person(client), json=body).status_code == 200 and gate.load_bounds() == [evidence_row(ENTRY)]


def test_a_billing_declaration_is_written_by_a_session_and_cannot_lower_proven_metered_billing(client):
    policy("none")
    cookie = person(client)
    reply = client.put("/api/spend/billing/paid-agent", headers=cookie, json={"billing": "subscription"})
    assert reply.status_code == 200 and reply.json() == {"agent_id": "paid-agent", "billing": "subscription", "where": "account"}
    listed = {a["agent_id"]: a for a in client.get("/api/spend/agents", headers=token()).json()["agents"]}
    assert listed["paid-agent"]["declared"] == "subscription" and listed["paid-agent"]["billing"]["class"] == "metered"      # API 행의 증거가 이긴다
    assert client.put("/api/spend/billing/paid-agent", headers=cookie, json={"billing": "free"}).status_code == 400
    assert client.put("/api/spend/billing/paid-agent", headers=cookie, json={"billing": None}).status_code == 200
    assert client.put("/api/spend/billing/nobody", headers=cookie, json={"billing": "local"}).status_code == 404
    assert next(a for a in client.get("/api/spend/agents", headers=token()).json()["agents"] if a["agent_id"] == "paid-agent")["declared"] is None


def test_a_billing_declaration_cannot_lower_a_catalog_metered_cli_row_either(client, tmp_path):
    """API 행만이 아니다 - 카탈로그가 종량으로 확인한 CLI 행(Claude Code 를 API 키 끝점에 향하게 한 행)도 선언이 낮추지 못한다(PR #166 리뷰 P1). 선언은 적히지만 분류는 종량이다."""
    policy("none")
    install(tmp_path, agents=[endpoint_agent_doc("endpoint-agent")])
    cookie = person(client)
    for billing in ("subscription", "local"):
        reply = client.put("/api/spend/billing/endpoint-agent", headers=cookie, json={"billing": billing})
        assert reply.status_code == 200 and reply.json() == {"agent_id": "endpoint-agent", "billing": billing, "where": "account"}
        listed = {a["agent_id"]: a for a in client.get("/api/spend/agents", headers=token()).json()["agents"]}
        assert listed["endpoint-agent"]["declared"] == billing and listed["endpoint-agent"]["billing"] == {"class": "metered", "basis": "catalog"}


def test_the_policy_preview_never_writes(client):
    cookie = person(client)
    task_id, aid = waiting_task(client)
    client.post(f"/api/spend/approvals/{aid}/approve", headers=cookie, json={"approved_usd": 4.0})
    before = ledger.today_summary()
    preview = client.post("/api/spend/policy/preview", headers=token(), json={"daily_cap_usd": 1.0}).json()
    assert preview["was_usd_milli"] == 5000 and preview["cap_usd_milli"] == 1000 and preview["shrunk_usd_milli"] == 3000
    assert [s["approval_id"] for s in preview["shrinks"]] == [aid]
    assert ledger.load_policy()["daily_cap_usd"] == 5.0 and ledger.today_summary() == before
    assert client.post("/api/spend/policy/preview", headers=token(), json={"daily_cap_usd": -1}).status_code == 400

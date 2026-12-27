"""도구 승인 API의 사람 확인·노드 키 범위와 대기 run 조회."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from backend import approval_policy, atomic_io
from backend.main import create_app

pytestmark = [pytest.mark.no_api_auth, pytest.mark.approval_tools]
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BEARER = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "auto"})
    with TestClient(create_app()) as client:
        yield client


def create(client, headers=BEARER, action=None):
    return client.post("/api/approvals", headers=headers,
                       json={"action": action or {"source": "mcp", "tool": "delete_file"}, "node": "worker"})


def test_allow_needs_browser_session_and_deny_accepts_token(client):
    first = create(client).json()
    ident = first["id"]
    assert first["state"] == "pending"
    assert client.get("/api/approvals", headers=BEARER).json()[0]["id"] == ident
    assert client.get("/api/approvals/" + ident).status_code == 401
    path = "/api/approvals/" + ident + "/allow"
    assert client.post(path, headers=BEARER).status_code == 403
    client.post("/api/auth/login", json={"token": TOKEN})
    assert client.post(path, headers=BEARER).status_code == 403
    result = client.post(path)
    assert result.status_code == 200
    assert result.json()["state"] == "allowed"
    assert result.json()["decision"]["proof"] == "session"
    assert len(result.json()["decision"]["session"]) == 8
    assert client.post(path).status_code == 409
    second = create(client).json()["id"]
    result = client.post("/api/approvals/" + second + "/deny", headers=BEARER)
    assert result.status_code == 200 and result.json()["state"] == "denied"
    assert result.json()["decision"]["by"] == "token"
    assert client.get("/api/approvals", headers=BEARER).json() == []


@pytest.fixture
def off_client(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "none"})
    with TestClient(create_app()) as client:
        yield client


def test_a_run_bound_to_approve_everything_waits_and_each_decision_names_who_and_where(off_client):
    """Chat 의 Approve everything(D520 · owner 결정 2026-10-29) — 전역 정책이 Off 여도 대기열에 묶인 run 의 요청은 기다린다. 토큰으로도 승인되고(문을 좁히지
    않는다) 결정마다 주체의 종류 · 비밀 아닌 식별자 · 출발 IP(TCP 상대) · 대화 id 가 남는다. 토큰 값은 응답 어디에도 없다."""
    q = off_client.app.state.manager.approvals
    q.bind_run("run-chat", mode="all", conversation="20261029-120000-ab12")
    headers = {"X-Nabla-Approval-Key": q.issue_key("run-chat", "agent", agent="claude")}
    first = create(off_client, headers, {"source": "claude", "tool": "Read"}).json()
    assert first["state"] == "pending" and first["policy_mode"] == "all" and first["conversation"] == "20261029-120000-ab12"
    assert create(off_client).json()["state"] == "allowed"                      # 묶이지 않은 요청은 종전대로다
    allowed = off_client.post("/api/approvals/" + first["id"] + "/allow", headers=BEARER)
    assert allowed.status_code == 200, allowed.text
    assert {k: allowed.json()["decision"][k] for k in ("by", "actor_kind", "actor_id", "ip")} == {
        "by": "token", "actor_kind": "token", "actor_id": "api-token", "ip": "testclient"}
    assert TOKEN not in allowed.text
    second = create(off_client, headers, {"source": "claude", "tool": "Bash"}).json()
    off_client.post("/api/auth/login", json={"token": TOKEN})
    denied = off_client.post("/api/approvals/" + second["id"] + "/deny")
    assert denied.status_code == 200, denied.text
    decision = denied.json()["decision"]
    assert decision["actor_kind"] == "session" and decision["actor_id"] == decision["session"] and len(decision["actor_id"]) == 8
    assert TOKEN not in denied.text


def test_node_keys_only_create_and_read_their_own_request(client):
    q = client.app.state.manager.approvals
    key = q.issue_key("run-one", "bound-node", agent="bound-agent", iteration=2)
    headers = {"X-Nabla-Approval-Key": key}
    record = create(client, headers).json()
    assert record["node"] == "bound-node" and record["run_id"] == "run-one"
    path = "/api/approvals/" + record["id"]
    assert client.get(path, headers=headers).status_code == 200
    other = create(client).json()["id"]
    for method, route in [("GET", "/api/approvals"), ("GET", "/api/approvals/" + other),
                          ("POST", path + "/allow"), ("POST", path + "/deny"), ("GET", "/api/tasks")]:
        assert client.request(method, route, headers=headers).status_code == 401
    q.revoke_key(key)
    assert client.get(path, headers=headers).status_code == 401


@pytest.mark.parametrize("state", ["cancelled", "expired"])
def test_cli_can_end_its_wait_with_a_negative_decision_only(client, state):
    ident = create(client).json()["id"]
    response = client.post(f"/api/approvals/{ident}/deny", headers=BEARER, json={"reason": state})
    assert response.status_code == 200 and response.json()["state"] == state
    assert client.post(f"/api/approvals/{ident}/allow", headers=BEARER).status_code != 200
    assert client.post(f"/api/approvals/{ident}/deny", headers=BEARER, json={"reason": "allowed"}).status_code == 422


def test_untrusted_context_cannot_attach_a_filesystem_log_or_skip_policy(client):
    for payload in [{"run_id": "../../x"}, {"run_dir": "C:/outside"}, {"action": {"source": "del", "tool": "delete_file"}}]:
        body = {"action": {"source": "mcp", "tool": "delete_file"}, **payload}
        assert client.post("/api/approvals", headers=BEARER, json=body).status_code == 422
    assert client.get("/api/approvals/missing", headers=BEARER).status_code == 404


def test_pruned_decision_returns_404(client):
    ident = create(client).json()["id"]
    client.post(f"/api/approvals/{ident}/deny", headers=BEARER)
    q = client.app.state.manager.approvals
    q._resolved_at[ident] -= 3601
    client.get("/api/approvals", headers=BEARER)
    assert client.get(f"/api/approvals/{ident}", headers=BEARER).status_code == 404


def test_active_queue_read_stays_on_loop_and_disk_scan_runs_in_worker(client, monkeypatch):
    import threading
    from backend import runs_api

    threads = {}
    def pending():
        threads["queue"] = threading.get_ident()
        return []
    def scan(seen):
        threads["disk"] = threading.get_ident()
        assert seen == set()
        return []
    monkeypatch.setattr(client.app.state.manager.approvals, "pending", pending)
    monkeypatch.setattr(runs_api, "_disk_live_runs", scan)
    assert client.get("/api/runs/active", headers=BEARER).json() == {"runs": []}
    assert threads["queue"] != threads["disk"]


def test_running_node_permission_appears_in_active_waiting(client, monkeypatch):
    import time
    monkeypatch.setenv("NABLA_MOCK", "1")
    from backend.executor.adapters.mock import MockAdapter
    from _m2_helpers import team, node, MODELS
    client.app.state.adapter_factory = MockAdapter
    manager = client.app.state.manager
    # TestClient 포털에서 실행해야 서비스와 러너가 같은 이벤트 루프를 쓴다.
    rid = client.portal.call(lambda: manager.start(team([node("worker")], [], "worker"), "q", "manual", models=MODELS))
    for _ in range(100):
        active = client.get("/api/runs/active", headers=BEARER).json()["runs"]
        row = next((r for r in active if r["run_id"] == rid), None)
        if row and row["waiting"]:
            break
        time.sleep(0.01)
    assert row["nodes"]["worker"]["reason"] == "awaiting_permission"
    assert len(row["permissions"]) == 1
    client.post("/api/runs/" + rid + "/stop", headers=BEARER)

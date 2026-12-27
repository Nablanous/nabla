"""벤더 입력의 서버 정규화와 호출별 CLI 자격을 검사한다."""
import json

import pytest
from starlette.testclient import TestClient

from backend import approval_policy
from backend.approval_actions import claude_action
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BEARER = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(approval_policy, "load", lambda: {**approval_policy.DEFAULT, "mode": "all"})
    with TestClient(create_app()) as c:
        yield c


@pytest.mark.parametrize("tool,raw,detail", [
    ("Bash", {"command": "rm x"}, {"command": "rm x"}),
    ("PowerShell", {"command": "Remove-Item x"}, {"command": "Remove-Item x"}),
    *[(name, {"file_path": "x", "content": "private"}, {"paths": ["x"]}) for name in ["Write", "Edit", "MultiEdit", "Read"]],
    ("NotebookEdit", {"notebook_path": "x.ipynb"}, {"paths": ["x.ipynb"]}),
    *[(name, {"path": "folder", "pattern": "secret"}, {"paths": ["folder"], "preview": "secret"}) for name in ["Glob", "Grep"]],
    ("WebFetch", {"url": "https://example.test"}, {"urls": ["https://example.test"]}),
    ("WebSearch", {"query": "physics"}, {"preview": "physics"}),
    ("mcp__files__delete_file", {"arguments": {"path": "x"}},
     {"server": "files", "tool": "delete_file", "paths": ["x"], "command": "", "urls": [], "arguments": {"arguments": {"path": "x"}}}),
    # 서버나 도구 이름이 빈 MCP 꼴은 나누지 않는다 — 내장 도구 이름(`ToolSearch`)으로 읽히지 않게(D646)
    *[(name, {"query": "x"}, {"arguments": {"query": "x"}}) for name in ["mcp____ToolSearch", "mcp__files__", "mcp__ToolSearch"]],
    *[(name, {"prompt": "do x"}, {"arguments": {"prompt": "do x"}}) for name in ["Agent", "Task", "Workflow", "FutureTool"]],
])
def test_claude_action_table(tool, raw, detail):
    assert claude_action(tool, raw) == {"source": "claude", "tool": tool, **detail}


def test_tool_input_size_source_and_normalization(client):
    payload = {"action": {"source": "claude", "tool": "Bash", "tool_input": {"command": "rm x"}}}
    response = client.post("/api/approvals", headers=BEARER, json=payload)
    assert response.status_code == 200
    assert response.json()["action"]["command"] == "rm x"
    assert "tool_input" not in response.json()["action"]
    for source in ["mcp", "acp", "node"]:
        assert client.post("/api/approvals", headers=BEARER, json={"action": {**payload["action"], "source": source}}).status_code == 422
    for text in ["x" * 16385, "한" * 5500]:
        assert client.post("/api/approvals", headers=BEARER, json={"action": {**payload["action"], "tool_input": {"command": text}}}).status_code == 422
    assert client.post("/api/approvals", headers=BEARER, json={"action": {**payload["action"], "tool_input": []}}).status_code == 422


def test_an_app_call_and_a_start_say_what_they_are_for(client):
    def ask(**action):
        return client.post("/api/approvals", headers=BEARER, json={"action": action})
    sent = {"to": "a@x.example", "message": "hi", "token": "abc"}
    shown = [["to", "a@x.example"], ["message", "hi"], ["token", "<redacted>"]]
    assert ask(source="claude", tool="mcp__mail__send_email", tool_input=sent).json()["action"]["arguments"] == shown
    for source in ["mcp", "acp"]:
        assert ask(source=source, tool="send_email", arguments=sent).json()["action"]["arguments"] == shown
    assert ask(source="node", tool="Start node", arguments={"request": "Sort the photos"}).json()["action"]["arguments"] == [["request", "Sort the photos"]]
    assert "arguments" not in ask(source="claude", tool="Write", tool_input={"file_path": "x", "content": "hi"}).json()["action"]
    assert ask(source="mcp", tool="send_email", arguments={"message": "x" * 16385}).status_code == 422


def test_keys_require_bearer_and_revoke_with_same_key(client):
    body = {"cli_run_id": "cli-one", "node": "worker", "agent": "claude", "iteration": 3}
    assert client.post("/api/approvals/keys", json=body).status_code == 401
    client.post("/api/auth/login", json={"token": TOKEN})
    assert client.post("/api/approvals/keys", json=body).status_code == 403
    key = client.post("/api/approvals/keys", headers=BEARER, json=body).json()["key"]
    client.cookies.clear()
    headers = {"X-Nabla-Approval-Key": key}
    assert client.post("/api/approvals/keys", headers=headers, json=body).status_code == 403
    request = client.post("/api/approvals", headers=headers, json={"action": {"source": "claude", "tool": "Write",
        "tool_input": {"file_path": "x"}}, "node": "forged", "agent_ref": "child"}).json()
    assert request["node"] == "worker" and request["iteration"] == 3 and request["agent"] == "claude"
    assert request["run_id"] is None and request["cli_run_id"] == "cli-one"
    path = "/api/approvals/" + request["id"]
    assert client.get(path, headers=headers).status_code == 200
    for method, route in [("GET", "/api/approvals"), ("POST", path + "/allow"), ("GET", "/api/settings")]:
        assert client.request(method, route, headers=headers).status_code == 401
    assert client.post("/api/approvals/keys/revoke", headers=headers, json={"key": "other"}).status_code == 403
    revoked = client.post("/api/approvals/keys/revoke", headers=headers)
    assert revoked.status_code == 200 and revoked.json()["approvals"][0]["state"] == "cancelled"
    assert client.get(path, headers=headers).status_code == 401
    assert key not in json.dumps(request) + revoked.text


def test_same_node_new_call_cannot_read_previous_call(client):
    q = client.app.state.manager.approvals
    keys = [q.issue_key("run", "node", iteration=1) for _ in range(2)]
    headers = [{"X-Nabla-Approval-Key": k} for k in keys]
    request = client.post("/api/approvals", headers=headers[0], json={"action": {"source": "claude", "tool": "Read", "tool_input": {"file_path": "x"}}}).json()
    assert client.get("/api/approvals/" + request["id"], headers=headers[1]).status_code == 401
    assert client.post("/api/approvals/keys/revoke", headers=BEARER, json={"key": keys[0]}).status_code == 200
    assert client.get("/api/approvals/" + request["id"], headers=headers[0]).status_code == 401


def test_tool_echoed_key_does_not_enter_card_or_audit(client, tmp_path):
    q = client.app.state.manager.approvals
    key = q.issue_key("run", "worker", run_dir=tmp_path)
    request = client.post("/api/approvals", headers={"X-Nabla-Approval-Key": key}, json={"action": {
        "source": "claude", "tool": "Bash", "tool_input": {"command": "echo " + key}}})
    assert request.status_code == 200
    assert key not in request.text + (tmp_path / "approvals.jsonl").read_text(encoding="utf-8")
    assert "<approval-key>" in request.json()["action"]["command"]


def test_deferred_mcp_tool_needs_one_card_under_approve_everything(client, tmp_path):
    # D646 — 훅은 ToolSearch 에도 서버를 부르지만 서버가 곧바로 허락하고 기록 · 카드를 만들지 않는다. 불러온 MCP 도구는 카드가 선다
    q = client.app.state.manager.approvals
    q.bind_run("run-everything", mode="all")
    key = q.issue_key("run-everything", "worker", run_dir=tmp_path)
    headers = {"X-Nabla-Approval-Key": key}
    search = client.post("/api/approvals", headers=headers, json={"action": {
        "source": "claude", "tool": "ToolSearch", "tool_input": {"query": "select:mcp__probe__lookup", "max_results": 1}}})
    assert search.status_code == 200 and search.json() == {"state": "allowed"}
    assert q.pending() == [] and not (tmp_path / "approvals.jsonl").exists()
    lookup = client.post("/api/approvals", headers=headers, json={"action": {
        "source": "claude", "tool": "mcp__probe__lookup", "tool_input": {"word": "nabla"}}})
    assert lookup.json()["state"] == "pending" and lookup.json()["action"]["server"] == "probe"
    assert [card["id"] for card in q.pending()] == [lookup.json()["id"]]


@pytest.mark.parametrize("tool,asks", [("ToolSearch", False), ("TodoWrite", False), ("Bash", True)])
@pytest.mark.parametrize("tool_input", ["absent", None])
def test_a_builtin_is_read_the_same_without_tool_input(client, tool, asks, tool_input):
    # 요청 모양의 기본값(`server: ""`)이 내장 도구를 MCP 도구로 바꾸지 않는다 — 훅은 늘 `tool_input` 을 싣지만 API 의 판정은 같아야 한다(r8 검토)
    action = {"source": "claude", "tool": tool, **({} if tool_input == "absent" else {"tool_input": tool_input})}
    made = client.post("/api/approvals", headers=BEARER, json={"action": action})
    assert made.status_code == 200 and (made.json()["state"] == "pending") is asks
    named = client.post("/api/approvals", headers=BEARER, json={"action": {**action, "server": "probe"}})
    assert named.json()["state"] == "pending"

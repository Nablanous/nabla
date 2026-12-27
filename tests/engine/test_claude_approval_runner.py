"""도구 훅은 실제 호출별 키를 쓰고 모든 종료 경로에서 폐기한다."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend import approval_policy
from backend.approval_client import ApprovalClient
from backend.approvals import ApprovalQueue
from backend.executor.adapters.base import AdapterResult
from _m2_helpers import make_runner, node, team

ENTRY = {"id": "claude-test", "adapter": "claude", "command": "claude"}
# 서버는 늘 자기 주소를 안다(`local_exec_host` → `self_address.own_base()`). 훅이 돌아올 곳이 이것이다
OWN = "http://127.0.0.1:8123"
pytestmark = pytest.mark.approval_tools


@pytest.fixture
def policy(monkeypatch):
    policy = {**approval_policy.DEFAULT, "mode": "all", "timeout_sec": 10}
    monkeypatch.setattr(approval_policy, "load", lambda: policy)
    return policy


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
@pytest.mark.parametrize("pty", [False, True])
@pytest.mark.parametrize("permission", ["plan", "edits", "full"])
async def test_modes_transport_permission_and_per_call_key(policy, tmp_path, mode, pty, permission):
    policy["mode"] = mode
    q = ApprovalQueue()
    runner = make_runner(team([node("n")], [], "n"), tmp_path, permission=permission,
                         approval_request=q.authorize, approval_keys=q, api_base="http://127.0.0.1:8123")
    runner.models = [ENTRY]
    original = {"id": "n", "model": {"id": ENTRY["id"]}}
    keys = []

    class Session:
        capabilities = {"pty": pty}
        async def send(self, prompt, spec, ws, **kwargs):
            hooked = spec.get("_approval_hook")
            assert bool(hooked) == (not pty and mode != "none")
            if hooked:
                keys.append(hooked["key"])
                context = q.key_context(hooked["key"])
                assert context["node"] == "n" and context["iteration"] == 2
                assert hooked["api_base"] == "http://127.0.0.1:8123"
                assert kwargs["permission"] == permission
            return AdapterResult(text="ok", duration=0)

    for _ in range(2):
        answer = await runner._invoke(Session(), "p", original, tmp_path, None, iteration=2)
        assert answer.ok and not q.pending() and not q._keys
    assert "_approval_hook" not in original
    assert len(set(keys)) == len(keys)
    assert not runner._allowed_node_starts
    assert not any(k in json.dumps(runner.call_executions) for k in keys)
    q.close()


@pytest.mark.parametrize("failure", ["missing", "raise"])
async def test_key_issue_failure_does_not_start_or_retry(policy, tmp_path, failure):
    class Issuer:
        def issue_key(self, *args, **kwargs):
            if failure == "raise":
                raise OSError("server gone")
            return None
    runner = make_runner(team([node("n")], [], "n"), tmp_path, approval_keys=Issuer(), api_base=OWN)
    runner.models = [ENTRY]
    class Session:
        capabilities = {"pty": False}
        async def send(self, *args, **kwargs):
            pytest.fail("No key means no vendor process")
    answer, _, status = await runner._call_with_policy(Session(), "p", {"id": "n", "model": {"id": ENTRY["id"]}},
                                                     tmp_path, None, 4, "prose")
    assert not answer.ok and answer.error == "permission_denied" and status == "failed"
    assert runner.call_executions == []


@pytest.mark.parametrize("end", ["ok", "exception", "timeout", "stop"])
async def test_revoke_on_all_exit_paths_cancels_pending_and_audits_without_key(policy, tmp_path, end):
    q = ApprovalQueue()
    runner = make_runner(team([node("n")], [], "n"), tmp_path, approval_keys=q, api_base=OWN)
    runner.models = [ENTRY]
    ready = asyncio.Event()
    keys = []
    class Session:
        capabilities = {"pty": False}
        async def send(self, prompt, spec, ws, **kwargs):
            key = spec["_approval_hook"]["key"]
            keys.append(key)
            context = q.key_context(key)
            context.pop("workspace")
            asked = q.request({"source": "claude", "tool": "Write", "paths": ["x"]}, approval_key=key, **context)
            if end == "timeout":            # 묻는 동안에는 시계가 선다 — 한도에 걸리는 것은 답을 받고 멎은 벤더다
                q.resolve(asked["id"], "deny", {"by": "human", "proof": "session", "session": "abc12345"})
            ready.set()
            if end == "exception":
                raise ValueError("vendor failed")
            if end in {"timeout", "stop"}:
                await asyncio.Event().wait()
            return AdapterResult(text="ok", duration=0)

    task = asyncio.create_task(runner._invoke(Session(), "p", {"id": "n", "model": {"id": ENTRY["id"]}},
                                            tmp_path, 0.03 if end == "timeout" else None))
    await asyncio.wait_for(ready.wait(), 2)
    if end == "stop":
        runner.request_stop()
    answer = await asyncio.wait_for(task, 2)
    assert answer.ok == (end == "ok")
    assert q.key_context(keys[0]) is None and q.pending() == []
    records = list(runner._node_approvals[("n", 1)].values())
    closed = "denied" if end == "timeout" else "cancelled"
    assert records[0]["state"] == closed
    log = (runner.run_dir / "approvals.jsonl").read_text(encoding="utf-8")
    assert keys[0] not in log + json.dumps(runner.call_executions) + json.dumps(records)
    assert [json.loads(v)["state"] for v in log.splitlines()] == ["pending", closed]


async def test_tripwire_has_no_retry_or_model_fallback(policy, tmp_path):
    q = ApprovalQueue()
    runner = make_runner(team([node("n")], [], "n"), tmp_path, approval_keys=q, api_base=OWN)
    runner.models = [ENTRY]
    calls = []
    class Session:
        capabilities = {"pty": False}
        async def send(self, *args, **kwargs):
            calls.append(1)
            return AdapterResult(text="", duration=0, ok=False, error="approval_hook_missing")
    spec = {"id": "n", "model": {"id": ENTRY["id"]}, "fallback_models": [{"id": "other"}]}
    result, _, status = await runner._call_with_policy(Session(), "p", spec, tmp_path, None, 4, "prose")
    assert len(calls) == 1 and result.error == "approval_hook_missing" and status == "failed"
    assert runner.model_fallbacks == []


async def test_cli_client_issues_and_revokes_using_node_key(policy, tmp_path):
    requests = []
    record = {"id": "a" * 32, "state": "cancelled", "source": "claude", "action": {"tool": "Write"}}
    def http(request):
        requests.append(request)
        if request.url.path.endswith("/revoke"):
            return httpx.Response(200, json={"revoked": True, "approvals": [record]})
        return httpx.Response(200, json={"key": "private-test-key"})
    client = ApprovalClient("http://127.0.0.1:8123", transport=httpx.MockTransport(http))
    events = []
    async def changed(event, body):
        events.append((event, body))
    key = await client.issue_key("cli-run", "n", iteration=2, agent="claude", run_dir=tmp_path, on_change=changed)
    assert key == "private-test-key"
    assert json.loads(requests[0].content) == {"cli_run_id": "cli-run", "node": "n", "agent": "claude", "iteration": 2}
    assert requests[0].headers["Authorization"].startswith("Bearer ")
    await client.revoke_key(key)
    assert requests[1].headers["X-Nabla-Approval-Key"] == key and "Authorization" not in requests[1].headers
    assert [event for event, _ in events] == ["permission_required", "permission_resolved"]
    assert events[-1][1] == record and not client._key_contexts
    assert key not in (tmp_path / "approvals.jsonl").read_text()


async def test_cli_client_unavailable_means_no_key(policy):
    def http(request):
        raise httpx.ConnectError("offline", request=request)
    client = ApprovalClient("http://127.0.0.1:1", transport=httpx.MockTransport(http))
    assert await client.issue_key("run", "n") is None


async def test_cli_watcher_reports_pending_and_resolved_before_call_ends(policy, tmp_path):
    current = {"id": "b" * 32, "state": "pending", "cli_run_id": "cli-run", "node": "n", "iteration": 2,
               "source": "claude", "action": {"tool": "Write"}}
    pending, resolved = asyncio.Event(), asyncio.Event()
    def http(request):
        if request.url.path.endswith("/keys"):
            return httpx.Response(200, json={"key": "watcher-key"})
        if request.url.path.endswith("/revoke"):
            return httpx.Response(200, json={"approvals": [current]})
        if request.url.path == "/api/approvals":
            return httpx.Response(200, json=[current] if current["state"] == "pending" else [])
        return httpx.Response(200, json=current)
    async def changed(event, record):
        (pending if event == "permission_required" else resolved).set()
    client = ApprovalClient("http://127.0.0.1:8123", transport=httpx.MockTransport(http), poll_sec=0.01)
    key = await client.issue_key("cli-run", "n", iteration=2, run_dir=tmp_path, on_change=changed)
    try:
        await asyncio.wait_for(pending.wait(), 1)
        current["state"] = "allowed"
        await asyncio.wait_for(resolved.wait(), 1)
    finally:
        await client.revoke_key(key)
    records = [json.loads(line) for line in (tmp_path / "approvals.jsonl").read_text().splitlines()]
    assert [r["state"] for r in records] == ["pending", "allowed"]
    assert not client._key_watchers


@pytest.mark.parametrize("own", [None, ""])
async def test_a_server_that_does_not_know_its_own_address_refuses_before_issuing_a_key(policy, tmp_path, own):
    """자기 주소를 모르는 서버(`NABLA_API_BASE` 없음)는 다른 포트(상주 :8000)로 짐작하지 않는다 - 열쇠를 내지 않고 벤더도 띄우지 않으며,
    폴백 후보로 넘기지도 않고, 까닭을 run 경고로 남긴다(PR #570 - 격리 인스턴스의 훅이 상주에 승인 요청을 보낸 일)."""
    q = ApprovalQueue()
    runner = make_runner(team([node("n")], [], "n"), tmp_path, approval_request=q.authorize, approval_keys=q, api_base=own)
    runner.models = [ENTRY]

    class Session:
        capabilities = {"pty": False}
        async def send(self, *args, **kwargs):
            pytest.fail("No server address means no vendor process")
    spec = {"id": "n", "model": {"id": ENTRY["id"]}, "fallback_models": [{"id": "other"}]}
    answer, _, status = await runner._call_with_policy(Session(), "p", spec, tmp_path, None, 4, "prose")
    assert not answer.ok and answer.error == "permission_denied" and status == "failed"
    assert not q._keys and runner.call_executions == [] and runner.model_fallbacks == []
    assert [w["kind"] for w in runner.run_warnings] == ["approval_unreachable"]
    assert "NABLA_API_BASE" in runner.run_warnings[0]["reason"]
    q.close()


async def test_the_cli_hook_returns_to_the_server_that_issued_its_key(policy, tmp_path):
    """`nabla run` CLI 에는 자기 주소가 없다(서버가 아니다) - 훅은 열쇠를 낸 서버(`ApprovalClient.base_url`)로 돌아간다."""
    def http(request):
        if request.url.path == "/api/approvals/keys":
            return httpx.Response(200, json={"key": "k" * 40})
        return httpx.Response(200, json={"revoked": True, "approvals": []})
    client = ApprovalClient("http://127.0.0.1:8124", transport=httpx.MockTransport(http))
    runner = make_runner(team([node("n")], [], "n"), tmp_path, approval_request=client.authorize, approval_keys=client)
    runner.models = [ENTRY]
    seen = []

    class Session:
        capabilities = {"pty": False}
        async def send(self, prompt, spec, ws, **kwargs):
            seen.append(spec["_approval_hook"]["api_base"])
            return AdapterResult(text="ok", duration=0)
    answer = await runner._invoke(Session(), "p", {"id": "n", "model": {"id": ENTRY["id"]}}, tmp_path, None)
    assert answer.ok and seen == ["http://127.0.0.1:8124"]

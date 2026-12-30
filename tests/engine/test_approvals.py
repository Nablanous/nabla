"""승인 대기·감사·정지·어댑터 천장과 CLI 다리. 실 모델·서버 네트워크는 쓰지 않는다."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend import approval_hook, approval_policy, audit, chat_replay
from backend.approval_hook import LIMIT, size
from backend.approvals import COMMAND_CHARS, ApprovalQueue, safe_action
from backend.approval_client import ApprovalClient
from backend.approval_actions import acp_action
from backend.executor.adapters.acp_cli import _Turn, REFUSAL_LIMIT
from backend.executor.adapters.base import AdapterResult, is_no_retry_error
from backend.executor.sessions import HeadlessSession
from backend.executor.team_runner import TeamRunner
from _m2_helpers import make_runner, node, team, events_of

pytestmark = pytest.mark.approval_tools
PROOF = {"by": "human", "proof": "session", "session": "abc12345", "at": "2026-10-11T00:00:00Z"}
DELETE = {"source": "mcp", "tool": "delete_file", "paths": [str(Path.home() / "private" / "a.txt")]}


@pytest.fixture
def policy(monkeypatch):
    value = {**approval_policy.DEFAULT, "mode": "auto", "timeout_sec": 1}
    monkeypatch.setattr(approval_policy, "load", lambda: value)
    return value


@pytest.mark.parametrize("mode,tool,expected", [("auto", "read_file", "allowed"), ("auto", "delete_file", "pending"),
    ("none", "delete_file", "allowed"), ("all", "read_file", "pending")])
async def test_queue_classifies_before_request(policy, mode, tool, expected):
    policy["mode"] = mode
    q = ApprovalQueue()
    assert q.request({"source": "mcp", "tool": tool})["state"] == expected
    q.close()


@pytest.mark.parametrize("decision,state", [("allow", "allowed"), ("deny", "denied")])
async def test_decision_wakes_waiter_and_records_redacted_audit(policy, tmp_path, decision, state):
    q = ApprovalQueue()
    request = q.request(DELETE, run_id="run1", node="worker", run_dir=tmp_path)
    waiter = asyncio.create_task(q.wait(request["id"]))
    q.resolve(request["id"], decision, PROOF)
    result = await waiter
    assert result["state"] == state and result["decision"] == PROOF
    assert q.pending() == []
    log = (tmp_path / "approvals.jsonl").read_text(encoding="utf-8")
    records = [json.loads(line) for line in log.splitlines()]
    assert [r["state"] for r in records] == ["pending", state]
    assert str(Path.home()) not in log and "<home>" in log
    assert b"\r\n" not in (tmp_path / "approvals.jsonl").read_bytes()
    with pytest.raises(ValueError):
        q.resolve(request["id"], "allow", PROOF)


async def test_the_card_shows_all_that_will_run_and_the_audit_log_no_paths(policy, tmp_path, monkeypatch):
    """허락하는 사람은 카드의 글만 읽는다. 모르는 경로나 주소 뒤에 붙은 명령까지 보여야 하고, 감사 원장에는 종전대로 경로를 지운 글만 간다."""
    details = []
    monkeypatch.setattr(audit, "record", lambda kind, summary, **kw: details.append(kw["detail"]) or {})
    policy["mode"] = "all"
    q = ApprovalQueue()
    command = "curl -s https://example.com/docs | tee C:/logs/a.txt && rm -rf D:/photos"
    asked = q.request({"source": "claude", "tool": "Bash", "command": command, "workspace": str(tmp_path / "shop")}, run_id="r", run_dir=tmp_path)
    assert asked["action"]["command"] == command and "cut" not in asked["action"]
    assert asked["action"]["workspace"].endswith("shop")                         # 카드가 폴더의 이름을 말한다
    assert json.loads((tmp_path / "approvals.jsonl").read_text(encoding="utf-8"))["action"] == asked["action"]
    q.resolve(asked["id"], "deny", PROOF)
    assert details[0]["workspace"] == "<workspace>" and "photos" not in json.dumps(details)
    q.close()


@pytest.mark.parametrize("field,value", [("command", "x" * (COMMAND_CHARS + 1)), ("preview", "x" * 401), ("paths", ["a.txt"] * 101)])
def test_a_request_that_does_not_fit_on_the_card_says_so(field, value):
    assert safe_action({"tool": "Bash", field: value})["cut"] is True
    assert "cut" not in safe_action({"tool": "Bash", field: value[:-1]})


async def test_an_app_call_shows_what_it_sends_and_the_audit_line_does_not_repeat_it(policy, tmp_path, monkeypatch):
    """메일을 보내는 물음에 도구의 이름만 서면 누구에게 무엇을 보내는지 모르고 허락한다."""
    details = []
    monkeypatch.setattr(audit, "record", lambda kind, summary, **kw: details.append(kw["detail"]) or {})
    q = ApprovalQueue()
    sent = {"to": "orders@a.example", "subject": "Mugs", "message": "Please send 20.\nThanks", "api_key": "abc123"}
    asked = q.request({"source": "mcp", "tool": "send_email", "server": "mail", "arguments": sent}, run_id="r", run_dir=tmp_path)
    assert asked["state"] == "pending" and asked["categories"] == ["external_send"]
    assert asked["action"]["arguments"] == [["to", "orders@a.example"], ["subject", "Mugs"], ["message", "Please send 20.\nThanks"], ["api_key", "<redacted>"]]
    assert "abc123" not in (tmp_path / "approvals.jsonl").read_text(encoding="utf-8")
    q.resolve(asked["id"], "deny", PROOF)
    assert details[0]["tool"] == "send_email" and "arguments" not in details[0] and "Mugs" not in json.dumps(details)
    q.close()


def test_an_app_call_too_long_for_the_card_says_what_is_missing():
    card = safe_action({"source": "mcp", "tool": "add", "arguments": {"to": "a@x.example", "text": "word " * 9000, "rows": [[n, "x"] for n in range(5000)]}})
    rows = dict(card["arguments"])
    assert card["cut"] is True and list(rows) == ["to", "text", "rows"] and rows["to"] == "a@x.example"
    assert rows["text"].startswith("word word ") and rows["text"].endswith(" more characters)")
    assert rows["rows"].startswith("- 0, x\n- 1, x\n") and rows["rows"].endswith(" more)")
    nothing_fits = safe_action({"source": "mcp", "tool": "add", "command": "x" * 20000, "arguments": {"command": "x" * 20000}})
    assert "arguments" not in nothing_fits and nothing_fits["cut"] is True


def test_deep_arguments_keep_the_action_on_the_card():
    arguments = {"path": "demo/.env"}
    for _ in range(600):
        arguments = {"row": arguments}
    action = acp_action({"kind": "other", "title": "Inspect", "rawInput": arguments}, [])
    card = safe_action(action)
    assert card["paths"] == ["demo/.env"]
    assert card["cut"] is True and "arguments" not in card


async def test_a_broken_character_does_not_stop_the_ask(policy, tmp_path):
    """짝 없는 서로게이트는 UTF-8 로 적을 수 없다. 그 한 글자로 묻는 일이 오류로 끝나면 안 된다."""
    policy["mode"] = "all"
    q = ApprovalQueue()
    asked = q.request({"source": "acp", "tool": "note", "command": "echo \ud83d", "arguments": {"text": "hi \ud83d"}}, run_id="r", run_dir=tmp_path)
    assert asked["state"] == "pending"
    assert asked["action"]["command"] == "echo ?" and asked["action"]["arguments"] == [["text", "hi ?"]]
    q.close()


async def test_timeout_and_late_allow_fail_closed(policy):
    q = ApprovalQueue()
    request = q.request(DELETE)
    assert (await q.wait(request["id"], timeout=0.01))["state"] == "expired"
    with pytest.raises(ValueError):
        q.resolve(request["id"], "allow", PROOF)


async def test_expiration_without_waiter(policy):
    q = ApprovalQueue()
    request = q.request(DELETE)
    q._items[request["id"]]["expires_at"] = 0
    assert q.pending() == [] and q.get(request["id"])["state"] == "expired"


async def test_cancelled_wait_is_not_expired(policy):
    q = ApprovalQueue()
    request = q.request(DELETE)
    waiter = asyncio.create_task(q.wait(request["id"]))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert q.get(request["id"])["state"] == "cancelled"


@pytest.mark.parametrize("decision,run_state", [("allow", "completed"), ("deny", "failed"), ("expired", "failed"), ("stop", "stopped")])
async def test_node_start_decision_and_stop_end_to_end(policy, tmp_path, decision, run_state):
    q = ApprovalQueue()
    spec = team([node("worker", fallback_models=[{"id": "codex-cli"}])], [], "worker", policy={"retry_per_node": 3})
    runner = make_runner(spec, tmp_path, approval_request=q.authorize, mock_headless=True)
    required = asyncio.Event()
    def cb(event, data):
        if event == "permission_required":
            required.set()
    runner.event_cb = cb
    task = asyncio.create_task(runner.run())
    await asyncio.wait_for(required.wait(), 2)
    assert runner.node_states["worker"]["reason"] == "awaiting_permission"
    item = q.pending()[0]
    if decision == "stop":
        runner.request_stop()
    else:
        q.resolve(item["id"], decision, PROOF)
    result = await asyncio.wait_for(task, 2)
    assert result["status"] == run_state
    assert result["node_executions"][0]["approvals"][0]["state"] == {
        "allow": "allowed", "deny": "denied", "expired": "expired", "stop": "cancelled"}[decision]
    if decision != "allow":
        assert result["call_executions"] == []
        assert len(result["node_executions"]) == 1
    if decision in {"deny", "expired"}:
        assert result["node_states"]["worker"]["reason"] == "permission_denied"
        assert result["node_executions"][0]["reason"] == "permission_denied"
        assert is_no_retry_error("permission_denied")
    emitted = [ev["event"] for ev in events_of(runner)]
    assert "permission_required" in emitted and "permission_resolved" in emitted


@pytest.mark.parametrize("mode", ["all", "auto", "none"])
@pytest.mark.parametrize("permission", ["plan", "edits", "full"])
@pytest.mark.parametrize("target", ["claude", "codex", "kimi", "kimi-cli", "grok", "agy", "external", "external_cli", "acp", "acp-measured", "openai_compat", "unknown"])
async def test_start_approval_target_mode_permission_table(policy, tmp_path, mode, permission, target):
    policy["mode"] = mode
    # 서버 run 이다 - 서버는 자기 주소를 안다(`local_exec_host` → `self_address.own_base()`, D645). 없으면 claude 의 훅 호출이 열쇠 전에 닫힌다
    runner = make_runner(team([node("n")], [], "n"), tmp_path, permission=permission, api_base="http://127.0.0.1:8123")
    calls = []
    async def ask(action, **context):
        calls.append(action)
        return {"state": "denied"}
    runner.approval_request = ask
    runner.approval_keys = ApprovalQueue()
    entry = {"id": "test", "interface": "api" if target == "openai_compat" else "cli", "adapter": target}
    if target == "openai_compat":
        entry["api"] = {"format": target}
    elif target == "acp-measured":
        entry.update(adapter="acp", acp={"asks_all_tools": {permission: True}})
    runner.models = [entry]
    class Fake:
        capabilities = {"pty": False}
        async def send(self, *args, **kwargs):
            return AdapterResult(text="ok", duration=0)
    result = await runner._invoke(Fake(), "prompt", {"id": "n", "model": {"id": "test"}}, tmp_path, None)
    needed = target not in {"claude", "openai_compat", "acp-measured"} and (mode == "all" or (mode == "auto" and permission != "plan"))
    assert bool(calls) == needed
    assert result.ok == (not needed)


def test_a_start_says_which_work_it_is_for(tmp_path):
    """지은 프롬프트의 앞머리는 에이전트의 지시문이다. 카드에는 맡긴 일과 이 단계의 몫이 선다."""
    def ask(*nodes, query="Sort the photos", **over):
        runner = make_runner(team(list(nodes), [], nodes[0]["id"]), tmp_path, query=query)
        for name, value in over.items():
            setattr(runner, name, value)
        return runner._start_ask(runner.nodes[nodes[0]["id"]])
    assert ask(node("a", role_prompt="Answer or carry out the request.")) == {"request": "Sort the photos"}
    assert ask(node("a", role_prompt="Answer the request.", raw=True)) == {"request": "Sort the photos"}
    assert ask(node("a", role_prompt="Name each photo"), node("b")) == {"request": "Sort the photos", "this_step": "Name each photo"}
    assert ask(node("a", role_prompt="Split the work"), _orchestrators={"a": "conductor"}) == {"request": "Sort the photos"}
    talked = f"{chat_replay.HEADER}\nMe: hi\nCodex: hello"
    assert ask(node("a", role_prompt="Answer the request."), query=f"{talked}{chat_replay.QUESTION}Sort the photos", replay_chars=len(talked)) == {"request": "Sort the photos"}
    routine = {"automation_id": "daily", "task": "Sort the photos"}                                         # `query` 에는 앞 상태와 보고의 꼴이 붙어 있다
    assert ask(node("a", role_prompt="Print one JSON object"), query="Sort the photos\n\n{}", origin=routine) == {"request": "Sort the photos"}
    assert ask(node("a", role_prompt="Name each photo"), node("b"), query="Sort the photos\n\n{}", origin=routine)["this_step"] == "Name each photo"
    long = ask(node("a", role_prompt="step " * 9000), query="photo " * 9000)
    assert all(text.endswith(" more characters)") and len(text) < 2100 for text in long.values())


async def test_the_start_card_gets_the_work_and_not_the_agents_instructions(policy, tmp_path):
    q = ApprovalQueue()
    spec = team([node("worker", role_prompt="Name each photo", soul="calm")], [], "worker")
    runner = make_runner(spec, tmp_path, query="Sort the photos", approval_request=q.authorize, mock_headless=True)
    task = asyncio.create_task(runner.run())
    while not q.pending():
        await asyncio.sleep(0.005)
    [asked] = q.pending()
    q.resolve(asked["id"], "deny", PROOF)
    await asyncio.wait_for(task, 2)
    assert asked["action"]["arguments"] == [["request", "Sort the photos"], ["this_step", "Name each photo"]]
    assert "preview" not in asked["action"]


@pytest.mark.parametrize("contract", ["prose", "structured_json"])
async def test_start_allow_is_reused_for_retry_but_not_new_iteration_model_or_permission(policy, tmp_path, contract):
    policy["mode"] = "all"
    runner = make_runner(team([node("n")], [], "n"), tmp_path, permission="full")
    runner.models = [{"id": mid, "command": "codex"} for mid in ("first", "fallback")]
    requests = []

    async def ask(action, **context):
        requests.append(action)
        return {"id": str(len(requests)), "state": "allowed"}

    runner.approval_request = ask
    class Fake:
        capabilities = {"pty": False}
        sends = 0
        async def send(self, *args, **kwargs):
            self.sends += 1
            if self.sends == 1:
                return AdapterResult(text="invalid", duration=0, ok=contract == "structured_json", error="transient")
            return AdapterResult(text='{"answer":"ok"}', duration=0)

    session = Fake()
    spec = {"id": "n", "model": {"id": "first"}}
    result, _, status = await runner._call_with_policy(session, "prompt", spec, tmp_path, None, 1, contract)
    assert result.ok and status == "ok" and session.sends == 2 and len(requests) == 1
    await runner._invoke(session, "prompt", spec, tmp_path, None, iteration=2)
    await runner._invoke(session, "prompt", {**spec, "model": {"id": "fallback"}}, tmp_path, None)
    await runner._invoke(session, "prompt", {**spec, "permission": "plan"}, tmp_path, None)
    assert len(requests) == 4


@pytest.mark.parametrize("trigger", ["request", "pending"])
async def test_old_decisions_are_pruned_without_losing_pending_requests_or_audit(policy, tmp_path, trigger):
    q = ApprovalQueue()
    old = q.request(DELETE, run_dir=tmp_path)["id"]
    q.resolve(old, "deny", PROOF)
    pending = q.request(DELETE)["id"]
    q._resolved_at[old] -= 3601
    if trigger == "request":
        q.request({"tool": "read_file"})
    else:
        assert [item["id"] for item in q.pending()] == [pending]
    assert all(old not in collection for collection in (q._items, q._events, q._dirs, q._resolved_at, q._timers))
    assert q.get(pending)["state"] == "pending"
    with pytest.raises(KeyError):
        q.get(old)
    assert [json.loads(line)["state"] for line in (tmp_path / "approvals.jsonl").read_text().splitlines()] == ["pending", "denied"]
    q.close()


async def test_del_and_pty_do_not_get_start_approval(policy, tmp_path):
    policy["mode"] = "all"
    runner = make_runner(team([node("n")], [], "n"), tmp_path)
    async def unexpected(*args, **kwargs):
        pytest.fail("This turn must not request node start approval")
    runner.approval_request = unexpected
    runner.platform_agent = "del"
    assert (await runner._ask_permission({"source": "node"}, {"id": "n"}, 1))["state"] == "allowed"
    runner.platform_agent = None
    class Pty:
        capabilities = {"pty": True}
        async def send(self, *args, **kwargs):
            return AdapterResult(text="ok", duration=0)
    assert (await runner._invoke(Pty(), "prompt", node("n"), tmp_path, None)).ok


async def test_function_nodes_do_not_request_approval_even_in_all(policy, tmp_path):
    policy["mode"] = "all"
    runner = make_runner(team([{"id": "combine", "kind": "function", "function": {"name": "concat"}}], [], "combine"), tmp_path)

    async def unexpected(*args, **kwargs):
        pytest.fail("A deterministic function must not request approval")

    runner.approval_request = unexpected
    await runner.run()
    assert "permission_required" not in [event["event"] for event in events_of(runner)]
    assert runner.call_count == 0


async def test_overlapping_tool_requests_keep_node_waiting_until_last_decision(policy, tmp_path):
    q = ApprovalQueue()
    runner = make_runner(team([node("worker")], [], "worker"), tmp_path, approval_request=q.authorize)
    tasks = [asyncio.create_task(runner._ask_permission(DELETE, node("worker"), 1)) for _ in range(2)]
    for _ in range(20):
        if len(q.pending()) == 2:
            break
        await asyncio.sleep(0)
    first, second = q.pending()
    q.resolve(first["id"], "allow", PROOF)
    await tasks[0]
    assert runner.node_states["worker"]["state"] == "waiting"
    assert runner.node_states["worker"]["reason"] == "awaiting_permission"
    q.resolve(second["id"], "deny", PROOF)
    await tasks[1]
    assert runner.node_states["worker"]["state"] == "running"


@pytest.mark.parametrize("mode,yolo", [("all", False), ("auto", False), ("none", True)])
def test_pty_yolo_only_in_none(policy, tmp_path, monkeypatch, mode, yolo):
    from backend.executor import team_runner
    policy["mode"] = mode
    spec = node("n", transport="pty", harness_mode="inherit", permission="full")
    runner = make_runner(team([spec], [], "n"), tmp_path, mock_headless=False)
    seen = []
    class FakePty:
        def __init__(self, *args, **kwargs):
            seen.append(kwargs["yolo"])
    monkeypatch.setattr(team_runner, "PtySession", FakePty)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda *args: {"id": "fake", "launch": ["fake"]})
    runner._session_for("n", spec, {"id": "fake"}, object())
    assert seen == [yolo]


@pytest.mark.parametrize("permission,decision,expected", [("plan", "allow", "no"), ("full", "allow", "yes"),
    ("full", "deny", "no"), ("full", "expired", "no")])
async def test_acp_permission_ceiling_then_human_decision(policy, tmp_path, permission, decision, expected):
    q = ApprovalQueue()
    async def authorize(action):
        req = q.request(action)
        if req["state"] == "pending":
            q.resolve(req["id"], decision, PROOF)
            return await q.wait(req["id"])
        return req
    turn = _Turn(permission, [tmp_path], "n", None, authorize)
    params = {"toolCall": {"title": "Delete file", "kind": "delete", "rawInput": {"command": "rm a.txt"}},
              "options": [{"kind": kind, "optionId": ident} for kind, ident in
                  [("allow_once", "yes"), ("reject_once", "no"), ("allow_always", "always")]]}
    result = await turn.on_request("session/request_permission", params)
    assert result["outcome"]["optionId"] == expected
    assert len(q._items) == (0 if permission == "plan" else 1)


async def test_acp_human_refusals_keep_limit_and_never_choose_always(tmp_path):
    async def deny(action):
        return {"state": "denied"}
    turn = _Turn("full", [tmp_path], "n", None, deny)
    params = {"toolCall": {"title": "delete", "kind": "delete"},
              "options": [{"kind": "allow_always", "optionId": "always"}, {"kind": "reject_once", "optionId": "no"}]}
    for _ in range(REFUSAL_LIMIT):
        assert (await turn.on_request("session/request_permission", params))["outcome"]["optionId"] == "no"
    assert (await turn.on_request("session/request_permission", params))["outcome"]["outcome"] == "cancelled"
    assert turn.gave_up == "delete"
    async def allow(action):
        return {"state": "allowed"}
    other = _Turn("full", [tmp_path], "n", None, allow)
    assert (await other.on_request("session/request_permission", params))["outcome"]["outcome"] == "cancelled"


def test_acp_action_keeps_commands_and_paths():
    action = acp_action({"kind": "execute", "title": "Bash", "rawInput": {"arguments": {"command": "git push", "path": "out"}}}, [])
    assert action["command"] == "git push" and action["paths"] == ["out"] and "arguments" not in action
    sent = {"to": "a@x.example", "message": "hi"}
    assert acp_action({"kind": "other", "title": "send_email", "rawInput": sent}, [])["arguments"] == sent
    assert acp_action({"title": "send_email", "rawInput": json.dumps(sent)}, [])["arguments"] == sent


@pytest.mark.parametrize("state", ["allowed", "denied", "expired"])
async def test_cli_posts_request_polls_and_preserves_stdout(policy, tmp_path, capsys, state):
    calls = []
    def handler(req):
        calls.append((req.method, req.url.path))
        assert req.headers["Authorization"].startswith("Bearer nabla-test-")
        if req.method == "POST" and req.url.path == "/api/approvals":
            body = json.loads(req.content)
            assert "run_id" not in body and body["cli_run_id"] == "cli-run"
            return httpx.Response(200, json={"id": "test", "state": "pending", "timeout_sec": 1})
        return httpx.Response(200, json={"id": "test", "state": state})
    client = ApprovalClient("http://test", transport=httpx.MockTransport(handler), poll_sec=0)
    result = await client.authorize(DELETE, run_id="cli-run", run_dir=tmp_path, node="n")
    assert result["state"] == state
    assert ("GET", "/api/approvals/test") in calls
    assert capsys.readouterr().out == ""
    assert len((tmp_path / "approvals.jsonl").read_text().splitlines()) == 2


@pytest.mark.parametrize("away,state", [(60, "allowed"), (0, "denied")])
async def test_cli_waits_through_a_moment_without_an_answer(policy, monkeypatch, away, state):
    """답을 기다리는 동안 서버가 한때 대답하지 못해도 물음은 살아 있다. 오래 말이 없으면 거절한다."""
    monkeypatch.setattr(approval_hook, "AWAY", away)
    policy["timeout_sec"] = 60
    polls = []
    def handler(req):
        if req.method == "POST":
            return httpx.Response(200, json={"id": "test", "state": "pending", "timeout_sec": 60})
        polls.append(req)
        if len(polls) == 1:
            raise httpx.ReadTimeout("busy")
        return httpx.Response(503) if len(polls) == 2 else httpx.Response(200, json={"id": "test", "state": "allowed"})
    client = ApprovalClient("http://test", transport=httpx.MockTransport(handler), poll_sec=0.02)
    assert (await client.authorize(DELETE, run_id="cli-run", node="n"))["state"] == state


async def test_cli_sends_what_an_app_call_sends_within_the_limit(policy):
    bodies = []
    def handler(req):
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={"id": "test", "state": "allowed"})
    client = ApprovalClient("http://test", transport=httpx.MockTransport(handler), poll_sec=0)
    result = await client.authorize({"source": "mcp", "tool": "send_email", "arguments": {"to": "a@x.example", "message": "word " * 9000}}, run_id="r", node="n")
    sent = bodies[0]["action"]["arguments"]
    assert result["state"] == "allowed" and sent["to"] == "a@x.example" and size(sent) <= LIMIT


@pytest.mark.parametrize("mode,state", [("auto", "denied"), ("none", "allowed")])
async def test_cli_server_unavailable_and_none_never_posts(policy, mode, state):
    policy["mode"] = mode
    calls = []
    def handler(req):
        calls.append(req)
        raise httpx.ConnectError("offline")
    client = ApprovalClient("http://test", transport=httpx.MockTransport(handler))
    assert (await client.authorize(DELETE))["state"] == state
    assert bool(calls) == (mode != "none")


async def test_cli_cancellation_resolves_remote_request_as_cancelled(policy, tmp_path):
    pending = asyncio.Event()
    denials = []

    def handler(req):
        if req.url.path.endswith("/deny"):
            denials.append(json.loads(req.content))
        return httpx.Response(200, json={"id": "test", "state": "pending", "timeout_sec": 1})

    async def changed(event, record):
        if event == "permission_required":
            pending.set()

    client = ApprovalClient("http://test", transport=httpx.MockTransport(handler), poll_sec=0.5)
    task = asyncio.create_task(client.authorize(DELETE, on_change=changed, run_dir=tmp_path))
    await pending.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert denials == [{"reason": "cancelled"}]
    assert json.loads((tmp_path / "approvals.jsonl").read_text().splitlines()[-1])["state"] == "cancelled"


@pytest.mark.parametrize("field,limit", [("command", COMMAND_CHARS), ("preview", 400), ("paths", 1024), ("urls", 1024)])
async def test_key_is_redacted_before_audit_summary_truncation(policy, tmp_path, monkeypatch, field, limit):
    key = "sensitive-test-approval-key"
    monkeypatch.setattr("backend.approvals.secrets.token_urlsafe", lambda _: key)
    policy["mode"] = "all"
    q = ApprovalQueue()
    q.issue_key("r", "n")
    value = "x" * (limit - 5) + key
    try:
        record = q.request({"source": "claude", "tool": "Bash", field: [value] if field in {"paths", "urls"} else value},
                           approval_key=key, run_dir=tmp_path)
        assert key[:5] not in json.dumps(record)
        assert key[:5] not in (tmp_path / "approvals.jsonl").read_text(encoding="utf-8")
    finally:
        q.close()

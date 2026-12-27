"""실제 러너에서 어댑터 span·부모 턴·기존 사용량 원장의 일치를 확인한다."""
from __future__ import annotations

import asyncio
import copy
import json
from collections import Counter
from pathlib import Path

import pytest

from backend import audit, roster, tracking, usage_ledger
from backend.executor.adapters import codex_cli
from backend.executor.adapters.cli_common import ProcResult
from _m2_helpers import make_runner, node, team
from _trace_span_helpers import ARGUMENT, OUTPUT, rows, scenario, trace_root


@pytest.fixture
def real_adapter_boundary(trace_root, monkeypatch):
    from backend.accounts import store as accounts

    home = trace_root / "sealed-home"
    home.mkdir()
    monkeypatch.setattr(accounts, "selected", lambda *args: None)
    monkeypatch.setattr(codex_cli, "isolated_codex_home", lambda **kwargs: home)
    monkeypatch.setattr(codex_cli, "clean_env", lambda: {})
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(roster, "get_agent", lambda ident: None)
    monkeypatch.setattr(usage_ledger._db, "available", lambda: False)
    usage_ledger._cache.clear()
    fixture = scenario("codex")
    observed_calls = []

    async def run(args, *, on_line=None, **kwargs):
        observed_calls.append(list(args))
        for event in fixture["events"]:
            if on_line is not None:
                on_line(json.dumps(event))
            await asyncio.sleep(0)
        if "-o" in args:
            Path(args[args.index("-o") + 1]).write_text(OUTPUT, encoding="utf-8")
        return ProcResult(0, "\n".join(json.dumps(event) for event in fixture["events"]), "", .125)

    monkeypatch.setattr(codex_cli, "run_cli", run)

    def factory(entry):
        return codex_cli.CodexCLIAdapter({"id": "fixture-model", "command": "fixture-cli"})

    return factory, observed_calls


async def test_runner_links_observed_spans_to_real_turn_without_duplicate_tool_spans(trace_root, real_adapter_boundary):
    factory, calls = real_adapter_boundary
    runner = make_runner(team([node("worker", agent_ref="fixture-agent", transport="headless")], [], "worker"),
                         trace_root / "runs", factory=factory, mock_headless=True)
    result = await runner.run()
    assert result["status"] == "completed" and len(calls) == 1
    events = rows(trace_root, kind="work")
    folded = tracking.fold_spans(events)
    turns = [span for span in folded if span["kind"] == "turn"]
    llms = [span for span in folded if span["kind"] == "llm"]
    tools = [span for span in folded if span["kind"] == "tool"]
    assert len(turns) == 1 and len(llms) == 2 and len(tools) == 2
    assert {span["parent_span_id"] for span in llms + tools} == {turns[0]["span_id"]}
    samples = [event for event in events if event["kind"] == "usage.sample"]
    assert len(samples) == 1
    # Aggregate 표본은 usage 종류로 남는다. LLM 수와 토큰에 다시 더하지 않는다.
    assert sum(span["tokens_total"] for span in llms) == samples[0]["payload"]["tokens_total"] == 30
    total = usage_ledger.aggregate([{"id": "fixture-agent", "engine": {"model_id": "claude-code"}}])["by_agent"]["fixture-agent"]["total"]
    assert total["tokens_total"] == 30 and total["measured_tokens"] == 30
    assert total["calls"] == 1
    assert Counter(event["kind"] for event in events)["tool.completed"] == 2
    activity_tools = [event for event in events if event["kind"] == "tool.call"]
    assert activity_tools and all("span_id" not in event["payload"] for event in activity_tools)
    assert "_trace_context" not in json.dumps(result, default=str)


async def test_a_node_the_adapter_cannot_trace_keeps_its_activity_tool_spans(trace_root, real_adapter_boundary):
    """어댑터가 span 을 쓸 수 없는 호출(에이전트 id 가 없는 모델 노드 - 원장의 세션 문맥이 비어 추적이 꺼진다)은 `_trace_observed` 를 달지
    않는다. 달면 러너가 Activity 도구 행에서 span 을 빼는데 어댑터도 span 을 쓰지 않아, 그 도구 호출이 Trace 에서 통째로 사라진다."""
    factory, calls = real_adapter_boundary
    runner = make_runner(team([node("worker", transport="headless")], [], "worker"),
                         trace_root / "runs", factory=factory, mock_headless=True)
    result = await runner.run()
    assert result["status"] == "completed" and len(calls) == 1
    events = rows(trace_root, kind="work")
    assert not [event for event in events if event["kind"].startswith("llm.") or event["kind"] in {"tool.started", "tool.completed"}]
    activity_tools = [event for event in events if event["kind"] == "tool.call"]
    assert len(activity_tools) == 2 and all(event["payload"].get("span_id") for event in activity_tools)
    tools = [span for span in tracking.fold_spans(events) if span["kind"] == "tool"]
    assert len(tools) == 2 and {span["status"] for span in tools} == {"observed"}


async def test_codex_tool_items_the_trace_does_not_follow_keep_their_activity_spans(trace_root, real_adapter_boundary, monkeypatch):
    """Codex 의 진행 이벤트는 원장이 따라가지 않는 항목 - 자식 에이전트(`collab_tool_call`)와 다른 이름의 파일 변경(`apply_patch`) - 도 도구로 낸다.
    그 Activity 행은 span 을 지키고, 따라가는 명령 실행만 어댑터 span 하나로 센다. 도구 호출이 Trace 에서 사라지지도 두 번 세이지도 않는다."""
    factory, _ = real_adapter_boundary
    stream = [
        {"type": "thread.started", "thread_id": "invented-thread"},
        {"type": "turn.started"},
        {"type": "item.started", "item": {"id": "command-one", "type": "command_execution", "command": ARGUMENT}},
        {"type": "item.completed", "item": {"id": "command-one", "type": "command_execution", "exit_code": 0, "status": "completed"}},
        {"type": "item.started", "item": {"id": "child-one", "type": "collab_tool_call", "tool": "spawn_agent", "prompt": ARGUMENT}},
        {"type": "item.completed", "item": {"id": "child-one", "type": "collab_tool_call", "tool": "spawn_agent", "status": "completed"}},
        {"type": "item.completed", "item": {"id": "patch-one", "type": "apply_patch", "changes": [{"path": ARGUMENT}]}},
        {"type": "item.completed", "item": {"id": "answer", "type": "agent_message", "text": OUTPUT}},
        {"type": "turn.completed", "usage": {"input_tokens": 13, "output_tokens": 3}},
    ]

    async def run(args, *, on_line=None, **kwargs):
        for event in stream:
            if on_line is not None:
                on_line(json.dumps(event))
            await asyncio.sleep(0)
        if "-o" in args:
            Path(args[args.index("-o") + 1]).write_text(OUTPUT, encoding="utf-8")
        return ProcResult(0, "\n".join(json.dumps(event) for event in stream), "", .125)

    monkeypatch.setattr(codex_cli, "run_cli", run)
    result = await make_runner(team([node("worker", agent_ref="fixture-agent", transport="headless")], [], "worker"),
                               trace_root / "runs", factory=factory, mock_headless=True).run()
    assert result["status"] == "completed"
    events = rows(trace_root, kind="work")
    activity = {event["summary"].split()[0]: event for event in events if event["kind"] == "tool.call"}
    assert set(activity) == {"shell", "spawn_agent", "patch"}
    assert "span_id" not in activity["shell"]["payload"]                        # 어댑터 span 이 센다
    assert activity["spawn_agent"]["payload"].get("span_id") and activity["patch"]["payload"].get("span_id")
    tools = [span for span in tracking.fold_spans(events) if span["kind"] == "tool"]
    assert sorted(span.get("tool") or span["status"] for span in tools) == ["command_execution", "observed", "observed"]


async def test_parallel_runner_nodes_have_separate_parents_and_invocation_ids(trace_root, real_adapter_boundary):
    factory, _ = real_adapter_boundary
    struct = team([node("a", agent_ref="fixture-agent", transport="headless"),
                   node("b", agent_ref="fixture-agent", transport="headless")], [], "a")
    result = await make_runner(struct, trace_root / "runs", factory=factory, mock_headless=True).run()
    assert result["status"] == "completed"
    folded = tracking.fold_spans(rows(trace_root, kind="work"))
    turns = {span["span_id"] for span in folded if span["kind"] == "turn"}
    children = [span for span in folded if span["kind"] in {"llm", "tool"}]
    assert len(turns) == 2 and len(children) == 8
    assert len({span["span_id"] for span in children}) == 8
    assert Counter(span["parent_span_id"] for span in children) == Counter({parent: 4 for parent in turns})


async def test_audit_emit_failure_does_not_change_a_real_runner_result(trace_root, real_adapter_boundary, monkeypatch):
    factory, _ = real_adapter_boundary
    struct = team([node("worker", agent_ref="fixture-agent", transport="headless")], [], "worker")
    baseline = await make_runner(copy.deepcopy(struct), trace_root / "before" / "runs", factory=factory, mock_headless=True).run()

    def broken(*args, **kwargs):
        raise OSError("Fixture audit unavailable")

    monkeypatch.setattr(audit, "emit", broken)
    result = await make_runner(copy.deepcopy(struct), trace_root / "after" / "runs", factory=factory, mock_headless=True).run()
    assert result["status"] == baseline["status"] == "completed"
    assert result["final_output"] == baseline["final_output"]
    assert len(result["call_executions"]) == len(baseline["call_executions"]) == 1
    for key in ("status", "tokens", "tokens_estimated", "cost_usd", "error"):
        assert result["call_executions"][0].get(key) == baseline["call_executions"][0].get(key)

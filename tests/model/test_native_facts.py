"""벤더가 스스로 보고한 실행 사실(`AdapterResult.native`)과 자식 세션의 토큰 — D130.

노드 하나가 벤더 안에서 자식을 띄우면 예전엔 (1) 자식이 있었다는 사실이 답에 섞여 사라졌고 (2) 자식이 쓴 토큰이
합계에서 빠졌다. 표본은 2026-09-28 에 이 기계에서 받은 출력의 모양이다(claude 2.1.283 · codex 0.155.1).
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from backend.executor.adapters import claude_cli, codex_cli
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter, _model_usage_totals, _native_facts
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import descendant_usage, native_facts, stream_events
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT

# ── claude ─────────────────────────────────────────────────────────────
IDLE_STATS = {"spawned": 0, "requested": {"background": 0, "foreground": 0, "unset": 0}, "started_in_background": 0,
              "max_depth": 0, "spawned_by_subagents": 0, "completed": 0, "failed": 0,
              "killed": {"parent": 0, "user": 0, "system": 0},
              "refused": {"depth_limit": 0, "concurrency_limit": 0, "budget": 0}, "by_type": {}}
SOLO = {
    "type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": "s-1", "num_turns": 6,
    "total_cost_usd": 0.2466588,
    "usage": {"input_tokens": 10, "cache_creation_input_tokens": 37010, "cache_read_input_tokens": 222694,
              "output_tokens": 5406},
    "modelUsage": {"claude-sonnet-5": {"inputTokens": 10, "outputTokens": 5406, "cacheReadInputTokens": 222694,
                                       "cacheCreationInputTokens": 37010, "costUSD": 0.2466588}},
    "permission_denials": [], "terminal_reason": "completed", "subagent_stats": IDLE_STATS,
}
# 자식 둘을 haiku 로 띄운 호출 — usage 는 주 루프만, modelUsage 는 전부
FANNED = {
    **SOLO,
    "usage": {"input_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 900,
              "output_tokens": 50},
    "modelUsage": {
        "claude-sonnet-5": {"inputTokens": 100, "outputTokens": 50, "cacheReadInputTokens": 900,
                            "cacheCreationInputTokens": 0, "costUSD": 0.01},
        "claude-haiku-4-5": {"inputTokens": 4000, "outputTokens": 700, "cacheReadInputTokens": 1000,
                             "cacheCreationInputTokens": 0, "costUSD": 0.02},
    },
    "subagent_stats": {**IDLE_STATS, "spawned": 2, "completed": 1, "failed": 1, "max_depth": 1,
                       "refused": {"depth_limit": 1, "concurrency_limit": 2, "budget": 0},
                       "by_type": {"Explore": 2}},
    "permission_denials": [{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "rm -rf x"}}],
}


def _claude(obj):
    return ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})._parse(
        ProcResult(0, json.dumps(obj), "", 0.1, False), None)


def test_a_call_without_children_reports_no_native_facts():
    res = _claude(SOLO)
    assert res.ok and res.native == {}
    assert res.tokens == {"input": 10 + 37010 + 222694, "output": 5406, "cached": 37010 + 222694, "requests": 6}


def test_children_are_counted_and_their_tokens_are_in_the_total():
    res = _claude(FANNED)
    # usage 만 보면 입력 1,000 · 출력 50 이다 — 자식 몫(5,000 · 700)이 빠진다
    assert res.tokens["input"] == 1000 + 5000 and res.tokens["output"] == 50 + 700
    assert res.tokens["cached"] == 900 + 1000 and res.tokens["requests"] == 6
    assert res.native["subagents"] == {"spawned": 2, "completed": 1, "failed": 1, "refused": 3, "max_depth": 1}
    assert res.native["models"] == {
        "claude-sonnet-5": {"input": 1000, "output": 50, "cost_usd": 0.01},
        "claude-haiku-4-5": {"input": 5000, "output": 700, "cost_usd": 0.02},
    }
    assert res.native["permission_denials"] == [{"tool": "Bash"}]


def test_model_usage_never_lowers_a_total():
    """`modelUsage` 가 비었거나 더 작으면 `usage` 를 그대로 둔다 — 아는 것을 덜 세지 않는다."""
    res = _claude({**SOLO, "modelUsage": {}})
    assert res.tokens["input"] == 10 + 37010 + 222694
    res = _claude({**SOLO, "modelUsage": {"m": {"inputTokens": 1, "outputTokens": 1}}})
    assert res.tokens["input"] == 10 + 37010 + 222694 and res.tokens["output"] == 5406


@pytest.mark.parametrize("value", [None, [], "x", {}, {"m": "x"}])
def test_a_broken_model_usage_table_is_ignored(value):
    totals = _model_usage_totals(value)
    assert totals is None or totals == {"input": 0, "output": 0, "cached": 0}
    assert _native_facts({"modelUsage": value, "subagent_stats": "x", "permission_denials": "x"}) == {}


ASKED = "claude-opus-5-6"
OTHER = "claude-opus-4-8"
NOTICE = {"type": "system", "subtype": "model_refusal_fallback", "original_model": ASKED, "fallback_model": OTHER, "direction": "retry"}
INIT = {"type": "system", "subtype": "init", "model": ASKED}


def _assistant(model, **fields):
    return {"type": "assistant", "message": {"model": model}, **fields}


@pytest.mark.parametrize("requested,frames,result,endpoint,expected", [
    (ASKED, [NOTICE, _assistant(ASKED)], SOLO, False, None),  # 옛 알림은 자식의 것일 수 있다
    (ASKED, [_assistant(OTHER), _assistant(ASKED), _assistant(OTHER, parent_tool_use_id="tool")], FANNED, False, None),
    (ASKED, [{**NOTICE, "scope": "local"}], SOLO, False, None),
    (ASKED, [_assistant(OTHER, parent_tool_use_id="child")], SOLO, False, None),
    (ASKED, [_assistant("unknown")], SOLO, False, None),
    (ASKED, [_assistant("<synthetic>")], SOLO, False, None),
    (ASKED, [_assistant(ASKED + "-20261221")], SOLO, False, None),
    (ASKED, [_assistant(ASKED + "@20261221")], SOLO, False, None),
    (ASKED, [_assistant("us.anthropic.claude-opus-5-6-v1:0")], SOLO, False, None),  # 같은 모델의 다른 표기다
    (ASKED, [_assistant("anthropic/claude-opus-5.6")], SOLO, False, None),
    (ASKED, None, {**SOLO, "modelUsage": {"us.anthropic.claude-opus-5-6-v1:0": SOLO["modelUsage"]["claude-sonnet-5"]}}, False, None),
    (ASKED + "[1m]", [_assistant(ASKED)], SOLO, False, None),
    ("opus", [INIT, _assistant(ASKED)], SOLO, False, None),
    ("opus", [{**INIT, "model": "opus"}, _assistant(ASKED)], SOLO, False, None),
    ("opus", [_assistant(OTHER)], SOLO, False, None),
    (None, None, SOLO, False, None),
    (ASKED, None, FANNED, False, None),
    (ASKED, None, SOLO, True, None),
    (ASKED, [_assistant(OTHER)], SOLO, True, None),
    (ASKED, [NOTICE], SOLO, True, OTHER),
    ("opus", [INIT, _assistant(OTHER)], SOLO, False, OTHER),
    (None, [INIT, NOTICE], SOLO, False, OTHER),
    (None, [INIT, NOTICE, _assistant(OTHER), {**INIT, "model": OTHER}, _assistant(OTHER)], SOLO, False, OTHER),  # 넘어간 뒤에 시작 줄이 한 번 더 왔다
    (ASKED, [_assistant(OTHER + "-20261101"), _assistant("<synthetic>")], SOLO, False, OTHER + "-20261101"),
])
def test_claude_only_attributes_a_known_main_answer(tmp_path, monkeypatch, requested, frames, result, endpoint, expected):
    async def fake(*args, **kw):
        return ProcResult(0, "\n".join(map(json.dumps, [*(frames or []), result])), "", 0.1)

    monkeypatch.setattr(claude_cli, "run_cli", fake)
    monkeypatch.setattr(claude_cli, "isolated_claude_config", lambda **kw: tmp_path)
    monkeypatch.setattr(claude_cli, "endpoint_claude_config", lambda *a, **kw: tmp_path)
    monkeypatch.setattr(claude_cli, "accepts_thinking_display", lambda cmd: False)
    entry = {"id": "claude-code", "endpoint": {"id": "test", "base_url": "https://example.invalid"} if endpoint else None}
    adapter, events = ClaudeCLIAdapter(entry), []
    res = asyncio.run(adapter.call("test", {"id": "n", "model": {"submodel": requested}}, tmp_path, on_progress=events.append if frames is not None else None))
    assert res.ok and res.native.get("answered_by") == expected
    if expected and requested in (None, "opus"):
        assert res.native["requested_model"] == ASKED
    if not endpoint:
        before = _claude(result)
        assert res.tokens == before.tokens and res.cost_usd == before.cost_usd
        if not expected:
            assert res.native == before.native
    assert events == ([{"kind": "status", "node": "n", "text": f"{expected} answered instead of {ASKED}"}] if expected else [])


# ── codex ──────────────────────────────────────────────────────────────
ROOT, CHILD, GRAND, OTHER = "01a0-root", "01a0-child", "01a0-grand", "01a0-other"


def _rollout(home: Path, thread: str, root: str, *, depth: int = 0, usage=None, mtime: float = 1000.0) -> Path:
    path = home / "sessions" / "2026" / "09" / "28" / f"rollout-2026-09-28T13-57-03-{thread}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {"type": "session_meta", "payload": {"session_id": root, "id": thread, "cli_version": "0.155.1"}}
    if depth:
        meta["payload"]["parent_thread_id"] = root
        meta["payload"]["source"] = {"subagent": {"thread_spawn": {"parent_thread_id": root, "depth": depth}}}
    rows = [meta]
    for total in usage or []:
        rows.append({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": total}}})
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _used(inp, cached, out):
    return {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out, "total_tokens": inp + out}


def test_child_threads_are_found_by_their_root_and_summed(tmp_path):
    _rollout(tmp_path, ROOT, ROOT, usage=[_used(41053, 29952, 137)])                      # 부모 자신 — 세지 않는다
    _rollout(tmp_path, CHILD, ROOT, depth=1, usage=[_used(100, 0, 1), _used(41895, 24064, 496)])   # 누적 — 마지막 것
    _rollout(tmp_path, GRAND, ROOT, depth=2, usage=[_used(1000, 0, 10)])
    _rollout(tmp_path, OTHER, OTHER, usage=[_used(7, 0, 7)])                                # 같은 홈의 다른 호출
    tokens, family = descendant_usage(tmp_path, 900.0, ROOT)
    assert tokens == {"input": 41895 + 1000, "cached": 24064, "output": 496 + 10, "total": 42391 + 1010}
    assert family == {"spawned": 2, "max_depth": 2}


def test_rollouts_older_than_the_call_are_not_opened(tmp_path):
    _rollout(tmp_path, CHILD, ROOT, depth=1, usage=[_used(5, 0, 5)], mtime=100.0)
    assert descendant_usage(tmp_path, 900.0, ROOT) == ({}, {})


@pytest.mark.parametrize("thread", [None, "", "nope"])
def test_no_thread_or_no_children_gives_nothing(tmp_path, thread):
    _rollout(tmp_path, CHILD, ROOT, depth=1, usage=[_used(5, 0, 5)])
    assert descendant_usage(tmp_path, 0.0, thread) == ({}, {})
    assert descendant_usage(tmp_path / "missing", 0.0, ROOT) == ({}, {})


def test_a_broken_rollout_is_skipped(tmp_path):
    good = _rollout(tmp_path, CHILD, ROOT, depth=1, usage=[_used(5, 1, 5)])
    (good.parent / "rollout-2026-09-28T13-57-04-broken.jsonl").write_text("not json\n", encoding="utf-8")
    os.utime(good.parent / "rollout-2026-09-28T13-57-04-broken.jsonl", (1000.0, 1000.0))
    assert descendant_usage(tmp_path, 900.0, ROOT) == ({"input": 5, "cached": 1, "output": 5, "total": 10},
                                                      {"spawned": 1, "max_depth": 1})


def _item(kind, item_type, **fields):
    return json.dumps({"type": kind, "item": {"type": item_type, **fields}})


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["HighRiskCyberActivity", "AReasonAddedLater", None])
async def test_codex_only_reports_the_reroute_notification(tmp_path, monkeypatch, reason):
    message = "model rerouted: gpt-6-luna -> gpt-6-astra (HighRiskCyberActivity)"
    lines = [_item("item.completed", "agent_message", text=message), _item("item.completed", "error", message="other " + message),
             _item("item.completed", "error", message=message + " extra"), _item("item.started", "error", message=message),
             _item("item.completed", "error", message=message, severity="warning"), _item("item.completed", "error", message=message.replace(" -> ", " to "))]
    if reason:
        lines.append(_item("item.completed", "error", message=message.replace("HighRiskCyberActivity", reason)))
    lines.append(_item("item.completed", "agent_message", text="done"))

    async def fake(*args, **kw):
        return ProcResult(0, "\n".join(lines), "", 0.1)

    monkeypatch.setattr(codex_cli, "run_cli", fake)
    monkeypatch.setattr(codex_cli, "isolated_codex_home", lambda **kw: tmp_path)
    adapter, events = codex_cli.CodexCLIAdapter({"id": "codex", "cli_model": "gpt-6-luna"}), []
    res = await adapter.call("test", {"id": "n"}, tmp_path, on_progress=events.append)
    assert res.ok and res.text == "done"
    assert res.native.get("answered_by") == ("gpt-6-astra" if reason else None)
    assert events == ([] if not reason else [{"kind": "status", "node": "n", "text": "gpt-6-astra answered instead of gpt-6-luna"}])


def test_spawn_items_in_the_stream_are_counted_once():
    stdout = "\n".join([
        _item("item.started", "collab_tool_call", id="i1", tool="spawn_agent", prompt="read notes", status="in_progress"),
        _item("item.completed", "collab_tool_call", id="i1", tool="spawn_agent", status="completed"),
        _item("item.started", "collab_tool_call", id="i2", tool="spawn_agent", status="in_progress"),
        _item("item.completed", "collab_tool_call", id="i2", tool="spawn_agent", status="failed"),
        _item("item.started", "collab_tool_call", id="i3", tool="wait", status="in_progress"),
        _item("item.completed", "web_search", id="w1", query="nabla"),
        _item("item.completed", "agent_message", id="m1", text="collab_tool_call web_search"),   # 글자만 같은 줄
    ])
    assert native_facts(stdout) == {"subagents": {"spawned": 2, "failed": 1}, "web_searches": 1}
    assert native_facts(_item("item.completed", "agent_message", text="hi")) == {}


@pytest.mark.parametrize("line,expected", [
    (_item("item.started", "collab_tool_call", id="c1", tool="wait", prompt=None),
     [{"kind": "tool", "tool": "wait", "target": "", "call_id": "c1"}]),
    (_item("item.started", "collab_tool_call", id="c2", tool="spawn_agent", prompt="read  the\nnotes"),
     [{"kind": "tool", "tool": "spawn_agent", "target": "read the notes", "call_id": "c2"}]),
    (_item("item.completed", "collab_tool_call", id="c1", tool="wait", status="completed"),
     [{"kind": "result", "call_id": "c1", "ok": True}]),
    (_item("item.completed", "collab_tool_call", id="c2", tool="spawn_agent", status="failed"),
     [{"kind": "result", "call_id": "c2", "ok": False}]),
    (_item("item.started", "web_search", id="w1", query="nabla orchestration"),
     [{"kind": "tool", "tool": "web_search", "target": "nabla orchestration", "call_id": "w1"}]),
    (_item("item.started", "mcp_tool_call", id="m1", server="docs", tool="search"),
     [{"kind": "tool", "tool": "docs.search", "target": "", "call_id": "m1"}]),
])
def test_delegation_and_search_show_up_as_progress(line, expected):
    assert stream_events(line) == expected


# ── 러너는 해석하지 않고 기록에 옮긴다 ─────────────────────────────────
class _Fanning:
    """자식을 띄웠다고 보고하는 가짜 어댑터."""

    supports_session = False
    supports_manifest_resume = False

    def __init__(self, entry, native):
        self.model_entry, self.model_id, self._native = entry, entry["id"], native

    async def call(self, prompt, node_spec, workspace_dir, **_kw):
        return AdapterResult(text="done", duration=0.01, tokens={"input": 6000, "output": 750}, native=self._native)


@pytest.mark.parametrize("native", [{"subagents": {"spawned": 2, "completed": 2}}, {}])
def test_the_runner_copies_native_facts_into_both_records(tmp_path, native):
    entry = {"id": "fan", "provider": "test", "interface": "cli", "command": "fan", "cli_model": "m",
             "submodels": ["m"], "agentic": True, "pricing": None}
    struct = {"meta": {"id": "p", "name": "p", "status": "draft"},
              "graph": {"nodes": [{"id": "a", "model": {"id": "fan"}, "role_prompt": "답하라"}], "final_output": "a"},
              "policy": {}}
    runner = TeamRunner(struct, "질문", registry_dir=REPO_ROOT / "registry", runs_root=tmp_path,
                        adapter_factory=lambda e: _Fanning(e, native), models=[entry], timeout_grace=0.0)
    out = asyncio.run(runner.run())
    assert out["status"] == "completed"
    node, call = out["node_executions"][0], runner.call_executions[0]
    if native:
        assert node["native"] == native and call["native"] == native
    else:
        assert "native" not in node and "native" not in call      # 없는 것을 빈 칸으로 싣지 않는다

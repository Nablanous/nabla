"""새 호출 원장의 재시도/폴백 계량과 옛 노드 원장 읽기 호환을 검증한다."""
from __future__ import annotations

import json
import copy

import pytest

from backend import usage_ledger
from backend.composite import resolve_agents
from backend.executor.adapters.base import Adapter, AdapterResult
from backend.executor.team_runner import TeamRunner
from _m2_helpers import MODELS, REGISTRY, edge, make_runner, node, team


def usage_row(model, total, **extra):
    return {"agent_id": "researcher", "model": model, "tokens": {"total": total},
            "tokens_estimated": False, **extra}


def test_old_and_new_usage_records_are_read_without_double_counting_or_rewriting(tmp_path, monkeypatch):
    old = {"timestamp": "2026-09-09", "node_executions": [usage_row("primary", 11)]}
    new = {"timestamp": "2026-09-09", "platform_agent": "nabla",
           "node_executions": [usage_row("fallback", 22)],
           "call_executions": [usage_row("primary", 10, status="failed"), usage_row("fallback", 22)]}
    paths = []
    for name, doc in (("old", old), ("new", new)):
        path = tmp_path / name / "run.json"
        path.parent.mkdir()
        path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        paths.append(path)
    before = [path.read_bytes() for path in paths]
    monkeypatch.setattr(usage_ledger, "_run_files", lambda: ((str(path), path.stat()) for path in paths))
    monkeypatch.setattr(usage_ledger, "_cache", {})
    result = usage_ledger.aggregate([])
    assert result["by_model"]["primary"]["total"]["tokens_total"] == 21
    assert result["by_model"]["fallback"]["total"]["tokens_total"] == 22
    assert result["by_agent"]["researcher"]["total"]["calls"] == 3
    # D136 전 run 의 `platform_agent: "nabla"` 는 설계 어시스턴트 Del 의 호출로 센다 — 옛 이름의 줄이 따로 생기지 않는다
    assert result["by_agent"]["del"]["total"]["calls"] == 2 and "nabla" not in result["by_agent"]
    assert [path.read_bytes() for path in paths] == before


def test_empty_attempt_ledger_does_not_resurrect_noncall_node_records():
    doc = {"call_executions": [], "node_executions": [usage_row("primary", 999)]}
    assert usage_ledger._compress(doc)["entries"] == []


def test_attempt_visible_text_estimates_remain_estimated_and_unknown_remains_unknown():
    doc = {"call_executions": [
        usage_row("a", None, visible_text_tokens={"input": 10, "output": 2, "total": 12}),
        usage_row("a", None),
        usage_row("a", 0),
    ]}
    aggregate = usage_ledger.empty()
    for row in usage_ledger._compress(doc)["entries"]:
        usage_ledger._add(aggregate, row)
    assert aggregate["estimated_tokens"] == 12
    assert aggregate["text_estimated_calls"] == aggregate["unknown_calls"] == aggregate["measured_calls"] == 1
    assert aggregate["cost_usd"] is None


@pytest.mark.parametrize("success", [True, False])
@pytest.mark.parametrize("detailed_tokens", [True, False], ids=["model-pricing", "total-only-tokens"])
async def test_failed_fallback_attempts_keep_their_model_and_usage(tmp_path, success, detailed_tokens):
    spec = resolve_agents(team([node("research", agent_ref="researcher", model={"id": "claude-code"},
        fallback_models=[{"id": "codex"}, {"id": "kimi"}])], [], "research",
        policy={"retry_per_node": 0, "max_total_calls": 3}), agent_lookup=lambda _: {
            "id": "researcher", "runtime": "cli", "engine": {"model_id": "claude-code"}})
    amounts = {"claude-code": 110, "codex": 220, "kimi": 330}
    rates = {"claude-code": 1_000, "codex": 2_000, "kimi": 3_000}
    models = [{**entry, "pricing": {"input_per_mtok": rates[entry["id"]], "output_per_mtok": 0}}
              if entry["id"] in rates else dict(entry) for entry in MODELS]
    class WithUsage(Adapter):
        async def call(self, _prompt, node_spec, _workspace, **_kwargs):
            mid = node_spec["model"]["id"]
            ok = mid == "kimi" and success
            tokens = {"total": amounts[mid]}
            if detailed_tokens:
                tokens.update(input=amounts[mid] - 10, output=10)
            return AdapterResult(text="Fixture answer" if ok else "", ok=ok,
                                 error=None if ok else "Transient fixture failure", duration=2,
                                 tokens=tokens, cost_usd=0.01)
    runner = TeamRunner(spec, "Benign fixture", registry_dir=REGISTRY, runs_root=tmp_path,
                        adapter_factory=WithUsage, models=models, timeout_grace=0)
    result = await runner.run()
    assert result["status"] == ("completed" if success else "failed")
    assert [row["model"] for row in result["call_executions"]] == list(amounts)
    assert [row["status"] for row in result["call_executions"]] == ["failed", "failed", "ok" if success else "failed"]
    assert all(row["agent_id"] == "researcher" for row in result["call_executions"])
    assert result["totals"]["tokens"]["total"] == 660
    # 비용은 토큰 × 단가뿐이다 - 입력 · 출력을 못 받고 총량만 받은 호출은 단가가 있어도 모름이고, 어댑터가 보고한 0.01 은 진단 칸에만 남는다
    expected_costs = [(amounts[mid] - 10) * rates[mid] / 1e6 if detailed_tokens else None for mid in amounts]
    if detailed_tokens:
        assert [row["cost_usd"] for row in result["call_executions"]] == pytest.approx(expected_costs)
        assert result["totals"]["cost_usd"] == pytest.approx(sum(expected_costs))
    else:
        assert [row["cost_usd"] for row in result["call_executions"]] == expected_costs
        assert result["totals"]["cost_usd"] == 0
    assert [row["reported_cost_usd"] for row in result["call_executions"]] == [0.01, 0.01, 0.01]
    assert len(result["node_executions"]) == 1
    assert result["node_executions"][0]["model"] == "kimi"
    saved = json.loads((runner.run_dir / "run.json").read_text(encoding="utf-8"))
    assert saved["call_executions"] == result["call_executions"]
    assert [(row["model"], row["tokens"]["total"]) for row in usage_ledger._compress(saved)["entries"]] == list(amounts.items())


async def test_budget_abort_before_json_repair_does_not_create_a_phantom_attempt(tmp_path):
    spec = resolve_agents(team([node("research", output_contract="structured_json")], [], "research",
                              policy={"max_total_calls": 1}))
    class InvalidJSON(Adapter):
        async def call(self, *_args, **_kwargs):
            return AdapterResult(text="Malformed JSON fixture", duration=1, tokens={"total": 123})
    runner = make_runner(spec, tmp_path, factory=InvalidJSON)
    result = await runner.run()
    assert result["status"] == "aborted_budget"
    assert len(result["call_executions"]) == result["totals"]["calls"] == 1
    assert result["totals"]["tokens"]["total"] == 123


async def test_stopped_before_dispatch_creates_no_usage_attempt(tmp_path):
    runner = make_runner(resolve_agents(team([node("research")], [], "research")), tmp_path)
    runner.request_stop()
    result = await runner.run()
    assert result["call_executions"] == []
    assert result["totals"]["calls"] == 0


@pytest.mark.parametrize("status,tokens", [
    ("ok", {}), ("failed", {}), ("timeout", {}), ("timeout", {"total": 17}),
], ids=["success-estimate", "failure-estimate", "timeout-unknown", "timeout-measured"])
async def test_timeout_text_keeps_usage_unknown_without_discarding_measurements(tmp_path, status, tokens):
    spec = resolve_agents(team([node("research")], [], "research", policy={"retry_per_node": 0}))
    class WithText(Adapter):
        async def call(self, *_args, **_kwargs):
            return AdapterResult(text="Partial answer or diagnostic", duration=1, tokens=tokens,
                                 tokens_estimated=False if tokens else True, ok=status == "ok",
                                 error=None if status == "ok" else status)
    result = await make_runner(spec, tmp_path, factory=WithText).run()
    call = result["call_executions"][0]
    assert call["status"] == status
    assert ("visible_text_tokens" in call) == (status != "timeout")
    total = usage_ledger.empty()
    for entry in usage_ledger._compress(result)["entries"]:
        usage_ledger._add(total, entry)
    assert total["unknown_calls"] == (1 if status == "timeout" and not tokens else 0)
    assert total["estimated_calls"] == (1 if status != "timeout" else 0)
    assert total["measured_calls"] == (1 if tokens else 0)
    if tokens:
        assert total["tokens_total"] == 17
    elif status == "timeout":
        assert total["tokens_total"] is None


async def test_resume_accounts_only_new_calls_and_keeps_old_record_unchanged(tmp_path):
    spec = resolve_agents(team([node("research"), node("synthesis")],
                              [edge("research", "synthesis")], "synthesis"))
    previous = {"run_id": "previous-fixture", "node_executions": [{
        "node": "research", "iteration": 1, "model": "claude-code", "status": "ok",
        "output_raw": "Previously collected benign fixture sources", "tokens": {"total": 900}}]}
    original = copy.deepcopy(previous)
    seen = []
    class NewOnly(Adapter):
        async def call(self, _prompt, node_spec, _workspace, **_kwargs):
            seen.append(node_spec["id"])
            return AdapterResult(text="Fixture synthesis", duration=1, tokens={"total": 110})
    runner = make_runner(spec, tmp_path, factory=NewOnly, resume_from=previous)
    result = await runner.run()
    assert result["status"] == "completed"
    assert seen == ["synthesis"]
    assert [row["node"] for row in result["call_executions"]] == ["synthesis"]
    assert result["totals"]["tokens"]["total"] == 110
    assert previous == original

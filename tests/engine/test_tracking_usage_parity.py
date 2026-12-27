"""추적의 호출별 계량은 run 사용량 원장의 실측 · 추정 · 미상과 같다."""
from __future__ import annotations

import copy
import json

import pytest

from backend import audit, db, roster, storage, tracking, usage_ledger
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor import team_runner
from _m2_helpers import make_runner, node, team
from _optional import needs_index_workspace


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Tracking tests must not launch a real TUI")

    monkeypatch.setattr(team_runner, "PtySession", refuse)


@pytest.mark.parametrize("tokens,estimated,text,ok,error", [
    ({"input": 11, "output": 7, "cached": 4, "requests": 2}, False, "answer", True, None),
    ({"total": 19}, False, "answer", True, None),
    ({"input": 0, "output": 0, "total": 0}, False, "answer", True, None),
    ({"input": 9, "output": 3}, True, "answer", True, None),
    ({}, False, "visible answer", True, None),
    ({}, False, "", False, "timeout"),
    ({"input": -1, "output": True}, False, "", False, "fixture_error"),
])
@pytest.mark.parametrize("platform_agent", [None, "del"])
async def test_usage_sample_matches_finalized_call_and_aggregate(tmp_path, monkeypatch, tokens, estimated, text, ok, error, platform_agent):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(roster, "get_agent", lambda ident: None)
    monkeypatch.setattr(usage_ledger._db, "available", lambda: False)
    usage_ledger._cache.clear()

    class FixtureAdapter(MockAdapter):
        async def call(self, *args, **kwargs):
            return AdapterResult(text=text, duration=.125, tokens=copy.deepcopy(tokens), tokens_estimated=estimated,
                                 ok=ok, error=error)

    runner = make_runner(team([node("worker", agent_ref="fixture-agent", transport="headless")], [], "worker"),
                         tmp_path / "runs", factory=FixtureAdapter, mock_headless=True)
    runner.platform_agent = platform_agent
    result = await runner.run()
    if platform_agent:
        # 실제 서버도 LocalExecHost 가 run 종료 뒤 source/platform_agent 를 같은 저장 문으로 적는다.
        storage.update_run(runner.run_id, {"source": "chat", "platform_agent": platform_agent})
    before = copy.deepcopy(result["call_executions"])
    assert len(before) == 1
    assert audit.flush()
    samples = [json.loads(line) for path in (tmp_path / "audit").glob("*.jsonl")
               for line in path.read_text(encoding="utf-8").splitlines() if json.loads(line)["kind"] == "usage.sample"]
    assert len(samples) == 1
    assert samples[0]["agent_id"] == "fixture-agent"
    payload = samples[0]["payload"]
    observed = usage_ledger.empty()
    usage_ledger._add(observed, {"tokens": {"input": payload["tokens_in"], "output": payload["tokens_out"],
                                          "total": payload["tokens_total"], "cached": payload["tokens_cached"],
                                          "requests": payload["requests"]},
                                 "tokens_estimated": payload["estimated"], "token_source": payload["token_source"],
                                 "cost_usd": payload["cost_usd"], "seconds": payload["seconds"]})
    aggregate = usage_ledger.aggregate([{"id": "fixture-agent", "engine": {"model_id": "claude-code"}}])
    assert observed == aggregate["by_agent"]["fixture-agent"]["total"]
    if platform_agent:
        assert observed == aggregate["by_agent"][platform_agent]["total"]
        assert payload["platform_agent"] == platform_agent
    assert result["call_executions"] == before
    assert payload["span_id"] == f"usage:{runner.run_id}:1"
    assert samples[0]["ref"] == f"call:{runner.run_id}/0"
    assert payload["parent_span_id"] == f"turn:run:{runner.run_id}/worker:1"
    if not ok and not tokens:
        assert payload["tokens_total"] is None and observed["unknown_calls"] == 1
    if not tokens and ok:
        assert payload["token_source"] == "visible_text_estimate" and observed["estimated_calls"] == 1


@needs_index_workspace
async def test_retries_each_have_one_sample_from_the_finalized_call(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(roster, "get_agent", lambda ident: None)
    monkeypatch.setattr(usage_ledger._db, "available", lambda: False)
    usage_ledger._cache.clear()

    class RetryingAdapter(MockAdapter):
        calls = 0

        async def call(self, *args, **kwargs):
            self.calls += 1
            return AdapterResult(text="answer", duration=.25, tokens={"total": self.calls * 10},
                                 tokens_estimated=self.calls == 2, ok=self.calls == 2,
                                 error="fixture_error" if self.calls == 1 else None)

    struct = team([node("worker", agent_ref="fixture-agent", transport="headless")], [], "worker", policy={"retry_per_node": 1})
    runner = make_runner(struct, tmp_path / "runs", factory=RetryingAdapter, mock_headless=True)
    result = await runner.run()
    assert result["status"] == "completed" and len(result["call_executions"]) == 2
    assert audit.flush()
    samples = [json.loads(line) for path in (tmp_path / "audit").glob("*.jsonl")
               for line in path.read_text(encoding="utf-8").splitlines() if json.loads(line)["kind"] == "usage.sample"]
    indexed = db._calls_rows(runner.run_id, result)
    assert [row["seq"] for row in indexed] == [0, 1]
    assert [sample["ref"] for sample in samples] == [f"call:{row['run_id']}/{row['seq']}" for row in indexed]
    total = usage_ledger.aggregate([{"id": "fixture-agent", "engine": {"model_id": "claude-code"}}])["by_agent"]["fixture-agent"]["total"]
    assert sum(sample["payload"]["tokens_total"] for sample in samples) == total["tokens_total"] == 30
    assert sum(not sample["payload"]["estimated"] for sample in samples) == total["measured_calls"] == 1
    assert sum(sample["payload"]["estimated"] for sample in samples) == total["estimated_calls"] == 1
    assert len({sample["payload"]["span_id"] for sample in samples}) == 2


@pytest.mark.parametrize("mock_source", ["adapter", "environment"])
async def test_mock_run_keeps_call_records_but_has_no_usage_samples(tmp_path, monkeypatch, mock_source):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(roster, "get_agent", lambda ident: None)
    monkeypatch.setattr(usage_ledger._db, "available", lambda: False)
    usage_ledger._cache.clear()

    class FixtureAdapter(MockAdapter):
        pass

    if mock_source == "environment":
        monkeypatch.setenv("NABLA_MOCK", "1")
    runner = make_runner(team([node("worker", agent_ref="fixture-agent", transport="headless")], [], "worker"),
                         tmp_path / "runs", factory=MockAdapter if mock_source == "adapter" else FixtureAdapter,
                         mock_headless=True)
    result = await runner.run()
    assert result["status"] == "completed" and result["mock_run"] is True
    assert runner._mock_adapter_used is (mock_source == "adapter")
    assert len(result["call_executions"]) == 1 and result["call_executions"][0]["tokens"]["total"] > 0
    assert audit.flush()
    rows = [json.loads(line) for path in (tmp_path / "audit").glob("*.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()]
    assert "usage.sample" not in {row["kind"] for row in rows}
    assert {"run_start", "run_end", "node_start", "node_end", "session.started"} <= {row["kind"] for row in rows}
    aggregate = usage_ledger.aggregate([{"id": "fixture-agent", "engine": {"model_id": "claude-code"}}])
    assert aggregate == {"by_agent": {}, "by_model": {}, "days": []}
    assert tracking.projection(data_root=tmp_path)["agents"]["fixture-agent"]["usage"] == usage_ledger.empty()

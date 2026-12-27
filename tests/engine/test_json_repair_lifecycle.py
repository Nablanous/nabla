"""JSON 재출력 호출도 일반 호출과 같은 실패·중지 상태로 기록한다."""
from __future__ import annotations

import asyncio
import json

import pytest

from backend.composite import resolve_agents
from backend.executor.adapters.base import Adapter, AdapterResult
from backend.executor.team_runner import TeamRunner
from _m2_helpers import MODELS, REGISTRY, events_of, make_runner, node, team


def structure():
    return resolve_agents(team(
        [node("research", output_contract="structured_json", output_schema={"sources": []})],
        [], "research", policy={"max_total_calls": 2, "retry_per_node": 0}))


@pytest.mark.parametrize("second,expected", [
    (AdapterResult(text="", duration=1, ok=False, error="timeout"), "timeout"),
    (AdapterResult(text='{"sources":[]}', duration=1, ok=False, error="transport failed"), "failed"),
    (AdapterResult(text="still prose", duration=1, ok=True), "parse_error"),
    (AdapterResult(text='{"sources":[]}', duration=1, ok=True), "ok"),
])
async def test_repair_result_respects_adapter_failure_before_parsing(tmp_path, second, expected):
    class ReplySequence(Adapter):
        calls = 0
        async def call(self, *_args, **_kwargs):
            self.calls += 1
            return AdapterResult(text="plain first reply", duration=1, ok=True) if self.calls == 1 else second
    runner = make_runner(structure(), tmp_path, factory=ReplySequence)
    result = await runner.run()
    assert result["node_executions"][0]["status"] == expected
    end = next(event for event in events_of(runner) if event["event"] == "node_end")
    assert end["status"] == expected
    assert result["status"] == ("completed" if expected == "ok" else "failed")
    assert runner.call_count == 2


async def test_stop_during_json_repair_is_recorded_as_stopped(tmp_path):
    repair_started = asyncio.Event()
    class WaitOnRepair(Adapter):
        calls = 0
        async def call(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return AdapterResult(text="plain first reply", duration=1, ok=True)
            repair_started.set()
            await asyncio.Event().wait()
    runner = make_runner(structure(), tmp_path, factory=WaitOnRepair)
    task = asyncio.create_task(runner.run())
    await repair_started.wait()
    runner.request_stop()
    result = await asyncio.wait_for(task, timeout=2)
    assert result["status"] == "stopped"
    assert result["node_executions"][0]["status"] == "stopped"
    assert result["node_states"]["research"]["state"] == "stopped"
    assert runner.call_count == 2


def _literature_team() -> dict:
    """조사 → 검증 → 종합 세 노드 팀 — 지운 예시 팀(`examples/literature-research-demo.json`, 2026-10-11 삭제)의 모양 그대로다.
    구조화 노드 둘은 JSON Schema 꼴 output_schema 의 `required` 목록을 갖는다(가짜 어댑터가 그 칸으로 답을 짓는다)."""
    def schema(*fields: str) -> dict:
        return {"type": "object", "required": list(fields), "properties": {f: {"type": "array"} for f in fields}}
    relay = {"mode": "relay", "payload": "full", "cap": 40000}
    common = {"transport": "headless", "harness_mode": "isolated", "timeout_seconds": 900}
    return {
        "meta": {"id": "literature_research", "name": "Literature research", "status": "draft", "version": 1},
        "policy": {"max_total_calls": 8, "max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 1,
                   "workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "research", "agent_ref": "agy", "model": {"id": "antigravity"}, "role_prompt": "Research the task and cite sources.",
                 "output_contract": "structured_json",
                 "output_schema": schema("sources", "key_findings", "limitations", "unverified_items"), **common},
                {"id": "verification", "agent_ref": "codex", "model": {"id": "codex"}, "role_prompt": "Verify each source.",
                 "output_contract": "structured_json",
                 "output_schema": schema("verdicts", "verified_sources", "corrections", "unverified_items"), **common},
                {"id": "synthesis", "agent_ref": "claude", "model": {"id": "claude-code"}, "role_prompt": "Write the synthesis.",
                 "output_contract": "prose", **common},
            ],
            "edges": [{"from": "research", "to": "verification", "transfer": dict(relay)},
                      {"from": "research", "to": "synthesis", "transfer": dict(relay)},
                      {"from": "verification", "to": "synthesis", "transfer": dict(relay)}],
            "parallel_groups": [], "final_output": "synthesis",
        },
    }


@pytest.mark.parametrize("recover", [False, True], ids=["normal", "all-recoveries"])
async def test_literature_team_completes_with_declared_retry_budget(tmp_path, recover):
    document = _literature_team()
    # 개인 로스터는 읽지 않는다 — 에이전트마다 노드에 적힌 모델로 해소한다.
    model_ids = {item["agent_ref"]: item["model"]["id"] for item in document["graph"]["nodes"]}
    resolved = resolve_agents(document, agent_lookup=lambda aid: {
        "id": aid, "runtime": "cli", "engine": {"model_id": model_ids[aid]},
        "harness_mode": "isolated"})
    calls = {}
    class RetryThenRepair(Adapter):
        async def call(self, _prompt, spec, _workspace, **_kwargs):
            nid = spec["id"]
            calls[nid] = calls.get(nid, 0) + 1
            # 어댑터가 보고하는 비용(0.5)은 비용이 아니다 - 아래 단가(호출마다 0.01)가 이긴다
            measured = {"duration": 2, "tokens": {"input": 100, "output": 10, "total": 110, "requests": 1},
                        "cost_usd": 0.5}
            if recover and calls[nid] == 1:
                return AdapterResult(text="", ok=False, error="Transient fixture failure", **measured)
            if spec.get("output_contract") == "structured_json":
                if recover and calls[nid] == 2:
                    return AdapterResult(text="Malformed JSON fixture", ok=True, **measured)
                fields = spec["output_schema"]["required"]
                return AdapterResult(text=json.dumps({field: [] for field in fields}), ok=True, **measured)
            return AdapterResult(text="Fixture literature synthesis complete.", ok=True, **measured)
    # 비용은 토큰 × 단가뿐이다 - 세 모델 행에 단가를 줘서 호출마다 0.01 달러(입력 100 토큰 × 100 USD / 1M)가 되게 한다
    priced = [{**row, "pricing": {"input_per_mtok": 100.0, "output_per_mtok": 0.0}} if row["id"] in model_ids.values() else row
              for row in MODELS]
    runner = TeamRunner(resolved, "Compare public ways to organize USB cables on a desk.", registry_dir=REGISTRY, runs_root=tmp_path,
                        adapter_factory=RetryThenRepair, models=priced, timeout_grace=0.0)
    result = await runner.run()
    assert result["status"] == "completed"
    assert result["final_output"] == "Fixture literature synthesis complete."
    assert calls == ({"research": 3, "verification": 3, "synthesis": 2} if recover else
                     {"research": 1, "verification": 1, "synthesis": 1})
    assert runner.call_count == (8 if recover else 3)
    assert runner.call_count <= document["policy"]["max_total_calls"] == 8
    assert all(record["status"] == "ok" for record in result["node_executions"])
    assert len(result["node_executions"]) == 3
    assert len(result["call_executions"]) == runner.call_count
    assert result["totals"]["tokens"]["total"] == runner.call_count * 110
    assert result["totals"]["cost_usd"] == pytest.approx(runner.call_count * 0.01)
    assert sum(row["seconds"] for row in result["call_executions"]) == runner.call_count * 2
    from backend import usage_ledger
    aggregate = usage_ledger.empty()
    for row in usage_ledger._compress(result)["entries"]:
        usage_ledger._add(aggregate, row)
    assert aggregate["calls"] == aggregate["requests"] == runner.call_count
    assert aggregate["tokens_total"] == result["totals"]["tokens"]["total"]
    assert aggregate["cost_usd"] == pytest.approx(result["totals"]["cost_usd"])

"""조건부 스폰(0-인스턴스)과 집계 루프 — 실행기 계약.

⚠️ **출신**: 이 세 건은 `test_chi_split.py`(D55) 에 있었다. 그 파일은 χ chi 3분할을
검사하려고 만들어졌고, 스폰 가드는 "조사가 필요 없을 때 워커를 0개 돌리면 리더 재호출이
공짜여야 한다"를 chi 사건에서 발견해 같이 넣어 둔 것이었다. **chi 프리셋이 지워지면서
(D102) 그 파일은 검사 대상을 잃었지만 이 세 건은 안 잃었다** — 최소 합성 구조로만
돌고, 보는 것은 chi 가 아니라 `graph_runner` 의 스폰·집계 의미론이다. 그래서 사건명
파일에서 기능명 파일로 옮겼다(AGENTS.md 「테스트」의 이름 규칙).

여기가 잠그는 계약 셋:
  · 스폰 목록이 비면 **워커도 안 돌고 집계 루프도 안 돈다** — 조건부 스폰의 존재 이유
  · 비지 않으면 예전대로 워커를 돌리고 리더가 통합한다 — 기능 회귀 없음
  · `max_instances` 상한이 목록 길이를 이긴다
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT
from _models import load_models


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"
MODELS = load_models(REGISTRY)


def _run(struct, tmp_path, query="테스트 질의", **mock_kwargs):
    runner = TeamRunner(
        struct, query, registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e, **mock_kwargs), models=MODELS,
        timeout_grace=0.0,
    )
    return asyncio.run(runner.run())


def _spawn_struct(questions: list[str]) -> tuple[dict, dict]:
    """리더가 research_questions 를 내면 워커를 스폰하고 집계로 되돌아오는 최소 구조.

    ⚠️ 노드가 인라인 `model` 을 든다 — `agent_ref` 가 아니다. 로스터는 사용자가 만들거나
    가져온 것만 담으므로 **비어 있는 것이 정상**이고, 없는 id 를 테스트 픽스처에 박으면
    이 파일이 이 기계의 로스터 상태를 타게 된다(밀폐성 붕괴).
    """
    return {
        "meta": {"id": "spawn_probe", "name": "스폰 탐침", "status": "draft",
                 "description": "0-인스턴스 스폰 가드용", "task_tags": ["easy"]},
        "policy": {"max_parallel": 2, "max_total_calls": 10, "on_node_failure": "abort"},
        "graph": {
            "nodes": [
                {"id": "leader", "model": {"id": "claude-code", "submodel": "claude-sonnet-5"},
                 "role_prompt": "리더", "output_contract": "structured_json",
                 "output_schema": {"research_questions": "list", "summary": "str"},
                 "memory": "stateless", "timeout_seconds": 60},
                {"id": "worker", "model": {"id": "claude-code", "submodel": "claude-sonnet-5"},
                 "role_prompt": "워커", "is_template": True,
                 "output_contract": "structured_json", "output_schema": {"result": "str"},
                 "memory": "stateless", "timeout_seconds": 60},
            ],
            "edges": [
                {"from": "leader", "to": "worker",
                 "spawn": {"from_field": "research_questions", "max_instances": 2},
                 "transfer": {"mode": "relay", "payload": "structured_json"}},
                {"from": "worker", "to": "leader", "max_iterations": 1,
                 "transfer": {"mode": "relay", "payload": "structured_json"}},
            ],
            "final_output": "leader",
        },
    }, {
        "leader": [json.dumps({"research_questions": questions, "summary": "리더 1차"}, ensure_ascii=False),
                   json.dumps({"research_questions": [], "summary": "리더 통합"}, ensure_ascii=False)],
        "worker": [json.dumps({"result": "조사 결과"}, ensure_ascii=False)] * 4,
    }


def test_empty_spawn_does_not_recall_the_leader(tmp_path):
    """조사 불필요(빈 목록)면 리더 재호출이 없어야 한다 — 조건부 스폰의 존재 이유."""
    struct, scripted = _spawn_struct([])
    run = _run(struct, tmp_path, scripted=scripted)
    calls = [e["node"] for e in run["node_executions"]]
    assert calls == ["leader"], calls
    assert run["loop_counts"].get("worker->leader") in (None, 0)
    assert run["totals"]["calls"] == 1


def test_nonempty_spawn_still_aggregates(tmp_path):
    """조사가 필요하면 예전대로 워커를 돌리고 리더가 통합한다 — 기능 회귀 없음."""
    struct, scripted = _spawn_struct(["관점 A", "관점 B"])
    run = _run(struct, tmp_path, scripted=scripted)
    nodes = [e["node"] for e in run["node_executions"]]
    assert "worker#0" in nodes and "worker#1" in nodes
    assert run["loop_counts"].get("worker->leader") == 1
    assert any(e["node"] == "leader" and e["iteration"] >= 2 for e in run["node_executions"])


def test_spawn_cap_still_applies(tmp_path):
    struct, scripted = _spawn_struct(["A", "B", "C", "D"])
    run = _run(struct, tmp_path, scripted=scripted)
    workers = [e["node"] for e in run["node_executions"] if e["node"].startswith("worker#")]
    assert len(workers) == 2       # max_instances

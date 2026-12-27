"""조사 → 검증 팀의 독립 조사 두 노드(병렬 그룹)는 실제로 병렬로 돈다 — "Parallel source research" 가 사실이 되게 (R-5, E-14).

예전엔 두 노드가 병렬 그룹 없는 standalone 이라 스케줄러가 하나씩 await 했다(최대 동시성 1, 순서는 해시 순서).
그룹으로 묶으면 validator §6c 가 `workspace: optional` 에도 "그룹은 순차" 경고를 내서 옛 프리셋의 WARNING 0 규칙이
깨졌다 — §6c 는 이제 작업 폴더가 필수(`required`)이고 작업 폴더를 나눠 쓰는 멤버가 둘 이상일 때만 경고한다.
팀은 `tests/_teams.py` 의 두 조사 팀(진입 노드 둘의 그룹 · `max_parallel: 2`)이다(`examples/` 의 데모 팀은 2026-10-11 에 지웠다).
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, node, run, team
from _teams import research_design, research_verify


TEAMS = {
    "research_verify": research_verify,
    "research_design": research_design,
}


@pytest.mark.parametrize("name", list(TEAMS))
def test_the_independent_research_runs_concurrently(tmp_path, name):
    live = {"now": 0, "peak": 0}

    class Slow(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            live["now"] += 1
            live["peak"] = max(live["peak"], live["now"])
            await asyncio.sleep(0.05)
            live["now"] -= 1
            if "verdict" in (node_spec.get("output_schema") or {}):
                return AdapterResult(text=json.dumps({"verdict": "pass", "feedback": "ok",
                                                      "verified_report": "r", "verified_design": "d"}),
                                     duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    out, _ = run(TEAMS[name](), tmp_path, factory=lambda e: Slow(e), human_policy="auto_approve")
    assert out["status"] == "completed", out["status"]
    assert live["peak"] == 2, f"독립 조사 둘이 병렬로 돌지 않았다(peak={live['peak']})"


def test_the_workspace_warning_only_fires_for_a_required_shared_workspace():
    base = team([node("a"), node("b"), node("c")], [], "c",
                groups=[{"id": "g", "nodes": ["a", "b"], "rounds": 1}])
    for ws, expect in (("optional", False), ("none", False), ("required", True)):
        s = json.loads(json.dumps(base))
        s["policy"]["workspace"] = ws
        warned = any("one at a time" in w for w in validate_structure(s, registry_dir=REGISTRY).warnings)
        assert warned is expect, (ws, warned)
    # 멤버가 자기 worktree 를 가지면 순차화되지 않는다 — 경고도 없다
    s = json.loads(json.dumps(base))
    s["policy"]["workspace"] = "required"
    for n in s["graph"]["nodes"][:2]:
        n["workspace"] = {"mode": "worktree"}
    assert not any("one at a time" in w for w in validate_structure(s, registry_dir=REGISTRY).warnings)

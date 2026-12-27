"""run 상태·노드 상태·이벤트 짝이 실제로 일어난 일과 맞는다 (E-31).

  - 교착으로 끝내 못 돈 노드가 있으면 최종 후보가 돌았어도 run 은 completed 가 아니다 — 예전엔 completed 라 CLI 종료
    코드도 0 이었다.
  - 스폰 템플릿은 모델을 안 부르지만 상태는 종결한다 — 예전엔 인스턴스가 다 돈 뒤에도 idle 로 남았다.
  - 작업 폴더 fail-fast 는 `node_end` 만 내고 `node_start` 를 안 내 `▸` 없는 `✗` 줄이 찍혔다.
  - 호출 상한 경고(`budget_abort`)는 노드 시작 전 사전 차단에서만 나갔다 — 노드 안에서 상한에 걸리면 조용했다.
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.base import Adapter, AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, events_of, make_runner, node, run, team


def test_a_run_with_deadlocked_nodes_is_not_completed(tmp_path):
    # 그룹 {a,b} 가 c 를 기다리고 c 가 a 를 기다린다(validator 는 이제 저장 시점에 거부한다 — 여기선 러너를 직접 만든다).
    # 최종 후보 x 는 독립이라 돈다: 옛 판정은 "최종이 돌았으니 completed" 였다.
    s = team([node("x"), node("a"), node("b"), node("c")],
             [edge("a", "c"), edge("c", "b")], "x",
             groups=[{"id": "g", "nodes": ["a", "b"], "rounds": 1}])
    r = make_runner(s, tmp_path)
    out = asyncio.run(r.run())
    assert "x" in {e["node"] for e in out["node_executions"]}
    assert out["deadlocked_nodes"] == ["a", "b", "c"]
    assert out["status"] == "failed"
    assert out["outcome"]["deadlocked"] is True
    assert {out["node_states"][n]["reason"] for n in ("a", "b", "c")} == {"deadlock"}


class Leader(MockAdapter):
    """리더가 낼 하위작업 목록을 정한다 — 첫 호출은 `items`, 통합 호출은 빈 목록과 최종 답."""

    def __init__(self, entry, items):
        super().__init__(entry)
        self._items = items
        self._n = 0

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "leader":
            self._n += 1
            items = self._items if self._n == 1 else []
            return AdapterResult(text=json.dumps({"subtasks": items, "final_answer": "merged"}),
                                 duration=0.0, ok=True)
        return await super().call(prompt, node_spec, ws, **kw)


def _spawn_team():
    return team([node("leader", output_contract="structured_json",
                      output_schema={"subtasks": "list", "final_answer": "str"}),
                 node("worker", output_contract="structured_json", output_schema={"result": "str"},
                      is_template=True)],
                [edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
                 edge("worker", "leader", max_iterations=1)],
                "leader")


def test_a_spawn_template_ends_done_after_its_instances(tmp_path):
    out, _ = run(_spawn_team(), tmp_path, factory=lambda e: Leader(e, ["a", "b"]))
    assert out["status"] == "completed"
    assert out["node_states"]["worker"]["state"] == "done"
    assert {out["node_states"][f"worker#{i}"]["state"] for i in (0, 1)} == {"done"}


def test_a_spawn_with_no_items_marks_the_template_skipped(tmp_path):
    out, _ = run(_spawn_team(), tmp_path, factory=lambda e: Leader(e, []))
    assert out["status"] == "completed"
    st = out["node_states"]["worker"]
    assert (st["state"], st["reason"]) == ("skipped", "no_items")


def _pairs(r, nid):
    evs = [e for e in events_of(r) if e.get("node") == nid]
    return ([e for e in evs if e["event"] == "node_start"], [e for e in evs if e["event"] == "node_end"])


def test_a_workspace_fail_fast_pairs_its_end_with_a_start(tmp_path):
    s = team([node("coder", requires_workspace=True)], [], "coder")
    out, r = run(s, tmp_path)
    assert out["status"] == "failed"
    starts, ends = _pairs(r, "coder")
    assert len(starts) == len(ends) == 1
    # 세션을 연 적이 없다 — PTY 창을 띄우게 하면 안 된다
    assert starts[0]["transport"] == "headless"
    assert "workspace required" in ends[0]["error"]


def test_the_ahead_fail_fast_pairs_too(tmp_path):
    s = team([node("front"), node("coder", requires_workspace=True)], [edge("front", "coder")], "coder")
    out, r = run(s, tmp_path)
    assert out["status"] == "failed"
    starts, ends = _pairs(r, "front")
    assert len(starts) == len(ends) == 1 and "downstream nodes on this path (coder)" in ends[0]["error"]
    assert out["totals"]["calls"] == 0


class Prose(Adapter):
    """structured_json 계약에 산문 — JSON 재요청이 `_charge` 로 상한에 걸린다(노드 **안의** 예산 차단)."""

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        return AdapterResult(text="not json at all", duration=0.0, tokens={"input": 1, "output": 1})


def test_a_budget_cut_inside_a_node_is_announced(tmp_path):
    s = team([node("judge", output_contract="structured_json", output_schema={"verdict": "pass|fail"})],
             [], "judge", policy={"max_total_calls": 1})
    out, r = run(s, tmp_path, factory=lambda e: Prose(e))
    assert out["status"] == "aborted_budget"
    aborts = [e for e in events_of(r) if e["event"] == "budget_abort"]
    assert [e["node"] for e in aborts] == ["judge"]
    assert out["node_states"]["judge"]["reason"] == "aborted_budget"


def test_the_pre_call_budget_cut_is_announced_once(tmp_path):
    s = team([node("a"), node("b")], [edge("a", "b")], "b", policy={"max_total_calls": 1})
    out, r = run(s, tmp_path)
    assert out["status"] == "aborted_budget"
    aborts = [e for e in events_of(r) if e["event"] == "budget_abort"]
    assert [e["node"] for e in aborts] == ["b"], aborts

"""on_node_failure skip 에서 실패한 상류는 실패 표식과 함께 하류에 간다 (E-18).

예전엔 실패 노드의 출력이 `[gen_b 의 출력]` 빈 블록으로만 갔다 — 심사자는 "실패했다" 와 "아무 말도 안 했다" 를
구별할 수 없었다(best_of_n 의 심사자는 여전히 "3개 후보" 를 비교하라는 지시를 받는다).
"""
from __future__ import annotations

import re

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team

FENCE = re.compile(r"<<<NABLA-UNTRUSTED:(\w+)>>>(.*?)<<</NABLA-UNTRUSTED:\1>>>", re.S)


def _judge_input(out) -> str:
    p = next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == "judge")
    return FENCE.search(p).group(2)


def _team(**edge_extra):
    return team([node("gen_a", "answer"), node("gen_b", "answer"), node("judge", "pick the best candidate")],
                [edge("gen_a", "judge", **edge_extra), edge("gen_b", "judge", **edge_extra)], "judge",
                policy={"on_node_failure": "skip"},
                groups=[{"id": "g", "nodes": ["gen_a", "gen_b"], "rounds": 1}])


def test_a_failed_upstream_is_marked_in_the_downstream_input(tmp_path):
    out, _ = run(_team(), tmp_path, factory=lambda e: MockAdapter(e, fail_nodes={"gen_b"}))
    inside = _judge_input(out)
    a_block, b_block = inside.split("[gen_b 의 출력]")
    assert "실패했다" not in a_block
    assert "(이 노드는 실패했다 — status=failed: mock forced failure." in b_block


def test_the_marker_also_rides_the_handoff_envelope(tmp_path):
    out, _ = run(_team(handoff={"goal": "compare"}), tmp_path,
                 factory=lambda e: MockAdapter(e, fail_nodes={"gen_b"}))
    inside = _judge_input(out)
    b = inside.split("[nabla:handoff] from gen_b")[1]
    assert b.splitlines()[1].startswith("(이 노드는 실패했다")


def test_a_failed_spawn_instance_is_marked_in_the_aggregation_input(tmp_path):
    """스폰 인스턴스의 실패도 표식을 단다(2차 감사 V2-E-16) — 예전엔 `[worker#1]` 이 빈칸으로만 나와 리더가 그 하위작업을
    "결과 없음" 이 아니라 "할 말 없음" 으로 읽었다. 이름표는 템플릿 id 다(예전엔 늘 `worker#i`)."""
    import json

    from backend.executor.adapters.base import AdapterResult

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "part#1":
                return AdapterResult(text="", duration=0.0, ok=False, error="boom")
            if node_spec["id"] == "lead" and "[하위작업 결과]" not in prompt:
                return AdapterResult(text=json.dumps({"subtasks": ["a", "b"], "final_answer": ""}), duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    s = team([node("lead", output_contract="structured_json", output_schema={"subtasks": "list", "final_answer": "str"}),
              node("part", is_template=True)],
             [edge("lead", "part", spawn={"from_field": "subtasks", "max_instances": 3}),
              edge("part", "lead", max_iterations=1)],
             "lead", policy={"on_node_failure": "skip", "retry_per_node": 0})
    out, _ = run(s, tmp_path, factory=lambda e: A(e))
    agg = [e["prompt_composed"] for e in out["node_executions"] if e["node"] == "lead"][1]
    block = agg[agg.index("[하위작업 결과]"):]
    assert "[part#0]" in block and "[part#1]" in block and "[worker#" not in block
    ok_part, failed_part = block.split("[part#1]", 1)
    assert "이 노드는 실패했다" not in ok_part, "성공한 인스턴스에 실패 표식이 붙었다"
    assert "이 노드는 실패했다" in failed_part and "boom" in failed_part

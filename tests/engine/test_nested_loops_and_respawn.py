"""재시도 루프 본문을 다시 돌릴 때 그 안의 안쪽 루프와 스포너도 다시 발화한다 (E-6·E-8).

`_process_outgoing` 은 스케줄러가 노드를 **처음** 돌릴 때만 불린다. 그래서 예전엔:
  - 바깥 루프 2회차에서 tester 가 fail 인데 안쪽 루프(tester→coder)가 다시 안 돌아 reviewer 로 넘어갔고,
    run 은 completed·unresolved 없음·verifier_verdict "pass" 였다(E-6).
  - 루프 본문에 스폰 템플릿이 들면 2회차에 템플릿이 하위작업 없이 **일반 노드로** 한 번 돌았다(E-8).
"""
from __future__ import annotations

import json

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}
P = json.dumps({"verdict": "pass", "feedback": "ok"})
F = json.dumps({"verdict": "fail", "feedback": "tests red"})


def _j(nid, schema, **extra):
    return node(nid, output_contract="structured_json", output_schema=dict(schema), **extra)


def _calls(out):
    return [(e["node"], e["iteration"]) for e in out["node_executions"]]


def test_an_inner_loop_refires_inside_an_outer_rework_round(tmp_path):
    s = team([node("planner"), node("coder"), _j("tester", V), _j("reviewer", V)],
             [edge("planner", "coder"), edge("coder", "tester"), edge("tester", "reviewer"),
              edge("tester", "coder", condition="output.verdict != 'pass'", max_iterations=2),
              edge("reviewer", "planner", condition="output.verdict != 'pass'", max_iterations=1)],
             "reviewer")
    # tester: 1회차 pass → 바깥 2회차 fail → 안쪽 재작업 뒤 pass. reviewer: fail → pass
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={"tester": [P, F, P], "reviewer": [F, P]}))
    assert out["status"] == "completed"
    assert out["loop_counts"] == {"reviewer->planner": 1, "tester->coder": 1}
    seq = [n for n, _ in _calls(out)]
    assert seq == ["planner", "coder", "tester", "reviewer",
                   "planner", "coder", "tester", "coder", "tester", "reviewer"], seq
    assert not out["outcome"]["unresolved"]


def test_an_inner_loop_that_cannot_resolve_is_recorded_not_passed(tmp_path):
    s = team([node("planner"), node("coder"), _j("tester", V), _j("reviewer", V)],
             [edge("planner", "coder"), edge("coder", "tester"), edge("tester", "reviewer"),
              edge("tester", "coder", condition="output.verdict != 'pass'", max_iterations=1),
              edge("reviewer", "planner", condition="output.verdict != 'pass'", max_iterations=1)],
             "reviewer")
    # 바깥 2회차의 tester 가 계속 fail — 안쪽 루프의 누적 상한(1)은 이미 첫 회차에서 쓰였다
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={"tester": [F, P, F], "reviewer": [F, P]}))
    un = out["outcome"]["unresolved"]
    assert any(u["checker"] == "tester" for u in un), "바깥 회차에서 fail 한 안쪽 판정이 미해결로 안 남았다"
    assert out["outcome"]["verifier_verdict"] == "fail"


def test_a_spawn_inside_a_rework_loop_respawns_instead_of_running_the_template(tmp_path):
    seen: list[tuple[str, bool]] = []

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            seen.append((node_spec["id"], "[리더가 할당한 하위작업]" in prompt))
            return await super().call(prompt, node_spec, ws, **kw)

    s = team([node("planner"), _j("leader", {"subtasks": "list", "final_answer": "str"}),
              _j("worker", {"result": "str"}, is_template=True), node("agg"), _j("reviewer", V)],
             [edge("planner", "leader"),
              edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
              edge("worker", "agg"), edge("agg", "reviewer"),
              edge("reviewer", "planner", condition="output.verdict != 'pass'", max_iterations=1)],
             "agg")
    leader = [json.dumps({"subtasks": ["a", "b"], "final_answer": ""})]
    out, r = run(s, tmp_path, factory=lambda e: A(e, scripted={"reviewer": [F, P], "leader": leader}))
    assert ("worker", False) not in seen, "템플릿이 하위작업 없이 일반 노드로 돌았다"
    assert [n for n, sub in seen if n.startswith("worker#") and sub] == ["worker#0", "worker#1"] * 2
    assert isinstance(r.outputs["worker"].value, list), "템플릿 출력은 인스턴스 결합(리스트)이어야 한다"
    assert ("worker#0", 2) in _calls(out), "재스폰 인스턴스는 회차 번호로 첫 펼침과 구별된다"


def _nested():
    return team([node("planner"), node("coder"), _j("tester", V), _j("reviewer", V)],
                [edge("planner", "coder"), edge("coder", "tester"), edge("tester", "reviewer"),
                 edge("tester", "coder", condition="output.verdict != 'pass'", max_iterations=1),
                 edge("reviewer", "planner", condition="output.verdict != 'pass'", max_iterations=2)],
                "reviewer")


def test_an_exhausted_inner_loop_is_recorded_once_and_iterations_do_not_collide(tmp_path):
    """바깥 회차마다 상한을 다 쓴 안쪽 루프가 같은 미해결을 또 적어 한 루프가 세 줄이었고, 안쪽 회차(it+1)와 바깥 회차(it+1)가
    같은 번호를 줘 coder 의 기록이 [1, 2, 2, 3] 으로 겹쳤다(2차 감사 V2-E-19). 미해결은 엣지마다 한 줄(마지막 판정), 회차 번호는
    노드마다 단조 증가다."""
    out, _ = run(_nested(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"tester": [F], "reviewer": [F]}))
    edges = [u["edge"] for u in out["outcome"]["unresolved"]]
    assert sorted(edges) == ["reviewer->planner", "tester->coder"], edges
    coder = [it for nid, it in _calls(out) if nid == "coder"]
    assert coder == sorted(set(coder)) == [1, 2, 3, 4], coder


def test_an_inner_loop_that_passes_in_a_later_outer_round_is_no_longer_unresolved(tmp_path):
    """안쪽 루프가 첫 바깥 회차에 상한을 다 썼어도, 다음 바깥 회차에 통과하면 최종 산출물은 검증을 통과한 것이다 — 앞 회차의
    낙제 기록이 남으면 통과한 run 이 미해결(종료 코드 1)로 적힌다(V2-E-19)."""
    out, _ = run(_nested(), tmp_path, factory=lambda e: MockAdapter(
        e, scripted={"tester": [F, F, P], "reviewer": [F, P]}))
    assert out["status"] == "completed"
    assert out["outcome"]["unresolved"] == [], out["outcome"]["unresolved"]
    assert out["outcome"]["verifier_verdict"] == "pass"

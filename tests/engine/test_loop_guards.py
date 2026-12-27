"""루프 본문 밖에서 본문 출력을 받는 노드는 그 루프가 결론을 낸 뒤에 돈다 (E-7).

예전엔 coder→verifier(루프)·coder→docs 에서 docs 가 coder 1회차 직후 준비 상태가 되어, 검증자가 반려할 v1 을 먹었다
(해시 시드 8개 중 3개). 루프가 본문을 다시 돌려도 본문 밖 노드는 다시 안 돈다 — 그 판은 영영 반려된 것이다.
"""
from __future__ import annotations

from backend import graph_util
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}


def _team():
    # docs 를 verifier 보다 **먼저** 선언한다 — 보호가 없으면 선언 순서 스케줄이 docs 를 coder 1회차 직후에 돌린다
    return team([node("coder"), node("docs", "document the code"),
                 node("verifier", output_contract="structured_json", output_schema=dict(V))],
                [edge("coder", "verifier"),
                 edge("verifier", "coder", condition="output.verdict != 'pass'", max_iterations=2),
                 edge("coder", "docs")],
                "docs")


def test_loop_guards_name_the_checker_for_consumers_outside_the_body():
    s = _team()
    ids = [n["id"] for n in s["graph"]["nodes"]]
    assert graph_util.loop_body(ids, s["graph"]["edges"], "coder", "verifier") == {"coder", "verifier"}
    assert graph_util.loop_guards(ids, s["graph"]["edges"]) == {"docs": {"verifier"}}


def test_a_consumer_outside_the_loop_gets_the_verified_version(tmp_path):
    seen: list[str] = []

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid == "coder":
                n = self._counts.get("coder", 0)
                self._counts["coder"] = n + 1
                return AdapterResult(text=f"CODE-v{n + 1}", duration=0.0, ok=True)
            if nid == "docs":
                seen.append("v2" if "CODE-v2" in prompt else "v1" if "CODE-v1" in prompt else "?")
            return await super().call(prompt, node_spec, ws, **kw)

    out, _ = run(_team(), tmp_path, factory=lambda e: A(e))
    assert out["status"] == "completed"
    assert seen == ["v2"], f"docs 가 반려된 중간 판을 먹었다: {seen}"
    assert [e["node"] for e in out["node_executions"]] == ["coder", "verifier", "coder", "verifier", "docs"]


def test_spawn_aggregation_loops_do_not_guard_anything():
    """스폰 집계 루프(템플릿→리더)는 리더 실행 안에서 끝난다 — 보호 선행자로 세면 불필요한 대기만 생긴다."""
    s = team([node("leader"), node("worker", is_template=True), node("after")],
             [edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
              edge("worker", "leader", max_iterations=1), edge("leader", "after")],
             "after")
    ids = [n["id"] for n in s["graph"]["nodes"]]
    assert graph_util.loop_guards(ids, s["graph"]["edges"], skip_sources=["worker"]) == {}


def _group_team():
    """평가자의 재현(v2_guard_group_deadlock.py) — 그룹 {docs, researcher}, researcher→verifier, docs 는 루프 본문(coder)의 출력을 받는다."""
    return team([node("coder"), node("verifier", output_contract="structured_json", output_schema=dict(V)),
                 node("docs"), node("researcher"), node("final")],
                [edge("coder", "verifier"),
                 edge("verifier", "coder", condition="output.verdict != 'pass'", max_iterations=2),
                 edge("coder", "docs"), edge("researcher", "verifier"), edge("docs", "final"), edge("verifier", "final")],
                "final", groups=[{"id": "g", "nodes": ["docs", "researcher"], "rounds": 1}])


def test_a_guard_that_would_deadlock_a_group_is_dropped_and_warned(tmp_path):
    """가드(docs 는 verifier 를 기다린다)가 그룹과 만나면 그룹은 verifier 를, verifier 는 그룹의 researcher 를 기다려 교착했다
    (2차 감사 V2-E-8 — E-7 의 회귀, validator 는 통과였다). 그 가드는 버리고 validator 가 같은 판정으로 경고한다."""
    from backend.schema.validator import validate_structure

    from _m2_helpers import REGISTRY

    s = _group_team()
    ids = [n["id"] for n in s["graph"]["nodes"]]
    kept, dropped = graph_util.group_safe_loop_guards(ids, s["graph"]["edges"], s["graph"]["parallel_groups"])
    assert dropped == [("docs", "verifier")]
    assert kept == {"final": {"verifier"}}
    v = validate_structure(s, registry_dir=REGISTRY)
    assert v.valid and any("'docs' reads output from inside the retry loop checked by 'verifier'" in w
                           for w in v.warnings), v.warnings
    out, _ = run(s, tmp_path)
    assert out["status"] == "completed", out["deadlocked_nodes"]
    assert not out["deadlocked_nodes"]


def test_a_guard_outside_any_group_is_kept():
    s = _team()
    ids = [n["id"] for n in s["graph"]["nodes"]]
    kept, dropped = graph_util.group_safe_loop_guards(ids, s["graph"]["edges"], [])
    assert kept == {"docs": {"verifier"}} and dropped == []

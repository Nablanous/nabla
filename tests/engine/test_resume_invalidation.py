"""재개(D19)는 다시 도는 노드의 하류를 옛 출력으로 건너뛰지 않고, 새로 펼친 스폰은 새로 통합한다 (E-5).

예전 결함 둘을 잠근다:
  - 루프 도중 worker 가 실패한 run 을 재개하면 worker 는 새로 돌고 verifier 는 **옛 출력에 대한** 판정으로 스킵됐다.
  - 스폰 집계(리더 2회차)가 실패한 run 을 재개하면 승계된 loop_counts 때문에 통합이 생략되고 분해 결과가 최종이 됐다.
그리고 재개 경로의 공백(병렬 그룹 부분 라운드·스폰 부분 완료·실패 노드 재개)을 채운다.
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, make_runner, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}


def _calls(out):
    return [(e["node"], e["status"]) for e in out["node_executions"]]


class FailNth(MockAdapter):
    """노드 `nid` 의 n 번째(0부터) 호출만 실패시킨다."""

    def __init__(self, entry, nid, n):
        super().__init__(entry)
        self._nid, self._n = nid, n

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == self._nid and self._counts.get(self._nid, 0) == self._n:
            self._counts[self._nid] = self._n + 1
            return AdapterResult(text="", duration=0.0, ok=False, error="boom")
        return await super().call(prompt, node_spec, ws, **kw)


def test_a_failed_aggregation_is_redone_on_resume(tmp_path):
    s = team([node("leader", output_contract="structured_json",
                   output_schema={"subtasks": "list", "final_answer": "str"}, display_field="final_answer"),
              node("worker", output_contract="structured_json", output_schema={"result": "str"}, is_template=True)],
             [edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
              edge("worker", "leader", max_iterations=1)],
             "leader")
    out1, _ = run(s, tmp_path / "a", factory=lambda e: FailNth(e, "leader", 1))
    assert out1["status"] == "failed"
    out2, _ = run(s, tmp_path / "b", resume_from=out1)
    assert out2["status"] == "completed"
    assert "mock merged answer" in out2["final_output"], "통합이 생략돼 분해 결과가 최종이 됐다"


class _FailSecondWorker(FailNth):
    """worker 의 2번째 호출(루프 회차)만 실패시키고, verifier 는 늘 fail 을 낸다."""

    def __init__(self, entry, verdict: str):
        super().__init__(entry, "worker", 1)
        self._scripted = {"verifier": [verdict]}


def test_a_verdict_about_an_old_output_is_not_restored_after_its_input_reruns(tmp_path):
    s = team([node("worker"), node("verifier", output_contract="structured_json", output_schema=dict(V))],
             [edge("worker", "verifier"),
              edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=1)],
             "worker")
    fail = json.dumps({"verdict": "fail", "feedback": "v1 wrong"})
    # 1회차: worker ok → verifier fail → 루프 회차의 worker 가 실패(abort) → run failed
    out1, _ = run(s, tmp_path / "a", factory=lambda e: _FailSecondWorker(e, fail))
    assert out1["status"] == "failed"
    out2, r2 = run(s, tmp_path / "b", resume_from=out1)
    assert [n for n, _ in _calls(out2)][:2] == ["worker", "verifier"], "새 worker 출력이 검증 없이 최종이 됐다"
    assert "verifier" not in r2._resume_skip


def test_a_failed_node_reruns_and_completed_upstream_is_skipped(tmp_path):
    s = team([node("a"), node("b"), node("c")], [edge("a", "b"), edge("b", "c")], "c")
    out1, _ = run(s, tmp_path / "a", factory=lambda e: MockAdapter(e, fail_nodes={"c"}))
    assert out1["status"] == "failed"
    out2, _ = run(s, tmp_path / "b", resume_from=out1)
    assert out2["status"] == "completed"
    assert [n for n, _ in _calls(out2)] == ["c"]
    assert out2["node_states"]["a"]["state"] == "skipped" and out2["node_states"]["b"]["state"] == "skipped"


def test_a_group_that_did_not_finish_its_last_round_reruns_whole(tmp_path):
    s = team([node("d1"), node("d2"), node("syn")], [edge("d1", "syn"), edge("d2", "syn")], "syn",
             groups=[{"id": "g", "nodes": ["d1", "d2"], "rounds": 2}])
    prev = {"run_id": "old", "loop_counts": {}, "node_executions": [
        {"node": "d1", "iteration": 1, "status": "ok", "output_raw": "d1r1"},
        {"node": "d2", "iteration": 1, "status": "ok", "output_raw": "d2r1"},
        {"node": "d1", "iteration": 2, "status": "ok", "output_raw": "d1r2"},
        {"node": "d2", "iteration": 2, "status": "failed", "output_raw": ""},
    ]}
    out, r = run(s, tmp_path, resume_from=prev)
    assert not r._resume_skip, "부분 라운드 그룹과 그 하류는 복원하지 않는다"
    assert sorted(n for n, _ in _calls(out)) == ["d1", "d1", "d2", "d2", "syn"]


def test_a_spawn_with_a_missing_instance_reruns_from_the_leader(tmp_path):
    s = team([node("leader", output_contract="structured_json",
                   output_schema={"subtasks": "list", "final_answer": "str"}),
              node("worker", output_contract="structured_json", output_schema={"result": "str"}, is_template=True),
              node("after")],
             [edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
              edge("worker", "after")],
             "after")
    prev = {"run_id": "old", "loop_counts": {}, "node_executions": [
        {"node": "leader", "iteration": 1, "status": "ok", "output_raw": "{}",
         "output_parsed": {"subtasks": ["a", "b"], "final_answer": ""}},
        {"node": "worker#0", "iteration": 1, "status": "ok", "output_raw": "{}", "output_parsed": {"result": "r0"}},
        {"node": "worker#1", "iteration": 1, "status": "failed", "output_raw": "", "output_parsed": None},
    ]}
    out, r = run(s, tmp_path, resume_from=prev)
    assert "leader" not in r._resume_skip and "after" not in r._resume_skip
    names = [n for n, _ in _calls(out)]
    assert names[0] == "leader" and "worker#0" in names and "worker#1" in names and names[-1] == "after"


def test_a_verdict_recorded_before_its_input_reran_is_not_restored(tmp_path):
    """게이트 거절 되돌리기로 planner 2회차가 돈 뒤, verifier 가 재검증하기 **전에** 정지한 run 을 재개한다(2차 감사 V2-E-11).

    예전 재개는 verifier 의 옛 pass(PLAN-v1 에 대한 판정)와 새 planner 출력(PLAN-v2)을 함께 복원해, 검증 안 된 v2 가 게이트를
    지나 concept 로 갔다. 이제 기록 순서를 본다 — 상류의 마지막 기록이 더 뒤면 그 판정은 다시 받는다.
    """
    s = team([node("planner", "plan it"), node("verifier", output_contract="structured_json", output_schema=dict(V)),
              node("concept", "make concept")],
             [edge("planner", "verifier"),
              edge("verifier", "planner", condition="output.verdict != 'pass'", max_iterations=3),
              edge("verifier", "concept", condition="output.verdict == 'pass'", approval=True)],
             "concept")
    s["graph"]["final_outputs"] = ["concept", "verifier"]
    seen: dict[str, list[str]] = {}

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            n = self._counts[nid] = self._counts.get(nid, 0) + 1
            seen.setdefault(nid, []).append(prompt)
            if nid == "planner":
                return AdapterResult(text=f"PLAN-v{n}", duration=0.0, ok=True)
            if nid == "verifier":
                which = "PLAN-v2" if "PLAN-v2" in prompt else "PLAN-v1"
                return AdapterResult(text=json.dumps({"verdict": "pass", "feedback": f"checked {which}"}),
                                     duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    r1 = make_runner(s, tmp_path / "a", factory=lambda e: A(e), human_policy="wait")

    def cb(t, d):
        if t == "approval_required":
            r1.resolve_human(d["node"], False, "reject: wrong scope")
        if t == "node_end" and d.get("node") == "planner" and d.get("iteration") == 2:
            r1.request_stop()

    r1.event_cb = cb
    out1 = asyncio.run(r1.run())
    assert out1["status"] == "stopped"
    assert [(e["node"], e["iteration"]) for e in out1["node_executions"]] == [
        ("planner", 1), ("verifier", 1), ("planner", 2)]
    seen.clear()
    out2, r2 = run(s, tmp_path / "b", factory=lambda e: A(e), human_policy="auto_approve", resume_from=out1)
    assert "verifier" not in r2._resume_skip and "planner" in r2._resume_skip
    assert r2.outputs["verifier"].value["feedback"] == "checked PLAN-v2", "옛 판정이 복원됐다"
    assert "PLAN-v2" in seen["concept"][0]
    assert out2["status"] == "completed"

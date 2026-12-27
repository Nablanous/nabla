"""검증이 끝내 통과하지 못한 run 은 completed 가 아니다 (D410 · D412).

2026-10-19 personal agent 의 research-scan 실측(run e7cf4cbc8373): fact_check 가 재작업 2/2 뒤에도 fail 인데 run 은 `completed` 였고
최종 결과는 보고서가 아니라 판정 JSON 이었다. 그 팀의 모양(조사 → 요약 ⇄ 사실 검증)을 mock 으로 짓는다 — 호출 7번, 모델 0.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import VERIFICATION_FAILED, is_verification_failure
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, edge, events_of, make_runner, node, run, team

V = {"verdict": "pass|fail", "failed_items": "list", "feedback": "str", "verified_summary": "str"}


def _fail(*items: str, note: str = "fix them", summary: str = "") -> str:
    return json.dumps({"verdict": "fail", "failed_items": list(items), "feedback": note, "verified_summary": summary},
                      ensure_ascii=False)


def _pass(report: str) -> str:
    return json.dumps({"verdict": "pass", "failed_items": [], "feedback": "", "verified_summary": report}, ensure_ascii=False)


def _mock(scripted: dict):
    return lambda entry: MockAdapter(entry, scripted=scripted)


def _scan(display_field: str | None = "verified_summary", max_iterations: int = 2, **policy) -> dict:
    """조사 → 요약 ⇄ 사실 검증. 최종 노드는 검증자(fact_check)다."""
    judge = node("fact_check", output_contract="structured_json", output_schema=dict(V), memory="stateless")
    if display_field:
        judge["display_field"] = display_field
    return team([node("web_research"), node("summarize"), judge],
                [edge("web_research", "summarize"), edge("summarize", "fact_check"),
                 edge("fact_check", "summarize", condition="output.verdict != 'pass'", max_iterations=max_iterations)],
                "fact_check", policy=policy or None)


def _failing_scan(tmp_path, **scripted) -> tuple[dict, object]:
    base = {"fact_check": [_fail("claim A is unverifiable", "claim B is wrong")] * 3,
            "summarize": ["draft 1", "draft 2", "draft 3"]}
    return run(_scan(), tmp_path, factory=_mock({**base, **scripted}))


# ── 상태 · 최종 결과 ────────────────────────────────────────────────────

def test_a_verdict_loop_that_ends_unresolved_is_verification_failed(tmp_path):
    out, runner = _failing_scan(tmp_path)
    assert out["status"] == VERIFICATION_FAILED == "verification_failed"
    assert out["totals"]["calls"] == 7                      # 사건과 같다 — 조사 1 · 요약 3 · 검증 3
    (u,) = out["outcome"]["unresolved"]
    assert (u["checker"], u["iterations"], u["max_iterations"], u["last_verdict"]) == ("fact_check", 2, 2, "fail")
    assert out["outcome"]["verifier_verdict"] == "fail"
    assert out["final_output_node"] == "fact_check"
    # 디스크의 기록과 끝 이벤트가 같은 말을 한다 — 소비처는 둘 중 어느 쪽을 읽어도 completed 를 못 본다
    on_disk = json.loads((Path(out["run_dir"]) / "run.json").read_text(encoding="utf-8"))
    assert on_disk["status"] == VERIFICATION_FAILED
    (end,) = [e for e in events_of(runner) if e["event"] == "run_end"]
    assert end["status"] == VERIFICATION_FAILED


def test_the_final_result_is_the_marked_last_draft_plus_the_failed_items(tmp_path):
    out, _ = _failing_scan(tmp_path)
    text = out["final_output"]
    assert text.splitlines()[0].startswith("⚠ UNVERIFIED"), "첫 줄이 '검증되지 않았다' 여야 잘려서 읽혀도 보인다"
    assert "'fact_check' did not pass after 2/2 rework rounds (last verdict=fail)" in text
    assert "Reviewer note: fix them" in text                  # 판정자의 피드백도 잃지 않는다
    assert "1. claim A is unverifiable" in text and "2. claim B is wrong" in text
    assert "Last draft from 'summarize' (unverified):" in text
    assert text.rstrip().endswith("draft 3"), "초안은 손대지 않고 마지막 회차의 것이 붙는다"
    assert text.index("claim A") < text.index("draft 3"), "표시와 실패 항목이 초안보다 먼저다"
    assert '"verdict"' not in text, "판정 JSON 이 결과 자리를 차지하면 일의 결과물이 어디에도 없다"


def test_a_field_the_failed_judge_filled_is_not_taken_for_a_verified_report(tmp_path):
    """display_field 는 통과한 판정의 보고서 칸이다 — 실패한 판정이 채운 칸은 검증된 글이 아니다."""
    out, _ = _failing_scan(tmp_path, fact_check=[_fail("x", summary="THE JUDGE'S OWN REWRITE")] * 3)
    assert out["status"] == VERIFICATION_FAILED
    assert "THE JUDGE'S OWN REWRITE" not in out["final_output"]
    assert out["final_output"].rstrip().endswith("draft 3")


def test_the_failed_items_are_capped_and_the_overflow_is_counted(tmp_path):
    many = [f"item {n} " + "x" * 600 for n in range(12)]
    out, _ = _failing_scan(tmp_path, fact_check=[_fail(*many)] * 3)
    text = out["final_output"]
    assert "Failed items (12):" in text and "8. item 7 " in text and "9. item 8" not in text
    assert "(+4 more in outcome.unresolved of run.json)" in text
    assert "x" * 401 not in text, "항목 하나는 400자에서 자른다"
    assert len(out["outcome"]["unresolved"][0]["failed_items"]) == 12, "자르는 것은 최종 결과의 머리뿐이고 기록은 그대로다"


# ── 통과하면 보고서 본문 ────────────────────────────────────────────────

def test_a_passed_judge_with_an_answer_field_hands_over_the_report_text(tmp_path):
    out, _ = run(_scan(), tmp_path, factory=_mock({"fact_check": [_fail("x"), _pass("THE VERIFIED REPORT")]}))
    assert out["status"] == "completed" and out["outcome"]["unresolved"] == []
    assert out["final_output"] == "THE VERIFIED REPORT"
    judged = [e for e in out["node_executions"] if e["node"] == "fact_check"][-1]["output_parsed"]
    assert judged["verdict"] == "pass" and judged["failed_items"] == [], "판정은 기록에 그대로 남는다"
    assert out["outcome"]["verifier_verdict"] == "pass"


def test_without_an_answer_field_the_old_final_stays_and_the_validator_names_the_fix(tmp_path):
    s = _scan(display_field=None)
    out, _ = run(s, tmp_path, factory=_mock({"fact_check": [_fail("x"), _pass("THE VERIFIED REPORT")]}))
    assert out["status"] == "completed"
    assert json.loads(out["final_output"])["verified_summary"] == "THE VERIFIED REPORT"      # 종전 그대로 판정 JSON 이다
    warning = next(w for w in validate_structure(s, registry_dir=REGISTRY).warnings if "verdict judge" in w)
    assert "display_field" in warning and "failed_items, feedback, verified_summary" in warning


# ── 어느 노드의 글이 초안인가 ───────────────────────────────────────────

def test_the_draft_is_the_end_of_the_loop_body_not_the_evidence_or_the_plan(tmp_path):
    """판정자는 근거 노드(research)도 입력으로 받는다 — 초안은 판정자의 들어오는 엣지가 아니라 루프 본문의 말단 작업 노드다."""
    judge = node("tester", output_contract="structured_json", output_schema=dict(V))
    s = team([node("research"), node("planner"), node("coder"), judge],
             [edge("research", "planner"), edge("research", "tester"), edge("planner", "coder"), edge("coder", "tester"),
              edge("tester", "planner", condition="output.verdict != 'pass'", max_iterations=1)],
             "tester")
    out, _ = run(s, tmp_path, factory=_mock({"tester": [_fail("broken")] * 2,
                                             "research": ["EVIDENCE"], "planner": ["PLAN 1", "PLAN 2"],
                                             "coder": ["CODE 1", "CODE 2"]}))
    assert out["status"] == VERIFICATION_FAILED
    text = out["final_output"]
    assert "Last draft from 'coder' (unverified):" in text and text.rstrip().endswith("CODE 2")
    assert "Last draft from 'planner'" not in text and "Last draft from 'research'" not in text


def test_a_final_node_downstream_of_the_loop_keeps_its_own_text_under_the_mark(tmp_path):
    """최종 노드가 판정자가 아니면(판정 뒤에 보고 노드가 있다) 그 노드의 글이 초안이다 — 판정 JSON 으로 바꿔치지 않는다."""
    s = team([node("worker"), node("verifier", output_contract="structured_json", output_schema=dict(V)), node("report")],
             [edge("worker", "verifier"), edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=1),
              edge("verifier", "report")],
             "report")
    out, _ = run(s, tmp_path, factory=_mock({"verifier": [_fail("bad")] * 2, "report": ["THE REPORT"]}))
    assert out["status"] == VERIFICATION_FAILED and out["final_output_node"] == "report"
    assert out["final_output"].startswith("⚠ UNVERIFIED")
    assert "Last draft from 'report' (unverified):" in out["final_output"] and out["final_output"].endswith("THE REPORT")
    assert "Last draft from 'worker'" not in out["final_output"], "보고 노드가 이미 작업 노드의 글을 받아 쓴 결과다 — 상류 초안이 따라 붙으면 잡음이다"


# ── 판정을 못 읽었거나 판정자가 못 돌았다 ───────────────────────────────

class _Dies(MockAdapter):
    """노드 `dead` 의 모든 호출이 어댑터 오류로 끝난다 — 차단된(blocked) 검증자."""

    def __init__(self, entry, dead):
        super().__init__(entry)
        self._dead = dead

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == self._dead:
            return AdapterResult(text="", duration=0.0, ok=False, error="403 Forbidden: subscription expired")
        return await super().call(prompt, node_spec, ws, **kw)


def _checked(final: str) -> dict:
    return team([node("worker"), node("verifier", output_contract="structured_json", output_schema=dict(V))],
                [edge("worker", "verifier"), edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
                final, policy={"on_node_failure": "skip", "retry_per_node": 0})


def test_a_verifier_that_could_not_run_leaves_the_run_unverified_not_completed(tmp_path):
    out, _ = run(_checked("worker"), tmp_path, factory=lambda e: _Dies(e, "verifier"))
    assert [x["status"] for x in out["node_executions"] if x["node"] == "verifier"] == ["failed"]
    assert out["status"] == VERIFICATION_FAILED
    assert "could not give a readable verdict" in out["final_output"] and "403 Forbidden" in out["final_output"]
    assert out["final_output"].rstrip().endswith("[claude-code] worker prose answer (call#0).")


def test_a_failed_final_judge_stays_failed_and_wins_over_verification_failed(tmp_path):
    """다른 실패가 이미 있으면 그쪽이 먼저다 — 최종 노드(검증자)의 호출이 실패했으면 run 은 failed 다(V2-E-2)."""
    out, _ = run(_checked("verifier"), tmp_path, factory=lambda e: _Dies(e, "verifier"))
    assert out["status"] == "failed"
    assert not out["final_output"].startswith("⚠ UNVERIFIED")


def test_a_branch_closed_because_the_verdict_was_unreadable_is_verification_failed(tmp_path):
    judge = node("judge", output_contract="structured_json", output_schema={"verdict": "pass|fail"})
    s = team([node("worker"), judge, node("report")],
             [edge("worker", "judge"), edge("judge", "report", condition="output.verdict == 'pass'")],
             "report", policy={"on_node_failure": "skip", "retry_per_node": 0})
    s["graph"]["final_outputs"] = ["report", "worker"]
    out, _ = run(s, tmp_path, factory=_mock({"judge": ["I think it is fine", "no json here either"]}))
    (u,) = out["outcome"]["unresolved"]
    assert u["kind"] == "branch" and is_verification_failure(u)
    assert out["final_output_node"] == "worker" and out["status"] == VERIFICATION_FAILED
    assert "verdict could not be read, so its branch was not taken" in out["final_output"]


# ── 검증이 아닌 미해결은 그대로 ─────────────────────────────────────────

def test_a_fixed_count_loop_has_no_verifier_and_stays_completed(tmp_path):
    """조건 없이 max_iterations 만 있는 루프는 N번 돌고 끝나는 설계다 — 판정이 없으니 검증 실패가 아니다(종전 기록 · 종료 코드 1 은 그대로)."""
    s = team([node("writer"), node("critic")], [edge("writer", "critic"), edge("critic", "writer", max_iterations=2)], "critic")
    out, _ = run(s, tmp_path)
    assert out["status"] == "completed" and out["loop_counts"] == {"critic->writer": 2}
    (u,) = out["outcome"]["unresolved"]
    assert u["condition"] is None and not is_verification_failure(u)
    assert not out["final_output"].startswith("⚠ UNVERIFIED")


def test_which_unresolved_entries_count_as_verification_failures():
    loop = {"checker": "v", "target": "w", "condition": "output.verdict != 'pass'"}
    assert is_verification_failure(loop)
    assert is_verification_failure({**loop, "stalled": True}) and is_verification_failure({**loop, "last_verdict": None})
    assert is_verification_failure({"kind": "gate", "checker": "v", "target": "t"})
    assert is_verification_failure({"kind": "branch", "checker": "v", "condition": "output.verdict == 'pass'"})
    assert not is_verification_failure({"checker": "v", "target": "w", "condition": None})
    assert not is_verification_failure({"kind": "dispatch", "checker": "m", "target": "b"})
    assert not is_verification_failure({"kind": "something-new", "checker": "x"}), "모르는 종류는 검증으로 세지 않는다"


# ── 재개 ────────────────────────────────────────────────────────────────

def test_resuming_an_exhausted_run_makes_no_calls_and_is_not_forgiven(tmp_path):
    """재개는 loop_counts 를 승계한다 — 상한이 찬 run 은 호출 없이 같은 미해결로 끝나야지, 이전 낙제를 잃고 completed 가 되면 안 된다."""
    out1, _ = _failing_scan(tmp_path / "a")
    assert out1["status"] == VERIFICATION_FAILED
    out2, _ = run(_scan(), tmp_path / "b", factory=_mock({"fact_check": [_pass("SHOULD NOT BE ASKED")]}), resume_from=out1)
    assert out2["resumed_from"] == out1["run_id"] and out2["totals"]["calls"] == 0
    assert out2["status"] == VERIFICATION_FAILED and len(out2["outcome"]["unresolved"]) == 1
    assert out2["final_output"].startswith("⚠ UNVERIFIED") and out2["final_output"].endswith("draft 3")


def test_resuming_after_a_verifier_that_could_not_run_can_finish_completed(tmp_path):
    out1, _ = run(_checked("worker"), tmp_path / "a", factory=lambda e: _Dies(e, "verifier"))
    assert out1["status"] == VERIFICATION_FAILED
    ok = json.dumps({"verdict": "pass", "failed_items": [], "feedback": "", "verified_summary": ""})
    out2, _ = run(_checked("worker"), tmp_path / "b", factory=_mock({"verifier": [ok]}), resume_from=out1)
    assert out2["status"] == "completed" and out2["outcome"]["unresolved"] == []
    assert [x["node"] for x in out2["node_executions"]] == ["verifier"], "판정자만 다시 돈다 — 작업 노드는 복원된다"


def test_the_run_record_is_what_the_cli_and_server_read(tmp_path):
    """`nabla run` 은 stdout 에 run.json 을 그대로 낸다 — 같은 객체가 상태와 최종 결과를 둘 다 싣는다."""
    out, runner = _failing_scan(tmp_path)
    again = asyncio.run(make_runner(_scan(), tmp_path / "again",
                                    factory=_mock({"fact_check": [_pass("R")]})).run())
    assert {out["status"], again["status"]} == {VERIFICATION_FAILED, "completed"}
    assert runner.status == out["status"]


# ── 어느 노드의 글이 초안인가 — 모양별 반례(독립 검토에서 나온 것들) ───────────────────────────────

class _Flaky(MockAdapter):
    """노드 `dead` 의 `fail_calls` 번째(1부터) 호출을 `error` 로 실패시킨다(대체 글이 남는다). 나머지는 mock 이다."""

    def __init__(self, entry, dead, fail_calls, error, scripted=None):
        super().__init__(entry, scripted=scripted or {})
        self._dead, self._fail, self._error, self._n = dead, set(fail_calls), error, 0

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == self._dead:
            self._n += 1
            if self._n in self._fail:
                return AdapterResult(text=f"Error: {self._error} (partial: '# Rep')", duration=0.0, ok=False, error=self._error)
        return await super().call(prompt, node_spec, ws, **kw)


def _judge(nid: str, **extra) -> dict:
    return node(nid, output_contract="structured_json", output_schema=dict(V), **extra)


def _two_judges() -> dict:
    """작성자 → 판정 1 → 판정 2, 둘 다 작성자에게 되돌린다 — 최종 노드는 판정 2."""
    return team([node("w"), _judge("j1"), _judge("j2")],
                [edge("w", "j1"), edge("j1", "j2"),
                 edge("j1", "w", condition="output.verdict != 'pass'", max_iterations=1),
                 edge("j2", "w", condition="output.verdict != 'pass'", max_iterations=1)], "j2")


def test_serial_judges_leave_the_writer_as_the_draft_not_the_first_judge(tmp_path):
    out, _ = run(_two_judges(), tmp_path, factory=_mock({
        "w": ["draft 1", "draft 2", "draft 3", "draft 4"], "j1": [_fail("claim A")] * 4, "j2": [_fail("claim A")] * 4}))
    text = out["final_output"]
    assert out["status"] == VERIFICATION_FAILED
    assert "Last draft from 'w' (unverified):" in text and "Last draft from 'j1'" not in text and "Last draft from 'j2'" not in text
    assert '"verdict"' not in text, "판정 JSON 이 초안 자리를 차지했다"
    assert "Failed items (1):" in text and text.count("claim A") == 1, "두 판정자가 같은 지적을 해도 한 번만 센다"


def test_a_passing_final_judge_does_not_hide_the_work_of_an_unresolved_first_judge(tmp_path):
    out, _ = run(_two_judges(), tmp_path, factory=_mock({
        "w": ["DELIVERABLE v1", "DELIVERABLE v2"], "j1": [_fail("claim A")] * 3, "j2": [_pass("")] * 3}))
    assert out["status"] == VERIFICATION_FAILED and out["final_output_node"] == "j2"
    assert out["final_output"].rstrip().endswith("DELIVERABLE v2"), "통과한 최종 판정자의 JSON 이 결과물을 가렸다"
    assert '"verdict": "pass"' not in out["final_output"]


def test_a_spawn_template_in_the_loop_body_is_the_draft_not_its_leader(tmp_path):
    leader = node("leader", output_contract="structured_json", output_schema={"subtasks": "list"})
    s = team([leader, node("worker", is_template=True), _judge("verifier")],
             [edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 3}), edge("worker", "verifier"),
              edge("verifier", "leader", condition="output.verdict != 'pass'", max_iterations=1)], "verifier")

    def plan(n):
        return json.dumps({"subtasks": [f"task A{n}", f"task B{n}"]})
    out, _ = run(s, tmp_path, factory=_mock({"leader": [plan(1), plan(2)],
                                             "worker": ["RESULT A1", "RESULT B1", "RESULT A2", "RESULT B2"], "verifier": [_fail("bad")] * 3}))
    text = out["final_output"]
    assert out["status"] == VERIFICATION_FAILED and "Last draft from 'worker' (unverified):" in text
    assert "RESULT A2" in text and "RESULT B2" in text and "Last draft from 'leader'" not in text


def test_a_prose_judge_that_is_also_the_worker_keeps_its_own_text(tmp_path):
    """camel — 지시자 ⇄ 조수, 판정은 조수 글의 표지다. 일의 결과물은 조수의 글이라 판정자(최종 노드) 자신의 글도 함께 낸다."""
    from _teams import camel
    out, _ = run(camel(), tmp_path, factory=_mock({
        "instructor": ["INSTRUCTION 1", "INSTRUCTION 2", "INSTRUCTION 3", "INSTRUCTION 4"],
        "assistant": ["ASSISTANT WORK v1", "ASSISTANT WORK v2", "ASSISTANT WORK v3", "ASSISTANT WORK v4 (no marker)"]}))
    text = out["final_output"]
    assert out["status"] == VERIFICATION_FAILED and out["final_output_node"] == "assistant"
    assert "ASSISTANT WORK v4 (no marker)" in text, "작업자 겸 판정자의 결과물이 최종 결과에서 빠졌다"
    assert "readable verdict" not in text and "did not pass after" in text


def test_a_prose_reviewer_that_never_approves_is_described_plainly_and_keeps_its_critique(tmp_path):
    s = team([node("writer"), node("reviewer")],
             [edge("writer", "reviewer"), edge("reviewer", "writer", condition="text not contains '<<PASS>>'", max_iterations=2)],
             "reviewer")
    out, _ = run(s, tmp_path, factory=_mock({"writer": ["draft 1", "draft 2", "draft 3"],
                                             "reviewer": ["needs work: cite sources", "still wrong: numbers", "still not good"]}))
    text = out["final_output"]
    assert out["status"] == VERIFICATION_FAILED
    assert "- 'reviewer' did not pass after 2/2 rework rounds\n" in text, "텍스트 판정은 verdict 칸이 없어도 읽은 판정이다"
    assert "readable verdict" not in text and "last verdict" not in text
    assert "Last draft from 'writer' (unverified):\n\ndraft 3" in text and "still not good" in text


def test_a_json_judge_without_a_verdict_key_is_not_called_unreadable(tmp_path):
    s = team([node("writer"), node("panel", output_contract="structured_json",
                                   output_schema={"severity": "blocking|none", "findings": "list"})],
             [edge("writer", "panel"), edge("panel", "writer", condition="output.severity == 'blocking'", max_iterations=2)], "panel")
    blocking = json.dumps({"severity": "blocking", "findings": ["F1 wrong number", "F2 missing source"]})
    out, _ = run(s, tmp_path, factory=_mock({"writer": ["draft 1", "draft 2", "draft 3"], "panel": [blocking] * 3}))
    text = out["final_output"]
    assert out["status"] == VERIFICATION_FAILED
    assert "- 'panel' did not pass after 2/2 rework rounds\n" in text and "readable verdict" not in text
    assert "Last draft from 'writer'" in text and '"severity"' not in text


def test_a_failed_last_call_of_the_work_node_does_not_replace_its_last_good_draft(tmp_path):
    s = team([node("worker"), _judge("verifier")],
             [edge("worker", "verifier"), edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
             "verifier", policy={"on_node_failure": "skip", "retry_per_node": 0})
    out, _ = run(s, tmp_path, factory=lambda e: _Flaky(e, "worker", [3], "stream disconnected", {
        "verifier": [_fail("x")] * 4, "worker": ["GOOD DRAFT 1", "GOOD DRAFT 2", "unused"]}))
    text = out["final_output"]
    assert out["status"] == VERIFICATION_FAILED
    assert text.rstrip().endswith("GOOD DRAFT 2") and "stream disconnected" not in text, "실패한 호출의 대체 글이 초안이 되었다"


def test_with_no_usable_draft_only_the_head_goes_out(tmp_path):
    s = team([node("worker"), _judge("verifier")],
             [edge("worker", "verifier"), edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
             "verifier", policy={"on_node_failure": "skip", "retry_per_node": 0})
    out, _ = run(s, tmp_path, factory=lambda e: _Flaky(e, "worker", [1, 2, 3, 4], "boom", {"verifier": [_fail("nothing was produced")] * 4}))
    text = out["final_output"]
    assert out["status"] == VERIFICATION_FAILED
    assert text.startswith("⚠ UNVERIFIED") and "1. nothing was produced" in text
    assert "Last draft" not in text and '"verdict"' not in text, "초안이 없으면 머리만 나간다(D412)"


def test_object_failed_items_are_written_as_json_not_python_repr(tmp_path):
    obj = json.dumps({"verdict": "fail", "failed_items": [{"claim": "A", "why": "no source"}], "feedback": "x"})
    out, _ = _failing_scan(tmp_path, fact_check=[obj] * 3)
    assert '1. {"claim": "A", "why": "no source"}' in out["final_output"]


def test_the_unreadable_marker_is_set_only_when_the_verdict_was_unreadable(tmp_path):
    out, _ = _failing_scan(tmp_path)
    (exhausted,) = out["outcome"]["unresolved"]
    assert "unreadable" not in exhausted and "stalled" not in exhausted
    blocked, _ = run(_checked("worker"), tmp_path / "b", factory=lambda e: _Dies(e, "verifier"))
    (lost,) = blocked["outcome"]["unresolved"]
    assert lost["unreadable"] is True


def test_loop_work_ends_skips_judges_and_stays_inside_the_body():
    from backend import graph_util
    ids = ["research", "planner", "coder", "j1", "j2"]
    loop = {"condition": "output.verdict != 'pass'", "max_iterations": 1}
    edges = [edge("research", "planner"), edge("research", "j2"), edge("planner", "coder"), edge("coder", "j1"), edge("j1", "j2"),
             edge("j1", "planner", **loop), edge("j2", "planner", **loop)]
    assert graph_util.loop_work_ends(ids, edges, "planner", "j2", {"j1", "j2"}) == ["coder"]
    assert graph_util.loop_work_ends(ids, edges, "planner", "j1", {"j1", "j2"}) == ["coder"]


# ── 사용량 한도 — 검증 실패를 한도 초과로 오표시하지 않는다 ─────────────────────────────────────────

def _limit_team() -> dict:
    return team([node("worker"), _judge("verifier")],
                [edge("worker", "verifier"), edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
                "worker", policy={"on_node_failure": "skip", "retry_per_node": 0})


def test_a_recovered_rate_limit_does_not_make_a_verification_failure_look_like_a_usage_limit(tmp_path):
    out, _ = run(_limit_team(), tmp_path, factory=lambda e: _Flaky(
        e, "worker", [2], "429 Too Many Requests rate limit exceeded", {"verifier": [_fail("x")] * 4, "worker": ["d1", "d2", "d3"]}))
    assert out["status"] == VERIFICATION_FAILED
    assert "usage_limit" not in out and out.get("status_detail") is None, "앞 회차에서 회복한 429 가 한도 초과로 보였다"


def test_a_checker_blocked_by_a_usage_limit_keeps_the_usage_limit_badge(tmp_path):
    out, _ = run(_limit_team(), tmp_path, factory=lambda e: _Flaky(
        e, "verifier", [1], "429 Too Many Requests: usage limit reached, resets at 5pm", {"worker": ["d1", "d2"]}))
    assert out["status"] == VERIFICATION_FAILED
    assert out.get("status_detail") == "usage_limited" and out["usage_limit"], "판정자가 한도에 막힌 것은 원인이다"


def test_the_stored_run_document_follows_the_same_rule():
    from backend.usage_limit import run_usage_limit
    limited = {"node": "worker", "status": "failed", "error": "429 Too Many Requests: usage limit reached, resets at 5pm"}
    doc = {"status": VERIFICATION_FAILED, "outcome": {"unresolved": [{"checker": "verifier"}]},
           "node_executions": [limited, {"node": "verifier", "status": "ok"}]}
    assert run_usage_limit(doc) is None, "작업 노드의 지난 회차 429 는 검증 실패의 원인이 아니다"
    blocked = {**doc, "node_executions": [{"node": "worker", "status": "ok"}, {**limited, "node": "verifier"}]}
    assert run_usage_limit(blocked), "끝내 판정하지 못한 판정자의 429 는 원인이다"
    assert run_usage_limit({**doc, "status": "failed"}), "대조 — failed run 은 종전대로 모든 호출을 본다"

"""병렬 작업자 + 집계 노드의 실행 — 동시에 돌고, 실패를 견디고, 되돌리고, 구조화 요약을 넘긴다(D563). 팀은 mock 어댑터로 돈다."""
from __future__ import annotations

import asyncio
import json

import pytest

from backend import graph_util
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.output_parser import ParsedOutput

from _m2_helpers import edge, events_of, make_runner, node, team

CRITERIA = [{"id": "accuracy", "weight": 2}, {"id": "clarity", "weight": 1}]
WORKERS = ("alpha", "beta", "gamma")


def fan_out(*, loop: bool = False, aggregate: dict | None = None, policy: dict | None = None) -> dict:
    judge = node("judge", aggregate={"criteria": CRITERIA, **(aggregate or {})})
    del judge["output_contract"]
    nodes = [node("plan"), *[node(w) for w in WORKERS], judge, node("report")]
    edges = [*[edge("plan", w) for w in WORKERS], *[edge(w, "judge") for w in WORKERS], edge("judge", "report", condition="output.decision == 'advance'")]
    if loop:
        edges.append(edge("judge", "plan", condition="output.decision == 'retry'", max_iterations=2))
    return team(nodes, edges, "report", policy={"max_parallel": 3, **(policy or {})},
                 groups=[{"id": "workers", "nodes": list(WORKERS)}])


class Script(MockAdapter):
    """작업자가 **동시에 안에** 있어야 풀리는 장벽 — 시간 가정 없이 병렬을 잰다."""

    def __init__(self, entry, state):
        super().__init__(entry)
        self.st = state

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        turn = self.st["calls"][nid] = self.st["calls"].get(nid, 0) + 1
        self.st["prompts"].setdefault(nid, []).append(prompt)
        if nid in WORKERS:
            if nid in self.st["fail"]:
                return AdapterResult(text="", duration=0.0, ok=False, error="boom")
            await self._barrier(turn)
            return AdapterResult(text=self.st.get("draft", "{nid} draft {turn}").format(nid=nid, turn=turn), duration=0.0, ok=True)
        if nid == "judge":
            return AdapterResult(text=json.dumps(self.st["judge"](turn)), duration=0.0, ok=True)
        if nid == "plan" and "plan" in self.st:
            return AdapterResult(text=json.dumps(self.st["plan"]), duration=0.0, ok=True)
        if nid in self.st["fail"]:
            return AdapterResult(text="", duration=0.0, ok=False, error="boom")
        return AdapterResult(text=f"{nid} out {turn}", duration=0.0, ok=True)

    async def _barrier(self, turn):
        live = len(WORKERS) - len(self.st["fail"])
        room = self.st["rooms"].setdefault(turn, {"in": 0, "peak": 0, "full": asyncio.Event()})
        room["in"] += 1
        room["peak"] = max(room["peak"], room["in"])
        if room["peak"] >= live:
            room["full"].set()
        try:
            await asyncio.wait_for(room["full"].wait(), timeout=self.st.get("barrier_timeout", 5))
        except asyncio.TimeoutError:
            pass
        room["in"] -= 1


def verdict(score: float, *names: str, **extra) -> dict:
    return {"scores": [{"candidate": n, "scores": {"accuracy": score, "clarity": score}, "why": "w", "duplicate_of": ""} for n in names],
            "decision": "advance", "summary": "the best draft works", "feedback": "be sharper", **extra}


def run(struct, tmp_path, judge, fail=(), resume_from=None, **extra):
    async def go():
        st = {"calls": {}, "prompts": {}, "rooms": {}, "fail": set(fail), "judge": judge, **extra}
        runner = make_runner(struct, tmp_path, factory=lambda e: Script(e, st), resume_from=resume_from)
        return await runner.run(), st
    return asyncio.run(go())


def judge_record(out: dict, turn: int = -1) -> dict:
    return [r for r in out["node_executions"] if r["node"] == "judge"][turn]


def test_workers_run_together_and_the_judge_passes_a_structured_summary_on(tmp_path):
    out, st = run(fan_out(), tmp_path, lambda _: verdict(8, *WORKERS))
    assert out["status"] == "completed"
    assert st["rooms"][1]["peak"] == 3, "the workers did not run at the same time"
    parsed = judge_record(out)["output_parsed"]
    assert parsed["selected"] == "alpha" and parsed["merged"] == "alpha draft 1" and parsed["decision"] == "advance"
    report_input = st["prompts"]["report"][0]
    assert "the best draft works" in report_input and "alpha draft 1" in report_input
    assert "beta draft 1" not in report_input, "the next stage gets the summary, not every worker's output"


def test_a_loop_back_reruns_the_whole_group_at_the_same_time_with_the_feedback(tmp_path):
    answers = {1: verdict(4, *WORKERS), 2: verdict(9, *WORKERS)}
    out, st = run(fan_out(loop=True, aggregate={"pass_score": 7}), tmp_path, answers.__getitem__)
    assert out["status"] == "completed" and out["loop_counts"] == {"judge->plan": 1}
    assert st["calls"] == {"plan": 2, "alpha": 2, "beta": 2, "gamma": 2, "judge": 2, "report": 1}
    assert st["rooms"][2]["peak"] == 3, "the second round ran one worker at a time"
    assert "be sharper" in st["prompts"]["plan"][1]


def test_a_failed_worker_does_not_stop_the_others(tmp_path):
    out, st = run(fan_out(), tmp_path, lambda _: verdict(8, "alpha", "gamma"), fail=["beta"])
    assert out["status"] == "completed"
    assert judge_record(out)["output_parsed"]["failed"] == ["beta"]
    assert any(w["kind"] == "aggregate_candidate_failed" and w["node"] == "beta" for w in out["warnings"])


def test_a_judge_that_writes_a_row_for_the_failed_worker_still_finishes(tmp_path):
    def answer(_):
        v = verdict(8, "alpha", "gamma")
        v["scores"].append({"candidate": "beta", "scores": {"accuracy": 0, "clarity": 0}, "why": "no output", "duplicate_of": ""})
        return v
    out, st = run(fan_out(), tmp_path, answer, fail=["beta"])
    assert out["status"] == "completed" and st["calls"]["judge"] == 1
    assert judge_record(out)["output_parsed"]["failed"] == ["beta"]


def test_a_failed_worker_with_another_consumer_still_stops_the_run(tmp_path):
    struct = fan_out()
    struct["graph"]["nodes"].append(node("audit"))
    struct["graph"]["edges"].append(edge("beta", "audit"))
    out, st = run(struct, tmp_path, lambda _: verdict(8, "alpha", "gamma"), fail=["beta"])
    assert out["status"] == "failed" and "audit" not in st["calls"]


def test_a_dead_worker_does_not_switch_off_stall_detection(tmp_path):
    struct = fan_out(policy={"max_total_calls": 60})
    struct["graph"]["edges"].append(edge("judge", "plan", condition="output.decision == 'retry'"))
    out, st = run(struct, tmp_path, lambda _: verdict(3, "alpha", "gamma", decision="retry"), fail=["beta"], draft="{nid} the same draft", plan="the same plan")
    assert any(u.get("stalled") for u in out["outcome"]["unresolved"])
    assert st["calls"]["judge"] < 10


def test_a_failed_worker_outside_a_group_is_left_out_too(tmp_path):
    struct = fan_out()
    struct["graph"]["parallel_groups"] = []
    out, st = run(struct, tmp_path, lambda _: verdict(8, "alpha", "gamma"), fail=["beta"], barrier_timeout=0.05)
    assert out["status"] == "completed" and st["calls"]["gamma"] == 1
    assert judge_record(out)["output_parsed"]["failed"] == ["beta"]


def test_a_worker_that_fails_on_the_second_round_does_not_compete_with_its_old_output(tmp_path):
    class FailsLater(Script):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "beta" and self.st["calls"].get("beta") == 1:
                self.st["calls"]["beta"] = 2
                return AdapterResult(text="", duration=0.0, ok=False, error="boom")
            return await super().call(prompt, node_spec, ws, **kw)

    async def go():
        st = {"calls": {}, "prompts": {}, "rooms": {}, "fail": set(), "barrier_timeout": 0.05,
              "judge": {1: verdict(4, *WORKERS), 2: verdict(9, "alpha", "gamma")}.__getitem__}
        runner = make_runner(fan_out(loop=True, aggregate={"pass_score": 7}), tmp_path, factory=lambda e: FailsLater(e, st))
        return await runner.run()

    out = asyncio.run(go())
    assert out["status"] == "completed"
    assert judge_record(out)["output_parsed"]["failed"] == ["beta"]


def test_too_few_results_fail_the_aggregate_without_calling_the_judge(tmp_path):
    out, st = run(fan_out(aggregate={"min_candidates": 2}), tmp_path, lambda _: verdict(8, "alpha"), fail=["beta", "gamma"])
    assert out["status"] == "failed" and "judge" not in st["calls"]
    assert judge_record(out)["reason"] == "too_few_candidates"


def test_an_answer_that_skips_a_candidate_gets_one_retry_then_parse_error(tmp_path):
    out, st = run(fan_out(), tmp_path, lambda _: verdict(8, "alpha", "beta"))
    assert st["calls"]["judge"] == 2 and judge_record(out)["status"] == "parse_error"
    assert "gamma" in judge_record(out)["parse_error"]


def test_a_second_answer_can_fix_the_first(tmp_path):
    answers = {1: verdict(8, "alpha"), 2: verdict(8, *WORKERS)}
    out, st = run(fan_out(), tmp_path, answers.__getitem__)
    assert out["status"] == "completed" and st["calls"]["judge"] == 2


def test_the_re_request_says_what_to_fix(tmp_path):
    answers = {1: verdict(8, "alpha", "beta"), 2: verdict(8, *WORKERS)}
    _, st = run(fan_out(), tmp_path, answers.__getitem__)
    first, second = st["prompts"]["judge"]
    assert "gamma" in second[len(first):]


def test_a_missing_decision_is_asked_again_instead_of_passing(tmp_path):
    def answer(turn):
        v = verdict(3, *WORKERS)
        return v if turn == 2 else {k: x for k, x in v.items() if k != "decision"}
    out, st = run(fan_out(), tmp_path, answer)
    assert st["calls"]["judge"] == 2 and out["status"] == "completed"


def test_long_drafts_do_not_push_the_summary_or_the_feedback_past_the_cap(tmp_path):
    answers = {1: verdict(4, *WORKERS, decision="retry"), 2: verdict(9, *WORKERS)}
    _, st = run(fan_out(loop=True), tmp_path, answers.__getitem__, draft="{nid} draft {turn} " + "x" * 6000)
    assert "be sharper" in st["prompts"]["plan"][1]
    assert "the best draft works" in st["prompts"]["report"][0]


def test_resume_gives_the_next_stage_the_same_summary(tmp_path):
    struct = fan_out()
    first, st = run(struct, tmp_path, lambda _: verdict(8, *WORKERS), fail=["report"])
    assert first["status"] == "failed" and "alpha draft 1" in st["prompts"]["report"][0]
    second, st2 = run(json.loads(json.dumps(struct)), tmp_path, lambda _: verdict(8, *WORKERS), resume_from=first)
    assert "judge" not in st2["calls"] and second["status"] == "completed"
    assert "alpha draft 1" in st2["prompts"]["report"][0] and "the best draft works" in st2["prompts"]["report"][0]


def test_the_plain_mock_adapter_runs_an_aggregate_team(tmp_path):
    out = asyncio.run(make_runner(fan_out(), tmp_path).run())
    assert out["status"] == "completed"
    assert judge_record(out)["output_parsed"]["selected"] == "alpha"


def test_the_selected_worker_changes_reach_the_next_stage(tmp_path):
    runner = make_runner(fan_out(), tmp_path)
    runner._wt_changes = {"beta": "the chosen diff", "alpha": "the other diff"}
    runner._worktrees = {"beta": "wt-beta"}
    runner.outputs["judge"] = ParsedOutput("structured_json", {"selected": "beta", "decision": "advance"}, ok=True, text="summary")
    blocks = "\n".join(runner._forward_inputs("report"))
    assert "the chosen diff" in blocks and "the other diff" not in blocks


def blind(struct: dict) -> dict:
    for e in struct["graph"]["edges"]:
        if e["to"] == "judge":
            e["transfer"] = {**e["transfer"], "visibility": {"source_identity": False}}
    return struct


def test_a_blind_review_hides_the_names_and_reads_the_labels(tmp_path):
    struct = blind(fan_out())
    labelled = verdict(8, "A", "B", "C")
    labelled["scores"][1]["scores"] = {"accuracy": 10, "clarity": 10}
    out, st = run(struct, tmp_path, lambda _: labelled)
    assert out["status"] == "completed"
    parsed = judge_record(out)["output_parsed"]
    assert parsed["selected"] == "beta" and parsed["merged"] == "beta draft 1"
    prompt = st["prompts"]["judge"][0]
    assert all(prompt.count(w) == prompt.count(f"{w} draft") for w in WORKERS), "a worker's name leaked past its own text"


def test_a_blind_judge_does_not_get_the_names_back_on_the_next_round(tmp_path):
    struct = blind(fan_out(loop=True, aggregate={"pass_score": 7}))
    for n in struct["graph"]["nodes"]:
        if n["id"] == "judge":
            n["memory"] = "stateless"
    answers = {1: verdict(4, "A", "B", "C"), 2: verdict(9, "A", "B", "C")}
    out, st = run(struct, tmp_path, answers.__getitem__)
    assert out["status"] == "completed"
    prompt = st["prompts"]["judge"][1]
    assert all(prompt.count(w) == prompt.count(f"{w} draft") for w in WORKERS)


def test_a_blind_re_request_names_the_label_the_judge_saw(tmp_path):
    answers = {1: verdict(8, "A", "B"), 2: verdict(8, "A", "B", "C")}
    out, st = run(blind(fan_out()), tmp_path, answers.__getitem__)
    first, second = st["prompts"]["judge"]
    added = second[len(first):]
    assert "'C'" in added and not any(w in added for w in WORKERS), added
    assert out["status"] == "completed"


def test_spawned_instances_are_candidates_one_by_one(tmp_path):
    judge = node("judge", aggregate={"criteria": CRITERIA})
    del judge["output_contract"]
    leader = node("plan", output_contract="structured_json", output_schema={"subtasks": "list", "final_answer": "str"})
    struct = team([leader, node("worker", is_template=True), judge, node("report")],
                   [edge("plan", "worker", spawn={"from_field": "subtasks", "max_instances": 3}), edge("worker", "judge"), edge("judge", "report")],
                   "report", policy={"max_parallel": 3})
    out, st = run(struct, tmp_path, lambda _: verdict(7, "worker#0", "worker#1"), plan={"subtasks": ["one", "two"], "final_answer": ""})
    assert out["status"] == "completed"
    parsed = judge_record(out)["output_parsed"]
    assert [r["candidate"] for r in parsed["ranking"]] == ["worker#0", "worker#1"]
    assert parsed["merged"] == "worker#0 out 1"


def spawned(**transfer) -> dict:
    judge = node("judge", aggregate={"criteria": CRITERIA})
    del judge["output_contract"]
    leader = node("plan", output_contract="structured_json", output_schema={"subtasks": "list", "final_answer": "str"})
    to_judge = edge("worker", "judge")
    to_judge["transfer"] = {**to_judge["transfer"], **transfer}
    return team([leader, node("worker", is_template=True), judge, node("report")],
                 [edge("plan", "worker", spawn={"from_field": "subtasks", "max_instances": 3}), to_judge, edge("judge", "report")],
                 "report", policy={"max_parallel": 3})


@pytest.mark.parametrize("payload", ["full", "structured_json"])
def test_a_blind_judge_sees_and_is_asked_about_each_spawned_instance_by_label(tmp_path, payload):
    answers = {1: verdict(7, "A"), 2: verdict(7, "A", "B")}
    out, st = run(spawned(payload=payload, visibility={"source_identity": False}), tmp_path, answers.__getitem__,
                  plan={"subtasks": ["one", "two"], "final_answer": ""})
    first, second = st["prompts"]["judge"]
    assert "익명 참여자 A" in first and "익명 참여자 B" in first
    assert first.count("worker#") == first.count("worker#0 out") + first.count("worker#1 out"), "an instance name leaked past its own text"
    added = second[len(first):]
    assert "'B'" in added and "worker#" not in added, added
    assert out["status"] == "completed"
    assert [r["candidate"] for r in judge_record(out)["output_parsed"]["ranking"]] == ["worker#0", "worker#1"]


def test_labels_after_a_spawned_source_keep_counting_on(tmp_path):
    struct = spawned(visibility={"source_identity": False})
    solo = edge("solo", "judge")
    solo["transfer"] = {**solo["transfer"], "visibility": {"source_identity": False}}
    struct["graph"]["nodes"].append(node("solo"))
    struct["graph"]["edges"] += [edge("plan", "solo"), solo]
    out, st = run(struct, tmp_path, lambda _: verdict(7, "A", "B", "C"), plan={"subtasks": ["one", "two"], "final_answer": ""})
    assert out["status"] == "completed"
    assert [r["candidate"] for r in judge_record(out)["output_parsed"]["ranking"]] == ["worker#0", "worker#1", "solo"]


@pytest.mark.parametrize("blind_edge", [True, False])
def test_a_resumed_judge_still_reads_every_spawned_instance(tmp_path, blind_edge):
    struct = spawned(visibility={"source_identity": False}) if blind_edge else spawned()
    names = ("A", "B") if blind_edge else ("worker#0", "worker#1")
    plan = {"subtasks": ["one", "two"], "final_answer": ""}
    first, _ = run(struct, tmp_path, lambda _: {}, plan=plan)
    assert first["status"] == "failed"
    second, st = run(json.loads(json.dumps(struct)), tmp_path, lambda _: verdict(7, *names), resume_from=first, plan=plan)
    assert not any(n.startswith(("plan", "worker")) for n in st["calls"]), st["calls"]
    prompt = st["prompts"]["judge"][0]
    assert "worker#0 out 1" in prompt and "worker#1 out 1" in prompt
    assert second["status"] == "completed"
    assert [r["candidate"] for r in judge_record(second)["output_parsed"]["ranking"]] == ["worker#0", "worker#1"]


def instances(runner, texts: list[str]) -> None:
    """템플릿 `worker` 를 인스턴스 둘로 펼친 뒤의 출력 — 살아 있는 실행처럼 결합 출력과 인스턴스 출력을 함께 둔다."""
    runner.outputs["worker"] = ParsedOutput("structured_json", list(texts), ok=True,
                                            text="\n\n".join(f"[worker#{i}]\n{t}" for i, t in enumerate(texts)))
    for i, t in enumerate(texts):
        runner.outputs[f"worker#{i}"] = ParsedOutput("prose", t, ok=True, text=t)


def test_a_blind_handoff_from_spawned_instances_shows_no_instance_paths(tmp_path):
    runner = make_runner(spawned(payload="handoff", visibility={"source_identity": False}), tmp_path)
    instances(runner, ["worker#0 out 1", "worker#1 out 1"])
    for i in range(2):
        folder = runner._node_artifacts_dir(f"worker#{i}")
        folder.mkdir(parents=True)
        (folder / "answer.md").write_text("draft", encoding="utf-8")
    blocks = "\n".join(runner._forward_inputs("judge"))
    assert "익명 참여자 A" in blocks and "익명 참여자 B" in blocks
    assert blocks.count("worker") == blocks.count("worker#0 out") + blocks.count("worker#1 out"), blocks


def test_spawned_instances_share_the_cap_of_a_blind_edge(tmp_path):
    runner = make_runner(spawned(cap=200, visibility={"source_identity": False}), tmp_path)
    instances(runner, ["x" * 400, "y" * 400])
    blocks = runner._forward_inputs("judge")
    assert len(blocks) == 2 and "x" in blocks[0] and "y" in blocks[1]
    assert blocks[0].count("x") + blocks[1].count("y") <= 200, blocks


def test_context_edges_are_not_candidates(tmp_path):
    struct = fan_out(aggregate={"candidates": list(WORKERS)})
    struct["graph"]["edges"].append(edge("plan", "judge"))
    out, st = run(struct, tmp_path, lambda _: verdict(8, *WORKERS))
    assert out["status"] == "completed"
    assert [r["candidate"] for r in judge_record(out)["output_parsed"]["ranking"]] == list(WORKERS)


def test_a_shared_folder_runs_the_group_in_turn_and_says_so(tmp_path):
    async def go():
        st = {"calls": {}, "prompts": {}, "rooms": {}, "fail": set(), "barrier_timeout": 0.05, "judge": lambda _: verdict(8, *WORKERS)}
        runner = make_runner(fan_out(), tmp_path, factory=lambda e: Script(e, st))
        runner.workspace = tmp_path
        runner.sem = asyncio.Semaphore(1)
        return await runner.run()

    out = asyncio.run(go())
    assert any(w["kind"] == "parallel_serialized" and w["node"] == "workers" for w in out["warnings"])


@pytest.mark.parametrize("groups", [None, [{"id": "g", "nodes": list(WORKERS)}]])
def test_body_batches_keep_the_order_and_join_only_group_members(groups):
    body = ["plan", *WORKERS, "judge"]
    preds = {w: {"plan"} for w in WORKERS} | {"judge": set(WORKERS)}
    batches = graph_util.body_batches(body, preds, groups)
    assert sum(batches, []) == body
    assert batches == ([["plan"], list(WORKERS), ["judge"]] if groups else [[n] for n in body])


def test_body_batches_hold_back_a_member_whose_upstream_has_not_run():
    batches = graph_util.body_batches(["a", "m", "b"], {"b": {"m"}}, [{"id": "g", "nodes": ["a", "b"]}])
    assert batches == [["a"], ["m"], ["b"]]


def test_a_nested_aggregate_keeps_its_candidates(tmp_path):
    from backend.composite import flatten_structure

    judge = node("judge", aggregate={"criteria": CRITERIA, "candidates": list(WORKERS)})
    del judge["output_contract"]
    child = team([*[node(w) for w in WORKERS], judge], [edge(w, "judge") for w in WORKERS], "judge", groups=[{"id": "g", "nodes": list(WORKERS)}])
    child["meta"]["id"] = "child"
    parent = team([{"id": "box", "kind": "org", "org_ref": "child"}, node("after")], [edge("box", "after")], "after")
    flat, _ = flatten_structure(parent, lambda ref: child if ref == "child" else None)
    nested = next(n for n in flat["graph"]["nodes"] if n["id"] == "box.judge")
    assert nested["aggregate"]["candidates"] == [f"box.{w}" for w in WORKERS]


def test_a_member_behind_a_template_waits_for_the_spawner_on_a_retry(tmp_path):
    """본문의 템플릿을 묶음 계산에서 빼면 `a` 가 리더보다 먼저 돌아 지난 회차의 인스턴스 출력을 읽는다."""
    leader = node("leader", output_contract="structured_json", output_schema={"subtasks": "list", "final_answer": "str"})
    check = node("check", output_contract="structured_json", output_schema={"verdict": "pass|fail"})
    struct = team([node("entry"), node("x"), leader, node("T", is_template=True), node("a"), check],
                   [edge("entry", "x"), edge("entry", "leader"), edge("leader", "T", spawn={"from_field": "subtasks", "max_instances": 2}),
                    edge("T", "a"), edge("x", "check"), edge("a", "check"),
                    edge("check", "entry", condition="output.verdict == 'fail'", max_iterations=2)],
                   "check", policy={"max_parallel": 3}, groups=[{"id": "g", "nodes": ["x", "a"]}])
    order: list[str] = []

    class Ordered(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            order.append(nid)
            turn = order.count(nid)
            answers = {"leader": {"subtasks": [f"task {turn}"], "final_answer": ""}, "check": {"verdict": "fail" if turn == 1 else "pass"}}
            text = json.dumps(answers[nid]) if nid in answers else f"{nid} out {turn}"
            return AdapterResult(text=text, duration=0.0, ok=True)

    out = asyncio.run(make_runner(struct, tmp_path, factory=Ordered).run())
    second = order[order.index("check") + 1:]
    assert out["status"] == "completed" and second.index("leader") < second.index("a")


def test_body_batches_never_reorder_a_body_without_groups():
    body = ["e", "w", "n", "c", "J"]
    assert graph_util.body_batches(body, {"n": {"c"}, "c": {"w"}}, None) == [[n] for n in body]


def test_a_gate_rejection_in_a_retry_round_refreshes_the_sibling(tmp_path):
    """b 의 거절이 상류를 되돌리면 a 도 새 인계로 간다 — 첫 회차의 그룹과 같은 규칙이다(`_settle_gates`)."""
    verdict_schema = {"verdict": "pass|fail"}
    struct = team([node("plan"), node("review", output_contract="structured_json", output_schema=verdict_schema), node("a"), node("b"),
                    node("final", output_contract="structured_json", output_schema=verdict_schema)],
                   [edge("plan", "review"), edge("review", "a", approval=True), edge("review", "b", approval=True),
                    edge("a", "final"), edge("b", "final"),
                    edge("review", "plan", condition="output.verdict == 'fail'", max_iterations=3),
                    edge("final", "plan", condition="output.verdict == 'fail'", max_iterations=2)],
                   "final", policy={"max_parallel": 2}, groups=[{"id": "g", "nodes": ["a", "b"]}])
    prompts: dict[str, list[str]] = {}

    class Scripted(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            prompts.setdefault(nid, []).append(prompt)
            turn = len(prompts[nid])
            if nid == "review":
                return AdapterResult(text=json.dumps({"verdict": "pass", "note": f"review v{turn}"}), duration=0.0, ok=True)
            if nid == "final":
                return AdapterResult(text=json.dumps({"verdict": "fail" if turn == 1 else "pass"}), duration=0.0, ok=True)
            return AdapterResult(text=f"{nid} out {turn}", duration=0.0, ok=True)

    async def answer(runner, nid, seen, ok, comment=""):
        for _ in range(800):
            asks = [e for e in events_of(runner) if e["event"] == "approval_required" and e.get("node") == nid]
            if len(asks) >= seen and (runner.node_states.get(nid) or {}).get("state") == "waiting":
                runner.resolve_human(nid, ok, comment)
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"{nid} was not asked {seen} times")

    async def go():
        runner = make_runner(struct, tmp_path, factory=Scripted, human_policy="wait")
        task = asyncio.create_task(runner.run())
        for nid, seen, ok in (("a", 1, True), ("b", 1, True), ("a", 2, True), ("b", 2, False), ("b", 3, True), ("a", 3, True)):
            await answer(runner, nid, seen, ok, "" if ok else "the review note is wrong")
        return await asyncio.wait_for(task, 20)

    out = asyncio.run(go())
    assert out["status"] == "completed"
    assert "review v3" in prompts["a"][-1] and "review v3" in prompts["b"][-1]

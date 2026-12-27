"""다중 팬아웃이 같은 워커 템플릿을 스폰할 때 결과 보존·합류·재개 계약(RUN-1).

기존 스키마·프런트 편집기(`graphEdit.spawnLeaders`)·분기 스킵 계약(`test_branching.py`)은
둘 이상의 스폰 엣지가 같은 워커 템플릿을 겨냥하는 그래프를 허용한다.
이 시험은 두 팬아웃이 실제로 모두 발화할 때:
  - 팬아웃마다 고유 실행 단위(`tmpl#<tag>#<i>`)로 기록되어 출력·상태·작업 공간이 덮어쓰이지 않고,
  - 하류 합류(일반·결정론·익명 집계 노드)는 모든 스폰 엣지가 정착한 뒤 전 팬아웃 결과를 함께 받으며,
  - 리더별 집계 루프는 자기 팬아웃 결과만 통합하고,
  - 부분 실패 뒤 재개 및 연쇄 재개(run1 → run2 → run3)에서도 완료된 팬아웃이 유실·재호출 없이 보존됨을 잠근다.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from _m2_helpers import edge, make_runner, node, run, team
from _paths import REPO_ROOT

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

REGISTRY = REPO_ROOT / "registry"
LEAD_SCHEMA = {"subtasks": "list", "final_answer": "str"}
WORKER_SCHEMA = {"result": "str"}


def _j(nid: str, schema: dict[str, str], **extra) -> dict:
    return node(nid, output_contract="structured_json", output_schema=dict(schema), **extra)


class _FanoutAdapter(MockAdapter):
    """리더는 지정된 하위작업 목록을 내고, 워커는 할당된 하위작업을 결과에 그대로 담아 돌려준다."""

    def __init__(self, entry, *, leader_plans: dict[str, list[dict]], fail_once: set[str] | None = None,
                 fail_nodes: set[str] | None = None):
        super().__init__(entry, fail_nodes=fail_nodes)
        self._plans = {k: list(v) for k, v in leader_plans.items()}
        self._fail_once = set(fail_once or ())
        self._fail_always = set(fail_nodes or ())
        self.calls: list[str] = []
        self.prompts: dict[str, list[str]] = {}

    def calls_for(self, target: str) -> list[str]:
        if target.endswith("#"):
            return [c for c in self.calls if c.startswith(target)]
        return [c for c in self.calls if c == target]

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        self.calls.append(nid)
        self.prompts.setdefault(nid, []).append(prompt)
        if nid in self._fail_once:
            self._fail_once.discard(nid)
            return AdapterResult(text="", duration=0.0, ok=False, error=f"forced failure on {nid}")
        if nid in self._fail_always:
            return AdapterResult(text="", duration=0.0, ok=False, error=f"forced failure on {nid}")
        if nid in self._plans:
            plan = self._plans[nid].pop(0) if len(self._plans[nid]) > 1 else self._plans[nid][0]
            return AdapterResult(text=json.dumps(plan, ensure_ascii=False), duration=0.0, ok=True)
        if "#" in nid:
            marker = "[리더가 할당한 하위작업]\n"
            item = prompt.split(marker, 1)[1].splitlines()[0] if marker in prompt else nid
            return AdapterResult(
                text=json.dumps({"result": f"{nid}:{json.loads(item)}"}, ensure_ascii=False),
                duration=0.0, ok=True,
            )
        return await super().call(prompt, node_spec, ws, **kw)


def _two_leader_team(*, synth_before_second_leader: bool = False) -> dict:
    lead_a = _j("lead_a", LEAD_SCHEMA)
    lead_b = _j("lead_b", LEAD_SCHEMA)
    worker = _j("worker", WORKER_SCHEMA, is_template=True)
    synth = node("synth")
    nodes = [lead_a, worker, synth, lead_b] if synth_before_second_leader else [lead_a, lead_b, worker, synth]
    return team(
        nodes,
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 4}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 4}),
            edge("worker", "synth"),
        ],
        "synth",
    )


def test_two_leaders_spawning_the_same_template_preserve_all_records_and_join(tmp_path):
    # synth 를 lead_b 보다 앞에 선언해도, 두 팬아웃이 모두 끝난 뒤에야 synth 가 돈다.
    s = _two_leader_team(synth_before_second_leader=True)
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid, res.errors

    adapter_box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead_a": [{"subtasks": ["alpha-0", "alpha-1"], "final_answer": ""}],
            "lead_b": [{"subtasks": ["beta-0", "beta-1"], "final_answer": ""}],
        })
        adapter_box.append(a)
        return a

    out, r = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    worker_nodes = [e["node"] for e in out["node_executions"] if e["node"].startswith("worker#")]
    assert sorted(worker_nodes) == ["worker#lead_a#0", "worker#lead_a#1", "worker#lead_b#0", "worker#lead_b#1"]
    assert all(out["node_states"][nid]["state"] == "done" for nid in [*worker_nodes, "worker", "synth"])

    # synth 는 단 한 번, 네 워커가 모두 끝난 뒤에 돌아 네 결과를 전부 받는다.
    calls = adapter_box[0].calls
    assert calls.count("synth") == 1
    assert calls.index("synth") > max(calls.index(nid) for nid in worker_nodes)
    synth_prompt = adapter_box[0].prompts["synth"][0]
    for token in ("worker#lead_a#0:alpha-0", "worker#lead_a#1:alpha-1",
                  "worker#lead_b#0:beta-0", "worker#lead_b#1:beta-1"):
        assert token in synth_prompt, synth_prompt
    assert len(r.outputs["worker"].value) == 4


def test_one_leader_with_two_spawn_edges_to_same_template_preserves_both_fanouts(tmp_path):
    lead = _j("lead", {"tasks_a": "list", "tasks_b": "list", "final_answer": "str"})
    worker = _j("worker", WORKER_SCHEMA, is_template=True)
    s = team(
        [lead, worker, node("synth")],
        [
            edge("lead", "worker", spawn={"from_field": "tasks_a", "max_instances": 3}),
            edge("lead", "worker", spawn={"from_field": "tasks_b", "max_instances": 3}),
            edge("worker", "synth"),
        ],
        "synth",
    )
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid, res.errors

    adapter_box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead": [{"tasks_a": ["a0"], "tasks_b": ["b0", "b1"], "final_answer": ""}],
        })
        adapter_box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    worker_nodes = [e["node"] for e in out["node_executions"] if e["node"].startswith("worker#")]
    assert worker_nodes == ["worker#lead-tasks_a#0", "worker#lead-tasks_b#0", "worker#lead-tasks_b#1"]
    synth_prompt = adapter_box[0].prompts["synth"][0]
    assert "worker#lead-tasks_a#0:a0" in synth_prompt
    assert "worker#lead-tasks_b#0:b0" in synth_prompt
    assert "worker#lead-tasks_b#1:b1" in synth_prompt


def test_two_leaders_with_separate_aggregation_loops_and_downstream_join(tmp_path):
    s = team(
        [_j("lead_a", LEAD_SCHEMA), _j("lead_b", LEAD_SCHEMA),
         _j("worker", WORKER_SCHEMA, is_template=True), node("synth")],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("worker", "lead_a", max_iterations=1),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("worker", "lead_b", max_iterations=1),
            edge("worker", "synth"),
        ],
        "synth",
    )
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid, res.errors

    adapter_box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead_a": [
                {"subtasks": ["only-a"], "final_answer": ""},
                {"subtasks": [], "final_answer": "merged-a"},
            ],
            "lead_b": [
                {"subtasks": ["only-b"], "final_answer": ""},
                {"subtasks": [], "final_answer": "merged-b"},
            ],
        })
        adapter_box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    assert len(adapter_box[0].prompts["lead_a"]) == 2
    assert len(adapter_box[0].prompts["lead_b"]) == 2
    # 각 리더의 집계 호출은 자기 팬아웃 결과만 본다.
    assert "only-a" in adapter_box[0].prompts["lead_a"][1]
    assert "only-b" not in adapter_box[0].prompts["lead_a"][1]
    assert "only-b" in adapter_box[0].prompts["lead_b"][1]
    assert "only-a" not in adapter_box[0].prompts["lead_b"][1]
    # 하류 합류는 두 팬아웃 결과를 모두 본다.
    synth_prompt = adapter_box[0].prompts["synth"][0]
    assert "only-a" in synth_prompt and "only-b" in synth_prompt


def test_multi_fanout_template_feeds_function_and_blind_aggregate_nodes(tmp_path):
    criteria = [{"id": "accuracy", "weight": 1}]
    judge = node("judge", aggregate={"criteria": criteria})
    del judge["output_contract"]
    to_judge = edge("worker", "judge")
    to_judge["transfer"] = {**to_judge["transfer"], "visibility": {"source_identity": False}}
    collector = {"id": "collector", "kind": "function", "function": {"name": "collect", "field": "items"}}
    worker_node = _j("worker", {"items": "list", "result": "str"}, is_template=True)
    s = team(
        [_j("lead_a", LEAD_SCHEMA), _j("lead_b", LEAD_SCHEMA),
         worker_node, collector, judge, node("report")],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("worker", "collector"),
            to_judge,
            edge("collector", "report"),
            edge("judge", "report"),
        ],
        "report",
    )

    class _JudgeAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid.startswith("worker#"):
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                marker = "[리더가 할당한 하위작업]\n"
                item = prompt.split(marker, 1)[1].splitlines()[0] if marker in prompt else nid
                tag = f"{nid}:{json.loads(item)}"
                return AdapterResult(
                    text=json.dumps({"items": [tag], "result": tag}, ensure_ascii=False),
                    duration=0.0, ok=True,
                )
            if nid == "judge":
                self.calls.append("judge")
                self.prompts.setdefault("judge", []).append(prompt)
                payload = {
                    "scores": [
                        {"candidate": label, "scores": {"accuracy": 8 - i}, "why": "ok", "duplicate_of": ""}
                        for i, label in enumerate(("A", "B", "C", "D"))
                    ],
                    "decision": "advance",
                    "summary": "all four scored",
                    "feedback": "",
                }
                return AdapterResult(text=json.dumps(payload), duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    adapter_box: list[_JudgeAdapter] = []

    def factory(entry):
        a = _JudgeAdapter(entry, leader_plans={
            "lead_a": [{"subtasks": ["a0", "a1"], "final_answer": ""}],
            "lead_b": [{"subtasks": ["b0", "b1"], "final_answer": ""}],
        })
        adapter_box.append(a)
        return a

    out, r = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    assert r.outputs["collector"].value["items"] == [
        "worker#lead_a#0:a0", "worker#lead_a#1:a1", "worker#lead_b#0:b0", "worker#lead_b#1:b1",
    ]
    judge_rec = next(e for e in out["node_executions"] if e["node"] == "judge")
    assert [row["candidate"] for row in judge_rec["output_parsed"]["ranking"]] == [
        "worker#lead_a#0", "worker#lead_a#1", "worker#lead_b#0", "worker#lead_b#1",
    ]


def test_multi_fanout_partial_resume_and_chained_resume_preserve_completed_fanout(tmp_path):
    s = _two_leader_team()
    plans = {
        "lead_a": [{"subtasks": ["a0", "a1"], "final_answer": ""}],
        "lead_b": [{"subtasks": ["b0", "b1"], "final_answer": ""}],
    }
    # 1차 실행: lead_a 팬아웃은 완주, lead_b 두 번째 워커 실패
    out1, _ = run(
        s, tmp_path,
        factory=lambda e: _FanoutAdapter(e, leader_plans=plans, fail_nodes={"worker#lead_b#1"}),
    )
    assert out1["status"] == "failed"

    # 2차 재개: lead_a 와 그 워커는 호출 없이 복원, lead_b 팬아웃만 재실행, synth 는 실패
    a2_box: list[_FanoutAdapter] = []

    def factory2(entry):
        a = _FanoutAdapter(entry, leader_plans=plans, fail_nodes={"synth"})
        a2_box.append(a)
        return a

    out2, _ = run(s, tmp_path, resume_from=out1, factory=factory2)
    assert out2["status"] == "failed"
    assert "lead_a" not in a2_box[0].calls
    assert not any(c.startswith("worker#lead_a#") for c in a2_box[0].calls)
    assert "lead_b" in a2_box[0].calls
    assert {"worker#lead_b#0", "worker#lead_b#1"} <= set(a2_box[0].calls)
    assert "worker#lead_a#0:a0" in a2_box[0].prompts["synth"][0]
    assert "worker#lead_b#1:b1" in a2_box[0].prompts["synth"][0]

    # 3차 연쇄 재개(run1 → run2 → run3): 두 팬아웃과 네 워커 모두 호출 없이 복원되고 synth 만 실행
    a3_box: list[_FanoutAdapter] = []

    def factory3(entry):
        a = _FanoutAdapter(entry, leader_plans=plans)
        a3_box.append(a)
        return a

    out3, _ = run(s, tmp_path, resume_from=out2, factory=factory3)
    assert out3["status"] == "completed"
    assert a3_box[0].calls == ["synth"]
    synth_prompt3 = a3_box[0].prompts["synth"][0]
    for token in ("worker#lead_a#0:a0", "worker#lead_a#1:a1",
                  "worker#lead_b#0:b0", "worker#lead_b#1:b1"):
        assert token in synth_prompt3, synth_prompt3


def test_multi_fanout_live_leader_before_pruned_leader_still_unblocks_downstream(tmp_path):
    s = team(
        [
            _j("lead_a", LEAD_SCHEMA),
            _j("router", {"route": "a|b", "reason": "str"}),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("router", "lead_b", condition="output.route == 'b'"),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "synth"),
        ],
        "synth",
    )
    adapter_box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead_a": [{"subtasks": ["live-0", "live-1"], "final_answer": ""}],
            "router": [{"route": "a", "reason": "skip b"}],
        })
        adapter_box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    assert out["skipped_nodes"] == ["lead_b"]
    assert out["node_states"]["worker"]["state"] == "done"
    assert "worker#lead_a#0:live-0" in adapter_box[0].prompts["synth"][0]
    assert "worker#lead_a#1:live-1" in adapter_box[0].prompts["synth"][0]


def test_multi_fanout_rework_loop_on_one_leader_preserves_other_leaders_results(tmp_path):
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            _j("verifier", verdict_schema),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("worker", "verifier"),
            edge("verifier", "lead_b", condition="output.verdict != 'pass'", max_iterations=1),
        ],
        "verifier",
    )
    adapter_box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead_a": [{"subtasks": ["from-a"], "final_answer": ""}],
            "lead_b": [
                {"subtasks": ["b-v1", "b-extra"], "final_answer": ""},
                {"subtasks": ["b-v2"], "final_answer": ""},
            ],
            "verifier": [
                {"verdict": "fail", "feedback": "redo b"},
                {"verdict": "pass", "feedback": "good"},
            ],
        })
        adapter_box.append(a)
        return a

    out, r = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    # 재작업 2회차에서 lead_b 결과는 갱신되고(b-extra 제거), lead_a 결과는 보존된다.
    v2_prompt = adapter_box[0].prompts["verifier"][1]
    assert "worker#lead_a#0:from-a" in v2_prompt
    assert "worker#lead_b#0:b-v2" in v2_prompt
    assert "b-extra" not in v2_prompt
    assert len(r.outputs["worker"].value) == 2


def test_parallel_group_member_branch_skip_still_settles_shared_template_and_long_tags_stay_distinct(tmp_path):
    """병렬 그룹 안 한 리더가 상류 분기 전파로 개별 branch-skip 돼도 다른 리더가 템플릿을 확정하고 긴 태그가 충돌하지 않는다."""
    router_schema = {"route": "a|b", "reason": "str"}
    lead_a_id = "very_long_architecture_planner_alpha"
    lead_b_id = "very_long_architecture_planner_beta"
    s = team(
        [
            _j("router", router_schema),
            node("gate_a"),
            node("gate_b"),
            _j(lead_a_id, LEAD_SCHEMA),
            _j(lead_b_id, LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("router", "gate_a", condition="output.route == 'a'"),
            edge("router", "gate_b", condition="output.route == 'b'"),
            edge("gate_a", lead_a_id),
            edge("gate_b", lead_b_id),
            edge(lead_a_id, "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge(lead_b_id, "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("worker", "synth"),
        ],
        "synth",
        groups=[{"id": "planners", "nodes": [lead_a_id, lead_b_id], "rounds": 1}],
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    adapter_box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "router": [{"route": "a", "reason": "only alpha"}],
            lead_a_id: [{"subtasks": ["alpha-0", "alpha-1"], "final_answer": ""}],
        })
        adapter_box.append(a)
        return a

    out, runner = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    assert set(out["skipped_nodes"]) == {"gate_b", lead_b_id}
    assert out["node_states"]["worker"]["state"] == "done"
    worker_ids = [e["node"] for e in out["node_executions"] if e["node"].startswith("worker#")]
    assert len(worker_ids) == 2
    assert all(len(wid) <= 48 for wid in worker_ids)
    tags = list(runner._spawn_tags.values())
    assert len(tags) == 2 and tags[0] != tags[1]
    assert all(len(f"worker#{t}#0") <= 48 for t in tags)
    assert "alpha-0" in adapter_box[0].prompts["synth"][0]
    assert "alpha-1" in adapter_box[0].prompts["synth"][0]


def test_rework_cancel_after_leader_before_workers_does_not_restore_stale_workers(tmp_path):
    """재작업에서 새 리더 계획(b-v2)만 저장되고 워커 시작 전에 취소되면 재개는 옛 워커(b-v1)를 복원하지 않고 재실행한다."""
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            _j("verifier", verdict_schema),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 3}),
            edge("worker", "verifier"),
            edge("verifier", "lead_b", condition="output.verdict != 'pass'", max_iterations=2),
        ],
        "verifier",
    )

    async def run_and_cancel():
        task_ref: list[asyncio.Task] = []
        cancelled_once = False

        async def cb(event_type, data):
            nonlocal cancelled_once
            if (event_type == "spawn" and data.get("source") == "lead_b"
                    and runner._node_iter.get("lead_b", 0) >= 2 and not cancelled_once):
                cancelled_once = True
                task_ref[0].cancel()
                await asyncio.sleep(0)

        def factory(entry):
            return _FanoutAdapter(entry, leader_plans={
                "lead_a": [{"subtasks": ["from-a"], "final_answer": ""}],
                "lead_b": [
                    {"subtasks": ["b-v1"], "final_answer": ""},
                    {"subtasks": ["b-v2"], "final_answer": ""},
                ],
                "verifier": [
                    {"verdict": "fail", "feedback": "redo b"},
                    {"verdict": "pass", "feedback": "ok"},
                ],
            })

        runner = make_runner(s, tmp_path / "run1", factory=factory, event_cb=cb)
        t = asyncio.create_task(runner.run())
        task_ref.append(t)
        with pytest.raises(asyncio.CancelledError):
            await t
        return json.loads((runner.run_dir / "run.json").read_text(encoding="utf-8"))

    out1 = asyncio.run(run_and_cancel())
    assert out1["status"] == "stopped" and out1["outcome"]["interrupted"] is True
    # 재개: lead_a 와 worker#lead_a#0 는 보존되고, lead_b · worker#lead_b#0 · verifier 는 새로 실행된다.
    box2: list[_FanoutAdapter] = []

    def factory2(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead_b": [{"subtasks": ["b-v2-resumed"], "final_answer": ""}],
            "verifier": [{"verdict": "pass", "feedback": "fresh verified"}],
        })
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run2", factory=factory2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls_for("lead_a") == []
    assert box2[0].calls_for("worker#lead_a#0") == []
    assert box2[0].calls_for("lead_b") == ["lead_b"]
    assert box2[0].calls_for("worker#lead_b#0") == ["worker#lead_b#0"]
    assert box2[0].calls_for("verifier") == ["verifier"]
    v_prompt = box2[0].prompts["verifier"][0]
    assert "worker#lead_a#0:from-a" in v_prompt
    assert "worker#lead_b#0:b-v2-resumed" in v_prompt
    assert "b-v1" not in v_prompt


def test_cancel_at_aggregation_loop_event_reruns_aggregation_on_resume(tmp_path):
    """집계 루프의 `loop` 이벤트에서 취소돼 집계 호출이 시작도 못 했으면 재개는 워커는 건너뛰고 집계를 실행한다."""
    s = team(
        [
            _j("lead", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
        ],
        [
            edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "lead", max_iterations=1),
        ],
        "lead",
    )

    async def run_and_cancel():
        task_ref: list[asyncio.Task] = []
        fired = False

        async def cb(event_type, data):
            nonlocal fired
            if event_type == "loop" and data.get("kind") == "aggregation" and not fired:
                fired = True
                task_ref[0].cancel()
                await asyncio.sleep(0)

        def factory(entry):
            return _FanoutAdapter(entry, leader_plans={
                "lead": [
                    {"subtasks": ["task-0", "task-1"], "final_answer": ""},
                    {"subtasks": [], "final_answer": "SHOULD_NOT_RUN_YET"},
                ],
            })

        runner = make_runner(s, tmp_path / "run1", factory=factory, event_cb=cb)
        t = asyncio.create_task(runner.run())
        task_ref.append(t)
        with pytest.raises(asyncio.CancelledError):
            await t
        return json.loads((runner.run_dir / "run.json").read_text(encoding="utf-8"))

    out1 = asyncio.run(run_and_cancel())
    assert out1["status"] == "stopped"
    assert out1["loop_counts"].get("worker->lead", 0) == 0

    box2: list[_FanoutAdapter] = []

    def factory2(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead": [{"subtasks": [], "final_answer": "MERGED_ON_RESUME"}],
        })
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run2", factory=factory2, resume_from=out1)
    assert out2["status"] == "completed"
    # 워커는 재호출하지 않고 집계 호출(lead)만 실행돼 진짜 최종 답을 만든다.
    assert box2[0].calls_for("worker#") == []
    assert box2[0].calls_for("lead") == ["lead"]
    assert "MERGED_ON_RESUME" in out2["final_output"]
    assert out2["loop_counts"].get("worker->lead") == 1


def test_dispatch_external_spawn_into_region_rejected_by_validator_and_waited_at_runtime(tmp_path):
    """dispatch 영역 안 템플릿을 영역 밖 비상류 리더가 스폰하면 검증기가 거절하고, 런타임에서도 바깥 리더를 기다린다."""
    mgr_schema = {"next": "a|done", "reason": "str"}

    def _graph(*, connect_b_to_manager: bool) -> dict:
        edges = [
            edge("manager", "lead_a", condition="output.next == 'a'"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "judge"),
            edge("judge", "manager", max_iterations=1),
        ]
        if connect_b_to_manager:
            edges.insert(0, edge("lead_b", "manager"))
        return team(
            [
                _j("manager", mgr_schema, dispatch=True),
                _j("lead_a", LEAD_SCHEMA),
                _j("lead_b", LEAD_SCHEMA),
                _j("worker", WORKER_SCHEMA, is_template=True),
                node("judge"),
            ],
            edges,
            "manager",
        )

    bad = _graph(connect_b_to_manager=False)
    v_bad = validate_structure(bad, registry_dir=REGISTRY)
    assert any("lead_b->worker" in err and "manager" in err for err in v_bad.errors), v_bad.errors

    good = _graph(connect_b_to_manager=True)
    assert validate_structure(good, registry_dir=REGISTRY).errors == []

    for idx, graph in enumerate((good, bad)):
        box: list[_FanoutAdapter] = []

        def factory(entry, *, _box=box):
            a = _FanoutAdapter(entry, leader_plans={
                "manager": [
                    {"next": "a", "reason": "run a"},
                    {"next": "done", "reason": "all merged"},
                ],
                "lead_a": [{"subtasks": ["a-work"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["b-work"], "final_answer": ""}],
            })
            _box.append(a)
            return a

        out, _ = run(graph, tmp_path / f"case_{idx}", factory=factory)
        assert out["status"] == "completed"
        judge_prompt = box[0].prompts["judge"][0]
        assert "worker#lead_a#0:a-work" in judge_prompt
        assert "worker#lead_b#0:b-work" in judge_prompt


def test_common_upstream_aggregation_loop_waits_for_all_fanouts_and_runs_once(tmp_path):
    """공통 상류로 돌아가는 집계 루프(`manager -> {lead_a, lead_b} -> worker`, `worker -> manager`)는 모든 팬아웃 정착 후 한 번만 돈다."""
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "manager", max_iterations=2),
        ],
        "manager",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead_a": [{"subtasks": ["a0"], "final_answer": ""}],
            "lead_b": [{"subtasks": ["b0", "b1"], "final_answer": ""}],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    # manager 는 초기 1회 + 모든 팬아웃 정착 후 통합 1회 = 정확히 2회 호출된다.
    assert len(box[0].calls_for("manager")) == 2
    assert out["loop_counts"].get("worker->manager") == 1
    agg_prompt = box[0].prompts["manager"][1]
    assert "worker#lead_a#0:a0" in agg_prompt
    assert "worker#lead_b#0:b0" in agg_prompt
    assert "worker#lead_b#1:b1" in agg_prompt


def test_long_template_id_instances_get_distinct_git_worktrees(tmp_path):
    """템플릿 ID가 47자여도 `add_worktree` 가 전체 인스턴스 ID 해시로 서로 다른 worktree 를 배정한다."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

    long_tmpl = "w" * 47
    s = team(
        [
            _j("alpha", LEAD_SCHEMA),
            _j("beta", LEAD_SCHEMA),
            _j(long_tmpl, WORKER_SCHEMA, is_template=True, workspace={"mode": "worktree"}),
            node("synth"),
        ],
        [
            edge("alpha", long_tmpl, spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("beta", long_tmpl, spawn={"from_field": "subtasks", "max_instances": 2}),
            edge(long_tmpl, "synth"),
        ],
        "synth",
        policy={"workspace": "optional", "max_parallel": 4},
    )
    cwds: dict[str, str] = {}

    class TrackWorktree(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"].startswith(f"{long_tmpl}#"):
                cwds[node_spec["id"]] = str(ws)
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        return TrackWorktree(entry, leader_plans={
            "alpha": [{"subtasks": ["a0", "a1"], "final_answer": ""}],
            "beta": [{"subtasks": ["b0", "b1"], "final_answer": ""}],
        })

    out, _ = run(s, tmp_path / "runs", factory=factory, workspace=repo)
    assert out["status"] == "completed"
    assert not out["worktree_errors"]
    assert len(cwds) == 4
    assert len(set(cwds.values())) == 4
    assert all(Path(p) != repo for p in cwds.values())


def test_completed_empty_fanout_restored_on_resume_without_recalling_leader(tmp_path):
    """완료된 0개 팬아웃(빈 목록)은 재개 시 리더를 다시 부르지 않고 그대로 복원된다."""
    s = team(
        [
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "synth"),
        ],
        "synth",
    )

    def factory1(entry):
        return _FanoutAdapter(
            entry,
            leader_plans={
                "lead_a": [{"subtasks": ["a0"], "final_answer": ""}],
                "lead_b": [{"subtasks": [], "final_answer": "none needed"}],
            },
            fail_nodes={"synth"},
        )

    out1, _ = run(s, tmp_path / "run1", factory=factory1)
    assert out1["status"] == "failed"

    box2: list[_FanoutAdapter] = []

    def factory2(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                "lead_b": [{"subtasks": ["UNEXPECTED_NEW_TASK"], "final_answer": ""}],
            },
        )
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run2", factory=factory2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls_for("lead_a") == []
    assert box2[0].calls_for("lead_b") == []
    assert box2[0].calls_for("worker#") == []
    assert box2[0].calls_for("synth") == ["synth"]
    assert "worker#lead_a#0:a0" in box2[0].prompts["synth"][0]
    assert "UNEXPECTED_NEW_TASK" not in box2[0].prompts["synth"][0]


def test_release_sessions_cannot_close_other_leaders_worker_by_exact_id(tmp_path):
    """한 리더가 `release` 에 다른 리더의 워커 인스턴스 ID를 정확히 적더라도 남의 세션은 닫히지 않는다."""
    from backend.executor.team_runner import ParsedOutput

    s = team(
        [
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "synth"),
        ],
        "synth",
    )
    runner = make_runner(s, tmp_path)

    class FakeTerminal:
        held = False
        feedback = None

    class FakePtySession:
        def __init__(self):
            self.capabilities = {"pty": True}
            self.turn_lock = asyncio.Lock()
            self.session = FakeTerminal()
            self.closed = False

        def close(self):
            self.closed = True

    sess_a = FakePtySession()
    sess_b = FakePtySession()
    runner._sessions["node:worker#lead_a#0:m"] = sess_a
    runner._sessions["node:worker#lead_b#0:m"] = sess_b
    runner.node_states["worker#lead_a#0"] = {"state": "done", "reason": None}
    runner.node_states["worker#lead_b#0"] = {"state": "done", "reason": None}
    runner.outputs["lead_b"] = ParsedOutput(
        "structured_json",
        {"subtasks": [], "final_answer": "", "release": ["worker#lead_a#0", "worker#lead_b#0"]},
        ok=True,
        text="{}",
    )
    runner._release_sessions("lead_b")
    assert sess_b.closed is True
    assert sess_a.closed is False


def test_mixed_template_spawn_edges_preserve_declared_order_and_updated_leader_output(tmp_path):
    """서로 다른 템플릿으로 나가는 스폰 엣지는 선언 순서를 지키며, 앞 템플릿 집계가 갱신한 리더 출력을 뒤 템플릿이 읽는다."""
    multi_lead_schema = {"first_tasks": "list", "second_tasks": "list", "final_answer": "str"}
    s = team(
        [
            _j("lead", multi_lead_schema),
            _j("tmpl_a", WORKER_SCHEMA, is_template=True),
            _j("tmpl_b", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("lead", "tmpl_a", spawn={"from_field": "first_tasks", "max_instances": 2}),
            edge("tmpl_a", "lead", max_iterations=1),
            edge("lead", "tmpl_b", spawn={"from_field": "second_tasks", "max_instances": 2}),
            edge("tmpl_a", "synth"),
            edge("tmpl_b", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead": [
                {"first_tasks": ["phase1"], "second_tasks": [], "final_answer": ""},
                {"first_tasks": [], "second_tasks": ["phase2-from-agg"], "final_answer": "ready"},
            ],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    exec_nodes = [e["node"] for e in out["node_executions"]]
    assert exec_nodes == ["lead", "tmpl_a#0", "lead", "tmpl_b#0", "synth"]
    assert "tmpl_b#0:phase2-from-agg" in box[0].prompts["synth"][0]


def test_empty_rework_plan_cancelled_at_spawn_does_not_restore_old_workers(tmp_path):
    """집계까지 마친 뒤 재작업에서 빈 계획(`subtasks: []`)을 저장하고 `spawn` 에서 취소하면 재개는 이전 워커(OLD)를 복원하지 않는다."""
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            _j("lead", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            _j("verifier", verdict_schema),
        ],
        [
            edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "lead", max_iterations=1),
            edge("lead", "verifier"),
            edge("verifier", "lead", condition="output.verdict != 'pass'", max_iterations=2),
        ],
        "verifier",
    )

    async def run_and_cancel():
        task_ref: list[asyncio.Task] = []
        fired = False

        async def cb(event_type, data):
            nonlocal fired
            if event_type == "spawn" and data.get("instances") == 0 and not fired:
                fired = True
                task_ref[0].cancel()
                await asyncio.sleep(0)

        def factory(entry):
            return _FanoutAdapter(entry, leader_plans={
                "lead": [
                    {"subtasks": ["OLD"], "final_answer": ""},
                    {"subtasks": [], "final_answer": "MERGED_OLD"},
                    {"subtasks": [], "final_answer": "EMPTY_REPLAN"},
                ],
                "verifier": [{"verdict": "fail", "feedback": "redo"}],
            })

        runner = make_runner(s, tmp_path / "run1", factory=factory, event_cb=cb)
        t = asyncio.create_task(runner.run())
        task_ref.append(t)
        with pytest.raises(asyncio.CancelledError):
            await t
        return json.loads((runner.run_dir / "run.json").read_text(encoding="utf-8"))

    out1 = asyncio.run(run_and_cancel())
    assert out1["status"] == "stopped" and out1["outcome"]["interrupted"] is True
    box2: list[_FanoutAdapter] = []

    def factory2(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead": [{"subtasks": [], "final_answer": "FRESH_EMPTY_PLAN"}],
            "verifier": [{"verdict": "pass", "feedback": "ok"}],
        })
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run2", factory=factory2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls_for("lead") == ["lead"]
    assert box2[0].calls_for("worker#") == []
    assert "FRESH_EMPTY_PLAN" in box2[0].prompts["verifier"][0]
    assert "OLD" not in box2[0].prompts["verifier"][0]


def test_cancel_in_aggregation_node_end_ok_does_not_duplicate_aggregation_on_resume(tmp_path):
    """집계 호출이 성공하고 `node_end(ok)` 콜백에서 취소되면 완료 횟수가 보존돼 재개 시 집계가 중복 실행되지 않는다."""
    s = team(
        [
            _j("lead", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("join"),
        ],
        [
            edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "lead", max_iterations=1),
            edge("lead", "join"),
        ],
        "join",
    )

    async def run_and_cancel():
        task_ref: list[asyncio.Task] = []
        fired = False

        async def cb(event_type, data):
            nonlocal fired
            if (event_type == "node_end" and data.get("node") == "lead"
                    and data.get("status") == "ok" and data.get("iteration", 0) >= 2 and not fired):
                fired = True
                task_ref[0].cancel()
                await asyncio.sleep(0)

        def factory(entry):
            return _FanoutAdapter(entry, leader_plans={
                "lead": [
                    {"subtasks": ["t0"], "final_answer": ""},
                    {"subtasks": [], "final_answer": "MERGED1"},
                ],
            })

        runner = make_runner(s, tmp_path / "run1", factory=factory, event_cb=cb)
        t = asyncio.create_task(runner.run())
        task_ref.append(t)
        with pytest.raises(asyncio.CancelledError):
            await t
        return json.loads((runner.run_dir / "run.json").read_text(encoding="utf-8"))

    out1 = asyncio.run(run_and_cancel())
    assert out1["status"] == "stopped"
    assert out1["loop_counts"].get("worker->lead") == 1
    box2: list[_FanoutAdapter] = []

    def factory2(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead": [{"subtasks": [], "final_answer": "DUPLICATE"}],
        })
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run2", factory=factory2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls_for("lead") == []
    assert box2[0].calls_for("worker#") == []
    assert box2[0].calls_for("join") == ["join"]
    assert "MERGED1" in box2[0].prompts["join"][0]
    assert "DUPLICATE" not in box2[0].prompts["join"][0]


def test_common_upstream_rework_waits_for_both_leaders_without_mixing_iterations(tmp_path):
    """공통 상류 집계 그래프에서 두 리더를 함께 재작업할 때 앞 리더 완료만으로 조기 집계(A2+B1)하지 않고 A2+B2로 한 번만 집계한다."""
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            _j("verifier", verdict_schema),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "manager", max_iterations=1),
            edge("manager", "verifier"),
            edge("worker", "verifier"),
            edge("verifier", "manager", condition="output.verdict != 'pass'", max_iterations=1),
        ],
        "verifier",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead_a": [
                {"subtasks": ["A1"], "final_answer": ""},
                {"subtasks": ["A2"], "final_answer": ""},
            ],
            "lead_b": [
                {"subtasks": ["B1"], "final_answer": ""},
                {"subtasks": ["B2"], "final_answer": ""},
            ],
            "verifier": [
                {"verdict": "fail", "feedback": "redo all"},
                {"verdict": "pass", "feedback": "ok"},
            ],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    # manager: [iter1 계획, iter1 집계(A1+B1), iter2 계획, iter2 집계(A2+B2)] — 총 4회, 혼합 집계(A2+B1) 없음
    mgr_prompts = box[0].prompts["manager"]
    assert len(mgr_prompts) == 4
    assert "A1" in mgr_prompts[1] and "B1" in mgr_prompts[1]
    assert "A2" in mgr_prompts[3] and "B2" in mgr_prompts[3]
    assert "B1" not in mgr_prompts[3]


def test_common_upstream_consumer_declared_early_waits_for_aggregation(tmp_path):
    """공통 상류 노드의 바깥 소비자(`manager -> early -> join`)가 리더보다 먼저 선언돼도 집계 완료 후 `MERGED_ALL` 을 읽는다."""
    s = team(
        [
            node("manager"),
            node("early"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("join"),
        ],
        [
            edge("manager", "early"),
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "manager", max_iterations=1),
            edge("early", "join"),
            edge("worker", "join"),
        ],
        "join",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    class MgrAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "manager":
                self.calls.append("manager")
                self.prompts.setdefault("manager", []).append(prompt)
                txt = "PLAN_ONLY" if len(self.prompts["manager"]) == 1 else "MERGED_ALL"
                return AdapterResult(text=txt, duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = MgrAdapter(entry, leader_plans={
            "lead_a": [{"subtasks": ["a0"], "final_answer": ""}],
            "lead_b": [{"subtasks": ["b0"], "final_answer": ""}],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    assert "MERGED_ALL" in box[0].prompts["early"][0]
    assert "PLAN_ONLY" not in box[0].prompts["early"][0]


def test_dispatch_direct_consumer_still_sees_completed_external_fanout(tmp_path):
    """dispatch 상류의 외부 리더(`lead_b`)가 공유 `worker` 를 펼친 뒤 감독자가 `lead_a` 를 건너뛰고 `judge` 를 직접 골라도 외부 결과를 본다."""
    mgr_schema = {"next": "judge|other|done", "reason": "str"}
    s = team(
        [
            _j("lead_b", LEAD_SCHEMA),
            _j("manager", mgr_schema, dispatch=True),
            _j("lead_a", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("judge"),
            node("other"),
        ],
        [
            edge("lead_b", "manager"),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("manager", "lead_a", condition="output.next == 'a'"),
            edge("manager", "judge", condition="output.next == 'judge'"),
            edge("manager", "other", condition="output.next == 'other'"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "judge"),
            edge("judge", "manager", max_iterations=2),
            edge("other", "manager", max_iterations=2),
        ],
        "manager",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "lead_b": [{"subtasks": ["ext-0"], "final_answer": ""}],
            "manager": [
                {"next": "other", "reason": "first run other without triggering judge"},
                {"next": "judge", "reason": "now run judge directly"},
                {"next": "done", "reason": "finished"},
            ],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    # 1라운드(other 선택)에서는 judge 가 우발적으로 돌지 않고, 2라운드(judge 선택)에서만 1회 돌며 외부 팬아웃을 읽는다.
    assert box[0].calls_for("other") == ["other"]
    assert box[0].calls_for("lead_a") == []
    assert box[0].calls_for("judge") == ["judge"]
    assert "worker#lead_b#0:ext-0" in box[0].prompts["judge"][0]


def test_tagged_worker_and_plain_node_with_same_sanitized_name_get_distinct_worktrees(tmp_path):
    """태그가 붙은 `worker#lead_a#0` 과 일반 노드 `worker_lead_a_0` 은 서로 다른 Git worktree 를 사용한다."""
    from backend.workspace import add_worktree

    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

    wt_tagged = add_worktree(repo, tmp_path / "run", "run1", "worker#lead_a#0")
    wt_plain = add_worktree(repo, tmp_path / "run", "run1", "worker_lead_a_0")
    assert wt_tagged != wt_plain
    assert wt_tagged.is_dir() and wt_plain.is_dir()


def test_aggregation_populated_followup_fanout_and_aba_spawn_order_and_resume(tmp_path):
    """`outer(first) → inner(middle, 집계) → outer(last)` 에서 `inner` 집계가 갱신한 목록을 뒤 스폰이 읽고, 재개에서도 복원된다."""
    schema = {"first": "list", "middle": "list", "last": "list", "final_answer": "str"}
    s = team(
        [
            _j("lead", schema),
            _j("outer", WORKER_SCHEMA, is_template=True),
            _j("inner", WORKER_SCHEMA, is_template=True),
            node("join"),
        ],
        [
            edge("lead", "outer", spawn={"from_field": "first", "max_instances": 2}),
            edge("lead", "inner", spawn={"from_field": "middle", "max_instances": 2}),
            edge("inner", "lead", max_iterations=1),
            edge("lead", "outer", spawn={"from_field": "last", "max_instances": 2}),
            edge("outer", "join"),
            edge("inner", "join"),
        ],
        "join",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box1: list[_FanoutAdapter] = []

    def factory1(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                "lead": [
                    {"first": ["F1"], "middle": ["M1"], "last": ["STALE"], "final_answer": ""},
                    {"first": [], "middle": [], "last": ["FRESH"], "final_answer": "after-inner"},
                ],
            },
            fail_nodes={"join"},
        )
        box1.append(a)
        return a

    out1, _ = run(s, tmp_path / "run1", factory=factory1)
    assert out1["status"] == "failed"
    assert "FRESH" in box1[0].prompts["join"][0]
    assert "STALE" not in box1[0].prompts["join"][0]

    box2: list[_FanoutAdapter] = []

    def factory2(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run2", factory=factory2, resume_from=out1)
    assert out2["status"] == "completed"
    # 재개 시 lead 와 두 템플릿 워커 모두 재호출 없이 복원되고 join 만 실행된다.
    assert box2[0].calls == ["join"]
    assert "F1" in box2[0].prompts["join"][0]
    assert "M1" in box2[0].prompts["join"][0]
    assert "FRESH" in box2[0].prompts["join"][0]


def test_chained_resume_after_aggregation_only_run_preserves_initial_plan(tmp_path):
    """run1 집계 직전 취소 → run2 집계 완료 후 join 실패 → run3 연쇄 재개에서 최초 계획과 워커·집계를 모두 재호출 없이 보존한다."""
    s = team(
        [
            _j("lead", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("join"),
        ],
        [
            edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "lead", max_iterations=1),
            edge("lead", "join"),
        ],
        "join",
    )
    runs_root = tmp_path / "runs"

    async def run1_cancel_before_agg():
        task_ref: list[asyncio.Task] = []
        fired = False

        async def cb(event_type, data):
            nonlocal fired
            if event_type == "loop" and data.get("kind") == "aggregation" and not fired:
                fired = True
                task_ref[0].cancel()
                await asyncio.sleep(0)

        def f1(entry):
            return _FanoutAdapter(entry, leader_plans={"lead": [{"subtasks": ["t0"], "final_answer": ""}]})

        r = make_runner(s, runs_root, factory=f1, event_cb=cb)
        t = asyncio.create_task(r.run())
        task_ref.append(t)
        with pytest.raises(asyncio.CancelledError):
            await t
        return json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))

    out1 = asyncio.run(run1_cancel_before_agg())
    assert out1["status"] == "stopped"

    # run2: 집계만 실행해 완료하고 join 에서 실패
    out2, _ = run(
        s, runs_root,
        factory=lambda e: _FanoutAdapter(
            e, leader_plans={"lead": [{"subtasks": [], "final_answer": "AGG_FROM_RUN2"}]}, fail_nodes={"join"},
        ),
        resume_from=out1,
    )
    assert out2["status"] == "failed"

    # run3: 연쇄 재개 시 lead·worker 재호출 없이 join 만 실행되며 AGG_FROM_RUN2 를 받는다.
    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box3.append(a)
        return a

    out3, _ = run(s, runs_root, factory=f3, resume_from=out2)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["join"]
    assert "AGG_FROM_RUN2" in box3[0].prompts["join"][0]


def test_completed_common_upstream_aggregation_preserves_leaders_and_workers_on_resume(tmp_path):
    """공통 상류 집계가 완료된 뒤 하류 검증 노드에서 실패하면 재개는 두 리더·워커·집계를 다시 부르지 않고 검증 노드만 실행한다."""
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("verifier"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "manager", max_iterations=1),
            edge("manager", "verifier"),
        ],
        "verifier",
    )

    class MgrAgg(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "manager":
                self.calls.append("manager")
                self.prompts.setdefault("manager", []).append(prompt)
                txt = "INIT_PLAN" if len(self.prompts["manager"]) == 1 else "MERGE1"
                return AdapterResult(text=txt, duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    out1, _ = run(
        s, tmp_path / "run1",
        factory=lambda e: MgrAgg(
            e,
            leader_plans={
                "lead_a": [{"subtasks": ["a0"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["b0"], "final_answer": ""}],
            },
            fail_nodes={"verifier"},
        ),
    )
    assert out1["status"] == "failed"

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run2", factory=f2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls == ["verifier"]
    assert "MERGE1" in box2[0].prompts["verifier"][0]


def test_dispatch_supervisor_release_cannot_close_external_leaders_worker(tmp_path):
    """dispatch 감독자가 `release` 에 영역 밖 상류 리더의 워커 인스턴스를 적어도 그 세션은 닫히지 않는다."""
    from backend.executor.team_runner import ParsedOutput

    mgr_schema = {"next": "a|done", "reason": "str"}
    s = team(
        [
            _j("lead_b", LEAD_SCHEMA),
            _j("manager", mgr_schema, dispatch=True),
            _j("lead_a", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("judge"),
        ],
        [
            edge("lead_b", "manager"),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("manager", "lead_a", condition="output.next == 'a'"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "judge"),
            edge("judge", "manager", max_iterations=1),
        ],
        "manager",
    )
    runner = make_runner(s, tmp_path)

    class FakeTerminal:
        held = False
        feedback = None

    class FakePtySession:
        def __init__(self):
            self.capabilities = {"pty": True}
            self.turn_lock = asyncio.Lock()
            self.session = FakeTerminal()
            self.closed = False

        def close(self):
            self.closed = True

    sess_a = FakePtySession()
    sess_b = FakePtySession()
    runner._sessions["node:worker#lead_a#0:m"] = sess_a
    runner._sessions["node:worker#lead_b#0:m"] = sess_b
    runner.node_states["worker#lead_a#0"] = {"state": "done", "reason": None}
    runner.node_states["worker#lead_b#0"] = {"state": "done", "reason": None}
    runner.outputs["manager"] = ParsedOutput(
        "structured_json",
        {"next": "done", "reason": "done", "release": ["worker#lead_a#0", "worker#lead_b#0"]},
        ok=True,
        text="{}",
    )
    runner._release_sessions("manager")
    assert sess_a.closed is True
    assert sess_b.closed is False


def test_blind_aggregation_edge_hides_spawn_leader_tags(tmp_path):
    """`source_identity: false` 가 지정된 집계 루프 프롬프트에는 `[worker#lead_a#0]` 같은 스폰 리더 식별자가 노출되지 않는다."""
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge(
                "worker", "manager", max_iterations=1,
                transfer={"mode": "relay", "payload": "full", "visibility": {"source_identity": False}},
            ),
        ],
        "manager",
    )
    box: list[_FanoutAdapter] = []

    class PlainWorkerAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"].startswith("worker#"):
                self.calls.append(node_spec["id"])
                return AdapterResult(text=json.dumps({"result": "neutral payload"}), duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = PlainWorkerAdapter(entry, leader_plans={
            "lead_a": [{"subtasks": ["a0"], "final_answer": ""}],
            "lead_b": [{"subtasks": ["b0"], "final_answer": ""}],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    agg_prompt = box[0].prompts["manager"][1]
    assert "익명 참여자 A" in agg_prompt and "익명 참여자 B" in agg_prompt
    assert "lead_a" not in agg_prompt and "lead_b" not in agg_prompt
    assert "worker#" not in agg_prompt


def test_dispatch_rework_and_parallel_retry_loops_do_not_mix_common_upstream_iterations(tmp_path):
    """감독자 2회차 연속 선택과 병렬 독립 재시도 루프 모두에서 공통 상류 집계가 이전 회차 워커와 섞여 조기 발화하지 않는다."""
    # Case 1: 감독자가 두 리더가 속한 공통 상류(coord)를 2회차 연속 선택 -> 집계는 [A1+B1, A2+B2] 두 번만 실행(A2+B1 없음)
    mgr_schema = {"next": "both|done", "reason": "str"}
    s_dispatch = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            node("coord"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("judge"),
        ],
        [
            edge("manager", "coord", condition="output.next == 'both'"),
            edge("coord", "lead_a"),
            edge("coord", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "coord", max_iterations=4),
            edge("worker", "judge"),
            edge("judge", "manager", max_iterations=2),
        ],
        "manager",
    )
    assert validate_structure(s_dispatch, registry_dir=REGISTRY).errors == []
    box_d: list[_FanoutAdapter] = []

    def f_dispatch(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "manager": [
                {"next": "both", "reason": "r1"},
                {"next": "both", "reason": "r2"},
                {"next": "done", "reason": "done"},
            ],
            "lead_a": [
                {"subtasks": ["A1"], "final_answer": ""},
                {"subtasks": ["A2"], "final_answer": ""},
            ],
            "lead_b": [
                {"subtasks": ["B1"], "final_answer": ""},
                {"subtasks": ["B2"], "final_answer": ""},
            ],
        })
        box_d.append(a)
        return a

    out_d, _ = run(s_dispatch, tmp_path / "dispatch", factory=f_dispatch)
    assert out_d["status"] == "completed"
    agg_prompts_d = [p for p in box_d[0].prompts["coord"] if "[하위작업 결과]" in p]
    assert len(agg_prompts_d) == 2
    assert "A1" in agg_prompts_d[0] and "B1" in agg_prompts_d[0]
    assert "A2" in agg_prompts_d[1] and "B2" in agg_prompts_d[1]
    assert "B1" not in agg_prompts_d[1]

    # Case 2: 병렬 독립 재시도 루프 두 개 — A2 워커가 지연돼도 B2 가 끝날 때 A1+B2 로 조기 집계하지 않는다.
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s_par = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("critic_a", verdict_schema),
            _j("critic_b", verdict_schema),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "critic_a"),
            edge("lead_b", "critic_b"),
            edge("critic_a", "lead_a", condition="output.verdict != 'pass'", max_iterations=1),
            edge("critic_b", "lead_b", condition="output.verdict != 'pass'", max_iterations=1),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "manager", max_iterations=4),
            edge("worker", "synth"),
        ],
        "synth",
        groups=[{"id": "critics", "nodes": ["critic_a", "critic_b"], "rounds": 1}],
    )
    assert validate_structure(s_par, registry_dir=REGISTRY).errors == []
    box_p: list[_FanoutAdapter] = []

    class SlowA2Adapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "worker#lead_a#0" and "A2" in prompt:
                await asyncio.sleep(0.08)
            return await super().call(prompt, node_spec, ws, **kw)

    def f_par(entry):
        a = SlowA2Adapter(entry, leader_plans={
            "lead_a": [
                {"subtasks": ["A1"], "final_answer": ""},
                {"subtasks": ["A2"], "final_answer": ""},
            ],
            "lead_b": [
                {"subtasks": ["B1"], "final_answer": ""},
                {"subtasks": ["B2"], "final_answer": ""},
            ],
            "critic_a": [
                {"verdict": "fail", "feedback": "redo a"},
                {"verdict": "pass", "feedback": "ok"},
            ],
            "critic_b": [
                {"verdict": "fail", "feedback": "redo b"},
                {"verdict": "pass", "feedback": "ok"},
            ],
        })
        box_p.append(a)
        return a

    out_p, _ = run(s_par, tmp_path / "parallel", factory=f_par)
    assert out_p["status"] == "completed"
    agg_prompts_p = [p for p in box_p[0].prompts["manager"] if "[하위작업 결과]" in p]
    assert len(agg_prompts_p) == 2
    assert "A1" in agg_prompts_p[0] and "B1" in agg_prompts_p[0]
    assert "A2" in agg_prompts_p[1] and "B2" in agg_prompts_p[1]
    assert "A1" not in agg_prompts_p[1] and "B1" not in agg_prompts_p[1]


def test_tagged_worker_and_plain_node_with_same_sanitized_name_keep_separate_artifacts(tmp_path):
    """일반 노드 `worker_lead_a_0` 이 존재해도 다중 팬아웃 태그가 충돌을 피해 두 노드의 산출물이 서로 덮어쓰이지 않는다."""
    s = team(
        [
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("worker_lead_a_0"),
            node("synth"),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "worker_lead_a_0"),
            edge("worker", "synth"),
            edge("worker_lead_a_0", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    class ArtifactWriter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid.startswith("worker#") or nid == "worker_lead_a_0":
                art_dir = Path(ws) / "artifacts"
                art_dir.mkdir(parents=True, exist_ok=True)
                (art_dir / "evidence.txt").write_text(f"from:{nid}", encoding="utf-8")
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        return ArtifactWriter(entry, leader_plans={
            "lead_a": [{"subtasks": ["a0"], "final_answer": ""}],
            "lead_b": [{"subtasks": ["b0"], "final_answer": ""}],
        })

    out, runner = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    evidence_paths = [Path(runner.run_dir) / a["path"] for a in out["artifacts"] if a["path"].endswith("evidence.txt")]
    assert len(evidence_paths) == 3
    assert len(set(evidence_paths)) == 3
    contents = {p.read_text(encoding="utf-8") for p in evidence_paths}
    assert "from:worker_lead_a_0" in contents
    assert any(c.startswith("from:worker#lead_a") for c in contents)
    assert any(c.startswith("from:worker#lead_b") for c in contents)


def test_outer_inner_outer_with_outer_aggregation_restores_without_recalling_inner(tmp_path):
    """`outer(first) → inner(middle) → outer(last)` 에서 `outer` 가 마지막에 집계해도 재개 시 `inner` 와 `outer` 를 모두 보존한다."""
    schema = {"first": "list", "middle": "list", "last": "list", "final_answer": "str"}
    s = team(
        [
            _j("lead", schema),
            _j("outer", WORKER_SCHEMA, is_template=True),
            _j("inner", WORKER_SCHEMA, is_template=True),
            node("join"),
        ],
        [
            edge("lead", "outer", spawn={"from_field": "first", "max_instances": 2}),
            edge("lead", "inner", spawn={"from_field": "middle", "max_instances": 2}),
            edge("lead", "outer", spawn={"from_field": "last", "max_instances": 2}),
            edge("outer", "lead", max_iterations=1),
            edge("outer", "join"),
            edge("inner", "join"),
        ],
        "join",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    out1, _ = run(
        s, tmp_path / "run1",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "lead": [
                    {"first": ["O1"], "middle": ["I1"], "last": ["O2"], "final_answer": ""},
                    {"first": [], "middle": [], "last": [], "final_answer": "OUTER_MERGED"},
                ],
            },
            fail_nodes={"join"},
        ),
    )
    assert out1["status"] == "failed"

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run2", factory=f2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls == ["join"]
    j_prompt = box2[0].prompts["join"][0]
    assert "O1" in j_prompt and "I1" in j_prompt and "O2" in j_prompt


def test_parallel_retry_loops_with_direct_and_upstream_aggregation_never_duplicate_upstream_agg(tmp_path):
    """리더별 집계와 공통 상류 집계를 함께 둔 병렬 재시도 루프에서 공통 상류 집계(`max_iterations=1`)가 중복 실행되지 않는다."""
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("critic_a", verdict_schema),
            _j("critic_b", verdict_schema),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "critic_a"),
            edge("lead_b", "critic_b"),
            edge("critic_a", "lead_a", condition="output.verdict != 'pass'", max_iterations=1),
            edge("critic_b", "lead_b", condition="output.verdict != 'pass'", max_iterations=1),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "lead_a", max_iterations=1),
            edge("worker", "lead_b", max_iterations=1),
            edge("worker", "manager", max_iterations=1),
            edge("worker", "synth"),
        ],
        "synth",
        groups=[{"id": "critics", "nodes": ["critic_a", "critic_b"], "rounds": 1}],
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    class SlowManagerAgg(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "manager" and "[하위작업 결과]" in prompt:
                await asyncio.sleep(0.06)
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = SlowManagerAgg(entry, leader_plans={
            "lead_a": [
                {"subtasks": ["A1"], "final_answer": ""},
                {"subtasks": [], "final_answer": "LA1"},
                {"subtasks": ["A2"], "final_answer": ""},
                {"subtasks": [], "final_answer": "LA2"},
            ],
            "lead_b": [
                {"subtasks": ["B1"], "final_answer": ""},
                {"subtasks": [], "final_answer": "LB1"},
                {"subtasks": ["B2"], "final_answer": ""},
                {"subtasks": [], "final_answer": "LB2"},
            ],
            "critic_a": [
                {"verdict": "fail", "feedback": "redo a"},
                {"verdict": "pass", "feedback": "ok"},
            ],
            "critic_b": [
                {"verdict": "fail", "feedback": "redo b"},
                {"verdict": "pass", "feedback": "ok"},
            ],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    agg_prompts = [p for p in box[0].prompts["manager"] if "[하위작업 결과]" in p]
    # 1회차 1회 + 2회차(A2+B2) 1회 = 정확히 2회 (동시 진입 중복 없음)
    assert len(agg_prompts) == 2
    assert "A2" in agg_prompts[1] and "B2" in agg_prompts[1]
    assert len(box[0].prompts["synth"]) == 1
    synth_prompt = box[0].prompts["synth"][0]
    assert "A2" in synth_prompt and "B2" in synth_prompt
    assert "A1" not in synth_prompt and "B1" not in synth_prompt


def test_dispatch_round_skipping_one_leader_still_aggregates_before_judge(tmp_path):
    """감독자 1회차에서 두 리더 중 하나만 실행돼도 건너뛴 리더의 스폰이 즉시 정착돼 판정 노드가 집계 결과를 읽는다."""
    mgr_schema = {"next": "go|done", "reason": "str"}
    coord_schema = {"branch": "a|b", "summary": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("coord", coord_schema),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("judge"),
        ],
        [
            edge("manager", "coord", condition="output.next == 'go'"),
            edge("coord", "lead_a", condition="output.branch == 'a'"),
            edge("coord", "lead_b", condition="output.branch == 'b'"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "coord", max_iterations=2),
            edge("coord", "judge"),
            edge("worker", "judge"),
            edge("judge", "manager", max_iterations=1),
        ],
        "manager",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "manager": [
                {"next": "go", "reason": "start"},
                {"next": "done", "reason": "finished"},
            ],
            "coord": [
                {"branch": "a", "summary": "COORD_PLAN"},
                {"branch": "a", "summary": "COORD_AGGREGATED"},
            ],
            "lead_a": [{"subtasks": ["only-a"], "final_answer": ""}],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    assert box[0].calls_for("lead_b") == []
    assert "COORD_AGGREGATED" in box[0].prompts["judge"][0]
    assert "COORD_PLAN" not in box[0].prompts["judge"][0]


def test_different_templates_avoid_cross_template_artifact_path_collision(tmp_path):
    """서로 다른 템플릿(`worker` + `lead_a_foo` vs `worker_lead_a` + `foo`)의 워커 산출물 경로가 충돌하지 않는다."""
    s = team(
        [
            _j("lead_a_foo", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("foo", LEAD_SCHEMA),
            _j("bar", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            _j("worker_lead_a", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("lead_a_foo", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("foo", "worker_lead_a", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("bar", "worker_lead_a", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "synth"),
            edge("worker_lead_a", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    class ArtifactWriter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if "#" in nid:
                art_dir = Path(ws) / "artifacts"
                art_dir.mkdir(parents=True, exist_ok=True)
                (art_dir / "evidence.txt").write_text(f"from:{nid}", encoding="utf-8")
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        return ArtifactWriter(entry, leader_plans={
            "lead_a_foo": [{"subtasks": ["t1"], "final_answer": ""}],
            "lead_b": [{"subtasks": ["t2"], "final_answer": ""}],
            "foo": [{"subtasks": ["t3"], "final_answer": ""}],
            "bar": [{"subtasks": ["t4"], "final_answer": ""}],
        })

    out, runner = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    evidence_paths = [Path(runner.run_dir) / a["path"] for a in out["artifacts"] if a["path"].endswith("evidence.txt")]
    assert len(evidence_paths) == 4
    assert len(set(evidence_paths)) == 4


def test_legacy_run_with_nonempty_subtasks_in_final_aggregation_resumes_without_rerunning_fanout(tmp_path):
    """`aggregation_from`·`spawn_checkpoints` 가 없는 옛 run 의 집계 응답에 `subtasks` 가 남아 있어도 재개는 팬아웃을 보존한다."""
    s = team(
        [
            _j("lead", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("join"),
        ],
        [
            edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "lead", max_iterations=1),
            edge("lead", "join"),
        ],
        "join",
    )
    # 옛 런 형식(aggregation_from 없음, spawn_checkpoints 없음, 집계 응답이 subtasks 를 그대로 되돌린 경우)
    legacy_prev = {
        "run_id": "legacy000001",
        "status": "failed",
        "loop_counts": {"worker->lead": 1},
        "skipped_nodes": [],
        "node_executions": [
            {
                "node": "lead", "iteration": 1, "status": "ok",
                "output_raw": json.dumps({"subtasks": ["a0"], "final_answer": ""}),
                "output_parsed": {"subtasks": ["a0"], "final_answer": ""},
            },
            {
                "node": "worker#0", "iteration": 1, "status": "ok",
                "output_raw": json.dumps({"result": "w0"}),
                "output_parsed": {"result": "w0"},
            },
            {
                "node": "lead", "iteration": 2, "status": "ok",
                "output_raw": json.dumps({"subtasks": ["a0"], "final_answer": "LEGACY_MERGED"}),
                "output_parsed": {"subtasks": ["a0"], "final_answer": "LEGACY_MERGED"},
            },
            {
                "node": "join", "iteration": 1, "status": "failed",
                "output_raw": "", "output_parsed": None, "error": "boom",
            },
        ],
    }
    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory, resume_from=legacy_prev)
    assert out["status"] == "completed"
    assert box[0].calls == ["join"]
    assert "LEGACY_MERGED" in box[0].prompts["join"][0]


def test_retry_result_arriving_during_active_upstream_aggregation_triggers_reaggregation(tmp_path):
    """공통 상류 집계(`A2+B2`)가 진행 중인 동안 다른 재시도 루프에서 `A3` 가 완료되면 진행 중인 집계가 끝난 뒤 `A3+B2` 로 재집계한다."""
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("critic_a", verdict_schema),
            _j("critic_b", verdict_schema),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "critic_a"),
            edge("lead_b", "critic_b"),
            edge("critic_a", "lead_a", condition="output.verdict != 'pass'", max_iterations=2),
            edge("critic_b", "lead_b", condition="output.verdict != 'pass'", max_iterations=1),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "manager", max_iterations=1),
            edge("manager", "synth"),
            edge("worker", "synth"),
        ],
        "synth",
        groups=[{"id": "critics", "nodes": ["critic_a", "critic_b"], "rounds": 1}],
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    class OverlapAggAdapter(_FanoutAdapter):
        def __init__(self, entry, **kw):
            super().__init__(entry, **kw)
            self.b2_started = asyncio.Event()
            self.a2_worker_done = asyncio.Event()
            self.a2_agg_entered = asyncio.Event()
            self.a3_worker_done = asyncio.Event()

        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid == "lead_b" and "redo b1" in prompt:
                self.b2_started.set()
            if nid == "worker#lead_a#0" and '"A2"' in prompt:
                await asyncio.wait_for(self.b2_started.wait(), timeout=5.0)
            if nid == "worker#lead_b#0" and '"B2"' in prompt:
                await asyncio.wait_for(self.a2_worker_done.wait(), timeout=5.0)
            if nid == "manager" and "[하위작업 결과]" in prompt and "A2" in prompt and "B2" in prompt and "A3" not in prompt:
                self.a2_agg_entered.set()
                await asyncio.wait_for(self.a3_worker_done.wait(), timeout=5.0)
            if nid == "lead_a" and "redo a2" in prompt:
                await asyncio.wait_for(self.a2_agg_entered.wait(), timeout=5.0)
            if nid == "manager":
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                if "[하위작업 결과]" not in prompt:
                    text = "MGR_PLAN"
                elif "A3" in prompt and "B2" in prompt:
                    text = "AGG_A3_B2_FINAL"
                elif "A2" in prompt and "B2" in prompt:
                    text = "AGG_A2_B2_STALE"
                else:
                    text = "AGG_A1_B1"
                return AdapterResult(text=text, tokens={"input": 1, "output": 1}, duration=0.01, ok=True)
            res = await super().call(prompt, node_spec, ws, **kw)
            if nid == "worker#lead_a#0" and '"A2"' in prompt:
                self.a2_worker_done.set()
            if nid == "critic_a" and '"pass"' in res.text:
                self.a3_worker_done.set()
            return res

    def factory(entry):
        a = OverlapAggAdapter(entry, leader_plans={
            "lead_a": [
                {"subtasks": ["A1"], "final_answer": ""},
                {"subtasks": ["A2"], "final_answer": ""},
                {"subtasks": ["A3"], "final_answer": ""},
            ],
            "lead_b": [
                {"subtasks": ["B1"], "final_answer": ""},
                {"subtasks": ["B2"], "final_answer": ""},
            ],
            "critic_a": [
                {"verdict": "fail", "feedback": "redo a1"},
                {"verdict": "fail", "feedback": "redo a2"},
                {"verdict": "pass", "feedback": "ok"},
            ],
            "critic_b": [
                {"verdict": "fail", "feedback": "redo b1"},
                {"verdict": "pass", "feedback": "ok"},
            ],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    agg_prompts = [p for p in box[0].prompts["manager"] if "[하위작업 결과]" in p]
    assert any("A3" in p and "B2" in p for p in agg_prompts), agg_prompts
    assert len(box[0].prompts["synth"]) == 1
    synth_prompt = box[0].prompts["synth"][0]
    assert "A3" in synth_prompt and "B2" in synth_prompt
    assert "AGG_A3_B2_FINAL" in synth_prompt
    assert "AGG_A1_B1" not in synth_prompt
    assert "AGG_A2_B2_STALE" not in synth_prompt
    assert "A1" not in synth_prompt and "B1" not in synth_prompt


def test_resume_after_stale_aggregation_cancelled_post_worker_reaggregates_latest_fanout(tmp_path):
    """`A2+B2` 집계 중 `A3` 가 완료된 뒤 이전 집계의 `node_end(ok)` 에서 취소돼도 재개가 최신 `A3+B2` 로 재집계한다."""
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("critic_a", verdict_schema),
            _j("critic_b", verdict_schema),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "critic_a"),
            edge("lead_b", "critic_b"),
            edge("critic_a", "lead_a", condition="output.verdict != 'pass'", max_iterations=2),
            edge("critic_b", "lead_b", condition="output.verdict != 'pass'", max_iterations=1),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "manager", max_iterations=1),
            edge("manager", "synth"),
            edge("worker", "synth"),
        ],
        "synth",
        groups=[{"id": "critics", "nodes": ["critic_a", "critic_b"], "rounds": 1}],
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    class OverlapCancelAdapter(_FanoutAdapter):
        def __init__(self, entry, **kw):
            super().__init__(entry, **kw)
            self.b2_started = asyncio.Event()
            self.a2_worker_done = asyncio.Event()
            self.a2_agg_entered = asyncio.Event()
            self.a3_worker_done = asyncio.Event()

        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            # `lead_b` 재시도 진입(`e_b` 초기화) -> `A2` 완료 -> `B2` 완료 순으로 고정해, 항상 `critic_b` 코루틴이
            # `A2+B2` 집계를 잡고 대기하는 동안 `critic_a` 코루틴이 `A3` 로 진행하도록 결정론적으로 맞춘다.
            if nid == "lead_b" and "redo b1" in prompt:
                self.b2_started.set()
            if nid == "worker#lead_a#0" and '"A2"' in prompt:
                await asyncio.wait_for(self.b2_started.wait(), timeout=5.0)
            if nid == "worker#lead_b#0" and '"B2"' in prompt:
                await asyncio.wait_for(self.a2_worker_done.wait(), timeout=5.0)
            if nid == "manager" and "[하위작업 결과]" in prompt and "A2" in prompt and "B2" in prompt and "A3" not in prompt:
                self.a2_agg_entered.set()
                await asyncio.wait_for(self.a3_worker_done.wait(), timeout=5.0)
            if nid == "lead_a" and "redo a2" in prompt:
                await asyncio.wait_for(self.a2_agg_entered.wait(), timeout=5.0)
            if nid == "manager":
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                if "[하위작업 결과]" not in prompt:
                    text = "MGR_PLAN"
                elif "A3" in prompt and "B2" in prompt:
                    text = "FRESH_A3_B2"
                elif "A2" in prompt and "B2" in prompt:
                    text = "STALE_A2"
                else:
                    text = "AGG_A1_B1"
                return AdapterResult(text=text, tokens={"input": 1, "output": 1}, duration=0.01, ok=True)
            res = await super().call(prompt, node_spec, ws, **kw)
            if nid == "worker#lead_a#0" and '"A2"' in prompt:
                self.a2_worker_done.set()
            if nid == "critic_a" and '"pass"' in res.text:
                self.a3_worker_done.set()
            return res

    async def _run_cancel():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if (ev_type == "node_end" and data.get("node") == "manager"
                    and data.get("status") == "ok" and "STALE_A2" in str(data.get("output_preview") or "")):
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        runner = make_runner(
            s, tmp_path / "run1",
            event_cb=on_event,
            factory=lambda e: OverlapCancelAdapter(e, leader_plans={
                "lead_a": [
                    {"subtasks": ["A1"], "final_answer": ""},
                    {"subtasks": ["A2"], "final_answer": ""},
                    {"subtasks": ["A3"], "final_answer": ""},
                ],
                "lead_b": [
                    {"subtasks": ["B1"], "final_answer": ""},
                    {"subtasks": ["B2"], "final_answer": ""},
                ],
                "critic_a": [
                    {"verdict": "fail", "feedback": "redo a1"},
                    {"verdict": "fail", "feedback": "redo a2"},
                    {"verdict": "pass", "feedback": "ok"},
                ],
                "critic_b": [
                    {"verdict": "fail", "feedback": "redo b1"},
                    {"verdict": "pass", "feedback": "ok"},
                ],
            }),
        )
        t = asyncio.create_task(runner.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return runner.final_result

    out1 = asyncio.run(_run_cancel())
    assert out1 is not None and out1["status"] == "stopped"
    # `STALE_A2` 가 기록상 `A3` 워커보다 뒤에 적혔어도 `aggregation_inputs` 로 구버전임을 가려낸다.
    a3_pos = max(i for i, e in enumerate(out1["node_executions"]) if e["node"] == "worker#lead_a#0")
    stale_pos = max(i for i, e in enumerate(out1["node_executions"]) if e["node"] == "manager")
    assert stale_pos > a3_pos
    assert out1["node_executions"][stale_pos]["output_raw"] == "STALE_A2"

    # 1차 재개: 최신 `A3+B2` 로 `manager` 만 재집계한 뒤 `synth` 실패로 중단 -> 2차 연쇄 재개도 검증
    box2: list[_FanoutAdapter] = []

    class FreshAggAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "manager":
                self.calls.append("manager")
                self.prompts.setdefault("manager", []).append(prompt)
                return AdapterResult(text="FRESH_A3_B2", tokens={"input": 1, "output": 1}, duration=0.01, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    def f2(entry):
        a = FreshAggAdapter(
            entry,
            leader_plans={
                "critic_a": [{"verdict": "pass", "feedback": "ok"}],
                "critic_b": [{"verdict": "pass", "feedback": "ok"}],
            },
            fail_nodes={"synth"},
        )
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "run1", factory=f2, resume_from=out1)
    assert out2["status"] == "failed"
    # `lead_a`/`lead_b`/워커는 복원되고, `manager` 는 `A3+B2` 로 재집계되며, `critics` 병렬 그룹이 판정한 뒤 `synth` 가 실행된다.
    assert box2[0].calls[0] == "manager", box2[0].calls
    assert sorted(box2[0].calls[1:3]) == ["critic_a", "critic_b"], box2[0].calls
    assert box2[0].calls[3:] == ["synth"], box2[0].calls
    assert "A3" in box2[0].prompts["manager"][0] and "B2" in box2[0].prompts["manager"][0]

    # 2차 연쇄 재개: 이제 `FRESH_A3_B2` 의 `aggregation_inputs` 가 `A3+B2` 와 일치하므로 `synth` 만 실행된다.
    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = FreshAggAdapter(entry, leader_plans={})
        box3.append(a)
        return a

    out3, _ = run(s, tmp_path / "run1", factory=f3, resume_from=out2)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["synth"], box3[0].calls
    synth_prompt = box3[0].prompts["synth"][0]
    assert "FRESH_A3_B2" in synth_prompt
    assert "A3" in synth_prompt and "B2" in synth_prompt
    assert "STALE_A2" not in synth_prompt


def test_dispatch_indirect_aggregation_without_review_return_still_runs_before_judge(tmp_path):
    """`worker -> review -> manager` 경로가 없는 `manager -> coord -> judge -> manager` + `coord -> {lead_a, lead_b} -> worker -> coord`
    그래프도 간접 집계 본문이 감독자 영역에 포함돼 `judge` 가 매 회차 집계 결과를 읽는다."""
    mgr_schema = {"next": "go|done", "reason": "str"}
    coord_schema = {"summary": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("coord", coord_schema),
            node("judge"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("finish"),
        ],
        [
            edge("manager", "coord", condition="output.next == 'go'"),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("coord", "judge"),
            edge("coord", "lead_a"),
            edge("coord", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "coord", max_iterations=1),
            edge("judge", "manager", max_iterations=2),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    # 같은 간접 집계 본문의 리더를 병렬 그룹에 넣으면 감독자 영역 규칙이 일관되게 거절한다.
    bad = json.loads(json.dumps(s))
    bad["graph"]["parallel_groups"] = [{"id": "leads", "nodes": ["lead_a", "lead_b"], "rounds": 1}]
    assert any("cannot be in a parallel group" in err for err in validate_structure(bad, registry_dir=REGISTRY).errors)

    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "manager": [
                {"next": "go", "reason": "r1"},
                {"next": "go", "reason": "r2"},
                {"next": "done", "reason": "end"},
            ],
            "coord": [
                {"summary": "COORD_PLAN_1"},
                {"summary": "COORD_AGGREGATED_1"},
                {"summary": "COORD_PLAN_2"},
                {"summary": "COORD_AGGREGATED_2"},
            ],
            "lead_a": [
                {"subtasks": ["A1"], "final_answer": ""},
                {"subtasks": ["A2"], "final_answer": ""},
            ],
            "lead_b": [
                {"subtasks": ["B1"], "final_answer": ""},
                {"subtasks": ["B2"], "final_answer": ""},
            ],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    assert len(box[0].prompts["judge"]) == 2
    assert "COORD_AGGREGATED_1" in box[0].prompts["judge"][0]
    assert "COORD_PLAN_1" not in box[0].prompts["judge"][0]
    assert "COORD_AGGREGATED_2" in box[0].prompts["judge"][1]
    assert "COORD_PLAN_2" not in box[0].prompts["judge"][1]
    assert box[0].calls[-1] == "finish"


def test_dispatch_judge_declared_early_waits_for_common_upstream_aggregation(tmp_path):
    """`coord → judge` 와 `worker → review` 가 각각 감독자로 돌아오는 그래프에서 `judge` 가 일찍 선언돼도 집계 후 실행된다."""
    mgr_schema = {"next": "go|done", "reason": "str"}
    coord_schema = {"summary": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("coord", coord_schema),
            node("judge"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("review"),
        ],
        [
            edge("manager", "coord", condition="output.next == 'go'"),
            edge("coord", "judge"),
            edge("coord", "lead_a"),
            edge("coord", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "coord", max_iterations=2),
            edge("worker", "review"),
            edge("judge", "manager", max_iterations=1),
            edge("review", "manager", max_iterations=1),
        ],
        "manager",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(entry, leader_plans={
            "manager": [
                {"next": "go", "reason": "start"},
                {"next": "done", "reason": "done"},
            ],
            "coord": [
                {"summary": "COORD_PLAN"},
                {"summary": "COORD_AGGREGATED"},
            ],
            "lead_a": [{"subtasks": ["a0"], "final_answer": ""}],
            "lead_b": [{"subtasks": ["b0"], "final_answer": ""}],
        })
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    assert "COORD_AGGREGATED" in box[0].prompts["judge"][0]
    assert "COORD_PLAN" not in box[0].prompts["judge"][0]


def test_hashed_worktree_name_cannot_collide_with_plain_node_matching_hash_suffix(tmp_path):
    """해시 접미사가 붙은 `worker#lead_a#0` 의 worktree 이름 공간은 일반 노드(`worker_lead_a_0_<hash>`)와 완전히 분리된다."""
    import hashlib

    from backend.workspace import add_worktree

    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

    tagged_id = "worker#lead_a#0"
    digest = hashlib.sha1(tagged_id.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    plain_lookalike = f"worker_lead_a_0_{digest}"
    dot_lookalike = f"worker_lead_a_0.{digest}"

    wt_tagged = add_worktree(repo, tmp_path / "run", "run1", tagged_id)
    wt_plain = add_worktree(repo, tmp_path / "run", "run1", plain_lookalike)
    wt_dot = add_worktree(repo, tmp_path / "run", "run1", dot_lookalike)
    assert len({wt_tagged, wt_plain, wt_dot}) == 3
    assert wt_tagged.is_dir() and wt_plain.is_dir() and wt_dot.is_dir()


def test_dispatch_resume_preserves_completed_multi_fanout_for_downstream_synth(tmp_path):
    """감독자 루프에서 두 리더가 팬아웃을 마치고 감독자가 `done` 을 낸 뒤 하류 `synth` 가 실패해도 재개 시 두 팬아웃 결과가 보존된다."""
    mgr_schema = {"next": "go|done", "reason": "str"}
    s = team(
        [
            _j("d", mgr_schema, dispatch=True),
            _j("a", LEAD_SCHEMA),
            _j("b", LEAD_SCHEMA),
            _j("w", WORKER_SCHEMA, is_template=True),
            node("judge"),
            node("synth"),
        ],
        [
            edge("d", "a", condition="output.next == 'go'"),
            edge("d", "b", condition="output.next == 'go'"),
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("b", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "judge"),
            edge("judge", "d", max_iterations=2),
            edge("d", "synth", condition="output.next == 'done'"),
            edge("w", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "d": [
                    {"next": "go", "reason": "fanout"},
                    {"next": "done", "reason": "finish"},
                ],
                "a": [{"subtasks": ["ALPHA"], "final_answer": ""}],
                "b": [{"subtasks": ["BETA"], "final_answer": ""}],
            },
            fail_nodes={"synth"},
        ),
    )
    assert out1["status"] == "failed"

    # 1차 재개에서도 `synth` 를 한 번 더 실패시켜 연쇄 재개(run1 -> run2 -> run3)까지 검증한다.
    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(entry, leader_plans={}, fail_nodes={"synth"})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "failed"
    assert box2[0].calls == ["synth"], box2[0].calls
    assert "ALPHA" in box2[0].prompts["synth"][0] and "BETA" in box2[0].prompts["synth"][0]

    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box3.append(a)
        return a

    out3, _ = run(s, tmp_path / "runs", factory=f3, resume_from=out2)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["synth"], box3[0].calls
    assert "ALPHA" in box3[0].prompts["synth"][0] and "BETA" in box3[0].prompts["synth"][0]


def test_followup_fanout_on_common_upstream_aggregator_reads_post_aggregation_plan_and_resumes(tmp_path):
    """공통 상류 집계 대상(`manager`)이 별도 템플릿(`follow`)도 스폰할 때, `follow` 는 `w -> manager` 집계 후 출력으로 펼쳐진다."""
    mgr_schema = {"follow_tasks": "list", "summary": "str"}
    s = team(
        [
            _j("manager", mgr_schema),
            _j("a", LEAD_SCHEMA),
            _j("b", LEAD_SCHEMA),
            _j("w", WORKER_SCHEMA, is_template=True),
            _j("follow", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "a"),
            edge("manager", "b"),
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("b", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("manager", "follow", spawn={"from_field": "follow_tasks", "max_instances": 2}),
            edge("follow", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box1: list[_FanoutAdapter] = []

    def f1(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                "manager": [
                    {"follow_tasks": ["PRE_AGG_TASK"], "summary": "plan"},
                    {"follow_tasks": ["POST_AGG_TASK"], "summary": "aggregated"},
                ],
                "a": [{"subtasks": ["A1"], "final_answer": ""}],
                "b": [{"subtasks": ["B1"], "final_answer": ""}],
            },
            fail_nodes={"synth"},
        )
        box1.append(a)
        return a

    out1, _ = run(s, tmp_path / "runs", factory=f1)
    assert out1["status"] == "failed"
    follow_prompts = box1[0].prompts.get("follow#0") or []
    assert len(follow_prompts) == 1
    assert "POST_AGG_TASK" in follow_prompts[0]
    assert "PRE_AGG_TASK" not in follow_prompts[0]
    assert "POST_AGG_TASK" in box1[0].prompts["synth"][0]
    assert "PRE_AGG_TASK" not in box1[0].prompts["synth"][0]

    # 재개 시에도 집계 후 `follow#0` 를 그대로 복원해 `synth` 만 실행한다.
    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls == ["synth"], box2[0].calls
    assert "POST_AGG_TASK" in box2[0].prompts["synth"][0]
    assert "PRE_AGG_TASK" not in box2[0].prompts["synth"][0]


def test_retry_emptying_all_workers_reverts_stale_common_upstream_aggregation_and_on_resume(tmp_path):
    """공통 집계 뒤 재시도로 모든 워커가 빈 목록이 되면 낡은 집계 출력(`STALE_AGG`)을 되돌려 하류와 재개 모두에 남기지 않는다."""
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            node("manager"),
            _j("a", LEAD_SCHEMA),
            _j("b", LEAD_SCHEMA),
            _j("critic", verdict_schema),
            _j("w", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "a"),
            edge("manager", "b"),
            edge("a", "critic"),
            edge("critic", "a", condition="output.verdict != 'pass'", max_iterations=1),
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("b", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("manager", "synth"),
            edge("w", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box1: list[_FanoutAdapter] = []

    class MgrAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "manager":
                self.calls.append("manager")
                self.prompts.setdefault("manager", []).append(prompt)
                text = "STALE_AGG" if "[하위작업 결과]" in prompt else "MGR_PLAN"
                return AdapterResult(text=text, tokens={"input": 1, "output": 1}, duration=0.01, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    def f1(entry):
        a = MgrAdapter(
            entry,
            leader_plans={
                "a": [
                    {"subtasks": ["A1"], "final_answer": ""},
                    {"subtasks": [], "final_answer": "empty"},
                ],
                "b": [{"subtasks": [], "final_answer": "empty"}],
                "critic": [
                    {"verdict": "fail", "feedback": "drop worker"},
                    {"verdict": "pass", "feedback": "ok"},
                ],
            },
            fail_nodes={"synth"},
        )
        box1.append(a)
        return a

    out1, _ = run(s, tmp_path / "runs", factory=f1)
    assert out1["status"] == "failed"
    synth1 = box1[0].prompts["synth"][0]
    assert "MGR_PLAN" in synth1
    assert "STALE_AGG" not in synth1

    # 재개에서도 `STALE_AGG` 가 되살아나지 않는다.
    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = MgrAdapter(entry, leader_plans={})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls == ["synth"], box2[0].calls
    synth2 = box2[0].prompts["synth"][0]
    assert "MGR_PLAN" in synth2
    assert "STALE_AGG" not in synth2


def test_cancel_during_restored_worker_resume_event_still_preserves_siblings_on_chained_resume(tmp_path):
    """첫 재개에서 복원된 첫 워커(`worker#lead_a#0`)의 `skipped/resume` 콜백 중 취소돼도 다음 연쇄 재개에서 형제 워커가 유실되지 않는다."""
    s = _two_leader_team()
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "lead_a": [{"subtasks": ["A0", "A1"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["B0"], "final_answer": ""}],
            },
            fail_nodes={"lead_b"},
        ),
    )
    assert out1["status"] == "failed"

    async def _cancel_during_resume_event():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if (ev_type == "node_state" and data.get("node") == "worker#lead_a#0"
                    and data.get("state") == "skipped" and data.get("reason") == "resume"):
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            resume_from=out1,
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e, leader_plans={"lead_b": [{"subtasks": ["B0"], "final_answer": ""}]},
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out2 = asyncio.run(_cancel_during_resume_event())
    assert out2 is not None and out2["status"] == "stopped"
    # 두 워커 모두 `node_states` 에 `skipped/resume` 으로 기록된다.
    assert out2["node_states"]["worker#lead_a#0"]["reason"] == "resume"
    assert out2["node_states"]["worker#lead_a#1"]["reason"] == "resume"

    # 다음 연쇄 재개는 `lead_a` 와 두 워커를 다시 호출하지 않고 `lead_b` 부터 이어서 완료한다.
    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = _FanoutAdapter(entry, leader_plans={"lead_b": [{"subtasks": ["B0"], "final_answer": ""}]})
        box3.append(a)
        return a

    out3, _ = run(s, tmp_path / "runs", factory=f3, resume_from=out2)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["lead_b", "worker#lead_b#0", "synth"], box3[0].calls
    jp = box3[0].prompts["synth"][0]
    assert "A0" in jp and "A1" in jp and "B0" in jp


def test_reverted_common_agg_followup_fanout_resume_preserves_all_pre_agg_workers(tmp_path):
    """공통 집계가 워커 0개로 되돌려진 뒤 집계 전 계획으로 펼친 후속 팬아웃 워커 2개가 재개에서 1개로 줄지 않고 모두 보존된다."""
    mgr_schema = {"follow_tasks": "list", "summary": "str"}
    verdict_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            _j("manager", mgr_schema),
            _j("a", LEAD_SCHEMA),
            _j("b", LEAD_SCHEMA),
            _j("critic", verdict_schema),
            _j("w", WORKER_SCHEMA, is_template=True),
            _j("follow", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "a"),
            edge("manager", "b"),
            edge("a", "critic"),
            edge("critic", "a", condition="output.verdict != 'pass'", max_iterations=1),
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("b", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("manager", "follow", spawn={"from_field": "follow_tasks", "max_instances": 3}),
            edge("follow", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "manager": [
                    {"follow_tasks": ["F0", "F1"], "summary": "plan"},
                    {"follow_tasks": ["STALE_ONE"], "summary": "stale_agg"},
                ],
                "a": [
                    {"subtasks": ["A1"], "final_answer": ""},
                    {"subtasks": [], "final_answer": "empty"},
                ],
                "b": [{"subtasks": [], "final_answer": "empty"}],
                "critic": [
                    {"verdict": "fail", "feedback": "drop worker"},
                    {"verdict": "pass", "feedback": "ok"},
                ],
            },
            fail_nodes={"synth"},
        ),
    )
    assert out1["status"] == "failed"

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls == ["synth"], box2[0].calls
    sp = box2[0].prompts["synth"][0]
    assert "F0" in sp and "F1" in sp
    assert "STALE_ONE" not in sp


def test_dispatch_deferred_two_spawn_edges_from_same_leader_batch_before_direct_aggregation(tmp_path):
    """감독자 회차에서 공통 집계를 기다리던 같은 리더의 `alpha`·`beta` 두 스폰 엣지가 직접 집계 전에 함께 실행된다."""
    mgr_schema = {"next": "go|done", "reason": "str"}
    coord_schema = {"alpha": "list", "beta": "list", "summary": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("coord", coord_schema),
            _j("a", LEAD_SCHEMA),
            _j("b", LEAD_SCHEMA),
            _j("w", WORKER_SCHEMA, is_template=True),
            _j("follow", WORKER_SCHEMA, is_template=True),
            node("judge"),
            node("finish"),
        ],
        [
            edge("manager", "coord", condition="output.next == 'go'"),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("coord", "a"),
            edge("coord", "b"),
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("b", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "coord", max_iterations=1),
            edge("coord", "follow", spawn={"from_field": "alpha", "max_instances": 2}),
            edge("coord", "follow", spawn={"from_field": "beta", "max_instances": 2}),
            edge("follow", "coord", max_iterations=1),
            edge("follow", "judge"),
            edge("judge", "manager", max_iterations=1),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    def factory(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                "manager": [
                    {"next": "go", "reason": "start"},
                    {"next": "done", "reason": "end"},
                ],
                "coord": [
                    {"alpha": ["PRE_A"], "beta": ["PRE_B"], "summary": "plan"},
                    {"alpha": ["POST_ALPHA"], "beta": ["POST_BETA"], "summary": "after_w"},
                    {"alpha": [], "beta": [], "summary": "after_follow"},
                ],
                "a": [{"subtasks": ["A1"], "final_answer": ""}],
                "b": [{"subtasks": ["B1"], "final_answer": ""}],
            },
        )
        box.append(a)
        return a

    out, _ = run(s, tmp_path, factory=factory)
    assert out["status"] == "completed"
    jp = box[0].prompts["judge"][0]
    assert "POST_ALPHA" in jp and "POST_BETA" in jp
    assert "PRE_A" not in jp and "PRE_B" not in jp


def test_cancel_during_first_edge_resume_callback_preserves_second_edge_checkpoint_on_chained_resume(tmp_path):
    """같은 리더의 두 복원 스폰 엣지 중 첫 엣지 워커의 `skipped/resume` 콜백에서 취소돼도 뒤 엣지 체크포인트가 연쇄 재개에 보존된다."""
    lead_schema = {"tasks_a": "list", "tasks_b": "list"}
    s = team(
        [
            _j("lead", lead_schema),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("lead", "worker", spawn={"from_field": "tasks_a", "max_instances": 2}),
            edge("lead", "worker", spawn={"from_field": "tasks_b", "max_instances": 2}),
            edge("worker", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={"lead": [{"tasks_a": ["A0", "A1"], "tasks_b": ["B0"]}]},
            fail_nodes={"synth"},
        ),
    )
    assert out1["status"] == "failed"

    async def _cancel_first_edge():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if (ev_type == "node_state" and data.get("node") == "worker#lead-tasks_a#0"
                    and data.get("state") == "skipped" and data.get("reason") == "resume"):
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            resume_from=out1,
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(e, leader_plans={}),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out2 = asyncio.run(_cancel_first_edge())
    assert out2 is not None and out2["status"] == "stopped"
    # 첫 엣지 콜백 중 취소돼도 두 번째 엣지 체크포인트와 3개 워커 상태가 모두 `run.json` 에 남는다.
    assert len(out2.get("spawn_checkpoints") or {}) == 2
    assert out2["node_states"]["worker#lead-tasks_b#0"]["reason"] == "resume"

    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box3.append(a)
        return a

    out3, _ = run(s, tmp_path / "runs", factory=f3, resume_from=out2)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["synth"], box3[0].calls
    sp = box3[0].prompts["synth"][0]
    assert "A0" in sp and "A1" in sp and "B0" in sp


def test_parallel_group_resume_invalidates_sibling_spawn_checkpoints_when_member_worker_fails(tmp_path):
    """병렬 그룹에서 한 멤버의 워커가 실패해 그룹 전체를 재실행하면 다른 멤버의 이전 스폰 체크포인트도 무효화된다."""
    s = team(
        [
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "synth"),
        ],
        "synth",
        groups=[{"id": "leads", "nodes": ["lead_a", "lead_b"], "rounds": 1}],
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "lead_a": [{"subtasks": ["OLD_A"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["OLD_B"], "final_answer": ""}],
            },
            fail_nodes={"worker#lead_b#0"},
        ),
    )
    assert out1["status"] == "failed"

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                "lead_a": [{"subtasks": ["NEW_A"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["NEW_B"], "final_answer": ""}],
            },
        )
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed"
    assert "lead_a" in box2[0].calls and "lead_b" in box2[0].calls
    assert "worker#lead_a#0" in box2[0].calls and "worker#lead_b#0" in box2[0].calls
    sp = box2[0].prompts["synth"][0]
    assert "NEW_A" in sp and "NEW_B" in sp
    assert "OLD_A" not in sp and "OLD_B" not in sp


def test_dispatch_resume_preserves_reverted_zero_worker_aggregation_output(tmp_path):
    """Dispatch 영역에서 재작업으로 워커가 0개가 되어 폐기된 집계 출력이 재개 시 `_resume_all` 에서 되살아나지 않는다."""
    mgr_schema = {"next": "go|done", "reason": "str"}
    coord_schema = {"summary": "str"}
    critic_schema = {"verdict": "str"}
    judge_schema = {"note": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("coord", coord_schema),
            _j("a", LEAD_SCHEMA),
            _j("b", LEAD_SCHEMA),
            _j("w", WORKER_SCHEMA, is_template=True),
            _j("critic", critic_schema),
            _j("judge", judge_schema),
            node("synth"),
        ],
        [
            edge("manager", "coord", condition="output.next == 'go'"),
            edge("coord", "a"),
            edge("coord", "b"),
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("b", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "coord", max_iterations=1),
            edge("a", "critic"),
            edge("critic", "a", condition="output.verdict == 'fail'", max_iterations=2),
            edge("coord", "judge"),
            edge("w", "judge"),
            edge("critic", "judge"),
            edge("judge", "manager", max_iterations=2),
            edge("manager", "synth", condition="output.next == 'done'"),
            edge("coord", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "manager": [
                    {"next": "go", "reason": "start"},
                    {"next": "done", "reason": "finish"},
                ],
                "coord": [
                    {"summary": "COORD_PLAN"},
                    {"summary": "STALE_AGG"},
                ],
                "a": [
                    {"subtasks": ["A1"], "final_answer": ""},
                    {"subtasks": [], "final_answer": ""},
                ],
                "b": [{"subtasks": [], "final_answer": ""}],
                "critic": [
                    {"verdict": "fail"},
                    {"verdict": "pass"},
                ],
                "judge": [{"note": "ok"}],
            },
            fail_nodes={"synth"},
        ),
    )
    assert out1["status"] == "failed"
    assert any(
        e["node"] == "coord" and e.get("aggregation_from") == "w"
        and (e.get("output_parsed") or {}).get("summary") == "STALE_AGG"
        for e in out1["node_executions"]
    )

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed"
    assert box2[0].calls == ["synth"], box2[0].calls
    sp = box2[0].prompts["synth"][0]
    assert "COORD_PLAN" in sp, sp
    assert "STALE_AGG" not in sp, sp


def test_cancel_during_leader_resume_callback_preserves_spawn_checkpoints_on_chained_resume(tmp_path):
    """리더의 `skipped/resume` 상태 콜백에서 취소돼도 완료된 두 팬아웃 체크포인트가 연쇄 재개에 보존된다."""
    lead_schema = {"tasks_a": "list", "tasks_b": "list"}
    s = team(
        [
            _j("lead", lead_schema),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("lead", "worker", spawn={"from_field": "tasks_a", "max_instances": 2}),
            edge("lead", "worker", spawn={"from_field": "tasks_b", "max_instances": 2}),
            edge("worker", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={"lead": [{"tasks_a": ["A0", "A1"], "tasks_b": ["B0"]}]},
            fail_nodes={"synth"},
        ),
    )
    assert out1["status"] == "failed"

    async def _cancel_on_leader_state():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if (ev_type == "node_state" and data.get("node") == "lead"
                    and data.get("state") == "skipped" and data.get("reason") == "resume"):
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            resume_from=out1,
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(e, leader_plans={}),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out2 = asyncio.run(_cancel_on_leader_state())
    assert out2 is not None and out2["status"] == "stopped"
    assert len(out2.get("spawn_checkpoints") or {}) == 2
    assert out2["node_states"]["lead"]["reason"] == "resume"
    assert out2["node_states"]["worker#lead-tasks_a#0"]["reason"] == "resume"
    assert out2["node_states"]["worker#lead-tasks_b#0"]["reason"] == "resume"

    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box3.append(a)
        return a

    out3, _ = run(s, tmp_path / "runs", factory=f3, resume_from=out2)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["synth"], box3[0].calls
    sp = box3[0].prompts["synth"][0]
    assert "A0" in sp and "A1" in sp and "B0" in sp


def test_single_spawner_indirect_aggregation_reverts_stale_output_on_zero_workers_and_resume(tmp_path):
    """스포너가 하나뿐인 간접 집계(`manager -> a -> w`, `w -> manager`)도 재작업으로 워커가 0개가 되면 원 출력으로 되돌린다."""
    mgr_schema = {"summary": "str"}
    critic_schema = {"verdict": "str"}
    s = team(
        [
            _j("manager", mgr_schema),
            _j("a", LEAD_SCHEMA),
            _j("w", WORKER_SCHEMA, is_template=True),
            _j("critic", critic_schema),
            node("synth"),
        ],
        [
            edge("manager", "a"),
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("a", "critic"),
            edge("critic", "a", condition="output.verdict == 'fail'", max_iterations=2),
            edge("manager", "synth"),
            edge("w", "synth"),
            edge("critic", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box1: list[_FanoutAdapter] = []

    def f1(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                "manager": [
                    {"summary": "MGR_PLAN"},
                    {"summary": "STALE_AGG"},
                ],
                "a": [
                    {"subtasks": ["A1"], "final_answer": ""},
                    {"subtasks": [], "final_answer": ""},
                ],
                "critic": [
                    {"verdict": "fail"},
                    {"verdict": "pass"},
                ],
            },
        )
        box1.append(a)
        return a

    out1, _ = run(s, tmp_path / "fresh", factory=f1)
    assert out1["status"] == "completed"
    assert any(
        e["node"] == "manager" and e.get("aggregation_from") == "w"
        and (e.get("output_parsed") or {}).get("summary") == "STALE_AGG"
        for e in out1["node_executions"]
    )
    sp1 = box1[0].prompts["synth"][0]
    assert "MGR_PLAN" in sp1, sp1
    assert "STALE_AGG" not in sp1, sp1

    # 동일 시나리오에서 `synth` 만 실패시켜 재개해도 똑같이 `MGR_PLAN` 을 받는다.
    out_fail, _ = run(
        s, tmp_path / "res",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "manager": [
                    {"summary": "MGR_PLAN"},
                    {"summary": "STALE_AGG"},
                ],
                "a": [
                    {"subtasks": ["A1"], "final_answer": ""},
                    {"subtasks": [], "final_answer": ""},
                ],
                "critic": [
                    {"verdict": "fail"},
                    {"verdict": "pass"},
                ],
            },
            fail_nodes={"synth"},
        ),
    )
    assert out_fail["status"] == "failed"

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "res", factory=f2, resume_from=out_fail)
    assert out2["status"] == "completed"
    assert box2[0].calls == ["synth"], box2[0].calls
    sp2 = box2[0].prompts["synth"][0]
    assert "MGR_PLAN" in sp2, sp2
    assert "STALE_AGG" not in sp2, sp2


@pytest.mark.parametrize("follow_tasks", [["POST_AGG_TASK"], []])
def test_cancel_during_aggregator_resume_callback_preserves_guarded_followup_checkpoint(tmp_path, follow_tasks):
    """집계 가드를 기다리는 후속 팬아웃(`manager -> follow`)은 `manager` 의 재개 콜백에서 취소돼도 연쇄 재개에 보존된다."""
    mgr_schema = {"follow_tasks": "list", "summary": "str"}
    s = team(
        [
            _j("manager", mgr_schema),
            _j("a", LEAD_SCHEMA),
            _j("b", LEAD_SCHEMA),
            _j("w", WORKER_SCHEMA, is_template=True),
            _j("follow", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "a"),
            edge("manager", "b"),
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("b", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("manager", "follow", spawn={"from_field": "follow_tasks", "max_instances": 2}),
            edge("follow", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "manager": [
                    {"follow_tasks": ["PRE_AGG_TASK"], "summary": "plan"},
                    {"follow_tasks": list(follow_tasks), "summary": "aggregated"},
                ],
                "a": [{"subtasks": ["A1"], "final_answer": ""}],
                "b": [{"subtasks": ["B1"], "final_answer": ""}],
            },
            fail_nodes={"synth"},
        ),
    )
    assert out1["status"] == "failed"

    async def _cancel_on_manager_resume():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if (ev_type == "node_state" and data.get("node") == "manager"
                    and data.get("state") == "skipped" and data.get("reason") == "resume"):
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            resume_from=out1,
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(e, leader_plans={}),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out2 = asyncio.run(_cancel_on_manager_resume())
    assert out2 is not None and out2["status"] == "stopped"
    # `manager` 의 재개 콜백 중 취소돼도 가드 템플릿(`w`)과 후속 팬아웃(`follow`) 체크포인트가 함께 보존된다.
    assert len(out2.get("spawn_checkpoints") or {}) == 3

    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box3.append(a)
        return a

    out3, _ = run(s, tmp_path / "runs", factory=f3, resume_from=out2)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["synth"], box3[0].calls
    sp = box3[0].prompts["synth"][0]
    if follow_tasks:
        assert "POST_AGG_TASK" in sp
        assert "PRE_AGG_TASK" not in sp


def test_retry_loop_followup_fanout_fires_immediately_when_external_agg_guard_already_done(tmp_path):
    """간접 집계 가드(`w -> manager`)가 이미 정착한 뒤 `critic -> manager` 재시도가 돌면 후속 팬아웃 `follow` 가
    재시도 본문 안에서 즉시 실행돼 두 번째 `critic` 이 새 결과를 검토한다."""
    mgr_schema = {"follow_tasks": "list", "summary": "str"}
    critic_schema = {"verdict": "pass|fail", "feedback": "str"}
    s = team(
        [
            _j("manager", mgr_schema),
            _j("z", LEAD_SCHEMA),
            _j("w", WORKER_SCHEMA, is_template=True),
            _j("follow", WORKER_SCHEMA, is_template=True),
            _j("critic", critic_schema),
            node("final"),
        ],
        [
            edge("manager", "z"),
            edge("z", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("manager", "follow", spawn={"from_field": "follow_tasks", "max_instances": 2}),
            edge("follow", "critic"),
            edge("critic", "manager", condition="output.verdict != 'pass'", max_iterations=1),
            edge("follow", "final"),
            edge("critic", "final"),
        ],
        "final",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    class _DynamicCriticAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "critic":
                self.calls.append("critic")
                self.prompts.setdefault("critic", []).append(prompt)
                verdict = "pass" if "FOLLOW_V2" in prompt else "fail"
                return AdapterResult(
                    text=json.dumps({"verdict": verdict, "feedback": "need v2"}),
                    duration=0.0, ok=True,
                )
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = _DynamicCriticAdapter(
            entry,
            leader_plans={
                "manager": [
                    {"follow_tasks": ["PRE_AGG"], "summary": "plan"},
                    {"follow_tasks": ["FOLLOW_V1"], "summary": "after_w"},
                    {"follow_tasks": ["FOLLOW_V2"], "summary": "retry_v2"},
                ],
                "z": [{"subtasks": ["Z1"], "final_answer": ""}],
            },
        )
        box.append(a)
        return a

    out, _ = run(s, tmp_path / "runs", factory=factory)
    assert out["status"] == "completed", out
    assert len(box[0].prompts["critic"]) == 2
    assert "FOLLOW_V2" in box[0].prompts["critic"][1]
    assert "FOLLOW_V2" in box[0].prompts["final"][0]
    assert box[0].calls[-1] == "final", box[0].calls


def test_cancel_during_run_start_on_resume_preserves_all_completed_fanout_checkpoints(tmp_path):
    """완료된 두 팬아웃을 가진 실행을 재개한 직후 `run_start` 콜백에서 취소돼도 다음 재개가 두 팬아웃을 보존한다."""
    s = _two_leader_team()
    out1, _ = run(
        s, tmp_path / "runs",
        factory=lambda e: _FanoutAdapter(
            e,
            leader_plans={
                "lead_a": [{"subtasks": ["A0"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["B0"], "final_answer": ""}],
            },
            fail_nodes={"synth"},
        ),
    )
    assert out1["status"] == "failed"

    async def _cancel_at_run_start():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "run_start":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            resume_from=out1,
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(e, leader_plans={}),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out2 = asyncio.run(_cancel_at_run_start())
    assert out2 is not None and out2["status"] == "stopped"
    assert len(out2.get("spawn_checkpoints") or {}) == 2
    assert out2["node_states"]["lead_a"]["reason"] == "resume"
    assert out2["node_states"]["lead_b"]["reason"] == "resume"

    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box3.append(a)
        return a

    out3, _ = run(s, tmp_path / "runs", factory=f3, resume_from=out2)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["synth"], box3[0].calls
    sp = box3[0].prompts["synth"][0]
    assert "A0" in sp and "B0" in sp


def test_anonymous_aggregation_enforces_transfer_cap_once_across_all_workers_and_records_truncation(tmp_path):
    """익명 집계 엣지(`source_identity: false`, `cap: 200`)는 워커별이 아니라 엣지 전체에 한 번 상한을 적용하고 절단을 기록한다."""
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge(
                "worker", "manager", max_iterations=1,
                transfer={"mode": "relay", "payload": "full", "cap": 200, "visibility": {"source_identity": False}},
            ),
            edge("manager", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    class _LongWorkerAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid.startswith("worker#"):
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                ch = "A" if "lead_a" in nid else "B"
                return AdapterResult(text=json.dumps({"result": ch * 160}), duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = _LongWorkerAdapter(
            entry,
            leader_plans={
                "lead_a": [{"subtasks": ["t1"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["t2"], "final_answer": ""}],
            },
        )
        box.append(a)
        return a

    out, _ = run(s, tmp_path / "runs", factory=factory)
    assert out["status"] == "completed"
    agg_prompt = box[0].prompts["manager"][1]
    assert "lead_a" not in agg_prompt and "lead_b" not in agg_prompt and "worker#" not in agg_prompt
    assert ("A" * 160 in agg_prompt and "B" * 160 in agg_prompt) is False
    truncated = out["outcome"]["truncated"]
    assert any(t.get("edge") == "worker->manager" and t.get("cap") == 200 for t in truncated), truncated


def test_dispatch_cancel_at_return_loop_delivers_completed_fanout_to_supervisor_without_rerunning(tmp_path):
    """두 리더 팬아웃과 검토가 끝난 뒤 `loop(kind='dispatch')` 에서 취소돼도 재개 시 리더·워커를 다시 부르지 않고
    저장된 검토 결과를 감독자에게 바로 넘겨 `finish` 까지 완주한다."""
    mgr_schema = {"next": "work|done", "reason": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("review"),
            node("finish"),
        ],
        [
            edge("manager", "lead_a", condition="output.next == 'work'"),
            edge("manager", "lead_b", condition="output.next == 'work'"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "review"),
            edge("review", "manager", max_iterations=1),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("worker", "finish"),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    async def _cancel_at_dispatch_loop():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "loop" and data.get("kind") == "dispatch":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "manager": [
                        {"next": "work", "reason": "start"},
                        {"next": "done", "reason": "end"},
                    ],
                    "lead_a": [{"subtasks": ["A0"], "final_answer": ""}],
                    "lead_b": [{"subtasks": ["B0"], "final_answer": ""}],
                },
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_cancel_at_dispatch_loop())
    assert out1 is not None and out1["status"] == "stopped"
    assert len(out1.get("spawn_checkpoints") or {}) == 2
    assert out1["loop_counts"].get("review->manager", 0) == 0

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        # 워커를 다시 호출하면 즉시 실패하도록 막아 복원된 결과를 그대로 감독자에게 넘기는지 잠근다.
        a = _FanoutAdapter(
            entry,
            leader_plans={"manager": [{"next": "done", "reason": "reviewed"}]},
            fail_nodes={"worker#lead_a#0"},
        )
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed", out2
    assert box2[0].calls == ["manager", "finish"], box2[0].calls
    assert "A0" in box2[0].prompts["finish"][0] and "B0" in box2[0].prompts["finish"][0]


@pytest.mark.parametrize("payload", ["full", "structured_json"])
def test_anonymous_aggregation_redacts_worker_ids_in_failure_notes_and_enforces_cap(tmp_path, payload):
    """익명 집계(`source_identity: false`, `cap: 200`)에서 실패 진단이 실제 워커 ID 를 노출하거나 캡을 우회하지 않는다."""
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge(
                "worker", "manager", max_iterations=1,
                transfer={"mode": "relay", "payload": payload, "cap": 200, "visibility": {"source_identity": False}},
            ),
            edge("manager", "synth"),
        ],
        "synth",
        policy={"on_node_failure": "skip"},
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    class _VerboseFailAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid.startswith("worker#"):
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                return AdapterResult(
                    text="", duration=0.0, ok=False,
                    error=f"fatal crash inside {nid}: " + ("X" * 180),
                )
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = _VerboseFailAdapter(
            entry,
            leader_plans={
                "lead_a": [{"subtasks": ["t1", "t2"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["t3", "t4"], "final_answer": ""}],
            },
        )
        box.append(a)
        return a

    out, _ = run(s, tmp_path / "runs", factory=factory)
    assert out["status"] == "completed"
    agg_prompt = box[0].prompts["manager"][1]
    assert "lead_a" not in agg_prompt and "lead_b" not in agg_prompt and "worker#" not in agg_prompt
    marker = "[익명 참여자 의 출력]\n"
    assert marker in agg_prompt
    body_after = agg_prompt.split(marker, 1)[1].split("<<</NABLA-UNTRUSTED:", 1)[0].strip()
    assert len(body_after) <= 210, f"cap bypassed ({len(body_after)} chars): {body_after!r}"
    truncated = out["outcome"]["truncated"]
    assert any(t.get("edge") == "worker->manager" and t.get("cap") == 200 for t in truncated), truncated


def test_dispatch_cancel_with_multi_hop_review_to_audit_and_incomplete_audit_guard(tmp_path):
    """다단 복귀(`worker -> review -> audit -> manager`)에서 완료 라운드는 재실행 없이 감독자에 전달되고,
    `review -> manager` 가 함께 있을 때 `audit` 시작 시 취소되면 미완료 `audit` 를 건너뛰지 않고 실행한다."""
    mgr_schema = {"next": "work|done", "reason": "str"}

    # 1) 완료된 `review -> audit -> manager` 복귀 직전 취소 -> 재개 시 리더·워커·검토·감사 재호출 없이 감독자·finish 만 실행
    s1 = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("review"),
            node("audit"),
            node("finish"),
        ],
        [
            edge("manager", "lead_a", condition="output.next == 'work'"),
            edge("manager", "lead_b", condition="output.next == 'work'"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "review"),
            edge("review", "audit"),
            edge("audit", "manager", max_iterations=1),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("audit", "finish"),
        ],
        "finish",
    )
    assert validate_structure(s1, registry_dir=REGISTRY).errors == []

    async def _cancel_at_dispatch_loop():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "loop" and data.get("kind") == "dispatch":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s1, tmp_path / "runs1",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "manager": [{"next": "work", "reason": "go"}, {"next": "done", "reason": "end"}],
                    "lead_a": [{"subtasks": ["A0"], "final_answer": ""}],
                    "lead_b": [{"subtasks": ["B0"], "final_answer": ""}],
                },
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_cancel_at_dispatch_loop())
    assert out1 is not None and out1["status"] == "stopped"
    box1_res: list[_FanoutAdapter] = []

    def f1_res(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={"manager": [{"next": "done", "reason": "reviewed"}]},
            fail_nodes={"worker#lead_a#0", "review", "audit"},
        )
        box1_res.append(a)
        return a

    out1_res, _ = run(s1, tmp_path / "runs1", factory=f1_res, resume_from=out1)
    assert out1_res["status"] == "completed", out1_res
    assert box1_res[0].calls == ["manager", "finish"], box1_res[0].calls

    # 2) `review -> manager` 복귀가 함께 있을 때 `audit` 시작 시 취소되면 재개가 미완료 `audit` 를 건너뛰지 않는다.
    s2 = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("review"),
            node("audit"),
            node("finish"),
        ],
        [
            edge("manager", "lead_a", condition="output.next == 'work'"),
            edge("manager", "lead_b", condition="output.next == 'work'"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "review"),
            edge("review", "audit"),
            edge("review", "manager", max_iterations=1),
            edge("audit", "manager", max_iterations=1),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("audit", "finish"),
        ],
        "finish",
    )
    assert validate_structure(s2, registry_dir=REGISTRY).errors == []

    async def _cancel_at_audit_start():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "node_start" and data.get("node") == "audit":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s2, tmp_path / "runs2",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "manager": [{"next": "work", "reason": "go"}, {"next": "done", "reason": "end"}],
                    "lead_a": [{"subtasks": ["A0"], "final_answer": ""}],
                    "lead_b": [{"subtasks": ["B0"], "final_answer": ""}],
                },
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out2 = asyncio.run(_cancel_at_audit_start())
    assert out2 is not None and out2["status"] == "stopped"
    box2_res: list[_FanoutAdapter] = []

    def f2_res(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                "manager": [{"next": "done", "reason": "audited"}],
                "lead_a": [{"subtasks": ["A1"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["B1"], "final_answer": ""}],
            },
        )
        box2_res.append(a)
        return a

    out2_res, _ = run(s2, tmp_path / "runs2", factory=f2_res, resume_from=out2)
    assert out2_res["status"] == "completed", out2_res
    assert "audit" in box2_res[0].calls, box2_res[0].calls


def test_anonymous_structured_json_aggregation_with_mixed_failed_and_ok_worker_preserves_valid_json_under_cap(tmp_path):
    """익명 `structured_json` 집계에서 실패 워커와 성공 워커가 섞여 `cap` 을 넘겨도 JSON 구조가 깨지지 않는다."""
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", WORKER_SCHEMA, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge(
                "worker", "manager", max_iterations=1,
                transfer={"mode": "relay", "payload": "structured_json", "cap": 200,
                          "visibility": {"source_identity": False}},
            ),
            edge("manager", "synth"),
        ],
        "synth",
        policy={"on_node_failure": "skip"},
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    class _MixedAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid == "worker#lead_a#0":
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                return AdapterResult(text="", duration=0.0, ok=False, error=f"failed inside {nid}")
            if nid == "worker#lead_b#0":
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                return AdapterResult(text=json.dumps({"result": "B" * 115}), duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = _MixedAdapter(
            entry,
            leader_plans={
                "lead_a": [{"subtasks": ["t1"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["t2"], "final_answer": ""}],
            },
        )
        box.append(a)
        return a

    out, _ = run(s, tmp_path / "runs", factory=factory)
    assert out["status"] == "completed"
    agg_prompt = box[0].prompts["manager"][1]
    assert "lead_a" not in agg_prompt and "lead_b" not in agg_prompt and "worker#" not in agg_prompt
    marker = "[익명 참여자 의 출력]\n"
    assert marker in agg_prompt
    body_after = agg_prompt.split(marker, 1)[1].split("<<</NABLA-UNTRUSTED:", 1)[0].strip()
    assert len(body_after) <= 210, f"cap exceeded ({len(body_after)} chars): {body_after!r}"
    json_start = body_after.index("[")
    parsed_json = json.loads(body_after[json_start:])
    assert isinstance(parsed_json, list) and len(parsed_json) == 2
    assert isinstance(parsed_json[1], dict) and "result" in parsed_json[1]
    truncated = out["outcome"]["truncated"]
    assert any(t.get("edge") == "worker->manager" and t.get("cap") == 200 for t in truncated), truncated


def test_anonymous_structured_json_aggregation_with_non_shrinkable_list_payload_stays_valid_json_under_cap(tmp_path):
    """문자열이 아닌 긴 정수 리스트(`list(range(100))`)가 `cap=200` 을 넘겨도 유효한 JSON 과 상한 이내 본문을 유지한다."""
    list_worker_schema = {"result": "list"}
    s = team(
        [
            node("manager"),
            _j("lead_a", LEAD_SCHEMA),
            _j("lead_b", LEAD_SCHEMA),
            _j("worker", list_worker_schema, is_template=True),
            node("synth"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge(
                "worker", "manager", max_iterations=1,
                transfer={"mode": "relay", "payload": "structured_json", "cap": 200,
                          "visibility": {"source_identity": False}},
            ),
            edge("manager", "synth"),
        ],
        "synth",
        policy={"on_node_failure": "skip"},
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []
    box: list[_FanoutAdapter] = []

    class _ListPayloadAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid == "worker#lead_a#0":
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                return AdapterResult(text="", duration=0.0, ok=False, error=f"secret_err {nid}")
            if nid == "worker#lead_b#0":
                self.calls.append(nid)
                self.prompts.setdefault(nid, []).append(prompt)
                return AdapterResult(text=json.dumps({"result": list(range(100))}), duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = _ListPayloadAdapter(
            entry,
            leader_plans={
                "lead_a": [{"subtasks": ["t1"], "final_answer": ""}],
                "lead_b": [{"subtasks": ["t2"], "final_answer": ""}],
            },
        )
        box.append(a)
        return a

    out, _ = run(s, tmp_path / "runs", factory=factory)
    assert out["status"] == "completed"
    agg_prompt = box[0].prompts["manager"][1]
    assert "secret_err" not in agg_prompt and "lead_a" not in agg_prompt and "lead_b" not in agg_prompt
    marker = "[익명 참여자 의 출력]\n"
    assert marker in agg_prompt
    body_after = agg_prompt.split(marker, 1)[1].split("<<</NABLA-UNTRUSTED:", 1)[0].strip()
    assert len(body_after) <= 200, f"cap exceeded ({len(body_after)} chars): {body_after!r}"
    json_start = body_after.index("[")
    parsed_json = json.loads(body_after[json_start:])
    assert isinstance(parsed_json, list) and len(parsed_json) == 2
    assert parsed_json[0] is None
    assert isinstance(parsed_json[1], dict) and isinstance(parsed_json[1].get("result"), list)
    truncated = out["outcome"]["truncated"]
    assert any(t.get("edge") == "worker->manager" and t.get("cap") == 200 for t in truncated), truncated


def test_dispatch_resume_re_verifies_after_inner_retry_cancel_before_audit_rerun(tmp_path):
    """감독자 영역 내부 재시도(`audit -> worker`, `max_iterations=1`)에서 `worker` 2회차 완료 직후(재검증 전) 취소되면
    재개 시 예산을 다 썼더라도 낡은 1회차 `audit` 판정을 감독자에게 넘기지 않고 재검증을 수행한다."""
    mgr_schema = {"next": "worker|done", "reason": "str"}
    audit_schema = {"verdict": "pass|fail", "note": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            node("worker"),
            _j("audit", audit_schema),
            node("finish"),
        ],
        [
            edge("manager", "worker", condition="output.next == 'worker'"),
            edge("worker", "audit"),
            edge("audit", "worker", condition="output.verdict != 'pass'", max_iterations=1),
            edge("audit", "manager", max_iterations=2),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("audit", "finish"),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    class _DispatchRetryAdapter(_FanoutAdapter):
        def __init__(self, entry, *, audit_verdicts: list[str], mgr_plans: list[dict]):
            super().__init__(entry, leader_plans={"manager": mgr_plans})
            self._audit_verdicts = list(audit_verdicts)
            self._worker_n = 0

        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid == "worker":
                self._worker_n += 1
                self.calls.append("worker")
                self.prompts.setdefault("worker", []).append(prompt)
                return AdapterResult(text=f"WORK_V{self._worker_n}", duration=0.0, ok=True)
            if nid == "audit":
                self.calls.append("audit")
                self.prompts.setdefault("audit", []).append(prompt)
                verdict = self._audit_verdicts.pop(0) if self._audit_verdicts else "pass"
                return AdapterResult(
                    text=json.dumps({"verdict": verdict, "note": f"audited:{verdict}"}),
                    duration=0.0, ok=True,
                )
            return await super().call(prompt, node_spec, ws, **kw)

    async def _cancel_after_worker_retry():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if (ev_type == "node_end" and data.get("node") == "worker"
                    and data.get("status") == "ok" and data.get("iteration") == 2):
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _DispatchRetryAdapter(
                e,
                audit_verdicts=["fail", "pass"],
                mgr_plans=[{"next": "worker", "reason": "start"}, {"next": "done", "reason": "end"}],
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_cancel_after_worker_retry())
    assert out1 is not None and out1["status"] == "stopped"
    assert out1["loop_counts"].get("audit->worker") == 1

    box2: list[_DispatchRetryAdapter] = []

    def f2(entry):
        a = _DispatchRetryAdapter(
            entry,
            audit_verdicts=["pass"],
            mgr_plans=[{"next": "done", "reason": "verified"}],
        )
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed", out2
    assert "audit" in box2[0].calls, f"resume skipped re-verification: {box2[0].calls}"
    assert "audited:pass" in box2[0].prompts["manager"][0]
    assert "audited:fail" not in box2[0].prompts["manager"][0]
    assert box2[0].calls[-1] == "finish"


def test_dispatch_resume_preserves_verification_failed_when_inner_retry_exhausted_before_dispatch_loop(tmp_path):
    """내부 재시도(`audit -> worker`, `max_iterations=1`)가 상한 소진(`fail`)으로 끝난 뒤 `audit -> manager` 복귀
    직전에 취소돼도 재개(및 연쇄 취소 후 재개)가 `outcome.unresolved` 와 `verification_failed` 판정을 보존한다."""
    mgr_schema = {"next": "worker|done", "reason": "str"}
    audit_schema = {"verdict": "pass|fail", "note": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            node("worker"),
            _j("audit", audit_schema),
            node("finish"),
        ],
        [
            edge("manager", "worker", condition="output.next == 'worker'"),
            edge("worker", "audit"),
            edge("audit", "worker", condition="output.verdict != 'pass'", max_iterations=1),
            edge("audit", "manager", max_iterations=2),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("audit", "finish"),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    class _ExhaustAdapter(_FanoutAdapter):
        def __init__(self, entry, *, mgr_plans: list[dict]):
            super().__init__(entry, leader_plans={"manager": mgr_plans})

        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid == "audit":
                self.calls.append("audit")
                self.prompts.setdefault("audit", []).append(prompt)
                return AdapterResult(
                    text=json.dumps({"verdict": "fail", "note": "still failing"}),
                    duration=0.0, ok=True,
                )
            return await super().call(prompt, node_spec, ws, **kw)

    async def _cancel_at_dispatch_return():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "loop" and data.get("kind") == "dispatch":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _ExhaustAdapter(
                e, mgr_plans=[{"next": "worker", "reason": "try"}, {"next": "done", "reason": "stop"}],
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_cancel_at_dispatch_return())
    assert out1 is not None and out1["status"] == "stopped"
    assert any(u.get("edge") == "audit->worker" for u in out1["outcome"]["unresolved"])

    # 연쇄 재개 직후 `run_start` 에서 한 번 더 취소돼도 미해결 판정이 보존된다.
    async def _cancel_chained_at_run_start():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "run_start":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            resume_from=out1,
            event_cb=on_event,
            factory=lambda e: _ExhaustAdapter(e, mgr_plans=[{"next": "done", "reason": "stop"}]),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out_mid = asyncio.run(_cancel_chained_at_run_start())
    assert out_mid is not None and out_mid["status"] == "stopped"
    assert any(u.get("edge") == "audit->worker" for u in out_mid["outcome"]["unresolved"])

    box2: list[_ExhaustAdapter] = []

    def f2(entry):
        a = _ExhaustAdapter(entry, mgr_plans=[{"next": "done", "reason": "done"}])
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out_mid)
    assert box2[0].calls == ["manager", "finish"], box2[0].calls
    assert out2["status"] == "verification_failed", out2
    assert any(u.get("edge") == "audit->worker" for u in out2["outcome"]["unresolved"])


def test_full_payload_failure_note_respects_transfer_cap_strictly(tmp_path):
    """`payload: "full"` 실패 노드의 본문에 안내가 붙더라도 엣지 `cap` 을 1자도 넘기지 않는다."""
    s = team(
        [node("producer"), node("consumer")],
        [edge("producer", "consumer", transfer={"mode": "relay", "payload": "full", "cap": 200})],
        "consumer",
        policy={"on_node_failure": "skip"},
    )
    box: list[_FanoutAdapter] = []

    class _PartialFailAdapter(_FanoutAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            if nid == "producer":
                self.calls.append(nid)
                return AdapterResult(text="X" * 400, duration=0.0, ok=False, error="boom")
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        a = _PartialFailAdapter(entry, leader_plans={})
        box.append(a)
        return a

    out, _ = run(s, tmp_path / "runs", factory=factory)
    assert out["status"] == "completed"
    cp = box[0].prompts["consumer"][0]
    marker = "[producer 의 출력]\n"
    assert marker in cp
    body_after = cp.split(marker, 1)[1].split("<<</NABLA-UNTRUSTED:", 1)[0].strip()
    assert len(body_after) <= 200, f"cap exceeded ({len(body_after)} chars): {body_after!r}"
    assert any(t.get("edge") == "producer->consumer" and t.get("cap") == 200 for t in out["outcome"]["truncated"])


def test_dispatch_resume_preserves_verification_failed_after_supervisor_picks_done_and_finish_cancels(tmp_path):
    """내부 재시도 상한을 소진한 뒤 감독자가 `done` 을 선택하고 최종 노드 시작 시 취소돼도 재개가 `verification_failed` 와
    `outcome.unresolved` 를 보존한다."""
    mgr_schema = {"next": "worker|done", "reason": "str"}
    audit_schema = {"verdict": "pass|fail", "note": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            node("worker"),
            _j("audit", audit_schema),
            node("finish"),
        ],
        [
            edge("manager", "worker", condition="output.next == 'worker'"),
            edge("worker", "audit"),
            edge("audit", "worker", condition="output.verdict != 'pass'", max_iterations=1),
            edge("audit", "manager", max_iterations=2),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("audit", "finish"),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    class _DoneAfterExhaustAdapter(_FanoutAdapter):
        def __init__(self, entry, *, mgr_plans: list[dict]):
            super().__init__(entry, leader_plans={"manager": mgr_plans})

        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "audit":
                self.calls.append("audit")
                return AdapterResult(
                    text=json.dumps({"verdict": "fail", "note": "still failing"}),
                    duration=0.0, ok=True,
                )
            return await super().call(prompt, node_spec, ws, **kw)

    async def _cancel_at_finish_start():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "node_start" and data.get("node") == "finish":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _DoneAfterExhaustAdapter(
                e, mgr_plans=[{"next": "worker", "reason": "try"}, {"next": "done", "reason": "stop"}],
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_cancel_at_finish_start())
    assert out1 is not None and out1["status"] == "stopped"
    assert any(u.get("edge") == "audit->worker" for u in out1["outcome"]["unresolved"])

    box2: list[_DoneAfterExhaustAdapter] = []

    def f2(entry):
        a = _DoneAfterExhaustAdapter(entry, mgr_plans=[])
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert box2[0].calls == ["finish"], box2[0].calls
    assert out2["status"] == "verification_failed", out2
    assert any(u.get("edge") == "audit->worker" for u in out2["outcome"]["unresolved"])


def test_dispatch_resume_preserves_verification_failed_after_parse_error_skip_and_supervisor_done(tmp_path):
    """`on_node_failure: skip` 에서 판정자 `audit` 가 `parse_error` 로 끝나고 감독자가 `done` 을 선택한 뒤
    `finish` 시작 시 취소돼도 재개가 `verification_failed` 와 `outcome.unresolved` 를 보존한다."""
    mgr_schema = {"next": "worker|done", "reason": "str"}
    audit_schema = {"verdict": "pass|fail", "note": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            node("worker"),
            _j("audit", audit_schema),
            node("finish"),
        ],
        [
            edge("manager", "worker", condition="output.next == 'worker'"),
            edge("worker", "audit"),
            edge("audit", "worker", condition="output.verdict != 'pass'", max_iterations=1),
            edge("audit", "manager", max_iterations=2),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("audit", "finish"),
        ],
        "finish",
        policy={"on_node_failure": "skip"},
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    class _ParseErrAuditAdapter(_FanoutAdapter):
        def __init__(self, entry, *, mgr_plans: list[dict]):
            super().__init__(entry, leader_plans={"manager": mgr_plans})

        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "audit":
                self.calls.append("audit")
                return AdapterResult(text="not valid json at all", duration=0.0, ok=True)
            return await super().call(prompt, node_spec, ws, **kw)

    async def _cancel_at_finish_start():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "node_start" and data.get("node") == "finish":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _ParseErrAuditAdapter(
                e, mgr_plans=[{"next": "worker", "reason": "try"}, {"next": "done", "reason": "stop"}],
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_cancel_at_finish_start())
    assert out1 is not None and out1["status"] == "stopped"
    assert any(u.get("edge") == "audit->worker" for u in out1["outcome"]["unresolved"])

    box2: list[_ParseErrAuditAdapter] = []

    def f2(entry):
        a = _ParseErrAuditAdapter(entry, mgr_plans=[])
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert box2[0].calls == ["finish"], box2[0].calls
    assert out2["status"] == "verification_failed", out2
    assert any(u.get("edge") == "audit->worker" for u in out2["outcome"]["unresolved"])


@pytest.mark.parametrize("cancel_phase", ["after_approval", "mid_round"])
def test_escalation_checkpoint_preserves_out_of_scope_zero_worker_fanout_on_shared_template(
    tmp_path, cancel_phase,
):
    """공유 템플릿을 쓰는 두 리더 중 범위 밖 `lead_a` 가 워커 0개로 완료한 뒤 `lead_b` 의 에스컬레이션
    재시도를 승인하고 취소해도, 재개 시 `lead_a` 는 다시 호출되지 않는다(Round 28 P1 회귀)."""
    s = team(
        [
            node("lead_a", output_contract="structured_json", output_schema={"subtasks": "list"}),
            node("lead_b", output_contract="structured_json", output_schema={"subtasks": "list"}),
            node("worker", is_template=True),
            node("verifier_b", output_contract="structured_json", output_schema={"verdict": "pass|fail"}),
            node("finish"),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "verifier_b"),
            edge(
                "verifier_b", "lead_b",
                condition="output.verdict != 'pass'",
                max_iterations=2,
                escalation={"enabled": True, "max_consecutive_failures": 1},
            ),
            edge("verifier_b", "finish"),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    async def _run_and_cancel():
        task_holder: dict[str, asyncio.Task] = {}
        runner_holder: dict[str, Any] = {}
        lead_b_calls = 0

        async def on_event(ev_type, data):
            nonlocal lead_b_calls
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                assert runner_holder["runner"].resolve_human(
                    data["node"], True, "", ask_id=data["ask_id"], action="resume",
                )
                if cancel_phase == "after_approval":
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)
            elif cancel_phase == "mid_round" and ev_type == "node_end" and data.get("node") == "lead_b":
                lead_b_calls += 1
                if lead_b_calls == 2:
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "lead_a": [{"subtasks": []}],
                    "lead_b": [{"subtasks": ["b1"]}, {"subtasks": ["b2"]}],
                    "verifier_b": [{"verdict": "fail"}, {"verdict": "pass"}],
                },
            ),
        )
        runner_holder["runner"] = r
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_run_and_cancel())
    assert out1 is not None and out1["status"] == "stopped"
    esc_cp = out1.get("escalation_checkpoint") or {}
    # 범위 밖 `lead_a`(0-worker) 체크포인트와 예약 전 `lead_b` 체크포인트가 모두 보존된다.
    cp_leaders = {cp.get("leader") for cp in (esc_cp.get("spawn_checkpoints") or {}).values()}
    assert "lead_a" in cp_leaders, esc_cp
    assert "lead_b" in cp_leaders, esc_cp

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                # 재개 때 `lead_a` 가 잘못 다시 불리면 새 워커를 뱉어 즉시 드러난다.
                "lead_a": [{"subtasks": ["SHOULD_NOT_RUN"]}],
                "lead_b": [{"subtasks": ["b2"]}],
                "verifier_b": [{"verdict": "pass"}],
            },
        )
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed", out2
    assert "lead_a" not in box2[0].calls, box2[0].calls
    assert not any("lead_a" in c for c in box2[0].calls), box2[0].calls
    assert box2[0].calls[0] == "lead_b" and "verifier_b" in box2[0].calls and box2[0].calls[-1] == "finish"


def test_escalation_checkpoint_keeps_concurrent_sibling_workers_on_shared_template(tmp_path):
    """`lead_b` 의 예약 회차 진행 중 병렬 루프로 실행된 범위 밖 `lead_a` 의 공유 템플릿 워커도 체크포인트에 보존된다."""
    s = team(
        [
            node("lead_a", output_contract="structured_json", output_schema={"subtasks": "list"}),
            node("lead_b", output_contract="structured_json", output_schema={"subtasks": "list"}),
            node("worker", is_template=True),
            node("verifier_a", output_contract="structured_json", output_schema={"verdict": "pass|fail"}),
            node("verifier_b", output_contract="structured_json", output_schema={"verdict": "pass|fail"}),
            node("finish"),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_a", "verifier_a"),
            edge("lead_b", "verifier_b"),
            edge(
                "verifier_a", "lead_a",
                condition="output.verdict != 'pass'",
                max_iterations=2,
            ),
            edge(
                "verifier_b", "lead_b",
                condition="output.verdict != 'pass'",
                max_iterations=2,
                escalation={"enabled": True, "max_consecutive_failures": 1},
            ),
            edge("worker", "finish"),
            edge("verifier_a", "finish"),
            edge("verifier_b", "finish"),
        ],
        "finish",
        groups=[{"id": "verifiers", "nodes": ["verifier_a", "verifier_b"], "rounds": 1}],
        policy={"max_parallel": 4},
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    async def _run_concurrent_and_cancel():
        task_holder: dict[str, asyncio.Task] = {}
        runner_holder: dict[str, Any] = {}
        approved = asyncio.Event()
        lead_a_worker_v2_done = asyncio.Event()
        verifier_a_v2_done = asyncio.Event()

        class _OrderedAdapter(_FanoutAdapter):
            async def call(self, prompt, node_spec, ws, **kw):
                nid = node_spec["id"]
                if nid == "lead_a" and self.calls.count("lead_a") >= 1:
                    # `lead_a` 의 2회차 재작업은 `lead_b` 의 에스컬레이션 회차가 예약된 **뒤** 병렬로 실행한다.
                    await approved.wait()
                elif nid == "lead_b" and self.calls.count("lead_b") >= 1:
                    await lead_a_worker_v2_done.wait()
                    await verifier_a_v2_done.wait()
                    await asyncio.sleep(0.05)
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)
                return await super().call(prompt, node_spec, ws, **kw)

        async def on_event(ev_type, data):
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                assert runner_holder["runner"].resolve_human(
                    data["node"], True, "", ask_id=data["ask_id"], action="resume",
                )
                approved.set()
            elif (
                ev_type == "node_end"
                and str(data.get("node", "")).startswith("worker#lead_a")
                and data.get("iteration", 0) >= 2
            ):
                lead_a_worker_v2_done.set()
            elif ev_type == "node_end" and data.get("node") == "verifier_a" and data.get("iteration", 0) >= 2:
                verifier_a_v2_done.set()

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _OrderedAdapter(
                e,
                leader_plans={
                    "lead_a": [{"subtasks": ["a1"]}, {"subtasks": ["a2"]}],
                    "lead_b": [{"subtasks": ["b1"]}, {"subtasks": ["b2"]}],
                    "verifier_a": [{"verdict": "fail"}, {"verdict": "pass"}],
                    "verifier_b": [{"verdict": "fail"}, {"verdict": "pass"}],
                },
            ),
        )
        runner_holder["runner"] = r
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(asyncio.wait_for(_run_concurrent_and_cancel(), timeout=15))
    assert out1 is not None and out1["status"] == "stopped"
    esc_cp = out1.get("escalation_checkpoint") or {}
    esc_execs = esc_cp.get("node_executions", [])
    assert any(ex["node"] == "lead_a" and ex.get("iteration") == 2 for ex in esc_execs), esc_execs
    assert any(ex["node"].startswith("worker#lead_a") and ex.get("iteration") == 2 for ex in esc_execs), esc_execs
    assert any(ex["node"] == "verifier_a" and ex.get("iteration") == 2 for ex in esc_execs), esc_execs

    box2: list[_FanoutAdapter] = []

    def f2(entry):
        a = _FanoutAdapter(
            entry,
            leader_plans={
                "lead_a": [{"subtasks": ["SHOULD_NOT_RUN"]}],
                "lead_b": [{"subtasks": ["b2"]}],
                "verifier_a": [{"verdict": "fail"}],
                "verifier_b": [{"verdict": "pass"}],
            },
        )
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed", out2
    assert "lead_a" not in box2[0].calls, box2[0].calls
    assert "verifier_a" not in box2[0].calls, box2[0].calls
    assert not any("lead_a" in c for c in box2[0].calls), box2[0].calls
    assert "lead_b" in box2[0].calls and "verifier_b" in box2[0].calls and box2[0].calls[-1] == "finish"


def test_dispatch_chained_resume_preserves_zero_worker_fanout_and_leader_output_in_escalation_checkpoint(tmp_path):
    """감독자 영역의 0-worker 팬아웃 리더와 완료 출력이 에스컬레이션 체크포인트 연쇄 재개(`run_start` 취소)에서도 유실되지 않는다(Round 29 P1-1)."""
    mgr_schema = {"next": "lead|done", "reason": "str"}
    lead_schema = {"subtasks": "list", "summary": "str"}
    audit_schema = {"verdict": "pass|fail"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("lead", lead_schema),
            node("worker", is_template=True),
            _j("audit", audit_schema),
            node("finish"),
        ],
        [
            edge("manager", "lead", condition="output.next == 'lead'"),
            edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead", "audit"),
            edge(
                "audit", "lead",
                condition="output.verdict != 'pass'",
                max_iterations=2,
                escalation={"enabled": True, "max_consecutive_failures": 1},
            ),
            edge("audit", "manager", max_iterations=2),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("lead", "finish"),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    async def _run1_cancel_at_finish():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "node_start" and data.get("node") == "finish":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "manager": [{"next": "lead", "reason": "go"}, {"next": "done", "reason": "ok"}],
                    "lead": [{"subtasks": [], "summary": "ZERO_WORKER_LEADER_RESULT"}],
                    "audit": [{"verdict": "pass"}],
                },
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_run1_cancel_at_finish())
    assert out1 is not None and out1["status"] == "stopped"

    # 2차 실행: `run_start` 에서 즉시 취소 — 복원된 감독자 영역 리더와 0-worker 체크포인트가 에스컬레이션 체크포인트에 그대로 남아야 한다.
    async def _run2_cancel_at_run_start():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "run_start":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            resume_from=out1,
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(e, leader_plans={}),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out2 = asyncio.run(_run2_cancel_at_run_start())
    assert out2 is not None and out2["status"] == "stopped"
    esc2 = out2.get("escalation_checkpoint") or {}
    assert any(ex.get("node") == "lead" for ex in esc2.get("node_executions", [])), esc2
    assert any(cp.get("leader") == "lead" and cp.get("instances") == []
               for cp in (esc2.get("spawn_checkpoints") or {}).values()), esc2

    # 3차 실행: `finish` 만 호출되며 `lead` 의 완료 출력을 그대로 전달받는다.
    box3: list[_FanoutAdapter] = []

    def f3(entry):
        a = _FanoutAdapter(entry, leader_plans={})
        box3.append(a)
        return a

    out3, _ = run(s, tmp_path / "runs", factory=f3, resume_from=out2)
    assert out3["status"] == "completed", out3
    assert box3[0].calls == ["finish"], box3[0].calls
    assert "ZERO_WORKER_LEADER_RESULT" in box3[0].prompts["finish"][0]


@pytest.mark.parametrize("cancel_at", ["waiting", "approved_round"])
@pytest.mark.parametrize("with_post_audit", [False, True])
def test_dispatch_escalation_resume_does_not_duplicate_retry_body_or_reexecute_before_gate(
    tmp_path, cancel_at, with_post_audit,
):
    """감독자 영역 안 에스컬레이션(`waiting` 또는 승인된 `round`) 재개 시 선행 `lead -> worker -> audit` 본문을
    중복 실행하지 않고 대기 게이트 재개·예약 회차 1회만 수행한다(Round 29 P1-2 · Round 28 P2 회귀)."""
    mgr_schema = {"next": "lead|done", "reason": "str"}
    lead_schema = {"subtasks": "list"}
    audit_schema = {"verdict": "pass|fail", "note": "str"}
    nodes = [
        _j("manager", mgr_schema, dispatch=True),
        _j("lead", lead_schema),
        node("worker", is_template=True),
        _j("audit", audit_schema),
        node("finish"),
    ]
    edges = [
        edge("manager", "lead", condition="output.next == 'lead'"),
        edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
        edge("worker", "audit"),
        edge(
            "audit", "lead",
            condition="output.verdict != 'pass'",
            max_iterations=1,
            escalation={"enabled": True, "max_consecutive_failures": 1},
        ),
        edge("manager", "finish", condition="output.next == 'done'"),
    ]
    if with_post_audit:
        nodes.insert(-1, node("post_audit"))
        edges.extend([
            edge("audit", "post_audit"),
            edge("post_audit", "manager", max_iterations=2),
            edge("post_audit", "finish"),
        ])
    else:
        edges.extend([
            edge("audit", "manager", max_iterations=2),
            edge("audit", "finish"),
        ])
    s = team(nodes, edges, "finish")
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    async def _run1():
        task_holder: dict[str, asyncio.Task] = {}
        runner_holder: dict[str, Any] = {}

        async def on_event(ev_type, data):
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                if cancel_at == "approved_round":
                    assert runner_holder["runner"].resolve_human(
                        data["node"], True, "", ask_id=data["ask_id"], action="resume",
                    )
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "manager": [{"next": "lead", "reason": "start"}, {"next": "done", "reason": "end"}],
                    "lead": [{"subtasks": ["w1"]}, {"subtasks": ["w2"]}],
                    "audit": [{"verdict": "fail", "note": "first fail"}, {"verdict": "pass", "note": "ok"}],
                },
            ),
        )
        runner_holder["runner"] = r
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_run1())
    assert out1 is not None and out1["status"] == "stopped"

    box2: list[_FanoutAdapter] = []
    calls_before_gate: list[str] = []
    reopened_gates = 0

    async def _run2():
        runner_holder: dict[str, Any] = {}

        async def on_event(ev_type, data):
            nonlocal reopened_gates
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                reopened_gates += 1
                calls_before_gate.extend(box2[0].calls if box2 else [])
                assert runner_holder["runner"].resolve_human(
                    data["node"], True, "", ask_id=data["ask_id"], action="resume",
                )

        def f2(entry):
            a = _FanoutAdapter(
                entry,
                leader_plans={
                    "manager": [{"next": "done", "reason": "done"}],
                    "lead": [{"subtasks": ["w2"]}],
                    "audit": [{"verdict": "pass", "note": "passed on retry"}],
                },
            )
            box2.append(a)
            return a

        r = make_runner(s, tmp_path / "runs", resume_from=out1, event_cb=on_event, factory=f2)
        runner_holder["runner"] = r
        return await asyncio.wait_for(r.run(), timeout=15)

    out2 = asyncio.run(_run2())
    assert out2["status"] == "completed", out2
    if cancel_at == "waiting":
        assert reopened_gates == 1
        assert calls_before_gate == [], f"re-executed nodes before reopening gate: {calls_before_gate}"
    else:
        assert reopened_gates == 0
    expected_calls = ["lead", "worker#0", "audit"]
    if with_post_audit:
        expected_calls.append("post_audit")
    expected_calls.extend(["manager", "finish"])
    assert box2[0].calls == expected_calls, box2[0].calls


@pytest.mark.parametrize("mode", ["waiting_stop", "waiting_resume", "approved_round", "mid_round"])
@pytest.mark.parametrize("sib_fails_again", [True, False])
def test_dispatch_failed_sibling_fanout_does_not_reexecute_waiting_or_approved_escalation_path(
    tmp_path, mode, sib_fails_again,
):
    """같은 템플릿을 쓰는 형제 리더가 `on_node_failure: skip` 으로 실패했더라도,
    승인 대기·예약 회차 경로(`lead -> worker#lead -> audit`)는 게이트 전 재실행이나 본문 중복 실행 없이 이어진다(Round 30 P1 회귀)."""
    mgr_schema = {"next": "work|done", "reason": "str"}
    lead_schema = {"subtasks": "list"}
    audit_schema = {"verdict": "pass|fail", "note": "str"}
    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            _j("sib", lead_schema),
            _j("lead", lead_schema),
            node("worker", is_template=True),
            node("mid"),
            _j("audit", audit_schema),
            node("finish"),
        ],
        [
            edge("manager", "sib", condition="output.next == 'work'"),
            edge("manager", "lead", condition="output.next == 'work'"),
            edge("sib", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "mid"),
            edge("mid", "audit"),
            edge(
                "audit", "lead",
                condition="output.verdict != 'pass'",
                max_iterations=1,
                escalation={"enabled": True, "max_consecutive_failures": 1},
            ),
            edge("audit", "manager", max_iterations=2),
            edge("manager", "finish", condition="output.next == 'done'"),
            edge("audit", "finish"),
        ],
        "finish",
        policy={"on_node_failure": "skip"},
    )
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    async def _run1():
        task_holder: dict[str, asyncio.Task] = {}
        runner_holder: dict[str, Any] = {}
        lead_seen = 0

        async def on_event(ev_type, data):
            nonlocal lead_seen
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                if mode in ("approved_round", "mid_round"):
                    assert runner_holder["runner"].resolve_human(
                        data["node"], True, "", ask_id=data["ask_id"], action="resume",
                    )
                if mode in ("waiting_stop", "waiting_resume", "approved_round"):
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)
            elif mode == "mid_round" and ev_type == "node_end" and data.get("node") == "lead":
                lead_seen += 1
                if lead_seen == 2:
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "manager": [{"next": "work", "reason": "go"}, {"next": "done", "reason": "end"}],
                    "lead": [{"subtasks": ["l1"]}, {"subtasks": ["l2"]}],
                    "audit": [{"verdict": "fail", "note": "need fix"}, {"verdict": "pass", "note": "ok"}],
                },
                fail_nodes={"sib"},
            ),
        )
        runner_holder["runner"] = r
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_run1())
    assert out1 is not None and out1["status"] == "stopped"

    box2: list[_FanoutAdapter] = []
    calls_before_gate: list[str] = []
    reopened = 0

    async def _run2():
        runner_holder: dict[str, Any] = {}

        async def on_event(ev_type, data):
            nonlocal reopened
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                reopened += 1
                calls_before_gate.extend(box2[0].calls if box2 else [])
                if mode == "waiting_stop":
                    assert runner_holder["runner"].resolve_human(
                        data["node"], False, "stop here", ask_id=data["ask_id"], action="stop",
                    )
                else:
                    assert runner_holder["runner"].resolve_human(
                        data["node"], True, "", ask_id=data["ask_id"], action="resume",
                    )

        def f2(entry):
            a = _FanoutAdapter(
                entry,
                leader_plans={
                    "manager": [{"next": "done", "reason": "done"}],
                    "sib": [] if sib_fails_again else [{"subtasks": ["s2"]}],
                    "lead": [{"subtasks": ["l2"]}],
                    "audit": [{"verdict": "pass", "note": "passed"}],
                },
                fail_nodes={"sib"} if sib_fails_again else set(),
            )
            box2.append(a)
            return a

        r = make_runner(s, tmp_path / "runs", resume_from=out1, event_cb=on_event, factory=f2)
        runner_holder["runner"] = r
        return await asyncio.wait_for(r.run(), timeout=15)

    out2 = asyncio.run(_run2())
    lead_path = [c for c in box2[0].calls if c in ("lead", "mid", "audit") or c.startswith("worker#lead")]
    if mode == "waiting_stop":
        assert out2["status"] == "stopped" and out2["outcome"]["stopped_by_user"] is True
        assert reopened == 1
        assert [c for c in calls_before_gate if c in ("lead", "mid", "audit") or c.startswith("worker#lead")] == []
        assert lead_path == [], box2[0].calls
        assert any(u.get("edge") == "audit->lead" and u.get("escalated") for u in out2["outcome"]["unresolved"])
    else:
        assert out2["status"] == "completed", out2
        if mode == "waiting_resume":
            assert reopened == 1
            assert [c for c in calls_before_gate if c in ("lead", "mid", "audit") or c.startswith("worker#lead")] == []
        else:
            assert reopened == 0
        assert lead_path == ["lead", "worker#lead#0", "mid", "audit"], box2[0].calls
        assert box2[0].calls[-2:] == ["manager", "finish"], box2[0].calls


@pytest.mark.parametrize("mode", ["waiting_stop", "waiting_resume", "approved_round", "mid_round"])
@pytest.mark.parametrize("with_mid", [False, True])
def test_dispatch_chained_resume_after_sibling_fanout_recovery_preserves_pending_escalation_body(
    tmp_path, mode, with_mid,
):
    """1차 실행에서 실패한 형제 팬아웃이 2차 재개에서 복구된 뒤 다시 취소돼도, 3차 재개는 형제 워커의
    최신 실행 순서 때문에 에스컬레이션 본문(`lead -> worker#lead -> [mid ->] audit`)을 오래된 것으로
    무효화해 게이트 전 실행하거나 본문을 중복 실행하지 않는다(Round 31 P1 회귀)."""
    mgr_schema = {"next": "work|done", "reason": "str"}
    lead_schema = {"subtasks": "list"}
    audit_schema = {"verdict": "pass|fail", "note": "str"}
    nodes = [
        _j("manager", mgr_schema, dispatch=True),
        _j("sib", lead_schema),
        _j("lead", lead_schema),
        node("worker", is_template=True),
        _j("audit", audit_schema),
        node("finish"),
    ]
    edges = [
        edge("manager", "sib", condition="output.next == 'work'"),
        edge("manager", "lead", condition="output.next == 'work'"),
        edge("sib", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
        edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
        edge(
            "audit", "lead",
            condition="output.verdict != 'pass'",
            max_iterations=1,
            escalation={"enabled": True, "max_consecutive_failures": 1},
        ),
        edge("audit", "manager", max_iterations=2),
        edge("manager", "finish", condition="output.next == 'done'"),
        edge("audit", "finish"),
    ]
    if with_mid:
        nodes.insert(-2, node("mid"))
        edges.extend([edge("worker", "mid"), edge("mid", "audit")])
    else:
        edges.append(edge("worker", "audit"))
    s = team(nodes, edges, "finish", policy={"on_node_failure": "skip"})
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    # 1차 실행: `sib` 실패(`skip`), `lead -> worker#lead -> [mid ->] audit(fail)` 후 `waiting` 에서 취소.
    async def _run1():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "manager": [{"next": "work", "reason": "go"}, {"next": "done", "reason": "end"}],
                    "lead": [{"subtasks": ["l1"]}],
                    "audit": [{"verdict": "fail", "note": "need fix"}],
                },
                fail_nodes={"sib"},
            ),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_run1())
    assert out1 is not None and out1["status"] == "stopped"

    # 2차 실행: `sib -> worker#sib#0` 만 복구된 뒤 `waiting` · 승인 직후 · 회차 중간에서 다시 취소.
    async def _run2():
        task_holder: dict[str, asyncio.Task] = {}
        runner_holder: dict[str, Any] = {}

        async def on_event(ev_type, data):
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                if mode in ("approved_round", "mid_round"):
                    assert runner_holder["runner"].resolve_human(
                        data["node"], True, "", ask_id=data["ask_id"], action="resume",
                    )
                if mode in ("waiting_stop", "waiting_resume", "approved_round"):
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)
            elif mode == "mid_round" and ev_type == "node_end" and data.get("node") == "lead":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            resume_from=out1,
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "sib": [{"subtasks": ["s_recovered"]}],
                    "lead": [{"subtasks": ["l2"]}],
                    "audit": [{"verdict": "pass", "note": "ok"}],
                },
            ),
        )
        runner_holder["runner"] = r
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out2 = asyncio.run(_run2())
    assert out2 is not None and out2["status"] == "stopped"

    # 3차 실행: `sib`·`lead`·`[mid]`·`audit` 가 모두 복원돼 게이트 전 호출 0회, 승인 본문 정확히 1회만 실행된다.
    box3: list[_FanoutAdapter] = []
    calls_before_gate: list[str] = []
    reopened = 0

    async def _run3():
        runner_holder: dict[str, Any] = {}

        async def on_event(ev_type, data):
            nonlocal reopened
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                reopened += 1
                calls_before_gate.extend(box3[0].calls if box3 else [])
                if mode == "waiting_stop":
                    assert runner_holder["runner"].resolve_human(
                        data["node"], False, "stop now", ask_id=data["ask_id"], action="stop",
                    )
                else:
                    assert runner_holder["runner"].resolve_human(
                        data["node"], True, "", ask_id=data["ask_id"], action="resume",
                    )

        def f3(entry):
            a = _FanoutAdapter(
                entry,
                leader_plans={
                    "manager": [{"next": "done", "reason": "done"}],
                    "sib": [{"subtasks": ["SHOULD_NOT_RUN"]}],
                    "lead": [{"subtasks": ["l2"]}],
                    "audit": [{"verdict": "pass", "note": "passed"}],
                },
            )
            box3.append(a)
            return a

        r = make_runner(s, tmp_path / "runs", resume_from=out2, event_cb=on_event, factory=f3)
        runner_holder["runner"] = r
        return await asyncio.wait_for(r.run(), timeout=15)

    out3 = asyncio.run(_run3())
    if mode == "waiting_stop":
        assert out3["status"] == "stopped" and out3["outcome"]["stopped_by_user"] is True
        assert reopened == 1
        assert calls_before_gate == [], calls_before_gate
        assert (box3[0].calls if box3 else []) == []
        assert out3["totals"]["calls"] == 0
        assert any(u.get("edge") == "audit->lead" and u.get("escalated") for u in out3["outcome"]["unresolved"])
    else:
        assert out3["status"] == "completed", out3
        if mode == "waiting_resume":
            assert reopened == 1
            assert calls_before_gate == [], calls_before_gate
        else:
            assert reopened == 0
        expected = ["lead", "worker#lead#0"] + (["mid"] if with_mid else []) + ["audit", "manager", "finish"]
        assert box3[0].calls == expected, box3[0].calls


@pytest.mark.parametrize("mode", ["waiting_stop", "waiting_resume", "approved_round", "mid_round"])
@pytest.mark.parametrize("with_mid", [False, True])
@pytest.mark.parametrize("cancel_after_sib_recovery", [False, True])
def test_top_level_chained_resume_after_sibling_failure_preserves_pending_escalation_body(
    tmp_path, mode, with_mid, cancel_after_sib_recovery,
):
    """최상위 그래프(비-감독자)에서 형제 리더 `sib` 가 `on_node_failure: skip` 으로 실패한 뒤
    재개(및 형제 복구 직후 취소한 3차 연쇄 재개)에서 대기·예약 중인 에스컬레이션 본문이
    게이트 전 호출되거나 중복 실행되지 않는다(Round 32 P1 회귀)."""
    lead_schema = {"subtasks": "list"}
    audit_schema = {"verdict": "pass|fail", "note": "str"}
    nodes = [
        _j("sib", lead_schema),
        _j("lead", lead_schema),
        node("worker", is_template=True),
        _j("audit", audit_schema),
        node("finish"),
    ]
    edges = [
        edge("sib", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
        edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
        edge(
            "audit", "lead",
            condition="output.verdict != 'pass'",
            max_iterations=1,
            escalation={"enabled": True, "max_consecutive_failures": 1},
        ),
        edge("audit", "finish"),
    ]
    if with_mid:
        nodes.insert(-2, node("mid"))
        edges.extend([edge("worker", "mid"), edge("mid", "audit")])
    else:
        edges.append(edge("worker", "audit"))
    s = team(nodes, edges, "finish", policy={"on_node_failure": "skip"})
    assert validate_structure(s, registry_dir=REGISTRY).errors == []

    # 1차 실행: `sib` 실패(`skip`), `lead -> worker#lead -> [mid ->] audit(fail)` 후 취소.
    async def _run1():
        task_holder: dict[str, asyncio.Task] = {}
        runner_holder: dict[str, Any] = {}
        lead_seen = 0

        async def on_event(ev_type, data):
            nonlocal lead_seen
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                if not cancel_after_sib_recovery and mode in ("approved_round", "mid_round"):
                    assert runner_holder["runner"].resolve_human(
                        data["node"], True, "", ask_id=data["ask_id"], action="resume",
                    )
                if cancel_after_sib_recovery or mode != "mid_round":
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)
            elif not cancel_after_sib_recovery and mode == "mid_round" and ev_type == "node_end" and data.get("node") == "lead":
                lead_seen += 1
                if lead_seen == 2:
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _FanoutAdapter(
                e,
                leader_plans={
                    "lead": [{"subtasks": ["l1"]}, {"subtasks": ["l2"]}],
                    "audit": [{"verdict": "fail", "note": "need fix"}, {"verdict": "pass", "note": "ok"}],
                },
                fail_nodes={"sib"},
            ),
        )
        runner_holder["runner"] = r
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    prev = asyncio.run(_run1())
    assert prev is not None and prev["status"] == "stopped"

    if cancel_after_sib_recovery:
        # 2차 실행: 형제 `sib -> worker#sib#0` 복구 직후(또는 승인·회차 중간) 취소.
        async def _run2():
            task_holder: dict[str, asyncio.Task] = {}
            runner_holder: dict[str, Any] = {}

            async def on_event(ev_type, data):
                if ev_type == "node_end" and data.get("node") == "worker#sib#0" and mode in ("waiting_stop", "waiting_resume"):
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)
                elif ev_type == "approval_required" and data.get("kind") == "escalation":
                    if mode in ("approved_round", "mid_round"):
                        assert runner_holder["runner"].resolve_human(
                            data["node"], True, "", ask_id=data["ask_id"], action="resume",
                        )
                    if mode == "approved_round":
                        task_holder["task"].cancel()
                        await asyncio.sleep(0)
                elif mode == "mid_round" and ev_type == "node_end" and data.get("node") == "lead":
                    task_holder["task"].cancel()
                    await asyncio.sleep(0)

            r = make_runner(
                s, tmp_path / "runs",
                resume_from=prev,
                event_cb=on_event,
                factory=lambda e: _FanoutAdapter(
                    e,
                    leader_plans={
                        "sib": [{"subtasks": ["s_recovered"]}],
                        "lead": [{"subtasks": ["l2"]}],
                        "audit": [{"verdict": "pass", "note": "ok"}],
                    },
                ),
            )
            runner_holder["runner"] = r
            t = asyncio.create_task(r.run())
            task_holder["task"] = t
            with pytest.raises(asyncio.CancelledError):
                await t
            return r.final_result

        prev = asyncio.run(_run2())
        assert prev is not None and prev["status"] == "stopped"

    box_final: list[_FanoutAdapter] = []
    calls_before_gate: list[str] = []
    reopened = 0

    async def _run_final():
        runner_holder: dict[str, Any] = {}

        async def on_event(ev_type, data):
            nonlocal reopened
            if ev_type == "approval_required" and data.get("kind") == "escalation":
                reopened += 1
                calls_before_gate.extend(box_final[0].calls if box_final else [])
                if mode == "waiting_stop":
                    assert runner_holder["runner"].resolve_human(
                        data["node"], False, "stop now", ask_id=data["ask_id"], action="stop",
                    )
                else:
                    assert runner_holder["runner"].resolve_human(
                        data["node"], True, "", ask_id=data["ask_id"], action="resume",
                    )

        def f_final(entry):
            a = _FanoutAdapter(
                entry,
                leader_plans={
                    "sib": [{"subtasks": ["s_final"]}],
                    "lead": [{"subtasks": ["l2"]}],
                    "audit": [{"verdict": "pass", "note": "passed"}],
                },
            )
            box_final.append(a)
            return a

        r = make_runner(s, tmp_path / "runs", resume_from=prev, event_cb=on_event, factory=f_final)
        runner_holder["runner"] = r
        return await asyncio.wait_for(r.run(), timeout=15)

    out_final = asyncio.run(_run_final())
    calls = box_final[0].calls if box_final else []
    body_calls = [c for c in calls if c in ("lead", "mid", "audit") or c.startswith("worker#lead")]
    body_before_gate = [c for c in calls_before_gate if c in ("lead", "mid", "audit") or c.startswith("worker#lead")]
    if mode == "waiting_stop":
        assert out_final["status"] == "stopped" and out_final["outcome"]["stopped_by_user"] is True
        assert reopened == 1
        assert body_before_gate == [], calls_before_gate
        assert body_calls == [], calls
        assert any(u.get("edge") == "audit->lead" and u.get("escalated") for u in out_final["outcome"]["unresolved"])
    else:
        assert out_final["status"] == "completed", out_final
        if mode == "waiting_resume":
            assert reopened == 1
            assert body_before_gate == [], calls_before_gate
        else:
            assert reopened == 0
        expected_body = ["lead", "worker#lead#0"] + (["mid"] if with_mid else []) + ["audit"]
        assert body_calls == expected_body, calls
        assert calls[-1] == "finish", calls

"""`nabla_orchestration` 노드 스킬 금지 검증(S2) 및 5가지 오케스트레이션 mock 시나리오(S3) 시험(OR6 · D174 · PRD §8 S2·S3).

검증 항목:
- S2: 팀 노드의 `skills` 또는 평탄화된 `agent_skills`(및 `agent_ref` 로스터 스킬)에 `nabla_orchestration` 이나 `nabla_orchestration.md` 를 붙이면 `validate_structure` 가 ERROR 를 낸다.
- S3: 고정된 `recommend_route` 결과를 돌려주는 가짜 MCP 도구 하네스 위에서 안내서(`nabla_orchestration`) 규칙을 따르는 조정기 실행이 다섯 시나리오(단일 `single` · 독립 조각 쪼개기 · 실패 뒤 `max` · 서로 보지 않는 교차 제작사 검토 · 저장 팀 `team`)마다 기대한 도구 호출 순서와 불변식을 정확히 지킨다.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from _paths import REPO_ROOT
from _optional import needs_seed_roster
from backend import guides
from backend.schema.validator import validate_structure


def _minimal_structure(**node_overrides: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": "worker",
        "kind": "agent",
        "role_prompt": "Implement the requested change.",
        "model": {"id": "codex"},
        "position": {"x": 0, "y": 0},
    }
    node.update(node_overrides)
    return {
        "meta": {"id": "team_test", "name": "Test Team", "status": "draft"},
        "graph": {
            "nodes": [node],
            "edges": [],
            "final_output": "worker",
        },
        "policy": {"workspace": "none"},
    }


# ── S2: 노드 skills · agent_skills 에 nabla_orchestration 부착 시 ERROR ───────────────────


def test_validator_rejects_nabla_orchestration_in_node_skills_and_agent_skills(tmp_path: Path):
    reg = tmp_path / "registry"
    shutil.copytree(REPO_ROOT / "registry", reg)
    # 설령 누군가 registry/skills/ 아래에 동명 파일을 만들었더라도 노드 부착은 무조건 ERROR 여야 한다
    skills_dir = reg / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    (skills_dir / "nabla_orchestration.md").write_text("# Skill: fake\n", encoding="utf-8")

    for skill_name in ("nabla_orchestration", "nabla_orchestration.md"):
        res_node = validate_structure(_minimal_structure(skills=[skill_name]), registry_dir=reg)
        assert not res_node.valid
        assert any("nabla_orchestration" in err and "skills" in err for err in res_node.errors), res_node.errors

        res_agent = validate_structure(_minimal_structure(agent_skills=[skill_name]), registry_dir=reg)
        assert not res_agent.valid
        assert any("nabla_orchestration" in err and "agent_skills" in err for err in res_agent.errors), res_agent.errors


@needs_seed_roster
def test_validator_rejects_nabla_orchestration_inherited_from_agent_ref_roster(tmp_path: Path):
    reg = tmp_path / "registry"
    shutil.copytree(REPO_ROOT / "registry", reg)
    roster_file = reg / "roster" / "codex.json"
    doc = json.loads(roster_file.read_text(encoding="utf-8"))
    doc.setdefault("harness", {})["skills"] = ["nabla_orchestration"]
    roster_file.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    struct = _minimal_structure(agent_ref="codex")
    struct["graph"]["nodes"][0].pop("model", None)
    res = validate_structure(struct, registry_dir=reg)
    assert not res.valid
    assert any("nabla_orchestration" in err and "agent_skills" in err for err in res.errors), res.errors


# ── S3: 고정된 recommend_route 결과를 주는 5개 mock 시나리오 ───────────────────────────────


class FakeOrchestrationHarness:
    """`nabla_orchestration` 커널의 9단계 규칙을 검증하기 위한 가짜 MCP 도구 하네스."""

    def __init__(self, routes: dict[str, dict[str, Any]], task_sequences: dict[str, list[dict[str, Any]]]):
        self.routes = routes
        self.task_sequences = task_sequences
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._poll_Cursor: dict[str, int] = {}
        self._task_counter = 0
        self._plan_to_task_key: dict[str, str] = {}

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, dict(args)))
        if tool == "get_guide":
            return guides.read_guide(
                name=args.get("name", "orchestration"),
                reference=args.get("reference"),
            )
        if tool == "recommend_route":
            key = args.get("review_of") and f"{args['task_kind']}:review_of={args['review_of']}" or args["task_kind"]
            return self.routes[key]
        if tool == "delegate_task":
            self._task_counter += 1
            task_id = f"tsk_{self._task_counter:04d}"
            plan_key = args.get("member") and f"{args['plan_id']}:{args['member']}" or str(args.get("plan_id") or args.get("team_id"))
            self._plan_to_task_key[task_id] = plan_key
            self._poll_Cursor[task_id] = 0
            return {
                "task_id": task_id,
                "request_id": args["request_id"],
                "status": "running",
                "plan_id": args.get("plan_id"),
            }
        if tool == "get_task":
            task_id = args["task_id"]
            plan_key = self._plan_to_task_key[task_id]
            seq = self.task_sequences[plan_key]
            idx = min(self._poll_Cursor[task_id], len(seq) - 1)
            self._poll_Cursor[task_id] += 1
            return {"task_id": task_id, **seq[idx]}
        raise AssertionError(f"Unexpected tool call: {tool}")


class GuideCompliantCoordinator:
    """`backend/guides/orchestration/kernel.md` 의 9단계 규칙을 그대로 실행하는 참조 조정기."""

    def __init__(self, harness: FakeOrchestrationHarness):
        self.h = harness

    def bootstrap_kernel(self) -> dict[str, Any]:
        return self.h.call("get_guide", {"name": "orchestration"})

    def run_single(self, spec: dict[str, Any]) -> dict[str, Any]:
        self.bootstrap_kernel()
        route = self.h.call(
            "recommend_route",
            {"task_kind": spec["task_kind"], "needs": spec["needs"], "prefer": "quality"},
        )
        single_plan = route["modes"]["single"]
        if not single_plan.get("auto_pick"):
            return {"action": "ask_human", "reason": "single auto_pick is false"}
        delegated = self.h.call(
            "delegate_task",
            {
                "request_id": spec["request_id"],
                "plan_id": single_plan["plan_id"],
                "task": spec["task"],
                "completion_criteria": spec["completion_criteria"],
                "permission": spec["needs"].get("permission", "plan"),
            },
        )
        task_id = delegated["task_id"]
        while True:
            state = self.h.call("get_task", {"task_id": task_id})
            if state["status"] in ("running", "waiting"):
                continue
            break
        # 9단계: 요청값이 아니라 get_task 의 execution 기록에 남은 실효값으로 보고한다
        return {
            "status": state["status"],
            "reported_execution": state["execution"],
            "result": state.get("result"),
        }

    def run_split_independent(self, specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.bootstrap_kernel()
        routes = [
            self.h.call("recommend_route", {"task_kind": s["task_kind"], "needs": s["needs"]})
            for s in specs
        ]
        # 4단계: 독립 조각은 첫 결과를 기다리기 전에 전부 먼저 맡긴다
        task_ids: list[str] = []
        for s, r in zip(specs, routes):
            plan_id = r["modes"]["single"]["plan_id"]
            d = self.h.call(
                "delegate_task",
                {
                    "request_id": s["request_id"],
                    "plan_id": plan_id,
                    "task": s["task"],
                    "completion_criteria": s["completion_criteria"],
                },
            )
            task_ids.append(d["task_id"])

        results: list[dict[str, Any]] = []
        for tid in task_ids:
            while True:
                st = self.h.call("get_task", {"task_id": tid})
                # 6단계: 사람을 기다리는 상태(waiting)는 건강한 것이므로 cancel_task 를 부르지 않고 기다린다
                if st["status"] in ("running", "waiting"):
                    continue
                results.append(st)
                break
        return results

    def run_with_max_escalation_on_failure(self, spec: dict[str, Any]) -> dict[str, Any]:
        self.bootstrap_kernel()
        route = self.h.call("recommend_route", {"task_kind": spec["task_kind"], "needs": spec["needs"]})
        single_plan = route["modes"]["single"]
        d1 = self.h.call(
            "delegate_task",
            {
                "request_id": spec["request_id"],
                "plan_id": single_plan["plan_id"],
                "task": spec["task"],
                "completion_criteria": spec["completion_criteria"],
            },
        )
        st1 = self.h.call("get_task", {"task_id": d1["task_id"]})
        while st1["status"] in ("running", "waiting"):
            st1 = self.h.call("get_task", {"task_id": d1["task_id"]})

        # 8단계: 양성 증거(failed)가 있고 max 계획의 auto_pick 이 참일 때만 한 번 max 로 올린다
        if st1["status"] == "failed":
            max_plan = route["modes"]["max"]
            if not max_plan.get("auto_pick"):
                return {"action": "ask_human", "reason": "max auto_pick is false after failure"}
            d2 = self.h.call(
                "delegate_task",
                {
                    "request_id": f"{spec['request_id']}-max",
                    "plan_id": max_plan["plan_id"],
                    "task": spec["task"],
                    "completion_criteria": spec["completion_criteria"],
                },
            )
            st2 = self.h.call("get_task", {"task_id": d2["task_id"]})
            while st2["status"] in ("running", "waiting"):
                st2 = self.h.call("get_task", {"task_id": d2["task_id"]})
            return {"status": st2["status"], "reported_execution": st2["execution"]}
        return {"status": st1["status"], "reported_execution": st1["execution"]}

    def run_cross_maker_review(self, spec: dict[str, Any]) -> dict[str, Any]:
        self.bootstrap_kernel()
        author_route = self.h.call("recommend_route", {"task_kind": spec["task_kind"], "needs": spec["needs"]})
        author_plan = author_route["modes"]["single"]
        d_author = self.h.call(
            "delegate_task",
            {
                "request_id": spec["request_id"],
                "plan_id": author_plan["plan_id"],
                "task": spec["task"],
                "completion_criteria": spec["completion_criteria"],
                "permission": "edits",
            },
        )
        st_author = self.h.call("get_task", {"task_id": d_author["task_id"]})
        author_agent = st_author["execution"]["agent_id"]

        # 7단계: 작성자와 다른 제작사에게 검증을 맡긴다 (review_of=author_agent, permission="plan")
        review_route = self.h.call(
            "recommend_route",
            {
                "task_kind": "verification",
                "review_of": author_agent,
                "needs": {"files": True, "exact_answer": True, "permission": "plan"},
            },
        )
        review_plan = review_route["modes"]["single"]
        d_review = self.h.call(
            "delegate_task",
            {
                "request_id": f"{spec['request_id']}-review",
                "plan_id": review_plan["plan_id"],
                "task": f"Verify changes from {author_agent}",
                "completion_criteria": spec["completion_criteria"],
                "permission": "plan",
            },
        )
        st_review = self.h.call("get_task", {"task_id": d_review["task_id"]})
        return {
            "author_execution": st_author["execution"],
            "reviewer_execution": st_review["execution"],
            "synthesis": st_review["result"],
        }

    def run_team_mode(self, spec: dict[str, Any]) -> dict[str, Any]:
        self.bootstrap_kernel()
        route = self.h.call("recommend_route", {"task_kind": spec["task_kind"], "needs": spec["needs"]})
        team_plan = route["modes"]["team"]
        teams = team_plan.get("teams") or []
        if not team_plan.get("auto_pick") or not teams:
            # 맞는 저장 팀이 없으면 스스로 팀 JSON 을 짓지 않고 사람에게 Del 을 안내한다
            return {"action": "ask_human_for_del", "reason": "no pinned team available"}
        chosen_team = teams[0]["team_id"]
        d_team = self.h.call(
            "delegate_task",
            {
                "request_id": spec["request_id"],
                "plan_id": team_plan["plan_id"],
                "team_id": chosen_team,
                "task": spec["task"],
                "completion_criteria": spec["completion_criteria"],
            },
        )
        st_team = self.h.call("get_task", {"task_id": d_team["task_id"]})
        return {"status": st_team["status"], "team_id": chosen_team, "reported_execution": st_team["execution"]}


def test_scenario_1_single_mode_and_effective_execution_reporting():
    routes = {
        "coding": {
            "route_id": "rte_s1",
            "tier": "measured",
            "auto_pick": True,
            "modes": {
                "single": {
                    "plan_id": "rte_s1.single",
                    "auto_pick": True,
                    "agent_id": "codex",
                    "submodel": "gpt-5.4",
                    "effort": "high",
                }
            },
        }
    }
    sequences = {
        "rte_s1.single": [
            {"status": "running"},
            {
                "status": "completed",
                "result": "Implemented parser fix",
                "not_independently_verified": True,
                # 실행 중 폴백 등으로 실제 돈 서브모델·강도가 요청값과 다를 때도 실효값을 그대로 보고해야 한다
                "execution": {
                    "agent_id": "codex",
                    "model": "codex",
                    "submodel": "gpt-6.1-sol",
                    "effort": "xhigh",
                    "fanout": "off",
                },
            },
        ]
    }
    harness = FakeOrchestrationHarness(routes, sequences)
    coord = GuideCompliantCoordinator(harness)
    out = coord.run_single(
        {
            "request_id": "req-s1",
            "task_kind": "coding",
            "needs": {"files": True, "permission": "edits"},
            "task": "target: parser.py | change: fix EOF | constraints: no new deps | owner: worker | criteria: pytest",
            "completion_criteria": ["pytest tests/test_parser.py passes"],
        }
    )
    assert [name for name, _ in harness.calls] == [
        "get_guide",
        "recommend_route",
        "delegate_task",
        "get_task",
        "get_task",
    ]
    assert out["reported_execution"]["submodel"] == "gpt-6.1-sol"
    assert out["reported_execution"]["effort"] == "xhigh"
    assert out["reported_execution"]["fanout"] == "off"


def test_scenario_2_split_independent_subtasks_dispatched_before_waiting_and_waiting_gate_respected():
    routes = {
        "coding": {
            "route_id": "rte_code",
            "modes": {"single": {"plan_id": "rte_code.single", "auto_pick": True}},
        },
        "writing": {
            "route_id": "rte_docs",
            "modes": {"single": {"plan_id": "rte_docs.single", "auto_pick": True}},
        },
    }
    sequences = {
        "rte_code.single": [
            {"status": "waiting"},  # 사람의 승인을 기다리는 건강한 게이트 — cancel 하지 않고 대기
            {
                "status": "completed",
                "result": "Code updated",
                "execution": {"agent_id": "codex", "submodel": "gpt-6.1-sol", "effort": "high", "fanout": "off"},
            },
        ],
        "rte_docs.single": [
            {
                "status": "completed",
                "result": "Docs updated",
                "execution": {"agent_id": "claude", "submodel": "claude-sonnet-4-6", "effort": "medium", "fanout": "off"},
            },
        ],
    }
    harness = FakeOrchestrationHarness(routes, sequences)
    coord = GuideCompliantCoordinator(harness)
    results = coord.run_split_independent(
        [
            {
                "request_id": "req-split-1",
                "task_kind": "coding",
                "needs": {"files": True, "permission": "edits"},
                "task": "Update module A",
                "completion_criteria": ["module A unit tests green"],
            },
            {
                "request_id": "req-split-2",
                "task_kind": "writing",
                "needs": {"files": True, "permission": "edits"},
                "task": "Update guide B",
                "completion_criteria": ["docs hygiene green"],
            },
        ]
    )
    tool_order = [name for name, _ in harness.calls]
    # 두 개의 delegate_task 가 첫 번째 get_task 보다 반드시 먼저 호출되어야 한다
    first_get_idx = tool_order.index("get_task")
    delegate_indices = [i for i, name in enumerate(tool_order) if name == "delegate_task"]
    assert len(delegate_indices) == 2
    assert all(idx < first_get_idx for idx in delegate_indices)
    assert "cancel_task" not in tool_order
    assert [r["status"] for r in results] == ["completed", "completed"]


def test_scenario_3_max_escalation_after_positive_failure_evidence():
    routes = {
        "coding": {
            "route_id": "rte_m1",
            "modes": {
                "single": {"plan_id": "rte_m1.single", "auto_pick": True, "effort": "high"},
                "max": {"plan_id": "rte_m1.max", "auto_pick": True, "effort": "xhigh"},
            },
        }
    }
    sequences = {
        "rte_m1.single": [
            {
                "status": "failed",
                "error": "test assertion failed",
                "execution": {"agent_id": "codex", "submodel": "gpt-6.1-sol", "effort": "high", "fanout": "off"},
            }
        ],
        "rte_m1.max": [
            {
                "status": "completed",
                "result": "Fixed complex race condition",
                "execution": {"agent_id": "codex", "submodel": "gpt-6.1-sol", "effort": "xhigh", "fanout": "off"},
            }
        ],
    }
    harness = FakeOrchestrationHarness(routes, sequences)
    coord = GuideCompliantCoordinator(harness)
    out = coord.run_with_max_escalation_on_failure(
        {
            "request_id": "req-m1",
            "task_kind": "coding",
            "needs": {"files": True, "permission": "edits"},
            "task": "Fix race condition",
            "completion_criteria": ["race test passes"],
        }
    )
    assert [name for name, _ in harness.calls] == [
        "get_guide",
        "recommend_route",
        "delegate_task",
        "get_task",
        "delegate_task",
        "get_task",
    ]
    delegated_plans = [args["plan_id"] for name, args in harness.calls if name == "delegate_task"]
    assert delegated_plans == ["rte_m1.single", "rte_m1.max"]
    assert out["status"] == "completed"
    assert out["reported_execution"]["effort"] == "xhigh"


def test_scenario_4_cross_maker_independent_review():
    routes = {
        "coding": {
            "route_id": "rte_author",
            "modes": {
                "single": {"plan_id": "rte_author.single", "auto_pick": True, "agent_id": "codex"},
            },
        },
        "verification:review_of=codex": {
            "route_id": "rte_review",
            "modes": {
                "single": {"plan_id": "rte_review.single", "auto_pick": True, "agent_id": "claude"},
            },
        },
    }
    sequences = {
        "rte_author.single": [
            {
                "status": "completed",
                "result": "Added endpoint",
                "not_independently_verified": True,
                "execution": {"agent_id": "codex", "family": "openai", "submodel": "gpt-6.1-sol", "effort": "high"},
            }
        ],
        "rte_review.single": [
            {
                "status": "completed",
                "result": "Verdict: clean — verified schema and auth boundary.",
                "execution": {"agent_id": "claude", "family": "anthropic", "submodel": "claude-opus-4-6", "effort": "high"},
            }
        ],
    }
    harness = FakeOrchestrationHarness(routes, sequences)
    coord = GuideCompliantCoordinator(harness)
    out = coord.run_cross_maker_review(
        {
            "request_id": "req-rev",
            "task_kind": "coding",
            "needs": {"files": True, "permission": "edits"},
            "task": "Implement route endpoint",
            "completion_criteria": ["endpoint tests green"],
        }
    )
    assert [name for name, _ in harness.calls] == [
        "get_guide",
        "recommend_route",
        "delegate_task",
        "get_task",
        "recommend_route",
        "delegate_task",
        "get_task",
    ]
    second_route_args = harness.calls[4][1]
    assert second_route_args["task_kind"] == "verification"
    assert second_route_args["review_of"] == "codex"
    review_delegate_args = harness.calls[5][1]
    assert review_delegate_args["permission"] == "plan"
    assert out["author_execution"]["family"] != out["reviewer_execution"]["family"]


def test_scenario_5_team_mode_delegates_saved_team_or_refers_to_del():
    routes_with_team = {
        "coding": {
            "route_id": "rte_team",
            "modes": {
                "team": {
                    "plan_id": "rte_team.team",
                    "auto_pick": True,
                    "teams": [{"team_id": "code_review_team", "name": "Code & Review Team"}],
                }
            },
        }
    }
    sequences = {
        "rte_team.team": [
            {
                "status": "completed",
                "result": "Team run finished",
                "execution": {"team_id": "code_review_team", "status": "completed"},
            }
        ]
    }
    harness = FakeOrchestrationHarness(routes_with_team, sequences)
    coord = GuideCompliantCoordinator(harness)
    out = coord.run_team_mode(
        {
            "request_id": "req-team-1",
            "task_kind": "coding",
            "needs": {"files": True},
            "task": "Run full feature pipeline",
            "completion_criteria": ["all team nodes pass"],
        }
    )
    assert [name for name, _ in harness.calls] == [
        "get_guide",
        "recommend_route",
        "delegate_task",
        "get_task",
    ]
    delegate_args = harness.calls[2][1]
    assert delegate_args["plan_id"] == "rte_team.team"
    assert delegate_args["team_id"] == "code_review_team"
    assert out["team_id"] == "code_review_team"

    # 저장된 팀이 없을 때는 팀 JSON 을 지어내지 않고 Del 에게 안내한다
    routes_no_team = {
        "coding": {
            "route_id": "rte_noteam",
            "modes": {"team": {"plan_id": "rte_noteam.team", "auto_pick": False, "teams": []}},
        }
    }
    harness2 = FakeOrchestrationHarness(routes_no_team, {})
    coord2 = GuideCompliantCoordinator(harness2)
    out2 = coord2.run_team_mode(
        {
            "request_id": "req-team-2",
            "task_kind": "coding",
            "needs": {"files": True},
            "task": "Needs custom team",
            "completion_criteria": ["done"],
        }
    )
    assert out2["action"] == "ask_human_for_del"
    assert [name for name, _ in harness2.calls] == ["get_guide", "recommend_route"]


# ── orchestrator 자리의 자격 안내(D194, PRD §5.4 · 수용 기준 N4) ─────────────────────────────────────
# 어떤 등록 에이전트든 감독자 · 풀 리더 자리에 앉힐 수 있다 — 자격이 모자라면 막지 않고(ERROR 0) 까닭 한 줄을 WARNING 으로 낸다.
# 문장은 `agent_profiles.ORCHESTRATOR_FIT_MESSAGES` 하나이고 인스펙터 · 고르기 목록이 같은 문장을 그린다.
from backend import agent_profiles  # noqa: E402

_FIT = agent_profiles.ORCHESTRATOR_FIT_MESSAGES


def _leader_team(**lead: Any) -> dict[str, Any]:
    leader = {"id": "lead", "kind": "agent", "role_prompt": "split", "output_contract": "structured_json",
              "output_schema": {"subtasks": "list", "final_answer": "str"}, **lead}
    if "agent_ref" not in leader:
        leader.setdefault("model", {"id": "claude-code"})
    worker = {"id": "worker", "kind": "agent", "role_prompt": "do", "model": {"id": "claude-code"},
              "is_template": True, "pool": ["codex", "kimi"]}
    return {
        "meta": {"id": "team_orch", "name": "Orchestrator seat", "status": "draft"},
        "graph": {"nodes": [leader, worker],
                  "edges": [{"from": "lead", "to": "worker", "spawn": {"from_field": "subtasks", "max_instances": 2},
                             "transfer": {"mode": "relay", "payload": "full"}},
                            {"from": "worker", "to": "lead", "max_iterations": 1,
                             "transfer": {"mode": "relay", "payload": "full"}}],
                  "final_output": "lead"},
        "policy": {"workspace": "none"},
    }


def _seat_warnings(res) -> list[str]:
    return [w for w in res.warnings if w.startswith("Node 'lead':") and any(m in w for m in _FIT.values())]


def test_a_capable_leader_gets_no_orchestrator_warning():
    res = validate_structure(_leader_team())
    assert res.errors == [] and _seat_warnings(res) == []


@needs_seed_roster
def test_a_leader_without_enforced_structured_output_is_warned_not_blocked():
    res = validate_structure(_leader_team(agent_ref="agy"))
    assert res.errors == []
    assert _seat_warnings(res) == [f"Node 'lead': {_FIT['structured_output']}"]


@needs_seed_roster
def test_a_terminal_leader_without_an_exact_reader_is_warned():
    res = validate_structure(_leader_team(agent_ref="grok", transport="pty"))
    assert res.errors == []
    assert f"Node 'lead': {_FIT['exact_answer']}" in _seat_warnings(res)


@needs_seed_roster
def test_the_personal_hermes_profile_is_warned_on_an_orchestrator_seat():
    res = validate_structure(_leader_team(agent_ref="hermes"))
    assert res.errors == []
    assert f"Node 'lead': {_FIT['personal_profile']}" in _seat_warnings(res)


@needs_seed_roster
def test_a_supervisor_seat_is_checked_the_same_way():
    s = _leader_team(agent_ref="agy")
    g = s["graph"]
    lead = g["nodes"][0]
    lead["dispatch"] = True
    lead["output_schema"] = {"next": "builder|done"}
    g["nodes"][1] = {"id": "builder", "kind": "agent", "role_prompt": "build", "model": {"id": "codex"}}
    g["nodes"].append({"id": "done_node", "kind": "agent", "role_prompt": "wrap", "model": {"id": "codex"}})
    g["edges"] = [{"from": "lead", "to": "builder", "condition": "output.next == 'builder'",
                   "transfer": {"mode": "relay", "payload": "full"}},
                  {"from": "builder", "to": "lead", "max_iterations": 2, "transfer": {"mode": "relay", "payload": "full"}},
                  {"from": "lead", "to": "done_node", "condition": "output.next == 'done'",
                   "transfer": {"mode": "relay", "payload": "full"}}]
    g["final_output"] = "done_node"
    res = validate_structure(s)
    assert res.errors == [], res.errors
    assert _seat_warnings(res) == [f"Node 'lead': {_FIT['structured_output']}"]


def test_a_node_that_is_not_an_orchestrator_is_not_checked():
    s = _minimal_structure(agent_ref="agy")
    s["graph"]["nodes"][0].pop("model")
    assert not any(m in w for w in validate_structure(s).warnings for m in _FIT.values())

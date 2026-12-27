"""D33 검증: in-graph 조건 분기(라우터-우선) — 엔진·validator·mock 라우팅."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.composite import resolve_agents
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT
from _models import load_models
from _teams import cascade, pipeline


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"
MODELS = load_models(REGISTRY)


def _route(r: str) -> str:
    return json.dumps({"route": r, "reason": "테스트 라우팅"}, ensure_ascii=False)


def _branchy() -> dict:
    """front 라우터 → answer(단순) | worker⇄verifier(복잡, 재시도 루프) 분기 구조."""
    return {
        "meta": {"id": "t-branch", "name": "분기 테스트", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "front", "model": {"tier": "frontier"}, "role_prompt": "분류하라",
                 "router": True, "output_contract": "structured_json",
                 "output_schema": {"route": "simple|complex", "reason": "str"}},
                {"id": "answer", "model": {"tier": "frontier"}, "role_prompt": "즉답하라"},
                {"id": "worker", "model": {"tier": "frontier"}, "role_prompt": "작업하라",
                 "output_contract": "structured_json",
                 "output_schema": {"final_answer": "str"}, "display_field": "final_answer"},
                {"id": "verifier", "model": {"tier": "frontier"}, "role_prompt": "검증하라",
                 "output_contract": "structured_json",
                 "output_schema": {"verdict": "pass|fail", "failed_items": "list", "feedback": "str"}},
            ],
            "edges": [
                {"from": "front", "to": "answer", "condition": "output.route == 'simple'",
                 "label": "단순", "transfer": {"mode": "relay"}},
                {"from": "front", "to": "worker", "condition": "output.route == 'complex'",
                 "label": "복잡", "transfer": {"mode": "relay"}},
                {"from": "worker", "to": "verifier", "transfer": {"mode": "relay"}},
                {"from": "verifier", "to": "worker", "condition": "output.verdict == 'fail'",
                 "max_iterations": 2, "transfer": {"mode": "relay"}},
            ],
            "final_output": "worker",
            "final_outputs": ["worker", "answer"],
        },
        "policy": {},
    }


def _run(struct, tmp_path, query="테스트 질문", events=None, resume_from=None,
         workspace=None, **mock_kwargs):
    def factory(entry):
        return MockAdapter(entry, **mock_kwargs)

    def cb(event_type, data):
        if events is not None:
            events.append((event_type, dict(data)))

    runner = TeamRunner(
        struct, query,
        registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=factory, models=MODELS, timeout_grace=0.0,
        event_cb=cb, resume_from=resume_from, workspace=workspace,
    )
    return asyncio.run(runner.run())


def _executed(run: dict) -> set[str]:
    return {e["node"] for e in run["node_executions"]}


# ── 엔진: 분기 실행/스킵 ─────────────────────────────────────────────
def test_simple_branch_skips_complex_side(tmp_path):
    events: list = []
    run = _run(_branchy(), tmp_path, events=events, scripted={"front": [_route("simple")]})
    assert run["status"] == "completed"
    assert _executed(run) == {"front", "answer"}
    assert run["skipped_nodes"] == ["verifier", "worker"]
    assert run["final_output_node"] == "answer"
    assert run["branches"] == {"front->answer": True, "front->worker": False}
    skipped_ev = [(d["node"], d.get("reason")) for t, d in events if t == "node_skipped"]
    assert ("worker", "branch") in skipped_ev and ("verifier", "branch") in skipped_ev
    branch_ev = [d for t, d in events if t == "branch"]
    assert branch_ev and branch_ev[0]["taken"] == ["answer"] and branch_ev[0]["pruned"] == ["worker"]
    # 스킵 브랜치의 루프도 발화하지 않음
    assert run["loop_counts"] == {}


def test_complex_branch_runs_loop_and_skips_answer(tmp_path):
    run = _run(_branchy(), tmp_path, scripted={"front": [_route("complex")]})
    assert run["status"] == "completed"
    assert run["skipped_nodes"] == ["answer"]
    # 기본 mock verifier: 1회차 fail → 재시도 루프 1회
    assert run["loop_counts"].get("verifier->worker") == 1
    assert run["final_output_node"] == "worker"
    assert run["branches"] == {"front->answer": False, "front->worker": True}


def test_condition_missing_field_skips_all_branches(tmp_path):
    # 라우터가 route 필드를 안 내면 — 보수적 비활성 → 양쪽 다 스킵 → 최종 후보 없음 = failed
    run = _run(_branchy(), tmp_path,
               scripted={"front": [json.dumps({"reason": "no route"}, ensure_ascii=False)]})
    assert run["status"] == "failed"
    assert set(run["skipped_nodes"]) == {"answer", "worker", "verifier"}


def test_join_excludes_inactive_payload(tmp_path):
    struct = {
        "meta": {"id": "t-join", "name": "합류 테스트", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "front", "model": {"tier": "frontier"}, "role_prompt": "분류",
                 "output_contract": "structured_json",
                 "output_schema": {"route": "a|b", "reason": "str"}},
                {"id": "a", "model": {"tier": "frontier"}, "role_prompt": "a"},
                {"id": "b", "model": {"tier": "frontier"}, "role_prompt": "b"},
                {"id": "join", "model": {"tier": "frontier"}, "role_prompt": "종합"},
            ],
            "edges": [
                {"from": "front", "to": "a", "condition": "output.route == 'a'",
                 "transfer": {"mode": "relay"}},
                {"from": "front", "to": "b", "condition": "output.route == 'b'",
                 "transfer": {"mode": "relay"}},
                {"from": "a", "to": "join", "transfer": {"mode": "relay"}},
                {"from": "b", "to": "join", "transfer": {"mode": "relay"}},
            ],
            "final_output": "join",
        },
        "policy": {},
    }
    run = _run(struct, tmp_path, scripted={"front": [_route("a")]})
    assert run["status"] == "completed"
    assert run["skipped_nodes"] == ["b"]
    join_exec = next(e for e in run["node_executions"] if e["node"] == "join")
    assert "[a 의 출력]" in join_exec["prompt_composed"]
    assert "[b 의 출력]" not in join_exec["prompt_composed"]


def test_unconditional_structures_unchanged(tmp_path):
    # 하위 호환: 정방향 조건이 없는 구조는 스킵/분기 기록이 비어 있고 동작 동일 — 조건은 되돌림 엣지(verifier→worker)에만
    # 있고 그것은 정방향 분기로 세지 않는다(기본 mock verifier: fail → pass).
    # agent_ref 해소 — 프로덕션은 flatten_structure 가 한다(D95). 여기선 TeamRunner 직행.
    struct = resolve_agents(pipeline(max_it=3))
    run = _run(struct, tmp_path)
    assert run["status"] == "completed"
    assert run["skipped_nodes"] == []
    assert run["branches"] == {}


@pytest.mark.parametrize("fast,escalated", [("42\n<<SURE>>", False), ("maybe 41 — unsure about units", True)])
def test_cascade_escalates_only_when_unsure(tmp_path, fast, escalated):
    """정방향 엣지 하나가 텍스트 술어(`text not contains '<<SURE>>'`)로 갈린다 — 확신 표지가 있으면 strong 은 건너뛰고,
    최종 후보 목록의 다음 후보인 분기 출발지(fast)가 최종 답이다(D139 의 캐스케이드)."""
    run = _run(cascade(), tmp_path, scripted={"fast": [fast], "strong": ["STRONG"]})
    assert run["status"] == "completed"
    assert ("strong" in _executed(run)) is escalated
    assert run["final_output_node"] == ("strong" if escalated else "fast")


def test_final_outputs_priority_order(tmp_path):
    struct = {
        "meta": {"id": "t-fo", "name": "후보 우선순위", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "a", "model": {"tier": "frontier"}, "role_prompt": "a"},
                {"id": "b", "model": {"tier": "frontier"}, "role_prompt": "b"},
            ],
            "edges": [{"from": "a", "to": "b", "transfer": {"mode": "relay"}}],
            "final_output": "b",
            "final_outputs": ["b", "a"],
        },
        "policy": {},
    }
    run = _run(struct, tmp_path)
    # 둘 다 출력이 있으면 목록의 첫 후보가 이긴다
    assert run["final_output_node"] == "b"


def test_requires_workspace_fail_fast(tmp_path):
    struct = {
        "meta": {"id": "t-ws", "name": "ws 필수", "status": "draft"},
        "graph": {
            "nodes": [{"id": "coder", "model": {"tier": "frontier"}, "role_prompt": "코딩",
                       "requires_workspace": True}],
            "final_output": "coder",
        },
        "policy": {},
    }
    run = _run(struct, tmp_path)
    assert run["status"] == "failed"
    ex = run["node_executions"][0]
    assert ex["status"] == "failed" and "workspace" in ex["error"]
    assert run["totals"]["calls"] == 0  # 모델 호출 전에 차단


def test_resume_reskips_same_branch(tmp_path):
    # 1차: complex 경로에서 worker 강제 실패 → failed
    events1: list = []
    run1 = _run(_branchy(), tmp_path, events=events1,
                scripted={"front": [_route("complex")]}, fail_nodes={"worker"})
    assert run1["status"] == "failed"
    # (worker 실패로 중단된 시점에 answer 스킵 판정이 남았는지는 스케줄 순서에 달림 — 단언 안 함)
    # 2차: 재개 — front 는 preload 로 스킵되고, 저장된 라우팅 출력으로 같은 브랜치가 재선택됨
    events2: list = []
    ok = json.dumps({"verdict": "pass", "failed_items": [], "feedback": "통과"}, ensure_ascii=False)
    run2 = _run(_branchy(), tmp_path, events=events2, resume_from=run1,
                scripted={"verifier": [ok]})
    assert run2["status"] == "completed"
    assert "answer" in run2["skipped_nodes"]
    assert run2["final_output_node"] == "worker"
    resumed = [(d["node"], d.get("reason")) for t, d in events2 if t == "node_skipped"]
    assert ("front", "resume") in resumed  # 라우터는 재호출 없이 복원
    assert "front" not in _executed(run2)


def test_branch_with_spawn_on_active_path(tmp_path):
    # 활성 브랜치의 스폰은 정상 발화, 리더가 스킵되면 템플릿도 스킵
    struct = {
        "meta": {"id": "t-spawn", "name": "분기+스폰", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "front", "model": {"tier": "frontier"}, "role_prompt": "분류",
                 "output_contract": "structured_json",
                 "output_schema": {"route": "solo|team", "reason": "str"}},
                {"id": "solo", "model": {"tier": "frontier"}, "role_prompt": "혼자"},
                {"id": "leader", "model": {"tier": "frontier"}, "role_prompt": "분해",
                 "output_contract": "structured_json",
                 "output_schema": {"subtasks": "list", "final_answer": "str"},
                 "display_field": "final_answer"},
                {"id": "w", "model": {"tier": "frontier"}, "role_prompt": "작업",
                 "is_template": True, "output_contract": "structured_json",
                 "output_schema": {"result": "str"}},
            ],
            "edges": [
                {"from": "front", "to": "solo", "condition": "output.route == 'solo'",
                 "transfer": {"mode": "relay"}},
                {"from": "front", "to": "leader", "condition": "output.route == 'team'",
                 "transfer": {"mode": "relay"}},
                {"from": "leader", "to": "w", "transfer": {"mode": "relay"},
                 "spawn": {"from_field": "subtasks", "max_instances": 2}},
                {"from": "w", "to": "leader", "max_iterations": 1, "transfer": {"mode": "relay"}},
            ],
            "final_output": "leader",
            "final_outputs": ["leader", "solo"],
        },
        "policy": {},
    }
    run_team = _run(struct, tmp_path / "team", scripted={"front": [_route("team")]})
    assert run_team["status"] == "completed"
    assert any(e["node"].startswith("w#") for e in run_team["node_executions"])
    assert run_team["skipped_nodes"] == ["solo"]

    run_solo = _run(struct, tmp_path / "solo", scripted={"front": [_route("solo")]})
    assert run_solo["status"] == "completed"
    # 리더 스킵 → 템플릿(w)도 스킵, 스폰 0회
    assert set(run_solo["skipped_nodes"]) == {"leader", "w"}
    assert not any(e["node"].startswith("w#") for e in run_solo["node_executions"])
    assert run_solo["final_output_node"] == "solo"


# ── 적대 리뷰 수정 회귀(2026-07-20) — 분기×루프/그룹/스폰 상호작용 ───
def _loop_target_skip_struct() -> dict:
    """R→V(cond)·E→U·V→U·U→V(조건 루프, maxit 없음) — 라우터가 루프 진입점을 겨냥."""
    return {
        "meta": {"id": "t-loop-skip", "name": "루프 진입점 스킵", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "R", "model": {"tier": "frontier"}, "role_prompt": "분류",
                 "output_contract": "structured_json",
                 "output_schema": {"route": "v|other", "reason": "str"}},
                {"id": "E", "model": {"tier": "frontier"}, "role_prompt": "준비"},
                {"id": "V", "model": {"tier": "frontier"}, "role_prompt": "작업"},
                {"id": "U", "model": {"tier": "frontier"}, "role_prompt": "판정",
                 "output_contract": "structured_json",
                 "output_schema": {"verdict": "pass|fail", "feedback": "str"}},
            ],
            "edges": [
                {"from": "R", "to": "V", "condition": "output.route == 'v'",
                 "transfer": {"mode": "relay"}},
                {"from": "E", "to": "U", "transfer": {"mode": "relay"}},
                {"from": "V", "to": "U", "transfer": {"mode": "relay"}},
                # condition-only 루프(D15 허용) — 회귀 시 checker 혼자 무한 공회전 경로
                {"from": "U", "to": "V", "condition": "output.verdict == 'fail'",
                 "transfer": {"mode": "relay"}},
            ],
            "final_output": "U",
        },
        # 회귀 시 무한 과금 대신 예산 초과(aborted_budget)로 실패하게 안전 상한
        "policy": {"max_total_calls": 10},
    }


def test_skipped_loop_target_zero_iterations(tmp_path):
    """[리뷰0] 루프 진입점(V)이 branch-skip 됐는데 checker(U)가 다른 활성 엣지(E→U)로
    살아 있으면 — 이전엔 U 혼자 공회전하며 예산 소진, 이제 loop_skipped 로 0회."""
    events: list = []
    fail = json.dumps({"verdict": "fail", "feedback": "아직"}, ensure_ascii=False)
    run = _run(_loop_target_skip_struct(), tmp_path, events=events,
               scripted={"R": [_route("other")], "U": [fail]})
    assert run["status"] == "completed"          # 회귀 시 aborted_budget
    assert run["skipped_nodes"] == ["V"]
    assert run["loop_counts"] == {}              # 루프 0회
    assert sum(1 for e in run["node_executions"] if e["node"] == "U") == 1
    ls = [d for t, d in events if t == "loop_skipped"]
    assert ls and ls[0]["edge"] == "U->V" and "branch-skip" in ls[0]["reason"]


def test_partial_group_branch_skip(tmp_path):
    """[리뷰1] pruned 브랜치에만 매달린 그룹 멤버(M1)는 개별 branch-skip — 이전엔
    그룹 전체가 실행돼 pruned 브랜치가 그룹을 통과하며 최종 출력에 부활했다."""
    struct = {
        "meta": {"id": "t-pgroup", "name": "부분 그룹 스킵", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "R", "model": {"tier": "frontier"}, "role_prompt": "분류",
                 "output_contract": "structured_json",
                 "output_schema": {"route": "x|other", "reason": "str"}},
                {"id": "X", "model": {"tier": "frontier"}, "role_prompt": "x"},
                {"id": "E2", "model": {"tier": "frontier"}, "role_prompt": "e2"},
                {"id": "M1", "model": {"tier": "frontier"}, "role_prompt": "m1"},
                {"id": "M2", "model": {"tier": "frontier"}, "role_prompt": "m2"},
                {"id": "F", "model": {"tier": "frontier"}, "role_prompt": "종합"},
            ],
            "edges": [
                {"from": "R", "to": "X", "condition": "output.route == 'x'",
                 "transfer": {"mode": "relay"}},
                {"from": "X", "to": "M1", "transfer": {"mode": "relay"}},
                {"from": "E2", "to": "M2", "transfer": {"mode": "relay"}},
                {"from": "M1", "to": "F", "transfer": {"mode": "relay"}},
                {"from": "M2", "to": "F", "transfer": {"mode": "relay"}},
            ],
            "parallel_groups": [{"id": "g", "nodes": ["M1", "M2"]}],
            "final_output": "F",
        },
        "policy": {},
    }
    events: list = []
    run = _run(struct, tmp_path, events=events, scripted={"R": [_route("other")]})
    assert run["status"] == "completed"
    assert set(run["skipped_nodes"]) == {"X", "M1"}
    assert "M1" not in _executed(run)            # 입력 전무 멤버는 모델 호출 없음
    assert "M2" in _executed(run)                # 형제 멤버는 정상 실행
    f_exec = next(e for e in run["node_executions"] if e["node"] == "F")
    assert "[M2 의 출력]" in f_exec["prompt_composed"]
    assert "[M1 의 출력]" not in f_exec["prompt_composed"]  # pruned 브랜치 미부활
    skipped_ev = [(d["node"], d.get("reason")) for t, d in events if t == "node_skipped"]
    assert ("M1", "branch") in skipped_ev and ("X", "branch") in skipped_ev


def test_multi_leader_template_survives_pruned_leader(tmp_path):
    """[리뷰2] 같은 템플릿(T)을 겨냥한 spawn 리더 중 B 만 pruned — 이전엔 B 스킵이
    T 를 선점 스킵해 활성 리더 A 의 스폰 결과가 하류에서 버려지고 run 이 failed."""
    struct = {
        "meta": {"id": "t-mspawn", "name": "다중 스폰 리더", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "R", "model": {"tier": "frontier"}, "role_prompt": "분류",
                 "output_contract": "structured_json",
                 "output_schema": {"route": "b|d", "reason": "str"}},
                {"id": "B", "model": {"tier": "frontier"}, "role_prompt": "분해b",
                 "output_contract": "structured_json",
                 "output_schema": {"subtasks": "list", "final_answer": "str"}},
                {"id": "D", "model": {"tier": "frontier"}, "role_prompt": "d"},
                {"id": "A", "model": {"tier": "frontier"}, "role_prompt": "분해a",
                 "output_contract": "structured_json",
                 "output_schema": {"subtasks": "list", "final_answer": "str"}},
                {"id": "T", "model": {"tier": "frontier"}, "role_prompt": "작업",
                 "is_template": True, "output_contract": "structured_json",
                 "output_schema": {"result": "str"}},
                {"id": "F", "model": {"tier": "frontier"}, "role_prompt": "종합"},
            ],
            "edges": [
                {"from": "R", "to": "B", "condition": "output.route == 'b'",
                 "transfer": {"mode": "relay"}},
                {"from": "R", "to": "D", "condition": "output.route == 'd'",
                 "transfer": {"mode": "relay"}},
                {"from": "D", "to": "A", "transfer": {"mode": "relay"}},
                {"from": "B", "to": "T", "transfer": {"mode": "relay"},
                 "spawn": {"from_field": "subtasks", "max_instances": 2}},
                {"from": "A", "to": "T", "transfer": {"mode": "relay"},
                 "spawn": {"from_field": "subtasks", "max_instances": 2}},
                {"from": "T", "to": "F", "transfer": {"mode": "relay"}},
            ],
            "final_output": "F",
        },
        "policy": {},
    }
    events: list = []
    run = _run(struct, tmp_path, events=events, scripted={"R": [_route("d")]})
    assert run["status"] == "completed"          # 회귀 시 failed
    assert run["skipped_nodes"] == ["B"]         # T·F 는 살아 있어야 함
    assert any(e["node"].startswith("T#") for e in run["node_executions"])
    f_exec = next(e for e in run["node_executions"] if e["node"] == "F")
    assert "[T 의 출력]" in f_exec["prompt_composed"]  # 스폰 결합 출력이 하류에 합류
    sp = [d for t, d in events if t == "spawn"]
    assert sp and sp[0]["source"] == "A" and sp[0]["instances"] == 2


# ── mock 라우터 자동 응답 ────────────────────────────────────────────
def test_mock_default_router_picks_first_alternative(tmp_path):
    # scripted 없이도 라우터 스키마('route')를 인식해 첫 대안을 낸다(NABLA_MOCK UI 개발용)
    run = _run(_branchy(), tmp_path)
    assert run["status"] == "completed"
    assert run["final_output_node"] == "answer"  # "simple|complex" 의 첫 대안 = simple


# ── validator(D33 룰셋) ──────────────────────────────────────────────
def _valid(struct):
    return validate_structure(struct, registry_dir=REGISTRY)


def test_validator_accepts_branchy():
    res = _valid(_branchy())
    assert res.valid, res.errors
    # D8 경고(정방향 condition 무시)는 사라져야 함
    assert not any("ignored" in w and "forward" in w for w in res.warnings)


def test_validator_rejects_prose_router():
    s = _branchy()
    front = next(n for n in s["graph"]["nodes"] if n["id"] == "front")
    front.pop("output_contract")
    front.pop("output_schema")
    res = _valid(s)
    assert not res.valid
    assert any("forward branch condition" in e for e in res.errors)


def test_validator_rejects_condition_plus_spawn():
    s = _branchy()
    s["graph"]["nodes"].append(
        {"id": "w", "model": {"tier": "frontier"}, "role_prompt": "w", "is_template": True,
         "output_contract": "structured_json", "output_schema": {"result": "str"}})
    s["graph"]["edges"].append(
        {"from": "front", "to": "w", "condition": "output.route == 'complex'",
         "transfer": {"mode": "relay"}, "spawn": {"from_field": "route"}})
    res = _valid(s)
    assert not res.valid
    assert any("condition and spawn" in e for e in res.errors)


def test_validator_rejects_conditional_edge_into_group_member():
    s = _branchy()
    s["graph"]["parallel_groups"] = [{"id": "g", "nodes": ["answer"]}]
    res = _valid(s)
    assert not res.valid
    assert any("parallel group member" in e for e in res.errors)


def test_validator_final_outputs_integrity():
    s = _branchy()
    s["graph"]["final_outputs"] = ["worker", "ghost"]
    res = _valid(s)
    assert not res.valid
    assert any("ghost" in e for e in res.errors)

    s2 = _branchy()
    s2["graph"]["final_outputs"] = ["answer"]  # final_output(worker) 누락
    res2 = _valid(s2)
    assert not res2.valid
    assert any("missing from the final_outputs list" in e for e in res2.errors)


def test_validator_warns_sole_conditional_final_output():
    s = _branchy()
    del s["graph"]["final_outputs"]
    res = _valid(s)
    assert res.valid
    assert any("final_outputs" in w and "branch" in w for w in res.warnings)


def test_validator_warns_router_targeting_loop_body():
    """[리뷰0] §6d 확장: 본문 밖 라우터가 루프 본문 노드를 겨냥하는 조건 엣지도 경고 —
    이전 술어(from·to 둘 다 본문 안)는 정확히 위험한 케이스(R→V, R 은 밖)를 놓쳤다."""
    res = _valid(_loop_target_skip_struct())
    assert res.valid  # 경고일 뿐 유효
    assert any("retry loop" in w and "R->V" in w for w in res.warnings), res.warnings

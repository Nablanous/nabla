"""엔진·검증기 테스트가 같이 쓰는 팀 모양 — 지운 출하 프리셋의 그래프를 인라인으로 다시 짓는 순수 함수다.

출하 팀(프리셋·패턴 빌더)은 없어졌다. 그런데 러너·검증기·API 의 행동 테스트 대부분은 프리셋을 **그릇**으로만 썼다 —
검증 루프 하나, 스폰 하나, 병렬 그룹 하나가 필요했을 뿐이다. 그 모양을 여기 한 곳에 둔다. 원본은 지우기 전 트리의
`structures/presets/<id>.json` 이다(2026-10-11 — `git log --diff-filter=D -1 --format=%h -- structures/presets` 로 지운 커밋을
찾고 그 부모에서 `git show` 한다).

규칙
- 함수는 부를 때마다 **새 dict** 를 돌려준다. 테스트가 고쳐도 다른 테스트로 새지 않는다(모듈 수준 dict 를 공유하지 않는다).
- 원본에서 뺀 것은 역할 지시 원문 · `role.scope` · soul · rubric · skills · `dynamic_workflow` · meta 의 설명 칸 · 스키마 힌트의
  설명 꼬리뿐이다. 행동을 바꾸는 칸(모델 id · 출력 계약 · `display_field` · `memory` · `transport` · 시간 상한 · 전송의 가시성과
  cap · 조건 · 반복 상한 · 스폰 · 게이트와 인계 · 병렬 그룹 · 정책)은 원본 그대로다. 역할 지시는 짧은 한국어 한 줄로 바꿨다.
- 모델은 `claude-code` 와 `codex` 둘뿐이다. 서브모델은 단언이 그 값을 보는 두 자리(`pipeline` 의 verifier, `debate` 의
  debater_c — 둘 다 `claude-sonnet-5`)에만 남긴다.
- 스키마 힌트의 낱말과 노드 id 는 바꾸지 않는다 — MockAdapter 의 기본 응답이 그것으로 움직인다. `verdict` 는 1회차에 부정 쪽,
  2회차부터 종료 쪽 대안을 고르고, `subtasks` 는 1회차에 둘로 나눈 뒤 2회차에 통합하고, `route` 는 첫 대안을, `dispatch` 노드는
  열거 대안을 차례로 고르고, 역할 지시에 든 `<<표지>>` 는 산문 노드가 2회차부터 마지막 줄에 내고, `result` 칸에는 'mock result' 가 든다.
  역할 지시에는 그 두 자리(`camel`·`cascade`) 밖에서 `<<표지>>` 를 쓰지 않는다 — 넣으면 mock 실행의 순서가 바뀐다.
- `meta.status` 는 `testing` 이다 — 중첩 팀(org 블록)으로 넣어도 검증기가 draft 경고를 내지 않는다.
- 전부 지금의 검증기와 추적 registry로 오류 0·경고 0이다. 옛 연구 팀의 뒤쪽 판정자는 실패 안내용 최종 후보다(`test_schema`가 잠근다).
  id 는 원본 프리셋 id 이고 `sid=` 로 바꾼다.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

CLAUDE = "claude-code"
CODEX = "codex"
SONNET = "claude-sonnet-5"

_VERDICT = {"verdict": "pass|fail", "failed_items": "list", "feedback": "str"}
_SOURCES = {"status": "ready|blocked", "sources": "list", "findings": "str", "missing_tools": "list"}
_CONSTRAINTS = {"constraints": "list", "checks": "list", "blockers": "list"}
_GAUNTLET_JUDGE = {"winner": "work|reference", "verdict": "pass|fail", "biggest_gap": "str", "instruction": "str"}
_PANEL_REVIEW = {"severity": "blocking|minor|none", "findings": "list", "unverified": "list"}


# ── 조각 ───────────────────────────────────────────────────────────────────────────────────────────────────────


def _model(vendor: str, submodel: Optional[str] = None) -> dict[str, Any]:
    return {"id": vendor, "submodel": submodel} if submodel else {"id": vendor}


def _agent(nid: str, title: str, prompt: str, model: dict[str, Any], *,
           schema: Optional[dict[str, Any]] = None, **extra: Any) -> dict[str, Any]:
    """에이전트 노드 — 스키마를 주면 structured_json, 아니면 prose. 나머지 칸은 원본 그대로 `extra` 로."""
    n: dict[str, Any] = {"id": nid, "role": {"title": title}, "model": model, "role_prompt": prompt,
                         "output_contract": "prose" if schema is None else "structured_json"}
    if schema is not None:
        n["output_schema"] = dict(schema)
    n.update(extra)
    return n


def _fn(nid: str, title: str, **function: Any) -> dict[str, Any]:
    """결정론 노드 — 모델을 부르지 않는다. 함수 표는 backend/functions.py."""
    return {"id": nid, "kind": "function", "role": {"title": title}, "function": dict(function)}


def _vis(*, reasoning: Optional[bool] = None, identity: Optional[bool] = None) -> dict[str, bool]:
    out: dict[str, bool] = {}
    if reasoning is not None:
        out["reasoning"] = reasoning
    if identity is not None:
        out["source_identity"] = identity
    return out


def _edge(a: str, b: str, payload: str = "full", *, cap: Optional[int] = 16000,
          vis: Optional[dict[str, bool]] = None, **extra: Any) -> dict[str, Any]:
    transfer: dict[str, Any] = {"mode": "relay", "payload": payload}
    if vis is not None:
        transfer["visibility"] = vis
    if cap is not None:
        transfer["cap"] = cap
    e: dict[str, Any] = {"from": a, "to": b, "transfer": transfer}
    e.update(extra)
    return e


def _group(gid: str, nodes: list[str], rounds: int = 1,
           cross: Optional[dict[str, bool]] = None) -> dict[str, Any]:
    g: dict[str, Any] = {"id": gid, "nodes": list(nodes), "rounds": rounds}
    if cross is not None:
        g["cross_visibility"] = cross
    return g


def _team(sid: str, name: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]], final: str,
          policy: dict[str, Any], *, groups: Optional[list[dict[str, Any]]] = None,
          final_outputs: Optional[list[str]] = None) -> dict[str, Any]:
    graph: dict[str, Any] = {"nodes": nodes, "edges": edges, "parallel_groups": groups or [], "final_output": final}
    if final_outputs is not None:
        graph["final_outputs"] = list(final_outputs)
    return {"meta": {"id": sid, "name": name, "version": 1, "status": "testing"}, "graph": graph, "policy": policy}


def _policy(max_parallel: int, on_failure: str = "abort", retry: int = 1, **extra: Any) -> dict[str, Any]:
    return {"max_parallel": max_parallel, "on_node_failure": on_failure, "retry_per_node": retry, **extra}


# ── 한 노드 · 사슬 ────────────────────────────────────────────────────────────────────────────────────────────


def solo(*, sid: str = "solo") -> dict[str, Any]:
    """노드 하나(solver, prose, 시간 상한 600) · 엣지 없음. retry_per_node 1 이라 "타임아웃은 재시도하지 않는다" 를 잴 수 있다.

    `graph.edges` 는 빈 목록으로 있다 — 테스트가 그 목록에 바로 덧붙인다. 작업 폴더 정책이 없다(기본 none).
    """
    return _team(sid, "Solo", [
        _agent("solver", "Solver", "과제를 직접 풀어 답하라.", _model(CLAUDE), memory="stateless", timeout_seconds=600),
    ], [], "solver", _policy(1))


def pipeline(max_it: Optional[int] = 3, *, sid: str = "pipeline") -> dict[str, Any]:
    """thinker → worker → verifier, 되돌림 verifier → worker(`output.verdict != 'pass'`, 상한 `max_it` — None 이면 상한 없음).

    worker 는 codex 이고 `display_field: final_answer` 라 최종 답은 마지막 worker 의 final_answer 다. verifier 는
    claude-code/claude-sonnet-5. mock 기본 응답: verifier 1회차 fail → 2회차 pass, 루프 1회 · 호출 5.
    """
    back = _edge("verifier", "worker", "structured_json", vis=_vis(reasoning=True, identity=False),
                 condition="output.verdict != 'pass'")
    if max_it is not None:
        back["max_iterations"] = max_it
    return _team(sid, "Pipeline", [
        _agent("thinker", "Thinker", "풀기 전에 전략과 핵심 개념, 주의할 점을 정리하라.", _model(CLAUDE),
               schema={"strategy": "str", "key_concepts": "list", "watch_out": "list"},
               memory="stateless", timeout_seconds=300),
        _agent("worker", "Worker", "전략을 따라 풀이와 최종 답을 내라.", _model(CODEX),
               schema={"solution": "str", "final_answer": "str"}, display_field="final_answer",
               memory="stateless", timeout_seconds=600),
        _agent("verifier", "Verifier", "풀이를 검증해 통과 여부와 고칠 점을 적어라.", _model(CLAUDE, SONNET),
               schema=_VERDICT, memory="stateless", timeout_seconds=300),
    ], [
        _edge("thinker", "worker", vis=_vis(reasoning=True, identity=True)),
        _edge("worker", "verifier", "structured_json", cap=40000, vis=_vis(reasoning=False, identity=False)),
        back,
    ], "worker", _policy(1, workspace="optional"))


def unbounded_pipeline(*, sid: str = "pipeline") -> dict[str, Any]:
    """`pipeline` 에서 되돌림 엣지의 상한을 뺀 것 — 조건 루프는 통과할 때까지 돈다. `max_total_calls` 도 없다."""
    return pipeline(None, sid=sid)


def camel(*, sid: str = "camel") -> dict[str, Any]:
    """instructor ⇄ assistant(codex). 되돌림 assistant → instructor 는 텍스트 술어 `text not contains '<<TASK_DONE>>'`, 상한 3.

    두 역할 지시에 `<<TASK_DONE>>` 이 들어 있어 mock 의 산문 노드는 2회차부터 마지막 줄에 그 표지를 낸다 — 기본 mock 실행은
    루프 1회로 끝나고 최종 답(assistant)이 표지로 끝난다.
    """
    return _team(sid, "CAMEL", [
        _agent("instructor", "Instructor",
               "다음에 할 구체적 지시 하나를 내려라. 모든 단계가 끝났으면 완성본을 내고 마지막 줄에 <<TASK_DONE>> 을 적으라고 지시하라.",
               _model(CLAUDE), memory="stateless", timeout_seconds=300),
        _agent("assistant", "Assistant",
               "지시를 수행해 결과를 내라. 완성본을 낼 때에만 마지막 줄에 <<TASK_DONE>> 을 단독으로 적어라.",
               _model(CODEX), memory="stateless", timeout_seconds=600),
    ], [
        _edge("instructor", "assistant", vis=_vis(identity=True)),
        _edge("assistant", "instructor", vis=_vis(identity=True),
              condition="text not contains '<<TASK_DONE>>'", max_iterations=3),
    ], "assistant", _policy(1, workspace="optional"))


def cascade(*, sid: str = "cascade") -> dict[str, Any]:
    """fast → strong, 조건 `text not contains '<<SURE>>'` 의 정방향 엣지 하나. final_outputs [strong, fast] — strong 이
    건너뛰어지면 fast 가 최종이다. fast 의 역할 지시에 `<<SURE>>` 가 있어 기본 mock 의 첫 호출은 표지가 없다(strong 이 돈다)."""
    return _team(sid, "Cascade", [
        _agent("fast", "Fast answer", "질문에 답하라. 확실할 때만 마지막 줄에 <<SURE>> 를 단독으로 적어라.",
               _model(CLAUDE), memory="stateless", timeout_seconds=300),
        _agent("strong", "Strong answer", "빠른 모델이 확신하지 못한 질문을 처음부터 정확히 풀어라.",
               _model(CLAUDE), memory="stateless", timeout_seconds=600),
    ], [
        _edge("fast", "strong", condition="text not contains '<<SURE>>'"),
    ], "strong", _policy(1), final_outputs=["strong", "fast"])


def reflexion(*, sid: str = "reflexion") -> dict[str, Any]:
    """reflector → actor → evaluator, 되돌림 evaluator → reflector(`output.verdict != 'pass'`, 상한 4).

    노드 선언 순서는 actor · evaluator · reflector(원본 그대로)이고 진입은 reflector 다. 판정 필드는 evaluator 에만 있다 —
    reflector 는 교훈(lessons)만 쓴다. actor 는 codex, `display_field: final_answer`.
    """
    return _team(sid, "Reflexion", [
        _agent("actor", "Actor", "지금까지의 교훈을 반영해 과제를 시도하라.", _model(CODEX),
               schema={"solution": "str", "final_answer": "str"}, display_field="final_answer",
               memory="stateless", timeout_seconds=600),
        _agent("evaluator", "Evaluator", "시도를 평가해 통과 여부와 실패 원인을 적어라.", _model(CLAUDE),
               schema=_VERDICT, memory="stateless", timeout_seconds=300),
        _agent("reflector", "Reflector", "직전 평가를 다음 시도의 교훈으로 바꿔라.", _model(CLAUDE),
               schema={"lessons": "list"}, memory="stateless", timeout_seconds=120),
    ], [
        _edge("reflector", "actor", "structured_json", vis=_vis(identity=False)),
        _edge("actor", "evaluator", "structured_json", cap=40000, vis=_vis(identity=False)),
        _edge("evaluator", "reflector", "structured_json", vis=_vis(identity=True),
              condition="output.verdict != 'pass'", max_iterations=4),
    ], "actor", _policy(1, workspace="optional"))


def plan_build_verify(*, sid: str = "plan_build_verify") -> dict[str, Any]:
    """planner →(승인 게이트) builder → verifier → reviewer. 교정 verifier → builder(`!= 'pass'`, 상한 3), 재계획 reviewer →
    planner(`output.verdict != 'approve'`, 상한 1). planner → verifier · planner → reviewer 로 명세가 직접 간다.

    planner 는 `permission: plan` 이고 스키마 키 `goal` 이 있어 mock 은 'planner:goal#N' 을 쓴다. builder 는 codex 이고 자기
    worktree(`workspace: {mode: worktree}`)에서 돈다. 게이트 엣지의 인계(handoff)는 원본 문장 그대로다 — done_criteria 가
    'Every acceptance criterion' 으로 시작한다. mock 기본 응답(auto_approve): 교정 1회 · 재계획 1회 뒤 completed, 노드 10번.
    """
    return _team(sid, "Plan, Build, Verify", [
        _agent("planner", "Planner", "요청을 수용 기준이 있는 명세로 바꿔라. 파일은 고치지 마라.", _model(CLAUDE),
               schema={"goal": "str", "plan": "list", "files": "list", "acceptance_criteria": "list", "risks": "list"},
               permission="plan", memory="stateless", timeout_seconds=600),
        _agent("builder", "Builder", "승인된 명세대로 구현하라.", _model(CODEX),
               workspace={"mode": "worktree"}, timeout_seconds=1800),
        _agent("verifier", "Verifier", "명세의 기준을 하나씩 확인해 통과 여부를 적어라.", _model(CLAUDE),
               schema={"verdict": "pass|fail", "failed_items": "list", "evidence": "list", "feedback": "str"},
               memory="stateless", timeout_seconds=900),
        _agent("reviewer", "Reviewer", "검증 결과를 보고 승인하거나 재계획을 요청하라.", _model(CODEX),
               schema={"verdict": "approve|replan", "reasons": "list", "final_answer": "str"},
               display_field="final_answer", memory="stateless", timeout_seconds=600),
    ], [
        _edge("planner", "builder", cap=40000, approval=True, handoff={
            "goal": "Review the spec — goal, plan, files and acceptance criteria. Approve to start the build, "
                    "or reject with what to change.",
            "done_criteria": "Every acceptance criterion in the planner's spec is met and shown with evidence "
                             "(commands run, their output, file locations)."}),
        _edge("builder", "verifier", cap=40000),
        _edge("planner", "verifier", "structured_json"),
        _edge("verifier", "builder", "structured_json", condition="output.verdict != 'pass'", max_iterations=3),
        _edge("verifier", "reviewer", "structured_json"),
        _edge("planner", "reviewer", "structured_json"),
        _edge("reviewer", "planner", "structured_json", condition="output.verdict != 'approve'", max_iterations=1),
    ], "reviewer", _policy(1, workspace="optional", max_total_calls=24))


# ── 병렬 그룹 · 합류 ──────────────────────────────────────────────────────────────────────────────────────────


def debate(*, sid: str = "debate") -> dict[str, Any]:
    """debater_a(claude-code) · debater_b(codex) · debater_c(claude-code/claude-sonnet-5) 가 그룹 debate_round 로 2라운드
    (교차 가시성 reasoning T · source_identity F) → synthesizer(inputs 셋). 정책 skip · max_parallel 3. 기본 mock: 호출 7."""
    debaters = ["debater_a", "debater_b", "debater_c"]
    models = [_model(CLAUDE), _model(CODEX), _model(CLAUDE, SONNET)]
    return _team(sid, "Debate", [
        *[_agent(d, f"Debater {d[-1].upper()}", "한 입장을 정해 근거를 들어 논증하라.", m,
                 memory="stateless", timeout_seconds=300) for d, m in zip(debaters, models)],
        _agent("synthesizer", "Synthesizer", "토론을 종합해 하나의 답을 내라.", _model(CLAUDE),
               inputs=list(debaters), memory="stateless", timeout_seconds=400),
    ], [
        _edge(d, "synthesizer", vis=_vis(reasoning=True, identity=False)) for d in debaters
    ], "synthesizer", _policy(3, "skip"),
        groups=[_group("debate_round", debaters, 2, _vis(reasoning=True, identity=False))])


def best_of_n(*, sid: str = "best_of_n") -> dict[str, Any]:
    """gen_a · gen_b(codex) · gen_c 가 그룹 candidates(1라운드, 서로 안 봄) → judge(inputs 셋). 정책 skip. 기본 mock: 호출 4."""
    gens = ["gen_a", "gen_b", "gen_c"]
    models = [_model(CLAUDE), _model(CODEX), _model(CLAUDE)]
    return _team(sid, "Best of N", [
        *[_agent(g, f"Gen {g[-1].upper()}", "다른 답을 보지 말고 혼자 답하라.", m,
                 memory="stateless", timeout_seconds=500) for g, m in zip(gens, models)],
        _agent("judge", "Judge", "후보 중 가장 좋은 답 하나를 고르고 그대로 옮겨라.", _model(CLAUDE),
               inputs=list(gens), memory="stateless", timeout_seconds=400),
    ], [
        _edge(g, "judge", vis=_vis(reasoning=True, identity=False)) for g in gens
    ], "judge", _policy(3, "skip"),
        groups=[_group("candidates", gens, 1, _vis(reasoning=False, identity=False))])


def llm_blender(*, sid: str = "llm_blender") -> dict[str, Any]:
    """candidate_a · b(codex) · c 가 그룹 candidates(교차 source_identity F) → ranker(구조화 순위) 와 fuser 로 각각 간다
    (source_identity F — 익명 이름표). ranker → fuser 는 구조화 페이로드에 source_identity T. 정책 skip."""
    cands = ["candidate_a", "candidate_b", "candidate_c"]
    models = [_model(CLAUDE), _model(CODEX), _model(CLAUDE)]
    anon = _vis(identity=False)
    return _team(sid, "LLM-Blender", [
        *[_agent(c, f"Candidate {c[-1].upper()}", "다른 답을 보지 말고 혼자 답하라.", m,
                 memory="stateless", timeout_seconds=300) for c, m in zip(cands, models)],
        _agent("ranker", "Ranker", "후보 답을 우수한 순서로 줄 세워라.", _model(CLAUDE),
               schema={"ranking": "list", "pairwise_notes": "str", "top_strengths": "str"},
               memory="stateless", timeout_seconds=300),
        _agent("fuser", "Fuser", "상위 후보를 합쳐 최종 답을 써라.", _model(CLAUDE),
               memory="stateless", timeout_seconds=300),
    ], [
        *[_edge(c, "ranker", vis=dict(anon)) for c in cands],
        *[_edge(c, "fuser", vis=dict(anon)) for c in cands],
        _edge("ranker", "fuser", "structured_json", vis=_vis(identity=True)),
    ], "fuser", _policy(3, "skip"), groups=[_group("candidates", cands, 1, _vis(identity=False))])


def critic_panel(*, sid: str = "critic_panel") -> dict[str, Any]:
    """writer(claude-code) → 심사자 셋(그룹 panel, 서로 안 봄) → gatekeeper(codex), writer → gatekeeper 도 직접.
    되돌림 gatekeeper → writer(`!= 'pass'`, 상한 2). 정책 abort · max_parallel 3 · max_total_calls 24. 전 노드 headless."""
    critics = [("critic_accuracy", "Accuracy critic", "사실 · 수치 · 인용 · 코드가 맞는지 심사하라.", CODEX),
               ("critic_completeness", "Completeness critic", "요구가 빠짐없이 다뤄졌는지 심사하라.", CLAUDE),
               ("critic_risk", "Risk critic", "초안을 그대로 썼을 때 생길 위험을 심사하라.", CLAUDE)]
    ids = [c[0] for c in critics]
    return _team(sid, "Critic Panel", [
        _agent("writer", "Writer", "초안을 쓰고, 막는 지적이 오면 고쳐라.", _model(CLAUDE),
               memory="stateless", transport="headless", timeout_seconds=900),
        *[_agent(cid, title, prompt, _model(vendor), schema=_PANEL_REVIEW,
                 memory="stateless", transport="headless", timeout_seconds=600)
          for cid, title, prompt, vendor in critics],
        _agent("gatekeeper", "Gatekeeper", "심사 셋을 초안과 대조해 판정하라.", _model(CODEX),
               schema={"verdict": "pass|fail", "blocking": "list", "feedback": "str"},
               memory="stateless", transport="headless", timeout_seconds=600),
    ], [
        *[_edge("writer", c, cap=40000) for c in ids],
        _edge("writer", "gatekeeper", cap=40000),
        *[_edge(c, "gatekeeper", "structured_json") for c in ids],
        _edge("gatekeeper", "writer", "structured_json", condition="output.verdict != 'pass'", max_iterations=2),
    ], "writer", _policy(3, workspace="optional", max_total_calls=24),
        groups=[_group("panel", ids, 1, _vis(reasoning=False, identity=False))])


def gauntlet(*, sid: str = "gauntlet_loop") -> dict[str, Any]:
    """9노드 22엣지 — lead 가 기준과 파트를 정하고, 파트마다 builder_x → critic_x(되돌림 `!= 'pass'`, 상한 2), 전부 assembler
    로 모인 뒤 final_critic → assembler(같은 조건, 상한 2). 그룹 parts(빌더 셋) · gauntlet(심사자 셋), 1라운드.

    엣지 순서는 원본 그대로다(lead → builder_x 셋이 lead → critic_x 셋보다 먼저). id 접두어(lead · builder · critic ·
    final_critic)를 바꾸지 마라 — 레인 병렬을 재는 어댑터가 그것으로 노드를 가린다. max_parallel 3 이어야 재작업 레인 셋이
    동시에 돈다.
    """
    lanes = ["a", "b", "c"]
    builders = [f"builder_{x}" for x in lanes]
    critics = [f"critic_{x}" for x in lanes]
    vendors = [CLAUDE, CODEX, CLAUDE]
    judge = "파트를 기준과 나란히 놓고 판정하라. 기준을 이길 때만 pass 다."
    edges = [
        *[_edge("lead", b, vis=_vis(reasoning=True, identity=True)) for b in builders],
        *[_edge("lead", c, "structured_json", vis=_vis(identity=True)) for c in critics],
        *[_edge(b, c, cap=40000, vis=_vis(reasoning=False, identity=False)) for b, c in zip(builders, critics)],
        *[_edge(c, b, "structured_json", vis=_vis(identity=False), condition="output.verdict != 'pass'",
                max_iterations=2) for b, c in zip(builders, critics)],
        *[_edge(b, "assembler", vis=_vis(identity=True)) for b in builders],
        *[_edge(c, "assembler", "structured_json", vis=_vis(identity=True)) for c in critics],
        _edge("lead", "assembler", "structured_json", vis=_vis(identity=True)),
        _edge("assembler", "final_critic", cap=40000, vis=_vis(reasoning=False, identity=False)),
        _edge("lead", "final_critic", "structured_json", vis=_vis(identity=True)),
        _edge("final_critic", "assembler", "structured_json", vis=_vis(identity=False),
              condition="output.verdict != 'pass'", max_iterations=2),
    ]
    return _team(sid, "Gauntlet Loop", [
        _agent("lead", "Lead", "넘어야 할 기준을 정하고 목표를 파트로 나눠라.", _model(CLAUDE),
               schema={"bar": "str", "parts": "list"}, memory="stateless", timeout_seconds=400),
        *[_agent(b, f"Builder {x.upper()}", "맡은 파트를 기준을 넘도록 만들어라.", _model(v),
                 memory="stateless", timeout_seconds=600) for b, x, v in zip(builders, lanes, vendors)],
        *[_agent(c, f"Critic {x.upper()}", judge, _model(CLAUDE), schema=_GAUNTLET_JUDGE,
                 memory="stateless", timeout_seconds=300) for c, x in zip(critics, lanes)],
        _agent("assembler", "Assembler", "파트를 하나의 산출물로 조립하라.", _model(CLAUDE),
               memory="stateless", timeout_seconds=600),
        _agent("final_critic", "Final Critic", "조립한 전체를 기준과 나란히 놓고 판정하라. 기준을 이길 때만 pass 다.",
               _model(CLAUDE), schema=_GAUNTLET_JUDGE, memory="stateless", timeout_seconds=400),
    ], edges, "assembler", _policy(3),
        groups=[_group("parts", builders, 1, _vis(reasoning=False, identity=False)),
                _group("gauntlet", critics, 1, _vis(reasoning=False, identity=False))])


# ── 스폰 ───────────────────────────────────────────────────────────────────────────────────────────────────────


def hierarchy(*, sid: str = "hierarchy") -> dict[str, Any]:
    """leader →(spawn subtasks, 최대 3) worker 템플릿(codex) → leader 집계 루프(max_iterations 1). 두 엣지 다 구조화 페이로드.
    leader 는 `display_field: final_answer`. 기본 mock: subtasks 둘 → worker#0 · worker#1 → leader 통합, 호출 4."""
    return _team(sid, "Hierarchy", [
        _agent("leader", "Leader", "과제를 하위 과제로 나누고, 결과가 오면 하나로 합쳐라.", _model(CLAUDE),
               schema={"subtasks": "list", "final_answer": "str"}, display_field="final_answer",
               memory="stateless", timeout_seconds=400),
        _agent("worker", "Worker", "맡은 하위 과제 하나를 풀어라.", _model(CODEX),
               schema={"result": "str"}, memory="stateless", timeout_seconds=400, is_template=True),
    ], [
        _edge("leader", "worker", "structured_json", vis=_vis(reasoning=False, identity=True),
              spawn={"from_field": "subtasks", "max_instances": 3}),
        _edge("worker", "leader", "structured_json", vis=_vis(reasoning=False, identity=True), max_iterations=1),
    ], "leader", _policy(3))


def step_plan(*, sid: str = "step_plan") -> dict[str, Any]:
    """planner →(spawn steps, 최대 5, sequential) executor 템플릿(codex, prose) → planner 집계 루프(1회). 뒤 단계 인스턴스는
    앞 단계 결과를 받는다. planner 는 `display_field: final_answer`."""
    return _team(sid, "Step Plan", [
        _agent("planner", "Planner", "단계를 쓰고, 결과가 오면 마무리 글을 써라.", _model(CLAUDE),
               schema={"steps": "list", "final_answer": "str"}, display_field="final_answer",
               memory="stateless", timeout_seconds=400),
        _agent("executor", "Executor", "앞 단계 결과를 이어받아 한 단계를 실행하라.", _model(CODEX),
               memory="stateless", timeout_seconds=600, is_template=True),
    ], [
        _edge("planner", "executor", "structured_json",
              spawn={"from_field": "steps", "max_instances": 5, "sequential": True}),
        _edge("executor", "planner", max_iterations=1),
    ], "planner", _policy(1))


def map_reduce(*, sid: str = "map_reduce") -> dict[str, Any]:
    """splitter →(spawn items, 최대 6) mapper 템플릿(codex, status `done|blocked` · `result`) → reducer, splitter → reducer 도
    직접(항목 목록). 정방향 합류라 루프가 없다. 정책 skip · max_parallel 3 · max_total_calls 16. 전 노드 headless."""
    return _team(sid, "Map-Reduce", [
        _agent("splitter", "Splitter", "입력을 독립적인 항목으로 나눠라.", _model(CLAUDE),
               schema={"items": "list", "note": "str"}, memory="stateless", transport="headless", timeout_seconds=400),
        _agent("mapper", "Mapper", "맡은 항목 하나를 처리하라.", _model(CODEX),
               schema={"status": "done|blocked", "item": "str", "result": "str"}, is_template=True,
               memory="stateless", transport="headless", timeout_seconds=600),
        _agent("reducer", "Reducer", "결과를 항목 목록과 대조해 합쳐라.", _model(CLAUDE),
               memory="stateless", transport="headless", timeout_seconds=600),
    ], [
        _edge("splitter", "mapper", "structured_json", spawn={"from_field": "items", "max_instances": 6}),
        _edge("splitter", "reducer", "structured_json"),
        _edge("mapper", "reducer", "structured_json", cap=40000),
    ], "reducer", _policy(3, "skip", workspace="optional", max_total_calls=16))


# ── 분기 · 결정론 노드 · 감독자 ───────────────────────────────────────────────────────────────────────────────


def router(*, sid: str = "router") -> dict[str, Any]:
    """triage(`route: code|research|analysis|general`) → 조건 분기 넷(`output.route == '<낱말>'`) → 담당 넷 → answer(concat
    결정론 노드). final_outputs [answer]. 기본 mock 은 첫 대안(code)을 고른다. 정책 abort · retry 1 · max_total_calls 6."""
    specialists = [("coder", "Code specialist", "코드 일을 맡아 처리하라.", CODEX, 900, "code"),
                   ("researcher", "Research specialist", "출처를 찾아 답하라.", CLAUDE, 900, "research"),
                   ("analyst", "Analysis specialist", "계산과 검산으로 답하라.", CODEX, 900, "analysis"),
                   ("generalist", "General answer", "질문에 바로 답하라.", CLAUDE, 600, "general")]
    return _team(sid, "Router", [
        _agent("triage", "Triage", "요청을 읽고 담당 하나를 골라라. 직접 풀지 마라.", _model(CLAUDE),
               schema={"route": "code|research|analysis|general", "reason": "str", "brief": "str"},
               memory="stateless", transport="headless", timeout_seconds=300),
        *[_agent(nid, title, prompt, _model(vendor), memory="stateless", transport="headless", timeout_seconds=t)
          for nid, title, prompt, vendor, t, _ in specialists],
        _fn("answer", "Answer", name="concat"),
    ], [
        *[_edge("triage", nid, "structured_json", condition=f"output.route == '{word}'")
          for nid, _, _, _, _, word in specialists],
        *[_edge(nid, "answer", cap=40000) for nid, *_ in specialists],
    ], "answer", _policy(1, workspace="optional", max_total_calls=6), final_outputs=["answer"])


def guardrail(*, sid: str = "guardrail") -> dict[str, Any]:
    """in_guard(`pass|block`) → admit(concat) → worker → out_guard(`pass|fail`) → deliver(release: out_guard.verdict == pass),
    worker → deliver 도. in_guard 가 block 이면 refuser 만 돈다. 되돌림 out_guard → worker(`output.verdict == 'fail'`, 상한 2).
    final_outputs [deliver, refuser]."""
    return _team(sid, "Guardrail", [
        _agent("in_guard", "Input guard", "요청을 작업 전에 걸러라.", _model(CLAUDE),
               schema={"verdict": "pass|block", "reason": "str"}, memory="stateless", timeout_seconds=120),
        _fn("admit", "Admit", name="concat"),
        _agent("worker", "Worker", "요청에 답하라.", _model(CLAUDE), memory="stateless", timeout_seconds=400),
        _agent("out_guard", "Output guard", "답이 나가기 전에 확인하라.", _model(CLAUDE),
               schema={"verdict": "pass|fail", "reason": "str"}, memory="stateless", timeout_seconds=300),
        _fn("deliver", "Release", name="release", selector="out_guard", field="verdict", equals="pass"),
        _agent("refuser", "Refusal", "막힌 요청을 정중히 거절하라.", _model(CLAUDE),
               memory="stateless", timeout_seconds=120),
    ], [
        _edge("in_guard", "admit", condition="output.verdict == 'pass'"),
        _edge("in_guard", "refuser", condition="output.verdict == 'block'"),
        _edge("admit", "worker"),
        _edge("worker", "out_guard", cap=40000),
        _edge("out_guard", "worker", "structured_json", condition="output.verdict == 'fail'", max_iterations=2),
        _edge("out_guard", "deliver"),
        _edge("worker", "deliver", cap=40000),
    ], "deliver", _policy(1), final_outputs=["deliver", "refuser"])


def supervisor(*, sid: str = "supervisor") -> dict[str, Any]:
    """감독자 루프 — manager(`dispatch: true`, `memory: session`, `next: builder|checker|done`) 가 최종 노드다.
    manager → builder · checker 는 `output.next == '<담당>'` 분기, 담당 → manager 는 상한 4 의 돌아오는 엣지. `done` 으로 가는
    엣지는 없다 — done 을 고르면 루프가 manager 의 final_answer(`display_field`)로 끝난다. 기본 mock 은 대안을 차례로 고른다
    (manager · builder · manager · checker · manager)."""
    return _team(sid, "Supervisor", [
        _agent("manager", "Manager", "회차마다 담당 하나를 고르고, 다 끝나면 next 를 done 으로 하고 최종 답을 써라.",
               _model(CLAUDE), schema={"next": "builder|checker|done", "instruction": "str", "final_answer": "str"},
               memory="session", timeout_seconds=400, dispatch=True, display_field="final_answer"),
        _agent("builder", "Builder", "지시대로 결과물을 만들거나 고쳐라.", _model(CODEX),
               memory="stateless", timeout_seconds=600),
        _agent("checker", "Checker", "최신 결과물을 목표와 대조해 검증하라.", _model(CLAUDE),
               memory="stateless", timeout_seconds=400),
    ], [
        _edge("manager", "builder", "structured_json", condition="output.next == 'builder'"),
        _edge("manager", "checker", "structured_json", condition="output.next == 'checker'"),
        _edge("builder", "manager", cap=40000, max_iterations=4),
        _edge("checker", "manager", max_iterations=4),
    ], "manager", _policy(1))


# ── 조사 → 검증 → 산출 ────────────────────────────────────────────────────────────────────────────────────────


def research_design(*, sid: str = "research_design") -> dict[str, Any]:
    """그룹 independent_research(sources · constraints, 병렬 1라운드) → planner ⇄ verifier(`!= 'pass'`, 상한 2) →(조건
    `== 'pass'` + 승인 게이트) concept → cad → delivery. final_outputs [delivery, verifier] — 검증이 끝내 실패하면 verifier 가
    최종이다. 게이트 인계의 goal 은 원본 문장 그대로('required image/Fusion tools' 가 든다). 전 노드 headless,
    max_parallel 2 · max_total_calls 18 · retry_per_node 0."""
    blocked = {"status": "complete|blocked", "artifacts": "list", "missing_tools": "list"}
    return _team(sid, "Research to Design", [
        _agent("sources", "Public design research", "공개 자료를 조사해 출처와 함께 적어라.", _model(CODEX),
               schema=_SOURCES, memory="stateless", transport="headless", timeout_seconds=600),
        _agent("constraints", "Constraints & calculations", "설계 제약과 계산을 독립적으로 검산하라.", _model(CLAUDE),
               schema=_CONSTRAINTS, memory="stateless", transport="headless", timeout_seconds=600),
        _agent("planner", "Design planner", "조사를 바탕으로 설계 계획을 써라.", _model(CLAUDE),
               memory="stateless", transport="headless", timeout_seconds=600),
        _agent("verifier", "Independent verifier", "계획을 독립적으로 검증하라.", _model(CODEX),
               schema={"verdict": "pass|fail", "feedback": "str", "verified_design": "str"},
               memory="stateless", transport="headless", timeout_seconds=600),
        _agent("concept", "Concept image", "검증된 설계로 개념 이미지를 준비하라.", _model(CODEX),
               schema={**blocked, "handoff": "str", "approved_design": "str"},
               memory="stateless", transport="headless", timeout_seconds=600),
        _agent("cad", "Fusion CAD", "검증된 설계로 CAD 작업을 준비하라.", _model(CODEX),
               schema={**blocked, "handoff": "str", "design": "str"},
               memory="stateless", transport="headless", timeout_seconds=600),
        _agent("delivery", "Design package", "산출물과 남은 인계를 정리해 전하라.", _model(CLAUDE),
               schema={**blocked, "final_answer": "str"}, display_field="final_answer",
               memory="stateless", transport="headless", timeout_seconds=600),
    ], [
        _edge("sources", "planner"),
        _edge("constraints", "planner"),
        _edge("planner", "verifier", cap=40000),
        _edge("verifier", "planner", cap=40000, condition="output.verdict != 'pass'", max_iterations=2),
        _edge("verifier", "concept", cap=40000, condition="output.verdict == 'pass'", approval=True, handoff={
            "goal": "Review the verified design and required image/Fusion tools. Approve to generate artifacts "
                    "with connected tools, or explicit handoffs when tools are missing.",
            "done_criteria": "Requirements, sources, calculations and tool limitations are reviewed."}),
        _edge("concept", "cad", cap=40000),
        _edge("cad", "delivery", cap=40000),
    ], "delivery", _policy(2, retry=0, workspace="optional", max_total_calls=18),
        groups=[_group("independent_research", ["sources", "constraints"])],
        final_outputs=["delivery", "verifier"])


def research_verify(*, sid: str = "research_verify") -> dict[str, Any]:
    """그룹 independent_research(sources · counterpoints) → writer ⇄ verifier(`!= 'pass'`, 상한 2) →(`== 'pass'`, 게이트 없음)
    report. final_outputs [report, verifier]. 정책은 research_design 과 같다."""
    return _team(sid, "Research & Verify", [
        _agent("sources", "Primary sources", "1차 출처를 조사하라.", _model(CODEX),
               schema=_SOURCES, memory="stateless", transport="headless", timeout_seconds=600),
        _agent("counterpoints", "Counterevidence", "반대 근거를 조사하라.", _model(CLAUDE),
               schema=_CONSTRAINTS, memory="stateless", transport="headless", timeout_seconds=600),
        _agent("writer", "Research synthesis", "조사를 종합해 보고서를 써라.", _model(CLAUDE),
               memory="stateless", transport="headless", timeout_seconds=600),
        _agent("verifier", "Independent fact check", "보고서를 독립적으로 사실 확인하라.", _model(CODEX),
               schema={"verdict": "pass|fail", "feedback": "str", "verified_report": "str"},
               memory="stateless", transport="headless", timeout_seconds=600),
        _agent("report", "Research handoff", "확인된 보고서를 인계하라.", _model(CLAUDE),
               memory="stateless", transport="headless", timeout_seconds=600),
    ], [
        _edge("sources", "writer"),
        _edge("counterpoints", "writer"),
        _edge("writer", "verifier", cap=40000),
        _edge("verifier", "writer", cap=40000, condition="output.verdict != 'pass'", max_iterations=2),
        _edge("verifier", "report", cap=40000, condition="output.verdict == 'pass'"),
    ], "report", _policy(2, retry=0, workspace="optional", max_total_calls=18),
        groups=[_group("independent_research", ["sources", "counterpoints"])],
        final_outputs=["report", "verifier"])


# 검증 0/0 가드가 한 번에 훑는 목록 — 빌더를 더하면 여기에도 넣는다.
ALL: tuple[Callable[[], dict[str, Any]], ...] = (
    solo, pipeline, unbounded_pipeline, camel, cascade, reflexion, plan_build_verify,
    debate, best_of_n, llm_blender, critic_panel, gauntlet,
    hierarchy, step_plan, map_reduce,
    router, guardrail, supervisor,
    research_design, research_verify,
)

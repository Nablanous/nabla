"""Structure JSON 검증기.

JSON Schema(구조) 검증 + 실행기가 요구하는 의미(semantic) 규칙 검증을 합친다.

의미 규칙:
  - 재시도 루프 엣지에 `condition` 도 `max_iterations` 도 없으면 거부(무한 반복 방지).
    `condition` 만 있으면 해결될 때까지 무제한 반복(D15). 집계 루프(템플릿 소스)는 기본 1회.
  - `final_output`이 실재 노드가 아니면 거부
  - `policy` 상한(max_total_calls 등)은 전부 선택 — 없으면 무제한/기본값
  - 참조된 skill/soul/rubric/model 이 registry에 없으면 거부
  - 그래프에 도달 불가능한(고아) 노드가 있으면 경고
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from backend import aggregation, functions, graph_util, model_catalog, orchestration, permissions, swarm
from backend.safe_condition import TEXT_SUBJECT, is_text_condition, is_valid_condition, parse_condition
from backend.safepath import node_id_problem
from backend.schema.escalation import escalation_threshold
from backend.executor.adapters.isolation import INHERIT, PTY_ISOLATED_ERROR, harness_mode_of

_UNLOADED = object()
Draft202012Validator = _UNLOADED


def _validator_class():
    global Draft202012Validator
    if Draft202012Validator is _UNLOADED:
        try:
            from jsonschema import Draft202012Validator as validator_class
        except ImportError:  # pragma: no cover - 의존성 미설치 안내
            validator_class = None
        Draft202012Validator = validator_class
    return Draft202012Validator


# v0 실행기가 실제로 구현하는 transfer 집합. 나머지는 검증 시 경고(실행기는 relay/full 로 강등).
_V0_TRANSFER_MODES = {"relay"}
_V0_PAYLOADS = {"full", "structured_json", "handoff"}   # handoff 봉투(D108)

_SCHEMA_PATH = Path(__file__).with_name("structure.schema.json")
_DEFAULT_REGISTRY = Path(__file__).resolve().parents[2] / "registry"


@dataclass
class ValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"valid": self.valid, "errors": self.errors, "warnings": self.warnings}


def load_schema() -> dict[str, Any]:
    return json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))


_ORCHESTRATION_GUIDE_SKILLS = {"nabla_orchestration", "nabla_orchestration.md"}


def _is_orchestration_guide_skill(name: Any) -> bool:
    return isinstance(name, str) and name.strip() in _ORCHESTRATION_GUIDE_SKILLS


def _legacy_pattern_indices(struct: dict[str, Any]) -> dict[int, str]:
    """옛 패턴 블록 노드의 자리 → 그 노드의 ERROR 문구(`composite.legacy_pattern_error`). 평탄기와 같은 kind 목록을 쓴다."""
    from backend.composite import LEGACY_PATTERN_KINDS, legacy_pattern_error

    graph = struct.get("graph")
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if not isinstance(nodes, list):
        return {}
    return {i: legacy_pattern_error(n.get("id")) for i, n in enumerate(nodes)
            if isinstance(n, dict) and n.get("kind") in LEGACY_PATTERN_KINDS}


def validate_structure(
    struct: dict[str, Any],
    registry_dir: Optional[Path] = None,
    structure_lookup: Optional[Any] = None,
    *,
    snapshot: bool = False,
    _stack: tuple = (),
    _visited: Optional[set] = None,
) -> ValidationResult:
    """structure_lookup: 조직 블록(kind=org)의 org_ref 해석용 — 미주입 시 storage 폴백.

    snapshot은 재개용 구조다. 저장한 실패 횟수와 남은 예산을 새 실행처럼 추정하지 않는다.
    _stack/_visited 는 조직 블록 재귀 검증 내부용(순환·중복 방지) — 외부에서 쓰지 말 것.
    """
    errors: list[str] = []
    warnings: list[str] = []
    registry_dir = Path(registry_dir) if registry_dir else _DEFAULT_REGISTRY

    if not isinstance(struct, dict):
        return ValidationResult(False, ["Top level is not an object"], [])

    # ── 1. JSON Schema 검증 ──────────────────────────────────────────
    # jsonschema 는 하드 의존성(requirements.txt). 없으면 의미 검증 계층이 전제하는
    # 형태(노드 id·policy 필드)를 보장할 수 없어 KeyError 로 크래시하므로 깔끔히 실패.
    validator_class = _validator_class()
    if validator_class is None:
        return ValidationResult(
            False,
            ["jsonschema not installed — cannot validate structure. Run `pip install jsonschema`."],
            [],
        )
    # 옛 패턴 블록(kind method · component)은 스키마보다 먼저 본다 — 노드마다 ERROR 한 줄. 스키마는 그 노드에 kind 열거 ·
    # 모르는 칸(method_id · params) · role_prompt/model 필수를 한꺼번에 내므로, 그 노드 자리의 스키마 오류는 덮어 둔다.
    legacy = _legacy_pattern_indices(struct)
    errors.extend(legacy.values())
    validator = validator_class(load_schema())
    for err in sorted(validator.iter_errors(struct), key=lambda e: list(e.path)):
        path = list(err.path)
        if len(path) >= 3 and path[0] == "graph" and path[1] == "nodes" and path[2] in legacy:
            continue
        loc = "/".join(str(p) for p in path) or "(root)"
        errors.append(f"schema[{loc}]: {err.message}")
    # 스키마 위반이 있으면 그래프 구조가 신뢰 불가 → 조기 반환(의미 검증 스킵)
    if errors:
        return ValidationResult(False, errors, warnings)

    # 동적 팀(D644) · 스웜(D765)은 그린 엣지 · 병렬 그룹을 돌지 않는다 — 그 실행 규칙(조건 · 루프 상한 · 그룹)으로 막지 않고, 의미 검증은 엣지 · 그룹을 걷은 풀 보기에
    # 대고 하며 원본의 엣지 · 그룹은 경고로만 알린다(교차 검토 6회차 P2 — 쓰지 않는 prose 조건 엣지가 유효한 풀의 저장을 막았다). 도는 모양은 평탄화한
    # 구조의 재검증이 잰다
    pool = orchestration.pool_view(struct)
    if pool is not struct and _pool_differs(struct, pool):
        res = validate_structure(pool, registry_dir=registry_dir, structure_lookup=structure_lookup,
                                 snapshot=snapshot, _stack=_stack, _visited=_visited)
        unused = [w for w in _pool_problems(struct, registry_dir)[1] if w not in res.warnings]
        return ValidationResult(res.valid, list(res.errors), [*res.warnings, *unused])

    graph = struct.get("graph", {})
    nodes = graph.get("nodes", []) or []
    edges = graph.get("edges", []) or []
    groups = graph.get("parallel_groups", []) or []

    node_ids = [n["id"] for n in nodes]
    id_set = set(node_ids)
    for n in nodes:
        nid = n.get("id")
        if "decision" in n:
            if (n.get("kind", "agent") != "agent" or not n.get("agent_ref") or n.get("is_template")
                    or n.get("aggregate") or n.get("output_contract") != "structured_json"):
                errors.append(f"Node '{nid}': a decision needs a fixed agent_ref and structured_json output")
        if any(_is_orchestration_guide_skill(sk) for sk in (n.get("skills") or [])):
            errors.append(
                f"Node '{nid}': 'nabla_orchestration' is an orchestrator guide and cannot be attached to a node's skills"
            )
        if any(_is_orchestration_guide_skill(sk) for sk in (n.get("agent_skills") or [])):
            errors.append(
                f"Node '{nid}': 'nabla_orchestration' is an orchestrator guide and cannot be attached to a node's agent_skills"
            )
        if n.get("kind", "agent") != "agent" and any(n.get(key) for key in
                ("evals", "agent_evals", "repository_bundles", "agent_repository_bundles", "team_repository_bundles")):
            errors.append(f"Node '{nid}': Repository attachments require an agent node")
        # 미해소 agent_ref는 아래 레지스트리 검사에서 실제 기본 모드까지 반영한다.
        if (n.get("transport") == "pty" and harness_mode_of(n) != INHERIT
                and (not n.get("agent_ref") or n.get("harness_mode") == "isolated")):
            errors.append(f"Node '{nid}': {PTY_ISOLATED_ERROR}")

    # ── 2. 노드 id 유일성 · 경로로 쓸 수 있는가 ─────────────────────────
    if len(node_ids) != len(id_set):
        dupes = sorted({i for i in node_ids if node_ids.count(i) > 1})
        errors.append(f"Duplicate node id: {', '.join(dupes)}")
    # 노드 id 는 run 폴더·스크래치·사용자 레포의 `.nabla/` 아래 폴더 이름이 된다 — 구분자·`..` 가 든 id 는 그 밖에 쓴다
    # (2차 감사 V2-S-1). 러너도 `safepath.node_segment` 로 한 번 더 막지만, 저장·실행 전에 여기서 거절한다.
    for nid in node_ids:
        problem = node_id_problem(nid)
        if problem:
            errors.append(f"Node id '{nid}' {problem} — node ids are used as folder names")

    # ── 3. final_output / final_outputs(D33) 실재 확인 ───────────────
    final_output = graph.get("final_output")
    # 동적 팀(D644) · 스웜(D765)의 최종 답은 컴파일이 세우는 지휘자 · 코디네이터의 것이다 — 원본의 칸은 스키마가 요구해 남을 뿐이라 가리키는 노드가
    # 없어도 막지 않는다
    if final_output not in id_set and not orchestration.is_pool(struct):
        errors.append(f"final_output '{final_output}' is not an existing node")
    final_outputs = graph.get("final_outputs")
    if final_outputs is not None:
        for fo in final_outputs:
            if fo not in id_set:
                errors.append(f"final_outputs entry '{fo}' is not an existing node")
        if final_output in id_set and final_output not in final_outputs:
            errors.append(
                f"final_output '{final_output}' is missing from the final_outputs list — "
                "with multiple endpoints, final_output must be a candidate too"
            )

    # ── 4. 엣지 endpoint·condition·transfer·spawn 확인 ───────────────
    loop_edges = graph_util.loop_edge_indices(node_ids, edges)
    node_by_id = {n["id"]: n for n in nodes if "id" in n}
    # 감독자 루프(D137) — 감독자마다 (돌아오는 엣지, 담당 영역). 러너와 같은 정의다(불변식 4).
    dispatch = graph_util.dispatch_plan(nodes, edges)
    returns = {i for rs, _ in dispatch.values() for i in rs}
    _check_final_answers(final_outputs or [final_output], node_by_id, edges, loop_edges, warnings)
    _check_display_fields(node_by_id, warnings)
    for i, e in enumerate(edges):
        if e.get("from") not in id_set:
            errors.append(f"edge[{i}] from '{e.get('from')}': no such node")
        if e.get("to") not in id_set:
            errors.append(f"edge[{i}] to '{e.get('to')}': no such node")
        cond = e.get("condition")
        if cond is not None and not is_valid_condition(cond):
            errors.append(
                f"edge[{i}] condition '{cond}' syntax error "
                "(supported: output.field == 'value', or text [not] contains 'marker')"
            )
        elif cond is not None and _is_human(node_by_id.get(e.get("from"))):
            # 사람 노드의 거절은 결정이다(2026-09-27) — 받아 가는 조건 엣지가 없으면 run 이 멈춘다. 결정을 볼 수 없는 조건
            # (오타 난 결정 낱말·없는 필드·결정 낱말에 없는 표지)은 설계한 재작업 경로를 조용히 "받아 가지 않는 거절" 로 만든다.
            problem = _human_condition_problem(cond)
            if problem:
                warnings.append(f"edge[{i}] {e.get('from')}->{e.get('to')}: {problem}"
                                " — a rejection that no condition takes stops the run")
        elif cond is not None and functions.is_function(node_by_id.get(e.get("from"))):
            problem = _function_condition_problem(node_by_id[e["from"]], cond)
            if problem:
                warnings.append(f"edge[{i}] {e.get('from')}->{e.get('to')}: {problem}")
        # 사람 승인 게이트(S4): 러너는 정방향 엣지의 타깃을 부르기 전에만 게이트를 세운다.
        # spawn 엣지는 타깃이 템플릿이라 인스턴스마다 갈리고, 집계 루프는 `_do_aggregation`
        # 이 직접 부르는 경로라 둘 다 게이트 지점이 없다 — ERROR 가 아니라 WARNING 이다
        # (S1 이 저장해 둔 팀을 깨지 않는다).
        if e.get("approval") and e.get("spawn") is not None:
            warnings.append(
                f"edge[{i}] {e.get('from')}->{e.get('to')}: approval on a spawn edge is ignored "
                "(the gate runs before a single target node, and a spawn edge fans out into "
                "instances) — put the gate on the edge into the leader instead"
            )
        if cond is not None and i not in loop_edges:
            src = node_by_id.get(e.get("from")) or {}
            # 텍스트 술어(S6)는 원문에 대고 평가하므로 계약과 무관하다 — 산문 소스도 판정된다.
            # 사람 노드는 구조화 출력(`{"decision": "approved|rejected", "comment"}`)을 낸다(V2-E-1).
            if (not _is_block(src) and not is_text_condition(cond) and not _is_human(src)
                    and _contract_of(src) != "structured_json"):
                errors.append(
                    f"edge[{i}] {e.get('from')}->{e.get('to')}: a forward branch condition "
                    f"needs '{e.get('from')}' to output JSON (structured_json) — "
                    "it is prose now (cannot evaluate = the branch is always skipped). "
                    "Either switch the output format, or judge the prose itself with "
                    "a text predicate: text contains 'SIMPLE'"
                )
            if e.get("spawn") is not None:
                errors.append(
                    f"edge[{i}] {e.get('from')}->{e.get('to')}: condition and spawn "
                    "cannot be used on the same edge (v1)"
                )
        # 미지원 transfer mode/payload 경고
        tr = e.get("transfer", {})
        if tr.get("mode") and tr["mode"] not in _V0_TRANSFER_MODES:
            warnings.append(
                f"edge[{i}]: transfer.mode '{tr['mode']}' is not implemented in v0 → treated as relay"
            )
        if tr.get("payload") and tr["payload"] not in _V0_PAYLOADS:
            warnings.append(
                f"edge[{i}]: transfer.payload '{tr['payload']}' is not implemented in v0 "
                "→ treated as full"
            )
        # spawn(fan-out) 검증: 대상은 is_template 이어야 하고 from_field 는 source 출력 키여야
        spawn = e.get("spawn")
        if spawn is not None:
            target = node_by_id.get(e.get("to"))
            if target is not None and not target.get("is_template"):
                errors.append(
                    f"edge[{i}]: spawn edge target '{e.get('to')}' must have is_template=true"
                )
            src = node_by_id.get(e.get("from"))
            ff = spawn.get("from_field")
            # 블록(조직) source 는 출구 노드 스키마로 별도 검사(§7c) — 여기선 agent 만. 결정론 노드는 함수가 키를 정한다
            if src is not None and not _is_block(src) and ff not in (
                    functions.output_fields(src) if functions.is_function(src) else (src.get("output_schema") or {})):
                warnings.append(
                    f"edge[{i}]: spawn.from_field '{ff}' is not in the output_schema of "
                    f"source node '{e.get('from')}'"
                )

    # ── 4b. node.inputs 참조 실재 확인 ───────────────────────────────
    for n in nodes:
        for inp in n.get("inputs", []) or []:
            if inp not in id_set:
                errors.append(f"Node '{n.get('id')}': inputs entry '{inp}' — no such node")

    # ── 5. 병렬 그룹 검증 ────────────────────────────────────────────
    group_ids: list[str] = []
    group_members: set[str] = set()
    for i, g in enumerate(groups):
        group_ids.append(g.get("id", f"#{i}"))
        for nm in g.get("nodes", []):
            group_members.add(nm)
            if nm not in id_set:
                errors.append(f"parallel_group '{g.get('id')}': no such node '{nm}'")
    if len(group_ids) != len(set(group_ids)):
        errors.append("Duplicate parallel_group id")
    # 조건 분기(D33) v1 제한: 병렬 그룹 멤버를 직접 겨냥하는 조건 엣지 금지
    # (그룹은 전-멤버 단위로만 스킵 가능 — 부분 스킵 의미론은 미정의)
    for i, e in enumerate(edges):
        if (e.get("condition") is not None and i not in loop_edges
                and e.get("to") in group_members):
            errors.append(
                f"edge[{i}] {e.get('from')}->{e.get('to')}: a conditional branch edge into a "
                "parallel group member is unsupported in v1 (a group can only be skipped whole)"
            )
    # 같은 그룹 멤버 사이의 정방향 엣지(E-27) — 한 라운드의 멤버는 **동시에** 돌아서 받는 쪽은 그 라운드에 보내는
    # 쪽의 출력을 못 본다(엣지가 조용히 버려진다). 2라운드부터는 교차 가시성이 어차피 직전 라운드를 준다.
    member_of = {m: g.get("id") for g in groups for m in (g.get("nodes") or [])}
    for i, e in enumerate(edges):
        gid = member_of.get(e.get("from"))
        if i not in loop_edges and gid is not None and member_of.get(e.get("to")) == gid:
            warnings.append(
                f"edge[{i}] {e.get('from')}->{e.get('to')}: both ends are in parallel group '{gid}' — "
                "members of a round run at the same time, so this edge delivers nothing in that round. "
                "Move one end out of the group, or rely on the group's cross visibility from round 2"
            )
    # 그룹 묶음이 만드는 교착(E-27) — 그룹은 바깥 선행자가 전부 끝나야 시작하므로, DAG 여도 그룹을 한 점으로
    # 수축하면 사이클이 생길 수 있다. 저장은 되는데 돌면 교착인 구조를 저장 시점에 막는다(판정은 graph_util).
    _cycle = graph_util.group_dependency_cycle(node_ids, edges, groups) if groups else None
    if _cycle:
        errors.append(
            "parallel group dependency cycle: " + " → ".join(c.replace("group:", "group ") for c in _cycle)
            + " — a group starts only after everything outside it that it depends on has finished,"
              " so this group can never start"
        )
    elif groups:
        # 루프 가드(E-7)가 그룹과 만나 교착을 만들면 러너는 그 가드를 버린다(V2-E-8) — 같은 판정으로 알린다.
        _direct_aggs = graph_util.direct_aggregation_edge_indices(nodes, edges)
        _template_ids = [n.get("id") for n in nodes if isinstance(n, dict) and n.get("is_template") and n.get("id")]
        _, _dropped = graph_util.group_safe_loop_guards(
            node_ids, edges, groups, skip_edges=set(returns) | _direct_aggs,
            target_only_sources=_template_ids)
        for consumer, checker in _dropped:
            warnings.append(
                f"Node '{consumer}' reads output from inside the retry loop checked by '{checker}', but waiting "
                f"for that loop to finish would deadlock a parallel group — so '{consumer}' runs without waiting "
                "and may read a version the loop later rejects. Move it out of the group or feed it from the checker"
            )

    # ── 6. 역방향(루프) 엣지 → 종료 근거(반복 조건 또는 최대 반복) 필요 ──
    # loop_edges = graph_util 로 §4 에서 이미 계산(runner 와 동일 정의 공유).
    # condition 이 있으면 해결될 때까지 무제한 반복이 가능하므로 max_iterations 불필요(D15).
    # 집계 루프(from 이 is_template)는 max_iterations 기본 1회라 둘 다 없어도 됨.
    for i in sorted(loop_edges):
        e = edges[i]
        src = node_by_id.get(e.get("from")) or {}
        # 루프 엣지 위의 승인 게이트(S4): 게이트는 정방향 진입에만 선다. 루프 엣지의 타깃은
        # `_do_retry_loop`/`_do_aggregation` 이 직접 부르므로 게이트 지점이 없다. 정방향 게이트는 루프 회차가 **다른 인계**를
        # 가져오면 다시 묻는다(D120 — 예전 문구 "loop rounds do not ask again" 은 그 전의 의미다).
        if e.get("approval"):
            warnings.append(
                f"Loop {e.get('from')}->{e.get('to')}: approval on a loop edge is ignored — the "
                "gate stands on the forward edge into a node, not on the way back. A gate on a forward "
                "edge asks when the scheduler first enters its target and again whenever a loop round "
                "brings a handoff that differs from the one approved — to review each round's rework, gate "
                f"a forward edge inside the loop (e.g. the one into '{e.get('from')}')"
            )
        if src.get("is_template"):
            # 집계 루프(worker→leader): condition 은 실행기가 평가하지 않음(기본 1회 통합)
            if e.get("condition") is not None:
                warnings.append(
                    f"Loop {e.get('from')}->{e.get('to')}: the condition on an aggregation loop "
                    "(template source) is ignored by the executor "
                    "(it aggregates max_iterations times)"
                )
            # 펼칠 때마다 통합은 한 번이다(D139) — 2 이상을 적어도 리더가 두 번 통합하지 않는다(2026-09-29 실측)
            if int(e.get("max_iterations") or 1) > 1:
                warnings.append(
                    f"Loop {e.get('from')}->{e.get('to')}: an aggregation loop merges once per spawn — "
                    f"max_iterations {e.get('max_iterations')} has no effect. To spawn again, put a retry loop "
                    f"around '{e.get('to')}'"
                )
            continue
        # 템플릿은 스폰 엣지로만 돈다(D139) — 템플릿으로 돌아가는 루프는 검증자만 다시 돌리고 재작업은 없다(2026-09-29 실측)
        if (node_by_id.get(e.get("to")) or {}).get("is_template"):
            errors.append(
                f"Loop {e.get('from')}->{e.get('to')}: a loop cannot go back to worker template "
                f"'{e.get('to')}' — only its spawn edge runs it. Loop back to the node that spawns it"
            )
            continue
        if i in returns:
            continue                    # 감독자로 돌아오는 엣지 — `_check_dispatch` 가 본다
        if e.get("condition") is None and e.get("max_iterations") is None:
            errors.append(
                f"Loop {e.get('from')}->{e.get('to')}: no repeat condition (condition) and no "
                "cap (max_iterations) — one of the two is required to prevent an infinite loop. "
                "With a condition it repeats until the condition clears."
            )
        # 조건 루프는 from 노드의 JSON(구조화) 출력으로만 판정 가능 — prose 면 0회 반복
        # (블록 source 는 출구 노드 계약으로 별도 검사, §7c)
        # 단 텍스트 술어(S6, `text [not] contains '…'`)는 원문을 보므로 산문 소스에서도 돈다.
        # 경고를 통째로 없애지는 않는다 — JSON 필드를 참조하는 조건이 산문 노드에 걸린 것은
        # 여전히 '루프가 안 도는' 진짜 오류다.
        if (e.get("condition") is not None and not _is_block(src) and not _is_human(src)
                and not is_text_condition(e.get("condition"))
                and _contract_of(src) != "structured_json"):
            warnings.append(
                f"Loop {e.get('from')}->{e.get('to')}: the repeat condition is only evaluated when "
                f"'{e.get('from')}' outputs JSON (structured_json) — it is prose now, "
                "so the loop never runs. Either switch the output format, or judge the prose "
                "itself with a text predicate: text not contains 'LGTM'"
            )

    # ── 6d. 재시도 루프 본문 안의 조건 분기 경고(D33) ─────────────────
    # 루프 본문의 분기 조건은 라우터 재실행 없이는 재평가되지 않고, 스킵된 노드는
    # 본문 재실행에서도 제외된다 — 의도와 다르게 동작하기 쉬우므로 경고.
    # 감독자의 담당 선택 엣지는 회차마다 다시 판정된다(D137) — 아래 두 경고의 전제(한 번 판정)가 아니다.
    picks = {j for j, e2 in enumerate(edges)
             if e2.get("from") in dispatch and e2.get("to") in dispatch[e2["from"]][1]}
    for i in sorted(loop_edges):
        e = edges[i]
        src = node_by_id.get(e.get("from")) or {}
        if src.get("is_template") or i in returns:
            continue
        v, u = e.get("to"), e.get("from")
        # 러너가 다시 돌리는 본문과 같은 정의(불변식 4, E-33)
        body = graph_util.loop_body(node_ids, edges, v, u)
        # to 가 본문 안이면 from 이 본문 밖(라우터가 루프 진입점을 겨냥)이어도 경고 —
        # 진입점이 branch-skip 되면 루프는 0회가 되므로 정확히 위험한 케이스다.
        for j, e2 in enumerate(edges):
            if j in picks:
                continue
            if (j not in loop_edges and e2.get("condition") is not None
                    and e2.get("to") in body):
                warnings.append(
                    f"edge[{j}] {e2.get('from')}->{e2.get('to')}: branch condition aimed at a node "
                    f"inside the retry loop ({u}->{v}) body — the condition is evaluated once, "
                    "skipped nodes stay out of the re-run, and if the entry point is skipped "
                    "the loop runs 0 times"
                )
            elif (j not in loop_edges and e2.get("condition") is not None and e2.get("from") in body
                  and e2.get("from") != u and e2.get("to") not in body):
                # 본문 안의 (판정자가 아닌) 라우터에서 본문 밖으로 가는 분기(V2-E-10) — 라우터는 회차마다 다시 돌고 분기는
                # 그 **마지막** 판정이 정한다. 마지막 회차에 판정을 잃으면 그 분기는 열리지 않는다(미해결로 기록된다).
                warnings.append(
                    f"edge[{j}] {e2.get('from')}->{e2.get('to')}: branch condition leaving the retry loop "
                    f"({u}->{v}) body from a node the loop re-runs — the branch follows '{e2.get('from')}''s "
                    "last run in the loop, not its first"
                )

    # ── 6b. fallback_model 정책 ─────────────────────────────────────
    # 실행 중 모델 폴리백은 구현됨 — 노드 fallback_models + settings model_fallback 으로
    # 동작(_call_with_policy 단). on_node_failure=fallback_model 은 '폴리백 후에도
    # 실패한 노드는 skip 처럼 계속' 의미로 유효하므로 경고 없음.

    # ── 6c. 워크스페이스(D16) 관련 경고 ──────────────────────────────
    # 순차화는 **작업 폴더를 주고 실행할 때만** 일어나고, 자기 worktree 를 가진 노드(`workspace.mode: worktree`)는
    # 예외다(러너 `_sem_for`). 그래서 경고는 작업 폴더가 필수(`required`)인데 worktree 아닌 멤버가 둘 이상인 그룹이
    # 있을 때만 낸다 — `optional` 은 작업 폴더 없이 돌면 그룹이 그대로 병렬이다(R-5). 이미 max_parallel=1 로
    # 선언한 구조에는 순차화 안내가 불필요하다(중복 경고 방지).
    _pol = struct.get("policy") or {}
    _node_ws = {n.get("id"): (n.get("workspace") or {}).get("mode") for n in nodes}
    _shared_groups = [
        g for g in groups
        if sum(1 for m in (g.get("nodes") or []) if _node_ws.get(m) != "worktree") > 1
    ]
    if _pol.get("workspace") == "required" and _shared_groups and _pol.get("max_parallel") != 1:
        warnings.append(
            "With a workspace, parallel group members that share the workspace run one at a time to "
            "avoid file contention — give a member workspace.mode 'worktree' to keep it parallel"
        )

    # ── 6e. 결정론 노드(D132) — 선언·입력·금지 칸 ────────────────────
    _check_functions(nodes, edges, loop_edges, node_by_id, group_members, errors, warnings)

    # ── 6f. 감독자 루프(D137)·루프 토글(D139) ─────────────────────────
    _check_dispatch(node_ids, edges, loop_edges, node_by_id, group_members, dispatch, errors, warnings)
    _check_loop_toggles(edges, loop_edges, node_by_id, returns, warnings, fresh_run=not snapshot and not _stack)

    # ── 6g. 병렬 + 집계(D563) — 집계 노드의 선언, 함께 돌지 못하는 작업자, 서로 가리는 루프 ──
    _check_aggregates(nodes, node_ids, edges, loop_edges, node_by_id, group_members, groups, errors, warnings)
    _check_unjoined_fan_out(struct, node_ids, edges, loop_edges, node_by_id, group_members, warnings)
    _check_shadowed_loops(node_ids, edges, loop_edges, warnings)

    # ── 6h. 동적 팀(D644) · 스웜(D765) — 풀은 에이전트만, 지휘자는 멤버, 엣지 · 병렬 그룹은 쓰지 않는다. 노드에 적은 스웜은 일꾼의 배선을 본다 ──
    for _errors, _warnings in (_pool_problems(struct, registry_dir),
                               swarm.node_problems(nodes, edges, groups, final_outputs or [final_output])):
        errors.extend(_errors)
        warnings.extend(_warnings)

    # ── 7. registry 참조 확인 ────────────────────────────────────────
    _check_registry(
        nodes, registry_dir, errors, warnings,
        workspace_mode=(struct.get("policy") or {}).get("workspace", "none"),
        policy_permission=permissions.of_policy(struct),
    )

    # ── 7b. orchestrator 노드(D194) — 풀 자동 배정의 선언 · 감독자와 풀 리더 자리의 자격 안내 ──
    _check_orchestrators(nodes, edges, registry_dir, errors, warnings)

    # ── 7c. 조직 블록(kind=org, D26) — 블록이 있을 때만 발동(기존 구조 무영향) ──
    _check_composites(
        struct, nodes, edges, groups, loop_edges, registry_dir,
        errors, warnings, structure_lookup, _stack, _visited,
    )

    # ── 8. 도달 불가능(고아)·비기여(dead-end) 노드 경고 ──────────────
    # 실제 reachability 로 판정: 진입점에서 정방향 도달 못하면 고아, 최종 출력 **후보들**
    # (final_outputs 합집합, D33)에 기여 못하면 dead-end. 후보 union 을 안 쓰면 분기
    # 구조의 모든 브랜치 종착 노드가 dead-end 로 오탐된다. 동적 팀(D644) · 스웜(D765)은 그린 그래프를 돌지 않으므로 재지 않는다 —
    # 도는 모양(지휘자 → 멤버)은 컴파일한 평탄 구조의 재검증이 잰다. 스웜의 일꾼은 엣지가 아니라 코디네이터가 부른다.
    if len(node_ids) > 1 and final_output in id_set and not orchestration.is_pool(struct):
        entries = graph_util.entries_of(nodes, edges)
        swarm_workers = graph_util.swarm_workers(nodes)
        fwd = graph_util.forward_reachable(node_ids, edges, entries)
        contrib: set[str] = set()
        for cand in (final_outputs or [final_output]):
            if cand in id_set:
                contrib |= graph_util.contributors_to(node_ids, edges, cand)
        for nid in node_ids:
            if nid in swarm_workers:
                continue
            if nid not in fwd:
                warnings.append(f"Node '{nid}' is unreachable from any entry point (orphan) "
                                "— it never runs")
            elif nid not in contrib:
                warnings.append(f"Node '{nid}' does not contribute to final_output (dead-end)")
        # 유일 final_output 이 조건 엣지를 통해서만 도달 가능하면 — 분기에 따라 스킵될
        # 수 있어 run 이 failed 가 된다. final_outputs 로 브랜치별 후보를 선언하라(D33).
        if final_outputs is None and any(
            e.get("condition") is not None for i, e in enumerate(edges) if i not in loop_edges
        ):
            uncond_edges = [
                e for i, e in enumerate(edges)
                if i not in loop_edges and e.get("condition") is None
            ]
            uncond_reach = graph_util.forward_reachable(node_ids, uncond_edges, entries)
            if final_output not in uncond_reach:
                warnings.append(
                    f"final_output '{final_output}' is only reachable through a conditional "
                    "branch — the run fails when another branch is taken. Declare the endpoint "
                    "of each branch in graph.final_outputs (D33)"
                )

    return ValidationResult(not errors, errors, warnings)


def _check_final_answers(
    finals: list[str], node_by_id: dict[str, dict], edges: list[dict], loop_edges: set[int], warnings: list[str],
) -> None:
    """템플릿은 모든 최종 후보, 판정만 내는 루프 출발지는 첫 후보일 때 경고한다. 옛 실행 의미는 유지한다."""
    answer_fields = {"final_answer", "answer", "solution"}  # 러너 _render_final 과 같은 기본 답 칸
    for candidate_index, nid in enumerate(dict.fromkeys(finals)):
        node = node_by_id.get(nid) or {}
        if node.get("is_template"):
            warnings.append(
                f"final_output '{nid}' is a worker template — its output is the workers' raw results; "
                "choose the spawn leader or a node that writes the final answer"
            )
            continue
        # 뒤쪽 판정자는 앞 후보가 돌지 못한 실패 갈래의 답이다(D33). 기본 답으로 먼저 고르는 판정자만 경고한다.
        if candidate_index != 0:
            continue
        keys = _output_keys(node)
        if (_contract_of(node) != "structured_json" or node.get("display_field")
                or "verdict" not in keys or answer_fields.intersection(keys)):
            continue
        for i in sorted(loop_edges):
            edge = edges[i]
            parsed = parse_condition(edge.get("condition")) if edge.get("condition") is not None else None
            if edge.get("from") == nid and parsed and parsed[0] == "verdict":
                # 선언하는 길은 노드의 `display_field` 하나다(D412 — 새 이름을 만들지 않는다). 문구 앞부분은 소비처(시험 · 화면)가 부분 문자열로 본다.
                candidates = [k for k in keys if k != "verdict"]
                warnings.append(
                    f"final_output '{nid}' is a verdict judge with no answer field — "
                    "choose the node that produces the work, or declare the judge's answer field "
                    "with display_field" + (f" (one of: {', '.join(candidates)})" if candidates else "")
                )
                break


def _check_display_fields(node_by_id: dict[str, dict], warnings: list[str]) -> None:
    """`display_field` 가 노드의 `output_schema` 에 없는 칸이면 알린다(D412) — 모델은 그 칸을 내라는 말을 못 듣고, 러너는 조용히
    `final_answer` → `answer` → `solution` → JSON 전체로 떨어진다. 판정자의 보고서 칸을 오타 내면 보고서 대신 판정 JSON 이 최종 결과가 된다.
    구조화 JSON 노드만 본다 — 산문 노드의 답은 원문이라 `display_field` 를 읽지 않으므로, 산문으로 바꾸고 남은 `output_schema` · `display_field` 는 알릴 일이 아니다."""
    for nid, node in node_by_id.items():
        field, schema = node.get("display_field"), node.get("output_schema")
        if (not isinstance(field, str) or not field or not isinstance(schema, dict) or not schema or field in schema
                or functions.is_function(node) or _is_human(node) or _is_block(node)
                or _contract_of(node) != "structured_json"):
            continue
        warnings.append(
            f"Node '{nid}': display_field '{field}' is not a key of its output_schema ({', '.join(schema)}) — "
            "the model is not asked to write it, and the final answer falls back to final_answer, answer, solution or the whole JSON")


def _is_human(node: Any) -> bool:
    """사람 노드(D108) — 출력이 결정 구조(`decision`·`comment`)라 JSON 조건의 소스가 될 수 있다(V2-E-1)."""
    return isinstance(node, dict) and node.get("kind") == "human"


# 사람 노드의 결정 낱말 — 러너의 `team_runner.HUMAN_DECISIONS` 와 같은 값이다(validator 가 실행기를 import 하지 않으려고 따로
# 둔다 — tests/engine/test_human_decision.py 가 둘을 대조한다).
_HUMAN_DECISIONS = ("approved", "rejected")
_HUMAN_FIELDS = ("decision", "comment")


def _human_condition_problem(cond: str) -> Optional[str]:
    """사람 노드에서 나가는 조건이 결정을 볼 수 없는 모양이면 그 까닭(영문), 아니면 None.

    사람 노드의 출력은 `{"decision": "approved|rejected", "comment"}` 이고 텍스트 술어는 **결정 낱말만** 본다(V2-E-1).
    그래서 결정 낱말 밖의 리터럴·그 밖의 필드·결정 낱말에 들어 있지 않은 표지는 늘 같은 값이 된다.
    """
    parsed = parse_condition(cond)
    if parsed is None:
        return None
    field, op, literal = parsed
    words = "|".join(_HUMAN_DECISIONS)
    if field == TEXT_SUBJECT:
        if not any(str(literal) in d for d in _HUMAN_DECISIONS):
            return (f"a text condition on a human node sees only the decision word ({words}) — '{literal}' is never "
                    f"in it, so the condition is always {'false' if op == 'contains' else 'true'}")
        return None
    always = "false" if op == "==" else "true"
    if field not in _HUMAN_FIELDS:
        return (f"a human node outputs only 'decision' ({words}) and 'comment' — output.{field} is never set, "
                f"so the condition is always {always}")
    if field == "decision" and literal not in _HUMAN_DECISIONS:
        return f"output.decision is one of {words} — {literal!r} never matches, so the condition is always {always}"
    return None


def _contract_of(node: Any) -> str:
    """이 노드가 내는 출력의 계약 — 결정론 노드는 함수가 정하고(D132) 그 밖은 노드의 `output_contract` 다."""
    if functions.is_function(node):
        return functions.contract_of(node)
    if aggregation.spec_of(node) is not None:
        return "structured_json"
    return (node or {}).get("output_contract", "prose") if isinstance(node, dict) else "prose"


def _output_keys(node: Any) -> tuple[str, ...]:
    """구조화 출력의 맨 위 키 — 스폰의 `from_field` 와 표·목록 함수의 `field` 가 읽는 이름."""
    if functions.is_function(node):
        return functions.output_fields(node)
    if _is_human(node):
        return _HUMAN_FIELDS
    if aggregation.spec_of(node) is not None:
        return aggregation.FIELDS
    schema = node.get("output_schema") if isinstance(node, dict) else None
    return tuple(schema) if isinstance(schema, dict) else ()


def _function_condition_problem(node: dict[str, Any], cond: str) -> Optional[str]:
    """결정론 노드에서 나가는 조건이 그 함수의 출력을 볼 수 없는 모양이면 그 까닭(영문), 아니면 None."""
    parsed = parse_condition(cond)
    if parsed is None:
        return None
    path, op, _literal = parsed
    name = (node.get("function") or {}).get("name")
    if path == TEXT_SUBJECT:
        return None
    keys = functions.output_fields(node)
    if not keys:
        return None                     # 글을 내는 함수 — JSON 조건 자체가 위에서 ERROR 다
    if path.split(".", 1)[0] not in keys:
        return (f"function '{name}' outputs {', '.join(keys)} — output.{path} is never set, so the condition is "
                f"always {'false' if op == '==' else 'true'}")
    return None


# 결정론 노드에 뜻이 없는 칸(D132) — 모델·프롬프트·세션·권한·작업 폴더는 모델을 부르는 노드의 것이다
_MODEL_NODE_FIELDS = (
    "evals", "agent_evals", "repository_bundles", "agent_repository_bundles", "team_repository_bundles",
    "model", "agent_ref", "role_prompt", "role_file", "prompt", "soul", "skills", "agent_skills", "rubric", "mcp",
    "output_contract", "output_schema", "effort", "task_kind", "dynamic_workflow", "fanout_limits", "fallback_models",
    "memory", "memory_window", "session_scope", "transport", "harness_mode", "permission", "network", "workspace",
    "requires_workspace", "timeout_seconds", "is_template", "assign", "prefer", "raw", "orchestrator",
)


def _check_functions(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    loop_edges: set[int],
    node_by_id: dict[str, dict[str, Any]],
    group_members: set[str],
    errors: list[str],
    warnings: list[str],
) -> None:
    """결정론 노드(`kind: "function"`, D132)의 선언과 배선.

    ERROR 는 "돌 수 없다" 다 — 모르는 함수·빠진 인자·읽지 않는 인자·모델 노드의 칸·입력 없음·`pick` 의 판정자가 입력에 없음.
    WARNING 은 "돌지만 뜻대로가 아니다" 다 — 표를 셀 필드가 상류의 스키마에 없으면 그 상류는 늘 빠진 표다.
    """
    fns = [n for n in nodes if functions.is_function(n)]
    if not fns:
        return
    for n in fns:
        nid = n.get("id")
        for problem in functions.problems(n):
            errors.append(f"Node '{nid}': {problem}")
        extra = [k for k in _MODEL_NODE_FIELDS if k in n and n.get(k) not in (None, [], False, {})]
        if isinstance(n.get("network"), bool) and "network" not in extra:
            extra.append("network")      # `network: false` 도 뜻 없는 칸이다 — 위 거름은 False 를 비어 있는 값으로 건너뛴다(D406)
        if extra:
            errors.append(f"Node '{nid}': a function node runs no model — remove {', '.join(extra)}")
        if nid in group_members:
            errors.append(f"Node '{nid}': a function node cannot be a member of a parallel group — "
                          "it reads the members' outputs, so it goes after the group")
        incoming = [e for i, e in enumerate(edges)
                    if e.get("to") == nid and i not in loop_edges and e.get("spawn") is None]
        if any(e.get("to") == nid and e.get("spawn") is not None for e in edges):
            errors.append(f"Node '{nid}': a function node cannot be a spawn target")
        sources = [e.get("from") for e in incoming]
        if not sources:
            errors.append(f"Node '{nid}': a function node needs at least one incoming edge — it has nothing to read")
            continue
        spec = functions.spec_of(n)
        decl = n.get("function") if isinstance(n.get("function"), dict) else {}
        if spec is None or functions.problems(n):
            continue
        name = decl.get("name")
        readers = list(sources)
        if name in ("pick", "release"):
            selector = decl.get("selector")
            if selector not in sources:
                errors.append(f"Node '{nid}': function '{name}' reads its choice from '{selector}', but no edge "
                              f"brings '{selector}' into '{nid}'")
                continue
            others = [s for s in sources if s != selector]
            if name == "pick" and len(others) < 1:
                errors.append(f"Node '{nid}': function 'pick' has no candidate — connect the nodes to choose from")
            if name == "release" and len(others) != 1:
                errors.append(f"Node '{nid}': function 'release' passes exactly one input through — connect one node "
                              f"besides '{selector}' (now {len(others)})")
            readers = [selector]
        if name in ("vote", "collect", "pick", "release"):
            top = str(decl.get("field") or "").split(".", 1)[0]
            for src_id in readers:
                src = node_by_id.get(src_id) or {}
                if _is_block(src):
                    continue                        # 블록의 출구는 전개 뒤에야 안다
                what = {"vote": "ballot", "collect": "list", "release": "verdict"}.get(name, "choice")
                if _contract_of(src) != "structured_json" and not _is_human(src):
                    warnings.append(f"Node '{nid}': function '{name}' reads output.{top} from '{src_id}', which "
                                    f"outputs prose — it never gives a {what}")
                elif top not in _output_keys(src):
                    warnings.append(f"Node '{nid}': function '{name}' reads output.{top}, but '{src_id}' does not "
                                    f"declare that field in its output_schema — it never gives a {what}")


def _forward_sources(nid: Any, edges: list[dict[str, Any]], loop_edges: set[int]) -> list[str]:
    return [str(e.get("from")) for i, e in enumerate(edges)
            if e.get("to") == nid and i not in loop_edges and e.get("spawn") is None]


def _check_aggregates(
    nodes: list[dict[str, Any]],
    node_ids: list[str],
    edges: list[dict[str, Any]],
    loop_edges: set[int],
    node_by_id: dict[str, dict[str, Any]],
    group_members: set[str],
    groups: list[dict[str, Any]],
    errors: list[str],
    warnings: list[str],
) -> None:
    """집계 노드(`aggregate`, D563)의 선언과 배선. ERROR 는 돌 수 없는 선언이고 WARNING 은 돌지만 병렬 + 집계가 되지 않는 배선이다."""
    group_of = {m: g.get("id") for g in groups for m in g.get("nodes") or []}
    for node in nodes:
        decl = aggregation.spec_of(node)
        if decl is None:
            continue
        nid = node.get("id")
        incoming = _forward_sources(nid, edges, loop_edges)
        wrong = aggregation.problems(node, incoming, [n.get("id") for n in nodes if n.get("is_template")])
        errors.extend(f"Node '{nid}': {problem}" for problem in wrong)
        if wrong:
            continue
        names = aggregation.candidates_of(decl, incoming)
        workers = [c for c in names if not (node_by_id.get(c) or {}).get("is_template")]
        if len(workers) > 1 and (any(c not in group_members for c in workers) or len({group_of[c] for c in workers}) > 1):
            warnings.append(f"Node '{nid}': its candidates run one after another — put {', '.join(workers)} in one parallel group")
        loops = [e for i, e in enumerate(edges) if i in loop_edges and e.get("from") == nid]
        if decl.get("pass_score") is not None and not any("decision" in str(e.get("condition") or "") for e in loops):
            warnings.append(f"Node '{nid}': pass_score can decide retry, but no loop edge reads output.decision — add one, or the run stops here")
        for loop in loops:
            body = graph_util.loop_body(node_ids, edges, loop.get("to"), nid)
            missed = [c for c in workers if c not in body]
            if missed:
                warnings.append(f"Node '{nid}': the loop to '{loop.get('to')}' does not run {', '.join(missed)} again — "
                                "send it back to a node before the workers")


def _check_unjoined_fan_out(
    struct: dict[str, Any],
    node_ids: list[str],
    edges: list[dict[str, Any]],
    loop_edges: set[int],
    node_by_id: dict[str, dict[str, Any]],
    group_members: set[str],
    warnings: list[str],
) -> None:
    """한 노드에서 갈라져 한 노드로 모이는 일꾼이 그룹 밖이면 알린다 — 그룹이 아닌 노드는 선언 순서로 하나씩 돈다(E-7). 그림은 병렬처럼 보인다."""
    if int((struct.get("policy") or {}).get("max_parallel") or 4) < 2:
        return
    def plain(nid: str) -> bool:
        node = node_by_id.get(nid) or {}
        return nid not in group_members and not node.get("is_template") and not _is_human(node) and not functions.is_function(node)

    forward = [e for i, e in enumerate(edges) if i not in loop_edges and e.get("spawn") is None]
    seen: set[tuple[str, ...]] = set()
    for source in node_ids:
        by_consumer: dict[str, list[str]] = {}
        branches = [str(e.get("to")) for e in forward if e.get("from") == source and e.get("condition") is None and plain(str(e.get("to")))]
        for branch in branches:
            for e in forward:
                if e.get("from") == branch:
                    by_consumer.setdefault(str(e.get("to")), []).append(branch)
        for consumer, workers in by_consumer.items():
            # 한 일꾼이 다른 일꾼을 기다리면 함께 돌 수 없다 — 묶으면 그룹 순환 ERROR 다. 서로 모르는 일꾼만 센다
            pair = tuple(w for w in sorted(set(workers))
                         if w != consumer and w not in graph_util.forward_reachable(node_ids, edges, set(workers) - {w}))
            if len(pair) > 1 and pair not in seen:
                seen.add(pair)
                warnings.append(f"Nodes {', '.join(pair)} branch from '{source}' and meet at '{consumer}', but they run one after "
                                "another — put them in a parallel group to run them together")


def _check_shadowed_loops(node_ids: list[str], edges: list[dict[str, Any]], loop_edges: set[int], warnings: list[str]) -> None:
    """한 판정 노드에서 같은 조건으로 나가는 루프의 본문이 겹치면 알린다 — 루프는 차례로 돌아, 앞 루프가 판정을 바꾸면 뒤 루프는 돌지 않는다."""
    seen: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for i in sorted(loop_edges):
        edge = edges[i]
        if edge.get("condition") is not None:
            seen.setdefault((edge.get("from"), edge.get("condition")), []).append(edge)
    for (source, _), loops in seen.items():
        for later in loops[1:]:
            first = loops[0]
            if graph_util.loop_body(node_ids, edges, first.get("to"), source) & graph_util.loop_body(node_ids, edges, later.get("to"), source):
                warnings.append(f"Node '{source}': the loop to '{later.get('to')}' repeats the condition of the loop to '{first.get('to')}' — "
                                "loops run in turn, so it runs only if the first one gives up. Send one loop to the node before both")


def _check_dispatch(
    node_ids: list[str],
    edges: list[dict[str, Any]],
    loop_edges: set[int],
    node_by_id: dict[str, dict[str, Any]],
    group_members: set[str],
    plan: dict[str, tuple[list[int], set[str]]],
    errors: list[str],
    warnings: list[str],
) -> None:
    """감독자 루프(`dispatch: true`, D137)의 선언과 배선.

    러너는 감독자를 한 번 돌린 뒤 회차마다 담당 영역만 다시 판정해 돌리고, 담당이 돌아오면 감독자를 다시 부른다. 그 의미가
    서려면 영역이 닫혀 있어야 한다 — 영역 밖에서 영역 노드를 다시 돌리는 루프·그룹·다른 감독자가 끼면 누가 무엇을 돌리는지가
    둘이 된다. 여기 ERROR 는 전부 "그러면 러너가 두 주인을 섬긴다" 는 뜻이다.
    """
    for nid in [n for n in node_ids if (node_by_id.get(n) or {}).get("dispatch")]:
        n = node_by_id[nid]
        if n.get("kind") not in (None, "agent") or n.get("is_template"):
            errors.append(f"Node '{nid}': only an agent node can pick the next worker each round (dispatch)")
            continue
        if nid in group_members:
            errors.append(f"Node '{nid}': a dispatch node cannot be in a parallel group")
        rets, region = plan.get(nid, ([], set()))
        for i in sorted(loop_edges):
            e = edges[i]
            if e.get("to") == nid and (node_by_id.get(e.get("from")) or {}).get("is_template"):
                errors.append(f"Loop {e.get('from')}->{nid}: an aggregation loop cannot return to dispatch node "
                              f"'{nid}' — send it back to the node that spawns '{e.get('from')}'")
        if not rets:
            errors.append(f"Node '{nid}': dispatch needs a loop edge back from each worker — draw worker → '{nid}' "
                          "with max_iterations")
            continue
        for i in rets:
            e = edges[i]
            if e.get("condition") is not None:
                errors.append(f"Loop {e.get('from')}->{nid}: a return edge into dispatch node '{nid}' takes no "
                              f"condition — the round ends when the worker finishes and '{nid}' decides what runs next")
            if e.get("max_iterations") is None:
                errors.append(f"Loop {e.get('from')}->{nid}: a return edge into dispatch node '{nid}' needs "
                              "max_iterations — each return spends one round of that budget")
        own_loops = [f"{edges[i].get('from')}->{edges[i].get('to')}" for i in sorted(loop_edges)
                     if edges[i].get("from") == nid]
        if own_loops:
            errors.append(f"Node '{nid}': a dispatch node cannot also check a loop ({', '.join(own_loops)}) — "
                          "what it picks is its outgoing branches")
        if any(e.get("from") == nid and e.get("spawn") is not None for e in edges):
            errors.append(f"Node '{nid}': a dispatch node cannot spawn — put the spawn on a worker it picks")
        out = [e for i, e in enumerate(edges)
               if i not in loop_edges and e.get("from") == nid and e.get("spawn") is None]
        if not any(e.get("to") in region and e.get("condition") is not None for e in out):
            errors.append(f"Node '{nid}': dispatch needs a condition on its edge to each worker it can pick — "
                          "none of its edges into the loop has one")
        for e in out:
            if e.get("to") in region and e.get("condition") is None:
                warnings.append(f"edge {nid}->{e.get('to')}: no condition — '{e.get('to')}' runs in every round "
                                f"of dispatch node '{nid}'")
        ancestors = graph_util.reverse_reachable(node_ids, edges, nid)
        for r in sorted(region):
            rn = node_by_id.get(r) or {}
            if r in group_members:
                errors.append(f"Node '{r}': it is a worker of dispatch node '{nid}', so it cannot be in a parallel group")
            if rn.get("dispatch"):
                errors.append(f"Node '{r}': dispatch loops cannot nest — '{r}' is inside the loop of '{nid}'")
            for i, e in enumerate(edges):
                src = e.get("from")
                if (i in loop_edges or e.get("to") != r
                        or src == nid or src in region or src in ancestors):
                    continue
                errors.append(f"edge[{i}] {src}->{r}: '{src}' feeds a worker of dispatch node '{nid}' but "
                              f"'{nid}' does not wait for it — connect '{src}' into '{nid}' (or upstream of it)")
        direct_aggs = graph_util.direct_aggregation_edge_indices(
            [node_by_id[x] for x in node_ids if x in node_by_id], edges,
        )
        for i in sorted(loop_edges):
            e = edges[i]
            u, v = e.get("from"), e.get("to")
            if i in rets or i in direct_aggs:
                continue
            if u in region and v in region:
                continue                    # 담당 안의 재시도 루프 — 담당이 돌 때 그 안에서 돈다
            if u in region or v in region:
                errors.append(f"Loop {u}->{v}: crosses the edge of the dispatch loop of '{nid}' — inside it only "
                              f"'{nid}' decides what runs; keep the loop inside, or return to '{nid}'")
                continue
            if v == nid:
                continue
            inside = graph_util.loop_body(node_ids, edges, v, u) & region
            if inside and nid not in graph_util.loop_body(node_ids, edges, v, u):
                errors.append(f"Loop {u}->{v}: re-runs {', '.join(sorted(inside))} inside the dispatch loop of "
                              f"'{nid}' without re-running '{nid}'")


def _check_loop_toggles(
    edges: list[dict[str, Any]],
    loop_edges: set[int],
    node_by_id: dict[str, dict[str, Any]],
    returns: set[int],
    warnings: list[str],
    *,
    fresh_run: bool,
) -> None:
    """루프 엣지의 토글(D139 — `fresh_context`·`share_round`)과 에스컬레이션 정책이 먹는 자리인가. 재시도 루프에서만 뜻이 있다."""
    for i, e in enumerate(edges):
        on = [k for k in ("fresh_context", "share_round") if e.get(k)]
        where = f"edge {e.get('from')}->{e.get('to')}"
        if on:
            if i not in loop_edges:
                warnings.append(f"{where}: {' and '.join(on)} only works on a loop edge — ignored")
            elif (node_by_id.get(e.get("from")) or {}).get("is_template"):
                warnings.append(f"{where}: {' and '.join(on)} does nothing on an aggregation loop — ignored")
            elif i in returns:
                warnings.append(f"{where}: {' and '.join(on)} does nothing on a return edge into a dispatch node — ignored")
        threshold = escalation_threshold(e)
        if threshold is not None:
            if i not in loop_edges:
                warnings.append(f"{where}: escalation only works on a conditional loop edge — ignored")
            elif (node_by_id.get(e.get("from")) or {}).get("is_template"):
                warnings.append(f"{where}: escalation does nothing on an aggregation loop — ignored")
            elif i in returns:
                warnings.append(f"{where}: escalation does nothing on a return edge into a dispatch node — ignored")
            elif e.get("condition") is None:
                warnings.append(f"{where}: escalation requires a repeat condition — ignored on fixed-count loops")
            elif fresh_run and len(loop_edges) == 1 and e.get("max_iterations") is not None:
                # 최초 판정은 재시도 전에 이미 받았다. 중첩 루프는 재진입 때 새 판정을 더 받을 수 있다.
                src, dst = node_by_id.get(e["from"]), node_by_id.get(e["to"])
                if not src or not dst or dst.get("is_template") or not is_valid_condition(e["condition"]):
                    continue
                if not (is_text_condition(e["condition"]) or _is_human(src) or _contract_of(src) == "structured_json"):
                    continue
                retries = int(e["max_iterations"])
                checks = retries + 1
                if threshold > checks:
                    warnings.append(
                        f"{where}: Inbox escalation after {threshold} failures is unreachable on a new run "
                        f"({retries} {'retry' if retries == 1 else 'retries'} · {checks} checks max). "
                        f"Set Failures before asking to {checks} or less."
                    )


def _is_block(node: Any) -> bool:
    """조직 블록 — agent 프리미티브가 아니라 전개 대상인 노드."""
    from backend.composite import BLOCK_KINDS

    return isinstance(node, dict) and node.get("kind") in BLOCK_KINDS


def _sub_of(node: dict[str, Any], lookup: Any) -> Optional[dict[str, Any]]:
    """블록 노드 → 하위 구조. 평탄기와 **같은 함수**를 쓴다(판정 기준 통일)."""
    from backend.composite import resolve_block

    return resolve_block(node, lookup)


def _effective_entry_count(sub: dict[str, Any], lookup: Any, depth: int = 0) -> int:
    """전개 후 실제 entry 수 — entry 가 조직 블록이면 그 참조 조직의 entry 수로 치환(재귀).

    flatten 은 하위를 먼저 전개한 뒤 entry 를 세므로, validator 도 같은 기준으로 세야
    '검증 통과·실행 400' 불일치가 안 생긴다(적대리뷰 2026-07-13). 해석 불가(소실·깊이)는
    비관적으로 2 반환 — 다중 entry 금지 규칙이 먼저 걸리게(fail-safe).
    """
    from backend.composite import MAX_DEPTH

    if depth > MAX_DEPTH:
        return 2
    g = sub.get("graph") or {}
    entries = graph_util.entries_of(g.get("nodes") or [], g.get("edges") or [])
    by_id = {n.get("id"): n for n in g.get("nodes") or []}
    total = 0
    for ent in entries:
        n = by_id.get(ent) or {}
        if _is_block(n):
            inner = _sub_of(n, lookup)
            total += _effective_entry_count(inner, lookup, depth + 1) if inner else 2
        else:
            total += 1
    return total


def _entry_lands_in_group(sub: dict[str, Any], lookup: Any, depth: int = 0) -> bool:
    """전개 후 조직 블록의 실효 entry 가 병렬 그룹 멤버로 귀결되는지(재귀).

    flatten 은 블록으로 들어오는 엣지를 각 entry 로 복제한다(condition 보존) — entry 가
    그룹 멤버면(debate 형 조직의 표준 형태) '조건 엣지 → 그룹 멤버'(v1 금지)가 전개 후에야
    나타나 '저장 통과·실행 400' 이 된다. 저장 시점 검사용. entry 가 중첩 org 면 그 참조
    조직의 entry 로 재귀. 해석 불가(소실·깊이 초과)는 False(다른 규칙이 먼저 거부).
    """
    from backend.composite import MAX_DEPTH

    if depth > MAX_DEPTH or not isinstance(sub, dict):
        return False
    g = sub.get("graph") or {}
    entries = graph_util.entries_of(g.get("nodes") or [], g.get("edges") or [])
    members = {m for grp in g.get("parallel_groups") or [] for m in grp.get("nodes") or []}
    by_id = {n.get("id"): n for n in g.get("nodes") or []}
    for ent in entries:
        if ent in members:
            return True
        n = by_id.get(ent) or {}
        if _is_block(n):
            inner = _sub_of(n, lookup)
            if inner is not None and _entry_lands_in_group(inner, lookup, depth + 1):
                return True
    return False


def _pool_differs(struct: dict[str, Any], pool: dict[str, Any]) -> bool:
    """풀 보기가 원본과 다른가 — 엣지 · 병렬 그룹 · 종착 후보 · 출구 가운데 하나라도. 같으면 원본을 그대로 잰다(풀 보기의 풀 보기는 자기 자신이다)."""
    a, b = struct.get("graph") or {}, pool.get("graph") or {}
    return any(a.get(k) != b.get(k) for k in ("edges", "parallel_groups", "final_outputs", "final_output"))


def _pool_problems(struct: dict[str, Any], registry_dir: Path) -> tuple[list[str], list[str]]:
    """풀로 도는 팀(동적 · 스웜)의 원본 규칙 — (오류, 경고). 어느 쪽도 아니면 둘 다 비었다."""
    def lookup(aid: str) -> Optional[dict[str, Any]]:
        return _load_agent_doc(registry_dir, aid)

    of_dynamic, of_swarm = orchestration.problems(struct, agent_lookup=lookup), swarm.problems(struct, agent_lookup=lookup)
    return [*of_dynamic[0], *of_swarm[0]], [*of_dynamic[1], *of_swarm[1]]


def _run_shape(sub: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """블록이 실행에서 펼쳐질 모양 — 동적 팀(D644)은 평탄화처럼 지휘자 루프로, 스웜(D765)은 코디네이터와 일꾼으로 컴파일한 것(출구는 지휘자 · 코디네이터다). 입구 · 출구 · 병렬 그룹 판정이
    평탄화와 같은 기준이 되게 한다(교차 검토 2회차 P2 — 원본 멤버를 출구로 보아 지휘자의 JSON 출구에 건 분기를 막았다). 컴파일은 스키마를 통과한
    문서에만 한다 — 실행도 검증을 지난 문서만 컴파일한다. 스키마나 풀 규칙을 어긴 원본은 그대로 둔다 — 재귀 검증이 그 오류를 낸다(3 · 4회차 P2 —
    잘못된 칸이 컴파일에서 ValueError · AttributeError 로 샜다)."""
    if sub is None or not orchestration.is_pool(sub):
        return sub
    if Draft202012Validator is None or next(Draft202012Validator(load_schema()).iter_errors(sub), None) is not None:
        return sub
    try:
        return swarm.compile_swarm(sub) if swarm.settings_of(sub) is not None else orchestration.compile_dynamic(sub)
    except orchestration.OrchestrationError:
        return sub


def _shape_parts(shape: Any) -> tuple[dict[str, Any], dict[str, dict[str, Any]], set[str]]:
    """(그래프, id → 노드, 지휘자 id) — 지휘자는 컴파일한 모양이 `meta.expansion.conductors` 에 적은 id 다. 모양이 아니면 빈 것."""
    if not isinstance(shape, dict) or not isinstance(shape.get("graph"), dict):
        return {}, {}, set()
    g = shape["graph"]
    nodes = {n["id"]: n for n in g.get("nodes") or [] if isinstance(n, dict) and isinstance(n.get("id"), str)}
    # 기록은 열린 메타데이터라 손으로 적힌 값이 있을 수 있다 — 모양이 맞고(`conductor_records`) 실제로 감독자 노드인 것만 지휘자로 센다(6회차 P2)
    conductors = {r["conductor"] for r in orchestration.conductor_records(shape)
                  if (nodes.get(r["conductor"]) or {}).get("dispatch") is True}
    return g, nodes, conductors


def _ends_in_conductor(shape: Optional[dict[str, Any]], lookup: Any, which: str, depth: int = 0) -> bool:
    """블록의 실제 입구(`which="entry"`) · 출구(`"exit"`)가 동적 팀의 지휘자로 풀리는가 — 그 자리가 다시 블록이면 그 블록의 같은 자리를 따라간다
    (평탄화가 들어오는 엣지를 입구마다 복제하고 나가는 엣지를 출구에서 내보내는 것과 같은 길). 고정 팀으로 감싸도 입구 · 출구가 지휘자면 바깥 루프가
    지휘자의 돌아오는 엣지로 흡수된다(4회차 P2)."""
    from backend.composite import MAX_DEPTH

    g, by_id, conductors = _shape_parts(shape)
    if not by_id or depth > MAX_DEPTH:
        return False
    edges = [e for e in g.get("edges") or [] if isinstance(e, dict)]
    ends = graph_util.entries_of(list(by_id.values()), edges) if which == "entry" else [g.get("final_output")]
    for nid in ends:
        if nid in conductors:
            return True
        node = by_id.get(nid)
        if node is not None and _is_block(node) and _ends_in_conductor(_sub_of(node, lookup), lookup, which, depth + 1):
            return True
    return False


def _contains_conductor(shape: Optional[dict[str, Any]], lookup: Any, depth: int = 0) -> bool:
    """블록이 펼쳐지면 어딘가에 동적 팀의 지휘자가 서는가(입구 · 출구가 아니어도) — 바깥 감독자 루프 안에 두면 감독자 루프가 중첩된다(5회차 P2)."""
    from backend.composite import MAX_DEPTH

    _g, by_id, conductors = _shape_parts(shape)
    if not by_id or depth > MAX_DEPTH:
        return False
    if conductors & set(by_id):
        return True
    return any(_is_block(n) and _contains_conductor(_sub_of(n, lookup), lookup, depth + 1) for n in by_id.values())


def _resolve_exit_agent(sub: dict[str, Any], lookup: Any, depth: int = 0) -> Optional[dict[str, Any]]:
    """출구(final_output) 노드가 조직 블록이면 참조 체인을 따라 실제 agent exit 를 해석.

    조건 루프·spawn.from_field 검사가 중첩 org exit 에서 false-positive 경고를 내지 않게
    (적대리뷰 2026-07-13). 해석 불가 시 None(검사 생략).
    """
    from backend.composite import MAX_DEPTH

    while depth <= MAX_DEPTH:
        g = sub.get("graph") or {}
        exit_node = next((n for n in g.get("nodes") or []
                          if n.get("id") == g.get("final_output")), None)
        if exit_node is None or not _is_block(exit_node):
            return exit_node
        sub = _sub_of(exit_node, lookup)
        if sub is None:
            return None
        depth += 1
    return None


# 조직 블록에 설정할 수 없는 agent 전용 필드(§7c) — 블록은 순수 컨테이너+브리핑
_AGENT_ONLY_FIELDS = (
    "evals", "agent_evals", "repository_bundles", "agent_repository_bundles", "team_repository_bundles",
    "model", "skills", "agent_skills", "soul", "rubric", "output_contract", "output_schema",
    "memory", "effort", "task_kind", "is_template", "assign", "prefer", "display_field", "timeout_seconds",
    "swarm",                            # D765 — 코디네이터는 모델을 부르는 노드다
    "harness_mode", "role_file",       # D111 — 에이전트 노드의 것이다. 블록(org)에는 뜻이 없다
    "memory_window",                    # S13 — API 에이전트의 기억 창
    "fanout_limits",                    # D130 — 벤더 CLI 안의 자식 에이전트 상한. 블록에는 돌릴 CLI 가 없다
)


def _reserved_id_errors(struct: dict[str, Any], errors: list[str], label: str = "") -> None:
    """전개 구분자('.')·스포너('#') 예약 문자 검사 — 조직 블록 전개 대상 구조에만 적용."""
    from backend.composite import SEP

    g = struct.get("graph") or {}
    pre = f"{label}: " if label else ""
    for n in g.get("nodes") or []:
        nid = n.get("id") or ""
        if SEP in nid or "#" in nid:
            errors.append(f"{pre}Node '{nid}': id cannot contain '.' or '#' inside a structure "
                          "expanded as an organization block (reserved separators)")
    for grp in g.get("parallel_groups") or []:
        gid = grp.get("id") or ""
        if SEP in gid or "#" in gid:
            errors.append(f"{pre}parallel_group '{gid}': id cannot contain '.' or '#' "
                          "(reserved separators)")


def _check_composites(
    struct: dict[str, Any],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    loop_edges: set[int],
    registry_dir: Path,
    errors: list[str],
    warnings: list[str],
    structure_lookup: Any,
    _stack: tuple,
    _visited: Optional[set],
) -> None:
    comps = [n for n in nodes if _is_block(n)]
    if not comps:
        return
    from backend.composite import MAX_DEPTH

    if structure_lookup is None:  # 폴백 — 순환 import 회피용 지연 import
        from backend import storage as _st

        structure_lookup = _st.get_structure

    def _label(node: dict[str, Any]) -> str:
        return f"Organization block '{node.get('id')}'"

    def shape_lookup(ref: Any) -> Optional[dict[str, Any]]:
        return _run_shape(structure_lookup(ref))

    # 이 그래프의 감독자 담당 영역(D137) — 정의는 graph_util 하나다(불변식 4)
    worker_of = {r: d for d, (_rets, region) in graph_util.dispatch_plan(nodes, edges).items() for r in region}

    # 예약 문자(이 구조 자체) + 금지 필드/조합
    _reserved_id_errors(struct, errors)
    comp_ids = {c.get("id") for c in comps}
    by_block_id = {c.get("id"): c for c in comps}
    for c in comps:
        bad = [k for k in _AGENT_ONLY_FIELDS if k in c and c.get(k) not in (None, [], False)]
        if bad:
            errors.append(f"{_label(c)}: agent-only fields not allowed — {', '.join(bad)}")
        for key in ("permission", "network"):
            # 블록은 순수 컨테이너라 이 칸이 닿지 않는다 - 평탄화가 블록 노드를 지우고 하위 노드는 자기 값과 부모 run 의 것을 따른다. 조용히 버리면 블록에 `permission: research` 를
            # 단 사람이 하위 팀이 읽기 전용이 되었다고 믿는다(D406). 에러로 막지는 않는다(예전에 저장한 팀이 깨지지 않게) - `network: false` 도 요청이라 None 만 거른다
            if c.get(key) is not None:
                warnings.append(f"{_label(c)}: {key} is ignored on an organization block — set it on the nodes inside the nested team")
        if c.get("inputs"):
            warnings.append(f"{_label(c)}: inputs is ignored (edges decide the input)")
    for g in groups:
        for m in g.get("nodes") or []:
            if m in comp_ids:
                errors.append(
                    f"parallel_group '{g.get('id')}': {_label(by_block_id[m])} cannot be a "
                    "member of a parallel group (v1)")
    for i, e in enumerate(edges):
        if e.get("spawn") is not None and e.get("to") in comp_ids:
            errors.append(
                f"edge[{i}]: spawn target '{e.get('to')}' is {_label(by_block_id[e['to']])} "
                "— not allowed as a fan-out target (v1)")

    # 참조 실재·순환·깊이 + 하위 재귀 검증 + 출구/entry 기반 의미 검사
    root_id = str((struct.get("meta") or {}).get("id") or "")
    stack = _stack or ((root_id,) if root_id else ())
    visited = _visited if _visited is not None else set()
    for c in comps:
        cid = c.get("id")
        label = _label(c)
        ref = c.get("org_ref")
        if not ref:
            continue  # 스키마가 이미 required 로 거부
        if ref in stack:
            errors.append(
                f"{label}: circular organization reference — {' → '.join(stack + (ref,))}")
            continue
        if len(stack) > MAX_DEPTH:
            errors.append(f"{label}: organization nesting deeper than {MAX_DEPTH}")
            continue
        sub = structure_lookup(ref)
        if sub is None:
            errors.append(f"{label}: referenced organization '{ref}' not found")
            continue

        shape = _run_shape(sub)
        sub_g = shape.get("graph") or {}
        # 지휘자가 서는 동적 블록(D644) — 지휘자가 회차를 돌리므로 바깥 루프가 그 블록으로 들어오거나 나갈 수 없고(들어오는 루프는 지휘자의 돌아오는
        # 엣지로 흡수되고, 나가는 루프는 감독자가 루프를 판정하게 된다) 병렬 그룹에 들 수 없다(감독자는 그룹 밖이다). 교차 검토 3회차 P2
        entry_conducts = _ends_in_conductor(shape, shape_lookup, "entry")
        exit_conducts = _ends_in_conductor(shape, shape_lookup, "exit")
        if (entry_conducts or exit_conducts) and any(cid in (g.get("nodes") or []) for g in groups):
            errors.append(f"{label} starts or ends at a dynamic team's conductor, so it cannot be in a parallel group — the conductor runs "
                          "its members itself")
        if cid in worker_of and _contains_conductor(shape, shape_lookup):
            errors.append(f"{label} is a worker of dispatch node '{worker_of[cid]}' but runs a dynamic team's conductor inside — dispatch "
                          f"loops cannot nest; move it out of the rounds of '{worker_of[cid]}' or switch that team to Workflow")
        # entry 수는 '전개 후' 기준(중첩 org entry 를 재귀 치환), exit 는 org 체인을 따라
        # 실제 agent 노드로 해석 — flatten 과 판정 기준 통일(적대리뷰 2026-07-13). 동적 팀은 컴파일한 모양으로 잰다(D644)
        n_entries = _effective_entry_count(shape, shape_lookup)
        exit_node = _resolve_exit_agent(shape, shape_lookup)

        # 하위 id 도 전개 시 접두되므로 예약 문자 검사
        _reserved_id_errors(sub, errors, label=f"{label}→'{ref}'")
        if (sub.get("meta") or {}).get("status") == "draft":
            warnings.append(f"{label}: referenced organization '{ref}' is a draft (unverified)")

        # 지운 패턴 블록을 품은 팀은 아래 재귀 검증이 거절한다. 잘못된 출구를 prose 로 해석해 엉뚱한 수정 안내를 먼저 내지 않는다.
        for i, e in enumerate([] if _legacy_pattern_indices(sub) else edges):
            to_c, from_c = e.get("to") == cid, e.get("from") == cid
            if exit_conducts and from_c and e.get("spawn") is not None:
                errors.append(f"edge[{i}] {cid}->{e.get('to')}: {label} ends at a dynamic team's conductor, which cannot spawn — put the spawn "
                              "after a node that follows the block")
            if i in loop_edges and ((to_c and entry_conducts) or (from_c and exit_conducts)):
                errors.append(f"Loop {e.get('from')}->{e.get('to')}: {label} starts or ends at a dynamic team's conductor, which already "
                              "runs the rounds, so a loop cannot go into or out of it — put the loop inside that team or switch it to Workflow")
                continue
            if to_c and from_c and n_entries > 1:
                errors.append(f"{label}: self-loop on a multi-entry block is unsupported in v1")
            elif to_c and i in loop_edges and n_entries > 1:
                errors.append(f"Loop-back targets the multi-entry {label} — unsupported in v1")
            # 정방향 조건 엣지 → 블록(D33): flatten 이 이 엣지를 각 entry 로 복제하므로
            # (전개된) entry 가 병렬 그룹 멤버면 '조건 엣지 → 그룹 멤버'(v1 금지)가 된다 —
            # 저장 통과·실행 400 분열이 안 생기게 저장 시점에 ERROR 로 앞당긴다.
            if (to_c and not from_c and i not in loop_edges
                    and e.get("condition") is not None
                    and _entry_lands_in_group(shape, shape_lookup)):
                errors.append(
                    f"edge[{i}] {e.get('from')}->{cid}: a conditional branch edge enters {label}, "
                    "whose expanded entry is a parallel group member — conditional branches into "
                    "parallel group members are unsupported in v1 (put a single entry node in "
                    "front of the group)")
            # 텍스트 술어(S6)는 블록 출구의 원문을 보므로 계약과 무관하다 — 아래 둘 다 예외.
            text_cond = e.get("condition") is not None and is_text_condition(e.get("condition"))
            if from_c and i in loop_edges and e.get("condition") is not None and not text_cond:
                if exit_node is not None and _contract_of(exit_node) != "structured_json":
                    warnings.append(
                        f"Loop {cid}->{e.get('to')}: the repeat condition is only evaluated when "
                        f"the exit node of '{cid}' ('{sub_g.get('final_output')}') outputs JSON "
                        "— it is prose now. Either switch the output format, or judge the prose "
                        "itself with a text predicate: text not contains 'LGTM'")
            # 정방향 분기 조건(D33): 블록 출구 계약이 prose 면 평가 불가 — ERROR
            if from_c and i not in loop_edges and e.get("condition") is not None and not text_cond:
                if exit_node is not None and _contract_of(exit_node) != "structured_json":
                    errors.append(
                        f"edge[{i}] {cid}->{e.get('to')}: a forward branch condition needs the "
                        f"exit node of {label} ('{sub_g.get('final_output')}') to output JSON — "
                        "it is prose now (the branch is always skipped). Either switch the output "
                        "format, or judge the prose itself with a text predicate: "
                        "text contains 'SIMPLE'")
            if from_c and e.get("spawn") is not None:
                ff = (e.get("spawn") or {}).get("from_field")
                if exit_node is not None and ff not in (exit_node.get("output_schema") or {}):
                    warnings.append(
                        f"edge[{i}]: spawn.from_field '{ff}' is not in the output_schema of the "
                        f"exit node of {label}")

        # 하위 구조 재귀 검증(1회) — 오류는 접두해 승격, 경고도 전달.
        if ref not in visited:
            visited.add(ref)
            sres = validate_structure(
                sub, registry_dir=registry_dir, structure_lookup=structure_lookup,
                _stack=stack + (ref,), _visited=visited,
            )
            for er in sres.errors:
                errors.append(f"{label}→'{ref}': {er}")
            for w in sres.warnings:
                warnings.append(f"{label}→'{ref}': {w}")


def _check_adapter_capabilities(
    node: dict[str, Any],
    nid: Any,
    aid: Optional[str],
    entries_by_id: dict[str, dict[str, Any]],
    agent_doc: Any,
    warnings: list[str],
) -> None:
    """어댑터 능력 선언(A-13)으로 "고른 것이 실제로 먹는가" 를 본다 — 벤더를 섞는 팀에서 조용히 사라지는 선택.

    - 노드(또는 그 에이전트의 하네스)가 MCP 서버를 골랐는데 실행 어댑터가 노드 MCP 를 쓰지 않으면 그 노드는 도구 없이 돈다
      (codex·kimi·grok·agy·external·anthropic 이 그렇다 — 2026-09-25 감사).
    - 노드가 `plan`·`edits` 를 명시했는데 어댑터가 **그 단을** 강제하지 못하면(`prompt-only`) 그 권한은 프롬프트의 부탁일
      뿐이다. 판정은 단마다다(D130) — kimi 는 plan 을 도구 허용 목록으로 걸지만 edits 는 꼬리뿐이라 plan 에는 경고가
      없고 edits 에만 있다. `partial`(win32 codex 의 edits 등)은 경고하지 않는다 — 판정이 플랫폼마다 갈려 CI 두
      러너에서 같은 팀의 WARNING 0 판정이 달라진다.
    - 네이티브 팬아웃(D130)을 끄라고 하거나 상한을 걸었는데 어댑터에 그것을 보낼 자리가 없으면 그 값은 부탁도 못 된다.
      켜는 값(`true`·`"on"`)은 강도와 독립인 모델만 읽는다 — 강도 축의 모델에서는 effort 가 스위치다.
    """
    model_id = (node.get("model") or {}).get("id")
    mcp = node.get("mcp")
    fanout = node.get("dynamic_workflow")
    if aid:
        doc = agent_doc(aid)
        if doc:
            model_id = model_id or (doc.get("engine") or {}).get("model_id") or doc.get("id")
            mcp = mcp or (doc.get("harness") or {}).get("mcp")
            if fanout is None:
                fanout = (doc.get("harness") or {}).get("dynamic_workflow")
    entry = entries_by_id.get(model_id) if model_id else None
    if entry is None:
        return
    perm = node.get("permission")
    net = node.get("network")
    net_level = None
    try:
        from backend.executor.adapters import (
            adapter_capabilities, fanout_controls, network_enforcement, permission_enforcement)

        caps = adapter_capabilities(entry)
        # 조사 모드(`research`)는 어댑터에 plan 으로 내려간다(D400) — 권한 단의 판정은 plan 과 같다
        enforcement = permission_enforcement(entry, "plan" if perm == "research" else perm) if perm in ("plan", "edits", "research") else None
        # 네트워크 요청(D402)은 파일 권한과 별개다 — 노드가 쓰기 권한(edits·full)을 명시했으면 그 단에서, 아니면 읽기 전용(plan) 단에서 잰다.
        # run 의 권한은 이 시점에 모른다. `partial` 은 플랫폼마다 갈려 경고하지 않는다(위 docstring 과 같은 까닭) — 실행 때 run 기록이 남긴다.
        net_level = (network_enforcement(entry, "edits" if perm in ("edits", "full") else "plan", net)
                     if isinstance(net, bool) else None)
        controls = fanout_controls(entry)
    except Exception:  # noqa: BLE001 — 능력 조회 실패가 저장을 막으면 안 된다(경고 한 줄의 근거일 뿐이다)
        return
    if not caps:
        return
    limits = node.get("fanout_limits") if isinstance(node.get("fanout_limits"), dict) else {}
    # API 모델에는 자식을 띄울 CLI 가 없다 — 끄라는 말은 이미 참이고 상한은 걸 대상이 없다. 경고하면 판정자 자리에
    # `"off"` 를 적어 둔 패턴에 API 모델을 앉힐 때마다 거짓 경보가 난다.
    spawns = entry.get("interface", "cli") != "api"
    if spawns and fanout == "off" and "off" not in controls:
        warnings.append(
            f"Node '{nid}': native fan-out cannot be switched off for '{model_id}' — the setting is ignored")
    unsupported = sorted(k for k in limits if k not in controls)
    if spawns and unsupported and fanout != "off":
        warnings.append(
            f"Node '{nid}': fan-out limit {', '.join(unsupported)} is not enforced by '{model_id}' — it is ignored")
    declared = entry.get("dynamic_workflow") if isinstance(entry.get("dynamic_workflow"), dict) else None
    if fanout in (True, "on") and not (declared and declared.get("axis") == "toggle"):
        how = (f"pick reasoning effort '{declared['effort']}' instead"
               if declared and isinstance(declared.get("effort"), str) else "this model has no such mode")
        warnings.append(f"Node '{nid}': dynamic workflow 'on' is ignored by '{model_id}' — {how}")
    # 작업형 API(D134) — 조사 작업은 몇 분에서 몇십 분 걸린다. 노드의 상한이 그보다 짧으면 맡기고 곧 그만두게 한다
    # (벤더는 그만둘 때까지 쓴 만큼 청구한다). 키가 없는 노드는 기본 상한으로 본다.
    api = entry.get("api") if isinstance(entry.get("api"), dict) else {}
    need = api.get("min_timeout_seconds")
    if isinstance(need, int) and not isinstance(need, bool) and need > 0:
        limit = node.get("timeout_seconds", orchestration.CALL_TIMEOUT)
        if isinstance(limit, (int, float)) and not isinstance(limit, bool) and limit < need:
            warnings.append(
                f"Node '{nid}': '{model_id}' is a long-running job — timeout_seconds {int(limit)} cancels it before "
                f"it can finish; set {need} or more (or null for no limit)")
    if mcp and not caps.get("consumes_mcp"):
        warnings.append(
            f"Node '{nid}': MCP servers are selected but '{model_id}' does not use node MCP — "
            "the node runs without those tools"
        )
    if enforcement == "prompt-only":
        warnings.append(
            f"Node '{nid}': permission '{perm}' is only a request to '{model_id}' — its CLI does not enforce it"
        )
    if net_level == "prompt-only":
        warnings.append(
            f"Node '{nid}': network {'allowed' if net else 'denied'} is only a request to '{model_id}' — it has no switch for it"
        )


def _pty_uncarried(node: dict[str, Any], doc: dict[str, Any], aid: str,
                   entries_by_id: dict[str, dict[str, Any]]) -> Optional[tuple[str, list[str], list[str]]]:
    """(하네스 행 이름, 노드가 고른 다이얼 가운데 못 싣는 것, 로스터가 고른 다이얼 가운데 못 싣는 것) — 그 터미널 launch 가 싣지
    않는 모델 · 강도. 로스터의 값은 노드가 그 칸을 안 적었을 때 평탄화가 얹는 것이다. 평탄화는 터미널에서 둘 다 뺀다
    (`default_model.fill`, Design §18 의 1 · 덧붙임 5) — 저장된 노드 값은 그대로라 여기서 알린다. 둘 다 없으면 None."""
    from backend import harness_catalog, roster
    from backend.terminal import hooks

    overlay = roster.node_overlay(doc, harness_mode=node.get("harness_mode"))
    node_picked = [d for d, v in (("model", (node.get("model") or {}).get("submodel")), ("effort", node.get("effort"))) if v]
    agent_picked = [d for d, v in (("model", None if "model" in node else (overlay.get("model") or {}).get("submodel")),
                                   ("effort", None if "effort" in node else overlay.get("effort"))) if v]
    if not node_picked and not agent_picked:
        return None
    mid = (node.get("model") or {}).get("id") or (doc.get("engine") or {}).get("model_id") or doc.get("id")
    row = harness_catalog.row_for(aid, (entries_by_id.get(mid) or {}).get("command"))
    if not row:
        return None
    carried = hooks.pty_dials(row)
    mine = [d for d in node_picked if d not in carried]
    theirs = [d for d in agent_picked if d not in carried]
    return (str(row.get("id") or aid), mine, theirs) if (mine or theirs) else None


def _pty_fallback_uncarried(node: dict[str, Any],
                            entries_by_id: dict[str, dict[str, Any]]) -> list[tuple[str, str]]:
    """터미널 노드(로스터 overlay 를 얹은 `effective`)의 폴백 가운데 서브모델을 적었는데 그 후보가 TUI 로 뜨고 모델을 launch 에
    싣지 않는 것 — (하네스 행 이름, 서브모델) 목록. 티어 · id 만 적은 폴백은 실릴 이름이 없어 빼고, 평탄화가 채우는 카탈로그 기본은
    싣는 후보에만 채워지므로(`default_model._fill_ref`) 여기서는 원본 사양만 본다."""
    from backend import default_model
    from backend.terminal import hooks

    out: list[tuple[str, str]] = []
    for fb in node.get("fallback_models") or []:
        if not isinstance(fb, dict) or not isinstance(fb.get("id"), str) or not isinstance(fb.get("submodel"), str):
            continue
        if not fb["submodel"].strip():
            continue
        row = default_model.fallback_terminal_row(entries_by_id.get(fb["id"]))
        if row and "model" not in hooks.pty_dials(row):
            out.append((str(row.get("id") or fb["id"]), fb["submodel"].strip()))
    return out


def _load_agent_doc(registry_dir: Path, aid: str) -> Optional[dict[str, Any]]:
    """로스터 한 편(`registry/roster/<id>.json`, 없으면 이 기계의 계정 등록) — 검증기의 참조 확인과 orchestrator 절이 같이 쓴다.

    이 PC 의 레지스트리면 로스터가 읽는 대로 읽는다. 켜짐과 Test connection 이 잰 인자는 정의가 아니라 `config/agent-state` 에 있어,
    정의 파일만 읽으면 시험을 통과한 에이전트를 "먼저 시험하라" 며 거절하고 꺼 둔 에이전트를 말하지 않는다."""
    from backend import roster, safepath, storage            # 지연 — storage↔validator 순환 회피

    if registry_dir.resolve() == storage.registry_dir().resolve():
        return roster.get_agent(aid) if isinstance(aid, str) else None
    p = safepath.child(registry_dir / "roster", aid, ".json")
    if p is None or not p.is_file():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _check_orchestrators(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    registry_dir: Path,
    errors: list[str],
    warnings: list[str],
) -> None:
    """orchestrator 노드(D194, PRD orchestration §5.2 · §5.4) — 풀 자동 배정의 선언과 감독자 · 풀 리더 자리의 자격 안내.

    `assign` 은 풀이 있는 워커 템플릿에만 뜻이 있다 — 템플릿이 아닌 노드면 ERROR, `"auto"` 인데 풀이 없으면 ERROR(그린 후보가 없으면
    고를 것이 없다). `prefer` 는 `assign: "auto"` 일 때만 읽히므로 아니면 WARNING. 자격(정확한 답 · 구조화 출력 · 개인 프로필)은 막는
    문이 아니라 안내다 — 어떤 등록 에이전트든 그 자리에 앉힐 수 있고 모자라면 까닭 한 줄을 WARNING 으로 낸다(`agent_profiles.orchestrator_fit`
    — 인스펙터 · 고르기 목록과 같은 문장).
    """
    by_id: dict[str, dict[str, Any]] = {}
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = n.get("id")
        by_id[nid] = n
        if "assign" in n and not n.get("is_template"):
            errors.append(f"Node '{nid}': assign works only on a worker template (is_template) — "
                          "it picks who runs each instance")
        elif n.get("assign") == "auto" and not n.get("pool"):
            errors.append(f"Node '{nid}': assign \"auto\" needs an agent pool — Nabla picks only among the agents you drew")
        if n.get("prefer") and n.get("assign") != "auto":
            warnings.append(f"Node '{nid}': prefer does nothing unless assign is \"auto\" — it is ignored")
    roles = graph_util.orchestrator_roles(nodes, edges)
    if not roles or not registry_dir.exists():
        return
    from backend import agent_profiles, roster    # 지연 — storage↔validator 순환 회피

    try:
        entries = {m["id"]: m for m in model_catalog.project_rows(json.loads((registry_dir / "models.json").read_text(encoding="utf-8")))
                   if isinstance(m, dict) and m.get("id")}
    except (OSError, ValueError, KeyError, TypeError):
        entries = {}
    for nid in roles:
        n = by_id.get(nid) or {}
        aid = n.get("agent_ref")
        doc = _load_agent_doc(registry_dir, aid) if aid else None
        if aid and doc is None:
            continue                              # 없는 에이전트는 참조 확인이 이미 ERROR 로 막았다
        if doc is not None:
            overlay = roster.node_overlay(doc, harness_mode=n.get("harness_mode"))
            transport = n.get("transport") or overlay.get("transport") or "headless"
            mid = (n.get("model") or {}).get("id") or (overlay.get("model") or {}).get("id")
            entry = entries.get(mid) or roster.virtual_model_entry(doc)
        else:
            transport = n.get("transport") or "headless"
            entry = entries.get((n.get("model") or {}).get("id"))
        try:
            fit = agent_profiles.orchestrator_fit(doc, entry, transport=transport)
        except Exception as exc:  # noqa: BLE001 — 자격 안내를 못 재도 저장 · 실행을 막지 않는다
            fit = []
            warnings.append(f"Node '{nid}': could not check this agent for the orchestrator seat ({exc})")
        for r in fit:
            message = f"Node '{nid}': {r['message']}"
            if message not in warnings:
                warnings.append(message)


def _check_registry(
    nodes: list[dict[str, Any]],
    registry_dir: Path,
    errors: list[str],
    warnings: list[str],
    workspace_mode: str = "none",
    policy_permission: Optional[str] = None,
) -> None:
    if not registry_dir.exists():
        warnings.append(f"registry path not found ({registry_dir}) — skipping reference checks")
        return

    models_path = registry_dir / "models.json"
    model_ids: set[str] = set()
    model_tiers: set[str] = set()
    entries_by_id: dict[str, dict[str, Any]] = {}
    if models_path.exists():
        try:
            models = model_catalog.project_rows(json.loads(models_path.read_text(encoding="utf-8")))
            model_ids = {m["id"] for m in models}
            model_tiers = {m["tier"] for m in models if "tier" in m}
            entries_by_id = {m["id"]: m for m in models if isinstance(m, dict)}
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            warnings.append(f"models.json parse failed: {exc}")
    else:
        warnings.append("registry/models.json not found — skipping model reference checks")

    def _exists(sub: str, name: str) -> bool:
        # 한 조각 이름이고 해석된 경로가 registry/<sub> 안일 때만 "있다"(D117). `../../.env` 같은 이름이 파일
        # 존재만으로 통과해 프롬프트에 실리던 구멍(감사 S-3)을 여기서 닫는다 — 합성기(prompt_composer)도 같은 판정이다.
        from backend import safepath

        p = safepath.child(registry_dir / sub, name)
        return p is not None and p.is_file()

    def _agent_doc(aid: str) -> Optional[dict[str, Any]]:
        return _load_agent_doc(registry_dir, aid)

    def _agent_conflicts(node: dict[str, Any], doc: dict[str, Any]) -> list[str]:
        """노드가 로스터와 **다른 값**을 인라인으로 들고 있는 칸.

        같은 값이면 침묵한다 — `composite.resolve_agents` 가 해소한 구조를 다시 검증하면
        모든 칸이 채워져 있고, 그걸 경고로 잡으면 정상 경로가 시끄러워진다. 문제가 되는 것은
        저자가 로스터와 **어긋나게** 적어 둔 경우뿐이다(그때는 노드가 이겨서, 로스터를 고쳐도
        이 노드만 안 따라온다).
        """
        from backend import roster            # 지연 — storage↔validator 순환 회피
        overlay = roster.node_overlay(doc)
        # `harness_mode`·`transport` 는 노드가 **덮어쓰라고 있는** 다이얼이다(D111·S9) — manifest 기본과 달라도 어긋남이 아니다.
        # `model` 은 `id` 로 비교한다(S10) — 세부 모델(`submodel`)도 다이얼이라 노드의 `{id, submodel}` 이 로스터의 것과 다른 것은
        # 정당한 선택이다. 다만 `resolve_agents` 의 setdefault 는 **최상위 키** 단위라, 노드가 `{id}` 만 들면 로스터가 정한 `submodel`
        # 까지 통째로 버려진다 — 그것은 선택이 아니라 탈락이므로 경고한다(code-analyzer S10).
        out = []
        for k, v in overlay.items():
            if k in ("harness_mode", "transport"):
                continue
            mine = node.get(k)
            if mine in (None, [], False, {}):
                continue
            if k == "model":
                if isinstance(mine, dict) and isinstance(v, dict) and mine.get("id") == v.get("id"):
                    if v.get("submodel") and not mine.get("submodel"):
                        out.append(k)                          # 로스터의 submodel 이 노드의 `{id}` 에 밀려 사라진다
                    continue
                out.append(k)
                continue
            if mine != v:
                out.append(k)
        return out

    # workspace 모드에서 agentic=false(API) 모델은 파일 조작 불가 — 경고용 맵
    agentic_by_id: dict[str, bool] = {}
    if models_path.exists():
        try:
            for m in json.loads(models_path.read_text(encoding="utf-8")):
                agentic_by_id[m["id"]] = m.get("agentic", m.get("interface", "cli") == "cli")
        except (json.JSONDecodeError, KeyError, TypeError):
            pass

    for n in nodes:
        nid = n.get("id")
        # ── human 노드(D108) — 모델을 부르지 않는다. model·agent_ref 가 붙어 있으면 저자가
        #    '사람이 승인한다' 와 '모델이 답한다' 를 헷갈린 것이라 ERROR 로 막는다.
        if n.get("kind") == "human":
            if n.get("model") or n.get("agent_ref"):
                errors.append(f"Node '{nid}': a human node does not run a model — remove model/agent_ref")
            if isinstance(n.get("network"), bool):
                errors.append(f"Node '{nid}': a human node runs no model — remove network")
            continue
        # ── 결정론 노드(D132) — 모델도 자산도 없다. 선언과 배선은 `_check_functions` 가 본다.
        if functions.is_function(n):
            continue
        # ── agent_ref (D95) — 없는 id 는 저장 자체를 막는다. 실행 시점의 CompositeError
        #    보다 여기가 낫다: 저장은 되는데 실행만 죽는 구조를 만들지 않는다.
        aid = n.get("agent_ref")
        effective: dict[str, Any] = n          # agent_ref 가 있으면 아래에서 로스터 덮개를 얹은 값으로 바뀐다
        virtual_id = None       # 모델 행이 없는 pty 에이전트(D153)가 노드의 model.id 로 가리키는 에이전트 id
        if aid:
            doc = _agent_doc(aid)
            if doc is None:
                errors.append(f"Node '{nid}': agent_ref '{aid}' is not in registry/roster/")
            else:
                from backend import roster
                if doc.get("enabled") is False:
                    warnings.append(f"Node '{nid}': agent '{aid}' is disabled; enable it in Agent Hub before running")
                virtual = roster.virtual_model_entry(doc)
                virtual_id = virtual["id"] if virtual else None
                effective = {**roster.node_overlay(doc, harness_mode=n.get("harness_mode")), **n}
                if (not any(_is_orchestration_guide_skill(sk) for sk in (n.get("agent_skills") or []))
                        and any(_is_orchestration_guide_skill(sk) for sk in (effective.get("agent_skills") or []))):
                    errors.append(
                        f"Node '{nid}': 'nabla_orchestration' is an orchestrator guide and cannot be attached to a node's agent_skills"
                    )
                if effective.get("transport") == "pty" and harness_mode_of(effective) != INHERIT:
                    message = f"Node '{nid}': {PTY_ISOLATED_ERROR}"
                    if message not in errors:
                        errors.append(message)
                clash = _agent_conflicts(n, doc)
                if clash:
                    warnings.append(
                        f"Node '{nid}': inline {'·'.join(clash)} disagrees with agent_ref "
                        f"'{aid}' — the node value wins and the agent's is ignored"
                    )
                # 터미널(PTY) 노드가 사람이 고른 모델 · 강도를 launch 에 못 싣는 가족이면 — 그 노드는 CLI 자기 설정으로 뜬다
                # (`hooks.PTY_DIALS` 가 실측한 가족만 싣는다). 기본(아무도 안 고름)은 평탄화가 채우지 않으므로 경고하지 않는다.
                if effective.get("transport") == "pty":
                    uncarried = _pty_uncarried(n, doc, aid, entries_by_id)
                    if uncarried:
                        family, mine, theirs = uncarried
                        if mine:
                            warnings.append(
                                f"Node '{nid}': runs in a terminal and {family} takes no {' or '.join(mine)} "
                                "at launch — it starts with the CLI's own setting"
                            )
                        if theirs:
                            what = " or ".join(theirs)
                            warnings.append(
                                f"Node '{nid}': runs in a terminal and {family} takes no {what} at launch — the agent's "
                                f"{what} setting is not applied; it starts with the CLI's own setting"
                            )
                    # 폴백 후보도 같다 — 터미널로 뜨는 후보(`default_model.fallback_terminal_row`, 러너와 같은 판정)가 모델을
                    # 싣지 않으면 적은 서브모델은 안 실린다. headless 로 내려가는 후보는 싣으므로 경고하지 않는다(ux02 덧붙임 6).
                    for family, sub in _pty_fallback_uncarried(effective, entries_by_id):
                        warnings.append(
                            f"Node '{nid}': fallback {family} runs in a terminal and takes no model at launch — "
                            f"'{sub}' is not applied"
                        )
                # ── 미측정 에이전트 × headless 노드 (D110) ─────────────────────
                # `surface: pty` 로 들어온 편은 한 번 묻기 argv 가 없다. 기본 전송로
                # (headless)에 놓으면 러너의 `_session_for` 가 실행 직전에 죽는다 — 저장은
                # 되는데 돌면 죽는 구조다. 바로 위에서 `agent_ref` 실재를 ERROR 로 막는
                # 것과 같은 이유로 **저장 시점**에 막는다.
                if (doc.get("surface") == "pty"
                        and not (doc.get("engine") or {}).get("headless")
                        and (effective.get("transport") or "headless") != "pty"):
                    errors.append(
                        f"Node '{nid}': agent '{doc.get('name') or aid}' has not passed Test connection yet — "
                        "test it in Agent Hub first, or set transport: pty on this node"
                    )
        # ── 조사 모드 × 터미널(D406) — 조사 모드는 읽기 전용을 약속하는데 터미널(PTY) 세션은 어댑터 플래그를 못 싣는다(사용자 자신의 TUI 설정으로 뜬다).
        #    러너는 그런 노드를 시작 전에 거절한다. 노드가 research 를 명시했는데 터미널이면(로스터의 기본 전송로가 터미널인 데스크탑 에이전트 포함 — 평탄화 뒤 재검증에서는 적은 값과
        #    기본에서 온 값이 구분되지 않는다) 그 노드는 실행 전에 거절될 것이 확실하니 저장 때 ERROR 이고, 팀의 기본 권한만 research 인 팀의 터미널 노드는 WARNING 이다
        #    (호출자가 다른 권한을 골라 돌릴 수도 있다).
        if effective.get("transport") == "pty":
            if n.get("permission") == permissions.RESEARCH:
                errors.append(
                    f"Node '{nid}': research mode is read-only, but a terminal (pty) node cannot carry the read-only settings — "
                    "set transport to headless on this node"
                )
            elif policy_permission == permissions.RESEARCH:
                warnings.append(
                    f"Node '{nid}': this team defaults to research mode, which cannot run a terminal (pty) node — "
                    "set transport to headless on this node, or run the team with another permission"
                )
        model = n.get("model", {})
        if "submodel" in model and "id" not in model:
            errors.append(
                f"Node '{nid}': submodel can only be used together with model.id (not with tier)"
            )
        # 행이 없는 pty 에이전트는 평탄화가 채운 `model.id`(= 에이전트 id)가 `models.json` 에 없는 것이 정상이다 — 러너가 같은 판정으로
        # 가상 항목을 만든다(`model_resolver.with_virtual_models`, D153). 에이전트 id 와 다른 id 를 적은 노드는 여전히 걸린다.
        if "id" in model and model_ids and model["id"] not in model_ids and model["id"] != virtual_id:
            errors.append(f"Node '{nid}': model id '{model['id']}' is not in models.json")
        _check_adapter_capabilities(n, nid, aid, entries_by_id, _agent_doc, warnings)
        if n.get("transport") == "pty" and model_catalog.endpoint_of(entries_by_id.get(model.get("id"))) is not None:
            # 터미널은 하네스의 TUI 를 그대로 띄운다 — 끝점의 주소 · 키가 실리지 않아 구독 로그인으로 돌고 비용이 구독에 붙는다
            errors.append(f"Node '{nid}': transport=pty is not available for '{model.get('id')}' — it runs through a custom endpoint; "
                          "the terminal would sign in to the vendor's own service instead. Use headless transport")
        # 에이전트 풀(D138) — 리더가 인스턴스마다 고르는 후보. 로스터 id 가 먼저이고 없으면 카탈로그 모델 id 다(러너와 같은 순서).
        if n.get("pool"):
            if not n.get("is_template"):
                errors.append(f"Node '{nid}': an agent pool works only on a worker template (is_template) — "
                              "the leader assigns one per instance")
            # 풀 담당은 자리의 전송로로 돈다(러너 `_assign`) — 자리가 headless 인데 한 번 묻기 argv 가 없는 담당은 돌 수 없다(D110)
            seat_doc = _agent_doc(aid) if aid else None
            if seat_doc is not None:
                from backend import roster as _roster
                seat_transport = n.get("transport") or _roster.node_overlay(
                    seat_doc, harness_mode=n.get("harness_mode")).get("transport")
            else:
                seat_transport = n.get("transport")
            for a in n["pool"]:
                pdoc = _agent_doc(a)
                if pdoc is None and model_ids and a not in model_ids:
                    errors.append(f"Node '{nid}': pool entry '{a}' is neither an agent in registry/roster/ "
                                  "nor a model in models.json")
                elif (pdoc is not None and pdoc.get("surface") == "pty" and not (pdoc.get("engine") or {}).get("headless")
                      and (seat_transport or "headless") != "pty"):
                    errors.append(f"Node '{nid}': pool agent '{pdoc.get('name') or a}' has not passed Test connection yet — "
                                  "test it in Agent Hub first, or set transport: pty on this node")
        # fallback_models — node.model 과 동일한 참조 검증 규칙 적용
        for fb in n.get("fallback_models", []) or []:
            if "submodel" in fb and "id" not in fb:
                errors.append(
                    f"Node '{nid}': submodel in fallback_models can only be used together with id "
                    "(not with tier)"
                )
            if "id" in fb and model_ids and fb["id"] not in model_ids:
                errors.append(f"Node '{nid}': fallback model id '{fb['id']}' is not in models.json")
            if "tier" in fb and model_tiers and fb["tier"] not in model_tiers:
                errors.append(
                    f"Node '{nid}': no model matches fallback tier '{fb['tier']}'"
                )
        if (
            workspace_mode in ("optional", "required")
            and model.get("id")
            and agentic_by_id.get(model["id"]) is False
        ):
            warnings.append(
                f"Node '{nid}': model '{model['id']}' is API (not agentic) — it cannot touch "
                "files. Put CLI models on workspace nodes and API models on thinking roles "
                "(verify/judge)"
            )
        if "tier" in model and model_tiers and model["tier"] not in model_tiers:
            errors.append(
                f"Node '{nid}': no model matches tier '{model['tier']}'"
            )
        for sk in n.get("skills", []) or []:
            if _is_orchestration_guide_skill(sk):
                continue
            if not _exists("skills", sk):
                errors.append(f"Node '{nid}': skill file '{sk}' not found")
        # 에이전트 스킬(D157)은 평탄화가 로스터에서 채운다 — 손으로 지워진 파일은 조립이 건너뛰므로 실행을 막지 않고 알린다
        for sk in n.get("agent_skills", []) or []:
            if _is_orchestration_guide_skill(sk):
                continue
            if not _exists("skills", sk):
                warnings.append(f"Node '{nid}': agent skill '{sk}' not found — it is left out of the prompt")
        if n.get("agent_skills") and not n.get("agent_ref"):
            warnings.append(f"Node '{nid}': agent_skills come from an agent — attach skills on the agent, "
                            "or list this node's own skills under skills")
        soul = n.get("soul")
        if soul and not _exists("souls", soul):
            errors.append(f"Node '{nid}': soul file '{soul}' not found")
        rubric = n.get("rubric")
        if rubric and not _exists("rubrics", rubric):
            errors.append(f"Node '{nid}': rubric file '{rubric}' not found")
        role_file = n.get("role_file")
        if role_file and not _exists("prompts", role_file):
            errors.append(f"Node '{nid}': role file '{role_file}' not found in registry/prompts")


def validate_file(path: str | Path, registry_dir: Optional[Path] = None) -> ValidationResult:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_structure(data, registry_dir)


if __name__ == "__main__":  # pragma: no cover
    import sys

    if len(sys.argv) < 2:
        print("usage: python -m backend.schema.validator <structure.json>")
        raise SystemExit(2)
    res = validate_file(sys.argv[1])
    print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    raise SystemExit(0 if res.valid else 1)

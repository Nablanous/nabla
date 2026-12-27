"""조직 블록(복합 블록) 평탄화 컴파일러 — kind=org 노드를 run 시작 시 인라인 전개.

설계(D26): 실행기는 프리미티브만 해석한다 — 조직 블록은 실행기에 닿기 전에
하위 조직의 노드·엣지·병렬그룹을 네임스페이스(`<블록id>.<내부id>`)로 전개(splice)해
평탄한 Structure JSON 으로 컴파일된다. GraphRunner 는 무수정: 실행기 상태 전부
(outputs·loop_counts·세션 토큰·재개 스킵·model_resolution)가 노드 id 문자열 키라
네임스페이스만 관리하면 자연 동작한다(재귀 러너는 예산/세마포어/중지/재개가 깨져 기각).

- 구분자 `.` 예약(스포너 `#` 와 함께) — 조직 블록이 있는 구조에서만 validator 가 강제.
  `/` 는 실행 아티팩트 경로(run_dir/nodes/NNN_slug)를 깨므로 불가.
- 입출력 계약: 블록 입력 = 하위 entry 노드들(정방향 in-degree 0, D2),
  블록 출력 = 하위 final_output 노드 출력.
- 들어오는 엣지는 각 entry 로 복제, 나가는 엣지는 exit 에서 출발,
  자기루프 `C→C` 는 `C.exit→C.entry`(조직 반복). 다중 entry 조직으로의 루프백은 v1 금지.
- 하위 policy: workspace 만 자동 승격(max), 나머지는 상위 우선 + 경고.
- 평탄 구조의 meta.expansion 에 원본·매핑·경고를 실어 run.json 스냅샷으로 보존
  (재개는 평탄 스냅샷 자기완결 — 이후 하위 조직 편집·삭제와 무관).
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable, Optional

from backend import graph_util, orchestration, swarm

SEP = "."
MAX_DEPTH = 5

_WS_ORDER = {"none": 0, "optional": 1, "required": 2}
# 하위 팀의 policy 는 상위가 이긴다 — 같은 run 이 한 정책으로 돈다. `permission`·`network`(D401 · D402)도 같다: 하위 팀 파일의 `policy.network: false` 가 상위 정책이 연 run 에서
# 조용히 사라지지 않게 경고한다(D406). 하위 노드의 값을 바꾸고 싶으면 그 노드에 `permission`·`network` 를 적는다
_POLICY_PARENT_WINS = ("max_total_calls", "max_parallel", "on_node_failure", "retry_per_node", "permission", "network")

Lookup = Callable[[str], Optional[dict[str, Any]]]


class CompositeError(ValueError):
    """조직 블록 전개 불가(순환·깊이·참조 소실·충돌 등) — 호출측이 400 으로 매핑."""


BLOCK_KINDS = ("org",)

# 옛 패턴 블록의 kind — 빌더(옛 `backend/methods.py`)와 출하 패턴을 지워 더는 전개할 수 없다. `component` 는 개명 전 이름이다
# (화면의 읽기 전용 표시 `isMethodKind` 도 둘을 함께 받는다). 이 kind 의 노드는 저장 · 실행 · 번들 가져오기에서 거절하고,
# 에이전트로 흘려보내지 않는다 — 흘려보내면 model 없는 노드가 실행기까지 내려간다. 옛 run 스냅샷은 이미 평탄해서 해당 없다.
LEGACY_PATTERN_KINDS = ("method", "component")
LEGACY_PATTERN_MESSAGE = "pattern blocks were removed — replace this node with agent nodes"


def legacy_pattern_nodes(struct: Any) -> list[str]:
    """옛 패턴 블록(`LEGACY_PATTERN_KINDS`) 노드의 id 목록 — 선언 순서대로. 모양이 틀린 문서(`graph` 가 객체가 아니거나 `nodes` 가
    목록이 아니다)는 빈 목록이다 — 그 문서를 거절하는 것은 부르는 쪽의 일이다(검증기의 스키마 · 번들의 `_doc_shape_problem`)."""
    graph = struct.get("graph") if isinstance(struct, dict) else None
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if not isinstance(nodes, list):
        return []
    return [str(n.get("id")) for n in nodes
            if isinstance(n, dict) and n.get("kind") in LEGACY_PATTERN_KINDS]


def legacy_pattern_error(node_id: Any) -> str:
    """옛 패턴 블록 하나의 오류 문구. 앞의 `Node '<id>'` 는 캔버스가 노드를 짚는 데 읽는다 — 바꾸지 마라."""
    return f"Node '{node_id}': {LEGACY_PATTERN_MESSAGE}"


def _reject_legacy(struct: dict[str, Any], where: str = "") -> None:
    found = legacy_pattern_nodes(struct)
    if found:
        raise CompositeError(where + "; ".join(legacy_pattern_error(nid) for nid in found))

AgentLookup = Callable[[str], Optional[dict[str, Any]]]


def has_agent_refs(struct: dict[str, Any]) -> bool:
    return any(n.get("agent_ref")
               for n in ((struct.get("graph") or {}).get("nodes") or []))


def _require_runnable_agent(aid: str, doc: dict[str, Any]) -> None:
    from backend import agent_specs

    if doc.get("enabled") is False:
        raise CompositeError(f"Agent '{aid}' is disabled; enable it in Agent Hub")
    if why := agent_specs.run_refusal(doc):
        raise CompositeError(f"Agent '{aid}' can't run: {why}")


def check_run_bindings(struct: dict[str, Any]) -> None:
    """재개 스냅샷은 해소된 노드 칸을 바꾸지 않고 현재 로컬 실행 자격만 검사한다."""
    from backend import roster

    _refuse_pool_members(struct)
    for node in (struct.get("graph") or {}).get("nodes") or []:
        aid = node.get("agent_ref")
        if aid:
            doc = roster.get_agent(aid)
            if doc is None:
                raise CompositeError(f"Node '{node.get('id')}': unknown agent_ref '{aid}'")
            _require_runnable_agent(aid, doc)


def resolve_agents(
    struct: dict[str, Any], agent_lookup: Optional[AgentLookup] = None, *,
    catalog: Optional[dict[str, dict[str, Any]]] = None, require_runnable: bool = True,
) -> dict[str, Any]:
    """`agent_ref` 를 인라인 하네스 필드로 해소한다 (D95).

    조직 블록과 **같은 원리**다(D26): 실행기에 닿기 전에 풀어서, 실행기는 계속
    해소가 끝난 `kind: "agent"` 원시형만 본다. 그래서 엔진 변경이 0건이다.

    - **노드에 이미 있는 값이 이긴다.** 로스터는 노드가 안 적은 칸만 채운다. 저장 시점의
      경고는 validator 가 낸다 — 여기서 경고를 내면 실행 경로에서만 보인다.
    - **`agent_ref` 는 지우지 않는다.** 평탄 구조가 그대로 `run.json` 스냅샷이 되므로,
      남겨 두면 "이 노드를 어느 에이전트가 돌았나"가 실행 기록에 박힌다 — 로드맵 P2 가
      비교 단위로 쓸 값이 여기서 나온다.
    - 없는 id 는 `CompositeError` 다. 없는 조직 참조와 같은 취급 — 조용히 통과시키면
      `model` 없는 노드가 실행기까지 내려간다.

    - **상속 노드의 빈 모델 · 강도는 카탈로그 기본으로 채운다**(`default_model.fill`) — 로스터 값을 얹은 **뒤**라 노드 >
      로스터 > 카탈로그 순서다. overlay 에 섞지 않는 이유: 검증기가 overlay 로 "노드가 로스터와 어긋남" 을 재므로 카탈로그 기본이
      로스터 값처럼 경고를 낸다. `catalog` 는 원본 `models.json` 의 행(id → 행)이고 안 주면 이 호출에서 한 번 읽는다.
      터미널(pty) 노드에서는 같은 함수가 그 launch 가 싣지 않는 모델 · 강도를 출처(노드 · 로스터)와 상관없이 뺀다 — 원본 구조는
      그대로이고 검증기가 WARNING 을 낸다.

    `agent_ref` 가 하나도 없으면 원본을 그대로 돌려준다(멱등·무비용). 풀 담당의 판정(`_refuse_pool_members`)은 그보다 먼저다 —
    모델만 적은 템플릿의 풀에도 Builder Studio 에이전트가 있을 수 있다.

    `require_runnable=False` 는 지금 돌 수 있는지(꺼짐 · `agent_specs.run_refusal`, 위의 풀 담당 판정 포함)를 묻지 않는다 — 저장의 첨부
    검사가 켜진 뒤 돌 모습을 재는 길이다. 실행 준비는 늘 묻는다.
    """
    if require_runnable:
        _refuse_pool_members(struct, agent_lookup)
    if not has_agent_refs(struct):
        return struct
    from backend import default_model, roster   # 지연 — roster→storage→validator 순환 회피

    if agent_lookup is None:
        agent_lookup = roster.get_agent

    out = _deep(struct)
    for n in (out.get("graph") or {}).get("nodes") or []:
        aid = n.get("agent_ref")
        if not aid:
            continue
        doc = agent_lookup(aid)
        if doc is None:
            raise CompositeError(f"Node '{n.get('id')}': unknown agent_ref '{aid}'")
        # Builder Studio 에이전트(D195)는 덮개 · 켜짐 판정이 서는 판에서만 돈다 — 꺼진 칸을 조용히 버리고 기반으로 돌지 않는다
        if require_runnable:
            _require_runnable_agent(aid, doc)
        if (doc.get("engine") or {}).get("wsl_distro") and (n.get("harness_mode") == "isolated" or n.get("transport") == "headless"):
            raise CompositeError("WSL agents require an inherited terminal launch")
        for key, val in roster.node_overlay(doc, harness_mode=n.get("harness_mode")).items():
            if key in ("agent_evals", "agent_repository_bundles"):
                n[key] = val
                continue
            n.setdefault(key, val)
        for key in ("agent_evals", "agent_repository_bundles"):
            if not (doc.get("harness") or {}).get(key[6:]):
                n.pop(key, None)
        if catalog is None:
            catalog = default_model.raw_catalog()
        default_model.fill(n, doc, catalog)
    return out


def _refuse_pool_members(struct: dict[str, Any], agent_lookup: Optional[AgentLookup] = None) -> None:
    """풀 담당도 실행 준비에서 템플릿 자신과 같은 판정을 지난다(D195 — agent-profiles PRD 의 「풀 배정에서도 같은 판정」). 지금 돌 수
    없는 Builder Studio 에이전트(`agent_specs.run_refusal`)가 풀에 있으면 실행을 거절한다 — 자동 배정 · 리더의 이름 · 실행 준비의 고정
    사본(`repository_pool_overlays`) 어느 길로도 덮개 없이 돌지 않게. 꺼진 담당 · 없는 이름은 종전대로 배정 때 판정한다(D138)."""
    pooled = [(n.get("id"), who) for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)
              for who in (n.get("pool") if isinstance(n.get("pool"), list) else []) if isinstance(who, str)]
    if not pooled:
        return
    from backend import agent_specs, roster   # 지연 — roster→storage→validator 순환 회피

    lookup = agent_lookup or roster.get_agent
    for nid, who in pooled:
        doc = lookup(who)
        why = agent_specs.run_refusal(doc) if doc is not None else None
        if why:
            raise CompositeError(f"Node '{nid}': pool agent '{who}' can't run: {why}")


def has_composites(struct: dict[str, Any]) -> bool:
    return any(n.get("kind") in BLOCK_KINDS
               for n in (struct.get("graph") or {}).get("nodes") or [])


def resolve_block(node: dict[str, Any], lookup: Optional[Lookup]) -> Optional[dict[str, Any]]:
    """블록 노드 → 하위 구조. 블록은 org(저장한 팀 조회) 하나다 — 옛 패턴 블록은 해석하지 않는다.

    검증기(validator)와 평탄기가 **같은 함수로** 하위를 해석해야 "저장 통과 · 실행 400"
    분열이 안 생긴다(D26 이래의 계약). 해석 불가는 None — 호출측이 각자 메시지를 낸다.
    """
    if node.get("kind") == "org":
        ref = node.get("org_ref")
        return lookup(ref) if (lookup and ref) else None
    return None


def _deep(o: Any) -> Any:
    return json.loads(json.dumps(o))


def _repository_scopes(struct: dict[str, Any]) -> dict[str, Any]:
    names = struct.get("repository_bundles") or []
    if not names:
        return struct
    struct = _deep(struct)
    team_id = (struct.get("meta") or {}).get("id") or ""
    for node in struct["graph"]["nodes"]:
        if node.get("kind", "agent") != "agent":
            continue
        sources = node.setdefault("repository_bundle_scopes", [])
        for name in names:
            source = {"bundle": name, "team_id": team_id}
            if source not in sources:
                sources.append(source)
        node["team_repository_bundles"] = list(dict.fromkeys(source["bundle"] for source in sources))
    return struct


def flatten_structure(
    struct: dict[str, Any], lookup: Lookup, agent_lookup: Optional[AgentLookup] = None, *, require_runnable: bool = True,
    compile_dynamic: bool = True, catalog: Optional[dict[str, dict[str, Any]]] = None,
) -> tuple[dict[str, Any], list[str]]:
    """(평탄 구조, 경고 목록). 조직 블록이 없으면 원본 그대로 반환(멱등·무비용).

    ⚠️ `agent_ref` 해소가 **조기 반환보다 먼저**다(D95). 조직 블록이 없는 구조도
    로스터를 쓸 수 있으므로, 해소를 아래 루프 안에 두면 단일 노드 구조에서 조용히 빠진다.

    옛 패턴 블록(`LEGACY_PATTERN_KINDS`)은 어느 깊이에 있든 `CompositeError` 다 — 조기 반환 경로에서도 막는다.
    `require_runnable` 은 `resolve_agents` 의 것이다. `compile_dynamic=False` 는 동적 팀(D644) · 스웜(D765)을 펼치지 않고 풀 그대로
    둔다 — 노드마다 승인 계획과 견주는 Del 의 저장 게이트가 쓴다(지휘자는 멤버 한 명의 실행체를 빌린 파생 노드라 계획의 단계가 아니다).
    `catalog` 는 `resolve_agents` 의 것이다 — 팀 여럿을 잇달아 펼치는 쪽이 한 번 읽어 넘긴다.
    """
    _reject_legacy(struct)
    # 지휘자 기록은 이 평탄화가 컴파일한 것만 싣는다 — 원본의 `meta.expansion` 은 열린 칸이라 손으로 적힌 기록을 믿지 않는다(교차 검토 6회차 P2)
    conducted = compile_dynamic and orchestration.conducts(struct)
    struct = _compile_dynamic(struct, agent_lookup=agent_lookup) if compile_dynamic else orchestration.pool_view(struct)
    struct = resolve_agents(struct, agent_lookup, catalog=catalog, require_runnable=require_runnable)
    if not has_composites(struct):
        return _repository_scopes(struct), []
    source = _deep(struct)
    warnings: list[str] = []
    root_id = str((struct.get("meta") or {}).get("id") or "")
    conductors = orchestration.conductor_records(struct) if conducted else []
    flat, comp_map = _flatten(_deep(struct), lookup, (root_id,) if root_id else (), warnings, compile_dynamic, conductors, agent_lookup)
    # ⚠️ 한 번 더 — 중첩 팀(`kind: "org"`) 안의 `agent_ref` 노드는 **평탄화 도중에** 이 그래프로 들어온다.
    # 앞에서만 해소하면 그 노드들이 model 없이 실행기로 내려간다.
    flat = resolve_agents(flat, agent_lookup, catalog=catalog, require_runnable=require_runnable)
    flat.setdefault("meta", {})["expansion"] = {
        **({"conductors": conductors} if conductors else {}),
        "source": source,
        "composites": comp_map,
        "warnings": list(warnings),
        "expanded_at": datetime.now().isoformat(timespec="seconds"),
    }
    return flat, warnings


def _compile_dynamic(struct: dict[str, Any], where: str = "", agent_lookup: Optional[AgentLookup] = None) -> dict[str, Any]:
    """동적 팀(D644)은 감독자 루프로, 스웜(D765)은 코디네이터와 일꾼 템플릿으로 — 에이전트를 풀기 전에 컴파일한다. 지휘자 · 코디네이터 노드도 멤버의
    `agent_ref` 를 빌려 같은 해소를 지난다. 그 멤버가 headless 로 돌 수 있는지는 해소와 같은 로스터 조회로 잰다(없으면 이 기계의 로스터)."""
    swarming = swarm.settings_of(struct) is not None
    if agent_lookup is None and (swarming or orchestration.conducts(struct)):
        from backend import roster   # 지연 — roster→storage→validator 순환 회피

        agent_lookup = roster.get_agent
    try:
        return swarm.compile_swarm(struct, agent_lookup) if swarming else orchestration.compile_dynamic(struct, agent_lookup)
    except orchestration.OrchestrationError as e:
        raise CompositeError(f"{where}{e}") from e


def _flatten(
    struct: dict[str, Any], lookup: Lookup, stack: tuple[str, ...], warnings: list[str], compile_dynamic: bool = True,
    conductors: Optional[list[dict[str, Any]]] = None, agent_lookup: Optional["AgentLookup"] = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    g = struct["graph"]
    comp_map: dict[str, dict[str, Any]] = {}

    # 루프 분류는 이 레벨의 '원 그래프' 기준 1회 스냅샷(__loop 마커) — 조직을 하나씩
    # 전개하며 재분류하면 DFS back-엣지 선택이 노드 순서에 따라 달라져 validator(원 그래프
    # 1회 분류)와 어긋난다: 검증 통과·실행 항상 400 구조가 생김(적대리뷰 2026-07-13 실증).
    # 마커는 {**e,...} 재배선을 따라 전파되고, 레벨 종료 시 전부 제거(스키마 오염 방지).
    _ids0 = [n["id"] for n in g.get("nodes") or []]
    _loops0 = graph_util.loop_edge_indices(_ids0, g.get("edges") or [])
    for _i, _e in enumerate(g.get("edges") or []):
        if _i in _loops0:
            _e["__loop"] = True

    for comp in [n for n in list(g.get("nodes") or []) if n.get("kind") in BLOCK_KINDS]:
        cid = comp["id"]
        label = "Organization block"
        ref = comp.get("org_ref")
        if not ref:
            raise CompositeError(f"{label} '{cid}': no org_ref")
        if ref in stack:
            raise CompositeError("Circular organization reference: " + " → ".join(stack + (ref,)))
        if len(stack) > MAX_DEPTH:
            raise CompositeError(
                f"Organization nesting deeper than {MAX_DEPTH}: " + " → ".join(stack))
        sub = lookup(ref)
        if sub is None:
            raise CompositeError(f"{label} '{cid}': referenced organization '{ref}' not found")
        # 중첩한 팀 안의 옛 패턴 블록도 여기서 막는다 — 전개하면 그 노드가 에이전트처럼 이 그래프에 섞인다
        _reject_legacy(sub, where=f"{label} '{cid}'→'{ref}': ")
        # 중첩한 동적 팀(D644)는 이 블록 자리에서 감독자 루프로 펼친다 — 입구 · 출구가 모두 그 팀의 지휘자다. 지휘자 기록은 블록 id 를
        # 붙여 바깥 기록으로 올린다(Runs 의 지휘자 줄이 중첩 지휘자도 읽는다)
        sub_conductors: list[dict[str, Any]] = []
        if compile_dynamic:
            sub_conducted = orchestration.conducts(sub)
            sub = _compile_dynamic(sub, where=f"{label} '{cid}'→'{ref}': ", agent_lookup=agent_lookup)
            if sub_conducted:
                sub_conductors.extend(orchestration.conductor_records(sub))
        else:
            sub = orchestration.pool_view(sub)
        sub, sub_map = _flatten(_deep(sub), lookup, stack + (ref,), warnings, compile_dynamic, sub_conductors, agent_lookup)
        if conductors is not None:
            conductors.extend(orchestration.namespaced(rec, cid, SEP) for rec in sub_conductors)

        sg = sub["graph"]
        sub_ids = [n["id"] for n in sg.get("nodes") or []]
        entries = graph_util.entries_of(sg.get("nodes") or [], sg.get("edges") or [])
        exit_id = sg.get("final_output")
        if exit_id not in sub_ids:
            raise CompositeError(
                f"{label} '{cid}': final_output '{exit_id}' of '{ref}' is not a real node")
        if not entries:
            raise CompositeError(f"{label} '{cid}': '{ref}' has no entry node")

        def ns(x: str) -> str:
            return f"{cid}{SEP}{x}"

        # (a) 하위 노드 splice — id 네임스페이스, 캔버스 좌표 제거, 브리핑 주입
        briefing = (comp.get("role_prompt") or "").strip()
        sub_nodes = []
        for n in sg.get("nodes") or []:
            n = dict(n)
            src_id = n["id"]
            n["id"] = ns(src_id)
            n.pop("position", None)
            if n.get("inputs"):
                n["inputs"] = [ns(x) for x in n["inputs"]]
            if isinstance(n.get("function"), dict) and n["function"].get("selector"):
                # 결정론 노드(D132)의 `pick` 은 판정 노드를 이름으로 가리킨다 — 이름이 바뀌면 같이 바꾼다
                n["function"] = {**n["function"], "selector": ns(n["function"]["selector"])}
            if isinstance(n.get("aggregate"), dict) and n["aggregate"].get("candidates"):
                n["aggregate"] = {**n["aggregate"], "candidates": [ns(c) for c in n["aggregate"]["candidates"]]}
            if swarm.is_swarm(n):
                n["swarm"] = {**n["swarm"], **{k: [ns(w) for w in n["swarm"][k]] for k in ("workers", "specialists") if n["swarm"].get(k)}}
                if n["swarm"].get("setups"):
                    n["swarm"]["setups"] = {ns(w): jobs for w, jobs in n["swarm"]["setups"].items()}
            if briefing and src_id in entries:
                n["role_prompt"] = (f"[상위 조직 브리핑 — {cid}]\n{briefing}\n\n"
                                    + (n.get("role_prompt") or ""))
            sub_nodes.append(n)

        # (b) 하위 병렬그룹·엣지 splice(condition/transfer/spawn 보존)
        sub_groups = [{**grp, "id": ns(grp.get("id", "")),
                       "nodes": [ns(m) for m in grp.get("nodes") or []]}
                      for grp in sg.get("parallel_groups") or []]
        sub_edges = [{**e, "from": ns(e["from"]), "to": ns(e["to"])}
                     for e in sg.get("edges") or []]

        # (c) 외부 엣지 재배선 — 루프 여부는 레벨 진입 시 스냅샷한 __loop 마커로 판정
        new_edges: list[dict[str, Any]] = []
        for e in g.get("edges") or []:
            if e.get("from") == cid and e.get("to") == cid:
                # 자기루프 = 조직 전체 반복(exit → entry)
                if len(entries) > 1:
                    raise CompositeError(
                        f"{label} '{cid}': self-loop on a multi-entry block is unsupported in v1")
                new_edges.append({**e, "from": ns(exit_id), "to": ns(entries[0])})
            elif e.get("to") == cid:
                if e.get("__loop") and len(entries) > 1:
                    raise CompositeError(
                        f"Loop-back targets the multi-entry {label} '{cid}' — "
                        "unsupported in v1")
                for ent in entries:  # 들어오는 엣지 → 각 entry 로 복제(fan-in)
                    new_edges.append({**e, "to": ns(ent)})
            elif e.get("from") == cid:
                new_edges.append({**e, "from": ns(exit_id)})
            else:
                new_edges.append(e)

        # (d) 그래프 재조립: 블록 제거 + splice + final_output/inputs 재작성
        g["nodes"] = [n for n in g["nodes"] if n["id"] != cid] + sub_nodes
        g["edges"] = new_edges + sub_edges
        g["parallel_groups"] = (g.get("parallel_groups") or []) + sub_groups
        final_candidates = list(g.get("final_outputs") or (
            [cid] if g.get("final_output") == cid and sg.get("final_outputs") else []))
        if g.get("final_output") == cid:
            g["final_output"] = ns(exit_id)
        if final_candidates:
            # 다중 종착점(D33) 후보의 블록 id 도 exit 로 재작성(순서 보존·중복 제거) —
            # 블록이 최종 후보일 때는 내부의 대안 출구도 함께 승격해야 조건 실패의 검증 결과를 잃지 않는다.
            # 중간 블록의 대안은 승격하지 않는다. 실패한 검증자가 뒤 업무를 우회해 전체 답이 되면 안 된다.
            fos = []
            for candidate in final_candidates:
                fos.extend([ns(x) for x in sg.get("final_outputs") or [exit_id]]
                           if candidate == cid else [candidate])
            g["final_outputs"] = list(dict.fromkeys(fos))
        for n in g["nodes"]:
            if n.get("inputs"):
                n["inputs"] = [ns(exit_id) if x == cid else x for x in n["inputs"]]
            if isinstance(n.get("function"), dict) and n["function"].get("selector") == cid:
                n["function"] = {**n["function"], "selector": ns(exit_id)}      # 판정자가 블록이면 그 출구다
            if isinstance(n.get("aggregate"), dict) and cid in (n["aggregate"].get("candidates") or ()):
                n["aggregate"] = {**n["aggregate"], "candidates": [ns(exit_id) if c == cid else c for c in n["aggregate"]["candidates"]]}

        # (e) 하위 policy 병합 — workspace 만 승격, 나머지 상위 우선 + 경고
        _merge_policy(struct, sub, cid, ref, warnings)

        # (f) expansion 매핑 — 중첩 하위 것은 이 블록 경로로 재접두
        comp_map[cid] = {"ref": ref, "entries": [ns(x) for x in entries], "exit": ns(exit_id)}
        for k, v in sub_map.items():
            comp_map[ns(k)] = {**v, "entries": [ns(x) for x in v["entries"]],
                               "exit": ns(v["exit"])}

    # __loop 마커 제거 — 평탄 구조가 스키마(additionalProperties: false)를 통과해야 함
    for e in g.get("edges") or []:
        e.pop("__loop", None)

    ids = [n["id"] for n in g.get("nodes") or []]
    if len(ids) != len(set(ids)):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        raise CompositeError(f"Node id collision after flattening: {', '.join(dupes)}")
    return _repository_scopes(struct), comp_map


def _merge_policy(parent: dict[str, Any], sub: dict[str, Any],
                  cid: str, ref: str, warnings: list[str]) -> None:
    sub_pol = sub.get("policy") or {}
    if not sub_pol:
        return
    pol = parent.setdefault("policy", {})
    sw = sub_pol.get("workspace") or "none"
    pw = pol.get("workspace") or "none"
    if _WS_ORDER.get(sw, 0) > _WS_ORDER.get(pw, 0):
        pol["workspace"] = sw  # 하위 전제(파일 작업)가 무음으로 깨지지 않게 승격
        warnings.append(
            f"'{cid}'({ref}): promoted to sub policy.workspace={sw} — the whole run is in "
            "workspace mode")
    for k in _POLICY_PARENT_WINS:
        if k in sub_pol and sub_pol.get(k) != pol.get(k):
            warnings.append(
                f"'{cid}'({ref}): sub policy.{k}={sub_pol[k]} is overridden by the parent policy")

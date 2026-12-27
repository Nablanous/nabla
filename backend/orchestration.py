"""동적 팀(D644) — 팀을 고정 워크플로가 아니라 에이전트 풀로 돌린다.

`policy.orchestration.mode` 가 `dynamic` 인 팀은 실행 직전(평탄화, D26)에 지휘자(conductor) 한 명과 멤버들의 감독자
루프(D137)로 컴파일된다. 지휘자는 회차마다 원 질문과 돌아온 결과를 보고 패턴(`PATTERNS`)과 부를 멤버를 고른다 — 풀의 멤버를
다 쓸 필요는 없고, 패턴은 회차마다 바뀔 수 있다. 러너는 이 모드를 모른다: 컴파일 결과는 보통의 dispatch 그래프이고 run.json 의
평탄 스냅샷에 그 모습 그대로 남는다(실행 직전에 구체화되고 사람이 읽을 수 있다). 원본의 엣지 · 병렬 그룹은 이 모드에서 쓰지
않는다 — 지우지 않으므로 `workflow` 로 되돌리면 그린 그래프가 다시 돈다.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Callable, Optional

AgentLookup = Callable[[str], Optional[dict[str, Any]]]

WORKFLOW = "workflow"
DYNAMIC = "dynamic"
SWARM = "swarm"                     # D765 — 규칙과 컴파일은 `backend/swarm.py`. 이 모듈의 풀 읽기(멤버 · 실행체를 빌릴 멤버 · 풀 보기)는 함께 쓴다
MODES = (DYNAMIC, SWARM, WORKFLOW)
# 지휘자가 고르는 모양. 투표 · 토론은 넣지 않는다 — 같은 호출 수의 단일 에이전트를 안정적으로 이기지 못한다는 조사 결과가 가장
# 단단했다(볼트 research/07-orchestration-patterns 결론 4 · 5). 이득은 역할별 배정 · 실제로 나뉘는 일 · 외부 신호가 있는 검토에서 났다.
PATTERNS = ("direct", "solo", "pipeline", "review", "split", "finish")
# 시간을 안 적은 에이전트 호출 하나의 상한(초) — 팀의 멤버 · 지휘자 · 스웜의 일꾼이 같다. 5분이던 때에는 진짜 일이 그 안에 끝나지 않아 한 일이 통째로 사라졌다
CALL_TIMEOUT = 1800
DEFAULT_MEMBER_BUDGET = 3
MAX_MEMBER_BUDGET = 10
CONDUCTOR_ID = "conductor"
CONDUCTOR_TITLE = "Conductor"
CONDUCTOR_SCOPE = "Picks the members and the pattern for each round, then writes the final answer"
# 지휘자는 멤버 한 명의 실행체와 그 능력의 경계를 빌린다. 역할 · 프롬프트 · 출력 계약은 지휘자의 것이다. 로스터 덮개(`roster.node_overlay`)가
# 채울 수 있는 칸과 노드의 권한 · 네트워크 가운데 그 멤버에 적힌 값을 그대로 옮겨, 덮개의 기본값이 멤버에 적힌 제한(`mcp: []` 따위)을 지휘자 자리에서
# 되살리지 못하게 한다 — 지휘자의 도구 · 권한 · 네트워크는 그 멤버와 같거나 좁다. 그래서 그 멤버를 견준 승인(Del 의 계획 · 연결의 상한)이 지휘자도 덮는다
# 덮개가 낼 수 있는 칸이 늘면 이 목록도 는다 — tests/engine/test_dynamic_team.py 가 덮개를 직접 훑어 빠진 칸을 잡는다(`raw` · `transport` 는 지휘자가 정한다)
_BORROWED = ("agent_ref", "model", "fallback_models", "effort", "harness_mode", "timeout_seconds", "permission", "network", "mcp",
             "dynamic_workflow", "fanout_limits", "soul", "agent_skills", "agent_evals", "agent_repository_bundles")
# 풀 멤버에게 뜻이 없는 칸 — 지휘자가 누구를 언제 부를지 정하므로 스폰 · 감독 · 풀 배정은 이 모드의 멤버가 갖지 않는다
_NOT_FOR_MEMBERS = ("is_template", "dispatch", "pool", "assign", "prefer")
_KEY_BAD = re.compile(r"[^A-Za-z0-9_]")


class OrchestrationError(ValueError):
    """동적 팀을 컴파일할 수 없다 — 평탄화가 `CompositeError` 로 옮겨 400 이 된다."""


def settings_of(struct: Any) -> Optional[dict[str, Any]]:
    """동적 팀이면 `policy.orchestration`, 아니면 None(칸이 없거나 `workflow`)."""
    policy = struct.get("policy") if isinstance(struct, dict) else None
    o = policy.get("orchestration") if isinstance(policy, dict) else None
    return o if isinstance(o, dict) and o.get("mode") in (DYNAMIC, "team") else None


def is_dynamic(struct: Any) -> bool:
    return settings_of(struct) is not None


def pool_settings(struct: Any) -> Optional[dict[str, Any]]:
    """풀로 도는 팀(동적 · 스웜)의 `policy.orchestration`, 아니면 None. 이 팀들은 그린 엣지를 돌지 않고 멤버만 쓴다."""
    policy = struct.get("policy") if isinstance(struct, dict) else None
    o = policy.get("orchestration") if isinstance(policy, dict) else None
    return o if isinstance(o, dict) and o.get("mode") in (DYNAMIC, "team", SWARM) else None


def is_pool(struct: Any) -> bool:
    return pool_settings(struct) is not None


def mode_of(struct: Any) -> str:
    """팀이 도는 방식 — `dynamic` · `swarm` · `workflow`(칸이 없거나 옛 이름 `fixed`). 옛 이름 `team` 은 dynamic 이다."""
    o = pool_settings(struct)
    return WORKFLOW if o is None else SWARM if o.get("mode") == SWARM else DYNAMIC


def conducts(struct: Any) -> bool:
    """컴파일하면 지휘자가 서는가 — 멤버가 둘 이상인 동적 팀. 멤버가 하나면 그 멤버가 그대로 돈다(`_alone`)."""
    return is_dynamic(struct) and len(members_of(struct)) > 1


def _nodes(struct: dict[str, Any]) -> list[dict[str, Any]]:
    """그래프의 노드 — 스키마를 통과하지 않은 문서(검증기가 블록 모양을 볼 때)도 예외 없이 읽는다."""
    graph = struct.get("graph") if isinstance(struct, dict) else None
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    return [n for n in nodes if isinstance(n, dict)] if isinstance(nodes, list) else []


def members_of(struct: dict[str, Any]) -> list[dict[str, Any]]:
    """풀 멤버 — 에이전트 노드(종류를 안 적으면 에이전트다), 그래프 순서대로."""
    return [n for n in _nodes(struct) if n.get("kind", "agent") == "agent" and n.get("id")]


def member_keys(ids: list[str]) -> dict[str, str]:
    """멤버 id → 지휘자 답의 키(`call.<키>` · `brief.<키>`). 조건 문법의 필드 이름(`[A-Za-z_][A-Za-z0-9_]*`)에 맞추고 서로 겹치지 않게 한다."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for nid in ids:
        base = _KEY_BAD.sub("_", str(nid)) or "member"
        if not (base[0].isalpha() or base[0] == "_"):
            base = "m_" + base
        key, n = base, 2
        while key in used:
            key, n = f"{base}_{n}", n + 1
        used.add(key)
        out[nid] = key
    return out


def can_conduct(node: dict[str, Any], agent_lookup: Optional[AgentLookup] = None) -> bool:
    """이 멤버의 실행체로 지휘자가 돌 수 있는가 — 지휘자는 늘 headless 다(고른 멤버를 여는 답은 정확한 출처여야 한다, D116). WSL 에이전트(상속 터미널로만
    뜬다)와 측정된 headless argv 가 없는 터미널 전용 에이전트는 못 한다(교차 검토 10회차 P2). 로스터를 모르면(조회 없음 · 없는 에이전트) 막지 않는다 —
    없는 agent_ref 는 평탄화가 거절한다."""
    aid = node.get("agent_ref")
    if not isinstance(aid, str) or agent_lookup is None:
        return True
    try:
        doc = agent_lookup(aid)
    except (KeyError, ValueError, OSError):
        return True
    if not isinstance(doc, dict):
        return True
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    if engine.get("wsl_distro"):
        return False
    return not (doc.get("surface") == "pty" and not engine.get("headless"))


def lead_of(struct: dict[str, Any], agent_lookup: Optional[AgentLookup] = None) -> Optional[str]:
    """지휘자(스웜이면 코디네이터)가 실행체를 빌릴 멤버의 id — 적은 값이 멤버면 그것(지휘할 수 있는지는 `problems` 가 잰다), 아니면(안 적었거나 그 멤버가
    지워졌다) 지휘할 수 있는 첫 멤버, 그런 멤버가 없으면 첫 멤버. 멤버가 없으면 None."""
    o = pool_settings(struct) or {}
    members = members_of(struct)
    want = o.get("conductor")
    if isinstance(want, str) and any(n["id"] == want for n in members):
        return want
    able = [n["id"] for n in members if can_conduct(n, agent_lookup)]
    return able[0] if able else (members[0]["id"] if members else None)


def member_problems(struct: dict[str, Any], *, pool: str, team: str, why: str) -> list[str]:
    """풀로 도는 팀의 멤버 규칙 — 에이전트 노드만이고, 스폰 · 감독 · 풀 배정의 칸(`_NOT_FOR_MEMBERS`)은 갖지 않는다. 문장의 주어는 부르는 쪽이 준다."""
    out: list[str] = []
    for n in _nodes(struct):
        nid = n.get("id")
        if n.get("kind", "agent") != "agent":
            out.append(f"Node '{nid}': {pool} holds agents only — remove it or switch the team to Workflow")
            continue
        out.extend(f"Node '{nid}': '{key}' has no meaning in {team} — {why}" for key in _NOT_FOR_MEMBERS if n.get(key))
    return out


def problems(struct: dict[str, Any], agent_lookup: Optional[AgentLookup] = None) -> tuple[list[str], list[str]]:
    """원본 문서의 규칙(오류, 경고) — 검증기가 부른다. 동적 팀이 아니면 둘 다 비었다. `agent_lookup` 을 주면 지휘자가 될 멤버가 headless 로 돌 수
    있는지도 잰다(`can_conduct`)."""
    o = settings_of(struct)
    if o is None:
        return [], []
    errors: list[str] = []
    warnings: list[str] = []
    errors.extend(member_problems(struct, pool="a dynamic team's pool", team="a dynamic team",
                                  why="the conductor decides who works and when"))
    members = members_of(struct)
    if not members:
        errors.append("A dynamic team needs at least one agent in its pool")
    budget = o.get("member_budget")
    if budget is not None and (isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= MAX_MEMBER_BUDGET):
        errors.append(f"policy.orchestration.member_budget must be a whole number from 1 to {MAX_MEMBER_BUDGET}")
    want = o.get("conductor")
    if want is not None and members and (not isinstance(want, str) or want not in {n["id"] for n in members}):
        # 지휘자 멤버를 지운 캔버스가 실행을 막지 않게 — 지휘할 수 있는 첫 멤버가 지휘한다(`lead_of`)
        warnings.append(f"policy.orchestration.conductor '{want}' is not an agent in this team — "
                        f"'{lead_of(struct, agent_lookup)}' runs the conductor instead")
    graph = struct.get("graph") if isinstance(struct.get("graph"), dict) else {}
    if graph.get("edges"):
        warnings.append("Dynamic team: the edges are not used — the conductor picks the members and their order on each run "
                        "(switch to Workflow to run the drawn graph)")
    if graph.get("parallel_groups"):
        warnings.append("Dynamic team: parallel groups are not used — the conductor decides who works in each round")
    lead = lead_of(struct, agent_lookup) if len(members) > 1 else None
    node = next((n for n in members if n["id"] == lead), None)
    if node is not None and not can_conduct(node, agent_lookup):
        if isinstance(want, str) and want == lead:
            errors.append(f"policy.orchestration.conductor '{lead}': agent '{node.get('agent_ref')}' cannot run headless (a WSL or terminal-only "
                          "agent), and the conductor always runs headless — pick another member as the conductor")
        else:
            errors.append("No member of this dynamic team can run the conductor, which always runs headless — add a member whose agent "
                          "runs headless")
    return errors, warnings


def borrow(lead: dict[str, Any]) -> dict[str, Any]:
    """그 멤버의 실행체와 능력의 경계(`_BORROWED`) — 지휘자 · 코디네이터 노드에 옮겨 적을 사본."""
    return {k: copy.deepcopy(lead[k]) for k in _BORROWED if k in lead}


def lend(node: dict[str, Any], lead: dict[str, Any]) -> dict[str, Any]:
    """`node` 를 다른 멤버의 실행체로 — 역할 · 프롬프트 · 출력 계약은 `node` 의 것이고 실행체와 능력의 경계는 통째로 `lead` 의 것이다."""
    return {**{k: copy.deepcopy(v) for k, v in node.items() if k not in _BORROWED}, **borrow(lead)}


def free_id(want: str, taken: set[str]) -> str:
    nid, n = want, 2
    while nid in taken:
        nid, n = f"{want}-{n}", n + 1
    return nid


def _member_line(n: dict[str, Any], key: str) -> str:
    role = n.get("role") if isinstance(n.get("role"), dict) else {}
    title = (role.get("title") or "").strip() or n["id"]
    scope = (role.get("scope") or "").strip()
    who = n.get("agent_ref") or ((n.get("model") or {}).get("id") if isinstance(n.get("model"), dict) else None) or "-"
    return f"- {key} — {title}" + (f" · {scope}" if scope else "") + f" · {who}"


def conductor_prompt(members: list[dict[str, Any]], keys: dict[str, str], budget: int) -> str:
    """지휘자의 역할 프롬프트(모델이 읽는다). 회차마다 러너가 붙이는 `[감독자]` 절이 조건 · 남은 예산을 따로 보인다."""
    roster = "\n".join(_member_line(n, keys[n["id"]]) for n in members)
    return (
        "[지휘자 — 동적 팀]\n"
        "너는 이 팀의 지휘자다. 이 팀은 정해진 순서가 아니라 아래 멤버 풀이다. 목표는 과제를 잘 끝내는 것이다 — "
        "그러려면 필요한 멤버만, 필요한 모양으로 부른다. 풀의 멤버를 다 쓸 필요는 없다. 한 명으로 충분하면 한 명만 부른다.\n\n"
        f"멤버 풀(키 — 역할 · 범위 · 실행체):\n{roster}\n\n"
        "회차마다:\n"
        "1. 원 질문과 지금까지 돌아온 멤버의 결과를 읽는다.\n"
        "2. 지금 단계에 맞는 패턴을 고른다. 회차마다 바꿔도 된다.\n"
        "   - direct: 멤버 없이 네가 바로 답한다. 작업 없이 답할 수 있는 질문일 때만 쓴다.\n"
        "   - solo: 가장 맞는 멤버 한 명에게 과제 전체를 맡긴다.\n"
        "   - pipeline: 이번 회차에 한 명을 부르고, 다음 회차에 그 결과를 이어받을 다음 멤버를 부른다(예: 계획 → 구현 → 시험).\n"
        "   - review: 만드는 멤버와 검토하는 멤버를 번갈아 부른다. 검토가 통과를 말하거나 시험이 초록이면 끝낸다.\n"
        "   - split: 서로 독립인 부분을 여러 멤버에게 나눠 같은 회차에 부르고, 다음 회차에 결과를 합친다.\n"
        "   - finish: 필요한 것을 다 얻었다. 아무도 부르지 않고 최종 답을 쓴다.\n"
        "3. 부를 멤버는 call 에서 true, 나머지는 false 다. brief 에는 그 멤버가 할 일을 구체적으로 쓴다 — 멤버는 원 질문과 네 답을 "
        "받고, 다른 멤버의 직전 결과도 본다. 부르지 않는 멤버의 brief 는 빈 문자열이다.\n"
        "4. 아무도 부르지 않으면 실행이 끝나고 answer 가 사용자에게 가는 최종 답이다. 멤버의 결과를 근거로 완결된 답을 써라 — "
        "\"위 결과를 참고\" 처럼 미루지 마라. 멤버를 부르는 회차의 answer 는 빈 문자열이다.\n\n"
        "규칙:\n"
        "- 멤버의 일을 네가 대신하지 마라. 네 도구는 멤버다(direct 만 예외).\n"
        f"- 멤버마다 이 실행에서 돌아올 수 있는 횟수는 {budget}번이다. 남은 예산은 과제 절의 [감독자] 줄에 있고, 예산이 다 된 멤버를 "
        "부르면 실행이 미해결로 끝난다.\n"
        "- 진전이 없으면 같은 멤버에게 같은 지시를 되풀이하지 말고 다른 멤버 · 다른 패턴을 고르거나 끝내라.\n"
        "- 검증 신호(시험 결과, 검토자의 통과)가 있으면 그것을 근거로 끝낸다. 신호 없이 검토를 되풀이하지 마라."
    )


def conductor_schema(keys: list[str]) -> dict[str, Any]:
    """지휘자의 출력 힌트 스키마 — 조건 `output.call.<키> == true` 가 이 칸을 읽고, 최종 답은 `answer` 다(`display_field`)."""
    return {
        "pattern": "|".join(PATTERNS) + " — 이번 회차에 고른 모양",
        "call": {k: "bool — 이번 회차에 이 멤버를 부르면 true" for k in keys},
        "brief": {k: "text — 이 멤버에게 맡길 일(부르지 않으면 빈 문자열)" for k in keys},
        "reason": "text — 이 패턴과 멤버를 고른 까닭 한 줄",
        "answer": "text — 아무도 부르지 않을 때 사용자에게 갈 완결된 최종 답(멤버를 부르는 회차에는 빈 문자열)",
    }


def _handoff_goal(key: str) -> str:
    return (f"지휘자가 이번 회차에 너를 불렀다. 지휘자 답의 brief.{key} 가 너에게 맡긴 일이다 — 그 일을 네 역할대로 끝내라. "
            "원 질문은 맥락이고, brief 가 비었으면 원 질문을 네 역할로 다뤄라. 다른 멤버의 직전 결과가 보이면 그것을 이어서 써라.")


def compile_dynamic(struct: dict[str, Any], agent_lookup: Optional[AgentLookup] = None) -> dict[str, Any]:
    """동적 팀 → 감독자 루프 한 장(D137). 동적이 아니면 원본 그대로(멱등 — 컴파일 결과에는 `policy.orchestration` 이 없다).

    지휘자 노드는 멤버 한 명(`lead_of`)의 실행체와 능력의 경계(`_BORROWED`)를 빌리고 headless 로 돈다 — 고른 멤버를 여는 조건은 정확한
    출처의 답에서만 닫힌다(D116, PTY 화면 스크랩은 못 읽는다). `raw` 는 늘 거짓이다 — 로스터가 raw 인 에이전트를 빌려도 지휘자의 지시가 실려야 한다. 멤버마다 지휘자 → 멤버 조건 엣지(인계 지시 포함)와 멤버 → 지휘자 돌아오는 엣지(예산)가 하나씩이다.
    정책에 `on_node_failure` 가 없으면 `skip` 이다 — 멤버가 실패하면 run 을 멈추지 않고 그 실패가 지휘자에게 돌아가 다른 멤버 ·
    다른 패턴을 고르게 한다. 지휘자 자신이 실패하면 최종 노드의 실패라 run 은 그대로 `failed` 다.
    """
    o = settings_of(struct)
    if o is None:
        return struct
    errors, _ = problems(struct, agent_lookup)
    if errors:
        raise OrchestrationError(errors[0])
    out = copy.deepcopy(struct)
    members = members_of(out)
    if len(members) == 1:
        return _alone(out, members[0])
    lead_id = lead_of(out, agent_lookup)
    lead = next(n for n in members if n["id"] == lead_id)
    budget = int(o.get("member_budget") or DEFAULT_MEMBER_BUDGET)
    keys = member_keys([n["id"] for n in members])
    cid = free_id(CONDUCTOR_ID, {n["id"] for n in members})
    conductor: dict[str, Any] = {"id": cid, "kind": "agent"}
    conductor.update(borrow(lead))
    conductor.update({
        "role": {"title": CONDUCTOR_TITLE, "scope": CONDUCTOR_SCOPE},
        "role_prompt": conductor_prompt(members, keys, budget),
        "transport": "headless",
        "raw": False,
        "dispatch": True,
        "output_contract": "structured_json",
        "output_schema": conductor_schema(list(keys.values())),
        "display_field": "answer",
    })
    edges: list[dict[str, Any]] = []
    for n in members:
        key = keys[n["id"]]
        edges.append({"from": cid, "to": n["id"], "condition": f"output.call.{key} == true",
                      "transfer": {"mode": "relay", "payload": "full"},
                      "handoff": {"goal": _handoff_goal(key), "expects_reply": True}})
        edges.append({"from": n["id"], "to": cid, "max_iterations": budget,
                      "transfer": {"mode": "relay", "payload": "full"}})
    for n in members:
        n.pop("position", None)                  # 지휘자는 좌표가 없다 — run 그림(Runs)이 지휘자 → 멤버를 한 판으로 다시 배치하게 한다(조직 블록 평탄화와 같다)
    graph = out.setdefault("graph", {})
    graph["nodes"] = [conductor, *members]
    graph["edges"] = edges
    graph["parallel_groups"] = []
    graph["final_output"] = cid
    graph.pop("final_outputs", None)
    policy = {k: v for k, v in (out.get("policy") or {}).items() if k != "orchestration"}
    policy.setdefault("on_node_failure", "skip")
    out["policy"] = policy
    meta = out.setdefault("meta", {})
    meta["expansion"] = {**(meta.get("expansion") or {}), "conductors": [{
        "conductor": cid, "lead": lead_id, "member_budget": budget, "members": {key: nid for nid, key in keys.items()},
    }]}
    return out


def _alone(out: dict[str, Any], member: dict[str, Any]) -> dict[str, Any]:
    """멤버가 하나인 풀 — 지휘할 것이 없어 그 멤버가 그대로 돈다(고정 1노드 팀과 같은 그래프). 지휘자를 붙이면 노드가 둘이 되어 단일 모델
    판정이 풀리고(`TeamRunner.single_model`), plan run 의 다노드 예외(D28)로 그 멤버의 네이티브 권한이 넓어진다(교차 검토 2회차 P0)."""
    member.pop("position", None)
    graph = out.setdefault("graph", {})
    graph.update({"nodes": [member], "edges": [], "parallel_groups": [], "final_output": member["id"]})
    graph.pop("final_outputs", None)
    out["policy"] = {k: v for k, v in (out.get("policy") or {}).items() if k != "orchestration"}
    return out


def pool_view(struct: dict[str, Any]) -> dict[str, Any]:
    """컴파일하지 않고 읽는 풀 팀(동적 · 스웜) — 멤버만 남기고 그린 엣지 · 병렬 그룹을 걷으며, 출구(`final_output`)가 멤버가 아니면 첫 멤버로 둔다.
    노드마다 승인 계획과 견주는 Del 의 저장 게이트가 중첩 블록까지 이 모양으로 펼친다 — 원본의 출구는 풀 팀에서 쓰지 않아 지운 노드를 가리킬 수 있다
    (교차 검토 2회차 P2). 풀 팀이 아니거나 멤버가 없으면 원본 그대로."""
    if not is_pool(struct):
        return struct
    out = copy.deepcopy(struct)
    members = members_of(out)
    if not members:
        return struct
    graph = out.setdefault("graph", {})
    graph["edges"] = []
    graph["parallel_groups"] = []
    if graph.get("final_output") not in {n["id"] for n in members}:
        graph["final_output"] = members[0]["id"]
    graph.pop("final_outputs", None)
    return out


def conductor_records(struct: Any) -> list[dict[str, Any]]:
    """문서의 지휘자 기록(`meta.expansion.conductors`) 가운데 모양이 맞는 것 — 열린 메타데이터라 손으로 적힌 값(숫자 · 목록 id 따위)을 믿지 않는다."""
    meta = struct.get("meta") if isinstance(struct, dict) else None
    expansion = meta.get("expansion") if isinstance(meta, dict) else None
    records = expansion.get("conductors") if isinstance(expansion, dict) else None
    return [r for r in records if isinstance(r, dict) and isinstance(r.get("conductor"), str) and isinstance(r.get("lead"), str)
            and isinstance(r.get("members"), dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in r["members"].items())
            and isinstance(r.get("block", ""), str)] if isinstance(records, list) else []


def namespaced(record: dict[str, Any], block: str, sep: str) -> dict[str, Any]:
    """중첩 블록 `block` 안에서 컴파일한 지휘자 기록을 바깥 그래프의 id(`<block><sep><id>`)로 — 평탄화가 하위 노드 id 에 붙이는 것과 같은 접두다."""
    def ns(x: str) -> str:
        return f"{block}{sep}{x}"
    return {**record, "conductor": ns(record["conductor"]), "lead": ns(record["lead"]),
            "members": {k: ns(v) for k, v in (record.get("members") or {}).items()},
            "block": ns(record["block"]) if record.get("block") else block}

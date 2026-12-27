"""사람의 승인을 기다리는 Task 의 실행 조건 — 승인 창이 보이는 것 — 과, 위임 요청이 고른 모델 · 강도(`pick`)의 검사(D551).

조건은 **실제로 돌 노드**에서 읽는다(`task_cost.nodes_for` — 러너와 같은 준비로 편 노드). 그래서 창이 말하는 모델 · 강도가 run 이 실제로 싣는
값과 갈라지지 않는다. 평탄화가 채우지 않은 모델 · 강도는 None 이고 화면은 그것을 그 CLI 자기 설정으로 읽는다 - 짐작해 채우지 않는다
(D111 · `default_model` 의 규칙 그대로). 노드를 펴지 못하면 노드 목록이 비고(`nodes: []`), 화면은 승인을 켜지 않는다(닫힌 채 실패).

고른 모델 · 강도의 허용 목록은 MCP 의 `list_agents` 가 에이전트마다 내는 `models[]`(`agent_profiles._build_models_section`)와 같은 두 함수
(`candidate_submodels` · `supported_efforts`)로 만든다 - 목록에서 고른 값이 여기서 거절되지 않는다.

에이전트 하나에게 맡긴 일은 실행 자리(D651 3단계 - Task 의 `runner`, `task_threads.placement`)도 조건이다: 창이 `Runs in Chat`(엔진 스레드) · `Runs in Nabla`(Nabla 의 실행기)와
까닭 한 줄을 보이고, 엔진에서 도는 일의 모델 · 강도는 엔진이 받을 값이다. 자리는 요청 때 정한 값이라 지문 안에서 바뀌지 않는다.

**승인은 사람이 본 조건에 붙는다.** 요청 때 조건의 지문을 Task 에 적고(`seal`), 승인 때 지금 조건으로 다시 잰다(`changed`). 다르면 시작하지 않고 그 요청을 닫는다 - 연결이 창을 띄운 뒤 팀을
고쳐 사람이 본 것과 다른 것을 돌리는 길을 닫는다. 지문이 어긋난 동안에는 창이 승인을 켜지 않으므로(`view_for_person` 의 `changed`) 사람이 승인 전에 본 조건은 언제나 지문의 조건이다. 지문은 창의
칸과 **준비를 마친 그래프 전체**(중첩 팀의 노드 · 역할 지시 · 엣지와 그 승인 게이트)를 덮고, run 을 만드는 자리가 실제로 돌 그래프로 한 번 더 잰다(`runs_as_sealed`) - 승인 문의 확인과 시작 사이의 저장도
지나가지 못한다.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from backend import roster

_NAME_CAP = 120
_TEAM_NAME_CAP = 120


def model_options(agent_id: str) -> tuple[list[dict[str, Any]], Optional[str]]:
    """(이 에이전트에서 고를 수 있는 모델과 그 강도들, 고르지 않았을 때의 기본 서브모델). 없는 에이전트는 ([], None)."""
    from backend import agent_profiles
    from backend.single import supported_efforts

    doc = roster.get_agent(agent_id)
    if doc is None:
        return [], None
    by_model = {str(m["id"]): m for m in agent_profiles.model_catalog() if isinstance(m, dict) and m.get("id")}
    entry = agent_profiles._resolve_model_entry(doc, by_model)
    options = [{"model": sub, "efforts": [str(e) for e in supported_efforts(entry, sub)]}
               for sub in agent_profiles.candidate_submodels(entry, doc) if isinstance(sub, str) and sub and sub != "agent-default"]
    primary = agent_profiles._primary_submodel(entry, doc) or None
    return options, primary


def pick_problem(agent_id: str, pick: dict[str, Any]) -> Optional[str]:
    """고른 모델 · 강도가 이 에이전트에서 안 되면 모델이 읽고 고칠 영어 한 문장, 되면 None. 값은 카탈로그의 이름만 되비춘다(요청의 글은 싣지 않는다)."""
    options, primary = model_options(agent_id)
    names = [o["model"] for o in options]
    model, effort = pick.get("model"), pick.get("effort")
    if model is not None and model not in names:
        if not names:
            return "This agent has no model choice. Omit model, or pick another agent from list_agents"
        return "model must be one of this agent's models from list_agents: " + ", ".join(names[:30])
    if effort is None:
        return None
    target = model or primary
    efforts = next((o["efforts"] for o in options if o["model"] == target), [])
    if effort not in efforts:
        if not efforts:
            return "This model takes no effort setting. Omit effort"
        return f"effort for {target} must be one of: " + ", ".join(efforts)
    return None


def _base_name(doc: dict[str, Any]) -> Optional[str]:
    """커스텀(특화) 에이전트가 올라탄 기반 에이전트의 이름 - 같은 모델 행(`engine.model_id`)의 기반 등록. 없으면 그 모델 행 id."""
    mid = (doc.get("engine") or {}).get("model_id") if isinstance(doc.get("engine"), dict) else None
    if not isinstance(mid, str) or not mid:
        return None
    for other in roster.list_agents():
        if (other.get("id") != doc.get("id") and roster.agent_class(other) == roster.BASE
                and isinstance(other.get("engine"), dict) and other["engine"].get("model_id") == mid):
            return str(other.get("name") or other.get("id"))[:_NAME_CAP]
    return mid


def _agent_row(agent_id: Any) -> dict[str, Any]:
    doc = roster.get_agent(agent_id) if isinstance(agent_id, str) and agent_id else None
    if doc is None:
        return {"agent_id": agent_id if isinstance(agent_id, str) else None, "agent_name": agent_id if isinstance(agent_id, str) else None,
                "specialized": False, "base_name": None}
    specialized = roster.agent_class(doc) == roster.CUSTOM
    return {"agent_id": agent_id, "agent_name": str(doc.get("name") or agent_id)[:_NAME_CAP], "specialized": specialized,
            "base_name": _base_name(doc) if specialized else None}


def _flat(task: dict[str, Any]) -> dict[str, Any]:
    """지금 돌면 실제로 실릴 평탄한 그래프. 팀이 없어졌거나 준비를 못 지나면 빈 그래프다 - 조건을 말할 수 없으면 창이 승인을 켜지 않는다(상세 응답 전체를 깨지 않는다)."""
    from backend import task_cost

    try:
        return task_cost.graph_for(task)
    except Exception:  # noqa: BLE001 - 위 까닭 그대로
        return {}


def _digest(task: dict[str, Any], graph: dict[str, Any]) -> str:
    """실행을 정하는 것의 지문 - 창의 칸과 평탄한 그래프 전체. 요청한 쪽의 이름과 기한은 넣지 않는다(시작 조건이 아니다).
    실행 자리(D651 3단계, Task 의 `runner` - 엔진에 보낼 대상 · 모드 · 모델 · 강도 · 작업 자리 · 스레드)도 든다 - 사람은 본 자리에서만 돌린다. 칸이 없는 옛 Task 의 지문은 그대로다
    (그 칸이 생기기 전에 봉인한 승인이 깨지지 않게)."""
    shown = view(task, graph)
    core = {name: shown.get(name) for name in ("target", "nodes", "requested", "workspace")}
    if isinstance(task.get("runner"), dict):
        core["runner"] = task["runner"]
    core["graph"] = graph
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def seal(task: dict[str, Any]) -> str:
    """요청 때의 조건의 지문(스레드에서)."""
    return _digest(task, _flat(task))


def changed(task: dict[str, Any]) -> bool:
    """요청 뒤에 조건이 바뀌었는가(스레드에서). 적힌 지문이 없어도 바뀐 것이다 - 지문 없이 승인이 시작까지 가는 길이 없다."""
    return _digest(task, _flat(task)) != task.get("start_conditions")


def runs_as_sealed(task: dict[str, Any], graph: dict[str, Any]) -> bool:
    """run 을 만드는 자리가 준비를 마친 평탄한 그래프가 사람이 승인한 그대로인가(스레드에서)."""
    return _digest(task, graph) == task.get("start_conditions")


def view_for_person(task: dict[str, Any]) -> dict[str, Any]:
    """승인 창이 읽는 조건 - 시작 승인이면 요청 뒤에 바뀌었는지(`changed`)를 얹는다. 실행 요청은 팀 판(`run_request_view`)이 같은 일을 한다."""
    graph = _flat(task)
    shown = view(task, graph)
    if task.get("start_approval") is True:
        shown["changed"] = _digest(task, graph) != task.get("start_conditions")
    return shown


def view(task: dict[str, Any], graph: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """승인 창의 실행 조건(스레드에서 - 로스터 · 팀 · 카탈로그 파일을 읽는다). 노드마다 누가(이름 · 특화면 기반) 무슨 모델 · 강도 · 권한으로 도는가. `graph` 를 주면 그 그래프로 그린다."""
    from backend import tasks

    assignee = task.get("assignee") if isinstance(task.get("assignee"), dict) else {}
    rows = []
    for node in ((_flat(task) if graph is None else graph).get("nodes") or []):
        if not isinstance(node, dict):
            continue
        if node.get("kind") in ("function", "human"):
            continue                                     # 에이전트가 돌지 않는 노드
        model = node.get("model") if isinstance(node.get("model"), dict) else {}
        agent = _agent_row(node.get("agent_ref") or model.get("id"))
        sub, effort = model.get("submodel"), node.get("effort")
        rows.append({"id": node.get("id"), **agent,
                     "model": sub if isinstance(sub, str) and sub else None,
                     "effort": effort if isinstance(effort, str) and effort else None,
                     "permission": tasks.effective_node_permission(node, str(task.get("permission") or "plan")),
                     **({"pool": [a for a in node["pool"] if isinstance(a, str)]} if isinstance(node.get("pool"), list) and node["pool"] else {})})
    if isinstance(assignee.get("team_id"), str):
        from backend import storage

        doc = storage.get_structure(assignee["team_id"]) or {}
        name = ((doc.get("meta") or {}) if isinstance(doc.get("meta"), dict) else {}).get("name")
        target = {"kind": "team", "id": assignee["team_id"], "name": str(name or assignee["team_id"])[:_TEAM_NAME_CAP]}
    else:
        agent = _agent_row(assignee.get("agent_id"))
        target = {"kind": "agent", "id": agent["agent_id"], "name": agent["agent_name"], "specialized": agent["specialized"],
                  "base_name": agent["base_name"]}
    pick = task.get("pick") if isinstance(task.get("pick"), dict) else {}
    from backend import task_threads

    runner = task_threads.condition(task)
    if runner is not None and runner["kind"] == task_threads.ENGINE and rows:
        # 엔진에서 도는 일은 엔진이 받을 모델 · 강도로 돈다(요청 때 정해 그대로 보낸다 - 엔진은 다르면 거절한다). 창은 그것을 보인다
        rows[0] = {**rows[0], "model": runner.get("model"), "effort": runner.get("effort")}
    out = {"target": target, "nodes": rows,
           "requested": {"model": pick.get("model"), "effort": pick.get("effort")},
           "workspace": task.get("workspace_ref"),
           "requester": {"connection": task.get("connection"), "service": task.get("service")},
           "expires_at": task.get("expires_at")}
    if runner is not None:
        out["runner"] = {"kind": runner["kind"], "reason": runner.get("reason")}     # 승인 창의 `Runs in Chat` · `Runs in Nabla` 와 까닭 한 줄
    return out

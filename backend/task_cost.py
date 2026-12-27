"""Task 의 종량 비용 문 — 계획 뽑기 · 대기 승인 만들기 · 닫기 · 정산 · 훑기 (Nebula N1 design §6.4 의 Task 흐름).

`tasks.TaskService` 의 비동기 흐름(Task 마다 잠금 · 세 쓰기의 차례 · 되돌림 · 회복)은 `tasks.py` 에 있고, 이 파일은 그 흐름이 부르는 동기 부품이다 — 파일을 읽고 장부 잠금을 쥘 수
있으므로 스레드에서 부른다. 판정(분류 · 상한 증거 · 견적 · 승인 기록)은 `spend_gate`, 장부는 `spend_ledger` 이고 여기서 새로 짓지 않는다.

Task 의 승인은 `scope: "task"` 이고 Task 하나(연결 + `request_id` + 지문)에만 붙는다. 다시 짠 계획은 다른 `plan_id` 의 다른 Task 라 따로 승인받는다. 예약은 승인의 커밋
(`TaskService.approve_cost` 의 ②)에서만 생기고 승인마다 정확히 한 번이다 — 예약이 풀린 승인은 다시 쓰지 않고 `seq + 1` 의 새 승인으로 이어 간다(`rollback`).
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Optional

from backend import roster, spend_gate, spend_ledger, storage, tasks

_log = logging.getLogger("nabla.task_cost")

#: 승인이 풀린 까닭 - 승인 파일의 `reason`
START_REFUSED = "start_refused"
SHRUNK = "shrunk"


def agent_request_kwargs(agent_id: str, execution: Any) -> dict[str, Any]:
    """Task 가 에이전트 하나를 맡길 때 채팅 턴 요청에 싣는 실행 설정(모델 · 서브모델 · 강도 · 전송로 …). `tasks_api.ServerRuns.start_agent` 가 쓰는 규칙 그대로다 - 계획이 이 규칙으로
    짠 구조와 실제로 도는 구조가 갈라지지 않게 한 곳에 둔다."""
    out: dict[str, Any] = {}
    if not isinstance(execution, dict):
        return out
    doc = roster.get_agent(agent_id) or {}
    overlay = roster.node_overlay(doc)
    base_mid = (overlay.get("model") or {}).get("id") or agent_id
    models = storage.list_models()
    known_ids = {m.get("id") for m in models if isinstance(m, dict) and m.get("id")}
    exec_mid = execution.get("model")
    mid = exec_mid if (isinstance(exec_mid, str) and exec_mid in known_ids) else base_mid
    submodel = execution.get("submodel") if isinstance(execution.get("submodel"), str) and execution.get("submodel") else None
    if mid or submodel:
        out["model"] = {"id": mid, **({"submodel": submodel} if submodel else {})}
    eff = execution.get("effort")
    if isinstance(eff, str) and eff.strip():
        out["effort"] = eff.strip()
    if execution.get("transport") in ("headless", "pty"):
        out["transport"] = execution["transport"]
    if execution.get("dynamic_workflow") in (True, False, "on", "default", "off"):
        out["dynamic_workflow"] = execution["dynamic_workflow"]
    if isinstance(execution.get("fanout_limits"), dict):
        out["fanout_limits"] = execution["fanout_limits"]
    return out


def graph_for(task: dict[str, Any]) -> dict[str, Any]:
    """이 Task 가 실제로 돌 때의 평탄한 그래프 - 팀은 러너와 같은 준비(`tasks._prepared_team`)로, 에이전트는 즉석 solo 구조를 같은 준비로 편 것이다(평탄화가 기본 서브모델을
    채우므로 그 뒤의 노드로 분류해야 실제로 도는 모델과 같다)."""
    assignee = task.get("assignee") or {}
    if isinstance(assignee.get("team_id"), str):
        return tasks._prepared_team(assignee["team_id"]).get("graph") or {}
    from backend import run_prep
    from backend.runs_api import _agent_solo_structure

    agent_id = str(assignee.get("agent_id") or "")
    doc = roster.get_agent(agent_id)
    if doc is None:
        return {}
    kw = agent_request_kwargs(agent_id, task.get("execution"))
    struct = _agent_solo_structure(agent_id, doc, permission=task.get("permission"), model=kw.get("model"), effort=kw.get("effort"),
                                   transport=kw.get("transport"), dynamic_workflow=kw.get("dynamic_workflow"),
                                   fanout_limits=kw.get("fanout_limits"))
    prep = run_prep.prepare_structure(struct)
    if not prep.ok or not isinstance(prep.structure, dict):
        return {}
    return prep.structure.get("graph") or {}


def nodes_for(task: dict[str, Any]) -> list[dict[str, Any]]:
    """그 그래프의 노드들(`graph_for`)."""
    return [n for n in graph_for(task).get("nodes") or [] if isinstance(n, dict)]


def plan(task: dict[str, Any]) -> list[dict[str, Any]]:
    return spend_gate.plan_items(nodes_for(task), storage.list_models())


def gate(task: dict[str, Any]) -> Optional[dict[str, Any]]:
    """새 Task 의 비용 문 - 스레드에서. 구독 · 로컬이면(그리고 비용 문이 없거나 가만히 있으면) None, 바로 시작한다(D165). 종량 · 모름인데 상한을 구할 수 없으면 Task 를 만들기 전에
    `CostError`(422, 승인 기록 없음 · 어댑터 호출 없음). 상한을 구할 수 있으면 `pending` 승인(24시간)을 만들고 Task 에 실을 `cost` 칸을 돌려준다 - 시작하지 않는다."""
    items = _metered(task)
    if not items:
        return None
    approval = spend_gate.request_approval(scope="task", key=task["id"], fingerprint=task["fingerprint"], items=items,
                                           estimate_doc=spend_gate.plan_estimate(items), plan_id=str(task.get("plan_id") or ""),
                                           seq=0, task_id=task["id"])
    return cost_field(approval)


def needs_approval(task: dict[str, Any]) -> bool:
    """이 Task 의 시작을 사람이 Nabla 의 비용 카드에서 정하는가 - 재기만 하고 아무것도 쓰지 않는다(D763 - 그런 일은 비서가 따로 묻지 않는다). 상한을 구할 수 없으면
    `gate` 와 같은 거절이다."""
    return bool(_metered(task))


def _metered(task: dict[str, Any]) -> list[dict[str, Any]]:
    """비용 승인이 있어야 시작하는 Task 의 실행 계획(짝 전부). 비용 문이 없거나 가만히 있거나 구독 · 로컬뿐이면 빈 목록이고, 상한을 구할 수 없으면 `CostError` 다."""
    if tasks.COST_DOOR is None or spend_gate.inert():
        return []
    items = plan(task)
    required = spend_gate.required_items(items)
    if not required:
        return []
    if no := spend_gate.uncapped(items):
        raise tasks.CostError(422, spend_gate.COST_BOUND_UNAVAILABLE, no.pop("message"), **no)
    return items


def cost_field(approval: dict[str, Any]) -> dict[str, Any]:
    """Task 의 `cost` 칸 - 승인 카드의 요약이다(정본은 승인 파일). 새 Task 칸은 `.get` 으로 읽는다."""
    return {"billing": spend_gate.METERED, "pair": approval.get("pair"), "estimate": approval.get("estimate"),
            "approval_id": approval["approval_id"], "state": "needs_cost_approval",
            "approved_usd": spend_ledger.usd_of(int(approval.get("approved_usd_milli") or 0)), "measured_usd": None}


def pending(task: Any) -> bool:
    """이 Task 가 비용 승인을 기다리며 아직 시작하지 않았는가 - 응답이 202 가 되는 조건이다."""
    return (isinstance(task, dict) and isinstance(task.get("cost"), dict) and task["cost"].get("state") == "needs_cost_approval"
            and task.get("status") == "requested" and not task.get("runs"))


def response(task: dict[str, Any]) -> dict[str, Any]:
    """`needs_cost_approval` 응답(202)의 본문 - 비용 카드가 보이는 것 + Task. 다리(MCP)가 `task` 를 풀어 모델에게 주는 모양으로 옮긴다."""
    cost = task.get("cost") or {}
    approval = spend_gate.read_approval(cost.get("approval_id")) or {}
    return {"status": spend_gate.NEEDS_COST_APPROVAL, "task_id": task.get("id"), "approval_id": cost.get("approval_id"),
            "estimate": cost.get("estimate"), "pairs": spend_gate.pair_views(approval), "daily": spend_gate.daily_view(), "task": task}


# ── 닫기 · 정산 ─────────────────────────────────────────────────────────
def mirror(task_id: str, **fields: Any) -> None:
    """Task 의 `cost` 칸(요약 사본)을 맞춘다 - 정본은 승인 파일이라 실패해도 판정은 틀리지 않는다."""
    def apply(cur: dict[str, Any]) -> Optional[bool]:
        if not isinstance(cur.get("cost"), dict):
            return False
        cur["cost"] = {**cur["cost"], **fields}
        return None

    try:
        tasks._patch(task_id, apply)
    except tasks.TaskError:
        pass


def close_cost(task: Any, *, state: str, reason: str) -> None:
    """Task 가 다른 길로 닫혔다(거절 · 철회 · 만료 · 팀 바뀜) - 비용 승인을 닫고(남은 예약을 **먼저** 푼다) 요약 사본에 적는다. 그 사이에 끊기면 훑기가 닫힌 Task 의 승인을 마저 닫는다."""
    cost = task.get("cost") if isinstance(task, dict) else None
    if not isinstance(cost, dict) or not cost.get("approval_id"):
        return
    try:
        spend_gate.close_approval(cost["approval_id"], state=state, reason=reason)
        mirror(task["id"], state="denied" if state == "denied" else "withdrawn")
    except Exception as exc:  # noqa: BLE001 - 정리가 원래의 닫음(거절 · 철회)을 막으면 안 된다. 훑기가 마저 한다
        _log.warning("cost approval of %s could not be closed (%s)", task.get("id"), type(exc).__name__)


def settle_cost(task: dict[str, Any], run_doc: Any) -> None:
    """Task 의 run 이 끝난 것을 처음 본 때 - 그 승인의 요청 층 정산 합을 `final` 로 적고 남은 예약을 돌려준다. 러너의 `call_executions` 비용 합과 어긋나면 경보만 낸다."""
    cost = task.get("cost") if isinstance(task, dict) else None
    approval_id = cost.get("approval_id") if isinstance(cost, dict) else None
    approval = spend_gate.read_approval(approval_id) if approval_id else None
    if approval is None or approval.get("state") != "approved":
        return
    calls = run_doc.get("call_executions") if isinstance(run_doc, dict) and isinstance(run_doc.get("call_executions"), list) else None
    done = spend_gate.settle_approval(approval_id, calls=calls)
    final = int((done or {}).get("final_usd_milli") or 0)
    mirror(task["id"], state="settled", measured_usd=spend_ledger.usd_of(final))


def successor(old: dict[str, Any]) -> dict[str, Any]:
    """예약이 풀린 승인을 잇는 새 승인 - 같은 견적 · 지문 · 짝 목록, `seq + 1`(id 가 옛 승인에서 정해진다), `replaces` 에 옛 id, `pending` 과 새 기한이다."""
    seq = int(old.get("seq") or 0) + 1
    moment = spend_ledger.now()
    ttl = int(spend_ledger.load_policy()["approval_ttl_hours"])
    doc = dict(old)
    doc.update(seq=seq, replaces=old["approval_id"], state="pending", approved_usd_milli=0, decided_at="", decided_by="", reason="",
               run_id="", consumed_at="", created_at=spend_gate._stamp(moment),
               expires_at=spend_gate._stamp(moment + timedelta(hours=ttl)))
    doc["approval_id"] = spend_gate.make_approval_id(old["scope"], old.get("key", ""), old.get("plan_id", ""),
                                                     int((old.get("estimate") or {}).get("usd_milli") or 0), seq)
    return doc


def rollback(task_id: str, approval_id: str, reason: str) -> Optional[dict[str, Any]]:
    """시작 전 거절의 되돌림(설계 §6.4 의 5 의 「되돌림」) - 장부는 승인마다 예약을 한 번만 받으므로 예약이 풀린 승인은 `pending` 으로 돌리지 않고 닫는다. 차례는 넷이고 단계마다
    지금 상태를 보고 하므로 되풀이해도 같다. ⓐ `release`(접은 장부에서 이미 `released` 일 때만 쓰지 않는다 - 남은 몫이 0 이어도 적는다: 되돌림의 내구 표지다) ⓑ 승인 파일 `withdrawn`
    ⓒ Task 가 대기로 남았으면 새 승인을 없을 때만 ⓓ Task 의 쓰기 한 번 - 의도를 닫고 `cost.approval_id` 를 새 id 로(Task 가 닫혔으면 새 승인 없이 의도만 닫는다). ⓓ 가 커밋이다.
    새 승인(있으면)을 돌려준다."""
    doc = spend_gate.read_approval(approval_id)
    if doc is None:
        return None
    spend_ledger.release_approval(approval_id, since=spend_gate.since_day(doc) or None)                    # ⓐ
    spend_gate.set_state(approval_id, "withdrawn", reason=reason)                                           # ⓑ
    task = tasks.read_task(task_id)
    waiting = (task is not None and task.get("status") == "requested" and (task.get("approval") or {}).get("state") == "pending"
               and (task.get("cost") or {}).get("approval_id") == approval_id)
    fresh: Optional[dict[str, Any]] = None
    if waiting:                                                                                               # ⓒ
        fresh, _created = spend_gate.create_approval(successor(doc))

    def close_intent(cur: dict[str, Any]) -> Optional[bool]:                                                  # ⓓ
        changed = False
        intent = cur.get("start_intent")
        if isinstance(intent, dict) and intent.get("approval_id") == approval_id:
            cur.pop("start_intent")
            changed = True
        cost = cur.get("cost")
        if isinstance(cost, dict) and cost.get("approval_id") == approval_id:
            if fresh is not None:
                cur["cost"] = {**cost, **cost_field(fresh)}
            else:
                cur["cost"] = {**cost, "state": "withdrawn"}
            changed = True
        return None if changed else False

    if task is not None:
        tasks._patch(task_id, close_intent)
    return fresh


# ── 훑기 ───────────────────────────────────────────────────────────────
def sweep(*, min_age_seconds: float = 0.0) -> dict[str, int]:
    """승인과 Task 의 어긋남을 정리한다(기동 때 한 번과 필요할 때). 끊긴 **커밋**은 마저 하지 않는다 - 실행 요청(D472)의 승인 몸은 세션 증명을 요구하는데 기동에는 그것이 없다. 하는 일은
    (1) 그 사이 Task 가 다른 길로 닫혔거나 사라진 Task 의 승인과 남은 예약을 닫는 것 (2) 끊긴 되돌림을 마저 하는 것(의도가 열려 있는데 접은 장부에서 그 승인이 `released`)
    (3) 기한이 지난 대기 승인을 `expired` 로 닫고 Task 를 철회하는 것(예약이 있었으면 풀린다) (4) 끝난 run 의 Task 를 정산하는 것이다. 다시 누르지 않은 끊긴 커밋은 (3) 이 닫는다.
    `min_age_seconds` 보다 새로 시작한 의도는 건드리지 않는다(지금 누르는 중일 수 있다)."""
    stats = {"closed": 0, "rolled_back": 0, "expired": 0, "settled": 0}
    now = spend_ledger.now()
    for approval in spend_gate.list_approvals(states=spend_gate.OPEN_STATES, scope="task", limit=1000):
        aid, task_id = approval["approval_id"], approval.get("task_id", "")
        try:
            task = tasks.read_task(task_id)
            if task is None or task.get("status") in ("rejected", "withdrawn"):
                spend_gate.close_approval(aid, state="denied" if (task or {}).get("status") == "rejected" else "withdrawn", reason="task_closed")
                stats["closed"] += 1
                continue
            intent = task.get("start_intent") if isinstance(task.get("start_intent"), dict) else None
            since = spend_gate.since_day(approval) or None
            if intent and intent.get("approval_id") == aid:
                at = spend_gate.parse_stamp(intent.get("at"))
                fresh_press = at is not None and (now - at).total_seconds() < min_age_seconds
                if not fresh_press and spend_ledger.peek_status(aid, since=since)["state"] == "released":
                    rollback(task_id, aid, START_REFUSED)
                    stats["rolled_back"] += 1
                    continue
            if task.get("status") in tasks.TERMINAL and approval.get("state") == "approved":
                run_id = ((task.get("runs") or [{}])[-1] or {}).get("run_id")
                settle_cost(task, storage.get_run(run_id) if isinstance(run_id, str) and storage.valid_run_id(run_id) else None)
                stats["settled"] += 1
                continue
            pressing = intent is not None and intent.get("approval_id") == aid and not at_stale(intent, now, min_age_seconds)
            if approval.get("state") == "pending" and spend_gate.is_expired(approval, now) and task.get("status") == "requested" and not pressing:
                spend_gate.close_approval(aid, state="expired", reason="expired")
                tasks.withdraw_expired(task_id)
                mirror(task_id, state="withdrawn")
                stats["expired"] += 1
        except Exception as exc:  # noqa: BLE001 - 한 건의 실패가 훑기를 멈추면 안 된다
            _log.warning("spend sweep skipped %s (%s)", aid, type(exc).__name__)
    _finish_rollbacks(stats, now, min_age_seconds)
    return stats


def _finish_rollbacks(stats: dict[str, int], now: Any, min_age_seconds: float) -> None:
    """롤백이 ⓑ(승인 `withdrawn`) 뒤 · ⓓ(Task 쓰기) 앞에서 끊겼다 - 승인은 더는 열린 것이 아니라 위의 훑기가 못 본다. 그 Task 는 의도가 열려 있고 `cost.approval_id` 가 닫힌 승인을 가리키며 접은 장부가
    `released` 다 - 롤백이 진행 중이던 표지다(`R_a = 0` 이나 승인 파일의 상태만으로 추정하지 않는다). 롤백의 단계는 모두 멱등이라 처음부터 다시 해도 같은 끝에 닿는다(새 승인은 id 가 `seq + 1` 에서 정해져 있어
    이미 만들었으면 그대로 돌려받는다)."""
    for task in tasks.shared_tasks():            # 찾기만 한다(D827) - 고치는 것은 `rollback` 이 제 잠금 아래 다시 읽은 문서다
        try:
            intent = task.get("start_intent") if isinstance(task.get("start_intent"), dict) else None
            cost = task.get("cost") if isinstance(task.get("cost"), dict) else None
            if intent is None or cost is None or task.get("status") != "requested":
                continue
            aid = intent.get("approval_id")
            if not aid or cost.get("approval_id") != aid or not at_stale(intent, now, min_age_seconds):
                continue
            approval = spend_gate.read_approval(aid)
            if approval is None or approval.get("state") != "withdrawn":
                continue
            if spend_ledger.peek_status(aid, since=spend_gate.since_day(approval) or None)["state"] != "released":
                continue
            rollback(task["id"], aid, str(approval.get("reason") or START_REFUSED))
            stats["rolled_back"] += 1
        except Exception as exc:  # noqa: BLE001 - 한 건의 실패가 훑기를 멈추면 안 된다
            _log.warning("spend sweep skipped the rollback of %s (%s)", task.get("id"), type(exc).__name__)


def at_stale(intent: dict[str, Any], now: Any, min_age_seconds: float) -> bool:
    """이 시작 의도가 `min_age_seconds` 보다 오래됐는가 - 새 의도는 지금 누르는 중일 수 있어 훑기가 건드리지 않는다."""
    at = spend_gate.parse_stamp(intent.get("at"))
    return at is None or (now - at).total_seconds() >= min_age_seconds

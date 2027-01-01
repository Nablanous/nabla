"""종량 API 비용 문의 라우트 (Nebula N1 design §6, HARD RULE) - 정책 · 오늘의 합계 · 승인 · 과금 선언 · 상한 증거의 저장 · 준비 상태.

**쓰기는 모두 브라우저 세션만이다** - `api_auth.require_session`(승인 정책이 Off · auto · all 어느 것이어도). `require_human` 이 아니다: 정책이 Off 일 때 전역 토큰 · tailnet 신원도
통과시키는 문이라, 개인 에이전트가 자기 요청의 비용을 스스로 승인하는 길이 된다. 연결 열쇠(D201)는 이 문을 지나지 못한다. 읽기는 일반 인증이면 된다. 요청의 값 · 경로를 되비추지 않는다.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import audit, read_scope, roster, spend_diagnostic, spend_gate, spend_ledger, team_compat, storage, tasks
from backend.api_auth import local_decision_session, require_session

router = APIRouter()


def _service(request: Request) -> Any:
    service = getattr(request.app.state.manager, "task_service", None)
    if service is None:
        raise HTTPException(503, "Nabla's task service is not ready")
    return service


def _proof(session: Any) -> dict[str, Any]:
    """`TaskService._approve_locked` 가 읽는 사람 승인의 증명 - 브라우저 세션이다(`require_human` 이 돌려주는 꼴과 같다)."""
    return {"by": "session", "proof": "session", "session": str(session or "")[:8], "at": time.time()}


def _failed(exc: spend_gate.SpendError) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status)


def _http(exc: tasks.TaskError) -> Exception:
    return exc if isinstance(exc, tasks.CostError) else HTTPException(exc.status, str(exc))


# ── 정책 · 오늘 ─────────────────────────────────────────────────────────
def _policy_view(policy: dict[str, Any]) -> dict[str, Any]:
    return {**policy, "cap_usd_milli": spend_ledger.cap_milli(policy), "limits": {k: list(v) for k, v in spend_ledger.LIMITS.items()},
            "boundaries": list(spend_ledger.BOUNDARIES),
            "scope": "This data folder only - another Nabla data folder that holds a paid API key keeps its own cap and ledger"}


@router.get("/spend/policy")
async def get_policy():
    return _policy_view(await asyncio.to_thread(spend_ledger.load_policy))


@router.post("/spend/policy/preview")
async def preview_policy(body: Any = Body(...)):
    """정책을 바꿀 때 무엇이 일어나는지 - 상한을 낮추면 오늘 걸린 살아 있는 승인의 남은 몫이 늦게 건 것부터 줄어든다. 쓰지 않는다(확인 창이 보인다)."""
    try:
        return await asyncio.to_thread(spend_ledger.preview_policy_change, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.put("/spend/policy")
async def put_policy(request: Request, body: Any = Body(...), session: str = Depends(require_session)):
    """정책(하루 상한 · 다시 승인 문턱 · 승인 기한 · Nebula 세션 예산 · 하루의 경계)을 바꾼다. 상한 바꿈은 장부의 전이다 - 올리기는 줄이 없고, 낮추기는 그 순간 이미 쓴 몫 · 이미 적힌
    예약을 되부르지 않은 채 오늘 걸린 승인의 남은 몫을 늦게 건 것부터 덜어 낸다(감소는 거절하지 않는다). 낮추기의 `shrink` 줄을 먼저 적고 정책 파일을 쓴다."""
    if isinstance(body, dict) and spend_ledger.DECISION_CAP in body and not local_decision_session.get():
        raise HTTPException(403, "Set the Decision API limit in a browser on this computer.")
    try:
        out = await asyncio.to_thread(spend_ledger.set_policy, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, TimeoutError):
        raise HTTPException(409, "The spend ledger is busy. Try again in a moment") from None
    audit.record("spend_policy_saved", "The spend policy changed", actor=audit.actor(_proof(session)), decision="allowed", data_root=storage.root(),
                 detail={"daily_cap_usd_milli": out["cap_usd_milli"], "was_usd_milli": out["was_usd_milli"], "shrunk_usd_milli": out["shrunk_usd_milli"],
                         **({spend_ledger.DECISION_CAP: body[spend_ledger.DECISION_CAP]} if spend_ledger.DECISION_CAP in body else {})})
    return {**out, "policy": _policy_view(out["policy"])}


@router.get("/spend/today")
async def get_today():
    out = await asyncio.to_thread(spend_ledger.today_summary)
    return {**out, "policy": _policy_view(await asyncio.to_thread(spend_ledger.load_policy))}


@router.get("/spend/readiness")
async def get_readiness(request: Request):
    """길마다 비용 문이 걸렸는가 - 이 프로세스의 배선에서 계산한다(`spend_gate.readiness`). 지금은 이 라우트를 부르는 소비자가 없다. 계획된 CLI(CLI PRD §7.10)가 같은 값을
    `GET /api/server` 의 `spend_gate` 깃발로 받아 `tasks` · `runs` 둘을 읽을 예정이고, 그 CLI 쪽은 아직 지어지지 않았다."""
    return spend_gate.readiness(request.app)


# ── 승인 ────────────────────────────────────────────────────────────────
def _task_card(task: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """승인 카드 옆에 보이는 Task 의 요약 - 무엇을 맡겼는지만(결과 · 절대 경로 · 시작 오류는 없다)."""
    if not isinstance(task, dict):
        return None
    brief = task.get("brief") if isinstance(task.get("brief"), dict) else {}
    assignee = task.get("assignee") if isinstance(task.get("assignee"), dict) else {}
    return team_compat.task_response({"id": task.get("id"), "status": task.get("status"), "connection": task.get("connection"),
            "assignee": {k: assignee[k] for k in ("agent_id", "team_id") if isinstance(assignee.get(k), str)},
            "task": str(brief.get("task") or "")[:240], "workspace": task.get("workspace_ref"), "permission": task.get("permission"),
            "source": tasks.source_of(task)["kind"], "has_run": bool(task.get("runs")), "created_at": task.get("created_at")})


def _card(doc: dict[str, Any], remaining: int) -> dict[str, Any]:
    """목록의 승인 한 건 - 기록 + 장부에서 본 남은 몫 + 오늘 남은 몫 안의 제안 + (Task 범위면) 맡긴 일의 요약."""
    item = dict(doc)
    since = spend_gate.since_day(doc) or None
    ledger = spend_ledger.peek_status(doc["approval_id"], since=since)
    item["ledger"] = {"state": ledger["state"], "remaining_usd_milli": ledger["R"]}
    item["expired"] = spend_gate.is_expired(doc) and doc.get("state") == "pending"
    item["suggested_max_usd_milli"] = max(1, min(spend_gate.default_max_milli(doc), remaining)) if remaining > 0 else 0
    if doc.get("scope") == "task":
        task = tasks.read_task(doc.get("task_id"))
        item["task"] = _task_card(task)
        # 승인 파일은 `approved` 인데 Task 에 run 이 없다 - 커밋은 끝났고 시작을 알 수 없다(N1b-3 의 영수증이 잇는다). Withdraw 가 예약을 푼다
        item["not_started"] = bool(doc.get("state") == "approved" and task is not None and not task.get("runs") and task.get("status") == "requested")
    return item


@router.get("/spend/approvals")
async def list_approvals(state: str = "open", scope: Optional[str] = None, limit: int = 100):
    """비용 승인 목록 - 기본은 열린 것(`pending` · `approved`). `state=all` 은 끝난 것까지다. 읽는 김에 기한이 지난 대기 승인을 닫는다(스케줄러를 새로 만들지 않는다)."""
    from backend import task_cost

    if spend_gate.inert():
        return {"approvals": [], "daily": spend_gate.daily_view(), "policy": _policy_view(spend_ledger.load_policy())}
    await asyncio.to_thread(task_cost.sweep, min_age_seconds=120.0)
    # Task 가 아닌 범위(대화 · 노드 대화 · run)의 기한 지난 **돈을 쥔** 승인도 읽는 김에 닫고 남은 몫을 푼다 - 기동 때 한 번뿐이면 서버가 오래 떠 있는 사이 걸린 채 남는다.
    # 기한 지난 대기 승인은 닫지 않는다(돈을 쥐지 않았고 목록이 '기한 지남' 으로 보인다)
    await asyncio.to_thread(spend_gate.sweep, pending=False)

    def build() -> dict[str, Any]:
        states = None if state == "all" else spend_gate.OPEN_STATES if state == "open" else tuple(s for s in state.split(",") if s in spend_gate.STATES)
        docs = spend_gate.list_approvals(states=states or None, scope=scope if scope in spend_gate.SCOPES else None, limit=max(1, min(int(limit), 300)))
        day = spend_ledger.today_summary()
        return {"approvals": [_card(d, day["remaining_usd_milli"]) for d in docs], "daily": spend_gate.daily_view(),
                "policy": _policy_view(spend_ledger.load_policy())}

    return await asyncio.to_thread(build)


def _amount(body: Any) -> tuple[Optional[int], Optional[Any]]:
    """본문의 `approved_usd` → 밀리달러. 없으면 카드의 제안을 쓴다."""
    if body is None:
        return None, None
    if not isinstance(body, dict) or set(body) - {"approved_usd", "share_result", "comment"}:
        raise HTTPException(400, "The body holds approved_usd, share_result and comment only")
    value = body.get("approved_usd")
    if value is None:
        return None, body
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value <= 0 or value > 1000:
        raise HTTPException(400, "approved_usd must be a positive number of US dollars")
    return spend_ledger.milli_ceil(value), body


@router.post("/spend/approvals/{approval_id}/approve")
async def approve(approval_id: str, request: Request, body: Any = Body(None), session: str = Depends(require_session)):
    """비용 승인 - 브라우저 세션만이다. 최대 지출(`approved_usd`)은 사람이 정하고(카드의 제안은 견적), 하루 상한을 넘으면 승인이 있어도 거부한다(409 `daily_cap_reached`)."""
    doc = await asyncio.to_thread(spend_gate.read_approval, approval_id)
    if doc is None:
        raise HTTPException(404, "Approval not found")
    try:
        if doc.get("scope") == "task":
            return team_compat.task_response(await _service(request).approve_cost(approval_id, body, proof=_proof(session)))
        milli, _ = _amount(body)
        out = await asyncio.to_thread(spend_gate.approve_simple, approval_id, approved_milli=milli, session=session)
    except spend_gate.SpendError as exc:
        return _failed(exc)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    audit.record("spend_approved", "A paid run was approved", actor=audit.actor(_proof(session)), decision="allowed", data_root=storage.root(),
                 detail={"approval_id": approval_id, "scope": doc.get("scope"), "approved_usd_milli": out.get("approved_usd_milli")})
    return out


@router.post("/spend/approvals/{approval_id}/reject")
async def reject(approval_id: str, request: Request, body: Any = Body(None), session: str = Depends(require_session)):
    """비용 승인을 거절한다(또는 승인한 뒤 시작하지 않은 것을 철회한다) - 남은 예약은 먼저 풀린다. Task 범위면 그 Task 도 `rejected` 다."""
    doc = await asyncio.to_thread(spend_gate.read_approval, approval_id)
    if doc is None:
        raise HTTPException(404, "Approval not found")
    try:
        if doc.get("scope") == "task":
            task_id = doc.get("task_id")
            task = await asyncio.to_thread(tasks.read_task, task_id)
            if task is None or (task.get("cost") or {}).get("approval_id") != approval_id:
                raise tasks.Conflict("This approval is not waiting")
            if doc.get("state") == "approved" and not task.get("runs"):
                out = await _service(request).stop(task_id)         # 승인 뒤 · 시작 전 - Withdraw 와 같은 길이 예약을 푼다
                return {"task": team_compat.task_response(out["task"]), "action": out["action"]}
            result = await _service(request).reject(task_id, body)
            return {"task": team_compat.task_response(result), "action": "rejected"}
        out = await asyncio.to_thread(spend_gate.reject_simple, approval_id, session=session)
    except spend_gate.SpendError as exc:
        return _failed(exc)
    except tasks.TaskError as exc:
        raise _http(exc) from None
    audit.record("spend_denied", "A paid run was rejected", actor=audit.actor(_proof(session)), decision="denied", data_root=storage.root(),
                 detail={"approval_id": approval_id, "scope": doc.get("scope")})
    return out


# ── 과금 선언 ───────────────────────────────────────────────────────────
def _default_model(doc: dict[str, Any], entry: Optional[dict[str, Any]]) -> str:
    """모델을 고르지 않은 턴(Chat · 위임 Task)이 실제로 부를 모델 - 평탄화의 기본 해석(`default_model.resolve`, 헤드리스 노드는 다이얼을 다 싣는다)과 같은 답이다.
    상속 에이전트는 카탈로그의 기본 서브모델로 돈다. 엔트리의 `cli_model`(Claude Code 는 Fable)로 읽으면 기본 턴이 부르지 않는 모델의 과금 표지로 그 에이전트를 종량이라 적는다 -
    시작 문(`spend_gate.plan_items`)은 채운 노드의 서브모델로 재므로 기본 턴은 구독으로 돈다. 해석이 없으면(CLI 자기 설정 · 기본 없는 엔트리) 예전처럼 엔트리의 기본으로 판정한다."""
    from backend import default_model

    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    mode = roster.default_harness_mode(doc)
    resolved = default_model.resolve(entry, doc, harness_mode=mode)["submodel"] if isinstance(entry, dict) else None
    return spend_gate.effective_model(entry, resolved or engine.get("submodel"), own_setup=mode == "inherit")


@router.get("/spend/agents")
async def list_agents(agent: Optional[str] = None):
    """에이전트마다 지금의 과금 분류와 사람의 선언 - 공식 로그인 상태는 캐시만 본다(새 명령을 띄우지 않는다). 모르면 종량으로 다루고(`unknown`) 물을 등록을 `ask` 에 싣는다.
    분류는 그 에이전트가 모델을 고르지 않고 돌 때의 모델로 잰다(`_default_model`). `measure` 는 이 에이전트로 출력 상한을 잴 모델들이다(`spend_diagnostic.measures`).
    `agent` 를 주면 그 하나를 시작 문과 같이 잰다 - 벤더에게 물어서라도 답한다(D863)."""
    @read_scope.scoped
    def build() -> list[dict[str, Any]]:
        from backend import agent_bindings
        from backend.accounts import store

        out = []
        for doc in roster.list_agents():
            aid = doc.get("id")
            if agent is not None and aid != agent:
                continue
            entry = roster.model_entry(doc)
            pair = spend_gate.make_pair(agent_id=aid, harness=(entry or {}).get("id"), model=_default_model(doc, entry))
            cls = spend_gate.classify_pair(pair, entry, cached_only=agent is None)
            declared = spend_gate.declared_of(agent_bindings.get(aid), store.declaration(aid))
            out.append({"agent_id": aid, "name": doc.get("name") or aid, "billing": cls, "declared": declared, "harness": pair["harness"],
                        "ask": spend_gate.account_of(aid, doc) if cls["basis"] == "unknown" else None, "measure": spend_diagnostic.measures(doc, entry, pair, cls)})
        return out

    return {"agents": await asyncio.to_thread(build)}


@router.put("/spend/billing/{agent_id}")
async def declare_billing(agent_id: str, body: Any = Body(...), session: str = Depends(require_session)):
    """사람의 과금 선언 - `billing`(`subscription` · `metered` · `local`, `null` 이면 지운다). 증거가 없는 하네스를 위한 칸이다: 종량 증거(API 행 · 공식 상태가 API 키 · 과금 표지)가 있으면
    구독이라 적어도 종량이다. 바인딩이 있는 에이전트는 바인딩에, 아니면 계정 등록 파일에 적는다. 브라우저 세션만 쓴다."""
    if not isinstance(body, dict) or set(body) != {"billing"} or (body["billing"] is not None and body["billing"] not in spend_gate.DECLARABLE):
        raise HTTPException(400, "The body holds billing: subscription, metered, local or null")

    def write() -> str:
        from backend import agent_bindings, repository_edit
        from backend.accounts import store

        # 삭제(`roster.delete_agent`)와 같은 저장소 트랜잭션 안에서 존재 확인과 선언 쓰기를 직렬화해
        # 동시 삭제 중 고아 과금 선언 파일이 남아 재사용 ID 에 상속되는 경합을 막는다
        with repository_edit.transaction():
            if roster.get_agent(agent_id) is None:
                raise HTTPException(404, "Agent not found")
            if agent_bindings.declare_billing(agent_id, body["billing"]):
                return "binding"
            store.declare_billing(agent_id, body["billing"])
            return "account"

    where = await asyncio.to_thread(write)
    audit.record("spend_billing_declared", "A billing declaration changed", actor=audit.actor(_proof(session)), decision="allowed", data_root=storage.root(),
                 detail={"agent_id": agent_id, "billing": body["billing"], "where": where})
    return {"agent_id": agent_id, "billing": body["billing"], "where": where}


# ── 상한 증거 ───────────────────────────────────────────────────────────
@router.post("/spend/bounds")
async def save_bound(body: Any = Body(...), session: str = Depends(require_session)):
    """방금 잰 출력 상한의 증거를 이 데이터 폴더의 표에 더한다(D835) - 측정 창의 Save. 본문은 측정의 번호뿐이고 표에는 이 서버가 잰 행이 그대로 든다 - 요청이 실은 행은 받지 않는다.
    저장은 시작의 허락이 아니다: 이 모델의 시작마다 비용 승인과 하루 상한은 그대로다(D320)."""
    if not isinstance(body, dict) or set(body) != {"measurement"} or not isinstance(body["measurement"], str):
        raise HTTPException(400, "The body holds measurement only")
    row = spend_diagnostic.measured(body["measurement"])
    if row is None:
        raise HTTPException(404, "Nabla no longer has this result. Measure the model again")
    try:
        replaced = await asyncio.to_thread(spend_gate.save_bound, row)
    except (OSError, TimeoutError):
        raise HTTPException(409, "The measurement table is busy. Try again in a moment") from None
    saved = {"harness": row["pair"]["harness"], "model": row["pair"]["model"], "cap_field": row["cap_field"], "output_cap": row["output_cap"], "replaced": replaced}
    audit.record("spend_bound_saved", "A measured output cap was saved", actor=audit.actor(_proof(session)), decision="allowed", data_root=storage.root(), detail=saved)
    return saved

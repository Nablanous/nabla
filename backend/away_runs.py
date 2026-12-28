"""본인의 다른 컴퓨터가 이 컴퓨터의 대화에 선 스웜 카드(D808)와 시험 카드(D806)를 누르는 길(D886). 문의 규칙은 `away_door`, 시작하고 읽는 일은 이 컴퓨터의 카드와 같은 `CardRuns` 다.

- **승인은 두 번 본다**(`recheck`). 시작을 준비하는 데 몇 초가 걸리므로, 부탁을 받았을 때와 정말 시작하기 바로 앞에 본다. 그사이 이 컴퓨터 앞의 사람이 거두었으면 모델을 한 번도 부르지 않는다.
- **카드 하나에 하나다.** 멈춤 · 이어 하기 · 나은 설정 옮기기는 run 의 이름이 아니라 카드(`thread`, `item`)로 부른다 - 이 길로 닿는 run 은 그 카드가 시작한 것뿐이다. 이미 도는 것을 다시 시작하거나
  이어 하라고 하면 그 run 으로 답한다.
- **돈이 드는 승인은 이 컴퓨터 앞에서 한다.** 비용 문이 사람의 승인을 기다리면 시작하지 않았다고 답한다. 계정이 어떻게 값을 치르는지도 여기로는 받지 않는다 - 어느 에이전트에게 물어야 하는지만
  말하고(`ask`), 그 에이전트는 답할 때까지 못 낀다.
- **카드가 그리는 것만 말한다.** 계정의 이름과 요금제, 조각의 제목, 일하는 폴더는 싣지 않는다.
"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from backend import api_refusals, audit, chat_swarms_api, eval_runs_api, swarm_api
from backend.away_door import asked_here, expect, in_line, let_in, only
from backend.chat_engine import EngineError
from backend.run_manager import RunRefused

_CARD = {"thread": str, "item": str}
_WORKER = ("id", "name", "usable", "default", "held", "remaining", "metered", "model", "coordinator", "why", "ask")
_PICK = ("agent", "model", "effort", "why", "good_enough")
_SETUP = ("key", "kind", "agent", "harness", "entry", "model", "effort", "differs", "picked", "blocked", "remaining", "metered", "good_enough", "why", "left_out")
_TASK = ("id", "task", "kind", "expected", "source")


def _read(model: type[BaseModel], body: dict[str, Any]) -> Any:
    """카드의 본문 - 이 판이 모르는 칸이 있으면 옛 판이라고 말한다."""
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        first = exc.errors()[0]
        if first["type"] == "extra_forbidden":
            raise api_refusals.Explained(409, "Update Nabla on that computer to use this card", {"code": "update_needed"}) from None
        raise HTTPException(400, f"{'.'.join(map(str, first['loc']))}: {first['msg']}") from None


def _rows(rows: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    return [only(row, keys) for row in rows or []]


def _run(page: dict[str, Any]) -> dict[str, Any]:
    """카드가 그리는 한 장(`chat_swarms.view`)에서 카드가 쓰는 칸."""
    test, brief = page.get("test"), page.get("swarm")
    return {
        **only(page, ("run_id", "goal", "state", "status", "error", "resets_at", "can_resume")),
        "swarm": {**only(brief, ("phase", "paused", "held_by")), "counts": only(brief.get("counts"), ("done", "total")), "goal": _rows(brief.get("goal"), ("text", "state", "why"))} if brief else None,
        "test": {**only(test, ("id",)), "eval": only(test["eval"], ("name",)), "tasks": _rows(test["tasks"], _TASK), "setups": _rows(test["setups"], _SETUP),
                 "rows": _rows(test["rows"], ("case", "setup", "state", "got", "reason")), "use": test["use"], "used": test["used"],
                 "result": {"setups": _rows(test["result"]["setups"], ("key", "right", "graded", "asked", "open")), "notes": _rows(test["result"]["notes"], ("kind", "count", "tasks")),
                            "pick": test["result"]["pick"]}} if test else None,
    }


async def _said(asked: Awaitable[Any]) -> Any:
    """엔진과 비용 문의 거절을 이 문의 답으로. 비용 문의 까닭(`code`)은 화면에게 문의 말로 읽히므로 문장만 싣는다."""
    try:
        return await asked
    except EngineError as exc:
        return JSONResponse(exc.body(), status_code=exc.status)
    except RunRefused as exc:
        if exc.code == "needs_cost_approval":
            return {"run_id": None}
        raise HTTPException(exc.status, str(exc)) from None


def _suggested(manager: Any, body: swarm_api.SwarmSuggest) -> dict[str, Any]:
    """누가 일할 수 있고(`workers`) 이 일이면 누가 무엇으로 도는가(`plan`). 지을 수 없으면 `refused` 가 그 까닭이다."""
    try:
        crew = swarm_api.crew(manager)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        return {"workers": [], "defaults": {}, "plan": None, "refused": exc.detail}
    said = {"workers": _rows(crew["workers"], _WORKER), "defaults": only(crew["defaults"], ("max_workers",))}
    try:
        plan = swarm_api.suggest(manager, body)
    except HTTPException as exc:
        if exc.status_code not in (400, 404):
            raise
        return {**said, "plan": None, "refused": exc.detail}
    runs_on = plan.get("models") or {}
    return {**said, "refused": None, "plan": {
        **only(plan, ("agents", "coordinator", "tools", "programs", "can_start")), "missing": _rows(plan.get("missing"), ("id", "name", "does", "cost", "link")),
        "experts": _rows(plan.get("experts"), ("name", *_PICK)),
        "models": {"workers": _rows(runs_on.get("workers"), _PICK), "coordinator": only(runs_on.get("coordinator"), _PICK) or None} if runs_on else None}}


def _planned(manager: Any, body: eval_runs_api.EvalAsk) -> dict[str, Any]:
    try:
        plan = eval_runs_api.plan(manager, body)
    except HTTPException as exc:
        if exc.status_code not in (400, 404):
            raise
        return {"plan": None, "refused": exc.detail}
    return {"refused": None, "plan": {
        "eval": only(plan["eval"], ("name",)), "agent": only(plan["agent"], ("name",)), "tasks": _rows(plan["tasks"], _TASK), "setups": _rows(plan["setups"], _SETUP),
        "judge": only(plan["judge"], ("entry", "model", "harness")) or None, "problems": plan["problems"], "left": plan["left"], "repeat": plan["repeat"], "most": only(plan["most"], ("calls",))}}


def make_router(manager: Any) -> APIRouter:
    router = APIRouter()
    runs = chat_swarms_api.runs_of(manager)

    async def its_run(body: dict[str, Any]) -> dict[str, Any]:
        """그 카드가 지금 보는 run 한 장."""
        page = (await runs.look(body["thread"], body["item"]))["run"] if await runs.record(body["thread"], body["item"]) else None
        if page is None:
            raise HTTPException(404, "This card has not started anything")
        return page

    @router.get("/chat-cards/run")
    async def card_run(request: Request, thread: str = "", item: str = ""):
        """그 카드가 시작한 것이 어디까지 왔는가 `{run}`. 아직 시작하지 않았으면 그 대화의 권한이다."""
        asked_here(request)

        async def look() -> dict[str, Any]:
            page = await runs.look(thread, item)
            return {"run": _run(page["run"])} if page["run"] else only(page, ("run", "permission"))
        return await _said(look())

    @router.post("/chat-cards/crew")
    async def card_crew(request: Request, body: dict[str, Any] = Body(...)):
        """스웜 카드의 계획 - 시작하지도, 모델을 부르지도 않는다."""
        asked_here(request)
        return await asyncio.to_thread(_suggested, manager, _read(swarm_api.SwarmSuggest, body))

    @router.post("/chat-cards/test-plan")
    async def card_test_plan(request: Request, body: dict[str, Any] = Body(...)):
        """시험 카드의 계획 - 시작하지도, 모델을 부르지도 않는다."""
        asked_here(request)
        return await asyncio.to_thread(_planned, manager, _read(eval_runs_api.EvalAsk, body))

    @router.post("/chat-cards/swarm")
    async def start_card_swarm(request: Request, body: dict[str, Any] = Body(...)):
        """스웜 카드의 Start `{run_id}` - 이미 시작했으면 그것이고, 비용 승인을 기다리면 null 이다."""
        return await _started(request, runs.start_swarm, chat_swarms_api.ChatSwarmStart, body)

    @router.post("/chat-cards/test")
    async def start_card_test(request: Request, body: dict[str, Any] = Body(...)):
        """시험 카드의 Start - 답은 스웜 카드의 것과 같다."""
        return await _started(request, runs.start_test, chat_swarms_api.ChatTestStart, body)

    async def _started(request: Request, start: Any, model: type[BaseModel], body: dict[str, Any]) -> Any:
        device = asked_here(request)
        order = _read(model, body)
        let_in(device)

        async def launch() -> dict[str, Any]:
            had = await runs.record(order.thread, order.item)
            run_id = (await start(order, recheck=lambda: let_in(device)))["run"]["run_id"]
            if had is None:
                audit.record("card_run_started", "Started from another computer", run_id=run_id)
            return {"run_id": run_id}
        return await _said(launch())

    @router.post("/chat-cards/run/stop")
    async def stop_card_run(request: Request, body: dict[str, Any] = Body(...)):
        """도는 것을 멈춘다 `{run_id}` - 이미 끝났으면 그대로다."""
        device = asked_here(request)
        page = await its_run(expect(body, _CARD))
        let_in(device)
        if page["state"] == "running":
            manager.launchers.stop(page["run_id"])
            audit.record("run_stop_requested", "Run stopped from another computer", run_id=page["run_id"])
        return {"run_id": page["run_id"]}

    @router.post("/chat-cards/run/resume")
    async def resume_card_run(request: Request, body: dict[str, Any] = Body(...)):
        """멈춘 데서 이어 한다 `{run_id}` - 이미 돌고 있으면 그 run 이다."""
        device = asked_here(request)
        expect(body, _CARD)

        async def resume() -> dict[str, Any]:
            page = await its_run(body)
            let_in(device)
            if page["state"] == "running":
                return {"run_id": page["run_id"]}
            made = await manager.launchers.resume(page["run_id"], recheck=lambda: let_in(device))
            audit.record("card_run_resumed", "Resumed from another computer", run_id=made["run_id"])
            return {"run_id": made["run_id"]}
        return await _said(resume())

    @router.post("/chat-cards/run/use")
    async def use_card_test(request: Request, body: dict[str, Any] = Body(...)):
        """시험이 고른 설정을 그 에이전트에 옮긴다. 두 번 눌러도 한 번만 한다."""
        device = asked_here(request)
        expect(body, _CARD)
        found = await runs.record(body["thread"], body["item"]) or {}
        if not found.get("exam"):
            raise HTTPException(404, "This card has no test")

        def use() -> dict[str, Any]:
            let_in(device)
            return eval_runs_api.use(found["exam"])
        used = (await in_line(use))["used"]
        audit.record("test_used", "Test result used from another computer", agent=used["agent"])
        return {"agent": used["agent"]}

    return router

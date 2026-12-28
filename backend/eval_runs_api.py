"""평가를 돌리는 HTTP 길(D806) - 무엇을 견줄지 보이고, 시작하고, 결과를 읽고, 나은 설정을 에이전트에 옮긴다. 재고 견주는 일은 `backend/evaluation` 이 하고(공개판에는 없다) 여기는 요청의 꼴과 문뿐이다.

| 라우트 | 문 |
|---|---|
| `POST /api/evals/plan` | 이 PC 주인 - 지금 시작하면 무엇과 무엇을 견주는가. 시작하지도, 모델을 부르지도 않는다 |
| `POST /api/evals/runs` | 브라우저 세션 - 시작. 에이전트가 쥔 열쇠 · 토큰으로는 시작하지 못한다 |
| `GET /api/evals/{eid}/runs` | 이 PC 주인 - 그 평가로 치른 시험들 |
| `GET /api/eval-runs/{rid}` | 이 PC 주인 - 시험 한 장(대화의 카드가 받는 것과 같은 꼴). 도는 동안에는 지금까지다 |
| `POST /api/eval-runs/{rid}/use` | 사람의 확인 - 시험에서 나은 설정을 그 에이전트에 옮긴다. 도구가 함께 붙는 새 에이전트면 브라우저 세션 |

대화의 카드가 시작하는 길은 `POST /api/engine/tests`(`backend/chat_swarms_api.py`)이고 본문이 같다. 시작한 뒤는 여느 run 이다 - 멈춤 · 이어 하기 · 지도가 run 의 라우트 그대로다.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictInt

from backend import availability, chat_swarms, eval_store, optional_modules, repository_edit, roster_api, swarm_api
from backend.api_auth import require_human, require_session
from backend.chat_engine import EngineError
from backend.executor.adapters import build_adapter

ABSENT = "This edition of Nabla keeps evals but cannot run them"
_service = optional_modules.lazy("backend.evaluation.service")
_store = optional_modules.lazy("backend.evaluation.store")
_apply = optional_modules.lazy("backend.evaluation.apply")


class EvalPick(BaseModel):
    """견줄 설정 하나 - 지금 그대로(`own`), 지시와 스킬을 뺀 것(`plain`), 다른 모델 · 강도 · 하네스(`other`)."""
    model_config = ConfigDict(extra="forbid")

    kind: Literal["own", "plain", "other"] = "other"
    agent: Optional[str] = None
    model: Optional[str] = None
    effort: Optional[str] = None


class EvalAsk(BaseModel):
    """무엇을 시험하는가. 평가는 저장한 것의 id(`eval`)이거나 아직 저장하지 않은 정의(`definition`)다 - 정의로 시작하면 그것도 저장한다. 정의의 `version` 이 0 이면 새 평가이고, 읽은 판이면 그 평가를 고친 것이다."""
    model_config = ConfigDict(extra="forbid")

    eval: Optional[str] = None
    definition: Optional[dict[str, Any]] = None
    agent: str
    stakes: Literal["critical", "balanced", "economy"] = "balanced"
    fields: list[str] = []
    repeat: StrictInt = 1
    permission: Literal["research", "edits", "full"] = "research"
    compare: Optional[list[EvalPick]] = None            # 없으면 권하는 대로


class EvalUse(BaseModel):
    """어느 설정을 옮기는가(`s2` 같은 이름). 비우면 시험이 바꾸자고 한 것이다."""
    model_config = ConfigDict(extra="forbid")

    setup: Optional[str] = None


def need() -> None:
    if not optional_modules.present("backend.evaluation"):
        raise HTTPException(404, ABSENT)


@contextmanager
def _unreadable() -> Iterator[None]:
    try:
        yield
    except eval_store.EvalError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except TimeoutError:
        raise HTTPException(409, "This eval is being edited. Try again") from None


def asked(body: EvalAsk) -> Any:
    """요청 → `service.Ask`. 파일을 읽으므로 스레드에서 부른다. 아직 저장하지 않은 정의도 여기서는 읽기만 한다."""
    if (body.eval is None) == (body.definition is None):
        raise HTTPException(400, "Send eval or definition")
    with _unreadable():
        if body.definition is not None:
            doc = eval_store.preview(eval_store.planned(body.definition))
        elif (doc := eval_store.detail(str(body.eval))) is None:
            raise eval_store.EvalMissing("Eval not found")
    return _service.Ask(eval=doc, agent=body.agent, stakes=body.stakes, fields=tuple(body.fields), repeat=body.repeat, permission=body.permission,
                        compare=None if body.compare is None else tuple(pick.model_dump(exclude_none=True) for pick in body.compare))


def plan(manager: Any, body: EvalAsk) -> dict[str, Any]:
    """지금 시작하면 무엇과 무엇을 견주고 모델을 몇 번 부르는가. `problems` 가 있으면 시작할 수 없다."""
    need()
    try:
        return _service.plan(asked(body), check=manager._factory() is build_adapter)
    except _service.Refused as exc:
        raise HTTPException(400, str(exc)) from None


async def begin(manager: Any, body: EvalAsk, *, origin: Optional[dict[str, Any]] = None, recheck: Optional[Callable[[], None]] = None) -> dict[str, Any]:
    """시험을 시작한다 `{id, title, run_id, warnings}` - 사람의 세션인지는 부른 라우트가 먼저 본다. 저장하지 않은 정의는 시작할 수 있는 시험일 때만 저장한다. `recheck` 는 저장하기 앞과
    정말 시작하기 앞에 부르고, 예외를 내면 하지 않는다."""
    need()
    ask = await asyncio.to_thread(asked, body)

    def keep() -> dict[str, Any]:
        if recheck is not None:
            recheck()
        with _unreadable():
            return eval_store.keep(body.definition)
    try:
        return await _service.start(manager, ask, origin=origin, keep=None if body.definition is None else keep, recheck=recheck)
    except _service.Refused as exc:
        raise HTTPException(400, str(exc)) from None


def record(rid: str) -> dict[str, Any]:
    found = _store.read(rid)
    if found is None or not found["runs"]:
        raise HTTPException(404, "Test not found")
    return found


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except repository_edit.DocumentConflict:
        raise
    except _service.Refused as exc:
        raise HTTPException(409, str(exc)) from None
    except EngineError as exc:
        raise HTTPException(exc.status, exc.message) from None
    except TimeoutError:
        raise HTTPException(409, "This agent is being edited. Try again") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


def use(rid: str, setup: Optional[str] = None) -> dict[str, Any]:
    """그 시험이 고른 설정을 에이전트에 옮긴다 `{id, used}` - 누가 눌렀는지는 부른 라우트가 먼저 본다."""
    need()
    record(rid)
    with _refusals():
        used = _apply.use(rid, setup)["used"]
    availability.clear_cache()
    roster_api.invalidate_status_refresh(used["agent"])
    return {"id": rid, "used": used}


def make_router(manager: Any) -> APIRouter:
    router = APIRouter()

    @router.post("/evals/plan")
    def plan_eval(body: EvalAsk):
        """지금 시작하면 무엇과 무엇을 견주는가(`plan`)."""
        return plan(manager, body)

    @router.post("/evals/runs")
    async def run_eval(body: EvalAsk, request: Request):
        require_session(request)
        return await begin(manager, body)

    @router.get("/evals/{eid}/runs")
    def eval_runs(eid: str):
        """그 평가로 치른 시험들 - 새것부터. 평가를 지웠어도 결과는 남아 있다."""
        need()
        return {"eval": eid, "runs": [{**_service.brief(doc), "running": doc["result"] is None and chat_swarms.finished_run(manager, doc["runs"][-1]) is None} for doc in _store.listing(eid)]}

    @router.get("/eval-runs/{rid}")
    async def eval_run(rid: str):
        need()
        found = await asyncio.to_thread(record, rid)
        run_id = found["runs"][-1]
        run = await asyncio.to_thread(chat_swarms.finished_run, manager, run_id)
        docs = await swarm_api.documents(manager, run_id, whole=True)
        return await asyncio.to_thread(chat_swarms.view, {"run_id": run_id, "title": found["title"], "started_at": found["created_at"], "exam": rid}, run, docs[-1:])

    @router.post("/eval-runs/{rid}/use")
    def use_setup(rid: str, body: EvalUse, request: Request):
        """같은 하네스면 그 에이전트의 모델과 강도를 바꾸고(`change`), 다른 하네스면 같은 지시로 새 에이전트를 만든다(`copy`) - `{id, used}`. 두 번 눌러도 한 번만 한다."""
        require_human(request)
        need()
        found = record(rid)
        with _refusals():
            if _apply.brings_tools(found, body.setup):
                require_session(request)
        return use(rid, body.setup)

    return router

"""스웜의 HTTP 길(D765) — 즉석 스웜의 일꾼 목록과 추천, 스웜의 지도, 조각 하나의 전문, 도는 스웜의 조작, 계정마다의 천장(D850), 그리고 노드 카드.

스웜을 시작하는 길은 따로 없다: 저장한 스웜 팀도 즉석 스웜(`RunRequest.swarm`)도 `POST /api/runs` 다 — 검증 · 비용 문 · 작업 공간 예약이 한 벌이다. 여기는 읽기와 조작뿐이다.

도는 스웜은 이 서버의 엔진에게 묻고(파일보다 몇 초 앞선다) 끝난 것과 다른 프로세스(CLI)가 돌리는 것은 장부 파일을 읽는다. 엔진과 러너는 이벤트 루프의 것이라 그것을 읽고 조작하는
처리기는 모두 `async def` 이고, 파일은 스레드에서 읽는다. 조각이 수천일 수 있어 엔진에게는 볼 조각만 묻고, 지도는 화면이 앞서 받은 뒤로 바뀐 조각만 보낸다(D851).
응답에 작업 폴더의 경로는 없다(`swarm_view` · `node_card`).

나누고 배분하고 합치는 엔진과 일꾼을 고르는 셈은 공개판에 없다(D807). 그 판에서 목록과 추천은 404 이고 지도는 빈 목록이다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable, Container, Iterable, Literal, Optional, Union

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, StrictInt

from backend import node_card, node_chat, optional_modules, storage, swarm, swarm_view
from backend.api_auth import require_human
from backend.executor.adapters import build_adapter
from backend.run_manager import RunManager, _run_is_done, run_dir_of

NOT_HERE = "This swarm runs inside a terminal, so it can only be stopped there (Ctrl+C)"
_launch = optional_modules.lazy("backend.swarm_launch")
_engine = optional_modules.lazy("backend.executor.swarm_engine")
_seats = optional_modules.lazy("backend.executor.swarm_seats")


class SwarmExpert(BaseModel):
    """이번 실행에만 서는 전문 일꾼 하나(D808) — `RunRequest.swarm.experts` 의 한 줄. 길이 · 수 · 스킬이 있는지는 `swarm_launch` 가 잰다(400)."""
    model_config = ConfigDict(extra="forbid")

    name: str
    does: str = ""                                              # 하는 일 한 줄 — 코디네이터가 이것을 보고 조각을 맡긴다
    instructions: str = ""                                      # 어떻게 일하고 무엇을 확인하는가
    skills: list[str] = []                                      # 이 PC 의 스킬 이름
    agent: Optional[str] = None                                 # 실행체를 빌려줄 에이전트 — 비우면 낀 것 가운데 그 일에 맞는 것
    model: Optional[str] = None                                 # 사람이 이 전문가에게 정한 모델과 강도 — 부르는 이름 그대로
    effort: Optional[str] = None


class SwarmChoice(BaseModel):
    """사람이 이 스웜에만 정한 모델 · 강도 하나 — `RunRequest.swarm.chosen` 의 한 줄. 이름은 부르는 대로 적어도 되고(`Haiku 5.5`), 없는 이름이면 `swarm_launch` 가 거절한다(400)."""
    model_config = ConfigDict(extra="forbid")

    agent: str
    model: Optional[str] = None
    effort: Optional[str] = None
    only: Optional[Literal["pieces", "lead"]] = None            # 맡은 조각만 | 나누고 합치는 일만 — 비우면 그 에이전트가 하는 일 모두다


class SwarmSuggest(BaseModel):
    """`POST /api/swarm/suggest` 의 본문 — `task` 는 `RunRequest.query`, 나머지는 `RunRequest.swarm` 의 같은 이름 칸이다."""
    model_config = ConfigDict(extra="forbid")

    task: str = ""
    agents: list[str] = []
    coordinator: Optional[str] = None
    items: Optional[list[Union[str, dict[str, Any]]]] = None
    models: Optional[Literal["fit", "own"]] = None
    chosen: list[SwarmChoice] = []
    experts: list[SwarmExpert] = []
    tools: list[str] = []


class SwarmControl(BaseModel):
    """`POST /api/runs/{run_id}/swarm` 의 본문. `node` 는 그 run 에서 도는 스웜이 하나뿐이면 안 적어도 된다."""
    model_config = ConfigDict(extra="forbid")

    action: str                                                 # add | scale | cancel | retry | pause | resume | finish | leave_out | use
    node: Optional[str] = None
    items: Optional[list[Union[str, dict[str, Any]]]] = None    # add — 할 일의 글, 또는 `{title, task, needs, worker, …}`
    max_workers: Optional[Union[StrictInt, Literal["auto"]]] = None     # scale — 넘지 않을 수, `auto` 면 건 수를 거두고 자원이 정한다
    item: Optional[str] = None                                  # cancel · retry — 조각의 id
    account: Optional[str] = None                               # leave_out · use — 계정 차선의 id(장부의 `lanes`)


class SwarmAccount(BaseModel):
    """`PUT /api/swarm/accounts/{account_id}` 의 본문 — null 이면 정한 것을 거두고 기본으로 돌아간다."""
    model_config = ConfigDict(extra="forbid")

    at_once: Optional[StrictInt]


def need() -> None:
    if not swarm.available():
        raise HTTPException(404, swarm.ABSENT)


def engines_of(handle: Any) -> dict[str, Any]:
    """이 핸들의 run 에서 지금 도는 스웜 엔진들 `{노드: 엔진}` — 루프 스레드에서 읽는다."""
    return dict(getattr(getattr(handle, "runner", None), "_swarms", None) or {})


def _running(manager: Any, run_id: str) -> list[Any]:
    h = manager.handles.get(run_id)
    return list(engines_of(h).values()) if h is not None and not h.done.is_set() else []


async def _saved(manager: Any, run_id: str, where: Path, engines: list[Any], read: Callable[[Container[str], bool], list[Any]]) -> tuple[list[Any], bool]:
    """(`read(읽지 않을 파일, run 이 끝났는가)` 가 읽은 것, run 이 끝났는가). 도는 엔진의 파일은 읽지 않는다 — 엔진이 더 앞선 것을 안다. 그런데 읽는 사이에 run 이 끝났으면 마지막
    모습은 파일에 있으므로 `engines` 를 비우고 모두 읽는다."""
    def disk(skip: Container[str]) -> tuple[list[Any], bool]:
        done = _run_is_done(run_id, where, manager.handles)     # 끝났는지부터 본다 — 끝난 뒤에 읽은 파일은 마지막 것이다
        return read(skip, done), done
    found, done = await asyncio.to_thread(disk, {e.record_file.name for e in engines})
    if done and engines:
        engines.clear()
        found, _ = await asyncio.to_thread(disk, ())
    return found, done


async def _read(manager: Any, run_id: str, where: Path, wanted: Callable[[Any], Optional[Iterable[Any]]]) -> tuple[list[tuple[dict[str, Any], bool]], bool]:
    """(이 run 의 스웜 장부들과 그것이 지금 도는 엔진의 것인가, run 이 끝났는가). 도는 엔진의 장부에는 `wanted(엔진)` 이 고른 조각만 든다(None 이면 전부). 루프에서 부른다."""
    engines = _running(manager, run_id)
    docs, done = await _saved(manager, run_id, where, engines, lambda skip, _: swarm.read_records(where, skip=skip))
    rows = swarm_view.latest(docs, [e.document(wanted(e)) for e in engines])
    return [(swarm_view.settled(d), False) for d, _ in rows] if done else rows, done


async def _sheets(manager: Any, run_id: str, where: Path, since: int) -> tuple[list[swarm_view.Sheet], bool]:
    """(이 run 의 지도들, run 이 끝났는가). 루프에서 부른다."""
    def read(skip: Container[str], done: bool) -> list[swarm_view.Sheet]:
        return [s for path in swarm.record_files(where) if path.name not in skip and (s := swarm_view.saved_sheet(path, done=done, since=since)) is not None]
    engines = _running(manager, run_id)
    found, done = await _saved(manager, run_id, where, engines, read)
    for engine in engines:
        await engine.pages.catch_up()
    return [*found, *(engine.sheet(since) for engine in engines)], done         # 이 줄에는 기다림이 없다 — 이 뒤로 바뀌는 조각은 모두 더 큰 판이 된다


async def documents(manager: Any, run_id: Any, *, whole: bool = False) -> list[dict[str, Any]]:
    """그 run 의 스웜 장부들(도는 엔진의 것이 먼저다). 도는 엔진의 조각은 `swarm_view.brief` 가 말할 만큼만 싣고, `whole` 이면 전부 싣는다. 스웜이 없거나 모르는 run 이면 빈 목록이다. 루프에서 부른다."""
    where = run_dir_of(manager.handles, run_id) if storage.valid_run_id(run_id) else None
    if where is None:
        return []
    return [d for d, _ in (await _read(manager, run_id, where, lambda e: None if whole else e.ledger.foremost(swarm_view.BRIEF_PIECES)))[0]]


async def briefs(manager: Any, run_id: Any, *, shared: bool = True) -> list[dict[str, Any]]:
    """그 run 의 스웜들을 에이전트가 읽는 짧은 꼴로(MCP `get_task`)."""
    return [swarm_view.brief(d, shared=shared) for d in await documents(manager, run_id)]


def crew(manager: Any) -> dict[str, Any]:
    """즉석 스웜을 시작할 때 고를 에이전트들 — 누가 지금 일할 수 있고, 어느 계정에 얼마나 남았고, 안 고르면 누가 불리는가."""
    need()
    return _launch.public(_launch.survey(check=manager._factory() is build_adapter))


def suggest(manager: Any, body: SwarmSuggest) -> dict[str, Any]:
    """이 일을 지금 시작하면 누가 나누고 누가 무엇으로 도는가(`swarm_launch.build` 의 고른 것). `can_start` 는 지금의 사정에서 몇이 함께 돌지의 어림이다(모르면 null).
    시작하지도, 모델을 부르지도 않는다."""
    need()
    real = manager._factory() is build_adapter
    seen = _launch.survey(check=real)
    try:
        picked = _launch.build(body.agents, coordinator=body.coordinator, settings={"items": body.items, "tools": body.tools}, check=real, task=body.task,
                               models=body.models or _launch.FIT, chosen=[c.model_dump() for c in body.chosen], experts=[e.model_dump() for e in body.experts], seen=seen)[1]
    except _launch.Refused as exc:
        raise HTTPException(400, str(exc)) from None
    return {**picked, "can_start": _launch.room([r for r in seen["workers"] if r["id"] in picked["agents"] and r["usable"]]) if real else None}


def make_router(manager: RunManager) -> APIRouter:
    router = APIRouter()

    def live(run_id: str) -> Any:
        """이 서버가 지금 돌리는 run 의 핸들. 아니면 None."""
        h = manager.handles.get(run_id)
        return h if h is not None and h.runner is not None and not h.done.is_set() else None

    def folder(run_id: str) -> Path:
        found = run_dir_of(manager.handles, run_id)
        if found is None:
            raise HTTPException(404, "Run not found")
        return found

    @router.get("/swarm/workers")
    def swarm_workers():
        """즉석 스웜을 시작할 때 고를 에이전트들(`crew`)."""
        return crew(manager)

    @router.put("/swarm/accounts/{account_id}")
    async def set_swarm_account(account_id: str, body: SwarmAccount, request: Request):
        """계정 하나가 한꺼번에 돌리는 에이전트의 천장(D850). 요금제의 한도에 닿는 빠르기를 바꾸는 일이라 사람만 한다. 도는 스웜에도 바로 걸린다."""
        need()
        require_human(request)
        low, high = swarm.LIMITS["max_workers"]
        if body.at_once is not None and not low <= body.at_once <= high:
            raise HTTPException(400, f"One account runs from {low} to {high:,} agents at once")
        check = manager._factory() is build_adapter

        def write() -> Optional[dict[str, Any]]:
            rows = [r for r in _launch.survey(check=check)["workers"] if r["account"] == account_id]
            if not rows:
                return None
            _seats.set_ceiling(account_id, body.at_once)
            usual = min(_seats.usual_most(r["process"], r["metered"]) for r in rows)
            return {"account": account_id, "label": rows[0]["account_label"], "at_once": body.at_once or usual, "chosen": body.at_once is not None}
        got = await asyncio.to_thread(write)
        if got is None:
            raise HTTPException(404, "None of your agents uses this account")
        for h in list(manager.handles.values()):
            for engine in engines_of(h).values():
                engine.recap()
        return got

    @router.post("/swarm/suggest")
    def suggest_swarm(body: SwarmSuggest):
        """이 일을 지금 시작하면 누가 무엇으로 도는가(`suggest`)."""
        return suggest(manager, body)

    @router.get("/runs/{run_id}/swarm")
    async def run_swarms(run_id: str, node: Optional[str] = None, since: int = 0):
        """이 run 의 스웜들. 스웜이 없는 run 은 빈 목록이다. 스웜마다의 `live` 는 이 서버가 지금 돌린다(조작할 수 있다)는 뜻이고, `done` 은 run 이 끝났다는 뜻이다 —
        둘 다 아니면 터미널에서 띄운 run 이 도는 중이다. 돌리던 프로세스가 도중에 죽은 스웜은 멈춘 것으로 나간다(`swarm_view.settled`).

        답의 `rev` 를 다음 물음의 `since` 로 적으면 그 뒤로 바뀐 조각만 온다 — 그런 스웜에는 `partial` 이 참이고, 앞서 받은 조각에 `id` 로 얹는다. 처음 보는 스웜은 언제나 전부다."""
        sheets, done = await _sheets(manager, run_id, folder(run_id), since if since < swarm_view.edition() else 0)
        rows = sorted((s for s in sheets if node is None or s.node == node), key=lambda s: (s.started_at, s.node))
        top = swarm_view.encode({"run_id": run_id, "done": done, "rev": max((s.version for s in rows), default=0)})
        return Response(swarm_view.splice(top, [s.body for s in rows], "swarms"), media_type="application/json")

    @router.get("/runs/{run_id}/swarm/piece")
    async def swarm_piece(run_id: str, node: str, item: str, iteration: Optional[int] = None):
        """조각 하나의 전문 — 과제 · 조건 · 결과 글, 다시 나눈 것이면 그 부분들. 조각의 id 에는 어떤 글자든 들 수 있어 질의로 받는다."""
        where = folder(run_id)
        rows, _ = await _read(manager, run_id, where, lambda e: e.ledger.near(item))
        found = [d for d, _ in rows if d["node"] == node and (iteration is None or d.get("iteration") == iteration)]
        got = await asyncio.to_thread(swarm_view.piece, where, found[-1], item) if found else None
        if got is None:
            raise HTTPException(404, "There is no such piece in this run")
        return {"run_id": run_id, "node": node, "iteration": found[-1].get("iteration"), "piece": got}

    @router.post("/runs/{run_id}/swarm")
    async def control_swarm(run_id: str, body: SwarmControl):
        """도는 스웜의 조작 — 조각을 더하고, 일꾼 수를 바꾸고, 하나를 거두거나 다시 시키고, 계정 하나를 빼거나 다시 쓰고, 잠시 멈추고, 여기까지로 합친다."""
        h = live(run_id)
        if h is None:
            where = folder(run_id)
            if run_id not in manager.handles and not await asyncio.to_thread(_run_is_done, run_id, where, manager.handles):
                raise HTTPException(409, NOT_HERE)
            raise HTTPException(409, "This run has finished")
        engines = engines_of(h)
        if body.node is not None:
            engines = {k: e for k, e in engines.items() if k == body.node}
        if not engines:
            raise HTTPException(409, "No swarm is working in this run right now" if body.node is None else f"'{body.node}' is not a swarm that is working right now")
        if len(engines) > 1:
            raise HTTPException(409, f"Several swarms are working in this run — name one: {', '.join(sorted(engines))}")
        try:
            return next(iter(engines.values())).control(body.action, body.model_dump(exclude={"action", "node"}, exclude_none=True))
        except _engine.ControlError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.get("/runs/{run_id}/nodes/{node}/card")
    async def run_node_card(run_id: str, node: str):
        """run 의 노드 하나 — 어떤 에이전트이고 무엇을 갖췄고 안에서 어떤 하위 에이전트가 도는가(`backend/node_card.py`). 도는 run 도 읽힌다."""
        h = live(run_id)
        view = node_card.live_view(h.runner, node) if h is not None else None
        typed = h is not None and node_chat._live_pty_session(h, node) is not None
        where = folder(run_id)
        rows, done = await _read(manager, run_id, where, lambda e: e.ledger.held_by(node))

        def read() -> Optional[dict[str, Any]]:
            running = view is not None or not done
            run = view if view is not None else _beat(where) if running else storage.get_run(run_id) or {}
            return node_card.card(run_id, node, run, run_dir=where, live=running, typed=typed, swarms=[d for d, _ in rows])

        got = await asyncio.to_thread(read)
        if got is None:
            raise HTTPException(404, f"Node '{node}' is not in this run")
        return got

    return router


def _beat(run_dir: Path) -> dict[str, Any]:
    """다른 프로세스가 돌리는 run 이 지금 아는 것 — 문서는 끝날 때 한 번 쓰이므로 하트비트의 노드 상태가 전부다."""
    try:
        doc = json.loads((run_dir / "live.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    nodes = doc.get("nodes") if isinstance(doc, dict) else None
    return {"node_states": nodes if isinstance(nodes, dict) else {}}

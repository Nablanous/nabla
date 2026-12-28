"""대화에서 시작하는 스웜의 HTTP 길(D808) — 대화의 카드가 부른다. 기록과 결과 알림은 `backend/chat_swarms.py` 다.

| 라우트 | 문 |
|---|---|
| `GET /api/engine/swarms?thread=&item=` | 이 PC 주인 — 그 카드의 스웜이 어디까지 왔는가. 아직 시작하지 않았으면 그 대화의 폴더와 권한이다 |
| `POST /api/engine/swarms` | 브라우저 세션 — 카드의 Start. 에이전트가 쥔 열쇠 · 토큰으로는 시작하지 못한다 |
| `POST /api/engine/tests` | 브라우저 세션 — 시험 카드(D806)의 Start. 시험도 스웜으로 돌아 읽기 · 알림 · 이어 하기가 같다 |

시작은 `POST /api/runs` 와 같은 함수다(`Launchers.team_run` — 검증 · 비용 문 · 작업 공간 예약이 한 벌이다). 멈춤 · 이어 하기 · 지도 읽기도 run 의 라우트 그대로다. 이 길이 더하는
것은 셋이다: 그 대화의 폴더에서 일하게 하고, 카드 하나에 run 하나만 세우고, 그 run 을 대화에 묶는다. 끝난 결과를 그 대화로 보내는 일(`ReportService`)은 라우터의 수명이다.

대화의 폴더가 git 저장소면 스웜은 거기서 갈라진 제 worktree 에서 일하고 폴더와 브랜치는 그대로 둔다. git 이 아니면 작업 폴더 없이 돌고, 과제가 그 폴더의 자리를 말해 준다 — 여럿이 한
폴더에 함께 쓰면 서로의 것을 덮는다.
"""
from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from backend import chat_swarms, engine_threads, eval_runs_api, swarm_api, workspace
from backend.api_auth import require_session
from backend.chat_engine import EngineError
from backend.runs_api import RunRequest, SwarmRunSpec

GOAL_MAX = 16_000                       # 카드가 싣는 목표 전문 — 카드 도구의 상한보다 넉넉하다
_ITEM = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:%-]{0,511}")
#: 대화의 권한 모드 → 카드가 처음 고르는 권한. 매번 묻는 대화도 스웜은 물을 사람이 없으므로 파일 고치기까지만이다
_PERMISSIONS = {"full-access": "full", "auto": "full"}


class ChatSwarmStart(BaseModel):
    """`POST /api/engine/swarms` 의 본문. `swarm` 은 `RunRequest.swarm` 과 같은 칸이다."""
    model_config = ConfigDict(extra="forbid")

    thread: str
    item: str                                                   # 카드를 낸 도구 호출의 id
    goal: str
    permission: Literal["research", "edits", "full"] = "research"
    swarm: SwarmRunSpec = SwarmRunSpec()


class ChatTestStart(eval_runs_api.EvalAsk):
    """`POST /api/engine/tests` 의 본문 - 무엇을 시험하는가에 어느 카드인지를 더한 것이다."""
    thread: str
    item: str


def _key(thread: Any, item: Any) -> str:
    thread = engine_threads.engine_id(thread)
    if not isinstance(item, str) or not _ITEM.fullmatch(item):
        raise EngineError(400, "invalid_request", "item must be the id of the card's tool call")
    return chat_swarms.key_of(thread, item)


def _place(thread: str) -> dict[str, Any]:
    """그 대화가 일하는 자리 `{folder, git, note, permission, title}` — 엔진에게 묻고 git 을 부르므로 스레드에서 부른다. `note` 는 git 이 아닌 폴더를 과제에 알리는 한 줄이다."""
    row = engine_threads.peek(thread, runs=1)["thread"]
    raw = row.get("workspacePath") if isinstance(row.get("workspacePath"), str) else ""
    git = _is_git(raw)
    return {"folder": raw, "git": git, "note": "" if git else _folder_note(raw), "title": row.get("title"),
            "permission": "research" if row.get("interactionMode") == "plan" else _PERMISSIONS.get(str(row.get("runtimeMode")), "edits")}


def _is_git(raw: str) -> bool:
    try:
        return bool(raw) and workspace.validate_workspace_path(raw) is not None
    except (workspace.WorkspaceError, OSError):
        return False


def _folder_note(raw: str) -> str:
    try:
        filled = bool(raw) and any(Path(raw).iterdir())
    except OSError:
        return ""
    return (f"The files this is about are in this folder: {raw}\nRead them there by their full path, and change nothing in it: others read it at the same time. Write what you make "
            "into your own working folder and hand it over in your answer.") if filled else ""


class CardRuns:
    """카드가 시작한 것을 읽고 시작하는 한 벌. 이 컴퓨터의 카드와 본인의 다른 컴퓨터가 누르는 카드(`away_runs`, D886)가 함께 쓴다 - 자물쇠가 하나라 두 컴퓨터에서 같은 카드를 눌러도
    run 은 하나다."""

    def __init__(self, manager: Any) -> None:
        self._manager = manager
        self._starting: dict[str, asyncio.Lock] = {}
        self._unsaved: dict[str, dict[str, Any]] = {}           # 시작했는데 적지 못한 것 — 디스크가 찼어도 같은 카드가 둘을 띄우지 않는다

    async def record(self, thread: str, item: str) -> Optional[dict[str, Any]]:
        """그 카드가 시작한 것의 기록. 아직 시작하지 않았으면 None."""
        key = _key(thread, item)
        return await asyncio.to_thread(chat_swarms.read, key) or self._unsaved.get(key)

    async def _seen(self, thread: str, item: str) -> Optional[dict[str, Any]]:
        rec = await self.record(thread, item)
        if rec is None:
            return None
        run = await asyncio.to_thread(chat_swarms.finished_run, self._manager, rec["run_id"])
        docs = await swarm_api.documents(self._manager, rec["run_id"], whole=bool(rec.get("exam")))
        return await asyncio.to_thread(chat_swarms.view, rec, run, docs[-1:])

    async def look(self, thread: str, item: str) -> dict[str, Any]:
        """카드의 스웜 `{run}` — 시작하지 않았으면 `{run: null, git, permission}` 이다. 시작한 뒤에는 엔진에 묻지 않는다(카드가 몇 초마다 부른다)."""
        if (page := await self._seen(thread, item)) is not None:
            return {"run": page}
        place = await asyncio.to_thread(_place, thread)
        return {"run": None, "git": place["git"], "permission": place["permission"]}

    async def _once(self, thread: str, item: str, launch: Callable[[], Awaitable[tuple[dict[str, Any], dict[str, Any]]]]) -> dict[str, Any]:
        """카드 하나에 run 하나 — 이미 시작했으면 그것을 돌려준다. `launch` 는 시작하고 (적을 것, 시작의 답)을 낸다."""
        key = _key(thread, item)
        async with self._starting.setdefault(key, asyncio.Lock()):
            if (page := await self._seen(thread, item)) is not None:
                return {"run": page, "warnings": []}
            rec, got = await launch()
            rec, warnings = {"thread": thread, "item": item, "run_id": got["run_id"], **rec}, got["warnings"]
            try:
                await asyncio.to_thread(chat_swarms.note, **rec)
            except OSError:
                self._unsaved[key] = {"goal": "", **rec}
                warnings = [*warnings, "Nabla could not write this down, so its result will not come back to this chat by itself. Open it in Runs."]
            return {"run": await self._seen(thread, item), "warnings": warnings, **({"swarm": got["swarm"]} if "swarm" in got else {})}

    async def start_swarm(self, body: ChatSwarmStart, *, recheck: Optional[Callable[[], None]] = None) -> dict[str, Any]:
        """카드의 Start — `{run, warnings, swarm?}`. 누가 눌렀는지는 부른 라우트가 먼저 보고, 정말 시작하기 바로 앞에 다시 볼 것이 있으면 `recheck` 로 준다(`Launchers.team_run`)."""
        goal = body.goal.strip()
        if not goal or len(goal) > GOAL_MAX:
            raise HTTPException(400, f"Say what the swarm should do, in at most {GOAL_MAX:,} characters")

        async def launch() -> tuple[dict[str, Any], dict[str, Any]]:
            place = await asyncio.to_thread(_place, body.thread)
            title = chat_swarms.title_of(body.swarm.title, goal)
            spec = body.swarm.model_copy(update={"title": title})
            # 조사는 대개 웹에서 한다 - 이 모드만 Nabla 가 네트워크를 막아 두므로(D402) 연다. 나머지는 여느 실행과 같다
            req = RunRequest(query="\n\n".join(p for p in (goal, place["note"]) if p), swarm=spec, permission=body.permission,
                             network=True if body.permission == "research" else None, workspace=place["folder"] if place["git"] else None, workspace_branch=False)
            got = await self._manager.launchers.team_run(req, origin=chat_swarms.origin(body.thread, body.item), about=goal, **({"recheck": recheck} if recheck else {}))
            return {"title": title, "goal": goal, "experts": [e.name for e in body.swarm.experts]}, got
        return await self._once(body.thread, body.item, launch)

    async def start_test(self, body: ChatTestStart, *, recheck: Optional[Callable[[], None]] = None) -> dict[str, Any]:
        """시험 카드의 Start — `{run, warnings}`. 답은 저마다 빈 폴더에서 하므로 그 대화의 폴더는 쓰지 않는다."""
        async def launch() -> tuple[dict[str, Any], dict[str, Any]]:
            got = await eval_runs_api.begin(self._manager, body, origin=chat_swarms.origin(body.thread, body.item), recheck=recheck)
            return {"title": got["title"], "exam": got["id"]}, got
        return await self._once(body.thread, body.item, launch)


def runs_of(manager: Any) -> CardRuns:
    """이 앱의 `CardRuns` 하나 - 라우터가 둘이어도 같은 것이다."""
    found = getattr(manager, "card_runs", None)
    if found is None:
        found = manager.card_runs = CardRuns(manager)
    return found


def make_router(manager: Any) -> APIRouter:
    @asynccontextmanager
    async def reporting(_app: Any) -> AsyncIterator[None]:
        """앱이 다 켜진 뒤에 결과 알림을 켜고, 앱이 정리를 시작하기 전에 끈다. 앱이 닫혀 알리지 못한 것은 기록에서 잇고, 기록이 없으면 엔진에 묻지 않는다."""
        reports = chat_swarms.ReportService(manager)
        await reports.start()
        try:
            yield
        finally:
            await reports.close()

    router = APIRouter(lifespan=reporting)
    runs = runs_of(manager)

    async def answered(asked: Awaitable[dict[str, Any]]) -> Any:
        try:
            return await asked
        except EngineError as exc:
            return JSONResponse(exc.body(), status_code=exc.status)

    @router.get("/engine/swarms")
    async def chat_swarm(thread: str, item: str):
        """카드의 스웜이 어디까지 왔는가(`CardRuns.look`)."""
        return await answered(runs.look(thread, item))

    @router.post("/engine/swarms")
    async def start_chat_swarm(body: ChatSwarmStart, request: Request):
        """카드의 Start — `{run, warnings, swarm?}`. 같은 카드로 이미 시작했으면 새로 시작하지 않고 그 run 을 돌려준다."""
        require_session(request)
        return await answered(runs.start_swarm(body))

    @router.post("/engine/tests")
    async def start_chat_test(body: ChatTestStart, request: Request):
        """시험 카드의 Start — `{run, warnings}`."""
        require_session(request)
        return await answered(runs.start_test(body))

    return router

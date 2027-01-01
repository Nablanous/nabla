"""위임 Task · 연결 라우트 — `/api/tasks*` · `/api/connections*`(hub02-task-core), 그리고 보드 줄의 담당 인계 `/api/task-board/{ref}/assignee`(D609).

판정은 `backend/tasks.py` 한 곳이고, 이 파일은 HTTP 와 서버의 run 배관을 잇는다. run 을 띄우는 것은 `runs_api` 의 라우트 몸
그대로다(`RunManager.launchers` — `/api/runs`(팀, 그리고 에이전트 하나는 `agent` 칸의 노드 하나 run - D651 3단계) · `/api/runs/{id}/stop`). 새 실행 경로는 없다.
엔진 스레드에서 도는 Task(D651 3단계)는 `backend/task_threads.py` 가 엔진에 보내고, 그 상태는 감시자의 표(`app.state.engine_watch`)로 읽는다(`ServerRuns.engine_view`).

승인 · 연결 범위 수정은 공용 승인 정책을 따른다. Off는 토큰·세션, 켜면 브라우저 세션만 되고 거절은 토큰으로도 된다. MCP 다리(`nabla mcp`)에는 승인 도구가 없다.
**예외 하나 - personal 연결의 실행 요청(`source.kind: run_request`, D472)은 승인 정책이 Off 여도 브라우저 세션만 승인한다.** 전역 토큰 · tailnet 신원은
`needs: "session"` 403 이다 - 개인 에이전트는 로컬 명령으로 토큰 파일을 읽을 수 있어, 토큰이 사람으로 쳐지면 에이전트가 자기 요청을 스스로 승인한다. 거절 · 철회는 토큰도 된다.
연결 id 자체는 인증 경계가 아니다. 본문은 어떤 JSON 이든 받아(`Body(...)` 의 `Any`) `tasks` 가 손으로
검증한다 — 객체가 아니어도 400 이고, pydantic 의 422 가 긴 입력을 그대로 되비추지 않는다(오류 문장은 영어이고 요청의 값 · 경로를
싣지 않는다). 조회 · 정지는 선택 `connection` 쿼리로 그 연결의 Task 에만 닿는다 — MCP 다리가 늘 보낸다.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Awaitable, Callable, Optional

from fastapi import Depends, APIRouter, Body, HTTPException, Request

from backend.api_auth import HumanRequired, require_human, require_session

from backend import pa_confirmation, storage, tasks, team_compat
from backend.run_manager import RunRefused

# run 시작이 거절된 까닭 문장의 상한 — 실행 배관의 400 · 409 · 429 문장을 그대로 싣되 끝없이 길게 두지 않는다
_DETAIL_CHARS = 500


def _detail(exc: HTTPException) -> str:
    text = exc.detail if isinstance(exc.detail, str) else "The run could not start"
    return text[:_DETAIL_CHARS]


def _refused_status(exc: RunRefused) -> int:
    """시작 문의 거절을 Task 의 시작 거절로 - 비용 승인 대기(202)는 시작이 아니라 거절이므로 충돌(409)로 옮긴다."""
    return exc.status if exc.status >= 400 else 409


def _refused_detail(exc: RunRefused) -> str:
    return str(exc)[:_DETAIL_CHARS] or "The run could not start"


class ServerRuns:
    """`tasks.RunPort` 의 서버 구현 — 같은 프로세스의 `RunManager` 로 run 을 띄우고 읽는다."""

    def __init__(self, manager: Any):
        self.manager = manager

    def _launchers(self):
        launchers = getattr(self.manager, "launchers", None)
        if launchers is None:
            raise tasks.StartRefused(503, "Nabla's run service is not ready")
        return launchers

    async def start_agent(self, *, agent_id: str, query: str, workspace: Optional[str], permission: str,
                          resume_token: Optional[str], origin: dict[str, Any],
                          execution: Optional[dict[str, Any]] = None) -> str:
        """엔진이 돌리지 않는 에이전트 Task 의 시작(D651 3단계 - 설계 §5.3 의 갈래 `nabla`) - `POST /api/runs` 의 `agent` 칸, 노드 하나 run 이다(채팅 턴이 아니다). 실행 설정은
        비용 문이 계획을 짜는 규칙과 같은 한 곳(`task_cost.agent_request_kwargs`)에서 노드 칸으로 싣는다. run 기록의 출처는 지금까지의 Task run 과 같은 `chat` 이다 -
        재개 · 알림 · 사용량이 그 run 을 같은 위임 Task 의 것으로 읽는다(범위는 `origin.task_id` 가 정한다)."""
        from backend.runs_api import AgentRunSpec, RunRequest

        from backend import task_cost

        req_kw: dict[str, Any] = task_cost.agent_request_kwargs(agent_id, execution)     # 비용 문이 계획을 짜는 규칙과 같은 한 곳이다
        req = RunRequest(query=query, workspace=workspace, permission=permission, source="chat",
                         agent=AgentRunSpec(id=agent_id, resume_token=resume_token, **req_kw))
        try:
            out = await self._launchers().team_run(req, origin=origin)
        except HTTPException as exc:
            raise tasks.StartRefused(exc.status_code, _detail(exc)) from None
        except RunRefused as exc:
            raise tasks.StartRefused(_refused_status(exc), _refused_detail(exc)) from None
        return str(out["run_id"])

    async def start_team(self, *, team_id: str, query: str, workspace: Optional[str], permission: str,
                         origin: dict[str, Any], max_permission: str, expected_version: Optional[str] = None, sealed: Any = None) -> str:
        from backend.runs_api import RunRequest

        req = RunRequest(query=query, structure_id=team_id, workspace=workspace, permission=permission)
        # 실행 요청(D472)만 승인한 팀의 판을 준다 - 값이 있을 때만 넘긴다(다른 Task 의 시작은 호출이 한 글자도 다르지 않다)
        guard = {"expected_version": expected_version} if expected_version is not None else {}
        if sealed is not None:
            guard["sealed"] = sealed
        try:
            out = await self._launchers().team_run(req, origin=origin, max_permission=max_permission, **guard)
        except HTTPException as exc:
            raise tasks.StartRefused(exc.status_code, _detail(exc)) from None
        except RunRefused as exc:
            raise tasks.StartRefused(_refused_status(exc), _refused_detail(exc)) from None
        return str(out["run_id"])

    async def resume(self, *, run_id: str, origin: dict[str, Any]) -> str:
        """위임 Task 의 재시도(TB5, D627) - 그 Task 의 마지막 run 을 체크포인트에서 잇는다(D19 의 재개와 같은 몸, 끝난 노드는 건너뛴다). `origin` 을 이어
        새 run 이 같은 Task 의 기록에 남고 비용 문이 그 Task 의 범위로 잰다. 거절은 Task 의 시작 거절이다."""
        launchers = self._launchers()
        if getattr(launchers, "resume", None) is None:
            raise tasks.StartRefused(503, "Nabla's run service is not ready")
        try:
            out = await launchers.resume(run_id, origin=origin)
        except HTTPException as exc:
            raise tasks.StartRefused(exc.status_code, _detail(exc)) from None
        except RunRefused as exc:
            raise tasks.StartRefused(_refused_status(exc), _refused_detail(exc)) from None
        return str(out["run_id"])

    def stop(self, run_id: str) -> bool:
        try:
            out = self._launchers().stop(run_id)
        except (HTTPException, tasks.StartRefused):
            return False                               # 모르는 run(이미 끝나 핸들이 빠졌거나 서버가 재시작했다)
        return not out.get("already_done")

    def view(self, run_id: str) -> Optional[dict[str, Any]]:
        """`GET /api/runs/{id}` 와 같은 순서 — 메모리 핸들(도는 중) → run.json → 끝난 핸들의 결과. 스레드에서 불러도 된다."""
        h = self.manager.handles.get(run_id)
        if h is not None and not h.done.is_set():
            states = getattr(h.runner, "node_states", None) or {}
            waiting = any(isinstance(st, dict) and st.get("state") == "waiting" for st in list(states.values()))
            return {"live": True, "waiting": waiting}
        doc = storage.get_run(run_id) if storage.valid_run_id(run_id) else None
        if doc is None and h is not None:
            doc = h.result
        return doc if isinstance(doc, dict) else None

    def engine_view(self, entry: dict[str, Any]) -> Optional[dict[str, Any]]:
        """엔진 스레드에서 도는 Task 의 run 줄(D651 3단계) - 감시자(`app.state.engine_watch`)가 그 run 을 이미 읽었으면 그 표로, 아니면 엔진에 바로 묻는다
        (`task_threads.seen`). 스레드에서 불러도 된다(감시자의 표는 잠금으로 읽는다)."""
        from backend import task_threads

        state = getattr(getattr(self.manager, "app", None), "state", None)
        return task_threads.seen(entry, watch=getattr(state, "engine_watch", None))


def _http(exc: tasks.TaskError) -> Exception:
    """TaskError → HTTP. 비용 문의 거절(`CostError`)은 사유(`code`)와 카드의 칸을 싣는 응답이라 그대로 올리고(서버의 예외 처리기가 옮긴다), 나머지는 문장 하나다."""
    return exc if isinstance(exc, tasks.CostError) else HTTPException(exc.status, str(exc))


#: 보드 쓰기의 CAS(D609) - 승인 · 거절 · 후속 본문의 선택 칸 `base_revision`(그 사람이 본 보드 줄의 `revision`, 16진 16자). 없으면 오늘과 같다.
#: 멈춤은 받지 않는다 - 도는 일의 줄은 단계 · 진행으로 계속 바뀌어 CAS 를 걸면 멈춤이 거절되고, 멈춤은 멱등이며 안전 쪽이다(D609 의 가정)
BASE_REVISION = "base_revision"
_REVISION = re.compile(r"^[0-9a-f]{16}$")
STALE = "This task changed since you opened it. Reload it and try again."


class StaleRevision(Exception):
    """보드 줄이 사람이 본 판과 달라졌다 - 409 와 지금 `revision` 으로 답한다(줄이 없어졌으면 null)."""

    def __init__(self, current: Optional[str]):
        super().__init__(STALE)
        self.current = current


def split_revision(body: Any) -> tuple[Any, Optional[str]]:
    """본문에서 `base_revision` 을 떼어 낸다 - (나머지 본문, 기준 revision 또는 None). 꼴이 틀리면 400(값을 되비추지 않는다)."""
    if not isinstance(body, dict) or BASE_REVISION not in body:
        return body, None
    base = body[BASE_REVISION]
    if not isinstance(base, str) or not _REVISION.fullmatch(base):
        raise HTTPException(400, "base_revision must be the revision you read from the task board")
    return {key: value for key, value in body.items() if key != BASE_REVISION}, base


def revision_check(board: Any, task_id: str, base: Optional[str]) -> Optional[Callable[[], Awaitable[None]]]:
    """기준이 있으면 그 Task 의 잠금 안에서 부를 검사 - 주인 판의 지금 줄(`task_board.Board.revision`)과 다르면 `StaleRevision`."""
    if base is None:
        return None

    async def check() -> None:
        current = await board.revision(task_id)
        if current != base:
            raise StaleRevision(current)

    return check


class CasLock:
    """CAS 쓰기(기준을 실은 승인 · 거절 · 후속)의 차례 - 이벤트 루프마다 잠금 하나. 기준은 보드 줄(사슬 전체)인데 Task 잠금은 Task 하나라, 같은 줄의 다른 Task
    (부모와 후속)에 온 두 쓰기가 같은 판을 보고 둘 다 지날 수 있었다(Codex D609 1차 2). 이 잠금은 늘 Task 잠금보다 **먼저** 잡는다(라우트에서) - Task 잠금을 쥔 채
    이것을 기다리는 길은 없다. 사람의 누름이라 드물어 앱 하나에 하나로 둔다."""

    def __init__(self) -> None:
        import weakref

        self._locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()

    def get(self) -> asyncio.Lock:
        return self._locks.setdefault(asyncio.get_running_loop(), asyncio.Lock())


async def with_revision(cas: CasLock, check: Optional[Callable[[], Awaitable[None]]], write: Callable[..., Awaitable[Any]]) -> Any:
    """기준이 없으면 오늘처럼 쓰고, 있으면 CAS 잠금 안에서 검사와 쓰기를 한 번에 한다."""
    if check is None:
        return await write(None)
    async with cas.get():
        return await write(check)


async def settled_detail(build: Callable[[], Awaitable[Any]], revision: Callable[[], Awaitable[Optional[str]]],
                         tries: int = 3) -> tuple[Any, Optional[str]]:
    """상세 본문과 그 revision 을 한 판으로 - 만들기 앞뒤로 쓰기 없는 읽기의 revision 을 재어 같을 때만 그 값을 돌려준다(D609 A안). 그 사이의 어떤 바뀜도
    둘을 가르고, 첫 회의 만들기가 스스로 저장한 다시 적기(만료 · run 따라 적기)는 다음 회에 가라앉는다. `tries` 번 안에 가라앉지 않으면 (마지막 본문, None)."""
    out: Any = None
    for _ in range(tries):
        before = await revision()
        out = await build()
        after = await revision()
        if before is not None and before == after:
            return out, after
    return out, None


def stale_response(exc: StaleRevision) -> Any:
    from fastapi.responses import JSONResponse

    return JSONResponse({"detail": STALE, "revision": exc.current}, status_code=409)


def stale_manager_response(exc: tasks.StaleManagerRevision) -> Any:
    from fastapi.responses import JSONResponse

    return JSONResponse({"detail": tasks.MANAGER_STALE, "manager_revision": exc.current}, status_code=409)


def gated(out: Any) -> Any:
    """비용 승인을 기다리는 새 Task 의 응답 - 202 `{status: "needs_cost_approval", task_id, approval_id, estimate, pairs, daily, task}`. 그 밖은 Task 그대로(200)."""
    from fastapi.responses import JSONResponse

    from backend import task_cost

    if task_cost.pending(out):
        return JSONResponse(team_compat.task_response(task_cost.response(out)), status_code=202)
    return team_compat.task_response(out)


def handed_off(out: dict[str, Any]) -> Any:
    """담당 인계의 응답 - `{task: 새 자식, from: 원 Task(기다리던 중이었으면 철회된 판)}`. 새 자식이 비용 승인을 기다리면 `gated` 처럼 202 이고 본문은
    비용 카드의 칸 + 같은 둘이다."""
    from fastapi.responses import JSONResponse

    from backend import task_cost

    before = team_compat.task_response(out["from"])
    if task_cost.pending(out["task"]):
        return JSONResponse({**team_compat.task_response(task_cost.response(out["task"])), "from": before}, status_code=202)
    return {"task": team_compat.task_response(out["task"]), "from": before}


def _with_board(doc: Any, manager: Any, view: Any = None, engine: Any = None, *, connection_scoped: bool = False) -> Any:
    """Task 응답에 Tasks 보드의 계약 칸(`board`, D597)을 얹는다 - 목록이면 줄마다. 연결 범위의 읽기(MCP `get_task` · `list_tasks`)가 보드와 같은 판정
    (묶음 · 결말 · 막힘 · 지금 단계)을 본다 - 후속 사슬의 Task 는 모두 그 줄의 칸이다. 범위 · 다른 일은 싣지 않는다(`task_board.task_contracts`).
    `engine` 은 엔진 스레드에서 도는 Task(D651 3단계)의 run 줄을 읽는 쪽이다(`ServerRuns.engine_view`)."""
    from backend import task_board

    rows = doc.get("tasks") if isinstance(doc, dict) and isinstance(doc.get("tasks"), list) else [doc]
    rows = [row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)]
    ended = task_board.ended_views() if len(rows) > 1 else None
    contracts = task_board.task_contracts(rows, manager, view=view, engine=engine, ended=ended) if rows else {}
    for row in rows:
        row["board"] = contracts[row["id"]]
        if connection_scoped:
            row["board"].pop("manager_revision", None)  # 관리 책임 변경 CAS 는 호스트 주인 전용이다
    return doc


async def _with_swarms(doc: Any, manager: Any) -> Any:
    """Task 하나의 응답에 마지막 run 의 스웜 진척(`swarms`, D765)을 얹는다 - 스웜이 없는 run 이면 칸이 없다. 사람이 결과 공유를 끈 실행 요청은 셈만 싣는다."""
    from backend import swarm_api

    runs = doc.get("runs") if isinstance(doc, dict) else None
    last = runs[-1] if isinstance(runs, list) and runs and isinstance(runs[-1], dict) else {}
    found = await swarm_api.briefs(manager, last.get("run_id"), shared=doc.get("share_result", True) is True) if last else []
    return {**doc, "swarms": found} if found else doc


def make_router(manager: Any) -> APIRouter:
    """Task · 연결 라우트. `manager` 는 앱 하나의 실행 관리자다(`app.state.manager`) — `runs_api.make_router` 가 먼저 그
    `launchers` 를 채운다(main 의 include 순서)."""
    router = APIRouter()
    service = tasks.TaskService(ServerRuns(manager))
    from backend import task_board

    board = task_board.Board(service, manager)       # CAS 가 재는 보드 - 보드 라우트와 같은 서비스(같은 Task 잠금 · 같은 run 읽기)
    cas = CasLock()
    # 보고에서의 위임(`inbox_api`)이 같은 서비스를 쓴다 — Task 별 잠금이 서비스 하나에 있어서, 둘이면 같은 Task 의 승인 둘이 run 둘을
    # 띄울 수 있다
    manager.task_service = service

    @router.get("/tasks")
    async def list_tasks(status: Optional[str] = None, connection: Optional[str] = None, source: Optional[str] = None,
                         limit: int = tasks.TASK_LIST_DEFAULT, manager: Optional[str] = None, executor: Optional[str] = None) -> Any:
        """최근 순 Task 목록 — `status` 는 쉼표로 여럿, `connection` 과 출처(`source`: chat · report · run_request)로 거른다. 도는 Task 는 run 을 따라 다시 적는다.
        줄마다 보드와 같은 계약 칸(`board`)이 서고, 관리 책임 · 실행 주체 거름은 쪽을 자르기 전에 적용한다."""
        connection_scoped = connection is not None
        select = None
        if manager or executor:
            try:
                filters = task_board.parse_query(manager=manager, executor=executor)
            except task_board.BoardError as exc:
                raise HTTPException(exc.status, str(exc)) from None

            def select(rows):
                _with_board({"tasks": rows}, board.manager, service.port.view, service.engine_view,
                            connection_scoped=connection_scoped)
                return [row for row in rows if task_board.matches_assignment(
                    row["board"], manager=filters["manager"], executor=filters["executor"])]

        try:
            out = team_compat.task_response(await service.list(status=status, connection=connection, source=source,
                                                               limit=limit, select=select))
        except tasks.TaskError as exc:
            raise _http(exc) from None
        if select is not None:
            return out
        return await asyncio.to_thread(_with_board, out, board.manager, service.port.view, service.engine_view,
                                       connection_scoped=connection_scoped)

    @router.post("/tasks")
    async def create_task(body: Any = Body(...)):
        """위임 한 건 — 연결 + `request_id` 가 멱등 키다. 범위 검사 뒤 사람의 시작 승인을 기다리는 Task 로 쓰고 Inbox·감사에 기록한다(D551)."""
        try:
            return gated(await service.create(body))
        except pa_confirmation.ConfirmationRequired as exc:
            return exc.response
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.get("/tasks/{task_id}")
    async def get_task(task_id: str, connection: Optional[str] = None):
        """Task 하나(마지막 run 을 따라 다시 적는다). `connection` 을 주면 그 연결의 Task 만 — 아니면 404(MCP 다리가 늘 보낸다).
        권한 집행 표시(`permission_enforced` 또는 `unenforced_nodes` · `permission_note`)와 보드와 같은 계약 칸(`board`), 스웜으로 도는 일이면 그 진척(`swarms`)을 얹는다."""
        async def build() -> Any:
            try:
                doc = team_compat.task_response(await service.detail(task_id, connection=connection))
            except tasks.TaskError as exc:
                raise _http(exc) from None
            doc = await asyncio.to_thread(_with_board, doc, manager, service.port.view, service.engine_view,
                                          connection_scoped=connection is not None)
            return await _with_swarms(doc, manager)

        if connection is not None:
            return await build()
        # 사람 화면의 상세에만 보드 줄의 revision(D609 A안) - Inbox 카드가 결정에 쓰는 데이터이고 승인 · 거절의 `base_revision` 으로 돌려보낸다. 목록에는 싣지
        # 않는다(공용 주기 3초마다 읽혀 줄 만들기가 비싸다 - 측정은 D609). 본문과 revision 이 한 판이어야 한다(Codex D609 A 1차 1) - 만들기 앞뒤로 쓰기 없는
        # 읽기(`Board.revision`)를 재어 같을 때만 싣는다. 그 사이의 어떤 바뀜도 둘을 가르고, 첫 회의 만들기가 스스로 저장한 다시 적기(만료 · run 따라 적기)는
        # 다음 회에 가라앉는다. 세 번 안에 가라앉지 않으면 `null` 이다 - 카드는 그 값으로 결정하지 않고 다시 읽는다.
        # `board.manager_revision` 은 `task_board.task_contracts` 가 같은 root 스냅샷에서 이미 얹으므로 별도 2차 읽기를 하지 않는다.
        out, settled = await settled_detail(build, lambda: board.revision(task_id))
        if isinstance(out, dict) and isinstance(out.get("board"), dict):
            out["board"]["revision"] = settled
        return out

    @router.post("/tasks/{task_id}/approve")
    async def approve_task(task_id: str, body: Any = Body(None), proof: dict = Depends(require_human)):
        """사람의 승인 — 그때의 지문과 연결의 지금 범위를 다시 잰 뒤 run 을 띄운다. 시작이 거절되면 그 상태 코드 그대로다.

        personal 연결의 실행 요청과 그 연결의 에이전트가 직접 쓴 초안 팀을 맡는 Task(D472)는 승인 정책과 상관없이 브라우저 세션만이다 - 토큰 · tailnet 신원이면 정책이
        Off 여도 `needs: "session"` 403 이다(`tasks.session_required`). 본문은 `comment` 와, 실행 요청에 한해 `share_result`(끝난 run 의 결과 요약을 그 요청의 에이전트에게
        돌려줄지, 기본 켬)다."""
        body, base = split_revision(body)
        if proof.get("by") != "session":
            task = await asyncio.to_thread(tasks.read_task, task_id)
            if task is not None:
                conn = await asyncio.to_thread(tasks.get_connection, task.get("connection"))
                only_session = await asyncio.to_thread(tasks.session_required, conn, task)
                if only_session:
                    raise HumanRequired(403, "session", only_session)
        try:
            return team_compat.task_response(await with_revision(cas, revision_check(board, task_id, base),
                                                                  lambda check: service.approve(task_id, body, proof=proof, check=check)))
        except StaleRevision as exc:
            return stale_response(exc)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/tasks/{task_id}/reject")
    async def reject_task(task_id: str, body: Any = Body(None)):
        body, base = split_revision(body)
        try:
            return team_compat.task_response(await with_revision(cas, revision_check(board, task_id, base),
                                                                  lambda check: service.reject(task_id, body, check=check)))
        except StaleRevision as exc:
            return stale_response(exc)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/tasks/{task_id}/follow-up")
    async def follow_up_task(task_id: str, body: Any = Body(...)):
        """끝난 Task 에 이어서 — 같은 맡을 쪽 · 폴더 · 권한의 자식 Task 를 검사 뒤 사람의 시작 승인을 기다리게 쓴다(D551)."""
        body, base = split_revision(body)
        try:
            return gated(await with_revision(cas, revision_check(board, task_id, base),
                                             lambda check: service.follow_up(task_id, body, check=check)))
        except pa_confirmation.ConfirmationRequired as exc:
            return exc.response
        except StaleRevision as exc:
            return stale_response(exc)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/task-board/{ref}/assignee")
    async def hand_off_task(ref: str, request: Request, body: Any = Body(...)):
        """담당 인계(D609) — 보드의 일(`ref` - 위임 Task 의 줄, 또는 그 사슬의 Task id)을 다른 에이전트에게 넘긴다. 원 Task 는 그 사슬의 지금 Task 다
        (`task_board.Board.current_task`). 그 일을 실은 새 자식 Task 가 PC 주인의 시작 승인을 기다리고 기다리던 원 Task 는 철회된다(`tasks.TaskService.hand_off`).
        본문은 `assignee`(`{kind: "agent", id}`)와 선택 `base_revision`(본 줄의 revision - 후속과 같은 CAS)이다. 능력 표의 `HOST` 라 계정 세션(동료)은 닿지 않는다 -
        동료의 인계 요청은 t2024 결정 (a) 의 요청 조각에서 든다."""
        body, base = split_revision(body)
        auth = getattr(request.state, "nabla_auth", None)

        async def write(check: Optional[Callable[[], Awaitable[None]]]) -> Any:
            task_id = await board.current_task(ref)
            if task_id is None:
                raise tasks.NotFound("Task not found")
            return await service.hand_off(task_id, body, check=check, auth=auth)

        try:
            return handed_off(await with_revision(cas, revision_check(board, ref, base), write))
        except StaleRevision as exc:
            return stale_response(exc)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/task-board/{ref}/manager")
    async def set_task_manager(ref: str, request: Request, body: Any = Body(...), proof: dict = Depends(require_human)):
        """관리 책임 지정 · 변경 · 해제 — root Task 의 `manager` 와 `assignment_history` 를 관리 책임 전용 CAS(`base_manager_revision`, 필수)로 갱신한다.
        실행 진행률 변화로 관리 책임 CAS 가 깨지지 않으며, 실행 중인 Task 사슬의 즉시 변경은 409 로 거절하고 기존 실행을 중단하지 않는다.
        능력 표의 `HOST` 이고 사람 확인 문(`require_human`)을 지난다."""
        if not isinstance(ref, str) or not ref.startswith("task_") or tasks.task_path(ref) is None:
            raise HTTPException(404, "Task not found")
        auth = getattr(request.state, "nabla_auth", None)
        try:
            out = await service.set_manager(ref, body, proof=proof, auth=auth)
        except tasks.StaleManagerRevision as exc:
            return stale_manager_response(exc)
        except tasks.TaskError as exc:
            raise _http(exc) from None
        return {**out, "task": team_compat.task_response(out["task"])}

    @router.post("/task-board/{ref}/retry")
    async def retry_task(ref: str, body: Any = Body(None), proof: dict = Depends(require_human)):
        """위임 Task 의 재시도(TB5, D627) — 보드의 일(`ref` - 위임 Task 의 줄, 또는 그 사슬의 Task id)의 지금 Task(`Board.current_task`)가 실패 · 멈춤으로
        끝났으면 마지막 run 을 체크포인트에서 이은 새 run 을 같은 Task 의 기록 끝에 `retry` 로 붙인다(`tasks.TaskService.retry`). 브라우저 세션만이다 - 승인 정책이
        Off 여도 토큰 · tailnet 신원은 `needs: "session"` 403 이다. 본문은 선택 `base_revision`(본 줄의 revision - 후속과 같은 CAS)뿐이다. 능력 표의 `HOST` 라
        계정 세션(동료)은 닿지 않는다."""
        body, base = split_revision(body)
        if body not in (None, {}):
            raise HTTPException(400, "A retry holds only base_revision")
        if proof.get("by") != "session":
            raise HumanRequired(403, "session", tasks.RETRY_SESSION_ONLY)

        async def write(check: Optional[Callable[[], Awaitable[None]]]) -> Any:
            task_id = await board.current_task(ref)
            if task_id is None:
                raise tasks.NotFound("Task not found")
            return await service.retry(task_id, proof=proof, check=check)

        try:
            return team_compat.task_response(await with_revision(cas, revision_check(board, ref, base), write))
        except StaleRevision as exc:
            return stale_response(exc)
        except tasks.SessionOnly as exc:
            raise HumanRequired(403, "session", str(exc)) from None
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/tasks/{task_id}/stop")
    async def stop_task(task_id: str, connection: Optional[str] = None):
        """승인 전이면 철회, 도는 중이면 run 정지(루프 스레드에서 — `runs_api` 의 정지와 같은 몸). `connection` 은 `get_task` 와 같다."""
        try:
            return team_compat.task_response(await service.stop(task_id, connection=connection))
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.get("/connections")
    async def list_connections():
        # `remote_mcp` — 클라우드 개인 에이전트가 붙을 공개 MCP 주소(사람이 설정한 것만, 없으면 configured: false). Settings › Connections 가 읽는다
        # `limits` — 이 PC 의 것 가운데 일부만 쓰는 개인 에이전트의 연결마다 얼마나인가(D813, `connection_reach.limits`)
        # `contacts` — 연결별 마지막으로 Nabla 를 부른 시각(`connection_contact.last_contacts`). 연결 문서를 바꾸지 않아 `PUT /api/connections/{id}` 왕복이 그대로다
        from backend import connection_contact, connection_reach, read_scope, settings_connect

        @read_scope.scoped
        def rows() -> dict[str, Any]:
            found = tasks.list_connections()
            narrow = {row["id"]: connection_reach.limits(row) for row in found if not row.get("revoked_at")}
            ids = [row["id"] for row in found if isinstance(row.get("id"), str)]
            contacts = connection_contact.last_contacts(ids)
            checks = connection_contact.check_stats(ids)
            return {
                "connections": [team_compat.connection_response(row) for row in found],
                "limits": {key: value for key, value in narrow.items() if value},
                "contacts": contacts,
                "checks": checks,
            }

        return {**await asyncio.to_thread(rows), "remote_mcp": await asyncio.to_thread(settings_connect.remote_mcp)}

    @router.put("/connections/{conn_id}")
    async def put_connection(conn_id: str, body: Any = Body(...), proof: dict = Depends(require_human)):
        """연결 만들기 · 고치기 — 철회된 연결은 되살리지 않는다(409). 꺼진 `events`(MCP Events 의 구독, D499 · OQ-W29)를 켜는 저장은 브라우저 세션만 한다 —
        승인 정책이 Off 여도 토큰 · tailnet 은 403 `needs: "session"`(끄기와 다른 칸은 지금처럼 `require_human`). 판정은 여기서 먼저 읽지 않고 `tasks.put_connection` 이
        쓰기와 같은 잠금 안에서 한다 — 먼저 읽은 문서로 재면 그 사이 세션이 끈 것을 기다리던 낡은 본문이 다시 켠다."""
        try:
            saved = await asyncio.to_thread(tasks.put_connection, conn_id, body, session=proof.get("by") == "session")
            return team_compat.connection_response(saved)
        except tasks.SessionOnly as exc:
            raise HumanRequired(403, "session", str(exc)) from None
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.put("/connections/{conn_id}/pa-mode")
    async def put_connection_pa_mode(conn_id: str, body: Any = Body(...), session: str = Depends(require_session)):
        """개인 비서 분류(`personal_assistant`)와 먼저 묻기의 옛 스위치(`pa_auto_mode`, 켜면 묻지 않는다)를 브라우저 세션에서만 바꾼다(D755 · D763)."""
        _ = session
        if not isinstance(body, dict) or not body or (set(body) - {"pa_auto_mode", "personal_assistant"}):
            raise HTTPException(400, "The body holds pa_auto_mode and/or personal_assistant (true or false)")
        auto_mode = body.get("pa_auto_mode")
        personal_assistant = body.get("personal_assistant")
        if auto_mode is None and personal_assistant is None:
            raise HTTPException(400, "Give pa_auto_mode or personal_assistant (true or false)")
        if (auto_mode is not None and not isinstance(auto_mode, bool)) or (
            personal_assistant is not None and not isinstance(personal_assistant, bool)
        ):
            raise HTTPException(400, "pa_auto_mode and personal_assistant must be true or false")
        try:
            saved, _ = await asyncio.to_thread(
                tasks.set_connection_pa_mode,
                conn_id,
                auto_mode=auto_mode,
                personal_assistant=personal_assistant,
                session=True,
            )
            return team_compat.connection_response(saved)
        except tasks.SessionOnly as exc:
            raise HumanRequired(403, "session", str(exc)) from None
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.put("/connections/{conn_id}/permission-tier")
    async def put_connection_permission_tier(conn_id: str, body: Any = Body(...), session: str = Depends(require_session)):
        """이 연결이 일을 시작하기 전에 제 대화에서 묻는가(`supervised_strict` 묻는다 · `full_access` 묻지 않는다, D763)를 브라우저 세션에서만 바꾼다."""
        _ = session
        allowed = {"permission_tier", "full_access_expires_at", "full_access_hours", "full_access_scope"}
        if not isinstance(body, dict) or "permission_tier" not in body or (set(body) - allowed):
            raise HTTPException(
                400,
                "The body holds permission_tier and optional full_access_expires_at, full_access_hours, full_access_scope",
            )
        tier = body.get("permission_tier")
        exp = tasks._UNSET
        if "full_access_hours" in body:
            hours = body.get("full_access_hours")
            if hours is None or hours == 0:
                exp = None
            elif isinstance(hours, (int, float)) and not isinstance(hours, bool) and 1 <= hours <= 24 * 30:
                exp = (datetime.now(timezone.utc) + timedelta(hours=float(hours))).isoformat(timespec="seconds").replace("+00:00", "Z")
            else:
                raise HTTPException(400, "full_access_hours must be null, 0, or a number from 1 to 720")
        elif "full_access_expires_at" in body:
            exp = body.get("full_access_expires_at")
        scope = body.get("full_access_scope") if "full_access_scope" in body else tasks._UNSET
        try:
            saved, _ = await asyncio.to_thread(
                tasks.set_connection_permission_tier,
                conn_id,
                tier,
                full_access_expires_at=exp,
                full_access_scope=scope,
                session=True,
            )
            return team_compat.connection_response(saved)
        except tasks.SessionOnly as exc:
            raise HumanRequired(403, "session", str(exc)) from None
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.put("/connections/{conn_id}/identity")
    async def put_connection_identity(conn_id: str, body: Any = Body(...), proof: dict = Depends(require_human)):
        """연결(및 연결된 개인 에이전트)의 표시 이름 · 봇 아이콘(`service`) · 계정 라벨(`account_label`)을 바꾼다."""
        _ = proof
        allowed = {"name", "service", "account_label"}
        if not isinstance(body, dict) or not body or (set(body) - allowed):
            raise HTTPException(400, "The body holds name, service and/or account_label")
        service_val = body["service"] if "service" in body else tasks._UNSET
        label_val = body["account_label"] if "account_label" in body else tasks._UNSET
        name_val = body.get("name")
        if "name" in body and (not isinstance(name_val, str) or not name_val.strip()):
            raise HTTPException(400, "name must be non-empty text")
        try:
            saved, _ = await asyncio.to_thread(
                tasks.set_connection_identity,
                conn_id,
                service=service_val,
                account_label=label_val,
                session=True,
            )
            if "name" in body or "service" in body:
                from backend import reports

                def _sync_agent() -> None:
                    existing = reports.agent_for_connection(conn_id)
                    if isinstance(existing, dict):
                        updated = {
                            "name": name_val.strip() if isinstance(name_val, str) and name_val.strip() else existing.get("name") or conn_id,
                            "service": saved.get("service") if saved.get("service") in reports.SERVICES else (existing.get("service") or "other"),
                            "connection": existing.get("connection") or conn_id,
                            "duties": existing.get("duties") or [],
                        }
                        if existing.get("runtime_agent"):
                            updated["runtime_agent"] = existing["runtime_agent"]
                        if existing.get("memory_provider"):
                            updated["memory_provider"] = existing["memory_provider"]
                        reports.put_agent(existing["id"], updated, now=reports.utc_now())
                    elif saved.get("kind") == "personal" and reports.bindable(conn_id):
                        reports.put_agent(
                            conn_id,
                            {
                                "name": name_val.strip() if isinstance(name_val, str) and name_val.strip() else conn_id,
                                "service": saved.get("service") if saved.get("service") in reports.SERVICES else "other",
                                "connection": conn_id,
                                "duties": [],
                            },
                            now=reports.utc_now(),
                            create_only=True,
                        )

                await asyncio.to_thread(_sync_agent)
            return team_compat.connection_response(saved)
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.get("/connections/{conn_id}/activity")
    async def get_connection_activity(conn_id: str, limit: int = 40):
        """연결별 최근 실행 기록 — 봇 대화 턴의 에이전트 · 모델 · 강도 · 권한 단계 · 상태."""
        try:
            items = await asyncio.to_thread(tasks.connection_activity, conn_id, limit=limit)
            return {"connection": conn_id, "items": items}
        except tasks.TaskError as exc:
            raise _http(exc) from None

    @router.post("/connections/{conn_id}/revoke")
    async def revoke_connection(conn_id: str):
        try:
            return team_compat.connection_response(await asyncio.to_thread(tasks.revoke_connection, conn_id))
        except tasks.TaskError as exc:
            raise _http(exc) from None

    # Tasks 보드(D590) — 같은 `TaskService` 로 위임 Task 의 상태를 따라 적는다(서비스가 둘이면 같은 Task 의 잠금이 갈린다). 읽기만 한다
    from backend import task_board_api

    router.include_router(task_board_api.make_router(service, manager))
    return router

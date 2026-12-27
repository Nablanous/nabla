"""Tasks 보드 라우트 — `GET /api/task-board` · `GET /api/task-board/{ref}`(D590).

읽기만 한다. 판정은 `backend/task_board.py` 한 곳이고 이 파일은 HTTP 를 잇는다. 라우터는 `tasks_api.make_router` 안에서 붙는다 — 위임 Task 의 상태를 따라 적는
`TaskService` 를 그 함수가 만든 인스턴스 하나로 나눠 써야 같은 Task 의 잠금이 둘로 갈리지 않는다(`create_app` 은 그대로다).

두 라우트는 `route_capabilities` 의 `READ` 다(D601 - D590 PRD §13 Q6 의 답). PC 주인은 보드 전체를 보고, 공유 모드의 계정 세션(동료)은 그 사람이 지금 접근하는
조직의 Workspace 멤버인 조직의 일만 본다 - 판정은 서버가 인증한 신원(`request.state.nabla_auth` 의 `kind == "account"` · `user_id`)과 팀 층이 꽂는 멤버십
(`task_board.member_orgs`)뿐이고 질의의 owner · 역할 · 범위 값은 넓히지 못한다. 개인 범위 · 다른 조직의 일은 없는 일과 같고(빈 목록 · 404), 상세는 걷은 칸이다
(`task_board.member_detail`), 글 안의 호스트 경로 · 기억 id 는 가린다(`task_board.member_text`). 쓰는 길은 여기 없다 - 원본의 갱신은 그대로 `HOST` 고, 기존 Editor 의
run 멈춤 · 승인 거절(`account_run_scope.require_shared_run`, `run`)은 바꾸지 않았다.
오류 문장은 영어이고 요청의 값을 되비추지 않는다.

목록의 거름(D597 · PRD §15): `scope=all|personal|workspace` · `org=<org id>`(workspace 와만) · `phase=in_progress|done` · `status=<낱말,…>` ·
`assignee=agent:<id>|team:<id>` · `since=<ISO>`(그 시각부터 움직인 줄) · `cursor=<next_cursor>`(다음 쪽). 응답은 `schema: nabla.task_board/1` 이다.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request

from backend import task_board


def _member(request: Request) -> Optional[str]:
    """계정 세션이면 그 사람의 `usr_` id(id 가 없으면 빈 글 - 아무 조직도 아니다), 아니면 None(PC 주인의 보드 그대로)."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") != "account":
        return None
    user_id = auth.get("user_id")
    return user_id if isinstance(user_id, str) else ""


def make_router(service: Any, manager: Any) -> APIRouter:
    router = APIRouter()
    board = task_board.Board(service, manager)

    @router.get("/task-board")
    async def task_board_list(request: Request, kind: Optional[str] = None, team: Optional[str] = None, project: Optional[str] = None,
                              limit: Optional[int] = None, scope: Optional[str] = None, org: Optional[str] = None,
                              phase: Optional[str] = None, status: Optional[str] = None, assignee: Optional[str] = None,
                              manager: Optional[str] = None, executor: Optional[str] = None,
                              since: Optional[str] = None, cursor: Optional[str] = None) -> Any:
        """맡긴 일 목록 — 최근에 움직인 것부터, 범위 · 묶음 · 프로젝트 · 팀 · 종류의 수(`facets`)와 함께. 거름 · 쪽 · 변경분은 서버가 건다(CLI 와 같은 결과)."""
        try:
            return await board.list(kind=kind, team=team if team is not None else request.query_params.get("squad"), project=project, limit=limit, scope=scope, org=org, phase=phase,
                                    status=status, assignee=assignee, manager=manager, executor=executor,
                                    since=since, cursor=cursor, member=_member(request))
        except task_board.BoardError as exc:
            raise HTTPException(exc.status, str(exc)) from None

    @router.get("/task-board/{ref}")
    async def task_board_item(ref: str, request: Request):
        """일 하나의 상세 — Tasks · Team › Tasks · Inbox 가 같은 ref 로 연다(같은 상세 · 같은 최신 상태)."""
        try:
            return await board.detail(ref, member=_member(request))
        except task_board.BoardError as exc:
            raise HTTPException(exc.status, str(exc)) from None

    return router

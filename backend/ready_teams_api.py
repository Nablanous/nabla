"""준비된 팀(D812)의 라우트 - 목록 · 한 팀 · 더하기. 팀의 글과 고르기 · 저장은 `backend/ready_teams` 가 한다."""
from __future__ import annotations

import logging
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request

from backend import api_errors, chat_engines
from backend.api_auth import require_human, require_session
from backend.chat_engine import EngineError
from backend.ready_teams import add as adding
from backend.ready_teams import shelf

router = APIRouter()
_log = logging.getLogger("nabla.ready_teams")


def _answer(work: Callable[[], Any]) -> Any:
    try:
        return work()
    except (adding.ReadyTeamError, EngineError) as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except TimeoutError:
        raise HTTPException(409, "Your agents are being edited. Try again") from None
    except ValueError as exc:
        raise HTTPException(400, api_errors.safe_api_detail(exc, fallback="Could not add this team", logger=_log, context="add ready-made team")) from None


@router.get("/ready-teams")
def list_ready_teams():
    return {"teams": shelf.rows()}


@router.get("/ready-teams/{ready_id}")
def get_ready_team(ready_id: str):
    return _answer(lambda: shelf.one(ready_id))


@router.post("/ready-teams/{ready_id}/add")
def add_ready_team(ready_id: str, request: Request):
    """에이전트를 만드는 일이라 사람이 Nabla 화면에서만 한다(`POST /api/engine/agents` 와 같은 문)."""
    require_human(request)
    require_session(request)
    added = _answer(lambda: adding.add(ready_id))
    chat_engines.tell_engine()
    return added

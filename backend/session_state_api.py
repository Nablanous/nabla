"""세션 상태 · 미읽음 표지와 worktree/project 롤업 REST 표면(WP22, D169).

- `GET /api/session-state` → `{sessions, worktrees, projects}`
- `POST /api/session-state/seen` (`{key}` 또는 `{key, unread: true}`)
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from backend import session_state

router = APIRouter()


@router.get("/session-state")
async def get_session_state(request: Request) -> dict[str, Any]:
    manager = getattr(request.app.state, "manager", None)
    return await asyncio.to_thread(session_state.snapshot, manager)


@router.post("/session-state/seen")
async def post_session_state_seen(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise HTTPException(400, "Request body must be a JSON object")
    key = body.get("key")
    if not session_state.valid_session_key(key):
        raise HTTPException(400, "Invalid session key")
    unread = body.get("unread", False)
    if not isinstance(unread, bool):
        raise HTTPException(400, "unread must be true or false")
    since = body.get("since") if isinstance(body.get("since"), str) else None
    manager = getattr(request.app.state, "manager", None)
    try:
        return await asyncio.to_thread(
            session_state.mark_seen,
            key,
            unread=unread,
            since=since,
            manager=manager,
        )
    except session_state.SeenUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

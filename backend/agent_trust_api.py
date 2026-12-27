"""같은 주인의 믿는 에이전트 정책(D741)의 라우트 — `GET /api/agent-trust` · `PUT /api/agent-trust`.

판정과 저장은 `backend/agent_trust.py` 한 곳이다. 이 PC 주인의 길(능력 표 `HOST`)이고 연결 열쇠는 닿지 않는다 - 에이전트가 자기 신뢰를 넓히지 못한다.
꺼진 것을 켜는 저장은 승인 정책과 무관하게 브라우저 세션만이다(`needs: "session"` 403). 본문은 손으로 검증한다(pydantic 의 422 가 입력을 되비추지 않게).
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from backend import agent_trust, tasks
from backend.api_auth import HumanRequired, require_human

router = APIRouter()


@router.get("/agent-trust")
async def get_agent_trust():
    """지금 정책 — `{auto_handoffs, open_messages, scope, updated_at}`. 파일이 없으면 둘 다 켜짐(기본값)이다."""
    return await asyncio.to_thread(agent_trust.view)


@router.put("/agent-trust")
async def put_agent_trust(body: Any = Body(None), proof: dict = Depends(require_human)):
    """정책 고치기 — 본문은 `auto_handoffs` · `open_messages`(참 · 거짓) 가운데 하나 이상. 켜기는 브라우저 세션만이다."""
    try:
        return await asyncio.to_thread(agent_trust.set_policy, body, session=proof.get("by") == "session", proof=proof)
    except tasks.SessionOnly as exc:
        raise HumanRequired(403, "session", str(exc)) from None
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None

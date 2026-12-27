"""하드 스톱 승인 조회와 사람의 결정. 요청 생성은 서버 내부 판정기의 일이다."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend import hard_stop_approvals
from backend.api_auth import require_session

router = APIRouter()


class HardStopDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    binding: str = Field(pattern=r"^[0-9a-f]{64}$")


def _http(exc: hard_stop_approvals.ApprovalError) -> HTTPException:
    return HTTPException(exc.status, {"reason": exc.reason, "message": str(exc)})


@router.get("/hard-stop-approvals")
async def pending():
    try:
        return await asyncio.to_thread(hard_stop_approvals.pending_approvals)
    except hard_stop_approvals.ApprovalError as exc:
        raise _http(exc) from None


@router.get("/hard-stop-approvals/{approval_id}")
async def get(approval_id: str):
    try:
        return await asyncio.to_thread(hard_stop_approvals.get_approval, approval_id)
    except hard_stop_approvals.ApprovalError as exc:
        raise _http(exc) from None


@router.post("/hard-stop-approvals/{approval_id}/approve")
async def approve(approval_id: str, body: HardStopDecision, session: str = Depends(require_session)):
    try:
        return await asyncio.to_thread(hard_stop_approvals.decide, approval_id,
                                       binding=body.binding, session=session)
    except hard_stop_approvals.ApprovalError as exc:
        raise _http(exc) from None


@router.post("/hard-stop-approvals/{approval_id}/reject")
async def reject(approval_id: str, body: HardStopDecision, session: str = Depends(require_session)):
    try:
        return await asyncio.to_thread(hard_stop_approvals.decide, approval_id,
                                       binding=body.binding, session=session, approve=False)
    except hard_stop_approvals.ApprovalError as exc:
        raise _http(exc) from None

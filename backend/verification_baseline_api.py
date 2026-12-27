"""검증 기준선 승인 조회와 사람의 결정. 승인 요청 생성은 신뢰하는 런타임 검사기의 몫이다."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend import verification_baseline
from backend.api_auth import require_session

router = APIRouter()


class BaselineDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    binding: str = Field(pattern=r"^[0-9a-f]{64}$")


def _http(exc: verification_baseline.ApprovalError) -> HTTPException:
    return HTTPException(exc.status, {"reason": exc.reason, "message": str(exc)})


def _public(doc: dict) -> dict:
    """저장소 서명과 감사용 세션 식별자는 응답에 싣지 않는다."""
    out = {k: v for k, v in doc.items() if k != "mac"}
    if "decision" in doc:
        out["decision"] = {k: doc["decision"][k] for k in ("by", "at")}
    return out


@router.get("/verification-baseline-approvals")
async def pending():
    try:
        return [_public(doc) for doc in await asyncio.to_thread(verification_baseline.pending_approvals)]
    except verification_baseline.ApprovalError as exc:
        raise _http(exc) from None


@router.get("/verification-baseline-approvals/{approval_id}")
async def get(approval_id: str):
    try:
        return _public(await asyncio.to_thread(verification_baseline.get_approval, approval_id))
    except verification_baseline.ApprovalError as exc:
        raise _http(exc) from None


@router.post("/verification-baseline-approvals/{approval_id}/approve")
async def approve(approval_id: str, body: BaselineDecision, session: str = Depends(require_session)):
    try:
        doc = await asyncio.to_thread(
            verification_baseline.decide,
            approval_id,
            binding=body.binding,
            session=session,
        )
        return _public(doc)
    except verification_baseline.ApprovalError as exc:
        raise _http(exc) from None


@router.post("/verification-baseline-approvals/{approval_id}/reject")
async def reject(approval_id: str, body: BaselineDecision, session: str = Depends(require_session)):
    try:
        doc = await asyncio.to_thread(
            verification_baseline.decide,
            approval_id,
            binding=body.binding,
            session=session,
            approve=False,
        )
        return _public(doc)
    except verification_baseline.ApprovalError as exc:
        raise _http(exc) from None

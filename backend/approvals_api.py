"""승인 생성·읽기·결정. 허락은 공통 사람 확인을 반드시 지난다."""
from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend import approval_hook, approval_policy
from backend.api_auth import require_human
from backend.approval_actions import claude_action
from backend.approvals import now

router = APIRouter()


class NameVerdict(BaseModel):
    """CLI 승인 클라이언트가 원래 이름 대신 보내는 그 이름의 판정(`approval_policy.for_server`, #219 리뷰 h) — 범주와 규칙 id 뿐이고 이름의 글자는 없다. 서버는 보이는
    이름의 판정에 더하기만 한다(`approval_policy._name_reading`)."""
    model_config = ConfigDict(extra="forbid")
    categories: list[str] = Field(default_factory=list, max_length=len(approval_policy.CATEGORIES))
    rules: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def known_words(self):
        if any(c not in approval_policy.CATEGORIES for c in self.categories) or any(
                not approval_policy.RULE_ID.fullmatch(r) for r in self.rules):
            raise ValueError("name_verdict holds an unknown category or rule ID")
        return self


class ActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["acp", "mcp", "claude", "node"]
    tool: str = Field(default="", max_length=4000)
    kind: str | None = Field(default=None, max_length=80)
    command: str = Field(default="", max_length=16000)
    paths: list[str] = Field(default_factory=list, max_length=100)
    urls: list[str] = Field(default_factory=list, max_length=100)
    server: str = Field(default="", max_length=200)
    annotations: dict[str, bool] = Field(default_factory=dict)
    preview: str = Field(default="", max_length=4000)
    permission: Literal["plan", "edits", "full"] = "full"
    workspace: str = Field(default="", max_length=4000)
    tool_input: dict | None = None
    arguments: dict | None = None
    name_verdict: NameVerdict | None = None

    @model_validator(mode="after")
    def validate_tool_input(self):
        if self.tool_input is not None and self.source != "claude":
            raise ValueError("tool_input is only supported for Claude actions")
        for name, value in (("tool_input", self.tool_input), ("arguments", self.arguments)):
            if value is not None and approval_hook.size(value) > approval_hook.LIMIT:
                raise ValueError(f"{name} must not exceed 16 KB")
        if self.name_verdict is not None and self.source != "mcp":
            raise ValueError("name_verdict is only supported for MCP actions")
        return self


class ApprovalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: ActionBody
    node: str | None = Field(default=None, max_length=200)
    agent: str | None = Field(default=None, max_length=200)
    iteration: int = Field(default=1, ge=1)
    cli_run_id: str | None = Field(default=None, max_length=100)
    agent_ref: str | None = Field(default=None, max_length=200)


class KeyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cli_run_id: str = Field(min_length=1, max_length=100)
    node: str = Field(min_length=1, max_length=200)
    agent: str | None = Field(default=None, max_length=200)
    iteration: int = Field(default=1, ge=1)


class RevokeKeyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=200)


class DenialBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Literal["denied", "cancelled", "expired"] = "denied"


def queue(request: Request):
    return request.app.state.manager.approvals


def find(request: Request, ident: str):
    try:
        return queue(request).get(ident)
    except KeyError:
        raise HTTPException(404, "Approval not found") from None


@router.get("/approvals")
async def pending(request: Request, state: Literal["pending"] = "pending"):
    return queue(request).pending()


@router.post("/approvals")
async def create(body: ApprovalBody, request: Request):
    context = {k: v for k, v in body.model_dump().items() if k not in {"action", "agent_ref"}}
    auth = request.state.nabla_auth or {}
    key = None
    if auth.get("kind") == "approval_key":
        key = request.headers.get("x-nabla-approval-key", "")
        context = queue(request).key_context(key)
        if context is None:
            raise HTTPException(401, "Approval key expired")
    action = body.action.model_dump(exclude={"tool_input"})
    if body.action.source == "claude" and body.action.tool_input is not None:
        action = claude_action(body.action.tool, body.action.tool_input)
        action["workspace"] = context.pop("workspace", body.action.workspace)
    else:
        context.pop("workspace", None)
    return queue(request).request(action, approval_key=key, **context)


@router.get("/approvals/{id}")
async def get(id: str, request: Request):
    return find(request, id)


def _decider(auth: dict, client) -> dict:
    """승인 · 거부를 누른 쪽의 감사 칸(D520 · owner 결정 2026-10-29) — 주체의 종류, 비밀이 아닌 식별자, 출발 IP(TCP 상대).
    브라우저 세션은 세션 키(해시) 앞 8자(결정 기록이 이미 쓰는 값), Bearer 토큰은 이름표 `api-token`(토큰은 하나뿐이고 값은 싣지 않는다), tailnet 은 그 로그인,
    사람(계정 세션)은 그 사람 id 다. 토큰으로도 승인할 수 있는 문은 그대로 둔다(누가 정했는지를 남길 뿐 문을 좁히지 않는다).
    인증 상태는 부르는 쪽(`decide`)이 읽어 넘긴다 — 여기는 받은 dict 를 감사 칸으로 다듬기만 한다."""
    kind = str(auth.get("kind") or "unknown")
    ident = {"session": str(auth.get("session") or "")[:8] or None, "token": "api-token",
             "tailnet": auth.get("login"), "account": auth.get("user_id")}.get(kind)
    return {"actor_kind": kind, "actor_id": ident, "ip": client.host if client else None}


def decide(request: Request, ident: str, decision: str, proof: dict):
    proof = {**proof, **_decider(request.state.nabla_auth or {}, request.client)}
    find(request, ident)
    try:
        return queue(request).resolve(ident, decision, proof)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/approvals/{id}/allow")
async def allow(id: str, request: Request):
    proof = require_human(request)
    return decide(request, id, "allow", proof)


@router.post("/approvals/{id}/deny")
async def deny(id: str, request: Request, body: DenialBody | None = None):
    auth = request.state.nabla_auth or {}
    decision = body.reason if body and body.reason != "denied" else "deny"
    if auth.get("kind") == "account":
        if decision != "deny":
            raise HTTPException(403, "Colleague accounts can only deny approvals")
        from backend.account_run_scope import require_shared_run

        await asyncio.to_thread(require_shared_run, request.app.state.manager, find(request, id).get("run_id"), auth, request.app.state.api_auth)
        proof = {"by": "member", "id": auth["user_id"], "via": "google", "at": now()}
    else:
        proof = {"by": "human" if auth.get("kind") == "session" else "token",
                 "session": auth.get("session", "")[:8] or None, "at": now()}
    result = decide(request, id, decision, proof)
    if auth.get("kind") == "account":
        return {key: result[key] for key in ("id", "state", "decision")}
    return result


@router.post("/approvals/keys")
async def issue_key(body: KeyBody, request: Request):
    if (request.state.nabla_auth or {}).get("kind") != "token":
        raise HTTPException(403, "A Bearer token is required to issue approval keys")
    return {"key": queue(request).issue_key(None, body.node, agent=body.agent,
                                          iteration=body.iteration, cli_run_id=body.cli_run_id)}


@router.post("/approvals/keys/revoke")
async def revoke_key(request: Request, body: RevokeKeyBody | None = None):
    auth = request.state.nabla_auth or {}
    header_key = request.headers.get("x-nabla-approval-key", "")
    key = body.key if body else header_key
    if auth.get("kind") != "token" and not (auth.get("kind") == "approval_key" and key == header_key):
        raise HTTPException(403, "The same approval key or a Bearer token is required")
    return {"revoked": True, "approvals": queue(request).revoke_key(key)}

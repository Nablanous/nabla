"""Connect의 PC 위임 계약. 양쪽의 허용 목록을 통과한 작업만 전달한다."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from backend import connect_protocol as cp

GATEWAY = "https://mcp.nablanous.com"
RELAY = "https://connect.nablanous.com"
LINK_HEADER = "x-nabla-engine-link"
LOCAL_HEADER = "x-nabla-engine-grant"
PREFIX = "Bearer nbd1."
HEX = re.compile(r"[0-9a-f]{64}")
REQUEST_ID = re.compile(r"[a-zA-Z0-9_-]{1,100}")
READ = frozenset({
    "pull_request_list", "pull_request_read", "ci_logs", "list_issues", "read_issue",
    "list_thread_issues", "engine_mcp_servers_read",
})
WRITE = frozenset({
    "pull_request_create", "pull_request_update", "pull_request_review", "pull_request_respond",
    "ci_rerun", "create_issue", "comment_on_issue", "set_issue_state", "link_issue", "unlink_issue",
    "engine_mcp_server_update", "engine_workflow",
})
AGENTS = frozenset({"engine_agent_create", "engine_agent_edit", "engine_agent_run"})
TOOLS = READ | WRITE | AGENTS
MAX_AGE = 3600


def encode(data: Any) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def issuer(device: str) -> str:
    return cp.engine_mcp_issuer(RELAY, device)


def permitted(host: frozenset[str]) -> frozenset[str]:
    # 호스트가 연결과 OAuth scope의 교집합으로 이미 거른 도구만 근거로 쓴다.
    allowed = set()
    if "chat_get" in host:
        allowed.update(READ)
    if "chat_send" in host:
        allowed.update(WRITE - {"engine_workflow"})
    if "chat_start" in host:
        allowed.update(AGENTS)
    if "request_team_run" in host:
        allowed.add("engine_workflow")
    return frozenset(allowed)


def check_call(name: str, args: dict, allowed: set | frozenset) -> bool:
    if name not in TOOLS or name not in allowed or not isinstance(args, dict):
        return False
    if "environmentId" in args or "threadId" in args or "projectId" in args:
        return False
    if name == "pull_request_review" and args.get("verdict") == "approve":
        return False
    if name == "engine_workflow" and args.get("action") not in {"start", "list", "read", "questions"}:
        return False
    if name not in READ:
        request_id = args.get("clientRequestId")
        if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
            return False
    return True


def rpc(name: str | None, args: dict) -> dict:
    params: dict[str, Any] = {"_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "Nabla Connect", "version": "1"},
    }}
    if name:
        params.update(name=name, arguments=args)
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call" if name else "tools/list", "params": params}

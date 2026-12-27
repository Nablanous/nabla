"""Connect 호스트의 위임 검증. 일반 OAuth와 이 경로는 서로의 자격을 받지 않는다."""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from backend import atomic_io, connect_protocol as cp, engine_delegation as ed, engine_grants, filelock


def verify(root: Path, issuer: str, owner: str, authorization: str, body: bytes) -> tuple[dict, dict]:
    data = json.loads(body)
    if not isinstance(data, dict) or not ed.HEX.fullmatch(data["link"]) or not authorization.startswith(ed.PREFIX):
        raise ValueError
    identifier = data["link"]
    with filelock.exclusive(root / "lock", timeout=2):
        grant = engine_grants.active(root, identifier, owner)
        key = Ed25519PublicKey.from_public_bytes(cp.b64url_decode(grant["public"]))
        key.verify(cp.b64url_decode(authorization[len(ed.PREFIX):]), body)
        now = time.time()
        ops = set(data["operations"])
        name, args = data["name"], data["args"]
        if (ed.issuer(grant["device"]) != issuer or data["audience"] != issuer + "/mcp"
                or not now - 15 < data["issued"] <= now + 5
                or not re.fullmatch("[a-f0-9]{32}", data["nonce"]) or not ops <= ed.TOOLS):
            raise ValueError
        ops.intersection_update(grant["operations"])
        if not ops or (name is not None and not ed.check_call(name, args, ops)):
            raise ValueError
        if name in ed.AGENTS:
            fields = engine_grants.PROPOSALS[name][1]
            optional = {"model", "effort"} if name == "engine_agent_run" else set()
            extra = set(args) - (fields | {"clientRequestId"})
            if not (fields | {"clientRequestId"}) <= set(args) or extra - optional or not all(
                    isinstance(args[k], str) and args[k].strip() and len(args[k]) <= 8000 for k in fields | {"clientRequestId"}) or not all(
                    isinstance(args[k], str) and args[k].strip() and len(args[k]) <= 120 for k in extra):
                raise ValueError
        seen = {k: exp for k, exp in grant["seen"].items() if exp > now}
        if data["nonce"] in seen or len(seen) >= 256:
            raise ValueError
        seen[data["nonce"]] = now + 25
        grant["seen"] = seen
        if name and name not in ed.READ:
            # 응답이 유실돼도 같은 쓰기가 다시 실행되지 않도록 전달 전에 기록한다.
            request = ed.digest(ed.encode([identifier, args.pop("clientRequestId")]))
            if request in grant["writes"] or len(grant["writes"]) >= 512:
                raise ValueError
            grant["writes"].append(request)
            data["request"] = request
        atomic_io.write_json(engine_grants._path(root, identifier), grant, mode=0o600)
        data["operations"] = sorted(ops)
        return data, grant


async def _receipt(service, data: dict, task_id: str) -> dict:
    """맡은 일의 답 - 사람이 비서의 대화에서 이미 답한 요청(`answered`, D763)은 곧바로 시작하고, 아니면 PC 주인의 승인을 기다린다. 시작이 거절된 까닭은 싣지 않는다."""
    if data.get("answered") is True:
        from backend import tasks

        try:
            task = await service.start_answered(task_id)
        except tasks.TaskError:
            return {"status": "not_started", "taskId": task_id, "next": "Nabla could not start this. Open Nabla on the computer, then ask again."}
        if task.get("status") != "requested":
            return {"status": task["status"], "taskId": task_id}
        if tasks.waits_for_room(task):
            return {"status": tasks.QUEUED, "taskId": task_id, "next": "The computer is busy. It starts by itself when there is room."}
    return {"status": "pending_approval", "taskId": task_id, "approveIn": "Nabla Inbox"}


async def _agent(root: Path, data: dict, grant: dict, service) -> dict:
    name, args = data["name"], data["args"]
    if name == "engine_agent_run":
        if not service or not await asyncio.to_thread(engine_grants.can_run, grant["connection"]):
            raise ValueError
        app = grant["app"]
        create_body = {
            "agent_id": args["agentId"], "task": args["task"], "permission": "plan",
            "connection": grant["connection"], "request_id": data["request"],
            **({k: args[k].strip() for k in ("model", "effort") if isinstance(args.get(k), str) and args[k].strip()}),
        }
        task = await service.create(
            create_body,
            remote_mcp={"app": app["returnsTo"], "client": app["clientId"][:12], "delegation": data["link"][:12]},
        )
        out = await _receipt(service, data, task["id"])
        from backend import pa_confirmation, tasks

        def _stamp_if_pa() -> dict:
            conn = tasks.get_connection(grant["connection"])
            if pa_confirmation.is_personal_assistant(conn):
                return pa_confirmation.stamp_execution(out, task, caller=conn)
            return out

        return await asyncio.to_thread(_stamp_if_pa)
    return await asyncio.to_thread(engine_grants.propose, root, data["link"], name, args, data["request"])


async def forward(root: Path, issuer: str, owner: str, headers: dict, body: bytes, client, url: str,
                  service, reply) -> None:
    try:
        if "mcp-session-id" in headers or "mcp-protocol-version" in headers:
            raise ValueError
        data, grant = await asyncio.to_thread(verify, root, issuer, owner, headers["authorization"], body)
    except (InvalidSignature, OSError, ValueError, TypeError, KeyError, RecursionError):
        await reply(status=403)
        return
    name, ops = data["name"], set(data["operations"])
    # 에이전트 제안도 관리 정책과 엔진 도달 여부를 확인한 뒤에만 받는다.
    action = None if name in ed.AGENTS else name
    rpc = ed.rpc(action, data["args"])
    headers.update({
        "authorization": "Bearer delegated",
        ed.LOCAL_HEADER: cp.b64url_encode(ed.encode({
            "link": data["link"], "thread": grant["thread"], "operations": sorted(ops - ed.AGENTS),
            "deadline": min(grant["expires"], data["issued"] + 18),
        })),
        "mcp-method": rpc["method"], "mcp-protocol-version": "2026-07-28",
    })
    if action:
        headers["mcp-name"] = action
    raw = bytearray()
    async with client.stream("POST", url, headers=headers, content=ed.encode(rpc)) as response:
        if response.status_code != 200:
            await reply(status=403 if response.status_code in (401, 403) else 502)
            return
        async for chunk in response.aiter_bytes(chunk_size=cp.ENGINE_MCP_CHUNK):
            raw.extend(chunk)
            if len(raw) > cp.ENGINE_MCP_MAX_RESPONSE:
                raise ValueError
    try:
        result = json.loads(raw)["result"]
        await asyncio.to_thread(engine_grants.active, root, data["link"], owner)
        if action is None:
            tools = [row for row in result["tools"] if row["name"] in ops - ed.AGENTS]
            if name:
                value = await _agent(root, data, grant, service)
                result = {"structuredContent": value}
            else:
                if "engine_agent_run" in ops and (
                        service is None or not await asyncio.to_thread(engine_grants.can_run, grant["connection"])):
                    ops.discard("engine_agent_run")
                tools.extend(engine_grants.agent_tool(n) for n in sorted(ops & ed.AGENTS))
                result = {"tools": tools}
        elif name == "engine_workflow" and data["args"].get("action") == "start" and data.get("answered") is True and service:
            asked = result.get("structuredContent")
            if isinstance(asked, dict) and asked.get("created") is True:
                receipt = await _receipt(service, data, asked["runId"])
                asked.pop("approveIn", None)
                receipt.pop("taskId")                    # 이 도구의 답은 같은 번호를 `runId` 로 부른다
                result = {"structuredContent": {**asked, **receipt}}
        payload = ed.encode({"jsonrpc": "2.0", "id": 1, "result": result})
    except Exception:
        # 사용자 입력, 승인 문서, 공급자 오류는 전달하지 않는다.
        await reply(status=403)
        return
    for start in range(0, len(payload), cp.ENGINE_MCP_CHUNK):
        await reply(chunk=cp.b64url_encode(payload[start:start + cp.ENGINE_MCP_CHUNK]))
    await reply(status=200)

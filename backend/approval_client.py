"""CLI 실행의 승인 다리. 서버가 닿지 않으면 거절하고 stdout에는 아무것도 쓰지 않는다."""
from __future__ import annotations

import asyncio
import time

import httpx

from backend import api_auth, approval_hook, approval_policy, atomic_io, loopback_peer
from backend.approval_actions import node_needs_approval
from backend.approvals import now, safe_action


class ApprovalClient:
    def __init__(self, base_url=None, *, transport=None, poll_sec=0.5):
        import os

        self.base_url = (base_url or os.environ.get("NABLA_API_BASE") or "http://127.0.0.1:8000").rstrip("/")
        self.transport, self.poll_sec = transport, poll_sec
        self._key_contexts: dict[str, dict] = {}
        self._key_watchers: dict[str, asyncio.Task] = {}
        self._key_records: dict[str, dict[str, str]] = {}

    async def issue_key(self, run_id: str, node: str, *, on_change=None, run_dir=None, **context) -> str | None:
        try:
            async with httpx.AsyncClient(base_url=self.base_url, transport=self.transport,
                    verify=loopback_peer.verify_for_url(self.base_url, trust_env=False),
                    headers={"Authorization": "Bearer " + api_auth.read_token()}, timeout=5) as client:
                response = await client.post("/api/approvals/keys", json={"cli_run_id": run_id, "node": node,
                    "agent": context.get("agent"), "iteration": context.get("iteration", 1)})
                response.raise_for_status()
                key = response.json()["key"]
                if not isinstance(key, str) or not key:
                    return None
                self._key_contexts[key] = {"run_dir": run_dir, "on_change": on_change,
                                          "cli_run_id": run_id, "node": node, "iteration": context.get("iteration", 1)}
                self._key_records[key] = {}
                self._key_watchers[key] = asyncio.create_task(self._watch_key(key))
                return key
        except (httpx.HTTPError, api_auth.TokenError, OSError, ValueError, KeyError, TypeError):
            return None

    async def revoke_key(self, key: str) -> None:
        watcher = self._key_watchers.pop(key, None)
        if watcher:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        try:
            # 노드 자격만으로 폐기한다. 호출 중 토큰이 회전해도 자기 키는 걷을 수 있다.
            async with httpx.AsyncClient(base_url=self.base_url, transport=self.transport,
                    verify=loopback_peer.verify_for_url(self.base_url, trust_env=False),
                    headers={"X-Nabla-Approval-Key": key}, timeout=5) as client:
                response = await client.post("/api/approvals/keys/revoke")
                response.raise_for_status()
                records = response.json()["approvals"]
            for record in records:
                # 폴링보다 빠른 결정도 요청·결정 감사 행을 모두 남긴다.
                if record["id"] not in self._key_records.get(key, {}):
                    await self._changed_key(key, {k: v for k, v in record.items() if k != "decision"} | {"state": "pending"})
                await self._changed_key(key, record)
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            # 서버가 끊긴 요청은 정책 상한으로 만료한다.
            pass
        finally:
            self._key_contexts.pop(key, None)
            self._key_records.pop(key, None)

    async def _changed_key(self, key: str, record: dict) -> None:
        seen = self._key_records[key]
        if seen.get(record["id"]) == record["state"]:
            return
        seen[record["id"]] = record["state"]
        context = self._key_contexts[key]
        if context.get("run_dir") is not None:
            atomic_io.append_jsonl(context["run_dir"] / "approvals.jsonl", record)
        if context.get("on_change"):
            await context["on_change"]("permission_required" if record["state"] == "pending" else "permission_resolved", record)

    async def _watch_key(self, key: str) -> None:
        context = self._key_contexts[key]
        try:
            bearer = {"Authorization": "Bearer " + api_auth.read_token()}
            own = {"X-Nabla-Approval-Key": key}
            async with httpx.AsyncClient(base_url=self.base_url, transport=self.transport,
                    verify=loopback_peer.verify_for_url(self.base_url, trust_env=False),
                    timeout=5) as client:
                while True:
                    try:
                        response = await client.get("/api/approvals", headers=bearer)
                        response.raise_for_status()
                        for record in response.json():
                            if all(record.get(field) == context[field] for field in ("cli_run_id", "node", "iteration")):
                                response = await client.get("/api/approvals/" + record["id"], headers=own)
                                if response.is_success:
                                    await self._changed_key(key, response.json())
                        for ident, state in list(self._key_records[key].items()):
                            if state == "pending":
                                response = await client.get("/api/approvals/" + ident, headers=own)
                                response.raise_for_status()
                                await self._changed_key(key, response.json())
                    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
                        pass
                    await asyncio.sleep(self.poll_sec)
        except (api_auth.TokenError, OSError):
            pass

    async def authorize(self, action: dict, *, on_change=None, run_dir=None, **context) -> dict:
        policy = approval_policy.load()
        needs, _ = (node_needs_approval(action, policy) if action.get("source") == "node"
                    else approval_policy.needs_approval(action, policy))
        if not needs:
            return {"state": "allowed"}
        record = {"state": "denied", "action": safe_action(action), "error": "Approval server unavailable"}
        ident = None
        client = None

        async def changed(event, doc):
            if run_dir is not None:
                atomic_io.append_jsonl(run_dir / "approvals.jsonl", doc)
            if on_change:
                await on_change(event, doc)

        try:
            client = httpx.AsyncClient(base_url=self.base_url, transport=self.transport,
                                       verify=loopback_peer.verify_for_url(self.base_url, trust_env=False),
                                       headers={"Authorization": "Bearer " + api_auth.read_token()}, timeout=5)
            # 정책만 읽는 원래 이름(`HIDDEN_NAME`, #219 리뷰 h)은 이 프로세스 밖으로 보내지 않는다 — 같은 정책에서의 그 이름의 판정만 싣고 서버가 그것을 더한다
            sent = approval_policy.for_server(action, policy)
            if sent.get("arguments"):
                sent["arguments"] = approval_hook.fit(sent["arguments"])
            body = {"action": sent, "cli_run_id": context.get("run_id"),
                    "node": context.get("node"), "agent": context.get("agent"), "iteration": context.get("iteration", 1)}
            response = await client.post("/api/approvals", json=body)
            response.raise_for_status()
            record = response.json()
            if record.get("state") != "pending":
                return record if record.get("state") == "allowed" else {**record, "state": "denied"}
            ident = record["id"]
            await changed("permission_required", record)
            heard = time.monotonic()
            deadline = heard + min(policy["timeout_sec"], record.get("timeout_sec", policy["timeout_sec"]))
            while record.get("state") == "pending":
                if time.monotonic() >= deadline:
                    record = {**record, "state": "expired", "decision": {"by": "policy", "at": now()}}
                    break
                await asyncio.sleep(self.poll_sec)
                try:
                    response = await client.get("/api/approvals/" + ident)
                except httpx.TransportError:
                    response = None
                if response is None or response.is_server_error:        # 바쁜 한때의 응답 없음은 견딘다
                    if time.monotonic() - heard > approval_hook.AWAY:
                        raise httpx.TransportError("no answer")
                    continue
                response.raise_for_status()
                record, heard = response.json(), time.monotonic()
        except asyncio.CancelledError:
            record = {**record, "state": "cancelled", "decision": {"by": "run", "at": now()}}
            raise
        except (httpx.HTTPError, api_auth.TokenError, OSError, ValueError, KeyError, TypeError):
            record = {**record, "state": "denied", "error": "Approval server unavailable"}
        finally:
            if ident:
                # CLI가 사라진 뒤 허락 가능한 고아 요청을 남기지 않는다. 토큰은 거절만 한다.
                if record.get("state") in {"cancelled", "expired", "denied"} and client:
                    try:
                        await client.post("/api/approvals/" + ident + "/deny", json={"reason": record["state"]})
                    except httpx.HTTPError:
                        pass
            if client:
                await client.aclose()
            if ident:
                await changed("permission_resolved", record)
        return record

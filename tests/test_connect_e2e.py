"""Isolated End-to-End regression tests for Nabla Connect (Track A, D684).

Exercises the complete remote-client session lifecycle in a single continuous scenario
against an isolated local environment (zero production Relay, zero Supabase, zero real
accounts, zero external network):
  (a) Remote client sees the host's pre-existing thread list
  (b) Starting a turn remotely streams live updates to the remote client
  (c) Re-attaching to an already-live PTY on the same thread receives buffered + live
      output and forwards remote input to the exact same PTY instance
  (d) Approving a pending tool approval remotely resumes and completes the paused turn
  (e) Revoking the remote device immediately closes active streams and blocks further
      access with the same Bearer token, WebSocket ticket, or pairing credential

Covers both E2EE Relay (outbound host tunnel + 6-character approval + local loopback
proxy) and Direct HTTPS (TLS + Ed25519 directProof + offline pairing code).
"""

from __future__ import annotations

import asyncio
import datetime
import hmac
import json
import secrets
import socket
import ssl
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse
import websockets
from websockets.exceptions import ConnectionClosed

from backend import connect_protocol as cp
from backend.connect_client import (
    ConnectManager,
    FORBIDDEN_PORTS,
    LocalEngineBridge,
    TUNNEL_HEADER,
    _SafeDirectTlsBackend,
)
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig


def _bind_loopback_socket() -> socket.socket:
    """Bind and keep a listening 127.0.0.1 socket (avoiding FORBIDDEN_PORTS) with zero rebind race."""
    for _ in range(32):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
            if port in FORBIDDEN_PORTS:
                sock.close()
                continue
            sock.listen(128)
            sock.set_inheritable(False)
            return sock
        except Exception:
            sock.close()
            raise
    raise RuntimeError("Could not bind a free loopback socket")


async def _wait_until(predicate: Callable[[], bool], *, timeout: float = 5.0, interval: float = 0.01) -> None:
    """Poll a synchronous predicate with a bounded timeout instead of using fixed sleeps."""
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(f"Condition did not become true within {timeout:.1f}s")
        await asyncio.sleep(interval)


class _LiveUvicorn:
    """Run an ASGI app on a pre-bound 127.0.0.1 socket in a daemon thread with optional TLS."""

    def __init__(
        self,
        app: Any,
        *,
        sock: socket.socket | None = None,
        ssl_certfile: str | None = None,
        ssl_keyfile: str | None = None,
    ) -> None:
        self._sock = sock if sock is not None else _bind_loopback_socket()
        self.port = int(self._sock.getsockname()[1])
        kwargs: dict[str, Any] = {
            "host": "127.0.0.1",
            "port": self.port,
            "log_level": "error",
            "access_log": False,
            "ws": "websockets",
        }
        if ssl_certfile and ssl_keyfile:
            kwargs["ssl_certfile"] = ssl_certfile
            kwargs["ssl_keyfile"] = ssl_keyfile
        self._config = uvicorn.Config(app, **kwargs)
        self._server = uvicorn.Server(self._config)
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._thread = threading.Thread(
            target=lambda: self._server.run(sockets=[self._sock]),
            daemon=True,
        )
        self.scheme = "https" if (ssl_certfile and ssl_keyfile) else "http"

    @property
    def http_url(self) -> str:
        return f"{self.scheme}://127.0.0.1:{self.port}"

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 8.0
        while not self._server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        if not self._server.started:
            self._sock.close()
            raise RuntimeError(f"uvicorn failed to start on 127.0.0.1:{self.port}")

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=8.0)
        try:
            self._sock.close()
        except OSError:
            pass

    def __enter__(self) -> "_LiveUvicorn":
        self.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.stop()


class _IsolatedHostEngine:
    """Stateful isolated Host Engine fixture modeling Connect auth, WS RPC, PTY, approvals, and revocation.

    Enforces:
      - Mode 3 ``X-Nabla-Connect-Tunnel`` constant-time verification when ``require_tunnel_secret`` is set
      - Cookie refusal (403 ``connect_cookie_refused``) on all remote requests
      - One-time pairing credential -> Bearer access token exchange (``POST /oauth/token``)
      - Single-use RPC WebSocket ticket minting (``POST /api/auth/websocket-ticket/rpc``)
      - Pre-existing host thread + live PTY buffer (no respawn on remote attach)
      - Turn streaming that pauses on a pending tool approval until remotely approved
      - Immediate live WebSocket kick + session/grant invalidation on client revocation
    """

    def __init__(
        self,
        *,
        environment_id: str,
        label: str,
        expected_tunnel_secret: str | None = None,
        signing_priv: Any = None,
    ) -> None:
        self.environment_id = environment_id
        self.label = label
        self.expected_tunnel_secret = expected_tunnel_secret
        self.signing_priv = signing_priv
        self.signing_pub_b64 = (
            cp.ed25519_public_key_to_b64(signing_priv.public_key()) if signing_priv is not None else None
        )

        # Pre-existing host thread visible before any remote client pairs
        self.existing_thread_id = "thread-host-existing-01"
        self.project_id = "project-host-01"
        self.threads: dict[str, dict[str, Any]] = {
            self.existing_thread_id: {
                "id": self.existing_thread_id,
                "projectId": self.project_id,
                "title": "Host Existing Dev Thread",
                "messages": [
                    {
                        "id": "msg-host-initial",
                        "role": "assistant",
                        "text": "Earlier local session message on host",
                    }
                ],
                "status": "idle",
            }
        }

        # Pre-existing live PTY already running on the host thread BEFORE remote attach
        self.pty_sessions: dict[str, dict[str, Any]] = {
            self.existing_thread_id: {
                "terminalId": "default",
                "pid": 4242,
                "alive": True,
                "buffer": ["host-pty-boot$ ready\r\n"],
                "received_inputs": [],
                "attach_count": 0,
            }
        }

        # Credential, session, WS ticket, and revocation state
        self.grants: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}  # access_token -> session record
        self.ws_tickets: dict[str, dict[str, Any]] = {}  # ticket -> {token, used}
        self.active_sockets: dict[str, set[WebSocket]] = {}  # session_id -> live WS set
        self.revoked_thumbprints: set[str] = set()
        self.revoked_calls: list[str] = []
        self.last_revocation_result: dict[str, int | bool] | None = None

        # Turn / approval coordination state
        self.approval_events: dict[str, asyncio.Event] = {}
        self.approval_decisions: dict[str, str] = {}
        self.turn_resumed = False
        self.turn_completed = False

        self.app = self._build_app()

    def mint_pairing_credential(
        self,
        *,
        label: str,
        role: str = "client",
        ttl_seconds: int = 120,
        device_thumbprint: str | None = None,
    ) -> dict[str, Any]:
        cred = f"eng-pair-{secrets.token_urlsafe(18)}"
        thumb = (device_thumbprint or f"thumb-{secrets.token_hex(12)}").strip()
        expires_at = int(time.time()) + ttl_seconds
        self.grants[cred] = {
            "credential": cred,
            "label": label,
            "role": role,
            "device_thumbprint": thumb,
            "expires_at": expires_at,
            "consumed": False,
            "revoked": False,
        }
        return {
            "credential": cred,
            "environmentId": self.environment_id,
            "expiresAt": expires_at,
            "label": label,
            "clientId": thumb,
        }

    async def revoke_device(self, identifier: str) -> bool:
        self.revoked_calls.append(identifier)
        self.revoked_thumbprints.add(identifier)
        revoked_grants = 0
        revoked_sessions = 0

        for grant in self.grants.values():
            if grant["device_thumbprint"] == identifier and not grant["consumed"] and not grant["revoked"]:
                grant["revoked"] = True
                revoked_grants += 1

        sockets_to_close: list[WebSocket] = []
        for sess in self.sessions.values():
            if sess["device_thumbprint"] == identifier or sess["session_id"] == identifier:
                if not sess["revoked"]:
                    sess["revoked"] = True
                    revoked_sessions += 1
                sockets_to_close.extend(list(self.active_sockets.get(sess["session_id"], ())))

        for ws in sockets_to_close:
            try:
                await ws.close(code=4001, reason="client_revoked")
            except Exception:  # noqa: BLE001
                pass
        revoked_any = (revoked_grants > 0) or (revoked_sessions > 0)
        self.last_revocation_result = {
            "revoked": revoked_any,
            "revoked_grants": revoked_grants,
            "revoked_sessions": revoked_sessions,
        }
        return revoked_any

    def _check_remote_gate(self, headers: Any) -> JSONResponse | None:
        if headers.get("cookie"):
            return JSONResponse(
                status_code=403,
                content={"error": {"code": "connect_cookie_refused", "message": "Cookie refused"}},
            )
        if self.expected_tunnel_secret is not None:
            presented = headers.get(TUNNEL_HEADER.lower()) or ""
            if not hmac.compare_digest(presented, self.expected_tunnel_secret):
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "connect_tunnel_invalid", "message": "Invalid tunnel secret"}},
                )
        return None

    def _authenticate_bearer(self, headers: Any) -> dict[str, Any] | None:
        auth = headers.get("authorization") or ""
        if not auth.startswith("Bearer "):
            return None
        token = auth[len("Bearer ") :].strip()
        sess = self.sessions.get(token)
        if sess is None or sess["revoked"]:
            return None
        return sess

    def _build_app(self) -> FastAPI:
        engine = self
        app = FastAPI()

        @app.get("/.well-known/nabla-engine/environment")
        @app.get("/api/environment/descriptor")
        async def descriptor(request: Request, challenge: str | None = None):
            refusal = engine._check_remote_gate(request.headers)
            if refusal is not None:
                return refusal
            body: dict[str, Any] = {
                "environmentId": engine.environment_id,
                "label": engine.label,
                "connectProtocolVersion": 1,
            }
            if challenge is not None and engine.signing_priv is not None and engine.signing_pub_b64 is not None:
                body["directProof"] = {
                    "challenge": challenge,
                    "publicKey": engine.signing_pub_b64,
                    "signature": cp.sign_direct_probe_proof(
                        engine.signing_priv,
                        environment_id=engine.environment_id,
                        challenge=challenge,
                    ),
                }
            return body

        @app.post("/oauth/token")
        async def oauth_token(request: Request):
            refusal = engine._check_remote_gate(request.headers)
            if refusal is not None:
                return refusal
            ctype = (request.headers.get("content-type") or "").lower()
            if "application/json" in ctype:
                payload = await request.json()
            else:
                form = await request.form()
                payload = dict(form)
            subject_token = str(payload.get("subject_token") or "")
            grant = engine.grants.get(subject_token)
            if (
                grant is None
                or grant["consumed"]
                or grant["revoked"]
                or grant["expires_at"] < int(time.time())
                or grant["device_thumbprint"] in engine.revoked_thumbprints
            ):
                return JSONResponse(status_code=401, content={"error": "invalid_grant"})
            grant["consumed"] = True
            access_token = f"bearer-{secrets.token_urlsafe(24)}"
            session_id = f"sess-{secrets.token_hex(8)}"
            engine.sessions[access_token] = {
                "session_id": session_id,
                "access_token": access_token,
                "device_thumbprint": grant["device_thumbprint"],
                "label": grant["label"],
                "revoked": False,
            }
            return {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": 3600,
                "session_id": session_id,
            }

        @app.get("/api/auth/session")
        async def auth_session(request: Request):
            refusal = engine._check_remote_gate(request.headers)
            if refusal is not None:
                return refusal
            sess = engine._authenticate_bearer(request.headers)
            if sess is None:
                return {"authenticated": False}
            return {
                "authenticated": True,
                "sessionId": sess["session_id"],
                "sessionMethod": "bearer-access-token",
            }

        @app.post("/api/auth/websocket-ticket/rpc")
        async def ws_ticket_rpc(request: Request):
            refusal = engine._check_remote_gate(request.headers)
            if refusal is not None:
                return refusal
            sess = engine._authenticate_bearer(request.headers)
            if sess is None:
                return JSONResponse(status_code=401, content={"error": {"code": "auth_invalid"}})
            ticket = f"wst-{secrets.token_urlsafe(18)}"
            engine.ws_tickets[ticket] = {
                "access_token": sess["access_token"],
                "session_id": sess["session_id"],
                "used": False,
            }
            return {"ticket": ticket, "purpose": "rpc"}

        @app.get("/api/orchestration/shell")
        async def orchestration_shell(request: Request):
            refusal = engine._check_remote_gate(request.headers)
            if refusal is not None:
                return refusal
            sess = engine._authenticate_bearer(request.headers)
            if sess is None:
                return JSONResponse(status_code=401, content={"error": {"code": "auth_invalid"}})
            return {
                "environmentId": engine.environment_id,
                "threads": list(engine.threads.values()),
            }

        @app.websocket("/ws")
        async def ws_rpc(ws: WebSocket):
            if ws.headers.get("cookie"):
                await ws.close(code=4403, reason="connect_cookie_refused")
                return
            if engine.expected_tunnel_secret is not None:
                presented = ws.headers.get(TUNNEL_HEADER.lower()) or ""
                if not hmac.compare_digest(presented, engine.expected_tunnel_secret):
                    await ws.close(code=4403, reason="connect_tunnel_invalid")
                    return
            ticket = ws.query_params.get("wsTicket") or ""
            ticket_rec = engine.ws_tickets.get(ticket)
            if ticket_rec is None or ticket_rec["used"]:
                await ws.close(code=4401, reason="invalid_ws_ticket")
                return
            sess = engine.sessions.get(ticket_rec["access_token"])
            if sess is None or sess["revoked"]:
                await ws.close(code=4401, reason="session_revoked")
                return
            ticket_rec["used"] = True

            await ws.accept()
            session_id = sess["session_id"]
            engine.active_sockets.setdefault(session_id, set()).add(ws)
            send_lock = asyncio.Lock()
            turn_tasks: list[asyncio.Task[None]] = []
            attached_pty_threads: set[str] = set()

            async def send_frame(frame: dict[str, Any]) -> None:
                async with send_lock:
                    await ws.send_text(json.dumps(frame))

            async def run_remote_turn(thread_id: str, prompt_text: str, req_id: str) -> None:
                approval_id = "req-tool-approval-01"
                evt = asyncio.Event()
                engine.approval_events[approval_id] = evt
                engine.threads[thread_id]["status"] = "running"

                # Step (b): stream initial live delta update
                await send_frame(
                    {
                        "type": "thread.stream",
                        "threadId": thread_id,
                        "event": {
                            "type": "assistant.delta",
                            "text": f"Streaming response for: {prompt_text}",
                        },
                    }
                )
                # Step (d): emit pending tool approval request and pause until remote client decides
                await send_frame(
                    {
                        "type": "thread.stream",
                        "threadId": thread_id,
                        "event": {
                            "type": "runtime_request.updated",
                            "runtimeRequest": {
                                "id": approval_id,
                                "kind": "approval",
                                "status": "pending",
                                "toolName": "run_shell_command",
                                "summary": "Execute verification command",
                            },
                        },
                    }
                )

                await evt.wait()
                decision = engine.approval_decisions.get(approval_id, "decline")
                engine.turn_resumed = True
                await send_frame(
                    {
                        "type": "thread.stream",
                        "threadId": thread_id,
                        "event": {
                            "type": "runtime_request.updated",
                            "runtimeRequest": {
                                "id": approval_id,
                                "kind": "approval",
                                "status": "resolved",
                                "decision": decision,
                            },
                        },
                    }
                )
                await send_frame(
                    {
                        "type": "thread.stream",
                        "threadId": thread_id,
                        "event": {
                            "type": "assistant.delta",
                            "text": f"Resumed after approval ({decision}): turn completed.",
                        },
                    }
                )
                engine.threads[thread_id]["status"] = "idle"
                engine.turn_completed = True
                await send_frame(
                    {
                        "type": "thread.stream",
                        "threadId": thread_id,
                        "event": {
                            "type": "turn.completed",
                            "requestId": req_id,
                            "status": "completed",
                        },
                    }
                )

            try:
                while True:
                    raw = await ws.receive_text()
                    msg = json.loads(raw)
                    method = msg.get("method")
                    req_id = str(msg.get("id") or "")
                    payload = msg.get("payload") or {}

                    if method == "orchestration.subscribeShell":
                        await send_frame(
                            {
                                "id": req_id,
                                "type": "shell.snapshot",
                                "threads": list(engine.threads.values()),
                            }
                        )
                    elif method == "orchestration.subscribeThread":
                        tid = str(payload.get("threadId") or "")
                        await send_frame(
                            {
                                "id": req_id,
                                "type": "thread.snapshot",
                                "thread": engine.threads.get(tid),
                            }
                        )
                    elif method == "orchestration.dispatchCommand":
                        cmd_type = payload.get("type")
                        tid = str(payload.get("threadId") or "")
                        if cmd_type == "message.dispatch":
                            await send_frame({"id": req_id, "type": "command.ack", "ok": True})
                            turn_tasks.append(
                                asyncio.create_task(
                                    run_remote_turn(tid, str(payload.get("text") or ""), req_id)
                                )
                            )
                        elif cmd_type == "runtime-request.respond":
                            approval_id = str(payload.get("requestId") or "")
                            decision = str(payload.get("decision") or "accept")
                            engine.approval_decisions[approval_id] = decision
                            evt = engine.approval_events.get(approval_id)
                            if evt is not None:
                                evt.set()
                            await send_frame({"id": req_id, "type": "command.ack", "ok": True})
                    elif method == "terminal.attach":
                        tid = str(payload.get("threadId") or "")
                        pty = engine.pty_sessions[tid]
                        assert pty["alive"] is True
                        pty["attach_count"] += 1
                        attached_pty_threads.add(tid)
                        await send_frame(
                            {
                                "id": req_id,
                                "type": "terminal.attached",
                                "threadId": tid,
                                "terminalId": pty["terminalId"],
                                "pid": pty["pid"],
                                "bufferedOutput": "".join(pty["buffer"]),
                            }
                        )
                    elif method == "terminal.write":
                        tid = str(payload.get("threadId") or "")
                        data = str(payload.get("data") or "")
                        pty = engine.pty_sessions[tid]
                        assert pty["alive"] is True
                        pty["received_inputs"].append(data)
                        # Simulate interactive shell response on the exact same live PTY
                        cleaned = data.strip()
                        emitted = (
                            f"{cleaned[5:]}\r\n" if cleaned.startswith("echo ") else f"exec:{cleaned}\r\n"
                        )
                        pty["buffer"].append(emitted)
                        await send_frame({"id": req_id, "type": "terminal.write.ack", "ok": True})
                        if tid in attached_pty_threads:
                            await send_frame(
                                {
                                    "type": "terminal.output",
                                    "threadId": tid,
                                    "terminalId": pty["terminalId"],
                                    "pid": pty["pid"],
                                    "data": emitted,
                                }
                            )
            except Exception:  # noqa: BLE001
                pass
            finally:
                for task in turn_tasks:
                    task.cancel()
                engine.active_sockets.get(session_id, set()).discard(ws)

        return app


async def _recv_until(ws: Any, predicate: Any, *, timeout: float = 8.0) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read JSON frames from a WebSocket until ``predicate(frame)`` matches."""
    seen: list[dict[str, Any]] = []
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"Timed out waiting for matching WS frame; saw={seen}")
        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        frame = json.loads(raw)
        seen.append(frame)
        if predicate(frame):
            return frame, seen


async def _run_remote_session_scenario(
    *,
    proxy_origin: str,
    pairing_credential: str,
    host_engine: _IsolatedHostEngine,
    mint_unused_grant_fn: Callable[[], Any],
    revoke_fn: Any,
) -> tuple[str, str, str, str]:
    """Execute steps (a)-(e) from the paired remote client's perspective through ``proxy_origin``.

    Before revoking, mints a fresh NEVER-USED WebSocket ticket and a fresh NEVER-USED pairing
    grant bound to the same device so callers can distinguish revocation of live unused
    credentials from single-use replay rejection.

    Returns ``(bearer_token, ws_ticket, unused_ws_ticket, unused_grant)``.
    """
    proxy_port = urlsplit(proxy_origin).port
    assert proxy_port is not None and proxy_port not in FORBIDDEN_PORTS

    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as http:
        # Exchange one-time pairing credential for a Bearer access token via local proxy
        tok_resp = await http.post(
            f"{proxy_origin}/oauth/token",
            json={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": pairing_credential,
            },
        )
        assert tok_resp.status_code == 200, tok_resp.text
        bearer_token = tok_resp.json()["access_token"]
        bearer_headers = {"Authorization": f"Bearer {bearer_token}"}

        # Verify authenticated session and cookie refusal boundary
        sess_resp = await http.get(f"{proxy_origin}/api/auth/session", headers=bearer_headers)
        assert sess_resp.status_code == 200 and sess_resp.json()["authenticated"] is True

        # (a) Existing host thread list is visible over HTTP shell snapshot
        shell_http = await http.get(f"{proxy_origin}/api/orchestration/shell", headers=bearer_headers)
        assert shell_http.status_code == 200, shell_http.text
        http_threads = shell_http.json()["threads"]
        assert any(
            t["id"] == host_engine.existing_thread_id and t["title"] == "Host Existing Dev Thread"
            for t in http_threads
        )

        # Mint single-use RPC WebSocket ticket via local proxy
        ticket_resp = await http.post(f"{proxy_origin}/api/auth/websocket-ticket/rpc", headers=bearer_headers)
        assert ticket_resp.status_code == 200, ticket_resp.text
        ws_ticket = ticket_resp.json()["ticket"]

    ws_url = f"ws://127.0.0.1:{proxy_port}/ws?wsTicket={ws_ticket}"
    ws = await websockets.connect(ws_url, proxy=None)
    try:
        # (a) Existing host thread list is visible over WS subscribeShell
        await ws.send(json.dumps({"id": "req-shell", "method": "orchestration.subscribeShell", "payload": {}}))
        shell_frame, _ = await _recv_until(ws, lambda f: f.get("type") == "shell.snapshot")
        assert any(
            t["id"] == host_engine.existing_thread_id and t["title"] == "Host Existing Dev Thread"
            for t in shell_frame["threads"]
        )

        # Subscribe to the existing thread
        await ws.send(
            json.dumps(
                {
                    "id": "req-sub-thread",
                    "method": "orchestration.subscribeThread",
                    "payload": {"threadId": host_engine.existing_thread_id},
                }
            )
        )
        thread_snap, _ = await _recv_until(ws, lambda f: f.get("type") == "thread.snapshot")
        assert thread_snap["thread"]["id"] == host_engine.existing_thread_id
        assert thread_snap["thread"]["messages"][0]["text"] == "Earlier local session message on host"

        # (b) Start a turn remotely and receive streaming updates
        await ws.send(
            json.dumps(
                {
                    "id": "req-start-turn",
                    "method": "orchestration.dispatchCommand",
                    "payload": {
                        "type": "message.dispatch",
                        "threadId": host_engine.existing_thread_id,
                        "text": "Run connect E2E check",
                    },
                }
            )
        )
        delta1, seen_b = await _recv_until(
            ws,
            lambda f: f.get("type") == "thread.stream" and f.get("event", {}).get("type") == "assistant.delta",
        )
        assert "Run connect E2E check" in delta1["event"]["text"]

        # Wait until the running turn pauses on the pending tool approval request
        pending_approval = next(
            (
                f
                for f in seen_b
                if f.get("type") == "thread.stream"
                and f.get("event", {}).get("type") == "runtime_request.updated"
                and f["event"]["runtimeRequest"]["status"] == "pending"
            ),
            None,
        )
        if pending_approval is None:
            pending_approval, _ = await _recv_until(
                ws,
                lambda f: f.get("type") == "thread.stream"
                and f.get("event", {}).get("type") == "runtime_request.updated"
                and f["event"]["runtimeRequest"]["status"] == "pending",
            )
        approval_id = pending_approval["event"]["runtimeRequest"]["id"]
        assert pending_approval["event"]["runtimeRequest"]["kind"] == "approval"
        assert host_engine.turn_resumed is False
        assert host_engine.turn_completed is False

        # (c) Re-attach to the already-live PTY on the SAME thread, receive existing output & send input
        await ws.send(
            json.dumps(
                {
                    "id": "req-pty-attach",
                    "method": "terminal.attach",
                    "payload": {"threadId": host_engine.existing_thread_id, "terminalId": "default"},
                }
            )
        )
        attached_frame, _ = await _recv_until(ws, lambda f: f.get("type") == "terminal.attached")
        assert attached_frame["pid"] == 4242
        assert "host-pty-boot$ ready" in attached_frame["bufferedOutput"]

        await ws.send(
            json.dumps(
                {
                    "id": "req-pty-write",
                    "method": "terminal.write",
                    "payload": {
                        "threadId": host_engine.existing_thread_id,
                        "terminalId": "default",
                        "data": "echo remote-pty-ok\r",
                    },
                }
            )
        )
        pty_out, _ = await _recv_until(ws, lambda f: f.get("type") == "terminal.output")
        assert pty_out["pid"] == 4242
        assert "remote-pty-ok" in pty_out["data"]
        assert host_engine.pty_sessions[host_engine.existing_thread_id]["received_inputs"] == [
            "echo remote-pty-ok\r"
        ]

        # (d) Handle pending tool approval remotely -> turn resumes and completes streaming
        await ws.send(
            json.dumps(
                {
                    "id": "req-approve",
                    "method": "orchestration.dispatchCommand",
                    "payload": {
                        "type": "runtime-request.respond",
                        "threadId": host_engine.existing_thread_id,
                        "requestId": approval_id,
                        "decision": "accept",
                    },
                }
            )
        )
        completed_frame, seen_d = await _recv_until(
            ws,
            lambda f: f.get("type") == "thread.stream" and f.get("event", {}).get("type") == "turn.completed",
        )
        assert completed_frame["event"]["status"] == "completed"
        assert host_engine.turn_resumed is True
        assert host_engine.turn_completed is True
        assert any(
            f.get("type") == "thread.stream"
            and f.get("event", {}).get("type") == "assistant.delta"
            and "Resumed after approval (accept)" in f["event"]["text"]
            for f in seen_d
        )

        # Before revoking, mint an UNUSED WebSocket ticket and an UNUSED pairing grant for the same device
        async with httpx.AsyncClient(timeout=10.0, trust_env=False) as http:
            unused_ticket_resp = await http.post(
                f"{proxy_origin}/api/auth/websocket-ticket/rpc",
                headers=bearer_headers,
            )
            assert unused_ticket_resp.status_code == 200, unused_ticket_resp.text
            unused_ws_ticket = unused_ticket_resp.json()["ticket"]
            assert unused_ws_ticket != ws_ticket
        unused_grant_info = await mint_unused_grant_fn()
        unused_grant = unused_grant_info["credential"]
        assert unused_grant != pairing_credential

        # (e) Revoke/unpair device while WebSocket is STILL OPEN -> live WS closes immediately
        await revoke_fn()
        with pytest.raises(ConnectionClosed):
            await asyncio.wait_for(ws.recv(), timeout=5.0)
    finally:
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass

    return bearer_token, ws_ticket, unused_ws_ticket, unused_grant


@pytest.mark.asyncio
async def test_e2e_connect_relay_remote_session_lifecycle_and_revocation(tmp_path, monkeypatch):
    """Full isolated Relay E2EE scenario: pair -> (a) threads -> (b) turn stream -> (c) live PTY -> (d) tool approval -> (e) revocation blocks reuse."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    shared_secret = "synthetic-connect-e2e-relay-fixture"
    tunnel_secret = "synthetic-tunnel-" + ("e" * 47)
    host_env_id = "env-connect-e2e-relay-001"

    relay_sock = _bind_loopback_socket()
    relay_port = int(relay_sock.getsockname()[1])
    relay_url = f"http://127.0.0.1:{relay_port}"
    relay_app = create_relay_app(
        RelayConfig(
            public_url=relay_url,
            auth_mode="shared_secret",
            data_dir=tmp_path / "relay-e2e-data",
            shared_secret=shared_secret,
        )
    )

    engine_sock = _bind_loopback_socket()
    engine_port = int(engine_sock.getsockname()[1])
    host_engine = _IsolatedHostEngine(
        environment_id=host_env_id,
        label="Host Workstation",
        expected_tunnel_secret=tunnel_secret,
    )

    async def host_connect_info() -> dict[str, Any]:
        return {
            "environmentId": host_env_id,
            "connectProtocolVersion": 1,
            "label": "Host Workstation",
            "directEndpoints": [],
            "linkedEnvironmentsEnabled": True,
            "directMode": "off",
        }

    async def host_mint_cred(
        label: str,
        role: str,
        ttl_seconds: int,
        *,
        device_thumbprint: str | None = None,
    ) -> dict[str, Any]:
        return host_engine.mint_pairing_credential(
            label=label,
            role=role,
            ttl_seconds=ttl_seconds,
            device_thumbprint=device_thumbprint,
        )

    async def host_revoke_client(identifier: str) -> bool:
        return await host_engine.revoke_device(identifier)

    host_bridge = LocalEngineBridge(
        engine_origin_provider=lambda: f"http://127.0.0.1:{engine_port}",
        tunnel_secret_provider=lambda: tunnel_secret,
        connect_info_fn=host_connect_info,
        mint_credential_fn=host_mint_cred,
        revoke_client_fn=host_revoke_client,
    )
    host_mgr = ConnectManager(connect_dir=tmp_path / "host-connect-e2e", engine=host_bridge)
    client_mgr = ConnectManager(connect_dir=tmp_path / "client-connect-e2e")

    with _LiveUvicorn(relay_app, sock=relay_sock), _LiveUvicorn(host_engine.app, sock=engine_sock):
        try:
            # 1. Host brings up isolated Relay outbound E2EE tunnel
            await host_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            await host_mgr.update_settings({"host_enabled": True, "device_name": "Host Workstation"})
            assert await host_mgr.host_runner.wait_connected(timeout=8.0) is True
            host_device_id = (await host_mgr.get_status())["this_device"]["device_id"]

            # 2. Remote client pairs with 6-character approval verification
            await client_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            await client_mgr.update_settings({"device_name": "Remote Laptop"})
            st_pending, pending = await client_mgr.connect_device(host_device_id)
            assert st_pending == 202 and pending["status"] == "approval_required"
            approvals = host_mgr.list_approvals()["approvals"]
            assert len(approvals) == 1
            assert approvals[0]["verification_code"] == pending["verification_code"]

            host_mgr.approve_request(approvals[0]["approval_id"])
            st_conn, connected = await client_mgr.connect_device(host_device_id)
            assert st_conn == 200 and connected["status"] == "connected"
            assert connected["transport"] == "relay_e2ee"
            proxy_origin = connected["proxy_origin"]
            pairing_cred = connected["credential"]

            # Confirm Relay SQLite storage never recorded the plaintext pairing credential
            relay_db_bytes = (tmp_path / "relay-e2e-data" / "relay.sqlite").read_bytes()
            assert pairing_cred.encode("utf-8") not in relay_db_bytes

            clients_before = host_mgr.list_clients()["clients"]
            assert len(clients_before) == 1
            client_jkt = clients_before[0]["client_jkt"]

            async def _mint_unused_relay_grant() -> dict[str, Any]:
                return host_engine.mint_pairing_credential(
                    label="Remote Laptop Unused Grant",
                    role="client",
                    ttl_seconds=120,
                    device_thumbprint=client_jkt,
                )

            async def _revoke_via_host() -> None:
                rev = await host_mgr.revoke_client(client_jkt)
                assert rev["ok"] is True
                assert rev["closed_sessions"] >= 1
                assert host_engine.revoked_calls
                assert host_engine.last_revocation_result == {
                    "revoked": True,
                    "revoked_grants": 1,
                    "revoked_sessions": 1,
                }

            bearer_token, ws_ticket, unused_ws_ticket, unused_grant = await _run_remote_session_scenario(
                proxy_origin=proxy_origin,
                pairing_credential=pairing_cred,
                host_engine=host_engine,
                mint_unused_grant_fn=_mint_unused_relay_grant,
                revoke_fn=_revoke_via_host,
            )

            # (e) Wait deterministically for the client proxy's Relay tunnel to observe closure (no fixed sleep)
            client_proxy = client_mgr._proxies.get(host_device_id)
            assert client_proxy is not None
            await _wait_until(
                lambda: client_proxy._relay_tunnel is None or not client_proxy._relay_tunnel.is_open,
                timeout=5.0,
            )

            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                # 1. Through the client's local proxy -> tunnel closed/rejected (502/503 or 401/403)
                r_proxy_shell = await http.get(
                    f"{proxy_origin}/api/orchestration/shell",
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                assert r_proxy_shell.status_code in (401, 403, 502, 503)

                # 2. Directly against Host Engine (with valid Mode 3 tunnel header) -> token & unused/used grants revoked!
                engine_headers = {
                    TUNNEL_HEADER: tunnel_secret,
                    "Authorization": f"Bearer {bearer_token}",
                }
                r_sess_after = await http.get(
                    f"http://127.0.0.1:{engine_port}/api/auth/session",
                    headers=engine_headers,
                )
                assert r_sess_after.status_code == 200
                assert r_sess_after.json()["authenticated"] is False

                r_shell_after = await http.get(
                    f"http://127.0.0.1:{engine_port}/api/orchestration/shell",
                    headers=engine_headers,
                )
                assert r_shell_after.status_code == 401

                r_ticket_after = await http.post(
                    f"http://127.0.0.1:{engine_port}/api/auth/websocket-ticket/rpc",
                    headers=engine_headers,
                )
                assert r_ticket_after.status_code == 401

                # Revocation blocks the NEVER-USED pairing grant bound to the revoked device
                r_unused_grant = await http.post(
                    f"http://127.0.0.1:{engine_port}/oauth/token",
                    headers={TUNNEL_HEADER: tunnel_secret},
                    json={"subject_token": unused_grant},
                )
                assert r_unused_grant.status_code == 401

                # Re-using the previously consumed pairing credential MUST also fail
                r_grant_reuse = await http.post(
                    f"http://127.0.0.1:{engine_port}/oauth/token",
                    headers={TUNNEL_HEADER: tunnel_secret},
                    json={"subject_token": pairing_cred},
                )
                assert r_grant_reuse.status_code == 401

            # Revocation blocks BOTH the NEVER-USED wsTicket AND the previously used wsTicket
            for blocked_ticket in (unused_ws_ticket, ws_ticket):
                with pytest.raises(Exception):
                    async with websockets.connect(
                        f"ws://127.0.0.1:{engine_port}/ws?wsTicket={blocked_ticket}",
                        additional_headers={TUNNEL_HEADER: tunnel_secret},
                        proxy=None,
                    ) as dead_ws:
                        await asyncio.wait_for(dead_ws.recv(), timeout=2.0)

            # Re-connecting via Relay requires fresh approval again
            st_reconn, reconn = await client_mgr.connect_device(host_device_id)
            assert st_reconn == 202 and reconn["status"] == "approval_required"
        finally:
            await client_mgr.stop()
            await host_mgr.stop()
            client_mgr.close()
            host_mgr.close()


@pytest.mark.asyncio
async def test_e2e_connect_direct_https_remote_session_lifecycle_and_revocation(
    tmp_path, monkeypatch, allow_network
):
    """Full isolated Direct HTTPS offline-pairing scenario verifying (a)-(e) over verified TLS + directProof."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    host_env_id = "env-connect-e2e-direct-002"
    direct_hostname = "direct-e2e.tail1234.ts.net"

    # Generate an isolated ephemeral self-signed TLS cert strictly inside tmp_path
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, direct_hostname)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(direct_hostname)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "direct-e2e-cert.pem"
    key_path = tmp_path / "direct-e2e-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    direct_ssl_ctx = ssl.create_default_context(cafile=str(cert_path))

    eng_sig_priv, eng_sig_pub = cp.generate_ed25519_keypair()
    eng_sig_pub_b64 = cp.ed25519_public_key_to_b64(eng_sig_pub)
    engine_sock = _bind_loopback_socket()
    engine_port = int(engine_sock.getsockname()[1])
    direct_origin = f"https://{direct_hostname}:{engine_port}"

    host_engine = _IsolatedHostEngine(
        environment_id=host_env_id,
        label="Direct HTTPS Host",
        expected_tunnel_secret=None,  # Mode 4 Direct HTTPS (no tunnel header)
        signing_priv=eng_sig_priv,
    )
    minted_thumbprint: list[str] = []

    async def host_connect_info() -> dict[str, Any]:
        return {
            "environmentId": host_env_id,
            "connectProtocolVersion": 1,
            "signingPublicKey": eng_sig_pub_b64,
            "label": "Direct HTTPS Host",
            "directEndpoints": [{"kind": "https", "httpsBaseUrl": direct_origin}],
            "directMode": "private",
        }

    async def host_mint_cred(
        label: str,
        role: str,
        ttl_seconds: int,
        *,
        device_thumbprint: str | None = None,
    ) -> dict[str, Any]:
        issued = host_engine.mint_pairing_credential(
            label=label,
            role=role,
            ttl_seconds=ttl_seconds,
            device_thumbprint=device_thumbprint,
        )
        minted_thumbprint.append(issued["clientId"])
        return issued

    host_bridge = LocalEngineBridge(
        connect_info_fn=host_connect_info,
        mint_credential_fn=host_mint_cred,
        direct_endpoints_provider=lambda: [direct_origin],
        direct_ssl_context=direct_ssl_ctx,
    )
    host_mgr = ConnectManager(
        connect_dir=tmp_path / "host-direct-e2e",
        engine=host_bridge,
        direct_ssl_context=direct_ssl_ctx,
    )
    client_mgr = ConnectManager(
        connect_dir=tmp_path / "client-direct-e2e",
        direct_probe_timeout_s=3.0,
        direct_ssl_context=direct_ssl_ctx,
    )

    loop = asyncio.get_running_loop()
    orig_getaddrinfo = loop.getaddrinfo

    async def _local_direct_getaddrinfo(host, port, *args, **kwargs):
        clean = str(host).lower()
        if clean == direct_hostname:
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", int(port)))]
        if clean in ("127.0.0.1", "localhost", "::1"):
            return await orig_getaddrinfo(host, port, *args, **kwargs)
        raise OSError(f"Isolated E2E test refuses non-loopback DNS lookup for {host!r}")

    with (
        _LiveUvicorn(
            host_engine.app,
            sock=engine_sock,
            ssl_certfile=str(cert_path),
            ssl_keyfile=str(key_path),
        ),
        monkeypatch.context() as mp,
    ):
        mp.setattr(loop, "getaddrinfo", _local_direct_getaddrinfo)
        mp.setattr(
            _SafeDirectTlsBackend,
            "_is_allowed_resolved_ip",
            staticmethod(lambda ip_str, *, host: ip_str == "127.0.0.1" and host == direct_hostname),
        )
        try:
            await host_mgr.update_settings({"direct_mode": "private", "device_name": "Direct HTTPS Host"})
            offer = await host_mgr.create_direct_pairing()
            assert offer["pairing_code"].startswith("nabla-pair://v1/")
            assert offer["endpoints"] == [direct_origin]

            redeemed = await client_mgr.redeem_direct_pairing(offer["pairing_code"])
            assert redeemed["status"] == "connected"
            assert redeemed["transport"] in ("direct_tailscale", "direct_lan")
            proxy_origin = redeemed["proxy_origin"]
            pairing_cred = redeemed["credential"]
            direct_device_id = redeemed["device_id"]

            async def _mint_unused_direct_grant() -> dict[str, Any]:
                assert minted_thumbprint
                return host_engine.mint_pairing_credential(
                    label="Direct HTTPS Unused Grant",
                    role="client",
                    ttl_seconds=120,
                    device_thumbprint=minted_thumbprint[0],
                )

            async def _revoke_direct_device() -> None:
                assert minted_thumbprint
                assert await host_engine.revoke_device(minted_thumbprint[0]) is True
                assert host_engine.last_revocation_result == {
                    "revoked": True,
                    "revoked_grants": 1,
                    "revoked_sessions": 1,
                }

            bearer_token, ws_ticket, unused_ws_ticket, unused_grant = await _run_remote_session_scenario(
                proxy_origin=proxy_origin,
                pairing_credential=pairing_cred,
                host_engine=host_engine,
                mint_unused_grant_fn=_mint_unused_direct_grant,
                revoke_fn=_revoke_direct_device,
            )

            # (e) Same Bearer token, unused grant, consumed grant, unused wsTicket, and used wsTicket
            # through the Direct HTTPS proxy MUST all be refused after revocation.
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                r_sess = await http.get(
                    f"{proxy_origin}/api/auth/session",
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                assert r_sess.status_code == 200
                assert r_sess.json()["authenticated"] is False

                r_shell = await http.get(
                    f"{proxy_origin}/api/orchestration/shell",
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                assert r_shell.status_code == 401

                r_ticket = await http.post(
                    f"{proxy_origin}/api/auth/websocket-ticket/rpc",
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                assert r_ticket.status_code == 401

                # Revocation blocks the NEVER-USED pairing grant through the Direct HTTPS proxy
                r_unused_grant = await http.post(
                    f"{proxy_origin}/oauth/token",
                    json={"subject_token": unused_grant},
                )
                assert r_unused_grant.status_code == 401

                # Re-using the previously consumed pairing credential is also blocked
                r_reuse = await http.post(
                    f"{proxy_origin}/oauth/token",
                    json={"subject_token": pairing_cred},
                )
                assert r_reuse.status_code == 401

            # Revocation blocks BOTH the NEVER-USED wsTicket AND the previously used wsTicket through the Direct proxy
            proxy_port = urlsplit(proxy_origin).port
            assert proxy_port is not None
            for blocked_ticket in (unused_ws_ticket, ws_ticket):
                with pytest.raises(Exception):
                    async with websockets.connect(
                        f"ws://127.0.0.1:{proxy_port}/ws?wsTicket={blocked_ticket}",
                        origin=None,
                        proxy=None,
                    ) as dead_ws:
                        await asyncio.wait_for(dead_ws.recv(), timeout=2.0)

            # Client disconnect cleanly tears down the direct proxy
            disc = await client_mgr.disconnect_device(direct_device_id)
            assert disc["ok"] is True
        finally:
            await client_mgr.stop()
            await host_mgr.stop()
            client_mgr.close()
            host_mgr.close()

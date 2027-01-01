"""Live Host WS registry, Mint request router, and blind E2EE tunnel frame switch."""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine, Mapping

from fastapi import WebSocket, WebSocketDisconnect

from backend import connect_hooks
from backend.connect_protocol import (
    ENGINE_MCP_CONCURRENCY,
    ENGINE_MCP_MAX_RESPONSE,
    ENGINE_MCP_TIMEOUT,
    GUEST_ACCOUNT_CONCURRENCY,
    GUEST_HOST_CONCURRENCY,
    GUEST_MAX_REPLY,
    GUEST_TIMEOUT,
    b64url_decode,
    b64url_encode,
    MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST,
    MAX_FRAME_BYTES,
    MAX_GLOBAL_ACTIVE_WS,
    MINT_TIMEOUT_S,
    ProtocolError,
    pack_session_frame,
    unpack_session_frame,
)


# 호스트의 연결 하나를 그 호스트의 모든 기기가 함께 쓴다(D815). 느린 기기에게 갈 것은 릴레이가 잠시 쥐고, 호스트의 연결은 멈추지 않고 읽는다.
CLIENT_PAUSE_BYTES = 1024 * 1024  # 이만큼 밀리면 호스트에 그 세션만 쉬라고 한다
CLIENT_RESUME_BYTES = 256 * 1024
CLIENT_MAX_BYTES = 8 * 1024 * 1024  # 쉬라는 말을 모르는 옛 호스트가 여기까지 채우면 그때는 호스트를 세우고 기다린다
MAX_WAITING_BYTES = 96 * 1024 * 1024  # 모든 세션을 더한 것. 이 서버의 메모리는 512MB 로 묶여 있다
PIECE_BYTES = 64  # 기다리는 조각 하나가 제 바이트 말고 더 차지하는 메모리. 세지 않으면 두 바이트짜리 조각이 한도 안에서 그 28배를 차지한다
CLIENT_STALL_S = 10.0  # 그동안 한 조각도 받아 가지 않은 기기는 놓는다. uvicorn 이 호스트의 pong 을 기다리는 20초보다 짧아야 한다
CLIENT_GONE_S = 60.0  # 조각 하나를 이만큼 받아 가지 않으면 떠난 기기로 본다. uvicorn 은 소켓이 빌 때까지 기다리느라 이 끊김을 알려 주지 않는다
CLOSE_WAIT_S = 2.0  # 잠든 상대는 닫자는 말도 받지 않는다
HOOK_WINDOW = 4  # PC 가 아직 받았다고 하지 않은 webhook 본문의 조각(40 KiB). 느린 회선의 채팅은 이만큼만 뒤에서 기다린다


def _held(payload: bytes) -> int:
    """What one waiting piece takes in memory."""
    return len(payload) + PIECE_BYTES


class BrokerError(Exception):
    """Base error raised by RelayBroker."""


class HostOfflineError(BrokerError):
    """Raised when the target Host device has no active outbound WS tunnel."""


class MintTimeoutError(BrokerError):
    """Raised when the Host does not reply to a mint_request within MINT_TIMEOUT_S."""


class HostUnsupportedError(BrokerError):
    """Raised when the Host runs a version that does not take guests."""


class SessionLimitError(BrokerError):
    """Raised when MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST is reached."""


class FrameTooLargeError(BrokerError):
    """Raised when a tunnel binary frame exceeds MAX_FRAME_BYTES."""


@dataclass
class ClientSession:
    session_uuid: bytes
    host_device_id: str
    owner_user_id: str
    client_jkt: str
    websocket: WebSocket
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    created_at: float = field(default_factory=time.monotonic)
    last_activity_at: float = field(default_factory=time.monotonic)
    closed: bool = False
    ended: bool = field(default=False, init=False)  # the Host closed it, and the Client hears why once it took its outbox
    outbox: deque[bytes] = field(default_factory=deque, init=False, repr=False)  # from the Host, not taken by the Client yet
    waiting_bytes: int = field(default=0, init=False)
    dropped: bool = field(default=False, init=False)
    paused: bool = field(default=False, init=False)
    told_paused: bool = field(default=False, init=False)  # what the Host was told last
    taken: asyncio.Event = field(default_factory=asyncio.Event, init=False, repr=False)
    writer: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _close_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)

    @property
    def session_id(self) -> str:
        return self.session_uuid.hex()

    async def send_bytes(self, payload: bytes) -> None:
        async with self.send_lock:
            await self.websocket.send_bytes(payload)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed:
            return
        if self._close_task is None:
            async def _run_close() -> None:
                try:
                    async with self.send_lock:
                        if self.closed:
                            return
                        await self.websocket.close(code=code, reason=reason)
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    self.closed = True

            self._close_task = asyncio.create_task(_run_close())
        await asyncio.shield(self._close_task)


@dataclass
class PendingEngineMcp:
    result: asyncio.Future[dict[str, Any]]
    body: bytearray = field(default_factory=bytearray)


@dataclass
class PendingGuest(PendingEngineMcp):
    account: str = ""


@dataclass
class HostConnection:
    device_id: str
    owner_user_id: str
    websocket: WebSocket
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    connected_at: float = field(default_factory=time.monotonic)
    last_heartbeat_at: float = field(default_factory=time.monotonic)
    last_seen_at: int = field(default_factory=lambda: int(time.time()), init=False)
    sessions: dict[bytes, ClientSession] = field(default_factory=dict)
    engine_issuer: str | None = None
    pending_mcp: dict[str, PendingEngineMcp] = field(default_factory=dict)
    guests: bool = False
    pending_guests: dict[str, PendingGuest] = field(default_factory=dict)
    hooks: bool = False
    pending_hooks: dict[str, asyncio.Future[str]] = field(default_factory=dict)
    hook_slots: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(connect_hooks.HOST_CONCURRENCY), init=False, repr=False)
    hook_window: asyncio.BoundedSemaphore = field(default_factory=lambda: asyncio.BoundedSemaphore(HOOK_WINDOW), init=False, repr=False)
    big_hook: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)  # one at a time: side by side on a slow line, all would be late and small ones would find no slot
    ready: bool = True  # False until `greet` - a Host drops a connection whose first message is not hello_ok
    _queued_before_greet: list[dict[str, Any]] = field(default_factory=list, init=False, repr=False)
    closed: bool = False
    _close_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)

    @property
    def is_open(self) -> bool:
        return not self.closed and self._close_task is None

    async def greet(self, hello_ok: dict[str, Any]) -> None:
        """Tell the Host it is connected. Requests are taken from here on and wait for the lock, so they arrive after it."""
        async with self.send_lock:
            self.ready = True
            queued = list(self._queued_before_greet)
            self._queued_before_greet.clear()
            await self.websocket.send_json(hello_ok)
            for notice in queued:
                await self.websocket.send_json(notice)

    def fail_engine_requests(self) -> None:
        for pending in (*self.pending_mcp.values(), *self.pending_guests.values()):
            if not pending.result.done():
                pending.result.set_exception(HostOfflineError("host disconnected"))
        for hook in self.pending_hooks.values():
            if not hook.done():
                hook.set_result("offline")
            self.hook_got()  # nobody waits for a Host that is gone
        self.pending_mcp.clear()
        self.pending_guests.clear()
        self.pending_hooks.clear()

    def hook_got(self) -> None:
        """A piece of a webhook's body has arrived at the Host, so another one may go."""
        with contextlib.suppress(ValueError):  # said more often than there were pieces
            self.hook_window.release()

    async def send_json(self, payload: dict[str, Any]) -> None:
        async with self.send_lock:
            await self.websocket.send_json(payload)

    async def send_bytes(self, raw: bytes) -> None:
        async with self.send_lock:
            await self.websocket.send_bytes(raw)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed:
            return
        if self._close_task is None:
            async def _run_close() -> None:
                try:
                    async with self.send_lock:
                        if self.closed:
                            return
                        await self.websocket.close(code=code, reason=reason)
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    self.closed = True

            self._close_task = asyncio.create_task(_run_close())
        await asyncio.shield(self._close_task)


@dataclass
class PendingMint:
    req_id: str
    host_device_id: str
    owner_user_id: str
    future: asyncio.Future[dict[str, Any]]


class RelayBroker:
    """In-memory blind switch coordinating Host WS connections, mint RPCs, and E2EE sessions."""

    def __init__(
        self, *, max_global_active_ws: int = MAX_GLOBAL_ACTIVE_WS,
        on_heartbeat: Callable[[str, int], None] | None = None,
    ) -> None:
        self._on_heartbeat = on_heartbeat
        self._lock = asyncio.Lock()
        self._hosts: dict[str, HostConnection] = {}
        self._pending_mints: dict[str, PendingMint] = {}
        self._cleanup_tasks: set[asyncio.Task[Any]] = set()
        self.waiting_bytes = 0
        self.max_global_active_ws = max(1, int(max_global_active_ws))

    def _spawn_cleanup(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return

        async def _guarded() -> None:
            try:
                await coro
            except Exception:  # noqa: BLE001
                pass

        self._keep(loop.create_task(_guarded()))

    def _keep(self, task: asyncio.Task[Any]) -> asyncio.Task[Any]:
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)
        return task

    async def _close_together(self, closes: list[Coroutine[Any, Any, None]]) -> None:
        """Close them all at once and wait a moment. One that sleeps does not take the close, and nobody else waits for it."""
        if closes:
            await asyncio.wait([self._keep(asyncio.create_task(close)) for close in closes], timeout=CLOSE_WAIT_S)

    async def _finish_host_replacement_cleanup(
        self,
        stale_sessions: list[ClientSession],
        old_conn: HostConnection | None,
    ) -> None:
        closes = [self._close_after_outbox(sess, 1001, "host_reconnected") for sess in stale_sessions]
        if old_conn is not None:
            closes.append(old_conn.close(code=1001, reason="replaced_by_new_connection"))
        await self._close_together(closes)

    async def _notify_host_session_close_best_effort(
        self,
        conn: HostConnection,
        session_id: str,
        reason: str,
    ) -> None:
        if conn.closed:
            return
        try:
            await conn.send_json(
                {
                    "type": "session_close",
                    "session_id": session_id,
                    "reason": reason,
                }
            )
        except Exception:  # noqa: BLE001
            pass

    def _total_active_ws_locked(self) -> int:
        return len(self._hosts) + sum(len(h.sessions) for h in self._hosts.values())

    @property
    def active_ws_count(self) -> int:
        return self._total_active_ws_locked()

    def is_online(self, device_id: str) -> bool:
        conn = self._hosts.get(device_id)
        return conn is not None and conn.is_open

    def is_current_host(self, conn: HostConnection) -> bool:
        return self._hosts.get(conn.device_id) is conn and conn.is_open

    def _reachable_locked(self, device_id: str) -> HostConnection | None:
        conn = self._hosts.get(device_id)
        return conn if conn is not None and conn.ready else None

    async def register_host(
        self,
        *,
        device_id: str,
        owner_user_id: str,
        websocket: WebSocket,
        engine_issuer: str | None = None,
        guests: bool = False,
        hooks: bool = False,
        ready: bool = True,
    ) -> HostConnection:
        """With `ready=False` nobody reaches the Host until `greet`."""
        conn = HostConnection(
            engine_issuer=engine_issuer,
            guests=guests,
            hooks=hooks,
            ready=ready,
            device_id=device_id,
            owner_user_id=owner_user_id,
            websocket=websocket,
        )
        old_conn: HostConnection | None = None
        stale_sessions: list[ClientSession] = []
        stale_mints: list[PendingMint] = []

        async with self._lock:
            old_conn = self._hosts.get(device_id)
            if old_conn is None and self._total_active_ws_locked() >= self.max_global_active_ws:
                raise SessionLimitError("relay reached MAX_GLOBAL_ACTIVE_WS")
            if old_conn is not None:
                old_conn.fail_engine_requests()
                stale_sessions = list(old_conn.sessions.values())
                old_conn.sessions.clear()
                stale_mints = [m for m in self._pending_mints.values() if m.host_device_id == device_id]
                for m in stale_mints:
                    self._pending_mints.pop(m.req_id, None)
            self._hosts[device_id] = conn

        try:
            for m in stale_mints:
                if not m.future.done():
                    m.future.set_exception(HostOfflineError("host reconnected"))
            await self._finish_host_replacement_cleanup(stale_sessions, old_conn)
        except BaseException:
            # Synchronously roll back the newly inserted host slot by object identity so
            # cancellation during old-host/session teardown can NEVER leak active_ws_count,
            # and ensure evicted old_conn + stale_sessions finish closing cleanly in the background.
            if self._hosts.get(device_id) is conn:
                del self._hosts[device_id]
                conn.fail_engine_requests()
                orphan_sessions = list(conn.sessions.values())
                conn.sessions.clear()
                orphan_mints = [m for m in self._pending_mints.values() if m.host_device_id == device_id]
                for m in orphan_mints:
                    self._pending_mints.pop(m.req_id, None)
                    if not m.future.done():
                        m.future.set_exception(HostOfflineError("host registration cancelled"))
                for orphan in orphan_sessions:
                    self._spawn_cleanup(orphan.close(code=1001, reason="host_disconnected"))
            unclosed_stale = [s for s in stale_sessions if not s.closed]
            if unclosed_stale or (old_conn is not None and not old_conn.closed):
                self._spawn_cleanup(self._finish_host_replacement_cleanup(unclosed_stale, old_conn))
            raise
        return conn

    async def unregister_host(self, device_id: str, conn: HostConnection) -> None:
        sessions_to_close: list[ClientSession] = []
        mints_to_fail: list[PendingMint] = []
        async with self._lock:
            if self._hosts.get(device_id) is not conn:
                return
            del self._hosts[device_id]
            conn.fail_engine_requests()
            sessions_to_close = list(conn.sessions.values())
            conn.sessions.clear()
            mints_to_fail = [m for m in self._pending_mints.values() if m.host_device_id == device_id]
            for m in mints_to_fail:
                self._pending_mints.pop(m.req_id, None)

        for m in mints_to_fail:
            if not m.future.done():
                m.future.set_exception(HostOfflineError("host disconnected"))
        await self._close_together([self._close_after_outbox(sess, 1001, "host_disconnected") for sess in sessions_to_close])

    async def disconnect_device(self, device_id: str, *, reason: str = "device_deleted") -> None:
        conn: HostConnection | None = None
        sessions_to_close: list[ClientSession] = []
        mints_to_fail: list[PendingMint] = []
        async with self._lock:
            conn = self._hosts.pop(device_id, None)
            if conn is not None:
                conn.fail_engine_requests()
                sessions_to_close = list(conn.sessions.values())
                conn.sessions.clear()
            mints_to_fail = [m for m in self._pending_mints.values() if m.host_device_id == device_id]
            for m in mints_to_fail:
                self._pending_mints.pop(m.req_id, None)

        for m in mints_to_fail:
            if not m.future.done():
                m.future.set_exception(HostOfflineError(reason))
        closes = [sess.close(code=1001, reason=reason) for sess in sessions_to_close]
        if conn is not None:
            closes.append(conn.close(code=1001, reason=reason))
        await self._close_together(closes)

    async def _deliver_device_removed(self, conn: HostConnection, payload: dict[str, Any]) -> None:
        """Send one device_removed notice without letting a slow or failing peer delay delete (D924)."""
        if not self.is_current_host(conn):
            return
        try:
            async with asyncio.timeout(CLOSE_WAIT_S):
                await conn.send_json(payload)
        except Exception:  # noqa: BLE001
            pass

    def notify_device_removed(self, owner_user_id: str, device_id: str, removed_at: int) -> None:
        """Notify other connected computers of this owner that `device_id` was removed (D924)."""
        payload = {"type": "device_removed", "device_id": device_id, "removed_at": int(removed_at)}
        for conn in list(self._hosts.values()):
            if conn.owner_user_id != owner_user_id or conn.device_id == device_id or not conn.is_open:
                continue
            if not conn.ready:
                conn._queued_before_greet.append(payload)
            else:
                self._spawn_cleanup(self._deliver_device_removed(conn, payload))

    async def request_engine_mcp(
        self, *, device_id: str, owner: str, issuer: str, operation: str,
        headers: dict[str, str], body: str,
    ) -> dict[str, Any]:
        req_id = secrets.token_urlsafe(18)
        pending = PendingEngineMcp(asyncio.get_running_loop().create_future())
        async with self._lock:
            conn = self._reachable_locked(device_id)
            if (conn is None or conn.closed or conn.owner_user_id != owner
                    or not conn.engine_issuer or conn.engine_issuer != issuer):
                raise HostOfflineError("engine unavailable")
            if len(conn.pending_mcp) >= ENGINE_MCP_CONCURRENCY:
                raise SessionLimitError("engine busy")
            conn.pending_mcp[req_id] = pending
        try:
            async with asyncio.timeout(ENGINE_MCP_TIMEOUT):
                await conn.send_json({
                    "type": "engine_mcp", "req_id": req_id, "issuer": issuer, "owner": owner,
                    "operation": operation, "headers": headers, "body": body,
                })
                return await pending.result
        except TimeoutError:
            raise
        except (OSError, RuntimeError) as exc:
            raise HostOfflineError("engine unavailable") from exc
        finally:
            conn.pending_mcp.pop(req_id, None)

    async def request_guest(self, *, device_id: str, account: str, op: str, body: str, proof: str = "") -> dict[str, Any]:
        """초대받은 사람의 봉한 요청 하나를 호스트에 건네고 봉한 답을 받는다(D780). 내용은 읽지 못한다."""
        req_id = secrets.token_urlsafe(18)
        pending = PendingGuest(asyncio.get_running_loop().create_future(), account=account)
        async with self._lock:
            conn = self._reachable_locked(device_id)
            if conn is None or conn.closed:
                raise HostOfflineError("host is offline")
            if not conn.guests:
                raise HostUnsupportedError("host does not take guests")
            mine = sum(1 for other in conn.pending_guests.values() if other.account == account)
            if len(conn.pending_guests) >= GUEST_HOST_CONCURRENCY or mine >= GUEST_ACCOUNT_CONCURRENCY:
                raise SessionLimitError("host is busy")
            conn.pending_guests[req_id] = pending
        try:
            async with asyncio.timeout(GUEST_TIMEOUT):
                await conn.send_json({"type": "guest", "req_id": req_id, "op": op, "body": body, "proof": proof})
                return await pending.result
        except (OSError, RuntimeError) as exc:
            raise HostOfflineError("host is offline") from exc
        finally:
            conn.pending_guests.pop(req_id, None)
            if (pending.result.cancelled() or not pending.result.done()) and conn.is_open:
                # 기다리는 사람이 없어졌다. 호스트도 그 일을 그만둔다.
                self._spawn_cleanup(conn.send_json({"type": "guest_cancel", "req_id": req_id}))

    def hooks_closed(self, device_id: str) -> str | None:
        """이 PC 에 바깥 서비스의 요청을 건넬 수 없는 까닭(D824). 건넬 수 있으면 None."""
        conn = self._reachable_locked(device_id)
        if conn is None or not conn.is_open:
            return "offline"
        return None if conn.hooks else "outdated"

    async def request_hook(self, device_id: str, request: Mapping[str, Any], body: bytes | bytearray) -> str:
        """바깥 서비스의 요청 하나를 PC 에 건네고 어떻게 됐는지 낱말 하나를 받는다(D824). `request` 는 토큰 · 메서드 · 질의 · 머리글이다.

        한꺼번에 온 것은 제 시간 안에서 차례를 기다린다 - 거절당한 요청을 다시 보내지 않는 서비스가 많다.
        """
        if closed := self.hooks_closed(device_id):
            return closed
        conn, req_id = self._hosts[device_id], secrets.token_urlsafe(18)
        answer: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        one_big = conn.big_hook if len(body) > HOOK_WINDOW * connect_hooks.CHUNK else contextlib.nullcontext()
        handed = False
        try:
            async with asyncio.timeout(connect_hooks.RELAY_TIMEOUT), one_big, conn.hook_slots:
                if not self.is_current_host(conn):
                    return "offline"
                conn.pending_hooks[req_id] = answer
                handed = True
                await conn.send_json({"type": "hook", "req_id": req_id, **request, "size": len(body)})
                for start in range(0, len(body), connect_hooks.CHUNK):
                    await conn.hook_window.acquire()
                    if answer.done():
                        conn.hook_got()
                        break
                    # 자리를 얻은 조각은 부른 쪽이 떠나도 나간다. PC 가 받았다고 해야 그 자리가 다시 빈다
                    self._spawn_cleanup(conn.send_json({"type": "hook_body", "req_id": req_id, "chunk": b64url_encode(body[start:start + connect_hooks.CHUNK])}))
                return await answer
        except TimeoutError:
            return "timeout" if handed else "busy"
        except (OSError, RuntimeError, WebSocketDisconnect):
            return "offline"
        finally:
            conn.pending_hooks.pop(req_id, None)
            if handed and (answer.cancelled() or not answer.done()) and conn.is_open:
                self._spawn_cleanup(conn.send_json({"type": "hook_cancel", "req_id": req_id}))

    async def request_mint(
        self,
        *,
        host_device_id: str,
        owner_user_id: str,
        mint_assertion_jwt: str,
        timeout_s: float = MINT_TIMEOUT_S,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        req_id = secrets.token_urlsafe(18)
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()

        async with self._lock:
            conn = self._reachable_locked(host_device_id)
            if conn is None or conn.owner_user_id != owner_user_id:
                raise HostOfflineError("host is offline")
            self._pending_mints[req_id] = PendingMint(
                req_id=req_id,
                host_device_id=host_device_id,
                owner_user_id=owner_user_id,
                future=fut,
            )

        try:
            await conn.send_json(
                {
                    "type": "mint_request",
                    "req_id": req_id,
                    "assertion": mint_assertion_jwt,
                }
            )
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError as exc:
            raise MintTimeoutError("host did not respond to mint request in time") from exc
        except HostOfflineError:
            raise
        except Exception as exc:
            raise HostOfflineError("failed to deliver mint request to host") from exc
        finally:
            self._pending_mints.pop(req_id, None)
            if fut.cancelled() or not fut.done():
                # Nobody waits for the answer any more, so the Host can stop working on it.
                self._spawn_cleanup(conn.send_json({"type": "mint_cancel", "req_id": req_id}))

    async def handle_host_json(self, conn: HostConnection, message: dict[str, Any]) -> None:
        msg_type = message.get("type")
        if msg_type == "guest_reply":
            req_id = message.get("req_id")
            guest = conn.pending_guests.get(req_id) if isinstance(req_id, str) else None
            if guest is None or guest.result.done() or self._hosts.get(conn.device_id) is not conn:
                return
            if "chunk" in message:
                try:
                    chunk = b64url_decode(message["chunk"])
                    if not chunk or len(guest.body) + len(chunk) > GUEST_MAX_REPLY:
                        raise ValueError("Invalid reply size")
                    guest.body.extend(chunk)
                except (TypeError, ValueError):
                    guest.result.set_result({"status": 502, "error": "invalid_host_reply"})
            else:
                guest.result.set_result({"status": message.get("status"), "error": message.get("error"), "body": bytes(guest.body)})
            return
        if msg_type == "hook_got":
            conn.hook_got()
            return
        if msg_type == "hook_reply":
            req_id, outcome = message.get("req_id"), message.get("outcome")
            answer = conn.pending_hooks.get(req_id) if isinstance(req_id, str) else None
            if answer is not None and not answer.done():
                answer.set_result(outcome if isinstance(outcome, str) and outcome in connect_hooks.OUTCOMES else "unknown_answer")
            return
        if msg_type == "engine_mcp_reply":
            # 대기열은 인증된 소켓별로 분리한다. 같은 기기가 다시 연결돼도 이전 응답은 버린다.
            req_id = message.get("req_id")
            if not isinstance(req_id, str) or self._hosts.get(conn.device_id) is not conn:
                return
            pending = conn.pending_mcp.get(req_id)
            if not pending or pending.result.done():
                return
            if "chunk" in message:
                try:
                    chunk = b64url_decode(message["chunk"])
                    if not chunk or len(pending.body) + len(chunk) > ENGINE_MCP_MAX_RESPONSE:
                        raise ValueError("Invalid response size")
                    pending.body.extend(chunk)
                except (TypeError, ValueError):
                    pending.result.set_result({"status": 502})
            else:
                pending.result.set_result({
                    "status": message.get("status"), "body": bytes(pending.body),
                    "sse": message.get("sse") is True, "session": message.get("session"),
                })
            return
        if msg_type in ("heartbeat", "ping"):
            if not self.is_current_host(conn):
                return
            conn.last_heartbeat_at = time.monotonic()
            # 호스트가 보낸 시각은 쓰지 않는다. 같은 초의 ping은 한 번만 기록한다.
            now = int(time.time())
            if now > conn.last_seen_at:
                conn.last_seen_at = now
                if self._on_heartbeat is not None:
                    await asyncio.to_thread(self._on_heartbeat, conn.device_id, now)
            if self.is_current_host(conn):
                ack: dict[str, Any] = {"type": "heartbeat_ack", "ts": now}
                hb_id = message.get("id")
                if type(hb_id) is int and hb_id > 0:
                    ack["id"] = hb_id
                await conn.send_json(ack)
            return

        if msg_type == "mint_response":
            req_id = message.get("req_id")
            if not isinstance(req_id, str) or not req_id:
                return
            async with self._lock:
                pending = self._pending_mints.pop(req_id, None)
            if pending is not None and pending.host_device_id == conn.device_id and not pending.future.done():
                pending.future.set_result(message)
            else:
                # Nobody waits for it any more. The Host has to hear that before its next heartbeat is answered:
                # it takes that answer as proof that the credential arrived, and would keep it.
                await conn.send_json({"type": "mint_cancel", "req_id": req_id})
            return

        if msg_type == "session_close":
            session_id = message.get("session_id")
            reason = str(message.get("reason") or "host_closed")[:80]
            if not isinstance(session_id, str) or len(session_id) != 32:
                return
            try:
                session_uuid = bytes.fromhex(session_id)
            except ValueError:
                return
            async with self._lock:
                sess = conn.sessions.pop(session_uuid, None)
                if sess is not None:
                    sess.ended = True
            if sess is not None:
                self._spawn_cleanup(self._close_after_outbox(sess, 1000, reason))

    async def _close_after_outbox(self, sess: ClientSession, code: int, reason: str) -> None:
        """What the Host sent before it closed still goes out."""
        if sess.writer is not None:
            await asyncio.wait([sess.writer], timeout=CLIENT_STALL_S)
        self._drop_outbox(sess)
        await sess.close(code=code, reason=reason)

    def _drop_outbox(self, sess: ClientSession) -> None:
        sess.dropped = True
        sess.outbox.clear()
        self.waiting_bytes -= sess.waiting_bytes
        sess.waiting_bytes = 0

    async def _write_outbox(self, conn: HostConnection, sess: ClientSession) -> None:
        """Hand the Client what waits for it. Only this Client waits for its own line."""
        try:
            while sess.outbox:
                payload = sess.outbox.popleft()
                async with asyncio.timeout(CLIENT_GONE_S):
                    await sess.send_bytes(payload)
                if sess.dropped:
                    return
                sess.waiting_bytes -= _held(payload)
                self.waiting_bytes -= _held(payload)
                sess.taken.set()
                if sess.paused and sess.waiting_bytes <= CLIENT_RESUME_BYTES:
                    self._set_paused(conn, sess, False)
        except Exception as exc:  # noqa: BLE001
            self._drop_outbox(sess)
            reason = "client_stalled" if isinstance(exc, TimeoutError) else "client_send_failed"
            self._spawn_cleanup(self.close_client_session(sess, notify_host=True, reason=reason))
        finally:
            sess.taken.set()

    def _set_paused(self, conn: HostConnection, sess: ClientSession, paused: bool) -> None:
        """Ask the Host to hold this session's streams back, or to go on. A Host that does not know the message ignores it."""
        sess.paused = paused

        async def _tell() -> None:
            async with conn.send_lock:
                if sess.told_paused == sess.paused or conn.sessions.get(sess.session_uuid) is not sess:
                    return
                sess.told_paused = sess.paused
                await conn.websocket.send_json(
                    {"type": "session_flow", "session_id": sess.session_id, "paused": sess.told_paused}
                )

        self._spawn_cleanup(_tell())

    async def _has_room(self, sess: ClientSession) -> bool:
        """False when this Client takes nothing. Up to here the Host's line stands still, so this is the last resort."""
        while sess.outbox and (sess.waiting_bytes >= CLIENT_MAX_BYTES or self.waiting_bytes >= MAX_WAITING_BYTES):
            sess.taken.clear()
            try:
                await asyncio.wait_for(sess.taken.wait(), timeout=CLIENT_STALL_S)
            except asyncio.TimeoutError:
                return False
        return True

    async def handle_host_binary(self, conn: HostConnection, raw: bytes) -> None:
        """Blindly forward ``[16B session_uuid][opaque E2EE payload]`` to Client WS."""
        try:
            session_uuid, payload = unpack_session_frame(raw)
        except ProtocolError as exc:
            if exc.code == "frame_too_large" and len(raw) >= 16:
                bad_uuid = raw[:16]
                async with self._lock:
                    sess = conn.sessions.pop(bad_uuid, None)
                if sess is not None:
                    await sess.close(code=1009, reason="frame_too_large")
                try:
                    await conn.send_json(
                        {
                            "type": "session_close",
                            "session_id": bad_uuid.hex(),
                            "reason": "frame_too_large",
                        }
                    )
                except Exception:  # noqa: BLE001
                    pass
                return
            raise FrameTooLargeError(str(exc)) from exc

        async with self._lock:
            sess = conn.sessions.get(session_uuid)
        if sess is None or sess.closed or sess.dropped:
            return
        sess.last_activity_at = time.monotonic()
        if not await self._has_room(sess):
            self._drop_outbox(sess)
            self._spawn_cleanup(self.close_client_session(sess, notify_host=True, reason="client_stalled"))
            return
        sess.outbox.append(payload)
        sess.waiting_bytes += _held(payload)
        self.waiting_bytes += _held(payload)
        if sess.writer is None or sess.writer.done():
            sess.writer = self._keep(asyncio.create_task(self._write_outbox(conn, sess)))
        if not sess.paused and sess.waiting_bytes >= CLIENT_PAUSE_BYTES:
            self._set_paused(conn, sess, True)

    async def open_client_session(
        self,
        *,
        host_device_id: str,
        owner_user_id: str,
        client_jkt: str,
        websocket: WebSocket,
    ) -> ClientSession:
        session_uuid = uuid.uuid4().bytes
        session = ClientSession(
            session_uuid=session_uuid,
            host_device_id=host_device_id,
            owner_user_id=owner_user_id,
            client_jkt=client_jkt,
            websocket=websocket,
        )
        async with self._lock:
            if self._total_active_ws_locked() >= self.max_global_active_ws:
                raise SessionLimitError("relay reached MAX_GLOBAL_ACTIVE_WS")
            conn = self._reachable_locked(host_device_id)
            if conn is None or conn.owner_user_id != owner_user_id:
                raise HostOfflineError("host is offline")
            if len(conn.sessions) >= MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST:
                raise SessionLimitError("host reached MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST")
            conn.sessions[session_uuid] = session

        try:
            await conn.send_json(
                {
                    "type": "session_open",
                    "session_id": session.session_id,
                    "client_jkt": client_jkt,
                }
            )
        except BaseException as exc:
            # Synchronously remove the inserted client slot by object identity on any failure
            # or task cancellation so active_ws_count and conn.sessions can never leak, and
            # notify the Host to release its session slot if session_open may have been sent.
            if conn.sessions.get(session_uuid) is session:
                del conn.sessions[session_uuid]
            if not conn.closed:
                self._spawn_cleanup(
                    self._notify_host_session_close_best_effort(
                        conn,
                        session.session_id,
                        "open_cancelled" if isinstance(exc, asyncio.CancelledError) else "open_failed",
                    )
                )
            if isinstance(exc, Exception):
                raise HostOfflineError("failed to notify host of session open") from exc
            raise
        return session

    async def forward_client_binary(self, session: ClientSession, payload: bytes) -> None:
        """Blindly wrap and forward opaque E2EE payload from Client WS to Host WS."""
        if len(payload) > MAX_FRAME_BYTES:
            raise FrameTooLargeError("client frame exceeds MAX_FRAME_BYTES")
        async with self._lock:
            if session.ended:
                return  # Nobody is left to read it. Calling the Host offline would close the session before it says why it did.
            conn = self._hosts.get(session.host_device_id)
            if conn is None or conn.sessions.get(session.session_uuid) is not session:
                raise HostOfflineError("host tunnel closed")
        session.last_activity_at = time.monotonic()
        framed = pack_session_frame(session.session_uuid, payload)
        try:
            await conn.send_bytes(framed)
        except Exception as exc:
            raise HostOfflineError("failed to forward frame to host") from exc

    async def close_client_session(
        self,
        session: ClientSession,
        *,
        notify_host: bool = True,
        reason: str = "client_closed",
    ) -> None:
        conn: HostConnection | None = None
        removed = False
        async with self._lock:
            conn = self._hosts.get(session.host_device_id)
            if conn is not None and conn.sessions.get(session.session_uuid) is session:
                del conn.sessions[session.session_uuid]
                removed = True
        self._drop_outbox(session)
        if notify_host and removed and conn is not None:
            # 잠든 기기는 닫자는 말을 받지 않는다. 그것을 기다리는 동안 호스트가 헛일을 하지 않게 먼저 알린다.
            self._spawn_cleanup(self._notify_host_session_close_best_effort(conn, session.session_id, reason))
        await session.close(code=1000, reason=reason)

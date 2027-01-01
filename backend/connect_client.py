"""Nabla Connect Host Tunnel Daemon, Client Local Loopback Proxy & Manager (D684).

100% OSS-clean (`open`): zero imports of private tenancy/people/presence/mcp modules.

Components:
  - ``LocalEngineBridge``: talks to this machine's local Engine via
    ``chat_engine.secret_client`` (OS loopback socket ownership verified +
    ``X-Nabla-Embed-Secret``). Injectable for unit & in-process E2E tests.
  - ``HostTunnelRunner``: maintains outbound ``WSS <relay>/v1/tunnel/host`` with
    Ed25519 challenge-response auth, verifies Relay EdDSA Mint Assertions (with
    JWKS cache + atomic ``seen_jti`` replay check), enforces device approval,
    encrypts minted pairing credentials E2EE to Client, and demultiplexes E2EE
    HTTP & WebSocket streams strictly to ``127.0.0.1:<local_engine_port>`` after
    stripping forbidden headers and injecting the per-boot ``X-Nabla-Connect-Tunnel``
    secret.
  - ``LocalDeviceProxy``: isolated loopback ASGI HTTP+WS proxy bound strictly to
    ``127.0.0.1:<ephemeral_port>`` (never in ``FORBIDDEN_PORTS``), enforcing
    strict ``Host`` (DNS-rebinding defense) and ``Origin`` (cross-origin defense)
    gates, probing Direct LAN/Tailscale first (SSRF-guarded) with transparent
    failover to the E2EE Relay tunnel without changing the bound local origin.
  - ``ConnectManager``: coordinates auth, settings, Host daemon, Client proxies,
    standalone offline ``nabla-pair://v1/...`` pairing, and ``PeerLinks``.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import inspect
import ipaddress
import json
import logging
import os
import random
import re
import secrets
import socket
import ssl
import struct
import sys
import time
from collections import OrderedDict
from contextlib import AsyncExitStack, aclosing, asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from functools import partial
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Coroutine, Iterable, Iterator, Mapping, Sequence
from urllib.parse import quote, urlencode, urlsplit

import httpcore
import httpx
import uvicorn
import websockets
from websockets.asyncio.client import connect as _ws_async_connect
from websockets.exceptions import ConnectionClosed

from backend import (
    chat_engine,
    chat_engine_supervisor,
    connect_pairing,
    connect_guest,
    connect_hooks,
    connect_own,
    connect_protocol as cp,
    engine_delegation,
    engine_forward,
    http_guard,
    ingress,
    loopback_peer,
)
from backend.connect_errors import ConnectError, EngineNotAsked
from backend.connect_store import ConnectStore, account_profile, normalize_relay_url

_log = logging.getLogger("nabla.connect.client")

TUNNEL_HEADER = "X-Nabla-Connect-Tunnel"
FORBIDDEN_PORTS = chat_engine_supervisor.FORBIDDEN_PORTS

_JWKS_TTL_S = 600.0
_JWKS_REFETCH_GAP_S = 15.0
_HEARTBEAT_INTERVAL_S = 25.0
_LINK_HELD_S = 5.0  # 이만큼 버틴 연결이 끊기면 처음 간격으로 다시 붙는다. 붙자마자 끊기는 연결은 갈수록 천천히 붙는다
_SILENT_LINK_S = 45.0  # 릴레이에서 이만큼 아무것도 오지 않으면 죽은 연결이다. 릴레이도 같은 시간 뒤에 호스트를 놓는다
_QUIET_LINK_S = 10.0  # 누가 답을 기다리는데 터널에서 이만큼 아무것도 오지 않으면 살아 있는지 묻고,
_LINK_ANSWER_S = 5.0  # 이 안에 답이 없으면 끊고 새로 붙는다
_SLOW_LINE_BYTES_S = 50_000  # 물음은 먼저 보낸 것 뒤에 선다. 이런 느린 망에서 그것이 다 갈 때까지는 더 기다린다
_RECONNECT_GAP_S = 0.5  # 터널을 잇지 못하면 이만큼 뒤에 다시 하고, 거듭 실패하면 두 배씩 늘린다
_RECONNECT_GAP_MAX_S = 3.0
_DIRECT_PROBE_TIMEOUT_S = 1.5
_HTTP_RELAY_TIMEOUT_S = 20.0
_HTTP_STREAM_TIMEOUT_S = 120.0
_PIECE_WAIT_S = 0.01  # 작은 조각은 이만큼만 기다렸다가 보낸다. 몰려 온 것은 한 프레임에 모인다
_PIECE_HOLD_S = 0.05  # 쉬지 않고 오는 작은 조각도 이보다 오래 모아 두지 않는다
_HANDSHAKE_TIMEOUT_S = 10.0
_DIRECT_REPROBE_INTERVAL_S = 60.0
_PKCE_LOGIN_TTL_S = 300.0
_MAX_APPROVAL_WAITS = 32
_APPROVAL_ASK_S = 10.0  # While a person walks to the other computer. The relay takes ten questions a minute about one computer.
_LEAVE_ACCOUNT_S = 5.0  # Signing out waits no longer than this for the relay.
_REFUSED_RENEWAL_S = 300.0  # Before a refused sign-in is asked about again. The sign-in service limits the relay, not each computer.
_MAX_CONCURRENT_MINTS = 8
_HOOK_BODY_TIMEOUT_S = 10.0  # 릴레이가 그만두라는 말까지 잃은 요청의 조각을 이만큼 뒤에 버린다
_REVOCATION_FLUSH_INTERVAL_S = 5.0
# 자격 회수 의무는 그 자격이 아직 쓰일 수 있는 동안만 든다. 호스트는 늘 cp.CREDENTIAL_TTL_S 를 청하고 Chat 은 청한 수명을
# 지키며(30~300초 밖일 때만 자른다) 수명이 지난 자격은 세션으로 바꿔 주지 않는다. 그 수명에 이만큼 더 지나면 분명한 답을
# 못 받았어도 내려놓는다.
_CREDENTIAL_WITHDRAWAL_GRACE_S = 60

_TAILSCALE_V4 = ipaddress.IPv4Network("100.64.0.0/10")
_TAILSCALE_V6 = ipaddress.IPv6Network("fd7a:115c:a1e0::/48")

_STRIP_RESPONSE_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "set-cookie",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)
_IDEMPOTENT_HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_ALLOWED_SEC_FETCH_SITES = frozenset({"same-origin", "same-site", "none"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DEV_PORTS = frozenset({5173, 47218})
_STREAM_QUEUE_MAXSIZE = 256
_MAX_PING_PONG_PAYLOAD_BYTES = 1024
_DIRECT_ENDPOINTS_ENV = "NABLA_CONNECT_DIRECT_ENDPOINTS"
_WS_MANAGED_HEADERS = frozenset(
    {
        "host",
        "connection",
        "upgrade",
        "sec-websocket-key",
        "sec-websocket-version",
        "sec-websocket-extensions",
        "sec-websocket-protocol",
        "sec-websocket-accept",
    }
)
_SAFE_PATH_RE = re.compile(r"^/[^\x00-\x1f\x7f]*$")


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _store_write(fn, /, *args, **kwargs):
    # 클라이언트 수명 잠금은 취소가 오더라도 SQLite 변경이 끝날 때까지 유지한다.
    task = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


async def _to_the_end(coro: Awaitable[Any]) -> Any:
    # 호스트가 멈출 때는 취소가 두 번 온다. 몇 번이 와도 끝낸 뒤에 취소된다.
    task = asyncio.ensure_future(coro)
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as exc:
            cancelled = exc
    res = task.result()
    if cancelled is not None:
        raise cancelled
    return res


def _platform_name() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


def _relay_ws_base(relay_url: str) -> str:
    norm = normalize_relay_url(relay_url)
    if norm.startswith("https://"):
        return "wss://" + norm[len("https://") :]
    if norm.startswith("http://"):
        return "ws://" + norm[len("http://") :]
    return norm


def _classify_direct_transport(origin: str) -> str:
    try:
        host = (urlsplit(origin).hostname or "").lower()
        if host.endswith(".ts.net"):
            return "direct_tailscale"
        addr = ipaddress.ip_address(host)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        if isinstance(addr, ipaddress.IPv4Address) and addr in _TAILSCALE_V4:
            return "direct_tailscale"
        if isinstance(addr, ipaddress.IPv6Address) and addr in _TAILSCALE_V6:
            return "direct_tailscale"
    except ValueError:
        pass
    return "direct_lan"


def _validate_tunnel_path(path: Any) -> str:
    if not isinstance(path, str) or not path or len(path) > 8192:
        raise cp.ProtocolError("invalid tunneled request path", code="invalid_path")
    if not _SAFE_PATH_RE.fullmatch(path) or path.startswith("//"):
        raise cp.ProtocolError("invalid tunneled request path", code="invalid_path")
    return path


def _validate_authorize_url(raw: str) -> str:
    if not isinstance(raw, str) or not raw or len(raw) > 4096:
        raise ConnectError(502, "invalid_authorize_url", "Relay returned an invalid sign-in URL")
    for ch in raw:
        code = ord(ch)
        if code <= 0x20 or code >= 0x7F or ch in ("#", "\\"):
            raise ConnectError(502, "invalid_authorize_url", "Relay returned a sign-in URL with disallowed characters")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise ConnectError(502, "invalid_authorize_url", "Relay returned a malformed sign-in URL") from exc
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host or parts.username is not None or parts.password is not None:
        raise ConnectError(502, "invalid_authorize_url", "Relay returned a sign-in URL with invalid authority")
    if port is not None and not (1 <= port <= 65535):
        raise ConnectError(502, "invalid_authorize_url", "Relay returned a sign-in URL with invalid port")
    if scheme == "https":
        return raw
    if scheme == "http" and host in _LOOPBACK_HOSTS:
        return raw
    raise ConnectError(502, "invalid_authorize_url", "Relay sign-in URL must use https")


class _NoRedirectWebSocketConnect(_ws_async_connect):
    """WebSocket client connector that strictly refuses all 3xx HTTP redirects."""

    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


_LISTEN_WIN = 2  # MIB_TCP_STATE_LISTEN
_LISTEN_MAC = 1  # TCPS_LISTEN
# Linux 에서 엔진이 이은 연결을 받기(accept)까지 기다리는 사이. 모두 더하면 약 2초다. 엔진은 한 줄기로 돌아 바쁘면 늦게
# 받는데, 일찍 그만두면 제 엔진을 남의 프로그램으로 읽어 그 요청이 502 로 떨어진다.
_ACCEPT_PAUSES_S = (0.005, 0.01, 0.02, 0.04, 0.08, 0.16, 0.32, 0.64, 0.64)


def _linux_pid_socket_inodes(pid: int) -> set[int] | None:
    """Return all socket inodes currently open in ``/proc/<pid>/fd``, or None if unreadable."""
    if pid <= 0:
        return None
    fd_dir = f"/proc/{int(pid)}/fd"
    try:
        entries = os.listdir(fd_dir)
    except OSError:
        return None
    inodes: set[int] = set()
    for name in entries:
        try:
            target = os.readlink(os.path.join(fd_dir, name))
        except OSError:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            raw = target[8:-1]
            if raw.isdigit():
                inodes.add(int(raw))
    return inodes


def _linux_pid_owns_established_peer(sock: socket.socket, expected_pid: int) -> bool:
    """Verify on Linux that ``expected_pid`` owns the exact ESTABLISHED 4-tuple peer socket inode.

    Strictly checks ONLY ESTABLISHED rows matching ``(local == theirs, remote == ours)`` with a
    non-zero inode against ``/proc/<expected_pid>/fd``. LISTEN inodes are NEVER accepted; while the
    peer socket is still in the pre-``accept()`` kernel state (``uid == 0, inode == 0``), waits for
    ``_ACCEPT_PAUSES_S`` and then fails closed. Blocks, so never call it on the event loop.
    """
    if expected_pid <= 0:
        return False
    ends = loopback_peer._endpoints(sock)
    if ends is None:
        return False
    ours, theirs, _family = ends

    for pause in (*_ACCEPT_PAUSES_S, None):
        try:
            rows = [
                row
                for text, fam in loopback_peer._linux_tables()
                for row in loopback_peer._linux_rows(text, fam)
            ]
        except (OSError, ValueError, UnicodeError):
            return False

        served = [
            (uid, inode)
            for local, remote, state, uid, inode in rows
            if state == loopback_peer._ESTABLISHED_LINUX and local == theirs and remote == ours
        ]
        if not served:
            return False

        established_inodes = {inode for _uid, inode in served if inode > 0}
        if established_inodes:
            pid_inodes = _linux_pid_socket_inodes(expected_pid)
            if not pid_inodes:
                return False
            return established_inodes.issubset(pid_inodes)

        # Pre-accept() kernel state (uid==0, inode==0): wait for accept(), NEVER fall back to LISTEN inodes.
        if pause is None or not all(uid == 0 and inode == 0 for uid, inode in served):
            return False
        time.sleep(pause)
    return False


def _win_process_start_token(pid: int) -> str | None:
    """Return a stable Windows process creation-time identity token for ``pid``, or None."""
    if pid <= 0:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        kernel.GetProcessTimes.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            creation = wintypes.FILETIME()
            exit_t = wintypes.FILETIME()
            kernel_t = wintypes.FILETIME()
            user_t = wintypes.FILETIME()
            if not kernel.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exit_t),
                ctypes.byref(kernel_t),
                ctypes.byref(user_t),
            ):
                return None
            ticks = (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
            return f"win:{int(pid)}:{ticks}" if ticks > 0 else None
        finally:
            kernel.CloseHandle(handle)
    except (OSError, ValueError, AttributeError):
        return None


def _linux_process_start_token(pid: int) -> str | None:
    """Return a stable Linux ``/proc/<pid>/stat`` starttime identity token for ``pid``, or None."""
    if pid <= 0:
        return None
    try:
        raw = Path(f"/proc/{int(pid)}/stat").read_text(encoding="ascii", errors="replace")
        after_comm = raw.rsplit(")", 1)[1].split()
        if len(after_comm) > 19 and after_comm[19].isdigit():
            return f"linux:{int(pid)}:{after_comm[19]}"
    except (OSError, IndexError, ValueError):
        pass
    return None


def _darwin_process_start_token(pid: int) -> str | None:
    """Return a stable macOS start-time identity token for ``pid``, or None."""
    from backend import _macos

    try:
        alive, started = _macos.process(int(pid))
    except (OSError, AttributeError):
        return None
    return f"darwin:{int(pid)}:{round(started * 1_000_000)}" if alive and started else None


def _process_start_token(pid: int | None) -> str | None:
    if pid is None or pid <= 0:
        return None
    if loopback_peer.PLATFORM == "win32":
        return _win_process_start_token(int(pid))
    if loopback_peer.PLATFORM.startswith("linux"):
        return _linux_process_start_token(int(pid))
    if loopback_peer.PLATFORM == "darwin":
        return _darwin_process_start_token(int(pid))
    return None


def _win_owned_loopback_listener_identity(host: str, port: int) -> tuple[int, str | None] | None:
    """Resolve the unique same-user Windows loopback LISTEN PID + creation token for ``(host, port)``."""
    target_ips = {host, "0.0.0.0", "::"}
    pids: set[int] = set()
    got_v4 = False
    for fam in (socket.AF_INET, socket.AF_INET6):
        try:
            rows = loopback_peer._win_rows(fam)
            if fam == socket.AF_INET:
                got_v4 = True
        except OSError:
            if fam == socket.AF_INET:
                return None
            continue
        for laddr, lport, _raddr, _rport, state, pid in rows:
            if state != _LISTEN_WIN or lport != port:
                continue
            norm_laddr = laddr
            try:
                ip_obj = ipaddress.ip_address(laddr.split("%", 1)[0])
                if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
                    ip_obj = ip_obj.ipv4_mapped
                norm_laddr = str(ip_obj)
            except ValueError:
                pass
            if norm_laddr in target_ips:
                if pid <= 0:
                    return None
                pids.add(int(pid))
    if not got_v4 or len(pids) != 1:
        return None
    pid = next(iter(pids))
    try:
        if not loopback_peer.SAME_USER(pid):
            return None
    except OSError:
        return None
    token = _win_process_start_token(pid)
    if token is None:
        return None
    return pid, token


def _linux_owned_loopback_listener_identity(host: str, port: int) -> tuple[int, str | None] | None:
    """Resolve the unique same-UID Linux loopback LISTEN PID + starttime token for ``(host, port)``."""
    try:
        rows = [row for text, fam in loopback_peer._linux_tables() for row in loopback_peer._linux_rows(text, fam)]
    except (OSError, ValueError, UnicodeError):
        return None
    listeners = [
        (uid, inode)
        for local, _remote, state, uid, inode in rows
        if state == loopback_peer._LISTEN_LINUX
        and local[1] == port
        and (local[0] == host or local[0] in loopback_peer._WILDCARDS)
    ]
    if not listeners:
        return None
    if not all(loopback_peer.SAME_UID(uid) and inode > 0 for uid, inode in listeners):
        return None
    listen_inodes = {inode for _uid, inode in listeners}

    try:
        proc_entries = [int(name) for name in os.listdir("/proc") if name.isdigit()]
    except OSError:
        return None

    matched_pids: set[int] = set()
    matched_inodes: set[int] = set()
    for pid in proc_entries:
        try:
            st = os.stat(f"/proc/{pid}")
        except OSError:
            continue
        if not loopback_peer.SAME_UID(st.st_uid):
            continue
        inodes = _linux_pid_socket_inodes(pid)
        if not inodes:
            continue
        hit = inodes & listen_inodes
        if hit:
            matched_pids.add(pid)
            matched_inodes |= hit
            if len(matched_pids) > 1:
                return None

    if len(matched_pids) != 1 or matched_inodes != listen_inodes:
        return None
    pid = next(iter(matched_pids))
    token = _linux_process_start_token(pid)
    if token is None:
        return None
    return pid, token


def _darwin_owned_loopback_listener_identity(host: str, port: int) -> tuple[int, str | None] | None:
    """Resolve the unique same-UID macOS loopback LISTEN PID + start-time token for ``(host, port)``.

    Reads the kernel's TCP table, not ``lsof``: ``lsof`` does not show a person the sockets of other users."""
    try:
        rows = loopback_peer._mac_rows(loopback_peer._mac_table(), lambda local, _remote: local == port)
    except (OSError, ValueError, struct.error, AttributeError):
        return None
    listeners = [row for row in rows if row.state == _LISTEN_MAC and (row.local[0] == host or row.local[0] in loopback_peer._WILDCARDS)]
    pids = {row.pid for row in listeners}
    if len(pids) != 1 or not all(row.kernel and loopback_peer.SAME_UID(row.uid) for row in listeners):
        return None
    pid = next(iter(pids))
    token = _darwin_process_start_token(pid)
    return (pid, token) if token is not None else None


def _resolve_owned_loopback_listener_identity(host: str, port: int) -> tuple[int, str | None] | None:
    """Resolve and OS-user-verify the unique loopback listener ``(pid, process_token)`` on ``(host, port)``."""
    if host not in ("127.0.0.1", "::1") or not (1 <= int(port) <= 65535):
        return None
    if loopback_peer.PLATFORM == "win32":
        return _win_owned_loopback_listener_identity(host, int(port))
    if loopback_peer.PLATFORM.startswith("linux"):
        return _linux_owned_loopback_listener_identity(host, int(port))
    if loopback_peer.PLATFORM == "darwin":
        return _darwin_owned_loopback_listener_identity(host, int(port))
    return None


def _verify_loopback_peer(
    sock: socket.socket,
    *,
    expected_pid: int | None = None,
    expected_process_token: str | None = None,
) -> bool:
    """Verify loopback socket peer belongs to this OS user and matches ``expected_pid`` + ``expected_process_token``."""
    if not loopback_peer.owned_by_me(sock):
        return False
    if expected_pid is None:
        return expected_process_token is None
    pid = loopback_peer.peer_pid(sock)
    if pid is not None:
        if int(pid) != int(expected_pid):
            return False
    elif loopback_peer.PLATFORM == "win32":
        return False
    elif loopback_peer.PLATFORM.startswith("linux"):
        if not _linux_pid_owns_established_peer(sock, int(expected_pid)):
            return False
    else:
        return False
    if expected_process_token is not None:
        current_token = _process_start_token(int(expected_pid))
        if current_token is None or current_token != expected_process_token:
            return False
    return True


def _open_verified_loopback_socket(
    port: int,
    timeout: float = 5.0,
    *,
    host: str = "127.0.0.1",
    expected_pid: int | None = None,
    expected_process_token: str | None = None,
) -> socket.socket:
    """Connect to loopback ``(127.0.0.1|::1):<port>`` and verify peer OS user ownership (and optional PID/token) before any bytes are sent."""
    if host not in ("127.0.0.1", "::1"):
        raise ConnectError(502, "engine_invalid_origin", "Loopback peer verification requires 127.0.0.1 or ::1")
    sock = socket.create_connection((host, int(port)), timeout=timeout)
    try:
        if not _verify_loopback_peer(
            sock,
            expected_pid=expected_pid,
            expected_process_token=expected_process_token,
        ):
            raise ConnectError(502, "engine_unverified", chat_engine.PEER_UNVERIFIED)
        sock.setblocking(False)
        return sock
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


def _is_transport_authenticated_direct_origin(norm_origin: str) -> tuple[bool, str]:
    """Verify the forwarding transport itself can authenticate the Direct target peer.

    Plain cleartext ``http://`` / ``ws://`` over non-loopback LAN/Tailscale IPs cannot
    authenticate subsequent HTTP/WS forwarding connections against IP reassignment or
    on-path MITM. Only transport-authenticated Direct origins are permitted:
      - ``https://`` (and ``wss://``) with verified TLS certificate (``tls``)
      - Loopback ``http://127.0.0.1:<port>`` / ``http://[::1]:<port>`` enforcing both
        Ed25519 ``directProof`` and OS loopback socket ownership (``loopback_owned``).
    """
    try:
        parts = urlsplit(norm_origin)
    except ValueError:
        return False, "invalid_origin"
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    if scheme == "https" and host:
        return True, "tls"
    if scheme == "http" and host in ("127.0.0.1", "::1") and parts.port:
        return True, "loopback_owned"
    return False, "direct_tls_required"


# ── Direct Pairing Diagnostics (Diagnostic-Only, Zero Permission Changes) ─────

_DIRECT_PROBE_FAILURE_PRIORITY: tuple[str, ...] = (
    "mode2_browser_proxy",
    "cors_blocked",
    "engine_outdated",
    "tls_untrusted",
    "tls_error",
    "non_private_endpoint",
    "endpoint_forbidden",
    "endpoint_unreachable",
    "probe_failed",
)

_DIRECT_MODE2_REFUSAL_CODES = frozenset({"remote_refused", "loopback_only"})
_DIRECT_MODE2_REFUSAL_DETAILS = frozenset(
    {
        "origin",
        "authorization",
        "remote_off",
        "login",
        "forwarded_for",
        "forwarded_proto",
        "forwarded_host",
        "foreign_proxy",
    }
)
_TLS_UNTRUSTED_MARKERS = (
    "CERTIFICATE_VERIFY_FAILED",
    "CERT_VERIFICATION",
    "HOSTNAME_MISMATCH",
    "SELF_SIGNED",
    "UNKNOWN_CA",
    "CERT_HAS_EXPIRED",
    "CERT_UNTRUSTED",
    "UNABLE_TO_GET_ISSUER",
)


def _classify_direct_probe_exception(exc: BaseException) -> str:
    """Classify a Direct HTTPS probe transport exception into a safe diagnostic code."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    saw_ssl_error = False
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ConnectError) and cur.code == "direct_ssrf_blocked":
            return "non_private_endpoint"
        if isinstance(cur, ssl.SSLCertVerificationError):
            return "tls_untrusted"
        if isinstance(cur, ssl.SSLError):
            saw_ssl_error = True
            reason = str(getattr(cur, "reason", "") or "").upper()
            text = str(cur).upper()
            if any(marker in reason or marker in text for marker in _TLS_UNTRUSTED_MARKERS):
                return "tls_untrusted"
        cur = cur.__cause__ or cur.__context__
    if saw_ssl_error:
        return "tls_error"
    return "endpoint_unreachable"


def _classify_direct_http_403(resp: httpx.Response) -> str:
    """Classify a 403 refusal from a Direct HTTPS probe.

    Only returns ``mode2_browser_proxy`` when the response carries explicit Mode 2 or
    loopback-only refusal evidence (``remote_refused``, ``loopback_only``, or a known
    Mode 2 refusal detail). Any other 403 response is classified as generic
    ``endpoint_forbidden`` so the UI does not falsely advise changing Mode 2 proxy headers.
    """
    try:
        doc = resp.json()
    except ValueError:
        doc = None
    if isinstance(doc, Mapping):
        err = doc.get("error")
        err_code = str(err.get("code") or "") if isinstance(err, Mapping) else ""
        detail = str(doc.get("detail") or "")
        if err_code in _DIRECT_MODE2_REFUSAL_CODES or detail in _DIRECT_MODE2_REFUSAL_DETAILS:
            return "mode2_browser_proxy"
    return "endpoint_forbidden"


def _pick_primary_direct_probe_failure(reasons: Sequence[str]) -> str:
    """Return the most actionable failure code observed across candidate Direct HTTPS probes."""
    present = {r for r in reasons if isinstance(r, str) and r}
    for code in _DIRECT_PROBE_FAILURE_PRIORITY:
        if code in present:
            return code
    return "probe_failed"


def _build_direct_pairing_diagnostic(
    code: str,
    *,
    cleartext_candidates: int = 0,
    https_candidates: int = 0,
) -> dict[str, Any]:
    """Build a structured, secret-free diagnostic object explaining why Direct pairing is unavailable."""
    cleartext_only = bool(
        code == "https_not_configured" and cleartext_candidates > 0 and https_candidates == 0
    )
    if code == "https_not_configured":
        if cleartext_only:
            summary = "HTTPS Direct endpoint required"
            detail = (
                "Only plain HTTP LAN or Tailscale addresses were found. "
                "Direct pairing requires verified HTTPS."
            )
            action = (
                "Configure a trusted HTTPS Direct endpoint (for example via "
                "NABLA_CONNECT_DIRECT_ENDPOINTS), or use Nabla Connect Relay."
            )
        else:
            summary = "HTTPS Direct endpoint not configured"
            detail = "No HTTPS Direct endpoint is configured on this computer."
            action = (
                "Configure a trusted HTTPS Direct endpoint (for example via "
                "NABLA_CONNECT_DIRECT_ENDPOINTS), or use Nabla Connect Relay."
            )
    elif code == "mode2_browser_proxy":
        summary = "Classified as a Mode 2 browser proxy"
        detail = (
            "The configured HTTPS endpoint is treated as a Mode 2 browser reverse proxy "
            "(such as a standard Tailscale Serve web proxy), which blocks Bearer tokens and "
            "cross-origin /oauth/token exchange."
        )
        action = (
            "Expose a Mode 4 Direct HTTPS endpoint without browser forwarding headers "
            "(X-Forwarded-* or Tailscale-User-Login), open Chat directly in a browser over "
            "Tailscale, or use Nabla Connect Relay."
        )
    elif code == "tls_untrusted":
        summary = "Untrusted HTTPS certificate"
        detail = (
            "The HTTPS endpoint's TLS certificate is not trusted "
            "(self-signed, expired, unknown CA, or hostname mismatch)."
        )
        action = (
            "Use a certificate trusted by both computers (such as a Tailscale HTTPS certificate "
            "or a shared CA), or use Nabla Connect Relay."
        )
    elif code == "tls_error":
        summary = "TLS handshake failed"
        detail = (
            "Could not complete a valid TLS handshake with the configured HTTPS endpoint "
            "(for example, plain HTTP may be responding on an HTTPS address)."
        )
        action = "Check that the Direct endpoint serves valid HTTPS/TLS, or use Nabla Connect Relay."
    elif code == "cors_blocked":
        summary = "Cross-origin token exchange blocked"
        detail = (
            "The HTTPS endpoint did not allow cross-origin token exchange or explicit "
            "Authorization Bearer preflight headers."
        )
        action = (
            "Allow Access-Control-Allow-Origin: * and explicit Authorization, Content-Type "
            "headers on /oauth/token and /api/auth/session, or use Nabla Connect Relay."
        )
    elif code == "engine_outdated":
        summary = "Chat engine update required"
        detail = (
            "The chat engine does not support Nabla Connect Direct pairing "
            "(connectProtocolVersion >= 1 is required)."
        )
        action = "Update Nabla and restart the chat engine on the host computer."
    elif code == "engine_unreachable":
        summary = "Chat engine offline"
        detail = "The local chat engine could not be reached to check Direct endpoints."
        action = "Open Chat or restart Nabla so the local chat engine is running, then refresh."
    elif code == "non_private_endpoint":
        summary = "Endpoint outside private network"
        detail = (
            "The configured HTTPS hostname resolved to a public or disallowed IP address "
            "outside private LAN and Tailscale ranges."
        )
        action = (
            "Point Direct pairing at a private LAN (RFC1918) or Tailscale address, "
            "or use Nabla Connect Relay across public networks."
        )
    elif code == "endpoint_forbidden":
        summary = "Direct endpoint refused request"
        detail = "The HTTPS endpoint returned HTTP 403 Forbidden during Direct pairing verification."
        action = (
            "Check access rules or proxy authentication on the HTTPS endpoint, "
            "or use Nabla Connect Relay."
        )
    elif code == "endpoint_unreachable":
        summary = "HTTPS Direct endpoint unreachable"
        detail = "Could not connect to the configured HTTPS Direct endpoint."
        action = (
            "Verify the HTTPS endpoint is running and reachable on the network, "
            "or use Nabla Connect Relay."
        )
    else:
        code = "probe_failed"
        summary = "Direct HTTPS endpoint check failed"
        detail = (
            "The configured HTTPS endpoint did not pass bearer-capable cross-origin "
            "Direct pairing verification."
        )
        action = "Verify the Direct HTTPS endpoint configuration, or use Nabla Connect Relay."

    return {
        "code": code,
        "summary": summary,
        "detail": detail,
        "action": action,
        "cleartext_only": cleartext_only,
        "cleartext_candidates": int(cleartext_candidates),
        "https_candidates": int(https_candidates),
    }


def _format_direct_pairing_diagnostic_message(diag: Mapping[str, Any]) -> str:
    """Format a structured Direct pairing diagnostic into a concise error detail string."""
    parts = [
        str(diag.get("detail") or "").strip(),
        str(diag.get("action") or "").strip(),
    ]
    joined = " ".join(p for p in parts if p)
    return joined or "Direct HTTPS pairing endpoint is not available; use Nabla Connect Relay."


def _parse_engine_connect_supported(info: Mapping[str, Any]) -> bool:
    """Return True iff connect-info advertises connectProtocolVersion >= 1."""
    raw_proto = info.get("connectProtocolVersion")
    if raw_proto is None:
        raw_proto = info.get("connect_protocol_version")
    try:
        return int(raw_proto) >= 1 if raw_proto is not None and not isinstance(raw_proto, bool) else False
    except (ValueError, TypeError):
        return False


class _WsConnectNoRedirects:
    """Async context manager / awaitable WebSocket connect with redirects disabled and optional OS peer check."""

    def __init__(
        self,
        uri: str,
        *,
        verify_loopback_peer: bool = False,
        expected_peer_pid: int | None = None,
        expected_peer_process_token: str | None = None,
        block_metadata_dns: bool = False,
        **kwargs: Any,
    ) -> None:
        self._uri = uri
        self._verify_loopback_peer = verify_loopback_peer
        self._expected_peer_pid = expected_peer_pid
        self._expected_peer_process_token = expected_peer_process_token
        self._block_metadata_dns = block_metadata_dns
        self._kwargs = dict(kwargs)
        self._kwargs.setdefault("max_size", cp.MAX_FRAME_BYTES + 4096)
        self._kwargs["proxy"] = None
        self._ws: Any | None = None
        self._sock: socket.socket | None = None

    async def _open(self) -> Any:
        kwargs = dict(self._kwargs)
        if self._verify_loopback_peer:
            parts = urlsplit(self._uri)
            host = (parts.hostname or "").lower()
            if parts.scheme != "ws" or host not in ("127.0.0.1", "::1") or not parts.port:
                raise ConnectError(502, "engine_invalid_origin", "Local chat engine WebSocket origin is not loopback")
            timeout = float(kwargs.get("open_timeout") or 5.0)
            sock = await asyncio.to_thread(
                _open_verified_loopback_socket,
                int(parts.port),
                timeout,
                host=host,
                expected_pid=self._expected_peer_pid,
                expected_process_token=self._expected_peer_process_token,
            )
            self._sock = sock
            kwargs["sock"] = sock
        elif self._block_metadata_dns:
            parts = urlsplit(self._uri)
            host = (parts.hostname or "").strip()
            port = int(parts.port or (443 if parts.scheme == "wss" else 80))
            timeout = float(kwargs.get("open_timeout") or 5.0)
            validated_ips = await _resolve_and_validate_direct_ips(host, port)
            loop = asyncio.get_running_loop()
            sock: socket.socket | None = None
            last_exc: Exception | None = None
            for pinned_ip in validated_ips:
                addr_obj = ipaddress.ip_address(pinned_ip)
                family = socket.AF_INET6 if isinstance(addr_obj, ipaddress.IPv6Address) else socket.AF_INET
                sockaddr = (pinned_ip, port, 0, 0) if family == socket.AF_INET6 else (pinned_ip, port)
                candidate = socket.socket(family, socket.SOCK_STREAM)
                try:
                    candidate.setblocking(False)
                    await asyncio.wait_for(loop.sock_connect(candidate, sockaddr), timeout=timeout)
                    peer_ip = str(candidate.getpeername()[0])
                    if not (
                        _SafeDirectTlsBackend._is_allowed_resolved_ip(peer_ip, host=host)
                        and _normalize_peer_ip(peer_ip) == pinned_ip
                    ):
                        raise ConnectError(
                            502,
                            "direct_ssrf_blocked",
                            "Direct WSS peer socket IP failed allowlist verification",
                        )
                    sock = candidate
                    break
                except (OSError, asyncio.TimeoutError) as exc:
                    try:
                        candidate.close()
                    except OSError:
                        pass
                    last_exc = exc
                except BaseException:
                    try:
                        candidate.close()
                    except OSError:
                        pass
                    raise
            if sock is None:
                if last_exc is not None:
                    raise last_exc
                raise OSError(f"could not connect to direct ws host: {host}")
            self._sock = sock
            kwargs["sock"] = sock
            if parts.scheme == "wss":
                kwargs.setdefault("server_hostname", host)
        connector = _NoRedirectWebSocketConnect(self._uri, **kwargs)
        try:
            ws = await connector
            self._sock = None
            return ws
        except BaseException:
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None
            raise

    def __await__(self):
        return self._open().__await__()

    async def __aenter__(self):
        self._ws = await self._open()
        return self._ws

    async def __aexit__(self, exc_type, exc, tb):
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass
            self._ws = None
        return False


class _OwnedAsyncPeerBackend(httpcore.AnyIOBackend):
    """Async network backend verifying local OS user ownership (and optional PID/token) of loopback peers before writing secrets."""

    def __init__(
        self,
        *,
        expected_pid: int | None = None,
        expected_process_token: str | None = None,
    ) -> None:
        super().__init__()
        self._expected_pid = expected_pid
        self._expected_process_token = expected_process_token

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ):
        if host not in ("127.0.0.1", "::1"):
            raise chat_engine.PeerNotVerified(chat_engine.PEER_UNVERIFIED)
        stream = await super().connect_tcp(
            host,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )
        raw_sock = stream.get_extra_info("socket")
        ok = False
        try:
            ok = raw_sock is not None and await asyncio.to_thread(
                _verify_loopback_peer,
                raw_sock,
                expected_pid=self._expected_pid,
                expected_process_token=self._expected_process_token,
            )
        finally:
            if not ok:
                await stream.aclose()
        if not ok:
            raise chat_engine.PeerNotVerified(chat_engine.PEER_UNVERIFIED)
        return stream


class _OwnedSyncPeerBackend(httpcore.NetworkBackend):
    """Sync network backend verifying local OS user ownership and exact expected PID/token of loopback peers."""

    def __init__(
        self,
        *,
        expected_pid: int | None = None,
        expected_process_token: str | None = None,
    ) -> None:
        self._inner = httpcore.SyncBackend()
        self._expected_pid = expected_pid
        self._expected_process_token = expected_process_token

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ):
        if host not in ("127.0.0.1", "::1"):
            raise chat_engine.PeerNotVerified(chat_engine.PEER_UNVERIFIED)
        stream = self._inner.connect_tcp(
            host,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )
        raw_sock = stream.get_extra_info("socket")
        try:
            ok = raw_sock is not None and _verify_loopback_peer(
                raw_sock,
                expected_pid=self._expected_pid,
                expected_process_token=self._expected_process_token,
            )
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            stream.close()
            raise chat_engine.PeerNotVerified(chat_engine.PEER_UNVERIFIED)
        return stream

    def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options: Any = None):
        raise chat_engine.PeerNotVerified(chat_engine.PEER_UNVERIFIED)

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


def _owned_sync_http_client(
    timeout: float,
    *,
    expected_pid: int | None = None,
    expected_process_token: str | None = None,
) -> httpx.Client:
    if expected_pid is None and expected_process_token is None:
        return chat_engine.secret_client(timeout)
    transport = httpx.HTTPTransport(verify=loopback_peer.default_ssl_context(trust_env=False), trust_env=False)
    pool = getattr(transport, "_pool", None)
    if not isinstance(pool, httpcore.ConnectionPool):
        raise chat_engine.PeerNotVerified(chat_engine.PEER_UNVERIFIED)
    transport._pool = httpcore.ConnectionPool(
        ssl_context=getattr(pool, "_ssl_context", None),
        network_backend=_OwnedSyncPeerBackend(
            expected_pid=expected_pid,
            expected_process_token=expected_process_token,
        ),
    )
    return httpx.Client(
        transport=transport,
        timeout=httpx.Timeout(timeout),
        follow_redirects=False,
        trust_env=False,
    )


def _owned_async_http_client(
    timeout: float,
    *,
    connect_timeout: float | None = None,
    expected_pid: int | None = None,
    expected_process_token: str | None = None,
) -> httpx.AsyncClient:
    # 터널로 온 요청마다 만든다. 공용 TLS 문맥을 주지 않으면 그때마다 인증서 묶음을 읽느라 이 서버가 통째로 멈춘다.
    ssl_ctx = loopback_peer.default_ssl_context(trust_env=False)
    transport = httpx.AsyncHTTPTransport(verify=ssl_ctx, trust_env=False)
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=ssl_ctx,
        network_backend=_OwnedAsyncPeerBackend(
            expected_pid=expected_pid,
            expected_process_token=expected_process_token,
        )
    )
    httpx_timeout = (
        httpx.Timeout(timeout, connect=connect_timeout) if connect_timeout is not None else httpx.Timeout(timeout)
    )
    return httpx.AsyncClient(
        transport=transport,
        timeout=httpx_timeout,
        follow_redirects=False,
        trust_env=False,
    )


def _normalize_peer_ip(ip_str: str) -> str:
    """Normalize an IP string (unwrapping IPv4-mapped IPv6); preserves zone IDs so callers reject them."""
    cleaned = ip_str.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if "%" in cleaned:
        return cleaned
    addr = ipaddress.ip_address(cleaned)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.compressed


async def _resolve_and_validate_direct_ips(host: str, port: int) -> list[str]:
    """Resolve ``host`` at most ONCE and fail closed unless EVERY resolved IP matches the allowlist.

    - Literal loopback targets (``127.0.0.1`` / ``::1``) permit ONLY literal loopback IPs.
    - All DNS hostnames and non-loopback IP literals require EVERY resolved IP to satisfy
      ``cp.is_allowed_direct_ip()`` (strictly RFC1918, Tailscale CGNAT, or IPv6 ULA excluding
      AWS IMDS ``fd00:ec2::/32`` — blocking public IPs, loopback, IMDS, link-local, NAT64,
      multicast, unspecified, and reserved ranges).
    """
    clean_host = host.strip()
    if clean_host.startswith("[") and clean_host.endswith("]"):
        clean_host = clean_host[1:-1]
    if not clean_host:
        raise ConnectError(502, "direct_ssrf_blocked", "Direct host is empty")

    literal_addr: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    if "%" not in clean_host:
        try:
            literal_addr = ipaddress.ip_address(clean_host)
        except ValueError:
            literal_addr = None

    if literal_addr is not None:
        if not _SafeDirectTlsBackend._is_allowed_resolved_ip(clean_host, host=clean_host):
            raise ConnectError(
                502,
                "direct_ssrf_blocked",
                "Direct IP literal is outside the allowed private/Tailscale ranges",
            )
        return [_normalize_peer_ip(clean_host)]

    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(clean_host, int(port), type=socket.SOCK_STREAM)
    if not infos:
        raise OSError(f"direct host did not resolve: {clean_host}")

    validated: list[str] = []
    for info in infos:
        resolved_ip = str(info[4][0])
        if not _SafeDirectTlsBackend._is_allowed_resolved_ip(resolved_ip, host=clean_host):
            raise ConnectError(
                502,
                "direct_ssrf_blocked",
                "Direct host resolved to a disallowed IP address outside private/Tailscale ranges",
            )
        norm_ip = _normalize_peer_ip(resolved_ip)
        if norm_ip not in validated:
            validated.append(norm_ip)
    if not validated:
        raise OSError(f"direct host did not resolve: {clean_host}")
    return validated


class _SafeDirectTlsBackend(httpcore.AnyIOBackend):
    """Async network backend for HTTPS Direct peers with single-resolution IP pinning and fail-closed allowlist."""

    @staticmethod
    def _is_allowed_resolved_ip(ip_str: str, *, host: str) -> bool:
        if not isinstance(ip_str, str) or not ip_str.strip() or "%" in ip_str:
            return False
        clean_host = host.strip()
        if clean_host.startswith("[") and clean_host.endswith("]"):
            clean_host = clean_host[1:-1]
        if cp.is_loopback_direct_ip(clean_host):
            return cp.is_loopback_direct_ip(ip_str)
        return cp.is_allowed_direct_ip(ip_str)

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ):
        clean_host = host.strip()
        if clean_host.startswith("[") and clean_host.endswith("]"):
            clean_host = clean_host[1:-1]
        validated_ips = await _resolve_and_validate_direct_ips(clean_host, port)
        last_exc: Exception | None = None
        for pinned_ip in validated_ips:
            try:
                stream = await super().connect_tcp(
                    pinned_ip,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (OSError, httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_exc = exc
                continue
            raw_sock = stream.get_extra_info("socket")
            peer_ok = False
            if raw_sock is not None:
                try:
                    peer_ip = str(raw_sock.getpeername()[0])
                    peer_ok = (
                        self._is_allowed_resolved_ip(peer_ip, host=clean_host)
                        and _normalize_peer_ip(peer_ip) == pinned_ip
                    )
                except (OSError, ValueError):
                    peer_ok = False
            if not peer_ok:
                await stream.aclose()
                raise ConnectError(
                    502,
                    "direct_ssrf_blocked",
                    "Direct HTTPS peer socket IP failed allowlist verification",
                )
            return stream
        if last_exc is not None:
            raise last_exc
        raise OSError(f"could not connect to direct host: {clean_host}")


def _direct_tls_http_client(
    timeout: float,
    *,
    connect_timeout: float | None = None,
    ssl_context: ssl.SSLContext | None = None,
) -> httpx.AsyncClient:
    verify_arg = ssl_context if ssl_context is not None else loopback_peer.default_ssl_context(trust_env=False)
    transport = httpx.AsyncHTTPTransport(verify=verify_arg, trust_env=False)
    pool = getattr(transport, "_pool", None)
    if isinstance(pool, httpcore.AsyncConnectionPool):
        transport._pool = httpcore.AsyncConnectionPool(
            ssl_context=getattr(pool, "_ssl_context", None),
            network_backend=_SafeDirectTlsBackend(),
        )
    httpx_timeout = (
        httpx.Timeout(timeout, connect=connect_timeout) if connect_timeout is not None else httpx.Timeout(timeout)
    )
    return httpx.AsyncClient(
        transport=transport,
        timeout=httpx_timeout,
        follow_redirects=False,
        trust_env=False,
    )


class _GuardedAsgiSend:
    """Wrapper ensuring an ASGI HTTP response never emits a duplicate http.response.start."""

    def __init__(self, send: Callable) -> None:
        self._send = send
        self.started = False
        self.finished = False

    async def __call__(self, message: dict[str, Any]) -> None:
        mtype = message.get("type")
        if mtype == "http.response.start":
            if self.started:
                return
            self.started = True
        elif mtype == "http.response.body":
            if self.finished:
                return
            if not self.started:
                self.started = True
                await self._send({"type": "http.response.start", "status": 200, "headers": []})
            if not message.get("more_body", False):
                self.finished = True
        await self._send(message)

    async def send_error_or_cut(self, status: int, body: Mapping[str, Any]) -> None:
        """Once an answer has begun, the only honest error is to leave it unfinished: uvicorn then drops the connection and the
        reader sees that something is missing. Finishing it would pass half a file off as a whole one."""
        if not self.started:
            await _send_asgi_json(self, status, body)
        elif not self.finished:
            self.finished = True
            _log.warning("connect answer was cut off (%s)", body.get("detail"))


async def _pieces(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """Pass a body on as it arrives, in pieces of at most one frame. httpx's own `chunk_size` keeps everything until a piece is full,
    so an event stream would arrive only when it ends."""
    held, coming, until, clock = bytearray(), None, 0.0, asyncio.get_running_loop().time
    try:
        while True:
            if coming is None:
                coming = asyncio.ensure_future(anext(chunks, None))
            if held:
                await asyncio.wait({coming}, timeout=max(0.0, min(_PIECE_WAIT_S, until - clock())))
                if not coming.done() or clock() >= until:
                    yield bytes(held)
                    held.clear()
            chunk, coming = await coming, None
            if chunk is None:
                break
            if not held:
                until = clock() + _PIECE_HOLD_S
            held += chunk
            while len(held) >= cp.STREAM_CHUNK_BYTES:
                yield bytes(held[: cp.STREAM_CHUNK_BYTES])
                del held[: cp.STREAM_CHUNK_BYTES]
        if held:
            yield bytes(held)
    finally:
        if coming is not None:
            coming.cancel()
            await asyncio.gather(coming, return_exceptions=True)


async def _while_someone_reads(receive: Callable, work: Coroutine[Any, Any, None]) -> None:
    """Stop when the page that asked has gone. An event stream never ends by itself, so it would run on for nobody."""
    # The body has been read, so the only thing left to receive is that the page went away.
    working, leaving = asyncio.create_task(work), asyncio.ensure_future(receive())
    try:
        await asyncio.wait({working, leaving}, return_when=asyncio.FIRST_COMPLETED)
        if not working.done() and leaving.result().get("type") != "http.disconnect":
            await asyncio.wait({working})
        if working.done():
            working.result()
    finally:
        working.cancel()
        leaving.cancel()
        await asyncio.gather(working, leaving, return_exceptions=True)


def _is_retryable_method(method: str) -> bool:
    """Only safe, inherently idempotent HTTP methods may be retried after transmission."""
    return method.upper() in _IDEMPOTENT_HTTP_METHODS


def _configure_loopback_bind_options(sock: socket.socket) -> None:
    """Prevent active-listener port sharing on Windows while keeping POSIX TIME_WAIT rebind."""
    if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


def _bind_loopback_socket(
    preferred_port: int | None = None,
    *,
    strict: bool = False,
) -> tuple[socket.socket, int]:
    """Bind an isolated IPv4 loopback socket strictly outside ``FORBIDDEN_PORTS``."""
    valid_preferred = (
        isinstance(preferred_port, int)
        and not isinstance(preferred_port, bool)
        and 1024 <= preferred_port <= 65535
        and preferred_port not in FORBIDDEN_PORTS
    )
    if strict:
        if not valid_preferred:
            raise OSError("preferred loopback port is missing or disallowed")
        assert preferred_port is not None
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            _configure_loopback_bind_options(sock)
            sock.bind(("127.0.0.1", preferred_port))
            sock.listen(128)
            sock.setblocking(False)
            return sock, preferred_port
        except OSError:
            sock.close()
            raise

    candidates: list[int] = []
    if valid_preferred:
        assert preferred_port is not None
        candidates.append(preferred_port)

    for port in candidates:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            _configure_loopback_bind_options(sock)
            sock.bind(("127.0.0.1", port))
            sock.listen(128)
            sock.setblocking(False)
            return sock, port
        except OSError:
            sock.close()

    for _ in range(64):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            _configure_loopback_bind_options(sock)
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
            if port in FORBIDDEN_PORTS:
                sock.close()
                continue
            sock.listen(128)
            sock.setblocking(False)
            return sock, port
        except OSError:
            sock.close()
    raise RuntimeError("could not bind a free loopback port outside FORBIDDEN_PORTS")


def _discover_local_private_endpoints(engine_port: int) -> list[str]:
    """Return explicitly configured transport-authenticated Direct endpoints (never cleartext non-loopback HTTP).

    Plain ``http://<lan-ip>:<port>`` addresses discovered from local NICs cannot authenticate
    subsequent forwarding connections and are rejected by ``LocalDeviceProxy``. Only explicitly
    configured authenticated endpoints (e.g. Tailscale Serve / private-CA HTTPS via
    ``NABLA_CONNECT_DIRECT_ENDPOINTS``) are returned here.
    """
    _ = engine_port
    raw = (os.environ.get(_DIRECT_ENDPOINTS_ENV) or "").strip()
    if not raw:
        return []
    found: list[str] = []
    for part in raw.split(","):
        candidate = part.strip()
        if not candidate:
            continue
        ok, norm = cp.validate_direct_endpoint_url(candidate)
        if not ok:
            continue
        auth_ok, _ = _is_transport_authenticated_direct_origin(norm)
        if auth_ok and norm not in found:
            found.append(norm)
    return found


def _default_allowed_proxy_origins(local_engine_port: int | None = None) -> set[str]:
    """Build the strict allowlist of local origins permitted to call a Client loopback proxy."""
    dev_origins_env = (os.environ.get("NABLA_DEV_ORIGINS") or "").strip().lower()
    dev_origins_disabled = dev_origins_env in ("0", "false", "no", "off")
    allowed: set[str] = set()
    if not dev_origins_disabled:
        for origin in http_guard.ALLOWED_ORIGINS:
            try:
                parts = urlsplit(origin)
                if parts.scheme in ("http", "https") and parts.hostname in ("127.0.0.1", "localhost", "::1"):
                    allowed.add(origin.rstrip("/"))
            except ValueError:
                continue
    else:
        for origin in http_guard.ALLOWED_ORIGINS:
            try:
                parts = urlsplit(origin)
                if (
                    parts.scheme in ("http", "https")
                    and parts.hostname in ("127.0.0.1", "localhost", "::1")
                    and parts.port not in _DEV_PORTS
                ):
                    allowed.add(origin.rstrip("/"))
            except ValueError:
                continue

    if local_engine_port and 1 <= local_engine_port <= 65535:
        allowed.add(f"http://127.0.0.1:{local_engine_port}")
        allowed.add(f"http://localhost:{local_engine_port}")

    # Local Engine web & server origins (managed or explicitly configured)
    managed: dict[str, Any] | None = None
    try:
        managed = chat_engine_supervisor.view()
        if managed and managed.get("port"):
            mport = int(managed["port"])
            allowed.add(f"http://127.0.0.1:{mport}")
            allowed.add(f"http://localhost:{mport}")
    except Exception:  # noqa: BLE001
        managed = None

    explicit_engine_origins = [
        (os.environ.get(chat_engine.WEB_ORIGIN_ENV) or "").strip(),
        (os.environ.get(chat_engine.SERVER_ORIGIN_ENV) or "").strip(),
    ]
    if any(explicit_engine_origins):
        for origin in explicit_engine_origins:
            if not origin:
                continue
            try:
                parts = urlsplit(origin)
                if (
                    parts.scheme in ("http", "https")
                    and parts.hostname in ("127.0.0.1", "localhost", "::1")
                    and parts.port
                ):
                    allowed.add(f"{parts.scheme}://127.0.0.1:{parts.port}")
                    allowed.add(f"{parts.scheme}://localhost:{parts.port}")
            except ValueError:
                continue
    elif managed is None and not dev_origins_disabled:
        try:
            web_origin, server_origin, _ = chat_engine.origins()
            for origin in (web_origin, server_origin):
                if origin:
                    parts = urlsplit(origin)
                    if parts.port:
                        allowed.add(f"{parts.scheme}://127.0.0.1:{parts.port}")
                        allowed.add(f"{parts.scheme}://localhost:{parts.port}")
        except Exception:  # noqa: BLE001
            pass

    # Local Nabla backend / UI origins
    api_base = (os.environ.get(chat_engine_supervisor.API_BASE_ENV) or "").strip()
    if api_base:
        try:
            parts = urlsplit(api_base)
            if parts.scheme in ("http", "https") and parts.hostname in ("127.0.0.1", "localhost", "::1") and parts.port:
                allowed.add(f"{parts.scheme}://127.0.0.1:{parts.port}")
                allowed.add(f"{parts.scheme}://localhost:{parts.port}")
        except ValueError:
            pass

    return allowed


# ── Local Engine Bridge ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class VerifiedEngineTarget:
    """Immutable snapshot of a capability-verified local Engine instance."""

    origin: str
    tunnel_secret: str
    engine_pid: int | None
    engine_signing_public_key: str | None
    environment_id: str | None
    instance_token: str | None
    process_token: str | None = None

    @property
    def port(self) -> int:
        parsed = urlsplit(self.origin)
        if not parsed.port:
            raise ConnectError(502, "engine_invalid_origin", "Local chat engine origin is missing port")
        return int(parsed.port)


_SETTLED_WITHDRAWALS = frozenset({"withdrawn", "consumed", "already_revoked", "not_found"})


@dataclass(frozen=True)
class CredentialWithdrawal:
    """Chat 에 자격 하나를 거두라고 한 결과(D725).

    ``outcome`` 은 Chat 이 말한 상태(withdrawn · consumed · already_revoked · not_found)이거나, 답을 믿을 수 없을 때의
    unsupported · unknown · engine_error 다. 앞의 넷이면 그 자격으로 더 열릴 세션이 없다(``settled``).
    """

    outcome: str
    session_id: str | None = None
    session_active: bool = False
    device_thumbprint: str | None = None

    @property
    def settled(self) -> bool:
        return self.outcome in _SETTLED_WITHDRAWALS

    @property
    def unused(self) -> bool:
        """아무 기기도 이 자격으로 세션을 열지 않았다고 Chat 이 확정했다."""
        return self.outcome in ("withdrawn", "already_revoked", "not_found")

    def used_by(self, client_jkt: str) -> bool:
        """이 자격이 바로 그 기기 키에 묶인 살아 있는 세션을 열었다. 같은 키의 다른 세션은 증거가 아니다."""
        return (
            self.outcome == "consumed"
            and self.session_id is not None
            and self.session_active
            and bool(client_jkt)
            and self.device_thumbprint == client_jkt
        )


def _read_credential_withdrawal(doc: Any, credential_id: str) -> CredentialWithdrawal:
    """Chat 의 단일 자격 회수 답을 읽는다. 번호·상태·revoked 가 서로 맞지 않으면 아무것도 단정하지 않는다."""
    if not isinstance(doc, Mapping) or doc.get("ok") is not True or doc.get("kind") != "credential":
        return CredentialWithdrawal("unknown")
    state = doc.get("state")
    revoked = doc.get("revoked")
    if (
        doc.get("credentialId") != credential_id
        or not isinstance(state, str)
        or state not in _SETTLED_WITHDRAWALS
        or not isinstance(revoked, bool)
        or revoked != (state == "withdrawn")
    ):
        return CredentialWithdrawal("unknown")
    if state != "consumed":
        return CredentialWithdrawal(state)
    by = doc.get("consumedBy")
    if not isinstance(by, Mapping) or by.get("sessionId") != credential_id:
        return CredentialWithdrawal("consumed")
    thumbprint = by.get("deviceThumbprint")
    return CredentialWithdrawal(
        "consumed",
        session_id=credential_id,
        session_active=by.get("active") is True,
        device_thumbprint=thumbprint if isinstance(thumbprint, str) and thumbprint else None,
    )


class LocalEngineBridge:
    """Talks to the local Nabla Engine over loopback via ``chat_engine.secret_client``.

    Callbacks may be injected in tests to point at an in-process mock Engine server.
    """

    def __init__(
        self,
        *,
        data_root: Path | None = None,
        engine_origin_provider: Callable[[], str | None] | None = None,
        engine_pid_provider: Callable[[], int | None] | None = None,
        engine_instance_provider: Callable[[], str | None] | None = None,
        embed_secret_provider: Callable[[], str | None] | None = None,
        tunnel_secret_provider: Callable[[], str] | None = None,
        direct_endpoints_provider: Callable[[], Sequence[str]] | None = None,
        connect_info_fn: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        mint_credential_fn: Callable[[str, str, int], Awaitable[dict[str, Any]]] | None = None,
        revoke_client_fn: Callable[[str], Awaitable[bool]] | None = None,
        list_peer_links_fn: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        link_peer_fn: Callable[[str, str, str, str], Awaitable[dict[str, Any]]] | None = None,
        unlink_peer_fn: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        pairing_https_probe: Callable[[str], Awaitable[bool]] | None = None,
        direct_ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._data_root = data_root
        self._engine_origin_provider = engine_origin_provider
        self._engine_pid_provider = engine_pid_provider
        self._engine_instance_provider = engine_instance_provider
        self._embed_secret_provider = embed_secret_provider
        self._tunnel_secret_provider = tunnel_secret_provider
        self._direct_endpoints_provider = direct_endpoints_provider
        self._connect_info_fn = connect_info_fn
        self._mint_credential_fn = mint_credential_fn
        self._revoke_client_fn = revoke_client_fn
        self._list_peer_links_fn = list_peer_links_fn
        self._link_peer_fn = link_peer_fn
        self._unlink_peer_fn = unlink_peer_fn
        self._pairing_https_probe = pairing_https_probe
        self._direct_ssl_context = direct_ssl_context
        self._code_pairing_verified_key: tuple[str, str | None, str, int | None, str | None] | None = None
        self._in_flight_revokes: dict[str, set[asyncio.Future[Any]]] = {}

    def resolve_engine_origin(self) -> tuple[str, int]:
        """Return ``(http://127.0.0.1:<port>, port)`` for the verified local Engine."""
        raw: str | None = None
        if self._engine_origin_provider is not None:
            raw = self._engine_origin_provider()
        else:
            managed = chat_engine_supervisor.view()
            if managed is not None:
                if managed.get("state") == "running" and managed.get("origin"):
                    raw = str(managed["origin"])
            else:
                _, server, problems = chat_engine.origins()
                if not problems and server:
                    raw = server
        if not raw:
            raise EngineNotAsked()
        parts = urlsplit(raw.strip())
        if parts.scheme != "http" or (parts.hostname or "").lower() not in ("127.0.0.1", "localhost") or not parts.port:
            raise ConnectError(502, "engine_invalid_origin", "Local chat engine origin is not loopback")
        return f"http://127.0.0.1:{parts.port}", int(parts.port)

    def try_engine_port(self) -> int | None:
        try:
            _, port = self.resolve_engine_origin()
            return port
        except ConnectError:
            return None

    def get_tunnel_secret(self) -> str:
        if self._tunnel_secret_provider is not None:
            return self._tunnel_secret_provider()
        return chat_engine_supervisor.get_connect_tunnel_secret(self._data_root)

    def snapshot_engine_identity(self) -> tuple[str, str, int | None, str | None, str | None]:
        """Return an atomic ``(origin, tunnel_secret, engine_pid, instance_token, process_token)`` snapshot.

        In unmanaged Engine mode (when ``chat_engine_supervisor.engine_running_snapshot()`` is ``None``),
        resolves the OS loopback listener PID + process start token and verifies same-OS-user ownership,
        failing closed if the listener cannot be verified.
        """
        process_token: str | None = None
        if self._engine_origin_provider is not None:
            origin, port = self.resolve_engine_origin()
            if self._engine_pid_provider is not None:
                raw_pid = self._engine_pid_provider()
                engine_pid = int(raw_pid) if raw_pid is not None else None
            else:
                ident = _resolve_owned_loopback_listener_identity("127.0.0.1", port)
                if ident is None:
                    raise ConnectError(502, "engine_unverified", chat_engine.PEER_UNVERIFIED)
                engine_pid, process_token = ident
            raw_inst = self._engine_instance_provider() if self._engine_instance_provider is not None else None
            instance_token = str(raw_inst) if raw_inst else None
        else:
            snap = chat_engine_supervisor.engine_running_snapshot()
            if snap is not None:
                parts = urlsplit(str(snap["origin"]).strip())
                if parts.scheme != "http" or (parts.hostname or "").lower() not in ("127.0.0.1", "localhost") or not parts.port:
                    raise ConnectError(502, "engine_invalid_origin", "Local chat engine origin is not loopback")
                origin = f"http://127.0.0.1:{parts.port}"
                engine_pid = int(snap["pid"]) if snap.get("pid") is not None else None
                instance_token = str(snap["instance"]) if snap.get("instance") else None
                process_token = _process_start_token(engine_pid)
            elif chat_engine_supervisor.view() is not None:
                raise ConnectError(502, "engine_unreachable", "Local chat engine is not running")
            else:
                origin, port = self.resolve_engine_origin()
                ident = _resolve_owned_loopback_listener_identity("127.0.0.1", port)
                if ident is None:
                    raise ConnectError(502, "engine_unverified", chat_engine.PEER_UNVERIFIED)
                engine_pid, process_token = ident
                instance_token = None
        tunnel_secret = self.get_tunnel_secret()
        return (origin, tunnel_secret, engine_pid, instance_token, process_token)

    def current_engine_instance_key(self) -> tuple[str, str | None, str, int | None, str | None]:
        """Return an identity tuple for the currently targeted local Engine instance."""
        try:
            origin, secret, pid, managed_instance, proc_token = self.snapshot_engine_identity()
        except ConnectError:
            origin = ""
            managed_instance = None
            secret = ""
            pid = None
            proc_token = None
        secret_digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16] if secret else ""
        return (origin, managed_instance, secret_digest, pid, proc_token)

    def _get_embed_secret(self) -> str:
        secret = self._embed_secret_provider() if self._embed_secret_provider is not None else chat_engine.read_embed_secret()
        if not secret:
            raise ConnectError(409, "engine_not_configured", "The local chat engine embed secret is not configured")
        return secret

    def _sync_secret_request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        timeout: float = 8.0,
        origin: str | None = None,
        expected_pid: int | None = None,
        expected_process_token: str | None = None,
    ) -> dict[str, Any]:
        resolved_origin = origin if origin is not None else self.resolve_engine_origin()[0]
        secret = self._get_embed_secret()
        headers = {
            chat_engine.EMBED_HEADER: secret,
            "Accept": "application/json",
        }
        try:
            with _owned_sync_http_client(
                timeout,
                expected_pid=expected_pid,
                expected_process_token=expected_process_token,
            ) as client:
                kwargs: dict[str, Any] = {"headers": headers}
                if json_body is not None:
                    kwargs["json"] = dict(json_body)
                resp = client.request(method, resolved_origin + path, **kwargs)
        except chat_engine.PeerNotVerified as exc:
            raise ConnectError(502, "engine_unverified", chat_engine.PEER_UNVERIFIED) from exc
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise EngineNotAsked(f"Could not reach local chat engine: {type(exc).__name__}") from exc
        except (httpx.HTTPError, OSError) as exc:
            raise ConnectError(502, "engine_unreachable", f"Could not reach local chat engine: {type(exc).__name__}") from exc

        try:
            doc = resp.json()
        except ValueError:
            doc = None

        if resp.status_code >= 400:
            code = "engine_error"
            msg = f"Local chat engine returned {resp.status_code}"
            if isinstance(doc, dict):
                err = doc.get("error")
                if isinstance(err, dict):
                    code = str(err.get("code") or code)
                    msg = str(err.get("message") or msg)
                elif isinstance(doc.get("detail"), str):
                    msg = doc["detail"]
            raise ConnectError(resp.status_code, code, msg)

        if not isinstance(doc, dict):
            raise ConnectError(502, "engine_bad_answer", "Local chat engine returned non-object JSON")
        return doc

    async def get_connect_info(
        self,
        *,
        origin: str | None = None,
        expected_pid: int | None = None,
        expected_process_token: str | None = None,
    ) -> dict[str, Any]:
        if self._connect_info_fn is not None:
            return await self._connect_info_fn()
        return await asyncio.to_thread(
            self._sync_secret_request,
            "GET",
            "/api/nabla/connect-info",
            origin=origin,
            expected_pid=expected_pid,
            expected_process_token=expected_process_token,
        )

    async def verify_connect_capability(
        self,
        *,
        origin: str | None = None,
        expected_pid: int | None = None,
        expected_process_token: str | None = None,
    ) -> dict[str, Any]:
        """Fail closed if the local chat engine does not advertise D684 Connect protocol >= 1."""
        info = await self.get_connect_info(
            origin=origin,
            expected_pid=expected_pid,
            expected_process_token=expected_process_token,
        )
        proto = info.get("connectProtocolVersion")
        if proto is None:
            proto = info.get("connect_protocol_version")
        try:
            ver = int(proto) if proto is not None and not isinstance(proto, bool) else 0
        except (ValueError, TypeError):
            ver = 0
        if ver < 1:
            raise ConnectError(
                409,
                "engine_connect_unsupported",
                "The local chat engine does not support Nabla Connect (connectProtocolVersion >= 1 required). Update the chat engine first.",
            )
        return info

    async def ensure_code_pairing_supported(self, *, strict: bool = False) -> None:
        """일회용 페어링 코드를 쓰기 전에 로컬 Chat 엔진이 단일 자격 회수(credentialId)를 지원하는지 미리 검증한다."""
        try:
            await self.verify_connect_capability()
        except ConnectError as exc:
            if exc.code == "engine_connect_unsupported" or strict:
                raise
            return

        if (
            "withdraw_credential" in self.__dict__
            or self._mint_credential_fn is not None
            or "create_pairing_credential" in self.__dict__
        ):
            return

        inst_key = self.current_engine_instance_key()
        cacheable = bool(inst_key[0] and (inst_key[1] or inst_key[3]))
        if cacheable and self._code_pairing_verified_key == inst_key:
            return

        probe_id = "__nabla_connect_probe__"
        try:
            doc = await self.withdraw_credential(probe_id)
        except ConnectError as exc:
            if exc.status in (400, 404, 405, 422):
                raise ConnectError(
                    409,
                    "engine_connect_unsupported",
                    "The local chat engine does not support one-time pairing codes. Update the chat engine first.",
                ) from exc
            if strict:
                raise
            return

        # Chat 이 자격 하나하나가 어떻게 됐는지 답할 수 있을 때만 코드를 보여 준다(D725).
        if _read_credential_withdrawal(doc, probe_id).outcome != "not_found":
            raise ConnectError(
                409,
                "engine_connect_unsupported",
                "The local chat engine does not support one-time pairing codes. Update the chat engine first.",
            )
        if cacheable:
            self._code_pairing_verified_key = inst_key

    @staticmethod
    def _build_pairing_credential_body(
        *,
        label: str,
        role: str,
        ttl_seconds: int,
        device_thumbprint: str | None = None,
        enable_linked_environments: bool | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"label": label, "role": role, "ttlSeconds": int(ttl_seconds)}
        if device_thumbprint:
            body["deviceThumbprint"] = str(device_thumbprint)
        if role == "peer":
            body["enableLinkedEnvironments"] = (
                True if enable_linked_environments is None else bool(enable_linked_environments)
            )
        elif enable_linked_environments is not None:
            body["enableLinkedEnvironments"] = bool(enable_linked_environments)
        return body

    def start_pairing_credential_future(
        self,
        *,
        label: str,
        role: str = "client",
        ttl_seconds: int = cp.CREDENTIAL_TTL_S,
        device_thumbprint: str | None = None,
        enable_linked_environments: bool | None = None,
    ) -> asyncio.Future[dict[str, Any]]:
        """Start Engine credential minting and return a Future that stays pending until the call finishes.

        For the real sync HTTP path (``run_in_executor``), awaiting via ``asyncio.shield(fut)``
        guarantees cancelling the caller coroutine does NOT detach tracking from the still-running
        worker thread.
        """
        loop = asyncio.get_running_loop()
        if self._mint_credential_fn is not None or "create_pairing_credential" in self.__dict__:
            return asyncio.create_task(
                self.create_pairing_credential(
                    label=label,
                    role=role,
                    ttl_seconds=ttl_seconds,
                    device_thumbprint=device_thumbprint,
                    enable_linked_environments=enable_linked_environments,
                )
            )
        body = self._build_pairing_credential_body(
            label=label,
            role=role,
            ttl_seconds=ttl_seconds,
            device_thumbprint=device_thumbprint,
            enable_linked_environments=enable_linked_environments,
        )
        return loop.run_in_executor(
            None,
            lambda: self._sync_secret_request(
                "POST",
                "/api/nabla/connect-pairing-credential",
                json_body=body,
            ),
        )

    async def create_pairing_credential(
        self,
        *,
        label: str,
        role: str = "client",
        ttl_seconds: int = cp.CREDENTIAL_TTL_S,
        device_thumbprint: str | None = None,
        enable_linked_environments: bool | None = None,
    ) -> dict[str, Any]:
        if self._mint_credential_fn is not None:
            sig = inspect.signature(self._mint_credential_fn)
            has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
            kwargs: dict[str, Any] = {}
            if "device_thumbprint" in sig.parameters or has_var_kw:
                kwargs["device_thumbprint"] = device_thumbprint
            if "enable_linked_environments" in sig.parameters:
                kwargs["enable_linked_environments"] = (
                    (True if enable_linked_environments is None else bool(enable_linked_environments))
                    if role == "peer"
                    else enable_linked_environments
                )
            return await self._mint_credential_fn(label, role, ttl_seconds, **kwargs)
        body = self._build_pairing_credential_body(
            label=label,
            role=role,
            ttl_seconds=ttl_seconds,
            device_thumbprint=device_thumbprint,
            enable_linked_environments=enable_linked_environments,
        )
        return await asyncio.to_thread(
            self._sync_secret_request,
            "POST",
            "/api/nabla/connect-pairing-credential",
            json_body=body,
        )

    def _register_in_flight_revoke(self, keys: Sequence[str], fut: asyncio.Future[Any]) -> None:
        clean_keys = [k for k in dict.fromkeys(keys) if k]
        if not clean_keys:
            return
        for key in clean_keys:
            self._in_flight_revokes.setdefault(key, set()).add(fut)

        def _discard(done_fut: asyncio.Future[Any]) -> None:
            for key in clean_keys:
                cur = self._in_flight_revokes.get(key)
                if cur is not None:
                    cur.discard(done_fut)
                    if not cur:
                        self._in_flight_revokes.pop(key, None)
            if not done_fut.cancelled():
                _ = done_fut.exception()

        fut.add_done_callback(_discard)

    def has_in_flight_revokes(self, *keys: str | None) -> bool:
        for k in keys:
            if isinstance(k, str) and k.strip():
                bucket = self._in_flight_revokes.get(k.strip())
                if bucket and any(not fut.done() for fut in list(bucket)):
                    return True
        return False

    async def wait_in_flight_revokes(
        self,
        *keys: str | None,
        timeout: float = cp.MINT_TIMEOUT_S,
    ) -> bool:
        clean_keys = [k.strip() for k in keys if isinstance(k, str) and k.strip()]
        if not clean_keys:
            return True
        deadline = time.monotonic() + max(0.0, float(timeout))
        seen: set[asyncio.Future[Any]] = set()
        while True:
            pending: list[asyncio.Future[Any]] = []
            for key in clean_keys:
                for fut in list(self._in_flight_revokes.get(key) or ()):
                    if fut not in seen:
                        pending.append(fut)
            if not pending:
                return not self.has_in_flight_revokes(*clean_keys)
            for fut in pending:
                seen.add(fut)
                remaining = deadline - time.monotonic()
                if remaining <= 0 and not fut.done():
                    return False
                try:
                    if not fut.done():
                        await asyncio.wait_for(asyncio.shield(fut), timeout=max(0.001, remaining))
                except asyncio.TimeoutError:
                    return False
                except Exception:  # noqa: BLE001
                    pass

    def _sync_revoke_engine_client(self, thumbprint: str, cid: str) -> bool:
        body: dict[str, Any] = {}
        if thumbprint:
            body["deviceThumbprint"] = thumbprint
        if cid:
            body["clientId"] = cid
        doc = self._sync_secret_request(
            "POST",
            "/api/nabla/connect-clients/revoke",
            json_body=body,
        )
        revoked = bool(doc.get("revoked", doc.get("ok", False)))
        if not revoked and thumbprint and cid and cid != thumbprint:
            doc2 = self._sync_secret_request(
                "POST",
                "/api/nabla/connect-clients/revoke",
                json_body={"clientId": cid},
            )
            revoked = bool(doc2.get("revoked", doc2.get("ok", False)))
        # A `device` answer covers everything Engine ever gave this device: `revoked: false` means nothing was left.
        return revoked or doc.get("kind") == "device"

    async def revoke_engine_client(
        self,
        device_thumbprint: str,
        *,
        client_id: str | None = None,
    ) -> bool:
        thumbprint = (device_thumbprint or "").strip() if isinstance(device_thumbprint, str) else ""
        cid = (client_id or "").strip() if isinstance(client_id, str) else ""
        if not thumbprint and not cid:
            return False
        keys = [k for k in (thumbprint, cid) if k]
        loop = asyncio.get_running_loop()
        if self._revoke_client_fn is not None:
            marker: asyncio.Future[None] = loop.create_future()
            self._register_in_flight_revoke(keys, marker)
            try:
                return bool(await self._revoke_client_fn(cid or thumbprint))
            finally:
                if not marker.done():
                    marker.set_result(None)
        fut = loop.run_in_executor(None, self._sync_revoke_engine_client, thumbprint, cid)
        self._register_in_flight_revoke(keys, fut)
        return bool(await asyncio.shield(fut))

    async def withdraw_credential(self, credential_id: str) -> Any:
        """Chat 에 자격 하나를 거두라고 하고 그 답을 그대로 돌려준다. Chat 이 요청을 거절하면 예외를 낸다."""
        return await asyncio.to_thread(
            self._sync_secret_request,
            "POST",
            "/api/nabla/connect-clients/revoke",
            json_body={"credentialId": credential_id},
            timeout=3.0,  # 앱이 닫히는 중일 수 있다
        )

    async def try_withdraw_credential(self, credential_id: str | None) -> CredentialWithdrawal:
        """자격 하나를 거두고, Chat 이 그 자격에 대해 말한 상태만 믿는다(D725).

        ``revoked: false`` 하나로는 쓰였는지 이미 거둬졌는지 알 수 없다. 그래서 ``state`` 와 ``credentialId`` 가 맞는 답만
        읽고, 소비는 그 자격이 연 세션(``consumedBy``)으로만 따진다. 같은 기기 키의 다른 세션은 보지 않는다.
        """
        cred_id = credential_id.strip() if isinstance(credential_id, str) else ""
        if not cred_id:
            return CredentialWithdrawal("unsupported")
        try:
            doc = await self.withdraw_credential(cred_id)
        except ConnectError as exc:
            return CredentialWithdrawal("unsupported" if exc.status in (400, 404, 405, 422) else "engine_error")
        except Exception:  # noqa: BLE001
            return CredentialWithdrawal("engine_error")
        return _read_credential_withdrawal(doc, cred_id)

    async def list_peer_links(self) -> dict[str, Any]:
        if self._list_peer_links_fn is not None:
            return await self._list_peer_links_fn()
        return await asyncio.to_thread(self._sync_secret_request, "GET", "/api/nabla/peer-links")

    async def link_peer(
        self,
        *,
        origin: str,
        expected_environment_id: str,
        label: str,
        pairing_token: str,
    ) -> dict[str, Any]:
        if self._link_peer_fn is not None:
            return await self._link_peer_fn(origin, expected_environment_id, label, pairing_token)
        # 취소해도 작업 스레드는 계속 돈다. 쓰기가 끝나야 다음 철회나 위임에 잠금을 넘긴다.
        return await _to_the_end(asyncio.to_thread(
            self._sync_secret_request,
            "POST",
            "/api/nabla/peer-links/link",
            json_body={
                "origin": origin,
                "expectedEnvironmentId": expected_environment_id,
                "label": label,
                "pairingToken": pairing_token,
            },
            timeout=20.0,
        ))

    async def unlink_peer(self, environment_id: str) -> dict[str, Any]:
        if self._unlink_peer_fn is not None:
            return await self._unlink_peer_fn(environment_id)
        return await _to_the_end(asyncio.to_thread(
            self._sync_secret_request,
            "DELETE",
            f"/api/nabla/peer-links/{quote(environment_id, safe='')}",
        ))

    async def _collect_raw_direct_endpoint_candidates(
        self,
        *,
        include_loopback: bool = False,
        connect_info: Mapping[str, Any] | None = None,
    ) -> tuple[list[str], Mapping[str, Any] | None, ConnectError | None]:
        """Collect raw Direct endpoint candidate URLs along with connect-info (if fetched) and any error."""
        candidates: list[str] = []
        effective_info: Mapping[str, Any] | None = connect_info
        info_error: ConnectError | None = None
        if self._direct_endpoints_provider is not None:
            candidates.extend(str(ep) for ep in self._direct_endpoints_provider())
        else:
            port = self.try_engine_port()
            if port is not None:
                candidates.extend(_discover_local_private_endpoints(port))
            else:
                candidates.extend(_discover_local_private_endpoints(0))
            if effective_info is None:
                try:
                    effective_info = await self.get_connect_info()
                except ConnectError as exc:
                    info_error = exc
            if effective_info is not None:
                for ep in effective_info.get("directEndpoints") or []:
                    if isinstance(ep, str):
                        candidates.append(ep)
                    elif isinstance(ep, Mapping):
                        url = ep.get("httpsBaseUrl") or ep.get("httpBaseUrl") or ep.get("url")
                        if isinstance(url, str) and url.strip():
                            candidates.append(url)
            if include_loopback and port is not None:
                candidates.append(f"http://127.0.0.1:{port}")
        return candidates, effective_info, info_error

    async def discover_direct_endpoints(
        self,
        *,
        direct_mode: str,
        include_loopback: bool = False,
        connect_info: Mapping[str, Any] | None = None,
    ) -> list[str]:
        """Return validated transport-authenticated Direct endpoints ONLY when ``direct_mode == 'private'``."""
        if direct_mode != "private":
            return []
        candidates, _, _ = await self._collect_raw_direct_endpoint_candidates(
            include_loopback=include_loopback,
            connect_info=connect_info,
        )
        valid: list[str] = []
        for ep in candidates:
            ok, norm = cp.validate_direct_endpoint_url(ep, allow_loopback=include_loopback)
            if not ok:
                continue
            auth_ok, _ = _is_transport_authenticated_direct_origin(norm)
            if auth_ok and norm not in valid:
                valid.append(norm)
        return valid[:16]

    async def _probe_pairing_https_endpoint_detailed(self, norm_url: str) -> tuple[bool, str | None]:
        """Verify an HTTPS endpoint passes the full browser Add-environment CORS + Bearer consumer path.

        Returns ``(True, None)`` when all four Fetch consumer steps pass, or ``(False, reason_code)``
        distinguishing TLS certificate trust, TLS handshake, Mode 2 browser-proxy refusal, CORS
        restrictions, outdated engine 404, non-private SSRF resolution, and reachability failures.
        """
        if self._pairing_https_probe is not None:
            try:
                result = await self._pairing_https_probe(norm_url)
                if isinstance(result, tuple) and len(result) == 2:
                    passed = bool(result[0])
                    return (True, None) if passed else (False, str(result[1] or "probe_failed"))
                if isinstance(result, str):
                    return False, result
                return (True, None) if bool(result) else (False, "probe_failed")
            except Exception as exc:  # noqa: BLE001
                return False, _classify_direct_probe_exception(exc)

        probe_origin = f"https://probe-{secrets.token_hex(8)}.invalid"

        def _allows_any_browser_origin(resp: httpx.Response) -> bool:
            acao = (resp.headers.get("access-control-allow-origin") or "").strip()
            acac = (resp.headers.get("access-control-allow-credentials") or "").strip().lower()
            return acao == "*" and acac != "true"

        def _allows_csv_token(
            resp: httpx.Response,
            header_name: str,
            expected_lower: str,
            *,
            allow_wildcard: bool,
        ) -> bool:
            tokens = {
                tok.strip().lower()
                for tok in (resp.headers.get(header_name) or "").split(",")
                if tok.strip()
            }
            if expected_lower in tokens:
                return True
            return allow_wildcard and "*" in tokens

        try:
            async with _direct_tls_http_client(
                2.0,
                connect_timeout=1.0,
                ssl_context=self._direct_ssl_context,
            ) as client:
                # 1. Preflight for POST /oauth/token with content-type
                token_preflight = await client.options(
                    f"{norm_url}/oauth/token",
                    headers={
                        "Origin": probe_origin,
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "content-type",
                    },
                )
                if token_preflight.status_code == 403:
                    return False, _classify_direct_http_403(token_preflight)
                if token_preflight.status_code == 404:
                    return False, "engine_outdated"
                if token_preflight.status_code not in (200, 204):
                    return False, "probe_failed"
                if (
                    not _allows_any_browser_origin(token_preflight)
                    or not _allows_csv_token(
                        token_preflight,
                        "access-control-allow-methods",
                        "post",
                        allow_wildcard=True,
                    )
                    or not _allows_csv_token(
                        token_preflight,
                        "access-control-allow-headers",
                        "content-type",
                        allow_wildcard=True,
                    )
                ):
                    return False, "cors_blocked"

                # 2. Actual credential-free POST /oauth/token response CORS check
                token_post = await client.post(
                    f"{norm_url}/oauth/token",
                    headers={
                        "Origin": probe_origin,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    json={},
                )
                if token_post.status_code == 403:
                    return False, _classify_direct_http_403(token_post)
                if token_post.status_code == 404:
                    return False, "engine_outdated"
                if token_post.status_code not in (400, 401):
                    return False, "probe_failed"
                if not _allows_any_browser_origin(token_post):
                    return False, "cors_blocked"

                # 3. Preflight for GET /api/auth/session with Authorization header (must be explicit, never '*')
                session_preflight = await client.options(
                    f"{norm_url}/api/auth/session",
                    headers={
                        "Origin": probe_origin,
                        "Access-Control-Request-Method": "GET",
                        "Access-Control-Request-Headers": "authorization",
                    },
                )
                if session_preflight.status_code == 403:
                    return False, _classify_direct_http_403(session_preflight)
                if session_preflight.status_code == 404:
                    return False, "engine_outdated"
                if session_preflight.status_code not in (200, 204):
                    return False, "probe_failed"
                if (
                    not _allows_any_browser_origin(session_preflight)
                    or not _allows_csv_token(
                        session_preflight,
                        "access-control-allow-methods",
                        "get",
                        allow_wildcard=True,
                    )
                    or not _allows_csv_token(
                        session_preflight,
                        "access-control-allow-headers",
                        "authorization",
                        allow_wildcard=False,
                    )
                ):
                    return False, "cors_blocked"

                # 4. Actual GET /api/auth/session with Bearer header (rejects Mode 2 403 refusal)
                session_resp = await client.get(
                    f"{norm_url}/api/auth/session",
                    headers={
                        "Origin": probe_origin,
                        "Authorization": "Bearer nabla-pairing-probe-invalid",
                        "Accept": "application/json",
                    },
                )
                if session_resp.status_code == 403:
                    return False, _classify_direct_http_403(session_resp)
                if session_resp.status_code == 404:
                    return False, "engine_outdated"
                if session_resp.status_code not in (200, 401):
                    return False, "probe_failed"
                if not _allows_any_browser_origin(session_resp):
                    return False, "cors_blocked"
                return True, None
        except (httpx.HTTPError, OSError, ConnectError) as exc:
            return False, _classify_direct_probe_exception(exc)

    async def _probe_pairing_https_endpoint(self, norm_url: str) -> bool:
        """Verify an HTTPS endpoint passes the full browser Add-environment CORS + Bearer consumer path.

        Checks all four browser Fetch steps over SSRF-pinned TLS using a synthetic non-loopback
        ``Origin`` header so localhost/dev allowlists are rejected:
          1. Cross-origin ``OPTIONS /oauth/token`` preflight allowing ``Access-Control-Allow-Origin: *``,
             ``POST``, and ``content-type``.
          2. Credential-free cross-origin ``POST /oauth/token`` (empty JSON body -> 400/401, not 403)
             returning ``Access-Control-Allow-Origin: *``.
          3. Cross-origin ``OPTIONS /api/auth/session`` preflight allowing ``Access-Control-Allow-Origin: *``,
             ``GET``, and explicit ``authorization`` (Fetch forbids matching ``Authorization`` via ``*``).
          4. Cross-origin ``GET /api/auth/session`` with ``Authorization: Bearer`` returning 200/401
             (not 403 Mode 2 Tailscale Serve refusal) with ``Access-Control-Allow-Origin: *``.
        """
        passed, _ = await self._probe_pairing_https_endpoint_detailed(norm_url)
        return passed

    async def list_lan_endpoints_with_diagnostics(
        self,
        *,
        direct_mode: str,
        connect_info: Mapping[str, Any] | None = None,
        connect_info_error: ConnectError | None = None,
        engine_connect_supported: bool | None = None,
    ) -> tuple[list[dict[str, str]], dict[str, Any] | None]:
        """Return ``(verified_https_endpoints, diagnostic)`` when ``direct_mode == 'private'``.

        Diagnostic-only metadata explains why no verified HTTPS endpoint is ready without changing
        which endpoints are accepted or advertised.
        """
        if direct_mode != "private":
            return [], None

        raw_urls: list[str] = []
        effective_info: Mapping[str, Any] | None = connect_info
        local_info_error: ConnectError | None = connect_info_error
        if self._direct_endpoints_provider is not None:
            raw_urls.extend(str(ep) for ep in self._direct_endpoints_provider())
        else:
            raw_env = (os.environ.get(_DIRECT_ENDPOINTS_ENV) or "").strip()
            if raw_env:
                raw_urls.extend(part.strip() for part in raw_env.split(",") if part.strip())
            if effective_info is None and local_info_error is None:
                try:
                    effective_info = await self.get_connect_info()
                except ConnectError as exc:
                    local_info_error = exc
            if effective_info is not None:
                for ep in effective_info.get("directEndpoints") or []:
                    if isinstance(ep, str) and ep.strip():
                        raw_urls.append(ep.strip())
                    elif isinstance(ep, Mapping):
                        for key in ("httpsBaseUrl", "httpBaseUrl", "url"):
                            url = ep.get(key)
                            if isinstance(url, str) and url.strip():
                                raw_urls.append(url.strip())

        https_candidates: list[str] = []
        https_seen: set[str] = set()
        cleartext_seen: set[str] = set()
        for raw_url in raw_urls:
            ok_tls, norm_tls = cp.validate_direct_endpoint_url(raw_url, allow_loopback=False)
            if not ok_tls:
                if norm_tls == "direct_tls_required":
                    cleartext_seen.add(raw_url.strip())
                continue
            auth_ok, _ = _is_transport_authenticated_direct_origin(norm_tls)
            if auth_ok and norm_tls not in https_seen:
                https_seen.add(norm_tls)
                https_candidates.append(norm_tls)

        verified_https: list[dict[str, str]] = []
        failure_reasons: list[str] = []
        if https_candidates:
            probe_results = await asyncio.gather(
                *(self._probe_pairing_https_endpoint_detailed(url) for url in https_candidates),
                return_exceptions=True,
            )
            for url, result in zip(https_candidates, probe_results):
                if isinstance(result, tuple) and len(result) == 2 and result[0] is True:
                    verified_https.append({"url": url, "kind": "https"})
                elif isinstance(result, tuple) and len(result) == 2:
                    failure_reasons.append(str(result[1] or "probe_failed"))
                elif isinstance(result, BaseException):
                    failure_reasons.append(_classify_direct_probe_exception(result))
                else:
                    failure_reasons.append("probe_failed")

        if verified_https:
            return verified_https[:16], None

        effective_supported = engine_connect_supported
        if effective_supported is None:
            if effective_info is not None:
                effective_supported = _parse_engine_connect_supported(effective_info)
            elif local_info_error is not None and (
                local_info_error.code == "engine_connect_unsupported" or local_info_error.status == 404
            ):
                effective_supported = False

        if effective_supported is False:
            diag = _build_direct_pairing_diagnostic(
                "engine_outdated",
                cleartext_candidates=len(cleartext_seen),
                https_candidates=len(https_candidates),
            )
        elif not https_candidates and local_info_error is not None and not cleartext_seen:
            diag = _build_direct_pairing_diagnostic(
                "engine_unreachable",
                cleartext_candidates=0,
                https_candidates=0,
            )
        elif not https_candidates:
            diag = _build_direct_pairing_diagnostic(
                "https_not_configured",
                cleartext_candidates=len(cleartext_seen),
                https_candidates=0,
            )
        else:
            primary_reason = _pick_primary_direct_probe_failure(failure_reasons)
            diag = _build_direct_pairing_diagnostic(
                primary_reason,
                cleartext_candidates=len(cleartext_seen),
                https_candidates=len(https_candidates),
            )
        return [], diag

    async def list_lan_endpoints(
        self,
        *,
        direct_mode: str,
    ) -> list[dict[str, str]]:
        """Return authenticated, consumer-verified HTTPS pairing endpoints when ``direct_mode == 'private'``.

        Plain ``http://`` URLs (including RFC1918 LAN and 100.64.0.0/10 CGNAT addresses) are NEVER
        advertised for browser pairing links because the receiving browser cannot verify that its
        outbound network route is encrypted (e.g., ISP/VPN CGNAT conflicts), which would expose the
        one-time pairing code and long-lived Bearer token in plaintext. Only verified ``https://``
        endpoints that pass ``_probe_pairing_https_endpoint`` are returned.
        """
        verified_https, _ = await self.list_lan_endpoints_with_diagnostics(direct_mode=direct_mode)
        return verified_https


# ── Host Outbound Tunnel Daemon ───────────────────────────────────────────────


@dataclass
class _HostHttpStream:
    method: str
    path: str
    headers: list[tuple[str, str]]
    body_chunks: list[bytes] = field(default_factory=list)
    body_bytes: int = 0
    ended: bool = False
    task: asyncio.Task[None] | None = None
    question: connect_own.Question | None = None  # for this app itself, not for its chat engine (D883)


@dataclass
class _HostWsStream:
    ws: Any | None = None
    reader_task: asyncio.Task[None] | None = None
    takes_parts: bool = False  # the connecting app puts a large message together itself (D816)
    held: bytearray = field(default_factory=bytearray)  # the parts of a message whose end has not come yet

    async def hang_up(self, code: int = 1000, reason: str = "") -> None:
        if self.ws is not None:
            with suppress(Exception):  # A screen that gave no code comes as 1005, which cannot be sent on. Ending the reader closes too.
                await self.ws.close(code=code, reason=reason)


def _set_event() -> asyncio.Event:
    event = asyncio.Event()
    event.set()
    return event


@dataclass
class _HostTunnelSession:
    session_uuid: bytes
    client_jkt: str
    cipher: cp.TunnelCipher | None = None
    handshake_done: bool = False
    handshake_state: str = "await_hello"
    pending_cipher: cp.TunnelCipher | None = None
    pending_client_hs: cp.ClientHandshake | None = None
    pending_host_hs: cp.HostHandshake | None = None
    buffered_body_bytes: int = 0
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    http_streams: dict[int, _HostHttpStream] = field(default_factory=dict)
    ws_streams: dict[int, _HostWsStream] = field(default_factory=dict)
    draining_tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    flowing: asyncio.Event = field(default_factory=_set_event)  # cleared while the Relay holds enough for this device (D815)

    @property
    def session_id(self) -> str:
        return self.session_uuid.hex()

    @property
    def active_stream_count(self) -> int:
        return len(self.http_streams) + len(self.ws_streams) + len(self.draining_tasks)

    def release_body_budget(self, hs: _HostHttpStream) -> None:
        """Idempotently clear queued body chunks and release ``hs.body_bytes`` from ``buffered_body_bytes``."""
        hs.body_chunks.clear()
        if hs.body_bytes > 0:
            self.buffered_body_bytes = max(0, self.buffered_body_bytes - hs.body_bytes)
            hs.body_bytes = 0

    release_http_stream_bytes = release_body_budget

    def pop_http_stream_if(self, stream_id: int, hs: _HostHttpStream) -> bool:
        if self.http_streams.get(stream_id) is hs:
            del self.http_streams[stream_id]
            return True
        return False

    def pop_ws_stream_if(self, stream_id: int, ws_stream: _HostWsStream) -> bool:
        if self.ws_streams.get(stream_id) is ws_stream:
            del self.ws_streams[stream_id]
            return True
        return False

    def track_draining_task(self, task: asyncio.Task[Any]) -> None:
        if not task.done():
            self.draining_tasks.add(task)
            task.add_done_callback(self.draining_tasks.discard)

    async def close_all_streams(self) -> None:
        tasks: list[asyncio.Task[Any]] = []
        for hs in list(self.http_streams.values()):
            if hs.task is not None and not hs.task.done():
                hs.task.cancel()
                tasks.append(hs.task)
            else:
                self.release_body_budget(hs)
        self.http_streams.clear()
        for ws_stream in list(self.ws_streams.values()):
            if ws_stream.reader_task is not None and not ws_stream.reader_task.done():
                ws_stream.reader_task.cancel()
                tasks.append(ws_stream.reader_task)
            tasks.append(asyncio.create_task(ws_stream.hang_up()))
        self.ws_streams.clear()
        for t in list(self.draining_tasks):
            if not t.done():
                t.cancel()
                tasks.append(t)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.draining_tasks.clear()
        self.buffered_body_bytes = 0


@dataclass
class _ProvisionalPairing:
    """전달이 확정되기 전인 새 기기(코드 페어링·초기 승인)의 수명주기 상태."""

    client_jkt: str
    req_id: str | None
    offer: connect_pairing._Offer | None
    credential_id: str | None
    engine_client_id: str | None
    client_device_id: str = ""
    client_label: str = ""
    client_jwk: Mapping[str, Any] = field(default_factory=dict)
    sent_to_relay: bool = False
    delivery_task: asyncio.Task[None] | None = field(default=None, repr=False)
    human_approved: bool = False
    connection_unchanged: Callable[[str], bool] = field(default=lambda _: True, repr=False)
    # "delivering" -> "tunnel_confirmed" | "cancelling" | "confirmed" | "revoked"
    phase: str = "delivering"

    def begin_cancel(self) -> bool:
        if self.phase == "delivering":
            self.phase = "cancelling"
            return True
        return False


@dataclass(frozen=True)
class _MintDelivery:
    """이미 승인된 기기에게 줄 답이 나갈 때까지 들고 있는 것. 답이 못 나가면 이 자격 하나만 거둔다."""

    credential_id: str | None = None
    engine_client_id: str | None = None
    on_delivery: Callable[[], None] | None = field(default=None, repr=False)
    over: Callable[[], dict[str, Any] | None] = field(default=lambda: None, repr=False)


class _RequestOver(Exception):
    """답을 보내기 바로 앞에서 보니 그 요청이 이미 끝났다. ``answer`` 를 대신 보낸다."""

    def __init__(self, answer: dict[str, Any]) -> None:
        super().__init__(answer["status"])
        self.answer = answer


@dataclass
class _ArrivingHook:
    """바깥 서비스의 요청(D824) 가운데 본문이 아직 다 오지 않은 것."""

    facts: dict[str, Any] = field(repr=False)
    size: int
    give_up: asyncio.TimerHandle
    body: bytearray = field(default_factory=bytearray, repr=False)


def _parse_removed_device_notice(item: Any, *, self_device_id: str) -> tuple[str, int] | None:
    """릴레이가 보낸 지운 컴퓨터 알림 한 줄의 모양을 확인한다(D924). 자기 자신이나 어긋난 줄은 버린다."""
    if not isinstance(item, Mapping):
        return None
    device_id = item.get("device_id")
    removed_at = item.get("removed_at")
    if (
        not isinstance(device_id, str)
        or not device_id
        or len(device_id) > 128
        or any(ch.isspace() or ord(ch) < 32 for ch in device_id)
        or device_id == self_device_id
    ):
        return None
    if type(removed_at) is not int or removed_at <= 0 or removed_at > (1 << 62):
        return None
    return device_id, removed_at


class HostTunnelRunner:
    """Maintains the Host's persistent outbound WSS tunnel to the Relay."""

    def __init__(
        self,
        store: ConnectStore,
        engine: LocalEngineBridge,
        *,
        refresh_auth_fn: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
        on_pending_revocation: Callable[[], None] | None = None,
        on_schedule_revocation_retry: Callable[[], None] | None = None,
        retry_interval_provider: Callable[[], float] | None = None,
        connection_guard: Callable[[], Callable[[str], bool]] | None = None,
        on_device_removed: Callable[[str, str, str, int], Awaitable[None]] | None = None,
        heartbeat_interval_s: float = _HEARTBEAT_INTERVAL_S,
        backoff_initial_s: float = 0.5,
        backoff_max_s: float = 30.0,
    ) -> None:
        self.store = store
        self.engine = engine
        self._refresh_auth_fn = refresh_auth_fn
        self._on_pending_revocation = on_pending_revocation
        self._on_schedule_revocation_retry = on_schedule_revocation_retry
        self._retry_interval_provider = retry_interval_provider or (lambda: _REVOCATION_FLUSH_INTERVAL_S)
        self._connection_guard = connection_guard or (lambda: lambda _: True)
        self._on_device_removed = on_device_removed
        self._heartbeat_interval_s = float(heartbeat_interval_s)
        self._backoff_initial_s = float(backoff_initial_s)
        self._backoff_max_s = float(backoff_max_s)

        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._retry_event = asyncio.Event()
        self._ws: Any | None = None
        self._ws_send_lock = asyncio.Lock()
        self._heartbeats: OrderedDict[int, asyncio.Event] = OrderedDict()  # sent and not answered yet, oldest first
        self._next_heartbeat_id: int = 0
        self._ws_frames_written: int = 0
        self._connected = False
        self._connected_at = 0.0
        self._heard_at = 0.0
        self._connected_event = asyncio.Event()
        self._last_relay_ack: tuple[float, int | None] | None = None
        self._sessions: dict[bytes, _HostTunnelSession] = {}
        self._jwks_lock = asyncio.Lock()
        self._jwks_cache: dict[str, Any] | None = None
        self._jwks_relay_url: str = ""
        self._jwks_fetched_at: float = 0.0
        self._jwks_last_forced: float = 0.0
        self._last_engine_env_id: str | None = None
        self._last_engine_signing_pub: str | None = None
        self.refusal: str | None = None  # Why the relay did not take this computer the last time, if a person can change it.
        self.asked_here = False  # A person at this computer signed in or switched it on, which brings back a computer that was removed.
        self._verified_engine_target: VerifiedEngineTarget | None = None
        self._verified_engine_at: float = 0.0
        self._engine_verify_lock = asyncio.Lock()
        self._client_locks: dict[str, tuple[asyncio.Lock, int]] = {}
        self._in_flight_mints: dict[str, set[asyncio.Future[Any]]] = {}
        self._mint_cleanup_tasks: set[asyncio.Task[Any]] = set()
        self._orphan_engine_client_ids: set[str] = set()
        self._orphan_engine_credential_ids: set[str] = set()
        self._cred_owner_jkt: dict[str, str] = {}
        self._provisional_pending_revocations: set[str] = set()
        self._retry_next_at: dict[tuple[str, str], float] = {}
        self._retry_in_flight: set[tuple[str, str]] = set()
        self._mint_delivery_creds: dict[str, _MintDelivery] = {}
        self._mint_tasks: dict[asyncio.Task[Any], str] = {}  # one per request the Relay handed over, with its req_id
        self._draining_mint_tasks: set[asyncio.Task[Any]] = set()
        self._provisional: dict[str, _ProvisionalPairing] = {}
        # 재시작 전에 끝나지 못한 임시 승인. DB 기록은 그대로 두고, Chat 의 답을 받을 때까지 터널과 새 발급을 막는다.
        self._unsettled_provisional: dict[str, dict[str, Any]] = {}
        self._mcp_slots = asyncio.Semaphore(cp.ENGINE_MCP_CONCURRENCY)
        self.task_service = None
        self.app = None
        self.guests: connect_guest.GuestHandler | None = None        # 초대받은 사람을 맞는 쪽(D780). 사람 모듈이 없는 설치에서는 None 이고 문이 열리지 않는다
        self.guests_open = False                                     # 릴레이도 이 문을 안다
        self._door: connect_guest.GuestDoor | None = None
        self._guest_tasks: dict[str, asyncio.Task[Any]] = {}
        self.hooks: connect_hooks.HookHandler | None = None          # 바깥 서비스의 요청을 받는 쪽(D824). None 이면 문이 열리지 않는다
        self.hooks_open = False
        self.own: connect_own.Handler | None = None                  # 본인의 다른 컴퓨터가 이 앱에 직접 하는 부탁을 받는 쪽(D883). None 이면 이 문을 모르는 옛 판처럼 답한다
        self._hook_key = b""
        self._hook_requests: dict[str, _ArrivingHook | None] = {}    # None 은 처리기에 넘긴 것
        self._mcp_issuer: str | None = None
        self._mcp_delegation_only: bool = False
        self.engine_mcp_error: str | None = None
        self._last_direct_endpoints: list[str] = []
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self.pairing = connect_pairing.PairingDesk()
        self._load_persisted_cleanup()

    def _load_persisted_cleanup(self) -> None:
        """재시작 전에 남은 정리 일을 다시 든다. 아무것도 지우거나 기기 전체 철회로 바꾸지 않는다."""
        withdrawals = self.store.list_credential_withdrawals()
        for rec in withdrawals if isinstance(withdrawals, list) else ():
            cred_id = str(rec.get("credential_id") or "").strip()
            if not cred_id:
                continue
            self._orphan_engine_credential_ids.add(cred_id)
            owner = str(rec.get("client_jkt") or "").strip()
            if owner:
                self._cred_owner_jkt[cred_id] = owner
        unsettled = self.store.list_provisional_clients()
        for rec in unsettled if isinstance(unsettled, list) else ():
            jkt = str(rec.get("client_jkt") or "").strip()
            if jkt:
                self._unsettled_provisional[jkt] = dict(rec)

    def _track_credential(self, credential_id: str, client_jkt: str | None = None) -> None:
        """전달되지 못한 자격을 Chat 이 답할 때까지 들고 있는다. 기다리기 전에 먼저 DB 에 적는다."""
        if credential_id not in self._orphan_engine_credential_ids:
            self.store.add_credential_withdrawal(credential_id, client_jkt=client_jkt)
        self._orphan_engine_credential_ids.add(credential_id)
        if client_jkt:
            self._cred_owner_jkt[credential_id] = client_jkt

    def _untrack_credential(self, credential_id: str) -> None:
        self._orphan_engine_credential_ids.discard(credential_id)
        self._cred_owner_jkt.pop(credential_id, None)
        self.store.remove_credential_withdrawal(credential_id)

    def _promote_provisional(self, prov: _ProvisionalPairing, *, withdraw_credential: bool = False) -> None:
        """전달 또는 터널 사용이 확정된 임시 승인을 영구 승인(approved_clients)으로 승격한다.

        ``withdraw_credential`` 이면 이 임시 승인의 자격을 거둘 의무를 승격과 같은 트랜잭션에 적는다. 승격만 디스크에
        남고 의무가 사라지는 틈이 없다. 언제 다시 물을지는 부르는 쪽이 정한다.
        """
        cred_id = (prov.credential_id or "").strip() if withdraw_credential else ""
        self.store.promote_provisional_client(
            client_jkt=prov.client_jkt,
            keep_owner=prov.connection_unchanged(prov.client_device_id),
            client_device_id=prov.client_device_id,
            client_label=prov.client_label,
            client_jwk=prov.client_jwk,
            engine_client_id=prov.engine_client_id,
            withdraw_credential_id=cred_id or None,
        )
        if cred_id:
            self._orphan_engine_credential_ids.add(cred_id)
            self._cred_owner_jkt[cred_id] = prov.client_jkt
        self._let_in(prov.client_jkt)

    @property
    def provisional(self) -> set[str]:
        return {
            jkt
            for jkt, prov in self._provisional.items()
            if prov.phase == "delivering" and not prov.human_approved
        }

    def mark_human_approved(self, client_jkt: str) -> None:
        prov = self._provisional.get(client_jkt)
        if prov is not None:
            prov.human_approved = True
        if client_jkt in self._provisional_pending_revocations:
            self._provisional_pending_revocations.discard(client_jkt)
            self.store.remove_pending_revocation(client_jkt)
            self.clear_device_revocation_retry(client_jkt)

    def abort_provisional_for_revoke(self, client_jkt: str) -> bool:
        """명시적 Revoke 가 지연 중인 임시 전달의 client_lifecycle_lock 에 막히지 않도록 즉시 중단시킨다."""
        self._provisional_pending_revocations.discard(client_jkt)
        self.pairing.removed(client_jkt)
        prov = self._provisional.get(client_jkt)
        if prov is None:
            return False
        prov.human_approved = False
        self._begin_provisional_cancel(client_jkt)
        # 철회는 전송만 끊는다. 릴레이가 아직 기다리는 요청에는 거절을 돌려줘야 한다.
        if prov.delivery_task is not None:
            prov.delivery_task.cancel()
        return True

    def _begin_provisional_cancel(self, client_jkt: str) -> None:
        prov = self._provisional.get(client_jkt)
        if prov is None or prov.human_approved:
            return
        prov.begin_cancel()
        if prov.phase in ("cancelling", "revoked"):
            for sess in [s for s in self._sessions.values() if s.client_jkt == client_jkt]:
                self._spawn(self._close_session(sess, notify_relay=True, reason="client_not_approved", wait_notify=False))

    def _get_tunnel_client_jwk(self, client_jkt: str) -> dict[str, str] | None:
        if self.store.get_pending_revocation(client_jkt) is not None:
            return None
        prov = self._provisional.get(client_jkt)
        if prov is not None and not prov.human_approved:
            if prov.phase in ("cancelling", "revoked"):
                return None
            if prov.phase == "delivering":
                if prov.offer is not None and not self.pairing.is_offer_active(prov.offer, client_jkt):
                    self._begin_provisional_cancel(client_jkt)
                    return None
                return {str(k): str(v) for k, v in prov.client_jwk.items()} if prov.client_jwk else None
            if prov.phase in ("tunnel_confirmed", "confirmed"):
                return self.store.get_approved_client_jwk(client_jkt) or (
                    {str(k): str(v) for k, v in prov.client_jwk.items()} if prov.client_jwk else None
                )
            return None
        return self.store.get_approved_client_jwk(client_jkt)

    def _is_client_allowed_for_tunnel(self, client_jkt: str) -> bool:
        return self._get_tunnel_client_jwk(client_jkt) is not None

    def _lets_in(self, client_jkt: str) -> bool:
        """Whether this computer is on for others, and a person here lets that one in with Remote access. It can lose that with a session still open."""
        return (self._task is not None and not self._task.done()
                and self._is_client_allowed_for_tunnel(client_jkt) and not self.store.may_only_delegate(client_jkt))

    def _may_resume(self, client_jkt: str, owner_user_id: str) -> bool:
        approved = self.store.get_approved_client(client_jkt)
        return bool(owner_user_id and approved and approved["owner_user_id"] == owner_user_id and self._lets_in(client_jkt))

    def _may_ask(self, client_jkt: str) -> bool:
        # 답을 보낸 뒤에도 이어지는 일은 확인할 때마다 지금 로그인한 계정을 본다.
        auth = self.store.load_auth(self.store.get_settings()["relay_url"]) or {}
        return self._may_resume(client_jkt, (auth.get("account") or {}).get("user_id") or "")

    def _own_device(self, client_jkt: str) -> ingress.Device | None:
        """The computer behind a session, while this one lets it in."""
        row = self.store.get_approved_client(client_jkt) if self._may_ask(client_jkt) else None
        return (ingress.Device(client_jkt, str(row["client_device_id"]), str(row["client_label"]), partial(self._may_ask, client_jkt))
                if row is not None else None)

    def _confirm_provisional_via_tunnel(self, client_jkt: str) -> bool:
        if not self._is_client_allowed_for_tunnel(client_jkt):
            return False
        prov = self._provisional.get(client_jkt)
        if prov is not None and prov.phase == "delivering":
            prov.phase = "tunnel_confirmed"
            self._promote_provisional(prov)
        return True

    def _retry_interval_s(self) -> float:
        return max(0.01, float(self._retry_interval_provider()))

    def _defer_retry(self, key: tuple[str, str]) -> None:
        self._retry_next_at[key] = time.monotonic() + self._retry_interval_s()

    def _clear_retry(self, key: tuple[str, str]) -> None:
        self._retry_next_at.pop(key, None)

    def defer_device_revocation_retry(self, client_jkt: str) -> None:
        self._defer_retry(("device", client_jkt))

    def clear_device_revocation_retry(self, client_jkt: str) -> None:
        self._provisional_pending_revocations.discard(client_jkt)
        self._clear_retry(("device", client_jkt))

    def reset_revocation_backoff(self) -> None:
        self._retry_next_at.clear()

    def _notify_schedule_revocation_retry(self) -> None:
        cb = self._on_schedule_revocation_retry or self._on_pending_revocation
        if cb is not None:
            cb()

    @contextmanager
    def _retry_if_cut_short(self) -> Iterator[None]:
        """정리하던 작업이 기다리는 중에 취소되면 남은 일을 재시도 루프에 맡긴다.

        대기열은 이미 디스크에 있지만, 깨우지 않으면 재시도 루프는 다음 사건이나 재시작까지 잠들어 있다. 호스트 전체가
        멈추는 중이면 깨우기는 아무 일도 하지 않고, 다시 켤 때 대기열을 처음부터 훑는다.
        """
        try:
            yield
        except asyncio.CancelledError:
            self._notify_schedule_revocation_retry()
            raise

    def _credential_outlived(self, credential_id: str) -> bool:
        """그 자격이 받은 수명을 넘겨 Chat 이 더는 세션으로 바꿔 주지 않는지 본다.

        호스트는 늘 cp.CREDENTIAL_TTL_S 로 발급을 청하고, 회수 의무를 처음 적은 시각은 발급보다 늦다. 그 시각을 알 수
        없으면 넘겼다고 보지 않는다.
        """
        entry = self.store.get_credential_withdrawal(credential_id)
        if not isinstance(entry, Mapping):
            return False
        created_at = entry.get("created_at")
        if isinstance(created_at, bool) or not isinstance(created_at, int):
            return False
        return time.time() >= created_at + cp.CREDENTIAL_TTL_S + _CREDENTIAL_WITHDRAWAL_GRACE_S

    def _queue_orphan_client_retry(self, client_id: str) -> None:
        cid = client_id.strip()
        if not cid:
            return
        self._orphan_engine_client_ids.add(cid)
        self._defer_retry(("client", cid))
        self._notify_schedule_revocation_retry()

    def has_in_flight_mints(self, client_jkt: str) -> bool:
        return bool(self._in_flight_mints.get(client_jkt))

    def has_in_flight_revokes(self, *keys: str | None) -> bool:
        fn = getattr(self.engine, "has_in_flight_revokes", None)
        return bool(fn(*keys)) if callable(fn) else False

    async def wait_in_flight_revokes(
        self,
        *keys: str | None,
        timeout: float = cp.MINT_TIMEOUT_S,
    ) -> bool:
        fn = getattr(self.engine, "wait_in_flight_revokes", None)
        if not callable(fn):
            return True
        return bool(await fn(*keys, timeout=timeout))

    def has_orphan_engine_client_ids(self) -> bool:
        return bool(self._orphan_engine_client_ids or self._orphan_engine_credential_ids or self._unsettled_provisional)

    async def _revoke_orphan_engine_client_id(
        self,
        client_id: str,
        *,
        from_flusher: bool = False,
        _preclaimed: bool = False,
    ) -> bool:
        """Revoke ONLY a single orphaned late-minted Engine clientId while preserving device approval."""
        cid = (client_id or "").strip()
        if not cid:
            return True
        key = ("client", cid)
        self._orphan_engine_client_ids.add(cid)
        if from_flusher and not _preclaimed and key in self._retry_in_flight:
            return False
        self._retry_in_flight.add(key)
        try:
            try:
                if not await self.wait_in_flight_revokes(cid, timeout=cp.MINT_TIMEOUT_S):
                    self._defer_retry(key)
                    if not from_flusher:
                        self._notify_schedule_revocation_retry()
                    return False
                ok = await self.engine.revoke_engine_client("", client_id=cid)
            except asyncio.CancelledError:
                self._defer_retry(key)
                if not from_flusher:
                    self._notify_schedule_revocation_retry()
                raise
            except Exception:  # noqa: BLE001
                ok = False
            if ok and not self.has_in_flight_revokes(cid):
                self._orphan_engine_client_ids.discard(cid)
                self._clear_retry(key)
            else:
                self._defer_retry(key)
                if not from_flusher:
                    self._notify_schedule_revocation_retry()
            return ok and not self.has_in_flight_revokes(cid)
        finally:
            self._retry_in_flight.discard(key)

    async def _settle_engine_credential(
        self,
        credential_id: str | None,
        *,
        from_flusher: bool = False,
        client_jkt: str | None = None,
        _preclaimed: bool = False,
    ) -> CredentialWithdrawal | None:
        """자격 하나를 Chat 이 그 자격에 대해 답할 때까지 거둔다.

        답이 불분명하면 버리지 않고 들고 있다가 다시 묻되, 그 자격이 받은 수명을 넘긴 뒤에는 내려놓는다. 수명이 지난
        자격은 Chat 이 세션으로 바꿔 주지 않으므로 거둘 것이 남지 않는다. 부르는 쪽은 어느 때든 불분명한 답을 그대로 받는다.
        """
        cred_id = credential_id.strip() if isinstance(credential_id, str) else ""
        if not cred_id:
            return None
        key = ("cred", cred_id)
        self._track_credential(cred_id, client_jkt)
        if from_flusher and not _preclaimed and key in self._retry_in_flight:
            return None
        self._retry_in_flight.add(key)
        try:
            try:
                result = await self.engine.try_withdraw_credential(cred_id)
            except asyncio.CancelledError:
                # 묻는 중에 끊겼다. 의무는 디스크에 있으니 재시도 루프가 한 간격 뒤에 다시 묻게 깨운다.
                self._defer_retry(key)
                self._notify_schedule_revocation_retry()
                raise
            except Exception:  # noqa: BLE001
                result = CredentialWithdrawal("engine_error")
            if result.settled:
                self._untrack_credential(cred_id)
                self._clear_retry(key)
            elif self._credential_outlived(cred_id):
                _log.warning("connect host stopped withdrawing an expired credential (%s)", result.outcome)
                self._untrack_credential(cred_id)
                self._clear_retry(key)
            else:
                self._defer_retry(key)
                if not from_flusher:
                    self._notify_schedule_revocation_retry()
            return result
        finally:
            self._retry_in_flight.discard(key)

    async def _withdraw_orphan_engine_credential(
        self,
        credential_id: str | None,
        *,
        from_flusher: bool = False,
        client_jkt: str | None = None,
        _preclaimed: bool = False,
    ) -> bool:
        """전달되지 못한 엔진 페어링 자격 하나만 거두고, 기기의 기존 승인은 그대로 둔다."""
        result = await self._settle_engine_credential(
            credential_id,
            from_flusher=from_flusher,
            client_jkt=client_jkt,
            _preclaimed=_preclaimed,
        )
        return result is not None and result.settled

    async def _settle_unsettled_provisional(
        self,
        client_jkt: str,
        *,
        from_flusher: bool = False,
        _preclaimed: bool = False,
    ) -> bool:
        key = ("prov", client_jkt)
        if from_flusher and not _preclaimed and key in self._retry_in_flight:
            return False
        self._retry_in_flight.add(key)
        try:
            async with self.client_lifecycle_lock(client_jkt):
                return await self._settle_unsettled_provisional_locked(client_jkt, from_flusher=from_flusher)
        finally:
            self._retry_in_flight.discard(key)

    async def _settle_unsettled_provisional_locked(self, client_jkt: str, *, from_flusher: bool = False) -> bool:
        """재시작 전에 끝나지 못한 임시 승인을 Chat 의 답으로 접는다.

        그 자격이 바로 이 기기 키의 살아 있는 세션을 열었으면 승인으로 올리고(쓴 자격은 남는다), 아무도 쓰지
        않았으면 기록만 지운다. 남의 세션·끝난 세션·자격 번호 없음은 기기 전체 철회로 닫는다. Chat 이 아직 뜨는
        중이라 답하지 못하면 막아 둔 채 다시 묻고, 끝내 답할 수 없는 판(unsupported · unknown)이면 기기 전체 철회로 닫는다.
        """
        key = ("prov", client_jkt)
        rec = self._unsettled_provisional.get(client_jkt)
        if rec is None:
            self._clear_retry(key)
            return True
        cred_id = str(rec.get("credential_id") or "").strip() or None
        stored = self.store.get_provisional_client(client_jkt)
        if stored is None or (str(stored.get("credential_id") or "").strip() or None) != cred_id:
            self._unsettled_provisional.pop(client_jkt, None)  # 그사이 철회됐거나 바뀌었거나 이미 접혔다
            self._clear_retry(key)
            return True
        result = await self.engine.try_withdraw_credential(cred_id)
        # 여기서부터 결정을 적을 때까지는 아무것도 기다리지 않는다.
        if self._unsettled_provisional.get(client_jkt) is not rec:
            return True
        if result.used_by(client_jkt):
            self.store.promote_provisional_client(
                client_jkt=client_jkt,
                client_device_id=str(rec.get("client_device_id") or ""),
                client_label=str(rec.get("client_label") or ""),
                client_jwk=str(rec.get("client_jwk_json") or ""),
                engine_client_id=rec.get("engine_client_id") or None,
            )
            self._unsettled_provisional.pop(client_jkt, None)
            self._clear_retry(key)
            self._let_in(client_jkt)
            return True
        unclear = cred_id is not None and not result.settled
        if unclear and result.outcome == "engine_error" and not self.store.is_client_approved(client_jkt):
            self._defer_retry(key)
            if not from_flusher:
                self._notify_schedule_revocation_retry()
            return False
        settled = self.store.settle_provisional_client(
            client_jkt,
            credential_id=cred_id,
            withdraw_credential=unclear,
            revoke_device=not result.unused,
            engine_client_id=rec.get("engine_client_id") or None,
        )
        self._unsettled_provisional.pop(client_jkt, None)
        self._clear_retry(key)
        if unclear and cred_id is not None:
            self._orphan_engine_credential_ids.add(cred_id)
            self._cred_owner_jkt[cred_id] = client_jkt
        if settled["revocation_queued"]:
            self._provisional_pending_revocations.add(client_jkt)
        if unclear or settled["revocation_queued"]:
            self._notify_schedule_revocation_retry()
        return True

    async def _flush_one_pending_revocation(
        self,
        jkt: str,
        *,
        from_flusher: bool = False,
        _preclaimed: bool = False,
    ) -> bool:
        key = ("device", jkt)
        if from_flusher and not _preclaimed and key in self._retry_in_flight:
            return False
        self._retry_in_flight.add(key)
        try:
            async with self.client_lifecycle_lock(jkt):
                current = await asyncio.to_thread(self.store.get_pending_revocation, jkt)
                if current is None:
                    self.clear_device_revocation_retry(jkt)
                    return False
                settled, late_cids = await self.wait_in_flight_mints(jkt, timeout=cp.MINT_TIMEOUT_S)
                cid = str(current["engine_client_id"]) if current.get("engine_client_id") else None
                cids_to_revoke: list[str | None] = []
                if cid:
                    cids_to_revoke.append(cid)
                for lcid in late_cids:
                    if lcid and lcid not in cids_to_revoke:
                        cids_to_revoke.append(lcid)
                revokes_settled = await self.wait_in_flight_revokes(
                    jkt,
                    *cids_to_revoke,
                    timeout=cp.MINT_TIMEOUT_S,
                )
                if not settled or not revokes_settled:
                    await _store_write(self.store.record_pending_revocation_attempt, jkt)
                    self._defer_retry(key)
                    if not from_flusher:
                        self._notify_schedule_revocation_retry()
                    return False
                if not cids_to_revoke:
                    cids_to_revoke.append(None)
                revoked = True
                for target_cid in cids_to_revoke:
                    try:
                        ok = await self.engine.revoke_engine_client(jkt, client_id=target_cid)
                    except ConnectError:
                        ok = False
                    if not ok:
                        revoked = False
                if (
                    revoked
                    and not self.has_in_flight_mints(jkt)
                    and not self.has_in_flight_revokes(jkt, *cids_to_revoke)
                ):
                    await _store_write(self.store.remove_pending_revocation, jkt)
                    self.clear_device_revocation_retry(jkt)
                    return True
                await _store_write(self.store.record_pending_revocation_attempt, jkt)
                self._defer_retry(key)
                if not from_flusher:
                    self._notify_schedule_revocation_retry()
                return False
        finally:
            self._retry_in_flight.discard(key)

    async def _flush_cancelled_device_mint(self, client_jkt: str, issued_cred_id: str | None) -> None:
        """취소된 이 기기의 미완료 발급만 정리하고 다른 실패 항목의 백오프 타이머는 건드리지 않는다."""
        now = time.monotonic()
        dev_key = ("device", client_jkt)
        if dev_key not in self._retry_in_flight and self._retry_next_at.get(dev_key, 0.0) <= now:
            await self._flush_one_pending_revocation(client_jkt, from_flusher=True)
        if issued_cred_id is not None and issued_cred_id in self._orphan_engine_credential_ids:
            cred_key = ("cred", issued_cred_id)
            if cred_key not in self._retry_in_flight and self._retry_next_at.get(cred_key, 0.0) <= time.monotonic():
                await self._withdraw_orphan_engine_credential(
                    issued_cred_id,
                    from_flusher=True,
                    client_jkt=client_jkt,
                )
        if await asyncio.to_thread(self.store.list_pending_revocations) or self.has_orphan_engine_client_ids():
            self._notify_schedule_revocation_retry()

    def peer_link_lock(self, environment_id: str):
        # 엔진이 DELETE 로 받는 단위다. 기기 열쇠 지문에는 콜론이 없다.
        return self.client_lifecycle_lock(f"peer:{environment_id}")

    async def unlink_peer_locked(self, environment_id: str) -> None:
        await self.engine.unlink_peer(environment_id)
        self.store.settle_peer_link(environment_id)
        self._clear_retry(("peer", environment_id))

    async def _retry_peer_unlink_locked(self, environment_id: str) -> bool:
        try:
            await self.unlink_peer_locked(environment_id)
        except Exception:
            # 엔진의 오류 문장은 남기지 않는다. 다음 시도는 기존 철회 루프가 맡는다.
            self._defer_retry(("peer", environment_id))
            self._notify_schedule_revocation_retry()
            return False
        return True

    async def undo_peer_link_locked(self, environment_id: str) -> None:
        self.store.enqueue_peer_unlink(environment_id)
        await _to_the_end(self._retry_peer_unlink_locked(environment_id))

    async def _flush_peer_unlink(self, environment_id: str) -> bool:
        async with self.peer_link_lock(environment_id):
            # 목록을 읽은 뒤 새 위임이 성공했으면 옛 철회는 이미 끝났다.
            if environment_id not in self.store.list_pending_peer_unlinks():
                return True
            return await self._retry_peer_unlink_locked(environment_id)

    async def _run_scheduled_retry_item(self, key: tuple[str, str]) -> None:
        kind, target = key
        ok = False
        try:
            if kind == "device":
                ok = await self._flush_one_pending_revocation(target, from_flusher=True, _preclaimed=True)
            elif kind == "client":
                ok = await self._revoke_orphan_engine_client_id(target, from_flusher=True, _preclaimed=True)
            elif kind == "cred":
                ok = await self._withdraw_orphan_engine_credential(target, from_flusher=True, _preclaimed=True)
            elif kind == "peer":
                ok = await self._flush_peer_unlink(target)
            elif kind == "prov":
                ok = await self._settle_unsettled_provisional(target, from_flusher=True, _preclaimed=True)
        finally:
            self._retry_in_flight.discard(key)
        if not ok:
            self._notify_schedule_revocation_retry()

    async def schedule_due_revocations(self, task_bucket: set[asyncio.Task[Any]]) -> float | None:
        """만기된 항목만 개별 작업으로 동시에 띄우고, 다음 만기 항목까지의 대기 초(없으면 None)를 돌려준다."""
        pending_rows = await asyncio.to_thread(self.store.list_pending_revocations)
        pending_keys: list[tuple[str, str]] = [("device", str(r["client_jkt"])) for r in pending_rows]
        pending_keys.extend(("peer", env) for env in await asyncio.to_thread(self.store.list_pending_peer_unlinks))
        pending_keys.extend(("client", cid) for cid in list(self._orphan_engine_client_ids))
        pending_keys.extend(("cred", cred_id) for cred_id in list(self._orphan_engine_credential_ids))
        pending_keys.extend(("prov", jkt) for jkt in list(self._unsettled_provisional))

        active_set = set(pending_keys) | self._retry_in_flight
        for stale_key in [k for k in self._retry_next_at if k not in active_set]:
            self._retry_next_at.pop(stale_key, None)

        now = time.monotonic()
        earliest_due: float | None = None
        for key in pending_keys:
            if key in self._retry_in_flight:
                continue
            due_at = self._retry_next_at.get(key, 0.0)
            if due_at <= now:
                self._retry_in_flight.add(key)
                task = asyncio.create_task(self._run_scheduled_retry_item(key))
                task_bucket.add(task)
                task.add_done_callback(task_bucket.discard)
            elif earliest_due is None or due_at < earliest_due:
                earliest_due = due_at

        if earliest_due is None:
            return None
        return max(0.005, earliest_due - time.monotonic())

    def _register_in_flight_mint(self, client_jkt: str, fut: asyncio.Future[Any]) -> None:
        bucket = self._in_flight_mints.setdefault(client_jkt, set())
        bucket.add(fut)

        def _discard(done_fut: asyncio.Future[Any]) -> None:
            cur = self._in_flight_mints.get(client_jkt)
            if cur is not None:
                cur.discard(done_fut)
                if not cur:
                    self._in_flight_mints.pop(client_jkt, None)
            if not done_fut.cancelled():
                # Retrieve any exception so detached futures never emit unretrieved warnings.
                _ = done_fut.exception()

        fut.add_done_callback(_discard)

    def _handle_cancelled_mint_future(self, client_jkt: str, fut: asyncio.Future[Any]) -> None:
        """Ensure a mint coroutine cancelled mid-Engine-call NEVER leaves an unrevoked credential behind.

        - If the client was revoked or has a pending revocation, enqueues & flushes full device revocation.
        - If the client remains approved, revokes ONLY the orphaned late-minted ``clientId`` on Engine
          so existing device approval and active sessions are preserved while the undelivered credential is purged.
        """

        def _on_late_mint_done(done_fut: asyncio.Future[Any]) -> None:
            if done_fut.cancelled() or done_fut.exception() is not None:
                try:
                    pending_row = self.store.get_pending_revocation(client_jkt)
                    if pending_row is not None:
                        if int(pending_row.get("attempts") or 0) == 0:
                            self._clear_retry(("device", client_jkt))
                        try:
                            loop = asyncio.get_running_loop()
                            cleanup = loop.create_task(self._flush_cancelled_device_mint(client_jkt, None))
                            self._mint_cleanup_tasks.add(cleanup)
                            cleanup.add_done_callback(self._mint_cleanup_tasks.discard)
                        except RuntimeError:
                            self._notify_schedule_revocation_retry()
                    elif self.has_orphan_engine_client_ids():
                        self._notify_schedule_revocation_retry()
                except Exception:  # noqa: BLE001
                    pass
                return
            res = done_fut.result()
            issued_cid: str | None = None
            issued_cred_id: str | None = None
            if isinstance(res, Mapping):
                raw_cid = res.get("clientId")
                if isinstance(raw_cid, str) and raw_cid.strip():
                    issued_cid = raw_cid.strip()
                raw_cred_id = res.get("credentialId")
                if isinstance(raw_cred_id, str) and raw_cred_id.strip():
                    issued_cred_id = raw_cred_id.strip()
            try:
                pending_row = self.store.get_pending_revocation(client_jkt)
                needs_revoke = (
                    not self.store.is_client_approved(client_jkt)
                    or pending_row is not None
                )
                if needs_revoke:
                    if pending_row is not None and int(pending_row.get("attempts") or 0) == 0:
                        self._clear_retry(("device", client_jkt))
                    self.store.enqueue_pending_revocation(client_jkt, engine_client_id=issued_cid)
                    if issued_cred_id is not None:
                        self._track_credential(issued_cred_id, client_jkt)
                    try:
                        loop = asyncio.get_running_loop()
                        cleanup = loop.create_task(self._flush_cancelled_device_mint(client_jkt, issued_cred_id))
                        self._mint_cleanup_tasks.add(cleanup)
                        cleanup.add_done_callback(self._mint_cleanup_tasks.discard)
                    except RuntimeError:
                        self._notify_schedule_revocation_retry()
                elif issued_cred_id is not None:
                    self._track_credential(issued_cred_id, client_jkt)
                    try:
                        loop = asyncio.get_running_loop()
                        cleanup = loop.create_task(
                            self._withdraw_orphan_engine_credential(issued_cred_id, client_jkt=client_jkt)
                        )
                        self._mint_cleanup_tasks.add(cleanup)
                        cleanup.add_done_callback(self._mint_cleanup_tasks.discard)
                    except RuntimeError:
                        self._notify_schedule_revocation_retry()
                elif issued_cid is not None:
                    self._orphan_engine_client_ids.add(issued_cid)
                    try:
                        loop = asyncio.get_running_loop()
                        cleanup = loop.create_task(self._revoke_orphan_engine_client_id(issued_cid))
                        self._mint_cleanup_tasks.add(cleanup)
                        cleanup.add_done_callback(self._mint_cleanup_tasks.discard)
                    except RuntimeError:
                        self._notify_schedule_revocation_retry()
            except Exception:  # noqa: BLE001
                pass

        fut.add_done_callback(_on_late_mint_done)

    async def wait_in_flight_mints(
        self,
        client_jkt: str,
        *,
        timeout: float = cp.MINT_TIMEOUT_S,
    ) -> tuple[bool, list[str]]:
        """Wait (up to ``timeout``) for any in-flight Engine mint futures for ``client_jkt`` to settle.

        Returns ``(all_settled, late_client_ids)``. Uses ``asyncio.shield`` so cancelling the
        waiter never cancels or detaches the underlying mint future.
        """
        deadline = time.monotonic() + max(0.0, float(timeout))
        collected_cids: list[str] = []
        seen: set[asyncio.Future[Any]] = set()
        while True:
            pending = [f for f in list(self._in_flight_mints.get(client_jkt) or ()) if f not in seen]
            if not pending:
                return (not self.has_in_flight_mints(client_jkt)), collected_cids
            for fut in pending:
                seen.add(fut)
                remaining = deadline - time.monotonic()
                if remaining <= 0 and not fut.done():
                    return False, collected_cids
                try:
                    if not fut.done():
                        await asyncio.wait_for(asyncio.shield(fut), timeout=max(0.001, remaining))
                except asyncio.TimeoutError:
                    return False, collected_cids
                except Exception:  # noqa: BLE001
                    pass
                if fut.done() and not fut.cancelled() and fut.exception() is None:
                    res = fut.result()
                    if isinstance(res, Mapping):
                        raw_cid = res.get("clientId")
                        if isinstance(raw_cid, str) and raw_cid.strip() and raw_cid.strip() not in collected_cids:
                            collected_cids.append(raw_cid.strip())

    async def cancel_mint_cleanup_tasks(self) -> None:
        if self._mint_cleanup_tasks:
            for t in list(self._mint_cleanup_tasks):
                t.cancel()
            await asyncio.gather(*list(self._mint_cleanup_tasks), return_exceptions=True)
            self._mint_cleanup_tasks.clear()

    @asynccontextmanager
    async def client_lifecycle_lock(self, client_jkt: str):
        """Serialize per-device mint and revocation operations cleanly, pruning idle lock entries."""
        entry = self._client_locks.get(client_jkt)
        if entry is None:
            lock = asyncio.Lock()
            count = 0
        else:
            lock, count = entry
        self._client_locks[client_jkt] = (lock, count + 1)
        try:
            async with lock:
                yield
        finally:
            cur = self._client_locks.get(client_jkt)
            if cur is not None and cur[0] is lock:
                next_count = cur[1] - 1
                if next_count <= 0:
                    self._client_locks.pop(client_jkt, None)
                else:
                    self._client_locks[client_jkt] = (lock, next_count)

    @property
    def connected(self) -> bool:
        return self._connected

    def _record_relay_ack(self, server_time: Any) -> None:
        # 릴레이의 벽시계는 표시용이다. 신선도는 이 PC에서 응답을 받은 단조 시각으로 잰다.
        seen = server_time if type(server_time) is int and server_time > 0 else None
        self._last_relay_ack = (time.monotonic(), seen)

    def relay_presence(self) -> tuple[bool | None, int | None]:
        """현재 등록 소켓의 hello_ok 또는 heartbeat_ack가 두 주기 안에 도착했을 때만 확정한다."""
        if not self._connected or self._last_relay_ack is None:
            return None, None
        received, seen = self._last_relay_ack
        fresh = time.monotonic() - received < 2 * self._heartbeat_interval_s
        return (True if fresh else None), seen

    @property
    def engine_mcp_url(self) -> str | None:
        return f"{self._mcp_issuer}/mcp" if self.connected and self._mcp_issuer and not self._mcp_delegation_only else None

    @property
    def engine_environment_id(self) -> str | None:
        return self._last_engine_env_id

    @property
    def direct_endpoints(self) -> list[str]:
        return list(self._last_direct_endpoints)

    def invalidate_engine_verification(self) -> None:
        """Force re-verification of D684 capability on the next register or forwarded stream."""
        self._verified_engine_target = None
        self._verified_engine_at = 0.0
        if hasattr(self.engine, "_code_pairing_verified_key"):
            self.engine._code_pairing_verified_key = None

    def _assert_verified_target_current(self, target: VerifiedEngineTarget) -> None:
        """Reject immediately if live Engine origin/secret/pid/instance/process rotated since verification."""
        try:
            live = self.engine.snapshot_engine_identity()
        except Exception:
            self.invalidate_engine_verification()
            raise
        expected = (
            target.origin,
            target.tunnel_secret,
            target.engine_pid,
            target.instance_token,
            target.process_token,
        )
        if live != expected:
            self.invalidate_engine_verification()
            raise ConnectError(
                503,
                "engine_rotated_during_verification",
                "Local chat engine restarted or rotated credentials before forwarding",
            )

    async def _ensure_engine_connect_verified(self) -> VerifiedEngineTarget:
        """Ensure the CURRENT live Engine instance advertises D684 ``connectProtocolVersion >= 1``.

        Snapshots ``(origin, tunnel_secret, engine_pid, instance_token, process_token)`` BEFORE
        probing ``/api/nabla/connect-info`` and re-verifies the live Engine identity STILL matches
        that snapshot AFTER the ``await`` so an Engine swap mid-probe cannot slip through.
        Returns an immutable ``VerifiedEngineTarget`` used directly by HTTP/WS forwarding.
        """
        snap_before = self.engine.snapshot_engine_identity()
        origin_b, secret_b, pid_b, inst_b, proc_b = snap_before
        cached = self._verified_engine_target
        if (
            inst_b is not None
            and cached is not None
            and cached.origin == origin_b
            and cached.tunnel_secret == secret_b
            and cached.engine_pid == pid_b
            and cached.instance_token == inst_b
            and cached.process_token == proc_b
        ):
            return cached

        async with self._engine_verify_lock:
            snap_before = self.engine.snapshot_engine_identity()
            origin_b, secret_b, pid_b, inst_b, proc_b = snap_before
            cached = self._verified_engine_target
            if (
                inst_b is not None
                and cached is not None
                and cached.origin == origin_b
                and cached.tunnel_secret == secret_b
                and cached.engine_pid == pid_b
                and cached.instance_token == inst_b
                and cached.process_token == proc_b
            ):
                return cached

            try:
                info = await self.engine.verify_connect_capability(
                    origin=origin_b,
                    expected_pid=pid_b,
                    expected_process_token=proc_b,
                )
            except Exception:
                self.invalidate_engine_verification()
                raise

            try:
                snap_after = self.engine.snapshot_engine_identity()
            except Exception:
                self.invalidate_engine_verification()
                raise
            if snap_after != snap_before:
                self.invalidate_engine_verification()
                raise ConnectError(
                    503,
                    "engine_rotated_during_verification",
                    "Local chat engine restarted or rotated credentials during capability verification",
                )

            env_id: str | None = None
            if isinstance(info.get("environmentId"), str) and info["environmentId"].strip():
                env_id = info["environmentId"].strip()
            eng_sig_pub: str | None = None
            for key in ("signingPublicKey", "engineSigningPublicKey", "engine_signing_public_key"):
                raw_sig_pub = info.get(key)
                if isinstance(raw_sig_pub, str) and raw_sig_pub.strip():
                    eng_sig_pub = raw_sig_pub.strip()
                    break
            target = VerifiedEngineTarget(
                origin=origin_b,
                tunnel_secret=secret_b,
                engine_pid=pid_b,
                engine_signing_public_key=eng_sig_pub,
                environment_id=env_id,
                instance_token=inst_b,
                process_token=proc_b,
            )
            self._verified_engine_target = target
            self._verified_engine_at = time.monotonic()
            if env_id is not None:
                self._last_engine_env_id = env_id
            if eng_sig_pub is not None:
                self._last_engine_signing_pub = eng_sig_pub
            return target

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            self.retry_now()
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="nabla-connect-host-tunnel")

    async def stop(self) -> None:
        self._stop_event.set()
        self._last_relay_ack = None
        self.refusal = None
        self._connected = False
        self._connected_event.clear()
        for jkt in list(self._provisional):
            self._begin_provisional_cancel(jkt)
        self.pairing.clear()
        self.invalidate_engine_verification()
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        await self._close_all_sessions()
        if self._bg_tasks:
            for t in list(self._bg_tasks):
                t.cancel()
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
            self._bg_tasks.clear()
        self._draining_mint_tasks.clear()

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    def retry_now(self) -> None:
        """While the Relay is not connected, try it again without waiting for the next attempt."""
        if not self._connected:
            self._retry_event.set()
        elif self.relay_presence()[0] is not True and self._ws is not None:
            self._spawn(self._heartbeat())

    async def wait_connected(self, timeout: float = 10.0) -> bool:
        try:
            await asyncio.wait_for(self._connected_event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def _close_all_sessions(self) -> None:
        sessions = list(self._sessions.values())
        self._sessions.clear()
        await asyncio.gather(*(sess.close_all_streams() for sess in sessions))

    async def _ws_send_json(self, payload: Mapping[str, Any], *, before_send: Callable[[], None] | None = None) -> None:
        ws = self._ws
        if ws is None:
            return
        async with self._ws_send_lock:
            if before_send is not None:
                before_send()
            await ws.send(json.dumps(dict(payload), separators=(",", ":"), ensure_ascii=False))

    async def _ws_send_bytes(self, raw: bytes) -> None:
        ws = self._ws
        if ws is None:
            return
        async with self._ws_send_lock:
            await ws.send(raw)

    async def _heartbeat(
        self,
        *ahead: Mapping[str, Any],
        before_send: Callable[[], None] | None = None,
        on_ahead_sent: Callable[[], None] | None = None,
    ) -> asyncio.Event:
        """Send ``ahead``, then a heartbeat. The Relay answers it (the event) only after it has handled ``ahead``."""
        answered = asyncio.Event()
        async with self._ws_send_lock:
            ws = self._ws
            if ws is None:
                raise ConnectionError("Host tunnel is not connected")
            if before_send is not None:
                before_send()
            has_frame_tracker = callable(getattr(getattr(ws, "protocol", None), "send_frame", None))
            ahead_frames_before = self._ws_frames_written
            ahead_notified = False
            try:
                for payload in ahead:
                    await ws.send(json.dumps(payload))
                if ahead and on_ahead_sent is not None:
                    ahead_notified = True
                    on_ahead_sent()
            finally:
                # ws.send() 의 drain() 완료 전에 취소되더라도 프레임이 이미 소켓에 기록되었다면 클라이언트가 받아 자격을 소비할 수 있다.
                if (
                    ahead
                    and not ahead_notified
                    and on_ahead_sent is not None
                    and has_frame_tracker
                    and self._ws_frames_written > ahead_frames_before
                ):
                    ahead_notified = True
                    on_ahead_sent()
            self._next_heartbeat_id += 1
            hb_id = self._next_heartbeat_id
            frames_before = self._ws_frames_written
            self._heartbeats[hb_id] = answered
            try:
                await ws.send(json.dumps({"type": "heartbeat", "ts": int(time.time()), "id": hb_id}))
            except BaseException:
                # 소켓에 heartbeat 프레임이 실제로 기록되지 않았거나 연결이 바뀐 경우에만 확인 대기열에서 제거한다.
                # 이미 소켓에 기록된 뒤 호출자 작업만 취소된 경우에는 대기열에 남겨 두어야 늦은 ACK 가 다음 기기 응답과 섞이지 않는다.
                if self._ws is not ws or (has_frame_tracker and self._ws_frames_written == frames_before):
                    self._heartbeats.pop(hb_id, None)
                elif not has_frame_tracker and not isinstance(sys.exc_info()[1], asyncio.CancelledError):
                    self._heartbeats.pop(hb_id, None)
                raise
        return answered

    async def _send_session_encrypted(self, sess: _HostTunnelSession, inner: bytes) -> None:
        if not sess.handshake_done or sess.cipher is None:
            return
        async with sess.send_lock:
            if sess.cipher.needs_rekey():
                self._end_session(sess, "rekey_required")
                return
            try:
                enc = sess.cipher.encrypt(inner)
            except cp.ProtocolError as exc:
                if exc.code == "rekey_required":
                    self._end_session(sess, "rekey_required")
                    return
                raise
            framed = cp.pack_session_frame(sess.session_uuid, enc)
            # The other side takes frames only in the order of their numbers. This one has its number, so it goes out even when its
            # sender is cancelled (the page went away). A missing one would end the tunnel and everything else that runs over it.
            await asyncio.shield(self._spawn(self._ws_send_bytes(framed)))

    def _end_session(self, sess: _HostTunnelSession, reason: str, *, notify_relay: bool = True) -> None:
        """For the session's own streams, and for the loop that reads. Closing waits until every stream has ended and the engine has
        answered: a stream would wait for itself, and behind the loop every other computer would wait."""
        if self._sessions.get(sess.session_uuid) is sess:
            del self._sessions[sess.session_uuid]
            self._spawn(self._close_session(sess, notify_relay=notify_relay, reason=reason))

    async def _close_session(
        self,
        sess: _HostTunnelSession,
        *,
        notify_relay: bool,
        reason: str,
        wait_notify: bool = True,
    ) -> None:
        self._sessions.pop(sess.session_uuid, None)
        await sess.close_all_streams()
        if notify_relay:
            payload = {
                "type": "session_close",
                "session_id": sess.session_id,
                "reason": reason[:80],
            }
            if wait_notify:
                try:
                    await self._ws_send_json(payload)
                except Exception:  # noqa: BLE001
                    pass
            else:
                async def _notify_close() -> None:
                    try:
                        await self._ws_send_json(payload)
                    except Exception:  # noqa: BLE001
                        pass

                self._spawn(_notify_close())

    async def revoke_client_sessions(self, client_jkt: str, *, wait_notify: bool = False) -> int:
        """Immediately terminate ALL active tunnel sessions for ``client_jkt``."""
        targets = [s for s in self._sessions.values() if s.client_jkt == client_jkt]
        for sess in targets:
            await self._close_session(sess, notify_relay=True, reason="client_revoked", wait_notify=wait_notify)
        return len(targets)

    # ── Relay JWKS Cache ──────────────────────────────────────────────────────

    async def _get_relay_jwks(self, relay_url: str, *, force_refresh: bool = False) -> dict[str, Any]:
        norm_url = normalize_relay_url(relay_url)
        async with self._jwks_lock:
            now = time.monotonic()
            same_relay = self._jwks_relay_url == norm_url
            fresh = same_relay and self._jwks_cache is not None and (now - self._jwks_fetched_at) < _JWKS_TTL_S
            if fresh and not force_refresh:
                assert self._jwks_cache is not None
                return self._jwks_cache
            if force_refresh and fresh and (now - self._jwks_last_forced) < _JWKS_REFETCH_GAP_S:
                assert self._jwks_cache is not None
                return self._jwks_cache
            if force_refresh:
                self._jwks_last_forced = now
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(_HTTP_RELAY_TIMEOUT_S), follow_redirects=False, verify=loopback_peer.default_ssl_context()
            ) as client:
                resp = await client.get(f"{norm_url}/.well-known/nabla-connect.json", headers={"Accept": "application/json"})
            if resp.status_code != 200:
                raise ConnectError(502, "jwks_unavailable", f"Relay JWKS returned {resp.status_code}")
            doc = resp.json()
            if not isinstance(doc, dict) or not isinstance(doc.get("keys"), list):
                raise ConnectError(502, "jwks_invalid", "Relay JWKS document is malformed")
            self._jwks_cache = doc
            self._jwks_relay_url = norm_url
            self._jwks_fetched_at = time.monotonic()
            return doc

    async def _fetch_engine_account_me(self, relay_url: str, device_id: str) -> dict[str, Any]:
        """Fetch this PC's verified Connect Google account claim + signed proof from the Relay (D756)."""
        norm_url = normalize_relay_url(relay_url)
        auth = await asyncio.to_thread(self.store.load_auth, norm_url)
        if not auth or not auth.get("access_token"):
            raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect on this computer first")

        async def _call(token: str) -> httpx.Response:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(_HTTP_RELAY_TIMEOUT_S),
                follow_redirects=False,
                verify=loopback_peer.default_ssl_context(trust_env=False),
                trust_env=False,
            ) as client:
                return await client.get(
                    f"{norm_url}/v1/auth/me",
                    headers={
                        "Authorization": f"Bearer {token}",
                        cp.ENGINE_DEVICE_HEADER: device_id,
                        "Accept": "application/json",
                    },
                )

        resp = await _call(str(auth["access_token"]))
        if resp.status_code == 401 and self._refresh_auth_fn is not None:
            refreshed = await self._refresh_auth_fn(norm_url)
            if refreshed and refreshed.get("access_token"):
                resp = await _call(str(refreshed["access_token"]))
        if resp.status_code != 200:
            raise ConnectError(resp.status_code, "relay_auth_me_failed", "Could not verify Connect account")
        data = resp.json()
        if not isinstance(data, dict):
            raise ConnectError(502, "relay_auth_me_invalid", "Invalid /v1/auth/me payload")
        return data

    async def flush_pending_revocations(self, *, respect_backoff: bool = False) -> int:
        """Retry any pending Engine client revocations and orphaned credentials concurrently."""
        now = time.monotonic()
        tasks: list[Awaitable[bool]] = []
        for item in await asyncio.to_thread(self.store.list_pending_revocations):
            jkt = str(item["client_jkt"])
            key = ("device", jkt)
            if key not in self._retry_in_flight and (not respect_backoff or self._retry_next_at.get(key, 0.0) <= now):
                tasks.append(self._flush_one_pending_revocation(jkt, from_flusher=True))
        for environment_id in await asyncio.to_thread(self.store.list_pending_peer_unlinks):
            key = ("peer", environment_id)
            if key not in self._retry_in_flight and (not respect_backoff or self._retry_next_at.get(key, 0.0) <= now):
                tasks.append(self._flush_peer_unlink(environment_id))
        for orphan_cid in list(self._orphan_engine_client_ids):
            key = ("client", orphan_cid)
            if key not in self._retry_in_flight and (not respect_backoff or self._retry_next_at.get(key, 0.0) <= now):
                tasks.append(self._revoke_orphan_engine_client_id(orphan_cid, from_flusher=True))
        for orphan_cred_id in list(self._orphan_engine_credential_ids):
            key = ("cred", orphan_cred_id)
            if key not in self._retry_in_flight and (not respect_backoff or self._retry_next_at.get(key, 0.0) <= now):
                tasks.append(self._withdraw_orphan_engine_credential(orphan_cred_id, from_flusher=True))
        for unsettled_jkt in list(self._unsettled_provisional):
            key = ("prov", unsettled_jkt)
            if key not in self._retry_in_flight and (not respect_backoff or self._retry_next_at.get(key, 0.0) <= now):
                tasks.append(self._settle_unsettled_provisional(unsettled_jkt, from_flusher=True))
        if not tasks:
            return 0
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        return sum(1 for r in outcomes if r is True)

    # ── Device Registration & Main Loop ───────────────────────────────────────

    async def register_now(self, relay_url: str, auth: Mapping[str, Any]) -> dict[str, Any]:
        settings = await asyncio.to_thread(self.store.get_settings)
        priv, pub_b64, device_id = await asyncio.to_thread(self.store.get_or_create_device_key)
        owner_user_id = str((auth.get("account") or {}).get("user_id") or "")
        access_token = str(auth.get("access_token") or "")
        if not owner_user_id or not access_token:
            raise ConnectError(401, "not_signed_in", "Missing account credentials")

        # Fail closed if the current live chat engine does not implement D684 Connect protocol >= 1.
        self.invalidate_engine_verification()
        target = await self._ensure_engine_connect_verified()
        env_id: str | None = target.environment_id or self._last_engine_env_id
        self._last_engine_env_id = env_id

        engine_sig_pub: str | None = target.engine_signing_public_key
        self._last_engine_signing_pub = engine_sig_pub

        direct_endpoints = await self.engine.discover_direct_endpoints(direct_mode=settings["direct_mode"])
        self._last_direct_endpoints = list(direct_endpoints)

        name = settings["device_name"]
        platform = _platform_name()
        sig, ts, nonce = cp.sign_device_registration(
            priv,
            device_id=device_id,
            owner_user_id=owner_user_id,
            name=name,
            platform=platform,
            engine_environment_id=env_id,
            engine_signing_public_key=engine_sig_pub,
            direct_endpoints=direct_endpoints,
        )
        payload = {
            "device_id": device_id,
            "public_key_ed25519": pub_b64,
            "name": name,
            "platform": platform,
            "engine_environment_id": env_id,
            "engine_signing_public_key": engine_sig_pub,
            "direct_endpoints": direct_endpoints,
            "protocol_version": cp.PROTOCOL_VERSION,
            "timestamp": ts,
            "nonce": nonce,
            "signature": sig,
            "rejoin": self.asked_here,
        }
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(_HTTP_RELAY_TIMEOUT_S), follow_redirects=False, verify=loopback_peer.default_ssl_context()
        ) as client:
            resp = await client.post(
                f"{normalize_relay_url(relay_url)}/v1/devices/register",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                json=payload,
            )
        self.refusal = "clock_wrong" if _refused_by_clock(resp) else _REFUSED_COMPUTER.get(_sent_code(resp))
        if self.refusal == "removed_from_account" and not self.asked_here:  # Somebody may have signed in while this was on its way.
            await asyncio.to_thread(self.store.update_settings, {"host_enabled": False, "host_removed": True})
        if resp.status_code >= 400:
            raise ConnectError(resp.status_code, "register_failed", f"Device registration failed ({resp.status_code})")
        self.asked_here = False
        return resp.json()

    async def _run_loop(self) -> None:
        delay = self._backoff_initial_s
        while not self._stop_event.is_set():
            settings = await asyncio.to_thread(self.store.get_settings)
            if not settings["host_enabled"]:
                self._connected = False
                self._connected_event.clear()
                return
            relay_url = settings["relay_url"]
            auth = await asyncio.to_thread(self.store.load_auth, relay_url)
            if auth is None:
                self._connected = False
                self._connected_event.clear()
                return

            try:
                if await asyncio.to_thread(self.store.list_pending_revocations) or self.has_orphan_engine_client_ids():
                    self._notify_schedule_revocation_retry()
                if self._refresh_auth_fn is not None and int(auth.get("expires_at") or 0) <= int(time.time()) + 60:
                    refreshed = await self._refresh_auth_fn(relay_url)
                    if refreshed is not None:
                        auth = refreshed

                await self.register_now(relay_url, auth)
                await self._get_relay_jwks(relay_url)
                await self._connect_and_serve(relay_url, auth)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                _log.warning("connect host tunnel error (%s: %s)", type(exc).__name__, exc)
            finally:
                if self._connected and time.monotonic() - self._connected_at >= _LINK_HELD_S:
                    delay = self._backoff_initial_s
                self._connected = False
                self._connected_event.clear()
                self._ws = None
                self.invalidate_engine_verification()
                await self._close_all_sessions()

            if self._stop_event.is_set():
                break
            jitter = delay * random.uniform(0.8, 1.2)
            try:
                await asyncio.wait_for(self._retry_event.wait(), timeout=jitter)
            except asyncio.TimeoutError:
                pass
            self._retry_event.clear()
            delay = min(delay * 2.0, self._backoff_max_s)

    async def _connect_and_serve(self, relay_url: str, auth: Mapping[str, Any]) -> None:
        priv, _, device_id = await asyncio.to_thread(self.store.get_or_create_device_key)
        owner_user_id = str((auth.get("account") or {}).get("user_id") or "")
        access_token = str(auth.get("access_token") or "")
        ws_url = f"{_relay_ws_base(relay_url)}/v1/tunnel/host"

        async with _WsConnectNoRedirects(
            ws_url,
            max_size=cp.MAX_FRAME_BYTES + 4096,
            ping_interval=None,
        ) as ws:
            self._ws = ws
            self._heartbeats.clear()
            self._next_heartbeat_id = 0
            self._ws_frames_written = 0
            proto = getattr(ws, "protocol", None)
            real_send_frame = getattr(proto, "send_frame", None)
            if callable(real_send_frame):
                def _tracked_send_frame(*args: Any, **kwargs: Any) -> Any:
                    self._ws_frames_written += 1
                    return real_send_frame(*args, **kwargs)

                proto.send_frame = _tracked_send_frame
            self._last_relay_ack = None
            raw_ch = await asyncio.wait_for(ws.recv(), timeout=_HANDSHAKE_TIMEOUT_S)
            if not isinstance(raw_ch, str):
                raise cp.HandshakeError("expected JSON hello_challenge", code="invalid_handshake")
            challenge = json.loads(raw_ch)
            if not isinstance(challenge, dict) or challenge.get("type") != "hello_challenge":
                raise cp.HandshakeError("unexpected initial message from Relay", code="invalid_handshake")
            nonce = str(challenge.get("nonce") or "")
            sig = cp.sign_host_hello(priv, device_id=device_id, nonce=nonce)
            self._mcp_issuer = self.engine_mcp_error = None
            public_mcp = os.environ.get("NABLA_CONNECT_ENGINE_MCP") == "1"
            self._mcp_delegation_only = not public_mcp
            requested_issuer = None
            try:
                requested_issuer = cp.engine_mcp_issuer(relay_url, device_id)
            except ValueError:
                if public_mcp:
                    self.engine_mcp_error = "invalid_https_issuer"
            await self._ws_send_json(
                {
                    "type": "hello_auth",
                    **({"engine_mcp": requested_issuer} if requested_issuer else {}),
                    **({"guest": cp.GUEST_VERSION} if self.guests is not None else {}),
                    **({"hooks": connect_hooks.HOOK_VERSION} if self.hooks is not None else {}),
                    "device_id": device_id,
                    "access_token": access_token,
                    "signature": sig,
                }
            )
            raw_ok = await asyncio.wait_for(ws.recv(), timeout=_HANDSHAKE_TIMEOUT_S)
            if self._ws is not ws or self._stop_event.is_set():
                return
            if not isinstance(raw_ok, str):
                raise cp.HandshakeError("expected JSON hello_ok", code="invalid_handshake")
            hello_ok = json.loads(raw_ok)
            if not isinstance(hello_ok, dict) or hello_ok.get("type") != "hello_ok":
                raise cp.HandshakeError("Relay rejected host hello", code="hello_rejected")

            self._mcp_issuer = requested_issuer if hello_ok.get("engine_mcp") == requested_issuer else None
            if public_mcp and requested_issuer and self._mcp_issuer is None:
                self.engine_mcp_error = ("issuer_mismatch" if hello_ok.get("engine_mcp_error")
                                         or hello_ok.get("engine_mcp") else "relay_unsupported")
            self._record_relay_ack(hello_ok.get("server_time"))
            self.guests_open = self.guests is not None and hello_ok.get("guest") == cp.GUEST_VERSION
            # 연결마다 새 문이다 - 열쇠도 새로 난다. 손님의 앱은 열쇠가 바뀐 것을 알고 한 번 다시 받는다
            self._door = (connect_guest.GuestDoor(priv, device_id, self.guests, partial(self._verify_guest, relay_url, device_id))
                          if self.guests_open else None)
            self.hooks_open = self.hooks is not None and hello_ok.get("hooks") == connect_hooks.HOOK_VERSION
            self._hook_key = connect_hooks.key_of(priv) if self.hooks_open else b""
            # 릴레이가 이 계정의 호스트로 확인한 연결의 hello_ok 목록을 먼저 반영한다(D924).
            # 옛 릴레이(removed 없음)나 어긋난 모양은 무시하고, 어긋난 줄만 버린다.
            hello_dev = hello_ok.get("device_id")
            notices_allowed = bool(owner_user_id and (hello_dev is None or hello_dev == device_id))
            raw_removed = hello_ok.get("removed")
            if notices_allowed and self._on_device_removed is not None and isinstance(raw_removed, list):
                for entry in reversed(raw_removed):
                    parsed = _parse_removed_device_notice(entry, self_device_id=device_id)
                    if parsed is None:
                        continue
                    target_id, removed_at = parsed
                    await self._apply_removed_notice(
                        relay_url=relay_url,
                        owner_user_id=owner_user_id,
                        device_id=target_id,
                        removed_at=removed_at,
                    )
            if self._ws is not ws or self._stop_event.is_set():
                return
            self._connected_at = self._heard_at = time.monotonic()
            self._connected = True
            self._connected_event.set()
            hb_task = asyncio.create_task(self._heartbeat_loop(ws))
            try:
                async for msg in ws:
                    self._heard_at = time.monotonic()
                    if self._ws is not ws or self._stop_event.is_set():
                        break
                    if isinstance(msg, str):
                        try:
                            envelope = json.loads(msg)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(envelope, dict):
                            await self._handle_control_json(
                                envelope,
                                relay_url=relay_url,
                                owner_user_id=owner_user_id if notices_allowed else "",
                            )
                    elif isinstance(msg, (bytes, bytearray)):
                        await self._take_session_frame(bytes(msg))
            finally:
                if self._ws is ws:
                    self._last_relay_ack = None
                    self._heartbeats.clear()
                hb_task.cancel()
                self._cancel_mints()
                self.guests_open = False
                for task in self._guest_tasks.values():
                    task.cancel()
                self.hooks_open = False
                for req_id in list(self._hook_requests):
                    self._drop_hook(req_id)
                await asyncio.gather(hb_task, return_exceptions=True)

    def _cancel_mints(self, req_id: str | None = None) -> None:
        """Drop requests whose answer can no longer arrive. Their places are free at once, even while a code is worked out."""
        for prov in list(self._provisional.values()):
            if req_id in (None, prov.req_id):
                self._begin_provisional_cancel(prov.client_jkt)
        for task, held_req_id in list(self._mint_tasks.items()):
            if req_id in (None, held_req_id):
                del self._mint_tasks[task]
                if not task.done():
                    self._draining_mint_tasks.add(task)
                    task.add_done_callback(self._draining_mint_tasks.discard)
                task.cancel()

    async def _heartbeat_loop(self, ws: Any) -> None:
        # 엔진 철회 재시도는 ConnectManager._revocation_flush_loop가 맡는다.
        # 여기서 엔진을 기다리면 정상 터널도 두 주기 안에 응답을 받지 못할 수 있다.
        while not self._stop_event.is_set() and self._ws is ws:
            await asyncio.sleep(self._heartbeat_interval_s)
            if self._ws is not ws or self._stop_event.is_set():
                break
            if self._connected and time.monotonic() - self._heard_at >= _SILENT_LINK_S:
                # 노트북이 자다 깼거나 망이 바뀌면 소켓은 열려 있는데 아무 데도 닿지 않는다. 운영체제는 한참 뒤에야 알려 준다.
                _log.warning("connect host tunnel went silent; connecting again")
                ws.transport.abort()
                break
            try:
                async with asyncio.timeout(self._heartbeat_interval_s):
                    await self._heartbeat()
            except TimeoutError:
                continue  # 앞선 보내기가 막혀 있다. 죽은 연결이면 다음 바퀴에서 끊는다
            except Exception:  # noqa: BLE001
                break

    # ── Control Envelopes (Mint & Session Lifecycle) ──────────────────────────

    async def _apply_removed_notice(
        self,
        *,
        relay_url: str,
        owner_user_id: str,
        device_id: str,
        removed_at: int,
    ) -> None:
        """지운 컴퓨터 알림 하나를 처리한다(D924). 실패하면 기록하지 않고 연결은 유지한다."""
        if self._on_device_removed is None or not owner_user_id:
            return
        try:
            await self._on_device_removed(relay_url, owner_user_id, device_id, removed_at)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            _log.warning("connect host could not apply device_removed notice (%s)", type(exc).__name__)

    async def _handle_control_json(
        self,
        msg: Mapping[str, Any],
        *,
        relay_url: str,
        owner_user_id: str,
    ) -> None:
        mtype = msg.get("type")
        if mtype == "device_removed":
            if not owner_user_id or self._on_device_removed is None:
                return
            _, _, self_device_id = self.store.get_or_create_device_key()
            parsed = _parse_removed_device_notice(msg, self_device_id=self_device_id)
            if parsed is None:
                return
            target_id, removed_at = parsed
            # 릴레이에서 읽는 줄이 엔진 응답을 기다리지 않도록 별도 작업으로 거둔다(D924).
            self._spawn(
                self._apply_removed_notice(
                    relay_url=relay_url,
                    owner_user_id=owner_user_id,
                    device_id=target_id,
                    removed_at=removed_at,
                )
            )
            return

        if mtype == "heartbeat_ack":
            self._record_relay_ack(msg.get("ts"))
            ack_id = msg.get("id")
            if type(ack_id) is int and ack_id > 0:
                while self._heartbeats:
                    oldest_id, oldest_ev = next(iter(self._heartbeats.items()))
                    if oldest_id > ack_id:
                        break
                    self._heartbeats.pop(oldest_id, None)
                    oldest_ev.set()
            elif self._heartbeats:
                _, oldest_ev = self._heartbeats.popitem(last=False)
                oldest_ev.set()
            return

        if mtype == "engine_mcp":
            issuer = self._mcp_issuer
            req_id = msg.get("req_id")
            if (not issuer or msg.get("issuer") != issuer or msg.get("owner") != owner_user_id
                    or not isinstance(req_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{24}", req_id)):
                return
            if self._mcp_slots.locked():
                await self._ws_send_json({"type": "engine_mcp_reply", "req_id": req_id, "status": 429})
                return
            await self._mcp_slots.acquire()
            self._spawn(self._serve_engine_mcp(self._ws, issuer, req_id, msg))
            return

        if mtype == "guest":
            req_id = msg.get("req_id")
            if isinstance(req_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]{24}", req_id) and req_id not in self._guest_tasks:
                if self._door is None or len(self._guest_tasks) >= cp.GUEST_HOST_CONCURRENCY:
                    await self._ws_send_json({"type": "guest_reply", "req_id": req_id, "status": 0,
                                              "error": "not_open" if self._door is None else "busy"})
                    return
                task = self._spawn(self._serve_guest(self._ws, self._door, req_id, msg))
                self._guest_tasks[req_id] = task
                task.add_done_callback(lambda _: self._guest_tasks.pop(req_id, None))
            return

        if mtype == "guest_cancel":
            task = self._guest_tasks.get(str(msg.get("req_id") or ""))
            if task is not None:
                task.cancel()
            return

        if mtype in ("hook", "hook_body", "hook_cancel"):
            req_id = msg.get("req_id")
            if not self.hooks_open or not isinstance(req_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{24}", req_id):
                return
            if mtype == "hook_cancel":
                self._drop_hook(req_id)
                return
            if mtype == "hook_body":
                self._spawn(self._hook_got(self._ws))
            refused = self._begin_hook(req_id, msg) if mtype == "hook" else self._add_to_hook(req_id, msg)
            if refused:
                await self._ws_send_json({"type": "hook_reply", "req_id": req_id, "outcome": refused})
            return

        if mtype == "mint_request":
            req_id = str(msg.get("req_id") or "")
            assertion = str(msg.get("assertion") or "")
            if req_id and assertion:
                if len(self._mint_tasks) >= _MAX_CONCURRENT_MINTS:
                    await self._ws_send_json(
                        {"type": "mint_response", "req_id": req_id, "status": "error", "code": "mint_busy"}
                    )
                    return
                task = self._spawn(
                    self._handle_mint_request(
                        req_id=req_id,
                        assertion=assertion,
                        relay_url=relay_url,
                        owner_user_id=owner_user_id,
                        unchanged=self._connection_guard(),
                    )
                )
                self._mint_tasks[task] = req_id
                task.add_done_callback(lambda done: self._mint_tasks.pop(done, None))
            return

        if mtype == "mint_cancel":
            self._cancel_mints(str(msg.get("req_id") or ""))
            return

        if mtype == "session_open":
            session_id = str(msg.get("session_id") or "")
            client_jkt = str(msg.get("client_jkt") or "")
            if len(session_id) != 32 or not client_jkt:
                return
            try:
                session_uuid = bytes.fromhex(session_id)
            except ValueError:
                return
            existing = self._sessions.get(session_uuid)
            if existing is not None:
                await self._close_session(existing, notify_relay=True, reason="duplicate_session_open")
                return
            if len(self._sessions) >= cp.MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST:
                await self._ws_send_json(
                    {"type": "session_close", "session_id": session_id, "reason": "session_limit_exceeded"}
                )
                return
            if not self._is_client_allowed_for_tunnel(client_jkt):
                await self._ws_send_json(
                    {"type": "session_close", "session_id": session_id, "reason": "client_not_approved"}
                )
                return
            self._sessions[session_uuid] = _HostTunnelSession(session_uuid=session_uuid, client_jkt=client_jkt)
            return

        if mtype == "session_flow":
            sess = next((s for s in self._sessions.values() if s.session_id == msg.get("session_id")), None)
            if sess is not None:
                if msg.get("paused") is True:
                    sess.flowing.clear()
                else:
                    sess.flowing.set()
            return

        if mtype == "session_close":
            session_id = str(msg.get("session_id") or "")
            if len(session_id) == 32:
                try:
                    session_uuid = bytes.fromhex(session_id)
                except ValueError:
                    return
                sess = self._sessions.get(session_uuid)
                if sess is not None:
                    self._end_session(sess, "remote_closed", notify_relay=False)

    async def _verify_guest(self, relay_url: str, device_id: str, proof: str, digest: str) -> dict[str, Any]:
        """릴레이가 서명한 손님의 신원(D780)을 확인하고 그 증명을 한 번만 쓴다."""
        norm_url = normalize_relay_url(relay_url)
        for force in (False, True):
            jwks = await self._get_relay_jwks(norm_url, force_refresh=force)
            if str(jwks.get("issuer") or norm_url).rstrip("/") != norm_url:
                raise cp.ProtocolError("Relay JWKS issuer does not match configured relay_url", code="issuer_mismatch")
            try:
                claims = cp.verify_guest_proof(proof, jwks, expected_issuer=norm_url, expected_device_id=device_id, body_digest=digest)
                break
            except cp.ProtocolError as exc:
                if force or exc.code != "unknown_kid":
                    raise
        if not await asyncio.to_thread(self.store.check_and_record_jti, f"guest:{claims['jti']}", claims["exp"] + cp.CLOCK_SKEW_S + 60):
            raise cp.ProtocolError("guest proof replayed", code="jti_replay")
        return claims

    async def _serve_guest(self, ws: Any, door: connect_guest.GuestDoor, req_id: str, msg: Mapping[str, Any]) -> None:
        async def reply(**fields: Any) -> None:
            if self._ws is ws:
                await self._ws_send_json({"type": "guest_reply", "req_id": req_id, **fields})

        try:
            sealed = cp.b64url_decode(msg["body"]) if msg.get("body") else b""
            if len(sealed) > cp.GUEST_MAX_REQUEST:
                raise connect_guest.Refused("refused")
            async with asyncio.timeout(cp.GUEST_HOST_TIMEOUT):
                body = await door.answer(str(msg.get("op") or ""), sealed, str(msg.get("proof") or ""))
            for start in range(0, len(body), cp.GUEST_CHUNK):
                await reply(chunk=cp.b64url_encode(body[start:start + cp.GUEST_CHUNK]))
            await reply(status=200)
        except connect_guest.Refused as exc:
            await reply(status=0, error=exc.code)
        except TimeoutError:
            await reply(status=0, error="timeout")
        except Exception as exc:  # noqa: BLE001
            # 손님이 보낸 글이나 처리기의 오류 원문은 로그에도 릴레이에도 싣지 않는다.
            _log.warning("connect_client: a guest request failed (%s)", type(exc).__name__)
            await reply(status=0, error="refused")

    def _begin_hook(self, req_id: str, msg: Mapping[str, Any]) -> str | None:
        """바깥 서비스의 요청 하나가 오기 시작했다(D824). 받을 수 없으면 그 자리에서 할 답을 돌려준다."""
        if req_id in self._hook_requests:
            return None
        if len(self._hook_requests) >= connect_hooks.HOST_CONCURRENCY:
            return "busy"
        token, method, query, headers, size = (msg.get(name) for name in ("token", "method", "query", "headers", "size"))
        if not (isinstance(token, str) and connect_hooks.TOKEN.fullmatch(token) and method in connect_hooks.METHODS and isinstance(query, str)
                and isinstance(headers, dict) and all(isinstance(value, str) for value in headers.values())
                and type(size) is int and 0 <= size <= connect_hooks.MAX_BODY):
            return "failed"
        self._hook_requests[req_id] = arriving = _ArrivingHook(
            {"token": token, "method": method, "query": query, "headers": headers}, size,
            asyncio.get_running_loop().call_later(_HOOK_BODY_TIMEOUT_S, self._drop_hook, req_id))
        if not size:
            self._hand_over_hook(req_id, arriving)
        return None

    def _add_to_hook(self, req_id: str, msg: Mapping[str, Any]) -> str | None:
        arriving = self._hook_requests.get(req_id)
        if arriving is None:
            return None
        try:
            arriving.body += cp.b64url_decode(msg.get("chunk"))
            if len(arriving.body) > arriving.size:
                raise cp.ProtocolError("more than the relay announced")
        except cp.ProtocolError:
            self._drop_hook(req_id)
            return "failed"
        if len(arriving.body) == arriving.size:
            self._hand_over_hook(req_id, arriving)
        return None

    async def _hook_got(self, ws: Any) -> None:
        """조각 하나를 받았다고 한다. 릴레이는 그만큼만 더 보내므로, 느린 회선에서도 채팅이 큰 본문 뒤에서 오래 기다리지 않는다."""
        if self._ws is ws:
            with contextlib.suppress(Exception):
                await self._ws_send_json({"type": "hook_got"})

    def _drop_hook(self, req_id: str) -> None:
        """아직 처리기에 넘기지 않은 것만 버린다. 넘긴 것은 끝까지 받는다 - 받아 놓고 잃지 않게."""
        arriving = self._hook_requests.get(req_id)
        if arriving is not None:
            arriving.give_up.cancel()
            del self._hook_requests[req_id]

    def _hand_over_hook(self, req_id: str, arriving: _ArrivingHook) -> None:
        arriving.give_up.cancel()
        self._hook_requests[req_id] = None
        request = connect_hooks.HookRequest(**arriving.facts, body=bytes(arriving.body), received_at=time.time())
        self._spawn(self._serve_hook(self._ws, req_id, request))

    async def _serve_hook(self, ws: Any, req_id: str, request: connect_hooks.HookRequest) -> None:
        try:
            async with asyncio.timeout(connect_hooks.HOST_TIMEOUT):
                outcome = await self.hooks.deliver(request, self._hook_key)
            if outcome not in connect_hooks.OUTCOMES:
                raise ValueError("unknown outcome")
        except Exception as exc:  # noqa: BLE001
            # 요청의 글도 처리기의 오류 원문도 로그에 싣지 않는다.
            _log.warning("connect_client: a webhook failed (%s)", type(exc).__name__)
            outcome = "failed"
        finally:
            self._hook_requests.pop(req_id, None)
        if self._ws is ws:
            await self._ws_send_json({"type": "hook_reply", "req_id": req_id, "outcome": outcome})

    async def _serve_engine_mcp(
        self, ws: Any, issuer: str, req_id: str, msg: Mapping[str, Any],
    ) -> None:
        async def reply(**fields: Any) -> None:
            if self._ws is ws:
                await self._ws_send_json({"type": "engine_mcp_reply", "req_id": req_id, **fields})

        try:
            op = msg["operation"]
            headers = cp.engine_mcp_headers(op, msg["headers"])
            method, path = cp.ENGINE_MCP_ROUTES[op]
            body = cp.b64url_decode(msg["body"]) if msg["body"] != "" else b""
            if len(body) > cp.ENGINE_MCP_MAX_REQUEST or (method != "POST" and body):
                raise ValueError("Invalid engine request size")
            auth_hdr = headers.get("authorization", "")
            async with asyncio.timeout(cp.ENGINE_MCP_HOST_TIMEOUT):
                from backend import pc_home, pc_home_forward

                if op == "rpc" and auth_hdr.startswith(cp.PC_HOME_BIND_PREFIX):
                    await pc_home_forward.forward_bind(
                        self.store,
                        issuer,
                        msg["owner"],
                        headers,
                        body,
                        reply,
                        get_relay_jwks=self._get_relay_jwks,
                        fetch_me=self._fetch_engine_account_me,
                    )
                    return
                if op == "rpc" and auth_hdr.startswith(pc_home.PREFIX):
                    await pc_home_forward.forward(
                        self.store.connect_dir / "engine-grants", issuer, msg["owner"],
                        headers, body, self.app, reply,
                        store=self.store,
                    )
                    return
                if self._mcp_delegation_only and not (op == "rpc" and auth_hdr.startswith(engine_delegation.PREFIX)):
                    await reply(status=404)
                    return
                target = await self._ensure_engine_connect_verified()
                self._assert_verified_target_current(target)
                url = f"http://127.0.0.1:{target.port}{path}"
                headers[TUNNEL_HEADER] = target.tunnel_secret
                headers["x-nabla-connect-mcp-base"] = issuer
                async with _owned_async_http_client(
                    cp.ENGINE_MCP_HOST_TIMEOUT, expected_pid=target.engine_pid,
                    expected_process_token=target.process_token,
                ) as client:
                    if op == "rpc" and headers["authorization"].startswith(engine_delegation.PREFIX):
                        await engine_forward.forward(
                            self.store.connect_dir / "engine-grants", issuer, msg["owner"],
                            headers, body, client, url, self.task_service, reply,
                        )
                        return
                    async with client.stream(method, url, headers=headers, content=body) as resp:
                        total = 0
                        async for chunk in resp.aiter_raw(chunk_size=cp.ENGINE_MCP_CHUNK):
                            total += len(chunk)
                            if total > cp.ENGINE_MCP_MAX_RESPONSE:
                                raise ValueError("Engine response too large")
                            await reply(chunk=cp.b64url_encode(chunk))
                        await reply(status=resp.status_code, session=resp.headers.get("mcp-session-id"),
                                    sse=resp.headers.get("content-type", "").startswith("text/event-stream"))
        except (TimeoutError, httpx.TimeoutException):
            await reply(status=504)
        except Exception:
            # 인증 본문이나 엔진 오류 원문을 로그·릴레이로 되돌리지 않는다.
            await reply(status=502)
        finally:
            self._mcp_slots.release()

    async def _verify_mint_assertion_with_jwks(
        self,
        assertion: str,
        *,
        relay_url: str,
        host_device_id: str,
        owner_user_id: str,
    ) -> dict[str, Any]:
        norm_url = normalize_relay_url(relay_url)
        jwks = await self._get_relay_jwks(norm_url, force_refresh=False)
        expected_issuer = str(jwks.get("issuer") or norm_url).rstrip("/")
        if expected_issuer != norm_url:
            raise cp.MintAssertionError("Relay JWKS issuer does not match configured relay_url", code="issuer_mismatch")
        try:
            return cp.verify_mint_assertion(
                assertion,
                jwks,
                expected_issuer=expected_issuer,
                expected_host_device_id=host_device_id,
                expected_owner_sub=owner_user_id,
            )
        except cp.MintAssertionError as exc:
            if exc.code != "unknown_kid":
                raise
            jwks = await self._get_relay_jwks(norm_url, force_refresh=True)
            return cp.verify_mint_assertion(
                assertion,
                jwks,
                expected_issuer=expected_issuer,
                expected_host_device_id=host_device_id,
                expected_owner_sub=owner_user_id,
            )

    async def process_mint_assertion(
        self,
        assertion: str,
        *,
        relay_url: str,
        owner_user_id: str,
        req_id: str | None = None,
        unchanged: Callable[[str], bool] | None = None,
    ) -> dict[str, Any] | None:
        """Verify a Relay EdDSA Mint Assertion + Client ES256 proof and produce a Host-signed mint response.

        The response for a new device is sent here, as the answer to ``req_id``, and not returned. If it is lost,
        so is the approval.
        """
        priv, _, device_id = self.store.get_or_create_device_key()
        # 서명을 확인할 때까지는 어느 기기인지 모른다. 기다리기 전의 상태로 전달까지 확인한다.
        unchanged = unchanged or self._connection_guard()
        claims = await self._verify_mint_assertion_with_jwks(
            assertion,
            relay_url=relay_url,
            host_device_id=device_id,
            owner_user_id=owner_user_id,
        )
        jti = str(claims["jti"])
        exp = int(claims["exp"])
        if not self.store.check_and_record_jti(
            f"mint:{jti}",
            max(exp + cp.CLOCK_SKEW_S + 60, int(time.time()) + cp.JTI_REPLAY_TTL_S),
        ):
            raise cp.MintAssertionError("mint assertion jti replayed", code="jti_replay")

        client_jkt = str(claims["client_jkt"])
        client_jwk = claims["client_jwk"]
        client_device_id = str(claims["client_device_id"])
        canonical_client_label = str(claims.get("client_label") or "").strip()[:120]
        client_label = canonical_client_label or client_device_id
        requested_role = str(claims.get("requested_role") or "client")
        client_enc_pub = str(claims["client_enc_pub"])
        client_mint_proof_jwt = str(claims.get("client_mint_proof") or "")

        # Serialize per-device mint vs revoke so an in-flight mint can NEVER race with
        # revoke_client(client_jkt) and leave an active Engine credential behind.
        async with self.client_lifecycle_lock(client_jkt), AsyncExitStack() as delivery_stack:
            settings = self.store.get_settings()
            # Zero-trust client proof verification: a compromised Relay CANNOT forge or substitute
            # client_enc_pub / requested_role / client_label because the Client signs them directly with its ES256 key.
            approved = self.store.get_approved_client(client_jkt)
            is_approved = approved is not None
            known_id = approved["client_device_id"] if approved else client_device_id
            if is_approved:
                expected_jwk = self.store.get_approved_client_jwk(client_jkt)
                if expected_jwk is None:
                    raise cp.MintAssertionError("approved client missing pinned public key", code="missing_pinned_key")
            else:
                expected_jwk = client_jwk

            try:
                client_proof = cp.verify_client_mint_proof(
                    client_mint_proof_jwt,
                    expected_host_device_id=device_id,
                    expected_client_jwk=expected_jwk,
                    expected_client_jkt=client_jkt,
                )
            except cp.ClientMintProofError as exc:
                raise cp.MintAssertionError(f"invalid client mint proof: {exc.code}", code=f"client_proof_{exc.code}") from exc

            if (
                client_proof.client_enc_pub != client_enc_pub
                or client_proof.requested_role != requested_role
                or client_proof.client_label != canonical_client_label
            ):
                raise cp.MintAssertionError("client mint proof does not match mint claims", code="client_proof_mismatch")

            if not self.store.check_and_record_jti(
                f"cmint:{client_proof.jti}",
                max(int(client_proof.exp) + cp.CLOCK_SKEW_S + 60, int(time.time()) + cp.JTI_REPLAY_TTL_S),
            ):
                raise cp.MintAssertionError("client mint proof jti replayed", code="client_proof_replay")

            # 재시작 전에 끝나지 못한 페어링을 먼저 접는다. 그래야 Chat 이 아직 행방을 답하지 않은 옛 자격의
            # 기록을 새 자격이 덮어쓰지 못한다.
            if client_jkt in self._unsettled_provisional:
                if not await self._settle_unsettled_provisional_locked(client_jkt):
                    raise cp.MintAssertionError("client revocation is pending", code="client_revoked")
                is_approved = self.store.is_client_approved(client_jkt)

            pending_rev = self.store.get_pending_revocation(client_jkt)
            if pending_rev is not None:
                settled, late_cids = await self.wait_in_flight_mints(client_jkt, timeout=cp.MINT_TIMEOUT_S)
                pend_cid = str(pending_rev["engine_client_id"]) if pending_rev.get("engine_client_id") else None
                cids_to_revoke: list[str | None] = []
                if pend_cid:
                    cids_to_revoke.append(pend_cid)
                for lcid in late_cids:
                    if lcid and lcid not in cids_to_revoke:
                        cids_to_revoke.append(lcid)
                revokes_settled = await self.wait_in_flight_revokes(
                    client_jkt,
                    *cids_to_revoke,
                    timeout=cp.MINT_TIMEOUT_S,
                )
                if not settled or not revokes_settled:
                    self.store.record_pending_revocation_attempt(client_jkt)
                    if self._on_pending_revocation is not None:
                        self._on_pending_revocation()
                    raise cp.MintAssertionError("client revocation is pending", code="client_revoked")
                if not cids_to_revoke:
                    cids_to_revoke.append(None)
                flushed_ok = True
                for target_cid in cids_to_revoke:
                    try:
                        ok = await self.engine.revoke_engine_client(client_jkt, client_id=target_cid)
                    except ConnectError:
                        ok = False
                    if not ok:
                        flushed_ok = False
                if (
                    flushed_ok
                    and not self.has_in_flight_mints(client_jkt)
                    and not self.has_in_flight_revokes(client_jkt, *cids_to_revoke)
                ):
                    self.store.remove_pending_revocation(client_jkt)
                    self.clear_device_revocation_retry(client_jkt)
                    for orphan_cred in [
                        cid for cid in list(self._orphan_engine_credential_ids)
                        if self._cred_owner_jkt.get(cid) == client_jkt
                    ]:
                        await self._withdraw_orphan_engine_credential(orphan_cred, client_jkt=client_jkt)
                else:
                    self.store.record_pending_revocation_attempt(client_jkt)
                    self.defer_device_revocation_retry(client_jkt)
                    self._notify_schedule_revocation_retry()
                    raise cp.MintAssertionError("client revocation is pending", code="client_revoked")

            def over() -> dict[str, Any] | None:
                """이 요청이 이미 끝났으면 그 답. 시작할 때, 자격을 받은 뒤, 답을 보내기 바로 앞에 본다."""
                if client_proof.approval_id:
                    # 이 기기의 승인이 남아 있어도 기다리던 카드가 끝났으면 그 요청은 하지 않는다: 그 컴퓨터를 지웠거나,
                    # 시간이 지났거나, 다른 것을 청한 카드에 밀려났거나, 사람이 거절했다.
                    state = self.store.waited_approval(
                        client_proof.approval_id, client_jkt=client_jkt, client_device_id=client_device_id,
                        owner_user_id=owner_user_id, requested_role=requested_role,
                    )
                    if state in ("denied", "denied_notified"):
                        self.store.consume_recent_denial(client_jkt)
                        return {"status": "approval_denied"}
                    if state not in ("pending", "approved"):
                        return {"status": "approval_required", "approval_id": ""}
                # 인사 뒤 승인이 바뀌어도 자동 연결은 카드를 만들거나 권한을 늘리지 않는다(D887).
                if client_proof.approved_only and (
                    not unchanged(known_id) or not self._may_resume(client_jkt, owner_user_id)
                ):
                    return {"status": "approval_denied"}
                return None

            ended = over()
            if ended is not None:
                return ended

            # A one-time pairing code stands in for the 6-character comparison below. A request that carries one
            # either proves it or is refused: it never falls back to a pending approval.
            pairing_reply: str | None = None
            redeemed_offer: connect_pairing._Offer | None = None
            if client_proof.pairing_proof:
                pairing_reply = await self.pairing.redeem(
                    client_proof,
                    client_label=client_label,
                )
                redeemed_offer = self.pairing.active_offer()
                # The host may have been switched off during that check, and codes only admit a client device.
                if (
                    pairing_reply is None
                    or redeemed_offer is None
                    or requested_role != "client"
                    or not self.store.get_settings()["host_enabled"]
                ):
                    _log.warning("connect host refused a pairing code")
                    return {"status": "approval_denied"}
                delivery_stack.enter_context(self.pairing.delivering(redeemed_offer))
                try:
                    await self.engine.ensure_code_pairing_supported(strict=True)
                except ConnectError as exc:
                    if exc.code == "engine_connect_unsupported":
                        _log.warning("connect host refused a pairing code because local engine lacks credential withdrawal")
                        return {"status": "approval_denied"}
                    raise

            # A card said what the person approved: agent delegation does not stretch to remote access.
            beyond = requested_role != "peer" and self.store.may_only_delegate(client_jkt)
            if settings["require_device_approval"] and (not is_approved or beyond) and pairing_reply is None:
                if self.store.consume_recent_denial(client_jkt):
                    return {"status": "approval_denied"}
                code = cp.compute_verification_code(device_id, client_jkt)
                approval = self.store.create_or_get_pending_approval(
                    client_jkt=client_jkt,
                    client_device_id=client_device_id,
                    client_label=client_label,
                    client_jwk=client_jwk,
                    verification_code=code,
                    requested_role=requested_role,
                    owner_user_id=owner_user_id,
                    unchanged=unchanged,
                    waiting_for=client_proof.approval_id,
                    ttl_s=cp.PENDING_APPROVAL_TTL_S,
                )
                if approval is None:
                    # 조회한 카드가 없으면 옛 릴레이로도 번호 없이 답한다. 붙는 쪽은 대기를 409 로 끝낸다.
                    if client_proof.approval_id:
                        return {"status": "approval_required", "approval_id": ""}
                    return {"status": "approval_denied"}
                return {
                    "status": "approval_required",
                    "approval_id": approval["approval_id"],
                    "verification_code": approval["verification_code"],
                    "expires_at": approval["expires_at"],
                }

            if self.has_in_flight_revokes(client_jkt):
                if not await self.wait_in_flight_revokes(client_jkt, timeout=cp.MINT_TIMEOUT_S):
                    raise cp.MintAssertionError("client revocation is still in flight", code="client_revoked")
                if (is_approved and not self.store.is_client_approved(client_jkt)) or (
                    self.store.get_pending_revocation(client_jkt) is not None
                ):
                    raise cp.MintAssertionError("client revocation is pending", code="client_revoked")

            mint_fut = self.engine.start_pairing_credential_future(
                label=client_label or client_device_id,
                role=requested_role,
                ttl_seconds=cp.CREDENTIAL_TTL_S,
                device_thumbprint=client_jkt,
            )
            self._register_in_flight_mint(client_jkt, mint_fut)
            try:
                issued = await asyncio.shield(mint_fut)
            except asyncio.CancelledError:
                if not self.store.is_client_approved(client_jkt):
                    # A retry of this device waits for the late credential and revokes it before it gets its own.
                    self._provisional_pending_revocations.add(client_jkt)
                    self.store.enqueue_pending_revocation(client_jkt)
                    self.defer_device_revocation_retry(client_jkt)
                    self._notify_schedule_revocation_retry()
                self._handle_cancelled_mint_future(client_jkt, mint_fut)
                raise
            issued_map = issued if isinstance(issued, Mapping) else {}
            issued_cid = (
                str(issued_map["clientId"])
                if isinstance(issued_map.get("clientId"), str) and issued_map["clientId"]
                else None
            )
            issued_cred_id = (
                str(issued_map["credentialId"]).strip()
                if isinstance(issued_map.get("credentialId"), str) and issued_map["credentialId"].strip()
                else None
            )

            # If the host cancelled, replaced, or expired the pairing code while Engine was minting,
            # refuse to approve the device and immediately withdraw the unused credential.
            if pairing_reply is not None and not self.pairing.is_offer_active(redeemed_offer, client_jkt):
                await self._rollback_unsent_mint(
                    client_jkt=client_jkt,
                    issued_cred_id=issued_cred_id,
                    issued_cid=issued_cid,
                )
                _log.warning("connect host refused a pairing code that ended during credential mint")
                return {"status": "approval_denied"}

            # Defense-in-depth post-mint re-check while holding the per-device lock: if the device
            # was revoked out-of-band or has a pending revocation, immediately revoke the freshly
            # minted Engine credential and refuse to return it. The same goes for a new device if the
            # host was switched off meanwhile. Nothing awaits between here and its approval below.
            may_connect = self.store.is_client_approved(client_jkt) if is_approved else self.store.get_settings()["host_enabled"]
            if not may_connect or self.store.get_pending_revocation(client_jkt) is not None:
                self.store.enqueue_pending_revocation(client_jkt, engine_client_id=issued_cid)
                with self._retry_if_cut_short():
                    if issued_cred_id is not None:
                        await self._withdraw_orphan_engine_credential(issued_cred_id)
                    revoked_now = False
                    try:
                        revoked_now = await self.engine.revoke_engine_client(client_jkt, client_id=issued_cid)
                    except ConnectError:
                        revoked_now = False
                if (
                    revoked_now
                    and not self.has_in_flight_mints(client_jkt)
                    and not self.has_in_flight_revokes(client_jkt, issued_cid)
                ):
                    self.store.remove_pending_revocation(client_jkt)
                else:
                    self.store.record_pending_revocation_attempt(client_jkt)
                    cb = self._on_schedule_revocation_retry or self._on_pending_revocation
                    if cb is not None:
                        cb()
                raise cp.MintAssertionError("client was revoked during credential mint", code="client_revoked")

            # 자격을 기다리는 동안 이 기기를 지웠으면 자동 연결과 기다리던 요청에 쓰지 않는다.
            ended = over()
            if ended is not None:
                await self._rollback_unsent_mint(
                    client_jkt=client_jkt, issued_cred_id=issued_cred_id, issued_cid=issued_cid,
                )
                return ended

            credential_handed_off = False
            provisional_branch = False
            try:
                if (
                    not isinstance(issued, Mapping)
                    or not isinstance(issued.get("credential"), str)
                    or not issued["credential"]
                ):
                    raise KeyError("credential")
                plaintext_payload = {
                    "credential": str(issued["credential"]),
                    "environment_id": str(issued.get("environmentId") or issued.get("environment_id") or ""),
                    "expires_at": issued.get("expiresAt") or issued.get("expires_at") or "",
                    "host_label": settings["device_name"],
                }
                if pairing_reply is not None:
                    plaintext_payload["pairing_proof"] = pairing_reply

                envelope = cp.encrypt_mint_credential(
                    plaintext_payload,
                    client_enc_pub,
                    host_device_id=device_id,
                    client_jkt=client_jkt,
                    aad_jti=jti,
                )
                host_signature = cp.sign_host_mint_response(
                    priv,
                    host_device_id=device_id,
                    client_jkt=client_jkt,
                    aad_jti=jti,
                    host_ephemeral_pub=envelope["host_ephemeral_pub"],
                    nonce=envelope["nonce"],
                    ciphertext=envelope["ciphertext"],
                )
                result: dict[str, Any] | None = {"status": "minted", **envelope, "host_signature": host_signature}

                # 기존 승인의 계정을 바꾸는 것도 답이 전달되고, 그 사이 지우거나 로그아웃하지 않았을 때만 한다.
                bind_owner = client_proof.manual_connect or pairing_reply is not None

                def bind_after_delivery() -> None:
                    if unchanged(known_id):
                        self.store.bind_approved_client(client_jkt, owner_user_id)

                if self.store.is_client_approved(client_jkt):  # A person may have approved it while Engine was busy.
                    self.store.touch_approved_client(client_jkt, engine_client_id=issued_cid)
                    if pairing_reply is not None:
                        self.store.allow_remote_access(client_jkt)
                    rebind = bind_owner and (
                        not approved or approved["owner_user_id"] != owner_user_id
                    )
                    if req_id is not None:
                        self._mint_delivery_creds[req_id] = _MintDelivery(
                            issued_cred_id, issued_cid, bind_after_delivery if rebind else None, over,
                        )
                    elif rebind:
                        bind_after_delivery()
                    credential_handed_off = True
                elif req_id is None:
                    # Pin the verified Client public JWK locally even when approval prompts are disabled,
                    # so the subsequent tunnel Frame 3 mutual authentication verifies against a pinned key.
                    self.store.approve_client(
                        client_jkt=client_jkt,
                        owner_user_id=owner_user_id if bind_owner and unchanged(known_id) else "",
                        client_device_id=client_device_id,
                        client_label=client_label,
                        client_jwk=client_jwk,
                        engine_client_id=issued_cid,
                    )
                    credential_handed_off = True
                else:
                    canonical_jwk = (
                        dict(client_jwk)
                        if isinstance(client_jwk, Mapping)
                        else json.loads(str(client_jwk))
                    )
                    saved = self.store.save_provisional_client(
                        client_jkt=client_jkt,
                        owner_user_id=owner_user_id if bind_owner and unchanged(known_id) else "",
                        client_device_id=client_device_id,
                        client_label=client_label,
                        client_jwk=canonical_jwk,
                        credential_id=issued_cred_id,
                        engine_client_id=issued_cid,
                    )
                    provisional_branch = True
                    credential_handed_off = True
            except BaseException:
                if not credential_handed_off:
                    await self._rollback_unsent_mint(
                        client_jkt=client_jkt,
                        issued_cred_id=issued_cred_id,
                        issued_cid=issued_cid,
                    )
                raise

            if provisional_branch:
                    class _PairingOfferEndedError(Exception):
                        pass

                    displaced = saved.get("displaced_credential_id")
                    if displaced:  # 이미 디스크의 회수 대기열에 들어 있다
                        self._orphan_engine_credential_ids.add(displaced)
                        self._cred_owner_jkt[displaced] = client_jkt
                        self._notify_schedule_revocation_retry()
                    prov = _ProvisionalPairing(
                        connection_unchanged=unchanged,
                        client_jkt=client_jkt,
                        req_id=req_id,
                        offer=redeemed_offer if pairing_reply is not None else None,
                        credential_id=issued_cred_id,
                        engine_client_id=issued_cid,
                        client_device_id=client_device_id,
                        client_label=client_label,
                        client_jwk=canonical_jwk,
                    )

                    def _check_provisional_offer() -> None:
                        if (
                            pairing_reply is not None
                            and not prov.human_approved
                            and prov.phase != "tunnel_confirmed"
                            and (
                                prov.phase == "cancelling"
                                or not self.pairing.is_offer_active(redeemed_offer, client_jkt)
                            )
                        ):
                            self._begin_provisional_cancel(client_jkt)
                            raise _PairingOfferEndedError

                    def _check_before_send() -> None:
                        nonlocal ended
                        _check_provisional_offer()
                        ended = over()
                        if ended is not None:
                            self._begin_provisional_cancel(client_jkt)
                            raise _PairingOfferEndedError

                    def _mark_mint_sent() -> None:
                        prov.sent_to_relay = True

                    async def _deliver_provisional() -> None:
                        received = await self._heartbeat(
                            {"type": "mint_response", "req_id": req_id, **result},
                            before_send=_check_before_send,
                            on_ahead_sent=_mark_mint_sent,
                        )
                        await received.wait()

                    self._provisional[client_jkt] = prov
                    try:
                        deliver_task = prov.delivery_task = asyncio.create_task(_deliver_provisional())
                        if pairing_reply is not None and redeemed_offer is not None:
                            def _cancel_provisional_on_offer_end() -> None:
                                if not prov.human_approved and prov.phase == "delivering":
                                    self._begin_provisional_cancel(client_jkt)
                                    if not deliver_task.done():
                                        deliver_task.cancel()

                            redeemed_offer.on_end_callbacks.append(_cancel_provisional_on_offer_end)
                            if not self.pairing.is_offer_active(redeemed_offer, client_jkt):
                                _cancel_provisional_on_offer_end()
                            watch_task = asyncio.create_task(
                                self.pairing.wait_offer_ended(redeemed_offer, client_jkt)
                            )
                            try:
                                done, _ = await asyncio.wait(
                                    {deliver_task, watch_task},
                                    return_when=asyncio.FIRST_COMPLETED,
                                )
                                if watch_task in done and not deliver_task.done():
                                    if not prov.human_approved and prov.phase != "tunnel_confirmed":
                                        self._begin_provisional_cancel(client_jkt)
                                        deliver_task.cancel()
                                        await asyncio.gather(deliver_task, return_exceptions=True)
                                        raise _PairingOfferEndedError
                                    await deliver_task
                                else:
                                    watch_task.cancel()
                                    await asyncio.gather(watch_task, return_exceptions=True)
                                    await deliver_task
                                    _check_provisional_offer()
                            finally:
                                try:
                                    redeemed_offer.on_end_callbacks.remove(_cancel_provisional_on_offer_end)
                                except ValueError:
                                    pass
                                for pending_task in (deliver_task, watch_task):
                                    if not pending_task.done():
                                        pending_task.cancel()
                                await asyncio.gather(deliver_task, watch_task, return_exceptions=True)
                        else:
                            await deliver_task
                        prov.phase = "confirmed"
                        self._promote_provisional(prov)
                    except (_PairingOfferEndedError, asyncio.CancelledError) as exc:
                        await _to_the_end(self._rollback_provisional(prov))
                        # mint_cancel, 연결 종료와 시간 초과는 전송뿐 아니라 요청 자체를 취소한다.
                        task = asyncio.current_task()
                        if isinstance(exc, asyncio.CancelledError) and (task is None or task.cancelling()):
                            raise
                        _log.warning("connect host revoked a provisional approval whose request had ended")
                        # 같은 기기의 터널이 먼저 확인돼도 이번 답이 나갔다는 뜻은 아니다.
                        if prov.sent_to_relay or self._stop_event.is_set():
                            return None
                        if prov.phase == "tunnel_confirmed":
                            return {"status": "approval_denied"}
                        return ended or {"status": "approval_denied"}
                    except BaseException:
                        await _to_the_end(self._rollback_provisional(prov))
                        raise
                    finally:
                        if self._provisional.get(client_jkt) is prov:
                            self._provisional.pop(client_jkt, None)
                    result = None
            self._let_in(client_jkt)
            return result

    async def _rollback_provisional(self, prov: _ProvisionalPairing) -> None:
        """전달이 확정되기 전에 취소·만료·연결 끊김이 일어난 임시 승인과 미전달 자격을 정리한다(D725).

        Chat 에는 한 번만 묻고, 그 뒤의 판단과 기록은 기다림 없이 이어서 한다. 사람의 승인은 이 루프에서 돌므로 그
        사이에 끼어들 수 없고, 다른 곳에서 DB 에 들어온 승인은 기록 트랜잭션이 다시 본다. 그 자격이 바로 이 기기 키의
        살아 있는 세션을 열었을 때만 승인으로 올린다. 남는 일(자격 회수·기기 철회)은 임시 기록을 지우는 같은
        트랜잭션에 적고, 세션 닫기처럼 기다리는 일은 그 뒤에 한다.
        """
        client_jkt = prov.client_jkt
        if prov.phase == "tunnel_confirmed":
            # 기기의 터널이 먼저 확인돼 승인은 남는다. 그래도 이번 답이 Relay 로 나가지 못했으면 그 자격은 이 호스트 밖에
            # 나간 적이 없으니, 승격과 같은 트랜잭션에 회수 의무를 적고 재시도 루프가 바로 거두게 한다.
            unsent = not prov.sent_to_relay
            self._promote_provisional(prov, withdraw_credential=unsent and prov.credential_id is not None)
            if unsent and prov.credential_id is not None:
                self._notify_schedule_revocation_retry()
            elif unsent and prov.engine_client_id:
                self._queue_orphan_client_retry(prov.engine_client_id)  # 자격 번호를 모르는 옛 Chat
            return

        if not prov.human_approved:
            self._begin_provisional_cancel(client_jkt)

        result = await self.engine.try_withdraw_credential(prov.credential_id)
        # 여기서부터 결과가 디스크에 적힐 때까지는 아무것도 기다리지 않는다.
        cred_id = prov.credential_id
        unclear = cred_id is not None and not result.settled

        if prov.phase == "tunnel_confirmed" or (
            not prov.human_approved and prov.sent_to_relay and result.used_by(client_jkt)
        ):
            if prov.phase != "tunnel_confirmed":
                prov.phase = "confirmed"
            # 답이 불분명하면 그 자격을 거둘 의무를 승격과 같은 트랜잭션에 적는다.
            self._promote_provisional(prov, withdraw_credential=unclear)
            if unclear and cred_id is not None:
                self._defer_retry(("cred", cred_id))
                self._notify_schedule_revocation_retry()
            return

        settled = self.store.settle_provisional_client(
            client_jkt,
            credential_id=cred_id,
            withdraw_credential=unclear,
            revoke_device=not prov.human_approved and not result.unused,
            engine_client_id=prov.engine_client_id,
        )
        if unclear and cred_id is not None:
            self._orphan_engine_credential_ids.add(cred_id)
            self._cred_owner_jkt[cred_id] = client_jkt
            self._defer_retry(("cred", cred_id))

        if prov.human_approved or settled["approved"]:
            if cred_id is None and not result.settled and not prov.sent_to_relay and prov.engine_client_id:
                self._queue_orphan_client_retry(prov.engine_client_id)  # 자격 번호를 모르는 옛 Chat
            elif unclear:
                self._notify_schedule_revocation_retry()
            self._let_in(client_jkt)
            return

        prov.phase = "revoked"
        if settled["revocation_queued"]:
            self._provisional_pending_revocations.add(client_jkt)
        await self.revoke_client_sessions(client_jkt, wait_notify=False)
        if prov.human_approved:  # 세션을 닫는 사이 사람이 승인해 걸려 있던 기기 철회를 거두었다
            if unclear:
                self._notify_schedule_revocation_retry()
            self._let_in(client_jkt)
            return
        if not settled["revocation_queued"]:
            if unclear:
                self._notify_schedule_revocation_retry()
            return
        if result.outcome == "engine_error":  # Chat 이 지금 답하지 않는다. 재시도 루프가 나중에 다시 묻는다
            self.store.record_pending_revocation_attempt(client_jkt)
            self.defer_device_revocation_retry(client_jkt)
            self._notify_schedule_revocation_retry()
            return
        revoked_now = False
        try:
            revoked_now = await self.engine.revoke_engine_client(client_jkt, client_id=prov.engine_client_id)
        except ConnectError:
            revoked_now = False
        if (
            revoked_now
            and not self.has_in_flight_mints(client_jkt)
            and not self.has_in_flight_revokes(client_jkt, prov.engine_client_id)
        ):
            self.store.remove_pending_revocation(client_jkt)
            self.clear_device_revocation_retry(client_jkt)
            if unclear:
                self._notify_schedule_revocation_retry()
        else:
            self.store.record_pending_revocation_attempt(client_jkt)
            self.defer_device_revocation_retry(client_jkt)
            self._notify_schedule_revocation_retry()

    def _let_in(self, client_jkt: str) -> None:
        self.store.close_pending_approval(client_jkt)
        self.pairing.paired(client_jkt)

    async def _rollback_unsent_mint(
        self,
        *,
        client_jkt: str,
        issued_cred_id: str | None,
        issued_cid: str | None,
    ) -> None:
        cred_id = issued_cred_id.strip() if isinstance(issued_cred_id, str) else ""
        cid = issued_cid.strip() if isinstance(issued_cid, str) else ""
        if cred_id:
            self._track_credential(cred_id, client_jkt)
        elif not self.store.is_client_approved(client_jkt):
            self._provisional_pending_revocations.add(client_jkt)
            self.store.enqueue_pending_revocation(client_jkt, engine_client_id=cid or None)
        elif cid:
            self._orphan_engine_client_ids.add(cid)

        with self._retry_if_cut_short():
            taken_back = await self._settle_engine_credential(cred_id or None, client_jkt=client_jkt)
            if taken_back is None or not taken_back.unused:
                if not self.store.is_client_approved(client_jkt):
                    self._provisional_pending_revocations.add(client_jkt)
                    self.store.enqueue_pending_revocation(client_jkt, engine_client_id=cid or None)
                    revoked_now = False
                    try:
                        revoked_now = await self.engine.revoke_engine_client(client_jkt, client_id=cid or None)
                    except ConnectError:
                        revoked_now = False
                    if (
                        revoked_now
                        and not self.has_in_flight_mints(client_jkt)
                        and not self.has_in_flight_revokes(client_jkt, cid or None)
                    ):
                        self.store.remove_pending_revocation(client_jkt)
                        self.clear_device_revocation_retry(client_jkt)
                    else:
                        self.store.record_pending_revocation_attempt(client_jkt)
                        self.defer_device_revocation_retry(client_jkt)
                        self._notify_schedule_revocation_retry()
                elif not cred_id and cid:
                    await self._revoke_orphan_engine_client_id(cid)

    async def _handle_mint_request(
        self,
        *,
        req_id: str,
        assertion: str,
        relay_url: str,
        owner_user_id: str,
        unchanged: Callable[[str], bool] | None = None,
    ) -> None:
        delivery = _MintDelivery()

        def check_before_send() -> None:
            # 앞선 답이 나가기를 기다리는 동안에도 사람이 이 기기를 지울 수 있다.
            ended = delivery.over()
            if ended is not None:
                raise _RequestOver(ended)

        deadline = asyncio.timeout(cp.MINT_TIMEOUT_S)
        try:
            async with deadline:  # The Relay gives up then, and an older one does not say so.
                try:
                    result = await self.process_mint_assertion(
                        assertion,
                        relay_url=relay_url,
                        owner_user_id=owner_user_id,
                        req_id=req_id,
                        unchanged=unchanged,
                    )
                finally:
                    delivery = self._mint_delivery_creds.pop(req_id, delivery)
                if result is not None:
                    answer = {"type": "mint_response", "req_id": req_id, **result}
                    try:
                        if delivery.credential_id is None and delivery.engine_client_id is None:
                            await self._ws_send_json(answer, before_send=check_before_send)
                        else:
                            received = await self._heartbeat(answer, before_send=check_before_send)
                            await received.wait()
                    except BaseException as exc:
                        if delivery.credential_id is not None:
                            await _to_the_end(self._withdraw_orphan_engine_credential(delivery.credential_id))
                        elif delivery.engine_client_id is not None:
                            await _to_the_end(self._revoke_orphan_engine_client_id(delivery.engine_client_id))
                        if not isinstance(exc, _RequestOver):
                            raise
                        await self._ws_send_json({"type": "mint_response", "req_id": req_id, **exc.answer})
                        return
                    if delivery.on_delivery is not None:
                        delivery.on_delivery()
        except cp.MintAssertionError as exc:
            _log.warning("connect host rejected mint assertion (%s)", exc.code)
            await self._ws_send_json(
                {"type": "mint_response", "req_id": req_id, "status": "error", "code": exc.code}
            )
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, TimeoutError) and deadline.expired():
                return  # 확인만 늦었을 수도 있다. 끝난 요청에는 오류를 덧보내지 않는다.
            if isinstance(exc, ConnectError) and exc.code == "connect_pairing_rollback_failed":
                _log.error("connect host mint rollback incomplete (%s: %s)", exc.code, exc)
            else:
                _log.warning("connect host mint failed (%s: %s)", type(exc).__name__, exc)
            await self._ws_send_json(
                {"type": "mint_response", "req_id": req_id, "status": "error", "code": "mint_failed"}
            )

    # ── E2EE Binary Frame Demux & Local Engine Forwarding ─────────────────────

    async def _take_session_frame(self, raw: bytes) -> None:
        """A frame that trips this app ends the session it came in. The link to the Relay carries every other computer too."""
        try:
            await self._handle_session_binary(raw)
        except (OSError, ConnectionClosed):
            raise
        except Exception:  # noqa: BLE001
            _log.warning("connect host could not take a frame, so it ends that session", exc_info=True)
            sess = self._sessions.get(raw[: cp.SESSION_UUID_BYTES])
            if sess is not None:
                self._end_session(sess, "invalid_frame")

    async def _handle_session_binary(self, raw: bytes) -> None:
        try:
            session_uuid, payload = cp.unpack_session_frame(raw)
        except cp.ProtocolError:
            return
        sess = self._sessions.get(session_uuid)
        if sess is None:
            return

        if not sess.handshake_done:
            priv, _, device_id = self.store.get_or_create_device_key()
            if sess.handshake_state == "await_hello":
                try:
                    host_hs, cipher, client_hs = cp.host_complete_handshake(
                        payload,
                        host_device_id=device_id,
                        host_identity_priv=priv,
                    )
                except cp.ProtocolError:
                    await self._close_session(sess, notify_relay=True, reason="handshake_failed")
                    return
                if client_hs.client_jkt != sess.client_jkt:
                    await self._close_session(sess, notify_relay=True, reason="client_jkt_mismatch")
                    return
                if not self._is_client_allowed_for_tunnel(client_hs.client_jkt):
                    await self._close_session(sess, notify_relay=True, reason="client_not_approved")
                    return
                sess.pending_cipher = cipher
                sess.pending_client_hs = client_hs
                sess.pending_host_hs = host_hs
                sess.handshake_state = "await_client_auth"
                await self._ws_send_bytes(cp.pack_session_frame(session_uuid, host_hs.encode()))
                return

            if sess.handshake_state == "await_client_auth":
                pinned_jwk = self._get_tunnel_client_jwk(sess.client_jkt)
                if (
                    pinned_jwk is None
                    or sess.pending_cipher is None
                    or sess.pending_client_hs is None
                    or sess.pending_host_hs is None
                ):
                    await self._close_session(sess, notify_relay=True, reason="client_not_approved")
                    return
                try:
                    cp.host_verify_client_auth(
                        payload,
                        client_jwk=pinned_jwk,
                        host_device_id=device_id,
                        client_hs=sess.pending_client_hs,
                        host_hs=sess.pending_host_hs,
                    )
                except cp.ProtocolError:
                    await self._close_session(sess, notify_relay=True, reason="client_auth_failed")
                    return
                if not self._confirm_provisional_via_tunnel(sess.client_jkt):
                    await self._close_session(sess, notify_relay=True, reason="client_not_approved")
                    return
                sess.cipher = sess.pending_cipher
                sess.pending_cipher = None
                sess.pending_client_hs = None
                sess.pending_host_hs = None
                sess.handshake_state = "done"
                sess.handshake_done = True
                self.store.touch_approved_client(sess.client_jkt)
                return

            await self._close_session(sess, notify_relay=True, reason="invalid_handshake_state")
            return

        assert sess.cipher is not None
        try:
            plaintext = sess.cipher.decrypt(payload)
            stream_id, opcode, inner_payload = cp.decode_inner_frame(plaintext)
        except cp.ProtocolError:
            self._end_session(sess, "cipher_error")
            return
        if sess.cipher.needs_rekey():
            self._end_session(sess, "rekey_required")
            return

        if opcode == cp.OP_PING:
            await self._send_session_encrypted(
                sess,
                cp.encode_inner_frame(stream_id, cp.OP_PONG, inner_payload[:_MAX_PING_PONG_PAYLOAD_BYTES]),
            )
            return

        if opcode == cp.OP_STREAM_RST:
            hs = sess.http_streams.pop(stream_id, None)
            if hs is not None:
                if hs.task is not None and not hs.task.done():
                    sess.track_draining_task(hs.task)
                    hs.task.cancel()
                else:
                    sess.release_body_budget(hs)
            ws_s = sess.ws_streams.pop(stream_id, None)
            if ws_s is not None:
                if ws_s.reader_task is not None and not ws_s.reader_task.done():
                    sess.track_draining_task(ws_s.reader_task)
                    ws_s.reader_task.cancel()
                self._spawn(ws_s.hang_up())
            return

        if opcode == cp.OP_HTTP_REQ_HEAD:
            if stream_id in sess.http_streams or stream_id in sess.ws_streams:
                await self._send_stream_rst(sess, stream_id, "duplicate_stream", "stream_id already active")
                return
            if sess.active_stream_count >= cp.MAX_CONCURRENT_STREAMS_PER_SESSION:
                await self._send_stream_rst(sess, stream_id, "stream_limit", "too many concurrent streams")
                return
            try:
                head = cp.decode_json_payload(inner_payload)
                question = connect_own.question_in(head) if self.own is not None else None
                if question is not None:
                    sess.http_streams[stream_id] = _HostHttpStream(question.method, question.path, [], question=question)
                    return
                method = str(head.get("method") or "GET").upper()
                if method not in cp.ALLOWED_TUNNEL_HTTP_METHODS:
                    raise cp.ProtocolError(f"disallowed HTTP method {method!r}", code="invalid_method")
                path = _validate_tunnel_path(head.get("path"))
                raw_headers = _parse_header_pairs(head.get("headers"))
            except cp.ProtocolError as exc:
                await self._send_stream_rst(sess, stream_id, exc.code, str(exc))
                return
            sess.http_streams[stream_id] = _HostHttpStream(method=method, path=path, headers=raw_headers)
            return

        if opcode == cp.OP_HTTP_REQ_BODY:
            hs = sess.http_streams.get(stream_id)
            if hs is None or hs.ended:
                await self._send_stream_rst(sess, stream_id, "invalid_stream_state", "unexpected HTTP body frame")
                return
            chunk_len = len(inner_payload)
            limit = cp.MAX_HTTP_BODY_BYTES if hs.question is None else connect_own.REQUEST_MAX
            if (
                hs.body_bytes + chunk_len > limit
                or sess.buffered_body_bytes + chunk_len > cp.MAX_TUNNEL_BUFFER_BYTES
            ):
                sess.pop_http_stream_if(stream_id, hs)
                sess.release_body_budget(hs)
                await self._send_stream_rst(sess, stream_id, "body_too_large", f"HTTP request body exceeds {limit // 1024 ** 2} MiB buffer limit")
                return
            hs.body_chunks.append(inner_payload)
            hs.body_bytes += chunk_len
            sess.buffered_body_bytes += chunk_len
            return

        if opcode == cp.OP_HTTP_REQ_END:
            hs = sess.http_streams.get(stream_id)
            if hs is None or hs.ended:
                await self._send_stream_rst(sess, stream_id, "invalid_stream_state", "unexpected HTTP end frame")
                return
            hs.ended = True
            hs.task = self._spawn((self._forward_http_stream if hs.question is None else self._answer_own_computer)(sess, stream_id, hs))
            hs.task.add_done_callback(
                lambda _t, s=sess, sid=stream_id, h=hs: (
                    s.release_body_budget(h),
                    s.pop_http_stream_if(sid, h),
                )
            )
            return

        if opcode == cp.OP_WS_OPEN:
            if stream_id in sess.http_streams or stream_id in sess.ws_streams:
                await self._send_session_encrypted(
                    sess,
                    cp.encode_json_frame(stream_id, cp.OP_WS_OPEN_ERR, {"status": 400, "reason": "duplicate_stream"}),
                )
                return
            if sess.active_stream_count >= cp.MAX_CONCURRENT_STREAMS_PER_SESSION:
                await self._send_session_encrypted(
                    sess,
                    cp.encode_json_frame(stream_id, cp.OP_WS_OPEN_ERR, {"status": 429, "reason": "stream_limit"}),
                )
                return
            try:
                meta = cp.decode_json_payload(inner_payload)
                path = _validate_tunnel_path(meta.get("path"))
                raw_headers = _parse_header_pairs(meta.get("headers"))
                subprotocols = [str(s) for s in (meta.get("subprotocols") or []) if isinstance(s, str)]
            except cp.ProtocolError as exc:
                await self._send_session_encrypted(
                    sess,
                    cp.encode_json_frame(stream_id, cp.OP_WS_OPEN_ERR, {"status": 400, "reason": exc.code}),
                )
                return
            ws_stream = _HostWsStream(takes_parts=meta.get("parts") is True)
            sess.ws_streams[stream_id] = ws_stream
            ws_stream.reader_task = self._spawn(
                self._open_and_bridge_ws(sess, stream_id, ws_stream, path, raw_headers, subprotocols)
            )
            return

        if opcode in (cp.OP_WS_PART, cp.OP_WS_TEXT, cp.OP_WS_BINARY):
            ws_s = sess.ws_streams.get(stream_id)
            if ws_s is None or ws_s.ws is None:
                return
            if opcode == cp.OP_WS_PART or ws_s.held:
                ws_s.held += inner_payload
                if sum(len(stream.held) for stream in sess.ws_streams.values()) > cp.MAX_WS_MESSAGE_BYTES:
                    await self._teardown_ws_stream(sess, stream_id, 1009, "message_too_large", expected_ws_stream=ws_s)
                    return
                if opcode == cp.OP_WS_PART:
                    return
                inner_payload, ws_s.held = bytes(ws_s.held), bytearray()
            try:
                await ws_s.ws.send(inner_payload.decode("utf-8") if opcode == cp.OP_WS_TEXT else inner_payload)
            except Exception:  # noqa: BLE001
                await self._teardown_ws_stream(sess, stream_id, 1011, "upstream_send_failed", expected_ws_stream=ws_s)
            return

        if opcode == cp.OP_WS_CLOSE:
            code, reason = cp.decode_ws_close_payload(inner_payload)
            ws_s = sess.ws_streams.pop(stream_id, None)
            if ws_s is not None:
                self._spawn(ws_s.hang_up(code, reason))
                if ws_s.reader_task is not None and not ws_s.reader_task.done():
                    sess.track_draining_task(ws_s.reader_task)
                    ws_s.reader_task.cancel()

    async def _send_stream_rst(self, sess: _HostTunnelSession, stream_id: int, code: str, message: str) -> None:
        try:
            await self._send_session_encrypted(
                sess,
                cp.encode_json_frame(stream_id, cp.OP_STREAM_RST, {"code": code, "message": message}),
            )
        except Exception:  # noqa: BLE001
            pass

    async def _answer_own_computer(self, sess: _HostTunnelSession, stream_id: int, hs: _HostHttpStream) -> None:
        """본인의 다른 컴퓨터가 이 앱에 직접 부탁했다(D883). 승인은 악수 때가 아니라 지금 다시 본다 - 세션이 열린 채로 거두어졌을 수 있다."""
        body = b"".join(hs.body_chunks)
        hs.body_chunks.clear()
        try:
            assert self.own is not None and hs.question is not None
            found = await connect_own.answer(self.own, self._own_device(sess.client_jkt), hs.question, body)
            for frame in connect_own.answer_frames(stream_id, found):
                await sess.flowing.wait()
                await self._send_session_encrypted(sess, frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            await self._send_stream_rst(sess, stream_id, "question_failed", type(exc).__name__)
        finally:
            body = b""
            sess.release_body_budget(hs)
            sess.pop_http_stream_if(stream_id, hs)

    async def _forward_http_stream(self, sess: _HostTunnelSession, stream_id: int, hs: _HostHttpStream) -> None:
        body: bytes = b""
        try:
            target = await self._ensure_engine_connect_verified()
            self._assert_verified_target_current(target)
            engine_port = target.port
            # ZERO SSRF & ZERO TOCTOU: target is pinned strictly to the exact VerifiedEngineTarget
            # snapshot (origin, tunnel_secret, engine_pid) returned by capability verification.
            target_url = f"http://127.0.0.1:{engine_port}{hs.path}"
            sanitized = cp.sanitize_tunneled_headers(
                hs.headers,
                fallback_host=f"127.0.0.1:{engine_port}",
                allow_ws_upgrade=False,
            )
            # Remove content-length so httpx computes exact length from buffered body.
            req_headers = [(k, v) for k, v in sanitized if k.lower() != "content-length"]
            req_headers.append((TUNNEL_HEADER, target.tunnel_secret))
            # Retain hs.body_bytes in sess.buffered_body_bytes for the ENTIRE lifetime of ``body``
            # until ``finally:`` drops ``body`` after the upstream request completes or aborts.
            body = b"".join(hs.body_chunks)
            hs.body_chunks.clear()

            async with _owned_async_http_client(
                _HTTP_STREAM_TIMEOUT_S,
                expected_pid=target.engine_pid,
                expected_process_token=target.process_token,
            ) as client:
                async with client.stream(hs.method, target_url, headers=req_headers, content=body) as resp:
                    res_headers = [
                        [k, v]
                        for k, v in resp.headers.multi_items()
                        if k.lower() not in _STRIP_RESPONSE_HEADERS
                    ]
                    await self._send_session_encrypted(
                        sess,
                        cp.encode_json_frame(
                            stream_id,
                            cp.OP_HTTP_RES_HEAD,
                            {"status": int(resp.status_code), "headers": res_headers},
                        ),
                    )
                    async with aclosing(_pieces(resp.aiter_raw())) as pieces:
                        async for piece in pieces:
                            await sess.flowing.wait()
                            await self._send_session_encrypted(
                                sess,
                                cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_BODY, piece),
                            )
                    await self._send_session_encrypted(
                        sess,
                        cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_END, b""),
                    )
        except asyncio.CancelledError:
            raise
        except chat_engine.PeerNotVerified:
            self.invalidate_engine_verification()
            await self._send_stream_rst(sess, stream_id, "engine_unverified", chat_engine.PEER_UNVERIFIED)
        except ConnectError as exc:
            self.invalidate_engine_verification()
            await self._send_stream_rst(sess, stream_id, exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001
            self.invalidate_engine_verification()
            await self._send_stream_rst(sess, stream_id, "upstream_error", str(type(exc).__name__))
        finally:
            body = b""
            sess.release_body_budget(hs)
            sess.pop_http_stream_if(stream_id, hs)

    async def _teardown_ws_stream(
        self,
        sess: _HostTunnelSession,
        stream_id: int,
        code: int,
        reason: str,
        *,
        expected_ws_stream: _HostWsStream | None = None,
    ) -> None:
        if expected_ws_stream is not None:
            if not sess.pop_ws_stream_if(stream_id, expected_ws_stream):
                return  # somebody else took it down and says why
            ws_s = expected_ws_stream
        else:
            ws_s = sess.ws_streams.pop(stream_id, None)
        if ws_s is not None:
            self._spawn(ws_s.hang_up())
        try:
            await self._send_session_encrypted(
                sess,
                cp.encode_inner_frame(stream_id, cp.OP_WS_CLOSE, cp.encode_ws_close_payload(code, reason)),
            )
        except Exception:  # noqa: BLE001
            pass

    async def _open_and_bridge_ws(
        self,
        sess: _HostTunnelSession,
        stream_id: int,
        ws_stream: _HostWsStream,
        path: str,
        raw_headers: list[tuple[str, str]],
        subprotocols: list[str],
    ) -> None:
        try:
            target = await self._ensure_engine_connect_verified()
            self._assert_verified_target_current(target)
            engine_port = target.port
            # ZERO SSRF & ZERO TOCTOU: pinned strictly to the VerifiedEngineTarget snapshot.
            target_ws_url = f"ws://127.0.0.1:{engine_port}{path}"
            sanitized = cp.sanitize_tunneled_headers(
                raw_headers,
                fallback_host=f"127.0.0.1:{engine_port}",
                allow_ws_upgrade=False,
            )
            extra_headers = [
                (k, v) for k, v in sanitized if k.lower() not in _WS_MANAGED_HEADERS
            ]
            extra_headers.append((TUNNEL_HEADER, target.tunnel_secret))

            ws_kwargs: dict[str, Any] = {
                "additional_headers": extra_headers,
                "max_size": cp.MAX_WS_MESSAGE_BYTES,
                "close_timeout": 1,  # The engine is on this computer. Its answer only takes longer while it is busy.
                "verify_loopback_peer": True,
                "expected_peer_pid": target.engine_pid,
                "expected_peer_process_token": target.process_token,
            }
            if subprotocols:
                ws_kwargs["subprotocols"] = subprotocols

            async with _WsConnectNoRedirects(target_ws_url, **ws_kwargs) as upstream_ws:
                ws_stream.ws = upstream_ws
                await self._send_session_encrypted(
                    sess,
                    cp.encode_json_frame(
                        stream_id,
                        cp.OP_WS_OPEN_OK,
                        {"subprotocol": upstream_ws.subprotocol, "headers": [], "parts": True},
                    ),
                )
                try:
                    async for message in upstream_ws:
                        is_text = isinstance(message, str)
                        data = message.encode("utf-8") if is_text else bytes(message)
                        if len(data) > cp.MAX_WS_FRAME_BYTES and not ws_stream.takes_parts:
                            await self._teardown_ws_stream(
                                sess, stream_id, 1009, "message_too_large", expected_ws_stream=ws_stream
                            )
                            return
                        for frame in cp.ws_message_frames(stream_id, cp.OP_WS_TEXT if is_text else cp.OP_WS_BINARY, data):
                            await sess.flowing.wait()
                            await self._send_session_encrypted(sess, frame)
                except asyncio.CancelledError:
                    # Nobody reads the rest any more. Left where it is, it holds up the engine's answer until the connection is cut, and
                    # an engine that was busy for that long loses what the person sent last.
                    self._spawn(ws_stream.hang_up())
                    with suppress(ConnectionClosed):
                        async for _ in upstream_ws:
                            pass
                    raise
                await self._teardown_ws_stream(sess, stream_id, 1000, "", expected_ws_stream=ws_stream)
        except asyncio.CancelledError:
            raise
        except ConnectionClosed as exc:
            closed = exc.rcvd or exc.sent  # sent: we refused a message that is too large
            code = closed.code if closed else 1000
            reason = closed.reason if closed else ""
            if ws_stream.ws is None:
                self.invalidate_engine_verification()
                await self._send_session_encrypted(
                    sess,
                    cp.encode_json_frame(stream_id, cp.OP_WS_OPEN_ERR, {"status": 502, "reason": reason or "closed"}),
                )
            else:
                await self._teardown_ws_stream(sess, stream_id, code, reason, expected_ws_stream=ws_stream)
        except ConnectError as exc:
            self.invalidate_engine_verification()
            if ws_stream.ws is None:
                try:
                    await self._send_session_encrypted(
                        sess,
                        cp.encode_json_frame(
                            stream_id,
                            cp.OP_WS_OPEN_ERR,
                            {"status": exc.status, "reason": exc.code},
                        ),
                    )
                except Exception:  # noqa: BLE001
                    pass
            else:
                await self._teardown_ws_stream(sess, stream_id, 1011, exc.code, expected_ws_stream=ws_stream)
        except Exception as exc:  # noqa: BLE001
            self.invalidate_engine_verification()
            if ws_stream.ws is None:
                try:
                    await self._send_session_encrypted(
                        sess,
                        cp.encode_json_frame(
                            stream_id,
                            cp.OP_WS_OPEN_ERR,
                            {"status": 502, "reason": type(exc).__name__},
                        ),
                    )
                except Exception:  # noqa: BLE001
                    pass
            else:
                await self._teardown_ws_stream(sess, stream_id, 1011, type(exc).__name__, expected_ws_stream=ws_stream)
        finally:
            sess.pop_ws_stream_if(stream_id, ws_stream)


def _parse_header_pairs(raw: Any) -> list[tuple[str, str]]:
    if not isinstance(raw, list):
        return []
    pairs: list[tuple[str, str]] = []
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.append((str(item[0]), str(item[1])))
    return pairs


# ── Client Relay E2EE Tunnel Session ──────────────────────────────────────────


class _ClientStreamQueue:
    """Per-stream bounded receive queue with exact session-wide byte accounting."""

    def __init__(
        self,
        tunnel: "_ClientRelayTunnel",
        stream_id: int,
        *,
        maxsize: int = _STREAM_QUEUE_MAXSIZE,
    ) -> None:
        self._tunnel = tunnel
        self.stream_id = stream_id
        self._maxsize = maxsize
        self._q: asyncio.Queue[tuple[tuple[int, bytes] | None, int]] = asyncio.Queue()
        self.buffered_bytes: int = 0
        self._data_items: int = 0
        self._overflowed: bool = False

    def qsize(self) -> int:
        return self._q.qsize()

    def try_enqueue(self, opcode: int, payload: bytes) -> bool:
        if self._overflowed:
            return False
        size = len(payload)
        if self._data_items >= self._maxsize:
            return False
        if self._tunnel._buffered_recv_bytes + size > self._tunnel._max_session_buffered_bytes:
            return False
        self._q.put_nowait(((opcode, payload), size))
        self._data_items += 1
        self.buffered_bytes += size
        self._tunnel._buffered_recv_bytes += size
        return True

    def reset_on_overflow(self, rst_payload: bytes) -> None:
        """Drop all buffered payloads (releasing their bytes) and deliver one OP_STREAM_RST."""
        self._overflowed = True
        self._drain_locked()
        self._q.put_nowait(((cp.OP_STREAM_RST, rst_payload), 0))

    def signal_closed(self) -> None:
        """Append EOF sentinel without blocking or dropping already-buffered frames."""
        self._q.put_nowait((None, 0))

    def release(self) -> None:
        """Discard any unread buffered frames and return all accounted bytes to the tunnel."""
        self._overflowed = True
        self._drain_locked()

    def _drain_locked(self) -> None:
        while True:
            try:
                item, size = self._q.get_nowait()
            except asyncio.QueueEmpty:
                break
            if size > 0:
                self.buffered_bytes = max(0, self.buffered_bytes - size)
                self._tunnel._buffered_recv_bytes = max(0, self._tunnel._buffered_recv_bytes - size)
            if item is not None:
                self._data_items = max(0, self._data_items - 1)
        if self.buffered_bytes > 0:
            self._tunnel._buffered_recv_bytes = max(0, self._tunnel._buffered_recv_bytes - self.buffered_bytes)
            self.buffered_bytes = 0
        self._data_items = 0

    async def get(self) -> tuple[int, bytes] | None:
        item, size = await self._q.get()
        if size > 0:
            self.buffered_bytes = max(0, self.buffered_bytes - size)
            self._tunnel._buffered_recv_bytes = max(0, self._tunnel._buffered_recv_bytes - size)
        if item is not None and self._data_items > 0:
            self._data_items -= 1
        return item


class _ClientRelayTunnel:
    """Single E2EE multiplexed Client->Relay->Host WebSocket tunnel session."""

    def __init__(
        self,
        *,
        relay_url: str,
        host_device_id: str,
        host_public_key_ed25519: str,
        store: ConnectStore,
        get_access_token: Callable[[], Awaitable[str]],
        max_session_buffered_bytes: int = cp.MAX_SESSION_BUFFERED_BYTES,
        max_stream_queue_items: int = _STREAM_QUEUE_MAXSIZE,
    ) -> None:
        self.relay_url = normalize_relay_url(relay_url)
        self.host_device_id = host_device_id
        self.host_public_key_ed25519 = host_public_key_ed25519
        self.store = store
        self._get_access_token = get_access_token
        self._max_session_buffered_bytes = max(1024, int(max_session_buffered_bytes))
        self._max_stream_queue_items = max(1, int(max_stream_queue_items))

        self._ws: Any | None = None
        self._cipher: cp.TunnelCipher | None = None
        self._send_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()
        self._reader_task: asyncio.Task[None] | None = None
        self._next_stream_id = 1
        self._stream_queues: dict[int, _ClientStreamQueue] = {}
        self._buffered_recv_bytes: int = 0
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._pending_pong: tuple[int, bytes] | None = None
        self._pong_in_flight_bytes: int = 0
        self._pong_task: asyncio.Task[Any] | None = None
        self._closed = False
        self._heard_at = 0.0
        self._gone_by = 0.0  # 여태 보낸 것이 느린 망에서도 다 갔을 때
        self._asking: asyncio.Task[Any] | None = None
        self._connecting: asyncio.Task[None] | None = None
        self._gap = 0.0
        self._try_again_at = 0.0

    @property
    def is_open(self) -> bool:
        return self._ws is not None and self._cipher is not None and self._reader_task is not None and not self._reader_task.done()

    @property
    def connection(self) -> object | None:
        """What tells this connection from the next one. The other computer may have been updated in between."""
        return self._ws

    def _spawn_bg(self, coro: Awaitable[Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def _send_frame_best_effort(self, inner: bytes) -> None:
        try:
            await self.send_frame(inner)
        except Exception:  # noqa: BLE001
            pass

    def _schedule_pong(self, stream_id: int, payload: bytes) -> None:
        """Coalesce pending PONG replies to at most 1 active task + <= 1,024 B total live payload."""
        bounded_payload = payload[:_MAX_PING_PONG_PAYLOAD_BYTES]
        # Never allow in-flight ws.send() PONG payload + queued pending PONG payload to exceed 1,024 B.
        if self._pong_in_flight_bytes + len(bounded_payload) > _MAX_PING_PONG_PAYLOAD_BYTES:
            return
        self._pending_pong = (stream_id, bounded_payload)
        if self._pong_task is None or self._pong_task.done():
            self._pong_task = self._spawn_bg(self._drain_pong_loop())

    async def _drain_pong_loop(self) -> None:
        send_failed = False
        try:
            while self._pending_pong is not None and not self._closed:
                try:
                    # Acquire _send_lock BEFORE popping _pending_pong and track _pong_in_flight_bytes
                    # throughout ws.send() so live PONG payload NEVER exceeds 1,024 B.
                    async with self._send_lock:
                        pending = self._pending_pong
                        if pending is None or self._closed:
                            break
                        self._pending_pong = None
                        stream_id, payload = pending
                        payload_len = len(payload)
                        inner: bytes | None = cp.encode_inner_frame(stream_id, cp.OP_PONG, payload)
                        del pending, payload
                        self._pong_in_flight_bytes = payload_len
                        try:
                            await self._send_frame_locked(inner)
                        finally:
                            inner = None
                            self._pong_in_flight_bytes = 0
                except Exception:  # noqa: BLE001
                    send_failed = True
                    break
        finally:
            if self._pong_task is asyncio.current_task():
                self._pong_task = None
            if (
                not send_failed
                and self._pending_pong is not None
                and not self._closed
                and self._ws is not None
                and self._cipher is not None
            ):
                self._pong_task = self._spawn_bg(self._drain_pong_loop())

    async def ensure_connected(self) -> None:
        """Everyone who needs the tunnel waits for the same attempt. The Relay takes 30 a minute from one address, and a page
        asks for more things than that while it loads."""
        if self.is_open:
            return
        if self._connecting is None or self._connecting.done():
            self._closed = False
            self._connecting = asyncio.create_task(self._connect())
            self._connecting.add_done_callback(lambda task: task.cancelled() or task.exception())
        await asyncio.shield(self._connecting)

    async def _connect(self) -> None:
        pause = self._try_again_at - time.monotonic()
        if pause > 0:
            await asyncio.sleep(pause)
        async with self._connect_lock:
            if self._closed:  # since somebody asked for it
                raise ConnectionError("relay tunnel is closed")
            if self.is_open:
                return
            try:
                await self._connect_locked()
            except Exception:
                self._gap = min(self._gap * 2 or _RECONNECT_GAP_S, _RECONNECT_GAP_MAX_S)
                self._try_again_at = time.monotonic() + self._gap
                raise
            self._gap = 0.0

    async def _connect_locked(self) -> None:
        await self._teardown_locked()
        dpop_priv, _, client_jkt = self.store.get_or_create_dpop_key()
        try:
            access_token = await self._get_access_token()
        except ConnectError as exc:  # The chat would take a 401 for the other computer turning its session away.
            raise ConnectError(503, exc.code, exc.message) from exc
        ws_url = f"{_relay_ws_base(self.relay_url)}/v1/tunnel/client/{quote(self.host_device_id, safe='')}"
        dpop_proof = cp.create_dpop_proof(dpop_priv, "GET", ws_url, access_token=access_token)

        ws = await _WsConnectNoRedirects(
            ws_url,
            additional_headers={
                "Authorization": f"Bearer {access_token}",
                "DPoP": dpop_proof,
            },
            max_size=cp.MAX_FRAME_BYTES + 4096,
            ping_interval=25,
            ping_timeout=20,
        )
        owned = False
        try:
            eph_priv, client_hs = cp.client_start_handshake(client_jkt)
            await ws.send(client_hs.encode())
            host_frame = await asyncio.wait_for(ws.recv(), timeout=_HANDSHAKE_TIMEOUT_S)
            if not isinstance(host_frame, (bytes, bytearray)):
                raise cp.HandshakeError("expected binary host handshake frame", code="invalid_handshake")
            host_frame_bytes = bytes(host_frame)
            host_hs = cp.HostHandshake.decode(host_frame_bytes)
            cipher = cp.client_finish_handshake(
                host_frame_bytes,
                client_eph_priv=eph_priv,
                client_hs=client_hs,
                host_device_id=self.host_device_id,
                host_public_key_ed25519=self.host_public_key_ed25519,
            )
            client_auth = cp.client_complete_handshake_auth(
                dpop_priv,
                host_device_id=self.host_device_id,
                client_hs=client_hs,
                host_hs=host_hs,
            )
            await ws.send(client_auth.encode())
            await ws.send(cipher.encrypt(cp.encode_inner_frame(0, cp.OP_PING, b"")))
            while True:
                confirm_raw = await asyncio.wait_for(ws.recv(), timeout=_HANDSHAKE_TIMEOUT_S)
                if not isinstance(confirm_raw, (bytes, bytearray)):
                    raise cp.HandshakeError("expected binary tunnel confirmation frame", code="invalid_handshake")
                confirm_pt = cipher.decrypt(bytes(confirm_raw))
                _, confirm_op, _ = cp.decode_inner_frame(confirm_pt)
                if confirm_op == cp.OP_PONG:
                    break
            self._ws = ws
            self._cipher = cipher
            self._closed = False
            self._heard_at = time.monotonic()
            self._reader_task = asyncio.create_task(self._read_loop(ws, cipher))
            owned = True
        except ConnectionClosed as exc:
            close_reason = str(getattr(getattr(exc, "rcvd", None), "reason", "") or "")
            if close_reason == "client_not_approved":
                raise ConnectError(
                    403,
                    "client_not_approved",
                    "This device is not approved on the other computer",
                ) from exc
            raise ConnectError(
                502,
                "tunnel_handshake_closed",
                "Relay tunnel closed during handshake",
            ) from exc
        finally:
            if not owned:
                try:
                    await _to_the_end(asyncio.wait_for(ws.close(), timeout=2.0))
                except Exception:  # noqa: BLE001
                    transport = getattr(ws, "transport", None)
                    if transport is not None:
                        try:
                            transport.abort()
                        except Exception:  # noqa: BLE001
                            pass

    async def _teardown_locked(self) -> None:
        ws = self._ws
        self._ws = None
        self._cipher = None
        if self._reader_task is not None and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except (asyncio.CancelledError, Exception):
                pass
        self._reader_task = None
        self._pending_pong = None
        self._pong_task = None
        if self._bg_tasks:
            for t in list(self._bg_tasks):
                t.cancel()
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
            self._bg_tasks.clear()
        if ws is not None:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
        self._wake_all_streams()

    def _wake_all_streams(self) -> None:
        for q in list(self._stream_queues.values()):
            q.signal_closed()

    async def close(self) -> None:
        self._closed = True
        async with self._connect_lock:
            await self._teardown_locked()
            for q in list(self._stream_queues.values()):
                q.release()
            self._stream_queues.clear()
            self._buffered_recv_bytes = 0

    async def _read_loop(self, ws: Any, cipher: cp.TunnelCipher) -> None:
        try:
            async for raw in ws:
                self._heard_at = time.monotonic()
                if not isinstance(raw, (bytes, bytearray)):
                    break
                plaintext = cipher.decrypt(bytes(raw))
                if cipher.needs_rekey():
                    break
                stream_id, opcode, payload = cp.decode_inner_frame(plaintext)
                if opcode == cp.OP_PING:
                    self._schedule_pong(stream_id, payload)
                    continue
                if opcode == cp.OP_PONG:
                    continue
                q = self._stream_queues.get(stream_id)
                if q is not None:
                    if not q.try_enqueue(opcode, payload):
                        # Never block the shared reader loop on a slow/overflowing stream:
                        # drop that stream's buffered bytes, reset only that stream, and keep multiplexing.
                        if self._stream_queues.get(stream_id) is q:
                            del self._stream_queues[stream_id]
                        rst_meta = json.dumps(
                            {"code": "stream_buffer_overflow", "message": "Stream receive buffer limit exceeded"},
                            separators=(",", ":"),
                        ).encode("utf-8")
                        q.reset_on_overflow(rst_meta)
                        self._spawn_bg(
                            self._send_frame_best_effort(
                                cp.encode_inner_frame(stream_id, cp.OP_STREAM_RST, rst_meta)
                            )
                        )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            pass
        finally:
            if self._ws is ws:
                self._ws = None
                self._cipher = None
                self._spawn_bg(ws.close())  # 열쇠를 다 써서 우리가 먼저 떠나면 릴레이는 아직 모른다
            self._wake_all_streams()

    def allocate_stream(self) -> tuple[int, _ClientStreamQueue]:
        if len(self._stream_queues) >= cp.MAX_CONCURRENT_STREAMS_PER_SESSION:
            raise ConnectError(429, "stream_limit", "Too many concurrent tunnel streams")
        sid = self._next_stream_id
        self._next_stream_id = (self._next_stream_id + 1) & 0xFFFFFFFF
        if self._next_stream_id == 0:
            self._next_stream_id = 1
        q = _ClientStreamQueue(self, sid, maxsize=self._max_stream_queue_items)
        self._stream_queues[sid] = q
        return sid, q

    def give_up_stream(self, stream_id: int) -> None:
        """Nobody waits for this answer any more, so the other computer can stop working on it."""
        if self.is_open:
            self._spawn_bg(self._send_frame_best_effort(cp.encode_json_frame(stream_id, cp.OP_STREAM_RST, {"code": "reader_left"})))

    def release_stream(self, stream_id: int, expected_q: _ClientStreamQueue | None = None) -> None:
        if expected_q is not None:
            if self._stream_queues.get(stream_id) is expected_q:
                del self._stream_queues[stream_id]
            expected_q.release()
            return
        q = self._stream_queues.pop(stream_id, None)
        if q is not None:
            q.release()

    async def _send_frame_locked(self, inner: bytes) -> None:
        if self._ws is None or self._cipher is None:
            raise ConnectionError("relay tunnel is closed")
        if self._cipher.needs_rekey():
            ws = self._ws
            self._ws = None
            self._cipher = None
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
            raise ConnectionError("rekey_required")
        try:
            enc = self._cipher.encrypt(inner)
        except cp.ProtocolError as exc:
            if exc.code == "rekey_required":
                ws = self._ws
                self._ws = None
                self._cipher = None
                try:
                    await ws.close()
                except Exception:  # noqa: BLE001
                    pass
                raise ConnectionError("rekey_required") from exc
            raise
        if self._asking is None or self._asking.done():
            self._asking = self._spawn_bg(self._ask_if_alive(self._ws))
        self._gone_by = max(self._gone_by, time.monotonic()) + len(enc) / _SLOW_LINE_BYTES_S
        await asyncio.shield(self._spawn_bg(self._ws.send(enc)))  # It has its number: see _send_session_encrypted.

    async def _ask_if_alive(self, ws: Any) -> None:
        """A socket that lost its network still looks open. Without this a request waits on it for about a minute."""
        while self._ws is ws and self._stream_queues:
            now = time.monotonic()
            quiet = self._heard_at + _QUIET_LINK_S - now
            if quiet > 0:
                await asyncio.sleep(quiet)
                continue
            try:
                async with asyncio.timeout(_LINK_ANSWER_S + max(0.0, self._gone_by - now)):
                    await (await ws.ping())
            except TimeoutError:
                ws.transport.abort()
                return
            except ConnectionClosed:
                return
            self._heard_at = time.monotonic()

    async def send_frame(self, inner: bytes) -> None:
        async with self._send_lock:
            await self._send_frame_locked(inner)


# ── Client Local Loopback Per-Device Proxy ────────────────────────────────────


class LocalDeviceProxy:
    """Isolated loopback HTTP+WS proxy on ``127.0.0.1:<ephemeral_port>`` for one remote device.

    Enforces P0 Host (DNS-rebinding) & Origin (cross-origin) gates on every HTTP request
    and WebSocket upgrade, probes Direct LAN/Tailscale first (with SSRF guard), and
    transparently fails over to the E2EE Relay tunnel on the same bound local origin.
    """

    def __init__(
        self,
        *,
        device_id: str,
        name: str,
        expected_environment_id: str,
        store: ConnectStore,
        host_public_key_ed25519: str | None = None,
        engine_signing_public_key: str | None = None,
        relay_url: str | None = None,
        direct_endpoints: Sequence[str] = (),
        prefer_direct: bool = True,
        direct_only: bool = False,
        preferred_port: int | None = None,
        strict_preferred_port: bool = False,
        allowed_origins_provider: Callable[[], set[str]] | None = None,
        get_access_token: Callable[[], Awaitable[str]] | None = None,
        direct_probe_timeout_s: float = _DIRECT_PROBE_TIMEOUT_S,
        direct_probe_validator: Callable[[str], tuple[bool, str]] | None = None,
        direct_ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.device_id = device_id
        self.name = name
        self.expected_environment_id = expected_environment_id
        self.store = store
        self.host_public_key_ed25519 = host_public_key_ed25519
        self.engine_signing_public_key = engine_signing_public_key
        self.relay_url = normalize_relay_url(relay_url) if relay_url else None
        self.direct_endpoints: list[str] = list(direct_endpoints)
        self.prefer_direct = bool(prefer_direct)
        self.direct_only = bool(direct_only)
        self._preferred_port = preferred_port
        self._strict_preferred_port = bool(strict_preferred_port)
        self._allowed_origins_provider = allowed_origins_provider
        self._get_access_token = get_access_token
        self._direct_probe_timeout_s = float(direct_probe_timeout_s)
        self._direct_probe_validator = direct_probe_validator or cp.validate_direct_endpoint_url
        self._direct_ssl_context = direct_ssl_context

        self.port: int = 0
        self.transport: str = "offline"
        self.active_direct_origin: str | None = None
        self._config_generation: int = 0
        self._socket: socket.socket | None = None
        self._server: uvicorn.Server | None = None
        self._serve_task: asyncio.Task[None] | None = None
        self._reprobe_task: asyncio.Task[None] | None = None
        self._relay_tunnel: _ClientRelayTunnel | None = None
        self.line = connect_own.Line(self._get_or_create_relay_tunnel)  # to the app there, always over the Relay: a direct address leads to its chat engine only (D883)
        self._direct_websockets: set[Any] = set()
        self._last_direct_probe_diagnostic: dict[str, Any] | None = None
        self._route_lock = asyncio.Lock()
        self._stopped = False

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def proxy_ready(self) -> bool:
        """로컬 리스너의 수명만 확인한다. 복원 직후에는 경로가 아직 없을 수 있다."""
        return (
            not self._stopped
            and self._server is not None
            and self._server.started
            and not self._server.should_exit
            and self._serve_task is not None
            and not self._serve_task.done()
        )

    @property
    def transport_connected(self) -> bool:
        """선택했던 경로 이름이나 Direct 탐색 성공만으로 열린 연결을 추정하지 않는다."""
        if self.transport == "relay_e2ee":
            return self._relay_tunnel is not None and self._relay_tunnel.is_open
        return self.active_direct_origin is not None and any(
            ws.state is websockets.State.OPEN for ws in self._direct_websockets
        )

    def _origin_allowed_in_current_endpoints(self, norm_origin: str) -> bool:
        for ep in list(self.direct_endpoints):
            ok, norm = self._direct_probe_validator(ep)
            if ok and norm == norm_origin:
                return True
        return False

    async def invalidate_direct(self) -> None:
        """Clear cached Direct endpoint, advance config generation, and immediately close active Direct WebSockets."""
        async with self._route_lock:
            self._config_generation += 1
            self.active_direct_origin = None
            if self.transport in ("direct_lan", "direct_tailscale"):
                self.transport = "relay_e2ee" if (self._relay_tunnel and self._relay_tunnel.is_open) else "offline"
        active_ws = list(self._direct_websockets)
        self._direct_websockets.clear()
        for ws in active_ws:
            try:
                await ws.close(code=1001, reason="direct_route_invalidated")
            except Exception:  # noqa: BLE001
                pass

    def update_endpoints(
        self,
        *,
        direct_endpoints: Sequence[str] | None = None,
        prefer_direct: bool | None = None,
        name: str | None = None,
        engine_signing_public_key: str | None = None,
    ) -> None:
        should_invalidate = False
        if direct_endpoints is not None:
            next_eps = list(direct_endpoints)
            if next_eps != self.direct_endpoints:
                should_invalidate = True
            self.direct_endpoints = next_eps
        if prefer_direct is not None:
            next_pref = bool(prefer_direct)
            if not next_pref or next_pref != self.prefer_direct:
                should_invalidate = True
            self.prefer_direct = next_pref
        if engine_signing_public_key is not None and engine_signing_public_key != self.engine_signing_public_key:
            self.engine_signing_public_key = engine_signing_public_key
            should_invalidate = True
        if name is not None:
            self.name = name
        if should_invalidate:
            self._config_generation += 1
            self.active_direct_origin = None
            if self.transport in ("direct_lan", "direct_tailscale"):
                self.transport = "relay_e2ee" if (self._relay_tunnel and self._relay_tunnel.is_open) else "offline"
            active_ws = list(self._direct_websockets)
            self._direct_websockets.clear()
            if active_ws:
                try:
                    loop = asyncio.get_running_loop()
                    for ws in active_ws:
                        loop.create_task(ws.close(code=1001, reason="direct_route_invalidated"))
                except RuntimeError:
                    pass

    async def start(self) -> None:
        if self._server is not None:
            return
        self._stopped = False
        sock, port = _bind_loopback_socket(self._preferred_port, strict=self._strict_preferred_port)
        self._socket = sock
        self.port = port

        try:
            config = uvicorn.Config(
                self._asgi_app,
                host="127.0.0.1",
                port=port,
                interface="asgi3",
                proxy_headers=False,
                log_level="warning",
                access_log=False,
                ws="auto",
                ws_max_size=cp.MAX_WS_MESSAGE_BYTES,
                lifespan="off",
            )
            server = uvicorn.Server(config)
            # Never overwrite process signal handlers for embedded proxy instances.
            server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
            self._server = server
            self._serve_task = asyncio.create_task(
                server.serve(sockets=[sock]),
                name=f"nabla-connect-proxy-{self.device_id}",
            )
            deadline = time.monotonic() + 5.0
            while not server.started:
                if self._serve_task.done():
                    exc = self._serve_task.exception()
                    raise RuntimeError(f"local device proxy failed to start: {exc}")
                if time.monotonic() > deadline:
                    raise RuntimeError("local device proxy startup timed out")
                await asyncio.sleep(0.01)

            if not self.direct_only and self.direct_endpoints:
                self._reprobe_task = asyncio.create_task(self._background_reprobe_loop())
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        self._stopped = True
        self._config_generation += 1
        try:
            if self._reprobe_task is not None:
                self._reprobe_task.cancel()
                await asyncio.gather(self._reprobe_task, return_exceptions=True)
                self._reprobe_task = None
            if self._relay_tunnel is not None:
                await self._relay_tunnel.close()
                self._relay_tunnel = None
            await self.invalidate_direct()
            if self._server is not None:
                self._server.should_exit = True
            if self._serve_task is not None:
                try:
                    await asyncio.wait_for(self._serve_task, timeout=5.0)
                except asyncio.TimeoutError:
                    self._serve_task.cancel()
                    await asyncio.gather(self._serve_task, return_exceptions=True)
                except asyncio.CancelledError:
                    self._serve_task.cancel()
                    raise
                finally:
                    self._serve_task = None
        finally:
            if self._serve_task is not None:
                self._serve_task.cancel()
                self._serve_task = None
            self._server = None
            if self._socket is not None:
                try:
                    self._socket.close()
                except OSError:
                    pass
                self._socket = None
            self.port = 0
            self.transport = "offline"
            self.active_direct_origin = None

    # ── Hybrid Transport Selection & Direct Probing ───────────────────────────

    async def _probe_direct_endpoints_detailed(self) -> tuple[tuple[str, str] | None, str | None]:
        """Probe configured direct endpoints requiring cryptographic transport binding + Ed25519 directProof."""
        gen = self._config_generation
        endpoints = list(self.direct_endpoints)
        sig_pub = self.engine_signing_public_key
        if self._stopped or not endpoints:
            return None, "direct_unreachable"
        # Require a verified Engine signing public key for ALL Direct endpoints (both Relay-backed
        # and standalone offline pairing) so an unauthenticated peer can never hijack Direct routing.
        if not sig_pub:
            return None, "direct_unauthenticated"

        saw_cleartext_rejected = False
        cleartext_count = 0
        https_count = 0
        failure_reasons: list[str] = []
        for ep in endpoints:
            if self._stopped or self._config_generation != gen:
                return None, "config_changed"
            ok, norm = self._direct_probe_validator(ep)
            if not ok:
                if norm == "direct_tls_required":
                    saw_cleartext_rejected = True
                    cleartext_count += 1
                _log.debug("connect proxy skipped disallowed direct endpoint (%s)", norm)
                continue
            auth_ok, auth_mode = _is_transport_authenticated_direct_origin(norm)
            if not auth_ok:
                saw_cleartext_rejected = True
                cleartext_count += 1
                _log.debug("connect proxy refused unauthenticated cleartext direct endpoint (%s: %s)", norm, auth_mode)
                continue
            if auth_mode == "tls":
                https_count += 1

            challenge = cp.b64url_encode(os.urandom(32))
            qs = urlencode([("challenge", challenge)])
            if auth_mode == "loopback_owned":
                client = _owned_async_http_client(self._direct_probe_timeout_s)
            else:
                client = _direct_tls_http_client(
                    self._direct_probe_timeout_s,
                    ssl_context=self._direct_ssl_context,
                )
            try:
                async with client:
                    resp = await client.get(
                        f"{norm}/.well-known/nabla-engine/environment?{qs}",
                        headers={"Accept": "application/json"},
                    )
                    if resp.status_code == 404:
                        resp = await client.get(
                            f"{norm}/api/environment/descriptor?{qs}",
                            headers={"Accept": "application/json"},
                        )
            except (httpx.HTTPError, OSError, ConnectError, chat_engine.PeerNotVerified) as exc:
                failure_reasons.append(_classify_direct_probe_exception(exc))
                continue

            if self._stopped or self._config_generation != gen:
                return None, "config_changed"
            if resp.status_code == 403:
                failure_reasons.append(_classify_direct_http_403(resp))
                continue
            if resp.status_code == 404:
                failure_reasons.append("engine_outdated")
                continue
            if resp.status_code != 200:
                failure_reasons.append("probe_failed")
                continue
            try:
                desc = resp.json()
            except ValueError:
                failure_reasons.append("probe_failed")
                continue
            if not isinstance(desc, dict):
                failure_reasons.append("probe_failed")
                continue
            env_id = desc.get("environmentId") or desc.get("environment_id")
            if self.expected_environment_id and env_id != self.expected_environment_id:
                failure_reasons.append("probe_failed")
                continue
            proof = desc.get("directProof") or desc.get("direct_proof")
            if not isinstance(proof, Mapping):
                failure_reasons.append("engine_outdated")
                continue
            proof_ch = proof.get("challenge")
            proof_sig = proof.get("signature")
            if proof_ch != challenge or not isinstance(proof_sig, str) or not proof_sig:
                failure_reasons.append("probe_failed")
                continue
            if not cp.verify_direct_probe_proof(
                sig_pub,
                proof_sig,
                environment_id=str(env_id or ""),
                challenge=challenge,
            ):
                failure_reasons.append("probe_failed")
                continue
            if self._stopped or self._config_generation != gen:
                return None, "config_changed"
            self._last_direct_probe_diagnostic = None
            return (norm, _classify_direct_transport(norm)), None

        # Preserve exact dev error-code priority: if any cleartext candidate was rejected,
        # always report ``direct_tls_required`` even when other HTTPS candidates also failed.
        if saw_cleartext_rejected:
            self._last_direct_probe_diagnostic = _build_direct_pairing_diagnostic(
                _pick_primary_direct_probe_failure(failure_reasons)
                if failure_reasons
                else "https_not_configured",
                cleartext_candidates=cleartext_count,
                https_candidates=https_count,
            )
            return None, "direct_tls_required"
        if failure_reasons:
            primary_reason = _pick_primary_direct_probe_failure(failure_reasons)
            self._last_direct_probe_diagnostic = _build_direct_pairing_diagnostic(
                primary_reason,
                cleartext_candidates=cleartext_count,
                https_candidates=https_count,
            )
            return None, "direct_unreachable"
        self._last_direct_probe_diagnostic = _build_direct_pairing_diagnostic(
            "endpoint_unreachable",
            cleartext_candidates=cleartext_count,
            https_candidates=https_count,
        )
        return None, "direct_unreachable"

    async def probe_direct_endpoints(self) -> tuple[str, str] | None:
        """Probe configured direct endpoints (SSRF-guarded + transport-authenticated + Ed25519 directProof)."""
        result, _ = await self._probe_direct_endpoints_detailed()
        return result

    def _get_or_create_relay_tunnel(self) -> _ClientRelayTunnel:
        if self._stopped:  # nobody would close it
            raise ConnectError(503, "proxy_stopped", "Local device proxy is stopped")
        if self._relay_tunnel is not None:
            return self._relay_tunnel
        if self.direct_only or not self.relay_url or not self.host_public_key_ed25519 or self._get_access_token is None:
            raise ConnectError(503, "relay_unavailable", "No Relay fallback is configured for this device")
        self._relay_tunnel = _ClientRelayTunnel(
            relay_url=self.relay_url,
            host_device_id=self.device_id,
            host_public_key_ed25519=self.host_public_key_ed25519,
            store=self.store,
            get_access_token=self._get_access_token,
        )
        return self._relay_tunnel

    async def select_transport(self, *, force_direct_probe: bool = False) -> str:
        """Select transport-authenticated Direct if preferred and reachable, else E2EE Relay."""
        async with self._route_lock:
            if self._stopped:
                raise ConnectError(503, "proxy_stopped", "Local device proxy is stopped")
            gen = self._config_generation
            should_probe_direct = bool(self.prefer_direct and self.direct_endpoints)
            if should_probe_direct and self.active_direct_origin and not force_direct_probe:
                auth_ok, _ = _is_transport_authenticated_direct_origin(self.active_direct_origin)
                if auth_ok and self._origin_allowed_in_current_endpoints(self.active_direct_origin):
                    return self.transport
                self.active_direct_origin = None

        direct: tuple[str, str] | None = None
        direct_err: str | None = None
        if should_probe_direct:
            direct, direct_err = await self._probe_direct_endpoints_detailed()

        async with self._route_lock:
            if self._stopped:
                raise ConnectError(503, "proxy_stopped", "Local device proxy is stopped")
            if (
                direct is not None
                and self._config_generation == gen
                and self.prefer_direct
                and self._origin_allowed_in_current_endpoints(direct[0])
                and _is_transport_authenticated_direct_origin(direct[0])[0]
            ):
                self.active_direct_origin, self.transport = direct
                return self.transport
            self.active_direct_origin = None

            if self.direct_only:
                self.transport = "offline"
                if direct_err == "direct_tls_required":
                    raise ConnectError(
                        502,
                        "direct_tls_required",
                        "Direct forwarding requires HTTPS/WSS TLS or verified local loopback transport",
                    )
                raise ConnectError(502, "direct_unreachable", "Direct LAN/Tailscale endpoint is not reachable")

            tunnel = self._get_or_create_relay_tunnel()

        # 이 자물쇠를 쥔 채 기다리면 함께 온 요청들이 줄을 서서 저마다 새로 시도한다.
        await tunnel.ensure_connected()
        async with self._route_lock:
            if self._stopped:
                raise ConnectError(503, "proxy_stopped", "Local device proxy is stopped")
            if self.active_direct_origin is None:
                self.transport = "relay_e2ee"
            return self.transport

    async def _failover_to_relay(self) -> _ClientRelayTunnel:
        async with self._route_lock:
            self.active_direct_origin = None
            if self.direct_only:
                self.transport = "offline"
                raise ConnectError(502, "direct_unreachable", "Direct LAN/Tailscale endpoint is unreachable")
            tunnel = self._get_or_create_relay_tunnel()
        await tunnel.ensure_connected()
        async with self._route_lock:
            if self.active_direct_origin is None:
                self.transport = "relay_e2ee"
            return tunnel

    async def _background_reprobe_loop(self) -> None:
        while not self._stopped:
            await asyncio.sleep(_DIRECT_REPROBE_INTERVAL_S)
            if self._stopped:
                break
            async with self._route_lock:
                if (
                    self._stopped
                    or self.transport != "relay_e2ee"
                    or not self.prefer_direct
                    or not self.direct_endpoints
                ):
                    continue
                gen = self._config_generation
            try:
                direct, _ = await self._probe_direct_endpoints_detailed()
                if direct is not None:
                    async with self._route_lock:
                        if (
                            not self._stopped
                            and self._config_generation == gen
                            and self.transport == "relay_e2ee"
                            and self.prefer_direct
                            and self._origin_allowed_in_current_endpoints(direct[0])
                            and _is_transport_authenticated_direct_origin(direct[0])[0]
                        ):
                            self.active_direct_origin, self.transport = direct
            except Exception:  # noqa: BLE001
                pass

    # ── P0 Security Gates (Host & Origin) ─────────────────────────────────────

    def _allowed_origins(self) -> set[str]:
        if self._allowed_origins_provider is not None:
            return set(self._allowed_origins_provider())
        return _default_allowed_proxy_origins()

    def _check_security_gates(self, scope: Mapping[str, Any]) -> tuple[bool, str]:
        raw_headers = scope.get("headers") or []
        hosts: list[str] = []
        origins: list[str] = []
        fetch_sites: list[str] = []
        for k_bytes, v_bytes in raw_headers:
            k = k_bytes.decode("latin-1").lower()
            v = v_bytes.decode("latin-1").strip()
            if k == "host":
                hosts.append(v)
            elif k == "origin":
                origins.append(v)
            elif k == "sec-fetch-site":
                fetch_sites.append(v.lower())

        # DNS rebinding defense: exactly one Host header matching 127.0.0.1:<port> or [::1]:<port>.
        if len(hosts) != 1:
            return False, "invalid_host"
        host_val = hosts[0].lower()
        if host_val not in (f"127.0.0.1:{self.port}", f"[::1]:{self.port}"):
            return False, "invalid_host"

        # Fetch metadata defense: reject cross-site requests when Sec-Fetch-Site is supplied.
        if len(fetch_sites) > 1 or (len(fetch_sites) == 1 and fetch_sites[0] not in _ALLOWED_SEC_FETCH_SITES):
            return False, "cross_site_rejected"

        # Cross-origin defense: if Origin is present, it MUST strictly match an allowed local origin.
        if len(origins) > 1:
            return False, "origin_not_allowed"
        if len(origins) == 1:
            origin_val = origins[0].rstrip("/")
            if origin_val not in self._allowed_origins():
                return False, "origin_not_allowed"

        return True, ""

    # ── ASGI Application (HTTP + WebSocket) ───────────────────────────────────

    async def _asgi_app(self, scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        kind = scope.get("type")
        if kind not in ("http", "websocket"):
            return

        ok, reason = self._check_security_gates(scope)
        if not ok:
            if kind == "http":
                await _send_asgi_json(send, 403, {"error": {"code": reason, "message": reason}, "detail": reason})
            else:
                msg = await receive()
                if msg.get("type") == "websocket.connect":
                    await send({"type": "websocket.close", "code": 1008})
            return

        if kind == "http":
            await self._handle_http(scope, receive, send)
        else:
            await self._handle_websocket(scope, receive, send)

    async def _handle_http(self, scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        guarded_send = _GuardedAsgiSend(send)
        method = str(scope.get("method") or "GET").upper()
        if method not in cp.ALLOWED_TUNNEL_HTTP_METHODS:
            await guarded_send.send_error_or_cut(
                405,
                {"error": {"code": "method_not_allowed", "message": f"Method {method} is not allowed"}, "detail": "method_not_allowed"},
            )
            return
        path = str(scope.get("path") or "/")
        qs = scope.get("query_string") or b""
        full_path = f"{path}?{qs.decode('latin-1')}" if qs else path
        headers = [
            (k.decode("latin-1"), v.decode("latin-1"))
            for k, v in (scope.get("headers") or [])
        ]

        # Buffer request body with 16 MiB cap so transparent Direct -> Relay failover can retry cleanly.
        chunks: list[bytes] = []
        total = 0
        while True:
            event = await receive()
            etype = event.get("type")
            if etype == "http.disconnect":
                return
            if etype == "http.request":
                chunk = event.get("body") or b""
                if total + len(chunk) > cp.MAX_HTTP_BODY_BYTES:
                    await guarded_send.send_error_or_cut(
                        413,
                        {"error": {"code": "body_too_large", "message": "Request body exceeds 16 MiB"}, "detail": "body_too_large"},
                    )
                    return
                if chunk:
                    chunks.append(chunk)
                    total += len(chunk)
                if not event.get("more_body", False):
                    break
        body = b"".join(chunks)
        await _while_someone_reads(receive, self._forward_http(method, full_path, headers, body, guarded_send))

    async def _forward_http(
        self,
        method: str,
        full_path: str,
        headers: list[tuple[str, str]],
        body: bytes,
        guarded_send: _GuardedAsgiSend,
    ) -> None:
        # Ensure transport selected
        if self.active_direct_origin is None and (self._relay_tunnel is None or not self._relay_tunnel.is_open):
            try:
                await self.select_transport()
            except ConnectError as exc:
                await guarded_send.send_error_or_cut(exc.status, exc.body())
                return
            except Exception as exc:  # noqa: BLE001
                await guarded_send.send_error_or_cut(
                    502,
                    {"error": {"code": "transport_unavailable", "message": str(exc)}, "detail": "transport_unavailable"},
                )
                return

        if self.active_direct_origin is not None:
            direct_origin = self.active_direct_origin
            can_failover = False
            direct_err_code = "direct_unreachable"
            direct_err_msg = "Direct endpoint unreachable"
            try:
                await self._proxy_http_direct(direct_origin, method, full_path, headers, body, guarded_send)
                return
            except ConnectError as exc:
                direct_err_code = exc.code
                direct_err_msg = exc.message
                can_failover = not guarded_send.started
            except (httpx.ConnectError, httpx.ConnectTimeout, chat_engine.PeerNotVerified):
                # Connection was never established or peer check failed; zero request bytes were transmitted.
                can_failover = not guarded_send.started
            except (httpx.ReadError, httpx.RemoteProtocolError, OSError):
                # Request bytes may have already been transmitted; never retry non-idempotent methods.
                can_failover = (not guarded_send.started) and _is_retryable_method(method)

            if self.direct_only or not can_failover:
                await guarded_send.send_error_or_cut(
                    502,
                    {"error": {"code": direct_err_code, "message": direct_err_msg}, "detail": direct_err_code},
                )
                return
            # Transparent failover to E2EE Relay on the SAME 127.0.0.1:<port>!
            try:
                await self._failover_to_relay()
            except Exception as exc:  # noqa: BLE001
                await guarded_send.send_error_or_cut(
                    502,
                    {"error": {"code": "relay_failover_failed", "message": str(exc)}, "detail": "relay_failover_failed"},
                )
                return

        await self._proxy_http_relay(method, full_path, headers, body, guarded_send)

    async def _proxy_http_direct(
        self,
        direct_origin: str,
        method: str,
        full_path: str,
        headers: list[tuple[str, str]],
        body: bytes,
        send: _GuardedAsgiSend,
    ) -> None:
        ok, norm_origin = self._direct_probe_validator(direct_origin)
        if not ok:
            if norm_origin == "direct_tls_required":
                raise ConnectError(
                    502,
                    "direct_tls_required",
                    "Direct HTTP forwarding requires HTTPS TLS or verified local loopback transport",
                )
            raise httpx.ConnectError(f"disallowed direct origin: {norm_origin}")
        auth_ok, auth_mode = _is_transport_authenticated_direct_origin(norm_origin)
        if not auth_ok:
            raise ConnectError(
                502,
                "direct_tls_required",
                "Direct HTTP forwarding requires HTTPS TLS or verified local loopback transport",
            )
        target_host = urlsplit(norm_origin).netloc
        sanitized = cp.sanitize_tunneled_headers(
            headers,
            fallback_host=target_host,
            allow_ws_upgrade=False,
        )
        fwd_headers = [
            (k, v)
            for k, v in sanitized
            if k.lower() not in _STRIP_RESPONSE_HEADERS and k.lower() != "content-length"
        ]
        if auth_mode == "loopback_owned":
            client = _owned_async_http_client(_HTTP_STREAM_TIMEOUT_S, connect_timeout=self._direct_probe_timeout_s)
        else:
            client = _direct_tls_http_client(
                _HTTP_STREAM_TIMEOUT_S,
                connect_timeout=self._direct_probe_timeout_s,
                ssl_context=self._direct_ssl_context,
            )
        async with client:
            async with client.stream(method, f"{norm_origin}{full_path}", headers=fwd_headers, content=body) as resp:
                res_headers = [
                    (k.encode("latin-1"), v.encode("latin-1"))
                    for k, v in resp.headers.multi_items()
                    if k.lower() not in _STRIP_RESPONSE_HEADERS
                ]
                await send({"type": "http.response.start", "status": int(resp.status_code), "headers": res_headers})
                async with aclosing(_pieces(resp.aiter_raw())) as pieces:
                    async for piece in pieces:
                        await send({"type": "http.response.body", "body": piece, "more_body": True})
                await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def _proxy_http_relay(
        self,
        method: str,
        full_path: str,
        headers: list[tuple[str, str]],
        body: bytes,
        send: _GuardedAsgiSend,
    ) -> None:
        sanitized = cp.sanitize_tunneled_headers(
            headers,
            fallback_host=f"127.0.0.1:{self.port}",
            allow_ws_upgrade=False,
        )
        retryable = _is_retryable_method(method)
        for attempt in range(2):
            sent_request = False
            try:
                tunnel = self._get_or_create_relay_tunnel()
                await tunnel.ensure_connected()
                stream_id, q = tunnel.allocate_stream()
                ended = False
                try:
                    await tunnel.send_frame(
                        cp.encode_json_frame(
                            stream_id,
                            cp.OP_HTTP_REQ_HEAD,
                            {"method": method, "path": full_path, "headers": [[k, v] for k, v in sanitized]},
                        )
                    )
                    offset = 0
                    while offset < len(body):
                        piece = body[offset : offset + cp.STREAM_CHUNK_BYTES]
                        await tunnel.send_frame(cp.encode_inner_frame(stream_id, cp.OP_HTTP_REQ_BODY, piece))
                        offset += len(piece)
                    sent_request = True  # 호스트는 이 마지막 프레임을 받아야 요청을 돌린다. 그 전에 끊긴 것은 다시 보내도 두 번 돌지 않는다
                    await tunnel.send_frame(cp.encode_inner_frame(stream_id, cp.OP_HTTP_REQ_END, b""))

                    while True:
                        item = await asyncio.wait_for(q.get(), timeout=_HTTP_STREAM_TIMEOUT_S)
                        if item is None:
                            ended = True
                            raise ConnectionError("tunnel closed mid-stream")
                        opcode, payload = item
                        if opcode == cp.OP_HTTP_RES_HEAD:
                            meta = cp.decode_json_payload(payload)
                            status = int(meta.get("status") or 502)
                            res_headers = [
                                (str(k).encode("latin-1"), str(v).encode("latin-1"))
                                for k, v in _parse_header_pairs(meta.get("headers"))
                                if str(k).lower() not in _STRIP_RESPONSE_HEADERS
                            ]
                            await send({"type": "http.response.start", "status": status, "headers": res_headers})
                        elif opcode == cp.OP_HTTP_RES_BODY:
                            await send({"type": "http.response.body", "body": payload, "more_body": True})
                        elif opcode == cp.OP_HTTP_RES_END:
                            ended = True
                            await send({"type": "http.response.body", "body": b"", "more_body": False})
                            return
                        elif opcode == cp.OP_STREAM_RST:
                            ended = True
                            meta = cp.decode_json_payload(payload)
                            await send.send_error_or_cut(
                                502,
                                {"error": {"code": str(meta.get("code") or "stream_rst"), "message": str(meta.get("message") or "stream reset")}, "detail": "stream_rst"},
                            )
                            return
                finally:
                    tunnel.release_stream(stream_id, expected_q=q)
                    if isinstance(q, _ClientStreamQueue):
                        q.release()
                    if not ended:
                        tunnel.give_up_stream(stream_id)
            except (ConnectionError, ConnectionClosed, OSError):
                if send.started or attempt == 1 or (sent_request and not retryable):
                    await send.send_error_or_cut(
                        502,
                        {"error": {"code": "tunnel_disconnected", "message": "Relay tunnel disconnected"}, "detail": "tunnel_disconnected"},
                    )
                    return
                continue
            except Exception as exc:  # noqa: BLE001
                await send.send_error_or_cut(
                    502,
                    {"error": {"code": "tunnel_error", "message": str(exc)}, "detail": "tunnel_error"},
                )
                return

    async def _handle_websocket(self, scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        connect_msg = await receive()
        if connect_msg.get("type") != "websocket.connect":
            return

        path = str(scope.get("path") or "/ws")
        qs = scope.get("query_string") or b""
        full_path = f"{path}?{qs.decode('latin-1')}" if qs else path
        headers = [
            (k.decode("latin-1"), v.decode("latin-1"))
            for k, v in (scope.get("headers") or [])
        ]
        subprotocols = [str(s) for s in (scope.get("subprotocols") or []) if isinstance(s, str)]

        if self.active_direct_origin is None and (self._relay_tunnel is None or not self._relay_tunnel.is_open):
            try:
                await self.select_transport()
            except Exception:  # noqa: BLE001
                await send({"type": "websocket.close", "code": 1011})
                return

        if self.active_direct_origin is not None:
            direct_origin = self.active_direct_origin
            try:
                await self._proxy_ws_direct(direct_origin, full_path, headers, subprotocols, receive, send)
                return
            except (OSError, websockets.exceptions.WebSocketException, ConnectError, chat_engine.PeerNotVerified):
                if self.direct_only:
                    await send({"type": "websocket.close", "code": 1011})
                    return
                try:
                    await self._failover_to_relay()
                except Exception:  # noqa: BLE001
                    await send({"type": "websocket.close", "code": 1011})
                    return

        await self._proxy_ws_relay(full_path, headers, subprotocols, receive, send)

    async def _proxy_ws_direct(
        self,
        direct_origin: str,
        full_path: str,
        headers: list[tuple[str, str]],
        subprotocols: list[str],
        receive: Callable,
        send: Callable,
    ) -> None:
        ok, norm_origin = self._direct_probe_validator(direct_origin)
        if not ok:
            if norm_origin == "direct_tls_required":
                raise ConnectError(
                    502,
                    "direct_tls_required",
                    "Direct WebSocket forwarding requires WSS TLS or verified local loopback transport",
                )
            raise OSError(f"disallowed direct origin: {norm_origin}")
        auth_ok, auth_mode = _is_transport_authenticated_direct_origin(norm_origin)
        if not auth_ok:
            raise ConnectError(
                502,
                "direct_tls_required",
                "Direct WebSocket forwarding requires WSS TLS or verified local loopback transport",
            )
        ws_base = "wss://" + norm_origin[len("https://") :] if norm_origin.startswith("https://") else "ws://" + norm_origin[len("http://") :]
        target_host = urlsplit(norm_origin).netloc
        sanitized = cp.sanitize_tunneled_headers(
            headers,
            fallback_host=target_host,
            allow_ws_upgrade=False,
        )
        extra_headers = [(k, v) for k, v in sanitized if k.lower() not in _WS_MANAGED_HEADERS]
        ws_kwargs: dict[str, Any] = {
            "additional_headers": extra_headers,
            "max_size": cp.MAX_WS_MESSAGE_BYTES,
            "open_timeout": self._direct_probe_timeout_s,
            "verify_loopback_peer": auth_mode == "loopback_owned",
            "block_metadata_dns": auth_mode == "tls",
        }
        if auth_mode == "tls" and self._direct_ssl_context is not None:
            ws_kwargs["ssl"] = self._direct_ssl_context
        if subprotocols:
            ws_kwargs["subprotocols"] = subprotocols

        async with _WsConnectNoRedirects(f"{ws_base}{full_path}", **ws_kwargs) as upstream:
            self._direct_websockets.add(upstream)
            try:
                accept_event: dict[str, Any] = {"type": "websocket.accept"}
                if upstream.subprotocol:
                    accept_event["subprotocol"] = upstream.subprotocol
                await send(accept_event)

                async def c2u() -> None:
                    while True:
                        event = await receive()
                        etype = event.get("type")
                        if etype == "websocket.disconnect":
                            await upstream.close(code=int(event.get("code") or 1000))
                            return
                        if etype == "websocket.receive":
                            if event.get("text") is not None:
                                await upstream.send(event["text"])
                            elif event.get("bytes") is not None:
                                await upstream.send(event["bytes"])

                async def u2c() -> None:
                    try:
                        async for msg in upstream:
                            if isinstance(msg, str):
                                await send({"type": "websocket.send", "text": msg})
                            else:
                                await send({"type": "websocket.send", "bytes": bytes(msg)})
                        await send({"type": "websocket.close", "code": 1000})
                    except ConnectionClosed as exc:
                        closed = exc.rcvd or exc.sent
                        await send({"type": "websocket.close", "code": closed.code if closed else 1000})

                t1 = asyncio.create_task(c2u())
                t2 = asyncio.create_task(u2c())
                done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
                for p in pending:
                    p.cancel()
                await asyncio.gather(*done, *pending, return_exceptions=True)
            finally:
                self._direct_websockets.discard(upstream)

    async def _proxy_ws_relay(
        self,
        full_path: str,
        headers: list[tuple[str, str]],
        subprotocols: list[str],
        receive: Callable,
        send: Callable,
    ) -> None:
        try:
            tunnel = self._get_or_create_relay_tunnel()
            await tunnel.ensure_connected()
        except Exception:  # noqa: BLE001
            await send({"type": "websocket.close", "code": 1011})
            return

        sanitized = cp.sanitize_tunneled_headers(
            headers,
            fallback_host=f"127.0.0.1:{self.port}",
            allow_ws_upgrade=False,
        )
        stream_id, q = tunnel.allocate_stream()
        try:
            await tunnel.send_frame(
                cp.encode_json_frame(
                    stream_id,
                    cp.OP_WS_OPEN,
                    {
                        "path": full_path,
                        "headers": [[k, v] for k, v in sanitized],
                        "subprotocols": subprotocols,
                        "parts": True,
                    },
                )
            )
            first = await asyncio.wait_for(q.get(), timeout=_HANDSHAKE_TIMEOUT_S)
            if first is None or first[0] != cp.OP_WS_OPEN_OK:
                await send({"type": "websocket.close", "code": 1011})
                return
            open_meta = cp.decode_json_payload(first[1])
            host_takes_parts = open_meta.get("parts") is True
            accept_event: dict[str, Any] = {"type": "websocket.accept"}
            if isinstance(open_meta.get("subprotocol"), str) and open_meta["subprotocol"]:
                accept_event["subprotocol"] = open_meta["subprotocol"]
            await send(accept_event)

            async def c2h() -> None:
                while True:
                    event = await receive()
                    etype = event.get("type")
                    if etype == "websocket.disconnect":
                        code = int(event.get("code") or 1000)
                        try:
                            await tunnel.send_frame(
                                cp.encode_inner_frame(stream_id, cp.OP_WS_CLOSE, cp.encode_ws_close_payload(code, ""))
                            )
                        except Exception:  # noqa: BLE001
                            pass
                        return
                    if etype == "websocket.receive":
                        text = event.get("text")
                        data = text.encode("utf-8") if text is not None else bytes(event.get("bytes") or b"")
                        if len(data) > cp.MAX_WS_FRAME_BYTES and not host_takes_parts:
                            await tunnel.send_frame(
                                cp.encode_inner_frame(stream_id, cp.OP_WS_CLOSE, cp.encode_ws_close_payload(1009, "message_too_large"))
                            )
                            await send({"type": "websocket.close", "code": 1009, "reason": "message_too_large"})
                            return
                        for frame in cp.ws_message_frames(stream_id, cp.OP_WS_BINARY if text is None else cp.OP_WS_TEXT, data):
                            await tunnel.send_frame(frame)

            async def h2c() -> None:
                held = bytearray()
                while True:
                    item = await q.get()
                    if item is None:
                        await send({"type": "websocket.close", "code": 1001})
                        return
                    opcode, payload = item
                    if opcode == cp.OP_WS_PART or (held and opcode in (cp.OP_WS_TEXT, cp.OP_WS_BINARY)):
                        held += payload
                        if len(held) > cp.MAX_WS_MESSAGE_BYTES:
                            await send({"type": "websocket.close", "code": 1009, "reason": "message_too_large"})
                            return
                        if opcode == cp.OP_WS_PART:
                            continue
                        payload, held = bytes(held), bytearray()
                    if opcode == cp.OP_WS_TEXT:
                        await send({"type": "websocket.send", "text": payload.decode("utf-8", errors="replace")})
                    elif opcode == cp.OP_WS_BINARY:
                        await send({"type": "websocket.send", "bytes": payload})
                    elif opcode == cp.OP_WS_CLOSE:
                        code, reason = cp.decode_ws_close_payload(payload)
                        await send({"type": "websocket.close", "code": code, "reason": reason})
                        return
                    elif opcode == cp.OP_STREAM_RST:
                        await send({"type": "websocket.close", "code": 1011})
                        return

            t1 = asyncio.create_task(c2h())
            t2 = asyncio.create_task(h2c())
            done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
            for p in pending:
                p.cancel()
            await asyncio.gather(*done, *pending, return_exceptions=True)
        except Exception:  # noqa: BLE001
            try:
                await send({"type": "websocket.close", "code": 1011})
            except Exception:  # noqa: BLE001
                pass
        finally:
            tunnel.release_stream(stream_id, expected_q=q)
            if isinstance(q, _ClientStreamQueue):
                q.release()
            tunnel.give_up_stream(stream_id)  # It may still open there: nobody waited long enough, or the screen left before it did.


async def _send_asgi_json(send: Callable, status: int, body: Mapping[str, Any]) -> None:
    raw = json.dumps(dict(body), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": int(status),
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(raw)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": raw, "more_body": False})


# ── ConnectManager (Top-Level Coordinator) ────────────────────────────────────


def _device_connection_status(
    proxy: LocalDeviceProxy | None, relay_online: bool | None, relay_error: str | None,
) -> dict[str, Any]:
    """연결 상태는 관측한 범위까지만 높인다.

    offline은 릴레이가 확인한 부재, unknown은 근거 부족, reachable은 호스트 등록,
    proxy_ready는 로컬 리스너, transport_connected는 실제 전송 연결을 뜻한다.
    awaiting_approval은 승인 요청의 202 응답에서만 쓴다. 엔진 세션, 환경 등록과
    RPC는 브라우저만 확인할 수 있어 어느 상태도 Chat 준비를 보장하지 않는다.
    """
    proxy_ready = proxy is not None and proxy.proxy_ready
    transport_connected = proxy is not None and proxy.transport_connected
    via_relay = proxy is not None and proxy.transport == "relay_e2ee"
    if proxy_ready and transport_connected and (not via_relay or relay_online is True):
        state, reason = "transport_connected", None
    elif relay_online is False:
        state, reason = "offline", "host_offline"
    elif relay_error:
        state, reason = "unknown", relay_error
    elif proxy is not None and not proxy_ready:
        state, reason = "unknown", "proxy_unavailable"
    elif via_relay and relay_online is True and not transport_connected:
        state, reason = "reachable", "tunnel_disconnected"
    elif proxy_ready:
        state = "proxy_ready"
        reason = "transport_unavailable" if proxy.transport == "offline" else None
    elif relay_online is True:
        state, reason = "reachable", None
    else:
        state, reason = "unknown", None
    return {
        "relay_online": relay_online,
        "proxy_ready": proxy_ready,
        "transport_connected": transport_connected,
        "engine_authenticated": None,
        "connection_state": state,
        "reason_code": reason,
    }


@dataclass
class _ApprovalWait:
    """Somebody has to approve this computer on the other one."""

    answer: dict[str, Any]
    epochs: tuple[int, int, int]  # of the stop, the sign-out and the disconnect that would end it
    since: float
    asked_at: float
    manual_connect: bool
    session_key: str | None = field(repr=False)  # ApiAuth가 이미 해시한 세션 키
    asking: bool = False

    def expired(self) -> bool:
        expires = self.answer.get("expires_at")
        return (time.monotonic() - self.since >= cp.PENDING_APPROVAL_TTL_S
                or (isinstance(expires, (int, float)) and time.time() >= expires))


def _refresh_needed() -> ConnectError:
    return ConnectError(409, "refresh_needed", "Refresh this window and click Connect again.")


def _wait_ended() -> ConnectError:
    return ConnectError(409, "approval_wait_ended", "This connection attempt has ended.")


@dataclass
class _PendingPkceLogin:
    login_id: str
    poll_token: str
    code_verifier: str
    relay_url: str
    expires_at: float
    stop_epoch: int = 0
    logout_epoch: int = 0


class ConnectManager:
    """Coordinates Connect storage, auth, Host tunnel daemon, Client proxies, and PeerLinks."""

    def __init__(
        self,
        *,
        store: ConnectStore | None = None,
        connect_dir: Path | str | None = None,
        data_root: Path | str | None = None,
        engine: LocalEngineBridge | None = None,
        allowed_proxy_origins: Iterable[str] | None = None,
        direct_probe_timeout_s: float = _DIRECT_PROBE_TIMEOUT_S,
        direct_probe_validator: Callable[[str], tuple[bool, str]] | None = None,
        direct_ssl_context: ssl.SSLContext | None = None,
        relay_http_transport: httpx.AsyncBaseTransport | None = None,
        revocation_flush_interval_s: float = _REVOCATION_FLUSH_INTERVAL_S,
    ) -> None:
        self._data_root = Path(data_root) if data_root is not None else None
        if store is not None:
            self.store = store
        elif connect_dir is not None:
            self.store = ConnectStore(connect_dir)
        elif self._data_root is not None:
            self.store = ConnectStore(self._data_root / "config" / "connect")
        else:
            self.store = ConnectStore()

        self.engine = engine or LocalEngineBridge(
            data_root=self._data_root,
            direct_ssl_context=direct_ssl_context,
        )
        self._extra_allowed_origins = set(allowed_proxy_origins) if allowed_proxy_origins is not None else None
        self._direct_probe_timeout_s = float(direct_probe_timeout_s)
        self._direct_probe_validator = direct_probe_validator or cp.validate_direct_endpoint_url
        self._direct_ssl_context = direct_ssl_context
        self._relay_http_transport = relay_http_transport
        self._revocation_flush_interval_s = max(0.05, float(revocation_flush_interval_s))

        self.host_runner = HostTunnelRunner(
            self.store,
            self.engine,
            refresh_auth_fn=self._refresh_auth_if_possible,
            on_pending_revocation=self._wake_revocation_flusher,
            on_schedule_revocation_retry=self._schedule_revocation_retry,
            retry_interval_provider=lambda: self._revocation_flush_interval_s,
            connection_guard=self._connection_guard,
            on_device_removed=self._handle_device_removed_notice,
        )
        self.guest_caller = connect_guest.GuestCaller(self._relay_client, self._guest_token, lambda: self.store.get_or_create_device_key()[0])
        self._code_worker = connect_pairing.TagWorker()
        self._pairing_create_gen = 0
        self._pairing_create_lock = asyncio.Lock()
        self._removal_notice_lock = asyncio.Lock()
        self._proxies: dict[str, LocalDeviceProxy] = {}
        self._device_generation: dict[str, int] = {}
        self._device_disconnect_epoch: dict[str, int] = {}
        self._device_teardown_count: dict[str, int] = {}
        self._device_start_locks: dict[str, asyncio.Lock] = {}
        self._refresh_lock = asyncio.Lock()
        self._stop_epoch = 0
        self._stopping_count = 0
        self._logout_epoch = 0
        self._logging_out_count = 0
        self._restore_tasks: set[asyncio.Task[None]] = set()
        self._refresh_tasks: set[asyncio.Task[Any]] = set()
        self._refused_renewal = "", 0.0  # The refresh token the relay refused last, and when.
        self._pending_logins: dict[str, _PendingPkceLogin] = {}
        self._approval_waits: dict[tuple[str, str], _ApprovalWait] = {}
        self._revocation_wake = asyncio.Event()
        self._revocation_stop = asyncio.Event()
        self._revocation_task: asyncio.Task[None] | None = None
        self._revocation_item_tasks: set[asyncio.Task[Any]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready_cb_registered = False
        self._started = False

    def _relay_client(self, *, timeout: float = _HTTP_RELAY_TIMEOUT_S) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
            transport=self._relay_http_transport,
            verify=loopback_peer.default_ssl_context(),
        )

    async def _guest_token(self, rejected: str | None = None) -> tuple[str, str]:
        if rejected is not None:
            await self._refresh_auth_if_possible(self.store.get_settings()["relay_url"], rejected=rejected)
        relay_url, token, _ = await self._require_access_token()
        return relay_url, token

    def _reach(self, is_open: bool) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """릴레이를 지나 이 PC 의 한 문(`is_open`)에 지금 닿을 수 있는가와, 이 PC 의 로그인."""
        settings = self.store.get_settings()
        runner, auth = self.host_runner, self.store.load_auth(settings["relay_url"])
        if auth is None or (not runner.connected and self._sign_in_expired(auth)):
            state = "sign_in"
        elif not settings["host_enabled"]:
            state = "off"
        elif not runner.connected:
            state = "connecting"
        else:
            state = "ready" if is_open else "unavailable"
        return {"state": state, "relay_url": settings["relay_url"], "device_id": self.store.get_or_create_device_key()[2]}, auth

    def invite_reach(self) -> dict[str, Any]:
        """초대받은 사람이 지금 이 PC 에 닿을 수 있는가(D780) - 초대 링크를 만들기 전에 화면이 묻는다."""
        reach, auth = self._reach(self.host_runner.guests_open)
        profile = account_profile(auth) if auth else {}
        return {**reach, "name": profile.get("name", ""), "email": profile.get("email", "")}

    def hook_reach(self) -> dict[str, Any]:
        """바깥 서비스의 요청이 지금 이 PC 에 닿을 수 있는가(D824) - webhook 의 주소와 함께 화면이 묻는다."""
        return self._reach(self.host_runner.hooks_open)[0]

    def hook_key(self) -> bytes:
        """webhook 의 주소를 뽑는 열쇠(`connect_hooks.token_of`)."""
        return connect_hooks.key_of(self.store.get_or_create_device_key()[0])

    def _proxy_allowed_origins(self) -> set[str]:
        base = _default_allowed_proxy_origins(self.engine.try_engine_port())
        if self._extra_allowed_origins is not None:
            base |= self._extra_allowed_origins
        return base

    def _on_supervisor_engine_ready(self) -> None:
        """Thread-safe hook invoked by chat_engine_supervisor whenever local Engine reaches RUNNING."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self.notify_engine_ready)
                return
            except RuntimeError:
                pass
        self.host_runner.invalidate_engine_verification()

    def notify_engine_ready(self) -> None:
        """Invalidate cached Engine capability verification and immediately wake pending-revocation flush."""
        self.host_runner.invalidate_engine_verification()
        self.host_runner.reset_revocation_backoff()
        self._wake_revocation_flusher()

    def _wake_revocation_flusher(self) -> None:
        if self._revocation_stop.is_set():
            return  # stop() ended it, and start() works through the queue
        self._ensure_revocation_flusher_running()
        self._revocation_wake.set()

    def _schedule_revocation_retry(self) -> None:
        """Wake the background flusher so it sleeps until the earliest per-item retry deadline."""
        if self._revocation_stop.is_set():
            return
        self._ensure_revocation_flusher_running()
        self._revocation_wake.set()

    def _ensure_revocation_flusher_running(self) -> None:
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if not self._ready_cb_registered:
            chat_engine_supervisor.register_ready_callback(self._on_supervisor_engine_ready)
            self._ready_cb_registered = True
        if self._revocation_task is None or self._revocation_task.done():
            self._revocation_stop.clear()
            self._revocation_task = asyncio.create_task(
                self._revocation_flush_loop(),
                name="nabla-connect-revocation-flusher",
            )

    async def _revocation_flush_loop(self) -> None:
        """Retry pending local Engine revocations and orphaned credentials on per-item backoff schedules."""
        while not self._revocation_stop.is_set():
            self._revocation_wake.clear()
            sleep_timeout: float | None = None
            try:
                if "flush_pending_revocations" in self.host_runner.__dict__:
                    if await asyncio.to_thread(self.store.list_pending_revocations) or self.host_runner.has_orphan_engine_client_ids():
                        await self.host_runner.flush_pending_revocations()
                        has_pending = (
                            bool(await asyncio.to_thread(self.store.list_pending_revocations))
                            or self.host_runner.has_orphan_engine_client_ids()
                        )
                        sleep_timeout = self._revocation_flush_interval_s if has_pending else None
                else:
                    sleep_timeout = await self.host_runner.schedule_due_revocations(self._revocation_item_tasks)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                sleep_timeout = self._revocation_flush_interval_s
            wake_task = asyncio.create_task(self._revocation_wake.wait())
            stop_task = asyncio.create_task(self._revocation_stop.wait())
            try:
                _, pending_tasks = await asyncio.wait(
                    {wake_task, stop_task},
                    timeout=sleep_timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for t in pending_tasks:
                    t.cancel()
                await asyncio.gather(*pending_tasks, return_exceptions=True)
            except asyncio.CancelledError:
                wake_task.cancel()
                stop_task.cancel()
                await asyncio.gather(wake_task, stop_task, return_exceptions=True)
                raise

    async def start(self) -> None:
        self._started = True
        try:
            from backend import engine_grants

            await asyncio.to_thread(engine_grants.refresh_home, self.store.connect_dir / "engine-grants")
        except Exception as exc:  # noqa: BLE001 - 짝지은 PC 의 설정을 못 고쳐도 Connect 는 뜬다
            _log.warning("Could not refresh the PC Home connection (%s)", type(exc).__name__)
        self._ensure_revocation_flusher_running()
        try:
            if "flush_pending_revocations" in self.host_runner.__dict__:
                await self.host_runner.flush_pending_revocations()
            else:
                await self.host_runner.flush_pending_revocations(respect_backoff=True)
        except Exception:  # noqa: BLE001
            pass
        await self._sync_host_runner()
        await self._restore_saved_proxies()
        role = asyncio.create_task(self._ask_role_once())       # nobody waits for it: the app opens at once
        self._refresh_tasks.add(role)
        role.add_done_callback(self._refresh_tasks.discard)

    def _bump_device_generation(self, device_id: str) -> int:
        next_gen = self._device_generation.get(device_id, 0) + 1
        self._device_generation[device_id] = next_gen
        return next_gen

    def _bump_device_disconnect_epoch(self, device_id: str) -> int:
        next_epoch = self._device_disconnect_epoch.get(device_id, 0) + 1
        self._device_disconnect_epoch[device_id] = next_epoch
        return next_epoch

    def _connection_guard(self) -> Callable[[str], bool]:
        stop, logout = self._stop_epoch, self._logout_epoch
        disconnects = self._device_disconnect_epoch.copy()

        def unchanged(device_id: str) -> bool:
            try:
                self._ensure_connect_not_cancelled(device_id, stop, disconnects.get(device_id, 0), logout_epoch=logout)
            except ConnectError:
                return False
            return True

        return unchanged

    def _connection_epochs(self, device_id: str) -> tuple[int, int, int]:
        return self._stop_epoch, self._logout_epoch, self._device_disconnect_epoch.get(device_id, 0)

    def _ensure_connect_not_cancelled(
        self,
        device_id: str,
        stop_epoch: int,
        disconnect_epoch: int,
        *,
        logout_epoch: int | None = None,
    ) -> None:
        if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if logout_epoch is not None and (self._logging_out_count > 0 or self._logout_epoch != logout_epoch):
            raise ConnectError(401, "not_signed_in", "Signed out while connecting")
        if (
            self._device_teardown_count.get(device_id, 0) > 0
            or self._device_disconnect_epoch.get(device_id, 0) != disconnect_epoch
        ):
            raise ConnectError(409, "device_disconnected", "Device was disconnected while connecting")

    def _begin_device_teardown(self, device_id: str) -> None:
        for role in ("client", "peer"):
            self._approval_waits.pop((device_id, role), None)
        self._device_teardown_count[device_id] = self._device_teardown_count.get(device_id, 0) + 1
        self._bump_device_generation(device_id)
        self._bump_device_disconnect_epoch(device_id)

    def _end_device_teardown(self, device_id: str) -> None:
        self._bump_device_generation(device_id)
        self._bump_device_disconnect_epoch(device_id)
        remaining = self._device_teardown_count.get(device_id, 1) - 1
        if remaining <= 0:
            self._device_teardown_count.pop(device_id, None)
        else:
            self._device_teardown_count[device_id] = remaining

    def _device_start_lock(self, device_id: str) -> asyncio.Lock:
        lock = self._device_start_locks.get(device_id)
        if lock is None:
            lock = asyncio.Lock()
            self._device_start_locks[device_id] = lock
        return lock

    async def _restore_saved_proxies(self) -> None:
        """Bind loopback proxies on their exact saved ports for auto-connected devices across restarts.

        Skips devices explicitly disconnected (``auto_connect=False``) and refuses to silently bind
        a different ephemeral port on port collision so Chat's persisted loopback origin never
        desynchronizes from the active proxy (leaving the device disconnected for user reconnect).
        """
        if not self._started:
            return
        settings = await asyncio.to_thread(self.store.get_settings)
        saved_devices = await asyncio.to_thread(self.store.list_saved_devices)
        if not saved_devices:
            return
        prefer_direct = bool(settings["prefer_direct"])
        for saved in saved_devices:
            if not self._started:
                return
            device_id = str(saved.get("device_id") or "").strip()
            env_id = str(saved.get("engine_environment_id") or "").strip()
            if not device_id or not env_id or device_id in self._proxies:
                continue
            preferred_port = saved.get("local_proxy_port")
            if (
                not isinstance(preferred_port, int)
                or isinstance(preferred_port, bool)
                or not (1024 <= preferred_port <= 65535)
                or preferred_port in FORBIDDEN_PORTS
            ):
                continue
            relay_url_raw = saved.get("relay_url")
            relay_url = str(relay_url_raw).strip() if isinstance(relay_url_raw, str) and relay_url_raw.strip() else None
            direct_only = relay_url is None
            direct_endpoints = [str(ep) for ep in (saved.get("direct_endpoints") or []) if isinstance(ep, str) and ep.strip()]
            host_pub = saved.get("public_key_ed25519")
            host_pub_str = str(host_pub).strip() if isinstance(host_pub, str) and host_pub.strip() else None
            engine_sig_pub = saved.get("engine_signing_public_key")
            engine_sig_pub_str = str(engine_sig_pub).strip() if isinstance(engine_sig_pub, str) and engine_sig_pub.strip() else None
            stop_epoch = self._stop_epoch
            gen = self._device_generation.get(device_id, 0)
            logout_epoch = self._logout_epoch
            if (
                not self._started
                or self._stopping_count > 0
                or self._device_teardown_count.get(device_id, 0) > 0
                or (not direct_only and self._logging_out_count > 0)
            ):
                if not self._started or self._stopping_count > 0:
                    return
                continue
            owner_user_id = ""
            if direct_only:
                if not direct_endpoints:
                    continue
                token_cb = None
            else:
                if not host_pub_str:
                    continue
                auth = await asyncio.to_thread(self.store.load_auth, relay_url)
                if auth is None:
                    continue
                owner_user_id = (auth.get("account") or {}).get("user_id") or ""
                if (
                    not self._started
                    or self._stopping_count > 0
                    or self._stop_epoch != stop_epoch
                    or self._device_teardown_count.get(device_id, 0) > 0
                    or self._logging_out_count > 0
                    or self._logout_epoch != logout_epoch
                    or device_id in self._proxies
                    or self._device_generation.get(device_id, 0) != gen
                ):
                    if not self._started or self._stopping_count > 0:
                        return
                    continue
                target_relay = relay_url

                async def _make_token_cb(rurl: str = target_relay) -> str:
                    _, tok, _ = await self._require_access_token(rurl)
                    return tok

                token_cb = _make_token_cb

            if not self.store.can_auto_connect(device_id, saved, owner_user_id):
                continue
            proxy = LocalDeviceProxy(
                device_id=device_id,
                name=str(saved.get("name") or device_id),
                expected_environment_id=env_id,
                store=self.store,
                host_public_key_ed25519=host_pub_str,
                engine_signing_public_key=engine_sig_pub_str,
                relay_url=relay_url,
                direct_endpoints=direct_endpoints,
                prefer_direct=True if direct_only else prefer_direct,
                direct_only=direct_only,
                preferred_port=preferred_port,
                strict_preferred_port=True,
                allowed_origins_provider=self._proxy_allowed_origins,
                get_access_token=token_cb,
                direct_probe_timeout_s=self._direct_probe_timeout_s,
                direct_probe_validator=self._direct_probe_validator,
                direct_ssl_context=self._direct_ssl_context,
            )
            registered = False
            try:
                try:
                    await proxy.start()
                except Exception as exc:  # noqa: BLE001
                    _log.warning(
                        "Could not restore saved Connect proxy for %s on port %s: %s",
                        device_id,
                        preferred_port,
                        type(exc).__name__,
                    )
                    continue

                current_saved = await asyncio.to_thread(self.store.get_saved_device, device_id)
                if (
                    not self._started
                    or self._stopping_count > 0
                    or self._stop_epoch != stop_epoch
                    or self._device_teardown_count.get(device_id, 0) > 0
                    or (not direct_only and (self._logging_out_count > 0 or self._logout_epoch != logout_epoch))
                    or device_id in self._proxies
                    or self._device_generation.get(device_id, 0) != gen
                    or current_saved is None
                    or not self.store.can_auto_connect(device_id, current_saved, owner_user_id)
                ):
                    if not self._started or self._stopping_count > 0:
                        return
                    continue

                self._proxies[device_id] = proxy
                registered = True
            finally:
                if not registered:
                    await proxy.stop()

            async def _probe_restored(target_proxy: LocalDeviceProxy) -> None:
                try:
                    await target_proxy.select_transport(force_direct_probe=True)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    pass

            task = asyncio.create_task(_probe_restored(proxy), name=f"nabla-connect-restore-{device_id}")
            self._restore_tasks.add(task)
            task.add_done_callback(self._restore_tasks.discard)

    async def stop(self) -> None:
        self._started = False
        self._stopping_count += 1
        self._stop_epoch += 1
        self._pending_logins.clear()
        self._approval_waits.clear()
        try:
            if self._ready_cb_registered:
                chat_engine_supervisor.unregister_ready_callback(self._on_supervisor_engine_ready)
                self._ready_cb_registered = False
            self._revocation_stop.set()
            self._revocation_wake.set()
            if self._revocation_task is not None:
                self._revocation_task.cancel()
                try:
                    await self._revocation_task
                except (asyncio.CancelledError, Exception):
                    pass
                self._revocation_task = None
            if self._revocation_item_tasks:
                item_tasks = list(self._revocation_item_tasks)
                self._revocation_item_tasks.clear()
                for task in item_tasks:
                    task.cancel()
                await asyncio.gather(*item_tasks, return_exceptions=True)
            if self._restore_tasks:
                restore_tasks = list(self._restore_tasks)
                self._restore_tasks.clear()
                for task in restore_tasks:
                    task.cancel()
                await asyncio.gather(*restore_tasks, return_exceptions=True)
            if self._refresh_tasks:
                cur_loop = asyncio.get_running_loop()
                refresh_tasks = list(self._refresh_tasks)
                self._refresh_tasks.clear()
                same_loop_refresh: list[asyncio.Task[Any]] = []
                for task in refresh_tasks:
                    if task.get_loop() is cur_loop:
                        task.cancel()
                        same_loop_refresh.append(task)
                    else:
                        try:
                            task.get_loop().call_soon_threadsafe(task.cancel)
                        except RuntimeError:
                            pass
                if same_loop_refresh:
                    await asyncio.gather(*same_loop_refresh, return_exceptions=True)
            self._loop = None
            await self.host_runner.stop()
            await self.host_runner.cancel_mint_cleanup_tasks()
            while self._proxies:
                proxies = list(self._proxies.values())
                self._proxies.clear()
                for proxy in proxies:
                    await proxy.stop()
        finally:
            self._stop_epoch += 1
            self._stopping_count = max(0, self._stopping_count - 1)

    def close(self) -> None:
        self.store.close()

    async def _sync_host_runner(self) -> None:
        stop_epoch = self._stop_epoch
        logout_epoch = self._logout_epoch
        if self._stopping_count > 0 or self._logging_out_count > 0:
            await self.host_runner.stop()
            return
        settings = await asyncio.to_thread(self.store.get_settings)
        auth = await asyncio.to_thread(self.store.load_auth, settings["relay_url"])
        if (
            self._stopping_count > 0
            or self._stop_epoch != stop_epoch
            or self._logging_out_count > 0
            or self._logout_epoch != logout_epoch
        ):
            await self.host_runner.stop()
            return
        if settings["host_enabled"] and auth is not None:
            await self.host_runner.start()
        else:
            await self.host_runner.stop()

    # ── Auth Management ───────────────────────────────────────────────────────

    async def _refresh_auth_if_possible(self, relay_url: str, *, rejected: str | None = None) -> dict[str, Any] | None:
        stop_epoch = self._stop_epoch
        logout_epoch = self._logout_epoch
        if self._stopping_count > 0 or self._logging_out_count > 0:
            return None
        norm_url = normalize_relay_url(relay_url)

        async def _do_refresh() -> dict[str, Any] | None:
            # 호스트 재연결과 기기 조회가 같은 갱신 자격을 동시에 소비하지 않게 하고,
            # 호출한 HTTP 요청이 중간에 끊겨도 회전된 refresh token 저장은 끝까지 마친다.
            async with self._refresh_lock:
                if (self._stopping_count or self._stop_epoch != stop_epoch
                        or self._logging_out_count or self._logout_epoch != logout_epoch):
                    return None
                auth = self.store.load_auth(norm_url)
                if auth is None:
                    return None
                if rejected is not None:
                    if auth.get("access_token") != rejected:
                        return auth
                elif self.host_runner.refusal == "clock_wrong" or int(auth.get("expires_at") or 0) > int(time.time()) + 60:
                    return auth  # A wrong clock cannot tell when a token ends. The relay can, and then `rejected` is set.
                return await self._rotate_auth(norm_url, auth)

        task = asyncio.create_task(_do_refresh())
        self._refresh_tasks.add(task)

        def _cleanup(done: asyncio.Task[Any]) -> None:
            self._refresh_tasks.discard(done)
            if not done.cancelled():
                _ = done.exception()

        task.add_done_callback(_cleanup)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            cur = asyncio.current_task()
            if task.cancelled() and (cur is None or cur.cancelling() == 0):
                return None
            raise

    def _sign_in_expired(self, auth: Mapping[str, Any] | None) -> bool:
        """Only signing in again helps: the relay refused to renew this sign-in, or it ended and cannot be renewed."""
        if auth is None:
            return False
        if auth.get("refresh_token"):
            return auth["refresh_token"] == self._refused_renewal[0]
        return 0 < int(auth.get("expires_at") or 0) <= int(time.time())

    async def _rotate_auth(self, norm_url: str, auth: dict[str, Any]) -> dict[str, Any] | None:
        stop_epoch = self._stop_epoch
        logout_epoch = self._logout_epoch
        refresh_token = str(auth.get("refresh_token") or "")
        if not refresh_token:
            return auth
        refused, at = self._refused_renewal
        if refresh_token == refused and time.monotonic() - at < _REFUSED_RENEWAL_S:
            return auth
        try:
            async with self._relay_client() as client:
                resp = await client.post(
                    f"{norm_url}/v1/auth/refresh",
                    headers={"Accept": "application/json"},
                    json={"refresh_token": refresh_token},
                )
        except (httpx.HTTPError, OSError):
            if (
                self._stopping_count > 0
                or self._stop_epoch != stop_epoch
                or self._logging_out_count > 0
                or self._logout_epoch != logout_epoch
            ):
                return None
            return auth
        if (
            self._stopping_count > 0
            or self._stop_epoch != stop_epoch
            or self._logging_out_count > 0
            or self._logout_epoch != logout_epoch
        ):
            return None
        if resp.status_code == 401:
            self._refused_renewal = refresh_token, time.monotonic()
        if resp.status_code != 200:
            return auth
        self._refused_renewal = "", 0.0
        doc = resp.json()
        if not isinstance(doc, dict) or not doc.get("access_token"):
            return auth
        updated = {
            "access_token": doc["access_token"],
            "refresh_token": doc.get("refresh_token") or refresh_token,
            "expires_at": int(doc.get("expires_at") or (int(time.time()) + 3600)),
            "account": doc.get("account") or auth.get("account") or {},
            "auth_mode": auth.get("auth_mode") or "supabase",
            "relay_url": norm_url,
        }
        # Save synchronously in the same event-loop turn as the epoch/count check above so
        # logout()'s synchronous clear_auth() can never be overtaken by a late refresh write.
        self.store.save_auth(norm_url, updated)
        if "role_proof" in doc or not self.store.role_known():      # a relay that cannot tell now changes nothing
            self.store.save_role_proof(_role_proof(doc))
        return updated

    async def _ask_role_once(self) -> None:
        """A sign-in from before D882 was never told its role. Renew it once, so that an admin does not wait for the next renewal."""
        try:
            relay_url = self.store.get_settings()["relay_url"]
            auth = None if self.store.role_known() else await asyncio.to_thread(self.store.load_auth, relay_url)
            if auth is not None:
                await self._refresh_auth_if_possible(relay_url, rejected=auth["access_token"])
        except Exception as exc:  # noqa: BLE001 - the next renewal tells it
            _log.info("connect: could not ask for this account's role (%s)", type(exc).__name__)

    async def _require_access_token(self, relay_url: str | None = None) -> tuple[str, str, dict[str, Any]]:
        stop_epoch = self._stop_epoch
        logout_epoch = self._logout_epoch
        if self._stopping_count > 0:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0:
            raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
        settings = self.store.get_settings()
        target_relay = normalize_relay_url(relay_url) if relay_url else settings["relay_url"]
        auth = self.store.load_auth(target_relay)
        if auth is None:
            raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
        if int(auth.get("expires_at") or 0) <= int(time.time()) + 60:
            refreshed = await self._refresh_auth_if_possible(target_relay)
            if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
                raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
            if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
                raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
            if refreshed is not None:
                auth = refreshed
            elif self.store.load_auth(target_relay) is None:
                raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
            if self._sign_in_expired(auth) and int(auth.get("expires_at") or 0) <= int(time.time()):
                raise ConnectError(401, "not_signed_in", "Your sign-in expired. Sign in again.")
        token = str(auth.get("access_token") or "")
        if not token:
            raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
        return target_relay, token, auth

    async def start_auth(self, *, relay_url: str | None = None) -> dict[str, Any]:
        stop_epoch = self._stop_epoch
        logout_epoch = self._logout_epoch
        if self._stopping_count > 0:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0:
            raise ConnectError(401, "not_signed_in", "Sign out is in progress")
        if relay_url:
            try:
                norm = normalize_relay_url(relay_url)
            except ValueError as exc:
                raise ConnectError(400, "invalid_relay_url", str(exc)) from exc
            self.store.update_settings({"relay_url": norm})
        settings = self.store.get_settings()
        target_relay = settings["relay_url"]

        code_verifier = secrets.token_urlsafe(48)
        code_challenge = cp.b64url_encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
        try:
            async with self._relay_client() as client:
                resp = await client.post(
                    f"{target_relay}/v1/auth/start",
                    headers={"Accept": "application/json"},
                    json={
                        "code_challenge": code_challenge,
                        "code_challenge_method": "S256",
                        "device_name": settings["device_name"],
                    },
                )
        except (httpx.HTTPError, OSError) as exc:
            raise ConnectError(502, "relay_unreachable", f"Could not reach relay: {type(exc).__name__}") from exc

        if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
            raise ConnectError(401, "not_signed_in", "Signed out during sign-in")

        if resp.status_code >= 400:
            raise _relay_error(resp, "auth_start_failed", "Could not start the sign-in. Try again.")
        doc = resp.json()
        login_id = str(doc.get("login_id") or "")
        poll_token = str(doc.get("poll_token") or "")
        authorize_url = str(doc.get("authorize_url") or "")
        expires_in = int(doc.get("expires_in") or _PKCE_LOGIN_TTL_S)
        if not login_id or not poll_token or not authorize_url:
            raise ConnectError(502, "invalid_relay_response", "Relay returned incomplete PKCE login data")
        authorize_url = _validate_authorize_url(authorize_url)

        self._prune_pending_logins()
        self._pending_logins[login_id] = _PendingPkceLogin(
            login_id=login_id,
            poll_token=poll_token,
            code_verifier=code_verifier,
            relay_url=target_relay,
            expires_at=time.monotonic() + max(30, expires_in),
            stop_epoch=stop_epoch,
            logout_epoch=logout_epoch,
        )
        return {
            "login_id": login_id,
            "authorize_url": authorize_url,
            "expires_in": expires_in,
        }

    def _prune_pending_logins(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._pending_logins.items() if v.expires_at <= now]
        for k in expired:
            self._pending_logins.pop(k, None)

    async def poll_auth(self, login_id: str) -> tuple[int, dict[str, Any]]:
        if self._stopping_count > 0:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0:
            raise ConnectError(401, "not_signed_in", "Signed out during sign-in")
        self._prune_pending_logins()
        pending = self._pending_logins.get(login_id)
        if pending is None:
            raise ConnectError(404, "login_not_found", "Sign-in session expired or not found")
        if pending.stop_epoch != self._stop_epoch:
            self._pending_logins.pop(login_id, None)
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if pending.logout_epoch != self._logout_epoch:
            self._pending_logins.pop(login_id, None)
            raise ConnectError(401, "not_signed_in", "Signed out during sign-in")

        try:
            async with self._relay_client() as client:
                resp = await client.post(
                    f"{pending.relay_url}/v1/auth/poll",
                    headers={"Accept": "application/json"},
                    json={
                        "login_id": pending.login_id,
                        "poll_token": pending.poll_token,
                        "code_verifier": pending.code_verifier,
                    },
                )
        except (httpx.HTTPError, OSError):
            return 202, {"status": "pending"}  # The person is still in the browser, and the next question comes in a moment.

        if self._stopping_count > 0 or self._stop_epoch != pending.stop_epoch:
            self._pending_logins.pop(login_id, None)
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0 or self._logout_epoch != pending.logout_epoch:
            self._pending_logins.pop(login_id, None)
            raise ConnectError(401, "not_signed_in", "Signed out during sign-in")

        if resp.status_code in (202, 429) or resp.status_code >= 500:
            return 202, {"status": "pending"}
        if resp.status_code >= 400:
            self._pending_logins.pop(login_id, None)
            raise _relay_error(resp, "auth_poll_failed", "The sign-in did not finish. Try again.")

        doc = resp.json()
        self._pending_logins.pop(login_id, None)
        if not isinstance(doc, dict) or not doc.get("access_token"):
            raise ConnectError(502, "invalid_relay_response", "Relay poll returned no access token")

        auth_mode = await self._detect_relay_auth_mode(pending.relay_url)
        profile = account_profile({**doc, "auth_mode": auth_mode})
        pending.logout_epoch = await self._sign_out_former(pending.relay_url, profile, pending.logout_epoch)
        if self._stopping_count > 0 or self._stop_epoch != pending.stop_epoch:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0 or self._logout_epoch != pending.logout_epoch:
            raise ConnectError(401, "not_signed_in", "Signed out during sign-in")
        self.store.save_auth(
            pending.relay_url,
            {
                "access_token": doc["access_token"],
                "refresh_token": doc.get("refresh_token") or "",
                "expires_at": int(doc.get("expires_at") or (int(time.time()) + 3600)),
                "account": profile,
                "auth_mode": auth_mode,
                "relay_url": pending.relay_url,
            },
        )
        self.store.save_role_proof(_role_proof(doc))
        self._bring_back()
        # First-time sign-in with no explicit host_enabled preference registers this computer
        # on the user's account so same-account PCs and Remote MCP can discover it immediately.
        # Fresh unsigned-in ConnectStore defaults remain host_enabled=False and explicit opt-out is respected.
        if not self.store.has_setting("host_enabled"):
            engine_unsupported = False
            try:
                await self.engine.verify_connect_capability()
            except ConnectError as exc:
                engine_unsupported = exc.code == "engine_connect_unsupported"
            except Exception:  # noqa: BLE001
                pass
            if not engine_unsupported:
                if self._stopping_count > 0 or self._stop_epoch != pending.stop_epoch:
                    raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
                if self._logging_out_count > 0 or self._logout_epoch != pending.logout_epoch:
                    raise ConnectError(401, "not_signed_in", "Signed out during sign-in")
                self.store.update_settings({"host_enabled": True})
        await self._sync_host_runner()
        if self._started:
            await self._restore_saved_proxies()
        if self._stopping_count > 0 or self._stop_epoch != pending.stop_epoch:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0 or self._logout_epoch != pending.logout_epoch:
            raise ConnectError(401, "not_signed_in", "Signed out during sign-in")
        return 200, {
            "status": "authenticated",
            "account": profile,
            "relay_url": pending.relay_url,
            "auth_mode": auth_mode,
        }

    async def _sign_out_former(self, relay_url: str, account: Mapping[str, Any], logout_epoch: int) -> int:
        """Another account signs in here: first end what the former one had open, as signing out does, or whoever signed in could reach the computers of
        somebody else. Signing in again as the same account keeps every connection. Returns the logout epoch that the sign-in goes on with."""
        former = self.store.load_auth(relay_url)
        if former is None:                                          # signed out, so nothing is open, or signed in on another relay
            another = any(not proxy.direct_only for proxy in self._proxies.values())
        else:
            user_id = (former.get("account") or {}).get("user_id")
            another = not user_id or user_id != account.get("user_id")
        if not another or self._logout_epoch != logout_epoch:       # somebody signed out meanwhile: this sign-in is over, and the caller says so
            return logout_epoch
        await asyncio.shield(self.logout())                         # to the end, also when the screen that asked goes away
        return logout_epoch + 2

    def _bring_back(self) -> None:
        """Somebody signed in here: a computer that was removed from an account on another computer is reachable again."""
        if self.store.get_settings()["host_removed"]:
            self.store.update_settings({"host_enabled": True, "host_removed": False})
        self.host_runner.asked_here = True

    async def _detect_relay_auth_mode(self, relay_url: str) -> str:
        try:
            async with self._relay_client(timeout=5.0) as client:
                resp = await client.get(f"{normalize_relay_url(relay_url)}/healthz")
            if resp.status_code == 200:
                mode = resp.json().get("auth_mode")
                if isinstance(mode, str) and mode:
                    return mode
        except Exception:  # noqa: BLE001
            pass
        return "supabase"

    async def login_shared_secret(
        self,
        *,
        shared_secret: str,
        relay_url: str | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(shared_secret, str) or not shared_secret.strip():
            raise ConnectError(400, "invalid_shared_secret", "shared_secret is required")
        stop_epoch = self._stop_epoch
        logout_epoch = self._logout_epoch
        if self._stopping_count > 0:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0:
            raise ConnectError(401, "not_signed_in", "Sign out is in progress")
        if relay_url:
            try:
                norm = normalize_relay_url(relay_url)
            except ValueError as exc:
                raise ConnectError(400, "invalid_relay_url", str(exc)) from exc
            self.store.update_settings({"relay_url": norm})
        settings = self.store.get_settings()
        target_relay = settings["relay_url"]

        body: dict[str, Any] = {"secret": shared_secret.strip()}
        if account_id is not None and account_id.strip():
            body["account_id"] = account_id.strip()

        try:
            async with self._relay_client() as client:
                resp = await client.post(
                    f"{target_relay}/v1/auth/shared-secret",
                    headers={"Accept": "application/json"},
                    json=body,
                )
        except (httpx.HTTPError, OSError) as exc:
            raise ConnectError(502, "relay_unreachable", f"Could not reach relay: {type(exc).__name__}") from exc

        if resp.status_code >= 400:
            raise _relay_error(resp, "shared_secret_failed", "Could not sign in with the shared secret.")

        doc = resp.json()
        if not isinstance(doc, dict) or not doc.get("access_token"):
            raise ConnectError(502, "invalid_relay_response", "Relay returned no access token")

        logout_epoch = await self._sign_out_former(target_relay, doc.get("account") or {}, logout_epoch)
        if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
            raise ConnectError(401, "not_signed_in", "Signed out during sign-in")
        self.store.save_auth(
            target_relay,
            {
                "access_token": doc["access_token"],
                "refresh_token": doc.get("refresh_token") or "",
                "expires_at": int(doc.get("expires_at") or (int(time.time()) + 3600)),
                "account": doc.get("account") or {},
                "auth_mode": "shared_secret",
                "relay_url": target_relay,
            },
        )
        self.store.save_role_proof(_role_proof(doc))
        self._bring_back()
        await self._sync_host_runner()
        if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
            raise ConnectError(401, "not_signed_in", "Signed out during sign-in")
        return {
            "status": "authenticated",
            "account": doc.get("account") or {},
            "relay_url": target_relay,
            "auth_mode": "shared_secret",
        }

    async def logout(self) -> dict[str, Any]:
        settings = self.store.get_settings()
        relay_url = settings["relay_url"]
        auth = self.store.load_auth(relay_url)
        # Atomically invalidate pending PKCE logins, stored auth, and advance the logout epoch
        # BEFORE any await so concurrent logins/refreshes/connects cannot leave credentials behind.
        self._logging_out_count += 1
        self._logout_epoch += 1
        self._pending_logins.clear()
        self._approval_waits.clear()
        try:
            self.store.clear_auth(relay_url)
            self.store.expire_pending_approvals()
            await asyncio.gather(self.host_runner.stop(), self._leave_account(relay_url, auth))
            # Disconnect Relay-backed active proxies cleanly.
            while True:
                relay_items = [(dev_id, proxy) for dev_id, proxy in list(self._proxies.items()) if not proxy.direct_only]
                if not relay_items:
                    break
                for dev_id, proxy in relay_items:
                    self._bump_device_generation(dev_id)
                    self._bump_device_disconnect_epoch(dev_id)
                    self._proxies.pop(dev_id, None)
                    await proxy.stop()
        finally:
            self._logout_epoch += 1
            self._logging_out_count = max(0, self._logging_out_count - 1)
        return {"ok": True}

    async def _leave_account(self, relay_url: str, auth: Mapping[str, Any] | None) -> None:
        """Take this computer off the account that signed out: the relay does not give a computer to another account while it is on one."""
        if auth is None:
            return
        device_url = f"{relay_url}/v1/devices/{self.store.get_or_create_device_key()[2]}"
        token = auth.get("access_token")
        try:
            async with asyncio.timeout(_LEAVE_ACCOUNT_S), self._relay_client() as client:
                gone = await client.delete(device_url, params=_MAY_RETURN, headers={"Authorization": f"Bearer {token}"})
                if gone.status_code == 401:
                    renewed = await client.post(f"{relay_url}/v1/auth/refresh", json={"refresh_token": auth.get("refresh_token")})
                    await client.delete(device_url, params=_MAY_RETURN, headers={"Authorization": f"Bearer {renewed.json()['access_token']}"})
        except Exception as exc:  # noqa: BLE001 - the person is signed out either way
            _log.info("connect: this computer may still be on the account it signed out of (%s)", type(exc).__name__)

    # ── Status & Settings ─────────────────────────────────────────────────────

    async def get_status(self) -> dict[str, Any]:
        settings = self.store.get_settings()
        relay_url = settings["relay_url"]
        auth = self.store.load_auth(relay_url)
        _, _, device_id = self.store.get_or_create_device_key()

        env_id = self.host_runner.engine_environment_id
        engine_connect_supported: bool | None = None
        connect_info: dict[str, Any] | None = None
        connect_info_error: ConnectError | None = None
        try:
            connect_info = await self.engine.get_connect_info()
            if env_id is None and isinstance(connect_info.get("environmentId"), str) and connect_info["environmentId"].strip():
                env_id = connect_info["environmentId"].strip()
            engine_connect_supported = _parse_engine_connect_supported(connect_info)
        except ConnectError as exc:
            connect_info_error = exc
            if exc.code == "engine_connect_unsupported" or exc.status == 404:
                engine_connect_supported = False

        direct_endpoints: list[str] = []
        lan_endpoints: list[dict[str, str]] = []
        direct_pairing_diagnostic: dict[str, Any] | None = None
        if settings["direct_mode"] == "private":
            direct_endpoints = await self.engine.discover_direct_endpoints(
                direct_mode="private",
                connect_info=connect_info,
            )
            lan_endpoints, direct_pairing_diagnostic = await self.engine.list_lan_endpoints_with_diagnostics(
                direct_mode="private",
                connect_info=connect_info,
                connect_info_error=connect_info_error,
                engine_connect_supported=engine_connect_supported,
            )

        approvals = self.store.list_pending_approvals()
        account_view = None
        auth_mode = None
        owner_uid: str | None = None
        expired = self._sign_in_expired(auth)
        if auth is not None:
            account_view = account_profile(auth)
            auth_mode = str(auth.get("auth_mode") or "supabase")
            owner_uid = str((auth.get("account") or {}).get("user_id") or "") or None

        from backend import engine_grants

        pc_home_summary = await asyncio.to_thread(
            engine_grants.active_home_summary,
            self.store.connect_dir / "engine-grants",
            owner_uid,
        )

        # 로컬 터널이 열려 있어도 릴레이가 이 소켓을 교체했을 수 있다.
        tunnel_connected = self.host_runner.connected
        relay_online, relay_seen = self.host_runner.relay_presence()
        host_reason = None
        if not settings["host_enabled"]:
            host_reason = "removed_from_account" if settings["host_removed"] and auth is not None else "host_disabled"
        elif auth is None or (expired and not tunnel_connected):
            host_reason = "not_signed_in"
        elif engine_connect_supported is False:
            host_reason = "engine_connect_unsupported"
        elif connect_info_error is not None and connect_info_error.code == "engine_unreachable":
            host_reason = "engine_unreachable"
        elif not tunnel_connected:
            host_reason = self.host_runner.refusal or "tunnel_disconnected"
        elif relay_online is None:
            host_reason = "relay_status_stale"

        return {
            "signed_in": auth is not None and not expired,
            **({"sign_in_expired": True} if expired else {}),
            "account": account_view,
            "relay_url": relay_url,
            "auth_mode": auth_mode,
            "this_device": {
                "device_id": device_id,
                "name": settings["device_name"],
                "platform": _platform_name(),
                "engine_environment_id": env_id,
                "environment_id": env_id,
                "engine_connect_supported": engine_connect_supported,
                "host_enabled": bool(settings["host_enabled"]),
                "allow_remote_mcp": bool(settings.get("allow_remote_mcp", True)),
                "pc_home": pc_home_summary,
                "tunnel_connected": tunnel_connected,
                "relay_online": relay_online,
                "relay_last_seen_at": relay_seen,
                "last_seen_at": relay_seen,
                "transport_connected": tunnel_connected,
                "proxy_ready": False,
                "engine_authenticated": None,
                "connection_state": "reachable" if relay_online else "unknown",
                "reason_code": host_reason,
                "engine_mcp_url": self.host_runner.engine_mcp_url,
                "engine_mcp_error": self.host_runner.engine_mcp_error,
                "require_device_approval": bool(settings["require_device_approval"]),
                "direct_mode": settings["direct_mode"],
                "prefer_direct": bool(settings["prefer_direct"]),
                "direct_endpoints": direct_endpoints,
                "lan_endpoints": lan_endpoints,
                "direct_pairing_diagnostic": direct_pairing_diagnostic,
            },
            "pending_approvals_count": len(approvals),
            "active_connections_count": len(self._proxies),
        }

    async def update_settings(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        before = self.store.get_settings()
        # Fail closed BEFORE persisting direct_mode='private' (which launches Engine with --lan)
        # or enabling host mode against an unpatched Engine lacking connectProtocolVersion >= 1.
        if patch.get("direct_mode") == "private" and before["direct_mode"] != "private":
            await self.engine.verify_connect_capability()
        elif patch.get("host_enabled") is True and not before["host_enabled"]:
            try:
                await self.engine.verify_connect_capability()
            except ConnectError as exc:
                if exc.code == "engine_connect_unsupported":
                    raise
        if patch.get("host_enabled") is True:
            patch = {**patch, "host_removed": False}
            self.host_runner.asked_here |= not before["host_enabled"]

        try:
            after = self.store.update_settings(patch)
        except ValueError as exc:
            code = "invalid_relay_url" if "relay_url" in patch else "invalid_settings"
            raise ConnectError(400, code, str(exc)) from exc

        # Same step as the save above, so of two overlapping requests the newer choice stays on every open connection.
        for proxy in self._proxies.values():
            proxy.update_endpoints(prefer_direct=after["prefer_direct"])

        if before["direct_mode"] != after["direct_mode"]:
            self.host_runner.invalidate_engine_verification()
            chat_engine_supervisor.restart_for_connect_settings()

        host_changed = (
            before["host_enabled"] != after["host_enabled"]
            or before["relay_url"] != after["relay_url"]
            or before["device_name"] != after["device_name"]
            or before["direct_mode"] != after["direct_mode"]
        )
        if host_changed:
            if after["host_enabled"] and self.store.load_auth(after["relay_url"]) is not None:
                await self.host_runner.restart()
            else:
                await self.host_runner.stop()

        # Last, because it waits for work on outgoing connections: a host that was just switched off must not stay reachable meanwhile.
        if not after["prefer_direct"] or before["prefer_direct"] != after["prefer_direct"]:
            for proxy in list(self._proxies.values()):
                await proxy.invalidate_direct()

        return await self.get_status()

    async def revoke_pc_home(self) -> dict[str, Any]:
        """Disconnect/revoke all active PC Home links on this computer (D756)."""
        from backend import audit, engine_grants, pc_home_here

        settings = self.store.get_settings()
        auth = self.store.load_auth(settings["relay_url"])
        owner_uid = str((auth.get("account") or {}).get("user_id") or "") or None if auth else None
        count = await asyncio.to_thread(
            engine_grants.revoke_all_homes,
            self.store.connect_dir / "engine-grants",
            owner_uid,
        )
        if count > 0:
            await asyncio.to_thread(
                audit.record,
                "pc_home.revoked",
                "PC Home disconnected by owner",
                detail={"revoked_count": count},
            )
            await pc_home_here.left(self.store)
        status = await self.get_status()
        status["revoked_count"] = count
        return status

    # ── Devices, Connect, Disconnect, Delete ──────────────────────────────────

    async def _fetch_relay_devices(self, relay_url: str, token: str) -> list[dict[str, Any]]:
        async def fetch(access_token: str) -> httpx.Response:
            try:
                async with self._relay_client() as client:
                    return await client.get(
                        f"{relay_url}/v1/devices",
                        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                    )
            except (httpx.HTTPError, OSError) as exc:
                raise ConnectError(502, "relay_unreachable", f"Could not list devices: {type(exc).__name__}") from exc

        resp = await fetch(token)
        if resp.status_code == 401:
            refreshed = await self._refresh_auth_if_possible(relay_url, rejected=token)
            if refreshed is not None and refreshed.get("access_token"):
                resp = await fetch(refreshed["access_token"])
        if resp.status_code >= 400:
            raise _relay_error(resp, "devices_list_failed", "Could not list your computers.")
        try:
            doc = resp.json()
        except ValueError:
            doc = None
        devices = doc.get("devices") if isinstance(doc, dict) else None
        if not isinstance(devices, list) or not all(
            isinstance(d, dict) and isinstance(d.get("device_id"), str) for d in devices
        ):
            raise ConnectError(502, "invalid_relay_response", "Invalid relay device list")
        return devices

    async def list_devices(self) -> dict[str, Any]:
        """online은 릴레이가 확인한 호스트, connected는 등록된 프록시를 뜻한다."""
        relay_url = self.store.get_settings()["relay_url"]
        _, _, self_device_id = self.store.get_or_create_device_key()
        relay_devices: list[dict[str, Any]] = []
        relay_error = None
        if self.store.load_auth(relay_url) is None:
            relay_error = "not_signed_in"
        else:
            try:
                _, token, _ = await self._require_access_token(relay_url)
                relay_devices = await self._fetch_relay_devices(relay_url, token)
            except ConnectError as exc:
                # 릴레이가 보낸 자유 형식 오류나 인증 정보를 상태로 되돌리지 않는다.
                if exc.code in ("not_signed_in", "relay_unreachable", "invalid_relay_response"):
                    relay_error = exc.code
                elif exc.status == 401:
                    relay_error = "relay_auth_failed"
                else:
                    relay_error = "devices_list_failed"

        # 네트워크 대기가 끝난 뒤 저장 정보와 로컬 프록시를 함께 읽는다.
        auth = self.store.load_auth(relay_url)
        owner_user_id = ((auth or {}).get("account") or {}).get("user_id") or ""
        saved_by_id = {d["device_id"]: d for d in self.store.list_saved_devices()}
        relay_by_id = {d["device_id"]: d for d in relay_devices if d.get("device_id")}
        result: list[dict[str, Any]] = []
        for dev_id in dict.fromkeys((*relay_by_id, *saved_by_id)):
            dev = relay_by_id.get(dev_id)
            saved = saved_by_id.get(dev_id, {})
            proxy = self._proxies.get(dev_id)
            online = dev.get("online") if dev is not None else None
            error = None
            if dev is None and saved.get("relay_url"):
                error = relay_error or "device_not_listed"
            elif dev is not None and not isinstance(online, bool):
                online, error = None, "invalid_relay_response"

            source = dev if dev is not None else saved
            env_id = source.get("engine_environment_id") or saved.get("engine_environment_id")
            relay_seen = dev.get("last_seen_at") if dev is not None else None
            result.append(
                {
                    "device_id": dev_id,
                    "name": str(source.get("name") or dev_id),
                    "platform": str(source.get("platform") or ""),
                    "is_self": dev_id == self_device_id,
                    "online": online is True,
                    "last_seen_at": relay_seen if dev is not None else saved["last_connected_at"],
                    "relay_last_seen_at": relay_seen,
                    "engine_environment_id": env_id,
                    "environment_id": env_id,
                    "direct_endpoints": list(source.get("direct_endpoints") or []),
                    "connected": proxy is not None,
                    "transport": proxy.transport if proxy is not None else None,
                    "local_proxy_origin": proxy.origin if proxy is not None else None,
                    "peer_linked": bool(saved.get("peer_linked")),
                    "auto_connect": dev is not None and self.store.can_auto_connect(dev_id, saved, owner_user_id),
                    **_device_connection_status(proxy, online, error),
                }
            )

        expired = self._sign_in_expired(auth)
        return {
            "devices": result,
            **({"relay_error_code": relay_error} if relay_error and relay_error != "not_signed_in" else {}),
            **({"sign_in_expired": True} if expired else {}),
        }

    async def ask_computer(self, device_id: str, question: connect_own.Question, body: bytes = b"") -> connect_own.Answer:
        """본인의 다른 컴퓨터의 앱에 부탁하고 그 답을 그대로 돌려준다(D883). 여기서 이미 이어 둔 컴퓨터에만 묻는다."""
        proxy = self._proxies.get(device_id)
        if proxy is None or proxy.direct_only:
            raise ConnectError(409, "not_connected", "Connect to that computer first")
        return await proxy.line.ask(question, body)

    async def _revoke_device_approvals(self, device_id: str) -> None:
        """지운 컴퓨터(client_device_id == device_id)의 승인과 미확정 임시 승인을 모두 거둔다(D924)."""
        _, _, self_device_id = await asyncio.to_thread(self.store.get_or_create_device_key)
        if not device_id or device_id == self_device_id:
            return
        await _store_write(self.store.expire_device_approvals, device_id)
        jkts = list(await asyncio.to_thread(self.store.client_jkts_for_device, device_id))
        for jkt, prov in list(self.host_runner._provisional.items()):
            if prov.client_device_id == device_id and jkt not in jkts:
                jkts.append(jkt)
        for client_jkt in jkts:
            try:
                await self.revoke_client(client_jkt)
            except ConnectError as exc:
                if exc.code != "client_not_found":
                    raise

    async def _handle_device_removed_notice(
        self,
        relay_url: str,
        owner_user_id: str,
        device_id: str,
        removed_at: int,
    ) -> None:
        """릴레이의 지운 컴퓨터 알림을 받아 한 번만 승인을 거두고, 끝난 뒤에만 처리 완료를 적는다(D924)."""
        if not owner_user_id or not device_id:
            return
        async with self._removal_notice_lock:
            auth = await asyncio.to_thread(self.store.load_auth, relay_url)
            current_owner = str(((auth or {}).get("account") or {}).get("user_id") or "")
            if not current_owner or current_owner != owner_user_id:
                return
            if await asyncio.to_thread(self.store.is_removal_handled, owner_user_id, device_id, removed_at):
                return
            await self._revoke_device_approvals(device_id)
            # Chat 엔진이 꺼져 pending_revocations 에 남은 것은 거둔 것으로 치고 완료를 적는다.
            await _store_write(self.store.mark_removal_handled, owner_user_id, device_id, removed_at)

    async def delete_device(self, device_id: str) -> dict[str, Any]:
        self._begin_device_teardown(device_id)
        try:
            # 프록시 종료나 릴레이 응답을 기다리는 사이에도 양쪽 모두 자동으로 이어지지 않는다.
            self.store.disconnect_device(device_id, both_directions=True)
            _, _, self_device_id = self.store.get_or_create_device_key()
            # 릴레이를 부르기 전에 이 컴퓨터에 남아 있는 상대의 승인을 모두 거둔다(D924).
            # 자기 자신을 지우는 경우(may_return)는 제외한다.
            if device_id != self_device_id:
                await self._revoke_device_approvals(device_id)
            proxy = self._proxies.pop(device_id, None)
            if proxy is not None:
                await proxy.stop()

            settings = self.store.get_settings()
            auth = self.store.load_auth(settings["relay_url"])
            owner_user_id = str(((auth or {}).get("account") or {}).get("user_id") or "")
            removed_at: int | None = None
            if auth is not None and not device_id.startswith("direct_"):
                try:
                    relay_url, token, _ = await self._require_access_token(settings["relay_url"])
                    async with self._relay_client() as client:
                        resp = await client.delete(
                            f"{relay_url}/v1/devices/{quote(device_id, safe='')}",
                            params=_MAY_RETURN if device_id == self_device_id else None,
                            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                        )
                    if not resp.is_success and resp.status_code != 404:
                        raise _relay_error(resp, "device_delete_failed", "Could not remove the computer.")
                    if resp.is_success and device_id != self_device_id:
                        try:
                            doc = resp.json()
                        except ValueError:
                            doc = None
                        if isinstance(doc, Mapping):
                            raw_at = doc.get("removed_at")
                            if type(raw_at) is int and 0 < raw_at <= (1 << 62):
                                removed_at = raw_at
                except ConnectError:
                    raise
                except (httpx.HTTPError, OSError) as exc:
                    raise ConnectError(502, "relay_unreachable", f"Could not reach relay: {type(exc).__name__}") from exc

            if removed_at is not None and owner_user_id:
                await _store_write(self.store.mark_removal_handled, owner_user_id, device_id, removed_at)
            self.store.delete_saved_device(device_id)
            trailing = self._proxies.pop(device_id, None)
            if trailing is not None:
                await trailing.stop()
            if device_id == self_device_id:
                self.store.update_settings({"host_enabled": False})
                await self.host_runner.stop()
            return {"ok": True, "device_id": device_id}
        finally:
            self._end_device_teardown(device_id)

    def _check_approval_wait(self, key: tuple[str, str], wait: _ApprovalWait) -> None:
        if self._approval_waits.get(key) is not wait:
            raise _wait_ended()
        if wait.epochs != self._connection_epochs(key[0]) or wait.expired():
            self._approval_waits.pop(key)
            raise _wait_ended()

    def _approval_wait_to_replace(self, manual_connect: bool) -> tuple[str, str] | None:
        for key, wait in list(self._approval_waits.items()):
            if wait.epochs != self._connection_epochs(key[0]) or wait.expired():
                del self._approval_waits[key]
        if len(self._approval_waits) < _MAX_APPROVAL_WAITS:
            return None
        key, oldest = min(self._approval_waits.items(), key=lambda item: (item[1].manual_connect, item[1].since))
        if oldest.manual_connect and not manual_connect:
            raise _refresh_needed()
        return key

    async def connect_or_wait(
        self, device_id: str, *, requested_role: str = "client", manual_connect: bool = False, wait_id: str | None = None,
        session_key: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """처음 누른 연결과 그 답을 기다리는 조회를 가른다. 조회는 살아 있는 같은 기기와 역할의 시도만 잇는다."""
        key = device_id, requested_role
        epochs = self._connection_epochs(device_id)
        now = time.monotonic()
        if wait_id is not None:
            wait = self._approval_waits.get(key)
            if (wait is None or wait.answer.get("wait_id") != wait_id or manual_connect
                    or session_key is None or wait.session_key != session_key):
                raise _wait_ended()
            self._check_approval_wait(key, wait)
        elif requested_role == "resume":
            return await self.connect_device(device_id, approved_only=True)
        elif requested_role == "pair":
            return await self.connect_device(device_id, pair_existing=True)
        elif manual_connect:
            self._approval_waits.pop(key, None)
            wait = None
        else:
            # 만료분을 치우고 자리만 확인한다. 호스트의 카드는 두 역할이 한 장을 쓴다.
            self._approval_wait_to_replace(manual_connect)
            if any(device == device_id and pending.manual_connect
                   for (device, _), pending in self._approval_waits.items()):
                raise _refresh_needed()
            wait = self._approval_waits.get(key)

        if wait is not None:
            if wait.asking or now - wait.asked_at < min(_APPROVAL_ASK_S, (now - wait.since) / 4):
                return 202, dict(wait.answer)
            wait.asked_at = now
            wait.asking = True
        try:
            status, answer = await self.connect_device(
                device_id, requested_role=requested_role, manual_connect=manual_connect, _wait=wait,
            )
        except ConnectError as exc:
            if wait is not None:
                self._check_approval_wait(key, wait)
                if _nobody_said_no(exc):
                    return 202, dict(wait.answer)
                self._approval_waits.pop(key)
            raise
        finally:
            if wait is not None:
                wait.asking = False

        if epochs != self._connection_epochs(device_id):
            raise _wait_ended()
        current = self._approval_waits.get(key)
        if manual_connect and current is not None and not current.manual_connect:
            # 답을 기다리는 사이에 표시 없는 요청이 먼저 대기를 적어도 사람이 누른 것이 이긴다.
            del self._approval_waits[key]
            current = None
        if current is not wait:
            raise _wait_ended()
        if status == 202:
            if wait is None:
                replace = self._approval_wait_to_replace(manual_connect)
                if replace is not None:
                    del self._approval_waits[replace]
                wait = _ApprovalWait({}, epochs, now, now, manual_connect, session_key)
                self._approval_waits[key] = wait
            elif wait.answer["approval_id"] != answer["approval_id"]:
                self._approval_waits.pop(key)
                raise _wait_ended()
            if wait.manual_connect:
                answer = {**answer, "wait_id": wait.answer.get("wait_id") or secrets.token_urlsafe(18)}
            wait.answer = answer
            self._check_approval_wait(key, wait)
            return 202, dict(wait.answer)
        self._approval_waits.pop(key, None)
        return status, answer

    async def connect_device(
        self,
        device_id: str,
        *,
        requested_role: str = "client",
        pairing_code: str | None = None,
        approved_only: bool = False,
        pair_existing: bool = False,
        manual_connect: bool = False,
        _wait: _ApprovalWait | None = None,
        _stop_epoch: int | None = None,
        _disconnect_epoch: int | None = None,
        _logout_epoch: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        if requested_role not in ("client", "peer"):
            raise ConnectError(400, "invalid_role", "requested_role must be 'client' or 'peer'")
        pair_proxy = self._proxies.get(device_id) if pair_existing else None
        if pair_existing and (pair_proxy is None or pair_proxy.direct_only):
            raise ConnectError(409, "device_disconnected", "Connect to that computer first")
        automatic = approved_only or pair_existing
        # 조회는 처음 누른 시도의 주소만 저장할 수 있다. 서명에 새 클릭을 표시하지 않는다.
        clicked = _wait.manual_connect if _wait is not None else manual_connect is True
        manual = not automatic and (clicked or pairing_code is not None)
        if not automatic and not manual:
            # 옛 창은 사람의 클릭과 자동 요청을 구분하지 못한다.
            saved = self.store.get_saved_device(device_id)
            if self.store.was_disconnected(device_id) or (saved and not saved["auto_connect"]):
                raise _refresh_needed()
        if automatic and (requested_role != "client" or pairing_code is not None):
            raise ConnectError(409, "device_disconnected", "Connect to that computer first")
        if pairing_code is not None and requested_role != "client":
            raise ConnectError(400, "invalid_role", "Pairing codes only connect a client device")
        stop_epoch = self._stop_epoch if _stop_epoch is None else _stop_epoch
        disconnect_epoch = (
            self._device_disconnect_epoch.get(device_id, 0) if _disconnect_epoch is None else _disconnect_epoch
        )
        logout_epoch = self._logout_epoch if _logout_epoch is None else _logout_epoch
        self._ensure_connect_not_cancelled(
            device_id,
            stop_epoch,
            disconnect_epoch,
            logout_epoch=logout_epoch,
        )
        _, _, self_device_id = self.store.get_or_create_device_key()
        if device_id == self_device_id:
            raise ConnectError(400, "cannot_connect_self", "Cannot connect to this computer as a remote device")

        settings = self.store.get_settings()
        try:
            relay_url, token, auth_record = await self._require_access_token(settings["relay_url"])
        except ConnectError as exc:
            setattr(exc, "_account_wide", True)
            raise
        self._ensure_connect_not_cancelled(
            device_id,
            stop_epoch,
            disconnect_epoch,
            logout_epoch=logout_epoch,
        )
        if automatic and not self.store.can_auto_connect(
            device_id, self.store.get_saved_device(device_id), (auth_record.get("account") or {}).get("user_id") or "",
        ):
            raise ConnectError(409, "device_disconnected", "Connect to that computer first")
        try:
            devices = await self._fetch_relay_devices(relay_url, token)
        except ConnectError as exc:
            setattr(exc, "_account_wide", True)
            raise
        self._ensure_connect_not_cancelled(
            device_id,
            stop_epoch,
            disconnect_epoch,
            logout_epoch=logout_epoch,
        )
        latest_auth = self.store.load_auth(relay_url)
        if latest_auth and latest_auth.get("access_token"):
            token = str(latest_auth["access_token"])
            auth_record = latest_auth
        owner_user_id = str((auth_record.get("account") or {}).get("user_id") or "")
        target = next((d for d in devices if d.get("device_id") == device_id), None)
        if target is None:
            raise ConnectError(404, "device_not_found", "Remote device not found on your account")

        host_pub_ed25519 = str(target.get("public_key_ed25519") or "")
        if not host_pub_ed25519:
            raise ConnectError(502, "missing_host_key", "Relay device record is missing host public key")
        try:
            pub_raw = cp.ed25519_public_key_bytes(cp.ed25519_public_key_from_b64(host_pub_ed25519))
        except cp.ProtocolError as exc:
            raise ConnectError(502, "invalid_host_key", str(exc)) from exc
        if not cp.verify_device_id(device_id, pub_raw):
            raise ConnectError(502, "host_key_mismatch", "Host public key does not match device_id")

        # Verify Host's Ed25519 registration signature over direct_endpoints and
        # engine_signing_public_key so a compromised Relay cannot inject hostile Direct endpoints.
        verified_reg = cp.verify_device_registration_record(
            host_pub_ed25519,
            target.get("registration_payload_json"),
            target.get("registration_signature"),
            expected_device_id=device_id,
            expected_owner_user_id=owner_user_id or None,
        )
        if verified_reg is not None:
            direct_endpoints = [
                str(ep) for ep in (verified_reg.get("direct_endpoints") or []) if isinstance(ep, str)
            ]
            raw_eng_sig = verified_reg.get("engine_signing_public_key")
            engine_signing_public_key = str(raw_eng_sig).strip() if isinstance(raw_eng_sig, str) and raw_eng_sig.strip() else None
        else:
            direct_endpoints = []
            engine_signing_public_key = None

        dpop_priv, _, client_jkt = self.store.get_or_create_dpop_key()
        eph_priv, eph_pub = cp.generate_x25519_keypair()
        client_enc_pub_b64 = cp.x25519_public_key_to_b64(eph_pub)
        sign_approved_only = automatic
        if automatic:
            proxy = self._proxies.get(device_id)
            if pair_existing and proxy is not pair_proxy:
                raise ConnectError(409, "device_disconnected", "Device was disconnected while connecting")
            if proxy is not None:
                try:
                    await proxy.line.check_resume()
                except ConnectError as exc:
                    # 옛 호스트와 이미 이어진 프록시만 일반 서명으로 짝짓는다. 여기서는 여전히 자동 요청이다.
                    if not pair_existing or exc.code != connect_own.UPDATE:
                        raise
                    sign_approved_only = False
            else:
                async def current_token() -> str:
                    return token

                probe = _ClientRelayTunnel(relay_url=relay_url, host_device_id=device_id,
                                           host_public_key_ed25519=host_pub_ed25519, store=self.store,
                                           get_access_token=current_token)
                try:
                    await connect_own.Line(lambda: probe).check_resume()
                finally:
                    await probe.close()
            self._ensure_connect_not_cancelled(device_id, stop_epoch, disconnect_epoch, logout_epoch=logout_epoch)
            if pair_existing and (self._proxies.get(device_id) is not pair_proxy or not self.store.can_auto_connect(
                device_id, self.store.get_saved_device(device_id), owner_user_id,
            )):
                raise ConnectError(409, "device_disconnected", "Device was disconnected while connecting")
        if _wait is not None:
            self._check_approval_wait((device_id, requested_role), _wait)
        proof_jti = secrets.token_urlsafe(24)
        pairing_tags: connect_pairing.PairingTags | None = None
        if pairing_code is not None:
            # Codes do not wait in line, so a burst or a caller that hangs up leaves nothing to work out later.
            if self._code_worker.busy:
                raise ConnectError(429, "pairing_busy", "Another code is being checked. Try again in a moment.")
            pairing_tags = await self._code_worker.work_out(
                pairing_code,
                host_device_id=device_id,
                client_jkt=client_jkt,
                client_enc_pub=client_enc_pub_b64,
                requested_role=requested_role,
                jti=proof_jti,
            )
            self._ensure_connect_not_cancelled(
                device_id,
                stop_epoch,
                disconnect_epoch,
                logout_epoch=logout_epoch,
            )
        mint_url = f"{relay_url}/v1/devices/{quote(device_id, safe='')}/mint"
        dpop_proof = cp.create_dpop_proof(dpop_priv, "POST", mint_url, access_token=token)
        client_mint_proof = cp.sign_client_mint_proof(
            dpop_priv,
            host_device_id=device_id,
            client_enc_pub=client_enc_pub_b64,
            requested_role=requested_role,
            client_label=settings["device_name"],
            pairing_proof=pairing_tags.client if pairing_tags is not None else "",
            approved_only=sign_approved_only,
            manual_connect=manual and _wait is None and requested_role == "client" and pairing_code is None,
            approval_id=_wait.answer["approval_id"] if _wait is not None else "",
            jti=proof_jti,
        )

        try:
            async with self._relay_client(timeout=cp.MINT_TIMEOUT_S + 5.0) as client:
                resp = await client.post(
                    mint_url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "DPoP": dpop_proof,
                        "Accept": "application/json",
                    },
                    json={
                        "client_device_id": self_device_id,
                        "client_label": settings["device_name"],
                        "client_enc_pub": client_enc_pub_b64,
                        "client_mint_proof": client_mint_proof,
                        "requested_role": requested_role,
                    },
                )
        except (httpx.HTTPError, OSError) as exc:
            raise ConnectError(502, "relay_unreachable", f"Could not reach relay: {type(exc).__name__}") from exc

        try:
            doc = resp.json()
        except ValueError:
            doc = {}

        if _wait is not None:
            self._check_approval_wait((device_id, requested_role), _wait)
        if pair_existing:
            self._ensure_connect_not_cancelled(device_id, stop_epoch, disconnect_epoch, logout_epoch=logout_epoch)

        # A Host that asks for approval instead of checking the code is an older version that cannot have shown one.
        if pairing_tags is not None and isinstance(doc, dict) and doc.get("status") in ("approval_required", "approval_denied"):
            raise ConnectError(403, "pairing_code_rejected", "That code is wrong, expired or already used. Get a new one on the other computer.")

        if resp.status_code == 202 and isinstance(doc, dict) and doc.get("status") == "approval_required":
            if not doc.get("approval_id"):
                raise _wait_ended()
            # Independently compute verification code and verify Relay did not tamper with it.
            expected_code = cp.compute_verification_code(device_id, client_jkt)
            reported_code = str(doc.get("verification_code") or "")
            if reported_code and reported_code != expected_code:
                raise ConnectError(502, "verification_code_mismatch", "Host verification code did not match expected identity")
            return 202, {
                "status": "approval_required",
                "device_id": device_id,
                "connection_state": "awaiting_approval",
                "reason_code": "approval_pending",
                "approval_id": str(doc.get("approval_id") or ""),
                "verification_code": expected_code,
                "expires_at": doc.get("expires_at"),
            }

        if resp.status_code == 403 and isinstance(doc, dict) and doc.get("status") == "approval_denied":
            raise ConnectError(403, "approval_denied", "Connection request was denied on the remote computer")
        if resp.status_code >= 400:
            raise _relay_error(resp, "mint_failed", "Could not connect to the other computer.")

        if not isinstance(doc, dict) or doc.get("status") != "minted":
            raise ConnectError(502, "invalid_mint_response", "Unexpected mint response from relay")

        # Verify Host's Ed25519 signature over the encrypted mint response BEFORE decrypting.
        if not cp.verify_host_mint_response(
            host_pub_ed25519,
            str(doc.get("host_signature") or ""),
            host_device_id=device_id,
            client_jkt=client_jkt,
            aad_jti=str(doc.get("aad_jti") or ""),
            host_ephemeral_pub=str(doc.get("host_ephemeral_pub") or ""),
            nonce=str(doc.get("nonce") or ""),
            ciphertext=str(doc.get("ciphertext") or ""),
        ):
            raise ConnectError(502, "invalid_host_mint_signature", "Host signature on mint response failed verification")

        try:
            decrypted = cp.decrypt_mint_credential(
                doc,
                eph_priv,
                host_device_id=device_id,
                client_jkt=client_jkt,
                aad_jti=str(doc.get("aad_jti") or ""),
            )
        except cp.ProtocolError as exc:
            raise ConnectError(502, "mint_decryption_failed", f"Could not decrypt pairing credential: {exc.code}") from exc
        except ValueError as exc:
            raise ConnectError(502, "mint_decryption_failed", "Could not decrypt pairing credential: invalid_envelope") from exc

        # Only a Host that shows the same code can answer with this tag, so a Relay cannot put another computer in its place.
        if pairing_tags is not None and not hmac.compare_digest(
            str(decrypted.get("pairing_proof") or "").encode("utf-8"), pairing_tags.host.encode("ascii")
        ):
            raise ConnectError(502, "pairing_host_not_verified", "The other computer could not prove that it shows this code")

        credential = str(decrypted.get("credential") or "")
        environment_id = str(decrypted.get("environment_id") or target.get("engine_environment_id") or "")
        host_label = str(decrypted.get("host_label") or target.get("name") or device_id)
        expires_at = decrypted.get("expires_at") or None
        if not credential or not environment_id:
            inc_err = ConnectError(502, "incomplete_credential", "Decrypted credential payload missing required fields")
            if pairing_tags is not None:
                setattr(inc_err, "_verified_code_host", True)
            raise inc_err

        async with self._device_start_lock(device_id):
            self._ensure_connect_not_cancelled(
                device_id,
                stop_epoch,
                disconnect_epoch,
                logout_epoch=logout_epoch,
            )
            saved = self.store.get_saved_device(device_id)
            preferred_port = saved["local_proxy_port"] if saved else None

            proxy = self._proxies.get(device_id)
            if pair_existing:
                # Chat 은 지금 프록시의 자격만 받는다. 주소를 만들거나 바꾸지 않는다.
                if proxy is not pair_proxy or not self.store.can_auto_connect(device_id, saved, owner_user_id):
                    raise ConnectError(409, "device_disconnected", "Device was disconnected while connecting")
            elif proxy is None:
                async def _token_cb() -> str:
                    _, tok, _ = await self._require_access_token(relay_url)
                    return tok

                proxy = LocalDeviceProxy(
                    device_id=device_id,
                    name=host_label,
                    expected_environment_id=environment_id,
                    store=self.store,
                    host_public_key_ed25519=host_pub_ed25519,
                    engine_signing_public_key=engine_signing_public_key,
                    relay_url=relay_url,
                    direct_endpoints=direct_endpoints,
                    prefer_direct=bool(settings["prefer_direct"]),
                    direct_only=False,
                    preferred_port=preferred_port,
                    allowed_origins_provider=self._proxy_allowed_origins,
                    get_access_token=_token_cb,
                    direct_probe_timeout_s=self._direct_probe_timeout_s,
                    direct_probe_validator=self._direct_probe_validator,
                    direct_ssl_context=self._direct_ssl_context,
                )
                registered = False
                displaced: LocalDeviceProxy | None = None
                try:
                    try:
                        await proxy.start()
                    except (RuntimeError, OSError) as exc:
                        start_err = ConnectError(
                            502,
                            "proxy_start_failed",
                            "Could not start the local proxy for the other computer.",
                        )
                        if pairing_code is not None:
                            setattr(start_err, "_verified_code_host", True)
                        raise start_err from exc
                    try:
                        await proxy.select_transport(force_direct_probe=True)
                    except ConnectError as exc:
                        if pairing_code is not None:
                            if exc.code == "client_not_approved":
                                raise ConnectError(
                                    403,
                                    "pairing_code_rejected",
                                    "This pairing code is wrong, expired, or already used.",
                                ) from exc
                            setattr(exc, "_verified_code_host", True)
                        raise
                    except (
                        cp.ProtocolError,
                        ValueError,
                        asyncio.TimeoutError,
                        websockets.exceptions.WebSocketException,
                        OSError,
                    ) as exc:
                        if pairing_code is not None:
                            tun_err = ConnectError(
                                502,
                                "relay_tunnel_failed",
                                "Could not open the encrypted tunnel to the other computer.",
                            )
                            setattr(tun_err, "_verified_code_host", True)
                            raise tun_err from exc
                        raise
                    self._ensure_connect_not_cancelled(
                        device_id,
                        stop_epoch,
                        disconnect_epoch,
                        logout_epoch=logout_epoch,
                    )
                    if _wait is not None:
                        self._check_approval_wait((device_id, requested_role), _wait)
                    self.store.upsert_saved_device(
                        device_id=device_id,
                        name=host_label,
                        public_key_ed25519=host_pub_ed25519,
                        engine_signing_public_key=engine_signing_public_key,
                        engine_environment_id=environment_id,
                        relay_url=relay_url,
                        direct_endpoints=direct_endpoints,
                        local_proxy_port=proxy.port,
                        auto_connect=True if manual and requested_role == "client" else None,
                        owner_user_id=owner_user_id if manual or automatic else "",
                        manual_connect=manual and requested_role == "client",
                        manual_delegation=manual and requested_role == "peer",
                    )
                    displaced = self._proxies.get(device_id)
                    self._proxies[device_id] = proxy
                    self._bump_device_generation(device_id)
                    registered = True
                finally:
                    if not registered:
                        await proxy.stop()
                if displaced is not None and displaced is not proxy:
                    await displaced.stop()
            else:
                proxy.update_endpoints(
                    direct_endpoints=direct_endpoints,
                    prefer_direct=bool(settings["prefer_direct"]),
                    name=host_label,
                    engine_signing_public_key=engine_signing_public_key,
                )
                try:
                    await proxy.select_transport(force_direct_probe=False)
                except ConnectError as exc:
                    if pairing_code is not None:
                        if exc.code == "client_not_approved":
                            raise ConnectError(
                                403,
                                "pairing_code_rejected",
                                "This pairing code is wrong, expired, or already used.",
                            ) from exc
                        setattr(exc, "_verified_code_host", True)
                    raise
                except (
                    cp.ProtocolError,
                    ValueError,
                    asyncio.TimeoutError,
                    websockets.exceptions.WebSocketException,
                    OSError,
                ) as exc:
                    if pairing_code is not None:
                        tun_err = ConnectError(
                            502,
                            "relay_tunnel_failed",
                            "Could not open the encrypted tunnel to the other computer.",
                        )
                        setattr(tun_err, "_verified_code_host", True)
                        raise tun_err from exc
                    raise
                self._ensure_connect_not_cancelled(
                    device_id,
                    stop_epoch,
                    disconnect_epoch,
                    logout_epoch=logout_epoch,
                )
                if self._proxies.get(device_id) is not proxy:
                    raise ConnectError(409, "device_disconnected", "Device was disconnected while connecting")
                if _wait is not None:
                    self._check_approval_wait((device_id, requested_role), _wait)
                self._bump_device_generation(device_id)
                self.store.upsert_saved_device(
                    device_id=device_id,
                    name=host_label,
                    public_key_ed25519=host_pub_ed25519,
                    engine_signing_public_key=engine_signing_public_key,
                    engine_environment_id=environment_id,
                    relay_url=relay_url,
                    direct_endpoints=direct_endpoints,
                    local_proxy_port=proxy.port,
                    auto_connect=True if manual and requested_role == "client" else None,
                    owner_user_id=owner_user_id if manual or automatic else "",
                    manual_connect=manual and requested_role == "client",
                    manual_delegation=manual and requested_role == "peer",
                )

        return 200, {
            "status": "connected",
            "device_id": device_id,
            "name": host_label,
            "environment_id": environment_id,
            "proxy_origin": proxy.origin,
            "credential": credential,
            "expires_at": expires_at,
            "transport": proxy.transport,
        }

    async def disconnect_device(self, device_id: str) -> dict[str, Any]:
        self._begin_device_teardown(device_id)
        try:
            proxy = self._proxies.pop(device_id, None)
            self.store.disconnect_device(device_id)
            saved = self.store.get_saved_device(device_id)
            env_id = None
            if proxy is not None:
                env_id = proxy.expected_environment_id
                await proxy.stop()
            elif saved is not None:
                env_id = saved["engine_environment_id"]
            return {"ok": True, "device_id": device_id, "environment_id": env_id}
        finally:
            self._end_device_teardown(device_id)

    # ── Approvals & Authorized Clients ────────────────────────────────────────

    def list_approvals(self) -> dict[str, Any]:
        return {"approvals": self.store.list_pending_approvals()}

    def approve_request(self, approval_id: str) -> dict[str, Any]:
        auth = self.store.load_auth(self.store.get_settings()["relay_url"]) or {}
        approved = self.store.approve_pending(
            approval_id, owner_user_id=(auth.get("account") or {}).get("user_id") or "", unchanged=self._connection_guard(),
        )
        if approved is None:
            raise ConnectError(404, "approval_not_found", "Approval request not found or already expired")
        self.host_runner.mark_human_approved(approved["client_jkt"])
        return {"ok": True, "approval": approved}

    def deny_request(self, approval_id: str) -> dict[str, Any]:
        denied = self.store.deny_pending(approval_id)
        if denied is None:
            raise ConnectError(404, "approval_not_found", "Approval request not found or no longer pending")
        return {"ok": True, "approval": denied}

    def list_clients(self) -> dict[str, Any]:
        clients = self.store.list_approved_clients()
        return {
            "clients": [
                {
                    "client_jkt": c["client_jkt"],
                    "client_device_id": c["client_device_id"],
                    "client_label": c["client_label"],
                    "approved_at": c["approved_at"],
                    "last_used_at": c["last_used_at"],
                }
                for c in clients
            ],
            # Revoked here, but Engine has not confirmed yet
            "revoking": [r["client_jkt"] for r in self.store.list_pending_revocations()],
        }

    async def revoke_client(self, client_jkt: str) -> dict[str, Any]:
        aborted_provisional = self.host_runner.abort_provisional_for_revoke(client_jkt)
        # Serialize per-device revocation against concurrent mint requests for the same client_jkt.
        async with self.host_runner.client_lifecycle_lock(client_jkt):
            self.host_runner.pairing.removed(client_jkt)
            # Atomically delete approved_clients AND persist pending_revocations in ONE SQLite
            # transaction. Keep the lifecycle lock until the offloaded transaction settles.
            try:
                deleted = await _store_write(self.store.revoke_client_atomic, client_jkt)
            except asyncio.CancelledError:
                self._ensure_revocation_flusher_running()
                raise
            closed_sessions = await self.host_runner.revoke_client_sessions(client_jkt)
            existing_pending = await asyncio.to_thread(self.store.get_pending_revocation, client_jkt)
            has_in_flight = self.host_runner.has_in_flight_mints(client_jkt)
            if (
                deleted is None
                and closed_sessions == 0
                and existing_pending is None
                and not has_in_flight
                and not aborted_provisional
            ):
                raise ConnectError(404, "client_not_found", "Authorized remote client not found")

            engine_client_id: str | None = None
            if deleted is not None and deleted.get("engine_client_id"):
                engine_client_id = str(deleted["engine_client_id"])
            elif existing_pending is not None and existing_pending.get("engine_client_id"):
                engine_client_id = str(existing_pending["engine_client_id"])

            if deleted is None and existing_pending is None:
                await _store_write(self.store.enqueue_pending_revocation, client_jkt, engine_client_id=engine_client_id)

            # Wait for any cancelled/detached in-flight Engine mint thread(s) for this client_jkt
            # to settle BEFORE calling Engine revoke so a late-finishing mint can NEVER outlive revoke.
            mints_settled, late_cids = await self.host_runner.wait_in_flight_mints(
                client_jkt,
                timeout=cp.MINT_TIMEOUT_S,
            )
            cids_to_revoke: list[str | None] = []
            if engine_client_id:
                cids_to_revoke.append(engine_client_id)
            for lcid in late_cids:
                if lcid and lcid not in cids_to_revoke:
                    cids_to_revoke.append(lcid)
            revokes_settled = await self.host_runner.wait_in_flight_revokes(
                client_jkt,
                *cids_to_revoke,
                timeout=cp.MINT_TIMEOUT_S,
            )
            if not cids_to_revoke:
                cids_to_revoke.append(None)

            engine_revoked = True
            for target_cid in cids_to_revoke:
                try:
                    ok = await self.engine.revoke_engine_client(
                        client_jkt,
                        client_id=target_cid,
                    )
                except ConnectError:
                    ok = False
                if not ok:
                    engine_revoked = False

            fully_revoked = (
                engine_revoked
                and mints_settled
                and revokes_settled
                and not self.host_runner.has_in_flight_mints(client_jkt)
                and not self.host_runner.has_in_flight_revokes(client_jkt, *cids_to_revoke)
            )
            if fully_revoked:
                await _store_write(self.store.remove_pending_revocation, client_jkt)
                self.host_runner.clear_device_revocation_retry(client_jkt)
            else:
                await _store_write(self.store.record_pending_revocation_attempt, client_jkt)
                if not engine_revoked:
                    self.host_runner.defer_device_revocation_retry(client_jkt)
                self._schedule_revocation_retry()
            return {
                "ok": True,
                "client_jkt": client_jkt,
                "closed_sessions": closed_sessions,
                "engine_revoked": fully_revoked,
                "pending_engine_revoke": not fully_revoked,
            }

    # ── One-time Pairing Codes (Relay) ────────────────────────────────────────

    def _host_relay_reachable(self) -> bool:
        relay_online, _ = self.host_runner.relay_presence()
        return relay_online is True

    async def create_pairing_code(self) -> dict[str, Any]:
        """Show a new one-time code for this computer. It replaces any code already shown."""
        stop_epoch = self._stop_epoch
        logout_epoch = self._logout_epoch
        if self._stopping_count > 0:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0:
            raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
        self._pairing_create_gen += 1
        gen = self._pairing_create_gen
        async with self._pairing_create_lock:
            if gen != self._pairing_create_gen:
                raise ConnectError(409, "pairing_code_superseded", "A newer pairing code was requested")
            if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
                raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
            if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
                raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
            await self._require_access_token()
            if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
                raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
            if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
                raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
            if not self.store.get_settings()["host_enabled"]:
                raise ConnectError(409, "host_disabled", "Turn on connections to this computer first")
            await self.engine.ensure_code_pairing_supported(strict=False)
            if gen != self._pairing_create_gen:
                raise ConnectError(409, "pairing_code_superseded", "A newer pairing code was requested")
            if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
                raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
            if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
                raise ConnectError(401, "not_signed_in", "Sign in to Nabla Connect first")
            if not self.store.get_settings()["host_enabled"]:
                raise ConnectError(409, "host_disabled", "Turn on connections to this computer first")
            _, _, device_id = self.store.get_or_create_device_key()
            self.host_runner.retry_now()
            return {**self.host_runner.pairing.open(device_id), "reachable": self._host_relay_reachable()}

    def get_pairing_code(self, offer_id: str) -> dict[str, Any]:
        offer = self.host_runner.pairing.status(offer_id)
        if offer is None:
            raise ConnectError(404, "pairing_code_gone", "This code is no longer active")
        return {**offer, "reachable": self._host_relay_reachable()}

    def cancel_pairing_code(self, offer_id: str) -> dict[str, Any]:
        self.host_runner.pairing.close(offer_id)
        return {"ok": True}

    async def redeem_pairing_code(self, text: str) -> dict[str, Any]:
        """Connect to the computer whose one-time code or link was entered on this device."""
        stop_epoch = self._stop_epoch
        logout_epoch = self._logout_epoch
        disconnect_epochs = dict(self._device_disconnect_epoch)
        if self._stopping_count > 0:
            raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
        if self._logging_out_count > 0:
            raise ConnectError(401, "not_signed_in", "Signed out while connecting")
        entered = connect_pairing.parse_pairing_input(text)
        if entered is None:
            raise ConnectError(400, "invalid_pairing_code", "Enter the 8-character code or paste the link from the other computer")
        _, _, self_device_id = self.store.get_or_create_device_key()
        if entered.device_id == self_device_id or self.host_runner.pairing.shows(entered.code):
            raise ConnectError(400, "cannot_connect_self", "This code is for connecting to this computer. Enter it on the other device.")

        if entered.device_id is not None:
            candidates = [entered.device_id]
        else:
            relay_url, token, _ = await self._require_access_token()
            if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
                raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
            if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
                raise ConnectError(401, "not_signed_in", "Signed out while connecting")
            online = [str(d.get("device_id") or "") for d in await self._fetch_relay_devices(relay_url, token) if d.get("online")]
            if self._stopping_count > 0 or self._stop_epoch != stop_epoch:
                raise ConnectError(503, "connect_shutting_down", "Connect manager is shutting down")
            if self._logging_out_count > 0 or self._logout_epoch != logout_epoch:
                raise ConnectError(401, "not_signed_in", "Signed out while connecting")
            candidates = [d for d in online if d != self_device_id and connect_pairing.locator(d) == entered.code[0]]

        # Small explicit allowlist of caller-, manager-, or account-wide abort outcomes that cannot
        # succeed on any host. For typed 8-char codes (entered.device_id is None), every per-host
        # failure (mint, key, proof, timeout, invalid response, per-host rate limit, offline, transport)
        # moves on to the next locator candidate, while explicit links keep returning their error.
        _locator_abort_codes = frozenset({
            "connect_shutting_down",
            "not_signed_in",
            "pairing_busy",
            "invalid_role",
            "cannot_connect_self",
            "email_not_allowed",
            "entitlement_required",
            "invalid_shared_secret",
            "oauth_not_enabled",
            "shared_secret_disabled",
        })
        rejected: ConnectError | None = None
        cancelled: ConnectError | None = None
        for device_id in candidates:
            try:
                _, connected = await self.connect_device(
                    device_id,
                    pairing_code=entered.code,
                    _stop_epoch=stop_epoch,
                    _disconnect_epoch=disconnect_epochs.get(device_id, 0),
                    _logout_epoch=logout_epoch,
                )
                return connected
            except ConnectError as exc:
                if entered.device_id is None and (
                    exc.code in _locator_abort_codes or getattr(exc, "_account_wide", False)
                ):
                    raise
                if exc.code == "device_not_found":
                    if entered.device_id is not None:
                        break
                    continue
                if exc.code == "device_disconnected":
                    cancelled = exc
                    continue
                if entered.device_id is not None:
                    if exc.code in ("pairing_code_rejected", "host_offline"):
                        if exc.code == "pairing_code_rejected" or rejected is None:
                            rejected = exc
                        continue
                    raise
                if (
                    getattr(exc, "_verified_code_host", False)
                    or (
                        not getattr(rejected, "_verified_code_host", False)
                        and (exc.code == "pairing_code_rejected" or rejected is None)
                    )
                ):
                    rejected = exc
                continue
            except (cp.ProtocolError, ValueError, TypeError, RuntimeError, OSError) as exc:
                per_host_err = ConnectError(502, "mint_failed", "Could not connect to the other computer.")
                if entered.device_id is not None:
                    raise per_host_err from exc
                if not getattr(rejected, "_verified_code_host", False) and rejected is None:
                    rejected = per_host_err
                continue
        raise cancelled or rejected or ConnectError(
            404,
            "pairing_code_not_found",
            "No computer on your account has this code. Check the code, and that both computers use the same account.",
        )

    # ── Direct Engine Pairing Link (LAN / Tailscale) ──────────────────────────

    async def create_pairing_link(
        self,
        *,
        label: str | None = None,
        ttl_seconds: int = cp.CREDENTIAL_TTL_S,
    ) -> dict[str, Any]:
        """Mint a one-time Engine pairing credential + LAN/Tailscale pairing URLs for direct pairing."""
        settings = self.store.get_settings()
        if settings["direct_mode"] != "private":
            raise ConnectError(
                409,
                "direct_mode_disabled",
                "Enable Direct LAN / Tailscale before creating a pairing link",
            )
        if label is not None:
            if not isinstance(label, str):
                raise ConnectError(400, "invalid_label", "label must be a string")
            effective_label = label.strip()
            if not effective_label or len(effective_label) > 120 or "\n" in effective_label or "\r" in effective_label:
                raise ConnectError(400, "invalid_label", "label must be 1..120 single-line characters")
        else:
            effective_label = settings["device_name"]

        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or not (30 <= ttl_seconds <= 300):
            raise ConnectError(400, "invalid_ttl", "ttl_seconds must be an integer between 30 and 300")

        info = await self.engine.verify_connect_capability()
        lan_endpoints, diag = await self.engine.list_lan_endpoints_with_diagnostics(
            direct_mode="private",
            connect_info=info,
            engine_connect_supported=True,
        )
        if not lan_endpoints:
            effective_diag = diag or _build_direct_pairing_diagnostic("https_not_configured")
            raise ConnectError(
                400,
                "no_encrypted_pairing_endpoint",
                _format_direct_pairing_diagnostic_message(effective_diag),
                extra={"diagnostic": effective_diag},
            )
        issued = await self.engine.create_pairing_credential(
            label=effective_label,
            role="client",
            ttl_seconds=ttl_seconds,
        )
        environment_id = str(issued.get("environmentId") or issued.get("environment_id") or "")
        credential = str(issued.get("credential") or "")
        expires_at = issued.get("expiresAt") or issued.get("expires_at") or int(time.time()) + ttl_seconds
        if not environment_id or not credential:
            raise ConnectError(502, "engine_bad_answer", "Engine did not return a pairing credential")

        encoded_token = quote(credential, safe="")
        endpoints = [
            {
                "url": ep["url"],
                "kind": ep["kind"],
                "pairing_url": f"{ep['url'].rstrip('/')}/pair#token={encoded_token}",
            }
            for ep in lan_endpoints
        ]
        return {
            "credential": credential,
            "environment_id": environment_id,
            "label": effective_label,
            "expires_at": expires_at,
            "endpoints": endpoints,
        }

    # ── Standalone Offline Direct Pairing ─────────────────────────────────────

    async def create_direct_pairing(self, *, include_loopback: bool = False) -> dict[str, Any]:
        settings = self.store.get_settings()
        if settings["direct_mode"] != "private":
            raise ConnectError(
                409,
                "direct_mode_disabled",
                "Enable Direct LAN / Tailscale before creating an offline pairing code",
            )
        info = await self.engine.verify_connect_capability()
        raw_candidates, _, _ = await self.engine._collect_raw_direct_endpoint_candidates(
            include_loopback=include_loopback,
            connect_info=info,
        )
        cleartext_seen: set[str] = set()
        for ep in raw_candidates:
            ok_c, norm_c = cp.validate_direct_endpoint_url(ep, allow_loopback=include_loopback)
            if not ok_c and norm_c == "direct_tls_required":
                cleartext_seen.add(ep.strip())
        raw_endpoints = await self.engine.discover_direct_endpoints(
            direct_mode="private",
            include_loopback=include_loopback,
            connect_info=info,
        )
        endpoints: list[str] = []
        for ep in raw_endpoints:
            ok, norm = cp.validate_direct_endpoint_url(ep)
            if not ok:
                continue
            auth_ok, _ = _is_transport_authenticated_direct_origin(norm)
            if auth_ok and norm not in endpoints:
                endpoints.append(norm)
        if not endpoints:
            diag = _build_direct_pairing_diagnostic(
                "https_not_configured",
                cleartext_candidates=len(cleartext_seen),
                https_candidates=0,
            )
            raise ConnectError(
                400,
                "no_authenticated_direct_endpoint",
                _format_direct_pairing_diagnostic_message(diag),
                extra={"diagnostic": diag},
            )

        engine_sig_pub: str | None = None
        for key in ("signingPublicKey", "engineSigningPublicKey", "engine_signing_public_key"):
            raw_sig_pub = info.get(key)
            if isinstance(raw_sig_pub, str) and raw_sig_pub.strip():
                engine_sig_pub = raw_sig_pub.strip()
                break
        if not engine_sig_pub:
            raise ConnectError(
                502,
                "engine_missing_signing_key",
                "Local chat engine did not advertise an Ed25519 signing public key required for authenticated Direct pairing",
            )
        try:
            cp.ed25519_public_key_from_b64(engine_sig_pub)
        except cp.ProtocolError as exc:
            raise ConnectError(502, "engine_invalid_signing_key", str(exc)) from exc

        issued = await self.engine.create_pairing_credential(
            label=settings["device_name"],
            role="client",
            ttl_seconds=cp.CREDENTIAL_TTL_S,
        )
        environment_id = str(issued.get("environmentId") or issued.get("environment_id") or "")
        credential = str(issued.get("credential") or "")
        expires_at = issued.get("expiresAt") or issued.get("expires_at") or int(time.time()) + cp.CREDENTIAL_TTL_S
        if not environment_id or not credential:
            raise ConnectError(502, "engine_bad_answer", "Engine did not return a pairing credential")

        payload: dict[str, Any] = {
            "endpoints": endpoints,
            "environment_id": environment_id,
            "credential": credential,
            "label": settings["device_name"],
            "expires_at": expires_at,
            "protocol_version": cp.PROTOCOL_VERSION,
            "engine_signing_public_key": engine_sig_pub,
        }
        try:
            pairing_code = cp.encode_offline_pairing_code(payload)
        except cp.ProtocolError as exc:
            raise ConnectError(400, exc.code, str(exc)) from exc
        return {
            "pairing_code": pairing_code,
            "endpoints": endpoints,
            "environment_id": environment_id,
            "expires_at": expires_at,
        }

    async def redeem_direct_pairing(self, pairing_code: str) -> dict[str, Any]:
        try:
            payload = cp.decode_offline_pairing_code(pairing_code)
        except cp.ProtocolError as exc:
            raise ConnectError(400, exc.code, str(exc)) from exc

        endpoints = list(payload["endpoints"])
        environment_id = str(payload["environment_id"])
        credential = str(payload["credential"])
        label = str(payload.get("label") or environment_id)
        engine_signing_public_key = (
            str(payload["engine_signing_public_key"]).strip()
            if isinstance(payload.get("engine_signing_public_key"), str) and payload["engine_signing_public_key"].strip()
            else None
        )
        digest = hashlib.sha256(environment_id.encode("utf-8")).hexdigest()[:16]
        device_id = f"direct_{digest}"
        stop_epoch = self._stop_epoch
        disconnect_epoch = self._device_disconnect_epoch.get(device_id, 0)
        self._ensure_connect_not_cancelled(device_id, stop_epoch, disconnect_epoch)

        async with self._device_start_lock(device_id):
            self._ensure_connect_not_cancelled(device_id, stop_epoch, disconnect_epoch)
            saved = self.store.get_saved_device(device_id)
            preferred_port = saved["local_proxy_port"] if saved else None

            existing = self._proxies.pop(device_id, None)
            if existing is not None:
                await existing.stop()
                self._ensure_connect_not_cancelled(device_id, stop_epoch, disconnect_epoch)

            proxy = LocalDeviceProxy(
                device_id=device_id,
                name=label,
                expected_environment_id=environment_id,
                store=self.store,
                host_public_key_ed25519=None,
                engine_signing_public_key=engine_signing_public_key,
                relay_url=None,
                direct_endpoints=endpoints,
                prefer_direct=True,
                direct_only=True,
                preferred_port=preferred_port,
                allowed_origins_provider=self._proxy_allowed_origins,
                direct_probe_timeout_s=self._direct_probe_timeout_s,
                direct_probe_validator=self._direct_probe_validator,
                direct_ssl_context=self._direct_ssl_context,
            )
            registered = False
            displaced: LocalDeviceProxy | None = None
            try:
                await proxy.start()
                try:
                    await proxy.select_transport(force_direct_probe=True)
                except ConnectError as exc:
                    # Diagnostics are exposed ONLY on owner-authenticated admin API responses
                    # (never on unauthenticated LocalDeviceProxy HTTP/WS responses), while
                    # preserving exact dev HTTP status and error.code parity.
                    diag = proxy._last_direct_probe_diagnostic
                    if diag is not None and exc.code in ("direct_tls_required", "direct_unreachable"):
                        raise ConnectError(
                            exc.status,
                            exc.code,
                            _format_direct_pairing_diagnostic_message(diag),
                            extra={"diagnostic": diag},
                        ) from exc
                    raise
                self._ensure_connect_not_cancelled(device_id, stop_epoch, disconnect_epoch)
                self.store.upsert_saved_device(
                    device_id=device_id,
                    name=label,
                    public_key_ed25519=None,
                    engine_signing_public_key=engine_signing_public_key,
                    engine_environment_id=environment_id,
                    relay_url=None,
                    direct_endpoints=endpoints,
                    local_proxy_port=proxy.port,
                    auto_connect=True,
                )
                displaced = self._proxies.get(device_id)
                self._proxies[device_id] = proxy
                self._bump_device_generation(device_id)
                registered = True
            finally:
                if not registered:
                    await proxy.stop()
            if displaced is not None and displaced is not proxy:
                await displaced.stop()
        return {
            "status": "connected",
            "device_id": device_id,
            "name": label,
            "environment_id": environment_id,
            "proxy_origin": proxy.origin,
            "credential": credential,
            "expires_at": payload.get("expires_at"),
            "transport": proxy.transport,
        }

    # ── Linked Environments (PeerLinks) Bridge ────────────────────────────────

    async def list_peer_links(self) -> dict[str, Any]:
        saved_by_env = {d["engine_environment_id"]: d for d in self.store.list_saved_devices()}
        try:
            raw = await self.engine.list_peer_links()
        except ConnectError:
            return {"links": []}

        links: list[dict[str, Any]] = []
        for item in raw.get("links") or []:
            if not isinstance(item, dict):
                continue
            env_id = str(item.get("environmentId") or item.get("environment_id") or "")
            saved = saved_by_env.get(env_id)
            links.append(
                {
                    **item,
                    "environment_id": env_id,
                    "device_id": saved["device_id"] if saved else None,
                    "label": item.get("label") or (saved["name"] if saved else env_id),
                }
            )
        return {"links": links}

    async def enable_peer_link(
        self, device_id: str, *, manual_connect: bool = False, wait_id: str | None = None,
        session_key: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        if not device_id or not isinstance(device_id, str):
            raise ConnectError(400, "invalid_device_id", "device_id is required")

        stop, logout, disconnect = self._connection_epochs(device_id)
        status_code, conn_result = await self.connect_or_wait(
            device_id, requested_role="peer", manual_connect=manual_connect, wait_id=wait_id, session_key=session_key,
        )
        if status_code == 202 or conn_result.get("status") == "approval_required":
            return 202, conn_result

        environment_id = str(conn_result["environment_id"])
        runner = self.host_runner
        async with runner.peer_link_lock(environment_id):
            def check_connection() -> None:
                self._ensure_connect_not_cancelled(device_id, stop, disconnect, logout_epoch=logout)

            check_connection()
            # 엔진이 먼저 저장하고 답만 잃을 수 있다. 끊김이 있으면 그 거절이 엔진 오류보다 앞선다.
            link_error = None
            try:
                try:
                    await self.engine.link_peer(
                        origin=str(conn_result["proxy_origin"]),
                        expected_environment_id=environment_id,
                        label=str(conn_result.get("name") or device_id),
                        pairing_token=str(conn_result["credential"]),
                    )
                except Exception as exc:
                    link_error = exc
                check_connection()
                if link_error is not None:
                    raise link_error
                self.store.settle_peer_link(environment_id, linked_device=device_id)
            except (Exception, asyncio.CancelledError):
                # 엔진이 거절했거나 엔진에 닿지도 않았으면 기존 위임을 보존한다.
                refused = isinstance(link_error, ConnectError) and link_error.code not in ("engine_unreachable", "engine_bad_answer")
                if not refused and not isinstance(link_error, EngineNotAsked):
                    await runner.undo_peer_link_locked(environment_id)
                raise
        return 200, {
            "status": "linked",
            "environment_id": environment_id,
            "device_id": device_id,
        }

    async def disable_peer_link(self, environment_id: str) -> dict[str, Any]:
        if not environment_id or not isinstance(environment_id, str):
            raise ConnectError(400, "invalid_environment_id", "environment_id is required")
        async with self.host_runner.peer_link_lock(environment_id):
            await self.host_runner.unlink_peer_locked(environment_id)
        return {"ok": True, "environment_id": environment_id}


# What a person reads for the relay errors they can do something about.
_RELAY_ERROR_TEXT = {
    "device_not_found": "The other computer is no longer on your account.",
    "email_not_allowed": "This relay does not accept your account.",
    "entitlement_required": "Your plan does not include this relay.",
    "host_offline": "The other computer is offline. Open Nabla on it, then try again.",
    "invalid_host_response": "The other computer could not accept the connection. Try again in a moment.",
    "invalid_shared_secret": "The shared secret is wrong.",
    "mint_timeout": "The other computer did not answer. Try again.",
    "oauth_not_enabled": "This relay signs in with a shared secret. Enter it in Settings › Computers › Self-hosted relay (advanced).",
    "rate_limited": "Too many attempts. Wait a minute, then try again.",
    "shared_secret_disabled": "This relay does not use a shared secret.",
}
_REFUSED_COMPUTER = {  # What the relay says, and the `reason_code` of this computer.
    "device_limit_exceeded": "too_many_computers",
    "device_ownership_conflict": "on_another_account",
    "device_removed": "removed_from_account",
}
_MAY_RETURN = {"may_return": "true"}  # This computer leaves the account itself. One that was removed on another computer stays away (D828).


def _refused_by_clock(resp: httpx.Response) -> bool:
    """The relay refuses what was signed more than a minute away from its own time, and its answer tells that time."""
    if resp.status_code != 401:
        return False
    try:
        there = parsedate_to_datetime(resp.headers["date"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return False
    return abs(time.time() - there) > cp.CLOCK_SKEW_S


def _nobody_said_no(exc: ConnectError) -> bool:
    """The way to the relay, the relay or the other computer is away for a moment."""
    return exc.code in ("rate_limited", "relay_unreachable", "host_offline", "mint_timeout") or (
        exc.status >= 500 and exc.code in ("devices_list_failed", "mint_failed")
    )


def _sent_code(resp: httpx.Response) -> str:
    """A relay can put anything in its answer, so only the codes above are taken from it."""
    try:
        sent = resp.json()["detail"]
    except (ValueError, KeyError, TypeError):
        return ""
    return sent if isinstance(sent, str) else ""


def _role_proof(doc: Mapping[str, Any]) -> str:
    """What the relay said this account is in the service (D882). Whoever uses it checks the signature."""
    proof = doc.get("role_proof")
    return proof if isinstance(proof, str) and len(proof) <= 8192 else ""


def _relay_error(resp: httpx.Response, code: str, message: str) -> ConnectError:
    """A request the relay refused."""
    if _refused_by_clock(resp):
        return ConnectError(resp.status_code, "clock_wrong", "This computer's clock is wrong. Set the date and time, then try again.")
    sent = _sent_code(resp)
    if sent in _RELAY_ERROR_TEXT:
        code, message = sent, _RELAY_ERROR_TEXT[sent]
    return ConnectError(resp.status_code, code, message)


__all__ = [
    "ConnectError",
    "ConnectManager",
    "FORBIDDEN_PORTS",
    "HostTunnelRunner",
    "LocalDeviceProxy",
    "LocalEngineBridge",
    "TUNNEL_HEADER",
    "VerifiedEngineTarget",
]

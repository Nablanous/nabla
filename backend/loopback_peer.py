"""루프백 상대의 주인 확인 - 이 프로세스가 연 TCP 연결의 저쪽 끝(그 포트의 리스너)이 이 OS 사용자의 것인가.

루프백은 사용자를 가르지 않는다. 엔진이 죽은 사이 그 포트를 다른 Windows 사용자 · 서비스가 잡으면, 건강 답(누구에게나 보이는 판 · instance)을 흉내 내는 것만으로
Nabla 가 싣는 embed 비밀(재사용되는 서명 자격)을 받는다(R1 P0). 그래서 비밀을 싣는 연결은 **그 연결 자체**의 저쪽 끝을 OS 의 연결표에서 찾아 그 주인을 잰다 -
듣는 포트를 미리 재고 다시 잇는 것이 아니라 이미 이은 소켓을 재므로, 잰 뒤 다른 프로세스가 끼어들 틈이 없다.

- **Windows**: `GetExtendedTcpTable(TCP_TABLE_OWNER_PID_ALL)` 의 줄 가운데 로컬 끝이 우리의 상대이고 원격 끝이 우리 소켓인 줄(서버 쪽 끝)의 PID 를 찾고, 그
  프로세스 토큰의 사용자 SID 가 이 프로세스의 것과 같은가를 `EqualSid` 로 잰다. 남의 프로세스는 대개 열리지 않는다(접근 거부) - 열리지 않으면 같지 않음이다.
  표가 대는 PID 는 그 소켓을 지금 쥔 프로세스가 아니라 **듣는 소켓을 만든 프로세스**다. 만든 프로세스가 리스너를 자식에게 넘기고 끝나도 표는 받기 전에도
  받은 뒤에도 그 PID 를 대고, 소켓이 사는 동안 커널이 그 프로세스 객체를 쥐어 PID 가 다시 쓰이지 않는다(Windows 11 빌드 26300 에서 쟀다, 문서에 없는
  동작이다 - `tests/model/test_loopback_peer.py` 가 이 동작을 잰다). 그래서 판정은 "그 리스너를 만든 사용자" 이고, 남이 만든 리스너는 누가 쥐고 있든
  그 사람의 토큰으로 판정된다.
- **Linux**: `/proc/net/tcp` · `/proc/net/tcp6` 에서 상대 포트를 듣는 줄(상대 주소 · 와일드카드)이 **모두** 이 프로세스의 실효 uid 의 것이고, 그 연결의
  서버 쪽 줄의 uid 가 실효 uid(받았다)이거나, uid 0 에 inode 0(아직 받지 않은 연결에 커널이 찍는 값)인가. 이어진 줄의 uid 만으로는 받기 전의 연결을 가리지 못한다 -
  `_linux_owned` 를 보라. 있는 표를 하나라도 읽지 못하면 같지 않음이다(IPv6 표가 아예 없는 것만은 IPv6 리스너가 없음이다).
- **macOS**: `sysctl net.inet.tcp.pcblist_n`(netstat 이 읽는 그 표)에서 그 연결의 서버 쪽 줄의 uid 가 이 프로세스의 실효 uid 인가. 커널은 연결을 만드는 그때
  듣는 소켓의 자격을 물려주므로(xnu `sonewconn_internal` 의 `so->so_cred = head->so_cred`) 받기 전의 연결도 그 줄이 듣는 쪽의 uid 를 댄다 - Linux 처럼 듣는
  줄을 따로 볼 까닭이 없다. 표의 꼴은 공개 API 가 아니라서, 같은 표에 **우리 쪽 끝**이 이 프로세스의 uid 와 pid 로 적혀 있는지를 함께 본다. 새 macOS 가
  꼴을 바꾸면 그 줄부터 어긋나 닫힌다 - `_mac_owned` 를 보라.
- **그 밖의 OS**: 잴 길이 없어 같지 않음이다(닫힌 쪽).

같은 사용자의 프로세스는 이 확인을 지난다 - 그 사용자는 embed 비밀 파일(이 계정만 여는 폴더)을 이미 읽을 수 있어 신뢰 경계 안이다. 확인이 답하지 못하는
모든 경우(줄이 없음 · API 실패 · 모르는 꼴)는 False 다.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import functools
import http.cookiejar
import ipaddress
import os
import socket
import ssl
import struct
import sys
import threading
import weakref
from typing import Any, Callable, NamedTuple, Optional

PLATFORM = sys.platform    # 시험이 "잴 길이 없는 OS" 를 꾸밀 때 바꾼다
_ESTABLISHED_WIN = 5          # MIB_TCP_STATE_ESTAB
_TCP_TABLE_OWNER_PID_ALL = 5
_ERROR_INSUFFICIENT_BUFFER = 122
_WIN_TCP_INIT_BUF = 65536     # 첫 호출에 한 번에 담는 초기 버퍼(64 KiB) — 4바이트 이중 호출을 없앤다

_SSL_CACHE_LOCK = threading.Lock()
_SSL_CACHE: dict[tuple[Any, ...], ssl.SSLContext] = {}
_ORIG_CREATE_DEFAULT_CONTEXT = ssl.create_default_context


def _path_stamp(path: str) -> tuple[int, int, int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _dir_stamp(path: str) -> tuple[Any, ...] | None:
    try:
        st = os.stat(path)
        entries = sorted(
            (e.name, s.st_ino, s.st_mtime_ns, s.st_size)
            for e in os.scandir(path)
            if (s := _safe_entry_stat(e)) is not None
        )
        return (st.st_dev, st.st_ino, st.st_mtime_ns, tuple(entries))
    except OSError:
        return None


def _safe_entry_stat(entry: os.DirEntry[str]) -> os.stat_result | None:
    try:
        return entry.stat()
    except OSError:
        return None


def _ssl_cache_spec(*, trust_env: bool = True, system: bool = False) -> tuple[tuple[Any, ...], dict[str, Any]]:
    """HTTPX `create_ssl_context(verify=True, trust_env=...)` 와 동일한 CA 선택 + 파일/폴더 변경 감지 지문."""
    if system:
        cert_file = os.environ.get("SSL_CERT_FILE")
        cert_dir = os.environ.get("SSL_CERT_DIR")
        key = (
            "system",
            cert_file,
            _path_stamp(cert_file) if cert_file else None,
            cert_dir,
            _dir_stamp(cert_dir) if cert_dir else None,
        )
        return key, {}
    if trust_env:
        cert_file = os.environ.get("SSL_CERT_FILE")
        if cert_file:
            return ("file", cert_file, _path_stamp(cert_file)), {"cafile": cert_file}
        cert_dir = os.environ.get("SSL_CERT_DIR")
        if cert_dir:
            return ("dir", cert_dir, _dir_stamp(cert_dir)), {"capath": cert_dir}
    import certifi

    bundle = certifi.where()
    return ("certifi", bundle, _path_stamp(bundle)), {"cafile": bundle}


def default_ssl_context(*, trust_env: bool = True, system: bool = False) -> ssl.SSLContext:
    """프로세스 공용 기본 TLS 문맥 — `trust_env` 별 CA 선택을 HTTPX 와 동일하게 보존하고 CA 번들 교체 시 자동 갱신한다."""
    if ssl.create_default_context is not _ORIG_CREATE_DEFAULT_CONTEXT:
        return ssl.create_default_context()
    key, kwargs = _ssl_cache_spec(trust_env=trust_env, system=system)
    ctx = _SSL_CACHE.get(key)
    if ctx is not None:
        return ctx
    with _SSL_CACHE_LOCK:
        ctx = _SSL_CACHE.get(key)
        if ctx is not None:
            return ctx
        ctx = ssl.create_default_context(**kwargs)
        if len(_SSL_CACHE) >= 16:
            _SSL_CACHE.clear()
        _SSL_CACHE[key] = ctx
        return ctx


def verify_for_url(url: Optional[str], *, trust_env: bool = True) -> Any:
    """평문 `http://` 출처면 `False`(TLS 문맥 생략), 그 밖(`https://` · 미상)은 공용 `default_ssl_context(trust_env=...)`."""
    if isinstance(url, str) and url.strip().lower().startswith("http://"):
        return False
    return default_ssl_context(trust_env=trust_env)


class _NoCookiePolicy(http.cookiejar.DefaultCookiePolicy):
    """공용 연결 풀에서 요청·계정 간 쿠키가 저장·전송되지 않도록 차단한다."""

    def set_ok(self, cookie, request):  # noqa: ANN001, ARG002
        return False

    def return_ok(self, cookie, request):  # noqa: ANN001, ARG002
        return False


# 연결 풀은 요청의 앞뒤마다 제 연결을 모두 훑는다. 그래서 풀 하나를 키우지 않고 이만한 풀을 여럿 둔다(D851) - 함께 부르는 수에는 상한이 없다
PER_CLIENT = 32
SPARE_S = 60.0                      # 쓰지 않는 연결과 남는 풀을 들고 있는 시간


class _Shared:
    """공용 클라이언트 하나와 지금 그것을 쓰는 수."""

    def __init__(self, client: Any):
        self.client, self.used, self.rested, self.dropped = client, 0, 0.0, False


_POOLED_LOOPS: weakref.WeakSet[asyncio.AbstractEventLoop] = weakref.WeakSet()
_ASYNC_POOLS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[Any, ...], list[_Shared]]] = weakref.WeakKeyDictionary()
_SWEEPS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.TimerHandle] = weakref.WeakKeyDictionary()
_CLOSING: set[asyncio.Task] = set()
_ORIG_ASYNC_CLIENT: Any = None


def enable_shared_async_pool() -> None:
    """장기 수명 서버 이벤트 루프(FastAPI lifespan)에서 공용 keep-alive 풀을 켠다. 짧은 `asyncio.run()` 루프는 풀을 남기지 않는다."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _POOLED_LOOPS.add(loop)


@asynccontextmanager
async def pooled_async_client(
    url: Optional[str],
    *,
    timeout: Any = None,
    trust_env: bool = True,
    transport: Any = None,
):
    """서버 이벤트 루프별 공용 `httpx.AsyncClient` — 반복 API 호출에서 TCP+TLS 연결만 재사용하고 쿠키는 저장·공유하지 않는다. 빌린 쪽은 한 번에 요청 하나를 보낸다.
    함께 부르는 수가 풀 하나를 넘으면 풀을 더 두고, 남게 되면 닫는다. 연결은 흐르는 답을 모아서 준다(`api_stream.fit`).
    서버 수명주기 밖(`asyncio.run()`), 테스트 전송로(`transport`), 또는 monkeypatch 시에는 일회용 클라이언트로 내려간다."""
    global _ORIG_ASYNC_CLIENT
    import httpx

    if _ORIG_ASYNC_CLIENT is None:
        _ORIG_ASYNC_CLIENT = httpx.AsyncClient
    is_plain_http = isinstance(url, str) and url.strip().lower().startswith("http://")
    ssl_key: tuple[Any, ...] | None = None
    if is_plain_http:
        verify: Any = False
    elif ssl.create_default_context is not _ORIG_CREATE_DEFAULT_CONTEXT:
        verify = ssl.create_default_context()
    else:
        ssl_key, _ = _ssl_cache_spec(trust_env=trust_env, system=False)
        verify = default_ssl_context(trust_env=trust_env)
    loop = asyncio.get_running_loop()
    if (
        loop not in _POOLED_LOOPS
        or transport is not None
        or httpx.AsyncClient is not _ORIG_ASYNC_CLIENT
        or ssl.create_default_context is not _ORIG_CREATE_DEFAULT_CONTEXT
    ):
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            transport=transport,
            trust_env=trust_env,
            verify=verify,
        ) as client:
            yield client
        return
    pools = _ASYNC_POOLS.get(loop)
    if pools is None:
        pools = {}
        _ASYNC_POOLS[loop] = pools
    key = (
        trust_env,
        is_plain_http,
        ssl_key,
        os.environ.get("HTTP_PROXY") if trust_env else None,
        os.environ.get("HTTPS_PROXY") if trust_env else None,
        os.environ.get("ALL_PROXY") if trust_env else None,
        os.environ.get("NO_PROXY") if trust_env else None,
    )
    if key not in pools and len(pools) >= 16:
        # 오래된 환경/CA 번들 키가 누적되지 않도록 비활성 항목을 정리한다.
        old, _ = [held for group in pools.values() for held in group], pools.clear()
        for held in old:
            held.dropped = True
            if not held.used:
                _close_soon(held.client)
    group = pools.setdefault(key, [])
    group[:] = [held for held in group if not held.client.is_closed]
    held = next((held for held in group if held.used < PER_CLIENT), None)
    if held is None:
        from backend import api_stream

        held = _Shared(httpx.AsyncClient(
            trust_env=trust_env,
            verify=verify,
            cookies=http.cookiejar.CookieJar(policy=_NoCookiePolicy()),
            limits=httpx.Limits(max_keepalive_connections=PER_CLIENT, max_connections=PER_CLIENT, keepalive_expiry=SPARE_S),
        ))
        api_stream.fit(held.client)
        group.append(held)
    held.used += 1
    try:
        yield held.client
    finally:
        held.used -= 1
        held.rested = loop.time()
        if held.dropped and not held.used:
            _close_soon(held.client)
        elif len(group) > 1 and loop not in _SWEEPS:
            _SWEEPS[loop] = loop.call_later(SPARE_S, _sweep, loop)


def _sweep(loop: asyncio.AbstractEventLoop) -> None:
    """스웜이 끝나 남은 풀을 닫는다. 열쇠마다 하나는 남긴다 - 먼저 만든 것부터 채워 쓰므로 뒤의 것이 빈다."""
    _SWEEPS.pop(loop, None)
    more = False
    for group in (_ASYNC_POOLS.get(loop) or {}).values():
        for held in group[1:]:
            if not held.used and loop.time() - held.rested >= SPARE_S:
                group.remove(held)
                _close_soon(held.client)
        more = more or len(group) > 1
    if more:
        _SWEEPS[loop] = loop.call_later(SPARE_S, _sweep, loop)


def _close_soon(client: Any) -> None:
    async def close() -> None:
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001 — 버리는 연결이다
            pass

    task = asyncio.get_running_loop().create_task(close())
    _CLOSING.add(task)
    task.add_done_callback(_CLOSING.discard)


async def aclose_shared_async_clients() -> None:
    """현재 이벤트 루프에 묶인 공용 `httpx.AsyncClient` 풀을 모두 닫는다(서버 종료 훅)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _POOLED_LOOPS.discard(loop)
    if (sweep := _SWEEPS.pop(loop, None)) is not None:
        sweep.cancel()
    pools = _ASYNC_POOLS.pop(loop, None)
    if not pools:
        return
    for client in [held.client for group in pools.values() for held in group]:
        try:
            if not client.is_closed:
                await client.aclose()
        except Exception:  # noqa: BLE001
            pass


def _endpoints(sock: socket.socket) -> Optional[tuple[tuple[str, int], tuple[str, int], int]]:
    """(우리 끝, 상대 끝, 주소족) - 주소는 정규화한 글(IPv4 에 사상된 IPv6 는 IPv4)이다. 이어지지 않은 소켓이면 None."""
    try:
        ours, theirs = sock.getsockname(), sock.getpeername()
    except OSError:
        return None

    def norm(addr) -> tuple[str, int]:
        ip = ipaddress.ip_address(addr[0].split("%", 1)[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return str(ip), int(addr[1])

    return norm(ours), norm(theirs), sock.family


# ── Windows ───────────────────────────────────────────────────────────────────
@functools.lru_cache(maxsize=1)
def _win_iphlpapi():
    import ctypes
    from ctypes import wintypes

    iphlp = ctypes.WinDLL("iphlpapi", use_last_error=True)
    iphlp.GetExtendedTcpTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG,
                                          ctypes.c_int, wintypes.ULONG]
    iphlp.GetExtendedTcpTable.restype = wintypes.DWORD
    return iphlp


@functools.lru_cache(maxsize=1)
def _win_sec_dlls():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    advapi.IsValidSid.argtypes = [ctypes.c_void_p]
    return kernel, advapi


def _win_table(family: int) -> bytes:
    import ctypes
    from ctypes import wintypes

    iphlp = _win_iphlpapi()
    af = socket.AF_INET if family == socket.AF_INET else 23   # AF_INET6 은 Windows 에서 23
    size = wintypes.DWORD(_WIN_TCP_INIT_BUF)
    for _ in range(4):
        buf = ctypes.create_string_buffer(max(size.value, 4))
        code = iphlp.GetExtendedTcpTable(buf, ctypes.byref(size), False, af, _TCP_TABLE_OWNER_PID_ALL, 0)
        if code == 0:
            return buf.raw[:size.value] if size.value else buf.raw
        if code != _ERROR_INSUFFICIENT_BUFFER:
            raise OSError(code, "GetExtendedTcpTable failed")
    raise OSError(_ERROR_INSUFFICIENT_BUFFER, "GetExtendedTcpTable kept growing")


def _win_rows(family: int) -> list[tuple[str, int, str, int, int, int]]:
    """(로컬 주소, 로컬 포트, 원격 주소, 원격 포트, 상태, PID) 의 목록."""
    raw = _win_table(family)
    (count,) = struct.unpack_from("<I", raw, 0)
    rows = []
    if family == socket.AF_INET:
        for i in range(count):
            state, laddr, lport, raddr, rport, pid = struct.unpack_from("<6I", raw, 4 + 24 * i)
            rows.append((socket.inet_ntoa(struct.pack("<I", laddr)), socket.ntohs(lport & 0xFFFF),
                         socket.inet_ntoa(struct.pack("<I", raddr)), socket.ntohs(rport & 0xFFFF), state, pid))
    else:
        for i in range(count):
            off = 4 + 56 * i
            laddr = raw[off:off + 16]
            _lscope, lport = struct.unpack_from("<2I", raw, off + 16)
            raddr = raw[off + 24:off + 40]
            _rscope, rport, state, pid = struct.unpack_from("<4I", raw, off + 40)
            rows.append((str(ipaddress.IPv6Address(laddr)), socket.ntohs(lport & 0xFFFF),
                         str(ipaddress.IPv6Address(raddr)), socket.ntohs(rport & 0xFFFF), state, pid))
    return rows


_DEFAULT_WIN_ROWS = _win_rows


def _win_peer_pid(ours: tuple[str, int], theirs: tuple[str, int], family: int) -> Optional[int]:
    """그 연결의 서버 쪽 줄이 대는 PID - 듣는 소켓을 만든 프로세스의 것이다(지금 쥔 프로세스가 아니다, 모듈 설명을 보라)."""
    if _win_rows is not _DEFAULT_WIN_ROWS:
        for laddr, lport, raddr, rport, state, pid in _win_rows(family):
            if (laddr, lport) == theirs and (raddr, rport) == ours and state == _ESTABLISHED_WIN and pid:
                return int(pid)
        return None
    raw = _win_table(family)
    (count,) = struct.unpack_from("<I", raw, 0)
    if family == socket.AF_INET:
        try:
            (want_laddr,) = struct.unpack("<I", socket.inet_aton(theirs[0]))
            (want_raddr,) = struct.unpack("<I", socket.inet_aton(ours[0]))
        except OSError:
            return None
        want_lport = socket.htons(theirs[1])
        want_rport = socket.htons(ours[1])
        for i in range(count):
            state, laddr, lport, raddr, rport, pid = struct.unpack_from("<6I", raw, 4 + 24 * i)
            if (state == _ESTABLISHED_WIN and pid and laddr == want_laddr and raddr == want_raddr
                    and (lport & 0xFFFF) == want_lport and (rport & 0xFFFF) == want_rport):
                return int(pid)
        return None
    try:
        want_laddr_b = socket.inet_pton(socket.AF_INET6, theirs[0])
        want_raddr_b = socket.inet_pton(socket.AF_INET6, ours[0])
    except OSError:
        return None
    want_lport = socket.htons(theirs[1])
    want_rport = socket.htons(ours[1])
    for i in range(count):
        off = 4 + 56 * i
        _rscope, rport, state, pid = struct.unpack_from("<4I", raw, off + 40)
        if state != _ESTABLISHED_WIN or not pid or (rport & 0xFFFF) != want_rport:
            continue
        _lscope, lport = struct.unpack_from("<2I", raw, off + 16)
        if (lport & 0xFFFF) != want_lport:
            continue
        if raw[off:off + 16] == want_laddr_b and raw[off + 24:off + 40] == want_raddr_b:
            return int(pid)
    return None


def _win_user_sid(process):
    import ctypes
    from ctypes import wintypes

    kernel, advapi = _win_sec_dlls()
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(process, 0x0008, ctypes.byref(token)):          # TOKEN_QUERY
        return None
    try:
        size = wintypes.DWORD(0)
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))           # TokenUser
        if not size.value:
            return None
        buf = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            return None
        return buf                                                              # TOKEN_USER 의 첫 칸이 SID 포인터다
    finally:
        kernel.CloseHandle(token)


@functools.lru_cache(maxsize=1)
def _my_win_sid():
    kernel, _advapi = _win_sec_dlls()
    return _win_user_sid(kernel.GetCurrentProcess())


def win_same_user(pid: int) -> bool:
    """그 프로세스 토큰의 사용자 SID 가 이 프로세스의 것과 같은가. 열 수 없거나 읽을 수 없으면 False."""
    import ctypes

    kernel, advapi = _win_sec_dlls()
    handle = kernel.OpenProcess(0x1000, False, int(pid))                            # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        theirs = _win_user_sid(handle)
        mine = _my_win_sid()
        if theirs is None or mine is None:
            return False
        a = ctypes.c_void_p.from_buffer(theirs).value
        b = ctypes.c_void_p.from_buffer(mine).value
        return bool(a and b and advapi.IsValidSid(a) and advapi.IsValidSid(b) and advapi.EqualSid(a, b))
    finally:
        kernel.CloseHandle(handle)


# ── Linux ─────────────────────────────────────────────────────────────────────
def _proc_addr(text: str, family: int) -> tuple[str, int]:
    host, port = text.split(":")
    raw = bytes.fromhex(host)
    # 커널은 32비트 낱말마다 그 기계의 바이트 순서로 찍는다
    words = b"".join(raw[i:i + 4][::-1] if sys.byteorder == "little" else raw[i:i + 4] for i in range(0, len(raw), 4))
    ip = ipaddress.ip_address(words)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip), int(port, 16)


_ESTABLISHED_LINUX = "01"
_LISTEN_LINUX = "0A"
_WILDCARDS = frozenset({"0.0.0.0", "::"})


def _linux_tables() -> list[tuple[str, int]]:
    """(표의 글, 주소족) - IPv4 와 IPv6. 읽지 못하면 OSError 다(부르는 쪽이 닫는다). 시험이 지어낸 표로 바꿔 끼운다.

    예외는 하나 - IPv6 표가 **아예 없으면**(파일이 없다: IPv6 를 끈 커널) 그 주소족은 듣는 줄이 없는 것으로 친다(R7-A F2). 있는데 읽지 못하는 표 ·
    꼴이 맞지 않는 표는 그대로 닫힌 쪽이다. IPv4 표가 없으면 닫힌 쪽이다.
    """
    tables = []
    for name, family in (("/proc/net/tcp", socket.AF_INET), ("/proc/net/tcp6", socket.AF_INET6)):
        try:
            handle = open(name, encoding="ascii")
        except FileNotFoundError:
            if family == socket.AF_INET6:
                continue
            raise
        with handle:
            tables.append((handle.read(), family))
    return tables


def _linux_rows(text: str, family: int) -> list[tuple[tuple[str, int], tuple[str, int], str, int, int]]:
    """(로컬 끝, 원격 끝, 상태, uid, 소켓 inode) 의 목록. 머리 줄 아래의 줄이 하나라도 꼴에 맞지 않으면 ValueError 다 - 일부만 읽은 표로 판정하지 않는다."""
    lines = text.splitlines()
    if not lines or not lines[0].split() or lines[0].split()[0] != "sl":
        raise ValueError("not a /proc/net/tcp table")
    rows = []
    for line in lines[1:]:
        parts = line.split()
        if not parts:
            continue
        if len(parts) < 10:
            raise ValueError("short /proc/net/tcp row")
        rows.append((_proc_addr(parts[1], family), _proc_addr(parts[2], family), parts[3].upper(), int(parts[7]), int(parts[9])))
    return rows


def _linux_owned(ours: tuple[str, int], theirs: tuple[str, int]) -> bool:
    """Linux 의 판정 - 연결의 주인은 **듣는 줄**에서 읽는다.

    `/proc/net/tcp` 의 uid 칸은 그 소켓 inode 의 주인이다. 리스너가 아직 `accept()` 하지 않은 연결에는 inode 가 없어 커널이 0 을 찍는다(WSL 커널
    6.6.87 에서 받기 전 0, 받은 뒤 받은 프로세스의 uid 로 쟀다). 확인은 이은 바로 뒤에 돌므로 대개 받기 전이고, 이어진 줄의 uid 만 보면 root 로 도는
    Nabla 는 `0 == 0` 으로 아무 리스너나 통과시킨다. 그래서:

    1. 상대 포트의 LISTEN 줄(상태 0A, 로컬 주소가 상대 주소이거나 와일드카드 `0.0.0.0` · `::`, IPv4 · IPv6 두 표 모두)이 하나 이상 있고 **모두**의
       uid 가 이 사용자의 것이어야 한다(root 도 같다 - 모든 듣는 줄이 uid 0 이어야 한다).
    2. 그 연결의 서버 쪽 끝(이어진 줄)이 있어야 하고, 그 uid 는 이 사용자의 것(받았다)이어야 한다. 예외는 하나 - uid 0 에 inode 도 0 인 줄(아직 받지
       않았다)은 1 을 지났을 때만 받기 전으로 읽는다. inode 가 있는 uid 0 줄은 root 가 **이미 받은** 소켓이라, 부르는 쪽이 root 가 아니면 남의 것이다
       (dev 의 판정과 같다 - 받은 소켓에 대해서는 넓어지지 않는다).

    표를 읽지 못하거나 꼴이 맞지 않거나 듣는 줄 · 이어진 줄이 없으면 False 다(닫힌 쪽). IPv6 표가 아예 없는 것만은 그 주소족에 듣는 줄이 없음이다
    (`_linux_tables`).

    남은 한계(일부러 닫힌 쪽): 주소족 · `IPV6_V6ONLY` 를 가리지 않는다. 와일드카드 `::` 는 IPv4 연결도 받을 수 있는 것으로 치므로, 남의 IPv6 전용
    와일드카드 리스너가 같은 포트에 있으면 우리 IPv4 연결을 받을 수 없는데도 거절한다. 넓히는 쪽이 아니라 좁히는 쪽의 오판이다.
    """
    try:
        rows = [row for text, family in _linux_tables() for row in _linux_rows(text, family)]
    except (OSError, ValueError, UnicodeError):
        return False
    host, port = theirs
    listeners = [uid for local, _remote, state, uid, _inode in rows
                 if state == _LISTEN_LINUX and local[1] == port and (local[0] == host or local[0] in _WILDCARDS)]
    served = [(uid, inode) for local, remote, state, uid, inode in rows
              if state == _ESTABLISHED_LINUX and local == theirs and remote == ours]
    if not listeners or not served:
        return False
    if not all(SAME_UID(uid) for uid in listeners):
        return False
    return all(SAME_UID(uid) or (uid == 0 and inode == 0) for uid, inode in served)


# ── macOS ─────────────────────────────────────────────────────────────────────
# `net.inet.tcp.pcblist_n` 의 꼴 - xnu 의 `bsd/netinet/in_pcblist.c`(쓰는 쪽) · `in_pcb.h` · `sys/socketvar.h` · `netinet/tcp_var.h` 이고 macOS 13 부터 26 까지
# 같다(xnu 8792 · 8796 · 10002 · 10063 · 11215 · 11417 · 12377 의 소스를 견줬다). 머리(`xinpgen` 24바이트) 다음에 소켓마다 토막 여섯이 잇따르고(주소
# `xinpcb_n`, 소켓 `xsocket_n`, 버퍼 둘, 통계, TCP 상태 `xtcpcb_n`) 같은 꼴의 꼬리 `xinpgen` 으로 끝난다. 토막은 (길이, 종류) 로 시작해 8바이트 자리에 놓인다.
_MAC_EDGE = 24                # sizeof(struct xinpgen) - 이 길이의 토막이 표의 끝이다(다른 토막은 모두 32바이트 이상)
_XSO_SOCKET, _XSO_INPCB, _XSO_TCPCB = 0x001, 0x010, 0x020
_INP_IPV4, _INP_IPV6 = 0x1, 0x2
_TCPS_SYN_RECEIVED, _TCPS_ESTABLISHED = 3, 4


def _mac_table() -> bytes:
    """커널의 TCP 표 하나(IPv4 와 IPv6 가 함께 있다). 읽지 못하면 OSError 이고, 잘린 표는 오지 않는다(`_macos.sysctl`). 시험이 지어낸 표로 바꿔 끼운다."""
    from backend import _macos

    return _macos.sysctl("net.inet.tcp.pcblist_n")


class _MacRow(NamedTuple):
    local: tuple[str, int]
    remote: tuple[str, int]
    state: int
    uid: int
    pid: int                  # 그 소켓을 마지막으로 만진 프로세스(`so_last_pid`)
    kernel: bool              # 커널의 TCP 소켓인가 - 사용자 공간 TCP 의 줄에는 소켓이 없고 uid 칸이 0 으로 남는다


def _mac_end(raw: bytes, at: int, offset: int, port: int) -> tuple[str, int]:
    """`xinpcb_n` 의 16바이트 주소 칸 하나 - IPv4 는 그 끝 네 바이트다."""
    packed = raw[at + offset:at + offset + 16]
    ip = ipaddress.ip_address(packed[12:] if raw[at + 44] & (_INP_IPV4 | _INP_IPV6) == _INP_IPV4 else packed)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip), port


def _mac_rows(raw: bytes, wanted: Callable[[int, int], bool] = lambda _local, _remote: True) -> list[_MacRow]:
    """표의 줄 가운데 `wanted(로컬 포트, 원격 포트)` 인 것. 표는 끝까지 읽는다 - 토막이 잘렸거나, 끝을 알리는 꼬리가 표의 마지막에 있지 않거나, 주소 · 소켓 · 상태가 짝을
    이루지 않으면 ValueError 다(일부만 읽은 표로 판정하지 않는다). 모르는 종류의 토막은 건너뛴다 - 새 macOS 가 토막을 더해도 읽고, 자리가 바뀌면 `_mac_owned` 의
    우리 쪽 줄이 가려낸다."""
    if len(raw) < 2 * _MAC_EDGE or struct.unpack_from("<I", raw, 0)[0] != _MAC_EDGE:
        raise ValueError("not a pcblist_n table")
    rows: list[_MacRow] = []
    address = owner = None                          # 짝을 기다리는 주소 토막의 자리, 소켓 토막의 (uid, pid, 커널의 소켓인가)
    at = _MAC_EDGE
    while at + 8 <= len(raw):
        size, kind = struct.unpack_from("<2I", raw, at)
        if size == _MAC_EDGE:
            if address is not None or at + size != len(raw):
                raise ValueError("the pcblist_n table ends early")
            return rows
        if size < 32 or at + size > len(raw):
            raise ValueError("cut pcblist_n chunk")
        if kind == _XSO_INPCB:
            if address is not None or size < 80:
                raise ValueError("unreadable pcblist_n address")
            address, owner = at, None
        elif kind == _XSO_SOCKET:
            if address is None or size < 72:
                raise ValueError("unreadable pcblist_n socket")
            (handle,), (protocol,) = struct.unpack_from("<Q", raw, at + 8), struct.unpack_from("<i", raw, at + 36)
            uid, pid = struct.unpack_from("<Ii", raw, at + 64)
            owner = uid, pid, handle != 0 and protocol == socket.IPPROTO_TCP
        elif kind == _XSO_TCPCB:
            if address is None or owner is None or size < 40:
                raise ValueError("unreadable pcblist_n state")
            remote_port, local_port = struct.unpack_from(">2H", raw, address + 16)      # 네트워크 순서다
            if wanted(local_port, remote_port):
                rows.append(_MacRow(_mac_end(raw, address, 64, local_port), _mac_end(raw, address, 48, remote_port),
                                    struct.unpack_from("<i", raw, at + 36)[0], *owner))
            address = owner = None
        at += (size + 7) & ~7
    raise ValueError("cut pcblist_n table")


def _mac_pair(ours: tuple[str, int], theirs: tuple[str, int]) -> Optional[tuple[list[_MacRow], list[_MacRow]]]:
    """(우리 쪽 끝의 줄, 서버 쪽 끝의 줄) - 표를 읽지 못하면 None."""
    ports = ours[1], theirs[1]
    try:
        rows = _mac_rows(_mac_table(), lambda local, remote: (local, remote) in (ports, ports[::-1]))
    except (OSError, ValueError, struct.error, AttributeError):       # AttributeError - 이 시스템 라이브러리에 그 함수가 없다
        return None
    return ([row for row in rows if row.local == ours and row.remote == theirs],
            [row for row in rows if row.local == theirs and row.remote == ours])


def _mac_owned(ours: tuple[str, int], theirs: tuple[str, int]) -> bool:
    """macOS 의 판정 - 한 번 읽은 표에 두 줄이 다 있어야 한다.

    1. **우리 쪽 끝**: 이어진 상태이고 uid 와 pid 가 이 프로세스의 것이다. 답을 이미 아는 줄이라 표의 꼴을 재는 자다 - 필드의 자리가 바뀐 macOS 에서는 이 줄이
       먼저 어긋나 닫힌다(uid 0 이 0 으로 읽히는 root 에서도 pid 가 가려낸다).
    2. **서버 쪽 끝**: 커널의 소켓이고 uid 가 이 사용자의 것이다. 상태는 이어졌거나(4) 우리의 마지막 ACK 를 아직 처리하지 않았다(3 - `connect()` 는 그 앞에
       돌아온다). 자격은 연결이 생길 때 듣는 소켓에서 물려받으므로 두 상태에서 같다. 닫히는 중인 끝은 받지 않는다.

    제 포트로 이어진 연결(자기 자신과의 연결)에는 듣는 쪽이 없다 - 같지 않음이다."""
    if ours == theirs:
        return False
    pair = _mac_pair(ours, theirs)
    if pair is None:
        return False
    mine, served = pair
    if not mine or not all(row.kernel and row.state == _TCPS_ESTABLISHED and row.pid == os.getpid() and SAME_UID(row.uid) for row in mine):
        return False
    return bool(served) and all(row.kernel and row.state in (_TCPS_SYN_RECEIVED, _TCPS_ESTABLISHED) and SAME_UID(row.uid) for row in served)


# ── 판정 ──────────────────────────────────────────────────────────────────────
def peer_pid(sock: socket.socket) -> Optional[int]:
    """연결표가 그 연결의 저쪽 끝에 대는 PID - Windows 는 그 리스너를 만든 프로세스, macOS 는 그 소켓을 마지막으로 만진 프로세스(받기 전이면 듣는 쪽의 것)다.
    찾지 못하면 None 이고, Linux 는 표에 PID 가 없어 늘 None 이다."""
    ends = _endpoints(sock)
    if ends is None:
        return None
    ours, theirs, family = ends
    if PLATFORM == "darwin":
        pair = _mac_pair(ours, theirs)
        pids = {row.pid for row in pair[1] if row.kernel} if pair is not None else set()
        return next(iter(pids)) if len(pids) == 1 and min(pids) > 0 else None
    if PLATFORM != "win32":
        return None
    try:
        return _win_peer_pid(ours, theirs, family)
    except OSError:
        return None


def _same_uid(uid: int) -> bool:
    return uid == os.geteuid()


#: OS 의 주인 조회 - Windows 는 PID → 같은 사용자인가, Linux 와 macOS 는 uid → 같은 사용자인가. 시험이 "다른 사용자의 프로세스" 를 꾸밀 때 바꿔 끼운다
#: (시험 기계에 다른 OS 사용자를 만들 수 없으므로). 연결표에서 PID · uid 를 찾는 일은 바꾸지 않는다
SAME_USER: Callable[[int], bool] = win_same_user
SAME_UID: Callable[[int], bool] = _same_uid


def owned_by_me(sock: socket.socket) -> bool:
    """이은 TCP 소켓의 저쪽 끝이 이 OS 사용자의 것인가 - Windows 는 그 리스너를 만든 프로세스의 사용자, Linux 는 그 포트를 듣는 줄 모두의 uid, macOS 는 그 연결의
    서버 쪽 줄의 uid 로 잰다. 답할 수 없으면 False(닫힌 쪽)."""
    ends = _endpoints(sock)
    if ends is None:
        return False
    ours, theirs, _family = ends
    if PLATFORM == "win32":
        pid = peer_pid(sock)
        try:
            return pid is not None and bool(SAME_USER(pid))
        except OSError:
            return False
    if PLATFORM.startswith("linux"):
        try:
            return _linux_owned(ours, theirs)
        except OSError:
            return False
    if PLATFORM == "darwin":
        return _mac_owned(ours, theirs)
    return False


# ── 비밀을 싣는 HTTP 클라이언트 ────────────────────────────────────────────────
class PeerNotVerified(OSError):
    """루프백 포트를 쥔 프로세스가 이 OS 사용자의 것임을 확인하지 못했다 - 그 연결에는 한 바이트도 쓰지 않고 닫았다."""


def _verifying_backend():
    import httpcore

    class OwnedPeerBackend(httpcore.NetworkBackend):
        """TCP 를 이은 바로 뒤, 요청을 쓰기 전에 그 연결의 저쪽 끝의 주인을 잰다(R1 P0). 확인하지 못하면 닫고 `PeerNotVerified` 다."""

        def __init__(self) -> None:
            self._inner = httpcore.SyncBackend()

        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            stream = self._inner.connect_tcp(host, port, timeout, local_address, socket_options)
            sock = stream.get_extra_info("socket")
            try:
                ok = sock is not None and owned_by_me(sock)
            except Exception:                                    # 확인이 답하지 못하면 같지 않음이다
                ok = False
            if not ok:
                stream.close()
                raise PeerNotVerified("The process on that loopback port does not belong to this computer user")
            return stream

        def connect_unix_socket(self, path, timeout=None, socket_options=None):   # pragma: no cover - 루프백 TCP 로만 부른다
            raise PeerNotVerified("Only loopback TCP is checked")

        def sleep(self, seconds: float) -> None:
            self._inner.sleep(seconds)

    return OwnedPeerBackend()


def owned_client(timeout: float):
    """재사용되는 비밀(embed 비밀 · 연결 열쇠)을 싣는 httpx 클라이언트 - 이은 연결마다 저쪽 끝이 이 OS 사용자의 프로세스임을 잰 뒤에만 요청을 쓴다. 확인하지 못하면
    비밀은 나가지 않고 `PeerNotVerified` 다. 다시 보내기를 따르지 않고 환경의 프록시를 쓰지 않는다. 쓰는 곳: `chat_engine.secret_client`(Nabla → 엔진)와
    `backend/mcp/engine_launch.py`(엔진 밑의 띄우개 → Nabla)."""
    import httpcore
    import httpx

    ssl_ctx = default_ssl_context(trust_env=False)
    transport = httpx.HTTPTransport(trust_env=False, verify=ssl_ctx)
    pool = getattr(transport, "_pool", None)
    if not isinstance(pool, httpcore.ConnectionPool):            # httpx 의 꼴이 바뀌면 확인 없이 보내지 않는다
        raise PeerNotVerified("This httpx version cannot check the process on the loopback port")
    # 공용 TLS 문맥을 재사용해 호출마다 0.18초 OS 인증서 저장소 로드를 없앤다
    transport._pool = httpcore.ConnectionPool(ssl_context=ssl_ctx, network_backend=_verifying_backend())
    return httpx.Client(timeout=httpx.Timeout(timeout), follow_redirects=False, trust_env=False, transport=transport)

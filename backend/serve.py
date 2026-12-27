"""데스크톱 셸이 띄우는 서버 진입점(D146) — `python -m backend.serve`.

uvicorn CLI 대신 이것을 쓰는 까닭은 셸과의 수명 계약이다.
상주(`serve-backend.ps1`)와 CLI 와 테스트의 기동 경로는 그대로다 — 이 모듈은 셸만 부른다.

1. **뿌리당 서버 하나.** `<뿌리>/server.lock` 을 끝날 때까지 쥔다. 못 잡으면 종료 코드 4 — 같은 뿌리를 두 서버가 쓰면
   `models.json` · `settings.json` · run.json 갱신이 프로세스 안 잠금뿐이라 서로를 지운다. OS 가 죽은 프로세스의 락을 풀므로
   락이 살아 있음의 정본이고 `server.json` 은 정보(누가 쥐었나)일 뿐이다.
2. **포트를 묶은 뒤 import.** 못 묶으면 종료 코드 3 — 셸이 대체 포트를 고른다. 묶은 포트로 출처 env 를 올린 **뒤에** 앱을 import
   한다. `http_guard` 가 import 때 출처 목록을 한 번 만들기 때문이다.
3. **stdin 수명 신호**(`--exit-on-stdin-eof`). 셸이 쥔 파이프가 닫히면 정상 종료를 건다 — lifespan 종료가 도는 run 을 `stopped` 로
   닫고 터미널을 거둔다. 표준 입력은 떼어 내 NUL 로 바꾼다 — 자식(벤더 CLI · MCP 서버)이 그 파이프를 물려받아 셸의 파이프를 읽고
   멈추는 일이 없게(Windows 는 표준 핸들까지 바꾼다 — `subprocess` 가 fd 0 이 아니라 그것을 자식에게 넘긴다).
4. **두 번째 신호도 정상 종료.** uvicorn 은 SIGINT 를 두 번 받으면 `force_exit` 를 켜고, 그러면 lifespan 종료를 건너뛴다.
5. **먼저 듣고, 앞줄에서 돈다**(D781). 묶은 포트는 앱이 뜨기 전부터 듣는다 - 그 사이에 온 연결은 줄에서 기다린다. 그래서 이 파일은 표준 라이브러리만 먼저 부르고
   uvicorn 은 앱과 함께 부른다. 켜는 동안은 쓰레기 수집을 쉬고, Windows 에서는 보통보다 한 칸 앞의 우선순위로 돈다.
6. **엔진이 앱보다 먼저**(D782). 앱(`backend.main`)의 import 가 기동에서 가장 길고, 채팅 엔진은 다른 프로세스라 그 사이에 뜰 수 있다. 그래서 셸이 엔진을 맡긴
   판에서는 바닥(`backend/ground.py` - 비밀 키 · 승인 정책 · PATH · 씨앗 · 테넌시)을 여기서 세우고 엔진을 띄운 뒤에 앱을 import 한다. 엔진의 파일을 맞대는
   일은 바닥을 세우는 동안 겹쳐 돈다.
7. **화면의 문서는 앱보다 먼저 나간다**(D795). 앱이 뜨는 동안 `backend/front_door.py` 가 듣는 소켓을 맡아 첫 문서에만 답하고, 나머지 연결은 쥐고 있다가 앱이 뜨면 넘긴다.

종료 코드는 0 정상 · 1 실패 · 2 사용법 · 3 포트 · 4 뿌리 사용 중 · 5 뿌리 표식이 이 판보다 새 판(D147). CLI 와 상주 스크립트의
0/1/2 와 겹치지 않게 3 부터 쓴다. 0 이 아닌 종료는 stderr 에 `NABLA_SERVE_EXIT {json}` 한 줄을 남긴다(사용법 오류의 argparse 문장은
빼고) — 셸은 코드가 아니라 이 표지로 판정한다. uvicorn 은 lifespan 기동 실패에도 3(`STARTUP_FAILURE`)을 내므로 그것은 여기서 1 로 바꾼다.
"""
from __future__ import annotations

import argparse
import errno
import gc
import json
import os
import socket
import sys
import threading
import traceback
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Callable, Optional

EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_PORT = 3
EXIT_ROOT_IN_USE = 4
EXIT_ROOT_NEWER = 5          # 뿌리 표식이 이 판보다 새 판(D147)
MARKER = "NABLA_SERVE_EXIT"
LOCK_NAME = "server.lock"
STATE_NAME = "server.json"
LOCK_WAIT_SEC = 0.5
GRACEFUL_SEC = 5
#: serve 가 스스로 올리는 이름 — 셸이 넘긴 이름과 같이 표시해 자식 환경에서 벗긴다(`clean_env`).
OWN_NAMES = ("NABLA_ALLOWED_ORIGINS", "NABLA_API_BASE", "NABLA_INSTANCE_ID")
_UVICORN_STARTUP_FAILURE = 3
_STD_INPUT_HANDLE = -10
_ABOVE_NORMAL_PRIORITY_CLASS = 0x8000
#: 앱이 서비스를 시작하기 전에 온 연결이 기다리는 줄 - uvicorn 이 뒤에 자기 값으로 다시 부른다
_BACKLOG = 128


_DEFAULT_ROOT = Path(__file__).resolve().parents[1]


def root() -> Path:
    """`storage.root()` 와 같은 규칙. `backend.storage` 는 sqlalchemy 를 끌고 와서 바인드 전에 import 하지 않는다."""
    raw = os.environ.get("NABLA_ROOT")
    return Path(raw) if raw is not None else _DEFAULT_ROOT


def report(code: int, reason: str, **fields: Any) -> int:
    """셸이 읽는 한 줄 표지를 stderr 에 남기고 그 코드를 돌려준다. ASCII 로만 — 콘솔 코드 페이지가 무엇이든 깨지지 않게."""
    print(f"{MARKER} " + json.dumps({"code": code, "reason": reason, **fields}), file=sys.stderr, flush=True)
    return code


def read_state(path: Path) -> Optional[dict]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


#: 연결표를 못 읽었을 때(POSIX · API 실패 · 이중 스택 후보)의 찔러 보기 상한 - 루프백의 리스너는 커널 안에서 곧바로 받는다
PROBE_TIMEOUT = 0.05
_AF_INET, _AF_INET6 = 2, 23
_TCP_TABLE_BASIC_LISTENER, _TCP_TABLE_OWNER_PID_LISTENER = 0, 3
_ERROR_INSUFFICIENT_BUFFER = 122
_LOOPBACK_V4 = (0, 0x0100007F)                 # `0.0.0.0` · `127.0.0.1`(네트워크 바이트 순서를 그대로 읽은 DWORD)
_V6_ANY = bytes(16)
_V6_MAPPED = bytes(10) + b"\xff\xff"    # `::ffff:a.b.c.d` 의 앞 12바이트


def _tcp_table(family: int, table_class: int) -> Optional[bytes]:
    """`iphlpapi.GetExtendedTcpTable` 의 바이트 - 못 읽으면 None. 버퍼가 모자라면 그 사이 표가 자랐으므로 몇 번 다시 묻는다."""
    import ctypes
    from ctypes import wintypes

    try:
        fn = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    except (OSError, AttributeError):
        return None
    fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
    fn.restype = wintypes.DWORD
    size = wintypes.DWORD(0)
    fn(None, ctypes.byref(size), False, family, table_class, 0)
    for _ in range(4):
        buf = ctypes.create_string_buffer(max(int(size.value), 4))
        code = fn(buf, ctypes.byref(size), False, family, table_class, 0)
        if code == 0:
            return buf.raw
        if code != _ERROR_INSUFFICIENT_BUFFER:
            return None
    return None


def loopback_listener(port: int) -> Optional[bool]:
    """Windows 의 연결표로 `127.0.0.1:port` 에 닿는 리스너가 있는지 잰다(1ms 안쪽) - 있으면 True, 없으면 False, 모르면 None(POSIX · API 실패, 또는
    그 포트에 `[::]` · v4 매핑 IPv6 리스너가 있어 이중 스택인지 표만으로 가릴 수 없을 때 - 그때는 부른 쪽이 찔러 본다).
    IPv4 행(`MIB_TCPROW` 다섯 DWORD: 상태 · 지역 주소 · 지역 포트 · 원격 주소 · 원격 포트, 앞에 행 수 DWORD)의 포트는 네트워크 바이트 순서다.
    루프백 연결을 받는 것은 `0.0.0.0` 과 `127.0.0.1` 리스너뿐이다(`127.0.0.2` 같은 다른 루프백 주소는 받지 않는다)."""
    if os.name != "nt" or not 0 < port <= 65535:
        return None
    import struct

    table = _tcp_table(_AF_INET, _TCP_TABLE_BASIC_LISTENER)
    if table is None or len(table) < 4:
        return None
    count = struct.unpack_from("<I", table, 0)[0]
    if len(table) < 4 + 20 * count:
        return None
    for _state, addr, raw_port, _ra, _rp in struct.iter_unpack("<5I", table[4:4 + 20 * count]):
        if addr in _LOOPBACK_V4 and socket.ntohs(raw_port & 0xFFFF) == port:
            return True
    # `MIB_TCP6ROW_OWNER_PID` 56바이트: 지역 주소 16 · 범위 · 지역 포트 · 원격 주소 16 · 범위 · 원격 포트 · 상태 · PID
    table6 = _tcp_table(_AF_INET6, _TCP_TABLE_OWNER_PID_LISTENER)
    if table6 is None or len(table6) < 4:
        return None
    count6 = struct.unpack_from("<I", table6, 0)[0]
    if len(table6) < 4 + 56 * count6:
        return None
    for i in range(count6):
        base = 4 + 56 * i
        local = table6[base:base + 16]
        raw_port = struct.unpack_from("<I", table6, base + 20)[0]
        if socket.ntohs(raw_port & 0xFFFF) == port and (local == _V6_ANY or local[:12] == _V6_MAPPED):
            return None
    return False


def _someone_accepts(port: int) -> bool:
    """그 루프백 포트에서 누가 연결을 받는가. Windows 는 남이 `0.0.0.0:P` 를 쥐고 있어도 `127.0.0.1:P` 바인드를 허락하고, 그 뒤 루프백
    연결은 더 구체적인 바인딩(우리)이 가로챈다 — 바인드가 성공해도 남의 서버다. `SO_EXCLUSIVEADDRUSE` 는 이것을 막지만 직전 실행이 남긴
    TIME_WAIT 연결까지 막아, 업데이트 재기동마다 포트가 바뀔 수 있다(출처가 바뀌면 localStorage 가 빈다).
    Windows 는 연결표(`loopback_listener`)로 먼저 잰다 - 빈 포트에 찔러 보면 SYN 다시 보내기로 상한(전에는 0.5초)을 다 기다린다."""
    if port == 0:
        return False
    listening = loopback_listener(port)
    if listening is not None:
        return listening
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def bind(port: int) -> socket.socket:
    """루프백에 묶고 바로 듣는다 - 앱이 뜨는 동안 온 연결은 줄에서 기다렸다가 준비된 그 순간 답을 받는다. 묶기만 하면 거절되고, 거절된 연결을 Windows 는
    0.5초 간격으로만 다시 두드려 셸이 준비를 늦게 안다. `SO_REUSEADDR` 는 POSIX 만 — asyncio 의 기본값과 같다. Windows 에서 켜면
    남이 쥔 포트를 같이 묶을 수 있다. 묶기 전에 그 포트에서 누가 연결을 받는지 본다(`_someone_accepts`)."""
    if _someone_accepts(port):
        code = 10048 if os.name == "nt" else errno.EADDRINUSE
        raise OSError(code, f"something already accepts connections on 127.0.0.1:{port}")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(_BACKLOG)
    except OSError:
        sock.close()
        raise
    return sock


def detach_stdin() -> int:
    """표준 입력을 수명 신호 전용으로 떼어 낸다. 돌려주는 fd 는 상속되지 않는 사본이고, 프로세스의 표준 입력(fd 0 과 Windows
    표준 핸들)은 NUL 이 된다 — 그 뒤 띄우는 자식은 셸의 파이프가 아니라 NUL 을 받는다."""
    lifeline = os.dup(0)                       # PEP 446 — 상속되지 않는다
    null = os.open(os.devnull, os.O_RDONLY)
    try:
        os.dup2(null, 0)
    finally:
        os.close(null)
    if os.name == "nt":
        # `subprocess.Popen(stdin=None)` 은 fd 0 이 아니라 GetStdHandle(STD_INPUT_HANDLE) 을 넘긴다. UCRT 의 `_dup2` 도 콘솔
        # 앱에서는 표준 핸들을 바꾸지만 그것에 기대지 않는다.
        import ctypes
        import msvcrt
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
        k32.SetStdHandle.restype = wintypes.BOOL
        if not k32.SetStdHandle(_STD_INPUT_HANDLE, msvcrt.get_osfhandle(0)):
            raise ctypes.WinError(ctypes.get_last_error())
    return lifeline


def watch_lifeline(fd: int, on_eof: Callable[[], None]) -> threading.Thread:
    """사본을 EOF 까지 읽고(셸이 쓰는 바이트는 버린다) `on_eof` 를 한 번 부른다. 읽기 오류도 EOF 로 본다 — 셸이 사라졌다."""
    def run() -> None:
        try:
            while os.read(fd, 65536):
                pass
        except OSError:
            pass
        finally:
            on_eof()

    t = threading.Thread(target=run, name="nabla-serve-lifeline", daemon=True)
    t.start()
    return t


def publish_env(port: int, instance: Optional[str], shell_names: list[str]) -> None:
    """묶은 포트의 출처를 올리고, 셸이 넘긴 이름과 여기서 올린 이름을 Nabla 의 것으로 표시한다(자식 환경에서 벗긴다).

    창은 127.0.0.1 로 열지만 같은 PC 의 브라우저가 localhost 로 열어도 쓰기가 403 이 되지 않게 두 표기를 앞에 둔다. 이미 있던 값은
    뒤에 남긴다 — 개발자가 직접 띄우며 준 출처를 지우지 않는다(셸은 상속된 `NABLA_*` 를 벗기고 넘기므로 설치본에는 없다).
    """
    from backend import env as nabla_env

    origin = f"http://127.0.0.1:{port}"
    existing = [o.strip() for o in os.environ.get("NABLA_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    os.environ["NABLA_ALLOWED_ORIGINS"] = ",".join(dict.fromkeys([origin, f"http://localhost:{port}", *existing]))
    os.environ["NABLA_API_BASE"] = origin
    if instance:
        os.environ["NABLA_INSTANCE_ID"] = instance
    for name in (*shell_names, *OWN_NAMES):
        nabla_env.mark_nabla(name)
    # 셸이 넘긴 이름은 따로도 적는다 - 채팅 엔진의 관리 모드(D659)는 이 이름으로만 켜진다(데이터 뿌리의 `.env` 가 올린 이름은 여기 들지 않는다)
    from backend import chat_engine_supervisor

    chat_engine_supervisor.note_launcher_names(shell_names)


def write_state(path: Path, port: int, instance: Optional[str]) -> None:
    from backend import atomic_io, procinfo
    from backend.version import app_version

    atomic_io.write_json(path, {
        "pid": os.getpid(), "started": procinfo.self_started_at(), "port": port, "instance": instance,
        "version": app_version(), "exe": sys.executable, "platform": sys.platform, "root": str(path.parent),
    })


def remove_state(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass                      # 락을 놓으면 다음 소유자가 덮어쓴다


def raise_priority() -> None:
    """Windows 에서 이 서버를 보통보다 한 칸 앞에 둔다 - 에이전트의 빌드 · 시험이 CPU 를 다 써도 화면은 답을 받는다. 자식은 물려받지 않고 보통으로 뜬다"""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.SetPriorityClass(k32.GetCurrentProcess(), _ABOVE_NORMAL_PRIORITY_CLASS)      # 못 바꿔도 그대로 뜬다


def hurry() -> None:
    """이 프로세스가 통째로 서버일 때만 부른다(`__main__`). import 는 살아남을 것만 만들어서, 그동안의 쓰레기 수집은 훑기만 하고 거둘 것이 없다."""
    raise_priority()
    gc.disable()


def settle() -> None:
    """앱이 뜨면 쓰레기 수집을 다시 켠다. 그동안 만든 것(코드 · 클래스 · 라우트)은 끝까지 살므로 앞으로의 수집이 되풀이해 훑지 않게 떼어 놓는다."""
    if not gc.isenabled():
        gc.freeze()
        gc.enable()


def start_engine(stack: ExitStack, base: Path) -> None:
    """셸이 맡긴 채팅 엔진을 앱보다 먼저 띄운다. 그 밖의 판(개발 · 상주)의 내장 엔진은 앱의 lifespan 이 띄운다. 여기서나 앱의 import 에서 기동이 멈추면
    `stack` 이 엔진을 거둔다 - 떴으면 lifespan 종료가 먼저 거두고 이것은 할 일이 없다."""
    from backend import _winjob, chat_engine_supervisor

    if not chat_engine_supervisor.managed_requested():
        return
    _winjob.install()                       # 엔진의 파일을 맞대는 프로세스가 첫 자식이다 - 그것부터 이 서버와 함께 끝난다(D117)
    ready = threading.Event()
    stack.callback(chat_engine_supervisor.stop)
    chat_engine_supervisor.start(base, ground=ready)
    from backend import ground

    chat_engine_supervisor.preload()
    ground.prepare_early()
    ready.set()


def open_door(stack: ExitStack, sock: socket.socket, instance: Optional[str]) -> Any:
    """화면 묶음이 있는 판(설치본)이면 앱보다 먼저 답하는 문을 연다. 기동이 멈추면 `stack` 이 쥔 연결을 끊는다."""
    dist = os.environ.get("NABLA_UI_DIST")
    if not dist:
        return None
    from backend.front_door import FrontDoor
    from backend.version import app_version

    door = FrontDoor(sock, dist, instance, app_version())
    stack.callback(door.shut)
    door.open()
    return door


def make_server(config: Any, *, started: Callable[[], None] = lambda: None, door: Any = None) -> Any:
    """`started` 는 앱이 서비스를 시작한 뒤에 한 번 불린다. `door` 가 있으면 듣기 전에 닫고, 그 문이 쥐고 있던 연결을 이어받는다."""
    import asyncio

    import uvicorn

    class Server(uvicorn.Server):
        async def startup(self, sockets: Any = None) -> None:
            held = door.close() if door is not None else []
            try:
                await super().startup(sockets=sockets)
                while held and not self.should_exit:
                    await self.adopt(held.pop(0))
            finally:
                for conn in held:                # 앱이 서지 못했다
                    conn.close()
            started()

        async def adopt(self, conn: socket.socket) -> None:
            """이미 받아 둔 연결을 이 포트로 방금 온 연결과 똑같이 다룬다. 엿보기만 했으므로 요청은 첫 바이트부터 앱이 읽는다."""
            def protocol() -> Any:
                return config.http_protocol_class(config=config, server_state=self.server_state, app_state=self.lifespan.state)

            try:
                await asyncio.get_running_loop().connect_accepted_socket(protocol, conn)
            except OSError:                      # 기다리다 떠난 연결
                conn.close()

        def handle_exit(self, sig: int, frame: Any) -> None:  # noqa: ARG002
            """두 번째 신호도 정상 종료로만 받는다. uvicorn 의 기본은 SIGINT 두 번째에 `force_exit` 를 켜 lifespan 종료(도는 run 을
            `stopped` 로 닫는 곳)를 건너뛰고, 받은 신호를 끝난 뒤 다시 올려 종료 코드를 0 이 아니게 만든다. 오래 걸리면 셸의 감시가 끝낸다."""
            self.should_exit = True

    return Server(config)


def run(sock: socket.socket, lifeline: Optional[int], door: Any = None) -> int:
    # 쿠키는 포트를 가리지 않아, 로컬 앱을 여럿 쓰는 브라우저는 127.0.0.1 의 쿠키를 8KB 넘게 보낸다. HTTP 는 받는데 WebSocket 만 431 로 거절해
    # Chat 이 말없이 비었다 - 엔진(Node)이 받는 16KB 에 맞춘다. websockets 는 이 값을 import 때 읽는다
    os.environ.setdefault("WEBSOCKETS_MAX_LINE_LENGTH", "16384")
    from backend.main import app      # 출처 env 를 올린 뒤에 — http_guard 가 import 때 목록을 만든다

    import uvicorn

    # workers=1 — 없으면 uvicorn 이 사용자 env 의 `WEB_CONCURRENCY` 를 읽어 여러 worker 모드(Windows 에서는 하위 프로세스를 못 띄우는
    # selector 루프)로 가거나, 정수가 아니면 기동에서 죽는다.
    server = make_server(uvicorn.Config(app, lifespan="on", timeout_graceful_shutdown=GRACEFUL_SEC, workers=1), started=settle, door=door)
    if lifeline is not None:
        watch_lifeline(lifeline, lambda: setattr(server, "should_exit", True))
    try:
        server.run(sockets=[sock])
    except SystemExit as exc:
        if exc.code in (0, None):
            return 0
        # lifespan 기동 실패(uvicorn 의 3)를 포트 문제(우리 3)로 읽히지 않게 1 로 바꾼다
        reason = "startup_failed" if exc.code == _UVICORN_STARTUP_FAILURE else "failed"
        return report(EXIT_FAILED, reason, detail=str(exc.code))
    return 0


def _parse(argv: Optional[list[str]]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m backend.serve",
                                description="Nabla backend for the desktop shell (developer entry point).")
    p.add_argument("--port", type=int, required=True, help="loopback port to bind (0 picks a free one)")
    p.add_argument("--instance", default=None, help="instance id that /health echoes back")
    p.add_argument("--exit-on-stdin-eof", action="store_true", help="shut down gracefully when stdin closes")
    p.add_argument("--nabla-names", default="", help="comma-separated NABLA_* names the launcher set")
    args = p.parse_args(argv)
    if not 0 <= args.port <= 65535:
        p.error("--port must be between 0 and 65535")
    args.nabla_names = [n.strip() for n in args.nabla_names.split(",") if n.strip()]
    return args


def main(argv: Optional[list[str]] = None) -> int:
    args = _parse(argv)
    try:
        return _serve(args)
    except Exception as exc:  # noqa: BLE001 — import · 상태 파일 쓰기의 예외도 셸이 읽는 표지로(traceback 은 위에 남긴다)
        traceback.print_exc()
        return report(EXIT_FAILED, "failed", detail=f"{type(exc).__name__}: {exc}")


def _serve(args: argparse.Namespace) -> int:
    base = root()
    from backend import filelock

    with ExitStack() as stack:
        try:
            stack.enter_context(filelock.exclusive(base / LOCK_NAME, timeout=LOCK_WAIT_SEC))
        except TimeoutError:
            return report(EXIT_ROOT_IN_USE, "root_in_use", root=str(base), owner=read_state(base / STATE_NAME))
        from backend import bootstrap
        from backend.version import app_version

        newer = bootstrap.root_newer_than(base, app_version())
        if newer:
            # 새 판이 쓴 뿌리 — 옛 코드의 설정 저장은 새 키를 지우고 닫힌 스키마는 새 팀을 거절한다(마스터 플랜 4-8, D147)
            return report(EXIT_ROOT_NEWER, "root_newer", root=str(base), root_version=newer, app_version=app_version())
        try:
            sock = bind(args.port)
        except OSError as exc:
            return report(EXIT_PORT, "port_unavailable", port=args.port,
                          errno=getattr(exc, "winerror", None) or exc.errno, message=str(exc))
        stack.callback(sock.close)
        port = sock.getsockname()[1]
        lifeline = None
        if args.exit_on_stdin_eof:
            try:
                lifeline = detach_stdin()
            except OSError as exc:
                return report(EXIT_USAGE, "no_stdin", message=str(exc))
            # 사본은 닫지 않는다 — 감시 스레드가 그 위에서 읽기로 막혀 있을 수 있고(신호로 끝날 때), Windows 에서 읽기가 걸린
            # 동기 핸들을 다른 스레드가 닫으면 닫기가 같이 막힌다. 프로세스가 끝나며 OS 가 닫는다.
        publish_env(port, args.instance, args.nabla_names)
        state = base / STATE_NAME
        write_state(state, port, args.instance)
        stack.callback(remove_state, state)
        door = open_door(stack, sock, args.instance)
        start_engine(stack, base)
        return run(sock, lifeline, door)


if __name__ == "__main__":
    hurry()
    sys.exit(main())

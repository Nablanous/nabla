"""엔진 프로세스와 그 CDP 연결(D554) — 이 PC 에 깔린 Chrome · Edge 를 헤드리스로 띄우고 파이프로 몬다.

포트를 열지 않는다. `--remote-debugging-pipe` 는 부모가 물려준 파이프 두 개로만 CDP 를 주고받으므로, 같은 PC 의 다른 프로세스나 페이지가 붙을 문이 없다(메시지 경계는 NUL).
Windows 는 fd 번호를 넘길 수 없어 `--remote-debugging-io-pipes=<읽기 핸들>,<쓰기 핸들>` 로 핸들을 알린다(Chrome · Edge 156 실측). 물려줄 핸들은 `handle_list` 로
그 둘만이다 — 다른 상속 핸들(서버 소켓 · 로그)이 브라우저로 새지 않는다.

정상 종료는 `Browser.close` 다. Windows 에서는 파이프가 끊겨도 Chrome 은 끝나지 않아(2026-11-03 실측, Edge 는 끝난다) 서버가 죽으면
`_winjob` 의 kill-on-close Job 이 거둔다. Linux · macOS 에서 Chrome 159 는 파이프를 쥔 서버가 SIGKILL 로 죽으면 스스로 끝났다.
2026-12-29 실측에서 1초 뒤 시험 프로필을 쓰는 프로세스는 Linux 두 번 모두 0개, macOS 첫 회 4개, 둘째 회 0개였다. 5 · 15 · 30초 뒤에는 모두 0개였다(D554, #367).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import shlex
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

_log = logging.getLogger("nabla.web_engine")

BINARY_ENV = "NABLA_WEB_ENGINE_BINARY"
CALL_TIMEOUT_S = 20.0
CLOSE_WAIT_S = 4.0
READ_CHUNK = 1 << 16

# 첫 실행 창 · 동기화 · 확장 · 백그라운드 통신을 끈다 — 사람이 쓰는 칸의 엔진이 사람 몰래 하는 일을 줄인다. `--no-sandbox` 는 어떤 경우에도 넣지 않는다.
# 표지 `AutomationControlled` 를 끄는 것은 헤드리스 모드 때문에 사이트가 사람의 칸을 봇으로 막지 않게 하려는 것이다(D214 의 웹 내용 UA 와 같은 뜻).
_LAUNCH_FLAGS = (
    "--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
    "--disable-component-extensions-with-background-pages", "--disable-background-networking", "--disable-sync",
    "--disable-default-apps", "--disable-features=Translate,MediaRouter,OptimizationHints",
    "--disable-blink-features=AutomationControlled", "--hide-crash-restore-bubble",
)


class EngineUnavailable(RuntimeError):
    """엔진을 띄우지 못했다 — 코드는 `missing`(브라우저가 없다) · `profile`(프로필 폴더) · `start`(떴다가 답이 없다)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CdpError(RuntimeError):
    """브라우저가 명령을 거절했거나(`message`) 답하지 않았다."""


def _windows_candidates() -> list[str]:
    rows = []
    for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            rows.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    for env in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        base = os.environ.get(env)
        if base:
            rows.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    return rows


def find_browser() -> Optional[str]:
    """쓸 브라우저 실행 파일 — 지정 값이 있으면 그것만 본다(틀린 지정을 조용히 다른 브라우저로 바꾸지 않는다). Chrome 다음 Edge 다."""
    named = os.environ.get(BINARY_ENV)
    if named:
        return named if os.path.isfile(named) else None
    if sys.platform == "win32":
        return next((path for path in _windows_candidates() if os.path.isfile(path)), None)
    if sys.platform == "darwin":
        apps = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Chromium.app/Contents/MacOS/Chromium")
        return next((path for path in apps if os.path.isfile(path)), None)
    names = ("google-chrome", "google-chrome-stable", "microsoft-edge", "microsoft-edge-stable", "chromium", "chromium-browser")
    return next((found for name in names if (found := shutil.which(name))), None)


@dataclass
class Pipes:
    """부모 쪽 fd 둘과 자식에게 줄 것들."""
    read: int
    write: int
    child_read: int
    child_write: int


def _open_pipes() -> Pipes:
    child_read, write = os.pipe()
    read, child_write = os.pipe()
    return Pipes(read=read, write=write, child_read=child_read, child_write=child_write)


def _spawn_windows(exe: str, profile: Path, pipes: Pipes, env: dict[str, str]) -> subprocess.Popen:
    import msvcrt

    h_read = msvcrt.get_osfhandle(pipes.child_read)
    h_write = msvcrt.get_osfhandle(pipes.child_write)
    os.set_handle_inheritable(h_read, True)
    os.set_handle_inheritable(h_write, True)
    info = subprocess.STARTUPINFO()
    info.lpAttributeList = {"handle_list": [h_read, h_write]}
    argv = [exe, *_LAUNCH_FLAGS, f"--user-data-dir={profile}", "--remote-debugging-pipe",
            f"--remote-debugging-io-pipes={h_read},{h_write}", "about:blank"]
    return subprocess.Popen(argv, close_fds=True, startupinfo=info, creationflags=subprocess.CREATE_NO_WINDOW, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _spawn_posix(exe: str, profile: Path, pipes: Pipes, env: dict[str, str]) -> subprocess.Popen:
    # `--remote-debugging-pipe` 는 fd 3 · 4 를 읽는다. 셸이 그 번호로 옮긴 뒤 브라우저로 바뀐다(preexec 는 스레드가 있는 서버에서 쓰지 않는다).
    # Ubuntu · Debian 의 `/bin/sh`(dash)는 `3<&12` 처럼 두 자리 번호를 옮기지 못한다. 도는 서버의 파이프는 늘 두 자리라 `/dev/fd` 의 이름으로 연다
    argv = [exe, *_LAUNCH_FLAGS, f"--user-data-dir={profile}", "--remote-debugging-pipe", "about:blank"]
    script = f"exec {shlex.join(argv)} 3</dev/fd/{pipes.child_read} 4>/dev/fd/{pipes.child_write}"
    return subprocess.Popen(["/bin/sh", "-c", script], pass_fds=(pipes.child_read, pipes.child_write), env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


class PipeLink:
    """NUL 로 끊긴 JSON 을 파이프로 주고받는다. 읽기 · 쓰기는 각자의 스레드다 — 브라우저가 멈춰 파이프가 차도 이벤트 루프가 막히지 않는다."""

    def __init__(self, pipes: Pipes, on_message: Callable[[dict], None], on_closed: Callable[[], None]) -> None:
        self._read_fd = pipes.read
        self._write_fd = pipes.write
        self._on_message = on_message
        self._on_closed = on_closed
        self._outbox: "queue.SimpleQueue[Optional[bytes]]" = queue.SimpleQueue()
        threading.Thread(target=self._read_loop, name="web-engine-read", daemon=True).start()
        threading.Thread(target=self._write_loop, name="web-engine-write", daemon=True).start()

    def send(self, message: dict) -> None:
        self._outbox.put(json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\0")

    def close(self) -> None:
        self._outbox.put(None)

    def _read_loop(self) -> None:
        tail = b""
        try:
            while True:
                chunk = os.read(self._read_fd, READ_CHUNK)
                if not chunk:
                    break
                tail += chunk
                *whole, tail = tail.split(b"\0")
                for raw in whole:
                    try:
                        message = json.loads(raw)
                    except ValueError:
                        continue
                    self._on_message(message)
        except OSError:
            pass
        finally:
            try:
                os.close(self._read_fd)
            except OSError:
                pass
            self._on_closed()

    def _write_loop(self) -> None:
        try:
            while True:
                data = self._outbox.get()
                if data is None:
                    break
                view = memoryview(data)
                while view:
                    view = view[os.write(self._write_fd, view):]
        except OSError:
            pass
        finally:
            try:
                os.close(self._write_fd)
            except OSError:
                pass


class Cdp:
    """CDP 연결 하나 — 이벤트 루프 쪽 얼굴. `call` 은 답을 기다리고 `post` 는 보내기만 한다.

    입력은 `post` 로 보낸다: alert 가 뜨면 렌더러가 멈춰 `Input.*` 의 답이 대화상자를 닫을 때까지 오지 않는다(2026-11-03 실측) — 기다리면 줄이 막힌다."""

    def __init__(self, loop: asyncio.AbstractEventLoop, on_event: Callable[[str, dict, Optional[str]], Any],
                 on_closed: Callable[[], Any]) -> None:
        self._loop = loop
        self._on_event = on_event
        self._on_closed = on_closed
        self._next = 0
        self._waiting: dict[int, asyncio.Future] = {}
        self._link: Any = None
        self.closed = False

    def bind(self, link: Any) -> None:
        self._link = link

    def from_thread(self, message: dict) -> None:
        try:
            self._loop.call_soon_threadsafe(self._dispatch, message)
        except RuntimeError:
            pass                                            # 루프가 이미 닫혔다 — 서버가 내려가는 중

    def closed_from_thread(self) -> None:
        try:
            self._loop.call_soon_threadsafe(self._lost)
        except RuntimeError:
            pass

    def _lost(self) -> None:
        if self.closed:
            return
        self.closed = True
        for waiter in self._waiting.values():
            if not waiter.done():
                waiter.set_exception(CdpError("The browser engine closed"))
        self._waiting.clear()
        self._on_closed()

    def _dispatch(self, message: dict) -> None:
        ident = message.get("id")
        if ident is None:
            method = message.get("method")
            if isinstance(method, str):
                self._on_event(method, message.get("params") or {}, message.get("sessionId"))
            return
        waiter = self._waiting.pop(ident, None)
        if waiter is None or waiter.done():
            return
        if "error" in message:
            waiter.set_exception(CdpError(str((message["error"] or {}).get("message") or "CDP error")))
        else:
            waiter.set_result(message.get("result") or {})

    def _send(self, method: str, params: Optional[dict], session: Optional[str]) -> int:
        self._next += 1
        message: dict[str, Any] = {"id": self._next, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        self._link.send(message)
        return self._next

    def post(self, method: str, params: Optional[dict] = None, session: Optional[str] = None) -> None:
        if not self.closed:
            self._send(method, params, session)

    def request(self, method: str, params: Optional[dict] = None, session: Optional[str] = None) -> asyncio.Future:
        """지금 보내고 답의 Future 를 돌려준다. 파이프는 순서를 지키므로, 멈춘 대상에게 준비 명령을 보낸 뒤 답을 기다리지 않고 깨울 수 있다 —
        깨우기 전의 대상은 렌더러로 가는 명령에 답하지 않아, 답을 기다린 뒤에 깨우면 새 창이 영영 멈춘다(2026-11-03 실측)."""
        waiter: asyncio.Future = self._loop.create_future()
        if self.closed:
            waiter.set_exception(CdpError("The browser engine closed"))
            return waiter
        self._waiting[self._send(method, params, session)] = waiter
        return waiter

    async def call(self, method: str, params: Optional[dict] = None, session: Optional[str] = None,
                   timeout: float = CALL_TIMEOUT_S) -> dict:
        waiter = self.request(method, params, session)
        try:
            return await asyncio.wait_for(waiter, timeout)
        except asyncio.TimeoutError:
            raise CdpError(f"{method} did not answer") from None


@dataclass
class EngineProcess:
    cdp: Cdp
    close: Callable[[], Awaitable[None]]
    pid: Optional[int] = None
    extras: dict[str, Any] = field(default_factory=dict)


Launcher = Callable[[asyncio.AbstractEventLoop, Path, Callable, Callable], Awaitable[EngineProcess]]


async def launch(loop: asyncio.AbstractEventLoop, profile: Path, on_event: Callable, on_closed: Callable) -> EngineProcess:
    """브라우저를 띄우고 연결을 돌려준다. 환경은 `clean_env` 로 벗긴다 — 페이지와 브라우저에 Nabla 의 비밀이 갈 일이 없다."""
    from backend.executor.adapters.cli_common import clean_env

    exe = find_browser()
    if not exe:
        raise EngineUnavailable("missing")
    pipes = _open_pipes()
    spawn = _spawn_windows if sys.platform == "win32" else _spawn_posix
    try:
        proc = await asyncio.to_thread(spawn, exe, profile, pipes, clean_env())
    except OSError as exc:
        for fd in (pipes.read, pipes.write):
            os.close(fd)
        _log.warning("could not start the web engine (%s)", type(exc).__name__)
        raise EngineUnavailable("start") from None
    finally:
        for fd in (pipes.child_read, pipes.child_write):
            os.close(fd)
    cdp = Cdp(loop, on_event, on_closed)
    link = PipeLink(pipes, cdp.from_thread, cdp.closed_from_thread)
    cdp.bind(link)

    async def close() -> None:
        try:
            await cdp.call("Browser.close", timeout=CLOSE_WAIT_S)
        except CdpError:
            pass
        try:
            await asyncio.to_thread(proc.wait, CLOSE_WAIT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            await asyncio.to_thread(proc.wait)
        link.close()

    return EngineProcess(cdp=cdp, close=close, pid=proc.pid)

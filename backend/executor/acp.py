"""ACP(Agent Client Protocol) 클라이언트 — 에이전트 프로세스와 stdio 로 주고받는 JSON-RPC 2.0(D135).

한 줄이 메시지 하나다(UTF-8 JSON + 개행 — 공식 SDK 의 `ndJsonStream` 과 같은 틀). 세 가지가 오간다.

| 받는 것 | 모양 | 가는 곳 |
|---|---|---|
| 우리 요청의 응답 | `id` 가 우리 것이고 `result` 나 `error` 가 있다 | `request()` 가 기다리던 자리 |
| 에이전트의 알림 | `method` 만 있다(`session/update` …) | `on_notification(method, params)` |
| 에이전트의 요청 | `method` 와 `id` 가 있다(`session/request_permission` …) | `on_request(method, params)` 의 결과를 응답으로 보낸다 |

이 모듈은 프로토콜의 **틀**만 안다 — 세션·권한·모드 같은 뜻은 부르는 쪽(`adapters/acp_cli.py`)의 일이다.

⚠️ 에이전트가 보내는 요청의 `id` 는 0 부터 시작할 수 있다(kimi 2.1.1 실측). `id` 가 있는지는 키의 유무로 본다 — 참·거짓으로
보면 첫 승인 요청이 알림으로 읽혀 응답을 못 받고 에이전트가 영원히 기다린다.

프로세스는 `cli_common.run_cli` 와 같은 손잡이로 띄우고 거둔다(실행 파일 해석·`.cmd` shim 펴기·창 없음·호출 단위 Job Object).
`run_cli` 를 쓰지 못하는 이유는 하나다 — 그쪽은 stdin 을 한 번 쓰고 닫는다.
"""
from __future__ import annotations

import asyncio
import codecs
import json
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from backend import _winexec, hostpath, opencode_cli, proc_watch
from backend.executor.adapters import cli_common

#: 표준 오류 코드(공식 스키마의 `ErrorCode`)
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
AUTH_REQUIRED = -32000

#: stderr 는 진단용으로 꼬리만 든다(에이전트는 로그를 stderr 로 낸다 — hermes 는 한 번에 수십 KB)
STDERR_TAIL_CHARS = 8000
#: stdin 을 닫은 뒤 에이전트가 스스로 끝나기를 기다리는 시간(초). 실측한 넷은 1초 안에 끝났다
CLOSE_GRACE_S = 3.0
#: 에이전트가 보낸 요청(승인 등)에 답을 stdin 으로 써 넣는 상한(초) — 무응답 프로세스가 쓰기 잠금을 쥐지 못하게 한다
ANSWER_WRITE_TIMEOUT_S = 30.0

Notification = Callable[[str, dict], None]
Request = Callable[[str, dict], Awaitable[dict]]


class AcpError(Exception):
    """에이전트가 요청에 오류로 답했다(JSON-RPC `error`)."""

    def __init__(self, code: Any, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, str(message or ""), data

    def __str__(self) -> str:
        detail = f" — {self.data}" if isinstance(self.data, str) and self.data else ""
        return f"{self.message}{detail} (code {self.code})"


class AcpClosed(Exception):
    """에이전트 프로세스가 끝났거나 스트림이 닫혔다."""

    def __init__(self, returncode: Optional[int], stderr_tail: str = ""):
        super().__init__(f"the agent exited (code {returncode})")
        self.returncode, self.stderr_tail = returncode, stderr_tail


class AcpStartError(Exception):
    """에이전트를 띄우지 못했다(실행 파일 없음·명령줄 한도·못 펴는 shim)."""


class AcpConnection:
    """살아 있는 에이전트 프로세스 하나와의 연결. `open()` 으로 만들고 끝나면 반드시 `close()` 한다."""

    def __init__(self, proc: Any, tree: Any, *, on_notification: Optional[Notification] = None,
                 on_request: Optional[Request] = None):
        self._proc = proc
        self._tree = tree
        self._seen: Optional[proc_watch.Proc] = None         # 지켜보는 이(스웜)가 있을 때만(D850)
        self._on_notification = on_notification
        self._on_request = on_request
        self._pending: dict[int, asyncio.Future] = {}
        self._handlers: set[asyncio.Task] = set()
        self._next_id = 0
        self._write_lock = asyncio.Lock()
        self._stderr: list[str] = []
        self._stderr_chars = 0
        self._ended = False
        self._write_broken = False
        #: 연결이 끝나면 풀린다 — 응답이 아니라 알림을 기다리는 쪽(ACP v2 의 턴 끝)이 끊김을 알 길이다
        self.ended: asyncio.Future = asyncio.get_running_loop().create_future()
        self.not_json = 0                     # JSON 이 아닌 stdout 줄 수(에이전트가 배너를 stdout 에 찍는 경우)
        self._reader = asyncio.ensure_future(self._read_stdout())
        self._err_reader = asyncio.ensure_future(self._read_stderr())
        for task in (self._reader, self._err_reader):
            task.add_done_callback(cli_common._consume_outcome)

    # ── 띄우기 ───────────────────────────────────────────────────────
    @classmethod
    async def open(cls, argv: list[str], *, cwd: Path, env: dict[str, str],
                   on_notification: Optional[Notification] = None,
                   on_request: Optional[Request] = None) -> "AcpConnection":
        if not argv or not argv[0]:
            raise AcpStartError("no command to start")
        try:
            argv, env = await opencode_cli.launch_async(argv, env, cwd)              # 깔린 판의 말로 옮긴다. 격리를 지킬 수 없는 폴더면 여기서 멈춘다(D721)
            args = _winexec.resolve([hostpath.resolve_exe(argv[0]), *argv[1:]])
        except (ValueError, _winexec.UnsafeShimError) as exc:
            raise AcpStartError(str(exc)) from None
        problem = _winexec.command_line_problem(list(args))
        if problem:
            raise AcpStartError(problem)
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, creationflags=_winexec.NO_WINDOW)
        except OSError as exc:
            raise AcpStartError(f"could not start '{argv[0]}': {exc}") from None
        tree = _winexec.ProcessTree.attach(getattr(proc, "pid", None))
        made = cls(proc, tree, on_notification=on_notification, on_request=on_request)
        made._seen = proc_watch.begin(getattr(proc, "pid", None), tree)
        return made

    # ── 읽기 ─────────────────────────────────────────────────────────
    async def _read_stdout(self) -> None:
        """줄을 읽어 나눈다. `readline()` 을 쓰지 않는다 — 도구 결과가 실린 한 줄이 기본 한도(64KB)를 넘는다."""
        buf = bytearray()
        try:
            while True:
                chunk = await self._proc.stdout.read(65536)
                if not chunk:
                    break
                if self._seen is not None:
                    self._seen.spoke()
                buf += chunk
                while True:
                    cut = buf.find(b"\n")
                    if cut < 0:
                        break
                    line = bytes(buf[:cut])
                    del buf[:cut + 1]
                    self._dispatch(line)
            if buf.strip():
                self._dispatch(bytes(buf))
        finally:
            self._end()

    async def _read_stderr(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            chunk = await self._proc.stderr.read(65536)
            text = decoder.decode(chunk, final=not chunk)
            if text:
                self._stderr.append(text)
                self._stderr_chars += len(text)
                while self._stderr_chars > 2 * STDERR_TAIL_CHARS and len(self._stderr) > 1:
                    self._stderr_chars -= len(self._stderr.pop(0))
            if not chunk:
                return

    def _dispatch(self, line: bytes) -> None:
        text = line.decode("utf-8", errors="replace").strip()
        if not text:
            return
        try:
            message = json.loads(text)
        except ValueError:
            self.not_json += 1
            return
        if not isinstance(message, dict):
            return
        method = message.get("method")
        if isinstance(method, str):
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            if "id" in message:                          # 에이전트의 요청 — id 는 0 일 수 있다
                task = asyncio.ensure_future(self._answer(message["id"], method, params))
                self._handlers.add(task)
                task.add_done_callback(self._handlers.discard)
                task.add_done_callback(cli_common._consume_outcome)
            elif self._on_notification is not None:
                try:
                    self._on_notification(method, params)
                except Exception:  # noqa: BLE001 — 알림 처리의 오류가 읽기를 끊으면 응답까지 잃는다
                    pass
            return
        if "id" in message and ("result" in message or "error" in message):
            waiter = self._pending.pop(message["id"], None) if isinstance(message["id"], int) else None
            if waiter is None or waiter.done():
                return
            if "error" in message:
                err = message["error"] if isinstance(message["error"], dict) else {}
                waiter.set_exception(AcpError(err.get("code"), err.get("message") or "error", err.get("data")))
            else:
                result = message["result"]
                waiter.set_result(result if isinstance(result, dict) else {})

    async def _answer(self, request_id: Any, method: str, params: dict) -> None:
        if self._on_request is None:
            body: dict[str, Any] = {"error": {"code": METHOD_NOT_FOUND, "message": f"Method not found: {method}"}}
        else:
            try:
                body = {"result": await self._on_request(method, params)}
            except AcpError as exc:
                body = {"error": {"code": exc.code, "message": exc.message}}
            except Exception as exc:  # noqa: BLE001 — 우리 쪽 오류를 에이전트에 말해야 에이전트가 기다리지 않는다
                body = {"error": {"code": INTERNAL_ERROR, "message": f"{type(exc).__name__}: {exc}"}}
        try:
            await self._send({"jsonrpc": "2.0", "id": request_id, **body}, timeout=ANSWER_WRITE_TIMEOUT_S)
        except (AcpClosed, OSError, asyncio.TimeoutError):
            pass

    def _end(self) -> None:
        if self._ended:
            return
        self._ended = True
        if not self.ended.done():
            self.ended.set_result(None)
        closed = AcpClosed(self._proc.returncode, self.stderr_tail)
        for waiter in self._pending.values():
            if not waiter.done():
                waiter.set_exception(closed)
        self._pending.clear()

    # ── 쓰기 ─────────────────────────────────────────────────────────
    def _stdin_closed(self) -> bool:
        stdin = self._proc.stdin
        if self._ended or self._write_broken or stdin is None:
            return True
        is_closing = getattr(stdin, "is_closing", None)
        return bool(is_closing()) if callable(is_closing) else False

    def _drop_waiter(self, waiter: asyncio.Future) -> None:
        for rid, pending in list(self._pending.items()):
            if pending is waiter:
                self._pending.pop(rid, None)
                break

    async def _send(self, message: dict[str, Any], *, timeout: Optional[float] = None) -> None:
        if self._stdin_closed():
            raise AcpClosed(self._proc.returncode, self.stderr_tail)
        if timeout is not None and timeout <= 0:
            raise asyncio.TimeoutError()
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")

        async def _write() -> None:
            async with self._write_lock:
                if self._stdin_closed():
                    raise AcpClosed(self._proc.returncode, self.stderr_tail)
                written = False
                try:
                    self._proc.stdin.write(data)
                    written = True
                    await self._proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    self._write_broken = True
                    raise AcpClosed(self._proc.returncode, self.stderr_tail) from None
                except BaseException:
                    # `write()` 뒤 `drain()` 이 타임아웃·취소로 끊기면 파이프에 반쪽 메시지가 남을 수 있다.
                    # 이후 쓰기가 프레임을 섞거나 다시 멈추지 않게 쓰기 경로를 끊긴 것으로 표시한다.
                    if written:
                        self._write_broken = True
                    raise

        if timeout is None:
            await _write()
        else:
            await asyncio.wait_for(_write(), timeout=timeout)

    async def start(self, method: str, params: dict[str, Any], *,
                    timeout: Optional[float] = None) -> "asyncio.Future[dict[str, Any]]":
        """요청을 보내고 응답을 기다리는 퓨처를 돌려준다 — 기다리다 포기한 뒤에도(타임아웃) 응답을 받을 수 있게.
        결과는 응답의 `result`, 오류 응답은 `AcpError`, 끊김은 `AcpClosed`, 송신 시간 초과는 `asyncio.TimeoutError` 다."""
        if timeout is not None and timeout <= 0:
            raise asyncio.TimeoutError()
        self._next_id += 1
        rid = self._next_id
        waiter: asyncio.Future = asyncio.get_running_loop().create_future()
        waiter.add_done_callback(cli_common._consume_outcome)
        self._pending[rid] = waiter
        try:
            await self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, timeout=timeout)
        except BaseException:
            self._pending.pop(rid, None)
            raise
        return waiter

    async def request(self, method: str, params: dict[str, Any], *, timeout: Optional[float] = None) -> dict[str, Any]:
        """요청을 보내고 응답의 `result` 를 돌려준다. 오류 응답은 `AcpError`, 끊김은 `AcpClosed`,
        시간 초과는 `asyncio.TimeoutError`(송신 `stdin.drain()` 과 응답 대기를 합쳐 잰다). `timeout=None` 은 끝날 때까지다."""
        if timeout is None:
            waiter = await self.start(method, params)
            finished, _ = await asyncio.wait({waiter})
            return waiter.result()
        if timeout <= 0:
            raise asyncio.TimeoutError()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        waiter = await asyncio.wait_for(self.start(method, params), timeout=timeout)
        remaining = deadline - loop.time()
        if remaining <= 0:
            if waiter.done():
                return waiter.result()
            self._drop_waiter(waiter)
            raise asyncio.TimeoutError()
        finished, _ = await asyncio.wait({waiter}, timeout=remaining)
        if not finished:
            self._drop_waiter(waiter)
            raise asyncio.TimeoutError()
        return waiter.result()

    async def notify(self, method: str, params: dict[str, Any], *, timeout: Optional[float] = None) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, "params": params}, timeout=timeout)

    # ── 거두기 ───────────────────────────────────────────────────────
    @property
    def write_broken(self) -> bool:
        return self._write_broken

    @property
    def stderr_tail(self) -> str:
        return "".join(self._stderr)[-STDERR_TAIL_CHARS:]

    @property
    def returncode(self) -> Optional[int]:
        return self._proc.returncode

    async def settled(self, grace: float = 1.0) -> Optional[int]:
        """스트림이 닫힌 뒤 종료 코드와 stderr 의 끝이 도착하기를 잠깐 기다린다 — stdout 의 EOF 가 종료 통지보다 먼저 온다.
        그래서 끊김을 알았을 때의 `returncode` 는 대개 아직 None 이다."""
        deadline = asyncio.get_running_loop().time() + grace
        while asyncio.get_running_loop().time() < deadline:
            if self._proc.returncode is not None and self._err_reader.done():
                break
            await asyncio.sleep(0.02)
        return self._proc.returncode

    async def close(self, *, kill: bool = False) -> Optional[int]:
        """연결을 닫고 프로세스를 거둔다. 몇 번 불려도 안전하다.

        보통은 stdin 을 닫으면 에이전트가 스스로 끝난다(자기가 띄운 MCP 서버도 같이 닫는다). `CLOSE_GRACE_S` 안에 안 끝나거나
        `kill` 이면 트리째 끝낸다 — 타임아웃·정지로 끊긴 호출의 후손은 그 호출의 것이다(`cli_common._reap` 과 같은 규칙).
        """
        proc = self._proc
        force_kill = kill or self._write_broken
        try:
            if proc.stdin is not None:
                if force_kill:
                    transport = getattr(proc.stdin, "transport", None)
                    if transport is not None and hasattr(transport, "abort"):
                        transport.abort()
                if not proc.stdin.is_closing():
                    proc.stdin.close()
        except (OSError, RuntimeError):
            pass
        try:
            if not force_kill:
                # 종료는 returncode 로 본다 — `proc.wait()` 은 파이프가 닫혀야 끝나서(py3.12) 파이프를 쥔 후손 앞에서 멈춘다
                deadline = asyncio.get_running_loop().time() + CLOSE_GRACE_S
                while proc.returncode is None and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.05)
            if force_kill or proc.returncode is None:
                await cli_common._reap(proc, self._tree)
        finally:
            for task in (self._reader, self._err_reader, *self._handlers):
                if not task.done():
                    task.cancel()
            pending = [t for t in (self._reader, self._err_reader, *self._handlers) if not t.done()]
            if pending:
                await asyncio.wait(pending, timeout=1.0)
            self._end()
            cli_common._close_transport(proc)
            if self._seen is not None:
                self._seen.end()
                self._seen = None
            if self._tree is not None:
                self._tree.close()
                self._tree = None
        return proc.returncode

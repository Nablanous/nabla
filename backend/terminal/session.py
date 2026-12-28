"""유사 터미널 하나 — 스폰 · 링버퍼 · 구독 · 리사이즈 · 회수 (D107).

## 호스트마다 다른 것은 **한 겹**뿐이다

Windows 는 ConPTY(`pywinpty`), POSIX 는 표준 `pty` 다. 그 차이를 `_WinPty`/`_PosixPty` 두
어댑터가 흡수하고 위층은 같은 다섯 가지만 쓴다 — `read` · `write` · `setwinsize` ·
`isalive` · `terminate`. 층을 안 가르면 조건문이 세션 코드 전체에 퍼진다.

## ⚠️ 셸을 거치지 않는다

`argv` **배열**로만 띄운다. 문자열을 받아 쪼개면 셸 인용 규칙이 되살아나 주입면이
된다(D62 가 argv 에서 세운 규칙 그대로). 명령 이름은 `hostpath.resolve_exe` 를 지난다 —
Windows 에서 npm 으로 깐 CLI 는 확장자 없는 셸 스크립트와 `.cmd` 가 나란히 있다.

## ⚠️ 환경은 `clean_env()` 다

이 층이 띄우는 것은 대개 **권한 우회 플래그로 도는 에이전트**다(Orca 표의 `yolo`).
`.env` 의 API 키가 그 환경에 들어가면 안 된다 — `cli_common.clean_env()` 가 `*_API_KEY` 와
모델 제어 변수를 벗긴다. 어댑터가 쓰는 것과 **같은 함수**를 쓴다: 두 벌이면 갈라지고,
갈라진 쪽이 느슨한 쪽이 된다.

## ⚠️ 회수가 이 설계에서 가장 흔한 사고다

터미널은 살아 있는 프로세스다. run 이 끝나거나 정지됐는데 남아 있으면 고아가 되고,
그 고아는 모델을 계속 부를 수 있다. `close()` 는 `cli_common._reap` 과 같은 규약이다 —
terminate → 짧게 기다림 → kill. 그리고 레지스트리가 **전량 회수**를 낸다.
"""
from __future__ import annotations

import asyncio
import json
import codecs
import errno
import logging
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import Future
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from backend import api_errors, atomic_io, hostpath, safepath

log = logging.getLogger("nabla.terminal")

IS_WINDOWS = sys.platform == "win32"

# 링버퍼 상한(문자). xterm.js 가 다시 붙었을 때 되감아 줄 분량이다.
# 줄이 아니라 문자로 재는 이유: TUI 는 한 줄이 화면 폭만큼 길고 재그리기가 잦아서
# 줄 수로는 메모리가 안 잡힌다.
BUFFER_CHARS = 400_000

DEFAULT_COLS = 120
DEFAULT_ROWS = 32
MAX_COLS = 1000
MAX_ROWS = 500

# 회수 유예. `cli_common._reap` 과 같은 값을 쓴다.
REAP_GRACE = 3.0

# 로그인 세션(D474)의 수명 — 사람이 직접 입력하는 자격 흐름이라 일반 터미널의 설정 기반 유휴 회수와 따로 거둔다.
# 뷰어가 이만큼 없으면 닫는다: 패널을 닫지 못하고 사라진 탭이 로그인 프로세스를 붙잡지 않게.
LOGIN_DETACH_TTL = 60.0
# 프로세스가 끝난 뒤 화면 조각을 이만큼만 둔다 — 끝난 직후에 붙는 뒤늦은 뷰어(빨리 죽는 명령)가 출력은 볼 수 있어야 한다.
# 붙어 있던 뷰어는 끝 표지를 받자마자 패널이 먼저 DELETE 를 부르므로 보통은 이보다 일찍 비워진다.
LOGIN_EXIT_KEEP = 30.0
# 로그인 CLI 가 끝났는지 보는 간격, 그리고 끝난 뒤 마지막 화면 조각(실패 문장)이 버퍼에 닿기를 기다리는 시간 — 그 뒤에 막힌 읽기를 푼다(`_watch_login`)
LOGIN_WATCH_INTERVAL = 0.05
LOGIN_DRAIN = 0.25


class SessionError(RuntimeError):
    """호출측이 400/404 로 매핑한다."""


class SystemBusy(SessionError):
    """이 PC 가 바빠 새 터미널을 열지 않는다(D568) — 호출측이 429 로 매핑한다."""


# ── 호스트 어댑터 ─────────────────────────────────────────────────────
class _WinPty:
    """ConPTY (`pywinpty`). `read()` 는 블로킹이라 읽기 스레드가 부른다."""

    def __init__(self, argv: list[str], cwd: str, env: dict[str, str],
                 cols: int, rows: int):
        from winpty import PtyProcess          # 지연 — POSIX 에서는 없는 모듈이다

        self._p = PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=(rows, cols))

    def read(self, size: int = 4096) -> str:
        return self._p.read(size)

    def write(self, data: str) -> None:
        self._p.write(data)

    def setwinsize(self, rows: int, cols: int) -> None:
        self._p.setwinsize(rows, cols)

    def isalive(self) -> bool:
        return bool(self._p.isalive())

    @property
    def exitstatus(self) -> Optional[int]:
        """끝난 프로세스의 종료 코드 - 아직 돌면 None. 래퍼에 이 속성이 없어 `_pump` 의 `hasattr` 가 늘 거짓이었고 종료 코드가 한 번도 안 나왔다."""
        return self._p.exitstatus

    def terminate(self, force: bool = False) -> None:
        self._p.terminate(force)

    def stop_reading(self) -> None:
        """막힌 `read()` 를 곧바로 EOF 로 끝낸다. pywinpty 는 자식이 끝나도 EOF 를 5초 늦게 낸다(2026-10-30 실측, pywinpty 3.0.5) —
        `cancel_io` 는 그 자리에서 낸다."""
        try:
            self._p.pty.cancel_io()
        except Exception:                       # noqa: BLE001 — 이미 닫힌 PTY 면 할 일이 없다
            pass

    @property
    def pid(self) -> Optional[int]:
        return getattr(self._p, "pid", None)


class _PosixPty:
    """표준 `pty` — 의존성을 늘리지 않는다.

    `openpty()` 로 만든 슬레이브를 자식의 stdio 셋에 붙이고 마스터를 우리가 읽는다.
    `start_new_session=True` 로 자식을 **자기 세션의 리더**로 만든다 — 그래야 TUI 가
    제어 터미널을 갖고, 우리가 죽일 때 프로세스 그룹째 갈 수 있다.
    """

    def __init__(self, argv: list[str], cwd: str, env: dict[str, str],
                 cols: int, rows: int):
        import pty

        self._fd_lock = threading.Lock()
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._master, slave = pty.openpty()
        try:
            os.set_blocking(self._master, False)
            self.setwinsize(rows, cols)
            self._proc = subprocess.Popen(
                argv, cwd=cwd, env=env,
                stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True, close_fds=True)
        except BaseException:
            self.close()
            raise
        finally:
            os.close(slave)

    def close(self) -> None:
        with self._fd_lock:
            if self._master >= 0:
                fd, self._master = self._master, -1
                os.close(fd)

    def _io(self, operation, *, writing=False):
        import select

        # 닫힌 번호가 다른 세션에 재할당될 수 있다. 실제 입출력만 잠그고 준비 대기는 락 밖에서 한다.
        poller = select.poll()
        while True:
            with self._fd_lock:
                if self._master < 0:
                    raise EOFError
                try:
                    return operation(self._master)
                except BlockingIOError:
                    poller.register(self._master, select.POLLOUT if writing else select.POLLIN)
            poller.poll(500)

    def read(self, size: int = 4096) -> str:
        while True:
            try:
                data = self._io(lambda fd: os.read(fd, size))
            except OSError as exc:
                if exc.errno != errno.EIO:     # Linux 는 슬레이브 종료를 EIO 로 알린다
                    raise
                data = b""
            text = self._decoder.decode(data, final=not data)
            if text:
                return text
            if not data:
                raise EOFError

    def write(self, data: str) -> None:
        pending = memoryview(data.encode("utf-8"))
        while pending:
            written = self._io(lambda fd: os.write(fd, pending), writing=True)
            if written <= 0:
                raise BrokenPipeError("Terminal input stopped.")
            pending = pending[written:]

    def setwinsize(self, rows: int, cols: int) -> None:
        import fcntl
        import struct
        import termios

        with self._fd_lock:
            if self._master >= 0:
                fcntl.ioctl(self._master, termios.TIOCSWINSZ,
                            struct.pack("HHHH", rows, cols, 0, 0))

    def isalive(self) -> bool:
        return self._proc.poll() is None

    @property
    def exitstatus(self) -> Optional[int]:
        """끝난 프로세스의 종료 코드(신호로 죽었으면 음수) - 아직 돌면 None. `_WinPty` 가 쓰는 pywinpty 의 같은 이름 속성과 맞춘다."""
        return self._proc.poll()

    def terminate(self, force: bool = False) -> None:
        import signal

        if self._proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(self._proc.pid),
                      signal.SIGKILL if force else signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass

    def stop_reading(self) -> None:
        self.close()

    @property
    def pid(self) -> Optional[int]:
        return self._proc.pid


def _spawn(argv: list[str], cwd: str, env: dict[str, str], cols: int, rows: int):
    return (_WinPty if IS_WINDOWS else _PosixPty)(argv, cwd, env, cols, rows)


def _started(argv: list[str]) -> list[str]:
    """이 인자로 실제로 뜨는 명령 - 찾은 실행 파일과 편 shim 이다. 펴지 못해 인자가 잘릴 shim 이면 `SessionError` 다.

    Windows 의 npm `.cmd` shim(codex·grok·opencode)은 cmd.exe 를 거치고, cmd.exe 는 줄바꿈 인자를 첫 줄에서 자른다 —
    실팀 3회차(2026-09-07)에서 codex 가 프롬프트의 첫 줄 `## 역할 (Role)` 만 받았다. headless 어댑터와 같은 규칙으로
    `[node, 스크립트, …]` 로 편다(`_winexec.resolve`). 못 펴는 shim 에 줄바꿈 인자를 넣는 것은 조용한 잘림이라 거절한다."""
    resolved = [hostpath.resolve_exe(argv[0]), *argv[1:]]
    try:
        from backend import _winexec

        return _winexec.resolve(resolved)
    except ImportError:
        return resolved
    except Exception as e:  # noqa: BLE001 — UnsafeShimError: 잘릴 인자를 그대로 보내지 않는다
        log.warning("terminal launch rejected (%s): %s", type(e).__name__, api_errors.redact_log_text(str(e)))
        raise SessionError("Could not start terminal.") from e


def command_line_problem(argv: list[str]) -> Optional[str]:
    """이 인자가 터미널의 명령줄에 들어가지 않으면 그 까닭, 들어가면 None. 실제로 뜨는 명령으로 재고, 터미널이 프로그램 뒤에 하나 더 넣는 빈칸을
    남긴다(pywinpty 3.1.2, 2026-12-29 실측 - 32,765자는 뜨고 32,766자는 못 뜬다). 펴지 못하는 shim 은 길이의 문제가 아니라 None 이다."""
    from backend import _winexec

    try:
        return _winexec.command_line_problem(_started(argv), spare=1)
    except SessionError:
        return None


# ── 세션 ──────────────────────────────────────────────────────────────
class TerminalSession:
    """살아 있는 유사 터미널 하나.

    출력은 **밀어 준다**(구독자 큐). 폴링으로 두면 "지금 새 글자가 있나"를 계속 물어야
    하고, 그 물음의 주기가 곧 화면의 지연이 된다.
    """

    def __init__(self, argv: list[str], *, cwd: Path,
                 env: Optional[dict[str, str]] = None,
                 cols: int = DEFAULT_COLS, rows: int = DEFAULT_ROWS,
                 label: str = "", agent_id: Optional[str] = None,
                 loop: Optional[asyncio.AbstractEventLoop] = None,
                 run_id: Optional[str] = None, node_id: Optional[str] = None,
                 session_id: Optional[str] = None, owns_cwd: bool = False,
                 login: Optional[str] = None, opened_by: Optional[str] = None,
                 task_id: Optional[str] = None, project_key: Optional[str] = None,
                 data_root: Optional[Path] = None, transcript: Optional[Path] = None,
                 keep_exited: float = 0.0, keep_background: bool = False,
                 login_watch: Any = None, sign_in: Optional[dict[str, Any]] = None,
                 on_login_finished: Optional[Callable[[], None]] = None):
        if not argv:
            log.warning("terminal launch rejected: empty argv")
            raise SessionError("Could not start terminal.")
        from backend.executor.adapters.cli_common import clean_env

        # 러너(`PtySession`)는 id 를 **띄우기 전에** 정해 넘긴다(S9) — 훅 argv 와 `NABLA_TERMINAL_ID` 가 같은 id 를
        # 들어야 하기 때문이다. 사람이 연 세션은 여기서 만든다.
        self.id = str(session_id) if session_id else uuid.uuid4().hex[:12]
        self.argv = _started(argv)
        self.cwd = Path(cwd)
        # 이 세션이 만든 스크래치 cwd 면 닫힐 때 지운다(`open_session(cwd=None)`). 호출자가 준 cwd(사용자 폴더·러너의
        # 노드 스크래치)는 절대 지우지 않는다.
        self._owns_cwd = bool(owns_cwd)
        self.env = env if env is not None else clean_env()
        # 새 키는 env 로만 준다. API·info·argv 에는 내보내지 않는다.
        self.hook_key = secrets.token_urlsafe(32)
        self.env = {**self.env, "NABLA_TERMINAL_HOOK_KEY": self.hook_key}
        from backend.terminal.feedback import FeedbackInbox
        from backend.answer_source import family_of_command

        # Codex Stop은 새 사용자 턴을 만든다. rollout 경계를 실측하기 전에는 자동 이음을 하지 않는다.
        self.feedback = FeedbackInbox(stop_continuations=family_of_command(str(argv[0])) != "codex")
        self.env.pop("NABLA_API_TOKEN", None)
        self.cols, self.rows = min(MAX_COLS, max(20, int(cols))), min(MAX_ROWS, max(5, int(rows)))
        self.label = label or argv[0]
        self.agent_id = agent_id
        # 러너가 연 세션의 꼬리표(S3, 2026-09-04) — 화면이 "이 run 의 이 노드" 로 세션을
        # 고른다. 같은 에이전트가 두 노드에 있으면 agent_id 만으로는 못 가른다. 사람이 Agents 탭에서
        # 연 세션은 둘 다 None 이다.
        self.run_id = run_id
        self.node_id = node_id
        # 이 세션에 턴을 보낸 노드들 — 첫 칸은 꼬리표의 노드다. `session_scope: run` 이면 같은 에이전트의 다음 노드가 이 세션을 이어 쓰므로
        # 러너가 턴마다 그 노드를 붙인다(`bind_node`). 화면은 이 목록으로 노드에 세션을 고르고, 닫힐 때 기록 옆 파일의 `nodes` 로 남는다.
        self.node_ids: list[str] = [str(node_id)] if run_id and node_id else []
        # 경로만 받는다 — 터미널 층은 run 저장소의 위치를 알지 않는다. 사람 · 로그인 화면에는 기록 경로가 있어도 쓰지 않는다.
        self.transcript = Path(transcript) if transcript is not None and run_id and not login else None
        self.held = False
        self.orphan_since: Optional[float] = None
        self.close_reason: Optional[str] = None
        # 훅이 알려 준 턴 상태 — `working`(프롬프트 제출) · `waiting`(답 끝) · None(신호 없음).
        # 없으면 화면은 D107 의 침묵 논리곱(출력 없음 AND 살아 있음)으로 추정한다.
        self.turn: Optional[str] = None
        self.turn_at: Optional[float] = None
        self.started_at = time.time()
        # 마지막으로 출력이 있었던 시각 — 유휴 감지가 읽는다(backend/terminal/idle.py).
        self.last_output_at = self.started_at
        # 마지막으로 **보이는 글자**가 온 시각(S9). ConPTY 는 뜨자마자 커서·화면 지우기 시퀀스를 몇 바이트 내므로
        # `last_output_at` 은 "TUI 가 무언가 그렸다" 의 증거가 못 된다 — `wait_idle(since=)` 의 부팅 가드가 이것을 본다.
        self.last_text_at = self.started_at
        # 마지막으로 뷰어가 떨어진 시각(감사 S-13) — 로그인 세션의 회수(`registry.reap_login`)와 보는 사람 없이 끝난 터미널의 회수(`finished_unwatched`)가 읽는다.
        self.detached_at = self.started_at
        self.exit_note: Optional[str] = None
        # 프로세스가 끝난 시각 — 읽기 스레드가 끝 표지를 보내기 직전에 적는다. 로그인 세션의 보관 기한(`LOGIN_EXIT_KEEP`)이 읽는다.
        self.exited_at: Optional[float] = None
        self.exitstatus: Optional[int] = None
        # 이 세션이 어느 에이전트의 **로그인**인가(D474) — 에이전트 id 를 담는 표지이고 거짓이면 일반 세션이다. 켜지면 (1) 직접 연결한
        # 로컬 UI 만 보고(`terminal/api.py` 의 `login_denied` — 아니면 "없는 세션"과 같은 답) (2) 화면은 WS 로만 나가며 GET 응답에
        # 싣지 않고 (3) 닫으면 화면 조각을 비우고 (4) 아래 짧은 수명으로 거둔다. `agent_id` 는 일부러 비워 둔다 — 화면의
        # `matchNodeTerminalSession` 이 `agent_id` 로 세션을 폴백 매칭해, 같은 에이전트의 PTY 노드 pane 에 로그인 화면이 붙지 않게.
        self.login: Optional[str] = str(login) if login else None
        # 로그인 카드(D640) — 화면 조각에서 승인 페이지 · 장치 코드를 찾는 것(`agent_login.PromptWatcher`)과 그것이 찾은 `{url, code, paste, rejected}`. 찾은 것은
        # 짧게 사는 승인 비밀이라 이 객체의 메모리에만 있고 WS 의 `auth_prompt` 사건으로만 나간다(`info()` 에는 없다). 닫히면 버린다.
        # `sign_in` 은 카드의 모양(벤더 표의 사실, 비밀 아님)이라 `info()` 에 싣는다. 로그인 세션이 아니면 셋 다 None 이다.
        self._login_watch: Any = login_watch if self.login else None
        self._on_login_finished = on_login_finished if self.login else None
        self.auth_prompt: Optional[dict[str, Any]] = None
        self.sign_in: Optional[dict[str, Any]] = dict(sign_in) if self.login and sign_in else None
        # 보는 사람 없이 살 수 있는 초 - 본인의 다른 기기가 보는 로그인(D883)은 붙어 있지 않고 되묻기만 해서 더 길다(`away_sign_ins`)
        self.login_detach_ttl = LOGIN_DETACH_TTL
        # 이 세션을 연 **연결**의 id(D491) - 연결 열쇠 · MCP 가 연 터미널의 표지다. 사람이 연 세션 · 러너의 PTY · 로그인은 None 이다. 두 가지에 쓴다: (1) 연결은 자기가 연 세션만 보고
        # 만진다(`terminal/api.py` 의 소유 검사 - 다른 세션은 없는 세션과 같은 404) (2) 화면이 "이 터미널은 어느 연결이 열었나" 를 사람에게 보인다(사이드바 Terminals).
        self.opened_by: Optional[str] = str(opened_by) if opened_by else None
        # 끝난 뒤 화면 · 종료 코드를 대장에 남겨 둘 시간(초) - 0 이면 지금까지처럼 끝나는 대로 `reap_dead` 가 거둔다. 설치 · 갱신 창(D519)이 준다:
        # 스트림이 끊긴 사이에 끝난 명령의 출력과 종료 코드를 그 창의 Reconnect 가 다시 읽게(PR #284 리뷰). 창을 닫으면(DELETE) 기한 전이라도 그 자리에서 닫힌다.
        self.keep_exited = max(0.0, float(keep_exited or 0.0))
        # 회수가 이 세션이 끝난 것을 처음 본 시각 - 읽기 스레드가 끝 시각(`exited_at`)을 적기 전에 회수가 먼저 돈 경우에만 적힌다(`_within_keep`)
        self.exit_seen_at: Optional[float] = None
        # 스스로 끝난 뒤 남은 프로세스를 그대로 둘 세션인가 — 사람이 쓰던 셸 · 설치 창만 켠다. 그 안에서 띄운 것은 그 사람의 것이다. 에이전트 세션은 닫을 때 거둔다(`close`).
        self.keep_background = bool(keep_background)

        # ⚠️ **여기서 루프를 요구하지 않는다.** 처음엔 `asyncio.get_event_loop()` 를 불렀는데,
        #    루프 밖에서 세션을 만드는 것만으로 죽었다(CLI·테스트가 그 경우다). 루프는
        #    `start()` 에서 **있으면** 잡고, 없으면 읽기 스레드가 직접 버퍼에 넣는다 —
        #    구독자는 루프 없이 존재할 수 없으므로 그 경우 잃을 것도 없다.
        self._loop: Optional[asyncio.AbstractEventLoop] = loop
        self._buf: list[str] = []
        self._buf_chars = 0
        self._truncated = False
        self._subs: set[asyncio.Queue] = set()
        self._lock = threading.Lock()
        self._pty: Any = None
        self._tree: Any = None                 # Windows 호출 단위 Job(`_winexec.ProcessTree`) — POSIX 는 프로세스 그룹이 맡는다
        self._tree_lock = threading.Lock()     # 로그인 감시 스레드와 close() 가 같은 잡 핸들을 쓴다 — 닫힌 핸들 값을 다시 쓰지 않게
        self._reader: Optional[threading.Thread] = None
        self._writer: Optional[threading.Thread] = None
        self._writes: queue.Queue[Optional[tuple[str, Future]]] = queue.Queue()
        self._input_ended = False
        self._closed = False
        self._transcript_thread: Optional[threading.Thread] = None
        # 러너의 PTY 는 러너가 같은 사실을 이미 적는다. 로그인 창과 에이전트 귀속이 없는 셸은 작업 추적 대상이 아니다.
        self._tracking_enabled = bool(agent_id and not run_id and not login)
        self._tracking_task_id = task_id or f"term:{self.id}"
        self._tracking_project_key = project_key
        self._tracking_data_root = data_root
        self._tracking_lock = threading.RLock()
        self._tracking_started = False
        self._tracking_ended = False
        self._tracking_turn = 0
        self._tracking_open_turn = False
        self._tracking_turn_at: Optional[float] = None

    # ── 수명 ──────────────────────────────────────────────────────────
    def start(self) -> "TerminalSession":
        if self._loop is None:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                self._loop = None          # 루프 밖 — 읽기 스레드가 직접 넣는다
        self.cwd.mkdir(parents=True, exist_ok=True)
        try:
            self._pty = _spawn(self.argv, str(self.cwd), self.env, self.cols, self.rows)
        except FileNotFoundError as e:
            log.warning("terminal executable not found: %s", api_errors.redact_log_text(str(e)))
            raise SessionError("Command not found.") from e
        except Exception as e:                  # noqa: BLE001 — 벤더 예외가 제각각이다
            log.warning("could not start terminal %s (%s): %s", self.id, type(e).__name__, api_errors.redact_log_text(str(e)))
            raise SessionError("Could not start terminal. Try again.") from e
        # Windows: TUI 를 세션 단위 Job 에 넣는다(V2-E-15, E-4 의 PTY 쪽). ConPTY 의 terminate 는 TUI 하나만 끝내서, 에이전트가
        # 창 없이 띄운 자손(개발 서버·도구)이 정지·타임아웃 뒤에도 살아 워크스페이스를 만졌다(2차 감사 v2_pty_tree). 콘솔을
        # 물려받은 자손은 콘솔이 닫히며 같이 죽지만 CREATE_NO_WINDOW 자손은 아니다.
        try:
            from backend import _winexec

            self._tree = _winexec.ProcessTree.attach(getattr(self._pty, "pid", None))
        except Exception:                       # noqa: BLE001 — 잡을 못 만들면 종전 동작(TUI 만 끝낸다)
            self._tree = None
        try:
            self._track_open()
        except Exception:  # noqa: BLE001 — 추적 문맥의 오류도 터미널 시작을 막지 않는다
            pass
        self._reader = threading.Thread(target=self._pump, name=f"pty-{self.id}",
                                        daemon=True)
        try:
            self._reader.start()
        except BaseException:
            self.close(wait=True)
            raise
        if self.login:
            threading.Thread(target=self._watch_login, name=f"pty-login-{self.id}", daemon=True).start()
        return self

    def _watch_login(self) -> None:
        """로그인 세션(D474)의 끝(D534). 로그인 CLI 가 스스로 끝나는 순간 그 잡에 남은 콘솔 프로그램을 끝내고(OAuth 를 연 브라우저 같은 창은 둔다),
        막힌 읽기를 풀어 창이 곧바로 끝 표지를 받게 한다 — 창은 성공하면 스스로 닫힌다. 일반 터미널은 스스로 끝난 TUI 의 자손을 두지만
        (`close` 의 규칙) 로그인은 잠깐 쓰는 창이라 아무것도 남기지 않는다. 세션이 먼저 닫혀도 같은 길로 끝난다."""
        while not self._closed:
            try:
                if not self._pty.isalive():
                    break
            except Exception:                   # noqa: BLE001 — winpty 가 종료 시 던진다
                break
            time.sleep(LOGIN_WATCH_INTERVAL)
        with self._tree_lock:
            if self._tree is not None:
                self._tree.end_console()
        if not self._closed:
            self._login_finished()
        time.sleep(LOGIN_DRAIN)
        stop = getattr(self._pty, "stop_reading", None)
        if stop is not None:
            stop()

    def _login_finished(self) -> None:
        """다음 상태 조회가 옛 캐시를 보지 않게 종료를 알리기 전에 비운다."""
        with self._lock:
            callback, self._on_login_finished = self._on_login_finished, None
            if callback is not None:
                try:
                    callback()
                except Exception:  # noqa: BLE001 — 상태 캐시 오류로 PTY 종료를 막지 않는다
                    log.warning("Could not refresh status after the login terminal exited")

    def _pump(self) -> None:
        """읽기 스레드. **여기서 이벤트 루프를 직접 건드리지 않는다** —
        `call_soon_threadsafe` 로 넘긴다."""
        try:
            while True:
                try:
                    chunk = self._pty.read(4096)
                except Exception:               # noqa: BLE001 — EOF, EIO 또는 winpty 종료
                    break
                if not chunk:
                    if not self._pty.isalive():
                        break
                    continue
                self._deliver(self._emit, chunk)
        finally:
            self._end_input()
            if isinstance(self._pty, _PosixPty):
                self._pty.close()
        code = None
        try:
            # 읽기가 끝난 직후에는 프로세스가 아직 끝나는 중일 수 있다 — ConPTY 의 종료 코드는 끝난 **뒤에만** 있어 바로 읽으면 늘 None 이었다
            # (창이 `exited` 만 말했다). 로그인 창은 코드로 성공 · 실패를 보인다(D474). 끝나지 않는 프로세스를 오래 붙잡지 않게 1초까지만 기다린다.
            deadline = time.monotonic() + 1.0
            while self._pty.isalive() and time.monotonic() < deadline:
                time.sleep(0.02)
            code = self._pty.exitstatus if hasattr(self._pty, "exitstatus") else None
        except Exception:                       # noqa: BLE001
            pass
        if self.login:
            self._login_finished()
        self.exited_at = time.time()
        self._deliver(self._emit_exit, code)

    def _deliver(self, fn, arg) -> None:
        """읽기 스레드 → 소비자. 루프가 있으면 그 위로 넘기고, 없으면 직접 부른다.

        ⚠️ 루프가 있을 때 직접 부르면 안 된다 — `asyncio.Queue.put_nowait` 는 스레드
        안전하지 않다. 루프가 없을 때만 직접 부르고, 그때는 구독자도 없다.
        """
        if self._loop is None:
            fn(arg)
            return
        try:
            self._loop.call_soon_threadsafe(fn, arg)
        except RuntimeError:
            fn(arg)                        # 루프가 닫혔다 — 버퍼만이라도 채운다

    def _emit(self, chunk: str) -> None:
        """이벤트 루프 위에서만 불린다 — 버퍼와 구독자를 한 스레드에서 만진다."""
        self.last_output_at = time.time()
        if _VISIBLE.search(_ANSI.sub("", chunk)):
            self.last_text_at = self.last_output_at
        found, keys = None, ""
        with self._lock:
            if self._closed and (self.run_id or self.login):
                # run · 로그인 화면은 닫힘 · 스냅숏 · 비우기와 같은 락으로 늦은 조각을 막는다. 사람이 연 셸의 마지막 조각 규약은 유지한다.
                return
            if self._login_watch is not None:
                # 같은 락 안이다 — 닫힘이 버린 뒤의 늦은 조각이 승인 주소를 되살리지 못한다
                found = self._login_watch.feed(chunk)
                keys = self._login_watch.take_keys()
                if found is not None:
                    self.auth_prompt = found
            self._buf.append(chunk)
            self._buf_chars += len(chunk)
            while self._buf_chars > BUFFER_CHARS and len(self._buf) > 1:
                self._buf_chars -= len(self._buf.pop(0))
                self._truncated = True
            if self._buf_chars > BUFFER_CHARS:
                self._buf[0] = self._buf[0][-BUFFER_CHARS:]
                self._buf_chars = BUFFER_CHARS
                self._truncated = True
        for q in list(self._subs):
            try:
                q.put_nowait(chunk)
            except asyncio.QueueFull:
                # 느린 구독자가 세션을 막으면 안 된다. 다만 **말없이 잃지 않는다**(감사 S-13): 예전엔 큐만 버려서 뷰어(WS)가
                # 영원히 기다리며 화면이 조용히 멈췄다. 큐를 비우고 복구 표지를 넣는다 — 구독은 유지한다(D451). 뷰어는
                # 밀린 조각을 최신 링버퍼 스냅샷으로 대체한다. 연결을 닫고 다시 붙게 하면 같은 출력 부하에 backlog 를
                # 다시 받다 또 탈락해 재접속이 끝나지 않았다.
                _drain(q)
                q.put_nowait(OVERFLOW)
        if found is not None:
            # 로그인 카드(D640) — 큐에는 표지만 넣는다. 보낼 때 WS 가 지금의 `auth_prompt` 를 읽는다(큐에 비밀을 싣지 않는다)
            for q in list(self._subs):
                try:
                    q.put_nowait(PROMPT)
                except asyncio.QueueFull:
                    _drain(q)
                    q.put_nowait(OVERFLOW)      # 넘친 뷰어는 스냅샷 뒤에 지금의 카드 재료를 다시 받는다(`terminal_stream`)
        if keys:
            try:
                self.write(keys)
            except Exception:                   # noqa: BLE001 — 방금 끝난 CLI 다. 끝은 읽기 스레드가 알린다
                pass

    @staticmethod
    def _format_exit_note(code: Optional[int]) -> str:
        """화면용 짧은 종료 문구 — 숫자 종료 코드는 `exitstatus` / `info()['exit_code']` 와 로그에 남긴다."""
        if code == 0:
            return "Finished"
        if code is not None:
            return "Ended with an error"
        return "Ended"

    def _emit_exit(self, code: Optional[int]) -> None:
        self.exitstatus = code
        if self.exited_at is None:
            self.exited_at = time.time()
        self.exit_note = self._format_exit_note(code)
        if code:
            log.warning("terminal %s exited with code %s", self.id, code)
        else:
            log.info("terminal %s exited (code=%s)", self.id, code)
        try:
            self._track_close("failed" if code else "completed")
        except Exception:  # noqa: BLE001 — 추적 문맥의 오류도 기존 종료 알림을 막지 않는다
            pass
        for q in list(self._subs):
            try:
                q.put_nowait(None)              # None = 끝
            except asyncio.QueueFull:
                _drain(q)                       # 꽉 찬 큐도 끝은 알아야 한다 — 밀린 조각보다 끝 표지가 먼저다
                q.put_nowait(EXIT_OVERFLOW)     # 끝 + 밀린 조각을 버렸다: 마지막 스냅샷이 필요한 구독자만 이것을 받는다

    # ── 조작 ──────────────────────────────────────────────────────────
    def write(self, data: str) -> Future:
        """입력은 세션마다 한 스레드에서 순서대로 쓴다. WS 는 완료를 기다려 송신 속도를 제한한다."""
        with self._lock:
            if self._closed or self._input_ended or self._pty is None:
                raise SessionError("terminal is closed")
            if self._writer is None:
                worker = threading.Thread(target=self._write_loop, name=f"pty-input-{self.id}", daemon=True)
                worker.start()
                self._writer = worker
            done = Future()
            self._writes.put_nowait((data, done))
            return done

    def _end_input(self) -> None:
        with self._lock:
            if not self._input_ended:
                self._input_ended = True
                if self._writer is not None:
                    self._writes.put_nowait(None)

    def _write_loop(self) -> None:
        while True:
            item = self._writes.get()
            try:
                if item is None:
                    return
                data, done = item
                if not done.set_running_or_notify_cancel():
                    continue
                try:
                    if self._input_ended:
                        raise SessionError("terminal is closed")
                    self._pty.write(data)
                except Exception as exc:         # noqa: BLE001 — 공급자마다 종료 예외가 다르다
                    done.set_exception(exc)
                else:
                    done.set_result(None)
            finally:
                self._writes.task_done()

    def resize(self, cols: int, rows: int) -> None:
        # 상한도 둔다 — 화면 재구성(pyte)이 cols×rows 격자를 만든다. 뷰어가 보낸 엉뚱한 값 하나로 메모리가 터지지 않게.
        self.cols, self.rows = min(MAX_COLS, max(20, int(cols))), min(MAX_ROWS, max(5, int(rows)))
        with self._lock:
            if self._login_watch is not None and hasattr(self._login_watch, "set_cols"):
                self._login_watch.set_cols(self.cols)
        if self._pty is not None:
            try:
                self._pty.setwinsize(self.rows, self.cols)
            except Exception:                   # noqa: BLE001 — 리사이즈 실패로 죽지 않는다
                pass

    def bind_node(self, node_id: Optional[str]) -> None:
        """러너의 세션에 턴을 보내는 노드를 붙인다(`node_ids`). 사람 · 연결이 연 세션은 노드에 매이지 않는다."""
        if not self.run_id or not node_id:
            return
        with self._lock:
            if str(node_id) not in self.node_ids:
                self.node_ids.append(str(node_id))

    def set_turn(self, state: str) -> None:
        """훅 신호(`POST /api/terminals/{sid}/turn`)를 턴 상태로 옮긴다 — `start` → working, `stop` → waiting."""
        mapped = {"start": "working", "stop": "waiting"}.get(str(state or "").strip().lower())
        if mapped is None:
            raise SessionError("turn state must be 'start' or 'stop'")
        self.turn = mapped
        self.turn_at = time.time()
        # set_turn 을 빌려 쓰는 덕 타이핑 세션(시험)은 추적 문맥이 없을 수 있다.
        if getattr(self, "_tracking_enabled", False):
            try:
                self._track_turn(mapped)
            except Exception:  # noqa: BLE001 — 추적 문맥의 오류도 턴 상태를 되돌리지 않는다
                pass

    def _track_emit(self, kind: str, *, payload: dict, turn=None) -> None:
        try:
            from backend import audit, storage

            audit.emit(kind, kind.replace(".", " "), source="terminal", agent_id=self.agent_id,
                       task_id=self._tracking_task_id, session_id=f"term:{self.id}", turn=turn,
                       ref=f"term:{self.id}", project_key=self._tracking_project_key,
                       actor={"type": "agent", "id": self.agent_id},
                       data_root=self._tracking_data_root if self._tracking_data_root is not None else storage.root(),
                       workspace=self.cwd, payload=payload)
        except Exception:  # noqa: BLE001 — emitter 를 대체한 실패도 터미널 입력 · 회수에 전파하지 않는다
            pass

    @staticmethod
    def _tracking_stamp(stamp: float) -> str:
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def _track_open(self) -> None:
        if not self._tracking_enabled:
            return
        with self._tracking_lock:
            if self._tracking_started or self._tracking_ended:
                return
            self._tracking_started = True
            self._track_emit("session.started", payload={"session_kind": "terminal", "transport": "pty",
                "workspace": str(self.cwd), "span_id": f"session:term:{self.id}",
                "parent_span_id": f"task:{self._tracking_task_id}",
                "started_at": self._tracking_stamp(self.started_at), "status": "running"})

    def _track_turn(self, state: str) -> None:
        with self._tracking_lock:
            if not self._tracking_started or self._tracking_ended:
                return
            if state == "working":
                if self._tracking_open_turn:
                    return
                self._tracking_turn += 1
                self._tracking_open_turn = True
                self._tracking_turn_at = time.time()
                self._track_emit("turn.started", turn=self._tracking_turn,
                    payload={"transport": "pty", "coverage": "Turn-level only",
                             "span_id": f"turn:term:{self.id}:{self._tracking_turn}",
                             "parent_span_id": f"session:term:{self.id}",
                             "started_at": self._tracking_stamp(self._tracking_turn_at), "status": "running"})
            elif self._tracking_open_turn:
                self._track_turn_end("idle")

    def _track_turn_end(self, status: str) -> None:
        self._tracking_open_turn = False
        self._track_emit("turn.completed", turn=self._tracking_turn,
            payload={"span_id": f"turn:term:{self.id}:{self._tracking_turn}",
                     "parent_span_id": f"session:term:{self.id}", "status": status,
                     "started_at": self._tracking_stamp(self._tracking_turn_at or time.time()),
                     "seconds": round(max(0, time.time() - (self._tracking_turn_at or time.time())), 3)})

    def _track_close(self, status: str) -> None:
        if not self._tracking_enabled:
            return
        with self._tracking_lock:
            if not self._tracking_started or self._tracking_ended:
                return
            self._tracking_ended = True
            if self._tracking_open_turn:
                self._track_turn_end("failed" if status == "failed" else "stopped" if status == "closed" else "idle")
            self._track_emit("session.ended", payload={"status": status,
                "span_id": f"session:term:{self.id}", "parent_span_id": f"task:{self._tracking_task_id}",
                "started_at": self._tracking_stamp(self.started_at), "seconds": round(max(0, time.time() - self.started_at), 3)})

    @property
    def alive(self) -> bool:
        return bool(self._pty is not None and not self._closed and self._pty.isalive())

    def buffer(self) -> str:
        """지금까지의 화면 전량(링버퍼). 새로 붙는 뷰어가 되감아 볼 것."""
        with self._lock:
            return "".join(self._buf)

    def subscribe(self, maxsize: int = 512) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)
        self._note_detach()

    @property
    def subscribers(self) -> int:
        return len(self._subs)

    def _note_detach(self) -> None:
        if not self._subs:
            self.detached_at = time.time()

    def mark_held(self) -> None:
        """사람이 한 번이라도 손댄 화면은 run 끝까지 남긴다. 러너 자신의 타이핑은 이 문을 부르지 않는다."""
        with self._lock:
            self.held = True

    def close(self, *, wait: bool = False, reason: str = "closed") -> None:
        """terminate → 짧게 기다림 → kill. `cli_common._reap` 과 같은 규약이다.

        기다림(최대 `REAP_GRACE`)은 **백그라운드 스레드**가 한다(감사 S-13·S-15) — 러너의 정지(`request_stop`)와 정지
        라우트가 이벤트 루프 위에서 부르므로, 여기서 잠자면 세션 수 × 3초 동안 HTTP 서버 전체가 멈춘다. `alive` 는
        닫는 순간 False 다. 끝까지 기다려야 하는 호출자만 `wait=True`.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self.close_reason = reason
            if self.exited_at is None:
                self.exited_at = time.time()
            code = self.exitstatus
            if code is None and self._pty is not None:
                try:
                    code = getattr(self._pty, "exitstatus", None)
                except Exception:  # noqa: BLE001 — 종료 코드를 읽지 못해도 정지는 진행한다
                    pass
            snapshot = "".join(self._buf) if self.transcript is not None else None
            metadata = {"terminal_id": self.id, "node": self.node_id, "nodes": list(self.node_ids), "cols": self.cols, "rows": self.rows,
                        "started_at": self.started_at, "exited_at": self.exited_at, "exitstatus": code,
                        "chars": self._buf_chars, "truncated": self._truncated}
            self._buf.clear()
            self._buf_chars = 0
            # 로그인 카드의 재료(D640)도 화면 조각과 같은 때에 버린다
            if self._login_watch is not None:
                self._login_watch.clear()
            self._login_watch = None
            self.auth_prompt = None
        self._end_input()
        self.feedback.close()
        if snapshot is not None:
            # 기록 I/O 는 루프를 막지 않는다. 첫 close 만 이 스레드를 만들므로 뒤의 빈 버퍼가 기록을 덮지 않는다.
            try:
                self._transcript_thread = threading.Thread(
                    target=_write_transcript, args=(self.transcript, snapshot, metadata),
                    name=f"pty-transcript-{self.id}", daemon=False)
                # CLI 의 정상 종료는 이 짧은 쓰기를 기다린다. 서버 강제 종료만 기록을 잃을 수 있다.
                self._transcript_thread.start()
            except Exception:  # noqa: BLE001 — 쓰기 스레드가 못 떠도 프로세스 종료는 반드시 진행한다
                log.warning("could not start terminal transcript writer %s", self.id)
                self._transcript_thread = None
        try:
            self._track_close("closed")
        except Exception:  # noqa: BLE001 — 추적 문맥의 오류도 실제 프로세스 회수를 막지 않는다
            pass
        p = self._pty
        cleanup = self.cwd if self._owns_cwd else None
        if p is None:
            if self.login:
                self._login_finished()
            _remove_scratch(cleanup)
            return
        try:
            alive = bool(p.isalive())
        except Exception:                       # noqa: BLE001
            alive = True
        try:
            p.terminate(False)
        except Exception:                       # noqa: BLE001
            pass
        with self._tree_lock:
            tree, self._tree = self._tree, None
            if tree is not None:
                # 살아 있는 TUI 를 닫는 것(정지·타임아웃·run 끝·사용자가 탭을 닫음)이면 트리째 끝낸다. 스스로 끝난 에이전트 TUI 는 콘솔 프로그램을 하나도 남기지 않고
                # 창(브라우저)만 둔다 — 우리가 쥔 직계는 래퍼일 수 있어서(`codex.js`) 직계가 끝나도 실제 CLI 와 MCP 자손이 남는다(2026-11-02 실측, `/exit` 뒤 아홉 개).
                # 로그인 세션은 살았든 끝났든 같은 규칙이다(`_watch_login`). 사람의 셸 · 설치 창이 끝난 뒤 남은 것은 그 사람의 것이라 건드리지 않는다(`keep_background`).
                if self.login or (not alive and not self.keep_background):
                    tree.end_console()
                elif alive:
                    tree.terminate()
                tree.close()
        if self.login:
            self._login_finished()
        if wait:
            _finish_close(p, cleanup)
        else:
            threading.Thread(target=_finish_close, args=(p, cleanup), name=f"pty-reap-{self.id}",
                             daemon=True).start()

    def info(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "agent_id": self.agent_id,
            "run_id": self.run_id,
            "node_id": self.node_id,
            "node_ids": list(self.node_ids),
            "turn": self.turn,
            "turn_at": self.turn_at,
            "argv": list(self.argv),
            "cwd": str(self.cwd),
            "cols": self.cols, "rows": self.rows,
            "alive": self.alive,
            "started_at": self.started_at,
            "idle_for": round(time.time() - self.last_output_at, 2),
            "exit_note": self.exit_note,
            # 숫자 종료 코드(살아 있으면 None) — 설치 · 갱신 창(D519)이 성공 · 실패를 이 값으로 가른다. `exit_note` 는 사람이 읽는 같은 사실이다
            "exit_code": self.exitstatus,
            "login": self.login,
            # 로그인 카드의 모양(D640) — 벤더 표의 사실뿐이다. 찾은 승인 주소 · 코드(`auth_prompt`)는 여기 싣지 않는다
            "sign_in": self.sign_in,
            "opened_by": self.opened_by,
        }


def is_login(s: Any) -> bool:
    """로그인 세션(D474)인가 — 대장에 꽂힌 덕 타이핑 가짜(시험)에는 속성이 없을 수 있어 `getattr` 로 읽는다. 레지스트리가 쓰므로 그 클래스 위에 둔다."""
    return bool(getattr(s, "login", None))


def _kept_for_viewer(s: Any) -> bool:
    """끝났는데 뒤늦은 뷰어를 위해서만 대장에 남은 세션인가(보관 기한 `keep_exited` 를 받은 세션 - 설치 · 갱신 창, D519). 끝난 로그인 세션처럼
    목록 · 수에는 싣지 않는다 - 업데이트 · 재시작 · 창 닫기가 그것을 "열린 터미널" 로 세지 않게. 화면과 끝 표지는 그 id 의 GET · WS 로 그대로 나간다."""
    return bool(getattr(s, "keep_exited", 0)) and not getattr(s, "alive", True)


def finished_unwatched(s: Any, *, grace: float, now: Optional[float] = None, turn_ended: bool = False) -> bool:
    """일이 끝났고 보는 사람이 없는 에이전트 터미널인가(D568). 사람 · handoff 가 연 에이전트 TUI 만이다 — 러너의 세션(러너가 닫는다) · 로그인(D474) ·
    사람이 쓰는 셸 · 연결의 셸 · 설치 창(`keep_background`, 그 안의 일은 그 사람 것이다)은 아니다.

    보는 사람이 없다 = 뷰어가 `grace` 초 동안 없었다. 새로 고친 화면이 다시 붙을 틈이고, 한 번도 붙지 않은 터미널은 뜬 때부터 잰다(`detached_at`).
    일이 끝났다 = 턴 중(`working`)이 아니고, 턴 훅이 방금 끝을 알렸거나(`turn_ended`) 화면이 `grace` 초 동안 조용했다. 턴 훅이 없는 하네스(claude · codex 밖, WSL)는
    턴이 늘 None 이라 조용함(D107 의 침묵 추정)이 근거의 전부다. codex 의 훅은 턴의 끝만 알려 `waiting` 이 다음 턴 동안에도 남으므로 훅이 있어도 조용함을 같이 본다."""
    if not (getattr(s, "alive", False) and not getattr(s, "run_id", None) and not is_login(s) and not getattr(s, "keep_background", False)):
        return False
    now = time.time() if now is None else now
    if getattr(s, "subscribers", 0) or now - getattr(s, "detached_at", now) < grace:
        return False
    if getattr(s, "turn", None) == "working":
        return False
    return turn_ended or now - getattr(s, "last_output_at", now) >= grace


def _within_keep(s: Any, now: float) -> bool:
    """끝났지만 보관 기한 안이라 회수(`reap_dead`)가 거두지 않는 세션인가. 기한은 끝을 처음 본 때부터 잰다 - 읽기 스레드가 적은 끝 시각
    (`exited_at`)과, 그 시각이 아직 없을 때 회수가 처음 본 시각(`exit_seen_at`) 가운데 이른 쪽이다. 마지막 출력 시각으로 재면 기한보다 오래 조용하던 설치가
    읽기 스레드가 끝 시각을 적기 전의 틈에 회수되자마자 결과를 잃었다(PR #284 리뷰 3회차). 끝 시각이 끝내 안 적혀도 처음 본 때부터의 기한이 있다."""
    if not _kept_for_viewer(s):
        return False
    if getattr(s, "exited_at", None) is None and getattr(s, "exit_seen_at", None) is None:
        s.exit_seen_at = time.time()
    seen = [t for t in (getattr(s, "exited_at", None), getattr(s, "exit_seen_at", None)) if t is not None]
    return now - min(seen) < s.keep_exited


# ── 레지스트리 ────────────────────────────────────────────────────────
class _Registry:
    """살아 있는 세션 대장.

    ⚠️ **전량 회수를 낼 수 있어야 한다.** run 이 끝났는데 터미널이 남으면 고아가 되고,
    그 고아는 모델을 계속 부를 수 있다 — 이 층에서 가장 비싼 사고다.
    """

    def __init__(self) -> None:
        self._by_id: dict[str, TerminalSession] = {}
        self._closed_counts = {reason: 0 for reason in ("finished", "orphan", "exited", "run_end", "stopped")}
        self._closed_login: dict[str, int] = {}
        self._since = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    def add(self, s: TerminalSession) -> TerminalSession:
        self._by_id[s.id] = s
        return s

    def get(self, sid: str) -> Optional[TerminalSession]:
        return self._by_id.get(sid)

    def list(self, *, include_login: bool = False) -> list[dict[str, Any]]:
        """로그인 세션(D474)은 직접 연결한 로컬 UI 에게만 목록에 보인다 — 호출자가 그 판정을 하고 `include_login` 을 켠다.
        끝난 로그인 세션은 뒤늦게 붙는 뷰어를 위해서만 대장에 남아 있으니 목록에는 싣지 않는다(업데이트 · 재시작이 "열린 터미널" 로 세지 않게).
        보관 기한을 받아 끝난 뒤에도 남은 세션(설치 · 갱신 창, `_kept_for_viewer`)도 같은 까닭으로 싣지 않는다."""
        return [s.info() for s in self._by_id.values()
                if (not is_login(s) or (include_login and getattr(s, "alive", True))) and not _kept_for_viewer(s)]

    def opened_by(self, conn_id: str) -> list[TerminalSession]:
        """이 연결이 연 세션 가운데 살아 있는 것(D491) - 연결당 동시 상한을 세는 데 쓴다. 대장에 꽂힌 덕 타이핑 가짜에는 속성이 없을 수 있어 `getattr` 로 읽는다."""
        return [s for s in self._by_id.values() if getattr(s, "opened_by", None) == conn_id and getattr(s, "alive", True)]

    def close(self, sid: str, *, reason: str = "closed") -> bool:
        s = self._by_id.pop(sid, None)
        if s is None:
            return False
        counts = self._closed_login if is_login(s) else self._closed_counts
        counts[reason] = counts.get(reason, 0) + 1
        s.close(reason=reason)
        return True

    def close_if_finished(self, sid: str, *, grace: float, turn_ended: bool = False) -> bool:
        """일이 끝났고 보는 사람이 없으면 닫는다(D568, 감사 S-13). 에이전트의 턴이 끝났다는 훅(`POST /api/terminals/{sid}/turn`)이 부르는 빠른 길이고,
        나머지는 주기 회수(`reap_unwatched`)가 같은 판정으로 거둔다."""
        s = self._by_id.get(sid)
        if s is None or not finished_unwatched(s, grace=grace, turn_ended=turn_ended):
            return False
        log.info("closed finished terminal %s with no viewer", sid)
        return self.close(sid, reason="finished")

    def reap_unwatched(self, grace: float, *, now: Optional[float] = None) -> int:
        """보는 사람 없이 일이 끝난 사람 · handoff 의 에이전트 터미널을 거둔다(D568, `finished_unwatched`). 쉬는 중에 브라우저를 잃은 TUI 와
        턴 훅이 없는 TUI 는 턴 끝 훅이 오지 않으므로 이 길로만 닫힌다. 닫은 수를 낸다."""
        now = time.time() if now is None else now
        hits = [sid for sid, s in list(self._by_id.items()) if finished_unwatched(s, grace=grace, now=now)]
        for sid in hits:
            self.close(sid, reason="finished")
        return len(hits)

    def close_all(self, *, agent_id: Optional[str] = None, include_login: bool = True,
                  reason: str = "closed") -> int:
        """전량(또는 그 에이전트의) 회수. 남은 세션 수가 아니라 **닫은 수**를 낸다.

        기본은 로그인 세션(D474)까지 전부다 — 서버 종료 정리(`run_manager`)가 이 길로 PTY 를 하나도 남기지 않는다. 라우트(`terminal/api.py`)는
        로컬 UI 가 아닌 호출자에게 `include_login=False` 를 넘긴다: 그 호출자에게 로그인 세션은 없는 세션이라 닫히지도 수에 들지도 않는다."""
        hits = [sid for sid, s in list(self._by_id.items())
                if (agent_id is None or s.agent_id == agent_id) and (include_login or not is_login(s))]
        for sid in hits:
            self.close(sid, reason=reason)
        return len(hits)

    def reap_dead(self, *, now: Optional[float] = None) -> int:
        """이미 죽은 사람 소유 세션을 대장에서 뺀다. 화면이 유령을 보여 주지 않게.

        스스로 끝난 세션(사용자가 `exit`)도 `close()` 를 지나게 한다 — 그래야 그 세션이 만든 스크래치 cwd 가 지워진다.
        죽은 프로세스의 terminate 는 아무 일도 안 한다.

        run 세션의 마지막 화면은 러너가 읽는다. 죽은 TUI를 교체할 때는 `PtySession.send`가 이전 세션을 즉시 닫고,
        현재 참조 중인 세션은 러너 수명 정책으로 닫는다. 주인이 사라진 run 은 `reap_orphans` 가 거둔다.
        로그인 세션(D474)은 여기서 거두지 않는다 — 끝난 직후에 붙는 뒤늦은 뷰어가 출력을 볼 수 있게 `reap_login` 이 보관 기한을 지켜 거둔다.
        보관 기한(`keep_exited`)을 받은 세션은 끝난 뒤 그 기한이 지난 다음 부름에서 거둔다(설치 · 갱신 창, D519 - 끊긴 사이에 끝난 명령의 결과를
        Reconnect 가 다시 읽게). 목록 읽기(`GET /api/terminals`)와 주기 회수가 둘 다 이 길이라 둘 다 기한을 지킨다."""
        now = time.time() if now is None else now
        dead = [sid for sid, s in list(self._by_id.items())
                if not getattr(s, "run_id", None) and not is_login(s) and not s.alive and not _within_keep(s, now)]
        for sid in dead:
            self.close(sid, reason="exited")
        return len(dead)

    def close_run(self, run_id: str, *, reason: str = "run_end") -> int:
        """그 run 의 러너가 연 세션을 모두 닫는 일괄 회수 경로."""
        hits = [sid for sid, s in list(self._by_id.items()) if run_id and s.run_id == run_id]
        for sid in hits:
            self.close(sid, reason=reason)
        return len(hits)

    def reap_orphans(self, active_run_ids: set[str], grace: float, *, now: Optional[float] = None) -> int:
        """돌지 않는 run 의 세션은 첫 틱에 표지만 남기고, 유예가 지난 뒤 틱에서 거둔다."""
        now = time.time() if now is None else now
        hits = []
        for sid, s in list(self._by_id.items()):
            run_id = getattr(s, "run_id", None)
            if is_login(s) or not run_id:
                continue
            if run_id in active_run_ids:
                s.orphan_since = None
            elif getattr(s, "orphan_since", None) is None:
                s.orphan_since = now
            elif now - s.orphan_since >= grace:
                hits.append(sid)
        for sid in hits:
            self.close(sid, reason="orphan")
            log.info("closed orphan terminal %s", sid)
        return len(hits)

    def stats(self, *, include_login: bool = False) -> dict[str, Any]:
        """대장과 닫힌 이유의 누계. 로그인 수는 목록과 같은 로컬 UI 경계에서만 보인다. 끝난 뒤 뒤늦은 뷰어를 위해서만 남은 세션은 목록처럼 세지 않는다."""
        sessions = [s for s in list(self._by_id.values())
                    if (not is_login(s) or (include_login and getattr(s, "alive", True))) and not _kept_for_viewer(s)]
        closed = dict(self._closed_counts)
        if include_login:
            for reason, count in self._closed_login.items():
                closed[reason] = closed.get(reason, 0) + count
        return {"sessions": len(sessions), "alive": sum(bool(getattr(s, "alive", True)) for s in sessions),
                "owners": {"run": sum(bool(getattr(s, "run_id", None)) for s in sessions),
                           "person": sum(not getattr(s, "run_id", None) for s in sessions)},
                "buffer_chars": sum(getattr(s, "_buf_chars", 0) for s in sessions),
                "subscribers": sum(getattr(s, "subscribers", 0) for s in sessions),
                "closed": closed, "since": self._since}

    def reap_login(self, *, now: Optional[float] = None) -> int:
        """로그인 세션(D474)의 회수. 일반 터미널에는 시간으로 닫는 길이 없다(D559) — 로그인은 보는 사람이 없으면 뜻이 없는 창이라 이 규칙만 남는다.

        · 끝난 지 `LOGIN_EXIT_KEEP` 초 지난 것 — 화면 조각을 비우고 대장에서 뺀다. 패널이 끝 표지를 받자마자 DELETE 를 부르므로 이 길은
          뷰어가 끝을 못 본 경우의 보루다.
        · 살아 있는데 뷰어가 `LOGIN_DETACH_TTL` 초 없는 것 — 프로세스를 끝낸다. 출력이 계속 나와도 상관없다(보는 사람 없는 로그인은 의미가 없다).
        """
        now = time.time() if now is None else now
        hits = []
        for sid, s in list(self._by_id.items()):
            if not is_login(s):
                continue
            if not s.alive and s.exited_at is not None:
                gone = now - s.exited_at >= LOGIN_EXIT_KEEP
            else:
                # 살아 있거나, 읽기 스레드가 끝 시각을 적기 직전의 틈 — 뷰어 없는 시간으로 잰다.
                gone = s.subscribers == 0 and now - s.detached_at >= getattr(s, "login_detach_ttl", LOGIN_DETACH_TTL)
            if gone:
                hits.append(sid)
        for sid in hits:
            self.close(sid, reason="exited")
        return len(hits)

    def close_login(self, agent_id: str) -> int:
        """그 에이전트의 로그인 세션 전량 회수 — 새 로그인이 열리기 전에 부른다(나중 것이 이긴다). 닫은 수를 낸다."""
        hits = [sid for sid, s in list(self._by_id.items()) if getattr(s, "login", None) == agent_id]
        for sid in hits:
            self.close(sid)
        return len(hits)


registry = _Registry()


def _write_transcript(path: Path, text: str, metadata: dict[str, Any]) -> None:
    """첫 close 의 스냅숏만 쓰는 백그라운드 작업. 화면 바이트의 CR/LF 를 바꾸지 않는다."""
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        ansi = safepath.child(path.parent, path.name)
        sidecar = safepath.child(path.parent, path.stem, ".json")
        if ansi is None or sidecar is None:
            raise ValueError("unsafe terminal transcript path")
        atomic_io.write_text(ansi, text)
        atomic_io.write_text(sidecar, json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    except Exception:  # noqa: BLE001 — 기록 실패가 정지를 늦추거나 세션을 살려 두지 않는다
        log.warning("could not save terminal transcript %s", metadata.get("terminal_id"), exc_info=False)

# 구독 큐의 복구 표지(감사 S-13, D451) — 느린 뷰어의 큐가 넘치면 밀린 조각을 비우고 이것이 들어간다. 구독은 그대로 이어지고
# 뷰어는 최신 링버퍼로 화면을 바꾼다. None(프로세스 종료)과 다른 뜻이다.
OVERFLOW = object()
# 종료 표지가 들어갈 자리마저 꽉 차 밀린 조각을 버렸다는 뜻 — 끝까지 따라잡은 뷰어는 `None` 만 받고, 이것을 받은 뷰어만 마지막 화면이 필요하다.
EXIT_OVERFLOW = object()
# 로그인 카드(D640)의 재료가 바뀌었다는 표지 — WS 가 받으면 그 순간의 `TerminalSession.auth_prompt` 를 `auth_prompt` 사건으로 보낸다. 값은 큐에 싣지 않는다.
PROMPT = object()


def _drain(q: asyncio.Queue) -> None:
    while True:
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            return


def _finish_close(p: Any, cleanup: Optional[Path] = None) -> None:
    """terminate 뒤 `REAP_GRACE` 초 기다렸다가 안 죽었으면 강제로 죽인다. 그다음 세션이 만든 스크래치 cwd 를 지운다."""
    deadline = time.time() + REAP_GRACE
    try:
        while time.time() < deadline:
            try:
                if not p.isalive():
                    return
            except Exception:                   # noqa: BLE001
                return
            time.sleep(0.05)
        try:
            p.terminate(True)
        except Exception:                       # noqa: BLE001
            pass
    finally:
        if isinstance(p, _PosixPty):
            p.close()
        _remove_scratch(cleanup)


# 스크래치 cwd 지우기 재시도 — Windows 는 프로세스가 막 죽은 직후 잠깐 cwd 핸들을 쥐고 있어 rmtree 가 튕긴다.
SCRATCH_REMOVE_TRIES = 20
SCRATCH_REMOVE_PAUSE = 0.1


def _remove_scratch(path: Optional[Path]) -> None:
    """세션이 만든 스크래치 cwd 를 지운다 — 스크래치 뿌리 **안**의 것만(다른 경로를 지우는 실수를 막는 이중 확인)."""
    if path is None:
        return
    import shutil

    try:
        root = Path(hostpath.scratch_root())
        # 호출자가 고른 폴더나 다른 세션을 가리키는 링크는 지우지 않는다.
        if path.parent != root or not re.fullmatch(r"nabla-term-[0-9a-f]{8}", path.name):
            return
        target = safepath.child_entry(root, path.name)
        if target is None or hostpath._is_link(target) or not safepath.inside(root, target):
            return
    except (OSError, RuntimeError, ValueError):
        return
    for _ in range(SCRATCH_REMOVE_TRIES):
        shutil.rmtree(target, ignore_errors=True)
        if not target.exists():
            return
        time.sleep(SCRATCH_REMOVE_PAUSE)

# 이스케이프 시퀀스(CSI·OSC·문자셋·모드) — 이것을 벗기고 남는 것이 사람이 보는 글자다.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]|\x1b[=>]|\x1b[78]")
_VISIBLE = re.compile(r"[^\s\x00-\x1f\x7f]")


def shell_argv(platform: str = sys.platform, env: Optional[dict[str, str]] = None) -> list[str]:
    """셸 모드의 argv **한 자리**(S12) — 설치·로그인 명령을 타이핑할 사용자의 셸. 절대 빈 목록이 아니다:
    `TerminalSession([])` 의 거절은 그대로고, 이 함수는 그 거절을 우회하는 길이 아니라 argv 를 채우는 길이다.
    win32 는 PowerShell 5.1(사용자의 기본 셸 — `pwsh` 는 있는지 모른다), 그 외 `$SHELL`, 없으면 `/bin/sh`.
    macOS 는 터미널 앱들처럼 로그인 셸로 연다(없으면 그 기본인 zsh) - Homebrew 같은 도구가 제 변수를 로그인 때만 읽는 `.zprofile` 에 적는다."""
    if platform == "win32":
        return ["powershell", "-NoLogo"]
    src = env if env is not None else os.environ
    shell = str(src.get("SHELL") or ("/bin/zsh" if platform == "darwin" else "/bin/sh"))
    return [shell, "-l"] if platform == "darwin" and Path(shell).name in ("zsh", "bash", "fish") else [shell]


def open_session(argv: list[str], *, cwd: Optional[Path] = None,
                 label: str = "", agent_id: Optional[str] = None,
                 cols: int = DEFAULT_COLS, rows: int = DEFAULT_ROWS,
                 env: Optional[dict[str, str]] = None,
                 on_ready: Optional[Callable[[TerminalSession], None]] = None,
                 run_id: Optional[str] = None, node_id: Optional[str] = None,
                 session_id: Optional[str] = None, login: Optional[str] = None,
                 opened_by: Optional[str] = None, transcript: Optional[Path] = None,
                 task_id: Optional[str] = None, project_key: Optional[str] = None,
                 data_root: Optional[Path] = None, keep_exited: float = 0.0, keep_background: bool = False,
                 load_exempt: bool = False, login_watch: Any = None,
                 sign_in: Optional[dict[str, Any]] = None,
                 on_login_finished: Optional[Callable[[], None]] = None,
                 loop: Optional[asyncio.AbstractEventLoop] = None) -> TerminalSession:
    """터미널 하나를 띄우고 대장에 넣는다.

    ⚠️ `cwd` 를 안 주면 **스크래치 워크스페이스**다(불변식 7). 홈 트리 안에서 띄우면
    벤더 CLI 가 조상 `CLAUDE.md`·`AGENTS.md` 를 자동으로 읽어 개인 컨텍스트가 들어온다.
    예전 기본값 `tempfile.mkdtemp` 는 Windows 에서 `%TEMP%`(**홈 안**)였고 지우지도 않아 `nabla-term-*` 가 2,242개
    쌓였다(어댑터 감사 인계). 이제 `isolation.scratch_workspace` 와 같은 뿌리(`hostpath.scratch_root()`, 홈 밖)에
    만들고 세션이 닫히면(스스로 끝나 `reap_dead` 가 거둘 때 포함) 지운다.
    `run_id`·`node_id` 는 러너(`PtySession`)만 준다 — 화면이 노드별 pane 에 세션을 붙일 때 쓴다.
    `keep_exited` 는 끝난 뒤 결과를 대장에 남겨 둘 초다(설치 · 갱신 창만 준다 — `TerminalSession.keep_exited`).
    `keep_background` 는 끝난 뒤 남은 프로세스를 건드리지 않게 한다(사람의 셸 · 설치 창만 준다 — `TerminalSession.keep_background`).
    `login_watch` · `sign_in` 은 로그인 세션만 준다(`agent_login.start`, D640) — 화면 조각에서 승인 페이지를 찾는 것과 카드의 모양이다.

    이 PC 가 바쁘면(`system_load.refusal`) 띄우기 **전에** 거절한다(`SystemBusy`, D568) — 사람 · 연결 · handoff 가 모두 이 함수를 지난다. 문 밖은 셋이다: 로그인(D474)과 설치 창
    (`load_exempt` — 사람이 막힌 것을 고치는 길이라 막으면 고칠 길이 없다), 이미 시작한 run 안의 노드 세션(`run_id` — run 의 시작 문을 이미 지났고 중간에 거절하면 한 일을 버린다).
    """
    if not (login or run_id or load_exempt):
        from backend import system_load

        busy = system_load.refusal()
        if busy is not None:
            raise SystemBusy(system_load.busy_message(busy))
    owns_cwd = cwd is None
    if cwd is None:
        cwd = Path(hostpath.scratch_root()) / f"nabla-term-{uuid.uuid4().hex[:8]}"
    s = TerminalSession(argv, cwd=cwd, env=env, cols=cols, rows=rows,
                        label=label, agent_id=agent_id, loop=loop, run_id=run_id, node_id=node_id,
                        session_id=session_id, owns_cwd=owns_cwd, login=login, opened_by=opened_by,
                        transcript=transcript, task_id=task_id, project_key=project_key, data_root=data_root,
                        keep_exited=keep_exited, keep_background=keep_background,
                        login_watch=login_watch, sign_in=sign_in, on_login_finished=on_login_finished)
    try:
        s.start()
    except BaseException:
        if owns_cwd:
            _remove_scratch(cwd)                 # 못 띄웠다 — 만든 폴더를 남기지 않는다
        raise
    registry.add(s)
    if on_ready:
        on_ready(s)
    return s

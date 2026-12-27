"""등록 프로젝트의 준비 명령만 새 worktree 안에서 실행한다."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import logging
import ntpath
import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from backend import _winexec, api_errors, atomic_io, hostpath, procinfo, safepath, storage
from backend.executor.adapters import cli_common
from backend.executor.adapters.cli_common import person_env
from backend.redact import audit_text

_log = logging.getLogger("nabla.worktree_setup")
MAX_LOG_BYTES = 1024 * 1024
_SHELLS = {"cmd", "powershell", "pwsh", "sh", "bash", "dash", "zsh", "fish", "csh", "ksh"}
# POSIX 의 준비 명령은 새 세션의 리더라 그룹 번호가 pid 와 같고 평생 바뀌지 않는다. Windows 는 Job Object 가 트리를 맡는다(D117).
_POSIX_GROUPS = not _winexec.WINDOWS
# 준비의 그룹 · 잡을 끝낸 뒤 그 트리가 사라지기를 기다리는 상한(초). 복구가 고아를 끝낼 때와 단계가 끝날 때 같다.
_ORPHAN_GRACE_S = 5.0
# 준비의 직계가 끝났는지 다시 보는 간격(초).
_EXIT_POLL_S = 0.05

# 등록 argv 는 그 프로세스의 신원을 임대에 적은 뒤에야 돈다. 적기 전에 소유자가 죽으면 그 argv 는 한 번도 돌지 않으므로, 복구가
# 모르는 준비가 다음 준비 · run 과 겹치지 않는다. POSIX 는 이 관문으로 먼저 띄운다. 소유자가 기록을 마치고 환경을 보내야 같은 프로세스가
# 등록 argv 로 바뀐다(exec 이라 pid · 기동 시각 · 세션이 그대로여서 적은 신원이 곧 그 명령의 신원이다). 소유자가 죽거나 포기해 환경을
# 끝까지 받지 못하면 해석되지 않는 JSON 이라 실행하지 않고 끝난다. exec 실패의 errno 는 exec 때 닫히는 상태 파이프로 돌려준다. `-I -S`
# 라 checkout 의 파일은 import 되지 않는다. Windows 는 일시정지로 띄워 kill-on-close 잡에 넣고(`_contain`) 같은 순서로 깨운다.
_GATE = """\
import json, os, sys
go, status = int(sys.argv[1]), int(sys.argv[2])
data = b""
while chunk := os.read(go, 65536):
    data += chunk
os.close(go)
try:
    env = json.loads(data)
except ValueError:
    os._exit(125)
os.set_inheritable(status, False)
try:
    os.execvpe(sys.argv[3], sys.argv[3:], env)
except OSError as exc:
    os.write(status, str(exc.errno or 0).encode())
os._exit(127)
"""


class SetupError(RuntimeError):
    """출력이나 원래 argv 를 드러내지 않는 준비 실패."""

    def __init__(self, message: str, result: dict[str, Any]):
        super().__init__(message)
        self.result = result


class _Unstoppable(RuntimeError):
    """단계가 끝난 뒤 남은 준비 프로세스를 끝냈다고 확인하지 못했다. 그 checkout 은 다시 준비하지 않는다."""

    def __init__(self, output: str):
        super().__init__("Setup processes could not be stopped")
        self.output = output


def commands(project: dict, *, detached: bool = False) -> list[dict]:
    """등록소에서 온 명령을 복사하고 실행 경계에서도 꼴을 확인한다."""
    if detached or project.get("setup_on", "writable") == "never":
        return []
    if project.get("setup_on", "writable") not in {"writable", "always"}:
        raise ValueError("Project setup policy is invalid")
    steps = copy.deepcopy(project.get("setup", []))
    if not isinstance(steps, list) or len(steps) > 5:
        raise ValueError("Project setup must contain at most five commands")
    for step in steps:
        if not isinstance(step, dict) or set(step) - {"argv", "timeout_s"}:
            raise ValueError("Project setup command is invalid")
        argv = step.get("argv")
        if (not isinstance(argv, list) or not argv
                or any(not isinstance(a, str) or not a or "\0" in a for a in argv)):
            raise ValueError("Project setup argv must contain nonempty strings without NUL characters")
        timeout = step.setdefault("timeout_s", 600)
        if type(timeout) is not int or not 1 <= timeout <= 1800:
            raise ValueError("Project setup timeout must be from 1 to 1800 seconds")
    return steps


def argv_sha256(steps: list[dict]) -> str:
    return hashlib.sha256(json.dumps([s["argv"] for s in steps], ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _checkpoint(phase: str, record: dict, *, step: int | None = None) -> None:
    """준비의 영속 경계. 복구 시험은 여기서 실제 프로세스 종료 없이 중단을 주입한다."""


def _argv(args: list[str]) -> list[str]:
    resolved = _winexec.resolve([hostpath.resolve_exe(args[0]), *args[1:]])
    head = ntpath.basename(resolved[0]).lower()
    if head.endswith((".cmd", ".bat")) or head.removesuffix(".exe") in _SHELLS:
        raise ValueError("Project setup must run an executable without a shell or cmd shim")
    return resolved


def _identity(pid: int) -> dict:
    """복구가 고아 준비를 알아볼 신원. 소유자 신원(`procinfo.self_identity`)과 같은 꼴이다."""
    return {"pid": pid, "started_at": procinfo.started_at(pid), "kind": "worktree_setup", "platform": sys.platform}


def _contain(pid: int):
    """Windows: 일시정지한 준비를 이 프로세스만 쥔 kill-on-close 잡에 넣는다. 소유자가 어떻게 죽든 그 트리도 함께 끝난다."""
    return _winexec.ProcessTree.attach(pid, kill_on_close=True)


def _ready(fd: int, events: int, deadline: float) -> bool:
    """POSIX 파이프가 `deadline` 전에 읽기 · 쓰기(또는 끊김) 준비가 됐는가."""
    poller = select.poll()
    poller.register(fd, events)
    return bool(poller.poll(max(0, int((deadline - time.monotonic()) * 1000))))


class _Launch:
    """띄운 준비 명령과 그 트리 · 출력. `start` 뒤에야 등록 argv 가 돌고, 띄운 뒤로는 어느 자리에서 끝나든 `finish` 가 트리를 끝낸다."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.tree = None
        self._go = self._status = None
        self._readers: list[tuple[threading.Thread, Any]] = []
        self._chunks: list[bytes] = []
        self._size = 0
        self._truncated = False
        self._lock = threading.Lock()

    def gate_pipes(self) -> tuple[int, int]:
        """POSIX 관문에 넘길 끝(환경을 읽는 끝 · exec 실패를 적는 끝). 소유자 쪽 끝은 이 객체가 쥐고 `start` 나 `finish` 가 닫는다."""
        gate_reads, self._go = os.pipe()
        self._status, gate_writes = os.pipe()
        return gate_reads, gate_writes

    def start(self, env: dict, deadline: float) -> bool:
        """신원을 적은 뒤에 등록 argv 를 풀어 준다. 그 argv 가 시작하지 못하면 OSError, 그 전에 시간이 다 되면 False."""
        if not _POSIX_GROUPS:
            if not _winexec.resume(self.proc.pid):
                raise OSError("Could not resume the setup command")
            return True
        go, self._go = self._go, None
        try:
            os.set_blocking(go, False)
            pending = memoryview(json.dumps(env).encode("ascii"))
            while pending:
                if not _ready(go, select.POLLOUT, deadline):
                    return False
                pending = pending[os.write(go, pending):]
        finally:
            os.close(go)
        status, self._status = self._status, None
        try:
            if not _ready(status, select.POLLIN, deadline):
                return False
            failure = os.read(status, 64)
        finally:
            os.close(status)
        if failure:
            raise OSError(int(failure) if failure.isdigit() else 0, "Setup command could not start")
        return True

    def read_output(self) -> None:
        """출력을 상한 안에서 모으는 읽기 스레드를 띄운다. 시작한 스레드가 자기 파이프를 닫는다."""
        for stream in (self.proc.stdout, self.proc.stderr):
            reader = threading.Thread(target=self._drain, args=(stream,), daemon=True)
            self._readers.append((reader, stream))
            reader.start()

    def _drain(self, stream) -> None:
        read = getattr(stream, "read1", None) or stream.read
        try:
            while data := read(65536):
                with self._lock:
                    remaining = MAX_LOG_BYTES - self._size
                    if remaining > 0:
                        self._chunks.append(data[:remaining])
                    self._size += min(len(data), max(0, remaining))
                    self._truncated = self._truncated or len(data) > remaining
        except (OSError, ValueError):
            pass
        finally:
            stream.close()

    def output(self) -> str:
        with self._lock:
            output = b"".join(self._chunks).decode("utf-8", "replace")
            # 잘린 비밀 토큰이 정규식 경계를 피하지 않게 마지막 불완전 줄도 버린다.
            if self._truncated:
                output = output.rsplit("\n", 1)[0] if "\n" in output else ""
        return output

    def exited(self, deadline: float) -> bool:
        """직계가 끝날 때까지 기다린다. POSIX 에서는 거두지 않는다 — 좀비 리더가 그룹 번호를 이 준비의 것으로 붙잡아 둔다."""
        if not _POSIX_GROUPS:
            try:
                self.proc.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                return False
            return True
        while os.waitid(os.P_PID, self.proc.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
            if time.monotonic() >= deadline:
                return False
            time.sleep(_EXIT_POLL_S)
        return True

    def stop(self) -> bool:
        """남은 트리(아직 돌면 직계까지)를 끝내고 모두 끝났는지 확인한다. 확인하면 True.

        직계가 남긴 후손도 끝낸다. 계속 도는 서비스는 준비의 일이 아니고, 남겨 두면 임대를 놓은 뒤에도 checkout 을 바꾼다.
        POSIX 에서 스스로 새 세션 · 그룹으로 나간 후손(데몬)은 그룹 밖이라 여기서 보지 못한다.
        """
        proc, tree = self.proc, self.tree
        if _POSIX_GROUPS:
            # 직계를 아직 거두지 않았으니 그룹 번호는 이 준비의 것이다.
            with contextlib.suppress(OSError):
                _signal_group(proc.pid, kill=True)
        elif tree is None or not tree.terminate():
            with contextlib.suppress(OSError):
                proc.kill()
        try:
            proc.wait(timeout=_ORPHAN_GRACE_S)
        except subprocess.TimeoutExpired:
            return False
        deadline = time.monotonic() + _ORPHAN_GRACE_S
        while _group_exists(proc.pid) if _POSIX_GROUPS else tree is not None and tree.active() != 0:
            if time.monotonic() >= deadline:
                return False
            time.sleep(_EXIT_POLL_S)
        return True

    def finish(self) -> bool:
        """띄운 뒤의 정리 한 곳. 남은 트리가 모두 끝났다고 확인하면 True 다(아무것도 띄우지 못했으면 끝낼 것이 없다).

        아직 등록 argv 를 풀어 주지 않은 POSIX 관문은 닫힌 파이프를 보고 실행하지 않고, 트리는 어느 쪽이든 끝낸다. 그 뒤 시작한
        읽기 스레드를 기다리고, 스레드가 맡지 않은 파이프와 잡을 닫는다.
        """
        try:
            for fd in (self._go, self._status):
                if fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(fd)
            self._go = self._status = None
            if self.proc is None:
                return True
            stopped = self.stop()
            started = [(reader, stream) for reader, stream in self._readers if reader.ident is not None]
            cli_common._join_readers([reader for reader, _ in started])
            for stream in (self.proc.stdout, self.proc.stderr):
                if all(stream is not owned for _, owned in started):
                    stream.close()
            return stopped
        finally:
            self.close()

    def close(self) -> None:
        if self.tree is not None:
            self.tree.close()


def _run_command(argv: list[str], *, cwd: Path, env: dict, timeout: float, launch: Callable | None = None):
    """등록 argv 하나를 돌리고 출력은 상한 안에서 비운다. 직계가 끝나면 남은 트리까지 끝낸 뒤에 돌려준다.

    `launch` 는 호출자의 임대 잠금이다. 띄운 프로세스의 신원을 그 잠금 안에서 임대에 적고, 적은 뒤에만 등록 argv 를 풀어 준다.
    띄운 뒤로는 어느 자리에서 끝나든(시간 초과 · 예외 · 스레드 시작 실패 · 중단) 트리를 끝낸 뒤에야 돌아간다.
    """
    resolved = _argv(argv)
    launched = _Launch()
    try:
        with (launch() if launch is not None else contextlib.nullcontext()) as note:
            if _POSIX_GROUPS:
                gate_reads, gate_writes = launched.gate_pipes()
                try:
                    launched.proc = subprocess.Popen([sys.executable, "-I", "-S", "-c", _GATE, str(gate_reads), str(gate_writes), *resolved],
                                                     cwd=str(cwd), env=env, shell=False, stdin=subprocess.DEVNULL,
                                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                     pass_fds=(gate_reads, gate_writes), start_new_session=True)
                finally:
                    os.close(gate_reads)
                    os.close(gate_writes)
                launched.tree = cli_common._PosixProcessGroup(launched.proc.pid)
            else:
                launched.proc = subprocess.Popen(resolved, cwd=str(cwd), env=env, shell=False,
                                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                 creationflags=_winexec.NO_WINDOW | _winexec.CREATE_SUSPENDED)
                launched.tree = _contain(launched.proc.pid)
            deadline = time.monotonic() + timeout
            if launched.tree is None:
                raise OSError("Could not contain the setup command")
            if note is not None:
                note(_identity(launched.proc.pid))
        if not launched.start(env, deadline):
            raise subprocess.TimeoutExpired(argv, timeout, output="")
        launched.read_output()
        exited = launched.exited(deadline)
    finally:
        # 띄운 뒤의 정리는 여기 한 곳이다. 성공 · 시간 초과 · 예외 · 중단 모두 트리를 끝낸 뒤에야 단계가 끝나고 그 뒤에야 호출자가
        # 증거를 적는다. 정리마저 중단돼 끝냈다고 확인하지 못한 준비의 임대는 호출자가 놓지 않는다(`worktrees._fail`).
        stopped = launched.finish()
    output = launched.output()
    if not stopped:
        raise _Unstoppable(output)
    if not exited:
        raise subprocess.TimeoutExpired(argv, timeout, output=output)
    return subprocess.CompletedProcess(argv, launched.proc.returncode, output, "")


def _signal_group(group: int, *, kill: bool) -> None:
    """POSIX 프로세스 그룹에 SIGKILL 을 보내거나(kill) 그룹이 남아 있는지만 본다(신호 0)."""
    os.killpg(group, signal.SIGKILL if kill else 0)


def _group_exists(group: int) -> bool:
    try:
        _signal_group(group, kill=False)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # 신호를 못 보내는 구성원도 checkout 을 바꿀 수 있다
    return True


def _group_gone(group: int) -> bool:
    """리더가 끝난 준비 그룹이 남지 않았는가. 그 그룹이 남아 있는 동안 그 번호는 다른 프로세스에 다시 주어지지 않으므로,
    같은 번호의 다른 프로세스가 지금 있으면 옛 그룹은 이미 끝났다."""
    return not _group_exists(group) or procinfo.started_at(group) is not None


def ended(process: Any) -> bool:
    """임대에 적힌 준비 명령이 끝났다고 확인되는가. 신호는 보내지 않는다.

    기록이 없으면 그 단계의 등록 argv 는 돈 적이 없다(`_GATE`). POSIX 는 리더와 그 그룹이 모두 끝나야 하고, Windows 는 리더의
    신원으로 가른다(트리는 소유자만 쥔 kill-on-close 잡에 있다, `stop_orphan` 과 같은 판정). 거두지 않은 좀비 리더는 끝나지 않은 것이다.
    """
    if not isinstance(process, dict):
        return True
    if procinfo.alive(process.get("pid"), process.get("started_at"), process.get("platform")) is not False:
        return False
    return not _POSIX_GROUPS or _group_gone(process["pid"])


def stop_orphan(process: Any) -> str:
    """죽은 소유자가 남긴 준비 명령을 정리한다. `running` 이면 아직 checkout 을 바꿀 수 있어 임대를 회수하지 않는다.

    기록하기 전의 준비는 등록 argv 를 시작하지 않으므로(`_GATE`), 기록이 없거나 앞 단계의 끝난 기록만 남아도 회수가 겹침을 만들지
    않는다. Windows 의 준비는 소유자만 쥔 kill-on-close 잡 안에서 돌아 소유자와 함께 끝나므로(`_contain`), 아직 살아 있으면 끝나는
    중이라 기다린다. POSIX 에는 그런 장치가 없고 준비 명령이 새 세션의
    리더라 소유자가 SIGKILL 로 죽어도 계속 돈다. 신원(pid · 기동 시각)이 맞는 리더만 그룹째 끝내고(`stopped`), 신원을 모르거나
    리더 없이 그룹만 남았으면 남의 그룹일 수 있어 끝내지 않고 기다린다. 끝나 있었으면 `exited` 다.
    """
    if not isinstance(process, dict):
        return "exited"
    alive = procinfo.alive(process.get("pid"), process.get("started_at"), process.get("platform"))
    if alive is None:
        return "running"
    if not _POSIX_GROUPS:
        return "running" if alive else "exited"
    group = process["pid"]
    if alive:
        try:
            _signal_group(group, kill=True)
        except ProcessLookupError:
            return "exited"
        except OSError:
            return "running"
        deadline = time.monotonic() + _ORPHAN_GRACE_S
        while _group_exists(group):
            if time.monotonic() >= deadline:
                return "running"  # 다음 복구가 리더 없는 그룹으로 다시 본다
            time.sleep(0.05)
        return "stopped"
    # 리더는 끝났다. 그룹까지 끝났는지는 `_group_gone` 이 가른다.
    return "exited" if _group_gone(group) else "running"


def _log_path(worktree_id: str) -> Path:
    if not safepath.plain_name(worktree_id) or safepath.node_id_problem(worktree_id):
        raise ValueError("Worktree id is invalid")
    folder = storage.root() / "logs" / "worktree-setup"
    path = folder / (worktree_id + ".log")
    for ancestor in (*reversed(path.parents), path):
        if ancestor.is_symlink() or getattr(ancestor, "is_junction", lambda: False)():
            raise ValueError("Worktree setup log path must not contain links")
    if not safepath.inside(storage.root(), path):
        raise ValueError("Worktree setup log path is outside Nabla data")
    return path


def _write_log(path: Path, output: str, *, cwd: Path) -> None:
    safe = audit_text(output, data_root=storage.root(), workspace=cwd)
    atomic_io.write_bytes(path, safe.encode("utf-8", "replace")[:MAX_LOG_BYTES])


def _dependency_links(cwd: Path) -> bool:
    # 의존성 트리 안은 걷지 않는다. 준비 명령이 만든 다른 checkout 의 링크도 성공으로 받지 않는다.
    import os

    for folder, dirs, files in os.walk(cwd, followlinks=False):
        for name in ("node_modules", ".venv"):
            if name in dirs or name in files:
                path = Path(folder) / name
                if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                    return True
        dirs[:] = [name for name in dirs if name not in {".git", "node_modules", ".venv"}
                   and not (Path(folder) / name).is_symlink()
                   and not getattr(Path(folder) / name, "is_junction", lambda: False)()]
    return False


def run(project: dict, record: dict, *, launch: Callable | None = None) -> dict:
    """명령은 현재 등록에서만 받고 성공 증거는 호출자가 임대 잠금 안에서 확정한다. `launch` 는 `_run_command` 에 넘긴다."""
    steps = commands(project, detached=bool(record.get("detached")))
    result = {"status": "not_needed" if not steps else "pending", "seconds": 0.0,
              "argv_sha256": argv_sha256(steps)}
    if not steps:
        return result
    started = time.monotonic()
    cwd = Path(record["path"])
    path = _log_path(record["worktree_id"])
    output = ""
    result["log"] = str(path.relative_to(storage.root())).replace("\\", "/")
    try:
        _checkpoint("pending", record)
        if _dependency_links(cwd):
            raise ValueError("Dependency folders must not be links")
        for index, step in enumerate(steps, 1):
            _checkpoint("before_step", record, step=index)
            env = person_env()
            env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
            output += f"Setup step {index}\n"
            try:
                completed = _run_command(step["argv"], cwd=cwd, env=env, timeout=step["timeout_s"], launch=launch)
            except subprocess.TimeoutExpired as exc:
                raw = exc.output or ""
                output += raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
                result.update(status="failed", reason="timeout", step=index)
                raise SetupError(f"Setup step {index} timed out. Try again.", result) from None
            except _Unstoppable as exc:
                output += exc.output
                result.update(status="failed", reason="leftover_processes", step=index)
                raise SetupError(f"Setup step {index} did not stop cleanly. Try again.", result) from None
            output += (completed.stdout or "") + (completed.stderr or "")
            # 원문을 먼저 자르면 비밀 토큰의 일부가 가림 규칙을 피할 수 있다.
            output = audit_text(output, data_root=storage.root(), workspace=cwd)[:MAX_LOG_BYTES]
            _write_log(path, output, cwd=cwd)
            if completed.returncode:
                result.update(status="failed", reason="exit_code", step=index, exit_code=completed.returncode)
                _log.warning(
                    "worktree setup step %s failed (worktree_id=%s, exit_code=%s)",
                    index,
                    record.get("worktree_id"),
                    completed.returncode,
                )
                raise SetupError(f"Setup step {index} failed. Try again.", result)
            _checkpoint("after_step", record, step=index)
        if _dependency_links(cwd):
            raise ValueError("Dependency folders must not be links")
        _checkpoint("before_success", record)
        result["status"] = "ok"
        return result
    except SetupError:
        raise
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        _log.warning(
            "worktree setup command could not run (worktree_id=%s, %s): %s",
            record.get("worktree_id"),
            type(exc).__name__,
            api_errors.redact_log_text(str(exc)),
        )
        result.update(status="failed", reason="command_unavailable")
        raise SetupError("Could not run setup. Try again.", result) from None
    finally:
        result["seconds"] = round(time.monotonic() - started, 3)
        _write_log(path, output, cwd=cwd)

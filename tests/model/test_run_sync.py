"""`cli_common.run_sync` — 인증 프로브·목록 명령·dsh 스택 덤프가 공유하는 동기 서브프로세스 한 벌.

모형은 python 이다(벤더 CLI·LLM 은 안 띄운다). 잠그는 것:

- 출력은 로캘이 아니라 UTF-8 로 읽는다(A-26 — 한국어 Windows 의 cp949 로 읽다 `UnicodeDecodeError` 가 나던 자리).
- stdin 은 DEVNULL — 대화형 프롬프트가 서버를 붙잡지 않는다.
- 타임아웃이면 트리째 끝내고 곧바로 `TimeoutExpired` — `subprocess.run` 은 파이프를 쥔 손자가 살아 있는 내내
  돌아오지 않았다(2026-09-25 모형 측정: timeout=1 이 8.2초).
- 미설치는 종전처럼 OSError, 못 펴는 shim 에 cmd 메타문자가 든 인자는 띄우기 전에 거부.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import _winexec
from backend.executor.adapters import cli_common
from backend.executor.adapters.cli_common import clean_env, run_sync

# venv 런처는 자기 잡을 따로 만든다 — 모형이 그 층을 타지 않게 기반 인터프리터를 쓴다
PY = getattr(sys, "_base_executable", None) or sys.executable
windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows 전용 동작")


def _alive(pid: int, *, wait_ms: int = 0) -> bool:
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.OpenProcess.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if not h:
        return False
    try:
        return k.WaitForSingleObject(h, wait_ms) == 0x102     # WAIT_TIMEOUT = 아직 산다
    finally:
        k.CloseHandle(h)


def _read_pid(pidfile: Path, secs: float = 10.0):
    end = time.time() + secs
    while time.time() < end:
        try:
            return int(pidfile.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            time.sleep(0.05)
    return None


def test_output_is_read_as_utf8_whatever_the_locale():
    code = ("import sys; sys.stdout.buffer.write('모델 목록\\n'.encode('utf-8') + b'\\xff tail\\n'); "
            "sys.stderr.buffer.write('경고\\n'.encode('utf-8'))")
    r = run_sync([PY, "-c", code], timeout=30, env=clean_env())
    assert r.returncode == 0
    assert r.stdout.splitlines() == ["모델 목록", "� tail"]      # 깨진 바이트는 예외가 아니라 대체 문자
    assert r.stderr.strip() == "경고"


def test_stdin_is_closed_and_env_cwd_are_passed(tmp_path):
    code = ("import os, sys; print(repr(sys.stdin.read())); print(os.getcwd()); "
            "print(os.environ.get('NABLA_AUDIT_RUN_SYNC'))")
    env = {**clean_env(), "NABLA_AUDIT_RUN_SYNC": "seen"}
    r = run_sync([PY, "-c", code], timeout=30, env=env, cwd=tmp_path)
    lines = r.stdout.splitlines()
    assert lines[0] == "''"                                          # 대화형 입력을 기다리지 않는다
    assert Path(lines[1]).resolve() == tmp_path.resolve()
    assert lines[2] == "seen"


def test_a_missing_executable_raises_oserror():
    with pytest.raises(OSError):
        run_sync(["nabla-audit-no-such-cli"], timeout=5, env=clean_env())


@windows_only
def test_an_unsafe_argument_to_an_unwrappable_shim_is_refused_before_launch(tmp_path):
    shim = tmp_path / "custom.cmd"
    marker = tmp_path / "ran.txt"
    shim.write_text(f"@echo off\r\necho ran> \"{marker}\"\r\n", encoding="utf-8")
    with pytest.raises(_winexec.UnsafeShimError):
        run_sync([str(shim), "models & whoami"], timeout=10, env=clean_env())
    assert not marker.exists()


@windows_only
def test_timeout_ends_the_tree_after_the_grandchild_is_ready(monkeypatch):
    """실제 트리를 띄우되 준비 신호 뒤에 타임아웃을 주입한다. PC 부하와 taskkill 기동 시간은 판정에 넣지 않는다."""
    ready = threading.Event()
    grand = ("import os, threading; print('grandchild-ready:' + str(os.getpid()), flush=True); "
             "threading.Event().wait()")
    child = ("import subprocess, threading\n"
             f"subprocess.Popen([{PY!r}, '-c', {grand!r}])\n"            # 표준 핸들 상속 = 우리 파이프를 쥔다
             "threading.Event().wait()\n")
    gpid = None
    child_pid = None
    original_drain = cli_common._drain_pipe
    original_wait = subprocess.Popen.wait

    def drain_ready(stream, sink):
        nonlocal gpid
        line = stream.readline()
        if line:
            sink.append(line)
            if line.startswith(b"grandchild-ready:"):
                gpid = int(line.split(b":", 1)[1])
                ready.set()
        original_drain(stream, sink)

    def timeout_after_ready(proc, timeout=None):
        nonlocal child_pid
        if child_pid is None and proc.args[1:] == ["-c", child]:
            child_pid = proc.pid
            assert ready.wait(30), "the grandchild did not signal readiness"
            assert gpid is not None and _alive(gpid)
            assert timeout == 2
            raise subprocess.TimeoutExpired(proc.args, timeout)
        return original_wait(proc, timeout=timeout)

    monkeypatch.setattr(cli_common, "_drain_pipe", drain_ready)
    monkeypatch.setattr(subprocess.Popen, "wait", timeout_after_ready)
    try:
        with pytest.raises(subprocess.TimeoutExpired) as failure:
            run_sync([PY, "-c", child], timeout=2, env=clean_env())
        assert failure.value.timeout == 2
        assert b"grandchild-ready:" in failure.value.output
        assert gpid is not None
        assert not _alive(gpid, wait_ms=30_000), "the grandchild survived the timeout"
        assert not _alive(child_pid, wait_ms=30_000), "the child survived the timeout"
    finally:
        for pid in (child_pid, gpid):
            if pid and _alive(pid):
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10)


@pytest.mark.parametrize("first_reader_delay", [0.25, 3.0, 10.0])
def test_pipe_readers_share_one_bounded_grace_period(monkeypatch, first_reader_delay):
    """가짜 시계로 EOF가 오지 않는 파이프도 공통 대기 상한을 넘지 않음을 잰다."""
    clock = 0.0
    waits = []
    monkeypatch.setattr(cli_common, "time", SimpleNamespace(monotonic=lambda: clock))

    class Reader:
        def __init__(self, delay):
            self.delay = delay

        def join(self, timeout):
            nonlocal clock
            waits.append(timeout)
            clock += min(self.delay, timeout)

    cli_common._join_readers([Reader(first_reader_delay), Reader(float("inf"))])
    grace = cli_common._EOF_GRACE_S
    assert waits == [grace, max(0.0, grace - first_reader_delay)]
    assert clock == grace


def test_a_background_grandchild_holding_the_pipes_does_not_turn_success_into_a_timeout(tmp_path):
    """V2-A-6 — 판정은 직계 자식의 종료다. 자식이 표준 핸들을 물려준 백그라운드 손자를 남기고 정상 종료하면, 예전엔
    `communicate()` 가 그 손자를 타임아웃까지 기다려 TimeoutExpired 를 내고 손자까지 죽였다(2차 감사: 8.0초)."""
    import signal

    pidfile = tmp_path / "grand.pid"
    grand = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    child = ("import subprocess, sys, time\n"
             f"subprocess.Popen([{PY!r}, '-c', {grand!r}])\n"         # 표준 핸들 상속 = 우리 파이프를 쥔다
             "print('done', flush=True)\n")
    started = time.time()
    gpid = None
    try:
        r = run_sync([PY, "-c", child], timeout=20, env=clean_env())
        elapsed = time.time() - started
        gpid = _read_pid(pidfile)
        assert r.returncode == 0 and "done" in r.stdout
        assert elapsed < 8, f"run_sync waited {elapsed:.1f}s for a grandchild after the child exited"
        assert gpid is not None
        if os.name == "nt":
            assert _alive(gpid), "a successful call killed the child's background process"
    finally:
        if gpid:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(gpid), "/T", "/F"], capture_output=True)
            else:
                try:
                    os.kill(gpid, signal.SIGKILL)
                except OSError:
                    pass

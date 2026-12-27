"""`run_cli` 의 프로세스 트리 회수(E-4, D117) — Windows 실프로세스로 잰다.

모형은 python 이다: 자식이 손자를 띄우고(손자는 자기 PID 를 파일에 적는다) 오래 잔다. 벤더 CLI·LLM 은
안 띄운다. 2026-09-25 감사에서 직계만 죽이는 회수가 손자를 살려 두는 것을 같은 모형으로 재현했다 —
Python 계열 CLI 는 자기 도구 자식을 스스로 정리하지 않는다. 여기서 잠그는 것은 셋이다.

- 타임아웃·취소는 **트리째** 끝낸다(호출 단위 Job Object).
- 정상 종료는 에이전트가 일부러 남긴 백그라운드 프로세스를 **죽이지 않는다**.
- 파이프를 쥔 손자 때문에 회수가 3초 대기로 늘어지지 않는다(잡이 손자까지 끝내므로 파이프가 닫힌다).
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _process_ready import start_timeout_after_ready, wait_for_ready
from backend.executor.adapters import cli_common
from backend.executor.adapters.cli_common import clean_env

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows Job Object 회수 — POSIX 는 종전대로 직계만")

# venv 런처는 자기 잡을 따로 만든다 — 모형이 그 층을 타지 않게 기반 인터프리터를 쓴다
PY = getattr(sys, "_base_executable", None) or sys.executable


def _alive(pid: int) -> bool:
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
        return k.WaitForSingleObject(h, 0) == 0x102     # WAIT_TIMEOUT = 아직 산다
    finally:
        k.CloseHandle(h)


def _wait_dead(pid: int, secs: float = 30.0) -> bool:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return not _alive(pid)


def _kill(pid) -> None:
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def _read_pid(pidfile: Path, secs: float = 10.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        try:
            return int(pidfile.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            time.sleep(0.05)
    return None


def _child(pidfile: Path, *, grand_secs: int, child_secs: int, hold_pipes: bool,
           release_file: Path | None = None) -> str:
    """자식 코드. `hold_pipes=True` 면 손자가 자식의 표준 핸들(= 우리 파이프)을 그대로 받는다.

    ⚠️ Windows 는 `close_fds=True` 여도 리다이렉트 없이 띄운 콘솔 자식에게 부모의 표준 핸들을 복제해 준다
    (2026-09-25 실측: 손자가 사는 15초 동안 `subprocess.run` 이 안 끝났다). 파이프를 안 쥐게 하려면 표준 핸들을
    명시적으로 DEVNULL 로 돌려야 한다.
    """
    grand = (f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid()) + '\\n'); "
             f"time.sleep({grand_secs})")
    redirect = "" if hold_pipes else ", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL"
    barrier = (f"while not Path({str(release_file)!r}).exists():\n    time.sleep(0.01)\n"
               if release_file is not None else "")
    return ("import subprocess, time\nfrom pathlib import Path\n"
            + barrier +
            f"subprocess.Popen([{PY!r}, '-c', {grand!r}]{redirect})\n"
            "print('spawned', flush=True)\n"
            f"time.sleep({child_secs})\n")


@pytest.fixture
def ready_tree(tmp_path, monkeypatch):
    pidfile = tmp_path / "grand.pid"
    release_file = tmp_path / "spawn-grandchild"
    # 잡 부착 뒤에 손자를 띄운다. 잡 부착 전의 후손은 아래 별도 시험이 잠근다.
    start_timeout_after_ready(monkeypatch, pidfile, release_file=release_file)
    return pidfile, release_file


@pytest.mark.parametrize("streaming", [True, False], ids=["streaming", "collect"])
async def test_timeout_ends_the_whole_tree(tmp_path, streaming, ready_tree, monkeypatch):
    pidfile, release_file = ready_tree
    closed = []
    close_transport = cli_common._close_transport

    def record_close(proc):
        closed.append(proc.pid)
        close_transport(proc)

    monkeypatch.setattr(cli_common, "_close_transport", record_close)
    res = await cli_common.run_cli(
        [PY, "-c", _child(pidfile, grand_secs=60, child_secs=60, hold_pipes=True, release_file=release_file)],
        cwd=tmp_path, env=clean_env(), timeout=2,
        on_line=(lambda _l: None) if streaming else None)
    grand = _read_pid(pidfile)
    try:
        assert res.timed_out
        assert grand is not None
        assert _wait_dead(grand), "the grandchild survived the timeout"
        # 총 벽시계 대신 실제 EOF를 잰다. 회수의 유예가 만료돼 파이프를 강제로 닫으면 실패다.
        assert closed == [], "the inherited pipes did not reach EOF during cleanup"
    finally:
        _kill(grand)


async def test_cancel_ends_the_whole_tree(tmp_path, ready_tree):
    pidfile, release_file = ready_tree
    collected = asyncio.Event()
    task = asyncio.create_task(cli_common.run_cli(
        [PY, "-c", _child(pidfile, grand_secs=60, child_secs=60, hold_pipes=False, release_file=release_file)],
        cwd=tmp_path, env=clean_env(), timeout=None, on_line=lambda _l: collected.set()))
    grand = None
    try:
        grand = int(await wait_for_ready(pidfile))
        await asyncio.wait_for(collected.wait(), 60)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert _wait_dead(grand), "the grandchild survived the stop"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        _kill(grand)


async def test_normal_exit_leaves_background_processes_alone(tmp_path):
    """성공한 호출은 에이전트가 일부러 띄워 둔 서버(파이프를 안 쥔)를 죽이지 않는다 — 잡은 핸들만 닫힌다."""
    pidfile = tmp_path / "grand.pid"
    res = await cli_common.run_cli(
        [PY, "-c", _child(pidfile, grand_secs=30, child_secs=0, hold_pipes=False)],
        cwd=tmp_path, env=clean_env(), timeout=20, on_line=lambda _l: None)
    grand = _read_pid(pidfile)
    try:
        assert res.returncode == 0 and "spawned" in res.stdout
        assert grand is not None and _alive(grand)
    finally:
        _kill(grand)


# ── 두 회수 수단을 따로 잰다(2차 감사 테스트 품질·V2-A-5) ────────────────────────────────
# 위 테스트는 잡과 taskkill 이 함께 도는 경로라 한쪽이 망가져도 다른 쪽이 가려 초록이었다. 여기서는 하나씩 끈다.
async def _timeout_with_grandchild(tmp_path: Path, ready_tree) -> tuple[object, "int | None"]:
    pidfile, release_file = ready_tree
    res = await cli_common.run_cli(
        [PY, "-c", _child(pidfile, grand_secs=60, child_secs=60, hold_pipes=False, release_file=release_file)],
        cwd=tmp_path, env=clean_env(), timeout=2, on_line=lambda _l: None)
    return res, _read_pid(pidfile)


async def test_the_job_alone_ends_the_tree(tmp_path, monkeypatch, ready_tree):
    async def no_taskkill(pid):
        return None

    monkeypatch.setattr(cli_common, "_taskkill_tree", no_taskkill)
    res, grand = await _timeout_with_grandchild(tmp_path, ready_tree)
    try:
        assert res.timed_out and grand is not None
        assert _wait_dead(grand), "the job did not end the grandchild"
    finally:
        _kill(grand)


async def test_the_taskkill_fallback_alone_ends_the_tree(tmp_path, monkeypatch, ready_tree):
    from backend import _winexec

    monkeypatch.setattr(_winexec.ProcessTree, "attach", classmethod(lambda cls, pid: None))
    res, grand = await _timeout_with_grandchild(tmp_path, ready_tree)
    try:
        assert res.timed_out and grand is not None
        assert _wait_dead(grand), "taskkill /T did not end the grandchild"
    finally:
        _kill(grand)


async def test_a_grandchild_spawned_before_the_job_attach_is_still_ended(tmp_path, monkeypatch):
    """V2-A-5 — 잡은 자식이 들어간 뒤의 자손만 담는다. 손자의 준비 뒤 attach 하면 손자가 잡 밖이라 예전엔 살아남았다:
    잡이 있으면 taskkill 을 안 불렀다. 이제 직계가 살아 있는 동안 taskkill /T 가 먼저 돈다."""
    from backend import _winexec

    real_attach = _winexec.ProcessTree.attach.__func__
    pidfile = tmp_path / "grand.pid"

    def late_attach(cls, pid):
        grand = _read_pid(pidfile, secs=60)
        assert grand is not None and _alive(grand), "the grandchild must be alive before the job attach"
        return real_attach(cls, pid)

    monkeypatch.setattr(_winexec.ProcessTree, "attach", classmethod(late_attach))
    start_timeout_after_ready(monkeypatch, pidfile)
    child = _child(pidfile, grand_secs=60, child_secs=60, hold_pipes=False)
    res = await cli_common.run_cli([PY, "-c", child], cwd=tmp_path, env=clean_env(), timeout=3,
                                   on_line=lambda _l: None)
    grand = _read_pid(pidfile)
    try:
        assert res.timed_out and grand is not None
        assert _wait_dead(grand), "a grandchild spawned before the job attach survived the timeout"
    finally:
        _kill(grand)


def test_the_usage_poll_ends_the_whole_tree_on_timeout(tmp_path, monkeypatch):
    """`agy -p /usage` 는 폴링마다 뜬다 — 시간을 넘긴 호출의 후손이 남으면 주기마다 쌓인다. `.cmd` 를 지나는 모양이 가장 나쁘다: 직계는 cmd.exe 뿐이다."""
    from backend import usage

    pidfile = tmp_path / "grand.pid"
    script = tmp_path / "fake_agy.py"
    script.write_text(_child(pidfile, grand_secs=60, child_secs=60, hold_pipes=False), encoding="utf-8")
    shim = tmp_path / "agy.cmd"
    shim.write_text(f'@echo off\r\n"{PY}" "{script}" %*\r\n', encoding="utf-8")
    monkeypatch.setattr(usage.shutil, "which", lambda name, *a, **k: str(shim))
    monkeypatch.setattr(usage, "AGY_USAGE_TIMEOUT", 3)
    grand = None
    try:
        started = time.monotonic()
        with pytest.raises(subprocess.TimeoutExpired):
            usage._fetch_antigravity_quota()
        assert time.monotonic() - started < 20, "the poll thread stayed blocked on the process it had timed out"
        grand = _read_pid(pidfile)
        assert grand is not None
        assert _wait_dead(grand, 8), "the timed-out usage lookup left a process behind"
    finally:
        _kill(grand)

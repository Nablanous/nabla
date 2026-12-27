"""`run_cli` 의 파이프 수거 — stdin 동시 쓰기(A-10)와 자식 종료 뒤 유한 유예(A-11). 실프로세스(python 모형).

- A-10: 예전엔 stdin 을 다 쓰고 나서 읽기 시작했다. 자식이 stdin 을 안 읽고 오류로 끝나면 64KB 가 넘는
  프롬프트에서 `BrokenPipeError` 가 자식의 진짜 stderr 를 가렸고(2026-09-25 재현: 한국어 4만 자), 자식이
  stdin 을 읽기 전에 많이 출력하면 서로를 기다리며 멈췄다.
- A-11: 완료 판정이 "자식 종료" 가 아니라 "파이프 EOF" 였다. 파이프를 쥔 손자(에이전트가 띄운 백그라운드
  서버)가 있으면 답을 다 낸 노드가 그 손자가 끝날 때까지 안 끝났다(모형: 자식 0초, 반환 8.1초).
벤더 CLI·LLM 은 안 띄운다.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _process_ready import start_timeout_after_ready, wait_for_ready
from backend.executor.adapters import cli_common
from backend.executor.adapters.cli_common import clean_env

PY = getattr(sys, "_base_executable", None) or sys.executable
STREAMING = pytest.mark.parametrize("streaming", [True, False], ids=["streaming", "collect"])


def _kill(pid) -> None:
    if not pid:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _read_pid(pidfile: Path, secs: float = 10.0):
    end = time.time() + secs
    while time.time() < end:
        try:
            return int(pidfile.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            time.sleep(0.05)
    return None


async def test_someone_can_stand_in_for_the_process(tmp_path):
    """함께 쓰는 프로세스가 대신 할 수 있다(D853) — 맡지 않으면 종전대로 띄우고, 그 밖에서는 묻지도 않는다."""
    asked = []

    async def stand_in(args, **given):
        asked.append((args, given))
        return cli_common.ProcResult(0, "someone else", "", 0.1) if len(asked) == 1 else None

    async def call():
        return (await cli_common.run_cli([PY, "-c", "print('the process')"], cwd=tmp_path, env=clean_env(), input_text="hi", timeout=30)).stdout.strip()
    with cli_common.standing_in(stand_in):
        got = [await call(), await call()]
    assert [*got, await call()] == ["someone else", "the process", "the process"]
    assert len(asked) == 2 and asked[0][0][0] == PY and {k: asked[0][1][k] for k in ("cwd", "input_text", "timeout", "on_line")} == {"cwd": tmp_path, "input_text": "hi", "timeout": 30, "on_line": None}


@STREAMING
async def test_a_cli_that_dies_before_reading_stdin_reports_its_own_error(tmp_path, streaming):
    code = "import sys; sys.stderr.write('error: unexpected argument --foo\\n'); sys.exit(2)"
    res = await cli_common.run_cli([PY, "-c", code], cwd=tmp_path, env=clean_env(),
                                   input_text="가" * 40_000, timeout=30,
                                   on_line=(lambda _l: None) if streaming else None)
    assert res.returncode == 2
    assert "unexpected argument --foo" in res.stderr


@STREAMING
async def test_a_child_that_writes_before_reading_stdin_does_not_deadlock(tmp_path, streaming):
    code = ("import sys\n"
            "sys.stdout.write('x' * 262144 + '\\n'); sys.stdout.flush()\n"
            "data = sys.stdin.buffer.read()\n"
            "print('LEN=%d' % len(data), flush=True)\n")
    started = time.time()
    res = await cli_common.run_cli([PY, "-c", code], cwd=tmp_path, env=clean_env(),
                                   input_text="y" * 1_048_576, timeout=30,
                                   on_line=(lambda _l: None) if streaming else None)
    assert not res.timed_out and res.returncode == 0, res.stderr[-300:]
    assert "LEN=1048576" in res.stdout
    assert time.time() - started < 20


@STREAMING
async def test_a_grandchild_holding_the_pipes_does_not_hold_the_node(tmp_path, monkeypatch, streaming):
    monkeypatch.setattr(cli_common, "_EOF_GRACE_S", 0.5)
    pidfile = tmp_path / "grand.pid"
    grand = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(30)"
    code = ("import subprocess\n"
            f"subprocess.Popen([{PY!r}, '-c', {grand!r}])\n"
            "print('child done', flush=True)\n")
    started = time.time()
    res = await cli_common.run_cli([PY, "-c", code], cwd=tmp_path, env=clean_env(), timeout=25,
                                   on_line=(lambda _l: None) if streaming else None)
    grand_pid = _read_pid(pidfile)
    try:
        assert not res.timed_out and res.returncode == 0
        assert "child done" in res.stdout
        assert time.time() - started < 10, "the node waited for the grandchild"
    finally:
        _kill(grand_pid)


def test_timeouts_and_cancels_leave_no_unretrieved_gather_exception(tmp_path, caplog, monkeypatch):
    """2차 감사 V2-A-4 — 타임아웃·취소로 끊긴 펌프 gather 가 CancelledError 를 예외로 든 채 버려져, 호출마다
    "_GatheringFuture exception was never retrieved" 가 asyncio 로그에 남았다(옛 코드에서 두 줄)."""
    import asyncio
    import gc
    import logging

    async def main():
        ready = tmp_path / "timeout.ready"
        code = f"import time; from pathlib import Path; Path({str(ready)!r}).write_text('ready\\n'); time.sleep(30)"
        with monkeypatch.context() as timed_patch:
            start_timeout_after_ready(timed_patch, ready)
            timed = await cli_common.run_cli([PY, "-c", code], cwd=tmp_path, env=clean_env(),
                                             timeout=0.5, on_line=lambda _l: None)
        assert timed.timed_out
        ready = tmp_path / "cancel.ready"
        code = f"import time; from pathlib import Path; Path({str(ready)!r}).write_text('ready\\n'); time.sleep(30)"
        task = asyncio.create_task(cli_common.run_cli([PY, "-c", code], cwd=tmp_path,
                                                      env=clean_env(), timeout=None))
        try:
            await wait_for_ready(ready)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    with caplog.at_level(logging.ERROR, logger="asyncio"):
        asyncio.run(main())
        gc.collect()
    assert "never retrieved" not in caplog.text, caplog.text


@STREAMING
async def test_timeout_preserves_collected_stdout_and_stderr(tmp_path, streaming, monkeypatch):
    ready = tmp_path / "output.ready"
    code = ("import sys,time; from pathlib import Path; print('partial answer',flush=True); "
            "print('provider retry notice',file=sys.stderr,flush=True); "
            f"Path({str(ready)!r}).write_text('ready\\n'); time.sleep(30)")
    start_timeout_after_ready(monkeypatch, ready)
    lines, errors = [], []
    result = await cli_common.run_cli([PY, '-c', code], cwd=tmp_path, env=clean_env(), timeout=2,
        on_line=lines.append if streaming else None,
        on_stderr_line=errors.append if streaming else None)
    assert result.timed_out and result.returncode == -1
    assert result.stdout.strip() == 'partial answer'
    assert result.stderr.strip() == 'provider retry notice'
    if streaming:
        assert lines == ['partial answer'] and errors == ['provider retry notice']

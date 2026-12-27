"""세션을 되풀이해 열고 닫아도 프로세스가 남지 않는다 — Windows 실프로세스 회귀 시험.

모형은 2026-11-02 에 실제 codex 에서 잰 모양이다. PTY 가 쥔 직계는 래퍼(`codex.js`)이고 그 아래에 실제 CLI 와 창 없는 MCP 자손이 있다. `/exit` 는 래퍼만 끝내서 직계가 죽은 세션으로
보이는데 실제 CLI 와 자손은 살아 있었고, 세션이 대장에서 빠진 뒤로는 거둘 길이 없었다. 벤더 CLI 는 띄우지 않는다 — 잠자는 python 뿐이다.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import pytest

from _session_cleanup_helpers import terminal_registry  # noqa: F401
from backend.terminal import session as term

pytestmark = pytest.mark.skipif(os.name != "nt", reason="ConPTY · Job Object — Windows 전용")

# venv 런처는 자기 잡을 따로 만든다 — 모형이 그 층을 타지 않게 기반 인터프리터를 쓴다
PY = getattr(sys, "_base_executable", None) or sys.executable
CYCLES = 3

CLI = """
import os, subprocess, sys, time
mcp = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], creationflags=0x08000000,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
open(sys.argv[1], 'w').write(f'{os.getpid()} {mcp.pid}')
time.sleep(120)
"""
WRAPPER = """
import pathlib, subprocess, sys, time
subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]], creationflags=0x08000000,
                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
pids = pathlib.Path(sys.argv[2])
while not pids.exists() or not pids.read_text().strip():
    time.sleep(0.02)
time.sleep(float(sys.argv[3]))
"""


def _alive(pid: int) -> bool:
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


def _wait(predicate, secs: float = 10.0) -> bool:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return bool(predicate())


def _kill(pids: list[int]) -> None:
    for pid in pids:
        if _alive(pid):
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)


def _console_hosts() -> int:
    """이 프로세스가 ConPTY 로 띄운 콘솔 호스트 수 — 닫힌 세션의 것이 쌓이면 늘어난다."""
    text = subprocess.run(["powershell", "-NoProfile", "-Command",
                           f"@(Get-CimInstance Win32_Process -Filter 'ParentProcessId={os.getpid()}' | "
                           "Where-Object Name -match 'OpenConsole|conhost').Count"],
                          capture_output=True, text=True, timeout=30).stdout
    return int(text.strip() or 0)


def _open(tmp_path: Path, index: int, wrapper_secs: float) -> tuple[term.TerminalSession, list[int]]:
    folder = tmp_path / str(index)
    folder.mkdir()
    cli, wrapper, pids = folder / "cli.py", folder / "wrapper.py", folder / "pids.txt"
    cli.write_text(CLI, encoding="utf-8")
    wrapper.write_text(WRAPPER, encoding="utf-8")
    s = term.open_session([PY, str(wrapper), str(cli), str(pids), str(wrapper_secs)], cwd=folder, label="leak-test")
    assert _wait(lambda: pids.exists() and len(pids.read_text().split()) == 2, 30), "the fake CLI never started"
    return s, [int(p) for p in pids.read_text().split()]


@pytest.mark.parametrize("how", ["the person closes a live session", "the CLI ends and the reaper collects it"])
def test_repeated_sessions_leave_no_process_behind(tmp_path, terminal_registry, how):
    before = _console_hosts()
    seen: list[int] = []
    try:
        for index in range(CYCLES):
            live = how.startswith("the person")
            s, pids = _open(tmp_path, index, 120 if live else 0)
            seen += pids
            assert all(_alive(p) for p in pids), "the fake CLI and its server should be up"
            if live:
                assert terminal_registry.close(s.id)
            else:
                assert _wait(lambda: not s.alive, 15), "the wrapper never ended"
                assert all(_alive(p) for p in pids), "the wrapper's end should leave the real CLI running, as codex does"
                assert terminal_registry.reap_dead() == 1
            assert _wait(lambda: not any(_alive(p) for p in pids)), f"cycle {index} left {[p for p in pids if _alive(p)]} behind"
        s = None
        assert _wait(lambda: _console_hosts() <= before, 20), "console hosts of closed sessions piled up"
    finally:
        _kill(seen)

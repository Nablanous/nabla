"""PTY 세션을 닫으면 TUI 의 자손까지 끝난다 — 창 없이 띄운 자손 포함 (V2-E-15, E-4 의 PTY 쪽).

2차 감사 `v2_pty_tree.py`: `close(wait=True)` 뒤 콘솔을 물려받은 손자는 죽었지만 CREATE_NO_WINDOW 손자(에이전트가 띄우는
개발 서버·도구 모양)는 살아 있었다 — ConPTY 의 terminate 는 TUI 하나만 끝낸다. 모형은 잠자는 python 뿐이다(벤더 CLI 없음).
"""
from __future__ import annotations

import os
import asyncio
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _session_cleanup_helpers import finished_clock, terminal_registry  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != "nt", reason="ConPTY·Job Object — Windows 전용")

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


def _dead_within(pid: int, secs: float = 6.0) -> bool:
    end = time.time() + secs
    while time.time() < end:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return not _alive(pid)


def _fake_tui(tmp_path: Path, *, tui_secs: int) -> tuple[Path, Path]:
    pids = tmp_path / "pids.txt"
    script = tmp_path / "fake_tui.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "a = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        "b = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], creationflags=0x08000000,\n"
        "                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"open({str(pids)!r}, 'w').write(f'{{a.pid}} {{b.pid}}')\n"
        "print('fake tui ready', flush=True)\n"
        f"time.sleep({tui_secs})\n", encoding="utf-8")
    return script, pids


def _read_pids(pids: Path, secs: float = 20.0) -> list[int]:
    end = time.time() + secs
    while time.time() < end:
        try:
            return [int(x) for x in pids.read_text(encoding="utf-8").split()]
        except (OSError, ValueError):
            time.sleep(0.1)
    return []


def _kill(pids: list[int]) -> None:
    for pid in pids:
        if _alive(pid):
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)


def test_closing_a_live_session_ends_the_windowless_grandchild_too(tmp_path):
    from backend.terminal import session as term

    script, pids_file = _fake_tui(tmp_path, tui_secs=120)
    s = term.TerminalSession([PY, str(script)], cwd=tmp_path, label="tree-test").start()
    pids: list[int] = []
    try:
        pids = _read_pids(pids_file)
        assert len(pids) == 2 and all(_alive(p) for p in pids)
        s.close(wait=True)
        console, windowless = pids
        assert _dead_within(console), "the console-attached grandchild survived close()"
        assert _dead_within(windowless), "the CREATE_NO_WINDOW grandchild survived close()"
    finally:
        s.close(wait=True)
        _kill(pids)


def test_a_shell_that_exited_on_its_own_leaves_its_background_process_alone(tmp_path):
    """사람이 쓰던 셸이 끝나도 그 사람이 띄워 둔 백그라운드 프로세스는 회수 때 죽이지 않는다 — run_cli 의 정상 종료와 같은 규칙이다."""
    from backend.terminal import session as term

    script, pids_file = _fake_tui(tmp_path, tui_secs=0)
    s = term.TerminalSession([PY, str(script)], cwd=tmp_path, label="tree-test", keep_background=True).start()
    pids: list[int] = []
    try:
        pids = _read_pids(pids_file)
        assert len(pids) == 2
        end = time.time() + 15
        while s.alive and time.time() < end:
            time.sleep(0.1)
        s.close(wait=True)
        assert _alive(pids[1]), "a finished shell's windowless background process was killed at close()"
    finally:
        _kill(pids)


def test_an_agent_tui_that_exited_on_its_own_leaves_only_its_windows(tmp_path):
    """에이전트 TUI 의 직계는 래퍼일 수 있다 — codex 의 `/exit` 는 `codex.js` 와 중간 `codex.exe` 만 끝내고 실제 CLI · MCP 자손 아홉을 남겼다(2026-11-02 실측, 60초 뒤에도
    그대로였고 세션이 대장에서 빠진 뒤로는 거둘 길이 없었다). 그래서 닫을 때 콘솔 프로그램은 하나도 남기지 않는다. CLI 가 연 창(브라우저)은 사람이 보는 것이라 둔다."""
    from backend.terminal import session as term

    script, pids_file, _done = _fake_login(tmp_path, login_secs=0)
    s = term.TerminalSession([PY, str(script)], cwd=tmp_path, label="agent-tui").start()
    pids: list[int] = []
    try:
        pids = [int(p) for p in _read_number_file(pids_file)]
        assert len(pids) == 4
        end = time.time() + 15
        while s.alive and time.time() < end:
            time.sleep(0.1)
        _cli, console, windowless, window = pids
        s.close(wait=True)
        assert _dead_within(console), "the console-attached descendant outlived the session"
        assert _dead_within(windowless), "the CREATE_NO_WINDOW descendant outlived the session"
        assert _alive(window), "closing the finished session killed a window the CLI opened"
    finally:
        s.close(wait=True)
        _kill(pids)


def _fake_login(tmp_path: Path, *, login_secs: int) -> tuple[Path, Path, Path]:
    """로그인 CLI 모형 — 콘솔 자손 · 창 없는 자손 · 창(GUI) 자손(pythonw, OAuth 를 연 브라우저 자리)을 띄워 pid 를 적고, 끝나기 직전 시각을 적는다."""
    pids = tmp_path / "pids.txt"
    done = tmp_path / "done.txt"
    script = tmp_path / "fake_login.py"
    pyw = str(Path(PY).with_name("pythonw.exe"))
    script.write_text(
        "import os, subprocess, sys, time\n"
        "sleep = ['-c', 'import time; time.sleep(120)']\n"
        "a = subprocess.Popen([sys.executable, *sleep])\n"
        "b = subprocess.Popen([sys.executable, *sleep], creationflags=0x08000000,\n"
        "                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"c = subprocess.Popen([{pyw!r}, *sleep])\n"
        f"open({str(pids)!r}, 'w').write(f'{{os.getpid()}} {{a.pid}} {{b.pid}} {{c.pid}}')\n"
        f"time.sleep({login_secs})\n"
        f"open({str(done)!r}, 'w').write(str(time.time()))\n"
        "print('Login successful', flush=True)\n", encoding="utf-8")
    return script, pids, done


def _read_number_file(path: Path, secs: float = 20.0) -> list[float]:
    end = time.time() + secs
    while time.time() < end:
        try:
            values = [float(x) for x in path.read_text(encoding="utf-8").split()]
            if values:
                return values
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    return []


def test_a_login_session_that_ends_on_its_own_leaves_no_console_process_but_keeps_the_window(tmp_path):
    """로그인 창(D474)은 잠깐 쓰는 터미널이다 — CLI 가 스스로 끝나면 콘솔 자손 · 창 없는 자손이 곧바로 끝나고, OAuth 를 연 브라우저 같은 창은 남는다.
    끝 표지(종료 코드)도 pywinpty 의 늦은 EOF(끝난 뒤 5초)를 기다리지 않는다 — 창이 성공을 보고 바로 닫힌다."""
    from backend.terminal import session as term

    script, pids_file, done_file = _fake_login(tmp_path, login_secs=0)
    s = term.TerminalSession([PY, str(script)], cwd=tmp_path, label="login-tree", login="probe").start()
    pids: list[int] = []
    try:
        pids = [int(p) for p in _read_number_file(pids_file)]
        assert len(pids) == 4
        (cli_end,) = _read_number_file(done_file)
        end = time.time() + 15
        while s.exitstatus is None and time.time() < end:
            time.sleep(0.05)
        assert s.exitstatus == 0, "the exit code of the sign-in never arrived"
        assert s.exited_at - cli_end < 3.0, f"the end of the sign-in arrived {s.exited_at - cli_end:.1f}s after the CLI ended"
        _cli, console, windowless, window = pids
        assert _dead_within(console), "the console-attached grandchild outlived the sign-in"
        assert _dead_within(windowless), "the CREATE_NO_WINDOW grandchild outlived the sign-in"
        assert _alive(window), "the window the CLI opened (the browser's place) was killed"
        s.close(wait=True)
        assert _alive(window), "closing the finished sign-in killed the window it opened"
    finally:
        s.close(wait=True)
        _kill(pids)


def test_ending_a_login_tree_never_touches_a_process_outside_its_job(monkeypatch):
    """잡의 프로세스 목록은 읽는 순간의 것이다 — 그 뒤 끝난 프로세스의 PID 를 다른 프로세스가 받았어도 그 프로세스는 끝내지 않는다.
    끝내기 전에 연 핸들이 지금도 그 잡 안인지 다시 잰다. 낡은 목록은 잡 밖 프로세스의 PID 를 섞어 흉내 낸다."""
    from backend import _winexec

    sleep = [PY, "-c", "import time; time.sleep(120)"]
    inside, outside = subprocess.Popen(sleep), subprocess.Popen(sleep)
    tree = _winexec.ProcessTree.attach(inside.pid)
    try:
        assert tree is not None
        monkeypatch.setattr(_winexec.ProcessTree, "pids", lambda self: [inside.pid, outside.pid])
        assert tree.end_console() == 1
        assert _dead_within(inside.pid), "the console process in the job outlived end_console()"
        assert _alive(outside.pid), "end_console() ended a process outside the job"
    finally:
        if tree is not None:
            tree.close()
        _kill([inside.pid, outside.pid])


def test_closing_a_live_login_session_ends_its_console_processes_and_spares_its_window(tmp_path):
    """사람이 로그인 도중 창을 닫았다 — CLI 와 콘솔 자손은 끝나고, 이미 띄운 브라우저 창은 사람의 것이라 둔다."""
    from backend.terminal import session as term

    script, pids_file, _done = _fake_login(tmp_path, login_secs=120)
    s = term.TerminalSession([PY, str(script)], cwd=tmp_path, label="login-tree", login="probe").start()
    pids: list[int] = []
    try:
        pids = [int(p) for p in _read_number_file(pids_file)]
        assert len(pids) == 4 and all(_alive(p) for p in pids)
        s.close(wait=True)
        cli, console, windowless, window = pids
        assert _dead_within(cli), "the sign-in CLI survived close()"
        assert _dead_within(console), "the console-attached grandchild survived close()"
        assert _dead_within(windowless), "the CREATE_NO_WINDOW grandchild survived close()"
        assert _alive(window), "closing the sign-in killed the window it opened"
    finally:
        s.close(wait=True)
        _kill(pids)


def test_finished_grace_closes_the_windowless_grandchild_and_clears_the_buffer(tmp_path, terminal_registry, finished_clock):
    """러너의 유예 콜백도 사용자 close와 같은 세션 Job을 지나야 한다(WL1)."""
    from backend.executor.sessions import PtySession
    from backend.terminal import session as term
    from _m2_helpers import make_runner, node, team
    from _session_cleanup_helpers import finish_transcript

    script, pids_file = _fake_tui(tmp_path, tui_secs=120)
    pids = []

    async def go():
        nonlocal pids
        runner = make_runner(team([node("worker", transport="pty", harness_mode="inherit")], [], "worker"), tmp_path)
        runner._finished_grace_s = 30
        path = tmp_path / "terminals" / "worker.grace.ansi"
        session = term.open_session([PY, str(script)], cwd=tmp_path, label="tree-grace-test",
                                    run_id=runner.run_id, node_id="worker", transcript=path)
        try:
            pids = await asyncio.to_thread(_read_pids, pids_file)
            assert len(pids) == 2, f"fake TUI did not initialize: exitstatus={session._pty.exitstatus}"
            assert all(_alive(pid) for pid in pids)
            wrapper = PtySession({"id": "fake", "launch": ["unused"]}, run_id=runner.run_id, node_id="worker")
            wrapper.session = session
            runner._sessions["node:worker:fixture"] = wrapper
            await runner._set_state("worker", "done")
            finished_clock.advance(30)
            assert terminal_registry.get(session.id) is None and not session.alive and session.buffer() == ""
            assert all(await asyncio.gather(*(asyncio.to_thread(_dead_within, pid) for pid in pids))), "a grandchild survived the finished grace"
            finish_transcript(session)
            assert path.is_file() and path.with_suffix(".json").is_file()
        finally:
            runner._close_sessions()
            session.close(wait=True)

    try:
        asyncio.run(go())
    finally:
        _kill(pids)

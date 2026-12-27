"""수명 시험의 PTY 모형 - 실제 프로세스나 벤더 자격을 열지 않는다."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from backend import terminal
from backend.terminal import session as term


class FinishedClock:
    """유예 타이머만 가로채 시험이 직접 시간을 넘긴다. asyncio의 실제 제한 시간은 그대로 둔다."""

    def __init__(self):
        self.now = 0
        self.timers = []
        self.scheduled = {}

    def call_later(self, delay, callback, *args):
        handle = asyncio.Handle(callback, args, asyncio.get_running_loop())
        self.timers.append((self.now + delay, handle, callback, args))
        self.scheduled.setdefault(args[0], asyncio.Event()).set()
        return handle

    async def wait_for(self, nid):
        await asyncio.wait_for(self.scheduled.setdefault(nid, asyncio.Event()).wait(), 5)

    def advance(self, seconds):
        self.now += seconds
        due = [timer for timer in self.timers if timer[0] <= self.now]
        self.timers = [timer for timer in self.timers if timer[0] > self.now]
        for _deadline, handle, callback, args in due:
            if not handle.cancelled():
                callback(*args)


@pytest.fixture
def finished_clock(monkeypatch):
    from backend.executor.team_runner import TeamRunner

    clock = FinishedClock()
    original = asyncio.BaseEventLoop.call_later

    def call_later(loop, delay, callback, *args, context=None):
        if getattr(callback, "__func__", None) is TeamRunner._reap_finished_session:
            return clock.call_later(delay, callback, *args)
        return original(loop, delay, callback, *args, context=context)

    monkeypatch.setattr(asyncio.BaseEventLoop, "call_later", call_later)
    return clock


class MemoryPty:
    def __init__(self):
        self.live = True
        self.exitstatus = None
        self.inputs: list[str] = []
        self.sizes: list[tuple[int, int]] = []
        self.terminations: list[bool] = []

    def isalive(self):
        return self.live

    def write(self, text):
        self.inputs.append(text)

    def setwinsize(self, rows, cols):
        self.sizes.append((rows, cols))

    def terminate(self, force=False):
        self.terminations.append(force)
        self.live = False


@pytest.fixture
def terminal_registry(monkeypatch):
    registry = term._Registry()
    monkeypatch.setattr(term, "registry", registry)
    monkeypatch.setattr(terminal, "registry", registry)
    yield registry
    registry.close_all()


def memory_terminal(tmp_path: Path, registry, **kwargs):
    session = term.TerminalSession([sys.executable], cwd=tmp_path, env=kwargs.pop("env", {}), **kwargs)
    session._pty = MemoryPty()
    return registry.add(session)


def finish_transcript(session):
    worker = session._transcript_thread
    assert worker is not None, "run 터미널의 close가 기록 스레드를 시작하지 않았다"
    worker.join(timeout=3)
    assert not worker.is_alive(), "기록 쓰기가 끝나지 않았다"

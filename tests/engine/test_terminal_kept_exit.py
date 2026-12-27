"""끝난 뒤 결과를 남겨 두는 세션(`TerminalSession.keep_exited` — 설치 · 갱신 창, D519)과 읽기 스레드의 경합.

프로세스가 끝나도 읽기 스레드(`_pump`)는 마지막 읽기에서 EOF 를 받고 종료 코드를 기다린 뒤에야 끝 시각(`exited_at`)을 적는다. 그 사이에 회수
(`reap_dead` · `reap_idle`)가 먼저 돌면 끝 시각이 없다. 예전에는 그때 마지막 출력 시각부터 기한을 재서, 기한보다 오래 조용하던 설치(긴 내려받기)는 끝나자마자
결과를 잃었다(PR #284 리뷰 3회차). 이제 회수가 끝을 처음 본 시각부터 잰다.

실제 `_pump` 를 돌리되 가짜 PTY 의 `read` 를 붙잡아 "죽었지만 끝 시각은 아직" 인 틈을 만든다 — 실제 프로세스 · 셸 · 설치 프로그램은 띄우지 않는다.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from backend import agent_setup
from backend.terminal import session as term

KEEP = agent_setup.EXIT_KEEP


@pytest.fixture
def held_pty(monkeypatch):
    """`read` 가 놓아 줄 때까지 붙잡혀 있는 가짜 PTY — 놓으면 EOF 다. `live` 를 내리면 프로세스가 끝난 것이다."""
    release = threading.Event()
    pty = SimpleNamespace(live=True, pid=None, exitstatus=0, release=release)
    pty.isalive = lambda: pty.live
    pty.terminate = lambda force=False: setattr(pty, "live", False)
    pty.setwinsize = lambda rows, cols: None
    pty.write = lambda data: None

    def read(size=4096):
        release.wait(20)
        raise EOFError

    pty.read = read
    monkeypatch.setattr(term, "_spawn", lambda *args: pty)
    yield pty
    release.set()
    term.registry.close_all()


def _wait_exit_note(s, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while s.exit_note is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert s.exit_note is not None, "the reader thread never recorded the end"


def test_a_quiet_setup_that_ends_before_its_end_time_is_written_keeps_its_result(held_pty, tmp_path):
    s = term.open_session(["fixture-installer"], cwd=tmp_path / "cwd", keep_exited=KEEP)
    quiet = time.time() - 2 * KEEP
    s.last_output_at = s.detached_at = quiet          # 기한보다 오래 조용했고 보는 사람도 없다(긴 내려받기)
    held_pty.live = False                             # 끝났다 — 읽기 스레드는 아직 마지막 읽기에 붙잡혀 끝 시각을 적지 않았다
    assert not s.alive and s.exited_at is None

    assert term.registry.reap_dead() == 0             # 목록 읽기 · 주기 회수가 먼저 돌았다 — 마지막 출력부터 재면 여기서 거둬졌다
    assert term.registry.get(s.id) is s
    seen = s.exit_seen_at
    assert seen is not None and time.time() - seen < 5   # 기한은 회수가 끝을 처음 본 때부터다
    assert term.registry.reap_dead(now=seen + KEEP - 1) == 0

    held_pty.release.set()                            # 읽기 스레드가 EOF 를 받고 끝 시각과 종료 코드를 적는다
    _wait_exit_note(s)
    assert s.exited_at is not None and s.exitstatus == 0
    assert s.exit_seen_at == seen                     # 처음 본 시각은 그대로 남고, 더 이른 쪽이 기한의 출발이다
    assert term.registry.reap_dead() == 0 and term.registry.get(s.id) is s
    assert term.registry.reap_dead(now=min(seen, s.exited_at) + KEEP) == 1
    assert term.registry.get(s.id) is None


def test_an_end_that_is_never_written_still_has_a_bounded_keep(held_pty, tmp_path):
    """읽기 스레드가 끝 시각을 끝내 못 적어도(붙잡힌 채) 처음 본 때부터의 기한이 지나면 거둔다 — 보관이 영원해지지 않는다."""
    s = term.open_session(["fixture-installer"], cwd=tmp_path / "cwd", keep_exited=KEEP)
    held_pty.live = False
    assert term.registry.reap_dead() == 0
    seen = s.exit_seen_at
    assert s.exited_at is None and seen is not None
    assert term.registry.reap_dead(now=seen + KEEP) == 1
    assert term.registry.get(s.id) is None


def test_a_plain_terminal_is_still_reaped_as_soon_as_it_ends(held_pty, tmp_path):
    """보관 기한이 없는 보통 터미널은 그대로다 — 끝 시각을 적기 전에도 죽었으면 바로 거두고, 처음 본 시각을 적지도 않는다."""
    s = term.open_session(["fixture-shell"], cwd=tmp_path / "cwd")
    held_pty.live = False
    assert term.registry.reap_dead() == 1
    assert term.registry.get(s.id) is None and s.exit_seen_at is None

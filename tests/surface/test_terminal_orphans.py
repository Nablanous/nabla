"""한 회수 틱의 순서와 고아/유휴의 경계(WL1)."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from backend import storage
from backend.terminal import api as terminal_api

from _session_cleanup_helpers import memory_terminal, terminal_registry  # noqa: F401


@pytest.mark.parametrize("exited", [False, True], ids=["alive", "exited"])
def test_only_orphan_run_sessions_close_after_two_ticks(tmp_path, terminal_registry, exited):
    orphan = memory_terminal(tmp_path, terminal_registry, run_id="missing", node_id="worker")
    live = memory_terminal(tmp_path, terminal_registry, run_id="active", node_id="worker")
    person = memory_terminal(tmp_path, terminal_registry)
    login = memory_terminal(tmp_path, terminal_registry, login="agent", run_id="missing")
    orphan._emit("orphan output")
    if exited:
        for session in (orphan, live, person, login):
            session._pty.live = False
    assert terminal_registry.reap_dead() == int(exited)
    assert terminal_registry.get(person.id) is (None if exited else person)
    assert all(terminal_registry.get(s.id) is s for s in (orphan, live, login))
    origin = orphan.started_at
    assert terminal_registry.reap_orphans({"active"}, 0.05, now=origin) == 0
    assert orphan.buffer() == "orphan output"
    assert terminal_registry.reap_orphans({"active"}, 0.05, now=origin + 0.051) == 1
    assert terminal_registry.get(orphan.id) is None and not orphan.alive and orphan.buffer() == ""
    assert all(terminal_registry.get(s.id) is s and s.alive == (not exited) for s in (live, login))
    if not exited:
        assert terminal_registry.get(person.id) is person and person.alive
    assert terminal_registry.stats()["closed"]["orphan"] == 1


def test_returning_run_clears_the_orphan_clock(tmp_path, terminal_registry):
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="n")
    origin = session.started_at
    terminal_registry.reap_orphans(set(), 30, now=origin)
    assert terminal_registry.reap_orphans({"r"}, 30, now=origin + 100) == 0
    assert terminal_registry.reap_orphans(set(), 30, now=origin + 101) == 0
    assert terminal_registry.reap_orphans(set(), 30, now=origin + 130) == 0
    assert terminal_registry.reap_orphans(set(), 30, now=origin + 132) == 1


def test_a_live_terminal_outlives_any_quiet_viewerless_stretch(tmp_path, terminal_registry):
    """시간으로 닫는 길이 없다(D559) — 사람이 연 터미널 · 연결의 터미널은 뷰어 없이 며칠 조용해도 산다. 이 틱이 닫는 것은 끝난 세션과 주인 잃은 run 의 세션뿐이다."""
    async def go():
        person = memory_terminal(tmp_path, terminal_registry)
        connection = memory_terminal(tmp_path, terminal_registry, opened_by="agent-a")
        long_ago = time.time() - 30 * 86400
        for session in (person, connection):
            session.started_at = session.last_output_at = session.detached_at = long_ago
        assert terminal_registry.reap_dead() == 0
        assert terminal_registry.reap_login() == 0
        assert terminal_registry.reap_orphans(set(), 0) == 0
        assert terminal_registry.get(person.id) is person and person.alive
        assert terminal_registry.get(connection.id) is connection and connection.alive
    asyncio.run(go())


def test_one_reaper_uses_dead_login_orphan_order_and_active_manager_ids(monkeypatch, terminal_registry):
    seen = []
    live = SimpleNamespace(done=asyncio.Event())
    finished = SimpleNamespace(done=asyncio.Event())
    finished.done.set()
    manager = SimpleNamespace(handles={"live": live, "finished": finished})
    monkeypatch.setattr(storage, "app_settings", lambda: {"session_cleanup": {"finished_grace_s": 12}})
    monkeypatch.setattr(terminal_registry, "reap_dead", lambda: seen.append("dead") or 0)
    monkeypatch.setattr(terminal_registry, "reap_login", lambda: seen.append("login") or 0)
    monkeypatch.setattr(terminal_registry, "reap_orphans", lambda active, grace: seen.append(("orphan", set(active), grace)) or 0)
    ticks = 0

    async def next_tick(_seconds):
        nonlocal ticks
        ticks += 1
        if ticks > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(terminal_api.asyncio, "sleep", next_tick)

    async def go():
        with pytest.raises(asyncio.CancelledError):
            await terminal_api._terminal_reaper(manager)

    asyncio.run(go())
    assert seen == ["dead", "login", ("orphan", {"live"}, 12)]

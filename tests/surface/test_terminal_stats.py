"""터미널 지표는 현재 메모리와 회수 사유 누계이며 로그인 화면을 누설하지 않는다(WL1)."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend.main import create_app

from _session_cleanup_helpers import memory_terminal, terminal_registry  # noqa: F401


def test_stats_and_orphan_reaping_accept_sessions_without_optional_fields(terminal_registry):
    terminal_registry.add(SimpleNamespace(id="sparse", close=lambda **_kwargs: None))
    assert terminal_registry.reap_orphans(set(), 30, now=100) == 0
    for include_login in (False, True):
        stats = terminal_registry.stats(include_login=include_login)
        assert {key: stats[key] for key in ("sessions", "alive", "owners", "buffer_chars", "subscribers")} == {
            "sessions": 1, "alive": 1, "owners": {"run": 0, "person": 1}, "buffer_chars": 0, "subscribers": 0}


def test_stats_tracks_buffers_subscribers_owners_and_each_close_reason(tmp_path, terminal_registry):
    async def go():
        first = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="one")
        second = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="two")
        person = memory_terminal(tmp_path, terminal_registry)
        first._emit("abc")
        second._emit("de")
        person._emit("fghi")
        q = first.subscribe()
        start = terminal_registry.stats()
        assert {k: start[k] for k in ("sessions", "alive", "owners", "buffer_chars", "subscribers")} == {
            "sessions": 3, "alive": 3, "owners": {"run": 2, "person": 1}, "buffer_chars": 9, "subscribers": 1}
        assert start["since"]
        first.unsubscribe(q)
        assert terminal_registry.close(first.id, reason="finished")
        assert not terminal_registry.close(first.id, reason="finished")
        assert terminal_registry.close_run("r", reason="run_end") == 1
        assert terminal_registry.close(person.id, reason="stopped")
        end = terminal_registry.stats()
        assert (end["sessions"], end["alive"], end["buffer_chars"], end["subscribers"]) == (0, 0, 0, 0)
        assert end["closed"]["finished"] == end["closed"]["run_end"] == end["closed"]["stopped"] == 1
        assert end["since"] == start["since"]
    asyncio.run(go())


@pytest.mark.parametrize("reason", ["finished", "orphan", "exited", "run_end", "stopped"])
def test_close_reason_counts_once_even_when_close_is_repeated(tmp_path, terminal_registry, reason):
    session = memory_terminal(tmp_path, terminal_registry, run_id="r", node_id="n")
    assert terminal_registry.close(session.id, reason=reason)
    session.close(reason=reason)
    assert not terminal_registry.close(session.id, reason=reason)
    assert terminal_registry.stats()["closed"][reason] == 1
    assert terminal_registry.stats()["buffer_chars"] == 0


async def test_http_stats_uses_the_same_login_filter_as_the_terminal_list(tmp_path, terminal_registry):
    person = memory_terminal(tmp_path, terminal_registry)
    login = memory_terminal(tmp_path, terminal_registry, login="test-agent")
    person._emit("person")
    login._emit("login screen")
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app, client=("127.0.0.1", 12345)),
                           base_url="http://localhost:8000") as client:
        local = await client.get("/api/terminals")
        assert local.status_code == 200, local.text
        assert {row["id"] for row in local.json()["terminals"]} == {person.id, login.id}
        assert local.json()["stats"]["sessions"] == 2
        assert local.json()["stats"]["buffer_chars"] == len("personlogin screen")
        forwarded = await client.get("/api/terminals", headers={"X-Forwarded-For": "100.64.0.2"})
        assert forwarded.status_code == 200, forwarded.text
        assert {row["id"] for row in forwarded.json()["terminals"]} == {person.id}
        assert forwarded.json()["stats"]["sessions"] == 1
        assert forwarded.json()["stats"]["buffer_chars"] == len("person")
    encoded = json.dumps(local.json()["stats"])
    assert "argv" not in encoded and "cwd" not in encoded and "login screen" not in encoded


def test_hidden_login_does_not_contribute_to_close_reason_counts(tmp_path, terminal_registry):
    login = memory_terminal(tmp_path, terminal_registry, login="test-agent")
    terminal_registry.close(login.id, reason="stopped")
    assert terminal_registry.stats()["closed"]["stopped"] == 0
    assert terminal_registry.stats(include_login=True)["closed"]["stopped"] == 1

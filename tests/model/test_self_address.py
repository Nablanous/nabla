"""서버의 자기 주소 한 곳(`backend/self_address.py`) - `NABLA_API_BASE` 가 루프백 HTTP 주소(포트까지)일 때만 그 값이고, 없거나 다른 꼴이면 None 이다.

None 이면 부르는 쪽이 기능을 닫는다(승인 훅 · 기억 다리 · 터미널 턴 훅). 다른 포트(상주 :8000)로 짐작하던 옛 기본값은 PR #570 의 격리 E2E 에서 상주
서버에 승인 요청을 보냈다. 러너 쪽 닫힘은 `tests/engine/test_claude_approval_runner.py` · `tests/memory/test_db_memory_injection.py` 가 잰다.
"""
from __future__ import annotations

import pytest

from backend import self_address
from backend.terminal import api as terminal_api, hooks

CLAUDE_ROW = {"id": "claude", "detect": "claude", "launch": ["claude"]}


@pytest.mark.parametrize("value,expected", [
    ("http://127.0.0.1:8641", "http://127.0.0.1:8641"),
    ("http://127.0.0.1:8000/", "http://127.0.0.1:8000"),
    ("  http://localhost:5000  ", "http://localhost:5000"),
    ("http://[::1]:8000", "http://[::1]:8000"),
])
def test_a_loopback_http_address_with_a_port_is_the_servers_own_address(monkeypatch, value, expected):
    monkeypatch.setenv("NABLA_API_BASE", value)
    assert self_address.own_base() == expected


@pytest.mark.parametrize("value", [
    None, "", "   ", "https://127.0.0.1:8000", "http://127.0.0.1", "http://0.0.0.0:8000", "http://192.168.0.5:8000",
    "http://example.com:8000", "http://user:pw@127.0.0.1:8000", "http://127.0.0.1:8000/api", "http://127.0.0.1:8000?x=1",
    "http://127.0.0.1:8000#x", "http://127.0.0.1:99999", "127.0.0.1:8000", "nope",
])
def test_anything_else_means_the_server_does_not_know_its_own_address(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("NABLA_API_BASE", raising=False)
    else:
        monkeypatch.setenv("NABLA_API_BASE", value)
    assert self_address.own_base() is None


def test_without_its_own_address_a_terminal_gets_no_turn_hook(monkeypatch):
    """터미널 턴 훅도 같은 한 곳을 읽는다 - 주소가 없으면 훅을 심지 않고 유휴 감지로 간다(다른 서버를 부르는 훅이 없다)."""
    monkeypatch.delenv("NABLA_API_BASE", raising=False)
    assert terminal_api.hook_base() is None
    assert hooks.turn_args(CLAUDE_ROW, "sid1", api_base=terminal_api.hook_base()) == []
    monkeypatch.setenv("NABLA_API_BASE", "http://127.0.0.1:8641")
    assert "http://127.0.0.1:8641" in " ".join(hooks.turn_args(CLAUDE_ROW, "sid1", api_base=terminal_api.hook_base()))

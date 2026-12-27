"""팀의 블록은 길이 끊기거나 벤더가 붐비면 쉬었다가 다시 부른다(D864).

예전엔 실패한 그 자리에서 곧바로 다시 불러, 잠깐 끊긴 망과 과부하(529)에는 재시도 한 번이 헛되이 쓰였고, 분마다의 호출 제한(429)은 다 쓴 요금제로 읽어
한 번도 다시 부르지 않았다. 기다리는 규칙은 스웜의 차선과 같다.
"""
from __future__ import annotations

import asyncio
import time

import pytest

from backend.executor import team_runner
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.failure import is_brief_limit
from _m2_helpers import events_of, make_runner, node, team

LOST = "API Error: Unable to connect to API (ConnectionRefused)"
BUSY = 'API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}'
BRIEF = "api 429: Rate limit reached for requests per min. Limit 60, please try again in 1s"


class Flaky(MockAdapter):
    """정해 둔 오류를 차례로 낸 뒤에는 답한다."""

    def __init__(self, entry, errors, calls):
        super().__init__(entry)
        self.errors, self.calls = errors, calls

    async def call(self, prompt, node_spec, ws, **kw):
        self.calls.append((time.monotonic(), self.model_entry["id"]))
        if self.model_entry["id"] == "claude-code" and self.errors:
            return AdapterResult(text="", duration=0.0, ok=False, error=self.errors.pop(0))
        return await super().call(prompt, node_spec, ws, **kw)


def _runner(tmp_path, errors, *, retries=1, fallbacks=()):
    calls = []
    struct = team([node("a", fallback_models=list(fallbacks))], [], "a", policy={"retry_per_node": retries})
    return make_runner(struct, tmp_path, factory=lambda e: Flaky(e, errors, calls)), calls


def _told(runner):
    return [e["text"] for e in events_of(runner) if e["event"] == "node_output" and e.get("kind") == "status"]


@pytest.mark.parametrize("error, says", [(LOST, "Connection lost. Retrying in 1 s."), (BUSY, "Provider is busy. Retrying in 1 s."),
                                         (BRIEF, "Provider is busy. Retrying in 1 s.")])
def test_a_block_waits_before_it_is_called_again(tmp_path, monkeypatch, error, says):
    monkeypatch.setattr(team_runner, "RETRY_PAUSE_S", 0.3)
    runner, calls = _runner(tmp_path, [error])
    out = asyncio.run(runner.run())
    assert out["status"] == "completed" and [m for _, m in calls] == ["claude-code"] * 2
    assert calls[1][0] - calls[0][0] >= 0.29
    assert _told(runner) == [says]


def test_the_wait_doubles_and_the_number_of_retries_stays_the_teams(tmp_path, monkeypatch):
    monkeypatch.setattr(team_runner, "RETRY_PAUSE_S", 0.1)
    runner, calls = _runner(tmp_path, [LOST] * 9, retries=2)
    out = asyncio.run(runner.run())
    assert out["status"] == "failed" and len(calls) == 3
    assert calls[1][0] - calls[0][0] >= 0.09 and calls[2][0] - calls[1][0] >= 0.19


@pytest.mark.parametrize("error, count", [("mock forced failure", 2), ("Claude AI usage limit reached|1760000000", 1), ("Invalid API key · Please run /login", 1)])
def test_other_failures_are_as_before(tmp_path, monkeypatch, error, count):
    """까닭을 모르는 실패는 곧바로 다시 부르고, 다 쓴 요금제와 풀린 로그인은 다시 부르지 않는다."""
    monkeypatch.setattr(team_runner, "RETRY_PAUSE_S", 60.0)
    runner, calls = _runner(tmp_path, [error])
    asyncio.run(asyncio.wait_for(runner.run(), 30))
    assert len(calls) == count and _told(runner) == []


def test_a_brief_limit_does_not_hold_back_a_model_that_can_take_over(tmp_path, monkeypatch):
    monkeypatch.setattr(team_runner, "RETRY_PAUSE_S", 60.0)
    runner, calls = _runner(tmp_path, [BRIEF], fallbacks=[{"id": "codex"}])
    out = asyncio.run(asyncio.wait_for(runner.run(), 30))
    assert out["status"] == "completed" and [m for _, m in calls] == ["claude-code", "codex"]


def test_stop_ends_the_wait_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(team_runner, "RETRY_PAUSE_S", 60.0)
    runner, calls = _runner(tmp_path, [LOST] * 9)

    async def go():
        task = asyncio.create_task(runner.run())
        while not calls:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.2)
        assert not task.done()
        runner.request_stop()
        return await asyncio.wait_for(task, 10)

    out = asyncio.run(go())
    assert out["status"] == "stopped" and out["node_states"]["a"]["state"] == "stopped" and len(calls) == 1


@pytest.mark.parametrize("error, brief", [
    ("api 429: Too Many Requests", True),
    ("rate_limit_error: Number of request tokens has exceeded your per-minute rate limit", True),
    ("You exceeded your current quota, please check your plan and billing details.", False),
    ("api 429: insufficient_quota", False),
    ("5-hour limit reached. Resets at 3pm", False),
    ("RESOURCE_EXHAUSTED: Resource has been exhausted (e.g. check quota).", False),
    ("Traceback: line 429", False),
    (LOST, False),
    (None, False),
])
def test_a_brief_limit_is_told_from_a_used_up_plan(error, brief):
    assert is_brief_limit(error) is brief

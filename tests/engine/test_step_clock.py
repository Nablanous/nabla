"""사람의 허락을 기다린 시간은 단계의 한도에 들지 않는다 — 늦게 답했다고 하던 일이 끊기지 않는다.

한도는 세 자리에 걸린다: 러너의 바깥 감시, 자식 프로세스(`cli_common.run_cli`), ACP 의 턴. 물음은 두 길로 온다: Claude 의 도구 훅(호출별 열쇠)과 ACP · API 도구의 `_approval_request`.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from types import SimpleNamespace

import pytest

from backend import approval_policy
from backend.approvals import ApprovalQueue
from backend.automations import authoring, scheduler, store
from backend.executor import step_clock
from backend.executor.adapters.acp_cli import AcpCLIAdapter
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.cli_common import run_cli

from _m2_helpers import make_runner, node, team
from _paths import REPO_ROOT

pytestmark = pytest.mark.approval_tools
PY = getattr(sys, "_base_executable", None) or sys.executable
PROOF = {"by": "human", "proof": "session", "session": "abc12345", "at": "2026-12-27T00:00:00Z"}
CLAUDE = {"id": "claude-test", "adapter": "claude", "command": "claude"}
LIMIT, ANSWER_AFTER = 1.0, 1.6          # 사람은 단계의 한도보다 늦게 답한다


@pytest.fixture
def policy(monkeypatch):
    value = {**approval_policy.DEFAULT, "mode": "all", "timeout_sec": 30}
    monkeypatch.setattr(approval_policy, "load", lambda: value)
    return value


async def answer_late(queue, after=ANSWER_AFTER):
    while not queue.pending():
        await asyncio.sleep(0.01)
    await asyncio.sleep(after)
    for ask in queue.pending():
        queue.resolve(ask["id"], "allow", PROOF)


# ── 시계 ────────────────────────────────────────────────────────────────
async def test_without_a_clock_it_is_the_ordinary_limit():
    with pytest.raises(asyncio.TimeoutError):
        await step_clock.wait_for(asyncio.sleep(5), 0.05)
    assert await step_clock.wait_for(asyncio.sleep(0, "done"), None) == "done"


async def test_the_limit_stands_still_while_a_person_is_asked_and_goes_on_after():
    clocks = step_clock.StepClocks()

    async def step(work):
        with clocks.step("a"):
            return await step_clock.wait_for(step_clock.wait_for(asyncio.sleep(work, "done"), 0.4), 0.5)       # 바깥 감시와 안쪽 감시가 함께 멈춘다

    async def ask(after, until):
        await asyncio.sleep(after)
        clocks.hold("a", True)
        clocks.hold("a", True)                                  # 거듭 말해도 된다
        await asyncio.sleep(until - after)
        clocks.hold("a", False)

    asking = asyncio.create_task(ask(0.1, 0.9))
    assert await step(1.0) == "done"                            # 일한 시간은 0.2초다
    await asking
    assert 0.75 < clocks.whole.waited() < 1.2

    started = time.monotonic()
    asking = asyncio.create_task(ask(0.1, 0.5))
    with pytest.raises(asyncio.TimeoutError):
        await step(30)                                          # 답이 온 뒤에는 남은 0.3초만 간다
    assert 0.7 < time.monotonic() - started < 1.5
    await asking


async def test_another_step_keeps_its_own_limit_and_a_step_that_starts_while_asked_waits():
    clocks = step_clock.StepClocks()
    clocks.hold("asked", True)
    with clocks.step("other"), pytest.raises(asyncio.TimeoutError):
        await step_clock.wait_for(asyncio.sleep(5), 0.05)
    with clocks.step("asked"):
        assert await step_clock.wait_for(asyncio.sleep(0.2, "done"), 0.05) == "done"
    assert clocks.whole.held
    clocks.hold("asked", False)
    assert not clocks.whole.held


# ── 러너 ────────────────────────────────────────────────────────────────
async def test_a_late_answer_does_not_end_a_step_that_asks_through_the_hook(policy, tmp_path):
    """Claude Code 의 길 — 자식 프로세스가 도는 동안 훅이 묻는다. 자식의 한도와 러너의 감시가 모두 멈춰야 한다."""
    queue = ApprovalQueue()
    runner = make_runner(team([node("n")], [], "n"), tmp_path, approval_keys=queue, api_base="http://127.0.0.1:8123")
    runner.models = [CLAUDE]

    class Session:
        capabilities = {"pty": False}

        async def send(self, prompt, spec, ws, *, timeout, **kwargs):
            key = spec["_approval_hook"]["key"]
            context = queue.key_context(key)
            context.pop("workspace")
            queue.request({"source": "claude", "tool": "Write", "paths": ["x"]}, approval_key=key, **context)
            waits = "import pathlib, time\nwhile not pathlib.Path('answered').exists(): time.sleep(.02)\nprint('written')"
            done = await run_cli([PY, "-c", waits], cwd=tmp_path, env=dict(os.environ), timeout=timeout)
            return AdapterResult(text=done.stdout.strip(), duration=0, ok=not done.timed_out, error="timeout" if done.timed_out else None)

    async def answer():
        await answer_late(queue)
        (tmp_path / "answered").touch()

    answering = asyncio.create_task(answer())
    got = await runner._invoke(Session(), "p", {"id": "n", "model": {"id": CLAUDE["id"]}}, tmp_path, LIMIT)
    await answering
    assert (got.ok, got.text) == (True, "written")
    queue.close()


@pytest.mark.parametrize("asks", [True, False])
async def test_a_late_answer_does_not_end_a_step_that_asks_by_itself(policy, tmp_path, asks):
    """ACP 와 API 도구의 길. 묻지 않은 단계는 전처럼 한도에서 끝난다."""
    queue = ApprovalQueue()
    runner = make_runner(team([node("n")], [], "n"), tmp_path, approval_request=queue.authorize)

    class Session:
        capabilities = {"pty": True}                            # 시작은 묻지 않는다 - 도는 동안의 물음만 본다

        async def send(self, prompt, spec, ws, **kwargs):
            said = await spec["_approval_request"]({"source": "mcp", "tool": "send_email"}) if asks else await asyncio.sleep(30)
            return AdapterResult(text=said["state"], duration=0)

    answering = asyncio.create_task(answer_late(queue)) if asks else None
    got = await runner._invoke(Session(), "p", {"id": "n", "model": {"id": "mock"}}, tmp_path, LIMIT)
    if asks:
        await answering
        assert (got.ok, got.text) == (True, "allowed")
    else:
        assert (got.ok, got.error) == (False, "timeout")
    queue.close()


async def test_a_late_answer_does_not_end_the_turn_of_an_acp_agent(tmp_path):
    (tmp_path / "scenario.json").write_text(json.dumps({"turn": [
        {"ask": {"toolCallId": "t1", "title": "Write", "kind": "edit", "locations": [{"path": str(tmp_path / "a.txt")}]}, "allowed": [{"say": "written"}]}]}), encoding="utf-8")
    adapter = AcpCLIAdapter({"id": "fake", "command": PY, "acp": {"args": [str(REPO_ROOT / "tests" / "_acp_agent.py"), str(tmp_path / "scenario.json")]}})
    clocks = step_clock.StepClocks()

    async def approve(action):
        clocks.hold("n", True)
        await asyncio.sleep(4.5)
        clocks.hold("n", False)
        return {"state": "allowed"}

    with clocks.step("n"):
        got = await adapter.call("p", {"id": "n", "_approval_request": approve}, tmp_path, timeout=4, permission="edits")
    assert (got.ok, got.text) == (True, "written"), got.error


# ── 팀 Routine 의 전체 기한 ───────────────────────────────────────────────
@pytest.mark.parametrize("waits", [True, False])
async def test_a_team_routine_is_not_stopped_for_the_time_a_person_took(monkeypatch, waits):
    monkeypatch.setattr(store, "limits", lambda limits: {"runtime_seconds": 0.3})
    clocks, stopped = step_clock.StepClocks(), []
    handle = SimpleNamespace(done=asyncio.Event(), runner=SimpleNamespace(clocks=clocks, request_stop=lambda: (stopped.append(1), handle.done.set())))

    async def run():
        clocks.hold(("n", 1), waits)
        await asyncio.sleep(0.8)
        clocks.hold(("n", 1), False)
        handle.done.set()

    running = asyncio.create_task(run())
    overran = await scheduler.Scheduler._await_run(None, {"runner": authoring.TEAM_RUNNER, "limits": {}}, handle)
    assert (overran, stopped) == ((False, []) if waits else (True, [1]))
    await running

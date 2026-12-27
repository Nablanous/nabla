"""ACP 단계 타임아웃과 실행 슬롯 회수 회귀 시험(INT-1).

무제한 노드(`timeout_seconds: null`)는 `TeamRunner._invoke` 가 바깥 `asyncio.wait_for` 상한을 걸지 않는다.
입력을 읽지 않는 ACP 프로세스가 `initialize` · `session/prompt` 송신(`stdin.drain()`) 또는 타임아웃 뒤 취소 대기에서
멈추더라도 단계 타임아웃 안에 실패하고 프로세스를 거둔 뒤 실행 슬롯(`max_parallel=1`)을 다음 노드에 돌려주어야 한다.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from backend.executor.adapters import acp_cli
from backend.executor.adapters.acp_cli import AcpCLIAdapter
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT

PY = getattr(sys, "_base_executable", None) or sys.executable
AGENT = str(REPO_ROOT / "tests" / "_acp_agent.py")
REGISTRY = REPO_ROOT / "registry"
_OVERFLOW_PAYLOAD = "P" * (256 * 1024)


def _alive(pid: int) -> bool:
    import subprocess

    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        import os

        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _acp_model(tmp_path: Path, model_id: str, scenario: dict) -> dict:
    scenario_path = tmp_path / f"{model_id}-scenario.json"
    scenario_path.write_text(
        json.dumps({**scenario, "log": str(tmp_path / f"{model_id}.log")}),
        encoding="utf-8",
    )
    return {
        "id": model_id,
        "interface": "cli",
        "adapter": "acp",
        "command": PY,
        "agentic": True,
        "cli_model": "agent-default",
        "submodels": ["agent-default"],
        "supports_session": True,
        "acp": {"args": [AGENT, str(scenario_path)]},
    }


def _two_node_structure(stalled_timeout, *, stalled_role: str = "작업하라.") -> dict:
    return {
        "meta": {"id": "acp-slot-release", "name": "acp-slot-release", "status": "testing"},
        "graph": {
            "nodes": [
                {
                    "id": "stalled",
                    "model": {"id": "acp-stalled"},
                    "role_prompt": stalled_role,
                    "output_contract": "prose",
                    "transport": "headless",
                    "harness_mode": "isolated",
                    "timeout_seconds": stalled_timeout,
                },
                {
                    "id": "healthy",
                    "model": {"id": "acp-healthy"},
                    "role_prompt": "짧게 답하라.",
                    "output_contract": "prose",
                    "transport": "headless",
                    "harness_mode": "isolated",
                    "timeout_seconds": 30,
                },
            ],
            "edges": [],
            "final_output": "healthy",
        },
        "policy": {
            "max_parallel": 1,
            "max_total_calls": 5,
            "on_node_failure": "skip",
            "retry_per_node": 0,
        },
    }


async def test_unresponsive_prompt_drain_without_node_timeout_releases_runner_slot(tmp_path, monkeypatch):
    """`timeout_seconds: None` 노드의 `session/prompt` 송신이 `stdin.drain()` 에서 막혀도 단계 타임아웃으로 실패하고 슬롯을 반환한다."""
    pidfile = tmp_path / "stalled.pid"
    monkeypatch.setattr(acp_cli, "PROMPT_SEND_TIMEOUT", 0.4)
    models = [
        _acp_model(tmp_path, "acp-stalled", {"pidfile": str(pidfile), "stop_reading_after": "session/new"}),
        _acp_model(tmp_path, "acp-healthy", {"turn": [{"say": "SLOT_RELEASED"}]}),
    ]
    runner = TeamRunner(
        _two_node_structure(None, stalled_role=_OVERFLOW_PAYLOAD),
        "질문",
        registry_dir=REGISTRY,
        runs_root=tmp_path / "runs",
        adapter_factory=lambda entry: AcpCLIAdapter(entry),
        models=models,
        timeout_grace=0.5,
        mock_headless=True,
    )
    started = time.monotonic()
    run = await asyncio.wait_for(runner.run(), timeout=15.0)
    assert time.monotonic() - started < 10.0
    assert run["status"] == "completed"
    assert run["final_output"] == "SLOT_RELEASED"
    by_node = {row["node"]: row for row in run["node_executions"]}
    assert by_node["stalled"]["status"] == "failed"
    assert "session/prompt" in (by_node["stalled"].get("error") or "")
    assert by_node["healthy"]["status"] == "ok"
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_unresponsive_cancel_drain_releases_runner_slot(tmp_path, monkeypatch):
    """턴 타임아웃 뒤 `session/cancel` 의 `stdin.drain()` 이 막혀도 기한 내 실패하고 실행 슬롯을 다음 노드에 넘긴다."""
    pidfile = tmp_path / "stalled-cancel.pid"
    monkeypatch.setattr(acp_cli, "CANCEL_GRACE", 15.0)
    monkeypatch.setattr(acp_cli, "CANCEL_SEND_TIMEOUT", 0.3)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(acp_cli, "time", SimpleNamespace(time=lambda: clock.now, monotonic=time.monotonic))
    working = asyncio.Event()
    cancel_attempted = asyncio.Event()
    real_open = acp_cli.acp.AcpConnection.open

    async def open_with_stuck_cancel_drain(argv, **kwargs):
        conn = await real_open(argv, **kwargs)
        if any("acp-stalled-scenario.json" in str(arg) for arg in argv):
            real_start = conn.start
            real_notify = conn.notify

            async def start_then_expire(method, params, **kw):
                waiter = await real_start(method, params, **kw)
                if method == "session/prompt":
                    await asyncio.wait_for(working.wait(), timeout=30)
                    clock.now += 31
                return waiter

            async def stuck_cancel_notify(method, params, *, timeout=None):
                if method == "session/cancel":
                    cancel_attempted.set()

                    async def stuck_drain():
                        await asyncio.Future()

                    conn._proc.stdin.drain = stuck_drain
                return await real_notify(method, params, timeout=timeout)

            conn.start = start_then_expire
            conn.notify = stuck_cancel_notify
        return conn

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "open", open_with_stuck_cancel_drain)

    def on_progress(_nid, event):
        if event.get("kind") == "say" and "working" in event.get("text", ""):
            working.set()

    models = [
        _acp_model(tmp_path, "acp-stalled", {
            "pidfile": str(pidfile),
            "turn": [{"say": "working\n"}, {"sleep": 60}],
        }),
        _acp_model(tmp_path, "acp-healthy", {"turn": [{"say": "SLOT_AFTER_CANCEL"}]}),
    ]
    runner = TeamRunner(
        _two_node_structure(30),
        "질문",
        registry_dir=REGISTRY,
        runs_root=tmp_path / "runs",
        adapter_factory=lambda entry: AcpCLIAdapter(entry),
        models=models,
        progress_cb=on_progress,
        timeout_grace=5.0,
        mock_headless=True,
    )
    started = time.monotonic()
    run = await asyncio.wait_for(runner.run(), timeout=15.0)
    assert working.is_set() and cancel_attempted.is_set()
    assert time.monotonic() - started < 10.0
    assert run["status"] == "completed"
    assert run["final_output"] == "SLOT_AFTER_CANCEL"
    by_node = {row["node"]: row for row in run["node_executions"]}
    assert by_node["stalled"]["status"] == "timeout"
    assert by_node["healthy"]["status"] == "ok"
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_runner_outer_timeout_interrupts_ignored_cancel_and_releases_slot(tmp_path, monkeypatch):
    """`CANCEL_GRACE` 가 `timeout_grace` 보다 길어 러너 바깥 감시가 취소해도 중복 취소 없이 즉시 회수하고 슬롯을 반환한다."""
    pidfile = tmp_path / "stalled-ignored-cancel.pid"
    monkeypatch.setattr(acp_cli, "CANCEL_GRACE", 15.0)
    monkeypatch.setattr(acp_cli, "CANCEL_SEND_TIMEOUT", 2.0)
    models = [
        _acp_model(tmp_path, "acp-stalled", {
            "pidfile": str(pidfile),
            "stop_reading_after": "session/prompt",
            "turn": [{"say": "working\n"}, {"sleep": 60}],
        }),
        _acp_model(tmp_path, "acp-healthy", {"turn": [{"say": "SLOT_AFTER_GRACE"}]}),
    ]
    runner = TeamRunner(
        _two_node_structure(1.5),
        "질문",
        registry_dir=REGISTRY,
        runs_root=tmp_path / "runs",
        adapter_factory=lambda entry: AcpCLIAdapter(entry),
        models=models,
        timeout_grace=0.5,
        mock_headless=True,
    )
    started = time.monotonic()
    run = await asyncio.wait_for(runner.run(), timeout=15.0)
    assert time.monotonic() - started < 10.0
    assert run["status"] == "completed"
    assert run["final_output"] == "SLOT_AFTER_GRACE"
    by_node = {row["node"]: row for row in run["node_executions"]}
    assert by_node["stalled"]["status"] == "timeout"
    assert by_node["healthy"]["status"] == "ok"
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


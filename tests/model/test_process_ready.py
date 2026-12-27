"""준비 장벽은 늦은 기동을 허용하되 실패·취소 시 시험이 띄운 프로세스를 회수한다."""
import asyncio
from types import SimpleNamespace

import pytest

from _process_ready import start_timeout_after_ready
from backend.executor.adapters import cli_common


async def test_timeout_waits_for_a_complete_ready_signal(tmp_path, monkeypatch):
    ready, release = tmp_path / "ready", tmp_path / "release"
    collected = []

    async def collect(proc, tree, started, **kwargs):
        collected.append(kwargs["timeout"])
        return "collected"

    monkeypatch.setattr(cli_common, "_collect", collect)
    start_timeout_after_ready(monkeypatch, ready, release_file=release)
    ready.write_text("partial", encoding="utf-8")
    task = asyncio.create_task(cli_common._collect(SimpleNamespace(returncode=None), None, 0, timeout=2))
    try:
        await asyncio.sleep(0)
        assert release.read_text(encoding="utf-8") == "go\n"
        assert collected == [] and not task.done()
        ready.write_text("ready\n", encoding="utf-8")
        assert await asyncio.wait_for(task, 60) == "collected"
        assert collected == [2]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("returncode, message", [
    (2, "exited before signaling readiness"),
    (None, "did not signal readiness"),
])
async def test_startup_failure_reaps_the_process_and_fails(tmp_path, monkeypatch, returncode, message):
    reaped = []

    async def reap(proc, tree):
        reaped.append((proc, tree))

    monkeypatch.setattr(cli_common, "_reap", reap)
    start_timeout_after_ready(monkeypatch, tmp_path / "missing", startup_timeout=0)
    proc, tree = SimpleNamespace(returncode=returncode), object()
    with pytest.raises(AssertionError, match=message):
        await cli_common._collect(proc, tree, 0, timeout=2)
    assert reaped == [(proc, tree)]


async def test_cancel_during_startup_reaps_the_process(tmp_path, monkeypatch):
    reaped = []

    async def reap(proc, tree):
        reaped.append((proc, tree))

    monkeypatch.setattr(cli_common, "_reap", reap)
    start_timeout_after_ready(monkeypatch, tmp_path / "missing")
    proc, tree = SimpleNamespace(returncode=None), object()
    task = asyncio.create_task(cli_common._collect(proc, tree, 0, timeout=2))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert reaped == [(proc, tree)]

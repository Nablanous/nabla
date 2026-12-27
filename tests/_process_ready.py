"""실프로세스 시험에서 기동 유예와 제품의 타임아웃 시계를 분리한다."""
from __future__ import annotations

import asyncio
from pathlib import Path

from backend.executor.adapters import cli_common


async def wait_for_ready(path: Path, *, proc=None, timeout: float = 60.0) -> str:
    """개행까지 기록된 준비 신호를 기다린다. 조기 종료와 준비 실패는 타임아웃 성공으로 삼지 않는다."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        if proc is not None:
            assert proc.returncode is None, "the process exited before signaling readiness"
        try:
            signal = path.read_text(encoding="utf-8")
        except OSError:
            signal = ""
        if signal.strip() and signal.endswith("\n"):
            return signal.strip()
        assert asyncio.get_running_loop().time() < deadline, "the process did not signal readiness"
        await asyncio.sleep(0.05)


def start_timeout_after_ready(monkeypatch, ready_file: Path, *, release_file: Path | None = None,
                              startup_timeout: float = 60.0) -> None:
    """잡 부착 뒤 모형을 풀고 준비를 기다린다. 실제 수거·타임아웃·트리 회수는 제품 코드를 그대로 쓴다."""
    collect = cli_common._collect

    async def collect_when_ready(proc, tree, started, **kwargs):
        try:
            if release_file is not None:
                release_file.write_text("go\n", encoding="utf-8")
            await wait_for_ready(ready_file, proc=proc, timeout=startup_timeout)
        except BaseException:
            await cli_common._reap(proc, tree)
            raise
        return await collect(proc, tree, started, **kwargs)

    monkeypatch.setattr(cli_common, "_collect", collect_when_ready)

"""모델 · 강도를 고를 때 읽는 표를 내준다(D774).

표는 따로 띄운 프로세스가 하루 한 번 계산해 `<data>/selection/table.json` 에 둔다(`backend.selection_build`). 여기서는 그 파일을 그대로 내줄 뿐이다. 묻는 쪽에게서 받는 것이 없고 누가 받아
갔는지도 적지 않는다. 공개판에는 계산하는 쪽이 없으므로 `NABLA_CONNECT_SELECTION` 을 켠 서버만 답한다.
"""
from __future__ import annotations

import asyncio
import gzip
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, AsyncIterator, Callable, Optional

from fastapi import FastAPI, HTTPException, Request, Response

if TYPE_CHECKING:
    from backend.connect_relay.app import RelayRuntime
    from backend.connect_relay.config import RelayConfig

BUILDER = "backend.selection_build"
FIRST_S, EVERY_S, AGAIN_S = 60.0, 86_400.0, 3_600.0     # 중계가 자리를 잡은 뒤에 시작해 하루에 한 번, 실패하면 한 시간 뒤에 다시
LIMIT_S = 900.0                                 # 이보다 오래 걸리면 끊는다
ASKS_PER_MIN = 30
#: 계산하는 프로세스에 넘기는 것 - 중계의 설정과 비밀은 여기 없다
_PASSED = ("PATH", "HOME", "LANG", "TZ", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "SSL_CERT_FILE", "SSL_CERT_DIR", "SYSTEMROOT", "TEMP", "TMP")

_log = logging.getLogger("nabla.connect_relay")


def _command(folder: Path) -> list[str]:
    return [sys.executable, "-m", BUILDER, "--out", str(folder)]


async def build(folder: Path) -> bool:
    """한 번 계산한다. 그 프로세스가 하는 말은 그대로 서버의 기록에 남는다."""
    env = {name: os.environ[name] for name in _PASSED if name in os.environ}
    process = await asyncio.create_subprocess_exec(*_command(folder), env=env, stdin=asyncio.subprocess.DEVNULL)
    try:
        return await asyncio.wait_for(process.wait(), LIMIT_S) == 0
    except asyncio.TimeoutError:
        _log.warning("The model table took longer than %d s and was stopped", LIMIT_S)
        return False
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def _keep(folder: Path) -> None:
    await asyncio.sleep(FIRST_S)
    while True:
        try:
            done = await build(folder)
        except Exception as exc:                # noqa: BLE001 - 표를 못 만들어도 중계는 돈다
            _log.warning("The model table could not be worked out: %s: %s", type(exc).__name__, exc)
            done = False
        await asyncio.sleep(EVERY_S if done else AGAIN_S)


@asynccontextmanager
async def table_kept(config: RelayConfig) -> AsyncIterator[None]:
    """켠 서버가 도는 동안 표를 새로 계산해 둔다. 서버가 멈추면 계산도 멈춘다."""
    task = asyncio.create_task(_keep(config.data_dir / "selection")) if config.selection else None
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class _Held:
    """지금 내줄 바이트. 파일이 바뀔 때만 다시 읽고 한 번만 줄인다."""

    def __init__(self) -> None:
        self.stamp: Optional[tuple[int, int]] = None
        self.plain = self.packed = b""

    def load(self, path: Path) -> bool:
        try:
            stat = path.stat()
            if (stamp := (stat.st_mtime_ns, stat.st_size)) != self.stamp:
                plain = path.read_bytes()
                self.stamp, self.plain, self.packed = stamp, plain, gzip.compress(plain)
        except OSError:
            return False
        return True


def install_selection(app: FastAPI, runtime: Callable[[], RelayRuntime]) -> None:
    held = _Held()

    @app.get("/v1/selection/1")
    async def selection_table(request: Request) -> Response:
        rt = runtime()
        if not rt.config.selection:
            raise HTTPException(404, "not_found")
        if not rt.auth.rate_limiter.allow(f"selection:{request.client.host if request.client else 'unknown'}", limit=ASKS_PER_MIN):
            raise HTTPException(429, "rate_limited")
        if not held.load(rt.config.data_dir / "selection" / "table.json"):
            raise HTTPException(503, "not_ready", {"Retry-After": "300"})
        headers = {"Cache-Control": "public, max-age=3600", "Vary": "Accept-Encoding"}
        if "gzip" in request.headers.get("accept-encoding", ""):
            return Response(held.packed, headers={**headers, "Content-Encoding": "gzip"}, media_type="application/json")
        return Response(held.plain, headers=headers, media_type="application/json")

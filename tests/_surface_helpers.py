"""표면 API 테스트 공용 하네스 — 격리된 storage·FastAPI 앱·비동기 클라이언트·런 대기 헬퍼(D108)."""
from __future__ import annotations

import asyncio
import functools
from pathlib import Path
from typing import Any, Callable, Optional

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app

from _paths import REPO_ROOT


@functools.lru_cache(maxsize=1)
def _registry_snapshot() -> tuple[tuple[Path, ...], tuple[tuple[Path, bytes], ...]]:
    src = REPO_ROOT / "registry"
    files = tuple((p.relative_to(src), p.read_bytes()) for p in sorted(src.rglob("*")) if p.is_file())
    dirs = tuple(sorted({p.relative_to(src) for p in src.rglob("*") if p.is_dir()} | {rel.parent for rel, _ in files} - {Path(".")}))
    return dirs, files


def copy_registry_tree(dst: Path) -> None:
    dirs, files = _registry_snapshot()
    dst.mkdir(parents=True, exist_ok=True)
    for rel_dir in dirs:
        (dst / rel_dir).mkdir(parents=True, exist_ok=True)
    for rel_file, data in files:
        (dst / rel_file).write_bytes(data)


def isolate_storage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    copy_registry: bool = True,
    set_root: bool = False,
) -> Path:
    if copy_registry:
        copy_registry_tree(tmp_path / "registry")
        monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    if set_root:
        monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    return tmp_path


def make_surface_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    adapter_cls: Optional[type] = MockAdapter,
    adapter_factory: Optional[Callable[[Any], Any]] = None,
    copy_registry: bool = True,
    headless_default: bool = False,
):
    isolate_storage(tmp_path, monkeypatch, copy_registry=copy_registry)
    if headless_default:
        from backend import roster

        monkeypatch.setattr(roster, "default_transport", lambda doc: "headless")
    a = create_app()
    if adapter_factory is not None:
        a.state.adapter_factory = adapter_factory
    elif adapter_cls is not None:
        a.state.adapter_factory = lambda entry: adapter_cls(entry)
    return a


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    return make_surface_app(tmp_path, monkeypatch)


def client_for(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def gated_structure() -> dict[str, Any]:
    return {
        "meta": {"id": "gated", "name": "gated", "version": 1, "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "planner", "model": {"id": "claude-code"}, "role_prompt": "plan"},
                {"id": "gate", "kind": "human", "prompt": "ok?"},
                {"id": "impl", "model": {"id": "claude-code"}, "role_prompt": "do"},
            ],
            "edges": [
                {"from": "planner", "to": "gate", "transfer": {"mode": "relay"}},
                {"from": "gate", "to": "impl", "transfer": {"mode": "relay"}},
            ],
            "parallel_groups": [],
            "final_output": "impl",
        },
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


async def until_active(
    c: AsyncClient,
    run_id: str,
    pred: Callable[[dict[str, Any]], Any],
    tries: int = 300,
) -> dict[str, Any]:
    for _ in range(tries):
        r = await c.get("/api/runs/active")
        for run in r.json()["runs"]:
            if run["run_id"] == run_id and pred(run):
                return run
        await asyncio.sleep(0.01)
    raise AssertionError("condition never met")


async def until_waiting(
    c: AsyncClient,
    run_id: str,
    node: str = "gate",
    tries: int = 300,
) -> dict[str, Any]:
    for _ in range(tries):
        r = await c.get("/api/runs/active")
        for run in r.json()["runs"]:
            if run["run_id"] == run_id and node in run.get("waiting", []):
                return run
        await asyncio.sleep(0.01)
    raise AssertionError("gate never reached waiting")


async def until_done(
    c: AsyncClient,
    run_id: str,
    tries: int = 300,
) -> dict[str, Any]:
    for _ in range(tries):
        r = await c.get(f"/api/runs/{run_id}")
        if r.status_code == 200 and r.json().get("status") != "running":
            return r.json()
        await asyncio.sleep(0.01)
    raise AssertionError("run never finished")


async def until_events_done(
    c: AsyncClient,
    run_id: str,
    tries: int = 400,
) -> dict[str, Any]:
    for _ in range(tries):
        r = await c.get(f"/api/runs/{run_id}/events?since=0")
        if r.json().get("done"):
            return r.json()
        await asyncio.sleep(0.01)
    raise AssertionError("run never finished")


_c = client_for
_gated = gated_structure
_until_active = until_active
_until_waiting = until_waiting
_until_done = until_done
_until_events_done = until_events_done

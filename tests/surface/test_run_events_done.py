"""`/runs/{id}/events` 의 `done` — 핸들 없는 CLI 런은 run.json 상태와 `live.json` 하트비트로 판정 (검토 루프 2 #8).

`nabla` CLI 런은 서버 메모리 핸들이 없어 예전엔 언제나 `done: true` 였다 — Runs 탭이 진행 중인
CLI 런의 타임라인 폴링을 첫 페이지에서 멈췄다.
"""
from __future__ import annotations

import json
import os
import time

import pytest

from _surface_helpers import _c, make_surface_app


@pytest.fixture
def app(tmp_path, monkeypatch):
    return make_surface_app(tmp_path, monkeypatch, adapter_cls=None, copy_registry=False)


def _mk(tmp_path, rid, *, run_json=None, heartbeat_age=None):
    d = tmp_path / "runs" / "2026-09-03" / f"run_{rid}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "events.ndjson").write_text(
        '{"event":"run_start","ts":"t"}\n{"event":"node_state","node":"a","state":"running","ts":"t"}\n',
        encoding="utf-8")
    if run_json is not None:
        (d / "run.json").write_text(json.dumps(run_json), encoding="utf-8")
    if heartbeat_age is not None:
        hb = d / "live.json"
        hb.write_text("{}", encoding="utf-8")
        t = time.time() - heartbeat_age
        os.utime(hb, (t, t))
    return d


async def _events(app, rid):
    async with _c(app) as c:
        r = await c.get(f"/api/runs/{rid}/events?since=0")
    assert r.status_code == 200, r.text
    return r.json()


async def test_live_cli_run_with_fresh_heartbeat_is_not_done(app, tmp_path):
    _mk(tmp_path, "cli1", heartbeat_age=1)
    body = await _events(app, "cli1")
    assert body["done"] is False
    assert len(body["events"]) == 2 and body["next"] == 2


async def test_run_json_with_a_terminal_status_is_done(app, tmp_path):
    _mk(tmp_path, "cli2", run_json={"status": "completed"}, heartbeat_age=1)
    assert (await _events(app, "cli2"))["done"] is True


async def test_stale_heartbeat_without_run_json_is_done(app, tmp_path):
    _mk(tmp_path, "cli3", heartbeat_age=120)
    assert (await _events(app, "cli3"))["done"] is True

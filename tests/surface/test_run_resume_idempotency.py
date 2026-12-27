"""체크포인트 재개 멱등성·동시성·추적성(UI-2).

- 같은 `request_id` (또는 `Idempotency-Key`)의 응답 대기 중 중복 요청과 완료 뒤 재전송은 단 하나의 실행으로 합쳐 같은 `run_id` 를 돌려준다.
- 작업 공간이 없는(scratch) run 에서도 키 없는 동시 재개나 서로 다른 재개 의도의 동시 재개가 중복 실행을 만들지 않는다(409).
- 앞 재개가 끝난 뒤의 서로 다른 재개 의도는 각각 별도 실행을 띄우고 응답 · `GET /api/runs/{id}` · `run.json` · `launch.json` · `events.ndjson` 에서 식별·추적된다.
- 실패·거절(202 비용 승인 대기 · 429 부하 · 400/404)한 재개는 자리를 돌려주고 이력을 오염시키지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import main as main_mod
from backend import run_manager, storage
from backend.executor.adapters.mock import MockAdapter
from _paths import REPO_ROOT
from _teams import solo


def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _wait_done(client: AsyncClient, run_id: str, tries: int = 120) -> dict:
    for _ in range(tries):
        r = (await client.get(f"/api/runs/{run_id}")).json()
        if r.get("status") != "running":
            return r
        await asyncio.sleep(0.03)
    raise AssertionError(f"run {run_id} did not finish")


@pytest.fixture
def env(tmp_path, monkeypatch):
    reg = tmp_path / "registry"
    shutil.copytree(REPO_ROOT / "registry", reg)
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    (tmp_path / "structures").mkdir()
    app = main_mod.create_app()
    app.state.adapter_factory = lambda e: MockAdapter(e)
    return app, tmp_path


async def _stopped_run(client: AsyncClient, *, sid: str = "resume_idem") -> str:
    struct = solo(sid=sid)
    rid = (await client.post("/api/runs", json={"structure": struct, "query": "checkpoint me"})).json()["run_id"]
    done = await _wait_done(client, rid)
    assert done["status"] == "completed"
    # 미완료 체크포인트로 표시해 재개 시 solver 노드가 실제로 실행되도록 한다
    storage.update_run(rid, {"status": "stopped", "node_executions": []})
    return rid


async def test_concurrent_same_request_id_coalesces_into_single_execution(env, monkeypatch):
    app, tmp_path = env
    async with _c(app) as c:
        source_id = await _stopped_run(c)
        entered = asyncio.Event()
        release = asyncio.Event()
        real_get_run = storage.get_run
        loop = asyncio.get_running_loop()

        def slow_get_run(rid):
            if rid == source_id:
                loop.call_soon_threadsafe(entered.set)
                asyncio.run_coroutine_threadsafe(release.wait(), loop).result(timeout=5)
            return real_get_run(rid)

        monkeypatch.setattr(storage, "get_run", slow_get_run)
        starts = 0
        real_exec_start = app.state.manager.exec_host.start

        def counting_start(bundle, bindings):
            nonlocal starts
            starts += 1
            return real_exec_start(bundle, bindings)

        monkeypatch.setattr(app.state.manager.exec_host, "start", counting_start)

        req1 = asyncio.create_task(c.post(f"/api/runs/{source_id}/resume", json={"request_id": "res_same_intent"}))
        await asyncio.wait_for(entered.wait(), timeout=5)
        req2 = asyncio.create_task(c.post(f"/api/runs/{source_id}/resume", headers={"Idempotency-Key": "res_same_intent"}))
        await asyncio.sleep(0.05)
        release.set()

        r1, r2 = await asyncio.gather(req1, req2)
        assert r1.status_code == 200 and r2.status_code == 200
        b1, b2 = r1.json(), r2.json()
        assert b1 == b2
        assert b1["resumed_from"] == source_id and b1["request_id"] == "res_same_intent"
        assert starts == 1

        # 완료 뒤 같은 request_id 를 다시 보내도 같은 run_id 를 돌려주고 새로 실행하지 않는다
        await _wait_done(c, b1["run_id"])
        replay = await c.post(f"/api/runs/{source_id}/resume", json={"request_id": "res_same_intent"})
        assert replay.status_code == 200 and replay.json() == b1
        assert starts == 1

        # 기록과 이벤트에서 재개 의도 식별자가 추적된다
        detail = (await c.get(f"/api/runs/{b1['run_id']}")).json()
        assert detail["resume_request_id"] == "res_same_intent"
        run_dir = next((tmp_path / "runs").glob(f"*/run_{b1['run_id']}"))
        launch_doc = json.loads((run_dir / "launch.json").read_text(encoding="utf-8"))
        assert launch_doc["resume_request_id"] == "res_same_intent"
        events = [json.loads(line) for line in (run_dir / "events.ndjson").read_text(encoding="utf-8").splitlines() if line.strip()]
        start_ev = next(ev for ev in events if ev["event"] == "run_start")
        assert start_ev["resume_request_id"] == "res_same_intent"


async def test_concurrent_keyless_or_different_intent_on_scratch_checkpoint_returns_409_and_single_run(env, monkeypatch):
    app, _ = env
    async with _c(app) as c:
        source_id = await _stopped_run(c, sid="resume_scratch_lock")
        # 느린 어댑터로 첫 재개 실행이 진행 중일 때를 만든다(workspace=None 스크래치 실행)
        app.state.adapter_factory = lambda e: MockAdapter(e, hang_nodes={"solver"})
        starts = 0
        real_exec_start = app.state.manager.exec_host.start

        def counting_start(bundle, bindings):
            nonlocal starts
            starts += 1
            return real_exec_start(bundle, bindings)

        monkeypatch.setattr(app.state.manager.exec_host, "start", counting_start)

        r1 = await c.post(f"/api/runs/{source_id}/resume")
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["request_id"].startswith("res_")
        # 진행 중 live GET 에서도 resume_request_id 와 resumed_from 이 보인다
        live = (await c.get(f"/api/runs/{b1['run_id']}")).json()
        assert live["status"] == "running" and live["resumed_from"] == source_id and live["resume_request_id"] == b1["request_id"]

        # 키 없는 중복 요청과 다른 request_id 의 동시 재개는 모두 409 로 막혀 실행이 1건만 돈다
        dup_keyless = await c.post(f"/api/runs/{source_id}/resume")
        dup_other = await c.post(f"/api/runs/{source_id}/resume", json={"request_id": "res_other_intent"})
        assert dup_keyless.status_code == 409 and dup_other.status_code == 409
        # 같은 서버 발급 request_id 로 재전송하면 409 가 아니라 200 으로 같은 실행을 돌려준다
        same_replay = await c.post(f"/api/runs/{source_id}/resume", json={"request_id": b1["request_id"]})
        assert same_replay.status_code == 200 and same_replay.json() == b1
        assert starts == 1

        await c.post(f"/api/runs/{b1['run_id']}/stop")
        await _wait_done(c, b1["run_id"])


async def test_distinct_resume_intents_after_completion_are_each_identifiable_and_traceable(env):
    app, _ = env
    async with _c(app) as c:
        source_id = await _stopped_run(c, sid="resume_distinct")

        first = await c.post(f"/api/runs/{source_id}/resume", json={"request_id": "res_intent_one"})
        assert first.status_code == 200
        f = first.json()
        await _wait_done(c, f["run_id"])

        second = await c.post(f"/api/runs/{source_id}/resume", json={"request_id": "res_intent_two"})
        assert second.status_code == 200
        s = second.json()
        await _wait_done(c, s["run_id"])

        third = await c.post(f"/api/runs/{source_id}/resume")
        assert third.status_code == 200
        t = third.json()
        await _wait_done(c, t["run_id"])

        assert len({f["run_id"], s["run_id"], t["run_id"]}) == 3
        assert len({f["request_id"], s["request_id"], t["request_id"]}) == 3
        assert (await c.get(f"/api/runs/{f['run_id']}")).json()["resume_request_id"] == "res_intent_one"
        assert (await c.get(f"/api/runs/{s['run_id']}")).json()["resume_request_id"] == "res_intent_two"
        assert (await c.get(f"/api/runs/{t['run_id']}")).json()["resume_request_id"] == t["request_id"]


async def test_failed_or_refused_resume_releases_claim_and_allows_retry(env, monkeypatch):
    from backend import system_load

    app, _ = env
    async with _c(app) as c:
        source_id = await _stopped_run(c, sid="resume_retry_after_refusal")
        busy = {"on": True}
        monkeypatch.setattr(
            system_load.sampler, "latest",
            lambda max_age=system_load.FRESH_S: (
                {"state": "critical", "can_start": 0, "limited_by": ["memory"], "gpus": None,
                 "memory": {"total_gb": 62.0, "available_gb": 2.0, "used_percent": 97.0},
                 "cpu": {"logical": 8, "used_percent": 20.0}}
            ) if busy["on"] else None,
        )
        refused = await c.post(f"/api/runs/{source_id}/resume", json={"request_id": "res_after_429"})
        assert refused.status_code == 429
        assert source_id not in app.state.manager._active_resumes

        busy["on"] = False
        ok = await c.post(f"/api/runs/{source_id}/resume", json={"request_id": "res_after_429"})
        assert ok.status_code == 200 and ok.json()["request_id"] == "res_after_429"
        await _wait_done(c, ok.json()["run_id"])


async def test_invalid_or_mismatched_resume_request_id_is_rejected(env):
    app, _ = env
    async with _c(app) as c:
        source_id = await _stopped_run(c, sid="resume_invalid_id")
        for bad in ("", "   ", "../escape", "has space", "a" * 129, "-leading-dash"):
            r = await c.post(f"/api/runs/{source_id}/resume", json={"request_id": bad})
            assert r.status_code == 400, (bad, r.text)
        mismatch = await c.post(
            f"/api/runs/{source_id}/resume",
            json={"request_id": "res_body_1"},
            headers={"Idempotency-Key": "res_header_2"},
        )
        assert mismatch.status_code == 400
        # 같은 값이면 통과한다
        matched = await c.post(
            f"/api/runs/{source_id}/resume",
            json={"request_id": "res_match_1"},
            headers={"Idempotency-Key": "res_match_1"},
        )
        assert matched.status_code == 200 and matched.json()["request_id"] == "res_match_1"
        await _wait_done(c, matched.json()["run_id"])


def test_run_manager_reserve_blocks_duplicate_resume_from_id_without_workspace(env):
    app, _ = env
    m = app.state.manager
    first = m.reserve(None, resume_from_id="ckpt001")
    try:
        with pytest.raises(run_manager.ResumeBusy):
            m.reserve(None, resume_from_id="ckpt001")
    finally:
        first.release()
    # 해제 뒤에는 다시 잡을 수 있다
    second = m.reserve(None, resume_from_id="ckpt001")
    second.release()
    assert not m._active_resumes and m._reserved == 0

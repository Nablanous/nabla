"""Chat 턴의 작업 기록 라우트(D588) — `GET /api/runs/{run_id}/trace` · `GET /api/chat/sessions/{sid}/trace`.

실제 러너가 가짜 어댑터의 진행 조각을 `events.ndjson` 에 남기고, 라우트가 그 파일을 단계로 접는다. 도는 run 은 어댑터가 도구 호출 뒤에서 시험이 풀어 줄
때까지 기다려 `live` 를 결정적으로 잰다. 모델 · 벤더를 부르지 않는다.
"""
from __future__ import annotations

import asyncio

import pytest

from backend import sessions
from backend.executor.adapters.mock import MockAdapter

from _surface_helpers import _c, _until_done, make_surface_app


class _TraceAdapter(MockAdapter):
    """생각 → 도구 호출 → (시험이 풀면) 결과 → 모의 답. `gate` 가 없으면 기다리지 않는다."""

    gate: "asyncio.Event | None" = None

    async def call(self, prompt, node_spec, workspace_dir, *, on_progress=None, **kwargs):
        if on_progress is not None:
            on_progress({"kind": "think", "text": "Plan: read the notes,\nthen answer."})
            on_progress({"kind": "tool", "tool": "Read", "target": "notes.txt", "call_id": "c1"})
            if type(self).gate is not None:
                await type(self).gate.wait()
            on_progress({"kind": "result", "call_id": "c1", "ok": True, "text": "alpha", "lines": 1})
        return await super().call(prompt, node_spec, workspace_dir, on_progress=on_progress, **kwargs)


SOLO = {
    "meta": {"id": "solo", "name": "solo", "version": 1, "status": "draft"},
    "graph": {"nodes": [{"id": "agent", "model": {"id": "claude-code"}, "role_prompt": "do"}], "edges": [],
              "parallel_groups": [], "final_output": "agent"},
    "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
}


@pytest.fixture
def trace_app(tmp_path, monkeypatch):
    _TraceAdapter.gate = None
    yield make_surface_app(tmp_path, monkeypatch, adapter_cls=_TraceAdapter)
    _TraceAdapter.gate = None


async def _until_step(c, rid, kind, tries=400):
    for _ in range(tries):
        r = await c.get(f"/api/runs/{rid}/trace")
        if r.status_code == 200 and any(s["kind"] == kind for t in r.json()["turns"] for s in t["steps"]):
            return r.json()
        await asyncio.sleep(0.01)
    raise AssertionError(f"no {kind} step appeared")


async def test_a_running_turn_is_live_and_a_finished_one_is_timed(trace_app):
    _TraceAdapter.gate = asyncio.Event()
    async with _c(trace_app) as c:
        r = await c.post("/api/runs", json={"query": "Read the notes", "structure": SOLO})
        assert r.status_code == 200, r.text
        rid = r.json()["run_id"]
        live = await _until_step(c, rid, "tool")
        assert live["live"] is True and live["status"] == "running" and live["run_id"] == rid
        (turn,) = live["turns"]
        call = next(s for s in turn["steps"] if s["kind"] == "tool")
        assert (call["title"], call["detail"], call["status"], call["ended_at"]) == ("Read", "notes.txt", "running", None)
        assert turn["status"] == "running" and turn["harness"] == "Claude Code"
        _TraceAdapter.gate.set()
        await _until_done(c, rid)
        done = (await c.get(f"/api/runs/{rid}/trace")).json()
    assert done["live"] is False and done["status"] == "completed"
    (turn,) = done["turns"]
    thought = next(s for s in turn["steps"] if s["kind"] == "thinking")
    call = next(s for s in turn["steps"] if s["kind"] == "tool")
    assert thought["text"] == "Plan: read the notes,\nthen answer." and thought["source"] == "summary"
    assert call["status"] == "ok" and call["seconds"] is not None and call["result"]["text"] == "alpha"
    assert turn["status"] == "ok" and turn["seconds"] is not None
    assert [s["id"] for s in turn["steps"]] == [f"s{n}" for n in range(1, len(turn["steps"]) + 1)]


async def test_the_node_filter_and_missing_runs(trace_app):
    async with _c(trace_app) as c:
        rid = (await c.post("/api/runs", json={"query": "q", "structure": SOLO})).json()["run_id"]
        await _until_done(c, rid)
        assert [t["node"] for t in (await c.get(f"/api/runs/{rid}/trace", params={"node": "agent"})).json()["turns"]] == ["agent"]
        assert (await c.get(f"/api/runs/{rid}/trace", params={"node": "other"})).json()["turns"] == []
        assert (await c.get("/api/runs/nope/trace")).status_code == 404
        assert (await c.get("/api/runs/a*b/trace")).status_code == 404       # 글롭 문자는 다른 run 의 폴더를 집지 않는다


async def test_a_chat_session_lists_its_turns(trace_app):
    async with _c(trace_app) as c:
        rid = (await c.post("/api/runs", json={"query": "Read the notes", "structure": SOLO})).json()["run_id"]
        await _until_done(c, rid)
        sessions.save_doc({"id": "chat-trace-1", "messages": [
            {"role": "user", "text": "Read the notes", "id": "q1", "timestamp": "2026-11-06T03:00:00Z"},
            {"role": "assistant", "text": "Done.", "run_id": rid, "speaker": "claude", "reply_to": "q1"}]})
        r = await c.get("/api/chat/sessions/chat-trace-1/trace")
        assert r.status_code == 200, r.text
        body = r.json()
        (row,) = body["turns"]
        assert (row["turn"], row["run_id"], row["question"], row["asked_at"], row["status"]) == \
            (1, rid, "Read the notes", "2026-11-06T03:00:00Z", "completed")
        assert row["totals"]["tools"] == 1 and row["coverage"]["thinking"] == "summary" and body["before"] is None
        assert (await c.get("/api/chat/sessions/chat-trace-1/trace", params={"limit": 0})).status_code == 400
        assert (await c.get("/api/chat/sessions/chat-trace-1/trace", params={"limit": 101})).status_code == 400
        assert (await c.get("/api/chat/sessions/chat-trace-1/trace", params={"before": 0})).status_code == 400
        assert (await c.get("/api/chat/sessions/_bad/trace")).status_code == 400
        assert (await c.get("/api/chat/sessions/nobody/trace")).status_code == 404


async def test_the_trace_matches_the_cli_json(trace_app, capsys):
    """HTTP 와 CLI 는 같은 함수의 같은 JSON 이다 — 만든 때(`generated_at`)만 다르다."""
    import json

    from backend import turn_trace

    async with _c(trace_app) as c:
        rid = (await c.post("/api/runs", json={"query": "q", "structure": SOLO})).json()["run_id"]
        await _until_done(c, rid)
        http = (await c.get(f"/api/runs/{rid}/trace")).json()
    direct = json.loads(json.dumps(turn_trace.run_trace(rid, folder=turn_trace.run_folder(rid))))
    http.pop("generated_at"), direct.pop("generated_at")
    assert http == direct


def test_both_trace_routes_stay_host_only_and_closed_to_accounts_and_connection_keys():
    """두 trace 라우트는 형제(`/events` · `/chat/sessions/{sid}`)처럼 `HOST` 다 — 계정(owner · editor · viewer)에도 연결 열쇠에도 닫혀 있다.
    이 행을 READ 로 바꾸면 생각 글 · 도구 출력이 Viewer 계정에 열린다(검토 OC4: 지금까지 이 두 줄을 잠그는 시험이 없었다)."""
    from backend import connection_keys
    from backend import route_capabilities as caps

    for template in ("/api/runs/{run_id}/trace", "/api/chat/sessions/{sid}/trace"):
        found = ("GET", template, {})
        assert caps.ROUTE_CAPABILITIES[("GET", template)].capability == "host", template
        assert not any(caps.account_route_allowed(found, role) for role in ("owner", "editor", "viewer")), template
        assert connection_keys.authorize(found, b"", {"id": "conn_trace"}) is not None, template

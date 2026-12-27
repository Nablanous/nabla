"""검토 루프 2 — API e2e(mock 어댑터, 격리 루트): 저장 → 실행(human 게이트·노드별 permission·org 확장)
→ 승인 → 이벤트·활성·기록, 노드 하나 run(`POST /api/runs` 의 `agent`), 로스터 status 전량."""
from __future__ import annotations

import asyncio
import threading

import pytest

pytestmark = pytest.mark.human_api

from backend import storage
from backend.executor.adapters.mock import MockAdapter

from _surface_helpers import _c, make_surface_app, until_active, until_events_done
from _optional import needs_seed_roster

SEEN: dict[str, str] = {}


class CapturingMock(MockAdapter):
    async def call(self, prompt, node_spec, workspace_dir, **kw):
        SEEN[str(node_spec.get("id"))] = str(kw.get("permission"))
        return await super().call(prompt, node_spec, workspace_dir, **kw)


@pytest.fixture
def app(tmp_path, monkeypatch):
    # S9 — 실 로스터(상속 데스크탑 에이전트 + 카탈로그 launch 행)를 복사하므로 `agent_ref` 노드의 기본이 pty 가 된다.
    # 이 스펙은 MockAdapter 의 headless 결합만 본다 — 실 TUI 를 띄우면 안 되니 기본을 headless 로 고정한다.
    SEEN.clear()
    return make_surface_app(tmp_path, monkeypatch, adapter_cls=CapturingMock, headless_default=True)


def _sub():
    return {
        "meta": {"id": "r2sub", "name": "r2 sub", "version": 1, "status": "testing"},
        "graph": {"nodes": [{"id": "inner", "agent_ref": "codex", "role_prompt": "inner", "permission": "plan"}],
                  "edges": [], "parallel_groups": [], "final_output": "inner"},
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


def _team():
    return {
        "meta": {"id": "r2team", "name": "r2 team", "version": 1, "status": "testing"},
        "graph": {
            "nodes": [
                {"id": "planner", "agent_ref": "claude", "role": {"title": "Planner", "scope": "plan"},
                 "role_prompt": "plan", "permission": "edits", "transport": "headless", "session_scope": "node"},
                {"id": "gate", "kind": "human", "prompt": "ok?"},
                {"id": "impl", "agent_ref": "codex", "role_prompt": "do", "permission": "full"},
                {"id": "blk", "kind": "org", "org_ref": "r2sub", "role_prompt": "nested"},
            ],
            "edges": [
                {"from": "planner", "to": "gate", "transfer": {"mode": "relay", "payload": "handoff"},
                 "handoff": {"goal": "approve", "done_criteria": "approved"}},
                {"from": "gate", "to": "impl", "transfer": {"mode": "relay"}},
                {"from": "impl", "to": "blk", "transfer": {"mode": "relay"}},
            ],
            "parallel_groups": [], "final_output": "blk",
        },
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


async def _until(c, run_id, pred, tries=400):
    return await until_active(c, run_id, pred, tries=tries)


async def _until_done(c, run_id, tries=400):
    return await until_events_done(c, run_id, tries=tries)


@needs_seed_roster
async def test_r2_save_run_gate_approve_permissions_and_records(app):
    async with _c(app) as c:
        assert (await c.post("/api/structures", json=_sub())).status_code in (200, 201)
        r = await c.post("/api/structures", json=_team())
        assert r.status_code in (200, 201), r.text
        saved = (await c.get("/api/structures/r2team")).json()
        pl = next(n for n in saved["graph"]["nodes"] if n["id"] == "planner")
        assert pl.get("permission") == "edits" and pl.get("role", {}).get("title") == "Planner"
        assert pl.get("transport") == "headless" and pl.get("session_scope") == "node"

        # edits run — 노드 값이 run 값을 이기는 자리(D108). plan run 은 천장이라 예외다(아래 plan run 테스트).
        r = await c.post("/api/runs", json={"structure_id": "r2team", "query": "q", "permission": "edits"})
        assert r.status_code == 200, r.text
        rid = r.json()["run_id"]
        run = await _until(c, rid, lambda run: "gate" in run.get("waiting", []))
        assert run["nodes"]["planner"]["state"] == "done"
        assert run["nodes"]["gate"]["state"] == "waiting"
        r = await c.post(f"/api/runs/{rid}/nodes/gate/approve", json={"text": "go"})
        assert r.status_code == 200, r.text
        ev = await _until_done(c, rid)
        events = ev["events"]
        kinds = [e["event"] for e in events]
        assert kinds[0] == "run_start" and kinds[-1] == "run_end"
        assert all("ts" in e for e in events)
        starts = [e["node"] for e in events if e["event"] == "node_start"]
        ends = [e["node"] for e in events if e["event"] == "node_end"]
        assert sorted(starts) == sorted(ends), (starts, ends)
        # 노드별 permission 이 어댑터에 닿았다 — run 값(edits)을 노드 값이 이긴다, org 내부 노드까지
        assert SEEN.get("planner") == "edits", SEEN
        assert SEEN.get("impl") == "full", SEEN
        assert SEEN.get("blk.inner") == "plan", SEEN
        r = await c.post(f"/api/runs/{rid}/nodes/gate/approve", json={})
        assert r.status_code == 409, r.text
        rec = (await c.get(f"/api/runs/{rid}")).json()
        assert rec["status"] == "completed" and rec.get("schema") == 2
        st = rec["node_states"]
        assert {st[n]["state"] for n in ("planner", "gate", "impl", "blk.inner")} == {"done"}
        assert rec["node_states"]["gate"]["agent_id"] is None
        assert "events_file" not in rec and "run_dir" not in rec
        stored = storage.get_run(rid)
        assert stored["events_file"].endswith("events.ndjson") and stored.get("run_dir")
        impl = next(e for e in rec["node_executions"] if e["node"] == "impl")
        assert "go" in impl["prompt_composed"]
        planner = next(e for e in rec["node_executions"] if e["node"] == "planner")
        assert "## 과제 (Task)" in planner["prompt_composed"]
        assert planner["prompt_composed"].index("[산출물 폴더]") < planner["prompt_composed"].index("입력 (Input Context)")
        act = (await c.get("/api/runs/active")).json()["runs"]
        assert all(x["run_id"] != rid for x in act)


@needs_seed_roster
async def test_r2_a_plan_run_caps_the_nodes_that_name_a_permission(app):
    """plan run 은 천장이다(D119) — API 로 plan run 을 띄우면 edits·full 을 명시한 노드도, org 안의 노드도 plan 으로
    돈다. 예전엔 노드 값이 이겨 planner 는 edits, impl 은 full 로 어댑터에 갔고 planner 는 산출물 폴더 안내까지 받았다."""
    async with _c(app) as c:
        await c.post("/api/structures", json=_sub())
        await c.post("/api/structures", json=_team())
        r = await c.post("/api/runs", json={"structure_id": "r2team", "query": "q", "permission": "plan"})
        assert r.status_code == 200, r.text
        rid = r.json()["run_id"]
        await _until(c, rid, lambda run: "gate" in run.get("waiting", []))
        assert (await c.post(f"/api/runs/{rid}/nodes/gate/approve", json={"text": "go"})).status_code == 200
        await _until_done(c, rid)
        assert {SEEN.get(n) for n in ("planner", "impl", "blk.inner")} == {"plan"}, SEEN
        rec = (await c.get(f"/api/runs/{rid}")).json()
        assert rec["status"] == "completed" and rec["permission"] == "plan"
        for n in ("planner", "impl"):
            p = next(e for e in rec["node_executions"] if e["node"] == n)["prompt_composed"]
            assert "[계획 모드]" in p and "[산출물 폴더]" not in p, n


@needs_seed_roster
async def test_r2_reject_is_a_decision_that_stops_the_run(app):
    """사람의 거절은 결정이다(D121) — 노드는 ok, gate→impl 은 조건이 없어 거절을 받아 가지 않으므로 run 은 stopped·
    rejected(예전: 노드 failed · run failed)."""
    async with _c(app) as c:
        await c.post("/api/structures", json=_sub())
        await c.post("/api/structures", json=_team())
        rid = (await c.post("/api/runs", json={"structure_id": "r2team", "query": "q"})).json()["run_id"]
        await _until(c, rid, lambda run: "gate" in run.get("waiting", []))
        r = await c.post(f"/api/runs/{rid}/nodes/gate/reject", json={"text": "no"})
        assert r.status_code == 200
        await _until_done(c, rid)
        rec = (await c.get(f"/api/runs/{rid}")).json()
        assert rec["node_states"]["gate"]["state"] == "stopped"
        assert rec["node_states"]["gate"]["reason"] == "rejected"
        assert rec["status"] == "stopped"
        assert next(e for e in rec["node_executions"] if e["node"] == "gate")["status"] == "ok"
        assert rec["node_states"]["impl"]["state"] in ("idle", "skipped")


@needs_seed_roster
async def test_r2_agent_run_runs_roster_agent(app):
    """노드 하나 run(`POST /api/runs` 의 `agent`, D651 3단계 - 채팅 턴의 후신)이 로스터 에이전트를 끝까지 돌린다."""
    async with _c(app) as c:
        r = await c.post("/api/runs", json={"query": "hello", "agent": {"id": "claude"}})
        assert r.status_code == 200, r.text
        rid = r.json()["run_id"]
        ev = await _until_done(c, rid)
        ends = [e for e in ev["events"] if e["event"] == "node_end"]
        assert ends and ends[-1]["status"] == "ok" and ends[-1]["agent_id"] == "claude"
        rec = (await c.get(f"/api/runs/{rid}")).json()
        assert rec["status"] == "completed"
        r = await c.post("/api/runs", json={"query": "hello", "agent": {"id": "nope"}})
        assert r.status_code == 404
        r = await c.post("/api/runs", json={"query": "hello"})
        assert r.status_code == 400


@needs_seed_roster
async def test_r2_roster_status_for_every_agent(app, monkeypatch):
    from backend import harness_catalog, hostpath
    monkeypatch.setattr(hostpath, "resolve_exe", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda *a, **k: None, raising=False)
    async with _c(app) as c:
        rows = (await c.get("/api/registry/roster")).json()
        rows = rows if isinstance(rows, list) else rows.get("agents", [])
        assert len(rows) >= 8
        for a in rows:
            r = await c.get(f"/api/registry/roster/{a['id']}/status")
            assert r.status_code == 200, (a["id"], r.text)
            s = r.json()
            assert {"installed", "logged_in", "key", "last_probe"} <= set(s), (a["id"], s)
            assert s["key"] in ("not_needed", "needed", "present", "missing")
    # 상태 라우트는 편마다 뒤 계산 스레드(`roster_api._refresh_status`)를 띄운다. 이 시험의 패치가 살아 있는 동안 끝나기를 기다린다 - 안 기다리면
    # 패치가 풀린 뒤 스레드가 진짜 ~/.codex/models_cache.json 을 읽고, 밀폐 가드가 그때 돌던 다음 시험을 탓한다
    for t in [t for t in threading.enumerate() if t.name.startswith(("nabla-status:", "nabla-auth-probe:"))]:
        await asyncio.to_thread(t.join, 30)
        assert not t.is_alive(), f"{t.name} did not finish"

"""run 의 출처 칸 `origin`(hub02-task-core) — Task 경로가 시작한 run 만 갖고, 일반 요청 본문으로는 못 넣으며, 옛 run 은 키가 없다.

첫 시험은 실제 러너를 mock 어댑터로 돌린다(`NABLA_MOCK=1` 의 `MockAdapter`, 즉석 solo 노드는 headless 다). 실 TUI 가 새면
`PtySession` 자리에서 멈춘다.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.human_api
from httpx import ASGITransport, AsyncClient

from backend import run_recovery, storage, tasks
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _optional import needs_seed_roster

CONN = "claude-desktop"


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    """안전망 — 이 파일의 어떤 시험도 실제 TUI 를 띄우지 않는다(pty 전송로로 새면 여기서 멈춘다)."""
    import backend.executor.team_runner as tr

    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(tr, "PtySession", _refuse)


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    tasks.put_connection(CONN, {"service": "claude", "allow": {"agents": ["codex"], "max_permission": "plan"}})
    return tmp_path


@needs_seed_roster
async def test_a_task_run_records_its_origin_in_run_json_and_launch_json(root):
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
        task = (await api.post("/api/tasks", json={
            "connection": CONN, "request_id": "real-1", "agent_id": "codex", "task": "Say hello",
            "permission": "plan", "origin": {"service": "chatgpt", "conversation_ref": "https://chatgpt.com/c/1"}})).json()
        assert task["status"] == "running" and task["approval"]["state"] == "auto"
        run_id = task["runs"][0]["run_id"]
        for _ in range(400):                       # mock 러너는 금방 끝난다 — 넉넉한 상한(20초)
            got = (await api.get(f"/api/tasks/{task['id']}")).json()
            if got["status"] not in tasks.LIVE:
                break
            await asyncio.sleep(0.05)
        handle = app.state.manager.handles[run_id]
        await asyncio.wait_for(handle.done.wait(), timeout=20)
        got = (await api.get(f"/api/tasks/{task['id']}")).json()
    assert got["status"] == "completed", got
    assert got["result"]["mock_run"] is True and got["result"]["summary"]
    run = storage.get_run(run_id)
    origin = {"task_id": task["id"], "connection": CONN, "service": "claude"}
    assert run["origin"] == origin                  # 연결의 service — 모델이 주장한 chatgpt 가 아니다
    assert run["permission"] == "plan" and run["source"] == "chat"
    launch = json.loads((Path(run["run_dir"]) / run_recovery.LAUNCH_FILE).read_text(encoding="utf-8"))
    assert launch["origin"] == origin


@needs_seed_roster
async def test_plain_run_and_agent_run_requests_cannot_set_origin(root, monkeypatch):
    seen: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        seen.append(kwargs)
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    forged = {"task_id": "task_" + "0" * 32, "connection": CONN, "service": "claude"}
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as api:
        team = await api.post("/api/runs", json={"query": "hi", "model_id": "codex", "origin": forged})
        # 노드 하나 run(D651 3단계 - 위임 Task 가 엔진 밖에서 도는 길)도 같다 - 출처는 Task 경로의 프로세스 안 키워드로만 실린다
        agent = await api.post("/api/runs", json={"query": "hi", "agent": {"id": "codex"}, "origin": forged})
    assert team.status_code == 200 and agent.status_code == 200, (team.text, agent.text)
    assert len(seen) == 2 and all("origin" not in kw for kw in seen)


def test_runs_without_origin_keep_their_shape_and_read_as_none(root):
    d = root / "runs" / "2026-07-01" / "run_abcdef123456"
    d.mkdir(parents=True)
    old = {"run_id": "abcdef123456", "status": "completed", "final_output": "old answer"}
    (d / "run.json").write_text(json.dumps(old), encoding="utf-8")
    run = storage.get_run("abcdef123456")
    assert run == old and run.get("origin") is None
    status, result = tasks.derive({"status": "running", "result": {}}, run)
    assert status == "completed" and result["summary"] == "old answer"


def test_recovery_keeps_the_origin_of_a_killed_task_run(root, monkeypatch):
    run_dir = root / "runs" / "2026-10-10" / "run_0123456789ab"
    runner = SimpleNamespace(run_dir=run_dir, workspace=None, run_id="0123456789ab", structure={"meta": {"id": "x"}},
                             query="q", mode="chat", permission="plan", attachments=[], resumed_from=None)
    origin = {"task_id": "task_" + "a" * 32, "connection": CONN, "service": "claude"}
    run_recovery.write_launch(runner, kind="server", source="chat", origin=origin)
    plain_dir = root / "runs" / "2026-10-10" / "run_0123456789ac"
    run_recovery.write_launch(SimpleNamespace(**{**vars(runner), "run_dir": plain_dir, "run_id": "0123456789ac"}),
                              kind="server")
    monkeypatch.setattr(run_recovery, "owner_alive", lambda _d: False)
    record = run_recovery.recover(run_dir)
    assert record is not None and record["origin"] == origin and record["status"] == "stopped"
    plain = run_recovery.recover(plain_dir)
    assert plain is not None and "origin" not in plain

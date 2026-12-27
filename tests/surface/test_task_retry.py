"""위임 Task 의 재시도(TB5, D627) - 실패 · 멈춤으로 끝난 Task 의 마지막 run 을 체크포인트에서 이은 새 run 이 **같은 Task** 의 `runs[]` 끝에 `retry` 로 붙고,
Task 는 그 run 을 따라 다시 적힌다. 사람이 Runs 에서 재개하는 길(D19)과 달리 새 run 이 `origin` 을 이어 Task 와 연결의 기록이 끊기지 않는다.

실제 앱 · 실제 실행 관리자에 mock 어댑터(`NABLA_MOCK=1` - 모델 호출 0)로 잰다. 시작 승인(D551)은 conftest 가 끈 판이라 위임이 곧바로 시작한다.
"""
from __future__ import annotations

import os
import shutil
import time
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient

from backend import roster, runs_api, storage, tasks
from backend.main import create_app
from _paths import REPO_ROOT
from _optional import needs_seed_roster

CONN = "claude-desktop"
TEAM = "ask-crew"


def _team() -> dict[str, Any]:
    """planner(codex) → ask(사람 노드의 질문) → impl(codex). 멈춘 run 을 이으면 planner 는 건너뛰고 ask 에서 다시 묻는다."""
    def agent_node(nid: str, prompt: str) -> dict[str, Any]:
        node = runs_api._agent_solo_structure("codex", roster.get_agent("codex"))["graph"]["nodes"][0]
        node.update(id=nid, role_prompt=prompt)
        return node

    team = runs_api._agent_solo_structure("codex", roster.get_agent("codex"))
    team["meta"].update(id=TEAM, name="Ask crew")
    team["graph"] = {"nodes": [agent_node("planner", "List two database options"),
                                {"id": "ask", "kind": "human", "prompt": "Which database should we use?", "role": {"title": "Pick the database"}},
                                agent_node("impl", "Build with the chosen database")],
                      "edges": [{"from": "planner", "to": "ask", "transfer": {"mode": "relay"}},
                                {"from": "ask", "to": "impl", "transfer": {"mode": "relay"}}],
                      "parallel_groups": [], "final_output": "impl"}
    return team


@pytest.fixture
def client(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    storage.save_structure(_team())
    tasks.put_connection(CONN, {"service": "claude", "allow": {"agents": ["codex"], "teams": [TEAM], "max_permission": "plan"}})
    with TestClient(create_app()) as c:
        yield c


def person(client) -> dict[str, str]:
    """브라우저 세션 - 진짜 로그인(`AuthStore.login`)으로 만든 쿠키만 싣는다. 토큰 머리는 비운다."""
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest owner")
    assert status == 200 and raw
    return {"Authorization": "", "Cookie": f"{store.cookie_name}={raw}"}


def until(fn: Callable[[], Any], what: str, seconds: float = 20.0) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"{what} never happened")


def waiting_on(client, rid: str, node: str) -> bool:
    return any(r["run_id"] == rid and node in r.get("waiting", []) for r in client.get("/api/runs/active").json()["runs"])


def run_status(client, rid: str) -> str | None:
    r = client.get(f"/api/runs/{rid}")
    return r.json().get("status") if r.status_code == 200 else None


def stopped_task(client) -> tuple[str, str]:
    """위임 → 사람 노드에서 기다림 → 멈춤. (Task id, 멈춘 run id)."""
    made = client.post("/api/tasks", json={"connection": CONN, "request_id": "r1", "team_id": TEAM, "task": "Pick a database and build"})
    assert made.status_code == 200, made.text
    task_id, first = made.json()["id"], made.json()["runs"][0]["run_id"]
    until(lambda: waiting_on(client, first, "ask"), "the first run waiting on the question")
    assert client.post(f"/api/tasks/{task_id}/stop").json()["action"] == "stop_requested"
    until(lambda: run_status(client, first) == "stopped", "the first run stopping")
    until(lambda: client.get(f"/api/tasks/{task_id}").json()["status"] == "stopped", "the task following its stopped run")
    return task_id, first


@needs_seed_roster
def test_a_stopped_delegated_task_retries_into_the_same_task_and_finishes_after_the_answer(client):
    task_id, first = stopped_task(client)
    detail = client.get(f"/api/task-board/{task_id}").json()
    assert detail["retry"] == {"available": True, "run_id": first, "reason": None, "via": "task"}

    retried = client.post(f"/api/task-board/{task_id}/retry", headers=person(client), json={"base_revision": detail["revision"]})
    assert retried.status_code == 200, retried.text
    doc = retried.json()
    assert doc["id"] == task_id and doc["status"] == "running"
    assert [r["kind"] for r in doc["runs"]] == ["initial", "retry"]
    second = doc["runs"][1]["run_id"]
    assert doc["runs"][1]["retry_of"] == first and doc["runs"][1]["by"] == "human" and second != first
    assert len(tasks.list_tasks(connection=CONN)) == 1                      # 새 Task 가 생기지 않는다

    # 이은 run 은 끝난 노드를 건너뛰고 같은 질문에서 다시 묻는다 - 답하면 이어서 끝난다
    until(lambda: waiting_on(client, second, "ask"), "the retried run asking again")
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "waiting"
    answer = client.post(f"/api/runs/{second}/nodes/ask/approve", headers=person(client), json={"text": "SQLite is enough"})
    assert answer.status_code == 200, answer.text
    until(lambda: run_status(client, second) == "completed", "the retried run finishing")
    run = client.get(f"/api/runs/{second}").json()
    assert run["origin"]["task_id"] == task_id and run["origin"]["connection"] == CONN       # Task 의 기록에 남는다
    assert run["resumed_from"] == first
    assert "planner" not in {e["node"] for e in run["node_executions"]}                       # 끝난 노드는 다시 돌지 않았다
    assert "SQLite is enough" in next(e for e in run["node_executions"] if e["node"] == "impl")["prompt_composed"]

    done = until(lambda: (lambda t: t if t["status"] == "completed" else None)(client.get(f"/api/tasks/{task_id}").json()), "the task finishing")
    assert [r["run_id"] for r in done["runs"]] == [first, second]
    board = client.get(f"/api/task-board/{task_id}").json()
    assert [h["kind"] for h in board["history"]] == ["initial", "retry"]
    assert board["retry"]["available"] is False
    again = client.post(f"/api/task-board/{task_id}/retry", headers=person(client))
    assert again.status_code == 409 and again.json()["detail"] == tasks.RETRY_COMPLETED


@needs_seed_roster
def test_only_a_browser_session_can_retry_and_a_token_starts_nothing(client):
    task_id, first = stopped_task(client)
    refused = client.post(f"/api/task-board/{task_id}/retry")                 # 전역 토큰(conftest 가 싣는다)
    assert refused.status_code == 403, refused.text
    assert refused.json()["needs"] == "session"
    assert [r["run_id"] for r in client.get(f"/api/tasks/{task_id}").json()["runs"]] == [first]
    assert not client.get("/api/runs/active").json()["runs"]


@needs_seed_roster
def test_a_paid_task_a_revoked_connection_or_a_stale_view_is_refused_without_a_new_run(client):
    task_id, first = stopped_task(client)
    who = person(client)
    # 종량 대상(비용 승인을 쓴 Task) - 새 비용 승인 길이 없어 거절하고, 상세는 단추 대신 까닭을 말한다
    path = tasks.task_path(task_id)
    original = path.read_bytes()
    doc = tasks.read_task(task_id)
    tasks._write_task({**doc, "cost": {"approval_id": "spa_" + "0" * 32, "state": "settled"}})
    paid = client.post(f"/api/task-board/{task_id}/retry", headers=who)
    assert paid.status_code == 409 and paid.json()["detail"] == tasks.RETRY_PAID
    assert client.get(f"/api/task-board/{task_id}").json()["retry"] == {"available": False, "run_id": None, "reason": tasks.RETRY_PAID}
    path.write_bytes(original)

    stale = client.post(f"/api/task-board/{task_id}/retry", headers=who, json={"base_revision": "0" * 16})
    assert stale.status_code == 409 and stale.json()["revision"]
    assert client.post(f"/api/task-board/{task_id}/retry", headers=who, json={"why": "x"}).status_code == 400
    assert client.post("/api/task-board/task_" + "f" * 32 + "/retry", headers=who).status_code == 404

    assert client.post(f"/api/connections/{CONN}/revoke").status_code == 200
    revoked = client.post(f"/api/task-board/{task_id}/retry", headers=who)
    assert revoked.status_code == 409 and "revoked" in revoked.json()["detail"]
    assert [r["run_id"] for r in tasks.read_task(task_id)["runs"]] == [first]
    assert not client.get("/api/runs/active").json()["runs"]


@needs_seed_roster
def test_a_task_that_has_not_finished_cannot_be_retried(client):
    made = client.post("/api/tasks", json={"connection": CONN, "request_id": "r2", "team_id": TEAM, "task": "Still going"})
    task_id, rid = made.json()["id"], made.json()["runs"][0]["run_id"]
    until(lambda: waiting_on(client, rid, "ask"), "the run waiting on the question")
    refused = client.post(f"/api/task-board/{task_id}/retry", headers=person(client))
    assert refused.status_code == 409 and refused.json()["detail"] == tasks.RETRY_NOT_FINISHED
    client.post(f"/api/tasks/{task_id}/stop")
    until(lambda: run_status(client, rid) == "stopped", "the run stopping")

"""위임 Task 의 엔진 스레드 갈래(D651 3단계 - 설계 §5.3) — 진짜 앱(`create_app()`)의 Task 라우트 · 승인 · 보드 · MCP 다리를 지난다.

엔진 서버 자리에는 메모리 가짜(`tests/_engine_fake.py`, httpx `MockTransport`)가 있고 그 비용 문 자리에 Nabla 의 진짜 판정(`spend_chat_engine.admit`)이 끼어 있다 - 엔진이
Nabla 를 부르는 것과 같은 문이다. Nabla 실행기의 갈래(노드 하나 run)는 `RunManager.start` 를 가로채 러너에 넘어간 구조만 담는다. 실제 엔진 · 모델 · CLI 는 하나도 뜨지 않는다.

재는 것: 요청 때의 실행 자리와 조건 지문 · 승인 → 스레드 · 같은 `commandId` 의 다시 보내기 · 후속은 같은 스레드 · 멈춤 · 기다림 → Needs you 와 Inbox 줄 · 결과 → `get_task` ·
엔진이 꺼진 뒤의 시작 거절 · 엔진이 못 돌리는 담당은 Nabla 의 노드 하나 run · 재시도는 같은 스레드에 다시 보내기 · 과제 기억 · 연결이 읽는 MCP 의 Task 꼴(스냅숏).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient

from backend import app_connections, chat_engine, engine_threads, task_conditions, task_threads, tasks
from backend.chat_engine import EngineError
from backend.main import RunManager, create_app
from conftest import TEST_API_TOKEN

from _chat_engine_world import account, custom
from _engine_fake import (MANAGED_ORIGIN, TASK_CONN, delegated_task, engine_runner, engine_world, managed_engine, nabla_door,
                          task_connection, write_record)
from _git_template import copy_repo
from _optional import needs

pytestmark = [pytest.mark.no_api_auth, pytest.mark.start_approval]

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
CONN = TASK_CONN
BRIEF = "Fix the login redirect"


def _git(path: Path) -> Path:
    """작업 폴더 - 진짜 git 저장소(Task 의 폴더 검사 `validate_workspace_path` · 엔진의 worktree 가 그것을 요구한다)."""
    copy_repo(path, files={"a.txt": "hi"}, message="init", author=("t", "t@t"), config=(("user.email", "t@t"), ("user.name", "t")))
    return path.resolve()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """엔진 세계(`nabla engine setup` 을 마친 데이터 뿌리 + 가짜 엔진, 그 비용 문은 Nabla 의 판정) + 작업 폴더 뿌리 `work`(안의 `repo` 는 git) + 연결 하나.
    Nabla 실행기의 시작은 가로채 예약을 돌려준다(그 run 이 곧 끝난 것처럼)."""
    monkeypatch.setenv("NABLA_MOCK", "1")
    root, fake = engine_world(tmp_path, monkeypatch, admit=nabla_door())
    work = root.parent / "work"
    repo = _git(work / "repo")
    tasks.put_connection(CONN, {"kind": "local", "service": "claude",
                                "allow": {"agents": ["claude", "codex", "agy", "claude-team", "reviewer"], "max_permission": "edits",
                                          "workspace_roots": [str(work)]}})
    started: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        started.append({"struct": struct, "query": query, "mode": mode, **kwargs})
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    return SimpleNamespace(root=root, fake=fake, repo=repo, started=started)


@pytest.fixture
def client(world):
    return TestClient(create_app(), **LOCAL)


def session(client) -> dict:
    """브라우저 세션 자격 - 진짜 로그인으로 만든 쿠키만 싣는다(연결이 맡긴 일의 시작 승인은 세션만이다 - D551)."""
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def delegate(client, rid: str = "r-1", *, agent: str = "claude", permission: str = "edits", workspace: str | None = "work/repo", **extra):
    body = {"connection": CONN, "request_id": rid, "agent_id": agent, "task": BRIEF, "permission": permission, **extra}
    if workspace:
        body["workspace"] = workspace
    made = client.post("/api/tasks", headers=TOKEN, json=body)
    assert made.status_code == 200, made.text
    return made.json()


def approve(client, task_id: str):
    return client.post(f"/api/tasks/{task_id}/approve", headers=session(client), json={})


def creates(fake) -> list[dict]:
    return [body for method, path, body in fake.calls if method == "POST" and path == engine_threads.THREADS_PATH]


def sends(fake, thread_id: str) -> list[dict]:
    return [body for method, path, body in fake.calls if method == "POST" and path == f"{engine_threads.THREADS_PATH}/{thread_id}/messages"]


def started_engine(client, world, rid: str = "r-1", **kw) -> tuple[dict, str]:
    """요청 → 승인으로 엔진 스레드에서 도는 Task 하나 - (Task, 스레드 id)."""
    task = delegate(client, rid, **kw)
    done = approve(client, task["id"])
    assert done.status_code == 200, done.text
    out = done.json()
    return out, out["runs"][-1]["engine"]["thread_id"]


def read(client, task_id: str) -> dict:
    got = client.get(f"/api/tasks/{task_id}", headers=TOKEN)
    assert got.status_code == 200, got.text
    return got.json()


# ── 비용 문이 Nabla 의 걸음을 알아본다 ───────────────────────────────────────────
def test_the_cost_door_knows_a_follow_up_and_a_retry_as_nablas_own_steps(tmp_path, monkeypatch):
    """메시지를 싣는 Nabla 의 걸음(만들기 · 메시지 · 후속 · 재시도)은 모두 Nabla 가 보낸 걸음이다(`engine_threads.step_of`). 후속 Task 의 첫 메시지는 그 Task 가 아직
    시작 중(`requested`)일 때 문에 온다 - 그 걸음을 몰라보면 엔진의 이어가기로 읽혀 승인을 기다리는 Task 로 거절된다(시작 중의 허락은 그 Task 자신의 걸음뿐이다)."""
    from backend import spend_chat_engine

    root, _ = engine_world(tmp_path, monkeypatch)
    task_connection(root)
    first = delegated_task(root, status="completed")
    follow = delegated_task(root, request_id="r-follow", status="requested", runner=engine_runner("claude"))
    tasks._patch(follow["id"], lambda cur: cur.update(engine_start=task_threads.begin_start()))    # 시작 승인 길이 엔진을 부르는 중이다
    record = write_record(caller_key=first["id"], run_ids=True)
    record, step = engine_threads._new_step(record["thread_id"], caller_key=follow["id"], kind="follow_up", sender="nabla",
                                            request_key="start:" + follow["id"], message=True, text="Also add a test")
    _, retry = engine_threads._new_step(record["thread_id"], caller_key=follow["id"], kind="retry", sender="nabla",
                                        request_key="retry:" + follow["id"], message=True, text="Again")
    record = engine_threads.read_record(record["thread_id"])
    assert engine_threads.step_of(record, step["message_id"])["step"] == step["step"]
    assert engine_threads.step_of(record, retry["message_id"])["step"] == retry["step"]
    assert engine_threads.grant(record, step) is None                                    # 시작 중인 후속 Task 자신의 걸음
    assert engine_threads.grant(record)["code"] == engine_threads.CALLER_CLOSED           # 걸음 없이(이어가기)는 승인을 기다리는 Task 로 닫힌다
    request = {"phase": "turn.start", "threadId": record["thread_id"], "runId": "run:x", "attemptId": "run-attempt:x:attempt:1",
               "instanceId": "claudeAgent", "driver": "claudeAgent", "agentId": None, "model": "claude-sonnet-5-5", "homePath": None, "envNames": [],
               "transport": "cli", "runtimeMode": "auto-accept-edits", "threadCreatedBy": "system", "threadCreationSource": "server",
               "messageCreatedBy": "system", "messageCreationSource": "server", "messageId": step["message_id"], "subagent": False,
               "parentThreadId": None}
    assert spend_chat_engine.admit({"id": chat_engine.CONNECTION_ID, "kind": "local"}, request)["decision"] == "allow"


# ── 요청 때의 실행 자리 ─────────────────────────────────────────────────────────
def test_the_runner_is_fixed_when_the_task_is_requested_and_the_card_shows_it(client, world):
    task = delegate(client)
    runner = task["runner"]
    assert runner["kind"] == "engine" and runner["reason"] is None
    assert runner["target"] == {"kind": "basic", "agent_id": None, "roster_agent": "claude", "driver": "claudeAgent", "name": runner["target"]["name"]}
    assert runner["instance_id"] == "claudeAgent" and runner["runtime_mode"] == "auto-accept-edits" and runner["workspace_strategy"] == "worktree"
    assert "homePath" not in json.dumps(task)                                             # 계정 폴더는 Task 에 적지 않는다(D649 5)
    assert task["status"] == "requested" and task["runs"] == []                          # 사람의 시작 승인을 기다린다 - 엔진에 만들기는 없다
    assert creates(world.fake) == [] and [path for _, path, _ in world.fake.calls] == [engine_threads.TARGETS_PATH]
    view = read(client, task["id"])["start_view"]
    assert view["runner"] == {"kind": "engine", "reason": None} and view["changed"] is False
    assert view["nodes"][0]["model"] == runner["model"] and view["nodes"][0]["effort"] == runner["effort"]
    other = delegate(client, "r-2", agent="agy")
    assert other["runner"] == {"kind": "nabla", "reason": engine_threads.NO_INSTANCE_ON}       # Antigravity 를 Chat 에 켜지 않았다(D672)
    assert read(client, other["id"])["start_view"]["runner"] == other["runner"]


def test_the_runner_is_part_of_the_approved_conditions(client, world):
    """승인은 사람이 본 조건에 붙는다(D551) - 실행 자리가 요청 뒤에 바뀌면 시작하지 않고 그 요청을 닫는다."""
    task = delegate(client)
    sealed = task["start_conditions"]
    tasks._patch(task["id"], lambda cur: cur["runner"].update(kind="nabla", reason=None))
    assert task_conditions.changed(tasks.read_task(task["id"])) and read(client, task["id"])["start_view"]["changed"] is True
    refused = approve(client, task["id"])
    assert refused.status_code == 409 and refused.json()["detail"] == tasks.START_CONDITIONS_CHANGED
    assert tasks.read_task(task["id"])["status"] == "withdrawn" and creates(world.fake) == [] and world.started == []
    assert sealed == tasks.read_task(task["id"])["start_conditions"]


def test_a_task_without_the_engine_set_up_runs_in_nabla_and_asks_the_engine_nothing(client, world):
    chat_engine.embed_secret_file().unlink()
    task = delegate(client)
    assert task["runner"] == {"kind": "nabla", "reason": task_threads.NOT_SET_UP}
    assert world.fake.calls == []


def test_an_engine_that_cannot_be_reached_at_request_time_places_the_task_in_nabla(client, world):
    world.fake.down = True
    task = delegate(client)
    assert task["runner"] == {"kind": "nabla", "reason": engine_threads.ENGINE_DOWN}


def test_in_the_desktop_app_the_runner_asks_the_supervisors_engine_whatever_the_origin_setting_says(client, world, monkeypatch):
    """데스크톱 앱(관리 모드, D659)의 엔진 자리는 감독의 엔진 하나다 - 데이터 뿌리의 `.env` 에 남은 틀린 `NABLA_ENGINE_*_ORIGIN` 은 그 Task 를 Nabla 로 보내지 않고,
    엔진에 묻는 것도 감독이 준 instance 가 건강에서 답한 뒤에만 비밀을 싣는다(계약 6a)."""
    managed_engine(monkeypatch, world.fake)
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, "http://192.168.0.5:43773")
    task = delegate(client)
    assert task["runner"]["kind"] == "engine" and task["runner"]["instance_id"] == "claudeAgent"
    assert [path for _, path, _ in world.fake.calls] == [chat_engine.HEALTH_PATH, engine_threads.TARGETS_PATH]
    assert set(world.fake.origins) == {MANAGED_ORIGIN}


def test_in_the_desktop_app_a_task_requested_while_the_engine_is_not_running_runs_in_nabla_and_asks_nothing(client, world, monkeypatch):
    managed_engine(monkeypatch, world.fake, state="starting")
    task = delegate(client)
    assert task["runner"] == {"kind": "nabla", "reason": engine_threads.ENGINE_DOWN}
    assert world.fake.calls == []


def test_an_account_the_engine_does_not_run_places_the_task_in_nabla_without_the_folder(client, world):
    """기본 에이전트는 드라이버와 계정 폴더로 엔진의 instance 를 찾는다 - 그 계정의 instance 가 없으면 다른 계정으로 조용히 돌지 않고 Nabla 다. 까닭에 폴더 경로가 없다."""
    home = account("claude-team", world.root)
    task = delegate(client, agent="claude-team")
    assert task["runner"] == {"kind": "nabla", "reason": engine_threads.NO_MATCHING_INSTANCE}
    assert str(home) not in json.dumps(task) and home.as_posix() not in json.dumps(task)
    world.fake.instances.append({"instanceId": "claudeWork", "driver": "claudeAgent", "homePath": str(home), "enabled": True,
                                 "models": ["claude-sonnet-5-5"]})
    again = delegate(client, "r-2", agent="claude-team")
    assert again["runner"]["kind"] == "engine" and again["runner"]["instance_id"] == "claudeWork"


def test_a_specialized_agent_runs_in_chat_only_within_its_ceiling_and_its_own_model(client, world):
    custom("reviewer")
    chat_engine.write_setting("reviewer", enabled=True, ceiling="plan")
    world.fake.agent("reviewer", ceiling="approval-required", model="claude-sonnet-5-5")
    above = delegate(client, agent="reviewer", permission="edits")
    assert above["runner"]["kind"] == "nabla" and "may not run with this task's permission" in above["runner"]["reason"]
    planned = delegate(client, "r-2", agent="reviewer", permission="plan")
    assert planned["runner"]["kind"] == "engine" and planned["runner"]["instance_id"] == "nabla-reviewer"
    assert planned["runner"]["runtime_mode"] == "approval-required" and planned["runner"]["interaction_mode"] == "plan"
    assert planned["runner"]["workspace_strategy"] == "root"                              # 읽기 전용은 사람의 폴더에서 바로
    out = approve(client, planned["id"])
    assert out.status_code == 200, out.text
    sent = creates(world.fake)[-1]
    assert sent["target"] == {"agentId": "reviewer"} and sent["interactionMode"] == "plan" and sent["model"] == "claude-sonnet-5-5"


def test_a_basic_agent_with_connected_apps_runs_in_nabla_and_the_card_says_why(client, world):
    """로스터의 기본 에이전트는 엔진의 기본 instance 로 돈다 - 오버레이가 없어 Nabla 에 이어진 앱이 Chat 에 닿지 않는다(D661 4). 그 Task 는 Nabla 실행기에 서고
    카드가 그 까닭을 말한다(조용히 옮기지 않는다). 엔진에는 묻지 않는다. 앱을 끄면 다시 Chat 이다."""
    saved = app_connections.add({"app": "filesystem", "agents": ["claude"]})["agents"][0]
    name = engine_threads.target_for("claude")[0].name
    task = delegate(client)
    assert task["runner"] == {"kind": "nabla", "reason": f"In Chat, {name} runs without the apps connected to it in Nabla."}
    assert world.fake.calls == []
    assert read(client, task["id"])["start_view"]["runner"] == task["runner"]
    app_connections.patch("claude", "filesystem", {"enabled": False, "base_revision": saved["revision"]})
    assert delegate(client, "r-2")["runner"]["kind"] == "engine"


def test_apps_that_would_not_load_in_the_tasks_run_do_not_move_it_and_a_specialized_agent_keeps_chat(client, world):
    """앱의 판정은 그 Task 의 접근 단으로 한다 - 읽기(plan) Task 에는 읽기 방식이 없는 앱(Playwright)이 Nabla 의 run 에서도 실리지 않으니 Chat 그대로다. 특화
    에이전트의 앱은 엔진에서도 앱 중계가 싣는다(D661 2)."""
    app_connections.add({"app": "playwright", "agents": ["claude"]})
    assert delegate(client, permission="plan")["runner"]["kind"] == "engine"
    assert delegate(client, "r-2", permission="edits")["runner"]["kind"] == "nabla"
    custom("reviewer")
    chat_engine.write_setting("reviewer", enabled=True, ceiling="plan")
    world.fake.agent("reviewer", ceiling="approval-required", model="claude-sonnet-5-5")
    app_connections.add({"app": "filesystem", "agents": ["reviewer"]})
    placed = delegate(client, "r-3", agent="reviewer", permission="plan")
    assert placed["runner"]["kind"] == "engine" and placed["runner"]["instance_id"] == "nabla-reviewer"


@pytest.mark.parametrize("ceiling", ["plan", "research"])
def test_a_read_only_agents_task_thread_reads_an_overlay_without_edit_or_shell_tools(client, world, ceiling):
    """상한이 읽기 전용(plan · research)인 Claude 특화 에이전트의 Task 는 엔진 스레드에서 사람의 승인을 묻는 approval-required 로 돈다. 엔진이 그 스레드에서 읽는
    오버레이(계약 4.2)가 편집 · 셸 도구를 막으므로(D657 14 - `chat_engine.READ_ONLY_TOOLS`) 사람의 허락이나 커밋된 `.claude/settings.json` 의 허락 규칙으로도 그 도구가
    돌지 않는다. 사람이 Chat 에서 연 스레드와 같은 오버레이다 - Nabla 가 만든 Task 의 스레드라고 넓어지지 않는다."""
    custom("reviewer")
    chat_engine.write_setting("reviewer", enabled=True, ceiling=ceiling)
    world.fake.agent("reviewer", ceiling="approval-required", model="claude-sonnet-5-5")
    _, thread_id = started_engine(client, world, agent="reviewer", permission="plan")
    sent = creates(world.fake)[-1]
    assert sent["target"] == {"agentId": "reviewer"} and sent["runtimeMode"] == "approval-required"
    got = chat_engine.overlay({"agentId": "reviewer", "threadId": thread_id, "instanceId": chat_engine.instance_id("reviewer"),
                               "model": sent["model"], "runtimeMode": sent["runtimeMode"]})
    assert got["refusal"] is None and got["runtimeModeCeiling"] == "approval-required"
    assert got["disallowedTools"] == ["Edit", "MultiEdit", "Write", "NotebookEdit", "Bash", "PowerShell"]


# ── 승인 → 스레드 ───────────────────────────────────────────────────────────────
def test_approval_starts_one_engine_thread_that_passes_the_cost_door(client, world):
    task, thread_id = started_engine(client, world)
    assert task["status"] == "running" and task["approval"]["state"] == "approved" and task["approval"]["by"] == "human"
    entry = task["runs"][0]
    assert entry["kind"] == "initial" and "run_id" not in entry
    assert entry["engine"] == {"thread_id": thread_id, "message_id": entry["engine"]["message_id"], "run_id": f"run:thread:{thread_id}:ordinal:1"}
    [sent] = creates(world.fake)
    assert sent["sender"] == "nabla" and sent["target"] == {"driver": "claudeAgent", "homePath": None}
    assert sent["workspace"] == {"path": world.repo.as_posix()} and sent["workspaceStrategy"] == "worktree"
    assert sent["runtimeMode"] == "auto-accept-edits" and sent["interactionMode"] == "default" and sent["title"] == BRIEF
    text = sent["message"]["text"]
    assert text.splitlines()[0] == f"Nabla task from {CONN}" and BRIEF in text
    thread = world.fake.threads[thread_id]
    assert (thread["createdBy"], thread["creationSource"]) == ("system", "server")       # Nabla 의 도장(설계 §4.3)
    assert thread["runs"][0]["status"] == "running"                                      # Nabla 의 비용 문이 그 Task 의 허락으로 들였다
    door = world.fake.last_admission()
    assert door["messageId"] == entry["engine"]["message_id"] and door["threadId"] == thread_id
    assert world.started == []                                                            # Nabla 의 실행기는 돌지 않았다
    record = engine_threads.read_record(thread_id)
    assert record["caller"]["kind"] == "task" and record["caller"]["key"] == task["id"]


def test_a_tasks_brief_stays_out_of_nablas_thread_record_and_list(client, world):
    """Task 의 대화 이름(지시 첫 줄)은 엔진에만 간다 - Nabla 의 스레드 기록 · 그 목록은 중립 이름이다. Inbox 의 요청 줄은 읽을 때 Task 자신(정본)에서 이름을 싣는다."""
    import uuid

    marker = "synthetic-secret-" + uuid.uuid4().hex
    made = client.post("/api/tasks", headers=TOKEN, json={"connection": CONN, "request_id": "r-marker", "agent_id": "claude",
                                                           "task": f"Rotate {marker} in the config", "permission": "edits", "workspace": "work/repo"})
    assert made.status_code == 200, made.text
    out = approve(client, made.json()["id"])
    assert out.status_code == 200, out.text
    thread_id = out.json()["runs"][-1]["engine"]["thread_id"]
    [create] = creates(world.fake)
    assert marker in create["title"]
    assert marker not in engine_threads.record_path(thread_id).read_text(encoding="utf-8")
    listed = client.get("/api/engine/threads?caller=task", headers=TOKEN)
    assert listed.status_code == 200 and thread_id in listed.text and marker not in listed.text
    world.fake.ask(thread_id)
    client.app.state.engine_watch.poll_once()
    [row] = client.get("/api/engine/requests", headers=TOKEN).json()["requests"]
    assert row["caller"]["label"] == f"Rotate {marker} in the config"


def test_a_lost_answer_is_sent_again_with_the_same_command_and_makes_one_run(client, world, monkeypatch):
    """만들기의 답을 잃으면(시간 초과) 시작 거절로 남고, 다시 승인하면 같은 걸음(같은 `commandId`)을 다시 보낸다 - 엔진의 영수증이 같은 답을 돌려준다."""
    real = engine_threads._call
    lost = {"once": True}

    def call(method, path, **kw):
        answer = real(method, path, **kw)
        if method == "POST" and path == engine_threads.THREADS_PATH and lost.pop("once", False):
            raise EngineError(504, "engine_timeout", "The chat engine did not answer in time.", "Try again in a moment.")
        return answer

    monkeypatch.setattr(engine_threads, "_call", call)
    task = delegate(client)
    first = approve(client, task["id"])
    assert first.status_code == 504 and "did not answer in time" in first.json()["detail"]
    pending = tasks.read_task(task["id"])
    assert pending["status"] == "requested" and pending["start_error"]["status"] == 504
    second = approve(client, task["id"])
    assert second.status_code == 200, second.text
    sent = creates(world.fake)
    assert len(sent) == 2 and sent[0]["commandId"] == sent[1]["commandId"] and sent[0]["threadId"] == sent[1]["threadId"]
    assert len(world.fake.threads) == 1 and len(world.fake.threads[sent[0]["threadId"]]["runs"]) == 1
    assert "start_error" not in second.json()


def test_an_engine_that_went_down_after_the_request_refuses_the_start_and_nabla_does_not_run_it(client, world):
    task = delegate(client)
    assert task["runner"]["kind"] == "engine"
    world.fake.down = True
    refused = approve(client, task["id"])
    assert refused.status_code == 503 and refused.json()["detail"].startswith(engine_threads.ENGINE_DOWN)
    after = tasks.read_task(task["id"])
    assert after["status"] == "requested" and after["start_error"]["status"] == 503 and after["runs"] == []
    assert world.started == []                                                            # 조용히 Nabla 로 넘기지 않는다
    world.fake.down = False
    assert approve(client, task["id"]).status_code == 200 and len(world.fake.threads) == 1


# ── 결과를 모르는 시작 - 엔진은 받았는데 Nabla 가 답을 잃었다 ─────────────────────────
def lose_create_answer(fake, *, late: bool = False) -> tuple[list, callable]:
    """엔진은 만들기를 받아 스레드를 세우지만 Nabla 쪽은 그 답을 시간 초과로 잃는다(504). `late` 면 진짜 엔진처럼 첫 차례의 문이 만들기의 답 뒤(준비 뒤)에 온다 -
    (미뤄 둔 (스레드, run) 목록, 되돌리기)를 돌려준다. 미뤄 둔 문은 시험이 `FakeEngine._begin(fake, thread, run)` 으로 연다."""
    inner = fake.transport.handler
    deferred: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        response = inner(request)
        if request.method == "POST" and request.url.path == engine_threads.THREADS_PATH:
            raise httpx.ReadTimeout("The answer was lost", request=request)
        return response

    fake.transport.handler = handler
    if late:
        fake._begin = lambda thread, run: deferred.append((thread, run))

    def restore() -> None:
        fake.transport.handler = inner
        fake.__dict__.pop("_begin", None)

    return deferred, restore


def interrupts(fake, thread_id: str) -> list[dict]:
    return [body for method, path, body in fake.calls if method == "POST" and path == f"{engine_threads.THREADS_PATH}/{thread_id}/interrupt"]


def test_a_turn_the_engine_starts_after_nabla_lost_the_answer_is_refused(client, world):
    """시작이 결과를 모른 채 끝났으면(시간 초과) Task 는 승인을 기다리는 채로 남는다 - 그 뒤에 오는 첫 차례의 문은 그 Task 의 걸음이라도 시작 중이 아니므로 거절이다.
    진짜 엔진은 만들기의 답을 낸 뒤(준비 뒤)에 차례를 시작한다 - 사람이 시작되지 않았다고 본 일이 그 사이에 돌면 안 된다."""
    from _engine_fake import FakeEngine

    task = delegate(client)
    deferred, _ = lose_create_answer(world.fake, late=True)
    refused = approve(client, task["id"])
    assert refused.status_code == 504
    after = tasks.read_task(task["id"])
    assert after["status"] == "requested" and after["start_error"]["status"] == 504 and after["start_error"]["uncertain"] is True
    assert "engine_start" not in after and after["runs"] == []
    [(thread, run)] = deferred
    FakeEngine._begin(world.fake, thread, run)                                            # 엔진의 준비가 끝나 첫 차례가 문에 온다
    assert run["status"] == "failed" and run["refusal"]["code"] == engine_threads.CALLER_CLOSED
    assert run["refusal"]["message"] == "This task is waiting for approval in Nabla."


def test_a_start_marker_a_killed_backend_left_lets_no_late_turn_through_after_restart(client, world, monkeypatch):
    """백엔드가 엔진을 부르는 중에 죽었다 - 시작 중 표지가 Task 에 남고(걷는 길이 돌지 못했다) 엔진은 따로 돈다. 다시 뜬 백엔드(다른 세대)의 문에 늦게 온 첫 차례는
    그 표지로 지나지 않고, 기동이 그 표지를 결과를 모르는 시작 거절로 고친다."""
    import uuid

    from _engine_fake import FakeEngine

    task = delegate(client)
    deferred, restore = lose_create_answer(world.fake, late=True)
    inner, left = world.fake.transport.handler, {}

    def dying(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == engine_threads.THREADS_PATH:
            left.update(tasks.read_task(task["id"])["engine_start"])                     # 엔진을 부르는 그 순간 디스크에 있는 표지
        return inner(request)

    world.fake.transport.handler = dying
    assert approve(client, task["id"]).status_code == 504
    restore()
    # 그 순간 프로세스가 죽었다 - 표지는 디스크에 남고 시작 거절은 적히지 않았다. 다시 뜬 백엔드는 다른 세대다
    tasks._patch(task["id"], lambda cur: (cur.pop("start_error", None), cur.update(engine_start=dict(left))))
    monkeypatch.setattr(task_threads, "GENERATION", uuid.uuid4().hex)
    [(thread, run)] = deferred
    FakeEngine._begin(world.fake, thread, run)
    assert run["status"] == "failed" and run["refusal"]["code"] == engine_threads.CALLER_CLOSED
    assert tasks.read_task(task["id"])["runs"] == []
    with TestClient(create_app(), **LOCAL):                                               # 기동(수명)이 남은 표지를 고친다
        pass
    after = tasks.read_task(task["id"])
    assert "engine_start" not in after and after["status"] == "requested"
    assert after["start_error"]["uncertain"] is True and after["start_error"]["detail"] == tasks.RESTARTED_WHILE_STARTING


def test_a_re_approval_after_a_lost_answer_resumes_the_same_start(client, world):
    """다시 승인은 같은 걸음을 다시 보낸다(엔진의 영수증 - 새 스레드 · 새 run 이 없다). 엔진의 첫 차례가 그 뒤에 문에 오면 도는 Task 의 걸음으로 지난다."""
    from _engine_fake import FakeEngine

    task = delegate(client)
    deferred, restore = lose_create_answer(world.fake, late=True)
    assert approve(client, task["id"]).status_code == 504
    restore()
    again = approve(client, task["id"])
    assert again.status_code == 200 and again.json()["status"] == "running" and "engine_start" not in again.json()
    [(thread, run)] = deferred
    FakeEngine._begin(world.fake, thread, run)
    assert run["status"] == "running" and len(world.fake.threads) == 1 and len(thread["runs"]) == 1


def test_a_re_approval_after_the_late_turn_was_refused_follows_that_run_and_offers_a_retry(client, world):
    """늦게 온 첫 차례가 거절된 뒤의 다시 승인은 같은 걸음의 거절된 run 을 따른다 - Task 는 실패로 끝나고 재시도(D627)가 같은 스레드에 지시를 다시 보낸다."""
    from _engine_fake import FakeEngine

    task = delegate(client)
    deferred, restore = lose_create_answer(world.fake, late=True)
    assert approve(client, task["id"]).status_code == 504
    [(thread, run)] = deferred
    FakeEngine._begin(world.fake, thread, run)
    assert run["status"] == "failed"
    restore()
    assert approve(client, task["id"]).status_code == 200
    assert read(client, task["id"])["status"] == "failed"
    board = client.get(f"/api/task-board/{task['id']}", headers=TOKEN).json()
    assert board["retry"]["available"] is True and board["retry"]["thread_id"] == thread["threadId"]
    retried = client.post(f"/api/task-board/{task['id']}/retry", headers=session(client), json={})
    assert retried.status_code == 200, retried.text
    assert thread["runs"][-1]["status"] == "running" and len(world.fake.threads) == 1


@pytest.mark.parametrize("close", ["reject", "connection_stop", "expiry", "hand_off"])
def test_a_task_closed_before_it_started_stops_the_turn_its_lost_start_left_running(client, world, close, request):
    """만들기의 답을 잃는 동안 첫 차례가 이미 문을 지났다(엔진의 차례가 돈다). 그 Task 가 시작하지 않은 채 닫히면(거절 · 연결의 멈춤 · 만료 · 인계) Nabla 는 그 스레드를
    멈추고(`interrupt {stop: true}`) 기록을 닫는다 - 거절된 Task 의 일이 엔진에서 계속 돌거나 그 요청이 Inbox 에 남지 않는다."""
    task = delegate(client)
    _, restore = lose_create_answer(world.fake)
    assert approve(client, task["id"]).status_code == 504
    restore()
    [thread_id] = list(world.fake.threads)
    assert world.fake.threads[thread_id]["runs"][0]["status"] == "running"               # 시작 중에 문을 지났다
    world.fake.ask(thread_id)
    watch = client.app.state.engine_watch
    watch.poll_once()
    assert [row["threadId"] for row in client.get("/api/engine/requests", headers=TOKEN).json()["requests"]] == [thread_id]
    engine_threads.subscribe(watch.nudge)                                                  # 수명이 띄운 감시자처럼 새 걸음 · 닫힘을 듣는다
    request.addfinalizer(lambda: engine_threads.unsubscribe(watch.nudge))
    if close == "reject":
        assert client.post(f"/api/tasks/{task['id']}/reject", headers=TOKEN, json={}).status_code == 200
    elif close == "connection_stop":
        assert client.post(f"/api/tasks/{task['id']}/stop", headers=TOKEN).json()["action"] == "withdrawn"
    elif close == "expiry":
        tasks._patch(task["id"], lambda cur: cur.update(expires_at="2020-01-01T00:00:00Z"))
        assert read(client, task["id"])["status"] == "withdrawn"
    else:
        moved = client.post(f"/api/task-board/{task['id']}/assignee", headers=TOKEN, json={"assignee": {"kind": "agent", "id": "codex"}})
        assert moved.status_code == 200, moved.text
    assert tasks.read_task(task["id"])["status"] in ("rejected", "withdrawn")
    [sent] = interrupts(world.fake, thread_id)
    assert sent["stop"] is True and sent["reason"] == task_threads.ABANDON_REASON
    assert world.fake.threads[thread_id]["runs"][0]["status"] == "interrupted"
    assert engine_threads.read_record(thread_id)["closed_at"]
    watch.poll_once()
    assert client.get("/api/engine/requests", headers=TOKEN).json()["requests"] == []


def test_a_task_that_never_tried_to_start_closes_without_asking_the_engine(client, world):
    task = delegate(client)
    before = len(world.fake.calls)
    assert client.post(f"/api/tasks/{task['id']}/reject", headers=TOKEN, json={}).status_code == 200
    assert world.fake.calls[before:] == []


def test_a_follow_up_closed_after_a_lost_start_stops_only_its_own_turn(client, world):
    """후속의 시작(같은 스레드의 다음 메시지)이 결과를 모른 채 끝났고 그 차례가 이미 돈다. 후속이 거절되면 그 메시지의 run 만 멈춘다 - 가족의 스레드(앞 Task 의 일,
    사람이 Chat 에서 이어 쓴 말)는 멈추지도 닫지도 않는다."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "Fixed.")
    read(client, task["id"])
    child = client.post(f"/api/tasks/{task['id']}/follow-up", headers=TOKEN,
                        json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"}).json()
    real = engine_threads._call

    def lose_send(method, path, **kw):
        answer = real(method, path, **kw)
        if method == "POST" and path == f"{engine_threads.THREADS_PATH}/{thread_id}/messages":
            raise EngineError(504, "engine_timeout", "The chat engine did not answer in time.", "Try again in a moment.")
        return answer

    engine_threads._call = lose_send
    try:
        assert approve(client, child["id"]).status_code == 504
    finally:
        engine_threads._call = real
    run = world.fake.threads[thread_id]["runs"][-1]
    assert run["status"] == "running" and tasks.read_task(child["id"])["start_error"]["uncertain"] is True
    assert client.post(f"/api/tasks/{child['id']}/reject", headers=TOKEN, json={}).status_code == 200
    [sent] = interrupts(world.fake, thread_id)
    assert "stop" not in sent and sent["runId"] == run["runId"]
    assert run["status"] == "interrupted" and world.fake.threads[thread_id]["runs"][0]["status"] == "completed"
    assert engine_threads.read_record(thread_id)["closed_at"] is None                    # 가족의 스레드 기록은 닫지 않는다


@needs("backend.task_delegation")
def test_the_connection_hears_that_a_lost_start_may_already_be_running(client, world):
    """결과를 모르는 시작 뒤 연결이 읽는 MCP 의 알림은 새 request_id 로 다시 청하라고 하지 않는다 - 그 일이 엔진에서 이미 돌 수 있어 두 번 돌게 된다.
    엔진에 닿지 못한 시작(엔진이 꺼졌다)은 아무것도 돌지 않으므로 지금의 알림 그대로다."""
    from backend import task_delegation

    def forward(request: httpx.Request) -> httpx.Response:
        got = client.request(request.method, request.url.path, params=request.url.params, content=request.content,
                             headers={"content-type": request.headers.get("content-type", "application/json"), **TOKEN})
        return httpx.Response(got.status_code, content=got.content, headers={"content-type": got.headers.get("content-type", "application/json")})

    bridge = task_delegation.TaskDelegation(connection=CONN, transport=httpx.MockTransport(forward))
    lost = delegate(client)
    _, restore = lose_create_answer(world.fake)
    assert approve(client, lost["id"]).status_code == 504
    restore()
    note = bridge.get_task(task_id=lost["id"])["note"]
    assert note == task_delegation.UNCERTAIN_START_NOTE and "Do not ask for a new task with a new request_id" in note
    down = delegate(client, "r-2")
    world.fake.down = True
    assert approve(client, down["id"]).status_code == 503
    world.fake.down = False
    assert tasks.read_task(down["id"])["start_error"].get("uncertain") is not True
    assert "may already be running" not in bridge.get_task(task_id=down["id"])["note"]


def test_an_agent_the_engine_cannot_run_starts_a_one_node_run_in_nabla(client, world):
    task = delegate(client, agent="agy", permission="plan")
    out = approve(client, task["id"])
    assert out.status_code == 200, out.text
    [run] = world.started
    node = run["struct"]["graph"]["nodes"][0]
    assert node["agent_ref"] == "agy" and run["mode"] == "chat" and run["source"] == "chat" and run["permission"] == "plan"
    assert run["origin"] == {"task_id": task["id"], "connection": CONN, "service": "claude"}
    assert out.json()["runs"][0]["run_id"] == run["run_id"] and "engine" not in out.json()["runs"][0]
    assert creates(world.fake) == []


# ── 엔진의 상태 → Task ─────────────────────────────────────────────────────────
def test_a_finished_run_is_the_tasks_result_and_the_mcp_task_shape_is_unchanged(client, world):
    """결과는 끝난 run 의 `finalText` 다. 연결이 받는 MCP 의 Task 꼴(`get_task` · `list_tasks`)은 Nabla 의 실행기로 돈 Task 와 칸이 같고 엔진의 id 가 나가지 않는다."""
    task_delegation = pytest.importorskip("backend.task_delegation")
    task, thread_id = started_engine(client, world)
    assert read(client, task["id"])["status"] == "running"
    world.fake.finish(thread_id, "The redirect now keeps the next page.")
    done = read(client, task["id"])
    assert done["status"] == "completed" and done["result"]["summary"] == "The redirect now keeps the next page."
    assert done["result"]["run_status"] == "completed" and done["runs"][0]["engine"]["status"] == "completed"
    assert engine_threads.read_record(thread_id)["closed_at"]                            # 끝난 Task 의 스레드는 감시자가 더 읽지 않는다
    # 견줄 판 - Nabla 의 실행기로 끝난 Task(같은 연결 · 같은 상태)
    nabla = delegate(client, "r-nabla", agent="agy", permission="plan")
    run_id = approve(client, nabla["id"]).json()["runs"][0]["run_id"]
    folder = world.root / "runs" / "2026-11-18" / f"run_{run_id}"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"run_id": run_id, "status": "completed", "final_output": "Done in Nabla."}), encoding="utf-8")

    def forward(request: httpx.Request) -> httpx.Response:
        got = client.request(request.method, request.url.path, params=request.url.params, content=request.content,
                             headers={"content-type": request.headers.get("content-type", "application/json"), **TOKEN})
        return httpx.Response(got.status_code, content=got.content, headers={"content-type": got.headers.get("content-type", "application/json")})

    bridge = task_delegation.TaskDelegation(connection=CONN, transport=httpx.MockTransport(forward))
    engine_view = bridge.get_task(task_id=task["id"])
    nabla_view = bridge.get_task(task_id=nabla["id"])
    assert engine_view["status"] == nabla_view["status"] == "completed"
    assert set(engine_view) == set(nabla_view) and set(engine_view["result"]) == set(nabla_view["result"])
    assert set(engine_view["runs"][0]) == set(nabla_view["runs"][0]) == {"run_id", "kind", "resumed"}
    assert set(engine_view["board"]) == set(nabla_view["board"])
    assert engine_view["result"]["summary"] == "The redirect now keeps the next page." and engine_view["runs"][0]["run_id"] is None
    assert engine_view["board"]["run_id"] is None
    listed = bridge.list_tasks()
    assert thread_id not in json.dumps(engine_view) and thread_id not in json.dumps(listed)
    assert "runner" not in json.dumps(engine_view) and "engine" not in engine_view


def test_a_request_waiting_for_a_person_is_needs_you_and_an_inbox_row(client, world):
    task, thread_id = started_engine(client, world)
    asked = world.fake.ask(thread_id, kind="command", detail="npm test")
    waiting = read(client, task["id"])
    assert waiting["status"] == "waiting" and waiting["board"]["blocked"] == {"reason": "permission", "needs": "person"}
    detail = client.get(f"/api/task-board/{task['id']}", headers=TOKEN).json()
    assert detail["status"] == "waiting" and detail["waiting_on"] == "permission"
    assert detail["waiting"]["where"] == "engine" and "Inbox" in detail["waiting"]["summary"]
    assert detail["links"]["thread_id"] == thread_id and detail["links"]["run_id"] is None
    client.app.state.engine_watch.poll_once()
    rows = client.get("/api/engine/requests", headers=TOKEN).json()["requests"]
    assert [row["requestId"] for row in rows] == [asked] and rows[0]["caller"]["key"] == task["id"] and rows[0]["acceptNeedsSession"] is True
    answered = client.post(f"/api/engine/threads/{thread_id}/requests/{asked}", headers=session(client), json={"decision": "accept"})
    assert answered.status_code == 200
    assert read(client, task["id"])["status"] == "running"


def test_awaited_background_work_is_still_running_not_needs_you(client, world):
    """엔진의 `waiting` 낱말은 남긴 일(배경 작업)을 기다리는 것도 뜻한다(계약 6a) - 사람의 답을 기다리는 요청이 없으면 Needs you 가 아니다."""
    task, thread_id = started_engine(client, world)
    world.fake.threads[thread_id]["runs"][0]["status"] = "waiting"
    assert read(client, task["id"])["status"] == "running"


def test_stop_interrupts_the_thread_and_the_task_ends_stopped(client, world):
    task, thread_id = started_engine(client, world)
    stopped = client.post(f"/api/tasks/{task['id']}/stop", headers=TOKEN)
    assert stopped.status_code == 200 and stopped.json()["action"] == "stop_requested"
    [sent] = [body for _, path, body in world.fake.calls if path.endswith("/interrupt")]
    assert sent["stop"] is True and sent["reason"] == task_threads.STOP_REASON
    after = read(client, task["id"])
    assert after["status"] == "stopped" and after["result"]["run_status"] == "stopped"
    assert after["runs"][-1]["stop_requested_at"]


def test_a_stopped_task_refuses_its_threads_later_turns_before_anyone_reads_it(client, world):
    """Nabla 의 Stop 은 그 줄에 멈춤만 적고 Task 의 상태는 읽을 때 고친다 - 그 사이 엔진의 이어가기(배경 작업의 완료 알림 · PR 지켜보기의 깨움)가 와도 멈춘 Task 의
    허락으로 지나지 않는다. 재시도는 새 줄이라 다시 지난다."""
    task, thread_id = started_engine(client, world)
    assert client.post(f"/api/tasks/{task['id']}/stop", headers=TOKEN).json()["action"] == "stop_requested"
    assert tasks.read_task(task["id"])["status"] == "running"                             # 아직 아무도 읽지 않았다
    later = world.fake.continuation(thread_id)
    assert later["status"] == "failed" and later["refusal"] == {"code": engine_threads.CALLER_CLOSED, "message": "This task was stopped in Nabla."}
    assert read(client, task["id"])["status"] == "stopped"
    retried = client.post(f"/api/task-board/{task['id']}/retry", headers=session(client), json={})
    assert retried.status_code == 200 and world.fake.threads[thread_id]["runs"][-1]["status"] == "running"


def test_a_run_that_ended_before_the_stop_landed_keeps_its_result_past_a_refused_turn(client, world):
    """Stop 이 닿기 전에 그 run 이 이미 끝났고 그 뒤 엔진의 이어가기가 거절됐다(실패) - 멈춘 줄의 끝은 거절된 run 이 아니라 그 앞에 끝난 run 이다."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "Done before the stop.")
    tasks._patch(task["id"], lambda cur: cur["runs"][-1].update(stop_requested_at=tasks._now()))
    refused = world.fake.continuation(thread_id)
    assert refused["status"] == "failed"
    verdict = task_threads.seen(tasks.read_task(task["id"])["runs"][-1])
    assert verdict["status"] == "completed" and verdict["final_text"] == "Done before the stop."


def test_a_stop_holds_a_queued_message_and_the_task_reads_stopped(client, world):
    """Stop 은 대기열을 붙잡는다 - 사람이 Chat 에서 먼저 시작한 차례 뒤에 줄 선 Task 의 메시지는 돌지 않으므로 그 Task 는 멈춘 것이다."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "First answer.")
    read(client, task["id"])
    follow = client.post(f"/api/tasks/{task['id']}/follow-up", headers=TOKEN, json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"})
    child = follow.json()
    world.fake.inject(thread_id, "A person typed this in Chat.", created_by="user", source="web")    # 사람이 먼저 차례를 시작했다
    assert approve(client, child["id"]).status_code == 200
    assert world.fake.threads[thread_id]["runs"][-1]["status"] == "queued"
    assert client.post(f"/api/tasks/{child['id']}/stop", headers=TOKEN).json()["action"] == "stop_requested"
    assert read(client, child["id"])["status"] == "stopped"


def test_a_message_the_queue_holds_does_not_keep_a_failed_task_running(client, world):
    """한도나 실패에서 멎은 대화는 줄 선 말을 붙잡는다. 그 말은 사람이 이어 가야 도니 Task 는 앞에서 끝난 차례로 끝난다."""
    task, thread_id = started_engine(client, world)
    waiting = world.fake.inject(thread_id, "And add a test.", created_by="user", source="web", queued=True)
    assert read(client, task["id"])["status"] == "running"
    world.fake.finish(thread_id, "Half way.", status="failed", problem="Usage limit reached")
    after = read(client, task["id"])
    assert (waiting["status"], after["status"]) == ("queued", "failed")
    assert (after["result"]["error"], after["result"]["summary"]) == ("Usage limit reached", "Half way.")


def test_a_follow_up_is_the_next_message_in_the_same_thread(client, world):
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "Fixed.")
    assert read(client, task["id"])["status"] == "completed"
    made = client.post(f"/api/tasks/{task['id']}/follow-up", headers=TOKEN, json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"})
    assert made.status_code == 200, made.text
    child = made.json()
    assert child["runner"]["kind"] == "engine" and child["runner"]["thread_id"] == thread_id and child["status"] == "requested"
    assert read(client, child["id"])["start_view"]["runner"]["kind"] == "engine"
    out = approve(client, child["id"])
    assert out.status_code == 200, out.text
    assert out.json()["runs"][0]["kind"] == "follow_up" and out.json()["runs"][0]["engine"]["thread_id"] == thread_id
    assert len(creates(world.fake)) == 1 and len(world.fake.threads) == 1
    [sent] = sends(world.fake, thread_id)
    assert sent["mode"] == "queue" and sent["sender"] == "nabla" and sent["text"].startswith(f"Nabla task from {CONN}")
    assert "Also add a test" in sent["text"] and tasks.compose_resumed("Also add a test") in sent["text"]
    assert world.fake.threads[thread_id]["runs"][-1]["status"] == "running"             # 후속 Task 의 허락으로 문을 지났다
    assert engine_threads.read_record(thread_id)["caller"]["key"] == child["id"]
    world.fake.finish(thread_id, "Added the test.")
    assert read(client, child["id"])["result"]["summary"] == "Added the test."
    assert read(client, task["id"])["result"]["summary"] == "Fixed."                     # 부모는 제 결과 그대로다
    board = client.get(f"/api/task-board/{task['id']}", headers=TOKEN).json()
    assert [row["kind"] for row in board["history"]] == ["initial", "follow_up"] and all(row["thread_id"] == thread_id for row in board["history"])
    assert board["runs"] == 2 and board["status"] == "done"


@pytest.mark.parametrize("change", ["instance", "model", "mode", "interaction"])
def test_a_follow_up_does_not_start_on_a_thread_changed_in_chat(client, world, change):
    """후속은 가족의 스레드에 보낸다 - 그 스레드가 Chat 에서 다른 instance(provider · 계정) · 다른 모델로 바뀌었거나 더 넓은 모드 · 다른 대화 모드가 됐으면 승인 카드가
    보인 자리가 아니므로 보내지 않고 시작 거절(409 `target_changed`)이다(D551 - 사람이 본 것만 돈다, D200 - 연결의 Task 는 full 이 없다)."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "Fixed.")
    read(client, task["id"])
    child = client.post(f"/api/tasks/{task['id']}/follow-up", headers=TOKEN,
                        json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"}).json()
    thread = world.fake.threads[thread_id]
    if change == "instance":
        thread.update(instanceId="codex", driver="codex", model="gpt-5.5-codex")
    elif change == "model":
        assert child["runner"]["model"] == thread["model"]
        thread["model"] = "claude-opus-5-5"                                               # 같은 기본 instance 에서 모델만 바꿨다
    elif change == "mode":
        thread["runtimeMode"] = "full-access"
    else:
        thread["interactionMode"] = "plan"
    refused = approve(client, child["id"])
    assert refused.status_code == 409 and refused.json()["detail"].startswith(task_threads.THREAD_CHANGED)
    after = tasks.read_task(child["id"])
    assert after["status"] == "requested" and after["start_error"]["status"] == 409 and after["runs"] == []
    assert sends(world.fake, thread_id) == [] and len(thread["runs"]) == 1


@pytest.mark.parametrize("change", ["model", "mode"])
def test_a_queued_follow_up_does_not_start_on_settings_changed_after_it_was_sent(client, world, change):
    """보내기 전의 읽기(`check_thread`)는 지났다 - 후속은 사람이 Chat 에서 먼저 시작한 차례 뒤에 줄을 섰다. 그 사이 사람이 그 스레드의 모델을 바꾸거나 모드를 넓히면 줄 선
    메시지는 엔진이 바뀐 설정으로 시작하려 한다 - 비용 문이 그 차례를 승인 카드가 보인 자리 밖으로 거절한다. 사람이 그 뒤 Chat 에서 쓴 말은 그대로 돈다(사람의 끼어듦)."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "First answer.")
    read(client, task["id"])
    child = client.post(f"/api/tasks/{task['id']}/follow-up", headers=TOKEN,
                        json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"}).json()
    world.fake.inject(thread_id, "A person typed this in Chat.", created_by="user", source="web")    # 사람이 먼저 차례를 시작했다
    assert approve(client, child["id"]).status_code == 200
    thread = world.fake.threads[thread_id]
    queued = thread["runs"][-1]
    assert queued["status"] == "queued"
    if change == "model":
        thread["model"] = "claude-opus-5-5"
    else:
        thread["runtimeMode"] = "full-access"
    world.fake.finish(thread_id, "The person's turn is done.")                             # 줄 선 후속이 시작하려 한다
    assert queued["status"] == "failed" and queued["refusal"] == {"code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}
    person = world.fake.inject(thread_id, "Carry on on this model.", created_by="user", source="web")
    assert person["status"] == "running"


def test_a_running_task_thread_may_not_switch_to_a_model_the_approval_did_not_show(client, world):
    task, thread_id = started_engine(client, world)
    model = task["runner"]["model"]
    assert world.fake.switch_model(thread_id, model)["decision"] == "allow"
    refused = world.fake.switch_model(thread_id, "claude-opus-5-5")
    assert refused["decision"] == "refuse" and refused["reason"] == {"code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}


def test_a_follow_up_still_starts_on_a_thread_narrowed_in_chat(client, world):
    """사람이 그 스레드의 모드를 좁혔으면(승인 카드보다 덜 하게) 후속은 그대로 시작한다."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "Fixed.")
    read(client, task["id"])
    child = client.post(f"/api/tasks/{task['id']}/follow-up", headers=TOKEN,
                        json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"}).json()
    world.fake.threads[thread_id]["runtimeMode"] = "approval-required"
    assert approve(client, child["id"]).status_code == 200


def test_a_retry_does_not_start_on_a_thread_changed_in_chat(client, world):
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "It broke.", status="failed")
    assert read(client, task["id"])["status"] == "failed"
    world.fake.threads[thread_id]["runtimeMode"] = "full-access"
    refused = client.post(f"/api/task-board/{task['id']}/retry", headers=session(client), json={})
    assert refused.status_code == 409 and task_threads.THREAD_CHANGED in refused.json()["detail"]
    back = tasks.read_task(task["id"])
    assert back["status"] == "failed" and len(back["runs"]) == 1 and sends(world.fake, thread_id) == []


def test_an_engine_that_names_no_model_for_the_agent_places_the_task_in_nabla(client, world):
    """엔진의 대상 해석이 그 담당의 모델을 말하지 않으면(provider 가 모델을 아직 내지 않는다) 승인 카드가 모델을 보일 수 없고 비용 문이 모델을 묶지 못한다 - Task 는
    Nabla 에 서고 카드가 그 까닭을 말한다(R2 P1-2). provider 가 모델을 내면 엔진 자리이고 그 모델이 runner 에 적혀 만들기에 그대로 간다."""
    [basic] = [row for row in world.fake.instances if row["instanceId"] == "claudeAgent"]
    models = basic.get("models")
    basic["models"] = []
    name = engine_threads.target_for("claude")[0].name
    blind = delegate(client)
    assert blind["runner"] == {"kind": "nabla", "reason": task_threads.NO_MODEL.format(name=name)}
    basic["models"] = models
    named = delegate(client, "r-2")
    assert named["runner"]["kind"] == "engine" and named["runner"]["model"] == models[0]
    assert approve(client, named["id"]).status_code == 200 and creates(world.fake)[-1]["model"] == models[0]


def test_a_retry_of_a_task_whose_approval_named_no_model_is_not_sent(client, world):
    """이 고침 전에 모델 없이 엔진 자리로 정한 Task 는 그 스레드의 지금 모델이 승인한 것인지 알 수 없다 - 보내기 전의 읽기가 409 `target_changed` 로 보내지 않는다."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "It broke.", status="failed")
    assert read(client, task["id"])["status"] == "failed"
    tasks._patch(task["id"], lambda cur: cur["runner"].update(model=None))
    refused = client.post(f"/api/task-board/{task['id']}/retry", headers=session(client), json={})
    assert refused.status_code == 409 and task_threads.THREAD_CHANGED in refused.json()["detail"]
    assert sends(world.fake, thread_id) == []


def test_a_target_answer_without_an_instance_places_the_task_in_nabla(client, world, monkeypatch):
    """R6-B 4 - 대상 해석이 거절 없이 instance 를 말하지 않으면 승인 카드 · 비용 문이 계정을 묶지 못한다 - 그 대상은 돌릴 수 없는 것으로 읽고 Task 는 Nabla 에 선다."""
    real = world.fake._targets

    def unbound(body):
        doc = real(body)
        for row in doc["targets"]:
            row["instanceId"] = None
        return doc

    monkeypatch.setattr(world.fake, "_targets", unbound)
    blind = delegate(client)
    assert blind["runner"] == {"kind": "nabla", "reason": engine_threads.NO_INSTANCE}
    verdict = engine_threads.resolve_targets([engine_threads.target_for("claude")[0].body])[0]
    assert verdict["refusal"] == {"code": "engine_bad_answer", "message": engine_threads.NO_INSTANCE}


def test_a_saved_engine_runner_without_an_instance_is_refused_before_dispatch_and_at_the_cost_door(client, world, monkeypatch):
    """R6-B 4 - 이 고침 전에 instance 없이 저장된 엔진 자리는 보내지 않고(시작 · 재시도 모두 409), 그 스레드의 차례도 비용 문이 밖으로 본다."""
    real = task_threads.placement
    monkeypatch.setattr(task_threads, "placement", lambda task: {**real(task), "instance_id": None})   # 고침 전의 자리 정하기가 저장한 꼴
    waiting = delegate(client, "r-unbound")
    monkeypatch.setattr(task_threads, "placement", real)
    assert waiting["runner"]["kind"] == "engine" and waiting["runner"].get("instance_id") is None
    refused = approve(client, waiting["id"])
    assert refused.status_code == 409 and refused.json()["detail"].startswith(task_threads.TARGET_CHANGED), refused.text
    assert creates(world.fake) == []
    task, thread_id = started_engine(client, world)
    model = task["runner"]["model"]
    assert world.fake.switch_model(thread_id, model)["decision"] == "allow"
    tasks._patch(task["id"], lambda cur: cur["runner"].update(instance_id=None))
    gated = world.fake.switch_model(thread_id, model)
    assert gated["decision"] == "refuse" and gated["reason"] == {"code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}
    world.fake.finish(thread_id, "It broke.", status="failed")
    assert read(client, task["id"])["status"] == "failed"
    again = client.post(f"/api/task-board/{task['id']}/retry", headers=session(client), json={})
    assert again.status_code == 409 and sends(world.fake, thread_id) == []


def test_a_follow_up_of_a_task_whose_engine_runner_has_no_instance_is_refused_when_asked(client, world):
    """R7-A F8 - instance 를 묶지 않은 엔진 자리(R6-B 4 전에 저장된 부모)를 이은 후속은 시작 때 늘 거절된다 - 만들 때 409 로 새 요청을 청하고, 아무것도 남기지 않는다."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "Fixed.")
    assert read(client, task["id"])["status"] == "completed"
    tasks._patch(task["id"], lambda cur: cur["runner"].update(instance_id=None))
    refused = client.post(f"/api/tasks/{task['id']}/follow-up", headers=TOKEN, json={"connection": CONN, "request_id": "f-unbound", "message": "Also add a test"})
    assert refused.status_code == 409 and task_threads.UNBOUND_FOLLOW_UP in refused.text, refused.text
    board = client.get(f"/api/task-board/{task['id']}", headers=TOKEN).json()
    assert [row["kind"] for row in board["history"]] == ["initial"] and sends(world.fake, thread_id) == []


def test_a_retry_sends_the_last_instruction_to_the_same_thread(client, world):
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "It broke.", status="failed")
    failed = read(client, task["id"])
    assert failed["status"] == "failed" and failed["result"]["error"] == task_threads.FAILED
    board = client.get(f"/api/task-board/{task['id']}", headers=TOKEN).json()
    assert board["retry"]["available"] is True and board["retry"]["via"] == "task" and board["retry"]["thread_id"] == thread_id
    by_token = client.post(f"/api/task-board/{task['id']}/retry", headers=TOKEN, json={})
    assert by_token.status_code == 403 and by_token.json()["needs"] == "session"
    retried = client.post(f"/api/task-board/{task['id']}/retry", headers=session(client), json={})
    assert retried.status_code == 200, retried.text
    out = retried.json()
    assert out["status"] == "running" and [e["kind"] for e in out["runs"]] == ["initial", "retry"]
    assert out["runs"][-1]["engine"]["thread_id"] == thread_id and out["runs"][-1]["retry_of"] == f"run:thread:{thread_id}:ordinal:1"
    [sent] = sends(world.fake, thread_id)
    assert sent["mode"] == "queue" and task_threads.RETRY_LINE in sent["text"] and BRIEF in sent["text"]
    assert world.fake.threads[thread_id]["runs"][-1]["status"] == "running"             # 다시 도는 Task 의 허락으로 문을 지났다
    world.fake.finish(thread_id, "Fixed on the second try.")
    assert read(client, task["id"])["result"]["summary"] == "Fixed on the second try."
    history = client.get(f"/api/task-board/{task['id']}", headers=TOKEN).json()["history"]
    assert [(row["kind"], row["status"]) for row in history] == [("initial", "failed"), ("retry", "done")]


def test_a_retry_the_engine_does_not_take_puts_the_task_back(client, world):
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "Stopped early.", status="interrupted")
    assert read(client, task["id"])["status"] == "stopped"
    world.fake.down = True
    refused = client.post(f"/api/task-board/{task['id']}/retry", headers=session(client), json={})
    assert refused.status_code == 503
    back = tasks.read_task(task["id"])
    assert back["status"] == "stopped" and len(back["runs"]) == 1 and back["result"]["run_status"] == "stopped"
    world.fake.down = False
    again = client.post(f"/api/task-board/{task['id']}/retry", headers=session(client), json={})
    assert again.status_code == 200 and len(again.json()["runs"]) == 2
    commands = [body["commandId"] for body in sends(world.fake, thread_id)]
    assert len(commands) == 1                                                             # 닿지 않은 시도는 엔진에 아무것도 남기지 않았다


def test_a_thread_the_engine_no_longer_has_fails_the_task(client, world):
    task, thread_id = started_engine(client, world)
    world.fake.forget(thread_id)
    gone = read(client, task["id"])
    assert gone["status"] == "failed" and gone["result"]["error"] == task_threads.GONE


def test_an_unreachable_engine_leaves_the_task_as_it_was(client, world):
    task, _ = started_engine(client, world)
    world.fake.down = True
    assert read(client, task["id"])["status"] == "running"


# ── 기억 ────────────────────────────────────────────────────────────────────────
def test_the_first_message_tells_of_the_tasks_memory_and_the_thread_reads_that_task_later(client, world, monkeypatch, memory_on):
    from backend.memory import brief

    seen: list = []

    def start(store, caller, text, **kw):
        seen.append(caller)
        return "Nabla keeps memories you can look up: 1 about this task.", []

    monkeypatch.setattr(brief, "start", start)
    task, thread_id = started_engine(client, world)
    [caller] = seen
    assert caller.task_ids == frozenset({task["id"]}) and caller.agent_id == "basic:claudeAgent" and caller.kind == "agent"
    text = creates(world.fake)[0]["message"]["text"]
    head, memory, brief = text.split("\n\n", 2)
    assert head == f"Nabla task from {CONN}" and memory.startswith(task_threads.MEMORY_HEAD) and "1 about this task" in memory
    assert task_threads.MEMORY_WRITE in memory and BRIEF in brief
    later = chat_engine.memory_caller({"id": chat_engine.CONNECTION_ID, "kind": "local"}, {"threadId": thread_id, "agentId": "basic:claudeAgent"})
    assert later.task_ids == frozenset({chat_engine.thread_task(thread_id), task["id"]})
    from backend.memory.models import Caller, WriteRequest
    from backend.memory.store import default_store

    owner_row = default_store().write(Caller(), WriteRequest(
        scope="task", task_id=task["id"], body="Verified root context.",
    ))
    conn = {"id": chat_engine.CONNECTION_ID, "kind": "local"}
    caller_ref = {"threadId": thread_id, "agentId": "basic:claudeAgent"}
    found = chat_engine.memory_search(conn, {**caller_ref, "query": "Verified root context"})
    assert [entry["id"] for entry in found["entries"]] == [owner_row["id"]]
    written = chat_engine.memory_write(conn, {**caller_ref, "kind": "task", "body": "Verified executor finding."})
    assert default_store().read(Caller(), written["entry"]["id"])["task_id"] == task["id"]
    impostor = {**caller_ref, "agentId": "basic:other"}
    assert chat_engine.memory_search(conn, {**impostor, "query": "Verified root context"})["entries"] == []
    with pytest.raises(chat_engine.EngineError) as refused:
        chat_engine.memory_write(conn, {**impostor, "kind": "task", "body": "Unrelated caller finding."})
    assert refused.value.status == 403
    terminal = write_record(caller_kind="tui")
    plain = chat_engine.memory_caller({"id": chat_engine.CONNECTION_ID, "kind": "local"}, {"threadId": terminal["thread_id"], "agentId": "basic:claudeAgent"})
    assert plain.task_ids == frozenset({chat_engine.thread_task(terminal["thread_id"])})


def test_a_memory_store_that_fails_does_not_stop_the_task(client, world, monkeypatch):
    from backend.memory import brief

    def broken(*a, **kw):
        raise RuntimeError("the memory store is down")

    monkeypatch.setattr(brief, "start", broken)
    task, _ = started_engine(client, world)
    assert task["status"] == "running" and task_threads.MEMORY_HEAD not in creates(world.fake)[0]["message"]["text"]


# ── 보드 ────────────────────────────────────────────────────────────────────────
def test_the_board_row_of_an_engine_task_links_its_thread(client, world):
    task, thread_id = started_engine(client, world)
    listed = client.get("/api/task-board", headers=TOKEN).json()["items"]
    [row] = [item for item in listed if item["ref"] == task["id"]]
    assert row["status"] == "running" and row["live"] is True and row["runs"] == 1
    assert row["links"]["thread_id"] == thread_id and row["links"]["run_id"] is None
    detail = client.get(f"/api/task-board/{task['id']}", headers=TOKEN).json()
    assert detail["task"]["runner"]["kind"] == "engine" and detail["steps"] == [] and detail["code"] is None
    [history] = detail["history"]
    assert history["thread_id"] == thread_id and history["live"] is True and history["kind"] == "initial"
    world.fake.finish(thread_id, "Fixed it.")
    done = client.get(f"/api/task-board/{task['id']}", headers=TOKEN).json()
    assert done["result"]["text"] == "Fixed it." and done["result"]["thread_id"] == thread_id and done["result"]["run_id"] is None
    assert done["retry"] == {"available": False, "run_id": None, "reason": None}


def test_the_watchers_table_answers_the_task_reads_without_asking_the_engine(client, world):
    task, thread_id = started_engine(client, world)
    watch = client.app.state.engine_watch
    watch.poll_once()
    watch._task = SimpleNamespace(done=lambda: False)                                    # 수명이 띄운 감시자처럼 - `running`
    try:
        before = len(world.fake.calls)
        assert read(client, task["id"])["status"] == "running"
        assert [path for _, path, _ in world.fake.calls[before:]] == []                  # 감시자의 표가 그 run 을 알았다
    finally:
        watch._task = None


def test_seen_reads_a_run_the_watchers_last_poll_has_not_seen_from_the_engine(world):
    """감시자의 마지막 읽기가 Task 의 새 run 을 아직 못 봤으면(후속 · 재시도 직후) 낡은 줄로 끝을 판정하지 않고 엔진에 바로 묻는다."""
    stale = SimpleNamespace(running=True, status_of=lambda thread: {"threadId": thread, "status": "completed", "runs": [
        {"runId": "run:old", "status": "completed"}], "pendingRequestCount": 0})
    record = write_record(messages=1)
    entry = {"engine": {"thread_id": record["thread_id"], "message_id": record["dispatches"][0]["message_id"], "run_id": "run:new"},
             "started_at": engine_threads._now()}
    assert task_threads.seen(entry, watch=stale)["status"] == "failed"                   # 엔진에 물었다 - 가짜 엔진은 그 스레드를 모른다



def test_a_run_id_nobody_recorded_is_found_by_its_message(client, world):
    """감시자가 돌지 않는 프로세스에서 run id 를 잃은 줄(답을 잃은 걸음)도 엔진의 읽기에서 그 메시지의 run 을 찾고 기록에도 채운다 - 받지 못한 메시지로 오판하지 않는다."""
    task, thread_id = started_engine(client, world)
    entry = {**task["runs"][0], "engine": {**task["runs"][0]["engine"], "run_id": None}}

    def forget(doc):
        for row in doc["dispatches"]:
            row["run_id"] = None

    engine_threads._update(thread_id, forget)
    verdict = task_threads.seen(entry)
    assert verdict["status"] == "running" and verdict["run_id"] == f"run:thread:{thread_id}:ordinal:1"
    assert engine_threads.read_record(thread_id)["dispatches"][0]["run_id"] == f"run:thread:{thread_id}:ordinal:1"


def test_a_follow_up_the_engine_refused_starts_with_a_new_step_once_the_cause_is_fixed(client, world):
    """엔진이 거절한 걸음은 다시 보내도 늘 거절이다(`command_rejected` - 계약 6a). 후속의 시작이 거절된 뒤(사람이 그 스레드를 보관했다) 원인을 고치고 다시 승인하면
    새 걸음(다른 `commandId`)이 나간다 - 같은 걸음을 되풀이해 영영 시작하지 못하는 일이 없다."""
    task, thread_id = started_engine(client, world)
    world.fake.finish(thread_id, "Fixed.")
    read(client, task["id"])
    child = client.post(f"/api/tasks/{task['id']}/follow-up", headers=TOKEN,
                        json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"}).json()
    world.fake.archive(thread_id)
    refused = approve(client, child["id"])
    assert refused.status_code == 409 and "archived" in refused.json()["detail"]
    assert tasks.read_task(child["id"])["start_error"]["status"] == 409
    world.fake.threads[thread_id]["archived"] = False                                     # 사람이 엔진에서 그 대화를 되살렸다
    again = approve(client, child["id"])
    assert again.status_code == 200, again.text
    first, second = (body["commandId"] for body in sends(world.fake, thread_id))
    assert first != second and world.fake.threads[thread_id]["runs"][-1]["status"] == "running"


def test_a_basic_agent_runs_the_model_and_effort_the_task_picked_and_shows_them(client, world, monkeypatch):
    """기본 에이전트는 Task 가 고른 모델 · 강도로 엔진에서 돈다. 고른 모델이 에이전트의 것과 다르면 에이전트의 강도는 싣지 않는다(그 모델의 강도가 아닐 수 있다 - 엔진은
    모르는 강도를 거절한다). 승인 창은 엔진이 받을 값을 보이고 시작은 그 값을 그대로 보낸다."""
    from backend.accounts import store as accounts
    from backend import roster

    from _agent_specs import base_doc

    with monkeypatch.context() as signed_out:
        signed_out.setattr(accounts, "_probe_agent_identity", lambda *a, **kw: (frozenset(), True))
        roster.save_agent(base_doc("claude", "claude-code", engine={"model_id": "claude-code", "submodel": "claude-sonnet-5-5"}, harness={"effort": "high"}))
    assert accounts.enforce_unique_account("claude", fresh=True) is None
    own = delegate(client, "r-own")
    assert (own["runner"]["model"], own["runner"]["effort"]) == ("claude-sonnet-5-5", "high")
    other = delegate(client, "r-other", model="claude-opus-5-5")
    assert (other["runner"]["model"], other["runner"]["effort"]) == ("claude-opus-5-5", None)
    both = delegate(client, "r-both", model="claude-opus-5-5", effort="low")
    assert (both["runner"]["model"], both["runner"]["effort"]) == ("claude-opus-5-5", "low")
    node = read(client, other["id"])["start_view"]["nodes"][0]
    assert (node["model"], node["effort"]) == ("claude-opus-5-5", None)
    assert approve(client, other["id"]).status_code == 200
    sent = creates(world.fake)[-1]
    assert (sent["model"], sent["effort"]) == ("claude-opus-5-5", None)


def test_cost_door_refuses_effort_or_interaction_drift_and_launched_descendant_after_revoke(client, world):
    """포크 3파(INT3) 끝에서 끝 - Task 스레드의 `interactionMode` · `effort` 가 Chat 에서 바뀌면 비용 문이 거절하고, Task 스레드에서
    `engine_thread_launch` 로 연 자식 스레드(`parentThreadId: None`, `subagent: False`)도 연결 철회와 모드 상한에 묶인다."""
    from backend import spend_chat_engine

    task, thread_id = started_engine(client, world, permission="plan")
    thread = world.fake.threads[thread_id]
    assert world.fake.switch_model(thread_id, task["runner"]["model"])["decision"] == "allow"
    thread["interactionMode"] = "default"
    drifted_mode = world.fake.switch_model(thread_id, task["runner"]["model"])
    assert drifted_mode["decision"] == "refuse" and drifted_mode["reason"] == {
        "code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}
    thread["interactionMode"] = "plan"
    thread["effort"] = "max"
    drifted_effort = world.fake.switch_model(thread_id, task["runner"]["model"])
    assert drifted_effort["decision"] == "refuse" and drifted_effort["reason"] == {
        "code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}
    thread["effort"] = None

    # Task 스레드에서 `engine_thread_launch` 로 연 자식 스레드 - `parentThreadId` 없이 `lineage` · `delegatedFromThreadId` 만 싣는다
    launched_id = engine_threads.new_id()
    world.fake.threads[launched_id] = {
        **thread, "threadId": launched_id, "createdBy": "agent", "creationSource": "mcp",
        "subagent": False, "parentThreadId": None, "delegatedFromThreadId": thread_id,
        "lineage": {"rootThreadId": thread_id, "ancestors": [thread_id], "truncated": False, "launchedByThreadId": thread_id},
        "runs": [], "items": [], "requests": {},
    }
    assert world.fake.continuation(launched_id)["status"] == "running"
    world.fake.threads[launched_id]["runtimeMode"] = "full-access"
    wider = world.fake.continuation(launched_id)
    assert wider["status"] == "failed" and wider["refusal"] == {
        "code": engine_threads.CALLER_CLOSED, "message": task_threads.DELEGATED_OUTSIDE}
    world.fake.threads[launched_id]["runtimeMode"] = "approval-required"
    tasks.revoke_connection(CONN)
    after_revoke = world.fake.continuation(launched_id)
    assert after_revoke["status"] == "failed" and after_revoke["refusal"]["code"] == engine_threads.CALLER_CLOSED
    # truncated lineage(뿌리 · 위임 출처 없음)는 닫힌 쪽
    trunc_id = engine_threads.new_id()
    world.fake.threads[trunc_id] = {
        **world.fake.threads[launched_id], "threadId": trunc_id, "delegatedFromThreadId": None,
        "lineage": {"rootThreadId": None, "ancestors": [], "truncated": True, "launchedByThreadId": None},
        "runs": [], "items": [], "requests": {},
    }
    trunc = world.fake.continuation(trunc_id)
    assert trunc["status"] == "failed" and trunc["refusal"] == {
        "code": engine_threads.CALLER_CLOSED, "message": spend_chat_engine.BROKEN_LINEAGE}


def test_wave3_null_interaction_mode_fails_closed_for_plan_task_and_launched_descendant(client, world):
    """포크 3파(`lineage` 있음) 요청에서 `interactionMode: null` 이 들어오면 `plan` Task 스레드와 그 위임 자식 스레드 모두 닫힌 쪽으로 거절된다."""
    task, thread_id = started_engine(client, world, permission="plan")
    thread = world.fake.threads[thread_id]
    thread["interactionMode"] = None
    switched = world.fake.switch_model(thread_id, task["runner"]["model"])
    assert switched["decision"] == "refuse" and switched["reason"] == {
        "code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}
    cont = world.fake.continuation(thread_id)
    assert cont["status"] == "failed" and cont["refusal"] == {
        "code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}

    thread["interactionMode"] = "plan"
    launched_id = engine_threads.new_id()
    world.fake.threads[launched_id] = {
        **thread, "threadId": launched_id, "createdBy": "agent", "creationSource": "mcp",
        "subagent": False, "parentThreadId": None, "delegatedFromThreadId": thread_id,
        "interactionMode": None,
        "lineage": {"rootThreadId": thread_id, "ancestors": [thread_id], "truncated": False, "launchedByThreadId": thread_id},
        "runs": [], "items": [], "requests": {},
    }
    child_null = world.fake.continuation(launched_id)
    assert child_null["status"] == "failed" and child_null["refusal"] == {
        "code": engine_threads.CALLER_CLOSED, "message": task_threads.DELEGATED_OUTSIDE}
    world.fake.threads[launched_id]["interactionMode"] = "plan"
    assert world.fake.continuation(launched_id)["status"] == "running"


def test_wave3_null_effort_fails_closed_against_explicit_task_effort_while_pre_wave3_stays_compatible(client, world):
    """포크 3파(`lineage` 있음)에서 명시적 강도(`low`)를 승인받은 Task 스레드의 강도가 모델 기본값(`null`)으로 풀리면 비용 문이 닫힌 쪽으로 거절한다.
    옛 계약(`lineage` 생략 · `effort: None`)만 뒤로 호환을 유지한다."""
    created = delegate(client, "r-effort-low", effort="low")
    assert created["runner"]["kind"] == "engine" and created["runner"]["effort"] == "low"
    approved = approve(client, created["id"]).json()
    thread_id = approved["runs"][0]["engine"]["thread_id"]
    thread = world.fake.threads[thread_id]
    model = created["runner"]["model"]

    assert world.fake.switch_model(thread_id, model)["decision"] == "allow"
    thread["effort"] = None                                                                # 모델 기본값으로 되돌아감(포크 계약 4.3)
    drifted_switch = world.fake.switch_model(thread_id, model)
    assert drifted_switch["decision"] == "refuse" and drifted_switch["reason"] == {
        "code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}
    drifted_cont = world.fake.continuation(thread_id)
    assert drifted_cont["status"] == "failed" and drifted_cont["refusal"] == {
        "code": engine_threads.CALLER_CLOSED, "message": task_threads.TURN_OUTSIDE}

    # 옛 엔진(포크 3파 전: `lineage` 와 `effort` 를 생략)은 호환 유지, 단 명시적 불일치 강도는 그대로 거절
    pre_wave3 = {"phase": "turn.start", "agentId": None, "instanceId": created["runner"]["instance_id"],
                 "model": model, "runtimeMode": created["runner"]["runtime_mode"],
                 "interactionMode": created["runner"]["interaction_mode"], "lineage": None, "effort": None}
    assert task_threads.turn_outside(created, pre_wave3) is None
    assert task_threads.turn_outside(created, {**pre_wave3, "effort": "max"}) == task_threads.TURN_OUTSIDE
    assert task_threads.turn_outside(created, {**pre_wave3, "lineage": {"rootThreadId": thread_id, "ancestors": [],
                                                                         "truncated": False, "launchedByThreadId": None},
                                               "effort": None}) == task_threads.TURN_OUTSIDE

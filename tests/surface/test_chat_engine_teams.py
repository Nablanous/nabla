"""채팅 엔진 에이전트의 팀 실행 요청(계약 4.6, D655) — 진짜 앱(`create_app()`)의 미들웨어 · 허용표 · 처리기와 D472 의 Task 승인 길을 끝에서 끝까지 지난다.

엔진은 사람이 엔진 연결에 허락한 팀(`allow.teams`)만 보고, 실행 요청은 Task 하나를 승인 대기로 쓸 뿐이다 - Inbox 의 실행 요청 카드(`source=run_request`)로 서고 브라우저
세션의 승인만 run 을 시작한다(토큰은 `needs: session` 403). 요청 · run 은 그 요청을 낸 에이전트만 읽고 멈춘다(아니면 404). run 의 시작은 가짜다(`RunManager.start` 를
바꿔 끼운다 - 도는 run 의 핸들을 걸어 두고, 시험이 run.json 을 써서 끝낸다). 모델 · CLI 는 하나도 뜨지 않는다. 마지막 절은 MockAdapter 로 진짜 run 하나를 끝까지 돌린다.

`no_api_auth` 마커: 자동 Bearer 주입을 끈다(주입되면 토큰이 이겨서 열쇠 시험이 엉뚱한 이유로 통과한다). 사람의 일은 요청마다 토큰 · 세션을 명시한다.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import audit, chat_engine, connection_keys, roster, storage, tasks
from backend.main import RunManager, create_app
from backend.run_manager import RunHandle
from conftest import TEST_API_TOKEN

from _chat_engine_world import custom, engine_connection, world
from _optional import needs_seed_roster

pytestmark = pytest.mark.no_api_auth

CONN = chat_engine.CONNECTION_ID
LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
THREAD = "645a16f7-8041-4811-a71a-737bc359317d"
BASIC = "basic:claudeAgent"
TEAM = "review-team"
T0 = datetime(2026, 11, 16, 9, 0, 0, tzinfo=timezone.utc)
# 사용자에게 보이는 문장은 상수를 import 하지 않고 글자 그대로 적는다 - 문장이 바뀌면 이 시험이 알린다
SESSION_ONLY = ("A team run request from the chat engine can be approved only from a browser session in the Nabla web app "
                "— an API token or tailnet identity cannot approve it")


# ── 도우미 ───────────────────────────────────────────────────────────────
class Clock:
    """`tasks._now` 를 대신하는 시계 - 만료를 실제로 기다리지 않는다."""

    def __init__(self, at: datetime):
        self.at = at

    def __call__(self) -> str:
        return self.at.isoformat(timespec="seconds").replace("+00:00", "Z")

    def advance(self, **delta) -> None:
        self.at += timedelta(**delta)


class FakeRunner:
    """도는 run 의 대역 - 노드 상태를 갖고, 멈춤을 걸면 run.json(`stopped`)을 쓰고 끝난다(러너의 협조적 멈춤과 같은 결과)."""

    def __init__(self, hub, run_id: str, handle: RunHandle, struct: dict):
        self.hub, self.run_id, self.handle = hub, run_id, handle
        self.node_states = {node["id"]: {"state": "running", "reason": None} for node in struct["graph"]["nodes"]}
        self.stops = 0

    def request_stop(self) -> None:
        self.stops += 1
        self.hub.write_run(self.run_id, status="stopped", node_executions=[{"node": nid, "status": "stopped"} for nid in self.node_states],
                           final_output="")
        self.handle.done.set()


def write_run(root: Path, run_id: str, **doc) -> None:
    """끝난 run 의 run.json - 모델 · CLI 는 돌지 않는다. `timestamp` 는 러너처럼 이 PC 의 시각(시간대 없음)이다."""
    folder = root / "runs" / "2026-11-16" / f"run_{run_id}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "run.json").write_text(json.dumps({"run_id": run_id, "timestamp": "2026-11-16T18:30:00", **doc}), encoding="utf-8")


def with_key(key: str) -> dict:
    return {connection_keys.HEADER: key}


def session(client) -> dict:
    """브라우저 세션 자격 - 진짜 로그인(`AuthStore.login`)으로 만든 쿠키만 싣는다. 토큰 머리는 없다."""
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def engine_url(path: str) -> str:
    return f"/api/connections/{CONN}/engine/{path}"


def audit_rows(root, kind: str) -> list[dict]:
    audit.flush()
    out = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        out += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("kind") == kind]
    return out


def save_team(team_id: str = TEAM, *, name: str = "Review team", permission: str | None = None, policy: dict | None = None,
               agent: str = "codex") -> str:
    node = {"id": "reviewer", "agent_ref": agent, "role": {"title": "Reviewer"}, "role_prompt": "Review the change and report."}
    if permission is not None:
        node["permission"] = permission
    storage.save_structure({"meta": {"id": team_id, "name": name, "version": 1, "status": "draft", "description": "Reviews a change"},
                            "graph": {"nodes": [node], "edges": [], "final_output": "reviewer"}, "policy": dict(policy or {})})
    return team_id


def allow(*teams: str, max_permission: str = "plan", roots: tuple = ()) -> None:
    """사람이 엔진 연결에 팀 · 권한 상한 · 작업 폴더 뿌리를 허락한다(연결 저장 - 화면 · `nabla connections` 가 쓰는 같은 함수)."""
    conn = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {"kind": "local", "service": "other", "can": conn["can"],
                                "allow": {"teams": list(teams), "max_permission": max_permission, "workspace_roots": list(roots)}})


def git_repo(path: Path) -> Path:
    """빈 커밋 하나를 가진 git 저장소 - 이 기계의 git 설정은 읽지 않는다."""
    path.mkdir(parents=True, exist_ok=True)
    env = {key: value for key, value in os.environ.items() if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "HOME", "USERPROFILE"}}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    for args in (["init", "-q", "-b", "main"], ["-c", "user.name=Nabla Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                                                 "commit", "-q", "--allow-empty", "-m", "Initial commit"]):
        done = subprocess.run(["git", *args], cwd=path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert done.returncode == 0, done.stderr
    return path


def ask(client, key: str, team_id: str = TEAM, *, agent: str = BASIC, thread: str = THREAD, **more):
    body = {"threadId": thread, "agentId": agent, "query": "Review the open change", "workspace": None, "permission": "plan", **more}
    return client.post(engine_url(f"teams/{team_id}/run-requests"), headers=with_key(key), json=body)


def caller(agent: str = BASIC, thread: str = THREAD) -> dict:
    return {"threadId": thread, "agentId": agent}


def status_of(client, key: str, request_id: str, **who):
    return client.get(engine_url(f"run-requests/{request_id}"), headers=with_key(key), params=caller(**who))


def run_of(client, key: str, run_id: str, **who):
    return client.get(engine_url(f"runs/{run_id}"), headers=with_key(key), params=caller(**who))


def approve(client, task_id: str, headers: dict, **body):
    return client.post(f"/api/tasks/{task_id}/approve", headers=headers, json=body or None)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """채팅 엔진 시험의 세계 + run 시작 가로채기. 가로챈 시작은 예약을 돌려주고 도는 run 의 핸들(가짜 러너)을 건다 - 시험이 `finish` 로 끝낸다."""
    root = world(tmp_path, monkeypatch)
    started: list[dict] = []
    state = SimpleNamespace(root=root, started=started, manager=None)
    state.write_run = lambda run_id, **doc: write_run(root, run_id, **doc)

    def start(self, struct, query, mode, **kwargs):
        run_id = kwargs["run_id"]
        kwargs["reservation"].release()
        handle = RunHandle(run_id)
        handle.runner = FakeRunner(state, run_id, handle, struct)
        self.handles[run_id] = handle
        state.manager = self
        started.append({"struct": struct, "query": query, "mode": mode, **kwargs})
        return run_id

    def finish(run_id: str, **doc) -> None:
        """run 이 끝났다 - run.json 을 쓰고 메모리 핸들을 걷는다(서버가 끝난 run 을 디스크로 읽는 것과 같은 길)."""
        write_run(root, run_id, **doc)
        state.manager.handles.pop(run_id, None)

    state.finish = finish
    monkeypatch.setattr(RunManager, "start", start)
    clock = Clock(T0)
    monkeypatch.setattr(tasks, "_now", clock)
    state.clock = clock
    return state


@pytest.fixture
def client(hub):
    with TestClient(create_app(), **LOCAL) as c:
        yield c


@pytest.fixture
def key(hub):
    """엔진 연결(능력 `chat_engine` 하나) + 그 열쇠, 그리고 사람이 허락한 팀 하나."""
    issued = engine_connection()
    save_team()
    allow(TEAM)
    return issued


# ── 목록 ───────────────────────────────────────────────────────────────
def test_the_engine_lists_only_the_teams_the_owner_allowed(client, key):
    save_team("private-team", name="Private team")
    allow(TEAM, "gone-team")                                       # 허락했지만 파일이 없는 팀은 건너뛴다
    got = client.get(engine_url("teams"), headers=with_key(key))
    assert got.status_code == 200, got.text
    assert got.json() == {"teams": [{"id": TEAM, "name": "Review team", "description": "Reviews a change", "agents": ["codex"],
                                      "nodes": [{"id": "reviewer", "kind": "agent", "role": "Reviewer", "agents": ["codex"], "permission": None}]}]}
    # 허락 밖의 팀은 요청할 수도 없다 - 있는지도 말하지 않는다
    hidden = ask(client, key, "private-team")
    assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "not_found"
    assert tasks.list_tasks(connection=CONN) == []


# ── 요청 → Inbox 카드 → 브라우저 세션의 승인 → run → ok ─────────────────────────
def test_a_request_waits_in_the_inbox_and_only_a_browser_session_starts_it(client, key, hub):
    custom("reviewer", name="Code reviewer")
    chat_engine.write_setting("reviewer", enabled=True, ceiling="edits")
    asked = ask(client, key, agent="reviewer")
    assert asked.status_code == 200, asked.text
    receipt = asked.json()
    assert set(receipt) == {"requestId", "status", "approveIn"}
    assert receipt["status"] == "pending_approval" and receipt["approveIn"] == "Nabla Inbox"
    request_id = receipt["requestId"]
    assert hub.started == []                                                              # 요청은 run 을 만들지 않는다

    # Inbox 의 실행 요청 목록(`source=run_request`)에 카드로 선다 - 누가(엔진의 에이전트 · 스레드) 청했는지가 실린다
    inbox = client.get("/api/tasks", headers=TOKEN, params={"status": "requested", "source": "run_request", "limit": 200})
    assert inbox.status_code == 200 and inbox.json()["run_requests"] == 1
    [card] = inbox.json()["tasks"]
    assert card["id"] == request_id and card["source"] == {"kind": "run_request"} and card["connection"] == CONN
    assert card["requester"] == {"kind": "engine", "agent": "reviewer", "agent_name": "Code reviewer", "thread": THREAD, "instance": "nabla-reviewer",
                                 "thread_title": None}
    assert card["brief"]["task"] == "Review the open change" and card["permission"] == "plan" and card["assignee"]["team_id"] == TEAM
    detail = client.get(f"/api/tasks/{request_id}", headers=TOKEN).json()
    assert detail["run_request_view"]["team_changed"] is False and [n["id"] for n in detail["run_request_view"]["nodes"]] == ["reviewer"]

    pending = status_of(client, key, request_id, agent="reviewer")
    assert pending.status_code == 200
    assert pending.json() == {"requestId": request_id, "teamId": TEAM, "squadId": TEAM, "status": "pending_approval", "runId": None, "reason": None}

    # 토큰은 승인하지 못한다 - 승인 정책과 상관없이 브라우저 세션만이다(D472)
    refused = approve(client, request_id, TOKEN)
    assert refused.status_code == 403 and refused.json()["needs"] == "session" and refused.json()["detail"] == SESSION_ONLY
    assert hub.started == []

    gate_calls: list[dict] = []
    real_gate = client.app.state.run_admission

    def spy(**kwargs):
        gate_calls.append(kwargs)
        return real_gate(**kwargs)

    client.app.state.run_admission = spy
    approved = approve(client, request_id, session(client), share_result=True)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "running" and approved.json()["approval"]["proof"] == "session"
    [started] = hub.started
    assert started["origin"] == {"task_id": request_id, "connection": CONN, "service": "other"}
    assert started["permission"] == "plan" and started["query"].startswith("Review the open change")
    assert started["struct"]["meta"]["id"] == TEAM
    # 승인된 run 도 Nabla 의 보통 시작 문(`app.state.run_admission`)을 지난다 - 엔진 턴의 D649 가 아니다
    assert [call["phase"] for call in gate_calls] == ["check"] and gate_calls[0]["origin"]["task_id"] == request_id
    run_id = started["run_id"]

    decided = status_of(client, key, request_id, agent="reviewer")
    assert decided.json() == {"requestId": request_id, "teamId": TEAM, "squadId": TEAM, "status": "approved", "runId": run_id, "reason": None}
    live = run_of(client, key, run_id, agent="reviewer")
    assert live.status_code == 200, live.text
    assert live.json()["status"] == "running" and live.json()["nodes"] == [{"id": "reviewer", "status": "running"}]
    assert live.json()["output"] == "" and live.json()["finishedAt"] is None and live.json()["startedAt"] == "2026-11-16T09:00:00Z"

    hub.finish(run_id, status="completed", final_output="Two issues found: a missing test and a typo.",
               node_executions=[{"node": "reviewer", "status": "ok"}])
    done = run_of(client, key, run_id, agent="reviewer")
    assert done.status_code == 200
    assert done.json() == {"runId": run_id, "teamId": TEAM, "squadId": TEAM, "status": "ok", "startedAt": "2026-11-16T09:00:00Z",
                           "finishedAt": done.json()["finishedAt"], "nodes": [{"id": "reviewer", "status": "ok"}],
                           "output": "Two issues found: a missing test and a typo.", "problems": []}
    assert done.json()["finishedAt"].endswith("Z")
    assert tasks.read_task(request_id)["status"] == "completed"

    # 호출마다 감사 한 줄(조용한 종류) - 열쇠는 싣지 않는다
    calls = [json.loads(row["detail"]) for row in audit_rows(hub.root, chat_engine.ENGINE_CALL)]
    assert [(c["route"], c["status"]) for c in calls] == [("teams.run_request", 200), ("run_requests.read", 200), ("run_requests.read", 200),
                                                          ("runs.read", 200), ("runs.read", 200)]
    assert key not in json.dumps(audit_rows(hub.root, chat_engine.ENGINE_CALL))
    created = [row for row in audit_rows(hub.root, "task_created") if row.get("task_id") == request_id]
    detail_of = created[0]["detail"] if created else {}
    detail_of = json.loads(detail_of) if isinstance(detail_of, str) else detail_of
    assert detail_of["requester"] == {"kind": "engine", "agent": "reviewer", "thread": THREAD}


@pytest.mark.parametrize("agent,name", [("basic:claudeAgent", "Claude"), ("basic:codex", "Codex"), ("basic:cursor", "Cursor"),
                                        ("basic:opencode", "OpenCode"), ("basic:acpRegistry", "ACP Registry"), ("basic:work", "work")])
def test_a_basic_agents_request_carries_the_product_name_a_person_reads(client, key, agent, name):
    """Inbox 의 카드는 `requester.agent_name` 을 그대로 읽는다("From <이름> in Chat") - 기본 에이전트는 provider instance id(`claudeAgent`)가 아니라 그 제품의
    이름이다(D657). 엔진의 기본 instance id 는 드라이버 id 와 같고(포크의 `defaultInstanceIdForDriver`), 모르는 id(사람이 더한 instance)는 그대로다."""
    asked = ask(client, key, agent=agent)
    assert asked.status_code == 200, asked.text
    requester = tasks.read_task(asked.json()["requestId"])["requester"]
    assert requester["agent_name"] == name and requester["agent"] == agent and requester["instance"] == agent.split(":", 1)[1]


def test_a_request_keeps_the_threads_title_for_the_inbox_card(client, key, hub):
    """엔진은 요청에 스레드의 제목(`threadTitle` - 글 또는 null, 다듬어 200자까지)을 싣는다(D657) - Inbox 의 카드가 스레드 id 대신 그 제목을 보이고, id 는
    Technical details 에 그대로 있다. 제목은 요청과 함께 Task 의 요청자 칸(`thread_title`)에 남고 Inbox 의 목록 · 상세가 그대로 싣는다. 감사 줄에는 싣지 않는다."""
    asked = ask(client, key, threadTitle="  Fix the login bug  ")
    assert asked.status_code == 200, asked.text
    request_id = asked.json()["requestId"]
    requester = tasks.read_task(request_id)["requester"]
    assert requester["thread_title"] == "Fix the login bug" and requester["thread"] == THREAD
    listed = client.get("/api/tasks", headers=TOKEN, params={"status": "requested", "source": "run_request", "limit": 200}).json()["tasks"]
    assert [row["requester"]["thread_title"] for row in listed if row["id"] == request_id] == ["Fix the login bug"]
    assert client.get(f"/api/tasks/{request_id}", headers=TOKEN).json()["requester"]["thread_title"] == "Fix the login bug"
    created = [row for row in audit_rows(hub.root, "task_created") if row.get("task_id") == request_id]
    assert created and "Fix the login bug" not in json.dumps(created)

    def title_of(**more):
        """요청 하나의 제목 칸 - 읽은 뒤 거절해 닫는다(연결마다 기다리는 요청은 셋까지다)"""
        got = ask(client, key, **more)
        assert got.status_code == 200, got.text
        stored = tasks.read_task(got.json()["requestId"])["requester"]["thread_title"]
        assert client.post(f"/api/tasks/{got.json()['requestId']}/reject", headers=TOKEN, json={}).status_code == 200
        return stored

    assert title_of(thread="t-edge", threadTitle="  " + "y" * 200 + "  ") == "y" * 200            # 다듬은 뒤 200자는 된다
    assert title_of(thread="t-none", threadTitle=None) is None
    assert title_of(thread="t-blank", threadTitle="   ") is None
    assert title_of(thread="t-old") is None                                                       # 칸이 없는 옛 꼴도 받는다


@pytest.mark.parametrize("bad", [{"threadTitle": "x" * 201}, {"threadTitle": 7}, {"threadTitle": ["a"]}, {"threadName": "x"}])
def test_a_thread_title_that_is_not_short_text_or_another_unknown_field_is_a_400(client, key, bad):
    got = ask(client, key, **bad)
    assert got.status_code == 400 and got.json()["error"]["code"] == "invalid_request", got.text
    assert tasks.list_tasks(connection=CONN) == []


def test_a_result_the_person_did_not_share_stays_out_of_the_answer(client, key, hub):
    request_id = ask(client, key).json()["requestId"]
    assert approve(client, request_id, session(client), share_result=False).status_code == 200
    run_id = hub.started[0]["run_id"]
    hub.finish(run_id, status="verification_failed", final_output="Secret findings", outcome={"unresolved": [{"item": "a"}, {"item": "b"}]},
               node_executions=[{"node": "reviewer", "status": "parse_error", "parse_error": "No JSON in the answer"}])
    done = run_of(client, key, run_id).json()
    assert done["status"] == "failed" and done["output"] == "" and done["nodes"] == [{"id": "reviewer", "status": "parse_error"}]
    # 공유를 끄면 오류 글도 가린다 - 에이전트는 run 이 실패했다는 것(끝 낱말 · 노드 낱말)만 안다. 노드 · run 의 오류 글은 답 글의 일부를 되비출 수 있다
    assert done["problems"] == ["The person who approved this run chose not to share its output or its errors with the agent."]
    assert "No JSON" not in json.dumps(done) and "Secret" not in json.dumps(done) and "unresolved" not in json.dumps(done)


def test_with_sharing_off_a_run_error_stays_out_and_a_quiet_finish_says_nothing(client, key, hub):
    first = ask(client, key).json()["requestId"]
    assert approve(client, first, session(client), share_result=False).status_code == 200
    run_id = hub.started[0]["run_id"]
    hub.finish(run_id, status="failed", error="Traceback: token=abc123 in C:\\work\\secret.txt", final_output="",
               node_executions=[{"node": "reviewer", "status": "failed", "error": "The CLI printed the diff and stopped"}],
               deadlocked_nodes=["reviewer"])
    failed = run_of(client, key, run_id).json()
    assert failed["status"] == "failed" and failed["output"] == ""
    assert failed["problems"] == ["The person who approved this run chose not to share its output or its errors with the agent."]
    # 오류도 답도 없이 끝난 run 은 가릴 것이 없다 - 빈 목록 그대로다
    second = ask(client, key, query="Review it once more").json()["requestId"]
    assert approve(client, second, session(client), share_result=False).status_code == 200
    quiet = hub.started[1]["run_id"]
    hub.finish(quiet, status="completed", final_output="", node_executions=[{"node": "reviewer", "status": "ok"}])
    assert run_of(client, key, quiet).json()["problems"] == []


def test_the_same_request_from_the_same_thread_waits_once_and_a_closed_one_can_be_asked_again(client, key):
    first = ask(client, key).json()["requestId"]
    again = ask(client, key)                                                              # 엔진의 재시도 - 같은 요청자 · 같은 내용
    assert again.status_code == 200 and again.json()["requestId"] == first
    other_thread = ask(client, key, thread="thread:project:7630ab1d:b56a03a8")            # 다른 스레드는 다른 요청이다
    assert other_thread.json()["requestId"] != first
    assert client.post(f"/api/tasks/{first}/reject", headers=TOKEN, json={}).status_code == 200
    fresh = ask(client, key)                                                              # 닫힌 요청의 짝이 아니다 - 새 요청이다
    assert fresh.status_code == 200 and fresh.json()["requestId"] not in (first, other_thread.json()["requestId"])


# ── 거절 · 철회 · 만료 ───────────────────────────────────────────────────────
def test_a_rejected_request_reads_rejected_with_the_persons_note(client, key, hub):
    request_id = ask(client, key).json()["requestId"]
    rejected = client.post(f"/api/tasks/{request_id}/reject", headers=TOKEN, json={"comment": "Not this week"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    got = status_of(client, key, request_id).json()
    assert got == {"requestId": request_id, "teamId": TEAM, "squadId": TEAM, "status": "rejected", "runId": None,
                   "reason": "A person rejected this run request. Their note: Not this week"}
    assert approve(client, request_id, session(client)).status_code == 409 and hub.started == []      # 거절된 요청은 다시 승인되지 않는다

    # 거절 메모 안의 비밀은 run-requests 상세와 runs 목록 모두에서 가려진다
    fake_secret = "sk-proj-" + "secret1234567890abcdefghij12345"
    req_secret = ask(client, key, query="Check deployment key").json()["requestId"]
    assert client.post(f"/api/tasks/{req_secret}/reject", headers=TOKEN,
                       json={"comment": f"Rotate {fake_secret} first"}).status_code == 200
    detail = status_of(client, key, req_secret).json()
    assert detail["status"] == "rejected" and fake_secret not in detail["reason"] and "Rotate " in detail["reason"]
    listed = client.get(engine_url("runs"), headers=with_key(key), params=caller()).json()["requests"]
    listed_row = next(r for r in listed if r["requestId"] == req_secret)
    assert fake_secret not in listed_row["reason"] and "Rotate " in listed_row["reason"]


def test_a_withdrawn_request_reads_rejected_and_an_unanswered_one_expires(client, key, hub):
    withdrawn = ask(client, key).json()["requestId"]
    assert client.post(f"/api/tasks/{withdrawn}/stop", headers=TOKEN).json()["action"] == "withdrawn"
    assert status_of(client, key, withdrawn).json()["status"] == "rejected"
    assert status_of(client, key, withdrawn).json()["reason"] == "A person withdrew this run request."
    waiting = ask(client, key, query="Review it again").json()["requestId"]
    hub.clock.advance(hours=25)
    expired = status_of(client, key, waiting).json()
    assert expired["status"] == "expired" and expired["runId"] is None and expired["reason"].startswith("Nobody approved this run request within 24 hours")
    assert tasks.read_task(waiting)["approval"]["reason"] == "expired"


# ── 남의 것 · 다른 길의 것은 404 ─────────────────────────────────────────────
def test_requests_and_runs_of_another_agent_or_another_path_are_404(client, key, hub):
    request_id = ask(client, key).json()["requestId"]
    assert approve(client, request_id, session(client)).status_code == 200
    run_id = hub.started[0]["run_id"]
    other = {"agent": "basic:codex"}
    for response in (status_of(client, key, request_id, **other), run_of(client, key, run_id, **other)):
        assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"
    refused = client.post(engine_url(f"runs/{run_id}/cancel"), headers=with_key(key), json={"threadId": THREAD, "agentId": "basic:codex"})
    assert refused.status_code == 404 and hub.manager.handles[run_id].runner.stops == 0
    # 같은 에이전트의 다른 스레드는 읽는다 - 요청자는 에이전트다(스레드는 기록이다)
    assert status_of(client, key, request_id, thread="t-2").json()["status"] == "approved"
    # 사람이 시작한 run · 엔진 요청이 아닌 Task · 꼴이 틀린 id 는 없는 것과 같다
    write_run(hub.root, "people0run01", status="completed", final_output="Not yours", node_executions=[])
    for path in ("runs/people0run01", "runs/" + "x" * 70, f"run-requests/task_{'0' * 32}", "run-requests/not-a-task"):
        missing = client.get(engine_url(path), headers=with_key(key), params=caller())
        assert missing.status_code == 404, (path, missing.text)


# ── 멈춤 ─────────────────────────────────────────────────────────────────
def test_cancel_stops_the_running_run_and_answers_with_its_status_word(client, key, hub):
    request_id = ask(client, key).json()["requestId"]
    assert approve(client, request_id, session(client)).status_code == 200
    run_id = hub.started[0]["run_id"]
    stopped = client.post(engine_url(f"runs/{run_id}/cancel"), headers=with_key(key), json={"threadId": THREAD, "agentId": BASIC})
    assert stopped.status_code == 200, stopped.text
    assert stopped.json() == {"ok": True, "status": "stopped"}
    assert hub.manager.handles[run_id].runner.stops == 1
    assert run_of(client, key, run_id).json()["status"] == "stopped"
    assert tasks.read_task(request_id)["status"] == "stopped"
    again = client.post(engine_url(f"runs/{run_id}/cancel"), headers=with_key(key), json={"threadId": THREAD, "agentId": BASIC})
    assert again.json() == {"ok": True, "status": "stopped"} and hub.manager.handles[run_id].runner.stops == 1      # 끝난 run 은 다시 멈추지 않는다
    rows = [row for row in audit_rows(hub.root, "run_stop_requested") if row.get("run_id") == run_id]
    assert len(rows) == 1 and rows[0]["actor"] == {"type": "connection", "id": CONN}


# ── 문: 능력 · 루프백 · 열쇠 ─────────────────────────────────────────────────
def test_a_missing_or_foreign_key_a_token_or_a_switched_off_capability_never_reaches_the_team_routes(client, key, hub):
    routes = (("GET", engine_url("teams"), None), ("POST", engine_url(f"teams/{TEAM}/run-requests"), {"threadId": THREAD, "agentId": BASIC, "query": "x"}),
              ("GET", engine_url(f"run-requests/task_{'0' * 32}"), None), ("GET", engine_url("runs/run-x"), None),
              ("POST", engine_url("runs/run-x/cancel"), {"threadId": THREAD, "agentId": BASIC}))
    tasks.put_connection("other-engine", {"kind": "local", "service": "other", "can": {"chat_engine": True, "delegate": False}, "allow": {}})
    other = connection_keys.issue("other-engine")["key"]
    for method, url, body in routes:
        assert client.request(method, url, json=body).status_code == 401, url
        foreign = client.request(method, url, headers=with_key(other), json=body)
        assert foreign.status_code == 403 and foreign.json() == {"detail": connection_keys.WRONG_CONNECTION}, url
        for headers in (TOKEN, session(client)):
            refused = client.request(method, url, headers=headers, json=body)
            assert refused.status_code == 403 and refused.json()["error"]["code"] == "connection_key_required", url
    conn = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {**{k: conn[k] for k in ("kind", "service", "allow")}, "can": {**conn["can"], "chat_engine": False}})
    for method, url, body in routes:
        off = client.request(method, url, headers=with_key(key), json=body)
        assert off.status_code == 403 and off.json() == {"detail": connection_keys.NOT_ENABLED}, url
    assert tasks.list_tasks(connection=CONN) == [] and hub.started == []


def test_a_request_from_another_computer_or_through_a_proxy_is_refused_even_with_the_key(hub, key):
    remote = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("10.0.0.5", 50000))
    for response in (remote.get(engine_url("teams"), headers=with_key(key)),
                     TestClient(create_app(), **LOCAL).post(engine_url(f"teams/{TEAM}/run-requests"),
                                                            headers={**with_key(key), "X-Forwarded-For": "100.101.102.103"},
                                                            json={"threadId": THREAD, "agentId": BASIC, "query": "x"})):
        assert response.status_code == 403 and response.json()["error"]["code"] == "loopback_only", response.text
    assert tasks.list_tasks(connection=CONN) == []


def test_the_person_switching_the_capability_off_stops_a_waiting_request_from_being_approved(client, key, hub):
    request_id = ask(client, key).json()["requestId"]
    conn = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {**{k: conn[k] for k in ("kind", "service", "allow")}, "can": {**conn["can"], "chat_engine": False}})
    refused = approve(client, request_id, session(client))
    assert refused.status_code == 409 and hub.started == []
    allow()                                                                              # 팀을 허락 목록에서 빼도 마찬가지다
    conn = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {**{k: conn[k] for k in ("kind", "service", "allow")}, "can": {**conn["can"], "chat_engine": True}})
    assert approve(client, request_id, session(client)).status_code == 403 and hub.started == []


def test_the_person_cannot_approve_a_request_from_an_agent_that_can_no_longer_ask(client, key, hub):
    """승인은 요청을 낸 에이전트를 다시 잰다(D657) - 요청 뒤에 사람이 그 에이전트의 Use in chat 을 끄거나 권한 상한을 낮췄으면 승인하지 않고 까닭을 말한다.
    요청은 기다린 채다 - 사람이 거절하거나, 고친 뒤 다시 승인한다(연결의 상한 · 허락 목록 · 팀 판은 그 전의 검사들이 이미 잰다)."""
    custom("reviewer", name="Code reviewer")
    chat_engine.write_setting("reviewer", enabled=True, ceiling="edits")
    allow(TEAM, max_permission="edits")
    request_id = ask(client, key, agent="reviewer", permission="edits").json()["requestId"]

    chat_engine.write_setting("reviewer", enabled=False)
    off = approve(client, request_id, session(client))
    assert off.status_code == 409, off.text
    assert off.json()["detail"] == ("Code reviewer asked for this run but can't ask for it now: Turn on Use in chat for this agent in Agent Hub to use "
                                    "it in chat. Reject the request, or fix that and approve it again.")
    chat_engine.write_setting("reviewer", enabled=True, ceiling="plan")
    lowered = approve(client, request_id, session(client))
    assert lowered.status_code == 409 and lowered.json()["detail"] == (
        "Code reviewer asked for this run but can't ask for it now: Code reviewer may ask for team runs with at most plan permission. "
        "Reject the request, or fix that and approve it again.")
    assert hub.started == [] and tasks.read_task(request_id)["status"] == "requested"

    chat_engine.write_setting("reviewer", ceiling="edits")
    approved = approve(client, request_id, session(client))
    assert approved.status_code == 200, approved.text
    assert len(hub.started) == 1 and hub.started[0]["permission"] == "edits"


def test_a_request_from_an_agent_that_is_gone_cannot_be_approved(client, key, hub):
    custom("reviewer", name="Code reviewer")
    chat_engine.write_setting("reviewer", enabled=True)
    request_id = ask(client, key, agent="reviewer").json()["requestId"]
    basic = ask(client, key, query="Review it as Claude").json()["requestId"]               # 기본 에이전트의 요청은 잴 에이전트가 없다 - 그대로 승인된다
    roster.delete_agent("reviewer")
    gone = approve(client, request_id, session(client))
    assert gone.status_code == 409 and gone.json()["detail"] == (
        "The chat agent that asked for this run is gone from Nabla, so the request can't be approved. Reject it instead.")
    assert hub.started == []
    assert approve(client, basic, session(client)).status_code == 200 and len(hub.started) == 1


# ── 권한: 에이전트 상한 · 연결 상한 · 팀 정책 · full ─────────────────────────
def test_permission_above_the_agents_ceiling_the_connection_or_the_team_policy_is_refused(client, key, hub):
    custom("planner", name="Planner")
    chat_engine.write_setting("planner", enabled=True, ceiling="plan")
    allow(TEAM, "read-only-team", max_permission="edits")
    save_team("read-only-team", policy={"permission": "research"})
    cases = [
        ({"agent": "planner", "permission": "edits"}, 403, "permission_above_ceiling"),
        ({"agent": "planner", "permission": "research"}, 403, "permission_above_ceiling"),      # research 는 plan 보다 넓다
        ({"permission": "full"}, 403, "permission_not_allowed"),
        ({"permission": "admin"}, 400, "invalid_request"),
    ]
    for more, status, code in cases:
        refused = ask(client, key, **more)
        assert refused.status_code == status and refused.json()["error"]["code"] == code, (more, refused.text)
        assert refused.json()["detail"] == refused.json()["error"]["message"]
    team_refused = ask(client, key, "read-only-team", permission="edits")
    assert team_refused.status_code == 403 and team_refused.json()["error"]["code"] == "permission_above_team"
    assert team_refused.json()["error"]["hint"] == "Ask for research or less"
    allow(TEAM, max_permission="plan")
    connection_refused = ask(client, key, permission="edits")
    assert connection_refused.status_code == 403 and connection_refused.json()["error"]["code"] == "permission_above_connection"
    assert tasks.list_tasks(connection=CONN) == []
    # 안의 권한은 그대로 된다 - 에이전트 상한 plan 의 plan, 연결이 edits 를 허락한 research
    assert ask(client, key, agent="planner", permission="plan").status_code == 200
    allow(TEAM, "read-only-team", max_permission="edits")
    research = ask(client, key, "read-only-team", permission="research")
    assert research.status_code == 200, research.text
    stored = tasks.read_task(research.json()["requestId"])
    assert stored["permission"] == "research"
    view = client.get(f"/api/tasks/{stored['id']}", headers=TOKEN).json()["run_request_view"]
    assert view["nodes"][0]["permission"] == "research"                                   # 승인 카드가 실제보다 좁게 말하지 않는다


def test_a_refused_or_unknown_agent_cannot_ask_or_read(client, key):
    custom("dormant", name="Dormant")                                                      # Use in chat 이 꺼져 있다
    refused = ask(client, key, agent="dormant")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "disabled"
    unknown = ask(client, key, agent="nobody")
    assert unknown.status_code == 403 and unknown.json()["error"]["code"] == "unknown_agent"
    posing = ask(client, key, agent="basic:nabla-dormant")                                  # 특화 에이전트의 instance 는 기본 호출자를 내세우지 못한다
    assert posing.status_code == 403 and posing.json()["error"]["code"] == "unknown_agent"
    for bad in ({"agentId": None}, {"threadId": "a b"}, {"extra": 1}, {"query": "  "}):
        body = {"threadId": THREAD, "agentId": BASIC, "query": "Review", **bad}
        got = client.post(engine_url(f"teams/{TEAM}/run-requests"), headers=with_key(key), json=body)
        assert got.status_code == 400 and got.json()["error"]["code"] == "invalid_request", (bad, got.text)
    assert tasks.list_tasks(connection=CONN) == []


# ── 폴더 ─────────────────────────────────────────────────────────────────
def test_the_thread_folder_becomes_the_connections_workspace_alias_and_a_folder_outside_is_refused(client, key, hub, tmp_path):
    repo = git_repo(tmp_path / "work" / "app")
    (tmp_path / "elsewhere").mkdir()
    save_team(policy={"workspace": "optional"})
    allow(TEAM, roots=({"name": "work", "path": str(tmp_path / "work")},))
    asked = ask(client, key, workspace=str(repo))
    assert asked.status_code == 200, asked.text
    stored = tasks.read_task(asked.json()["requestId"])
    assert stored["workspace_ref"] == "work/app" and Path(stored["workspace"]) == repo.resolve()
    outside = ask(client, key, workspace=str(tmp_path / "elsewhere"), query="Elsewhere")
    assert outside.status_code == 403 and outside.json()["error"]["code"] == "workspace_not_allowed"
    relative = ask(client, key, workspace="work/app", query="Relative")
    assert relative.status_code == 400 and relative.json()["error"]["code"] == "invalid_request"
    save_team(policy={})                                                                  # 폴더를 쓰지 않는 팀 - 엔진에 맞는 문장으로 말한다
    unused = ask(client, key, workspace=str(repo), query="No folder")
    assert unused.status_code == 400 and unused.json()["error"]["code"] == "workspace_not_used"
    assert approve(client, stored["id"], session(client)).status_code == 409               # 승인 전에 팀이 바뀌었다 - 그 판의 승인만 있다
    assert hub.started == []


# ── 대기 상한 ────────────────────────────────────────────────────────────
def test_a_full_inbox_slot_count_is_shared_by_every_engine_thread(client, key):
    for n in range(3):
        assert ask(client, key, query=f"Review part {n}").status_code == 200
    full = ask(client, key, query="One more")
    assert full.status_code == 429 and full.json()["error"]["code"] == "rate_limited"


# ── 진짜 run 하나(MockAdapter) ─────────────────────────────────────────────────
@pytest.fixture
def live(tmp_path, monkeypatch):
    """tmp 뿌리의 진짜 앱(MockAdapter) - 수명(lifespan) 안에서 run 이 앱의 루프로 끝까지 돈다. 모델 · CLI · 진짜 TUI 는 뜨지 않는다(TUI 는 막아 둔다)."""
    import backend.executor.team_runner as runner_module
    from backend.executor.adapters.mock import MockAdapter
    from _surface_helpers import make_surface_app

    def refuse(*args, **kwargs):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(runner_module, "PtySession", refuse)
    app = make_surface_app(tmp_path, monkeypatch, adapter_cls=MockAdapter, headless_default=True)
    with TestClient(app, **LOCAL) as c:
        yield SimpleNamespace(client=c, root=tmp_path)


@needs_seed_roster
def test_an_approved_request_runs_the_team_on_the_mock_runner_and_reads_ok(live):
    from backend import runs_api

    client = live.client
    key = engine_connection()
    team = runs_api._agent_solo_structure("codex", roster.get_agent("codex"))
    team["meta"].update(id=TEAM, name="Review team")
    storage.save_structure(team)
    allow(TEAM)
    request_id = ask(client, key).json()["requestId"]
    approved = approve(client, request_id, session(client))
    assert approved.status_code == 200, approved.text
    run_id = status_of(client, key, request_id).json()["runId"]
    assert run_id
    deadline = time.monotonic() + 60
    got = run_of(client, key, run_id).json()
    while got["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.2)
        got = run_of(client, key, run_id).json()
    assert got["status"] == "ok", got
    assert got["runId"] == run_id and got["teamId"] == TEAM and got["nodes"] and all(node["status"] == "ok" for node in got["nodes"])
    assert got["output"] and len(got["output"]) <= 8000 and got["finishedAt"] and got["problems"] == []
    assert tasks.read_task(request_id)["status"] == "completed"


def test_a_swarm_teams_run_tells_its_pieces_and_only_counts_when_not_shared(client, key, hub):
    """스웜(D765) 팀의 run - 요청한 에이전트가 조각마다의 상태를 읽는다. 사람이 결과 공유를 껐으면 조율자와 일꾼이 쓴 글(제목 · 까닭)은 가고 셈만 남는다."""
    from backend import swarm

    def record(run_id):
        folder = hub.root / "runs" / "2026-11-16" / f"run_{run_id}"
        path = swarm.record_path(folder, "coordinator", 1)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"node": "coordinator", "iteration": 1, "phase": "working", "round": 2, "paused": False,
                                    "counts": {"done": 1, "running": 1, "total": 2}, "seats": [{"id": "w", "agent_name": "Codex"}],
                                    "items": [{"id": "api", "title": "API", "state": "done", "order": 0, "worker": "w", "attempts": []},
                                              {"id": "ui", "title": "Secret screen", "state": "running", "order": 1, "worker": "w", "attempts": []}]}),
                        encoding="utf-8")

    first = ask(client, key).json()["requestId"]
    assert approve(client, first, session(client), share_result=True).status_code == 200
    run_id = hub.started[0]["run_id"]
    assert "swarms" not in run_of(client, key, run_id).json()
    record(run_id)
    [doc] = run_of(client, key, run_id).json()["swarms"]
    assert doc["phase"] == "working" and doc["round"] == 2 and doc["counts"]["done"] == 1
    assert [(p["id"], p["title"], p["state"], p["worker"]) for p in doc["pieces"]] == [("ui", "Secret screen", "running", "Codex"), ("api", "API", "done", "Codex")]

    second = ask(client, key, query="Another one").json()["requestId"]
    assert approve(client, second, session(client), share_result=False).status_code == 200
    quiet = hub.started[1]["run_id"]
    record(quiet)
    got = run_of(client, key, quiet).json()
    assert got["swarms"] == [{"node": "coordinator", "phase": "working", "round": 2, "paused": False, "counts": {"done": 1, "running": 1, "total": 2}}]
    assert "Secret" not in json.dumps(got) and "Secret" not in client.get(f"/api/tasks/{second}", headers=TOKEN).text


def test_a_swarms_own_calls_stay_out_of_the_node_rows_and_problems():
    """조각이 수백이면 그 호출이 노드 줄과 까닭을 다 채운다 - 진척은 `swarms` 가 말하고, 스웜이 아닌 노드와 스웜 노드 자신의 끝은 그대로 남는다."""
    from backend import chat_engine_teams as teams

    doc = {"node": "lead", "phase": "done", "round": 1, "counts": {"done": 119, "failed": 1, "total": 120}, "seats": [{"id": "w", "agent_name": "Codex"}],
           "items": [{"id": f"p{n}", "title": f"Piece {n}", "state": "failed" if n == 7 else "done", "order": n, "worker": "w", "attempts": [],
                      **({"reason": "The build broke", "parent": "p3"} if n == 7 else {"parts": ["p7"]} if n == 3 else {})} for n in range(120)]}
    task = {"id": "t", "assignee": {"team_id": TEAM}, "share_result": True, "runs": []}
    calls = {**{f"w#p{n}": {"state": "running"} for n in range(120)}, "lead#plan": {"state": "done"}}
    live = teams.run_view(task, "r", live={"scan": {"state": "done"}, "lead": {"state": "running"}, "scan#1": {"state": "done"}, **calls}, swarms=[doc])
    assert [n["id"] for n in live["nodes"]] == ["scan", "lead", "scan#1"]
    row = live["swarms"][0]
    assert row["pieces"][0] == {"id": "p7", "title": "Piece 7", "state": "failed", "worker": "Codex", "partOf": "p3", "reason": "The build broke"}
    assert [(p["id"], p["parts"]) for p in row["pieces"] if "parts" in p] == [("p3", 1)]
    assert len(row["pieces"]) + row["piecesNotShown"] == 120 and "pieces_not_shown" not in row

    ran = [{"node": "w#p7", "status": "failed", "error": "The build broke"}, {"node": "lead#plan", "status": "ok"}, {"node": "scan", "status": "ok"},
           {"node": "lead", "status": "failed", "error": "The swarm gave up"}]
    done = teams.run_view(task, "r", doc={"status": "failed", "node_executions": ran}, swarms=[doc])
    assert done["nodes"] == [{"id": "scan", "status": "ok"}, {"id": "lead", "status": "failed"}] and done["problems"] == ["Node lead failed: The swarm gave up"]
    assert teams.run_view(task, "r", doc={"status": "failed", "node_executions": ran})["problems"][0] == "Node w#p7 failed: The build broke"

"""엔진의 턴 사용량 보고(포크 계약 4.3b, D671)와 Usage 화면의 한 벌 - 진짜 앱(`create_app()`)의 미들웨어 · 열쇠 허용표 · 처리기를 지난다.

`POST /api/connections/{id}/engine/usage` 는 엔진 연결의 열쇠만 받고, 한 턴(`providerTurnId`)을 한 번만 적는다(두 번째는 `recorded: false`, 오류가 아니다).
보고는 관측이지 입구가 아니다 - 비용 문의 판정 줄(`engine.admission`)을 남기지 않는다. `GET /api/usage/summary` 는 주인의 읽기다. 실제 엔진 · 모델은 뜨지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import audit, chat_engine, connection_keys, engine_threads, engine_usage, tasks
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _chat_engine_world import engine_connection, world

pytestmark = pytest.mark.no_api_auth

CONN = chat_engine.CONNECTION_ID
LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
THREAD = "645a16f7-8041-4811-a71a-737bc359317d"
REPORT = {"threadId": THREAD, "runId": f"run:thread:{THREAD}:ordinal:2", "attemptId": None, "providerTurnId": "provider-turn:synthetic-1",
          "status": "completed", "startedAt": "2026-11-19T10:00:00.000Z", "completedAt": "2026-11-19T10:00:41.000Z",
          "instanceId": "claudeAgent", "driver": "claudeAgent", "agentId": None, "model": "claude-sonnet-5-5",
          "turnTokenUsage": {"inputTokens": 41230, "outputTokens": 812, "cachedInputTokens": 39800, "cacheCreationTokens": 1200,
                             "reasoningTokens": None, "usageStatus": "complete", "models": ["claude-sonnet-5-5"], "hasSubagents": True,
                             "otherUsage": {"inputTokens": 52100, "outputTokens": 1430}},
          "workspacePath": "C:\\work\\web-app", "subagent": False, "parentThreadId": None}


@pytest.fixture
def root(tmp_path, monkeypatch):
    engine_usage._reset_for_tests()
    yield world(tmp_path, monkeypatch)
    engine_usage._reset_for_tests()


@pytest.fixture
def client(root):
    return TestClient(create_app(), **LOCAL)


def url() -> str:
    return f"/api/connections/{CONN}/engine/usage"


def rows(root, kind: str) -> list[dict]:
    audit.flush()
    out = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        out += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("kind") == kind]
    return out


def test_a_turn_is_recorded_once_as_an_engine_usage_sample(client, root):
    key = engine_connection()
    first = client.post(url(), headers={connection_keys.HEADER: key}, json={**REPORT, "aFieldNablaDoesNotKnow": 1})
    assert first.status_code == 200 and first.json() == {"recorded": True}, first.text
    again = client.post(url(), headers={connection_keys.HEADER: key}, json=REPORT)
    assert again.status_code == 200 and again.json() == {"recorded": False}
    samples = [r for r in rows(root, "usage.sample") if r["payload"].get("transport") == "engine"]
    assert len(samples) == 1
    payload = samples[0]["payload"]
    assert payload["tokens_total"] == 41230 + 812 + 52100 + 1430          # 주 에이전트 + otherUsage(계약 4.3b)
    assert (payload["thread_id"], payload["instance"], payload["status"]) == (THREAD, "claudeAgent", "completed")
    assert samples[0]["turn"] == 2 and samples[0]["session_id"] == "chat:" + THREAD
    assert "C:\\work" not in json.dumps(samples[0])                       # 폴더 경로는 원장에 적지 않는다
    assert rows(root, chat_engine.ENGINE_ADMISSION) == []                 # 비용 문을 지나지 않는다
    calls = [json.loads(r["detail"]) for r in rows(root, chat_engine.ENGINE_CALL)]
    assert [c["route"] for c in calls] == ["usage", "usage"] and all(c["ok"] for c in calls)


@pytest.mark.parametrize("change", [
    {"providerTurnId": None}, {"status": "running"}, {"threadId": "../x"}, {"turnTokenUsage": None},
    {"turnTokenUsage": {**REPORT["turnTokenUsage"], "inputTokens": -1}},
    {"turnTokenUsage": {**REPORT["turnTokenUsage"], "usageStatus": "done"}},
    {"turnTokenUsage": {**REPORT["turnTokenUsage"], "hasSubagents": "yes"}},
    {"agentId": "Not An Id"}, {"startedAt": "yesterday"},
])
def test_a_body_of_another_shape_is_400_invalid_request_and_records_nothing(client, root, change):
    key = engine_connection()
    refused = client.post(url(), headers={connection_keys.HEADER: key}, json={**REPORT, **change})
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_request", refused.text
    assert [r for r in rows(root, "usage.sample") if r["payload"].get("transport") == "engine"] == []


def test_only_the_engine_connections_key_may_report(client, root):
    engine_connection()
    assert client.post(url(), json=REPORT).status_code == 401
    refused = client.post(url(), headers=TOKEN, json=REPORT)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "connection_key_required"
    tasks.put_connection("other-engine", {"kind": "local", "service": "other", "can": {"chat_engine": True, "delegate": False}, "allow": {}})
    other = connection_keys.issue("other-engine")["key"]
    assert client.post(url(), headers={connection_keys.HEADER: other}, json=REPORT).status_code == 403


def test_only_a_recorded_turn_tells_the_open_rooms(client, root, monkeypatch):
    """차례가 끝났다는 알림(D766 의 방이 듣는다)은 적은 보고에서만 나간다 - 거절한 요청은 아무도 깨우지 못하고, 듣는 쪽의 실패는 보고를 깨지 않는다."""
    told = []

    def listener():
        told.append(1)
        raise RuntimeError("a listener that fails")

    monkeypatch.setattr(engine_threads, "_TURN_LISTENERS", [listener])
    key = engine_connection()
    assert client.post(url(), json=REPORT).status_code == 401
    assert client.post(url(), headers=TOKEN, json=REPORT).status_code == 403
    assert client.post(url(), headers={connection_keys.HEADER: key}, json={**REPORT, "status": "running"}).status_code == 400
    assert told == []
    assert client.post(url(), headers={connection_keys.HEADER: key}, json=REPORT).json() == {"recorded": True}
    assert told == [1]
    assert client.post(url(), headers={connection_keys.HEADER: key}, json=REPORT).json() == {"recorded": False}
    assert told == [1]


def test_a_connection_without_the_chat_engine_capability_cannot_report(client):
    key = engine_connection(on=False)
    assert client.post(url(), headers={connection_keys.HEADER: key}, json=REPORT).status_code == 403


def test_the_summary_shows_the_chat_turn_and_refuses_an_unknown_period(client, root):
    before = client.get("/api/usage/summary", params={"period": "7d"}, headers=TOKEN)
    assert before.status_code == 200 and before.json()["engine"]["reporting"] is False
    key = engine_connection()
    report = {**REPORT, "startedAt": None, "completedAt": None}           # 시각이 없는 턴은 원장에 적힌 날로 센다
    assert client.post(url(), headers={connection_keys.HEADER: key}, json=report).json() == {"recorded": True}
    got = client.get("/api/usage/summary", params={"period": "today"}, headers=TOKEN)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["engine"]["reporting"] is True and body["totals"]["chat_turns"] == 1
    assert [r["name"] for r in body["breakdown"]["agent"]] == ["Claude"]
    assert client.get("/api/usage/summary", params={"period": "all"}, headers=TOKEN).status_code == 422


# ── 보고된 폴더는 등록된 폴더와 글로만 견준다 · 연결마다 가른다(D671 검토 3) ──────────────────────
def _git(path, *args: str) -> None:
    import subprocess

    done = subprocess.run(["git", "-C", str(path), "-c", "core.fsmonitor=false", *args], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr


@pytest.fixture
def project(tmp_path, root, monkeypatch):
    from backend import projects

    git_config = tmp_path / "gitconfig"
    git_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(git_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    repo = tmp_path / "web-app"
    repo.mkdir()
    _git(repo, "init", "--initial-branch", "main")
    _git(repo, "-c", "user.name=Usage test", "-c", "user.email=usage@example.test", "-c", "commit.gpgsign=false",
         "commit", "--allow-empty", "-m", "Initial")
    return projects.add_project(repo)


@pytest.fixture
def no_lookups(monkeypatch):
    """보고된 폴더로 git 을 띄우거나 그 폴더의 `.git` 을 보는 길 - 불리면 적는다(시험이 비어 있음을 잰다)."""
    from backend import projects

    asked: list[str] = []
    monkeypatch.setattr(projects, "key_for_path", lambda path: asked.append(f"key_for_path:{path}"))
    monkeypatch.setattr(projects, "_inside_git_tree", lambda path: asked.append(f"inside:{path}") or False)
    return asked


def _reported(root) -> list[dict]:
    return [r for r in rows(root, "usage.sample") if r["payload"].get("transport") == "engine"]


@pytest.mark.parametrize("path", [r"\\fileserver\share\web-app", "//fileserver/share/web-app", r"\\?\C:\work\web-app",
                                  r"\\.\PhysicalDrive0", r"\??\C:\work", r"relative\web-app", r"C:\work\web-app:stream"])
def test_a_unc_device_or_relative_path_is_never_looked_up_and_has_no_project(client, root, project, no_lookups, path):
    key = engine_connection()
    answer = client.post(url(), headers={connection_keys.HEADER: key},
                         json={**REPORT, "providerTurnId": "provider-turn:synthetic-unc", "workspacePath": path})
    assert answer.status_code == 200 and answer.json() == {"recorded": True}, answer.text
    assert no_lookups == []                                               # git 도 `.git` 보기도 없다
    (row,) = _reported(root)
    assert "project_id" not in row["payload"] and row.get("project_key") is None


def test_a_registered_folder_and_its_subfolders_are_found_by_their_string_alone(client, root, project, no_lookups):
    key = engine_connection()
    clone = project["clones"][0]["path"]
    spelled = [clone.replace("\\", "/").upper() if clone[1:2] == ":" else clone, clone + r"\src\..\packages\api", clone + "/"]
    for n, folder in enumerate(spelled):
        answer = client.post(url(), headers={connection_keys.HEADER: key},
                             json={**REPORT, "providerTurnId": f"provider-turn:synthetic-found-{n}", "workspacePath": folder})
        assert answer.json() == {"recorded": True}, answer.text
    elsewhere = str(Path(clone).parent / "web-app-old")                   # 이름의 앞이 같은 다른 폴더는 그 프로젝트가 아니다
    assert client.post(url(), headers={connection_keys.HEADER: key},
                       json={**REPORT, "providerTurnId": "provider-turn:synthetic-elsewhere", "workspacePath": elsewhere}).json() == {"recorded": True}
    assert no_lookups == []
    found = [r["payload"].get("project_id") for r in _reported(root)]
    assert found == [project["project_id"]] * 3 + [None]


def test_a_second_engine_connection_reports_on_its_own_route_and_usage_tells_the_two_apart(client, root):
    key = engine_connection()
    tasks.put_connection("second-engine", {"kind": "local", "service": "other", "can": {"chat_engine": True, "delegate": False}, "allow": {}})
    other = connection_keys.issue("second-engine")["key"]
    mine = {**REPORT, "startedAt": None, "completedAt": None}
    assert client.post(url(), headers={connection_keys.HEADER: key}, json=mine).json() == {"recorded": True}
    theirs = client.post("/api/connections/second-engine/engine/usage", headers={connection_keys.HEADER: other},
                         json={**mine, "providerTurnId": "provider-turn:synthetic-second"})
    assert theirs.status_code == 200 and theirs.json() == {"recorded": True}, theirs.text
    assert sorted(r.get("connection") for r in _reported(root)) == [CONN, "second-engine"]
    body = client.get("/api/usage/summary", params={"period": "today"}, headers=TOKEN).json()
    agents = {r["name"]: r for r in body["breakdown"]["agent"]}
    assert set(agents) == {"Claude", "Claude (second-engine)"} and agents["Claude (second-engine)"]["connection"] == "second-engine"
    assert body["totals"]["chat_turns"] == 2


def test_ledger_append_failure_returns_503_without_blocking_retry_and_success_is_on_disk_immediately(client, root, monkeypatch):
    """원장 append 가 실패하면 503 `not_recorded` 를 돌려주고 `_seen` 에 넣지 않아 재전송이 성공하며, 성공 응답 시점에는 flush 없이도 디스크에 행이 있다."""
    from backend import atomic_io

    key = engine_connection()
    real_append = atomic_io.append_jsonl
    fail_once = [True]

    def flaky_append(path, obj, **kw):
        if fail_once[0]:
            raise OSError("disk full")
        return real_append(path, obj, **kw)

    monkeypatch.setattr(atomic_io, "append_jsonl", flaky_append)
    failed = client.post(url(), headers={connection_keys.HEADER: key}, json=REPORT)
    assert failed.status_code == 503 and failed.json()["error"]["code"] == "not_recorded", failed.text
    assert [r for r in rows(root, "usage.sample") if r["payload"].get("transport") == "engine"] == []

    fail_once[0] = False
    retried = client.post(url(), headers={connection_keys.HEADER: key}, json=REPORT)
    assert retried.status_code == 200 and retried.json() == {"recorded": True}, retried.text
    # audit.flush() 를 부르기 전에도 이미 디스크 원장에 기록돼 있다
    on_disk = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        on_disk += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines())
                    if row.get("kind") == "usage.sample" and row.get("payload", {}).get("transport") == "engine"]
    assert len(on_disk) == 1
    again = client.post(url(), headers={connection_keys.HEADER: key}, json=REPORT)
    assert again.status_code == 200 and again.json() == {"recorded": False}


def test_a_delegated_thread_and_delegated_parent_are_recorded_once_as_hashed_atoms(client, root):
    """맡긴 스레드 id(`:` · `%` 포함 100자+)는 원장의 `_PAYLOAD_IDS` 규칙에 맞게 `_atom(...)`(`h-<40 hex>`)으로 적고,
    중첩 위임의 부모 id 도 같은 꼴로 보존된다. 같은 턴을 두 번 보내면 한 번만 적힌다."""
    key = engine_connection()
    parent_delegated = "thread:delegated-task:command%3Amcp%3A11111111-2222-3333-4444-555555555555%3Adelegate-task%3Alead-helper"
    child_delegated = "thread:delegated-task:command%3Amcp%3A66666666-7777-8888-9999-aaaaaaaaaaaa%3Adelegate-task%3Agemini-coder"
    run_id = f"run:thread:{child_delegated}:ordinal:3"
    attempt_id = f"run-attempt:run:run%3Athread%3A{child_delegated}%3Aordinal%3A3:attempt:1"
    body = {
        **REPORT,
        "threadId": child_delegated,
        "parentThreadId": parent_delegated,
        "runId": run_id,
        "attemptId": attempt_id,
        "providerTurnId": "provider-turn:synthetic-delegated-1",
        "instanceId": "nabla-gemini_coder",
        "driver": "antigravity",
        "agentId": "gemini_coder",
        "subagent": True,
    }
    first = client.post(url(), headers={connection_keys.HEADER: key}, json=body)
    assert first.status_code == 200 and first.json() == {"recorded": True}, first.text
    again = client.post(url(), headers={connection_keys.HEADER: key}, json=body)
    assert again.status_code == 200 and again.json() == {"recorded": False}, again.text
    samples = _reported(root)
    assert len(samples) == 1
    row = samples[0]
    payload = row["payload"]
    child_atom = engine_usage._atom(child_delegated)
    parent_atom = engine_usage._atom(parent_delegated)
    assert child_atom.startswith("h-") and len(child_atom) == 42
    assert parent_atom.startswith("h-") and len(parent_atom) == 42
    assert row["session_id"] == f"chat:{child_atom}"
    assert row["turn"] == 3
    assert payload["thread_id"] == child_atom
    assert payload["parent_thread_id"] == parent_atom
    assert row["agent_id"] == "gemini_coder"
    assert payload["subagent"] is True

    # 보통 UUID 부모를 둔 맡긴 스레드는 부모 id 를 그대로 적는다
    direct_child = {
        **body,
        "threadId": parent_delegated,
        "parentThreadId": THREAD,
        "providerTurnId": "provider-turn:synthetic-delegated-2",
    }
    second = client.post(url(), headers={connection_keys.HEADER: key}, json=direct_child)
    assert second.status_code == 200 and second.json() == {"recorded": True}, second.text
    recorded = _reported(root)[-1]
    assert recorded["payload"]["thread_id"] == parent_atom
    assert recorded["payload"]["parent_thread_id"] == THREAD


def test_admitted_effort_is_recorded_before_long_ids_and_yielded_by_iter_turns(client, root):
    """비용 문(`admit`)이 받은 effort 는 사용량 행의 `payload.effort` 에 긴 id 앞에 적히고, `iter_turns` 가 effort · status · seconds 를 함께 낸다."""
    key = engine_connection()
    admit = client.post(
        f"/api/connections/{CONN}/engine/admit",
        headers={connection_keys.HEADER: key},
        json={
            "phase": "turn.start",
            "transport": "cli",
            "threadId": THREAD,
            "runId": REPORT["runId"],
            "attemptId": "attempt-effort-1",
            "instanceId": "claudeAgent",
            "driver": "claudeAgent",
            "model": "claude-sonnet-5-5",
            "effort": "xhigh",
        },
    )
    assert admit.status_code == 200 and admit.json().get("decision") == "allow", admit.text
    report = {**REPORT, "attemptId": "attempt-effort-1", "providerTurnId": "provider-turn:effort-1"}
    resp = client.post(url(), headers={connection_keys.HEADER: key}, json=report)
    assert resp.status_code == 200 and resp.json() == {"recorded": True}, resp.text

    # effort 없이 보고된 차례는 payload 에 effort 칸을 두지 않는다
    plain = {**REPORT, "runId": f"run:thread:{THREAD}:ordinal:9", "attemptId": None, "providerTurnId": "provider-turn:effort-none"}
    assert client.post(url(), headers={connection_keys.HEADER: key}, json=plain).json() == {"recorded": True}

    samples = _reported(root)
    assert len(samples) == 2
    first_payload = samples[0]["payload"]
    keys = list(first_payload.keys())
    assert first_payload["effort"] == "xhigh"
    assert keys.index("effort") < keys.index("thread_id")
    assert "effort" not in samples[1]["payload"]

    turns = list(engine_usage.iter_turns(None, None, source=engine_usage.snapshot(root)))
    assert len(turns) == 2
    assert turns[0]["effort"] == "xhigh"
    assert turns[0]["status"] == "completed"
    assert turns[0]["seconds"] == 41.0
    assert turns[1]["effort"] is None


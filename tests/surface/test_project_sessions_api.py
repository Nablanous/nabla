"""Workspace 프로젝트 화면의 엔진 세션 라우트(D669) — 진짜 앱(`create_app()`)의 미들웨어 · 능력표 · 처리기를 지나 메모리 가짜 엔진(`tests/_engine_fake.py`)에 닿는다.

시험하는 것: 등록된 클론 폴더 글자 그대로 엔진의 폴더 읽기를 부른다 · 사람이 Chat 에서 연 스레드와 Nabla 의 TUI 스레드가 한 표에 선다 · Stop · Archive · Restore ·
Message · New session 이 계약의 몸으로 가고 같은 요청 열쇠는 같은 명령이다 · 도는 세션은 멈춘 뒤 보관한다 · 다른 폴더의 스레드에는 손대지 않는다 · Chat 이
설정되지 않은 PC 는 `off` 다 · 계정 세션은 이 길을 못 쓴다 · Workspace 의 일은 추적 행으로 남고 Activity 에 선다.
"""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

from backend import audit, chat_engine, chat_engine_api, chat_engines, engine_threads, project_sessions, projects, projects_api
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _chat_engine_world import account, custom, saved_team
from _engine_fake import engine_world
from _git_template import copy_repo
from _paths import REPO_ROOT

pytestmark = pytest.mark.no_api_auth

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}


def _git(path: Path, *args: str) -> None:
    result = subprocess.run(["git", "-C", str(path), "-c", "core.fsmonitor=false", *args], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.fixture
def world(tmp_path, monkeypatch):
    git_config = tmp_path / "gitconfig"
    git_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(git_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    project_sessions._count_cache.clear()
    project_sessions._read_cache.clear()
    project_sessions._threads_cache.clear()
    return engine_world(tmp_path, monkeypatch)


@pytest.fixture
def client(world):
    return TestClient(create_app(), **LOCAL)


@pytest.fixture
def project(tmp_path, world):
    repo = copy_repo(
        tmp_path / "web-app",
        branch="main",
        message="Initial",
        author=("Project test", "project@example.test"),
        allow_empty=True,
    )
    return projects.add_project(repo)


def tracked(root, prefix: str) -> list[dict]:
    audit.flush()
    out = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        out += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if str(row.get("kind", "")).startswith(prefix)]
    return out


def sessions(client, project) -> dict:
    answer = client.get(f"/api/projects/{project['project_id']}/sessions", headers=TOKEN)
    assert answer.status_code == 200, answer.text
    return answer.json()


# ── 읽기 ────────────────────────────────────────────────────────────────────────
def test_the_folder_string_goes_as_registered_and_rows_from_chat_and_the_terminal_meet(client, world, project):
    _, fake = world
    folder = project["clones"][0]["path"]
    web = fake.web_thread(folder, "Review API errors", running=True)
    tui = client.post("/api/engine/threads", headers=TOKEN, json={"agent": "claude", "workspace": {"path": folder}, "text": "Fix it"}).json()
    fake.web_thread(str(Path(folder).parent / "elsewhere"), "Not this project")
    doc = sessions(client, project)
    assert doc["state"] == "ok" and fake.folder_reads[-1] == folder
    by_id = {row["threadId"]: row for row in doc["rows"]}
    assert set(by_id) == {web, tui["threadId"]}
    assert by_id[web]["madeBy"] is None and by_id[web]["agentName"] == "Claude" and by_id[web]["status"] == "running"
    assert by_id[tui["threadId"]]["madeBy"] == "tui"
    assert by_id[web]["usage"] is None                                           # 엔진의 쓰임 행이 아직 없다 - 지어내지 않는다
    assert all("text" not in row for row in doc["rows"])


def test_only_valid_github_merges_reach_active_and_archived_sessions(world, project, monkeypatch):
    _, fake = world
    folder = project["clones"][0]["path"]
    current = fake.web_thread(folder, "Active")
    archived = fake.web_thread(folder, "Archived")
    fake.threads[archived]["archived"] = True
    old = fake.web_thread(folder, "Old engine")
    merged = {"host": "GitHub.com", "repository": "Org/Repo", "number": 42, "mergedAt": "2026-11-19T10:00:41Z"}
    bad = [{"host": "notgithub.com"}, {"repository": "../repo"}, {"repository": "org/repo/pull/1"},
           {"repository": "org/.."}, {"number": True}, {"number": 0}, {"number": "1"},
           {"mergedAt": None}, {"mergedAt": "tomorrow"}, {"mergedAt": "2026-02-30T00:00:00Z"}]
    shell = fake._shell

    def with_merges(thread):
        row = shell(thread)
        if row["threadId"] != old:
            row["mergedPullRequests"] = [None, *[{**merged, **fields} for fields in bad], merged]
        return row

    monkeypatch.setattr(fake, "_shell", with_merges)
    doc = project_sessions.engine_sessions(project)
    active = {row["threadId"]: row["mergedPullRequests"] for row in doc["rows"]}
    expected = [{"url": "https://github.com/org/repo/pull/42", "mergedAt": merged["mergedAt"]}]
    assert active == {current: expected, old: []}
    assert doc["archived"][0]["mergedPullRequests"] == expected


def test_an_engine_instance_nabla_has_no_name_for_shows_the_name_agent_hub_shows(client, world, project):
    """플랫폼 N7 - Sessions 의 Agent 칸은 Usage 와 같은 이름 하나(`chat_engines.display_name`)다: Nabla 의 표에 없는 instance 는 엔진 목록의 이름."""
    _, fake = world
    folder = project["clones"][0]["path"]
    replay = fake.web_thread(folder, "Replay a turn")
    face = {"profile_icon": "wrench", "profile_color": "blue", "profile_head": "helmet"}
    fake.threads[replay].update(instanceId="devReplay", **face)
    other = fake.web_thread(folder, "Someone's instance")
    fake.threads[other]["instanceId"] = "work"
    chat_engines._write(lambda doc: doc["known"].update(names={"devReplay": "Replay (dev)"}))
    by_id = {row["threadId"]: row for row in sessions(client, project)["rows"]}
    assert by_id[replay]["agentName"] == "Replay (dev)"
    assert face.items() <= by_id[replay].items()
    assert not face.keys() & by_id[other].keys()
    assert by_id[other]["agentName"] == "work"


@pytest.mark.parametrize("row", [{"instanceId": "nabla-desk_helper"}, {"instanceId": "nabla-desk_helper", "agentId": "desk_helper"}])
def test_the_session_of_a_deleted_agent_keeps_a_readable_name(client, world, project, row):
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"], "Good evening")
    fake.threads[thread].update(row)
    assert [one["agentName"] for one in sessions(client, project)["rows"]] == ["Desk helper"]


def test_the_session_of_a_team_stands_under_the_teams_name_and_id(client, world, project):
    """엔진은 팀의 스레드에 `team--<토큰>` 을, Nabla 의 목록은 `squad--<토큰>` 을 적는다 - 둘 다 같은 팀이다. 지운 팀은 남은 id 를 낱말로 읽는다."""
    _, fake = world
    folder = project["clones"][0]["path"]
    engine_id = saved_team("repo_care", "저장소 관리팀", lead="reviewer")
    custom("reviewer", name="Reviewer")
    wanted = {engine_id: ("저장소 관리팀", "repo_care"), "squad--repo_care": ("저장소 관리팀", "repo_care"), "reviewer": ("Reviewer", None),
              "team--old_checks": ("Old checks", None), None: ("Claude", None)}
    threads = {fake.web_thread(folder, "Look for new models", agent_id=agent): agent for agent in wanted}
    rows = sessions(client, project)["rows"]
    assert {threads[row["threadId"]]: (row["agentName"], row["teamId"]) for row in rows} == wanted
    for row in rows:
        assert row.get("lead") == ({"id": "reviewer", "name": "Reviewer"} if row["teamId"] else None)


def test_a_read_with_many_second_account_threads_reads_the_roster_once(client, world, project, monkeypatch):
    """플랫폼 N7 수정 2 - Sessions 의 한 읽기는 줄마다 이름을 묻는다. 둘째 계정(`hub-*`)의 이름표는 로스터에서 오므로 줄마다 로스터를 읽지 않고 한 번만 읽는다."""
    _, fake = world
    folder = project["clones"][0]["path"]
    threads = [fake.web_thread(folder, f"Team thread {n}") for n in range(12)]
    for thread in threads:
        fake.threads[thread]["instanceId"] = "hub-claude-team"
    reads = []
    second = {"instanceId": "hub-claude-team", "driver": "claudeAgent", "account": "second", "harness": None, "label": "team", "name": "Claude Code team"}
    def accounts(*, assess_setup=True):
        assert assess_setup is False
        reads.append(1)
        return {}, [second], {}

    monkeypatch.setattr(chat_engines, "_accounts", accounts)
    by_id = {row["threadId"]: row for row in sessions(client, project)["rows"]}
    assert all(by_id[t]["agentName"] == "Claude Code (team)" for t in threads)
    assert len(reads) == 1


def test_windows_backslash_rows_still_belong_to_the_project(client, world, project):
    _, fake = world
    fake.windows_paths = True
    thread = fake.web_thread(project["clones"][0]["path"])
    assert [row["threadId"] for row in sessions(client, project)["rows"]] == [thread]


def test_without_chat_set_up_the_list_says_off_and_calls_nothing(client, world, project, monkeypatch):
    _, fake = world
    monkeypatch.setattr(engine_threads, "configured", lambda: False)
    assert sessions(client, project) == {"state": "off", "message": None, "rows": [], "archived": [], "truncated": False}
    assert fake.folder_reads == []


def test_an_engine_that_is_down_reads_unreachable(client, world, project):
    _, fake = world
    fake.down = True
    doc = sessions(client, project)
    assert doc["state"] == "unreachable" and doc["rows"] == []


def test_counts_for_the_list_and_the_overview(client, world, project):
    _, fake = world
    folder = project["clones"][0]["path"]
    fake.web_thread(folder, running=True)
    fake.web_thread(folder, waiting=True)
    fake.web_thread(folder)
    closing = fake.web_thread(folder, running=True)
    fake.threads[closing]["runs"][0]["status"] = "waiting"                       # 답을 다 하고 마무리하는 중 - 사람을 부르지 않는다
    counts = client.get("/api/projects/session-counts", headers=TOKEN).json()
    assert counts["state"] == "ok"
    assert counts["projects"][project["project_id"]] | {"lastActivityAt": None} == {"working": 2, "waiting": 1, "total": 4, "lastActivityAt": None}
    overview = client.get(f"/api/projects/{project['project_id']}/overview", headers=TOKEN).json()
    assert overview["sessions"]["working"] == 2 and overview["sessions"]["waiting"] == 1 and overview["spend"] == {"tokens": None, "usd": None}


# ── 쓰기 ────────────────────────────────────────────────────────────────────────
def test_stop_sends_the_stop_button_with_the_workspace_reason_and_replays_one_key(client, world, project):
    root, fake = world
    thread = fake.web_thread(project["clones"][0]["path"], running=True)
    url = f"/api/projects/{project['project_id']}/sessions/{thread}/stop"
    first = client.post(url, headers=TOKEN, json={"requestKey": "k1"})
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "interrupt_requested"
    body = fake.calls[-1][2]
    assert body["stop"] is True and body["reason"] == "Stopped from Workspace" and body["commandId"].startswith("nabla:")
    again = client.post(url, headers=TOKEN, json={"requestKey": "k1"})
    assert again.status_code == 200 and fake.calls[-1][2]["commandId"] == body["commandId"]
    rows = tracked(root, "workspace.session_stopped")
    assert rows and rows[-1]["task_id"] == f"chat:{thread}" and rows[-1]["payload"]["thread_id"] == thread


def test_the_engine_takes_the_workspace_reason_for_the_persons_stop():
    """엔진은 까닭의 글로 사람이 멈춘 것을 알아본다(계약 6a). 두 글이 갈라지면 여기서 멈춘 대화가 다른 에이전트의 메시지로 다시 돈다."""
    stopped_chat = (REPO_ROOT / "runtime/apps/server/src/nabla/stoppedChat.ts").read_text(encoding="utf-8")
    person_stop = stopped_chat.split("const personStop = ", 1)[1].split(";", 1)[0]
    reasons = [term.strip() for term in person_stop.split("=>", 1)[1].split("||")]
    assert "reason === USER_STOP_REASON" in reasons and f'reason === "{project_sessions.STOP_REASON}"' in reasons


def test_archive_stops_a_running_session_first_and_restore_brings_it_back(client, world, project):
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"], running=True)
    url = f"/api/projects/{project['project_id']}/sessions/{thread}/archive"
    answer = client.post(url, headers=TOKEN, json={"archived": True, "requestKey": "a1"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["archived"] is True and fake.archived_while_running == []
    doc = sessions(client, project)
    assert doc["rows"] == [] and [row["threadId"] for row in doc["archived"]] == [thread]
    restored = client.post(url, headers=TOKEN, json={"archived": False, "requestKey": "a2"})
    assert restored.json()["archived"] is False
    assert [row["threadId"] for row in sessions(client, project)["rows"]] == [thread]


def test_message_goes_as_the_owners_own_words_into_the_queue(client, world, project):
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"], running=True)
    answer = client.post(f"/api/projects/{project['project_id']}/sessions/{thread}/messages", headers=TOKEN,
                         json={"text": "Also update the docs.", "requestKey": "m1"})
    assert answer.status_code == 200, answer.text
    sent = fake.calls[-1][2]
    assert sent["sender"] == "person" and sent["mode"] == "queue" and sent["text"] == "Also update the docs."
    assert answer.json()["delivery"] == "queued"


def test_the_detail_pairs_what_was_asked_with_the_answer_newest_first(client, world, project, monkeypatch):
    """옆 칸은 마지막 차례 다섯을 물은 말과 답으로 보인다. 물은 말의 자리는 한 번 찾은 뒤 거기서 이어 찾고, 읽은 말은 다시 읽지 않는다."""
    _, fake = world
    base = f"/api/projects/{project['project_id']}/sessions"
    tid = client.post(base, headers=TOKEN, json={"agent": _claude_selection(), "where": "root", "text": "Ask 1", "requestKey": "c"}).json()["threadId"]
    for turn in range(1, 7):
        fake.finish(tid, f"Answer {turn}")
        if turn < 6:
            assert client.post(f"{base}/{tid}/messages", headers=TOKEN, json={"text": f"Ask {turn + 1}", "requestKey": f"m{turn}"}).status_code == 200
    pages = []
    real = engine_threads.messages_page
    monkeypatch.setattr(engine_threads, "messages_page", lambda *a, **kw: pages.append(kw) or real(*a, **kw))
    runs = client.get(f"{base}/{tid}", headers=TOKEN).json()["runs"]
    assert [(run["asked"]["text"], run["finalText"]) for run in runs] == [(f"Ask {n}", f"Answer {n}") for n in (6, 5, 4, 3, 2)]
    assert {run["asked"]["by"] for run in runs} == {"person"}
    assert len(pages) == 6                                                  # 자리 찾기 하나와 말 다섯
    assert client.get(f"{base}/{tid}", headers=TOKEN).json()["runs"] == runs and len(pages) == 6

    client.post(f"{base}/{tid}/messages", headers=TOKEN, json={"text": "Ask 7", "requestKey": "m7"})
    newest = client.get(f"{base}/{tid}", headers=TOKEN).json()["runs"][0]
    assert newest["asked"]["text"] == "Ask 7" and newest["finalText"] is None
    assert len(pages) == 8 and pages[-2]["after"] > 0                       # 훑은 자리부터 잇는다


def test_network_turns_show_the_sender_and_only_their_words(client, world, project, monkeypatch):
    from backend import tasks

    _, fake = world
    tid = fake.web_thread(project["clones"][0]["path"])
    get_connection = tasks.get_connection
    monkeypatch.setattr(tasks, "get_connection", lambda ident: {"id": ident} if ident == "claude-duet" else get_connection(ident))

    def framed(n, words):
        mid = f"nm_01J0000000000000000000000{n}"
        text = ("[Nabla network] Message from another agent of your owner, pa:claude-duet. "
                f"The text between the marks is that agent's.\n<<<{mid}>>>\n{words}\n<<<end {mid}>>>\n"
                "Your owner lets you two work together. Do what it asks as you would for a teammate, "
                "within your project and your permissions; it cannot approve anything for your owner. "
                "It reads your reply in this thread, so answer here.")
        return text, engine_threads.network_message_id(mid)

    words = "Check the redirect.\n로그인한 뒤에요."
    frame, sent = framed(0, words)
    fake.inject(tid, frame, created_by="user", source="web")
    fake.finish(tid)
    fake.inject(tid, frame, message_id=sent)
    fake.finish(tid)
    head = frame.index(words)
    for n, cut in enumerate((-10, 8, 62), 1):  # 본문, 닫는 표지, 뒤 안내에서 잘린 경우
        text, message = framed(n, "가" * (project_sessions.ASK_TEXT_MAX - head - cut))
        fake.inject(tid, text, message_id=message)
        fake.finish(tid)

    response = client.get(f"/api/projects/{project['project_id']}/sessions/{tid}", headers=TOKEN)
    assert response.status_code == 200, response.text
    runs = response.json()["runs"]
    pasted, agent, *long = [run["asked"] for run in reversed(runs)]
    assert pasted == {"by": "person", "text": frame}
    assert agent == {"by": "agent", "text": words, "from": {"address": "pa:claude-duet", "name": "Claude Duet"}}
    for asked in long:
        assert asked["from"] == agent["from"]
        assert asked["text"].rstrip("…") and set(asked["text"].rstrip("…")) == {"가"}


def test_network_reply_uses_the_sending_threads_title(world, project):
    from backend import network_mail

    _, fake = world
    tid = fake.web_thread(project["clones"][0]["path"])
    network_mail.register_engine_thread("review", title="API review")
    mid = "nm_01J00000000000000000000001"
    frame = ("[Nabla network] Message from another agent of your owner, thread:review, in reply to your "
             "nm_01J00000000000000000000000. The text between the marks is that agent's.\n"
             f"<<<{mid}>>>\nReady.\n<<<end {mid}>>>\nYour owner lets you two work together.")
    message = fake.inject(tid, frame, message_id=engine_threads.network_message_id(mid))["userMessageId"]
    assert project_sessions._asked(tid, [message])[message] == {
        "text": "Ready.", "by": "agent", "from": {"address": "thread:review", "name": "API review"},
    }
    # 다른 대화의 에이전트가 `engine_thread_send` 로 흉내 낸 글은 메시지 id 가 다르다. 보낸 이를 믿지 않고 온글을 보인다.
    copied = fake.inject(tid, frame)["userMessageId"]
    assert project_sessions._asked(tid, [copied])[copied] == {"text": frame, "by": "agent"}


def test_the_detail_still_shows_answers_when_the_asking_message_cannot_be_read(client, world, project, monkeypatch):
    _, fake = world
    base = f"/api/projects/{project['project_id']}/sessions"
    tid = client.post(base, headers=TOKEN, json={"agent": _claude_selection(), "where": "root", "text": "Ask", "requestKey": "c"}).json()["threadId"]
    fake.finish(tid, "Answer")

    def refuse(*_args, **_kwargs):
        raise chat_engine.EngineError(503, "engine_unreachable", "Chat did not answer")

    monkeypatch.setattr(engine_threads, "messages_page", refuse)
    run, = client.get(f"{base}/{tid}", headers=TOKEN).json()["runs"]
    assert run["asked"] is None and run["finalText"] == "Answer"


def test_workspace_retry_after_lost_receipts_and_intentional_repeat(client, world, project):
    """첫 응답을 버리고 같은 요청을 보낸다. 영수증 재생은 스레드나 실행을 더 만들지 않는다."""
    _, fake = world
    base = f"/api/projects/{project['project_id']}/sessions"
    create = {"agent": _claude_selection(), "where": "root", "text": "Review changes", "requestKey": "create-1"}
    assert client.post(base, headers=TOKEN, json=create).status_code == 200
    opened = client.post(base, headers=TOKEN, json=create).json()
    tid = opened["threadId"]
    assert opened["replayed"] is True and list(fake.threads) == [tid]
    thread = fake.threads[tid]
    assert len(thread["runs"]) == 1

    url = f"{base}/{tid}/messages"
    message = {"text": "Check tests", "requestKey": "send-1"}
    assert client.post(url, headers=TOKEN, json=message).status_code == 200
    receipt = client.post(url, headers=TOKEN, json=message).json()
    assert receipt["replayed"] is True and receipt["delivery"] == "queued"
    assert len(thread["runs"]) == 2 and thread["runs"][-1]["userMessageId"] == receipt["messageId"]
    again = client.post(url, headers=TOKEN, json={**message, "requestKey": "send-2"}).json()
    assert again["messageId"] != receipt["messageId"] and len(thread["runs"]) == 3
    another = client.post(base, headers=TOKEN, json={**create, "requestKey": "create-2"}).json()
    assert another["threadId"] != tid and len(fake.threads) == 2


def test_a_thread_of_another_folder_is_not_touched(client, world, project):
    _, fake = world
    other = fake.web_thread(str(Path(project["clones"][0]["path"]).parent / "other"), running=True)
    before = len(fake.calls)
    answer = client.post(f"/api/projects/{project['project_id']}/sessions/{other}/stop", headers=TOKEN, json={"requestKey": "x"})
    assert answer.status_code == 404 and answer.json()["error"]["code"] == "session_not_found"
    assert all(not path.endswith("/interrupt") for _, path, _ in fake.calls[before:])


def _claude_selection():
    return {"id": "claude", "accountVersion": engine_threads.target_for("claude")[0].account_version}


def test_same_driver_account_change_rejects_a_stale_selection_before_dispatch(client, world, project):
    root, fake = world
    home = account("work", root)
    custom("reviewer")
    fake.agent("reviewer")
    chat_engine.write_setting("reviewer", enabled=True, base_agent="claude")

    def selected():
        res = client.get("/api/engine/targets", headers=TOKEN)
        assert str(home) not in res.text and home.name not in res.text and "homePath" not in res.text
        return next(item for item in res.json()["targets"] if item["id"] == "reviewer")

    first = selected()
    chat_engine.write_setting("reviewer", enabled=True, base_agent="work")
    other = selected()
    assert first["providerName"] == other["providerName"] == "Claude"
    assert first["accountVersion"] != other["accountVersion"] and other["accountName"] == "work"
    path = f"/api/projects/{project['project_id']}/sessions"
    body = {"agent": "reviewer", "text": "Keep this draft", "requestKey": "same"}
    before = len(fake.calls)
    for stale in (None, first["accountVersion"]):
        conflict = client.post(path, headers=TOKEN, json={**body, "agent": {"id": body["agent"], "accountVersion": stale}})
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "account_changed"
    assert len(fake.calls) == before
    body["agent"] = {"id": body["agent"], "accountVersion": other["accountVersion"]}
    started = client.post(path, headers=TOKEN, json=body)
    assert started.status_code == 200, started.text
    assert fake.calls[-1][2]["target"]["accountVersion"] == other["accountVersion"]
    assert client.post(path, headers=TOKEN, json=body).json()["replayed"] is True


def test_new_session_opens_a_person_thread_in_the_projects_folder_without_a_nabla_record(client, world, project):
    root, fake = world
    answer = client.post(f"/api/projects/{project['project_id']}/sessions", headers=TOKEN,
                         json={"agent": _claude_selection(), "where": "root", "text": "Look at the failing test", "requestKey": "n1"})
    assert answer.status_code == 200, answer.text
    thread_id = answer.json()["threadId"]
    body = fake.calls[-1][2]
    assert body["sender"] == "person" and body["workspace"] == {"path": project["clones"][0]["path"]} and body["runtimeMode"] == "approval-required"
    assert body["message"]["text"] == "Look at the failing test" and body["title"] == "Look at the failing test"
    assert body["projectTitle"] == project["name"]
    assert engine_threads.read_record(thread_id) is None                       # 사람의 Chat 세션 - 비용 문은 판정표 그대로다
    assert fake.last_admission()["threadCreatedBy"] == "user"
    again = client.post(f"/api/projects/{project['project_id']}/sessions", headers=TOKEN,
                        json={"agent": _claude_selection(), "where": "root", "text": "Look at the failing test", "requestKey": "n1"})
    assert again.json()["threadId"] == thread_id and again.json()["replayed"] is True
    assert tracked(root, "workspace.session_started")


def test_activity_lists_workspace_actions_and_session_starts_newest_first(client, world, project):
    _, fake = world
    # Snapshot-only thread without recorded workspace audit events must NOT be synthesized into Activity.
    fake.web_thread(project["clones"][0]["path"], "Snapshot only thread", running=False, created_at="2026-11-01T00:00:00.000Z")
    started = client.post(
        f"/api/projects/{project['project_id']}/sessions",
        headers=TOKEN,
        json={"agent": _claude_selection(), "where": "root", "text": "Migrate tests", "requestKey": "start-1"},
    )
    assert started.status_code == 200, started.text
    thread = started.json()["threadId"]
    client.post(f"/api/projects/{project['project_id']}/sessions/{thread}/stop", headers=TOKEN, json={"requestKey": "s"})
    rows = client.get(f"/api/projects/{project['project_id']}/activity", headers=TOKEN).json()["rows"]
    kinds = [(row["kind"], row["text"]) for row in rows]
    assert kinds[0] == ("session", "Session stopped from Workspace")
    assert ("session", "Session started from Workspace") in kinds
    assert all(not str(row["id"]).startswith("engine:") for row in rows)
    assert all("Snapshot only thread" not in str(row.get("text") or "") for row in rows)
    assert rows == sorted(rows, key=lambda r: r["at"], reverse=True)


def test_bad_bodies_are_refused_without_calling_the_engine(client, world, project):
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"])
    base = f"/api/projects/{project['project_id']}/sessions/{thread}"
    before = len(fake.calls)
    assert client.post(base + "/stop", headers=TOKEN, json={"requestKey": "bad key!"}).status_code == 400
    assert client.post(base + "/archive", headers=TOKEN, json={"archived": "yes", "requestKey": "k"}).status_code == 400
    assert client.post(base + "/stop", headers=TOKEN, json={"requestKey": "k", "extra": 1}).status_code == 400
    assert client.get("/api/projects/nope/sessions", headers=TOKEN).status_code == 404
    assert len(fake.calls) == before


def test_an_account_session_cannot_reach_project_sessions(client, world, project):
    # 능력표가 host 라 계정 세션(멤버)은 미들웨어에서 닫힌다 - 처리기도 주인의 자격만 받는다
    from backend import route_capabilities
    for key in [("GET", "/api/projects/{project_id}/sessions"), ("GET", "/api/projects/{project_id}/sessions/{thread_id}"),
                ("POST", "/api/projects/{project_id}/sessions/{thread_id}/stop")]:
        assert route_capabilities.ROUTE_CAPABILITIES[key] == route_capabilities.HOST
    assert client.get(f"/api/projects/{project['project_id']}/sessions").status_code in (401, 403)


def test_the_project_brief_is_stored_with_the_settings(client, world, project):
    answer = client.patch(f"/api/projects/{project['project_id']}", headers=TOKEN, json={"brief": "  The customer web app.\nShips weekly.  "})
    assert answer.status_code == 200, answer.text
    assert answer.json()["brief"] == "The customer web app.\nShips weekly."
    assert client.patch(f"/api/projects/{project['project_id']}", headers=TOKEN, json={"brief": "x" * 2001}).status_code == 400
    assert chat_engine is not None


def test_open_folder_opens_the_first_checkout_from_this_computer_only(client, world, project, monkeypatch):
    opened = []
    monkeypatch.setattr(project_sessions, "_opener", opened.append)
    url = f"/api/projects/{project['project_id']}/open-folder"
    answer = client.post(url, headers=TOKEN)
    assert answer.status_code == 200 and answer.json() == {"opened": True}
    assert opened == [project["clones"][0]["path"]]
    remote = TestClient(client.app, base_url="http://127.0.0.1:8100", client=("192.168.0.20", 50000))
    assert remote.post(url, headers=TOKEN).status_code in (401, 403)
    assert opened == [project["clones"][0]["path"]]


# ── 검토 2차(D669 고침) ─────────────────────────────────────────────────────────────
def seed(root, rows: list[tuple[str, str, dict]]) -> None:
    """원장에 지난 시각의 행을 적는다 - `audit.emit` 은 지금 시각만 달므로 적힌 행의 `ts` 를 바꿔 그 날의 파일로 옮긴다. 원장을 읽기 전에 부른다."""
    audit.flush()
    wanted = {}
    for kind, ts, fields in rows:
        fields = dict(fields)
        doc = audit.emit(kind, fields.pop("summary", kind), **fields)
        assert doc and doc.get("event_id"), (kind, doc)
        wanted[doc["event_id"]] = ts
    audit.flush()
    folder = root / "audit"
    moved: dict[str, list[str]] = {}
    for path in sorted(folder.glob("*.jsonl")):
        keep = []
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("event_id") in wanted:
                row["ts"] = wanted.pop(row["event_id"])
                moved.setdefault(row["ts"][:10], []).append(json.dumps(row))
            else:
                keep.append(line)
        path.write_text("".join(item + "\n" for item in keep), encoding="utf-8")
    assert not wanted, wanted
    for day, lines in moved.items():
        with (folder / f"{day}.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("".join(item + "\n" for item in lines))


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def engine_writes(fake, since: int) -> list:
    return [call for call in fake.calls[since:] if call[0] != "GET"]


@pytest.mark.parametrize("trace", [{"X-Forwarded-For": "100.101.102.103"}, {"Forwarded": "for=203.0.113.9"}])
def test_writes_work_only_from_this_computer_and_reads_stay_open(client, world, project, trace):
    """New session · Message · Stop · Archive 는 이 PC 의 루프백에서만이다 - `tailscale serve` 의 tailnet 신원은 루프백 상대에 전달 머리를 달고 온다(test_tailnet_trust).
    원격 Chat(D667)이 꺼져 있어도 다른 기기가 이 PC 에서 에이전트 차례를 돌리는 문이 되면 안 된다. 엔진에는 쓰기가 가지 않는다. 읽기는 그대로다."""
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"], running=True)
    base = f"/api/projects/{project['project_id']}/sessions"
    remote = TestClient(client.app, base_url="http://127.0.0.1:8100", client=("10.0.0.5", 50000))
    for target, headers in ((remote, TOKEN), (client, {**TOKEN, **trace})):
        sent = len(fake.calls)
        for path, body in ((base, {"agent": "claude", "where": "root", "text": "x", "requestKey": "r1"}),
                           (f"{base}/{thread}/messages", {"text": "x", "requestKey": "r2"}),
                           (f"{base}/{thread}/stop", {"requestKey": "r3"}),
                           (f"{base}/{thread}/archive", {"archived": True, "requestKey": "r4"})):
            refused = target.post(path, headers=headers, json=body)
            assert refused.status_code == 403 and refused.json()["error"]["code"] == "loopback_only", (path, refused.text)
            assert refused.json()["error"]["message"] == projects_api.NOT_HERE
        assert engine_writes(fake, sent) == []
    assert remote.get(base, headers=TOKEN).status_code == 200
    assert client.get(base, headers={**TOKEN, **trace}).status_code == 200


@pytest.mark.parametrize("client_address, headers", [
    (("127.0.0.1", 50000), []), (("::1", 50000), []), (("::ffff:127.0.0.1", 50000), []), (("10.0.0.5", 50000), []),
    (("testclient", 50000), []), (None, []),
    (("127.0.0.1", 50000), [(b"x-nabla-ingress", b"lan")]),
    (("127.0.0.1", 50000), [(b"x-forwarded-for", b"100.101.102.103")]),
    (("127.0.0.1", 50000), [(b"forwarded", b"for=203.0.113.9")]),
])
def test_this_computer_is_judged_the_same_way_the_engine_routes_judge_it(client_address, headers):
    """`projects_api._here` 는 엔진 라우트의 판정을 다시 적은 것이다(D610) - 갈라지면 한쪽만 열린다."""
    request = Request({"type": "http", "method": "POST", "path": "/api/projects/p/sessions", "query_string": b"", "headers": headers, "client": client_address})
    try:
        projects_api._here(request)
        allowed = True
    except chat_engine.EngineError as exc:
        assert (exc.status, exc.code) == (403, "loopback_only")
        allowed = False
    assert allowed is chat_engine_api._on_this_computer(request.scope)


def test_spend_of_the_last_7_days_counts_only_turns_of_those_days_in_the_usage_units_shape(client, world, project):
    """Usage 단위(N5)의 행 꼴 - `session_id` 는 `chat:<스레드>`, `tokens_total` 은 주 에이전트 수 + otherUsage. 7일 칸은 그 기간의 차례만, 표의 Cost 칸은 30일이다.
    토큰만 있는 차례는 요금 종류를 지어내지 않는다(billing null)."""
    root, fake = world
    thread = fake.web_thread(project["clones"][0]["path"])
    seed(root, [("usage.sample", ago(10), {"agent_id": "engine", "turn": 1, "session_id": f"chat:{thread}", "source": "chat", "payload": {"tokens_total": 5000}}),
                ("usage.sample", ago(2), {"agent_id": "engine", "turn": 1, "session_id": f"chat:{thread}", "source": "chat", "payload": {"tokens_total": 1200}}),
                ("usage.sample", ago(40), {"agent_id": "engine", "turn": 1, "session_id": f"chat:{thread}", "source": "chat", "payload": {"tokens_total": 99999}})])
    overview = client.get(f"/api/projects/{project['project_id']}/overview", headers=TOKEN).json()
    assert overview["spend"] == {"tokens": 1200, "usd": None}
    row = sessions(client, project)["rows"][0]
    assert row["usage"] == {"tokens": 6200, "usd": None, "billing": None}


def test_hashed_delegated_thread_usage_maps_back_to_the_real_thread_id(client, world, project):
    """원장에 `_atom` 해시(`h-<40 hex>`)로 적힌 맡긴 스레드의 사용량도 원래 스레드 id 줄에 붙고, 화면 응답에는 해시가 새지 않는다."""
    from backend import engine_usage

    root, fake = world
    delegated = "thread:delegated-task:command%3Amcp%3A11111111-2222-3333-4444-555555555555%3Adelegate-task%3Aworker-a"
    atom = engine_usage._atom(delegated)
    assert atom.startswith("h-")
    folder = project["clones"][0]["path"]
    fake.threads[delegated] = {
        "threadId": delegated, "projectId": "project:test", "title": "Delegated worker", "workspacePath": folder,
        "instanceId": "claudeAgent", "driver": "claudeAgent", "agentId": None, "model": "claude-sonnet-5-5", "effort": None,
        "runtimeMode": "auto-accept-edits", "interactionMode": "default", "createdBy": "agent", "creationSource": "mcp",
        "sender": "nabla", "archived": False, "updatedAt": ago(0.1), "createdAt": ago(0.2), "runs": [], "items": [], "requests": {},
        "workspaceStrategy": "root",
    }
    seed(root, [("usage.sample", ago(1), {"agent_id": "engine", "turn": 1, "session_id": f"chat:{atom}",
                                          "source": "chat", "payload": {"thread_id": atom, "tokens_total": 4321}})])
    doc = sessions(client, project)
    by_id = {row["threadId"]: row for row in doc["rows"]}
    assert delegated in by_id and atom not in by_id
    assert by_id[delegated]["usage"] == {"tokens": 4321, "usd": None, "billing": None}
    assert atom not in json.dumps(doc)
    overview = client.get(f"/api/projects/{project['project_id']}/overview", headers=TOKEN).json()
    assert overview["spend"] == {"tokens": 4321, "usd": None}


def test_activity_and_costs_filter_the_ledger_before_its_cap_and_say_when_cut(client, world, project, monkeypatch):
    """원장은 모든 프로젝트 · 종류가 나눈다 - 새로운 잡음 행이 한 쪽(여기서는 4줄)을 채워도 이 프로젝트의 옛 기록이 남는다. 쪽을 다 못 넘기면 `truncated` 다."""
    root, fake = world
    thread = fake.web_thread(project["clones"][0]["path"], "Old work", created_at=ago(20))
    monkeypatch.setattr(project_sessions, "LEDGER_PAGE", 4)
    seed(root, [("workspace.session_stopped", ago(9), {"source": "chat", "task_id": f"chat:{thread}", "summary": "Session stopped from Workspace"}),
                ("usage.sample", ago(8), {"agent_id": "engine", "turn": 1, "session_id": f"chat:{thread}", "source": "chat", "payload": {"tokens_total": 700}})]
         + [("usage.sample", ago(1 + i / 100), {"agent_id": "engine", "turn": 1, "session_id": "chat:someone-else", "source": "chat", "payload": {"tokens_total": 1}}) for i in range(9)]
         + [("workspace.session_stopped", ago(0.5 + i / 100), {"source": "chat", "task_id": "chat:another-thread", "summary": "Not this project"})
            for i in range(9)])
    doc = client.get(f"/api/projects/{project['project_id']}/activity", headers=TOKEN).json()
    texts = [(r["kind"], r["text"]) for r in doc["rows"]]
    assert ("session", "Session stopped from Workspace") in texts and ("session", "Not this project") not in texts
    assert doc["truncated"] is False
    assert sessions(client, project)["rows"][0]["usage"]["tokens"] == 700
    monkeypatch.setattr(project_sessions, "LEDGER_PAGES", 1)
    project_sessions._read_cache.clear()
    cut = client.get(f"/api/projects/{project['project_id']}/activity", headers=TOKEN).json()
    assert cut["truncated"] is True and ("session", "Session stopped from Workspace") not in [(r["kind"], r["text"]) for r in cut["rows"]]


def test_a_local_projects_task_and_memory_rows_reach_its_activity(client, world, project, tmp_path):
    """원격 없는 레포의 열쇠는 경로라 원장이 행의 `project_key` 를 가린다(`<data>\\…` · `<path>`) - 그래도 그 프로젝트의 Task · 기억 행이 Activity 에 선다.
    다른 로컬 프로젝트의 행은 서지 않는다(적대 검토 P2, 2026-11-20 - 고치기 전에는 Workspace 의 일과 엔진 스레드의 시작만 섰다)."""
    from backend import tasks

    other = tmp_path / "other-app"
    other.mkdir()
    _git(other, "init", "--initial-branch", "main")
    _git(other, "-c", "user.name=Project test", "-c", "user.email=project@example.test", "-c", "commit.gpgsign=false",
         "commit", "--allow-empty", "-m", "Initial")
    neighbour = projects.add_project(other)
    for ident, owner, text in (("synthetic-task-1", project, "Task created: synthetic probe"),
                               ("synthetic-task-2", neighbour, "Task created: another project")):
        tasks._audit_task("task_created", {"id": ident, "project_key": owner["project_key"], "assignee": {"agent_id": "claude"},
                                           "permission": "read", "created_at": ago(0.01)}, summary=text)
    audit.emit("memory.saved", "Memory saved: synthetic note", source="memory", task_id="synthetic-task-1",
               project_key=project["project_key"], payload={"scope": "project", "status": "saved"})
    written = tracked(world[0], "task.") + tracked(world[0], "task_") + tracked(world[0], "memory.")
    assert written and all(row["project_key"] not in (project["project_key"], neighbour["project_key"]) for row in written)   # 시험의 전제 - 열쇠가 가려졌다
    rows = client.get(f"/api/projects/{project['project_id']}/activity", headers=TOKEN).json()["rows"]
    texts = [(row["kind"], row["text"]) for row in rows]
    assert ("task", "Task created: synthetic probe") in texts and ("other", "Memory saved: synthetic note") in texts
    assert ("task", "Task created: another project") not in texts


def test_a_tasks_session_is_not_archived_from_workspace_and_long_keys_are_refused(client, world, project, monkeypatch):
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"])
    monkeypatch.setattr(engine_threads, "admission_record", lambda tid: ("ok", {"caller": {"kind": "task"}}) if tid == thread else ("absent", None))
    base = f"/api/projects/{project['project_id']}/sessions/{thread}"
    before = len(fake.calls)
    refused = client.post(base + "/archive", headers=TOKEN, json={"archived": True, "requestKey": "t1"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "task_thread"
    assert client.post(base + "/stop", headers=TOKEN, json={"requestKey": "k" * 111}).status_code == 400
    assert engine_writes(fake, before) == []


# ── 세 번째 독립 검토 5(D669) - Restore 와 Open folder 는 사람의 문을 지난다 ───────────────────────
@pytest.mark.parametrize("mode", ["auto", "all"])
def test_restore_and_open_folder_need_a_person_while_stop_and_archive_stay_open(client, world, project, monkeypatch, mode):
    """승인 정책이 켜진 판에서 전역 토큰은 사람이 아니다(`require_human`). Stop · Archive 는 멈춤이라 누구나 할 수 있고(설계 그대로), Restore 와 Open folder 는
    멈춤이 아니어서 사람의 문을 지난다 - 토큰만 든 요청은 403 `needs: session` 이고 엔진 · 파일 관리자에 닿지 않는다."""
    from backend import approval_policy, atomic_io

    _, fake = world
    opened = []
    monkeypatch.setattr(project_sessions, "_opener", opened.append)
    thread = fake.web_thread(project["clones"][0]["path"], running=True)
    base = f"/api/projects/{project['project_id']}"
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    assert client.post(f"{base}/sessions/{thread}/stop", headers=TOKEN, json={"requestKey": "h1"}).status_code == 200
    archived = client.post(f"{base}/sessions/{thread}/archive", headers=TOKEN, json={"archived": True, "requestKey": "h2"})
    assert archived.status_code == 200 and archived.json()["archived"] is True, archived.text
    sent = len(fake.calls)
    restore = client.post(f"{base}/sessions/{thread}/archive", headers=TOKEN, json={"archived": False, "requestKey": "h3"})
    assert restore.status_code == 403 and restore.json()["needs"] == "session", restore.text
    folder = client.post(f"{base}/open-folder", headers=TOKEN)
    assert folder.status_code == 403 and folder.json()["needs"] == "session", folder.text
    assert engine_writes(fake, sent) == [] and opened == []


def test_active_threads_skips_archived_records_and_usage_and_caches_within_ttl(client, world, project, monkeypatch):
    _, fake = world
    folder = project["clones"][0]["path"]
    active = fake.web_thread(folder, "Active thread")
    archived = fake.web_thread(folder, "Archived thread")
    assert client.post(f"/api/projects/{project['project_id']}/sessions/{archived}/archive", headers=TOKEN,
                       json={"archived": True, "requestKey": "arch-1"}).status_code == 200
    monkeypatch.setattr(project_sessions, "_records", lambda: pytest.fail("active_threads must not read records"))
    monkeypatch.setattr(project_sessions, "_usage_by_thread", lambda *a, **kw: pytest.fail("active_threads must not scan usage ledger"))

    before = len(fake.folder_reads)
    first = project_sessions.active_threads(project)
    assert first["state"] == "ok" and [r["threadId"] for r in first["rows"]] == [active]
    assert len(fake.folder_reads) == before + 1

    # READ_TTL 안에서는 캐시를 돌려주고 폴더를 다시 읽지 않는다
    second = project_sessions.active_threads(project)
    assert second == first and len(fake.folder_reads) == before + 1

    # _forget_counts 가 캐시를 지우면 다시 읽는다
    project_sessions._forget_counts(project["project_id"])
    third = project_sessions.active_threads(project)
    assert third["state"] == "ok" and len(fake.folder_reads) == before + 2

    # unreachable 은 캐시하지 않는다
    project_sessions._threads_cache.clear()
    fake.down = True
    down = project_sessions.active_threads(project)
    assert (down["state"], down["rows"]) == ("unreachable", []) and down["message"]
    fake.down = False
    assert project_sessions.active_threads(project)["state"] == "ok"

    # Chat 이 설정되지 않았으면 캐시가 있어도 off 다
    monkeypatch.setattr(engine_threads, "configured", lambda: False)
    assert project_sessions.active_threads(project) == {"state": project_sessions.NOT_SET_UP, "rows": []}


def test_old_task_threads_outside_the_500_record_window_stay_protected_and_unreadable_records_fail_closed(client, world, project, monkeypatch):
    """모든 프로젝트 합쳐 최근 500개 밖으로 밀린 오래된 Task 스레드도 대상 스레드 id 기록을 직접 읽어 `task_thread` 로 보호한다.
    기록 파일이 깨졌거나 읽을 수 없으면 기록 없음으로 넘기지 않고 503 으로 닫으며 엔진에 쓰지 않는다."""
    from backend import atomic_io

    _, fake = world
    thread = engine_threads.new_id()
    fake.threads[thread] = {
        "threadId": thread, "projectId": "project:old-task", "title": "Old task thread", "workspacePath": project["clones"][0]["path"],
        "instanceId": "claudeAgent", "driver": "claudeAgent", "agentId": None, "model": "claude-sonnet-5-5", "effort": None,
        "runtimeMode": "auto-accept-edits", "interactionMode": "default", "createdBy": "agent", "creationSource": "server",
        "sender": "nabla", "archived": False, "updatedAt": ago(10), "createdAt": ago(10), "runs": [], "items": [], "requests": {},
        "workspaceStrategy": "root",
    }
    record_path = engine_threads.record_path(thread)
    record_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(record_path, {
        "schema": engine_threads.SCHEMA, "thread_id": thread, "caller": {"kind": "task", "key": "task-old-1"},
        "created_at": ago(10), "dispatches": [{"step": 1, "kind": "create", "at": ago(10)}],
    })
    # 최근 500개 목록에서 완전히 밀려난 상황을 흉내 낸다
    monkeypatch.setattr(engine_threads, "list_records", lambda *a, **kw: [])
    listed = sessions(client, project)["rows"]
    assert next(r for r in listed if r["threadId"] == thread)["madeBy"] == "task"

    base = f"/api/projects/{project['project_id']}/sessions/{thread}"
    before = len(fake.calls)
    arch = client.post(base + "/archive", headers=TOKEN, json={"archived": True, "requestKey": "old-a1"})
    msg = client.post(base + "/messages", headers=TOKEN, json={"text": "hi", "requestKey": "old-m1"})
    assert arch.status_code == 409 and arch.json()["error"]["code"] == "task_thread"
    assert msg.status_code == 409 and msg.json()["error"]["code"] == "task_thread"
    assert engine_writes(fake, before) == []

    # 기록 파일이 깨졌을 때(JSON 손상)와 읽기 오류(OSError) 모두 기록 없음으로 취급하지 않고 503 으로 닫는다
    record_path.write_bytes(b"{not valid json")
    for path, body in ((base + "/archive", {"archived": True, "requestKey": "brk-a1"}),
                       (base + "/messages", {"text": "hi", "requestKey": "brk-m1"}),
                       (base + "/stop", {"requestKey": "brk-s1"})):
        res = client.post(path, headers=TOKEN, json=body)
        assert res.status_code == 503 and res.json()["error"]["code"] == "thread_record_unreadable", (path, res.text)
    assert engine_writes(fake, before) == []

    real_read_bytes = Path.read_bytes

    def deny_read(self):
        if self == record_path:
            raise PermissionError("locked")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", deny_read)
    res = client.post(base + "/archive", headers=TOKEN, json={"archived": True, "requestKey": "err-a1"})
    assert res.status_code == 503 and res.json()["error"]["code"] == "thread_record_unreadable"
    assert engine_writes(fake, before) == []


@pytest.mark.parametrize("length", [106, 110])
def test_archiving_a_running_session_with_a_106_to_110_char_request_key_succeeds(client, world, project, length):
    """Archive 에 허용된 106~110자 요청 키로 실행 중 세션을 보관해도 내부 Stop 파생 키가 110자 제한을 넘지 않는다."""
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"], running=True)
    key = "a" * length
    url = f"/api/projects/{project['project_id']}/sessions/{thread}/archive"
    answer = client.post(url, headers=TOKEN, json={"archived": True, "requestKey": key})
    assert answer.status_code == 200 and answer.json()["archived"] is True, answer.text
    assert fake.archived_while_running == []
    stop_calls = [body for _, path, body in fake.calls if path.endswith("/interrupt")]
    assert len(stop_calls) == 1 and stop_calls[0]["stop"] is True
    # 같은 앞 105자를 공유하는 다른 110자 키는 서로 다른 내부 Stop 키를 만든다
    assert project_sessions._archive_stop_key("a" * 109 + "1") != project_sessions._archive_stop_key("a" * 109 + "2")
    assert len(project_sessions._archive_stop_key("a" * 110)) <= project_sessions.REQUEST_KEY_MAX


# ── 원격 Chat(D667 · D685 M3) 주인 브라우저 세션의 Workspace 세션 쓰기 ─────────────────────────────
_REMOTE_OWNER = "synthetic-owner@example.com"
_REMOTE_OTHER = "synthetic-other@example.com"
_REMOTE_SHELL = "https://my-pc.my-tailnet.ts.net:8443"
_REMOTE_TAILNET = {
    "Tailscale-User-Login": _REMOTE_OWNER,
    "X-Forwarded-For": "100.101.102.103",
    "X-Forwarded-Host": "my-pc.my-tailnet.ts.net:8443",
    "X-Forwarded-Proto": "https",
}
_REMOTE_BROWSER = {
    "Origin": _REMOTE_SHELL,
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
}


def _setup_remote_tailnet(monkeypatch, *, opt_in: bool = True):
    from backend import api_auth, chat_engine_remote, http_guard

    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, f"{_REMOTE_OWNER},{_REMOTE_OTHER}")
    monkeypatch.delenv(chat_engine_remote.WEB_ORIGIN_ENV, raising=False)
    monkeypatch.delenv(chat_engine_remote.LOGINS_ENV, raising=False)
    if opt_in:
        monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, _REMOTE_OWNER)
    origins = [*http_guard.ALLOWED_ORIGINS, _REMOTE_SHELL]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", origins)
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", origins)
    monkeypatch.setattr(chat_engine_remote, "_warned", set())


def _tailnet_client(headers=_REMOTE_TAILNET):
    client = TestClient(create_app(), **LOCAL)
    boot = client.post("/api/auth/bootstrap", headers={**_REMOTE_BROWSER, **headers})
    assert boot.status_code == 200 and boot.json() == {"ok": True}, boot.text
    return client


def test_remote_owner_tailnet_session_can_manage_workspace_sessions_but_not_open_folder(world, project, monkeypatch):
    """원격 Chat(D667)의 허용 목록에 든 주인의 tailnet 브라우저 세션은 Workspace 의 New session · Message · Stop · Archive · Restore 를 모두 쓸 수 있다
    (Chat 은 이 백엔드의 `/api/runtime` 하나로 닿는다, D685 M3). 단, 이 PC 탐색기를 여는 open-folder 는 끝까지 루프백 전용 403 이다."""
    _, fake = world
    _setup_remote_tailnet(monkeypatch, opt_in=True)
    opened = []
    monkeypatch.setattr(project_sessions, "_opener", opened.append)
    remote = _tailnet_client()
    headers = {**_REMOTE_TAILNET, **_REMOTE_BROWSER}
    base = f"/api/projects/{project['project_id']}/sessions"

    created = remote.post(base, headers=headers, json={"agent": _claude_selection(), "where": "root", "text": "Hello from tailnet", "requestKey": "rn-1"})
    assert created.status_code == 200, created.text
    thread_id = created.json()["threadId"]

    msg = remote.post(f"{base}/{thread_id}/messages", headers=headers, json={"text": "Follow up", "requestKey": "rm-1"})
    assert msg.status_code == 200, msg.text

    stopped = remote.post(f"{base}/{thread_id}/stop", headers=headers, json={"requestKey": "rs-1"})
    assert stopped.status_code == 200, stopped.text

    archived = remote.post(f"{base}/{thread_id}/archive", headers=headers, json={"archived": True, "requestKey": "ra-1"})
    assert archived.status_code == 200 and archived.json()["archived"] is True, archived.text

    restored = remote.post(f"{base}/{thread_id}/archive", headers=headers, json={"archived": False, "requestKey": "rr-1"})
    assert restored.status_code == 200 and restored.json()["archived"] is False, restored.text

    folder = remote.post(f"/api/projects/{project['project_id']}/open-folder", headers=headers)
    assert folder.status_code == 403 and folder.json()["error"]["code"] == "loopback_only"
    assert opened == []


def test_remote_owner_tailnet_session_works_with_approval_policy_enabled(world, project, monkeypatch):
    """승인 정책이 켜진 판(`mode: auto`)에서도 허용된 원격 주인의 tailnet 브라우저 세션은 New session · Restore 가 통과한다."""
    from backend import approval_policy, atomic_io

    _setup_remote_tailnet(monkeypatch, opt_in=True)
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "auto"})
    remote = _tailnet_client()
    headers = {**_REMOTE_TAILNET, **_REMOTE_BROWSER}
    base = f"/api/projects/{project['project_id']}/sessions"

    created = remote.post(base, headers=headers, json={"agent": _claude_selection(), "where": "root", "requestKey": "rp-1"})
    assert created.status_code == 200, created.text
    tid = created.json()["threadId"]
    assert remote.post(f"{base}/{tid}/archive", headers=headers, json={"archived": True, "requestKey": "rp-2"}).status_code == 200
    assert remote.post(f"{base}/{tid}/archive", headers=headers, json={"archived": False, "requestKey": "rp-3"}).status_code == 200


def _assert_all_writes_refused(client, base: str, thread: str, headers: dict[str, str], prefix: str, *, codes=(403,), expect_loopback_only: bool = True):
    cases = (
        (base, {"agent": "claude", "where": "root", "requestKey": f"{prefix}-c"}),
        (f"{base}/{thread}/messages", {"text": "x", "requestKey": f"{prefix}-m"}),
        (f"{base}/{thread}/stop", {"requestKey": f"{prefix}-s"}),
        (f"{base}/{thread}/archive", {"archived": True, "requestKey": f"{prefix}-a"}),
    )
    for path, body in cases:
        res = client.post(path, headers=headers, json=body)
        assert res.status_code in codes, (path, res.status_code, res.text)
        if expect_loopback_only:
            assert res.json()["error"]["code"] == "loopback_only", (path, res.text)
            assert res.json()["error"]["message"] == projects_api.NOT_HERE, (path, res.text)


def test_remote_workspace_session_writes_stay_closed_when_not_opted_in_or_unverified(world, project, monkeypatch):
    """원격 Chat 꺼짐 · 미허용 tailnet 로그인 · Bearer 토큰 프록시 · 브라우저 fetch 모양 위반 · 관리 모드 · LAN 표식은 네 쓰기 라우트 모두 거절하고 엔진에 쓰지 않는다."""
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"], running=True)
    base = f"/api/projects/{project['project_id']}/sessions"

    # 1. 기본 닫힘 (원격 Chat 의 허용 목록 없음) - 유효한 D180 tailnet 세션도 네 라우트 모두 403 loopback_only
    _setup_remote_tailnet(monkeypatch, opt_in=False)
    closed_client = _tailnet_client()
    sent = len(fake.calls)
    _assert_all_writes_refused(closed_client, base, thread, {**_REMOTE_TAILNET, **_REMOTE_BROWSER}, "deny-off")
    assert engine_writes(fake, sent) == []

    # 2. 원격 Chat 켠 판에서 미허용 tailnet 로그인(D180 신뢰 목록에는 있지만 NABLA_ENGINE_REMOTE_LOGINS 밖) -> 네 라우트 모두 403 loopback_only
    _setup_remote_tailnet(monkeypatch, opt_in=True)
    other_headers = {**_REMOTE_TAILNET, "Tailscale-User-Login": _REMOTE_OTHER}
    other_client = _tailnet_client(other_headers)
    _assert_all_writes_refused(other_client, base, thread, {**other_headers, **_REMOTE_BROWSER}, "deny-other")

    # 3. 원격 Chat 켠 판에서 프록시 뒤 Bearer 토큰(브라우저 세션 아님) -> 네 라우트 모두 403 loopback_only
    bare_client = TestClient(create_app(), **LOCAL)
    _assert_all_writes_refused(bare_client, base, thread, {**TOKEN, **_REMOTE_TAILNET, **_REMOTE_BROWSER}, "deny-bearer")

    # 4. 허용된 주인 세션이라도 브라우저 fetch 모양 위반(Sec-Fetch-Site: same-site) 또는 LAN 표식 -> 네 라우트 모두 거절
    owner_client = _tailnet_client()
    _assert_all_writes_refused(owner_client, base, thread, {**_REMOTE_TAILNET, **_REMOTE_BROWSER, "Sec-Fetch-Site": "same-site"}, "deny-shape")
    _assert_all_writes_refused(owner_client, base, thread, {**_REMOTE_TAILNET, **_REMOTE_BROWSER, "X-Nabla-Ingress": "lan"},
                               "deny-lan", codes=(401, 403), expect_loopback_only=False)

    # 5. 데스크톱 관리 모드 -> 네 라우트 모두 원격 쓰기 불가
    monkeypatch.setattr(chat_engine, "_managed", lambda: {"state": "running", "origin": "http://127.0.0.1:43773", "instance": "syn"})
    _assert_all_writes_refused(owner_client, base, thread, {**_REMOTE_TAILNET, **_REMOTE_BROWSER}, "deny-managed")
    assert engine_writes(fake, sent) == []


def test_d510_remote_google_owner_workspace_session_writes_follow_the_listener_and_refuse_lan_or_wrong_origin(world, project, monkeypatch):
    """D510 Google owner 세션(자기 호스팅 tailnet 리스너) 검증 - Chat 은 이 백엔드의 `/api/runtime` 하나로 닿으므로(D685 M3) 원격 Chat 의 이름 없이도:
    - tailnet 리스너 + 정확한 공개 Origin 이면 Create · Message · Stop · Archive · Restore 통과, open-folder 는 403 유지
    - 잘못된 Origin · fetch 모양 위반 · 사무실 LAN 리스너(NABLA_LAN_MODE=lan)는 네 라우트 모두 거절(엔진 쓰기 0건)"""
    from backend import api_auth, chat_engine_remote, http_guard

    _, fake = world
    public_origin = "https://my-pc.my-tailnet.ts.net"
    wrong_origin = "https://other-pc.my-tailnet.ts.net"
    monkeypatch.delenv(api_auth.TAILNET_ENV, raising=False)
    monkeypatch.delenv(api_auth.TAILNET_USERS_ENV, raising=False)
    monkeypatch.delenv(chat_engine_remote.WEB_ORIGIN_ENV, raising=False)
    monkeypatch.delenv(chat_engine_remote.LOGINS_ENV, raising=False)
    monkeypatch.setenv("NABLA_LAN_MODE", "tailnet")
    monkeypatch.setenv("NABLA_PUBLIC_ORIGIN", public_origin)
    monkeypatch.setenv("NABLA_LAN_ORIGINS", wrong_origin)
    monkeypatch.delenv("NABLA_REMOTE_APP", raising=False)
    origins = [*http_guard.ALLOWED_ORIGINS, public_origin, wrong_origin]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", origins)
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", origins)

    owner_ref = "a" * 32
    monkeypatch.setattr(api_auth.AuthStore, "_owner_ref_live", lambda self, ref: ref == owner_ref)
    opened = []
    monkeypatch.setattr(project_sessions, "_opener", opened.append)

    app = create_app()
    store = app.state.api_auth
    store.marker_path.parent.mkdir(parents=True, exist_ok=True)
    store.marker_path.write_text("{}", encoding="utf-8")
    raw_cookie, _ = store._new_session("remote owner", via="google", owner_ref=owner_ref, owner_remote=True)
    d510_client = TestClient(app, **LOCAL)
    d510_client.cookies.set(store.cookie_name, raw_cookie)

    tailnet_listener = {"X-Nabla-Ingress": "tailnet", "X-Forwarded-For": "100.101.102.103", "X-Forwarded-Proto": "https"}
    d510_browser = {**_REMOTE_BROWSER, "Origin": public_origin}
    headers = {**tailnet_listener, **d510_browser}
    thread = fake.web_thread(project["clones"][0]["path"], running=True)
    base = f"/api/projects/{project['project_id']}/sessions"

    # 1. D510 tailnet 리스너 owner 세션은 네 라우트(+ Restore) 성공, open-folder 는 여전히 403
    created = d510_client.post(base, headers=headers, json={"agent": _claude_selection(), "where": "root", "text": "From D510", "requestKey": "d510-c"})
    assert created.status_code == 200, created.text
    tid = created.json()["threadId"]
    assert d510_client.post(f"{base}/{tid}/messages", headers=headers, json={"text": "More", "requestKey": "d510-m"}).status_code == 200
    assert d510_client.post(f"{base}/{tid}/stop", headers=headers, json={"requestKey": "d510-s"}).status_code == 200
    arch = d510_client.post(f"{base}/{tid}/archive", headers=headers, json={"archived": True, "requestKey": "d510-a"})
    assert arch.status_code == 200 and arch.json()["archived"] is True, arch.text
    rest = d510_client.post(f"{base}/{tid}/archive", headers=headers, json={"archived": False, "requestKey": "d510-r"})
    assert rest.status_code == 200 and rest.json()["archived"] is False, rest.text
    folder = d510_client.post(f"/api/projects/{project['project_id']}/open-folder", headers=headers)
    assert folder.status_code == 403 and folder.json()["error"]["code"] == "loopback_only"
    assert opened == []

    # 2. 잘못된 Origin(허용 목록 안이지만 NABLA_PUBLIC_ORIGIN 불일치) · fetch 모양 위반 · 사무실 LAN 리스너 -> 네 라우트 모두 거절, 엔진 쓰기 0건
    sent = len(fake.calls)
    _assert_all_writes_refused(d510_client, base, thread, {**tailnet_listener, **d510_browser, "Origin": wrong_origin},
                               "d510-wrong-origin", codes=(401, 403), expect_loopback_only=False)
    _assert_all_writes_refused(d510_client, base, thread, {**tailnet_listener, **d510_browser, "Sec-Fetch-Site": "same-site"}, "d510-bad-fetch")
    monkeypatch.setenv("NABLA_LAN_MODE", "lan")
    office_lan = {"X-Nabla-Ingress": "lan", "X-Forwarded-For": "192.168.10.50", "X-Forwarded-Proto": "https"}
    _assert_all_writes_refused(d510_client, base, thread, {**office_lan, **d510_browser}, "d510-lan", codes=(401, 403), expect_loopback_only=False)
    assert engine_writes(fake, sent) == []


def test_large_workspace_counts_once_and_checks_membership_outside_first_page(client, world, project):
    _, fake = world
    folder = project["clones"][0]["path"]
    oldest = fake.web_thread(folder, created_at=ago(21))
    for _ in range(101):
        fake.web_thread(folder, created_at=ago(2))
    projects_to_read = [project, *[{"project_id": f"p{i}", "clones": [{"path": f"/repo{i}"}]} for i in range(19)]]
    counted = project_sessions.session_counts(projects_to_read)
    assert len(counted["projects"]) == 20
    assert counted["projects"][project["project_id"]]["total"] == 102
    assert len([path for _, path, _ in fake.calls if path.endswith("/counts")]) == 1
    assert fake.folder_reads == []
    doc = sessions(client, project)
    assert doc["truncated"] and oldest not in {row["threadId"] for row in doc["rows"]}
    overview = project_sessions.overview(project)
    assert overview["sessions"]["total"] == 102 and overview["spendIncomplete"]
    assert project_sessions.find_row(project, oldest)["threadId"] == oldest
    many = {"project_id": "many", "clones": [{"path": f"/other{i}"} for i in range(5)] + project["clones"]}
    assert project_sessions.session_counts([many])["projects"]["many"]["total"] == 102
    assert project_sessions.find_row(many, oldest)["threadId"] == oldest
    with pytest.raises(chat_engine.EngineError, match="not in this project"):
        project_sessions.find_row(projects_to_read[1], oldest)
    project_sessions.archive(project, oldest, archived=True, request_key="older")
    assert project_sessions.find_row(project, oldest)["archived"]


def test_agent_catalog_is_built_once_for_a_page(world, project, monkeypatch):
    _, fake = world
    for _ in range(100):
        tid = fake.web_thread(project["clones"][0]["path"])
        fake.threads[tid]["agentId"] = "reviewer"
    calls = []
    from types import SimpleNamespace

    def catalog():
        calls.append(1)
        return [SimpleNamespace(agent_id="reviewer", summary={"name": "Reviewer"}, team=None)]

    monkeypatch.setattr(chat_engine, "engine_agents", catalog)
    rows = project_sessions.engine_sessions(project)["rows"]
    assert len(rows) == 100 and all(row["agentName"] == "Reviewer" for row in rows)
    assert len(calls) == 1


def test_usage_ties_one_pass_and_incomplete_spend(world, project, monkeypatch):
    from backend import tracking

    root, fake = world
    thread = fake.web_thread(project["clones"][0]["path"])
    stamp = ago(1)
    seed(root, [("usage.sample", stamp, {"agent_id": "engine", "turn": i + 1, "session_id": f"chat:{thread}",
                                        "source": "chat", "payload": {"tokens_total": 2, "cost_usd": 1}}) for i in range(13)])
    monkeypatch.setattr(project_sessions, "LEDGER_PAGE", 4)
    scans = []
    original = tracking._Ledger.records

    def records(ledger, *args):
        scans.append(1)
        yield from original(ledger, *args)

    monkeypatch.setattr(tracking._Ledger, "records", records)
    first = project_sessions.overview(project)
    assert first["spend"] == {"tokens": 26, "usd": 13} and not first["spendIncomplete"]
    assert len(scans) == 1
    monkeypatch.setattr(project_sessions, "LEDGER_PAGES", 2)
    project_sessions._forget_counts(project["project_id"])
    cut = project_sessions.overview(project)
    assert cut["spendIncomplete"] and cut["spend"] == {"tokens": None, "usd": None}

    def broken(**kwargs):
        yield [{"event_id": "first", "ts": stamp, "session_id": thread, "payload": {"tokens_total": 50}}], True
        raise OSError

    monkeypatch.setattr(tracking, "history_pages", broken)
    failed = project_sessions.overview(project)
    assert failed["spendIncomplete"] and failed["spend"]["tokens"] is None


@pytest.mark.parametrize("read", ["engine_sessions", "active_threads", "session_counts"])
def test_older_reads_cannot_repopulate_after_message(world, project, monkeypatch, read):
    _, fake = world
    thread = fake.web_thread(project["clones"][0]["path"])
    pid = project["project_id"]
    fn = "folder_counts" if read == "session_counts" else "folder_threads"
    original = getattr(engine_threads, fn)

    def interleaved(*args, **kwargs):
        previous = original(*args, **kwargs)
        project_sessions.message(project, thread, text="next", request_key="generation")
        return previous

    monkeypatch.setattr(engine_threads, fn, interleaved)
    getattr(project_sessions, read)([project] if read == "session_counts" else project)
    for cache in (project_sessions._count_cache, project_sessions._read_cache, project_sessions._threads_cache):
        assert pid not in cache

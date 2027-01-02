"""코딩 스레드(D761 · D763) - 연결한 비서가 Chat 의 스레드를 보고, 열고, 메시지를 보내는 길을 진짜 앱(`create_app()`) 위에서 끝까지 돌린다.

엔진은 가짜(`_engine_fake`)라 모델 · CLI 는 하나도 뜨지 않는다. 비서는 연결 열쇠로만 부르고, 물음을 받으면 제 사람의 답(`confirmation_id`)으로 다시 부른다(`Bot.asks` · `yes`).
Nabla 에서 기다리는 승인은 없다(`World.waiting`). 판정은 서버의 답과 가짜 엔진에 들어간 말로 잰다. PC Home 으로 온 원격 비서의 길은 `test_assistant_threads_remote.py` 가 잰다.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from _chat_engine_world import custom
from _engine_fake import Refused, engine_world, write_record
from _git_template import copy_empty_repo
from backend import (assistant_threads, atomic_io, audit, chat_engine, chat_operate, cli, connection_keys, engine_threads, pa_confirmation, reports, tasks,
                     workspace)
from backend.memory import settings as memory_settings
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth

ASKS = "confirmation_required"
DONT_ASK = {"permission_tier": "full_access"}
PERSONAL_THREADS_OFF = (
    "Coding threads are turned off for this connection. "
    "Ask the owner to open this assistant in Nabla (Agent Hub › Access) and choose Full access or Ask first"
)
PERSONAL_AGENT = (
    "This agent is not allowed for this connection. Pick one from thread_agents, or "
    "ask the owner to open this assistant in Nabla (Agent Hub › Access) and choose Full access or Ask first"
)
PERSONAL_PLAN_ONLY = (
    "This connection allows plan permission only. "
    "Ask the owner to open this assistant in Nabla (Agent Hub › Access) and choose Full access or Ask first"
)
PERSONAL_AGENT_UNUSABLE = (
    "You can read this thread, but its agent is not allowed or cannot run now. "
    "Ask the owner to open this assistant in Nabla (Agent Hub › Access) and choose Full access or Ask first"
)


class Bot:
    """연결 열쇠로만 부르는 비서. 부르는 것마다 상태 코드를 재고, 거절이면 그 문장을 돌려준다."""

    def __init__(self, world: "World", conn_id: str) -> None:
        self.world, self.id, self.calls = world, conn_id, 0
        self.key = connection_keys.issue(conn_id, session=True)["key"]

    def call(self, method: str, tail: str = "", *, expect: int = 200, **more):
        response = self.world.client.request(method, f"/api/connections/{self.id}/threads{tail}", headers={connection_keys.HEADER: self.key}, **more)
        assert response.status_code == expect, (response.status_code, response.text)
        return response.json() if expect == 200 else response.json()["detail"]

    def agents(self, **more):
        return self.call("GET", "/agents", **more)

    def list(self, expect: int = 200, **params):
        return self.call("GET", expect=expect, params=params or None)

    def read(self, thread: str, expect: int = 200, **params):
        return self.call("GET", f"/{thread}", expect=expect, params=params or None)

    def request_id(self) -> str:
        self.calls += 1
        return f"r-{self.calls}"

    def start(self, message: str = "Add a health check", *, request_id: str | None = None, agent_id: str = "claude", expect: int = 200, **more):
        return self.call("POST", expect=expect, json={"request_id": request_id or self.request_id(), "agent_id": agent_id, "message": message, **more})

    def send(self, thread: str, message: str = "Run the tests", *, request_id: str | None = None, expect: int = 200, **more):
        return self.call("POST", f"/{thread}/messages", expect=expect, json={"request_id": request_id or self.request_id(), "message": message, **more})

    def asks(self, send, *args, **more) -> dict:
        """이 부름은 시작하지 않고 사람에게 물을 말을 돌려준다."""
        asked = send(*args, **more)
        assert (asked["status"], asked["started"]) == (ASKS, False) and asked["question"] and asked["question_ko"], asked
        return asked

    def yes(self, send, *args, request_id: str | None = None, expect: int = 200, **more):
        """비서가 제 사람에게 물어 답을 받은 부름 - 물음을 받고 그 번호로 같은 요청을 다시 보낸다."""
        request_id = request_id or self.request_id()
        asked = self.asks(send, *args, request_id=request_id, **more)
        return send(*args, request_id=request_id, expect=expect, confirmation_id=asked["confirmation_id"], **more)

    def archive(self, thread: str, expect: int = 200, **body):
        return self.call("POST", f"/{thread}/archive", expect=expect, json=body or None)

    def stop(self, thread: str, expect: int = 200):
        return self.call("POST", f"/{thread}/stop", expect=expect)


class World:
    assistant = Bot

    def __init__(self, client: TestClient, root: Path, fake) -> None:
        self.client, self.root, self.fake, self.work = client, root, fake, root.parent / "work"
        copy_empty_repo(self.work / "repo")
        (self.work / "notes").mkdir()
        store = client.app.state.api_auth
        _, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest owner")
        self.owner = {"Cookie": f"{store.cookie_name}={raw}"}

    def connect(self, conn_id: str = "claude-duet", *, name: str = "Claude Duet", kind: str = "personal", on: bool = True, agents=("claude", "codex"),
                max_permission: str = "edits", **policy) -> Bot:
        """주인이 Coding threads 를 켠 연결 하나와 그 열쇠. `policy` 는 연결의 권한 단계 칸이다(적지 않으면 먼저 묻는 "Ask first")."""
        service = "claude-duet" if kind == "personal" else "claude"
        tasks.put_connection(conn_id, {"kind": kind, "service": service, "can": {"threads": on, "delegate": False},
                                       "allow": {"agents": list(agents), "max_permission": max_permission,
                                                 "workspace_roots": [{"name": "work", "path": str(self.work)}]}, **policy})
        if kind == "personal":
            reports.put_agent(f"{conn_id}-agent", {"name": name, "service": service, "connection": conn_id, "duties": []}, now=datetime.now(timezone.utc))
        return self.assistant(self, conn_id)

    def thread(self, title: str = "Fix the login redirect", *, folder: str = "repo", **more) -> str:
        """주인이 Chat 에서 연 스레드."""
        return self.fake.web_thread(str(self.work / folder), title, **more)

    def waiting(self) -> list:
        """주인이 Nabla 에서 정해야 하는 것 전부 - 시작 승인을 기다리는 일과 봇 대화다. 코딩 스레드의 요청은 여기에 서지 않는다."""
        jobs = self.client.get("/api/tasks", params={"status": "requested"}, headers=self.owner).json()["tasks"]
        chats = self.client.get("/api/chat/sessions", params={"operated": "true"}, headers=self.owner).json()["sessions"]
        return [*jobs, *[row for row in chats if row.get("status") == "pending_approval"]]


@pytest.fixture
def world(tmp_path, monkeypatch):
    root, fake = engine_world(tmp_path, monkeypatch)
    monkeypatch.setattr(assistant_threads, "_BURSTS", {})
    with TestClient(create_app()) as client:
        yield World(client, root, fake)


def allow(bot: Bot, **limits) -> None:
    """주인이 이 연결의 범위를 고친다."""
    conn = tasks.get_connection(bot.id)
    tasks.put_connection(bot.id, {**conn, "allow": {**conn["allow"], **limits}})


def later(monkeypatch, **delta) -> None:
    """요청의 나이를 재는 시계를 앞으로 돌린다."""
    real, ahead = chat_operate._now, timedelta(**delta)
    monkeypatch.setattr(chat_operate, "_now", lambda: real() + ahead)


# ── 보기 ────────────────────────────────────────────────────────────────────
def test_a_connection_sees_only_the_threads_of_its_folders(world):
    bot = world.connect()
    idle = world.thread()
    busy = world.thread("Ship the release", folder="notes", running=True, driver="codex")
    asks = world.thread("Rename the tables", waiting=True, runtime_mode="full-access")
    private = world.fake.web_thread(str(world.root.parent / "private"), "Salary notes")
    archived = world.thread("An old thread", archived=True)

    found = bot.list()
    rows = {row["thread_id"]: row for row in found["threads"]}
    assert set(rows) == {idle, busy, asks} and found["total"] == 3 and found["truncated"] is False
    assert {key: rows[idle][key] for key in ("title", "status", "agent", "workspace", "permission", "opened_by")} == {
        "title": "Fix the login redirect", "status": "idle", "agent": "Claude", "workspace": "work/repo", "permission": "ask", "opened_by": "owner"}
    assert (rows[busy]["status"], rows[busy]["workspace"], rows[busy]["agent"]) == ("running", "work/notes", "Codex")
    assert (rows[asks]["status"], rows[asks]["permission"]) == ("needs_owner", "full")
    assert [row["thread_id"] for row in bot.list(status="needs_owner,running")["threads"]] == [
        row["thread_id"] for row in found["threads"] if row["thread_id"] != idle]
    assert len(bot.list(limit=1)["threads"]) == 1 and bot.list(limit=1)["truncated"] is True
    assert bot.list(status="done", expect=400).startswith("status is a comma-separated list of")
    assert bot.list(limit=51, expect=400) == "limit must be a number from 1 to 50"

    assert bot.read(archived)["status"] == "archived"                                       # 목록에는 없지만 id 를 알면 읽는다
    for thread in (private, "no-such-thread"):                                              # 허락한 폴더 밖은 없는 스레드와 같은 말이다
        assert bot.read(thread, expect=404) == assistant_threads.NOT_FOUND
        assert bot.send(thread, expect=404) == assistant_threads.NOT_FOUND
        assert bot.archive(thread, expect=404) == bot.stop(thread, expect=404) == assistant_threads.NOT_FOUND
    assert str(world.work) not in json.dumps([found, bot.read(idle)]) and "Salary" not in json.dumps(found)


def test_threads_of_tasks_and_subagents_do_not_exist_for_a_connection(world):
    bot = world.connect()
    owned, helper = world.thread("A task's thread"), world.thread("A helper of another thread")
    write_record(thread_id=owned)
    world.fake.threads[owned]["sender"] = "nabla"
    world.fake.threads[helper]["subagent"] = True
    assert bot.list()["threads"] == []
    assert bot.read(owned, expect=404) == bot.read(helper, expect=404) == bot.send(owned, expect=404) == assistant_threads.NOT_FOUND


def test_reading_a_thread_gives_its_answers_and_its_conversation(world):
    bot = world.connect()
    thread = world.thread()
    world.fake._start_run(world.fake.threads[thread], {"messageId": "m-1", "text": f"Look at {world.work / 'repo' / 'app.py'}",
                                                       "createdBy": "user", "creationSource": "web"})
    world.fake.finish(thread, "The redirect loses the query. I fixed it.")

    plain = bot.read(thread)
    assert plain["status"] == "idle" and "messages" not in plain and plain["requests"] == []
    assert [(turn["status"], turn["answer"]) for turn in plain["turns"]] == [("completed", "The redirect loses the query. I fixed it.")]
    full = bot.read(thread, after=0)
    assert [(said["from"], said["text"]) for said in full["messages"]][1] == ("agent", "The redirect loses the query. I fixed it.")
    assert full["messages"][0]["from"] == "owner" and str(world.work) not in json.dumps(full)      # 로컬 경로는 싣지 않는다
    assert full["has_more"] is False and bot.read(thread, after=full["next_after"])["messages"] == []
    assert bot.read(thread, after="x", expect=400).startswith("after must be a whole number")
    assert bot.read(thread, wait_secs=31, expect=400) == "wait_secs must be a whole number from 0 to 30"


def test_a_long_conversation_is_read_page_by_page(world, monkeypatch):
    monkeypatch.setattr(assistant_threads, "PAGE", 3)
    bot = world.connect()
    thread = world.thread()
    for n in range(4):
        world.fake._start_run(world.fake.threads[thread], {"messageId": f"m-{n}", "text": f"Step {n}", "createdBy": "user", "creationSource": "web"})
        world.fake.finish(thread, f"Did {n}")
    said, after = [], 0
    for _ in range(5):
        page = bot.read(thread, after=after)
        said += [message["text"] for message in page["messages"]]
        after = page["next_after"]
        if not page["has_more"]:
            break
    assert said == [text for n in range(4) for text in (f"Step {n}", f"Did {n}")]


def test_a_thread_of_another_assistant_is_not_called_the_owners(world):
    dots, muse = world.connect("dots", name="Dots"), world.connect("muse", name="Muse")
    opened, owners = dots.yes(dots.start, workspace="work/repo")["thread_id"], world.thread()
    assert {row["thread_id"]: row["opened_by"] for row in muse.list()["threads"]} == {opened: "agent", owners: "owner"}
    assert (muse.read(opened)["opened_by"], dots.read(opened)["opened_by"]) == ("agent", "you")


# ── 열기 ────────────────────────────────────────────────────────────────────
def test_a_new_thread_is_asked_about_once_and_then_starts_at_once(world):
    bot = world.connect()
    want = {"workspace": "work/repo", "permission": "edits", "title": "Health check", "effort": "low", "request_id": "open"}
    message = "Add a health check\nand a test for it"
    asked = bot.asks(bot.start, message, **want)
    assert asked["question"].startswith('May I open the coding thread "Health check" in the work/repo folder with Claude (')
    assert asked["question"].endswith('Task: "Add a health check and a test for it". It can edit files in a new worktree.')    # 제목이 있어도 할 일이 함께 선다
    assert '제목: "Health check"' in asked["question_ko"] and '할 일: "Add a health check and a test for it"' in asked["question_ko"]
    assert (asked["execution"]["agent"], asked["execution"]["effort"]) == ("claude", "low")
    assert world.fake.threads == {} and bot.list()["threads"] == [] and world.waiting() == []        # 물음만으로는 아무 데도 남지 않는다

    opened = bot.start(message, **want, confirmation_id=asked["confirmation_id"])
    thread = opened["thread_id"]
    assert (opened["status"], opened["created"], opened["opened_by"], opened["agent"]) == ("running", True, "you", "Claude")
    assert opened["report_line"].endswith("effort=low") and world.waiting() == []                    # 물은 강도가 그대로 돌고 그대로 적힌다
    made = world.fake.threads[thread]
    assert (made["title"], made["createdBy"], made["runtimeMode"], made["interactionMode"], made["workspaceStrategy"]) == (
        "Health check", "user", "auto-accept-edits", "default", "worktree")
    assert world.fake.words(thread) == [message]
    said = world.fake.agent_words[0]
    assert said["from"] == {"address": "pa:claude-duet", "name": "Claude Duet", "runtimeMode": "auto-accept-edits", "interactionMode": "default"}
    # 첫 말은 만들기에 실려 간다 - 따로 보내면 새 worktree 가 서기 전에 프로젝트 폴더에서 돈다
    [create] = [body for method, path, body in world.fake.calls if method == "POST" and path == "/api/nabla/threads"]
    assert create["message"] == said and create["generateTitle"] is False
    assert not [path for method, path, _ in world.fake.calls if method == "POST" and path.endswith("/messages")]

    running = bot.read(thread)
    assert (running["status"], running["workspace"], running["worktree"], running["permission"]) == ("running", "work/repo", True, "edits")
    assert [ask["status"] for ask in running["requests"]] == ["sent"]
    world.fake.finish(thread, "Added GET /health and its test.")
    after = bot.read(thread, after=0)
    assert after["status"] == "idle" and after["turns"][-1]["answer"] == "Added GET /health and its test."
    assert [(m["from"], m["text"]) for m in after["messages"]] == [("you", message), ("agent", "Added GET /health and its test.")]
    audit.flush()
    [row] = audit.read(kind="assistant_thread_started")
    assert (row["actor"], row["connection"]) == ({"type": "connection", "id": "claude-duet"}, "claude-duet") and "health check" not in json.dumps(row)
    assert '"answered": "confirmed"' in json.dumps(row).replace('\\"', '"')                        # 어떻게 허락됐는지가 원장에 남는다


def test_the_question_does_not_repeat_the_period_of_the_work(world):
    bot = world.connect()
    asked = bot.asks(bot.start, "Read the files. Do not change them.")
    assert asked["question"].startswith("May I open a coding thread in an empty folder with Claude (")
    assert 'Task: "Read the files. Do not change them".' in asked["question"] and '할 일: "Read the files. Do not change them".' in asked["question_ko"]
    assert ".." not in asked["question"] + asked["question_ko"]


def test_a_thread_without_a_given_title_gets_one_from_its_first_message(world):
    bot = world.connect()
    bot.yes(bot.start, "Add a health check\nand a test for it")
    [create] = [body for method, path, body in world.fake.calls if method == "POST" and path == "/api/nabla/threads"]
    assert (create["title"], create["generateTitle"]) == ("Add a health check", True)


def test_a_turn_that_is_wrapping_up_does_not_call_for_the_owner(world):
    """엔진의 `waiting` 은 답을 마치고 체크포인트나 뒤에서 도는 명령을 기다리는 차례다 - 주인의 답이 필요한 것은 기다리는 요청이 있을 때뿐이다."""
    bot = world.connect()
    thread = world.thread(running=True)
    world.fake.finish(thread, "Fixed it.", status="waiting")
    seen = bot.read(thread)
    assert (seen["status"], "owner_must_answer" in seen) == ("running", False)
    assert [(turn["status"], turn["answer"]) for turn in seen["turns"]] == [("running", "Fixed it.")]
    assert [row["status"] for row in bot.list()["threads"]] == ["running"]

    asks = world.thread("Rename the tables", waiting=True)
    seen = bot.read(asks)
    assert (seen["status"], seen["owner_must_answer"], [turn["status"] for turn in seen["turns"]]) == (
        "needs_owner", ["Run a command"], ["needs_owner"])


def test_a_turn_that_did_not_end_well_says_why_and_what_to_do(world):
    """엔진이 실패한 까닭을 주지 않아도 비서에게 어디서 보고 무엇을 할지 알려 준다."""
    bot = world.connect()
    thread = world.thread(running=True)
    world.fake.finish(thread, status="failed")["finalText"] = None
    [turn] = bot.read(thread)["turns"]
    assert (turn["status"], turn["answer"], turn["reason"]) == ("failed", "", assistant_threads.TURN_FAILED)

    world.fake.inject(thread, "Go on")
    world.fake.finish(thread, "Fixed it.")
    assert "reason" not in bot.read(thread)["turns"][-1]
    world.fake.threads[thread]["runs"][-1]["status"] = "rolled_back"                 # 주인이 엔진의 화면에서 그 차례를 되돌렸다
    turn = bot.read(thread)["turns"][-1]
    assert (turn["status"], turn["answer"], turn["reason"]) == ("failed", "Fixed it.", assistant_threads.TURN_UNDONE)


def test_thread_get_explains_each_failure(world):
    bot = world.connect()
    thread = bot.yes(bot.start, workspace="work/repo")["thread_id"]
    problems = ["Usage limit reached.", "Your sign-in has expired.", "This model is disabled."]
    for i, problem in enumerate(problems):
        if i:
            world.fake.inject(thread, "Try again")
        world.fake.finish(thread, "", status="failed", problem=problem)
    turns = bot.read(thread)["turns"]
    assert [turn["reason"] for turn in turns] == [
        f"{problem}\nTell the owner. Once the issue is resolved, use thread_send to continue." for problem in problems]


@pytest.mark.parametrize("at", ["@", "%40"], ids=["plain", "encoded"])
@pytest.mark.parametrize("account", ["Ada+bot", "Q7x" * 12], ids=["alias", "key-like"])
def test_thread_get_redacts_the_failure_before_shortening_it(world, account, at):
    bot = world.connect()
    thread = world.thread(running=True)
    secret = "sk-" + "Q7x" * 24
    problem = (f"Sign-in expired for {account}{at}accounts.example.invalid\n"
               "C:\\Users\\Fiction\\secret.txt\n/home/fiction/private.txt\n" + "word " * 80 + secret + " retry " + "extra" * 200)
    world.fake.finish(thread, "", status="failed", problem=problem)
    reason = bot.read(thread)["turns"][0]["reason"]
    assert reason.startswith("Sign-in expired") and "retry" in reason and "thread_send" in reason
    hidden = ("Ada", "accounts.example", "@", "%40", "Users", "Fiction", "secret.txt", "/home", "fiction", "private.txt", "Q7x", "extra")
    assert not any(part in reason for part in hidden)
    assert len(reason) < 600


@pytest.mark.parametrize(("said", "shown"), [
    ("Sign-in expired for pat%40%65xample.invalid", "Sign-in expired for <email>"),
    ("Sign-in expired for " + "%ED%99%8D" * 8 + "%40example.invalid", "Sign-in expired for <email>"),
    ("GET https://registry.npmjs.org/%40scope%2Fpackage failed", "GET https://registry.npmjs.org/%40scope%2Fpackage failed"),
], ids=["encoded domain", "long encoded name", "package"])
def test_an_address_in_a_link_is_hidden_and_a_package_is_not_one(said, shown):
    assert assistant_threads._failure_reason({"problem": said}, None).splitlines()[0] == shown


def test_turns_without_a_usable_problem_keep_the_old_reason():
    for fields in ({}, {"problem": None}, {"problem": ""}, {"problem": "  \n"}, {"problem": {"message": "bad"}}):
        [turn] = assistant_threads._turns({"runs": [{"status": "failed", **fields}]}, None)
        assert turn["reason"] == assistant_threads.TURN_FAILED
    [undone] = assistant_threads._turns({"runs": [{"status": "rolled_back", "problem": "Old error"}]}, None)
    assert undone["reason"] == assistant_threads.TURN_UNDONE


def test_a_failure_outside_the_allowed_folders_stays_private(world):
    bot, other = world.connect(), world.connect("muse", name="Muse")
    thread = bot.yes(bot.start, workspace="work/repo")["thread_id"]
    world.fake.finish(thread, "", status="failed", problem="Private model disabled.")
    allow(other, workspace_roots=[])
    assert other.read(thread, expect=404) == assistant_threads.NOT_FOUND


@pytest.mark.parametrize("body, status, says", [
    ({"agent_id": "agy"}, 403, PERSONAL_AGENT),
    ({"agent_id": "nobody"}, 403, PERSONAL_AGENT),
    ({"permission": "full"}, 400, chat_operate.PERMISSION_HINT),
    ({"workspace": "elsewhere"}, 403, None),
    ({"workspace": "work/../private"}, 400, None),
    ({"workspace": "work/notes", "worktree": True}, 400, assistant_threads.NOT_GIT),
    ({"workspace": "work/no-such-folder"}, 400, assistant_threads.NO_FOLDER),
    ({"workspace": "work/no-such-folder", "permission": "edits", "worktree": True}, 400, assistant_threads.NO_FOLDER),
    ({"worktree": "yes"}, 400, "worktree must be true or false"),
    ({"model": "no-such-model"}, 400, None),
    ({"title": "  "}, 400, "title must be a short text that is not empty"),
    ({"message": "  "}, 400, None),
    ({"command": "rm -rf"}, 400, None),
])
def test_a_request_outside_the_limits_is_refused_before_any_question(world, body, status, says):
    bot = world.connect()
    message = body.pop("message", "Add a health check")
    said = bot.start(message, expect=status, **body)
    assert says is None or said == says
    assert world.fake.threads == {}


def test_a_connection_with_plan_only_access_cannot_ask_for_edits(world):
    bot = world.connect(max_permission="plan")
    assert bot.start(permission="edits", expect=403) == PERSONAL_PLAN_ONLY
    opened = bot.yes(bot.start, workspace="work/repo")
    made = world.fake.threads[opened["thread_id"]]
    assert (made["interactionMode"], made["workspaceStrategy"]) == ("plan", "root")


def test_the_options_name_agents_models_and_folders_without_paths(world):
    bot = world.connect(max_permission="plan")
    out = bot.agents()
    rows = {row["agent_id"]: row for row in out["agents"]}
    assert set(rows) == {"claude", "codex"} and rows["claude"]["models"] and rows["claude"]["default_model"]
    assert out["workspaces"] == ["work"] and out["permissions"] == ["plan"]
    assert "ask your person in your own chat before a new thread" in out["approval"] and "Inbox" not in out["approval"]
    assert str(world.work) not in json.dumps(out)

    world.fake.instances = [row for row in world.fake.instances if row["instanceId"] != "codex"]
    assert next(row for row in bot.agents()["agents"] if row["agent_id"] == "codex")["unavailable"]


# ── 묻고 답 받기 ─────────────────────────────────────────────────────────────
def test_an_answer_works_once_for_that_connection_and_that_request(world):
    bot, other = world.connect(), world.connect("dots", name="Dots")
    asked = bot.asks(bot.start, request_id="r-1")
    answer = {"confirmation_id": asked["confirmation_id"]}
    assert "different request" in bot.start("Delete the tests", request_id="r-1", expect=400, **answer)       # 다른 말에는 쓸 수 없다
    assert "different connection" in other.start(request_id="r-1", expect=403, **answer)
    assert "Unknown or expired" in bot.start(request_id="r-1", confirmation_id="pac_" + "0" * 32, expect=400)
    assert world.fake.threads == {}
    assert bot.start(request_id="r-1", **answer)["status"] == "running"
    assert "already been used" in bot.start(request_id="r-2", expect=409, **answer) and len(world.fake.threads) == 1


def test_the_same_request_is_one_thread_and_one_message(world):
    bot = world.connect()
    first = bot.yes(bot.start, request_id="r-1")
    again = bot.start(request_id="r-1")                                                    # 되풀이는 다시 묻지 않는다
    assert (again["thread_id"], again["created"], again["status"]) == (first["thread_id"], False, "running") and len(world.fake.threads) == 1
    assert bot.start("Something else", request_id="r-1", expect=409) == chat_operate.REQUEST_REUSED
    assert bot.send(first["thread_id"], request_id="r-1", expect=409) == chat_operate.REQUEST_REUSED

    for _ in range(3):
        bot.send(first["thread_id"], "And the docs", request_id="r-2")
    assert world.fake.words(first["thread_id"]) == ["Add a health check", "And the docs"]


def test_the_first_message_to_the_owners_thread_is_asked_about_and_lands_as_the_bots_words(world):
    bot = world.connect()
    thread = world.thread("Fix the login redirect")
    asked = bot.asks(bot.send, thread, "Please also cover logout", request_id="say")
    assert asked["question"].startswith("May I message Claude") and asked["question"].endswith(
        'in the coding thread "Fix the login redirect" in the work/repo folder? Message: "Please also cover logout". '
        "It asks you in Nabla before it edits or runs commands.")
    assert '메시지: "Please also cover logout".' in asked["question_ko"]
    assert world.fake.words(thread) == []
    sent = bot.send(thread, "Please also cover logout", request_id="say", confirmation_id=asked["confirmation_id"])
    assert (sent["status"], sent["opened_by"], sent["created"]) == ("running", "owner", True)
    assert world.fake.words(thread) == ["Please also cover logout"]
    assert world.fake.agent_words[0]["from"]["runtimeMode"] == "approval-required"          # 받는 스레드의 접근을 넓히지 않는다

    assert bot.send(thread, "Then open a pull request")["requests"][-1]["status"] == "sent"  # 한 번 답한 스레드에는 다시 묻지 않는다
    assert world.fake.words(thread) == ["Please also cover logout", "Then open a pull request"] and world.waiting() == []


def test_an_answered_thread_takes_messages_until_its_access_or_model_changes(world):
    bot = world.connect()
    thread = world.thread()
    bot.yes(bot.send, thread, "One")
    assert bot.send(thread, "Two")["requests"][-1]["status"] == "sent"

    world.fake.threads[thread]["runtimeMode"] = "full-access"                               # 주인이 접근을 넓혔다 - 다시 묻는다
    assert bot.asks(bot.send, thread, "Three")["question"].endswith("It has full access.")
    world.fake.threads[thread]["runtimeMode"] = "approval-required"
    assert bot.send(thread, "Four")["requests"][-1]["status"] == "sent"
    world.fake.switch_model(thread, "claude-opus-5-5")                                      # 다른 모델은 다른 비용이다
    bot.asks(bot.send, thread, "Five")
    assert world.fake.words(thread) == ["One", "Two", "Four"]

    other = world.thread("Another thread")                                                  # 답은 그 스레드 하나의 것이다
    bot.asks(bot.send, other, "Hello")


def test_another_effort_is_another_cost_and_asks_again(world):
    bot, thread = world.connect(), world.thread()
    world.fake.threads[thread]["effort"] = "low"
    bot.yes(bot.send, thread, "One")
    assert bot.send(thread, "Two")["requests"][-1]["status"] == "sent"
    world.fake.threads[thread]["effort"] = "high"
    asked = bot.asks(bot.send, thread, "Three")
    assert asked["execution"]["effort"] == "high" and world.fake.words(thread) == ["One", "Two"]


def test_a_thread_of_an_agent_that_is_not_allowed_is_read_but_never_messaged(world, monkeypatch):
    """사람의 답 하나가 연결의 범위를 넓히지 않는다 - 허락하지 않은 에이전트에게는 묻지도 않고 거절한다."""
    thread = world.thread("Runs on Claude")
    for bot in (world.connect(agents=("codex",)), world.connect("dots", name="Dots", agents=("codex",), **DONT_ASK)):
        assert bot.read(thread)["title"] == "Runs on Claude"
        assert bot.send(thread, "Go on", expect=403) == PERSONAL_AGENT_UNUSABLE

    bot = world.connect("muse", name="Muse")
    bot.yes(bot.send, thread, "One")
    allow(bot, agents=["codex"])                                                            # 답을 받은 뒤에 주인이 그 에이전트를 거뒀다
    assert bot.send(thread, "Two", expect=403) == PERSONAL_AGENT_UNUSABLE
    allow(bot, agents=["claude", "codex"])
    check = SignInCheck(monkeypatch, lasts=9)                                               # 앱이 막 떠 아직 모른다 - 거절이 아니라 잠시 뒤에 다시다
    assert bot.send(thread, "Two", expect=503) == assistant_threads.SIGN_IN_PENDING
    check.left = 0
    assert bot.send(thread, "Two")["requests"][-1]["status"] == "sent" and world.fake.words(thread) == ["One", "Two"]


def test_a_lowered_limit_asks_again_about_a_thread_above_it(world):
    bot = world.connect()
    thread = bot.yes(bot.start, workspace="work/repo", permission="edits")["thread_id"]
    allow(bot, max_permission="plan")
    bot.asks(bot.send, thread, "Go on")
    bot.yes(bot.send, thread, "Go on")
    assert bot.send(thread, "And the docs")["requests"][-1]["status"] == "sent"             # 낮춘 뒤에 한 답은 그 뒤의 말을 덮는다


def test_a_yes_is_for_the_access_the_question_described(world):
    bot, thread = world.connect(), world.thread()
    asked = bot.asks(bot.send, thread, "Go on", request_id="r-1")
    assert asked["question"].endswith("It asks you in Nabla before it edits or runs commands.")
    world.fake.threads[thread]["runtimeMode"] = "full-access"                               # 묻고 답하는 사이에 주인이 넓혔다
    assert "different request" in bot.send(thread, "Go on", request_id="r-1", confirmation_id=asked["confirmation_id"], expect=400)
    assert world.fake.words(thread) == []


def test_a_new_worktree_is_never_swapped_for_the_owners_folder(world, monkeypatch):
    """물음은 새 worktree 라고 했다. 그 사이 git 이 한 번 읽지 못했다고 주인의 폴더에서 고치지 않는다."""
    bot = world.connect()
    want = {"workspace": "work/repo", "permission": "edits", "request_id": "open"}
    asked = bot.asks(bot.start, **want)
    assert asked["question"].endswith("It can edit files in a new worktree.")
    git, broken = workspace._git, [True]
    monkeypatch.setattr(workspace, "_git", lambda *args, **more: (
        subprocess.CompletedProcess(args, 128, "", "fatal: index file corrupt") if broken else git(*args, **more)))
    answer = {"confirmation_id": asked["confirmation_id"]}
    assert bot.start(**want, **answer, expect=503) == assistant_threads.GIT_UNREADABLE and world.fake.threads == {}
    broken.clear()
    opened = bot.start(**want, **answer)
    assert world.fake.threads[opened["thread_id"]]["workspaceStrategy"] == "worktree"

    plain = bot.yes(bot.start, workspace="work/notes", permission="edits")                  # 저장소가 아닌 폴더는 처음부터 그 폴더에서 돈다
    assert world.fake.threads[plain["thread_id"]]["workspaceStrategy"] == "root" and "worktree" not in plain


@pytest.mark.parametrize("change, says", [
    ("access", assistant_threads.CHANGED), ("model", assistant_threads.CHANGED), ("effort", assistant_threads.CHANGED), ("limit", assistant_threads.CHANGED),
    ("agent", PERSONAL_AGENT_UNUSABLE)])
def test_a_message_that_waited_for_chat_is_not_sent_over_what_the_owner_changed_meanwhile(world, change, says):
    bot, thread = world.connect(), world.thread()
    world.fake.failing = Refused(503, "engine_starting", "Chat is starting.")
    bot.yes(bot.send, thread, "Go on", expect=503)
    if change == "model":
        world.fake.switch_model(thread, "claude-opus-5-5")
    elif change in ("access", "effort"):
        world.fake.threads[thread].update({"runtimeMode": "full-access"} if change == "access" else {"effort": "high"})
    else:
        allow(bot, **({"max_permission": "plan"} if change == "limit" else {"agents": ["codex"]}))
    world.fake.failing = None
    ask = bot.read(thread)["requests"][-1]
    assert (ask["status"], ask["reason"]) == ("failed", says) and world.fake.words(thread) == []


def test_work_that_waited_unasked_is_not_started_after_the_owner_turned_asking_on(world):
    bot = world.connect(**DONT_ASK)
    world.fake.failing = Refused(503, "engine_starting", "Chat is starting.")
    bot.start(expect=503)
    [row] = bot.list(status="queued")["threads"]
    tasks.set_connection_permission_tier(bot.id, pa_confirmation.ASK_FIRST)
    world.fake.failing = None
    seen = bot.read(row["thread_id"])
    assert (seen["status"], seen["requests"][-1]["reason"]) == ("failed", assistant_threads.CHANGED) and world.fake.threads == {}


def test_an_agent_without_a_model_of_its_own_opens_on_the_one_chat_gives_it(world):
    custom("reviewer")
    chat_engine.write_setting("reviewer", enabled=True, ceiling="edits")
    world.fake.agent("reviewer")
    bot = world.connect(agents=("reviewer",))
    opened = bot.yes(bot.start, agent_id="reviewer")
    made = world.fake.threads[opened["thread_id"]]
    assert (opened["status"], made["agentId"], opened["model"]) == ("running", "reviewer", made["model"]) and made["model"]
    assert bot.send(opened["thread_id"], "And the docs")["requests"][-1]["status"] == "sent"
    assert bot.start(agent_id="reviewer", model="claude-opus-5-5", expect=400) == assistant_threads.OWN_MODEL_ONLY


def test_a_yes_that_was_shown_but_not_used_up_works_again_for_the_same_request(world, monkeypatch):
    bot = world.connect()
    asked = bot.asks(bot.start, request_id="r-1")
    answer = {"confirmation_id": asked["confirmation_id"]}

    def full_disk(*args, **more):
        raise tasks.StartRefused(503, "The disk is full")

    with monkeypatch.context() as broken:
        broken.setattr(assistant_threads, "_submit", full_disk)                             # 답은 적혔고 요청은 적히지 못했다
        assert bot.start(request_id="r-1", expect=503, **answer) == "The disk is full"
    assert "already been used" in bot.start(request_id="r-2", expect=409, **answer)         # 다른 요청의 답이 되지는 않는다
    assert bot.start(request_id="r-1", **answer)["status"] == "running" and len(world.fake.threads) == 1


@pytest.mark.parametrize("words", ["Go on", "Delete the tests"])
def test_the_same_request_at_the_same_moment_is_one_message(world, monkeypatch, words):
    """두 부름이 함께 "아직 없는 요청" 을 본다 - 먼저 적힌 것이 이기고, 늦은 쪽은 제가 만들었다고 말하지 않는다. 글이 다르면 거절이다."""
    bot, thread = world.connect(**DONT_ASK), world.thread()
    room, won = assistant_threads._room, []

    def overtaken(caller):
        monkeypatch.setattr(assistant_threads, "_room", room)
        won.append(bot.send(thread, "Go on", request_id="r-1"))
        return room(caller)

    monkeypatch.setattr(assistant_threads, "_room", overtaken)
    late = bot.send(thread, words, request_id="r-1", expect=200 if words == "Go on" else 409)
    assert won[0]["created"] is True and world.fake.words(thread) == ["Go on"]
    assert late["created"] is False if words == "Go on" else late == chat_operate.REQUEST_REUSED


def test_an_answered_request_waits_for_the_engine_and_runs_once(world, monkeypatch):
    bot = world.connect()
    world.fake.failing = Refused(503, "engine_starting", "Chat is starting.")
    said = bot.yes(bot.start, request_id="r-1", expect=503)
    assert said.endswith("Try again in a moment with the same request_id")
    [row] = bot.list(status="queued")["threads"]                                            # 엔진이 받지 못해도 요청은 남아 읽힌다
    thread = row["thread_id"]
    assert thread not in world.fake.threads
    world.fake.failing = None
    assert bot.read(thread)["status"] == "running"                                          # 비서가 따라 읽을 때 시작한다 - 다시 묻지 않는다
    assert bot.start(request_id="r-1")["thread_id"] == thread and world.fake.words(thread) == ["Add a health check"]

    world.fake.failing = Refused(503, "engine_starting", "Chat is starting.")
    bot.yes(bot.start, "Too late", request_id="r-2", expect=503)
    [late] = bot.list(status="queued")["threads"]
    world.fake.failing = None
    later(monkeypatch, minutes=31)
    assert bot.read(late["thread_id"])["status"] == "expired" and late["thread_id"] not in world.fake.threads


class SignInCheck:
    """앱이 막 떠 아직 로그인을 확인하지 못한 에이전트. 첫 확인은 `lasts` 번 기다린 뒤에 끝난다."""

    def __init__(self, monkeypatch, *, lasts: int) -> None:
        self.left, self.waits, real = lasts, 0, engine_threads.target_for
        monkeypatch.setattr(assistant_threads.chat_engines, "settle_first_checks", self.wait)
        monkeypatch.setattr(engine_threads, "target_for", lambda agent_id: (
            (None, {"code": "account_unverified", "message": "Checking sign-in"}) if self.left else real(agent_id)))

    def wait(self) -> None:
        self.waits += 1
        self.left = max(0, self.left - 1)


def test_the_first_sign_in_check_after_a_start_is_waited_for(world, monkeypatch):
    bot = world.connect()
    check = SignInCheck(monkeypatch, lasts=1)
    assert all("unavailable" not in row for row in bot.agents()["agents"]) and check.waits == 1       # 에이전트가 둘이어도 한 번 기다린다
    check.left = 1
    assert bot.yes(bot.start)["status"] == "running" and check.waits == 2


def test_a_slow_sign_in_check_says_what_to_do_and_keeps_the_answer(world, monkeypatch):
    bot = world.connect()
    asked = bot.asks(bot.start, request_id="r-1")
    check = SignInCheck(monkeypatch, lasts=9)
    assert {row["unavailable"] for row in bot.agents()["agents"]} == {assistant_threads.SIGN_IN_PENDING}
    assert bot.start(request_id="r-1", confirmation_id=asked["confirmation_id"], expect=503) == assistant_threads.SIGN_IN_PENDING
    check.left = 0
    assert bot.start(request_id="r-1", confirmation_id=asked["confirmation_id"])["status"] == "running"

    world.fake.failing = Refused(503, "engine_starting", "Chat is starting.")
    bot.yes(bot.start, "And the docs", request_id="r-2", expect=503)
    [late] = bot.list(status="queued")["threads"]
    world.fake.failing, check.left = None, 9                                                # 앱이 다시 떠 로그인을 확인하는 동안에도 답한 요청은 남는다
    assert bot.read(late["thread_id"])["status"] == "queued"
    check.left = 0
    assert bot.read(late["thread_id"])["status"] == "running"


def test_a_refusal_of_the_engine_closes_the_request_with_its_reason(world):
    bot = world.connect()
    thread = world.thread()
    world.fake.failing = Refused(409, "thread_reserved", "This thread takes no messages from other agents.")
    assert bot.yes(bot.send, thread, "Go on", expect=409) == "This thread takes no messages from other agents."
    world.fake.failing = None
    ask = bot.read(thread)["requests"][-1]
    assert (ask["status"], ask["reason"]) == ("failed", "This thread takes no messages from other agents.") and world.fake.words(thread) == []


def test_a_folder_that_went_away_is_a_refusal_the_bot_can_read(world):
    """엔진은 이 거절에 422 를 쓴다. 비서에게 422 의 문장은 가지 않고(값을 되비출 수 있는 상태다), 짝지은 PC 를 지나면 "보냈는지 모르니 같은 번호로 다시 하라" 가 됐다. 엔진의 문장에는 경로가 있다."""
    bot, thread = world.connect(), world.thread()
    folder = world.work / "drafts"
    folder.mkdir()
    want = {"workspace": "work/drafts", "request_id": "open"}
    answer = bot.asks(bot.start, **want)["confirmation_id"]
    folder.rmdir()
    assert bot.start(**want, confirmation_id=answer, expect=400) == assistant_threads.NO_FOLDER

    world.fake.failing = Refused(422, "workspace_unusable", f"The worktree {world.work} could not be made again.")
    assert bot.yes(bot.start, workspace="work/repo", expect=409) == assistant_threads.FOLDER_UNUSABLE
    assert bot.yes(bot.send, thread, "Go on", expect=409) == assistant_threads.FOLDER_UNUSABLE
    ask = bot.read(thread)["requests"][-1]
    assert (ask["status"], ask["reason"]) == ("failed", assistant_threads.FOLDER_UNUSABLE)


@pytest.mark.parametrize("change", ["off", "folder", "agent"])
def test_what_the_owner_took_back_while_the_bot_was_asking_stays_closed(world, change):
    bot = world.connect()
    want = {"workspace": "work/repo", "permission": "edits", "request_id": "r-1"}
    answer = {"confirmation_id": bot.asks(bot.start, **want)["confirmation_id"]}
    conn = tasks.get_connection(bot.id)
    allow = {**conn["allow"], **({"workspace_roots": []} if change == "folder" else {}), **({"agents": ["codex"]} if change == "agent" else {})}
    tasks.put_connection(bot.id, {**conn, "allow": allow, "can": {**conn["can"], "threads": change != "off"}})
    assert bot.start(**want, **answer, expect=403)
    assert world.fake.threads == {}


def test_a_connection_made_again_under_the_same_id_does_not_inherit_threads(world):
    bot = world.connect()
    thread = bot.yes(bot.start)["thread_id"]
    tasks.connection_path(bot.id).unlink()
    time.sleep(1.1)                                                                         # 연결의 나이는 초 단위다
    again = world.connect()
    assert again.read(thread, expect=404) == assistant_threads.NOT_FOUND


# ── 묻지 않는 연결 ───────────────────────────────────────────────────────────
def test_a_connection_set_to_dont_ask_starts_and_messages_at_once_inside_its_limits(world):
    bot = world.connect(**DONT_ASK)
    opened = bot.start(workspace="work/repo", permission="edits")
    assert opened["status"] == "running"
    assert bot.send(opened["thread_id"], "And the docs")["requests"][-1]["status"] == "sent"

    inside = world.thread("In its limits")
    above = world.thread("Has full access", runtime_mode="full-access")
    assert bot.send(inside, "Go on")["requests"][-1]["status"] == "sent"
    assert bot.asks(bot.send, above, "Go on")["question"].endswith("It has full access.")   # 연결의 상한보다 넓은 스레드는 그래도 묻는다
    assert world.fake.words(above) == [] and world.waiting() == []


def test_a_choice_made_before_coding_threads_existed_covers_chats_only(world):
    """D763 앞의 스위치는 대화만 묻지 않는다고 약속했다 - 업데이트가 비서를 더 세게 만들지 않는다. 주인이 다시 고르면 코딩 스레드도 묻지 않는다."""
    bot = world.connect(**DONT_ASK)
    doc = tasks.get_connection(bot.id)
    assert doc.pop("full_access_scope") == {"work": "all"}                                  # 지금의 화면에서 고른 것은 일 전부다
    atomic_io.write_json(tasks.connection_path(bot.id), doc)
    seen = bot.agents()
    assert seen["permission_tier"] == pa_confirmation.ASK_FIRST and "ask your person in your own chat before a new thread" in seen["approval"]
    bot.asks(bot.start)
    bot.asks(bot.send, world.thread(), "Go on")
    tasks.set_connection_permission_tier(bot.id, pa_confirmation.DONT_ASK)
    assert bot.start()["status"] == "running" and bot.agents()["permission_tier"] == pa_confirmation.DONT_ASK


def test_going_back_to_ask_first_asks_once_about_a_thread_opened_without_a_question(world):
    bot = world.connect(**DONT_ASK)
    thread = bot.start()["thread_id"]
    tasks.set_connection_permission_tier(bot.id, "supervised_strict", session=True)
    bot.yes(bot.send, thread, "And the docs")
    assert bot.send(thread, "And the tests")["requests"][-1]["status"] == "sent"


@pytest.mark.parametrize("old", ["supervised_session", "auto"])
def test_the_tiers_of_an_older_build_ask_first(world, old):
    bot = world.connect(permission_tier=old)
    bot.asks(bot.start)
    assert bot.agents()["permission_tier"] == pa_confirmation.ASK_FIRST and world.fake.threads == {}


def test_a_connection_that_is_not_an_assistant_asks_too(world):
    """코딩 스레드에는 Nabla 에서 기다리는 승인이 없다 - 비서가 아니라고 적힌 연결과 이 PC 의 에이전트도 제 사람에게 묻는다."""
    for bot in (world.connect(personal_assistant=False), world.connect("codex-pc", kind="local")):
        assert bot.yes(bot.start)["status"] == "running"
    assert len(world.fake.threads) == 2 and world.waiting() == []


# ── 한도 ────────────────────────────────────────────────────────────────────
def test_limits_are_told_before_an_answer_is_spent(world, monkeypatch):
    bot = world.connect()
    answer = {"confirmation_id": bot.asks(bot.start, "The last one", request_id="r-last")["confirmation_id"]}
    threads = [bot.yes(bot.start, f"Work {n}")["thread_id"] for n in range(assistant_threads.RUNNING_MAX)]
    assert bot.start("One more", expect=429) == assistant_threads.TOO_MANY_RUNNING         # 시작하지 못할 일을 묻게 하지 않는다
    assert bot.start("The last one", request_id="r-last", expect=429, **answer) == assistant_threads.TOO_MANY_RUNNING
    world.fake.finish(threads[0])
    assert bot.start("The last one", request_id="r-last", **answer)["status"] == "running"  # 자리가 나면 같은 답으로 된다


def test_a_connection_cannot_flood_threads_or_messages(world, monkeypatch):
    bot = world.connect(**DONT_ASK)
    threads = [bot.start(f"Work {n}")["thread_id"] for n in range(assistant_threads.RUNNING_MAX)]
    assert bot.start("One more", expect=429) == assistant_threads.TOO_MANY_RUNNING
    world.fake.finish(threads[0])
    assert bot.start("One more")["status"] == "running"

    monkeypatch.setattr(assistant_threads, "BURST", 0)
    assert bot.send(threads[0], "Again", expect=429) == assistant_threads.TOO_FAST


# ── 보관 · 멈춤 · 거두기 ─────────────────────────────────────────────────────────
def test_a_connection_archives_and_restores_only_its_own_finished_threads(world):
    bot = world.connect(**DONT_ASK)
    thread = bot.start()["thread_id"]
    assert bot.archive(thread, expect=409) == assistant_threads.STILL_WORKING
    world.fake.finish(thread)
    assert bot.archive(thread)["status"] == "archived" and world.fake.threads[thread]["archived"] is True
    assert bot.list()["threads"] == [] and bot.send(thread, expect=409) == assistant_threads.ARCHIVED
    assert bot.archive(thread, archived=False)["status"] == "idle"

    owners = world.thread()
    assert bot.archive(owners, expect=403) == assistant_threads.NOT_YOURS and world.fake.threads[owners]["archived"] is False
    assert bot.archive(thread, archived="no", expect=400) == "The body holds archived (true or false)"


def test_archiving_a_thread_that_never_started_withdraws_the_request(world):
    bot = world.connect()
    world.fake.failing = Refused(503, "engine_starting", "Chat is starting.")
    bot.yes(bot.start, expect=503)
    [row] = bot.list()["threads"]
    assert bot.archive(row["thread_id"])["status"] == "withdrawn"
    world.fake.failing = None
    assert bot.read(row["thread_id"])["status"] == "withdrawn" and bot.list()["threads"] == [] and world.fake.threads == {}


def test_a_connection_stops_only_the_turn_its_own_message_started(world):
    bot = world.connect(**DONT_ASK)
    thread = bot.start()["thread_id"]
    assert bot.stop(thread)["status"] == "idle"
    assert world.fake.threads[thread]["runs"][-1]["status"] == "interrupted"

    world.fake._start_run(world.fake.threads[thread], {"messageId": "m-9", "text": "Now do this", "createdBy": "user", "creationSource": "web"})
    assert bot.send(thread, "And this")["requests"][-1]["status"] == "sent"                # 주인의 차례에 말을 얹었을 뿐이다
    assert bot.stop(thread, expect=409) == assistant_threads.NOT_YOUR_TURN
    assert world.fake.threads[thread]["runs"][-1]["status"] == "running"

    owners = world.thread(running=True)
    assert bot.stop(owners, expect=403) == assistant_threads.NOT_YOURS


def _between(monkeypatch, world, change):
    """비서가 도는 차례를 본 뒤, 멈춤이 엔진에 닿기 바로 앞에 `change` 가 한 번 일어난다."""
    real, left = engine_threads.stop_thread, [change]

    def stop_thread(*args, **more):
        if left:
            left.pop()()
        return real(*args, **more)

    monkeypatch.setattr(engine_threads, "stop_thread", stop_thread)


def test_a_turn_the_person_starts_meanwhile_is_not_stopped(world, monkeypatch):
    """확인한 차례가 그사이 끝나고 사람의 차례가 시작했으면, 사람의 차례는 그대로 돈다."""
    bot = world.connect(**DONT_ASK)
    thread = bot.start()["thread_id"]

    def person_writes():
        world.fake.finish(thread)
        world.fake._start_run(world.fake.threads[thread], {"messageId": "m-9", "text": "Now do this", "createdBy": "user", "creationSource": "web"})

    _between(monkeypatch, world, person_writes)
    assert bot.stop(thread, expect=409) == assistant_threads.NOT_YOUR_TURN
    assert [run["status"] for run in world.fake.threads[thread]["runs"]] == ["completed", "running"]


def test_a_turn_that_ends_meanwhile_needs_no_stop(world, monkeypatch):
    bot = world.connect(**DONT_ASK)
    thread = bot.start()["thread_id"]
    _between(monkeypatch, world, lambda: world.fake.finish(thread))
    assert bot.stop(thread)["status"] == "idle"
    assert [run["status"] for run in world.fake.threads[thread]["runs"]] == ["completed"]


def test_a_removed_connection_stops_nothing(world):
    bot = world.connect(**DONT_ASK)
    thread = bot.start()["thread_id"]
    connection_keys.revoke(bot.id)
    bot.stop(thread, expect=401)
    assert world.fake.threads[thread]["runs"][-1]["status"] == "running"


def test_stopping_withdraws_a_message_that_still_waits(world):
    bot = world.connect()
    owners = world.thread(running=True)
    world.fake.failing = Refused(503, "engine_starting", "Chat is starting.")
    bot.yes(bot.send, owners, "Never mind", expect=503)
    stopped = bot.stop(owners)
    world.fake.failing = None
    assert [ask["status"] for ask in stopped["requests"]] == ["withdrawn"] and stopped["status"] == "running"
    assert bot.read(owners)["status"] == "running" and world.fake.words(owners) == []


# ── 기다리기 · 문 · 글 ───────────────────────────────────────────────────────────
def test_waiting_ends_when_the_agent_finishes(world):
    bot = world.connect(**DONT_ASK)
    thread = bot.start()["thread_id"]
    began = time.monotonic()
    assert bot.read(thread, wait_secs=1)["status"] == "running" and time.monotonic() - began >= 1
    timer = threading.Timer(0.6, lambda: world.fake.finish(thread, "Done."))
    began = time.monotonic()
    timer.start()
    seen = bot.read(thread, wait_secs=20)
    timer.join()
    assert (seen["status"], seen["turns"][-1]["answer"]) == ("idle", "Done.") and time.monotonic() - began < 10
    assert bot.read(thread, wait_secs=20)["status"] == "idle"                              # 쉬는 스레드는 기다리지 않는다


@pytest.mark.parametrize("own", [True, False], ids=["own", "owners"])
def test_a_wait_does_not_answer_for_a_folder_closed_meanwhile(world, own):
    bot = world.connect(**DONT_ASK)
    thread = bot.start(workspace="work/repo")["thread_id"] if own else world.thread(running=True)
    assert bot.read(thread)["status"] == "running"
    timer = threading.Timer(0.3, lambda: allow(bot, workspace_roots=[]))
    timer.start()
    assert bot.read(thread, wait_secs=1, expect=404) == assistant_threads.NOT_FOUND
    timer.join()


def test_a_wait_does_not_answer_a_key_taken_back_meanwhile(world):
    bot = world.connect()
    thread = world.thread(running=True)
    assert bot.read(thread)["status"] == "running"

    def take_back() -> None:
        connection_keys.revoke(bot.id)
        world.fake.finish(thread, "Fixed it.")

    timer = threading.Timer(0.3, take_back)
    timer.start()
    bot.read(thread, wait_secs=5, expect=401)
    timer.join()


def _while_reading(monkeypatch, act, *, nth: int = 1) -> None:
    """`nth` 번째로 엔진이 스레드를 읽어 주고 나서, 그 답이 나가기 전에 한 번 한다."""
    peek, reads = engine_threads.peek, []

    def read(thread_id, **more):
        doc = peek(thread_id, **more)
        reads.append(thread_id)
        if len(reads) == nth:
            act()
        return doc

    monkeypatch.setattr(engine_threads, "peek", read)


def test_a_read_does_not_answer_a_key_taken_back_meanwhile(world, monkeypatch):
    bot = world.connect()
    thread = world.thread()
    _while_reading(monkeypatch, lambda: connection_keys.revoke(bot.id))
    bot.read(thread, expect=401)


@pytest.mark.parametrize("waits", [False, True], ids=["first read", "read after a wait"])
def test_a_read_does_not_answer_for_a_folder_closed_meanwhile(world, monkeypatch, waits):
    bot = world.connect()
    thread = world.thread(running=waits)
    _while_reading(monkeypatch, lambda: allow(bot, workspace_roots=[]), nth=2 if waits else 1)
    timer = threading.Timer(0.3, lambda: world.fake.finish(thread, "Fixed it.") if waits else None)
    timer.start()
    assert bot.read(thread, wait_secs=5, expect=404) == assistant_threads.NOT_FOUND
    timer.join()


def test_a_wait_names_the_folder_as_it_is_allowed_now(world):
    bot = world.connect()
    thread = world.thread(running=True)
    assert bot.read(thread)["workspace"] == "work/repo"
    timer = threading.Timer(0.3, lambda: allow(bot, workspace_roots=[{"name": "site", "path": str(world.work / "repo")}]))
    timer.start()
    assert bot.read(thread, wait_secs=1)["workspace"] == "site"
    timer.join()


def test_the_tools_are_closed_until_the_owner_turns_them_on(world):
    bot = world.connect(on=False)
    assert bot.list(expect=403) == connection_keys.NOT_ENABLED
    other = world.connect("dots", name="Dots")
    refused = world.client.get(f"/api/connections/{other.id}/threads", headers={connection_keys.HEADER: bot.key})
    assert refused.status_code == 403
    with pytest.raises(tasks.Forbidden) as off:                                            # 열쇠의 문을 지나도 처리기가 다시 잰다
        assistant_threads.connection(bot.id)
    assert str(off.value) == PERSONAL_THREADS_OFF
    token = {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}
    turned = world.client.put(f"/api/connections/{bot.id}", headers=token, json={**tasks.get_connection(bot.id), "can": {"threads": True}})
    assert turned.status_code == 403 and turned.json()["detail"] == tasks.THREADS_SESSION_ONLY


def test_the_command_line_turns_the_tools_on_and_off(world, capsys):
    def run(*argv):
        code = cli.main(["connections", *argv])
        said = capsys.readouterr()
        return code, said.out, said.err

    bot = world.connect(on=False)
    assert run("set", bot.id, "--threads", "on") == (0, f"updated connection {bot.id}: coding threads on\n", "")
    assert bot.list()["threads"] == []
    assert run("set", bot.id, "--threads", "on")[1] == f"connection {bot.id} already has that access; nothing changed\n"
    assert run("set", bot.id, "--threads", "off")[1] == f"updated connection {bot.id}: coding threads off\n"
    assert bot.list(expect=403) == connection_keys.NOT_ENABLED

    assert run("add", "watcher", "--threads")[0] == 0                                      # 위임하지 않고 코딩 스레드만 쓰는 연결
    can = tasks.get_connection("watcher")["can"]
    assert (can["threads"], can["delegate"]) == (True, False)
    assert run("add", "svc", "--kind", "service", "--agent", "codex")[0] == 0
    code, _, said = run("set", "svc", "--threads", "on")
    assert code == 2 and tasks._CAN_KIND_HINT["threads"] in said and tasks.get_connection("svc")["can"]["threads"] is False
    assert run("add", "research-scan-a", "--research-scan", "--threads")[0] == 2


def test_a_computer_without_chat_says_so(world, monkeypatch):
    bot = world.connect()
    monkeypatch.setattr(engine_threads, "configured", lambda: False)
    assert bot.list(expect=409) == bot.start(expect=409) == bot.agents(expect=409) == assistant_threads.NOT_SET_UP


def test_secrets_and_hidden_letters_never_pass_through(world):
    bot = world.connect()
    secret = "sk-" + "Q7x" * 12
    thread = world.thread(f"Use {secret}")
    world.fake._start_run(world.fake.threads[thread], {"messageId": "m-1", "text": "Go", "createdBy": "user", "creationSource": "web"})
    world.fake.finish(thread, f"The key is {secret}")
    assert secret not in json.dumps([bot.list(), bot.read(thread, after=0)])

    hidden = f"Add a check{chr(0x200B)}{chr(0x202E)} here"                                     # 사람이 보는 물음과 에이전트가 읽는 글이 같다
    assert '"Add a check here"' in bot.asks(bot.start, hidden)["question"]
    assert world.fake.words(bot.yes(bot.start, hidden)["thread_id"]) == ["Add a check here"]


def test_nabla_keeps_no_copy_of_a_message_it_handed_over(world):
    bot = world.connect()
    bot.yes(bot.start, "Check every page. " * 600)
    [record] = (world.root / "inbox" / assistant_threads.RECORDS).glob("*.json")
    [entry] = json.loads(record.read_text(encoding="utf-8"))["callers"].values()
    [ask] = entry["asks"].values()
    assert (ask["state"], ask["answered"], "text" in ask) == ("sent", "confirmed", False) and "Check every page. Check" not in json.dumps(entry["asks"])


def test_what_an_assistant_said_in_an_empty_folder_does_not_become_the_owners_memory(world, monkeypatch):
    bot = world.connect(**DONT_ASK)
    scratch, project, owners = bot.start()["thread_id"], bot.start(workspace="work/repo")["thread_id"], world.thread()
    assert [assistant_threads.scratch(thread) for thread in (scratch, project, owners)] == [True, False, False]

    engine = {"id": chat_engine.CONNECTION_ID, "kind": "local", "can": {"chat_engine": True, "memory_read": True, "memory_write": True}}
    monkeypatch.setattr(memory_settings, "enabled", lambda tier: True)
    said = {"turnId": "t-1", "agentId": "basic:claude", "prompt": "Remember that I live in Seoul", "finalOutput": "Noted. You live in Seoul."}
    assert chat_engine.memory_capture(engine, {"threadId": scratch, **said}) == {"status": "assistant_thread"}

    def unreadable(path):
        raise PermissionError("locked")

    monkeypatch.setattr(assistant_threads, "_load", unreadable)                             # 누가 열었는지 읽지 못하면 저장하지 않는 쪽이다
    assert chat_engine.memory_capture(engine, {"threadId": owners, **said}) == {"status": "assistant_thread"}


def test_the_question_names_the_agent_and_model(world):
    bot = world.connect()
    asked = bot.asks(bot.start, agent_id="codex")
    assert asked["execution"]["model"] == "gpt-5.5-codex" and "with Codex (gpt-5.5-codex" in asked["question"]
    assert pa_confirmation.CONFIRMATION_ID_RE.fullmatch(asked["confirmation_id"]) and "Inbox" not in json.dumps(asked)


ACCESS = "/api/connect/assistant-access"


def test_only_a_local_owner_can_give_existing_assistants_access_once(world, monkeypatch):
    from backend import ingress

    bot = world.connect(max_permission="plan", full_access_scope={"work": "all"}, **DONT_ASK)
    other = world.connect("other")
    world.connect("regular", kind="local")
    pending = world.client.get(ACCESS, headers=world.owner).json()["pending"]
    assert set(pending) == {"local:" + bot.id, "local:" + other.id}
    assert bot.start(permission="edits", expect=403) == PERSONAL_PLAN_ONLY
    choice = {"pending": pending, "access": "full"}
    for headers in ({}, {connection_keys.HEADER: bot.key}, {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}):
        assert world.client.put(ACCESS, headers=headers, json=choice).status_code in (401, 403)
    with monkeypatch.context() as lan:
        lan.setattr(ingress, "is_lan", lambda scope: True)
        assert world.client.put(ACCESS, headers=world.owner, json=choice).status_code == 403
    assert not tasks.get_connection(bot.id).get("assistant_access")
    after = world.connect("later")
    assert world.client.put(ACCESS, headers=world.owner, json=choice).json()["pending"] == ["local:" + after.id]
    assert all(tasks.get_connection(b.id)["assistant_access"] == "full" for b in (bot, other))
    assert "assistant_access" not in tasks.get_connection("regular")
    assert world.client.put(ACCESS, headers=world.owner, json={"pending": ["local:later"], "access": "keep"}).json()["pending"] == []
    assert world.client.get(ACCESS, headers=world.owner).json()["pending"] == []
    assert bot.agents()["permissions"] == ["plan", "edits"]
    assert tasks.get_connection(bot.id)["can"]["terminal"] and tasks.get_connection(bot.id)["can"]["browser"]
    assert world.client.put(ACCESS, headers=world.owner, json={"access": "ask", "target": "local:" + bot.id}).status_code == 200
    assert world.client.put(ACCESS, headers=world.owner, json=choice).json()["pending"] == []
    assert not tasks.get_connection(bot.id)["can"]["terminal"]
    bot.asks(bot.start, permission="edits")
    after.asks(after.start)


@pytest.mark.parametrize("choice", ["full", "ask"])
def test_assistant_access_uses_the_saved_agent_and_basic_runtime_without_an_inbox_step(world, choice):
    bot = world.connect(max_permission="plan", agents=())
    tasks.set_assistant_access(bot.id, choice)
    custom("reviewer")
    chat_engine.write_setting("reviewer", enabled=True, ceiling="edits", delegatable=False)
    world.fake.agent("reviewer", ceiling="auto-accept-edits")
    assert {"reviewer", "claude", "codex"} <= {a["agent_id"] for a in bot.agents()["agents"]}
    for agent, mode in (("reviewer", "auto-accept-edits"), ("codex", "full-access")):
        want = {"agent_id": agent, "workspace": "work/repo", "request_id": "open-" + agent}
        opened = bot.start(**want) if choice == "full" else bot.yes(bot.start, **want)
        thread = opened["thread_id"]
        assert world.fake.threads[thread]["runtimeMode"] == mode
        assert world.fake.agent_words[-1]["from"]["runtimeMode"] == mode
        assert bot.start(**want)["created"] is False
        world.fake.finish(thread)
        assert bot.send(thread, "Continue")["requests"][-1]["status"] == "sent"
        world.fake.finish(thread)
    assert not world.waiting()
    for verb, url in (("POST", "/spend/approvals/example/approve"), ("GET", f"/connections/{bot.id}/key"),
                      ("DELETE", "/personal-agents/reviewer"), ("POST", "/approvals/example/allow"),
                      ("POST", "/people/invites"), ("PUT", "/connect/assistant-access")):
        response = world.client.request(verb, "/api" + url, headers={connection_keys.HEADER: bot.key}, json={"access": "full"})
        assert response.status_code in (401, 403), (verb, url, response.status_code)
    if choice == "full":
        tasks.set_assistant_access(bot.id, "ask")
        bot.asks(bot.send, thread)
    tasks.revoke_connection(bot.id)
    assert world.client.get(f"/api/connections/{bot.id}/threads", headers={connection_keys.HEADER: bot.key}).status_code in (401, 403)


@pytest.mark.parametrize("choice", ["full", "ask"])
@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("stale_choice", [False, True])
def test_plan_limit_requires_a_new_answer_for_an_existing_thread(world, choice, running, stale_choice):
    bot = world.connect()
    tasks.set_assistant_access(bot.id, choice)
    want = {"agent_id": "codex", "workspace": "work/repo"}
    opened = bot.start(**want) if choice == "full" else bot.yes(bot.start, **want)
    thread = opened["thread_id"]
    assert world.fake.threads[thread]["runtimeMode"] == "full-access"
    if not running:
        world.fake.finish(thread)
    before = list(world.fake.words(thread))
    if stale_choice:
        # 옛 판이 선택을 거두지 않고 상한만 저장한 파일도 다음 부름에서 지킨다.
        doc = tasks.get_connection(bot.id)
        doc["allow"]["max_permission"] = "plan"
        atomic_io.write_json(tasks.connection_path(bot.id), doc)
    else:
        allow(bot, max_permission="plan")
    bot.start(**want, permission="edits", expect=403)
    bot.asks(bot.send, thread, "Continue")
    assert world.fake.words(thread) == before
    if not stale_choice:
        assert tasks.get_connection(bot.id)["assistant_access"] == "keep"


@pytest.mark.parametrize("save", ["put-list", "cli-list", "put-tool", "cli-tool", "memory", "mode", "tier"])
def test_narrowing_assistant_access_retires_the_choice(world, save):
    bot = world.connect()
    tasks.set_assistant_access(bot.id, "full")
    doc = tasks.get_connection(bot.id)
    if save == "put-list":
        allow(bot, all=False, agents=["codex"])
    elif save == "cli-list":
        tasks.set_connection_access(bot.id, everything=False)
    elif save == "put-tool":
        tasks.put_connection(bot.id, {**doc, "can": {**doc["can"], "routines": False}})
    elif save == "cli-tool":
        tasks.set_connection_access(bot.id, routines=False)
    elif save == "memory":
        tasks.set_connection_memory(bot.id, "none")
    elif save == "mode":
        tasks.set_connection_pa_mode(bot.id, auto_mode=False)
    else:
        tasks.set_connection_permission_tier(bot.id, pa_confirmation.ASK_FIRST)
    saved = tasks.get_connection(bot.id)
    assert saved["assistant_access"] == "keep"
    assert not saved["can"]["terminal"] and not saved["can"]["browser"]


def test_an_unchanged_access_policy_keeps_the_choice(world):
    bot = world.connect()
    tasks.set_assistant_access(bot.id, "full")
    tasks.put_connection(bot.id, tasks.get_connection(bot.id))
    tasks.set_connection_access(bot.id, account_label="Office")
    assert tasks.get_connection(bot.id)["assistant_access"] == "full"


def test_expired_and_unrecognized_assistant_access_never_starts_unasked(world):
    bot = world.connect(max_permission="plan")
    tasks.set_assistant_access(bot.id, "full", expires="2020-01-01T00:00:00Z")
    assert not tasks.get_connection(bot.id)["can"]["browser"]
    bot.asks(bot.start, permission="edits")
    for unexpected in ("newer", True, []):
        doc = {**pa_confirmation.access_fields("full"), "assistant_access": unexpected}
        assert pa_confirmation.normalize_permission_tier(doc) == pa_confirmation.ASK_FIRST
    legacy = {"kind": "personal", "permission_tier": "full_access", "full_access_scope": {"work": "all"}}
    assert pa_confirmation.assistant_access(legacy) is None
    doc = tasks.put_connection("legacy", {**legacy, "assistant_access": "full"})
    assert "assistant_access" not in doc


def test_refusals_point_assistants_to_agent_hub_and_local_apps_to_settings(world):
    """개인 비서에게는 Agent Hub › Access 를, 이 PC 의 보통 앱에게는 Settings › Agent access 와 스위치 이름을 안내한다."""
    world.connect("assistant-off", kind="personal", on=False)
    world.connect("local-off", kind="local", on=False)
    with pytest.raises(tasks.Forbidden) as off_pa:
        assistant_threads.connection("assistant-off")
    with pytest.raises(tasks.Forbidden) as off_local:
        assistant_threads.connection("local-off")
    assert "Agent Hub › Access" in str(off_pa.value) and "Full access or Ask first" in str(off_pa.value)
    assert "Settings › Agent access" not in str(off_pa.value)
    assert "Coding threads" in str(off_local.value) and "Settings › Agent access" in str(off_local.value)
    assert "Agent Hub" not in str(off_local.value)

    pa = world.connect("assistant", kind="personal", max_permission="plan", agents=("codex",))
    app = world.connect("local-app", kind="local", max_permission="plan", agents=("codex",))
    thread = world.thread("Runs on Claude")
    pa_messages = [
        str(off_pa.value),
        pa.start(agent_id="claude", expect=403),
        pa.start(agent_id="codex", permission="edits", expect=403),
        pa.start(agent_id="codex", workspace="elsewhere", expect=403),
        pa.send(thread, "Go on", expect=403),
    ]
    local_messages = [
        str(off_local.value),
        app.start(agent_id="claude", expect=403),
        app.start(agent_id="codex", permission="edits", expect=403),
        app.start(agent_id="codex", workspace="elsewhere", expect=403),
        app.send(thread, "Go on", expect=403),
    ]
    for msg in pa_messages:
        assert "Agent Hub › Access" in msg and "Full access or Ask first" in msg and "Settings › Agent access" not in msg
        assert len(msg) <= 220 and "\u2013" not in msg
    for msg in local_messages:
        assert "Settings › Agent access" in msg and "Agent Hub" not in msg
        assert len(msg) <= 220 and "\u2013" not in msg

    chosen = world.connect("chosen", kind="personal", agents=("codex",))
    tasks.set_assistant_access(chosen.id, "full")
    for msg in (chosen.start(agent_id="nobody", expect=403), chosen.start(agent_id="codex", workspace="elsewhere", expect=403)):
        assert msg.endswith("sk the owner to turn it on or add it in Nabla") and "Access" not in msg        # 이미 고른 것을 다시 고르라고 하지 않는다

    reserved = pa.start(agent_id="del", expect=403)
    assert "design assistants cannot be used" in reserved and "Agent Hub" not in reserved and "Settings › Agent access" not in reserved
    full_refused = pa.start(agent_id="codex", permission="full", expect=400)
    assert "full is never available" in full_refused and "Agent Hub" not in full_refused and "Settings › Agent access" not in full_refused

"""코딩 스레드끼리의 메일이 받는 스레드의 차례를 여는가(D759) — 메일함(`network_mail.engine_*`)부터 가짜 엔진의 대화까지.

가짜 엔진은 받은 말을 틀 없이 남긴다(틀은 포크의 계약 시험이 잰다). 시험의 스레드 둘은 사람이 Chat 에서 연 것이고, 메시지 도구를 쓴 적이 없다. 엔진이 부르는 HTTP
길(`/api/connections/{id}/engine/network/*`)과 앱의 수명은 `test_the_engine_routes_...` · `test_the_app_...` 가 잰다.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from _chat_engine_world import custom
from _engine_fake import Refused, engine_world, nabla_door
from backend import agent_trust, audit, chat_engine, connection_keys, network_mail, tasks, thread_delivery
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth

DOWN = Refused(502, "engine_failed", "The fake engine could not write the message.")
AGENT_OFF = Refused(409, "instance_disabled", 'Provider instance "codex" is disabled for project p.')


class World:
    """엔진 하나와 그 엔진의 스레드들. `team` · `send` · `inbox` · `status` 는 그 스레드의 에이전트가 부르는 도구다."""

    def __init__(self, root: Path, fake) -> None:
        self.root, self.fake, self.sends = root, fake, 0

    def team(self, thread: str, **params):
        return network_mail.engine_team(thread, **params)

    def member(self, thread: str, other: str):
        return next((m for m in self.team(thread)["members"] if m["address"] == f"thread:{other}"), None)

    def send(self, thread: str, to: str, message: str, *, reply_to: str | None = None, request_id: str | None = None):
        self.sends += 1
        body = {"to": to, "message": message, "request_id": request_id or f"r-{self.sends}", **({"reply_to": reply_to} if reply_to else {})}
        return network_mail.engine_send(thread, body)[0]

    def inbox(self, thread: str, ack: list[str] | None = None):
        return network_mail.engine_take_inbox(thread, ack)

    def status(self, thread: str, mail: str):
        return network_mail.engine_status(thread, [mail])["messages"][0]

    def says(self, assistant: str, to: str, message: str, *, reply_to: str | None = None):
        """주인의 비서가 자기 도구 `send_message` 로 보낸다."""
        self.sends += 1
        body = {"to": to, "message": message, "request_id": f"r-{self.sends}", **({"reply_to": reply_to} if reply_to else {})}
        return network_mail.send(tasks.get_connection(assistant), body)[0]


@pytest.fixture
def world(tmp_path, monkeypatch):
    root, fake = engine_world(tmp_path, monkeypatch)
    monkeypatch.setattr(agent_trust, "_CACHE", {})
    return World(root, fake)


@pytest.fixture
def pair(world):
    """서로 다른 프로젝트의 두 스레드 - Claude 와 Codex, 같은 권한이다."""
    return world, world.fake.web_thread("C:/work/api", "Fix the login redirect"), world.fake.web_thread("C:/work/web", "Build the settings page", driver="codex")


def trust(root: Path, *, messages: bool) -> None:
    path = root / "config" / "agent-trust.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": 1, "open_messages": messages}), encoding="utf-8")
    agent_trust._CACHE.clear()


# ── 목록 ────────────────────────────────────────────────────────────────────
def test_a_thread_sees_every_open_thread_before_any_of_them_used_messages(pair):
    world, a, b = pair
    archived = world.fake.web_thread("C:/work/old", "An old thread", archived=True)
    team = world.team(a)

    me = team["members"][0]
    assert (me["address"], me["you"], me["tier"]) == (f"thread:{a}", True, "push")
    other = next(m for m in team["members"] if m["address"] == f"thread:{b}")
    assert (other["name"], other["agent"], other["workspace"], other["status"], other["tier"], other["you"]) == (
        "Build the settings page", "Codex", "web", "idle", "push", False)
    assert f"thread:{archived}" not in {m["address"] for m in team["members"]}
    assert "C:/work" not in json.dumps(team)                                    # 폴더 이름만 싣는다


def test_the_list_tells_who_is_busy_and_finds_threads_beyond_the_recent_ones(world, monkeypatch):
    monkeypatch.setattr(network_mail, "THREADS_LISTED", 2)
    a = world.fake.web_thread("C:/work/api", "Me", created_at="2026-11-18T01:00:00Z")
    old = world.fake.web_thread("C:/work/docs", "Write the handbook", created_at="2026-11-10T01:00:00Z")
    busy = world.fake.web_thread("C:/work/web", "Busy one", running=True)
    waits = world.fake.web_thread("C:/work/ops", "Waits for a yes", waiting=True)

    team = world.team(a)
    rows = {m["address"]: m for m in team["members"]}
    assert rows[f"thread:{busy}"]["status"] == "running"
    assert rows[f"thread:{waits}"]["status"] == "waiting_for_owner"
    assert f"thread:{old}" not in rows and team["total"] == 4
    assert [m["address"] for m in world.team(a, filter_text="handbook")["members"]] == [f"thread:{old}"]
    world.fake.finish(busy, status="waiting")                                   # 답을 마치고 뒷정리하는 차례는 주인을 기다리지 않는다
    assert next(m for m in world.team(a)["members"] if m["address"] == f"thread:{busy}")["status"] == "running"


def test_personal_agents_are_never_pushed_out_of_the_list_by_threads(world, monkeypatch):
    monkeypatch.setattr(network_mail, "TEAM_MAX", 5)
    tasks.put_connection("claude-duet", {"kind": "personal", "service": "claude-duet", "tenant": "claude-duet", "can": {"messages": True}})
    threads = [world.fake.web_thread("C:/work/api", f"Thread {n}") for n in range(8)]
    members = world.team(threads[0])["members"]
    assert members[1]["address"] == "pa:claude-duet" and members[1]["tier"] == "pull"
    assert len(members) == 5


# ── 배달 ────────────────────────────────────────────────────────────────────
def test_a_message_starts_an_idle_thread_and_its_answer_starts_the_sender(pair):
    world, a, b = pair
    asked = world.send(a, f"thread:{b}", "Which port does the web app use?")
    assert (asked["state"], asked["tier"], asked["delivery"]) == ("handed", "push", "started")
    assert "finish your turn" in asked["note"]
    assert world.fake.words(b) == ["Which port does the web app use?"]
    words = world.fake.agent_words[0]
    assert words["from"] == {"threadId": a} and words["networkMessageId"] == asked["id"] and words["mode"] == "auto"
    assert "inReplyTo" not in words and "answer" not in words
    assert world.inbox(b)["messages"] == []                                     # 대화에 있는 말은 메일함에 다시 오지 않는다

    answered = world.send(b, f"thread:{a}", "5173", reply_to=asked["id"])
    assert answered["delivery"] == "started"
    assert world.fake.words(a) == ["5173"]
    assert world.fake.agent_words[1]["inReplyTo"] == asked["id"] and world.fake.agent_words[1]["answer"] is True
    assert world.status(a, asked["id"])["state"] == "replied"


def test_a_running_thread_reads_the_message_in_its_turn(pair):
    world, a, _ = pair
    busy = world.fake.web_thread("C:/work/web", "Busy one", running=True)
    sent = world.send(a, "Busy one", "Use the new endpoint")
    assert (sent["to"], sent["delivery"], sent["state"]) == (f"thread:{busy}", "steered", "handed")
    assert world.fake.words(busy) == ["Use the new endpoint"]


def test_status_follows_the_turn_the_message_started(pair):
    world, a, b = pair
    mail = world.send(a, f"thread:{b}", "Run the tests")["id"]
    assert [world.status(a, mail)[k] for k in ("state", "delivery", "turn")] == ["handed", "started", "running"]
    world.fake.ask(b)
    assert world.status(a, mail)["turn"] == "waiting_for_owner"
    world.fake.threads[b]["requests"].clear()
    world.fake.finish(b, "All green")
    done = world.status(a, mail)
    assert (done["state"], done["turn"]) == ("read", "completed") and done["read_at"]
    assert "turn" not in world.status(a, mail)                                   # 읽음으로 적힌 뒤에는 엔진에 묻지 않는다


def test_a_failed_turn_is_told_and_is_not_read(pair):
    world, a, b = pair
    mail = world.send(a, f"thread:{b}", "Run the tests")["id"]
    world.fake.finish(b, "", status="failed")
    seen = world.status(a, mail)
    assert (seen["state"], seen["turn"]) == ("handed", "failed")


def test_one_message_reaches_several_threads(pair):
    world, a, b = pair
    c = world.fake.web_thread("C:/work/docs", "Write the handbook")
    out = world.send(a, f"thread:{b}, Write the handbook, thread:nobody", "The API moved to v2")
    assert (out["state"], out["sent"], out["refused"]) == ("partial", 2, 1)
    assert [(m["state"], m.get("delivery"), m.get("code")) for m in out["messages"]] == [
        ("handed", "started", None), ("handed", "started", None), ("refused", None, "out_of_scope")]
    assert world.fake.words(b) == world.fake.words(c) == ["The API moved to v2"]


def test_a_repeated_request_sends_nothing_twice_and_tells_how_it_stands(pair):
    world, a, b = pair
    first = world.send(a, f"thread:{b}", "Which port?", request_id="same")
    world.send(b, f"thread:{a}", "5173", reply_to=first["id"])
    again = world.send(a, f"thread:{b}", "Which port?", request_id="same")
    assert (again["id"], again["state"], again["delivery"]) == (first["id"], "replied", "started")
    assert world.fake.words(b) == ["Which port?"]


def test_a_thread_waiting_in_its_inbox_gets_the_message_there_and_not_as_a_turn(pair, monkeypatch):
    world, a, b = pair
    taken = []

    def awaited(thread_id):
        if thread_id == b and not taken:
            taken.append(world.inbox(b)["messages"])                            # 기다리던 도구 호출이 깨어나 가져간다
            return True
        return False

    monkeypatch.setattr(network_mail, "awaited", awaited)
    sent = world.send(a, f"thread:{b}", "Which port?")
    assert [m["text"] for m in taken[0]] == ["Which port?"]
    assert (sent["state"], sent["delivery"]) == ("handed", "received")
    assert world.fake.words(b) == []


def test_two_threads_with_one_title_are_told_apart_by_address(pair):
    world, a, b = pair
    twin = world.fake.web_thread("C:/work/docs", "Build the settings page")
    refused = world.send(a, "Build the settings page", "Which port?")
    assert (refused["state"], refused["code"]) == ("refused", "ambiguous") and "thread:<id>" in refused["note"]
    assert world.send(a, f"thread:{twin}", "Which port?")["delivery"] == "started"
    assert world.fake.words(b) == []


# ── 차례를 열지 않는 때 ──────────────────────────────────────────────────────
def test_a_broader_thread_keeps_the_message_in_its_inbox_unless_it_asked(world):
    careful = world.fake.web_thread("C:/work/api", "Careful")
    free = world.fake.web_thread("C:/work/web", "Free", runtime_mode="full-access")

    held = world.send(careful, f"thread:{free}", "Delete the old branch")
    assert (held["state"], held["delivery"]) == ("queued", "inbox")
    assert "broader permissions" in held["note"] and world.fake.words(free) == []
    assert [m["text"] for m in world.inbox(free)["messages"]] == ["Delete the old branch"]

    asked = world.send(free, f"thread:{careful}", "Is the branch merged?")
    assert asked["delivery"] == "started"
    first = world.send(careful, f"thread:{free}", "Yes, yesterday", reply_to=asked["id"])
    assert first["delivery"] == "started" and world.fake.words(free) == ["Yes, yesterday"]
    second = world.send(careful, f"thread:{free}", "Now delete it", reply_to=asked["id"])
    assert second["delivery"] == "inbox" and world.fake.words(free) == ["Yes, yesterday"]


@pytest.fixture
def dots(world):
    tasks.put_connection("dot", {"kind": "personal", "service": "chatgpt", "tenant": "dot", "can": {"messages": True}})
    return "dot"


@pytest.mark.parametrize("mode", ["auto-accept-edits", "full-access"])
def test_an_assistants_first_answer_starts_the_thread_that_asked(world, dots, mode):
    a = world.fake.web_thread("C:/work/api", "Release", runtime_mode=mode)
    asked = world.send(a, "Dots", "Is the announcement ready?")
    assert (asked["state"], asked["to"]) == ("queued", "pa:dot")
    assert [m["text"] for m in network_mail.take_inbox(tasks.get_connection(dots))["messages"]] == ["Is the announcement ready?"]

    answer = world.says(dots, f"thread:{a}", "Yes, it is in the drafts", reply_to=asked["id"])
    assert (answer["state"], answer["tier"], answer["delivery"]) == ("handed", "push", "started")
    assert "waits in your inbox" in answer["note"]
    assert world.fake.words(a) == ["Yes, it is in the drafts"]
    sent = world.fake.agent_words[-1]
    assert sent["from"] == {"address": "pa:dot", "name": network_mail.display_name(tasks.get_connection(dots)),
                            "runtimeMode": "approval-required", "interactionMode": "plan"}
    assert (sent["inReplyTo"], sent["answer"]) == (asked["id"], True)
    seen = network_mail.status(tasks.get_connection(dots), [answer["id"]])["messages"][0]
    assert (seen["delivery"], seen["turn"]) == ("started", "running")
    assert world.status(a, asked["id"])["state"] == "replied"

    again = world.says(dots, f"thread:{a}", "And publish it", reply_to=asked["id"])                 # 물은 것은 하나다 - 둘째 말은 차례를 열지 않는다
    assert (again["state"], again["tier"]) == ("queued", "pull") and "starts no turn" in again["note"]
    assert world.fake.words(a) == ["Yes, it is in the drafts"]
    assert [m["text"] for m in world.inbox(a)["messages"]] == ["And publish it"]


def test_an_assistant_that_was_not_asked_starts_nothing_and_learns_how_to(world, dots):
    a = world.fake.web_thread("C:/work/api", "Release")
    unknown = world.says(dots, f"thread:{a}", "Start the release")
    assert unknown["code"] == "out_of_scope" and "thread_send" not in unknown["note"]
    world.team(a)
    left = world.says(dots, f"thread:{a}", "Start the release")
    assert (left["state"], left["tier"]) == ("queued", "pull") and "starts no turn" in left["note"] and "thread_send" not in left["note"]
    assert "delivery" not in left and world.fake.agent_words == [] and world.fake.words(a) == []

    tasks.put_connection("dot", {**tasks.get_connection("dot"), "can": {"messages": True, "threads": True}})
    assert "thread_send" in world.says(dots, f"thread:{a}", "Start it now")["note"]
    assert "thread_send" in world.says(dots, "thread:11111111-2222-4333-8444-555555555555", "Hello")["note"]


def test_an_answer_to_another_threads_question_starts_nothing(world, dots):
    a, b = world.fake.web_thread("C:/work/api", "A"), world.fake.web_thread("C:/work/web", "B")
    asked = world.send(a, "Dots", "Which port?")
    world.team(b)
    passed = world.says(dots, f"thread:{b}", "A asks for the port", reply_to=asked["id"])
    assert passed["tier"] == "pull" and world.fake.words(b) == [] and world.fake.words(a) == []


def test_an_assistants_answer_waits_for_the_engine_and_for_the_owners_switch(world, dots, monkeypatch):
    a = world.fake.web_thread("C:/work/api", "Release")
    monkeypatch.setattr(thread_delivery, "RETRY_FIRST", 0.0)
    first, second = world.send(a, "Dots", "Ready?"), world.send(a, "Dots", "Approved?")
    world.fake.failing = DOWN
    answer = world.says(dots, f"thread:{a}", "Yes", reply_to=first["id"])
    assert (answer["state"], answer["delivery"]) == ("queued", "pending") and "keeps trying" in answer["note"]
    trust(world.root, messages=False)
    refused = world.says(dots, f"thread:{a}", "Also yes", reply_to=second["id"])
    assert refused["code"] == "out_of_scope"
    world.fake.failing = None
    thread_delivery.retry_due()
    thread_delivery.deliver([a], until=time.monotonic() + 5)
    assert world.fake.words(a) == []                                             # 주인이 끈 뒤에는 먼저 온 답도 차례를 열지 않는다
    assert network_mail.status(tasks.get_connection(dots), [answer["id"]])["messages"][0]["delivery"] == "inbox"


def test_an_answer_passed_on_to_someone_else_is_not_an_answer(world):
    a, b = world.fake.web_thread("C:/work/api", "A"), world.fake.web_thread("C:/work/web", "B")
    c = world.fake.web_thread("C:/work/ops", "C", runtime_mode="full-access")
    asked = world.send(a, f"thread:{b}", "Which port?")
    passed = world.send(b, f"thread:{c}", "A asks for the port", reply_to=asked["id"])
    assert passed["delivery"] == "inbox" and world.fake.words(c) == []


def test_message_each_other_off_starts_nothing(pair):
    world, a, b = pair
    trust(world.root, messages=False)
    assert world.member(a, b)["tier"] == "pull"
    sent = world.send(a, f"thread:{b}", "Which port?")
    assert (sent["state"], sent["delivery"]) == ("queued", "inbox") and "Message each other" in sent["note"]
    assert world.fake.agent_words == [] and world.fake.words(b) == []
    trust(world.root, messages=True)                                             # 다시 켜도 지난 말이 차례를 열지 않는다
    thread_delivery.deliver([b], until=time.monotonic() + 5)
    assert world.fake.words(b) == []
    assert [m["text"] for m in world.inbox(b)["messages"]] == ["Which port?"]


def test_an_archived_thread_keeps_its_mail_until_it_reads_its_inbox(pair):
    world, a, b = pair
    first = world.send(a, f"thread:{b}", "Hello")
    world.fake.archive(b)
    sent = world.send(b, f"thread:{a}", "Hi", reply_to=first["id"])              # 보관된 뒤에도 제 메일은 보낸다
    assert sent["delivery"] == "started"
    held = world.send(a, f"thread:{b}", "One more thing")
    assert held["delivery"] == "inbox" and "archived" in held["note"]
    assert world.member(a, b) is None


def test_task_threads_take_no_messages(world):
    a = world.fake.web_thread("C:/work/api", "A")
    task = world.fake.web_thread("C:/work/api", "A delegated task")
    world.fake.threads[task]["sender"] = "nabla"
    assert world.member(a, task) is None
    refused = world.send(a, f"thread:{task}", "Stop that")
    assert (refused["state"], refused["code"]) == ("refused", "out_of_scope")


def test_a_harness_on_the_persons_key_gets_mail_without_starting_a_turn(pair):
    world, a, b = pair
    world.fake.threads[b].update(instanceId="hub-deepseek", driver="acpRegistry")
    assert world.member(a, b)["tier"] == "pull"
    held = world.send(a, f"thread:{b}", "Review the diff")
    assert held["delivery"] == "inbox" and "API key" in held["note"]
    assert world.fake.threads[b]["runs"] == []


def test_enabled_agents_receive_messages_regardless_of_the_old_switch(world):
    custom("reviewer", name="Reviewer")
    chat_engine.write_setting("reviewer", enabled=False, delegatable=True)
    a = world.fake.web_thread("C:/work/api", "A")
    r = world.fake.web_thread("C:/work/api", "Review it", agent_id="reviewer")
    row = world.member(a, r)
    assert (row["agent"], row["tier"]) == ("Reviewer", "pull")
    held = world.send(a, f"thread:{r}", "Review the diff")
    assert held["delivery"] == "inbox" and "unavailable" in held["note"]

    chat_engine.write_setting("reviewer", enabled=True, delegatable=False)
    assert world.member(a, r)["tier"] == "push"
    assert world.send(a, f"thread:{r}", "Review the diff")["delivery"] == "started"


@pytest.mark.parametrize("delegatable", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_the_cost_door_admits_exactly_the_turns_the_list_calls_push(world, delegatable, enabled):
    """목록이 `push` 라고 말한 스레드의 차례는 비용 문을 지나고, `pull` 이라고 말한 스레드의 차례는 문이 거절했을 것이다."""
    custom("reviewer", name="Reviewer")
    chat_engine.write_setting("reviewer", enabled=enabled, delegatable=delegatable)
    a = world.fake.web_thread("C:/work/api", "A")
    basic = world.fake.web_thread("C:/work/web", "B", driver="codex")
    r = world.fake.web_thread("C:/work/api", "Review it", agent_id="reviewer")
    tiers = {basic: world.member(a, basic)["tier"], r: world.member(a, r)["tier"]}
    assert tiers == {basic: "push", r: "push" if enabled else "pull"}
    world.fake.admit = nabla_door()
    for thread, tier in tiers.items():
        run = world.fake.inject(thread)                                          # 엔진 도장 (agent, mcp) - 배달과 같은 말이다
        assert (run["status"] == "running") is (tier == "push"), run.get("refusal")


# ── 고리 상한 ────────────────────────────────────────────────────────────────
def test_a_loop_between_two_threads_stops_and_other_recipients_stay_open(pair, monkeypatch):
    world, a, b = pair
    c = world.fake.web_thread("C:/work/docs", "C")
    monkeypatch.setattr(network_mail, "THREAD_PAIR_LIMIT", 4)
    for n in range(2):
        world.send(a, f"thread:{b}", f"ping {n}")
        world.send(b, f"thread:{a}", f"pong {n}")
    stopped = world.send(a, f"thread:{b}", "ping again")
    assert (stopped["state"], stopped["code"]) == ("refused", "loop_limit") and "Ask your owner" in stopped["note"]
    assert world.send(a, f"thread:{c}", "hello")["delivery"] == "started"


def test_a_pair_has_a_daily_limit(pair, monkeypatch):
    world, a, b = pair
    monkeypatch.setattr(network_mail, "THREAD_PAIR_DAY_LIMIT", 2)
    real = network_mail._now
    monkeypatch.setattr(network_mail, "_now", lambda: real() - network_mail.timedelta(hours=3))
    world.send(a, f"thread:{b}", "one")
    world.send(b, f"thread:{a}", "two")
    monkeypatch.setattr(network_mail, "_now", real)
    stopped = world.send(a, f"thread:{b}", "three")
    assert stopped["code"] == "loop_limit" and "in the last day" in stopped["note"]


@pytest.mark.parametrize("last", ["the assistant", "the thread"])
def test_a_thread_and_an_assistant_have_the_same_daily_limit(world, dots, monkeypatch, last):
    a, other = world.fake.web_thread("C:/work/api", "Release"), world.fake.web_thread("C:/work/web", "Build")
    world.team(other)
    monkeypatch.setattr(network_mail, "THREAD_PAIR_DAY_LIMIT", 2)
    real = network_mail._now
    monkeypatch.setattr(network_mail, "_now", lambda: real() - network_mail.timedelta(hours=3))
    world.send(a, "Dots", "one")
    world.says(dots, f"thread:{a}", "two")
    monkeypatch.setattr(network_mail, "_now", real)
    stopped = world.says(dots, f"thread:{a}", "three") if last == "the assistant" else world.send(a, "Dots", "three")
    assert (stopped["state"], stopped["code"]) == ("refused", "loop_limit") and "in the last day" in stopped["note"]
    assert world.says(dots, f"thread:{other}", "hello")["state"] == "queued"


def test_messages_to_threads_leave_the_personal_agents_share_alone(pair, monkeypatch):
    world, a, b = pair
    tasks.put_connection("claude-duet", {"kind": "personal", "service": "claude-duet", "tenant": "claude-duet", "can": {"messages": True}})
    monkeypatch.setattr(network_mail, "RATE_LIMIT", 1)
    monkeypatch.setattr(network_mail, "THREAD_RATE_LIMIT", 2)
    assert [world.send(a, f"thread:{b}", f"m{n}")["state"] for n in range(3)] == ["handed", "handed", "refused"]
    assert [world.send(a, "Claude Duet", f"d{n}")["state"] for n in range(2)] == ["queued", "refused"]


# ── 엔진이 답하지 않을 때 ─────────────────────────────────────────────────────
def test_a_message_waits_for_the_engine_and_arrives_once(pair, monkeypatch):
    world, a, b = pair
    monkeypatch.setattr(thread_delivery, "RETRY_FIRST", 0.0)
    world.team(a)
    world.team(b)
    world.fake.failing = DOWN
    sent = world.send(a, f"thread:{b}", "Which port?")
    assert (sent["state"], sent["delivery"]) == ("queued", "pending") and "keeps trying" in sent["note"]
    assert [world.status(a, sent["id"])[k] for k in ("state", "delivery")] == ["queued", "pending"]
    world.fake.failing = None
    assert thread_delivery.retry_due() == [b]
    thread_delivery.deliver([b], until=time.monotonic() + 5)
    assert world.fake.words(b) == ["Which port?"]
    assert world.status(a, sent["id"])["delivery"] == "started"
    assert thread_delivery.retry_due() == []


def test_a_message_waits_while_the_recipients_agent_is_off(pair, monkeypatch):
    """앱이 막 떴을 때 엔진은 로그인 확인이 끝날 때까지 그 에이전트를 꺼 둔다(`instance_disabled`) - 그 몇 초에 온 말도 켜지면 간다."""
    world, a, b = pair
    monkeypatch.setattr(thread_delivery, "RETRY_FIRST", 0.0)
    world.fake.failing = AGENT_OFF
    sent = world.send(a, f"thread:{b}", "Which port?")
    assert (sent["state"], sent["delivery"]) == ("queued", "pending") and "agent is off in Nabla right now" in sent["note"]
    waiting = world.status(a, sent["id"])
    assert waiting["delivery"] == "pending" and "agent is off in Nabla right now" in waiting["note"]
    world.fake.failing = None
    assert thread_delivery.retry_due() == [b]
    thread_delivery.deliver([b], until=time.monotonic() + 5)
    assert world.fake.words(b) == ["Which port?"]
    assert world.status(a, sent["id"])["delivery"] == "started" and thread_delivery.waits_for(b) is None


def test_an_answer_the_engine_lost_is_sent_again_without_a_second_message(pair, monkeypatch):
    world, a, b = pair
    real = thread_delivery.engine_threads.agent_message
    lost = []

    def drops_the_first_answer(thread_id, **words):
        done = real(thread_id, **words)
        if not lost:
            lost.append(done)
            raise chat_engine.EngineError(504, "engine_timeout", "The chat engine did not answer in time.")
        return done

    monkeypatch.setattr(thread_delivery.engine_threads, "agent_message", drops_the_first_answer)
    sent = world.send(a, f"thread:{b}", "Which port?")
    assert sent["delivery"] == "pending" and world.fake.words(b) == ["Which port?"]
    thread_delivery.deliver([b], until=time.monotonic() + 5)
    assert world.fake.words(b) == ["Which port?"]
    assert world.status(a, sent["id"])["delivery"] == "started"


def test_a_message_on_its_way_into_the_thread_is_not_read_from_the_inbox_as_well(pair, monkeypatch):
    world, a, b = pair
    real, seen = thread_delivery.engine_threads.agent_message, []

    def read_meanwhile(thread_id, **words):
        seen.append(world.inbox(b)["messages"])                                  # 엔진이 말을 받는 동안 그 스레드가 제 메일함을 읽는다
        return real(thread_id, **words)

    monkeypatch.setattr(thread_delivery.engine_threads, "agent_message", read_meanwhile)
    sent = world.send(a, f"thread:{b}", "Which port?")
    assert seen == [[]] and world.fake.words(b) == ["Which port?"]
    assert world.status(a, sent["id"])["delivery"] == "started"


def test_the_recipient_can_read_a_message_the_engine_has_not_taken(pair):
    world, a, b = pair
    world.fake.failing = DOWN
    sent = world.send(a, f"thread:{b}", "Which port?")
    assert network_mail.engine_counts(b)["unread"] == 1
    assert [m["id"] for m in world.inbox(b)["messages"]] == [sent["id"]]
    world.fake.failing = None
    thread_delivery.deliver([b], until=time.monotonic() + 5)
    assert world.fake.words(b) == []                                             # 이미 읽은 말은 차례를 열지 않는다
    assert world.status(a, sent["id"])["delivery"] == "received"


def test_the_app_delivers_what_the_last_one_left_behind(pair, monkeypatch):
    world, a, b = pair
    with monkeypatch.context() as died:
        died.setattr(thread_delivery, "deliver", lambda *args, **kwargs: None)       # 앞 앱은 저장만 하고 끝났다
        assert world.send(a, f"thread:{b}", "Which port?")["delivery"] == "pending"
    with TestClient(create_app(), client=("127.0.0.1", 50000)):
        limit = time.monotonic() + 10
        while not world.fake.words(b) and time.monotonic() < limit:
            time.sleep(0.02)
    assert world.fake.words(b) == ["Which port?"]


def test_yesterdays_message_stays_in_the_inbox(pair, monkeypatch):
    world, a, b = pair
    world.fake.failing = DOWN
    sent = world.send(a, f"thread:{b}", "Which port?")
    world.fake.failing = None
    real = network_mail._now
    monkeypatch.setattr(network_mail, "_now", lambda: real() + network_mail.timedelta(seconds=network_mail.PUSH_STALE + 60))
    thread_delivery.deliver([b], until=time.monotonic() + 5)
    assert world.fake.words(b) == []
    held = world.status(a, sent["id"])
    assert (held["state"], held["delivery"]) == ("queued", "inbox") and "several hours" in held["note"]


def test_the_engine_routes_carry_the_delivery(pair):
    world, a, b = pair
    client = TestClient(create_app(), client=("127.0.0.1", 50000))
    headers = {connection_keys.HEADER: chat_engine.key_file().read_text(encoding="utf-8").strip()}
    base = f"/api/connections/{chat_engine.CONNECTION_ID}/engine/network"
    team = client.get(f"{base}/team", headers=headers, params={"threadId": a, "threadTitle": "Fix the login redirect"}).json()
    assert {m["address"]: m["tier"] for m in team["members"]} == {f"thread:{a}": "push", f"thread:{b}": "push"}
    sent = client.post(f"{base}/messages", headers=headers, json={"threadId": a, "to": f"thread:{b}", "message": "Which port?", "requestId": "r1"}).json()
    assert (sent["state"], sent["delivery"]) == ("handed", "started") and world.fake.words(b) == ["Which port?"]
    seen = client.get(f"{base}/messages", headers=headers, params={"threadId": a, "ids": sent["id"]}).json()["messages"][0]
    assert (seen["delivery"], seen["turn"]) == ("started", "running")


# ── 남는 기록 ────────────────────────────────────────────────────────────────
def test_a_delivered_message_survives_compaction_and_never_fills_the_inbox(pair, monkeypatch):
    world, a, b = pair
    monkeypatch.setattr(network_mail, "INBOX_LIMIT", 2)
    monkeypatch.setattr(network_mail, "BOX_MESSAGES_MAX", 3)
    mails = [world.send(a, f"thread:{b}", f"part {n}")["id"] for n in range(5)]
    assert len(world.fake.words(b)) == 5
    folded = network_mail._fold(network_mail._read_rows(network_mail._box_path("thread", b)))
    assert [m["id"] for m in folded] == mails[-len(folded):] and len(folded) <= 4
    again = network_mail._fold(network_mail._compact_box_rows(folded))
    assert again == folded and all(m["landed"] and m["run_id"] for m in again)


def test_the_owner_sees_who_wrote_to_whom_without_the_words(pair):
    world, a, b = pair
    world.send(a, f"thread:{b}", "A private sentence")
    assert audit.flush()
    rows = [json.loads(line) for path in (world.root / "audit").glob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()]
    rows = [row for row in rows if row["kind"] == "network_message_delivered"]
    assert rows and rows[0]["actor"] == {"type": "thread", "id": a}
    assert f"thread:{b}" in rows[0]["detail"] and "A private sentence" not in json.dumps(rows)
    assert network_mail._who(f"thread:{b}")["name"] == "Build the settings page"  # 메시지 도구를 쓴 적이 없는 받는 이도 제목으로 보인다


def test_delivery_service_sleeps_when_retry_empty_and_wakes_on_retry(monkeypatch):
    async def run():
        svc, woke = thread_delivery.DeliveryService(), []
        monkeypatch.setattr(network_mail, "push_pending", lambda: [])
        monkeypatch.setattr(thread_delivery, "_RETRY", {}); monkeypatch.setattr(thread_delivery, "_JOBS", {})
        monkeypatch.setattr(thread_delivery, "retry_due", lambda: (woke.append(1), thread_delivery._RETRY.clear(), ["t"])[2])
        await svc.start()
        try:
            await asyncio.sleep(0.03); assert woke == []
            thread_delivery._RETRY["t"] = (1, time.monotonic(), "failed"); thread_delivery._notify_retry()
            for _ in range(50):
                if woke: break
                await asyncio.sleep(0.01)
            assert woke
        finally: await svc.close()
    asyncio.run(run())

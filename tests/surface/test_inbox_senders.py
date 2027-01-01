"""Inbox 의 `News` 는 보낸 이마다 한 줄이다(D900) - 길이 달라도 같은 에이전트와 팀은 하나이고, 이름이 같아도 다른 이는 둘이다."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta, timezone

import pytest

from backend import chat_engine, inbox_questions, reports, roster, storage, tasks
from _agent_specs import base_doc
from _paths import REPO_ROOT

LONG = "a team with spaces, and a name longer than one token can hold"


class Desk:
    """데이터 뿌리 하나와 보고를 적는 네 길."""

    def __init__(self, root):
        self.root, self.now, self.count = root, datetime(2026, 12, 1, tzinfo=timezone.utc), 0

    def _tick(self):
        self.now += timedelta(minutes=5)
        self.count += 1
        return f"key-{self.count}"

    def team(self, ident, name):
        (self.root / "structures" / f"{self.count}-{len(ident)}.json").write_text(json.dumps({"meta": {"id": ident, "name": name}}), encoding="utf-8")

    def routine(self, routine="nightly", said="Old name", **owner):
        key = self._tick()
        source = {"kind": "routine", "routine_id": routine, "routine": routine, "sender": said, **owner}
        return reports.submit_routine_report({"key": key, "title": f"Round {key}", "body": "", "links": [], "source": source}, now=self.now)["id"]

    def chat(self, sender, question=None):
        key = self._tick()
        return reports.submit_engine_report("engine", report_key=key, title=f"Chat {key}", body="Done.", sender=sender, thread_id="t-1",
                                            agent_id=None, instance_id=None, now=self.now, question=question)[0]["id"]

    def duty(self, conn):
        return reports.submit_report({"connection": conn, "report_key": self._tick(), "title": "Morning", "body": "All well."}, now=self.now)[0]["id"]

    def project(self, sender, name):
        return reports.submit_project_report("remote", sender=sender, key=self._tick(), project={"id": "0123456789abcdef", "name": "Site"},
                                             by={"name": name, "service": "claude"}, title=None, summary="Going well.", next_steps=None,
                                             made_title="Site", facts={}, now=self.now)[0]["id"]


@pytest.fixture
def desk(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    return Desk(tmp_path)


def senders(**by):
    return [row["sender"] for row in reports.list_reports(**by)["reports"]]


def ids(**by):
    return [row["id"] for row in reports.list_reports(**by)["reports"]]


@pytest.mark.parametrize("team", ["release", LONG])
def test_the_rounds_of_a_team_and_what_its_lead_reports_in_chat_come_from_one_sender(desk, team):
    from backend import chat_engine_leads

    desk.team(team, "Release team")
    first, second = desk.routine("nightly", team_id=team), desk.routine("weekly", team_id=team)
    last = desk.chat(chat_engine_leads.team_agent_id(team))
    [row] = reports.list_reports()["reports"]
    assert row["id"] == last and (row["sender"]["name"], row["sender"]["team_id"]) == ("Release team", team)
    assert ids(sender=row["sender"]["id"]) == [last, second, first] and ids(sender="agent:nobody") == []


def test_an_agent_with_an_account_of_its_own_is_one_sender_in_chat_and_in_its_routine(desk):
    roster.save_agent(base_doc("claude", "claude-code"))                  # 공개판에는 기본 로스터가 없다(Q-54)
    round_, chat = desk.routine(agent_id="claude"), desk.chat(f"{chat_engine.BASIC_CALLER}claudeAgent")
    [sender] = senders()
    assert (sender["agent_id"], bool(sender["name"])) == ("claude", True) and ids(sender=sender["id"]) == [chat, round_]


def test_an_agent_that_is_gone_keeps_the_name_in_its_report(desk):
    desk.routine("nightly", team_id="removed", said="Night team")
    desk.chat(f"{chat_engine.BASIC_CALLER}unknown")
    chat, team = senders()
    assert (team["name"], "team_id" in team) == ("Night team", False)
    assert "agent_id" not in chat


def test_a_personal_agent_is_not_the_saved_agent_of_the_same_id(desk):
    tasks.put_connection("claude-conn", {"kind": "personal"})
    reports.put_agent("claude", {"name": "Claude at home", "connection": "claude-conn", "duties": []}, now=desk.now)
    saved, personal, project = desk.chat("claude"), desk.duty("claude-conn"), desk.project("claude", "Claude at home")
    remote = desk.project("person:7", "Claude Duet")
    assert ids() == [remote, project, saved]
    far, home, own = senders()
    assert (far["name"], home["name"]) == ("Claude Duet", "Claude at home") and own["agent_id"] == "claude" and "agent_id" not in home
    assert ids(sender=home["id"]) == [project, personal]


def test_the_bots_that_share_one_remote_app_are_senders_of_their_own(desk):
    muse, atlas, again = desk.project("remote:app-7", "Muse"), desk.project("remote:app-7", "Atlas"), desk.project("remote:app-7", "Muse")
    desk.project("remote:app-70", "Muse")
    [_, first, second] = senders()
    assert [(row["name"], ids(sender=row["id"])) for row in (first, second)] == [("Muse", [again, muse]), ("Atlas", [atlas])]
    assert ids(sender="personal:remote:app-7") == [again, atlas, muse]


def test_the_state_of_a_sender_is_that_of_the_newest_report(desk):
    first, second, other = desk.routine(agent_id="claude"), desk.routine(agent_id="claude"), desk.routine("weekly", agent_id="codex")
    assert ids() == [other, second] and reports.list_reports(state="unread", limit=1)["total"] == 2
    reports.set_state(second, "read")                                     # 앞의 것을 읽지 않았어도 그 줄은 읽은 줄이다
    assert ids(state="unread") == [other] and ids(state="read") == [second]
    third = desk.routine(agent_id="claude")
    assert ids(state="unread") == [third, other] and ids(state="read") == []
    assert ids(sender="agent:claude") == [third, second, first] and ids(sender="agent:claude", state="unread") == [third, first]


def test_a_question_tells_who_asks_and_a_new_name_is_not_a_new_question(desk):
    desk.team("release", "Release team")
    desk.chat("squad--release", inbox_questions.parse({"question": "Ship it?"}))
    [before] = reports.list_reports(state="unread")["questions"]
    for path in (desk.root / "structures").iterdir():
        path.write_text(json.dumps({"meta": {"id": "release", "name": "Shipping team"}}), encoding="utf-8")
    [after] = reports.list_reports(state="unread")["questions"]
    assert [card["from"]["name"] for card in (before, after)] == ["Release team", "Shipping team"]
    assert before["from"]["team_id"] == "release" and before["revision"] == after["revision"]

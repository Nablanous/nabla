"""PC Home 메일의 범위와 거절, 중복, 꺼진 설치(D925)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from _engine_fake import engine_world
from backend import assistant_work as work, network_mail as mail, pc_home_callers, tasks


@pytest.fixture
def desk(tmp_path, monkeypatch):
    root, engine = engine_world(tmp_path, monkeypatch)
    tid = engine.web_thread("C:/work", "Local only")
    pair = {"person": "owner", "tenant": "mine", "connection": "pc-home", "approved_at": 1000}
    scope = work.scope(pair)
    monkeypatch.setattr(work, "_home", lambda: pair)
    pc_home_callers.record_seen({"id": "gem", "name": "수업 비서", "service": "gemini", "_work_scope": scope})
    pc_home_callers.record_seen({"id": "elsewhere", "name": "Hidden", "service": "muse", "_work_scope": "different"})
    caller = SimpleNamespace(id="gem", remote=True, work_scope=scope, bot=None)
    return SimpleNamespace(root=root, tid=tid, pair=pair, caller=caller, engine=engine)


def ask(desk, to="수업 비서", request="one"):
    return mail.engine_send(desk.tid, {"to": to, "request_id": request, "message": "When is it?"}, at_home=True)


def test_an_absent_product_never_uses_its_connector_or_a_provider_thread(desk):
    pc_home_callers.record_seen({"id": "chat", "name": "ChatGPT", "service": "chatgpt", "_work_scope": desk.caller.work_scope})
    wrong, created = ask(desk, "Dots")
    assert not created and wrong["code"] == "unknown_recipient" and "ChatGPT 1" in wrong["note"]
    assert not any(work.messages(row) for row in work.directory())
    assert ask(desk, "ChatGPT", "chat")[0]["to_name"] == "ChatGPT 1"
    assert mail._engine_resolve_name("me", "cursor", {"coding": {"title": "Cursor"}}, []).code == "unknown_recipient"
    assert mail._engine_resolve_name("me", "cursor", {}, [{"id": "cursor", "kind": "local", "service": "cursor"}]).code == "unknown_recipient"


def test_only_current_home_can_discover_read_or_reply(desk):
    [target] = mail.engine_team(desk.tid, at_home=True, filter_text="pa:")["members"]
    assert target["name"] == "수업 비서" and target["service"] == "gemini"
    assert ask(desk, "Hidden")[0] == ask(desk, "Missing")[0] | {"to": "Hidden"}
    assert not mail.engine_team(desk.tid, at_home=True, filter_text="pa:", session=True)["members"]
    with pytest.raises(tasks.Invalid):
        mail.recipients("수업 비서")
    with pytest.raises(tasks.Invalid):
        ask(desk, "모르는 이름")
    sent, created = ask(desk)
    assert created and sent["to"] == target["address"]
    assert not mail.engine_team(desk.tid, filter_text="pa:")["members"]
    assert mail.engine_status(desk.tid, [sent["id"]])["messages"][0]["state"] == "unknown"
    assert mail.engine_send(desk.tid, {"to": sent["to"], "request_id": "outside", "message": "No"})[0]["code"] == "out_of_scope"
    thread = work.PREFIX + sent["id"]
    assert work.waiting_from_overview({"threads": []}) == []
    notice = {"thread_id": thread, "do": "Untrusted text"}
    [waiting] = work.waiting_from_overview({"assistant_work": [notice, {"thread_id": "work:invalid"}]})
    assert thread in waiting["do"] and "Untrusted text" not in str(waiting)
    with pytest.raises(tasks.Conflict):
        work.reply(desk.caller, thread, "Too early", "early")
    for key, value in (("remote", False), ("work_scope", "other"), ("id", "elsewhere"), ("bot", {"id": "other"})):
        caller = SimpleNamespace(**{**vars(desk.caller), key: value})
        with pytest.raises(tasks.NotFound):
            work.read(caller, thread)
    desk.pair["tenant"] = "other"
    assert not mail.engine_team(desk.tid, at_home=True, filter_text="pa:")["members"]
    assert ask(desk, target["address"], "again")[0]["code"] == "out_of_scope"
    assert mail.engine_status(desk.tid, [sent["id"]], at_home=True)["messages"][0]["state"] == "unknown"
    with pytest.raises(tasks.NotFound):
        work.read(desk.caller, thread)


def test_expected_visit_and_overdue_paste_are_distinct(desk, monkeypatch):
    from datetime import timedelta

    from backend.project_managers import store

    [row] = work.directory()
    seen = mail._parse(row["last_contact_at"])
    monkeypatch.setattr(store, "load", lambda: {"project": {"assistant": "remote:gem", "check": "PT2H"}})
    monkeypatch.setattr(mail, "_now", lambda: seen + timedelta(minutes=10))
    sent, _ = ask(desk)
    assert sent["next_check_at"] == mail._iso(seen + timedelta(hours=2)) and not sent["needs_paste"]
    [member] = mail.engine_team(desk.tid, at_home=True, filter_text="pa:")["members"]
    assert member["checks_every_seconds"] == 7200 and member["waiting"] == 1
    monkeypatch.setattr(mail, "_now", lambda: seen + timedelta(hours=3))
    late, _ = ask(desk, request="late")
    assert late["next_check_at"] is None and late["needs_paste"]


def test_work_counts_towards_the_pair_and_turn_limits(desk, monkeypatch):
    monkeypatch.setattr(mail, "PAIR_LIMIT", 2)
    monkeypatch.setattr(mail, "MAIL_TURN_WINDOW_LIMIT", 1)
    for n in range(2):
        item = ask(desk, request=str(n))[0]
        where = work.PREFIX + item["id"]
        work.read(desk.caller, where)
        if n == 0:
            assert work.reply(desk.caller, where, "One", "reply")["created"]
        else:
            with pytest.raises(tasks.Conflict, match=".+"):
                work.reply(desk.caller, where, "Too many", "another")
    assert ask(desk, request="third")[0]["code"] == "loop_limit"


def test_no_assistants_preserves_the_network_and_mcp_answers(tmp_path, monkeypatch):
    root, engine = engine_world(tmp_path, monkeypatch)
    tid = engine.web_thread("C:/work")
    assert mail.engine_team(tid, at_home=True, filter_text="pa:") == {"self_address": "thread:" + tid, "members": [], "total": 0, "note": mail.ENGINE_TEAM_NOTE}
    result = {"data": {"threads": []}}
    assert work.told(result, {"id": "none", "_work_scope": "elsewhere"}) is result
    assert not mail.mail_dir().joinpath("to-work-none.jsonl").exists()


def test_other_engine_connections_cannot_see_work_even_with_the_same_thread_id(desk, monkeypatch):
    from backend import chat_engine, chat_engine_api, thread_delivery

    monkeypatch.setattr(thread_delivery, "deliver", lambda *a, **kw: None)
    sent, _ = ask(desk)
    params = {"threadId": desk.tid, "filter": "pa:", "ids": sent["id"]}
    request = SimpleNamespace(query_params=params)
    where = work.PREFIX + sent["id"]
    work.read(desk.caller, where)
    work.reply(desk.caller, where, "News", "my-reply")
    assert mail.engine_counts(desk.tid, at_home=True)["unread"] == 1
    for conn in ({"id": "other"}, {"id": chat_engine.CONNECTION_ID, "tenant": "outside"}):
        monkeypatch.setattr(chat_engine_api, "_serve", lambda req, cid, route, work, source: work(conn))
        assert not chat_engine_api.engine_network_team(conn["id"], request)["members"]
        body = {"threadId": desk.tid, "to": sent["to"], "message": "Hidden", "requestId": "elsewhere"}
        assert chat_engine_api.engine_network_send(conn["id"], request, body)["code"] == "out_of_scope"
        assert chat_engine_api.engine_network_status(conn["id"], request)["messages"][0]["state"] == "unknown"
        assert chat_engine_api.engine_network_inbox_peek(conn["id"], request)["unread"] == 0
    assert mail.engine_take_inbox(desk.tid, at_home=False)["messages"] == []
    assert mail.engine_take_inbox(desk.tid, session=True)["messages"] == []
    assert len(mail.engine_take_inbox(desk.tid, at_home=True)["messages"]) == 1

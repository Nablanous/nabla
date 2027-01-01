"""보고의 물음(D900). 가짜 엔진과 실제 세션 문, 비용 문을 함께 지난다."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier

import pytest
from starlette.testclient import TestClient

from _engine_fake import FakeEngine, engine_world, nabla_door, task_connection
from backend import api_auth, chat_engine, connection_keys, engine_threads, reports
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth
REPORTS = "/api/inbox/reports"
ENGINE = f"/api/connections/{chat_engine.CONNECTION_ID}/engine/inbox"
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
ASK = {"question": "Use **A**?", "choices": ["Yes", "No"]}


@dataclass(repr=False)
class Box:
    root: Path
    client: TestClient
    fake: FakeEngine
    thread: str
    owner: dict
    engine: dict


@pytest.fixture
def box(tmp_path, monkeypatch):
    root, fake = engine_world(tmp_path, monkeypatch, admit=nabla_door())
    monkeypatch.setattr(reports, "utc_now", lambda: NOW)
    client = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000))
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "inbox test")
    assert status == 200
    engine = {connection_keys.HEADER: connection_keys.rotate(chat_engine.CONNECTION_ID)["key"]}
    return Box(root=root, client=client, fake=fake, thread=fake.web_thread(str(tmp_path)),
               owner={"Cookie": f"{store.cookie_name}={raw}"}, engine=engine)


def submit(box, key="one", **extra):
    return box.client.post(ENGINE, headers=box.engine, json={
        "threadId": box.thread, "agentId": "basic:claudeAgent", "title": "Review", "body": "Ready.", "reportKey": key, **extra})


def cards(box):
    return box.client.get(f"{REPORTS}?state=unread&limit=1", headers=box.owner).json()["questions"]


def ask(box):
    assert submit(box, **ASK).status_code == 200
    return cards(box)[0]


def decide(box, card, body=None, *, auth=None, client=None):
    action = "dismiss" if body is None else "answer"
    headers = {**(box.owner if auth is None else auth), "If-Match": f'"{card["revision"]}"'}
    return (client or box.client).post(f'{REPORTS}/{card["id"]}/{action}', json=body, headers=headers)


def test_old_report_and_question_limits(box):
    old = submit(box).json()
    assert old == {"id": old["id"], "created": True}
    assert "question" not in reports.get_report(old["id"])
    assert cards(box) == []
    for bad in ({"choices": ["A", "B"]}, {"question": ""}, {"question": "q" * 201}, {"question": "a\nb"},
                *({"question": "Which?", "choices": values} for values in
                  (None, "ab", [], ["A"], ["A"] * 5, list("ABCDE"), ["X", "X "], ["A", ""], ["X" * 61, "Y"]))):
        assert submit(box, "bad", **bad).status_code == 400
    assert submit(box, "edge", question="Q" * 200, choices=["A" * 60, "B", "C", "D"]).status_code == 200
    assert submit(box, "other", question="Where?").status_code == 200
    assert len(cards(box)) == 2


def test_dedup_before_limit_and_retry_after_dismiss(box):
    first = ask(box)
    for key in ("two", "three"):
        assert submit(box, key, question=key).status_code == 200
    again = submit(box, "four", question="Use A ！").json()
    assert again["created"] and "already" in again["note"]
    assert len(cards(box)) == 3 and first in cards(box)
    assert submit(box, "five", question="Next?").status_code == 409
    assert submit(box, question="Changed").status_code == 409
    assert decide(box, first).status_code == 200
    assert submit(box, **ASK).json()["created"] is False
    assert decide(box, first, {"choice": 1}).status_code == 409
    assert reports.get_report(first["id"])["question"]["state"] == "dismissed"
    assert submit(box, "five", question="Next?").status_code == 200
    box.thread = box.fake.web_thread(str(box.root))
    assert submit(box, "six", question="Next?").status_code == 200
    assert len(cards(box)) == 4


def test_only_local_owner_session_can_answer_or_dismiss(box):
    card = ask(box)
    task_connection(box.root, conn_id="outside")
    outside = {connection_keys.HEADER: connection_keys.issue("outside")["key"]}
    away = TestClient(box.client.app, base_url="http://127.0.0.1:8100", client=("192.0.2.8", 50000))
    for body in (None, {"choice": 1}):
        for auth in ({}, box.engine, outside, {"Authorization": "Bearer " + TEST_API_TOKEN}):
            assert decide(box, card, body, auth=auth).status_code in (401, 403)
        assert decide(box, card, body, client=away).status_code == 403
    assert cards(box) == [card] and not box.fake.words(box.thread)


def test_expired_session_cannot_answer_or_dismiss(box, monkeypatch):
    card = ask(box)
    monkeypatch.setattr(api_auth.time, "time", lambda: 4_000_000_000)
    assert decide(box, card, {"choice": 1}).status_code == 401
    assert decide(box, card).status_code == 401
    assert reports.get_report(card["id"])["question"]["state"] == "open"


def test_lost_receipt_cannot_record_a_different_answer_on_retry(box, monkeypatch):
    card = ask(box)
    send = engine_threads.person_message

    def lost(*args, **kwargs):
        send(*args, **kwargs)
        raise chat_engine.EngineError(504, "engine_timeout", "No reply")

    with monkeypatch.context() as patch:
        patch.setattr(engine_threads, "person_message", lost)
        assert decide(box, card, {"choice": 1}).status_code == 503
    assert cards(box) == [card]
    assert decide(box, card, {"choice": 2}).status_code == 409
    assert decide(box, card, {"choice": 1}).status_code == 200
    assert reports.get_report(card["id"])["question"]["answer"] == "Yes"
    assert box.fake.words(box.thread) == ["> Use **A**?\n\nYes"]


def test_stale_card_and_invalid_answers_never_send(box):
    card = ask(box)
    assert box.client.post(f'{REPORTS}/{card["id"]}/answer', headers=box.owner, json={"choice": 1}).status_code == 409
    for bad in ({}, {"choice": True}, {"choice": 0}, {"choice": 3}, {"choice": 1, "text": "No"}, {"text": " "},
                {"text": "X" * 2001}, {"text": "ok", "thread_id": "elsewhere"}):
        assert decide(box, card, bad).status_code == 400
    reports._patch_report(card["id"], lambda row: row["question"]["choices"].reverse())
    assert decide(box, card, {"choice": 1}).status_code == 409
    assert decide(box, card).status_code == 409
    assert not box.fake.words(box.thread)


def test_web_thread_receives_clean_card_verbatim_once_and_passes_admit(box):
    assert submit(box, question="Use **A**?" + chr(0x200B), choices=["Yes" + chr(0x202E), "No"]).status_code == 200
    card, = cards(box)
    reports.set_state(card["id"], "read")
    assert cards(box) == [card]
    assert (card["text"], card["choices"]) == ("Use **A**?", ["Yes", "No"])
    start = Barrier(2)

    def click(number):
        start.wait()
        return decide(box, card, {"choice": number}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(click, (1, 2))) == [200, 409]
    saved = reports.get_report(card["id"])["question"]
    assert saved["state"] == "answered" and saved["answer"] in card["choices"] and saved["answered_at"]
    assert box.fake.words(box.thread) == [f'> {card["text"]}\n\n{saved["answer"]}']
    admission = box.fake.last_admission()
    assert (admission["messageCreatedBy"], admission["messageCreationSource"]) == ("user", "server")
    assert cards(box) == []


def test_recorded_thread_gets_free_text_during_the_turn(box):
    made = box.client.post("/api/engine/threads", headers=box.owner,
                           json={"agent": "claude", "workspace": {"scratch": True}, "text": "Review"})
    box.thread = made.json()["threadId"]
    card = ask(box)
    text = "T" * 2000
    assert decide(box, card, {"text": text}).status_code == 200
    assert box.fake.last_admission()["phase"] == "turn.steer"
    assert box.fake.words(box.thread)[-1] == f'> {card["text"]}\n\n{text}'
    step = engine_threads.read_record(box.thread)["dispatches"][-1]
    assert card["id"] in step["request_key"]


def test_unconfirmed_delivery_stays_open_and_errors_do_not_echo_engine_text(box, monkeypatch):
    card = ask(box)
    monkeypatch.setattr(engine_threads, "person_message", lambda *args, **kwargs: {})
    assert decide(box, card, {"text": "Retry"}).status_code == 503

    def unavailable(*args, **kwargs):
        raise chat_engine.EngineError(503, "engine_unreachable", "private fixture text")

    monkeypatch.setattr(engine_threads, "person_message", unavailable)
    failure = decide(box, card, {"text": "Retry"})
    assert failure.status_code == 503 and "private fixture text" not in failure.text
    assert cards(box) == [card]
    assert reports.get_report(card["id"])["question"]["answer"] is None


def test_chat_down_stays_open_deleted_thread_closes(box, monkeypatch):
    card = ask(box)
    with monkeypatch.context() as patch:
        patch.setattr(chat_engine, "read_embed_secret", lambda: None)
        down = decide(box, card, {"choice": 1})
        assert down.status_code == 503 and "Chat isn't running" in down.text
    assert cards(box) == [card]
    box.fake.forget(box.thread)
    assert decide(box, card, {"choice": 1}).status_code == 409
    assert reports.get_report(card["id"])["question"]["state"] == "closed"
    assert not cards(box)


def test_retention_preserves_open_questions(box, monkeypatch):
    monkeypatch.setattr(reports, "ROUTINE_KEPT", 1)
    item = {"source": {"kind": "routine", "routine_id": "weekly"}, "title": "Review", "body": "Ready.", "links": []}
    first = reports.submit_routine_report({**item, "key": "one"}, now=NOW)
    reports._patch_report(first["id"], lambda row: row.update(question={"state": "open"}))
    reports.submit_routine_report({**item, "key": "two"}, now=NOW)
    assert reports.get_report(first["id"]) is not None

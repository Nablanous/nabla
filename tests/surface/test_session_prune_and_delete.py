"""대화 보관함의 프룬과 지우기가 서버가 쥔 일을 잃지 않는다.

- 프룬(파일 모드의 상한) — 도는 차례(`running`)나 기다리는 줄(`queue`)이 남은 공유 세션 · 봇 대화는 상한 밖이어도 자르지 않는다. 오래 도는 차례의
  문서는 그 사이 mtime 이 그대로라 상한 밖으로 밀리는데, 그것을 자르면 끝난 차례의 정산(`_settle`)이 없는 문서를 만나 답을 조용히 잃었다.
- 지우기 — 다시 읽기 · 판정 · 지우기가 `update_doc` 과 같은 잠금 한 구간이다. 잠금이 따로이던 때는 받았다고 답한 지시가 대화와 함께 사라지거나,
  지웠다고 답한 대화가 그 쓰기로 되살아났다.

경합은 두 스레드의 차례를 훅으로 고정해 잰다(시간에 기대지 않는다): 잠금이 한 구간이면 뒤에 온 쪽이 기다렸다가 앞의 결과를 본다.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, chat_operate, sessions, tasks

from _paths import REPO_ROOT

BOT = "grok-bot"
AGENT = "deepseek-v4-flash"
PERSON = "usr_" + "a" * 32
AT = "2026-11-06T09:00:00+00:00"
GRACE = 0.5         # 잠금을 기다리는 쪽을 지켜보는 시간(초) - 잠금이 따로이던 코드는 이 안에 끝난다
OPERATED_BUSY = "This chat still has an instruction running or waiting. Stop the chat first, then delete it."


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


@pytest.fixture
def client(root):
    from backend.main import create_app

    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    (root / "structures").mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(), base_url="http://127.0.0.1:8000")


# ── 문서 도우미 ─────────────────────────────────────────────────────────────
def _plain(sid: str) -> dict:
    return {"id": sid, "title": f"Chat {sid}", "history": [["q", "a"]],
            "messages": [{"role": "user", "text": "q"}, {"role": "assistant", "text": "a"}]}


def _instruction(n: int, *, approval: str = "approved") -> dict:
    return {"id": f"item-{n}", "author": f"conn:{BOT}", "text": f"instruction {n}", "at": AT, "request_id": f"r-{n}", "approval": approval}


def _request(n: int) -> dict:
    return {"id": f"req-{n}", "author": PERSON, "text": f"request {n}", "at": AT}


def _bot_chat(sid: str, *, queue=(), running=None, closed=None, since=None) -> dict:
    """봇 대화 문서 - 서버가 쥐는 길(`update_doc`)로 쓴다. `chat_operate.start` 가 만드는 꼴이다."""
    doc = {"id": sid, "created_at": AT, "start_request": "c-1", "title": f"Bot chat {sid}", "mode": "agent", "agent": AGENT,
           "operator": {"kind": "connection", "id": BOT, "service": "grok-bot", "name": "Grok Bot", **({"since": since} if since else {})},
           "messages": [{"role": "user", "text": "first", "author": f"conn:{BOT}"}, {"role": "assistant", "text": "answer"}],
           "history": [["first", "answer"]], "queue": list(queue), "running": running, "grant": None, "closed": closed}
    return sessions.update_doc(sid, lambda prev: doc)


def _shared(sid: str, *, queue=(), running=None) -> dict:
    doc = {"id": sid, "visibility": sessions.SHARED, "owner": PERSON, "project_key": "proj", "created_at": AT, "title": f"Shared {sid}",
           "messages": [{"role": "user", "text": "first", "author": PERSON}, {"role": "assistant", "text": "answer"}],
           "queue": list(queue), "running": running}
    return sessions.update_doc(sid, lambda prev: doc)


BUSY = {
    "bot_running": lambda sid: _bot_chat(sid, running={**_instruction(1), "started_at": AT}),
    "bot_queue_approved": lambda sid: _bot_chat(sid, queue=[_instruction(1)]),
    "bot_queue_pending": lambda sid: _bot_chat(sid, queue=[_instruction(1, approval="pending")]),
    "shared_running": lambda sid: _shared(sid, running={**_request(1), "started_at": AT}),
    "shared_queue": lambda sid: _shared(sid, queue=[_request(1)]),
}


def _path(sid: str) -> Path:
    return sessions.sessions_dir() / f"{sid}.json"


def _age(*sids: str) -> None:
    """앞에 적은 대화일수록 오래된 것으로 mtime 을 고정한다 - 프룬은 mtime 순이고 연달아 쓴 파일의 시각은 같을 수 있다."""
    base = time.time() - 10_000
    for index, sid in enumerate(sids):
        os.utime(_path(sid), (base + index * 10, base + index * 10))


def _files() -> set[str]:
    return {p.stem for p in sessions.sessions_dir().glob("*.json")}


def _dropped() -> list[str]:
    """프룬 장부가 버렸다고 적은 대화 id - 적힌 순서대로."""
    log = sessions.prune_log_path()
    if not log.exists():
        return []
    return [line.split(" · ")[2] for line in log.read_text(encoding="utf-8").splitlines() if " · dropped · " in line]


def _prune_now(monkeypatch, keep: int, trigger: str = "s-new") -> None:
    """상한을 `keep` 으로 낮추고 새 대화 하나를 저장한다 - 그 저장이 프룬을 돌린다(새 대화가 가장 최신이다)."""
    monkeypatch.setattr(sessions, "SESSIONS_KEEP", keep)
    sessions.save_doc(_plain(trigger))


# ── 프룬: 일이 남은 대화는 자르지 않는다 ──────────────────────────────────────
@pytest.mark.parametrize("kind", sorted(BUSY))
def test_prune_keeps_an_old_session_that_still_has_work(root, monkeypatch, kind):
    BUSY[kind]("s-busy")
    for sid in ("s-0", "s-1", "s-2"):
        sessions.save_doc(_plain(sid))
    _age("s-busy", "s-0", "s-1", "s-2")
    _prune_now(monkeypatch, 2)
    # 최신 둘(s-new · s-2)이 남고 그 밖의 한가한 대화는 잘린다. 일이 남은 대화는 가장 오래됐어도 남는다
    assert _files() == {"s-new", "s-2", "s-busy"}
    assert sorted(_dropped()) == ["s-0", "s-1"]


def test_the_answer_of_a_long_turn_still_lands_after_the_archive_filled_up(root, monkeypatch):
    """오래 도는 차례 - 그 사이 다른 대화가 상한을 채워도 문서가 남아, 끝난 차례의 답이 대화록에 선다. 답이 선 뒤 다시 오래되면 여느 대화처럼 잘린다."""
    running = {**_instruction(7), "started_at": AT}
    _bot_chat("s-bot", running=running)
    for sid in ("s-0", "s-1"):
        sessions.save_doc(_plain(sid))
    _age("s-bot", "s-0", "s-1")
    _prune_now(monkeypatch, 2)
    assert "s-bot" in _files() and _dropped() == ["s-0"]

    chat_operate._settle("s-bot", running, chat_operate._Outcome(text="All done.", run_id="run-7"))
    settled = sessions.load_doc("s-bot")
    assert settled["running"] is None and settled["queue"] == []
    assert settled["messages"][-1] == {"role": "assistant", "text": "All done.", "run_id": "run-7", "speaker": AGENT,
                                       "reply_to": "item-7", "timestamp": settled["messages"][-1]["timestamp"]}
    assert settled["messages"][-2]["text"] == "instruction 7" and settled["messages"][-2]["request_id"] == "r-7"
    # 정산의 저장으로 그 대화가 가장 최신이 됐다 - 그 저장의 프룬은 이제 가장 오래된 한가한 대화를 자른다
    assert _files() == {"s-bot", "s-new"} and _dropped() == ["s-0", "s-1"]

    _age("s-bot", "s-new")
    _prune_now(monkeypatch, 2, trigger="s-newer")
    assert _files() == {"s-newer", "s-new"}
    assert _dropped() == ["s-0", "s-1", "s-bot"]


def test_idle_sessions_are_pruned_whatever_their_kind(root, monkeypatch):
    """끝난 봇 대화 · 닫힌 봇 대화 · 한가한 공유 세션은 여느 대화처럼 잘린다. 여느 대화의 파일에 손으로 적힌 `queue` · `running` 도 지키지 않는다
    (그 칸은 공유 세션 · 봇 대화에만 선다)."""
    _bot_chat("s-idle-bot")
    _bot_chat("s-closed-bot", closed={"at": AT, "by": "owner", "reason": "done"})
    _shared("s-idle-shared")
    sessions.save_doc(_plain("s-junk"))
    junk = json.loads(_path("s-junk").read_text(encoding="utf-8"))
    _path("s-junk").write_text(json.dumps({**junk, "queue": [_instruction(1)], "running": _instruction(2)}), encoding="utf-8")
    _age("s-idle-bot", "s-closed-bot", "s-idle-shared", "s-junk")
    _prune_now(monkeypatch, 1)
    assert _files() == {"s-new"}
    assert sorted(_dropped()) == ["s-closed-bot", "s-idle-bot", "s-idle-shared", "s-junk"]


def test_protected_sessions_do_not_push_newer_chats_out(root, monkeypatch, caplog):
    """지킨 대화는 상한에 **더해** 남는다 - 그 자리만큼 새 대화를 대신 자르지 않고, 장부와 경고는 실제로 버린 수만 센다."""
    BUSY["bot_running"]("s-busy-a")
    BUSY["shared_queue"]("s-busy-b")
    for sid in ("s-0", "s-1", "s-2", "s-3"):
        sessions.save_doc(_plain(sid))
    _age("s-busy-a", "s-busy-b", "s-0", "s-1", "s-2", "s-3")
    with caplog.at_level(logging.WARNING, logger="nabla.sessions"):
        _prune_now(monkeypatch, 3)
    assert _files() == {"s-new", "s-3", "s-2", "s-busy-a", "s-busy-b"}
    assert sorted(_dropped()) == ["s-0", "s-1"]
    warnings = [record.getMessage() for record in caplog.records if "archive is at its cap" in record.getMessage()]
    assert len(warnings) == 1 and "dropped 2 oldest session(s)" in warnings[0]


def test_prune_is_silent_when_everything_beyond_the_cap_is_protected(root, monkeypatch, caplog):
    BUSY["bot_queue_pending"]("s-busy")
    _age("s-busy")
    with caplog.at_level(logging.WARNING, logger="nabla.sessions"):
        _prune_now(monkeypatch, 1)
    assert _files() == {"s-new", "s-busy"}
    assert not sessions.prune_log_path().exists()
    assert not [record for record in caplog.records if "archive is at its cap" in record.getMessage()]


def test_a_candidate_that_cannot_be_read_right_now_is_kept_and_a_corrupt_one_is_dropped(root, monkeypatch):
    """지금 못 읽는 파일(다른 프로세스가 쥐었다)은 일이 남았는지 알 수 없다 - 이번에는 두고 다음 저장이 다시 본다. 파손 파일은 예전처럼 자른다."""
    BUSY["bot_running"]("s-held")
    sessions.save_doc(_plain("s-0"))
    _path("s-corrupt").write_text("{broken", encoding="utf-8")
    _age("s-held", "s-corrupt", "s-0")
    real = Path.read_text

    def read_text(self, *args, **kwargs):
        if self.name == "s-held.json":
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    _prune_now(monkeypatch, 1)
    assert _files() == {"s-new", "s-held"}
    assert sorted(_dropped()) == ["s-0", "s-corrupt"]
    monkeypatch.setattr(Path, "read_text", real)
    assert sessions.load_doc("s-held")["running"]["id"] == "item-1"


def test_one_file_that_cannot_be_removed_does_not_stop_the_rest_or_reach_the_log(root, monkeypatch, caplog):
    """Windows 의 공유 위반 - 못 지운 파일 하나 때문에 나머지 프룬과 장부가 통째로 빠지지 않는다. 장부는 실제로 버린 것만 적는다."""
    for sid in ("s-0", "s-1", "s-stuck"):
        sessions.save_doc(_plain(sid))
    _age("s-0", "s-1", "s-stuck")          # 상한 밖에서 가장 최신이 s-stuck 이라 먼저 지우려 든다
    real = Path.unlink

    def unlink(self, *args, **kwargs):
        if self.name == "s-stuck.json":
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    with caplog.at_level(logging.WARNING, logger="nabla.sessions"):
        _prune_now(monkeypatch, 1)
    monkeypatch.setattr(Path, "unlink", real)
    assert _files() == {"s-new", "s-stuck"}
    assert sorted(_dropped()) == ["s-0", "s-1"]
    assert any("dropped 2 oldest session(s)" in record.getMessage() for record in caplog.records)
    # 다음 저장이 남은 것을 다시 본다
    sessions.save_doc(_plain("s-newer"))
    assert _files() == {"s-newer"} and sorted(_dropped()) == ["s-0", "s-1", "s-new", "s-stuck"]


# ── 지우기: 판정과 지우기가 한 구간이다 ──────────────────────────────────────
@pytest.mark.parametrize("kind", ["bot_running", "bot_queue_approved", "bot_queue_pending"])
def test_delete_refuses_a_bot_chat_with_work_and_takes_it_once_idle(root, kind):
    BUSY[kind]("s-bot")
    with pytest.raises(sessions.SessionBusy):
        sessions.delete_doc("s-bot")
    assert _path("s-bot").exists()
    sessions.update_doc("s-bot", lambda doc: {**doc, "queue": [], "running": None})
    assert sessions.delete_doc("s-bot") is True
    assert not _path("s-bot").exists() and sessions.delete_doc("s-bot") is False


@pytest.mark.parametrize("kind", ["shared_running", "shared_queue"])
def test_delete_still_takes_a_shared_session_with_work(root, kind):
    """공유 세션은 일이 남아 있어도 이 PC 의 주인이 지울 수 있다(D599) - 문서가 없는 대화의 차례는 닫는 쪽으로 풀린다. 바뀐 것은 봇 대화와 같은 잠금뿐이다."""
    BUSY[kind]("s-shared")
    assert sessions.delete_doc("s-shared") is True and not _path("s-shared").exists()


def test_delete_takes_a_corrupt_file_and_answers_false_for_a_missing_one(root):
    sessions.save_doc(_plain("s-ok"))
    _path("s-corrupt").write_text("{broken", encoding="utf-8")
    assert sessions.delete_doc("s-corrupt") is True and not _path("s-corrupt").exists()
    assert sessions.delete_doc("s-missing") is False
    assert sessions.delete_doc("..\\evil") is False
    assert _files() == {"s-ok"}


def test_delete_route_answers_409_for_a_busy_bot_chat_and_200_once_idle(client):
    BUSY["bot_queue_pending"]("s-bot")
    refused = client.delete("/api/chat/sessions/s-bot")
    assert refused.status_code == 409 and refused.json()["detail"] == OPERATED_BUSY
    assert _path("s-bot").exists()
    sessions.update_doc("s-bot", lambda doc: {**doc, "queue": []})
    assert client.delete("/api/chat/sessions/s-bot").status_code == 200
    assert client.delete("/api/chat/sessions/s-bot").status_code == 404


def _connection() -> dict:
    """묻지 않는 연결("Don't ask") - 여기서 재는 것은 지시와 지우기의 차례이지 비서의 물음(D763)이 아니다."""
    tasks.put_connection(BOT, {"kind": "personal", "service": "grok-bot", "can": {"chat_operate": True}, "permission_tier": "full_access",
                               "allow": {"agents": [AGENT], "workspace_roots": [], "max_permission": "plan"}}, session=True)
    return tasks.get_connection(BOT)


def _queued(sid: str, request_id: str) -> bool:
    if not _path(sid).exists():
        return False
    doc = json.loads(atomic_io.read_text(_path(sid), encoding="utf-8"))
    return any(row.get("request_id") == request_id for row in doc.get("queue") or [])


def test_an_instruction_accepted_just_before_the_file_goes_is_never_lost(client, monkeypatch):
    """지우기가 파일을 지우려는 바로 그 순간 봇의 지시가 도착한다. 지시가 받아들여졌으면 대화는 남아 있어야 하고(지우기는 409), 지우기가 이겼으면
    그 지시는 받아들여지지 않았어야 한다(없는 대화). 잠금이 따로이던 때는 둘 다 성공하고 받은 지시가 대화와 함께 사라졌다."""
    conn = _connection()
    sid = "s-bot"
    _bot_chat(sid, since=conn.get("created_at"))
    sent: dict = {}
    entered, done = threading.Event(), threading.Event()

    def bot_sends():
        try:
            _, sent["accepted"] = chat_operate.send(conn, sid, {"request_id": "c-2", "message": "Then list the risks"})
        except tasks.NotFound:
            sent["accepted"] = False
        except BaseException as exc:  # noqa: BLE001 - 시험이 그대로 보고한다
            sent["error"] = exc
        finally:
            done.set()

    sender = threading.Thread(target=bot_sends, daemon=True)
    real_update, real_unlink = sessions.update_doc, atomic_io.unlink

    def update_doc(target, mutate):
        if threading.current_thread() is sender:
            entered.set()                       # 보내는 쪽이 쓰기에 들어섰다 - 여기서 끝나거나(잠금이 따로) 잠금을 기다린다
        return real_update(target, mutate)

    def unlink(target, **kwargs):
        if Path(target) == _path(sid) and not sender.ident:
            sender.start()
            if entered.wait(20):
                done.wait(GRACE)
        return real_unlink(target, **kwargs)

    monkeypatch.setattr(sessions, "update_doc", update_doc)
    monkeypatch.setattr(atomic_io, "unlink", unlink)
    response = client.delete(f"/api/chat/sessions/{sid}")
    assert done.wait(60), "the instruction never finished"
    assert "error" not in sent, sent
    if sent["accepted"]:
        assert response.status_code == 409 and response.json()["detail"] == OPERATED_BUSY and _queued(sid, "c-2")
    else:
        assert response.status_code == 200 and not _path(sid).exists()


def test_a_delete_that_lands_in_the_middle_of_an_accepted_instruction_does_not_take_the_chat(client, monkeypatch):
    """봇의 지시가 문서를 읽고 고치는 사이에 지우기가 온다. 지우기는 그 쓰기가 끝나기를 기다렸다가 받은 지시를 보고 거절한다(409). 잠금이 따로이던 때는
    지웠다고 답한(200) 대화가 그 쓰기로 되살아났다."""
    conn = _connection()
    sid = "s-bot"
    _bot_chat(sid, since=conn.get("created_at"))
    result: dict = {}

    def owner_deletes():
        try:
            result["response"] = client.delete(f"/api/chat/sessions/{sid}")
        except BaseException as exc:  # noqa: BLE001
            result["error"] = exc

    deleter = threading.Thread(target=owner_deletes, daemon=True)
    real_update = sessions.update_doc

    def update_doc(target, mutate):
        def hooked(prev):
            if target == sid and not deleter.ident:
                deleter.start()
                deleter.join(GRACE)             # 잠금이 따로면 지우기가 여기서 끝난다. 한 잠금이면 기다리는 채로 돌아온다
            return mutate(prev)

        return real_update(target, hooked)

    monkeypatch.setattr(sessions, "update_doc", update_doc)
    _, accepted = chat_operate.send(conn, sid, {"request_id": "c-2", "message": "Then list the risks"})
    deleter.join(60)
    assert not deleter.is_alive() and "error" not in result, result
    assert accepted is True
    assert result["response"].status_code == 409 and result["response"].json()["detail"] == OPERATED_BUSY
    assert _queued(sid, "c-2")


def test_a_write_that_started_before_a_delete_does_not_bring_the_session_back(root, monkeypatch):
    """공유 세션의 요청 쓰기와 지우기 - 지우기는 그 쓰기 뒤에 서서 요청이 든 문서를 지운다. 잠금이 따로이던 때는 지웠다고 답한 뒤 그 쓰기가 파일을 되살렸다."""
    sid = "s-shared"
    _shared(sid)
    result: dict = {}
    deleter = threading.Thread(target=lambda: result.update(deleted=sessions.delete_doc(sid)), daemon=True)

    def append(prev):
        deleter.start()
        deleter.join(GRACE)
        return {**prev, "queue": [*prev["queue"], _request(2)]}

    written = sessions.update_doc(sid, append)
    deleter.join(60)
    assert not deleter.is_alive()
    assert [row["id"] for row in written["queue"]] == ["req-2"]
    assert result["deleted"] is True and not _path(sid).exists()


def test_racing_instructions_and_deletes_always_end_in_one_serial_order(root):
    """스레드 여럿이 한 봇 대화에 지시를 넣는 동안 지우기가 온다(훅 없이, 여러 번). 어느 순서로 끝나든 결과는 한 줄로 세운 순서 가운데 하나다 -
    받아들인 지시가 있으면 지우기는 거절됐고 그 지시는 모두 디스크에 있다. 지우기가 이겼으면 받아들인 지시가 없다."""
    def instruct(sid: str, n: int, accepted: list) -> None:
        def append(prev):
            if not sessions.is_operated(prev):
                return None                    # 없는 대화 - 받지 않는다(`chat_operate.send` 의 404)
            accepted.append(n)
            return {**prev, "queue": [*prev["queue"], _instruction(n, approval="pending")]}

        sessions.update_doc(sid, append)

    for attempt in range(12):
        sid = f"s-race-{attempt}"
        _bot_chat(sid)
        accepted: list = []
        outcome: dict = {}
        start = threading.Barrier(4)

        def delete(sid=sid, outcome=outcome, start=start) -> None:
            start.wait()
            try:
                outcome["deleted"] = sessions.delete_doc(sid)
            except sessions.SessionBusy:
                outcome["deleted"] = "busy"

        def send(n: int, sid=sid, accepted=accepted, start=start) -> None:
            start.wait()
            instruct(sid, n, accepted)

        threads = [threading.Thread(target=delete), *[threading.Thread(target=send, args=(n,)) for n in (1, 2, 3)]]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        assert not any(thread.is_alive() for thread in threads)
        if accepted:
            assert outcome["deleted"] == "busy", (attempt, accepted, outcome)
            on_disk = json.loads(_path(sid).read_text(encoding="utf-8"))
            assert sorted(row["id"] for row in on_disk["queue"]) == sorted(f"item-{n}" for n in accepted)
        else:
            assert outcome["deleted"] is True and not _path(sid).exists(), (attempt, outcome)

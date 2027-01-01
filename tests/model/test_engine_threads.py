"""엔진 스레드 API 의 Nabla 쪽(D651 3단계 - 설계 §5.1) — 기록 · 걸음과 `commandId` · 대상 해석 · 호출자 허락 · 엔진이 없을 때.

세계는 `_engine_fake.engine_world` 다 - 채팅 엔진 시험의 세계(기반 등록 넷 `claude` · `claude-work` · `codex` · `agy`) 위에 `nabla engine setup` 을 마치고, 엔진
서버 자리에 메모리 가짜(httpx `MockTransport`)를 끼운다. 모델 · CLI · 소켓은 하나도 뜨지 않는다. 비밀 꼴 글자는 실행 중에 짓는다.
"""
from __future__ import annotations

import os
import re

import pytest

from backend import chat_engine, chat_engines, engine_threads, roster, task_threads, tasks
from backend.chat_engine import EngineError

from _agent_specs import base_doc
from _chat_engine_world import account, custom, fake_openai_key
from _engine_fake import MANAGED_ORIGIN, TASK_CONN, delegated_task, engine_world, managed_engine, nabla_door, task_connection


@pytest.fixture
def world(tmp_path, monkeypatch):
    root, fake = engine_world(tmp_path, monkeypatch)
    return root, fake


def _start_tui(fake, *, target_id: str = "claude", text="Fix the login redirect", workspace=None, runtime_mode="approval-required",
               interaction_mode="default", title="Fix the login redirect", **extra):
    target, refusal = engine_threads.target_for(target_id)
    assert refusal is None, refusal
    return engine_threads.start(caller_kind="tui", caller_key=None, sender="person", target=target,
                                workspace=workspace or {"path": None, "alias": None, "strategy": "root", "scratch": True},
                                runtime_mode=runtime_mode, interaction_mode=interaction_mode, title=title, text=text, **extra)


def _start_task(task, *, target_id: str = "claude", text="Fix the login redirect"):
    target, refusal = engine_threads.target_for(target_id)
    assert refusal is None, refusal
    return engine_threads.start(caller_kind="task", caller_key=task["id"], sender="nabla", target=target,
                                workspace=engine_threads.check_workspace({"path": task["workspace"], "alias": task["workspace_ref"]}),
                                runtime_mode="auto-accept-edits", interaction_mode="default", title="Fix the login redirect", text=text)


# ── 기록 ─────────────────────────────────────────────────────────────────────
def test_a_thread_is_recorded_before_the_engine_hears_of_it(world):
    root, fake = world
    seen = []

    def before(method, path, body):
        if path == engine_threads.THREADS_PATH:
            record = engine_threads.read_record(body["threadId"])
            seen.append(record)
            assert record is not None, "the engine heard of a thread Nabla had not written down"
            step = record["dispatches"][0]
            assert (step["command_id"], step["message_id"], step["kind"], step["run_id"]) == (
                body["commandId"], body["message"]["messageId"], "create", None)

    fake.before = before
    answer = _start_tui(fake)
    assert len(seen) == 1
    record = engine_threads.read_record(answer["threadId"])
    assert record["dispatches"][0]["run_id"] == answer["runId"] and answer["runId"].startswith("run:thread:")
    assert record["target"]["instance_id"] == "claudeAgent" and record["caller"] == {"kind": "tui", "key": answer["threadId"],
                                                                                      "label": "Terminal chat"}
    # 엔진에 간 것: 비밀 머리 · 사람의 도장 · 그 스레드 id 와 메시지 id
    assert fake.secrets_seen and all(fake.secrets_seen)
    assert fake.threads[answer["threadId"]]["createdBy"] == "user" and fake.threads[answer["threadId"]]["creationSource"] == "server"


def test_the_record_holds_ids_and_the_caller_but_no_secret_home_folder_or_message(world):
    root, fake = world
    folder = account("claude-team", root)
    fake.instances.append({"instanceId": "work", "driver": "claudeAgent", "homePath": str(folder), "enabled": True,
                           "models": ["claude-sonnet-5-5"]})
    leaked = "Use OPENAI_API_KEY=" + fake_openai_key() + " when you run it"
    answer = _start_tui(fake, target_id="claude-team", text=leaked)
    raw = engine_threads.record_path(answer["threadId"]).read_text(encoding="utf-8")
    assert fake_openai_key() not in raw and "OPENAI_API_KEY" not in raw and str(folder) not in raw and folder.name not in raw
    assert chat_engine.read_embed_secret() not in raw
    assert fake.calls[-1][2]["target"] == {"driver": "claudeAgent", "homePath": str(folder)}     # 홈 폴더는 엔진에 보내는 대상에만 있다
    assert engine_threads.read_record(answer["threadId"])["target"]["instance_id"] == "work"


def test_command_ids_are_stable_per_caller_thread_and_step():
    thread, other = engine_threads.new_id(), engine_threads.new_id()
    first = engine_threads.command_id("task", "task_abc", 1, thread)
    assert re.fullmatch(r"nabla:[0-9a-f]{40}", first)
    assert first == engine_threads.command_id("task", "task_abc", 1, thread)
    # 같은 Task 의 새 스레드는 다른 값이다 - 앞 스레드의 영수증이 새 스레드의 첫 걸음을 막지 않는다
    assert len({first, engine_threads.command_id("task", "task_abc", 2, thread), engine_threads.command_id("tui", "task_abc", 1, thread),
                engine_threads.command_id("task", "task_abd", 1, thread), engine_threads.command_id("task", "task_abc", 1, other)}) == 5


def test_the_dispatch_rows_keep_the_last_500_and_always_the_create_step(world):
    _, fake = world
    answer = _start_tui(fake)
    for _ in range(engine_threads.DISPATCH_KEEP + 20):
        engine_threads._new_step(answer["threadId"], caller_key=None, kind="message", sender="person", request_key=None, message=True,
                                 text="again")
    rows = engine_threads.read_record(answer["threadId"])["dispatches"]
    assert len(rows) == engine_threads.DISPATCH_KEEP
    assert rows[0]["kind"] == "create" and rows[0]["step"] == 1 and rows[-1]["step"] == engine_threads.DISPATCH_KEEP + 21


def test_a_lost_answer_is_sent_again_with_the_same_ids_and_the_engine_replays_it(world):
    root, fake = world
    task_connection(root)
    task = delegated_task(root)
    fake.down = True
    with pytest.raises(EngineError) as down:
        _start_task(task)
    assert (down.value.status, down.value.code) == (503, "engine_unreachable") and down.value.message == engine_threads.ENGINE_DOWN
    [kept] = engine_threads.list_records("task")
    assert kept["closed_at"] is None and kept["dispatches"][0]["run_id"] is None              # 결과를 모르면 연 채로 둔다
    fake.down = False
    first = _start_task(task)
    again = _start_task(task)
    assert first["threadId"] == again["threadId"] == kept["thread_id"]
    assert first["replayed"] is False and again["replayed"] is True and again["runId"] == first["runId"]
    commands = [body["commandId"] for method, path, body in fake.calls if path == engine_threads.THREADS_PATH]
    assert len(set(commands)) == 1 == len(engine_threads.list_records("task"))


def test_a_task_started_again_on_a_new_thread_never_reuses_the_old_threads_command(world):
    """앞 스레드의 만들기가 엔진에 닿았는데(영수증이 있다) 기록이 닫혔으면 다시 하기는 새 스레드다 - 그 첫 걸음의 commandId 가 달라 엔진이 막지 않는다."""
    root, fake = world
    task_connection(root)
    task = delegated_task(root)
    first = _start_task(task)
    engine_threads.close(first["threadId"], reason="missing")
    again = _start_task(task)
    assert again["threadId"] != first["threadId"] and again["replayed"] is False
    commands = [body["commandId"] for _, path, body in fake.calls if path == engine_threads.THREADS_PATH]
    assert len(commands) == 2 and commands[0] != commands[1]


def test_a_send_the_engine_refuses_is_marked_and_not_chased(world):
    from backend.engine_watch import _unacked

    _, fake = world
    answer = _start_tui(fake)
    fake.forget(answer["threadId"])
    with pytest.raises(EngineError) as gone:
        engine_threads.send(answer["threadId"], text="Hello?", sender="person")
    assert (gone.value.status, gone.value.code) == (404, "thread_not_found")
    record = engine_threads.read_record(answer["threadId"])
    assert record["dispatches"][-1]["refused"] == "thread_not_found" and record["dispatches"][-1]["run_id"] is None
    assert _unacked(record) is False


def test_listing_opens_new_files_first_and_leaves_old_files_closed(world):
    import os

    _, fake = world
    old, middle, new = (_start_tui(fake)["threadId"] for _ in range(3))
    stale = engine_threads.record_path(old)
    os.utime(stale, (stale.stat().st_atime - 3 * 86400, stale.stat().st_mtime - 3 * 86400))
    assert {doc["thread_id"] for doc in engine_threads.list_records(within=86400)} == {middle, new}
    assert {doc["thread_id"] for doc in engine_threads.list_records(within=86400, include=[old])} == {old, middle, new}
    assert len(engine_threads.list_records(limit=2)) == 2 and old not in {doc["thread_id"] for doc in engine_threads.list_records(limit=2)}


def test_a_timeout_keeps_the_record_open_for_the_same_step(world):
    _, fake = world
    fake.slow = True
    with pytest.raises(EngineError) as slow:
        _start_tui(fake, request_key="tui-1")
    assert (slow.value.status, slow.value.code) == (504, "engine_timeout")
    fake.slow = False
    answer = _start_tui(fake, request_key="tui-1")
    assert [doc["thread_id"] for doc in engine_threads.list_records("tui")] == [answer["threadId"]]
    with pytest.raises(EngineError) as reused:
        _start_tui(fake, request_key="tui-1", text="Something else")
    assert (reused.value.status, reused.value.code) == (409, "request_key_reused")


@pytest.mark.parametrize("change", ["workspace", "runtime_mode", "interaction_mode", "target", "model", "title"])
def test_a_request_key_reused_with_the_same_text_but_other_settings_is_a_conflict(world, tmp_path, change):
    """결과를 모르는 만들기의 다시 하기는 같은 명령이어야 한다(R2) - 글이 같아도 작업 폴더 · 권한 · 상대 · 모델 · 이름이 다르면 앞 시도의 설정을 조용히 쓰지 않고 409 다.
    같은 명령의 다시 하기는 같은 스레드 · 같은 걸음이다."""
    _, fake = world
    first = _start_tui(fake, request_key="tui-1")
    again = _start_tui(fake, request_key="tui-1")
    assert again["threadId"] == first["threadId"] and again["replayed"] is True
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    other = {"workspace": {"workspace": engine_threads.check_workspace({"path": str(folder)})},
             "runtime_mode": {"runtime_mode": "auto-accept-edits"}, "interaction_mode": {"interaction_mode": "plan"},
             "target": {"target_id": "codex"}, "model": {"model": "claude-opus-5-5"}, "title": {"title": "Another name"}}[change]
    with pytest.raises(EngineError) as reused:
        _start_tui(fake, request_key="tui-1", **other)
    assert (reused.value.status, reused.value.code) == (409, "request_key_reused")
    assert [doc["thread_id"] for doc in engine_threads.list_records("tui")] == [first["threadId"]]


def test_an_engine_refusal_closes_the_record_and_the_next_try_is_a_new_thread(world):
    root, fake = world
    custom("reviewer")
    chat_engine.write_setting("reviewer", enabled=True)
    target, _ = engine_threads.target_for("reviewer")
    task_connection(root, agents=("reviewer",))
    task = delegated_task(root, agent="reviewer")
    with pytest.raises(EngineError) as refused:                                               # 엔진이 아직 그 에이전트를 모른다
        engine_threads.start(caller_kind="task", caller_key=task["id"], sender="nabla", target=target,
                             workspace={"path": None, "alias": None, "strategy": "root", "scratch": True},
                             runtime_mode="approval-required", interaction_mode="default", title="x", text="go")
    assert (refused.value.status, refused.value.code) == (404, "agent_unavailable")
    [closed] = engine_threads.list_records("task")
    assert closed["closed_at"] and closed["closed_reason"] == "agent_unavailable"
    fake.agent("reviewer")
    answer = engine_threads.start(caller_kind="task", caller_key=task["id"], sender="nabla", target=target,
                                  workspace={"path": None, "alias": None, "strategy": "root", "scratch": True},
                                  runtime_mode="approval-required", interaction_mode="default", title="x", text="go")
    assert answer["threadId"] != closed["thread_id"] and answer["instanceId"] == "nabla-reviewer"


def test_nothing_is_written_or_sent_when_the_engine_is_not_set_up(world, monkeypatch):
    root, fake = world
    chat_engine.embed_secret_file().unlink()
    with pytest.raises(EngineError) as missing:
        _start_tui(fake)
    assert (missing.value.status, missing.value.code) == (409, "engine_not_configured")
    assert engine_threads.list_records() == [] and fake.calls == []
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, "http://192.168.0.5:43773")
    with pytest.raises(EngineError) as remote:
        engine_threads.statuses([engine_threads.new_id()])
    assert remote.value.code == "engine_not_configured" and fake.calls == []


def test_a_wrong_secret_is_the_engines_401(world):
    _, fake = world
    fake.secret = "0" * 64
    with pytest.raises(EngineError) as refused:
        _start_tui(fake)
    assert (refused.value.status, refused.value.code) == (401, "embed_secret_invalid")


# ── 데스크톱 관리 모드(D659 - 계약 6a) ──────────────────────────────────────────
# 데스크톱 앱의 백엔드가 감독하는 엔진에는 embed 와 같은 규칙으로만 부른다: 자리는 감독의 엔진 하나이고(`NABLA_ENGINE_*_ORIGIN` 은 세지 않는다) 그 엔진이 준비돼 지금
# 살아 있을 때, 건강부터 물어 감독이 준 instance 가 답한 뒤에만 비밀을 싣는다. 감독은 그 상태만 갈음한다(`_engine_fake.managed_engine`)
def _secret_calls(fake) -> list[str]:
    return [path for _, path, _ in fake.calls if path != chat_engine.HEALTH_PATH]


def test_in_the_desktop_app_thread_calls_reach_only_the_supervisors_engine_after_its_instance_answers(world, monkeypatch):
    _, fake = world
    managed_engine(monkeypatch, fake)
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, "http://127.0.0.1:43773")             # 상주 · 개발 엔진의 자리 - 관리 모드에서는 세지 않는다
    answer = _start_tui(fake)
    engine_threads.statuses([answer["threadId"]])
    assert answer["threadId"] in fake.threads and fake.secrets_seen == [True, True]
    assert set(fake.origins) == {MANAGED_ORIGIN}
    paths = [path for _, path, _ in fake.calls]
    assert paths == [chat_engine.HEALTH_PATH, engine_threads.THREADS_PATH, chat_engine.HEALTH_PATH, engine_threads.STATUS_PATH]


@pytest.mark.parametrize("answers_as", [None, "1c2d3e4f-5a6b-4c7d-8e9f-a0b1c2d3e4f5"])
def test_in_the_desktop_app_a_process_on_the_engines_port_that_is_not_its_instance_never_gets_the_secret(world, monkeypatch, answers_as):
    """엔진이 죽은 사이 그 포트를 잡은 남 - instance 를 말하지 않거나(관리 모드 밖의 엔진) 다른 instance 를 말한다. 아무것도 보내지 않았으므로 닿지 않음이다."""
    _, fake = world
    managed_engine(monkeypatch, fake)
    fake.instance = answers_as
    with pytest.raises(EngineError) as down:
        _start_tui(fake)
    assert (down.value.status, down.value.code) == (503, "engine_unreachable") and down.value.message == engine_threads.ENGINE_DOWN
    assert _secret_calls(fake) == [] and fake.secrets_seen == []
    with pytest.raises(EngineError):
        engine_threads.statuses([engine_threads.new_id()])
    assert _secret_calls(fake) == [] and set(fake.origins) == {MANAGED_ORIGIN}


@pytest.mark.parametrize("state, alive", [("starting", False), ("failed", False), ("refused", False), ("running", False)])
def test_in_the_desktop_app_nothing_is_called_or_written_while_the_supervisors_engine_is_not_running(world, monkeypatch, state, alive):
    _, fake = world
    managed_engine(monkeypatch, fake, state=state, alive=alive)
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, "http://127.0.0.1:43773")
    with pytest.raises(EngineError) as down:
        _start_tui(fake)
    assert (down.value.status, down.value.code) == (503, "engine_unreachable") and down.value.message == engine_threads.ENGINE_DOWN
    assert down.value.hint == engine_threads.MANAGED_DOWN_HINT
    assert fake.calls == [] and engine_threads.list_records() == []
    with pytest.raises(EngineError) as reading:
        engine_threads.statuses([engine_threads.new_id()])
    assert reading.value.code == "engine_unreachable" and fake.calls == []


def test_in_the_desktop_app_an_origin_setting_does_not_make_the_engine_unconfigured(world, monkeypatch):
    """데이터 뿌리의 `.env` 에 남은 틀린 출처는 관리 모드의 자리를 바꾸지도 막지도 않는다."""
    _, fake = world
    managed_engine(monkeypatch, fake)
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, "http://192.168.0.5:43773")
    assert engine_threads.configured() is True
    answer = _start_tui(fake)
    assert answer["threadId"] in fake.threads and set(fake.origins) == {MANAGED_ORIGIN}
    chat_engine.embed_secret_file().unlink()
    assert engine_threads.configured() is False                                              # `nabla engine setup` 이 만든 것은 그대로 잰다


def test_messages_queue_or_steer_and_fill_their_run_ids(world):
    _, fake = world
    answer = _start_tui(fake)
    queued = engine_threads.send(answer["threadId"], text="Then add a test", sender="person")
    assert queued["delivery"] == "queued" and queued["runId"].endswith(":ordinal:2")
    steered = engine_threads.send(answer["threadId"], text="Use pytest", sender="person", mode="steer")
    assert steered["delivery"] == "steered" and steered["runId"] == answer["runId"]
    rows = engine_threads.read_record(answer["threadId"])["dispatches"]
    assert [(row["kind"], row["run_id"]) for row in rows] == [("create", answer["runId"]), ("message", queued["runId"]),
                                                             ("message", answer["runId"])]
    assert [a["phase"] for a in fake.admissions] == ["turn.start", "turn.steer"]              # 대기열의 run 은 시작할 때 문을 지난다
    assert fake.admissions[-1]["messageId"] == steered["messageId"]
    fake.finish(answer["threadId"])
    assert fake.admissions[-1]["phase"] == "turn.start" and fake.admissions[-1]["messageId"] == queued["messageId"]


def test_the_same_request_key_sends_the_same_step_again(world):
    _, fake = world
    answer = _start_tui(fake)
    first = engine_threads.send(answer["threadId"], text="Once", sender="person", request_key="k-1")
    again = engine_threads.send(answer["threadId"], text="Once", sender="person", request_key="k-1")
    assert again["replayed"] is True and again["messageId"] == first["messageId"]
    assert len(engine_threads.read_record(answer["threadId"])["dispatches"]) == 2


@pytest.mark.parametrize("change", [{"mode": "steer"}, {"mode": "restart"}, {"attachments": ({"type": "image", "id": "att-1"},)},
                                    {"sender": "nabla"}])
def test_a_message_request_key_reused_for_another_command_is_a_conflict(world, change):
    """보내기의 다시 하기도 명령 전체에 묶인다(census 39 · 50) - 같은 열쇠 · 같은 글이어도 자리(queue · steer · restart) · 첨부 · 도장이 다르면 앞 걸음을 조용히 쓰지
    않고 409 `request_key_reused` 다. 같은 명령의 다시 하기는 그대로 같은 걸음이다."""
    _, fake = world
    answer = _start_tui(fake)
    first = engine_threads.send(answer["threadId"], text="Once", sender="person", request_key="k-1")
    assert engine_threads.send(answer["threadId"], text="Once", sender="person", request_key="k-1")["messageId"] == first["messageId"]
    sent = len(fake.calls)
    with pytest.raises(EngineError) as reused:
        engine_threads.send(answer["threadId"], **{"text": "Once", "sender": "person", "request_key": "k-1", **change})
    assert (reused.value.status, reused.value.code) == (409, "request_key_reused")
    assert len(fake.calls) == sent and len(engine_threads.read_record(answer["threadId"])["dispatches"]) == 2


def test_a_stop_or_an_answer_request_key_reused_for_another_command_is_a_conflict(world):
    """멈춤도 같다 - 같은 열쇠의 멈춤이 다른 run · Stop 을 가리키면 409 `request_key_reused` 다. 답은 그 지문이 열쇠에 들어, 같은 요청 · 같은 낱말의 다른 한마디 · 다른
    답 글은 새 걸음(새 commandId)이다 - 앞 답이 닿았으면 엔진이 먼저 온 답을 이긴 쪽으로 409 `request_not_pending` 을 내고, 앞 답을 조용히 다시 보내지 않는다."""
    _, fake = world
    answer = _start_tui(fake)
    approval = fake.ask(answer["threadId"])
    engine_threads.answer(answer["threadId"], approval, decision="decline", feedback="Not on main")
    assert engine_threads.answer(answer["threadId"], approval, decision="decline", feedback="Not on main")["status"] == "resolved"
    with pytest.raises(EngineError) as other:
        engine_threads.answer(answer["threadId"], approval, decision="decline", feedback="Use the release branch")
    assert (other.value.status, other.value.code) == (409, "request_not_pending")
    assert fake.threads[answer["threadId"]]["requests"][approval]["feedback"] == "Not on main"           # 먼저 온 답이 남는다
    question = fake.ask(answer["threadId"], kind="user_input", detail="Which branch?", answer="questions")
    engine_threads.answer(answer["threadId"], question, answers={"branch": "main"})
    with pytest.raises(EngineError) as changed:
        engine_threads.answer(answer["threadId"], question, answers={"branch": "dev"})
    assert (changed.value.status, changed.value.code) == (409, "request_not_pending")
    assert fake.threads[answer["threadId"]]["requests"][question]["answers"] == {"branch": "main"}
    steps = [row for row in engine_threads.read_record(answer["threadId"])["dispatches"] if row["kind"] == "answer"]
    assert len(steps) == 4 and len({row["command_id"] for row in steps}) == 4                        # 같은 답의 다시 보내기만 같은 걸음이다
    engine_threads.interrupt(answer["threadId"], run_id=answer["runId"], request_key="esc-1")
    assert engine_threads.interrupt(answer["threadId"], run_id=answer["runId"], request_key="esc-1")["status"] is not None   # 같은 멈춤의 다시 하기
    with pytest.raises(EngineError) as stop:
        engine_threads.interrupt(answer["threadId"], stop=True, request_key="esc-1")
    assert (stop.value.status, stop.value.code) == (409, "request_key_reused")


def test_an_answer_the_engine_never_got_can_be_answered_again_with_other_words(world, monkeypatch):
    """답의 열쇠는 Nabla 가 짓는다(사람은 고를 수 없다) - 엔진이 받지 못한 답(닿지 않음) 뒤에 사람이 다른 한마디로 다시 거절하면 그 답이 엔진에 가 받아진다.
    같은 열쇠의 다른 답을 409 로 막으면 그 요청은 엔진에서 아직 기다리는데 Nabla 에서는 다시 답할 길이 없다(독립 검토의 P2)."""
    _, fake = world
    answer = _start_tui(fake)
    approval = fake.ask(answer["threadId"])
    real, failed = engine_threads._call, []

    def unreachable_once(method, path, **kwargs):
        if "/requests/" in path and not failed:
            failed.append(path)
            raise EngineError(503, "engine_unreachable", "The chat engine isn't running.")
        return real(method, path, **kwargs)

    monkeypatch.setattr(engine_threads, "_call", unreachable_once)
    with pytest.raises(EngineError) as lost:
        engine_threads.answer(answer["threadId"], approval, decision="decline", feedback="Not on main")
    assert lost.value.code == "engine_unreachable" and fake.threads[answer["threadId"]]["requests"][approval]["status"] == "pending"
    again = engine_threads.answer(answer["threadId"], approval, decision="decline", feedback="Use the release branch")
    assert again["status"] == "resolved"
    assert fake.threads[answer["threadId"]]["requests"][approval]["feedback"] == "Use the release branch"


def test_reconcile_fills_a_run_id_the_answer_never_brought_back(world):
    _, fake = world
    answer = _start_tui(fake)
    record, step = engine_threads._new_step(answer["threadId"], caller_key=None, kind="message", sender="person", request_key=None,
                                            message=True, text="lost")
    fake.threads[answer["threadId"]]["runs"].append({"runId": "run:thread:x:ordinal:9", "ordinal": 9, "status": "queued",
                                                     "userMessageId": step["message_id"], "startedAt": None, "completedAt": None,
                                                     "finalText": None, "finalTextTruncated": False, "signal": None})
    view = engine_threads.read(answer["threadId"])
    assert engine_threads.reconcile(answer["threadId"], view) == 1
    assert engine_threads.read_record(answer["threadId"])["dispatches"][-1]["run_id"] == "run:thread:x:ordinal:9"
    assert engine_threads.reconcile(answer["threadId"], view) == 0


def test_a_follow_up_task_on_the_same_thread_becomes_the_caller(world):
    root, fake = world
    task_connection(root)
    first = delegated_task(root)
    answer = _start_task(first)
    follow = delegated_task(root, request_id="r-follow")
    engine_threads.send(answer["threadId"], text="Now the tests", sender="nabla", caller_key=follow["id"], kind="follow_up",
                        request_key=f"follow_up:{follow['id']}")
    record = engine_threads.read_record(answer["threadId"])
    assert record["caller"]["key"] == follow["id"] and record["dispatches"][-1]["caller"] == follow["id"]
    assert record["dispatches"][-1]["command_id"] == engine_threads.command_id("task", follow["id"], 2, answer["threadId"])
    tasks._patch(first["id"], lambda cur: cur.update(status="completed"))
    assert engine_threads.grant(record) is None                                               # 이어가기는 지금의 Task(후속)로 잰다
    tasks._patch(follow["id"], lambda cur: cur.update(status="stopped"))
    assert engine_threads.grant(record)["code"] == "nabla_caller_closed"


def test_interrupt_and_answers_are_recorded_steps_and_a_late_answer_is_the_engines_409(world):
    _, fake = world
    answer = _start_tui(fake)
    request_id = fake.ask(answer["threadId"])
    done = engine_threads.answer(answer["threadId"], request_id, decision="accept")
    assert done == {"requestId": request_id, "status": "resolved"}
    again = engine_threads.answer(answer["threadId"], request_id, decision="accept")       # 같은 답 - 같은 걸음, 엔진이 다시 돌려준다
    assert again["status"] == "resolved"
    with pytest.raises(EngineError) as late:
        engine_threads.answer(answer["threadId"], request_id, decision="decline")
    assert (late.value.status, late.value.code) == (409, "request_not_pending")
    stopped = engine_threads.interrupt(answer["threadId"], stop=True)
    assert stopped == {"runId": answer["runId"], "status": "interrupt_requested"}
    assert engine_threads.interrupt(answer["threadId"], stop=True) == {"runId": None, "status": "no_active_run"}   # 멈출 것이 없다(멱등)
    kinds = [row["kind"] for row in engine_threads.read_record(answer["threadId"])["dispatches"]]
    assert kinds == ["create", "answer", "answer", "stop", "stop"]
    assert all(row["message_id"] is None for row in engine_threads.read_record(answer["threadId"])["dispatches"][1:])


def test_settle_records_a_step_replays_by_request_key_and_refuses_forgotten_threads(world):
    _, fake = world
    answer = _start_tui(fake)
    tid = answer["threadId"]
    fake.finish(tid, "Done")
    engine_threads.close(tid, reason="round_ended")
    first = engine_threads.settle(tid, request_key="settle:r1")
    assert first == {"threadId": tid, "settled": True, "replayed": False}
    assert fake.threads[tid]["settled"] is True
    again = engine_threads.settle(tid, request_key="settle:r1")
    assert again == {"threadId": tid, "settled": True, "replayed": True}
    record = engine_threads.read_record(tid)
    assert [row["kind"] for row in record["dispatches"]] == ["create", "settle"]
    assert record["dispatches"][1]["message_id"] is None

    engine_threads.forget(tid)
    sent = len(fake.calls)
    with pytest.raises(EngineError) as gone:
        engine_threads.settle(tid)
    assert (gone.value.status, gone.value.code) == (404, "thread_not_found")
    assert len(fake.calls) == sent


def test_a_request_id_with_the_engines_punctuation_reaches_the_engine_intact(world):
    """엔진의 요청 id 는 `:` · `%` 를 품을 수 있다 - 경로의 한 조각으로 퍼센트 부호화해 보낸다(엔진이 풀면 같은 id 다)."""
    _, fake = world
    answer = _start_tui(fake)
    plain = fake.ask(answer["threadId"])
    odd = "request:run%3Athread:1"
    thread = fake.threads[answer["threadId"]]
    thread["requests"][odd] = {**thread["requests"].pop(plain), "requestId": odd}
    assert engine_threads.answer(answer["threadId"], odd, decision="decline") == {"requestId": odd, "status": "resolved"}
    assert thread["requests"][odd]["decision"] == "decline"
    with pytest.raises(EngineError) as foreign:
        engine_threads.read("thread:project:abc")
    assert foreign.value.status == 404 and len([c for c in fake.calls if c[1].startswith("/api/nabla/threads/thread:")]) == 0


def test_auto_steers_a_running_turn_or_starts_one_and_restart_replaces_it(world):
    _, fake = world
    answer = _start_tui(fake)
    assert engine_threads.send(answer["threadId"], text="Also this", sender="person", mode="auto")["delivery"] == "steered"
    restarted = engine_threads.send(answer["threadId"], text="Start over", sender="person", mode="restart")
    assert restarted["delivery"] == "restarted" and restarted["runId"].endswith(":ordinal:2")
    fake.finish(answer["threadId"])
    assert engine_threads.send(answer["threadId"], text="Next", sender="person", mode="auto")["delivery"] == "started"
    with pytest.raises(EngineError) as refused:
        engine_threads.send(answer["threadId"], text="x", sender="person", mode="later")
    assert refused.value.code == "invalid_request"


def test_a_question_takes_answers_and_an_approval_takes_a_decision(world):
    _, fake = world
    answer = _start_tui(fake)
    question = fake.ask(answer["threadId"], kind="user_input", detail="Which branch?", answer="questions")
    with pytest.raises(EngineError) as wrong:
        engine_threads.answer(answer["threadId"], question, decision="accept")
    assert (wrong.value.status, wrong.value.code) == (400, "invalid_request")
    assert engine_threads.answer(answer["threadId"], question, answers={"branch": "main"})["status"] == "resolved"
    approval = fake.ask(answer["threadId"])
    with pytest.raises(EngineError) as noted:
        engine_threads.answer(answer["threadId"], approval, decision="accept", feedback="ok")      # 한마디는 거절에만 붙는다
    assert noted.value.status == 400
    assert engine_threads.answer(answer["threadId"], approval, decision="decline", feedback="Not on main")["status"] == "resolved"
    assert fake.threads[answer["threadId"]]["requests"][approval]["feedback"] == "Not on main"
    with pytest.raises(EngineError) as long_note:
        engine_threads.answer(answer["threadId"], approval, decision="decline", feedback="x" * (engine_threads.FEEDBACK_MAX + 1))
    assert long_note.value.code == "invalid_request"
    with pytest.raises(EngineError) as gone:
        engine_threads.answer(answer["threadId"], "req-nobody", decision="decline")
    assert (gone.value.status, gone.value.code) == (404, "request_not_found")


def test_the_fake_engine_refuses_a_field_the_contract_does_not_name_like_the_real_one(world):
    """음성 대조 - 진짜 엔진은 몸을 strict 로 읽는다(`decodeJsonBody`). 가짜도 그래야 클라이언트가 계약 밖의 칸을 싣기 시작하면 이 시험들이 빨개진다."""
    _, fake = world
    answer = _start_tui(fake)
    server = chat_engine.origins()[1]
    headers = {chat_engine.EMBED_HEADER: chat_engine.read_embed_secret()}
    with chat_engine._http(5) as client:
        extra = client.post(server + f"{engine_threads.THREADS_PATH}/{answer['threadId']}/messages", headers=headers,
                            json={"commandId": "nabla:" + "a" * 40, "messageId": engine_threads.new_id(), "sender": "person", "text": "x",
                                  "mode": "queue", "callerId": "task_1"})
        target = client.post(server + engine_threads.TARGETS_PATH, headers=headers,
                             json={"targets": [{"driver": "claudeAgent", "homePath": None, "account": "x"}]})
    assert extra.status_code == 400 and extra.json()["error"]["code"] == "invalid_request"
    assert target.status_code == 400


def test_the_fake_engine_answers_with_the_real_ones_codes_and_words(world):
    """가짜의 대조 - 진짜 엔진(포크 `NablaThreadApi.ts`, 계약 6a)의 상태 코드 · 낱말을 가짜도 낸다. 다른 줄기가 이 가짜 위에서 짠 흐름이 진짜 엔진에서도
    서게: 만들기는 다시 보내도 201, 답의 낱말은 보낸 순간의 것(문은 뒤에 온다), 기다리기는 run 이 끝나야 시간 안이고, 줄 선 run 은 멈출 수 없다."""
    _, fake = world
    server = chat_engine.origins()[1]
    headers = {chat_engine.EMBED_HEADER: chat_engine.read_embed_secret()}
    body = {"commandId": "nabla:" + "b" * 40, "threadId": engine_threads.new_id(), "sender": "person",
            "target": {"driver": "claudeAgent", "homePath": None}, "workspace": {"scratch": True}, "workspaceStrategy": "root",
            "title": "Fake parity", "runtimeMode": "approval-required", "interactionMode": "default", "model": None, "effort": None,
            "message": {"messageId": engine_threads.new_id(), "text": "Hello"}}
    with chat_engine._http(5) as client:
        first = client.post(server + engine_threads.THREADS_PATH, headers=headers, json=body)
        again = client.post(server + engine_threads.THREADS_PATH, headers=headers, json=body)
        effort = client.post(server + engine_threads.THREADS_PATH, headers=headers,
                             json={**body, "commandId": "nabla:" + "c" * 40, "threadId": engine_threads.new_id(), "effort": "turbo"})
        ghost = client.post(server + engine_threads.TARGETS_PATH, headers=headers, json={"targets": [{"agentId": "ghost"}]})
        upload = client.post(server + engine_threads.ATTACHMENTS_PATH, headers=headers, files={"file": ("notes.txt", b"hi", "text/plain")})
        empty = client.post(server + engine_threads.ATTACHMENTS_PATH, headers=headers, files={"file": ("empty.txt", b"", "text/plain")})
    assert (first.status_code, first.json()["status"], first.json()["replayed"]) == (201, "preparing", False)
    assert (again.status_code, again.json()["replayed"], again.json()["runId"]) == (201, True, first.json()["runId"])
    assert (effort.status_code, effort.json()["error"]["code"]) == (400, "effort_not_allowed")
    assert ghost.json()["targets"][0]["refusal"] == {"code": "agent_unavailable", "message": 'Nabla lists no agent "ghost" for chat.',
                                                     "hint": "unknown_agent"}
    assert upload.status_code == 201 and upload.json()["attachment"] | {"id": None} == {"type": "file", "id": None, "name": "notes.txt",
                                                                                       "mimeType": "text/plain", "sizeBytes": 2}
    assert (empty.status_code, empty.json()["error"]["code"]) == (400, "attachment_unusable")

    answer = _start_tui(fake)
    thread_id = answer["threadId"]
    assert engine_threads.wait(thread_id, timeout_ms=1)["timedOut"] is True                    # 도는 run 은 시간이 다 된다
    queued = engine_threads.send(thread_id, text="Next", sender="person", mode="queue")
    assert (queued["delivery"], queued["status"]) == ("queued", "queued")
    with pytest.raises(EngineError) as waiting_run:
        engine_threads.interrupt(thread_id, run_id=queued["runId"])
    assert (waiting_run.value.status, waiting_run.value.code) == (409, "thread_not_interruptible")
    with pytest.raises(EngineError) as other_run:
        engine_threads.wait(thread_id, run_id="run:thread:elsewhere:ordinal:1", timeout_ms=1)
    assert (other_run.value.status, other_run.value.code) == (404, "run_not_found")
    fake.finish(thread_id)
    fake.finish(thread_id)
    done = engine_threads.wait(thread_id, timeout_ms=1)
    assert (done["runId"], done["status"], done["timedOut"]) == (queued["runId"], "completed", False)
    with pytest.raises(EngineError) as no_turn:
        engine_threads.send(thread_id, text="Start over", sender="person", mode="restart")
    assert (no_turn.value.status, no_turn.value.code) == (409, "thread_not_steerable")
    empty_thread = _start_tui(fake, text=None)
    assert engine_threads.wait(empty_thread["threadId"], timeout_ms=1) == {"threadId": empty_thread["threadId"], "runId": None,
                                                                          "status": "idle", "timedOut": False, "pendingRequestCount": 0}


@pytest.mark.parametrize("text", ["", "   \n "])
def test_a_blank_first_message_makes_an_empty_thread(world, text):
    """빈 첫 말은 빈 메시지가 아니라 빈 스레드다 - 엔진은 글도 첨부도 없는 메시지를 받지 않는다."""
    _, fake = world
    made = _start_tui(fake, text=text)
    assert made["runId"] is None and made["messageId"] is None
    assert fake.calls[-1][2]["message"] is None and fake.threads[made["threadId"]]["runs"] == []
    assert engine_threads.read_record(made["threadId"])["dispatches"][0]["message_id"] is None


def test_an_empty_title_becomes_the_default_the_engine_accepts(world):
    _, fake = world
    target, _ = engine_threads.target_for("claude")
    made = engine_threads.start(caller_kind="tui", caller_key=None, sender="person", target=target,
                                workspace={"path": None, "alias": None, "strategy": "root", "scratch": True},
                                runtime_mode="approval-required", interaction_mode="default", title="  \n ", text=None)
    assert made["runId"] is None and made["messageId"] is None                                    # 빈 스레드
    assert fake.threads[made["threadId"]]["title"] == engine_threads.DEFAULT_TITLE


@pytest.mark.parametrize("body,code", [({"decision": "acceptAlways"}, "invalid_request"), ({}, "invalid_request"),
                                       ({"decision": "acceptForSession"}, "invalid_request"),
                                       ({"decision": "accept", "answers": {"q": "a"}}, "invalid_request"),
                                       ({"decision": "accept", "answers": "yes"}, "invalid_request")])
def test_an_answer_nabla_does_not_offer_is_refused_before_it_is_sent(world, body, code):
    _, fake = world
    answer = _start_tui(fake)
    request_id = fake.ask(answer["threadId"])
    sent = len(fake.calls)
    with pytest.raises(EngineError) as refused:
        engine_threads.answer(answer["threadId"], request_id, **body)
    assert refused.value.code == code and len(fake.calls) == sent


# ── 대상 해석(설계 §4.4) ───────────────────────────────────────────────────────
def test_a_specialized_agent_is_its_own_instance_and_a_refused_one_says_why(world):
    custom("reviewer")
    target, refusal = engine_threads.target_for("reviewer")
    assert target is None and refusal["code"] == "disabled"
    chat_engine.write_setting("reviewer", enabled=True, ceiling="edits")
    target, refusal = engine_threads.target_for("reviewer")
    assert refusal is None and target.body == {"agentId": "reviewer"} and target.kind == "specialized"
    assert (target.driver, target.ceiling, target.roster_agent) == ("claudeAgent", "auto-accept-edits", "reviewer")


def test_a_team_is_its_leads_instance_and_never_a_roster_agent(world):
    from backend import atomic_io, chat_engine_leads, storage

    custom("reviewer")
    atomic_io.write_json(storage.structures_dir() / "team.json", {
        "meta": {"id": "team", "name": "Team"},
        "graph": {"nodes": [{"id": "lead", "kind": "agent", "agent_ref": "reviewer", "role_prompt": "Lead."}], "edges": []}})
    aid = chat_engine_leads.team_agent_id("team")
    target, refusal = engine_threads.target_for(aid)
    assert refusal is None and target.body == {"agentId": aid} and target.kind == "team"
    assert (target.driver, target.roster_agent, target.agent_id) == ("claudeAgent", None, aid)
    row = next(r for r in engine_threads.candidates() if r["id"] == aid)
    assert row["teamId"] == "team" and row["leadName"] == "Reviewer"
    assert row["kind"] == "team" and row["rosterAgent"] is None and row["_target"] == {"agentId": aid}


def test_a_basic_agent_is_its_driver_and_account_folder(world):
    root, _ = world
    target, refusal = engine_threads.target_for("claude")
    assert refusal is None and target.body == {"driver": "claudeAgent", "homePath": None} and target.kind == "basic"
    codex, _ = engine_threads.target_for("codex")
    assert codex.body == {"driver": "codex", "homePath": None}
    folder = account("claude-team", root)
    team, _ = engine_threads.target_for("claude-team")
    assert team.body == {"driver": "claudeAgent", "homePath": str(folder)} and team.roster_agent == "claude-team"
    assert "homePath" not in str(team.record()) and str(folder) not in str(team.record())


@pytest.mark.parametrize("agent,code", [("kimi", "unsupported_base"), ("nobody", "unknown_agent"), ("../x", "unknown_agent"),
                                        ("sealed-claude", "isolated_harness"), ("off-claude", "disabled")])
def test_an_agent_the_engine_cannot_run_is_refused_with_a_reason(world, agent, code, monkeypatch):
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    root, _ = world
    roster.save_agent(base_doc("sealed-claude", "claude-code", harness_mode="isolated",
                               engine={"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(root / "sealed-claude")}}))
    roster.save_agent(base_doc("off-claude", "claude-code", enabled=False,
                               engine={"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(root / "off-claude")}}))
    roster.save_agent(base_doc("kimi", "kimi-code", engine={"model_id": "kimi-code", "command": "kimi"}))  # 엔진에 드라이버가 없는 CLI(D672)
    target, refusal = engine_threads.target_for(agent)
    assert target is None and refusal["code"] == code and refusal["message"]


def test_a_basic_agent_on_another_engine_driver_is_that_drivers_default_instance(world):
    """Claude Code · Codex 밖의 CLI 도 엔진에 드라이버가 있으면 그 드라이버의 기본 instance 가 대상이다(D672 - 계정 폴더 · 모델은 싣지 않는다)."""
    target, refusal = engine_threads.target_for("agy")
    assert refusal is None and target.body == {"driver": "antigravity", "homePath": None} and target.kind == "basic"


def test_the_design_assistant_is_a_target_when_it_is_installed(world, monkeypatch):
    from _chat_engine_world import del_on_openrouter

    del_on_openrouter(monkeypatch)          # D673 - Del 의 고정 모델(카탈로그의 OpenRouter 행)과 지어낸 열쇠가 있어야 Del 이 선다
    item = chat_engine.find("del")
    if item is None:
        pytest.skip("this install has no design assistant")
    target, refusal = engine_threads.target_for("del")
    assert refusal is None and target.kind == "assistant" and target.body == {"agentId": "del"} and target.roster_agent is None


# ── 호출자 허락(설계 §5.2) ─────────────────────────────────────────────────────
@pytest.mark.parametrize("status,message", [
    ("running", None), ("waiting", None),
    ("stopped", "This task was stopped in Nabla."), ("completed", "This task already finished in Nabla."),
    ("failed", "This task already finished in Nabla."), ("requested", "This task is waiting for approval in Nabla."),
    ("rejected", "This task is not running in Nabla."),
])
def test_a_task_thread_passes_only_while_its_task_runs(world, status, message):
    root, fake = world
    task_connection(root)
    task = delegated_task(root, status=status)
    from _engine_fake import write_record

    record = write_record(caller_kind="task", caller_key=task["id"])
    got = engine_threads.grant(record)
    assert got == (None if message is None else {"code": "nabla_caller_closed", "message": message})


def test_a_task_that_is_starting_passes_only_its_own_step(world):
    """시작 승인 길이 엔진을 부르는 동안(`engine_start` 표지 - `TaskService._start_engine` 이 보내기 전에 적고 끝나면 걷는다)만 그 Task 자신의 걸음이 지난다."""
    root, _ = world
    task_connection(root)
    task = delegated_task(root, status="requested")
    marker = task_threads.begin_start()
    tasks._patch(task["id"], lambda cur: cur.update(engine_start=marker))
    from _engine_fake import write_record

    record = write_record(caller_kind="task", caller_key=task["id"])
    try:
        assert engine_threads.grant(record, record["dispatches"][0]) is None
        assert engine_threads.grant(record)["code"] == "nabla_caller_closed"
    finally:
        task_threads.end_start(marker)
    assert engine_threads.grant(record, record["dispatches"][0])["code"] == "nabla_caller_closed"     # 시도가 끝났다 - 표지가 남아도 닫힌다


@pytest.mark.parametrize("left", [
    {"at": "2026-11-19T00:00:00Z"},                                                      # 세대가 없는 옛 꼴
    {"at": "2026-11-19T00:00:00Z", "generation": "0" * 32, "attempt": "a" * 32},         # 죽은 앞 프로세스의 표지
])
def test_a_start_marker_left_by_a_killed_backend_lets_nothing_through_and_startup_turns_it_into_an_uncertain_start(world, left):
    """시작 승인 길이 엔진을 부르는 중에 백엔드가 죽으면 표지를 걷지 못한다. 엔진은 따로 돌므로 늦게 온 첫 차례가 다시 뜬 백엔드의 문에 온다 - 그 Task 는 아직 requested 이고
    run 줄도 없다. 그 표지는 이 프로세스의 시도가 아니라 아무것도 허락하지 않고, 기동의 고치기가 결과를 모르는 시작 거절로 바꾼다(카드 · 닫기의 거두기가 그것을 읽는다)."""
    root, _ = world
    task_connection(root)
    task = delegated_task(root, status="requested")
    tasks._patch(task["id"], lambda cur: cur.update(engine_start=left))
    from _engine_fake import write_record

    record = write_record(caller_kind="task", caller_key=task["id"])
    assert engine_threads.grant(record, record["dispatches"][0]) == {"code": "nabla_caller_closed",
                                                                     "message": "This task is waiting for approval in Nabla."}
    live = delegated_task(root, status="requested")
    marker = task_threads.begin_start()
    tasks._patch(live["id"], lambda cur: cur.update(engine_start=marker))
    try:
        assert tasks.reconcile_engine_starts() == [task["id"]]                          # 이 프로세스의 살아 있는 시도는 건드리지 않는다
        assert tasks.read_task(live["id"])["engine_start"] == marker
    finally:
        task_threads.end_start(marker)
    fixed = tasks.read_task(task["id"])
    assert "engine_start" not in fixed and fixed["status"] == "requested"
    assert fixed["start_error"]["uncertain"] is True and fixed["start_error"]["detail"] == tasks.RESTARTED_WHILE_STARTING
    assert tasks._start_attempted(fixed)                                                 # 닫히면 남은 일을 거둔다
    assert tasks.reconcile_engine_starts() == []


def test_a_start_another_live_backend_is_making_is_not_reconciled_until_that_process_dies(world):
    """같은 데이터 뿌리의 다른 백엔드 프로세스가 지금 엔진을 부르는 시작은 세대가 달라도 낡지 않았다(census 38) - 그 시도의 임대(파일 잠금)를 그 프로세스가 쥐고
    있다. 기동의 고치기는 그것을 결과를 모르는 거절로 바꾸지 않고, 이 프로세스의 문은 그 시도로 아무것도 지나게 하지 않는다. 그 프로세스가 죽으면 OS 가 잠금을 풀고
    다음 고치기가 고친다. 다른 프로세스는 진짜 하위 프로세스다(이 시험이 띄우고 그 PID 로만 끝낸다)."""
    import subprocess
    import sys
    from pathlib import Path

    from _engine_fake import write_record

    root, _ = world
    task_connection(root)
    task = delegated_task(root, status="requested")
    from backend import storage

    attempt = "b" * 32
    lease = storage.root() / "inbox" / "engine-starts" / f"{attempt}.lock"          # 시도의 임대 자리(`task_threads._lease_path`)
    lease.parent.mkdir(parents=True, exist_ok=True)
    holder = subprocess.Popen(
        [sys.executable, "-c", "import sys, time; from pathlib import Path; from backend import filelock\n"
                               "with filelock.exclusive(Path(sys.argv[1]), timeout=5):\n    print('held', flush=True); time.sleep(120)\n", str(lease)],
        cwd=str(Path(__file__).resolve().parents[2]), stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        marker = {"at": "2026-11-19T00:00:00Z", "generation": "1" * 32, "attempt": attempt}
        tasks._patch(task["id"], lambda cur: cur.update(engine_start=marker))
        assert task_threads.stale_start(tasks.read_task(task["id"])) is False
        assert tasks.reconcile_engine_starts() == []
        assert tasks.read_task(task["id"])["engine_start"] == marker and "start_error" not in tasks.read_task(task["id"])
        record = write_record(caller_kind="task", caller_key=task["id"])
        assert engine_threads.grant(record, record["dispatches"][0])["code"] == "nabla_caller_closed"   # 남의 시도는 이 문을 지나지 못한다
    finally:
        holder.kill()
        holder.wait(timeout=30)
        holder.stdout.close()
    # Windows 는 죽은 프로세스의 바이트 범위 잠금을 비동기로 푼다 - 부하 아래서는 잠깐 쥔 채로 보일 수 있어 풀릴 때까지(최대 10초) 기다린 뒤 잰다
    import time

    deadline = time.monotonic() + 10.0
    while task_threads._leased_elsewhere(attempt) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert task_threads.stale_start(tasks.read_task(task["id"])) is True
    assert tasks.reconcile_engine_starts() == [task["id"]]
    assert tasks.read_task(task["id"])["start_error"]["uncertain"] is True and not lease.exists()


def test_this_processes_start_holds_its_lease_only_while_it_runs(world):
    marker = task_threads.begin_start()
    lease = task_threads._lease_path(marker["attempt"])
    try:
        assert lease.exists() and task_threads._leased_elsewhere(marker["attempt"]) is True
    finally:
        task_threads.end_start(marker)
    assert not lease.exists() and task_threads._leased_elsewhere(marker["attempt"]) is False


def test_startup_sweeps_lease_files_no_marker_names_and_no_process_holds(world):
    """어느 표지도 가리키지 않는 임대 파일(표지를 걷은 뒤 `end_start` 전에 죽은 프로세스의 것)은 기동의 고치기가 지운다 - 젊은 파일(연 뒤 잠그기 전의 틈일 수 있다),
    잠금을 쥔 파일, 이 프로세스의 살아 있는 임대는 그대로 둔다."""
    import os
    import time

    from backend import filelock

    folder = task_threads._lease_path("0" * 32).parent
    folder.mkdir(parents=True, exist_ok=True)
    old = time.time() - 3600

    def lease_file(attempt: str, *, aged: bool = True):
        path = task_threads._lease_path(attempt)
        path.touch()
        if aged:
            os.utime(path, (old, old))
        return path

    orphan, young, held = lease_file("a" * 32), lease_file("c" * 32, aged=False), lease_file("d" * 32)
    mine = task_threads.begin_start()
    own = task_threads._lease_path(mine["attempt"])
    os.utime(own, (old, old))
    try:
        with filelock.exclusive(held, timeout=1.0):                                           # 다른 프로세스가 쥔 임대와 같다(잠금이 잡히지 않는다)
            assert tasks.reconcile_engine_starts() == []
            assert not orphan.exists()
            assert young.exists() and held.exists() and own.exists()
        assert task_threads.live_start({task_threads.STARTING: mine}) is True
    finally:
        task_threads.end_start(mine)


def test_a_task_whose_start_is_not_in_flight_refuses_even_its_own_step(world):
    """결과를 모르는 시작(시간 초과 · 엔진 실패)이 끝나 Task 가 다시 승인을 기다리면 그 뒤에 오는 첫 차례는 그 Task 의 걸음이라도 거절이다 - 진짜 엔진은 만들기의
    답을 낸 뒤(준비 뒤)에 차례를 시작하므로, 사람이 시작되지 않았다고 본 일이 돌지 않게. 시작을 한 번도 부르지 않은 Task 도 같다."""
    root, _ = world
    task_connection(root)
    task = delegated_task(root, status="requested")
    from _engine_fake import write_record

    record = write_record(caller_kind="task", caller_key=task["id"])
    assert engine_threads.grant(record, record["dispatches"][0]) == {"code": "nabla_caller_closed",
                                                                     "message": "This task is waiting for approval in Nabla."}
    tasks._patch(task["id"], lambda cur: cur.update(start_error={"at": tasks._now(), "status": 504, "detail": "lost", "uncertain": True}))
    assert engine_threads.grant(record, record["dispatches"][0])["code"] == "nabla_caller_closed"


def test_a_task_stopped_in_nabla_closes_its_thread_before_its_state_is_refreshed(world):
    """Nabla 의 Stop 은 그 줄에 `stop_requested_at` 만 적는다(Task 의 상태는 읽을 때 고친다) - 그 줄이 마지막이면 허락은 멈춘 Task 로 닫힌다."""
    root, _ = world
    task_connection(root)
    task = delegated_task(root)
    from _engine_fake import write_record

    record = write_record(caller_kind="task", caller_key=task["id"])
    entry = {"engine": {"thread_id": record["thread_id"], "message_id": record["dispatches"][0]["message_id"], "run_id": None},
             "kind": "initial", "started_at": tasks._now()}
    tasks._patch(task["id"], lambda cur: cur.update(runs=[entry]))
    assert engine_threads.grant(record) is None
    tasks._patch(task["id"], lambda cur: cur["runs"][-1].update(stop_requested_at=tasks._now()))
    assert engine_threads.grant(record) == {"code": "nabla_caller_closed", "message": "This task was stopped in Nabla."}


def test_a_task_that_is_gone_or_revoked_closes_its_thread(world):
    root, _ = world
    task_connection(root)
    task = delegated_task(root)
    from _engine_fake import write_record

    record = write_record(caller_kind="task", caller_key=task["id"])
    tasks.revoke_connection(TASK_CONN)
    assert engine_threads.grant(record) == {"code": "nabla_caller_closed", "message": "The connection for this task was revoked."}
    gone = write_record(caller_kind="task", caller_key="task_" + "0" * 32)
    assert engine_threads.grant(gone) == {"code": "nabla_caller_closed", "message": "This task is gone from Nabla."}


@pytest.mark.skipif(os.name != "nt", reason="the sharing violation and its retry are Windows behaviour (atomic_io._retrying)")
def test_a_record_being_replaced_at_that_moment_is_read_again_not_called_broken(world, monkeypatch):
    """엔진의 첫 차례의 문은 흔히 Nabla 가 그 기록에 run id 를 채우는 순간에 온다 - 그 순간의 공유 위반 한 번이 기록을 깨진 것(닫힌 쪽)으로 읽지 않게."""
    from pathlib import Path

    from _engine_fake import write_record

    record = write_record(caller_kind="tui", sender="person")
    target = engine_threads.record_path(record["thread_id"])
    real = Path.read_bytes
    failed = []

    def busy_once(self):
        if self == target and not failed:
            failed.append(True)
            raise PermissionError(13, "The process cannot access the file because it is being used by another process", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", busy_once)
    found, doc = engine_threads.admission_record(record["thread_id"])
    assert failed and found == "ok" and doc["thread_id"] == record["thread_id"]


def test_a_task_file_being_rewritten_at_that_moment_is_read_again_before_the_grant_says_gone(world, monkeypatch):
    """Task 의 시작 길은 Task 를 `running` 으로 적는 순간과 엔진의 첫 차례의 문이 겹친다 - 파일이 있는데 한 번 못 읽었으면 다시 읽는다. 정말 없는 Task 는 바로 닫는다."""
    root, _ = world
    task_connection(root)
    task = delegated_task(root)
    from _engine_fake import write_record

    record = write_record(caller_kind="task", caller_key=task["id"])
    real = tasks.read_task
    misses = []

    def flaky(task_id):
        if len(misses) < 2:
            misses.append(task_id)
            return None
        return real(task_id)

    monkeypatch.setattr(tasks, "read_task", flaky)
    assert engine_threads.grant(record) is None and len(misses) == 2
    gone = write_record(caller_kind="task", caller_key="task_" + "1" * 32)
    monkeypatch.setattr(tasks, "read_task", real)
    assert engine_threads.grant(gone)["message"] == "This task is gone from Nabla."


def test_a_terminal_thread_always_passes(world):
    from _engine_fake import write_record

    assert engine_threads.grant(write_record(caller_kind="tui", sender="person")) is None


# ── Routine 의 스레드(D823) ────────────────────────────────────────────────────
def _start_routine(round_id="r1", *, routine_id="tidy-up", text="Fix the flaky test"):
    target, refusal = engine_threads.target_for("claude")
    assert refusal is None, refusal
    return engine_threads.start(caller_kind="routine", caller_key=routine_id, sender="person", target=target,
                                workspace={"path": None, "alias": None, "strategy": "root", "scratch": True},
                                runtime_mode="auto-accept-edits", interaction_mode="default", title="Tidy up", text=text, request_key=round_id)


def test_a_routines_words_say_which_routine_sent_them(world):
    """엔진은 이 표지로 그 말을 예약 메시지로 적고 화면에 Routine 으로 접는다 - 빠지면 사람이 방금 친 말로 서서 멈춰 둔 대기열을 푼다."""
    _, fake = world
    first = _start_routine()
    engine_threads.send(first["threadId"], text="Once more", sender="person", request_key="r2", fresh=True)
    engine_threads.send(first["threadId"], text="And again", sender="person", request_key="r3")
    assert [(row["id"], row["freshSession"], row["text"]) for row in fake.routine_words] == [
        ("tidy-up", False, "Fix the flaky test"), ("tidy-up", True, "Once more"), ("tidy-up", False, "And again")]
    assert engine_threads.read_record(first["threadId"])["caller"] == {"kind": "routine", "key": "tidy-up", "label": "Routine"}
    chat = _start_tui(fake)
    engine_threads.send(chat["threadId"], text="Mine", sender="person")
    assert len(fake.routine_words) == 3                                                       # 사람의 터미널 대화에는 붙지 않는다
    with pytest.raises(EngineError) as mine:
        engine_threads.send(chat["threadId"], text="Mine", sender="person", fresh=True)
    assert mine.value.status == 400 and len(fake.words(chat["threadId"])) == 2


def test_a_routines_thread_takes_words_from_that_routine_alone(world):
    first = _start_routine()
    with pytest.raises(EngineError) as other:
        engine_threads.send(first["threadId"], text="Mine", sender="person", caller_key="another")
    assert other.value.status == 400
    with pytest.raises(EngineError) as nabla:
        target, _ = engine_threads.target_for("claude")
        engine_threads.start(caller_kind="routine", caller_key="tidy-up", sender="nabla", target=target,
                             workspace={"path": None, "alias": None, "strategy": "root", "scratch": True}, runtime_mode="auto",
                             interaction_mode="default", title="Tidy up", text="Go", request_key="r9")
    assert nabla.value.status == 400


def test_a_round_whose_answer_was_lost_is_found_by_its_key_and_sent_only_once(world):
    _, fake = world
    fake.down = True
    with pytest.raises(EngineError) as down:
        _start_routine()
    assert down.value.code == "engine_unreachable"
    record, step = engine_threads.routine_step("tidy-up", "r1")
    assert step["run_id"] is None and record["closed_at"] is None
    assert engine_threads.routine_step("tidy-up", "r2") is None and engine_threads.routine_step("another", "r1") is None
    fake.down = False
    assert _start_routine()["threadId"] == _start_routine()["threadId"] == record["thread_id"]
    assert _start_routine("r2")["threadId"] != record["thread_id"] and len(fake.threads) == 2
    engine_threads.send(record["thread_id"], text="Again", sender="person", request_key="r3")
    assert engine_threads.routine_step("tidy-up", "r3")[1]["kind"] == "message"


def test_a_routine_that_keeps_no_thread_leaves_no_record_and_the_person_goes_on(tmp_path, monkeypatch):
    """회차마다 새 대화인 Routine 은 끝난 대화의 기록을 지운다 - 그 뒤는 비용 문이 사람이 연 대화로 판다."""
    _, fake = engine_world(tmp_path, monkeypatch, admit=nabla_door())
    heard = []
    engine_threads.subscribe(heard.append)
    try:
        first = _start_routine()
        assert fake.threads[first["threadId"]]["runs"][0]["status"] == "running"
        fake.finish(first["threadId"])
        heard.clear()
        engine_threads.forget(first["threadId"])
        engine_threads.forget(first["threadId"])                                              # 없는 기록은 그대로다
    finally:
        engine_threads.unsubscribe(heard.append)
    assert heard == [first["threadId"]] and engine_threads.read_record(first["threadId"]) is None
    assert not engine_threads.record_path(first["threadId"]).exists()
    assert fake.inject(first["threadId"], "Mine now", created_by="user", source="web")["status"] == "running"


# ── 실행 자리(설계 §5.3) ───────────────────────────────────────────────────────
def test_placement_is_the_engine_only_when_it_is_set_up_reachable_and_can_run_the_target(world):
    root, fake = world
    up = lambda server: (True, "test")                                                        # noqa: E731 - 생존 확인 자리
    assert engine_threads.placement("claude", probe=up)["runner"] == "engine"
    down = engine_threads.placement("claude", probe=lambda server: (False, None))
    assert down == {"runner": "nabla", "reason": engine_threads.ENGINE_DOWN, "target": None}
    off = engine_threads.placement("agy", probe=up)                                          # Antigravity 를 Chat 에 켜지 않았다(엔진에 그 instance 가 없다)
    assert off["runner"] == "nabla" and off["reason"] == engine_threads.NO_INSTANCE_ON
    roster.save_agent(base_doc("kimi", "kimi-code", engine={"model_id": "kimi-code", "command": "kimi"}))
    none = engine_threads.placement("kimi", probe=up)                                        # 엔진에 그 CLI 의 드라이버가 없다(D672)
    assert none["runner"] == "nabla" and none["reason"] == chat_engines.TEAMS_ONLY_WHY
    account("claude-team", root)
    unmatched = engine_threads.placement("claude-team", probe=up)                            # 엔진에 그 계정 폴더의 instance 가 없다
    assert unmatched["runner"] == "nabla" and unmatched["reason"] == "No chat instance runs this driver with this account folder."
    chat_engine.embed_secret_file().unlink()
    unset = engine_threads.placement("claude", probe=up)
    assert unset["runner"] == "nabla" and "embed secret" in unset["reason"]


def test_workspace_checks_refuse_relative_unc_and_missing_folders_without_echoing_them(world, tmp_path):
    for bad in ({"path": "relative/dir"}, {"path": "\\\\server\\share"}, {"path": 7}, {"scratch": True, "path": "C:/x"},
                {"path": str(tmp_path), "strategy": "elsewhere"}):
        with pytest.raises(EngineError) as refused:
            engine_threads.check_workspace(bad)
        assert refused.value.status == 400 and "server" not in refused.value.message
    with pytest.raises(EngineError) as missing:
        engine_threads.check_workspace({"path": str(tmp_path / "nope")})
    assert (missing.value.status, missing.value.code) == (422, "workspace_unusable") and "nope" not in missing.value.message
    assert engine_threads.check_workspace({"path": str(tmp_path)})["path"] == tmp_path.resolve().as_posix()


def test_the_engines_refusals_reach_callers_without_the_folders_nabla_sent(world, tmp_path):
    """엔진의 거절 문장은 받은 경로를 되비춘다(계약 6a - `no_matching_instance` 는 계정 폴더, worktree 를 지을 수 없는 폴더는 그 폴더). 그 문장은 TUI ·
    Task 의 시작 거절(연결이 읽는다) · 실행 자리의 까닭으로 가므로 Nabla 는 경로 없이 싣는다(D649 5)."""
    root, fake = world
    folder = account("claude-team", root)
    with pytest.raises(EngineError) as unmatched:
        _start_tui(fake, target_id="claude-team")
    assert (unmatched.value.status, unmatched.value.code) == (409, "no_matching_instance")
    assert unmatched.value.message == engine_threads.NO_MATCHING_INSTANCE and folder.name not in str(unmatched.value.body())
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    workspace = engine_threads.check_workspace({"path": str(plain), "strategy": "worktree"})
    with pytest.raises(EngineError) as unusable:
        _start_tui(fake, workspace=workspace)
    assert (unusable.value.status, unusable.value.code) == (422, "workspace_unusable")
    assert "not-a-repo" not in str(unusable.value.body()) and "the workspace folder" in unusable.value.message


def test_reads_and_texts_are_bounded_the_way_the_engine_counts_them(world):
    """엔진의 범위(계약 6a): 읽기는 항목 1 ~ 100 · 글자 1 ~ 20,000 이고, 글은 UTF-16 단위로 120,000 까지다(BMP 밖의 글자는 둘로 센다). 그 밖은 엔진에
    보내기 전에 같은 400 이다."""
    _, fake = world
    answer = _start_tui(fake)
    for key, value in (("limit", 101), ("max_chars", 20_001), ("limit", 0), ("after_position", -2)):
        sent = len(fake.calls)
        with pytest.raises(EngineError) as refused:
            engine_threads.read(answer["threadId"], **{key: value})
        assert refused.value.code == "invalid_request" and len(fake.calls) == sent
    assert engine_threads.read(answer["threadId"], limit=100, max_chars=20_000)["thread"]["threadId"] == answer["threadId"]
    wide = "\U0001F600" * (engine_threads.TEXT_MAX // 2 + 1)                                     # 코드 포인트로는 상한 안, UTF-16 으로는 밖
    assert engine_threads.text_units(wide) == engine_threads.TEXT_MAX + 2
    sent = len(fake.calls)
    with pytest.raises(EngineError) as long_text:
        engine_threads.send(answer["threadId"], text=wide, sender="person")
    assert long_text.value.code == "invalid_request" and len(fake.calls) == sent
    with pytest.raises(EngineError) as long_note:
        engine_threads.answer(answer["threadId"], fake.ask(answer["threadId"]), decision="decline",
                              feedback="\U0001F600" * (engine_threads.FEEDBACK_MAX // 2 + 1))
    assert long_note.value.code == "invalid_request"


@pytest.mark.parametrize("status,pending,expected", [
    ("preparing", 0, {"status": "running", "needsYou": False}), ("queued", 0, {"status": "running", "needsYou": False}),
    ("starting", 0, {"status": "running", "needsYou": False}), ("running", 0, {"status": "running", "needsYou": False}),
    ("running", 2, {"status": "running", "needsYou": True}), ("waiting", 0, {"status": "running", "needsYou": False}),
    ("waiting", 1, {"status": "running", "needsYou": True}),
    ("completed", 0, {"status": "completed", "needsYou": False}), ("failed", 0, {"status": "failed", "needsYou": False}),
    ("rolled_back", 0, {"status": "failed", "needsYou": False}), ("interrupted", 0, {"status": "stopped", "needsYou": False}),
    ("cancelled", 0, {"status": "stopped", "needsYou": False}), ("idle", 0, None), ("weird", 0, None),
])
def test_engine_words_map_to_task_states(status, pending, expected):
    """설계 §4.7 의 표 - 엔진 run 의 낱말이 Task 상태로 옮겨진다. 답을 마치고 남긴 일을 기다리는 `waiting` 은 주인을 부르지 않는다. 모르는 낱말은 None(지금
    상태를 그대로 둔다)."""
    assert engine_threads.task_word(status, pending) == expected


@pytest.mark.parametrize("permission,modes", [("plan", ("approval-required", "plan")), ("research", ("approval-required", "default")),
                                              ("edits", ("auto-accept-edits", "default")), ("full", ("full-access", "default"))])
def test_nabla_permissions_map_to_engine_modes(permission, modes):
    assert engine_threads.modes_for(permission) == modes

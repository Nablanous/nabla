"""엔진 스레드 감시자(D651 3단계 - 설계 §4.8 · §4.10 · §4.11) — 묶음 상태 읽기 · 주기 · 기다리는 요청 표 · 사라진 스레드 · 잇기 · 멈춤.

엔진 서버 자리에는 메모리 가짜(`tests/_engine_fake.py`)가 있고, 시계는 시험이 손으로 민다(`clock`). 소켓 · 모델은 없다.
"""
from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from backend import engine_threads, engine_watch
from backend.engine_watch import EngineWatch

from _engine_fake import QUESTION, engine_world, write_record


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(tmp_path, monkeypatch):
    return engine_world(tmp_path, monkeypatch)


def _tui(text="Go"):
    target, _ = engine_threads.target_for("claude")
    return engine_threads.start(caller_kind="tui", caller_key=None, sender="person", target=target,
                                workspace={"path": None, "alias": None, "strategy": "root", "scratch": True},
                                runtime_mode="approval-required", interaction_mode="default", title="chat", text=text)


def _status_calls(fake) -> list:
    return [body["threadIds"] for _, path, body in fake.calls if path == engine_threads.STATUS_PATH]


def test_one_round_batches_the_open_threads_and_fills_the_request_table(world):
    _, fake = world
    threads = [_tui()["threadId"] for _ in range(3)]
    asked = fake.ask(threads[1], kind="command", detail="npm test", title="Run tests")
    watch = EngineWatch(clock=Clock())
    report = watch.poll_once()
    assert report["polled"] == 3 and len(_status_calls(fake)) == 1 and set(_status_calls(fake)[0]) == set(threads)
    [row] = watch.pending()
    assert (row["threadId"], row["requestId"], row["kind"], row["title"], row["detail"], row["answer"]) == (
        threads[1], asked, "command", "Run tests", "npm test", "approve")
    assert row["caller"]["kind"] == "tui" and row["agent"]["rosterAgent"] == "claude"
    assert watch.status_of(threads[1])["pendingRequestCount"] == 1


def test_a_batch_holds_at_most_fifty_threads(world):
    _, fake = world
    for _ in range(60):
        _tui()
    EngineWatch(clock=Clock()).poll_once()
    assert [len(ids) for ids in _status_calls(fake)] == [50, 10]


def test_only_failed_batch_backs_off_and_later_batches_still_run(world, monkeypatch):
    _, fake = world
    clock = Clock()
    watch = EngineWatch(clock=clock)
    for _ in range(5):
        _tui()
    monkeypatch.setattr(engine_threads, "BATCH", 2)
    original = engine_threads.statuses
    batches = []

    def respond(ids):
        batches.append(ids)
        if len(batches) == 2:
            assert all(watch.status_of(tid) for tid in batches[0])
            fake.down = True
        try:
            return original(ids)
        finally:
            fake.down = False

    monkeypatch.setattr(engine_threads, "statuses", respond)
    report = watch.poll_once()
    assert report["polled"] == 3
    assert set(report["changed"]) == set(batches[0] + batches[2])
    assert all(watch._due[tid] == clock.now + 10 for tid in batches[1])
    assert set(watch._due_now(clock.now + 2)) == set(report["changed"])


def test_twenty_waiting_threads_take_one_request_and_cache_only_sanitized_details(world):
    _, fake = world
    for _ in range(20):
        fake.ask(_tui()["threadId"], detail="x" * 2500)
    fake.calls.clear()
    watch = EngineWatch(clock=Clock())
    watch.poll_once()
    assert len(fake.calls) == len(_status_calls(fake)) == 1
    assert len(watch.pending()) == 20
    for row in watch.pending():
        assert len(row["detail"]) == 2000
        assert "pendingRequests" not in watch.status_of(row["threadId"])


def test_old_status_response_still_reads_pending_request_from_detail(world, monkeypatch):
    _, fake = world
    tid = _tui()["threadId"]
    request = fake.ask(tid)
    original = fake._thread_row
    monkeypatch.setattr(fake, "_thread_row", lambda thread: {
        k: v for k, v in original(thread).items() if k not in ("pendingRequests", "undeliveredAnswers")})
    watch = EngineWatch(clock=Clock())
    watch.poll_once()
    assert watch.pending()[0]["requestId"] == request


def test_running_threads_are_read_every_beat_waiting_ones_every_fifteen_seconds_and_quiet_ones_every_minute(world):
    _, fake = world
    running, wrapping_up, waiting, quiet = (_tui()["threadId"] for _ in range(4))
    fake.finish(wrapping_up, status="waiting")
    fake.ask(waiting)
    fake.finish(quiet)
    clock = Clock()
    watch = EngineWatch(clock=clock, fresh=0)
    watch.poll_once()
    assert watch._due[running] == clock.now + 2 and watch._due[waiting] == clock.now + 15 and watch._due[quiet] == clock.now + 60
    clock.now += 2
    assert set(watch._due_now(clock.now)) == {running, wrapping_up}
    clock.now += 13
    assert set(watch._due_now(clock.now)) == {running, wrapping_up, waiting}


def test_a_new_step_is_read_on_the_next_beat_through_the_nudge(world):
    _, fake = world
    clock = Clock()
    watch = EngineWatch(clock=clock)
    watch.poll_once()                                                             # 기록이 없다 - 엔진에 묻지 않는다
    assert _status_calls(fake) == []
    engine_threads.subscribe(watch.nudge)
    try:
        thread_id = _tui()["threadId"]
    finally:
        engine_threads.unsubscribe(watch.nudge)
    watch.poll_once()
    assert _status_calls(fake) == [[thread_id]] and watch.status_of(thread_id)["status"] == "running"


def test_a_nudge_rereads_the_record_so_a_follow_up_task_owns_the_inbox_row(world):
    """후속 Task 가 같은 스레드에 걸음을 내면 기록의 호출자가 바뀐다 - 알림이 감시자의 사본을 바로 다시 읽어 Inbox 의 줄이 지금의 Task 를 말한다. 닫힌 기록은 걷는다."""
    from _engine_fake import delegated_task, task_connection

    root, fake = world
    task_connection(root)
    first = delegated_task(root)
    target, _ = engine_threads.target_for("claude")
    thread_id = engine_threads.start(caller_kind="task", caller_key=first["id"], sender="nabla", target=target,
                                     workspace={"path": None, "alias": None, "strategy": "root", "scratch": True},
                                     runtime_mode="auto-accept-edits", interaction_mode="default", title="first", text="Go")["threadId"]
    clock = Clock()
    watch = EngineWatch(clock=clock)
    watch.poll_once()
    follow = delegated_task(root, request_id="r-follow")
    engine_threads.subscribe(watch.nudge)
    try:
        engine_threads.send(thread_id, text="Next", sender="nabla", caller_key=follow["id"], kind="follow_up",
                            request_key=f"follow_up:{follow['id']}")
        fake.ask(thread_id)
        watch.poll_once()
        assert [row["caller"]["key"] for row in watch.pending()] == [follow["id"]]
        engine_threads.close(thread_id)
        watch.nudge(thread_id)
        watch.poll_once()
        assert watch.pending() == [] and watch.status_of(thread_id) is None
    finally:
        engine_threads.unsubscribe(watch.nudge)


def test_an_answered_request_leaves_the_table_and_listeners_hear_each_change_once(world):
    _, fake = world
    thread_id = _tui()["threadId"]
    asked = fake.ask(thread_id)
    clock = Clock()
    watch = EngineWatch(clock=clock)
    heard = []
    watch.subscribe(heard.append)
    watch.poll_once()
    assert [row["requestId"] for row in watch.pending()] == [asked] and len(heard) == 1
    clock.now += 60
    watch.poll_once()
    assert len(heard) == 1                                                        # 바뀐 것이 없으면 알리지 않는다
    fake.threads[thread_id]["requests"][asked]["status"] = "resolved"
    fake.finish(thread_id, "All tests pass.")
    clock.now += 60
    watch.poll_once()
    assert watch.pending() == [] and heard[-1]["status"] == "completed" and heard[-1]["pendingRequestCount"] == 0
    assert heard[-1]["caller"]["kind"] == "tui" and heard[-1]["missing"] is False


def test_a_new_question_replaces_the_one_chat_answered_although_the_count_stays_the_same(world):
    _, fake = world
    thread_id = _tui()["threadId"]
    answered_in_chat = fake.ask(thread_id)
    clock = Clock()
    watch = EngineWatch(clock=clock)
    watch.poll_once()
    fake.threads[thread_id]["requests"][answered_in_chat]["status"] = "resolved"
    asked = fake.ask(thread_id)
    clock.now += 15
    watch.poll_once()
    assert [row["requestId"] for row in watch.pending()] == [asked]


def test_an_answer_that_never_reached_the_agent_is_listed_while_its_run_goes_on(world):
    _, fake = world
    thread_id = _tui()["threadId"]
    asked = fake.ask(thread_id, kind="user_input", answer="questions", questions=[QUESTION])
    clock = Clock()
    watch = EngineWatch(clock=clock)
    watch.poll_once()
    assert watch.pending()[0]["status"] == "pending"
    fake.threads[thread_id]["requests"][asked]["status"] = "resolved"
    watch.forget_request(thread_id, asked)
    watch.poll_once()
    assert watch.pending() == []
    fake.lose_answer(thread_id, asked)
    clock.now += 2
    watch.poll_once()
    assert [(row["requestId"], row["status"], row["questions"]) for row in watch.pending()] == [(asked, "undelivered", [])]
    fake.finish(thread_id)
    clock.now += 15
    watch.poll_once()
    assert watch.pending() == []


def test_forget_request_clears_a_row_before_the_next_read(world):
    _, fake = world
    thread_id = _tui()["threadId"]
    asked = fake.ask(thread_id)
    watch = EngineWatch(clock=Clock())
    watch.poll_once()
    watch.forget_request(thread_id, asked)
    assert watch.pending() == []


def test_a_missing_thread_waits_out_the_create_grace_then_closes_its_record(world):
    _, fake = world
    young = write_record(caller_kind="tui", sender="person")
    acked = write_record(caller_kind="tui", sender="person", run_ids=True)
    watch = EngineWatch(clock=Clock())
    heard = []
    watch.subscribe(heard.append)
    report = watch.poll_once()
    assert report["missing"] == [acked["thread_id"]]                            # 엔진이 이미 답한 스레드인데 엔진이 모른다
    assert engine_threads.read_record(acked["thread_id"])["closed_reason"] == "missing"
    assert engine_threads.read_record(young["thread_id"])["closed_at"] is None    # 만들기가 아직 답을 기다리는 중일 수 있다
    assert heard == [{"threadId": acked["thread_id"], "caller": acked["caller"], "missing": True, "status": None, "latestRunId": None,
                      "activeRunId": None, "pendingRequestCount": 0, "runs": []}]
    old = EngineWatch(clock=Clock(), grace=0)
    assert old.poll_once()["missing"] == [young["thread_id"]]


def test_run_ids_the_answer_never_brought_back_are_filled_by_message_id(world):
    _, fake = world
    thread_id = _tui()["threadId"]
    _, step = engine_threads._new_step(thread_id, caller_key=None, kind="message", sender="person", request_key=None, message=True,
                                       text="lost")
    fake.threads[thread_id]["runs"].append({"runId": f"run:thread:{thread_id}:ordinal:2", "ordinal": 2, "status": "queued",
                                            "userMessageId": step["message_id"], "startedAt": None, "completedAt": None, "finalText": None,
                                            "finalTextTruncated": False, "signal": None})
    fake.calls.clear()
    EngineWatch(clock=Clock()).poll_once()
    assert len(fake.calls) == len(_status_calls(fake)) == 1
    assert engine_threads.read_record(thread_id)["dispatches"][-1]["run_id"] == f"run:thread:{thread_id}:ordinal:2"


def _age(thread_id: str, *, hours: float) -> None:
    """기록의 걸음 시각 · 만든 시각 · 파일 시각을 모두 `hours` 시간 전으로 - 그동안 아무 걸음도 없던 기록의 모습."""
    stamp = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds").replace("+00:00", "Z")

    def apply(doc):
        for row in doc["dispatches"]:
            row["at"] = stamp
        doc["created_at"] = stamp

    engine_threads._update(thread_id, apply)
    then = time.time() - hours * 3600
    os.utime(engine_threads.record_path(thread_id), (then, then))


def test_a_restart_reads_every_open_record_once_and_skips_closed_ones(world):
    """기동 때는 열린 기록을 나이와 무관하게 한 번씩 읽는다(설계 §4.10 - 기다리는 요청이 하루 넘게 설 수 있다). 닫힌 기록은 읽지 않고, 엔진이 모르는 옛 스레드는
    사라진 것으로 닫는다."""
    _, fake = world
    live = _tui()["threadId"]
    closed = _tui()["threadId"]
    engine_threads.close(closed)
    old = write_record(caller_kind="tui", sender="person", at="2026-01-01T00:00:00Z", run_ids=True)
    report = EngineWatch(clock=Clock()).poll_once()
    [asked] = _status_calls(fake)
    assert set(asked) == {live, old["thread_id"]} and closed not in asked
    assert report["missing"] == [old["thread_id"]] and engine_threads.read_record(old["thread_id"])["closed_reason"] == "missing"


def test_a_request_waiting_for_days_survives_a_restart(world):
    """사람의 답을 이틀 기다리는 스레드(마지막 걸음 · 만든 시각 · 파일 시각이 모두 이틀 전)도 재시작한 감시자의 Inbox 표에 선다 - 자동 거절이 없어 긴 기다림은 흔하다(§8.2)."""
    _, fake = world
    waiting = _tui()["threadId"]
    asked = fake.ask(waiting)
    _age(waiting, hours=48)
    clock = Clock()
    restarted = EngineWatch(clock=clock)
    restarted.poll_once()
    assert [row["requestId"] for row in restarted.pending()] == [asked]
    for _ in range(3):                                                            # 기록을 다시 훑어도(60초마다) 기다리는 동안은 남는다
        clock.now += 61
        restarted.poll_once()
    assert [row["requestId"] for row in restarted.pending()] == [asked] and waiting in restarted._known


def test_a_new_request_after_a_long_run_is_kept_although_the_last_step_is_old(world):
    """수평선은 마지막 걸음부터 잰다 - 걸음은 25시간 전(긴 run)이고 요청은 방금이어도 감시자가 그 요청을 놓치지 않는다."""
    _, fake = world
    waiting = _tui()["threadId"]
    _age(waiting, hours=25)
    asked = fake.ask(waiting)
    clock = Clock()
    restarted = EngineWatch(clock=clock)
    restarted.poll_once()
    clock.now += 61
    restarted.poll_once()
    assert [row["requestId"] for row in restarted.pending()] == [asked]


def test_a_quiet_thread_past_the_horizon_is_dropped_after_one_read(world):
    """끝난(조용한) 스레드는 마지막 걸음이 24시간보다 오래면 한 번 읽은 뒤 더 읽지 않는다 - 같은 프로세스 안에서도(한 번 읽었다고 계속 남지 않는다)."""
    _, fake = world
    quiet = _tui()["threadId"]
    fake.finish(quiet)
    clock = Clock()
    watch = EngineWatch(clock=clock, fresh=0)
    watch.poll_once()
    assert quiet in watch._known
    _age(quiet, hours=48)
    clock.now += 61
    watch.poll_once()
    assert quiet not in watch._known and watch.status_of(quiet) is None
    restarted = EngineWatch(clock=Clock(), fresh=0)
    restarted.poll_once()                                                         # 기동 때 한 번은 읽는다
    before = len(_status_calls(fake))
    restarted._clock.now += 61
    restarted.poll_once()
    assert quiet not in restarted._known and len(_status_calls(fake)) == before


def test_an_engine_that_is_down_is_asked_again_later_without_an_error(world):
    _, fake = world
    thread_id = _tui()["threadId"]
    fake.down = True
    clock = Clock()
    watch = EngineWatch(clock=clock)
    assert watch.poll_once()["polled"] == 0
    assert watch._due[thread_id] == clock.now + 10
    fake.down = False
    clock.now += 10
    assert watch.poll_once()["polled"] == 1


def test_the_watcher_starts_and_stops_cleanly(world):
    _, fake = world
    thread_id = _tui()["threadId"]

    async def run():
        watch = EngineWatch(interval=0.01)
        await watch.start()
        assert watch.nudge in engine_threads._LISTENERS and watch.running
        for _ in range(200):
            if watch.status_of(thread_id):
                break
            await asyncio.sleep(0.01)
        await watch.close()
        assert not watch.running and watch.nudge not in engine_threads._LISTENERS
        calls = len(fake.calls)
        await asyncio.sleep(0.05)
        assert len(fake.calls) == calls                                             # 멈춘 뒤에는 묻지 않는다
        return watch.status_of(thread_id)

    assert asyncio.run(run())["status"] == "running"


def test_request_details_are_cut_and_their_secret_shapes_hidden(world):
    _, fake = world
    thread_id = _tui()["threadId"]
    token = "ghp_" + "A1b2" * 8
    fake.ask(thread_id, detail="git push https://x:" + token + "@github.com/o/r " + "y" * 3000)
    watch = EngineWatch(clock=Clock())
    watch.poll_once()
    [row] = watch.pending()
    # 엔진이 2,000자에서 자른 뒤 Nabla 가 비밀 꼴을 가린다(계약 6a) - 가린 글은 그보다 짧을 수 있다
    assert token not in row["detail"] and "<redacted>" in row["detail"] and len(row["detail"]) <= 2000


def test_a_request_says_which_agent_asks_and_what_it_wants_to_use_when_the_work_was_handed_on(world):
    _, fake = world
    thread_id = _tui()["threadId"]
    asked = {fake.ask(thread_id): ("Claude", None),
             fake.ask(thread_id, kind="permission", app_name="web search", member={"instanceId": "nabla-code_reviewer", "name": "Code reviewer"}):
                 ("Code reviewer", "web search"),
             fake.ask(thread_id, member={"instanceId": "codex", "name": None}): ("Codex", None)}
    watch = EngineWatch(clock=Clock())
    watch.poll_once()
    assert {row["requestId"]: (row["agent"]["name"], row["appName"]) for row in watch.pending()} == asked
    assert watch.status_of(thread_id)["pendingRequestCount"] == 3


def test_a_question_brings_its_choices_to_the_table_unchanged(world):
    _, fake = world
    fake.ask(_tui()["threadId"], kind="user_input", detail=QUESTION["question"], answer="questions", questions=[QUESTION])
    watch = EngineWatch(clock=Clock())
    watch.poll_once()
    assert watch.pending()[0]["questions"] == [QUESTION]


@pytest.mark.parametrize("questions", [
    None,
    [QUESTION, {**QUESTION, "options": []}],
    [{**QUESTION, "options": [{**QUESTION["options"][0], "value": "ghp_" + "A1b2" * 8}]}],
    [{**QUESTION, "question": "x" * 10_001}],
    [{"id": "q1", "options": ["SQLite"]}],
], ids=["an engine without choices", "one question takes only text", "a secret in a choice", "too long", "another shape"])
def test_a_question_that_cannot_be_picked_as_it_is_waits_for_chat(world, questions):
    _, fake = world
    thread_id = _tui()["threadId"]
    asked = fake.ask(thread_id, kind="user_input", answer="questions")
    fake.threads[thread_id]["requests"][asked]["questions"] = questions
    watch = EngineWatch(clock=Clock())
    watch.poll_once()
    [row] = watch.pending()
    assert (row["answer"], row["questions"]) == ("questions", [])


def test_loop_idles_when_empty_wakes_on_nudge_and_never_polls_faster_than_interval(world, monkeypatch):
    real_sleep = asyncio.sleep
    async def run():
        clock = Clock(); watch = EngineWatch(clock=clock, interval=2.0, idle=60.0)
        orig, polls, end = watch.poll_once, [], clock.now + 60.0
        async def idle_sleep(s): clock.now += float(s); await real_sleep(0)
        async def idle_wait(aw, timeout=None):
            if asyncio.iscoroutine(aw): aw.close()
            step = float(timeout or 0.0)
            if clock.now + step >= end: watch._stopping = True; clock.now = end
            else: clock.now += step
            raise asyncio.TimeoutError()
        with monkeypatch.context() as mp:
            mp.setattr(engine_watch.asyncio, "sleep", idle_sleep)
            mp.setattr(engine_watch.asyncio, "wait_for", idle_wait)
            mp.setattr(watch, "poll_once", lambda: polls.append(clock.now) or orig())
            watch._wake = (asyncio.get_running_loop(), asyncio.Event()); await watch._loop()
        assert len(polls) == 1
        fclock, hits = Clock(), []
        flood = EngineWatch(clock=fclock, interval=2.0, idle=60.0)
        async def flood_sleep(s):
            fclock.now += float(s)
            for k in range(5): flood.nudge(f"t-{k}")
            await real_sleep(0)
        def flood_poll():
            hits.append(fclock.now)
            for k in range(5): flood.nudge(f"t-{k}")
            if len(hits) >= 6: flood._stopping = True
            return {"polled": 0, "changed": [], "missing": []}
        with monkeypatch.context() as mp:
            mp.setattr(engine_watch.asyncio, "sleep", flood_sleep)
            mp.setattr(flood, "poll_once", flood_poll)
            flood._wake = (asyncio.get_running_loop(), asyncio.Event()); await flood._loop()
        assert len(hits) == 6 and all(b - a >= 2.0 for a, b in zip(hits, hits[1:])), hits
        async def wait_pred(pred):
            for _ in range(50):
                if pred(): return
                await real_sleep(0.01)
        live, woke = EngineWatch(interval=0.01, idle=60.0), []
        monkeypatch.setattr(live, "poll_once", lambda: woke.append(1) or {"polled": 0, "changed": [], "missing": []})
        await live.start()
        try:
            await wait_pred(lambda: woke); before = len(woke); live.nudge("t-new")
            await wait_pred(lambda: len(woke) > before); assert len(woke) > before
        finally: await live.close()
    asyncio.run(run())

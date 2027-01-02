"""이어받은 Claude 세션의 앞선 합계가 첫 차례의 딸린 몫으로 적힌 줄을, 원장을 더하는 곳이 모두 주 에이전트의 몫으로 읽는다."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from backend import engine_usage, project_sessions, tracking, tracking_kinds

THREAD = "thread-carried"
MAIN = (200_000, 5_000)
CARRIED = (90_000_000, 1_000_000)


def payload(*, main=MAIN, other=CARRIED, drop=(), **over):
    row = {"transport": engine_usage.TRANSPORT, "span_id": engine_usage.span_of("turn-1"), "status": "completed",
           "tokens_in": main[0] + other[0], "tokens_out": main[1] + other[1], "tokens_total": sum(main) + sum(other),
           "tokens_cached": 150_000, "estimated": False, "token_source": "engine_report", "usage_status": "complete",
           "floor": False, "has_subagents": False, "other_in": other[0], "other_out": other[1], "seconds": 100.0,
           "model": "claude-sonnet-5-5", "instance": "claudeAgent", "driver": "claudeAgent", "subagent": False,
           "thread_id": THREAD, **over}
    return {key: value for key, value in row.items() if key not in drop}


CASES = {
    "carried": (payload(), MAIN, True),
    "subagents": (payload(has_subagents=True), None, False),
    "codex": (payload(driver="codex", instance="codex"), None, False),
    "compaction": (payload(other=(900_000, 20_000), seconds=120.0), None, False),
    "zero seconds": (payload(seconds=0), None, False),
    "a few milliseconds": (payload(seconds=0.004), None, False),
    "no seconds": (payload(drop=("seconds",)), None, False),
    "no other share": (payload(main=(200_000, 50_000), other=(0, 0), drop=("other_in", "other_out")), None, False),
}


@pytest.fixture(params=CASES, ids=lambda name: name.replace(" ", "-"))
def ledger(request, tmp_path, monkeypatch):
    """감사 파일 하나에 그 줄 하나 - `(뿌리, 적힌 칸, 읽혀야 할 (입력, 출력), floor)`."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    engine_usage._reset_for_tests()
    row, main, floor = CASES[request.param]
    at = datetime.now(timezone.utc) - timedelta(minutes=1)
    stamp = at.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    line = {"ts": stamp, "kind": engine_usage.KIND, "summary": "Chat turn usage", "schema": 2, "event_id": "evt_carried",
            "agent_id": "writer", "task_id": f"chat:{THREAD}", "session_id": f"chat:{THREAD}", "turn": 1, "source": "chat",
            "payload": {**row, "completed_at": stamp}}
    path = tmp_path / "audit" / f"{at.date().isoformat()}.jsonl"
    path.parent.mkdir()
    path.write_bytes((json.dumps(line) + "\n").encode("utf-8"))
    before = path.read_bytes()
    yield tmp_path, row, main or (row["tokens_in"], row["tokens_out"]), floor
    assert path.read_bytes() == before, "the ledger is never rewritten"
    engine_usage._reset_for_tests()


def test_the_usage_page_and_the_team_review_read_the_turn(ledger):
    root, _, expected, floor = ledger
    [turn] = engine_usage.iter_turns(None, None, data_root=root)
    assert (turn["tokens_total"], turn["floor"]) == (sum(expected), floor)


def test_the_day_rollup_reads_the_turn(ledger):
    root, _, expected, floor = ledger
    today = datetime.now().date()
    found = engine_usage.window_rollups((today - timedelta(days=1)).isoformat(), today.isoformat(), platform_ids=frozenset(), data_root=root)
    [bucket] = [bucket for rollup in found.rollups for bucket in rollup.buckets.values()]
    for stats in (bucket.plain_totals, *bucket.plain_by_agent.values(), *bucket.plain_by_model.values(), *bucket.plain_by_project.values()):
        assert (stats.tokens, stats.floor_turns) == (sum(expected), int(floor))


def test_a_projects_thirty_and_seven_days_read_the_turn(ledger):
    _, _, expected, _ = ledger
    threads, spend, incomplete = project_sessions._usage_by_thread({THREAD})
    assert not incomplete
    assert (threads[THREAD]["tokens"], spend["tokens"]) == (sum(expected), sum(expected))


def test_task_session_and_agent_totals_read_the_turn(ledger):
    root, _, expected, _ = ledger
    found = tracking.projection(data_root=root)
    for name, ident in (("tasks", f"chat:{THREAD}"), ("sessions", f"chat:{THREAD}"), ("agents", "writer")):
        usage = found[name][ident]["usage"]
        assert (usage["tokens_in"], usage["tokens_out"], usage["tokens_total"]) == (*expected, sum(expected)), name
        assert (usage["measured_calls"], usage["unknown_calls"]) == (1, 0)


def test_a_single_trace_line_stays_as_written(ledger):
    root, row, _, _ = ledger
    [event] = tracking.read(data_root=root, kind="usage.sample")["events"]
    assert {key: event["payload"].get(key) for key in row} == row


def test_the_line_is_drawn_above_four_hundred_tokens_a_second():
    limit = tracking_kinds.ONE_WRITER_TOKENS_PER_SECOND
    assert limit == 400
    at = payload(main=(10, 5_000), other=(70, 100 * limit - 5_000))
    assert tracking_kinds.read_usage(at) is at
    above = payload(main=(10, 5_000), other=(70, 100 * limit - 4_999))
    kept = dict(above)
    read = tracking_kinds.read_usage(above)
    assert (read["tokens_in"], read["tokens_out"], read["tokens_total"], read["floor"]) == (10, 5_000, 5_010, True)
    assert above == kept, "the row handed in is not changed"


def test_a_turn_shorter_than_a_second_is_not_judged_by_speed():
    short = payload(seconds=0.999)
    assert tracking_kinds.read_usage(short) is short
    assert tracking_kinds.read_usage(payload(seconds=1))["tokens_total"] == sum(MAIN)


def test_a_carried_row_without_an_input_share_still_reads():
    read = tracking_kinds.read_usage(payload(other=(0, 1_000_000), drop=("other_in",)))
    assert (read["tokens_in"], read["tokens_out"], read["tokens_total"]) == (*MAIN, sum(MAIN))


@pytest.mark.parametrize("key", ["seconds", "tokens_out", "other_out"])
def test_a_number_past_a_float_is_not_judged(key):
    huge = payload(**{key: 10**400})
    assert tracking_kinds.read_usage(huge) is huge

from datetime import datetime, timezone

import pytest

from _optional import has
from backend import db, roster_api, storage, usage_limit
from backend.automations import store


FAILED_AT = "2026-12-30T01:08:00+09:00"
ERROR = "You've hit your weekly limit · resets Dec 31 at 2pm (Asia/Seoul)"
RESET = "2026-12-31T14:00:00+09:00"


@pytest.fixture(autouse=True)
def opened_in_january(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 1, 3, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(usage_limit, "datetime", Clock)


def test_run_and_step_use_the_run_timestamp(monkeypatch, tmp_path):
    doc = {
        "status": "failed",
        "timestamp": FAILED_AT,
        "node_executions": [{"status": "failed", "error": ERROR}],
    }
    monkeypatch.setattr(storage, "_find_run_file", lambda run_id: tmp_path / "run.json")
    monkeypatch.setattr(storage, "_read_run_doc", lambda path: doc)
    summary = storage._summarize_run(doc)
    # 인덱스의 줄은 워크스페이스에 묶인다 - 테넌시가 없는 공개판에는 그 줄이 없다(D663)
    rows = [db._run_row("r", tmp_path / "run.json", doc, tmp_path.stat())["doc"]] if has("backend.tenancy") else []
    run = storage.get_run("r")
    items = (summary, *rows, run, run["node_executions"][0])
    assert [item["usage_limit"]["resets_at"] for item in items] == [RESET] * len(items)


def test_saved_reset_takes_priority_over_error_text():
    saved = {"status": "usage_limited", "resets_at": "2026-12-31T06:00:00+00:00"}
    doc = {"timestamp": FAILED_AT, "error": ERROR, "usage_limit": saved}
    assert usage_limit.run_usage_limit(doc)["resets_at"] == "2026-12-31T06:00:00+00:00"


def test_probe_uses_its_own_timestamp():
    agent = {"last_probe": {"ok": False, "at": FAILED_AT, "error": ERROR}}
    assert roster_api._agent_usage_limit(agent, cmd="claude", email=None)["resets_at"] == RESET


@pytest.mark.parametrize(
    "completion,last_run_at",
    [({"at": FAILED_AT}, "2027-01-01T03:00:00Z"), ({}, FAILED_AT), ({"at": "broken"}, FAILED_AT)],
)
def test_routine_uses_completion_then_last_run(monkeypatch, completion, last_run_at):
    state = {
        "last_status": "failed",
        "last_error": ERROR,
        "completion": completion,
        "last_run_at": last_run_at,
    }
    monkeypatch.setattr(store, "list_definitions", lambda: [{"id": "r", "owner_agent_id": "a"}])
    monkeypatch.setattr(store, "state", lambda rid: state)
    monkeypatch.setattr(storage, "recent_runs", lambda: [])
    limit = roster_api._agent_usage_limit({"id": "a"}, cmd="claude", email=None)
    page = store.view("r", row={"id": "r"}, status_state=state)
    assert limit["resets_at"] == page["status"]["usage_limit"]["resets_at"] == RESET


def test_year_rollover_and_time_only():
    doc = {"timestamp": "2026-12-31T11:00:00Z", "error": "Weekly limit resets Jan 1 at 2pm (UTC)"}
    assert usage_limit.run_usage_limit(doc)["resets_at"] == "2027-01-01T14:00:00+00:00"
    doc["error"] = "Weekly limit resets 2pm (UTC)"
    assert usage_limit.run_usage_limit(doc)["resets_at"] == "2026-12-31T14:00:00+00:00"
    later = datetime(2026, 12, 31, 15, tzinfo=timezone.utc)
    assert usage_limit.run_usage_limit(doc, now=later)["resets_at"] == "2027-01-01T14:00:00+00:00"


def test_naive_timestamp_uses_local_time():
    stamp = "2026-12-30T11:00:00"
    doc = {"timestamp": stamp, "error": "Weekly limit resets in 1h"}
    assert usage_limit.run_usage_limit(doc)["resets_at"] == datetime(2026, 12, 30, 12).astimezone().isoformat()


@pytest.mark.parametrize(
    "fields", [{}, {"timestamp": ""}, {"timestamp": "bad"}, {"timestamp": 20261230}, {"timestamp": []}],
)
def test_missing_or_invalid_timestamp_uses_current_time(fields):
    doc = {**fields, "error": "Weekly limit resets 2pm (UTC)"}
    assert usage_limit.run_usage_limit(doc)["resets_at"] == "2027-01-01T14:00:00+00:00"

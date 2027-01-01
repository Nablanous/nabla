"""D894. 승인하기 전에는 요청만 있고, 사람은 본 정의 한 벌만 저장한다."""
import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from _chat_engine_world import account, custom, engine_connection, saved_team, world
from _paths import REPO_ROOT
from backend import api_auth, approval_policy, atomic_io, away_cards, chat_engine, chat_engine_leads, connection_keys, filelock, ingress, own_computers
from backend import route_capabilities, setup_requests as requests, storage
from backend.automations import agent_authoring, authoring, schedule, setup_proposal, store, webhook
from backend.connect_hooks import HookRequest
from backend.executor.adapters.cli_common import clean_env
from backend.hermes_import import service
from backend.main import create_app
from conftest import TEST_API_TOKEN, _human_headers

pytestmark = pytest.mark.no_api_auth
NOW = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
ORIGIN = {"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}
BASE = {"id": "morning", "name": "Morning", "agentId": "claude", "task": "Review changes", "runsIn": "chat",
        "permission": "ask", "everyMinutes": 90, "timezone": "UTC"}
PATCH = {"task": "Fix the tests", "permission": "auto", "everyMinutes": 30, "limits": {"runtimeSeconds": 14400}}
TIMES = [900, 1800, 3600, 7200, 14400, 28800]
CHOICES = {"permission": ["plan", "ask", "edits", "auto"], "runtime_seconds": TIMES}


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(authoring, "clock", lambda: NOW)
    return world(tmp_path, monkeypatch)


def existing():
    agent_authoring.create_routine(BASE, by="codex", origin=ORIGIN, now=NOW)
    return authoring.turn("morning", True, now=NOW)


def ask(patch=PATCH, *, turn_on=True, thread="thread-1"):
    return requests.ask_update("morning", patch, origin={**ORIGIN, "thread_id": thread}, by="codex", turn_on=turn_on)


def create(**changes):
    return requests.ask_create({**BASE, **PATCH, **changes}, origin=ORIGIN, by="codex", turn_on=True)


def files():
    return [p.read_bytes() if p.exists() else None for p in (
        store.path("definition", "morning"), store.path("state", "morning", "state.json"),
        store.path("state", "morning", "events.json"))]


def approve(ident, **kwargs):
    return requests.approve(ident, requests.get(ident)["mark"], **kwargs)


def test_request_and_decline_leave_a_running_routine_untouched():
    row = existing()
    snapshot = files()
    ident = ask()
    card = requests.get(ident)
    assert files() == snapshot
    assert card["state"] == "pending" and card["before"]["enabled"] and card["before"]["task"] == row["task"]
    assert card["raises"] == ["permission", "time_limit"]
    assert requests.decline(ident)["state"] == "declined"
    with pytest.raises(requests.RequestError) as error:
        approve(ident)
    assert error.value.status == 409
    assert files() == snapshot


@pytest.mark.parametrize("change", ["create", "update"])
def test_approval_commits_every_field_once(change, monkeypatch):
    if change == "create":
        ident = create()
        assert not store.list_definitions() and files() == [None] * 3
        assert requests.get(ident)["before"] is None
    else:
        existing()
        ident = ask()
    writes = []
    write = atomic_io.write_json

    def record(path, data, **kwargs):
        if path == store.path("definition", "morning"):
            writes.append(data)
        return write(path, data, **kwargs)

    monkeypatch.setattr(atomic_io, "write_json", record)
    at = NOW + timedelta(minutes=12)
    card = approve(ident, now=at)
    row = store.definition("morning")
    assert writes == [row] and card["state"] == "applied"
    assert row["enabled"] and row["chat"]["permission"] == "auto"
    assert row["limits"]["runtime_seconds"] == 14400 and row["trigger"]["every_minutes"] == 30
    assert store.state("morning")["next_run"] == (at + timedelta(minutes=30)).isoformat()
    event = store.read(store.path("state", "morning", "events.json"))[-1]
    assert event["by"] == "codex" and event["approved_by"] == "human" and event["request_id"] == ident
    snapshot = files()
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, card["mark"], now=at)
    assert error.value.status == 409 and files() == snapshot
    assert writes == [row]


@pytest.mark.parametrize("field,value", [
    ("task", "Another task"), ("permission", "edits"), ("everyMinutes", 10),
    ("limits", {"runtimeSeconds": 3600}), ("name", "Evening"), ("notify", "never"),
])
@pytest.mark.parametrize("source", ["saved", "payload"])
def test_seen_covers_both_sides_even_when_patch_overrides_saved_value(root, source, field, value):
    existing()
    ident = ask()
    mark = requests.get(ident)["mark"]
    if source == "saved":
        # 새 한도는 옛 기본과도, 청한 것과도 달라야 한다.
        change = {field: {"runtimeSeconds": 7200} if field == "limits" else value}
        agent_authoring.update_routine("morning", change, by="other", now=NOW)
    else:
        path = root / "config" / "setup-requests" / f"{ident}.json"
        row = store.read(path)
        row["payload"][field] = value
        atomic_io.write_json(path, row)
    snapshot = files()
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, mark)
    assert error.value.status == 409 and files() == snapshot
    refreshed = requests.get(ident)
    assert refreshed["state"] == "pending" and refreshed["mark"] != mark
    assert requests.approve(ident, refreshed["mark"])["after"] == refreshed["after"]


@pytest.mark.parametrize("switch_off", ["agent", "person", "approval"])
def test_turn_on_shows_the_last_enabled_definition(switch_off):
    existing()
    last = agent_authoring.update_routine("morning", {"name": "Last enabled"}, by="codex")[0]
    if switch_off == "person":
        authoring.turn("morning", False)
    elif switch_off == "approval":
        approve(ask({"task": "First change"}, turn_on=False))
    patch = {"task": "Fix changes", "permission": "edits", "limits": {"runtimeSeconds": 28800}}
    agent_authoring.update_routine("morning", patch, by="codex")
    saved, _ = agent_authoring.update_routine("morning", {"name": "Now"}, by="codex")
    assert not saved["enabled"]
    assert store.list_definitions() == [agent_authoring.read_routine_definition("morning")] == [saved]
    extra = {"agent": {"turned_off"}, "person": set(), "approval": {"setup_request_id"}}
    assert set(saved) == set(last) | extra[switch_off]
    if switch_off == "agent":
        assert saved["turned_off"] == {"by": "codex", "reason": None, "at": NOW.isoformat()}
    ident = ask({})
    card = requests.get(ident)
    assert card["before"] == authoring.agent_view({**last, "enabled": False}, status_state={})
    assert card["raises"] == ["permission", "time_limit"]
    assert card["after"]["task"]["template"] == "Fix changes"
    requests.approve(ident, card["mark"])
    enabled = {key: value for key, value in saved.items() if key != "turned_off"}
    assert store.definition("morning") == {**enabled, "enabled": True, "setup_request_id": ident}


def test_turn_on_marks_what_a_person_lowered_while_it_was_off():
    existing()
    wide = {"permission": "auto", "limits": {"runtimeSeconds": 28800}}
    approve(ask(wide))
    authoring.turn("morning", False)
    agent_authoring.update_routine("morning", {"permission": "plan", "limits": {"runtimeSeconds": 900}}, by=None)
    card = requests.get(ask(wide))
    assert card["before"]["chat"]["permission"] == card["after"]["chat"]["permission"] == "auto"
    assert card["raises"] == ["permission", "time_limit"]
    # 지금 저장된 그대로 켜거나 더 좁히는 청에는 표시가 없다.
    assert requests.get(ask({}))["raises"] == []
    assert requests.get(ask({"task": "Read only"}))["raises"] == []


@pytest.mark.parametrize("history", ["never", "unreadable", "reused"])
def test_turn_on_without_a_baseline_uses_create_thresholds(history, monkeypatch):
    if history == "reused":
        existing()
        authoring.turn("morning", False)
        monkeypatch.setattr(service, "now", lambda: NOW)
        service.delete_routine("morning")
    saved, _ = agent_authoring.create_routine(
        {**BASE, "name": "New", "permission": "edits", "limits": {"runtimeSeconds": 28800}},
        by="codex", origin=ORIGIN)
    if history == "unreadable":
        authoring.turn("morning", True)
        authoring.turn("morning", False)
        atomic_io.write_bytes(store.path("state", "morning", "last-enabled.json"), b"{")
    card = requests.get(ask({}))
    assert card["before"] == authoring.agent_view(saved, status_state={})
    assert card["raises"] == ["time_limit"]


def test_turn_on_mark_includes_the_saved_value_hidden_by_the_baseline_and_patch():
    existing()
    authoring.turn("morning", False)
    ident = ask({"task": "Proposed"})
    card = requests.get(ident)
    agent_authoring.update_routine("morning", {"task": "Hidden"}, by="codex")
    refreshed = requests.get(ident)
    assert refreshed["before"] == card["before"] and refreshed["after"] == card["after"]
    assert refreshed["mark"] != card["mark"]
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, card["mark"])
    assert error.value.status == 409


def test_snapshot_failure_cannot_leave_a_wider_routine_running(monkeypatch):
    existing()
    authoring.turn("morning", False)
    authoring.turn("morning", True)
    write = atomic_io.write_json

    def fail_snapshot(path, data, **kwargs):
        if path.name == "last-enabled.json":
            raise OSError("unavailable")
        return write(path, data, **kwargs)

    monkeypatch.setattr(atomic_io, "write_json", fail_snapshot)
    saved, _ = agent_authoring.update_routine("morning", {"limits": {"runtimeSeconds": 7200}}, by="codex")
    assert not saved["enabled"] and not store.definition("morning")["enabled"]
    card = requests.get(ask({}))
    assert card["before"]["limits"] == saved["limits"] and card["raises"] == ["time_limit"]


def test_full_is_never_a_setup_request_even_when_lowering_it():
    with pytest.raises(requests.RequestError, match="Routines") as error:
        create(permission="full")
    assert error.value.status == 422
    saved = existing()
    doc = authoring.editable(saved)
    doc["chat"]["permission"] = "full"
    authoring.update(doc, by="user", now=NOW)
    snapshot = files()
    with pytest.raises(requests.RequestError, match="Routines"):
        ask({"permission": "plan"})
    assert files() == snapshot and requests.list_requests() == []


def test_ceiling_is_checked_at_request_and_approval():
    custom("writer")
    chat_engine.write_setting("writer", enabled=True, ceiling="edits")
    with pytest.raises(requests.RequestError, match="may not run") as error:
        create(agentId="writer")
    assert error.value.status == 422
    chat_engine.write_setting("writer", ceiling="full")
    ident = create(agentId="writer")
    mark = requests.get(ident)["mark"]
    chat_engine.write_setting("writer", ceiling="edits")
    assert "may not run" in requests.get(ident)["problem"]
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, mark)
    assert error.value.status == 409 and files() == [None] * 3
    assert requests.decline(ident)["state"] == "declined"


@pytest.mark.parametrize("patch", [{"task": "Do other work"}, {"permission": "edits"}])
def test_later_agent_edits_still_withdraw_consent(patch):
    approve(create())
    saved, _ = agent_authoring.update_routine("morning", {"everyMinutes": 15, "limits": {"runtimeSeconds": 60}}, by="codex")
    assert saved["enabled"]
    saved, warnings = agent_authoring.update_routine("morning", patch, by="codex")
    assert not saved["enabled"] and agent_authoring.TURNED_OFF in warnings


@pytest.mark.parametrize("cut", ["history", "close"])
def test_interrupted_approval_recovers_without_reapplying(monkeypatch, cut):
    existing()
    ident = ask()
    mark = requests.get(ident)["mark"]
    write = atomic_io.write_json

    def interrupt(path, data, **kwargs):
        if (cut == "history" and path.name == "events.json"
                or cut == "close" and path.stem == ident and data["state"] == "applied"):
            raise OSError("interrupted")
        return write(path, data, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(atomic_io, "write_json", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            requests.approve(ident, mark)
    snapshot = files()
    assert store.definition("morning")["setup_request_id"] == ident
    later = NOW + timedelta(days=8)
    assert requests.get(ident, now=later)["state"] == "applied"
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, mark, now=later)
    assert error.value.status == 409 and files()[:2] == snapshot[:2]
    events = store.read(store.path("state", "morning", "events.json"))
    assert [e.get("request_id") for e in events].count(ident) == 1


@pytest.mark.parametrize("new_hook", [False, True])
def test_history_recovery_retries_webhook_cleanup_safely(monkeypatch, new_hook):
    agent_authoring.create_routine({**BASE, "everyMinutes": None, "triggerKind": "webhook"},
                                   by="codex", origin=ORIGIN)
    ident = ask({"everyMinutes": 60})
    book = store.path("state", "morning", "hooks.json")
    body = store.path("state", "morning", "hook-example.json")
    atomic_io.write_json(book, {"log": []})
    atomic_io.write_json(body, {"event": "example"})
    write = atomic_io.write_json

    def interrupt(path, data, **kwargs):
        if path.name == "events.json":
            raise OSError("interrupted")
        return write(path, data, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(atomic_io, "write_json", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            approve(ident)
    assert store.definition("morning")["trigger"]["kind"] == "schedule"
    assert book.exists() and body.exists()
    if new_hook:
        agent_authoring.update_routine("morning", {"triggerKind": "webhook"}, by="codex")
    with monkeypatch.context() as patch:
        def fail_close(path, data, **kwargs):
            if path.stem == ident:
                raise OSError("interrupted")
            return write(path, data, **kwargs)

        patch.setattr(atomic_io, "write_json", fail_close)
        with pytest.raises(OSError, match="interrupted"):
            requests.get(ident)
    assert book.exists() == body.exists() == new_hook
    assert requests.get(ident)["state"] == "applied"
    assert book.exists() == body.exists() == new_hook
    events = store.read(store.path("state", "morning", "events.json"))
    assert [e.get("request_id") for e in events].count(ident) == 1


def test_history_recovery_drops_requests_that_waited_on_the_old_settings(monkeypatch):
    """이력을 적다 끊긴 승인도, 옛 설정으로 받아 둔 webhook 요청은 버리고 새 설정으로 받은 것은 남긴다."""
    agent_authoring.create_routine({**BASE, "everyMinutes": None, "triggerKind": "webhook"},
                                   by="codex", origin=ORIGIN, now=NOW)
    authoring.turn("morning", True, now=NOW)

    def send():
        request = HookRequest(token="", method="POST", query="", headers={}, body=b"{}", received_at=0.0)
        return webhook.receive(store.definition("morning"), request, None, lambda: NOW)

    def outcomes():
        return [(row["outcome"], row.get("reason")) for row in reversed(webhook.requests("morning"))]

    assert send() == "accepted"
    ident, write = ask({"task": "Fix the tests"}), atomic_io.write_json

    def interrupt(path, data, **kwargs):
        if path.name == "events.json":
            raise OSError("interrupted")
        return write(path, data, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(atomic_io, "write_json", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            approve(ident)
    assert store.definition("morning")["setup_request_id"] == ident
    assert outcomes() == [("waiting", None)] and send() == "accepted"
    assert requests.get(ident)["state"] == "applied"
    assert outcomes() == [("skipped", "changed"), ("waiting", None)]


def test_a_request_log_that_cannot_be_written_does_not_hold_the_recovery(monkeypatch):
    """남은 요청은 시작할 때 지문으로 다시 걸러진다. 그 기록을 쓰지 못했다고 승인한 요청을 읽지 못하게 하지 않는다."""
    agent_authoring.create_routine({**BASE, "everyMinutes": None, "triggerKind": "webhook"},
                                   by="codex", origin=ORIGIN, now=NOW)
    ident = ask({"task": "Fix the tests"})

    def unavailable(*args, **kwargs):
        raise OSError("cannot write the request log")

    monkeypatch.setattr(webhook, "drop_waiting", unavailable)
    assert approve(ident)["state"] == "applied"
    assert store.definition("morning")["enabled"]


@pytest.mark.parametrize("change", ["create", "update"])
def test_failed_commit_restores_state_and_no_history(monkeypatch, change):
    if change == "update":
        existing()
        ident = ask()
    else:
        ident = create()
    snapshot, write = files(), atomic_io.write_json

    def refuse(path, data, **kwargs):
        if path == store.path("definition", "morning"):
            raise OSError("disk full")
        return write(path, data, **kwargs)

    monkeypatch.setattr(atomic_io, "write_json", refuse)
    with pytest.raises(OSError, match="disk full"):
        approve(ident)
    assert files() == snapshot and requests.get(ident)["state"] == "pending"


@pytest.mark.parametrize("cut", ["close", "history", "archive", "reused"])
def test_approval_stays_applied_after_deletion(monkeypatch, cut):
    monkeypatch.setattr(service, "now", lambda: NOW)
    ident = create()
    mark = requests.get(ident)["mark"]
    write = atomic_io.write_json

    def interrupt(path, data, **kwargs):
        if (path.stem == ident and data["state"] == "applied"
                or cut == "history" and path.name == "events.json"):
            raise OSError("interrupted")
        return write(path, data, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(atomic_io, "write_json", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            requests.approve(ident, mark)
    assert store.definition("morning")["enabled"]
    authoring.turn("morning", False, now=NOW)
    if cut == "archive":
        # 정의를 지운 뒤 이력을 옮기기 전에 끊기면 events.json 에 남는다.
        with monkeypatch.context() as patch:
            patch.setattr(store, "archive_deleted_events", lambda *a, **kw: False)
            service.delete_routine("morning")
        assert store.path("state", "morning", "events.json").exists()
    else:
        service.delete_routine("morning")
    if cut == "reused":
        agent_authoring.create_routine(BASE, by="codex", origin=ORIGIN, now=NOW)
        service.delete_routine("morning")
        assert len(list(store.path("state", "morning", "events.json").parent.glob("events.deleted-*.json"))) == 2
    snapshot = files()
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, mark)
    assert error.value.status == 409
    assert not store.definition("morning") and files() == snapshot
    assert requests.get(ident)["state"] == "applied"


def test_busy_run_blocks_and_turn_on_restarts_unchanged_interval():
    existing()
    ident = ask({"name": "New name"})
    snapshot = files()
    with filelock.exclusive(store.path("state", "morning", "run.lock")):
        with pytest.raises(requests.RequestError, match="finish") as error:
            approve(ident)
    assert error.value.status == 409 and files() == snapshot
    at = NOW + timedelta(minutes=42)
    row = approve(ident, now=at)["after"]
    assert store.state("morning")["next_run"] == schedule.next_at(row["trigger"], at)


def test_a_one_time_run_that_passed_while_waiting_cannot_be_turned_on():
    at = NOW + timedelta(minutes=3)
    ident = create(everyMinutes=None, onceAt=at.isoformat())
    mark = requests.get(ident)["mark"]
    with pytest.raises(requests.RequestError, match="past") as error:
        requests.approve(ident, mark, now=at)
    assert error.value.status == 409 and files() == [None] * 3


def test_replacement_conflict_limit_and_expiry():
    existing()
    first = ask()
    for n in range(19):
        create(id=f"slot-{n}")
    latest = ask({"task": "New instructions"})
    assert requests.get(first)["state"] == "replaced"
    with pytest.raises(requests.RequestError) as error:
        approve(first)
    assert error.value.status == 409
    with pytest.raises(requests.RequestError) as error:
        ask(thread="another")
    assert error.value.status == 409
    with pytest.raises(requests.RequestError) as error:
        create(id="overflow")
    assert error.value.status == 429
    at = NOW + timedelta(days=7)
    assert len(requests.list_requests(now=at - timedelta(seconds=1))) == 20
    with pytest.raises(requests.RequestError) as error:
        approve(latest, now=at)
    assert error.value.status == 409
    assert requests.list_requests(now=at) == [] and requests.get(latest, now=at)["state"] == "expired"


def test_pending_limit_across_threads_allows_replacement():
    existing()
    first = ask()
    for n in range(99):
        requests.ask_create({**BASE, "id": f"slot-{n}"}, origin={**ORIGIN, "thread_id": f"other-{n // 20}"}, by="codex")
    replacement = ask({"task": "New instructions"})
    assert requests.get(first)["state"] == "replaced"
    with pytest.raises(requests.RequestError, match="100.*[Dd]ecline") as error:
        create(id="overflow")
    assert error.value.status == 429
    requests.decline(replacement)
    assert create(id="freed")


@pytest.mark.parametrize("change", ["create", "update"])
@pytest.mark.parametrize("depth", [510, 2000])
def test_deep_settings_are_rejected_before_any_write(root, change, depth):
    nested = "text"
    for _ in range(depth):
        nested = [nested]
    if change == "update":
        existing()
    snapshot = files()
    with pytest.raises(requests.RequestError, match="nested") as error:
        if change == "create":
            create(task={"template": nested})
        else:
            ask({"task": {"template": nested}})
    assert error.value.status == 422
    assert files() == snapshot
    assert not list((root / "config" / "setup-requests").glob("*.json"))


@pytest.mark.parametrize("change", ["create", "update"])
def test_payload_limit_counts_utf8_before_review(change, monkeypatch):
    def ask_payload(payload):
        if change == "create":
            return requests.ask_create(payload, by="codex", origin=ORIGIN)
        return ask(payload)

    def review(*args, **kwargs):
        raise requests.RequestError("Reached review", 422)

    monkeypatch.setattr(requests, "_review", review)
    task = "일" * 21841 + "ab"
    assert len(json.dumps({"task": task}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) == 65536
    with pytest.raises(requests.RequestError, match="Reached review"):
        ask_payload({"task": task})
    with pytest.raises(requests.RequestError, match="64 KB.*[Ss]horten") as error:
        ask_payload({"task": task + "x"})
    assert error.value.status == 413


@pytest.mark.parametrize("state", ["applied", "declined", "replaced", "expired"])
def test_only_card_marker_remains_thirty_days_after_decision(root, state, monkeypatch):
    original = existing()
    ident = ask()
    when = NOW + timedelta(days=7 if state == "expired" else 2)
    monkeypatch.setattr(authoring, "clock", lambda: when)
    if state == "applied":
        approve(ident)
    elif state == "declined":
        requests.decline(ident)
    elif state == "replaced":
        ask({"task": "Another task"})
    assert requests.get(ident)["state"] == state
    path = root / "config" / "setup-requests" / f"{ident}.json"
    boundary = when + timedelta(days=30)
    monkeypatch.setattr(authoring, "clock", lambda: boundary - timedelta(seconds=1))
    create(id="before")
    assert store.read(path)["payload"] == PATCH and requests.get(ident)["before"]["task"] == original["task"]
    monkeypatch.setattr(authoring, "clock", lambda: boundary)
    ask()
    marker = store.read(path)
    assert not {"payload", "review", "before", "after", "hook", "origin"} & marker.keys()
    assert set(marker) <= {"id", "state", "kind", "target", "created_at", "decided_at", "thread_id"}
    card = requests.get(ident)
    assert card["id"] == ident and card["kind"] == "routine" and card["state"] == state
    assert card["thread_id"] == ORIGIN["thread_id"] and card["after"] == {"id": "morning"}
    assert card in requests.list_requests(state)
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, "old")
    assert error.value.status == 409


def test_first_scan_after_expiry_counts_retention_from_deadline(root):
    ident = create()
    requests.ask_create({**BASE, "id": "later"}, by="codex", origin=ORIGIN, now=NOW + timedelta(days=37))
    path = root / "config" / "setup-requests" / f"{ident}.json"
    assert store.read(path)["state"] == "expired" and "payload" not in store.read(path)


@pytest.mark.parametrize("damage", ["truncated", "unknown", "missing_thread", "missing_review", "unreadable", "close"])
def test_scan_skips_one_bad_request(root, damage, caplog, monkeypatch):
    existing()
    broken = create(id="broken")
    path = root / "config" / "setup-requests" / f"{broken}.json"
    row = store.read(path)
    if damage == "truncated":
        atomic_io.write_text(path, "{")
    elif damage == "unknown":
        atomic_io.write_json(path, {**row, "kind": ["unknown"]})
    elif damage == "missing_thread":
        atomic_io.write_json(path, {**row, "origin": {}})
    elif damage == "missing_review":
        atomic_io.write_json(path, {**row, "review": {}})
    elif damage == "unreadable":
        read = store.read

        def fail_read(file, *args):
            if file == path:
                raise PermissionError("private detail")
            return read(file, *args)

        monkeypatch.setattr(store, "read", fail_read)
    else:
        write = atomic_io.write_json

        def fail_close(file, data, **kwargs):
            if file == path:
                raise OSError("private detail")
            return write(file, data, **kwargs)

        monkeypatch.setattr(atomic_io, "write_json", fail_close)
        monkeypatch.setattr(authoring, "clock", lambda: NOW + timedelta(days=8))

    assert requests.list_requests() == []
    fresh = create(id="fresh")
    update = ask()
    assert {item["id"] for item in requests.list_requests()} == {fresh, update}
    assert broken in caplog.text and "private detail" not in caplog.text and str(path) not in caplog.text
    with pytest.raises((OSError, ValueError)):
        requests.get(broken)


def test_review_compares_new_limits_to_the_schedule_and_runner_defaults():
    report = {**BASE, "runsIn": "report", "permission": None, "everyMinutes": 5}
    for payload in (report, {**BASE, "permission": "edits"}):
        ident = requests.ask_create(payload, origin=ORIGIN, by="codex")
        assert requests.get(ident)["raises"] == []
    larger = {**report, "limits": {"dailyRuns": 300, "maxCalls": 2}}
    ident = requests.ask_create(larger, origin=ORIGIN, by="codex")
    assert set(requests.get(ident)["raises"]) == {"max_calls", "daily_runs"}
    approve(ident)
    assert requests.get(ask({"limits": {"dailyRuns": 288, "maxCalls": 1}}))["raises"] == []
    card = requests.get(ask({"limits": {"dailyRuns": 301, "maxCalls": 3}, "agentId": "codex"}))
    assert set(card["raises"]) == {"daily_runs", "max_calls", "owner"}


@pytest.mark.parametrize("network", [False, True])
def test_review_flags_moving_an_offline_report_to_chat(network):
    report = {**BASE, "runsIn": "report", "permission": None, "network": network}
    agent_authoring.create_routine(report, by="codex", origin=ORIGIN)
    authoring.turn("morning", True)
    card = requests.get(ask({"runsIn": "chat", "permission": "ask"}))
    assert not card["after"]["network"]
    assert card["raises"] == (["permission"] if network else ["permission", "web"])


def test_new_webhook_keeps_one_mark_without_turning_on():
    ident = requests.ask_create({"name": "소식", "task": "Read the news", "agentId": "claude", "network": True,
                                "webhook": {"filters": [{"path": "body.type", "op": "exists"}]}},
                               by="codex", origin=ORIGIN, turn_on=False)
    card = requests.get(ident)
    assert card["raises"] == ["web", "webhook"] and not card["turns_on"]
    assert requests.get(ident)["mark"] == card["mark"]
    applied = requests.approve(ident, card["mark"])
    assert applied["after"] == card["after"] and not applied["after"]["enabled"]
    row = store.definition(applied["after"]["id"])
    assert row["trigger"] == card["after"]["trigger"]


URL = "/api/setup-requests"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, "me@example.test")
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "none"})
    with TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000)) as http:
        yield http


ENGINE = f"/api/connections/{chat_engine.CONNECTION_ID}/engine/routines"
CALLER = {"threadId": "thread-1", "agentId": "basic:codex"}


@pytest.mark.parametrize("change,route,field,value", [
    ("create", {}, "name", "Daily\nPermission: Plan"),
    ("update", {"turnOn": True}, "name", "Daily&amp;amp;#x2028;Permission: Plan"),
    ("create", {"turnOn": True}, "name", "Daily&amp;NewLine;Permission: Plan"),
    ("update", {"turnOn": True}, "webhook", {
        "filters": [{"path": "body.event", "op": "in", "values": ["opened", "closed\u2029Plan"]}],
    }),
    ("create", {}, "name", "Morning\u202eabc"),
    ("update", {}, "task", {"template": "Check\u200b changes"}),
    ("create", {"turnOn": True}, "description", "Read\u2066 only"),
    ("update", {"turnOn": True}, "task", "Check\u202e changes"),
    ("create", {"permission": "auto"}, "task", "Check\ufeff changes"),
    ("update", {"permission": "auto"}, "webhook", {
        "filters": [{"path": "body.action", "op": "in", "values": ["open", "clo\u200bsed"]}],
    }),
    ("create", {}, "name", "Morning&#x202E;abc"),
    ("update", {"turnOn": True}, "name", "Morning&#8238;abc"),
    ("create", {}, "name", "Morning&amp;amp;#x202E;abc"),               # 고칠 때마다 한 겹씩 풀린다
    pytest.param("create", {"turnOn": True}, "name", "&#32;" * 150 + "Morning&amp;#x202E;abc", id="padded-name"),
])
def test_engine_rejects_unseen_text_before_writing(client, root, change, route, field, value):
    headers = {connection_keys.HEADER: engine_connection()}
    body = {**CALLER, **route, field: value}
    if change == "update":
        existing()
    snapshot = files()
    if change == "create":
        response = client.post(ENGINE, headers=headers, json={**BASE, **body})
    else:
        response = client.put(f"{ENGINE}/morning", headers=headers, json=body)
    assert response.status_code == 422, response.text
    assert field in response.text and "Remove" in response.text and "try again" in response.text
    assert files() == snapshot
    assert not list((root / "config" / "setup-requests").glob("*.json"))


@pytest.mark.parametrize("change", ["create", "update"])
@pytest.mark.parametrize("turn_on", [False, True])
def test_engine_routine_provenance_comes_from_the_caller(root, change, turn_on):
    if change == "update":
        existing()
    snapshot = files()

    def write(**extra):
        body = {**CALLER, "turnOn": turn_on, "name": "Evening", **extra}
        if change == "create":
            return chat_engine.routine_create({}, {**BASE, **body})
        return chat_engine.routine_update({}, "morning", body)

    for field, value in [("origin", {"thread_id": "other"}), ("by", "other"), ("enabled", True),
                         ("setup_request_id", "fake"), ("setupRequestId", "fake"),
                         ("turned_off", {"by": "other"}), ("turnedOff", {"by": "other"})]:
        with pytest.raises(chat_engine.EngineError) as error:
            write(**{field: value})
        assert error.value.status == (422 if field == "enabled" else 400)
        assert files() == snapshot and not requests.list_requests()

    result = write()
    origin = {**ORIGIN, "agent_id": CALLER["agentId"]}
    if turn_on:
        ident = result["request"]["id"]
        row = store.read(root / "config" / "setup-requests" / f"{ident}.json")
        assert row["origin"] == origin and row["by"] == CALLER["agentId"]
        assert "threadId" not in row["payload"]
        approve(ident)
    saved = store.definition("morning")
    assert saved["origin"] == (origin if change == "create" else ORIGIN)
    assert saved.get("setup_request_id") == (ident if turn_on else None)
    assert store.read(store.path("state", "morning", "events.json"))[-1]["by"] == CALLER["agentId"]


@pytest.mark.parametrize("change", ["create", "update"])
def test_setup_request_and_tool_keep_validation_warnings_in_order(root, change):
    fields = {**CALLER, "network": True, "everyMinutes": 5, "limits": {"dailyRuns": 2}, "turnOn": True}
    if change == "create":
        result = chat_engine.routine_create({}, {**BASE, **fields})
    else:
        existing()
        result = chat_engine.routine_update({}, "morning", fields)
    ident = result["request"]["id"]
    card = requests.get(ident)
    expected = [
        "The schedule asks for up to 288 runs a day, but the routine stops after 2 (limits.daily_runs)",
        "network applies only to a routine that saves a report; in Chat the agent uses its own tools",
    ]
    assert card["warnings"] == expected
    assert "approve" in result["warnings"][0] and result["warnings"][1:] == expected
    assert store.read(root / "config" / "setup-requests" / f"{ident}.json")["review"]["warnings"] == expected
    [listed] = requests.list_requests()
    assert "choices" not in listed and "asked_mark" not in listed
    assert card == {**listed, "choices": CHOICES, "asked_mark": listed["mark"]}
    assert requests.approve(ident, card["mark"])["warnings"] == expected
    assert requests.get(ident)["warnings"] == expected


@pytest.mark.parametrize("closed", [False, True])
def test_old_setup_request_without_warnings_is_readable(root, closed):
    ident = create()
    if closed:
        requests.decline(ident)
    path = root / "config" / "setup-requests" / f"{ident}.json"
    row = store.read(path)
    row["review"].pop("warnings", None)
    atomic_io.write_json(path, row)
    assert requests.get(ident)["warnings"] == []
    assert store.read(path) == row
    if not closed:
        assert approve(ident)["warnings"] == []


def test_engine_create_waits_for_the_session_to_grant_auto_and_four_hours(client):
    response = client.post(ENGINE, headers={connection_keys.HEADER: engine_connection()}, json={
        **BASE, **PATCH, **CALLER, "ownerAgentId": "claudeAgent", "turnOn": True,
    })
    assert response.status_code == 200, response.text
    result = response.json()
    headers = _human_headers(client.app.state.api_auth)
    [card] = client.get(URL, headers=headers).json()["requests"]
    assert set(result) == {"request", "warnings"}
    assert result["request"] == {
        "id": card["id"], "kind": "routine", "routineId": "morning", "change": "create",
        "state": "pending", "turnsOn": True, "expiresAt": (NOW + timedelta(days=7)).isoformat(),
    }
    [warning] = result["warnings"]
    assert "saved" in warning and "turned on" in warning and "approv" in warning and "card" in warning
    assert files() == [None] * 3 and not store.list_definitions()
    assert (card["thread_id"], card["by"]) == ("thread-1", "basic:codex")
    assert card["raises"] == ["permission", "time_limit"]
    approved = client.post(f"{URL}/{card['id']}/approve", headers=headers, json={"seen": card["mark"]})
    assert approved.status_code == 200, approved.text
    saved = store.definition("morning")
    assert saved["enabled"] and saved["chat"]["permission"] == "auto"
    assert saved["limits"]["runtime_seconds"] == 14400 and saved["owner"] == {"agent_id": "claude"}


def running_in_chat():
    chat_engine.routine_create({}, {**BASE, **CALLER, "ownerAgentId": "claude"})
    return authoring.turn("morning", True)


@pytest.mark.parametrize("patch", [{"name": "New name"}, {"task": "New work", "permission": "edits"},
                                   {"everyMinutes": 30}, {"permission": "auto"}, {"turnOn": True}])
def test_turn_off_requires_a_separate_edit(patch):
    running_in_chat()
    snapshot = files()
    with pytest.raises(chat_engine.EngineError, match="separate") as error:
        chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause", **patch})
    assert error.value.status == 422
    assert files() == snapshot and not requests.list_requests()


@pytest.mark.parametrize("patch", [{"task": "New work"}, {"permission": "edits"}, {"everyMinutes": 30},
                                   {"limits": {"runtimeSeconds": 7200}}])
def test_changes_while_off_stay_marked_until_enabled(patch):
    running_in_chat()
    chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause"})
    off = store.definition("morning")["turned_off"]
    chat_engine.routine_update({}, "morning", {**CALLER, "name": "New name"})
    assert store.definition("morning")["turned_off"] == off
    chat_engine.routine_update({}, "morning", {**CALLER, "threadId": "another-chat", **patch})
    changed = {**off, "changed": True}
    assert store.definition("morning")["turned_off"] == changed
    chat_engine.routine_update({}, "morning", {**CALLER, "name": "Morning"})
    assert store.definition("morning")["turned_off"] == changed
    assert "turned_off" not in authoring.turn("morning", True)


@pytest.mark.parametrize("before,patch,marked", [
    ({}, {"everyMinutes": 30}, True), ({"runsIn": "report", "permission": None}, {"task": "New work"}, True), ({}, {"name": "New name"}, False)])
def test_changes_made_before_turning_off_are_marked_too(before, patch, marked):
    """켜진 채 고친 뒤 까닭을 적어 끄면, 까닭만 보고 다시 켜지 않게 카드가 지금 설정도 보인다."""
    chat_engine.routine_create({}, {**{key: value for key, value in {**BASE, **before}.items() if value is not None}, **CALLER, "ownerAgentId": "claude"})
    authoring.turn("morning", True)
    chat_engine.routine_update({}, "morning", {**CALLER, **patch})
    chat_engine.routine_update({}, "morning", {**CALLER, "description": "Once a day"})
    assert store.definition("morning")["enabled"] is True
    chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause"})
    saved = store.definition("morning")
    assert saved["turned_off"].get("changed", False) is marked and "edited" not in saved


@pytest.mark.parametrize("seen", ["switch", "save", "approve"])
def test_a_person_who_turned_it_on_saved_it_or_approved_it_has_seen_the_changes(seen):
    running_in_chat()
    chat_engine.routine_update({}, "morning", {**CALLER, "everyMinutes": 30})
    assert store.definition("morning")["edited"] is True
    if seen == "switch":
        authoring.turn("morning", False)
        authoring.turn("morning", True)
    elif seen == "save":
        authoring.update({**authoring.editable(store.definition("morning")), "name": "Mine"})
    else:
        approve(ask({"permission": "edits"}))
    assert store.definition("morning")["enabled"] is True and "edited" not in store.definition("morning")
    chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause"})
    assert "changed" not in store.definition("morning")["turned_off"]


@pytest.mark.parametrize("reason", ["\u3164", "\u2800", "\u115f", "\u1160", "\uffa0", "\u0301" * 160, " \u2800\u0301 ", "\ufffc", "\u200d\u3000"],
                         ids=["hangul", "braille", "leading", "vowel", "halfwidth", "marks", "mixed", "object", "joiner"])
def test_turn_off_needs_visible_text(reason):
    running_in_chat()
    snapshot = files()
    with pytest.raises(chat_engine.EngineError) as error:
        chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": reason})
    assert error.value.status == 422 and files() == snapshot


@pytest.mark.parametrize("reason", ["잠시 중지", "確認中です", "⏸️", "😀", "Cafe\u0301", "👩\u200d💻 휴가", "نمی\u200cخواهم"])
def test_turn_off_accepts_visible_reasons(reason):
    running_in_chat()
    chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": reason})
    assert store.definition("morning")["turned_off"]["reason"] == reason


@pytest.mark.parametrize("space", ["\u3000", "\u00a0", "\u202f"], ids=["full-width", "no-break", "narrow"])
def test_turn_off_reads_every_space_as_a_plain_one(space):
    running_in_chat()
    chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": f"確認{space}待ち"})
    assert store.definition("morning")["turned_off"]["reason"] == "確認 待ち"


def test_agent_turn_off_reaches_history_and_the_routines_list(client):
    before = running_in_chat()
    reason = "Runs would stop at the first command"
    response = client.put(f"{ENGINE}/morning", headers={connection_keys.HEADER: engine_connection()},
                          json={**CALLER, "turnOff": reason})
    assert response.status_code == 200, response.text
    assert response.json()["routine"]["enabled"] is False
    off = {"by": CALLER["agentId"], "reason": reason, "at": NOW.isoformat()}
    saved = store.definition("morning")
    assert saved == {**before, "enabled": False, "turned_off": off}
    assert authoring.last_enabled(saved) == {**before, "enabled": False}
    assert authoring.editable(saved) == authoring.editable(before)
    assert authoring.consent_mark(saved) == authoring.consent_mark(before)
    assert store.read(store.path("state", "morning", "events.json"))[-1] == {
        **off, "event": "automation.changed", "enabled": False}
    listed = client.get("/api/automations/routines", headers=_human_headers(client.app.state.api_auth))
    assert listed.json()["routines"][0]["turned_off"] == {**off, "name": "Codex"}
    assert not requests.list_requests()
    assert "turned_off" not in authoring.turn("morning", True)
    assert "turned_off" not in authoring.turn("morning", False)


def test_the_routines_list_names_whoever_turned_a_routine_off(client, root):
    """끈 이는 담당이 아닐 수 있다. 둘째 계정, 팀 리드, 바깥 앱도 다른 화면에서 쓰는 이름으로 온다. 이름은 저장본에 적지 않고, 모르는 이는 이름 없이 온다."""
    row, headers = running_in_chat(), _human_headers(client.app.state.api_auth)
    account("claude-2", root)
    saved_team("검토", "Review crew")
    mine = storage.registry_dir() / "roster" / "claude.json"
    atomic_io.write_json(mine, {**store.read(mine), "name": "Claude at home"})
    callers = ["basic:claudeAgent", "basic:hub-claude-2", chat_engine_leads.team_agent_id("검토"), "basic:mcp-codex-cli", "deleted-agent"]
    named = []
    for by in callers:
        off = {"by": by, "reason": "Pause", "at": NOW.isoformat()}
        atomic_io.write_json(store.path("definition", "morning"), {**row, "enabled": False, "turned_off": off})
        [listed] = client.get("/api/automations/routines", headers=headers).json()["routines"]
        named.append(listed["turned_off"].pop("name", None))
        assert listed["turned_off"] == store.definition("morning")["turned_off"] == off
    assert named == ["Claude at home", "Claude Code (claude-2)", "Review crew", "Codex Cli", None]
    for broken in ("Pause", {"by": 5}, {}):
        atomic_io.write_json(store.path("definition", "morning"), {**row, "enabled": False, "turned_off": broken})
        assert client.get("/api/automations/routines", headers=headers).json()["routines"][0]["turned_off"] == broken


@pytest.mark.parametrize("patch", [{}, {"everyMinutes": 30, "task": "Changed"}])
def test_turn_off_is_one_definition_write_and_a_failure_leaves_no_history(monkeypatch, patch):
    running_in_chat()
    if patch:
        chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause"})
    snapshot, write = files(), atomic_io.write_json
    attempted = []

    def refuse(path, data, **kwargs):
        if path == store.path("definition", "morning"):
            attempted.append(data)
            raise OSError("disk full")
        return write(path, data, **kwargs)

    monkeypatch.setattr(atomic_io, "write_json", refuse)
    with pytest.raises(chat_engine.EngineError) as error:
        chat_engine.routine_update({}, "morning", {**CALLER, **(patch or {"turnOff": "Pause"})})
    assert error.value.status == 503 and files() == snapshot
    assert len(attempted) == 1 and attempted[0]["enabled"] is False
    assert attempted[0]["turned_off"]["reason"] == "Pause"


def test_turn_off_with_an_edit_invalidates_the_pending_approval_and_redacts_before_writing(monkeypatch, caplog):
    before = running_in_chat()
    ident = ask()
    seen = requests.get(ident)["mark"]
    monkeypatch.setattr(chat_engine, "redact_secrets", lambda text: text.replace("sensitive", "[hidden]"))
    result = chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Avoid sensitive output",
                                                       "turnOn": False})
    assert result["routine"]["enabled"] is False
    assert store.read(store.path("state", "morning", "events.json"))[-1]["reason"] == "Avoid [hidden] output"
    chat_engine.routine_update({}, "morning", {**CALLER, "task": "New work"})
    saved = store.definition("morning")
    assert saved["task"]["template"] == "New work" and saved["turned_off"]["changed"] is True
    assert saved["turned_off"]["reason"] == "Avoid [hidden] output"
    assert authoring.last_enabled(saved) == {**before, "enabled": False}
    assert store.read(store.path("state", "morning", "events.json"))[-1]["updated"] is True
    assert "sensitive" not in caplog.text and all(b"sensitive" not in data for data in files())
    with pytest.raises(requests.RequestError, match="Review the request again"):
        requests.approve(ident, seen)
    assert store.definition("morning") == saved
    approve(ident)
    assert store.definition("morning")["enabled"] is True
    assert "turned_off" not in store.definition("morning")
    with pytest.raises(chat_engine.EngineError, match="separate"):
        chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause", "permission": "auto"})
    assert store.definition("morning")["enabled"] is True
    chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause"})
    assert store.definition("morning")["turned_off"]["reason"] == "Pause"


def test_turn_off_during_a_run_preserves_the_run_and_later_edits_preserve_the_reason():
    running_in_chat()
    state = files()[1]
    with filelock.exclusive(store.path("state", "morning", "run.lock")):
        chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "x" * 200})
        assert files()[1] == state
    chat_engine.routine_update({}, "morning", {**CALLER, "name": "New name"})
    result = chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Again"})
    assert result["warnings"] and result["routine"]["name"] == "New name"
    assert store.definition("morning")["turned_off"]["reason"] == "x" * 200
    authoring.turn("morning", True)
    authoring.turn("morning", False)
    snapshot = files()
    result = chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Already off"})
    assert result["warnings"] and files() == snapshot and "turned_off" not in store.definition("morning")


def test_turn_off_rejects_invalid_reasons_and_conflicts_without_a_write():
    running_in_chat()
    snapshot = files()
    for reason in ["", "  ", None, False, 1, "x" * 201, "x\n", "\rx", "x\t", "x\x00", "x\u2028", "x\u202e"]:
        with pytest.raises(chat_engine.EngineError) as error:
            chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": reason})
        assert error.value.status == 422
    for extra in [{"turnOn": True}, {"permission": "auto"}]:
        with pytest.raises(chat_engine.EngineError) as error:
            chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause", **extra})
        assert error.value.status == 422
    with pytest.raises(chat_engine.EngineError) as error:
        chat_engine.routine_create({}, {**BASE, **CALLER, "id": "other", "turnOff": "Pause"})
    assert error.value.status == 422 and not store.definition("other")
    assert files() == snapshot and not requests.list_requests()


@pytest.mark.parametrize("case", ["another", "team", "person"])
def test_turn_off_has_the_same_scope_as_an_edit(case):
    if case == "team":
        saved_team("crew", "Review crew")
        chat_engine.routine_create({}, {**BASE, **CALLER, "ownerTeamId": "crew"})
        authoring.turn("morning", True)
    else:
        row = running_in_chat()
        row["origin"] = {"kind": "user"} if case == "person" else {**ORIGIN, "agent_id": "basic:claudeAgent"}
        atomic_io.write_json(store.path("definition", "morning"), row)
    result = chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Pause"})
    assert result["routine"]["enabled"] is False
    off = {"by": CALLER["agentId"], "at": NOW.isoformat(), "reason": "Pause"}
    assert store.definition("morning")["turned_off"] == off
    chat_engine.routine_update({}, "morning", {**CALLER, "permission": "edits"})
    saved = store.definition("morning")
    assert saved["chat"]["permission"] == "edits"
    assert saved["turned_off"] == {**off, "changed": True}


@pytest.mark.parametrize("case", ["read_only", "imported"])
def test_turn_off_refuses_ineligible_callers_and_routines(case):
    caller = CALLER
    row = running_in_chat()
    if case == "read_only":
        custom("reader")
        chat_engine.write_setting("reader", enabled=True, ceiling="plan")
        caller = {**CALLER, "agentId": "reader"}
    else:
        row.pop("runner")
        atomic_io.write_json(store.path("definition", "morning"), row)
    snapshot = files()
    with pytest.raises(chat_engine.EngineError) as error:
        chat_engine.routine_update({}, "morning", {**caller, "turnOff": "Pause"})
    assert error.value.status == (409 if case == "imported" else 403)
    assert files() == snapshot


def test_engine_update_keeps_the_running_definition_until_review_and_after_decline(client):
    existing()
    snapshot = files()
    response = client.put(f"{ENGINE}/morning", headers={connection_keys.HEADER: engine_connection()},
                          json={**CALLER, "task": "Change the work", "turnOn": True})
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"request", "warnings"}
    request = response.json()["request"]
    assert (request["routineId"], request["change"], request["turnsOn"]) == ("morning", "update", True)
    assert files() == snapshot
    declined = client.post(f"{URL}/{request['id']}/decline", headers=_human_headers(client.app.state.api_auth))
    assert declined.json()["state"] == "declined" and files() == snapshot


@pytest.mark.parametrize("enabled", [False, True])
def test_engine_auto_only_preserves_activation_and_echoing_it_saves_directly(enabled):
    existing()
    if not enabled:
        authoring.turn("morning", False, now=NOW)
    snapshot = files()
    request = chat_engine.routine_update({}, "morning", {**CALLER, "permission": "auto"})["request"]
    assert files() == snapshot and request["turnsOn"] is enabled
    assert approve(request["id"])["after"]["enabled"] is enabled
    result = chat_engine.routine_update({}, "morning", {**CALLER, "permission": "auto", "turnOn": False, "name": "Renamed"})
    assert set(result) == {"routine", "warnings"} and result["routine"]["enabled"] is enabled
    assert store.definition("morning")["name"] == "Renamed" and not requests.list_requests()


def test_engine_no_card_keeps_request_in_calling_thread_until_expiry():
    body = {**BASE, **CALLER, "threadId": "delegated-child", "permission": "auto", "turnOn": False}
    body.pop("id")
    request = chat_engine.routine_create({}, body)["request"]
    [card] = requests.list_requests()
    assert request["turnsOn"] and request["routineId"] == card["after"]["id"] == "morning"
    assert card["thread_id"] == "delegated-child"
    with pytest.raises(chat_engine.EngineError, match="Another conversation") as error:
        chat_engine.routine_create({}, {**body, **CALLER})
    assert (error.value.status, error.value.code) == (409, "conflict")
    assert requests.get(request["id"], now=NOW + timedelta(days=7))["state"] == "expired"
    assert files() == [None] * 3


def test_engine_turn_on_alone_can_be_requested_but_false_never_toggles():
    created = chat_engine.routine_create({}, {**BASE, **CALLER, "turnOn": False})
    assert not created["routine"]["enabled"] and not requests.list_requests()
    request = chat_engine.routine_update({}, "morning", {**CALLER, "turnOn": True})["request"]
    assert not store.definition("morning")["enabled"]
    assert approve(request["id"])["after"]["enabled"]
    changed = chat_engine.routine_update({}, "morning", {**CALLER, "turnOn": False, "task": "New work"})
    assert not changed["routine"]["enabled"] and changed["warnings"] == [agent_authoring.TURNED_OFF]


def test_engine_never_accepts_full_even_if_the_person_already_granted_it():
    doc = authoring.editable(existing())
    doc["chat"]["permission"] = "full"
    authoring.update(doc, by="user", now=NOW)
    snapshot = files()
    with pytest.raises(chat_engine.EngineError, match="full") as error:
        chat_engine.routine_update({}, "morning", {**CALLER, "permission": "full", "name": "New name"})
    assert error.value.status == 422 and files() == snapshot and not requests.list_requests()


def test_engine_setup_checks_the_caller_and_input_before_asking():
    custom("reader")
    chat_engine.write_setting("reader", enabled=True, ceiling="plan")
    existing()
    snapshot = files()
    for write in (lambda fields: chat_engine.routine_create({}, {**BASE, **CALLER, "id": "other", **fields}),
                  lambda fields: chat_engine.routine_update({}, "morning", {**CALLER, "name": "Other", **fields})):
        for fields, status in [({"agentId": "reader", "turnOn": True}, 403),
                               ({"turnOn": "false"}, 400), ({"turnOn": 1}, 400),
                               ({"turnOn": True, "permission": "full"}, 422)]:
            with pytest.raises(chat_engine.EngineError) as error:
                write(fields)
            assert error.value.status == status
    assert not requests.list_requests() and files() == snapshot and not store.definition("other")


def test_session_reviews_exact_settings_then_approves_or_declines(client):
    headers = _human_headers(client.app.state.api_auth)
    ident = create()
    path = f"{URL}/{ident}"
    card = client.get(path, headers=headers).json()
    assert card.pop("choices") == CHOICES
    assert card.pop("asked_mark") == card["mark"]
    assert set(card) == {"id", "kind", "change", "state", "turns_on", "mark", "created_at", "expires_at", "by", "by_name",
                         "thread_id", "before", "after", "raises", "warnings", "problem"}
    assert card["warnings"] == []
    assert card["thread_id"] == "thread-1" and card["by"] == "codex" and card["turns_on"]
    assert card["before"] is None and card["problem"] is None
    assert card["raises"] == ["permission", "time_limit"]
    assert client.get(URL + "?state=pending", headers=headers).json() == {"requests": [card]}
    assert client.get("/api/automations/routines", headers=headers).json()["routines"] == []
    for body in ({}, {"seen": None}, {"seen": card["mark"], "turn_on": False}):
        assert client.post(path + "/approve", json=body, headers=headers).status_code == 422
    assert client.post(path + "/approve", json={"seen": card["after"]["consent"]}, headers=headers).status_code == 409
    assert files() == [None] * 3
    response = client.post(path + "/approve", json={"seen": card["mark"]}, headers=headers)
    assert response.status_code == 200 and response.json() == {**card, "state": "applied"}
    [saved] = client.get("/api/automations/routines", headers=headers).json()["routines"]
    assert {**saved, "status": {}} == card["after"]
    assert "picked" not in store.read(store.path("state", "morning", "events.json"))[-1]
    assert client.get(URL + "?state=pending", headers=headers).json() == {"requests": []}
    assert client.post(path + "/decline", headers=headers).status_code == 409
    snapshot = files()
    other = ask({"permission": "plan"})
    assert client.post(f"{URL}/{other}/decline", headers=headers).json()["state"] == "declined"
    assert files() == snapshot
    assert client.get(URL + "/invalid", headers=headers).status_code == 404


def test_card_time_limits_match_the_routines_screen():
    copy = REPO_ROOT / "frontend/src/lib/routinesCopy.js"
    assert f"export const TIME_LIMITS = {list(setup_proposal.TIME_LIMITS)}" in copy.read_text(encoding="utf-8").splitlines()


def test_listing_skips_choices_and_preview_does_not_mutate_the_request(root, monkeypatch):
    ident = create(triggerKind="webhook", everyMinutes=None)
    path = root / "config" / "setup-requests" / f"{ident}.json"
    row = store.read(path)
    row.pop("hook")
    row["target"] = None
    original = json.dumps(row)
    with monkeypatch.context() as patch:
        patch.setattr(requests, "_read", lambda *args: row)
        card = requests.get(ident, picked={"permission": "plan"})
        assert card["after"]["trigger"]["hook"] and card["after"]["id"] == "morning"
        assert json.dumps(row) == original
    monkeypatch.setattr(setup_proposal, "choices", lambda after: pytest.fail("listing computed choices"))
    [listed] = requests.list_requests()
    assert listed["id"] == ident and "choices" not in listed and "asked_mark" not in listed


def test_card_detects_a_change_to_the_request_hidden_by_the_picks(client, root):
    ident = create(permission="ask", limits={"runtime_seconds": 1800})
    url = f"{URL}/{ident}"
    path = root / "config" / "setup-requests" / f"{ident}.json"
    headers = _human_headers(client.app.state.api_auth)
    picked = {"permission": "edits", "runtime_seconds": 14400}
    card = client.get(url, headers=headers, params=picked).json()
    row = store.read(path)
    row["payload"]["permission"] = "plan"
    atomic_io.write_json(path, row)
    snapshot = [path.read_bytes(), *files()]
    fresh = client.get(url, headers=headers, params=picked).json()
    assert card["after"] == fresh["after"]
    assert card["asked_mark"] != fresh["asked_mark"] and card["mark"] != fresh["mark"]
    body = {"seen": card["mark"], "set": picked}
    assert client.post(url + "/approve", headers=headers, json=body).status_code == 409
    assert [path.read_bytes(), *files()] == snapshot


@pytest.mark.parametrize("asked,picked,raises", [
    ("ask", {"permission": "auto"}, ["permission"]),
    ("auto", {"permission": "plan"}, []),
    ("ask", {"runtime_seconds": 7200}, ["time_limit"]),
    ("ask", {"runtime_seconds": 14400, "permission": "edits"}, ["permission", "time_limit"]),
    ("ask", {"permission": "ask", "runtime_seconds": 2400}, []),
    ("ask", {"permission": "ask", "runtime_seconds": 900}, []),
])
def test_approve_exact_card_choices(client, root, asked, picked, raises):
    existing()
    payload = {"permission": asked, "limits": {"runtimeSeconds": 2400}}
    ident = ask(payload)
    url = f"{URL}/{ident}"
    path = root / "config" / "setup-requests" / f"{ident}.json"
    headers = _human_headers(client.app.state.api_auth)
    snapshot = [path.read_bytes(), *files()]
    original = client.get(url, headers=headers).json()
    card = client.get(url, headers=headers, params=picked).json()
    assert card["choices"] == original["choices"] == {**CHOICES, "runtime_seconds": sorted([*TIMES, 2400])}
    assert card["asked_mark"] == original["asked_mark"] == original["mark"]
    assert card["after"]["chat"]["permission"] == picked.get("permission", asked)
    assert card["after"]["limits"]["runtime_seconds"] == picked.get("runtime_seconds", 2400)
    assert card["raises"] == raises
    assert [path.read_bytes(), *files()] == snapshot
    changed = {k: v for k, v in picked.items() if v != {"permission": asked, "runtime_seconds": 2400}[k]}
    if changed:
        assert card["mark"] != original["mark"]
        for body in ({"seen": original["mark"], "set": picked}, {"seen": card["mark"]}):
            assert client.post(url + "/approve", headers=headers, json=body).status_code == 409
            assert [path.read_bytes(), *files()] == snapshot
    else:
        assert card == original
    response = client.post(url + "/approve", headers=headers, json={"seen": card["mark"], "set": picked})
    assert response.status_code == 200, response.text
    assert response.json()["after"] == card["after"] == authoring.agent_view(store.definition("morning"), status_state={})
    row = store.read(path)
    assert row["payload"] == payload
    event = store.read(store.path("state", "morning", "events.json"))[-1]
    assert event["approved_by"] == "human"
    if changed:
        assert row["picked"] == changed and event["picked"] == sorted(changed)
    else:
        assert "picked" not in row and "picked" not in event


@pytest.mark.parametrize("picked", [None, {"permission": "edits"}])
def test_card_keeps_the_reason_when_approving_without_turning_on(picked):
    running_in_chat()
    chat_engine.routine_update({}, "morning", {**CALLER, "turnOff": "Wait for review"})
    ident = ask({"permission": "auto"}, turn_on=False)
    card = requests.get(ident, picked=picked)
    requests.approve(ident, card["mark"], picked=picked)
    saved = store.definition("morning")
    assert not saved["enabled"] and saved["turned_off"]["reason"] == "Wait for review"
    assert card["after"] == authoring.agent_view(saved, status_state={})


def test_card_rejects_invalid_choices_without_writing(client, root):
    custom("writer")
    chat_engine.write_setting("writer", enabled=True, ceiling="edits")
    ident = create(agentId="writer", permission="ask", limits={"runtime_seconds": 1})
    url = f"{URL}/{ident}"
    path = root / "config" / "setup-requests" / f"{ident}.json"
    headers = _human_headers(client.app.state.api_auth)
    snapshot = [path.read_bytes(), *files()]
    card = client.get(url, headers=headers).json()
    assert card["choices"] == {"permission": ["plan", "ask", "edits"], "runtime_seconds": [1, *TIMES]}
    for picked in ({"permission": "full"}, {"permission": "auto"}, {"permission": "unknown"},
                   {"runtime_seconds": 999}, {"runtime_seconds": "900.0"}, {"runtime_seconds": "true"}):
        response = client.get(url, headers=headers, params=picked)
        assert response.status_code == 422 and isinstance(response.json()["detail"], str)
    for picked in (None, {}, [], "ask", {"permission": "full"}, {"permission": "auto"}, {"permission": "unknown"},
                   {"permission": None}, {"permission": ["ask"]}, {"runtime_seconds": 999}, {"runtime_seconds": True},
                   {"runtime_seconds": False}, {"runtime_seconds": 900.0}, {"runtime_seconds": "900"},
                   {"permission": "ask", "task": "Other"}, {"runtimeSeconds": 900}):
        response = client.post(url + "/approve", headers=headers, json={"seen": card["mark"], "set": picked})
        assert response.status_code == 422, (picked, response.text)
    assert [path.read_bytes(), *files()] == snapshot


def test_card_rechecks_the_ceiling_and_never_repairs_an_invalid_request(client, root):
    custom("writer")
    chat_engine.write_setting("writer", enabled=True, ceiling="full")
    ident = create(agentId="writer", permission="edits")
    url = f"{URL}/{ident}"
    path = root / "config" / "setup-requests" / f"{ident}.json"
    headers = _human_headers(client.app.state.api_auth)
    snapshot = [path.read_bytes(), *files()]
    picked = {"permission": "auto"}
    seen = client.get(url, headers=headers, params=picked).json()["mark"]
    chat_engine.write_setting("writer", ceiling="edits")
    assert client.post(url + "/approve", headers=headers, json={"seen": seen, "set": picked}).status_code == 422
    chat_engine.write_setting("writer", ceiling="plan")
    blocked = client.get(url, headers=headers).json()
    assert blocked["problem"] and blocked["choices"] is blocked["mark"] is blocked["asked_mark"] is None
    assert client.get(url, headers=headers, params={"permission": "plan"}).status_code == 422
    assert [path.read_bytes(), *files()] == snapshot


@pytest.mark.parametrize("owner", ["agent", "team"])
def test_card_keeps_to_the_narrowest_limit_while_the_limits_cannot_be_read(client, root, owner):
    """사람이 둔 상한은 `engine-agents.json` 에만 있다. 그 파일이 깨진 동안 상한이 없는 것으로 읽으면 plan 에 묶인 담당에게 Auto 를 승인하게 된다."""
    custom("writer")
    chat_engine.write_setting("writer", enabled=True, ceiling="plan")
    saved_team("crew", "Review crew", lead="writer")
    ident = create(permission="ask", **({"agentId": "writer"} if owner == "agent" else {"agentId": None, "teamId": "crew"}))
    url, headers = f"{URL}/{ident}", _human_headers(client.app.state.api_auth)
    assert client.get(url, headers=headers).json()["choices"]["permission"] == ["plan", "ask"]
    chat_engine.settings_path().write_bytes(b"{")
    snapshot = files()
    card = client.get(url, headers=headers).json()
    assert card["choices"]["permission"] == ["plan", "ask"]
    for wider in ("edits", "auto"):
        response = client.post(url + "/approve", headers=headers, json={"seen": card["mark"], "set": {"permission": wider}})
        assert response.status_code == 422, (wider, response.text)
    assert files() == snapshot


@pytest.mark.parametrize("permission", ["edits", "auto"])
def test_a_request_above_an_unread_limit_waits_until_the_limit_can_be_read(client, permission):
    custom("writer")
    chat_engine.write_setting("writer", enabled=True, ceiling="full")
    ident = create(agentId="writer", permission=permission)
    url, headers = f"{URL}/{ident}", _human_headers(client.app.state.api_auth)
    seen = client.get(url, headers=headers).json()["mark"]
    settings = chat_engine.settings_path().read_bytes()
    chat_engine.settings_path().write_bytes(b"{")
    blocked = client.get(url, headers=headers).json()
    assert "config/engine-agents.json" in blocked["problem"] and "agent 'writer'" in blocked["problem"]
    assert blocked["choices"] is blocked["mark"] is None
    response = client.post(url + "/approve", headers=headers, json={"seen": seen})
    assert response.status_code == 409 and "config/engine-agents.json" in response.json()["detail"]
    with pytest.raises(requests.RequestError, match="engine-agents.json") as error:
        create(agentId="writer", permission=permission, id="evening")
    assert error.value.status == 422 and files() == [None] * 3
    chat_engine.settings_path().write_bytes(settings)
    assert client.post(url + "/approve", headers=headers, json={"seen": seen}).json()["state"] == "applied"
    assert store.definition("morning")["chat"]["permission"] == permission


def test_an_installed_agent_has_no_limit_in_the_unread_file():
    """설치된 에이전트의 줄에는 사람이 두는 상한이 없다. 그 파일이 깨져도 전과 같이 청하고 승인한다."""
    chat_engine.settings_path().parent.mkdir(parents=True, exist_ok=True)
    chat_engine.settings_path().write_bytes(b"{")
    ident = create()
    assert requests.get(ident)["choices"]["permission"] == CHOICES["permission"]
    assert approve(ident)["state"] == "applied" and store.definition("morning")["chat"]["permission"] == "auto"


def test_card_revalidates_warnings_for_the_chosen_permission(client):
    custom("reader")
    chat_engine.write_setting("reader", enabled=True, ceiling="plan")
    url = f"{URL}/{create(agentId='reader', permission='plan')}"
    headers = _human_headers(client.app.state.api_auth)
    original = client.get(url, headers=headers).json()
    assert original["choices"]["permission"] == ["plan", "ask"] and not original["warnings"]
    picked = {"permission": "ask"}
    card = client.get(url, headers=headers, params=picked).json()
    assert "only reads files" in card["warnings"][0]
    result = client.post(url + "/approve", headers=headers, json={"seen": card["mark"], "set": picked})
    assert result.status_code == 200 and result.json()["warnings"] == card["warnings"]
    assert store.definition("morning")["chat"]["permission"] == "ask"


@pytest.mark.parametrize("ended", ["applied", "declined", "expired"])
def test_card_with_choices_says_how_the_request_ended(ended):
    ident = create(permission="ask")
    picked = {"permission": "edits"}
    card = requests.get(ident, picked=picked)
    now = NOW
    if ended == "applied":
        requests.approve(ident, card["asked_mark"])       # 다른 창이 고르지 않고 먼저 승인했다
    elif ended == "declined":
        requests.decline(ident)
    else:
        now += timedelta(days=7)
    closed = requests.get(ident, picked=picked, now=now)
    assert closed["state"] == ended and closed["after"]["chat"]["permission"] == "ask"
    assert "choices" not in closed and "asked_mark" not in closed
    with pytest.raises(requests.RequestError, match="no longer pending"):
        requests.approve(ident, card["mark"], picked=picked, now=now)


@pytest.mark.parametrize("team", [False, True])
def test_only_time_is_selectable_outside_chat(client, team):
    owner = {}
    if team:
        atomic_io.write_json(storage.structures_dir() / "crew.json", {
            "meta": {"id": "crew", "name": "Review crew", "status": "testing"},
            "graph": {"nodes": [{"id": "lead", "kind": "agent", "agent_ref": "claude", "role_prompt": "Review.",
                                 "transport": "headless"}], "edges": [], "final_output": "lead"},
            "policy": {"max_total_calls": 4},
        })
        owner = {"agentId": None, "teamId": "crew"}
    ident = create(runsIn="report", permission=None, **owner)
    url = f"{URL}/{ident}"
    headers = _human_headers(client.app.state.api_auth)
    card = client.get(url, headers=headers, params={"runtime_seconds": 900}).json()
    assert card["choices"] == {"runtime_seconds": TIMES}
    assert client.get(url, headers=headers, params={"permission": "plan"}).status_code == 422
    body = {"seen": card["mark"], "set": {"permission": "plan", "runtime_seconds": 900}}
    assert client.post(url + "/approve", headers=headers, json=body).status_code == 422
    assert files() == [None] * 3
    result = client.post(url + "/approve", headers=headers, json={"seen": card["mark"], "set": {"runtime_seconds": 900}})
    assert result.status_code == 200
    assert authoring.agent_view(store.definition("morning"), status_state={}) == card["after"]


@pytest.mark.parametrize("cut", ["definition", "history"])
def test_card_recovers_choices_only_if_the_definition_was_written(root, monkeypatch, cut):
    ident = create(permission="ask", limits={"runtimeSeconds": 7200, "runtime_seconds": 1800})
    path = root / "config" / "setup-requests" / f"{ident}.json"
    original = requests.get(ident)
    picked = {"permission": "edits", "runtime_seconds": 14400}
    card = requests.get(ident, picked=picked)
    assert card["after"]["limits"]["runtime_seconds"] == 14400
    write = atomic_io.write_json
    events = store.path("state", "morning", "events.json")
    stop = store.path("definition", "morning") if cut == "definition" else events

    def interrupt(file, data, **kwargs):
        if file == stop:
            raise OSError("interrupted")
        return write(file, data, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(atomic_io, "write_json", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            requests.approve(ident, card["mark"], picked=picked)
    row = store.read(path)
    assert row["state"] == "pending" and row["picked"] == picked
    if cut == "definition":
        assert requests.get(ident) == original and store.read(path) == row
        retry = requests.get(ident, picked={"runtime_seconds": 900})
        assert retry["after"]["chat"]["permission"] == "ask" and retry["asked_mark"] == original["mark"]
        assert files() == [None] * 3
        recovered = requests.approve(ident, original["mark"])
        assert "picked" not in store.read(path)
        expected = original
    else:
        recovered = requests.get(ident)
        assert store.read(path)["picked"] == picked
        expected = card
    assert recovered["state"] == "applied" and recovered["mark"] == expected["mark"]
    assert "asked_review" not in store.read(path)
    assert recovered["after"] == expected["after"] == authoring.agent_view(store.definition("morning"), status_state={})
    [event] = store.read(events)
    assert event["approved_by"] == "human"
    if cut == "definition":
        assert "picked" not in event
    else:
        assert event["picked"] == sorted(picked)


def test_card_rejects_damaged_stored_choices(root):
    ident = create()
    path = root / "config" / "setup-requests" / f"{ident}.json"
    row = store.read(path)
    assert "picked" not in row
    for picked in (None, {}, {"permission": "full"}, {"runtime_seconds": True}, {"name": "Other"}):
        atomic_io.write_json(path, {**row, "picked": picked})
        with pytest.raises(requests.RequestError, match="cannot be read"):
            requests.get(ident)


@pytest.mark.parametrize("picked", [None, {"permission": "edits", "runtime_seconds": 900}])
def test_only_a_local_human_can_decide_even_with_policy_off(client, monkeypatch, picked):
    assert approval_policy.load()["mode"] == "none"
    ident = create()
    path = f"{URL}/{ident}"
    owner = _human_headers(client.app.state.api_auth)
    seen = requests.get(ident, picked=picked)["mark"]
    token = {"Authorization": "Bearer " + TEST_API_TOKEN}
    connection = {connection_keys.HEADER: engine_connection()}
    tail = {"Tailscale-User-Login": "me@example.test", "X-Forwarded-For": "100.64.1.2"}
    device = ingress.Device("laptop-key", "dev_laptop", "Laptop", lambda: True)
    remote = TestClient(own_computers._Asked(client.app, device), client=("127.0.0.1", 50001))
    preview = client.get(path, headers=owner, params=picked)
    assert preview.status_code == 200 and preview.json()["mark"] == seen
    assert remote.get(URL).status_code == 403 and remote.get(path).status_code == 403
    for decision in ("approve", "decline"):
        target, body = f"{path}/{decision}", {"seen": seen}
        if picked and decision == "approve":
            body["set"] = picked
        route = ("POST", URL + "/{id}/" + decision)
        assert route_capabilities.ROUTE_CAPABILITIES[route] == route_capabilities.HOST
        assert not route_capabilities.device_route_allowed(route)
        assert not route_capabilities.account_route_allowed(route, "editor")
        for headers in (token, {**owner, **token}, tail):
            denied = client.post(target, headers=headers, json=body)
            assert denied.status_code == 403 and denied.json()["needs"] == "session"
        assert client.post(target, headers=connection, json=body).status_code == 403
        assert remote.post(target, json=body).status_code == 403
        assert client.post(target, headers={**owner, **tail}, json=body).status_code == 403
        # 계정 확인 뒤의 자격만 주입한다. 앱의 실제 라우트 등급과 세션 검사까지 지난다.
        for auth in ({"kind": "account", "access_role": "editor", "user_id": "guest"},
                     {"kind": "session", "session": "test", "remote": True},
                     {"kind": "session", "session": "test", "tailnet": "me@example.test"}):
            with monkeypatch.context() as patch:
                patch.setattr(client.app.state.api_auth, "credentials", lambda *args, **kw: auth)
                assert client.post(target, json=body).status_code == 403
        assert requests.get(ident)["state"] == "pending" and files() == [None] * 3


def test_busy_after_refresh_does_not_write_the_review(root):
    existing()
    ident = ask()
    agent_authoring.update_routine("morning", {"name": "Changed"}, by="other", now=NOW)
    refreshed = requests.get(ident)
    path = root / "config" / "setup-requests" / f"{ident}.json"
    snapshot = [path.read_bytes(), *files()]
    with filelock.exclusive(store.path("state", "morning", "run.lock")):
        with pytest.raises(requests.RequestError) as error:
            requests.approve(ident, refreshed["mark"])
    assert error.value.status == 409 and [path.read_bytes(), *files()] == snapshot


def test_unreadable_target_is_a_conflict_and_can_still_be_declined():
    existing()
    ident = ask()
    mark = requests.get(ident)["mark"]
    atomic_io.write_text(store.path("definition", "morning"), "{")
    snapshot = files()
    card = requests.get(ident)
    assert card["problem"] and not card["mark"]
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, mark)
    assert error.value.status == 409 and files() == snapshot
    assert requests.decline(ident)["state"] == "declined"


def test_two_simultaneous_approvals_commit_one_change():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ident = create()
    mark = requests.get(ident)["mark"]
    ready = Barrier(2)

    def decide():
        ready.wait(timeout=10)
        try:
            return requests.approve(ident, mark)["state"]
        except requests.RequestError as exc:
            return exc.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions = [pool.submit(decide) for _ in range(2)]
        assert {call.result(timeout=20) for call in decisions} == {"applied", 409}
    [event] = store.read(store.path("state", "morning", "events.json"))
    assert event["request_id"] == ident


def test_team_permission_is_rechecked_when_the_leads_ceiling_changes():
    saved_team("crew", "Review crew")
    path = storage.structures_dir() / "crew.json"
    team = store.read(path)
    atomic_io.write_json(path, {**team, "policy": {"permission": "full"}})
    ident = create(agentId=None, teamId="crew")
    card = requests.get(ident)
    assert card["after"]["owner"] == {"team_id": "crew"}
    atomic_io.write_json(path, {**team, "policy": {"permission": "edits"}})
    with pytest.raises(requests.RequestError, match="may not run") as error:
        requests.approve(ident, card["mark"])
    assert error.value.status == 409 and files() == [None] * 3


@pytest.mark.parametrize("by,name", [("squad--crew", "Review crew"), ("basic:hub-claude-2", "Claude Code (claude-2)"), ("deleted-agent", None)])
def test_a_request_names_the_agent_that_asked(root, by, name):
    """승인하는 사람이 읽는 이름이다. 팀 리드와 둘째 계정은 그 id 로 로스터에 없다."""
    saved_team("crew", "Review crew")
    account("claude-2", root)
    ident = requests.ask_create({**BASE, **PATCH}, origin=ORIGIN, by=by, turn_on=True)
    [listed] = requests.list_requests()
    card = requests.get(ident)
    assert (listed["by"], listed.get("by_name"), card.get("by_name")) == (by, name, name)
    assert approve(ident)["state"] == "applied"


def test_turn_on_is_bound_even_if_the_routine_would_stay_on(root):
    existing()
    ident = ask({"name": "Better name"}, turn_on=False)
    card = requests.get(ident)
    path = root / "config" / "setup-requests" / f"{ident}.json"
    atomic_io.write_json(path, {**store.read(path), "turn_on": True})
    assert requests.get(ident)["after"] == card["after"]
    snapshot = files()
    with pytest.raises(requests.RequestError) as error:
        requests.approve(ident, card["mark"])
    assert error.value.status == 409 and files() == snapshot


@pytest.mark.parametrize("picked", [None, {"permission": "edits", "runtime_seconds": 900}])
def test_recheck_runs_inside_locks_and_writes_nothing_on_refusal(root, picked):
    existing()
    ident = ask({"permission": "auto", "limits": {"runtimeSeconds": 14400}})
    card = requests.get(ident, picked=picked)
    path = root / "config" / "setup-requests" / f"{ident}.json"
    snapshot = [path.read_bytes(), *files()]
    held = []

    def refuse_approve():
        # 정의 잠금과 대상 run.lock 둘 다 쥔 상태에서 첫 쓰기 직전에 불린다.
        for lock_path in (storage.root() / "config/hermes-import.lock", store.path("state", "morning", "run.lock")):
            with pytest.raises(TimeoutError):
                with filelock.exclusive(lock_path, timeout=0):
                    pass
        held.append("approve")
        raise PermissionError("withdrawn")

    with pytest.raises(PermissionError, match="withdrawn"):
        requests.approve(ident, card["mark"], picked=picked, recheck=refuse_approve)
    assert held == ["approve"] and [path.read_bytes(), *files()] == snapshot
    assert requests.get(ident)["state"] == "pending"

    def refuse_decline():
        with pytest.raises(TimeoutError):
            with filelock.exclusive(storage.root() / "config/hermes-import.lock", timeout=0):
                pass
        held.append("decline")
        raise PermissionError("withdrawn")

    with pytest.raises(PermissionError, match="withdrawn"):
        requests.decline(ident, recheck=refuse_decline)
    assert held == ["approve", "decline"] and [path.read_bytes(), *files()] == snapshot
    assert requests.get(ident)["state"] == "pending"


def test_a_routine_shows_one_time_limit_here_there_and_in_its_request():
    """다른 컴퓨터의 카드만 시간 제한을 늘 1시간으로 보였다. 사람은 그 글을 읽고 켠다."""
    node = shutil.which("node")
    if node is None:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다")
    agent_authoring.create_routine({**BASE, "limits": {"runtimeSeconds": 14400}}, by="codex", origin=ORIGIN, now=NOW)
    here = authoring.agent_view(store.definition("morning"))
    there = away_cards._shown_routine("morning")["routine"]
    asked = away_cards._shown_setup_request(ask({}), None)["request"]["after"]
    script = """
    import { readFileSync } from 'node:fs'
    import { agentRoutineRows } from './frontend/src/lib/routinesCopy.js'
    import { chatRoutine, chatSetup } from './frontend/src/lib/chatRoutine.js'
    const [here, there, asked] = agentRoutineRows(JSON.parse(readFileSync(0, 'utf8')))
    const card = (row) => chatRoutine(row).facts.find((fact) => fact.title === 'Time limit').text
    const request = chatSetup(null, asked, [], {}, null).fields.find((field) => field.key === 'time_limit').after
    console.log(JSON.stringify([card(here), card(there), request]))
    """
    shown = subprocess.run([node, "--input-type=module", "-e", script], cwd=REPO_ROOT, env=clean_env(),
                           input=json.dumps([here, there, asked]), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert shown.returncode == 0, shown.stderr
    assert json.loads(shown.stdout) == ["4 hours"] * 3

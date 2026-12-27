"""schema 2 원장은 검증·가림·호환을 지키고 구독자 때문에 실행을 기다리지 않는다."""
import hashlib
import json
import queue
import threading
import time
import uuid
from datetime import datetime, timezone

import pytest

from backend import audit, atomic_io, tracking_kinds as kinds


@pytest.fixture(autouse=True)
def _drain():
    assert audit.flush()
    audit._failures.clear()
    yield
    assert audit.flush()


def emit(root, kind="usage.sample", summary="", **kwargs):
    options = {"policy": {"mode": "none"}, "data_root": root, "task_id": "run:run-1", "agent_id": "worker",
               "session_id": "run:run-1/node", "turn": 1}
    options.update(kwargs)
    return audit.emit(kind, summary, **options)


def raw_rows(root):
    assert audit.flush()
    return [json.loads(line) for path in (root / "audit").glob("*.jsonl")
            for line in path.read_bytes().splitlines()]


def test_schema2_preserves_legacy_kind_and_enriches_one_row(tmp_path):
    row = audit.emit("node_start", "Node started", policy={"mode": "none"}, data_root=tmp_path,
                     run_id="run-1", node="worker#2", iteration=3, agent="worker", agent_id="worker",
                     payload={"span_id": "turn:run:run-1/worker_2:3", "parent_span_id": "session:run:run-1/worker_2"})
    assert row["kind"] == "node_start" and row["schema"] == 2
    assert row["task_id"] == "run:run-1" and row["session_id"] == "run:run-1/worker_2" and row["turn"] == 3
    assert row["agent"] == row["agent_id"] == "worker" and row["source"] == "runner"
    assert row["confidence"] == "exact"
    uid = uuid.UUID(row["event_id"][4:])
    assert uid.version == 7 and uid.variant == uuid.RFC_4122
    assert abs((uid.int >> 80) - int(datetime.fromisoformat(row["ts"].replace("Z", "+00:00")).timestamp() * 1000)) < 1000
    row["payload"]["span_id"] = "caller-mutation"
    saved = raw_rows(tmp_path)
    assert len(saved) == 1 and saved[0]["payload"]["span_id"] == "turn:run:run-1/worker_2:3"
    assert b"\r\n" not in next((tmp_path / "audit").glob("*.jsonl")).read_bytes()


def test_rfc_uuid7_is_unique_ordered_and_has_correct_timestamp(monkeypatch):
    monkeypatch.setattr(audit, "_uuid_millis", -1)
    monkeypatch.setattr(audit, "_uuid_random", 0)
    stamp = datetime(2026, 10, 22, 12, 34, 56, 789000, tzinfo=timezone.utc)
    values = [audit._uuid7(stamp) for _ in range(100)]
    assert values == sorted(values) and len(set(values)) == 100
    for value in values:
        uid = uuid.UUID(value[4:])
        assert uid.version == 7 and uid.variant == uuid.RFC_4122
        assert uid.int >> 80 == int(stamp.timestamp() * 1000)


def test_legacy_record_contract_and_inline_model_attribution_are_preserved(tmp_path):
    legacy = audit.record("tool", "legacy", data_root=tmp_path, policy={"mode": "none"}, agent="model-x")
    tracked = audit.emit("node_end", "inline model", policy={"mode": "none"}, data_root=tmp_path,
                         run_id="run-1", node="node", iteration=1, agent="model-x")
    assert "schema" not in legacy and "event_id" not in legacy and legacy["agent"] == "model-x"
    assert tracked["agent"] == "model-x" and "agent_id" not in tracked
    assert "agent_id" not in kinds.normalize(tracked, filename="2026-10-22.jsonl", offset=0)
    assert len(raw_rows(tmp_path)) == 2


@pytest.mark.parametrize("schema2", [False, True])
@pytest.mark.parametrize("query,expected", [
    ("task_started", {"task_started"}),
    ("task_auto_started", {"task_auto_started"}),
    ("task.started", {"task_started", "task_auto_started", "task.started"}),
    ("task", {"task_started", "task_auto_started", "task.started", "task.created"}),
    (" task_started, task.created ", {"task_started", "task.created"}),
])
def test_audit_legacy_kind_filters_are_exact_but_canonical_and_group_filters_expand(tmp_path, schema2, query, expected):
    writer = audit.emit if schema2 else audit.record
    for kind in ("task_started", "task_auto_started", "task.started", "task.created"):
        row = writer(kind, kind, data_root=tmp_path, policy={"mode": "none"}, task_id="task-audit")
        if schema2:
            assert row["schema"] == 2
    assert audit.flush()
    assert {row["kind"] for row in audit.read(data_root=tmp_path, kind=query)} == expected


def test_valid_unicode_and_space_node_ids_do_not_lose_legacy_events(tmp_path):
    segment = "분석 담당(α)😀"
    row = audit.emit("node_start", "started", policy={"mode": "none"}, data_root=tmp_path,
                     run_id="run-1", node=segment, iteration=1,
                     ref=f"run:run-1/{segment}#1", payload={"span_id": f"turn:run:run-1/{segment}:1",
                     "parent_span_id": f"session:run:run-1/{segment}"})
    assert row["session_id"] == f"run:run-1/{segment}"
    assert row["payload"]["span_id"] == f"turn:run:run-1/{segment}:1"
    assert len(raw_rows(tmp_path)) == 1


def test_long_valid_legacy_node_falls_back_to_exactly_one_original_row(tmp_path):
    segment = "분석 담당" * 40
    row = audit.emit("node_start", "legacy start", data_root=tmp_path, policy={"mode": "none"},
                     run_id="run-1", node=segment, iteration=1, agent="worker", agent_id="worker",
                     task_id="run:run-1", session_id=f"run:run-1/{segment}",
                     payload={"span_id": f"turn:run:run-1/{segment}:1"})
    assert row["kind"] == "node_start" and row["node"] == segment
    assert row["agent"] == "worker" and row["task_id"] == "run:run-1"
    assert "schema" not in row and "session_id" not in row and "payload" not in row
    assert raw_rows(tmp_path) == [row]


def test_rejected_new_metadata_cannot_leak_through_trusted_legacy_fallback(tmp_path):
    row = audit.emit("node_end", "legacy end", data_root=tmp_path, policy={"mode": "none"}, run_id="run-1",
                     node="node", iteration=1, agent="worker", source="runner", peer_agent_id="password=never-print",
                     project_key="token=never-print", payload={"prompt": "private-prompt-never-print"})
    assert row["kind"] == "node_end" and "schema" not in row
    assert "never-print" not in json.dumps(row)
    assert not {"peer_agent_id", "project_key", "payload"} & row.keys()
    assert raw_rows(tmp_path) == [row]


def test_self_report_and_canonical_kinds_cannot_use_legacy_fallback(tmp_path):
    assert emit(tmp_path, "node_start", source="self_report", payload={"prompt": "private"}) == {}
    assert emit(tmp_path, "turn.started", payload={"prompt": "private"}) == {}
    assert raw_rows(tmp_path) == []


@pytest.mark.parametrize("options", [
    {"agent_id": "../outside"}, {"agent_id": "a" * 33}, {"peer_agent_id": "bad/id"},
    {"task_id": "task:../../outside"}, {"task_id": "x" * 81}, {"task_id": ""},
    {"session_id": "run:run-1/../node"}, {"session_id": "run:run-1"}, {"session_id": "chat:a\\b"},
    {"turn": 0}, {"turn": True}, {"turn": 1.5}, {"source": "unknown"}, {"confidence": "certain"}, {"late": "true"},
    {"ref": "git:1234567890abcdef@not-a-sha"}, {"ref": "pr:github.com/owner/repo#0"},
    {"ref": "run:run-1/node#0"}, {"ref": "call:run-1/zero"}, {"ref": "call:run-1/-1"}, {"ref": "memory:../../private"},
    {"project_key": "x\nprivate"}, {"project_key": "x" * 513},
    {"payload": {"body": "private text"}}, {"payload": {"prompt": "private prompt"}},
    {"payload": {"span_id": "bad\nspan"}}, {"payload": {"span_id": "x" * 513}},
    {"payload": {"parent_span_id": "C:\\private"}}, {"payload": {"started_at": "2026-10-22"}},
    {"payload": {"started_at": "2026-10-22T12:34:00+09:00"}},
    {"payload": {"seconds": -1}}, {"payload": {"seconds": True}}, {"payload": {"seconds": float("nan")}},
    {"payload": {"seconds": float("inf")}}, {"payload": {"status": {"password": "private"}}},
    {"payload": {"error_kind": 1}}, {"payload": {"tokens_total": object()}},
    {"payload": {"tokens_total": -1}}, {"payload": {"tokens_total": True}},
    {"payload": {"cost_usd": -1}}, {"payload": {"tokens_in": "unknown"}},
])
def test_invalid_fields_drop_only_tracking_event_and_do_not_leak(tmp_path, caplog, options):
    assert emit(tmp_path, **options) == {}
    assert raw_rows(tmp_path) == []
    assert "private" not in caplog.text


@pytest.mark.parametrize("ref", [
    "run:run-1", "run:run-1/worker_0#1", "call:run-1/0", "call:run-1/1", "call:run-1/2", "task:task_" + "a" * 32,
    "term:abcdef123456", "memory:mem_" + "a" * 32,
    "cp:0123456789abcdef@" + "a" * 40, "git:0123456789abcdef@" + "b" * 64,
    "pr:github.com/owner/repo#12", "review:github.com/owner/repo#12/34",
    "check:github.com/owner/repo@" + "a" * 40 + "/56",
])
def test_valid_ref_grammars_round_trip(tmp_path, ref):
    assert emit(tmp_path, ref=ref)["ref"] == ref


def test_new_session_kinds_need_known_agent_context_but_legacy_aliases_do_not(tmp_path):
    assert emit(tmp_path, "session.started", agent_id=None) == {}
    assert emit(tmp_path, "session.started", session_id=None) == {}
    assert emit(tmp_path, "turn.started", turn=None) == {}
    assert emit(tmp_path, "node_start", agent_id=None, session_id=None, turn=None)


@pytest.mark.parametrize("task_id", ["task_" + "a" * 32, "task-audit", "run:20261022-120000-abcd", "chat:session-a", "term:abc123"])
def test_existing_and_implicit_task_ids_remain_usable(tmp_path, task_id):
    assert emit(tmp_path, task_id=task_id)["task_id"] == task_id


def test_trusted_sha_ref_and_span_survive_but_self_report_is_redacted(tmp_path):
    sha = "a1" * 20
    span = "b2" * 20
    ref = "cp:0123456789abcdef@" + sha
    payload = {"head_sha": sha, "repo_key": "abababababababab", "span_id": span,
               "started_at": "2026-10-22T10:00:00.000Z", "seconds": 1.25, "status": "ok", "error_kind": None}
    trusted = emit(tmp_path, "checkpoint.created", sha, ref=ref, source="checkpoint", payload=payload)
    assert trusted["ref"] == ref and trusted["payload"]["head_sha"] == sha and trusted["payload"]["span_id"] == span
    assert sha not in trusted["summary"]
    claimed = emit(tmp_path, "checkpoint.created", sha, ref=ref, source="self_report", confidence="exact", payload=payload)
    assert claimed["confidence"] == "claimed"
    assert sha not in json.dumps(claimed) and span not in json.dumps(claimed)


def test_sha_and_dedupe_validation_prevents_free_text_exemptions(tmp_path):
    assert emit(tmp_path, "checkpoint.created", payload={"head_sha": "password=hidden"}) == {}
    assert emit(tmp_path, "git.commit", payload={"commits": ["a" * 40] * 21}) == {}
    assert emit(tmp_path, "pr.opened", payload={"dedupe": "not-a-ref@0123456789ab"}) == {}
    value = "check:github.com/o/r@" + "c" * 40 + "/1@0123456789ab"
    row = emit(tmp_path, "ci.result", source="github", payload={"dedupe": value, "head_sha": "c" * 40})
    assert row["payload"]["dedupe"] == value
    row = emit(tmp_path, "ci.result", source="self_report", payload={"dedupe": value, "head_sha": "c" * 40})
    assert "c" * 40 not in json.dumps(row)
    assert emit(tmp_path, "checkpoint.created", payload={"repo_key": "../private"}) == {}
    assert emit(tmp_path, "task.created", payload={"parent_task_id": "../private"}) == {}


def test_validated_agent_and_peer_ids_receive_no_self_report_exemption(tmp_path):
    ident = "a" * 32
    trusted = emit(tmp_path, "review.posted", agent_id=ident, peer_agent_id=ident)
    assert trusted["agent_id"] == trusted["peer_agent_id"] == ident
    claimed = emit(tmp_path, "review.posted", agent_id=ident, peer_agent_id=ident, source="self_report")
    assert ident not in json.dumps(claimed) and claimed["confidence"] == "claimed"


def test_free_text_redaction_paths_keys_actor_and_byte_cap(tmp_path):
    workspace = tmp_path / "repo with spaces"
    secret = "sk-fixture123456789012345678901234"
    row = emit(tmp_path, "turn.completed", secret + " " + str(workspace / "file.py"), workspace=workspace,
               actor={"type": "system", "id": "Bearer fixture-auth"}, project_key=str(workspace / "file.py"),
               detail="password=hidden " + secret,
               payload={"reason": "Bearer private-bearer " + str(workspace / "file.py"), "status": "ok"})
    text = json.dumps(row, ensure_ascii=False)
    assert all(value not in text for value in (secret, "fixture-auth", "hidden", "private-bearer", str(workspace)))
    assert "<workspace>" in text
    row = emit(tmp_path, "turn.completed", payload={"status": "ok", "reason": "한" * 2000})
    assert row["payload"] == {"status": "ok"} and row["payload_truncated"] is True
    assert len(json.dumps(row["payload"], ensure_ascii=False).encode("utf-8")) <= 4096
    row = emit(tmp_path, "checkpoint.created", payload={"excluded": {"password": "never-record", str(workspace): "reason"}})
    assert "never-record" not in json.dumps(row) and str(workspace) not in json.dumps(row)


@pytest.mark.parametrize("key", ["client_secret", "oauth_access_token", "authorization_header", "nested_api_key"])
def test_nested_sensitive_key_variants_are_redacted_before_persistence(tmp_path, key):
    row = emit(tmp_path, "checkpoint.created", payload={"excluded": {"metadata": {key: "fixturelowercasecredentialvalue"}}})
    assert row["payload"]["excluded"]["metadata"][key] == "<redacted>"
    assert all("fixturelowercasecredentialvalue" not in json.dumps(saved) for saved in raw_rows(tmp_path))


@pytest.mark.parametrize("value", [
    pytest.param("C:/fixture-private/repository", id="windows-absolute"),
    pytest.param("/srv/fixture-private/repository", id="posix-absolute"),
    pytest.param("Bearer fixturebearercredentialvalue", id="bearer-header"),
    pytest.param("turn:run:run-1/Bearer fixturebearercredentialvalue:1", id="embedded-bearer"),
    pytest.param("turn:run:run-1/password=fixturelowercasecredentialvalue:1", id="embedded-password"),
    pytest.param("task:task_ghp_" + "fixturelowercasecredentialvalue", id="embedded-token"),
    pytest.param("usage:sk-fixturelowercasecredentialvalue:1", id="token-run-id"),
])
def test_span_ids_cannot_bypass_path_or_secret_redaction(tmp_path, value):
    assert emit(tmp_path, payload={"span_id": value}) == {}
    assert raw_rows(tmp_path) == []
    legacy = emit(tmp_path, "node_start", payload={"span_id": value})
    assert legacy and "schema" not in legacy and "payload" not in legacy
    assert raw_rows(tmp_path) == [legacy]


@pytest.mark.parametrize("value", [
    "opaque-id-1", "a1" * 20, "task:run:run-1", "task:task_" + "a" * 32,
    "session:run:run-1/분석 담당(α)😀", "session:chat:session-1", "session:term:abc123",
    "turn:run:run-1/분석 담당(α)😀:1", "turn:chat:session-1:2:run-1", "turn:term:abc123:3",
    "turn:chat:session-1:2:123", "tool:run-1:4", "usage:run-1:5", "run:run-1",
])
def test_safe_opaque_and_structured_span_ids_round_trip(tmp_path, value):
    row = emit(tmp_path, payload={"span_id": value})
    assert row["payload"]["span_id"] == value


def test_legacy_normalization_ids_offsets_aliases_and_unknowns_are_stable():
    row = {"ts": "2026-10-22T12:00:00.000Z", "kind": "node_start", "agent": "worker",
           "run_id": "run-1", "node": "worker#2", "iteration": 2}
    offset = len('한글 prefix\n'.encode("utf-8"))
    result = kinds.normalize(row, filename="2026-10-22.jsonl", offset=offset)
    expected = "evt_l_" + hashlib.sha256(f"2026-10-22.jsonl:{offset}".encode()).hexdigest()[:24]
    assert result["event_id"] == expected and result["source"] == "legacy" and result["schema"] == 1
    assert result["kind"] == "turn.started" and result["raw_kind"] == "node_start" and result["agent_id"] == "worker"
    assert result["session_id"] == "run:run-1/worker_2" and result["task_id"] == "run:run-1" and result["turn"] == 2
    assert result == kinds.normalize(row, filename="2026-10-22.jsonl", offset=offset)
    assert expected != kinds.normalize(row, filename="2026-10-22.jsonl", offset=offset + 1)["event_id"]
    assert "event_id" not in row and row["kind"] == "node_start"
    unknown = kinds.normalize({"kind": "future.event", "extra": 1, "session_id": []}, filename="x", offset=1)
    assert unknown["kind"] == unknown["raw_kind"] == "future.event" and unknown["extra"] == 1


@pytest.mark.parametrize("raw", [None, "", [], {}, 123, True])
def test_malformed_raw_kind_falls_back_to_valid_kind(raw):
    original = {"ts": "2026-10-22T12:00:00.000Z", "kind": "tool", "raw_kind": raw}
    row = kinds.normalize(original, filename="2026-10-22.jsonl", offset=0)
    assert row["raw_kind"] == "tool" and row["kind"] == "tool.call"
    assert original["raw_kind"] == raw


def test_activity_defaults_and_agent_kind_filters_keep_old_surface(tmp_path):
    audit.record("login", "admin", data_root=tmp_path, policy={"mode": "none"})
    emit(tmp_path, "node_start", "old kind", agent="old-agent", agent_id="worker")
    emit(tmp_path, "turn.started", "new turn")
    emit(tmp_path, "session.started", "new session")
    emit(tmp_path, "usage.sample", "new usage")
    emit(tmp_path, "memory.saved", "memory")
    visible = {row["summary"] for row in audit.read(data_root=tmp_path)}
    assert visible == {"admin", "old kind", "memory"}
    assert {row["summary"] for row in audit.read(data_root=tmp_path, kind="node_start")} == {"old kind"}
    assert len(audit.read(data_root=tmp_path, kind="turn.started")) == 2
    assert len(audit.read(data_root=tmp_path, kind="usage", agent="worker")) == 1
    assert len(audit.read(data_root=tmp_path, kind="node_start", agent="old-agent")) == 1
    assert len(audit.read(data_root=tmp_path, kind="node_start", agent_id="worker")) == 1


def test_registered_project_kinds_and_family_filter_are_single_source():
    expected = {"review.requested", "review.verdict", "gate.evaluated", "gate.merged", "gate.paused", "gate.resumed",
                "commit.created", "commit.refused", "loop.paused", "loop.resumed", "autonomy.stage_changed", "autonomy.killed",
                "feedback.scored", "message.sent", "message.delivered", "message.read", "watch.started", "watch.ended"}
    assert expected <= kinds.KINDS and all(kinds.is_work(kind) for kind in expected)
    assert kinds.matches("task_auto_started", "usage,task") and kinds.matches("node_end", "turn.completed")
    assert kinds.matches("future.event", "future.event") and not kinds.is_work("future.event")
    assert "login" in kinds.MANAGEMENT_KINDS and not kinds.is_work("login")
    assert all("body" not in kinds.PAYLOAD_KEYS[kind] and "prompt" not in kinds.PAYLOAD_KEYS[kind] for kind in expected)


def test_slow_subscriber_queue_and_exception_do_not_block_writer_or_peers(tmp_path, monkeypatch, caplog):
    entered, release, healthy, warned = (threading.Event() for _ in range(4))
    seen = []
    original_warn = audit._warn_once

    def warn(error):
        original_warn(error)
        if error is RuntimeError:
            warned.set()

    monkeypatch.setattr(audit, "_warn_once", warn)

    def slow(path, row):
        entered.set()
        release.wait(5)

    def fail(path, row):
        raise RuntimeError("password=do-not-print-this")

    def receive(path, row):
        assert path.read_bytes()
        seen.append(row["summary"])
        row["summary"] = "subscriber mutation"
        if len(seen) == 3:
            healthy.set()

    stops = [audit.subscribe(slow, max_queue=1), audit.subscribe(fail), audit.subscribe(receive)]
    try:
        assert emit(tmp_path, summary="first")
        assert entered.wait(2)
        started = time.monotonic()
        assert emit(tmp_path, summary="second") and emit(tmp_path, summary="third")
        assert audit.flush(timeout=.5) and time.monotonic() - started < 1
        assert healthy.wait(2) and warned.wait(2)
        assert seen == ["first", "second", "third"]
        assert caplog.text.count("Audit activity could not be recorded (RuntimeError)") == 1
        assert "do-not-print-this" not in caplog.text
        assert [row["summary"] for row in raw_rows(tmp_path)] == seen
    finally:
        for stop in stops:
            stop()
        release.set()


def test_failed_append_does_not_notify_subscriber(tmp_path, monkeypatch):
    called = threading.Event()
    stop = audit.subscribe(lambda path, row: called.set())

    def fail(*args):
        raise OSError("unavailable")

    monkeypatch.setattr(atomic_io, "append_jsonl", fail)
    try:
        assert emit(tmp_path)
        assert audit.flush()
        assert not called.is_set()
    finally:
        stop()


def test_queue_preparation_failure_is_best_effort_and_warns_once(tmp_path, monkeypatch, caplog):
    def fail(*args):
        raise queue.Full("password=never-print")

    monkeypatch.setattr(audit, "_enqueue", fail)
    for _ in range(3):
        assert emit(tmp_path) == {}
    assert caplog.text.count("Audit activity could not be recorded (Full)") == 1
    assert "never-print" not in caplog.text

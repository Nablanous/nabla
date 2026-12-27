"""파일 원장의 별칭·커서·보존·증분 투영은 실행 상태를 만들거나 원문을 고치지 않는다."""
import base64
import hashlib
import json
import subprocess
import sys
import zlib
from datetime import date, timedelta

import pytest

from backend import audit, tracking


DAY = date(2026, 10, 22)


@pytest.fixture(autouse=True)
def isolated_reader(monkeypatch):
    audit.flush()
    tracking._caches.clear()
    monkeypatch.setattr(tracking, "_today", lambda: DAY)
    yield
    audit.flush()
    tracking._caches.clear()


def append(root, rows, *, day=DAY, final_newline=True):
    path = root / "audit" / f"{day}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = b"\n".join(json.dumps(row, ensure_ascii=False).encode() for row in rows)
    if final_newline:
        data += b"\n"
    with path.open("ab") as stream:
        stream.write(data)
    return path


def event(ident, kind="tool.call", **fields):
    return {"ts": "2026-10-22T10:00:00.000Z", "kind": kind, "event_id": ident,
            "agent_id": "worker", "task_id": "task_a", "session_id": "run:r/node",
            "source": "runner", "payload": {}, **fields}


def ids(result):
    return [row["event_id"] for row in result["events"]]


def test_legacy_alias_ids_use_utf8_byte_positions_and_never_rewrite(tmp_path):
    first = {"ts": "2026-10-22T10:00:00.000Z", "kind": "node_start", "agent": "worker",
             "run_id": "r", "node": "node", "iteration": 2, "summary": "한글 앞줄"}
    second = {**first, "kind": "node_end", "summary": "다음 줄"}
    path = append(tmp_path, [first, second])
    original = path.read_bytes()
    rows = tracking.read(data_root=tmp_path)["events"]
    again = tracking.read(data_root=tmp_path)["events"]
    assert rows == again and path.read_bytes() == original
    start = next(row for row in rows if row["raw_kind"] == "node_start")
    end = next(row for row in rows if row["raw_kind"] == "node_end")
    offset = len(original.splitlines(keepends=True)[0])
    expected = hashlib.sha256(f"{path.name}:{offset}".encode()).hexdigest()[:24]
    assert start["kind"] == "turn.started" and end["kind"] == "turn.completed"
    assert end["event_id"] == "evt_l_" + expected
    assert end["agent_id"] == "worker" and end["session_id"] == "run:r/node"
    assert end["task_id"] == "run:r" and end["turn"] == 2 and end["source"] == "legacy"


def test_filters_alias_family_comma_source_peer_time_and_unknown_kinds(tmp_path):
    append(tmp_path, [
        event("old", "node_start", ts="2026-10-21T10:00:00.000Z"),
        event("turn", "turn.completed", turn=1),
        event("usage", "usage.sample", agent_id="other", payload={"tokens_total": 5}),
        event("review", "review.posted", peer_agent_id="reviewer", source="github"),
        event("unknown", "future.new_kind", payload={"custom": "kept"}),
        event("login", "login"),
    ])
    assert set(ids(tracking.read(data_root=tmp_path))) == {"old", "turn", "usage", "review", "unknown"}
    assert ids(tracking.read(data_root=tmp_path, kind="node_end")) == ["turn"]
    assert set(ids(tracking.read(data_root=tmp_path, kind="turn,usage"))) == {"old", "turn", "usage"}
    assert ids(tracking.read(data_root=tmp_path, peer_agent_id="reviewer", source="github")) == ["review"]
    assert ids(tracking.read(data_root=tmp_path, agent_id="other", task="task_a", session="run:r/node")) == ["usage"]
    assert ids(tracking.read(data_root=tmp_path, until="2026-10-21")) == ["old"]
    assert "old" not in ids(tracking.read(data_root=tmp_path, since="2026-10-22"))
    assert tracking.read(data_root=tmp_path, kind="future")["events"][0]["payload"] == {"custom": "kept"}
    assert "unknown" not in ids(tracking.read(data_root=tmp_path, kind="work"))
    for arguments in ({"since": "invalid"}, {"since": "2026-10-23", "until": "2026-10-22"}, {"limit": True}):
        with pytest.raises(ValueError, match="Invalid event"):
            tracking.read(data_root=tmp_path, **arguments)


def test_latest_is_bounded_but_cursor_follows_physical_appends_not_timestamp(tmp_path):
    append(tmp_path, [event(f"event{i:04d}") for i in range(510)])
    initial = tracking.read(data_root=tmp_path, limit=9999)
    assert len(initial["events"]) == 500 and ids(initial)[0] == "event0509"
    assert tracking.read(data_root=tmp_path, after=initial["next"])["events"] == []
    # 작게 정렬되는 UUID·과거 시각도 새로 덧붙였으면 보여야 한다.
    append(tmp_path, [event("aaa", ts="2026-10-20T01:00:00.000Z"), event("000")])
    tracking._caches.clear()  # 커서는 다른 프로세스의 캐시에도 그대로 적용된다.
    follow = tracking.read(data_root=tmp_path, after=initial["next"], limit=1)
    assert ids(follow) == ["aaa"]
    follow = tracking.read(data_root=tmp_path, after=follow["next"], limit=1)
    assert ids(follow) == ["000"]
    assert ids(tracking.read(data_root=tmp_path, after=follow["next"])) == []


def test_forward_pages_do_not_lose_other_files_or_filtered_rows(tmp_path):
    yesterday = DAY - timedelta(days=1)
    append(tmp_path, [event("yesterday")], day=yesterday)
    append(tmp_path, [event("today")])
    before = tracking.read(data_root=tmp_path)
    append(tmp_path, [event("skip", agent_id="other"), event("late")], day=yesterday)
    append(tmp_path, [event("next1"), event("next2")])
    seen, cursor = [], before["next"]
    for _ in range(4):
        page = tracking.read(data_root=tmp_path, agent_id="worker", after=cursor, limit=1)
        seen.extend(ids(page))
        cursor = page["next"]
    assert seen == ["late", "next1", "next2"]


def test_partial_final_line_external_process_and_warm_tail_only(tmp_path, monkeypatch):
    path = append(tmp_path, [event("first")])
    tail = tracking._tail
    calls = []

    def counted(state, size):
        calls.append(state.position)
        return tail(state, size)

    monkeypatch.setattr(tracking, "_tail", counted)
    initial = tracking.read(data_root=tmp_path)
    assert len(calls) == 1
    tracking.projection(data_root=tmp_path)
    tracking.read(data_root=tmp_path)
    assert len(calls) == 2  # 조회 보존 창과 기본 30일 투영의 캐시는 서로 독립이다.
    before_partial = path.stat().st_size
    raw = json.dumps(event("child", summary="다른 프로세스")).encode()
    with path.open("ab") as stream:
        stream.write(raw[:len(raw) // 2])
    partial = tracking.read(data_root=tmp_path, after=initial["next"])
    assert ids(partial) == []
    ledger = next(iter(tracking._caches.values()))
    assert ledger.files[path.name].position == before_partial
    script = "import pathlib,sys; p=pathlib.Path(sys.argv[1]); p.open('ab').write(sys.stdin.buffer.read())"
    subprocess.run([sys.executable, "-c", script, str(path)], input=raw[len(raw) // 2:] + b"\n", check=True)
    follow = tracking.read(data_root=tmp_path, after=partial["next"])
    assert ids(follow) == ["child"]
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["events"] == 2


def test_truncate_regrow_replace_and_rollover_rebuild_projection(tmp_path, monkeypatch):
    path = append(tmp_path, [event("old")])
    initial = tracking.read(data_root=tmp_path)
    # 같은 inode로 더 크게 다시 쓰는 경우도 경계 해시로 감지한다.
    path.write_bytes(json.dumps(event("rewritten", summary="x" * 200)).encode() + b"\n")
    rewritten = tracking.read(data_root=tmp_path, after=initial["next"])
    assert ids(rewritten) == ["rewritten"]
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["events"] == 1
    replacement = tmp_path / "replacement.jsonl"
    replacement.write_bytes(json.dumps(event("replacement")).encode() + b"\n")
    replacement.replace(path)
    replaced = tracking.read(data_root=tmp_path, after=rewritten["next"])
    assert ids(replaced) == ["replacement"]
    path.write_bytes(json.dumps(event("tiny")).encode() + b"\n")
    assert ids(tracking.read(data_root=tmp_path, after=replaced["next"])) == ["tiny"]
    cursor = tracking.read(data_root=tmp_path)["next"]
    tomorrow = DAY + timedelta(days=1)
    monkeypatch.setattr(tracking, "_today", lambda: tomorrow)
    append(tmp_path, [event("rollover", ts=f"{tomorrow}T00:00:00.000Z")], day=tomorrow)
    assert ids(tracking.read(data_root=tmp_path, after=cursor)) == ["rollover"]


def test_malformed_lines_unknown_rows_and_retention_window_are_read_only(tmp_path, monkeypatch):
    boundary = DAY - timedelta(days=90)
    expired = append(tmp_path, [event("expired")], day=boundary - timedelta(days=1))
    keep = append(tmp_path, [event("boundary", "future.kind")], day=boundary)
    path = append(tmp_path, [event("valid")])
    with path.open("ab") as stream:
        stream.write(b'{"broken":\n[]\n{"ts":"bad","kind":"tool"}\n')
        stream.write(json.dumps(event("bad-kind", kind=[])).encode() + b"\n")
        stream.write(json.dumps(event("bad-id", task_id=[])).encode() + b"\n")
        stream.write(b"[" * 2000 + b"]" * 2000 + b"\n")
        stream.write(b"x" * (tracking._MAX_LINE + 10) + b"\n")
    append(tmp_path, [event("after-bad")])
    other = tmp_path / "audit" / "notes.jsonl"
    other.write_bytes(json.dumps(event("notes")).encode() + b"\n")
    originals = {item: item.read_bytes() for item in (expired, keep, path, other)}
    assert set(ids(tracking.read(data_root=tmp_path))) == {"boundary", "valid", "after-bad"}
    assert all(item.read_bytes() == content for item, content in originals.items())
    monkeypatch.setattr(tracking, "_today", lambda: DAY + timedelta(days=1))
    assert "boundary" not in ids(tracking.read(data_root=tmp_path))
    assert "future.kind" not in tracking.projection(data_root=tmp_path)["agents"]["worker"]["kinds"]


@pytest.mark.parametrize("field", [
    "ts", "kind", "event_id", "agent_id", "peer_agent_id", "task_id", "session_id", "run_id", "node", "agent", "ref",
    "project_key", "source", "confidence",
])
@pytest.mark.parametrize("malformed", [[], {"unexpected": "object"}, True, 1, 1.5])
def test_wrong_correlation_json_types_never_hide_following_valid_row(tmp_path, field, malformed):
    append(tmp_path, [event("bad", **{field: malformed}), event("good")])
    assert ids(tracking.read(data_root=tmp_path)) == ["good"]
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["events"] == 1


@pytest.mark.parametrize("field,malformed", [
    ("turn", []), ("turn", {}), ("turn", True), ("turn", "1"), ("turn", 0), ("turn", 10**400),
    ("iteration", []), ("iteration", {}), ("iteration", True), ("iteration", "1"),
    ("schema", {}), ("schema", []), ("schema", True), ("schema", "2"),
    ("late", []), ("late", {}), ("late", 1), ("payload", []), ("payload", "not-object"),
])
def test_wrong_numeric_and_container_context_never_breaks_lookup(tmp_path, field, malformed):
    append(tmp_path, [event("bad", **{field: malformed}), event("good")])
    assert ids(tracking.read(data_root=tmp_path)) == ["good"]
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["events"] == 1


@pytest.mark.parametrize("raw", [[], {}, True, 1, None])
def test_malformed_raw_kind_is_safely_normalized_from_stored_kind(tmp_path, raw):
    append(tmp_path, [event("normalized", "tool", raw_kind=raw), event("good")])
    rows = tracking.read(data_root=tmp_path)["events"]
    assert {item["event_id"] for item in rows} == {"normalized", "good"}
    assert next(item for item in rows if item["event_id"] == "normalized")["kind"] == "tool.call"
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["events"] == 2


@pytest.mark.parametrize("field,malformed", [
    ("event_id", []), ("event_id", {}), ("event_id", ""), ("kind", []), ("kind", {}), ("kind", ""),
    ("raw_kind", []), ("session_id", []), ("task_id", {}), ("agent_id", []), ("turn", "one"), ("payload", []),
])
def test_normalizer_output_is_validated_before_cache_or_projection(tmp_path, monkeypatch, field, malformed):
    normalize = tracking.tracking_kinds.normalize

    def changed(row, **kwargs):
        result = normalize(row, **kwargs)
        if row["event_id"] == "bad":
            result[field] = malformed
        return result

    monkeypatch.setattr(tracking.tracking_kinds, "normalize", changed)
    append(tmp_path, [event("bad"), event("good")])
    assert ids(tracking.read(data_root=tmp_path)) == ["good"]
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["events"] == 1


def test_malformed_legacy_normalization_attribute_error_only_drops_that_row(tmp_path, monkeypatch):
    normalize = tracking.tracking_kinds.normalize

    def changed(row, **kwargs):
        if row["event_id"] == "bad":
            raise AttributeError("malformed legacy JSON field has no string method")
        return normalize(row, **kwargs)

    monkeypatch.setattr(tracking.tracking_kinds, "normalize", changed)
    append(tmp_path, [event("bad"), event("good")])
    assert ids(tracking.read(data_root=tmp_path)) == ["good"]
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["events"] == 1


def test_huge_json_usage_numbers_remain_unknown_without_breaking_projection(tmp_path):
    append(tmp_path, [event("huge", "usage.sample", payload={
        "tokens_total": 10**400, "tokens_in": [], "tokens_out": {}, "seconds": 10**400,
        "cost_usd": 10**400, "platform_agent": {"bad": "id"}}), event("good")])
    assert set(ids(tracking.read(data_root=tmp_path))) == {"huge", "good"}
    usage = tracking.projection(data_root=tmp_path)["agents"]["worker"]["usage"]
    assert usage["calls"] == usage["unknown_calls"] == 1
    assert usage["tokens_total"] is None and usage["cost_usd"] is None


def test_empty_cursor_and_untrusted_cursor_are_bounded_and_root_bound(tmp_path):
    empty = tracking.read(data_root=tmp_path)
    assert empty["events"] == [] and empty["next"]
    append(tmp_path, [event("first")])
    assert ids(tracking.read(data_root=tmp_path, after=empty["next"])) == ["first"]
    with pytest.raises(ValueError, match="Invalid event cursor"):
        tracking.read(data_root=tmp_path / "different", after=empty["next"])
    bomb = base64.urlsafe_b64encode(zlib.compress(b"a" * 100_000)).decode()
    too_many = {f"{DAY - timedelta(days=i)}.jsonl": ["a" * 24, 0, "b" * 24] for i in range(92)}
    invalid = ["?", "a" * 40_000, bomb, tracking._encode(tmp_path.resolve(), too_many),
               tracking._encode(tmp_path.resolve(), {"../secret": ["a" * 24, 0, "b" * 24]}),
               tracking._encode(tmp_path.resolve(), {f"{DAY}.jsonl": ["a" * 24, True, "b" * 24]})]
    for cursor in invalid:
        with pytest.raises(ValueError, match="Invalid event cursor"):
            tracking.read(data_root=tmp_path, after=cursor)


def test_projection_defaults_to_actual_30_files_with_explicit_90_day_opt_in(tmp_path):
    append(tmp_path, [event("today")])
    append(tmp_path, [event("day30")], day=DAY - timedelta(days=29))
    append(tmp_path, [event("day31")], day=DAY - timedelta(days=30))
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["events"] == 2
    default = tracking._caches[(str(tmp_path.resolve()), 30)]
    assert set(default.files) == {f"{DAY}.jsonl", f"{DAY - timedelta(days=29)}.jsonl"}
    assert tracking.projection(data_root=tmp_path, days=90)["agents"]["worker"]["events"] == 3
    assert len(tracking.read(data_root=tmp_path)["events"]) == 3
    # since는 선택한 창을 늘리지 않는다.
    assert tracking.projection(data_root=tmp_path, since=str(DAY - timedelta(days=60)))["agents"]["worker"]["events"] == 2
    for days in (0, 91, True, "90"):
        with pytest.raises(ValueError, match="Invalid projection window"):
            tracking.projection(data_root=tmp_path, days=days)


def test_a_look_reads_only_the_kinds_and_days_it_asks_for(tmp_path, monkeypatch):
    """켜 둔 서버는 이 조회를 몇 초마다 한다(D797). 원장이 길어져도 묻지 않은 종류의 줄은 펴지 않고, 기간 밖의 파일은 열지 않는다."""
    old, far = DAY - timedelta(days=3), DAY - timedelta(days=40)
    append(tmp_path, [event("far", "turn.started", turn=1, ts=f"{far}T10:00:00.000Z")], day=far)
    append(tmp_path, [event("before", "turn.started", turn=1, ts=f"{old}T10:00:00.000Z")], day=old)
    append(tmp_path, [event(f"noise{i}", "engine.call") for i in range(50)] + [event("turn", "turn.started", turn=1), event("tool")])
    opened = []
    parse = tracking._parse
    monkeypatch.setattr(tracking, "_parse", lambda line, kind, *rest: opened.append(kind) or parse(line, kind, *rest))
    look = lambda: tracking.recent(kind="session,turn", since=f"{old}T00:00:00Z", data_root=tmp_path)
    assert [row["event_id"] for row in look()] == ["turn", "before"] == ids(tracking.read(
        data_root=tmp_path, kind="session,turn", since=f"{old}T00:00:00Z"))
    assert opened == ["turn.started"] * 3 and look() == look() and len(opened) == 3      # `read` 만 모든 날을 본다. 본 줄은 다시 펴지 않는다
    tracking._caches.clear()
    look()
    assert set(next(iter(tracking._caches.values())).files) == {f"{old}.jsonl", f"{DAY}.jsonl"}
    look()[0]["payload"]["changed"] = True
    assert look()[0]["payload"] == {}      # 부른 쪽이 고쳐도 원장에 섞이지 않는다


def test_a_look_hands_back_the_same_lines_until_the_log_grows(tmp_path):
    """세션 상태는 같은 묶음을 받으면 다시 접지 않는다(D827) - 새 줄이 적히거나 기간에서 줄이 빠지면 다른 묶음이고, 그때의 줄은 처음부터 고른 것과 같다."""
    append(tmp_path, [event(f"t{i}", "turn.started", turn=1, ts=f"{DAY}T10:00:0{i}.000Z") for i in range(4)] + [event("noise", "engine.call")])
    look = lambda since, **more: tracking.recent_lines(kind="session,turn", since=since, data_root=tmp_path, **more)
    first = look(f"{DAY}T00:00:00Z")
    assert [line.event_id for line in first] == ["t3", "t2", "t1", "t0"] and look(f"{DAY}T00:00:01Z") is first
    assert [line.event_id for line in look(f"{DAY}T10:00:02Z")] == ["t3", "t2"]
    assert [line.event_id for line in look(f"{DAY}T00:00:00Z")] == ["t3", "t2", "t1", "t0"], "an earlier start picks the lines again"
    assert [line.event_id for line in look(f"{DAY}T00:00:00Z", limit=1)] == ["t3"]
    append(tmp_path, [event("new", "turn.completed", turn=1, ts=f"{DAY}T10:00:09.000Z")])
    grown = look(f"{DAY}T00:00:00Z")
    assert [line.event_id for line in grown] == ["new", "t3", "t2", "t1", "t0"]
    (tmp_path / "audit" / f"{DAY}.jsonl").unlink()
    assert look(f"{DAY}T00:00:00Z") == ()


def test_a_line_that_names_its_kind_twice_or_oddly_is_read_in_full(tmp_path):
    """종류만 빨리 알아내는 길은 감사가 쓴 꼴만 받는다. 다른 꼴의 줄도 온전히 펴서 같은 답을 낸다."""
    path = append(tmp_path, [{"kind": "turn.started", "ts": "2026-10-22T10:00:00.000Z", "event_id": "order", "session_id": "chat:1", "turn": 1},
                             event("nested", "turn.started", turn=1, payload={"kind": "engine.call"}),
                             event("alias", "tool", raw_kind="node_start")])
    with path.open("ab") as stream:
        stream.write(b'{"ts": "2026-10-22T10:00:00.000Z", "kind": "t\\u0075rn.started", "event_id": "escaped", "session_id": "chat:1", "turn": 1}\n')
        stream.write(b'{"ts":"2026-10-22T10:00:00.000Z","kind":"turn.started","event_id":"tight","session_id":"chat:1","turn":1}\n')
    assert set(ids(tracking.read(data_root=tmp_path, kind="turn"))) == {"order", "nested", "alias", "escaped", "tight"}


def test_projection_counts_distinct_turns_usage_unknown_and_never_management(tmp_path):
    append(tmp_path, [
        event("start", "turn.started", turn=1),
        event("end", "turn.completed", turn=1, payload={"status": "ok"}),
        event("measured", "usage.sample", turn=1,
              payload={"tokens_in": 10, "tokens_out": 5, "seconds": 1}),
        event("estimated", "usage.sample", turn=2,
              payload={"tokens_total": 7, "estimated": True, "cost_usd": 0}),
        event("unknown", "usage.sample", turn=2),
        event("unknown", "usage.sample", turn=2),
        event("future", "future.event"), event("login", "login"),
        event("task-end", "task.ended", payload={"status": "completed"}),
    ])
    result = tracking.projection(data_root=tmp_path)
    agent = result["agents"]["worker"]
    assert agent["events"] == 6 and agent["turns"] == 2 and agent["last_turn"] == 2
    assert result["tasks"]["task_a"]["status"] == "completed"
    assert result["sessions"]["run:r/node"]["status"] == "ok"
    usage = agent["usage"]
    assert (usage["calls"], usage["measured_calls"], usage["estimated_calls"], usage["unknown_calls"]) == (3, 1, 1, 1)
    assert usage["tokens_total"] == 22 and usage["tokens_in"] == 10 and usage["tokens_out"] == 5
    assert usage["measured_tokens"] == 15 and usage["estimated_tokens"] == 7 and usage["cost_usd"] == 0
    # 반환 사본을 바꿔도 다음 투영·원장에는 섞이지 않는다.
    agent["usage"]["tokens_total"] = -1
    assert tracking.projection(data_root=tmp_path)["agents"]["worker"]["usage"]["tokens_total"] == 22
    append(tmp_path, [event("tomorrow", "usage.sample", ts="2026-10-23T10:00:00.000Z", agent_id="new")])
    filtered = tracking.projection(data_root=tmp_path, since="2026-10-23")
    assert set(filtered["agents"]) == {"new"}
    assert filtered["agents"]["new"]["usage"]["tokens_total"] is None
    assert filtered["agents"]["new"]["usage"]["cost_usd"] is None


def test_platform_usage_matches_executor_and_del_without_duplicate_task_samples(tmp_path):
    append(tmp_path, [
        event("executor", "usage.sample", payload={"tokens_total": 10, "platform_agent": "del"}),
        event("same-agent", "usage.sample", agent_id="del", payload={"tokens_total": 4, "platform_agent": "del"}),
        event("no-executor", "usage.sample", agent_id=None, payload={"tokens_total": 3, "platform_agent": "del"}),
        event("old-name", "usage.sample", agent_id="other", payload={"tokens_total": 2, "platform_agent": "nabla"}),
    ])
    result = tracking.projection(data_root=tmp_path)
    assert result["agents"]["worker"]["usage"]["calls"] == 1
    assert result["agents"]["worker"]["usage"]["tokens_total"] == 10
    assert result["agents"]["other"]["usage"]["tokens_total"] == 2
    assert result["agents"]["del"]["usage"]["calls"] == 4
    assert result["agents"]["del"]["usage"]["tokens_total"] == 19
    assert result["tasks"]["task_a"]["usage"]["calls"] == 4
    assert result["tasks"]["task_a"]["usage"]["tokens_total"] == 19
    assert result["sessions"]["run:r/node"]["usage"]["calls"] == 4
    assert len(tracking.read(data_root=tmp_path)["events"]) == 4


def test_reader_preserves_writer_redaction_and_exact_file_bytes(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    monkeypatch.setattr(tracking, "_today", lambda: datetime.now(timezone.utc).date())
    secret = "sk-" + "fixture012345678901234567890123456789"         # 공급자 꼴 머리를 몸과 다른 리터럴에 둔다 - 바이트는 같다
    audit.record("tool", f"read {tmp_path}/private Authorization: Bearer fakebearersecret {secret}",
                 data_root=tmp_path, policy={"mode": "none"}, agent="worker", run_id="r", node="node")
    assert audit.flush()
    path = next((tmp_path / "audit").glob("*.jsonl"))
    original = path.read_bytes()
    rows = tracking.read(data_root=tmp_path)
    assert rows["events"]
    text = json.dumps(rows)
    assert secret not in text and "fakebearersecret" not in text and str(tmp_path) not in text
    tracking.projection(data_root=tmp_path)
    assert path.read_bytes() == original

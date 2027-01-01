"""감사 기록은 실행을 막지 않으면서 출처·분류·비밀 가림·보존·동시 쓰기를 지킨다."""
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from starlette.testclient import TestClient

from backend import audit, approval_policy, atomic_io, bootstrap
from backend.main import create_app
from backend.executor.adapters.claude_cli import stream_events
from backend.executor.adapters.grok_cli import stream_events as grok_events
from _m2_helpers import make_runner, node, team


@pytest.fixture(autouse=True)
def audit_failures():
    audit.flush()
    audit._failures.clear()
    yield
    audit.flush()


def rows(root):
    return audit.read(data_root=root, limit=500)


def test_redaction_classification_limits_and_warning(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    secret = "sk-fixturekey01234567890123456789"
    detail = f'curl -H "Authorization: Bearer fixturebearer" -d "password=hiddenpass api_key={secret}" {tmp_path}/private.txt '
    audit.record("tool", "delete_file " + detail, action={"tool": "delete_file", "paths": [str(tmp_path / ".env")]}, detail=detail * 100)
    row = rows(tmp_path)[0]
    text = json.dumps(row)
    assert secret not in text and "fixturebearer" not in text and "hiddenpass" not in text
    assert str(tmp_path) not in text
    assert row["categories"] == ["delete", "credential_use"] and row["decision"] == "tracked"
    assert row["policy_mode"] == "none" and len(row["summary"]) <= 400 and len(row["detail"]) <= 2000
    raw = '"/srv/private/file" "\\\\server\\share\\file" ' + "a1" * 32
    audit.record("tool", "read_file", detail=raw)
    assert all(value not in rows(tmp_path)[0]["detail"] for value in ("/srv/private", "server", "a1" * 32))
    atomic_io.write_text(approval_policy.path(), "broken")
    for _ in range(3):
        assert approval_policy.load()["mode"] == "none"
    assert len([r for r in rows(tmp_path) if r["kind"] == "policy_warning"]) == 1
    atomic_io.write_text(approval_policy.path(), "[" * 2000 + "]" * 2000)
    assert approval_policy.load()["mode"] == "none"
    assert len([r for r in rows(tmp_path) if r["kind"] == "policy_warning"]) == 2


def test_retention_exact_names_and_bootstrap_boundary(tmp_path, monkeypatch):
    today = date(2026, 10, 11)
    folder = tmp_path / "audit"
    folder.mkdir()
    old = folder / (str(today - timedelta(days=91)) + ".jsonl")
    keep = folder / (str(today - timedelta(days=90)) + ".jsonl")
    other = [folder / name for name in ("notes.jsonl", "2026-00-00.jsonl", "2020-01-01.jsonl.bak", "2020-01-01.jsonl.lock")]
    for path in [old, keep, *other]:
        path.write_bytes(b"untouched\n")
    # 이 시험은 코어 원장의 파일명/보존 경계를 잰다. Pro Workspace 의 별도 보존 훅은
    # 자체 시험에서 독립 증거를 확인하므로, 코어 경로에는 그 외부 훅을 끼우지 않는다.
    with monkeypatch.context() as mp:
        mp.setattr(audit, "_before_prune_hooks", [])
        audit.prune(tmp_path, today=today)
    assert not old.exists() and keep.exists() and all(p.exists() for p in other)
    from tests.engine.test_bootstrap import make_seed

    first = make_seed(tmp_path, "0.0.1")
    second = make_seed(tmp_path, "0.0.2")
    bootstrap.ensure_root(tmp_path / "data", first, "0.0.1")
    saved = tmp_path / "data" / "audit" / "2026-10-11.jsonl"
    atomic_io.write_text(saved, "original audit\n")
    bootstrap.ensure_root(tmp_path / "data", second, "0.0.2")
    assert saved.read_bytes() == b"original audit\n"


def test_server_cli_processes_append_without_lost_or_partial_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    script = "from backend.audit import record\nfor i in range(40): record('tool', 'child '+str(i), policy={'mode':'none'})"
    child = subprocess.Popen([sys.executable, "-c", script], env={**os.environ, "NABLA_ROOT": str(tmp_path)})
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: audit.record("tool", f"server {i}", policy={"mode": "none"}), range(80)))
    assert child.wait(timeout=30) == 0
    assert audit.flush()
    content = next((tmp_path / "audit").glob("*.jsonl")).read_bytes()
    assert b"\r\n" not in content
    docs = [json.loads(line) for line in content.splitlines()]
    assert len(docs) == 120 and len({d["summary"] for d in docs}) == 120


@pytest.mark.parametrize("parse", [stream_events, grok_events])
async def test_cli_runner_lifecycle_and_all_stream_tools_are_audited_off(tmp_path, monkeypatch, parse):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    runner = make_runner(team([node("worker")], [], "worker"), tmp_path / "runs", mock_headless=True)
    runner.origin = {"task_id": "task-audit", "connection": "test-connection"}
    result = await runner.run()
    assert result["status"] == "completed"
    events = rows(tmp_path)
    assert {r["kind"] for r in events} >= {"run_start", "run_end", "node_start", "node_end"}
    assert next(r for r in events if r["kind"] == "task_end")["task_id"] == "task-audit"
    assert next(r for r in events if r["kind"] == "run_start")["actor"] == {"type": "system", "id": "cli"}
    start = next(r for r in events if r["kind"] == "node_start")
    assert json.loads(start["detail"])["workspace"] == "<workspace>"
    starts = [json.loads(line) for line in (runner.run_dir / "events.ndjson").read_text(encoding="utf-8").splitlines()
              if json.loads(line)["event"] == "node_start"]
    assert starts and all("workspace" not in event for event in starts)
    long = "echo " + "x" * 150 + " ; rm old.txt"
    output = parse(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "call-1", "name": "Bash", "input": {"command": long}},
        {"type": "tool_use", "id": "call-2", "name": "Read", "input": {"file_path": str(tmp_path / ".env")}},
    ]}}), audit=True)
    # 호출마다 조각 하나 · 감사 칸은 그 호출의 것 하나(D533) — 한 줄의 감사 기록 수는 종전(한 조각에 둘)과 같은 둘이다
    assert [(e["call_id"], len(e["audit_actions"])) for e in output] == [("call-1", 1), ("call-2", 1)]
    assert all(len(e["target"]) <= 120 for e in output)
    sink = runner._output_sink("worker", 2)
    for event in output:
        sink(event)
    tools = [r for r in rows(tmp_path) if r["kind"] == "tool"]
    assert len(tools) == 2
    assert any("delete" in r["categories"] and "rm old.txt" in r["detail"] for r in tools)
    assert any("credential_use" in r["categories"] for r in tools)
    runner._output_sink("worker#0", 2, node_spec={"id": "worker#0", "agent_ref": "pool-agent"})(
        {"kind": "tool", "tool": "read_file", "detail": "read file"})
    assert next(r for r in rows(tmp_path) if r.get("node") == "worker#0")["agent"] == "pool-agent"
    assert any(r.get("node") == "worker#0" for r in audit.read(data_root=tmp_path, node="worker", kind="tool"))
    assert audit.read(data_root=tmp_path, node="other", kind="tool") == []


def test_authenticated_audit_api_filters_cap_and_auth_events(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    with TestClient(create_app()) as client:
        for i in range(510):
            assert audit.record("tool", f"entry {i}", run_id="r1", node="n1", agent="a1", action={"tool": "delete_file"})
        # 조회는 최대 1초만 기다리므로(D163), 필터·상한 시험의 준비 기록을 먼저 비운다.
        assert audit.flush(timeout=30), "Audit test setup did not finish writing seeded rows"
        response = client.get("/api/audit?run=r1&node=n1&agent=a1&kind=tool&category=delete&limit=900")
        assert response.status_code == 200 and len(response.json()["items"]) == 500
        assert response.json()["items"][0]["summary"] == "entry 509"
        assert client.get("/api/audit?agent=missing").json()["items"] == []
        assert client.get("/api/audit?since=broken").status_code == 400
        assert client.get("/api/audit?until=2000-01-01").json()["items"] == []
        assert client.post("/api/auth/login", json={"token": os.environ["NABLA_API_TOKEN"]}).status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert {r["kind"] for r in rows(tmp_path)} >= {"login", "logout"}


def test_token_rotation_is_recorded_without_value(tmp_path, monkeypatch):
    from backend import api_auth

    monkeypatch.delenv("NABLA_API_TOKEN")
    token = api_auth.ensure_token(tmp_path, rotate=True)
    assert rows(tmp_path)[0]["kind"] == "token_rotated"
    assert token not in next((tmp_path / "audit").glob("*.jsonl")).read_text(encoding="utf-8")


def test_audit_write_failure_warns_without_blocking_action(tmp_path, monkeypatch, caplog):
    def fail(*args, **kwargs):
        raise OSError("unavailable")

    monkeypatch.setattr(atomic_io, "append_jsonl", fail)
    result = audit.record("tool", "read_file", policy={"mode": "none"}, data_root=tmp_path)
    audit.record("tool", "read_file", policy={"mode": "none"}, data_root=tmp_path)
    assert audit.flush()
    assert result["kind"] == "tool"
    assert caplog.text.count("Audit activity could not be recorded (OSError)") == 1
    assert "unavailable" not in caplog.text


@pytest.mark.parametrize("stage", ["redaction", "classification", "serialization", "context_serialization", "policy", "queue"])
def test_any_record_preparation_failure_returns_empty_once(tmp_path, monkeypatch, caplog, stage):
    def fail(*args, **kwargs):
        raise RuntimeError("password=never-print-this-value")

    kwargs = {"policy": approval_policy.DEFAULT, "data_root": tmp_path}
    if stage == "redaction":
        monkeypatch.setattr(audit, "audit_text", fail)
    elif stage == "classification":
        monkeypatch.setattr(approval_policy, "classify", fail)
        kwargs["action"] = {"tool": "delete_file"}
    elif stage == "serialization":
        class Unprintable:
            __str__ = fail
        kwargs["detail"] = {"value": Unprintable()}
    elif stage == "policy":
        monkeypatch.setattr(audit, "_policy_cache", None)
        monkeypatch.setattr(approval_policy, "load", fail)
        kwargs.pop("policy")
    elif stage == "context_serialization":
        kwargs["iteration"] = object()
    else:
        monkeypatch.setattr(audit, "_enqueue", fail)
    for _ in range(3):
        assert audit.record("tool", "read_file", **kwargs) == {}
    error = "TypeError" if stage == "context_serialization" else "RuntimeError"
    assert caplog.text.count(f"Audit activity could not be recorded ({error})") == 1
    assert "never-print-this-value" not in caplog.text


async def test_redactor_failure_keeps_mock_run_completed(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("broken redactor")

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(audit, "audit_text", fail)
    runner = make_runner(team([node("worker")], [], "worker"), tmp_path / "runs", mock_headless=True)
    assert (await runner.run())["status"] == "completed"


def test_redactor_failure_keeps_login_and_policy_save_successful(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("broken redactor")

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(audit, "audit_text", fail)
    with TestClient(create_app()) as client:
        assert client.post("/api/auth/login", json={"token": os.environ["NABLA_API_TOKEN"]}).status_code == 200
        assert client.put("/api/approvals/policy", json=approval_policy.DEFAULT).status_code == 200


def test_policy_cache_reloads_on_create_save_corruption_and_removal(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(audit, "_policy_cache", None)
    original = approval_policy.load
    calls = []

    def load():
        calls.append(True)
        return original()

    monkeypatch.setattr(approval_policy, "load", load)
    for _ in range(5):
        assert audit.record("tool", "read_file")["policy_mode"] == "none"
    assert len(calls) == 1
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "all"})
    assert audit.record("tool", "read_file")["policy_mode"] == "all" and len(calls) == 2
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "auto"})
    assert audit.record("tool", "read_file")["policy_mode"] == "auto" and len(calls) == 3
    atomic_io.write_text(approval_policy.path(), "broken")
    assert audit.record("tool", "read_file")["policy_mode"] == "none" and len(calls) == 4
    approval_policy.path().unlink()
    assert audit.record("tool", "read_file")["policy_mode"] == "none" and len(calls) == 5


def test_writer_preserves_fifo_without_waiting_for_disk_and_flush_is_bounded(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    written = []

    def slow_append(path, doc):
        entered.set()
        release.wait(5)
        written.append(doc["summary"])

    monkeypatch.setattr(atomic_io, "append_jsonl", slow_append)
    try:
        assert audit.record("tool", "first", policy=approval_policy.DEFAULT, data_root=tmp_path)
        assert entered.wait(1)
        # 디스크가 막힌 동안도 두 번째 행동의 호출은 돌아온다.
        assert audit.record("tool", "second", policy=approval_policy.DEFAULT, data_root=tmp_path)
        start = time.monotonic()
        assert not audit.flush(timeout=.02)
        assert time.monotonic() - start < .5
    finally:
        release.set()
    assert audit.flush() and written == ["first", "second"]


def test_a_subscriber_of_many_gets_the_waiting_rows_together_and_in_order(tmp_path):
    """한 줄마다 드는 품이 큰 구독자는 밀린 줄을 묶어 받는다(D851). 차례와 `flush_subscribers` 의 뜻, 한 번의 실패가 남기는 것은 그대로다."""
    entered, release, groups = threading.Event(), threading.Event(), []

    def many(waiting):
        groups.append([doc["summary"] for _, doc in waiting])
        entered.set()
        assert release.wait(10)
        if groups[-1] == ["0"]:
            raise RuntimeError("the first group fails")

    alone = []
    close = audit.subscribe(lambda _, doc: alone.append(doc["summary"]), many=many)
    subscriber = next(each for each in audit._subscribers if each.many is many)
    try:
        audit._publish(tmp_path / "a.jsonl", {"summary": "0"})
        assert entered.wait(10)
        for n in range(1, 301):
            audit._publish(tmp_path / "a.jsonl", {"summary": str(n)})
        barrier = threading.Event()
        subscriber.pending.put(barrier)
        for n in range(301, 311):
            audit._publish(tmp_path / "a.jsonl", {"summary": str(n)})
        release.set()
        assert barrier.wait(10) and sum(groups, [])[:301] == [str(n) for n in range(301)]
        assert audit.flush_subscribers(timeout=10)
        assert sum(groups, []) == [str(n) for n in range(311)] and alone == []
        assert [len(group) for group in groups[:3]] == [1, audit._SUBSCRIBER_BATCH, 300 - audit._SUBSCRIBER_BATCH]
        assert subscriber.pending.unfinished_tasks == 0
    finally:
        release.set()
        close()
    for bad in ({"many": 3}, {"max_queue": 0}):
        with pytest.raises(ValueError):
            audit.subscribe(lambda *_: None, **bad)


def test_api_latest_order_uses_timestamp_even_when_append_order_differs(tmp_path):
    folder = tmp_path / "audit"
    for stamp in ("2026-10-11T10:00:00.000Z", "2026-10-11T08:00:00.000Z", "2026-10-11T09:00:00.000Z"):
        atomic_io.append_jsonl(folder / "2026-10-11.jsonl", {"ts": stamp, "kind": "tool"})
    assert [row["ts"][11:13] for row in audit.read(data_root=tmp_path, limit=2)] == ["10", "09"]


def test_read_timeout_returns_written_rows_then_catches_up(tmp_path, monkeypatch, caplog):
    assert audit.record("tool", "persisted", policy=approval_policy.DEFAULT, data_root=tmp_path)
    assert audit.flush(timeout=30)
    entered, release = threading.Event(), threading.Event()
    append = atomic_io.append_jsonl

    def blocked_append(path, doc):
        entered.set()
        if not release.wait(30):
            raise TimeoutError("Test did not release the audit writer")
        append(path, doc)

    monkeypatch.setattr(atomic_io, "append_jsonl", blocked_append)
    try:
        assert audit.record("tool", "pending", policy=approval_policy.DEFAULT, data_root=tmp_path)
        assert entered.wait(10)
        # 디스크 작성이 멈춰도 조회는 제한된 비움을 마치고 이미 저장된 행을 돌려준다.
        assert [row["summary"] for row in rows(tmp_path)] == ["persisted"]
        assert caplog.text.count("Audit activity could not be recorded (TimeoutError)") == 1
    finally:
        release.set()
        assert audit.flush(timeout=30)
    assert [row["summary"] for row in rows(tmp_path)] == ["pending", "persisted"]


def test_audit_text_redacts_unicode_whitespace_case_expansion_and_nested_keys(tmp_path):
    from backend import redact

    ws = str(tmp_path / "work")
    # Short Bearer / CLI secret with tab, newline, and Unicode NBSP must never bypass redaction.
    for sep in ("\t", "\n", "\u00a0"):
        assert redact.audit_text(f"Bearer{sep}abc", data_root=tmp_path) == "Bearer <redacted>"
        assert redact.audit_text(f"-token{sep}xyz", data_root=tmp_path) == f"-token{sep}<redacted>"
    # Uppercase dotted I expands in length on `.lower()`; workspace replacement at end must not shift or raise.
    out = redact.audit_text(f"\u0130 {ws}", data_root=tmp_path, workspace=ws)
    assert out == "\u0130 <workspace>"
    # Nested `summary` / `ts` keys inside `actor` must still be redacted.
    doc = audit.record(
        "tool",
        "ok",
        actor={"type": "user", "id": "u1", "summary": "Bearer secret-tok-123", "ts": f"token={ws}"},
        policy=approval_policy.DEFAULT,
        data_root=tmp_path,
        workspace=ws,
    )
    assert "secret-tok-123" not in doc["actor"]["summary"]
    assert "<redacted>" in doc["actor"]["ts"]
    assert audit.flush(timeout=10)


def _seed_multiday_audit(root):
    """여러 날에 걸친 감사 원장과 최대 2분 늦게 덧붙인 줄을 만든다."""
    from datetime import datetime, timezone

    folder = root / "audit"
    folder.mkdir(parents=True, exist_ok=True)
    # (날짜, 시각 오프셋 분, 추가 필드) — 일부 줄은 최대 2분까지 뒤섞어 늦은 작성자를 흉내 낸다
    days = [
        ("2026-10-09", datetime(2026, 10, 9, 22, 0, tzinfo=timezone.utc), 40),
        ("2026-10-10", datetime(2026, 10, 10, 22, 0, tzinfo=timezone.utc), 40),
        ("2026-10-11", datetime(2026, 10, 11, 8, 0, tzinfo=timezone.utc), 80),
    ]
    agents = ("alpha", "beta")
    kinds = ("tool", "run_start", "node_start", "tool")
    for day_str, start, count in days:
        entries = []
        for i in range(count):
            ts = (start + timedelta(minutes=i)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            entries.append({
                "ts": ts,
                "kind": kinds[i % len(kinds)],
                "agent": agents[i % len(agents)],
                "run_id": f"run-{day_str[-2:]}-{i % 3}",
                "node": "worker#0" if i % 4 == 0 else "worker",
                "categories": ["delete"] if i % 5 == 0 else ["read"],
                "summary": f"{day_str}-{i:03d}",
            })
        # 인접한 2분 이내 범위에서 일부 줄을 뒤로 밀어(최대 2분 뒤섞임) 덧붙인다
        for idx in range(5, len(entries) - 2, 7):
            entries[idx], entries[idx + 2] = entries[idx + 2], entries[idx]
        # 2분 경계 정밀 검증: 정확히 2분 앞선 줄을 뒤에 덧붙인다
        path = folder / f"{day_str}.jsonl"
        with path.open("wb") as fh:
            for row in entries:
                fh.write((json.dumps(row) + "\n").encode("utf-8"))
            fh.write(b"{broken-json-line\n")


def test_read_early_stop_matches_plain_scan_across_days_filters_and_late_lines(tmp_path):
    """최대 2분 뒤섞인 여러 날의 원장에서 `early_stop=True` 와 전량 읽기(`early_stop=False`)는 늘 같은 답을 낸다(D927)."""
    _seed_multiday_audit(tmp_path)
    cases = [
        {"limit": 10},
        {"limit": 51},
        {"limit": 100},
        {"limit": 200},
        {"since": "2026-10-11T09:00:00.000Z", "limit": 51},
        {"since": "2026-10-11T09:03:00.000Z", "limit": 51},
        {"since": "2026-10-11T09:15:00.000Z", "limit": 10},
        {"since": "2026-10-11T09:17:00.000Z", "limit": 51},
        {"since": "2026-10-11T09:30:00.000Z", "limit": 51},
        {"since": "2026-10-11", "limit": 51},
        {"since": "2026-10-10T22:20:00.000Z", "limit": 51},
        {"since": "2026-10-10T22:20:00.000Z", "until": "2026-10-11T08:30:00.000Z", "limit": 51},
        {"until": "2026-10-11T08:40:00.000Z", "limit": 15},
        {"until": "2026-10-10T22:25:00.000Z", "limit": 12},
        {"since": "2026-10-11T08:50:00.000Z", "agent": "alpha", "limit": 10},
        {"agent": "beta", "kind": "tool", "limit": 12},
        {"run": "run-11-1", "limit": 8},
        {"category": "delete", "since": "2026-10-11T08:20:00.000Z", "limit": 5},
        {"node": "worker", "until": "2026-10-11T09:05:00.000Z", "limit": 15},
        {"since": "2026-10-11T12:00:00.000Z", "limit": 51},
    ]
    for kwargs in cases:
        plain = audit.read(data_root=tmp_path, early_stop=False, **kwargs)
        fast = audit.read(data_root=tmp_path, early_stop=True, **kwargs)
        assert fast == plain, f"early_stop mismatch for {kwargs}"

    # 2분 넘게 뒤섞인 원장에서는 기본값(`early_stop=False`, `del_quota` 등 판정용)이 모든 줄을 잃지 않는다
    late_root = tmp_path / "late"
    folder = late_root / "audit"
    folder.mkdir(parents=True)
    for ts, label in (
        ("2026-10-11T10:10:00.000Z", "target"),
        ("2026-10-11T09:50:00.000Z", "ten-min-late"),
        ("2026-10-11T10:05:00.000Z", "newest"),
    ):
        atomic_io.append_jsonl(folder / "2026-10-11.jsonl", {"ts": ts, "kind": "tool", "summary": label})
    assert [r["summary"] for r in audit.read(data_root=late_root, since="2026-10-11T10:00:00.000Z", limit=10)] == [
        "target",
        "newest",
    ]


def test_read_early_stop_limits_parsed_lines_and_activity_route_uses_it(tmp_path, monkeypatch):
    """`early_stop=True` 와 `/api/audit` 은 필요한 구간만 파싱하고 이전 날짜 파일을 열지 않는다(D927)."""
    from datetime import datetime, timezone

    folder = tmp_path / "audit"
    folder.mkdir(parents=True)
    for day_str, start, count in (
        ("2026-10-09", datetime(2026, 10, 9, 10, 0, tzinfo=timezone.utc), 100),
        ("2026-10-10", datetime(2026, 10, 10, 10, 0, tzinfo=timezone.utc), 100),
        ("2026-10-11", datetime(2026, 10, 11, 0, 0, tzinfo=timezone.utc), 400),
    ):
        with (folder / f"{day_str}.jsonl").open("wb") as fh:
            for i in range(count):
                ts = (start + timedelta(minutes=i)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
                fh.write((json.dumps({"ts": ts, "kind": "tool", "summary": f"{day_str}-{i}"}) + "\n").encode("utf-8"))

    real_loads = json.loads
    real_rev = audit._reverse_lines
    parsed = 0
    yielded = 0
    opened: list[str] = []

    def count_loads(raw, *args, **kwargs):
        nonlocal parsed
        parsed += 1
        return real_loads(raw, *args, **kwargs)

    def track_rev(path):
        nonlocal yielded
        opened.append(path.name)
        for line in real_rev(path):
            if line:
                yielded += 1
            yield line

    monkeypatch.setattr(audit, "_reverse_lines", track_rev)

    # 1) `since` 가 끝에서 1분 전: 전량 읽기는 400줄 파싱, 조기 중단은 10줄 안팎에서 멈춘다
    since_recent = "2026-10-11T06:38:00.000Z"
    with monkeypatch.context() as mp:
        mp.setattr(json, "loads", count_loads)
        plain_rows = audit.read(data_root=tmp_path, since=since_recent, limit=51, early_stop=False)
    assert parsed == 400 and yielded == 400 and opened == ["2026-10-11.jsonl"]

    parsed, yielded, opened = 0, 0, []
    with monkeypatch.context() as mp:
        mp.setattr(json, "loads", count_loads)
        fast_rows = audit.read(data_root=tmp_path, since=since_recent, limit=51, early_stop=True)
    assert fast_rows == plain_rows
    assert parsed == yielded <= 10 and opened == ["2026-10-11.jsonl"]

    # 2) 새 줄이 없는 `since` 폴링(끝보다 5분 뒤): 첫 줄 하나만 보고 멈춘다
    parsed, yielded, opened = 0, 0, []
    with monkeypatch.context() as mp:
        mp.setattr(json, "loads", count_loads)
        assert audit.read(data_root=tmp_path, since="2026-10-11T06:45:00.000Z", limit=51, early_stop=True) == []
    assert parsed == 1 and yielded == 1 and opened == ["2026-10-11.jsonl"]

    # 3) `since` 없이 `limit=10`: 최근 10건 + 2분 여유 + 중단 1줄만 파싱하고 어제 파일은 열지 않는다
    parsed, yielded, opened = 0, 0, []
    with monkeypatch.context() as mp:
        mp.setattr(json, "loads", count_loads)
        top10 = audit.read(data_root=tmp_path, limit=10, early_stop=True)
    assert len(top10) == 10 and parsed == yielded <= 20 and opened == ["2026-10-11.jsonl"]

    # 4) Activity 탭 라우트(`GET /api/audit`)가 `early_stop=True` 로 읽어 400줄을 다 파싱하지 않는다
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    with TestClient(create_app()) as client:
        yielded, opened = 0, []
        res = client.get(f"/api/audit?since={since_recent}&limit=51")
        assert res.status_code == 200
        assert [r["summary"] for r in res.json()["items"]] == [r["summary"] for r in plain_rows]
        assert yielded <= 10 and opened == ["2026-10-11.jsonl"]

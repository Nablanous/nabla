"""events 명령의 파일 조회·출력·팔로우 계약. 서버와 벤더 프로세스를 띄우지 않는다."""
from __future__ import annotations

import json
from datetime import date

import pytest

from backend import cli, storage, tracking, tracking_cli


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "registry").mkdir()
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(cli, "load_env", lambda: None)
    return tmp_path


def test_events_json_passes_filters_and_keeps_cursor(root, monkeypatch, capsys):
    calls = []
    page = {"events": [{"event_id": "evt_example", "kind": "turn.completed"}], "next": "cursor"}

    def read(**kwargs):
        calls.append(kwargs)
        return page

    monkeypatch.setattr(tracking, "read", read)
    assert cli.main(["events", "--agent", "coder", "--task", "run:r1", "--session", "run:r1/n1",
                     "--kind", "node_end", "--since", "2026-10-01", "--limit", "3", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == page
    assert captured.err == ""
    assert calls == [{"agent_id": "coder", "task": "run:r1", "session": "run:r1/n1", "kind": "node_end",
                      "since": "2026-10-01T00:00:00.000Z", "limit": 3, "data_root": root}]


def test_events_default_text_has_no_control_sequences(root, monkeypatch, capsys):
    monkeypatch.setattr(tracking, "read", lambda **kw: {"events": [{"ts": "2026-10-01T00:00:00Z",
        "kind": "tool.call", "agent_id": "coder", "task_id": "run:r1",
        "summary": "command\nsecond\tcolumn\x1b[31m"}], "next": "tail"})
    assert cli.main(["events"]) == 0
    captured = capsys.readouterr()
    assert len(captured.out.splitlines()) == 2
    assert captured.out.count("\t") == 8
    assert "\x1b" not in captured.out
    assert "tool.call\tcoder\trun:r1\tcommand second column [31m" in captured.out
    assert captured.err == ""


def test_events_follow_drains_pages_then_polls_and_interrupts(root, monkeypatch, capsys):
    pages = iter([
        {"events": [{"event_id": "recent"}], "next": "c1"},
        {"events": [{"event_id": "appended-one"}], "next": "c2"},
        {"events": [{"event_id": "appended-two"}], "next": "c3"},
        {"events": [], "next": "c3"},
    ])
    cursors = []
    sleeps = []

    def read(**kwargs):
        cursors.append(kwargs.get("after"))
        return next(pages)

    def stop(seconds):
        sleeps.append(seconds)
        raise KeyboardInterrupt

    monkeypatch.setattr(tracking, "read", read)
    monkeypatch.setattr(tracking_cli.time, "sleep", stop)
    assert cli.main(["events", "--follow", "--json", "--limit", "1"]) == 130
    captured = capsys.readouterr()
    assert [json.loads(line)["event_id"] for line in captured.out.splitlines()] == [
        "recent", "appended-one", "appended-two"]
    assert cursors == [None, "c1", "c2", "c3"]
    assert sleeps == [1.0]
    assert captured.err == ""


@pytest.mark.parametrize("arguments", [["--limit", "0"], ["--limit", "501"], ["--since", "bad-date"]])
def test_invalid_events_input_never_reads_the_ledger(root, monkeypatch, capsys, arguments):
    def forbidden(**kwargs):
        pytest.fail("invalid filters reached the reader")

    monkeypatch.setattr(tracking, "read", forbidden)
    assert cli.main(["events", *arguments]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err


def test_events_read_error_does_not_print_private_paths(root, monkeypatch, capsys):
    def fail(**kwargs):
        raise OSError("private-path-and-secret")

    monkeypatch.setattr(tracking, "read", fail)
    assert cli.main(["events", "--json"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "The local agent events ledger could not be read.\n"


def test_since_timezone_is_converted_to_utc():
    assert tracking_cli._since("2026-10-01T09:15:00+09:00") == "2026-10-01T00:15:00.000Z"


def test_events_cli_reads_legacy_files_without_rewriting_them(root, monkeypatch, capsys):
    monkeypatch.setattr(tracking, "_today", lambda: date(2026, 10, 22))
    folder = root / "audit"
    folder.mkdir()
    path = folder / "2026-10-22.jsonl"
    rows = [
        {"ts": "2026-10-22T00:00:00.000Z", "kind": "node_start", "agent": "coder",
         "run_id": "r1", "node": "worker", "iteration": 1, "summary": "start"},
        {"ts": "2026-10-22T00:00:01.000Z", "kind": "node_end", "agent": "coder",
         "run_id": "r1", "node": "worker", "iteration": 1, "summary": "end"},
        {"ts": "2026-10-22T00:00:02.000Z", "kind": "node_end", "agent": "reviewer",
         "run_id": "r2", "node": "check", "iteration": 1, "summary": "review"},
    ]
    before = ("\n".join(json.dumps(row) for row in rows) + "\n").encode()
    path.write_bytes(before)
    args = ["events", "--agent", "coder", "--session", "run:r1/worker", "--kind", "node_end", "--json"]
    assert cli.main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert len(first["events"]) == 1 and first["next"]
    event = first["events"][0]
    assert event["kind"] == "turn.completed" and event["raw_kind"] == "node_end"
    assert event["task_id"] == "run:r1" and event["turn"] == 1
    assert event["event_id"].startswith("evt_l_")
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == first
    assert path.read_bytes() == before

"""큰 run 의 기록(`backend/run_record.py`, D851) — 전문은 `nodes/` 에만 두고, 긴 목록은 한 줄에 하나씩 적고, 읽는 쪽은 전과 같은 문서를 받는다. 그런 run 을 진짜로 돌려 보는 것은 `test_swarm_records.py` 다."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend import run_record, run_manager, storage

AWKWARD = ["끝이 목록 같다: [", "끝이 객체 같다: {", "],", "},", "줄\n바꿈\r\n", "\u2028\u0085\x0b", '따옴표 " 와 \\', ""]


def long_doc(rows: int = run_record.LONG + 70) -> dict:
    return {"run_id": "abc", "query": AWKWARD[0], "structure": {"graph": {"nodes": [{"id": "a: ["}]}}, "empty": [], "none": None,
            "node_executions": [{"node": f"w#{n}", "output_raw": AWKWARD[n % len(AWKWARD)], "tokens": {"input": n}} for n in range(rows)],
            "node_states": {f"{AWKWARD[n % len(AWKWARD)]}{n}": {"state": "done"} for n in range(rows)}, "names": [str(n) for n in range(rows)], "status": "completed"}


# ── 파일의 모양 ──────────────────────────────────────────────────────────
def test_a_record_of_a_normal_run_is_written_as_before():
    doc = long_doc(run_record.LONG)
    assert not run_record.large(doc) and run_record.dumps(doc) == json.dumps(doc, ensure_ascii=False, indent=2)
    assert run_record.loads(run_record.dumps(doc).encode("utf-8")) == doc


def test_a_long_record_has_a_line_for_each_row_and_is_read_a_little_at_a_time(monkeypatch):
    doc = long_doc()
    data = run_record.dumps(doc).encode("utf-8")
    assert json.loads(data) == doc and data.count(b"\n") > 3 * run_record.LONG          # 여느 도구로도 읽힌다
    sizes, whole = [], json.loads
    monkeypatch.setattr(run_record.json, "loads", lambda text, **kw: (sizes.append(len(text)), whole(text, **kw))[1])
    got = run_record.loads(data)
    assert got == doc and list(got) == list(doc) and list(got["node_states"]) == list(doc["node_states"])
    assert max(sizes) < len(data) / 5               # 한 번에 다 풀면 그동안 다른 스레드가 모두 멈춘다


def test_rows_that_are_already_written_out_join_a_record_that_is_read_a_little_at_a_time(monkeypatch):
    """스웜의 장부 파일(`swarm_record.Pages.save`)이 이렇게 적힌다."""
    head = {"node": AWKWARD[0], "items_of": ["items"], "spec": {"items": [{"id": "a"}]}, "limits": None}
    encode = lambda value: json.dumps(value, ensure_ascii=False).encode("utf-8")
    for count in (0, 1, run_record.CHUNK, 5 * run_record.CHUNK + 1):
        rows = [{"id": f"{AWKWARD[n % len(AWKWARD)]}{n}", "task": AWKWARD[n % len(AWKWARD)], "tries": n} for n in range(count)]
        data = run_record.with_rows(encode(head), "items", map(encode, rows))
        assert run_record.loads(data) == json.loads(data) == {**head, "items": rows}
    sizes, whole = [], json.loads
    monkeypatch.setattr(run_record.json, "loads", lambda text, **kw: (sizes.append(len(text)), whole(text, **kw))[1])
    run_record.loads(data)
    assert max(sizes) < len(data) / 4


def test_a_record_that_somebody_else_wrote_or_that_was_cut_is_told_apart(tmp_path):
    doc = long_doc()
    for text in (json.dumps(doc), json.dumps(doc, indent=0), json.dumps(doc, indent=1)):
        assert run_record.loads(text.encode("utf-8")) == doc
    whole = run_record.dumps(doc).encode("utf-8")
    for cut in (b"", whole[: len(whole) // 2], whole[:-1], whole.replace(b'"w#3"', b'"w#3', 1), b"\xff\xfe"):
        with pytest.raises(ValueError):
            run_record.loads(cut)
    (tmp_path / "run.json").write_bytes(whole[:-1])
    assert storage._read_run_doc(tmp_path / "run.json") is None


def test_the_status_of_a_record_is_read_once_until_the_file_changes(tmp_path, monkeypatch):
    reads, read = [], run_record.read
    monkeypatch.setattr(run_record, "read", lambda path: (reads.append(path), read(path))[1])
    path = tmp_path / "run.json"
    path.write_text(run_record.dumps(long_doc()), encoding="utf-8")
    assert [run_manager._run_is_done("abc", tmp_path, {}) for _ in range(3)] == [True] * 3 and len(reads) == 1
    path.write_text(json.dumps({"run_id": "abc", "status": "running"}), encoding="utf-8")
    assert run_manager._run_is_done("abc", tmp_path, {}) is False and len(reads) == 2
    path.write_text("{", encoding="utf-8")
    assert run_manager._run_is_done("abc", tmp_path, {}) is True        # 깨진 기록은 전처럼 끝난 것이다


# ── 전문 ─────────────────────────────────────────────────────────────────
def test_only_a_call_whose_folder_is_known_gives_up_its_texts(tmp_path):
    said = "긴 답 " * 200
    (tmp_path / "nodes" / "007_w").mkdir(parents=True)
    (tmp_path / "nodes" / "007_w" / "prompt.txt").write_text("보낸 글", encoding="utf-8")
    (tmp_path / "nodes" / "007_w" / "output.txt").write_text(said, encoding="utf-8")
    full = {"node": "w#1", "status": "ok", "prompt_composed": "보낸 글", "output_raw": said, "output_parsed": {"a": 1}}
    alone = dict(full)
    run_record.lighten(alone)
    assert alone == full and not run_record.light(alone)
    short = {**full, "texts": {"folder": "007_w"}}
    run_record.lighten(short)
    assert run_record.light(short) and short["output_raw"] == said[:run_record.HEAD] and short["prompt_composed"] == "" and short["output_parsed"] is None
    assert short["texts"] == {"folder": "007_w", "cut": ["prompt", "output"]}
    brief = {**full, "output_raw": "예", "texts": {"folder": "007_w"}}
    run_record.lighten(brief)
    assert (brief["output_raw"], brief["output_parsed"], brief["texts"]["cut"]) == ("예", {"a": 1}, ["prompt"])        # 짧은 답은 그대로 전부다
    back = run_record.whole(tmp_path, short)
    assert (back["prompt_composed"], back["output_raw"]) == ("보낸 글", said) and not run_record.light(back)
    assert run_record.whole(tmp_path / "gone", short) is short
    for name in ("..", "../nodes/007_w", "007_w/..", "none", "", None, "con"):
        assert run_record.texts(tmp_path, name) is None


# ── 서버가 쥐고 있는 것 ───────────────────────────────────────────────────
def test_finished_runs_are_let_go_by_what_they_hold(monkeypatch):
    """끝난 run 의 사건을 서버가 끝없이 쥐고 있지 않는다 — 큰 스웜 몇이면 수백 MB 다. 마지막 하나는 언제나 남는다."""
    from backend import main

    manager = main.create_app().state.manager
    monkeypatch.setattr(manager, "KEEP_EVENTS", 100)
    monkeypatch.setattr(manager, "KEEP_DONE", 3)

    def finished(name, events):
        handle = run_manager.RunHandle(name)
        handle.events = [{"event": "e"}] * events
        handle.done.set()
        manager.handles[name] = handle
    finished("old", 10)
    manager.handles["live"] = run_manager.RunHandle("live")
    manager.handles["live"].events = [{"event": "e"}] * 500
    for name, events in (("a", 60), ("b", 30), ("c", 30)):
        finished(name, events)
    manager._prune_handles()
    assert list(manager.handles) == ["live", "b", "c"]
    finished("huge", 5000)
    manager._prune_handles()
    assert list(manager.handles) == ["live", "huge"]
    for n in range(5):
        finished(f"small{n}", 1)
    manager._prune_handles()
    assert list(manager.handles) == ["live", "small2", "small3", "small4"]


def test_a_run_of_this_server_is_not_read_again_from_its_heartbeat(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    for name in ("mine", "theirs"):
        folder = Path(tmp_path) / "2026-12-25" / f"run_{name}"
        folder.mkdir(parents=True)
        (folder / "live.json").write_text(json.dumps({"run_id": name, "started_at": 0}), encoding="utf-8")
    parsed, loads = [], json.loads
    monkeypatch.setattr(run_manager.json, "loads", lambda text, **kw: (parsed.append(text), loads(text, **kw))[1])
    assert [d["run_id"] for d in run_manager._disk_live_runs({"mine"})] == ["theirs"] and len(parsed) == 1

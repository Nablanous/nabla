"""도는 run 의 디스크 훑기(D642) - 끝난 폴더를 기억해 3초 폴링이 모든 run 폴더를 다시 보지 않아도 답이 같다.

`_disk_live_runs` 의 뜻(하트비트가 있고 `run.json` 이 없는 폴더, 하트비트 mtime 최신 50)은 그대로이고, 바뀐 것은 훑는 길이다: `os.scandir` 와
끝난 폴더의 기억(`run_manager._finished_dirs`, `FULL_RESCAN_SECONDS` 마다 버린다). 여기서는 run 의 시작 · 정상 끝 · 비정상 종료(주인 없는 하트비트) ·
같은 경로의 폴더를 지우고 다시 만든 경우 · 뿌리가 바뀐 경우를 잰다. 실제 프로세스는 이 시험 프로세스(살아 있는 주인)다.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from backend import procinfo, run_manager, session_state, storage


@pytest.fixture
def runs(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    root.mkdir()
    monkeypatch.setattr(storage, "runs_dir", lambda: root)
    monkeypatch.setattr(run_manager, "_finished_dirs", {})
    return root


def _start(runs: Path, rid: str, day: str = "2026-11-13", *, pid: int | None = None) -> Path:
    d = runs / day / f"run_{rid}"
    d.mkdir(parents=True, exist_ok=True)
    beat = {"run_id": rid, "pid": pid or os.getpid(), "pid_started_at": procinfo.self_started_at() if pid is None else 1.0,
            "pid_platform": sys.platform, "started_at": 0, "nodes": {}}
    (d / "live.json").write_text(json.dumps(beat), encoding="utf-8")
    return d


def _finish(d: Path, rid: str) -> None:
    (d / "run.json").write_text(json.dumps({"run_id": rid, "status": "ok"}), encoding="utf-8")


def _live_ids() -> set[str]:
    return {r["run_id"] for r in run_manager._disk_live_runs(set())}


def test_a_started_run_shows_and_a_finished_one_leaves_on_the_next_scan(runs):
    d = _start(runs, "a1")
    assert _live_ids() == {"a1"}
    _finish(d, "a1")
    assert _live_ids() == set()
    assert str(d) in run_manager._finished_dirs[os.path.normcase(os.path.abspath(runs))][1]


def test_a_finished_folder_is_not_looked_into_again(runs, monkeypatch):
    done = runs / "2026-11-12" / "run_old"
    done.mkdir(parents=True)
    _finish(done, "old")
    assert _live_ids() == set()
    looked: list[str] = []
    real = os.path.exists
    monkeypatch.setattr(run_manager.os.path, "exists", lambda p: (looked.append(str(p)), real(p))[1])
    _start(runs, "b1")
    assert _live_ids() == {"b1"}
    assert not any(str(done) in p for p in looked), "a remembered finished folder was checked again"


def test_a_folder_recreated_at_the_same_path_shows_after_the_full_rescan(runs, monkeypatch):
    """같은 경로를 지우고 하트비트만 둔 폴더로 다시 만들면(실제로는 run id 가 늘 새것이라 없는 길) 기억이 그 폴더를 가린다 - 안전판이 그 창을 30초로 묶는다."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(run_manager.time, "monotonic", lambda: clock["t"])
    d = _start(runs, "c1")
    _finish(d, "c1")
    assert _live_ids() == set()
    shutil.rmtree(d)
    _start(runs, "c1")
    clock["t"] += run_manager.FULL_RESCAN_SECONDS - 1
    assert _live_ids() == set()
    clock["t"] += 2
    assert _live_ids() == {"c1"}


def test_an_orphaned_heartbeat_is_still_closed_by_recovery(runs, monkeypatch):
    """주인이 죽은 하트비트(비정상 종료) - 훑기가 바뀌어도 복구는 그대로 불린다."""
    closed: list[str] = []
    monkeypatch.setattr("backend.run_recovery.recover", lambda run_dir: closed.append(Path(run_dir).name))
    monkeypatch.setattr(procinfo, "alive", lambda pid, started, platform=None: False)
    _start(runs, "dead", pid=999_999)
    assert _live_ids() == set()
    assert closed == ["run_dead"]


def test_each_runs_root_keeps_its_own_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(run_manager, "_finished_dirs", {})
    one, two = tmp_path / "one", tmp_path / "two"
    for root in (one, two):
        root.mkdir()
    monkeypatch.setattr(storage, "runs_dir", lambda: one)
    d = _start(one, "x1")
    _finish(d, "x1")
    assert _live_ids() == set()
    monkeypatch.setattr(storage, "runs_dir", lambda: two)
    _start(two, "x1")
    assert _live_ids() == {"x1"}, "a finished folder in another root must not hide this one"


def test_the_cap_counts_only_unfinished_heartbeats(runs):
    """50 상한은 아직 안 끝난 하트비트에만 건다 - 정리 못 한 끝난 폴더의 하트비트가 상한을 채워 도는 run 을 밀어내지 않는다."""
    live = _start(runs, "live")
    os.utime(live / "live.json", (1_000_000, 1_000_000))          # 조용한 노드 - 하트비트가 끝난 폴더들의 남은 하트비트보다 오래됐다
    for i in range(60):
        d = _start(runs, f"done{i:02d}", day="2026-11-14")
        _finish(d, f"done{i:02d}")
    assert _live_ids() == {"live"}


def test_session_state_lists_the_same_run_files_as_storage(runs):
    for i in range(5):
        _finish(_start(runs, f"r{i}", day=f"2026-11-0{i + 1}"), f"r{i}")
    _start(runs, "running")
    got = [Path(p) for p, _ in session_state._run_files(runs)]
    assert got == list(storage.iter_run_json(runs))


def test_mark_seen_reads_a_changed_run_file_again(runs, monkeypatch):
    """읽음 표시의 run.json 기억은 (수정 시각 · 크기)로 알아본다 - 대화 칸이 바뀐 파일은 다시 읽는다."""
    monkeypatch.setattr(session_state, "_run_chat_cache", {})
    d = runs / "2026-11-13" / "run_m1"
    d.mkdir(parents=True)
    path = d / "run.json"
    path.write_text(json.dumps({"run_id": "m1", "chat_session_id": "s1"}), encoding="utf-8")
    st = os.stat(path)
    assert session_state._run_chat(str(path), st) == ("m1", "s1")
    path.write_text(json.dumps({"run_id": "m1", "chat_session_id": "s22"}), encoding="utf-8")
    assert session_state._run_chat(str(path), os.stat(path)) == ("m1", "s22")

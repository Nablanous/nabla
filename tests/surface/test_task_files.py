"""Task 문서를 한꺼번에 읽는 자리(`backend/task_files.py`, D784) - 바뀌지 않은 파일은 다시 열지 않고, 바뀐 것은 다음 읽기에 바로 보인다."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend import session_state, task_board, task_files, tasks
from backend.memory import task_access
from backend.memory.models import Caller

A, B, C = ("task_" + letter * 32 for letter in "abc")
OLD = time.time() - 3600


@pytest.fixture
def folder(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(task_files, "_kept", ("", {}))
    monkeypatch.setattr(task_files, "_measured", float("-inf"))
    tasks.tasks_dir().mkdir(parents=True)
    return tasks.tasks_dir()


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    """연 파일의 줄기."""
    seen: list[str] = []
    real = task_files._read
    monkeypatch.setattr(task_files, "_read", lambda path: (seen.append(Path(path).stem), real(path))[1])
    return seen


def save(folder: Path, tid: str, *, at: float = OLD, **fields: Any) -> Path:
    """제품처럼 새 파일을 써서 바꿔 넣고 시각을 `at` 으로 맞춘다."""
    path = folder / f"{tid}.json"
    path.with_suffix(".new").write_text(json.dumps({"id": tid, "status": "running", **fields}), encoding="utf-8")
    os.utime(path.with_suffix(".new"), (at, at))
    os.replace(path.with_suffix(".new"), path)
    return path


def ids(found: tuple[dict[str, Any], set[str]]) -> set[str]:
    return set(found[0])


@pytest.fixture
def aged(monkeypatch):
    """Windows 의 `st_ctime_ns` 는 만든 시각이라 되돌릴 수 없다 - 방금 만든 시험 파일을 오래된 파일로 본다."""
    monkeypatch.setattr(task_files, "SETTLED_NS", -3_600_000_000_000)


def test_files_that_did_not_change_are_not_opened_again(folder, opened, aged):
    for tid in (A, B, C):
        save(folder, tid)
    assert ids(task_files.shared(folder)) == {A, B, C} and sorted(opened) == [A, B, C]
    del opened[:]
    assert ids(task_files.shared(folder)) == {A, B, C}
    assert [doc["id"] for _, doc in task_files.fresh(folder)] and opened == []
    save(folder, B, status="completed")
    assert task_files.shared(folder)[0][B]["status"] == "completed" and opened == [B]


def test_a_file_put_in_place_with_the_same_size_and_time_is_read_again(folder, opened, aged):
    """파일 번호가 다르다 - 상태만 바뀐 Task 는 글자 수까지 같을 수 있다(`running` · `waiting`)."""
    save(folder, A, status="running")
    task_files.shared(folder)
    before = os.stat(folder / f"{A}.json")
    path = save(folder, A, status="waiting")
    after = os.stat(path)
    assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
    assert task_files.shared(folder)[0][A]["status"] == "waiting"


def test_a_file_that_was_just_written_is_not_remembered(folder, opened):
    """시각의 눈금보다 짧은 사이에 제자리에서 두 번 고치면 표가 같다 - 가라앉을 때까지는 부를 때마다 연다."""
    path = save(folder, A, at=time.time(), status="running")
    task_files.shared(folder)
    stamp = os.stat(path)
    path.write_text(path.read_text(encoding="utf-8").replace("running", "waiting"), encoding="utf-8")
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert task_files.shared(folder)[0][A]["status"] == "waiting" and opened == [A, A]


def test_a_removed_task_goes_and_a_new_one_comes(folder, aged):
    save(folder, A)
    assert ids(task_files.shared(folder)) == {A}
    (folder / f"{A}.json").unlink()
    save(folder, B)
    assert ids(task_files.shared(folder)) == {B}


def test_the_list_hands_out_documents_that_can_be_changed(folder, aged):
    save(folder, A, runs=[{"run_id": "r1"}])
    first = dict((doc["id"], doc) for _, doc in task_files.fresh(folder))[A]
    first["runs"].append({"run_id": "made up"})
    first["status"] = "completed"
    assert task_files.fresh(folder)[0][1] == {"id": A, "status": "running", "runs": [{"run_id": "r1"}]}
    assert task_files.shared(folder)[0][A]["runs"] == [{"run_id": "r1"}]
    assert tasks.list_tasks()[0]["status"] == "running"


def test_a_file_that_could_not_be_read_is_told_apart_and_comes_back(folder, monkeypatch, aged):
    save(folder, A)
    save(folder, B)
    (folder / f"{C}.json").write_text("{ broken", encoding="utf-8")
    (folder / "task_folder.json").mkdir()
    (folder / "notes.json").write_text("{}", encoding="utf-8")
    real = task_files._read

    def busy(path: str) -> bytes:
        if Path(path).stem == B:
            raise PermissionError("in use")
        return real(path)

    monkeypatch.setattr(task_files, "_read", busy)
    docs, unreadable = task_files.shared(folder)
    assert set(docs) == {A} and unreadable == {B, C, "task_folder"}
    assert [doc["id"] for _, doc in task_files.fresh(folder)] == [A]
    monkeypatch.setattr(task_files, "_read", real)
    save(folder, C)
    assert ids(task_files.shared(folder)) == {A, B, C}


def test_a_document_with_another_id_is_nobodys(folder, aged):
    save(folder, A)
    (folder / f"{B}.json").write_text(json.dumps({"id": A}), encoding="utf-8")
    docs, unreadable = task_files.shared(folder)
    assert set(docs) == {A} and unreadable == set()
    assert [task["id"] for task in tasks.list_tasks()] == [A]


def test_more_text_than_it_keeps_is_still_read_right(folder, opened, monkeypatch, aged):
    monkeypatch.setattr(task_files, "KEPT_MAX", 200)
    for tid in (A, B, C):
        save(folder, tid, note="x" * 60)
    assert ids(task_files.shared(folder)) == {A, B, C}
    del opened[:]
    docs, _ = task_files.shared(folder)
    assert set(docs) == {A, B, C} and 0 < len(opened) < 3
    assert sum(len(file.raw) for file in task_files._kept[1].values()) <= 200


def test_two_data_folders_do_not_mix(tmp_path, monkeypatch, aged):
    for name, tid in (("one", A), ("two", B)):
        monkeypatch.setenv("NABLA_ROOT", str(tmp_path / name))
        tasks.tasks_dir().mkdir(parents=True)
        save(tasks.tasks_dir(), tid)
        assert [task["id"] for task in tasks.list_tasks()] == [tid]


def test_a_folder_that_cannot_be_listed_is_not_an_empty_one(folder, monkeypatch):
    save(folder, A)

    def refuse(_path):
        raise PermissionError("no")

    monkeypatch.setattr(task_files.os, "scandir", refuse)
    with pytest.raises(OSError):
        task_files.shared(folder)
    assert tasks.list_tasks() == [] and task_access._load_all_tasks() == {}      # 목록은 비고, 권한 판정은 닫힌다


def test_a_permission_taken_back_closes_the_next_read(folder, opened, aged):
    """기억한 문서로 판정하지 않는다 - 관리 책임이 넘어간 뒤의 첫 판정에서 옛 관리자가 닫힌다."""
    alpha = Caller(kind="agent", agent_id="personal:alpha", owner_agent_id="personal:alpha", session_id="s1")
    bravo = Caller(kind="agent", agent_id="personal:bravo", owner_agent_id="personal:bravo", session_id="s2")
    save(folder, A, manager="personal:alpha")
    save(folder, B, manager="personal:alpha")
    assert task_access.authorized_read_task_ids(alpha) == {A, B} and task_access.authorized_read_task_ids(bravo) == frozenset()
    del opened[:]
    save(folder, A, manager="personal:bravo")                                     # 글자 수와 시각이 같다
    assert task_access.authorized_read_task_ids(alpha) == {B} and task_access.authorized_read_task_ids(bravo) == {A}
    assert not task_access.evaluate_task_access(A, alpha).can_read and task_access.evaluate_task_access(A, bravo).can_write
    assert opened == [A]


def test_the_shared_list_is_the_list_and_makes_a_row_once(folder, opened, aged, monkeypatch):
    """화면이 몇 초마다 되풀이하는 목록(D827)도 `list_tasks()` 와 같고, 그대로인 파일의 줄은 다시 짓지 않는다. 바뀐 것 · 새것 · 지워진 것은 바로 보인다."""
    save(folder, A, created_at="2026-12-01T00:00:00Z", assignee={"squad_id": "crew"})                 # 옛 이름의 칸은 지금 이름으로 읽힌다
    save(folder, B, created_at="2026-12-03T00:00:00Z")
    (folder / f"{C}.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"id": C}).encode())                # `list_tasks` 가 열지 못하는 파일
    (folder / f"task_{'d' * 32}.json").write_text("{ broken", encoding="utf-8")
    (folder / f"task_{'e' * 32}.json").write_text(json.dumps({"id": A}), encoding="utf-8")
    first = tasks.shared_tasks()
    assert first == tasks.list_tasks() and [row["id"] for row in first] == [B, A]
    del opened[:]
    assert all(row is kept for row, kept in zip(tasks.shared_tasks(), first, strict=True)) and opened == []
    save(folder, A, created_at="2026-12-05T00:00:00Z", status="completed")
    (folder / f"{B}.json").unlink()
    assert [(row["id"], row["status"]) for row in tasks.shared_tasks()] == [(A, "completed")] and opened == [A]


@pytest.mark.skipif(os.name != "nt", reason="only Windows gives times and sizes with the names")
def test_a_screen_goes_by_the_listing_and_measures_each_file_now_and_then(folder, aged, monkeypatch):
    measured = []
    real = task_files._stamp
    monkeypatch.setattr(task_files, "_stamp", lambda st: measured.append(1) or real(st))
    for tid in (A, B):
        save(folder, tid, status="running")
    tasks.shared_tasks()
    del measured[:]
    assert len(tasks.shared_tasks()) == 2 and measured == []
    save(folder, A, status="waiting")                                       # 크기와 시각이 같다 - 목록만 봐서는 모른다
    assert task_files.shared(folder)[0][A]["status"] == "waiting", "a permission is never decided from the listing"
    save(folder, A, status="stopped")
    assert {row["status"] for row in tasks.shared_tasks()} == {"waiting", "running"}
    monkeypatch.setattr(task_files, "_measured", time.monotonic() - task_files.MEASURE_SECONDS)
    assert {row["status"] for row in tasks.shared_tasks()} == {"stopped", "running"}


def test_nobody_changes_the_documents_the_screens_share(folder, aged):
    """Inbox 목록 · 보드 · 세션 상태가 한 문서를 함께 읽는다. 하나가 제 칸을 얹거나 고치면 다른 화면이 그것을 본다."""
    doc = {"connection": "bot", "assignee": {"agent_id": "codex"}, "brief": {"task": "t"}, "approval": {"state": "approved"}, "created_at": "2026-12-01T00:00:00Z",
           "updated_at": "2026-12-01T00:00:00Z", "runs": [{"run_id": "r1", "kind": "initial"}]}
    save(folder, A, **{**doc, "status": "completed", "result": {"summary": "done"}})
    save(folder, B, **{**doc, "status": "running"})
    save(folder, C, **{**doc, "status": "requested", "source": {"kind": "run_request"}, "approval": {"state": "pending", "expires_at": "2026-12-02T00:00:00Z"}, "runs": []})
    shared = tasks.shared_tasks()
    service = tasks.TaskService(SimpleNamespace(view=lambda rid: {"run_id": rid, "status": "running", "active": True}))
    listed = asyncio.run(service.list())["tasks"]
    assert {row["id"] for row in listed} == {A, B, C} and all(row is not kept for row in listed for kept in shared)
    for row in listed:
        row["board"] = "only in the answer"
    task_board.list_view(task_board.collect())
    task_board.list_view(task_board.collect(refresh=False))
    session_state.snapshot()
    assert tasks.shared_tasks() == tasks.list_tasks(), "what the screens share is still what the files say"

"""가져오기 실패가 읽기 전용 파일과 교체된 폴더를 만날 때의 실제 작업 경계를 검사한다."""
from __future__ import annotations

import asyncio
import stat
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import project_add, projects


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    return tmp_path


async def _finished(manager, job_id):
    async with asyncio.timeout(5):
        while True:
            job = manager.get(job_id)
            if job["status"] in {"completed", "failed", "cancelled"}:
                return job
            await asyncio.sleep(0)


async def test_failed_clone_removes_read_only_files_it_created(isolated, monkeypatch):
    target = isolated / "download"

    async def fail_with_read_only_file(args, *, cwd, **kwargs):
        marker = cwd / "partial-object"
        marker.write_text("partial clone", encoding="utf-8")
        marker.chmod(stat.S_IREAD)
        return SimpleNamespace(returncode=1, stdout="", stderr="synthetic clone failure", timed_out=False)

    monkeypatch.setattr(project_add, "_run_command", fail_with_read_only_file)
    manager = project_add.ProjectAddManager()
    try:
        accepted = await manager.start({"source": "url", "path": str(target),
                                        "url": "https://example.invalid/owner/repo.git", "github_status": False})
        job = await _finished(manager, accepted["job_id"])
        assert job["status"] == "failed"
        assert job["cleanup"] == "Job-created folder removed"
        assert not target.exists()
        assert projects.list_projects() == []
    finally:
        await manager.close()


async def test_failed_clone_preserves_replacement_and_original_folder(isolated, monkeypatch):
    target, displaced = isolated / "download", isolated / "displaced-download"

    async def replace_before_failure(args, *, cwd, **kwargs):
        assert cwd == target and cwd.parent == isolated and not displaced.exists()
        (cwd / "partial-object").write_text("partial clone", encoding="utf-8")
        cwd.rename(displaced)
        cwd.mkdir()
        (cwd / "user-work").write_text("keep this", encoding="utf-8")
        return SimpleNamespace(returncode=1, stdout="", stderr="synthetic clone failure", timed_out=False)

    monkeypatch.setattr(project_add, "_run_command", replace_before_failure)
    manager = project_add.ProjectAddManager()
    try:
        accepted = await manager.start({"source": "url", "path": str(target),
                                        "url": "https://example.invalid/owner/repo.git", "github_status": False})
        job = await _finished(manager, accepted["job_id"])
        assert job["status"] == "failed" and "preserved" in job["cleanup"].lower()
        assert (target / "user-work").read_text(encoding="utf-8") == "keep this"
        assert (displaced / "partial-object").read_text(encoding="utf-8") == "partial clone"
        assert projects.list_projects() == []
    finally:
        await manager.close()


async def test_local_initialization_inspection_failure_preserves_existing_files(isolated, monkeypatch):
    target = isolated / "notes"
    target.mkdir()
    (target / "notes.txt").write_text("keep this", encoding="utf-8")

    async def unavailable(*args, **kwargs):
        raise OSError("synthetic private process detail")

    monkeypatch.setattr(project_add, "_run_command", unavailable)
    manager = project_add.ProjectAddManager()
    try:
        with pytest.raises(project_add.ProjectAddError, match="Could not inspect the existing folder with Git"):
            await manager.start({"source": "local", "path": str(target), "initialize": True})
        assert list(target.iterdir()) == [target / "notes.txt"]
        assert (target / "notes.txt").read_text(encoding="utf-8") == "keep this"
        assert projects.list_projects() == []
    finally:
        await manager.close()


def test_cleanup_verifies_plan_boundary_per_directory(isolated, monkeypatch):
    plan = project_add._validate({"source": "new", "path": str(isolated / "download")})
    project_add._prepare(plan)
    directory_count = 32
    for index in range(directory_count):
        directory = plan.path / str(index)
        directory.mkdir()
        for entry in range(4):
            (directory / str(entry)).write_bytes(b"partial")
    verify = project_add._verify
    verifications = 0

    def counted(current):
        nonlocal verifications
        verifications += 1
        return verify(current)

    monkeypatch.setattr(project_add, "_verify", counted)
    assert project_add._cleanup(plan) == "Job-created folder removed"
    assert not plan.path.exists()
    assert verifications <= 2 * directory_count + 3


async def test_cleanup_of_thousands_of_entries_does_not_stall_event_loop(isolated, monkeypatch):
    """정리는 루프 밖에서 돈다 - 정리가 시작된 뒤에 뛴 루프의 박동을 정리가 기다린다. 루프 위에서 돌면 그 박동은 오지 않는다.
    멈춘 시간으로 재지 않는다 - 바쁜 기계가 잠깐 멈춘 것과 구별되지 않는다."""
    target = isolated / "download"
    cleanup = project_add._cleanup
    started, beat = threading.Event(), threading.Event()
    heard = []

    def populate():
        for index in range(32):
            directory = target / str(index)
            directory.mkdir()
            for entry in range(64):
                (directory / str(entry)).write_bytes(b"partial")

    async def failed_clone(*args, **kwargs):
        await asyncio.to_thread(populate)
        return SimpleNamespace(returncode=1, stdout="", stderr="", timed_out=False)

    def observed_cleanup(plan):
        started.set()
        heard.append(beat.wait(10))
        return cleanup(plan)

    async def heart():
        while not started.is_set():
            await asyncio.sleep(0.005)
        beat.set()

    monkeypatch.setattr(project_add, "_run_command", failed_clone)
    monkeypatch.setattr(project_add, "_cleanup", observed_cleanup)
    manager = project_add.ProjectAddManager()
    beating = asyncio.create_task(heart())
    try:
        accepted = await manager.start({"source": "url", "path": str(target),
                                        "url": "https://example.invalid/owner/repo.git"})
        await asyncio.wait_for(manager._tasks[accepted["job_id"]], timeout=60)
        job = manager.get(accepted["job_id"])
        assert job["status"] == "failed" and job["cleanup"] == "Job-created folder removed"
        assert not target.exists()
        assert heard == [True], "Cleanup stalled the event loop"
    finally:
        started.set()
        await manager.close()
        await beating


@pytest.mark.parametrize("trigger", ["failure", "cancel", "close"])
async def test_cleanup_holds_reservation_until_worker_finishes(isolated, monkeypatch, trigger):
    target = isolated / "download"
    clone_started = asyncio.Event()
    cleanup_started, release_cleanup = threading.Event(), threading.Event()
    cleanup = project_add._cleanup
    loop_thread = threading.get_ident()
    worker_threads = []

    async def clone(*args, **kwargs):
        (target / "partial").write_bytes(b"partial")
        clone_started.set()
        if trigger != "failure":
            await asyncio.Event().wait()
        return SimpleNamespace(returncode=1, stdout="", stderr="", timed_out=False)

    def blocked_cleanup(plan):
        worker_threads.append(threading.get_ident())
        cleanup_started.set()
        if not release_cleanup.wait(5):
            return "Cleanup worker was not released"
        return cleanup(plan)

    monkeypatch.setattr(project_add, "_run_command", clone)
    monkeypatch.setattr(project_add, "_cleanup", blocked_cleanup)
    manager = project_add.ProjectAddManager()
    request = repeat = None
    try:
        accepted = await manager.start({"source": "url", "path": str(target),
                                        "url": "https://example.invalid/owner/repo.git"})
        job_id = accepted["job_id"]
        running = manager._tasks[job_id]
        await clone_started.wait()
        if trigger == "cancel":
            request = asyncio.create_task(manager.cancel(job_id))
        elif trigger == "close":
            request = asyncio.create_task(manager.close())
        assert await asyncio.to_thread(cleanup_started.wait, 5)
        assert len(worker_threads) == 1 and worker_threads[0] != loop_thread
        assert manager._reserved[job_id] == target and not running.done()
        if trigger != "close":
            with pytest.raises(project_add.ProjectAddError, match="reserved"):
                await manager.start({"source": "new", "path": str(target / "nested")})
        repeat = asyncio.create_task(manager.cancel(job_id))
        # 별도의 HTTP 취소나 종료 요청이 정리 스레드의 예약을 먼저 풀면 안 된다.
        await asyncio.sleep(0)
        assert not running.done() and manager._reserved[job_id] == target
        release_cleanup.set()
        await asyncio.wait_for(asyncio.gather(running, repeat, *([request] if request else [])), 5)
        job = manager.get(job_id)
        assert job["status"] == ("failed" if trigger == "failure" else "cancelled")
        assert job["cleanup"] == "Job-created folder removed"
        assert job_id not in manager._reserved and not target.exists()
    finally:
        release_cleanup.set()
        await manager.close()
        await asyncio.gather(*[task for task in (request, repeat) if task is not None], return_exceptions=True)


def test_cleanup_preserves_replaced_nested_directory(isolated, monkeypatch):
    plan = project_add._validate({"source": "new", "path": str(isolated / "download")})
    project_add._prepare(plan)
    nested, displaced = plan.path / "nested", isolated / "displaced"
    nested.mkdir()
    marker = nested / "partial"
    marker.write_bytes(b"original")
    lstat = Path.lstat
    inspections = 0

    def replace_before_removal(path, *args, **kwargs):
        nonlocal inspections
        if path == marker:
            inspections += 1
            if inspections == 2:
                info = lstat(path, *args, **kwargs)
                nested.rename(displaced)
                nested.mkdir()
                marker.write_bytes(b"user work")
                return info
        return lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", replace_before_removal)
    assert "preserved" in project_add._cleanup(plan).lower()
    assert marker.read_bytes() == b"user work"
    assert (displaced / "partial").read_bytes() == b"original"

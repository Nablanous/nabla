"""블록 하나의 파일 일을 이벤트 루프 밖에서 하는 자리(`file_work`, D851)."""
from __future__ import annotations

import asyncio
import threading

import pytest

from backend.executor import file_work


def test_the_work_is_done_off_the_loop_and_its_errors_come_back():
    async def go():
        here = threading.get_ident()
        assert await file_work.away(threading.get_ident) != here
        with pytest.raises(FileNotFoundError):
            await file_work.away(open, "C:/nowhere/at/all.txt")
        value, cancelled = await file_work.through(lambda a, b: a + b, 2, 3)
        assert (value, cancelled) == (5, None)
        with pytest.raises(ZeroDivisionError):
            await file_work.through(lambda: 1 / 0)
        file_work.aside(lambda: 1 / 0)              # 맡기고 기다리지 않는 일의 오류는 아무도 멈추지 않는다
        assert await file_work.away(lambda: "still working") == "still working"
    asyncio.run(go())


def test_a_cancel_does_not_lose_the_work_that_was_already_going():
    """끝난 호출의 답을 적는 사이에 중지가 와도 답은 남는다 — 취소는 일을 마친 뒤 돌려준다."""
    begun, go_on, done = threading.Event(), threading.Event(), []

    def work():
        begun.set()
        assert go_on.wait(10)
        done.append("written")
        return "kept"

    async def go():
        job = asyncio.ensure_future(file_work.through(work))
        await asyncio.to_thread(begun.wait, 10)
        job.cancel()
        await asyncio.sleep(0.05)
        job.cancel()                                # 두 번 와도 같다
        assert not job.done() and not done
        go_on.set()
        value, cancelled = await job
        assert value == "kept" and done == ["written"] and isinstance(cancelled, asyncio.CancelledError)
    asyncio.run(go())


def test_many_rows_are_worked_at_the_same_time_and_answered_in_their_order():
    both = threading.Barrier(2, timeout=10)         # 둘이 함께 와야 지나간다 — 하나씩 하면 여기서 깨진다

    def work(row):
        if row in (3, 4):
            both.wait()
        return row * 2
    assert file_work.together(work, range(40)) == [row * 2 for row in range(40)]
    assert file_work.together(lambda row: -row, [1, 2]) == [-1, -2] and file_work.together(work, []) == []
    with pytest.raises(ZeroDivisionError):
        file_work.together(lambda row: 1 / row, range(20))


def test_a_folder_that_holds_only_what_we_put_there_is_told_apart(tmp_path):
    assert file_work.only(tmp_path / "missing") and file_work.only(tmp_path)
    (tmp_path / "artifacts").mkdir()
    assert not file_work.only(tmp_path) and file_work.only(tmp_path, ("artifacts", "inputs"))
    file_work.write(tmp_path / "new" / "deep" / "notes.md", "가\nb\r\n")
    assert (tmp_path / "new" / "deep" / "notes.md").read_bytes() == "가\nb\r\n".encode("utf-8")
    assert not file_work.only(tmp_path, ("artifacts", "inputs"))
    file_work.write(tmp_path / "new" / "deep" / "notes.md", "shorter")
    assert (tmp_path / "new" / "deep" / "notes.md").read_text(encoding="utf-8") == "shorter"

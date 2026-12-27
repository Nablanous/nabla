"""Repository 락(`backend/repository_edit.py`)의 첫 사용 동시성과 경로 안전 거절.

2026-10-19: PC CI 의 `test_concurrent_new_skills_never_overwrite_the_winner[create]` 가 간헐적으로
`The Repository lock path cannot be used safely` 로 죽었다. 락 파일과 그 폴더를 처음 만드는 순간 두 스레드가 겹치면
`Path.resolve()` 가 `\\\\?\\` 접두사를 남기는 경우가 있어(CPython 3.12 의 `ntpath.realpath`) `safepath.inside` 가 정상 경로를
밖으로 읽었다. 이 파일은 (1) 첫 사용 때 여럿이 동시에 들어와도 모두 차례로 락을 얻는지, (2) 고친 뒤에도 링크 락 경로는
여전히 거절되는지를 잰다. `safepath.inside` 자체의 시험은 `tests/surface/test_path_boundaries.py` 에 있다.
"""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from backend import repository_edit

WRITERS = 8
ROUNDS = 80          # 고치기 전 코드에서 한 판이 실패할 확률이 대략 7% 라 80판이면 통과할 확률이 0.3% 안팎이다


def _link(target: Path, at: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(at))       # 개발자 모드가 꺼진 기계에서도 된다
    else:
        at.symlink_to(target, target_is_directory=True)


def test_first_use_lets_every_concurrent_writer_in_turn(tmp_path, monkeypatch):
    """데이터 폴더마다 락 폴더·파일을 처음 만드는 순간 여럿이 동시에 들어와도, 거절 없이 차례로 락을 얻는다."""
    for round_no in range(ROUNDS):
        root = tmp_path / f"data{round_no}"
        root.mkdir()
        monkeypatch.setenv("NABLA_ROOT", str(root))
        barrier = Barrier(WRITERS)
        order: list[tuple[str, int]] = []

        def writer(n: int) -> None:
            barrier.wait(timeout=10)
            with repository_edit.transaction():
                order.append(("in", n))
                time.sleep(0)                                   # 락이 없었다면 다른 쓰기가 여기로 끼어든다
                order.append(("out", n))

        with ThreadPoolExecutor(max_workers=WRITERS) as pool:
            for future in [pool.submit(writer, n) for n in range(WRITERS)]:
                future.result(timeout=30)                       # 첫 사용의 락 거절은 여기서 터진다
        assert [kind for kind, _ in order] == ["in", "out"] * WRITERS, order
        assert all(order[i][1] == order[i + 1][1] for i in range(0, len(order), 2)), order
        assert (root / "config" / "repository_bundles" / "edits.lock").is_file()


def test_a_linked_lock_folder_is_still_refused(tmp_path, monkeypatch):
    root = tmp_path / "data"
    (root / "config").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "config" / "repository_bundles"
    _link(outside, link)
    monkeypatch.setenv("NABLA_ROOT", str(root))
    try:
        with pytest.raises(repository_edit.DocumentConflict, match="cannot contain links"):
            with repository_edit.transaction():
                pass
        assert list(outside.iterdir()) == []                    # 링크 너머에 락 파일을 만들지 않았다
    finally:
        os.rmdir(link) if os.name == "nt" else link.unlink()


def test_a_linked_lock_file_is_still_refused(tmp_path, monkeypatch):
    root = tmp_path / "data"
    folder = root / "config" / "repository_bundles"
    folder.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere.lock"
    elsewhere.write_text("", encoding="utf-8")
    try:
        (folder / "edits.lock").symlink_to(elsewhere)
    except (OSError, NotImplementedError):
        pytest.skip("이 기계는 파일 심볼릭 링크를 만들 수 없다")
    monkeypatch.setenv("NABLA_ROOT", str(root))
    with pytest.raises(repository_edit.DocumentConflict, match="lock path cannot be used safely"):
        with repository_edit.transaction():
            pass
    assert elsewhere.read_text(encoding="utf-8") == ""

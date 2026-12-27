"""filelock.exclusive 의 호출별 대기 상한 — 생략하면 예전 계약(`_TIMEOUT_SEC`) 그대로다."""
from __future__ import annotations

import threading
import time

import pytest

from backend import filelock


def _hold(path, held, release):
    with filelock.exclusive(path):
        held.set()
        release.wait(10)


@pytest.fixture
def holder(tmp_path):
    path = tmp_path / "x.lock"
    held, release = threading.Event(), threading.Event()
    t = threading.Thread(target=_hold, args=(path, held, release))
    t.start()
    assert held.wait(5)
    yield path
    release.set()
    t.join(5)


def test_timeout_override_gives_up_quickly(holder):
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        with filelock.exclusive(holder, timeout=0.2):
            pytest.fail("락을 못 잡았는데 구역에 들어왔다")
    assert 0.15 <= time.monotonic() - started < 3.0


def test_default_timeout_is_still_the_module_constant(holder, monkeypatch):
    monkeypatch.setattr(filelock, "_TIMEOUT_SEC", 0.3)                    # tests/surface/test_platform_scope.py 가 쓰는 패치 방식
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        with filelock.exclusive(holder):
            pytest.fail("락을 못 잡았는데 구역에 들어왔다")
    assert 0.25 <= time.monotonic() - started < 3.0


def test_uncontended_lock_is_immediate(tmp_path):
    with filelock.exclusive(tmp_path / "free.lock", timeout=0.0):
        pass                                                              # 대기 0 이어도 비어 있으면 잡는다


def test_a_sub_second_limit_is_not_printed_as_zero(holder):
    with pytest.raises(TimeoutError, match="0.2초"):
        with filelock.exclusive(holder, timeout=0.2):
            pytest.fail("락을 못 잡았는데 구역에 들어왔다")

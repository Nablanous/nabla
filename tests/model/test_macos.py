"""macOS 의 시스템 라이브러리를 부르는 자리(`backend/_macos.py`). 앞의 시험은 라이브러리를 꾸며 어느 OS 에서나 돌고, 뒤의 시험은 진짜 맥에서만 돈다."""
from __future__ import annotations

import ctypes
import errno
import os
import struct
import subprocess
import sys

import pytest

from backend import _macos, procinfo, system_load

MAC = sys.platform == "darwin"
real = pytest.mark.skipif(not MAC, reason="needs the macOS system library")


class Library:
    """`sysctlbyname` 과 `proc_pidinfo` 를 흉내 낸다 - 답은 시험이 준다. errno 는 ctypes 의 것을 쓴다(진짜와 같은 길)."""

    def __init__(self, *, answers=(), info=None, code=0):
        self.answers, self.info, self.code, self.sizes = list(answers), info, code, []

    def sysctlbyname(self, name, buf, size, new, new_size):
        assert (new, new_size) == (None, 0) and isinstance(name, bytes)
        if buf is None:
            size._obj.value = 1000
            return 0
        self.sizes.append(size._obj.value)
        answer = self.answers.pop(0)
        if isinstance(answer, int):
            ctypes.set_errno(answer)
            return -1
        ctypes.memmove(buf, answer, len(answer))
        size._obj.value = len(answer)
        return 0

    def proc_pidinfo(self, pid, flavor, arg, buf, size):
        assert (flavor, arg, size) == (3, 0, 136)
        if self.info is None:
            ctypes.set_errno(self.code)
            return 0
        ctypes.memmove(buf, self.info, size)
        return size


def use(monkeypatch, **answers) -> Library:
    library = Library(**answers)
    monkeypatch.setattr(_macos, "_lib", lambda: library)
    return library


def test_an_answer_the_kernel_cut_is_asked_again_and_never_returned(monkeypatch):
    library = use(monkeypatch, answers=[errno.ENOMEM, b"whole table"])
    assert _macos.sysctl("net.inet.tcp.pcblist_n") == b"whole table"
    assert len(library.sizes) == 2 and all(size > 1000 for size in library.sizes)
    use(monkeypatch, answers=[errno.EPERM])
    with pytest.raises(OSError) as refused:
        _macos.sysctl("net.inet.tcp.pcblist_n")
    assert refused.value.errno == errno.EPERM
    use(monkeypatch, answers=[errno.ENOMEM] * 6)
    with pytest.raises(OSError):
        _macos.sysctl("net.inet.tcp.pcblist_n")


def test_a_number_is_four_or_eight_bytes(monkeypatch):
    use(monkeypatch, answers=[struct.pack("<i", 62), struct.pack("<Q", 17179869184), b"Darwin\0"])
    assert _macos.sysctl_int("kern.memorystatus_level") == 62
    assert _macos.sysctl_int("hw.memsize") == 17179869184
    with pytest.raises(OSError):
        _macos.sysctl_int("kern.ostype")


def bsdinfo(status: int, seconds: int, micros: int) -> bytes:
    """`struct proc_bsdinfo` 를 C 의 순서대로 - 앞의 열둘은 flags, status, xstatus, pid, ppid, uid, gid, ruid, rgid, svuid, svgid, 예약 칸이다."""
    raw = struct.pack("<12I16s32s5Ii2Q", 0, status, 0, 777, 1, 501, 20, 501, 20, 501, 20, 0, b"node", b"node", 9, 777, 0, 0, 0, 0, seconds, micros)
    assert len(raw) == 136
    return raw


def test_a_process_is_known_by_the_time_it_started(monkeypatch):
    use(monkeypatch, info=bsdinfo(2, 1_800_000_000, 250_000))
    assert _macos.process(777) == (True, 1_800_000_000.25)
    use(monkeypatch, info=bsdinfo(5, 1_800_000_000, 0))              # 좀비 - 끝났지만 부모가 거두지 않았다
    assert _macos.process(777) == (False, None)
    use(monkeypatch, code=errno.ESRCH)
    assert _macos.process(777) == (False, None)
    use(monkeypatch, code=errno.EPERM)                               # 다른 사용자의 프로세스 - 살았는지도 말하지 않는다
    assert _macos.process(777) == (None, None)


def test_the_load_reads_the_kernels_own_memory_level(monkeypatch):
    answers = {"kern.memorystatus_level": 25, "hw.memsize": 8 * 2**30}
    monkeypatch.setattr(_macos, "sysctl_int", answers.__getitem__)
    assert system_load._memory_bytes("darwin") == (8 * 2**30, 2 * 2**30)
    answers["kern.memorystatus_level"] = 0                            # 아직 재지 않은 값이다 - 꽉 찬 것으로 읽지 않는다
    assert system_load._memory_bytes("darwin") is None
    monkeypatch.setattr(_macos, "cpu_ticks", lambda: (30, 20, 940, 10))
    assert system_load._cpu_times("darwin") == (940, 1000)


@pytest.mark.skipif(MAC, reason="the library is there")
def test_elsewhere_the_module_imports_and_every_question_is_an_oserror():
    for ask in (lambda: _macos.sysctl("hw.memsize"), lambda: _macos.process(1), lambda: _macos.image(1), _macos.cpu_ticks):
        with pytest.raises(OSError):
            ask()


@real
def test_this_mac_answers_every_question():
    level, total = _macos.sysctl_int("kern.memorystatus_level"), _macos.sysctl_int("hw.memsize")
    assert 0 < level <= 100 and total > 2**30
    assert len(_macos.cpu_ticks()) == 4 and _macos.cpu_ticks()[2] > 0
    assert os.path.samefile(_macos.image(os.getpid()), os.path.realpath(sys.executable))
    child = subprocess.Popen(["/bin/sleep", "30"])
    try:
        alive, started = _macos.process(child.pid)
        assert alive is True and started >= procinfo.started_at(os.getpid())
        child.kill()
        for _ in range(500):                                          # 거두기 전 - 좀비는 죽은 것이다
            if _macos.process(child.pid) == (False, None):
                break
            import time

            time.sleep(0.01)
        else:
            pytest.fail("the killed child still counts as alive")
    finally:
        child.kill()
        child.wait()
    assert _macos.process(child.pid) == (False, None)
    assert _macos.process(1)[0] is not False                          # launchd - 볼 수 없어도 죽었다고 하지 않는다

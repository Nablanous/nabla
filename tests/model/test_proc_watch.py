"""도는 CLI 를 지켜보기(D850, `backend/proc_watch.py`) — 언제 알리는가, 얼마나 쓰는가, CPU 를 언제 양보하는가. 벤더 CLI 대신 작은 파이썬 프로세스를 띄운다."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import pytest

from _paths import REPO_ROOT
from backend import _winexec, proc_watch
from backend.executor import acp
from backend.executor.adapters import cli_common
from backend.executor.adapters.cli_common import clean_env

HOLD_MB = 48
# 자식 하나가 메모리를 쥔 뒤에 우선순위를 한 줄로 적고, 끝내 줄 때까지 기다린다. 이 프로세스가 죽으면 자식의 입력이 닫혀 자식도 끝난다
GRANDCHILD = f"import sys; held = bytearray({HOLD_MB} << 20); held[::4096] = b'x' * len(held[::4096]); print('held', flush=True); sys.stdin.read()"
CHILD = f"""
import os, subprocess, sys, time
if os.name == "nt":
    import ctypes
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    rank = kernel.GetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()))
else:
    rank = os.getpriority(os.PRIO_PROCESS, 0)
kid = subprocess.Popen([sys.executable, "-c", {GRANDCHILD!r}], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
kid.stdout.readline()
print(rank, flush=True)
time.sleep(120)
"""


class Seen(proc_watch.Watch):
    def __init__(self, gentle=False):
        self.gentle, self.told, self.procs, self.peak = gentle, [], [], None
        self.up = asyncio.Event()

    def started(self, proc):
        self.told.append("started")
        self.procs.append(proc)

    def spoke(self, proc):
        self.told.append("spoke")
        self.up.set()

    def ended(self, proc):
        self.told.append("ended")
        self.peak = proc.peak()


def _ranks(pids):
    """그 프로세스들의 우선순위 부류(Windows)."""
    import ctypes

    kernel = _winexec._kernel32()
    kernel.GetPriorityClass.argtypes = (ctypes.c_void_p,)
    out = []
    for pid in pids:
        handle = kernel.OpenProcess(_winexec._PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        out.append(kernel.GetPriorityClass(handle))
        kernel.CloseHandle(handle)
    return out


@pytest.mark.skipif(os.name != "nt", reason="Windows priority classes")
def test_only_local_pytest_yields_cpu_to_other_work():
    probe = """
import pytest, subprocess, sys
import psutil

class Probe:
    def pytest_sessionstart(self):
        from backend.executor.adapters.cli_common import clean_env
        code = "import psutil; print(int(psutil.Process().nice()))"
        child = subprocess.check_output([sys.executable, "-c", code], env=clean_env())
        print("ranks", int(psutil.Process().nice()), int(child))

sys.exit(pytest.main(["-s", "--collect-only", "-q", sys.argv[1]], plugins=[Probe()]))
"""

    def ranks(actions):
        env = {k: v for k, v in clean_env().items() if not k.startswith("PYTEST_XDIST_")}
        env.pop("PYTEST_ADDOPTS", None)
        env.pop("GITHUB_ACTIONS", None)
        if actions:
            env["GITHUB_ACTIONS"] = "true"
        # 두 경우 모두 바깥 pytest 의 우선순위를 물려받지 않고 보통에서 시작한다.
        result = subprocess.run(
            [sys.executable, "-c", probe, __file__], cwd=REPO_ROOT, env=env,
            creationflags=subprocess.NORMAL_PRIORITY_CLASS, capture_output=True, timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return [int(x) for x in result.stdout.split(b"ranks ")[1].splitlines()[0].split()]

    local, ci = ranks(False), ranks(True)
    assert local == [_winexec.BELOW_NORMAL_PRIORITY_CLASS] * 2
    assert ci == [_winexec.NORMAL_PRIORITY_CLASS] * 2


def test_nobody_watching_means_nothing_changes():
    assert proc_watch.begin(os.getpid()) is None
    with proc_watch.watching(Seen()):
        assert proc_watch.begin(None) is None
        with proc_watch.watching(None):                         # 지켜보는 일꾼 안에서도 지켜보기를 끌 수 있다
            assert proc_watch.begin(os.getpid()) is None


def test_a_watcher_is_told_once_and_its_trouble_stays_its_own():
    class Broken(Seen):
        def started(self, proc):
            super().started(proc)
            raise RuntimeError("the watcher broke")
    watch = Broken()
    with proc_watch.watching(watch):
        proc = proc_watch.begin(4242)
    proc.spoke()
    proc.spoke()
    proc.end()
    proc.end()
    proc.step_back(True)
    assert watch.told == ["started", "spoke", "ended"] and proc.memory() is None and proc.peak() is None and proc.use() is None


def test_a_command_line_agent_is_watched_from_start_to_end(tmp_path):
    """뜬 때와 첫 줄과 끝, 그리고 자식까지 더한 메모리. Windows 에서는 보통 우선순위로 뜨고 양보는 뒤에 정한다 — 낮춰 띄우면 CPU 가 꽉 찬 PC 에서 첫 줄도 못 낸다."""
    # 로컬 pytest 는 CPU 를 양보하지만, 이 시험은 보통 우선순위의 부모에서 CLI 를 띄워야 한다.
    if os.name == "nt":
        code = """
import runpy, sys
from pathlib import Path
sys.path.insert(0, str(Path("tests").resolve()))
runpy.run_path(sys.argv[1])["_check_cli_watch"](Path(sys.argv[2]))
"""
        subprocess.run(
            [sys.executable, "-c", code, __file__, str(tmp_path)], cwd=REPO_ROOT, env=clean_env(),
            creationflags=subprocess.NORMAL_PRIORITY_CLASS, check=True, timeout=120,
        )
    else:
        _check_cli_watch(tmp_path)


def _check_cli_watch(tmp_path):
    async def main():
        watch = Seen(gentle=True)

        async def call():
            with proc_watch.watching(watch):
                return await cli_common.run_cli([sys.executable, "-c", CHILD], cwd=tmp_path, env=clean_env(), timeout=100, on_line=said.append)
        said: list[str] = []
        job = asyncio.create_task(call())
        await asyncio.wait_for(watch.up.wait(), 40)
        used = await asyncio.to_thread(proc_watch.measure, watch.procs)
        if os.name == "nt":
            proc, pids = watch.procs[0], watch.procs[0]._tree.pids()
            proc.step_back(True)
            low = _ranks(pids)
            proc.step_back(False)
            assert len(pids) >= 2 and set(low) == {_winexec.BELOW_NORMAL_PRIORITY_CLASS} and set(_ranks(pids)) == {_winexec.NORMAL_PRIORITY_CLASS}
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        return watch, said, used
    watch, said, used = asyncio.run(main())
    assert watch.told == ["started", "spoke", "ended"] and int(said[0]) == (_winexec.NORMAL_PRIORITY_CLASS if os.name == "nt" else proc_watch.NICE)
    use = used[watch.procs[0]]
    assert use.memory > HOLD_MB << 20                           # 자식이 쥔 것까지 센다
    assert (watch.peak >= use.memory and use.cpu > 0) if os.name == "nt" else use.cpu is None
    assert watch.procs[0].memory() is None and proc_watch.measure(watch.procs) == {}        # 끝난 것은 0 이 아니라 모르는 것이다


def test_an_agent_that_keeps_its_line_open_is_watched_too(tmp_path):
    async def main():
        watch = Seen()
        with proc_watch.watching(watch):
            conn = await acp.AcpConnection.open([sys.executable, "-c", "print('{}', flush=True); import sys; sys.stdin.read()"], cwd=tmp_path, env=clean_env())
        await asyncio.wait_for(watch.up.wait(), 40)
        await conn.close()
        return watch.told
    assert asyncio.run(main()) == ["started", "spoke", "ended"]


# ── 여러 호출이 함께 쓰는 프로세스(D853) ─────────────────────────────────
class _Tree:
    """나무를 세는 손잡이의 모형 — 시험이 적는 만큼 쓴다."""

    now = most = cpu = 0

    def __init__(self):
        self.backs = []

    def memory(self):
        return self.now, self.most

    def cpu_seconds(self):
        return self.cpu

    def step_back(self, back):
        self.backs.append(back)


def _shared():
    """(함께 쓰는 프로세스, 그 나무, 그것을 끝내는 손잡이, 거기 드는 법)."""
    crowd, tree = proc_watch.Crowd(), _Tree()
    with proc_watch.watching(crowd):
        proc = proc_watch.begin(os.getpid(), tree)

    def join(watch):
        with proc_watch.watching(watch):
            return crowd.join()
    return crowd, tree, proc, join


def test_calls_that_share_a_process_each_see_their_own_part():
    crowd, tree, proc, join = _shared()
    one, two = Seen(), Seen()
    tree.now, tree.most = 30, 90
    first = join(one)
    assert one.told == ["started"] and one.procs == [first] and first.pid == proc.pid and first.use() == (30, 0.0)
    tree.cpu = 4.0                                              # 혼자 있는 동안 쓴 것은 모두 제 것이다
    assert first.use().cpu == 4.0
    second = join(two)
    tree.now, tree.cpu = 80, 10.0
    assert first.use() == (40, 7.0) and second.use() == (40, 3.0) and second.among == 2
    second.spoke()
    second.spoke()
    second.end()
    assert two.told == ["started", "spoke", "ended"] and two.peak == 40 and second.use() is None        # 끝날 때까지는 제 몫의 가장 많았던 때를 읽는다
    tree.cpu = 11.0
    assert first.use() == (80, 8.0) and first.memory() == (80, 80) and len(crowd) == 1
    proc.end()
    assert first.use() is None and first.memory() is None and join(Seen()) is None and one.told == ["started"]        # 프로세스가 끝나면 몫도 모르는 것이다


def test_a_call_nobody_watches_takes_no_part():
    crowd, tree, _proc, _join = _shared()
    assert crowd.join() is None and len(crowd) == 0


def test_the_priority_of_a_shared_process_belongs_to_everyone_in_it():
    _crowd, tree, proc, join = _shared()
    first, second = join(Seen()), join(Seen())
    first.step_back(True)
    second.step_back(True)
    first.end()                                                 # 나가는 호출은 남은 호출들의 양보를 거두지 않는다
    assert tree.backs == [True]
    second.step_back(False)
    assert tree.backs == [True, False]


# ── 다른 OS 에서 재는 법 ─────────────────────────────────────────────────
def _proc_folder(root, pid, parent, resident, shared, name="node"):
    folder = root / str(pid)
    folder.mkdir()
    (folder / "stat").write_text(f"{pid} ({name}) S {parent} 1 1 0", encoding="utf-8")
    (folder / "statm").write_text(f"999 {resident} {shared} 1 0 1 0", encoding="ascii")


def test_linux_adds_up_the_whole_tree_without_what_is_shared(tmp_path):
    _proc_folder(tmp_path, 10, 1, 100, 40, name="claude (x) y")         # 이름에 괄호와 빈칸
    _proc_folder(tmp_path, 11, 10, 50, 10)
    _proc_folder(tmp_path, 12, 11, 7, 9)                                # 나눠 쓰는 쪽이 더 많이 잡혀도 음수가 되지 않는다
    _proc_folder(tmp_path, 20, 1, 500, 0)
    (tmp_path / "13").mkdir()                                           # 훑는 사이에 끝난 것
    (tmp_path / "meminfo").write_text("", encoding="ascii")
    table = proc_watch._table("linux", tmp_path, page=4096)
    assert table == {10: (1, 60 * 4096), 11: (10, 40 * 4096), 12: (11, 0), 20: (1, 500 * 4096)}
    children = {1: [10, 20], 10: [11], 11: [12, 10]}                    # 돌고 도는 부모 자식이라도 한 번씩만 센다
    assert proc_watch._sum(table, children, 10) == 100 * 4096


def test_a_mac_is_measured_with_ps(monkeypatch):
    def ps(args, **kw):
        assert args[0] == "/bin/ps" and kw["timeout"] == proc_watch.PS_TIMEOUT_S
        return subprocess.CompletedProcess(args, 0, stdout="  10     1  2048\n  11    10  1024\n", stderr="")
    monkeypatch.setattr(proc_watch.subprocess, "run", ps)
    assert proc_watch._table("darwin") == {10: (1, 2048 * 1024), 11: (10, 1024 * 1024)} and proc_watch._table("aix") == {}


def test_the_parts_of_a_shared_process_add_up_to_it_where_the_whole_table_is_read(monkeypatch):
    crowd, _tree, _proc, join = _shared()
    rows = [join(Seen()), join(Seen())]
    monkeypatch.setattr(proc_watch._winexec, "WINDOWS", False)
    monkeypatch.setattr(proc_watch, "_table", lambda: {os.getpid(): (1, 100), 999_999: (os.getpid(), 20)})
    assert proc_watch.measure(rows) == {row: (60, None) for row in rows}


@pytest.mark.skipif(os.name == "nt", reason="Windows asks each tree for its own total")
def test_a_computer_that_cannot_be_read_leaves_the_weight_unknown(monkeypatch):
    def broken(*a, **k):
        raise subprocess.TimeoutExpired("ps", 5)
    monkeypatch.setattr(proc_watch, "_table", broken)
    with proc_watch.watching(Seen()):
        assert proc_watch.measure([proc_watch.begin(os.getpid())]) == {}

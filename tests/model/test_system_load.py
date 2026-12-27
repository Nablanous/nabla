"""이 PC 의 부하(D559) — 판정 표, 잰 값 읽기, `nvidia-smi` 다루기.

실제 PC 의 값은 환경마다 다르므로 판정은 순수 함수(`judge`)로 잰다. 메모리 · CPU 를 실제로 읽는 시험은 값의 범위만 본다.
"""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from backend import system_load
from backend.system_load import judge

# conftest 가 시험마다 봉인하기 전의 진짜 함수 — import 때 잡아 둔다
_REAL_QUERY = system_load._query_gpus


def memory(used, available=20.0, total=62.0):
    return {"total_gb": total, "available_gb": available, "used_percent": used}


def cpu(used, logical=16):
    return {"logical": logical, "used_percent": used}


def gpu(used=4.0, vram=30.0):
    return [{"name": "fixture", "used_percent": used, "memory_used_percent": vram}]


@pytest.mark.parametrize("mem,processor,gpus,state,can_start,limited", [
    # 여유: 메모리 몫 (20-2)/1 = 18, CPU 몫 16×0.9/0.5 = 28 → 작은 쪽
    (memory(50), cpu(10), gpu(), "normal", 18, []),
    (memory(50, available=4.5), cpu(10), gpu(), "normal", 2, []),
    # warning 은 하나씩
    (memory(80), cpu(10), gpu(), "warning", 1, ["memory"]),
    (memory(50), cpu(75), gpu(), "warning", 1, ["cpu"]),
    # critical 은 끝나기를 기다린다 — 다른 쪽이 넉넉해도 0
    (memory(92), cpu(10), gpu(), "critical", 0, ["memory"]),
    (memory(50), cpu(92), gpu(), "critical", 0, ["cpu"]),
    (memory(92), cpu(92), gpu(), "critical", 0, ["memory", "cpu"]),
    # 문턱 바로 아래
    (memory(79.9), cpu(74.9), gpu(84.9, 84.9), "normal", 8, []),
    # warning 인데 메모리 몫이 없으면 0 — 하나도 안 들어간다
    (memory(85, available=2.5), cpu(10), gpu(), "warning", 0, ["memory"]),
    # 8GB PC: 사람의 앱 몫은 전체의 8% 다 — 브라우저를 켜 둔 채 1.3GB 만 비어도 하나는 시작한다(전에는 3GB 가 있어야 했다)
    (memory(64, available=2.8, total=7.8), cpu(10, 8), None, "normal", 2, []),
    (memory(74, available=2.0, total=7.8), cpu(10, 8), None, "normal", 1, []),
    (memory(83.3, available=1.3, total=7.8), cpu(10, 8), None, "warning", 1, ["memory"]),
    (memory(84.6, available=1.2, total=7.8), cpu(10, 8), None, "warning", 0, ["memory"]),
    # 16GB PC
    (memory(81.6, available=2.9, total=15.8), cpu(10, 8), None, "warning", 1, ["memory"]),
    (memory(88.6, available=1.8, total=15.8), cpu(10, 8), None, "warning", 0, ["memory"]),
])
def test_the_state_and_how_many_more_fit(mem, processor, gpus, state, can_start, limited):
    assert judge(mem, processor, gpus) == {"state": state, "can_start": can_start, "limited_by": limited}


@pytest.mark.parametrize("total", [4.0, 7.8, 15.8, 25.0, 31.7, 61.7, 127.8])
def test_the_smaller_reserve_never_starts_less_than_before(total):
    """2GB 를 고정으로 남기던 셈(D568 의 첫 판)과 견준다 — 작은 PC 는 더 일찍 시작하고, 큰 PC 의 수는 하나 들어가고 말고의 자리 말고는 그대로다."""
    for tenth in range(1, int(total * 10)):
        free = tenth / 10
        used = round(100 * (total - free) / total, 1)
        before = 0 if used >= 92 else min(max(0, int(free - 2.0 + 1e-9)), 1 if used >= 80 else 999)
        now = judge(memory(used, free, total), None, None)["can_start"]
        assert now >= before
        if total >= 25:
            assert now == before or (before, now) == (0, 1)


def test_a_full_gpu_is_reported_but_does_not_stop_a_cli():
    """벤더 CLI 는 GPU 를 거의 안 쓴다 — 게임이나 로컬 모델이 VRAM 을 채워도 warning 까지는 수를 줄이지 않는다."""
    assert judge(memory(50), cpu(10), gpu(vram=90.0)) == {"state": "warning", "can_start": 18, "limited_by": ["gpu"]}
    assert judge(memory(50), cpu(10), gpu(used=98.0)) == {"state": "critical", "can_start": 1, "limited_by": ["gpu"]}


@pytest.mark.parametrize("gpus", [None, [], [{"name": "x", "used_percent": None, "memory_used_percent": None}]])
def test_an_unmeasured_gpu_changes_nothing(gpus):
    assert judge(memory(50), cpu(10), gpus) == {"state": "normal", "can_start": 18, "limited_by": []}


def test_nothing_measured_is_unknown_not_free():
    assert judge(None, None, None) == {"state": "unknown", "can_start": None, "limited_by": []}
    assert judge(None, None, gpu()) == {"state": "unknown", "can_start": None, "limited_by": []}


def test_one_measurement_is_enough_to_judge():
    assert judge(memory(50), None, None)["can_start"] == 18
    assert judge(None, cpu(50), None)["can_start"] == 16


def test_work_that_steps_aside_for_others_does_not_count_as_busy():
    """우선순위가 낮은 일은 보통의 일이 오면 비켜 준다 — 그것이 CPU 를 다 써도 새 일을 막지 않는다."""
    assert judge(memory(50), {**cpu(100), "low_priority_percent": 97.0}, gpu()) == {"state": "normal", "can_start": 18, "limited_by": []}
    assert judge(memory(50), {**cpu(100), "low_priority_percent": 20.0}, None) == {"state": "warning", "can_start": 1, "limited_by": ["cpu"]}
    assert judge(memory(50), {**cpu(95), "low_priority_percent": None}, None)["can_start"] == 0         # 못 쟀으면 모두 보통의 일로 센다


def test_gpu_csv_is_read_as_it_is_printed():
    text = "NVIDIA GeForce RTX 5080, 4, 13859, 16303\nCard, with comma, 50, 1000, 2000\nNVIDIA Odd, [N/A], [N/A], 8192\nbroken line\n"
    assert system_load._parse_gpus(text) == [
        {"name": "NVIDIA GeForce RTX 5080", "used_percent": 4.0, "memory_used_percent": 85.0},
        {"name": "Card, with comma", "used_percent": 50.0, "memory_used_percent": 50.0},
        {"name": "NVIDIA Odd", "used_percent": None, "memory_used_percent": None},
    ]


def test_no_nvidia_smi_means_the_gpu_was_not_measured(monkeypatch):
    monkeypatch.setattr(system_load, "_query_gpus", _REAL_QUERY)
    monkeypatch.setattr(system_load.shutil, "which", lambda name: None)
    assert system_load._gpus() is None


@pytest.mark.parametrize("fail", [subprocess.TimeoutExpired("nvidia-smi", 4), OSError("gone"), RuntimeError("unsafe shim")])
def test_a_gpu_query_that_fails_is_unmeasured(monkeypatch, fail):
    from backend.executor.adapters import cli_common

    def boom(*_args, **_kwargs):
        raise fail

    monkeypatch.setattr(system_load.shutil, "which", lambda name: "nvidia-smi")
    monkeypatch.setattr(cli_common, "run_sync", boom)
    assert _REAL_QUERY() is None


def test_a_gpu_query_that_exits_nonzero_is_unmeasured(monkeypatch):
    from backend.executor.adapters import cli_common

    monkeypatch.setattr(system_load.shutil, "which", lambda name: "nvidia-smi")
    monkeypatch.setattr(cli_common, "run_sync", lambda *_a, **_k: subprocess.CompletedProcess([], 9, "NVIDIA-SMI has failed", ""))
    assert _REAL_QUERY() is None


def test_the_gpu_query_gets_a_stripped_environment(monkeypatch):
    """자식 프로세스에는 토큰 · DB 주소를 넘기지 않는다(`clean_env`). 값은 시험이 지은 표지다."""
    from backend.executor.adapters import cli_common

    seen = {}
    monkeypatch.setenv("NABLA_API_TOKEN", "synthetic-marker")
    monkeypatch.setenv("NABLA_DATABASE_URL", "synthetic-marker")
    monkeypatch.setattr(system_load.shutil, "which", lambda name: "nvidia-smi")

    def capture(args, *, timeout, env=None, cwd=None):
        seen["env"] = env
        return subprocess.CompletedProcess(args, 0, "Card, 1, 2, 4\n", "")

    monkeypatch.setattr(cli_common, "run_sync", capture)
    assert _REAL_QUERY() == [{"name": "Card", "used_percent": 1.0, "memory_used_percent": 50.0}]
    assert seen["env"] is not None, "env=None 이면 부모 환경을 통째로 물려받는다"
    assert "synthetic-marker" not in seen["env"].values()


def test_the_gpu_is_queried_once_within_the_cache_window(monkeypatch):
    calls = []
    monkeypatch.setattr(system_load, "_query_gpus", lambda: calls.append(1) or gpu())
    clock = [1000.0]
    monkeypatch.setattr(system_load.time, "monotonic", lambda: clock[0])
    assert system_load._gpus() == gpu()
    clock[0] += system_load.GPU_CACHE_S - 0.1
    assert system_load._gpus() == gpu()
    assert len(calls) == 1
    clock[0] += 0.2
    system_load._gpus()
    assert len(calls) == 2


def test_linux_readers_use_proc(tmp_path):
    (tmp_path / "meminfo").write_text("MemTotal:       16384 kB\nMemFree:  100 kB\nMemAvailable:    8192 kB\n", encoding="ascii")
    (tmp_path / "stat").write_text("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 1 1 1\n", encoding="ascii")
    assert system_load._memory_bytes("linux", tmp_path) == (16384 * 1024, 8192 * 1024)
    assert system_load._cpu_times("linux", tmp_path) == (800, 1000)


def test_linux_adds_up_low_priority_work_by_itself(tmp_path):
    (tmp_path / "stat").write_text("cpu  100 40 100 700 100 0 0 0 0 0\ncpu0 1 1 1 1\n", encoding="ascii")
    assert system_load._low_times("linux", tmp_path) == {"nice": (True, 40)}
    assert system_load._low_times("linux", tmp_path / "gone") is None and system_load._low_times("freebsd14") is None


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows is asked about every process")
def test_windows_tells_low_priority_work_from_the_rest():
    plain, lowered = (subprocess.Popen(["sort.exe"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, creationflags=priority | subprocess.CREATE_NO_WINDOW)
                      for priority in (subprocess.NORMAL_PRIORITY_CLASS, subprocess.BELOW_NORMAL_PRIORITY_CLASS))
    try:
        found = {pid: row for (pid, _), row in system_load._low_times().items()}
        assert found[plain.pid][0] is False and found[lowered.pid][0] is True and all(spent >= 0 for _, spent in found.values())
    finally:
        for child in (plain, lowered):
            child.communicate(timeout=30)


def test_only_what_low_priority_work_used_between_two_readings_counts():
    before = {"editor": (False, 500), "backup": (True, 100), "gone": (True, 40)}
    after = {"editor": (False, 900), "backup": (True, 160), "new": (True, 30)}
    assert system_load._low_spent(before, after) == 90
    assert system_load._low_spent(None, after) is None and system_load._low_spent(before, None) is None
    assert system_load._shares((0, 0), (20, 100), 60) == (80.0, 60.0) and system_load._shares((0, 0), (20, 100), None) == (80.0, None)
    assert system_load._shares((0, 0), (20, 100), 95) == (80.0, 80.0)          # 두 값을 재는 때가 조금 어긋나도 바쁜 것보다 많지는 않다


def test_a_missing_memavailable_is_unmeasured(tmp_path):
    (tmp_path / "meminfo").write_text("MemTotal: 16384 kB\n", encoding="ascii")
    assert system_load._memory_bytes("linux", tmp_path) is None


@pytest.mark.parametrize("platform", ["openbsd7", "freebsd14"])
def test_an_unsupported_platform_is_unmeasured(platform):
    assert system_load._memory_bytes(platform) is None
    assert system_load._cpu_times(platform) is None


@pytest.mark.skipif(sys.platform not in ("win32", "linux", "darwin"), reason="this platform has no reader")
def test_this_computer_can_be_measured():
    doc = system_load.snapshot()
    assert doc["memory"]["total_gb"] > 0 and 0 <= doc["memory"]["available_gb"] <= doc["memory"]["total_gb"]
    assert 0 <= doc["memory"]["used_percent"] <= 100
    assert doc["cpu"] is None or (doc["cpu"]["logical"] >= 1 and 0 <= doc["cpu"]["used_percent"] <= 100)
    assert doc["state"] in (*system_load.STATES, system_load.UNKNOWN)
    assert isinstance(doc["can_start"], int) and doc["measured_at"].endswith("Z")
    json.dumps(doc)


def test_the_pressure_a_swarm_reads_is_in_gb_and_says_what_it_does_not_know(monkeypatch):
    """스웜이 하나를 더 띄울지 정할 때 읽는 값(D850) — 못 잰 칸은 None 이다."""
    gb = 2**30
    monkeypatch.setattr(system_load, "_memory_bytes", lambda: (64 * gb, 16 * gb))
    monkeypatch.setattr(system_load, "_commit_bytes", lambda: (78 * gb, 4 * gb))
    monkeypatch.setattr(system_load.sampler, "latest", lambda: {"cpu": {"used_percent": 42.0, "low_priority_percent": 30.0}})
    monkeypatch.setattr(system_load, "_cpu", lambda seconds: pytest.fail("sampled the CPU although a reading was there"))
    got = system_load.pressure()
    assert (got.total, got.free, got.commit_total, got.commit_free, got.cpu, got.low) == (64, 16, 78, 4, 42.0, 30.0) and got.cores >= 1
    monkeypatch.setattr(system_load, "_commit_bytes", lambda: None)
    monkeypatch.setattr(system_load.sampler, "latest", lambda: {"cpu": None})
    got = system_load.pressure()
    assert (got.free, got.commit_total, got.commit_free, got.cpu, got.low) == (16, None, None, None, None)
    monkeypatch.setattr(system_load.sampler, "latest", lambda: None)            # 표본기가 없는 프로세스 — 잠깐 재어 본다
    monkeypatch.setattr(system_load, "_cpu", lambda seconds: {"used_percent": 7.0})
    monkeypatch.setattr(system_load, "_memory_bytes", lambda: (_ for _ in ()).throw(OSError("no such file")))
    got = system_load.pressure()
    assert (got.total, got.free, got.cpu) == (None, None, 7.0)


def test_only_windows_says_how_much_memory_it_can_still_promise():
    assert system_load._commit_bytes("linux") is None and system_load._commit_bytes("darwin") is None
    if sys.platform == "win32":
        limit, left = system_load._commit_bytes()
        assert limit >= system_load._memory_bytes()[0] * 0.5 and 0 <= left <= limit


def test_a_reader_that_breaks_leaves_that_field_empty(monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError("no such file")

    monkeypatch.setattr(system_load, "_memory_bytes", boom)
    monkeypatch.setattr(system_load, "_cpu_times", boom)
    doc = system_load.snapshot()
    assert (doc["memory"], doc["cpu"], doc["state"], doc["can_start"]) == (None, None, "unknown", None)


def test_the_brief_line_copies_the_measured_numbers():
    doc = {**judge(memory(85.2, available=9.2), cpu(66), gpu(4.0, 85.1)), "memory": memory(85.2, available=9.2), "cpu": cpu(66), "gpus": gpu(4.0, 85.1)}
    line = system_load.summary(doc)
    assert line.startswith("warning — ")
    assert "메모리 85.2%(여유 9.2GB)" in line and "CPU 66%" in line and "GPU 4% · VRAM 85.1%" in line
    assert "더 띄워도 되는 에이전트 1개" in line and "우선순위" not in line
    assert "CPU 97%(그 가운데 우선순위가 낮은 일 60%), " in system_load.summary({**doc, "cpu": {**cpu(97), "low_priority_percent": 60.0}})


def test_the_brief_line_says_what_was_not_measured():
    line = system_load.summary({"state": "unknown", "can_start": None, "memory": None, "cpu": None, "gpus": None})
    assert line.startswith("unknown — ") and "메모리 모름" in line and "CPU 모름" in line and "GPU 모름" in line
    assert "더 띄울 수 있는 수는 모른다" in line

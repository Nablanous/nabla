"""이 PC 의 부하 — 에이전트가 직접 재고 동시 실행 수를 스스로 정하는 근거(D559).

세션 수를 고정 상한으로 막지도, 시간으로 닫지도 않는다. 대신 동시에 무엇을 얼마나 돌릴지 정하는 쪽(MCP 조정자 · Del · 팀의 오케스트레이터)이 이 값을 보고 정한다. 그쪽이
숫자를 어림잡지 않게 상태 낱말(`state`)과 지금 더 띄워도 되는 수(`can_start`)는 여기서 낸다 — 판정의 정본은 이 파일이다(안내서 커널의 "숫자는 코드의 것" 규칙).

네 곳이 이 판정을 읽는다: `GET /api/system/load`(MCP `get_system_load`), Del 의 `platform__system_load`(stdio 서버는 백엔드 밖의 프로세스다), 러너가 오케스트레이터 호출 직전에,
그리고 **서버의 시작 문**(D568) — `can_start` 가 0 이면 새 run 과 새 터미널을 거절한다(`refusal`). 시작 문은 서버 수명 동안 도는 표본기(`sampler`)의 최신 값만 읽어 루프를 막지 않는다.
재는 일은 읽기뿐이고 못 재면 그 칸이 None 이다 — None 은 "모른다" 이지 "여유 있다" 가 아니다. 못 재면 막지 않는다. 스웜은 판정이 아니라 잰 값(`pressure`)을 읽어 동시에 도는 수를
스스로 정하므로 시작 문도 지나지 않는다(D850).

**우선순위가 낮은 일은 바쁜 것으로 세지 않는다.** 보통 우선순위의 일이 오면 바로 비켜 주기 때문이다. 보이는 CPU(`used_percent`)는 그대로 두고 판정에서만 뺀다.

표준 라이브러리만 쓴다(psutil 은 의존성이 아니다). Windows 는 `GlobalMemoryStatusEx` · `GetSystemTimes`, Linux 는 `/proc`, macOS 는 `sysctl` 과 `host_statistics`
(`backend/_macos.py`), GPU 는 `nvidia-smi` 다. NVIDIA 밖의 GPU(AMD 내장 그래픽, 맥의 GPU 포함)는 재지 못한다.

GPU 는 누가 물을 때만 잰다(D789). 문은 GPU 를 보지 않고(`judge` 의 `can_start` 0 은 메모리와 CPU 만으로 정해진다), `nvidia-smi` 는 부를 때마다 프로세스 하나이고 노트북의
따로 달린 그래픽카드를 깨운다 - 표본기가 재던 동안 켜 두기만 해도 하루에 약 만 사천 번이었다.
"""
from __future__ import annotations

import asyncio
import collections
import ctypes
import logging
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

_log = logging.getLogger("nabla.system_load")

# 판정 문턱(사용률 %). warning 은 하나씩만 더 띄우고, critical 은 끝나는 것을 기다린다.
MEMORY_WARNING, MEMORY_CRITICAL = 80.0, 92.0
CPU_WARNING, CPU_CRITICAL = 75.0, 92.0
GPU_WARNING, GPU_CRITICAL = 85.0, 97.0

# 에이전트 하나가 차지하는 메모리 — 잰 값이다(2026-12-26 ~ 27). 스웜이 딸린 MCP 서버까지 한 나무로 잰 진짜 일꾼 60(Claude Code 31 · Antigravity 28 · Codex 1)은 0.20 ~ 0.45GB 였고,
# 그때 켜져 있던 세션 아홉은 그 안에서 띄운 셸과 시험까지 평균 0.61GB 였다. 둘째부터는 1GB 로 센다 — 여럿이 함께 돌면 빌드와 시험이 겹친다(2026-11-03 실측: 켜 둔 claude 24개 평균 0.94GB).
AGENT_MEMORY_GB, NEXT_MEMORY_GB = 0.6, 1.0
# 코어는 어림값이다: CLI 는 대부분 모델을 기다리지만 빌드 · 테스트를 돌리면 코어를 하나 넘게 쓴다.
AGENT_CORES = 0.5
# 사람이 쓰는 앱 몫으로 남겨 두는 메모리 — 전체의 8%(critical 이 남기는 몫과 같다), 많아도 2GB. 2GB 를 그대로 남기면 8GB PC 는 3GB 가 비어 있어야 해서 브라우저를 켜 두면 하나도 못 띄웠다
RESERVE_SHARE, RESERVE_MEMORY_GB = 1.0 - MEMORY_CRITICAL / 100.0, 2.0

# `GetSystemTimes` 는 부팅 뒤 누계라 두 번 읽어 그 사이를 잰다. 2026-11-03 실측의 값 폭: 0.1초 61포인트, 0.25초 59, 0.5초 20, 1초 25 — 판정이 순간값에 흔들리지 않는 가장 짧은 길이다
CPU_SAMPLE_S = 0.5
GPU_CACHE_S = 5.0                # `nvidia-smi` 는 프로세스 하나다 — 오케스트레이터가 잇따라 불러도 몇 초에 한 번만 띄운다. 표본기는 부르지 않는다
GPU_TIMEOUT_S = 4.0

STATES = ("normal", "warning", "critical")
UNKNOWN = "unknown"

Times = dict[Any, tuple[bool, int]]             # 무엇마다 (우선순위가 보통보다 낮은가, 쓴 CPU 시간의 누계)
PROCESS_TABLE, TOO_SHORT = 5, 0xC0000004        # Windows 의 `SystemProcessInformation` · `STATUS_INFO_LENGTH_MISMATCH`
NORMAL_PRIORITY = 8                             # Windows 의 보통 우선순위 - 이보다 낮으면 보통의 일이 쓰고 남은 것만 받는다

# 서버의 시작 문(D568). 표본기는 2초마다 재고 CPU 는 최근 다섯 표본(10초)의 평균이다 — 순간 튐 한 번에 시작이 거절되지 않게. 10초보다 낡은 값은 없는 것으로 본다.
SAMPLE_INTERVAL_S = 2.0
CPU_WINDOW = 5
FRESH_S = 10.0
ROOM_WAIT_S = 1800.0             # 이미 허락된 지시(봇 대화 · 공유 세션)가 큐에서 자리를 기다리는 시간. 다 지나면 그 까닭을 답 줄로 달고 끝난다
GATE_ENV = "NABLA_LOAD_GATE"     # off · 0 · false · no 면 부하로 거절하지 않는다 — 측정이 틀린 기계에서 터미널을 아예 못 여는 사고의 비상 스위치

_process_bytes = 1 << 20         # Windows 의 프로세스 표를 받을 자리 - 모자라면 늘리고 그 크기를 기억한다
_gpu_lock = threading.Lock()
_gpu_cache: tuple[float, Optional[list[dict[str, Any]]]] = (0.0, None)


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _windows_memory() -> Optional[_MemoryStatus]:
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    return status if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None


def _memory_bytes(platform: str = sys.platform, proc: Path = Path("/proc")) -> Optional[tuple[int, int]]:
    """(전체, 쓸 수 있는) 바이트. 못 재면 None."""
    if platform == "win32":
        status = _windows_memory()
        return (int(status.ullTotalPhys), int(status.ullAvailPhys)) if status is not None else None
    if platform.startswith("linux"):
        fields = {}
        for line in (proc / "meminfo").read_text(encoding="ascii").splitlines():
            name, _, rest = line.partition(":")
            if name in ("MemTotal", "MemAvailable"):
                fields[name] = int(rest.split()[0]) * 1024
        return (fields["MemTotal"], fields["MemAvailable"]) if len(fields) == 2 else None
    if platform == "darwin":
        from backend import _macos

        # 커널이 메모리 압박을 가르는 그 수다(`memory_pressure` 명령의 "free percentage") - 고정되거나 압축된 쪽을 뺀 나머지의 몫(%). 맥은 놀던 메모리를 압축해
        # 비우므로 "빈 쪽" 만 세면 8GB 맥은 늘 꽉 찬 것으로 보인다. 0 은 아직 재지 않은 값이다
        level = _macos.sysctl_int("kern.memorystatus_level")
        total = _macos.sysctl_int("hw.memsize")
        return (total, total * level // 100) if 0 < level <= 100 else None
    return None


def _commit_bytes(platform: str = sys.platform) -> Optional[tuple[int, int]]:
    """(한도, 남은 것) 바이트 - Windows 가 모든 프로그램에 내어 줄 수 있는 메모리(RAM 과 페이지 파일). RAM 이 남아 있어도 이것이 다하면 메모리를 달라는 요청이 실패한다.
    다른 OS 에는 이런 한도가 없어 None 이다."""
    status = _windows_memory() if platform == "win32" else None
    return (int(status.ullTotalPageFile), int(status.ullAvailPageFile)) if status is not None else None


def _memory() -> Optional[dict[str, Any]]:
    try:
        measured = _memory_bytes()
    except (OSError, ValueError, IndexError, AttributeError) as exc:
        _log.debug("memory not measured: %s", exc)
        return None
    if measured is None or measured[0] <= 0:
        return None
    total, available = measured
    return {"total_gb": round(total / 2**30, 1), "available_gb": round(available / 2**30, 1),
            "used_percent": round(100.0 * (total - available) / total, 1)}


def _cpu_times(platform: str = sys.platform, proc: Path = Path("/proc")) -> Optional[tuple[int, int]]:
    """(쉰, 전체) 누계. 못 재면 None."""
    if platform == "win32":
        idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return idle.value, kernel.value + user.value            # kernel 에 idle 이 들어 있다
    if platform.startswith("linux"):
        head = (proc / "stat").read_text(encoding="ascii").splitlines()[0].split()
        values = [int(v) for v in head[1:]]
        return values[3] + values[4], sum(values[:8])           # idle + iowait, guest 는 user 에 이미 들어 있다
    if platform == "darwin":
        from backend import _macos

        ticks = _macos.cpu_ticks()
        return ticks[2], sum(ticks)
    return None


class _Name(ctypes.Structure):
    _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort), ("Buffer", ctypes.c_void_p)]


class _Process(ctypes.Structure):
    """`SYSTEM_PROCESS_INFORMATION` 의 앞부분 - 뒤에는 그 프로세스의 스레드가 이어지고, 다음 프로세스는 `NextEntryOffset` 만큼 뒤에 있다."""

    _fields_ = [("NextEntryOffset", ctypes.c_ulong), ("NumberOfThreads", ctypes.c_ulong), ("WorkingSetPrivateSize", ctypes.c_longlong), ("HardFaultCount", ctypes.c_ulong),
                ("NumberOfThreadsHighWatermark", ctypes.c_ulong), ("CycleTime", ctypes.c_ulonglong), ("CreateTime", ctypes.c_longlong), ("UserTime", ctypes.c_longlong),
                ("KernelTime", ctypes.c_longlong), ("ImageName", _Name), ("BasePriority", ctypes.c_long), ("UniqueProcessId", ctypes.c_void_p)]


def _windows_low_times() -> Optional[Times]:
    """프로세스마다 쓴 CPU 시간과 그 우선순위. 다른 사용자와 시스템의 프로세스까지 한 번에 주는 것은 이 호출뿐이다(작업 관리자가 쓰는 것과 같다)."""
    global _process_bytes
    for _ in range(4):
        table, needed = ctypes.create_string_buffer(_process_bytes), ctypes.c_ulong()
        status = ctypes.windll.ntdll.NtQuerySystemInformation(PROCESS_TABLE, table, len(table), ctypes.byref(needed))
        if status & 0xFFFFFFFF != TOO_SHORT:
            break
        _process_bytes = max(needed.value, _process_bytes) + (1 << 18)      # 묻는 사이에 프로세스가 더 뜬다
    if status:
        return None
    out, at = {}, 0
    while True:
        row = _Process.from_buffer(table, at)
        if row.UniqueProcessId:                     # 0 은 쉬는 시간을 세는 자리다
            out[row.UniqueProcessId, row.CreateTime] = row.BasePriority < NORMAL_PRIORITY, row.UserTime + row.KernelTime
        if not row.NextEntryOffset:
            return out
        at += row.NextEntryOffset


def _low_times(platform: str = sys.platform, proc: Path = Path("/proc")) -> Optional[Times]:
    """무엇마다 (우선순위가 보통보다 낮은가, 쓴 누계) - `_cpu_times` 와 같은 눈금이다. 못 재면 None 이고, 그때는 모두 보통의 일로 센다. Linux 와 macOS 는 낮춘 일(nice)을
    운영체제가 한 수로 세어 준다."""
    try:
        if platform == "win32":
            return _windows_low_times()
        if platform.startswith("linux"):
            return {"nice": (True, int((proc / "stat").read_text(encoding="ascii").split(maxsplit=3)[2]))}
        if platform == "darwin":
            from backend import _macos

            return {"nice": (True, _macos.cpu_ticks()[3])}
    except (OSError, ValueError, IndexError, AttributeError) as exc:
        _log.debug("low-priority CPU not measured: %s", exc)
    return None


def _low_spent(before: Optional[Times], after: Optional[Times]) -> Optional[int]:
    """두 번 잰 사이에 우선순위가 낮은 일이 쓴 것. 그사이 뜬 것은 처음부터 센다."""
    if before is None or after is None:
        return None
    return sum(max(0, spent - before.get(who, (True, 0))[1]) for who, (low, spent) in after.items() if low)


def _cpu(sample_s: float) -> Optional[dict[str, Any]]:
    from os import cpu_count

    try:
        first = _cpu_times()
        if first is None:
            return None
        before = _low_times()
        time.sleep(sample_s)
        spent = _low_spent(before, _low_times())
        second = _cpu_times()
    except (OSError, ValueError, IndexError, AttributeError) as exc:
        _log.debug("CPU not measured: %s", exc)
        return None
    if second is None or second[1] <= first[1]:
        return None
    busy, low = _shares(first, second, spent)
    return {"logical": cpu_count() or 1, "used_percent": round(busy, 1), "low_priority_percent": None if low is None else round(low, 1)}


def _shares(first: tuple[int, int], second: tuple[int, int], low: Optional[int]) -> tuple[float, Optional[float]]:
    """두 번 잰 사이의 (바쁜 몫, 그 가운데 우선순위가 낮은 일의 몫) %."""
    span = second[1] - first[1]
    busy = max(0.0, min(1.0, 1.0 - (second[0] - first[0]) / span)) * 100.0
    return busy, None if low is None else min(busy, 100.0 * low / span)


def _number(text: str) -> Optional[float]:
    try:
        value = float(text.strip())
    except ValueError:                  # `[N/A]` — 그 드라이버가 안 주는 칸이다
        return None
    return value if math.isfinite(value) else None


def _parse_gpus(text: str) -> list[dict[str, Any]]:
    """`nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total` 의 CSV → 칸 목록. 이름에 쉼표가 있어도 뒤에서 자른다."""
    out = []
    for line in text.splitlines():
        parts = line.rsplit(",", 3)
        if len(parts) != 4:
            continue
        used, total = _number(parts[2]), _number(parts[3])
        out.append({"name": parts[0].strip(), "used_percent": _number(parts[1]),
                    "memory_used_percent": round(100.0 * used / total, 1) if used is not None and total else None})
    return out


def _query_gpus() -> Optional[list[dict[str, Any]]]:
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    from backend.executor.adapters.cli_common import clean_env, run_sync

    try:
        proc = run_sync([exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"], timeout=GPU_TIMEOUT_S, env=clean_env())
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        _log.debug("GPU not measured: %s", exc)
        return None
    return _parse_gpus(proc.stdout or "") if proc.returncode == 0 else None


def _gpus() -> Optional[list[dict[str, Any]]]:
    global _gpu_cache
    with _gpu_lock:
        at, value = _gpu_cache
        if at and time.monotonic() - at < GPU_CACHE_S:
            return value
        value = _query_gpus()
        _gpu_cache = (time.monotonic(), value)
        return value


def _grade(value: float, warning: float, critical: float) -> int:
    return 2 if value >= critical else 1 if value >= warning else 0


def _reserve_gb(memory: dict[str, Any]) -> float:
    return min(RESERVE_MEMORY_GB, memory["total_gb"] * RESERVE_SHARE)


def _short_of_memory(memory: Optional[dict[str, Any]]) -> Optional[tuple[float, float]]:
    """메모리가 하나도 더 못 담으면 (남은 것, 있어야 하는 것) GB, 담으면 None."""
    if not memory:
        return None
    free, need = memory["available_gb"], _reserve_gb(memory) + AGENT_MEMORY_GB
    if free >= need and memory["used_percent"] < MEMORY_CRITICAL:
        return None
    need = max(need, memory["total_gb"] * RESERVE_SHARE)                        # 큰 PC 에서는 critical 이 먼저 막는다
    return free, max(math.ceil(need * 10) / 10, round(free + 0.1, 1))           # 잰 값은 0.1 단위로 맞춘 것이라, 문턱에 걸친 때에도 있어야 하는 것이 더 크게 보이게 한다


def _busy_cpu(cpu: dict[str, Any]) -> float:
    return cpu["used_percent"] - (cpu.get("low_priority_percent") or 0.0)


def _short_of_cpu(cpu: Optional[dict[str, Any]]) -> Optional[tuple[float, float]]:
    """CPU 에 하나도 더 못 띄우면 (바쁜 몫, 그 아래여야 하는 몫) %, 띄울 수 있으면 None."""
    if not cpu:
        return None
    used, limit = _busy_cpu(cpu), min(CPU_CRITICAL, 100.0 - 100.0 * AGENT_CORES / cpu["logical"])
    return None if used < CPU_CRITICAL and used <= limit else (used, limit)


def judge(memory: Optional[dict[str, Any]], cpu: Optional[dict[str, Any]], gpus: Optional[list[dict[str, Any]]]) -> dict[str, Any]:
    """잰 값 → 상태 낱말 · 지금 더 띄워도 되는 수 · 까닭. 순수 함수다.

    `can_start` 는 메모리와 CPU 의 몫 가운데 작은 쪽이다. 메모리 · CPU 가 warning 이면 하나씩만, critical 이면 0 이다. GPU 는 상태 낱말에 들지만 수는 critical 일 때만 줄인다 — 벤더
    CLI 는 GPU 를 거의 안 쓰므로, 게임이나 로컬 모델이 VRAM 을 채웠다고 CLI 를 세울 까닭이 없다. 우선순위가 낮은 일이 쓰는 CPU 는 빈 것으로 본다. 메모리 · CPU 를 둘 다 못 재면
    `unknown` 이고 수는 None 이다."""
    graded: dict[str, int] = {}
    fits: list[int] = []
    if memory:
        graded["memory"] = _grade(memory["used_percent"], MEMORY_WARNING, MEMORY_CRITICAL)
        fits.append(0 if _short_of_memory(memory) else max(1, math.floor((memory["available_gb"] - _reserve_gb(memory)) / NEXT_MEMORY_GB)))
    if cpu:
        used = _busy_cpu(cpu)
        graded["cpu"] = _grade(used, CPU_WARNING, CPU_CRITICAL)
        fits.append(0 if _short_of_cpu(cpu) else max(1, math.floor(cpu["logical"] * (100.0 - used) / 100.0 / AGENT_CORES)))
    if not fits:
        return {"state": UNKNOWN, "can_start": None, "limited_by": []}
    readings = [v for g in gpus or [] for v in (g.get("used_percent"), g.get("memory_used_percent")) if v is not None]
    if readings:
        graded["gpu"] = _grade(max(readings), GPU_WARNING, GPU_CRITICAL)
    host = max(graded.get("memory", 0), graded.get("cpu", 0))
    can_start = 0 if host == 2 else min(fits)
    if host == 1 or graded.get("gpu") == 2:
        can_start = min(can_start, 1)
    limited_by = [name for name, grade in graded.items() if grade]
    return {"state": STATES[max(graded.values())], "can_start": can_start, "limited_by": limited_by}


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _doc(memory: Optional[dict[str, Any]], cpu: Optional[dict[str, Any]], gpus: Optional[list[dict[str, Any]]], measured_at: str) -> dict[str, Any]:
    return {**judge(memory, cpu, gpus), "memory": memory, "cpu": cpu, "gpus": gpus, "measured_at": measured_at}


def snapshot() -> dict[str, Any]:
    """지금의 부하 한 벌. `CPU_SAMPLE_S` 동안 막고 프로세스를 하나 띄울 수 있으니 이벤트 루프 밖에서 부른다."""
    return _doc(_memory(), _cpu(CPU_SAMPLE_S), _gpus(), _stamp())


def _mean(rows: list[float]) -> float:
    return sum(rows) / len(rows)


class Sampler:
    """서버 수명 동안 도는 표본기(D568) — 시작 문이 루프를 막지 않고 읽을 최신 값. 스레드 하나이고 `start` · `stop` 은 여러 번 불러도 된다."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._latest: Optional[dict[str, Any]] = None
        self._at = 0.0
        self._prev: Optional[tuple[int, int]] = None
        self._prev_low: Optional[Times] = None
        self._cpu: collections.deque[tuple[float, Optional[float]]] = collections.deque(maxlen=CPU_WINDOW)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="nabla-system-load", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5)

    def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 — 표본기가 죽으면 문은 "모른다" 로 연다
                _log.debug("system load sample failed: %s", exc)
            if self._stop.wait(SAMPLE_INTERVAL_S):
                return

    def tick(self) -> None:
        """한 번 잰다 — CPU 는 앞 표본과의 사이, 첫 표본은 메모리만 있다(CPU 칸 없음). GPU 칸은 비워 둔다(`current` 가 물을 때 채운다).

        우선순위가 낮은 일의 몫은 요즘 표본에 바쁜 것이 있을 때만 잰다 - Windows 에서는 이 PC 의 모든 프로세스를 묻는 일이다. 못 잰 표본은 모두 보통의 일로 센다."""
        try:
            times = _cpu_times()
        except (OSError, ValueError, IndexError, AttributeError):
            times = None
        low = _low_times() if any(busy >= CPU_WARNING for busy, _ in self._cpu) else None
        if times is not None and self._prev is not None and times[1] > self._prev[1]:
            self._cpu.append(_shares(self._prev, times, _low_spent(self._prev_low, low)))
        self._prev, self._prev_low = times, low
        cpu = None
        if self._cpu:
            known = [share for _, share in self._cpu if share is not None]
            cpu = {"logical": os.cpu_count() or 1, "used_percent": round(_mean([busy for busy, _ in self._cpu]), 1),
                   "low_priority_percent": round(sum(known) / len(self._cpu), 1) if known else None}
        doc = _doc(_memory(), cpu, None, _stamp())
        with self._lock:
            self._latest, self._at = doc, time.monotonic()

    def latest(self, max_age: float = FRESH_S) -> Optional[dict[str, Any]]:
        with self._lock:
            if self._latest is None or time.monotonic() - self._at > max_age:
                return None
            return dict(self._latest)


sampler = Sampler()


@dataclass(frozen=True)
class Pressure:
    """메모리(GB)와 CPU(%)만 - 못 잰 칸은 None 이다."""

    total: Optional[float] = None
    free: Optional[float] = None
    commit_total: Optional[float] = None
    commit_free: Optional[float] = None
    cpu: Optional[float] = None
    cores: int = 1
    low: Optional[float] = None             # `cpu` 가운데 우선순위가 낮은 일의 몫


def pressure() -> Pressure:
    """스웜이 하나를 더 띄울지 정할 때 읽는다(D850). 메모리는 지금 재고 CPU 는 표본기의 것(최근 10초의 평균)이다 - 표본기가 없는 프로세스(CLI)면 0.5초 재니 이벤트 루프 밖에서 부른다.
    GPU 는 묻지 않는다. 이 값의 판정은 부르는 쪽의 것이고 시작 문과 `can_start` 는 이것을 보지 않는다."""
    try:
        memory, commit = _memory_bytes(), _commit_bytes()
    except (OSError, ValueError, IndexError, AttributeError) as exc:
        _log.debug("memory not measured: %s", exc)
        memory = commit = None
    doc = sampler.latest()
    cpu = (doc or {}).get("cpu") or (_cpu(CPU_SAMPLE_S) if doc is None else None) or {}
    ram, given = memory or (None, None), commit or (None, None)
    return Pressure(*(None if n is None else n / 2**30 for n in (*ram, *given)), cpu=cpu.get("used_percent"), cores=os.cpu_count() or 1, low=cpu.get("low_priority_percent"))


def current() -> dict[str, Any]:
    """표본기의 최신 값에 지금 잰 GPU 를 더한 한 벌 — 표본기가 없는 프로세스(Del 의 stdio 서버 · CLI)면 모두 지금 잰다. 프로세스를 하나 띄울 수 있으니 이벤트 루프 밖에서 부른다."""
    doc = sampler.latest()
    return snapshot() if doc is None else _doc(doc["memory"], doc["cpu"], _gpus(), doc["measured_at"])


def refusal() -> Optional[dict[str, Any]]:
    """새 run · 새 터미널을 거절할 까닭이 되는 부하(D568) — 거절하지 않으면 None. `can_start` 가 0 일 때만이고, 표본기 값이 없거나 낡았으면(모른다) 막지 않는다."""
    if os.environ.get(GATE_ENV, "").strip().lower() in ("0", "off", "false", "no"):
        return None
    doc = sampler.latest()
    return doc if doc is not None and doc.get("can_start") == 0 else None


async def wait_for_room(until: float, woken: Callable[[], bool]) -> None:
    """시작 문이 다시 열릴 때까지 기다린다 — 길어도 `until`(`time.monotonic`)까지, 그 사이에 구동기를 깨웠으면(`woken`) 거기까지. 문이 읽는 그 값(`refusal`)을 표본기의 간격으로 본다."""
    while time.monotonic() < until and not woken():
        await asyncio.sleep(SAMPLE_INTERVAL_S)
        if refusal() is None:
            return


def why_busy(doc: dict[str, Any]) -> str:
    """막는 까닭(영어) — 모자란 것마다 한 문장으로, 지금 얼마이고 하나를 띄우려면 얼마여야 하는지 말한다. 화면은 첫 문장을 그대로 한 줄에 보인다(100자까지, `errorText.js`)."""
    memory, cpu = _short_of_memory(doc.get("memory")), _short_of_cpu(doc.get("cpu"))
    said = [f"This computer has {memory[0]:g} GB of memory free, and an agent needs {memory[1]:g} GB."] if memory else []
    if cpu:
        whose = "Its" if memory else "This computer's"
        said.append(f"{whose} CPU is at {cpu[0]:.0f}%, and an agent needs it under {cpu[1]:.0f}%.")
    return " ".join(said) or "This computer is too busy right now."


def busy_message(doc: dict[str, Any]) -> str:
    """사람과 에이전트가 읽는 거절 문장(영어 — 화면 · MCP 가 그대로 낸다)."""
    return f"{why_busy(doc)} Close something or wait for running work to finish, then try again."


def summary(doc: dict[str, Any]) -> str:
    """모델이 읽는 한 줄(오케스트레이터의 과제 절) — 숫자는 잰 값을 그대로 옮긴다."""
    memory, cpu = doc.get("memory"), doc.get("cpu")
    parts = [f"메모리 {memory['used_percent']:g}%(여유 {memory['available_gb']:g}GB)" if memory else "메모리 모름",
             (f"CPU {cpu['used_percent']:g}%" + (f"(그 가운데 우선순위가 낮은 일 {low:g}%)" if (low := cpu.get("low_priority_percent") or 0) >= 1 else "")) if cpu else "CPU 모름"]
    for gpu in doc.get("gpus") or []:
        used, vram = gpu.get("used_percent"), gpu.get("memory_used_percent")
        parts.append("GPU " + (f"{used:g}%" if used is not None else "모름") + (f" · VRAM {vram:g}%" if vram is not None else ""))
    if doc.get("gpus") is None:
        parts.append("GPU 모름")
    can_start = doc.get("can_start")
    tail = "더 띄울 수 있는 수는 모른다" if can_start is None else f"지금 더 띄워도 되는 에이전트 {can_start}개"
    return f"{doc.get('state') or UNKNOWN} — " + ", ".join(parts) + f". {tail}."

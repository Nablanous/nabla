"""프로세스 신원 — pid 와 그 프로세스의 기동 시각(2차 감사 V2-S-3).

run 폴더의 `live.json`·`launch.json` 은 그 run 을 돌리는 프로세스(서버 또는 `nabla` CLI)를 pid 와 기동 시각으로 적는다.
pid 하나로는 모자란다 — 프로세스가 죽은 뒤 OS 가 같은 번호를 다른 프로세스에 다시 줄 수 있다. 그래서 "그 pid 가 지금
살아 있고, **기동 시각까지 같은가**" 로 판정한다. 기동 시각은 기록할 때와 판정할 때 **같은 방법**으로 잰다.

- Windows: `OpenProcess` + `GetProcessTimes`(생성 시각, epoch) + `GetExitCodeProcess`(종료했지만 핸들이 남은 프로세스 가리기).
- Linux: `/proc/<pid>/stat` 의 starttime — **부팅 뒤 초**(틱 ÷ `SC_CLK_TCK`) 그대로다. epoch 로 바꾸지 않는다: `/proc/stat` 의
  btime 은 "지금 − 가동 시간" 이라 벽시계를 맞출 때마다 움직여서(2026-09-25 WSL2 실측: 몇 분 사이 8초), 기동 때 적은 값과
  나중에 잰 값이 허용 차이를 넘게 갈라졌다 — 살아 있는 run 을 죽은 것으로 보고 복구가 `stopped` 로 닫았다(CI ubuntu·WSL 재현).
  재부팅 뒤 같은 pid·같은 부팅 뒤 초가 겹치면 살아 있다고 볼 수 있지만, 그 쪽은 복구를 안 하는(안전한) 방향이다.
- macOS: `proc_pidinfo(PROC_PIDTBSDINFO)` 의 기동 시각(epoch) — 프로세스가 날 때 적혀 벽시계를 맞춰도 변하지 않는다. 좀비는 죽은 것이고, 다른 사용자의 프로세스는 모름이다.
- 그 밖: 기동 시각을 모른다 — 판정은 None(모름)이고 호출부는 옛 규칙(하트비트 신선도)으로 떨어진다.

그래서 이 값은 **불투명한 신원**이다 — 같은 OS 에서 같은 방법으로 잰 값끼리만 비교한다. 기록에는 플랫폼(`sys.platform`)도
적고, 다른 OS 가 적은 신원(WSL 의 CLI 가 적은 run 을 Windows 서버가 보는 경우 — pid 공간이 다르다)은 None 으로 답한다.

새 의존성은 없다(ctypes).
"""
from __future__ import annotations

import os
import sys
from typing import Optional

# 기록한 기동 시각과 지금 잰 기동 시각의 허용 차이(초). 같은 방법으로 재므로 사실상 0 이고, pid 가 1초 안에 재사용될 일은 없다.
IDENTITY_TOLERANCE = 0.5

_SELF: dict[int, Optional[float]] = {}

if sys.platform == "win32":
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _STILL_ACTIVE = 259
    _ERROR_INVALID_PARAMETER = 87
    _K32 = None

    def _kernel32():
        global _K32
        if _K32 is None:
            import ctypes
            from ctypes import wintypes

            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k.OpenProcess.restype = wintypes.HANDLE
            k.GetProcessTimes.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                                          ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
                                          ctypes.POINTER(wintypes.FILETIME))
            k.GetProcessTimes.restype = wintypes.BOOL
            k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
            k.GetExitCodeProcess.restype = wintypes.BOOL
            k.CloseHandle.argtypes = (wintypes.HANDLE,)
            k.CloseHandle.restype = wintypes.BOOL
            _K32 = k
        return _K32

    def _probe(pid: int) -> tuple[Optional[bool], Optional[float]]:
        import ctypes
        from ctypes import wintypes

        k = _kernel32()
        h = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            err = ctypes.get_last_error()
            return (False, None) if err == _ERROR_INVALID_PARAMETER else (None, None)
        try:
            code = wintypes.DWORD()
            if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != _STILL_ACTIVE:
                return False, None                      # 끝났는데 누가 핸들을 쥐고 있다 — 죽은 것이다
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not k.GetProcessTimes(h, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel),
                                     ctypes.byref(user)):
                return True, None
            ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime     # 1601-01-01 부터 100ns 단위
            return True, ticks / 1e7 - 11644473600.0
        finally:
            k.CloseHandle(h)

elif os.path.isdir("/proc"):
    def _probe(pid: int) -> tuple[Optional[bool], Optional[float]]:
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
        except FileNotFoundError:
            return False, None
        except OSError:
            return None, None
        fields = raw[raw.rfind(")") + 2:].split()      # 이름(2번째 칸)에 공백·괄호가 들 수 있다 — 마지막 ')' 뒤부터
        if not fields or fields[0] in ("Z", "X"):
            return False, None
        try:
            # 부팅 뒤 초 — btime 을 더하지 않는다(모듈 설명: btime 은 벽시계 보정마다 움직인다)
            return True, int(fields[19]) / os.sysconf("SC_CLK_TCK")
        except (IndexError, ValueError, OSError):
            return True, None

elif sys.platform == "darwin":
    def _probe(pid: int) -> tuple[Optional[bool], Optional[float]]:
        from backend import _macos

        return _macos.process(pid)

else:
    def _probe(pid: int) -> tuple[Optional[bool], Optional[float]]:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False, None
        except OSError:
            return None, None
        return None, None                                # 살아 있는 번호지만 같은 프로세스인지 모른다


def started_at(pid: Optional[int] = None) -> Optional[float]:
    """그 프로세스의 기동 시각 — 신원 비교용 불투명 값(Windows · macOS 는 epoch 초, Linux 는 부팅 뒤 초). 모르면 None."""
    pid = os.getpid() if pid is None else int(pid)
    try:
        return _probe(pid)[1]
    except Exception:  # noqa: BLE001 — 신원 조회가 호출부를 죽이면 안 된다
        return None


def self_started_at() -> Optional[float]:
    """이 프로세스의 기동 시각 — 하트비트가 초마다 부르므로 pid 별로 한 번만 잰다."""
    pid = os.getpid()
    if pid not in _SELF:
        _SELF[pid] = started_at(pid)
    return _SELF[pid]


def self_identity(kind: str) -> dict:
    """run 폴더에 적는 소유자 신원 — `{"pid", "started_at", "kind", "platform"}`."""
    return {"pid": os.getpid(), "started_at": self_started_at(), "kind": kind, "platform": sys.platform}


def alive(pid: object, started: object, platform: object = None) -> Optional[bool]:
    """그 신원의 프로세스가 **지금도 살아 있는가**. True·False, 가릴 수 없으면 None.

    - pid 가 없거나 이상하면 None(옛 기록 — 호출부가 옛 규칙을 쓴다).
    - 다른 OS 가 적은 신원(`platform` 이 이 프로세스의 `sys.platform` 과 다르다)이면 None — pid 공간과 기동 시각의 뜻이 다르다.
    - 그 번호의 프로세스가 없으면 False. 있는데 기동 시각이 다르면 번호가 재사용된 것이라 False.
    - 기동 시각을 잴 수 없는 플랫폼·기록이면 None.
    """
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if platform is not None and platform != sys.platform:
        return None
    try:
        exists, now_started = _probe(pid)
    except Exception:  # noqa: BLE001
        return None
    if exists is False:
        return False
    if exists is None or now_started is None or not isinstance(started, (int, float)) or isinstance(started, bool):
        return None
    return abs(float(now_started) - float(started)) <= IDENTITY_TOLERANCE

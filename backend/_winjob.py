"""Windows Job Object — Nabla 프로세스가 죽으면 그 아래 에이전트 프로세스 트리도 같이 죽는다(D117, 감사 S-13).

## 왜 필요한가

Windows 는 부모가 죽어도 자식을 죽이지 않는다. 상주 백엔드의 재시작 절차가 "8000 포트 주인 PID 를 죽인다" 인데
(`Stop-ScheduledTask` 만으로는 uvicorn 이 안 죽는다), 그 순간 돌던 벤더 CLI(claude·codex …)와 MCP 서버·터미널 자식이
고아로 남아 턴을 끝까지 돌며 워크스페이스를 고치고 쿼터를 쓴다 — 결과는 run.json 에 남지 않는다.

## 어떻게

기동 때 **자기 프로세스**를 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` Job 에 넣는다. 그 뒤에 만든 자식·손자는 Job 을
물려받고(`CREATE_BREAKAWAY_FROM_JOB` 을 안 쓰는 한), 이 프로세스가 어떻게 끝나든(정상 종료·TerminateProcess) 마지막
Job 핸들이 닫히면서 OS 가 트리 전체를 죽인다. 이미 다른 Job 안이면(작업 스케줄러·터미널) Windows 8+ 의 중첩 Job 이
된다. 실패하면 경고만 남긴다 — Job 이 없어도 서버는 선다. POSIX 는 no-op 이다(부모가 죽으면 세션 리더 정리를 따른다).

새 의존성은 없다(ctypes). `NABLA_NO_JOB=1` 이면 건너뛴다(디버거로 붙일 때·테스트 프로세스).
"""
from __future__ import annotations

import logging
import os
import sys
from typing import Any, Optional

_log = logging.getLogger("nabla.winjob")

DISABLE_ENV = "NABLA_NO_JOB"
_JOB_HANDLE: Optional[int] = None          # 프로세스 수명 동안 쥐고 있는다 — 닫히는 순간 트리가 죽는다

# winnt.h
_JobObjectExtendedLimitInformation = 9
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


def install() -> bool:
    """자기 프로세스를 kill-on-close Job 에 넣는다. 성공(또는 이미 넣었음)이면 True. POSIX·비활성·실패는 False."""
    global _JOB_HANDLE
    if sys.platform != "win32" or os.environ.get(DISABLE_ENV):
        return False
    if _JOB_HANDLE is not None:
        return True
    try:
        handle = _create_kill_on_close_job()
        _assign_self(handle)
    except OSError as exc:
        _log.warning("could not place Nabla in a kill-on-close job object — agent processes may outlive "
                     "the server if it is killed (%s)", exc)
        return False
    _JOB_HANDLE = handle
    return True


def installed() -> bool:
    return _JOB_HANDLE is not None


def _kernel32() -> Any:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # 핸들은 포인터 크기다 — argtypes 없이 넘기면 32비트 int 로 잘릴 수 있다
    k32.CloseHandle.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def _create_kill_on_close_job(*, memory: int = 0, alone: bool = False) -> int:
    """`memory` 는 그 안의 프로세스 하나가 쓸 수 있는 바이트(0 이면 막지 않는다), `alone` 이면 새 프로세스를 띄우지 못한다."""
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = _kernel32()
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = (_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | (_JOB_OBJECT_LIMIT_PROCESS_MEMORY if memory else 0)
                                             | (_JOB_OBJECT_LIMIT_ACTIVE_PROCESS if alone else 0))
    info.ProcessMemoryLimit = memory
    info.BasicLimitInformation.ActiveProcessLimit = 1 if alone else 0
    if not k32.SetInformationJobObject(job, _JobObjectExtendedLimitInformation,
                                       ctypes.byref(info), ctypes.sizeof(info)):
        err = ctypes.get_last_error()
        k32.CloseHandle(job)
        raise ctypes.WinError(err)
    return int(job)


def _assign_self(job: int) -> None:
    import ctypes
    from ctypes import wintypes

    k32 = _kernel32()
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        err = ctypes.get_last_error()
        k32.CloseHandle(job)
        raise ctypes.WinError(err)

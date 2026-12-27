"""macOS 의 시스템 라이브러리를 부르는 자리 - ctypes 로 `libSystem` 만 쓴다(새 의존성도, 남의 프로그램을 띄우는 일도 없다).

여기에는 묻는 일만 있다. 답의 뜻은 부르는 쪽이 정한다: 연결표(`loopback_peer`), 프로세스의 신원(`procinfo`), 실행 파일(`chat_engine_supervisor`), 부하
(`system_load`). 다른 OS 에서도 import 는 된다 - 부르면 `OSError` 다(라이브러리가 없다). 부르는 쪽은 그것을 "모른다" 로 다룬다.

구조체의 자리는 xnu 의 공개 소스에서 읽었고 macOS 13 부터 26 까지 같다.
"""
from __future__ import annotations

import ctypes
import errno
import functools
import os
import struct
from typing import Optional

LIBSYSTEM = "/usr/lib/libSystem.B.dylib"       # 파일로는 없다 - dyld 의 공유 캐시가 이 이름으로 내준다
_SLACK = 64 * 1024                             # 크기를 묻고 읽는 사이에 느는 답의 자리
_PROC_PIDTBSDINFO = 3
_BSDINFO = struct.Struct("<2I112x2Q")          # proc_bsdinfo 136바이트 - pbi_flags, pbi_status, …, pbi_start_tvsec, pbi_start_tvusec
_SZOMB = 5
_PATH_MAX = 4096                               # PROC_PIDPATHINFO_MAXSIZE
_HOST_CPU_LOAD_INFO, _CPU_STATES = 3, 4        # user, system, idle, nice


@functools.lru_cache(maxsize=1)
def _lib():
    lib = ctypes.CDLL(LIBSYSTEM, use_errno=True)
    lib.sysctlbyname.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
    lib.sysctlbyname.restype = ctypes.c_int
    lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    lib.proc_pidinfo.restype = ctypes.c_int
    lib.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    lib.proc_pidpath.restype = ctypes.c_int
    lib.mach_host_self.argtypes = []
    lib.mach_host_self.restype = ctypes.c_uint32
    lib.host_statistics.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    lib.host_statistics.restype = ctypes.c_int
    return lib


def _failed(what: str) -> OSError:
    code = ctypes.get_errno()
    return OSError(code, f"{what}: {os.strerror(code)}")


def sysctl(name: str) -> bytes:
    """`sysctlbyname` 의 답 전체. 커널이 자른 답은 돌려주지 않는다 - 읽는 사이에 자라면 더 큰 자리로 다시 묻고, 그래도 안 되면 `OSError` 다."""
    lib, key = _lib(), name.encode("ascii")
    for _ in range(6):
        size = ctypes.c_size_t(0)
        if lib.sysctlbyname(key, None, ctypes.byref(size), None, 0) != 0:
            raise _failed(name)
        size.value += size.value // 4 + _SLACK
        buf = ctypes.create_string_buffer(size.value)
        if lib.sysctlbyname(key, buf, ctypes.byref(size), None, 0) == 0:
            return buf.raw[:size.value]
        if ctypes.get_errno() != errno.ENOMEM:
            raise _failed(name)
    raise OSError(errno.ENOMEM, f"{name} kept growing")


def sysctl_int(name: str) -> int:
    """정수 하나를 답하는 이름(4바이트 또는 8바이트)."""
    raw = sysctl(name)
    if len(raw) not in (4, 8):
        raise OSError(errno.EINVAL, f"{name} is not a number")
    return int.from_bytes(raw, "little")


def process(pid: int) -> tuple[Optional[bool], Optional[float]]:
    """(살아 있는가, 기동 시각). 기동 시각은 epoch 초이고 프로세스가 사는 동안 변하지 않는다. 끝났지만 거두지 않은 프로세스(좀비)는 죽은 것이다.
    볼 수 없는 프로세스(다른 사용자의 것)는 (None, None) 이다."""
    buf = ctypes.create_string_buffer(_BSDINFO.size)
    ctypes.set_errno(0)
    if _lib().proc_pidinfo(int(pid), _PROC_PIDTBSDINFO, 0, buf, _BSDINFO.size) != _BSDINFO.size:
        return (False, None) if ctypes.get_errno() == errno.ESRCH else (None, None)
    _flags, status, seconds, micros = _BSDINFO.unpack(buf.raw)
    return (False, None) if status == _SZOMB else (True, seconds + micros / 1e6)


def image(pid: int) -> Optional[str]:
    """살아 있는 프로세스의 실행 파일 경로 - 모르면 None."""
    buf = ctypes.create_string_buffer(_PATH_MAX)
    length = _lib().proc_pidpath(int(pid), buf, _PATH_MAX)
    return os.fsdecode(buf.raw[:length]) if length > 0 else None


@functools.lru_cache(maxsize=1)
def _host() -> int:
    return _lib().mach_host_self()             # 부를 때마다 포트의 참조가 하나씩 는다 - 한 번만 얻는다


def cpu_ticks() -> tuple[int, int, int, int]:
    """부팅 뒤 누계 (user, system, idle, nice) - 모든 코어의 합이고 32비트라 넘치면 0 부터 다시 센다."""
    ticks, count = (ctypes.c_uint32 * _CPU_STATES)(), ctypes.c_uint32(_CPU_STATES)
    if _lib().host_statistics(_host(), _HOST_CPU_LOAD_INFO, ticks, ctypes.byref(count)) != 0 or count.value != _CPU_STATES:
        raise OSError(errno.EIO, "host_statistics failed")
    return tuple(ticks)

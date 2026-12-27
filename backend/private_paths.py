"""인증 저장소와 CLI 홈의 접근을 서버 계정으로 제한한다. 비밀 내용은 읽지 않는다."""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from backend import hostpath


def _windows_private(path: Path, *, directory: bool) -> None:
    """상속뿐 아니라 기존 명시 ACE도 교체한다. Codex 샌드박스 계정·그룹은 허용하지 않는다."""
    import ctypes
    from ctypes import wintypes

    sid = hostpath._current_sid()
    if not sid:
        raise OSError("Cannot identify the account for private storage")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    vp = ctypes.c_void_p
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                                                          ctypes.POINTER(vp), vp]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi.GetSecurityDescriptorDacl.argtypes = [vp, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(vp),
                                                ctypes.POINTER(wintypes.BOOL)]
    advapi.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    advapi.SetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, vp, vp, vp, vp]
    advapi.SetNamedSecurityInfoW.restype = wintypes.DWORD
    kernel.LocalFree.argtypes = [vp]
    kernel.LocalFree.restype = vp
    flags = "OICI" if directory else ""
    sddl = "D:P" + "".join(f"(A;{flags};FA;;;{who})" for who in (sid, *hostpath._TRUSTED_OWNERS))
    descriptor = vp()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), vp()
        if not advapi.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)):
            raise ctypes.WinError(ctypes.get_last_error())
        # PROTECTED_DACL_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION — 부모의 넓은 ACE 를 상속하지 않는다.
        error = advapi.SetNamedSecurityInfoW(str(path), 1, 0x80000004, None, None, dacl, None)
        if error:
            raise ctypes.WinError(error)
    finally:
        kernel.LocalFree(descriptor)


def private_directory(path: Path, *, allow_child_links: bool = False) -> Path:
    """새 폴더는 0700, 기존 것은 소유자를 확인해 좁힌다. 실패하면 발급·복사를 시작하지 않는다."""
    path = Path(path).absolute()
    if not path.exists():
        # 남의 데이터 뿌리에 현재 프로세스만 열 수 있는 config를 만들지 않는다.
        parent = path.parent
        while not parent.exists():
            parent = parent.parent
        if not _ours(parent):
            raise OSError("Private storage parent must belong to this account")
        path.parent.mkdir(parents=True, exist_ok=True)
    path.mkdir(mode=0o700, exist_ok=True)

    items: list[tuple[Path, bool]] = []

    def inspect(item: Path) -> None:
        if hostpath._is_link(item):
            # 벤더 인증의 공유 링크는 따라가지 않고 보호된 부모를 경계로 삼는다.
            if item != path and allow_child_links:
                return
            raise OSError("Private storage cannot be a link or junction")
        info = item.lstat()
        directory = stat.S_ISDIR(info.st_mode)
        if not directory and info.st_nlink > 1:
            raise OSError("Private storage cannot contain hard links")
        if not (_owned(item, allow_trusted=True) if item == path else _ours(item)):
            # 보안 조회가 실패하면 사라졌는지 다시 본다. 존재하는 남의 항목은 여전히 거절한다.
            item.lstat()
            raise OSError("Private storage must belong to this account")
        items.append((item, directory))
        if directory:
            for child in item.iterdir():
                try:
                    inspect(child)
                except OSError:
                    # 다른 서버 호출의 원자 교체·벤더 refresh 가 이미 지운 tmp 는 보호할 대상이 아니다.
                    if _present(child):
                        raise

    # Windows는 부모 DACL을 바꾸면서 자식에도 전파한다. 하드 링크·소유자는 그 전에 전량 검사한다.
    inspect(path)
    for item, directory in items:
        try:
            if os.name == "nt":
                _windows_private(item, directory=directory)
            else:
                # 벤더가 둔 실행 파일의 소유자 실행 비트는 유지한다.
                item.chmod(0o700 if directory else stat.S_IMODE(item.lstat().st_mode) & 0o700)
        except OSError:
            # DACL 설정 직전의 삭제·삭제 대기 중 접근 거부도 실제 소멸이면 건너뛴다.
            if item == path:
                raise
            if _present(item):
                raise
    path.lstat()
    return path


def check_private(path: Path) -> None:
    """보호를 다시 읽어 확인한다 - Windows 는 상속을 끊은 DACL 이 이 계정과 SYSTEM · Administrators(`hostpath._TRUSTED_OWNERS`)만 가리켜야 하고,
    POSIX 는 그룹 · 다른 사람 비트가 없어야 한다. 아니면 OSError 다(열쇠 의식의 `scripts/license_keygen.py` 가 쓴 열쇠를 지우는 근거)."""
    path = Path(path)
    if os.name == "nt":
        me = hostpath._current_sid()
        trustees = _windows_trustees(path)
        others = sorted(trustees - {me, *hostpath._TRUSTED_OWNERS})
        if not (me and hostpath._security(path)[1] and me in trustees and not others):
            raise OSError(f"{path} is not private to this account" + (f": {', '.join(others)} can also open it" if others else ""))
    elif stat.S_IMODE(path.lstat().st_mode) & 0o077:
        raise OSError(f"{path} is not private to this account")


def _windows_trustees(path: Path) -> frozenset[str]:
    """DACL 의 모든 ACE 가 가리키는 계정 SID. SDDL 의 별칭(`SY` · `BA` · `LA` …)은 SID 글자로 편다."""
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    vp = ctypes.c_void_p
    advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, vp, vp, vp, vp, ctypes.POINTER(vp)]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [vp, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(vp), vp]
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
    advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(vp)]
    advapi.ConvertStringSidToSidW.restype = wintypes.BOOL
    advapi.ConvertSidToStringSidW.argtypes = [vp, ctypes.POINTER(vp)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [vp]
    kernel.LocalFree.restype = vp

    def sid_of(name: str) -> str:
        if name.startswith("S-1-"):
            return name
        sid, text = vp(), vp()
        if not advapi.ConvertStringSidToSidW(name, ctypes.byref(sid)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
                raise ctypes.WinError(ctypes.get_last_error())
            return ctypes.wstring_at(text.value)
        finally:
            kernel.LocalFree(text)
            kernel.LocalFree(sid)

    descriptor, text = vp(), vp()
    # SE_FILE_OBJECT(1) · DACL_SECURITY_INFORMATION(0x4)
    error = advapi.GetNamedSecurityInfoW(str(path), 1, 0x4, None, None, None, None, ctypes.byref(descriptor))
    if error:
        raise ctypes.WinError(error)
    try:
        if not advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 0x4, ctypes.byref(text), None):
            raise ctypes.WinError(ctypes.get_last_error())
        sddl = ctypes.wstring_at(text.value)
    finally:
        kernel.LocalFree(text)
        kernel.LocalFree(descriptor)
    # ACE 는 `(type;flags;rights;object;inherit;account…)` - 여섯째 칸이 계정이다. 조건부 ACE 의 괄호 속은 칸 수가 모자라 빠진다.
    aces = [ace.split(";") for ace in re.findall(r"\(([^()]*)", sddl)]
    return frozenset(sid_of(fields[5]) for fields in aces if len(fields) >= 6)


def _owned(path: Path, *, allow_trusted: bool = False) -> bool:
    if os.name == "nt":
        owner, me = hostpath._security(path)[0], hostpath._current_sid()
        return bool(owner and me and (owner == me or allow_trusted and owner in hostpath._TRUSTED_OWNERS))
    return path.lstat().st_uid == os.getuid()


def _ours(path: Path) -> bool:
    """이 계정의 것인가. 관리자 권한으로 켠 Nabla(와 그 셸)가 만든 것은 소유자가 `Administrators` 다 - 그런 것은 이 계정이 권한과 소유자를 바꿀 수 있을 때만
    내 것으로 본다. 누구나 쓰는 폴더라도 이 계정이 다스리지 못하면 남의 것이다."""
    return _owned(path) or _owned(path, allow_trusted=True) and _in_charge(path)


def _in_charge(path: Path) -> bool:
    """Windows - 이 계정이 그 항목의 DACL 과 소유자를 바꿀 수 있는가. 그 두 권리로 열어 보기만 하고 바꾸지 않는다."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    # WRITE_DAC | WRITE_OWNER, 다른 이의 읽기 · 쓰기 · 지우기를 막지 않고, OPEN_EXISTING, 폴더도 열고(BACKUP_SEMANTICS) 링크는 따라가지 않는다(OPEN_REPARSE_POINT)
    handle = kernel.CreateFileW(str(path), 0x000C0000, 7, None, 3, 0x02200000, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return False
    kernel.CloseHandle(handle)
    return True


def _present(path: Path) -> bool:
    try:
        path.lstat()
        return True
    except OSError as exc:
        if isinstance(exc, FileNotFoundError) or getattr(exc, "winerror", None) == 303:  # ERROR_DELETE_PENDING
            return False
        raise

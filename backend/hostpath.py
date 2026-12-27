"""WSL ↔ Windows 경로 변환 — 설정 한 벌로 양쪽 호스트에서 돌기 위한 것.

설정에 적힌 폴더 하나가 **같은 폴더를 가리키는데 호스트마다 표기가 다르다.** WSL 에서는 `/mnt/c/Users/<user>/…`,
Windows 에서는 `C:\\Users\\<user>\\…` 다. `registry/settings.json` 은 git 추적 대상이라
**두 표기를 동시에 담을 수 없다.**

그래서 읽는 쪽에서 이 호스트가 열 수 있는 형태로 바꾼다. 쓰는 쪽은 안 건드린다 —
설정에 적힌 원문을 보존해야 다른 호스트가 그대로 읽는다.

⚠️ **가정: 이 도구는 WSL 아니면 Windows 에서 돈다.** 순수 Linux 데스크톱에서 `C:` 를
`/mnt/c` 로 바꾸는 것은 틀린 추론이지만, 그 환경은 이 레포의 대상이 아니다(로컬 단일
사용자 도구). 가정을 코드에 적어 두는 이유는, 이게 조용히 틀릴 수 있는 종류라서다.

맨 아래 절은 저장된 PATH 다시 읽기(S19, `refresh_path`)다 — 앱을 켠 채 깐 CLI 를 백엔드가 보게 한다. Windows 는 레지스트리를, macOS 는 로그인 셸을 읽는다.
"""
from __future__ import annotations

import functools
import logging
import ntpath
import os
import re
import shutil
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from backend import read_scope

_WSL_RE = re.compile(r"^/mnt/([a-zA-Z])(/.*)?$")
_WIN_RE = re.compile(r"^([a-zA-Z]):[\\/](.*)$")

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"


def log_folder(root: Path) -> Path:
    """앱의 로그 폴더 — 데이터 뿌리의 `logs`. macOS 의 셸은 `~/Library/Logs/<이름>` 을 `NABLA_LOG_DIR` 로 넘겨 앱 · 백엔드 · 엔진의 로그를 한 폴더에 둔다(D832).
    절대 경로가 아니면 듣지 않는다."""
    given = os.environ.get("NABLA_LOG_DIR", "")
    return Path(given) if os.path.isabs(given) else Path(root) / "logs"


def to_native(path: str) -> str:
    """설정에 적힌 경로 → 이 호스트가 실제로 열 수 있는 형태.

    아는 두 표기만 바꾸고 나머지는 그대로 돌려준다(`~/…`·상대경로·UNC 등).
    """
    if not isinstance(path, str) or not path.strip():
        return path
    p = path.strip()

    if IS_WINDOWS:
        m = _WSL_RE.match(p)
        if m:
            drive, rest = m.group(1).upper(), (m.group(2) or "/")
            return drive + ":" + rest.replace("/", "\\")
        return p

    m = _WIN_RE.match(p)
    if m:
        return "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
    return p


def no_wsl_distro() -> bool:
    """이 Windows 사용자에게 등록된 WSL 배포판이 하나도 없다고 **확인됐는가**.

    WSL 은 배포판마다 이 레지스트리 열쇠 아래에 칸을 하나 둔다. 열쇠가 없거나 비었으면 물을 배포판이 없으므로 `wsl.exe` 를 띄우지 않는다 - WSL 을 깔지
    않은 PC 의 `wsl.exe` 는 콘솔을 물려받으면 "아무 키나 누르면 설치" 를 기다리고, 아니면 실패 코드를 내 "WSL 을 읽지 못했다" 는 오류로 보인다.
    읽지 못하면(다른 OS 도) False 다 - 모르는 것이므로 예전처럼 `wsl.exe` 에 묻는다."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Lxss") as key:
            return winreg.QueryInfoKey(key)[0] == 0
    except FileNotFoundError:
        return True
    except (ImportError, OSError):
        return False


def resolve_exe(name: str) -> str:
    """실행 파일 이름 → 이 호스트에서 `CreateProcess`/`exec` 가 실제로 띄울 수 있는 것.

    **POSIX 에서는 아무것도 안 한다** — 받은 이름을 그대로 돌려준다. argv[0] 이 바뀌면
    그걸 단언하는 테스트가 깨지고, POSIX 에서는 바꿀 이유도 없다.

    Windows 에서만 `shutil.which` 로 해석한다. npm 으로 깐 CLI 는 확장자 없는 셸 스크립트와
    `.cmd` 가 나란히 있는데, `subprocess` 는 `CreateProcess` 를 쓰므로 **확장자 없는 쪽은 못
    띄운다**(PATHEXT 해석을 안 한다). 2026-08-20 실측: `codex`·`grok` 이 그 모양이고
    `claude`·`kimi`·`agy` 는 `.exe` 라 그냥 된다. `shutil.which` 는 PATHEXT 를 보므로
    `.cmd` 를 골라 준다.

    못 찾으면 받은 이름을 그대로 돌려준다 — 여기서 예외를 내면 "미설치"가 "크래시"가 된다.
    설치 여부 판정은 `availability._check_cli` 의 몫이다.
    """
    if not IS_WINDOWS or not isinstance(name, str) or not name:
        return name
    if os.path.sep in name or (os.path.altsep and os.path.altsep in name):
        return name                      # 이미 경로다
    if name.lower().endswith((".exe", ".cmd", ".bat", ".com")):
        return name
    return which(name) or name


# ── 명령을 이름이 든 폴더에서만 찾는다 ───────────────────────────────────────
# `shutil.which` 는 PATH 의 폴더마다 PATHEXT 의 확장자를 하나씩 붙여 파일이 있는지 묻는다. 깔린 명령은 찾은 자리에서 멎지만 없는 명령은 끝까지 간다 -
# 이 저장소의 개발 PC 에서 하나에 340번, 하네스 36개를 훑는 스캔 한 번에 12,216번 · 80ms 였다(2026-12-22). 그래서 폴더의 이름들을 한 번 읽어 두고 그 이름이
# 든 폴더만 남겨 묻는다. 고르는 것은 늘 `shutil.which` 다 - 무엇이 실행되는지의 규칙은 한 벌이다.
_WHICH = shutil.which                                          # 시험이 `shutil.which` 를 갈아끼우면 그 답만 쓴다
_FOLDER_NAMES: dict[str, tuple[tuple[int, int, int], frozenset[str]]] = {}     # PATH 폴더 → (읽을 때의 장치 · 번호 · 수정 시각, 소문자로 바꾼 이름들)
_FOLDER_NAMES_MAX = 512
_SETTLED_NS = 2_000_000_000
# 이름을 견주어도 되는 명령 - Windows 가 다른 이름으로 푸는 꼴(8.3 짧은 이름 `VERYLO~1`, 끝의 점 · 빈칸, `:` 스트림)은 목록에 그 글자로 없다
_PLAIN_COMMAND = re.compile(r"[A-Za-z0-9_.+-]*[A-Za-z0-9_+-]")


def _names_in(folder: str) -> Optional[frozenset[str]]:
    """그 폴더에 든 이름들(소문자). 폴더가 없으면 빈 집합이고, 읽지 못하면 None(모른다)이다. 폴더의 수정 시각은 이름이 더해지거나 빠질 때 바뀌므로
    그대로면 다시 읽지 않는다(링크가 다른 폴더를 가리키게 되면 번호가 다르다). 막 바뀐 폴더는 기억하지 않는다 - 같은 시계 눈금 안에 이름이 하나 더
    들어와도 시각은 그대로일 수 있다."""
    try:
        st = os.stat(folder)
        key, stamp = os.path.abspath(folder), (st.st_dev, st.st_ino, st.st_mtime_ns)
        known = _FOLDER_NAMES.get(key)
        if known is not None and known[0] == stamp:
            return known[1]
        names = frozenset(name.lower() for name in os.listdir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return frozenset()
    except (OSError, ValueError):
        return None
    if time.time_ns() - st.st_mtime_ns > _SETTLED_NS:
        if len(_FOLDER_NAMES) >= _FOLDER_NAMES_MAX:
            _FOLDER_NAMES.clear()
        _FOLDER_NAMES[key] = (stamp, names)
    return names


def _path_names(path: str, here: str) -> Optional[tuple[frozenset[str], dict[str, frozenset[str]]]]:
    """(지금 폴더에 든 이름들 - Windows 의 `which` 가 PATH 보다 먼저 본다, PATH 의 폴더 → 든 이름들). 한 폴더라도 읽지 못하면 None 이다."""
    folders = path.split(os.pathsep)
    found = {folder: _names_in(folder) for folder in dict.fromkeys([here, *folders]) if folder}
    return None if None in found.values() else (found[here], {folder: found[folder] for folder in folders if found.get(folder)})


def _folders_with(command: str) -> Optional[list[str]]:
    """그 이름이 든 PATH 폴더들(PATH 의 차례대로) - 비었으면 어디에도 없다. 모르거나 지금 폴더에 든 이름이면 None 이다. 폴더의 확인은 요청
    범위(`read_scope`)마다 한 번이다."""
    path = os.environ.get("PATH")
    if not path or not _PLAIN_COMMAND.fullmatch(command):
        return None
    try:
        here_path = os.getcwd()
        known = read_scope.once(("hostpath.path_names", path, here_path), lambda: _path_names(path, here_path))
    except OSError:                                             # 지금 폴더가 지워졌다
        return None
    if known is None:
        return None
    here, folders = known
    base = command.lower()
    wanted = {base, *(base + ext.lower().rstrip(".") for ext in (os.environ.get("PATHEXT") or _DEFAULT_PATHEXT).split(os.pathsep))}
    if not wanted.isdisjoint(here):
        return None
    return [folder for folder, names in folders.items() if not wanted.isdisjoint(names)]


# `shutil._WIN_DEFAULT_PATHEXT` 와 같다 - PATHEXT 가 없을 때 `which` 가 붙이는 확장자
_DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD;.VBS;.JS;.WS;.MSC"


def which(command: str) -> Optional[str]:
    """`shutil.which(command)` 과 같은 답. Windows 에서는 그 이름이 든 폴더에만 확장자를 붙여 묻는다."""
    folders = _folders_with(command) if IS_WINDOWS and shutil.which is _WHICH and command else None
    if folders is None:
        return shutil.which(command)
    return shutil.which(command, path=os.pathsep.join(folders)) if folders else None


def scratch_root() -> "os.PathLike[str] | str":
    """CLI 작업 폴더의 뿌리 — **반드시 홈 트리 밖**이어야 한다 (D20).

    D20 이 막은 사고: 노드 cwd 가 홈 트리 안이면 claude CLI 가 **조상 디렉터리**를 훑어
    `CLAUDE.md`·`.claude/` 를 자동 로드한다. 개인 컨텍스트가 전 노드에 주입된다.

    POSIX 에서는 `tempfile.gettempdir()` 이 `/tmp` 라 그냥 밖이었다. **Windows 는 아니다** —
    거기 기본 임시 폴더가 `C:\\Users\\<나>\\AppData\\Local\\Temp` 로 **홈 안**이라,
    그대로 쓰면 D20 이 되살아난다(2026-08-20 실측으로 확인).

    그래서 이 계정 전용 폴더(D147, 아래 절)를 **홈 트리 밖의 공유 자리**(`scratch_bases()`)에서 차례로 찾는다 — Windows 는
    `%PUBLIC%`(보통 `C:\\Users\\Public`) · `%ProgramData%`, 그다음 임시 폴더(홈 밖일 때만 — Windows 의 기본 임시 폴더는 홈 안이라 건너뛴다).
    자리마다 같은 검증(`_user_scratch`)을 지난 폴더만 쓴다. **어디에도 못 만들면 홈 안으로 떨어지지 않고 `ScratchUnavailable` 로
    거부한다**(D613) — 예전에는 홈 안 임시 폴더로 떨어져 그 폴더에서 뜬 에이전트 CLI 가 개인 `CLAUDE.md` 를 읽을 수 있었다(Codex 샌드박스
    계정은 `C:\\Users\\Public` 아래에 폴더를 못 만든다). 정한 뿌리는 프로세스당 한 번이다(소비자가 경로를 다시 계산해 스크래치를 지운다 —
    호출마다 바뀌면 못 지운다). 실패는 기억하지 않는다(다음 호출이 다시 찾는다).

    폴더를 만들지 않고 이름만 알면 되는 쪽(경로 가리기 · 금지 목록)은 `known_scratch_roots()` 를 쓴다 — `nabla mcp call` 같은 CLI 가
    결과를 가리려고 스크래치를 만들지 않게.
    """
    if _ROOT:
        return _ROOT[0]
    reasons: list[str] = []
    for base in scratch_bases():
        if _inside_home(base):
            reasons.append(f"{base} is inside the home folder")
            continue
        try:
            root = _user_scratch(base)
        except OSError as exc:
            reasons.append(str(exc))
            continue
        _ROOT[:] = [root]
        return root
    raise ScratchUnavailable(SCRATCH_UNAVAILABLE + " (" + "; ".join(reasons) + ")")


class ScratchUnavailable(OSError):
    """홈 트리 밖에 이 계정 전용 스크래치를 둘 곳이 없다 — 격리 실행을 거부한다(D20 · D147 · D613). 홈 안으로 떨어지지 않는다."""


SCRATCH_UNAVAILABLE = ("Nabla could not make a private work folder for agents outside your home folder, so it will not start "
                       "agents that need one")


def scratch_bases() -> list[Path]:
    """계정 스크래치 폴더를 둘 공유 자리 — 앞의 것부터 쓴다. 홈 안의 자리는 `scratch_root` 가 건너뛴다."""
    import tempfile

    found: list[Path] = []
    if IS_WINDOWS:                                       # os.environ 은 Windows 에서 이름의 대소문자를 가리지 않는다
        found.append(Path(os.environ.get("PUBLIC") or r"C:\Users\Public"))
        found.append(Path(os.environ.get("ProgramData") or r"C:\ProgramData"))
    found.append(Path(tempfile.gettempdir()))
    bases: list[Path] = []
    for base in found:
        if all(os.path.normcase(str(base)) != os.path.normcase(str(b)) for b in bases):
            bases.append(base)
    return bases


@functools.lru_cache(maxsize=64)
def _resolved_inside_home(home_str: str, path_str: str) -> bool:
    """감사·가림(`known_scratch_roots`) 전용 캐시 홈-내부 판정. 실제 격리 폴더 확보(`scratch_root`)는 매번 실시간 `_inside_home` 을 쓴다."""
    try:
        home, target = Path(home_str).resolve(), Path(path_str).resolve()
    except (OSError, RuntimeError, KeyError):
        return True
    return home == target or home in target.parents


def _inside_home(path: Path) -> bool:
    """`path` 가 홈 폴더이거나 그 아래인가 — 링크를 매번 실시간으로 풀어 견준다(불변식 7). 홈을 못 정하면 안이라고 본다(닫는 쪽)."""
    try:
        home, target = Path.home().resolve(), path.resolve()
    except (OSError, RuntimeError, KeyError):
        return True
    return home == target or home in target.parents


_ORIGINAL_INSIDE_HOME = _inside_home


def _inside_home_cached(path: Path) -> bool:
    """가림 경로 목록(`known_scratch_roots`) 전용 캐시 판정."""
    try:
        home = Path.home()
    except (OSError, RuntimeError, KeyError):
        return True
    return _resolved_inside_home(str(home), str(path))


def known_scratch_roots() -> list[Path]:
    """폴더를 만들지 않고 아는 스크래치 뿌리 — 이 프로세스가 정한 뿌리와, 홈 밖 공유 자리마다의 계정 폴더 이름(다른 프로세스가 쓰는 것)."""
    roots = list(_ROOT)
    folder = scratch_folder_name()
    inside = _inside_home_cached if _inside_home is _ORIGINAL_INSIDE_HOME else _inside_home
    for base in scratch_bases():
        if not inside(base):
            cand = base / folder
            if cand not in roots:
                roots.append(cand)
    return roots


# ── 스크래치의 계정 전용 접근(D147) ──────────────────────────────────────
# 공유 자리(`%PUBLIC%` · `/tmp`)는 다른 계정도 쓴다. 옛 뿌리 `%PUBLIC%\nabla-exec` 에는 `NT AUTHORITY\INTERACTIVE:(OI)(CI)(M,DC)` 가
# 상속돼, 이 PC 에 대화형으로 로그온한 모든 계정이 노드의 프롬프트 · 출력을 읽고 고치고 지웠다(2026-10-01 icacls 실측). 그래서
# - 계정마다 `nabla-exec-<이름>-<계정 번호>` 폴더 하나를 공유 자리 **바로 아래** 둔다. `C:\Users\Public` 자체에서 INTERACTIVE 는
#   `(RX,WD,AD)` 뿐이라(지우기 · 이름 바꾸기가 없다) 다른 계정이 이 폴더를 옮기고 바꿔 넣지 못한다 — 중첩한 공유 뿌리 아래에서는
#   뿌리째 이름을 바꿀 수 있었다(검토 E14). `/tmp` 는 sticky 라 같다. 계정 번호(RID · uid)는 비ASCII 이름이 겹치지 않게 붙인다.
# - 만드는 순간 상속을 끊는다 — Python 3.12.4+ 의 Windows `mkdir(mode=0o700)` 는 SYSTEM · Administrators · OWNER RIGHTS 만 둔 보호된
#   DACL 로 만든다(만들고 좁히는 사이의 틈이 없다). 그보다 옛 런타임이면 icacls 로 좁힌다.
# - 이미 있는 폴더는 실제 보안 정보로 판정한다 — 링크 · 정션, 폴더가 아닌 것, 남의 소유, 남의 것이 든 폴더는 쓰지 않고 이 프로세스가
#   새로 만든 임의 이름의 폴더를 쓴다(경고 한 줄). 좁히지 못한 폴더도 쓰지 않는다.
# ⚠️ 막지 못하는 것: 조상 폴더(`%PUBLIC%`)에 다른 계정이 심은 지침 파일(`CLAUDE.md` 등) — D147 의 남은 일.
_ROOT: list[Path] = []
_SCRATCH: dict[str, Path] = {}
_TRUSTED_OWNERS = ("S-1-5-18", "S-1-5-32-544")    # SYSTEM · Administrators(관리자 권한 프로세스가 만든 폴더의 소유자)
_SE_DACL_PROTECTED = 0x1000
#: 옛 판이 노드 스크래치를 두던 공유 뿌리 — 강제로 끝난 run 의 옛 스크래치를 복구가 치울 때만 본다
LEGACY_SCRATCH = "nabla-exec"


def user_segment() -> str:
    """계정 폴더 이름의 사람 쪽 조각 — 한 조각으로 쓸 수 있는 글자만(비ASCII 이름은 `user`, 계정 번호가 가른다)."""
    import getpass

    try:
        name = os.environ.get("USERNAME") or os.environ.get("USER") or getpass.getuser()
    except Exception:  # noqa: BLE001 — 이름을 못 얻어도 스크래치는 있어야 한다
        name = ""
    seg = re.sub(r"[^0-9A-Za-z._-]", "_", name or "").strip("._")
    return seg[:40] or "user"


@functools.lru_cache(maxsize=1)
def _current_sid() -> str | None:
    """이 프로세스 토큰의 사용자 SID — 프로그램을 이름으로 찾지 않는다(작업 폴더의 `whoami.exe` 를 부르지 않게)."""
    if not IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    vp = ctypes.c_void_p
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [vp]
    kernel.LocalFree.restype = vp
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, vp, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.GetTokenInformation.restype = wintypes.BOOL
    advapi.ConvertSidToStringSidW.argtypes = [vp, ctypes.POINTER(vp)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):      # TOKEN_QUERY
        return None
    try:
        size = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))                         # TokenUser — 크기만
        buf = ctypes.create_string_buffer(size.value or 1)
        if not advapi.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            return None
        sid = ctypes.cast(buf, ctypes.POINTER(vp))[0]                                                # TOKEN_USER.User.Sid
        text = vp()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return None
        try:
            return ctypes.wstring_at(text.value)
        finally:
            kernel.LocalFree(text)
    finally:
        kernel.CloseHandle(token)


def make_files_mine() -> bool:
    """이 프로세스와 그 자식이 앞으로 만드는 파일의 소유자를 이 계정으로 둔다. 못 바꾸면 False 이고 그대로 돈다.

    관리자 권한으로 켠 프로세스(UAC 를 끈 PC 에서는 모든 프로세스)의 토큰은 새 파일의 소유자를 `Administrators` 로 적는다. 그러면 다음에 보통으로 켰을 때
    git 이 그 저장소를 남의 것이라며 열지 않는다. 이미 그렇게 생긴 것은 `private_paths` 가 받는다(D162 의 2026-12-27 개정)."""
    me = _current_sid()
    if not me:
        return not IS_WINDOWS
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    vp = ctypes.c_void_p
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [vp]
    kernel.LocalFree.restype = vp
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(vp)]
    advapi.ConvertStringSidToSidW.restype = wintypes.BOOL
    advapi.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, vp, wintypes.DWORD]
    advapi.SetTokenInformation.restype = wintypes.BOOL
    token, owner = wintypes.HANDLE(), vp()                          # TOKEN_OWNER 는 소유자 SID 의 주소 하나다
    if not advapi.ConvertStringSidToSidW(me, ctypes.byref(owner)):
        return False
    try:
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0080, ctypes.byref(token)):      # TOKEN_ADJUST_DEFAULT
            return False
        try:
            return bool(advapi.SetTokenInformation(token, 4, ctypes.byref(owner), ctypes.sizeof(owner)))      # TokenOwner
        finally:
            kernel.CloseHandle(token)
    finally:
        kernel.LocalFree(owner)


def _account_id() -> str:
    """계정 폴더 이름의 번호 조각 — Windows 는 SID 의 마지막 조각(RID), POSIX 는 uid."""
    if IS_WINDOWS:
        sid = _current_sid()
        return sid.rsplit("-", 1)[-1] if sid else "0"
    return str(os.getuid())


def scratch_folder_name() -> str:
    return f"nabla-exec-{user_segment()}-{_account_id()}"


def _icacls() -> str:
    return os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "icacls.exe")


def acl_command(path: Path, sid: str) -> list[str]:
    """그 폴더의 상속을 끊고 이 계정 · SYSTEM(S-1-5-18) · Administrators(S-1-5-32-544)에만 모든 권한을 주는 icacls(전체 경로)."""
    return [_icacls(), str(path), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
            "*S-1-5-32-544:(OI)(CI)F"]


def _security(path: Path) -> tuple[str | None, bool | None]:
    """Windows — (소유자 SID, DACL 의 상속이 끊겼나). 읽지 못하면 (None, None) — 이 계정이 만든 폴더는 소유자라 늘 읽힌다."""
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)      # 공유 `ctypes.windll` 의 argtypes 를 건드리지 않게 따로 연다
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    vp = ctypes.c_void_p
    advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(vp),
                                             ctypes.POINTER(vp), ctypes.POINTER(vp), ctypes.POINTER(vp), ctypes.POINTER(vp)]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.ConvertSidToStringSidW.argtypes = [vp, ctypes.POINTER(vp)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi.GetSecurityDescriptorControl.argtypes = [vp, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)]
    advapi.GetSecurityDescriptorControl.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [vp]
    kernel.LocalFree.restype = vp
    owner, sd = vp(), vp()
    # SE_FILE_OBJECT(1) · OWNER_SECURITY_INFORMATION(0x1) | DACL_SECURITY_INFORMATION(0x4)
    if advapi.GetNamedSecurityInfoW(str(path), 1, 0x1 | 0x4, ctypes.byref(owner), None, None, None, ctypes.byref(sd)) != 0:
        return None, None
    try:
        sid, text = None, vp()
        if owner.value and advapi.ConvertSidToStringSidW(owner, ctypes.byref(text)):
            sid = ctypes.wstring_at(text.value)
            kernel.LocalFree(text)
        control, revision = wintypes.WORD(), wintypes.DWORD()
        protected = None
        if advapi.GetSecurityDescriptorControl(sd, ctypes.byref(control), ctypes.byref(revision)):
            protected = bool(control.value & _SE_DACL_PROTECTED)
        return sid, protected
    finally:
        kernel.LocalFree(sd)


def _is_link(path: Path) -> bool:
    """심볼릭 링크 · 정션(재분석 지점)인가 — 따라가지 않고 그 이름 자체를 본다."""
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _owned_by_me(path: Path) -> bool:
    if IS_WINDOWS:
        owner, me = _security(path)[0], _current_sid()
        return bool(owner and me and (owner == me or owner in _TRUSTED_OWNERS))
    return os.lstat(path).st_uid == os.getuid()


def _mine_or_gone(path: Path) -> bool:
    """폴더 안의 것 하나가 이 계정의 것인가. 살피는 사이 사라진 것은 남의 것이 아니다 — 함께 뜬 다른 Nabla 가 제 탐침 파일이나 끝난 run 의 폴더를 지웠다."""
    try:
        if _owned_by_me(path):
            return True
        os.lstat(path)
    except FileNotFoundError:
        return True
    return False


def _foreign(path: Path) -> str | None:
    """이 계정의 폴더로 믿을 수 없으면 그 까닭 — 링크 · 정션, 폴더가 아님, 남의 소유(소유자를 못 읽어도), 그 안에 남이 만든 것."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        return f"unreadable ({type(exc).__name__})"
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "a link or junction"
    if not stat.S_ISDIR(st.st_mode):
        return "not a folder"
    if not _owned_by_me(path):
        owner = _security(path)[0] if IS_WINDOWS else st.st_uid
        return f"owned by {owner}" if owner is not None else "of an owner that could not be read"
    try:
        for child in os.scandir(path):
            if not _mine_or_gone(Path(child.path)):
                return f"holding {child.name}, which another account made"
    except OSError as exc:
        return f"unreadable ({type(exc).__name__})"
    return None


def _private(path: Path) -> bool:
    """이 계정 전용인가 — Windows: 상속이 끊긴 DACL, POSIX: 그룹 · 기타 권한 없음."""
    if IS_WINDOWS:
        return _security(path)[1] is True
    return not (os.stat(path).st_mode & 0o077)


def restrict_to_user(path: Path) -> bool:
    """이 계정 전용으로 좁힌다(이미 그렇면 아무것도 안 한다). 좁혀졌는지를 다시 읽어 돌려준다 — 던지지 않는다."""
    import logging
    import subprocess

    try:
        if _private(path):
            return True
        if IS_WINDOWS:
            from backend import _winexec

            sid = _current_sid()
            if not sid:
                return False
            r = subprocess.run(acl_command(Path(path), sid), capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=30, creationflags=_winexec.NO_WINDOW)
            if r.returncode != 0:
                logging.getLogger("nabla.hostpath").warning("could not restrict %s to this account: %s", path,
                                                             (r.stderr or r.stdout).strip()[:200])
        else:
            os.chmod(path, 0o700)
        return _private(path)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        logging.getLogger("nabla.hostpath").warning("could not restrict %s to this account: %s", path, exc)
        return False


def _claim(path: Path) -> str | None:
    """`path` 를 이 계정 전용 폴더로 쓸 수 있게 한다 — 못 쓰면 그 까닭."""
    try:
        os.mkdir(path, 0o700)                 # 만드는 순간 상속을 끊는다(Python 3.12.4+ Windows · POSIX)
    except FileExistsError:
        why = _foreign(path)
        if why:
            return why
    except OSError as exc:
        return f"could not be created ({type(exc).__name__}: {exc})"
    if not restrict_to_user(path):
        return "could not be made private"
    probe = path / f".w-{os.getpid()}"
    try:
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        return f"not writable ({type(exc).__name__})"
    return None


def _user_scratch(base: Path) -> Path:
    """`base` 바로 아래의 이 계정 전용 폴더(`scratch_folder_name()`) — base 마다 프로세스당 한 번 정한다.

    그 이름을 다른 계정이 먼저 차지했거나 링크 · 정션 · 파일로 바꿔 두었거나 남의 것이 들어 있으면 쓰지 않고, 이 프로세스가 새로
    만든 임의 이름의 폴더를 쓴다(경고 한 줄). 그것도 못 하면 OSError — 검증하지 못한 폴더는 돌려주지 않는다.
    """
    import logging
    import secrets

    key = str(base)
    if key in _SCRATCH:
        return _SCRATCH[key]
    base.mkdir(parents=True, exist_ok=True)
    cand = base / scratch_folder_name()
    why = _claim(cand)
    if why:
        fresh = base / f"{cand.name}-{secrets.token_hex(4)}"
        why_fresh = _claim(fresh)
        if why_fresh:
            raise OSError(f"no private scratch folder under {base}: {cand.name} is {why}; {fresh.name} is {why_fresh}")
        logging.getLogger("nabla.hostpath").warning("agent scratch: %s is %s; this process uses %s instead", cand, why, fresh)
        cand = fresh
    _SCRATCH[key] = cand
    return cand


def legacy_scratch_roots() -> list[Path]:
    """옛 판의 공유 스크래치 뿌리(`%PUBLIC%\\nabla-exec` · `<tmp>/nabla-exec`) — 있는 것만."""
    import tempfile

    bases = [Path(os.environ.get("PUBLIC") or r"C:\Users\Public")] if IS_WINDOWS else []
    bases.append(Path(tempfile.gettempdir()))
    return [b / LEGACY_SCRATCH for b in bases if (b / LEGACY_SCRATCH).is_dir() and not _is_link(b / LEGACY_SCRATCH)]


def remove_owned_tree(path: Path) -> bool:
    """이 계정이 만든 폴더면 지운다 — 링크 · 정션은 따라가지 않고, 남의 것은 건드리지 않는다(옛 공유 뿌리는 다른 계정도 쓴다)."""
    import shutil

    try:
        if _is_link(path) or not path.is_dir() or not _owned_by_me(path):
            return False
        shutil.rmtree(path, ignore_errors=True)
        return not path.exists()
    except OSError:
        return False


def scratch_root_is_outside_home() -> bool:
    """D20 의 전제가 이 호스트에서 실제로 성립하는가.

    False 면 격리의 1차 방어가 없는 것이다 — D52 의 CLI 플래그(2차 방어)만 남는다.
    """
    home = Path.home().resolve()
    try:
        root = Path(scratch_root()).resolve()
    except OSError:
        return False
    return home != root and home not in root.parents


#: `harden_file` 이 실제로 권한을 좁힐 수 있는 호스트인가.
#: Windows 는 False — 아래 함수 설명 참조.
FILE_MODE_IS_ENFORCED = not IS_WINDOWS


def harden_file(path) -> bool:
    """토큰·키가 든 파일을 **소유자만** 읽게 좁힌다. 좁혔으면 True.

    POSIX 는 `chmod 0o600` 이 그대로 먹는다.

    **Windows 는 안 먹는다.** 권한 모델이 ACL 이라 `os.chmod` 는 읽기전용 비트만 건드리고,
    `stat().st_mode` 는 늘 `0o666` 으로 보인다. 예외도 안 난다 — 그래서 예전에는 방어가
    안 걸린 채로 조용히 지나갔다. 이 함수가 그 사실을 **False 로 말한다.**

    Windows 에서 실질 방어가 아주 없는 것은 아니다: 이 파일들은 사용자 프로필이나 레포
    아래에 생기고, 그 폴더의 ACL(사용자 + SYSTEM + Administrators)을 상속한다. 단일 사용자
    기계에서는 결과가 비슷하다. **공유 머신으로 옮기면 여기가 구멍이다** — 그때는
    `icacls` 나 pywin32 로 명시적 ACL 을 걸어야 한다(지금은 의존성을 늘리지 않는다).
    """
    import os as _os

    try:
        _os.chmod(path, 0o600)
    except OSError:
        return False
    return FILE_MODE_IS_ENFORCED


# ── 저장된 PATH 다시 읽기(S19) ─────────────────────────────────────────
# 백엔드는 켤 때 받은 환경을 끝까지 쓴다 — 설치 직후의 자동 실행 · `app.relaunch` · 업데이트 재기동은 옛 env 를 물려받고, 앱을 켠 채
# 깐 CLI 는 그 사본에 없다. Windows 가 로그온 때 PATH 를 짓는 원본(시스템 · 사용자 Environment 키)을 다시 읽어 이 프로세스의
# `os.environ["PATH"]` 에 합친다. 맨 이름 실행(CreateProcess)과 `shutil.which` 가 둘 다 그 값을 본다 — 자식의 `env=` 에만 넣은
# PATH 로는 찾지 못했다(2026-10-02 실측, CreateProcess 는 부모의 PATH 로 찾는다).
# 셸이 `NABLA_PATH_REFRESH=1` 을 줄 때만 돈다 — 상주 · `nabla` CLI · 시험은 그 이름이 없어 아무것도 읽지 않는다.
# 하지 않는 것: PowerShell 프로필에서만 더한 PATH(fnm 등)는 못 본다 — 사용자 프로필 코드를 기동마다 몰래 돌리지 않는다.
PATH_REFRESH_ENV = "NABLA_PATH_REFRESH"
REG_SZ = 1             # winreg.REG_SZ — 글자 그대로(`%X%` 를 펴지 않는다, Windows 와 같다)
REG_EXPAND_SZ = 2      # winreg.REG_EXPAND_SZ — `%X%` 를 한 번 편다
_MACHINE_ENV_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
_USER_ENV_KEY = "Environment"
_PERCENT_NAME = re.compile(r"%([^%]+)%")
_ABSOLUTE_ENTRY = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/]{2}[^\\/])")      # `C:\…` · UNC — 드라이브 상대 · 상대 경로는 아니다
_DRIVE_ROOT = re.compile(r"^[A-Za-z]:\\$")
_REFRESH_LOCK = threading.Lock()
_PATH_REFRESHED = False
#: 공식 설치 명령이 프로그램을 두는 Windows 의 폴더 - (바탕이 되는 변수, 그 아래의 폴더). Claude Code 는 `~\.local\bin` 에 깔고 저장된 PATH 를 고치지
#: 않는다(고치는 법만 화면에 찍는다 - code.claude.com/docs/en/troubleshoot-install, 2026-12-27 확인). Codex 와 Antigravity 는 저장된 PATH 에 적지만,
#: 켜져 있는 엔진은 그것을 다시 읽지 않는다(`with_known_folders`)
_WINDOWS_FOLDERS = (("USERPROFILE", r".local\bin"), ("LOCALAPPDATA", r"Programs\OpenAI\Codex\bin"), ("LOCALAPPDATA", r"agy\bin"))
_log = logging.getLogger("nabla.hostpath")


def path_refreshed() -> bool:
    """저장된 PATH(Windows 레지스트리, macOS 의 로그인 셸)를 실제로 읽어 이 프로세스 환경에 반영(또는 일치 확인)했는가."""
    return _PATH_REFRESHED

#: 한 Environment 키의 값들 — {값 이름: (원시 값, 레지스트리 형식)}
RawEnvironment = Mapping[str, tuple[Any, int]]


def _read_environment_keys() -> tuple[Optional[dict[str, tuple[Any, int]]], Optional[dict[str, tuple[Any, int]]]]:
    """레지스트리 I/O 만 — (시스템 Environment 키의 값들, 사용자 Environment 키의 값들). 열지 못한 키는 None.

    `winreg` 는 여기서만 import 한다(POSIX 에서 이 모듈의 import 가 깨지지 않게). 펴기(`expand_persisted`) · 병합(`merge_path`)은
    순수 함수라 어느 OS 에서나 시험된다. 시험은 이 함수를 부르지 않는다(`tests/conftest.py` 가 봉인한다)."""
    import winreg

    def values(root: Any, sub: str) -> Optional[dict[str, tuple[Any, int]]]:
        try:
            with winreg.OpenKey(root, sub) as key:
                out: dict[str, tuple[Any, int]] = {}
                for i in range(winreg.QueryInfoKey(key)[1]):
                    name, data, kind = winreg.EnumValue(key, i)
                    out[name] = (data, kind)
                return out
        except OSError:
            return None

    return values(winreg.HKEY_LOCAL_MACHINE, _MACHINE_ENV_KEY), values(winreg.HKEY_CURRENT_USER, _USER_ENV_KEY)


def _expand(text: str, names: Mapping[str, str]) -> str:
    """`%NAME%` 을 한 번 편다 — 이름은 대소문자를 무시하고(`names` 의 키는 casefold), 모르는 이름은 그대로 둔다."""
    return _PERCENT_NAME.sub(lambda m: names.get(m.group(1).casefold(), m.group(0)), text)


def _path_value(values: Optional[RawEnvironment]) -> Optional[tuple[str, int]]:
    """그 키의 `Path` 값(이름은 대소문자 무시) — 없거나 글자 형식이 아니면 None."""
    for name, (data, kind) in (values or {}).items():
        if name.casefold() == "path" and isinstance(data, str) and kind in (REG_SZ, REG_EXPAND_SZ):
            return data, kind
    return None


def expand_persisted(machine: Optional[RawEnvironment], user: Optional[RawEnvironment],
                     environ: Mapping[str, str]) -> Optional[tuple[list[str], list[str]]]:
    """순수 함수 — 두 Environment 키의 원시 값 → (시스템 항목, 사용자 항목). 두 키 모두 `Path` 가 없으면 None.

    `REG_EXPAND_SZ` 만 편다(`REG_SZ` 안의 `%X%` 는 Windows 처럼 그대로). 펴는 사전은 층마다 다르다 — 시스템 `Path` 는 `environ` 위에
    시스템 키의 값들만 얹은 사전으로, 사용자 `Path` 는 그 위에 사용자 키의 값들까지 얹은 사전으로 편다. 로그온도 시스템 Path 를 시스템
    문맥에서 편다 — 관리자 권한 없이 쓰는 사용자 키의 값이 같은 이름의 시스템 값을 가려 시스템 항목(System32 앞자리)을 다른 폴더로
    돌리지 못한다. 앱을 켠 뒤 생긴 `%NVM_HOME%` · `%PNPM_HOME%` · `%VOLTA_HOME%` 까지 편다. 각 값은 한 번만 편다(아래 층과 같은 층의
    `REG_SZ` 값을 보고). 그 변수들을 `os.environ` 에 올리지는 않는다 — 부르는 쪽이 PATH 하나만 쓴다.
    `%PATH%` 는 펴지 않는다 — 이 프로세스의 PATH 를 끌어오면 런처가 앞에 붙인 항목이 저장된 목록에 섞여 뒤로 밀린다.
    결과는 절대 경로 항목만이다 — 펴지 못한 `%X%\\bin` 같은 상대 항목은 새로 넣지 않는다(지금 PATH 에 있던 것은 병합이 그대로 둔다).
    """
    machine_path, user_path = _path_value(machine), _path_value(user)
    if machine_path is None and user_path is None:
        return None
    names = {k.casefold(): v for k, v in environ.items() if k.casefold() != "path"}
    scopes: list[dict[str, str]] = []                   # 층마다 그 층까지 얹은 사전 — [시스템, 사용자]
    for layer in (machine, user):
        rows = [(n.casefold(), d, kind) for n, (d, kind) in (layer or {}).items()
                if isinstance(d, str) and n.casefold() != "path"]
        names.update({n: d for n, d, kind in rows if kind == REG_SZ})
        below = dict(names)
        names.update({n: _expand(d, below) for n, d, kind in rows if kind == REG_EXPAND_SZ})
        scopes.append(dict(names))

    def entries(raw: Optional[tuple[str, int]], scope: Mapping[str, str]) -> list[str]:
        if raw is None:
            return []
        data, kind = raw
        text = _expand(data, scope) if kind == REG_EXPAND_SZ else data
        return [e for e in text.split(";") if _ABSOLUTE_ENTRY.match(_bare(e))]

    return entries(machine_path, scopes[0]), entries(user_path, scopes[1])


def read_persisted_path() -> Optional[tuple[list[str], list[str]]]:
    """(시스템 항목, 사용자 항목) — 펼친 절대 경로 목록. Windows 가 아니거나 못 읽으면 None.

    시스템 키(`HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment`)의 `Path` 다음 사용자 키(`HKCU\\Environment`)의
    `Path` — 로그온 규칙(시스템 뒤에 사용자)이다. 둘 중 하나만 읽혀도 그것으로 간다. 둘 다 없거나 예외면 None — 부르는 쪽은 PATH 를
    그대로 둔다(줄이지 않는다). 두 값을 읽는 데 1ms 가 안 걸려(0.54ms, 2026-10-02 실측) 캐시를 두지 않는다.

    펴기의 바탕은 이 프로세스의 env 에서 Nabla 가 올린 이름(`env.is_nabla_env` — `.env` · 키 저장 · 셸이 표시한 이름)을 뺀 것이다. 그
    이름들은 레지스트리 환경에 없어 로그온은 모르고, 펴면 `clean_env` 가 자식 환경에서 벗기는 값이 PATH 문자열에 실려 모든 자식에게 간다.
    """
    if not IS_WINDOWS:
        return None
    try:
        from backend import env      # 지역 import — 이 모듈의 머리는 backend 를 부르지 않는다

        # 환경과 이름 기록은 한 잠금 안에서 함께 읽는다(`env.private_view`, 환경을 먼저) — 따로 읽으면 그 사이에 처음 올라온 키가 펴기의 바탕에 실린다(#295 리뷰)
        environ, private = env.private_view()
        base = {k: v for k, v in environ.items() if not env.is_nabla_env(k, private)}
        machine, user = _read_environment_keys()
        return expand_persisted(machine, user, base)
    except Exception as exc:  # noqa: BLE001 — 못 읽으면 지금 PATH 그대로다
        _log.debug("the saved PATH could not be read (%s)", type(exc).__name__)
        return None


def _bare(entry: str) -> str:
    return entry.strip().strip('"').strip()


def _path_key(entry: str) -> str:
    """PATH 항목의 비교 키 — 양끝 공백 · 따옴표 제거 → `ntpath.normpath` → 끝 역슬래시 제거(드라이브 루트 `C:\\` 는 둔다 — `C:` 는
    드라이브 상대라 다른 뜻이다) → casefold. 빈 항목은 ''. 키는 비교에만 쓰고 결과에는 원래 표기를 싣는다."""
    s = _bare(entry)
    if not s:
        return ""
    s = ntpath.normpath(s)
    if not _DRIVE_ROOT.match(s):
        s = s.rstrip("\\") or s
    return s.casefold()


def _dedupe(entries: Iterable[str]) -> list[str]:
    """비교 키로 처음 것만 남긴다(원래 표기 그대로). 빈 항목은 버린다."""
    seen: set[str] = set()
    out: list[str] = []
    for e in entries:
        k = _path_key(e)
        if k and k not in seen:
            seen.add(k)
            out.append(e)
    return out


def known_folders() -> list[str]:
    """이 운영체제에서 CLI 가 흔히 깔리는 폴더 - 아직 없는 것도 든다(있는 것만 쓸지는 부르는 쪽이 정한다). 절대 경로가 아니면 뺀다."""
    if IS_MAC:
        return [os.path.expanduser(folder) for folder in _KNOWN_FOLDERS]
    found = [(_bare(os.environ.get(name, "")), below) for name, below in _WINDOWS_FOLDERS] if IS_WINDOWS else []
    return [ntpath.join(base, below) for base, below in found if _ABSOLUTE_ENTRY.match(base)]


def with_known_folders(path: str) -> str:
    """`path` 뒤에 아는 폴더를 **아직 없는 것까지** 이은 PATH. 켠 뒤로 PATH 를 다시 읽지 않는 엔진에 준다 - 앱을 켠 채 깐 프로그램이 그 폴더에 들어오면
    다시 켜지 않아도 찾는다. 셸이 스위치를 주지 않았으면 그대로다."""
    folders = known_folders() if os.environ.get(PATH_REFRESH_ENV) == "1" else []
    if not folders:
        return path
    return merge_posix_path("", path, folders) if IS_MAC else merge_path(path, [], [], known=folders)


def merge_path(current: str, machine: list[str], user: list[str], exclude: Iterable[str] = (), known: Iterable[str] = ()) -> str:
    """순수 함수. Windows 규칙(`;` · ntpath)을 어느 OS 에서나 쓴다(ubuntu CI 가 같은 답을 낸다).

    `persisted = dedupe(machine + user)`. `current`(빈 항목은 버린다)에서 **저장 블록의 시작**(anchor)을 찾는다 — `machine` 목록
    순서로(그 항목이 `current` 에 하나도 없으면 `user` 목록 순서로) 처음 `current` 에 나오는 저장 항목의 자리에서, 바로 앞에 이어 붙은
    저장 항목만큼 거슬러 올라간 자리다. anchor 앞의 항목 전부가 `lead`(런처 · 프로필이 앞에 붙인 것 — venv · Git Bash, 그 안에 섞인
    저장 항목도 제자리에 둔다), anchor 뒤의 저장 밖 항목이 `rest` 다. 결과는 `dedupe(lead + persisted + rest)` 에서 `exclude` 를 뺀
    것이다 — 덧붙이기는 기동 뒤 바뀐 저장 순서를 못 따르고, 전면 재배열은 런처가 앞에 붙인 항목을 뒤로 민다. 앞붙임을 "처음 나오는
    저장 항목 앞" 으로 자르면 앞붙임 안에 저장 항목이 하나만 섞여도(Git Bash 가 맨 앞에 붙이는 `~\\bin` 이 사용자 PATH 에도 있을 때)
    그 뒤의 앞붙임이 저장 항목 전부의 뒤로 밀렸다(S19 검토 B2). `current` 에 저장 항목이 없으면 통째로 `lead` 다. 로그온 직후처럼
    `current` 와 persisted 가 같으면 결과도 같고, 결과를 다시 합쳐도 같다. 결과에는 원래 표기를 싣는다. `known`(아는 폴더)은 맨 뒤다 - 이미 찾던
    프로그램이 다른 것으로 바뀌지 않는다.
    """
    persisted = _dedupe([*machine, *user])
    saved = {_path_key(e) for e in persisted}
    items = [e for e in current.split(";") if _path_key(e)]
    keys = [_path_key(e) for e in items]
    first_at: dict[str, int] = {}
    for i, k in enumerate(keys):
        first_at.setdefault(k, i)
    anchor = len(items)                                 # 저장 항목이 없으면 통째로 앞붙임이다
    for group in (machine, user):
        start = next((first_at[k] for k in map(_path_key, group) if k in first_at), None)
        if start is not None:
            anchor = start
            while anchor > 0 and keys[anchor - 1] in saved:
                anchor -= 1
            break
    lead = items[:anchor]
    rest = [e for e, k in zip(items[anchor:], keys[anchor:]) if k not in saved]
    dropped = {_path_key(str(x)) for x in exclude if x} - {""}
    return ";".join(e for e in _dedupe([*lead, *persisted, *rest, *known]) if _path_key(e) not in dropped)


def refresh_path(*, read: Optional[Callable[[], Optional[tuple[list[str], list[str]]]]] = None) -> dict[str, Any]:
    """{"changed": bool, "added": int}. 스위치(`NABLA_PATH_REFRESH=1`)가 없으면 아무것도 읽지 않는다.

    `read` 가 없으면 모듈 속성 `read_persisted_path` 를 **부를 때** 찾는다(시험의 monkeypatch 가 먹게). 결과 문자열이 지금과 다를
    때만 `os.environ["PATH"]` 하나를 쓴다 — `Path` 같은 다른 표기 키도, 레지스트리의 다른 변수도 만들지 않는다. 동봉 파이썬
    (`sys.prefix` · 실행 파일 폴더 — 설치본에서는 둘 다 `resources/python`)은 빼서 벤더 CLI 자식의 PATH 로 새지 않게 한다.
    `sys.base_prefix` 는 빼지 않는다(개발 venv 에서 사용자의 시스템 파이썬이 지워진다). 바뀌었으면 가용성 판정 캐시와 "못 물어봤다"(None)
    인 인증 프로브 결과를 지우고(`availability.forget_checks(path_changed=True)` — 로그인 판정 True · False 는 둔다) **더한 항목 수만**
    로그에 남긴다(값에는 사용자 이름이 들어 있다). OS 가 쓰기를 거절하면(Windows 는 32767 자가 넘는 값을 받지 않는다) 경고 한 줄을
    남기고 무변경이다 — 이 함수를 부르는 라우트(스캔 · Setup 띠 · 셸 터미널)가 매번 500 이 되지 않게.
    `added` 는 결과 항목 중 지금 PATH 에 없던 키의 수다. 동시에 부르면 한 번에 하나씩 읽고 쓴다(모듈 잠금).
    저장된 PATH 에 없어도 아는 설치 폴더(`known_folders`)는 있는 것을 뒤에 더한다 - Claude Code 의 공식 설치는 PATH 를 고치지 않는다.
    macOS 는 레지스트리가 없다 — 로그인 셸의 PATH 를 읽는다(`_refresh_mac_path`).
    """
    global _PATH_REFRESHED
    if os.environ.get(PATH_REFRESH_ENV) != "1":
        return {"changed": False, "added": 0}
    if read is None and IS_MAC:
        return _refresh_mac_path()
    reader = read if read is not None else read_persisted_path
    with _REFRESH_LOCK:
        got = reader()
        if not got or not (got[0] or got[1]):          # 읽은 것이 없다 — 지금 PATH 를 다시 짜지 않는다(줄이지 않는다)
            _PATH_REFRESHED = False
            return {"changed": False, "added": 0}
        machine, user = got
        current = os.environ.get("PATH", "")
        merged = merge_path(current, list(machine), list(user),
                            exclude=(sys.prefix, str(Path(sys.executable).parent)), known=filter(os.path.isdir, known_folders()))
        if merged == current:
            _PATH_REFRESHED = True
            return {"changed": False, "added": 0}
        before = {_path_key(e) for e in current.split(";")}
        added = sum(1 for e in merged.split(";") if _path_key(e) not in before)
        try:
            os.environ["PATH"] = merged
        except (ValueError, OSError) as exc:            # 길이 상한 · NUL — putenv 가 먼저 거절해 os.environ 도 그대로다
            _PATH_REFRESHED = False
            _log.warning("PATH re-read skipped: the merged PATH (%d characters) was refused (%s); PATH is unchanged",
                         len(merged), type(exc).__name__)
            return {"changed": False, "added": 0}
        _PATH_REFRESHED = True
    from backend import availability      # 지역 import — 순환을 피한다

    availability.forget_checks(path_changed=True)
    _log.info("PATH re-read from the saved user and system PATH: %d entr%s added", added, "y" if added == 1 else "ies")
    return {"changed": True, "added": added}


# ── macOS 의 로그인 셸 PATH(D832) ──────────────────────────────────────
# Finder 나 Dock 에서 켠 앱의 PATH 는 `/usr/bin:/bin:/usr/sbin:/sbin` 뿐이다. 사람이 터미널에서 쓰는 PATH 는 셸의 시작 파일(`.zprofile` · `.zshrc` · nvm · mise)이
# 짓는 것이라 셸에게 물어야 안다. 그래서 로그인 셸을 시간 제한을 두고 한 번 돌려 읽고, 못 읽어도 CLI 가 흔히 깔리는 폴더를 더한다.
# 셸 하나를 띄우는 일은 레지스트리를 읽는 것과 달리 0.1 ~ 2초가 든다. PATH 를 바꾸는 시작 파일이 그대로면 다시 묻지 않는다 - brew 나 npm 으로 새로 깐 CLI 는 이미
# PATH 에 있는 폴더로 들어가므로 셸에게 다시 물을 것이 없다.
LOGIN_SHELL_SEC = 5.0
LOGIN_SHELL_AGE_SEC = 600.0         # 시작 파일이 그대로여도 이만큼 지나면 다시 묻는다(nvm 의 기본 판처럼 시작 파일 밖에 적힌 것)
LOGIN_SHELL_RETRY_SEC = 60.0        # 답하지 못한 셸을 라우트마다 다시 기다리지 않는다
#: PATH 와 함께 다녀야 하는 이름 - mise 는 제가 더한 항목을 `__MISE_DIFF` 로 안다(없으면 `mise x` 가 같은 이름의 껍데기를 끝없이 다시 부른다). `JAVA_HOME` 은 brew 의 JDK 를 찾는 유일한 길이다
_LOGIN_SHELL_NAMES = ("PATH", "__MISE_DIFF", "JAVA_HOME")
_STARTUP_FILES = ("/etc/paths", "/etc/paths.d", "/etc/zprofile", "/etc/zshrc", "/etc/profile", "~/.zshenv", "~/.zprofile", "~/.zshrc", "~/.zlogin", "~/.bash_profile",
                  "~/.bash_login", "~/.profile", "~/.bashrc", "~/.config/fish/config.fish", "~/.config/fish/conf.d")
#: 셸이 답하지 못해도 더하는 폴더 - 있는 것만, 셸의 것보다 뒤에. Homebrew, 손으로 깐 것, 우리가 안내하는 설치 명령들이 두는 곳이다
_KNOWN_FOLDERS = ("/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "~/.local/bin", "~/.npm-global/bin", "~/.volta/bin", "~/.bun/bin", "~/.cargo/bin",
                  "~/Library/pnpm")
_login_shell: dict[str, Any] = {}    # {stamp, at, env} - 마지막으로 물은 답. env 가 None 이면 셸이 답하지 못했다


def _login_shell_candidates() -> list[str]:
    """사람의 셸(`$SHELL`), 계정에 적힌 셸, macOS 의 기본 셸 - 절대 경로인 것만 이 차례로."""
    import pwd

    try:
        account = pwd.getpwuid(os.getuid()).pw_shell
    except (KeyError, OSError):
        account = ""
    return [s for s in dict.fromkeys((os.environ.get("SHELL", "").strip(), account, "/bin/zsh")) if s.startswith("/")]


def _login_shell_output(argv: list[str], end: str, timeout: float) -> str:
    """셸을 한 번 돌린 표준 출력 - `end` 가 보이거나 셸이 끝나거나 시간이 다 될 때까지 읽은 것이다(띄우지 못하면 빈 글). 시험은 이 함수를 부르지 않는다
    (`tests/conftest.py` 가 봉인한다).

    제 세션에서 돌린다 - 대화형 셸이 물려받은 터미널의 작업 제어에 걸려 멈추지 않고, 시작 파일이 띄운 것까지 한 번에 끝낼 수 있다. 파이프가 닫히기를 기다리지
    않는다 - 시작 파일이 뒤에 띄운 `ssh-agent` 같은 것이 표준 출력을 쥐고 있으면 셸은 답했는데도 끝나지 않는다."""
    import selectors
    import signal
    import subprocess

    from backend.executor.adapters.cli_common import clean_env

    deadline, raw = time.monotonic() + timeout, bytearray()
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                                env=clean_env(), cwd=str(Path.home()))
    except (OSError, ValueError):
        return ""
    try:
        with selectors.DefaultSelector() as ready:
            ready.register(proc.stdout, selectors.EVENT_READ)
            while end.encode() not in raw and ready.select(max(0.0, deadline - time.monotonic())):
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                raw += chunk
    except OSError:
        pass
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.stdout.close()
        proc.wait()
    return raw.decode("utf-8", "replace")


def _login_shell_env() -> Optional[dict[str, str]]:
    """로그인 셸이 본 이름들의 값(없는 이름은 뺀다) - PATH 를 답한 첫 셸의 것이고, 아무 셸도 답하지 못하면 None. 값은 로그에 적지 않는다.

    시작 파일이 화면에 찍는 글이 섞이므로 값마다 앞뒤에 표지를 둔다. 표지는 부를 때마다 새로 지어 시작 파일이 찍는 글과 겹치지 않는다."""
    import secrets

    mark = f"nabla-{secrets.token_hex(8)}"
    end = f"{mark}:done"
    asks = [f"printf '%s' '{mark}:{name}:'; /usr/bin/printenv {name}; printf '%s' ':{mark}'" for name in _LOGIN_SHELL_NAMES]
    script = "; ".join([*asks, f"printf '%s' '{end}'"])
    deadline = time.monotonic() + LOGIN_SHELL_SEC
    for shell in _login_shell_candidates():
        left = deadline - time.monotonic()
        if left <= 0:
            break
        output = _login_shell_output([shell, "-ilc", script], end, left)
        found: dict[str, str] = {}
        for name in _LOGIN_SHELL_NAMES:
            _, start, rest = output.partition(f"{mark}:{name}:")
            value, closed, _ = rest.partition(f":{mark}")
            if start and closed and value.strip("\r\n"):
                found[name] = value.strip("\r\n")
        if found.get("PATH"):
            return found
    return None


def _startup_stamp() -> tuple[Any, ...]:
    """PATH 를 짓는 파일들의 지금 모습 - 그대로면 셸도 같은 답을 한다."""
    stamp: list[Any] = [os.environ.get("SHELL", "")]
    for name in _STARTUP_FILES:
        try:
            st = os.stat(os.path.expanduser(name))
            stamp.append((st.st_ino, st.st_mtime_ns, st.st_size))
        except OSError:
            stamp.append(None)
    return tuple(stamp)


def merge_posix_path(shell: str, current: str, known: Iterable[str] = (), exclude: Iterable[str] = ()) -> str:
    """순수 함수 - 셸의 항목, 지금 항목, 아는 폴더를 이 차례로 잇고 처음 것만 남긴다. 절대 경로만 싣는다: `.` 이나 `node_modules/.bin` 같은 상대 항목은 에이전트가
    일하는 폴더마다 다른 프로그램을 가리킨다."""
    dropped = {os.path.normpath(str(x)) for x in exclude if x}
    out: dict[str, str] = {}
    for entry in (*shell.split(":"), *current.split(":"), *known):
        if entry.startswith("/") and "\0" not in entry:
            out.setdefault(os.path.normpath(entry), entry)
    return ":".join(entry for key, entry in out.items() if key not in dropped)


def _refresh_mac_path() -> dict[str, Any]:
    """`refresh_path` 의 macOS 쪽. 시작 파일이 그대로인 동안은 지난 답을 쓰고, 셸이 답하지 못하면 아는 폴더만 더한다(PATH 를 줄이지 않는다). 동봉 파이썬은 뺀다."""
    global _PATH_REFRESHED
    with _REFRESH_LOCK:
        now, stamp = time.monotonic(), _startup_stamp()
        age = LOGIN_SHELL_AGE_SEC if _login_shell.get("env") else LOGIN_SHELL_RETRY_SEC
        if _login_shell.get("stamp") != stamp or now - _login_shell["at"] > age:
            _login_shell.update(stamp=stamp, env=_login_shell_env(), at=time.monotonic())
        found = _login_shell["env"] or {}
        _PATH_REFRESHED = bool(found)
        current = os.environ.get("PATH", "")
        known = filter(os.path.isdir, known_folders())
        merged = merge_posix_path(found.get("PATH", ""), current, known, exclude=(sys.prefix + "/bin", str(Path(sys.executable).parent)))
        for name in _LOGIN_SHELL_NAMES[1:]:
            if found.get(name) and not os.environ.get(name):
                os.environ[name] = found[name]
        if merged == current:
            return {"changed": False, "added": 0}
        before = {os.path.normpath(e) for e in current.split(":") if e}
        added = sum(1 for e in merged.split(":") if os.path.normpath(e) not in before)
        os.environ["PATH"] = merged
    from backend import availability      # 지역 import — 순환을 피한다

    availability.forget_checks(path_changed=True)
    _log.info("PATH read from the login shell%s: %d entr%s added", "" if found else " failed, known folders only", added, "y" if added == 1 else "ies")
    return {"changed": True, "added": added}

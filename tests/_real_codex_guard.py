"""이 기계의 실제 Codex 홈을 시험이 열지 못하게 지키는 감시 - 열려는 **시도**를 감사 훅(PEP 578)으로 잡아 막고 기록한다.

왜 결과가 아니라 시도를 보는가: 2026-10-18 main CI 에서 `tests/model/test_usage.py` 의 codex 시험 셋이 빨개졌다. 앞선 시험 하나가 상속 모드
어댑터를 `Path.home` 봉인 없이 불러, 어댑터의 rollout 폴백이 이 PC 의 실제 `~/.codex/sessions` 를 훑었다. 그 순간 막 쓰이던 라이브
Codex 세션의 쿼터 스냅샷(plan `pro`, 37%)이 모듈 전역 push 캐시를 거쳐 뒤의 시험으로 샜다. 그 시각에 라이브 세션이 쓰고 있어야만 나는
결함이라 개발 기계에서는 거의 재현되지 않았다. 실데이터가 **들어왔는가**를 재면 기계 상태에 따라 갈리고, 실홈을 **열려 했는가**를 재면
Codex 가 없는 기계에서도 같은 시험이 같게 빨개진다(`_hermetic_codex_home` 이 시험이 끝날 때 기록을 보고 실패시킨다).

**무엇을 보는가** - 이 시험 프로세스 안에서 CPython 이 감사 이벤트를 내는 일 중 실홈 안(또는 실홈으로 이어지는 링크)을 가리키는 것:
- 열기와 목록: `open`, `os.scandir` · `os.listdir` · `os.walk`, `glob.glob`, `pathlib.Path.glob` · `rglob` · `walk`(폴더가 없어도 이벤트가 먼저 나온다 -
  `Path.glob` 은 폴더가 없으면 `scandir` 까지 가지 않으므로 이 이벤트가 없으면 Codex 가 없는 기계에서만 시도가 안 잡힌다), `sqlite3.connect`
  (`file:` 주소는 경로로 풀어 본다 - 이벤트가 `uri=True` 여부를 싣지 않는다).
- 쓰기와 바꾸기: `os.mkdir` · `remove` · `rmdir` · `rename`(= `replace`), `chmod` · `chown` · `utime` · `truncate`, POSIX 확장 속성(`setxattr` 등), `shutil.rmtree` · `move`.
- 복사: `shutil.copyfile` · `copytree` · `copymode` · `copystat`, 그리고 Windows 의 `shutil.copy2` 가 내는 `_winapi.CopyFile2`(`copyfile`/`open` 이벤트 없이
  원본과 대상을 한 번에 넘기므로 따로 봐야 한다). 원본과 대상 **둘 다** 본다.
- 별칭: `os.symlink` · `os.link` · `_winapi.CreateJunction` 이 **실홈을 가리키는** 링크를 만들려는 일 자체가 시도다(링크는 읽기와 쓰기의 손잡이다).

**같은 위치의 다른 모양** - 경로를 문자 그대로 비교한 뒤 실제 위치로도 비교한다: 대소문자 · 슬래시 · `..` · Windows 의 확장 길이 접두사와 장치 접두사 · 볼륨 GUID 와 장치 이름 공간 · SMB
관리 공유(`\\\\어떤 주소\\C$` - 이 PC 를 부르는 이름은 끝이 없어 주소를 가리지 않는다) · 8.3 짧은 이름(`CODEX~1`) · symlink / junction(내용을 따라가는 이벤트는 링크가 가리키는 실제 위치까지 본다. 임시 홈에 걸린 `auth.json` 링크를 읽거나
써도 같다). 실홈 자신의 실제 위치도 처음 한 번 재고 끝내지 않는다 - 프로필이나 `.codex` 의 링크가 바뀌면 지금의 홈 아래를 막도록 매 검사마다 부모 폴더와 실홈의 신원을 재고 달라졌을 때 다시 푼다.
폴더 해석은 호출마다 `realpath`(100us 대)를 하지 않으려고 폴더별로 기억하되, 기억은 매번 검증한다: 그 **폴더의 신원**(`stat` 의 장치 · 파일 번호)과, 링크를 푼 **위치가 같은 신원을 여전히 가리키는지**
둘 다 본다 - 링크가 얹히거나 걷히거나 폴더가 통째로 옮겨지면 낡은 해석은 쓰이지 않고, 해석하는 사이에 구조가 바뀌었으면 결과를 버리고 다시 푼다. 이름 자체를 만들고 지우고 바꾸는
이벤트(`os.remove` · `rmdir` · `rename` · `shutil.rmtree` …)는 마지막 조각이 링크여도 링크 자체만 다루므로 따라가지 않는다 - 부모 폴더만 해석한다. 그래서 링크를 정리하는 시험
뒤처리가 오탐이 되지 않는다. POSIX 에서 `..` 가 든 경로는 커널이 여는 파일 하나(링크를 푼 다음 `..` 적용)로만 판단한다.
POSIX(Linux)에서는 `dir_fd` 를 실은 이벤트의 상대 이름(`glob` 의 `root_dir` · 패턴과 합쳐서)과 파일 기술자 인자(`os.listdir(fd)`)를 `/proc/self/fd` 로 풀어 본다.

**무엇을 안 보는가** - 아래는 이 감시가 지켜 주지 않는다. 필요하면 시험이 직접 막아야 한다.
- 자식 프로세스: 감사 훅은 새 인터프리터로 넘어가지 않는다. 자식을 띄우는 시험은 `conftest.sealed_home` 으로 가짜 홈 환경(`HOME` · `USERPROFILE` · `HOMEDRIVE`/`HOMEPATH`)을 물려 준다.
- 존재·크기 확인(`stat`, `Path.exists`)과 감사 이벤트가 없는 호출(`os.readlink`, POSIX 의 `os.mkfifo` · `os.mknod`): 내용도 목록도 열지 않으므로 허용한다.
- C 확장이나 `ctypes` 가 직접 여는 파일, 이 감시가 켜지기 전에 만들어진 하드 링크(경로가 아니라 같은 파일이다), sqlite 의 `ATTACH` 같은 SQL 안의 파일 열기.
- 검사와 실제 접근 사이의 경쟁: 감사 훅은 접근 **직전**에 불리므로 다른 스레드가 그 틈에 폴더 구조를 바꾸면 그 한 번의 접근은 놓칠 수 있다. 그 결과가 기억에 남지는 않는다
  (다음 접근은 새 구조로 다시 푼다).
- 해석 기억이 믿는 것은 폴더의 신원이다. 신원은 그대로이고 경로만 바뀌는 변경(폴더 통째 이동 뒤 같은 링크가 이동한 폴더를 가리키게 고치는 일)은 이 프로세스가 하면 이동 · 삭제
  이벤트가 기억을 비워 처리하지만, 다른 프로세스가 하면 다음 이동 · 삭제 이벤트까지 낡은 경로를 쓴다.
- POSIX 의 `open(이름, dir_fd=fd)`: 이 이벤트에는 기준 폴더가 실리지 않아 상대 이름을 현재 폴더 기준으로만 본다(`dir_fd` 를 싣는 다른 이벤트는 위처럼 푼다).
- 와일드카드가 실홈 위쪽 조각에 든 `glob` 패턴: 폴더가 있으면 안쪽의 `scandir` 이 잡지만 없는 기계에서는 시도로 기록되지 않는다.
- 실홈의 `CODEX_HOME` 은 conftest 임포트 시점에 한 번 잰다. 그 뒤에 바뀐 부모 환경은 모른다.
- `Path.mkdir(exist_ok=True)` 처럼 제품 코드가 `OSError` 를 삼키는 자리: 막힌 시도가 예외로는 안 보이지만 기록은 남아 시험 끝에 실패한다.
- 이름 있는 파이프 · 메일슬롯(`\\\\.\\pipe\\x`)은 볼륨이 아니고 OS 에 위치를 물으면 서버의 연결 하나를 소비하므로 보지 않고 지나간다. 사용자가 이름을 붙인 SMB 공유(`\\\\localhost\\Users`)는
  공유 이름에서 폴더를 알 수 없어 보지 못한다(`C$` 꼴만 드라이브로 푼다).
- Claude · Kimi · Grok 의 홈. 이 감시는 Codex 홈만 지킨다.

시험이 자기 홈을 쓰려면 `sealed_home` 이나 `monkeypatch.setattr(Path, "home", ...)` / `CODEX_HOME` 을 tmp 로 돌린다 - 그 경로는 실홈이 아니라 막히지 않는다.

동시성: 기록(`_touches`)과 보호 대상(`_extra` · `_active`)의 변경은 `_lock` 하나로 직렬화한다. `_active` 는 통째로 바뀌는 튜플이라 훅의 읽기는 잠금 없이 일관된 값을 본다.
`protecting()` 은 시험을 돌리는 스레드가 쓰는 이음매다.
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import threading
import urllib.parse
from contextlib import contextmanager

# 이벤트별로 어느 인자가 경로인가. FOLLOW = 내용이나 목록을 읽고 쓰는 자리(링크가 가리키는 실제 위치까지 본다), NAME = 이름 자체를 만들고 지우고 바꾸는 자리
# (마지막 조각의 링크는 따라가지 않는다), TARGET = 별칭이 가리킬 곳(별칭 이름이 든 인자 자리, 없으면 None). `os.replace` 는 `os.rename` 이벤트로 나온다.
_FOLLOW = {
    "open": (0,),
    "os.scandir": (0,), "os.listdir": (0,), "os.walk": (0,), "os.fwalk": (0,),
    "glob.glob": (0,), "glob.glob/2": (0, 2),               # (pathname, recursive, root_dir, dir_fd) - 상대 패턴은 root_dir 기준이다
    "pathlib.Path.glob": (0,), "pathlib.Path.rglob": (0,), "pathlib.Path.walk": (0,),
    "os.chmod": (0,), "os.chown": (0,), "os.utime": (0,), "os.truncate": (0,),
    "os.setxattr": (0,), "os.removexattr": (0,), "os.getxattr": (0,), "os.listxattr": (0,),     # POSIX 확장 속성 - 이벤트가 있다
    "shutil.copyfile": (0, 1), "shutil.copymode": (0, 1), "shutil.copystat": (0, 1), "shutil.copytree": (0, 1),
    "_winapi.CopyFile2": (0, 1), "shutil.chown": (0,),
    "shutil.make_archive": (0, 2), "shutil.unpack_archive": (0, 1),
    "sqlite3.connect": (0,), "os.startfile": (0,),
}
_NAME = {
    "os.mkdir": (0,), "os.remove": (0,), "os.rmdir": (0,), "os.rename": (0, 1),
    "os.symlink": (1,), "os.link": (1,), "_winapi.CreateJunction": (1,),
    "shutil.rmtree": (0,), "shutil.move": (0, 1),
}
_TARGET = {"os.symlink": (0, 1), "os.link": (0, None), "_winapi.CreateJunction": (0, None)}
# 상대 이름이 어느 `dir_fd` 기준인가 (POSIX) - {경로 인자 자리: dir_fd 인자 자리}. `open` 이벤트에는 dir_fd 가 실리지 않는다.
_DIR_FD = {
    "os.remove": {0: 1}, "os.rmdir": {0: 1}, "os.mkdir": {0: 2}, "os.chmod": {0: 2}, "os.chown": {0: 3}, "os.utime": {0: 3},
    "os.symlink": {1: 2}, "os.link": {0: 2, 1: 3}, "os.rename": {0: 2, 1: 3}, "shutil.rmtree": {0: 1}, "os.fwalk": {0: 4},
    "glob.glob/2": {0: 3, 2: 3},                              # (pathname, recursive, root_dir, dir_fd)
}
_FD_OR_PATH = frozenset({"open", "os.scandir", "os.listdir", "os.chmod", "os.chown", "os.utime", "os.truncate",
                         "os.setxattr", "os.removexattr", "os.getxattr", "os.listxattr"})   # 첫 인자가 파일 기술자일 수 있다
_WATCHED = frozenset((*_FOLLOW, *_NAME, *_TARGET))           # 훅은 프로세스의 모든 감사 이벤트에 불리므로 맨 앞에서 거른다
_CWD_WHEN_NONE = frozenset({"os.scandir", "os.listdir"})     # 경로 없이 부르면 현재 폴더다

# 폴더가 지워지거나 옮겨지는 이벤트 - 해석 기억을 비운다. 정확성은 신원 검증이 맡고(아래 `_resolved_dir`), 이것은 **번호 재사용**을 막는 보조다: POSIX 는 지운 폴더의 inode 번호를
# 곧바로 새 폴더가 받을 수 있어, 지운 폴더의 기억이 새 폴더(예: 실홈을 가리키는 링크의 대상)의 신원과 같아 보이는 일을 순차적인 지우기 → 만들기에서는 여기서 끊는다.
_RESHAPE = frozenset({"os.remove", "os.rmdir", "os.rename", "shutil.rmtree", "shutil.move"})

_LINUX = sys.platform.startswith("linux")                    # 파일 기술자를 경로로 푸는 `/proc/self/fd` 가 있는 곳
_lock = threading.Lock()                                     # `_touches` · `_extra` · `_active` 의 변경을 직렬화한다 (기억 `_resolved_dirs` 는 신원으로 검증되므로 잠금 밖)
_touches: list[str] = []
_reentry = threading.local()
_installed = False
_extra: list[str] = []                                       # `protecting()` 이 시험 동안 더한 가짜 실홈 (문자 그대로의 정규화 경로)
_resolved_dirs: dict[str, tuple[str, tuple[int, int], bool]] = {}   # 문자 그대로의 폴더 -> (링크를 푼 폴더, 그때 폴더의 신원, 링크 없이 제자리인가)
_root_memo: dict[str, tuple[tuple, tuple[str, ...]]] = {}    # 실홈 -> (그 위치를 정한 신원 표지, 비교용 모양들) - 매번 표지를 다시 재서 위치가 바뀌면 다시 푼다
_on_reshape = None                                           # 시험 이음매 - 이동 · 삭제 이벤트에서 기억을 비운 직후 불린다 (이벤트와 실제 변경 사이의 순서를 고정하는 시험용)


def _fs_path(path) -> str | None:
    """감사 이벤트의 인자를 문자열 경로로. 경로가 아니면(파일 기술자 · None · 모드 문자열) None."""
    try:
        if isinstance(path, int):
            return None
        if isinstance(path, bytes):
            return os.fsdecode(path)
        if isinstance(path, str):
            return path
        path = os.fspath(path)
        return os.fsdecode(path) if isinstance(path, bytes) else path
    except (TypeError, ValueError):
        return None


def _fd_dir(fd) -> str | None:
    """파일 기술자가 가리키는 경로 (Linux 의 `/proc/self/fd`). 다른 플랫폼은 알 수 없다."""
    if not _LINUX or not isinstance(fd, int) or isinstance(fd, bool) or fd < 0:
        return None
    try:
        return os.readlink(f"/proc/self/fd/{fd}")
    except (OSError, ValueError):
        return None


def _is_pipe_path(path: str) -> bool:
    """Windows 의 이름 있는 파이프 · 메일슬롯(`\\\\.\\pipe\\x`, `\\\\?\\pipe\\x`, `//./pipe/x`, `\\\\?\\GLOBALROOT\\Device\\NamedPipe\\x`)인가. 볼륨이 아니라 보호 홈의 별칭일 수 없고,
    경로를 OS 에 물으면(`realpath` · `stat`) 살아 있는 파이프에 연결해 서버가 기다리던 연결 하나를 소비한다(2026-10-19 자체 점검, 합성 파이프로 확인)."""
    parts = path.replace("/", "\\").split("\\")
    if len(parts) < 4 or parts[0] or parts[1] or parts[2] not in (".", "?"):
        return False
    first = parts[3].lower()
    if first in ("pipe", "mailslot"):
        return True
    return first == "globalroot" and len(parts) > 5 and parts[4].lower() == "device" and parts[5].lower() in ("namedpipe", "mailslot")


def _windows_alias(path: str) -> str:
    """같은 위치를 다른 이름 공간으로 부르는 Windows 경로를 드라이브 문자 모양으로 되돌린다: 확장 길이 접두사와 장치 접두사(`\\\\?\\C:\\x`, `\\\\.\\C:\\x`), 볼륨 GUID와 장치 이름 모양
    (`\\\\?\\Volume{...}\\x`, `\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\x` - 접두사를 떼면 상대 경로가 되어 비교를 빠져나가므로 OS 에게 실제 위치를 묻는다), SMB 관리 공유
    (`\\\\주소\\C$\\x` -> `C:\\x`). 이 PC 를 부르는 이름은 끝이 없어서(`localhost` · 루프백 대역 · IPv6 리터럴 · 랜 주소 · 별칭) 주소를 가리지 않는다 - 다른 PC 의 같은 꼬리 경로를
    막는 쪽으로만 틀리고 놓치는 쪽으로는 틀리지 않는다. 그 밖의 UNC 는 그대로 둔다."""
    if path[:2] == "//":
        path = path.replace("/", "\\")
    if not path.startswith("\\\\"):
        return path
    if path[:4] in ("\\\\?\\", "\\\\.\\"):
        rest = path[4:]
        if rest[1:2] == ":":
            return rest
        if rest[:4].upper() == "UNC\\":
            path = "\\\\" + rest[4:]
        else:
            try:
                final = os.path.realpath(path)
            except (OSError, ValueError):
                return path
            return final[4:] if final[:4] == "\\\\?\\" and final[5:6] == ":" else final
    share, _, tail = path[2:].partition("\\")[2].partition("\\")
    if len(share) == 2 and share[0].isascii() and share[0].isalpha() and share[1] == "$":
        return share[0] + ":\\" + tail
    return path


def _absolute(path: str) -> str:
    """절대 경로(대소문자는 그대로). Windows 에서는 같은 위치의 다른 이름 공간 모양을 먼저 드라이브 문자 모양으로 되돌린다(`_windows_alias`)."""
    if os.name == "nt":
        path = _windows_alias(path)
    return os.path.abspath(path)


def _norm(path: str) -> str:
    """비교용 절대 경로."""
    return os.path.normcase(_absolute(path))


def _sqlite_path(database: str) -> str:
    """`sqlite3.connect(uri=True)` 의 `file:` 주소를 경로로. 감사 이벤트는 `uri` 여부를 싣지 않아 `file:` 로 시작하면 주소로 읽는다(아니면 그냥 파일 이름이다).
    `file:///C:/x` · `file:C:/x` · `file://localhost/C:/x` · `file:/C:/x?mode=ro` 가 모두 같은 파일이다."""
    if database[:5].lower() != "file:":
        return database
    rest = database[5:].split("?", 1)[0].split("#", 1)[0]
    if rest.startswith("//"):
        authority, slash, tail = rest[2:].partition("/")
        if authority.lower() in ("", "localhost"):
            rest = slash + tail
    path = urllib.parse.unquote(rest).split("\x00", 1)[0]       # `%00` 은 sqlite 안에서 파일 이름을 끝낸다 (C 문자열) - 뒤는 열리지 않는다
    if os.name == "nt" and len(path) > 2 and path[0] == "/" and path[2] == ":":
        path = path[1:]                                      # Windows 의 `/C:/...` 는 앞의 슬래시를 뗀다
    return path


def _identity(directory: str):
    """폴더의 신원 `(장치, 파일 번호)` - 링크를 따라간 끝의 폴더 기준이다. 없는 폴더나 파일 번호를 못 주는 파일시스템은 None (그런 폴더는 기억하지 않는다)."""
    try:
        info = os.stat(directory)
    except OSError:
        return None
    return (info.st_dev, info.st_ino) if info.st_ino else None


def _resolved_dir(directory: str) -> str:
    """링크를 푼 폴더. 시험 한 번에 수만 번 불리는 훅이라 폴더 단위로 기억한다 - `realpath` 가 호출당 100us 대라 기억이 없으면 전체 스위트가 1할 넘게 느려진다.

    정확성은 **신원 검증**이 맡는다: 같은 문자열의 폴더라도 링크가 새로 얹히거나 걷혀 가리키는 폴더가 바뀌면 `stat` 의 신원이 달라 기억을 버린다.
    (감사 이벤트는 구조 변경 **전**에 불리고 스레드마다 순서가 달라, 이벤트로 비우는 것만으로는 해석을 시작한 스레드가 비운 뒤에 낡은 값을 되돌려 놓을 수 있다 - 2026-10-19 2차 리뷰.)
    해석하는 동안 신원이 바뀌었으면 결과를 쓰지도 기억하지도 않고 다시 푼다. 기억한 **풀린 위치**도 같은 신원이어야 한다: 같은 폴더가 통째로 옮겨져 신원은 그대로이고 경로만 바뀌면(옮기기 전에
    다른 스레드가 낡은 값을 넣어 두었어도) 풀린 위치의 신원이 달라 기억을 버린다 - 2026-10-19 4차 리뷰. 폴더를 지우거나 옮기는 이벤트(`_RESHAPE`)는 기억을 추가로 비운다 - 신원(inode 번호)은
    지운 폴더의 것을 새 폴더가 물려받을 수 있어서, 순차적인 지우기 → 만들기에서 낡은 기억이 새 폴더의 신원과 같아 보이는 일을 끊는다."""
    value = ""
    for _ in range(4):
        before = _identity(directory)
        if before is None:                                   # 없는 폴더 · 신원을 못 주는 파일시스템 - 검증할 근거가 없으니 기억하지 않고 매번 푼다
            return _norm(os.path.realpath(directory))
        kept = _resolved_dirs.get(directory)
        if kept is not None and kept[1] == before and (kept[2] or _identity(kept[0]) == before):
            return kept[0]
        value = _norm(os.path.realpath(directory))
        if _identity(directory) == before:
            if len(_resolved_dirs) > 8192:
                _resolved_dirs.clear()
            _resolved_dirs[directory] = (value, before, value == _norm(directory))   # 링크 없이 제자리면 풀린 위치 검증을 건너뛴다
            return value
    return value                                             # 구조가 계속 바뀌는 중 - 가장 최근 해석을 기억 없이 쓴다


def _is_link(path: str) -> bool:
    """symlink 이거나 junction 같은 재해석 지점인가. `lstat` 은 감사 이벤트가 없고 링크를 따라가지 않는다."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _real(absolute: str, follow: bool) -> str:
    """symlink/junction 을 푼 비교용 경로. 마지막 조각이 링크일 때만(그리고 follow 일 때만) 그 대상까지 풀고, 아니면 부모 폴더만 푼다(링크 자체를 다루는 일).
    마지막 조각에 `~` 가 있으면 Windows 8.3 짧은 이름(`CODEX~1`)일 수 있어 `realpath` 로 긴 이름을 편다 - 부모 폴더 쪽의 짧은 이름은 위의 폴더 해석이 이미 편다."""
    head, tail = os.path.split(absolute)
    if (follow and _is_link(absolute)) or ("~" in tail and (follow or not _is_link(absolute))):
        return _norm(os.path.realpath(absolute))
    return _norm(os.path.join(_resolved_dir(head), tail))


def _kernel_real(raw: str, follow: bool) -> str:
    """POSIX 커널의 뜻으로 푼 실제 위치 - 링크를 **푼 다음에** `..` 를 적용한다(`abspath` 는 `..` 를 문자 그대로 먼저 접는다). `..` 가 든 경로에만 쓴다.
    이름만 다루는 이벤트는 `_real` 처럼 마지막 조각을 풀지 않는다 - `os.remove("a/../link")` 의 `link` 는 링크 자체다."""
    head, tail = os.path.split(raw)
    if follow or tail in ("", os.curdir, os.pardir):
        return _norm(os.path.realpath(raw))
    return _norm(os.path.join(os.path.realpath(head or os.curdir), tail))


def _too_broad(root: str) -> bool:
    """홈이라기엔 너무 넓은 폴더 - 임시 폴더나 이 레포를 품은 것(드라이브 뿌리 · 프로필 ...). 그런 `CODEX_HOME` 을 막으면 시험 자신의 임시 폴더까지
    막혀 아무 시험도 못 돈다."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    below = root if root.endswith(os.sep) else root + os.sep       # 파일시스템 · 드라이브 뿌리(`/` · `c:\`)는 이미 구분자로 끝난다
    for keep in (tempfile.gettempdir(), repo):
        kept = _norm(keep)
        if kept == root or kept.startswith(below):
            return True
    return False


def real_roots() -> tuple[str, ...]:
    """이 기계의 진짜 Codex 홈 - 프로필의 `.codex`(`Path.home()` 이 푸는 곳과 `USERPROFILE` · `HOME` 이 가리키는 곳)와 부모 셸이 `CODEX_HOME` 으로 준 폴더.

    conftest 가 임포트되는 시점에 한 번 잰다. 그 뒤에 도는 `_hermetic_cli_profile_env` 가 `CODEX_HOME` 을 지우므로 늦으면 놓친다.
    """
    profiles = [os.path.expanduser("~"), os.environ.get("USERPROFILE"), os.environ.get("HOME")]
    found = [os.path.join(profile, ".codex") for profile in profiles if profile and profile != "~"]
    if os.environ.get("CODEX_HOME"):
        found.append(os.environ["CODEX_HOME"])
    return tuple(dict.fromkeys(root for root in map(_norm, found) if root and not _too_broad(root)))


def _root_forms(root: str) -> tuple[str, ...]:
    """한 실홈의 비교용 모양 - 문자 그대로와 링크를 푼 것(프로필이나 `.codex` 자체가 junction 이면 둘이 다르다)."""
    lexical = _norm(root)
    try:
        real = _norm(os.path.realpath(root))
    except (OSError, ValueError):
        real = lexical
    return (lexical,) if real == lexical else (lexical, real)


ROOTS: tuple[str, ...] = real_roots()
_active: tuple[str, ...] = ROOTS                             # 지금 보호 중인 모든 실홈 - `protecting()` 이 들고 날 때 통째로 바꾼다


def _live_root_forms(root: str) -> tuple[str, ...]:
    """실홈 하나의 **지금** 비교용 모양들. 실홈의 실제 위치는 프로필이나 `.codex` 의 링크가 바뀌면 달라지므로(2026-10-19 4차 리뷰: 프로필 링크가 A 에서 B 로 바뀌었는데 A 아래만 막았다)
    매번 부모 폴더와 실홈 자신의 신원을 재어 표지가 달라졌을 때만 다시 푼다. 없는 실홈도 표지(None)가 있으니 Codex 가 없는 기계에서도 비용은 같다(`stat` 둘)."""
    forms = ()
    for _ in range(3):
        token = (_identity(os.path.dirname(root)), _identity(root))
        kept = _root_memo.get(root)
        if kept is not None and kept[0] == token:
            return kept[1]
        forms = _root_forms(root)
        if (_identity(os.path.dirname(root)), _identity(root)) == token:
            if len(_root_memo) > 256:
                _root_memo.clear()
            _root_memo[root] = (token, forms)
            return forms
    return forms


def _current_forms() -> tuple[str, ...]:
    """지금 보호 중인 모든 실홈의 모양들 (한 번의 검사에서 한 번만 잰다)."""
    return tuple(dict.fromkeys(form for root in _active for form in _live_root_forms(root)))


def _inside(form: str, protected: tuple[str, ...]) -> bool:
    return any(form == root or form.startswith(root + os.sep) for root in protected)


def _label(lexical: str, form: str) -> str:
    return lexical if form == lexical else f"{lexical} -> {form}"


def _decide(raw: str, absolute: str, lexical: str, follow: bool, protected: tuple[str, ...]) -> str | None:
    """실홈 안을 가리키면 기록용 문자열을, 아니면 None 을 돌려준다.

    POSIX 에서 `..` 가 든 경로는 **커널의 뜻**으로 푼 위치 하나로만 판단한다: 커널은 링크를 푼 다음에 `..` 를 적용하므로 `abspath` 가 문자 그대로 접은 경로는 실제로 열리는 파일이 아니다.
    접은 경로도 함께 보면 둘 다 실홈 밖인 정상 읽기를 오탐한다(2026-10-19 4차 리뷰). 커널의 뜻으로 풀 수 없을 때만 문자 그대로 접은 쪽으로 물러선다."""
    if os.name != "nt" and ".." in raw.split(os.sep):
        try:
            form = _kernel_real(raw, follow)
        except (OSError, ValueError):
            form = None
        if form is not None:
            return _label(lexical, form) if _inside(form, protected) else None
    if _inside(lexical, protected):
        return lexical
    form = _real(absolute, follow)
    return _label(lexical, form) if form != lexical and _inside(form, protected) else None


def _check(event: str, value, *, follow: bool, base: str | None = None, dir_fd=None) -> None:
    """인자 하나가 실홈 안을 가리키면 기록하고 막는다. 가리키는 곳은 문자 그대로 먼저, 아니면 링크를 푼 실제 위치로 본다."""
    if value is None and event in _CWD_WHEN_NONE:
        value = "."
    raw = _fs_path(value)
    if raw is None and event in _FD_OR_PATH:
        raw = _fd_dir(value)                                 # `os.listdir(fd)` · `open(fd)` - Linux 에서만 풀린다
    if raw is None:
        return
    if event == "sqlite3.connect":
        raw = _sqlite_path(raw)
    if os.name == "nt" and _is_pipe_path(raw):
        return                                               # 파이프 · 메일슬롯은 볼륨이 아니다 - OS 에 위치를 물으면 서버의 연결 하나를 소비한다
    try:
        if not os.path.isabs(raw):
            anchor = base if base is not None else _fd_dir(dir_fd)
            if anchor:
                raw = os.path.join(anchor, raw)              # 상대 경로는 별칭이 놓일 폴더(대상) 또는 `dir_fd` 가 가리키는 폴더(POSIX) 기준이다
        absolute = _absolute(raw)
        hit = _decide(raw, absolute, os.path.normcase(absolute), follow, _current_forms())
    except (OSError, ValueError):
        return                                               # 풀 수 없는 경로(잘못된 이름 · 권한)는 실홈을 가리킨다고 볼 근거가 없다
    if hit is not None:
        with _lock:
            _touches.append(f"{event} {hit}")
        raise PermissionError(f"hermetic tests: the real Codex home is off limits ({event} {hit})")


def _link_folder(made: str) -> str:
    """링크 이름이 놓이는 폴더 - 상대 대상은 이 폴더 기준으로 풀린다. 이름의 부모 사슬에 든 링크와 `..` 는 OS 의 뜻으로 푼다: POSIX 는 링크를 푼 다음에 `..` 를 적용하므로 `abspath` 로 먼저 접으면
    다른 폴더가 된다(2026-10-19 4차 리뷰). Windows 는 `..` 를 문자 그대로 먼저 접는다."""
    parent = os.path.dirname(made) if os.name != "nt" else os.path.dirname(os.path.abspath(made))
    try:
        return os.path.realpath(parent or os.curdir)
    except (OSError, ValueError):
        return os.path.dirname(os.path.abspath(made))


def _check_glob(event: str, pathname, recursive, root_dir, dir_fd) -> None:
    """`glob.glob(pathname, root_dir=, dir_fd=)` 가 실제로 푸는 곳: 패턴은 `root_dir` 아래에서, 상대 경로는 `dir_fd` 가 가리키는 폴더 아래에서 풀린다. 절대 `root_dir`(또는 절대 패턴)이면
    `dir_fd` 는 쓰이지 않는다. 인자를 따로 보면 합쳐야만 실홈을 가리키는 조합을 놓친다(2026-10-19 4차 리뷰)."""
    pat, root = _fs_path(pathname), _fs_path(root_dir)
    joined = pat if pat is None or os.path.isabs(pat) or not root else os.path.join(root, pat)
    if joined is not None:
        _check(event, joined, follow=True, dir_fd=dir_fd)
    if root is not None:
        _check(event, root, follow=True, dir_fd=dir_fd)


def _audit(event: str, args: tuple) -> None:
    if event not in _WATCHED or getattr(_reentry, "on", False):
        return
    if event in _RESHAPE:
        _resolved_dirs.clear()
        if _on_reshape is not None:
            _on_reshape(event, args)
    _reentry.on = True
    try:
        fds = _DIR_FD.get(event, {})
        if event == "glob.glob/2" and len(args) >= 4:
            _check_glob(event, *args[:4])
            return
        for i in _FOLLOW.get(event, ()):
            if i < len(args):
                _check(event, args[i], follow=True, dir_fd=args[fds[i]] if i in fds and fds[i] < len(args) else None)
        for i in _NAME.get(event, ()):
            if i < len(args):
                _check(event, args[i], follow=False, dir_fd=args[fds[i]] if i in fds and fds[i] < len(args) else None)
        target = _TARGET.get(event)
        if target is not None and target[0] < len(args):
            at, link = target
            base = None
            if link is not None and link < len(args):
                made = _fs_path(args[link])
                if made and not os.path.isabs(made) and link in fds and fds[link] < len(args):
                    anchor = _fd_dir(args[fds[link]])        # 링크 이름이 `dir_fd` 기준이면 링크가 실제로 놓이는 폴더는 그 fd 가 가리키는 곳이다 (POSIX)
                    made = os.path.join(anchor, made) if anchor else made
                base = _link_folder(made) if made else None   # 상대 대상은 링크가 놓일 폴더 기준이다
            _check(event, args[at], follow=True, base=base, dir_fd=args[fds[at]] if at in fds and fds[at] < len(args) else None)
    finally:
        _reentry.on = False


def install() -> None:
    """감사 훅을 한 번만 건다. 훅은 프로세스가 끝날 때까지 남지만 실홈 밖의 경로에는 아무 일도 하지 않는다."""
    global _installed
    if not _installed:
        sys.addaudithook(_audit)
        _installed = True


@contextmanager
def protecting(root):
    """감시 자체를 재는 시험이 가짜 실홈을 잠시 보호 대상에 더한다. 이 기계에 Codex 가 있든 없든 같은 결과가 나오게 하는 이음매다.
    들어간 동안만 유효하고 실제 `ROOTS` 는 건드리지 않는다. 폴더가 있어도 없어도 된다."""
    global _active
    lexical = _norm(os.fspath(root))
    with _lock:
        _extra.append(lexical)
        _active = (*ROOTS, *_extra)
    try:
        yield lexical
    finally:
        with _lock:
            _extra.remove(lexical)
            _active = (*ROOTS, *_extra)


def mark() -> int:
    with _lock:
        return len(_touches)


def take(since: int) -> list[str]:
    """`since` 이후에 기록된 시도를 가져가며 기록에서 지운다 - 감시 자체를 재는 시험이 자기가 일으킨 시도를 소비할 때 쓴다. 복사와 삭제는 한 번에(다른 스레드의 기록을 잃지 않는다)."""
    with _lock:
        got = _touches[since:]
        del _touches[since:]
    return got

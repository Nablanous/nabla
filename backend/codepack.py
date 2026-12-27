"""설치본의 바이트코드를 층마다 파일 하나로 읽는다(D781) - 낱개 `.pyc` 수백 개를 여는 대신.

서버를 켜면 모듈 천 개쯤을 import 한다. 낱개로 두면 파일마다 찾기 · 열기 · 백신 검사가 붙어, import 시간의 절반이 코드를 읽는 데가 아니라 파일을
여는 데 든다. 그래서 포장(`desktop/scripts/code_pack.py`)이 컴파일한 바이트코드를 층마다 `code.pack` 하나로 모으고 낱개는 지운다.

- `resources/python/code.pack` - 동봉 런타임의 꾸러미들. 표준 라이브러리는 이미 있는 `python312.zip`(압축하지 않은 묶음) 안의 자리를 가리킨다
- `resources/app/code.pack` - 이 앱의 `backend`

**소스는 그대로 있다.** `__file__` · `__path__` · 추적(traceback)이 가리키는 곳은 낱개로 읽을 때와 같고, 꾸러미가 없거나 이 파이썬의 것이 아니면
한 줄을 남기고 파이썬의 원래 길(낱개 파일)로 돈다 - 느릴 뿐 같은 코드다. 개발 checkout 에는 꾸러미가 없어 아무 일도 하지 않는다. 우리만의 기술
(`desktop/release-hygiene.json` 의 `compiled_only`, D801)만 소스를 싣지 않는다 - 그 자리에는 `x.pyc` 가 있어 꾸러미 없이도 돈다.

`backend/__init__.py` 가 부른다 - 그래서 `python -m backend.…` 로 뜨는 모든 프로세스가 덕을 본다. 이 파일과 `backend/__init__.py` 는 꾸러미를 걸기 전에
읽히므로 낱개로 남는다. 켜는 길의 맨 앞이라 표준 라이브러리도 이미 올라와 있는 것만 쓴다.
"""
import _imp
import marshal
import mmap
import os
import sys
from importlib.machinery import PathFinder, SourceFileLoader, SourcelessFileLoader
from importlib.util import MAGIC_NUMBER, spec_from_file_location

NAME = "code.pack"
#: 꾸러미의 머리 - 형식 이름 · 이 파이썬의 바이트코드 판 · 파일 전체 길이(8바이트) · 색인 길이(4바이트). 뒤로 색인과 바이트코드가 이어진다
FORMAT = b"NABLAPK1"
HEAD = len(FORMAT) + len(MAGIC_NUMBER) + 12


class _Source(SourceFileLoader):
    """소스의 자리에 있는 모듈 - 바이트코드만 꾸러미에서 온다. 소스를 싣지 않은 모듈(D801)도 같은 자리를 가리키고, 추적은 줄의 글 없이 번호만 보인다"""

    def __init__(self, name, path, code):
        super().__init__(name, path)
        self._code = code

    def get_code(self, fullname):
        code = marshal.loads(self._code)
        _imp._fix_co_filename(code, self.path)        # 낱개 `.pyc` 를 읽을 때와 같다 - 추적이 진짜 소스를 가리킨다
        return code


class _Archived(SourcelessFileLoader):
    """`python312.zip` 안의 표준 라이브러리 - 소스가 없다"""

    def __init__(self, name, path, code):
        super().__init__(name, path)
        self._code = code

    def get_code(self, fullname):
        return marshal.loads(self._code)


class Finder:
    """꾸러미에 든 모듈의 자리를 답한다. 없는 이름(확장 모듈 · 이름공간 꾸러미 · 선택 의존성)은 파이썬의 원래 찾기로 넘어간다"""

    def __init__(self, layers):
        self.layers = layers

    def find_spec(self, name, path=None, target=None):
        for rows, roots in self.layers:
            row = rows.get(name)
            if row is not None:
                break
        else:
            return None
        root, package, start, end = row
        folder, code, loader, suffix = roots[root]
        stem = folder + os.sep + name.replace(".", os.sep)
        file = f"{stem}{os.sep}__init__{suffix}" if package else stem + suffix
        # 하위 모듈은 부모 꾸러미가 그 폴더를 가리킬 때만 답한다 - 다른 곳에 놓인 같은 이름의 꾸러미에 우리 조각을 섞지 않는다
        if path is not None and os.path.dirname(stem) not in path:
            return None
        return spec_from_file_location(name, file, loader=loader(name, file, code[start:end]),
                                       submodule_search_locations=[stem] if package else None)


def _map_unheld(file):
    """파일을 메모리에 걸고 열린 손잡이를 남기지 않는다(Windows). `mmap` 이 스스로 연 파일은 손잡이를 끝까지 쥐어서, 이 파이썬이 하나라도 도는 동안(터미널의
    `nabla`, 다른 앱이 띄운 MCP 서버) 업데이트가 설치 폴더를 옮기지 못한다. 걸어 둔 것만 남으면 실행 파일처럼 옮길 수 있다"""
    import _winapi

    name = "Local\\nabla-code-" + os.urandom(16).hex()          # `mmap` 은 이름으로만 이어받는다. 남이 먼저 만들어 둘 수 없는 이름이다
    held = [_winapi.CreateFile(file, _winapi.GENERIC_READ, 1, 0, _winapi.OPEN_EXISTING, 0, 0)]      # 1: FILE_SHARE_READ - 거는 동안 아무도 쓰지 못한다
    try:
        held.append(_winapi.CreateFileMapping(held[0], 0, _winapi.PAGE_READONLY, 0, 0, name))
        return mmap.mmap(-1, os.stat(file).st_size, tagname=name, access=mmap.ACCESS_READ)
    finally:
        for handle in held:
            _winapi.CloseHandle(handle)


def _map(file):
    if sys.platform == "win32":
        try:
            return _map_unheld(file)
        except FileNotFoundError:
            raise
        except OSError:
            pass                         # 이름을 만들지 못하게 가둔 자식(에이전트의 샌드박스) - 짧게 도는 것이라 손잡이를 쥐어도 된다
    with open(file, "rb") as f:
        return mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)


def _view(file, size=None):
    view = memoryview(_map(file))
    if size is not None and len(view) != size:
        raise ValueError(f"{os.path.basename(file)} is not the one this pack was made with")
    return view


def whole(folder):
    """`folder` 의 꾸러미 파일 - 머리를 확인했다. 이 파이썬의 것이 아니거나 잘린 파일이면 `ValueError`"""
    pack = _view(os.path.join(folder, NAME))
    if bytes(pack[:HEAD - 12]) != FORMAT + MAGIC_NUMBER:
        raise ValueError("made for another Python")
    if int.from_bytes(pack[HEAD - 12:HEAD - 4], "little") != len(pack):
        raise ValueError("cut short")
    return pack


def index(pack):
    """꾸러미 → (뿌리들의 `(층 안의 경로, 묶음의 크기)`, 모듈 이름 → 자리, 바이트코드)"""
    body = HEAD + int.from_bytes(pack[HEAD - 4:HEAD], "little")
    return *marshal.loads(pack[HEAD:body]), pack[body:]


def read(folder):
    """`folder` 의 꾸러미 하나 → (모듈 이름 → 자리, 뿌리들)"""
    roots, rows, code = index(whole(folder))
    return rows, [
        (os.path.join(folder, *where.split("/")) if where else folder,
         _view(os.path.join(folder, *where.split("/")), size) if size else code,
         _Archived if size else _Source, ".pyc" if size else ".py")
        for where, size in roots]


def install(app):
    """`app`(이 앱의 층)과 파이썬 층의 꾸러미를 import 의 길에 건다 - 두 번 불러도 한 번만 걸린다"""
    if any(isinstance(finder, Finder) for finder in sys.meta_path):
        return
    layers = []
    for folder in (app, sys.prefix):
        try:
            layers.append(read(folder))
        except FileNotFoundError:
            continue                     # 꾸러미가 없는 층(개발용 파이썬)은 낱개 파일로 돈다
        except Exception as e:           # noqa: BLE001 - 어떤 까닭이든 낱개 파일로 돌면 된다
            print(f"nabla: {os.path.join(folder, NAME)} is not used ({type(e).__name__}: {e})", file=sys.stderr)
    if layers:
        at = sys.meta_path.index(PathFinder) if PathFinder in sys.meta_path else len(sys.meta_path)
        sys.meta_path.insert(at, Finder(layers))

"""빌드된 화면(`frontend/dist`)을 API 와 같은 출처로 내준다 — `NABLA_UI_DIST` 가 있을 때만(D145).

설치본에서만 쓴다. 상주와 테스트는 vite 가 화면을 내주므로 이 env 가 없고, 그때는 아무것도 하지 않는다.

같은 출처여야 하는 까닭은 선호가 아니라 제약이다 — `frontend/src/api.js` 는 상대 경로 `/api/...` 와 `location.host` 로
요청과 WebSocket 주소를 만들고, `http_guard` 는 민감 경로를 `Sec-Fetch-Site` 가 same-origin 일 때만 받는다.

FastAPI 의 `app.frontend()`(0.138 부터)는 경로를 `app.routes` 가 아니라 낮은 우선순위 목록에 넣는다. 일반 라우트가 먼저
맞으므로 라우트 순서 골든(`app.routes` 를 훑는다)과 OpenAPI 가 바뀌지 않고, 없는 API 경로는 여전히 JSON 404, 메서드가
틀린 요청은 405 로 남는다. 화면에 라우터가 없어(탭은 상태 문자열이다) 없는 경로를 `index.html` 로 돌릴 이유가 없으므로
fallback 은 끈다 — 없는 파일은 404 다.

미리 압축한 파일(D685 M3) — 설치본의 화면 묶음은 압축이 되는 큰 파일을 `<파일>.br` 로만 싣는다(`desktop/scripts/lib.mjs` 의
precompressBundle). 원래 이름의 파일이 없고 `.br` 짝이 있으면 `_Precompressed` 가 그 응답을 혼자 끝까지 낸다 — `br` 을 받는 클라이언트에는
그 바이트에 `Content-Encoding: br`, 받지 않는 클라이언트에는 128 KiB 씩 풀어 흘린 바이트다(`brotli`, 처음 풀 때만 import 한다).
- 뿌리 폴더는 층이 설 때 한 번 열어 쥐고(`_Root`), 파일은 그 자리에서 한 번만 연다: 폴더 밖 · 링크 · 재해석 지점을 그 핸들로 거른 뒤 같은
  핸들에서 읽는다(경로로 다시 열지 않는다).
- 크기 표의 별명도 막기 위해 연 파일의 정체를 시작 시점과 요청 시점의 `.nabla-br-meta.json` 에 각각 맞댄다(nablad 와 같은 규칙).
- 조건부 요청(`If-None-Match` · `If-Modified-Since`)과 `HEAD` 는 파일의 크기 · 시각에서 낸 머리만으로 답한다 - `.br` 을 풀지 않는다.
  푼 크기는 압축할 때 적은 표(`PRECOMPRESS_META`, HTTP 로 내지 않는다)에서 읽고, 표에 없거나 `.br` 의 크기가 다르면 `Content-Length` 없이 흘린다.
- 일반 파일과 미리 압축한 파일 모두 범위 요청(`Range`)에는 파일 전체를 낸다(`Accept-Ranges: none`).
이 층은 압축(`gzip_middleware`) 바깥, CORS · 인증 · BrowserGuard 안쪽에 선다(`attach_precompressed` 를 압축 층 다음에 부른다 - 나중에 더한
미들웨어가 바깥이다). 그래서 압축 층이 푼 바이트를 이벤트 루프에서 다시 gzip 으로 싸지 않고, 이 층이 내는 응답에는 캐시 머리를 스스로 단다.
"""
from __future__ import annotations

import email.utils
import functools
import json
import mimetypes
import os
import posixpath
import stat
import weakref
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from fastapi.routing import _FrontendStaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import URL
from starlette.exceptions import HTTPException
from starlette.responses import RedirectResponse, Response

from backend.front_door import NO_FRAMES
# 조건부 요청의 판정은 압축 층과 같은 규칙이다(RFC 9110 §13.1.2 · §13.1.3 · §15.4.5)
from backend.gzip_middleware import _extract_conditional_headers, _filter_304_headers, _is_not_modified

DIST_ENV = "NABLA_UI_DIST"

# Windows 는 레지스트리의 확장자 표로 mimetypes 를 채우는데, `.js` 를 `text/plain` 으로 주는 기계가 있다 — 그러면 브라우저가
# 모듈 스크립트를 거절해 화면이 빈다. 화면이 쓰는 형식은 코드로 고정하고 이 표를 먼저 본다(`_media_type`) - 표에 있는 확장자는
# `mimetypes` 를 부르지 않으므로 그 첫 호출의 레지스트리 훑기(`mimetypes.init`)도 첫 요청이 기다리지 않는다.
_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".html": "text/html",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".map": "application/json",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".wasm": "application/wasm",
    ".otf": "font/otf",
    ".ttf": "font/ttf",
    ".png": "image/png",
    ".ico": "image/vnd.microsoft.icon",
    ".webp": "image/webp",
    ".txt": "text/plain",
}
# vite 가 내용 해시를 이름에 붙이는 묶음은 영구 캐시, 그 밖(index.html 등)은 매번 다시 묻는다 — 업데이트 뒤 옛 화면이
# 캐시에서 뜨지 않게.
ASSETS_CACHE = "public, max-age=31536000, immutable"
PAGE_CACHE = "no-cache"
PRECOMPRESSED_SUFFIX = ".br"
#: 미리 압축이 묶음 뿌리에 쓰는 크기 표 - `{"schema": 1, "files": {"<원래 경로>": [<.br 바이트>, <푼 바이트>]}}`. `lib.mjs` 의 같은 이름과 맞다
PRECOMPRESS_META = ".nabla-br-meta.json"
_CHUNK = 128 * 1024

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
_FileId = tuple[int, int]


def _media_type(path: str) -> str:
    """파일 이름의 형식 - 화면의 형식 표(`_TYPES`)가 먼저이고, 표에 없는 확장자만 `mimetypes` 에 묻는다."""
    ext = posixpath.splitext(path)[1].lower()
    return _TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


def _is_api(path: str) -> bool:
    return path == "/health" or path == "/api" or path.startswith("/api/")


def _cache_control(path: str) -> bytes:
    return (ASSETS_CACHE if path.startswith("/assets/") else PAGE_CACHE).encode("ascii")


def accepts_brotli(headers: Any) -> bool:
    """`Accept-Encoding` 이 `br` 을(이름으로든 `*` 로든) 양의 q 값으로 받는가 — 엔진 서버 · nablad 의 `accepts_brotli` 와 같은 규칙."""
    wildcard = False
    for name, value in headers or ():
        if name.lower() != b"accept-encoding":
            continue
        for item in value.decode("latin-1").split(","):
            parts = [part.strip().lower() for part in item.split(";")]
            coding, params = parts[0], parts[1:]
            q = next((param[2:] for param in params if param.startswith("q=")), None)
            try:
                accepted = q is None or float(q) > 0
            except ValueError:
                accepted = False
            if coding == "br":
                return accepted
            if coding == "*":
                wildcard = accepted
    return wildcard


class _Damaged(Exception):
    """풀리지 않는 `.br` - 바이트를 그대로 내면 클라이언트가 조용히 깨진다."""


def _decompressor() -> Any:
    import brotli  # 설치본만 쓰는 길 - 의존성을 새로 받기 전의 개발 venv 도 화면 없이 뜬다

    decoder = brotli.Decompressor()
    if not hasattr(decoder, "can_accept_more_data"):  # 1.2 전에는 출력 한도가 없어 큰 WASM 을 한 덩어리로 푼다
        raise RuntimeError(f"brotli {getattr(brotli, '__version__', '?')} cannot bound its output; serving .br needs brotli 1.2 or newer")
    return decoder


class _Decoder:
    """열린 `.br` 을 조각으로 푼다 - 읽는 입력도 내는 출력도 한 번에 `_CHUNK` 근처다(큰 WASM 을 한 덩어리로 들지 않는다)."""

    def __init__(self, fd: int):
        self.fd = fd
        self.inner = _decompressor()
        self.eof = False

    def step(self) -> tuple[bytes, bool]:
        """다음 조각과 스트림이 끝났는지. 출력이 한도에 닿았거나 입력이 끝났으면 빈 입력으로 남은 것을 비운다. 풀리지 않거나 잘린 `.br` 은 `_Damaged`."""
        import brotli

        try:
            if not self.eof and self.inner.can_accept_more_data():
                data = os.read(self.fd, _CHUNK)
                self.eof = not data
                out = self.inner.process(data, output_buffer_limit=_CHUNK)
            else:
                out = self.inner.process(b"", output_buffer_limit=_CHUNK)
        except brotli.error as exc:
            raise _Damaged(str(exc)) from exc
        if self.inner.is_finished():
            return out, True
        if self.eof and not out:
            raise _Damaged("the stream ends early")
        return out, False


def _plain(path: str) -> str:
    """Windows 확장 경로 접두사(`\\\\?\\` · `\\\\?\\UNC\\`)를 걷는다 - 핸들이 말하는 경로와 realpath 를 같은 꼴로 맞댄다."""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


@functools.cache
def _kernel32() -> Any:
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetFinalPathNameByHandleW.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    k.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    k.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.CloseHandle.restype = wintypes.BOOL
    return k


def _final_path(handle: int) -> str:
    """열린 핸들의 마지막 경로(링크 · 재해석 지점을 모두 푼 것) - Windows 의 `GetFinalPathNameByHandleW`."""
    import ctypes

    size = 1024
    while True:
        buf = ctypes.create_unicode_buffer(size)
        n = _kernel32().GetFinalPathNameByHandleW(handle, buf, size, 0)
        if n == 0:
            raise ctypes.WinError(ctypes.get_last_error())
        if n < size:
            return _plain(buf.value)
        size = n + 1


# 뿌리 폴더를 쥐는 Windows 핸들 - 읽기 · 쓰기만 함께 쓰게 하고 지우기 공유는 주지 않아, 쥐고 있는 동안 그 폴더를 옮기거나 지울 수 없다
_FILE_LIST_DIRECTORY = 0x0001
_FILE_SHARE_READ_WRITE = 0x0001 | 0x0002
_OPEN_EXISTING = 3
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000


def _pin_folder(path: str) -> int:
    import ctypes

    handle = _kernel32().CreateFileW(path, _FILE_LIST_DIRECTORY, _FILE_SHARE_READ_WRITE, None, _OPEN_EXISTING,
                                     _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if os.path.normcase(_final_path(handle)) != os.path.normcase(path):
            raise OSError(f"{path} is not a plain folder")
    except BaseException:
        _kernel32().CloseHandle(handle)
        raise
    return handle


class _Root:
    """화면 묶음의 뿌리 폴더 - 층이 설 때 한 번 열어 쥐고, 요청은 그 자리에서만 내려간다. 그 뒤 뿌리나 그 위 폴더를 바꿔치기해도 처음의 폴더를 본다.

    POSIX 는 그 폴더의 fd 에서 `dir_fd` · `O_NOFOLLOW` 로 한 조각씩 연다. Windows 는 지우기 공유 없이 연 핸들로 그 폴더를 옮기거나 지우지 못하게
    쥔 채 경로로 열고, 연 핸들의 마지막 경로가 기대한 경로와 같아야 한다(가운데 조각이 링크 · 재해석 지점이면 다르다). 어느 쪽이든 연 파일은 그
    핸들에서만 읽는다 - 경로로 다시 열면 그 사이에 바뀐 파일을 읽을 수 있다."""

    def __init__(self, root: Path):
        self.real = _plain(os.path.realpath(root))
        self._fd: Optional[int] = None
        self._handle: Optional[int] = None
        if os.name == "nt":
            self._handle = _pin_folder(self.real)
        else:
            self._fd = os.open(self.real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            self.sizes, self._size_table_id = self._read_size_table()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        if self._handle is not None:
            _kernel32().CloseHandle(self._handle)
            self._handle = None

    def open(self, parts: list[str]) -> Optional[tuple[int, os.stat_result]]:
        """`<뿌리>/<parts...>` 을 한 번 열어 (fd, 그 stat) - 보통 파일이고 어느 조각도 링크 · 재해석 지점이 아닐 때만."""
        name = parts[-1]
        if self._handle is not None:
            return self._open_by_checked_path(parts[:-1], name)
        if self._fd is None or os.open not in os.supports_dir_fd:
            return None
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
        here = self._fd
        try:
            for part in parts[:-1]:
                below = os.open(part, flags | os.O_DIRECTORY, dir_fd=here)
                if here != self._fd:
                    os.close(here)
                here = below
            fd = os.open(name, flags | os.O_NONBLOCK, dir_fd=here)
        except OSError:
            return None
        finally:
            if here != self._fd:
                os.close(here)
        return _regular(fd)

    def _open_by_checked_path(self, folders: list[str], name: str) -> Optional[tuple[int, os.stat_result]]:
        import msvcrt

        expected = os.path.join(self.real, *folders, name)
        try:
            fd = os.open(expected, os.O_RDONLY | os.O_BINARY)
        except OSError:
            return None
        try:
            if os.path.normcase(_final_path(msvcrt.get_osfhandle(fd))) == os.path.normcase(expected):
                return _regular(fd)
        except OSError:
            pass
        os.close(fd)
        return None

    def _read_size_table(self) -> tuple[dict[str, tuple[int, int]], Optional[_FileId]]:
        opened = self.open([PRECOMPRESS_META])
        if opened is None:
            return {}, None
        fd, info = opened
        with os.fdopen(fd, encoding="utf-8") as file:
            try:
                sizes = _sizes(json.load(file))
            except (OSError, ValueError):
                sizes = {}
        return sizes, _file_id(info)

    def is_size_table(self, info: os.stat_result) -> bool:
        """시작할 때 읽은 크기 표와 지금의 크기 표를 열린 파일 번호로 맞댄다."""
        identity = _file_id(info)
        if identity is None:
            return False
        if identity == self._size_table_id:
            return True
        opened = self.open([PRECOMPRESS_META])
        if opened is None:
            return False
        fd, current = opened
        os.close(fd)
        return identity == _file_id(current)


def _file_id(info: os.stat_result) -> Optional[_FileId]:
    # Windows 의 8.3 짧은 이름과 하드 링크도 같은 볼륨 · 파일 번호를 가진다.
    return (info.st_dev, info.st_ino) if info.st_ino else None


def _regular(fd: int) -> Optional[tuple[int, os.stat_result]]:
    try:
        info = os.fstat(fd)
    except OSError:
        info = None
    if info is not None and stat.S_ISREG(info.st_mode):
        return fd, info
    os.close(fd)
    return None


def _sizes(data: Any) -> dict[str, tuple[int, int]]:
    files = data.get("files") if isinstance(data, dict) and data.get("schema") == 1 else None
    if not isinstance(files, dict):
        return {}
    out: dict[str, tuple[int, int]] = {}
    for rel, pair in files.items():
        if (isinstance(rel, str) and isinstance(pair, list) and len(pair) == 2
                and all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in pair)):
            out[rel] = (pair[0], pair[1])
    return out


def _names_the_size_table(path: str) -> bool:
    """어떤 꼴로 적었든(대소문자 · `..` · 역슬래시 · 끝의 점 · 대체 스트림) 크기 표를 가리키는 경로인가 - 정적 라우트가 같은 파일로 푸는 꼴을 모두 막는다."""
    last = posixpath.normpath("/" + path.replace("\\", "/")).rsplit("/", 1)[-1]
    return last.split(":", 1)[0].rstrip(". ").lower() == PRECOMPRESS_META


def _request_parts(path: str) -> Optional[list[str]]:
    rel = path.lstrip("/")
    parts = rel.split("/")
    if not rel or any(c in rel for c in "\\\x00:") or any(part in ("", ".", "..") for part in parts):
        return None
    return parts


class _Precompressed:
    """원래 이름의 파일 대신 `<파일>.br` 만 있는 화면 파일을 낸다(위 문서). 그 밖의 요청은 그대로 안쪽(압축 층 → `app.frontend()`)으로 간다."""

    def __init__(self, app: Callable[..., Awaitable[None]], *, anchor: _Root):
        self.app = app
        self.anchor = anchor

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path") or "")
        if scope.get("type") != "http" or scope.get("method") not in ("GET", "HEAD") or _is_api(path):
            await self.app(scope, receive, send)
            return
        if _names_the_size_table(path):
            await _text(send, 404, b"Not Found")
            return
        parts = _request_parts(path)
        if parts is None or os.path.lexists(os.path.join(self.anchor.real, *parts)):
            await self.app(scope, receive, send)
            return
        opened = await run_in_threadpool(self.anchor.open, [*parts[:-1], parts[-1] + PRECOMPRESSED_SUFFIX])
        if opened is None:
            await self.app(scope, receive, send)
            return
        fd, info = opened
        try:
            if await run_in_threadpool(self.anchor.is_size_table, info):
                await _text(send, 404, b"Not Found")
                return
            await self._respond(scope, send, fd, info, "/".join(parts), path)
        finally:
            os.close(fd)

    async def _respond(self, scope: Scope, send: Send, fd: int, info: os.stat_result, rel: str, path: str) -> None:
        brotli_client = accepts_brotli(scope.get("headers"))
        media = _media_type(rel)
        if media.startswith("text/"):
            media += "; charset=utf-8"
        tag = f'{info.st_size:x}-{info.st_mtime_ns:x}'
        headers = [
            (b"content-type", media.encode("latin-1")),
            (b"vary", b"Accept-Encoding"),
            (b"accept-ranges", b"none"),
            (b"last-modified", email.utils.formatdate(info.st_mtime, usegmt=True).encode("ascii")),
            (b"cache-control", _cache_control(path)),
            (b"etag", f'W/"{tag}-br"'.encode("ascii") if brotli_client else f'W/"{tag}"'.encode("ascii")),
        ]
        _, if_none_match, if_modified_since = _extract_conditional_headers(list(scope.get("headers") or ()))
        if (if_none_match or if_modified_since) and _is_not_modified(headers, if_none_match, if_modified_since):
            await send({"type": "http.response.start", "status": 304, "headers": _filter_304_headers(headers)})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        if brotli_client:
            length: Optional[int] = info.st_size
            headers.append((b"content-encoding", b"br"))
        else:
            known = self.anchor.sizes.get(rel)
            length = known[1] if known is not None and known[0] == info.st_size else None
        if length is not None:
            headers.append((b"content-length", str(length).encode("ascii")))
        if scope.get("method") == "HEAD":
            await send({"type": "http.response.start", "status": 200, "headers": headers})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        elif brotli_client:
            await _send_file(send, fd, info.st_size, headers)
        else:
            await _send_decoded(send, fd, rel, length, headers)


async def _send_file(send: Send, fd: int, size: int, headers: list[tuple[bytes, bytes]], *, head: bool = False) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": headers})
    if head or size == 0:
        await send({"type": "http.response.body", "body": b"", "more_body": False})
        return
    left = size
    while left > 0:
        chunk = await run_in_threadpool(os.read, fd, min(_CHUNK, left))
        if not chunk:
            raise RuntimeError(f"a static asset shrank while it was sent ({left} bytes short)")
        left -= len(chunk)
        await send({"type": "http.response.body", "body": chunk, "more_body": left > 0})


async def _send_decoded(send: Send, fd: int, rel: str, length: Optional[int], headers: list[tuple[bytes, bytes]]) -> None:
    decoder = _Decoder(fd)
    chunk, done = b"", False
    try:
        # 첫 바이트가 나올 때까지는 아직 머리를 보내지 않았다 - 풀리지 않는 파일은 200 대신 500 이다
        while not chunk and not done:
            chunk, done = await run_in_threadpool(decoder.step)
    except _Damaged:
        await _text(send, 500, b"the precompressed asset is damaged")
        return
    await send({"type": "http.response.start", "status": 200, "headers": headers})
    sent = 0
    while True:
        if chunk:
            sent += len(chunk)
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        if done:
            break
        try:
            chunk, done = await run_in_threadpool(decoder.step)
        except _Damaged as exc:
            raise RuntimeError(f"{rel}{PRECOMPRESSED_SUFFIX} stopped decoding after {sent} bytes: {exc}") from exc
    if length is not None and sent != length:
        raise RuntimeError(f"{rel}{PRECOMPRESSED_SUFFIX} decoded to {sent} bytes, not the {length} its size table records")
    await send({"type": "http.response.body", "body": b"", "more_body": False})


async def _text(send: Send, status: int, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode("ascii"))]})
    await send({"type": "http.response.body", "body": body, "more_body": False})


class _CacheHeaders:
    """화면 파일의 200 · 206 · 304 응답에만 `Cache-Control` 을 단다(RFC 9110 §15.3.7 · §15.4.5). API 와 `/health` 는 건드리지 않는다."""

    def __init__(self, app: Callable[..., Awaitable[None]]):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path") or "")
        if scope.get("type") != "http" or scope.get("method") not in ("GET", "HEAD") or _is_api(path):
            await self.app(scope, receive, send)
            return
        value = _cache_control(path)

        async def send_with_cache(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start" and message.get("status") in (200, 206, 304):
                headers = [(k, v) for k, v in message.get("headers") or [] if k.lower() != b"cache-control"]
                headers.append((b"cache-control", value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_cache)


class _OpenedFileResponse(Response):
    """일반 화면 파일을 검사한 fd 에서 읽는다. 상태와 검증자는 몸을 읽기 전에 정한다."""

    def __init__(self, path: str, fd: int, info: os.stat_result):
        media = _media_type(path)
        super().__init__(
            media_type=media,
            headers={
                "accept-ranges": "none",
                "x-content-type-options": "nosniff",
                "content-length": str(info.st_size),
                "last-modified": email.utils.formatdate(info.st_mtime, usegmt=True),
                "etag": f'W/"{info.st_size:x}-{info.st_mtime_ns:x}"',
                **(NO_FRAMES if media == "text/html" else {}),
            },
        )
        self._fd = fd
        self._size = info.st_size

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            _, if_none_match, if_modified_since = _extract_conditional_headers(list(scope.get("headers") or ()))
            if _is_not_modified(self.raw_headers, if_none_match, if_modified_since):
                await send({"type": "http.response.start", "status": 304, "headers": _filter_304_headers(self.raw_headers)})
                await send({"type": "http.response.body", "body": b"", "more_body": False})
            else:
                await _send_file(send, self._fd, self._size, self.raw_headers, head=scope["method"] == "HEAD")
        finally:
            os.close(self._fd)
        if self.background is not None:
            await self.background()


class _CheckedFrontend(_FrontendStaticFiles):
    """FastAPI 의 낮은 우선순위 화면 라우트에서 보통 파일도 연 핸들로 검사하고 내준다."""

    def __init__(self, anchor: _Root):
        super().__init__(directory=anchor.real, fallback=None, check_dir=True)
        self.anchor = anchor

    def _open_public(self, path: str) -> Optional[tuple[int, os.stat_result]]:
        try:
            parts = Path(path).relative_to(self.anchor.real).parts
        except ValueError:
            return None
        if not parts or _names_the_size_table(parts[-1]):
            return None
        opened = self.anchor.open(list(parts))
        if opened is None:
            return None
        fd, info = opened
        try:
            if not self.anchor.is_size_table(info):
                return opened
        except BaseException:
            os.close(fd)
            raise
        os.close(fd)
        return None

    async def get_response(self, path: str, scope: Scope) -> Response:
        if scope["method"] not in ("GET", "HEAD"):
            return await super().get_response(path, scope)
        resource = await self._lookup_static_resource(path)
        if resource is None:
            raise HTTPException(status_code=404)
        full_path, _, directory_index = resource
        opened = await run_in_threadpool(self._open_public, full_path)
        if opened is None:
            raise HTTPException(status_code=404)
        fd, info = opened
        response = None
        try:
            if directory_index and not scope["path"].endswith("/"):
                url = URL(scope=scope)
                return RedirectResponse(url=url.replace(path=url.path + "/"))
            response = _OpenedFileResponse(full_path, fd, info)
            return response
        finally:
            if response is None:
                os.close(fd)


def _built(dist: str | Path) -> Path:
    root = Path(dist)
    if not (root / "index.html").is_file():
        raise RuntimeError(f"{DIST_ENV} does not hold a built frontend (no index.html): {root}")
    return root


def attach(app: Any, dist: str | Path) -> _Root:
    """`dist` 를 `/` 에 낮은 우선순위로 붙이고 캐시 머리 층을 더한다. `index.html` 이 없으면 기동을 멈춘다(빈 화면보다 낫다).
    압축 미들웨어보다 먼저 부른다(캐시 머리 층이 그 안쪽에 선다). 미리 압축한 파일은 `attach_precompressed` 가 맡는다."""
    anchor = _Root(_built(dist))
    weakref.finalize(app, anchor.close)
    app.frontend("/", directory=anchor.real, fallback=None, check_dir=True)
    # FastAPI 의 frontend() 는 StaticFiles 를 주입하는 인자를 두지 않는다. 등록한 라우트의 우선순위와 경로 처리는 그대로 쓴다.
    app.router._frontend_routes.routes[-1].app = _CheckedFrontend(anchor)
    app.add_middleware(_CacheHeaders)
    return anchor


def attach_precompressed(app: Any, anchor: _Root) -> None:
    """`<파일>.br` 만 있는 화면 파일의 층을 더한다 - 압축 미들웨어 다음, CORS · 인증 · BrowserGuard 보다 먼저 부른다(그 사이에 선다)."""
    app.add_middleware(_Precompressed, anchor=anchor)

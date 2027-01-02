"""거버넌스 · 규칙 시험이 함께 쓰는 읽기 전용 저장소 캐시와 바이트 정규식 변환 도우미."""
from __future__ import annotations

import functools
import os
import re
import subprocess
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import MappingProxyType
from typing import Callable, TypeVar

from _paths import REPO_ROOT

try:
    import re._parser as _re_parser
except ImportError:  # pragma: no cover
    _re_parser = None

T = TypeVar("T")
_IO_WORKERS = min(8, max(4, (os.cpu_count() or 4)))
# Python `re.IGNORECASE`(비-ASCII)에서 ASCII 글자와 접히는 비-ASCII 코드포인트 전부(0x80..0x10FFFF).
_ICASE_UTF8 = MappingProxyType({
    ord("i"): rb"(?:i|\xc4[\xb0\xb1])", ord("I"): rb"(?:i|\xc4[\xb0\xb1])",
    ord("s"): rb"(?:s|\xc5\xbf)", ord("S"): rb"(?:s|\xc5\xbf)",
    ord("k"): rb"(?:k|\xe2\x84\xaa)", ord("K"): rb"(?:k|\xe2\x84\xaa)",
})
_TEXT_CACHE: dict[str, str] = {}


def nfkc(text: str) -> str:
    return text if text.isascii() else unicodedata.normalize("NFKC", text)


def _git_ls_files(root: Path) -> tuple[str, ...]:
    done = subprocess.run(["git", "-c", "safe.directory=*", "ls-files", "-z"], cwd=root, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-500:]
    return tuple(sorted(p for p in done.stdout.decode("utf-8").split("\0") if p))


@functools.lru_cache(maxsize=1)
def _repo_tracked() -> tuple[str, ...]:
    return _git_ls_files(REPO_ROOT)


def tracked_files(root: Path = REPO_ROOT) -> tuple[str, ...]:
    return _repo_tracked() if root == REPO_ROOT else _git_ls_files(root)


@functools.lru_cache(maxsize=16)
def tracked_py_files(prefix: str = "") -> tuple[str, ...]:
    return tuple(p for p in _repo_tracked() if p.endswith(".py") and p.startswith(prefix))


def read_text(rel: str) -> str:
    hit = _TEXT_CACHE.get(rel)
    if hit is None:
        hit = (REPO_ROOT / rel).read_text(encoding="utf-8")
        _TEXT_CACHE[rel] = hit
    return hit


def read_texts_map(rels: tuple[str, ...]) -> MappingProxyType[str, str]:
    missing = [rel for rel in rels if rel not in _TEXT_CACHE]
    if len(missing) >= 32:
        with ThreadPoolExecutor(max_workers=_IO_WORKERS) as pool:
            _TEXT_CACHE.update(pool.map(lambda rel: (rel, (REPO_ROOT / rel).read_text(encoding="utf-8")), missing))
    return MappingProxyType({rel: read_text(rel) for rel in rels})


def scan_files_bytes(rels: tuple[str, ...], root: Path, visitor: Callable[[str, bytes], T | None]) -> tuple[T, ...]:
    root_str = os.fspath(root)

    def _one(rel: str) -> T | None:
        full = os.path.join(root_str, rel)
        try:
            with open(full, "rb") as f:
                raw = f.read()
        except OSError:
            if not os.path.isfile(full):
                return None
            raise
        return visitor(rel, raw)

    if len(rels) < 64:
        return tuple(x for rel in rels if (x := _one(rel)) is not None)
    with ThreadPoolExecutor(max_workers=_IO_WORKERS) as pool:
        return tuple(x for x in pool.map(_one, rels, chunksize=32) if x is not None)


def ascii_regex_to_bytes(pattern: re.Pattern[str] | None) -> re.Pattern[bytes] | None:
    """순수 리터럴 · 분기 ASCII 정규식을 유니코드 대소문자 접기까지 동등한 `bytes` 정규식으로 바꾼다."""
    if pattern is None or _re_parser is None or not pattern.pattern.isascii() or (pattern.flags & re.LOCALE):
        return None
    try:
        parsed = _re_parser.parse(pattern.pattern, pattern.flags)
    except Exception:
        return None
    flags = parsed.state.flags
    if (flags & re.LOCALE) or ((flags & re.ASCII) and (flags & re.UNICODE)):
        return None
    icase_u = bool(flags & re.IGNORECASE) and not bool(flags & re.ASCII)

    def _emit(nodes) -> bytes | None:
        parts: list[bytes] = []
        for op, av in nodes:
            if op is _re_parser.LITERAL and av < 128:
                parts.append(_ICASE_UTF8[av] if icase_u and av in _ICASE_UTF8 else re.escape(bytes((av,))))
            elif op is _re_parser.BRANCH:
                bs = [_emit(b) for b in av[1]]
                if any(b is None for b in bs):
                    return None
                parts.append(b"(?:" + b"|".join(bs) + b")")
            elif op is _re_parser.SUBPATTERN and not av[1] and not av[2] and (inner := _emit(av[3])) is not None:
                parts.append(b"(?:" + inner + b")")
            else:
                return None
        return b"".join(parts)

    raw_expr = _emit(parsed)
    return re.compile(raw_expr, re.IGNORECASE if (flags & re.IGNORECASE) else 0) if raw_expr is not None else None

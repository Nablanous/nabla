"""Task 문서(`inbox/tasks/task_*.json`)를 한꺼번에 읽는 자리(D784).

Inbox · Task 보드 · 기억의 권한 판정은 부를 때마다 폴더 전체를 본다. 그 비용의 거의 전부는 파일을 여는 일이다(Windows 에서 1,000 개에 0.25초 - 에이전트의 기억 검색
한 번이 5ms 에서 280ms 가 됐다). 여기서는 지난번에 읽은 바로 그 파일이면 그때 읽은 글을 쓴다.

- **지금의 파일인지는 부를 때마다 파일마다 잰다**(`_stamp`). 다른 프로세스나 사람이 고친 Task 도 다음 읽기에 보이고, 권한을 거둔 것도 바로 듣는다. 시간으로 기억하지 않는다.
- Task 는 새 파일을 써서 바꿔 넣는다(`atomic_io.write_json`) - 크기와 시각이 같아도 파일 번호가 다르다. 제자리에서 고친 파일은 시각으로 알아본다. 파일 시각의 눈금보다 짧은 사이에
  두 번 고치면 시각이 같을 수 있으므로, 막 고친 파일(`SETTLED_NS`)은 기억하지 않고 다시 읽는다.
- 읽지 못한 파일은 기억하지 않는다.

받은 보고(`inbox/reports/<달>/rpt_*.json`)의 목록도 같은 훑기(`scan`)를 쓴다(D827).
"""
from __future__ import annotations

import codecs
import json
import os
import stat
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional, TypeVar

T = TypeVar("T")

PREFIX, SUFFIX = "task_", ".json"
SETTLED_NS = 3_000_000_000
#: 기억하는 글의 상한(바이트). 넘친 파일은 예전처럼 부를 때마다 읽는다 - 목록은 늘 폴더 전체를 훑으므로 오래된 것을 밀어내면 매번 모두 다시 읽게 된다
KEPT_MAX = 16 * 1024 * 1024


_UNMADE: Any = object()


class _File:
    """읽은 파일 하나. `doc` 은 여러 판정이 함께 쓰는 문서라 처음 물을 때 한 번만 푼다."""

    __slots__ = ("stamp", "raw", "_doc", "_made")

    def __init__(self, stamp: tuple[int, ...], raw: bytes):
        self.stamp, self.raw = stamp, raw
        self._doc: Any = None
        self._made: Any = _UNMADE

    def doc(self) -> Any:
        if self._doc is None:
            self._doc = json.loads(self.raw.decode("utf-8-sig"))       # BOM 을 받는다 - PowerShell 5.1 의 UTF-8 쓰기가 붙인다
        return self._doc

    def made(self, make: Callable[[str, dict[str, Any]], Optional[T]], stem: str) -> Optional[T]:
        """목록이 함께 쓰는 줄 `make(줄기, 문서)` - 파일이 그대로인 동안 한 번만 짓는다. 목록에 서지 않는 파일(깨진 것 · BOM 이 붙은 것, `_plain`)은 None."""
        if self._made is _UNMADE:
            doc = None if self.raw.startswith(codecs.BOM_UTF8) else self._readable()
            self._made = make(stem, doc) if isinstance(doc, dict) else None
        return self._made

    def _readable(self) -> Any:
        try:
            return self.doc()
        except ValueError:
            return None


_kept: tuple[str, dict[str, _File]] = ("", {})
_measured = float("-inf")                                               # 그 파일들을 하나씩 잰 마지막 때(`time.monotonic`)
MEASURE_SECONDS = 30.0


def _stamp(st: os.stat_result) -> tuple[int, ...]:
    return (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino, st.st_dev)


def _read(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def _scan(folder: Path, *, shown: bool = False) -> tuple[dict[str, _File], set[str]]:
    """(파일 이름의 줄기 → 읽은 파일, 읽지 못한 것의 줄기). 폴더가 아직 없으면 비어 있고, 열거하지 못하면 `OSError` 다."""
    global _kept, _measured
    where, clock = str(folder), time.monotonic()
    known = _kept[1] if _kept[0] == where else {}
    listed = shown and clock - _measured < MEASURE_SECONDS
    found, unreadable, keep = scan(folder, PREFIX, known, KEPT_MAX, listed=listed)
    _kept = (where, keep)
    if not listed:
        _measured = clock
    return found, unreadable


def scan(folder: Path, prefix: str, known: dict[str, _File], room: int, *, listed: bool = False) -> tuple[dict[str, _File], set[str], dict[str, _File]]:
    """`<prefix>*.json` 을 훑는다 - (줄기 → 파일, 읽지 못한 것의 줄기, 다음 훑기의 `known` 으로 넘길 것). `known` 의 파일이 그대로면 다시 열지 않고, 넘길 것은 글로 `room` 바이트까지다.
    `listed` 면 그대로인지를 폴더 목록이 말하는 시각과 크기로 본다(`_as_listed`)."""
    where, now = str(folder), time.time_ns()
    try:
        # `Path.glob` 은 폴더 열거의 권한 오류를 빈 결과로 숨긴다 - scandir 로 열거해 그 오류를 올린다
        with os.scandir(where) as listing:
            entries = [entry for entry in listing if entry.name.startswith(prefix) and entry.name.endswith(SUFFIX)]
    except FileNotFoundError:
        return {}, set(), {}
    found: dict[str, _File] = {}
    unreadable: set[str] = set()
    keep: dict[str, _File] = {}
    for entry in entries:
        name = entry.name
        stem, path = name[:-len(SUFFIX)], os.path.join(where, name)
        if listed and stem in known and _as_listed(entry, known[stem]):
            file = found[stem] = known[stem]
            if len(file.raw) <= room:
                keep[stem] = file
                room -= len(file.raw)
            continue
        try:
            # 읽기 전에 잰다 - 그사이 바뀌면 새 글이 옛 표와 짝지어지고, 다음 읽기의 표가 달라 다시 읽는다
            now_there = os.stat(path)
            stamp, file = _stamp(now_there), known.get(stem)
            if file is None or file.stamp != stamp:
                if not stat.S_ISREG(now_there.st_mode):
                    raise OSError("not a file")
                file = _File(stamp, _read(path))
        except OSError:
            unreadable.add(stem)
            continue
        found[stem] = file
        if max(stamp[0], stamp[1]) < now - SETTLED_NS and len(file.raw) <= room:
            keep[stem] = file
            room -= len(file.raw)
    return found, unreadable, keep


def _as_listed(entry: os.DirEntry[str], file: _File) -> bool:
    """폴더 목록의 시각 · 크기가 기억한 파일과 같은가. Windows 는 목록을 뜰 때 둘을 함께 주어 파일마다 묻지 않아도 된다 - Task 1,000개에 7ms 가 3ms 가 된다. 다른 곳은 어차피
    파일마다 물어야 하므로 쓰지 않는다. 목록이 파일 번호까지 주지는 않아 화면에 보일 것에만 쓰고, 그때도 30초마다 하나씩 잰다."""
    if os.name != "nt":
        return False
    try:
        st = entry.stat()
    except OSError:
        return False
    return (st.st_mtime_ns, st.st_size) == (file.stamp[0], file.stamp[2])


def shared(folder: Path) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """(줄기 → 문서, 읽지 못했거나 깨진 것의 줄기) - `id` 가 파일 이름과 다른 문서는 어느 쪽에도 없다. **문서는 여러 호출이 함께 쓴다 - 고치지 않는다.**"""
    found, unreadable = _scan(folder)
    docs: dict[str, dict[str, Any]] = {}
    for stem, file in found.items():
        try:
            doc = file.doc()
        except ValueError:
            unreadable.add(stem)
            continue
        if isinstance(doc, dict) and doc.get("id") == stem:
            docs[stem] = doc
    return docs, unreadable


def fresh(folder: Path) -> list[tuple[Path, dict[str, Any]]]:
    """(파일, 문서) 목록 - 문서는 부를 때마다 새로 푼 것이라 부른 쪽이 고쳐도 된다. 읽지 못했거나 깨진 것은 빠지고, 폴더를 열거하지 못하면 비어 있다."""
    try:
        found, _unreadable = _scan(folder)
    except OSError:
        return []
    out: list[tuple[Path, dict[str, Any]]] = []
    for stem, file in found.items():
        doc = _plain(file.raw)
        if doc is not None:
            out.append((Path(folder) / f"{stem}{SUFFIX}", doc))
    return out


def standing(folder: Path, make: Callable[[str, dict[str, Any]], Optional[T]]) -> list[T]:
    """파일마다 `make(줄기, 문서)` 로 지은 줄의 목록(None 은 빠진다) - 화면이 몇 초마다 되풀이하는 읽기가 쓴다(D827). 바뀌지 않은 파일의 줄은 지난번에 지은 그것이라 **받은 쪽도
    `make` 도 고치지 않는다.** `make` 는 늘 같은 함수다. 어느 파일이 서는지는 `fresh` 와 같다."""
    try:
        found, _unreadable = _scan(folder, shown=True)
    except OSError:
        return []
    rows = (file.made(make, stem) for stem, file in found.items())
    return [row for row in rows if row is not None]


def _plain(raw: bytes) -> Optional[dict[str, Any]]:
    """`tasks._read_obj` 와 같은 풀이 - BOM 이 붙은 파일은 그 읽기로도 열리지 않으므로 목록에도 없다."""
    try:
        doc = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None

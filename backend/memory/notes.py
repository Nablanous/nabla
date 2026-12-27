"""노트 폴더(D773) — 사람이 고른 폴더의 글을, 그 사람이 직접 쓰는 대화의 에이전트가 찾아서 연다.

Nabla 의 기억은 사실 한 건씩이고, 사람이 이미 써 둔 노트(Obsidian 볼트 같은 글 폴더)는 거기에 없다. 사람이 Settings › Memory 에서 폴더 하나를 고르면 Chat 의 `nabla_memory_search` 가
맞는 노트의 제목을 기억 뒤에 잇고(`find`), 에이전트는 그 가운데 필요한 것을 `nabla_memory_read` 로 연다(`read`).

- **읽기만 한다.** 노트를 만들거나 고치거나 옮기지 않고 프롬프트에 저절로 싣지 않는다. 모델을 부르지 않는다.
- **어디서 여는가(`open_in`).** 주인이 Nabla 에서 쓴 말만 든 대화다. 연결한 앱이나 다른 에이전트가 말을 보낸 대화, 맡긴 Task 와 하위 에이전트의 스레드, 회사 프로젝트의 대화는 아니다.
  모르면 열지 않는다.
- **Nabla 가 옮기지 않는다(`opened`).** 노트를 연 대화는 기억에 자동 저장하지 않는다(D717). 색인(SQLite FTS5)은 이 프로세스의 메모리에만 있다. 에이전트가 읽은 글은 다른 파일을
  읽었을 때처럼 그 대화의 기록에 남는다.
- **무엇을 읽는가(`_walk`).** `SUFFIXES` 뿐이다. 숨긴 폴더(`.obsidian` · `.git` · `.trash`), 링크, 큰 파일, 이름이 깨진 파일, 이 PC 에 내려받지 않은 클라우드 파일은 건너뛴다.
- **비밀은 가린다.** 나가는 글 · 제목 · 경로에서 열쇠 · 비밀번호 꼴을 `<redacted:…>` 로 바꾼다(`dlp.hide_secrets`). 메일 · 전화는 그대로다 — 주인이 자기 노트에서 찾는 것이다.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
import stat
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from backend.memory import dlp
from backend.memory import settings as memory_settings
from backend.memory.models import MemoryDenied, MemoryNotFound, MemoryUnavailable

_log = logging.getLogger("nabla.memory")

SUFFIXES = (".md", ".markdown", ".txt")
MAX_FILE_BYTES = 512 * 1024
#: 색인하는 글의 상한 — 넘으면 최근에 고친 노트부터 담는다
MAX_NOTES = 10_000
MAX_TOTAL_BYTES = 48 * 1024 * 1024
#: 훑는 항목의 상한 — 글이 아닌 파일이 수백만인 폴더를 골라도 끝난다
MAX_ENTRIES = 300_000
RESULTS = 5
PASSAGE = 700                       # 대목의 길이 — 이보다 길어지면 다음 빈 줄에서 가른다
PAGE = 12_000                       # 한 번에 여는 글자
RESCAN_S = 15.0
WAIT_S = 4.0
_CANDIDATES = 60
_TERMS = 16

#: 노트를 연 대화의 표시를 두는 폴더(`inbox/` 아래) — 대화마다 파일 하나
OPENED = "notes-opened"
#: 엔진이 말마다 적는 출처(`creationSource`) 가운데 주인의 화면 · Nabla · 하네스 자신의 것. `mcp` 는 다른 에이전트나 연결한 앱의 말이다
_OWN_SOURCES = frozenset({"web", "mobile", "server", "provider"})
#: 스레드 → 여기까지는 주인의 말뿐이었던 마지막 말(엔진의 자리, 메시지 id). None 은 다른 이의 말이 있는 스레드다
_checked: dict[str, Optional[tuple[int, str]]] = {}
_CHECKED_MAX = 1_000

_ID = re.compile(r"note_[0-9a-f]{32}(?:\.([1-9][0-9]{0,2}))?")
_DATA_URI = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]+")
_SKIP_FOLDERS = frozenset({"node_modules", "__pycache__"})
_BROKEN_NAME = re.compile(r"[\ud800-\udfff]")      # 유니코드로 읽히지 않는 이름(옛 압축을 푼 파일) - 색인에도 답에도 적을 수 없다
_JUNCTION = 0xA000_0003             # Windows 정션의 재분석 꼬리표(`stat.IO_REPARSE_TAG_MOUNT_POINT` 는 Windows 에만 있다)
# 클라우드에만 있는 파일(OneDrive · iCloud) — 읽으면 내려받기가 시작된다
_CLOUD_ONLY = stat.FILE_ATTRIBUTE_OFFLINE | 0x0004_0000 | 0x0040_0000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DRIVE_REMOTE = 4                   # `GetDriveTypeW` 의 답


def is_id(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _on_network(path: Path) -> bool:
    """네트워크 폴더인가 — 글자를 붙인 드라이브(`Z:`)도 해석하면 `\\\\서버\\공유` 이거나 드라이브의 종류가 말한다."""
    if str(path).startswith("\\\\"):
        return True
    if os.name != "nt":
        return False
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == _DRIVE_REMOTE


def check_folder(raw: Any) -> str:
    """사람이 고른 폴더의 절대 경로. 드라이브 전체 · 홈 폴더 · 그 위 · 네트워크 폴더 · Nabla 의 데이터 폴더는 `ValueError` 다."""
    from backend import folders, storage

    if not isinstance(raw, str) or not raw.strip() or len(raw) > 1000 or not Path(raw.strip()).expanduser().is_absolute():
        raise ValueError("notes_folder must be the full path of a folder, or null")
    path = Path(folders.list_dir(raw)["path"])          # `\\\\서버` 로 적은 경로 · 없는 폴더 · 못 여는 폴더는 여기서 거절한다(`FolderError` 는 `ValueError` 다)
    if path == Path(path.anchor) or Path.home().resolve().is_relative_to(path):
        raise ValueError("Choose the folder your notes are in, not your whole home folder or drive")
    if _on_network(path):
        raise ValueError("Choose a folder on this computer, not on the network")
    own = storage.root().resolve()
    if path.is_relative_to(own) or own.is_relative_to(path):
        raise ValueError("Nabla keeps its own files there. Choose another folder")
    return str(path)


# ── 어느 대화에서 여는가 ───────────────────────────────────────────────
def _key(thread: str) -> str:
    return hashlib.sha256(thread.encode("utf-8")).hexdigest()[:32] + ".json"


def _inbox() -> Path:
    from backend import storage

    return storage.root() / "inbox"


def open_in(thread: str) -> bool:
    """이 대화에서 노트를 찾고 열 수 있는가 — 주인이 Nabla 에서 쓴 말만 들었다. 엔진 · 기록 · 등록부를 읽지 못하면 거짓이다."""
    from backend import engine_threads
    from backend.chat_engine import EngineError
    from backend.memory import policy

    # 바깥 MCP 클라이언트이거나, 연결한 비서가 열었거나 말을 보낸 코딩 스레드다. 뒤의 것은 엔진에 주인의 말로 서므로 그 기록 파일이 있는지로 안다
    if thread.startswith("client:") or (_inbox() / "assistant-threads" / _key(thread)).exists():
        return False
    found, record = engine_threads.admission_record(thread)
    if found == "broken" or (record is not None and record["caller"]["kind"] != "tui") or engine_threads.read_lineage(thread)[0] != "absent":
        return False                                    # 맡긴 Task 와 그 하위 에이전트, 사람 없이 도는 Routine
    try:
        folder = _own_words(thread)
        return folder is not None and policy.org_workspace_for_path(folder) is None
    except (EngineError, MemoryUnavailable, OSError):
        return False


def _own_words(thread: str) -> Optional[str]:
    """그 대화의 폴더 — 다른 에이전트나 앱이 보낸 말이 하나라도 있으면 None 이다. 앞에 본 데까지는 그 마지막 말이 제자리에 있는지만 다시 본다(되돌린 대화는 처음부터 읽는다)."""
    from backend import engine_threads

    if len(_checked) > _CHECKED_MAX:
        _checked.clear()
    seen = _checked.get(thread, (-1, ""))
    if seen is None:
        return None
    after = seen[0] - 1 if seen[1] else -1
    while True:
        page = engine_threads.messages_page(thread, after=after)
        said = [item for item in page["items"] if isinstance(item, dict)]
        if seen[1]:
            same = bool(said) and (said[0].get("position"), said[0].get("messageId")) == seen
            seen = (-1, "")
            if not same:
                after = -1
                continue
        if len(said) != len(page["items"]) or any(item.get("type") == "user_message" and item.get("creationSource") not in _OWN_SOURCES for item in said):
            _checked[thread] = None
            return None
        last = said[-1] if said else {}
        if isinstance(last.get("position"), int) and isinstance(last.get("messageId"), str) and last["position"] > after:
            after = last["position"]
            _checked[thread] = (after, last["messageId"])
            if page.get("hasMore") is True:
                continue
        elif page.get("hasMore") is True:
            return None                                 # 나아가지 못하는 답 — 다 보지 못했다
        head = page.get("thread")
        folder = head.get("workspacePath") if isinstance(head, dict) else None
        return folder if isinstance(folder, str) else None


def opened(thread: str) -> bool:
    """노트를 연 적이 있는 대화인가 — `chat_engine.memory_capture` 는 이런 대화를 기억에 자동 저장하지 않는다."""
    return (_inbox() / OPENED / _key(thread)).exists()


def _mark(thread: str) -> None:
    from backend import atomic_io

    path = _inbox() / OPENED / _key(thread)
    if path.exists():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_io.write_json(path, {"schema": 1, "thread_id": thread})
    except OSError:
        raise MemoryUnavailable("Nabla could not write its own record. Try again") from None


# ── 폴더 읽기 ─────────────────────────────────────────────────────────
@dataclass(frozen=True)
class _File:
    path: str                       # 폴더에서 본 경로, `/` 로 잇는다
    mtime: int
    size: int

    @property
    def id(self) -> str:
        return "note_" + hashlib.sha256(self.path.encode("utf-8")).hexdigest()[:32]


def _walk(root: Path) -> list[_File]:
    """색인할 글 — 최근에 고친 것부터, 상한까지."""
    found: list[_File] = []
    stack = [(str(root), "")]
    left = MAX_ENTRIES
    while stack and left > 0:
        folder, prefix = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        left -= len(entries)
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            attrs = getattr(info, "st_file_attributes", 0)
            if (entry.name.startswith(".") or attrs & stat.FILE_ATTRIBUTE_HIDDEN or entry.is_symlink()
                    or getattr(info, "st_reparse_tag", 0) == _JUNCTION or _BROKEN_NAME.search(entry.name)):
                continue
            if stat.S_ISDIR(info.st_mode):
                if entry.name.lower() not in _SKIP_FOLDERS:
                    stack.append((entry.path, f"{prefix}{entry.name}/"))
            elif (stat.S_ISREG(info.st_mode) and entry.name.lower().endswith(SUFFIXES) and info.st_size <= MAX_FILE_BYTES
                    and not attrs & _CLOUD_ONLY):
                found.append(_File(prefix + entry.name, info.st_mtime_ns, info.st_size))
    found.sort(key=lambda f: (-f.mtime, f.path))
    out: list[_File] = []
    total = 0
    for file in found[:MAX_NOTES]:
        total += file.size
        if total > MAX_TOTAL_BYTES:
            break
        out.append(file)
    return out


def _read_text(path: Path) -> Optional[str]:
    """노트 한 편 — 끼워 넣은 그림(data URI)을 뺀 글. 비밀은 나갈 때 가린다. 못 읽으면 None."""
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES:
        return None
    encodings = ("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp949")      # 옛 한국어 메모장의 글은 cp949 다
    for encoding in encodings:
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    return _DATA_URI.sub("", text.replace("\r\n", "\n").replace("\x00", ""))


def _title(path: str, text: str) -> str:
    for line in text.splitlines()[:40]:
        if line.startswith("# ") and line[2:].strip():
            return line[2:].strip()[:200]
    return path.rsplit("/", 1)[-1].rsplit(".", 1)[0]


def _heading(line: str) -> Optional[str]:
    """제목 줄(`## 일정 ##`)의 글, 아니면 None."""
    level = len(line) - len(line.lstrip("#"))
    if not 1 <= level <= 6 or not line[level:level + 1].isspace():
        return None
    text = line[level:].strip()
    open_end = text.rstrip("#")
    return (open_end.rstrip() if not open_end or open_end[-1].isspace() else text)[:200] or None


def _passages(text: str) -> Iterator[tuple[int, str, str]]:
    """(시작 자리, 소제목, 글) — 제목 줄에서 가르고, 길어지면 빈 줄에서 다시 가른다. 코드 울타리 안의 `#` 는 제목이 아니다. 글이 없는 대목은 내지 않는다."""
    return (passage for passage in _split(text) if passage[2])


def _split(text: str) -> Iterator[tuple[int, str, str]]:
    heading, kept, size, fenced, start, at = "", [], 0, False, 0, 0
    for raw in text.splitlines(keepends=True):
        line, begin = raw.rstrip("\r\n"), at
        at += len(raw)
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        title = None if fenced else _heading(line)
        if kept and (title or (size >= PASSAGE and not line.strip())):
            yield start, heading, "\n".join(kept).strip()
            kept, size = [], 0
        if title:
            heading = title
            continue
        for cut in range(0, len(line) or 1, PASSAGE):       # 줄바꿈 없는 긴 글도 가른다
            part = line[cut:cut + PASSAGE]
            if size + len(part) > PASSAGE * 2:
                yield start, heading, "\n".join(kept).strip()
                kept, size = [], 0
            if not kept:
                start = begin + cut
            kept.append(part)
            size += len(part) + 1
    if kept:
        yield start, heading, "\n".join(kept).strip()


def _terms(query: str) -> list[str]:
    """찾을 낱말마다의 FTS5 식. 한글은 조사를 떼고 앞부분으로 찾는다(`회의록` 이 `회의록을` · `회의록정리` 를 찾는다). 영어 낱말도 앞부분으로 찾아 조사가 붙은 `Nabla의` 를 찾는다."""
    from backend.memory import korean
    from backend.memory.store import _words

    out: dict[str, None] = {}
    for word in _words(query):
        word = korean.latin(word) or korean.stem(word)
        starts = not word.isdigit() and len(word) >= (2 if korean.is_word(word) else 3)
        out[f'"{word}"' + (" *" if starts else "")] = None
    return list(out)[:_TERMS]


# ── 색인 ──────────────────────────────────────────────────────────────
class Index:
    """폴더 하나의 색인. 찾을 때 `RESCAN_S` 보다 낡았으면 뒤의 스레드가 바뀐 파일만 다시 읽는다."""

    def __init__(self, root: Path):
        self.root = root
        self.missing = False
        self._lock = threading.Lock()
        self._files: dict[str, _File] = {}
        self._rows: dict[str, tuple[int, int]] = {}         # 경로 → 그 노트의 대목이 든 줄(이어진 rowid 의 처음과 끝)
        self._titles: dict[str, str] = {}
        self._paths: dict[str, str] = {}                    # id → 경로
        self._next = 1
        self._scan: Optional[threading.Thread] = None
        self._scanned_at: Optional[float] = None
        self._db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self._db.execute("CREATE VIRTUAL TABLE passages USING fts5(title, heading, body, note UNINDEXED, page UNINDEXED, tokenize='porter unicode61')")

    @property
    def complete(self) -> bool:
        """폴더를 한 번이라도 끝까지 훑었는가."""
        return self._scanned_at is not None

    def __len__(self) -> int:
        return len(self._files)

    def settle(self, wait: float = WAIT_S) -> bool:
        """낡았으면 다시 훑고 `wait` 초까지 기다린다. 처음 훑기가 끝나지 않았으면 거짓이다."""
        with self._lock:
            if self._scanned_at is not None and time.monotonic() - self._scanned_at < RESCAN_S:
                return True
            if self._scan is None or not self._scan.is_alive():
                self._scan = threading.Thread(target=self._run, name="nabla-notes", daemon=True)
                self._scan.start()
            scan = self._scan
        scan.join(wait)
        return self.complete

    def _run(self) -> None:
        try:
            self.refresh()
        except Exception as exc:  # noqa: BLE001 — 색인의 실패가 기억 검색을 막지 않는다. 다음 찾기가 다시 훑는다
            _log.warning("notes: the folder could not be indexed (%s)", type(exc).__name__)

    def refresh(self) -> None:
        try:
            here = self.root.is_dir() and self.root.resolve() == self.root      # 고른 뒤에 다른 곳을 가리키는 링크로 바뀐 폴더는 그 폴더가 아니다
        except OSError:
            here = False
        self.missing = not here
        now = {f.path: f for f in _walk(self.root)} if here else {}
        with self._lock:
            known = dict(self._files)
            for path in known.keys() - now.keys():
                self._drop(path)
        for path, file in now.items():
            if known.get(path) == file:
                continue
            try:
                text = _read_text(self.root / path)
                with self._lock:
                    self._drop(path)
                    if text is not None:
                        self._put(file, text)
            except Exception as exc:  # noqa: BLE001 — 한 편이 이상해도 나머지는 찾는다. 다음 훑기가 다시 읽는다
                _log.warning("notes: one note could not be indexed (%s)", type(exc).__name__)
        self._scanned_at = time.monotonic()

    def _drop(self, path: str) -> None:
        rows = self._rows.pop(path, None)
        if rows is not None:
            self._db.execute("DELETE FROM passages WHERE rowid BETWEEN ? AND ?", rows)
        file = self._files.pop(path, None)
        if file is not None:
            self._paths.pop(file.id, None)
        self._titles.pop(path, None)

    def _put(self, file: _File, text: str) -> None:
        title = _title(file.path, text)
        passages = list(_passages(text)) or [(0, "", "")]   # 제목뿐인 노트도 제목으로 찾는다
        first = self._next
        with self._db:                                      # 넣다 실패하면 되돌린다 - 열린 채 남은 묶음은 뒤의 노트까지 막는다
            self._db.execute("BEGIN")
            self._db.executemany("INSERT INTO passages(rowid, title, heading, body, note, page) VALUES (?, ?, ?, ?, ?, ?)",
                                 ((first + i, title, heading, body, file.path, start // PAGE + 1) for i, (start, heading, body) in enumerate(passages)))
        self._next = first + len(passages)
        self._rows[file.path] = (first, self._next - 1)
        self._files[file.path], self._titles[file.path], self._paths[file.id] = file, title, file.path

    def search(self, query: str, limit: int = RESULTS) -> list[dict[str, Any]]:
        """맞는 노트의 제목과 소제목, 겹친 낱말이 많은 것부터. 글은 싣지 않고 `id` 가 그 대목이 든 쪽을 연다. 낱말이 셋 이상이면 그 가운데 셋에 하나(적어도 둘)는 겹쳐야 하고,
        가장 잘 맞은 대목보다 한참 덜 맞은 것은 내지 않는다 — 기억을 찾을 때마다 상관없는 노트가 따라오지 않게."""
        terms = _terms(query)
        if not terms:
            return []
        with self._lock:
            rows = self._db.execute("SELECT rowid, note, heading, page FROM passages WHERE passages MATCH ? "
                                    "ORDER BY bm25(passages, 4.0, 2.0, 1.0) LIMIT ?", (" OR ".join(terms), _CANDIDATES)).fetchall()
            covered = dict.fromkeys((row[0] for row in rows), 0)
            inside = ",".join(str(rowid) for rowid in covered)
            for term in terms if len(terms) > 1 and rows else ():
                # `+rowid` 는 후보 거르기를 색인 밖에서 한다(기억 검색 `_keyword_recall` 과 같다)
                for (rowid,) in self._db.execute(f"SELECT rowid FROM passages WHERE passages MATCH ? AND +rowid IN ({inside})", (term,)):
                    covered[rowid] += 1
            if len(terms) == 1:
                covered = dict.fromkeys(covered, 1)
            top = max(covered.values(), default=0)
            need = top if len(terms) <= 2 else max(2, -(-len(terms) // 3), top - 1)
            best: dict[str, tuple[str, int]] = {}
            for rowid, path, heading, page in sorted(rows, key=lambda row: -covered[row[0]]):
                if covered[rowid] >= need:
                    best.setdefault(path, (heading, page))
            return [{**self._head(path, page), **({"heading": dlp.hide_secrets(heading)} if heading and heading != self._titles[path] else {})}
                    for path, (heading, page) in list(best.items())[:limit]]

    def _head(self, path: str, page: int = 1) -> dict[str, Any]:
        file = self._files[path]
        try:
            when = _EPOCH + timedelta(microseconds=file.mtime // 1000)
        except OverflowError:                               # 날짜가 망가진 파일
            when = _EPOCH
        return {"id": f"{file.id}.{page}" if page > 1 else file.id, "title": dlp.hide_secrets(self._titles[path]), "path": dlp.hide_secrets(path),
                "updated_at": when.isoformat(timespec="seconds").replace("+00:00", "Z")}

    def read(self, note_id: str) -> dict[str, Any]:
        """노트 한 편 — 길면 `PAGE` 글자씩이고 `next` 가 다음 쪽의 id 다."""
        base, _, page = note_id.partition(".")
        with self._lock:
            path = self._paths.get(base)
            head = self._head(path) if path is not None else None
        text = None
        if path is not None:
            try:
                file = (self.root / path).resolve(strict=True)
                # 색인한 뒤에 링크로 바뀌었을 수 있다 — 읽기 직전에 폴더 안의 파일인지 다시 잰다
                text = _read_text(file) if file.is_relative_to(self.root) and file.is_file() else None
            except OSError:
                pass
        if head is None or text is None:
            raise MemoryNotFound("No note with that id. Search again")
        text = dlp.hide_secrets(text)                       # 쪽으로 자르기 전에 가린다 — 쪽의 끝에서 잘린 열쇠는 열쇠로 보이지 않는다
        last = max(0, len(text) - 1) // PAGE + 1            # 가려서 짧아진 글의 마지막 쪽보다 뒤를 물으면 마지막 쪽이다
        shown = min(int(page or 1), last)
        return {**head, "text": text[(shown - 1) * PAGE:shown * PAGE], **({"next": f"{base}.{shown + 1}"} if shown < last else {})}


_index: Optional[Index] = None
_index_lock = threading.Lock()


def index() -> Optional[Index]:
    """고른 폴더의 색인. 고르지 않았으면 None 이고, 폴더가 바뀌면 옛 색인을 버린다."""
    global _index
    folder = memory_settings.load()[memory_settings.NOTES_FOLDER]
    with _index_lock:
        if folder is None:
            _index = None
        elif _index is None or _index.root != Path(folder):
            _index = Index(Path(folder))
        return _index


def prewarm() -> None:
    """고른 폴더가 있으면 뒤에서 색인을 짓기 시작한다 — 서버가 켜진 뒤 첫 찾기가 기다리지 않게. 기다리지 않고 돌아온다."""
    chosen = index()
    if chosen is not None:
        chosen.settle(0)


def state() -> Optional[dict[str, Any]]:
    """설정 화면의 한 줄 — 폴더 이름과 노트 수. `ready` · `indexing` · `missing`(폴더가 없다)."""
    chosen = index()
    if chosen is None:
        return None
    done = chosen.settle(0.5)
    return {"name": chosen.root.name, "count": len(chosen), "state": "missing" if chosen.missing else "ready" if done else "indexing"}


def find(thread: str, query: str) -> list[dict[str, Any]]:
    """이 대화에서 찾은 노트의 제목들. 폴더가 없거나 노트를 열 수 없는 대화면 빈 목록이다."""
    chosen = index() if query.strip() else None
    if chosen is None:
        return []
    chosen.settle()
    found = chosen.search(query)
    return found if found and open_in(thread) else []


def read(thread: str, note_id: str) -> dict[str, Any]:
    """노트 한 쪽을 이 대화에 연다. 글을 주기 전에 노트를 연 대화라고 적는다."""
    chosen = index()
    if chosen is None:
        raise MemoryNotFound("No note with that id. No notes folder is set")
    if not open_in(thread):
        raise MemoryDenied("Notes open only in a chat where nobody but their owner has written")
    chosen.settle()
    page = chosen.read(note_id)
    _mark(thread)
    return page

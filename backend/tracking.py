"""감사 원장의 파일 모드 조회·투영. 원본 파일은 읽기만 한다.

첫 조회는 보존 창의 최신 행을 역순으로 돌려준다. ``next`` 는 그때 보인 파일들의
완성된 줄 끝을 담은 불투명 커서다. ``after`` 를 주면 이후 덧붙인 행을 파일 날짜·
바이트 위치 순서로 읽는다. 시각이나 UUID 순서를 쓰지 않아 늦게 도착한 행도 빠지지
않는다. 커서는 프로세스에 기대지 않으며 데이터 뿌리 하나에만 적용된다.

메모리에는 줄마다 종류와 위치만 두고, 본문은 물어본 종류의 줄만 편다(D797). 원장은 대부분 화면이 묻지 않는 줄이라, 켜 둔 서버의 조회 비용이 원장의
길이가 아니라 물어본 종류의 줄 수를 따르게 한다.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import heapq
import json
import os
import re
import sys
import threading
import zlib
from array import array
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from backend import audit, tracking_kinds, usage_ledger

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}\.jsonl\Z")
_HEX = re.compile(r"[0-9a-f]{24}\Z")
# 감사가 쓰는 줄의 앞머리(`audit._prepare_record`). 이 꼴이면 줄을 펴지 않고 종류를 안다
_HEAD = re.compile(rb'\{"ts": "[^"\\]{10,40}", "kind": "([^"\\]+)"')
_RETENTION_DAYS = 90
_MAX_FILES = _RETENTION_DAYS + 1
_MAX_LINE = 65_536
_MAX_CURSOR = 32_768
_MAX_CURSOR_JSON = 32_768
_CACHE_ROOTS = 8
_CONTEXT_TEXT = ("event_id", "agent_id", "peer_agent_id", "task_id", "session_id", "run_id", "node",
                 "agent", "ref", "project_key", "source", "confidence")
_lock = threading.RLock()
_caches: OrderedDict[tuple[str, int | None], _Ledger] = OrderedDict()


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _root(data_root) -> Path:
    if data_root is None:
        from backend import api_auth

        data_root = api_auth.root()
    return Path(data_root).resolve()


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()[:24]


def _identity(stat) -> str:
    # Windows의 생성 시각도 쓰되 Unix의 ctime(덧붙이기에도 바뀜)은 쓰지 않는다.
    return _digest(f"{stat.st_dev}:{stat.st_ino}:{getattr(stat, 'st_birthtime_ns', '')}".encode())


def _fingerprint(path: Path, offset: int) -> str:
    with path.open("rb") as stream:
        return _stream_fingerprint(stream, offset)


def _stream_fingerprint(stream, offset: int) -> str:
    stream.seek(0)
    head = stream.read(min(offset, 64))
    stream.seek(max(0, offset - 128))
    tail = stream.read(min(offset, 128))
    return _digest(head + b"\0" + tail)


def _time(value, *, upper=False) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Invalid event time filter")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if len(value) == 10 and upper:
            stamp += timedelta(days=1, microseconds=-1)
        return stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("Invalid event time filter") from None


def _iso(stamp: datetime) -> str:
    return stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _valid_context(row: dict, *, normalized=False) -> bool:
    if (not isinstance(row.get("kind"), str) or not row["kind"]
            or not isinstance(row.get("ts"), str) or not row["ts"]):
        return False
    for key in _CONTEXT_TEXT:
        if row.get(key) is not None and not isinstance(row[key], str):
            return False
    for key in ("turn", "iteration"):
        value = row.get(key)
        if value is not None and (type(value) is not int or not 1 <= value < 2**63):
            return False
    if row.get("schema") is not None and (type(row["schema"]) is not int or row["schema"] < 1):
        return False
    if row.get("late") is not None and not isinstance(row["late"], bool):
        return False
    if row.get("payload") is not None and not isinstance(row["payload"], dict):
        return False
    if normalized and (not isinstance(row.get("event_id"), str) or not row["event_id"]
                       or not isinstance(row.get("raw_kind"), str) or not row["raw_kind"]
                       or not isinstance(row.get("payload"), dict)):
        return False
    return True


def _number(value):
    # JSON의 큰 정수도 float 변환 범위를 넘을 수 있다. 잘못된 수치는 미상으로 남긴다.
    try:
        return usage_ledger.number(value)
    except (OverflowError, TypeError, ValueError):
        return None


@dataclass(slots=True)
class _Record:
    """검증한 줄 하나. 본문은 적힌 글 그대로 들고 부를 때마다 새로 편다 - 부른 쪽이 고쳐도 원장에 섞이지 않는다."""
    kind: str
    event_id: str
    stamp: datetime
    name: str
    offset: int
    end: int
    raw: bytes

    @property
    def row(self) -> dict:
        return tracking_kinds.normalize(json.loads(self.raw), filename=self.name, offset=self.offset)


@dataclass
class _File:
    path: Path
    generation: str
    position: int = 0
    size: int = 0
    mtime: int = 0
    boundary: str = ""
    lines: dict[str, array] = field(default_factory=dict)              # 종류 -> 그 종류 줄들의 시작 · 끝(번갈아)
    parsed: dict[str, list[_Record | None]] = field(default_factory=dict)      # 물어본 종류만. None 은 검증에 걸린 줄이다

    def records(self, kinds: list[str]) -> list[_Record]:
        """그 종류들의 줄을 적힌 순서로. 처음 묻는 줄만 파일에서 편다."""
        out, late = [], [kind for kind in kinds if len(self.parsed.get(kind, ())) * 2 < len(self.lines[kind])]
        if late:
            with self.path.open("rb") as stream:
                for kind in late:
                    spans, rows = self.lines[kind], self.parsed.setdefault(kind, [])
                    for at in range(len(rows) * 2, len(spans), 2):
                        stream.seek(spans[at])
                        rows.append(_parse(stream.read(spans[at + 1] - spans[at]), kind, self.path.name, spans[at], spans[at + 1]))
        for kind in kinds:
            out.extend(record for record in self.parsed[kind] if record is not None)
        if len(kinds) > 1:
            out.sort(key=lambda record: record.offset)
        return out

    def cursor(self, offset=None) -> list:
        pos = self.position if offset is None else offset
        try:
            boundary = self.boundary if pos == self.position else _fingerprint(self.path, pos)
        except OSError:
            boundary = _digest(b"")  # 보존·교체와 경합한 위치는 다음 조회에서 새 파일로 읽는다.
        return [self.generation, pos, boundary]


def _paths(root: Path, window_days: int | None = None) -> dict[str, Path]:
    today = _today()
    cutoff = today - timedelta(days=_RETENTION_DAYS if window_days is None else window_days - 1)
    result = {}
    try:
        entries = list(os.scandir(root / "audit"))
    except OSError:
        return result
    for entry in entries:
        if not _DAY.fullmatch(entry.name) or entry.is_symlink() or not entry.is_file(follow_symlinks=False):
            continue
        try:
            day = date.fromisoformat(entry.name[:-6])
        except ValueError:
            continue
        if cutoff <= day <= today:
            result[entry.name] = root / "audit" / entry.name
    return result


def _kind_of(line: bytes) -> str | None:
    """줄 하나의 정식 종류. 감사가 쓴 앞머리가 아니거나 종류가 또 적혔으면 줄을 온전히 편다. 종류가 없는 줄은 None 이다."""
    head = _HEAD.match(line)
    if head and line.count(b'"kind"') == 1 and b'"raw_kind"' not in line:
        raw = head[1].decode("utf-8")
    else:
        row = json.loads(line)
        raw = row.get("raw_kind") if isinstance(row, dict) else None
        if not isinstance(raw, str) or not raw:
            raw = row.get("kind") if isinstance(row, dict) else None
    return sys.intern(str(tracking_kinds.canonical(raw))) if isinstance(raw, str) and raw else None


def _parse(line: bytes, kind: str, name: str, offset: int, end: int) -> _Record | None:
    """줄 하나를 검증한다. 꼴이 틀린 줄은 None 이다(뒤의 줄을 가리지 않는다)."""
    try:
        row = json.loads(line)
        if not isinstance(row, dict) or not isinstance(row.get("ts"), str) or not _valid_context(row):
            return None
        stamp = _time(row["ts"])
        row = tracking_kinds.normalize(row, filename=name, offset=offset)
        if not isinstance(row, dict) or not _valid_context(row, normalized=True) or row["kind"] != kind:
            return None
    except (ValueError, TypeError, AttributeError, UnicodeError, OverflowError, RecursionError):
        return None  # AttributeError 는 옛 행 정규화에서 잘못된 JSON 타입이 문자열처럼 쓰인 경우다.
    return _Record(kind, row["event_id"], stamp, name, offset, end, line)


def _tail(state: _File, size: int) -> None:
    with state.path.open("rb") as stream:
        stream.seek(state.position)
        at = state.position
        while at < size:
            offset = at
            line = stream.readline(min(_MAX_LINE + 1, size - at))
            at += len(line)
            oversized = len(line) > _MAX_LINE
            while line and not line.endswith(b"\n") and at < size:
                oversized = True
                line = stream.readline(min(_MAX_LINE + 1, size - at))
                at += len(line)
            if not line.endswith(b"\n"):
                break  # 완성되지 않은 마지막 줄은 다음 읽기에서 처음부터 읽는다.
            state.position = at
            if oversized:
                continue
            try:
                kind = _kind_of(line)
            except (ValueError, UnicodeError, RecursionError):
                continue
            if kind is not None:
                spans = state.lines.get(kind)
                if spans is None:
                    spans = state.lines[kind] = array("q")
                spans.append(offset)
                spans.append(at)
        state.boundary = _stream_fingerprint(stream, state.position)


@dataclass(frozen=True, slots=True)
class _Recent:
    """`recent_lines` 가 지난번에 고른 것."""
    changes: int
    since: datetime
    rows: tuple[_Record, ...]


class _Ledger:
    def __init__(self, root: Path, window_days: int | None = None):
        self.root = root
        self.window_days = window_days
        self.files: dict[str, _File] = {}
        self.changes = 0                                                  # 읽은 것이 달라질 때마다 하나씩 는다
        self.recent: dict[tuple[str, int], _Recent] = {}                  # (종류, 상한) → 지난번에 고른 줄
        self.stats: tuple[_Projection, dict[str, int]] | None = None      # (투영, 파일마다 이미 더한 위치)
        self.incomplete = False

    def refresh(self, oldest: str = "") -> None:
        """덧붙은 줄을 따라잡는다. `oldest`(날짜)를 주면 그날부터의 파일만 연다 - 파일 이름이 날짜라 글자 순서가 곧 날짜 순서다."""
        self.incomplete = False
        paths = _paths(self.root, self.window_days)
        rebuild = bool(self.files.keys() - paths.keys())
        for name in self.files.keys() - paths.keys():
            del self.files[name]
            self.changes += 1
        for name in sorted(paths, reverse=True):
            if name < oldest:
                break
            path = paths[name]
            try:
                stat = path.stat()
                generation = _identity(stat)
                state = self.files.get(name)
                if state and (state.generation, state.size, state.mtime) == (
                        generation, stat.st_size, stat.st_mtime_ns):
                    continue
                self.changes += 1
                changed = state and (
                    state.generation != generation or stat.st_size < state.position
                    or stat.st_size <= state.size
                    or _fingerprint(path, state.position) != state.boundary)
                if state is None or changed:
                    rebuild |= bool(state)
                    state = _File(path, generation)
                    self.files[name] = state
                _tail(state, stat.st_size)
                state.size, state.mtime = stat.st_size, stat.st_mtime_ns
            except OSError:
                # 교체·보존과 경합하면 다음 조회가 같은 파일을 다시 잰다.
                self.incomplete = True
                self.changes += 1
                stale = self.files.pop(name, None)
                rebuild |= bool(stale)
        if rebuild:
            self.stats = None

    def records(self, wanted: Callable[[str], bool], oldest: str = "") -> Iterator[_Record]:
        """물어본 종류의 줄만, 파일마다 적힌 순서로."""
        for name, state in list(self.files.items()):
            if name < oldest:
                continue
            try:
                yield from state.records([kind for kind in state.lines if wanted(kind)])
            except OSError:
                self.incomplete, self.stats = True, None  # 교체·보존과 경합했다. 다음 조회가 다시 잰다.
                self.changes += 1
                self.files.pop(name, None)


def _wanted(kind: str | None) -> Callable[[str], bool]:
    """종류 거름. 관리 줄(로그인 · 정책 …)은 일의 원장에 내지 않는다."""
    return lambda name: name not in tracking_kinds.MANAGEMENT_KINDS and (kind is None or tracking_kinds.matches(name, kind))


def _oldest(since: datetime | None) -> str:
    """그 시각 뒤의 줄이 있을 수 있는 가장 오래된 파일의 날짜. 줄은 적힌 날의 파일에 들어가므로 시계가 틀어진 하루만 더 본다."""
    if since is None:
        return ""
    try:
        return (since - timedelta(days=1)).date().isoformat()
    except OverflowError:
        return ""


def _ledger(root: Path, window_days: int | None = None, oldest: str = "") -> _Ledger:
    key = (str(root), window_days)
    result = _caches.get(key)
    if result is None:
        result = _Ledger(root, window_days)
        _caches[key] = result
    _caches.move_to_end(key)
    while len(_caches) > _CACHE_ROOTS:
        _caches.popitem(last=False)
    result.refresh(oldest)
    return result


def _encode(root: Path, positions: dict) -> str:
    raw = json.dumps({"v": 1, "root": _digest(str(root).encode()), "files": positions},
                     separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(zlib.compress(raw)).decode().rstrip("=")


def _decode(token, root: Path) -> dict:
    try:
        if not isinstance(token, str) or not 1 <= len(token) <= _MAX_CURSOR:
            raise ValueError
        compressed = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        inflater = zlib.decompressobj()
        raw = inflater.decompress(compressed, _MAX_CURSOR_JSON + 1)
        if len(raw) > _MAX_CURSOR_JSON or not inflater.eof or inflater.unused_data:
            raise ValueError
        doc = json.loads(raw)
        if not isinstance(doc, dict) or doc.get("v") != 1 or doc.get("root") != _digest(str(root).encode()):
            raise ValueError
        files = doc["files"]
        if not isinstance(files, dict) or len(files) > _MAX_FILES:
            raise ValueError
        for name, position in files.items():
            if not isinstance(name, str) or not _DAY.fullmatch(name):
                raise ValueError
            date.fromisoformat(name[:-6])
            if not isinstance(position, list) or len(position) != 3:
                raise ValueError
            generation, offset, boundary = position
            if (not isinstance(generation, str) or not _HEX.fullmatch(generation)
                    or type(offset) is not int or not 0 <= offset < 2**63
                    or not isinstance(boundary, str) or not _HEX.fullmatch(boundary)):
                raise ValueError
        return files
    except (ValueError, KeyError, TypeError, OverflowError, zlib.error, UnicodeError):
        raise ValueError("Invalid event cursor") from None


def mcp_detail(row: dict) -> dict:
    """`mcp.call` 행의 `detail` JSON(D594, `backend/mcp/call_audit.py` 가 쓴다) — 읽을 수 없으면 빈 것."""
    text = row.get("detail")
    try:
        doc = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        doc = None
    return doc if isinstance(doc, dict) else {}


def mcp_row(row: dict) -> bool:
    """연결이 MCP(와 그 CLI 짝)로 한 일의 행인가(D594) — 도구 호출(`mcp.call`), 출처가 선 행(`origin.via` — 봇 대화의 차례 안에서 에이전트가 한 일), 봇 대화의 행(`chat_operate_*`),
    연결이 연 코딩 스레드의 행(`assistant_thread_*`, D761)."""
    kind = row.get("kind")
    origin = row.get("origin") if isinstance(row.get("origin"), dict) else {}
    return (kind == tracking_kinds.MCP_CALL or isinstance(origin.get("via"), str)
            or isinstance(kind, str) and kind.startswith(("chat_operate_", "assistant_thread_")))


def _mcp_matches(row: dict, connection, tools, via, mcp) -> bool:
    if mcp and not mcp_row(row):
        return False
    origin = row.get("origin") if isinstance(row.get("origin"), dict) else {}
    if via is not None and origin.get("via") != via:
        return False
    if connection is not None:
        actor = row.get("actor") if isinstance(row.get("actor"), dict) else {}
        if connection not in (row.get("connection"), origin.get("connection")) and not (
                actor.get("type") == "connection" and actor.get("id") == connection):
            return False
    if tools is not None and (row.get("kind") != tracking_kinds.MCP_CALL or mcp_detail(row).get("tool") not in tools):
        return False
    return True


def _matches(record: _Record, since, until, columns: dict | None = None, mcp_filters: tuple | None = None) -> bool:
    """시각과 칸 거름(종류는 `_wanted` 가 먼저 고른다). 줄은 칸을 물을 때만 편다."""
    if since is not None and record.stamp < since or until is not None and record.stamp > until:
        return False
    if not columns and mcp_filters is None:
        return True
    row = record.row
    return (all(row.get(key) == value for key, value in (columns or {}).items())
            and (mcp_filters is None or _mcp_matches(row, *mcp_filters)))


def _order(record: _Record) -> tuple:
    return record.stamp, record.event_id, record.name, record.offset


def _newest(records: Iterator[_Record], cap: int) -> list[_Record]:
    return heapq.nlargest(cap, records, key=_order)


def recent(*, kind: str, since: str, limit: int = 100, data_root=None) -> list[dict]:
    """`read` 의 첫 조회와 같은 행을 커서 없이 돌려준다. 그 기간의 파일만 여므로 화면이 몇 초마다 부르는 자리에 쓴다."""
    return [record.row for record in recent_lines(kind=kind, since=since, limit=limit, data_root=data_root)]


def recent_lines(*, kind: str, since: str, limit: int = 100, data_root=None) -> tuple[_Record, ...]:
    """`recent` 의 줄을 펴지 않은 채로. 그사이 원장에 새 줄이 없고 기간에서 빠진 줄도 없으면 지난번에 준 **그 묶음**이다 - 부른 쪽이 `is` 로 알아보고 제 계산을 다시
    하지 않는다(D827). 원장이 그대로일 때 기간의 시작이 뒤로 가면 오래된 줄이 빠질 뿐이라, 지난번 묶음에서 그 줄을 덜어 낸 것이 새로 고른 것과 같다."""
    lower, root, cap = _time(since), _root(data_root), min(500, max(1, limit))
    audit.flush(timeout=1.0)
    with _lock:
        ledger = _ledger(root, oldest=_oldest(lower))
        seen = ledger.recent.get((kind, cap))
        if seen is not None and seen.changes == ledger.changes and seen.since <= lower:
            rows = seen.rows if not seen.rows or seen.rows[-1].stamp >= lower else tuple(row for row in seen.rows if row.stamp >= lower)
        else:
            rows = tuple(_newest((record for record in ledger.records(_wanted(kind), _oldest(lower)) if _matches(record, lower, None)), cap))
        if not ledger.incomplete:
            ledger.recent[(kind, cap)] = _Recent(ledger.changes, lower, rows)
    return rows


def history_pages(*, kind: str, since: str, page_size: int, pages: int):
    """최신순 과거 조회. 한 번 잡은 스냅샷 안에서만 (시각, 사건 id, 파일, 위치) 커서를 옮긴다."""
    from bisect import bisect_left

    lower = _time(since)
    if not audit.flush(timeout=1.0):
        raise OSError("Tracking history is not up to date")
    with _lock:
        ledger = _ledger(_root(None), oldest=_oldest(lower))
        # 이미 읽은 행은 바뀌지 않는다. 정렬과 펴기는 원장 잠금을 놓은 뒤 한다.
        matches = [record for record in ledger.records(_wanted(kind), _oldest(lower)) if _matches(record, lower, None)]
        if ledger.incomplete:
            raise OSError("Tracking history is unavailable")
    ordered = _newest(iter(matches), page_size * pages + 1)
    ordered.reverse()
    end = len(ordered)
    for _ in range(pages):
        if not end:
            break
        start = max(0, end - page_size)
        yield [ordered[i].row for i in range(end - 1, start - 1, -1)], start > 0
        end = bisect_left(ordered, _order(ordered[start]), hi=end, key=_order)


def read(*, agent_id=None, peer_agent_id=None, task=None, session=None, kind=None, source=None,
         since=None, until=None, after=None, limit=100, data_root=None,
         connection=None, tool=None, via=None, mcp=False) -> dict:
    """최신 목록 또는 커서 뒤의 덧붙인 행을 돌려준다. 상한은 500이다.

    ``next`` 는 빈 결과에도 있다. 최초 응답에서 빠진 오래된 행을 넘기는 커서가
    아니라 이후 관측을 잇는 커서다. 필터를 바꿔도 이미 소비한 바이트는 다시 읽지
    않는다. 파일 교체·잘림은 새 파일로 읽고, 사라진 날짜는 보존 창에서 빠진다.

    MCP 거름(D594): ``connection`` 은 그 연결의 행(`connection` · `origin.connection` · 연결 행위자), ``tool`` 은 쉼표로 여럿인 도구 이름(`mcp.call` 행만),
    ``via`` 는 `origin.via`(`mcp` · `cli`), ``mcp`` 는 연결이 MCP 로 한 일의 행만(`mcp_row`)이다.
    """
    if type(limit) is not int:
        raise ValueError("Invalid event limit")
    if any(value is not None and (not isinstance(value, str) or len(value) > 4096)
           for value in (agent_id, peer_agent_id, task, session, kind, source, connection, tool, via)):
        raise ValueError("Invalid event filter")
    if not isinstance(mcp, bool):
        raise ValueError("Invalid event filter")
    tools = None if tool is None else frozenset(part.strip() for part in tool.split(",") if part.strip())
    if tools is not None and not tools:
        raise ValueError("Invalid event filter")
    mcp_filters = (connection, tools, via, mcp) if (connection, tools, via) != (None, None, None) or mcp else None
    cap = min(500, max(1, limit))
    lower, upper = _time(since), _time(until, upper=True)
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("Invalid event time range")
    root = _root(data_root)
    positions = _decode(after, root) if after is not None else None
    columns = {key: value for key, value in (("agent_id", agent_id), ("peer_agent_id", peer_agent_id), ("task_id", task),
                                             ("session_id", session), ("source", source)) if value is not None}
    wanted = _wanted(kind)
    audit.flush(timeout=1.0)
    with _lock:
        ledger = _ledger(root)
        if positions is None:
            events = [record.row for record in _newest((record for record in ledger.records(wanted) if _matches(
                record, lower, upper, columns, mcp_filters)), cap)]
            positions = {name: state.cursor() for name, state in ledger.files.items()}
        else:
            events, next_positions = [], {}
            full = False
            for name, state in sorted(ledger.files.items()):
                previous = positions.get(name)
                offset = 0
                try:
                    if (previous and previous[0] == state.generation and previous[1] <= state.position
                            and _fingerprint(state.path, previous[1]) == previous[2]):
                        offset = previous[1]
                except OSError:
                    pass
                if not full:
                    try:
                        rows = state.records([kind for kind in state.lines if wanted(kind)])
                    except OSError:  # 교체·보존과 경합했다. 커서를 옮기지 않아 다음 조회가 이 줄들을 다시 본다.
                        ledger.incomplete = True
                        next_positions[name] = state.cursor(offset)
                        continue
                    for record in rows:
                        if record.offset >= offset and _matches(record, lower, upper, columns, mcp_filters):
                            events.append(record.row)
                            if len(events) >= cap:
                                full, offset = True, record.end
                                break
                    if not full:
                        offset = state.position
                next_positions[name] = state.cursor(offset)
            positions = next_positions
        return {"events": events, "next": _encode(root, positions)}


def _slot(ident: str) -> dict:
    return {"id": ident, "events": 0, "first_at": None, "last_at": None,
            "last_kind": None, "status": None, "kinds": {}, "usage": usage_ledger.empty(),
            "_first": None, "_last": None, "_status_at": None,
            "_tasks": set(), "_sessions": set(), "_agents": set(), "_turns": set()}


def _usage(payload: dict) -> dict:
    # 같은 숫자 검증·미상·실측/추정 구분을 사용량 원장과 공유한다.
    payload = tracking_kinds.read_usage(payload)
    target = usage_ledger.empty()
    usage_ledger._add(target, {
        "seconds": _number(payload.get("seconds")), "cost_usd": _number(payload.get("cost_usd")),
        "tokens_estimated": payload.get("estimated") is True, "token_source": payload.get("token_source"),
        "tokens": {"input": _number(payload.get("tokens_in")), "output": _number(payload.get("tokens_out")),
                   "total": _number(payload.get("tokens_total")), "cached": _number(payload.get("tokens_cached")),
                   "requests": _number(payload.get("requests"))}})
    return target


class _Projection:
    def __init__(self):
        self.tasks, self.sessions, self.agents = {}, {}, {}
        self.seen = set()

    def add(self, record: _Record) -> None:
        row = record.row
        kind, event_id = row.get("kind", ""), row.get("event_id")
        if not tracking_kinds.is_work_kind(kind) or event_id in self.seen:
            return
        self.seen.add(event_id)
        order = (record.stamp, str(event_id))
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        sample = _usage(payload) if kind == "usage.sample" else None
        keys = [(self.tasks, row.get("task_id")), (self.sessions, row.get("session_id")),
                (self.agents, row.get("agent_id"))]
        platform = payload.get("platform_agent")
        assistant = usage_ledger._ASSISTANT_OF.get(platform) if isinstance(platform, str) else None
        if sample is not None and assistant and assistant != row.get("agent_id"):
            # 한 호출은 실행자와 설계 어시스턴트 양쪽의 사용량이다. 과제·세션에는 한 번만 더한다.
            keys.append((self.agents, assistant))
        for mapping, ident in keys:
            if not isinstance(ident, str) or not ident:
                continue
            slot = mapping.get(ident)
            if slot is None:
                slot = mapping[ident] = _slot(ident)
            slot["events"] += 1
            slot["kinds"][kind] = slot["kinds"].get(kind, 0) + 1
            if slot["_first"] is None or order < slot["_first"]:
                slot["_first"], slot["first_at"] = order, row["ts"]
            if slot["_last"] is None or order > slot["_last"]:
                slot["_last"], slot["last_at"], slot["last_kind"] = order, row["ts"], kind
            # 확실히 적힌 상태만 보인다. 도구의 상태가 과제 상태를 바꾸지는 않는다.
            status_kinds = {"task.ended", "run.ended"} if mapping is self.tasks else {"session.ended", "turn.completed"}
            if kind in status_kinds and payload.get("status") is not None:
                if slot["_status_at"] is None or order > slot["_status_at"]:
                    slot["_status_at"], slot["status"] = order, payload["status"]
            for key, field_name in (("task_id", "_tasks"), ("session_id", "_sessions"), ("agent_id", "_agents")):
                if isinstance(row.get(key), str) and row[key]:
                    slot[field_name].add(row[key])
            if type(row.get("turn")) is int and row["turn"] > 0 and isinstance(row.get("session_id"), str):
                slot["_turns"].add((row["session_id"], row["turn"]))
            if sample is not None:
                usage_ledger._merge(slot["usage"], sample)

    def result(self) -> dict:
        result = {}
        for name, mapping in (("tasks", self.tasks), ("sessions", self.sessions), ("agents", self.agents)):
            result[name] = {}
            for ident, slot in sorted(mapping.items()):
                public = {key: copy.deepcopy(value) for key, value in slot.items() if not key.startswith("_")}
                public.update(task_ids=sorted(slot["_tasks"]), session_ids=sorted(slot["_sessions"]),
                              agent_ids=sorted(slot["_agents"]), turns=len(slot["_turns"]),
                              last_turn=max((turn for _, turn in slot["_turns"]), default=None))
                result[name][ident] = public
        return result


def projection(*, days=30, since=None, until=None, data_root=None) -> dict:
    """과제·세션·에이전트의 관측 계수. 모르는 사용량과 상태를 지어내지 않는다.

    기본 30일, 명시한 days는 1~90일이다. 투영 창은 파일 보존과 별개이며 since·until은
    고른 창 안에서만 거른다. 첫 읽기 뒤 새 바이트만 더하고 날짜 삭제·교체·잘림 때만
    창에서 다시 만든다. 기간 필터는 캐시의 행을 접으며 원장을 재독하지 않는다.
    """
    if type(days) is not int or not 1 <= days <= 90:
        raise ValueError("Invalid projection window")
    lower, upper = _time(since), _time(until, upper=True)
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("Invalid event time range")
    root = _root(data_root)
    audit.flush(timeout=1.0)
    with _lock:
        ledger = _ledger(root, days)
        if lower is None and upper is None:
            stats, done = ledger.stats or (_Projection(), {})
            for record in ledger.records(tracking_kinds.is_work_kind):
                if record.offset >= done.get(record.name, 0):
                    stats.add(record)
            if not ledger.incomplete:
                ledger.stats = stats, {name: state.position for name, state in ledger.files.items()}
            return stats.result()
        selected = _Projection()
        for record in ledger.records(tracking_kinds.is_work_kind):
            if _matches(record, lower, upper):
                selected.add(record)
        return selected.result()


_SPAN_KINDS = {"task": "task", "run": "run", "session": "agent", "turn": "turn",
               "tool": "tool", "llm": "llm", "usage": "usage", "subagent": "subagent", "wait": "wait"}
_SPAN_FIELDS = ("parent_span_id", "started_at", "seconds", "status", "error_kind", "model", "submodel",
                "tokens_in", "tokens_out", "tokens_total", "tokens_cached", "estimated", "token_source",
                "cost_usd", "transport", "tool", "categories", "confidence")
_SPAN_NUMBERS = frozenset({"seconds", "tokens_in", "tokens_out", "tokens_total", "tokens_cached", "cost_usd"})


def _span_value(key, value):
    if key == "confidence":
        return value if isinstance(value, str) and value in tracking_kinds.CONFIDENCES else None
    if key == "categories":
        return [item for item in value if isinstance(item, str) and item in {
            "file", "shell", "web", "mcp", "agent", "other"}] if isinstance(value, list) else None
    if key in _SPAN_NUMBERS:
        return _number(value)
    if key == "estimated":
        return value if isinstance(value, bool) else None
    return value if isinstance(value, str) else None


def fold_spans(events) -> list[dict]:
    """명시된 span id만 접는다. 완성된 trace나 추측한 부모·LLM 호출은 만들지 않는다.

    같은 id의 시작·끝은 사건 시각과 id로 정렬하여 합친다. 끝만 있고 길이가 있으면
    ts에서 길이를 뺀다. 기간을 모르는 도구 사건은 명세대로 점이며, 나머지 시작을
    모르는 span은 None이다. 원장 본문·요약·자유 payload는 결과에 복사하지 않는다.
    """
    groups = {}
    for row in events:
        if not isinstance(row, dict) or not _valid_context(row):
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        span_id = payload.get("span_id", row.get("span_id"))
        if not isinstance(span_id, str) or not span_id:
            continue
        try:
            stamp = _time(row.get("ts"))
        except ValueError:
            continue
        if stamp is None:
            continue
        kind = tracking_kinds.canonical(row["kind"])
        fields = {key: payload.get(key, row.get(key)) for key in _SPAN_FIELDS}
        # 동률 비교도 승인된 메타데이터만 직렬화한다. 원문을 span 모델에 싣지 않는다.
        fields = {key: _span_value(key, value) for key, value in fields.items()}
        keys = {key: row.get(key) for key in ("agent_id", "task_id", "session_id", "turn", "project_key")
                if isinstance(row.get(key), (str, int)) and not isinstance(row.get(key), bool)}
        tie = json.dumps([kind, fields, keys], sort_keys=True, separators=(",", ":"), allow_nan=False)
        groups.setdefault(span_id, []).append((stamp, str(row.get("event_id", "")), tie, kind, fields, keys))
    spans = []
    for span_id, rows in sorted(groups.items()):
        rows.sort(key=lambda item: item[:3])
        span = {"span_id": span_id, "parent_span_id": None, "started_at": None,
                "ended_at": None, "seconds": None, "status": None, "error_kind": None}
        starts, ends = [], []
        event_ids = set()
        duration = None
        for stamp, event_id, _, kind, fields, keys in rows:
            prefix, _, action = kind.partition(".")
            span["kind"] = _SPAN_KINDS.get(prefix, prefix)
            span.update(keys)
            event_ids.add(event_id)
            span.update({key: value for key, value in fields.items()
                         if key not in {"started_at", "seconds"} and value is not None})
            try:
                explicit_start = _time(fields.get("started_at"))
            except ValueError:
                explicit_start = None
            if explicit_start is not None:
                starts.append(explicit_start)
            elif action in {"started", "start"}:
                starts.append(stamp)
            seconds = _number(fields.get("seconds"))
            ended = action in {"completed", "ended", "end", "failed", "sample", "call"}
            if ended:
                ends.append(stamp)
                if seconds is not None:
                    duration = seconds
                    if explicit_start is None:
                        try:
                            starts.append(stamp - timedelta(seconds=seconds))
                        except OverflowError:
                            pass
                elif kind == "tool.call" and explicit_start is None:
                    starts.append(stamp)
        start, end = min(starts, default=None), max(ends, default=None)
        span["started_at"] = _iso(start) if start is not None else None
        span["ended_at"] = _iso(end) if end is not None else None
        if duration is None and start is not None and end is not None and end >= start:
            duration = (end - start).total_seconds()
        # 시작도 길이도 못 본 완료 사건은 시각 한 점이다. 모르는 길이는 계속 None이다.
        if start is None and end is not None and span.get("kind") in {"llm", "tool"}:
            span["started_at"] = _iso(end)
        span["seconds"] = duration
        span["event_ids"] = sorted(event_id for event_id in event_ids if event_id)
        spans.append(span)
    spans.sort(key=lambda span: (span["started_at"] is None, span["started_at"] or "", span["span_id"]))
    return spans

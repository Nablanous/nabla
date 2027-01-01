"""연결마다 마지막으로 Nabla 를 부른 시각 — 기록(분 단위 덮어쓰기)과 읽기 전용 합산.

비서가 보고를 보낸 때만이 아니라 **어떤 도구든** Nabla 를 부른 마지막 시각을 추적한다.

- **기록(`touch`).** MCP 도구 호출(`backend/mcp/call_audit.py`)이 성공할 때 `<NABLA_ROOT>/config/connection-contact.json` 에
  연결 id → UTC 시각 한 줄을 덮어쓴다. 부를 때마다 디스크를 두드리지 않도록 연결마다 1분(`WRITE_INTERVAL`) 안의
  중복 쓰기를 건너뛴다(첫 호출은 즉시 디스크에 남아 연결 확인 창이 바로 알아본다).
- **읽기(`last_contacts`).** 디스크에 아무것도 쓰지 않는다(폴더 · 잠금 · 파일 생성 없음). 네 출처 가운데 가장 늦은 시각을 취한다:
  1. `config/connection-contact.json` — 이 모듈이 적은 시각
  2. `config/pc-home/callers.json` — PC Home 으로 붙은 원격 비서의 `last_seen_at`(및 `pc-home` 연결의 최댓값)
  3. `config/pa-wake/state.json` — 깨움에 비서가 답한 `activity.<id>.answered_at`(`woke_at` 은 빼고 응답만 센다)
  4. `audit/YYYY-MM-DD.jsonl` — 이 모듈이 적기 전에 성공한 `mcp.call` 감사 줄(프로세스마다 한 번만 훑는다)

코어 모듈이므로 `backend.mcp` · `backend.people*` · Del 을 import 하지 않는다(D663).
"""
from __future__ import annotations

from collections import OrderedDict
import json
import re
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from backend import atomic_io, filelock, storage

SCHEMA = 1
WRITE_INTERVAL = timedelta(seconds=60)
MAX_ENTRIES = 512
AUDIT_DAYS_LIMIT = 30
_CACHE_CAP = 1024

_CONN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}\Z")
_DAY_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.jsonl\Z")
_ROW_CONN_RE = re.compile(rb'"connection": ?"([a-z0-9][a-z0-9-]{0,63})"')
_CACHE_LOCK = threading.Lock()
_SEEN: OrderedDict[tuple[Path, str], datetime] = OrderedDict()
_HISTORY_LOCK = threading.Lock()
_HISTORY: dict[Path, dict[str, datetime]] = {}


def utc_now() -> datetime:
    """벽시계 — 시험은 이 이름을 바꿔 시계를 고정한다."""
    return datetime.now(timezone.utc)


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(value: Any) -> Optional[datetime]:
    """ISO-8601 UTC/오프셋 시각을 초 단위 UTC `datetime` 으로 읽는다. 꼴이 틀리거나 달력에 없는 날짜는 None."""
    if not isinstance(value, str) or "T" not in value or len(value) > 64:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def latest_stamp(*values: Any) -> Optional[str]:
    """여러 ISO 시각 가운데 유효한 가장 늦은 시각을 `YYYY-MM-DDTHH:MM:SSZ` 로 돌려준다(없으면 None)."""
    best: Optional[datetime] = None
    for value in values:
        moment = parse_stamp(value)
        if moment is not None and (best is None or moment > best):
            best = moment
    return stamp(best) if best is not None else None


def store_path(data_root: Optional[Path] = None) -> Path:
    root = data_root if data_root is not None else storage.root()
    return root / "config" / "connection-contact.json"


def _lock_path(data_root: Path) -> Path:
    return data_root / "config" / ".connection-contact.lock"


def clear_cache() -> None:
    """프로세스가 기억하는 쓰기 간격과 지난 감사 기록을 비운다(시험용)."""
    with _CACHE_LOCK:
        _SEEN.clear()
    with _HISTORY_LOCK:
        _HISTORY.clear()


def _remember(root: Path, conn_id: str, moment: datetime) -> None:
    key = (root, conn_id)
    with _CACHE_LOCK:
        prev = _SEEN.get(key)
        if prev is None or moment > prev:
            _SEEN[key] = moment
        _SEEN.move_to_end(key)
        while len(_SEEN) > _CACHE_CAP:
            _SEEN.popitem(last=False)


def _cached(root: Path, conn_id: str) -> Optional[datetime]:
    with _CACHE_LOCK:
        return _SEEN.get((root, conn_id))


def _read_json_obj(path: Path) -> Optional[dict[str, Any]]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _read_contact_store(path: Path) -> dict[str, str]:
    doc = _read_json_obj(path)
    if doc is None or doc.get("schema") != SCHEMA:
        return {}
    raw = doc.get("contacts")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for cid, ts in raw.items():
        if isinstance(cid, str) and _CONN_ID_RE.fullmatch(cid):
            moment = parse_stamp(ts)
            if moment is not None:
                out[cid] = stamp(moment)
    return out


def touch(conn_id: Any, *, now: Optional[datetime] = None, data_root: Optional[Path] = None) -> bool:
    """연결의 마지막 연락 시각을 적는다. 1분 안에 이미 적었거나 더 새 시각이 있으면 디스크에 쓰지 않고 False."""
    if not isinstance(conn_id, str) or not _CONN_ID_RE.fullmatch(conn_id):
        return False
    moment = (now if now is not None else utc_now()).astimezone(timezone.utc).replace(microsecond=0)
    root = data_root if data_root is not None else storage.root()
    path = store_path(root)
    cached = _cached(root, conn_id)
    if cached is not None and (moment <= cached or (moment - cached) < WRITE_INTERVAL) and path.is_file():
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with filelock.exclusive(_lock_path(root), timeout=2):
            contacts = _read_contact_store(path)
            existing = parse_stamp(contacts.get(conn_id))
            if existing is not None and (moment <= existing or (moment - existing) < WRITE_INTERVAL):
                _remember(root, conn_id, existing)
                return False
            contacts[conn_id] = stamp(moment)
            if len(contacts) > MAX_ENTRIES:
                # 오래된 항목부터 잘라내되 방금 갱신한 연결은 반드시 남긴다
                keep = sorted(
                    ((cid, parse_stamp(ts) or datetime.min.replace(tzinfo=timezone.utc)) for cid, ts in contacts.items() if cid != conn_id),
                    key=lambda item: item[1],
                    reverse=True,
                )[: MAX_ENTRIES - 1]
                contacts = {conn_id: contacts[conn_id], **{cid: contacts[cid] for cid, _ in keep}}
            atomic_io.write_json(path, {"schema": SCHEMA, "contacts": contacts}, mode=0o600)
            _remember(root, conn_id, moment)
            return True
    except (OSError, TimeoutError):
        return False


def _note(found: dict[str, datetime], wanted: Optional[set[str]], cid: Any, raw_ts: Any) -> None:
    if not isinstance(cid, str) or not _CONN_ID_RE.fullmatch(cid):
        return
    if wanted is not None and cid not in wanted:
        return
    moment = parse_stamp(raw_ts)
    if moment is not None and (cid not in found or moment > found[cid]):
        found[cid] = moment


def _read_pc_home(root: Path, found: dict[str, datetime], wanted: Optional[set[str]]) -> None:
    doc = _read_json_obj(root / "config" / "pc-home" / "callers.json")
    if doc is None:
        return
    pc_home_latest: Optional[datetime] = None
    for cid, entry in doc.items():
        if not isinstance(cid, str) or not _CONN_ID_RE.fullmatch(cid) or not isinstance(entry, dict):
            continue
        candidates = [entry.get("last_seen_at")]
        bots = entry.get("bots")
        if isinstance(bots, list):
            candidates.extend(row.get("last_seen_at") for row in bots if isinstance(row, dict))
        for raw_ts in candidates:
            moment = parse_stamp(raw_ts)
            if moment is None:
                continue
            _note(found, wanted, cid, raw_ts)
            if pc_home_latest is None or moment > pc_home_latest:
                pc_home_latest = moment
    if pc_home_latest is not None:
        _note(found, wanted, "pc-home", stamp(pc_home_latest))


def _read_pa_wake(root: Path, found: dict[str, datetime], wanted: Optional[set[str]]) -> None:
    doc = _read_json_obj(root / "config" / "pa-wake" / "state.json")
    if doc is None:
        return
    activity = doc.get("activity")
    if not isinstance(activity, dict):
        return
    for cid, entry in activity.items():
        if isinstance(entry, dict):
            # woke_at 은 Nabla 가 보낸 시각이라 빼고 비서가 되부른 answered_at 만 센다
            _note(found, wanted, cid, entry.get("answered_at"))


def _scan_audit(root: Path) -> dict[str, datetime]:
    """감사 원장에서 연결마다 마지막으로 성공한 부름. 새 날짜의 새 줄부터 읽고, 이미 찾은 연결의 더 옛 줄은 풀지 않고 넘긴다."""
    days: list[tuple[date, Path]] = []
    try:
        entries = list((root / "audit").iterdir())
    except OSError:
        return {}
    for path in entries:
        match = _DAY_FILE_RE.fullmatch(path.name)
        if not match:
            continue
        try:
            days.append((date.fromisoformat(match.group(1)), path))
        except ValueError:
            continue
    days.sort(key=lambda item: item[0], reverse=True)
    found: dict[str, datetime] = {}
    for _day, path in days[:AUDIT_DAYS_LIMIT]:
        try:
            lines = path.read_bytes().splitlines()
        except OSError:
            continue
        for raw_line in reversed(lines):
            if b'"mcp.call"' not in raw_line:
                continue
            named = _ROW_CONN_RE.search(raw_line)
            if named is None or named.group(1).decode("ascii") in found:
                continue
            try:
                row = json.loads(raw_line)
            except (UnicodeDecodeError, ValueError):
                continue
            if not isinstance(row, dict) or row.get("kind") != "mcp.call":
                continue
            detail = row.get("detail")
            if isinstance(detail, str):
                try:
                    detail = json.loads(detail)
                except ValueError:
                    detail = None
            if isinstance(detail, dict) and detail.get("ok") is True:
                _note(found, None, row.get("connection"), row.get("ts"))
    return found


def _history(root: Path) -> dict[str, datetime]:
    """이 모듈이 적기 전의 부름 — 프로세스마다 한 번만 훑는다. 그 뒤의 부름은 `touch` 가 적으므로, 한 번도 부른 적 없는 비서가 있어도 화면이 읽을 때마다 감사 파일을 다시 읽지 않는다."""
    with _HISTORY_LOCK:
        if root not in _HISTORY:
            _HISTORY[root] = _scan_audit(root)
        return _HISTORY[root]


def last_contacts(
    conn_ids: Optional[Iterable[str]] = None,
    *,
    data_root: Optional[Path] = None,
    include_audit: bool = True,
) -> dict[str, str]:
    """연결별 마지막 연락 시각(`YYYY-MM-DDTHH:MM:SSZ`)을 읽기 전용으로 모아 돌려준다. 연락이 없는 연결은 키가 없다."""
    wanted: Optional[set[str]] = None
    if conn_ids is not None:
        wanted = {cid for cid in conn_ids if isinstance(cid, str) and _CONN_ID_RE.fullmatch(cid)}
        if not wanted:
            return {}
    root = data_root if data_root is not None else storage.root()
    found: dict[str, datetime] = {}
    for cid, ts in _read_contact_store(store_path(root)).items():
        _note(found, wanted, cid, ts)
    _read_pc_home(root, found, wanted)
    _read_pa_wake(root, found, wanted)
    if include_audit:
        for cid, moment in _history(root).items():
            if (wanted is None or cid in wanted) and (cid not in found or moment > found[cid]):
                found[cid] = moment
    return {cid: stamp(moment) for cid, moment in found.items()}


def last_contact(conn_id: str, *, data_root: Optional[Path] = None, include_audit: bool = True) -> Optional[str]:
    """연결 하나의 마지막 연락 시각(없으면 None)."""
    return last_contacts([conn_id], data_root=data_root, include_audit=include_audit).get(conn_id)

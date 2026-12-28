"""에이전트의 Nostr 신원(D589) — 공개 이름(npub)은 비밀 없는 공개 기록에, 비밀 열쇠(nsec)는 OS 키링의 예약 칸에만 둔다.

**대상** — 로스터 에이전트(`Subject("roster", <id>)` — 추적 내장 편 · 사람이 들인 편 · Studio 편 · API 편 · 로컬 계정 등록)와 플랫폼
에이전트(`Subject("platform", <이름>)`). 플랫폼 주체의 이름은 설계 어시스턴트 이음매가 답한다(`design_assistant.current().subjects()` — dev 에서는
Del 의 `del` 하나, 어시스턴트가 없는 설치에서는 없다). 팀 노드 · Chat 세션 · fan-out 사본 · 개인 에이전트 · 연결에는 신원이 없다.

**열쇠 자리** — `app_secrets` 의 `nabla:<root_id>:<scope>:_identity:<prefix>.<seq>`. 로스터 에이전트는 scope 가 그 id 이고 prefix 가
`nostr`, Del 은 scope 가 예약 범위 `_platform` 이고 prefix 가 `del.nostr` 다(사용자가 `del` 이라는 로스터 편을 만들어도 섞이지 않는다).
값은 NIP-19 의 `nsec` 글이다. 쓰기 · 지우기는 그 scope 의 `app_secrets.lock` 안에서만 하고, 같은 잠금 안에서 공개 기록도 쓴다 —
기록과 칸이 엇갈리지 않는다. `<seq>` 는 그 신원의 열쇠 차례(1부터)라 바꾸기가 새 칸에 쓰고 기록을 옮긴 뒤 옛 칸을 지운다.

**공개 기록** — `<데이터 뿌리>/config/agent-identity/<kind>/<id>.json`(비추적 `config/`). 비밀이 없다(값 · 지문 · 암호 어느 것도). 정본은
16진 공개 키이고 npub 은 그것의 보이는 꼴이다(NIP-19). 기록의 `root_id` 는 만들 때의 데이터 뿌리(`app_secrets.root_id`)라, 뿌리를 옮기면
`moved` 로 알아본다.

**만들기는 처음 필요할 때다(lazy, owner 결정 Q2)** — `ensure` 가 기록이 없을 때만 그 자리에서 만든다. 사람이 지운 신원(`deleted`)은
사람이 다시 만들거나(`create` · `create_missing`) 백업에서 되살릴 때까지 그대로다 — 다음 읽기가 새 열쇠를 저절로 만들면 지운 뜻이 사라지고, 한 줄짜리
백업을 들일 자리도 없어진다. 부르는 곳은
npub 이 처음 필요한 자리 셋이다: Agent · Del 상세(`GET /api/agent-identities/{kind}/{subject_id}`), MCP `list_agents`(다리가 같은 라우트를
부른다), `nabla agents identity show`. 키링을 쓸 수 없으면(`SecureStorageUnavailable`) 오류 없이 건너뛰고 상태 `unavailable` 을 돌려준다.
기록이 이미 있으면(`orphaned` · `key_missing` · `mismatch` · `moved`) 새 열쇠를 만들지 않는다 — 신원이 조용히 바뀌지 않게, 사람이 고른다.
목록(`list_all`) · 프로필(`profile_view`)은 기록만 읽고 만들지 않는다.

**nsec 를 돌려주는 공개 함수는 없다.** 비밀을 쥐는 것은 `_load_secret` 하나이고(지역 변수로만), 바깥으로 나가는 꼴은 NIP-49 암호 백업
(`export_backup` · `export_all`)뿐이다. 이 모듈의 예외 문장은 고정 영어 문장이고 값 · 암호를 싣지 않는다. 감사에는 대상 · npub(공개 값) ·
결과만 적는다.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend import api_errors, app_secrets, atomic_io, design_assistant, nostr_codec, safepath
from backend.agent_ids import LEGACY_NAMES

SCHEMA = 1
KINDS = ("roster", "platform")
# 화면 · API 의 상태 여덟(PRD §4.4)
STATES = ("none", "ready", "key_missing", "mismatch", "moved", "unavailable", "orphaned", "deleted")
# 공개 기록의 상태 셋
RECORD_STATES = ("active", "orphaned", "deleted")
CREATED_BY = ("lazy", "session", "restore")
DIRNAME = "agent-identity"
APP = app_secrets.APP_IDENTITY
LOCK_TIMEOUT = 10.0
# 백업 강도(NIP-49 의 LOG_N) — 16 은 다른 Nostr 앱(`nostr-tools` 의 기본)이 어디서나 푼다, 18 은 256 MiB
LOG_N_CHOICES = (16, 18)
DEFAULT_LOG_N = 16
PASSPHRASE_MIN = 12
BACKUP_FORMAT = "nabla.agent-identities/1"
HISTORY_MAX = 50
BACKUP_MAX_ITEMS = 500

_ROSTER_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ROOT_ID = re.compile(r"^[0-9a-f]{16}$")

# 고정 문장 — 표시면이라 영어다. 값을 싣지 않는다
NOT_FOUND = "Agent not found"
NO_IDENTITY = "This agent has no Nostr identity yet"
ALREADY = "This agent already has a Nostr identity"
UNAVAILABLE = app_secrets.UNAVAILABLE_MESSAGE
BUSY = "Secure storage is busy — try again"
UNREADABLE = "This agent's Nostr identity record can't be read"
UNSAVED = "This agent's Nostr identity record couldn't be saved"
CONFIRM = "Type the agent's id to confirm"
KEY_MISSING = "This computer doesn't have this agent's key"
KEY_MISMATCH = "The key on this computer doesn't match this agent's identity"
KEY_MOVED = "Reconnect this agent's key first"
NOT_MOVED = "This agent's key doesn't need reconnecting"
OLD_KEY_GONE = "The old key isn't on this computer. Restore it from a backup"
WRONG_AGENT = "That backup belongs to a different agent"
SHORT_PASSPHRASE = f"Use a passphrase of at least {PASSPHRASE_MIN} characters"
BAD_LOG_N = "Choose a supported backup strength"
NOT_ORPHANED = "This identity isn't waiting to be reused"
BAD_BACKUP_FILE = "That isn't a Nabla identity backup"
TOO_MANY = "One backup file holds at most 500 identities. Back up or restore the others one agent at a time"
RAW_SECRET = "This is a secret key. Nabla never asks for one."

_log = logging.getLogger("nabla.nostr_identity")
_UNSET = object()


class IdentityError(Exception):
    """신원 동작의 거절 — `status` 는 HTTP 상태, 문장은 위의 고정 문장 하나다."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Subject:
    """신원 하나의 주인 — 로스터 에이전트 또는 플랫폼 에이전트."""

    kind: str
    id: str

    @property
    def scope(self) -> str:
        """키링의 에이전트 범위 — 로스터 id, 또는 플랫폼 에이전트의 예약 범위 `_platform`."""
        return app_secrets.APP_PLATFORM if self.kind == "platform" else self.id

    @property
    def prefix(self) -> str:
        return f"{self.id}.nostr" if self.kind == "platform" else "nostr"

    def field(self, seq: int) -> str:
        return f"{self.prefix}.{seq}"


# ── 대상 · 뿌리 · 기록 ─────────────────────────────────────────────────

def subject(kind: Any, subject_id: Any, *, must_exist: bool = True) -> Subject:
    """(`roster` | `platform`, id) → `Subject`. 꼴이 틀렸거나(`must_exist` 면) 없는 에이전트면 404 의 `IdentityError`."""
    if kind == "roster":
        if not isinstance(subject_id, str) or not _ROSTER_ID.fullmatch(subject_id):
            raise IdentityError(NOT_FOUND, 404)
        if must_exist and not _roster_exists(subject_id):
            raise IdentityError(NOT_FOUND, 404)
        return Subject("roster", subject_id)
    if kind == "platform":
        # 옛 이름(`nabla`)은 지금 이름으로 접고, 이음매가 답한 주체만 받는다 — 어시스턴트가 없는 설치에는 플랫폼 주체가 없다(기록 파일은 그대로 남는다)
        name = LEGACY_NAMES.get(subject_id, subject_id) if isinstance(subject_id, str) else None
        if name not in design_assistant.current().subjects():
            raise IdentityError(NOT_FOUND, 404)
        return Subject("platform", name)
    raise IdentityError(NOT_FOUND, 404)


def _roster_exists(agent_id: str) -> bool:
    from backend import roster

    try:
        return roster.get_agent(agent_id) is not None
    except Exception:  # noqa: BLE001 — 읽을 수 없는 로스터 편은 없는 편이다
        return False


def _exists(subj: Subject) -> bool:
    return True if subj.kind == "platform" else _roster_exists(subj.id)


def known(subj: Subject) -> bool:
    """에이전트가 있거나, 없어도 그 신원의 기록이 남아 있는가 — 지워진 에이전트의 신원(`orphaned`)을 백업하거나 지우는 문이 쓴다. 기록을 읽지 않는다."""
    return _exists(subj) or _record_path(subj).is_file()


def _root() -> Path:
    from backend import storage

    return Path(storage.root())


def _current_root_id() -> str:
    return app_secrets.root_id(_root())


def _record_path(subj: Subject) -> Path:
    path = safepath.child(_root() / "config" / DIRNAME / subj.kind, subj.id, ".json")
    if path is None:
        raise IdentityError(NOT_FOUND, 404)
    return path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_history(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict) and isinstance(item.get("pubkey"), str) and _HEX64.fullmatch(item["pubkey"]):
            out.append({"pubkey": item["pubkey"], "npub": item.get("npub") if isinstance(item.get("npub"), str) else None,
                        "created_at": item.get("created_at"), "retired_at": item.get("retired_at"),
                        "reason": item.get("reason") if item.get("reason") in ("rotated", "replaced_missing", "deleted") else None})
    return out[-HISTORY_MAX:]


def _normalize(doc: Any) -> dict[str, Any]:
    """읽은 기록을 검사한다 — 모르는 칸은 버리지 않고 남기며(옛 판 · 새 판이 서로의 파일을 읽는다), 정해진 칸의 꼴이 틀리면 `UNREADABLE`.
    망가진 기록을 "없음" 으로 읽지 않는다 — 그러면 다음 만들기가 그 신원을 조용히 새것으로 덮는다."""
    if not isinstance(doc, dict) or doc.get("state") not in RECORD_STATES:
        raise IdentityError(UNREADABLE, 409)
    seq = doc.get("seq")
    if type(seq) is not int or seq < 1:
        raise IdentityError(UNREADABLE, 409)
    pubkey = doc.get("pubkey")
    if doc["state"] != "deleted":
        if not isinstance(pubkey, str) or not _HEX64.fullmatch(pubkey):
            raise IdentityError(UNREADABLE, 409)
        try:
            npub = nostr_codec.npub_encode(bytes.fromhex(pubkey))
        except nostr_codec.CodecError:
            raise IdentityError(UNREADABLE, 409) from None
        doc = {**doc, "npub": npub}                       # 보이는 꼴은 정본에서 다시 만든다(손으로 고친 npub 을 믿지 않는다)
        root_id = doc.get("root_id")
        if not isinstance(root_id, str) or not _ROOT_ID.fullmatch(root_id):
            raise IdentityError(UNREADABLE, 409)
    else:
        doc = {**doc, "pubkey": None, "npub": None}
    ksb = doc.get("key_security")
    return {**doc, "history": _clean_history(doc.get("history")),
            "key_security": ksb if ksb in nostr_codec.KEY_SECURITY_VALUES else 0x02,
            "backup": doc.get("backup") if isinstance(doc.get("backup"), dict) else None}


def _read(subj: Subject) -> Optional[dict[str, Any]]:
    path = _record_path(subj)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):                         # 손으로 고치다 다른 인코딩(UTF-16 등)으로 저장한 기록도 "읽을 수 없음" 이다 — 500 이 아니다
        raise IdentityError(UNREADABLE, 409) from None
    try:
        doc = json.loads(text)
    except ValueError:
        raise IdentityError(UNREADABLE, 409) from None
    return _normalize(doc)


def _write(subj: Subject, doc: dict[str, Any]) -> None:
    """기록을 원자적으로 쓴다 — 디스크 오류는 고정 문장의 500 이다(목록 · 다리가 예외 하나로 통째 깨지지 않게, 경로를 싣지 않는다)."""
    path = _record_path(subj)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_io.write_json(path, doc)
    except OSError:
        raise IdentityError(UNSAVED, 500) from None


def _new_record(subj: Subject, pubkey: bytes, *, seq: int, by: str, key_security: int,
                history: list[dict[str, Any]], state: str = "active") -> dict[str, Any]:
    return {"schema": SCHEMA, "subject": {"kind": subj.kind, "id": subj.id}, "state": state,
            "pubkey": pubkey.hex(), "npub": nostr_codec.npub_encode(pubkey), "seq": seq,
            "root_id": _current_root_id(), "created_at": _now(), "created_by": by if by in CREATED_BY else "lazy",
            "key_security": key_security if key_security in nostr_codec.KEY_SECURITY_VALUES else 0x02,
            "backup": None, "history": history[-HISTORY_MAX:], "relays": []}


def _retired(rec: dict[str, Any], reason: str) -> dict[str, Any]:
    return {"pubkey": rec.get("pubkey"), "npub": rec.get("npub"), "created_at": rec.get("created_at"),
            "retired_at": _now(), "reason": reason}


# ── 상태 · 보이는 꼴 ───────────────────────────────────────────────────

def _live_state(subj: Subject, rec: Optional[dict[str, Any]], *, check: bool) -> str:
    """기록(+ `check` 면 키링)에서 상태 여덟 가운데 하나. 키링 확인은 그 칸을 읽어 공개 키를 다시 계산한다(값은 이 함수 밖으로 나가지 않는다)."""
    if rec is None:
        return "none"
    if rec["state"] == "deleted":
        return "deleted"
    if rec["state"] == "orphaned" or not _exists(subj):
        return "orphaned"
    if rec.get("root_id") != _current_root_id():
        return "moved"
    if not check:
        return "ready"
    try:
        _load_secret(subj, rec)
    except app_secrets.SecureStorageUnavailable:
        return "unavailable"
    except TimeoutError:
        raise IdentityError(BUSY, 503) from None
    except IdentityError as exc:
        return "key_missing" if str(exc) == KEY_MISSING else "mismatch"
    return "ready"


def _view(subj: Subject, rec: Optional[dict[str, Any]], state: str, *, store: Any = _UNSET) -> dict[str, Any]:
    """API · CLI · 화면이 보는 꼴 — 비밀이 없다."""
    keyed = rec is not None and state not in ("none", "deleted") and bool(rec.get("pubkey"))
    backup = rec.get("backup") if rec else None
    return {
        "kind": subj.kind,
        "id": subj.id,
        "state": state,
        "npub": rec["npub"] if keyed else None,
        "pubkey": rec["pubkey"] if keyed else None,
        "seq": rec.get("seq") if rec else None,
        "created_at": rec.get("created_at") if rec else None,
        "created_by": rec.get("created_by") if rec else None,
        "backup": {"at": backup.get("at"), "log_n": backup.get("log_n")} if isinstance(backup, dict) else None,
        "history": [dict(item) for item in (rec.get("history") or [])] if rec else [],
        "agent_exists": _exists(subj),
        "store": app_secrets.backend_name() if store is _UNSET else store,
    }


def _load_secret(subj: Subject, rec: dict[str, Any]) -> bytes:
    """키링의 비밀 열쇠를 읽어 기록의 공개 키와 맞댄다 — 이 모듈 안에서만 쓴다(공개 함수가 nsec 를 돌려주지 않는다)."""
    if rec.get("root_id") != _current_root_id():
        raise IdentityError(KEY_MOVED, 409)
    value = app_secrets.get(subj.scope, APP, subj.field(rec["seq"]))
    if value is None:
        raise IdentityError(KEY_MISSING, 409)
    try:
        secret = nostr_codec.nsec_decode(value)
        matches = nostr_codec.public_key_hex(secret) == rec.get("pubkey")
    except nostr_codec.CodecError:
        matches, secret = False, b""
    if not matches:
        raise IdentityError(KEY_MISMATCH, 409)
    return secret


def _audit(kind: str, verb: str, subj: Subject, rec: Optional[dict[str, Any]]) -> None:
    from backend import audit

    audit.record(kind, f"Nostr identity {verb}: {subj.kind}/{subj.id}",
                 detail={"subject": {"kind": subj.kind, "id": subj.id},
                         "npub": (rec or {}).get("npub"), "seq": (rec or {}).get("seq")})


def _locked(subj: Subject):
    return app_secrets.lock(subj.scope, timeout=LOCK_TIMEOUT)


# ── 읽기 · 처음 필요할 때 만들기 ─────────────────────────────────────────

def status(subj: Subject, *, check: bool = True) -> dict[str, Any]:
    """지금 상태 — 만들지 않는다."""
    rec = _read(subj)
    return _view(subj, rec, _live_state(subj, rec, check=check))


def _create_locked(subj: Subject, prev: Optional[dict[str, Any]], *, by: str) -> dict[str, Any]:
    secret = nostr_codec.new_secret()
    pubkey = nostr_codec.public_key(secret)
    seq = int(prev["seq"]) + 1 if prev else 1
    # 키링 칸을 먼저 — 끊기면 칸만 남고(기록이 없으니 아무도 그 npub 을 모른다) 다음 만들기가 같은 이름의 칸을 덮는다
    app_secrets.put(subj.scope, APP, subj.field(seq), nostr_codec.nsec_encode(secret))
    rec = _new_record(subj, pubkey, seq=seq, by=by, key_security=0x01, history=list((prev or {}).get("history") or []))
    _write(subj, rec)
    return rec


def ensure(subj: Subject, *, check: bool = True, by: str = "lazy", recreate: bool = False) -> dict[str, Any]:
    """npub 이 필요한 자리의 한 문 — 기록이 없으면 그 자리에서 만든다(lazy). 사람이 지운 신원은 `recreate`(사람의 앞당겨 만들기)일 때만 새로 만든다.
    키링을 쓸 수 없으면 만들지 않고 상태 `unavailable` 을 돌려준다(예외 없음). 기록이 있는 신원은 바꾸지 않는다. 잠금을 제때 못 잡으면 503 의
    `IdentityError`."""
    def keep(rec: Optional[dict[str, Any]]) -> bool:
        return rec is not None and not (recreate and rec["state"] == "deleted")

    rec = _read(subj)
    if keep(rec) or not _exists(subj):
        return _view(subj, rec, _live_state(subj, rec, check=check))
    if not app_secrets.available():
        return _view(subj, rec, "unavailable", store=None)      # 잠금 · 열쇠 뽑기 전에 — 키링 없는 PC 에서 부를 때마다 헛일하지 않는다
    created = None
    try:
        with _locked(subj):
            rec = _read(subj)
            if keep(rec):
                return _view(subj, rec, _live_state(subj, rec, check=check))
            created = _create_locked(subj, rec, by=by)
    except app_secrets.SecureStorageUnavailable:
        return _view(subj, rec, "unavailable")
    except TimeoutError:
        raise IdentityError(BUSY, 503) from None
    _audit("identity.create", "created", subj, created)
    return _view(subj, created, "ready")


def create(subj: Subject) -> dict[str, Any]:
    """앞당겨 만들기(사람이 누른다) — 이미 있으면 409, 키링을 쓸 수 없으면 503."""
    rec = _read(subj)
    if rec is not None and rec["state"] != "deleted":
        raise IdentityError(ALREADY, 409)
    view = ensure(subj, check=False, by="session", recreate=True)
    if view["state"] == "unavailable":
        raise IdentityError(UNAVAILABLE, 503)
    return view


def _current_subjects() -> list[Subject]:
    from backend import roster

    out: list[Subject] = []
    seen: set[str] = set()
    for doc in roster.list_agents():
        aid = doc.get("id") if isinstance(doc, dict) else None
        if isinstance(aid, str) and _ROSTER_ID.fullmatch(aid) and aid not in seen:
            seen.add(aid)
            out.append(Subject("roster", aid))
    out += [Subject("platform", name) for name in design_assistant.current().subjects()]
    return out


def _item_failure(exc: IdentityError) -> str:
    """일괄 작업은 개별 신원과 키 저장소의 정해진 사유만 응답에 싣는다."""
    return api_errors.known_detail(exc, NOT_FOUND, NO_IDENTITY, ALREADY, UNAVAILABLE, BUSY, UNREADABLE, UNSAVED,
                                   KEY_MISSING, KEY_MISMATCH, KEY_MOVED, fallback="Nabla couldn't update this identity.")


def create_missing() -> dict[str, Any]:
    """신원 없는 대상 전부를 앞당겨 만든다 — 대상마다 `created` · `failed`(까닭). 키링을 쓸 수 없으면 아무것도 하지 않고 503."""
    if not app_secrets.available():
        raise IdentityError(UNAVAILABLE, 503)
    results = []
    for subj in _current_subjects():
        try:
            rec = _read(subj)
            if rec is not None and rec["state"] != "deleted":
                continue
            view = ensure(subj, check=False, by="session", recreate=True)
        except IdentityError as exc:
            results.append({"kind": subj.kind, "id": subj.id, "result": "failed", "reason": _item_failure(exc)})
            continue
        ok = view["state"] == "ready"
        results.append({"kind": subj.kind, "id": subj.id, "result": "created" if ok else "failed",
                        "reason": None if ok else UNAVAILABLE, "npub": view["npub"]})
    return {"results": results}


def list_all() -> dict[str, Any]:
    """이 설치의 모든 대상과 기록(신원 없는 대상 · 지워진 에이전트의 기록 포함) — 만들지 않고 키링을 열지 않는다."""
    store = app_secrets.backend_name()
    rows: list[dict[str, Any]] = []
    known: set[tuple[str, str]] = set()
    for subj in _current_subjects():
        known.add((subj.kind, subj.id))
        rows.append(_list_row(subj, store))
    base = _root() / "config" / DIRNAME / "roster"
    if base.is_dir():
        for path in sorted(base.glob("*.json")):
            aid = path.stem
            if ("roster", aid) in known or not _ROSTER_ID.fullmatch(aid):
                continue
            rows.append(_list_row(Subject("roster", aid), store))
    return {"available": store is not None, "store": store, "identities": rows}


def _list_row(subj: Subject, store: Any) -> dict[str, Any]:
    try:
        rec = _read(subj)
    except IdentityError:
        view = _view(subj, None, "none", store=store)
        view["state"], view["error"] = "unreadable", UNREADABLE
        return view
    return _view(subj, rec, _live_state(subj, rec, check=False), store=store)


def profile_view(agent_id: str) -> dict[str, Any]:
    """에이전트 프로필의 `identity` 칸 — 기록만 읽는다(만들지 않고 키링을 열지 않는다). 기록의 상태 셋 또는 `none`."""
    if not isinstance(agent_id, str) or not _ROSTER_ID.fullmatch(agent_id):
        return {"state": "none", "npub": None, "pubkey": None}
    try:
        rec = _read(Subject("roster", agent_id))
    except IdentityError:
        rec = None
    if rec is None:
        return {"state": "none", "npub": None, "pubkey": None}
    keyed = rec["state"] != "deleted"
    return {"state": rec["state"], "npub": rec["npub"] if keyed else None, "pubkey": rec["pubkey"] if keyed else None}


# ── 사람이 하는 쓰기(브라우저 세션 — 문은 `nostr_identity_api`) ──────────────

def _confirm(subj: Subject, confirm: Any) -> None:
    if confirm != subj.id:
        raise IdentityError(CONFIRM, 400)


def _check_passphrase(passphrase: Any) -> None:
    if not isinstance(passphrase, str) or len(passphrase.strip()) < PASSPHRASE_MIN:
        raise IdentityError(SHORT_PASSPHRASE, 400)


def _check_log_n(log_n: Any) -> int:
    if log_n is None:
        return DEFAULT_LOG_N
    if type(log_n) is not int or log_n not in LOG_N_CHOICES:
        raise IdentityError(BAD_LOG_N, 400)
    return log_n


def _require_record(subj: Subject) -> dict[str, Any]:
    rec = _read(subj)
    if rec is None or rec["state"] == "deleted":
        raise IdentityError(NO_IDENTITY, 404)
    return rec


def rotate(subj: Subject, *, confirm: Any) -> dict[str, Any]:
    """새 열쇠 쌍으로 바꾼다 — 옛 npub 은 이력에 남고 옛 칸은 지운다. 표준 열쇠 이주가 없어 바깥에서는 새 신원이다(PRD §6.5)."""
    _confirm(subj, confirm)
    try:
        with _locked(subj):
            rec = _require_record(subj)
            live = _live_state(subj, rec, check=True)
            if live == "unavailable":
                raise app_secrets.SecureStorageUnavailable()
            reason = "replaced_missing" if live in ("key_missing", "mismatch") else "rotated"
            secret = nostr_codec.new_secret()
            pubkey = nostr_codec.public_key(secret)
            seq = int(rec["seq"]) + 1
            app_secrets.put(subj.scope, APP, subj.field(seq), nostr_codec.nsec_encode(secret))
            state = "active" if _exists(subj) else "orphaned"
            fresh = _new_record(subj, pubkey, seq=seq, by="session", key_security=0x01,
                                history=list(rec.get("history") or []) + [_retired(rec, reason)], state=state)
            _write(subj, fresh)
            try:
                app_secrets.delete(subj.scope, APP, subj.field(int(rec["seq"])))
            except app_secrets.SecureStorageUnavailable:
                _log.warning("an old Nostr key slot could not be removed after rotation; the index still lists it")
    except app_secrets.SecureStorageUnavailable:
        raise IdentityError(UNAVAILABLE, 503) from None
    except TimeoutError:
        raise IdentityError(BUSY, 503) from None
    _audit("identity.rotate", "replaced", subj, fresh)
    return _view(subj, fresh, "ready" if state == "active" else "orphaned")


def export_backup(subj: Subject, passphrase: Any, *, log_n: Any = None) -> dict[str, Any]:
    """그 신원의 NIP-49 암호 백업(`ncryptsec`) — 날 nsec 는 나가지 않는다. 기록에 백업 시각과 LOG_N 을 남긴다."""
    _check_passphrase(passphrase)
    strength = _check_log_n(log_n)
    try:
        with _locked(subj):
            rec = _require_record(subj)
            text = nostr_codec.encrypt_secret(_load_secret(subj, rec), passphrase, log_n=strength,
                                              key_security=rec.get("key_security", 0x02))
            rec = {**rec, "backup": {"at": _now(), "format": "ncryptsec", "log_n": strength}}
            _write(subj, rec)
    except app_secrets.SecureStorageUnavailable:
        raise IdentityError(UNAVAILABLE, 503) from None
    except TimeoutError:
        raise IdentityError(BUSY, 503) from None
    _audit("identity.export", "backed up", subj, rec)
    return {"format": "ncryptsec", "kind": subj.kind, "id": subj.id, "npub": rec["npub"], "ncryptsec": text, "log_n": strength}


def export_all(passphrase: Any, *, log_n: Any = None) -> dict[str, Any]:
    """모든 신원을 한 파일로 — 열쇠마다 salt · nonce 가 다른 `ncryptsec` 이다. 꺼낼 수 없는 신원은 `skipped` 에 까닭과 함께."""
    _check_passphrase(passphrase)
    strength = _check_log_n(log_n)
    identities, skipped, candidates = [], [], []
    subjects = _current_subjects()
    known = {(s.kind, s.id) for s in subjects}
    base = _root() / "config" / DIRNAME / "roster"
    if base.is_dir():
        subjects += [Subject("roster", p.stem) for p in sorted(base.glob("*.json"))
                     if _ROSTER_ID.fullmatch(p.stem) and ("roster", p.stem) not in known]
    for subj in subjects:
        try:
            rec = _read(subj)
        except IdentityError as exc:
            skipped.append({"kind": subj.kind, "id": subj.id, "reason": _item_failure(exc)})
            continue
        if rec is not None and rec["state"] != "deleted":
            candidates.append(subj)
    # 되살리기가 한 번에 들이는 수와 같은 상한 — 넘으면 열쇠를 하나도 꺼내기 전에 거절한다(되살릴 수 없는 파일을 만들지 않게, 말없이 자르지 않게)
    if len(candidates) > BACKUP_MAX_ITEMS:
        raise IdentityError(TOO_MANY, 400)
    for subj in candidates:
        try:
            item = export_backup(subj, passphrase, log_n=strength)
        except IdentityError as exc:
            skipped.append({"kind": subj.kind, "id": subj.id, "reason": _item_failure(exc)})
            continue
        identities.append({"subject": {"kind": subj.kind, "id": subj.id}, "npub": item["npub"], "ncryptsec": item["ncryptsec"]})
    return {"format": BACKUP_FORMAT, "created_at": _now(), "log_n": strength, "identities": identities, "skipped": skipped}


def _backup_items(backup: Any, kind: Any, subject_id: Any) -> list[tuple[Subject, Any, Any]]:
    if isinstance(backup, str):
        if nostr_codec.looks_secret(backup):
            raise IdentityError(RAW_SECRET, 400)
        return [(subject(kind, subject_id), backup.strip(), None)]
    if not isinstance(backup, dict) or backup.get("format") != BACKUP_FORMAT or not isinstance(backup.get("identities"), list):
        raise IdentityError(BAD_BACKUP_FILE, 400)
    if len(backup["identities"]) > BACKUP_MAX_ITEMS:
        raise IdentityError(TOO_MANY, 400)                      # 하나도 들이기 전에 — 말없이 앞부분만 들이지 않는다
    items = []
    for entry in backup["identities"]:
        who = entry.get("subject") if isinstance(entry, dict) else None
        if not isinstance(who, dict):
            raise IdentityError(BAD_BACKUP_FILE, 400)
        if nostr_codec.looks_secret(entry.get("ncryptsec")):
            raise IdentityError(RAW_SECRET, 400)
        items.append((subject(who.get("kind"), who.get("id"), must_exist=False), entry.get("ncryptsec"), entry.get("npub")))
    return items


def restore(backup: Any, passphrase: Any, *, kind: Any = None, subject_id: Any = None) -> dict[str, Any]:
    """NIP-49 백업(한 줄이면 `kind` · `subject_id` 가 대상, 모두 백업 파일이면 파일의 대상)을 되살린다. 기록이 있으면 그 공개 키와 같아야 하고
    (아니면 다른 에이전트의 백업), 기록이 없으면 그 공개 키로 기록을 만든다. 날 nsec 는 받지 않는다. 한 줄짜리가 안 되면 그 까닭의 400(키링 · 잠금은
    503)이고, 모두 백업 파일은 줄마다 `restored` · `imported` · `failed`(까닭)다."""
    if not isinstance(passphrase, str) or not passphrase:
        raise IdentityError(nostr_codec.BAD_PASSPHRASE, 400)
    if not app_secrets.available():
        raise IdentityError(UNAVAILABLE, 503)
    results = [_restore_one(subj, text, claimed, passphrase) for subj, text, claimed in _backup_items(backup, kind, subject_id)]
    if isinstance(backup, str) and results[0]["result"] == "failed":
        # 한 에이전트의 백업(한 줄)은 되거나 안 되거나다 — 안 되면 그 까닭의 거절(틀린 암호 · 다른 에이전트의 백업)이고 상태는 그대로다
        reason = results[0]["reason"]
        raise IdentityError(reason, 503 if reason in (UNAVAILABLE, BUSY) else 400)
    return {"results": results}


def _restore_lock():
    """설치 전체의 되살리기 잠금 — "그 공개 키가 다른 대상에 없다" 는 판정(`_held_elsewhere`)과 기록 쓰기를 한 덩어리로 묶는다. 대상마다의 잠금만으로는
    서로 다른 두 대상에 같은 백업을 동시에 되살릴 때 둘 다 판정을 지난다. 들여오는 열쇠는 되살리기에서만 오므로(만들기 · 바꾸기는 새로 뽑는다) 이 문만
    잡는다. 늘 대상 잠금보다 먼저 잡는다(같은 순서 — 서로 기다리지 않는다)."""
    from backend import filelock

    path = _root() / "config" / DIRNAME / ".restore.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    return filelock.exclusive(path, timeout=LOCK_TIMEOUT)


def _held_elsewhere(subj: Subject, pubkey_hex: str) -> bool:
    """이 설치의 다른 대상이 그 공개 키를 쥐고 있는가(지운 기록은 빼고). 한 줄짜리 백업에는 주인이 적혀 있지 않아, 신원 없는 에이전트에 다른 에이전트의
    백업을 되살리면 두 에이전트가 한 열쇠를 나눠 갖게 된다 — 그 길을 막는다. 읽을 수 없는 기록은 건너뛴다(그 기록의 문제는 그 대상의 읽기가 말한다)."""
    base = _root() / "config" / DIRNAME
    for kind in KINDS:
        folder = base / kind
        if not folder.is_dir():
            continue
        for path in folder.glob("*.json"):
            if (kind, path.stem) == (subj.kind, subj.id):
                continue
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(doc, dict) and doc.get("state") != "deleted" and doc.get("pubkey") == pubkey_hex:
                return True
    return False


def _worse_key_security(held: Any, imported: Any) -> int:
    """같은 열쇠에 대한 두 NIP-49 열쇠 보안 바이트(지금 기록 · 들여온 백업)를 합친다 — 더 나쁜 쪽이다(`0x00` > `0x02` > `0x01`, 모르는 값은 `0x02`).
    위험하게 다뤄진 적이 있다(`0x00`)는 앎은 어느 쪽에서 왔든 남고, 기록하지 않는다(`0x02`)도 깨끗하다(`0x01`)로 올리지 않는다(PRD §6.4)."""
    pair = [value if value in nostr_codec.KEY_SECURITY_VALUES else 0x02 for value in (held, imported)]
    return 0x00 if 0x00 in pair else 0x02 if 0x02 in pair else 0x01


def _restore_one(subj: Subject, text: Any, claimed: Any, passphrase: str) -> dict[str, Any]:
    def failed(reason: str) -> dict[str, Any]:
        return {"kind": subj.kind, "id": subj.id, "result": "failed", "reason": reason}

    try:
        secret, key_security = nostr_codec.decrypt_secret(text, passphrase)    # 무거운 scrypt 는 잠금 밖에서
    except nostr_codec.CodecError as exc:
        return failed(api_errors.known_detail(exc, nostr_codec.BAD_PASSPHRASE, nostr_codec.TOO_STRONG, fallback=nostr_codec.BAD_BACKUP))
    pubkey = nostr_codec.public_key(secret)
    if claimed is not None:
        try:
            if nostr_codec.npub_decode(claimed) != pubkey:
                return failed(WRONG_AGENT)
        except nostr_codec.CodecError:
            return failed(BAD_BACKUP_FILE)
    try:
        with _restore_lock(), _locked(subj):
            rec = _read(subj)
            state = "active" if _exists(subj) else "orphaned"
            if _held_elsewhere(subj, pubkey.hex()):
                return failed(WRONG_AGENT)
            if rec is not None and rec["state"] != "deleted":
                if rec["pubkey"] != pubkey.hex():
                    return failed(WRONG_AGENT)
                app_secrets.put(subj.scope, APP, subj.field(int(rec["seq"])), nostr_codec.nsec_encode(secret))
                rec = {**rec, "root_id": _current_root_id(), "state": state,
                       "key_security": _worse_key_security(rec.get("key_security"), key_security)}
                outcome = "restored"
            else:
                seq = int(rec["seq"]) + 1 if rec else 1
                app_secrets.put(subj.scope, APP, subj.field(seq), nostr_codec.nsec_encode(secret))
                rec = _new_record(subj, pubkey, seq=seq, by="restore", key_security=key_security,
                                  history=list((rec or {}).get("history") or []), state=state)
                outcome = "imported"
            _write(subj, rec)
    except app_secrets.SecureStorageUnavailable:
        return failed(UNAVAILABLE)
    except TimeoutError:
        return failed(BUSY)
    except IdentityError as exc:
        return failed(_item_failure(exc))
    except OSError:
        return failed(UNSAVED)
    _audit("identity.restore", outcome, subj, rec)
    return {"kind": subj.kind, "id": subj.id, "result": outcome, "npub": rec["npub"]}


def relink(subj: Subject) -> dict[str, Any]:
    """데이터 뿌리를 옮긴 뒤 — 기록의 옛 `root_id` 칸을 읽어 공개 키가 맞으면 지금 뿌리의 칸에 쓴다. 옛 칸은 지우지 않는다(복사한 뿌리일 수 있다)."""
    try:
        with _locked(subj):
            rec = _require_record(subj)
            if rec.get("root_id") == _current_root_id():
                raise IdentityError(NOT_MOVED, 409)
            value = app_secrets.get_at_root_id(rec["root_id"], subj.scope, APP, subj.field(int(rec["seq"])))
            if value is None:
                raise IdentityError(OLD_KEY_GONE, 409)
            try:
                matches = nostr_codec.public_key_hex(nostr_codec.nsec_decode(value)) == rec["pubkey"]
            except nostr_codec.CodecError:
                matches = False
            if not matches:
                raise IdentityError(KEY_MISMATCH, 409)
            app_secrets.put(subj.scope, APP, subj.field(int(rec["seq"])), value)
            rec = {**rec, "root_id": _current_root_id()}
            _write(subj, rec)
    except app_secrets.SecureStorageUnavailable:
        raise IdentityError(UNAVAILABLE, 503) from None
    except TimeoutError:
        raise IdentityError(BUSY, 503) from None
    _audit("identity.relink", "reconnected", subj, rec)
    return status(subj)


def adopt(subj: Subject) -> dict[str, Any]:
    """같은 id 로 다시 들인 에이전트가 앞의 신원을 다시 쓴다(`Use the previous identity`) — `orphaned` → `active`."""
    try:
        with _locked(subj):
            rec = _read(subj)
            if rec is None or rec["state"] != "orphaned":
                raise IdentityError(NOT_ORPHANED, 409)
            if not _exists(subj):
                raise IdentityError(NOT_FOUND, 404)
            rec = {key: value for key, value in rec.items() if key != "orphaned_at"}
            rec["state"] = "active"
            _write(subj, rec)
    except TimeoutError:
        raise IdentityError(BUSY, 503) from None
    _audit("identity.adopt", "reused", subj, rec)
    return status(subj)


def delete(subj: Subject, *, confirm: Any) -> dict[str, Any]:
    """그 신원의 키링 칸을 모두 지우고 기록을 `deleted` 로(공개 이력만 남는다). 되살리려면 백업이 있어야 한다."""
    _confirm(subj, confirm)
    try:
        with _locked(subj):
            rec = _require_record(subj)
            for name in app_secrets.fields(subj.scope, APP):
                if name.startswith(subj.prefix + "."):
                    app_secrets.delete(subj.scope, APP, name)
            gone = {**rec, "state": "deleted", "pubkey": None, "npub": None, "backup": None,
                    "history": (list(rec.get("history") or []) + [_retired(rec, "deleted")])[-HISTORY_MAX:]}
            gone.pop("orphaned_at", None)
            _write(subj, gone)
    except app_secrets.SecureStorageUnavailable:
        raise IdentityError(UNAVAILABLE, 503) from None
    except TimeoutError:
        raise IdentityError(BUSY, 503) from None
    _audit("identity.delete", "deleted", subj, rec)
    return _view(subj, _normalize(gone), "deleted")


def orphan(agent_id: Any) -> None:
    """로스터 편이 지워진 뒤 — 그 신원의 기록을 `orphaned` 로 적는다. nsec 는 지우지 않는다(모델 · 끝점 지우기가 로스터 편을 확인 창 없이
    같이 지우므로, 그 길에서 서명 열쇠가 조용히 사라지지 않게). 어떤 실패도 지우기를 막지 않는다 — 실패하면 경고만 남기고, 기록이 `active`
    로 남아도 에이전트가 없으면 상태는 `orphaned` 로 읽힌다(`_live_state`)."""
    if not isinstance(agent_id, str) or not _ROSTER_ID.fullmatch(agent_id):
        return
    subj = Subject("roster", agent_id)
    try:
        with _locked(subj):
            rec = _read(subj)
            if rec is None or rec["state"] != "active":
                return
            rec = {**rec, "state": "orphaned", "orphaned_at": _now()}
            _write(subj, rec)
    except Exception:  # noqa: BLE001 — 에이전트 지우기는 이것 때문에 실패하지 않는다
        _log.warning("an agent's Nostr identity record could not be marked orphaned")
        return
    _audit("identity.orphan", "kept after the agent was removed", subj, rec)

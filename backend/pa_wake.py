"""개인 에이전트 깨우기(D497 · D499) — 깨우는 길 · 사건 · 구독 · 사람이 등록한 webhook · 호스트 허락 · 비밀의 정본(저장과 판정).

보내기(대기열 · 상한 · 재시도 · 멈춤 · 쓸기)는 `pa_wake_delivery`, HTTP 한 길(주소 규칙 · 서명 · POST)은 `pa_wake_http`, 라우트는 `pa_wake_api` 다. 결정은 D497(길 셋 · 전달 한 길)과 D499(OQ-W27 ~ OQ-W33 — 소유자 승인 2026-10-23).

- **깨우기는 신호다.** 그 개인 에이전트(PA)의 읽기 피드 — `get_updates` 와 같은 함수(`reports.collect_updates`) — 에 새 항목이 생길 때만 사건이 생긴다. 무엇이 그 PA 를
  깨울 수 있는지(범위 · 능력 · 가림)는 그 읽기 길이 이미 정한 그대로이고 깨우기가 새 읽기 길을 만들지 않는다. 본문은 id · 닫힌 어휘 · 시각뿐이다 — 글 · 제목 · 이름 ·
  경로 · 주소가 없다. 그 연결이 스스로 일으킨 변화(자기가 낸 실행 요청)는 그 연결을 깨우지 않는다. 받은 깨우기는 권한이 아니다.
- **채널에서 불린 말(D911)도 깨운다.** 주인이 그 PA 를 `@` 로 부른 말은 `get_updates` 가 아니라 `check_inbox` 에 온다 - 사건은 `message.created` 이고 `channel_id` 가 차 있다.
- **길은 연결마다 하나(§5).** 살아 있는 MCP Events 구독이 있으면 `mcp_events`, 아니면 사람이 등록해 켠 webhook(`webhook`), 아니면 보내지 않는다(`poll` — PA 자신의
  주기 확인). 쉬는 길(`Standby`)의 피드 위치는 머리로 따라와 길이 바뀌면 다음 사건부터 이어받는다.
- **저장.** 데이터 뿌리의 `config/pa-wake/state.json`(비공개 폴더 · 0600) 한 파일 — 등록(`webhooks`, 연결마다 하나) · 구독(`subscriptions`) · 호스트 허락(`hosts`) ·
  확인 캐시(`verified`) · 연결의 깨움 · 응답 시각(`activity`). 설계 §13 의 두 파일을 한 파일로 모았다 — 구독 · 호스트 허락이 한 잠금 · 한 쓰기로 같이 바뀐다. 비밀은 여기에 없다.
- **비밀(OQ-W27).** 데이터 뿌리 `.env` 의 소유 접두 `WAKE_` — `credentials.put(…, owned=True)`(알림 채널 D182 의 꼴). 이름은 id 에서 짓는다(`WAKE_<ID>_SECRET` · 회전 중의
  옛 것 `WAKE_<ID>_PREVIOUS`). 원문은 만들 때와 회전 때 한 번만 응답에 실리고 기록 · 감사 · 화면에는 `Set` 과 시각뿐이다. 이름의 쓰기 · 지우기는 모두 상태의 잠금 안이다 —
  구독 id 는 정체에서 다시 지어지므로 지운 기록의 이름은 상태를 쓴 뒤 · 잠금을 놓기 전에 지운다(놓은 뒤에 지우면 그 사이 같은 정체로 다시 맺은 구독의 새 비밀을 지운다).
- **구독(길 1, OQ-W28 · OQ-W29).** 그 연결의 열쇠로만(라우트), 능력 `events` 가 켜졌을 때만, 사람이 그 연결에 허락한 호스트로만 — 처음 보는 호스트는 `Forbidden`
  (`callback_host_not_approved`)이고 Inbox 에 허락 카드가 선다. 정체는 (주체 · 주소 · 사건 · 정규 JSON 의 인자)의 SHA-256 이고 같은 정체는 갱신이다. 새 구독은 서명된
  challenge 를 지나야 저장된다(`pa_wake_delivery`). 연결마다 20개, 만료 5분 ~ 24시간.
- **사람이 등록하는 webhook(길 2, OQ-W33).** 브라우저 세션만이 등록 · 회전 · 해지 · 시험 · 다시 켜기를 한다(라우트). 확인 challenge 는 없다 — 사람의 등록이 확인이다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Literal, Optional


from backend import atomic_io, audit, credentials, filelock, pa_wake_http as http, reports, storage, tasks
from backend import updates_cursor as cursors
from backend.optional_modules import lazy, present

# MCP 처리 코드는 공개판에 없다 — 처음 쓸 때 읽어 MCP 없는 설치에서도 이 모듈이 import 된다(backend/optional_modules.py, 2026-11-14 결정)
protocol = lazy("backend.mcp.events_protocol")
_rooms = lazy("backend.people_room_calls")        # 채널도 공개판에 없다
from backend import connection_capabilities as _groups  # noqa: E402 - 연결 능력 표는 코어다(D663)

_log = logging.getLogger("nabla.pa_wake")

SCHEMA = 1
STORE = credentials.STORE_NABLA
PREFIX = "WAKE_"
MODES = ("mcp_events", "webhook", "poll")
SUBSCRIPTIONS_PER_CONNECTION = 20
TTL_DEFAULT = timedelta(hours=24)
TTL_MIN = timedelta(minutes=5)
TTL_MAX = timedelta(hours=24)
TTL_MIN_MS = int(TTL_MIN.total_seconds() * 1000)
TTL_MAX_MS = int(TTL_MAX.total_seconds() * 1000)
PURGE_AFTER = timedelta(days=1)                   # 만료 뒤 하루가 더 지나면 기록과 비밀을 지운다
VERIFY_REUSE = timedelta(hours=24)                # 같은 (주체 · 주소)는 24시간 안에 지난 확인을 다시 하지 않는다
PREVIOUS_SECRET_SUBSCRIPTION = timedelta(minutes=10)
PREVIOUS_SECRET_WEBHOOK = timedelta(hours=24)
SUSPEND_AFTER_FAILURES = 5                        # 사건 다섯이 잇달아 실패하거나
SUSPEND_AFTER = timedelta(hours=1)                # 한 시간 동안 성공이 없으면 멈춘다(§9.5)
#: 깨우기 상한(OQ-W30) — 연결마다 10분에 30번(알림 채널 D182 의 창과 같은 수). 넘치면 쥐었다가 창이 열릴 때 목적지마다 가장 새 사건 하나만 보낸다
WAKES_PER_WINDOW = 30
WINDOW = timedelta(minutes=10)
HOSTS_MAX = 20                                    # 연결마다 허락한 호스트 · 기다리는 호스트 각각
SUSPEND_REASONS = ("failures", "gone")
#: 상태 기록의 결과 분류 — 보내기의 분류(`pa_wake_http.ERRORS`)에 대기열 쪽의 사정을 더한 것
EXTRA_ERRORS = ("missing_secret", "not_visible", "rate_limited")

_ID_HEX = re.compile(r"[0-9a-f]{16}|[0-9a-f]{32}")
_SUB_ID = re.compile(r"sub_[0-9a-f]{32}")
_WEBHOOK_ID = re.compile(r"wh_[0-9a-f]{16}")
_WAKE_SECRET_NAME = re.compile(r"^WAKE_(?:[0-9A-F]{16}|[0-9A-F]{32})_(?:SECRET|PREVIOUS)$")
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?(?::[0-9]{1,5})?")
_warned = False


STATE_UNREADABLE = "config/pa-wake/state.json could not be read — fix or remove it"


class StateError(RuntimeError):
    """`config/pa-wake/state.json` 을 읽을 수 없다 — 쓰기는 거절하고(덮어써서 사람이 지은 등록을 잃지 않게) 보내기는 빈 상태로 본다."""


class Refused(Exception):
    """판정의 거절 — `status` 는 HTTP 상태, `code` 는 MCP Events 의 REST 꼴(`events_protocol.REST_CODES` 의 열쇠) 또는 사람 라우트의 짧은 꼬리표, `reason` 은 고정 분류.
    문장은 영어이고 요청의 값을 되비추지 않는다."""

    def __init__(self, status: int, code: str, message: str, *, reason: Optional[str] = None):
        super().__init__(message)
        self.detail = message
        self.status, self.code, self.reason = status, code, reason

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"detail": self.detail, "code": self.code}
        if self.reason:
            out["reason"] = self.reason
        return out


# ── 시각 · 이름 ───────────────────────────────────────────────────────
def utc_now() -> datetime:
    """벽시계 — 시험은 이 이름을 바꿔 시계를 고정한다."""
    return datetime.now(timezone.utc)


def stamp(moment: datetime) -> str:
    return reports.stamp(moment)


def parse(text: Any) -> Optional[datetime]:
    return reports.parse_stamp(text)


def canonical(value: Any) -> str:
    """정체와 비교에 쓰는 정규 JSON — 열쇠 정렬 · 빈칸 없음."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def principal_of(conn: Any) -> Optional[str]:
    """구독 · 등록의 주체 — 연결 id 와 그 연결의 `created_at`. 지웠다가 같은 id 로 다시 만든 연결은 옛 구독을 물려받지 않는다(D201 의 `connection_created_at` 과 같은 규칙)."""
    if not isinstance(conn, dict) or not isinstance(conn.get("id"), str):
        return None
    created = conn.get("created_at")
    return f"{conn['id']}|{created}" if isinstance(created, str) and created else None


def _auth_scope_key(auth: Optional[dict[str, Any]]) -> str:
    """구독 id · 확인 캐시에 넣는 자격 출처 구분자. 정적 연결 열쇠는 빈 문자열(기존 결정적 id 유지), OAuth 는 (issuer · subject · family_id)."""
    if isinstance(auth, dict) and auth.get("kind") == "oauth":
        issuer = auth.get("oauth_issuer") or ""
        subject = auth.get("oauth_subject") or ""
        family_id = auth.get("oauth_family_id") or ""
        return f"oauth\x1e{issuer}\x1e{subject}\x1e{family_id}"
    return ""


def _verified_key(principal: str, url: str, auth: Optional[dict[str, Any]] = None) -> str:
    scope_key = _auth_scope_key(auth)
    return _digest(principal, url, scope_key) if scope_key else _digest(principal, url)


def subscription_id(principal: str, url: str, name: str, arguments: dict, *,
                    auth: Optional[dict[str, Any]] = None) -> str:
    """구독의 정체 — `sub_` + (주체 · 주소 · 사건 · 정규 JSON 의 인자[· OAuth 자격 출처])의 SHA-256 앞 32자. 바깥에서 받는 값이 아니다."""
    scope_key = _auth_scope_key(auth)
    if scope_key:
        return "sub_" + _digest(principal, url, name, canonical(arguments), scope_key)[:32]
    return "sub_" + _digest(principal, url, name, canonical(arguments))[:32]


def event_id(name: str, principal: str, key: str, at: str) -> str:
    """사건의 id — 재시도와 재시작을 넘어 같은 사건은 같은 id 다(받는 쪽이 이것으로 거른다). `task.updated` 는 (이름 · 주체 · 항목 키 · 바뀐 시각),
    `message.created` 는 (이름 · 주체 · 메시지 id) — 같은 Task 가 다시 바뀌면 새 id 다."""
    parts = (name, principal, key, at) if name == protocol.TASK_UPDATED else (name, principal, key)
    return "evt_" + _digest(*parts)[:32]


def secret_names(record_id: str) -> tuple[str, str]:
    """기록 하나의 두 비밀 이름 — 지금 것과 회전 중의 옛 것. 정의에 적지 않고 id 에서 다시 짓는다(`credentials` 의 이름 규칙을 지나는 꼴)."""
    kind, _, tail = record_id.partition("_")
    if kind not in ("sub", "wh") or not _ID_HEX.fullmatch(tail):
        raise ValueError("not a wake record id")
    up = tail.upper()
    return f"{PREFIX}{up}_SECRET", f"{PREFIX}{up}_PREVIOUS"


def _secret_value(name: str) -> Optional[str]:
    value = (os.environ.get(name) or "").strip()
    return value if http.secret_shape_ok(value) else None


def _put_secret(name: str, value: str) -> None:
    credentials.put(STORE, name, value, owned=True)


def _drop_secrets(record_id: str) -> list[str]:
    """두 이름을 `.env` 와 서버 환경에서 지운다. 못 지운 이름을 돌려준다(이름은 비밀이 아니다)."""
    left = []
    for name in secret_names(record_id):
        try:
            credentials.drop(STORE, name, owned=True)
        except (OSError, ValueError):
            left.append(name)
    return left


def _referenced_secret_names(doc: dict[str, Any]) -> set[str]:
    keep: set[str] = set()
    for sub_id, sub in doc.get("subscriptions", {}).items():
        if not isinstance(sub_id, str) or not _SUB_ID.fullmatch(sub_id) or not isinstance(sub, dict):
            continue
        cur, prev = secret_names(sub_id)
        keep.add(cur)
        if sub.get("previous_until"):
            keep.add(prev)
    for hook in doc.get("webhooks", {}).values():
        if not isinstance(hook, dict) or not isinstance(hook.get("id"), str) or not _WEBHOOK_ID.fullmatch(hook["id"]):
            continue
        cur, prev = secret_names(hook["id"])
        keep.add(cur)
        if hook.get("previous_until"):
            keep.add(prev)
    return keep


def _stored_wake_secret_names() -> set[str]:
    names = {name for name in os.environ if _WAKE_SECRET_NAME.fullmatch(name)}
    env_path = credentials.store_path(STORE)
    if env_path.is_file():
        try:
            names.update(name for name in credentials._read(env_path) if _WAKE_SECRET_NAME.fullmatch(name))
        except (OSError, UnicodeDecodeError):
            pass
    return names


def _orphan_wake_secret_names(doc: dict[str, Any]) -> list[str]:
    return sorted(_stored_wake_secret_names() - _referenced_secret_names(doc))


def _drop_orphan_secrets_locked(doc: dict[str, Any]) -> list[str]:
    """잠금(`_exclusive`) 안에서 상태가 참조하지 않는 고아 `WAKE_*` 비밀 이름을 재시도 삭제한다."""
    left: list[str] = []
    for name in _orphan_wake_secret_names(doc):
        try:
            credentials.drop(STORE, name, owned=True)
        except (OSError, ValueError):
            left.append(name)
    return left


def cleanup_orphan_secrets() -> list[str]:
    """상태 파일이 모든 섹션 · 레코드까지 온전하게 검증됐을 때만 고아 `WAKE_*` 비밀 이름을 잠금 안에서 정리한다(일부라도 손상 · 누락 시 삭제를 보류한다)."""
    try:
        quick, complete = _read_state()
    except StateError:
        return []
    if not complete or not _orphan_wake_secret_names(quick):
        return []
    with _exclusive():
        try:
            doc, complete = _read_state()
        except StateError:
            return []
        if not complete:
            return []
        return _drop_orphan_secrets_locked(doc)


# ── 저장 ─────────────────────────────────────────────────────────────
_SECTIONS = ("webhooks", "subscriptions", "hosts", "verified", "activity")


def _reject_json_constant(constant: str) -> Any:
    raise ValueError(f"non-finite JSON constant: {constant}")


def _parse_finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number: {text}")
    return value


def folder() -> Path:
    return storage.root() / "config" / "pa-wake"


def state_path() -> Path:
    return folder() / "state.json"


def _empty() -> dict[str, Any]:
    return {"schema": SCHEMA, **{name: {} for name in _SECTIONS}}


def _read_state_raw() -> tuple[dict[str, Any], bool, Optional[dict[str, Any]]]:
    """상태 한 벌과 완전 검증 여부 · 원본 문서를 함께 돌려준다 — 없으면 `(_empty(), True, None)`, 못 읽으면 `StateError`.
    `complete` 는 모든 섹션(`_SECTIONS`)과 레코드가 손실 · 탈락 없이 온전하게 검증됐을 때만 `True` 다."""
    try:
        raw = json.loads(
            state_path().read_text(encoding="utf-8"),
            parse_constant=_reject_json_constant,
            parse_float=_parse_finite_float,
        )
    except FileNotFoundError:
        return _empty(), True, None
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        raise StateError(STATE_UNREADABLE) from None
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        raise StateError(STATE_UNREADABLE)
    doc = _empty()
    complete = set(raw.keys()) == {"schema", *_SECTIONS}
    for name in _SECTIONS:
        section = raw.get(name)
        if not isinstance(section, dict):
            complete = False
            continue
        cleaned = {key: value for key, value in section.items() if isinstance(key, str) and isinstance(value, (dict, str))}
        if len(cleaned) != len(section):
            complete = False
        if name in ("webhooks", "subscriptions", "hosts", "activity") and not all(isinstance(v, dict) for v in cleaned.values()):
            complete = False
        elif name == "verified" and not all(isinstance(v, str) for v in cleaned.values()):
            complete = False
        doc[name] = cleaned
    webhooks = {
        k: v for k, v in doc["webhooks"].items()
        if tasks.valid_connection_id(k) and isinstance(v, dict)
        and isinstance(v.get("id"), str) and _WEBHOOK_ID.fullmatch(v["id"])
    }
    if len(webhooks) != len(doc["webhooks"]):
        complete = False
    doc["webhooks"] = webhooks
    subscriptions = {
        k: v for k, v in doc["subscriptions"].items()
        if _SUB_ID.fullmatch(k) and isinstance(v, dict) and v.get("id") == k
    }
    if len(subscriptions) != len(doc["subscriptions"]):
        complete = False
    doc["subscriptions"] = subscriptions
    return doc, complete, raw


def _read_state() -> tuple[dict[str, Any], bool]:
    doc, complete, _ = _read_state_raw()
    return doc, complete


def load_state() -> dict[str, Any]:
    """상태 한 벌 — 없으면 빈 상태, 못 읽으면 `StateError`. 아는 꼴이 아닌 칸은 버린다(한 편 때문에 전체가 죽지 않는다)."""
    doc, _ = _read_state()
    return doc


def load_quiet() -> dict[str, Any]:
    """보내는 쪽의 읽기 — 못 읽는 상태는 빈 상태로 본다(로그는 고쳐질 때까지 한 번)."""
    global _warned
    try:
        doc = load_state()
    except StateError:
        if not _warned:
            _warned = True
            _log.warning("Personal agent wake settings could not be read; nothing is delivered until config/pa-wake/state.json is fixed")
        return _empty()
    _warned = False
    return doc


@contextmanager
def _exclusive() -> Iterator[None]:
    """깨우기의 잠금 하나 — 비공개 폴더(0700, Windows 는 이 계정만)를 준비하고 잡는다. 상태의 쓰기와 `WAKE_` 이름의 쓰기 · 지우기가 모두 이 안이다.
    `filelock` 은 다시 들어갈 수 없다 — 쥔 채로 이 잠금을 잡는 함수(`_locked` · `_note_pending` …)를 부르면 같은 스레드도 상한까지 기다리다 실패한다."""
    from backend.private_paths import private_directory

    private_directory(folder())
    with filelock.exclusive(folder() / "pa-wake.lock"):
        yield


@contextmanager
def _edit_checked() -> Iterator[tuple[dict[str, Any], bool]]:
    """`_exclusive()` 안에서 상태와 완전 검증 여부 `(doc, complete)` 를 함께 열어 수정 · 저장한다.
    일부 섹션 · 레코드가 손상돼 걸러진 상태(`complete=False`)에서는 수정하지 않은 손상 섹션과 탈락 레코드를 덮어쓰지 않고 보존한다."""
    doc, complete, raw = _read_state_raw()
    before = canonical(doc)
    before_sections = {name: canonical(doc[name]) for name in _SECTIONS}
    before_keys = {name: set(doc[name].keys()) for name in _SECTIONS}
    yield doc, complete
    if canonical(doc) != before:
        if complete or raw is None:
            to_write = doc
        else:
            to_write = dict(raw)
            to_write["schema"] = SCHEMA
            for name in _SECTIONS:
                if canonical(doc[name]) == before_sections[name]:
                    continue
                raw_section = raw.get(name)
                if isinstance(raw_section, dict):
                    preserved = {k: v for k, v in raw_section.items() if k not in doc[name] and k not in before_keys[name]}
                    to_write[name] = {**preserved, **doc[name]}
                else:
                    to_write[name] = doc[name]
        atomic_io.write_json(state_path(), to_write, mode=0o600)


@contextmanager
def _edit() -> Iterator[dict[str, Any]]:
    """읽고-고치고-쓰기 — `_exclusive()` 를 쥔 채로만 쓴다. 블록이 상태를 바꾸면 끝에서 쓴다(바꾸지 않으면 쓰지 않는다)."""
    with _edit_checked() as (doc, _):
        yield doc


@contextmanager
def _locked() -> Iterator[dict[str, Any]]:
    """읽고-고치고-쓰기 한 구역(`_exclusive` + `_edit`). 기록을 지우거나 옛 비밀을 거두는 쪽은 둘을 따로 쓴다 — `_edit` 블록이 상태를 쓴 뒤, 잠금을 놓기 전에
    그 이름을 지운다(모듈 머리말의 비밀)."""
    with _exclusive(), _edit() as doc:
        yield doc


def _audit(kind: str, summary: str, *, actor: Optional[dict[str, Any]] = None, connection: Optional[str] = None,
           **detail: Any) -> None:
    audit.record(kind, summary, actor=actor or {"type": "system", "id": "pa-wake"}, connection=connection,
                 detail={k: v for k, v in detail.items() if v is not None}, data_root=storage.root())


# ── 연결 ─────────────────────────────────────────────────────────────
def personal_connection(conn_id: Any) -> dict[str, Any]:
    """깨울 수 있는 연결 — 있고 · personal 이고 · 철회되지 않았고 · 만든 시각이 있다. 아니면 `Refused`(404 · 403 · 409)."""
    conn = tasks.get_connection(conn_id)
    if conn is None:
        raise Refused(404, "not_found", "Connection not found")
    if conn.get("revoked_at"):
        raise Refused(403, "forbidden", "This connection was revoked in Nabla")
    if conn.get("kind") != "personal":
        raise Refused(403, "forbidden", "Only personal-agent connections can be woken")
    if principal_of(conn) is None:
        raise Refused(409, "conflict", "The saved connection file has no creation time — save the connection again first")
    return conn


def _readable(conn: dict[str, Any]) -> bool:
    """그 연결이 읽기 피드(`get_updates`)를 읽을 수 있는가 — personal 이고 능력 `report` 가 켜졌다(`reports.reporting_connection` 과 같은 판정)."""
    return conn.get("kind") == "personal" and not conn.get("revoked_at") and _groups.capability_on(conn.get("can"), conn.get("kind"), "report")


def events_on(conn: Any) -> bool:
    """그 연결이 MCP Events 를 쓸 수 있는가(OQ-W29) — 능력 `events`(personal, 기본 꺼짐)가 켜졌고 읽기 피드를 읽을 수 있다."""
    return isinstance(conn, dict) and _readable(conn) and _groups.capability_on(conn.get("can"), conn.get("kind"), "events")


CredentialStatus = Literal["live", "absent", "indeterminate"]


def _static_key_status(conn_id: str) -> CredentialStatus:
    """정적 연결 열쇠 생존 3상태 — `"live"` | `"absent"` | `"indeterminate"`."""
    from backend import connection_keys

    try:
        return "live" if connection_keys.status(conn_id) is not None else "absent"
    except (OSError, ValueError, RecursionError):
        return "indeterminate"


def _oauth_grant_status(
    conn_id: str,
    *,
    family_id: Optional[str] = None,
    subject: Optional[str] = None,
    issuer: Optional[str] = None,
) -> CredentialStatus:
    """원격 MCP OAuth grant 생존 3상태 — OAuth 모듈이 없는 공개판이면 `"absent"`, 손상 · 읽기 불가면 `"indeterminate"`."""
    if not present("backend.mcp_oauth"):
        return "absent"
    from backend import mcp_oauth

    try:
        return mcp_oauth.connection_grant_status(conn_id, family_id=family_id, subject=subject, issuer=issuer)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return "indeterminate"


def _subscription_credential_status(conn_id: str, sub: dict[str, Any]) -> CredentialStatus:
    """구독 레코드를 만든 자격 출처의 생존 3상태.
    - `auth_kind == "oauth"`: 정확히 그 `(oauth_family_id, oauth_subject, oauth_issuer)` 가 살아 있어야 `"live"` (같은 연결의 정적 열쇠나 다른 OAuth family 로 대체 불가).
    - `auth_kind == "connection"` 또는 레거시(`auth_kind` 없음): 정적 연결 열쇠만 확인 (깨진 OAuth 상태 파일이 정적 열쇠 철회를 우회하지 못한다)."""
    auth_kind = sub.get("auth_kind")
    if auth_kind == "oauth":
        family_id = sub.get("oauth_family_id")
        subject = sub.get("oauth_subject")
        issuer = sub.get("oauth_issuer")
        if not isinstance(family_id, str) or not family_id or not isinstance(subject, str) or not subject:
            return "absent"
        if issuer is not None and not isinstance(issuer, str):
            return "absent"
        return _oauth_grant_status(conn_id, family_id=family_id, subject=subject, issuer=issuer)
    if auth_kind in (None, "connection"):
        return _static_key_status(conn_id)
    return "absent"


def _resolve_subscription_auth(conn_id: str, auth: Optional[dict[str, Any]]) -> dict[str, Any]:
    """구독 생성 · 갱신의 자격 출처를 정규화한다. HTTP 라우트는 명시 `auth` 를 넘기고, 직접 호출(`auth=None`)은 정적 열쇠 우선, 없으면 단일 OAuth family 로 묶는다."""
    if isinstance(auth, dict):
        if auth.get("kind") == "oauth":
            return {
                "kind": "oauth",
                "oauth_family_id": auth.get("oauth_family_id"),
                "oauth_subject": auth.get("oauth_subject"),
                "oauth_issuer": auth.get("oauth_issuer"),
            }
        return {"kind": "connection", "oauth_family_id": None, "oauth_subject": None, "oauth_issuer": None}
    if _static_key_status(conn_id) == "live":
        return {"kind": "connection", "oauth_family_id": None, "oauth_subject": None, "oauth_issuer": None}
    if present("backend.mcp_oauth"):
        from backend import mcp_oauth

        try:
            families = mcp_oauth.live_families(conn_id)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            families = ()
        if len(families) == 1:
            fid, subject, issuer = families[0]
            return {"kind": "oauth", "oauth_family_id": fid, "oauth_subject": subject, "oauth_issuer": issuer}
    return {"kind": "connection", "oauth_family_id": None, "oauth_subject": None, "oauth_issuer": None}


def _same_auth(sub: dict[str, Any], resolved: dict[str, Any]) -> bool:
    sub_kind = sub.get("auth_kind") or "connection"
    if sub_kind != resolved.get("kind"):
        return False
    if sub_kind == "oauth":
        return (sub.get("oauth_family_id") == resolved.get("oauth_family_id")
                and sub.get("oauth_subject") == resolved.get("oauth_subject")
                and sub.get("oauth_issuer") == resolved.get("oauth_issuer"))
    return True


def _authority(conn: dict[str, Any], *, auth: Optional[dict[str, Any]] = None) -> Optional[tuple[Any, ...]]:
    """구독 판정이 기댄 권한의 표지 — 연결의 생애 · 마지막 저장 · 철회 시각과 생성 자격의 표지(정적 열쇠 발급 시각 또는 OAuth family · 주체 · issuer).
    판정과 저장 사이에 연결을 저장했거나(`events` 를 껐다 다시 켠 것 포함) · 다시 만들었거나 · 열쇠나 OAuth family 가 철회/교체됐으면 달라진다.
    열쇠 회전(`rotated_at` 만 바뀐다)과 같은 OAuth family 안의 토큰 갱신은 바꾸지 않는다. 자격이 없거나 저장소를 읽지 못하면 None(닫힌 채 실패)."""
    from backend import connection_keys

    conn_id = conn.get("id")
    if not isinstance(conn_id, str) or not conn_id:
        return None
    resolved = _resolve_subscription_auth(conn_id, auth) if auth is None else auth
    kind = resolved.get("kind")
    if kind == "oauth":
        family_id = resolved.get("oauth_family_id")
        subject = resolved.get("oauth_subject")
        issuer = resolved.get("oauth_issuer")
        if not isinstance(family_id, str) or not family_id or not isinstance(subject, str) or not subject:
            return None
        if issuer is not None and not isinstance(issuer, str):
            return None
        if _oauth_grant_status(conn_id, family_id=family_id, subject=subject, issuer=issuer) != "live":
            return None
        return conn.get("created_at"), conn.get("updated_at"), conn.get("revoked_at"), "oauth", family_id, subject, issuer
    if kind == "connection":
        try:
            key = connection_keys.status(conn_id)
        except (OSError, ValueError, RecursionError):
            return None
        if not isinstance(key, dict):
            return None
        return conn.get("created_at"), conn.get("updated_at"), conn.get("revoked_at"), "connection", key.get("issued_at")
    return None


def event_types(conn: dict[str, Any]) -> list[dict[str, Any]]:
    """`events/list` — 그 연결이 읽을 수 있는 피드의 사건만. 오늘은 `report` 가 켜진 personal 연결에 둘 다."""
    return protocol.definitions() if _readable(conn) else []


# ── 피드 → 사건 ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class Event:
    """깨우기 사건 하나 — `data` 는 `payloadSchema` 를 지나는 id · 닫힌 어휘 · 시각뿐이다."""
    event_id: str
    name: str
    timestamp: str
    data: dict[str, Any]


@dataclass(frozen=True)
class Item:
    """피드의 항목 하나 — `event` 가 None 이면 깨울 것이 아니다(메아리 · 모르는 꼴). 위치는 그래도 그 뒤로 옮긴다."""
    key: str
    at: str
    event: Optional[Event]

    @property
    def order(self) -> tuple[str, int, str]:
        return cursors.order(self.at, self.key)


def _event_for(row: dict[str, Any], key: str, at: str, principal: str) -> Optional[Event]:
    """피드의 줄 하나 → 사건(아니면 None). 글은 싣지 않는다 — 메모의 글 · Task 의 결과 요약 · 이름은 이 함수가 읽지도 않는다."""
    kind = row.get("type")
    if kind in ("task", "run_request"):
        task = row.get("task") if isinstance(row.get("task"), dict) else {}
        task_id, status = task.get("task_id"), task.get("status")
        if not isinstance(task_id, str) or not re.fullmatch(r"task_[0-9a-f]{32}", task_id) or status not in protocol.TASK_STATUSES:
            return None
        if kind == "run_request" and status == "requested":
            return None                              # 그 연결이 스스로 낸 실행 요청 - 메아리를 막는다(그 결정 · 진행은 깨운다)
        name = protocol.TASK_UPDATED
        return Event(event_id(name, principal, key, at), name, at, {"task_id": task_id, "status": status, "updated_at": at})
    if kind == "note":
        report_id = row.get("report_id")
        if not isinstance(report_id, str) or not re.fullmatch(r"rpt_[0-9a-f]{32}", report_id):
            return None
        name = protocol.MESSAGE_CREATED
        return Event(event_id(name, principal, key, at), name, at,
                     {"message_id": key, "channel_id": None, "thread_id": report_id, "from": "person", "created_at": at})
    return None


def read_feed(conn_id: str, view: Optional[Callable[[str], Any]], *, now: datetime) -> tuple[Optional[str], list[Item], bool]:
    """그 연결의 읽기 피드 → (주체, 지난 초의 항목들, 지금 초의 항목이 있는가). 깨울 수 없는 연결(없음 · 철회 · personal 아님 · `report` 꺼짐 · PA 없음)이면 (None, [], False).

    도는 Task 를 먼저 run 에 맞춰 다시 적고(`refresh_live_tasks`, `view` 를 주면) 모은다. **지난 초의 항목만** 낸다 — 위치는 (시각, 키) 하나라서 같은 초에 뒤늦게 생기는
    항목을 놓치지 않으려면 그 초가 지난 뒤에 읽어야 한다(`reports.updates_page` 와 같은 규칙). 지금 초의 항목이 있으면 세 번째 값이 참이고 보내는 쪽이 곧 다시 쓴다."""
    conn = tasks.get_connection(conn_id)
    principal = principal_of(conn)
    if principal is None or not _readable(conn):
        return None, [], False
    agent = reports.agent_for_connection(conn_id)
    if agent is None:
        return None, [], False
    if view is not None:
        reports.refresh_live_tasks(agent, view)
    horizon = stamp(now)
    found = [Item(it["key"], it["at"], _event_for(it["row"], it["key"], it["at"], principal)) for it in reports.collect_updates(agent)]
    found += [Item(key, at, _called(key, at, channel, principal)) for key, at, channel in _calls(conn)]
    out = sorted((it for it in found if it.at < horizon), key=lambda it: it.order)
    return principal, out, len(out) < len(found)


def _calls(conn: dict[str, Any]) -> list[tuple[str, str, str]]:
    """주인이 채널에서 그 연결을 부르고 아직 건네지 않은 말의 `(키, 시각, 채널)`(D911). 글은 읽지 않는다. 메시지 도구가 꺼졌거나 채널이 없는 설치면 없다."""
    if not _groups.capability_on(conn.get("can"), conn.get("kind"), "messages") or not present("backend.people_room_calls"):
        return []
    return [(cursors.call_key(call["id"]), call["at"], call["channel"]) for call in _rooms.arrived(storage.root(), conn["id"])]


def _called(key: str, at: str, channel: str, principal: str) -> Event:
    name = protocol.MESSAGE_CREATED
    return Event(event_id(name, principal, key, at), name, at,
                 {"message_id": key.partition(":")[2], "channel_id": channel, "thread_id": None, "from": "person", "created_at": at})


def still_visible(conn_id: str, key: str, at: str) -> bool:
    """보내기 직전 — 그 항목이 같은 시각으로 아직 피드에 있는가. 없으면(다시 바뀌었거나 범위에서 빠졌다) 보내지 않는다."""
    conn = tasks.get_connection(conn_id)
    if conn is None or not _readable(conn):
        return False
    agent = reports.agent_for_connection(conn_id)
    if agent is None:
        return False
    return any(it["key"] == key and it["at"] == at for it in reports.collect_updates(agent)) or any(call[:2] == (key, at) for call in _calls(conn))


# ── 목적지 ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Destination:
    """보낼 곳 하나의 스냅숏 — `kind` 는 `subscription` · `webhook`. 위치(`position`)는 계획을 세운 때의 값이고 옮기는 것은 `advance` 다."""
    kind: str
    id: str
    connection: str
    principal: str
    url: str
    names: tuple[str, ...]
    arguments: dict[str, Any] = field(default_factory=dict)
    position: str = ""
    generation: Optional[str] = None
    auth_kind: Optional[str] = None
    oauth_family_id: Optional[str] = None
    oauth_subject: Optional[str] = None
    oauth_issuer: Optional[str] = None

    @property
    def target(self) -> http.Target:
        return http.check_public_url(self.url) if self.kind == "subscription" else http.check_registered_url(self.url)

    @property
    def subscription_id(self) -> Optional[str]:
        return self.id if self.kind == "subscription" else None

    def wants(self, event: Event) -> bool:
        """이 목적지가 그 사건을 받는가 — 사건 이름과 구독의 인자(`inputSchema` 의 거름)."""
        if event.name not in self.names:
            return False
        args = self.arguments or {}
        if event.name == protocol.TASK_UPDATED:
            if "task_id" in args and args["task_id"] != event.data.get("task_id"):
                return False
            if "statuses" in args and event.data.get("status") not in args["statuses"]:
                return False
        if event.name == protocol.MESSAGE_CREATED:
            for name in ("channel_id", "thread_id"):
                if name in args and args[name] != event.data.get(name):
                    return False
        return True


def _decode_position(text: Any) -> tuple[str, str]:
    try:
        return cursors.decode_cursor(text or None)
    except ValueError:
        return "", ""


def _after(position: str, item: Item) -> bool:
    at, key = _decode_position(position)
    return not key or item.order > cursors.order(at, key)


def _expired(sub: dict[str, Any], now: datetime) -> bool:
    expires = parse(sub.get("expires_at"))
    return expires is None or expires <= now


def _subscription_live(sub: dict[str, Any], now: datetime) -> bool:
    return not _expired(sub, now) and not sub.get("suspended")


def _webhook_live(hook: dict[str, Any]) -> bool:
    return hook.get("enabled") is True and not hook.get("suspended")


def _effective_generation(kind: str, rec: dict[str, Any]) -> str:
    """레코드의 결정적 비어 있지 않은 세대 식별자 — `generation` 이 없는 레거시(`origin/dev`) 구독에도 일관된 세대를 부여한다."""
    gen = rec.get("generation")
    if isinstance(gen, str) and gen:
        return gen
    prefix = "legacy" if kind == "subscription" else "webhook"
    return f"{prefix}:{rec.get('created_at') or ''}:{rec.get('principal') or ''}"


def _destination(kind: str, rec: dict[str, Any], connection: str) -> Destination:
    if kind == "subscription":
        return Destination(
            "subscription", rec["id"], connection, str(rec.get("principal") or ""), str(rec.get("url") or ""),
            (str(rec.get("name")),), dict(rec.get("arguments") or {}), str(rec.get("position") or ""),
            generation=_effective_generation("subscription", rec),
            auth_kind=rec.get("auth_kind") or "connection",
            oauth_family_id=rec.get("oauth_family_id"),
            oauth_subject=rec.get("oauth_subject"),
            oauth_issuer=rec.get("oauth_issuer"),
        )
    names = tuple(n for n in rec.get("events") or () if n in protocol.EVENT_NAMES)
    return Destination("webhook", rec["id"], connection, str(rec.get("principal") or ""), str(rec.get("url") or ""), names,
                       {}, str(rec.get("position") or ""), generation=_effective_generation("webhook", rec))


def _owned_by(rec: dict[str, Any], principal: Optional[str]) -> bool:
    return principal is not None and rec.get("principal") == principal


def mode_of(doc: dict[str, Any], conn_id: str, principal: Optional[str], now: datetime, *,
            deliverable_ids: Optional[set[str]] = None) -> str:
    """그 연결을 깨우는 길(§5) — 살아 있는(전달 가능한) 구독이 하나라도 있으면 `mcp_events`, 아니면 켠 webhook 이 있으면 `webhook`, 아니면 `poll`."""
    if principal is None:
        return "poll"
    if any(sub.get("connection") == conn_id and _owned_by(sub, principal) and _subscription_live(sub, now)
           and (deliverable_ids is None or sub.get("id") in deliverable_ids)
           for sub in doc["subscriptions"].values()):
        return "mcp_events"
    hook = doc["webhooks"].get(conn_id)
    return "webhook" if hook is not None and _owned_by(hook, principal) and _webhook_live(hook) else "poll"


def wake_targets() -> list[str]:
    """깨울 길이 하나라도 있는 연결 — 쓸기가 훑는다."""
    doc = load_quiet()
    ids = set(doc["webhooks"]) | {str(sub.get("connection")) for sub in doc["subscriptions"].values()}
    return sorted(conn_id for conn_id in ids if tasks.valid_connection_id(conn_id))


@dataclass
class Plan:
    """연결 하나의 쓸기 결과 — 길과 목적지마다 위치 뒤의 항목(순서대로). 항목의 `event` 가 그 목적지가 받을 사건이 아니면 None 으로 바꿔 둔다(위치만 옮긴다).
    `fresh` 는 지금 초의 항목이 있어 곧 다시 써야 한다는 뜻이다."""
    connection: str
    mode: str
    work: list[tuple[Destination, list[Item]]] = field(default_factory=list)
    fresh: bool = False


def _maintain(doc: dict[str, Any], conn_id: str, conn: Optional[dict[str, Any]], now: datetime) -> tuple[list[str], list[str]]:
    """그 연결의 구독 손질 — 만료 뒤 하루가 지났거나, 주체가 바뀌었거나(지우고 다시 만든 연결), 연결이 깨울 수 없게 됐거나, `events` 가 꺼졌거나,
    구독을 만든 자격이 확실히 사라졌으면(`"absent"`) 지운다. 저장소 일시 읽기 불가(`"indeterminate"`)는 레코드를 보존하되 배달은 막는다.
    회전이 끝난 옛 비밀의 기한도 닫는다. (지운 구독 id, 옛 비밀을 지울 기록 id)를 돌려준다 — 비밀은 부른 쪽이 상태를 쓴 뒤 잠금 안에서 지운다."""
    principal = principal_of(conn) if isinstance(conn, dict) else None
    events_allowed = conn is not None and events_on(conn)
    removed, retired = [], []
    for sub_id, sub in list(doc["subscriptions"].items()):
        if sub.get("connection") != conn_id:
            continue
        expires = parse(sub.get("expires_at"))
        stale = expires is None or now - expires >= PURGE_AFTER
        cred_status = _subscription_credential_status(conn_id, sub) if events_allowed else "absent"
        if stale or not events_allowed or cred_status == "absent" or not _owned_by(sub, principal):
            del doc["subscriptions"][sub_id]
            removed.append(sub_id)
            continue
        until = parse(sub.get("previous_until"))
        if until is not None and until <= now:
            sub["previous_until"] = None
            retired.append(sub_id)
    hook = doc["webhooks"].get(conn_id)
    if hook is not None:
        until = parse(hook.get("previous_until"))
        if until is not None and until <= now:
            hook["previous_until"] = None
            retired.append(hook["id"])
    return removed, retired


def _drop_previous(record_ids: list[str]) -> None:
    """회전이 끝난 옛 비밀의 이름을 `.env` 와 서버 환경에서 지운다 — 부른 쪽이 상태를 쓴 뒤 잠금 안에서 부른다(그 사이의 새 회전이 넣은 옛 비밀을 지우지 않게)."""
    for record_id in record_ids:
        try:
            credentials.drop(STORE, secret_names(record_id)[1], owned=True)
        except (OSError, ValueError):
            _log.warning("A previous wake secret could not be removed from .env")


def plan(conn_id: str, view: Optional[Callable[[str], Any]], *, now: Optional[datetime] = None) -> Plan:
    """연결 하나의 피드를 읽고(스레드에서) 길을 고르고 목적지마다 위치 뒤의 항목을 낸다. 쉬는 목적지(`Standby` · 멈춤 · 만료 · 자격 판정 불가)의 위치는 피드의 머리로 옮긴다 —
    길이 바뀌면 다음 사건부터 이어받는다(밀린 사건을 한꺼번에 쏟지 않는다). 손질(§7 의 만료 · §11 의 철회)도 여기서 한다."""
    now = now or utc_now()
    quick = load_quiet()
    if conn_id not in quick["webhooks"] and not any(sub.get("connection") == conn_id for sub in quick["subscriptions"].values()):
        cleanup_orphan_secrets()
        return Plan(conn_id, "poll")                     # 깨울 길이 없는 연결 - 피드를 읽지 않는다
    principal, items, fresh = read_feed(conn_id, view, now=now)
    head = max((item for item in items), key=lambda it: it.order, default=None)
    conn, conn_unreadable = tasks.get_connection_checked(conn_id)
    if conn_unreadable:
        return Plan(conn_id, "poll")
    with _exclusive():
        with _edit_checked() as (doc, complete):
            removed, retired = _maintain(doc, conn_id, conn, now)
            events_allowed = conn is not None and events_on(conn)
            deliverable = {
                sub_id for sub_id, sub in doc["subscriptions"].items()
                if (sub.get("connection") == conn_id and _owned_by(sub, principal) and _subscription_live(sub, now)
                    and events_allowed and _subscription_credential_status(conn_id, sub) == "live")
            }
            mode = mode_of(doc, conn_id, principal, now, deliverable_ids=deliverable)
            chosen: list[tuple[str, dict[str, Any]]] = []
            idle: list[dict[str, Any]] = []
            for sub in doc["subscriptions"].values():
                if sub.get("connection") != conn_id:
                    continue
                if mode == "mcp_events" and sub.get("id") in deliverable:
                    chosen.append(("subscription", sub))
                else:
                    idle.append(sub)
            hook = doc["webhooks"].get(conn_id)
            if hook is not None:
                if mode == "webhook":
                    chosen.append(("webhook", hook))
                else:
                    idle.append(hook)
            if head is not None:
                mark = cursors.encode_cursor(head.at, head.key)
                for rec in idle:
                    if _after(str(rec.get("position") or ""), head):
                        rec["position"] = mark
            snapshot = [_destination(kind, rec, conn_id) for kind, rec in chosen]
        for sub_id in removed:
            _drop_secrets(sub_id)
        _drop_previous(retired)
        if complete:
            _drop_orphan_secrets_locked(doc)
    for sub_id in removed:
        _audit("wake.subscription_changed", "Wake subscription removed", connection=conn_id, change="removed", reason="no_longer_allowed_or_expired")
    if principal is None:
        return Plan(conn_id, "poll")
    work = []
    for dest in snapshot:
        pending = [item for item in items if _after(dest.position, item)]
        work.append((dest, [Item(it.key, it.at, it.event if it.event is not None and dest.wants(it.event) else None)
                            for it in pending]))
    return Plan(conn_id, mode, work, fresh)


# ── 보내는 쪽이 부르는 것 ────────────────────────────────────────────
def _record_of(doc: dict[str, Any], dest: Destination) -> Optional[dict[str, Any]]:
    rec = doc["subscriptions"].get(dest.id) if dest.kind == "subscription" else doc["webhooks"].get(dest.connection)
    if rec is None or rec.get("id") != dest.id:
        return None
    if not dest.principal or not _owned_by(rec, dest.principal):
        return None
    if not dest.generation or _effective_generation(dest.kind, rec) != dest.generation:
        return None
    if dest.kind == "subscription":
        if dest.auth_kind is None:
            return None
        expected_auth = {
            "kind": dest.auth_kind,
            "oauth_family_id": dest.oauth_family_id,
            "oauth_subject": dest.oauth_subject,
            "oauth_issuer": dest.oauth_issuer,
        }
        if not _same_auth(rec, expected_auth):
            return None
    return rec


def advance(dest: Destination, key: str, at: str) -> None:
    """목적지의 피드 위치를 (시각, 키) 뒤로 옮긴다 — 그 항목이 2xx 를 받았거나 버리기로 정한 뒤에만 부른다(§9.8). 뒤로 가지 않는다."""
    item = Item(key, at, None)
    with _locked() as doc:
        rec = _record_of(doc, dest)
        if rec is not None and _after(str(rec.get("position") or ""), item):
            rec["position"] = cursors.encode_cursor(at, key)


def _destination_live_in_doc(
    doc: dict[str, Any],
    dest: Destination,
    *,
    now: datetime,
    require_live: bool = True,
) -> Optional[dict[str, Any]]:
    """이미 읽은 `doc` 스냅숏에서 목적지 레코드 · 세대 · 연결 · 자격 생존을 검증한다. 유효하면 레코드, 아니면 None."""
    conn = tasks.get_connection(dest.connection)
    if conn is None or principal_of(conn) != dest.principal or not _readable(conn):
        return None
    if dest.kind == "subscription" and not events_on(conn):
        return None
    rec = _record_of(doc, dest)
    if rec is None:
        return None
    if dest.kind == "subscription":
        if require_live and not _subscription_live(rec, now):
            return None
        if _subscription_credential_status(dest.connection, rec) != "live":
            return None
        return rec
    if require_live and not _webhook_live(rec):
        return None
    return rec


def destination_live(dest: Destination, *, now: Optional[datetime] = None) -> bool:
    """보내기 직전의 다시 재기 — 연결이 깨울 수 있고(같은 생애 · 철회 없음 · `report`), 구독이면 `events` 와 생성 자격이 확실히 살아 있으며(`"live"`,
    읽기 불가/손상 `"indeterminate"` 는 닫힌 채 False), 기록이 살아 있다(만료 · 멈춤 · 끔 아님). 캐시 없이 읽는다(D201 의 규칙)."""
    now = now or utc_now()
    return _destination_live_in_doc(load_quiet(), dest, now=now, require_live=True) is not None


def signing_keys(dest: Destination, *, now: Optional[datetime] = None, require_live: bool = True) -> Optional[list[bytes]]:
    """서명 키 — 잠금(`_exclusive`) 안에서 상태 레코드 · 세대 · 자격(OAuth 생존 포함)과 현재 · 회전 비밀을 원자적으로 함께 검증해 읽는다.
    레코드 세대 · 자격이 맞지 않거나 지금 비밀이 없으면 None(보내지 않는다)."""
    now = now or utc_now()
    with _exclusive():
        rec = _destination_live_in_doc(load_quiet(), dest, now=now, require_live=require_live)
        if rec is None:
            return None
        current, previous = secret_names(dest.id)
        value = _secret_value(current)
        if value is None:
            return None
        keys = [http.secret_key(value)]
        until = parse(rec.get("previous_until"))
        old = _secret_value(previous) if until is not None and until > now else None
        if old is not None and not hmac.compare_digest(old, value):
            keys.append(http.secret_key(old))
        return keys


def record_outcome(dest: Destination, item: Item, result: str, error: Optional[str], *, attempts: int,
                   now: Optional[datetime] = None) -> Optional[str]:
    """한 사건의 끝 — `delivered` · `failed`(재시도까지 끝났거나 다시 하지 않는 실패, 상한을 기다리다 더 새 사건에 밀려 그만둔 재시도) · `dropped`(413 · 피드에서
    사라짐) · `gone`(410). 상한에서 묶여 버린 사건(보낸 적 없는 것)은 여기를 지나지 않고 `note_coalesced` 의 수 한 줄로만 남는다(D499 4항).
    위치를 그 항목 뒤로 옮기고(§9.8 — 2xx 를 받았거나 버리기로 정한 뒤에만), 실패를 세어 멈춤(§9.5)을 정한다. 410 이면 구독은 지우고 webhook 은 멈춘다. 돌려주는 것:
    이번에 멈췄으면 `suspended`, 구독을 지웠으면 `removed`, 아니면 None. 기록 · 감사에는 사건 이름 · 결과 · 고정 분류 · 호스트뿐이다(주소 · 본문 · 비밀 없음)."""
    now = now or utc_now()
    event = item.event
    name = event.name if event is not None else "unknown"
    happened: Optional[str] = None
    with _exclusive():
        with _edit() as doc:
            rec = _record_of(doc, dest)
            if rec is None:
                return None
            if _after(str(rec.get("position") or ""), item):
                rec["position"] = cursors.encode_cursor(item.at, item.key)
            last = {"at": stamp(now), "event": name, "result": result, "error": error, "attempts": attempts}
            rec["last"] = last
            if result == "delivered":
                rec["failures"], rec["first_failure_at"], rec["woke_at"] = 0, None, stamp(now)
                activity = doc["activity"].setdefault(dest.connection, {})
                activity["woke_at"] = stamp(now)
            elif result == "failed":
                rec["failures"] = int(rec.get("failures") or 0) + 1
                rec["first_failure_at"] = rec.get("first_failure_at") or stamp(now)
                first = parse(rec.get("first_failure_at")) or now
                if not rec.get("suspended") and (rec["failures"] >= SUSPEND_AFTER_FAILURES or now - first >= SUSPEND_AFTER):
                    rec["suspended"] = {"at": stamp(now), "reason": "failures"}
                    happened = "suspended"
            elif result == "gone":
                if dest.kind == "subscription":
                    del doc["subscriptions"][dest.id]
                    happened = "removed"
                else:
                    rec["suspended"] = {"at": stamp(now), "reason": "gone"}
                    happened = "suspended"
        if happened == "removed":
            _drop_secrets(dest.id)
    host = _host_of(dest)
    kind = "wake.delivered" if result == "delivered" else "wake.failed"
    summary = f"Woke a personal agent ({name})" if result == "delivered" else f"Wake not delivered ({name}: {result})"
    _audit(kind, summary, connection=dest.connection, event_name=name, mode=_mode_word(dest), host=host, result=result,
           reason=error, attempts=attempts, change=happened)
    return happened


def note_test(dest: Destination, status: str, error: Optional[str]) -> None:
    """사람의 `Send test` 결과 — 감사 한 줄(결과와 고정 분류, 호스트만). 위치 · 실패 수는 바꾸지 않는다(시험은 사건이 아니다)."""
    _audit("pa_wake_saved", "Wake webhook test " + ("sent" if status == "sent" else "failed"), actor=audit.current_actor(),
           connection=dest.connection, change="test", result=status, reason=error, host=_host_of(dest))


def note_coalesced(dest: Destination, dropped: int) -> None:
    """상한(OQ-W30)에 걸려 목적지마다 가장 새 사건 하나만 남기고 버렸다 — 감사 한 줄(수만). 위치는 남긴 사건이 나가며 그 앞을 함께 지난다(깨어난 PA 는 피드에서 전부 읽는다)."""
    _audit("wake.failed", "Wakes held back by the rate limit", connection=dest.connection, mode=_mode_word(dest), host=_host_of(dest),
           result="coalesced", reason="rate_limited", dropped=dropped)


def _mode_word(dest: Destination) -> str:
    return "mcp_events" if dest.kind == "subscription" else "webhook"


def _host_of(dest: Destination) -> Optional[str]:
    try:
        return dest.target.host_label
    except http.UrlProblem:
        return None


def note_answer(conn_id: str, *, now: Optional[datetime] = None) -> None:
    """그 연결이 자기 자격(연결 열쇠)으로 nabla 를 불렀다 — 깨운 뒤 처음이면 `Answered` 시각으로 적는다(§9.9). 깨운 적이 없거나 이미 답했으면 쓰지 않는다."""
    now = now or utc_now()
    doc = load_quiet()
    activity = doc["activity"].get(conn_id)
    if not isinstance(activity, dict) or not activity.get("woke_at"):
        return
    answered = parse(activity.get("answered_at"))
    woke = parse(activity.get("woke_at"))
    if woke is None or (answered is not None and answered >= woke):
        return
    with _locked() as doc:
        activity = doc["activity"].setdefault(conn_id, {})
        woke = parse(activity.get("woke_at"))
        answered = parse(activity.get("answered_at"))
        if woke is not None and (answered is None or answered < woke):
            activity["answered_at"] = stamp(now)


# ── 호스트 허락(OQ-W28) ──────────────────────────────────────────────
def _host_entry(doc: dict[str, Any], conn_id: str, principal: str) -> dict[str, Any]:
    entry = doc["hosts"].get(conn_id)
    if not isinstance(entry, dict) or entry.get("principal") != principal:
        entry = doc["hosts"][conn_id] = {"principal": principal, "approved": {}, "pending": {}}
    entry.setdefault("approved", {})
    entry.setdefault("pending", {})
    return entry


def host_approved(doc: dict[str, Any], conn_id: str, principal: str, host: str) -> bool:
    entry = doc["hosts"].get(conn_id)
    return isinstance(entry, dict) and entry.get("principal") == principal and host in (entry.get("approved") or {})


def _note_pending(conn_id: str, principal: str, host: str, now: datetime) -> None:
    """처음 보는 호스트로 구독하려 했다 — Inbox 의 허락 카드 한 장(같은 호스트는 한 장, 연결마다 최근 `HOSTS_MAX` 장)."""
    with _locked() as doc:
        entry = _host_entry(doc, conn_id, principal)
        pending = entry["pending"]
        seen = pending.get(host) if isinstance(pending.get(host), dict) else {"first_at": stamp(now), "count": 0}
        seen["last_at"], seen["count"] = stamp(now), int(seen.get("count") or 0) + 1
        pending[host] = seen
        while len(pending) > HOSTS_MAX:
            oldest = min(pending, key=lambda h: str(pending[h].get("last_at") or ""))
            del pending[oldest]


def _check_host_label(host: Any) -> str:
    text = host.strip().lower() if isinstance(host, str) else ""
    if not _HOST_LABEL.fullmatch(text):
        raise Refused(400, "invalid", "Give a host name, optionally with a port")
    name, _, port = text.partition(":")
    if http.notifications._host_problem(name) or (port and not 1 <= int(port) <= 65535):
        raise Refused(400, "invalid", "Give a public host name, optionally with a port")
    return text


def approve_host(conn_id: str, host: Any, *, actor: Optional[dict[str, Any]] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """사람이 Inbox 의 `Allow` 를 눌렀다(브라우저 세션 — 라우트) — 그 연결의 구독이 그 호스트로 보내도 된다. 기다리던 카드는 닫힌다. PA 가 다시 구독하면 된다."""
    now = now or utc_now()
    conn = personal_connection(conn_id)
    label = _check_host_label(host)
    principal = principal_of(conn)
    with _locked() as doc:
        entry = _host_entry(doc, conn_id, principal)
        if label not in entry["approved"] and len(entry["approved"]) >= HOSTS_MAX:
            raise Refused(409, "conflict", f"Remove a host first — up to {HOSTS_MAX} hosts per connection")
        entry["approved"][label] = {"at": stamp(now)}
        entry["pending"].pop(label, None)
    _audit("pa_wake_saved", "Wake deliveries allowed to a host", actor=actor, connection=conn_id, change="host_allowed", host=label)
    return {"connection": conn_id, "host": label}


def forget_host(conn_id: str, host: Any, *, actor: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """허락을 거두거나 기다리는 카드를 닫는다. 허락을 거두면 그 호스트로 가던 그 연결의 구독도 지운다(비밀까지)."""
    label = _check_host_label(host)
    if tasks.get_connection(conn_id) is None and conn_id not in load_quiet()["hosts"]:
        raise Refused(404, "not_found", "Connection not found")
    removed = []
    with _exclusive():
        with _edit() as doc:
            entry = doc["hosts"].get(conn_id)
            if isinstance(entry, dict):
                (entry.get("approved") or {}).pop(label, None)
                (entry.get("pending") or {}).pop(label, None)
            for sub_id, sub in list(doc["subscriptions"].items()):
                if sub.get("connection") == conn_id and sub.get("host") == label:
                    del doc["subscriptions"][sub_id]
                    removed.append(sub_id)
        for sub_id in removed:
            _drop_secrets(sub_id)
    _audit("pa_wake_saved", "Wake deliveries to a host removed", actor=actor, connection=conn_id, change="host_removed",
           host=label, subscriptions=len(removed))
    return {"connection": conn_id, "host": label, "removed_subscriptions": len(removed)}


# ── 구독(길 1, WP58) ────────────────────────────────────────────────
@dataclass
class SubscriptionDraft:
    """`events/subscribe` 의 판정을 지난 요청 — 확인(challenge)이 필요하면 `needs_check`. 저장은 `commit_subscription` 이다. `authority` 는 판정 때의 권한 표지
    (`_authority`)이고 저장이 잠금 안에서 다시 잰다 — 다르거나 없으면 저장하지 않는다."""
    id: str
    connection: str
    principal: str
    name: str
    arguments: dict[str, Any]
    target: http.Target
    secret: str
    ttl: timedelta
    existing: bool
    needs_check: bool
    head: Optional[tuple[str, str]] = None
    authority: Optional[tuple[Any, ...]] = None
    auth_kind: str = "connection"
    oauth_family_id: Optional[str] = None
    oauth_subject: Optional[str] = None
    oauth_issuer: Optional[str] = None


def _ttl(value: Any, present: bool) -> timedelta:
    """구독 기간 — 없거나 null(만료 없음 청)이면 24시간(유한하게 답한다), 수면 5분 ~ 24시간 안으로 줄이거나 늘린다(오류가 아니다)."""
    if not present or value is None:
        return TTL_DEFAULT
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Refused(400, "invalid_params", "ttlMs must be a number of milliseconds or null")
    if isinstance(value, int):
        return timedelta(milliseconds=min(TTL_MAX_MS, max(TTL_MIN_MS, value)))
    if not math.isfinite(value):
        raise Refused(400, "invalid_params", "ttlMs must be a number of milliseconds or null")
    return timedelta(milliseconds=min(float(TTL_MAX_MS), max(float(TTL_MIN_MS), value)))


def _head_of(conn_id: str, now: datetime) -> Optional[tuple[str, str]]:
    """그 연결의 피드 머리(지난 초) — 새 구독 · 등록의 첫 위치. 그 앞의 항목으로 깨우지 않는다(새 항목만 깨운다)."""
    _, items, _ = read_feed(conn_id, None, now=now)
    head = max(items, key=lambda it: it.order, default=None)
    return (head.at, head.key) if head is not None else None


def prepare_subscription(conn: dict[str, Any], body: Any, *, now: Optional[datetime] = None,
                         auth: Optional[dict[str, Any]] = None) -> SubscriptionDraft:
    """`events/subscribe` 의 판정(§7 의 1 ~ 7). 하나라도 틀리면 아무것도 저장하지 않는다(처음 보는 호스트의 카드 한 장만 빼고). 순서: 능력 → 꼴 → 호스트 허락 → 정체 →
    상한. 자격(그 연결의 열쇠 또는 원격 OAuth family)은 라우트가 이미 쟀다."""
    from jsonschema import Draft202012Validator

    now = now or utc_now()
    conn_id, principal = conn.get("id"), principal_of(conn)
    if principal is None or not events_on(conn):
        raise Refused(403, "forbidden", "MCP Events is not turned on for this connection")
    if not isinstance(body, dict):
        raise Refused(400, "invalid_params", "Send the subscription as a JSON object")
    name = body.get("name")
    definition = protocol.definition(name) if any(d["name"] == name for d in event_types(conn)) else None
    if definition is None:
        raise Refused(404, "not_found", "No such event for this connection")
    arguments = body.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict) or next(Draft202012Validator(definition["inputSchema"]).iter_errors(arguments), None) is not None:
        raise Refused(400, "invalid_params", "arguments do not match the event's inputSchema")
    delivery = body.get("delivery")
    if not isinstance(delivery, dict):
        raise Refused(400, "invalid_params", "delivery holds mode, url and secret")
    if delivery.get("mode") not in protocol.DELIVERY_MODES:
        raise Refused(422, "unsupported", "Only webhook delivery is supported")
    secret = delivery.get("secret")
    if not http.secret_shape_ok(secret):
        raise Refused(400, "invalid_params", "delivery.secret must be whsec_ and 24 to 64 bytes of base64")
    try:
        target = http.check_public_url(delivery.get("url"))
    except http.UrlProblem:
        raise Refused(400, "invalid_params", "delivery.url must be a public https:// URL") from None
    ttl = _ttl(body.get("ttlMs"), "ttlMs" in body)
    doc = load_state()
    if not host_approved(doc, conn_id, principal, target.host_label):
        _note_pending(conn_id, principal, target.host_label, now)
        raise Refused(403, "forbidden", "A person has not allowed wake deliveries to this host for this connection yet",
                      reason=protocol.HOST_NOT_APPROVED)
    resolved_auth = _resolve_subscription_auth(conn_id, auth)
    sub_id = subscription_id(principal, target.url, name, arguments, auth=resolved_auth)
    existing_raw = doc["subscriptions"].get(sub_id)
    same_auth_existing = isinstance(existing_raw, dict) and _owned_by(existing_raw, principal) and _same_auth(existing_raw, resolved_auth)
    cross_auth_existing = isinstance(existing_raw, dict) and not same_auth_existing
    existing = existing_raw if same_auth_existing else None
    live = [s for s in doc["subscriptions"].values() if s.get("connection") == conn_id and _owned_by(s, principal) and s.get("id") != sub_id]
    if existing is None and len(live) >= SUBSCRIPTIONS_PER_CONNECTION:
        raise Refused(429, "resource_exhausted", f"Up to {SUBSCRIPTIONS_PER_CONNECTION} subscriptions per connection")
    checked = parse(doc["verified"].get(_verified_key(principal, target.url, resolved_auth)))
    needs_check = existing is None and (cross_auth_existing or checked is None or now - checked >= VERIFY_REUSE)
    head = _head_of(conn_id, now) if existing is None else None
    return SubscriptionDraft(
        sub_id, conn_id, principal, name, canonical_arguments(arguments), target, secret, ttl,
        existing is not None, needs_check, head, _authority(conn, auth=resolved_auth),
        auth_kind=resolved_auth["kind"],
        oauth_family_id=resolved_auth.get("oauth_family_id"),
        oauth_subject=resolved_auth.get("oauth_subject"),
        oauth_issuer=resolved_auth.get("oauth_issuer"),
    )


def canonical_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    """인자를 정규 JSON 으로 한 번 돌려 저장한다(정체 계산과 같은 꼴)."""
    return json.loads(canonical(arguments))


_CHANGED = "The connection changed before the subscription could be saved. Subscribe again"


def _recheck(draft: SubscriptionDraft) -> None:
    """저장 직전에 판정의 권한을 다시 잰다(§7 의 1 · §11 의 철회) — 판정은 확인(challenge, 10초까지)보다 앞이라 그 사이의 끄기 · 거두기를 모른다. 캐시 없이 읽고
    (D201 의 규칙) 지금 연결이 있고 · 철회되지 않았고 · personal 이며 · 같은 주체이고 · `events` 가 켜졌고 · 권한 표지가 판정 때 그대로일 때만 지나간다. 사이에 저장이
    있었으면(`events` 를 껐다 다시 켰어도) 그 판정은 버린다. 부른 쪽이 잠금 안에서 부른다 — `set_events` 의 지우기는 이 저장의 뒤에 온다."""
    conn = tasks.get_connection(draft.connection)
    if conn is None:
        raise Refused(403, "forbidden", _CHANGED)
    if conn.get("revoked_at"):
        raise Refused(403, "forbidden", "This connection was revoked in Nabla")
    if conn.get("kind") != "personal" or principal_of(conn) != draft.principal:
        raise Refused(403, "forbidden", _CHANGED)
    if not events_on(conn):
        raise Refused(403, "forbidden", "MCP Events is not turned on for this connection")
    draft_auth = {
        "kind": draft.auth_kind,
        "oauth_family_id": draft.oauth_family_id,
        "oauth_subject": draft.oauth_subject,
        "oauth_issuer": draft.oauth_issuer,
    }
    if draft.authority is None or _authority(conn, auth=draft_auth) != draft.authority:
        raise Refused(403, "forbidden", _CHANGED)


def commit_subscription(draft: SubscriptionDraft, *, now: Optional[datetime] = None, checked: bool = False) -> dict[str, Any]:
    """판정과 확인을 지난 구독을 저장한다 — 새것이면 만들고, 있으면 갱신(만료를 늘리고 멈춤을 푼다). 갱신이 새 비밀을 주면 10분 동안 옛 비밀로도 같이 서명한다(§7 의 5).
    무엇을 쓰기 전에 잠금 안에서 권한과 생성 자격 출처를 다시 잰다(`_recheck` · `_same_auth`). 갱신으로 판정한 구독이 그 사이 지워졌거나 다른 자격으로 바뀌었으면
    다시 만들지 않는다 — 확인을 지나지 않았고 위치도 없다. 결과는 MCP 의 꼴이다(`id` · `refreshBefore` · `cursor: null` · `truncated: false`)."""
    now = now or utc_now()
    current, previous = secret_names(draft.id)
    expires = now + draft.ttl
    rotated = False
    replaced_cross_auth = False
    draft_auth = {
        "kind": draft.auth_kind,
        "oauth_family_id": draft.oauth_family_id,
        "oauth_subject": draft.oauth_subject,
        "oauth_issuer": draft.oauth_issuer,
    }
    with _exclusive():
        with _edit() as doc:
            _recheck(draft)
            if not host_approved(doc, draft.connection, draft.principal, draft.target.host_label):
                raise Refused(403, "forbidden", "A person has not allowed wake deliveries to this host for this connection yet",
                              reason=protocol.HOST_NOT_APPROVED)
            rec = doc["subscriptions"].get(draft.id)
            same_auth = rec is not None and _owned_by(rec, draft.principal) and _same_auth(rec, draft_auth)
            if draft.existing and not same_auth:
                raise Refused(403, "forbidden", "The subscription was removed before it could be refreshed. Subscribe again")
            if rec is not None and not same_auth:
                replaced_cross_auth = True
                rec = None
            others = [s for s in doc["subscriptions"].values() if s.get("connection") == draft.connection and s.get("id") != draft.id]
            if rec is None and len(others) >= SUBSCRIPTIONS_PER_CONNECTION:
                raise Refused(429, "resource_exhausted", f"Up to {SUBSCRIPTIONS_PER_CONNECTION} subscriptions per connection")
            old = _secret_value(current)
            if rec is None:
                rec = doc["subscriptions"][draft.id] = {
                    "id": draft.id, "connection": draft.connection, "principal": draft.principal, "name": draft.name,
                    "arguments": draft.arguments, "url": draft.target.url, "host": draft.target.host_label, "created_at": stamp(now),
                    "generation": uuid.uuid4().hex,
                    "position": cursors.encode_cursor(*draft.head) if draft.head else "", "failures": 0, "first_failure_at": None,
                    "suspended": None, "previous_until": None, "last": None, "woke_at": None}
            elif old is not None and not hmac.compare_digest(old, draft.secret):
                rotated = True
                rec["previous_until"] = stamp(now + PREVIOUS_SECRET_SUBSCRIPTION)
            rec["auth_kind"] = draft.auth_kind
            if draft.auth_kind == "oauth":
                rec["oauth_family_id"] = draft.oauth_family_id
                rec["oauth_subject"] = draft.oauth_subject
                if draft.oauth_issuer:
                    rec["oauth_issuer"] = draft.oauth_issuer
                else:
                    rec.pop("oauth_issuer", None)
            else:
                rec.pop("oauth_family_id", None)
                rec.pop("oauth_subject", None)
                rec.pop("oauth_issuer", None)
            rec.update(refreshed_at=stamp(now), expires_at=stamp(expires), ttl_ms=int(draft.ttl.total_seconds() * 1000),
                       suspended=None, failures=0, first_failure_at=None)
            if checked:
                doc["verified"][_verified_key(draft.principal, draft.target.url, draft_auth)] = stamp(now)
            if rotated:
                _put_secret(previous, old)
            if replaced_cross_auth or old is None or not hmac.compare_digest(old, draft.secret):
                _put_secret(current, draft.secret)
        if replaced_cross_auth:
            _drop_previous([draft.id])
    _audit("wake.subscription_changed", "Wake subscription " + ("refreshed" if draft.existing else "created"), connection=draft.connection,
           event_name=draft.name, host=draft.target.host_label, change="refreshed" if draft.existing else "created", secret_rotated=rotated or None)
    return {"id": draft.id, "refreshBefore": stamp(expires), "cursor": None, "truncated": False}


def unsubscribe(conn: dict[str, Any], body: Any, *, auth: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """`events/unsubscribe` — 같은 주체와 같은 생성 자격 출처의 (사건 · 인자 · 주소) 정체를 찾아 지우고 비밀을 지운다. 없어도 성공이다(멱등)."""
    principal = principal_of(conn)
    if principal is None or not isinstance(body, dict):
        raise Refused(400, "invalid_params", "Send name, arguments and delivery")
    delivery = body.get("delivery") if isinstance(body.get("delivery"), dict) else {}
    arguments = body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
    try:
        target = http.check_public_url(delivery.get("url"))
    except http.UrlProblem:
        return {}
    name = body.get("name")
    if not isinstance(name, str):
        return {}
    conn_id = conn.get("id")
    resolved_auth = _resolve_subscription_auth(conn_id, auth) if isinstance(conn_id, str) else {"kind": "connection"}
    sub_id = subscription_id(principal, target.url, name, json.loads(canonical(arguments)), auth=resolved_auth)
    removed = False
    with _exclusive():
        with _edit() as doc:
            rec = doc["subscriptions"].get(sub_id)
            if rec is not None and _owned_by(rec, principal) and _same_auth(rec, resolved_auth):
                del doc["subscriptions"][sub_id]
                removed = True
        if removed:
            _drop_secrets(sub_id)                        # 상태를 쓴 뒤 · 잠금 안 — 같은 정체로 곧바로 다시 맺은 구독이 같은 이름을 쓴다
    if removed:
        _audit("wake.subscription_changed", "Wake subscription removed", connection=conn_id, event_name=name,
               host=target.host_label, change="unsubscribed")
    return {}


def remove_subscription(sub_id: Any, *, actor: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """사람이 Settings 에서 구독 하나를 지운다(브라우저 세션 — 라우트). 비밀까지 지운다."""
    if not isinstance(sub_id, str) or not _SUB_ID.fullmatch(sub_id):
        raise Refused(404, "not_found", "Subscription not found")
    with _exclusive():
        with _edit() as doc:
            rec = doc["subscriptions"].pop(sub_id, None)
        if rec is not None:
            _drop_secrets(sub_id)
    if rec is None:
        raise Refused(404, "not_found", "Subscription not found")
    _audit("pa_wake_saved", "Wake subscription removed by a person", actor=actor, connection=rec.get("connection"),
           change="subscription_removed", event_name=rec.get("name"), host=rec.get("host"))
    return {"removed": sub_id}


def purge_connection_oauth(
    conn_id: Optional[str] = None,
    *,
    family_id: Optional[str] = None,
    family_ids: Optional[set[str] | frozenset[str]] = None,
    purge_absent: bool = False,
) -> int:
    """OAuth 철회 · 재설정 · 비활성화 · refresh 재사용 탐지 시 해당 OAuth 구독과 `WAKE_*` 비밀을 즉시 지운다.
    정적 연결 열쇠 구독(`auth_kind != "oauth"`)은 건드리지 않는다. `family_ids` 가 주어지면 그 정확한 무효화 family 집합만
    (그리고 `purge_absent=True` 면 OAuth 상태가 이미 `"absent"` 인 구독도 함께) 지워 동시 발급된 새 family 를 건드리지 않는다."""
    try:
        state_path().stat()
    except FileNotFoundError:
        cleanup_orphan_secrets()
        return 0
    removed: list[tuple[str, Optional[str], Optional[str], Optional[str]]] = []
    failed_secrets: list[str] = []
    with _exclusive():
        with _edit_checked() as (doc, complete):
            for sub_id, sub in list(doc["subscriptions"].items()):
                if sub.get("auth_kind") != "oauth":
                    continue
                if conn_id is not None and sub.get("connection") != conn_id:
                    continue
                if family_ids is not None:
                    matched = sub.get("oauth_family_id") in family_ids
                    if not matched and purge_absent:
                        sub_conn = sub.get("connection")
                        matched = isinstance(sub_conn, str) and _subscription_credential_status(sub_conn, sub) == "absent"
                else:
                    matched = family_id is None or sub.get("oauth_family_id") == family_id
                if not matched:
                    continue
                del doc["subscriptions"][sub_id]
                removed.append((sub_id, sub.get("connection"), sub.get("name"), sub.get("host")))
        for sub_id, _, _, _ in removed:
            failed_secrets.extend(_drop_secrets(sub_id))
        if complete:
            for orphan in _drop_orphan_secrets_locked(doc):
                if orphan not in failed_secrets:
                    failed_secrets.append(orphan)
    if failed_secrets:
        _log.warning("Wake OAuth secret cleanup incomplete (%d remaining); will retry", len(failed_secrets))
    for _, removed_conn, event_name, host in removed:
        _audit("wake.subscription_changed", "Wake subscription removed", connection=removed_conn, event_name=event_name,
               host=host, change="removed", reason="oauth_revoked")
    return len(removed)


# ── 사람이 등록하는 webhook(길 2, WP56) ──────────────────────────────
def _events_choice(value: Any) -> list[str]:
    if value is None:
        return list(protocol.EVENT_NAMES)
    if not isinstance(value, list) or not value or not all(name in protocol.EVENT_NAMES for name in value):
        raise Refused(400, "invalid", "events must name message.created and/or task.updated")
    return [name for name in protocol.EVENT_NAMES if name in value]


def _secret_choice(value: Any) -> tuple[str, bool]:
    """`{"mode": "generate"}` 또는 `{"mode": "paste", "value": …}` → (저장할 `whsec_` 비밀, 지었는가). 문장은 값을 되비추지 않는다."""
    if not isinstance(value, dict) or value.get("mode") not in ("generate", "paste") or set(value) - {"mode", "value"}:
        raise Refused(400, "invalid", "secret holds mode generate, or mode paste with a value")
    if value["mode"] == "generate":
        return http.new_secret(), True
    try:
        return http.pasted_secret(value.get("value")), False
    except ValueError as exc:
        raise Refused(400, "invalid", str(exc)) from None


def _webhook_view(hook: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    try:
        target = http.check_registered_url(hook.get("url"))
        url, host = target.masked(), target.host_label
    except http.UrlProblem:
        url, host = None, None
    current, previous = secret_names(hook["id"])
    until = parse(hook.get("previous_until"))
    return {"id": hook["id"], "url": url, "host": host, "events": list(hook.get("events") or []), "enabled": hook.get("enabled") is True,
            "suspended": bool(hook.get("suspended")), "suspended_reason": (hook.get("suspended") or {}).get("reason"),
            "rotating": until is not None and until > now, "rotation_until": hook.get("previous_until") if until and until > now else None,
            "secret_set": _secret_value(current) is not None, "env": {"secret": current, "previous": previous},
            "failures": int(hook.get("failures") or 0), "last": hook.get("last"), "woke_at": hook.get("woke_at"),
            "created_at": hook.get("created_at"), "updated_at": hook.get("updated_at")}


def register_webhook(conn_id: Any, body: Any, *, actor: Optional[dict[str, Any]] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """연결마다 webhook 하나를 등록(있으면 바꾼다) — 주소(OQ-W33) · 보낼 사건 · 비밀(짓기 또는 붙여 넣기). 지은 비밀은 이 응답에서 **한 번만** 보인다.
    바꾸면 옛 비밀은 버린다(회전이 아니다 — 회전은 `rotate_webhook`)."""
    now = now or utc_now()
    conn = personal_connection(conn_id)
    if not isinstance(body, dict) or set(body) - {"url", "events", "secret", "enabled"}:
        raise Refused(400, "invalid", "A wake webhook holds url, events, secret and enabled")
    try:
        target = http.check_registered_url(body.get("url"))
    except http.UrlProblem as exc:
        raise Refused(400, "invalid", str(exc)) from None
    events = _events_choice(body.get("events"))
    secret, generated = _secret_choice(body.get("secret"))
    enabled = body.get("enabled", True)
    if not isinstance(enabled, bool):
        raise Refused(400, "invalid", "enabled must be true or false")
    head = _head_of(conn_id, now)
    principal = principal_of(conn)
    record_id = "wh_" + secrets.token_hex(8)
    replaced = None
    with _exclusive():
        with _edit() as doc:
            old = doc["webhooks"].get(conn_id)
            replaced = old.get("id") if isinstance(old, dict) else None
            doc["webhooks"][conn_id] = {
                "id": record_id, "principal": principal, "url": target.url, "events": events, "enabled": enabled,
                "position": cursors.encode_cursor(*head) if head else "", "suspended": None, "previous_until": None,
                "failures": 0, "first_failure_at": None, "last": None, "woke_at": None, "created_at": stamp(now), "updated_at": stamp(now)}
            try:
                _put_secret(secret_names(record_id)[0], secret)
            except BaseException:
                _drop_secrets(record_id)
                raise
        if replaced:
            _drop_secrets(replaced)
    _audit("pa_wake_saved", "Wake webhook " + ("replaced" if replaced else "registered"), actor=actor, connection=conn_id,
           change="webhook_saved", host=target.host_label, events=events)
    out = {"webhook": _webhook_view(load_state()["webhooks"][conn_id], now=now)}
    if generated:
        out["secret"] = secret
    return out


def _hook_for(doc: dict[str, Any], conn_id: str, principal: Optional[str]) -> dict[str, Any]:
    hook = doc["webhooks"].get(conn_id)
    if not isinstance(hook, dict) or not _owned_by(hook, principal):
        raise Refused(404, "not_found", "This connection has no wake webhook")
    return hook


def update_webhook(conn_id: Any, body: Any, *, actor: Optional[dict[str, Any]] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """켜기 · 끄기와 보낼 사건 바꾸기. 주소 · 비밀은 바꾸지 않는다(등록을 다시 하거나 회전한다)."""
    now = now or utc_now()
    conn = personal_connection(conn_id)
    if not isinstance(body, dict) or not body or set(body) - {"enabled", "events"}:
        raise Refused(400, "invalid", "Change enabled and/or events")
    if "enabled" in body and not isinstance(body["enabled"], bool):
        raise Refused(400, "invalid", "enabled must be true or false")
    events = _events_choice(body["events"]) if "events" in body else None
    with _locked() as doc:
        hook = _hook_for(doc, conn_id, principal_of(conn))
        if "enabled" in body:
            hook["enabled"] = body["enabled"]
        if events is not None:
            hook["events"] = events
        hook["updated_at"] = stamp(now)
    _audit("pa_wake_saved", "Wake webhook updated", actor=actor, connection=conn_id, change="webhook_updated",
           changed=sorted(body))
    return {"webhook": _webhook_view(load_state()["webhooks"][conn_id], now=now)}


def rotate_webhook(conn_id: Any, body: Any, *, actor: Optional[dict[str, Any]] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """새 비밀(짓기 또는 붙여 넣기)로 바꾸고, `Finish rotation` 이나 24시간 뒤까지 옛 비밀로도 같이 서명한다. 지은 비밀은 이 응답에서 한 번만 보인다."""
    now = now or utc_now()
    conn = personal_connection(conn_id)
    secret, generated = _secret_choice(body.get("secret") if isinstance(body, dict) else None)
    with _locked() as doc:
        hook = _hook_for(doc, conn_id, principal_of(conn))
        current, previous = secret_names(hook["id"])
        old = _secret_value(current)
        if old is not None:
            _put_secret(previous, old)
            hook["previous_until"] = stamp(now + PREVIOUS_SECRET_WEBHOOK)
        _put_secret(current, secret)
        hook["updated_at"] = stamp(now)
    _audit("pa_wake_saved", "Wake webhook secret rotated", actor=actor, connection=conn_id, change="secret_rotated")
    out = {"webhook": _webhook_view(load_state()["webhooks"][conn_id], now=now)}
    if generated:
        out["secret"] = secret
    return out


def finish_rotation(conn_id: Any, *, actor: Optional[dict[str, Any]] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """회전을 끝낸다 — 옛 비밀을 지운다(그 뒤로는 새 비밀 하나로만 서명한다)."""
    now = now or utc_now()
    conn = personal_connection(conn_id)
    with _exclusive():
        with _edit() as doc:
            hook = _hook_for(doc, conn_id, principal_of(conn))
            hook["previous_until"] = None
            hook["updated_at"] = stamp(now)
            record_id = hook["id"]
        _drop_previous([record_id])                      # 상태를 쓴 뒤 · 잠금 안 — 놓은 뒤에 지우면 그 사이의 새 회전(`rotate_webhook`)이 넣은 옛 비밀을 지운다
    _audit("pa_wake_saved", "Wake webhook secret rotation finished", actor=actor, connection=conn_id, change="rotation_finished")
    return {"webhook": _webhook_view(load_state()["webhooks"][conn_id], now=now)}


def resume_webhook(conn_id: Any, *, actor: Optional[dict[str, Any]] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """멈춘 webhook 을 다시 켠다(사람의 `Resume`) — 실패 수를 지우고 위치를 피드의 머리로 옮긴다(멈춘 사이의 사건을 한꺼번에 쏟지 않는다)."""
    now = now or utc_now()
    conn = personal_connection(conn_id)
    head = _head_of(conn_id, now)
    with _locked() as doc:
        hook = _hook_for(doc, conn_id, principal_of(conn))
        hook.update(suspended=None, failures=0, first_failure_at=None, updated_at=stamp(now))
        if head is not None:
            hook["position"] = cursors.encode_cursor(*head)
    _audit("pa_wake_saved", "Wake webhook resumed", actor=actor, connection=conn_id, change="webhook_resumed")
    return {"webhook": _webhook_view(load_state()["webhooks"][conn_id], now=now)}


def remove_webhook(conn_id: Any, *, actor: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """등록을 지운다 — 비밀(지금 것 · 옛 것)까지. 연결이 이미 없어도 지운다."""
    if not tasks.valid_connection_id(conn_id):
        raise Refused(404, "not_found", "This connection has no wake webhook")
    with _exclusive():
        with _edit() as doc:
            hook = doc["webhooks"].pop(conn_id, None)
        left = _drop_secrets(hook["id"]) if isinstance(hook, dict) else []
    if not isinstance(hook, dict):
        raise Refused(404, "not_found", "This connection has no wake webhook")
    _audit("pa_wake_saved", "Wake webhook removed", actor=actor, connection=conn_id, change="webhook_removed")
    if left:
        raise Refused(500, "secret_cleanup", "The webhook was removed, but " + " and ".join(left)
                      + " could not be removed from .env — remove them by hand")
    return {"removed": conn_id}


def webhook_destination(conn_id: Any) -> Destination:
    """사람의 `Send test` 가 보낼 곳 — 꺼져 있거나 멈춰 있어도 보낸다(시험이다)."""
    conn = personal_connection(conn_id)
    doc = load_state()
    hook = _hook_for(doc, conn_id, principal_of(conn))
    return _destination("webhook", hook, conn_id)


# ── 능력 `events`(OQ-W29) ────────────────────────────────────────────
def set_events(conn_id: Any, enabled: Any, *, actor: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """사람이 그 연결의 MCP Events 를 켜거나 끈다(브라우저 세션 — 라우트). 읽기 전용 연결(dot)도 켤 수 있다 — 구독은 배달 등록이지 데이터의 쓰기가 아니다. 끄면 그 연결의
    구독을 지운다(비밀까지)."""
    if not isinstance(enabled, bool):
        raise Refused(400, "invalid", "enabled must be true or false")
    conn = personal_connection(conn_id)
    body = {key: conn[key] for key in ("kind", "service", "transport", "can", "allow", "auto_accept") if key in conn}
    body["can"] = {**(conn.get("can") or {}), "events": enabled}
    try:
        tasks.put_connection(conn_id, body)
    except tasks.TaskError as exc:
        raise Refused(exc.status, "invalid", str(exc)) from None
    removed = []
    if not enabled:
        with _exclusive():
            with _edit() as doc:
                for sub_id, sub in list(doc["subscriptions"].items()):
                    if sub.get("connection") == conn_id:
                        del doc["subscriptions"][sub_id]
                        removed.append(sub_id)
            for sub_id in removed:
                _drop_secrets(sub_id)
    _audit("pa_wake_saved", "MCP Events " + ("turned on" if enabled else "turned off"), actor=actor, connection=conn_id,
           change="events_on" if enabled else "events_off", subscriptions=len(removed) or None)
    return {"connection": conn_id, "events": enabled}


# ── 화면 ─────────────────────────────────────────────────────────────
def _row_state(mode: str, hook: Optional[dict[str, Any]], subs: list[dict[str, Any]]) -> str:
    """줄의 상태 — `delivering` · `failing` · `suspended` · `standby`(등록한 webhook 이 구독 뒤에서 쉰다) · `idle`(깨우는 길이 없다)."""
    if mode == "mcp_events":
        live = [s for s in subs if not s.get("suspended")]
        return "failing" if any(int(s.get("failures") or 0) for s in live) else "delivering"
    if mode == "webhook":
        return "failing" if int(hook.get("failures") or 0) else "delivering"
    if (hook is not None and hook.get("suspended")) or any(s.get("suspended") for s in subs):
        return "suspended"
    return "idle"


def view(*, now: Optional[datetime] = None) -> dict[str, Any]:
    """Settings › `Personal agent wake` 와 Inbox 카드의 읽기 — personal 연결마다 길 · 상태 · 깨움/응답 시각 · webhook(가린 주소) · 구독 · 호스트. 비밀은 `Set` 뿐이다."""
    now = now or utc_now()
    warning = None
    try:
        doc, complete = _read_state()
    except StateError:
        doc, complete, warning = _empty(), False, STATE_UNREADABLE
    if warning is None and complete and _orphan_wake_secret_names(doc):
        try:
            cleanup_orphan_secrets()
        except (OSError, TimeoutError):
            pass
    rows, alerts = [], []
    for conn in tasks.list_connections():
        if conn.get("kind") != "personal" or conn.get("revoked_at"):
            continue
        conn_id, principal = conn["id"], principal_of(conn)
        agent = reports.agent_for_connection(conn_id)
        mode = mode_of(doc, conn_id, principal, now)
        hook = doc["webhooks"].get(conn_id)
        hook = hook if isinstance(hook, dict) and _owned_by(hook, principal) else None
        subs = [s for s in doc["subscriptions"].values() if s.get("connection") == conn_id and _owned_by(s, principal)]
        hosts = doc["hosts"].get(conn_id) if isinstance(doc["hosts"].get(conn_id), dict) else {}
        hosts = hosts if hosts.get("principal") == principal else {}
        activity = doc["activity"].get(conn_id) if isinstance(doc["activity"].get(conn_id), dict) else {}
        state = _row_state(mode, hook, subs)
        if mode == "mcp_events" and hook is not None and _webhook_live(hook):
            hook_state = "standby"
        else:
            hook_state = None
        rows.append({
            "connection": conn_id, "name": (agent or {}).get("name") or conn_id, "service": conn.get("service"),
            "personal_agent": (agent or {}).get("id"), "mode": mode, "state": state, "events_capability": events_on(conn),
            "can_report": _readable(conn), "woke_at": activity.get("woke_at"), "answered_at": activity.get("answered_at"),
            "webhook": {**_webhook_view(hook, now=now), "standby": hook_state == "standby"} if hook is not None else None,
            "subscriptions": [{"id": s["id"], "event": s.get("name"), "host": s.get("host"), "expires_at": s.get("expires_at"),
                               "expired": _expired(s, now), "suspended": bool(s.get("suspended")), "failures": int(s.get("failures") or 0),
                               "last": s.get("last"), "created_at": s.get("created_at")} for s in sorted(subs, key=lambda s: str(s.get("created_at")))],
            "hosts": {"approved": sorted((hosts.get("approved") or {})), "pending": sorted((hosts.get("pending") or {}))},
        })
        for host, seen in sorted((hosts.get("pending") or {}).items()):
            alerts.append({"kind": "host", "connection": conn_id, "name": rows[-1]["name"], "host": host,
                           "first_at": (seen or {}).get("first_at"), "last_at": (seen or {}).get("last_at")})
        if hook is not None and hook.get("suspended"):
            alerts.append({"kind": "suspended", "connection": conn_id, "name": rows[-1]["name"], "destination": "webhook",
                           "reason": (hook.get("suspended") or {}).get("reason"), "at": (hook.get("suspended") or {}).get("at")})
        for sub in subs:
            if sub.get("suspended"):
                alerts.append({"kind": "suspended", "connection": conn_id, "name": rows[-1]["name"], "destination": "subscription",
                               "subscription": sub["id"], "reason": (sub.get("suspended") or {}).get("reason"),
                               "at": (sub.get("suspended") or {}).get("at")})
    return {"connections": rows, "alerts": alerts, "events": list(protocol.EVENT_NAMES), "env_path": str(credentials.store_path(STORE)),
            "limits": {"wakes_per_window": WAKES_PER_WINDOW, "window_seconds": int(WINDOW.total_seconds()),
                       "subscriptions_per_connection": SUBSCRIPTIONS_PER_CONNECTION},
            "warning": warning}

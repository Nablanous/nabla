"""앱 연결 요청(Apps — agent-apps-gallery PRD §3.3 · §5.1 · §6.1) — 에이전트가 사람에게 "이 앱을 이 에이전트에 켜 달라" 고 청한 기록.

요청은 **대기 기록 하나**일 뿐이다. 앱은 사람이 브라우저 세션으로 승인(`Connect`)하고 로그인을 마쳐야 켜진다 — 승인 · 로그인 라우트는
`backend/app_access_api.py`, 로그인의 흐름은 `backend/app_sign_in.py`, 키링에 자격을 쓰는 확정은 `app_connections.commit_secret` 하나다.
이 모듈은 키링도 연결 기록도 만지지 않는다.

**기록** — `config/apps/requests/<id>.json`(데이터 뿌리, gitignore). 값이 놓일 칸이 없다 — 사유(에이전트가 쓴 글) · 범위 이름 · 출처 id ·
상태뿐이다.

- `id` — `apr_` + 16진 32자. `agent_id` 는 앱이 켜질 **대상**이고 낸 쪽은 `requested_by` 다(개인 연결은 다른 에이전트를 위해 청한다).
- `requested_by` — `agent:<에이전트 id>`(대화 · run 의 에이전트, Del 은 `agent:del`) · `connection:<연결 id>`(개인 연결) · `session`(사람이 Apps 에서 한 것).
- `origin` — `{"kind": "chat", "chat_id"}` · `{"kind": "run", "run_id", "node"}` · `{"kind": "connection", "connection_id"}` · `{"kind": "apps_tab"}`.
- `access` — 요청을 낸 호출의 접근 수준(`read` · `write`). `read` 면 `scopes` 가 `["read"]` 로 고정된다(§5.3 — 읽기 전용 호출이 사람의 승인으로
  쓰기 범위를 얻는 길이 없다). 부를 때마다 사람의 크레딧을 쓰는 앱(카탈로그의 `safety.paid`)은 읽기 범위가 따로 없어, 읽기 전용 호출은 아예 청할 수 없다(D809).
  모르는 값은 `read` 로 읽는다(넓히는 쪽으로 틀리지 않는다).
- `state` — `pending` → `approved`(사람이 Connect 를 눌렀고 로그인이 도는 중) → `connected` · `failed`, 또는 `denied` · `expired` ·
  `cancelled`(로그인이 끝나기 전에 끊기 · 지우기가 왔다). `failed` 는 사람이 다시 누를 수 있다(`Try again`). 로그인할 것이 없는 승인(자격이
  필요 없는 앱 · 키링에 자격이 있는 연결)은 `approved` 를 거치지 않고 곧바로 `connected` 다(`approving`).
- `turned_on` — 그 승인이 꺼져 있던(없던) 연결을 켰다는 표지(있을 때만 `true`). 로그인이 끝나기 전의 Deny 가 그 연결을 다시 끈다.

**합치기 · 상한** — 같은 (요청자, 대상, 앱)의 대기 요청은 하나다: 새로 만들지 않고 있던 것을 돌려준다(`merged`). 요청자 하나가 동시에 둘 수
있는 대기 요청은 `PENDING_MAX` 다(Inbox 넘침 막기).

**만료** — 대기 요청은 만든 뒤 24 시간이 지나면 읽을 때 `expired` 로 닫힌다(감사 `apps.expire`). 사람이 이미 누른 요청(`approved` · `failed`)은
만료하지 않는다 — 다시 시도도 브라우저 세션만 한다.

**잠금** — 쓰기는 모두 데이터 뿌리의 파일 잠금 `config/apps/locks/requests.lock` 안이다. 서버와 앱 다리(별도 프로세스 — PRD §5.2)가 같이 쓴다.
이 잠금을 쥔 채 연결 기록(`app_connections` 의 잠금)을 부르지 않는다. 두 잠금을 함께 쥐는 곳은 셋이고 순서는 늘 연결 기록 → 요청이다 —
승인의 결정과 연결 켜기(`approving`, `app_connections.attach` 가 부른다), 로그인의 확정(`committing`, `app_connections.commit_secret`), 사람의 Deny
(`app_connections.deny_request` 가 연결 기록 잠금 안에서 `deny` 를 부른다). 셋 다 연결 기록 잠금을 쥔 채 이 잠금을 잡는다. 반대 순서의 길은 없다.

다리(`python -I`)가 가볍게 부를 수 있게 import 때 무거운 모듈을 끌어오지 않는다 — `root=` 를 주면 `storage` 도 읽지 않는다. 카탈로그는 부를 때 읽는다.
"""
from __future__ import annotations

import json
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional, Union

from backend import atomic_io, audit, filelock, safepath

SCHEMA = 1
TTL_SEC = 24 * 60 * 60
PENDING_MAX = 5
REASON_MAX = 2000
NOTE_MAX = 500
AUDIT_TEXT_MAX = 200           # 감사에는 사유의 앞 200 자만(PRD §6.1-5)
LIST_MAX = 500
KEEP_CLOSED_DAYS = 30          # 닫힌 요청 파일은 이만큼 지나면 쓰기 때 걷는다(감사 기록은 그대로다)
LOCK_TIMEOUT_SEC = 10

PENDING, APPROVED, CONNECTED, FAILED, DENIED, EXPIRED, CANCELLED = (
    "pending", "approved", "connected", "failed", "denied", "expired", "cancelled")
STATES = (PENDING, APPROVED, CONNECTED, FAILED, DENIED, EXPIRED, CANCELLED)
#: 사람이 Connect 를 누를 수 있는 상태 — 대기 · 로그인 중(창을 닫았다) · 실패(Try again)
APPROVABLE = (PENDING, APPROVED, FAILED)
#: 사람이 Deny 를 누를 수 있는 상태
DENIABLE = (PENDING, APPROVED, FAILED)
CLOSED_STATES = (CONNECTED, DENIED, EXPIRED, CANCELLED)

READ, WRITE = "read", "write"
ACCESS = (READ, WRITE)
READ_SCOPES = ("read",)
ORIGIN_KINDS = ("chat", "run", "connection", "apps_tab")
SESSION_REQUESTER = "session"

# 화면 · 에이전트가 읽는 문장(영어, 요청의 값을 되비추지 않는다)
NOT_FOUND = "App request not found"
UNKNOWN_APP = "Unknown app. Use an app ID from the Nabla Apps catalog"
UNAVAILABLE = "This app is unavailable"
PAID_NEEDS_WRITE = "This app spends credits, so a read-only agent can't ask for it. A person can add it in Connect Apps"
TOO_MANY = (f"This requester already has {PENDING_MAX} app requests waiting for a person. "
            "Wait for a decision, then ask again")
EXPIRED_TEXT = "This app request expired. Ask the agent to request it again"
DECIDED = "This app request was already decided"
BUSY = "App requests are busy. Try again"

_REQUEST_ID = re.compile(r"^apr_[0-9a-f]{32}$")
_AGENT_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")          # 로스터 · 키링 열쇠와 같은 꼴(app_secrets · app_connections)
_APP_ID = _AGENT_ID
_CONN_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")           # tasks.valid_connection_id 와 같은 꼴
_CHAT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")  # 대화 세션 id(sessions._SID_RE)
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")     # storage.valid_run_id 와 같은 꼴
_SCOPE = re.compile(r"^[\x21\x23-\x5b\x5d-\x7e]{1,200}$")     # OAuth scope-token(RFC 6749 §3.3)
_SESSION_TAIL = re.compile(r"^[A-Za-z0-9_-]{0,16}$")

RootLike = Union[Path, str, None]


class RequestError(ValueError):
    """요청을 만들거나 바꿀 수 없다 — 문장은 영어 한 줄이고 입력값을 싣지 않는다. `status` 는 HTTP 상태다."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ── 뿌리 · 경로 · 시각 ───────────────────────────────────────────────────────

def _root(root: RootLike) -> Path:
    if root is not None:
        return Path(root)
    from backend import storage   # 부를 때만 — storage 는 DB 층까지 끌어온다

    return Path(storage.root())


def _dir(base: Path) -> Path:
    return base / "config" / "apps" / "requests"


def _lock_path(base: Path) -> Path:
    return base / "config" / "apps" / "locks" / "requests.lock"


def _file(base: Path, request_id: str) -> Optional[Path]:
    """요청 파일 — id 가 꼴에 맞고 해석된 경로가 요청 폴더 안일 때만."""
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        return None
    return safepath.child(_dir(base), request_id, ".json")


def _now(now: Optional[datetime] = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_time(value: Any) -> Optional[datetime]:
    """기록의 시각 — `Z` 꼴과 `+00:00` 꼴(백엔드 바탕이 쓰는 요청) 둘 다. 못 읽으면 None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


@contextmanager
def _locked(base: Path) -> Iterator[None]:
    """요청 폴더의 쓰기 잠금 — 못 잡으면 409 `BUSY`. 잡은 뒤 안에서 난 `TimeoutError` 는 그대로 올라간다."""
    held = False
    try:
        with filelock.exclusive(_lock_path(base), timeout=LOCK_TIMEOUT_SEC):
            held = True
            yield
    except TimeoutError:
        if held:
            raise
        raise RequestError(BUSY, 409) from None


# ── 읽기 ─────────────────────────────────────────────────────────────────────

def _load(path: Path) -> Optional[dict[str, Any]]:
    """요청 파일 하나 — 꼴이 맞는 것만(못 읽거나 이름과 id 가 다르면 없는 것으로 본다)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("id") != path.stem or not _REQUEST_ID.fullmatch(str(doc.get("id"))):
        return None
    if doc.get("state") not in STATES or not isinstance(doc.get("agent_id"), str) or not isinstance(doc.get("app"), str):
        return None
    return doc


def _all(base: Path) -> list[dict[str, Any]]:
    folder = _dir(base)
    if not folder.is_dir():
        return []
    out = []
    for path in folder.glob("apr_*.json"):
        if path.is_symlink() or not safepath.inside(folder, path):
            continue
        doc = _load(path)
        if doc is not None:
            out.append(doc)
    return out


def _write(base: Path, doc: dict[str, Any]) -> None:
    path = _file(base, doc["id"])
    if path is None:
        raise RequestError(NOT_FOUND, 404)
    atomic_io.write_json(path, doc)


def _audit(kind: str, summary: str, doc: dict[str, Any], base: Path, **extra: Any) -> None:
    detail = {"request": doc["id"], "agent_id": doc["agent_id"], "app": doc["app"],
              "origin": (doc.get("origin") or {}).get("kind"), "requested_by": doc.get("requested_by"), **extra}
    reason = doc.get("reason")
    if kind == "apps.request" and isinstance(reason, str) and reason:
        detail["reason"] = reason[:AUDIT_TEXT_MAX]
    audit.record(kind, summary, detail=detail, data_root=base)


def _settle(base: Path, doc: dict[str, Any], now: datetime) -> dict[str, Any]:
    """기한이 지난 대기 요청을 `expired` 로 닫는다(잠금 안에서 부른다). 바뀌지 않으면 그대로 돌려준다."""
    if doc.get("state") != PENDING:
        return doc
    expires = _parse_time(doc.get("expires_at"))
    if expires is None or now <= expires:
        return doc
    closed = {**doc, "state": EXPIRED, "updated_at": _stamp(now)}
    _write(base, closed)
    _audit("apps.expire", "App request expired", closed, base)
    return closed


def get(request_id: Any, *, root: RootLike = None, now: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    """요청 하나 — 없으면 None. 기한이 지난 대기 요청은 읽으면서 `expired` 로 닫는다."""
    base = _root(root)
    path = _file(base, request_id)
    if path is None or not path.is_file():
        return None
    with _locked(base):
        doc = _load(path)
        return None if doc is None else _settle(base, doc, _now(now))


def _matches(doc: dict[str, Any], *, states: Optional[set[str]], agent_id: Optional[str], app: Optional[str],
             requested_by: Optional[str], origin_kind: Optional[str], chat_id: Optional[str], run_id: Optional[str]) -> bool:
    origin = doc.get("origin") if isinstance(doc.get("origin"), dict) else {}
    return ((states is None or doc.get("state") in states)
            and (agent_id is None or doc.get("agent_id") == agent_id)
            and (app is None or doc.get("app") == app)
            and (requested_by is None or doc.get("requested_by") == requested_by)
            and (origin_kind is None or origin.get("kind") == origin_kind)
            and (chat_id is None or origin.get("chat_id") == chat_id)
            and (run_id is None or origin.get("run_id") == run_id))


def list_requests(*, states: Optional[Iterable[str]] = None, agent_id: Optional[str] = None, app: Optional[str] = None,
                  requested_by: Optional[str] = None, origin_kind: Optional[str] = None, chat_id: Optional[str] = None,
                  run_id: Optional[str] = None, limit: int = LIST_MAX, root: RootLike = None,
                  now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """요청 목록 — 새것부터. 기한이 지난 대기 요청은 읽으면서 닫는다(그 뒤에 거른다 — `pending` 을 고르면 닫힌 것은 빠진다)."""
    base = _root(root)
    wanted = None if states is None else {s for s in states if s in STATES}
    moment = _now(now)
    with _locked(base):
        docs = [_settle(base, doc, moment) for doc in _all(base)]
    picked = [doc for doc in docs if _matches(doc, states=wanted, agent_id=agent_id, app=app, requested_by=requested_by,
                                              origin_kind=origin_kind, chat_id=chat_id, run_id=run_id)]
    picked.sort(key=lambda d: (str(d.get("created_at") or ""), d["id"]), reverse=True)
    return picked[:max(0, min(int(limit), LIST_MAX))]


def pending_count(*, root: RootLike = None, now: Optional[datetime] = None) -> int:
    """사람을 기다리는 요청 수 — Inbox 의 개수에 더한다."""
    return len(list_requests(states=[PENDING], root=root, now=now))


# ── 만들기 ───────────────────────────────────────────────────────────────────

def _catalog_app(app: Any) -> dict[str, Any]:
    """다리가 붙일 수 있는 앱(`app_sources`) — 없거나 막혔으면 거절. 요청은 이 앱만 받는다(Custom 은 사람이 정의를 넣어 더한다)."""
    if not isinstance(app, str) or not _APP_ID.fullmatch(app):
        raise RequestError(UNKNOWN_APP, 404)
    from backend import app_sources   # 부를 때만 — 다리가 가볍게 뜨게

    doc = app_sources.get(app)
    if not isinstance(doc, dict):
        raise RequestError(UNKNOWN_APP, 404)
    if doc.get("available") is False:
        raise RequestError(str(doc.get("unavailable_reason") or UNAVAILABLE)[:200], 409)
    return doc


def normalize_scopes(app_doc: dict[str, Any], scopes: Any, access: str) -> list[str]:
    """요청의 범위 — 읽기 호출이면 `["read"]` 로 고정(§5.3), 아니면 카탈로그가 선언한 범위의 부분집합(없으면 기본 범위)."""
    if access != WRITE:
        return list(READ_SCOPES)
    if scopes is None:
        chosen = list(app_doc.get("default_scopes") or [])
    elif isinstance(scopes, list) and len(scopes) <= 100 and all(isinstance(s, str) and _SCOPE.fullmatch(s) for s in scopes):
        chosen = list(dict.fromkeys(scopes))
    else:
        raise RequestError("scopes must be a list of the app's scope names")
    allowed = set(app_doc.get("scopes") or [])
    if not set(chosen) <= allowed:
        raise RequestError("Ask only for scopes the app declares in the Nabla Apps catalog")
    return chosen


def access_of(value: Any) -> str:
    """요청을 낸 호출의 접근 수준 — `write` 만 쓰기이고, 없거나 모르는 값은 `read` 다(넓히는 쪽으로 틀리지 않는다)."""
    return WRITE if value == WRITE else READ


def _reason(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise RequestError("reason must be text")
    text = value.strip()
    if len(text) > REASON_MAX:
        raise RequestError(f"Keep the reason under {REASON_MAX} characters")
    if any(ord(c) < 32 and c not in "\n\t" for c in text) or "\x7f" in text:
        raise RequestError("The reason must be plain text")
    return text


def _origin(value: Any) -> dict[str, Any]:
    """출처 — 종류마다 정해진 칸만(그 밖의 칸 · 틀린 꼴은 거절)."""
    if not isinstance(value, dict) or value.get("kind") not in ORIGIN_KINDS:
        raise RequestError("origin must be a chat, a run, a connection or the Apps tab")
    kind = value["kind"]
    fields = {"chat": {"kind", "chat_id"}, "run": {"kind", "run_id", "node"},
              "connection": {"kind", "connection_id"}, "apps_tab": {"kind"}}[kind]
    if set(value) != fields:
        raise RequestError("origin has fields this kind does not take")
    if kind == "chat" and not (isinstance(value["chat_id"], str) and _CHAT_ID.fullmatch(value["chat_id"])):
        raise RequestError("origin.chat_id is not a chat ID")
    if kind == "run":
        if not (isinstance(value["run_id"], str) and _RUN_ID.fullmatch(value["run_id"])):
            raise RequestError("origin.run_id is not a run ID")
        if not isinstance(value["node"], str) or not value["node"] or len(value["node"]) > 128 \
                or safepath.node_id_problem(value["node"]) is not None:
            raise RequestError("origin.node is not a node ID")
    if kind == "connection" and not (isinstance(value["connection_id"], str) and _CONN_ID.fullmatch(value["connection_id"])):
        raise RequestError("origin.connection_id is not a connection ID")
    return dict(value)


def _requester(value: Any, origin: dict[str, Any]) -> str:
    """요청자 — `agent:<id>` · `connection:<id>` · `session`. 연결 출처는 그 연결, Apps 탭은 세션이어야 한다."""
    if not isinstance(value, str):
        raise RequestError("requested_by must name the requester")
    kind, _, ident = value.partition(":")
    if origin["kind"] == "apps_tab":
        if value != SESSION_REQUESTER:
            raise RequestError("A request from the Apps tab is made by a person")
        return value
    if origin["kind"] == "connection":
        if value != f"connection:{origin['connection_id']}":
            raise RequestError("A connection's request is made by that connection")
        return value
    if kind != "agent" or not _AGENT_ID.fullmatch(ident):
        raise RequestError("requested_by must be agent:<agent id>")
    return value


def _prune(base: Path, docs: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """오래된 닫힌 요청 파일을 걷는다 — 대기 · 승인된 요청은 그대로다. 남은 목록을 돌려준다."""
    cutoff = now - timedelta(days=KEEP_CLOSED_DAYS)
    kept = []
    for doc in docs:
        changed = _parse_time(doc.get("updated_at")) or _parse_time(doc.get("created_at"))
        if doc.get("state") in CLOSED_STATES + (FAILED,) and changed is not None and changed < cutoff:
            path = _file(base, doc["id"])
            if path is not None:
                try:
                    atomic_io.unlink(path, missing_ok=True)
                    continue
                except OSError:
                    pass
        kept.append(doc)
    return kept


def create(*, agent_id: Any, app: Any, origin: Any, requested_by: Any, reason: Any = "", scopes: Any = None,
           access: Any = READ, root: RootLike = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """대기 요청 하나를 만든다 — `{"request": 기록, "merged": 같은 대기 요청이 이미 있었나}`.

    대상 에이전트가 있는지 · 닿는지 · 요청자가 그 대상을 청할 수 있는지는 부르는 쪽(라우트 · 다리 · Del 도구)이 먼저 잰다. 여기서는 꼴 ·
    카탈로그 · 합치기 · 상한만 본다. 거절은 `RequestError`."""
    if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id):
        raise RequestError("agent_id must be the ID of a registered agent")
    app_doc = _catalog_app(app)
    level = access_of(access)
    if level != WRITE and (app_doc.get("safety") or {}).get("paid"):
        raise RequestError(PAID_NEEDS_WRITE, 409)
    chosen = normalize_scopes(app_doc, scopes, level)
    text = _reason(reason)
    where = _origin(origin)
    who = _requester(requested_by, where)
    base = _root(root)
    moment = _now(now)
    with _locked(base):
        docs = _prune(base, [_settle(base, doc, moment) for doc in _all(base)], moment)
        waiting = [d for d in docs if d.get("state") == PENDING and d.get("requested_by") == who]
        same = next((d for d in waiting if d.get("agent_id") == agent_id and d.get("app") == app), None)
        if same is not None:
            return {"request": same, "merged": True}
        if len(waiting) >= PENDING_MAX:
            raise RequestError(TOO_MANY, 429)
        doc = {"schema": SCHEMA, "id": "apr_" + uuid.uuid4().hex, "agent_id": agent_id, "app": app,
               "scopes": chosen, "access": level, "reason": text, "origin": where, "requested_by": who,
               "state": PENDING, "created_at": _stamp(moment), "expires_at": _stamp(moment + timedelta(seconds=TTL_SEC)),
               "updated_at": _stamp(moment)}
        _write(base, doc)
    _audit("apps.request", "App connection requested", doc, base)
    return {"request": doc, "merged": False}


def record_human(*, agent_id: Any, app: Any, scopes: list[str], session: str, connected: bool = False, turned_on: bool = False,
                 root: RootLike = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """사람이 Apps 에서 한 로그인(`Sign in`) — 요청 만들기와 승인이 한 동작이다(PRD §3.3). 감사에는 둘 다 남는다.

    대상 · 앱 · 범위는 부르는 쪽이 연결 기록에서 읽어 이미 잰 값이다. 만든 요청은 `approved` 이고, 연결이 이미 쓸 수 있으면(`connected`)
    처음부터 `connected` 로 태어난다 — 사람의 결정을 기다리는 틈이 없다. `turned_on` 은 이 로그인이 꺼진 연결을 켰다는 표지다(`approving`)."""
    if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id) or not isinstance(app, str) or not _APP_ID.fullmatch(app):
        raise RequestError("Invalid app or agent id")
    if not isinstance(scopes, list) or not all(isinstance(s, str) and _SCOPE.fullmatch(s) for s in scopes):
        raise RequestError("scopes must be a list of the app's scope names")
    base = _root(root)
    moment = _now(now)
    doc = {"schema": SCHEMA, "id": "apr_" + uuid.uuid4().hex, "agent_id": agent_id, "app": app, "scopes": list(scopes),
           "access": WRITE, "reason": "", "origin": {"kind": "apps_tab"}, "requested_by": SESSION_REQUESTER,
           "state": CONNECTED if connected else APPROVED, "created_at": _stamp(moment),
           "expires_at": _stamp(moment + timedelta(seconds=TTL_SEC)),
           "updated_at": _stamp(moment), "decided_at": _stamp(moment), "decided_by": _tail(session)}
    if turned_on and not connected:
        doc["turned_on"] = True
    with _locked(base):
        _write(base, doc)
    _audit("apps.request", "App sign-in started in Apps", doc, base)
    _audit("apps.approve", "App connection approved", doc, base)
    return doc


# ── 결정 ─────────────────────────────────────────────────────────────────────

def _tail(session: Any) -> str:
    """승인한 세션의 꼬리(8 자) — 기록에는 세션 열쇠 전체를 싣지 않는다."""
    text = str(session or "")[:8]
    return text if _SESSION_TAIL.fullmatch(text) else ""


def _change(request_id: Any, allowed: tuple[str, ...], change: Callable[[dict[str, Any], datetime], dict[str, Any]], *,
            root: RootLike, now: Optional[datetime]) -> dict[str, Any]:
    """잠금 안에서 다시 읽고(기한 판정 포함) 허락된 상태일 때만 바꾼다."""
    base = _root(root)
    moment = _now(now)
    path = _file(base, request_id)
    if path is None or not path.is_file():
        raise RequestError(NOT_FOUND, 404)
    with _locked(base):
        doc = _load(path)
        if doc is None:
            raise RequestError(NOT_FOUND, 404)
        doc = _settle(base, doc, moment)
        if doc["state"] == EXPIRED:
            raise RequestError(EXPIRED_TEXT, 409)
        if doc["state"] not in allowed:
            raise RequestError(DECIDED, 409)
        updated = change(dict(doc), moment)
        updated["updated_at"] = _stamp(moment)
        _write(base, updated)
    return updated


@contextmanager
def approving(request_id: Any, *, session: str, connected: bool = False, turned_on: bool = False, root: RootLike = None,
              now: Optional[datetime] = None) -> Iterator[dict[str, Any]]:
    """사람의 `Connect` 결정을 그 승인이 바꾸는 연결과 한 잠금 안에 둔다 — 첫 확인 뒤에 이긴 Deny 가 연결을 켜게 두지 않는다(리뷰 e1296d9a 의 P1).

    요청 잠금 안에서 다시 읽고(기한 판정 포함) 아직 승인할 수 있을 때만 결정을 쓴 뒤 안으로 들어간다 — 승인이 곧바로 연결하면(자격이 필요 없는
    앱 · 키링에 자격이 있는 연결) `connected`, 로그인이 이어지면 `approved` 다. `turned_on` 은 이 승인이 꺼져 있던(없던) 연결을 켰다는 표지이고 한
    번 서면 남는다(Try again 이 지우지 않는다) — 로그인이 끝나기 전의 Deny 가 그 연결을 다시 끈다(`app_connections.deny_request`). 그 사이 Deny ·
    끊기의 정리가 이겼으면 들어가지 않는다 — `RequestError`(`DECIDED` · `EXPIRED_TEXT` · `NOT_FOUND`). 안에서 예외가 나면 같은 잠금 안에서 요청을
    원래대로 되돌리고 예외를 그대로 올린다. 부르는 쪽(`app_connections.attach`)이 연결 기록 잠금을 먼저 쥔다(모듈 머리의 잠금 순서)."""
    base = _root(root)
    moment = _now(now)
    path = _file(base, request_id)
    if path is None or not path.is_file():
        raise RequestError(NOT_FOUND, 404)
    with _locked(base):
        doc = _load(path)
        if doc is None:
            raise RequestError(NOT_FOUND, 404)
        doc = _settle(base, doc, moment)
        if doc["state"] == EXPIRED:
            raise RequestError(EXPIRED_TEXT, 409)
        if doc["state"] not in APPROVABLE:
            raise RequestError(DECIDED, 409)
        decided = {key: value for key, value in doc.items() if key != "failure"}
        decided.update(state=CONNECTED if connected else APPROVED, decided_at=_stamp(moment), decided_by=_tail(session),
                       updated_at=_stamp(moment))
        if turned_on and not connected:
            decided["turned_on"] = True
        _write(base, decided)
        try:
            yield decided
        except BaseException:
            try:
                _write(base, doc)
            except Exception:  # noqa: BLE001 — 되돌리지 못하면 요청은 결정된 채 남는다(연결 기록은 부르는 쪽이 쓰지 않았다)
                pass
            raise
    _audit("apps.approve", "App connection approved", decided, base)


def approve(request_id: Any, *, session: str, root: RootLike = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """사람의 `Connect` — 대기 · 로그인 중 · 실패한 요청을 `approved` 로. 세션 확인은 라우트가 먼저 한다(`api_auth.require_session`).

    연결을 바꾸지 않는 결정만이다 — 승인 라우트는 연결을 켜는 일과 이 결정을 한 잠금에 묶는 `approving` 을 `app_connections.attach` 안에서 쓴다."""
    with approving(request_id, session=session, root=root, now=now) as doc:
        pass
    return doc


def note_text(note: Any) -> str:
    """Deny 의 사유 — 사람이 쓴 글이고 `NOTE_MAX` 자 안의 글만 받는다. 아니면 `RequestError`(400). 연결을 바꾸기 전에 먼저 잰다(`deny_request`)."""
    if note is None:
        return ""
    if not isinstance(note, str) or len(note.strip()) > NOTE_MAX or any(ord(c) < 32 and c not in "\n\t" for c in note):
        raise RequestError(f"The note must be plain text under {NOTE_MAX} characters")
    return note


def deny(request_id: Any, *, by: dict[str, Any], note: Any = "", root: RootLike = None,
         now: Optional[datetime] = None) -> dict[str, Any]:
    """사람의 `Deny` — 대기 · 로그인 중 · 실패한 요청을 `denied` 로. 사유(`note`)는 사람이 쓴 글이고 글로만 그린다.

    요청만 바꾼다. 승인이 켠 연결을 함께 끄는 Deny 는 `app_connections.deny_request` 가 연결 기록 잠금 안에서 이것을 부른다."""
    note = note_text(note)
    proof = by if isinstance(by, dict) else {}

    def change(doc: dict[str, Any], moment: datetime) -> dict[str, Any]:
        doc.update(state=DENIED, decided_at=_stamp(moment),
                   decided_by=_tail(proof.get("session")) or str(proof.get("by") or "")[:8])
        if note.strip():
            doc["note"] = note.strip()
        doc.pop("failure", None)
        return doc

    doc = _change(request_id, DENIABLE, change, root=root, now=now)
    _audit("apps.deny", "App connection denied", doc, _root(root))
    return doc


def finish(request_id: Any, state: str, *, code: Optional[str] = None, root: RootLike = None,
           now: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    """로그인의 끝 — `approved` 요청을 `connected` · `failed` · `cancelled` 로. 그 사이 다른 결정이 났으면(끊기 · 거절) 그대로 두고 None.

    `code` 는 실패 · 취소의 짧은 사유 코드다(감사 · 화면용, 값이 아니다)."""
    if state not in (CONNECTED, FAILED, CANCELLED):
        raise ValueError("finish takes connected, failed or cancelled")
    try:
        def change(doc: dict[str, Any], moment: datetime) -> dict[str, Any]:
            doc["state"] = state
            if state == CONNECTED:
                doc.pop("failure", None)
            elif code:
                doc["failure"] = re.sub(r"[^a-z0-9_]", "_", str(code).lower())[:40]
            return doc

        return _change(request_id, (APPROVED,), change, root=root, now=now)
    except RequestError:
        return None


@contextmanager
def committing(request_id: Any, *, root: RootLike = None, now: Optional[datetime] = None) -> Iterator[dict[str, Any]]:
    """로그인의 마지막 확정(키링 쓰기)을 사람의 결정과 한 잠금 안에 둔다 — 마지막 상태 확인 뒤에 온 Deny 가 자격을 남기지 못하게(PRD §6.2).

    요청 잠금 안에서 요청이 아직 `approved` 인지 보고 `connected` 로 쓴 뒤 안으로 들어간다. 그 사이에 온 Deny · 승인 · 끊기의 정리는 이 잠금을
    기다렸다가 `DECIDED` 로 진다 — 확정이 이겼다. 안에서 예외가 나면 같은 잠금 안에서 요청을 원래(`approved`)로 되돌리고 예외를 그대로 올린다
    (실패 처리는 부르는 쪽이 한다). 요청이 없거나 `approved` 가 아니면 들어가지 않는다 — `RequestError`(`NOT_FOUND` · `DECIDED`), Deny 가 먼저
    이겼다. 잠금을 못 잡으면 `RequestError(BUSY)`. 부르는 쪽(`app_connections.commit_secret`)이 연결 기록 잠금을 먼저 쥔다(모듈 머리의 잠금 순서).
    안에서는 키링 쓰기와 기록 저장만 한다."""
    base = _root(root)
    moment = _now(now)
    path = _file(base, request_id)
    if path is None or not path.is_file():
        raise RequestError(NOT_FOUND, 404)
    with _locked(base):
        doc = _load(path)
        if doc is None:
            raise RequestError(NOT_FOUND, 404)
        doc = _settle(base, doc, moment)
        if doc["state"] != APPROVED:
            raise RequestError(DECIDED, 409)
        done = {key: value for key, value in doc.items() if key != "failure"}
        done.update(state=CONNECTED, updated_at=_stamp(moment))
        _write(base, done)
        try:
            yield done
        except BaseException:
            try:
                _write(base, doc)
            except Exception:  # noqa: BLE001 — 되돌리지 못하면 요청은 connected 로 남는다(자격은 부르는 쪽이 이미 걷었다)
                pass
            raise


# ── 끊기 · 지우기 뒤의 정리(PRD §6.2 — MK3 가 `app_connections.close` 에 잇는다) ─────────────────

_ON_CLOSED: list[Callable[[str, str], None]] = []


def on_closed(hook: Callable[[str, str], None]) -> Callable[[str, str], None]:
    """같은 프로세스에서 끊기 · 지우기를 알아야 하는 쪽(열린 로그인 `state` 를 쥔 `app_sign_in`)이 붙는다."""
    if hook not in _ON_CLOSED:
        _ON_CLOSED.append(hook)
    return hook


def closed(agent_id: str, app: str, *, root: RootLike = None, now: Optional[datetime] = None) -> list[str]:
    """그 (에이전트, 앱)의 연결이 끊기거나 지워졌다 — 로그인 중 · 실패한 요청을 `cancelled` 로 닫고 같은 프로세스의 열린 로그인을 지운다.

    대기 요청은 그대로 둔다(사람이 아직 보지 않았다). 닫은 요청 id 를 돌려준다. 이 정리가 늦거나 빠져도 마지막 문은 확정
    (`commit_secret`)의 세대 대조다 — 그래서 여기서 나는 실패는 끊기를 깨지 않게 부르는 쪽이 삼킨다."""
    for hook in list(_ON_CLOSED):
        try:
            hook(agent_id, app)
        except Exception:  # noqa: BLE001 — 정리 하나가 다른 정리를 막지 않는다
            pass
    base = _root(root)
    moment = _now(now)
    done: list[dict[str, Any]] = []
    with _locked(base):
        for doc in _all(base):
            if doc.get("agent_id") == agent_id and doc.get("app") == app and doc.get("state") in (APPROVED, FAILED):
                updated = {**doc, "state": CANCELLED, "failure": "connection_closed", "updated_at": _stamp(moment)}
                _write(base, updated)
                done.append(updated)
    for doc in done:
        _audit("apps.sign_in", "App sign-in cancelled", doc, base, reason="cancelled")
    return [doc["id"] for doc in done]

"""잠근 기억과 읽기 허락(D785) — 조직 · Workspace 기억 가운데 사람이 잠근 것은 에이전트가 허락을 받아야 읽는다.

**잠그면 글이 자리를 옮긴다.** 검색 · 꾸러미 · 그래프 · 이력 · 벡터가 읽는 행(`memory_entries` · `memory_revisions`)에서 글을 빼 `memory_sealed` 로 옮기고, 판의 `body_hash` 자리에는
무작위 토큰을 둔다. 그래서 그 길들 가운데 하나가 잠금을 잊어도 내줄 글이 없다. 토큰은 글의 해시가 아니다 — 해시면 짐작한 글이 맞는지 잴 수 있다. 글을 암호로 잠그지는 않는다: 이 PC 의
같은 계정으로 도는 프로그램은 열쇠에도 닿으므로 막는 것이 없고, 열쇠를 잃으면 글만 사라진다(D163 과 같은 한계다).

**글로 가는 문은 둘이다.** 화면 앞의 사람(`Caller.present`)은 그 자리를 읽을 수 있으면 본다. 에이전트는 id 로 읽는 `MemoryStore.read` 하나이고, 이 세션 · 이 에이전트에게 살아 있는 허락이
있을 때만이다. 검색 · 꾸러미는 글 대신 이름만 알린다(`names`). 찾는 말은 이름과만 견주고 글과는 견주지 않는다 — 무엇이 들었는지 재어 보는 길이 되지 않는다.

**묻고 답하기.** 에이전트가 이유를 적어 묻고(`ask`) 그 자리를 고칠 수 있는 사람(주인 · Editor)이 앱에서 답한다(`decide`).
- `allow` 는 그 세션 · 그 에이전트에게 `GRANT_FOR` 동안이다. `always` 는 그 에이전트에게 거둘 때까지다(줄의 `session_key` 가 `*`). `refuse` 는 거절, `end` 는 준 허락을 거둔다.
- 답이 없는 요청은 `WAIT_FOR` 뒤에 끝난다. 거절당했거나 거둬진 뒤 `QUIET_FOR` 동안은 같은 요청이 사람에게 다시 가지 않는다. 한 세션이 답을 기다리는 요청은 `WAITING_MAX` 개까지다.
- 잠금을 풀면 그 기억의 요청과 허락은 모두 지운다 — 다시 잠갔을 때 옛 허락이 살아 있지 않게.

세션은 대화(`chat:` · `engine:`) 하나 또는 run 하나다 — 한 run 의 여러 노드는 같은 세션이고, 에이전트가 다르면 따로 묻는다. 글은 감사에도 요청에도 싣지 않는다(id 뿐이다).

**읽은 글이 다른 기억이 되지 않는다.** 허락을 받아 읽은 세션은 `opened` 가 답하고, 자동 저장(`capture`)은 그런 세션의 글을 남기지 않는다. 그 세션이 스스로 저장하는 기억은 연 글을 옮겨 적었으면
거절한다(`refuse_copy`). 말을 바꿔 적은 것까지 알아보지는 못한다.
"""
from __future__ import annotations

import re
import secrets
import unicodedata
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Optional, Sequence

import sqlalchemy as sa

from backend.db import memory_access as A
from backend.db import memory_entries as E
from backend.db import memory_revisions as R
from backend.db import memory_sealed as Z
from backend.db import memory_vectors as V
from backend.memory import database as memdb
from backend.memory import jobs, policy, revisions
from backend.memory.models import (CORE_SCOPES, LOCK_NAME_MAX, REASON_MAX, Caller, MemoryConflict, MemoryDenied, MemoryInvalid, MemoryLocked,
                                   MemoryNotFound, MemoryQuotaExceeded, MemoryRequestError, body_hash, is_echo)

SEALED = "sealed:"
ALWAYS = "*"
CHAT = "engine:"                   # Chat 의 대화의 세션 열쇠 앞글자(`chat_engine.thread_task`)
GRANT_FOR = timedelta(hours=8)
WAIT_FOR = timedelta(hours=24)
QUIET_FOR = timedelta(hours=1)
KEEP = timedelta(days=30)          # 끝난 요청을 두는 기간 — 사람이 되짚어 볼 만큼
WAITING_MAX = 10
NAMES_MAX = 10
#: 사람의 화면이 한 번에 읽는 잠근 기억의 수 — 찾는 말을 재는 자리라 색인 없이 훑는다
ROWS_MAX = 200
DECISIONS = ("allow", "always", "refuse", "end")
_ACCESS_ID = re.compile(r"macc_[0-9a-f]{32}")

ONLY_SHARED = "Only workspace and organization memories can be locked"
APP_ONLY = "Open Nabla to do this: it needs a person signed in to the app"
UNLOCK_FIRST = "This memory is locked. Unlock it before you change its text"
NOT_LOCKED = "This memory is not locked. Read it with memory_read"
NO_SESSION = "This session cannot ask for a locked memory"
TOO_MANY = f"{WAITING_MAX} requests of this session are already waiting for an answer. Wait for those first"
REPEATS = "This repeats a memory that a person locked, so it was not saved. Leave that out and save only what you found yourself"

#: 잠근 글의 한 문장 · 글 전체로 볼 최소 길이(기호를 턴 글자 수) — 이보다 짧은 조각은 어느 글에나 있다
_SENTENCE_MIN, _WHOLE_MIN = 16, 6
_SENTENCES = re.compile(r"[.!?。！？]\s|\n")
_FIGURE = re.compile(r"\d(?:[\d,._-]*\d)?")


def check_name(value: Any) -> str:
    """에이전트에게 보이는 이름 — 한 줄이고 비울 수 없다. 이름이 없으면 에이전트가 무엇을 청할지 모른다."""
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text or not text.isprintable() or len(text) > LOCK_NAME_MAX:
        raise MemoryInvalid(f"name must be one line of 1 to {LOCK_NAME_MAX} characters. Agents see it in place of the text")
    return text


def check_reason(value: Any) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text or len(text) > REASON_MAX:
        raise MemoryInvalid(f"reason must be 1 to {REASON_MAX} characters: say what you need this memory for")
    return text


def _require_present(caller: Caller) -> None:
    if caller.is_agent or not caller.present:
        raise MemoryDenied(APP_ONLY)


def checked(caller: Caller, name: Any) -> str:
    """저장하면서 잠그는 쓰기(`MemoryStore.write`)의 앞문 — 화면 앞의 사람이고 이름이 맞는가."""
    _require_present(caller)
    return check_name(name)


def session_key(caller: Caller) -> Optional[str]:
    """허락이 묶이는 세션 — run 의 노드는 그 run, 대화는 그 대화다."""
    session = caller.session_id or ""
    if caller.run_id and (not session or session.startswith("run:")):
        return f"run:{caller.run_id}"
    return session or None


def _always_key(owner_id: Optional[str]) -> str:
    """늘 허락한 줄의 세션 칸 — 같은 에이전트라도 다른 사람의 일에는 그 허락이 가지 않는다."""
    return ALWAYS + (f":{owner_id}" if owner_id else "")


# ── 글을 옮긴다 ────────────────────────────────────────────────────
def _seal(c: sa.Connection, mid: str) -> None:
    """모든 판의 글을 `memory_sealed` 로 옮긴다. 같은 글의 판은 토큰 하나를 나눈다. 벡터와 아직 돌지 않은 작업도 걷는다(공유 자리에는 원래 없다 — D598)."""
    tokens: dict[str, str] = {}
    for row in c.execute(sa.select(R.c.revision_id, R.c.body).where(R.c.memory_id == mid, R.c.body.is_not(None))).all():
        token = tokens.get(row.body)
        if token is None:
            token = tokens[row.body] = SEALED + secrets.token_hex(16)
            c.execute(sa.insert(Z).values(memory_id=mid, token=token, body=row.body))
        c.execute(sa.update(R).where(R.c.revision_id == row.revision_id).values(body=None, body_hash=token))
    c.execute(sa.update(E).where(E.c.id == mid).values(body="", body_hash=""))


def _unseal(c: sa.Connection, mid: str) -> None:
    for row in c.execute(sa.select(Z).where(Z.c.memory_id == mid)).all():
        c.execute(sa.update(R).where(R.c.memory_id == mid, R.c.body_hash == row.token).values(body=row.body, body_hash=body_hash(row.body)))
    c.execute(sa.delete(Z).where(Z.c.memory_id == mid))


def texts(c: sa.Connection, ids: Iterable[str]) -> dict[tuple[str, str], str]:
    """(기억, 토큰) → 글. 부르는 쪽이 먼저 읽을 수 있는지 잰다."""
    wanted = list(dict.fromkeys(ids))
    out: dict[tuple[str, str], str] = {}
    for start in range(0, len(wanted), revisions.MANY):
        for row in c.execute(sa.select(Z).where(Z.c.memory_id.in_(wanted[start:start + revisions.MANY]))):
            out[(row.memory_id, row.token)] = row.body
    return out


def fill(c: sa.Connection, rows: Sequence[Any]) -> list[Any]:
    """잠근 행에 글을 되돌려 얹은 행들 — **읽어도 된다고 판정한 호출자에게 답을 짓는 자리에서만** 부른다. 잠근 행이 없으면 묻지 않고 그대로 돌려준다."""
    sealed = [row.id for row in rows if policy.locked(row)]
    if not sealed:
        return list(rows)
    found = texts(c, sealed)
    out: list[Any] = []
    for row in rows:
        if policy.locked(row):
            data = dict(getattr(row, "_mapping", None) or vars(row))
            row = SimpleNamespace(**{**data, "body": found.get((row.id, row.body_hash or ""))})
        out.append(row)
    return out


# ── 읽는 문 ────────────────────────────────────────────────────────
def _live(now: datetime) -> sa.ColumnElement:
    return sa.or_(A.c.expires_at.is_(None), A.c.expires_at > now)


def _grant(c: sa.Connection, caller: Caller, mid: str, now: datetime) -> Optional[sa.Row]:
    """이 에이전트에게 살아 있는 허락 — 이 세션의 것이거나 늘 허락한 것이다. 주인이 다르면 남의 허락이다."""
    session = session_key(caller)
    if not caller.is_agent or session is None:
        return None
    owner = A.c.owner_id.is_(None) if caller.owner_id is None else A.c.owner_id == caller.owner_id
    return c.execute(sa.select(A).where(A.c.memory_id == mid, A.c.state == "allowed", A.c.agent_id == (caller.agent_id or ""), owner, _live(now),
                                        A.c.session_key.in_((session, _always_key(caller.owner_id)))).order_by(A.c.session_key).limit(1)).first()


def require_read(c: sa.Connection, caller: Caller, row: Any, now: datetime) -> None:
    """id 로 읽는 길의 판정 — 범위의 규칙(`policy`)을 지난 다음, 잠겨 있으면 이 에이전트에게 살아 있는 허락이 있어야 한다. 쓰기 트랜잭션 안에서 부른다(처음 읽은 때를 적는다)."""
    try:
        policy.policy(row.scope).require_read(caller, row)
    except MemoryLocked:
        grant = _grant(c, caller, row.id, now)
        if grant is None:
            raise
        # 이 세션이 읽었다는 표지는 이 세션의 줄에 남긴다 — 늘 허락한 줄은 여러 세션이 나누므로 그 줄의 표지로는 어느 대화가 읽었는지 모른다
        session = session_key(caller)
        if grant.session_key == session:
            if grant.used_at is None:
                c.execute(sa.update(A).where(A.c.access_id == grant.access_id).values(used_at=now))
        elif c.execute(sa.update(A).where(A.c.memory_id == row.id, A.c.session_key == session, A.c.agent_id == (caller.agent_id or ""))
                       .values(used_at=now)).rowcount == 0:
            _add(c, caller, row.id, "", now, state="ended", used_at=now, decided_at=now)


def _flat(text: str) -> str:
    """견주는 꼴 — 글자와 숫자만 남긴다. 따옴표 · 마크다운 · 대소문자만 바꿔 옮긴 글도 같은 글이다."""
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def _figures(text: str) -> set[str]:
    """세 자리가 넘는 숫자(자릿점을 뗀 꼴) — 값 · 한도 · 번호처럼 말을 바꿔도 그대로 남는 것이다. 연도로 읽히는 네 자리는 흔해서 뺀다."""
    found = (re.sub(r"\D", "", one) for one in _FIGURE.findall(text))
    return {n for n in found if len(n) >= 3 and not (len(n) == 4 and n[:2] in ("19", "20"))}


def _repeats(text: str, sealed: str) -> bool:
    """`text` 가 잠근 글을 옮겨 적었는가 — 같은 글이거나, 그 문장 하나나 그 글의 숫자가 그대로 들었다."""
    if is_echo(text, sealed):
        return True
    plain, whole = f" {_flat(text)}", _flat(sealed)
    parts = [whole] if len(whole) >= _WHOLE_MIN else []
    parts += [part for one in _SENTENCES.split(sealed) if len(part := _flat(one)) >= _SENTENCE_MIN]
    return any(f" {part}" in plain for part in parts) or not _figures(sealed).isdisjoint(_figures(text))


def refuse_copy(c: sa.Connection, caller: Caller, text: str) -> None:
    """이 세션이 허락을 받아 연 잠근 글을 다른 기억으로 옮겨 적는 쓰기를 거절한다 — 옮긴 글은 잠겨 있지 않아 다른 에이전트가 허락 없이 찾는다. 이어서 도는 run 은 앞 run 이 연 것도 함께 잰다.
    잠근 글을 연 적이 없는 세션은 짧은 조회 하나로 지난다."""
    if not caller.is_agent:
        return
    sessions = {key for key in (session_key(caller), *caller.task_ids) if key and key.startswith(("run:", "chat:", "engine:"))}
    if not sessions:
        return
    read = c.execute(sa.select(A.c.memory_id).where(A.c.session_key.in_(sorted(sessions)), A.c.used_at.is_not(None)).distinct()).scalars().all()
    if read and any(_repeats(text, sealed) for sealed in texts(c, read).values()):
        raise MemoryDenied(REPEATS)


def opened(store: Any, sessions: Iterable[str]) -> bool:
    """이 세션들(`session_key` 의 꼴 — `run:<id>` · `engine:<id>`) 가운데 하나라도 허락을 받아 잠근 기억을 읽었는가 — 그 글이 답에 섞였을 수 있으므로 자동 저장이 그 대화 · run 을 건너뛴다.
    이어서 도는 run 은 앞 run 들도 함께 묻는다(같은 벤더 세션이 앞의 글을 들고 있다)."""
    with store.engine().connect() as c:
        return c.execute(sa.select(A.c.access_id).where(A.c.session_key.in_(sorted(set(sessions))), A.c.used_at.is_not(None)).limit(1)).first() is not None


# ── 잠그기 · 풀기 ──────────────────────────────────────────────────
def lock_in_tx(c: sa.Connection, store: Any, caller: Caller, row: Any, name: str, now: datetime) -> None:
    """잠근 머리 행 하나를 잠근다. 이미 잠겼으면 이름만 바꾼다. 후보였으면 확정한다 — 사람이 읽고 잠근 글이고, 후보로 두면 쓰이지 않는 동안 쇠퇴가 치운다."""
    if row.scope in CORE_SCOPES:
        raise MemoryInvalid(ONLY_SHARED)
    pol = policy.policy(row.scope)
    if not pol.can_manage(caller, row):
        raise MemoryDenied(pol.change_refusal(caller))
    if row.purged_at is not None or row.status == "retired":
        raise MemoryInvalid("A retired memory cannot be locked. Restore it first")
    values: dict[str, Any] = {"locked_name": name, "updated_at": now}
    if not policy.locked(row):
        if row.status == "inferred":
            version = int(row.version) + 1
            revision = revisions.snapshot(c, store._revision_to_change(c, row, now), status="confirmed", version=version, operation="status",
                                          recorded_at=revisions.commit_time(c, row.id, now), actor=store._provenance(caller, row.task_id, now))
            values.update(status="confirmed", version=version, latest_revision_id=revision)
        _seal(c, row.id)
        jobs.cancel_for(c, row.id, now=now)
        if store.vectors_ready(c):
            c.execute(sa.delete(V).where(V.c.memory_id == row.id))
        values.update(locked_at=now, locked_by=caller.owner_id)
    c.execute(sa.update(E).where(E.c.id == row.id).values(**values))


def set_lock(store: Any, caller: Caller, mid: Any, *, locked: Any, name: Any = None, scopes: Optional[Sequence[str]] = None) -> dict[str, Any]:
    """그 자리를 고칠 수 있는 사람이 앱에서 잠그거나 푼다."""
    _require_present(caller)
    if not isinstance(locked, bool):
        raise MemoryInvalid("locked must be true or false")
    wanted = check_name(name) if locked else None
    now = store.now()
    with memdb.writing(store.engine()).begin() as c:
        row = store._row(c, mid, lock=True, scopes=scopes)
        pol = policy.policy(row.scope)
        pol.require_read(caller, row)
        if locked:
            lock_in_tx(c, store, caller, row, wanted or "", now)
        else:
            if not pol.can_manage(caller, row):
                raise MemoryDenied(pol.change_refusal(caller))
            if policy.locked(row):
                _unseal(c, row.id)
                c.execute(sa.delete(A).where(A.c.memory_id == row.id))
                revisions.project(c, row.id, now, row.latest_revision_id, locked_at=None, locked_by=None, locked_name=None, updated_at=now)
        entry = store._entry(fill(c, [store._shown(c, row.id, now)])[0], now)
    record(store, "memory_locked" if locked else "memory_unlocked", caller, row, summary=f"Memory {'locked' if locked else 'unlocked'} ({row.scope})")
    return entry


# ── 묻기 ───────────────────────────────────────────────────────────
def _add(c: sa.Connection, caller: Caller, mid: str, reason: str, now: datetime, *, state: str = "waiting", **values: Any) -> dict[str, Any]:
    row = {"access_id": "macc_" + uuid.uuid4().hex, "memory_id": mid, "session_key": session_key(caller), "agent_id": caller.agent_id or "",
           "owner_id": caller.owner_id, "run_id": caller.run_id, "reason": reason, "state": state, "asked_at": now, "decided_at": None,
           "decided_by": None, "expires_at": now + WAIT_FOR if state == "waiting" else None, "used_at": None, **values}
    c.execute(sa.insert(A).values(**row))
    return row


def _answer(row: Any, state: str, expires_at: Optional[datetime]) -> dict[str, Any]:
    return {"id": row.id, "name": row.locked_name, "scope": row.scope, "state": state, "expires_at": _iso(expires_at)}


def _standing(found: Any, now: datetime) -> Optional[str]:
    """요청 한 줄이 지금 말하는 것 — `waiting` · `allowed` · `refused`, 다시 물어도 되면 None."""
    if found is None:
        return None
    if found.state in ("waiting", "allowed"):
        ends = revisions.aware(found.expires_at)
        return found.state if ends is None or ends > now else None
    decided = revisions.aware(found.decided_at)
    # 거둔 허락도 사람의 답이다. 읽은 표지로만 선 줄(이유가 없다)은 사람이 거절한 것이 아니다
    return "refused" if found.reason and decided is not None and now - decided < QUIET_FOR else None


def ask(store: Any, caller: Caller, mid: Any, reason: Any) -> dict[str, Any]:
    """에이전트가 잠근 기억을 읽게 해 달라고 청한다. 같은 청을 되풀이해도 한 줄이고, 답은 지금의 상태다(`allowed` 면 바로 읽을 수 있다)."""
    if not caller.is_agent:
        raise MemoryDenied("Only an agent asks to read a locked memory. A person reads it in the Nabla app")
    text = check_reason(reason)
    session = session_key(caller)
    if session is None:
        raise MemoryDenied(NO_SESSION)
    now = store.now()

    def look(c: sa.Connection, *, lock: bool) -> tuple[Any, Optional[Any], Optional[dict[str, Any]]]:
        row = store._row(c, mid, lock=lock)
        try:
            policy.policy(row.scope).require_read(caller, row)
        except MemoryLocked:
            pass
        else:
            raise MemoryInvalid(NOT_LOCKED)
        granted = _grant(c, caller, row.id, now)
        if granted is not None:
            return row, granted, _answer(row, "allowed", granted.expires_at)
        found = c.execute(sa.select(A).where(A.c.memory_id == row.id, A.c.session_key == session, A.c.agent_id == (caller.agent_id or ""))).first()
        standing = _standing(found, now)
        return row, found, _answer(row, standing, found.expires_at if standing != "refused" else None) if standing else None

    # 답을 기다리며 되풀이해 부르는 길이다 — 이미 선 요청이면 쓰지 않고 답한다
    with store.engine().connect() as c:
        _row, _found, standing = look(c, lock=False)
    if standing is not None:
        return standing
    with memdb.writing(store.engine()).begin() as c:
        row, found, standing = look(c, lock=True)
        if standing is not None:
            return standing
        waiting = c.execute(sa.select(sa.func.count()).select_from(A).where(A.c.session_key == session, A.c.state == "waiting", _live(now))).scalar()
        if int(waiting or 0) >= WAITING_MAX:
            raise MemoryQuotaExceeded(TOO_MANY)
        expires = now + WAIT_FOR
        if found is None:
            _add(c, caller, row.id, text, now)
        else:
            c.execute(sa.update(A).where(A.c.access_id == found.access_id).values(state="waiting", reason=text, asked_at=now, decided_at=None, decided_by=None,
                                                                                 expires_at=expires, run_id=caller.run_id, owner_id=caller.owner_id))
    record(store, "memory_access_asked", caller, row, summary=f"Agent asked to read a locked memory ({row.scope})")
    return _answer(row, "waiting", expires)


# ── 답하기 ─────────────────────────────────────────────────────────
def decide(store: Any, caller: Caller, access_id: Any, decision: Any) -> dict[str, Any]:
    """사람의 답(모듈 설명). 이미 답했거나 기한이 지난 요청은 409 다 — 화면이 목록을 다시 읽는다."""
    _require_present(caller)
    if decision not in DECISIONS:
        raise MemoryInvalid("decision must be allow, always, refuse or end")
    if not isinstance(access_id, str) or not _ACCESS_ID.fullmatch(access_id):
        raise MemoryNotFound("No request with that id")
    now = store.now()
    with memdb.writing(store.engine()).begin() as c:
        found = c.execute(sa.select(A).where(A.c.access_id == access_id).with_for_update()).first()
        if found is None:
            raise MemoryNotFound("No request with that id")
        row = store._row(c, found.memory_id)
        pol = policy.policy(row.scope)
        pol.require_read(caller, row)
        if not pol.can_manage(caller, row):
            raise MemoryDenied(pol.change_refusal(caller))
        standing = _standing(found, now)
        if standing != ("allowed" if decision == "end" else "waiting"):
            raise MemoryConflict("This request is no longer waiting" if decision != "end" else "This permission has already ended")
        values: dict[str, Any] = {"decided_at": now, "decided_by": caller.owner_id}
        if decision == "refuse":
            values.update(state="refused", expires_at=None)
        elif decision == "end":
            values.update(state="ended", expires_at=None)
        else:
            values.update(state="allowed", expires_at=now + GRANT_FOR)
        c.execute(sa.update(A).where(A.c.access_id == found.access_id).values(**values))
        if decision == "always":
            key = _always_key(found.owner_id)
            standing_row = {"reason": found.reason, "state": "allowed", "asked_at": found.asked_at, "decided_at": now, "decided_by": caller.owner_id,
                            "expires_at": None, "run_id": found.run_id, "owner_id": found.owner_id}
            same = sa.and_(A.c.memory_id == found.memory_id, A.c.session_key == key, A.c.agent_id == found.agent_id)
            if c.execute(sa.update(A).where(same).values(**standing_row)).rowcount == 0:
                c.execute(sa.insert(A).values(access_id="macc_" + uuid.uuid4().hex, memory_id=found.memory_id, session_key=key, agent_id=found.agent_id, used_at=None, **standing_row))
        elif decision == "end" and found.session_key == _always_key(found.owner_id):
            # 늘 허락한 것을 거두면 그 에이전트가 이미 연 세션의 허락도 함께 끝난다
            owner = A.c.owner_id.is_(None) if found.owner_id is None else A.c.owner_id == found.owner_id
            c.execute(sa.update(A).where(A.c.memory_id == found.memory_id, A.c.agent_id == found.agent_id, owner, A.c.state == "allowed").values(**values))
    said = {"allow": "allowed", "always": "always allowed", "refuse": "refused", "end": "ended"}[decision]
    record(store, "memory_access_decided", caller, row, summary=f"Reading a locked memory was {said} ({row.scope})", agent=found.agent_id, run_id=found.run_id)
    return {"id": access_id, "decision": decision, "state": values["state"], "memory_id": row.id}


def _chat_thread(session_key: str) -> Optional[str]:
    """Chat 의 세션이면 화면이 그 대화를 열 스레드 id — 너무 길어 엔진이 줄여 보낸 이름(`h-…`)으로는 열 수 없다."""
    thread = session_key[len(CHAT):] if session_key.startswith(CHAT) else ""
    return thread if thread and not thread.startswith("h-") else None


def listing(store: Any, caller: Caller) -> dict[str, list[dict[str, Any]]]:
    """이 사람이 답할 수 있는 요청(`waiting`)과 살아 있는 허락(`allowed`). 글은 싣지 않는다."""
    if caller.is_agent:
        raise MemoryDenied("Only a person can see these requests")
    now = store.now()
    out: dict[str, list[dict[str, Any]]] = {"waiting": [], "allowed": []}
    may: dict[str, bool] = {}
    with store.engine().connect() as c:
        rows = c.execute(sa.select(A, E.c.scope, E.c.workspace_id, E.c.org_id, E.c.locked_name, E.c.locked_at, E.c.status, E.c.purged_at)
                         .select_from(A.join(E, E.c.id == A.c.memory_id))
                         .where(A.c.state.in_(("waiting", "allowed")), _live(now), E.c.locked_at.is_not(None)).order_by(A.c.asked_at.desc()).limit(ROWS_MAX)).all()
    standing = {(row.memory_id, row.agent_id, row.owner_id) for row in rows if row.state == "allowed" and row.session_key == _always_key(row.owner_id)}
    for row in rows:
        always = row.session_key == _always_key(row.owner_id)
        if row.state == "allowed" and not always and (row.memory_id, row.agent_id, row.owner_id) in standing:
            continue                                      # 늘 허락한 줄 하나가 그 에이전트의 세션들을 대신한다
        if row.memory_id not in may:
            try:
                may[row.memory_id] = policy.policy(row.scope).can_manage(caller, row)
            except MemoryRequestError:
                may[row.memory_id] = False                # 닫힌 범위 · 못 읽는 명부의 요청은 지금 답할 수 없다
        if not may[row.memory_id]:
            continue
        out[row.state].append({
            "id": row.access_id, "state": row.state, "always": always, "reason": row.reason, "agent": row.agent_id, "person": row.owner_id,
            "run_id": row.run_id, "session": "run" if row.session_key.startswith("run:") else "chat", "asked_at": _iso(row.asked_at), "expires_at": _iso(row.expires_at),
            **({"thread_id": thread} if (thread := _chat_thread(row.session_key)) else {}),
            "memory": {"id": row.memory_id, "name": row.locked_name, "scope": row.scope,
                       **({"workspace_id": row.workspace_id} if row.workspace_id else {}), **({"org_id": row.org_id} if row.org_id else {})}})
    return out


# ── 이름과 사람의 목록 ─────────────────────────────────────────────
def _alive() -> list[sa.ColumnElement]:
    return [E.c.status != "retired", E.c.purged_at.is_(None)]


def names(c: sa.Connection, caller: Caller, scopes: Optional[Sequence[str]] = None, *, terms: Sequence[set[str]] = ()) -> tuple[list[dict[str, str]], int]:
    """이 에이전트가 닿는 자리의 잠근 기억의 이름 `NAMES_MAX` 개까지와, 싣지 못한 수. 찾는 말(`terms`)이 이름에 맞는 것이 앞에 선다 — 이름은 이 에이전트에게 이미 보이는 글이고 잠근 글과는
    견주지 않으므로 새는 것이 없다. 공유 범위를 묻지 않은 호출과 공유 범위가 닫힌 설치에서는 묻지도 않는다."""
    wanted = [s for s in (scopes or policy.enabled_scopes()) if s not in CORE_SCOPES]
    if not caller.is_agent or not wanted:
        return [], 0
    try:
        clause = policy.access_clause(caller, wanted, E, implicit=True, sealed=True)
    except MemoryRequestError:
        return [], 0
    rows = c.execute(sa.select(E.c.id, E.c.locked_name).where(clause, *_alive()).order_by(E.c.locked_name, E.c.id)).all()
    if len(rows) > NAMES_MAX and terms:
        hits = _counter(terms)
        rows = sorted(rows, key=lambda row: -hits(row.locked_name or ""))      # 같은 수면 이름순 그대로다
    return [{"id": row.id, "name": row.locked_name or "Locked memory"} for row in rows[:NAMES_MAX]], max(0, len(rows) - NAMES_MAX)


def _words(words: Iterable[str]) -> re.Pattern[str]:
    """낱말의 앞이 맞으면 맞은 것이다."""
    return re.compile("|".join(r"\b" + re.escape(word) for word in sorted(words)), re.IGNORECASE)


def _counter(terms: Sequence[set[str]]) -> Callable[[str], int]:
    """글에 맞은 찾는 낱말의 수 — `terms` 는 낱말마다의 변형 묶음이다."""
    wanted = [_words(words) for words in terms if words]
    return lambda text: sum(1 for one in wanted if one.search(text))


def matching(rows: Sequence[Any], terms: Sequence[set[str]], excluded: set[str]) -> list[Any]:
    """사람이 찾는 말에 맞는 잠근 행(글을 얹은 것) — 낱말이 많이 맞은 것부터. 잠근 글은 검색 색인에 없어 여기서 견준다. `excluded` 는 뺄 낱말이다."""
    count, unwanted = _counter(terms), _words(excluded) if excluded else None
    scored = []
    for row in rows:
        text = f"{row.locked_name or ''}\n{row.body or ''}"
        hits = count(text)
        if hits and not (unwanted and unwanted.search(text)):
            scored.append((hits, row))
    return [row for _hits, row in sorted(scored, key=lambda item: (-item[0], item[1].id))]


def prune(c: sa.Connection, now: datetime, gone: Sequence[str]) -> None:
    """쇠퇴와 같은 트랜잭션에서 — 본문을 지운 묘비의 잠근 글 · 이름 · 요청과, 끝난 지 오래된 요청을 지운다. 살아 있는 허락과, 잠근 글을 읽은 세션의 표지는 남긴다: 그 대화가 이어지는 동안
    자동 저장이 건너뛰어야 한다(`opened`)."""
    if gone:
        c.execute(sa.delete(Z).where(Z.c.memory_id.in_(gone)))
        c.execute(sa.delete(A).where(A.c.memory_id.in_(gone)))
        c.execute(sa.update(E).where(E.c.id.in_(gone), E.c.locked_at.is_not(None)).values(locked_at=None, locked_by=None, locked_name=None))
    done = sa.or_(A.c.state.in_(("refused", "ended")), sa.and_(A.c.expires_at.is_not(None), A.c.expires_at < now))
    c.execute(sa.delete(A).where(A.c.asked_at < now - KEEP, A.c.used_at.is_(None), done))


def _iso(value: Optional[datetime]) -> Optional[str]:
    at = revisions.aware(value)
    return at.isoformat(timespec="seconds").replace("+00:00", "Z") if at else None


def record(store: Any, kind: str, caller: Caller, row: Any, *, summary: str, agent: Optional[str] = None, run_id: Optional[str] = None) -> None:
    """감사 한 줄 — id 와 자리만이다. 이름 · 이유 · 글은 싣지 않는다."""
    place = {key: value for key, value in (("workspace_id", row.workspace_id), ("org_id", row.org_id)) if value}
    store._audit(kind, caller, {"id": row.id, "scope": row.scope, **place}, summary=summary, agent=agent, run_id=run_id)

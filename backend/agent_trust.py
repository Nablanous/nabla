"""같은 주인의 믿는 에이전트(D741) — 같은 소유 구역 안에서 주인이 켠 에이전트끼리는 짝을 맺지 않아도 메시지를 주고받고, 구조화 인수인계를 승인 없이 바로 적용한다.

판정은 이 파일 한 곳이다. 메일함(`network_mail.allowed_peer`)과 인수인계(`handoff_packs.auto_apply_async` · `respond_async`)가 여기서 묻는다.

- **같은 구역**(`same_partition`)은 `tenant` 가 정확히 같은 연결끼리다 — 둘 다 구역이 없는 이 PC 주인의 연결(None == None)이거나 같은 구역 문자열이다(D550 의
  소유 구역 그대로). 인수인계는 이 판정만 쓴다 - 꾸러미 저장 · Task 접근 · 기억 맥락이 구역마다 갈려 있어서다.
- **주인의 테두리**(`OWNER_TENANTS`)는 이 PC 주인의 구역들이다 — 구역 없는 로컬 범위(Hermes · 로컬 에이전트의 연결)와, Agent Hub 가 주인의 클라우드 개인 비서마다
  기억을 가르려고 만든 고정 구역(`assistants.IDS` - Grok Bot · dot · Muse · Claude Duet · Gemini, 구역 이름 = 연결 id)이다. 이 구역들은 기억만 가르고
  주인은 한 사람이다(remote-mcp 안내의 「구역은 기억만 가릅니다」). **같은 주인**(`same_owner`)은 같은 구역이거나 둘 다 테두리 안이다 - 메시지만 이 넓은 판정을 쓴다.
  테두리 밖의 구역(사람이 지은 다른 구역 - 다른 사람일 수 있다, D553.7)은 어떤 설정으로도 다른 구역과 이어지지 않는다(fail-closed). 꼴이 틀린 구역 · 철회된 연결 ·
  능력이 꺼진 연결 · 세대(`created_at`)가 바뀐 연결도 믿지 않는다. 기억 구역(D550)은 그대로다 - 메시지는 보낸 쪽이 쓴 글만 나르고 기억을 넘지 않는다.
- **믿는 에이전트**는 그 능력(`messages` · `handoffs`)을 켠 연결이다. 두 능력은 켜기가 브라우저 세션만이라(`tasks.SESSION_ONLY_CAPABILITIES`) 자리에 드는 것 자체가
  주인의 허락이다. 로스터 에이전트(이 PC 의 로컬 에이전트)는 구역 없는 연결과만 같은 주인이다 - 구역이 있는 클라우드 연결에게 로스터는 다른 구역이다.
- **정책**은 데이터 뿌리의 `config/agent-trust.json` 하나(파일 정본, DB 표 없음)다. 기본은 둘 다 켜짐 — 사람이 바라는 "내 에이전트끼리는 묻지 않고 넘긴다" 다.
  `open_messages` 를 끄면 짝을 맺은 상대에게만 메시지를 보내던 길로 돌아간다. 켜기(넓히기)는 브라우저 세션만이고 끄기는 사람 확인 문이면 된다.
  `auto_handoffs` 는 D750 로 늘 켜짐이다(`PINNED`) - 화면 스위치를 걷었고 예전 판이 저장한 참 · 거짓은 읽는 자리에서 무시한다. 저장 본문은 옛 손님을 위해 그 칸을
  여전히 받아 원본에 그대로 두지만(내려간 판이 제 값을 찾는다) 판정은 그 값을 읽지 않는다.
  파일을 읽을 수 없거나 칸의 꼴이 틀리면 그 칸은 꺼진 것으로 읽는다(넓게 읽지 않는다) - 고정된 칸도 같아서, 그때는 믿는 짝의 인계도 Inbox 의 Accept 를 기다린다.
- 자동 적용은 사람의 Accept 와 **같은 길**(`handoff_packs.decide_handoff_async`)을 지난다 — 관리 책임 CAS(`manager_revision`) · 도는 Task 의 409 · 감사 줄이 그대로다.
  실행 인계는 자식 Task 를 시작 승인 대기로 만들 뿐이다(D472 · D551) - 자동 적용이 시작 승인과 비용 문을 건너뛰지 않는다.

이 모듈은 코어(OSS)이며 FastAPI · MCP 를 최상위에서 import 하지 않는다.
"""
from __future__ import annotations

import json
import logging
import stat
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from backend import assistants, atomic_io, filelock, storage, tasks

_log = logging.getLogger("nabla.agent_trust")

#: 주인의 테두리에 드는 구역(D741) - Agent Hub 의 고정 클라우드 개인 비서가 연결 id 를 구역으로 쓴다(`connect/BotConnect.jsx`). 구역 없는 로컬 범위(None)도 테두리다
OWNER_TENANTS = frozenset(assistants.IDS)

SCHEMA = 1
FIELDS = ("auto_handoffs", "open_messages")
DEFAULTS = {"auto_handoffs": True, "open_messages": True}
#: 고정된 칸(D750) - 읽을 수 있는 정책 파일에서 이 칸은 저장된 참 · 거짓과 상관없이 이 값으로 읽는다. 못 읽거나 꼴이 틀리면 꺼짐 그대로다(fail-closed)
PINNED = {"auto_handoffs": True}
#: 정책이 적용한 결정의 행위자 — 감사(`audit.actor` 의 `system`)와 이력(`assignment_history[].by`)에 이 이름으로 남는다
POLICY_ACTOR = "trust-policy"
POLICY_NAME = "trusted_same_owner"

TRUST_SESSION_ONLY = ("Letting your assistants message or hand off to each other without asking is a browser-only choice. "
                      "Open Nabla in your browser to turn it on")
BAD_BODY = "Send auto_handoffs and/or open_messages as true or false"

# 자동 적용을 미룬 까닭 — 응답의 `auto_apply.reason` 과 감사 줄에 쓰는 낱말이다
MANUAL = "manual"                       # 정책이 꺼졌거나 주인이 낸 제안이다
FOR_OWNER = "for_owner"                 # 받는 쪽(`to` · 대상)을 적지 않은 제안 - 이어받을 에이전트가 없으니 주인에게 온 것이다
UNTRUSTED = "untrusted"                 # 받는 쪽이 같은 주인의 믿는 에이전트가 아니다(다른 구역 · 꺼짐 · 철회 · 세대 바뀜 · 로스터)
NOT_HOLDER = "not_holder"               # 보낸 연결이 그 Task 를 맡고 있지 않다(읽기 참여자는 넘기지 못한다)
TASK_RUNNING = "task_running"           # Task 가 도는 중이라 바꾸지 않았다(409 그대로)
STALE_REVISION = "stale_manager_revision"
NOT_APPLIED = "not_applied"             # 그 밖의 거절(대상이 사라졌거나 Task 를 찾지 못했다)


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ── 정책 파일 ───────────────────────────────────────────────────────────────────────────────
def _path() -> Path:
    return storage.root() / "config" / "agent-trust.json"


def _lock_path() -> Path:
    return storage.root() / "config" / "agent-trust.lock"


@contextmanager
def _lock() -> Iterator[None]:
    lp = _lock_path()
    lp.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(lp):
        yield


_UNREADABLE = {"auto_handoffs": False, "open_messages": False, "updated_at": None, "unreadable": True}
#: 정책 파일 읽기의 캐시(D741) - 판정은 연결마다 정책을 묻는데(`list_team` · 이름 찾기는 연결 수만큼) 매번 파일을 열지 않게 한다.
#: 열쇠는 경로와 파일의 stat(바뀐 시각 · 크기 · 만든 시각 · 아이노드)이라 다른 손이 고친 파일도 다음 판정에서 다시 읽고, 이 프로세스의 쓰기(`set_policy`)는 캐시를 비운다.
#: 못 읽은 결과(꺼짐)는 담지 않는다 - 잠깐의 읽기 실패가 꺼짐으로 굳지 않게
_CACHE: dict[str, Any] = {}
_CACHE_LOCK = threading.Lock()


def _parse(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _log.warning("agent trust: the policy file could not be read, so trusted assistants ask first")
        return dict(_UNREADABLE)
    if not isinstance(doc, dict):
        return dict(_UNREADABLE)
    out: dict[str, Any] = {}
    for name in FIELDS:
        value = doc.get(name, DEFAULTS[name])
        # 꼴이 틀린 칸은 꺼짐이다(넓게 읽지 않는다). 고정된 칸은 저장된 참 · 거짓을 읽지 않는다(D750)
        out[name] = PINNED.get(name, value) if isinstance(value, bool) else False
    out["updated_at"] = doc.get("updated_at") if isinstance(doc.get("updated_at"), str) else None
    return out


def _read() -> dict[str, Any]:
    """정책 원본 — 파일이 없으면 기본값(켜짐), 읽을 수 없거나 꼴이 틀리면 둘 다 꺼짐이다(넓게 읽지 않는다)."""
    path = _path()
    try:
        st = path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return {**DEFAULTS, "updated_at": None}
    except OSError:
        _log.warning("agent trust: the policy file could not be read, so trusted assistants ask first")
        return dict(_UNREADABLE)
    if not stat.S_ISREG(st.st_mode):
        return {**DEFAULTS, "updated_at": None}
    key = (str(path), st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino)
    with _CACHE_LOCK:
        hit = _CACHE.get("policy")
    if hit is not None and hit[0] == key:
        return dict(hit[1])
    out = _parse(path)
    if not out.get("unreadable"):
        with _CACHE_LOCK:
            _CACHE["policy"] = (key, dict(out))
    return out


def _forget() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def policy() -> dict[str, Any]:
    """지금 정책 — `{auto_handoffs, open_messages, updated_at}`. 판정이 부를 때마다 파일의 stat 을 잰다(사람이 끈 것이 바로 듣는다 - `_read` 의 캐시는 stat 이 같을 때만)."""
    return _read()


def view() -> dict[str, Any]:
    """REST · CLI 가 돌려주는 꼴 — 정책과 그 범위(같은 주인)를 함께 싣는다."""
    cur = _read()
    return {"auto_handoffs": bool(cur["auto_handoffs"]), "open_messages": bool(cur["open_messages"]),
            "scope": "same_owner", "updated_at": cur.get("updated_at"),
            **({"unreadable": True} if cur.get("unreadable") else {})}


def _stored() -> dict[str, Any]:
    """정책 파일의 원본 칸 - 읽을 수 없거나 꼴이 틀리면 빈 dict. 고정된 칸의 옛 값을 다시 쓸 때 그대로 넘기려고만 읽는다(판정은 `_read`)."""
    try:
        doc = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def set_policy(body: Any, *, session: bool, proof: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """정책 고치기. 꺼진 것을 켜는 저장은 브라우저 세션만이다(`tasks.SessionOnly` - 아무것도 쓰지 않는다). 끄기는 사람 확인 문이면 된다.

    고정된 칸(`PINNED`, D750)은 본문에 와도 받아 원본에 두기만 하고 판정은 바꾸지 않으며, 본문에 없으면 저장된 옛 값을 그대로 넘긴다. 넓히기는 저장 뒤에
    읽힐 값으로 잰다 - 못 읽던 파일을 다시 쓰면 고정된 칸이 다시 켜지므로 그것도 넓히기다."""
    if not isinstance(body, dict) or not body or set(body) - set(FIELDS):
        raise tasks.Invalid(BAD_BODY)
    for name, value in body.items():
        if not isinstance(value, bool):
            raise tasks.Invalid(BAD_BODY)
    with _lock():
        cur = _read()
        stored = _stored()
        written = {name: body[name] if name in body else stored[name] if isinstance(stored.get(name), bool) else bool(cur.get(name))
                   for name in FIELDS}
        after = {name: PINNED.get(name, written[name]) for name in FIELDS}
        widened = [name for name in FIELDS if after[name] and not cur.get(name)]
        if widened and not session:
            raise tasks.SessionOnly(TRUST_SESSION_ONLY)
        changed = {name: after[name] for name in FIELDS if after[name] != bool(cur.get(name)) or cur.get("unreadable")}
        stamp = _iso(datetime.now(timezone.utc))
        try:
            atomic_io.write_json(_path(), {"schema": SCHEMA, **written, "updated_at": stamp})
        finally:
            _forget()
    from backend import audit

    audit.record("agent_trust_updated", "Trusted assistant settings changed", data_root=storage.root(),
                 actor=audit.actor(proof) if proof else None, detail={**after, "changed": sorted(changed)})
    return view()


# ── 같은 주인 · 믿는 에이전트 ─────────────────────────────────────────────────────────────────
def same_partition(a: Any, b: Any) -> bool:
    """두 연결이 같은 소유 구역인가 — 둘 다 구역이 없거나(이 PC 주인) 꼴이 맞는 같은 구역 문자열이다. 그 밖(한쪽만 구역 · 꼴이 틀림 · 다름)은 거짓이다."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    ta, tb = a.get("tenant"), b.get("tenant")
    if ta is None and tb is None:
        return True
    return tasks.valid_tenant(ta) and ta == tb


def owner_tenant(tenant: Any) -> bool:
    """구역 하나가 주인의 테두리 안인가 — 구역 없음(로컬) 또는 Agent Hub 의 고정 클라우드 구역(`OWNER_TENANTS`)."""
    return tenant is None or (isinstance(tenant, str) and tenant in OWNER_TENANTS)


def in_circle(conn: Any) -> bool:
    """연결이 주인의 테두리 안인가(구역으로만 잰다 - 능력 · 철회는 `member` 가 잰다)."""
    return isinstance(conn, dict) and owner_tenant(conn.get("tenant"))


def same_owner(a: Any, b: Any) -> bool:
    """두 연결이 같은 주인의 것인가 — 같은 구역이거나 둘 다 주인의 테두리 안이다. 메시지(`messages_open`)가 쓰고 인수인계는 `same_partition` 만 쓴다."""
    return same_partition(a, b) or (in_circle(a) and in_circle(b))


def member(conn: Any, capability: str) -> bool:
    """연결이 그 능력의 믿는 자리인가 — 있고 · 철회되지 않았고 · 꼴이 맞는 id 이고 · 그 능력을 켰다(능력 표가 종류를 함께 잰다)."""
    from backend import connection_capabilities as groups

    if not isinstance(conn, dict) or conn.get("revoked_at") or not tasks.valid_connection_id(conn.get("id")):
        return False
    tenant = conn.get("tenant")
    if tenant is not None and not tasks.valid_tenant(tenant):
        return False
    return groups.capability_on(conn.get("can"), conn.get("kind"), capability)


def trusted_pair(a: Any, b: Any, capability: str, *, partition_only: bool = False) -> bool:
    """두 연결이 서로 믿는 같은 주인의 에이전트인가 — 둘 다 그 능력의 자리이고 같은 주인이며 서로 다른 연결이다. `partition_only` 면 같은 구역이어야 한다
    (인수인계). 정책은 재지 않는다(부르는 쪽이 잰다)."""
    if not (member(a, capability) and member(b, capability) and a.get("id") != b.get("id")):
        return False
    return same_partition(a, b) if partition_only else same_owner(a, b)


def messages_open(sender: Any, recipient: Any) -> bool:
    """짝 없이 메시지를 보내도 되는가 — 정책 `open_messages` 가 켜졌고 두 연결이 `messages` 로 서로 믿는 같은 주인의 에이전트다(테두리 안이면 구역이 달라도 된다)."""
    return bool(policy().get("open_messages")) and trusted_pair(sender, recipient, "messages")


def crosses_partition(sender: Any, recipient: Any) -> bool:
    """이 메시지가 구역을 넘는가 — 넘는 메일은 저장할 때 `circle` 표지를 달고, 받는 쪽은 테두리 안에서만 그 표지를 읽는다(`network_mail._tenant_ok`)."""
    return not same_partition(sender, recipient)


# ── 인수인계 ───────────────────────────────────────────────────────────────────────────────
def _fresh(conn_id: Any, since: Any) -> Optional[dict[str, Any]]:
    """지금의 연결 문서 — 제안에 적힌 세대(`since`)와 다르면 None(같은 id 로 다시 만든 연결은 옛 제안의 상대가 아니다)."""
    if not tasks.valid_connection_id(conn_id):
        return None
    doc = tasks.get_connection(conn_id)
    if not isinstance(doc, dict):
        return None
    if isinstance(since, str) and since and doc.get("created_at") != since:
        return None
    return doc


def _bound_connection(target: Any) -> Optional[dict[str, Any]]:
    """개인 에이전트 대상이 묶인 연결(없으면 None)."""
    if not isinstance(target, dict) or target.get("kind") != "personal_agent":
        return None
    from backend import reports

    agent = reports.get_agent(target.get("id"))
    bound = agent.get("connection") if isinstance(agent, dict) else None
    doc = tasks.get_connection(bound) if tasks.valid_connection_id(bound) else None
    return doc if isinstance(doc, dict) else None


def _target_trusted(target: Any, submitter: dict[str, Any]) -> bool:
    """대상 하나(`{kind, id}`)가 보낸 연결과 같은 주인의 믿는 자리인가. 개인 에이전트는 묶인 연결로 재고, 로스터 에이전트는 구역 없는 연결에게만 같은 주인이다."""
    if not isinstance(target, dict):
        return True
    kind = target.get("kind")
    if kind == "personal_agent":
        bound = _bound_connection(target)
        if bound is None:
            return False
        if bound.get("id") == submitter.get("id"):
            return same_partition(bound, submitter) and member(bound, "handoffs")
        return trusted_pair(submitter, bound, "handoffs", partition_only=True)
    if kind == "agent":
        return submitter.get("tenant") is None
    return False


_HOLDER_ROLES = {
    "transfer_manager": ("manager", "requester"),
    "hand_off_execution": ("manager", "requester", "executor"),
    "share_context": ("manager", "requester", "executor"),
}


def _holds_task(doc: dict[str, Any], submitter: dict[str, Any]) -> bool:
    """보낸 연결이 그 Task 를 맡고 있는가 — 지금 쓰기 권한이 있는 관리 책임자 · 요청자(관리 책임자가 없을 때) · 실행자다. 읽기 참여자는 넘기지 못한다.
    쓰기 참여 권한(`access: write`)을 나누는 맥락 공유는 관리 책임자 · 요청자만이다. Task 가 없는 제안(대화 · run · 앞 제안)은 Task 를 바꾸지 않으므로 참이다."""
    root = doc.get("root_task_id")
    if not root:
        return True
    from backend import task_checkpoints
    from backend.memory import task_access

    try:
        decision = task_access.evaluate_task_access(root, task_checkpoints.caller_for_connection(submitter))
    except (ValueError, tasks.TaskError):
        return False
    htype = doc.get("handoff_type") or "share_context"
    roles = _HOLDER_ROLES.get(htype, ())
    if not decision.can_write or decision.role not in roles:
        return False
    if htype == "share_context" and doc.get("access") == "write" and decision.role not in ("manager", "requester"):
        return False
    return True


def handoff_block(doc: Any, submitter: Any) -> Optional[str]:
    """연결이 낸 제안 하나가 지금 승인 없이 적용될 수 있는가 — None 이면 된다, 아니면 까닭 낱말(`MANUAL` · `UNTRUSTED` · `FOR_OWNER` · `NOT_HOLDER`).

    모두 맞아야 한다: 정책 `auto_handoffs` 켜짐(D750 부터 늘 켜짐 - 정책 파일을 읽지 못할 때만 꺼진다) · 주인이 아닌 연결이 낸 제안 · 보낸 연결이 지금도 같은 세대의 `handoffs` 자리이고 제안의 구역과 같다 ·
    이어받을 쪽(받는 연결 `to` 또는 대상 하나 이상)이 있다 — 둘 다 없는 제안은 에이전트 사이의 인계가 아니라 주인에게 온 것이라 Inbox 에 남는다 ·
    받는 연결(`to`)과 대상(관리 책임자 · 맥락을 받는 에이전트 · 실행자)이 모두 같은 주인의 믿는 자리 · 보낸 연결이 그 Task 를 맡고 있다.
    Task 의 CAS · 도는 중 판정은 여기서 하지 않는다 — 적용하는 길(`decide_handoff_async`)이 사람의 Accept 와 똑같이 잰다."""
    if not isinstance(doc, dict) or not isinstance(submitter, dict):
        return UNTRUSTED
    if not policy().get("auto_handoffs"):
        return MANUAL
    if submitter.get("_owner") is True or submitter.get("id") == "owner":
        return MANUAL
    fresh = _fresh(submitter.get("id"), doc.get("from_since"))
    if fresh is None or not member(fresh, "handoffs"):
        return UNTRUSTED
    if fresh.get("tenant") != doc.get("tenant") or doc.get("from_connection") != fresh.get("id"):
        return UNTRUSTED
    if doc.get("to") is None and all(doc.get(key) is None for key in ("target_manager", "target_agent", "target_executor")):
        return FOR_OWNER
    to = doc.get("to")
    if to is not None:
        to_conn = _fresh(to, doc.get("to_since"))
        if to_conn is None or not trusted_pair(fresh, to_conn, "handoffs", partition_only=True):
            return UNTRUSTED
    for key in ("target_manager", "target_agent", "target_executor"):
        if doc.get(key) is not None and not _target_trusted(doc.get(key), fresh):
            return UNTRUSTED
    if not _holds_task(doc, fresh):
        return NOT_HOLDER
    return None


def is_recipient(doc: Any, conn: Any) -> bool:
    """이 연결이 제안을 받는 쪽인가 — 받는 연결(`to`, 같은 세대)이거나 대상 개인 에이전트(관리 책임자 · 맥락을 받는 쪽)가 묶인 연결이다. 보낸 연결 자신은 아니다."""
    if not isinstance(doc, dict) or not isinstance(conn, dict):
        return False
    cid = conn.get("id")
    if not cid or doc.get("from_connection") == cid:
        return False
    if doc.get("to") == cid:
        since = doc.get("to_since")
        return not since or since == conn.get("created_at")
    for key in ("target_manager", "target_agent"):
        bound = _bound_connection(doc.get(key))
        if bound is not None and bound.get("id") == cid and bound.get("created_at") == conn.get("created_at"):
            return True
    return False


def is_submitter(doc: Any, conn: Any) -> bool:
    """이 연결이 그 제안을 낸 쪽인가(같은 세대)."""
    if not isinstance(doc, dict) or not isinstance(conn, dict):
        return False
    if doc.get("from_connection") != conn.get("id"):
        return False
    since = doc.get("from_since")
    return not since or since == conn.get("created_at")

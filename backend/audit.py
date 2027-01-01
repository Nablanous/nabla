"""서버와 CLI가 공유하는 덧붙이기 감사 기록. 실패가 에이전트 실행을 막지는 않는다."""
from __future__ import annotations

import contextvars
import atexit
import copy
import heapq
import json
import logging
import math
import queue
import re
import secrets
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from backend import atomic_io
from backend.redact import audit_text

_actor = contextvars.ContextVar("audit_actor", default=None)
# 행의 출처(D594) — 바깥 연결이 MCP 로 조작한 일(봇 대화의 차례)이면 그 문맥에서 쓰는 행마다 `origin` 이 붙는다. 그 안에서 만든 태스크 · `to_thread` 일꾼이 물려받는다
_origin = contextvars.ContextVar("audit_origin", default=None)
_ORIGIN_KEYS = ("via", "connection", "name", "service", "transport")
_log = logging.getLogger("nabla.audit")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}\.jsonl")
_failures: set[type] = set()
_failure_lock = threading.Lock()
_policy_cache = None
_policy_lock = threading.Lock()
_pending = queue.Queue(maxsize=10000)
_writer = None
_writer_lock = threading.Lock()
_subscribers = set()
_subscriber_lock = threading.Lock()
_before_prune_hooks: list = []
_before_prune_lock = threading.Lock()
_after_prune_hooks: list = []
_after_prune_lock = threading.Lock()
_uuid_lock = threading.Lock()
_uuid_millis = -1
_uuid_random = 0
_STOP = object()
_SUBSCRIBER_BATCH = 256         # 묶음으로 받는 구독자에게 한 번에 건네는 줄의 상한


def _warn_once(error_type: type) -> None:
    # 예외 본문에는 비밀값이 있을 수 있다. 로거 자체의 실패도 호출자에게 넘기지 않는다.
    try:
        with _failure_lock:
            if error_type in _failures:
                return
            _failures.add(error_type)
        _log.warning("Audit activity could not be recorded (%s)", error_type.__name__)
    except Exception:  # noqa: BLE001 — 감사 실패를 보고하는 경로도 실행을 막지 않는다
        pass


def _cached_policy() -> dict:
    from backend import approval_policy

    global _policy_cache
    with _policy_lock:
        target = approval_policy.path()
        try:
            stat = target.stat()
            stamp = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
        except FileNotFoundError:
            stamp = None
        if _policy_cache is None or _policy_cache[:2] != (target, stamp):
            _policy_cache = (target, stamp, approval_policy.load())
        return _policy_cache[2]


_DEFAULT_APPEND_JSONL = atomic_io.append_jsonl


def _write_loop() -> None:
    carry = None
    while True:
        item = carry if carry is not None else _pending.get()
        carry = None
        target, doc, barrier = item
        if barrier is not None:
            try:
                barrier.set()
            finally:
                _pending.task_done()
            continue
        batch = [doc]
        # 같은 파일에 밀린 줄을 잠금·열기 한 번으로 묶어 쓴다 — monkeypatch 된 append_jsonl 은 한 줄씩 부른다.
        if atomic_io.append_jsonl is _DEFAULT_APPEND_JSONL:
            while len(batch) < 64:
                try:
                    nxt = _pending.get_nowait()
                except queue.Empty:
                    break
                if nxt[2] is None and nxt[0] == target:
                    batch.append(nxt[1])
                else:
                    carry = nxt
                    break
        try:
            if len(batch) == 1 or atomic_io.append_jsonl is not _DEFAULT_APPEND_JSONL:
                for row in batch:
                    try:
                        atomic_io.append_jsonl(target, row)
                        _publish(target, row)
                    except Exception as exc:  # noqa: BLE001 — 다음 기록은 실패한 한 줄과 독립적으로 쓴다
                        _warn_once(type(exc))
            else:
                # 한 행의 직렬화·UTF-8 인코딩 오류가 같은 배치의 정상 행까지 버리지 않도록 행별로 먼저 직렬화한다.
                valid_rows: list[dict] = []
                chunks: list[bytes] = []
                for row in batch:
                    try:
                        chunks.append((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
                        valid_rows.append(row)
                    except Exception as exc:  # noqa: BLE001
                        _warn_once(type(exc))
                if valid_rows:
                    atomic_io.append_jsonl_bytes(target, b"".join(chunks))
                    for row in valid_rows:
                        _publish(target, row)
        except Exception as exc:  # noqa: BLE001 — 다음 기록은 실패한 한 줄과 독립적으로 쓴다
            _warn_once(type(exc))
        finally:
            for _ in range(len(batch)):
                _pending.task_done()


def _enqueue(target: Path, doc: dict) -> None:
    global _writer
    with _writer_lock:
        if _writer is None or not _writer.is_alive():
            _writer = threading.Thread(target=_write_loop, name="nabla-audit", daemon=True)
            _writer.start()
        # 혼잡·디스크 장애가 실행을 기다리게 하지 않는다. 큐가 가득 차면 한 줄을 포기하고 경고한다.
        _pending.put_nowait((target, doc, None))


class _Subscription:
    def __init__(self, callback, max_queue, many=None):
        self.callback = callback
        self.many = many
        self.pending = queue.Queue(maxsize=max_queue)
        self.closed = threading.Event()
        self.worker = threading.Thread(target=self._run, name="nabla-audit-subscriber", daemon=True)
        self.worker.start()

    def _run(self):
        ahead = None                                    # 묶음을 모으다 만난 끝 표시나 기다리는 자리 — 다음 차례에 본다
        while not self.closed.is_set():
            item, ahead, taken = self.pending.get() if ahead is None else ahead, None, 1
            try:
                if item is _STOP:
                    return
                if isinstance(item, threading.Event):
                    item.set()
                    continue
                if self.many is None:
                    target, doc = item
                    self.callback(target, copy.deepcopy(doc))
                    continue
                rows = [item]
                while len(rows) < _SUBSCRIBER_BATCH:
                    try:
                        item = self.pending.get_nowait()
                    except queue.Empty:
                        break
                    if item is _STOP or isinstance(item, threading.Event):
                        ahead = item
                        break
                    rows.append(item)
                taken = len(rows)
                self.many([(target, copy.deepcopy(doc)) for target, doc in rows])
            except Exception as exc:  # noqa: BLE001 — 투영·내보내기의 장애는 원장과 독립적이다
                _warn_once(type(exc))
            finally:
                for _ in range(taken):
                    self.pending.task_done()

    def flush(self, deadline: float) -> bool:
        if self.closed.is_set() or not self.worker.is_alive():
            return True
        barrier = threading.Event()
        try:
            self.pending.put(barrier, timeout=max(0.0, deadline - time.monotonic()))
        except queue.Full:
            return False
        return barrier.wait(max(0.0, deadline - time.monotonic()))

    def close(self):
        with _subscriber_lock:
            _subscribers.discard(self)
        self.closed.set()
        try:
            self.pending.put_nowait(_STOP)
        except queue.Full:
            pass


def subscribe(callback, *, max_queue: int = 1000, many=None):
    """성공한 덧붙이기를 별도 유한 큐로 받는다. 반환값은 기다리지 않는 구독 해제 함수다.

    callback(target: Path, row: dict)은 디스크 작성 이후에만 불린다. flush는 구독자를 기다리지 않는다.
    `many([(target, row), …])` 를 주면 밀린 줄을 차례대로 묶어 그것만 부른다 — 한 줄마다 드는 품이 큰 구독자가 줄이 몰릴 때 뒤처지지 않게(D851).
    """
    if (not callable(callback) or many is not None and not callable(many)
            or not isinstance(max_queue, int) or isinstance(max_queue, bool) or max_queue < 1):
        raise ValueError("Invalid audit subscriber")
    subscriber = _Subscription(callback, max_queue, many)
    with _subscriber_lock:
        _subscribers.add(subscriber)
    return subscriber.close


def _publish(target: Path, doc: dict) -> None:
    with _subscriber_lock:
        subscribers = tuple(_subscribers)
    for subscriber in subscribers:
        try:
            subscriber.pending.put_nowait((target, doc))
        except Exception as exc:  # noqa: BLE001 — 구독 큐도 디스크 작성기를 기다리게 하지 않는다
            _warn_once(type(exc))


def register_before_prune(callback):
    """일별 감사 원장을 지우기 직전에 부르는 훅을 건다(코어는 팀 모듈을 import 하지 않는다).

    callback(path: Path) 이 False 를 돌려주거나 예외를 내면 그 일별 파일은 지우지 않는다. 반환값은 해제 함수다.
    """
    if not callable(callback):
        raise ValueError("Invalid before-prune hook")
    with _before_prune_lock:
        if callback not in _before_prune_hooks:
            _before_prune_hooks.append(callback)

    def unregister() -> None:
        with _before_prune_lock:
            try:
                _before_prune_hooks.remove(callback)
            except ValueError:
                pass

    return unregister


def register_after_prune(callback):
    """오래된 일별 감사 원장을 지운 뒤 부르는 훅을 건다(코어는 팀 모듈을 import 하지 않는다).

    callback(data_root: Path, cutoff: date) 는 삭제가 한 건 이상 일어난 뒤 호출된다. 반환값은 해제 함수다.
    """
    if not callable(callback):
        raise ValueError("Invalid after-prune hook")
    with _after_prune_lock:
        if callback not in _after_prune_hooks:
            _after_prune_hooks.append(callback)

    def unregister() -> None:
        with _after_prune_lock:
            try:
                _after_prune_hooks.remove(callback)
            except ValueError:
                pass

    return unregister


def flush(timeout: float = 2.0) -> bool:
    """앞서 받은 기록만 순서대로 비운다. 서버 종료·CLI atexit·읽기에 시간 상한이 있다."""
    try:
        if _writer is None:
            return True
        deadline = time.monotonic() + max(0.0, timeout)
        barrier = threading.Event()
        _pending.put((None, None, barrier), timeout=max(0.0, deadline - time.monotonic()))
        if barrier.wait(max(0.0, deadline - time.monotonic())):
            return True
        _warn_once(TimeoutError)
    except Exception as exc:  # noqa: BLE001 — 종료·조회도 감사 실패 때문에 깨지지 않는다
        _warn_once(type(exc))
    return False


def flush_subscribers(timeout: float = 1.0) -> bool:
    """Wait until all currently registered audit subscribers have processed previously published events."""
    deadline = time.monotonic() + max(0.0, timeout)
    with _subscriber_lock:
        subscribers = tuple(_subscribers)
    ok = True
    for subscriber in subscribers:
        try:
            if not subscriber.flush(deadline):
                ok = False
        except Exception as exc:  # noqa: BLE001
            _warn_once(type(exc))
            ok = False
    return ok


atexit.register(flush)


def member_actor(user_id: str, via: str = "google") -> dict:
    """계정 세션의 사람(LP2, D482) - `{type: "member", id: "usr_…", via: "google"}`. **id 를 자르지 않는다**(다른 종류의 8자 id 와 달리 사람 id 는 원장에서 이름으로 풀려야 한다).
    메일 · 이름 · 토큰은 원장에 싣지 않는다 - 읽을 때 `audit_api` 가 id 로 표시 이름을 붙인다."""
    return {"type": "member", "id": str(user_id), "via": via}


def actor(proof: dict | None = None) -> dict:
    if proof is not None:
        by = proof.get("by", "system")
        if by == "member":
            return member_actor(str(proof.get("id") or ""), str(proof.get("via") or "google"))
        return {"type": by if by in {"agent", "session", "device", "token", "tailnet", "connection", "system"} else "system",
                "id": str(proof.get("session") or proof.get("id") or by)[:80]}
    return current_actor()


def current_actor() -> dict:
    return dict(_actor.get() or {"type": "system", "id": "cli"})


def bind(auth: dict | None):
    kind = (auth or {}).get("kind", "system")
    if kind == "account":
        return _actor.set(member_actor(str((auth or {}).get("user_id") or "")))
    if kind in {"connection", "oauth"}:
        # 바깥에서 온 자격의 일은 그 연결의 것으로 적는다(D550) - `system` 으로 뭉치면 공개 입구에서 어느 연결이 무엇을 했는지 원장에서 가릴 수 없다. id 는 사람이 정한 연결 이름이라 비밀이 아니다
        return _actor.set({"type": "connection", "id": str((auth or {}).get("connection") or kind)[:80]})
    if kind == "device":
        # 본인의 다른 컴퓨터에서 사람이 눌렀다(D883) - id 는 그 컴퓨터의 이름이다
        return _actor.set({"type": "device", "id": str((auth or {}).get("label") or "")[:80]})
    return _actor.set({"type": kind if kind in {"session", "token", "tailnet"} else "system",
                       "id": str((auth or {}).get("session") or (auth or {}).get("kind") or "anonymous")[:8]})


def reset(token) -> None:
    _actor.reset(token)


def bind_origin(origin: dict | None):
    """이 문맥에서 쓰는 행의 `origin`(D594) — `{via, connection, name, service, transport}` 가운데 글자인 칸만 싣는다. 돌려받은 표로 `reset_origin` 한다.
    `bind` 와 같은 꼴이라 그 안에서 시작한 run 태스크가 문맥을 물려받아 러너 · 어댑터가 쓰는 행에도 같은 출처가 선다."""
    return _origin.set(dict(origin) if isinstance(origin, dict) else None)


def reset_origin(token) -> None:
    _origin.reset(token)


def current_origin() -> dict | None:
    value = _origin.get()
    return dict(value) if isinstance(value, dict) else None


def _stamp_origin(doc: dict, origin, *, data_root, workspace) -> None:
    """행에 `origin` 을 단다 — 부른 쪽이 준 것이 이기고, 없으면 문맥(`bind_origin`)의 것이다. 값은 자유 글과 같은 거름망을 지난 짧은 글이다."""
    source = origin if isinstance(origin, dict) else _origin.get()
    if not isinstance(source, dict):
        return
    out = {}
    for key in _ORIGIN_KEYS:
        value = source.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = audit_text(value.strip(), data_root=data_root, workspace=workspace)[:120]
    if out:
        doc["origin"] = out


def record(kind: str, summary: str, *, actor: dict | None = None, detail=None,
           action: dict | None = None, policy: dict | None = None,
           data_root: Path | None = None, workspace=None, **context) -> dict:
    try:
        return _record(kind, summary, actor=actor, detail=detail, action=action, policy=policy,
                       data_root=data_root, workspace=workspace, **context)
    except Exception as exc:  # noqa: BLE001 — 준비·분류·직렬화·쓰기 어느 실패도 본 동작을 깨지 않는다
        _warn_once(type(exc))
        return {}


def _record(kind: str, summary: str, *, actor=None, detail=None, action=None, policy=None,
            data_root=None, workspace=None, **context) -> dict:
    origin = context.pop("origin", None)
    data_root, stamp, doc = _prepare_record(kind, summary, actor=actor, detail=detail, action=action, policy=policy,
                                            data_root=data_root, workspace=workspace, **context)
    _stamp_origin(doc, origin, data_root=data_root,
                  workspace=str(workspace) if workspace is not None else (action or {}).get("workspace"))
    _enqueue(data_root / "audit" / (stamp.date().isoformat() + ".jsonl"), doc)
    return doc


def _prepare_record(kind: str, summary: str, *, actor=None, detail=None, action=None, policy=None,
                    data_root=None, workspace=None, **context):
    from backend import api_auth, approval_policy

    data_root = data_root if data_root is not None else api_auth.root()
    policy = policy if policy is not None else _cached_policy()
    workspace = str(workspace) if workspace is not None else (action or {}).get("workspace")
    stamp = datetime.now(timezone.utc)
    ts_str = stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    clean_summary = audit_text(str(summary), data_root=data_root, workspace=workspace).encode("utf-8", "replace").decode("utf-8")[:400]
    doc: dict[str, Any] = {"kind": kind, "actor": actor or current_actor(), "policy_mode": policy["mode"]}
    clean_detail: str | None = None
    if detail is not None:
        text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, default=str)
        clean_detail = audit_text(text, data_root=data_root, workspace=workspace).encode("utf-8", "replace").decode("utf-8")[:2000]
    # 승인 결정의 감사(D520 · owner 결정 2026-10-29) — 승인 id · 대화 · 주체의 종류와 비밀 아닌 식별자 · 출발 IP 도 싣는다(`approvals.ApprovalQueue.resolve`)
    for key in ("run_id", "node", "iteration", "agent", "task_id", "connection", "categories", "decision",
                "approval_id", "conversation", "actor_kind", "actor_id", "ip"):
        if context.get(key) is not None:
            doc[key] = context[key]
    if action is not None:
        doc["categories"] = approval_policy.classify(action, policy)
        doc.setdefault("decision", "tracked")
    # id도 외부 입력이므로 같은 거름망을 지난다. 타입과 참조 이름은 유지한다.
    def clean(value):
        if isinstance(value, str):
            return audit_text(value, data_root=data_root, workspace=workspace).encode("utf-8", "replace").decode("utf-8")[:2000]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value[:100]]
        return value
    cleaned = clean(doc)
    doc = {"ts": ts_str, "kind": cleaned["kind"], "actor": cleaned["actor"],
           "summary": clean_summary, "policy_mode": cleaned["policy_mode"]}
    for k, v in cleaned.items():
        if k not in doc:
            doc[k] = v
    if clean_detail is not None:
        doc["detail"] = clean_detail
    # 승인 id 는 승인 대기열이 만든 uuid4 hex 다(바깥 입력이 아니다) — 거름망이 긴 hex 를 비밀처럼 가리므로 그 꼴과 정확히 맞을 때만 되살린다
    approval_id = context.get("approval_id")
    if isinstance(approval_id, str) and _APPROVAL_ID.fullmatch(approval_id):
        doc["approval_id"] = approval_id
    # 큐에 넘기기 전 참조 칸까지 직렬화 가능함을 확인한다. 실패 결과는 호출 시점에 빈다.
    json.dumps(doc, ensure_ascii=False)
    return data_root, stamp, doc


_AGENT_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_APPROVAL_ID = re.compile(r"[0-9a-f]{32}")
_ATOM = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_SPAN_LIMIT = 512
_SPAN_HASH = re.compile(r"(?<![A-Za-z0-9_])[0-9a-fA-F]{16,128}(?![A-Za-z0-9_])")
_SPAN_SECRET_PREFIX = re.compile(r"sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|eyJ|nck_|(?i:Bearer)(?=\s)")
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_EVENT_ID = re.compile(r"evt_[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_SHA_KEYS = frozenset({"commit", "commits", "head_sha", "merge_sha", "base_sha", "tree", "head_before"})
_PAYLOAD_IDS = frozenset({"event_id", "repo_key", "team_id", "squad_id", "parent_task_id", "reviewer_agent_id", "review_id",
                          "gate_id", "feedback_id", "message_id", "thread_id", "parent_thread_id", "watch_id", "target_id"})
_SENSITIVE_KEY = re.compile(r"(?i)password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|authorization")


def _uuid7(stamp: datetime) -> str:
    """RFC 9562의 48비트 Unix 밀리초·version 7·RFC variant를 3.11에서도 만든다."""
    global _uuid_millis, _uuid_random
    millis = int(stamp.timestamp() * 1000)
    with _uuid_lock:
        if millis > _uuid_millis:
            _uuid_millis, _uuid_random = millis, secrets.randbits(74)
        else:
            _uuid_random += 1
            if _uuid_random >= 1 << 74:
                _uuid_millis += 1
                _uuid_random = 0
        value = (_uuid_millis << 80) | (7 << 76) | ((_uuid_random >> 62) << 64) | (2 << 62) | (_uuid_random & ((1 << 62) - 1))
    return "evt_" + str(uuid.UUID(int=value))


def _atom(value, limit=80) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and bool(_ATOM.fullmatch(value)) and value not in {".", ".."}


def _session_id(value) -> bool:
    from backend.safepath import node_id_problem

    if not isinstance(value, str) or len(value) > 200 or ":" not in value:
        return False
    prefix, tail = value.split(":", 1)
    if prefix in {"chat", "term"}:
        return _atom(tail, 190)
    if prefix == "run":
        parts = tail.split("/")
        return len(parts) == 2 and _atom(parts[0], 80) and 0 < len(parts[1]) <= 160 and node_id_problem(parts[1]) is None
    if prefix == "ext":
        parts = tail.split("/")
        return len(parts) == 2 and all(_atom(part, 120) for part in parts)
    return False


def _span_id(value) -> bool:
    """실제 상관 키 문법과 안전한 불투명 id만 예외로 둔다. 경로·인증 글은 예외가 아니다."""
    if not isinstance(value, str) or not 0 < len(value) <= _SPAN_LIMIT:
        return False
    valid = _atom(value, _SPAN_LIMIT)
    if not valid:
        prefix, separator, tail = value.partition(":")
        if not separator:
            return False
        if prefix == "task":
            valid = _task_id(tail)
        elif prefix == "session":
            valid = _session_id(tail)
        elif prefix == "run":
            valid = _atom(tail)
        elif prefix in {"tool", "usage", "llm", "subagent", "wait"}:
            run, separator, seq = tail.partition(":")
            valid = bool(separator) and _atom(run) and seq.isascii() and seq.isdecimal() and int(seq) >= 1
        elif prefix == "turn":
            session, separator, ordinal = tail.rpartition(":")
            valid = bool(separator) and _session_id(session) and ordinal.isascii() and ordinal.isdecimal() and int(ordinal) >= 1
            if not valid:
                parts = tail.rsplit(":", 2)
                valid = (len(parts) == 3 and _session_id(parts[0]) and parts[1].isascii()
                         and parts[1].isdecimal() and int(parts[1]) >= 1 and _atom(parts[2]))
    if not valid:
        return False
    # 해시는 정당한 id여도 자유 글 거름망이 지운다. 긴 대체어로 보호하되 sk-/Bearer 같은 표식은 계속 잡히게 한다.
    probe = _SPAN_HASH.sub("spanhash00000000000000000000000000", value)
    # task_ghp_…처럼 id 안에 묻은 비밀도 토큰 경계를 만들어 같은 거름망에서 잡는다.
    probe = _SPAN_SECRET_PREFIX.sub(lambda match: " " + match.group(), probe)
    return audit_text(probe, data_root=Path(".")) == probe


def _task_id(value) -> bool:
    # 옛 Task에는 task-… 등도 있으므로 접두사 없는 안전한 옛 id도 보존한다.
    if not isinstance(value, str) or not 0 < len(value) <= 80:
        return False
    if ":" not in value:
        return _atom(value)
    prefix, tail = value.split(":", 1)
    return prefix in {"chat", "run", "term"} and _atom(tail)


def _valid_ref(value) -> bool:
    from backend.safepath import node_id_problem

    if not isinstance(value, str) or not 0 < len(value) <= 512 or ":" not in value:
        return False
    prefix, tail = value.split(":", 1)
    if prefix == "run":
        run, slash, node = tail.partition("/")
        if not _atom(run):
            return False
        if not slash:
            return True
        segment, hashmark, turn = node.partition("#")
        return (0 < len(segment) <= 160 and node_id_problem(segment) is None
                and (not hashmark or turn.isascii() and turn.isdecimal() and int(turn) >= 1))
    if prefix == "call":
        run, slash, seq = tail.partition("/")
        return bool(slash) and _atom(run) and seq.isascii() and seq.isdecimal()
    if prefix == "task":
        return _task_id(tail)
    if prefix in {"term", "memory"}:
        return _atom(tail, 200)
    if prefix in {"cp", "git"}:
        repo, at, sha = tail.partition("@")
        return bool(at) and bool(re.fullmatch(r"[0-9a-f]{16}", repo)) and bool(_SHA.fullmatch(sha))
    if prefix in {"pr", "review", "check"}:
        host, slash, rest = tail.partition("/")
        if not slash or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host):
            return False
        owner, slash, rest = rest.partition("/")
        if not slash or not _atom(owner, 100):
            return False
        if prefix == "check":
            repo, at, tail = rest.partition("@")
            sha, slash, ident = tail.partition("/")
            return _atom(repo, 100) and bool(at and slash) and bool(_SHA.fullmatch(sha)) and ident.isascii() and ident.isdecimal() and int(ident) >= 1
        repo, hashmark, tail = rest.partition("#")
        number, slash, ident = tail.partition("/")
        return (_atom(repo, 100) and bool(hashmark) and number.isascii() and number.isdecimal() and int(number) >= 1
                and (not slash if prefix == "pr" else bool(slash) and ident.isascii() and ident.isdecimal() and int(ident) >= 1))
    return False


def _timestamp(value) -> bool:
    if not isinstance(value, str) or not 0 < len(value) <= 40:
        return False
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.tzinfo is not None and stamp.utcoffset() == timedelta(0)
    except ValueError:
        return False


def _project_id(project_key: str) -> str | None:
    try:
        from backend import projects

        ident = projects.project_id(project_key)
    except Exception:  # noqa: BLE001 - id 를 못 지어도 행은 적는다(열쇠만 남는다)
        return None
    return ident if isinstance(ident, str) and re.fullmatch(r"[0-9a-f]{16}", ident) else None


def _payload_id(key, value) -> bool:
    if key == "event_id":
        return isinstance(value, str) and bool(_EVENT_ID.fullmatch(value))
    if key == "repo_key":
        return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{16}", value))
    if key == "parent_task_id":
        return _task_id(value)
    if key == "reviewer_agent_id":
        return isinstance(value, str) and bool(_AGENT_ID.fullmatch(value))
    if key == "target_id":
        return _atom(value, 200) or _task_id(value) or _session_id(value)
    return _atom(value, 200) or isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _payload_value(value, *, key, trusted, data_root, workspace, depth=0):
    if depth > 16:
        raise ValueError("Tracking payload is too deeply nested")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Invalid tracking number")
        return value
    if isinstance(value, str):
        typed = ((key in _SHA_KEYS and bool(_SHA.fullmatch(value)))
                 or (key in {"span_id", "parent_span_id"} and _span_id(value))
                 or (key in _PAYLOAD_IDS and _payload_id(key, value))
                 or (key == "dedupe" and "@" in value and bool(re.fullmatch(r"[0-9a-f]{12}", value.rsplit("@", 1)[1]))
                     and _valid_ref(value.rsplit("@", 1)[0])))
        if trusted and typed:
            return value
        return audit_text(value, data_root=data_root, workspace=workspace).encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [_payload_value(item, key=key, trusted=trusted, data_root=data_root, workspace=workspace, depth=depth + 1)
                for item in value]
    if isinstance(value, dict):
        if any(not isinstance(name, str) for name in value):
            raise ValueError("Invalid tracking payload key")
        return {audit_text(name, data_root=data_root, workspace=workspace):
                "<redacted>" if _SENSITIVE_KEY.search(name) else
                _payload_value(item, key="", trusted=False, data_root=data_root, workspace=workspace, depth=depth + 1)
                for name, item in value.items()}
    raise ValueError("Invalid tracking payload value")


def emit(kind: str, summary: str = "", *, actor: dict | None = None, detail=None,
         action: dict | None = None, policy: dict | None = None,
         data_root: Path | None = None, workspace=None, agent_id=None, peer_agent_id=None,
         task_id=None, session_id=None, turn=None, ref=None, payload=None,
         source="runner", confidence="exact", late=False, project_key=None,
         sync: bool = False, lock_timeout: float | None = None, **context) -> dict:
    """schema 2 한 행을 검증·가림한 뒤 같은 FIFO에 넣는다. 어떤 실패도 본 동작에 전파하지 않는다.
    `sync=True` 면 메모리 큐에 넣지 않고 원장 파일에 곧바로 내구 덧붙이기(`durable=True`)를 마친 뒤 돌려준다 — 실패하면 `{}` 를 돌려준다."""
    try:
        return _emit(kind, summary, actor=actor, detail=detail, action=action, policy=policy,
                     data_root=data_root, workspace=workspace, agent_id=agent_id, peer_agent_id=peer_agent_id,
                     task_id=task_id, session_id=session_id, turn=turn, ref=ref, payload=payload,
                     source=source, confidence=confidence, late=late, project_key=project_key,
                     sync=sync, lock_timeout=lock_timeout, **context)
    except Exception as exc:  # noqa: BLE001 — 추적 검증·분류·직렬화·혼잡도 실행 결과를 바꾸지 않는다
        _warn_once(type(exc))
        # 새 상관 칸의 제한으로 이미 있던 감사 사실을 잃지 않는다. _emit은 큐에 넣은 뒤 실패할 일이 없다.
        # 자기 보고와 동기 내구 쓰기(`sync=True`)에는 이 길을 열지 않는다.
        try:
            from backend import tracking_kinds

            if (not sync and isinstance(kind, str) and kind in tracking_kinds.ALIASES
                    and isinstance(source, str) and source in tracking_kinds.SOURCES - {"self_report"}):
                legacy = {key: context[key] for key in
                          ("run_id", "node", "iteration", "agent", "connection", "categories", "decision") if key in context}
                if task_id is not None:
                    legacy["task_id"] = task_id
                return record(kind, summary, actor=actor, detail=detail, action=action, policy=policy,
                              data_root=data_root, workspace=workspace, **legacy)
        except Exception as fallback_error:  # noqa: BLE001 — 옛 경로를 고르는 실패도 실행에 전파하지 않는다
            _warn_once(type(fallback_error))
        return {}


def _emit(kind, summary, *, actor, detail, action, policy, data_root, workspace, agent_id, peer_agent_id,
          task_id, session_id, turn, ref, payload, source, confidence, late, project_key,
          sync: bool = False, lock_timeout: float | None = None, **context):
    from backend import tracking_kinds as kinds
    from backend.safepath import node_segment

    canonical = kinds.canonical(kind)
    if not isinstance(kind, str) or len(kind) > 48 or (kind not in kinds.ALIASES and not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", kind)):
        raise ValueError("Invalid tracking kind")
    if source not in kinds.SOURCES or confidence not in kinds.CONFIDENCES or not isinstance(late, bool):
        raise ValueError("Invalid tracking provenance")
    trusted = source != "self_report"
    if not trusted:
        confidence = "claimed"
    for value in (agent_id, peer_agent_id):
        if value is not None and (not isinstance(value, str) or not _AGENT_ID.fullmatch(value)):
            raise ValueError("Invalid tracking agent id")
    run = context.get("run_id")
    if run is not None and not _atom(run):
        raise ValueError("Invalid tracking run id")
    if session_id is None and run and context.get("node"):
        session_id = f"run:{run}/{node_segment(context['node'])}"
    if session_id is not None and not _session_id(session_id):
        raise ValueError("Invalid tracking session id")
    if turn is None:
        turn = context.get("iteration")
    if turn is not None and (not isinstance(turn, int) or isinstance(turn, bool) or turn < 1):
        raise ValueError("Invalid tracking turn")
    session_kind = canonical.startswith(("session.", "turn.", "llm.", "tool.", "usage.", "checkpoint.", "git."))
    if kind not in kinds.ALIASES and session_kind and (agent_id is None or session_id is None):
        raise ValueError("Tracking session context is required")
    if kind not in kinds.ALIASES and canonical.startswith(("turn.", "llm.", "tool.", "usage.", "checkpoint.", "git.")) and turn is None:
        raise ValueError("Tracking turn is required")
    if task_id is None:
        if session_id and session_id.startswith(("chat:", "term:")):
            task_id = session_id
        elif run or session_id and session_id.startswith("run:"):
            task_id = "run:" + str(run or session_id[4:].split("/", 1)[0])
    if not _task_id(task_id):
        raise ValueError("Invalid tracking task id")
    if ref is not None and not _valid_ref(ref):
        raise ValueError("Invalid tracking ref")
    if project_key is not None and (not isinstance(project_key, str) or not 0 < len(project_key) <= 512
                                    or any(ord(char) < 32 for char in project_key)):
        raise ValueError("Invalid tracking project key")
    payload = {} if payload is None else dict(payload) if isinstance(payload, dict) else None
    allowed = kinds.PAYLOAD_KEYS.get(canonical, kinds.COMMON_PAYLOAD_KEYS)
    if payload is None or any(key not in allowed for key in payload):
        raise ValueError("Invalid tracking payload keys")
    for key in ("span_id", "parent_span_id"):
        value = payload.get(key)
        if value is not None and not _span_id(value):
            raise ValueError("Invalid tracking span id")
    for key in ("started_at", "observed_for"):
        if payload.get(key) is not None and not _timestamp(payload[key]):
            raise ValueError("Invalid tracking timestamp")
    value = payload.get("seconds")
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0):
        raise ValueError("Invalid tracking duration")
    for key in ("tokens_in", "tokens_out", "tokens_total", "tokens_cached", "requests", "cost_usd"):
        value = payload.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                  or not math.isfinite(value) or value < 0):
            raise ValueError("Invalid tracking usage")
    for key in ("status", "error_kind"):
        if payload.get(key) is not None and (not isinstance(payload[key], str) or len(payload[key]) > 80):
            raise ValueError("Invalid tracking span status")
    for key in _PAYLOAD_IDS & payload.keys():
        value = payload[key]
        if value is not None and not _payload_id(key, value):
            raise ValueError("Invalid tracking payload id")
    for key in _SHA_KEYS & payload.keys():
        value = payload[key]
        if value is not None and not (isinstance(value, str) and _SHA.fullmatch(value)
                                     or key == "commits" and isinstance(value, list) and len(value) <= 20
                                     and all(isinstance(sha, str) and _SHA.fullmatch(sha) for sha in value)):
            raise ValueError("Invalid tracking SHA")
    if "dedupe" in payload:
        value = payload["dedupe"]
        if not (isinstance(value, str) and "@" in value and re.fullmatch(r"[0-9a-f]{12}", value.rsplit("@", 1)[1])
                and _valid_ref(value.rsplit("@", 1)[0])):
            raise ValueError("Invalid tracking dedupe key")
    origin = context.pop("origin", None)
    data_root, stamp, doc = _prepare_record(kind, summary, actor=actor, detail=detail, action=action, policy=policy,
                                            data_root=data_root, workspace=workspace, task_id=task_id, **context)
    workspace = str(workspace) if workspace is not None else (action or {}).get("workspace")
    clean = lambda value: _payload_value(value, key="", trusted=False, data_root=data_root, workspace=workspace)
    doc.update(schema=2, event_id=_uuid7(stamp), source=source, confidence=confidence)
    _stamp_origin(doc, origin, data_root=data_root, workspace=workspace)
    for key, value in (("agent_id", agent_id), ("peer_agent_id", peer_agent_id), ("task_id", task_id),
                       ("session_id", session_id), ("turn", turn), ("ref", ref), ("run_id", run)):
        if value is not None:
            doc[key] = value if trusted else clean(value)
    if agent_id is not None:
        doc.setdefault("agent", doc["agent_id"])
    if late:
        doc["late"] = True
    if project_key is not None:
        doc["project_key"] = clean(project_key)
        # 등록 id(`projects.project_id`, 16 hex) - 원격 없는 레포의 열쇠는 경로라 위 가림이 `<path>` · `<home>\…` 로 바꾼다. 읽는 쪽(프로젝트의 Activity,
        # `project_sessions.activity`)은 이 id 로 그 프로젝트의 행을 찾는다. 경로의 한쪽 해시이고 호출자의 글이 아니라 이 자리에서 짓는다
        ident = _project_id(project_key)
        if ident:
            doc["project_id"] = ident
    cleaned ={key: _payload_value(value, key=key, trusted=trusted, data_root=data_root, workspace=workspace)
               for key, value in payload.items()}
    while len(json.dumps(cleaned, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 4096:
        cleaned.popitem()
        doc["payload_truncated"] = True
    doc["payload"] = cleaned
    # 호출자가 반환한 dict를 바꾸거나 구독자가 받은 사본을 바꿔도 디스크 행은 바뀌지 않는다.
    saved = json.loads(json.dumps(doc, ensure_ascii=False, allow_nan=False))
    target = data_root / "audit" / (stamp.date().isoformat() + ".jsonl")
    if sync:
        if lock_timeout is None:
            atomic_io.append_jsonl(target, saved, durable=True)
        else:
            atomic_io.append_jsonl(target, saved, durable=True, lock_timeout=lock_timeout)
        _publish(target, saved)
    else:
        _enqueue(target, saved)
    return doc


def prune(data_root: Path | None = None, *, today: date | None = None) -> None:
    from backend import api_auth

    root = Path(data_root) if data_root is not None else Path(api_auth.root())
    folder = root / "audit"
    cutoff = (today or datetime.now(timezone.utc).date()) - timedelta(days=90)
    with _before_prune_lock:
        hooks = tuple(_before_prune_hooks)
    removed = False
    for path in folder.glob("*.jsonl"):
        if path.is_symlink() or not path.is_file() or not _DAY.fullmatch(path.name):
            continue
        try:
            old = date.fromisoformat(path.stem)
            if old < cutoff:
                keep = False
                for hook in hooks:
                    try:
                        if hook(path) is False:
                            keep = True
                            break
                    except Exception:  # noqa: BLE001 — 보관 훅이 실패하면 원본 일별 파일을 보존한다
                        _log.warning("Audit before-prune hook failed; keeping old daily log")
                        keep = True
                        break
                if keep:
                    continue
                atomic_io.unlink(path)
                removed = True
        except (OSError, ValueError):
            _log.warning("Audit retention could not remove an old daily log")
    if removed:
        with _after_prune_lock:
            after_hooks = tuple(_after_prune_hooks)
        for hook in after_hooks:
            try:
                hook(root, cutoff)
            except Exception:  # noqa: BLE001 — 정리 후 훅 실패가 보존 정리를 깨지 않는다
                _log.warning("Audit after-prune hook failed")


def _reverse_lines(path: Path):
    """큰 일별 파일도 끝에서 읽는다. 쓰는 중인 마지막 줄은 JSON 검사로 건너뛴다."""
    with path.open("rb") as stream:
        stream.seek(0, 2)
        pos, tail = stream.tell(), b""
        while pos:
            size = min(pos, 65536)
            pos -= size
            stream.seek(pos)
            parts = (stream.read(size) + tail).split(b"\n")
            tail = parts[0]
            yield from reversed(parts[1:])
        if tail:
            yield tail


_EARLY_STOP_SLACK = timedelta(minutes=2)


def _utc_stamp(value: str | None) -> datetime | None:
    """ISO 8601 시각 문자열을 UTC datetime 으로 바꾼다. 읽지 못하면 None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def read(*, since=None, until=None, agent=None, agent_id=None, run=None, kind=None, category=None, node=None,
         limit=100, data_root: Path | None = None, early_stop: bool = False) -> list[dict]:
    """감사 원장을 최신 순으로 읽는다.

    `early_stop=True` 는 화면 읽기(Activity 탭 등, D927)만 쓴다: 뒤에서 읽다가 `since` 나 채워진 `limit` 의
    가장 오래된 행보다 2분 넘게 앞선 줄을 만나면 그 파일 읽기를 멈춘다(늦게 덧붙인 줄을 위해 2분 여유를 둔다).
    판정 · 과금처럼 모든 줄이 필요한 호출자는 기본값(`False`)으로 전량 읽는다.
    """
    from backend import api_auth, tracking_kinds

    flush(timeout=1.0)
    folder = (data_root if data_root is not None else api_auth.root()) / "audit"
    rows = []
    cap = min(500, max(1, limit))
    order = 0
    since_cutoff = None
    if early_stop and isinstance(since, str):
        parsed_since = _utc_stamp(since)
        if parsed_since is not None:
            since_cutoff = parsed_since - _EARLY_STOP_SLACK
    oldest_ts: str | None = None
    oldest_cutoff: datetime | None = None
    for path in sorted(folder.glob("*.jsonl"), reverse=True):
        if path.is_symlink() or not _DAY.fullmatch(path.name):
            continue
        if since and path.stem < since[:10] or until and path.stem > until[:10]:
            continue
        try:
            for line in _reverse_lines(path):
                if not line:
                    continue
                try:
                    doc = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(doc, dict) or not isinstance(doc.get("ts"), str):
                    continue
                ts = doc["ts"]
                if early_stop and (since_cutoff is not None or len(rows) >= cap):
                    doc_dt = _utc_stamp(ts)
                    if doc_dt is not None:
                        if since_cutoff is not None and doc_dt < since_cutoff:
                            break
                        if len(rows) >= cap:
                            if rows[0][0] != oldest_ts:
                                oldest_ts = rows[0][0]
                                parsed_oldest = _utc_stamp(oldest_ts)
                                oldest_cutoff = (
                                    parsed_oldest - _EARLY_STOP_SLACK if parsed_oldest is not None else None
                                )
                            if oldest_cutoff is not None and doc_dt < oldest_cutoff:
                                break
                if since and ts < since or until and ts > until:
                    continue
                wanted_agent = agent_id if agent_id is not None else agent
                if wanted_agent is not None and wanted_agent not in (doc.get("agent_id"), doc.get("agent")):
                    continue
                if run is not None and doc.get("run_id") != run:
                    continue
                if kind is not None and not tracking_kinds.matches(doc.get("kind"), kind, exact_legacy=True):
                    continue
                if kind is None and not tracking_kinds.activity_visible(doc.get("kind")):
                    continue
                if node is not None and doc.get("node") != node and not str(doc.get("node") or "").startswith(node + "#"):
                    continue
                if category and category not in (doc.get("categories") or []):
                    continue
                # 동시 작성자는 시각을 찍은 순서와 파일 잠금을 얻는 순서가 다를 수 있다.
                item = (ts, -order, doc)
                order += 1
                if len(rows) < cap:
                    heapq.heappush(rows, item)
                elif item[:2] > rows[0][:2]:
                    heapq.heapreplace(rows, item)
        except OSError:
            continue
        if len(rows) >= cap:
            break
    return [doc for _, _, doc in sorted(rows, reverse=True)]

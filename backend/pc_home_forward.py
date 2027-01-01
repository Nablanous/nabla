"""주인의 PC Nabla 쪽 PC Home 요청 검증 및 실행(D754) — `HostTunnelRunner._serve_engine_mcp` 가 `Bearer nbh1.` 요청을 넘긴다.

보안 경계:
- `engine_grants.active_home` 으로 이 PC 의 현재 로그인된 Connect 주인(`owner_user_id`)이 로컬에서 직접 승인한 집(`home-<id>.json`)인지 확인한다.
- 게이트웨이의 Ed25519 공개키로 본문 전체 서명을 검증하고, `audience` · `person` · `tenant` · 시각 창(앞뒤 60초, D826) · 재전송 `nonce` 를 잠금 안에서 검사한다.
- 대화 시작 · 전송은 `chat_operate` 의 물음과 비용 문(`COST_DOOR`)을 그대로 지난다. 비서가 제 대화에서 사람의 답을 이미 받은 요청(`pre_confirmed`)과 주인이 묻지 말라고 고른 비서의 요청은
  곧바로 돌고(D763), 그 밖의 것은 이 PC 의 승인을 기다린다(`pending_approval`, D551).
- 에이전트 생성은 그 비서의 Access 를 따른다. 옛 연결의 기본은 꺼짐이며 켜서 만들 때는 구독과 편집 상한을 확인한다(D929).
- 같은 PC Home 아래의 서로 다른 OAuth 자리(예: Claude Duet 과 Cursor)는 `caller.id` 접두로 `start_request` 가 격리되어 서로의 대화를 읽거나 조작하지 못한다.
- 기억을 읽는 세 길(`memory_search` · `memory_read` · `memory_core`)은 `_Reader`(D771)가 거른다. 주인의 기억과 이 비서가 연 대화까지이고, 회사 기억 · 에이전트의 사적인 기억 ·
  다른 비서의 대화는 이 PC 밖으로 나가지 않는다.
"""
from __future__ import annotations

import asyncio
import contextvars
import dataclasses
import hashlib
import hmac
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Optional, Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from backend import (
    assistant_setup,
    assistant_threads,
    assistants,
    atomic_io,
    audit,
    bot_pictures,
    channel_calls,
    chat_engine,
    chat_operate,
    connect_protocol as cp,
    connection_capabilities,
    connection_reach,
    engine_delegation as ed,
    engine_grants,
    filelock,
    pa_confirmation,
    pa_questions,
    pc_home,
    pc_home_callers,
    pc_home_self,
    roster,
    storage,
    tasks,
)

DEFAULT_LOCAL_CONNECTION = connection_reach.HOME
MAX_CACHED_WRITES = 256
MAX_LONG_REQUEST_IDS = 2048
MAX_PC_DISABLED_STUDIO_AGENTS = 16
MAX_WAIT_SECS = 10.0
_REQ_ID_RE = re.compile(r"[A-Za-z0-9_:-]{1,128}\Z")
_COMPUTER_NAME: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("nabla_pc_home_computer_name", default=None)


def _caller_prefix(caller_id: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", caller_id)[:16] or "seat"
    short = hashlib.sha256(caller_id.encode("utf-8")).hexdigest()[:16]
    return f"{clean}_{short}--"


def _legacy_long_request_ids_path() -> Path:
    return pc_home._path_only() / "chat-request-ids.json"


def _session_long_request_ids_path(sid: str, *, base: Optional[Path] = None) -> Path:
    sid_key = hashlib.sha256(sid.encode("utf-8")).hexdigest()[:32]
    root_dir = base if base is not None else pc_home._path_only()
    return root_dir / "chat-requests" / f"{sid_key}.json"


def _read_str_map(path: Path) -> dict[str, str]:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise pc_home.HomeUnavailable("Your owner's computer could not read its chat request records. Try again in a moment") from exc
    try:
        raw = json.loads(raw_text)
    except ValueError as exc:
        raise pc_home.HomeUnavailable("Your owner's computer could not read its chat request records. Try again in a moment") from exc
    if not isinstance(raw, dict):
        raise pc_home.HomeUnavailable("Your owner's computer could not read its chat request records. Try again in a moment")
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}


def _load_long_request_ids(sid: Optional[str] = None) -> dict[str, str]:
    merged = _read_str_map(_legacy_long_request_ids_path())
    if isinstance(sid, str) and sid:
        merged.update(_read_str_map(_session_long_request_ids_path(sid)))
    return merged


def _save_session_long_request_id(
    sid: str,
    scoped_id: str,
    raw_id: str,
    *,
    preserve_key: Optional[str] = None,
) -> None:
    try:
        base = pc_home._dir()
        with filelock.exclusive(base / "lock", timeout=5):
            req_dir = base / "chat-requests"
            req_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = _session_long_request_ids_path(sid, base=base)
            mapping = _read_str_map(path)
            mapping.pop(scoped_id, None)
            mapping[scoped_id] = raw_id
            while len(mapping) > MAX_LONG_REQUEST_IDS:
                victim = next(
                    (k for k in mapping if k != scoped_id and (not preserve_key or k != preserve_key)),
                    None,
                )
                if victim is None:
                    break
                del mapping[victim]
            atomic_io.write_json(path, mapping, mode=0o600)
    except pc_home.HomeUnavailable:
        raise
    except (OSError, TimeoutError) as exc:
        raise pc_home.HomeUnavailable("Your owner's computer could not save its chat request records. Try again in a moment") from exc


def _unscope_request_id(val: Any, prefix: str, long_map: dict[str, str]) -> Any:
    if not isinstance(val, str):
        return val
    if val in long_map and val.startswith(prefix):
        return long_map[val]
    if val.startswith(prefix):
        return val[len(prefix):]
    return val


def _clean_bot_view(view: dict[str, Any], caller_id: str, *, sid: Optional[str] = None) -> dict[str, Any]:
    prefix = _caller_prefix(caller_id)
    effective_sid = sid if isinstance(sid, str) and sid else (str(view["id"]) if isinstance(view.get("id"), str) else None)
    long_map = _load_long_request_ids(effective_sid)
    out = dict(view)
    waiting = out.get("waiting")
    if isinstance(waiting, list):
        out["waiting"] = [
            {**item, "request_id": _unscope_request_id(item.get("request_id"), prefix, long_map)}
            if isinstance(item, dict) and "request_id" in item else item
            for item in waiting
        ]
    running = out.get("running")
    if isinstance(running, dict) and "request_id" in running:
        out["running"] = {**running, "request_id": _unscope_request_id(running.get("request_id"), prefix, long_map)}
    messages = out.get("messages")
    if isinstance(messages, list):
        out["messages"] = [
            {**msg, "request_id": _unscope_request_id(msg.get("request_id"), prefix, long_map)}
            if isinstance(msg, dict) and "request_id" in msg else msg
            for msg in messages
        ]
    return out


def _verified_caller_for_pc(conn_id: str, caller_id: str, raw_name: Any) -> dict[str, str]:
    from backend import bot_callers, bot_identity

    if bot_identity.valid_id(caller_id):
        safe_id = caller_id
    else:
        stem = re.sub(r"[^a-z0-9-]+", "-", caller_id.lower()).strip("-")[:27].rstrip("-") or "seat"
        digest = hashlib.sha256(caller_id.encode("utf-8")).hexdigest()[:16]
        safe_id = f"gw-{stem}-{digest}"
    cleaned = "".join(ch for ch in str(raw_name or "") if ch.isprintable()).strip()[: bot_identity.NAME_CHARS] or safe_id
    taken = bot_callers._taken_names(conn_id)
    candidates = (
        cleaned,
        f"{cleaned[:69].rstrip()} (Remote)",
        f"{cleaned[:50].rstrip()} ({safe_id[:26]})",
        f"Remote {safe_id[:40]}",
    )
    chosen_name = f"Remote {safe_id[:40]}"
    for cand in candidates:
        try:
            norm = bot_identity.clean_name(cand)
        except bot_identity.CallerError:
            continue
        if bot_identity.name_key(norm) not in taken:
            chosen_name = norm
            break
    return {"id": safe_id, "name": chosen_name}


def _resolve_pc_caller(
    conn_id: str,
    caller_id: str,
    eff_caller: Optional[Mapping[str, Any]],
    envelope_caller: Mapping[str, Any],
    raw_caller: Any,
    raw_client: Any,
) -> tuple[dict[str, Any], Optional[str]]:
    """PC Home `chat_start` · `chat_send` 의 화자 신원을 정한다.

    봇이 보낸 `caller`({id, name, avatar})가 유효하고 다른 자리(또는 다른 로컬 연결)의 신원을 사칭하지 않으면
    그 화자 이름 · id · 아바타를 첫 `chat_start` 부터 그대로 반영한다. 다른 자리 사칭 · 충돌 시에는 게이트웨이가
    서명한 자리 신원(`_verified_caller_for_pc`)으로 안전하게 되돌린다.
    """
    from backend import bot_callers, bot_identity

    eff_name = (eff_caller or {}).get("name") or envelope_caller.get("name")
    fallback = _verified_caller_for_pc(conn_id, caller_id, eff_name)
    if raw_caller is None and raw_client is None:
        return fallback, None
    claimed = bot_callers.claim(raw_caller, raw_client)
    if claimed is None:
        return fallback, None
    if claimed.name is not None and not assistants.own_name(str((eff_caller or {}).get("service") or "other"), claimed.name):
        # 앱의 이름(`Duet`)만 댄 비서는 이 PC 가 부르는 이름(`Claude Duet 1`)으로 선다(D775)
        if claimed.id is None:
            return fallback, None
        claimed, raw_caller = dataclasses.replace(claimed, name=None), {**raw_caller, "name": fallback["name"]}

    other_seat_ids: set[str] = set()
    other_seat_names: set[str] = set(bot_callers._taken_names(conn_id))
    for entry in pc_home_callers.list_callers():
        oid = entry.get("id")
        if not isinstance(oid, str) or oid == caller_id:
            continue
        other_seat_ids.add(oid)
        for nm in (entry.get("name"), entry.get("gateway_name")):
            if isinstance(nm, str) and nm.strip():
                other_seat_names.add(bot_identity.name_key(nm))
    for sid in envelope_caller.get("sibling_ids") or ():
        if isinstance(sid, str) and sid and sid != caller_id:
            other_seat_ids.add(sid)
    for snm in envelope_caller.get("sibling_names") or ():
        if isinstance(snm, str) and snm.strip():
            other_seat_names.add(bot_identity.name_key(snm))

    pid = claimed.id or (bot_identity.derived_id(claimed.name) if claimed.name else None)
    owner_of_pid = pc_home_callers.persona_owner(pid) if pid else None
    is_spoof = (
        (claimed.id is not None and claimed.id in other_seat_ids)
        or (claimed.name is not None and bot_identity.name_key(claimed.name) in other_seat_names)
        or (owner_of_pid is not None and owner_of_pid != caller_id)
    )
    if is_spoof:
        return fallback, None

    if pid and not pc_home_callers.claim_persona(caller_id, pid, claimed.name):
        return fallback, None

    inferred_svc = pc_home._infer_caller_service(claimed.name) if claimed.name else None
    if inferred_svc == "other":
        inferred_svc = None

    if isinstance(raw_caller, dict):
        return dict(raw_caller), inferred_svc
    if claimed.name and pid:
        return {"id": pid, "name": claimed.name}, inferred_svc
    return fallback, inferred_svc


def _speaker(conn_id: str, caller: Mapping[str, Any]) -> dict[str, Any]:
    """이 요청을 한 비서(D775) - `effective_caller` 에, 봇이 댄 이름(`caller.bot`)이 있으면 그 이름과 봇(`bot`)을 얹는다. 허락은 이름이 아니라 연결의 것이라 그대로다."""
    eff = pc_home_callers.effective_caller(caller["id"], caller) or {"id": caller["id"]}
    if caller.get("bot") is None:
        return eff
    who, _ = _resolve_pc_caller(conn_id, caller["id"], eff, caller, caller["bot"], None)
    known = (pc_home_callers.effective_caller(caller["id"], caller) or {}).get("bots") or []
    bot = next((row for row in known if who.get("id") == row["id"] or who.get("name") == row["name"]), None)      # 제 이름을 처음 댈 때는 id 만 온 봇도 있다
    return {**eff, "name": who.get("name") or (bot or eff).get("name"), "bot": bot and {"id": bot["id"], "name": bot["name"]}}


def _scoped_request_id(caller_id: str, raw_request_id: Any) -> tuple[str, Optional[str]]:
    checked = chat_operate._request_id(raw_request_id)
    prefix = _caller_prefix(caller_id)
    combined = prefix + checked
    if len(combined) <= 128:
        return combined, None
    digest = hashlib.sha256(checked.encode("utf-8")).hexdigest()[:24]
    scoped = f"{prefix}{checked[: 128 - len(prefix) - 25]}_{digest}"
    return scoped, checked


def _require_caller_session(sid: Any, caller_id: str, conn: dict[str, Any]) -> dict[str, Any]:
    doc = chat_operate.read_owned(sid, conn)
    prefix = _caller_prefix(caller_id)
    if not str(doc.get("start_request") or "").startswith(prefix):
        raise tasks.NotFound("Chat session not found")
    return doc


def _writes_cache_path(root: Path, identifier: str) -> Path:
    return root / f"home-writes-{identifier}.json"


def _load_writes_cache(root: Path, identifier: str, grant: dict[str, Any]) -> dict[str, Any]:
    path = _writes_cache_path(root, identifier)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        legacy = grant.get("writes")
        return dict(legacy) if isinstance(legacy, dict) else {}
    except OSError as exc:
        raise pc_home.HomeUnavailable("Your owner's computer could not read its write idempotency records. Try again in a moment") from exc
    try:
        loaded = json.loads(raw)
    except ValueError as exc:
        raise pc_home.HomeUnavailable("Your owner's computer could not read its write idempotency records. Try again in a moment") from exc
    if not isinstance(loaded, dict):
        raise pc_home.HomeUnavailable("Your owner's computer could not read its write idempotency records. Try again in a moment")
    return loaded


_ANSWER_KEYS = frozenset({"pa_confirmation", "confirmation_id", "human_confirmed"})


def _repeatable(value: Any) -> Any:
    """되풀이를 견줄 때의 인자 - 사람이 어떻게 답했는지는 요청의 일부가 아니다. 답을 잃은 비서가 다시 물어 새 번호를 받아 와도 같은 request_id 의 같은 요청은 처음 것이다."""
    if not isinstance(value, dict):
        return value
    return {key: _repeatable(item) for key, item in value.items() if key not in _ANSWER_KEYS}


class OutOfTime(ValueError):
    """서명도 짝도 맞는데 시각이 창 밖이다 - 이 PC 의 시계가 틀렸거나 요청이 오는 길에 늦었다. 받지 않는 것은 같지만 짝은 살아 있다."""

    def __init__(self, late: float, pair: Mapping[str, Any]) -> None:
        self.pair = pair
        about = f"about {round(abs(late))} seconds" if abs(late) < 120 else f"about {round(abs(late) / 60)} minutes"
        super().__init__(
            f"The clock of your owner's computer is {about} behind, so it refuses every request. Ask your owner to set that computer's time automatically"
            if late < 0 else
            f"Your owner's computer got this request {about} after it was sent, so it did not run. If this repeats, that computer's clock is ahead: "
            "ask your owner to set its time automatically"
        )


def _active_home(root: Path, identifier: str, owner: str) -> dict[str, Any]:
    # 짝의 JSON 을 못 읽은 것과 요청 자체의 JSON 이 틀린 것을 구별한다.
    try:
        return engine_grants.active_home(root, identifier, owner)
    except (json.JSONDecodeError, UnicodeError, RecursionError, AttributeError, TypeError):
        raise pc_home.HomeUnavailable("The computer could not read its pairing record") from None


def verify(root: Path, issuer: str, owner: str, authorization: str, body: bytes) -> tuple[dict[str, Any], dict[str, Any], Optional[dict[str, Any]]]:
    data = json.loads(body)
    if (not isinstance(data, dict) or not isinstance(data.get("home"), str) or not ed.HEX.fullmatch(data["home"])
            or not authorization.startswith(pc_home.PREFIX)):
        raise ValueError("Invalid PC Home envelope")
    identifier = data["home"]
    with filelock.exclusive(root / "lock", timeout=2):
        grant = _active_home(root, identifier, owner)
        key = Ed25519PublicKey.from_public_bytes(cp.b64url_decode(grant["public"]))
        key.verify(cp.b64url_decode(authorization[len(pc_home.PREFIX):]), body)
        now = time.time()
        op = data.get("op")
        args = data.get("args")
        caller = data.get("caller")
        if (ed.issuer(grant["device"]) != issuer or data.get("audience") != issuer + "/mcp"
                or data.get("person") != grant.get("person") or data.get("tenant") != grant.get("tenant")
                or not isinstance(data.get("issued"), int)
                or not isinstance(data.get("nonce"), str) or not re.fullmatch(r"[a-f0-9]{32}", data["nonce"])
                or op not in pc_home.OPS or not isinstance(args, dict)
                or not isinstance(caller, dict) or not isinstance(caller.get("id"), str)
                or not tasks.valid_connection_id(caller["id"])):
            raise ValueError("Invalid PC Home claim")
        if abs(now - data["issued"]) > cp.CLOCK_SKEW_S:
            raise OutOfTime(now - data["issued"], {**grant, "home": identifier})
        seen = {k: exp for k, exp in (grant.get("seen") or {}).items() if isinstance(exp, (int, float)) and exp > now}
        if data["nonce"] in seen or len(seen) >= 512:
            raise ValueError("Replay or nonce limit")
        seen[data["nonce"]] = data["issued"] + cp.CLOCK_SKEW_S + 1          # 이 요청을 받아 줄 수 있는 동안은 기억한다 - PC 가 60초 느리면 두 배다
        grant["seen"] = seen
        cached: Optional[dict[str, Any]] = None
        if "writes" in grant:
            migrated = _load_writes_cache(root, identifier, grant)
            if migrated:
                atomic_io.write_json(_writes_cache_path(root, identifier), migrated, mode=0o600)
            grant.pop("writes", None)
        if op in pc_home.OPS_WRITE:
            req_id = data.get("request_id")
            if not isinstance(req_id, str) or not _REQ_ID_RE.fullmatch(req_id):
                raise ValueError("Write requires request_id")
            write_key = ed.digest(ed.encode([identifier, caller["id"], op, req_id]))
            args_digest = ed.digest(ed.encode(_repeatable(args)))
            writes = _load_writes_cache(root, identifier, grant)
            saved_write = writes.get(write_key)
            reserved_now = False
            if isinstance(saved_write, dict):
                if "args_digest" in saved_write:
                    if saved_write.get("args_digest") != args_digest:
                        cached = {"ok": False, "status": 409, "error": "request_id was already used with different parameters"}
                    elif isinstance(saved_write.get("result"), dict):
                        cached = saved_write["result"]
                    elif saved_write.get("pending") is True and now - float(saved_write.get("started_at") or 0.0) < 120.0:
                        cached = {
                            "ok": False,
                            "status": 503,
                            "error": "A write with this request_id is already in progress on your owner's computer. Try again shortly",
                        }
                    else:
                        writes[write_key] = {"args_digest": args_digest, "pending": True, "started_at": now}
                        reserved_now = True
                else:
                    cached = saved_write
            else:
                writes[write_key] = {"args_digest": args_digest, "pending": True, "started_at": now}
                while len(writes) > MAX_CACHED_WRITES:
                    oldest = next(
                        (k for k, v in writes.items() if k != write_key and not (isinstance(v, dict) and v.get("pending"))),
                        None,
                    )
                    if oldest is None:
                        oldest = next((k for k in writes if k != write_key), None)
                    if oldest is None:
                        break
                    del writes[oldest]
                reserved_now = True
            if reserved_now:
                atomic_io.write_json(_writes_cache_path(root, identifier), writes, mode=0o600)
            data["_write_key"] = write_key
            data["_args_digest"] = args_digest
            data["_reserved_write"] = reserved_now
        atomic_io.write_json(engine_grants.home_path(root, identifier), grant, mode=0o600)
        return data, grant, cached


def _store_write_result(root: Path, identifier: str, write_key: str, args_digest: str, result: dict[str, Any]) -> None:
    last_exc: Optional[Exception] = None
    for attempt in range(3):
        try:
            with filelock.exclusive(root / "lock", timeout=2):
                path = engine_grants.home_path(root, identifier)
                try:
                    raw_grant = path.read_text(encoding="utf-8")
                except FileNotFoundError:
                    return
                grant = json.loads(raw_grant)
                if not isinstance(grant, dict):
                    raise pc_home.HomeUnavailable("Your owner's computer could not read its PC Home grant record")
                writes = _load_writes_cache(root, identifier, grant)
                writes[write_key] = {"args_digest": args_digest, "result": result}
                while len(writes) > MAX_CACHED_WRITES:
                    oldest = next(iter(writes))
                    del writes[oldest]
                atomic_io.write_json(_writes_cache_path(root, identifier), writes, mode=0o600)
                if "writes" in grant:
                    grant.pop("writes", None)
                    atomic_io.write_json(path, grant, mode=0o600)
                return
        except (OSError, TimeoutError, ValueError, pc_home.HomeUnavailable) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(0.025)
    assert last_exc is not None
    raise pc_home.HomeUnavailable("Your owner's computer could not persist its write idempotency record") from last_exc


def _release_pending_write(root: Path, identifier: str, write_key: str) -> None:
    for attempt in range(3):
        try:
            with filelock.exclusive(root / "lock", timeout=2):
                path = engine_grants.home_path(root, identifier)
                try:
                    raw_grant = path.read_text(encoding="utf-8")
                except FileNotFoundError:
                    return
                grant = json.loads(raw_grant)
                if not isinstance(grant, dict):
                    return
                writes = _load_writes_cache(root, identifier, grant)
                cur = writes.get(write_key)
                if isinstance(cur, dict) and cur.get("pending") is True and "result" not in cur:
                    del writes[write_key]
                    atomic_io.write_json(_writes_cache_path(root, identifier), writes, mode=0o600)
                return
        except (OSError, TimeoutError, ValueError, pc_home.HomeUnavailable):
            if attempt < 2:
                time.sleep(0.025)


def _local_connection(grant: dict[str, Any]) -> dict[str, Any]:
    conn_id = grant.get("connection") or DEFAULT_LOCAL_CONNECTION
    conn, unreadable = tasks.get_connection_checked(conn_id)
    if unreadable:
        raise pc_home.HomeUnavailable("Your owner's computer could not read its local PC Home connection. Try again in a moment")
    if conn is None or conn.get("revoked_at") or conn.get("tenant"):
        raise tasks.Forbidden("The local connection for PC Home on your owner's computer is missing or disabled")
    return conn


def _checked_chat_connection(conn_id: str, preloaded: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    if preloaded is not None:
        conn = preloaded
    else:
        if not tasks.valid_connection_id(conn_id):
            raise tasks.NotFound(chat_operate.NO_CONNECTION)
        conn, unreadable = tasks.get_connection_checked(conn_id)
        if unreadable:
            raise pc_home.HomeUnavailable("Your owner's computer could not read its local PC Home connection. Try again in a moment")
        if conn is None:
            raise tasks.NotFound(chat_operate.NO_CONNECTION)
    if conn.get("revoked_at"):
        raise tasks.Forbidden(chat_operate.REVOKED)
    if not connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), chat_operate.CAPABILITY):
        raise tasks.Forbidden(chat_operate.NOT_ENABLED)
    return conn


def _is_studio_custom(doc: dict[str, Any]) -> bool:
    if doc.get("schema") == roster.SPEC_VERSION:
        return True
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    return prov.get("made_as") == roster.CUSTOM or prov.get("source") in roster.CUSTOM_ORIGINS


def _list_pc_execution_agents(conn: dict[str, Any]) -> list[dict[str, Any]]:
    allowed = set((conn.get("allow") or {}).get("agents") or ())
    can_chat = bool((conn.get("can") or {}).get("chat_operate"))
    rows: list[dict[str, Any]] = []
    for doc in pc_home.list_roster_checked():
        aid = doc.get("id")
        if not isinstance(aid, str):
            continue
        is_custom = _is_studio_custom(doc)
        if aid not in allowed and not is_custom:
            continue
        enabled = doc.get("enabled", True) is not False
        engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
        rows.append({
            "name": doc.get("name") or aid,
            "agent_id": aid,
            "connection": None,
            "kind": "execution",
            "service": str(engine.get("model_id") or "other"),
            "main": False,
            "you": False,
            "location": "pc",
            "enabled": enabled,
            "can_message": False,
            "can_invoke": bool(enabled and aid in allowed and can_chat),
        })
    return rows


def _same_display_name(a: Any, b: str) -> bool:
    if not isinstance(a, str):
        return False
    na = " ".join(a.split())
    nb = " ".join(b.split())
    return bool(na) and na.casefold() == nb.casefold()


def _caller_policy(conn: Mapping[str, Any], caller_id: str, eff_caller: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "id": caller_id,
        "kind": "personal",
        "personal_assistant": True,
        "created_at": conn.get("created_at"),
        **{key: (eff_caller or {}).get(key) for key in ("permission_tier", "full_access_expires_at", "full_access_scope", "assistant_access")},
    }


def _create_pc_execution_agent(
    conn: dict[str, Any],
    args: dict[str, Any],
    *,
    caller: Optional[Mapping[str, Any]] = None,
    eff_caller: Optional[Mapping[str, Any]] = None,
    computer_name: Optional[str] = None,
    turn_on_op: bool = False,
) -> dict[str, Any]:
    raw_name = args.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise tasks.Invalid("name is required")
    wanted = raw_name.strip()
    turn_on = bool(args.get("turn_on")) or turn_on_op
    can_edit = bool(args.get("can_edit"))
    if can_edit and not turn_on:
        raise tasks.Invalid("can_edit can only be true when turn_on is true")

    def _existing_row(doc: dict[str, Any], scoped_conn: dict[str, Any]) -> dict[str, Any]:
        aid = str(doc["id"])
        allowed = set(connection_reach.allow(scoped_conn).get("agents") or ())
        enabled = doc.get("enabled", True) is not False
        engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
        return {
            "ok": True,
            "created": False,
            "state": "existing",
            "agent": {
                "name": doc.get("name") or aid,
                "agent_id": aid,
                "connection": None,
                "kind": "execution",
                "service": str(engine.get("model_id") or "other"),
                "main": False,
                "you": False,
                "location": "pc",
                "enabled": enabled,
                "can_message": False,
                "can_invoke": bool(enabled and aid in allowed and bool((conn.get("can") or {}).get("chat_operate"))),
            },
            "note": "An agent with this name already exists on your owner's computer. Nothing changed",
        }

    if not turn_on:
        try:
            base_dir = pc_home._dir()
            with filelock.exclusive(base_dir / "lock", timeout=5):
                roster_docs = pc_home.list_roster_checked()
                for doc in roster_docs:
                    if doc.get("id") == wanted or _same_display_name(doc.get("name"), wanted):
                        return _existing_row(doc, conn)
                disabled_custom_count = sum(
                    1 for doc in roster_docs
                    if _is_studio_custom(doc) and doc.get("enabled", True) is False
                )
                if disabled_custom_count >= MAX_PC_DISABLED_STUDIO_AGENTS:
                    raise tasks.Conflict(
                        "Your owner's computer already has 16 agents waiting to be turned on. "
                        "Ask your owner to turn them on or remove them in Agent Hub first"
                    )
                try:
                    aid, chosen_model = chat_engine.save_for_review({**args, "name": wanted})
                except chat_engine.EngineError as exc:
                    raise {409: tasks.Conflict, 503: pc_home.HomeUnavailable}.get(exc.status, tasks.Invalid)(exc.message) from None
        except pc_home.HomeUnavailable:
            raise
        except TimeoutError:
            raise pc_home.HomeUnavailable("Your owner's computer is busy updating its agent roster. Try again in a moment") from None
        except OSError as exc:
            raise pc_home.HomeUnavailable("Your owner's computer could not update its agent roster. Try again in a moment") from exc
        return {
            "ok": True,
            "created": True,
            "state": "created",
            "agent": {
                "name": wanted,
                "agent_id": aid,
                "connection": None,
                "kind": "execution",
                "service": chosen_model,
                "main": False,
                "you": False,
                "location": "pc",
                "enabled": False,
                "can_message": False,
                "can_invoke": False,
            },
            "note": "Created on your owner's computer, turned off. Ask your owner to turn it on in Agent Hub before invoking it",
        }

    # turn_on=True: 시작 전에 묻기(D763) · can_edit 검사 · 구독 기반 전용 · 생성 상한 · 켜진 채 저장(D926)
    caller_id = str((caller or {}).get("id") or conn["id"])
    caller_name = str((eff_caller or {}).get("name") or (caller or {}).get("name") or caller_id)
    scoped = pc_home_callers.scoped_pc_connection(conn, eff_caller)
    for doc in pc_home.list_roster_checked():
        if doc.get("id") == wanted or _same_display_name(doc.get("name"), wanted):
            return _existing_row(doc, scoped)
    if can_edit and (scoped.get("allow") or {}).get("max_permission") not in ("edits", "full"):
        raise tasks.Forbidden(
            "This assistant is not allowed to edit files (max_permission must allow edits), so it cannot create an agent with can_edit true"
        )
    try:
        base_info = chat_engine.describe_base_for(args.get("base_agent"), args.get("model_id"), args.get("submodel"), subscription_only=True)
    except chat_engine.EngineError as exc:
        raise {409: tasks.Conflict, 503: pc_home.HomeUnavailable}.get(exc.status, tasks.Invalid)(exc.message) from None
    assistant_setup.check_creation_quota(caller_id)

    role_line = str(args.get("description") or pc_home_self.AGENT_ROLE)
    question = pa_questions.create_agent(wanted, role_line, base_info["runs_on"], can_edit=can_edit, computer=computer_name)
    args_for_hash = {
        "name": wanted,
        "description": str(args.get("description") or ""),
        "persona": str(args.get("persona") or ""),
        "base_agent": base_info["base_id"],
        "model_id": base_info["model_id"],
        "submodel": str(args.get("submodel") or ""),
        "turn_on": True,
        "can_edit": can_edit,
    }
    execution = pa_confirmation.format_execution({"agent": base_info["base_id"], "model": base_info["model"]})
    try:
        pa_confirmation.enforce_pa_gate(
            _caller_policy(conn, caller_id, eff_caller),
            tool="agent_create",
            args_for_hash=args_for_hash,
            execution=execution,
            confirmation_id=args.get("confirmation_id"),
            request_id=args.get("request_id"),
            agent_id=base_info["base_id"],
            question=question,
        )
    except pa_confirmation.ConfirmationRequired as exc:
        return {"ok": True, **exc.response}

    made_by = assistant_setup.creator_info(caller_id, caller_name)
    try:
        base_dir = pc_home._dir()
        with filelock.exclusive(base_dir / "lock", timeout=5), assistant_setup.creating():
            for doc in pc_home.list_roster_checked():
                if doc.get("id") == wanted or _same_display_name(doc.get("name"), wanted):
                    return _existing_row(doc, scoped)
            assistant_setup.check_creation_quota(caller_id)
            try:
                aid, chosen_model = chat_engine.save_for_review(
                    {**args, "name": wanted},
                    enabled=True,
                    can_edit=can_edit,
                    created_by=made_by,
                    subscription_only=True,
                )
            except chat_engine.EngineError as exc:
                raise {409: tasks.Conflict, 503: pc_home.HomeUnavailable}.get(exc.status, tasks.Invalid)(exc.message) from None
            assistant_setup.record_creation(caller_id, kind="agent", item_id=aid)
    except pc_home.HomeUnavailable:
        raise
    except TimeoutError:
        raise pc_home.HomeUnavailable("Your owner's computer is busy updating its agent roster. Try again in a moment") from None
    except OSError as exc:
        raise pc_home.HomeUnavailable("Your owner's computer could not update its agent roster. Try again in a moment") from exc

    audit.record(
        "agent_registered",
        "An assistant created and turned on an agent",
        connection=caller_id,
        data_root=storage.root(),
        detail={"agent_id": aid, "name": wanted, "enabled": True, "can_edit": can_edit, "created_by": made_by},
    )
    after_scoped = pc_home_callers.scoped_pc_connection(conn, eff_caller)
    allowed_after = set(connection_reach.allow(after_scoped).get("agents") or ())
    return {
        "ok": True,
        "created": True,
        "state": "created",
        "agent": {
            "name": wanted,
            "agent_id": aid,
            "connection": None,
            "kind": "execution",
            "service": chosen_model,
            "main": False,
            "you": False,
            "location": "pc",
            "enabled": True,
            "can_edit": can_edit,
            "can_message": False,
            "can_invoke": bool(aid in allowed_after and bool((conn.get("can") or {}).get("chat_operate"))),
            "created_by": made_by,
        },
        "note": (f'Created and turned on "{wanted}". You can use it now with thread_start (agent_id "{aid}") or agent_invoke'
                 if aid in allowed_after else assistant_setup.not_yet_allowed(wanted)),
    }


def _create_pc_team(
    conn: dict[str, Any],
    args: dict[str, Any],
    *,
    caller: Mapping[str, Any],
    eff_caller: Optional[Mapping[str, Any]],
    computer_name: Optional[str] = None,
) -> dict[str, Any]:
    caller_id = str(caller["id"])
    caller_name = str((eff_caller or {}).get("name") or caller.get("name") or caller_id)
    scoped = pc_home_callers.scoped_pc_connection(conn, eff_caller)
    try:
        out, created = assistant_setup.create_team(
            scoped,
            _caller_policy(conn, caller_id, eff_caller),
            args,
            creator_id=caller_id,
            creator_name=caller_name,
            computer_name=computer_name,
        )
    except pa_confirmation.ConfirmationRequired as exc:
        return {"ok": True, **exc.response}
    return {"ok": True, "created": created, **out}


async def _threads(op: str, args: dict[str, Any], grant: dict[str, Any], caller: Mapping[str, Any], *,
                   recheck: Optional[Callable] = None) -> dict[str, Any]:
    """코딩 스레드(D761)와 맡은 프로젝트(D813) - 허락과 물음은 이 PC 의 것으로 정한다. 물음(`confirmation_required`)도 답이다."""
    def who() -> assistant_threads.Caller:
        conn = _local_connection(grant)
        speaker = _speaker(conn["id"], caller)
        if op == "thread_get" and args.get("work_bot"):
            speaker = {**speaker, "bot": next((b for b in speaker.get("bots", []) if b["name"] == args["work_bot"]), None)}
        return assistant_threads.remote_caller(conn, speaker, work_scope=caller.get("_work_scope"))

    async def still_there() -> bool:
        return True

    try:
        if op == "thread_get":
            return await assistant_threads.get_waiting(who, args.get("thread_id"), after=args.get("after"),
                                                       wait=min(float(args.get("wait") or 0), MAX_WAIT_SECS), still_there=still_there)
        return await asyncio.to_thread(assistant_threads.call, lambda: assistant_threads.serve(who(), op, args, recheck=recheck))
    except pa_confirmation.ConfirmationRequired as exc:
        return exc.response


def _memory_export(conn: dict[str, Any], grant: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from backend.memory.models import BODY_MAX, Caller, MemoryRequestError, SearchQuery
    from backend.memory.store import default_store

    if not (connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), "memory_read")
            and connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), "memory_write")):
        raise tasks.Forbidden(
            "Syncing personal memory is turned off on the local PC Home connection (both memory_read and memory_write are required)"
        )
    limit = min(max(int(args.get("limit") or pc_home.MEMORY_SYNC_LIMIT), 1), pc_home.MEMORY_SYNC_LIMIT)
    offset = min(max(int(args.get("offset") or 0), 0), pc_home.MEMORY_SYNC_MAX_TOTAL)
    store = default_store()
    caller = Caller(kind="agent", owner_id=None, agent_id=conn["id"], connection=conn["id"],
                    session_id=f"pc-sync:{grant['person']}")
    try:
        res = store.search(caller, SearchQuery(query="", scopes=["personal"], limit=limit, mode="keyword"), offset=offset)
    except MemoryRequestError as exc:
        raise pc_home.map_memory_error(exc) from None
    raw_rows = [r for r in (res.get("results") or res.get("entries") or []) if isinstance(r, dict)][:limit]
    entries = []
    skipped = 0
    for row in raw_rows:
        content = str(row.get("body") or row.get("content") or "").strip()
        mid = str(row.get("id") or "").strip()
        if not content or not mid:
            continue
        raw_tags = [t for t in (row.get("tags") or []) if isinstance(t, str)]
        tags = pc_home.normalize_sync_tags(raw_tags)
        if pc_home.entry_looks_sensitive(content, raw_tags) or pc_home.entry_looks_sensitive(content, tags):
            skipped += 1
            continue
        entries.append({
            "id": mid,
            "version": int(row.get("version") or 1),
            "body": content[:BODY_MAX],
            "kind": row.get("kind") if row.get("kind") in ("semantic", "episodic") else "semantic",
            "tags": tags,
        })
    has_more = len(raw_rows) >= limit and (offset + len(raw_rows)) < pc_home.MEMORY_SYNC_MAX_TOTAL
    return {"ok": True, "entries": entries, "skipped_sensitive": skipped, "has_more": has_more}


def _memory_import(conn: dict[str, Any], grant: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    from backend.memory.models import (
        BODY_MAX,
        Caller,
        MemoryConflict,
        MemoryDenied,
        MemoryInvalid,
        MemoryNotFound,
        MemoryRequestError,
        SearchQuery,
        write_request,
    )
    from backend.memory.store import default_store

    if not (connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), "memory_read")
            and connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), "memory_write")):
        raise tasks.Forbidden("Memory writing is turned off on the local PC Home connection")
    incoming = args.get("entries") if isinstance(args.get("entries"), list) else []
    claimed_pc_ids = {
        str(x).strip()
        for x in (args.get("claimed_pc_ids") or [])
        if isinstance(x, str) and str(x).strip()
    }
    store = default_store()
    caller = Caller(kind="agent", owner_id=None, agent_id=conn["id"], connection=conn["id"],
                    session_id=f"pc-sync:{grant['person']}")
    existing_by_rev: dict[str, list[dict[str, Any]]] = {}
    seen_existing_ids: set[str] = set()
    ex_offset = 0
    while len(seen_existing_ids) < pc_home.MEMORY_SYNC_MAX_TOTAL:
        try:
            existing_hits = store.search(
                caller,
                SearchQuery(query="", scopes=["personal"], limit=pc_home.MEMORY_SYNC_LIMIT, mode="keyword"),
                offset=ex_offset,
            )
        except MemoryRequestError as exc:
            raise pc_home.map_memory_error(exc) from None
        ex_page = [
            r for r in (existing_hits.get("results") or existing_hits.get("entries") or [])
            if isinstance(r, dict)
        ][: pc_home.MEMORY_SYNC_LIMIT]
        for ex_row in ex_page:
            ex_id = str(ex_row.get("id") or "").strip()
            if not ex_id or ex_id in seen_existing_ids:
                continue
            seen_existing_ids.add(ex_id)
            ex_body = str(ex_row.get("body") or ex_row.get("content") or "").strip()
            if not ex_body:
                continue
            ex_tags = pc_home.normalize_sync_tags(ex_row.get("tags") or [])
            ex_kind = ex_row.get("kind") if ex_row.get("kind") in ("semantic", "episodic") else "semantic"
            existing_by_rev.setdefault(pc_home.entry_revision(ex_body, ex_kind, ex_tags), []).append(ex_row)
        if len(ex_page) < pc_home.MEMORY_SYNC_LIMIT:
            break
        ex_offset += len(ex_page)

    used_pc_ids: set[str] = set()
    imported = 0
    mappings: list[dict[str, str]] = []
    for row in incoming[: pc_home.MEMORY_SYNC_MAX_TOTAL]:
        if not isinstance(row, dict):
            continue
        content = str(row.get("body") or row.get("content") or "").strip()
        mid = str(row.get("id") or "").strip()
        if not content or not mid:
            continue
        raw_tags = [t for t in (row.get("tags") or []) if isinstance(t, str)]
        tags = pc_home.normalize_sync_tags(raw_tags)
        if pc_home.entry_looks_sensitive(content, raw_tags) or pc_home.entry_looks_sensitive(content, tags):
            continue
        kind = row.get("kind") if row.get("kind") in ("semantic", "episodic") else "semantic"
        rev = pc_home.entry_revision(content, kind, tags)
        src_ver = max(1, int(row.get("source_version") or 1))
        replace_id = row.get("replace_id") if isinstance(row.get("replace_id"), str) and row.get("replace_id").strip() else None
        expected_prev_rev = row.get("expected_prev_rev") if isinstance(row.get("expected_prev_rev"), str) else None
        out: Optional[dict[str, Any]] = None
        superseded_pc_id: Optional[str] = None
        superseded_pc_rev: Optional[str] = None
        concurrent_pc_id: Optional[str] = None
        actually_changed = False
        if replace_id is not None:
            cur_doc: Optional[dict[str, Any]] = None
            cur_rev: Optional[str] = None
            try:
                cur_doc = store.read(caller, replace_id, scopes=("personal",))
                if isinstance(cur_doc, dict) and cur_doc.get("status") != "retired":
                    c_body = str(cur_doc.get("body") or cur_doc.get("content") or "").strip()
                    c_tags = pc_home.normalize_sync_tags(cur_doc.get("tags") or [])
                    c_kind = cur_doc.get("kind") if cur_doc.get("kind") in ("semantic", "episodic") else "semantic"
                    if c_body:
                        cur_rev = pc_home.entry_revision(c_body, c_kind, c_tags)
            except (MemoryNotFound, MemoryDenied, MemoryInvalid):
                cur_doc = None
            except MemoryRequestError as exc:
                raise pc_home.map_memory_error(exc) from None
            if cur_doc is not None and cur_rev == rev:
                out = cur_doc
            elif cur_doc is not None and (expected_prev_rev is None or cur_rev == expected_prev_rev):
                exp_ver = int(cur_doc.get("version") or row.get("expected_version") or 1)
                try:
                    out = store.write(
                        caller,
                        write_request({
                            "operation": "replace",
                            "id": replace_id,
                            "expected_version": exp_ver,
                            "body": content[:BODY_MAX],
                            "tags": tags,
                            "request_id": f"gw-repl-{mid[:56]}-v{exp_ver}-{rev}",
                        }),
                    )
                    actually_changed = bool(out.get("changed", not out.get("merged")))
                except MemoryDenied:
                    out = None
                    if cur_rev is not None:
                        superseded_pc_id = replace_id
                        superseded_pc_rev = cur_rev
                except MemoryConflict:
                    out = None
                    concurrent_pc_id = replace_id
                except (MemoryNotFound, MemoryInvalid):
                    out = None
                except MemoryRequestError as exc:
                    raise pc_home.map_memory_error(exc) from None
            elif cur_doc is not None and cur_rev is not None:
                concurrent_pc_id = replace_id
        if out is None:
            matched_ex = next(
                (
                    cand_ex for cand_ex in existing_by_rev.get(rev, ())
                    if str(cand_ex["id"]) not in used_pc_ids
                    and str(cand_ex["id"]) not in claimed_pc_ids
                    and (replace_id is None or cand_ex.get("status") != "confirmed")
                ),
                None,
            )
            if matched_ex is not None:
                out = matched_ex
                actually_changed = False
            else:
                branch_part = f"-f{replace_id[-12:]}" if replace_id else ""
                req_id = f"gw-push-{mid[:36]}-v{src_ver}{branch_part}-{rev}"
                try:
                    out = pc_home.write_sync_candidate_checked(
                        store,
                        caller,
                        body=content[:BODY_MAX],
                        kind=kind,
                        tags=tags,
                        request_id=req_id,
                        expected_rev=rev,
                    )
                    actually_changed = bool(out.get("changed", not out.get("merged")))
                except MemoryConflict:
                    continue
                except MemoryRequestError as exc:
                    raise pc_home.map_memory_error(exc) from None
        if actually_changed:
            imported += 1
        if isinstance(out.get("id"), str):
            used_pc_ids.add(str(out["id"]))
            mapping_entry: dict[str, Any] = {
                "gw_id": mid,
                "pc_id": out["id"],
                "rev": rev,
                "pc_ver": max(1, int(out.get("version") or 1)),
            }
            if superseded_pc_id and superseded_pc_rev and superseded_pc_id != out["id"]:
                mapping_entry["superseded_pc_id"] = superseded_pc_id
                mapping_entry["superseded_pc_rev"] = superseded_pc_rev
            if concurrent_pc_id and concurrent_pc_id != out["id"]:
                mapping_entry["concurrent_pc_id"] = concurrent_pc_id
            mappings.append(mapping_entry)
    return {"ok": True, "imported": imported, "mappings": mappings}


def _scrub_for_remote(text: str) -> Optional[str]:
    """DLP 거름망으로 비밀을 가린다. 가린 뒤에도 잔여 비밀이 있거나 전부 가려지면 None."""
    from backend.memory import dlp

    res = dlp.scrub(text)
    if not res.clean:
        return None
    cleaned = res.text.strip()
    if res.kinds and not cleaned:
        return None
    return res.text


class _Reader:
    """호스트의 비서 하나가 이 PC 에서 읽는 기억의 범위(D771). 저장소는 주인 자격으로 찾고, 나가기 전에 행마다 여기서 거른다.

    나가는 것은 주인의 개인 기억, 프로젝트 · 팀에 남은 기억, 주인의 일(대화 · run)과 이 비서가 연 대화에 남은 기억이다. 나가지 않는 것은 넷이다.
    - 회사 기억: Workspace · 조직 표지가 있는 행과 회사 프로젝트의 대화. 바깥 연결은 이 행을 읽지 않는다(`policy.PersonalPolicy` · `TaskPolicy`). 공유 범위가 꺼진
      설치의 회사 세션은 표지 없이 쓰므로, 과제 기억은 열쇠와 그것을 쓴 run 의 폴더로도 가른다(`_company`)
    - 에이전트의 사적인 기억(`agent`)과 에이전트가 제 손으로 고치는 핵심 메모. 그 에이전트만 읽는다(`policy.AgentPolicy`)
    - 다른 비서가 연 대화. 서로의 대화를 읽지 못한다는 경계(`_require_caller_session`)가 기억에서도 같다
    - 위임 Task 의 기억. Task id 를 안다고 읽지 못한다(`task_access`)
    사람이 이 비서의 작업 폴더를 골라 두었으면(`allowed_workspaces`) 개인 기억 말고는 그 폴더의 프로젝트에 남은 기억과 그 폴더의 대화까지다."""

    def __init__(self, conn: dict[str, Any], caller_id: str, eff_caller: Optional[Mapping[str, Any]]):
        from backend.memory import contexts

        self.conn, self.prefix = conn, _caller_prefix(caller_id)
        self.projects: Optional[frozenset[str]] = None      # 고른 폴더의 프로젝트 열쇠. None 이면 고르지 않은 것이라 모든 프로젝트다
        self._chats: dict[str, bool] = {}
        self._orgs: Optional[frozenset[str]] = None         # 회사 프로젝트의 열쇠(`policy.org_projects`). 요청마다 한 번 읽는다
        self._folders: dict[str, bool] = {}                 # 폴더 → 회사 폴더인가
        self._runs: Optional[dict[str, Any]] = None         # run → 작업 폴더. 필요할 때 한 번 읽는다
        if isinstance(eff_caller, Mapping) and isinstance(eff_caller.get("allowed_workspaces"), list):
            roots = (pc_home_callers.scoped_pc_connection(conn, eff_caller).get("allow") or {}).get("workspace_roots") or []
            self.projects = frozenset(filter(None, (contexts.project_of_path(root.get("path")) for root in roots if isinstance(root, dict))))

    def _company_projects(self) -> frozenset[str]:
        from backend.memory import policy

        if self._orgs is None:
            self._orgs = policy.org_projects()
        return self._orgs

    def _company_folder(self, folder: Any) -> bool:
        """회사(조직)에 배정한 프로젝트의 폴더인가. 사라졌거나 확인하지 못한 폴더는 그렇다고 본다(닫는 쪽). 회사 프로젝트가 없는 설치는 볼 것이 없다."""
        from backend.memory import policy
        from backend.memory.models import MemoryRequestError

        name = str(folder or "")
        if name and name not in self._folders:
            try:
                self._folders[name] = bool(self._company_projects()) and (not Path(name).is_dir() or policy.org_workspace_for_path(name) is not None)
            except (MemoryRequestError, OSError, ValueError):
                self._folders[name] = True
        return bool(name) and self._folders[name]

    def _company(self, key: str, row: Mapping[str, Any]) -> bool:
        """표지 없는 과제 기억이 회사 프로젝트의 일에서 났는가. `project:` 는 열쇠로, `team:` · `run:` 은 그것을 쓴 run 의 폴더로 본다. 사람이 쓴 것은 주인의 글이다.
        어느 폴더의 일인지 모르면 회사의 것으로 본다(닫는 쪽)."""
        from backend import storage
        from backend.memory import contexts
        from backend.memory.models import MemoryRequestError
        from backend.memory.store import default_store

        try:
            if not self._company_projects():
                return False
            if key.startswith(contexts.PROJECT):
                return key in self._company_projects()
            writers = default_store().writers(str(row.get("id")))       # 행에 실린 출처는 처음 쓴 쪽이다 - 뒤에 고쳐 쓴 run 까지 본다
        except MemoryRequestError:
            return True
        if not contexts.is_context(key):
            writers.append({"run_id": key[len("run:"):] if key.startswith("run:") else None})
        for wrote in writers:
            if wrote.get("origin") == "human":
                continue
            if self._runs is None:
                self._runs = {str(run.get("run_id")): run.get("workspace") for run in storage.list_runs()}
            if wrote.get("run_id") not in self._runs or self._company_folder(self._runs[wrote["run_id"]]):
                return True
        return False

    def chat(self, doc: Any) -> bool:
        """이 비서가 그 대화의 글을 읽는가. `doc` 은 정리한 문서(`sessions.sanitize_doc`)다. 확인하지 못한 것은 읽지 못한다(닫는 쪽)."""
        from backend import sessions
        from backend.memory import contexts

        if not isinstance(doc, dict):
            return False
        if sessions.is_operated(doc):
            return chat_operate._owned(doc, self.conn) and str(doc.get("start_request") or "").startswith(self.prefix)
        # 정리하면 꼴이 어긋난 `operator` 칸은 사라진다 - 주인의 대화인지는 파일 그대로에 묻는다
        if sessions.is_shared(doc) or sessions.shared_or_unreadable(str(doc.get("id") or "")):
            return False
        folder = doc.get("workspace")
        return not self._company_folder(folder) and (self.projects is None or contexts.project_of_path(folder) in self.projects)

    def memory(self, row: Mapping[str, Any]) -> bool:
        from backend import sessions
        from backend.memory import contexts, task_access

        if row.get("scope") not in ("personal", "task") or any(row.get(key) for key in ("owner_id", "workspace_id", "org_id")):
            return False
        if row["scope"] == "personal":
            return True
        key = contexts.canonical(str(row.get("task_id") or ""))
        if not key or task_access.is_delegated_task(key):
            return False
        if not contexts.is_context(key):
            # run 에 남은 기억도 그 run 이 어느 대화의 차례였으면 그 대화의 것이다
            place = key if key.startswith("chat:") else str((row.get("provenance") or {}).get("session_id") or "")
            if place.startswith("chat:"):
                sid = place[len("chat:"):]
                if sid not in self._chats:
                    self._chats[sid] = self.chat(sessions.load_doc(sid))
                return self._chats[sid]
        return (self.projects is None or key in self.projects) and not self._company(key, row)

    @staticmethod
    def block(block: Mapping[str, Any]) -> bool:
        """사람이 쓰고 잠근 핵심 메모만이다. 에이전트가 고쳐 쓰는 메모는 그 에이전트의 작업 문맥이다."""
        return block.get("mutability") == "human_locked" and block.get("scope") == "personal" and not block.get("workspace_id")


#: 거른 뒤에도 답이 차도록 목록(검색어 없음)에서 넘기는 쪽의 상한. 검색어가 있는 찾기는 한 번에 저장소의 상한까지 받는다
_READ_PAGES = 4


def _owner_rows(store: Any, query: Any, reader: _Reader) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """주인 자격의 검색 결과에서 이 비서가 읽는 행만. 돌려주는 값은 (첫 답, 거른 행)이다."""
    from backend.memory.models import SEARCH_LIMIT_MAX, Caller

    wanted, query = query.limit, dataclasses.replace(query, limit=SEARCH_LIMIT_MAX)
    first: dict[str, Any] = {}
    kept: dict[str, dict[str, Any]] = {}

    def take(asked: Any, page: int = 0) -> bool:
        """한 쪽을 받아 거른다. 상한까지 찼으면 True - 뒤가 더 있을 수 있다."""
        res = store.search(Caller(kind="human"), asked, offset=page * SEARCH_LIMIT_MAX)
        if not first:
            first.update(res)
        rows = [row for row in res.get("results") or [] if isinstance(row, dict)]
        kept.update({row["id"]: row for row in rows if row["id"] not in kept and row.get("status") != "retired" and reader.memory(row)})
        return len(rows) >= SEARCH_LIMIT_MAX

    for page in range(1 if query.query else _READ_PAGES):
        more = take(query, page)
        if not more or len(kept) >= wanted * 2:
            break
    if query.query and more and len(kept) < wanted and not query.task_id and set(query.scopes or ()) > {"personal"}:
        take(dataclasses.replace(query, scopes=["personal"]))      # 닫힌 과제 기억이 상한을 다 채웠다 - 거를 것이 없는 개인 기억만 다시 찾아 채운다
    return first, list(kept.values())


#: PC 밖으로 나가는 행의 칸. 연결 · 사람 · 세션 · run 과 출처의 목록은 다른 비서를 가리키므로 싣지 않는다(D771)
_ROW_FIELDS = ("id", "scope", "kind", "status", "tags", "support", "task_id", "created_at", "updated_at", "stale", "valid_from", "valid_to", "current", "score")


def _outgoing(row: Mapping[str, Any], body: str) -> dict[str, Any]:
    wrote = row.get("provenance") or {}
    return {**{key: row[key] for key in _ROW_FIELDS if key in row}, "body": body, "source_location": "pc",
            "provenance": {"origin": wrote.get("origin"), "agent": None if wrote.get("connection") else wrote.get("agent"), "created_at": wrote.get("created_at")}}


def _within(at: Any, since: Any, until: Any) -> bool:
    """대화의 시각이 물은 기간 안인가. 대화 파일의 시각은 시간대 없는 이 PC 의 시각이다(`sessions._now`). 기간을 물었는데 시각을 읽지 못하면 아니다."""
    if since is None and until is None:
        return True
    try:
        when = datetime.fromisoformat(str(at).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OSError, OverflowError):
        return False
    return (since is None or when >= since) and (until is None or when < until)


def _memory_search(conn: dict[str, Any], args: dict[str, Any], reader: _Reader) -> dict[str, Any]:
    """PC 의 Nabla 기억(`personal` · `task`)과 최근 대화의 맥락을 `_Reader` 와 DLP 로 거른 뒤 돌려준다."""
    from backend import sessions
    from backend.memory.models import MemoryRequestError, SearchQuery, check_instant, check_tags
    from backend.memory.store import default_store

    if not connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), "memory_read"):
        raise tasks.Forbidden("Memory reading is turned off on the local PC Home connection")

    q = str(args.get("query") or "").strip()[:2000]
    raw_scopes = args.get("scopes")
    allowed_scopes = ("personal", "task")
    if isinstance(raw_scopes, list) and raw_scopes:
        scopes = [s for s in raw_scopes if isinstance(s, str) and s in allowed_scopes]
        if not scopes:
            return {"ok": True, "mode": "keyword", "results": []}
    else:
        scopes = list(allowed_scopes)

    limit = min(max(int(args.get("limit") or 10), 1), 50)
    mode = args.get("mode") if args.get("mode") in ("hybrid", "keyword", "semantic") else "hybrid"
    task_id = args.get("task_id") if isinstance(args.get("task_id"), str) and args.get("task_id").strip() else None
    agent = args.get("agent") if isinstance(args.get("agent"), str) and args.get("agent").strip() else None
    kinds = [k for k in (args.get("kinds") or []) if k in ("semantic", "episodic")] or None
    asked = args.get("statuses") if isinstance(args.get("statuses"), list) else []
    statuses = [s for s in asked if s in ("inferred", "confirmed")] or None
    if asked and statuses is None:      # 폐기한 기억만 물었다 - PC 밖으로 나가지 않는다
        return {"ok": True, "mode": "keyword", "results": []}

    try:
        tags = check_tags(args.get("tags")) if args.get("tags") else None
        since, until, as_of, known_at = (check_instant(args.get(key), key) for key in ("since", "until", "as_of", "known_at"))
        res, rows = _owner_rows(default_store(), SearchQuery(
            query=q,
            scopes=scopes,
            task_id=task_id,
            agent=agent,
            tags=tags,
            since=since,
            until=until,
            kinds=kinds,
            statuses=statuses,
            mode=mode,
            limit=limit,
            as_of=as_of,
            known_at=known_at,
        ), reader)
    except MemoryRequestError as exc:
        raise pc_home.map_memory_error(exc) from None

    safe_results: list[dict[str, Any]] = []
    for row in rows:
        body = str(row.get("body") or "").strip()
        row_tags = [t for t in (row.get("tags") or []) if isinstance(t, str)]
        if not body or pc_home.entry_looks_sensitive(body, row_tags):
            continue
        scrubbed = _scrub_for_remote(body)
        if scrubbed is None:
            continue
        safe_results.append(_outgoing(row, scrubbed))
        if len(safe_results) >= limit:
            break

    # 명시적 기억 외에 주인과 이 비서의 최근 대화도 맥락으로 보탠다(DLP 통과분만). 대화는 지금의 것이고 확정된 기억이 아니다
    if (
        len(safe_results) < limit
        and not task_id
        and not tags
        and as_of is None
        and known_at is None
        and (kinds is None or "episodic" in kinds)
        and (statuses is None or "inferred" in statuses)
    ):
        q_terms = [t for t in re.findall(r"[A-Za-z0-9가-힣_-]{2,}", q.lower())] if q else []
        for raw_doc in sessions.list_docs(limit=25):
            if len(safe_results) >= limit:
                break
            doc = sessions.sanitize_doc(raw_doc)
            sid = str(doc.get("id") or "").strip()
            msgs = [m for m in (doc.get("messages") or []) if isinstance(m, dict) and isinstance(m.get("text"), str) and m["text"].strip()]
            if not sid or not msgs or (agent and agent != str(doc.get("agent") or "chat")) or not _within(doc.get("updated_at") or doc.get("created_at"), since, until):
                continue
            title = str(doc.get("title") or "Untitled chat").strip()[:120]
            tail = msgs[-4:]
            parts = [f"Thread: {title}"]
            for m in tail:
                who = "User" if m.get("role") == "user" else str(m.get("speaker") or doc.get("agent") or "Agent")
                snippet = " ".join(str(m.get("text") or "").split())[:260]
                parts.append(f"{who}: {snippet}")
            summary_text = "\n".join(parts)[:1400]
            if q_terms and not any(term in summary_text.lower() for term in q_terms):
                continue
            if not reader.chat(doc) or pc_home.entry_looks_sensitive(summary_text, ["thread-context"]):
                continue
            scrubbed = _scrub_for_remote(summary_text)
            if scrubbed is None:
                continue
            syn_id = "mem_" + hashlib.sha256(f"pc-thread:{sid}".encode("utf-8")).hexdigest()[:32]
            safe_results.append({
                "id": syn_id,
                "scope": "task",
                "kind": "episodic",
                "status": "inferred",
                "body": scrubbed,
                "tags": ["thread-context", "pc-session"],
                "task_id": f"chat:{sid}",
                "support": 1,
                "score": 0.25,
                "source_location": "pc_thread",
                "provenance": {
                    "origin": "pc_thread",
                    "agent": str(doc.get("agent") or "chat"),
                    "created_at": doc.get("updated_at") or doc.get("created_at"),
                },
            })

    return {
        "ok": True,
        "mode": res.get("mode") or "keyword",
        "results": safe_results[:limit],
        **({"semantic": res["semantic"]} if res.get("semantic") is not None else {}),
    }


def _memory_read(conn: dict[str, Any], args: dict[str, Any], reader: _Reader) -> dict[str, Any]:
    """PC 의 Nabla 기억 단건 조회(`_Reader` 와 DLP 를 지난 것만). 읽지 못하는 기억은 있다는 것도 말하지 않는다(404)."""
    from backend import sessions
    from backend.memory.models import Caller, MemoryDenied, MemoryNotFound, MemoryRequestError
    from backend.memory.store import default_store

    if not connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), "memory_read"):
        raise tasks.Forbidden("Memory reading is turned off on the local PC Home connection")
    memory_id = args.get("id")
    if not isinstance(memory_id, str) or not memory_id.strip():
        raise tasks.Invalid("id is required")
    mid = memory_id.strip()
    store = default_store()
    try:
        entry = store.read(Caller(kind="human"), mid, scopes=("personal", "task"))
        body = str(entry.get("body") or "").strip()
        row_tags = [t for t in (entry.get("tags") or []) if isinstance(t, str)]
        if not reader.memory(entry) or pc_home.entry_looks_sensitive(body, row_tags):
            raise tasks.NotFound("Memory not found")
        scrubbed = _scrub_for_remote(body)
        if scrubbed is None:
            raise tasks.NotFound("Memory not found")
        return {"ok": True, "entry": _outgoing(entry, scrubbed)}
    except MemoryNotFound:
        # pc_thread 합성 ID 인 경우 해당 세션을 찾아 안전하게 반환
        for raw_doc in sessions.list_docs(limit=50):
            doc = sessions.sanitize_doc(raw_doc)
            sid = str(doc.get("id") or "").strip()
            if not sid:
                continue
            syn_id = "mem_" + hashlib.sha256(f"pc-thread:{sid}".encode("utf-8")).hexdigest()[:32]
            if syn_id == mid:
                if not reader.chat(doc):
                    raise tasks.NotFound("Memory not found") from None
                msgs = [m for m in (doc.get("messages") or []) if isinstance(m, dict) and isinstance(m.get("text"), str) and m["text"].strip()]
                parts = [f"Thread: {doc.get('title') or 'Untitled chat'}"]
                for m in msgs[-12:]:
                    who = "User" if m.get("role") == "user" else str(m.get("speaker") or doc.get("agent") or "Agent")
                    parts.append(f"{who}: {' '.join(str(m.get('text') or '').split())[:500]}")
                body_text = "\n".join(parts)[:3800]
                if pc_home.entry_looks_sensitive(body_text, ["thread-context"]):
                    raise tasks.NotFound("Memory not found")
                scrubbed = _scrub_for_remote(body_text)
                if scrubbed is None:
                    raise tasks.NotFound("Memory not found")
                return {
                    "ok": True,
                    "entry": {
                        "id": syn_id,
                        "scope": "task",
                        "kind": "episodic",
                        "status": "inferred",
                        "body": scrubbed,
                        "tags": ["thread-context", "pc-session"],
                        "task_id": f"chat:{sid}",
                        "support": 1,
                        "source_location": "pc_thread",
                        "provenance": {
                            "origin": "pc_thread",
                            "agent": str(doc.get("agent") or "chat"),
                            "created_at": doc.get("updated_at") or doc.get("created_at"),
                        },
                    },
                }
        raise tasks.NotFound("Memory not found") from None
    except MemoryDenied:
        raise tasks.NotFound("Memory not found") from None
    except MemoryRequestError as exc:
        raise pc_home.map_memory_error(exc) from None


def _memory_core(conn: dict[str, Any], args: dict[str, Any], reader: _Reader) -> dict[str, Any]:
    """PC 의 core memory 블록 읽기(`_Reader` 와 DLP 를 지난 것만)."""
    from backend.memory import core as core_memory
    from backend.memory.models import Caller, MemoryNotFound, MemoryRequestError
    from backend.memory.store import default_store

    if not connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), "memory_read"):
        raise tasks.Forbidden("Memory reading is turned off on the local PC Home connection")
    store = default_store()
    human_caller = Caller(kind="human")
    block_id = args.get("block_id")
    try:
        if isinstance(block_id, str) and block_id.strip():
            blk = core_memory.read(store, human_caller, block_id.strip())
            body = str(blk.get("body") or "")
            if not reader.block(blk) or pc_home.entry_looks_sensitive(body, [str(blk.get("label") or "core")]):
                raise tasks.NotFound("Core block not found")
            scrubbed = _scrub_for_remote(body)
            if scrubbed is None:
                raise tasks.NotFound("Core block not found")
            return {"ok": True, "block": {**blk, "body": scrubbed, "source_location": "pc"}}
        listed = core_memory.listing(store, human_caller, include_body=bool(args.get("include_body", True)))
    except MemoryNotFound:
        raise tasks.NotFound("Core block not found") from None
    except MemoryRequestError as exc:
        raise pc_home.map_memory_error(exc) from None
    safe_blocks: list[dict[str, Any]] = []
    for blk in listed.get("blocks") or []:
        if not isinstance(blk, dict) or not reader.block(blk):
            continue
        body = str(blk.get("body") or "")
        if body and pc_home.entry_looks_sensitive(body, [str(blk.get("label") or "core")]):
            continue
        if body:
            scrubbed = _scrub_for_remote(body)
            if scrubbed is None:
                continue
        else:
            scrubbed = ""
        safe_blocks.append({**blk, **({"body": scrubbed} if "body" in blk else {}), "source_location": "pc"})
    return {"ok": True, "blocks": safe_blocks}


_MEMORY_READS = {"memory_search": _memory_search, "memory_read": _memory_read, "memory_core": _memory_core}


async def _scoped(conn: dict[str, Any], eff_caller: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """이 비서가 지금 쓸 수 있는 연결(`pc_home_callers.scoped_pc_connection`). 이 PC 의 에이전트 · 팀 · 프로젝트를 읽으므로 이벤트 루프 밖에서 편다. 잠겨 읽지 못한 에이전트를
    없는 에이전트로 보지 않는다 - 다시 부르면 되는 503 이다."""
    def scope() -> dict[str, Any]:
        with roster.strict_io():
            return pc_home_callers.scoped_pc_connection(conn, eff_caller)

    try:
        return await asyncio.to_thread(scope)
    except OSError as exc:
        raise pc_home.HomeUnavailable("Nabla could not read its agent roster. Try again in a moment") from exc


async def _dispatch(
    data: dict[str, Any],
    grant: dict[str, Any],
    app: Any,
    *,
    recheck: Optional[Callable] = None,
) -> dict[str, Any]:
    computer_name = _COMPUTER_NAME.get()
    op = data["op"]
    args = data["args"]
    caller = data["caller"]
    caller_id = caller["id"]
    if op == "ping":
        local = await asyncio.to_thread(_local_connection, grant)
        ping_out: dict[str, Any] = {"ok": True, "home": data["home"], "device": grant["device"]}
        if caller.get("bot") is not None:                       # 자기소개(D775) - 이 칸을 모르는 옛 앱의 답에는 `name` 이 없다
            await asyncio.to_thread(pc_home_callers.record_seen, caller)
            who = await asyncio.to_thread(_speaker, local["id"], caller)
            ping_out["name"] = who["name"]
            picture = await asyncio.to_thread(bot_pictures.answer, who, args.get("picture"), reachable=bot_pictures.reachable(app))
            if picture is not None:                             # 그림이 아직 없거나 봇이 제 그림을 말했다(D873)
                ping_out["picture"] = picture
        if isinstance(grant.get("accountProof"), str) and grant["accountProof"]:
            ping_out["account_proof"] = grant["accountProof"]
        return ping_out
    conn = await asyncio.to_thread(_local_connection, grant)
    conn_id = conn["id"]
    await asyncio.to_thread(pc_home_callers.record_seen, caller)
    eff_caller = await asyncio.to_thread(pc_home_callers.effective_caller, caller_id, caller)
    if op == "agents_list":
        rows = await asyncio.to_thread(_list_pc_execution_agents, await _scoped(conn, eff_caller))
        return {"ok": True, "agents": rows}
    if op == "agent_create" and not pa_confirmation.assistant_access(eff_caller):
        return await asyncio.to_thread(_create_pc_execution_agent, conn, args)
    if op in ("agent_create", "agent_create_live"):
        return await asyncio.to_thread(
            _create_pc_execution_agent,
            conn,
            args,
            caller=caller,
            eff_caller=eff_caller,
            computer_name=computer_name,
            turn_on_op=True,
        )
    if op == "team_create":
        return await asyncio.to_thread(
            _create_pc_team,
            conn,
            args,
            caller=caller,
            eff_caller=eff_caller,
            computer_name=computer_name,
        )
    if op == "overview":
        async def own_chats() -> dict[str, Any]:
            return (await _dispatch({**data, "op": "chat_list", "args": {"status": None, "limit": chat_operate.LIST_MAX}}, grant, app))["data"]

        with pc_home_self.for_caller(caller_id, f"remote:{caller_id}"):
            return {
                "ok": True,
                "data": await pc_home_self.overview(
                    args,
                    app,
                    threads=lambda name, given: _threads(name, given, grant, caller),
                    chats=own_chats,
                ),
            }
    if op.startswith(("thread_", "project_")):
        return {"ok": True, "data": await _threads(op, args, grant, caller, recheck=recheck)}
    if op == "memory_export":
        return await asyncio.to_thread(_memory_export, conn, grant, args)
    if op == "memory_import":
        return await asyncio.to_thread(_memory_import, conn, grant, args)
    if op in _MEMORY_READS:
        return await asyncio.to_thread(lambda: _MEMORY_READS[op](conn, args, _Reader(conn, caller_id, eff_caller)))

    chat_conn = await _scoped(_checked_chat_connection(conn_id, preloaded=conn), eff_caller)
    eff_base_tier = (
        eff_caller.get("permission_tier")
        if isinstance(eff_caller, dict) and pa_confirmation.valid_permission_tier(eff_caller.get("permission_tier"))
        else pa_confirmation.DEFAULT_PERMISSION_TIER
    )
    caller_policy = {
        "override_tier_set": bool((eff_caller or {}).get("has_local_override")),
        "permission_tier": eff_base_tier,
        "full_access_expires_at": (eff_caller or {}).get("full_access_expires_at"),
    }
    if eff_caller and "assistant_access" in eff_caller:
        caller_policy.update(assistant_access=eff_caller["assistant_access"], full_access_scope=eff_caller.get("full_access_scope"))
    if op == "chat_agents":
        def _do_options() -> dict[str, Any]:
            try:
                with roster.strict_io():
                    opts = chat_operate.options(chat_conn)
                    opts["permission_tier"] = eff_base_tier
                    opts["caller_policy"] = caller_policy
                    opts["approval"] = chat_operate.approval_note(eff_base_tier, asks=True)
                    return opts
            except OSError as exc:
                raise pc_home.HomeUnavailable("Nabla could not read its agent roster. Try again in a moment") from exc

        out = await asyncio.to_thread(_do_options)
        return {"ok": True, "data": out}
    if op == "chat_list":
        status = args.get("status")
        limit = args.get("limit")
        wanted_status: Optional[set[str]] = None
        if status not in (None, ""):
            if not isinstance(status, str) or not set(status.split(",")) <= set(chat_operate.STATUSES):
                raise tasks.Invalid("status is a comma-separated list of " + ", ".join(chat_operate.STATUSES))
            wanted_status = set(status.split(","))
        try:
            count = chat_operate.LIST_DEFAULT if limit in (None, "") else int(limit)
        except (TypeError, ValueError):
            raise tasks.Invalid(f"limit must be a number from 1 to {chat_operate.LIST_MAX}") from None
        if not 1 <= count <= chat_operate.LIST_MAX:
            raise tasks.Invalid(f"limit must be a number from 1 to {chat_operate.LIST_MAX}")
        prefix = _caller_prefix(caller_id)
        caller_docs = await asyncio.to_thread(
            lambda: [
                doc for doc in chat_operate.owned_docs(chat_conn)
                if str(doc.get("start_request") or "").startswith(prefix)
            ]
        )
        rows = [chat_operate._summary(doc) for doc in caller_docs]
        rows = [r for r in rows if wanted_status is None or r["status"] in wanted_status]
        return {"ok": True, "data": {"chats": rows[:count], "total": len(rows), "note": chat_operate.NOTE}}
    operator_extra = {
        "caller_service": (eff_caller or {}).get("service") or caller.get("service") or "other",
        "account_label": (eff_caller or {}).get("account_label") or caller.get("account_label"),
        "remote_caller_id": caller_id,
    }
    if op == "chat_start":
        if not isinstance(args, dict):
            raise tasks.Invalid("Request body must be a JSON object")
        resolved_caller, inferred_svc = await asyncio.to_thread(
            _resolve_pc_caller, conn_id, caller_id, eff_caller, caller, args.get("caller"), args.get("client"),
        )
        start_op_extra = dict(operator_extra)
        if inferred_svc and start_op_extra.get("caller_service") in (None, "", "other"):
            start_op_extra["caller_service"] = inferred_svc
        scoped_req, raw_long_req = _scoped_request_id(caller_id, args.get("request_id"))
        # 묻는 쪽은 게이트웨이다. 흔적이 없으면(옛 게이트웨이) 이 PC 의 승인을 기다린다 - 확인 번호가 여기까지 오지 않아 이 PC 는 물을 수 없다
        pa_conf_in = args.get("pa_confirmation") if isinstance(args.get("pa_confirmation"), dict) else {}
        clean_args = {
            k: v for k, v in args.items()
            if k not in ("caller", "client", "pa_confirmation", "confirmation_id", "human_confirmed", "agent")
        }
        start_body = {
            **clean_args,
            "request_id": scoped_req,
            "caller": resolved_caller,
        }
        eff_tier = pa_confirmation.effective_permission_tier(
            eff_caller,
            agent_id=clean_args.get("agent_id"),
            workspace_ref=clean_args.get("workspace"),
        ) if isinstance(eff_caller, dict) else eff_base_tier

        def _do_chat_start() -> tuple[dict[str, Any], bool, dict[str, Any]]:
            try:
                with roster.strict_io():
                    doc_started, was_created = chat_operate.start(
                        chat_conn,
                        start_body,
                        effective_tier=eff_tier,
                        pre_confirmed=pa_conf_in,
                        operator_extra=start_op_extra,
                    )
            except OSError as exc:
                raise pc_home.HomeUnavailable("Nabla could not read its agent roster. Try again in a moment") from exc
            doc_sid = str(doc_started.get("id") or "")
            if raw_long_req is not None and doc_sid:
                _save_session_long_request_id(
                    doc_sid,
                    scoped_req,
                    raw_long_req,
                    preserve_key=str(doc_started.get("start_request") or scoped_req),
                )
            view = chat_operate.bot_view(doc_started, conn_id, effective_tier=eff_tier)
            if isinstance(doc_started.get("pa_confirmation"), dict):
                view["pa_confirmation"] = doc_started["pa_confirmation"]
            return doc_started, was_created, _clean_bot_view(view, caller_id, sid=doc_sid)

        doc_started, created, cleaned_view = await asyncio.to_thread(_do_chat_start)
        if app is not None and chat_operate.status_of(doc_started) == "queued":
            chat_operate.wake(app, doc_started["id"])
        return {"ok": True, "created": created, "data": {**cleaned_view, "created": created}}
    if op == "chat_get":
        sid = args.get("sid")
        after = args.get("after")
        wait = float(args.get("wait") or 0.0)
        doc = await asyncio.to_thread(_require_caller_session, sid, caller_id, chat_conn)
        if app is not None:
            chat_operate.wake_if_waiting(app, doc)
        if wait > 0:
            clamped = min(wait, MAX_WAIT_SECS)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + clamped
            baseline = after if isinstance(after, int) else len(doc.get("messages") or [])
            while (chat_operate.status_of(doc) in ("pending_approval", "queued", "running")
                   and len(doc.get("messages") or []) <= baseline
                   and loop.time() < deadline):
                await asyncio.sleep(0.25)
                still = await asyncio.to_thread(_checked_chat_connection, conn_id)          # 연결이 아직 있고 켜져 있는가만 다시 잰다
                doc = await asyncio.to_thread(_require_caller_session, sid, caller_id, still)
                if app is not None:
                    chat_operate.wake_if_waiting(app, doc)
        eff_tier = pa_confirmation.effective_permission_tier(
            eff_caller,
            agent_id=doc.get("agent"),
            workspace_ref=doc.get("workspace_ref"),
        ) if isinstance(eff_caller, dict) else eff_base_tier

        def _build_get() -> dict[str, Any]:
            view = chat_operate.bot_view(doc, conn_id, after=after, effective_tier=eff_tier)
            if isinstance(doc.get("pa_confirmation"), dict):
                view["pa_confirmation"] = doc["pa_confirmation"]
            cleaned = _clean_bot_view(view, caller_id, sid=str(doc.get("id") or sid or ""))
            cleaned["caller_policy"] = caller_policy
            return cleaned

        cleaned_get = await asyncio.to_thread(_build_get)
        return {"ok": True, "data": cleaned_get}
    if op == "chat_send":
        sid = args.get("sid")
        body = args.get("body")
        if not isinstance(body, dict):
            raise tasks.Invalid("Request body must be a JSON object")
        resolved_caller, _inferred_svc = await asyncio.to_thread(
            _resolve_pc_caller, conn_id, caller_id, eff_caller, caller, body.get("caller"), body.get("client"),
        )
        scoped_send_req, raw_long_send = _scoped_request_id(caller_id, body.get("request_id"))
        pa_conf_in = body.get("pa_confirmation") if isinstance(body.get("pa_confirmation"), dict) else {}
        clean_body = {
            k: v for k, v in body.items()
            if k not in ("caller", "client", "request_id", "pa_confirmation", "confirmation_id", "human_confirmed", "agent", "model", "effort")
        }
        send_body = {**clean_body, "request_id": scoped_send_req, "caller": resolved_caller}

        def _do_chat_send() -> tuple[dict[str, Any], bool, dict[str, Any]]:
            session_doc = _require_caller_session(sid, caller_id, chat_conn)
            eff_tier = pa_confirmation.effective_permission_tier(
                eff_caller,
                agent_id=session_doc.get("agent"),
                workspace_ref=session_doc.get("workspace_ref"),
            ) if isinstance(eff_caller, dict) else eff_base_tier
            doc_sent, was_created = chat_operate.send(
                chat_conn,
                sid,
                send_body,
                effective_tier=eff_tier,
                pre_confirmed=pa_conf_in,
            )
            doc_sid = str(doc_sent.get("id") or sid or "")
            if raw_long_send is not None and doc_sid:
                _save_session_long_request_id(
                    doc_sid,
                    scoped_send_req,
                    raw_long_send,
                    preserve_key=str(doc_sent.get("start_request") or session_doc.get("start_request") or ""),
                )
            view = chat_operate.bot_view(doc_sent, conn_id, effective_tier=eff_tier)
            if isinstance(doc_sent.get("pa_confirmation"), dict):
                view["pa_confirmation"] = doc_sent["pa_confirmation"]
            return doc_sent, was_created, _clean_bot_view(view, caller_id, sid=doc_sid)

        doc, created, cleaned_send = await asyncio.to_thread(_do_chat_send)
        if app is not None:
            chat_operate.wake(app, doc["id"])
        return {"ok": True, "created": created, "data": {**cleaned_send, "created": created}}
    if op == "chat_stop":
        sid = args.get("sid")
        close = bool(args.get("close"))

        def _do_chat_stop() -> tuple[Optional[str], dict[str, Any]]:
            _require_caller_session(sid, caller_id, chat_conn)
            doc_stopped, stopped_rid = chat_operate.bot_stop(chat_conn, sid, close=close)
            doc_sid = str(doc_stopped.get("id") or sid or "")
            return stopped_rid, _clean_bot_view(chat_operate.bot_view(doc_stopped, conn_id), caller_id, sid=doc_sid)

        run_id, cleaned_stop = await asyncio.to_thread(_do_chat_stop)
        stopped = chat_operate.stop_run(app, run_id) if app is not None else False
        return {"ok": True, "created": False, "data": {**cleaned_stop, "stopped_run": stopped}}
    if op == "chat_settle":
        sid = args.get("sid")
        settled = args.get("settled", True)
        if not isinstance(settled, bool):
            raise tasks.Invalid("settled must be true or false")
        summary = args.get("summary") or ""
        if not isinstance(summary, str):
            raise tasks.Invalid("summary must be a string")

        def _do_chat_settle() -> dict[str, Any]:
            session_doc = _require_caller_session(sid, caller_id, chat_conn)
            doc_settled = chat_operate.bot_settle(chat_conn, session_doc["id"], settled=settled, summary=summary)
            eff_tier = pa_confirmation.effective_permission_tier(
                eff_caller,
                agent_id=doc_settled.get("agent"),
                workspace_ref=doc_settled.get("workspace_ref"),
            ) if isinstance(eff_caller, dict) else eff_base_tier
            view = chat_operate.bot_view(doc_settled, conn_id, effective_tier=eff_tier)
            doc_sid = str(doc_settled.get("id") or sid or "")
            return _clean_bot_view(view, caller_id, sid=doc_sid)

        cleaned_settle = await asyncio.to_thread(_do_chat_settle)
        return {"ok": True, "created": False, "data": cleaned_settle}
    raise tasks.Invalid("Unsupported PC Home operation")


def _remote_settings(store: Any) -> Mapping[str, Any]:
    try:
        settings = store.get_settings()
    except Exception:
        raise pc_home.HomeUnavailable("The computer could not read its remote app setting") from None
    if not isinstance(settings, Mapping) or not isinstance(settings.get("allow_remote_mcp"), bool):
        raise pc_home.HomeUnavailable("Invalid remote app setting")
    return settings


def _reply_access(root: Path, pair: Mapping[str, Any], owner: str, store: Any) -> str:
    """요청을 받아들인 그 짝(`pair`)이 답을 보내는 지금도 살아 있는가."""
    try:
        if store is not None and not _remote_settings(store)["allow_remote_mcp"]:
            return "disabled"
        now = _active_home(root, pair["home"], owner)
        if any(now[key] != pair[key] for key in engine_grants.HOME_PAIR):
            return "revoked"
    except (FileNotFoundError, ValueError):
        return "revoked"
    except Exception:
        return "unavailable"
    return "allowed"


async def forward(
    root: Path,
    issuer: str,
    owner: str,
    headers: dict[str, str],
    body: bytes,
    app: Any,
    reply: Any,
    *,
    store: Any = None,
) -> None:
    settings: Any = None
    caller_id: Optional[str] = None                             # 서명이 맞은 요청의 앱 - 그 앱이 채널에서 불렸으면 답에 함께 싣는다(D911)
    if store is not None:
        try:
            settings = await asyncio.to_thread(_remote_settings, store)
        except pc_home.HomeUnavailable:
            await reply(status=503)
            return
        if not settings["allow_remote_mcp"]:
            await _send_json_reply(reply, 403, {"ok": False, "error": "remote_mcp_disabled"})
            return

    async def send_answer(pair: Mapping[str, Any], result: dict[str, Any], *, write: bool) -> None:
        # 빈 403 을 받은 게이트웨이는 기다리던 다른 PC 에 같은 요청을 보낼 수 있다.
        # 쓰기가 이미 돌았을 수 있으면 504 로 끝낸다. 짝마다 요청 번호의 기록이 다르다.
        state = await asyncio.to_thread(_reply_access, root, pair, owner, store)
        if state != "allowed":
            if state == "unavailable":
                await reply(status=503)
            elif write:
                await reply(status=504)
            elif state == "disabled":
                await _send_json_reply(reply, 403, {"ok": False, "error": "remote_mcp_disabled"})
            else:
                await reply(status=403)
            return

        if caller_id is not None:
            result = await asyncio.to_thread(channel_calls.told, result, caller_id)
            result = await asyncio.to_thread(assistant_work.told, result, data["caller"], data["args"].get("work_bot"))
        payload = pc_home.encode_json({"jsonrpc": "2.0", "id": 1, "result": {**result, "computer": pc_home_self.card(settings)}})
        for start in range(0, len(payload), cp.ENGINE_MCP_CHUNK):
            await reply(chunk=cp.b64url_encode(payload[start : start + cp.ENGINE_MCP_CHUNK]))
        # 릴레이는 403 에도 모은 조각을 싣는다. 503 과 504 는 본문을 버린다.
        state = await asyncio.to_thread(_reply_access, root, pair, owner, store)
        if state != "allowed":
            await reply(status=504 if write and state != "unavailable" else 503)
            return
        await reply(status=200)

    try:
        if "mcp-session-id" in headers or "mcp-protocol-version" in headers:
            raise ValueError("Stateless RPC only")
        data, grant, cached = await asyncio.to_thread(verify, root, issuer, owner, headers["authorization"], body)
    except FileNotFoundError:
        await reply(status=403)
        return
    except (pc_home.HomeUnavailable, TimeoutError, OSError):
        await reply(status=503)
        return
    except OutOfTime as exc:
        await send_answer(exc.pair, {"ok": False, "status": 502, "error": str(exc)}, write=False)
        return
    except (InvalidSignature, ValueError, TypeError, KeyError, RecursionError):
        await reply(status=403)
        return

    from backend import assistant_work

    caller_id = data["caller"]["id"]
    data["caller"]["_work_scope"] = assistant_work.scope(grant)
    if grant.get("connection", DEFAULT_LOCAL_CONNECTION) != connection_reach.HOME:
        # 다른 연결에 매인 옛 짝에는 pc-home 에 대한 새 허락을 적용하지 않는다.
        data["caller"].pop("assistant_access", None)
        data["caller"].pop("assistant_access_revision", None)
    if cached is not None:
        result = cached
    else:
        comp_name = settings.get("device_name") if isinstance(settings, Mapping) and isinstance(settings.get("device_name"), str) else None
        comp_tok = _COMPUTER_NAME.set(comp_name)
        try:
            if data["op"] in pc_home.OPS_PROJECT_TODOS:
                pair = {**grant, "home": data["home"]}
                result = await _dispatch(data, grant, app, recheck=lambda: _reply_access(root, pair, owner, store) != "allowed")
            else:
                result = await _dispatch(data, grant, app)
        except tasks.TaskError as exc:
            result = {"ok": False, "status": exc.status, "error": str(exc)}
        except Exception:
            logging.getLogger("nabla.pc_home").warning("pc_home_forward dispatch failed", exc_info=True)
            result = {"ok": False, "status": 502, "error": "The paired computer could not complete this request"}
        finally:
            _COMPUTER_NAME.reset(comp_tok)
        write_key = data.get("_write_key")
        args_digest = data.get("_args_digest")
        is_confirmation = result.get("confirmation_required") is True or (
            isinstance(result.get("data"), dict) and result["data"].get("confirmation_required") is True
        )
        if isinstance(write_key, str) and isinstance(args_digest, str) and result.get("ok") is True and not is_confirmation:
            try:
                await asyncio.to_thread(_store_write_result, root, data["home"], write_key, args_digest, result)
            except (pc_home.HomeUnavailable, OSError, TimeoutError) as exc:
                result = {"ok": False, "status": 503, "error": str(exc)}
        elif isinstance(write_key, str) and data.get("_reserved_write") is True:
            await asyncio.to_thread(_release_pending_write, root, data["home"], write_key)

    # 스레드와 프로젝트는 _write_key 없이 각자의 저장소에서 되풀이를 가린다.
    await send_answer({**grant, "home": data["home"]}, result, write=data["op"] not in pc_home.OPS_READ)


async def _send_json_reply(reply: Any, status: int, data: dict[str, Any]) -> None:
    payload = pc_home.encode_json(data)
    for start in range(0, len(payload), cp.ENGINE_MCP_CHUNK):
        await reply(chunk=cp.b64url_encode(payload[start : start + cp.ENGINE_MCP_CHUNK]))
    await reply(status=status)


async def forward_bind(
    store: Any,
    issuer: str,
    owner: str,
    headers: dict[str, str],
    body: bytes,
    reply: Any,
    *,
    get_relay_jwks: Callable[..., Awaitable[dict[str, Any]]],
    fetch_me: Callable[[str, str], Awaitable[dict[str, Any]]],
    allowed_mcp_issuers: tuple[str, ...] = cp.DEFAULT_TRUSTED_MCP_ISSUERS,
    allowed_mcp_keys: Mapping[str, str | Sequence[str]] | None = cp.DEFAULT_TRUSTED_MCP_KEYS,
    relay_origin: Optional[str] = None,
) -> None:
    """Verify and accept a Relay-signed browser-consented PC Home bind request on this PC (D756).

    Security invariants:
    - Host mode and `allow_remote_mcp` must both be enabled locally on this PC.
    - Relay EdDSA bind proof (`typ` is `PC_HOME_BIND_PROOF_TYP`) is strictly verified against Relay JWKS,
      pinned `mcp_issuer` allowlist, pinned gateway Ed25519 public key (`allowed_mcp_keys`), this PC's
      `device_id`, and single-use `jti` anti-replay.
    - Remote MCP gateway Ed25519 proof-of-possession signature over the canonical bind payload is verified.
    - This PC independently verifies its own logged-in Connect Google account via `GET /v1/auth/me`
      and enforces exact `user_id` + `engine_account` claim match before saving `home-<offer_id>.json`.
    """
    log = logging.getLogger("nabla.pc_home")
    try:
        if "mcp-session-id" in headers or "mcp-protocol-version" in headers:
            await _send_json_reply(reply, 400, {"ok": False, "error": "invalid_headers"})
            return
        auth_hdr = headers.get("authorization") or ""
        if not auth_hdr.startswith(cp.PC_HOME_BIND_PREFIX):
            await _send_json_reply(reply, 401, {"ok": False, "error": "invalid_authorization"})
            return
        bind_jwt = auth_hdr[len(cp.PC_HOME_BIND_PREFIX):]

        settings = await asyncio.to_thread(store.get_settings)
        expected_relay = (relay_origin or ed.RELAY).rstrip("/")
        configured_relay = str(settings.get("relay_url") or "").rstrip("/")
        if (
            not settings.get("host_enabled")
            or not settings.get("allow_remote_mcp", True)
            or configured_relay != expected_relay
        ):
            await _send_json_reply(reply, 403, {"ok": False, "error": "remote_mcp_disabled"})
            return

        _, _, device_id = await asyncio.to_thread(store.get_or_create_device_key)
        expected_issuer = cp.engine_mcp_issuer(expected_relay, device_id)
        if issuer != expected_issuer:
            await _send_json_reply(reply, 403, {"ok": False, "error": "issuer_mismatch"})
            return

        jwks = await get_relay_jwks(expected_relay, force_refresh=False)
        try:
            claims = cp.verify_pc_home_bind_proof(
                bind_jwt,
                jwks,
                expected_relay,
                device_id,
                allowed_mcp_issuers=allowed_mcp_issuers,
                allowed_mcp_keys=allowed_mcp_keys,
            )
        except cp.ProtocolError as exc:
            if exc.code != "unknown_kid":
                await _send_json_reply(reply, 403, {"ok": False, "error": exc.code})
                return
            jwks = await get_relay_jwks(expected_relay, force_refresh=True)
            try:
                claims = cp.verify_pc_home_bind_proof(
                    bind_jwt,
                    jwks,
                    expected_relay,
                    device_id,
                    allowed_mcp_issuers=allowed_mcp_issuers,
                    allowed_mcp_keys=allowed_mcp_keys,
                )
            except cp.ProtocolError as exc2:
                await _send_json_reply(reply, 403, {"ok": False, "error": exc2.code})
                return

        try:
            data = json.loads(body)
        except ValueError:
            await _send_json_reply(reply, 400, {"ok": False, "error": "invalid_body"})
            return
        if not isinstance(data, dict):
            await _send_json_reply(reply, 400, {"ok": False, "error": "invalid_body"})
            return

        if (
            data.get("device_id") != device_id
            or str(data.get("mcp_issuer") or "").rstrip("/") != claims["mcp_issuer"]
            or data.get("person") != claims["person"]
            or data.get("tenant") != claims["tenant"]
            or data.get("offer_id") != claims["offer_id"]
            or not isinstance(data.get("signature"), str)
            or not isinstance(data.get("nonce"), str)
            or isinstance(data.get("issued"), bool)
            or not isinstance(data.get("issued"), int)
        ):
            await _send_json_reply(reply, 400, {"ok": False, "error": "claim_mismatch"})
            return

        if not cp.verify_pc_home_bind_request(
            claims["mcp_public"],
            data["signature"],
            mcp_issuer=claims["mcp_issuer"],
            device_id=device_id,
            person=claims["person"],
            tenant=claims["tenant"],
            offer_id=claims["offer_id"],
            issued=data["issued"],
            nonce=data["nonce"],
        ):
            await _send_json_reply(reply, 403, {"ok": False, "error": "invalid_mcp_signature"})
            return

        bind_jti = f"pc-home-bind:{claims['jti']}"
        jti_ok = await asyncio.to_thread(store.check_and_record_jti, bind_jti, int(claims["exp"]))
        if not jti_ok:
            await _send_json_reply(reply, 403, {"ok": False, "error": "bind_replay"})
            return

        try:
            me = await fetch_me(expected_relay, device_id)
        except Exception:
            await _send_json_reply(reply, 503, {"ok": False, "error": "account_verification_unavailable"})
            return

        account_claim = me.get("engine_account")
        account_proof = me.get("engine_account_proof")
        if (
            me.get("user_id") != owner
            or not isinstance(account_claim, str)
            or not hmac.compare_digest(account_claim, str(claims["engine_account"]))
            or not isinstance(account_proof, str)
            or not account_proof.strip()
            or len(account_proof) > 8192
        ):
            await _send_json_reply(reply, 403, {"ok": False, "error": "account_mismatch"})
            return

        grants_root = store.connect_dir / "engine-grants"

        def _persist() -> tuple[str, dict[str, Any]]:
            from backend import audit

            grants_root.mkdir(mode=0o700, exist_ok=True)
            with filelock.exclusive(grants_root / "lock", timeout=5):
                conn_id = engine_grants.save_home(
                    grants_root, claims["offer_id"], owner=owner, device=device_id, person=claims["person"], tenant=claims["tenant"], public=claims["mcp_public"],
                    issuer=claims["mcp_issuer"], claim=account_claim, proof=account_proof, via="oauth_consent")
                engine_grants.revoke_replaced(grants_root, owner=owner, person=claims["person"], issuer=claims["mcp_issuer"], keep=claims["offer_id"])
            audit.record(
                "pc_home.auto_bound",
                "PC Home bound from Remote MCP OAuth consent",
                detail={"person": claims["person"], "tenant": claims["tenant"], "connection": conn_id, "issuer": claims["mcp_issuer"]},
            )
            summary = engine_grants.active_home_summary(grants_root, owner)
            return conn_id, summary

        conn_id, summary = await asyncio.to_thread(_persist)
        await _send_json_reply(
            reply,
            200,
            {
                "ok": True,
                "computer": pc_home_self.card(settings),
                "device": device_id,
                "connection": conn_id,
                "account_proof": account_proof.strip(),
                "agents_count": summary.get("agents_count", 0),
                "workspaces_count": summary.get("workspaces_count", 0),
            },
        )
    except (OSError, TimeoutError, tasks.TaskError) as exc:
        log.warning("pc_home_forward bind failed (%s)", type(exc).__name__)
        await _send_json_reply(reply, 503, {"ok": False, "error": "bind_unavailable"})
    except Exception:
        log.warning("pc_home_forward bind error", exc_info=True)
        await _send_json_reply(reply, 502, {"ok": False, "error": "bind_failed"})

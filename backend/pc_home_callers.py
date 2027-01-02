"""PC 쪽 PC Home 원격 봇 호출자 등록부 · 로컬 권한/신원/워크스페이스 덮어쓰기.

게이트웨이(`mcp.nablanous.com`)가 Ed25519 서명된 PC Home 요청의 `caller` 칸에 실어 보낸
원격 봇 신원(`id`, `name`, `service`, `account_email`, `account_label`, `permission_tier`)을
`<NABLA_ROOT>/config/pc-home/callers.json` 에 기록하고, 이 PC 의 주인이 앱에서 직접 고친
이름 · 아이콘 · 계정 라벨 · 권한 단계(즉시 Supervised 로 내리기 포함) · 권한 상한 ·
허용 워크스페이스 · 허용 에이전트 덮어쓰기를 보관한다.

로컬 덮어쓰기는 브라우저 세션에서만 저장하며, 게이트웨이에서 오는 후속 호출이 절대 덮어쓰지
못한다. 읽지 못한 등록부는 빈 것으로 보지 않는다 — 그 비서의 요청을 503 으로 돌려보낸다(`_read_store`).

**이름(D775).** 주인이 고친 이름 > 비서가 댄 제 이름 > 앱의 이름이다. 앱의 이름뿐인 비서(`Claude`)는 어디의 비서인지와 번호로 선다(`Claude Duet 1`, `assistants.shown_name`).
번호는 처음 본 차례로 한 번 받고 바뀌지 않는다(`number`). 한 앱에서 봇을 여럿 만드는 비서(Grok Bot)는 연결 하나에 봇마다의 이름을 `bots` 에 모은다.

**그림(D873).** 봇의 줄과 연결의 줄은 그림을 두 칸에 적는다 - 비서가 보내거나 말한 제 그림(`own_picture`)과 주인이 고른 것(`override_picture`, `none` 은 그림을 뺐다는 뜻). 주인의 것이 늘 이긴다.
값은 사진의 내용 주소(`sha256:…`, `bot_callers`)나 앱의 캐릭터(`mark:…`, `bot_marks`)다.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from backend import assistants, atomic_io, bot_identity, bot_marks, connection_contact, connection_reach, filelock, pa_confirmation, pc_home, tasks

_UNSET = object()
_CALLER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}\Z")
_SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}\Z")
MAX_CALLERS = 64
MAX_BOTS = 16
NAME_MAX = 80
LABEL_MAX = 60
EMAIL_MAX = 254
NO_PICTURE = "none"                  # 주인이 그림을 뺐다 - 그 앱의 얼굴로 선다
_BROKEN = "The assistant settings cannot be read - fix or remove config/pc-home/callers.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _clean_line(value: Any, *, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    cleaned = "".join(ch for ch in value if ch.isprintable()).strip()
    if not cleaned:
        return None
    return cleaned[:limit]


def _clean_service(value: Any) -> Optional[str]:
    if isinstance(value, str) and _SERVICE_RE.fullmatch(value.strip()):
        return value.strip()
    return None


def _path() -> Path:
    return pc_home._path_only() / "callers.json"


def _lock_path() -> Path:
    base = pc_home._dir()
    return base / "lock"


def _read_store() -> dict[str, dict[str, Any]]:
    """등록부 전부. 비어 있는 것은 파일이 없을 때뿐이다 — 읽지 못한 파일을 빈 것으로 보면 주인이 건 제한(권한 단계 · 폴더)이 풀리고,
    뒤따르는 기록(`record_seen`)이 그 제한을 지운다. 그래서 `HomeUnavailable`(503)로 올린다."""
    try:
        loaded = json.loads(atomic_io.read_text(_path()))
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise pc_home.HomeUnavailable("Nabla could not read its assistant settings. Try again in a moment") from exc
    except ValueError as exc:
        raise pc_home.HomeUnavailable(_BROKEN) from exc
    if not isinstance(loaded, dict):
        raise pc_home.HomeUnavailable(_BROKEN)
    out: dict[str, dict[str, Any]] = {}
    for cid, entry in loaded.items():
        if isinstance(cid, str) and _CALLER_ID_RE.fullmatch(cid) and isinstance(entry, dict):
            out[cid] = dict(entry)
    return out


def _write_store(data: dict[str, dict[str, Any]]) -> None:
    base = pc_home._dir()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_io.write_json(base / "callers.json", data, mode=0o600)


def _service_of(entry: Mapping[str, Any]) -> str:
    return _clean_service(entry.get("override_service")) or _clean_service(entry.get("gateway_service")) or "other"


def _numbered(store: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """비서마다 같은 서비스 안에서 겹치지 않는 번호를 채운다. 받은 번호는 그대로이고, 없는 비서는 본 지 오래된 것부터 비어 있는 가장 작은 번호를 받는다."""
    used: set[tuple[str, int]] = set()
    fresh = []
    for cid in sorted(store, key=lambda c: (str(store[c].get("last_seen_at") or ""), c)):
        entry = store[cid]
        kept = entry.get("number")
        seat = tuple(kept) if isinstance(kept, list) and len(kept) == 2 and type(kept[1]) is int and kept[1] > 0 else None
        if seat is not None and seat[0] == _service_of(entry) and seat not in used:
            used.add(seat)
        else:
            fresh.append(entry)
    for entry in fresh:
        service, number = _service_of(entry), 1
        while (service, number) in used:
            number += 1
        used.add((service, number))
        entry["number"] = [service, number]
    return store


def _bots(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """이 연결을 나눠 쓰는 봇들 - 처음 이름을 댄 차례다. 비서가 하나뿐인 앱에는 없다."""
    rows = entry.get("bots")
    if _service_of(entry) in assistants.SINGLE or not isinstance(rows, list):
        return []
    return [dict(row) for row in rows if isinstance(row, dict) and bot_identity.valid_id(row.get("id")) and isinstance(row.get("name"), str) and row["name"]]


def _meet_bot(entry: dict[str, Any], bot_id: str, name: Optional[str], now: str) -> None:
    """봇 하나가 왔다. 같은 id 는 새 이름으로 바뀌고, 같은 이름은 같은 봇이다. 자리가 차면 가장 오래 오지 않은 봇이 빠진다."""
    rows = _bots(entry)
    key = bot_identity.name_key(name) if name else None
    row = next((r for r in rows if r["id"] == bot_id), None) or next((r for r in rows if bot_identity.name_key(r["name"]) == key), None)
    if row is not None:
        row.update({"name": name or row["name"], "last_seen_at": now})
    elif name:
        rows.append({"id": bot_id, "name": name, "last_seen_at": now})
        if len(rows) > MAX_BOTS:
            rows.remove(min(rows[:-1], key=lambda r: str(r.get("last_seen_at") or "")))
    entry["bots"] = rows


def _picture_ref(value: Any) -> Optional[str]:
    return value if bot_identity.ref_digest(value) or bot_marks.valid(value) else None


def _face(row: Mapping[str, Any]) -> dict[str, Any]:
    """봇이나 연결의 줄 → 화면에 설 그림의 주소, 그것을 주인이 골랐는가, 비서의 제 그림이 따로 있는가."""
    own, chosen = _picture_ref(row.get("own_picture")), row.get("override_picture")
    override = chosen == NO_PICTURE or _picture_ref(chosen) is not None
    return {"picture": _picture_ref(chosen) if override else own, "has_picture_override": override, "has_own_picture": own is not None}


def _row(entry: dict[str, Any], bot_id: Optional[str]) -> Optional[dict[str, Any]]:
    """그림을 적을 줄 - 봇이면 그 봇의 줄, 아니면 연결의 줄이다. 돌려준 것을 고치면 `entry` 가 고쳐진다."""
    if bot_id is None:
        return entry
    entry["bots"] = _bots(entry)
    return next((row for row in entry["bots"] if row["id"] == bot_id), None)


def wants_picture(caller_id: str, bot_id: Optional[str]) -> bool:
    """이 봇의 그림이 아직 없어 달라고 할 때인가. 봇마다 제 사진을 두는 앱에만 묻고, 주인이 그림을 골랐거나 뺀 봇에는 묻지 않는다."""
    from backend import bot_callers

    entry = _read_store().get(caller_id)
    if entry is None or _service_of(entry) not in assistants.WITH_PICTURES:
        return False
    row = _row(entry, bot_id)
    return row is not None and row.get("override_picture") is None and bot_callers.avatar_url(row.get("own_picture")) is None


def set_own_picture(caller_id: str, bot_id: Optional[str], ref: str, *, over_photo: bool = True) -> bool:
    """비서가 보낸 제 그림을 적는다 → 적을 줄이 있었는가. 주인이 고른 그림은 그대로 서 있다. `over_photo=False` 면 이미 받은 사진을 앱의 캐릭터로 바꾸지 않는다."""
    if not _CALLER_ID_RE.fullmatch(caller_id) or _picture_ref(ref) is None:
        return False
    with filelock.exclusive(_lock_path(), timeout=5):
        store = _read_store()
        row = _row(store[caller_id], bot_id) if caller_id in store else None
        if row is None:
            return False
        if row.get("own_picture") != ref and (over_photo or not bot_identity.ref_digest(row.get("own_picture"))):
            row["own_picture"] = ref
            _write_store(store)
        return True


def picture_digests() -> set[str]:
    """이 등록부가 가리키는 사진 파일의 해시 - 그림 폴더를 정리할 때(`bot_callers._prune`) 남길 것이다."""
    rows = [row for entry in _read_store().values() for row in (entry, *_bots(entry))]
    found = (bot_identity.ref_digest(row.get(key)) for row in rows for key in ("own_picture", "override_picture"))
    return {digest for digest in found if digest}


def face_of(caller: Mapping[str, Any], said: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """대화에 적힌 화자(`{id, name}`) → 그 얼굴이 적힌 줄(`effective_caller` 의 봇이나 연결). 목록에서 지운 봇이면 None 이다 - 다른 봇의 얼굴을 빌리지 않는다."""
    bot = next((row for row in caller["bots"] if row["id"] == said.get("id") or row["name"] == said.get("name")), None)
    if bot is not None or (caller["service"] not in assistants.SINGLE and said.get("name") not in (caller["name"], caller["gateway_name"])):
        return bot
    return caller


def seen_by_scope() -> dict[str, set[str]]:
    """목록을 묻기 전에 이미 있던 자리만 모은다. 답을 기다리는 사이에 온 새 앱은 그 답에 없을 수 있다."""
    seen: dict[str, set[str]] = {}
    try:
        for cid, entry in _read_store().items():
            scope = entry.get("work_scope")
            if isinstance(scope, str) and scope and not entry.get("removed_at"):
                seen.setdefault(scope, set()).add(cid)
    except pc_home.HomeUnavailable:
        return {}
    return seen


def mark_removed(grant: Mapping[str, Any], ids: set[str]) -> None:
    """D928. 지금 짝의 앱만 숨긴다. 본 연결은 앱 목록에 처음부터 없고, 구역 없는 옛 줄은 어느 짝의 것인지 모른다."""
    from backend import assistant_work

    scope = assistant_work.scope(grant)
    ids = ids - {grant["person"]}
    if not ids:
        return
    try:
        with filelock.exclusive(_lock_path(), timeout=2):
            store = _read_store()
            changed = False
            for cid in ids:
                entry = store.get(cid)
                if entry and entry.get("work_scope") == scope and not entry.get("removed_at"):
                    entry["removed_at"] = _now_iso()
                    changed = True
            if changed:
                _write_store(store)
    except (pc_home.HomeUnavailable, OSError, TimeoutError):
        # 게이트웨이의 철회는 끝났다. 다음에 목록을 받으면 다시 맞춘다.
        return


def record_seen(caller: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """게이트웨이의 서명된 `caller` 메타데이터를 기록한다(로컬 덮어쓰기는 보존)."""
    cid = caller.get("id")
    if not isinstance(cid, str) or not _CALLER_ID_RE.fullmatch(cid):
        return None
    name = _clean_line(caller.get("name"), limit=NAME_MAX) or cid
    service = _clean_service(caller.get("service")) or "other"
    email = _clean_line(caller.get("account_email"), limit=EMAIL_MAX)
    if email:
        email = email.lower()
    acct_label = _clean_line(caller.get("account_label"), limit=LABEL_MAX)
    tier = caller.get("permission_tier")
    tier_val = tier if pa_confirmation.valid_permission_tier(tier) else None
    exp_val = caller.get("full_access_expires_at")
    exp_str = exp_val if isinstance(exp_val, str) and pa_confirmation._parse_iso(exp_val) else None
    scope_val = caller.get("full_access_scope") if isinstance(caller.get("full_access_scope"), dict) else None
    now = _now_iso()
    try:
        with filelock.exclusive(_lock_path(), timeout=2):
            store = _numbered(_read_store())        # 이 호출이 본 때를 바꾸기 전에 - 화면에 이미 선 번호가 굳는다
            entry = dict(store.get(cid) or {"id": cid})
            entry["id"] = cid
            entry.pop("removed_at", None)
            if caller.get("_work_scope"):
                if entry.get("work_scope") not in (None, caller["_work_scope"]):
                    entry = {"id": cid}                # 같은 id 로 다시 짝지은 다른 구역에 앞선 허락을 넘기지 않는다
                entry["work_scope"] = caller["_work_scope"]
            entry["gateway_name"] = name
            entry["gateway_service"] = service
            if email:
                entry["account_email"] = email
            if acct_label:
                entry["gateway_account_label"] = acct_label
            elif "account_label" in caller and caller.get("account_label") in (None, ""):
                entry.pop("gateway_account_label", None)
            access = pa_confirmation.assistant_access(caller)
            if access is not None:
                revision = caller.get("assistant_access_revision")
                # 옛 서버를 거쳐도 같은 로그인이라면 이 PC 에서 나중에 고른 값을 지킨다.
                if isinstance(revision, str) and revision:
                    changed = entry.get("gateway_access_revision") != revision
                    entry["gateway_access_revision"] = revision
                else:
                    changed = entry.get("gateway_access") != access
                if changed:
                    # 로그인에서 다시 고른 값은 이 컴퓨터에서 그 전에 한 선택을 대신한다.
                    for key in ("override_access", "override_tier", "override_full_access_scope", "override_full_access_expires_at"):
                        entry.pop(key, None)
                entry["gateway_access"] = access
            else:
                entry.pop("gateway_access", None)
            if tier_val is not None:
                entry["gateway_tier"] = tier_val
            if exp_str is not None:
                entry["gateway_full_access_expires_at"] = exp_str
            elif access or ("full_access_expires_at" in caller and caller.get("full_access_expires_at") in (None, "")):
                entry.pop("gateway_full_access_expires_at", None)
            if scope_val is not None:
                entry["gateway_full_access_scope"] = scope_val
            elif access or ("full_access_scope" in caller and caller.get("full_access_scope") is None):
                entry.pop("gateway_full_access_scope", None)
            entry["last_seen_at"] = now
            store[cid] = entry
            if len(store) > MAX_CALLERS:
                oldest = sorted(store, key=lambda k: str(store[k].get("last_seen_at") or ""))[0]
                if oldest != cid:
                    del store[oldest]
            _write_store(_numbered(store))
            return entry
    except (OSError, TimeoutError):
        return None


def _resolve_entry(
    entry: Mapping[str, Any],
    gateway_caller: Optional[Mapping[str, Any]] = None,
    *,
    checks_map: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> dict[str, Any]:
    cid = str(entry.get("id") or (gateway_caller or {}).get("id") or "")
    gw = gateway_caller if isinstance(gateway_caller, Mapping) else {}

    gw_name = _clean_line(gw.get("name"), limit=NAME_MAX) or _clean_line(entry.get("gateway_name"), limit=NAME_MAX) or cid
    override_name = _clean_line(entry.get("override_name"), limit=NAME_MAX)
    claimed_name = _clean_line(entry.get("claimed_name"), limit=NAME_MAX)
    gw_service = _clean_service(gw.get("service")) or _clean_service(entry.get("gateway_service")) or "other"
    service = _clean_service(entry.get("override_service")) or gw_service
    said = service if gw_name == cid and service in assistants.TITLES else gw_name          # 이름 없이 연결 id 로 온 비서도 앱의 이름뿐인 것이다
    if service in assistants.SINGLE and claimed_name and assistants.own_name(service, claimed_name) and not assistants.own_name(service, said):
        said = claimed_name
    number = entry.get("number")
    name = override_name or assistants.shown_name(service, said, number[1] if isinstance(number, list) else 1)

    gw_label = _clean_line(gw.get("account_label"), limit=LABEL_MAX) or _clean_line(entry.get("gateway_account_label"), limit=LABEL_MAX)
    if "override_account_label" in entry:
        account_label = _clean_line(entry.get("override_account_label"), limit=LABEL_MAX)
    else:
        account_label = gw_label

    account_email = _clean_line(gw.get("account_email"), limit=EMAIL_MAX) or _clean_line(entry.get("account_email"), limit=EMAIL_MAX)
    if account_email:
        account_email = account_email.lower()

    has_tier_override = pa_confirmation.valid_permission_tier(entry.get("override_tier"))
    choice = entry.get("override_access") if has_tier_override else (
        gw.get("assistant_access") if gateway_caller is not None else entry.get("gateway_access"))
    if entry.get("override_access") == "keep":
        choice = "keep"
    if has_tier_override:
        raw_tier = str(entry["override_tier"])
        exp = entry.get("override_full_access_expires_at")
        scope = entry.get("override_full_access_scope")
    elif "assistant_access" in gw:
        # 새 동의의 빠진 값은 옛 로그인 때 보았던 넓은 값으로 채우지 않는다.
        raw_tier = pa_confirmation.stored_tier(gw.get("permission_tier"))
        exp = gw.get("full_access_expires_at")
        scope = gw.get("full_access_scope")
    else:
        gw_tier = gw.get("permission_tier") if pa_confirmation.valid_permission_tier(gw.get("permission_tier")) else entry.get("gateway_tier")
        raw_tier = str(gw_tier) if pa_confirmation.valid_permission_tier(gw_tier) else pa_confirmation.DEFAULT_PERMISSION_TIER
        exp = gw.get("full_access_expires_at") if "full_access_expires_at" in gw else entry.get("gateway_full_access_expires_at")
        scope = gw.get("full_access_scope") if "full_access_scope" in gw else entry.get("gateway_full_access_scope")

    tier_probe = {
        "id": cid,
        "assistant_access": choice,
        "permission_tier": raw_tier,
        "full_access_expires_at": exp,
        "full_access_scope": scope,
    }
    effective_tier = pa_confirmation.normalize_permission_tier(tier_probe)
    access = pa_confirmation.assistant_access(tier_probe)

    allowed_ws = entry.get("override_workspaces") if isinstance(entry.get("override_workspaces"), list) else None
    allowed_agents = entry.get("override_agents") if isinstance(entry.get("override_agents"), list) else None
    if access:
        allowed_agents = allowed_ws = None
    check_row = (checks_map.get(cid) if checks_map is not None else connection_contact.check_stats([cid]).get(cid)) or {}

    return {
        "id": cid,
        "name": name,
        "gateway_name": gw_name,
        **_face(entry),
        "bots": [{"id": row["id"], "name": row["name"], "last_seen_at": row.get("last_seen_at"), **_face(row)} for row in _bots(entry)],
        "service": service,
        "account_label": account_label,
        "account_email": account_email,
        **({"assistant_access": access or "keep"} if choice is not None else {}),
        "permission_tier": effective_tier,
        "full_access_expires_at": exp if effective_tier == "full_access" else None,
        "full_access_scope": scope if isinstance(scope, dict) else None,
        "allowed_workspaces": [str(w) for w in allowed_ws if isinstance(w, str)] if allowed_ws is not None else None,
        "allowed_agents": [str(a) for a in allowed_agents if isinstance(a, str)] if allowed_agents is not None else None,
        "max_permission": "edits" if access else entry["override_max_permission"] if entry.get("override_max_permission") in tasks.PERMISSIONS else None,
        "has_local_override": bool(has_tier_override),
        "has_name_override": bool(override_name),
        "last_seen_at": entry.get("last_seen_at"),
        "last_check_at": check_row.get("last_check_at"),
        "checks_every_seconds": check_row.get("checks_every_seconds"),
    }


def persona_owner(persona_id: str) -> Optional[str]:
    """`persona_id` 를 먼저 등록한 원격 자리 id 를 돌려준다(없으면 None)."""
    if not isinstance(persona_id, str) or not persona_id.strip():
        return None
    target = persona_id.strip()
    store = _read_store()
    for cid, entry in store.items():
        if cid == target:
            return cid
        personas = entry.get("personas")
        if isinstance(personas, list) and target in personas:
            return cid
    return None


def claim_persona(caller_id: str, persona_id: str, persona_name: Optional[str] = None) -> bool:
    """원격 자리 `caller_id` 가 자기 화자 id(`persona_id`)와 표시 이름을 점유한다. 다른 자리가 이미 점유했으면 False."""
    if not isinstance(caller_id, str) or not _CALLER_ID_RE.fullmatch(caller_id):
        return False
    if not isinstance(persona_id, str) or not persona_id.strip():
        return False
    target = persona_id.strip()[:48]
    clean_nm = _clean_line(persona_name, limit=NAME_MAX)
    now = _now_iso()
    try:
        with filelock.exclusive(_lock_path(), timeout=2):
            store = _read_store()
            for other_cid, other_entry in store.items():
                if other_cid == caller_id:
                    continue
                if other_cid == target:
                    return False
                other_personas = other_entry.get("personas")
                if isinstance(other_personas, list) and target in other_personas:
                    return False
            entry = dict(store.get(caller_id) or {"id": caller_id})
            entry["id"] = caller_id
            personas = [p for p in (entry.get("personas") or []) if isinstance(p, str) and p != target]
            personas.append(target)
            entry["personas"] = personas[-16:]
            if clean_nm and (not assistants.own_name(_service_of(entry), clean_nm) or clean_nm == entry.get("gateway_name")):
                clean_nm = None                                # 앱의 이름은 봇의 이름이 아니다
            if _service_of(entry) not in assistants.SINGLE:
                _meet_bot(entry, target, clean_nm, now)
            elif clean_nm:
                entry["claimed_name"] = clean_nm
            entry["last_seen_at"] = now
            store[caller_id] = entry
            _write_store(store)
            return True
    except (OSError, TimeoutError):
        return False


def effective_caller(caller_id: str, gateway_caller: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
    if not isinstance(caller_id, str) or not _CALLER_ID_RE.fullmatch(caller_id):
        return None
    entry = _numbered(_read_store()).get(caller_id)
    scope = (gateway_caller or {}).get("_work_scope")
    if entry and scope and entry.get("work_scope") not in (None, scope):
        entry = None
    if entry is None and gateway_caller is None:
        return None
    return _resolve_entry(entry or {"id": caller_id}, gateway_caller)


def _in_access_scope(entry: Mapping[str, Any], scope: str, approved_at: int) -> bool:
    """0.7.14 가 남긴 구역 없는 줄만 지금 짝을 승인한 시각으로 가른다."""
    if not scope:
        return False
    if "work_scope" in entry:
        return entry["work_scope"] == scope
    seen = pa_confirmation._parse_iso(entry.get("last_seen_at"))
    return approved_at > 0 and seen is not None and seen.timestamp() >= approved_at


def access_candidates(scope: str, approved_at: int = 0) -> list[str]:
    return [cid for cid, entry in _read_store().items() if not entry.get("removed_at") and _in_access_scope(entry, scope, approved_at)
            and not entry.get("override_access") and not entry.get("gateway_access")]


def set_access(caller_id: str, scope: str, choice: str, *, approved_at: int = 0, expires: Optional[str] = None,
               pending_only: bool = False) -> None:
    """짝지은 컴퓨터의 소유자만 자기 비서의 범위를 바꾼다. 이미 답한 줄은 일괄 허락을 다시 보내도 바뀌지 않는다."""
    from backend import audit, storage

    if choice not in ("ask", "full", "keep") or (choice == "keep" and not pending_only):
        raise tasks.Invalid("Choose Full access or Ask first")
    with filelock.exclusive(_lock_path(), timeout=5):
        store = _read_store()
        entry = store.get(caller_id)
        if not entry or not _in_access_scope(entry, scope, approved_at):
            raise tasks.NotFound("Assistant not found on this computer")
        if pending_only and (entry.get("override_access") or entry.get("gateway_access")):
            return
        entry["work_scope"] = scope
        entry["override_access"] = choice
        if choice != "keep":
            fields = pa_confirmation.access_fields(choice, tasks._normalize_expires_at(expires))
            entry["override_tier"] = fields["permission_tier"]
            entry["override_full_access_scope"] = fields["full_access_scope"]
            entry["override_full_access_expires_at"] = fields["full_access_expires_at"]
            for key in ("override_agents", "override_workspaces", "override_max_permission"):
                entry.pop(key, None)
        _write_store(store)
    audit.record("connection_saved", f"Assistant access: {choice}", connection=caller_id, data_root=storage.root())


def work_callers(scope: str, approved_at: int) -> list[dict[str, Any]]:
    """지금 짝으로 온 앱만. 옛 장부는 이 짝을 승인한 뒤에 왔던 앱과 봇만 쓴다."""
    since = datetime.fromtimestamp(approved_at, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    found = []
    entries = _read_store()
    if not any(entry.get("work_scope") == scope for entry in entries.values()):
        return []
    for entry in _numbered(entries).values():
        if entry.get("removed_at") or entry.get("work_scope", scope) != scope:
            continue
        row = _resolve_entry(entry)
        if str(row.get("last_seen_at") or "") < since:
            continue
        if row["bots"]:
            row["bots"] = [bot for bot in row["bots"] if str(bot.get("last_seen_at") or "") >= since]
            if not row["bots"]:
                continue
        for one in row["bots"] or [row]:
            stored = _row(entry, one["id"] if row["bots"] else None)
            if stored and stored.get("strengths"):
                one["strengths"] = stored["strengths"]
        found.append(row)
    return found


def set_strengths(caller_id: str, bot: Optional[str], text: str) -> None:
    """주인이 적은 잘하는 일. 비우면 앱의 기본값으로 돌아간다."""
    with filelock.exclusive(_lock_path(), timeout=2):
        store = _read_store()
        entry = store.get(caller_id)
        row = _row(entry, bot) if entry else None
        if row is None:
            raise tasks.NotFound("Assistant not found")
        if text:
            row["strengths"] = text
        else:
            row.pop("strengths", None)
        _write_store(store)


def list_callers(*, include_removed: bool = False) -> list[dict[str, Any]]:
    store = _numbered(_read_store())
    checks = connection_contact.check_stats(store.keys())
    rows = [_resolve_entry(entry, checks_map=checks) for entry in store.values() if include_removed or not entry.get("removed_at")]
    rows.sort(key=lambda r: str(r.get("last_seen_at") or ""), reverse=True)
    return rows


def update_caller(
    caller_id: str,
    *,
    name: Any = _UNSET,
    service: Any = _UNSET,
    account_label: Any = _UNSET,
    permission_tier: Any = _UNSET,
    full_access_expires_at: Any = _UNSET,
    allowed_workspaces: Any = _UNSET,
    allowed_agents: Any = _UNSET,
    max_permission: Any = _UNSET,
    picture: Any = _UNSET,
    bot: Optional[str] = None,
    forget_bot: Optional[str] = None,
) -> dict[str, Any]:
    """이 PC 주인의 브라우저 세션에서 원격 봇의 이름 · 아이콘 · 계정 라벨 · 권한 단계 · 권한 상한 · 허용 워크스페이스/에이전트를 덮어쓴다. `max_permission` 은 이 봇의 상한이고
    null 이면 `pc-home` 연결의 것이다. `picture` 는 저장한 그림의 주소이고 `none` 은 그림을 빼며 null 은 비서의 제 그림으로 돌아간다 - `bot` 이 있으면 그 봇의 것이다.
    `forget_bot` 은 이 연결을 나눠 쓰던 봇 하나를 목록에서 지운다(그 봇이 다시 이름을 대면 다시 선다)."""
    if not isinstance(caller_id, str) or not _CALLER_ID_RE.fullmatch(caller_id):
        raise tasks.Invalid("caller_id must be a valid connection ID")
    if name is not _UNSET and name is not None:
        if not isinstance(name, str) or not _clean_line(name, limit=NAME_MAX):
            raise tasks.Invalid("name must be non-empty text")
    if service is not _UNSET and service is not None:
        if _clean_service(service) is None:
            raise tasks.Invalid("service must be a lowercase service identifier")
    if permission_tier is not _UNSET and permission_tier is not None:
        if not pa_confirmation.valid_permission_tier(permission_tier):
            raise tasks.Invalid("permission_tier must be one of " + ", ".join(pa_confirmation.PERMISSION_TIERS))
    norm_exp = _UNSET if full_access_expires_at is _UNSET else tasks._normalize_expires_at(full_access_expires_at)
    if allowed_workspaces is not _UNSET and allowed_workspaces is not None:
        if not isinstance(allowed_workspaces, list) or not all(isinstance(w, str) and w.strip() for w in allowed_workspaces):
            raise tasks.Invalid("allowed_workspaces must be a list of workspace names or null")
        allowed_workspaces = [w.strip() for w in allowed_workspaces[: tasks.ROOTS_MAX]]
    if allowed_agents is not _UNSET and allowed_agents is not None:
        if not isinstance(allowed_agents, list) or not all(isinstance(a, str) and tasks._AGENT_ID.fullmatch(a) for a in allowed_agents):
            raise tasks.Invalid("allowed_agents must be a list of agent IDs or null")
        allowed_agents = list(dict.fromkeys(allowed_agents[: tasks.LIST_MAX]))
    if max_permission is not _UNSET and max_permission not in (None, *tasks.PERMISSIONS):
        raise tasks.Invalid("max_permission must be plan or edits, or null")
    if picture is not _UNSET and picture not in (None, NO_PICTURE) and _picture_ref(picture) is None:
        raise tasks.Invalid("picture must be a stored picture, none or null")

    with filelock.exclusive(_lock_path(), timeout=5):
        store = _numbered(_read_store())
        entry = dict(store.get(caller_id) or {"id": caller_id, "last_seen_at": _now_iso()})
        if forget_bot is not None:
            entry["bots"] = [row for row in _bots(entry) if row["id"] != forget_bot]
        if picture is not _UNSET:
            row = _row(entry, bot)
            if row is None:
                raise tasks.NotFound("Nabla does not know this bot any more. Open Agent Hub again")
            if picture is None:
                row.pop("override_picture", None)
            else:
                row["override_picture"] = picture
        if name is not _UNSET:
            if name is None:
                entry.pop("override_name", None)
            else:
                entry["override_name"] = _clean_line(name, limit=NAME_MAX)
        if service is not _UNSET:
            if service is None:
                entry.pop("override_service", None)
            else:
                entry["override_service"] = _clean_service(service)
        if account_label is not _UNSET:
            cleaned_lbl = _clean_line(account_label, limit=LABEL_MAX)
            entry["override_account_label"] = cleaned_lbl or ""
        if (permission_tier is not _UNSET or isinstance(allowed_workspaces, list) or isinstance(allowed_agents, list)
                or max_permission == "plan") and (entry.get("gateway_access") or entry.get("override_access")):
            # 옛 앱에서 범위를 좁혀도 다음 호출부터 듣는다.
            entry["override_access"] = "keep"
        if permission_tier is not _UNSET:
            entry.pop("override_full_access_scope", None)
            if permission_tier is None:
                entry.pop("override_tier", None)
                entry.pop("override_full_access_expires_at", None)
            else:
                entry["override_tier"] = pa_confirmation.stored_tier(permission_tier)
                if entry["override_tier"] == pa_confirmation.DONT_ASK:
                    entry["override_full_access_scope"] = {"work": pa_confirmation.ALL_WORK}      # 지금 고른 "묻지 않음"은 대화만이 아니라 일 전부다(D763)
                else:
                    entry.pop("override_full_access_expires_at", None)
        if norm_exp is not _UNSET:
            if norm_exp is None:
                entry.pop("override_full_access_expires_at", None)
            else:
                entry["override_full_access_expires_at"] = norm_exp
        if allowed_workspaces is not _UNSET:
            if allowed_workspaces is None:
                entry.pop("override_workspaces", None)
            else:
                entry["override_workspaces"] = allowed_workspaces
        if allowed_agents is not _UNSET:
            if allowed_agents is None:
                entry.pop("override_agents", None)
            else:
                entry["override_agents"] = allowed_agents
        if max_permission is not _UNSET:
            if max_permission is None:
                entry.pop("override_max_permission", None)
            else:
                entry["override_max_permission"] = max_permission
        store[caller_id] = entry
        _write_store(_numbered(store))
        return _resolve_entry(entry)


def scoped_pc_connection(conn: dict[str, Any], eff_caller: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """이 PC 의 `pc-home` 연결이 지금 닿는 것(`connection_reach`)에 주인이 이 원격 봇에 정한 범위 · 상한을 얹은 사본을 돌려준다. 에이전트를 골라 둔 봇은 팀을 쓰지 않는다 - 팀의
    멤버는 고르지 않은 에이전트일 수 있다."""
    if pa_confirmation.assistant_access(eff_caller):
        if conn.get("id") != connection_reach.HOME or conn.get("kind") != "local" or conn.get("tenant") or conn.get("revoked_at"):
            return connection_reach.opened(conn)
        # 한 비서의 허락이다. 공유하는 pc-home 의 저장값과 다른 비서의 상한은 건드리지 않는다.
        return connection_reach.opened({**conn, "allow": {**(conn.get("allow") or {}), "all": True, "max_permission": "edits"}})
    conn = connection_reach.opened(conn)
    if not isinstance(eff_caller, Mapping):
        return conn
    allow = dict(conn.get("allow") or {})
    changed = False
    ws_filter = eff_caller.get("allowed_workspaces")
    if isinstance(ws_filter, list):
        want_ws = set(ws_filter)
        roots = [r for r in (allow.get("workspace_roots") or []) if isinstance(r, dict) and r.get("name") in want_ws]
        allow["workspace_roots"] = roots
        changed = True
    agent_filter = eff_caller.get("allowed_agents")
    if isinstance(agent_filter, list):
        want_ag = set(agent_filter)
        agents = [a for a in (allow.get("agents") or []) if isinstance(a, str) and a in want_ag]
        allow["agents"], allow["teams"] = agents, []
        changed = True
    if eff_caller.get("max_permission") in tasks.PERMISSIONS:
        allow["max_permission"] = eff_caller["max_permission"]
        changed = True
    if not changed:
        return conn
    return {**conn, "allow": allow}


def caller_activity(caller_id: str, *, limit: int = 40) -> list[dict[str, Any]]:
    """이 PC 에서 해당 원격 봇이 연 대화의 실행 기록."""
    from backend import pc_home_forward, sessions

    if not isinstance(caller_id, str) or not _CALLER_ID_RE.fullmatch(caller_id):
        raise tasks.Invalid("caller_id must be a valid connection ID")
    prefix = pc_home_forward._caller_prefix(caller_id)
    cap = max(1, min(int(limit or 40), 100))
    eff = effective_caller(caller_id) or {}
    default_tier = eff.get("permission_tier") or pa_confirmation.DEFAULT_PERMISSION_TIER
    items: list[dict[str, Any]] = []
    for raw in sessions.list_operated_docs():
        doc = sessions.sanitize_doc(raw)
        op = doc.get("operator") if isinstance(doc.get("operator"), dict) else {}
        if op.get("remote_caller_id") != caller_id and not str(doc.get("start_request") or "").startswith(prefix):
            continue
        sid = str(doc.get("id") or "")
        title = str(doc.get("title") or "Untitled chat")
        exec_info = pa_confirmation.resolve_chat_session_execution(doc)
        doc_tier = (
            (doc.get("pa_confirmation") or {}).get("permission_tier")
            or (doc.get("pa_confirmation") or {}).get("mode")
            or default_tier
        )
        answers_by_req = {
            m.get("reply_to"): m
            for m in doc.get("messages") or []
            if isinstance(m, dict) and m.get("role") == "assistant" and m.get("reply_to")
        }
        for m in doc.get("messages") or []:
            if not isinstance(m, dict) or m.get("role") != "user":
                continue
            ans = answers_by_req.get(m.get("id"))
            if not isinstance(ans, dict):
                continue
            items.append({
                "kind": "chat_turn",
                "at": str(ans.get("timestamp") or m.get("timestamp") or doc.get("updated_at") or ""),
                "session_id": sid,
                "title": title,
                "agent": exec_info["agent"],
                "model": exec_info["model"],
                "effort": exec_info["effort"],
                "permission_tier": doc_tier,
                "status": str(ans.get("status") or "answered"),
                "run_id": ans.get("run_id"),
                "by_owner": m.get("author") == sessions.OWNER_AUTHOR,
            })
        running = doc.get("running")
        if isinstance(running, dict):
            items.append({
                "kind": "chat_turn",
                "at": str(running.get("started_at") or running.get("at") or doc.get("updated_at") or ""),
                "session_id": sid,
                "title": title,
                "agent": exec_info["agent"],
                "model": exec_info["model"],
                "effort": exec_info["effort"],
                "permission_tier": doc_tier,
                "status": "running",
                "run_id": running.get("run_id"),
                "by_owner": running.get("author") == sessions.OWNER_AUTHOR,
            })
        for q in doc.get("queue") or []:
            if not isinstance(q, dict):
                continue
            items.append({
                "kind": "chat_turn",
                "at": str(q.get("at") or doc.get("updated_at") or ""),
                "session_id": sid,
                "title": title,
                "agent": exec_info["agent"],
                "model": exec_info["model"],
                "effort": exec_info["effort"],
                "permission_tier": doc_tier,
                "status": "queued" if q.get("approval") == "approved" else "pending_approval",
                "run_id": None,
                "by_owner": q.get("author") == sessions.OWNER_AUTHOR,
            })
    items.sort(key=lambda row: str(row.get("at") or ""), reverse=True)
    return items[:cap]

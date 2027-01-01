"""한 사람의 에이전트 자리(D753) - 그 사람의 연결 아래에 앱 · 에이전트마다 따로 선 personal 연결의 찾기와 세우기.

**자리.** 사람의 연결(원격 게이트웨이의 `--oauth-user` 가 가리키는 personal 연결) 아래의 자리 연결은 `seat_of`(그 사람의 연결 id)와 `seat_app`(그 자리의 앱 · 에이전트 이름)을
만들 때 한 번 받고 바꾸지 않는다(`tasks.put_connection`). 같은 구역(`tenant`)이라 그 사람의 기억을 나눠 읽고, 메시지 짝(`allow.message_peers`)을 서로 켠다. 자리를 찾는 열쇠는 id 가
아니라 `seat_app` 이다 - 이름이 같으면(대소문자 무시) 같은 자리이고, id 는 사람이 읽기 좋은 꼬리표일 뿐이다(슬러그가 겹치거나 철회된 id 가 쌓여도 자리는 섞이지 않는다).

자리를 세우는 길은 둘이다. 원격 OAuth 의 동의(`mcp_oauth.seat_for`)는 그 사람이 Google 로 들어와 앱을 허락하는 사람의 행동이라 그 사람의 연결을 옮겨 적고
메시지 짝을 켠다(`session=True`). 에이전트의 등록(`agent_directory.create`, D754)은 에이전트의 열쇠 · 토큰으로 오므로 사람만 켜는 능력과 짝을 싣지 않는다(`session=False`) -
그 자리에 앱이 앉는 것은 그 뒤 그 사람의 동의이고, 막힌 능력은 주인이 켠다. 판정은 이 한 곳이다.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import time
from typing import Any, Optional

from backend import reports, tasks

_log = logging.getLogger("nabla.agent_seats")
_ROLLBACK_BACKOFFS = (0.0, 0.005, 0.01, 0.02, 0.04, 0.06, 0.08, 0.1)
SEATS_PER_PERSON = 8                    # 사람 하나의 살아 있는 자리 상한 - 철회된 자리는 세지 않는다
SEAT_ID_PROBES = 64                     # 읽기 좋은 id 후보(`<줄기>`, `-2` … `-64`) - 다 쓰였으면(철회된 자리가 쥐고 있어도) 무작위 꼬리를 붙인다
_RANDOM_TRIES = 16
_SEAT_ID_CHARS = 64                     # 연결 id 의 최대 길이(`tasks._CONN_ID`)
_TAIL_CHARS = 9                         # 줄기 뒤에 남겨 두는 자리 - `-64` 같은 번호와 `-` + 무작위 16진 8자 둘 다 든다
FULL = f"This person already has {SEATS_PER_PERSON} agents. Remove one in Nabla before adding another"
NO_PERSON = "This connection does not belong to a person with a workspace on this host"
FIXED_RESERVED_IDS = frozenset((*reports.FIXED_CLOUD_CONNECTIONS, "chat-engine"))


class SeatsFull(tasks.TaskError):
    status = 409


def agent_name(value: Any, fallback: str) -> str:
    """앱 · 사람이 지은 이름 → 개인 에이전트 이름의 규칙(한 줄 · 80자 · 제어 문자 · DEL 없음). 남는 것이 없으면 `fallback`."""
    text = value if isinstance(value, str) else ""
    text = "".join(ch for ch in text if ch >= " " and ch != "\x7f")
    return text.strip()[:reports.AGENT_NAME_CHARS].strip() or fallback


def same_app(a: Any, b: Any) -> bool:
    return isinstance(a, str) and isinstance(b, str) and bool(a) and a.casefold() == b.casefold()


def seat_stem(person: str, name: str) -> str:
    """자리 id 의 줄기 - `<사람>-<이름 슬러그>`. 슬러그가 이름을 잃으면(영문 · 숫자 밖의 글자, 잘림) 이름의 해시 8자를 붙여 읽기 좋은 id 가 덜 겹치게 한다. 사람의 연결 id 가
    길어 이름이 들어갈 자리가 없으면 `<사람 앞부분>-<사람과 이름의 해시>` 다. 꼬리(`_TAIL_CHARS`)까지 합쳐 연결 id 의 최대 길이를 넘지 않으며 연구 연결 예약 접두(`research-scan-*`)를 피한다."""
    budget = _SEAT_ID_CHARS - _TAIL_CHARS
    lowered = name.lower()
    plain = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    lossy = not plain or any(ch.isalnum() and not ("a" <= ch <= "z" or "0" <= ch <= "9") for ch in lowered)
    tag = hashlib.sha256(name.casefold().encode("utf-8")).hexdigest()[:8]
    base_person = "research-seat-scan" if person == "research-scan" else person
    if base_person == "research" and (plain == "scan" or plain.startswith("scan-")):
        plain = "seat-" + plain
    room = budget - len(base_person) - 1
    label = (plain + "-" + tag if plain else tag) if lossy else plain
    if len(label) <= room:
        stem = base_person + "-" + label
    elif room >= len(tag) + 2:
        stem = base_person + "-" + (plain[:room - len(tag) - 1].strip("-") + "-" + tag).strip("-")
    else:
        mixed = hashlib.sha256((person + "\0" + name.casefold()).encode("utf-8")).hexdigest()[:10]
        prefix = base_person[:budget - len(mixed) - 1].rstrip("-")
        if prefix == "research-scan" or prefix.startswith("research-scan-"):
            prefix = "research-seat"[:budget - len(mixed) - 1].rstrip("-")
        stem = prefix + "-" + mixed
    if stem == "research-scan" or stem.startswith("research-scan-"):
        stem = ("research-seat-" + stem[len("research-"):])[:budget].rstrip("-")
    return stem


def person_base(person: str) -> dict[str, Any]:
    """자리를 세울 수 있는 사람의 연결 - 살아 있는 personal 연결이고 구역이 있으며 그 자신이 자리가 아니어야 한다. 일시 읽기 오류는 `OSError`, 아니면 `Invalid`."""
    base, unreadable = tasks.get_connection_checked(person)
    if unreadable:
        raise OSError("Person connection file is temporarily unreadable")
    if not isinstance(base, dict) or base.get("revoked_at") or not base.get("tenant") or base.get("kind") != "personal" or base.get("seat_of"):
        raise tasks.Invalid(NO_PERSON)
    return base


def seats_of(person: str, *, every: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """그 사람의 살아 있는 자리 연결들."""
    rows = tasks.list_connections() if every is None else every
    return [c for c in rows if c.get("seat_of") == person and not c.get("revoked_at")]


def _usable(seat: dict[str, Any], base: dict[str, Any], reserved: frozenset, *, include_revoked: bool = False) -> bool:
    return (seat.get("kind") == "personal" and seat.get("tenant") == base.get("tenant") and seat["id"] not in reserved
            and (include_revoked or not seat.get("revoked_at")) and seat.get("seat_of") == base.get("id"))


def belongs(seat: Any, base: dict[str, Any], *, reserved: frozenset = frozenset(), include_revoked: bool = False) -> bool:
    """같은 구역의 그 사람 자리인가. OAuth 의 사람은 뺀다. 철회된 것은 철회를 다시 청할 때만 센다(D928)."""
    return isinstance(seat, dict) and isinstance(seat.get("id"), str) and _usable(seat, base, reserved, include_revoked=include_revoked)


def connection_may_belong_to(
    conn_id: Any,
    person: str,
    tenant: Optional[str],
    *,
    other_users: frozenset = frozenset(),
    recorded_seats: frozenset | set = frozenset(),
) -> bool:
    """일시 잠긴 연결 파일 `conn_id` 가 `person`(`tenant`)의 연결 또는 자리일 수 있는가.
    - 본인 연결이거나 OAuth 기록에 그 사람의 자리로 남아 있으면 True.
    - 다른 OAuth 사용자의 본인 연결(`other_users`)이면 False.
    - 프로세스가 읽거나 쓴 적 있는 연결(`tasks.known_connection_owner`)이면 실제 `(seat_of, tenant)` 로 정확히 판정한다(이름 접두 추정 없음).
    - 콜드 스타트 직후 아직 한 번도 읽지 못한 미상 잠금 파일은 안전하게 닫힌 채 True 로 본다."""
    if not isinstance(conn_id, str) or not isinstance(person, str) or not person:
        return False
    if conn_id == person or conn_id in recorded_seats:
        return True
    if conn_id in other_users:
        return False
    known = tasks.known_connection_owner(conn_id)
    if known is not None:
        seat_of, known_tenant = known
        if isinstance(tenant, str) and tenant and known_tenant != tenant:
            return False
        return seat_of == person or (isinstance(tenant, str) and bool(tenant) and known_tenant == tenant)
    return True


def own_seat(person: str, name: str, *, reserved: frozenset = frozenset(), base: Optional[dict[str, Any]] = None,
             every: Optional[list[dict[str, Any]]] = None) -> Optional[str]:
    """그 사람의 그 이름(`seat_app`)의 살아 있는 자리 id - 같은 구역의 personal 연결이고 `reserved`(원격 OAuth 의 줄 - 다른 사람의 연결)가 아니어야 한다. 없으면 None.
    여럿이면(동시에 세운 경우) 먼저 만든 것이다. 아무것도 쓰지 않는다."""
    base = base if base is not None else tasks.get_connection(person)
    if not isinstance(base, dict) or not base.get("tenant"):
        return None
    found = [c for c in seats_of(person, every=every) if same_app(c.get("seat_app"), name) and _usable(c, base, reserved)]
    if not found:
        return None
    return min(found, key=lambda c: (str(c.get("created_at") or ""), c["id"]))["id"]


def _candidate_free(seat_id: str, taken: set[str]) -> bool:
    if (seat_id in taken or seat_id in FIXED_RESERVED_IDS
            or seat_id.startswith("research-scan-") or not tasks.valid_connection_id(seat_id)):
        return False
    conn_path = tasks.connection_path(seat_id)
    if conn_path is None:
        return False
    for path in (conn_path, reports.agent_path(seat_id)):
        if path is None:
            return False
        try:
            os.lstat(path)
            return False
        except FileNotFoundError:
            continue
        except OSError:
            return False
    return True


def _free_id(stem: str, taken: set[str]) -> str:
    for n in range(1, SEAT_ID_PROBES + 1):
        seat_id = stem if n == 1 else f"{stem}-{n}"
        if _candidate_free(seat_id, taken):
            return seat_id
    for _ in range(_RANDOM_TRIES):
        seat_id = f"{stem}-{secrets.token_hex(4)}"
        if _candidate_free(seat_id, taken):
            return seat_id
    raise tasks.Conflict("No free ID for a new agent seat")


def _rollback_added_peers(seat_id: str, peers_to_remove: list[str]) -> None:
    """일시 오류로 양방향 동기화가 중단될 때 상대방에 방금 더한 단방향 짝을 공용 잠금·파일 잠금 해제까지 재시도하며 걷어내고 실제 복구 여부를 검증한다."""
    pending = list(dict.fromkeys(peers_to_remove))
    for delay in _ROLLBACK_BACKOFFS:
        if not pending:
            return
        if delay > 0:
            time.sleep(delay)
        still_dirty: list[str] = []
        for other in pending:
            try:
                updated, _ = tasks.set_connection_access(other, remove_peers=[seat_id])
                if seat_id in tasks.message_peers(updated):
                    still_dirty.append(other)
                continue
            except (tasks.TaskError, OSError, TimeoutError):
                pass
            cur, unreadable = tasks.get_connection_checked(other)
            if unreadable or (isinstance(cur, dict) and seat_id in tasks.message_peers(cur)):
                still_dirty.append(other)
        pending = still_dirty
    if pending:
        _log.warning("Could not verify rollback of seat %s from peers %s", seat_id, pending)


def _sync_seat_peers(seat_id: str, person: str, seats: list[dict[str, Any]], revoked_own: set[str]) -> None:
    """새 자리(또는 다시 동의한 기존 자리)와 그 사람의 연결 · 다른 살아 있는 자리 사이의 메시지 짝을 양방향으로 맞춘다.
    어느 한쪽의 짝 목록이 수동 짝으로 가득 차(`MESSAGE_PEERS_MAX`) 양쪽 모두에 들이지 못하면 추가분을 되돌려 단방향 반쪽 짝을 남기지 않고,
    일시 잠긴 형제 자리의 기존 짝은 지우지 않으며, 새 짝 반영 중 일시 읽기·쓰기 잠금이 나면 추가분을 되돌린 뒤 `OSError` 를 올려 503 재시도로 닫힌다."""
    targets = [person] + [c["id"] for c in seats if c["id"] != seat_id]
    seat_doc, self_unreadable = tasks.get_connection_checked(seat_id)
    if self_unreadable:
        raise OSError("Seat connection file is temporarily unreadable")
    if seat_doc is None:
        return
    current_self = tasks.message_peers(seat_doc)
    stale_on_self = [p for p in current_self if p in revoked_own]
    if stale_on_self:
        try:
            seat_doc, _ = tasks.set_connection_access(seat_id, remove_peers=stale_on_self)
            current_self = tasks.message_peers(seat_doc)
        except (OSError, TimeoutError):
            raise OSError("Seat connection file is temporarily unreadable") from None
        except tasks.TaskError:
            reread_self, self_unreadable = tasks.get_connection_checked(seat_id)
            if self_unreadable:
                raise OSError("Seat connection file is temporarily unreadable")
            if reread_self is None:
                return
            current_self = tasks.message_peers(reread_self)
    free_self = max(0, tasks.MESSAGE_PEERS_MAX - len(current_self))
    mutual: list[str] = []
    added_to_others: list[str] = []
    unreadable_targets: set[str] = set()
    target_io_failed = False
    for other in targets:
        already_on_self = other in current_self
        cur, cur_unreadable = tasks.get_connection_checked(other)
        if cur_unreadable:
            unreadable_targets.add(other)
            if other == person or not already_on_self:
                target_io_failed = True
            continue
        if cur is None:
            continue
        had_seat = seat_id in tasks.message_peers(cur)
        stale = [p for p in tasks.message_peers(cur) if p in revoked_own]
        if not already_on_self and free_self <= 0:
            if stale or had_seat:
                try:
                    tasks.set_connection_access(other, remove_peers=stale + ([seat_id] if had_seat else []))
                except (OSError, TimeoutError):
                    if had_seat:
                        target_io_failed = True
                except tasks.TaskError:
                    pass
            continue
        write_io_error = False
        try:
            updated, _ = tasks.set_connection_access(other, add_peers=[seat_id], remove_peers=stale)
            upd_unreadable = False
        except (OSError, TimeoutError):
            write_io_error = True
            updated, upd_unreadable = tasks.get_connection_checked(other)
        except tasks.TaskError:
            updated, upd_unreadable = tasks.get_connection_checked(other)
        if upd_unreadable:
            unreadable_targets.add(other)
            if other == person or not already_on_self:
                target_io_failed = True
            continue
        if updated is None:
            if write_io_error and (other == person or not already_on_self):
                target_io_failed = True
            continue
        if seat_id in tasks.message_peers(updated):
            mutual.append(other)
            if not had_seat:
                added_to_others.append(other)
            if not already_on_self:
                free_self -= 1
        elif write_io_error and (other == person or not already_on_self):
            unreadable_targets.add(other)
            target_io_failed = True
    if target_io_failed:
        _rollback_added_peers(seat_id, added_to_others)
        raise OSError("Peer connection file is temporarily unreadable")
    target_set = set(targets)
    stale_self = [
        p for p in current_self
        if p in revoked_own or (p in target_set and p not in mutual and p not in unreadable_targets)
    ]
    missing_self = [p for p in mutual if p not in current_self]
    final_self: Optional[set[str]] = set(current_self)
    self_write_failed = False
    if stale_self or missing_self:
        try:
            updated_self, _ = tasks.set_connection_access(seat_id, add_peers=missing_self, remove_peers=stale_self)
            final_self = set(tasks.message_peers(updated_self))
        except (OSError, TimeoutError):
            reread, unreadable = tasks.get_connection_checked(seat_id)
            if unreadable or reread is None:
                final_self = None
                self_write_failed = True
            else:
                final_self = set(tasks.message_peers(reread))
                if not set(missing_self).issubset(final_self) or bool(set(stale_self) & final_self):
                    self_write_failed = True
        except tasks.TaskError:
            reread, unreadable = tasks.get_connection_checked(seat_id)
            if unreadable or reread is None:
                final_self = None
                self_write_failed = True
            else:
                final_self = set(tasks.message_peers(reread))
    rollback_basis = set(current_self) if final_self is None else final_self
    to_rollback = [other for other in added_to_others if other not in rollback_basis]
    if to_rollback:
        _rollback_added_peers(seat_id, to_rollback)
    if self_write_failed:
        raise OSError("Seat connection file is temporarily unreadable")


def sync_seat_peers(seat_id: str, person: str, *, reserved: frozenset = frozenset()) -> None:
    """기존 자리에 다시 동의할 때도 그 사람의 연결 · 다른 살아 있는 자리 사이의 양방향 짝을 맞추고 철회된 옛 자리를 걷는다."""
    base = person_base(person)
    seat_doc, self_unreadable = tasks.get_connection_checked(seat_id)
    if self_unreadable:
        raise OSError("Seat connection file is temporarily unreadable")
    current_self = set(tasks.message_peers(seat_doc)) if isinstance(seat_doc, dict) else set()
    every, unreadable_ids = tasks.list_connections_checked()
    other_users = frozenset(reserved) - {person}
    if "*" in unreadable_ids or any(
        cid != seat_id
        and cid not in current_self
        and connection_may_belong_to(cid, person, base.get("tenant"), other_users=other_users)
        for cid in unreadable_ids
    ):
        raise OSError("Connections directory is temporarily unreadable")
    seats = [c for c in seats_of(person, every=every) if _usable(c, base, reserved)]
    revoked_own = {c["id"] for c in every if c.get("seat_of") == person and c.get("revoked_at")}
    _sync_seat_peers(seat_id, person, seats, revoked_own)


def ensure_seat(person: str, name: str, *, can: Optional[dict[str, Any]] = None, allow: Optional[dict[str, Any]] = None,
                limit: int = SEATS_PER_PERSON, reserved: frozenset = frozenset(), service: str = "other",
                said: str = "Agent seat created", session: bool = True) -> tuple[str, bool]:
    """그 사람의 그 이름의 자리 연결 - (연결 id, 새로 만들었는가). 이미 있으면(`own_seat`) 그것이고, 없으면 그 사람의 연결을 옮겨 적어 만든다(`can` · `allow` 를 주면 그것으로):
    personal · 같은 구역 · `service`(기본 `"other"` - 확인되지 않은 앱 이름이라 사람의 연결 서비스를 물려주지 않는다) · 같은 `allow`(메시지 짝 · 기억 컨텍스트는 빼고) · `seat_of` · `seat_app`.
    id 는 `seat_stem` 에서 처음 빈 것이고 `reserved` · 연구 연결 접두 · 이미 있는 개인 에이전트 id 는 고르지 않는다.
    `session` 이 참이면(사람의 동의) 양방향 메시지 짝을 맞추고 철회된 옛 자리를 걷는다. 거짓이면(에이전트의 등록, D754) 짝을 켜지 않고
    저장이 사람만 켜는 능력 · 짝을 싣지 못한다(`tasks.put_connection(session=False)`). 살아 있는 자리가 `limit` 개면 `SeatsFull`, 사람의 연결이 아니면 `Invalid`."""
    base = person_base(person)
    name = agent_name(name, "")
    if not name:
        raise tasks.Invalid("An agent seat needs a name")
    every, unreadable_ids = tasks.list_connections_checked()
    other_users = frozenset(reserved) - {person}
    if "*" in unreadable_ids or any(
        connection_may_belong_to(cid, person, base.get("tenant"), other_users=other_users)
        for cid in unreadable_ids
    ):
        raise OSError("Seat connection file is temporarily unreadable")
    seats = [c for c in seats_of(person, every=every) if _usable(c, base, reserved)]
    revoked_own = {c["id"] for c in every if c.get("seat_of") == person and c.get("revoked_at")}
    found = own_seat(person, name, reserved=reserved, base=base, every=every)
    if found is not None:
        if session:
            tasks.mark_seat_consented(found)
            _sync_seat_peers(found, person, seats, revoked_own)
        return found, False
    # 세고 짝짓는 것은 쓸 수 있는 자리뿐이다 - 다른 구역의 연결이 `seat_of` 를 적어도 상한을 쓰거나 짝 목록에 들어오지 못한다
    if len(seats) >= limit:
        raise SeatsFull(FULL)
    agents, unreadable_agents = reports.list_agents_checked()
    if "*" in unreadable_agents:
        raise OSError("Personal agents directory is temporarily unreadable")
    agent_ids = {a["id"] for a in agents if isinstance(a.get("id"), str)} | unreadable_agents
    taken = {c["id"] for c in every} | (unreadable_ids - {"*"}) | agent_ids | set(reserved) | set(FIXED_RESERVED_IDS)
    seat_id = _free_id(seat_stem(person, name), taken)
    from backend import connection_capabilities

    kept = {k: v for k, v in ((base.get("allow") or {}) if allow is None else allow).items() if k not in ("message_peers", "memory_contexts")}
    base_can = base.get("can") if isinstance(base.get("can"), dict) else {}
    resolved_can = (
        {k: connection_capabilities.capability_on(base_can, base.get("kind"), k) for k in connection_capabilities.CAPABILITIES}
        if can is None
        else dict(can)
    )
    body = {"kind": "personal", "service": service, "transport": base.get("transport", "stdio"),
            "tenant": base["tenant"], "seat_of": person, "seat_app": name,
            "can": resolved_can,
            "allow": dict(kept)}
    try:
        tasks.put_connection(seat_id, body, create_only=True, session=session, said=said, unconsented_seat=not session)
    except tasks.Conflict:
        # 같은 이름의 자리를 누가 먼저 세웠다(다른 동의 · 다른 등록) - 그 자리면 그것을 쓴다
        found = own_seat(person, name, reserved=reserved, base=base)
        if found is not None:
            if session:
                tasks.mark_seat_consented(found)
                _sync_seat_peers(found, person, seats, revoked_own)
            return found, False
        raise
    if session:
        _sync_seat_peers(seat_id, person, seats, revoked_own)
    return seat_id, True

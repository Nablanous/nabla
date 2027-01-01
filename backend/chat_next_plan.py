"""한도에 닿거나 거절된 대화를 다음 구독으로 잇는다(D849 · D906).

채팅 엔진은 한 차례가 요금제의 한도에 걸리거나 계정이 거절되어 끝나면 여기에 묻고(`begin`, 계약 4.14), 답이 있으면 같은 대화를 그 자리에서 이어 간다. 답이 없으면 예전처럼 풀릴 때까지 기다린다.
다 찼거나 회사가 거절한 계정의 에이전트에게 일을 맡기기 앞에서도 묻는다(D906). 답이 없으면 엔진은 맡기지 않는다.

- **돈이 새로 나가지 않는다.** 구독이라고 확인된 계정과 모델로만 간다(`spend_gate.classify_pair`). 모르는 것은 종량으로 보고 건너뛴다(D165).
- **찬 곳으로 되돌아가지 않는다.** 한도에 닿은 계정은 풀리는 때까지 적어 두고(`config/next-plans.json` 의 `limited`) 그동안 고르지 않는다. 모델 하나만 닫는 한도면 그 모델만이다.
- **특화 에이전트는 잠시만 옮긴다.** 로스터 문서와 설정은 그대로 두고 풀리는 때까지만 다른 계정으로 돈다(`stand_ins` · `laid_over`). 권한과 앱을 그대로 지키지 못하는 곳으로는 가지
  않는다(`agent_moves.plan`). 그 에이전트를 쓰는 다른 대화도 함께 옮겨 간다. 평범한 대화는 옮긴 모델에 머문다. 사람이 다시 고르면 된다.
- **Task 의 대화는 옮기지 않는다.** 사람이 승인 카드에서 본 에이전트와 모델로만 돈다(D551).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from backend import (
    agent_moves,
    app_delivery,
    atomic_io,
    audit,
    chat_engine,
    chat_engine_apps,
    chat_engines,
    chat_harness_agents,
    engine_threads,
    filelock,
    optional_modules,
    plan_terms,
    read_scope,
    roster,
    spend_gate,
    storage,
    usage,
)
from backend.chat_engine import EngineAgent, EngineError

FILE = "next-plans.json"
SCHEMA = 1
SETTING = "chat_next_plan"                       # Settings › Spend 의 스위치
MOVED = "chat.next_plan"                         # 감사 원장의 종류 - 대화 하나가 다른 구독으로 넘어갔다
FULL = 95.0                                      # 이만큼 쓴 창은 찬 것이다(`agent_profiles` 의 exhausted 와 같은 값)
SPENT = 99.0                                     # 이만큼 쓴 창은 다 쓴 것이라 풀릴 때까지 쓸 수 없다
UNSEEN = timedelta(hours=6)                      # 남은 양을 읽지 못해 어느 창인지 모르는 한도는 이만큼만 믿고 다시 해 본다
LONGEST = timedelta(days=32)                     # 어느 요금제의 창도 이보다 길지 않다
REFUSED = timedelta(hours=24)                    # 회사가 계정을 거절하면 언제 풀리는지 아무도 모른다 - 하루마다 다시 해 본다
TEXT_MAX = 4000


# ── 적어 두는 것 ─────────────────────────────────────────────────────────────
def _path() -> Path:
    return storage.root() / "config" / FILE


def _instant(value: Any) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else None
    except ValueError:
        return None
    return when if when is None or when.tzinfo is not None else when.replace(tzinfo=timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read() -> dict[str, dict[str, Any]]:
    """지금 유효한 `{limited, stand_ins}`. 때가 지난 줄은 없는 것이고, 읽을 수 없는 파일은 빈 것이다 - 에이전트는 제 계정으로 돌고 한도에 다시 닿으면 새로 적힌다."""
    try:
        doc = json.loads(atomic_io._retrying(_path().read_bytes).decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        doc = None
    doc = doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else {}
    now = _now()

    def alive(key: str) -> dict[str, Any]:
        rows = doc.get(key) if isinstance(doc.get(key), dict) else {}
        return {ident: row for ident, row in rows.items() if isinstance(row, dict) and (until := _instant(row.get("until"))) is not None and until > now}

    return {"limited": alive("limited"), "stand_ins": alive("stand_ins")}


def _change(edit: Callable[[dict[str, dict[str, Any]]], None]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(path.with_suffix(".lock")):
        doc = _read()
        edit(doc)
        atomic_io.write_json(path, {"schema": SCHEMA, **doc})


def switched_on() -> bool:
    return storage.app_settings().get(SETTING) is True


def standing() -> dict[str, dict[str, Any]]:
    """지금 다른 계정으로 도는 에이전트들 - id → 줄. 사람이 끄면 모두 곧바로 제 계정으로 돌아온다."""
    rows = _read()["stand_ins"]
    return rows if rows and switched_on() else {}


def _limited(limits: dict[str, Any], instance: str, model: Optional[str]) -> bool:
    row = limits.get(instance)
    return row is not None and (not isinstance(row.get("scope"), dict) or usage.window_applies(row["scope"], model))


# ── 잠시 다른 계정으로 도는 에이전트 ─────────────────────────────────────────────
def _runs_on(doc: dict[str, Any], base: Any) -> dict[str, Any]:
    """그 에이전트를 옮긴 것이 아직 맞는지 견주는 값 - 사람이 그 사이 모델이나 계정을 바꿨으면 바꾼 것이 이긴다."""
    return {"base": base, "engine": doc.get("engine"), "effort": (doc.get("harness") or {}).get("effort")}


def placed(doc: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """그 문서를 줄에 적힌 엔진 · 강도로 바꾼 사본. 나머지 칸은 그대로다."""
    harness = {key: value for key, value in (doc.get("harness") or {}).items() if key != "effort"}
    return {**doc, "engine": row["engine"], "capabilities": row.get("capabilities") or doc.get("capabilities"),
            "harness": {**harness, **({"effort": row["effort"]} if row.get("effort") else {})}}


def _holds(row: Any, doc: dict[str, Any], base: Any) -> bool:
    return isinstance(row, dict) and isinstance(row.get("engine"), dict) and row.get("instead") == _runs_on(doc, base)


def laid_over(own: EngineAgent, setting: dict[str, Any], row: Any, rows: dict[str, dict[str, Any]]) -> EngineAgent:
    """제 계정의 한도가 풀릴 때까지 다른 계정으로 도는 모습. 줄이 없거나 더는 맞지 않거나 거기서도 돌 수 없으면 제 모습 그대로다."""
    if not _holds(row, own.doc, setting.get("base_agent")):
        return own
    item = chat_engine._build(placed(own.doc, row), {**setting, "base_agent": row.get("base_agent")}, rows)
    if item.structural is not None or app_delivery.chat_key(item.summary) not in app_delivery.CHAT and chat_engine_apps.live_apps(own.agent_id, chat_engine_apps.access_of(own.ceiling)):
        return own
    item.own, item.own_until = own, row["until"]
    return item


def lead_on(doc: dict[str, Any], row: Any) -> dict[str, Any]:
    """설치된 에이전트가 이끄는 팀의 리더가 지금 도는 계정의 문서 - 대신 서는 계정이 없으면 제 문서 그대로다."""
    if not _holds(row, doc, doc["id"]):
        return doc
    base = roster.get_agent(row.get("base_agent"))
    return doc if base is None or roster.agent_class(base) != roster.BASE or base.get("enabled") is False else placed(base, row)


def lead_row(doc: dict[str, Any], place: "Place") -> dict[str, Any]:
    """설치된 에이전트가 이끄는 팀의 리더를 그 자리에 세우는 줄."""
    engine = {key: value for key, value in (place.doc.get("engine") or {}).items() if key not in ("submodel", "model_source")}
    return {"base_agent": place.doc["id"], "engine": {**engine, **({"submodel": place.model} if place.model else {})},
            "capabilities": place.doc.get("capabilities"), "effort": place.effort, "instead": _runs_on(doc, doc["id"])}


# ── 묻기(계약 4.14) ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Asked:
    thread: str
    instance: str
    agent: Optional[str]
    model: Optional[str]
    effort: Optional[str]
    plan_mode: bool
    started_at: Optional[datetime]
    reset_at: Optional[datetime]
    text: str
    account_version: Optional[str]
    refused: bool                                # 한도가 아니라 회사가 계정을 거절했다(구독이 끝남) - 창에는 나오지 않는다


class Place(NamedTuple):
    """이어 갈 수 있는 자리 하나."""
    instance: str
    doc: dict[str, Any]                          # 그 계정의 등록
    model: Optional[str]                         # 저장하는 말로 적은 모델 - None 이면 그 CLI 의 기본
    effort: Optional[str]
    order: tuple[Any, ...]


@dataclass(frozen=True)
class Seat:
    """한도에 닿은 차례가 돈 자리."""
    instance: str
    doc: dict[str, Any]
    model: Optional[str]
    effort: Optional[str]
    work: list[str]                              # 하는 일 - 다른 회사로 갈 때 모델을 고르는 재료
    account_version: Optional[str] = None        # 팀이면 팀의 이름으로 지은 지문
    key: Optional[str] = None                    # 에이전트로 돌았으면 대신 서는 줄의 이름
    home: Optional[str] = None                   # 그 에이전트의 제 계정
    written: Optional[dict[str, Any]] = None     # 그 이름으로 적혀 있던 줄
    standing: bool = False                       # 그 줄대로 이미 다른 계정에 서 있다
    move: Optional[Callable[[Place], dict[str, Any]]] = None       # 옮긴 모습(적을 줄) - 옮길 수 없으면 `EngineError`


def _asked(body: Any) -> Asked:
    body = chat_engine._object(body)
    slug = chat_engine._SLUG_RE
    instance = chat_engine._optional_text(body, "instanceId", chat_engine._INSTANCE_RE, "a provider instance id")
    if instance is None:
        raise chat_engine._invalid("instanceId must be a provider instance id")
    agent = body.get("agentId")
    if agent is not None and not chat_engine.is_listed_id(agent):
        raise chat_engine._invalid("agentId must name a specialized agent")
    whens = {}
    for key in ("startedAt", "resetAt"):
        whens[key] = _instant(body.get(key))
        if body.get(key) is not None and whens[key] is None:
            raise chat_engine._invalid(f"{key} must be an ISO 8601 time")
    text = body.get("text")
    return Asked(chat_engine._required_thread(body), instance, agent, chat_engine._optional_text(body, "model", slug, "a model name"),
                 chat_engine._optional_text(body, "effort", slug, "an effort level"), body.get("interactionMode") == "plan",
                 whens["startedAt"], whens["resetAt"], text[:TEXT_MAX] if isinstance(text, str) else "",
                 chat_engine._optional_text(body, "accountVersion", slug, "an account fingerprint"), body.get("refused") is True)


def begin(body: Any) -> dict[str, Any]:
    """한도에 닿은 차례를 어디서 이을지 - `{next: {instanceId, model, effort} | null, why, from, to}`. `next` 가 없으면 `why` 가 까닭의 낱말이다."""
    asked = _asked(body)
    if not switched_on():
        return _stay("off")
    if _of_a_task(asked.thread):
        return _stay("task")
    with read_scope.scope():
        seat = _seat(asked)
        if seat is None:
            return _stay("unknown")
        if asked.account_version is None and seat.standing and asked.started_at is not None and (_instant(seat.written.get("at")) or asked.started_at) > asked.started_at:
            return _answer(asked, seat.home, seat.instance)      # 옛 엔진은 차례가 도는 동안 다른 대화가 먼저 옮겼는지 시각으로 가른다
        changed = asked.agent is not None and asked.account_version is not None and asked.account_version != seat.account_version
        ran = _opened_seat(asked) if changed else seat
        before = ran.instance if ran else None
        snap = _snapshot()
        limit = _limit(ran, asked, snap) if ran else None
        if limit is not None:
            _change(lambda doc: doc["limited"].update({before: limit}))
        elif not changed:
            return _stay("not_confirmed", seat)
        limits = _read()["limited"]
        if changed and not _limited(limits, seat.instance, seat.model):
            return _answer(asked, before, seat.instance)
        current_limit = limits[seat.instance] if changed else limit
        for place in _places(seat, asked, limits, snap):
            if seat.move is None:
                return _answer(asked, before, place.instance, place)
            try:
                row = seat.move(place)
            except EngineError:
                continue                                        # 거기서는 이 에이전트의 권한이나 앱을 지키지 못한다
            until = seat.written["until"] if seat.standing else current_limit["until"]       # 돌아갈 때는 늘 제 계정이 풀리는 때다
            _stand_in(seat.key, {"until": until, "at": _now().isoformat(), **row}, seat.written)
            break
        else:
            return _stay("no_room", seat)
    with read_scope.scope():                                    # 방금 적은 줄로 다시 읽는다
        moved = _seat(asked)
        return _answer(asked, before, moved.instance) if moved is not None and moved.standing else _stay("unknown", seat)


def _stay(why: str, seat: Optional[Seat] = None) -> dict[str, Any]:
    return {"next": None, "why": why, "from": _called(chat_engines.display_name(seat.instance)) if seat else None, "to": None}


def _called(name: str) -> str:
    """대화가 부르는 이름 - 엔진 화면은 기본 `Claude` 를 `Claude Code` 로 적는다(`nablaComposer.logic.ts`)."""
    return chat_engines.PRODUCT_NAMES["claudeAgent"] if name == "Claude" else name


def _answer(asked: Asked, before: Optional[str], after: str, place: Optional[Place] = None) -> dict[str, Any]:
    if place is None:
        item = chat_engine.find(asked.agent)
        chosen = {"instanceId": item.summary["instanceId"], "model": item.summary["model"], "effort": item.summary["effort"]}
    else:
        chosen = {"instanceId": place.instance, **_said_in_chat(place)}
    name = chat_engines.display_namer()
    left, joined = _called(name(before)) or None, _called(name(after))
    why = "turned this account away" if asked.refused else "is at its limit"
    who = "This agent" if asked.agent else "This chat"
    audit.record(MOVED, f"{left or 'This plan'} {why}. {who} goes on with {joined if joined != left else 'another model'}",
                 agent=asked.agent, detail={"threadId": asked.thread, "from": left, "to": joined, "model": chosen["model"]})
    return {"next": chosen, "why": None, "from": left, "to": joined}


def _said_in_chat(place: Place) -> dict[str, Optional[str]]:
    """저장하는 말의 모델을 엔진이 부르는 말로."""
    found = _named(place.doc, place.model)
    return {"model": found.chat_id, "effort": place.effort or found.effort} if found is not None else {"model": place.model, "effort": place.effort}


def _named(doc: dict[str, Any], model: Optional[str]) -> Optional[chat_harness_agents.Named]:
    """모델을 두 이름으로 부르는 CLI(Antigravity)의 그 모델 - 이름이 하나뿐인 CLI 면 None."""
    return chat_harness_agents.find(roster.model_row((doc.get("engine") or {}).get("model_id")), model)


def _of_a_task(thread: str) -> bool:
    found, record = engine_threads.admission_record(thread)
    return found == "broken" or (record is not None and record["caller"]["kind"] == "task") or engine_threads.read_lineage(thread)[0] != "absent"


def _snapshot() -> dict[str, Any]:
    from backend import agent_profiles

    return agent_profiles.snapshot_data(usage_snapshot=usage.snapshot(), outcomes={})


# ── 어디서 돌았나 ─────────────────────────────────────────────────────────────
def _account(instance: Optional[str]) -> Optional[dict[str, Any]]:
    """엔진이 부르는 계정의 이름 → 그 등록. 사람이 Chat 에 따로 더한 것은 Nabla 가 아는 계정이 아니다."""
    row = next((row for row in chat_engines._accounts()[2].values() if instance and row["instanceId"] == instance and row["live"]), None)
    return roster.get_agent(row["agentId"]) if row is not None else None


def _instance_of(item: EngineAgent) -> Optional[str]:
    """그 에이전트가 도는 계정을 엔진이 부르는 이름."""
    driver, home = item.summary["baseDriver"], item.summary["homePath"]
    vendor = next((vendor for vendor, name in chat_engine.DRIVERS.items() if name == driver), None)
    if home is None or vendor and chat_engines._same_folder(home, chat_engines._default_home(vendor)):
        return driver
    return next((row["instanceId"] for row in chat_engines._accounts()[1] if row["driver"] == driver and chat_engines._same_folder(row["home"], home)), None)


def _opened_seat(asked: Asked) -> Optional[Seat]:
    """세션이 열릴 때 쓴 계정. 등록을 지웠거나 폴더를 바꿔 지문이 사라졌으면 짐작하지 않는다."""
    for row in chat_engines._accounts()[2].values():
        if row["instanceId"] is None:
            continue
        account, driver = row["agentId"], row["driver"]
        if chat_engine.account_version(asked.agent, driver, account, row["home"]) == asked.account_version:
            return _run_seat(asked, row["instanceId"], roster.get_agent(account))
        # 기본 폴더를 명시한 등록은 팀 리더의 목록에는 None, 특화 에이전트의 목록에는 그 경로가 들어간다.
        if row["home"] is None and driver in chat_engine.DRIVERS.values():
            doc = roster.get_agent(account)
            vendor = chat_engine._vendor_of(doc)
            if vendor in chat_engine.DRIVERS:
                home, _ = chat_engine._home_of(doc, vendor)
                if home and chat_engine.account_version(asked.agent, driver, account, home) == asked.account_version:
                    return _run_seat(asked, row["instanceId"], doc)
    return None


def _run_seat(asked: Asked, instance: str, doc: Optional[dict[str, Any]]) -> Optional[Seat]:
    if doc is None:
        return None
    found = _named(doc, asked.model)
    return Seat(instance, doc, found.name if found else asked.model, asked.effort, [asked.text])


def _seat(asked: Asked) -> Optional[Seat]:
    if asked.agent is None:
        return _run_seat(asked, asked.instance, _account(asked.instance))
    item = chat_engine.find(asked.agent)
    if item is None or item.assistant is not None or item.summary["instanceId"] != asked.instance:
        return None
    instance = _instance_of(item)
    doc = _account(instance)
    if doc is None:
        return None
    found = _named(doc, item.summary["model"])
    here = {"instance": instance, "doc": doc, "model": found.name if found else item.summary["model"], "effort": item.summary["effort"],
            "account_version": item.summary["accountVersion"]}
    rows = _read()["stand_ins"]
    if item.team is not None:
        from backend import chat_engine_leads

        lead = chat_engine_leads.lead_of(item)
        if lead is None:
            return None
        if roster.agent_class(lead.doc) == roster.BASE:
            row = rows.get(item.agent_id)
            home = (chat_engines._accounts()[2].get(lead.doc["id"]) or {}).get("instanceId")
            return Seat(**here, work=[item.summary["description"], asked.text], key=item.agent_id, home=home, written=row,
                        standing=lead_on(lead.doc, row) is not lead.doc, move=lead.moved_to)
        item = chat_engine.find(lead.doc["id"])                  # 특화 에이전트가 이끄는 팀이면 그 에이전트를 옮긴다
        if item is None:
            return None
    own = item.own or item
    if agent_moves.movable(own) is not None:
        return None
    setting = chat_engine.read_settings().get(own.agent_id) or {}
    return Seat(**here, work=agent_moves.work_of(own), key=own.agent_id, home=_instance_of(own), written=rows.get(own.agent_id), standing=item.own is not None,
                move=lambda place: _moved(own, setting, place))


def _moved(own: EngineAgent, setting: dict[str, Any], place: Place) -> dict[str, Any]:
    """특화 에이전트를 그 자리로 옮긴 줄 - 계정을 옮길 때(D848)와 같은 검사를 지난다."""
    move = agent_moves.plan(own, setting, place.doc["id"], model=place.model, effort=place.effort, pick=lambda *_: (None, None))
    return {"base_agent": place.doc["id"], "engine": move.after["engine"], "capabilities": move.after.get("capabilities"),
            "effort": move.effort, "instead": _runs_on(own.doc, setting.get("base_agent"))}


def _stand_in(key: str, row: dict[str, Any], written: Optional[dict[str, Any]]) -> None:
    def edit(doc: dict[str, dict[str, Any]]) -> None:
        if doc["stand_ins"].get(key) == written:                 # 같은 에이전트의 다른 대화가 그 사이 먼저 옮겼으면 그것을 따른다
            doc["stand_ins"][key] = row

    _change(edit)


# ── 정말 한도인가, 언제 풀리나 ────────────────────────────────────────────────────
def _windows(doc: dict[str, Any], snap: dict[str, Any]) -> list[dict[str, Any]]:
    row = next((row for row in snap["usage_snapshot"].get("agents") or [] if row.get("id") == doc["id"]), {})
    return [window for window in (row.get("quota") or {}).get("all_windows") or [] if isinstance(window.get("percent"), (int, float))]


def _limit(seat: Seat, asked: Asked, snap: dict[str, Any]) -> Optional[dict[str, Any]]:
    """`{until, scope}`. 회사가 풀리는 때를 말했으면 한도이고, 말하지 않았으면 남은 양을 읽어 확인한다 - 잠깐 몰린 것(429)을 한도로 적어 하루 종일 피하지 않는다."""
    now, reset_at = _now(), asked.reset_at
    if asked.refused:
        return {"until": (now + REFUSED).isoformat(), "scope": None}
    windows = [{**window, "ends": ends} for window in _windows(seat.doc, snap) if (ends := _instant(window.get("resets_at"))) is not None and ends > now]
    full = [window for window in windows if window["percent"] >= FULL and usage.window_applies(window, seat.model)]
    ends = [window["ends"] for window in full if window["percent"] >= SPENT]
    if reset_at is not None and reset_at > now:
        ends.append(reset_at if full else min(reset_at, now + UNSEEN))
    elif not ends:
        ends = sorted(window["ends"] for window in full)[:1]
    if not ends:
        return None
    # 모델 하나의 창만 찼고 모두가 나눠 쓰는 창은 남았으면 그 모델만 막힌 것이다 - 같은 계정의 다른 모델로 이을 수 있다
    scoped = [window for window in full if window.get("scope_model") or window.get("scope_families")]
    shared = [window for window in windows if usage.window_applies(window, None)]
    only = scoped[0] if scoped and shared and all(window["percent"] < FULL for window in shared) else None
    return {"until": min(max(ends), now + LONGEST).isoformat(), "scope": {key: only.get(key) for key in ("scope_model", "scope_families")} if only else None}


# ── 어디로 가나 ──────────────────────────────────────────────────────────────
def _places(seat: Seat, asked: Asked, limits: dict[str, Any], snap: dict[str, Any]) -> list[Place]:
    """이어 갈 자리들, 앞이 낫다. 같은 회사의 다른 계정(같은 모델) → 같은 회사의 다른 모델 → 다른 회사(그 일을 잘하는 차례)이고, 거의 다 쓴 계정은 맨 뒤다."""
    home = (seat.doc.get("engine") or {}).get("model_id")
    accounts = _open_accounts(asked)
    abroad = [doc for doc in accounts.values() if (doc.get("engine") or {}).get("model_id") != home]
    picked = _picks(seat, abroad, snap)
    out: list[Place] = []
    for instance, doc in accounts.items():
        same = doc not in abroad
        allowed = _allows(instance, doc, limits)
        model, effort = (seat.model, seat.effort) if same else picked.get(doc["id"], (0, *_default_of(doc)))[1:]
        kept = allowed(model, effort)
        if not kept:
            other = _pick_among(seat, doc, snap, allowed)
            if other is None:
                continue
            model, effort = other
        state, left = _room(doc, model, snap)
        if state == "exhausted":
            continue
        rank = (0 if kept else 1) if same else 2
        out.append(Place(instance, doc, model, effort, (state == "critical", rank, picked[doc["id"]][0] if doc["id"] in picked else math.inf, state == "unknown", -(left or 0.0))))
    return sorted(out, key=lambda place: place.order)


def _open_accounts(asked: Asked) -> dict[str, dict[str, Any]]:
    """지금 Chat 에서 쓸 수 있는 계정들 - 엔진이 부르는 이름 → 등록. 사람이 Chat 에서 끈 계정, 로그인이 필요한 계정은 없다. 사람이 직접 쓰는 것만 허락하는 요금제로는 Nabla 가 스스로 옮기지 않는다(D863)."""
    drivers = chat_engine.OVERLAY_BASE_DRIVERS if asked.agent is not None else None
    if asked.plan_mode:
        drivers = tuple(chat_engine.DRIVERS.values())            # 계획만 세우는 대화는 그것을 지키는 CLI 로만 간다
    out: dict[str, dict[str, Any]] = {}
    for row in chat_engines.chat_installed():
        if row["refusal"] is None and row["instanceId"] not in out and (drivers is None or row["driver"] in drivers):
            doc = roster.get_agent(row["agentId"])
            if doc is not None and plan_terms.interactive_only(doc) is None:
                out[row["instanceId"]] = doc
    return out


def _allows(instance: str, doc: dict[str, Any], limits: dict[str, Any]) -> Callable[[Optional[str], Optional[str]], bool]:
    """그 계정에서 이 모델로 돌아도 되는가 - 한도에 닿지 않았고 구독 안이다."""
    entry = roster.model_entry(doc)

    def allowed(model: Optional[str], effort: Optional[str] = None) -> bool:
        if entry is None:
            return False
        name = spend_gate.effective_model(entry, model, own_setup=True)
        pair = spend_gate.make_pair(agent_id=doc["id"], harness=entry.get("id"), model=name, effort=effort)
        return not _limited(limits, instance, name) and spend_gate.classify_pair(pair, entry)["class"] == spend_gate.SUBSCRIPTION

    return allowed


def _default_of(doc: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    target = chat_engine.basic_target(doc)
    return target["model"], target["effort"]


def _room(doc: dict[str, Any], model: Optional[str], snap: dict[str, Any]) -> tuple[str, Optional[float]]:
    from backend import agent_profiles

    runs = {**doc, "engine": {**(doc.get("engine") or {}), **({"submodel": model} if model else {})}}
    section = agent_profiles._build_capacity_section(runs, roster.model_entry(doc) or {}, snap, computed_at=str(snap["usage_snapshot"].get("as_of")))
    return section["state"], section["remaining_percent"]


def _cells(seat: Seat, docs: list[dict[str, Any]], snap: dict[str, Any]) -> list[Any]:
    """그 계정들에서 이 일을 맡을 모델과 강도, 나은 차례로. 고르는 모듈이 없는 설치에서는 빈 목록이다."""
    if not docs or not optional_modules.present("backend.selection"):
        return []
    building = optional_modules.lazy("backend.selection.building")
    answer = building.cells(building.fields_in(seat.work), agents=[doc["id"] for doc in docs], stakes="critical" if _at_the_top(seat) else None, snapshot=snap)
    return answer.cells if answer is not None else []


def _at_the_top(seat: Seat) -> bool:
    return agent_moves.at_the_top((seat.doc.get("engine") or {}).get("model_id"), seat.model, seat.effort)


def _picks(seat: Seat, docs: list[dict[str, Any]], snap: dict[str, Any]) -> dict[str, tuple[int, Optional[str], Optional[str]]]:
    return {cell.agent: (index, cell.model, cell.effort) for index, cell in enumerate(_cells(seat, docs, snap))}


def _pick_among(seat: Seat, doc: dict[str, Any], snap: dict[str, Any], allowed: Callable[..., bool]) -> Optional[tuple[Optional[str], Optional[str]]]:
    """그 계정에서 돌아도 되는 모델들 가운데 이 일에 맞는 것 - 하나도 없으면 None."""
    model_id = (doc.get("engine") or {}).get("model_id")
    row = next((row for row in snap.get("models") or [] if row.get("id") == model_id), None)
    names = [name for name in (row or {}).get("submodels") or [] if isinstance(name, str) and name not in ((row or {}).get("retire_after") or {}) and allowed(name)]
    if not names:
        return None
    bare = {key: value for key, value in (doc.get("engine") or {}).items() if key != "submodel"}
    only = {**snap, "agents": [{**doc, "engine": {**bare, "submodel": names[0]}}], "models": [{**row, "submodels": names, "cli_model": names[0]}]}
    cells = _cells(seat, [doc], only)
    if cells:
        return cells[0].model, cells[0].effort
    model, effort = _default_of(doc)
    return (model, effort) if model in names else None

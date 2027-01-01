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

import contextlib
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


def _read_doc(path: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    """지금 유효한 `{limited, stand_ins, reopened}`. 때가 지난 줄은 없는 것이고, 읽을 수 없는 파일은 빈 것이다 - 에이전트는 제 계정으로 돌고 한도에 다시 닿으면 새로 적힌다."""
    target = _path() if path is None else path
    try:
        doc = json.loads(atomic_io._retrying(target.read_bytes).decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        doc = None
    doc = doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else {}
    now = _now()

    def alive(key: str) -> dict[str, Any]:
        rows = doc.get(key) if isinstance(doc.get(key), dict) else {}
        return {ident: row for ident, row in rows.items() if isinstance(row, dict) and (until := _instant(row.get("until"))) is not None and until > now}

    return {"limited": alive("limited"), "stand_ins": alive("stand_ins"), "reopened": alive("reopened")}


def _read() -> dict[str, dict[str, Any]]:
    """지금 유효한 `{limited, stand_ins}`. 때가 지난 줄은 없는 것이고, 읽을 수 없는 파일은 빈 것이다 - 에이전트는 제 계정으로 돌고 한도에 다시 닿으면 새로 적힌다."""
    doc = _read_doc()
    return {"limited": doc["limited"], "stand_ins": doc["stand_ins"]}


def _change_doc(edit: Callable[[dict[str, dict[str, Any]]], Any], path: Optional[Path] = None) -> None:
    target = _path() if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(target.with_suffix(".lock")):
        doc = _read_doc(target)
        if edit(doc) is False:
            return
        out: dict[str, Any] = {"schema": SCHEMA, "limited": doc["limited"], "stand_ins": doc["stand_ins"]}
        if doc["reopened"]:
            out["reopened"] = doc["reopened"]
        atomic_io.write_json(target, out)


def _change(edit: Callable[[dict[str, dict[str, Any]]], Any]) -> None:
    _change_doc(edit)


def switched_on() -> bool:
    return storage.app_settings().get(SETTING) is True


def _instance_agents() -> dict[str, set[str]]:
    """엔진이 부르는 계정 이름 → 그 계정에 속한 로스터 기본 에이전트 id 들."""
    out: dict[str, set[str]] = {}
    for aid, row in chat_engines._accounts(assess_setup=False)[2].items():
        if row.get("live") and isinstance(row.get("instanceId"), str):
            out.setdefault(row["instanceId"], set()).add(aid)
    return out


def _refused_by_engine(agent_ids: set[str], closed: dict[str, dict[str, Any]]) -> bool:
    return any(isinstance(closed.get(aid), dict) and closed[aid].get("why") == "refused" for aid in agent_ids)


_REFUSAL_KEYS = ("refused", "home", "refused_at", "by_usage")


def _usage_read(agent_ids: set[str], usage_snap: dict[str, Any]) -> tuple[Optional[datetime], list[dict[str, Any]]]:
    """그 계정의 사용량이 성공적으로 읽힌 가장 늦은 시각과 창 목록. 읽히지 않았으면 `(None, [])`."""
    latest: Optional[datetime] = None
    found: list[dict[str, Any]] = []
    for row in usage_snap.get("agents") or []:
        if not isinstance(row, dict) or row.get("id") not in agent_ids:
            continue
        quota = row.get("quota")
        if not isinstance(quota, dict) or (quota.get("known") is not True and quota.get("base_fresh") is not True):
            continue
        windows = quota.get("all_windows")
        if not isinstance(windows, list):
            continue
        valid = [w for w in windows if isinstance(w, dict) and isinstance(w.get("percent"), (int, float))]
        if not valid:
            continue
        when = _instant(quota.get("as_of"))
        if when is not None and (latest is None or when > latest):
            latest, found = when, valid
    return latest, found


def _stand_in_home_model(row: Any) -> Optional[str]:
    """대신 서는 에이전트 · 팀이 제 계정에서 쓰는 모델. 알 수 없으면 None(공통 창만 본다)."""
    if not isinstance(row, dict):
        return None
    instead = row.get("instead")
    if not isinstance(instead, dict):
        return None
    engine = instead.get("engine")
    if isinstance(engine, dict) and isinstance(engine.get("submodel"), str) and engine["submodel"]:
        return engine["submodel"]
    base = instead.get("base")
    doc = roster.get_agent(base) if isinstance(base, str) and base else None
    if doc is None:
        return None
    base_engine = doc.get("engine")
    if isinstance(base_engine, dict) and isinstance(base_engine.get("submodel"), str) and base_engine["submodel"]:
        return base_engine["submodel"]
    entry = roster.model_entry(doc) or {}
    return entry.get("cli_model") or entry.get("default_submodel") or None


def _as_quota_stand_in(row: dict[str, Any], until: str) -> dict[str, Any]:
    """거절 때문에 대신 서던 줄을 `until` 까지의 한도 대신 서기 줄로 바꾼다."""
    return {**{k: v for k, v in row.items() if k not in _REFUSAL_KEYS}, "until": until}


def _stand_in_refusal(row: Any, limited: dict[str, Any]) -> Optional[tuple[str, datetime, bool]]:
    """대신 서기 줄이 거절 때문이면 `(제 계정 instance, 거절 시각, 사용량으로 풀 수 있는가)`, 아니면 None.
    제 계정에 거절이 아닌 한도 기록이 살아 있으면 거절 복구 대상이 아니다."""
    if not isinstance(row, dict) or row.get("refused") is not True:
        return None
    home, at = row.get("home"), _instant(row.get("refused_at"))
    if not isinstance(home, str) or not home or at is None:
        return None
    by_usage = row.get("by_usage") is not False
    lim = limited.get(home)
    if isinstance(lim, dict):
        if lim.get("refused") is not True:
            if _limited(limited, home, _stand_in_home_model(row)):
                return None
        else:
            lim_at = _instant(lim.get("at"))
            if lim_at is not None and lim_at > at:
                at = lim_at
            if lim.get("by_usage") is False:
                by_usage = False
    return home, at, by_usage


def _recover_from_usage(doc: dict[str, dict[str, Any]], usage_snap: Optional[dict[str, Any]] = None) -> dict[str, dict[str, Any]]:
    """거절된 뒤에 사용량이 다시 읽힌 계정은 하루를 기다리지 않고 거절을 푼다(D906).
    다시 읽힌 사용량의 창이 다 차 있으면 풀리는 때까지 한도로 다루고, 사용량을 읽지 못하면 지금 자리를 유지한다."""
    candidates: set[str] = set()
    for inst, row in doc["limited"].items():
        if row.get("refused") is True and row.get("by_usage") is not False and _instant(row.get("at")) is not None:
            candidates.add(inst)
    for row in doc["stand_ins"].values():
        info = _stand_in_refusal(row, doc["limited"])
        if info is not None and info[2]:
            candidates.add(info[0])
    if not candidates:
        return doc
    if usage_snap is None:
        try:
            snap = usage.snapshot(cached_only=True)
        except Exception:
            return doc
    else:
        snap = usage_snap
    if not isinstance(snap, dict):
        return doc
    by_instance = _instance_agents()
    closed = chat_engines.closed_accounts()
    reads: dict[str, tuple[datetime, list[dict[str, Any]]]] = {}
    for inst in candidates:
        aids = by_instance.get(inst)
        if not aids or _refused_by_engine(aids, closed):
            continue
        when, windows = _usage_read(aids, snap)
        if when is not None:
            reads[inst] = (when, windows)
    if not reads:
        return doc
    now = _now()
    limited_actions: dict[str, tuple[datetime, Optional[dict[str, Any]]]] = {}
    for inst, row in doc["limited"].items():
        if inst in reads and row.get("refused") is True and row.get("by_usage") is not False:
            at = _instant(row.get("at"))
            if at is not None and reads[inst][0] > at:
                limited_actions[inst] = (reads[inst][0], _account_limit(reads[inst][1], now))
    effective_limited = dict(doc["limited"])
    for inst, (_, quota_lim) in limited_actions.items():
        if quota_lim is None:
            effective_limited.pop(inst, None)
        else:
            effective_limited[inst] = quota_lim
    stand_in_actions: dict[str, tuple[str, datetime, Optional[str]]] = {}
    for key, row in doc["stand_ins"].items():
        info = _stand_in_refusal(row, doc["limited"])
        if info is not None and info[2] and info[0] in reads and reads[info[0]][0] > info[1]:
            home = info[0]
            read_at, windows = reads[home]
            model = _stand_in_home_model(row)
            quota_lim = _window_limit(windows, model, now, assume_unseen=True)
            if quota_lim is None and _limited(effective_limited, home, model):
                quota_lim = effective_limited[home]
            stand_in_actions[key] = (home, read_at, quota_lim["until"] if quota_lim is not None else None)
    if not limited_actions and not stand_in_actions:
        return doc

    def apply(target: dict[str, dict[str, Any]]) -> bool:
        changed = False
        prev_limited = dict(target["limited"])
        for inst, (read_at, quota_lim) in limited_actions.items():
            row = target["limited"].get(inst)
            if (isinstance(row, dict) and row.get("refused") is True and row.get("by_usage") is not False
                    and (at := _instant(row.get("at"))) is not None and read_at > at):
                if quota_lim is None:
                    target["limited"].pop(inst, None)
                else:
                    target["limited"][inst] = quota_lim
                target["reopened"][inst] = {"until": row["until"], "refused_at": row["at"]}
                changed = True
        for key, (home, read_at, quota_until) in stand_in_actions.items():
            row = target["stand_ins"].get(key)
            info = _stand_in_refusal(row, prev_limited)
            if info is not None and info[0] == home and info[2] and read_at > info[1]:
                if quota_until is None:
                    target["stand_ins"].pop(key, None)
                else:
                    target["stand_ins"][key] = _as_quota_stand_in(row, quota_until)
                    if home not in target["limited"] and (acct_lim := _account_limit(reads[home][1], now)) is not None:
                        target["limited"][home] = acct_lim
                if home not in target["reopened"]:
                    target["reopened"][home] = {"until": row["until"], "refused_at": row["refused_at"]}
                changed = True
        return changed

    result: Optional[dict[str, dict[str, Any]]] = None

    def edit(live: dict[str, dict[str, Any]]) -> bool:
        nonlocal result
        changed = apply(live)
        result = live
        return changed

    with contextlib.suppress(OSError):
        _change_doc(edit)
    if result is not None:
        return result
    fallback = {k: dict(v) for k, v in doc.items()}
    apply(fallback)
    return fallback


def _turn_account_instance(instance_id: str, driver: Optional[str], agent_id: Optional[str], path: Path) -> Optional[str]:
    """끝난 차례가 실제로 돈 계정의 엔진 이름. 특화 에이전트·팀이면 지금 그 에이전트가 서 있는 계정이다."""
    if agent_id is None:
        return None if instance_id.startswith(chat_engine.NABLA_INSTANCE_PREFIX) else instance_id
    if not chat_engines._same_folder(str(path.parent), str(_path().parent)):
        return None
    item = chat_engine.find(agent_id)
    if item is None or item.assistant is not None:
        return None
    if driver is not None and item.summary.get("baseDriver") != driver:
        return None
    return _instance_of(item)


def note_completed_turn(
    instance_id: str,
    *,
    driver: Optional[str] = None,
    agent_id: Optional[str] = None,
    started_at: Optional[datetime] = None,
    data_root: Optional[Path] = None,
) -> bool:
    """거절된 뒤에 시작해 끝까지 간 차례는 그 계정이 다시 답한다는 증거다(D906). 거절과 그 거절 때문에 대신 서던 에이전트를 푼다."""
    if started_at is None or not isinstance(instance_id, str) or not instance_id:
        return False
    started = started_at if started_at.tzinfo is not None else started_at.replace(tzinfo=timezone.utc)
    path = _path() if data_root is None else (Path(data_root) / "config" / FILE)
    if not path.is_file():
        return False
    doc = _read_doc(path)
    if not (
        any(row.get("refused") is True for row in doc["limited"].values())
        or any(row.get("refused") is True for row in doc["stand_ins"].values())
        or doc["reopened"]
    ):
        return False
    account_instance = _turn_account_instance(instance_id, driver, agent_id, path)
    if account_instance is None:
        return False
    lim_row = doc["limited"].get(account_instance)
    lim_hit = isinstance(lim_row, dict) and lim_row.get("refused") is True and (at := _instant(lim_row.get("at"))) is not None and started > at
    stand_hit = any(
        (info := _stand_in_refusal(row, doc["limited"])) is not None and info[0] == account_instance and started > info[1]
        for row in doc["stand_ins"].values()
    )
    reopen_row = doc["reopened"].get(account_instance)
    reopen_hit = isinstance(reopen_row, dict) and ((ref_at := _instant(reopen_row.get("refused_at"))) is None or started > ref_at)
    if not (lim_hit or stand_hit or reopen_hit):
        return False

    changed = False

    def edit(live: dict[str, dict[str, Any]]) -> bool:
        nonlocal changed
        prev_limited = dict(live["limited"])
        lim = live["limited"].get(account_instance)
        if isinstance(lim, dict) and lim.get("refused") is True:
            at = _instant(lim.get("at"))
            if at is not None and started > at:
                live["limited"].pop(account_instance, None)
                changed = True
        for key in list(live["stand_ins"]):
            info = _stand_in_refusal(live["stand_ins"].get(key), prev_limited)
            if info is not None and info[0] == account_instance and started > info[1]:
                live["stand_ins"].pop(key, None)
                changed = True
        reopened = live["reopened"].get(account_instance)
        if isinstance(reopened, dict):
            refused_at = _instant(reopened.get("refused_at"))
            if refused_at is None or started > refused_at:
                live["reopened"].pop(account_instance, None)
                changed = True
        return changed

    with contextlib.suppress(OSError):
        _change_doc(edit, path)
    return changed


def standing() -> dict[str, dict[str, Any]]:
    """지금 다른 계정으로 도는 에이전트들 - id → 줄. 사람이 끄면 모두 곧바로 제 계정으로 돌아온다."""
    if not switched_on():
        return {}
    doc = _read_doc()
    if not doc["stand_ins"]:
        return {}
    return _recover_from_usage(doc)["stand_ins"]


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


def _seat_limit(seat: Seat, limits: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    return (
        limits.get(seat.instance)
        or _window_limit(_windows(seat.doc, snap), seat.model, _now(), assume_unseen=True)
        or {"until": (_now() + UNSEEN).isoformat(), "scope": None}
    )


def _same_placement(a: Any, b: Any) -> bool:
    return (
        isinstance(a, dict)
        and isinstance(b, dict)
        and a.get("base_agent") == b.get("base_agent")
        and a.get("engine") == b.get("engine")
        and a.get("instead") == b.get("instead")
    )


def _move_seat(
    seat: Seat,
    asked: Asked,
    before: Optional[str],
    limits: dict[str, Any],
    snap: dict[str, Any],
    current_limit: dict[str, Any],
    written: Optional[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    for place in _places(seat, asked, limits, snap):
        if seat.move is None:
            return _answer(asked, before, place.instance, place)
        try:
            row = seat.move(place)
        except EngineError:
            continue                                        # 거기서는 이 에이전트의 권한이나 앱을 지키지 못한다
        until = written["until"] if seat.standing and isinstance(written, dict) else current_limit["until"]       # 돌아갈 때는 늘 제 계정이 풀리는 때다
        refusal = _stand_in_refusal_fields(written if seat.standing else None, seat, current_limit)
        _stand_in(seat.key, {"until": until, "at": _now().isoformat(), **refusal, **row}, written if seat.standing else seat.written)
        return None
    return _stay("no_room", seat)


def begin(body: Any) -> dict[str, Any]:
    """한도에 닿은 차례를 어디서 이을지 - `{next: {instanceId, model, effort} | null, why, from, to}`. `next` 가 없으면 `why` 가 까닭의 낱말이다."""
    asked = _asked(body)
    if not switched_on():
        return _stay("off")
    if _of_a_task(asked.thread):
        return _stay("task")
    returned_home = False
    with read_scope.scope():
        seat = _seat(asked)
        if seat is None:
            return _stay("unknown")
        if asked.account_version is None and seat.standing and asked.started_at is not None and (_instant(seat.written.get("at")) or asked.started_at) > asked.started_at:
            return _answer(asked, seat.home, seat.instance)      # 옛 엔진은 차례가 도는 동안 다른 대화가 먼저 옮겼는지 시각으로 가른다
        changed = asked.agent is not None and asked.account_version is not None and asked.account_version != seat.account_version
        ran = _opened_seat(asked) if changed else seat
        before = ran.instance if ran else None
        asked_at = _now()
        snap = _snapshot()
        reopened = _read_doc()["reopened"]
        limit = _limit(ran, asked, snap, asked_at=asked_at, reopened=reopened) if ran else None
        if limit is not None:
            _record_limit(before, limit)
        elif not changed:
            return _stay("not_confirmed", seat)
        after = _recover_from_usage(_read_doc(), snap["usage_snapshot"])
        limits = after["limited"]
        if seat.standing and seat.key not in after["stand_ins"]:
            returned_home = True
        else:
            if changed and not _limited(limits, seat.instance, seat.model) and _room(seat.doc, seat.model, snap)[0] != "exhausted":
                return _answer(asked, before, seat.instance)
            current_limit = _seat_limit(seat, limits, snap) if changed else limit
            live_written = after["stand_ins"].get(seat.key) if seat.standing else None
            written = live_written if _same_placement(live_written, seat.written) else seat.written
            done = _move_seat(seat, asked, before, limits, snap, current_limit, written)
            if done is not None:
                return done
    if returned_home:
        with read_scope.scope():
            moved = _seat(asked)
            if moved is None:
                return _stay("unknown", seat)
            if not _limited(limits, moved.instance, moved.model) and _room(moved.doc, moved.model, snap)[0] != "exhausted":
                return _answer(asked, before, moved.instance)
            done = _move_seat(moved, asked, before, limits, snap, _seat_limit(moved, limits, snap), moved.written)
            if done is not None:
                return done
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


def _record_limit(instance: str, limit: dict[str, Any]) -> None:
    def edit(doc: dict[str, dict[str, Any]]) -> None:
        doc["limited"][instance] = limit
        doc["reopened"].pop(instance, None)
        if limit.get("refused") is not True:
            for key, row in list(doc["stand_ins"].items()):
                if isinstance(row, dict) and row.get("refused") is True and row.get("home") == instance:
                    if _limited({instance: limit}, instance, _stand_in_home_model(row)):
                        doc["stand_ins"][key] = _as_quota_stand_in(row, limit["until"])

    _change_doc(edit)


def _stand_in_refusal_fields(written: Optional[dict[str, Any]], seat: Seat, current_limit: dict[str, Any]) -> dict[str, Any]:
    if seat.standing:
        return {k: written[k] for k in _REFUSAL_KEYS if k in (written or {})}
    if current_limit.get("refused") is True and seat.home:
        fields: dict[str, Any] = {"refused": True, "home": seat.home, "refused_at": current_limit["at"]}
        if current_limit.get("by_usage") is False:
            fields["by_usage"] = False
        return fields
    return {}


def _stand_in(key: str, row: dict[str, Any], written: Optional[dict[str, Any]]) -> None:
    def edit(doc: dict[str, dict[str, Any]]) -> None:
        if doc["stand_ins"].get(key) == written:                 # 같은 에이전트의 다른 대화가 그 사이 먼저 옮겼으면 그것을 따른다
            doc["stand_ins"][key] = row

    _change(edit)


# ── 정말 한도인가, 언제 풀리나 ────────────────────────────────────────────────────
def _windows(doc: dict[str, Any], snap: dict[str, Any]) -> list[dict[str, Any]]:
    row = next((row for row in snap["usage_snapshot"].get("agents") or [] if row.get("id") == doc["id"]), {})
    return [window for window in (row.get("quota") or {}).get("all_windows") or [] if isinstance(window.get("percent"), (int, float))]


def _live_windows(raw: list[dict[str, Any]], now: datetime, *, assume_unseen: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for window in raw:
        if not isinstance(window, dict) or not isinstance(window.get("percent"), (int, float)):
            continue
        resets = window.get("resets_at")
        ends = _instant(resets)
        if ends is not None:
            if ends > now:
                out.append({**window, "ends": ends})
        elif assume_unseen and resets is None:
            out.append({**window, "ends": now + UNSEEN})
    return out


def _window_limit(
    raw: list[dict[str, Any]],
    model: Optional[str],
    now: datetime,
    *,
    reset_at: Optional[datetime] = None,
    assume_unseen: bool = False,
) -> Optional[dict[str, Any]]:
    windows = _live_windows(raw, now, assume_unseen=assume_unseen)
    full = [window for window in windows if window["percent"] >= FULL and usage.window_applies(window, model)]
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


def _account_limit(raw: list[dict[str, Any]], now: datetime) -> Optional[dict[str, Any]]:
    """계정의 창 전체에서 지금 한도에 닿은 부분의 `{until, scope}`. 공통 창이 찼으면 계정 전체, 모델 창만 찼으면 그 모델만이다."""
    shared_limit = _window_limit(raw, None, now, assume_unseen=True)
    if shared_limit is not None:
        return shared_limit
    windows = _live_windows(raw, now, assume_unseen=True)
    scoped = [window for window in windows if window.get("scope_model") or window.get("scope_families")]
    full_scoped = [window for window in scoped if window["percent"] >= FULL]
    if not full_scoped:
        return None
    shared = [window for window in windows if usage.window_applies(window, None)]
    if not shared and len(full_scoped) == len(scoped):
        ends = [window["ends"] for window in full_scoped if window["percent"] >= SPENT] or sorted(window["ends"] for window in full_scoped)[:1]
        return {"until": min(min(ends), now + LONGEST).isoformat(), "scope": None}
    only = full_scoped[0]
    scope = {key: only.get(key) for key in ("scope_model", "scope_families")}
    same = [window for window in full_scoped if {key: window.get(key) for key in ("scope_model", "scope_families")} == scope]
    ends = [window["ends"] for window in same if window["percent"] >= SPENT] or sorted(window["ends"] for window in same)[:1]
    return {"until": min(max(ends), now + LONGEST).isoformat(), "scope": scope}


def _limit(seat: Seat, asked: Asked, snap: dict[str, Any], *,
           asked_at: Optional[datetime] = None, reopened: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """`{until, scope}`. 회사가 풀리는 때를 말했으면 한도이고, 말하지 않았으면 남은 양을 읽어 확인한다 - 잠깐 몰린 것(429)을 한도로 적어 하루 종일 피하지 않는다."""
    now, reset_at = _now(), asked.reset_at
    if asked.refused:
        row: dict[str, Any] = {"until": (now + REFUSED).isoformat(), "scope": None, "refused": True, "at": now.isoformat()}
        read_at, _ = _usage_read({seat.doc["id"]}, snap["usage_snapshot"])
        # 거절 직후에도 사용량이 읽히거나, 사용량만 보고 한 번 열어 본 뒤 곧바로 다시 거절된 계정은
        # 사용량만으로 다시 열지 않는다(계속 거절되는 계정과 오가는 되풀이 방지, D906).
        if (reopened and seat.instance in reopened) or (read_at is not None and read_at >= (asked_at or now)):
            row["by_usage"] = False
        return row
    return _window_limit(_windows(seat.doc, snap), seat.model, now, reset_at=reset_at)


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

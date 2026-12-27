"""에이전트별 API(종량) 사용량과 비용 - Usage 탭의 "API usage by agent" (`GET /api/usage/api-cost`).

**비용 규칙은 하나다: 호출 한 건의 비용 = 그 호출의 토큰 × 모델 카탈로그 단가.** 계산은 `pricing.table_for` · `pricing.cost_usd` 를 그대로 부른다
(서브모델 행 · 캐시 읽기 단가 · 피크 배수가 거기 있다 - 이 모듈에는 단가 산수가 없다). 러너의 `TeamRunner._call_cost` 와 같은 규칙이고 다른 것은 시각 하나뿐이다:
러너는 호출이 끝난 순간을 넘기지만 여기서는 기록에 남은 시각을 넘긴다. 토큰을 받았는가의 판정도 러너의 `_tokens_measured` 를 그대로 쓴다.

- **저장된 비용은 읽지 않는다.** `run_calls.cost_usd` · `ledger_cost_usd` · run.json 의 `cost_usd` 는 어디에도 들지 않는다 - 옛 run 에는 하네스가 보고한 값이 들어 있다.
- **시각은 run 의 `timestamp` 다.** run 이 끝난 순간의 로컬 naive 시각(`datetime.now()`)이고 호출 단위 시각은 기록에 없다. 피크 창은 UTC 로 읽히므로 로컬 시각을 UTC 로
  바꿔 넘긴다 - 그냥 넘기면 서울 시각이 UTC 로 읽혀 아홉 시간 어긋난다. 한 run 이 피크 창의 경계를 가로지르면 경계 근처 호출은 틀릴 수 있다(알려진 한계).
- **모르는 것은 모른다고 센다.** 비용이 모르는 호출(`unknown`)은 토큰 입력 · 출력을 못 받았거나(`no_tokens`), 토큰이 추정이거나(`estimated` - 표시 텍스트 추정은 숨은 추론 ·
  도구 트래픽이 빠진 근사라 청구액이 아니다), 카탈로그에 단가가 없거나(`no_price` - 요청 여럿을 합친 호출이 긴 프롬프트 구간에 닿을 수 있는데 요청별 내역이 없는 경우도
  `pricing.cost_usd` 가 모른다고 답해 여기다), 피크 요금이나 날짜 단계가 있는 모델인데 시각을 못 읽는(`no_time`) 호출이다. 합계는 아는 것만 더한 하한이고
  `unknown_calls` 가 센다. 0 으로 치지 않으며 아무것도 못 셌으면 `cost_usd` 는 None 이다.
- **요청 수와 요청별 내역도 원료다.** 긴 프롬프트 구간은 요청 하나의 길이로 정해진다 - 호출의 `requests` 와 `per_request`(도구 라운드마다의 사용량, `openai_compat._metered`)를
  러너와 똑같이 `pricing.cost_usd` 에 넘긴다. 파일 모드는 기록의 `tokens` 에서 읽고, DB 모드는 행의 `ledger_requests` 와(구간이 있는 모델의 여러 요청 호출만) run 원문
  `runs.doc` 의 내역을 읽는다(`db.call_breakdowns` - 인덱스 열을 더하지 않는다).
- **종량 호출만 비용 표에 든다.** `model_catalog.pays_per_token` 이 아닌 호출(구독 좌석 · 로컬 끝점)은 `unmetered` 로 따로 센다 - 토큰은 세지만 비용은 없다.
  레지스트리에 없는 모델은 종량인지 알 수 없어 비용 표에 모르는 비용(`no_price`)으로 둔다. 모델 행이 없는 CLI 에이전트(호출의 `model` 이 에이전트 id)는
  러너처럼 `roster.virtual_model_entry` 로 풀어 종량이 아닌 CLI 행으로 센다(D153).
- **캐시 쓰기** 의 단가는 없다 - 카탈로그에는 `input` · `cached_input` · `output` 뿐이라 캐시 쓰기는 입력으로 센다(#166). 값을 지어내지 않는다.
- **귀속** 은 `usage_ledger.aggregate` 와 같다: 호출의 `agent_id`, 없으면(옛 기록) 그 모델을 쓰는 에이전트가 유일할 때만 추론하고, 설계 어시스턴트의 run
  (`platform_agent` - 옛 `nabla` 는 Del 로 합친다)은 하네스 행에도 나타난다. 그래서 에이전트 행을 더하면 Del 이 겹쳐 세지만 `totals` 는 호출을 한 번만 센다.
  어느 에이전트에도 못 붙은 호출은 버리지 않고 `id: None` 행으로 둔다(비용이 사라지면 안 된다).

두 모드는 `usage_ledger.aggregate` 와 같다: 인덱스 DB 가 있으면 `db.ledger_calls`(호출 단위 행 - 마이그레이션이 필요 없다), 아니면 run 파일(`usage_ledger.record` 의 캐시).
"""
from __future__ import annotations

import math
import os
import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Iterable, Iterator, Optional

from backend import db as _db
from backend import model_catalog, pricing, storage, usage_ledger

PERIODS = ("today", "7d", "30d", "all")
_SPAN_DAYS = {"7d": 7, "30d": 30}
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
#: 비용이 없는 호출의 종류(`unmetered.kinds` 의 키) - 카탈로그가 가른 구독 · 로컬, 그리고 종량이 아니라고만 아는 행
_FREE_KINDS = frozenset({"subscription", "local", "other"})
#: 하네스 행으로 합쳐 세는 설계 어시스턴트 id - `usage_ledger` 의 귀속표가 정본이다
_PLATFORM_IDS = frozenset(usage_ledger._ASSISTANT_OF.values())
#: `unknown_reasons` 의 키 - 화면이 말로 바꾼다
REASONS = ("no_tokens", "estimated", "no_price", "no_time")


# ── 기간 ─────────────────────────────────────────────────────────────────
def _day(value: Any, name: str) -> date:
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise ValueError(f"{name} must be a date like 2026-10-21")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name} must be a date like 2026-10-21") from None


def resolve_period(period: Any = "7d", start: Optional[str] = None, end: Optional[str] = None, *,
                   today: Optional[date] = None) -> dict[str, Any]:
    """기간 이름(또는 직접 준 날짜 범위) → `{id, start, end}`. 날짜는 run 의 로컬 달력일이고 양끝을 포함한다(`usage_ledger` 의 14일 창과 같은 셈법:
    `7d` 는 오늘을 포함한 7일). `all` 은 양끝이 열려 있다. 잘못된 값은 `ValueError`(사용자가 읽는 영어 한 줄)."""
    today = today or date.today()
    if start or end:
        lo = _day(start, "start") if start else None
        hi = _day(end, "end") if end else None
        if lo is not None and hi is not None and lo > hi:
            raise ValueError("start must not be after end")
        return {"id": "custom", "start": lo.isoformat() if lo else None, "end": hi.isoformat() if hi else None}
    if period not in PERIODS:
        raise ValueError("period must be one of: " + ", ".join(PERIODS))
    if period == "all":
        return {"id": "all", "start": None, "end": None}
    days = 1 if period == "today" else _SPAN_DAYS[period]
    return {"id": period, "start": (today - timedelta(days=days - 1)).isoformat(), "end": today.isoformat()}


# ── 원료: 호출 한 건 = dict ──────────────────────────────────────────────
# {ts, date, agent_id, model, submodel, platform_agent, input, output, total, cached, requests, per_request, estimated, source}
# DB 모드(`db.ledger_calls`)와 파일 모드(`_file_calls`)가 같은 모양을 낸다 - 규칙은 `db._calls_rows` 와 `usage_ledger._add` 와 같다. DB 모드의 행은 내역을 찾을
# 열쇠(`run_id` · `seq`)를 더 들고, `per_request` 는 필요한 호출에만 `snapshot` 이 채운다(`_attach_breakdowns`).
def _request_count(tokens: dict[str, Any]) -> Optional[int]:
    """기록의 요청 수 - 1 보다 큰 정수일 때만(요청 하나 · 모름은 None, `db._calls_rows` 의 0 과 같은 뜻이다)."""
    n = usage_ledger.number(tokens.get("requests"))
    return int(n) if n is not None and n > 1 else None


def _breakdown_of(tokens: dict[str, Any]) -> Optional[list[Any]]:
    """기록의 요청별 내역(`tokens.per_request`) - 목록일 때만. 맞는지는 `pricing` 이 잰다(줄 수 · 합)."""
    rows = tokens.get("per_request")
    return list(rows) if isinstance(rows, list) and rows else None


def _from_entry(rec: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    tokens = entry.get("tokens") if isinstance(entry.get("tokens"), dict) else {}
    n_in, n_out = usage_ledger.number(tokens.get("input")), usage_ledger.number(tokens.get("output"))
    total = usage_ledger.number(tokens.get("total"))
    if total is None and n_in is not None and n_out is not None:
        total = n_in + n_out
    if total is None:
        n_in = n_out = None                  # 합계를 모르면 입력 · 출력도 모른 것이다 - 한쪽만 아는 값을 내보내지 않는다
    platform = rec.get("platform_agent")
    return {"ts": rec.get("ts") or "", "date": rec.get("date") or "",
            "agent_id": str(entry["agent_id"]) if entry.get("agent_id") else None,
            "model": str(entry.get("model") or "?"),
            "submodel": str(entry["submodel"]) if entry.get("submodel") else None,
            "platform_agent": platform if isinstance(platform, str) else None,
            "input": int(n_in) if n_in is not None else None, "output": int(n_out) if n_out is not None else None,
            "total": int(total) if total is not None else None,
            "cached": int(usage_ledger.number(tokens.get("cached")) or 0),
            "requests": _request_count(tokens), "per_request": _breakdown_of(tokens),
            "estimated": bool(entry.get("tokens_estimated")), "source": entry.get("token_source")}


def _file_calls(start: Optional[str], end: Optional[str]) -> Iterator[dict[str, Any]]:
    for path, st in usage_ledger._run_files():
        rec = usage_ledger.record(path, st)
        if rec is None or rec["mock"]:
            continue                         # mock 토큰을 실제 사용량에 섞지 않는다
        day = rec["date"]
        if (start and day < start) or (end and day > end):
            continue
        for entry in rec["entries"]:
            yield _from_entry(rec, entry)


def _attach_breakdowns(calls: list[dict[str, Any]], models: dict[str, dict[str, Any]]) -> None:
    """DB 모드의 행에는 요청별 내역이 없다 - 요청 여럿을 합친 호출 가운데 단가표에 긴 프롬프트 구간이 있는 것만 run 원문에서 내역을 읽어 붙인다(`db.call_breakdowns`).
    구간이 없는 모델은 합계가 곧 정확한 비용이라 읽지 않는다. 파일 모드는 기록에서 이미 읽었다(`_from_entry`)."""
    need = []
    for call in calls:
        if not call.get("requests") or call.get("per_request") or not call.get("run_id"):
            continue
        entry = models.get(call["model"])
        if isinstance(entry, dict) and pricing.tiered(pricing.table_for(entry, call["submodel"])):
            need.append(call)
    if not need:
        return
    found = _db.call_breakdowns((c["run_id"], c["seq"]) for c in need)
    for call in need:
        call["per_request"] = found.get((call["run_id"], call["seq"]))


def load_calls(start: Optional[str], end: Optional[str]) -> tuple[list[dict[str, Any]], str]:
    """기간 안의 호출 목록과 읽은 길(`db` | `files`). DB 가 죽었거나 미리보기가 다른 저장소의 기록을 읽는 중이면(`NABLA_USAGE_HISTORY_ROOT`) 파일 모드다."""
    if _db.available() and not os.environ.get("NABLA_USAGE_HISTORY_ROOT"):
        try:
            return _db.ledger_calls(start, end), "db"
        except Exception as exc:  # noqa: BLE001 - 조회는 DB 가 죽어도 파일로 답한다(db 모듈의 규칙 1)
            _db._mark_down(exc)
    return list(_file_calls(start, end)), "files"


# ── 판정 ─────────────────────────────────────────────────────────────────
def billing_kind(entry: Any) -> str:
    """이 호출을 어느 표에 셀까 - `metered`(비용 표) · `subscription` · `local` · `other`(종량이 아니라고만 안다) · `unregistered`(레지스트리에 없는 모델).
    종량의 기준은 러너가 호출에 `metered` 표지를 붙이는 것과 같다(`model_catalog.pays_per_token`)."""
    if not isinstance(entry, dict):
        return "unregistered"
    if model_catalog.pays_per_token(entry):
        return "metered"
    return model_catalog.billing_class(entry) or "other"


def _measured(tokens: dict[str, Any]) -> bool:
    """청구할 토큰 수를 받았는가 - 러너의 판정(`TeamRunner._tokens_measured`: 입력 · 출력이 둘 다 수이고 하나는 0 보다 크다)을 그대로 쓴다."""
    from backend.executor.team_runner import TeamRunner

    return TeamRunner._tokens_measured(tokens)


def _utc(ts: Any, local_tz: Optional[tzinfo] = None) -> Optional[datetime]:
    """기록의 시각 → UTC. 날짜만 있거나 읽을 수 없으면 None(시각을 모른다). 시간대가 없는 값은 run.json 이 로컬 `datetime.now()` 로 적은 것이라
    이 컴퓨터의 시간대로 읽는다(`local_tz` 는 시험이 시간대를 못 박는 자리)."""
    text = str(ts or "")
    if len(text) <= 10:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=local_tz) if local_tz is not None else moment.astimezone()
    return moment.astimezone(timezone.utc)


_UNSET: Any = object()


def price_call(entry: Any, call: dict[str, Any], *, local_tz: Optional[tzinfo] = None,
               table: Any = _UNSET) -> tuple[Optional[float], Optional[str]]:
    """호출 하나의 비용 `(USD, None)` 또는 모르는 사유 `(None, reason)` - 사유는 `REASONS` 중 하나다. 토큰 × 카탈로그 단가뿐이다.

    `table` 은 이미 찾은 단가표(`pricing.table_for` 의 값 - 없으면 None)를 넘기는 자리다(호출마다 다시 찾지 않으려는 것이고 안 주면 여기서 찾는다)."""
    if call["total"] is None:
        return None, "no_tokens"
    if call["estimated"]:
        return None, "estimated"             # 추정 토큰은 청구된 토큰이 아니다 - 추정으로 비용을 짓지 않는다
    tokens = {"input": call["input"], "output": call["output"], "cached": call["cached"]}
    if not _measured(tokens):
        return None, "no_tokens"
    # 요청 수 · 요청별 내역은 러너가 넘긴 토큰과 같은 칸이다 - 긴 프롬프트 구간은 요청 하나의 길이로 고른다(`pricing.requests_of`)
    if call.get("requests"):
        tokens["requests"] = call["requests"]
    if call.get("per_request"):
        tokens["per_request"] = call["per_request"]
    if table is _UNSET:
        table = pricing.table_for(entry, call["submodel"]) if isinstance(entry, dict) else None
    if table is None:
        return None, "no_price"
    at = _utc(call["ts"], local_tz)
    if (table.get("peak") or table.get("steps")) and at is None:
        return None, "no_time"               # 피크 요금 · 날짜 단계가 있는 모델인데 시각을 모르면 배수도 그때의 단가도 알 수 없다
    cost = pricing.cost_usd(entry, tokens, at=at, submodel=call["submodel"])
    return (cost, None) if cost is not None else (None, "no_price")


def _attribute(owners: dict[str, list[str]], call: dict[str, Any]) -> list[Optional[str]]:
    """호출이 붙는 에이전트 id 들 - `usage_ledger.aggregate` 와 같은 규칙. 아무 데도 못 붙으면 `[None]`(미귀속 행)."""
    owner = call["agent_id"]
    if not owner:
        candidates = owners.get(call["model"], [])
        if len(candidates) == 1:
            owner = candidates[0]
    idents = [owner] if owner else []
    platform = usage_ledger._ASSISTANT_OF.get(call["platform_agent"])
    if platform and platform != owner:
        idents.append(platform)
    return idents or [None]


# ── 집계 ─────────────────────────────────────────────────────────────────
class _Cost:
    """한 묶음(에이전트 · 에이전트×모델 · 전체)의 종량 호출 합계. 토큰은 **받은 토큰** 만 더한다 - 추정 토큰은 따로 센다."""
    __slots__ = ("calls", "costs", "reasons", "inp", "cached", "out", "token_calls", "est_calls", "est_tokens")

    def __init__(self) -> None:
        self.calls = self.inp = self.cached = self.out = self.token_calls = self.est_calls = self.est_tokens = 0
        self.costs: list[float] = []
        self.reasons: dict[str, int] = {}

    def add(self, call: dict[str, Any], cost: Optional[float], reason: Optional[str]) -> None:
        self.calls += 1
        if cost is None:
            key = reason or "no_price"
            self.reasons[key] = self.reasons.get(key, 0) + 1
        else:
            self.costs.append(cost)
        if call["total"] is None:
            return
        if call["estimated"]:
            self.est_calls += 1
            self.est_tokens += call["total"]
        elif call["input"] is not None and call["output"] is not None:
            cached = min(call["cached"], call["input"])      # 캐시분은 입력의 부분집합이다(`pricing.cost_usd` 와 같은 상한)
            self.inp += call["input"] - cached
            self.cached += cached
            self.out += call["output"]
            self.token_calls += 1

    def as_dict(self) -> dict[str, Any]:
        priced = len(self.costs)
        return {"calls": self.calls, "priced_calls": priced, "unknown_calls": self.calls - priced,
                "unknown_reasons": {k: self.reasons[k] for k in sorted(self.reasons)},
                "cost_usd": round(math.fsum(self.costs), 6) if self.costs else None,
                "tokens": {"input": self.inp, "cached_input": self.cached, "output": self.out, "calls": self.token_calls},
                "estimated": {"calls": self.est_calls, "tokens": self.est_tokens}}


class _Free:
    """비용이 없는 호출(구독 좌석 · 로컬 끝점)의 합계 - 호출 수와 토큰만 센다."""
    __slots__ = ("calls", "kinds", "measured", "estimated", "unknown")

    def __init__(self) -> None:
        self.calls = self.measured = self.estimated = self.unknown = 0
        self.kinds: dict[str, int] = {}

    def add(self, call: dict[str, Any], kind: str) -> None:
        self.calls += 1
        self.kinds[kind] = self.kinds.get(kind, 0) + 1
        if call["total"] is None:
            self.unknown += 1
        elif call["estimated"]:
            self.estimated += call["total"]
        else:
            self.measured += call["total"]

    def as_dict(self) -> dict[str, Any]:
        return {"calls": self.calls, "kinds": {k: self.kinds[k] for k in sorted(self.kinds)},
                "measured_tokens": self.measured, "estimated_tokens": self.estimated, "token_unknown_calls": self.unknown}


def _rates(entry: Any, submodel: Optional[str]) -> Optional[dict[str, Any]]:
    """모델 행에 보이는 적용 단가(USD / 1M 토큰) - 숫자가 어디서 왔는지 눈으로 대 볼 수 있게 한다. 단가표가 없으면 None."""
    table = pricing.table_for(entry, submodel) if isinstance(entry, dict) else None
    if not table:
        return None
    peak = table.get("peak") if isinstance(table.get("peak"), dict) else None
    mult = peak.get("multiplier") if peak else None
    return {"input_per_mtok": table.get("input_per_mtok"), "cached_input_per_mtok": table.get("cached_input_per_mtok"),
            "output_per_mtok": table.get("output_per_mtok"),
            "peak_multiplier": mult if isinstance(mult, (int, float)) and not isinstance(mult, bool) else None}


def summarize(calls: Iterable[dict[str, Any]], *, models: dict[str, dict[str, Any]], owners: dict[str, list[str]],
              names: Optional[dict[str, str]] = None, local_tz: Optional[tzinfo] = None) -> dict[str, Any]:
    """호출 목록 → 에이전트별 · 모델별 합계. 순수 함수다(파일 · DB 를 읽지 않는다) - `snapshot` 이 원료를 대 준다.

    `models` 는 `id → 모델 행`(카탈로그 투영본), `owners` 는 `usage_ledger._owners` 의 `모델 → 에이전트 id 목록`이다."""
    names = names or {}
    slots: dict[Optional[str], dict[str, Any]] = {}
    total_cost, total_free = _Cost(), _Free()
    tables: dict[tuple, Any] = {}

    def slot(ident: Optional[str]) -> dict[str, Any]:
        if ident not in slots:
            slots[ident] = {"cost": _Cost(), "models": {}, "free": _Free()}
        return slots[ident]

    for call in calls:
        entry = models.get(call["model"])
        kind = billing_kind(entry)
        idents = _attribute(owners, call)
        if kind in _FREE_KINDS:
            total_free.add(call, kind)
            for ident in idents:
                slot(ident)["free"].add(call, kind)
            continue
        key = (call["model"], call["submodel"])
        if key not in tables:
            tables[key] = pricing.table_for(entry, call["submodel"]) if isinstance(entry, dict) else None
        cost, reason = price_call(entry, call, local_tz=local_tz, table=tables[key])
        total_cost.add(call, cost, reason)
        for ident in idents:
            s = slot(ident)
            s["cost"].add(call, cost, reason)
            s["models"].setdefault(key, _Cost()).add(call, cost, reason)

    rows = []
    for ident, s in slots.items():
        metered = s["cost"].as_dict()
        model_rows = []
        for (model, submodel), acc in s["models"].items():
            entry = models.get(model)
            model_rows.append({"model": model, "submodel": submodel, "registered": isinstance(entry, dict),
                               "rates": _rates(entry, submodel), **acc.as_dict()})
        model_rows.sort(key=lambda m: (-(m["cost_usd"] or 0.0), -m["calls"], m["model"], m["submodel"] or ""))
        rows.append({"id": ident, "name": "Unattributed" if ident is None else names.get(ident) or ident,
                     "platform": ident in _PLATFORM_IDS, "metered": metered, "models": model_rows,
                     "unmetered": s["free"].as_dict()})
    rows.sort(key=lambda r: (0 if r["metered"]["calls"] else 1, -(r["metered"]["cost_usd"] or 0.0), -r["metered"]["calls"],
                             str(r["name"]).lower()))
    return {"totals": {"metered": total_cost.as_dict(), "unmetered": total_free.as_dict()}, "agents": rows}


def snapshot(period: Any = "7d", start: Optional[str] = None, end: Optional[str] = None, *,
             today: Optional[date] = None, local_tz: Optional[tzinfo] = None) -> dict[str, Any]:
    """`GET /api/usage/api-cost` 의 몸. 잘못된 기간은 `ValueError`. 읽기 전용이다 - 기록 · 표 · 설정을 고치지 않는다."""
    window = resolve_period(period, start, end, today=today)
    from backend import roster

    try:
        agents = list(roster.list_agents())
    except Exception:  # noqa: BLE001 - 로스터 한 편의 손상이 비용 조회를 막지 않는다(이름 없이 id 로 나온다)
        agents = []
    names = {a["id"]: a.get("name") or a["id"] for a in agents if isinstance(a, dict) and a.get("id")}
    for ident in _PLATFORM_IDS:
        names.setdefault(ident, ident.title())
    models = {row["id"]: row for row in storage.read_model_rows() if isinstance(row.get("id"), str)}
    for doc in agents:
        # 모델 행이 없는 CLI 에이전트는 호출의 `model` 이 에이전트 id 다(D153). 러너와 같은 가상 항목으로 풀어 레지스트리에 없는 모델로 오분류하지 않는다 -
        # 종량 표지가 없는 CLI 행이라 비용 표가 아니라 종량이 아닌 호출(`other`)로 센다
        try:
            virtual = roster.virtual_model_entry(doc)
        except Exception:  # noqa: BLE001 - 에이전트 한 편의 손상이 비용 조회를 막지 않는다
            continue
        if virtual and virtual["id"] not in models:
            models[virtual["id"]] = virtual
    calls, source = load_calls(window["start"], window["end"])
    if source == "db":
        try:
            _attach_breakdowns(calls, models)
        except Exception as exc:  # noqa: BLE001 - 내역을 못 읽으면 파일 모드로 답한다(`load_calls` 와 같은 규칙) - 두 모드의 답이 갈리지 않게
            _db._mark_down(exc)
            calls, source = list(_file_calls(window["start"], window["end"])), "files"
    out = summarize(calls, models=models, owners=usage_ledger._owners(agents), names=names, local_tz=local_tz)
    return {"as_of": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), "source": source,
            "period": window,
            "basis": {"price": "model_catalog", "time": "run_finished", "cache_write": "counted_as_input"},
            **out}

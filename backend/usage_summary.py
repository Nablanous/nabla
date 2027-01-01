"""Usage 화면의 한 벌(`GET /api/usage/summary`, D671) - 기간 하나의 토큰 · 턴 · API 비용과 갈래(에이전트 · 모델 · 팀 · 프로젝트) · 날짜별 막대.

원료는 둘이고 서로 겹치지 않는다.

- **run 원장** - Nabla 의 run(Tasks · Routines · 팀)이 호출마다 남긴 `run.json` 의 호출 행(`usage_ledger.record`, D114 - 파일이 정본이다). 귀속 규칙은
  `usage_ledger.aggregate` · `usage_api_cost` 와 같다(호출의 `agent_id`, 옛 기록은 그 모델의 에이전트가 유일할 때만, 설계 어시스턴트 run 은 하네스 행에도).
- **엔진 턴** - 채팅 엔진이 턴마다 보낸 보고(`backend/engine_usage.py`, 포크 계약 4.3b). 엔진 자기의 transcript 스캐너 숫자는 쓰지 않는다 - 그것은 이 PC 의 모든
  CLI 세션을 섞어 run 과 겹쳐 센다(플랫폼 설계 4).

**API 비용** 은 `usage_api_cost` 의 규칙 하나다: 호출의 토큰 × 모델 카탈로그 단가(D320 · D487). 구독 · 로컬 호출과 엔진 턴(구독 CLI 다 - D649)은 비용이 없고 토큰만
보인다. 예외는 채팅 엔진의 Del 이다(D671 결정 11) - Del 은 Codex 위에서 Nabla 의 모델 중계로 OpenRouter 를 불러 진짜 돈을 쓴다(D673). 엔진의 보고와 중계의 기록이
함께 싣는 열쇠가 없다(엔진은 스레드 · provider 턴 id 를, 중계는 연결 · 토큰만 안다) - 그래서 둘을 잇지 않는다. 중계의 요청 하나하나가 그 요청이 Del 의 몫에 적은
USD 로 비용만의 줄이 되고(턴 · 토큰을 더하지 않는다 - 그 턴의 토큰은 엔진의 보고가 이미 셌다) Del 의 엔진 턴은 구독 턴으로 세지 않는다(까닭 `relay`).
그래서 합계 · 날짜 막대 · 에이전트 · 모델 · 팀 · 프로젝트 갈래가 그 돈을 한 번씩 싣는다 - 중계는 프로젝트를 모르므로 그 돈은 `No project` 줄에 선다. 모르는 비용은 0 이 아니라 None 이고 까닭(`cost_reason`)을 싣는다. 결제 모듈(`spend_*`)은 읽지도 고치지도 않는다 - 오늘의 상한 대비 지출은 화면이
`GET /api/spend/today` 를 따로 읽는다.

**한 턴은 한 번** - 갈래 표의 에이전트 행은 설계 어시스턴트 몫이 하네스 행과 실행자 행에 둘 다 뜰 수 있지만(`usage_api_cost` 와 같은 규칙) 합계(`totals`) ·
날짜 막대 · 다른 갈래는 호출 하나를 한 번만 센다.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from backend import chat_engine, chat_engines, engine_usage, pricing, storage, team_turns, usage_api_cost, usage_ledger

PERIODS = ("today", "7d", "30d", "90d")
_DAYS = {"today": 1, "7d": 7, "30d": 30, "90d": 90}
DIMENSIONS = ("agent", "model", "team", "project")


def window(period: Any, *, today: Optional[date] = None) -> dict[str, Any]:
    """기간 이름 → `{id, start, end, days}` - 로컬 달력일, 오늘을 포함해 양끝을 포함한다(`usage_api_cost.resolve_period` 와 같은 셈법)."""
    if period not in PERIODS:
        raise ValueError("period must be one of: " + ", ".join(PERIODS))
    today = today or date.today()
    span = _DAYS[period]
    start = today - timedelta(days=span - 1)
    return {"id": period, "start": start.isoformat(), "end": today.isoformat(),
            "days": [(start + timedelta(days=i)).isoformat() for i in range(span)]}


class _Slot:
    """한 묶음(갈래의 한 행 · 전체)의 합계. 토큰은 아는 것만 더하고 모르는 턴은 따로 센다 - 0 으로 치지 않는다."""
    __slots__ = ("turns", "chat_turns", "run_turns", "tokens", "chat_tokens", "run_tokens", "unknown_turns", "floor_turns",
                 "costs", "unpriced", "reasons", "free", "last_at", "relay_turns", "relay_costs")

    def __init__(self) -> None:
        self.turns = self.chat_turns = self.run_turns = self.unknown_turns = self.floor_turns = self.unpriced = self.free = 0
        self.relay_turns = 0
        self.tokens = self.chat_tokens = self.run_tokens = 0
        self.costs: list[float] = []
        self.relay_costs: list[float] = []    # Del 의 중계 요청이 적은 USD(턴이 아니다 - `spend`)
        self.reasons: dict[str, int] = {}     # 값을 못 매긴 호출의 까닭별 수(`usage_api_cost.REASONS`) - 툴팁이 진짜 까닭을 말한다
        self.last_at: Optional[str] = None

    def add(self, *, chat: bool, tokens: Optional[int], floor: bool, cost: Optional[float], reason: Optional[str],
            at: Optional[str]) -> None:
        self.turns += 1
        if chat:
            self.chat_turns += 1
        else:
            self.run_turns += 1
        if tokens is None:
            self.unknown_turns += 1
        else:
            self.tokens += tokens
            if chat:
                self.chat_tokens += tokens
            else:
                self.run_tokens += tokens
        if floor:
            self.floor_turns += 1
        if cost is not None:
            self.costs.append(cost)
        elif reason == "relay":
            self.relay_turns += 1               # 중계로 값을 치르는 턴 - 그 돈은 `spend` 로 따로 온다(구독 턴이 아니다)
        elif reason == "subscription":
            self.free += 1
        else:
            self.unpriced += 1
            why = reason or "no_price"
            self.reasons[why] = self.reasons.get(why, 0) + 1
        if at and (self.last_at is None or at > self.last_at):
            self.last_at = at

    def spend(self, *, cost: float, at: Optional[str]) -> None:
        """Del 의 중계 요청 하나의 돈 - 턴 · 토큰을 더하지 않는다(그 턴은 엔진의 보고가 센다)."""
        self.relay_costs.append(cost)
        if at and (self.last_at is None or at > self.last_at):
            self.last_at = at

    def as_dict(self) -> dict[str, Any]:
        known = self.turns - self.unknown_turns
        costs = self.costs + self.relay_costs
        if costs:
            cost, reason = round(math.fsum(costs), 6), ("partial" if self.unpriced else None)
        else:
            cost, reason = None, ("unpriced" if self.unpriced else "relay" if self.relay_turns else "subscription")
        return {"turns": self.turns, "chat_turns": self.chat_turns, "run_turns": self.run_turns,
                "tokens": self.tokens if known else None, "chat_tokens": self.chat_tokens, "run_tokens": self.run_tokens,
                "unknown_token_turns": self.unknown_turns, "floor_turns": self.floor_turns,
                "cost_usd": cost, "cost_reason": reason, "priced_turns": len(self.costs), "unpriced_turns": self.unpriced,
                "unpriced_reasons": dict(sorted(self.reasons.items())),
                "relay_turns": self.relay_turns, "relay_requests": len(self.relay_costs),
                "relay_cost_usd": round(math.fsum(self.relay_costs), 6) if self.relay_costs else None,
                "last_at": self.last_at}


def _utc_iso(ts: Any) -> Optional[str]:
    moment = usage_api_cost._utc(ts)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z") if moment else None


def _models_table(agents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """`usage_api_cost.snapshot` 과 같은 단가 원료 - 카탈로그 투영본에 모델 행 없는 CLI 에이전트의 가상 항목(D153)을 더한다."""
    from backend import roster

    models = {row["id"]: row for row in storage.read_model_rows() if isinstance(row.get("id"), str)}
    for doc in agents:
        try:
            virtual = roster.virtual_model_entry(doc)
        except Exception:  # noqa: BLE001 - 에이전트 한 편의 손상이 조회를 막지 않는다
            continue
        if virtual and virtual["id"] not in models:
            models[virtual["id"]] = virtual
    return models


def _project_ids() -> dict[str, str]:
    """등록 id(`projects.project_id`) → 프로젝트 열쇠. 엔진 턴의 원장 행은 경로 열쇠를 가린 채 적히므로(`audit._emit`) 그 행의 `project_id` 로 진짜 열쇠를 되찾는다 -
    그래야 run 쪽(읽을 때 잰 진짜 열쇠)과 한 줄이 되고 이름이 붙는다."""
    try:
        from backend import projects

        return {projects.project_id(p["project_key"]): p["project_key"] for p in projects.list_projects(include_hidden=True)}
    except Exception:  # noqa: BLE001 - 등록부를 못 읽으면 원장의 열쇠 그대로다
        return {}


def _project_names() -> dict[str, str]:
    try:
        from backend import projects

        return {p["project_key"]: p.get("name") or p["project_key"] for p in projects.list_projects(include_hidden=True)}
    except Exception:  # noqa: BLE001 - 프로젝트 등록부를 못 읽어도 사용량은 보인다(프로젝트 이름 대신 열쇠)
        return {}


def _engine_configured() -> bool:
    """이 PC 에 채팅 엔진이 구성돼 있는가(`engine_threads.configured` - 엔진을 부르지 않는다). 공개판이든 아니든 엔진을 두지 않은 판은 거짓이다 -
    화면이 "Chat turns are not counted yet." 을 말하지 않는다(세지 않을 Chat 이 없다). 잴 수 없으면 거짓이다."""
    try:
        from backend import engine_threads

        return bool(engine_threads.configured())
    except Exception:  # noqa: BLE001 - 엔진 설정을 못 읽어도 사용량은 보인다
        return False


def summary(period: Any = "7d", *, today: Optional[date] = None, data_root=None) -> dict[str, Any]:
    """`GET /api/usage/summary` 의 몸. 읽기 전용이다 - 기록 · 원장 · 설정을 고치지 않고 프로바이더에 나가지 않는다. 잘못된 기간은 `ValueError`."""
    win = window(period, today=today)
    start, end = win["start"], win["end"]
    from backend import chat_engine_leads, roster

    try:
        agents = list(roster.list_agents())
    except Exception:  # noqa: BLE001 - 로스터 한 편의 손상이 조회를 막지 않는다(이름 없이 id 로 나온다)
        agents = []
    team_names = chat_engine_leads.team_names()
    saved_team_ids = chat_engine_leads.team_ids()
    names = {**team_names, **{a["id"]: a.get("name") or a["id"] for a in agents if isinstance(a, dict) and a.get("id")}}
    for ident in usage_api_cost._PLATFORM_IDS:
        names.setdefault(ident, ident.title())
    owners = usage_ledger._owners(agents)
    models = _models_table(agents)
    project_names = _project_names()
    project_ids = _project_ids()
    tables: dict[tuple, Any] = {}

    total = _Slot()
    groups: dict[str, dict[Any, _Slot]] = {dim: {} for dim in DIMENSIONS}
    labels: dict[str, dict[Any, dict[str, Any]]] = {dim: {} for dim in DIMENSIONS}
    days = {day: _Slot() for day in win["days"]}

    def slot_of(dim: str, key: Any, label: dict[str, Any]) -> _Slot:
        slot = groups[dim].get(key)
        if slot is None:
            slot = groups[dim][key] = _Slot()
            labels[dim][key] = label
        return slot

    def add(dim: str, key: Any, label: dict[str, Any], **values: Any) -> None:
        slot_of(dim, key, label).add(**values)

    def project_label(key: Optional[str]) -> dict[str, Any]:
        return {"name": project_names.get(key, "Project") if key else None, "kind": "project" if key else "none"}

    # run 원장 - 호출 하나가 한 턴이다
    for path, st in usage_ledger._run_files(start=start):
        rec = usage_ledger.record(path, st)
        if rec is None or rec["mock"] or not rec["date"] or rec["date"] < start or rec["date"] > end:
            continue
        at = _utc_iso(rec.get("ts"))
        project = engine_usage.project_key(rec.get("workspace"))
        team = rec.get("team_id", rec.get("squad_id"))
        for entry in rec["entries"]:
            call = usage_api_cost._from_entry(rec, entry)
            entry_model = models.get(call["model"])
            kind = usage_api_cost.billing_kind(entry_model)
            if kind in usage_api_cost._FREE_KINDS:
                cost, reason = None, "subscription"
            else:
                key = (call["model"], call["submodel"])
                if key not in tables:
                    tables[key] = pricing.table_for(entry_model, call["submodel"]) if isinstance(entry_model, dict) else None
                cost, reason = usage_api_cost.price_call(entry_model, call, table=tables[key])
            values = {"chat": False, "tokens": call["total"], "floor": bool(call["estimated"]), "cost": cost, "reason": reason, "at": at}
            total.add(**values)
            if rec["date"] in days:
                days[rec["date"]].add(**values)
            for ident in usage_api_cost._attribute(owners, call):
                add("agent", ident, {"name": "Unattributed" if ident is None else names.get(ident) or chat_engine.gone_agent_name(ident), "kind": "agent"}, **values)
            add("model", call["model"], {"name": call["model"], "kind": "model"}, **values)
            add("team", team, {"name": (rec.get("team_name", rec.get("squad_name")) or team) if team else None, "kind": "team" if team else "none"}, **values)
            add("project", project, project_label(project), **values)

    # 엔진 턴 - 보고 하나가 한 턴이다(구독 CLI 라 비용이 없다). Codex 위의 Del 은 중계로 값을 치르므로 구독 턴이 아니다(`relay` - 돈은 아래 중계 줄).
    # 이름과 그 계정의 에이전트는 이 읽기 하나에 한 번씩만 찾는다(`InstanceReader`). 부모 스레드와 팀 줄도 보존 창을 한 번만 훑어 묶는다
    source = engine_usage.snapshot(data_root)
    relay_model = engine_usage.relay_model(source=source)
    instances = chat_engines.InstanceReader()

    lineage = team_turns.TeamTurns(saved_team_ids=saved_team_ids, team_names=team_names)
    turns: list[tuple[dict[str, Any], Optional[tuple[str, str]]]] = []
    seen_saved_teams: set[str] = set()
    for turn in engine_usage.iter_turns(None, None, source=source):
        direct = lineage.observe(turn)
        if start <= turn["date"] <= end:
            turns.append((turn, direct))
            if direct is not None and direct[0] in lineage.saved_team_set:
                seen_saved_teams.add(direct[0])

    leads = chat_engine_leads.team_leads(seen_saved_teams) if seen_saved_teams else {}

    for turn, direct in turns:
        relayed = turn["agent_id"] in usage_api_cost._PLATFORM_IDS and turn["driver"] == "codex"
        values = {"chat": True, "tokens": turn["tokens_total"], "floor": turn["floor"], "cost": None,
                  "reason": "relay" if relayed else "subscription", "at": turn["at"]}
        total.add(**values)
        if turn["date"] in days:
            days[turn["date"]].add(**values)
        agent = turn["agent_id"]
        lead = leads.get(direct[0]) if direct is not None else None
        if lead is not None:
            add("agent", lead["id"], {"name": lead["name"], "kind": "agent"}, **values)
        elif agent:
            add("agent", agent, {"name": names.get(agent) or chat_engine.gone_agent_name(agent), "kind": "agent"}, **values)
        else:
            # 기본 instance 의 행은 연결마다 따로 선다 - 두 번째 엔진(능력 `chat_engine` 을 가진 다른 연결)의 Codex 가 Nabla 자기 엔진의 Codex 와 섞이지 않게.
            # 이름은 Workspace Sessions 의 Agent 칸과 같은 하나다 - Nabla 의 표에 없는 instance 는 Agent Hub 가 그리는 엔진 목록의 이름(플랫폼 N7). `agent_id` 는 그 계정으로
            # 도는 설치된 에이전트다 - 사용량 창이 그 에이전트의 줄에 Chat 의 몫을 더한다
            instance = turn["instance"] or "engine"
            other = turn.get("connection") if turn.get("connection") not in (None, chat_engine.CONNECTION_ID) else None
            name = instances.name(instance) or "Chat"
            owner = None if other else instances.agent(instance)
            add("agent", "basic:" + instance + (f"@{other}" if other else ""),
                {"name": f"{name} ({other})" if other else name, "kind": "chat", **({"connection": other} if other else {}),
                 **({"agent_id": owner} if owner else {})}, **values)
        # 중계의 Del 은 엔진에 Codex 쪽 이름으로 보고된다 - 중계가 부른 카탈로그 이름의 줄에 세워 돈과 한 줄이 되게 한다
        model = (relay_model or turn["model"]) if relayed else turn["model"]
        add("model", model or "?", {"name": model or "?", "kind": "model"}, **values)
        team_info = lineage.team_of_turn(turn, direct=direct)
        if team_info is not None:
            add("team", team_info[0], {"name": team_info[1], "kind": "team"}, **values)
        else:
            add("team", None, {"name": None, "kind": "none"}, **values)
        project = project_ids.get(turn.get("project_id") or "") or turn["project_key"]
        add("project", project, project_label(project), **values)

    # Del 의 중계 요청 - 요청 하나가 그 요청이 Del 의 몫에 적은 USD 한 줄이다(중계 자신의 기록, D673). 턴 · 토큰은 더하지 않는다
    for spent in engine_usage.iter_relay(start, end, source=source):
        values = {"cost": spent["usd"], "at": spent["at"]}
        total.spend(**values)
        if spent["date"] in days:
            days[spent["date"]].spend(**values)
        agent = spent["agent_id"] or "del"
        slot_of("agent", agent, {"name": names.get(agent) or chat_engine.gone_agent_name(agent), "kind": "agent"}).spend(**values)
        model = spent["model"] or "?"
        slot_of("model", model, {"name": model, "kind": "model"}).spend(**values)
        slot_of("team", None, {"name": None, "kind": "none"}).spend(**values)
        slot_of("project", None, project_label(None)).spend(**values)

    breakdown = {}
    for dim in DIMENSIONS:
        rows = [{"id": key, **labels[dim][key], **slot.as_dict()} for key, slot in groups[dim].items()]
        rows.sort(key=lambda r: (-(r["tokens"] or 0), -r["turns"], str(r["name"] or "").lower()))
        breakdown[dim] = rows
    breakdown["squad"] = [{**r, "kind": "squad"} if r["kind"] == "team" else r for r in breakdown["team"]]
    return {"as_of": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "period": {k: win[k] for k in ("id", "start", "end")},
            "engine": {"reporting": bool(source.engine), "configured": _engine_configured()},
            "basis": {"price": "model_catalog", "chat": "engine_turn_reports", "runs": "run_ledger"},
            "totals": total.as_dict(), "breakdown": breakdown,
            "days": [{"date": day, **days[day].as_dict()} for day in win["days"]]}

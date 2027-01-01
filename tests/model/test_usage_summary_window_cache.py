"""Usage 일별 창 제한 · 일별 요약 캐시 · 창 밖 팀 계보 · 구/신 동등성 시험(D927)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest

from backend import chat_engine, chat_engine_leads, chat_engines, engine_usage, pricing, roster, team_turns, usage_api_cost, usage_ledger, usage_summary

from _chat_engine_world import saved_team
from _usage_api_cost import TODAY, call, make_world, tk, write_run


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = make_world(tmp_path, monkeypatch)
    engine_usage._reset_for_tests()
    folders = {"C:\\work\\web-app": "proj-web", "C:/work/web-app/sub": "proj-web"}
    monkeypatch.setattr(engine_usage, "project_key", lambda path: folders.get(path) if path else None)
    monkeypatch.setattr(engine_usage, "reported_project_key", lambda path: folders.get(path) if path else None)
    monkeypatch.setattr(usage_summary, "_project_names", lambda: {"proj-web": "Web app"})
    yield root
    engine_usage._reset_for_tests()


def _write_engine_line(
    root: Path,
    file_day: str,
    n: int,
    *,
    completed_day: Optional[str] = None,
    agent_id: str = engine_usage.BASIC_AGENT,
    instance: str = "claudeAgent",
    driver: str = "claudeAgent",
    model: str = "claude-sonnet-5-5",
    tokens_total: Optional[int] = 1100,
    floor: bool = False,
    project_key: Optional[str] = "proj-web",
    thread_id: Optional[str] = None,
    parent_thread_id: Optional[str] = None,
    connection: str = chat_engine.CONNECTION_ID,
    subagent: bool = False,
) -> Path:
    folder = root / "audit"
    folder.mkdir(parents=True, exist_ok=True)
    cday = completed_day or file_day
    stamp = f"{cday}T12:00:{n % 60:02d}Z"
    tid = thread_id or f"thread-{file_day}-{n}"
    payload: dict[str, Any] = {
        "transport": engine_usage.TRANSPORT,
        "span_id": engine_usage.span_of(f"synthetic-turn:{file_day}:{n}"),
        "status": "completed",
        "tokens_total": tokens_total,
        "floor": floor,
        "model": model,
        "instance": instance,
        "driver": driver,
        "subagent": subagent,
        "completed_at": stamp,
        "thread_id": tid,
    }
    if parent_thread_id is not None:
        payload["parent_thread_id"] = parent_thread_id
    doc = {
        "ts": stamp,
        "kind": engine_usage.KIND,
        "summary": "Chat turn usage",
        "agent_id": agent_id,
        "project_key": project_key,
        "connection": connection,
        "payload": payload,
    }
    path = folder / f"{file_day}.jsonl"
    with path.open("ab") as stream:
        stream.write((json.dumps(doc, ensure_ascii=False) + "\n").encode("utf-8"))
    return path


def _write_relay_line(root: Path, file_day: str, *, usd: Optional[float], model: str = "openai/gpt-6-luna", sec: int = 30) -> Path:
    folder = root / "audit"
    folder.mkdir(parents=True, exist_ok=True)
    at = f"{file_day}T11:59:{sec:02d}Z"
    detail = {"status": 200, "model": model, "usd": usd, "tokensEstimated": False}
    doc = {"ts": at, "kind": engine_usage.RELAY_KIND, "agent": "del", "connection": chat_engine.CONNECTION_ID, "detail": json.dumps(detail)}
    path = folder / f"{file_day}.jsonl"
    with path.open("ab") as stream:
        stream.write((json.dumps(doc, ensure_ascii=False) + "\n").encode("utf-8"))
    return path


def _reference_old_summary(period: str, *, today: date, data_root: Path) -> dict[str, Any]:
    """D927 이전의 전량 `snapshot()` + 전량 `iter_turns(None, None)` 집계 참조 구현."""
    win = usage_summary.window(period, today=today)
    start, end = win["start"], win["end"]
    agents = list(roster.list_agents())
    team_names = chat_engine_leads.team_names()
    saved_team_ids = chat_engine_leads.team_ids()
    names = {**team_names, **{a["id"]: a.get("name") or a["id"] for a in agents if isinstance(a, dict) and a.get("id")}}
    for ident in usage_api_cost._PLATFORM_IDS:
        names.setdefault(ident, ident.title())
    owners = usage_ledger._owners(agents)
    models = usage_summary._models_table(agents)
    project_names = usage_summary._project_names()
    project_ids = usage_summary._project_ids()
    tables: dict[tuple, Any] = {}

    total = usage_summary._Slot()
    groups: dict[str, dict[Any, usage_summary._Slot]] = {dim: {} for dim in usage_summary.DIMENSIONS}
    labels: dict[str, dict[Any, dict[str, Any]]] = {dim: {} for dim in usage_summary.DIMENSIONS}
    days = {day: usage_summary._Slot() for day in win["days"]}

    def slot_of(dim: str, key: Any, label: dict[str, Any]) -> usage_summary._Slot:
        slot = groups[dim].get(key)
        if slot is None:
            slot = groups[dim][key] = usage_summary._Slot()
            labels[dim][key] = label
        return slot

    def add(dim: str, key: Any, label: dict[str, Any], **values: Any) -> None:
        slot_of(dim, key, label).add(**values)

    def project_label(key: Optional[str]) -> dict[str, Any]:
        return {"name": project_names.get(key, "Project") if key else None, "kind": "project" if key else "none"}

    for path, st in usage_ledger._run_files(start=start):
        rec = usage_ledger.record(path, st)
        if rec is None or rec["mock"] or not rec["date"] or rec["date"] < start or rec["date"] > end:
            continue
        at = usage_summary._utc_iso(rec.get("ts"))
        project = engine_usage.project_key(rec.get("workspace"))
        team = rec.get("team_id", rec.get("squad_id"))
        for entry in rec["entries"]:
            c = usage_api_cost._from_entry(rec, entry)
            entry_model = models.get(c["model"])
            kind = usage_api_cost.billing_kind(entry_model)
            if kind in usage_api_cost._FREE_KINDS:
                cost, reason = None, "subscription"
            else:
                key = (c["model"], c["submodel"])
                if key not in tables:
                    tables[key] = pricing.table_for(entry_model, c["submodel"]) if isinstance(entry_model, dict) else None
                cost, reason = usage_api_cost.price_call(entry_model, c, table=tables[key])
            values = {"chat": False, "tokens": c["total"], "floor": bool(c["estimated"]), "cost": cost, "reason": reason, "at": at}
            total.add(**values)
            if rec["date"] in days:
                days[rec["date"]].add(**values)
            for ident in usage_api_cost._attribute(owners, c):
                add("agent", ident, {"name": "Unattributed" if ident is None else names.get(ident) or chat_engine.gone_agent_name(ident), "kind": "agent"}, **values)
            add("model", c["model"], {"name": c["model"], "kind": "model"}, **values)
            add("team", team, {"name": (rec.get("team_name", rec.get("squad_name")) or team) if team else None, "kind": "team" if team else "none"}, **values)
            add("project", project, project_label(project), **values)

    source = engine_usage.snapshot(data_root)
    relay_model = engine_usage.relay_model(source=source)
    instances = chat_engines.InstanceReader()
    lineage = team_turns.TeamTurns(saved_team_ids=saved_team_ids, team_names=team_names)
    turns: list[tuple[dict[str, Any], Optional[tuple[str, str]]]] = []
    seen_saved_teams: set[str] = set()
    for t in engine_usage.iter_turns(None, None, source=source):
        direct = lineage.observe(t)
        if start <= t["date"] <= end:
            turns.append((t, direct))
            if direct is not None and direct[0] in lineage.saved_team_set:
                seen_saved_teams.add(direct[0])

    leads = chat_engine_leads.team_leads(seen_saved_teams) if seen_saved_teams else {}
    for t, direct in turns:
        relayed = t["agent_id"] in usage_api_cost._PLATFORM_IDS and t["driver"] == "codex"
        values = {"chat": True, "tokens": t["tokens_total"], "floor": t["floor"], "cost": None,
                  "reason": "relay" if relayed else "subscription", "at": t["at"]}
        total.add(**values)
        if t["date"] in days:
            days[t["date"]].add(**values)
        agent = t["agent_id"]
        lead = leads.get(direct[0]) if direct is not None else None
        if lead is not None:
            add("agent", lead["id"], {"name": lead["name"], "kind": "agent"}, **values)
        elif agent:
            add("agent", agent, {"name": names.get(agent) or chat_engine.gone_agent_name(agent), "kind": "agent"}, **values)
        else:
            instance = t["instance"] or "engine"
            other = t.get("connection") if t.get("connection") not in (None, chat_engine.CONNECTION_ID) else None
            name = instances.name(instance) or "Chat"
            owner = None if other else instances.agent(instance)
            add("agent", "basic:" + instance + (f"@{other}" if other else ""),
                {"name": f"{name} ({other})" if other else name, "kind": "chat", **({"connection": other} if other else {}),
                 **({"agent_id": owner} if owner else {})}, **values)
        model = (relay_model or t["model"]) if relayed else t["model"]
        add("model", model or "?", {"name": model or "?", "kind": "model"}, **values)
        team_info = lineage.team_of_turn(t, direct=direct)
        if team_info is not None:
            add("team", team_info[0], {"name": team_info[1], "kind": "team"}, **values)
        else:
            add("team", None, {"name": None, "kind": "none"}, **values)
        project = project_ids.get(t.get("project_id") or "") or t["project_key"]
        add("project", project, project_label(project), **values)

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
    for dim in usage_summary.DIMENSIONS:
        rows = [{"id": key, **labels[dim][key], **slot.as_dict()} for key, slot in groups[dim].items()]
        rows.sort(key=lambda r: (-(r["tokens"] or 0), -r["turns"], str(r["name"] or "").lower()))
        breakdown[dim] = rows
    breakdown["squad"] = [{**r, "kind": "squad"} if r["kind"] == "team" else r for r in breakdown["team"]]
    return {
        "period": {k: win[k] for k in ("id", "start", "end")},
        "engine": {"reporting": bool(source.engine), "configured": usage_summary._engine_configured()},
        "basis": {"price": "model_catalog", "chat": "engine_turn_reports", "runs": "run_ledger"},
        "totals": total.as_dict(),
        "breakdown": breakdown,
        "days": [{"date": day, **days[day].as_dict()} for day in win["days"]],
    }


def test_usage_summary_reads_only_window_plus_day_before_and_caches_day_rollups(world, monkeypatch):
    # 45일치 일별 감사 파일을 만든다
    for offset in range(45):
        day = (TODAY - timedelta(days=offset)).isoformat()
        for idx in range(5):
            _write_engine_line(world, day, idx, tokens_total=100 + offset)

    opened: list[str] = []
    parsed_turns: list[int] = []
    real_open = Path.open
    real_turn_dict = engine_usage._turn_dict

    def spy_open(self, mode="r", *args, **kwargs):
        if self.parent.name == "audit" and self.suffix == ".jsonl" and "r" in mode:
            opened.append(self.name)
        return real_open(self, mode, *args, **kwargs)

    def spy_turn_dict(doc):
        parsed_turns.append(1)
        return real_turn_dict(doc)

    monkeypatch.setattr(Path, "open", spy_open)
    monkeypatch.setattr(engine_usage, "_turn_dict", spy_turn_dict)

    # 7d 첫 조회: 요청 창(7일) + 하루 앞 = 8개 파일만 연다(이전 37개 파일은 열지 않는다)
    out_7d = usage_summary.summary("7d", today=TODAY, data_root=world)
    expected_7d_files = {(TODAY - timedelta(days=i)).isoformat() + ".jsonl" for i in range(8)}
    assert set(opened) == expected_7d_files
    assert out_7d["totals"]["turns"] == 35
    assert len(parsed_turns) == 40

    # 두 번째 7d 조회: 파일은 fstat 만 보고 행은 0건 파싱한다(일별 요약 캐시 적중)
    opened.clear()
    parsed_turns.clear()
    out_7d_warm = usage_summary.summary("7d", today=TODAY, data_root=world)
    assert parsed_turns == [], "second query must add up cached day rollups instead of reparsing rows"
    assert out_7d_warm["totals"] == out_7d["totals"]
    assert out_7d_warm["days"] == out_7d["days"]

    # today 조회: 어제 · 오늘 2개 파일만 보고 0건 파싱
    opened.clear()
    out_today = usage_summary.summary("today", today=TODAY, data_root=world)
    assert set(opened) == {f"{TODAY.isoformat()}.jsonl", f"{(TODAY - timedelta(days=1)).isoformat()}.jsonl"}
    assert parsed_turns == []
    assert out_today["totals"]["turns"] == 5

    # `engine_usage.snapshot(since_day=..., until_day=...)` 도 지정한 날만 읽고 기존 캐시를 날리지 않는다
    engine_usage._reset_for_tests()
    opened.clear()
    snap = engine_usage.snapshot(
        world,
        since_day=(TODAY - timedelta(days=2)).isoformat(),
        until_day=TODAY.isoformat(),
    )
    assert set(opened) == {(TODAY - timedelta(days=i)).isoformat() + ".jsonl" for i in range(3)}
    assert len(snap.engine) == 15


def test_team_chat_started_long_before_window_is_still_counted_for_its_team_hot_and_cold(world, monkeypatch):
    by_id = {a["id"]: dict(a) for a in roster.list_agents()}
    monkeypatch.setattr(roster, "get_agent", lambda aid: by_id.get(aid))
    saved_team("repo_care", "저장소 관리팀", lead="alpha")

    lead_day = (TODAY - timedelta(days=25)).isoformat()
    mid_day = (TODAY - timedelta(days=14)).isoformat()
    # 다른 빈 날 파일들(창 밖)
    for offset in range(1, 30):
        day = (TODAY - timedelta(days=offset)).isoformat()
        _write_engine_line(world, day, 99, tokens_total=50)

    # 25일 전 팀 리드 대화 시작 → 14일 전 멤버 1단계 → 오늘 멤버 2단계
    _write_engine_line(
        world, lead_day, 1, agent_id="squad--repo_care", instance="nabla-squad--repo_care",
        thread_id="thread-old-lead", tokens_total=1000,
    )
    _write_engine_line(
        world, mid_day, 2, agent_id="beta", instance="nabla-beta",
        thread_id="thread-mid-member", parent_thread_id="thread-old-lead", subagent=True, tokens_total=600,
    )
    _write_engine_line(
        world, TODAY.isoformat(), 3, agent_id="gamma", instance="nabla-gamma",
        thread_id="thread-today-nested", parent_thread_id="thread-mid-member", subagent=True, tokens_total=420,
    )

    # 차가운 프로세스(재시작 직후)에서 `today` 와 `7d` 모두 오래전 시작한 팀으로 귀속된다
    engine_usage._reset_for_tests()
    for period in ("today", "7d"):
        out = usage_summary.summary(period, today=TODAY, data_root=world)
        team_row = next(r for r in out["breakdown"]["team"] if r["id"] == "repo_care")
        assert team_row["name"] == "저장소 관리팀"
        assert team_row["tokens"] == 420 and team_row["turns"] == 1

    # 두 번째 조회는 오래된 파일을 다시 열지 않고 기억해 둔 작은 연결을 쓴다
    older_opens: list[str] = []
    real_open = Path.open
    cutoff = (TODAY - timedelta(days=1)).isoformat() + ".jsonl"

    def spy_open(self, mode="r", *args, **kwargs):
        if self.parent.name == "audit" and self.suffix == ".jsonl" and "r" in mode and self.name < cutoff:
            older_opens.append(self.name)
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", spy_open)
    out_warm = usage_summary.summary("today", today=TODAY, data_root=world)
    assert older_opens == []
    assert next(r for r in out_warm["breakdown"]["team"] if r["id"] == "repo_care")["tokens"] == 420


@pytest.mark.parametrize("period", ["today", "7d", "30d", "90d"])
def test_new_summary_matches_old_full_scan_reference_across_all_periods(world, monkeypatch, period):
    by_id = {a["id"]: dict(a) for a in roster.list_agents()}
    monkeypatch.setattr(roster, "get_agent", lambda aid: by_id.get(aid))
    saved_team("repo_care", "저장소 관리팀", lead="alpha")

    # 90일 보존 창 전체에 걸쳐 run · 일반 채팅 · 팀 리드 · 중첩 위임 · 동일 스레드 팀+일반 · Del 중계 · unknown/floor 턴을 만든다
    day_85 = (TODAY - timedelta(days=85)).isoformat()
    day_40 = (TODAY - timedelta(days=40)).isoformat()
    day_20 = (TODAY - timedelta(days=20)).isoformat()
    day_5 = (TODAY - timedelta(days=5)).isoformat()
    day_1 = (TODAY - timedelta(days=1)).isoformat()
    day_0 = TODAY.isoformat()

    write_run(world, "r-85", f"{day_85}T12:00:00", [call("acme-api", "alpha", tk(1000, 200))],
              structure={"meta": {"id": "repo_care", "name": "저장소 관리팀"}}, workspace={"path": "C:/work/web-app/sub"})
    write_run(world, "r-20", f"{day_20}T12:00:00", [call("noprice-api", "beta", tk(50, 50))],
              workspace={"path": "C:\\work\\web-app"})
    write_run(world, "r-5", f"{day_5}T12:00:00", [call("seat-cli", "seat", tk(300, 40)),
              call("acme-api", "alpha", {"input": 20, "output": 10, "total": 30}, tokens_estimated=True)])
    write_run(world, "r-0", f"{day_0}T12:00:00", [call("acme-api", "alpha", tk(500, 100))],
              structure={"meta": {"id": "repo_care", "name": "저장소 관리팀"}})

    # 창 밖 오래된 팀 대화와 중계 모델 기록
    _write_engine_line(world, day_85, 1, agent_id="squad--repo_care", instance="nabla-squad--repo_care",
                       thread_id="t-ancient-lead", tokens_total=900)
    _write_engine_line(world, day_40, 2, agent_id="beta", instance="nabla-beta",
                       thread_id="t-ancient-child", parent_thread_id="t-ancient-lead", subagent=True, tokens_total=700)
    _write_relay_line(world, day_40, usd=0.05, model="openai/gpt-6-luna")

    # 30d · 7d · today 안의 다양한 턴
    _write_engine_line(world, day_20, 3, agent_id="squad--old_checks", instance="nabla-squad--old_checks",
                       thread_id="t-gone-team", tokens_total=450)
    _write_engine_line(world, day_20, 4, agent_id="alpha", instance="nabla-alpha",
                       thread_id="t-plain-20", tokens_total=None, floor=False)
    _write_engine_line(world, day_5, 5, agent_id=engine_usage.BASIC_AGENT, instance="claudeAgent",
                       thread_id="t-basic-5", tokens_total=1200, floor=True, project_key=None)
    _write_engine_line(world, day_5, 6, agent_id=engine_usage.BASIC_AGENT, instance="claudeAgent",
                       connection="second-engine", thread_id="t-other-conn", tokens_total=330)
    _write_engine_line(world, day_1, 7, agent_id="del", instance="nabla-del", driver="codex",
                       model="openrouter-luna", thread_id="t-del-1", tokens_total=800)
    _write_relay_line(world, day_1, usd=0.0125, model="openai/gpt-6-luna", sec=10)
    # 오늘: 85일 전 팀 대화의 손자 위임 턴 + 같은 스레드에 부모 없이 온 후속 턴(코너 케이스) + 일반 턴 + Del 중계
    _write_engine_line(world, day_0, 8, agent_id="gamma", instance="nabla-gamma",
                       thread_id="t-today-grandchild", parent_thread_id="t-ancient-child", subagent=True, tokens_total=510)
    _write_engine_line(world, day_0, 9, agent_id="gamma", instance="nabla-gamma",
                       thread_id="t-today-grandchild", parent_thread_id=None, subagent=False, tokens_total=190)
    _write_engine_line(world, day_0, 10, agent_id="alpha", instance="nabla-alpha",
                       thread_id="t-today-plain", tokens_total=640)
    _write_engine_line(world, day_0, 11, agent_id="del", instance="nabla-del", driver="codex",
                       model="openrouter-luna", thread_id="t-del-0", tokens_total=400)
    _write_relay_line(world, day_0, usd=0.004, model="openai/gpt-6-luna", sec=25)

    # 차가운 상태에서 구 참조본과 신 구현 비교, 이어 따뜻한 두 번째 호출도 비교
    engine_usage._reset_for_tests()
    old = _reference_old_summary(period, today=TODAY, data_root=world)

    engine_usage._reset_for_tests()
    new_cold = usage_summary.summary(period, today=TODAY, data_root=world)
    new_warm = usage_summary.summary(period, today=TODAY, data_root=world)

    for label, got in (("cold", new_cold), ("warm", new_warm)):
        trimmed = {k: v for k, v in got.items() if k != "as_of"}
        assert trimmed == old, f"{period} ({label}) mismatch"

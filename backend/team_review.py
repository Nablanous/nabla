"""저장한 팀이 지난 기간에 무엇을 했는지 기록에서 재고 고칠 것을 말한다(D914).

원장(`engine_usage`, `usage_ledger`), 루틴 이력(`automations/store`), 프로젝트 세션의 병합 PR
(`project_sessions.engine_sessions`)을 읽기만 한다. 새로 저장하지 않고 모델도 부르지 않는다.
서버 없이 `data_root` 만으로도 돈다(`scripts/our_week.py`, `nabla teams review`).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from backend import (
    availability,
    chat_engine,
    chat_engine_leads,
    chat_engines,
    engine_usage,
    optional_modules,
    orchestration,
    project_sessions,
    projects,
    read_scope,
    roster,
    single,
    storage,
    team_turns,
    usage_api_cost,
    usage_ledger,
    usage_summary,
)
from backend.chat_engine import EngineError

PERIODS = ("7d", "30d")

# 문턱 - 2026-12-29 ~ 31 다섯 팀 실측에서 잡은 기준(D914)
ENOUGH = 20                     # 이보다 적은 차례는 우연이 크므로 고칠 것을 말하지 않는다
MIN_PERSON_TURNS = 5            # 한 사람의 실패율 · 도움 · 검토 · 설정을 재는 최소 차례 수
FAIL_RATE = 0.25                # 네 번 중 한 번 이상 실패하면 설정이나 도구의 문제로 본다
MIN_OVERLAPPED = 5              # 우연한 겹침을 빼고 반복 겹침만 짚는다
OVERLAP_RATE = 0.20             # 다섯 회차 중 하나 이상 겹치면 주기가 일보다 짧다
MIN_COMPLETED_ROUNDS = 10       # 빈손 비율을 재는 최소 완료 회차 수
QUIET_RATE = 0.40               # 열 회차 중 넷 이상이 빈손이면 시계 대신 바뀐 것으로 깨울 만하다
MIN_OTHER_MEMBERS = 2           # 리더 외 멤버가 둘 이상일 때만 리더 편중을 짚는다
LEAD_TOKEN_SHARE = 0.75         # 토큰의 3/4 이상을 리더가 쓰면 멤버에게 일이 가지 않는다
HELPER_DELEGATED_SHARE = 0.10   # 맡긴 차례의 10% 이상을 팀 밖 에이전트가 맡으면 팀에 넣을 만하다
SAME_MAKER_SHARE = 0.70         # 작업 토큰의 70% 이상과 같은 회사 모델이 검토하면 같은 실수를 놓친다
MAX_PROJECTS = 5                # PR 조회가 느려지지 않게 차례가 많던 프로젝트 다섯까지만 읽는다


@dataclass
class _Person:
    key: Any
    agent_id: Optional[str]
    node_id: Optional[str]
    name: str
    part: str                           # lead | member | helper
    turns: int = 0
    failed: int = 0
    tokens: int = 0
    seconds: float = 0.0
    has_seconds: bool = False
    efforts: Counter[str] = field(default_factory=Counter)
    models: Counter[str] = field(default_factory=Counter)
    drivers: Counter[str] = field(default_factory=Counter)
    token_by_model: list[tuple[Optional[str], Optional[str], int]] = field(default_factory=list)


@dataclass
class _PeriodAcc:
    turns: int = 0
    failed: int = 0
    tokens: int = 0
    floor: bool = False
    seconds: float = 0.0
    has_seconds: bool = False
    people: dict[Any, _Person] = field(default_factory=dict)

    def add(
        self,
        person: _Person,
        *,
        tokens: Optional[int],
        floor: bool,
        seconds: Optional[float],
        failed: bool,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        driver: Optional[str] = None,
    ) -> None:
        self.turns += 1
        person.turns += 1
        if failed:
            self.failed += 1
            person.failed += 1
        if tokens is None:
            self.floor = True
        else:
            self.tokens += tokens
            person.tokens += tokens
            if tokens > 0:
                person.token_by_model.append((model, driver, tokens))
            if floor:
                self.floor = True
        if seconds is not None:
            self.seconds += seconds
            self.has_seconds = True
            person.seconds += seconds
            person.has_seconds = True
        if effort:
            person.efforts[effort] += 1
        if model:
            person.models[model] += 1
        if driver:
            person.drivers[driver] += 1


@dataclass
class _RoutineStats:
    ident: str
    name: str
    started: int = 0
    completed_ok: int = 0
    quiet: Optional[int] = 0
    overlapped: int = 0
    failed: int = 0


def _local_datetime(stamp: Any) -> Optional[datetime]:
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone()


def _local_day(stamp: Any) -> Optional[str]:
    local = _local_datetime(stamp)
    return local.date().isoformat() if local is not None else None


def _most_common(counts: Counter[str], *, min_known: int = MIN_PERSON_TURNS) -> Optional[str]:
    if sum(counts.values()) < min_known:
        return None
    return min(counts.items(), key=lambda item: (-item[1], item[0]))[0]


def _seed_people(
    members: list[dict[str, Any]],
    lead: Optional[dict[str, Any]],
    names: dict[str, str],
) -> tuple[dict[Any, _Person], Optional[str], Optional[str], dict[str, str]]:
    """팀의 리드와 멤버를 0 으로 먼저 세운다 - 한 번도 일하지 않은 멤버도 보인다."""
    people: dict[Any, _Person] = {}
    lead_node_id = lead["id"] if isinstance(lead, dict) else None
    lead_agent_id = lead.get("agent_ref") if isinstance(lead, dict) and isinstance(lead.get("agent_ref"), str) and lead.get("agent_ref") else None
    member_nodes: dict[str, str] = {}

    if lead_node_id is not None:
        role = lead.get("role") if isinstance(lead.get("role"), dict) else {}
        lead_name = (
            names.get(lead_agent_id)
            or (chat_engine.gone_agent_name(lead_agent_id) if lead_agent_id else None)
            or str(role.get("title") or "").strip()
            or lead_node_id
        )
        key: Any = ("agent", lead_agent_id) if lead_agent_id else ("node", lead_node_id)
        people[key] = _Person(key=key, agent_id=lead_agent_id, node_id=lead_node_id, name=lead_name, part="lead")

    for node in members:
        nid = node["id"]
        if nid == lead_node_id:
            continue
        ref = node.get("agent_ref") if isinstance(node.get("agent_ref"), str) and node.get("agent_ref") else None
        if ref is not None and (ref == lead_agent_id or ref in member_nodes):
            continue
        role = node.get("role") if isinstance(node.get("role"), dict) else {}
        label = (
            names.get(ref)
            or (chat_engine.gone_agent_name(ref) if ref else None)
            or str(role.get("title") or "").strip()
            or nid
        )
        if ref is not None:
            member_nodes[ref] = nid
            key = ("agent", ref)
        else:
            key = ("node", nid)
        people[key] = _Person(key=key, agent_id=ref, node_id=nid, name=label, part="member")

    return people, lead_node_id, lead_agent_id, member_nodes


def _slot_for(
    acc: _PeriodAcc,
    *,
    is_direct: bool,
    agent_id: Optional[str],
    instance: Optional[str],
    connection: Optional[str],
    lead_node_id: Optional[str],
    lead_agent_id: Optional[str],
    member_nodes: dict[str, str],
    names: dict[str, str],
    instances: chat_engines.InstanceReader,
    team_name: str,
) -> _Person:
    if is_direct:
        key: Any = ("agent", lead_agent_id) if lead_agent_id else ("node", lead_node_id) if lead_node_id else ("lead", "")
        if key not in acc.people:
            acc.people[key] = _Person(
                key=key,
                agent_id=lead_agent_id,
                node_id=lead_node_id,
                name=names.get(lead_agent_id or "") or team_name,
                part="lead",
            )
        return acc.people[key]

    if agent_id:
        key = ("agent", agent_id)
        if key in acc.people:
            return acc.people[key]
        part = "lead" if agent_id == lead_agent_id else "member" if agent_id in member_nodes else "helper"
        node_id = lead_node_id if part == "lead" else member_nodes.get(agent_id)
        label = names.get(agent_id) or chat_engine.gone_agent_name(agent_id)
        acc.people[key] = _Person(key=key, agent_id=agent_id, node_id=node_id, name=label, part=part)
        return acc.people[key]

    inst = instance or "engine"
    other = connection if connection not in (None, chat_engine.CONNECTION_ID) else None
    key = ("basic", inst, other)
    if key not in acc.people:
        base_name = instances.name(inst) or "Chat"
        label = f"{base_name} ({other})" if other else base_name
        acc.people[key] = _Person(key=key, agent_id=None, node_id=None, name=label, part="helper")
    return acc.people[key]


def _count_routines(team_id: str, start: str, end: str) -> tuple[Optional[dict[str, Any]], list[_RoutineStats]]:
    from backend.automations import store

    routines = [
        row for row in store.list_definitions()
        if row.get("runner") == "team" and isinstance(row.get("owner"), dict) and row["owner"].get("team_id") == team_id
    ]
    if not routines:
        return None, []

    start_day = date.fromisoformat(start)
    start_midnight = datetime.combine(start_day, time.min).astimezone()
    limit = getattr(store, "_EVENT_LIMIT", 1000)
    stats: list[_RoutineStats] = []
    any_truncated = False
    quiet_unknown = False

    for routine in routines:
        ident = routine["id"]
        name = str(routine.get("name") or "").strip() or ident
        when = (routine.get("notify") or {}).get("when", "changed") if isinstance(routine.get("notify"), dict) else "changed"
        knows_quiet = when == "changed"
        raw = store.read(store.path("state", ident, "events.json"), [])
        events = [ev for ev in raw if isinstance(ev, dict)] if isinstance(raw, list) else []
        entry = _RoutineStats(ident=ident, name=name, quiet=0 if knows_quiet else None)

        # 이력은 1,000줄만 남는다 - 앞부분이 잘려 기간을 다 덮지 못하면 합계는 모름이다. 비율은 남은 회차로도 맞으므로 제안은 그대로 낸다
        if len(events) >= limit:
            oldest = next((dt for ev in events if (dt := _local_datetime(ev.get("at"))) is not None), None)
            if oldest is not None and oldest > start_midnight:
                any_truncated = True

        suppressed: set[str] = set()
        if knows_quiet:
            for ev in events:
                if ev.get("event") == "notify.suppressed":
                    rid = ev.get("round") or ev.get("run_id")
                    if isinstance(rid, str) and rid:
                        suppressed.add(rid)
        else:
            quiet_unknown = True

        for ev in events:
            day = _local_day(ev.get("at"))
            if day is None or day < start or day > end:
                continue
            kind = ev.get("event")
            if kind == "automation.fired":
                entry.started += 1
            elif kind == "automation.skipped" and ev.get("reason") == "overlap":
                entry.overlapped += 1
            elif kind == "automation.completed":
                if ev.get("result") == "completed":
                    entry.completed_ok += 1
                    if knows_quiet:
                        rid = ev.get("round") or ev.get("run_id")
                        if isinstance(rid, str) and rid in suppressed:
                            entry.quiet = (entry.quiet or 0) + 1
                else:
                    entry.failed += 1
        stats.append(entry)

    if any_truncated:
        return None, stats
    total = {
        "started": sum(s.started for s in stats),
        "quiet": None if quiet_unknown else sum(s.quiet or 0 for s in stats),
        "overlapped": sum(s.overlapped for s in stats),
        "failed": sum(s.failed for s in stats),
    }
    return total, stats


def _count_pull_requests(
    project_counts: Counter[str],
    project_keys: Counter[str],
    team_threads: set[str],
    now_win: dict[str, Any],
    before_win: dict[str, Any],
    read_sessions: Optional[Callable[[dict[str, Any]], dict[str, Any]]],
) -> tuple[Optional[int], Optional[int]]:
    try:
        listed = projects.list_projects(include_hidden=True)
    except Exception:  # noqa: BLE001 - 프로젝트 등록부를 못 읽으면 PR 수만 모름으로 둔다
        return None, None
    by_id = {projects.project_id(p["project_key"]): p for p in listed if isinstance(p, dict) and isinstance(p.get("project_key"), str)}
    by_key = {p["project_key"]: p for p in listed if isinstance(p, dict) and isinstance(p.get("project_key"), str)}

    # 등록한 폴더 밖(워크트리)에서 돈 차례에는 원장이 프로젝트를 적지 않는다 - 적힌 프로젝트부터 보고 나머지도 이어서 본다
    named = [
        *(by_id.get(pid) for pid, _ in project_counts.most_common()),
        *(by_key.get(pkey) for pkey, _ in project_keys.most_common()),
        *by_id.values(),
    ]
    picked = list({proj["project_key"]: proj for proj in named if proj is not None}.values())[:MAX_PROJECTS]

    reader = read_sessions or (lambda proj: project_sessions.engine_sessions(proj, fresh=False))
    met = False
    now_urls: set[str] = set()
    before_urls: set[str] = set()
    now_start, now_end = now_win["start"], now_win["end"]
    before_start, before_end = before_win["start"], before_win["end"]

    for proj in picked:
        try:
            doc = reader(proj)
        except (EngineError, OSError):
            return None, None
        if not isinstance(doc, dict) or doc.get("state") != "ok":
            return None, None
        for row in (*(doc.get("rows") or ()), *(doc.get("archived") or ())):
            if not isinstance(row, dict):
                continue
            tid = row.get("threadId")
            if not isinstance(tid, str) or (tid not in team_threads and engine_usage._atom(tid) not in team_threads):
                continue
            met = True
            for pr in row.get("mergedPullRequests") or ():
                if not isinstance(pr, dict):
                    continue
                url = pr.get("url")
                day = _local_day(pr.get("mergedAt"))
                if not isinstance(url, str) or not url or day is None:
                    continue
                if now_start <= day <= now_end:
                    now_urls.add(url)
                if before_start <= day <= before_end:
                    before_urls.add(url)
    # 팀의 대화를 하나도 만나지 못했으면 0 이 아니라 모른다
    return (len(now_urls), len(before_urls)) if met else (None, None)


def _format_period(acc: _PeriodAcc, *, pull_requests: Optional[int], rounds: Optional[dict[str, Any]]) -> dict[str, Any]:
    rows = sorted(
        acc.people.values(),
        key=lambda p: (-p.tokens, -p.turns, 0 if p.part == "lead" else 1 if p.part == "member" else 2, p.name.casefold()),
    )
    people = []
    for person in rows:
        share = round(person.tokens / acc.tokens, 2) if acc.tokens > 0 else 0.0
        hours = round(person.seconds / 3600.0, 1) if person.has_seconds else (0.0 if person.turns == 0 else None)
        people.append({
            "agent_id": person.agent_id,
            "node_id": person.node_id,
            "name": person.name,
            "part": person.part,
            "turns": person.turns,
            "failed": person.failed,
            "tokens": person.tokens,
            "share": share,
            "hours": hours,
        })
    hours = round(acc.seconds / 3600.0, 1) if acc.has_seconds else (0.0 if acc.turns == 0 else None)
    return {
        "turns": acc.turns,
        "failed": acc.failed,
        "tokens": acc.tokens,
        "floor": acc.floor,
        "hours": hours,
        "pull_requests": pull_requests,
        "rounds": rounds,
        "people": people,
    }


def _roster_model_and_efforts(
    doc: Optional[dict[str, Any]],
    observed_model: Optional[str],
    models: dict[str, dict[str, Any]],
) -> tuple[Optional[str], Optional[str], list[str]]:
    """로스터와 카탈로그에서 (비교할 모델, 로스터 강도, 그 모델이 받는 강도 목록)을 꺼낸다."""
    if not isinstance(doc, dict):
        return observed_model, None, []
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    model_id = engine.get("model_id") if isinstance(engine.get("model_id"), str) else None
    submodel = engine.get("submodel") if isinstance(engine.get("submodel"), str) and engine.get("submodel") else None
    entry = models.get(model_id) if model_id else None
    if entry is None:
        try:
            entry = roster.virtual_model_entry(doc)
        except Exception:  # noqa: BLE001 - 로스터 한 편이 전체 점검을 막지 않는다
            entry = None
    fallback_model = submodel or (availability.default_model_name(entry) if isinstance(entry, dict) else None) or model_id
    chosen_model = observed_model or fallback_model
    roster_effort = harness.get("effort") if isinstance(harness.get("effort"), str) and harness.get("effort") else None
    efforts: list[str] = []
    if isinstance(entry, dict):
        sub_map = entry.get("submodel_efforts") if isinstance(entry.get("submodel_efforts"), dict) else {}
        if chosen_model and chosen_model in sub_map:
            efforts = single.supported_efforts(entry, chosen_model)
        elif submodel and submodel in sub_map:
            efforts = single.supported_efforts(entry, submodel)
        else:
            efforts = single.supported_efforts(entry, chosen_model)
    return chosen_model, roster_effort, efforts


def _node_about(node: Optional[dict[str, Any]], doc: Optional[dict[str, Any]], fallback_name: str) -> tuple[str, list[str]]:
    role = node.get("role") if isinstance(node, dict) and isinstance(node.get("role"), dict) else {}
    role_title = str(role.get("title") or "").strip()
    role_prompt = str(node.get("role_prompt") or "").strip() if isinstance(node, dict) else ""
    desc = roster.about(doc) if isinstance(doc, dict) else ""
    title = role_title or fallback_name
    parts = [text for text in (title, role_prompt, desc) if text]
    return title, parts


def _selection_changes(
    people: list[_Person],
    nodes_by_id: dict[str, dict[str, Any]],
    agent_docs: dict[str, dict[str, Any]],
    models: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """비공개 선택 꾸러미가 있을 때만 `stronger` · `same_maker` · `cheaper` 제안을 낸다."""
    if not optional_modules.present("backend.selection"):
        return [], [], []
    from backend.selection import again

    stronger: list[dict[str, Any]] = []
    cheaper: list[dict[str, Any]] = []
    reviewers: list[dict[str, Any]] = []
    builder_tokens: dict[Optional[str], int] = {}

    for person in people:
        doc = agent_docs.get(person.agent_id) if person.agent_id else None
        node = nodes_by_id.get(person.node_id) if person.node_id else None
        title, about = _node_about(node, doc, person.name)
        role = again.role_of(is_lead=person.part == "lead", title=title, about=about)

        observed_model = _most_common(person.models)
        observed_effort = _most_common(person.efforts)
        model, roster_effort, efforts = _roster_model_and_efforts(doc, observed_model, models)
        effort = observed_effort or roster_effort

        if person.part in ("lead", "member") and person.agent_id and person.turns > 0:
            advice = again.advise(about, role=role, model=model, effort=effort, efforts=efforts)
            if advice is not None:
                if advice["kind"] == "stronger":
                    stronger.append({
                        "kind": "stronger",
                        "title": f"{person.name} could use more effort",
                        "fact": f"{advice['effort']} scores {advice['points']:.1f} points higher",
                        "target": {"type": "agent", "id": person.agent_id},
                    })
                elif advice["kind"] == "cheaper":
                    pct = int(round(advice["times"] * 100))
                    cheaper.append({
                        "kind": "cheaper",
                        "title": f"{person.name} could use less effort",
                        "fact": f"{advice['effort']} is as good for this work at {pct}% of the cost",
                        "target": {"type": "agent", "id": person.agent_id},
                    })

        if role == "reviewer":
            if person.agent_id and person.turns >= MIN_PERSON_TURNS:
                driver = _most_common(person.drivers, min_known=1)
                maker = again.maker_of(model, driver)
                reviewers.append({"agent_id": person.agent_id, "name": person.name, "maker": maker})
        elif role != "lead":
            for turn_model, turn_driver, tok in person.token_by_model:
                maker = again.maker_of(turn_model, model, turn_driver)
                builder_tokens[maker] = builder_tokens.get(maker, 0) + tok

    same_maker = [
        {
            "kind": "same_maker",
            "title": f"{item['name']} checks its own maker's work",
            "fact": f"{item['company']} checks {item['company']}",
            "target": {"type": "agent", "id": item["agent_id"]},
        }
        for item in again.same_maker(reviewers, builder_tokens, threshold=SAME_MAKER_SHARE)
    ]
    return stronger, same_maker, cheaper


def _build_changes(
    now_acc: _PeriodAcc,
    routines: list[_RoutineStats],
    nodes_by_id: dict[str, dict[str, Any]],
    agent_docs: dict[str, dict[str, Any]],
    models: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    if now_acc.turns < ENOUGH:
        return []

    people = sorted(
        now_acc.people.values(),
        key=lambda p: (-p.tokens, -p.turns, 0 if p.part == "lead" else 1 if p.part == "member" else 2, p.name.casefold()),
    )
    changes: list[dict[str, Any]] = []

    # 1. failing
    for person in people:
        if person.agent_id and person.turns >= MIN_PERSON_TURNS and person.failed / person.turns >= FAIL_RATE:
            changes.append({
                "kind": "failing",
                "title": f"{person.name} often fails",
                "fact": f"{person.failed} of {person.turns} turns",
                "target": {"type": "agent", "id": person.agent_id},
            })

    stronger, same_maker, cheaper = _selection_changes(people, nodes_by_id, agent_docs, models)

    # 2. stronger
    changes.extend(stronger)

    # 3. same_maker
    changes.extend(same_maker)

    # 4. overlapping
    for routine in routines:
        total = routine.started + routine.overlapped
        if routine.overlapped >= MIN_OVERLAPPED and total > 0 and routine.overlapped / total >= OVERLAP_RATE:
            changes.append({
                "kind": "overlapping",
                "title": f"{routine.name} starts before the last round ends",
                "fact": f"{routine.overlapped} of {total} rounds skipped",
                "target": {"type": "routine", "id": routine.ident},
            })

    # 5. quiet
    for routine in routines:
        if routine.quiet is None:
            continue
        if routine.completed_ok >= MIN_COMPLETED_ROUNDS and routine.quiet / routine.completed_ok >= QUIET_RATE:
            changes.append({
                "kind": "quiet",
                "title": f"{routine.name} often finds nothing",
                "fact": f"{routine.quiet} of {routine.completed_ok} rounds",
                "target": {"type": "routine", "id": routine.ident},
            })

    # 6. lead_alone
    other_members = [person for person in people if person.part == "member"]
    lead = next((person for person in people if person.part == "lead"), None)
    if (
        lead is not None
        and lead.node_id
        and len(other_members) >= MIN_OTHER_MEMBERS
        and now_acc.tokens > 0
        and lead.tokens / now_acc.tokens >= LEAD_TOKEN_SHARE
    ):
        pct = int(round((lead.tokens / now_acc.tokens) * 100))
        changes.append({
            "kind": "lead_alone",
            "title": f"{lead.name} does most of the work",
            "fact": f"{pct}% of the tokens",
            "target": {"type": "member", "id": lead.node_id},
        })

    # 7. helper
    delegated_turns = sum(person.turns for person in people if person.part != "lead")
    for person in people:
        if person.part != "helper" or not person.agent_id:
            continue
        doc = agent_docs.get(person.agent_id)
        if doc is None or roster.agent_class(doc) != roster.CUSTOM:      # 지운 에이전트와 기본 에이전트는 팀에 넣을 수 없다
            continue
        if person.turns >= MIN_PERSON_TURNS and delegated_turns > 0 and person.turns / delegated_turns >= HELPER_DELEGATED_SHARE:
            changes.append({
                "kind": "helper",
                "title": f"{person.name} is not in this team",
                "fact": f"Helped {person.turns} times",
                "target": {"type": "agent", "id": person.agent_id},
            })

    # 8. cheaper
    changes.extend(cheaper)

    # 9. unused
    for person in people:
        if person.part == "member" and person.turns == 0 and person.node_id:
            changes.append({
                "kind": "unused",
                "title": f"{person.name} was not used",
                "fact": f"0 of {now_acc.turns} turns",
                "target": {"type": "member", "id": person.node_id},
            })

    return changes


def review(
    team_id: str,
    period: Any = "7d",
    *,
    today: Optional[date] = None,
    data_root: Optional[Path] = None,
    read_sessions: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """저장한 팀의 지난 기간과 바로 앞 같은 기간의 활동 및 개선 제안을 계산한다."""
    if period not in PERIODS:
        raise ValueError("period must be one of: " + ", ".join(PERIODS))
    with storage.using_root(data_root), read_scope.scope():
        struct = storage.get_structure(team_id)
        if struct is None:
            raise KeyError(team_id)

        meta = struct.get("meta") if isinstance(struct.get("meta"), dict) else {}
        team_name = str(meta.get("name") or "").strip() or team_id
        now_win = usage_summary.window(period, today=today)
        before_end = date.fromisoformat(now_win["start"]) - timedelta(days=1)
        before_win = usage_summary.window(period, today=before_end)
        now_start, now_end = now_win["start"], now_win["end"]
        before_start, before_end_iso = before_win["start"], before_win["end"]

        try:
            agents = list(roster.list_agents())
        except Exception:  # noqa: BLE001 - 로스터 한 편의 손상이 점검을 막지 않는다
            agents = []
        agent_docs = {a["id"]: a for a in agents if isinstance(a, dict) and isinstance(a.get("id"), str)}
        names = {aid: str(doc.get("name") or "").strip() or aid for aid, doc in agent_docs.items()}
        owners = usage_ledger._owners(agents)
        try:
            models = {row["id"]: row for row in storage.read_model_rows() if isinstance(row, dict) and isinstance(row.get("id"), str)}
        except Exception:  # noqa: BLE001 - 카탈로그를 못 읽어도 기본 점검은 돌아간다
            models = {}

        readable = storage.graph_readable(struct.get("graph"))
        members = [n for n in orchestration.members_of(struct) if not n.get("is_template")] if readable else []
        lead = chat_engine_leads.lead_node(struct) if readable else None
        nodes_by_id = {n["id"]: n for n in members}

        now_people, lead_node_id, lead_agent_id, member_nodes = _seed_people(members, lead, names)
        before_people, _, _, _ = _seed_people(members, lead, names)
        now_acc = _PeriodAcc(people=now_people)
        before_acc = _PeriodAcc(people=before_people)

        instances = chat_engines.InstanceReader()
        source = engine_usage.snapshot(data_root or storage.root())
        lineage = team_turns.TeamTurns()
        observed: list[tuple[dict[str, Any], Optional[tuple[str, str]]]] = []
        for turn in engine_usage.iter_turns(None, None, source=source):
            direct = lineage.observe(turn)
            day = turn["date"]
            if before_start <= day <= now_end:
                observed.append((turn, direct))

        project_counts: Counter[str] = Counter()
        project_keys: Counter[str] = Counter()
        for turn, direct in observed:
            team_info = lineage.team_of_turn(turn, direct=direct)
            if team_info is None or team_info[0] != team_id:
                continue
            day = turn["date"]
            if now_start <= day <= now_end:
                target = now_acc
            elif before_start <= day <= before_end_iso:
                target = before_acc
            else:
                continue
            if turn.get("project_id"):
                project_counts[turn["project_id"]] += 1
            elif turn.get("project_key"):
                project_keys[turn["project_key"]] += 1
            person = _slot_for(
                target,
                is_direct=direct is not None and direct[0] == team_id,
                agent_id=turn.get("agent_id"),
                instance=turn.get("instance"),
                connection=turn.get("connection"),
                lead_node_id=lead_node_id,
                lead_agent_id=lead_agent_id,
                member_nodes=member_nodes,
                names=names,
                instances=instances,
                team_name=team_name,
            )
            target.add(
                person,
                tokens=turn.get("tokens_total"),
                floor=bool(turn.get("floor")),
                seconds=turn.get("seconds"),
                failed=turn.get("status") == "failed",
                model=turn.get("model"),
                effort=turn.get("effort"),
                driver=turn.get("driver"),
            )

        # Nabla 자기 실행기(run.json) 기록도 같은 줄에 더한다(mock run 제외)
        for path, st in usage_ledger._run_files(start=before_start):
            rec = usage_ledger.record(path, st)
            if rec is None or rec["mock"] or not rec["date"]:
                continue
            rec_team = rec.get("team_id", rec.get("squad_id"))
            if rec_team != team_id:
                continue
            day = rec["date"]
            if now_start <= day <= now_end:
                target = now_acc
            elif before_start <= day <= before_end_iso:
                target = before_acc
            else:
                continue
            for entry in rec["entries"]:
                call = usage_api_cost._from_entry(rec, entry)
                ident = usage_api_cost._attribute(owners, call)[0]
                if ident:
                    person = _slot_for(
                        target,
                        is_direct=False,
                        agent_id=ident,
                        instance=None,
                        connection=None,
                        lead_node_id=lead_node_id,
                        lead_agent_id=lead_agent_id,
                        member_nodes=member_nodes,
                        names=names,
                        instances=instances,
                        team_name=team_name,
                    )
                else:
                    label = call["model"] if call["model"] and call["model"] != "?" else "Unattributed"
                    key = ("run-model", label)
                    person = target.people.get(key)
                    if person is None:
                        person = target.people[key] = _Person(key=key, agent_id=None, node_id=None, name=label, part="helper")
                run_model = call["submodel"] or (call["model"] if call["model"] != "?" else None)
                run_effort = entry.get("effort") if isinstance(entry.get("effort"), str) and entry.get("effort") else None
                target.add(
                    person,
                    tokens=call["total"],
                    floor=bool(call["estimated"]),
                    seconds=usage_ledger.number(entry.get("seconds")),
                    failed=entry.get("status") in ("failed", "timeout", "parse_error"),
                    model=run_model,
                    effort=run_effort,
                )

        now_rounds, now_routine_stats = _count_routines(team_id, now_start, now_end)
        before_rounds, _ = _count_routines(team_id, before_start, before_end_iso)

        team_threads = lineage.threads_of(team_id)
        now_prs, before_prs = _count_pull_requests(project_counts, project_keys, team_threads, now_win, before_win, read_sessions)

        now_doc = _format_period(now_acc, pull_requests=now_prs, rounds=now_rounds)
        before_doc = _format_period(before_acc, pull_requests=before_prs, rounds=before_rounds) if before_acc.turns > 0 else None
        changes = _build_changes(now_acc, now_routine_stats, nodes_by_id, agent_docs, models)

        return {
            "team": {"id": team_id, "name": team_name},
            "period": {"id": now_win["id"], "start": now_start, "end": now_end},
            "now": now_doc,
            "before": before_doc,
            "changes": changes,
        }

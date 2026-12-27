"""run 의 노드 하나를 눌렀을 때의 카드(D765) — 누구이고, 무엇을 갖췄고, 그 세션에 지금 말을 걸 수 있는가, 안에서 어떤 하위 에이전트가 도는가.

스웜은 에이전트가 수십 · 수백이라 세션을 하나씩 열어 볼 수 없다. 지도에서 누른 하나의 답을 이 한 벌로 준다. 보통 팀의 노드에도 같다.

새로 재거나 부르지 않는다: 그 run 의 문서 · 노드 상태 · 실행 기록 · 스웜 장부 · 작업 기록(`turn_trace`)과 로스터를 모을 뿐이다. 모르는 것은 None 이고 지어내지 않는다 —
하위 에이전트는 벤더가 알린 것만 보인다. 작업 폴더의 경로와 계정 이메일은 싣지 않는다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Optional

from backend import node_chat, run_record, swarm, swarm_view, turn_trace

SUBAGENTS_SHOWN = 100           # 한 노드에서 보이는 하위 에이전트 호출
STEPS_SHOWN = 12                # 하위 에이전트 하나에서 보이는 마지막 단계
TOOLS_SHOWN = 24
INSTANCES_SHOWN = 200
EXECUTIONS_SHOWN = 20
TEXT_CHARS = 400
_EXECUTION = ("iteration", "status", "reason", "error", "model", "seconds", "tokens", "cost_usd", "effort", "permission")
_STATE = ("state", "reason", "iteration", "started_at", "ended_at", "agent_id")
_BUSY = "This agent is still working"
_RUN_BUSY = "Opens when the run ends"


def live_view(runner: Any, node: str) -> dict[str, Any]:
    """도는 run 을 끝난 run 의 문서(`run.json`)와 같은 모양으로 — 이 노드의 카드가 읽는 것만. 이벤트 루프에서 부른다: 러너가 고치고 있는 상태와 기록을 여기서 베낀다. 전부를 베끼면
    조각이 만 개인 스웜에서 카드가 열려 있는 동안 몇 초마다 루프가 수십 ms 씩 선다(D851). 갈라진 호출은 보일 것만 베끼고 모두 몇인지는 수(`instances`)로 준다."""
    states, under = runner.node_states, f"{node}#"
    split = [nid for nid in states if nid.startswith(under)]
    return {"structure": runner.structure, "node_states": {nid: dict(states[nid]) for nid in (node, *split[-INSTANCES_SHOWN:]) if nid in states}, "instances": len(split),
            "node_executions": [dict(r) for r in runner.node_executions if r.get("node") == node],
            "heard": run_record.heard(runner, node=node)}


def card(run_id: str, node: str, run: dict[str, Any], *, run_dir: Path, live: bool = False, typed: bool = False,
         swarms: Iterable[dict[str, Any]] = ()) -> Optional[dict[str, Any]]:
    """카드 한 벌. 이 run 에 없는 노드면 None. `typed` 는 그 노드의 터미널이 지금 열려 있다는 뜻이고, `swarms` 는 이 run 의 스웜 장부들이다. 파일을 읽으므로 스레드에서 부른다."""
    states = run.get("node_states") if isinstance(run.get("node_states"), dict) else {}
    docs = list(swarms)
    link = _link(node, docs)
    spec = _spec(run, node, states, link)
    if spec is None:
        return None
    record = node_chat.find_record(run, node)
    state = states.get(node) if isinstance(states.get(node), dict) else {}
    aid = state.get("agent_id") or (record or {}).get("agent_id") or (link.get("seat") or {}).get("agent") or spec.get("agent_ref")
    doc = _agent_doc(aid)
    spec = _of_the_one_who_ran(spec, aid, doc, record)
    did = _activity(run_id, node, run_dir, live, run.get("heard"))
    return {
        "run_id": run_id, "node": node, "title": swarm.title_of(spec), "kind": _kind(spec, link), "live": bool(live),
        "state": {k: state.get(k) for k in _STATE} if state else None,
        "agent": _agent(spec, aid, doc, record), "account": link.get("lane"),
        "skills": _skills(spec), "tools": _servers(spec), "used": did["used"],
        "subagents": {"defined": _defined(doc), "counts": ((record or {}).get("native") or {}).get("subagents"), "calls": did["calls"], "total": did["total"]},
        "session": _session(run, node, record, run_dir, live, typed),
        "executions": [{k: e.get(k) for k in _EXECUTION} for e in run.get("node_executions") or []
                       if isinstance(e, dict) and e.get("node") == node][-EXECUTIONS_SHOWN:],
        "instances": _instances(node, states, run.get("instances")),
        "swarm": {k: v for k, v in link.items() if k not in ("lane", "seat")} or None,
    }


# ── 누구인가 ─────────────────────────────────────────────────────────────
def _spec(run: dict[str, Any], node: str, states: dict[str, Any], link: dict[str, Any]) -> Optional[dict[str, Any]]:
    """그 노드의 정의. 인스턴스(`<템플릿>#…`)는 그래프에 없으므로 기록 → 상태 → 장부의 자리 순으로 찾는다."""
    found = node_chat.find_spec(run, node)
    if found is None and "#" in node and node in states:
        nodes = ((run.get("structure") or {}).get("graph") or {}).get("nodes") or []
        found = swarm.seat_behind(node, nodes, (states[node] or {}).get("agent_id"))
        base = next((n for n in nodes if isinstance(n, dict) and n.get("id") == node.split("#", 1)[0]), None)
        if found is None and base is not None:
            found = {**base, "id": node, "is_template": False}
    if found is None and link.get("seat"):
        # 다른 프로세스(CLI)가 돌리는 run 은 문서가 끝날 때 한 번 쓰인다 — 그 전에는 장부가 아는 자리가 전부다
        seat = link["seat"]
        found = {"id": node, "agent_ref": seat.get("agent"), "role": {"title": seat.get("title"), "scope": seat.get("scope")}, "effort": seat.get("effort"),
                 "transport": seat.get("transport"), "skills": seat.get("skills") or [], "mcp": seat.get("tools") or [], "_model": seat.get("model")}
    ran = link.get("attempt") or {}
    if found is None or not ran.get("submodel"):
        return found
    if found.get("_model"):
        found["_model"] = f"{str(found['_model']).split(':', 1)[0]}:{ran['submodel']}"
    return swarm.fit(found, ran)            # 조각마다 정해 둔 모델 · 강도(D803)로 돌았다 — 자리의 것이 아니라 그 시도의 것을 보인다


def _agent_doc(aid: Any) -> Optional[dict[str, Any]]:
    from backend import roster

    try:
        return roster.get_agent(aid) if isinstance(aid, str) and aid else None
    except (KeyError, ValueError, OSError):
        return None


def _of_the_one_who_ran(spec: dict[str, Any], aid: Any, doc: Optional[dict[str, Any]], record: Optional[dict[str, Any]]) -> dict[str, Any]:
    """풀에서 고른 다른 에이전트가 돌았으면 그의 모델 · 스킬 · 도구를, 폴백했으면 실제로 답한 모델을 얹는다."""
    from backend import roster

    if doc is not None and spec.get("agent_ref") and aid != spec["agent_ref"]:
        own = ("model", "effort", "soul", "mcp", "agent_skills", "harness_mode", "transport", "raw", "dynamic_workflow")
        spec = {**{k: v for k, v in spec.items() if k not in own}, **roster.node_overlay(doc), "agent_ref": aid}
    ref = (record or {}).get("model_ref")
    return {**spec, "model": dict(ref)} if isinstance(ref, dict) and ref.get("id") else spec


def _kind(spec: dict[str, Any], link: dict[str, Any]) -> str:
    if link:
        return "coordinator" if "call" in link else "worker" if "attempt" in link or "given" in link else "swarm"
    return "swarm" if swarm.is_swarm(spec) else "template" if spec.get("is_template") else str(spec.get("kind") or "agent")


def _agent(spec: dict[str, Any], aid: Any, doc: Optional[dict[str, Any]], record: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    from backend import roster
    from backend.single import resolved_model_label

    model = spec.get("model") if isinstance(spec.get("model"), dict) else {}
    label = resolved_model_label(str(model["id"]), model.get("submodel")) if model.get("id") else spec.get("_model")
    if not aid and not label:
        return None                 # 사람 · 함수 노드
    harness = roster.harness_of(doc) if doc is not None else {}
    role = spec.get("role") if isinstance(spec.get("role"), dict) else {}
    ran = record or {}
    return {
        "id": aid or None, "name": str((doc or {}).get("name") or aid or "") or None, "description": _clip((doc or {}).get("description")),
        "scope": _clip(role.get("scope")), "specialist": doc is not None and roster.agent_class(doc) == roster.CUSTOM,
        "harness": harness.get("harness_id"), "harness_name": harness.get("harness_name"), "model": label,
        "effort": ran.get("effort") or spec.get("effort"), "permission": ran.get("permission") or spec.get("permission"),
        "network": ran.get("network") if ran.get("network") is not None else spec.get("network"), "transport": spec.get("transport") or "headless",
        "soul": spec.get("soul") if isinstance(spec.get("soul"), str) else None,
    }


def _clip(text: Any) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= TEXT_CHARS else text[:TEXT_CHARS - 1].rstrip() + "…"


# ── 무엇을 갖췄는가 ──────────────────────────────────────────────────────
def _skills(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """`agent` 는 에이전트가 늘 지니는 스킬, `node` 는 이 자리에만 붙인 스킬이다."""
    from backend import skill_store

    out: dict[str, dict[str, Any]] = {}
    for source, key in (("agent", "agent_skills"), ("node", "skills")):
        for name in spec.get(key) or []:
            sid = skill_store.stem(name)
            if sid and sid not in out:
                skill = skill_store.load(sid)
                out[sid] = {"id": sid, "title": (skill.title or skill.head.get("name") or sid) if skill is not None else sid,
                            "about": _clip(skill.head.get("description")) if skill is not None else "", "source": source}
    return list(out.values())


def _servers(spec: dict[str, Any]) -> list[dict[str, Any]]:
    from backend import optional_modules

    ids = [m for m in spec.get("mcp") or [] if isinstance(m, str)]
    names: dict[str, str] = {}
    if ids and optional_modules.present("backend.mcp.registry"):
        from backend.mcp import registry

        names = {str(r.get("id")): str(r.get("name") or "") for r in registry.list_servers(include_state=False)}
    return [{"id": m, "name": names.get(m) or m} for m in dict.fromkeys(ids)]


def _defined(doc: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    """이 에이전트가 부를 수 있게 지어 둔 하위 에이전트(`harness.subagents`)."""
    rows = ((doc or {}).get("harness") or {}).get("subagents") or []
    return [{"name": s.get("name"), "description": _clip(s.get("description")), "model": s.get("model")} for s in rows if isinstance(s, dict)]


# ── 안에서 무엇이 도는가 ─────────────────────────────────────────────────
def _activity(run_id: str, node: str, run_dir: Path, live: bool, heard: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    trace = turn_trace.run_trace(run_id, folder=run_dir, live=live, node=node, heard=heard) or {}
    used: dict[str, dict[str, Any]] = {}
    calls: list[dict[str, Any]] = []
    for turn in trace.get("turns") or []:
        if turn.get("node") != node:
            continue
        steps = [s for s in turn.get("steps") or [] if s.get("kind") == "tool"]
        for step in steps:
            row = used.setdefault(step["title"], {"name": step["title"], "category": step.get("category"), "count": 0, "failed": 0})
            row["count"] += 1
            row["failed"] += step.get("status") == "failed"
        calls += _subagents(turn, steps)
    return {"used": sorted(used.values(), key=lambda r: (-r["count"], r["name"]))[:TOOLS_SHOWN], "calls": calls[-SUBAGENTS_SHOWN:], "total": len(calls)}


def _subagents(turn: dict[str, Any], steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """이 턴이 띄운 하위 에이전트들 — `parent` 가 있으면 다른 하위 에이전트가 띄운 것이다."""
    under: dict[str, list[dict[str, Any]]] = {}
    for step in steps:
        if step.get("parent"):
            under.setdefault(step["parent"], []).append(step)
    made = {s["id"] for s in steps if s.get("category") == "agent"}
    key = lambda sid: f"{turn.get('iteration')}:{sid}"  # noqa: E731
    out = []
    for step in steps:
        if step["id"] not in made:
            continue
        own = under.get(step["id"], [])
        # 뒤에서 도는 하위 에이전트는 띄운 호출이 먼저 끝난다 — 그의 도구가 아직 돌면 도는 것이다
        state = "running" if any(s.get("status") == "running" for s in own) else step.get("status")
        out.append({
            "id": key(step["id"]), "parent": key(step["parent"]) if step.get("parent") in made else None, "name": step.get("agent"),
            "task": _clip(step.get("desc") or step.get("detail")), "state": state, "started_at": step.get("started_at"), "seconds": step.get("seconds"),
            "tools": len(own), "steps": [{"title": s.get("title"), "detail": s.get("detail"), "category": s.get("category"), "status": s.get("status"),
                                          "seconds": s.get("seconds")} for s in own[-STEPS_SHOWN:]],
            "result": _clip((step.get("result") or {}).get("text")),
        })
    return out


# ── 세션 ─────────────────────────────────────────────────────────────────
def _session(run: dict[str, Any], node: str, record: Optional[dict[str, Any]], run_dir: Path, live: bool, typed: bool) -> dict[str, Any]:
    """이 노드와 이야기하는 길 — `typed`(터미널에 친다) · `busy`(도는 중) · `resume`(그 세션을 잇는다) · `context`(기록으로 새 세션). 부르지 않은 노드면 None."""
    if live:
        if typed:
            return {"mode": node_chat.MODE_TYPED, "reason": None}
        state = ((run.get("node_states") or {}).get(node) or {}).get("state")
        return {"mode": node_chat.MODE_BUSY, "reason": _BUSY if state == "running" else _RUN_BUSY}
    if record is None:
        return {"mode": None, "reason": "This agent has not run"}
    got = node_chat.decide(run, node, done=True, run_dir=run_dir)
    return {"mode": got.mode, "reason": got.reason}


def _instances(node: str, states: dict[str, Any], total: Optional[int] = None) -> dict[str, Any]:
    """이 노드에서 갈라진 호출들 — 스폰 · 스웜의 인스턴스와 코디네이터의 호출. `total` 은 상태가 보일 것만 왔을 때의 모두 몇이다(`live_view`)."""
    rows = [(nid, st) for nid, st in states.items() if str(nid).startswith(f"{node}#") and isinstance(st, dict)]
    return {"total": len(rows) if total is None else total, "shown": [{"id": nid, **{k: st.get(k) for k in _STATE if k != "iteration"}} for nid, st in rows[-INSTANCES_SHOWN:]]}


# ── 스웜의 어느 자리인가 ─────────────────────────────────────────────────
def _link(node: str, docs: list[dict[str, Any]]) -> dict[str, Any]:
    """이 노드가 스웜의 무엇인가 — 코디네이터 · 그 호출 · 일꾼 · 조각 하나. `lane` 은 그 호출이 쓴 계정이다. 스웜과 무관하면 비었다."""
    for doc in reversed(docs):          # 같은 노드가 여러 번 돌았으면 가장 늦은 것
        lanes = {lane.get("id"): lane for lane in doc.get("lanes") or [] if isinstance(lane, dict)}
        seats = {s.get("id"): s for s in doc.get("seats") or [] if isinstance(s, dict)}
        here = {"node": doc["node"], "iteration": doc.get("iteration"), "phase": doc.get("phase")}
        if doc["node"] == node:
            desk = doc.get("desk") or {}
            return {**here, "counts": doc.get("counts"), "lane": lanes.get(desk.get("lane")),
                    "seat": {"title": doc.get("title"), **{k: desk.get(k) for k in ("agent", "model", "effort", "skills", "tools")}}}
        call = next((c for c in doc.get("calls") or [] if isinstance(c, dict) and c.get("instance") == node), None)
        if call is not None:
            return {**here, "call": call, "lane": lanes.get(call.get("lane")), "seat": {"title": doc.get("title"), "agent": call.get("agent"), "model": call.get("model")}}
        for item in doc.get("items") or []:
            attempt = next((a for a in item.get("attempts") or [] if isinstance(a, dict) and a.get("instance") == node), None)
            if attempt is not None:
                return {**here, "item": swarm_view.row(item), "attempt": attempt, "lane": lanes.get(attempt.get("lane")), "seat": seats.get(attempt.get("worker"))}
        if node in seats:
            seat = seats[node]
            return {**here, "given": seat.get("given"), "done": seat.get("done"), "lane": lanes.get(seat.get("lane")), "seat": seat}
    return {}

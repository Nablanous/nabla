"""준비된 팀을 그 사람의 팀으로 더한다(D812).

더하는 일은 Agent Hub 에서 손으로 하는 것과 같은 문을 지난다 - 멤버는 `chat_engine.create_agent`, 팀은 `storage.save_structure`. 한 번의 저장 잠금 안에서 모자란 멤버를 만들고
팀을 저장하며, 어디서 실패하든 이번에 만든 것을 모두 거둔다. 두 번 눌러도 팀은 하나다.

무엇을 더했는지는 `config/ready-teams.json` 에 적는다(준비된 팀 · 멤버의 id → 이 PC 의 팀 · 에이전트의 id). 그 뒤로 팀과 에이전트는 그 사람의 것이라 Nabla 가 고치지 않고,
지운 것은 다시 더할 수 있다.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Iterable

from backend import atomic_io, chat_engine, chat_harness_agents, repository_edit, roster, skill_store, storage
from backend.ready_teams.fit import Fit, fit
from backend.ready_teams.members import BY_ID as MEMBERS, Member
from backend.ready_teams.skills import SKILLS
from backend.ready_teams.teams import BY_ID as TEAMS, Team, people

NO_BASE = "Connect Claude Code, Codex or Antigravity first. The team runs on it"
_log = logging.getLogger("nabla.ready_teams")


class ReadyTeamError(ValueError):
    """사람에게 그대로 보이는 영어 한 줄."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _path() -> Path:
    return storage.root() / "config" / "ready-teams.json"


def _read() -> dict[str, dict[str, str]]:
    try:
        doc = json.loads(_path().read_text(encoding="utf-8"))
        return {kind: {str(ready): str(own) for ready, own in doc[kind].items()} for kind in ("teams", "members")}
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        # 읽지 못하면 더한 적이 없는 것으로 본다 - 팀 하나가 더 생길 뿐 있는 것은 그대로다
        _log.warning("could not read %s", _path().name)
    return {"teams": {}, "members": {}}


def added() -> dict[str, dict[str, str]]:
    """아직 남아 있는 것만 - 지운 팀과 에이전트는 더하지 않은 것과 같다."""
    record = _read()
    return {"teams": {ready: sid for ready, sid in record["teams"].items() if storage.get_structure(sid) is not None},
            "members": {ready: aid for ready, aid in record["members"].items() if roster.get_agent(aid) is not None}}


def _free(name: str, taken: Iterable[str]) -> str:
    """같은 이름의 것이 이미 있으면 뒤에 숫자를 붙인다."""
    used = {each.casefold() for each in taken}
    return next(each for each in (name, *(f"{name} {n}" for n in range(2, 1000))) if each.casefold() not in used)


def _skills(member: Member) -> dict[str, list[Any]]:
    """Studio 에 같은 이름의 스킬이 있으면 그것을 붙인다. 붙일 수 없는 초안이면 스킬 없이 간다."""
    stored = {name: skill_store.load(name) for name in member.skills}
    return {"skills": [name for name, skill in stored.items() if skill is not None and not skill.draft],
            "newSkills": [SKILLS[name] for name, skill in stored.items() if skill is None]}


def _create(member: Member, choice: Fit) -> str:
    body = {
        "name": _free(member.name, (str(doc.get("name") or "") for doc in roster.list_agents())), "description": member.line, "baseAgent": choice.agent,
        "model": choice.model, "effort": choice.effort, "instructions": member.instructions, "delegatable": True,
        "profileIcon": member.icon, "profileColor": member.color, "profileHead": member.head, **chat_harness_agents.held_access(choice.agent, member.access), **_skills(member),
    }
    return str(chat_engine.create_agent({key: value for key, value in body.items() if value is not None})["agentId"])


def _node_id(ident: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", ident.lower()).strip("-")[:32]


def document(team: Team, agents: dict[str, str], *, sid: str, name: str) -> dict[str, Any]:
    """저장할 팀 - 화면이 새 팀을 지을 때와 같은 꼴이다(`frontend/src/lib/teamDoc.js` 의 `poolTeam`)."""
    roles = {team.lead: team.order, **dict(team.parts)}
    nodes = [{"id": _node_id(ready), "kind": "agent", "agent_ref": agents[ready], "role": {"title": MEMBERS[ready].name}, "role_prompt": roles[ready]}
             for ready in people(team)]
    lead = nodes[0]["id"]
    return {
        "meta": {"id": sid, "name": name, "version": 1, "status": "draft", "task_tags": [], "description": team.line},
        "graph": {"nodes": nodes, "edges": [], "parallel_groups": [], "final_output": lead},
        "policy": {"max_parallel": team.parallel, "retry_per_node": 0, "orchestration": {"mode": "dynamic", "conductor": lead}},
    }


def _save(team: Team, agents: dict[str, str]) -> dict[str, Any]:
    saved = storage.list_structures()
    base = team.id.replace("-", "_")
    taken = {str((each.get("meta") or each).get("id") or "") for each in saved}
    sid = next(each for each in (base, *(f"{base}_{n}" for n in range(2, 1000))) if each not in taken and storage.get_structure(each) is None)
    name = _free(team.name, (str((each.get("meta") or each).get("name") or "") for each in saved))
    return storage.save_structure(document(team, agents, sid=sid, name=name), base_version=repository_edit.NEW_DOCUMENT_VERSION)


def _undo(created: list[str], skills: list[str]) -> None:
    for ident in reversed(created):
        try:
            roster.delete_agent(ident)
        except Exception:
            _log.exception("could not take back agent %s", ident)
    for name in skills:
        try:
            if skill_store.load(name) is not None:
                skill_store.delete(name)
        except Exception:
            _log.exception("could not take back skill %s", name)


def add(ready: str) -> dict[str, Any]:
    """팀 하나를 더한다 → `{team, agents, created, already}`. `created` 는 이번에 만든 에이전트다."""
    team = TEAMS.get(ready)
    if team is None:
        raise ReadyTeamError(404, "Ready-made team not found")
    with repository_edit.transaction():
        have = added()
        if ready in have["teams"]:
            struct = storage.get_structure(have["teams"][ready]) or {}
            return {"team": have["teams"][ready], "agents": [node["agent_ref"] for node in struct["graph"]["nodes"] if node.get("agent_ref")], "created": [], "already": True}
        missing = [MEMBERS[each] for each in people(team) if each not in have["members"]]
        choices = fit(missing)
        if missing and not choices:
            raise ReadyTeamError(409, NO_BASE)
        new_skills = [name for member in missing for name in member.skills if skill_store.load(name) is None]
        agents = {each: have["members"][each] for each in people(team) if each in have["members"]}
        created: list[str] = []
        try:
            for member in missing:
                agents[member.id] = _create(member, choices[member.id])
                created.append(agents[member.id])
            saved = _save(team, agents)
            sid = saved["meta"]["id"]
            try:
                atomic_io.write_json(_path(), {"teams": {**have["teams"], ready: sid}, "members": {**have["members"], **agents}})
            except BaseException:
                storage.delete_structure(sid)
                raise
        except BaseException:
            _undo(created, list(dict.fromkeys(new_skills)))
            raise
    return {"team": sid, "agents": [agents[each] for each in people(team)], "created": created, "already": False}

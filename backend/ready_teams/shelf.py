"""준비된 팀이 화면에 서는 꼴(D812) - 목록은 적힌 것과 더했는지만 읽어 바로 답하고, 멤버가 무엇으로 돌지는 한 팀을 열 때 고른다."""
from __future__ import annotations

from typing import Any

from backend import app_catalog, roster
from backend.ready_teams.add import NO_BASE, ReadyTeamError, added
from backend.ready_teams.fit import fit
from backend.ready_teams.members import BY_ID as MEMBERS, Member
from backend.ready_teams.teams import BY_ID as TEAMS, TEAMS as ALL, Team, people

ONE_COMPANY = "With both Claude Code and Codex connected, another company's model does the checking"


def _face(member: Member) -> dict[str, Any]:
    return {"id": member.id, "name": member.name, "line": member.line, "icon": member.icon, "color": member.color, "head": member.head}


def _row(team: Team, teams: dict[str, str]) -> dict[str, Any]:
    return {"id": team.id, "name": team.name, "line": team.line, "team": teams.get(team.id), "members": [_face(MEMBERS[each]) for each in people(team)], "apps": _apps(team)}


def _apps(team: Team) -> list[dict[str, Any]]:
    """붙이면 나아지는 앱. `install` 은 앱을 쓰기 전에 사람이 한 번 돌려야 하는 명령이다."""
    catalog = {row["id"]: row for row in app_catalog.list_apps()}
    return [{"id": app.id, "name": catalog[app.id]["name"], "line": app.line, "members": list(app.members), "install": catalog[app.id].get("install_command")}
            for app in team.apps if app.id in catalog]


def waiting() -> list[Team]:
    """아직 더하지 않은 팀."""
    teams = added()["teams"]
    return [team for team in ALL if team.id not in teams]


def rows() -> list[dict[str, Any]]:
    """`team` 은 더한 팀의 id 이고 아직이면 None 이다. 멤버의 맨 앞이 이끄는 에이전트다."""
    teams = added()["teams"]
    return [_row(team, teams) for team in ALL]


def one(ready: str) -> dict[str, Any]:
    """멤버의 `agent` 는 이미 있는 에이전트의 id 다. 없는 멤버는 더할 때 만들어질 것(`base` · `model` · `effort`)을 싣는다."""
    team = TEAMS.get(ready)
    if team is None:
        raise ReadyTeamError(404, "Ready-made team not found")
    have = added()
    who = [MEMBERS[each] for each in people(team)]
    missing = [member for member in who if member.id not in have["members"]]
    choices = fit(missing)
    members = []
    for member in who:
        own, choice = have["members"].get(member.id), choices.get(member.id)
        members.append({**_face(member), "agent": own,
                        **({"name": (roster.get_agent(own) or {}).get("name") or member.name} if own else {}),
                        "base": choice.agent if choice and not own else None, "model": choice.model if choice and not own else None,
                        "effort": choice.effort if choice and not own else None})
    alone = any(member.checks in choices and choices[member.checks].provider == choices[member.id].provider for member in missing if member.checks and member.id in choices)
    return {**_row(team, have["teams"]), "members": members, "problem": NO_BASE if missing and not choices else None, "note": ONE_COMPANY if alone else None}

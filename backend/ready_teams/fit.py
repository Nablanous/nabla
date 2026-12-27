"""준비된 팀의 멤버가 이 PC 에서 무엇으로 돌지 고른다(D812).

고르는 기준은 새 에이전트를 지을 때와 같다(`selection.building`, D802). 이끄는 자리와 검사하는 자리는 가장 센 것이고, 검사하는 멤버는 검사받는 멤버와 다른 회사의 모델이 먼저다.
고르는 엔진이 없거나 순위를 아직 받지 못한 설치에서는 모델을 비워 그 에이전트의 기본 모델로 돌고, 다른 회사라는 규칙만 지킨다.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

from backend import chat_engine, optional_modules
from backend.ready_teams.members import MEMBERS, Member
from backend.ready_teams.teams import TEAMS

_LEADS = frozenset(team.lead for team in TEAMS)


@dataclass(frozen=True)
class Fit:
    agent: str                                  # 바탕이 되는 기본 에이전트의 id
    provider: str                               # 그 에이전트의 이름표(`claude` · `codex` · `antigravity`)
    model: Optional[str] = None                 # 비면 그 에이전트의 기본 모델
    effort: Optional[str] = None


def seat(member: Member) -> str:
    """고르는 엔진이 아는 자리의 이름."""
    return "lead" if member.id in _LEADS else "reviewer" if member.checks else "member"


def _measured(member: Member, bases: Mapping[str, str], author: Optional[Fit], snapshot: Optional[dict[str, Any]]) -> Optional[Fit]:
    if snapshot is None:
        return None
    answer = optional_modules.lazy("backend.selection.building").cells(
        member.fields, seat(member), agents=bases, stakes=member.stakes, apart_from=author and (author.model or author.agent), snapshot=snapshot)
    if answer is None:
        return None
    best = answer.cells[0]
    return Fit(best.agent, bases[best.agent], best.model, best.effort)


def _plain(bases: Mapping[str, str], author: Optional[Fit]) -> Fit:
    others = [ident for ident, provider in bases.items() if author is not None and provider != author.provider]
    ident = [*others, *bases][0]
    return Fit(ident, bases[ident])


def _bases(members: list[Member], snapshot: Optional[dict[str, Any]]) -> Mapping[str, str]:
    """이 멤버들을 지을 바탕. Claude Code 와 Codex 가 깔려만 있고 하나도 돌 수 없으면 Antigravity 다(D847). 한 팀을 도는 것과 돌지 않는 것에 나눠 짓지 않는다."""
    own, spare = chat_engine.build_bases(), chat_engine.spare_bases()
    if not own or not spare:
        return own or spare

    def runs(bases: Mapping[str, str]) -> bool:
        return any(_measured(member, bases, None, snapshot) for member in members)

    return spare if not runs(own) and runs(spare) else own


def fit(wanted: Iterable[Member]) -> dict[str, Fit]:
    """멤버마다 고른 것. 연결된 바탕이 하나도 없으면 빈 답이다. 검사받는 멤버를 먼저 골라야 검사하는 멤버를 다른 회사에서 고른다."""
    snapshot = None
    if optional_modules.present("backend.selection"):
        from backend import agent_profiles

        snapshot = agent_profiles.snapshot_data(outcomes={})
    ids = {member.id for member in wanted}
    ids |= {member.checks for member in MEMBERS if member.id in ids and member.checks}
    members = sorted((each for each in MEMBERS if each.id in ids), key=lambda each: each.checks is not None)
    bases = _bases(members, snapshot)
    found: dict[str, Fit] = {}
    for member in members if bases else ():
        author = found[member.checks] if member.checks else None
        found[member.id] = _measured(member, bases, author, snapshot) or _plain(bases, author)
    return found

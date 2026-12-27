"""준비된 팀(D812)의 글과 고르기 - 적힌 것이 저장되는 문을 지나고, 순위가 없는 설치에서도 멤버마다 돌 것이 있다. 순위로 고르는 것은 `test_selection_ready_teams.py` 가 잰다."""
from __future__ import annotations

import pytest

from _paths import REPO_ROOT
from backend import agent_faces, agent_specs, app_catalog, chat_engine, chat_engine_leads, skill_store
from backend.ready_teams.fit import Fit, fit
from backend.ready_teams.members import BY_ID, MEMBERS
from backend.ready_teams.skills import SKILLS
from backend.ready_teams.teams import TEAMS, people


@pytest.fixture
def connected(monkeypatch):
    """이 PC 에 연결된 기본 에이전트를 정한다. 순위는 아직 받지 못한 설치다."""
    monkeypatch.setattr("backend.agent_profiles.snapshot_data", lambda **kwargs: {"profiles": [], "selection": None})
    return lambda *bases: monkeypatch.setattr(chat_engine, "build_bases", lambda: {each: each for each in bases})


def test_the_texts_pass_the_doors_they_are_saved_through():
    for member in MEMBERS:
        assert agent_specs._text_problems(member.id, member.instructions) == [] and len(member.instructions) <= 8_000
        assert set(member.skills) <= set(SKILLS) and len(member.skills) <= 3
        assert member.icon in agent_faces.ROLES and member.color in agent_faces.COLORS and member.head in agent_faces.HEADS
        assert member.checks is None or member.checks in BY_ID
        assert "## What you hand back" in member.instructions and "## What you don't do" in member.instructions
    for name, fields in SKILLS.items():
        body = {key: value for key, value in fields.items() if key != "icon"}
        skill = skill_store.parse(name, skill_store.compose(body))
        assert not skill.draft and not skill.notes and skill_store.warnings_in(skill.text) == []


def test_every_team_is_whole():
    apps = {app["id"] for app in app_catalog.list_apps() if app["available"]}
    for team in TEAMS:
        who = people(team)
        assert len(set(who)) == len(who) and set(who) <= set(BY_ID) and 2 <= len(who) <= 4
        assert len({BY_ID[each].head for each in who}) == len(who), f"{team.name}: 나란히 서는 둘의 머리가 같다"
        assert all(len(part) <= chat_engine_leads.ROLE_CHARS and "Hands back" in part and "Done when" in part for _, part in team.parts)
        assert all(app.id in apps and set(app.members) <= set(who) for app in team.apps)
        assert len(team.line) <= 60
    assert {each for team in TEAMS for each in people(team)} == set(BY_ID)
    # 대화에서 팀을 짓는 에이전트의 안내서도 같은 이름으로 권한다
    written = [path.read_text(encoding="utf-8") for path in (REPO_ROOT / "backend" / "guides").glob("**/build_team.md")]
    assert written and all(team.name in text for text in written for team in TEAMS)


def test_without_rankings_the_agent_keeps_its_own_model(connected):
    connected("claude", "codex")
    found = fit(MEMBERS)
    assert found["developer"] == Fit("claude", "claude") and found["code-reviewer"] == Fit("codex", "codex")


def test_one_company_still_fills_every_seat(connected, monkeypatch):
    connected("codex")
    assert set(fit(MEMBERS).values()) == {Fit("codex", "codex")}
    connected()
    monkeypatch.setattr(chat_engine, "spare_bases", dict)
    assert fit(MEMBERS) == {}

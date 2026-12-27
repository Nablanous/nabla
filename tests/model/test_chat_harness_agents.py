"""계정 폴더가 없는 CLI(Antigravity)로 도는 특화 에이전트(D847) — 모델의 두 이름, 만들기, 권한, 다른 바탕이 없을 때의 대신.

모델 이름은 지어낸 목록(`ROW`)이거나 그날의 카탈로그에서 읽은 것이다 — 이름이 갈려도 시험을 고치지 않는다.
"""
from __future__ import annotations

import pytest

from backend import chat_engine, chat_harness_agents, permissions, roster
from backend.chat_engine import EngineError
from backend.ready_teams import add as adding
from backend.ready_teams.fit import Fit, fit
from backend.ready_teams.members import BY_ID, MEMBERS

from _chat_engine_world import custom, world

ROW = {
    "submodels": ["Nova 9 (High)", "Nova 9 (Low)", "Solo", "Planner (Nova)", "Gone 1 (High)", "Unknown 1 (High)"],
    "submodel_ids": {"Nova 9 (High)": "nova-9-high", "Nova 9 (Low)": "nova-9-low", "Solo": "solo", "Planner (Nova)": "planner-nova", "Gone 1 (High)": "gone-1-high"},
    "submodel_labels": {"Nova 9 (High)": "Nova Star (High)", "Nova 9 (Low)": "Nova Star (Low)", "Planner (Nova)": "Solo"},
    "retire_after": {"Gone 1 (High)": "2026-01-01"},
}


def doc(model=None, effort=None, **engine):
    return {"engine": {"model_id": "antigravity", **({"submodel": model} if model else {}), **engine}, "harness": {"effort": effort} if effort else {}}


@pytest.mark.parametrize("model,effort,runs_as", [
    ("Nova 9 (High)", None, ("nova-9", "high")),
    ("Nova 9", "low", ("nova-9", "low")),
    ("Nova 9", None, ("nova-9", None)),                     # 강도를 고르지 않았으면 그 모델의 기본 강도다
    ("Nova 9 (High)", "low", ("nova-9", "high")),           # 이름에 든 강도가 이긴다(팀 실행과 같다)
    ("Nova Star (Low)", None, ("nova-9", "low")),           # 화면이 보이는 지금 이름
    ("nova-9-high", None, ("nova-9", "high")), ("nova-9", "high", ("nova-9", "high")),
    ("Solo", None, ("solo", None)),                         # 두 모델이 한 이름을 쓰면 먼저 있던 모델이다
    ("Planner (Nova)", None, ("planner-nova", None)),       # 괄호가 있어도 강도가 아니면 이름이다
    (None, "high", (None, None)),
])
def test_chat_calls_the_model_by_the_name_the_cli_takes(model, effort, runs_as):
    notes = []
    assert chat_harness_agents.chat_choice(doc(model, effort), ROW, notes) == runs_as and notes == []


def test_a_model_chat_cannot_name_is_said_and_not_swapped_for_another():
    for gone in ("Gone 1 (High)", "Unknown 1 (High)", "Nobody 3"):
        notes = []
        assert chat_harness_agents.chat_choice(doc(gone), ROW, notes) == (None, None)
        assert len(notes) == 1 and gone in notes[0] and "the model picked in Chat" in notes[0]
    notes = []
    assert chat_harness_agents.chat_choice(doc("Nova 9", "xhigh"), ROW, notes) == ("nova-9", None) and "'xhigh'" in notes[0]
    assert chat_harness_agents.chat_choice(doc("Nova 9 (High)", model_source="cli"), ROW, notes) == (None, None) and len(notes) == 1


# ── 만들기 ────────────────────────────────────────────────────────────────────
@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


def listed() -> tuple[str, str, str, str]:
    """이 PC 의 목록에서 강도가 둘 이상인 첫 모델 → (저장된 이름, 엔진의 id, 강도, 다른 강도)."""
    names = chat_harness_agents._spellings(roster.model_row("antigravity"))
    found = next(each for each in names.values() if len(each.offered) > 1)
    return found.name, found.chat_id, found.offered[0], found.offered[1]


def make(**body):
    return chat_engine.create_agent({"name": "Critic", "baseAgent": "agy", "instructions": "You judge films.", **body})


def test_an_agent_made_on_antigravity_keeps_the_picked_model_and_effort(root):
    name, chat_id, high, low = listed()
    for ident, asked in enumerate(({"model": chat_id, "effort": high}, {"model": f"{chat_id}-{high}"}, {"model": f"{name} ({high})"}, {"model": name, "effort": high})):
        made = make(name=f"Critic {ident}", permissionCeiling="edits", **asked)
        assert (made["baseDriver"], made["model"], made["allowedModels"], made["effort"], made["refusal"]) == ("antigravity", chat_id, [chat_id], high, None)
        stored = roster.get_agent(made["agentId"])
        assert (stored["engine"]["submodel"], stored["harness"]["effort"]) == (name, high)
        assert chat_engine.read_settings()[made["agentId"]]["base_agent"] == "agy"
    assert make(name="Quick critic", permissionCeiling="edits", model=f"{chat_id}-{high}", effort=low)["effort"] == low      # 따로 고른 강도가 이긴다
    plain = make(name="Plain critic", permissionCeiling="edits")
    assert (plain["model"], plain["effort"], plain["refusal"]) == (None, None, None)


@pytest.mark.parametrize("wrong,says", [
    ({"model": "nobody-3"}, "model is not in the model catalog"), ({"effort": "high"}, "effort levels"), ({"permissionCeiling": "plan"}, "read-only access (plan)"),
    ({"permissionCeiling": "research"}, "read-only access (research)"),
])
def test_what_antigravity_cannot_do_is_refused_and_nothing_is_kept(root, wrong, says):
    with pytest.raises(EngineError) as refused:
        make(**{"permissionCeiling": "edits", **wrong})
    assert refused.value.status == 400 and says in refused.value.message
    assert roster.get_agent("critic") is None and "critic" not in chat_engine.read_settings()


def test_the_narrowest_access_there_asks_before_every_edit(root):
    assert make(runtimeModeCeiling="approval-required")["runtimeModeCeiling"] == "approval-required"
    assert chat_engine.read_settings()["critic"]["ceiling"] == "edits"
    assert chat_harness_agents.held_access("agy", "plan") == chat_harness_agents.held_access("agy", "research") == {
        "permissionCeiling": "edits", "runtimeModeCeiling": "approval-required"}
    assert chat_harness_agents.held_access("agy", "full") == {"permissionCeiling": "full"} and chat_harness_agents.held_access("claude", "plan") == {"permissionCeiling": "plan"}


def test_a_team_lead_on_antigravity_runs_on_its_own_model(root):
    name, chat_id, high, _ = listed()
    custom("gemini_lead", model_id="antigravity", engine={"submodel": name}, harness={"effort": high})
    item = chat_engine._build(roster.get_agent("gemini_lead"), {"enabled": True, "ceiling": "edits"}, {row["id"]: row for row in roster.model_rows()})
    assert (item.summary["model"], item.summary["effort"], item.structural) == (chat_id, high, None)


# ── 다른 바탕이 없을 때 ─────────────────────────────────────────────────────
def test_a_ready_made_team_runs_on_antigravity_alone(root, monkeypatch):
    monkeypatch.setattr("backend.agent_profiles.snapshot_data", lambda **kwargs: {"profiles": [], "selection": None})
    monkeypatch.setattr(chat_engine, "build_bases", dict)
    assert set(fit(MEMBERS).values()) == {Fit("agy", "antigravity")}
    adding.add("research")
    made = {ready: chat_engine.owner_view(ident) for ready, ident in adding.added()["members"].items()}
    assert {row["baseDriver"] for row in made.values()} == {"antigravity"} and not any(row["refusal"] for row in made.values())
    asks = {ready for ready, row in made.items() if row["runtimeModeCeiling"] == "approval-required"}
    assert asks == {ready for ready in made if BY_ID[ready].access in permissions.READ_ONLY} != set()

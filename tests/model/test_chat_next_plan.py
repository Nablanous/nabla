"""한도에 닿은 대화를 다음 구독으로 잇기(D849) - 구독으로만 가고, 찬 곳으로 돌아가지 않고, 특화 에이전트는 문서를 고치지 않고 잠시만 옮긴다."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from backend import chat_engine, chat_engine_apps, chat_next_plan, engine_threads, model_catalog, plan_terms, roster, spend_gate, storage, usage
from backend.chat_engine import EngineError
from tests._chat_engine_world import world
from tests.model.test_chat_engine import team as saved_team
from tests.model.test_chat_harness_agents import listed

from _grok_cli import ENTRY as GROK, home  # noqa: F401 - home 은 픽스처다
from _optional import has, needs

#: 고르는 모듈의 답(모델 · 강도 · 회사의 차례)을 재는 시험 - 없는 설치에서는 그 프로그램의 기본 모델로 옮기고, 그 길은 표지가 없는 시험이 잰다
picks_a_model = needs("backend.selection")

GEMINI, GEMINI_ID, GEMINI_EFFORT, _ = listed()
CODEX = next(row for row in model_catalog.load(use_user=False).combos if row["harness"] == "codex" and "ultra" in (row.get("efforts") or []))["model"]
THREAD = "nabla-chat-1"


def at(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def window(percent: float, hours: float = 3, **more) -> dict:
    return {"id": f"w{hours}", "label": f"{hours}h", "percent": percent, "resets_at": at(hours), **more}


@pytest.fixture
def plans(tmp_path, monkeypatch):
    """계정 넷(`claude` · `claude-work` · `codex` · `agy`)이 모두 넉넉히 남은 구독인 세계. `windows` 는 계정마다 읽힌 창, `metered` 는 종량으로 보이는 (계정, 모델),
    `cells` 는 다른 회사로 갈 때 고르는 모듈의 답이다(앞이 낫다)."""
    world(tmp_path, monkeypatch)
    state = {"windows": {}, "metered": set(), "asked": [], "cells": [("codex", CODEX, "max"), ("agy", f"{GEMINI} ({GEMINI_EFFORT.title()})", None), ("claude", "claude-opus-5-5", "high"),
                                                                    ("claude-work", "claude-opus-5-5", "high")]}

    def snapshot(refresh=False, *, cached_only=False):
        now = datetime.now(timezone.utc).isoformat()
        rows = [{"id": doc["id"], "account_id": doc["id"], "quota": usage._quota(
            {"status": "ok", "as_of": now, "source": "test", "windows": state["windows"].get(doc["id"], [window(20)])})} for doc in roster.list_agents()]
        return {"as_of": now, "providers": {}, "accounts": [], "agents": rows, "local": {}}

    def cells(fields, role="agent", *, agents=None, stakes=None, snapshot=None, **_):
        left = {row["id"]: row.get("submodels") or [] for row in snapshot["models"]}
        homes = {doc["id"]: doc["engine"]["model_id"] for doc in snapshot["agents"]}
        state["asked"].append((list(agents), stakes))
        found: dict = {}
        for agent, model, effort in state["cells"]:                                     # 계정마다 첫 것 하나다
            if agent in agents and model in left[homes[agent]]:
                found.setdefault(agent, building.Cell(agent, model, effort, "", True, 0.0, None, ()))
        return building.Answer(list(found.values()), ["coding"], stakes or "balanced", "fair", "2026-12-25") if found else None

    monkeypatch.setattr(usage, "snapshot", snapshot)
    if has("backend.selection"):
        from backend.selection import building

        monkeypatch.setattr(building, "cells", cells)
    monkeypatch.setattr(spend_gate, "classify_pair", lambda pair, entry, **_: {
        "class": spend_gate.METERED if pair["agent_id"] in state["metered"] or (pair["agent_id"], pair["model"]) in state["metered"] else spend_gate.SUBSCRIPTION, "basis": "test"})
    return state


def ask(instance="claudeAgent", *, model="claude-opus-5-5", effort="high", reset=2.0, **more) -> dict:
    return chat_next_plan.begin({"threadId": THREAD, "instanceId": instance, "agentId": None, "model": model, "effort": effort, "startedAt": at(-0.1),
                                 "resetAt": at(reset) if reset is not None else None, "text": "Fix the failing test", "runtimeMode": "full-access", "interactionMode": "default", **more})


def make(name="Bug Fixer", **body) -> str:
    return chat_engine.create_agent({"name": name, "description": "Fixes bugs", "baseAgent": "claude", "model": "claude-opus-5-5", "effort": "high",
                                     "instructions": "Find the cause first.", "permissionCeiling": "edits", **body})["agentId"]


def ask_agent(ident: str, **more) -> dict:
    item = chat_engine.find(ident)
    return ask(item.summary["instanceId"], model=item.summary["model"], effort=item.summary["effort"], agentId=ident, **more)


def stored() -> dict:
    return json.loads((storage.root() / "config" / chat_next_plan.FILE).read_text(encoding="utf-8"))


# ── 평범한 대화 ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("default,model,allowed", [
    ("claude-opus-5-6", None, False),
    (None, None, True),
    ("composer-2.5", None, True),
    ("claude-opus-5-6", "grok-4.7", True),
    ("grok-4.7", "claude-opus-5-6", False),
])
def test_grok_move_checks_the_model_chat_will_use(home, monkeypatch, default, model, allowed):
    grok_home = home / ".grok"
    monkeypatch.setenv("GROK_HOME", str(grok_home))
    (grok_home / "config.toml").write_text(f'[models]\ndefault = "{default}"\n' if default else "", encoding="utf-8")
    monkeypatch.setattr(roster, "model_entry", lambda doc: GROK)
    identity = {"vendor": "plan", "auth_method": "plan", "logged_in": True}
    monkeypatch.setattr(spend_gate, "evidence_for", lambda *args, **kwargs: {"identity": identity})
    assert chat_next_plan._allows("grok", {"id": "grok"}, {})(model) is allowed


def test_the_other_account_of_the_same_company_keeps_the_model(plans):
    got = ask()
    assert got["next"] == {"instanceId": "hub-claude-work", "model": "claude-opus-5-5", "effort": "high"} and got["why"] is None
    assert (got["from"], got["to"]) == ("Claude Code", "Claude Code (Work)")


@picks_a_model
def test_then_the_company_that_does_the_work_best_and_never_back_to_a_full_plan(plans):
    assert ask()["next"]["instanceId"] == "hub-claude-work"
    assert ask("hub-claude-work")["next"] == {"instanceId": "codex", "model": CODEX, "effort": "max"}
    assert ask("codex", model=CODEX)["next"] == {"instanceId": "antigravity", "model": GEMINI_ID, "effort": GEMINI_EFFORT}          # 엔진이 부르는 말이다
    full = ask("antigravity", model=GEMINI_ID)
    assert full["next"] is None and full["why"] == "no_room" and set(stored()["limited"]) == {"claudeAgent", "hub-claude-work", "codex", "antigravity"}


def test_only_a_proven_plan_takes_over(plans):
    plans["metered"] = {"claude-work", "codex"}
    assert ask()["next"]["instanceId"] == "antigravity"
    plans["metered"].add("agy")
    assert ask() == {"next": None, "why": "no_room", "from": "Claude Code", "to": None}


def test_an_almost_empty_plan_comes_last_and_an_empty_one_never(plans):
    plans["windows"] = {"claude-work": [window(92)], "codex": [window(97)]}
    assert ask()["next"]["instanceId"] == "antigravity"
    plans["metered"].add("agy")
    assert ask()["next"]["instanceId"] == "hub-claude-work"


@picks_a_model
def test_a_model_that_costs_extra_or_is_full_there_gives_way_to_another_of_that_plan(plans):
    """순위가 고른 모델이 그 계정의 구독 밖이면 그 계정의 다른 모델로 간다."""
    plans["metered"] = {"claude-work", ("codex", CODEX)}
    other = next(name for name in roster.model_row("codex")["submodels"] if name != CODEX)
    plans["cells"] = [("codex", CODEX, "max"), ("codex", other, "high")]
    assert ask()["next"] == {"instanceId": "codex", "model": other, "effort": "high"}


@picks_a_model
def test_a_limit_of_one_model_leaves_the_rest_of_the_plan(plans):
    plans["windows"]["claude"] = [window(40), window(100, 90, scope_model="Fable", scope_families=["claude-fable"])]
    plans["metered"].add("claude-work")
    got = ask(model="claude-fable-5-1", reset=90)
    assert got["next"] == {"instanceId": "claudeAgent", "model": "claude-opus-5-5", "effort": "high"} and got["from"] == got["to"] == "Claude Code"
    row = stored()["limited"]["claudeAgent"]
    assert row["scope"] == {"scope_model": "Fable", "scope_families": ["claude-fable"]}


def test_a_short_refusal_is_not_a_limit(plans):
    assert ask(reset=None) == {"next": None, "why": "not_confirmed", "from": "Claude Code", "to": None}
    assert not (storage.root() / "config" / chat_next_plan.FILE).exists()
    plans["windows"]["claude"] = [window(100, 2), window(97, 80)]                                 # 풀리는 때를 말하지 않아도 남은 양이 말한다
    assert ask(reset=None)["next"]["instanceId"] == "hub-claude-work"
    assert abs(datetime.fromisoformat(stored()["limited"]["claudeAgent"]["until"]) - datetime.fromisoformat(at(2))) < timedelta(minutes=1)


def test_a_far_reset_nobody_can_confirm_is_believed_for_a_while_only(plans):
    plans["windows"]["claude"] = []
    ask(reset=100)
    assert datetime.fromisoformat(stored()["limited"]["claudeAgent"]["until"]) <= datetime.now(timezone.utc) + chat_next_plan.UNSEEN
    plans["windows"]["claude"] = [window(100, 100)]
    ask(reset=100)
    assert datetime.fromisoformat(stored()["limited"]["claudeAgent"]["until"]) > datetime.now(timezone.utc) + timedelta(hours=99)


def test_a_chat_that_only_plans_goes_where_that_holds(plans):
    plans["metered"] = {"claude-work", "codex"}
    assert ask(interactionMode="plan")["why"] == "no_room" and ask()["next"]["instanceId"] == "antigravity"


@picks_a_model
def test_a_plan_the_person_took_out_of_chat_is_left_alone(plans):
    from backend import chat_engines

    chat_engines._write(lambda doc: doc["engines"].update({"hub-claude-work": {"enabled": False}}))
    assert ask()["next"]["instanceId"] == "codex"


@picks_a_model
def test_a_plan_for_a_persons_own_use_only_is_never_moved_onto(plans, monkeypatch):
    monkeypatch.setattr(plan_terms, "interactive_only", lambda doc: "interactive use only" if doc["id"] == "claude-work" else None)
    assert ask()["next"]["instanceId"] == "codex"


def test_it_stays_when_switched_off_and_with_work_nobody_may_move(plans, monkeypatch):
    storage.save_app_settings({"chat_next_plan": False})
    assert ask()["why"] == "off"
    storage.save_app_settings({"chat_next_plan": True})
    assert ask("my-own-claude")["why"] == "unknown"                                               # 사람이 Chat 에 따로 더한 것
    for record, lineage, why in ((("ok", {"caller": {"kind": "task"}}), "absent", "task"), (("broken", None), "absent", "task"), (("absent", None), "ok", "task"),
                                 (("ok", {"caller": {"kind": "routine"}}), "absent", None)):
        monkeypatch.setattr(engine_threads, "admission_record", lambda _thread, record=record: record)
        monkeypatch.setattr(engine_threads, "read_lineage", lambda _thread, lineage=lineage: (lineage, None))
        assert ask()["why"] == why


@pytest.mark.parametrize("body,says", [
    ({"threadId": "../x"}, "threadId"), ({"instanceId": None}, "instanceId"), ({"agentId": "No Such"}, "agentId"), ({"resetAt": "soon"}, "resetAt"), ({"model": "a b"}, "model"),
])
def test_a_wrong_question_is_refused(plans, body, says):
    with pytest.raises(EngineError) as refused:
        ask(**body)
    assert refused.value.status == 400 and says in refused.value.message


# ── 특화 에이전트 ─────────────────────────────────────────────────────────────
@picks_a_model
def test_an_agent_runs_elsewhere_until_its_plan_is_back(plans):
    ident = make()
    files = [roster.agent_path(ident), chat_engine.settings_path()]
    held = [path.read_bytes() for path in files]
    plans["metered"].add("claude-work")
    got = ask_agent(ident)
    assert got == {"next": {"instanceId": f"nabla-{ident}", "model": CODEX, "effort": "max"}, "why": None, "from": "Claude Code", "to": "Codex"}
    item = chat_engine.find(ident)
    assert (item.summary["baseDriver"], item.summary["model"], item.account_id, item.summary["refusal"]) == ("codex", CODEX, "codex", None)
    assert chat_engine.overlay({"agentId": ident, "threadId": THREAD, "instanceId": f"nabla-{ident}", "model": CODEX, "runtimeMode": "approval-required"})["refusal"] is None
    assert engine_threads.target_for(ident)[0].model == CODEX

    page = chat_engine.owner_view(ident)                                                          # 사람이 고치는 칸은 제 것이다
    assert (page["baseDriver"], page["model"], page["effort"], page["baseAgentId"]) == ("claudeAgent", "claude-opus-5-5", "high", "claude")
    assert (page["standIn"]["model"], page["standIn"]["baseDriver"], page["standIn"]["until"]) == (CODEX, "codex", stored()["stand_ins"][ident]["until"])
    assert [path.read_bytes() for path in files] == held

    doc = stored()
    doc["stand_ins"][ident]["until"] = doc["limited"]["claudeAgent"]["until"] = at(-0.01)          # 풀렸다
    (storage.root() / "config" / chat_next_plan.FILE).write_text(json.dumps(doc), encoding="utf-8")
    back = chat_engine.find(ident)
    assert (back.summary["model"], back.own, "standIn" in chat_engine.owner_view(ident)) == ("claude-opus-5-5", None, False)


def test_the_other_account_of_the_company_keeps_an_agents_model(plans):
    ident = make()
    assert ask_agent(ident)["next"] == {"instanceId": f"nabla-{ident}", "model": "claude-opus-5-5", "effort": "high"}
    assert chat_engine.find(ident).account_id == "claude-work"


@picks_a_model
def test_a_second_full_plan_moves_it_on_and_it_still_comes_home_on_time(plans):
    ident = make()
    home = datetime.fromisoformat(at(2))
    ask_agent(ident, reset=2)
    assert ask_agent(ident, reset=30, startedAt=at(0))["to"] == "Codex"
    row = stored()["stand_ins"][ident]
    assert row["base_agent"] == "codex" and abs(datetime.fromisoformat(row["until"]) - home) < timedelta(minutes=1)
    plans["metered"] = {"agy"}
    assert ask_agent(ident, startedAt=at(0))["why"] == "no_room"


def test_the_second_chat_with_the_same_agent_follows_the_first(plans):
    ident = make()
    first = ask_agent(ident)
    again = ask(f"nabla-{ident}", agentId=ident)                                                  # 먼저 돌던 차례가 뒤늦게 닿았다
    assert (again["next"], again["from"], again["to"]) == (first["next"], first["from"], first["to"]) and set(stored()["limited"]) == {"claudeAgent"}


def test_nothing_gets_wider_by_moving(plans, monkeypatch):
    plans["metered"] = {"claude-work", "codex"}
    reader, mailer = make("Reader", permissionCeiling="plan"), make("Mailer")
    assert ask_agent(reader)["why"] == "no_room"                                                  # Antigravity 는 읽기 전용을 지키지 못한다
    monkeypatch.setattr(chat_engine_apps, "live_apps", lambda agent_id, access=None: [["gmail", 1]] if agent_id == mailer else [])
    assert ask_agent(mailer)["why"] == "no_room"
    monkeypatch.setattr(chat_engine_apps, "live_apps", lambda agent_id, access=None: [])
    assert ask_agent(mailer)["to"] == "Antigravity"
    monkeypatch.setattr(chat_engine_apps, "live_apps", lambda agent_id, access=None: [["gmail", 1]] if agent_id == mailer else [])
    assert chat_engine.find(mailer).own is None                                                   # 그 사이 앱을 이었으면 앱이 닿는 제 계정으로 돌아온다


@picks_a_model
def test_what_the_person_changes_meanwhile_wins(plans):
    ident = make()
    plans["metered"].add("claude-work")
    ask_agent(ident)
    chat_engine.set_switches(ident, {"baseAgent": "claude", "model": "claude-sonnet-5-5", "effort": "low"})
    item = chat_engine.find(ident)
    assert (item.own, item.summary["model"], item.account_id) == (None, "claude-sonnet-5-5", "claude")
    assert ask_agent(ident, startedAt=at(0))["to"] == "Codex"                                     # 새 모습에서 다시 옮긴다


def test_switching_it_off_sends_every_agent_home(plans):
    ident = make()
    ask_agent(ident)
    storage.save_app_settings({"chat_next_plan": False})
    assert chat_engine.find(ident).account_id == "claude"


def test_a_file_nobody_can_read_moves_nobody(plans):
    ident = make()
    ask_agent(ident)
    (storage.root() / "config" / chat_next_plan.FILE).write_text("{", encoding="utf-8")
    assert chat_engine.find(ident).own is None
    assert ask_agent(ident)["to"] == "Claude Code (Work)"


# ── 팀 ──────────────────────────────────────────────────────────────────────
def team(lead: str, **node) -> str:
    return saved_team("crew", [{"id": "lead", "agent_ref": lead, "role": {"title": "Lead"}, **node}])


@picks_a_model
def test_a_team_led_by_an_installed_agent_moves_by_itself(plans):
    ident = team("claude", permission="edits")
    plans["metered"].add("claude-work")
    got = ask_agent(ident)
    assert (got["next"]["instanceId"], got["next"]["model"], got["to"]) == (f"nabla-{ident}", CODEX, "Codex")
    item = chat_engine.find(ident)
    assert (item.summary["baseDriver"], item.account_id, item.ceiling, item.summary["leadName"]) == ("codex", "codex", "edits", roster.get_agent("claude")["name"])
    assert chat_engine.find(ident).summary["refusal"] is None and set(stored()["stand_ins"]) == {ident}
    held = team("claude", permission="plan")
    plans["metered"].add("codex")
    storage.root().joinpath("config", chat_next_plan.FILE).unlink()
    assert ask_agent(held)["why"] == "no_room"                                                    # 읽기만 하는 팀은 그것을 지키는 CLI 로만 간다


@picks_a_model
def test_a_team_led_by_a_specialized_agent_moves_with_it(plans):
    lead = make()
    ident = team(lead)
    plans["metered"].add("claude-work")
    assert ask_agent(ident)["next"] == {"instanceId": f"nabla-{ident}", "model": CODEX, "effort": "max"}
    assert set(stored()["stand_ins"]) == {lead} and chat_engine.find(lead).account_id == "codex"

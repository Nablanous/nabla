"""한도에 닿은 대화를 다음 구독으로 잇기(D849) - 구독으로만 가고, 찬 곳으로 돌아가지 않고, 특화 에이전트는 문서를 고치지 않고 잠시만 옮긴다."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from backend import chat_engine, chat_engine_apps, chat_engines, chat_next_plan, engine_threads, engine_usage, model_catalog, plan_terms, roster, spend_gate, storage, usage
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
    return (chat_next_plan._now() + timedelta(hours=hours)).isoformat()


def window(percent: float, hours: float = 3, **more) -> dict:
    return {"id": f"w{hours}", "label": f"{hours}h", "percent": percent, "resets_at": at(hours), **more}


@pytest.fixture
def plans(tmp_path, monkeypatch):
    """계정 넷(`claude` · `claude-work` · `codex` · `agy`)이 모두 넉넉히 남은 구독인 세계. `windows` 는 계정마다 읽힌 창, `as_of` 는 계정마다 읽힌 시각, `metered` 는 종량으로 보이는 (계정, 모델),
    `cells` 는 다른 회사로 갈 때 고르는 모듈의 답이다(앞이 낫다)."""
    world(tmp_path, monkeypatch)
    state = {"windows": {}, "as_of": {}, "metered": set(), "asked": [], "cells": [("codex", CODEX, "max"), ("agy", f"{GEMINI} ({GEMINI_EFFORT.title()})", None), ("claude", "claude-opus-5-5", "high"),
                                                                                   ("claude-work", "claude-opus-5-5", "high")]}

    def snapshot(refresh=False, *, cached_only=False):
        current = chat_next_plan._now()
        now = current.isoformat()
        rows = [{"id": doc["id"], "account_id": doc["id"], "quota": usage._quota(
            {"status": "ok", "as_of": state["as_of"].get(doc["id"], now), "source": "test",
             "windows": state["windows"].get(doc["id"], [window(20)])}, now=current)} for doc in roster.list_agents()]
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
    assert "until" not in first
    again = ask(f"nabla-{ident}", agentId=ident)                                                  # 먼저 돌던 차례가 뒤늦게 닿았다
    assert (again["next"], again["from"], again["to"]) == (first["next"], first["from"], first["to"]) and set(stored()["limited"]) == {"claudeAgent"}


def test_a_second_chat_hits_the_original_limit_after_the_agent_moved(plans):
    ident = make()
    opened = chat_engine.find(ident).summary["accountVersion"]
    first = ask_agent(ident, accountVersion=opened)
    assert first["to"] == "Claude Code (Work)"
    assert "until" not in first
    reset = at(3)
    again = ask_agent(ident, accountVersion=opened, startedAt=at(0), resetAt=reset)
    assert set(stored()["limited"]) == {"claudeAgent"}
    assert stored()["limited"]["claudeAgent"]["until"] == reset
    assert again == first


@pytest.mark.parametrize("kind", ["agent", "installed_lead", "specialized_lead"])
def test_a_busy_session_reports_the_account_it_opened_before_a_manual_move(plans, kind):
    lead = "claude" if kind == "installed_lead" else make()
    ident = lead if kind == "agent" else team(lead)
    opened = chat_engine.find(ident).summary["accountVersion"]
    if kind == "installed_lead":
        team("claude-work")
    else:
        chat_engine.set_switches(lead, {"baseAgent": "claude-work"})
    assert chat_engine.find(ident).account_id == "claude-work"

    got = ask_agent(ident, accountVersion=opened)
    assert set(stored()["limited"]) == {"claudeAgent"}
    assert (got["from"], got["to"]) == ("Claude Code", "Claude Code (Work)")
    assert got["next"]["instanceId"] == f"nabla-{ident}" and stored()["stand_ins"] == {}


def test_an_explicit_home_can_also_be_the_drivers_default(plans, monkeypatch):
    from backend import chat_engines

    ident = make(baseAgent="claude-work")
    item = chat_engine.find(ident)
    opened = item.summary["accountVersion"]
    monkeypatch.setattr(chat_engines, "_default_home", lambda vendor: item.summary["homePath"] if vendor == "claude" else None)
    assert item.summary["homePath"] and chat_next_plan._instance_of(item) == "claudeAgent"
    chat_engine.set_switches(ident, {"baseAgent": "codex", "model": CODEX, "effort": "high"})
    got = ask(f"nabla-{ident}", agentId=ident, accountVersion=opened)
    assert set(chat_next_plan._read()["limited"]) == {"claudeAgent"}
    assert got["to"] == "Codex"


def test_an_unknown_old_account_leaves_the_current_one_free(plans):
    ident = make()
    got = ask_agent(ident, accountVersion="0" * 64)
    assert chat_next_plan._read()["limited"] == {}
    assert got["to"] == "Claude Code" and got["from"] is None


def test_a_late_limit_follows_the_agent_unless_its_new_account_is_full_too(plans):
    ident = make()
    opened = chat_engine.find(ident).summary["accountVersion"]
    chat_engine.set_switches(ident, {"baseAgent": "claude-work"})
    ask("hub-claude-work", reset=4)
    work = stored()["limited"]["hub-claude-work"]
    got = ask_agent(ident, accountVersion=opened)
    limits = stored()["limited"]
    assert limits["hub-claude-work"] == work and "claudeAgent" in limits
    assert got["next"] is not None and got["to"] not in ("Claude Code", "Claude Code (Work)")
    assert stored()["stand_ins"][ident]["until"] == work["until"]


def test_an_account_its_company_turned_away_is_left_for_a_day_and_for_every_model(plans, monkeypatch):
    """구독이 끝난 계정은 어느 창에도 나오지 않는다(D906) - 창이 비어 보여도 옮기고, 아무도 때를 말하지 않으니 하루 뒤에 다시 해 본다."""
    ident = make()
    assert ask_agent(ident, reset=None)["why"] == "not_confirmed"
    said = []
    monkeypatch.setattr(chat_next_plan.audit, "record", lambda kind, text, **more: said.append(text))
    got = ask_agent(ident, reset=None, refused=True)
    assert (got["why"], got["from"], got["to"]) == (None, "Claude Code", "Claude Code (Work)")
    assert said == ["Claude Code turned this account away. This agent goes on with Claude Code (Work)"]
    row = stored()["limited"]["claudeAgent"]
    assert row["scope"] is None and abs(datetime.fromisoformat(row["until"]) - datetime.fromisoformat(at(24))) < timedelta(minutes=1)


@picks_a_model
def test_a_refused_chat_moves_on_through_the_next_plans_without_looping(plans, monkeypatch):
    """거절로 끝난 평범한 대화도 다음 구독으로 잇고, 옮긴 곳도 거절하면 그다음 자리로 가며 같은 곳을 돌고 돌지 않는다(D906)."""
    said = []
    monkeypatch.setattr(chat_next_plan.audit, "record", lambda kind, text, **more: said.append(text))
    first = ask("claudeAgent", reset=None, refused=True)
    assert first["next"] == {"instanceId": "hub-claude-work", "model": "claude-opus-5-5", "effort": "high"}
    assert (first["from"], first["to"]) == ("Claude Code", "Claude Code (Work)")
    assert said == ["Claude Code turned this account away. This chat goes on with Claude Code (Work)"]

    second = ask("hub-claude-work", reset=None, refused=True)
    assert second["next"] == {"instanceId": "codex", "model": CODEX, "effort": "max"}
    third = ask("codex", model=CODEX, reset=None, refused=True)
    assert third["next"] == {"instanceId": "antigravity", "model": GEMINI_ID, "effort": GEMINI_EFFORT}
    fourth = ask("antigravity", model=GEMINI_ID, reset=None, refused=True)
    assert fourth["next"] is None and fourth["why"] == "no_room"
    assert set(stored()["limited"]) == {"claudeAgent", "hub-claude-work", "codex", "antigravity"}


def test_a_refused_chat_still_respects_the_switch_tasks_and_metered_plans(plans, monkeypatch):
    """거절 이어 가기도 스위치 · Task · 종량 차단 규칙을 그대로 지킨다."""
    storage.save_app_settings({"chat_next_plan": False})
    assert ask("claudeAgent", reset=None, refused=True)["why"] == "off"
    storage.save_app_settings({"chat_next_plan": True})

    monkeypatch.setattr(engine_threads, "admission_record", lambda _thread: ("ok", {"caller": {"kind": "task"}}))
    assert ask("claudeAgent", reset=None, refused=True)["why"] == "task"
    monkeypatch.setattr(engine_threads, "admission_record", lambda _thread: ("absent", None))

    plans["metered"] = {"claude-work", "codex", "agy"}
    assert ask("claudeAgent", reset=None, refused=True) == {"next": None, "why": "no_room", "from": "Claude Code", "to": None}


def test_an_agent_that_came_home_after_a_day_stands_in_again_when_still_refused(plans, monkeypatch):
    """대신 서던 하루가 지나 제 계정으로 돌아간 특화 에이전트가 다시 거절로 끝나면 다시 다른 구독에 선다(D906)."""
    clock = [datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    ident = make()

    first = ask_agent(ident, reset=None, refused=True, startedAt=(clock[0] - timedelta(minutes=1)).isoformat())
    assert (first["why"], first["from"], first["to"]) == (None, "Claude Code", "Claude Code (Work)")
    assert chat_engine.find(ident).account_id == "claude-work"

    # 하루가 지나면 대신 서기와 limited 기록이 함께 풀려 제 계정으로 돌아온다
    clock[0] += timedelta(hours=24, minutes=1)
    returned = chat_engine.find(ident)
    assert returned.own is None and returned.account_id == "claude"
    assert chat_next_plan._read() == {"limited": {}, "stand_ins": {}}

    # 제 계정에서 다시 거절로 끝나면 다시 다른 구독에 서고 기한이 새로 하루 잡힌다
    again = ask_agent(ident, reset=None, refused=True, startedAt=(clock[0] - timedelta(minutes=1)).isoformat())
    assert (again["why"], again["from"], again["to"]) == (None, "Claude Code", "Claude Code (Work)")
    assert chat_engine.find(ident).account_id == "claude-work"
    assert datetime.fromisoformat(stored()["stand_ins"][ident]["until"]) == clock[0] + chat_next_plan.REFUSED


def test_a_second_account_at_its_limit_never_picks_an_account_the_engine_knows_is_closed(
    tmp_path, monkeypatch, unsealed_usage_snapshot,
):
    """둘째 계정이 한도에 닿았을 때, limited 의 하루가 지난 뒤에도 엔진 목록이 거절(`closed`)로 알린 계정은 다음 자리로 고르지 않는다(D906)."""
    from backend import chat_engines, usage_sources

    world(tmp_path, monkeypatch)
    clock = [datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc)]
    mono = [1000.0]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    monkeypatch.setattr(chat_engines.time, "monotonic", lambda: mono[0])
    monkeypatch.setattr(usage, "_now_iso", lambda: clock[0].isoformat())
    monkeypatch.setattr(usage, "_mock_sealed", lambda: False)
    monkeypatch.setattr(usage, "_refresh_engine_claude_limits", lambda *a, **kw: None)
    monkeypatch.setattr(usage, "_official_claude_email", lambda *a, **kw: None)

    def ok_quota(percent=20.0):
        return {
            "status": "ok",
            "as_of": clock[0].isoformat(),
            "source": "test",
            "windows": [{"id": "seven_day", "label": "Weekly", "percent": percent,
                         "resets_at": (clock[0] + timedelta(hours=72)).isoformat()}],
        }

    monkeypatch.setattr(usage, "claude_usage", lambda force=False: ok_quota())
    monkeypatch.setattr(usage, "codex_usage", lambda force=False: ok_quota())
    monkeypatch.setattr(usage, "kimi_usage", lambda force=False: ok_quota())
    monkeypatch.setattr(usage, "grok_usage", lambda force=False: ok_quota())
    monkeypatch.setattr(usage, "antigravity_usage", lambda force=False: {"status": "ok", "account": ok_quota()})
    monkeypatch.setattr(usage_sources, "cursor_usage", lambda force=False: ok_quota())
    monkeypatch.setattr(usage_sources, "gemini_usage", lambda force=False: ok_quota())
    monkeypatch.setattr(usage_sources, "grok_billing", lambda: {"status": "ok"})
    monkeypatch.setattr(usage, "_extra_account_value", lambda vendor, path: ok_quota())
    monkeypatch.setattr(spend_gate, "classify_pair", lambda pair, entry, **_: {"class": spend_gate.SUBSCRIPTION, "basis": "test"})

    listing = {
        "drivers": [
            {"driver": d, "displayName": d, "defaultInstanceId": d, "secondAccounts": d in ("claudeAgent", "codex")}
            for d in chat_engines.DEFAULT_DRIVERS
        ],
        "instances": [
            {"instanceId": "claudeAgent", "driver": "claudeAgent", "kind": "default", "enabled": True, "installed": True,
             "status": "ready", "auth": "authenticated", "listed": True, "closed": {"why": "refused", "until": None}},
            {"instanceId": "hub-claude-work", "driver": "claudeAgent", "kind": "second", "enabled": True, "installed": True,
             "status": "ready", "auth": "authenticated", "listed": True},
            {"instanceId": "codex", "driver": "codex", "kind": "default", "enabled": True, "installed": True,
             "status": "ready", "auth": "authenticated", "listed": True},
            {"instanceId": "antigravity", "driver": "antigravity", "kind": "default", "enabled": True, "installed": True,
             "status": "ready", "auth": "authenticated", "listed": True},
        ],
        "keepAwake": None,
        "runningKnown": True,
        "appliedRevision": "r1",
    }
    monkeypatch.setattr(engine_threads, "_call", lambda method, path, **kwargs: listing)
    assert chat_engines.read_engine()[0] is not None
    assert chat_engines.closed_accounts() == {"claude": {"why": "refused", "until": None}}

    # 첫날 거절로 기록된 limited 가 하루 지나 만료돼도, 엔진이 계속 closed 로 알리면 claudeAgent 로 돌아가지 않는다
    first = chat_next_plan.begin({
        "threadId": THREAD, "instanceId": "claudeAgent", "agentId": None, "model": "claude-opus-5-5", "effort": "high",
        "startedAt": (clock[0] - timedelta(minutes=1)).isoformat(), "resetAt": None, "refused": True,
        "text": "Fix the failing test", "runtimeMode": "full-access", "interactionMode": "default",
    })
    assert first["next"]["instanceId"] == "hub-claude-work"
    clock[0] += timedelta(hours=25)
    mono[0] += 25 * 3600
    assert chat_engines.read_engine()[0] is not None
    assert chat_next_plan._read()["limited"] == {}

    second = chat_next_plan.begin({
        "threadId": THREAD, "instanceId": "hub-claude-work", "agentId": None, "model": "claude-opus-5-5", "effort": "high",
        "startedAt": (clock[0] - timedelta(minutes=1)).isoformat(), "resetAt": (clock[0] + timedelta(hours=3)).isoformat(),
        "text": "Fix the failing test", "runtimeMode": "full-access", "interactionMode": "default",
    })
    assert second["next"] is not None and second["next"]["instanceId"] != "claudeAgent"

    # 엔진이 거절 표지를 떼면 다시 고를 수 있다
    del listing["instances"][0]["closed"]
    chat_engines.read_engine()
    third = chat_next_plan.begin({
        "threadId": THREAD, "instanceId": "hub-claude-work", "agentId": None, "model": "claude-opus-5-5", "effort": "high",
        "startedAt": (clock[0] - timedelta(minutes=1)).isoformat(), "resetAt": (clock[0] + timedelta(hours=3)).isoformat(),
        "text": "Fix the failing test", "runtimeMode": "full-access", "interactionMode": "default",
    })
    assert third["next"]["instanceId"] == "claudeAgent"


def _report_turn(
    turn_id: str,
    *,
    instance: str,
    driver: str = "claudeAgent",
    agent_id: str | None = None,
    status: str = "completed",
    started_at: datetime,
    completed_at: datetime | None = None,
) -> dict:
    body = {
        "threadId": THREAD,
        "providerTurnId": turn_id,
        "status": status,
        "instanceId": instance,
        "driver": driver,
        "agentId": agent_id,
        "model": "claude-opus-5-5",
        "startedAt": started_at.isoformat(),
        "completedAt": (completed_at or (started_at + timedelta(minutes=1))).isoformat(),
        "turnTokenUsage": {"usageStatus": "complete", "inputTokens": 100, "outputTokens": 50},
    }
    return engine_usage.record({"id": chat_engine.CONNECTION_ID}, body, data_root=storage.root())


@picks_a_model
def test_a_refused_agents_stand_in_comes_home_once_usage_is_read_again(plans, monkeypatch):
    """거절된 계정의 사용량이 거절 뒤에 다시 읽히면, 대신 서던 특화 에이전트와 팀이 하루를 기다리지 않고 제 계정으로 돌아온다(D906)."""
    clock = [datetime(2027, 1, 1, 1, 0, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    lead = make()
    crew = team("claude", permission="edits")
    ask_agent(lead, reset=4.0)
    plans["windows"]["claude"] = []
    plans["windows"]["claude-work"] = [window(92, 60)]
    assert chat_engine.find(lead).account_id == "claude-work"

    clock[0] += timedelta(hours=4, minutes=1)
    moved_lead = ask_agent(lead, reset=None, refused=True)
    moved_crew = ask_agent(crew, reset=None, refused=True)
    assert moved_lead["to"] == "Codex" and chat_engine.find(lead).account_id == "codex"
    assert moved_crew["to"] == "Codex" and chat_engine.find(crew).account_id == "codex"

    clock[0] += timedelta(hours=1)
    plans["windows"]["claude"] = [window(0, 160)]
    back_lead = chat_engine.find(lead)
    back_crew = chat_engine.find(crew)
    assert back_lead.account_id == "claude" and back_lead.own is None
    assert back_crew.account_id == "claude" and "standIn" not in chat_engine.owner_view(lead)


@picks_a_model
def test_a_refused_account_can_be_picked_again_once_usage_is_read_again(plans, monkeypatch):
    """거절된 계정의 사용량이 거절 뒤에 다시 읽히면, 다른 계정이 한도에 닿은 평범한 대화가 다른 회사가 아니라 살아난 같은 회사 계정으로 간다(D906)."""
    clock = [datetime(2027, 1, 1, 1, 0, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    lead = make()
    ask_agent(lead, reset=4.0)
    plans["windows"]["claude"] = []
    plans["windows"]["claude-work"] = [window(92, 60)]

    clock[0] += timedelta(hours=4, minutes=1)
    assert ask_agent(lead, reset=None, refused=True)["to"] == "Codex"

    clock[0] += timedelta(hours=1)
    plans["windows"]["claude"] = [window(0, 160)]
    clock[0] += timedelta(hours=3)
    plans["windows"]["claude-work"] = [window(100, 60)]
    got = ask("hub-claude-work", reset=60)
    assert got["next"] == {"instanceId": "claudeAgent", "model": "claude-opus-5-5", "effort": "high"}
    assert chat_engine.find(lead).account_id == "claude"


@picks_a_model
def test_a_standing_agent_returns_home_when_fresh_snapshot_sees_its_home_recovered(plans, monkeypatch):
    """캐시된 사용량은 비어 있고 `/next-plan` 의 새 스냅숏에서 제 계정이 살아난 것이 보이면, 대신 서던 에이전트가 그 자리에서 제 계정으로 돌아간다(D906)."""
    clock = [datetime(2027, 1, 1, 5, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    lead = make()
    plans["windows"]["claude"] = []
    plans["windows"]["claude-work"] = [window(92, 60)]
    assert ask_agent(lead, reset=None, refused=True)["to"] == "Codex"
    assert chat_engine.find(lead).account_id == "codex"

    real_snapshot = usage.snapshot

    def snapshot(refresh=False, *, cached_only=False):
        if cached_only:
            return {"as_of": clock[0].isoformat(), "providers": {}, "accounts": [], "agents": [], "local": {}}
        return real_snapshot(refresh=refresh, cached_only=False)

    monkeypatch.setattr(usage, "snapshot", snapshot)
    clock[0] += timedelta(hours=1)
    plans["windows"]["claude"] = [window(0, 160)]
    plans["windows"]["codex"] = [window(100, 10)]
    got = ask_agent(lead, reset=10, startedAt=(clock[0] - timedelta(minutes=1)).isoformat())
    assert got["next"] == {"instanceId": f"nabla-{lead}", "model": "claude-opus-5-5", "effort": "high"}
    assert (got["from"], got["to"]) == ("Codex", "Claude Code")
    assert chat_engine.find(lead).account_id == "claude" and chat_engine.find(lead).own is None


def test_a_refused_account_comes_back_after_a_later_turn_completes(plans, monkeypatch):
    """사용량이 읽히지 않아도 거절 뒤에 시작해 끝까지 간 차례가 보고되면 그 계정의 거절과 대신 서기가 함께 풀린다(D906)."""
    clock = [datetime(2027, 1, 1, 5, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    lead = make()
    plans["windows"]["claude"] = []
    plans["windows"]["claude-work"] = [window(20, 60)]
    try:
        refused_at = clock[0]
        assert ask_agent(lead, reset=None, refused=True)["to"] == "Claude Code (Work)"
        assert chat_engine.find(lead).account_id == "claude-work"

        # 거절 전에 시작한 차례, 실패한 차례, 대신 서는 계정에서 끝난 차례는 증거가 아니다
        clock[0] += timedelta(minutes=5)
        _report_turn("turn-before", instance="claudeAgent", status="completed", started_at=refused_at - timedelta(minutes=1), completed_at=clock[0])
        _report_turn("turn-failed", instance="claudeAgent", status="failed", started_at=refused_at + timedelta(minutes=1), completed_at=clock[0])
        _report_turn("turn-standin", instance=f"nabla-{lead}", agent_id=lead, status="completed", started_at=refused_at + timedelta(minutes=2), completed_at=clock[0])
        assert chat_engine.find(lead).account_id == "claude-work"
        assert "claudeAgent" in chat_next_plan._read()["limited"]

        # 거절 뒤에 시작해 끝까지 간 차례는 살아났다는 증거다
        clock[0] += timedelta(minutes=5)
        _report_turn("turn-live", instance="claudeAgent", status="completed", started_at=refused_at + timedelta(minutes=6), completed_at=clock[0])
        assert chat_engine.find(lead).account_id == "claude"
        plans["windows"]["claude-work"] = [window(100, 60)]
        assert ask("hub-claude-work", reset=60)["next"] == {"instanceId": "claudeAgent", "model": "claude-opus-5-5", "effort": "high"}
    finally:
        engine_usage._reset_for_tests()


@picks_a_model
def test_a_refused_account_stays_away_without_fresh_evidence_and_does_not_ping_pong(plans, monkeypatch):
    """증거가 없거나 거절 전 사용량뿐이면 거절이 풀리지 않고, 사용량만 읽히며 계속 거절되는 계정과는 오가며 되풀이하지 않는다(D906)."""
    clock = [datetime(2027, 1, 1, 5, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    lead = make()
    plans["windows"]["claude"] = []
    plans["windows"]["claude-work"] = [window(92, 60)]
    try:
        refused_at = clock[0]
        assert ask_agent(lead, reset=None, refused=True)["to"] == "Codex"

        # 아직 거절되고 사용량이 읽히지 않는다 - 엔진의 closed 표지가 없어도 증거가 아니다
        clock[0] += timedelta(hours=1)
        assert chat_engines.closed_accounts() == {}
        assert chat_engine.find(lead).account_id == "codex"
        plans["windows"]["claude-work"] = [window(100, 60)]
        assert ask("hub-claude-work", reset=60)["next"]["instanceId"] != "claudeAgent"

        # 거절된 때보다 앞서거나 같은 시각에 읽힌 사용량도 증거가 아니다
        plans["windows"]["claude"] = [window(0, 160)]
        plans["as_of"]["claude"] = (refused_at - timedelta(minutes=5)).isoformat()
        assert chat_engine.find(lead).account_id == "codex"
        assert ask("hub-claude-work", reset=60)["next"]["instanceId"] != "claudeAgent"
        plans["as_of"]["claude"] = refused_at.isoformat()
        assert chat_engine.find(lead).account_id == "codex"

        # 엔진이 여전히 거절(closed)로 알고 있으면 사용량이 읽혀도 풀지 않는다
        plans["as_of"]["claude"] = clock[0].isoformat()
        monkeypatch.setattr(chat_engines, "closed_accounts", lambda: {"claude": {"why": "refused", "until": None}})
        assert chat_engine.find(lead).account_id == "codex"
        monkeypatch.setattr(chat_engines, "closed_accounts", lambda: {})

        # 사용량이 거절 뒤 시각으로 읽히면 한 번 돌아가 본다
        assert chat_engine.find(lead).account_id == "claude"

        # 그런데 그 계정에서 다시 거절되면(사용량은 계속 읽히더라도) 사용량만으로 다시 열어 되풀이하지 않는다
        clock[0] += timedelta(minutes=10)
        second_refusal = clock[0]
        plans["as_of"]["claude"] = (second_refusal - timedelta(minutes=1)).isoformat()  # 캐시된 직전 값이어도 이미 한 번 속았다
        assert ask_agent(lead, reset=None, refused=True)["to"] == "Codex"
        clock[0] += timedelta(hours=1)
        plans["as_of"]["claude"] = clock[0].isoformat()
        assert chat_engine.find(lead).account_id == "codex"
        assert ask("hub-claude-work", reset=60)["next"]["instanceId"] != "claudeAgent"

        # 그 상태에서도 거절 뒤 시작해 끝까지 간 차례는 진짜 증거라 풀린다
        _report_turn("turn-real", instance="claudeAgent", status="completed", started_at=second_refusal + timedelta(minutes=5), completed_at=clock[0])
        assert chat_engine.find(lead).account_id == "claude"
    finally:
        engine_usage._reset_for_tests()


def _stand_in_after_refusal(plans, monkeypatch):
    clock = [datetime(2027, 1, 1, 5, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    lead = make()
    plans["windows"]["claude"] = []
    plans["windows"]["claude-work"] = [window(92, 60)]
    assert ask_agent(lead, reset=None, refused=True)["to"] == "Codex"
    assert chat_engine.find(lead).account_id == "codex"
    return clock, lead


@picks_a_model
def test_a_refused_account_that_recovers_full_stays_limited_until_its_window_resets(plans, monkeypatch):
    """거절이 풀린 것이 사용량으로 보였지만 그 창이 다 차 있으면, 에이전트는 풀리는 때까지 대신 서고 평범한 대화도 그 계정을 고르지 않는다(D906)."""
    clock, lead = _stand_in_after_refusal(plans, monkeypatch)
    clock[0] += timedelta(hours=1)
    plans["windows"]["claude"] = [window(100, 4)]
    expected_reset = at(4)

    # 대신 서던 곳에는 자리가 남아 있으므로 다 찬 제 계정으로 돌아가지 않고, 24시간이 아니라 창이 풀리는 때로 기한이 바뀐다
    assert chat_engine.find(lead).account_id == "codex"
    doc = stored()
    assert doc["limited"]["claudeAgent"] == {"until": expected_reset, "scope": None}
    assert doc["stand_ins"][lead]["until"] == expected_reset and "refused" not in doc["stand_ins"][lead]

    # 평범한 대화도 그 창이 풀리기 전에는 다 찬 계정을 고르지 않는다
    plans["windows"]["claude-work"] = [window(100, 60)]
    plain = ask("hub-claude-work", reset=60)
    assert plain["next"] is not None and plain["next"]["instanceId"] != "claudeAgent"

    # 창이 풀리는 때가 되면(24시간이 아니라 4시간 뒤) 저절로 제 계정으로 돌아온다
    clock[0] += timedelta(hours=4, minutes=1)
    plans["windows"]["claude"] = [window(0, 160)]
    assert chat_engine.find(lead).account_id == "claude"


@picks_a_model
@pytest.mark.parametrize("fresh_only", [True, False])
def test_a_standing_agent_moves_to_another_plan_when_both_home_and_stand_in_are_full(plans, monkeypatch, fresh_only):
    """제 계정의 거절은 풀렸지만 100% 차 있고 대신 서던 Codex 도 한도에 닿으면, 캐시 여부와 관계없이 자리가 남은 계정으로 잇는다(D906)."""
    clock, lead = _stand_in_after_refusal(plans, monkeypatch)
    opened = chat_engine.find(lead).summary["accountVersion"]
    if fresh_only:
        real = usage.snapshot

        def snapshot(refresh=False, *, cached_only=False):
            if cached_only:
                return {"as_of": clock[0].isoformat(), "providers": {}, "accounts": [], "agents": [], "local": {}}
            return real(refresh=refresh, cached_only=False)

        monkeypatch.setattr(usage, "snapshot", snapshot)

    clock[0] += timedelta(hours=1)
    plans["windows"]["claude"] = [window(100, 4)]
    plans["windows"]["claude-work"] = [window(50, 60)]
    plans["windows"]["codex"] = [window(100, 160)]
    expected_reset = at(4)

    got = ask_agent(lead, reset=160, **({} if fresh_only else {"accountVersion": opened}))
    assert got["next"] is not None
    assert chat_engine.find(lead).account_id in ("claude-work", "agy")
    assert stored()["stand_ins"][lead]["until"] == expected_reset


@picks_a_model
def test_a_refused_account_that_recovers_with_only_one_model_window_full_blocks_only_that_model(plans, monkeypatch):
    """거절이 풀린 사용량에서 모델 하나의 창만 찼으면 지금 있는 규칙대로 그 모델만 막히고, 다른 모델의 에이전트와 대화는 곧바로 돌아온다(D906)."""
    clock = [datetime(2027, 1, 1, 5, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    opus = make("Opus Fixer", model="claude-opus-5-5")
    sonnet = make("Sonnet Fixer", model="claude-sonnet-5-5")
    plans["windows"]["claude"] = []
    plans["windows"]["claude-work"] = [window(92, 60)]
    assert ask_agent(opus, reset=None, refused=True)["to"] == "Codex"
    assert ask_agent(sonnet, reset=None, refused=True)["to"] == "Codex"

    clock[0] += timedelta(hours=1)
    plans["windows"]["claude"] = [window(40, 3), window(100, 90, scope_model="Sonnet", scope_families=["claude-sonnet"])]
    sonnet_reset = at(90)

    # Opus 에이전트는 곧바로 제 계정으로 돌아오고, Sonnet 에이전트는 Sonnet 창이 풀리는 때까지 대신 선다
    assert chat_engine.find(opus).account_id == "claude"
    assert chat_engine.find(sonnet).account_id == "codex"
    doc = stored()
    assert doc["limited"]["claudeAgent"] == {"until": sonnet_reset, "scope": {"scope_model": "Sonnet", "scope_families": ["claude-sonnet"]}}
    assert doc["stand_ins"][sonnet]["until"] == sonnet_reset and "refused" not in doc["stand_ins"][sonnet]

    # 평범한 대화도 Opus 는 곧바로 claudeAgent 로 가고, Sonnet 은 claudeAgent 의 Sonnet 으로 가지 않는다
    plans["windows"]["claude-work"] = [window(100, 60)]
    opus_chat = ask("hub-claude-work", model="claude-opus-5-5", reset=60)
    assert opus_chat["next"] == {"instanceId": "claudeAgent", "model": "claude-opus-5-5", "effort": "high"}
    sonnet_chat = ask("hub-claude-work", model="claude-sonnet-5-5", reset=60)
    assert sonnet_chat["next"] is not None
    assert not (sonnet_chat["next"]["instanceId"] == "claudeAgent" and sonnet_chat["next"]["model"] == "claude-sonnet-5-5")

    # Sonnet 창이 풀리면 Sonnet 에이전트도 제 계정으로 돌아온다
    clock[0] += timedelta(hours=90, minutes=1)
    plans["windows"]["claude"] = [window(0, 160)]
    assert chat_engine.find(sonnet).account_id == "claude"


@picks_a_model
def test_an_active_quota_limit_on_home_keeps_a_refusal_stand_in_from_returning(plans, monkeypatch):
    """제 계정에 거절이 아닌 한도 기록이 살아 있으면 사용량이 읽혔다는 까닭만으로 대신 서던 에이전트를 돌려보내지 않는다(D906)."""
    clock, lead = _stand_in_after_refusal(plans, monkeypatch)
    clock[0] += timedelta(minutes=30)
    plans["windows"]["claude"] = [window(100, 4)]
    limit_reset = at(4)
    assert ask(reset=4)["to"] == "Codex"

    # 한도가 살아 있는 동안에는 사용량이 비어 보여도 제 계정으로 돌아가지 않는다
    clock[0] += timedelta(minutes=30)
    plans["windows"]["claude"] = [window(0, 160)]
    assert chat_engine.find(lead).account_id == "codex"
    assert stored()["stand_ins"][lead]["until"] == limit_reset

    # 디스크에 한도 기록과 거절 대신 서기 줄이 함께 남아 있어도 마찬가지로 돌려보내지 않는다
    doc = stored()
    doc["stand_ins"][lead].update({"refused": True, "home": "claudeAgent", "refused_at": (clock[0] - timedelta(hours=1)).isoformat(), "until": at(20)})
    (storage.root() / "config" / chat_next_plan.FILE).write_text(json.dumps(doc), encoding="utf-8")
    assert chat_engine.find(lead).account_id == "codex"


@picks_a_model
def test_a_failing_usage_read_leaves_the_agent_list_and_stand_in_intact(plans, monkeypatch):
    """사용량을 읽다가 예외가 나도 에이전트 목록이 깨지지 않고, 증거가 없는 것으로 보고 지금 자리에 머문다(D906)."""
    clock, lead = _stand_in_after_refusal(plans, monkeypatch)
    clock[0] += timedelta(hours=1)

    def broken(*_, **__):
        raise RuntimeError("usage is broken")

    monkeypatch.setattr(usage, "snapshot", broken)
    assert chat_engine.find(lead).account_id == "codex"


def test_real_cached_usage_read_in_standing_does_not_recurse(tmp_path, monkeypatch, unsealed_usage_snapshot):
    """가짜 스냅숏이 아니라 진짜 `usage.snapshot(cached_only=True)` 로 읽어도 목록을 한 번 지을 때 스스로를 다시 부르지 않는다."""
    world(tmp_path, monkeypatch)
    lead = make()
    now = chat_next_plan._now()
    row = {"until": (now + timedelta(hours=20)).isoformat(), "at": now.isoformat(), "refused": True, "home": "claudeAgent", "refused_at": now.isoformat(),
           "base_agent": "codex", "engine": {"model_id": "codex"}, "capabilities": None, "effort": None, "instead": None}
    path = storage.root() / "config" / chat_next_plan.FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": 1, "limited": {"claudeAgent": {"until": row["until"], "scope": None, "refused": True, "at": row["at"]}},
                                "stand_ins": {lead: row}}), encoding="utf-8")
    calls = []
    real = usage._snapshot
    monkeypatch.setattr(usage, "_snapshot", lambda refresh, cached_only: (calls.append(cached_only), real(refresh, cached_only))[1])
    monkeypatch.setattr(chat_next_plan, "switched_on", lambda: True)
    assert chat_engine.find(lead) is not None
    assert calls == [True]


def test_quota_limit_and_legacy_next_plans_file_keep_existing_behavior(plans, monkeypatch):
    """한도로 막힌 계정과 디스크의 옛 모양 next-plans.json 은 사용량이나 완료 차례로 앞당겨 풀리지 않고 기한을 그대로 따른다(D849 · D906)."""
    clock = [datetime(2027, 1, 1, 5, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(chat_next_plan, "_now", lambda: clock[0])
    lead = make()
    plans["windows"]["claude"] = [window(100, 4)]
    try:
        assert ask_agent(lead, reset=4.0)["to"] == "Claude Code (Work)"
        assert chat_engine.find(lead).account_id == "claude-work"

        # 한도 막힘은 새 사용량과 완료 차례가 와도 풀리는 때까지 그대로 둔다
        clock[0] += timedelta(hours=1)
        plans["windows"]["claude"] = [window(0, 160)]
        _report_turn("turn-quota", instance="claudeAgent", status="completed", started_at=clock[0] - timedelta(minutes=5), completed_at=clock[0])
        assert chat_engine.find(lead).account_id == "claude-work"
        assert ask("hub-claude-work", reset=60)["next"]["instanceId"] != "claudeAgent"

        # 디스크에 옛 모양(refused · home · refused_at 없음)으로 남은 파일도 그대로 읽혀 기한까지 유지된다
        legacy_until = (clock[0] + timedelta(hours=10)).isoformat()
        legacy = stored()
        legacy["limited"] = {"claudeAgent": {"until": legacy_until, "scope": None}}
        legacy["stand_ins"][lead] = {
            key: value for key, value in legacy["stand_ins"][lead].items()
            if key not in ("refused", "home", "refused_at", "by_usage")
        }
        legacy["stand_ins"][lead]["until"] = legacy_until
        (storage.root() / "config" / chat_next_plan.FILE).write_text(json.dumps(legacy), encoding="utf-8")

        clock[0] += timedelta(hours=1)
        plans["windows"]["claude"] = [window(0, 160)]
        _report_turn("turn-legacy", instance="claudeAgent", status="completed", started_at=clock[0] - timedelta(minutes=5), completed_at=clock[0])
        assert chat_engine.find(lead).account_id == "claude-work"
        assert "claudeAgent" in chat_next_plan._read()["limited"]

        clock[0] += timedelta(hours=10)
        assert chat_engine.find(lead).account_id == "claude"
        assert chat_next_plan._read() == {"limited": {}, "stand_ins": {}}
    finally:
        engine_usage._reset_for_tests()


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

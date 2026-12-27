"""특화 에이전트를 다른 계정이나 다른 회사로 옮기기(D848) - 도는 곳만 바뀌고, 못 옮기면 아무것도 쓰이지 않는다."""
from __future__ import annotations

import pytest

from backend import account_dependencies, agent_moves, app_delivery, availability, chat_engine, chat_engine_apps, model_catalog, roster
from backend.chat_engine import EngineError
from tests._chat_engine_world import skill, world
from tests.model.test_chat_harness_agents import listed

from _optional import has, needs

#: 고르는 모듈의 답(모델 · 강도 · 회사의 차례)을 재는 시험 - 없는 설치에서는 그 프로그램의 기본 모델로 옮기고, 그 길은 표지가 없는 시험이 잰다
picks_a_model = needs("backend.selection")


CODEX = next(row for row in model_catalog.load(use_user=False).combos if row["harness"] == "codex" and "ultra" in (row.get("efforts") or []))["model"]


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


@pytest.fixture
def picks(monkeypatch):
    """순위 대신 정해 둔 답을 내는 고르는 모듈 - 무엇을 물었는지 적는다."""
    asked: list[tuple[list[str], str, bool]] = []
    answers = {"codex": (CODEX, "max"), "agy": (listed()[0], listed()[2]), "claude": ("claude-opus-5-5", "high")}

    def stand_in(work, agent, *, top=False, snapshot=None):
        asked.append((list(work), agent, top))
        model, effort = answers[agent]
        return building.Cell(agent, model, effort, "", True, 0.0, None, ())

    if has("backend.selection"):
        from backend.selection import building

        monkeypatch.setattr(building, "stand_in", stand_in)
    return asked


def make(name="Bug Fixer", **body) -> str:
    return chat_engine.create_agent({"name": name, "description": "Fixes bugs", "baseAgent": "claude", "model": "claude-opus-5-5", "effort": "high",
                                     "instructions": "Find the cause first.\nThen write a test.", "permissionCeiling": "edits", **body})["agentId"]


def move(ident: str, **body) -> dict:
    return chat_engine.set_switches(ident, body)


@picks_a_model
def test_only_the_place_it_runs_changes(root, picks):
    skill("review")
    ident = make(skills=["review.md"])
    before, setting = roster.get_agent(ident), chat_engine.read_settings()[ident]
    seen = move(ident, baseAgent="codex")
    after = roster.get_agent(ident)
    assert (seen["baseDriver"], seen["model"], seen["effort"], seen["baseAgentId"], seen["refusal"], seen["enabled"]) == ("codex", CODEX, "max", "codex", None, True)
    changed = {key for key in before | after if before.get(key) != after.get(key)}
    assert changed <= {"engine", "capabilities", "harness", "updated_at", "revision"} and after["harness"]["skills"] == ["review.md"] and after["harness"]["soul"] == before["harness"]["soul"]
    assert chat_engine.read_settings()[ident] == {**setting, "base_agent": "codex"}
    assert picks == [(["Fixes bugs", "Find the cause first.", "Then write a test."], "codex", False)]


def test_a_named_model_wins_and_another_account_of_the_same_company_keeps_it(root, picks):
    ident = make()
    same = move(ident, baseAgent="claude-work")
    assert (same["baseAgentId"], same["model"], same["effort"]) == ("claude-work", "claude-opus-5-5", "high")
    named = move(ident, baseAgent="claude", model="claude-sonnet-5-5", effort="low")
    assert (named["baseAgentId"], named["model"], named["effort"]) == ("claude", "claude-sonnet-5-5", "low")
    assert picks == []                                                                         # 묻지 않았다


def test_a_level_the_new_model_does_not_take_is_dropped(root, monkeypatch):
    """순위가 없는 설치에서는 그 CLI 의 기본 모델로 간다. 거기서 받는 강도는 지키고, 받지 않는 강도만 뺀다."""
    kept, lost = (make(name, baseAgent="codex", model=CODEX, effort=effort) for name, effort in (("Kept", "high"), ("Lost", "ultra")))
    assert (move(kept, baseAgent="claude")["model"], roster.get_agent(kept)["harness"]["effort"]) == (None, "high")
    assert (move(lost, baseAgent="claude")["refusal"], "effort" in roster.get_agent(lost)["harness"]) == (None, False)


def test_nothing_gets_wider_or_lost_by_moving(root, picks, monkeypatch):
    reader = make("Reader", permissionCeiling="plan")
    held = (roster.get_agent(reader), chat_engine.read_settings()[reader])
    with pytest.raises(EngineError) as refused:
        move(reader, baseAgent="agy")
    assert (refused.value.status, refused.value.code) == (409, "unsupported_ceiling")
    assert (roster.get_agent(reader), chat_engine.read_settings()[reader]) == held
    asks = move(reader, baseAgent="agy", permissionCeiling="edits", runtimeModeCeiling="approval-required")      # 사람이 권한까지 말하면 옮긴다
    assert (asks["baseDriver"], asks["runtimeModeCeiling"], asks["refusal"]) == ("antigravity", "approval-required", None)

    mailer = make("Mailer")
    monkeypatch.setattr(chat_engine_apps, "live_apps", lambda agent_id, access=None: ["gmail"] if agent_id == mailer else [])
    assert "antigravity" not in app_delivery.CHAT
    with pytest.raises(EngineError) as refused:
        move(mailer, baseAgent="agy")
    assert refused.value.code == "unsupported_apps" and "Turn the apps off first" in refused.value.message
    assert roster.get_agent(mailer)["engine"]["model_id"] == "claude-code"


@pytest.mark.parametrize("body,says", [
    ({"baseAgent": "codex", "enabled": True}, "separately"), ({"model": CODEX}, "together with baseAgent"), ({"baseAgent": "nobody"}, "baseAgent"),
    ({"baseAgent": "codex", "model": "claude-opus-5-5"}, "model is not in the model catalog"), ({"baseAgent": "claude", "effort": "ultra"}, "effort"),
])
def test_a_wrong_request_is_refused_and_nothing_is_kept(root, picks, body, says):
    ident = make()
    held = (roster.get_agent(ident), chat_engine.read_settings()[ident])
    with pytest.raises(EngineError) as refused:
        move(ident, **body)
    assert refused.value.status == 400 and says in refused.value.message
    assert (roster.get_agent(ident), chat_engine.read_settings()[ident]) == held


def test_moving_keeps_what_the_clis_said_about_their_sign_in(root, picks, monkeypatch):
    """그 답은 옮긴다고 바뀌지 않는다 - 지우면 바로 뒤의 목록이 CLI 마다 다시 묻느라 몇 초를 기다리고, 그 사이 Chat 은 옛 모습이다."""
    ident = make()
    monkeypatch.setitem(availability._probe_cache, "agy", (0.0, True, ""))
    availability._cache["claude|cli"] = (0.0, False, "CLI not installed")
    move(ident, baseAgent="codex")
    assert availability._probe_cache["agy"] == (0.0, True, "") and availability._cache.get("claude|cli") != (0.0, False, "CLI not installed")


def test_a_write_that_fails_half_way_leaves_the_agent_where_it_was(root, picks, monkeypatch):
    ident = make()
    held = (roster.get_agent(ident), chat_engine.read_settings()[ident])

    def full(*_args, **_kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as broken:
        broken.setattr(chat_engine, "write_setting", full)
        with pytest.raises(OSError, match="disk full"):
            move(ident, baseAgent="codex")
    assert (roster.get_agent(ident), chat_engine.read_settings()[ident]) == held


# ── 계정 바꾸기 창(`Replace account…`) ──────────────────────────────────────
def _row(ident: str, account: str = "claude") -> dict:
    rows = account_dependencies.inspect_account(account)["dependencies"]
    return next(row for row in rows if row["ref_id"] == f"chat_agent:{ident}")


def _decision(ident: str, target: str, **more) -> dict:
    return {"ref_id": f"chat_agent:{ident}", "action": "rebind", "target_account_id": target, "expected_account_id": "claude", **more}


@picks_a_model
def test_the_window_offers_other_companies_and_says_what_it_would_run_there(root, picks):
    ident, reader = make(), make("Reader", permissionCeiling="plan")
    row = _row(ident)
    assert {"claude-work", "codex", "agy"} <= set(row["compatible_account_ids"]) and "claude-work" not in row["moves"]      # 같은 회사에서는 모델이 그대로다
    assert row["moves"]["codex"] == {"model": CODEX, "label": model_catalog.load().combo("codex", "openai-subscription", CODEX)["label"], "effort": "max"}
    assert row["moves"]["agy"]["model"] == listed()[0]
    assert "agy" not in _row(reader)["compatible_account_ids"]                                  # 읽기 전용을 지키지 못하는 곳은 내놓지 않는다


def test_the_window_moves_with_the_model_it_showed(root, picks, monkeypatch):
    ident = make()
    name, chat_id, high, low = listed()
    picks.clear()
    done = account_dependencies.apply_rebind([_decision(ident, "agy", model=name, effort=low)])
    item = chat_engine.find(ident)
    assert done["rebound_count"] == 1 and picks == []
    assert (item.summary["baseDriver"], item.summary["model"], item.summary["effort"], item.account_id) == ("antigravity", chat_id, low, "agy")


def test_a_batch_that_fails_puts_every_agent_back(root, picks, monkeypatch):
    first, second = make(), make("Second")
    held = [(roster.get_agent(ident), chat_engine.read_settings()[ident]) for ident in (first, second)]
    real, calls = agent_moves.write, []

    def fail_second(move):
        calls.append(move)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(move)

    monkeypatch.setattr(agent_moves, "write", fail_second)
    with pytest.raises(OSError, match="disk full"):
        account_dependencies.apply_rebind([_decision(first, "codex"), _decision(second, "codex")])
    assert len(calls) == 2 and [(roster.get_agent(ident), chat_engine.read_settings()[ident]) for ident in (first, second)] == held


def test_the_window_refuses_what_the_agent_cannot_keep(root, picks):
    reader = make("Reader", permissionCeiling="plan")
    with pytest.raises(account_dependencies.RebindError, match="read-only"):
        account_dependencies.apply_rebind([_decision(reader, "agy")])
    with pytest.raises(account_dependencies.RebindError, match="must be names"):
        account_dependencies.apply_rebind([_decision(reader, "codex", model=3)])

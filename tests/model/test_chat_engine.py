"""채팅 엔진 제어 평면(D648 · D649)의 판정 — 특화 에이전트 목록(계약 4.1) · 오버레이(4.2) · 비용 문(4.3)의 표. HTTP 없이 서비스 함수를 부른다.

세계는 `_chat_engine_world.world` 다 - 임시 데이터 뿌리에 기반 등록 넷(`claude` · `claude-work` · `codex` · `agy`)이 있고, 엔진 서버의 출처는 닫힌 포트다.
모델 · CLI 는 하나도 뜨지 않는다. 비밀 꼴 글자는 실행 중에 짓는다.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend import (agent_specs, app_connections, app_delivery, atomic_io, audit, availability, chat_engine, chat_engine_apps, chat_engine_leads, model_discovery, roster,
                     spend_chat_engine, storage, tasks)
from backend.chat_engine import EngineError

from _apps_env import watch_keyring
from _chat_engine_world import account, custom, fake_connection_key, fake_openai_key, skill, world
from _optional import needs

CONTRACT_KEYS = {"agentId", "accountVersion", "instanceId", "name", "description", "accentColor", "baseDriver", "homePath", "model", "modelLabel", "allowedModels", "effort",
                 "runtimeModeCeiling", "memoryReadOnly", "delegatable", "enabled", "builtIn", "revision", "refusal"}
FACE_KEYS = {"profile_icon", "profile_color", "profile_head"}      # 특화 에이전트의 얼굴(D769 · D856) - 사진을 고른 편과 팀에는 없다
CONN = {"id": chat_engine.CONNECTION_ID, "kind": "local"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


def rows() -> dict[str, dict]:
    """로스터의 특화 에이전트 줄 - 설치된 설계 어시스턴트의 기본 탑재 줄(D650, `builtIn`)은 Del 이 있는 판에만 서므로 뺀다(그 줄은 Del 의 시험이 잰다)."""
    return {row["agentId"]: row for row in chat_engine.listing()["agents"] if not row["builtIn"]}


def enable(aid: str, **extra) -> None:
    chat_engine.write_setting(aid, enabled=True, **extra)


# ── instance id ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("agent_id,expected", [
    ("code_reviewer", "nabla-code_reviewer"),
    ("del", "nabla-del"),
    ("1abc", "nabla-1abc"),                                   # 숫자로 시작해도 `nabla-` 가 앞에 와서 글자로 시작한다
    ("a.b c", "nabla-a_b_c"),
    ("a/b\\c:d", "nabla-a_b_c_d"),
    ("é", "nabla-_"),
    ("x" * 80, "nabla-" + "x" * 58),                          # 64자에서 자른다
])
def test_the_instance_id_is_nabla_plus_the_id_with_every_illegal_character_replaced_and_at_most_64_characters(agent_id, expected):
    got = chat_engine.instance_id(agent_id)
    assert got == expected
    assert len(got) <= 64 and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", got)


# ── 목록(4.1) ────────────────────────────────────────────────────────────────
def test_the_listing_has_the_custom_agents_and_never_the_basic_cli_agents(root):
    custom("reviewer")
    custom("helper", model_id="codex")
    listed = rows()
    assert set(listed) == {"reviewer", "helper"}                                    # claude · claude-work · codex · agy 는 기본 등록이다
    assert set(listed["reviewer"]) == CONTRACT_KEYS | FACE_KEYS
    assert listed["reviewer"]["instanceId"] == "nabla-reviewer" and listed["reviewer"]["builtIn"] is False
    assert listed["reviewer"]["baseDriver"] == "claudeAgent" and listed["helper"]["baseDriver"] == "codex"
    assert listed["reviewer"]["accentColor"] is None and listed["reviewer"]["name"] == "Reviewer"


def test_an_agent_is_refused_as_disabled_until_a_person_turns_on_use_in_chat_and_delegation_is_off_by_default(root):
    custom("reviewer")
    row = rows()["reviewer"]
    assert row["enabled"] is False and row["delegatable"] is False and row["refusal"]["code"] == "disabled"
    enable("reviewer")
    row = rows()["reviewer"]
    assert row["enabled"] is True and row["refusal"] is None and row["delegatable"] is False
    chat_engine.write_setting("reviewer", delegatable=True)
    assert rows()["reviewer"]["delegatable"] is True


def test_an_unreadable_settings_file_names_its_reason_and_refuses_writes(root):
    """R1 P1 - 읽을 수 없는 설정 파일은 처음 설치가 아니다. 켜 둔 특화 에이전트도 꺼짐이고 그 까닭이 `settings_unreadable` 이며, 쓰기는 파일을 덮지 않는다."""
    custom("reviewer")
    enable("reviewer")
    damaged = b'{"schema": 1, "agents": {"reviewer": {"enabled": tru'
    chat_engine.settings_path().write_bytes(damaged)
    row = rows()["reviewer"]
    assert row["enabled"] is False and row["refusal"]["code"] == "settings_unreadable"
    with pytest.raises(EngineError) as caught:
        chat_engine.write_setting("reviewer", enabled=True)
    assert caught.value.status == 409 and caught.value.code == "settings_unreadable"
    assert chat_engine.settings_path().read_bytes() == damaged
    chat_engine.settings_path().unlink()                                  # 사람이 치우면 처음 설치처럼 다시 켤 수 있다
    enable("reviewer")
    assert rows()["reviewer"]["refusal"] is None


def test_an_agent_turned_off_in_agent_hub_stays_refused_even_when_use_in_chat_is_on(root):
    custom("reviewer", enabled=False)
    enable("reviewer")
    assert rows()["reviewer"]["refusal"]["code"] == "disabled"


def test_an_isolated_agent_is_listed_with_a_refusal_and_cannot_be_turned_on(root):
    custom("legacy", harness_mode=None)                      # Del 이 지은 옛 편 - 모드 칸이 없고 출처가 form 이면 격리다(`roster.default_harness_mode`)
    custom("sealed", harness_mode="isolated")
    for aid in ("legacy", "sealed"):
        chat_engine.write_setting(aid, enabled=True)
    listed = rows()
    for aid in ("legacy", "sealed"):
        assert listed[aid]["refusal"]["code"] == "isolated_harness", listed[aid]
        assert "never turns isolation off" in listed[aid]["refusal"]["message"]
        with pytest.raises(EngineError) as refused:
            chat_engine.set_switches(aid, {"enabled": True})
        assert refused.value.status == 409 and refused.value.code == "isolated_harness"
    chat_engine.set_switches("sealed", {"enabled": False})                          # 끄기는 언제든 된다


@needs("backend.platform_agents", "backend.platform_api")
def test_an_agent_del_builds_is_eligible_for_chat_like_one_made_in_agent_hub(root):
    """M2 검증의 `Note Taker` - Del 이 지은 새 에이전트가 `isolated_harness` 로 거절됐다. Del 의 검증 · 저장 길(D657)이 Agent Hub 의 만들기와 같은 상속 하네스로 짓는다.
    `Use in chat` 은 그대로 사람의 스위치다(만들기의 기본은 꺼짐 - 켜기로 풀리는 거절만 남는다)."""
    from backend import platform_agents, platform_api

    result = platform_agents.validate_proposal("del", {"kind": "agent", "instructions": "회의의 결정과 할 일을 정리한다.", "document": {
        "id": "note_taker", "name": "Note Taker", "description": "Takes meeting notes", "runtime": "cli",
        "engine": {"model_id": "claude-code"}, "harness": {}}})
    assert result["valid"], result["errors"]
    platform_api._save_agent(result, "create", "chat-note-taker", None)["commit"]()
    listed = {row["agentId"]: row for row in chat_engine.owner_listing()["agents"]}
    row = listed["note_taker"]
    assert row["eligibility"]["eligible"] is True, row
    assert row["refusal"]["code"] == "disabled" and row["baseDriver"] == "claudeAgent"
    chat_engine.set_switches("note_taker", {"enabled": True})
    assert rows()["note_taker"]["refusal"] is None


def test_an_agent_on_another_cli_is_listed_with_unsupported_base(root):
    custom("grok_helper", model_id="grok-cli")
    enable("grok_helper")
    row = rows()["grok_helper"]
    assert row["refusal"]["code"] == "unsupported_base" and row["baseDriver"] is None
    assert "Grok" in row["refusal"]["message"] and "Antigravity" in row["refusal"]["message"]


def test_an_agent_on_antigravity_runs_on_its_own_model_without_an_account_folder(root):
    custom("gemini_helper", model_id="antigravity", engine={"submodel": "Gemini 4 Hydrogen (High)"})
    enable("gemini_helper", ceiling="edits")
    row = rows()["gemini_helper"]
    assert row["refusal"] is None and row["baseDriver"] == "antigravity" and row["homePath"] is None
    # 목록의 이름(`agy models` 의 표시명)을 엔진이 부르는 id 와 강도로 옮겨 묶는다(D847)
    assert row["model"] == "gemini-4-hydrogen" and row["allowedModels"] == ["gemini-4-hydrogen"] and row["effort"] == "high"
    assert row["runtimeModeCeiling"] == "auto-accept-edits"
    assert chat_engine.eligibility(chat_engine.find("gemini_helper"))["notes"] == []
    overlay = chat_engine.overlay({"agentId": "gemini_helper", "threadId": "t-agy", "model": "gemini-4-hydrogen", "runtimeMode": "auto-accept-edits"})
    assert overlay["refusal"] is None and "## 성향 (Soul)" in overlay["instructions"] and overlay["disallowedTools"] == []


@pytest.mark.parametrize("ceiling", ["plan", "research"])
def test_a_read_only_agent_on_antigravity_is_refused_instead_of_running_wider(root, ceiling):
    custom("gemini_reader", model_id="antigravity")
    enable("gemini_reader", ceiling=ceiling)
    row = rows()["gemini_reader"]
    assert row["refusal"]["code"] == "unsupported_ceiling" and ceiling in row["refusal"]["message"]
    with pytest.raises(EngineError) as refused:
        chat_engine.set_switches("gemini_reader", {"enabled": True})
    assert refused.value.status == 409 and refused.value.code == "unsupported_ceiling"


def test_home_path_is_the_bound_account_folder_and_null_for_the_default_login(root):
    folder = account("claude-team", root)
    custom("reviewer")
    custom("team_reviewer")
    chat_engine.write_setting("team_reviewer", base_agent="claude-team")
    listed = rows()
    assert listed["reviewer"]["homePath"] is None                                    # 드라이버 기본(계정 폴더를 고르지 않은 로그인)
    assert listed["team_reviewer"]["homePath"] == str(folder)


def test_a_studio_agent_takes_its_base_and_home_from_its_binding_and_needs_an_inherit_base_layer(root):
    folder = account("claude-team", root)
    made = agent_specs.create({"name": "Planner", "engine": {"model_id": "claude-code"}, "harness": {"base_layer": "inherit", "permission": "edits"},
                               "persona": "You plan carefully.", "base_agent": "claude-team"})
    clean = agent_specs.create({"name": "Cleaner", "engine": {"model_id": "claude-code"}, "harness": {}, "persona": "You tidy.", "base_agent": "claude"})
    planner, cleaner = made["agent"]["id"], clean["agent"]["id"]
    enable(planner)
    enable(cleaner)
    listed = rows()
    assert listed[planner]["refusal"] is None and listed[planner]["homePath"] == str(folder)
    assert listed[planner]["runtimeModeCeiling"] == "auto-accept-edits"           # v2 의 `harness.permission`
    assert listed[cleaner]["refusal"]["code"] == "unsupported_fields" and "clean base layer" in listed[cleaner]["refusal"]["message"]
    enable(planner, ceiling="plan")                                                  # 정의의 상한과 Agent Hub 의 상한 가운데 좁은 쪽
    assert rows()[planner]["runtimeModeCeiling"] == "approval-required"


def test_a_studio_agent_without_a_binding_is_refused_as_unsupported_base(root):
    made = agent_specs.create({"name": "Loose", "engine": {"model_id": "claude-code"}, "harness": {"base_layer": "inherit"},
                               "persona": "You help.", "base_agent": "claude"})
    aid = made["agent"]["id"]
    from backend import agent_bindings

    agent_bindings.remove(aid)
    enable(aid)
    assert rows()[aid]["refusal"]["code"] == "unsupported_base"


def test_the_model_comes_from_the_submodel_through_the_model_catalog(root):
    custom("reviewer")
    custom("sonnet", engine={"submodel": "claude-sonnet-5-5"})
    custom("ghost", engine={"submodel": "claude-nonexistent-9"})
    for aid in ("reviewer", "sonnet", "ghost"):
        enable(aid)
    listed = rows()
    assert (listed["reviewer"]["model"], listed["reviewer"]["allowedModels"]) == (None, [])
    assert (listed["sonnet"]["model"], listed["sonnet"]["allowedModels"]) == ("claude-sonnet-5-5", ["claude-sonnet-5-5"])
    assert listed["ghost"]["refusal"]["code"] == "model_unavailable" and listed["ghost"]["model"] is None


@pytest.mark.parametrize("base,row,new", [("claude", "claude-code", "claude-opus-99"), ("codex", "codex", "gpt-99-astra")])
def test_an_agent_runs_on_a_model_its_cli_named_today(root, monkeypatch, base, row, new):
    """화면의 목록은 카탈로그가 아직 모르는 모델도 CLI 가 말하면 보이고 그리로 옮기라고 권한다(D31) - 그렇게 만들거나 옮긴 에이전트가 Chat 에서 거절되지 않는다."""
    said = {"submodels": [new], "labels": {}, "efforts": {new: ["low", "high"]}}
    monkeypatch.setattr(model_discovery, f"discover_{base}", lambda: said)
    custom("moved", model_id=row, engine={"submodel": new}, harness={"effort": "high"})
    enable("moved")
    listed = rows()["moved"]
    assert (listed["refusal"], listed["model"], listed["allowedModels"], listed["effort"]) == (None, new, [new], "high")
    made = chat_engine.create_agent({"name": "Made today", "baseAgent": base, "model": new, "effort": "low", "instructions": "You help."})
    assert (made["refusal"], made["model"], made["effort"]) == (None, new, "low")
    with pytest.raises(EngineError, match="model is not in the model catalog"):
        chat_engine.create_agent({"name": "Made up", "baseAgent": base, "model": f"{new}-x", "instructions": "You help."})

    said["submodels"] = ["something-else"]                                             # CLI 가 더는 말하지 않는다
    assert rows()["moved"]["refusal"]["code"] == "model_unavailable"


def test_the_effort_is_one_of_the_models_levels_or_null(root):
    custom("thinker", engine={"submodel": "claude-sonnet-5-5"}, harness={"effort": "max"})
    custom("plain", harness={"effort": "high"})
    custom("odd", engine={"submodel": "claude-sonnet-5-5"}, harness={"effort": "ultra"})
    listed = rows()
    assert listed["thinker"]["effort"] == "max"                                     # 그 모델의 카탈로그 강도
    assert listed["plain"]["effort"] == "high"                                      # 모델이 없으면 행의 공통 강도
    assert listed["odd"]["effort"] is None
    view = chat_engine.owner_view("odd")
    assert any("ultra" in note for note in view["eligibility"]["notes"])


@pytest.mark.parametrize("ceiling,mode", [("plan", "approval-required"), ("research", "approval-required"), ("edits", "auto-accept-edits"),
                                          ("full", "full-access"), (None, None)])
def test_the_permission_ceiling_maps_to_the_engine_runtime_mode(root, ceiling, mode):
    custom("reviewer")
    enable("reviewer", ceiling=ceiling)
    assert rows()["reviewer"]["runtimeModeCeiling"] == mode


@pytest.mark.parametrize("harness,label", [({"mcp": ["unregistered"]}, "MCP servers"), ({"dynamic_workflow": "on"}, "dynamic workflow"),
                                           ({"dynamic_workflow": True}, "dynamic workflow"), ({"raw": True}, "raw messages"),
                                           ({"fallback_models": ["codex"]}, "fallback models")])
def test_fields_the_engine_cannot_apply_yet_refuse_the_agent_instead_of_being_dropped(root, harness, label):
    custom("tooled", harness=harness, soul=None if harness.get("raw") else "You help.")
    enable("tooled")
    row = rows()["tooled"]
    assert row["refusal"]["code"] == "unsupported_fields" and label in row["refusal"]["message"], row


def test_fan_out_off_on_a_claude_agent_becomes_disallowed_tools_instead_of_a_refusal(root):
    custom("narrow", harness={"dynamic_workflow": "off"})
    enable("narrow")
    assert rows()["narrow"]["refusal"] is None
    got = chat_engine.overlay({"agentId": "narrow", "threadId": "t-1", "instanceId": "nabla-narrow"})
    assert got["refusal"] is None and got["disallowedTools"] == ["Agent", "Workflow"]


# 읽기 전용 상한이 막는 Claude Code 도구 - Del 의 엔진 세션이 막는 목록(`del_assistant.ENGINE_DISALLOWED_TOOLS`)과 같다
READ_ONLY_TOOLS = ["Edit", "MultiEdit", "Write", "NotebookEdit", "Bash", "PowerShell"]


@pytest.mark.parametrize("ceiling", ["plan", "research"])
def test_a_read_only_ceiling_takes_the_edit_and_shell_tools_away_from_a_claude_agent(root, ceiling):
    """plan · research 는 읽기 전용이다(`permissions.READ_ONLY`). 엔진의 approval-required 에서는 사람이 허락하면 편집 · 셸이 돌고 커밋된 `.claude/settings.json` 의
    허락 규칙은 허락 카드조차 건너뛰므로, 오버레이가 그 도구를 막는다 - 막기 규칙은 허락 규칙을 이긴다. 팬아웃 끔의 두 규칙은 그대로 앞에 선다."""
    custom("reviewer")
    custom("narrow", harness={"dynamic_workflow": "off"})
    enable("reviewer", ceiling=ceiling)
    enable("narrow", ceiling=ceiling)
    got = _overlay()
    assert got["refusal"] is None and got["runtimeModeCeiling"] == "approval-required"
    assert got["disallowedTools"] == READ_ONLY_TOOLS
    assert _overlay("narrow")["disallowedTools"] == ["Agent", "Workflow", *READ_ONLY_TOOLS]


@pytest.mark.parametrize("ceiling", ["edits", "full", None])
def test_an_agent_that_may_edit_keeps_its_edit_and_shell_tools(root, ceiling):
    custom("reviewer")
    custom("narrow", harness={"dynamic_workflow": "off"})
    enable("reviewer", ceiling=ceiling)
    enable("narrow", ceiling=ceiling)
    assert _overlay()["refusal"] is None and _overlay()["disallowedTools"] == []
    assert _overlay("narrow")["disallowedTools"] == ["Agent", "Workflow"]


def test_a_studio_agent_whose_definition_is_read_only_loses_the_edit_and_shell_tools(root):
    """v2 편의 정의 상한(`harness.permission`)도 같다 - Agent Hub 의 상한과 좁은 쪽(`_ceiling_of`)이 읽기 전용이면 막는다."""
    made = agent_specs.create({"name": "Reader", "engine": {"model_id": "claude-code"}, "harness": {"base_layer": "inherit", "permission": "plan"},
                               "persona": "You read carefully.", "base_agent": "claude"})
    aid = made["agent"]["id"]
    enable(aid)
    got = _overlay(aid)
    assert got["refusal"] is None and got["disallowedTools"] == READ_ONLY_TOOLS


def test_a_codex_agent_gets_no_claude_tool_names_for_its_read_only_ceiling(root):
    """막는 도구는 Claude Code 의 이름이라 Codex 는 싣지 않는다(계약 9a - 엔진도 Codex 에는 적용하지 않는다). Codex 의 읽기 전용은 런타임 모드의 몫이다."""
    custom("helper", model_id="codex")
    enable("helper", ceiling="plan")
    got = _overlay("helper")
    assert got["refusal"] is None and got["runtimeModeCeiling"] == "approval-required" and got["disallowedTools"] == []


def test_the_revision_follows_the_read_only_tool_list(root, monkeypatch):
    """막는 도구가 바뀌면 그 에이전트의 판이 바뀐다 - 엔진은 `(agentId, revision, threadId)` 로 오버레이를 담아 두므로 옛 목록의 오버레이를 버린다. 목록이 닿지 않는 에이전트의
    판은 그대로다."""
    custom("reviewer")
    custom("writer")
    enable("reviewer", ceiling="plan")
    enable("writer", ceiling="edits")
    before = {row["agentId"]: row["revision"] for row in rows().values()}
    monkeypatch.setattr(chat_engine, "READ_ONLY_TOOLS", ("Edit", "Write"))
    after = {row["agentId"]: row["revision"] for row in rows().values()}
    assert after["reviewer"] != before["reviewer"] and after["writer"] == before["writer"]
    got = _overlay()
    assert got["revision"] == after["reviewer"] and got["disallowedTools"] == ["Edit", "Write"]


def test_agents_that_fold_into_one_instance_id_are_all_refused(root, monkeypatch):
    custom("one")
    custom("two")
    enable("one")
    enable("two")
    monkeypatch.setattr(chat_engine, "instance_id", lambda agent_id: "nabla-same")
    listed = rows()
    assert listed["one"]["refusal"]["code"] == listed["two"]["refusal"]["code"] == "instance_conflict"


def test_the_revision_changes_whenever_a_listed_agent_changes_and_only_then(root):
    custom("reviewer")
    custom("other")
    enable("reviewer")
    first = chat_engine.listing()
    assert chat_engine.listing() == first                                            # 아무것도 안 바뀌면 판도 그대로다
    one = {row["agentId"]: row["revision"] for row in first["agents"]}
    assert all(isinstance(rev, int) and 0 < rev < 2 ** 53 for rev in one.values())
    (root / "registry" / "souls" / "reviewer.md").write_text("You review diffs very carefully.\n", encoding="utf-8")
    second = chat_engine.listing()
    two = {row["agentId"]: row["revision"] for row in second["agents"]}
    assert second["revision"] != first["revision"] and two["reviewer"] != one["reviewer"] and two["other"] == one["other"]
    chat_engine.write_setting("other", delegatable=True)
    third = chat_engine.listing()
    assert third["revision"] != second["revision"] and {row["agentId"]: row["revision"] for row in third["agents"]}["other"] != two["other"]


def test_deleting_an_agent_forgets_its_engine_switches(root):
    custom("reviewer")
    enable("reviewer", delegatable=True, ceiling="edits")
    roster.delete_agent("reviewer")
    assert "reviewer" not in chat_engine.read_settings()
    custom("reviewer")                                                                # 같은 id 로 다시 만든 편은 꺼진 채로 시작한다
    assert rows()["reviewer"]["enabled"] is False and rows()["reviewer"]["delegatable"] is False


# ── 오버레이(4.2) ────────────────────────────────────────────────────────────
def _overlay(aid="reviewer", **extra):
    return chat_engine.overlay({"agentId": aid, "revision": 1, "threadId": "t-1", "instanceId": chat_engine.instance_id(aid),
                                "model": None, "runtimeMode": "approval-required", "cwd": "C:/work/repo", **extra})


def test_the_overlay_carries_the_soul_then_the_skills_under_korean_headings_and_no_mcp_server(root):
    first, second = skill("diff_review", title="Diff review"), skill("tests_first", title="Tests first")
    custom("reviewer", soul="You review diffs carefully.", harness={"skills": [first, second], "effort": "high"})
    enable("reviewer", ceiling="edits")
    got = _overlay()
    assert got["refusal"] is None
    assert set(got) == {"agentId", "revision", "instructions", "mcpServers", "allowedTools", "disallowedTools", "additionalDirectories", "model",
                        "effort", "runtimeModeCeiling", "refusal"} | FACE_KEYS
    assert got["mcpServers"] == {} and got["allowedTools"] == [] and got["disallowedTools"] == [] and got["additionalDirectories"] == []
    assert (got["effort"], got["runtimeModeCeiling"], got["revision"]) == ("high", "auto-accept-edits", rows()["reviewer"]["revision"])
    text = got["instructions"]
    assert text.startswith("## 성향 (Soul)\nYou review diffs carefully.")
    assert text.index("## 에이전트 스킬 (Agent skill: diff_review.md)") < text.index("## 에이전트 스킬 (Agent skill: tests_first.md)")
    assert "# Skill: Diff review" in text


def test_skills_past_the_budget_are_left_out_with_a_note(root):
    big = "x" * 9000
    names = [skill(f"big_{n}", title=f"Big {n}", body="# Skill: {title}\n\n## 수행할 업무\n\n" + big + "\n\n## 작업 절차\n\n1. 한다.\n\n## 검증 기준\n\n- 확인.\n")
             for n in range(3)]
    custom("reviewer", harness={"skills": names})
    enable("reviewer")
    text = _overlay()["instructions"]
    assert "## 에이전트 스킬 (Agent skill: big_0.md)" in text and "## 에이전트 스킬 (Agent skill: big_1.md)" in text
    assert "## 에이전트 스킬 (Agent skill: big_2.md)" not in text and "## 싣지 못한 스킬" in text and "big_2.md" in text
    assert any("big_2.md" in note for note in chat_engine.owner_view("reviewer")["eligibility"]["notes"])


def test_nothing_secret_shaped_reaches_the_overlay_or_the_listing(root):
    leaky = f"Use {fake_openai_key()} for the API and {fake_connection_key()} for Nabla.\napi_key = synthetic123def456\nBearer " + "Tok3n" * 6
    custom("leaky", soul=leaky)
    enable("leaky")
    text = _overlay("leaky")["instructions"]
    dumped = json.dumps(chat_engine.listing())
    for secret in (fake_openai_key(), fake_connection_key(), "synthetic123def456", "Tok3n" * 6):
        assert secret not in text and secret not in dumped
    assert text.count(chat_engine.REDACTED) == 4 and "api_key = <redacted>" in text


def test_a_model_outside_the_bound_model_is_refused_as_model_not_allowed(root):
    custom("sonnet", engine={"submodel": "claude-sonnet-5-5"})
    enable("sonnet")
    assert _overlay("sonnet", model="claude-opus-5-5")["refusal"]["code"] == "model_not_allowed"
    assert _overlay("sonnet")["refusal"]["code"] == "model_not_allowed"                    # 모델을 말하지 않으면 묶인 모델인지 알 수 없다
    allowed = _overlay("sonnet", model="claude-sonnet-5-5")
    assert allowed["refusal"] is None and allowed["model"] == "claude-sonnet-5-5"
    custom("free")
    enable("free")
    assert _overlay("free", model="claude-opus-5-5")["refusal"] is None                      # 묶인 모델이 없으면 무엇이든 된다


def test_a_runtime_mode_above_the_ceiling_is_refused(root):
    custom("planner")
    enable("planner", ceiling="plan")
    assert _overlay("planner", runtimeMode="full-access")["refusal"]["code"] == "runtime_mode_above_ceiling"
    assert _overlay("planner", runtimeMode="auto-accept-edits")["refusal"]["code"] == "runtime_mode_above_ceiling"
    assert _overlay("planner", runtimeMode="approval-required")["refusal"] is None


def test_a_refused_unknown_or_mismatched_agent_gets_no_instructions(root):
    custom("sealed", harness_mode="isolated")
    custom("reviewer")
    enable("reviewer")
    sealed = _overlay("sealed")
    assert sealed["refusal"]["code"] == "isolated_harness" and sealed["instructions"] == ""
    assert _overlay("nobody")["refusal"]["code"] == "unknown_agent"
    assert _overlay("reviewer", instanceId="nabla-other")["refusal"]["code"] == "unknown_agent"


# ── 앱 중계(D661 2 · 3) ──────────────────────────────────────────────────────
ORIGIN = "http://127.0.0.1:8100"
CONN_ID = chat_engine.CONNECTION_ID
_WORK = Path("C:/work") if os.name == "nt" else Path("/work")
_WORK_REPO = str(_WORK / "repo")


def _apps_overlay(aid="reviewer", thread="t-1", **extra):
    """라우트가 부르는 꼴 - 띄우개가 부를 연결 id 와 이 Nabla 의 루프백 주소가 실린다."""
    body = {"agentId": aid, "revision": 1, "threadId": thread, "instanceId": chat_engine.instance_id(aid), "model": None,
            "runtimeMode": "approval-required", "cwd": _WORK_REPO, **extra}
    return chat_engine.overlay(body, conn_id=chat_engine.CONNECTION_ID, control_plane=ORIGIN)


def _connect(aid: str, app: str = "filesystem") -> dict:
    """Agent Hub 의 + Add 와 같은 길(`app_connections.add`) - Filesystem · Playwright 는 자격이 없어 곧바로 `connected` 다."""
    return app_connections.add({"app": app, "agents": [aid]})["agents"][0]


def test_an_agent_with_a_connected_app_gets_the_apps_relay_with_args_only_and_no_pre_approval(root):
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    _connect("reviewer")
    got = _apps_overlay()
    assert got["refusal"] is None and set(got["mcpServers"]) == {chat_engine.APPS_SERVER}
    assert got["mcpServers"][chat_engine.APPS_SERVER] == {
        "type": "stdio", "command": sys.executable,
        "args": ["-I", str(chat_engine.DESIGN_LAUNCHER), "--server", "apps", "--thread", "t-1", "--agent", "reviewer", "--control-plane", ORIGIN,
                 "--connection-id", chat_engine.CONNECTION_ID, "--key-file", str(chat_engine.key_file())],
        "env": {"NABLA_ROOT": str(root.resolve()), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}}
    assert got["allowedTools"] == []                                                   # 미리 허락하지 않는다 - 엔진이 스레드의 모드대로 묻는다
    assert "NABLA_APPS" not in json.dumps(got)                                         # 다리의 환경(에이전트 · 접근 · 출처)은 Nabla 쪽에서만 짓는다
    session = chat_engine_apps.session_of(CONN_ID, "reviewer", "t-1")
    assert session is not None and session["workspace"] == _WORK_REPO   # 그 스레드의 작업 폴더가 다리의 `{workspace}` 가 된다
    assert chat_engine_apps.session_of(CONN_ID, "reviewer", "t-2") is None and chat_engine_apps.session_of(CONN_ID, "other", "t-1") is None


def test_no_app_that_is_off_waits_for_sign_in_or_needs_a_setting_brings_the_relay(root):
    """중계는 켜지고 연결되고 다리에 붙을 수 있는 앱이 있을 때만 선다 - 없으면 지금처럼 `mcpServers: {}` 이고 장부에도 적지 않는다."""
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    saved = _connect("reviewer")
    app_connections.patch("reviewer", "filesystem", {"enabled": False, "base_revision": saved["revision"]})
    assert _apps_overlay()["mcpServers"] == {}
    _connect("reviewer", "linear")                                                    # OAuth 앱 - 로그인 전이라 `sign_in_needed` 다
    assert _apps_overlay()["mcpServers"] == {}
    _connect("reviewer", "supabase")
    doc = app_connections.read("reviewer")
    next(c for c in doc["connections"] if c["app"] == "supabase")["state"] = "connected"
    atomic_io.write_json(app_connections._record_path("reviewer"), doc)               # 로그인했어도 `project_ref` 를 둘 칸이 없다(D661 5)
    assert _apps_overlay()["mcpServers"] == {}
    assert chat_engine_apps.session_of(CONN_ID, "reviewer", "t-1") is None


def test_a_read_only_agent_gets_the_relay_only_for_apps_that_have_a_read_mode(root):
    custom("planner")
    enable("planner", ceiling="plan")
    _connect("planner", "playwright")                                                 # 읽기 방식이 없다 - 읽기 호출의 다리는 이 앱을 빼므로 중계도 서지 않는다
    assert _apps_overlay("planner")["mcpServers"] == {}
    _connect("planner", "filesystem")                                                 # 읽기 도구의 닫힌 목록이 있다
    got = _apps_overlay("planner")
    assert set(got["mcpServers"]) == {chat_engine.APPS_SERVER} and got["disallowedTools"] == list(chat_engine.READ_ONLY_TOOLS)


def test_refused_agents_and_threads_the_relay_cannot_carry_get_no_relay(root):
    """Del 은 앱의 판을 받지 않는다(`engine_agents` 가 특화 에이전트에만 잰다) - Del 의 오버레이는 `tests/surface/test_chat_engine_del.py` 가 앱 기록을 둔 채로 잰다."""
    custom("reviewer")
    _connect("reviewer")
    refused = _apps_overlay()                                                          # Use in chat 이 꺼졌다
    assert refused["refusal"]["code"] == "disabled" and refused["mcpServers"] == {}
    enable("reviewer")
    odd = _apps_overlay(thread="run:thread:t%3A1")                                    # 엔진 스레드의 꼴이지만 `%` 가 든 id 는 중계의 인자로 싣지 않는다
    assert odd["refusal"] is None and odd["mcpServers"] == {} and chat_engine_apps.session_of(CONN_ID, "reviewer", "run:thread:t%3A1") is None
    colon = _apps_overlay(thread="thread:project:p-1:t-1")                            # 엔진이 지은 스레드(`:`)는 싣는다
    assert set(colon["mcpServers"]) == {chat_engine.APPS_SERVER} and "thread:project:p-1:t-1" in colon["mcpServers"]["nabla-apps"]["args"]
    with pytest.raises(EngineError) as unnamed:
        chat_engine.overlay({"agentId": "reviewer", "threadId": "t-1", "instanceId": "nabla-reviewer", "runtimeMode": "approval-required"})
    assert unnamed.value.status == 500 and "loopback address" in unnamed.value.message   # 띄우개가 부를 자리를 모르면 조용히 빼지 않는다


def test_connecting_or_turning_off_an_app_changes_only_that_agents_revision(root):
    """엔진은 오버레이를 `(agentId, revision, threadId)` 로 담는다 - 앱을 잇거나 끄면 그 에이전트의 판이 바뀌어 담아 둔 오버레이가 풀린다(다리는 `listChanged: false` 다).
    앱이 없어지면 판은 앱이 생기기 전과 같다(앱의 판이 없는 지문은 앞의 바이트 그대로다)."""
    custom("reviewer")
    custom("other")
    enable("reviewer")
    enable("other")
    before = {row["agentId"]: row["revision"] for row in rows().values()}
    saved = _connect("reviewer")
    connected = {row["agentId"]: row["revision"] for row in rows().values()}
    assert connected["reviewer"] != before["reviewer"] and connected["other"] == before["other"]
    assert _apps_overlay()["revision"] == connected["reviewer"]
    app_connections.patch("reviewer", "filesystem", {"enabled": False, "base_revision": saved["revision"]})
    assert {row["agentId"]: row["revision"] for row in rows().values()} == before


def test_a_catalog_that_cannot_be_read_drops_the_relay_but_never_the_engines_listing(root, monkeypatch):
    from backend import app_catalog

    custom("reviewer")
    enable("reviewer")
    before = rows()["reviewer"]["revision"]
    _connect("reviewer")

    def broken(*args, **kwargs):
        raise ValueError("catalog")

    monkeypatch.setattr(app_catalog, "list_apps", broken)
    assert rows()["reviewer"]["revision"] == before                                    # 엔진의 목록(`/agents`)은 그대로 선다 - 앱이 없는 판이다
    assert _apps_overlay()["mcpServers"] == {}


def test_a_ledger_that_cannot_be_written_refuses_the_turn_instead_of_dropping_the_apps(root, monkeypatch):
    custom("reviewer")
    enable("reviewer")
    _connect("reviewer")

    def full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(chat_engine_apps, "remember", full)
    with pytest.raises(EngineError) as refused:
        _apps_overlay()
    assert refused.value.status == 503 and refused.value.message == "Nabla could not prepare Reviewer's apps for this chat. Try again"


def test_the_apps_marker_holds_app_ids_and_generations_only(root):
    custom("reviewer")
    enable("reviewer")
    _connect("reviewer")
    _connect("reviewer", "playwright")
    generations = app_connections.read("reviewer")["generations"]
    marker = chat_engine.find("reviewer").apps
    assert marker == [["filesystem", generations["filesystem"]], ["playwright", generations["playwright"]]]
    assert all(isinstance(app, str) and isinstance(generation, int) for app, generation in marker)


def test_what_the_engine_polls_reads_the_app_records_and_never_the_keyring(root, monkeypatch):
    """엔진은 `/agents` 를 쉬지 않고 묻고 턴마다 오버레이를 받는다 - 그 길(목록 · 앱의 판 · Chat 판정 · `surfaces` · 오버레이)은 연결 기록과 카탈로그만 읽는다(D661 1 · 3).
    열쇠가 있어야 하는 앱(GitHub)도 기록의 `state` 로 판에 든다. 손이 닿은 이름을 세므로 예외를 삼키는 길로 키링을 불러도 빨개진다(`_apps_env.watch_keyring`)."""
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    _connect("reviewer")
    _connect("reviewer", "github")
    doc = app_connections.read("reviewer")
    next(c for c in doc["connections"] if c["app"] == "github")["state"] = "connected"     # 열쇠를 넣은 뒤의 기록 - 열쇠 자체는 키링에만 있다
    atomic_io.write_json(app_connections._record_path("reviewer"), doc)
    watch = watch_keyring(monkeypatch)
    marker = {item.agent_id: item for item in chat_engine.engine_agents()}["reviewer"].apps
    assert [app for app, _generation in marker] == ["filesystem", "github"]
    assert chat_engine_apps.live_apps("reviewer", "write") == marker
    assert rows()["reviewer"]["refusal"] is None and "reviewer" in {row["agentId"] for row in chat_engine.owner_listing()["agents"]}
    index = chat_engine_apps.engine_index()
    reach = chat_engine_apps.chat_reach(roster.get_agent("reviewer"), index)
    assert reach["reachable"] is True and reach["access"] == "write"
    for connection in doc["connections"]:
        assert app_connections.surfaces(connection, {"reachable": True, "reason": None}, reach)["chat"]["reachable"] is True
    assert set(_apps_overlay()["mcpServers"]) == {chat_engine.APPS_SERVER}
    assert watch.touched == []


def test_a_listing_that_cannot_be_built_says_chat_was_not_checked(root, monkeypatch):
    """엔진 목록을 짓지 못하면 Chat 판정은 "확인하지 못했다" 다(D661 1) - "Chat 이 이 에이전트를 못 돌린다" 고 넘겨짚지 않는다. Runs 의 판정 · 설치된 기본 에이전트의 까닭은
    그대로이고, Apps 목록은 엔진 목록을 한 번만 짓는다."""
    custom("reviewer")
    enable("reviewer")
    _connect("reviewer")
    _connect("claude")
    calls = []

    def broken():
        calls.append("engine_agents")
        raise ValueError("listing")

    monkeypatch.setattr(chat_engine, "engine_agents", broken)
    assert chat_engine_apps.engine_index() is None
    assert chat_engine_apps.chat_reach(roster.get_agent("reviewer"), None) == {
        "reachable": False, "reason": chat_engine_apps.CHAT_UNCHECKED, "measured": False, "access": None, "delivery": None}
    calls.clear()
    listed = {row["agent_id"]: row for row in app_connections.list_agents()}
    assert calls == ["engine_agents"]
    unchecked = {"reachable": False, "reason": chat_engine_apps.CHAT_UNCHECKED, "measured": False}
    assert listed["reviewer"]["surfaces"]["chat"] == unchecked and listed["reviewer"]["connections"][0]["surfaces"]["chat"] == unchecked
    assert listed["reviewer"]["connections"][0]["surfaces"]["runs"] == {"reachable": True, "reason": None}
    assert listed["claude"]["surfaces"]["chat"]["reason"] == chat_engine_apps.CHAT_BASE
    assert app_connections.agent_view("reviewer")["surfaces"]["chat"] == unchecked


def test_chat_reach_tells_specialized_agents_from_installed_ones(root):
    custom("reviewer")
    enable("reviewer", ceiling="plan")
    custom("quiet")                                                                    # Use in chat 이 꺼졌다
    index = chat_engine_apps.engine_index()
    reach = chat_engine_apps.chat_reach(roster.get_agent("reviewer"), index)
    assert reach == {"reachable": True, "reason": None, "measured": True, "access": "read",
                     "delivery": app_delivery.chat_public("claudeAgent")}              # Claude 기반의 Chat 길은 2026-11-18 에 쟀다(D661 6)
    quiet = chat_engine_apps.chat_reach(roster.get_agent("quiet"), index)
    assert quiet["reachable"] is False and quiet["reason"] == "Turn on Use in chat for this agent in Agent Hub to use it in chat."
    base = chat_engine_apps.chat_reach(roster.get_agent("claude"), index)
    assert base["reachable"] is False and base["reason"] == chat_engine_apps.CHAT_BASE and base["delivery"] is None


def _unusable(agent_id):
    return chat_engine_apps.unusable_apps(roster.get_agent(agent_id), app_connections.agent_view(agent_id),
                                          chat_engine_apps.engine_index(), app_connections.catalog_index())


def test_an_agent_that_only_reads_in_chat_cannot_use_apps_without_a_read_only_mode(root):
    custom("reader")
    enable("reader", ceiling="plan")
    custom("editor")
    enable("editor", ceiling="edits")
    custom("quiet")                                                                    # Use in chat 이 꺼졌다 - 팀(Runs)에서는 앱을 쓴다
    never = {"supabase": app_connections.NEEDS_SETTING, "vercel": app_connections.catalog_index()["vercel"]["unavailable_reason"]}
    assert _unusable("editor") == never and _unusable("quiet") == never
    modeless = {app for app, row in app_connections.catalog_index().items() if row["read_only"]["mode"] == "none"}      # 표는 tests/governance/test_app_read_policy.py 가 잠근다
    assert {"notion", "playwright", "slack", "higgsfield"} <= modeless
    assert _unusable("reader") == {**dict.fromkeys(modeless, app_connections.READ_ONLY_APP), **never}


def test_a_connected_app_is_judged_by_the_scopes_it_was_given(root):
    custom("reader")
    enable("reader", ceiling="plan")
    assert "google-drive" not in _unusable("reader")                                   # 기본 범위는 읽기다
    app_connections.add({"app": "google-drive", "agents": ["reader"], "scopes": app_connections.catalog_index()["google-drive"]["scopes"]})
    assert _unusable("reader")["google-drive"] == app_connections.READ_ONLY_SCOPES


def test_the_apps_view_says_where_each_connection_works(root, monkeypatch):
    """Agent Hub › 에이전트 › Apps 의 판(`GET /api/apps/agents/{agent}`) - 특화 에이전트의 앱은 Runs 와 Chat, 설치된 기본 에이전트의 앱은 Runs 만이다.
    Chat 의 `measured` 는 그 기반 드라이버의 길을 실제 CLI 로 쟀는가다 - Claude 기반은 2026-11-18 에 쟀고(D661 6), 재지 않은 판은 거짓이다."""
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    _connect("reviewer")
    _connect("claude")
    view = app_connections.agent_view("reviewer")
    assert view["connections"][0]["surfaces"] == {"runs": {"reachable": True, "reason": None},
                                                  "chat": {"reachable": True, "reason": None, "measured": True}}
    assert view["surfaces"]["chat"] == {"reachable": True, "reason": None, "measured": True}
    assert view["chat_delivery"]["id"] == "chat:claudeAgent" and view["chat_delivery"]["measured"] is True
    assert view["chat_delivery"]["checked"] == "2026-11-18" and view["chat_delivery"]["cli"] == "2.1.327"
    with monkeypatch.context() as patch:
        patch.setitem(app_delivery.CHAT, "claudeAgent", {**app_delivery.CHAT["claudeAgent"], "checked": None, "cli": None, "result": None})
        unmeasured = app_connections.agent_view("reviewer")
    assert unmeasured["connections"][0]["surfaces"]["chat"] == {"reachable": True, "reason": None, "measured": False}
    assert unmeasured["surfaces"]["chat"]["measured"] is False and unmeasured["chat_delivery"]["measured"] is False
    base = app_connections.agent_view("claude")
    assert base["connections"][0]["surfaces"]["runs"] == {"reachable": True, "reason": None}
    assert base["connections"][0]["surfaces"]["chat"] == {"reachable": False, "reason": chat_engine_apps.CHAT_BASE, "measured": False}
    listed = {row["agent_id"]: row for row in app_connections.list_agents()}
    assert listed["reviewer"]["connections"] == view["connections"] and listed["claude"]["surfaces"] == base["surfaces"]


@pytest.mark.parametrize("bad", ["io", "json", "schema", "threads", "row", "time"])
def test_thread_ledger_edit_requires_an_intact_ledger(root, monkeypatch, bad):
    chat_engine_apps.remember(CONN_ID, "reviewer", "t-1", None)
    path = chat_engine_apps._ledger_path()
    doc = json.loads(path.read_bytes())
    if bad == "schema":
        doc["schema"] += 1
    elif bad == "threads":
        doc["threads"] = {}
    elif bad == "row":
        doc["threads"].append(None)
    elif bad == "time":
        doc["threads"][0]["at"] = "invalid"
    path.write_bytes(b"{" if bad == "json" else json.dumps(doc).encode())
    before = path.read_bytes()
    read = Path.read_text

    def read_text(p, *args, **kwargs):
        if p == path and bad == "io":
            raise PermissionError
        return read(p, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", read_text)
        with pytest.raises(OSError):
            chat_engine_apps.remember(CONN_ID, "reviewer", "t-2", None)
    assert path.read_bytes() == before
    if bad in ("io", "row"):
        assert chat_engine_apps.session_of(CONN_ID, "reviewer", "t-1")
    assert chat_engine_apps.session_of(CONN_ID, "reviewer", "t-2") is None


def test_the_thread_ledger_keeps_the_newest_workspace_and_forgets_old_threads(root, monkeypatch):
    chat_engine_apps.remember(CONN_ID, "reviewer", "t-1", str(_WORK / "one"))
    chat_engine_apps.remember(CONN_ID, "reviewer", "t-1", str(_WORK / "two"))
    chat_engine_apps.remember(CONN_ID, "reviewer", "t-2", "relative/folder")                   # 절대 경로가 아니면 폴더를 모르는 것으로 둔다(그 스레드의 스크래치)
    assert chat_engine_apps.session_of(CONN_ID, "reviewer", "t-1")["workspace"] == str(_WORK / "two")
    assert chat_engine_apps.session_of(CONN_ID, "reviewer", "t-2")["workspace"] is None
    rows_ = json.loads((chat_engine.engine_dir() / chat_engine_apps.LEDGER_FILE).read_text(encoding="utf-8"))["threads"]
    assert [(row["agent"], row["thread"]) for row in rows_] == [("reviewer", "t-1"), ("reviewer", "t-2")]
    old = (datetime.now(timezone.utc) - timedelta(days=chat_engine_apps.LEDGER_DAYS + 1)).isoformat(timespec="seconds").replace("+00:00", "Z")
    rows_[0]["at"] = old
    atomic_io.write_json(chat_engine.engine_dir() / chat_engine_apps.LEDGER_FILE, {"schema": 1, "threads": rows_})
    assert chat_engine_apps.session_of(CONN_ID, "reviewer", "t-1") is None                     # 30일 넘게 오버레이를 받지 않은 스레드는 닫힌다
    monkeypatch.setattr(chat_engine_apps, "LEDGER_KEEP", 2)
    chat_engine_apps.remember(CONN_ID, "reviewer", "t-3", str(_WORK / "three"))
    chat_engine_apps.remember(CONN_ID, "reviewer", "t-4", str(_WORK / "four"))
    kept = json.loads((chat_engine.engine_dir() / chat_engine_apps.LEDGER_FILE).read_text(encoding="utf-8"))["threads"]
    assert [row["thread"] for row in kept] == ["t-3", "t-4"]                          # 가장 최근 것만 남는다


# 포크의 오버레이 디코더(`packages/contracts/src/nabla.ts` 의 `NablaOverlay`)가 받는 꼴 - 거절이어도 모든 칸이 이 꼴이어야 엔진이 그 거절을 읽는다(아니면 "bad answer" 다)
def _decodable_overlay(answer: dict) -> bool:
    nonneg_int = isinstance(answer.get("revision"), int) and not isinstance(answer["revision"], bool) and answer["revision"] >= 0
    trimmed = isinstance(answer.get("agentId"), str) and answer["agentId"].strip() == answer["agentId"] and answer["agentId"] != ""
    refusal = answer.get("refusal")
    return (nonneg_int and trimmed and isinstance(answer.get("instructions"), str) and isinstance(answer.get("mcpServers"), dict)
            and all(isinstance(answer.get(key), list) for key in ("allowedTools", "disallowedTools", "additionalDirectories"))
            and (refusal is None or (isinstance(refusal.get("code"), str) and refusal["code"].strip() and isinstance(refusal.get("message"), str))))


@pytest.mark.parametrize("extra,revision", [({"revision": 7}, 7), ({"revision": 0}, 0), ({"revision": None}, 0)])
def test_an_unknown_agent_overlay_is_an_answer_the_engine_can_decode(root, extra, revision):
    """모르는 에이전트의 오버레이는 `revision: null` 이었다 - 포크의 디코더가 그 답을 버려(bad answer) 엔진이 Nabla 의 까닭(`unknown_agent`)을 보이지 못했다(리뷰 지적).
    요청의 판을 그대로 돌려주고(엔진이 견주는 값이다), 요청이 판을 싣지 않았으면 0 이다."""
    got = _overlay("nobody", **extra)
    assert got["refusal"]["code"] == "unknown_agent" and got["revision"] == revision and _decodable_overlay(got), got
    custom("reviewer")
    enable("reviewer")
    mismatched = _overlay("reviewer", instanceId="nabla-other", **extra)
    assert mismatched["refusal"]["code"] == "unknown_agent" and _decodable_overlay(mismatched), mismatched


def test_an_overlay_request_without_a_runtime_mode_is_read_as_full_access_against_the_ceiling(root):
    """계약 4.2 의 요청은 늘 런타임 모드를 싣는다 - 싣지 않으면 비용 문과 같이 가장 넓은 모드(full-access)로 잰다(D657)."""
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    body = {"agentId": "reviewer", "threadId": "t-1", "instanceId": "nabla-reviewer", "model": None, "cwd": "C:/work/repo"}
    assert chat_engine.overlay(body)["refusal"]["code"] == "runtime_mode_above_ceiling"
    custom("builder")
    enable("builder", ceiling="full")
    assert chat_engine.overlay({**body, "agentId": "builder", "instanceId": "nabla-builder"})["refusal"] is None


@pytest.mark.parametrize("body", [None, [], {"threadId": "t-1"}, {"agentId": "reviewer"}, {"agentId": "reviewer", "threadId": "../x"},
                                  {"agentId": "reviewer", "threadId": "t-1", "runtimeMode": "everything"},
                                  {"agentId": "reviewer", "threadId": "t-1", "revision": "3"},
                                  {"agentId": "reviewer", "threadId": "t-1", "revision": -1}])          # 계약의 판은 음이 아닌 정수다
def test_a_malformed_overlay_request_is_a_400(root, body):
    with pytest.raises(EngineError) as refused:
        chat_engine.overlay(body)
    assert refused.value.status == 400 and refused.value.code == "invalid_request"


# ── 비용 문(4.3, D649) ───────────────────────────────────────────────────────
BASE = {"phase": "turn.start", "threadId": "t-1", "runId": "r-1", "attemptId": "a-1", "instanceId": "claudeAgent", "driver": "claudeAgent",
        "agentId": None, "model": "claude-sonnet-5-5", "homePath": None, "envNames": ["ANTHROPIC_BASE_URL"], "transport": "cli",
        "runtimeMode": "full-access", "threadCreatedBy": "user", "threadCreationSource": "web", "messageCreatedBy": "user",
        "messageCreationSource": "web", "subagent": False, "parentThreadId": None}


def _decide(**changes):
    return spend_chat_engine.decide(spend_chat_engine.admission_request({**BASE, **changes}))


@pytest.mark.parametrize("changes", [
    {}, {"driver": "codex", "instanceId": "codex"}, {"driver": "cursor", "instanceId": "cursor"}, {"driver": "opencode", "instanceId": "work"},
    {"envNames": ["ANTHROPIC_API_KEY"]}, {"envNames": ["OPENAI_API_KEY", "CODEX_HOME"], "driver": "codex", "instanceId": "codex"},
    {"homePath": "C:/accounts/work"}, {"phase": "turn.steer"}, {"phase": "model.switch"}, {"phase": "text.generate", "messageCreatedBy": None},
    {"threadCreatedBy": "agent", "messageCreatedBy": "agent", "subagent": True},          # 기본 에이전트에는 위임 규칙이 없다
    # 포크가 싣는 스레드 없는 글 생성(커밋 · 브랜치 · PR 문구) - 스레드 · run · attempt · 런타임 모드 · 만든 쪽 칸이 모두 null 이다(계약 4.3)
    {"phase": "text.generate", "threadId": None, "runId": None, "attemptId": None, "runtimeMode": None, "threadCreatedBy": None,
     "threadCreationSource": None, "messageCreatedBy": None, "messageCreationSource": None},
])
def test_every_cli_turn_is_subscription_and_allowed_whatever_the_driver_and_env(root, changes):
    got = _decide(**changes)
    assert got["decision"] == "allow" and got["billingClass"] == "subscription" and got["reason"] is None
    assert re.fullmatch(r"adm_[0-9a-f]{24}", got["ticket"])


@pytest.mark.parametrize("phase", spend_chat_engine.PHASES)
def test_every_api_call_is_metered_and_refused_as_unbounded(root, phase):
    got = _decide(phase=phase, transport="api")
    assert (got["decision"], got["ticket"], got["billingClass"], got["reason"]["code"]) == ("refuse", None, "metered", "metered_api_unbounded")
    assert got["reason"]["hint"]


def test_a_specialized_instance_without_its_agent_is_refused(root):
    got = _decide(instanceId="nabla-reviewer")
    assert got["decision"] == "refuse" and got["reason"]["code"] == "unknown_agent"


def test_a_closed_door_refuses_every_entrance(root):
    got = spend_chat_engine.decide(spend_chat_engine.admission_request(BASE), door_open=False)
    assert got["decision"] == "refuse" and got["reason"]["code"] == "door_unavailable"


@pytest.fixture
def agents(root):
    custom("reviewer", engine={"submodel": "claude-sonnet-5-5"})
    enable("reviewer", ceiling="edits")
    custom("helper")
    enable("helper", delegatable=True)
    custom("off")
    custom("sealed", harness_mode="isolated")
    enable("sealed")
    return root


def _agent(aid="reviewer", **changes):
    return _decide(**{"agentId": aid, "instanceId": chat_engine.instance_id(aid), "runtimeMode": "auto-accept-edits", **changes})


@pytest.mark.parametrize("changes,code", [
    ({}, None),
    ({"threadCreatedBy": "agent"}, "not_delegatable"),
    ({"messageCreatedBy": "agent"}, "not_delegatable"),
    ({"messageCreatedBy": "system"}, "not_delegatable"),
    ({"subagent": True}, "not_delegatable"),
    ({"threadCreatedBy": None}, "not_delegatable"),                                          # 모르면 사람이 아니다(닫힌 쪽)
    ({"messageCreatedBy": None}, "not_delegatable"),                                         # 한쪽만 null 인 짝
    ({"phase": "text.generate", "messageCreatedBy": None, "messageCreationSource": None}, None),   # 글 생성은 메시지가 없을 수 있다
    ({"runtimeMode": "full-access"}, "runtime_mode_above_ceiling"),
    ({"runtimeMode": "approval-required"}, None),
    # 런타임 모드를 싣지 않은 턴 입구는 엔진이 쓸 수 있는 가장 넓은 모드(full-access)로 잰다(D657) - 상한을 건너뛰는 길이 없다
    ({"runtimeMode": None}, "runtime_mode_above_ceiling"),
    ({"runtimeMode": None, "phase": "turn.steer"}, "runtime_mode_above_ceiling"),
    ({"runtimeMode": None, "phase": "model.switch", "messageCreatedBy": None, "messageCreationSource": None}, "runtime_mode_above_ceiling"),
    ({"runtimeMode": None, "phase": "text.generate", "messageCreatedBy": None, "messageCreationSource": None}, None),   # 글 생성은 도구를 돌리지 않는다
    ({"model": "claude-opus-5-5"}, "model_not_allowed"),
    ({"model": "claude-opus-5-5", "phase": "model.switch"}, "model_not_allowed"),
    ({"model": "claude-haiku-5-5", "phase": "text.generate"}, None),                        # 제목 · 커밋 문구는 다른 모델로 지을 수 있다
    ({"driver": "codex"}, "unknown_agent"),
    ({"instanceId": "nabla-helper"}, "unknown_agent"),
])
def test_the_specialized_agent_admission_table(agents, changes, code):
    got = _agent(**changes)
    if code is None:
        assert got["decision"] == "allow" and got["billingClass"] == "subscription", got
    else:
        assert got["decision"] == "refuse" and got["reason"]["code"] == code, got


def test_a_turn_without_a_runtime_mode_passes_only_an_agent_whose_ceiling_is_full_access_or_none(agents):
    """null 은 full-access 로 읽는다 - 상한이 full 인 에이전트 · 상한이 없는 에이전트만 지난다. 거절의 문장은 모드를 말하지 않은 턴이라는 것을 말한다."""
    custom("builder")
    enable("builder", ceiling="full")
    assert _agent("builder", runtimeMode=None)["decision"] == "allow"
    assert _agent("helper", runtimeMode=None, model=None)["decision"] == "allow"                  # 상한이 없다
    refused = _agent(runtimeMode=None)
    assert refused["reason"]["code"] == "runtime_mode_above_ceiling"
    assert refused["reason"]["message"] == ("Reviewer may run with at most auto-accept-edits access, and this chat did not say which access it uses, "
                                            "so Nabla reads it as full-access.")


def test_a_delegatable_agent_may_be_started_by_another_agent(agents):
    got = _agent("helper", threadCreatedBy="agent", messageCreatedBy="agent", subagent=True, model=None, runtimeMode="full-access")
    assert got["decision"] == "allow"


# D649 4 의 판정표(`spend_chat_engine` 머리의 표와 같은 줄) - 값은 포크가 싣는 T3 의 낱말 그대로다(`createdBy` · `creationSource`).
#   (입구, 스레드 (createdBy, creationSource), 메시지 (createdBy, creationSource), subagent, 위임 스위치가 꺼진 에이전트에 허용?)
DELEGATION_TABLE = [
    ("turn.start", ("user", "web"), ("user", "web"), False, True),               # 사람이 composer 에 쓴 메시지 · 사람이 만든 예약 작업의 배달
    ("turn.start", ("user", "mobile"), ("user", "mobile"), False, True),         # 모바일 앱
    ("turn.steer", ("user", "web"), ("user", "web"), False, True),               # 진행 중 지시
    ("turn.start", ("user", "web"), ("user", "server"), False, True),            # 에이전트의 질문에 한 사람의 답 · 승인 의견
    ("turn.start", ("user", "web"), ("agent", "server"), False, True),           # 재시작 · 충돌 뒤 이어가기, 사용 한도 뒤 재개, 유휴 압축, 알림
    ("turn.steer", ("user", "web"), ("agent", "server"), False, True),
    ("turn.start", ("user", "web"), ("agent", "provider"), False, True),         # provider 가 제 배경 작업 뒤에 스스로 깨운 것
    ("turn.start", ("user", "web"), ("system", "server"), False, True),          # 엔진 자신의 알림
    ("model.switch", ("user", "web"), (None, None), False, True),                # 세션 안 모델 전환 - 메시지가 없다
    ("text.generate", (None, None), (None, None), False, True),                  # 스레드 없는 글 생성(커밋 · 브랜치 · PR 문구)
    ("text.generate", ("user", "web"), (None, None), False, True),
    ("turn.start", ("user", "web"), ("agent", "mcp"), False, False),             # 다른 에이전트의 engine_thread_send
    ("turn.steer", ("user", "web"), ("agent", "mcp"), False, False),
    ("turn.start", ("user", "web"), ("user", "mcp"), False, False),              # 출처가 mcp 면 쓴 쪽과 무관하다
    ("turn.start", ("agent", "mcp"), ("agent", "mcp"), False, False),            # delegate_task · create_threads · engine_thread_launch · 에이전트의 예약 작업
    ("turn.start", ("agent", "mcp"), ("agent", "server"), False, False),         # 다른 에이전트가 만든 스레드는 이어가기도 거절
    ("model.switch", ("agent", "mcp"), (None, None), False, False),
    ("text.generate", ("agent", "mcp"), (None, None), False, False),
    ("turn.start", ("agent", "provider"), ("agent", "provider"), True, False),   # provider 의 하위 에이전트
    ("turn.start", ("user", "web"), ("user", "web"), True, False),               # 하위 에이전트 표지(연결된 환경이 맡긴 일 포함)
    # 엔진이 지은 스레드(첫 실행의 빈 스레드 · 가져온 세션 - 포크가 (system, server) 로 싣는다, D657 · 설계 §12 의 10): 사람이 쓴 메시지만 사람의 차례다
    ("turn.start", ("system", "server"), ("user", "web"), False, True),
    ("turn.start", ("system", "server"), ("user", "mobile"), False, True),
    ("turn.steer", ("system", "server"), ("user", "web"), False, True),
    ("turn.start", ("system", "server"), ("user", "server"), False, True),       # 에이전트의 질문에 한 사람의 답
    ("model.switch", ("system", "server"), (None, None), False, True),           # 메시지가 없는 입구는 사람의 스레드와 같다
    ("text.generate", ("system", "server"), (None, None), False, True),
    ("turn.start", ("system", "server"), ("agent", "mcp"), False, False),        # 다른 에이전트가 MCP 도구로 넣은 메시지
    ("turn.start", ("system", "server"), ("user", "mcp"), False, False),
    ("turn.start", ("system", "server"), ("agent", "server"), False, False),     # 에이전트 쪽 출처 - 엔진이 지은 스레드에서는 이어가기도 사람의 것으로 읽지 않는다
    ("turn.start", ("system", "server"), ("agent", "provider"), False, False),
    ("turn.start", ("system", "server"), ("system", "server"), False, False),
    ("turn.start", ("system", "server"), ("user", "web"), True, False),          # 하위 에이전트는 그대로 거절
    ("turn.start", (None, None), ("user", "web"), False, False),                 # 스레드가 있는 입구인데 만든 쪽이 없다
    ("turn.start", ("user", "web"), (None, None), False, False),                 # 턴 시작 · 진행 중 지시는 늘 메시지가 있다
    ("turn.steer", ("user", "web"), (None, None), False, False),
    ("turn.start", ("user", "web"), ("agent", "web"), False, False),             # 표에 없는 짝
    ("turn.start", ("user", "web"), ("user", None), False, False),               # 한쪽만 null
    ("turn.start", ("user", "web"), ("robot", "server"), False, False),          # 모르는 낱말
    ("turn.start", ("user", "web"), ("agent", "relay"), False, False),
]


def _entrance(phase, thread, message, subagent) -> dict:
    """포크가 그 입구에서 싣는 칸 - 스레드 없는 글 생성은 스레드 · run · attempt · 런타임 모드도 null 이다."""
    body = {"phase": phase, "threadCreatedBy": thread[0], "threadCreationSource": thread[1], "messageCreatedBy": message[0],
            "messageCreationSource": message[1], "subagent": subagent}
    if phase == "text.generate" and thread == (None, None):
        body.update(threadId=None, runId=None, attemptId=None, runtimeMode=None)
    return body


@pytest.mark.parametrize("phase,thread,message,subagent,allowed", DELEGATION_TABLE)
def test_the_delegation_table_of_an_agent_that_others_may_not_use(agents, phase, thread, message, subagent, allowed):
    got = _agent(**_entrance(phase, thread, message, subagent))
    if allowed:
        assert got["decision"] == "allow" and got["billingClass"] == "subscription", got
    else:
        assert got["decision"] == "refuse" and got["reason"]["code"] == "not_delegatable", got
        assert "Allow delegation" in got["reason"]["hint"]


@pytest.mark.parametrize("phase,thread,message,subagent,allowed", DELEGATION_TABLE)
def test_the_delegation_table_never_refuses_a_delegatable_or_basic_agent(agents, phase, thread, message, subagent, allowed):
    entrance = _entrance(phase, thread, message, subagent)
    assert _agent("helper", model=None, **entrance)["decision"] == "allow"
    assert _decide(**entrance)["decision"] == "allow"


@pytest.mark.parametrize("phase", ["turn.start", "turn.steer", "model.switch"])
def test_only_text_generation_may_come_without_a_thread(root, phase):
    for missing in ({"threadId": None}, {"threadId": None, "runId": None, "attemptId": None, "runtimeMode": None}):
        with pytest.raises(EngineError) as refused:
            spend_chat_engine.admission_request({**BASE, "phase": phase, **missing})
        assert refused.value.status == 400 and refused.value.message == "threadId must be the engine thread id"


def test_text_generation_without_a_thread_is_read_as_null_and_a_given_thread_keeps_its_shape(root):
    req = spend_chat_engine.admission_request({**BASE, "phase": "text.generate", "threadId": None, "runId": None, "attemptId": None,
                                               "runtimeMode": None})
    assert (req["threadId"], req["runId"], req["attemptId"], req["runtimeMode"]) == (None, None, None, None)
    with pytest.raises(EngineError) as refused:
        spend_chat_engine.admission_request({**BASE, "phase": "text.generate", "threadId": "../x"})
    assert refused.value.status == 400


# 포크가 실제로 싣는 id(M1 에서 본 꼴) - 사람이 만든 스레드는 UUID, 엔진이 지은 스레드(첫 실행의 빈 스레드)는 `thread:project:<id>:<id>`, run 은
# `run:thread:<스레드>:ordinal:<n>`, attempt 는 그 run 을 퍼센트 부호화해 품는다
USER_THREAD = "645a16f7-8041-4811-a71a-737bc359317d"
SYSTEM_THREAD = "thread:project:7630ab1d-3de6-41c4-843f-3d2a1518532e:b56a03a8-e5ad-438f-9467-e175291a73d8"


def engine_run(thread: str) -> tuple[str, str]:
    run = f"run:thread:{thread}:ordinal:1"
    return run, "run-attempt:run:" + run.replace(":", "%3A") + ":attempt:1"


@pytest.mark.parametrize("thread", [USER_THREAD, SYSTEM_THREAD])
def test_the_engines_own_thread_run_and_attempt_ids_are_accepted(root, thread):
    run, attempt = engine_run(thread)
    req = spend_chat_engine.admission_request({**BASE, "threadId": thread, "runId": run, "attemptId": attempt, "parentThreadId": thread})
    assert (req["threadId"], req["runId"], req["attemptId"], req["parentThreadId"]) == (thread, run, attempt, thread)
    assert _decide(threadId=thread, runId=run, attemptId=attempt)["decision"] == "allow"


@pytest.mark.parametrize("changes", [
    {"runId": "run:thread:a b:ordinal:1"}, {"runId": "run/../x"}, {"attemptId": "attempt\\1"}, {"runId": ":run"}, {"attemptId": "a" * 513},
    {"threadId": "t" * 154}, {"threadId": "thread:x/y"}, {"parentThreadId": "../x"},
])
def test_engine_ids_with_spaces_slashes_or_too_long_are_a_400(root, changes):
    with pytest.raises(EngineError) as refused:
        spend_chat_engine.admission_request({**BASE, **changes})
    assert refused.value.status == 400 and refused.value.code == "invalid_request"


def test_the_longest_engine_thread_id_still_fits_the_memory_task_key(root):
    from backend.memory import models as memory_models

    longest = "t" * 153
    assert chat_engine._THREAD_RE.fullmatch(longest)
    key = chat_engine.thread_task(longest)
    assert memory_models.valid_task_id(key) and len(key) == memory_models.SESSION_MAX
    assert memory_models.valid_task_id(chat_engine.thread_task(SYSTEM_THREAD))


@pytest.mark.parametrize("aid,code", [("off", "disabled"), ("sealed", "isolated_harness"), ("nobody", "unknown_agent")])
def test_disabled_isolated_and_unknown_agents_are_refused(agents, aid, code):
    got = _decide(agentId=aid, instanceId=chat_engine.instance_id(aid))
    assert got["decision"] == "refuse" and got["reason"]["code"] == code


@pytest.mark.parametrize("changes", [{"phase": "turn.begin"}, {"transport": "http"}, {"threadId": None}, {"instanceId": ""},
                                     {"driver": None}, {"subagent": "no"}, {"envNames": "ANTHROPIC_API_KEY"},
                                     {"runtimeMode": "root"}, {"threadCreatedBy": "User Name"}])
def test_a_malformed_admission_request_is_a_400(root, changes):
    with pytest.raises(EngineError) as refused:
        spend_chat_engine.admission_request({**BASE, **changes})
    assert refused.value.status == 400


def test_env_values_are_refused_without_being_repeated(root):
    leaked = "OPENAI_API_KEY=" + fake_openai_key()
    with pytest.raises(EngineError) as refused:
        spend_chat_engine.admission_request({**BASE, "envNames": [leaked]})
    assert fake_openai_key() not in json.dumps(refused.value.body()) and refused.value.message == "envNames must list environment variable names only"


# ── 기억 · Inbox 의 호출자(4.4) ──────────────────────────────────────────────
@pytest.fixture
def callers(root):
    custom("reviewer")
    enable("reviewer")
    custom("planner")
    enable("planner", ceiling="plan")
    custom("off")
    return root


@pytest.mark.parametrize("body,who", [
    ({"agentId": "basic:claudeAgent"}, "basic:claudeAgent"),                             # 포크의 `nabla_*` 도구가 기본 instance 에서 싣는 꼴(계약 4.4)
    ({"agentId": "basic:work-2"}, "basic:work-2"),
    ({"agentId": "basic:claudeAgent", "instanceId": "claudeAgent"}, "basic:claudeAgent"),
    ({"agentId": None, "instanceId": "codex"}, "basic:codex"),                           # 옛 꼴 - agentId 없이 instance
    ({"agentId": "", "instanceId": "codex"}, "basic:codex"),
    ({}, "basic:unknown"),                                                               # 아무것도 싣지 않았을 때만
    ({"agentId": None}, "basic:unknown"),
    ({"agentId": "basic:reviewer"}, "basic:reviewer"),                                   # 이름이 Nabla 에이전트 id 와 같은 기본 instance 는 그 에이전트가 아니다
    ({"agentId": "reviewer"}, "reviewer"),
    ({"agentId": "reviewer", "instanceId": "nabla-reviewer"}, "reviewer"),
])
def test_the_memory_caller_is_the_agent_id_or_the_basic_instance(callers, body, who):
    caller = chat_engine.memory_caller(CONN, {"threadId": "t-1", **body})
    assert (caller.agent_id, caller.session_id, caller.read_only) == (who, "engine:t-1", False)


@pytest.mark.parametrize("body,status,code", [
    ({"agentId": "basic:nabla-reviewer"}, 403, "unknown_agent"),                         # 특화 에이전트의 instance 는 basic: 을 내세우지 못한다
    ({"agentId": "basic:nabla-anything"}, 403, "unknown_agent"),
    ({"agentId": None, "instanceId": "nabla-reviewer"}, 403, "unknown_agent"),
    ({"agentId": "basic:claudeAgent", "instanceId": "nabla-reviewer"}, 403, "unknown_agent"),
    ({"agentId": "basic:claudeAgent", "instanceId": "codex"}, 403, "unknown_agent"),      # 호출자가 말한 instance 가 아니다
    ({"agentId": "reviewer", "instanceId": "claudeAgent"}, 403, "unknown_agent"),         # 기본 instance 가 Nabla 에이전트를 내세운다
    ({"agentId": "reviewer", "instanceId": "nabla-planner"}, 403, "unknown_agent"),
    ({"agentId": "nobody"}, 403, "unknown_agent"),
    ({"agentId": "off"}, 403, "disabled"),
    ({"agentId": "basic:"}, 400, "invalid_request"),
    ({"agentId": "basic:../x"}, 400, "invalid_request"),
    ({"agentId": "basic:1abc"}, 400, "invalid_request"),                                  # instance id 는 글자로 시작한다
    ({"agentId": "basic:a" + "b" * 64}, 400, "invalid_request"),                          # 64자까지
    ({"agentId": 7}, 400, "invalid_request"),
    ({"agentId": None, "instanceId": "../x"}, 400, "invalid_request"),
])
def test_a_caller_that_is_not_what_it_claims_is_refused(callers, body, status, code):
    with pytest.raises(EngineError) as refused:
        chat_engine.memory_caller(CONN, {"threadId": "t-1", **body})
    assert (refused.value.status, refused.value.code) == (status, code)


def test_a_read_only_agent_cannot_escape_its_ceiling_as_a_basic_caller(callers):
    assert chat_engine.memory_caller(CONN, {"threadId": "t-1", "agentId": "planner"}).read_only is True
    with pytest.raises(EngineError) as refused:
        chat_engine.memory_caller(CONN, {"threadId": "t-1", "agentId": "basic:" + chat_engine.instance_id("planner")})
    assert refused.value.status == 403


def _audit_rows(root, kind):
    assert audit.flush(timeout=10)
    out = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("kind") == kind:
                out.append(row)
    return out


def test_every_decision_is_audited_with_its_thread_run_instance_agent_phase_and_decision(agents):
    allowed = spend_chat_engine.admit(CONN, {**BASE, "agentId": "reviewer", "instanceId": "nabla-reviewer", "runtimeMode": "auto-accept-edits",
                                       "homePath": "C:/accounts/work", "envNames": ["ANTHROPIC_API_KEY"]})
    refused = spend_chat_engine.admit(CONN, {**BASE, "transport": "api", "threadId": "t-2"})
    assert allowed["decision"] == "allow" and refused["decision"] == "refuse"
    found = _audit_rows(agents, chat_engine.ENGINE_ADMISSION)
    assert len(found) == 2
    first, second = (json.loads(row["detail"]) for row in found)
    assert {k: first[k] for k in ("threadId", "runId", "attemptId", "instanceId", "agentId", "phase", "decision", "billingClass")} == {
        "threadId": "t-1", "runId": "r-1", "attemptId": "a-1", "instanceId": "nabla-reviewer", "agentId": "reviewer", "phase": "turn.start",
        "decision": "allow", "billingClass": "subscription"}
    assert first["ticket"] == allowed["ticket"] and found[0]["decision"] == "allow" and found[0]["agent"] == "reviewer"
    assert (second["threadId"], second["decision"], second["code"], second["billingClass"]) == ("t-2", "refuse", "metered_api_unbounded", "metered")
    assert found[0]["connection"] == chat_engine.CONNECTION_ID
    raw = json.dumps(found)
    assert "ANTHROPIC_API_KEY" not in raw and "accounts/work" not in raw                     # 환경 변수 이름 · 계정 폴더는 원장에 없다


def test_admission_rows_are_quiet_in_the_default_activity(root):
    from backend import tracking_kinds

    assert not tracking_kinds.activity_visible(chat_engine.ENGINE_ADMISSION) and not tracking_kinds.activity_visible(chat_engine.ENGINE_CALL)
    assert tracking_kinds.ENGINE_CALL == chat_engine.ENGINE_CALL and tracking_kinds.ENGINE_ADMISSION == chat_engine.ENGINE_ADMISSION


def test_the_engines_own_repeated_list_reads_are_gathered_into_one_row_until_something_changes(root, monkeypatch):
    def call(*args, **kwargs):
        chat_engine.audit_call(chat_engine.CONNECTION_ID, *args, **kwargs)

    def seen(route="agents"):
        return [(d["status"], d.get("repeats"), d.get("threadId")) for d in (json.loads(row["detail"]) for row in _audit_rows(root, chat_engine.ENGINE_CALL))
                if d["route"] == route]

    for _ in range(5):
        call("agents", 200)
    assert seen() == [(200, None, None)]
    call("engines", 200)                                                            # 길마다 따로 센다
    chat_engine.audit_call("another-engine", "agents", 200)                         # 연결마다 따로 센다
    assert seen("engines") == [(200, None, None)] and len(seen()) == 2
    for _ in range(2):
        call("agents", 401, code="unauthorized")                                    # 실패는 부를 때마다 남는다
    call("agents", 200)                                                             # 실패 뒤 첫 성공도 남는다
    call("agents", 200)
    assert seen()[2:] == [(401, 4, None), (401, None, None), (200, None, None)]
    call("agents", 200, thread="t-1")                                               # 대화가 붙은 읽기와 그 밖의 길은 모으지 않는다
    call("agents", 200, thread="t-1")
    assert seen()[5:] == [(200, None, "t-1")] * 2
    for _ in range(3):
        call("memory.search", 200)
    assert len(seen("memory.search")) == 3
    monkeypatch.setattr(chat_engine, "POLL_ROW_EVERY", 0.0)                          # 한 시간이 지났다
    call("agents", 200)
    assert seen()[-1] == (200, 1, None)


# ── Nabla 가 만든 스레드(D651 3단계 - 설계 §5.2) ───────────────────────────────
# 엔진 스레드 API 로 Nabla 가 만든 스레드는 Nabla 의 기록(`inbox/engine-threads/`)이 판정표의 스레드 줄을 대신한다. 엔진이 싣는 출처 낱말은 줄을 고르는 데만 쓰고
# 허락의 근거가 되지 않는다 - Nabla 가 보낸 걸음은 메시지 id 로, 이어가기 · 메시지 없는 입구는 호출자의 허락(Task 가 아직 승인돼 돌고 연결이 살아 있나)으로 잰다.
# `DELEGATION_TABLE` 의 Nabla 스레드 판이다(기록이 없는 스레드는 위의 표 그대로다).
#   (호출자, Task 상태, 메시지 (createdBy, creationSource), Nabla 의 걸음인가, 입구, 위임 스위치가 꺼진 에이전트의 판정 - 허용이면 None, 거절이면 그 낱말)
NABLA_THREAD_TABLE = [
    ("task", "running", ("system", "server"), True, "turn.start", None),            # Nabla 가 보낸 걸음 - 사람이 승인한 일이라 위임 스위치를 보지 않는다
    ("task", "running", ("system", "server"), True, "turn.steer", None),
    ("task", "starting", ("system", "server"), True, "turn.start", None),           # 시작 승인 길이 엔진을 부르는 동안 낸 그 Task 자신의 걸음
    ("task", "requested", ("system", "server"), True, "turn.start", "nabla_caller_closed"),  # 시작이 결과를 모른 채 끝난 뒤 늦게 온 그 걸음의 차례
    ("task", "stopped", ("system", "server"), True, "turn.start", "nabla_caller_closed"),
    ("task", "completed", ("system", "server"), True, "turn.start", "nabla_caller_closed"),
    ("task", "stopped", ("user", "web"), False, "turn.start", None),                # 사람이 그 스레드에 끼어든 말 - 허락을 재지 않는다
    ("task", "running", ("user", "server"), False, "turn.start", None),             # 에이전트의 질문에 한 답 - 도는 Task 면 허용
    ("task", "stopped", ("user", "server"), False, "turn.start", "nabla_caller_closed"),   # 그 짝은 다른 에이전트의 MCP 답도 싣는다 - 닫힌 Task 면 거절
    ("task", "running", ("agent", "server"), False, "turn.start", None),            # 엔진의 이어가기 - 호출자 허락이 서면 허용
    ("task", "running", ("agent", "provider"), False, "turn.start", None),
    ("task", "running", ("system", "server"), False, "turn.start", None),           # 엔진 자신의 알림(Nabla 의 걸음이 아닌 같은 도장)
    ("task", "stopped", ("agent", "server"), False, "turn.start", "nabla_caller_closed"),
    ("task", "requested", ("agent", "server"), False, "turn.start", "nabla_caller_closed"),
    ("task", "running", (None, None), False, "model.switch", None),                 # 메시지 없는 입구 - 호출자 허락이 서면 허용
    ("task", "running", (None, None), False, "text.generate", None),
    ("task", "stopped", (None, None), False, "model.switch", "nabla_caller_closed"),
    ("task", "running", ("agent", "mcp"), False, "turn.start", "nabla_thread_reserved"),   # 다른 에이전트가 MCP 로 넣은 말 - Task 스레드는 거절
    ("task", "running", ("user", "mcp"), False, "turn.start", "nabla_thread_reserved"),
    ("task", "running", ("agent", "mcp"), True, "turn.start", "unknown_sender"),    # Nabla 의 메시지 id 인데 MCP 도장 - 앞뒤가 맞지 않으면 닫는다
    ("task", "running", ("agent", "web"), False, "turn.start", "unknown_sender"),   # 표에 없는 짝
    ("task", "running", ("user", None), False, "turn.start", "unknown_sender"),     # 한쪽만 null
    ("task", "running", (None, None), False, "turn.start", "unknown_sender"),       # 턴 시작은 늘 메시지가 있다
    ("tui", None, ("user", "server"), True, "turn.start", None),                    # TUI 의 걸음 - 주인의 대화는 늘 선다
    ("tui", None, ("agent", "server"), False, "turn.start", None),
    ("tui", None, (None, None), False, "model.switch", None),
    ("tui", None, ("agent", "mcp"), False, "turn.start", "not_delegatable"),        # TUI 스레드의 MCP 는 지금 판정표 그대로(웹에서 만든 주인의 스레드와 같다)
    ("tui", None, ("robot", "server"), False, "turn.start", "unknown_sender"),
]


@pytest.fixture
def nabla_world(agents):
    from _engine_fake import task_connection

    task_connection(agents, agents=("reviewer", "claude"))
    return agents


def _nabla_thread(world, caller: str, status, *, agent: str = "reviewer") -> tuple[dict, dict]:
    """(기록, Task) - TUI 기록은 Task 가 없다(빈 dict). `starting` 은 시작 승인 길이 엔진을 부르는 동안의 `requested` Task 다(`engine_start` 표지)."""
    from _engine_fake import delegated_task, engine_runner, write_record

    if caller == "tui":
        return write_record(caller_kind="tui", sender="person"), {}
    task = delegated_task(world, agent=agent, status="requested" if status == "starting" else status, runner=engine_runner(agent))
    if status == "starting":
        from backend import task_threads, tasks

        marker = task_threads.begin_start()                                     # 이 프로세스의 살아 있는 시도(무작위 id - 내리지 않아도 다른 시험에 닿지 않는다)
        task =tasks._patch(task["id"], lambda cur: cur.update(engine_start=marker))
    return write_record(caller_kind="task", caller_key=task["id"], sender="nabla"), task


def _thread_entrance(record: dict, phase: str, message, own_step: bool, *, agent: str = "reviewer") -> dict:
    body = {"phase": phase, "threadId": record["thread_id"], "threadCreatedBy": "system", "threadCreationSource": "server",
            "messageCreatedBy": message[0], "messageCreationSource": message[1], "subagent": False,
            "messageId": record["dispatches"][0]["message_id"] if own_step else None}
    # 엔진은 턴 입구에 그 스레드의 instance · 모델 · 런타임 모드를 늘 싣는다(포크의 `NablaAdmission`) - Task 의 승인 카드가 보인 자리(`engine_runner`)와 같은 값이다
    if agent == "basic":
        return {**body, "agentId": None, "instanceId": "claudeAgent", "driver": "claudeAgent", "model": "claude-sonnet-5-5",
                "runtimeMode": "auto-accept-edits"}
    return {**body, "agentId": agent, "instanceId": chat_engine.instance_id(agent), "model": "claude-sonnet-5-5", "runtimeMode": "auto-accept-edits"}


@pytest.mark.parametrize("caller,status,message,own_step,phase,code", NABLA_THREAD_TABLE)
def test_the_nabla_thread_table_for_an_agent_that_others_may_not_use(nabla_world, caller, status, message, own_step, phase, code):
    record, _ = _nabla_thread(nabla_world, caller, status)
    got = _decide(**_thread_entrance(record, phase, message, own_step))
    if code is None:
        assert got["decision"] == "allow" and got["billingClass"] == "subscription", got
    else:
        assert got["decision"] == "refuse" and got["reason"]["code"] == code, got


@pytest.mark.parametrize("caller,status,message,own_step,phase,code", NABLA_THREAD_TABLE)
def test_the_nabla_thread_table_comes_first_for_a_basic_instance_too(nabla_world, caller, status, message, own_step, phase, code):
    """기본 instance 는 위임 규칙이 없지만 Nabla 의 스레드면 기록의 줄이 먼저 선다 - Task 스레드의 이어가기는 연결 철회 · Task 멈춤 뒤에 서지 않는다."""
    record, _ = _nabla_thread(nabla_world, caller, status, agent="claude")
    got = _decide(**_thread_entrance(record, phase, message, own_step, agent="basic"))
    expected = None if code == "not_delegatable" else code                      # TUI 의 MCP 는 판정표 그대로 - 기본 instance 는 허용이다
    assert (got["decision"], (got["reason"] or {}).get("code")) == (("allow", None) if expected is None else ("refuse", expected)), got


def test_a_basic_task_thread_carrying_on_is_refused_after_the_connection_is_revoked(nabla_world):
    from backend import tasks

    record, task = _nabla_thread(nabla_world, "task", "running", agent="claude")
    carry_on = _thread_entrance(record, "turn.start", ("agent", "server"), False, agent="basic")
    assert _decide(**carry_on)["decision"] == "allow"
    tasks.revoke_connection(task["connection"])
    refused = _decide(**carry_on)
    assert refused["decision"] == "refuse" and refused["reason"] == {"code": "nabla_caller_closed",
                                                                     "message": "The connection for this task was revoked."}


def test_an_answer_stamped_user_server_needs_a_live_task_but_a_person_typing_in_chat_does_not(nabla_world):
    """엔진은 질문의 답을 누가 했든 `(user, server)` 로 싣는다 - 사람의 답(Inbox · Chat)도, 다른 에이전트의 `engine_pending_request respond` 도. 그래서 Task 스레드의 그 짝은
    호출자 허락을 잰다: 연결이 철회된 Task 의 스레드에 들어온 `async-answer:` 차례는 거절이다. 사람이 Chat 에서 쓴 말(`(user, web)`)은 그대로 허락을 재지 않는다."""
    from backend import tasks

    record, task = _nabla_thread(nabla_world, "task", "running", agent="claude")
    answer = {**_thread_entrance(record, "turn.start", ("user", "server"), False, agent="basic"), "messageId": "async-answer:req-1"}
    typed = _thread_entrance(record, "turn.start", ("user", "web"), False, agent="basic")
    assert _decide(**answer)["decision"] == "allow" and _decide(**typed)["decision"] == "allow"
    tasks.revoke_connection(task["connection"])
    refused = _decide(**answer)
    assert refused["decision"] == "refuse" and refused["reason"]["code"] == "nabla_caller_closed"
    assert _decide(**typed)["decision"] == "allow"
    tui, _ = _nabla_thread(nabla_world, "tui", None)
    assert _decide(**_thread_entrance(tui, "turn.start", ("user", "server"), False, agent="basic"))["decision"] == "allow"


@pytest.mark.parametrize("changes,allowed", [
    ({}, True),
    ({"runtimeMode": "approval-required"}, True),                                       # 좁힌 모드는 지난다
    ({"model": "claude-opus-5-5"}, False),                                              # 승인 카드가 보이지 않은 모델
    ({"runtimeMode": "full-access"}, False),                                            # 더 넓은 모드
    ({"runtimeMode": None}, False),                                                     # 모드를 싣지 않은 턴은 가장 넓은 모드다
    ({"instanceId": "work"}, False),                                                    # 다른 계정의 instance
    ({"phase": "turn.steer", "model": "claude-opus-5-5"}, False),
    ({"phase": "model.switch", "messageCreatedBy": None, "messageCreationSource": None, "model": "claude-opus-5-5"}, False),
    ({"phase": "text.generate", "messageCreatedBy": None, "messageCreationSource": None, "model": "claude-haiku-5"}, True),   # 글 생성은 재지 않는다
    ({"messageCreatedBy": "user", "messageCreationSource": "web", "model": "claude-opus-5-5"}, True),   # 사람이 Chat 에서 고른 모델로 쓴 말
])
def test_a_task_threads_turns_run_only_where_its_approval_showed(nabla_world, changes, allowed):
    """Task 의 허락으로 지나는 차례(Nabla 의 걸음 · 이어가기 · 메시지 없는 입구)는 그 Task 의 승인 카드가 보인 담당 · instance · 모델 · 런타임 모드 안에서만 돈다(R2).
    사람이 Chat 에서 쓴 말은 허락을 재지 않으므로 그 사람이 고른 모델로 돈다."""
    record, _ = _nabla_thread(nabla_world, "task", "running", agent="claude")
    got = _decide(**{**_thread_entrance(record, "turn.start", ("agent", "server"), False, agent="basic"), **changes})
    if allowed:
        assert got["decision"] == "allow", got
    else:
        assert got["decision"] == "refuse" and got["reason"]["code"] == "nabla_caller_closed", got


def test_a_task_whose_approval_named_no_model_runs_no_turn_on_its_grant(nabla_world):
    """승인 카드가 모델을 보이지 않은 Task(이 고침 전에 모델 없이 엔진 자리로 정한 것 - `engine_runner(model=None)`)의 허락으로는 어떤 모델의 턴도 지나지 않는다
    (R2 P1-2 - 모델이 비면 아무것도 모델을 묶지 않아 Chat 에서 바꾼 모델로 돌았다). 사람이 Chat 에서 쓴 말은 허락을 재지 않으므로 그대로 돈다."""
    from _engine_fake import delegated_task, engine_runner, write_record
    from backend import task_threads

    task = delegated_task(nabla_world, agent="claude", runner=engine_runner("claude", model=None))
    record = write_record(caller_kind="task", caller_key=task["id"], sender="nabla")
    carry_on = _thread_entrance(record, "turn.start", ("agent", "server"), False, agent="basic")
    for model in ("claude-sonnet-5-5", "claude-opus-5-5"):
        got = _decide(**{**carry_on, "model": model})
        assert got["decision"] == "refuse" and got["reason"] == {"code": "nabla_caller_closed", "message": task_threads.TURN_OUTSIDE}, got
    assert _decide(**{**carry_on, "messageCreatedBy": "user", "messageCreationSource": "web"})["decision"] == "allow"


def test_a_specialized_task_threads_turn_on_another_agent_is_refused(nabla_world):
    record, _ = _nabla_thread(nabla_world, "task", "running")
    entrance = _thread_entrance(record, "turn.start", ("system", "server"), True)
    assert _decide(**entrance)["decision"] == "allow"
    got = _decide(**{**entrance, "agentId": "helper", "instanceId": chat_engine.instance_id("helper")})
    assert got["decision"] == "refuse" and got["reason"]["code"] == "nabla_caller_closed"


@pytest.mark.parametrize("narrow", ["agent", "ceiling", "folder"])
def test_a_task_thread_stops_passing_when_its_connection_no_longer_allows_the_task(nabla_world, narrow):
    """연결의 지금 범위 밖이 된 Task 의 스레드 - 담당이 허락에서 빠졌거나 권한 상한이 낮아졌거나 폴더 뿌리가 다른 곳을 가리킨다(`tasks.recheck_connection`)."""
    from _engine_fake import TASK_CONN
    from backend import tasks

    record, _ = _nabla_thread(nabla_world, "task", "running", agent="claude")
    carry_on = _thread_entrance(record, "turn.start", ("agent", "server"), False, agent="basic")
    assert _decide(**carry_on)["decision"] == "allow"
    conn = tasks.get_connection(TASK_CONN)
    allow = dict(conn["allow"])
    if narrow == "agent":
        allow["agents"] = ["reviewer"]
    elif narrow == "ceiling":
        allow["max_permission"] = "plan"
    else:
        moved = nabla_world.parent / "elsewhere" / "work"
        (moved / "repo").mkdir(parents=True)
        allow["workspace_roots"] = [str(moved)]
    tasks.put_connection(TASK_CONN, {"kind": conn["kind"], "service": conn["service"], "allow": allow})
    refused = _decide(**carry_on)
    assert refused["decision"] == "refuse" and refused["reason"]["code"] == "nabla_caller_closed", refused
    with pytest.raises(tasks.TaskError) as why:
        tasks.recheck_connection(tasks.read_task(record["caller"]["key"]))
    assert refused["reason"]["message"] == str(why.value)


@pytest.mark.parametrize("reason", [
    "The connection for this task was revoked or removed, so it cannot start",
    "The workspace must be an existing git repository. Nabla never runs git init for you",
    "This team has a step that needs full permission",
])
def test_a_closed_task_thread_says_why_in_the_tasks_own_words(nabla_world, monkeypatch, reason):
    """대화가 왜 멈췄는지는 Task 가 거절한 그 문장이다 - 아는 문장만 골라 싣고 나머지를 뭉뚱그리지 않는다."""
    from backend import tasks

    record, _ = _nabla_thread(nabla_world, "task", "running", agent="claude")
    carry_on = _thread_entrance(record, "turn.start", ("agent", "server"), False, agent="basic")

    def closed(task):
        raise tasks.Conflict(reason)

    monkeypatch.setattr(tasks, "recheck_connection", closed)
    assert _decide(**carry_on)["reason"] == {"code": "nabla_caller_closed", "message": reason}


def test_a_subagent_thread_of_a_task_thread_follows_its_tasks_grant_at_every_depth(nabla_world):
    """Task 스레드의 에이전트가 `delegate_task` 로 낸 자식 · provider 의 하위 에이전트 스레드(`subagent` · `parentThreadId` = 그 Task 스레드)는 Nabla 의 기록에 없다 -
    그 차례는 그 일을 낸 Task 의 허락이 서야 지난다(연결 철회 · Stop 뒤에 위임한 일이 계속 모델을 부르지 않게). 문이 처음 본 자식마다 혈통을 적으므로 손주 · 그 아래
    (부모가 기록에 없는 자식)도 같은 Task 로 잰다. 사람이 Chat 에서 가른 스레드(하위 에이전트가 아니다)는 재지 않는다."""
    from backend import engine_threads, tasks

    record, task = _nabla_thread(nabla_world, "task", "running", agent="claude")
    child = {"threadId": engine_threads.new_id(), "parentThreadId": record["thread_id"], "subagent": True, "threadCreatedBy": "agent",
             "threadCreationSource": "server", "messageCreatedBy": "agent", "messageCreationSource": "server", "runtimeMode": "approval-required"}
    fork = {**child, "threadId": engine_threads.new_id(), "subagent": False, "threadCreatedBy": "user", "threadCreationSource": "web",
            "messageCreatedBy": "agent", "messageCreationSource": "server"}
    grandchild = {**child, "threadId": engine_threads.new_id(), "parentThreadId": child["threadId"]}
    great = {**child, "threadId": engine_threads.new_id(), "parentThreadId": grandchild["threadId"]}
    assert [_decide(**row)["decision"] for row in (child, grandchild, great, fork)] == ["allow"] * 4    # 위임한 일이 몇 대를 내려가도 돈다
    tasks.revoke_connection(task["connection"])
    revoked = {"code": "nabla_caller_closed", "message": "The connection for this task was revoked."}
    for row in (child, grandchild, great):
        refused = _decide(**row)
        assert refused["decision"] == "refuse" and refused["reason"] == revoked, row
    assert _decide(**{**great, "parentThreadId": None})["reason"] == revoked             # 그 스레드의 혈통은 부모를 싣지 않은 입구에도 선다
    assert _decide(**{**grandchild, "phase": "model.switch", "messageCreatedBy": None, "messageCreationSource": None})["decision"] == "refuse"
    assert _decide(**fork)["decision"] == "allow"                                       # 사람이 가른 스레드는 그 사람의 것이다
    tui, _ = _nabla_thread(nabla_world, "tui", None)
    tui_child = {**child, "threadId": engine_threads.new_id(), "parentThreadId": tui["thread_id"]}
    assert _decide(**tui_child)["decision"] == "allow" and _decide(**{**tui_child, "threadId": engine_threads.new_id(),
                                                                       "parentThreadId": tui_child["threadId"]})["decision"] == "allow"


@pytest.mark.parametrize("changes,allowed", [
    ({}, True),                                                                         # 승인 카드의 모드 그대로
    ({"model": "claude-opus-5-5", "instanceId": "codex", "driver": "codex"}, True),     # 하위 에이전트는 제 모델 · provider 로 돌 수 있다
    ({"runtimeMode": "auto-accept-edits"}, False),                                      # 승인한 읽기 전용보다 넓은 모드
    ({"runtimeMode": "full-access", "model": "claude-opus-5-5"}, False),
    ({"runtimeMode": None}, False),                                                     # 모드를 싣지 않은 턴은 가장 넓은 모드다(D657)
    ({"phase": "turn.steer", "runtimeMode": "full-access"}, False),
    ({"phase": "model.switch", "messageCreatedBy": None, "messageCreationSource": None, "runtimeMode": "full-access"}, False),
    ({"phase": "text.generate", "messageCreatedBy": None, "messageCreationSource": None, "runtimeMode": None}, True),   # 글 생성은 도구를 돌리지 않는다
])
@pytest.mark.parametrize("depth", ["child", "grandchild"])
def test_delegated_work_of_a_task_runs_no_wider_than_the_tasks_approved_mode(nabla_world, changes, allowed, depth):
    """위임한 일(하위 에이전트 스레드, 몇 대를 내려가도)은 그 일을 낸 Task 의 승인 카드가 보인 런타임 모드 안에서만 돈다 - 읽기 전용(plan)으로 승인한 Task 의 자식이
    full-access 로 돌지 않게. 모델 · instance 는 재지 않는다(하위 에이전트는 다른 모델 · provider 를 쓸 수 있다)."""
    from _engine_fake import delegated_task, engine_runner, write_record
    from backend import engine_threads, task_threads

    task = delegated_task(nabla_world, agent="claude", permission="plan", runner=engine_runner("claude", permission="plan"))
    record = write_record(caller_kind="task", caller_key=task["id"], sender="nabla")
    child = {"threadId": engine_threads.new_id(), "parentThreadId": record["thread_id"], "subagent": True, "threadCreatedBy": "agent",
             "threadCreationSource": "server", "messageCreatedBy": "agent", "messageCreationSource": "server",
             "model": "claude-sonnet-5-5", "runtimeMode": "approval-required"}
    row = child
    if depth == "grandchild":
        assert _decide(**child)["decision"] == "allow"
        row = {**child, "threadId": engine_threads.new_id(), "parentThreadId": child["threadId"]}
    got = _decide(**{**row, **changes})
    if allowed:
        assert got["decision"] == "allow", got
    else:
        assert got["decision"] == "refuse" and got["reason"]["code"] == "nabla_caller_closed", got
        assert got["reason"]["message"] == task_threads.DELEGATED_OUTSIDE


def test_a_subagent_thread_of_a_stopped_task_is_refused_two_generations_down(nabla_world):
    from backend import engine_threads, tasks

    record, task = _nabla_thread(nabla_world, "task", "running", agent="claude")
    child = {"threadId": engine_threads.new_id(), "parentThreadId": record["thread_id"], "subagent": True, "threadCreatedBy": "agent",
             "threadCreationSource": "server", "messageCreatedBy": "agent", "messageCreationSource": "server", "runtimeMode": "approval-required"}
    grandchild = {**child, "threadId": engine_threads.new_id(), "parentThreadId": child["threadId"]}
    assert _decide(**child)["decision"] == "allow"
    tasks._patch(task["id"], lambda cur: cur.update(status="stopped"))
    refused = _decide(**grandchild)
    assert refused["decision"] == "refuse" and refused["reason"] == {"code": "nabla_caller_closed", "message": "This task was stopped in Nabla."}


@pytest.mark.parametrize("stamp", [
    ("agent", "mcp"),          # 에이전트가 MCP 로 가른 스레드(`engine_thread_transfer` 의 thread.fork) - 엔진은 subagent 를 거짓으로 싣는다
    ("system", "server"),      # 엔진이 지은 자식(넘겨받기 등)
    ("agent", "server"),
    (None, None),              # 만든 쪽을 싣지 않은 스레드 - 모르면 사람이 아니다
    ("user", "mcp"),           # 사람의 낱말이어도 Chat 의 도장이 아니다
])
@pytest.mark.parametrize("depth", ["child", "grandchild"])
def test_a_child_of_a_task_thread_is_its_delegated_work_whatever_the_subagent_flag_says(nabla_world, stamp, depth):
    """부모가 Task 스레드(또는 그 혈통)로 풀리는 스레드는 `subagent` 가 거짓이어도 그 Task 의 위임한 일이다(census 3 · 53) - 엔진은 subagent 를 하위 에이전트 ·
    연결된 환경이 맡긴 일에만 싣는다(포크의 `isDelegatedAppThread`). 그 Task 의 승인 카드가 보인 모드보다 넓게 돌지 못하고 연결 철회 뒤에는 거절이다. 사람이 Chat 에서
    가른 스레드는 그 사람의 것이다(`test_a_subagent_thread_of_a_task_thread_follows_its_tasks_grant_at_every_depth`)."""
    from _engine_fake import delegated_task, engine_runner, write_record
    from backend import engine_threads, task_threads, tasks

    task = delegated_task(nabla_world, agent="claude", permission="plan", runner=engine_runner("claude", permission="plan"))
    record = write_record(caller_kind="task", caller_key=task["id"], sender="nabla")
    child = {"threadId": engine_threads.new_id(), "parentThreadId": record["thread_id"], "subagent": False,
             "threadCreatedBy": stamp[0], "threadCreationSource": stamp[1], "messageCreatedBy": "agent", "messageCreationSource": "server",
             "model": "claude-opus-5-5", "runtimeMode": "approval-required"}
    row = child
    if depth == "grandchild":
        assert _decide(**child)["decision"] == "allow"
        row = {**child, "threadId": engine_threads.new_id(), "parentThreadId": child["threadId"]}
    assert _decide(**row)["decision"] == "allow"                                        # 승인한 읽기 전용 안이면 돈다(모델은 재지 않는다)
    wider = _decide(**{**row, "runtimeMode": "full-access"})
    assert wider["decision"] == "refuse" and wider["reason"] == {"code": "nabla_caller_closed", "message": task_threads.DELEGATED_OUTSIDE}
    assert engine_threads.read_lineage(row["threadId"])[0] == "ok"                       # 그 아래 스레드도 같은 Task 로 잰다
    tasks.revoke_connection(task["connection"])
    revoked = _decide(**row)
    assert revoked["decision"] == "refuse" and revoked["reason"] == {"code": "nabla_caller_closed",
                                                                     "message": "The connection for this task was revoked."}


def test_a_persons_message_in_delegated_work_is_measured_against_the_tasks_grant(nabla_world):
    """위임한 일의 스레드에서는 사람이 Chat 에서 쓴 말(`(user, web)`)도 그 Task 의 허락으로 잰다 - Task 스레드 자신과 달리 그 말을 지나게 하지 않는다(D658 에 적은
    닫힌 쪽 규칙 - 판정은 스레드의 도장만 보고 메시지의 도장을 보지 않는다). 연결 철회 뒤에는 거절이다."""
    from _engine_fake import delegated_task, engine_runner, write_record
    from backend import engine_threads, tasks

    task = delegated_task(nabla_world, agent="claude", runner=engine_runner("claude"))
    record = write_record(caller_kind="task", caller_key=task["id"], sender="nabla")
    child = {"threadId": engine_threads.new_id(), "parentThreadId": record["thread_id"], "subagent": False, "threadCreatedBy": "agent",
             "threadCreationSource": "mcp", "messageCreatedBy": "user", "messageCreationSource": "web", "runtimeMode": "approval-required"}
    assert _decide(**child)["decision"] == "allow"
    tasks.revoke_connection(task["connection"])
    refused = _decide(**child)
    assert refused["decision"] == "refuse" and refused["reason"] == {"code": "nabla_caller_closed",
                                                                     "message": "The connection for this task was revoked."}


def test_a_child_reused_under_a_follow_up_ends_with_the_task_that_first_delegated_it(nabla_world):
    """혈통은 그 일을 처음 낸 Task 에 묶인다(census 37) - 후속 Task 가 가족의 스레드를 이어받은 뒤 앞 Task 가 끝나면 그 앞 Task 가 낸 자식의 차례는 거절이다(닫힌 쪽).
    후속이 새로 낸 자식은 후속의 허락으로 돈다. 지금의 호출자로 다시 잇는 것은 결제 보호 경로의 판정을 넓히는 일이라 하지 않았다(D658 의 받아들인 한계)."""
    from _engine_fake import delegated_task, engine_runner, write_record
    from backend import engine_threads, tasks

    first = delegated_task(nabla_world, agent="claude", runner=engine_runner("claude"))
    record = write_record(caller_kind="task", caller_key=first["id"], sender="nabla")
    child = {"threadId": engine_threads.new_id(), "parentThreadId": record["thread_id"], "subagent": True, "threadCreatedBy": "agent",
             "threadCreationSource": "server", "messageCreatedBy": "agent", "messageCreationSource": "server", "runtimeMode": "approval-required"}
    assert _decide(**child)["decision"] == "allow"
    tasks._patch(first["id"], lambda cur: cur.update(status="completed"))
    follow = delegated_task(nabla_world, agent="claude", runner=engine_runner("claude"))
    engine_threads._update(record["thread_id"], lambda doc: doc.update(caller={**doc["caller"], "key": follow["id"]}))
    reused = _decide(**child)
    assert reused["decision"] == "refuse" and reused["reason"] == {"code": "nabla_caller_closed", "message": "This task already finished in Nabla."}
    assert _decide(**{**child, "threadId": engine_threads.new_id()})["decision"] == "allow"


@pytest.mark.parametrize("break_what", ["parent_record", "parent_lineage", "own_lineage", "root_record"])
def test_delegated_work_with_unreadable_known_ancestry_is_refused(nabla_world, break_what):
    """부모의 기록이 깨졌거나(없는 것과 같은 판정표로 떨어지지 않는다) 혈통이 깨졌거나 알던 뿌리의 기록이 읽히지 않으면 위임한 일의 차례는 닫힌다."""
    from backend import engine_threads

    record, _ = _nabla_thread(nabla_world, "task", "running", agent="claude")
    child = {"threadId": engine_threads.new_id(), "parentThreadId": record["thread_id"], "subagent": True, "threadCreatedBy": "agent",
             "threadCreationSource": "server", "messageCreatedBy": "agent", "messageCreationSource": "server", "runtimeMode": "approval-required"}
    grandchild = {**child, "threadId": engine_threads.new_id(), "parentThreadId": child["threadId"]}
    if break_what == "parent_record":
        engine_threads.record_path(record["thread_id"]).write_text("{not json", encoding="utf-8")
        target = child
    else:
        assert _decide(**child)["decision"] == "allow"
        target = grandchild
        if break_what == "parent_lineage":
            engine_threads.lineage_path(child["threadId"]).write_text("{not json", encoding="utf-8")
        elif break_what == "own_lineage":
            assert _decide(**grandchild)["decision"] == "allow"
            engine_threads.lineage_path(grandchild["threadId"]).write_text('{"schema": 1}', encoding="utf-8")
        else:
            engine_threads.record_path(record["thread_id"]).unlink()
    got = _decide(**target)
    assert got["decision"] == "refuse" and got["reason"]["code"] == "nabla_caller_closed", got


def test_a_broken_record_closes_the_door_instead_of_falling_back_to_the_table(nabla_world):
    from backend import engine_threads

    record, _ = _nabla_thread(nabla_world, "tui", None)
    engine_threads.record_path(record["thread_id"]).write_text("{not json", encoding="utf-8")
    got = _decide(**_thread_entrance(record, "turn.start", ("user", "web"), False, agent="basic"))
    assert got["decision"] == "refuse" and got["reason"]["code"] == "nabla_caller_closed"


def test_a_thread_nabla_did_not_make_keeps_the_existing_table(nabla_world):
    """기록에 없는 스레드(사람이 엔진 웹에서 만든 것)는 판정표 그대로다 - 메시지 id 가 있어도 같다."""
    from backend import engine_threads

    entrance = {"threadId": engine_threads.new_id(), "messageId": engine_threads.new_id(), "messageCreatedBy": "agent",
                "messageCreationSource": "mcp"}
    assert _decide(**entrance)["decision"] == "allow"                                   # 기본 instance
    assert _agent(**entrance)["reason"]["code"] == "not_delegatable"                    # 위임이 꺼진 특화 에이전트


@pytest.mark.parametrize("value", ["", "   ", "x" * 4097, "a\nb", "a\x00b", 7, ["m"]])
def test_a_malformed_message_id_is_a_400(root, value):
    with pytest.raises(EngineError) as refused:
        spend_chat_engine.admission_request({**BASE, "messageId": value})
    assert refused.value.status == 400 and refused.value.message == "messageId must be the engine message id"


@pytest.mark.parametrize("value", ["0d6c2a8e-1111-4222-8333-444455556666", "message:restart-continuation:run:thread:t-1:ordinal:1",
                                   "message:delegated-task-question:리뷰 (1)!", "approval-feedback:req 1", "x" * 600])
def test_the_engines_own_message_ids_are_read_whatever_key_they_carry(root, value):
    """엔진은 제 메시지 id 를 그대로 싣는다 - 에이전트가 고른 열쇠를 품는 id(빈칸 · 한글 · 괄호)도 엔진의 것이라 거절하지 않는다(거절하면 사람의 차례가 막힌다)."""
    assert spend_chat_engine.admission_request({**BASE, "messageId": value})["messageId"] == value
    assert _decide(messageId=value)["decision"] == "allow"


def test_the_message_id_is_null_without_one_and_hashed_in_the_audit_when_it_is_odd(root):
    assert spend_chat_engine.admission_request(BASE)["messageId"] is None
    odd = "message:delegated-task-question:리뷰 (1)!"
    spend_chat_engine.admit(CONN, {**BASE, "messageId": odd})
    detail = json.loads(_audit_rows(root, chat_engine.ENGINE_ADMISSION)[-1]["detail"])
    assert detail["messageId"].startswith("h-") and "리뷰" not in json.dumps(detail, ensure_ascii=False)


def test_the_admission_row_names_the_caller_and_the_task_without_keys(nabla_world):
    record, task = _nabla_thread(nabla_world, "task", "running")
    body = {**BASE, **_thread_entrance(record, "turn.start", ("system", "server"), True)}
    assert spend_chat_engine.admit(CONN, body)["decision"] == "allow"
    row = _audit_rows(nabla_world, chat_engine.ENGINE_ADMISSION)[-1]
    detail = json.loads(row["detail"])
    assert (detail["caller"], detail["taskId"], detail["taskConnection"], detail["messageId"]) == (
        "task", task["id"], task["connection"], record["dispatches"][0]["message_id"])
    assert row["task_id"] == task["id"]
    tui, _ = _nabla_thread(nabla_world, "tui", None)
    spend_chat_engine.admit(CONN, {**BASE, **_thread_entrance(tui, "turn.start", ("user", "server"), True, agent="basic")})
    assert json.loads(_audit_rows(nabla_world, chat_engine.ENGINE_ADMISSION)[-1]["detail"])["caller"] == "tui"


# ── 포크 3파(INT3) 계약 4.3 추가 칸: lineage · delegatedFromThreadId · interactionMode · effort ──
def test_admission_request_accepts_wave3_fields_and_keeps_legacy_requests_working(root):
    legacy = spend_chat_engine.admission_request(BASE)
    assert (legacy["lineage"], legacy["delegatedFromThreadId"], legacy["interactionMode"], legacy["effort"]) == (None, None, None, None)
    lineage = {"rootThreadId": "t-root", "ancestors": ["t-mid", "t-root"], "truncated": False, "launchedByThreadId": "t-mid", "future": 1}
    req = spend_chat_engine.admission_request({**BASE, "lineage": lineage, "delegatedFromThreadId": "t-mid",
                                               "interactionMode": "plan", "effort": "xhigh"})
    assert req["lineage"] == {"rootThreadId": "t-root", "ancestors": ["t-mid", "t-root"], "truncated": False, "launchedByThreadId": "t-mid"}
    assert (req["delegatedFromThreadId"], req["interactionMode"], req["effort"]) == ("t-mid", "plan", "xhigh")


@pytest.mark.parametrize("changes", [
    {"lineage": "bad"},
    {"lineage": {"rootThreadId": "t-1", "ancestors": [], "truncated": "no", "launchedByThreadId": None}},
    {"lineage": {"rootThreadId": "../x", "ancestors": [], "truncated": False, "launchedByThreadId": None}},
    {"lineage": {"rootThreadId": "t-1", "ancestors": ["../x"], "truncated": False, "launchedByThreadId": None}},
    {"lineage": {"rootThreadId": "t-1", "ancestors": [f"t-{i}" for i in range(33)], "truncated": False, "launchedByThreadId": None}},
    {"lineage": {"rootThreadId": "t-1", "ancestors": [], "truncated": False, "launchedByThreadId": "bad id"}},
    {"delegatedFromThreadId": "../x"},
    {"interactionMode": "yolo"},
    {"effort": ""},
    {"effort": "high effort"},
    {"effort": 5},
])
def test_malformed_wave3_admission_fields_are_a_400(root, changes):
    with pytest.raises(EngineError) as refused:
        spend_chat_engine.admission_request({**BASE, **changes})
    assert refused.value.status == 400 and refused.value.code == "invalid_request"


def test_launched_and_multi_hop_descendants_of_a_task_follow_its_grant_and_caps(nabla_world):
    """포크 3파(계약 4.3) - `engine_thread_launch`/`create_threads` 로 연 스레드(`parentThreadId: None`, `subagent: False`)와 중간 부모가 아직 문을 지나지 않은
    손주 스레드도 `lineage.ancestors`/`rootThreadId`/`launchedByThreadId`/`delegatedFromThreadId` 로 뿌리 Task 에 묶여 철회 · 모드 상한을 따른다."""
    from _engine_fake import delegated_task, engine_runner, write_record
    from backend import engine_threads, task_threads, tasks

    task = delegated_task(nabla_world, agent="claude", permission="plan", runner=engine_runner("claude", permission="plan"))
    record = write_record(caller_kind="task", caller_key=task["id"], sender="nabla")
    tid = record["thread_id"]
    launched = {"threadId": engine_threads.new_id(), "parentThreadId": None, "subagent": False,
                "delegatedFromThreadId": tid, "interactionMode": "plan",
                "lineage": {"rootThreadId": tid, "ancestors": [tid], "truncated": False, "launchedByThreadId": tid},
                "threadCreatedBy": "agent", "threadCreationSource": "mcp",
                "messageCreatedBy": "agent", "messageCreationSource": "mcp", "runtimeMode": "approval-required"}
    unseen_mid = engine_threads.new_id()
    grandchild = {"threadId": engine_threads.new_id(), "parentThreadId": unseen_mid, "subagent": False,
                  "delegatedFromThreadId": unseen_mid, "interactionMode": "plan",
                  "lineage": {"rootThreadId": tid, "ancestors": [unseen_mid, tid], "truncated": False, "launchedByThreadId": unseen_mid},
                  "threadCreatedBy": "agent", "threadCreationSource": "mcp",
                  "messageCreatedBy": "agent", "messageCreationSource": "mcp", "runtimeMode": "approval-required"}
    assert _decide(**launched)["decision"] == "allow"
    assert _decide(**grandchild)["decision"] == "allow"
    # plan Task 의 위임 자식이 default 대화 모드나 더 넓은 런타임 모드로 빠지지 못한다
    assert _decide(**{**launched, "interactionMode": "default"})["reason"] == {"code": "nabla_caller_closed",
                                                                              "message": task_threads.DELEGATED_OUTSIDE}
    assert _decide(**{**grandchild, "runtimeMode": "auto-accept-edits"})["reason"] == {"code": "nabla_caller_closed",
                                                                                       "message": task_threads.DELEGATED_OUTSIDE}
    # 연결 철회 뒤에는 직계 부모가 없거나 중간 부모가 미기록이어도 거절된다
    tasks.revoke_connection(task["connection"])
    revoked = {"code": "nabla_caller_closed", "message": "The connection for this task was revoked."}
    assert _decide(**launched)["reason"] == revoked
    assert _decide(**grandchild)["reason"] == revoked
    # 직후에 lineage 없이 들어와도 디스크에 적은 혈통이 막는다
    assert _decide(**{**launched, "lineage": None, "delegatedFromThreadId": None})["reason"] == revoked


def test_truncated_or_rootless_lineage_fails_closed_for_non_person_threads(nabla_world):
    """포크 3파(계약 4.3 · D658) - `lineage.truncated: true`(32대 초과 · 읽지 못한 조상 · 순환 · 연결 환경 위임 · 기록 전 에이전트 스레드)나 뿌리가 빈
    `lineage` 는 닫힌 쪽(`nabla_caller_closed`)으로 거절한다. 사람이 Chat 에서 직접 만든 스레드(위임 표지 없음)는 막지 않는다."""
    from backend import engine_threads

    user_root = engine_threads.new_id()
    normal_launched = {"threadId": engine_threads.new_id(), "parentThreadId": None, "subagent": False,
                       "delegatedFromThreadId": user_root,
                       "lineage": {"rootThreadId": user_root, "ancestors": [user_root], "truncated": False, "launchedByThreadId": user_root},
                       "threadCreatedBy": "agent", "threadCreationSource": "mcp",
                       "messageCreatedBy": "agent", "messageCreationSource": "mcp"}
    assert _decide(**normal_launched)["decision"] == "allow"                                     # 기본 instance - 사람 대화에서 연 스레드는 지난다
    assert _agent(**normal_launched)["reason"]["code"] == "not_delegatable"                      # 위임 꺼진 특화 에이전트는 거절

    truncated = {**normal_launched, "threadId": engine_threads.new_id(), "delegatedFromThreadId": None,
                 "lineage": {"rootThreadId": None, "ancestors": [user_root], "truncated": True, "launchedByThreadId": None}}
    assert _decide(**truncated)["reason"] == {"code": "nabla_caller_closed", "message": spend_chat_engine.BROKEN_LINEAGE}
    rootless = {**normal_launched, "threadId": engine_threads.new_id(), "delegatedFromThreadId": None,
                "lineage": {"rootThreadId": None, "ancestors": [], "truncated": False, "launchedByThreadId": None}}
    assert _decide(**rootless)["reason"] == {"code": "nabla_caller_closed", "message": spend_chat_engine.BROKEN_LINEAGE}

    # 살아 있는 Task 조상이 보이더라도 truncated 면 닫힌 쪽이다
    record, _ = _nabla_thread(nabla_world, "task", "running", agent="claude")
    truncated_with_task = {**normal_launched, "threadId": engine_threads.new_id(), "delegatedFromThreadId": record["thread_id"],
                           "lineage": {"rootThreadId": None, "ancestors": [record["thread_id"]], "truncated": True, "launchedByThreadId": None},
                           "runtimeMode": "approval-required"}
    assert _decide(**truncated_with_task)["reason"] == {"code": "nabla_caller_closed", "message": spend_chat_engine.BROKEN_LINEAGE}

    # 사람이 Chat 에서 만든 스레드(예: 지워진 스레드를 가른 것)는 위임 표지가 없으면 막지 않는다
    person_fork = {"threadId": engine_threads.new_id(), "parentThreadId": "deleted-thread", "subagent": False, "delegatedFromThreadId": None,
                   "lineage": {"rootThreadId": None, "ancestors": ["deleted-thread"], "truncated": True, "launchedByThreadId": None},
                   "threadCreatedBy": "user", "threadCreationSource": "web", "messageCreatedBy": "user", "messageCreationSource": "web"}
    assert _decide(**person_fork)["decision"] == "allow"


def test_task_turn_refuses_changed_interaction_mode_or_effort_and_audits_them(nabla_world):
    """포크 3파(계약 4.3 · D658) - Task 의 승인 카드가 보인 `interactionMode` · `effort` 밖의 턴은 비용 문이 거절한다(생략 · null 은 뒤로 호환)."""
    from _engine_fake import delegated_task, engine_runner, write_record
    from backend import task_threads

    runner = {**engine_runner("claude", permission="plan"), "effort": "low"}
    task = delegated_task(nabla_world, agent="claude", permission="plan", runner=runner)
    record = write_record(caller_kind="task", caller_key=task["id"], sender="nabla")
    base = {**_thread_entrance(record, "turn.start", ("agent", "server"), False, agent="basic"), "runtimeMode": "approval-required"}
    assert _decide(**{**base, "interactionMode": "plan", "effort": "low"})["decision"] == "allow"
    assert _decide(**base)["decision"] == "allow"                                                # 옛 엔진(생략)은 뒤로 호환
    for bad in ({"interactionMode": "default", "effort": "low"}, {"interactionMode": "plan", "effort": "high"},
                {"phase": "model.switch", "messageCreatedBy": None, "messageCreationSource": None, "interactionMode": "plan", "effort": "max"}):
        got = _decide(**{**base, **bad})
        assert got["decision"] == "refuse" and got["reason"] == {"code": "nabla_caller_closed", "message": task_threads.TURN_OUTSIDE}, bad
    spend_chat_engine.admit(CONN, {**BASE, **base, "interactionMode": "plan", "effort": "low"})
    detail = json.loads(_audit_rows(nabla_world, chat_engine.ENGINE_ADMISSION)[-1]["detail"])
    assert (detail["interactionMode"], detail["effort"]) == ("plan", "low")


def test_wave3_requests_with_lineage_fail_closed_when_interaction_mode_is_missing(nabla_world):
    """포크 3파(`lineage` 가 실린 요청)는 `TURN_PHASES` 에서 `interactionMode` 가 생략 · null 이면 `turn_outside` 와 `plan` 위임 자식의
    `delegated_outside` 가 닫힌 쪽으로 거절한다. `lineage` 가 없는 옛 엔진 요청과 `text.generate` 는 그대로 뒤로 호환된다."""
    from _engine_fake import delegated_task, engine_runner, write_record
    from backend import engine_threads, task_threads

    plan_task = delegated_task(nabla_world, agent="claude", permission="plan", runner=engine_runner("claude", permission="plan"))
    plan_record = write_record(caller_kind="task", caller_key=plan_task["id"], sender="nabla")
    tid = plan_record["thread_id"]
    own_lineage = {"rootThreadId": tid, "ancestors": [], "truncated": False, "launchedByThreadId": None}
    base = {**_thread_entrance(plan_record, "turn.start", ("agent", "server"), False, agent="basic"), "runtimeMode": "approval-required"}

    # 옛 엔진(`lineage: None`)은 `interactionMode` 생략 · null 이 뒤로 호환된다
    assert _decide(**base)["decision"] == "allow"
    assert _decide(**{**base, "interactionMode": None})["decision"] == "allow"

    # 포크 3파(`lineage` 있음)는 `TURN_PHASES` 모두에서 `interactionMode` 생략 · null 을 거절한다
    for phase_extra in ({}, {"phase": "turn.steer"},
                        {"phase": "model.switch", "messageCreatedBy": None, "messageCreationSource": None}):
        for omit_or_null in ({"lineage": own_lineage}, {"lineage": own_lineage, "interactionMode": None}):
            refused = _decide(**{**base, **phase_extra, **omit_or_null})
            assert refused["decision"] == "refuse" and refused["reason"] == {
                "code": "nabla_caller_closed", "message": task_threads.TURN_OUTSIDE}, (phase_extra, omit_or_null)
        allowed = _decide(**{**base, **phase_extra, "lineage": own_lineage, "interactionMode": "plan"})
        assert allowed["decision"] == "allow", phase_extra

    # `text.generate` 는 도구를 돌리지 않으므로 `interactionMode: None` 이어도 지난다
    text_gen = {**base, "phase": "text.generate", "messageCreatedBy": None, "messageCreationSource": None,
                "lineage": own_lineage, "interactionMode": None}
    assert _decide(**text_gen)["decision"] == "allow"

    # `edits`(`interaction_mode: "default"`) Task 도 포크 3파 요청에서 `interactionMode: None` 이면 `turn_outside` 가 닫는다
    edits_record, _ = _nabla_thread(nabla_world, "task", "running", agent="claude")
    etid = edits_record["thread_id"]
    edits_base = _thread_entrance(edits_record, "turn.start", ("agent", "server"), False, agent="basic")
    edits_lineage = {"rootThreadId": etid, "ancestors": [], "truncated": False, "launchedByThreadId": None}
    assert _decide(**{**edits_base, "lineage": edits_lineage, "interactionMode": None})["reason"] == {
        "code": "nabla_caller_closed", "message": task_threads.TURN_OUTSIDE}
    assert _decide(**{**edits_base, "lineage": edits_lineage, "interactionMode": "default"})["decision"] == "allow"

    # `plan` Task 의 위임 자식: `lineage: None` 옛 엔진은 호환, 포크 3파(`lineage` 있음)에서 `interactionMode` 생략 · null 은 `DELEGATED_OUTSIDE`
    legacy_child = {"threadId": engine_threads.new_id(), "parentThreadId": tid, "subagent": True,
                    "threadCreatedBy": "agent", "threadCreationSource": "server",
                    "messageCreatedBy": "agent", "messageCreationSource": "server", "runtimeMode": "approval-required"}
    assert _decide(**legacy_child)["decision"] == "allow"

    launched_child = {"threadId": engine_threads.new_id(), "parentThreadId": None, "subagent": False,
                      "delegatedFromThreadId": tid,
                      "lineage": {"rootThreadId": tid, "ancestors": [tid], "truncated": False, "launchedByThreadId": tid},
                      "threadCreatedBy": "agent", "threadCreationSource": "mcp",
                      "messageCreatedBy": "agent", "messageCreationSource": "mcp", "runtimeMode": "approval-required"}
    for phase_extra in ({}, {"phase": "turn.steer"},
                        {"phase": "model.switch", "messageCreatedBy": None, "messageCreationSource": None}):
        for omit_or_null in ({}, {"interactionMode": None}):
            refused = _decide(**{**launched_child, **phase_extra, **omit_or_null})
            assert refused["decision"] == "refuse" and refused["reason"] == {
                "code": "nabla_caller_closed", "message": task_threads.DELEGATED_OUTSIDE}, (phase_extra, omit_or_null)
        assert _decide(**{**launched_child, **phase_extra, "interactionMode": "plan"})["decision"] == "allow", phase_extra
    assert _decide(**{**launched_child, "phase": "text.generate", "messageCreatedBy": None, "messageCreationSource": None,
                      "interactionMode": None})["decision"] == "allow"

    # `edits`(`interaction_mode: "default"`) Task 의 위임 자식은 `plan` 제약이 없으므로 `delegated_outside` 가 막지 않는다
    edits_child = {"threadId": engine_threads.new_id(), "parentThreadId": None, "subagent": False,
                   "delegatedFromThreadId": etid,
                   "lineage": {"rootThreadId": etid, "ancestors": [etid], "truncated": False, "launchedByThreadId": etid},
                   "threadCreatedBy": "agent", "threadCreationSource": "mcp",
                   "messageCreatedBy": "agent", "messageCreationSource": "mcp", "runtimeMode": "approval-required",
                   "interactionMode": None}
    assert _decide(**edits_child)["decision"] == "allow"


def test_set_switches_updates_permission_ceiling_and_owner_extras(agents):
    """특화 에이전트는 PUT /api/engine/agents/{id} 로 permissionCeiling 을 바꿀 수 있고, owner_view 가 baseAgentId · disallowedTools 를 싣는다."""
    created = chat_engine.create_agent({
        "name": "CAD Spec",
        "baseAgent": "claude",
        "instructions": "Review geometry.",
        "permissionCeiling": "plan",
    })
    aid = created["agentId"]
    assert created["permissionCeiling"] == "plan"
    assert created["baseAgentId"] == "claude"
    assert "Edit" in created["disallowedTools"] and "Bash" in created["disallowedTools"]

    widened = chat_engine.set_switches(aid, {"permissionCeiling": "edits"})
    assert widened["permissionCeiling"] == "edits"
    assert widened["runtimeModeCeiling"] == "auto-accept-edits"
    assert "Edit" not in widened["disallowedTools"] and "Bash" not in widened["disallowedTools"]

    with pytest.raises(chat_engine.EngineError) as bad:
        chat_engine.set_switches(aid, {"permissionCeiling": "invalid"})
    assert bad.value.status == 400

    auto_mode = chat_engine.set_switches(aid, {"runtimeModeCeiling": "auto"})
    assert auto_mode["permissionCeiling"] == "full"
    assert auto_mode["runtimeModeCeiling"] == "auto"
    assert chat_engine.overlay({"agentId": aid, "threadId": "t-auto", "runtimeMode": "auto"})["refusal"] is None
    assert chat_engine.overlay({"agentId": aid, "threadId": "t-auto", "runtimeMode": "full-access"})["refusal"]["code"] == "runtime_mode_above_ceiling"

    full_mode = chat_engine.set_switches(aid, {"permissionCeiling": "full"})
    assert full_mode["runtimeModeCeiling"] == "full-access"

    with pytest.raises(chat_engine.EngineError) as wider:
        chat_engine.set_switches(aid, {"permissionCeiling": "edits", "runtimeModeCeiling": "auto"})
    assert wider.value.status == 400


def test_registered_secret_free_local_stdio_mcp_is_delivered_in_overlay_and_checked_on_create(root):
    """registry/mcp.json 의 활성화된 비밀 없는 로컬 stdio MCP 서버는 특화 에이전트의 Chat 오버레이에 실리고,
    HTTP · secret_env · 꺼짐 · 예약 이름 · 미등록 서버는 기존처럼 unsupported_fields 로 거절된다."""
    mcp_file = root / "registry" / "mcp.json"
    mcp_file.write_text(json.dumps([
        {"id": "cad_local", "name": "CAD Local", "transport": "stdio", "enabled": True,
         "command": "uv", "args": ["run", "python", "-m", "cad_mcp"], "env": {}, "secret_env": []},
        {"id": "cad_secret", "name": "CAD Secret", "transport": "stdio", "enabled": True,
         "command": "uv", "args": [], "env": {}, "secret_env": ["CAD_API_KEY"]},
        {"id": "cad_http", "name": "CAD HTTP", "transport": "http", "enabled": True,
         "url": "http://127.0.0.1:27182/mcp", "headers": {}, "env": {}, "secret_env": []},
        {"id": "cad_off", "name": "CAD Off", "transport": "stdio", "enabled": False,
         "command": "uv", "args": [], "env": {}, "secret_env": []},
        {"id": "nabla-engine-bad", "name": "Reserved", "transport": "stdio", "enabled": True,
         "command": "uv", "args": [], "env": {}, "secret_env": []},
    ]), encoding="utf-8")

    created = chat_engine.create_agent({
        "id": "cad_engineer",
        "name": "CAD Engineer",
        "description": "Parametric CAD specialist",
        "baseAgent": "claude",
        "instructions": "Build verified parametric CAD parts.",
        "mcp": ["cad_local"],
        "permissionCeiling": "edits",
    })
    assert created["refusal"] is None and created["eligibility"]["inChat"] is True
    assert created["mcpServers"] == ["cad_local"]
    rev1 = created["revision"]

    got = _overlay("cad_engineer", runtimeMode="auto-accept-edits")
    assert got["refusal"] is None and _decodable_overlay(got)
    assert got["mcpServers"] == {
        "cad_local": {"type": "stdio", "command": "uv", "args": ["run", "python", "-m", "cad_mcp"], "env": {}}
    }
    assert got["allowedTools"] == []

    # 앱 중계(nabla-apps)와도 함께 실린다
    _connect("cad_engineer", "filesystem")
    with_apps = _apps_overlay("cad_engineer", runtimeMode="auto-accept-edits")
    assert set(with_apps["mcpServers"]) == {"cad_local", chat_engine.APPS_SERVER}
    assert with_apps["allowedTools"] == []

    # registry/mcp.json 의 인자가 바뀌면 에이전트 revision 도 바뀐다
    updated_rows = json.loads(mcp_file.read_text(encoding="utf-8"))
    updated_rows[0]["args"] = ["run", "python", "-m", "cad_mcp", "--strict"]
    mcp_file.write_text(json.dumps(updated_rows), encoding="utf-8")
    rev2 = rows()["cad_engineer"]["revision"]
    assert rev2 != rev1

    # 비밀 · HTTP · 꺼짐 · 예약 이름 · 미등록 서버는 여전히 거절된다
    for bad_id in ("cad_secret", "cad_http", "cad_off", "nabla-engine-bad", "calendar"):
        with pytest.raises(EngineError) as rejected:
            chat_engine.create_agent({
                "name": f"Bad {bad_id}",
                "baseAgent": "claude",
                "instructions": "Nope.",
                "mcp": [bad_id],
            })
        assert rejected.value.status == 400 and bad_id in rejected.value.message
        custom(f"bad_{bad_id.replace('-', '_')}", harness={"mcp": [bad_id]})
        enable(f"bad_{bad_id.replace('-', '_')}")
        refused = rows()[f"bad_{bad_id.replace('-', '_')}"]
        assert refused["refusal"]["code"] == "unsupported_fields" and "MCP servers" in refused["refusal"]["message"]


# ── 팀(chat_engine_leads) ─────────────────────────────────────────────────
TEAM_KEYS = CONTRACT_KEYS | {"kind", "teamId", "memberCount", "leadName", "faces"}


def team(sid: str, nodes, edges=(), *, policy=None, description="Reviews a change") -> str:
    """저장된 팀 하나(`structures/<id>.json`) - 목록의 agentId 를 돌려준다."""
    doc = {"meta": {"id": sid, "name": sid.replace("-", " ").title(), "description": description},
           "graph": {"nodes": list(nodes), "edges": list(edges)}}
    if policy is not None:
        doc["policy"] = policy
    atomic_io.write_json(storage.structures_dir() / f"{sid}.json", doc)
    return chat_engine_leads.team_agent_id(sid)


def member(nid: str, agent: str, *, title=None, prompt=None, **extra) -> dict:
    return {"id": nid, "kind": "agent", "agent_ref": agent, "role": {"title": title or nid.title()},
            "role_prompt": prompt or f"Do the {nid} work.", **extra}


def team_rows() -> dict[str, dict]:
    return {row["agentId"]: row for row in chat_engine.listing()["agents"] if row.get("kind") == "team"}


def member_entries(text: str) -> dict[str, str]:
    """지휘 절의 멤버 명단 - 노드 id → 그 멤버의 줄들(대상 · 넘길 때 · 배역)."""
    entries: dict[str, str] = {}
    current = None
    for line in text.splitlines():
        found = re.match(r"- `([^`]+)` · ", line)
        if found:
            current = found.group(1)
            entries[current] = line
        elif current is not None and line.startswith("  - "):
            entries[current] += "\n" + line
        else:
            current = None
    return entries


def test_a_saved_team_is_listed_after_the_agents_and_runs_on_its_lead(root):
    custom("reviewer")
    aid = team("review-team", [member("writer", "codex"), member("critic", "reviewer")], [{"from": "writer", "to": "critic"}])
    listed = chat_engine.listing()["agents"]
    row = listed[-1]
    assert [r["agentId"] for r in listed if not r["builtIn"]] == ["reviewer", aid]
    assert aid == "squad--review-team" and row["instanceId"] == "nabla-squad--review-team"
    assert set(row) == TEAM_KEYS and row["kind"] == "team" and row["teamId"] == "review-team"
    assert row["memberCount"] == 2 and row["leadName"] == roster.get_agent("codex")["name"]
    assert row["baseDriver"] == "codex" and row["delegatable"] is False and row["enabled"] is True and row["refusal"] is None
    assert row["name"] == "Review Team" and row["description"] == "Reviews a change"


def test_a_team_row_carries_the_faces_of_its_picture_with_the_lead_first(root, monkeypatch):
    """본인의 다른 컴퓨터에는 이 팀도 그 멤버도 없다(D886) - 줄이 실어 보낸 얼굴이 그림의 전부다."""
    custom("reviewer", profileIcon="review", profileColor="teal", profileHead="twin")
    crew = [member("critic", "reviewer"), {"id": "gate", "kind": "human"}, member("lost", "nobody"), member("writer", "codex")]
    aid = team("review-team", crew, [{"from": "writer", "to": "critic"}, {"from": "critic", "to": "gate"}, {"from": "gate", "to": "lost"}])
    with monkeypatch.context() as watch:                    # 엔진이 10초마다 읽는 목록이다 - CLI 의 설치와 로그인을 재지 않는다(D864)
        watch.setattr(availability, "check_availability", lambda entry: pytest.fail("the list measured an agent"))
        row = team_rows()[aid]
    assert row["leadName"] == roster.get_agent("codex")["name"]
    assert row["faces"] == [{"agentId": "codex", "harness": "codex"},
                            {"agentId": "reviewer", "harness": "claude", "profile_icon": "review", "profile_color": "teal", "profile_head": "twin"}]

    # 얼굴은 목록에만 보이는 것이라, 바꿔도 도는 대화를 다시 열지 않는다
    roster.save_agent({**roster.get_agent("reviewer"), "profileColor": "rose"})
    after = team_rows()[aid]
    assert after["faces"][1]["profile_color"] == "rose" and after["revision"] == row["revision"]

    big = team("big-team", [member(f"m{n}", "codex") for n in range(6)])
    assert len(team_rows()[big]["faces"]) == 4 and team_rows()[big]["memberCount"] == 6


def test_team_leads_report_memory_read_only_from_effective_ceiling(root):
    custom("uncapped_agent")
    enable("uncapped_agent")
    custom("planner")
    enable("planner", ceiling="plan")
    custom("researcher")
    enable("researcher", ceiling="research")
    custom("builder")
    enable("builder", ceiling="edits")
    custom("full_agent")
    enable("full_agent", ceiling="full")

    # Specialized agents: uncapped (None), edits, full -> writable; plan, research -> read-only
    agent_rows = rows()
    for aid, expected_ro in (
        ("uncapped_agent", False),
        ("planner", True),
        ("researcher", True),
        ("builder", False),
        ("full_agent", False),
    ):
        assert agent_rows[aid]["memoryReadOnly"] is expected_ro, aid
        assert chat_engine.memory_caller(CONN, {"threadId": f"t-{aid}", "agentId": aid}).read_only is expected_ro, aid
    assert agent_rows["uncapped_agent"]["runtimeModeCeiling"] is None

    # Chat team leads: uncapped base/custom leads and explicit edits/full leads -> writable; plan/research -> read-only
    uncapped_base_lead = team("uncapped-base", [member("lead", "codex")])
    uncapped_custom_lead = team("uncapped-custom", [member("lead", "uncapped_agent")])
    ro_agent_lead = team("ro-lead", [member("lead", "planner")])
    ro_policy_lead = team("ro-policy", [member("lead", "builder")], policy={"permission": "research"})
    rw_lead = team("rw-lead", [member("lead", "builder")])
    full_lead = team("full-lead", [member("lead", "full_agent")])

    listed = team_rows()
    for aid, expected_ro in (
        (uncapped_base_lead, False),
        (uncapped_custom_lead, False),
        (ro_agent_lead, True),
        (ro_policy_lead, True),
        (rw_lead, False),
        (full_lead, False),
    ):
        assert listed[aid]["memoryReadOnly"] is expected_ro, aid
        assert chat_engine.memory_caller(CONN, {"threadId": f"t-{aid}", "agentId": aid}).read_only is expected_ro, aid
    assert listed[uncapped_base_lead]["runtimeModeCeiling"] is None
    assert listed[uncapped_custom_lead]["runtimeModeCeiling"] is None

    # Tightening a live team lead's ceiling flips memoryReadOnly and bumps revision
    before_rev = listed[rw_lead]["revision"]
    team("rw-lead", [member("lead", "builder")], policy={"permission": "plan"})
    after = team_rows()[rw_lead]
    assert after["memoryReadOnly"] is True
    assert after["revision"] != before_rev
    assert chat_engine.memory_caller(CONN, {"threadId": "t-rw-1", "agentId": rw_lead}).read_only is True


def test_team_ids_that_do_not_fit_an_instance_id_get_a_readable_prefix_and_a_hash(root):
    custom("reviewer")
    ids = ["리뷰 팀", "리뷰 팀 2", "a.b", "a_b", "x" * 80]
    made = [team(sid, [member("lead", "reviewer")]) for sid in ids]
    assert len(set(made)) == len(made) and made[3] == "squad--a_b"
    for aid in made:
        assert chat_engine_leads.TEAM_AGENT_RE.fullmatch(aid) and chat_engine.is_listed_id(aid)
        assert re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", chat_engine.instance_id(aid))
        assert chat_engine.instance_id(aid) == chat_engine.NABLA_INSTANCE_PREFIX + aid
        assert re.fullmatch(r"[A-Za-z0-9_.:@-]{1,160}", aid)                    # 기억의 쓴 쪽 꼴(`memory.models._AGENT`)
    assert {row["teamId"] for row in team_rows().values()} == set(ids)
    known, names = chat_engine.visible_agents(), chat_engine_leads.team_names()
    for sid, aid in zip(ids, made):                                             # 엔진이 적는 이름(`team--…`)도 같은 팀이다
        for seen in (aid, "team--" + aid.removeprefix("squad--")):
            assert (known[seen]["teamId"], names[seen]) == (sid, known[seen]["name"])
            assert chat_engine_leads.listed_agent_id(seen) == chat_engine_leads.listed_agent_id(chat_engine.instance_id(seen)) == aid
    assert all(chat_engine.find(aid).summary["teamId"] in ids for aid in made)


def test_the_fixed_lead_is_the_first_agent_in_forward_order_and_the_dynamic_lead_is_the_conductor(root):
    custom("reviewer")
    custom("helper")
    fixed = team("fixed", [member("second", "helper"), member("first", "reviewer")], [{"from": "first", "to": "second"}])
    dynamic = team("dynamic", [member("first", "reviewer"), member("second", "helper")],
                    policy={"orchestration": {"mode": "dynamic", "conductor": "second"}})
    listed = team_rows()
    assert listed[fixed]["leadName"] == "Reviewer" and listed[dynamic]["leadName"] == "Helper"


def test_a_swarm_team_is_led_by_its_coordinator_and_told_to_split_the_work(root):
    custom("reviewer")
    custom("helper")
    enable("helper", delegatable=True)
    aid = team("swarm", [member("first", "helper"), member("second", "reviewer")],
               policy={"orchestration": {"mode": "swarm", "conductor": "second"}})
    assert team_rows()[aid]["leadName"] == "Reviewer"
    text = chat_engine.overlay({"agentId": aid, "threadId": "t-swarm", "runtimeMode": "full-access"})["instructions"]
    assert "스웜이다" in text and "조각" in text and "동적 팀이다" not in text and "차례:" not in text


def test_a_team_overlay_carries_the_lead_soul_role_and_a_target_for_every_member(root):
    custom("reviewer", soul="You review diffs carefully.")
    custom("helper")
    enable("helper", delegatable=True, ceiling="edits")                    # 멤버의 편집 상한은 그 instance 가 지킨다(`_unheld`)
    custom("closed")
    enable("closed")                                                        # 위임 스위치는 꺼짐이다
    aid = team("team", [member("lead", "reviewer", title="Lead reviewer", prompt="Split the review."),
                         member("fix", "helper", permission="edits"), member("check", "codex"), member("audit", "closed")],
                [{"from": "lead", "to": "fix"}, {"from": "fix", "to": "check"}, {"from": "check", "to": "audit"}])
    got = chat_engine.overlay({"agentId": aid, "threadId": "t-team", "runtimeMode": "auto-accept-edits"})
    text = got["instructions"]
    assert got["refusal"] is None and got["mcpServers"] == {}
    assert text.index("## 성향 (Soul)") < text.index("## 팀에서 맡은 배역 (Role: Lead reviewer)") < text.index("## 팀 지휘 (Team: Team)")
    assert "Split the review." in text and "Do the fix work." in text
    assert '"providerInstanceId":"nabla-helper"' in text and 'runtimeMode: "auto-accept-edits"' in text
    assert '"providerInstanceId":"codex"' in text
    assert "`audit`" in text and "Allow delegation" in text and "nabla-closed" not in text
    assert "차례: `lead` → `fix` → `check` → `audit`" in text and "`delegate_task`" in text
    assert "pendingApproval" in text and "승인 카드" in text


def _targets(aid: str) -> list[dict]:
    """팀장이 읽는 명단의 `target` 들 - 적힌 그대로 읽는다."""
    text = chat_engine.overlay({"agentId": aid, "threadId": "t-targets", "runtimeMode": "auto-accept-edits"})["instructions"]
    return [json.JSONDecoder().raw_decode(text[found.start():])[0] for found in re.finditer(r'\{"providerInstanceId"', text)]


def test_a_member_is_handed_work_without_its_model_and_an_installed_one_with_it(root):
    """특화 멤버의 모델은 엔진이 그때의 것으로 채운다. 적어 두면 계정이 차서 다른 회사로 옮겨진 멤버가 일을 받지 못한다(D906)."""
    custom("lead")
    custom("helper", engine={"submodel": "claude-sonnet-5-5"})
    enable("helper", delegatable=True)
    account("claude-team", root)
    saved = storage.root() / "config" / "agent-accounts" / "claude-team.json"
    doc = json.loads(saved.read_text(encoding="utf-8"))
    atomic_io.write_json(saved, {**doc, "engine": {**doc["engine"], "submodel": "claude-opus-5-5"}})
    helper, installed = _targets(team("crew", [member("lead", "lead"), member("fix", "helper"), member("check", "claude-team")]))
    assert helper == {"providerInstanceId": "nabla-helper"}
    assert set(installed) == {"providerInstanceId", "model"} and installed["model"] == "claude-opus-5-5"      # 사람의 계정은 모델이 여럿이다


def test_a_members_new_model_does_not_reopen_the_leads_session(root):
    """팀장의 판이 바뀌면 도는 세션이 다시 열린다. 멤버가 다른 모델로 바뀌어도 맡기는 법은 같다."""
    custom("lead")
    custom("helper", engine={"submodel": "claude-sonnet-5-5"})
    enable("helper", delegatable=True)
    aid = team("crew", [member("lead", "lead"), member("fix", "helper")])
    before = rows()[aid]["revision"], _targets(aid)
    custom("helper", engine={"submodel": "claude-opus-5-5"})
    assert rows()["helper"]["model"] == "claude-opus-5-5"
    assert (rows()[aid]["revision"], _targets(aid)) == before


def test_a_large_team_keeps_its_flow_and_rules_within_the_limit(root):
    """멤버의 배역이 아무리 길어도 흐름과 규칙은 온전하고, 절은 상한을 넘지 않는다."""
    custom("reviewer")
    ids = [f"m{i:02}" for i in range(40)]
    aid = team("team", [member("lead", "reviewer"), *(member(mid, "codex", prompt="Check one part of the job. " * 40) for mid in ids)],
                [{"from": a, "to": b} for a, b in zip(["lead", *ids], ids)])
    text = chat_engine.overlay({"agentId": aid, "threadId": "t-large", "runtimeMode": "full-access"})["instructions"]
    section = text[text.index("## 팀 지휘 (Team: Team)"):]
    assert len(section) <= chat_engine_leads.SECTION_CHARS
    assert "싣지 못한 멤버" in section and "`m38` → `m39`" in section
    assert section.endswith(chat_engine_leads._RULES[-1])


def test_team_preserves_auto_runtime_mode_ceiling_for_lead_and_member(root):
    """auto 상한을 가진 리더와 멤버는 팀 목록과 지휘 지침에서 full-access 로 넓어지지 않고 auto 상한을 유지한다."""
    custom("lead_auto")
    chat_engine.write_setting("lead_auto", enabled=True, ceiling="full", runtime_mode_ceiling="auto")
    custom("worker_auto")
    chat_engine.write_setting("worker_auto", enabled=True, delegatable=True, ceiling="full", runtime_mode_ceiling="auto")
    aid = team("auto-team", [member("lead", "lead_auto"), member("work", "worker_auto")], [{"from": "lead", "to": "work"}])
    row = next(item for item in chat_engine.listing()["agents"] if item["agentId"] == aid)
    assert row["runtimeModeCeiling"] == "auto"
    assert chat_engine.overlay({"agentId": aid, "threadId": "t-auto-team", "runtimeMode": "full-access"})["refusal"]["code"] == "runtime_mode_above_ceiling"
    overlay = chat_engine.overlay({"agentId": aid, "threadId": "t-auto-team", "runtimeMode": "auto"})
    assert overlay["refusal"] is None
    assert 'runtimeMode: "auto"' in overlay["instructions"]
    assert "pendingApproval" in overlay["instructions"]


def test_a_member_gets_a_target_only_when_chat_can_hold_it_to_the_teams_limits(root):
    """Codex 리뷰 P1 - 하위 작업은 대상 instance 자기 상한과 리더 스레드의 모드(부모보다 넓게 돌지 않는다) 안에서만 돈다. 그것으로 지킬 수 없는 멤버의 격리 ·
    네트워크 차단 · 좁은 권한은 대상을 싣지 않고 까닭을 적는다(불변식 7). 읽기 전용은 모드로 지킬 수 없어 그 멤버 자기 상한이 읽기 전용이어야 한다."""
    custom("reviewer")
    enable("reviewer", ceiling="full")
    custom("helper")
    enable("helper", delegatable=True, ceiling="edits")
    custom("reader")
    enable("reader", delegatable=True, ceiling="plan")
    custom("finder")
    enable("finder", delegatable=True, ceiling="research")
    nodes = [member("lead", "reviewer"), member("iso", "codex", harness_mode="isolated"), member("offline", "codex", network=False),
             member("narrow", "codex", permission="edits"), member("fix", "helper", permission="edits"),
             member("tight", "helper", permission="plan"), member("read", "reader", permission="plan"), member("find", "finder"), member("open", "codex")]
    aid = team("team", nodes, [{"from": "lead", "to": node["id"]} for node in nodes[1:]])
    entries = member_entries(chat_engine.overlay({"agentId": aid, "threadId": "t-team", "runtimeMode": "full-access"})["instructions"])
    assert {nid for nid, lines in entries.items() if "대상:" in lines} == {"fix", "read", "find", "open"}
    assert "isolated harness" in entries["iso"] and "network access off" in entries["offline"]
    assert "edits access" in entries["narrow"] and "read-only access (plan)" in entries["tight"]
    assert 'runtimeMode: "auto-accept-edits"' in entries["fix"] and 'interactionMode: "plan"' in entries["read"]
    # 조사는 계획이 아니라 결과다(D400) - plan 모드로 넘기면 계획서를 쓰고 페이지마다 사람에게 묻는다
    assert 'runtimeMode: "approval-required"' in entries["find"] and "interactionMode" not in entries["find"]
    # 셸이 없는 멤버라는 것을 리더가 알아야 Git 의 자료를 먼저 읽어 싣는다
    assert {nid for nid, lines in entries.items() if "명령을 돌리지 못한다" in lines} == {"read", "find"}
    # 정책의 권한은 리더의 상한이라 리더 스레드의 모드가 모든 하위 작업을 그 안에 둔다 - 편집 상한은 설치된 멤버도 지킨다. 읽기 전용은 아니다
    edits = team("edits-team", [member("lead", "reviewer"), member("open", "codex")], [{"from": "lead", "to": "open"}], policy={"permission": "edits"})
    plan = team("plan-team", [member("lead", "reviewer"), member("open", "codex"), member("read", "reader")],
                 [{"from": "lead", "to": "open"}, {"from": "lead", "to": "read"}], policy={"permission": "plan"})
    assert "대상:" in member_entries(chat_engine.find(edits).instructions)["open"]
    planned = member_entries(chat_engine.find(plan).instructions)
    assert "대상:" not in planned["open"] and "대상:" in planned["read"]


def test_a_secondary_engine_connection_sees_only_the_teams_allowed_to_it(root):
    """Codex 리뷰 P2 - 팀의 이름 · 설명 · 배역 · 멤버의 지시는 Nabla 자기 연결과, 사람이 그 팀을 허락한(`allow.teams`, D656) 다른 연결에만 간다.
    허락받지 않은 연결의 목록에는 그 줄이 없고 오버레이는 모르는 에이전트다(판 · 모델도 내지 않는다)."""
    custom("reviewer")
    shown = team("shown", [member("lead", "reviewer")])
    hidden = team("hidden", [member("lead", "reviewer")], description="Holds the private plan")
    tasks.put_connection("other-engine", {"kind": "local", "service": "other", "can": {"chat_engine": True, "delegate": False},
                                          "allow": {"teams": ["shown"]}})
    theirs = chat_engine.listing(conn_id="other-engine")
    assert {row["agentId"] for row in theirs["agents"] if row.get("kind") == "team"} == {shown}
    assert "reviewer" in {row["agentId"] for row in theirs["agents"]} and "private plan" not in json.dumps(theirs)
    ours = {row["agentId"] for row in chat_engine.listing(conn_id=chat_engine.CONNECTION_ID)["agents"]}
    assert {shown, hidden} <= ours and {shown, hidden} <= {row["agentId"] for row in chat_engine.listing()["agents"]}
    body = {"agentId": hidden, "threadId": "t-1", "revision": 3, "runtimeMode": "full-access"}
    refused = chat_engine.overlay(body, conn_id="other-engine")
    assert refused["refusal"]["code"] == "unknown_agent" and refused["instructions"] == "" and refused["revision"] == 3 and refused["model"] is None
    assert chat_engine.overlay({**body, "agentId": shown}, conn_id="other-engine")["refusal"] is None
    assert chat_engine.overlay(body, conn_id="nobody-engine")["refusal"]["code"] == "unknown_agent"          # 읽을 수 없는 연결은 하나도 보지 않는다
    assert chat_engine.overlay(body, conn_id=chat_engine.CONNECTION_ID)["refusal"] is None
    # 비용 문(4.3)도 같은 판정이다 - 그 연결로는 허락받지 않은 팀의 턴이 모르는 에이전트로 거절되고, 감사 줄에도 그렇게 남는다
    turn = {**BASE, "instanceId": chat_engine.instance_id(hidden), "agentId": hidden, "runtimeMode": "auto-accept-edits"}
    other = tasks.get_connection("other-engine")
    refused = spend_chat_engine.admit(other, turn)
    assert refused["decision"] == "refuse" and refused["reason"]["code"] == "unknown_agent"
    shown_turn = {**turn, "instanceId": chat_engine.instance_id(shown), "agentId": shown}
    assert spend_chat_engine.admit(other, shown_turn)["decision"] == "allow"
    assert spend_chat_engine.admit(tasks.get_connection(chat_engine.CONNECTION_ID) or CONN, turn)["decision"] == "allow"
    lines = _audit_rows(root, chat_engine.ENGINE_ADMISSION)
    assert any(row.get("agent") == hidden and row.get("decision") == "refuse" and row.get("connection") == "other-engine" for row in lines)


@pytest.mark.parametrize("teams", [7, "hidden", {"hidden": True}])
def test_a_malformed_allow_teams_hides_every_team_and_never_breaks_another_agent(root, teams):
    """Codex 리뷰 P2 - 손으로 고친 연결 문서의 `allow.teams` 가 목록이 아니면(수 · 글 · 객체) 그 연결은 팀을 하나도 보지 않는다(닫힌 쪽). 팀이 아닌
    에이전트의 목록 · `find` · 비용 문은 그 칸을 읽지 않고, 팀의 턴은 `TypeError` 없이 모르는 에이전트로 거절되어 감사 줄에 남는다."""
    custom("reviewer")
    enable("reviewer")
    hidden = team("hidden", [member("lead", "reviewer")])
    tasks.put_connection("odd-engine", {"kind": "local", "service": "other", "can": {"chat_engine": True, "delegate": False}, "allow": {}})
    path = tasks.connection_path("odd-engine")
    doc = json.loads(path.read_text(encoding="utf-8"))
    atomic_io.write_json(path, {**doc, "allow": {**doc.get("allow", {}), "teams": teams}})
    conn = tasks.get_connection("odd-engine")
    assert conn["allow"]["teams"] == teams
    listed = {row["agentId"] for row in chat_engine.listing(conn_id="odd-engine")["agents"]}
    assert "reviewer" in listed and hidden not in listed
    assert chat_engine.find("reviewer", conn_id="odd-engine") is not None and chat_engine.find(hidden, conn_id="odd-engine") is None
    turn = {**BASE, "instanceId": chat_engine.instance_id("reviewer"), "agentId": "reviewer", "runtimeMode": "auto-accept-edits"}
    assert spend_chat_engine.admit(conn, turn)["decision"] == "allow"
    refused = spend_chat_engine.admit(conn, {**turn, "instanceId": chat_engine.instance_id(hidden), "agentId": hidden})
    assert refused["decision"] == "refuse" and refused["reason"]["code"] == "unknown_agent"
    lines = _audit_rows(root, chat_engine.ENGINE_ADMISSION)
    assert any(row.get("agent") == hidden and row.get("decision") == "refuse" and row.get("connection") == "odd-engine" for row in lines)


def test_a_team_is_admitted_for_a_persons_turn_and_never_for_an_agents(root):
    custom("reviewer", engine={"submodel": "claude-sonnet-5-5"})
    aid = team("team", [member("lead", "reviewer"), member("fix", "codex")], [{"from": "lead", "to": "fix"}])
    assert _agent(aid, driver="claudeAgent")["decision"] == "allow"
    by_agent = _agent(aid, driver="claudeAgent", threadCreatedBy="agent", messageCreatedBy="agent", subagent=True)
    assert by_agent["decision"] == "refuse" and by_agent["reason"]["code"] == "not_delegatable"
    assert _agent(aid, driver="codex")["reason"]["code"] == "unknown_agent"
    assert _agent(aid, driver="claudeAgent", model="claude-opus-5-5")["reason"]["code"] == "model_not_allowed"
    caller = chat_engine.memory_caller(CONN, {"threadId": "t-team", "agentId": aid})
    assert caller.agent_id == aid and caller.read_only is False


def test_a_team_switch_turns_it_off_in_chat_and_never_lets_others_delegate_to_it(root):
    custom("reviewer")
    aid = team("team", [member("lead", "reviewer")])
    assert team_rows()[aid]["enabled"] is True                             # 줄이 없으면 켬이다
    off = chat_engine.set_switches(aid, {"enabled": False})
    assert off["enabled"] is False and off["refusal"]["code"] == "disabled"
    for body, code in (({"delegatable": True}, "not_delegatable"), ({"permissionCeiling": "full"}, "fixed_ceiling")):
        with pytest.raises(EngineError) as refused:
            chat_engine.set_switches(aid, body)
        assert refused.value.status == 409 and refused.value.code == code
    assert chat_engine.set_switches(aid, {"enabled": True})["refusal"] is None


@pytest.mark.parametrize("lead_extra,policy,code", [
    ({"harness_mode": "isolated"}, None, "isolated_harness"),
    ({"network": False}, None, "unsupported_fields"),
    ({}, {"network": False}, "unsupported_fields"),
    ({"mcp": ["missing-server"]}, None, "unsupported_fields"),
])
def test_a_lead_whose_limits_chat_cannot_hold_refuses_the_team(root, lead_extra, policy, code):
    custom("reviewer")
    aid = team("team", [member("lead", "reviewer", **lead_extra)], policy=policy)
    assert team_rows()[aid]["refusal"]["code"] == code
    with pytest.raises(EngineError) as refused:
        chat_engine.set_switches(aid, {"enabled": True})
    assert refused.value.status == 409


def test_the_team_ceiling_is_the_narrowest_of_the_lead_its_node_and_the_policy(root):
    custom("reviewer")
    enable("reviewer", ceiling="full")
    node_plan = team("node-plan", [member("lead", "reviewer", permission="plan")])
    policy_edits = team("policy-edits", [member("lead", "reviewer")], policy={"permission": "edits"})
    agy_plan = team("agy-plan", [member("lead", "agy", permission="plan")])
    agy_edits = team("agy-edits", [member("lead", "agy")])
    listed = team_rows()
    assert listed[node_plan]["runtimeModeCeiling"] == "approval-required"
    assert set(chat_engine.READ_ONLY_TOOLS) <= set(chat_engine.find(node_plan).disallowed)
    assert chat_engine.memory_caller(CONN, {"threadId": "t-plan", "agentId": node_plan}).read_only is True
    assert listed[policy_edits]["runtimeModeCeiling"] == "auto-accept-edits"
    assert listed[agy_plan]["refusal"]["code"] == "unsupported_ceiling"
    assert listed[agy_edits]["baseDriver"] == "antigravity" and listed[agy_edits]["refusal"] is None


def test_an_installed_leads_own_ceiling_holds_the_team(root):
    """Codex 리뷰 P1 - 설치된 리더의 `harness.permission` 도 팀 줄의 상한이다(러너처럼 손으로 적은 값도 얹는다 - `roster.permission_ceiling`). 그것을 버리면
    Antigravity 의 읽기 전용 거절(`unsupported_ceiling`)도 지나쳤다."""
    for aid in ("codex", "agy"):
        atomic_io.write_json(roster.agent_path(aid), {**roster.get_agent(aid), "harness": {"permission": "plan"}})
    codex_led = team("codex-led", [member("lead", "codex")])
    agy_led = team("agy-led", [member("lead", "agy")])
    listed = team_rows()
    assert listed[codex_led]["refusal"] is None and listed[codex_led]["runtimeModeCeiling"] == "approval-required"
    assert chat_engine.memory_caller(CONN, {"threadId": "t-plan", "agentId": codex_led}).read_only is True
    assert listed[agy_led]["refusal"]["code"] == "unsupported_ceiling"


def test_a_malformed_saved_team_is_refused_alone_and_never_breaks_the_listing(root):
    """Codex 리뷰 P2 - 손으로 고친 팀 파일의 칸이 꼴에 어긋나도(목록인 엣지 끝 · 목록인 노드 id · 모르는 권한 …) 그 팀만 거절되고 다른 에이전트 ·
    팀의 목록과 `find` 는 그대로다. 꼴이 어긋난 meta 칸은 없는 칸으로 읽는다(`storage.list_structures` 와 같다)."""
    custom("reviewer")
    enable("reviewer")
    good = team("good", [member("lead", "reviewer")])
    broken = {
        "edge-list": team("edge-list", [member("lead", "reviewer"), member("fix", "codex")], [{"from": ["lead"], "to": "fix"}]),
        "node-id": team("node-id", [{**member("lead", "reviewer"), "id": ["lead"]}]),
        "twin-ids": team("twin-ids", [member("lead", "reviewer"), member("lead", "codex")]),
        "loop-mark": team("loop-mark", [member("lead", "reviewer")], [{"from": "lead", "to": "lead", "max_iterations": "2"}]),
        "permission": team("permission", [member("lead", "reviewer", permission="readonly")]),
        "isolation": team("isolation", [member("lead", "reviewer", harness_mode=["isolated"])]),
        "policy": team("policy", [member("lead", "reviewer")], policy=["network", False]),
        "edge-no-to": team("edge-no-to", [member("lead", "reviewer")], [{"from": "lead"}]),
        "edge-empty": team("edge-empty", [member("lead", "reviewer")], [{"from": "", "to": "lead"}]),
    }
    for sid, graph in (("no-graph", None), ("list-graph", []), ("nodeless-graph", {"edges": []})):
        doc = {"meta": {"id": sid, "name": sid}, **({} if graph is None else {"graph": graph})}
        atomic_io.write_json(storage.structures_dir() / f"{sid}.json", doc)
        broken[sid] = chat_engine_leads.team_agent_id(sid)
    odd_meta = team("odd-meta", [member("lead", "reviewer")])
    path = storage.structures_dir() / "odd-meta.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    atomic_io.write_json(path, {**doc, "meta": {**doc["meta"], "group": ["Internal"], "name": 7}})
    listed = {row["agentId"]: row for row in chat_engine.listing()["agents"]}
    assert listed["reviewer"]["refusal"] is None and listed[good]["refusal"] is None
    for case, aid in broken.items():
        assert listed[aid]["refusal"]["code"] == "unreadable_team", case
        assert chat_engine.overlay({"agentId": aid, "threadId": "t-1", "runtimeMode": "full-access"})["refusal"]["code"] == "unreadable_team", case
    assert listed[odd_meta]["refusal"] is None and listed[odd_meta]["name"] == "odd-meta"
    assert chat_engine.find("reviewer").refusal is None and chat_engine.find(good).refusal is None


def test_a_team_without_an_agent_or_whose_lead_chat_cannot_run_is_refused(root):
    custom("grokker", model_id="grok-cli")
    empty = team("empty", [{"id": "gate", "kind": "human"}])
    grok = team("grok-led", [member("lead", "grokker")])
    ghost = team("ghost", [member("lead", "nobody")])
    listed = team_rows()
    assert listed[empty]["refusal"]["code"] == "no_lead" and listed[empty]["memberCount"] == 0
    assert listed[grok]["refusal"]["code"] == "unsupported_base"
    assert listed[ghost]["refusal"]["code"] == "unknown_lead"


def test_a_lead_on_an_unusable_account_folder_says_so_instead_of_an_unsupported_base(root):
    account("claude-team", root)
    path = storage.root() / "config" / "agent-accounts" / "claude-team.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["account"]["credentials_ref"] = str(root.parent / "elsewhere" / ".credentials.json")
    atomic_io.write_json(path, doc)
    aid = team("team", [member("lead", "claude-team")])
    assert team_rows()[aid]["refusal"]["code"] == "account_unavailable"

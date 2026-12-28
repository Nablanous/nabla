"""계정 폴더가 없는 CLI 로 도는 특화 에이전트 — Antigravity(D847)의 모델의 두 이름, 만들기, 권한, 다른 바탕이 없을 때의 대신과, DeepSeek(D880)의 띄우는 명령, 시작할 수
없는 까닭, 사람만 시작한다는 것, 읽기 전용, 도구의 명령, 계정 옮기기.

모델 이름은 지어낸 목록(`ROW`)이거나 그날의 카탈로그에서 읽은 것이다 — 이름이 갈려도 시험을 고치지 않는다. DeepSeek 의 세계는 `_chat_engine_world.deepseek_pc` 이고 엔진 ·
dsh · Node 는 뜨지 않는다. 플러그인이 지침과 읽기 전용을 정말 거는지는 `test_harness_patches` 가 잰다.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

from backend import (app_connections, app_delivery, audit, availability, chat_engine, chat_engine_apps, chat_engine_leads, chat_engines, chat_harness_agents,
                     engine_threads, harness_acp, permissions, roster, spend_chat_engine, storage, tasks)
from backend.chat_engine import EngineError
from backend.ready_teams import add as adding
from backend.ready_teams.fit import Fit, fit
from backend.ready_teams.members import BY_ID, MEMBERS

from _chat_engine_world import (DEEPSEEK_KEY as KEY, custom, deepseek_engine as engine, deepseek_pc, engine_connection, save_deepseek_key as save_key, world)
from _engine_fake import write_record
from _fake_harness import on_path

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


# ── DeepSeek: 만들기와 목록의 줄(D880) ───────────────────────────────────────
FLASH, PRO = "deepseek-official/deepseek-flash", "deepseek-official/deepseek-v4-pro"
ONLY_YOU = {"code": "unsupported_base", "message": "Only you can start a chat with this agent for now."}
ORIGIN = "http://127.0.0.1:8000"
PERSON_ONLY = {"code": "not_delegatable", "message": "Only a person can start Bug hunter.",
               "hint": "Write to it in Chat: other agents, routines and scheduled prompts can't use it yet."}


@pytest.fixture
def pc(tmp_path, monkeypatch):
    return deepseek_pc(tmp_path, monkeypatch)


def build(name="Bug hunter", **body) -> dict:
    return chat_engine.create_agent({"name": name, "baseAgent": "deepseek", "instructions": "You find bugs.", **body})


def row_of(aid="bug_hunter") -> dict:
    return next(row for row in chat_engine.listing()["agents"] if row["agentId"] == aid)


def overlay(aid="bug_hunter", **more) -> dict:
    row = row_of(aid)
    return chat_engine.overlay({"agentId": aid, "revision": row["revision"], "threadId": "t-1", "instanceId": row["instanceId"], "model": row["model"],
                                "runtimeMode": "approval-required", "cwd": "C:/work/repo", **more}, conn_id=chat_engine.CONNECTION_ID, control_plane=ORIGIN)


def test_an_agent_built_on_deepseek_gets_its_own_instance_and_the_command(pc):
    made = build(model=PRO, effort="max", permissionCeiling="edits")
    assert (made["instanceId"], made["baseDriver"], made["harness"]) == ("nabla-bug_hunter", "acpRegistry", "dsh")
    assert (made["model"], made["allowedModels"], made["effort"], made["runtimeModeCeiling"], made["refusal"]) == (PRO, [PRO], "max", "auto-accept-edits", None)
    assert (made["baseAgentId"], made["baseAgentName"], made["enabled"], made["delegatable"]) == ("deepseek", "DeepSeek", True, False)
    row = row_of()
    assert row["launch"] == harness_acp.launch(harness_acp.HARNESSES["dsh"]) and row["homePath"] is None
    assert KEY not in json.dumps(chat_engine.listing()) and row["revision"] == row_of()["revision"]
    stored = roster.get_agent("bug_hunter")
    assert (stored["engine"], stored["harness"]["effort"], stored["runtime"]) == ({"model_id": "dsh-acp", "submodel": PRO}, "max", "cli")


def test_the_page_never_gets_the_command(pc):
    """명령에는 이 PC 의 경로가 들었고 화면은 그것을 쓰지 않는다 - 엔진의 목록에만 있다."""
    assert "launch" not in build() and "launch" not in chat_engine.owner_view("bug_hunter")
    assert all("launch" not in row for row in chat_engine.owner_listing()["agents"]) and "launch" in row_of()


def test_no_model_leaves_it_to_the_harness(pc):
    for ident, asked in enumerate(({}, {"model": "agent-default"})):
        made = build(name=f"Plain {ident}", **asked)
        assert (made["model"], made["allowedModels"], made["effort"], made["refusal"]) == (None, [], None, None)
    doc = {"engine": {"model_id": "dsh-acp", "submodel": "agent-default"}}                     # 손으로 적은 편 - 엔진에 모델 이름으로 보내지 않는다
    assert chat_engine._model_of(doc, roster.model_row("dsh-acp")) == (None, None)


@pytest.mark.parametrize("said", [PRO, "deepseek-v4-pro", " DeepSeek V4 Pro ", PRO.upper()])
def test_the_model_may_be_named_as_people_do_and_the_row_names_it_so(pc, said):
    """다른 에이전트의 제안은 하네스가 부르는 이름을 모른다. 저장되는 것은 늘 목록의 이름이고, 화면은 첫 세션을 열기 전에도 사람이 아는 이름을 말한다."""
    made = build(model=said, effort="low")
    assert (made["model"], made["modelLabel"], made["effort"], made["refusal"]) == (PRO, "DeepSeek V4 Pro", "low", None)
    assert roster.get_agent("bug_hunter")["engine"]["submodel"] == PRO
    assert build(name="Quick one", model="deepseek-flash")["modelLabel"] == "DeepSeek V4.1 Flash" and build(name="Plain")["modelLabel"] is None


@pytest.mark.parametrize(("wrong", "says"), [
    ({"model": "deepseek-r9"}, "model is not in the model catalog"), ({"model": PRO, "effort": "medium"}, "effort levels"), ({"effort": "high"}, "effort levels"),
    ({"model": "not a name"}, "model must be a model name"),
    ({"delegatable": True}, "Other agents can't hand work to Bug hunter yet. It runs on your DeepSeek API key"),
])
def test_what_it_cannot_do_is_refused_and_nothing_is_kept(pc, wrong, says):
    with pytest.raises(EngineError) as refused:
        build(**wrong)
    assert refused.value.status == 400 and says in refused.value.message
    assert roster.get_agent("bug_hunter") is None and "bug_hunter" not in chat_engine.read_settings()


def test_nabla_uses_the_persons_key_only_when_they_name_it(pc):
    """쓴 만큼 돈이 나가는 바탕이다 - 비서가 기반을 말하지 않고 청한 에이전트, 한도에 닿은 에이전트의 다음 자리로 스스로 고르지 않는다."""
    assert "deepseek" not in (*chat_engine.build_bases(), *chat_engine.spare_bases()) and chat_harness_agents.DRIVER not in chat_engine.OVERLAY_BASE_DRIVERS
    assert chat_engine.base_for(None, None)[0] != "deepseek" and chat_engine.base_for("deepseek", None) == ("deepseek", "dsh-acp")
    with pytest.raises(EngineError):
        chat_engine.base_for(None, "dsh-acp")


def test_a_registration_of_an_older_nabla_is_held_like_a_new_one(pc):
    """0.7.6 까지는 팀에서 돌지 않아 권한을 `unenforced` 로 적어 두었다. 화면과 위임의 자동 수락은 적힌 말이 아니라 지금 거는 것을 읽는다."""
    build()
    for agent in ("deepseek", "bug_hunter"):
        assert roster.get_agent(agent)["capabilities"]["permission"] == "enforced", agent
        roster.save_agent({**roster.get_agent(agent), "capabilities": {**roster.get_agent(agent)["capabilities"], "permission": "unenforced"}})
        old = roster.get_agent(agent)
        assert old["capabilities"]["permission"] == "unenforced" and roster.with_harness(old)["capabilities"]["permission"] == "enforced", agent
        assert roster.permission_enforced(old) and tasks._auto_accept_enforced(agent) and tasks.unenforced_nodes([{"agent_ref": agent}], "plan", strict=True) == [], agent


# ── 시작할 수 없는 PC ───────────────────────────────────────────────────────
def test_what_stops_deepseek_stops_the_agent_and_clears_by_itself(pc, monkeypatch):
    build()

    def said():
        view = chat_engine.owner_view("bug_hunter")
        assert view["eligibility"]["eligible"] is True                                         # 에이전트의 잘못이 아니다 - 지우거나 다시 만들라고 하지 않는다
        assert overlay()["refusal"] == view["refusal"]
        return (view["refusal"] or {}).get("code"), (view["refusal"] or {}).get("message")

    save_key(pc, "")
    assert said() == ("key_missing", "Add your DeepSeek API key before using it in Chat.")
    save_key(pc)
    assert said() == (None, None)
    monkeypatch.setattr(harness_acp, "_node_version", lambda node, environ=None: (20, 1, 0))
    assert said()[0] == "cannot_start" and "Node.js" in said()[1]
    on_path(monkeypatch)
    assert said()[0] == "not_installed"


def test_turning_deepseek_off_in_the_hub_stops_the_agent_and_its_chat_switch_does_not(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    build()
    chat_engines.set_switch("hub-deepseek", {"enabled": False})
    assert row_of()["refusal"] is None
    roster.save_agent({**roster.get_agent("deepseek"), "enabled": False})
    assert row_of()["refusal"]["code"] == "unsupported_base" and "turned off" in row_of()["refusal"]["message"]


def test_the_setup_is_asked_once_for_all_agents(pc, monkeypatch):
    for ident in range(3):
        build(name=f"Helper {ident}")
    asked = []
    monkeypatch.setattr(chat_engines, "setup_refusal", lambda doc: asked.append(doc["id"]))
    chat_engine.engine_agents()
    assert asked == ["deepseek"]


# ── 사람만 시작한다 ─────────────────────────────────────────────────────────
def test_neither_nabla_nor_another_agent_starts_it(pc):
    build(permissionCeiling="edits")
    assert engine_threads.target_for("bug_hunter") == (None, ONLY_YOU)
    row = next(row for row in engine_threads.candidates() if row["id"] == "bug_hunter")
    assert (row["providerName"], row["refusal"], row["_target"]) == ("DeepSeek", ONLY_YOU, None)
    with pytest.raises(EngineError) as refused:
        chat_engine.set_switches("bug_hunter", {"delegatable": True})
    assert (refused.value.status, refused.value.code) == (409, "not_delegatable") and "DeepSeek API key" in refused.value.message
    chat_engine.write_setting("bug_hunter", delegatable=True)                                  # 전에 켜 둔 스위치가 남아 있어도 목록의 줄은 꺼짐이다
    assert row_of()["delegatable"] is False


def test_teams_and_routines_run_it_but_a_team_in_chat_cannot_hand_it_work(pc):
    """저장한 팀과 루틴은 Nabla 의 러너가 돌리고 요청마다 비용 문을 지난다. Chat 의 팀은 채팅 엔진이 일을 맡기므로 사람이 시작하지 않은 턴이고, 그 턴의 값은 미리 잡지 못한다."""
    build(permissionCeiling="edits")
    assert availability._cli_declaration_block(roster.model_entry(roster.get_agent("bug_hunter"))) == ""
    members = chat_engine_leads._Members({}, {"bug_hunter": chat_engine.find("bug_hunter")})
    assert members.target({"id": "n", "agent_ref": "bug_hunter"}, {}, None)[2] == "only a person can start it for now"
    view = chat_engine_leads._lead_view({"id": "lead", "agent_ref": "bug_hunter"}, {}, {row["id"]: row for row in roster.model_rows()},
                                        {"bug_hunter": chat_engine.find("bug_hunter")})
    assert view["structural"] == chat_engine_leads._unsupported_lead()


def turn(**changes) -> dict:
    return {"phase": "turn.start", "threadId": "t-1", "runId": "r-1", "attemptId": "a-1", "instanceId": "nabla-bug_hunter", "driver": "acpRegistry",
            "agentId": "bug_hunter", "model": PRO, "homePath": None, "envNames": [], "transport": "cli", "runtimeMode": "approval-required",
            "threadCreatedBy": "user", "threadCreationSource": "web", "messageCreatedBy": "user", "messageCreationSource": "web", "subagent": False,
            "parentThreadId": None, **changes}


@pytest.mark.parametrize(("changes", "code"), [
    ({}, None), ({"subagent": True}, "not_delegatable"), ({"messageCreatedBy": "agent", "messageCreationSource": "mcp"}, "not_delegatable"),
    ({"threadCreatedBy": "agent", "threadCreationSource": "mcp"}, "not_delegatable"), ({"runtimeMode": "full-access"}, "runtime_mode_above_ceiling"),
    ({"runtimeMode": None}, "runtime_mode_above_ceiling"), ({"model": FLASH}, "model_not_allowed"), ({"agentId": None}, "unknown_agent"),
    ({"driver": "claudeAgent"}, "unknown_agent"),
])
def test_every_turn_is_checked_and_recorded_as_paid_with_the_key(pc, monkeypatch, changes, code):
    build(model=PRO, permissionCeiling="edits")
    chat_engine.write_setting("bug_hunter", delegatable=True)
    engine_connection()
    written = []
    monkeypatch.setattr(audit, "record", lambda kind, summary, **fields: written.append(fields["detail"]))
    answer = spend_chat_engine.admit({"id": chat_engine.CONNECTION_ID}, turn(**changes))
    assert (answer["reason"] or {}).get("code") == code and (answer["decision"] == "allow") is (code is None)
    if code == "not_delegatable":
        assert answer["reason"] == PERSON_ONLY
    [detail] = written
    paid = changes.get("driver") is None
    assert (detail["billingClass"], detail.get("meteredBy")) == (("metered", "harness_key") if paid else ("subscription", None))


def test_what_comes_by_itself_never_uses_the_persons_key(pc):
    """예약 · webhook 의 배달과 Routine 의 걸음은 사람의 도장을 단다. 기본 DeepSeek 채팅과 같은 규칙이고, 사람이 Chat 에 쓴 말은 그 대화에서도 지난다."""
    build(model=PRO, permissionCeiling="edits")
    chat_engine.write_setting("bug_hunter", delegatable=True)

    def reason(**changes):
        return spend_chat_engine.decide(spend_chat_engine.admission_request(turn(**changes)))["reason"]

    assert reason(messageId="scheduled-task-message:daily:1:schedule") == PERSON_ONLY
    record = write_record(caller_kind="routine", caller_key="tidy-up", sender="person")
    there = {"threadId": record["thread_id"], "threadCreationSource": "server"}
    assert reason(**there, messageCreationSource="server", messageId=record["dispatches"][0]["message_id"]) == PERSON_ONLY
    assert reason(**there, messageId="typed") is None
    # 조직 메시지는 비용 문이 사람의 것과 가르지 못해, 보내는 쪽이 이 이름을 말하며 거절한다
    assert chat_engines.persons_only("nabla-bug_hunter", "acpRegistry") == "this agent"
    assert chat_engines.persons_only("nabla-claudish", "claudeAgent") is None


# ── 지침 · 읽기 전용 · 도구 ─────────────────────────────────────────────────
def test_the_overlay_says_whether_the_agent_may_only_read(pc):
    """plan · research 와 "늘 묻는다" 는 엔진의 모드가 같다(approval-required) - 무엇이 읽기 전용인지는 `readOnly` 가 말하고, 바꾸면 판이 바뀐다."""
    build(permissionCeiling="plan")
    first = overlay()
    assert (first["readOnly"], first["runtimeModeCeiling"], first["refusal"]) == (True, "approval-required", None)
    assert first["instructions"].endswith("You find bugs.") and (first["mcpServers"], first["disallowedTools"]) == ({}, [])
    chat_engine.set_switches("bug_hunter", {"permissionCeiling": "edits", "runtimeModeCeiling": "approval-required"})
    second = overlay()
    assert (second["readOnly"], second["runtimeModeCeiling"]) == (False, "approval-required") and second["revision"] != first["revision"]
    custom("claudish")
    chat_engine.write_setting("claudish", enabled=True, ceiling="plan")
    assert "readOnly" not in overlay("claudish")                                              # 다른 기반의 답은 그대로다


def register(root, **rows) -> None:
    table = [{"id": sid, "name": row.pop("name", sid), "transport": "stdio", "enabled": True, "env": {}, "secret_env": [], "args": [], **row} for sid, row in rows.items()]
    (root / "registry" / "mcp.json").write_text(json.dumps(table), encoding="utf-8")


def test_a_tool_is_started_by_its_full_path_and_a_missing_one_is_named_first(pc, tmp_path, monkeypatch):
    program = tmp_path / ("notes.exe" if os.name == "nt" else "notes")
    program.write_text("", encoding="utf-8")
    register(pc, notes={"name": "Team notes", "command": "notes", "args": ["--serve"]}, here={"command": sys.executable, "args": ["-V"]})
    build(mcp=["notes", "here"])
    refusal = overlay()["refusal"]
    assert refusal == {"code": "unsupported_fields", "message": "Team notes needs notes, which Nabla can't start here. Install it or remove the tool."}
    assert row_of()["refusal"] is None                                                        # 목록은 프로그램을 찾지 않는다 - 엔진이 몇 초마다 읽는다
    monkeypatch.setattr(harness_acp, "which", lambda name: str(program) if name == "notes" else None)
    got = overlay()
    assert got["refusal"] is None and got["mcpServers"]["notes"] == {"type": "stdio", "command": str(program), "args": ["--serve"], "env": {}}
    assert got["mcpServers"]["here"]["command"] == sys.executable
    register(pc, notes={"command": "./notes"}, here={"command": sys.executable})
    assert overlay()["refusal"]["code"] == "unsupported_fields"                               # 작업 폴더의 파일일 수 있는 이름은 찾지 않는다


def test_the_apps_relay_comes_beside_the_tools(pc):
    build(permissionCeiling="edits")
    app_connections.add({"app": "filesystem", "agents": ["bug_hunter"]})
    got = overlay()
    assert set(got["mcpServers"]) == {"nabla-apps"} and os.path.isabs(got["mcpServers"]["nabla-apps"]["command"]) and got["allowedTools"] == []
    reach = chat_engine_apps.chat_reach(roster.get_agent("bug_hunter"), chat_engine_apps.engine_index())
    assert reach["reachable"] is True and reach["delivery"]["name"] == "Chat (DeepSeek)"
    assert app_delivery.chat_key({"baseDriver": "acpRegistry", "harness": "dsh"}) in app_delivery.CHAT
    assert app_delivery.chat_public(app_delivery.chat_key({"baseDriver": "acpRegistry"})) is None    # 어느 하네스인지 모르면 닿는다고 하지 않는다


# ── 계정 옮기기 ─────────────────────────────────────────────────────────────
def test_an_agent_moves_to_deepseek_and_back(pc):
    made = chat_engine.create_agent({"name": "Bug hunter", "baseAgent": "claude", "instructions": "You find bugs.", "model": "claude-opus-5-5", "permissionCeiling": "plan"})
    assert made["baseDriver"] == "claudeAgent"
    there = chat_engine.set_switches("bug_hunter", {"baseAgent": "deepseek", "model": FLASH, "effort": "low"})
    assert (there["baseDriver"], there["model"], there["effort"], there["permissionCeiling"], there["refusal"]) == ("acpRegistry", FLASH, "low", "plan", None)
    assert overlay()["readOnly"] is True
    back = chat_engine.set_switches("bug_hunter", {"baseAgent": "claude", "model": "claude-opus-5-5"})
    assert (back["baseDriver"], back["model"], back.get("harness"), back["refusal"]) == ("claudeAgent", "claude-opus-5-5", None, None)


def test_an_agent_that_takes_work_from_others_says_so_before_it_moves(pc):
    """옮기면 다른 에이전트의 일을 받지 못하게 된다 - 조용히 빼지 않는다."""
    chat_engine.create_agent({"name": "Bug hunter", "baseAgent": "claude", "instructions": "You find bugs.", "delegatable": True})
    before = roster.get_agent("bug_hunter")
    with pytest.raises(EngineError) as refused:
        chat_engine.set_switches("bug_hunter", {"baseAgent": "deepseek", "model": FLASH})
    assert (refused.value.status, refused.value.code) == (409, "not_delegatable")
    assert refused.value.message == "DeepSeek can't take work from other agents yet. Turn off Allow delegation first, or choose another provider"
    assert roster.get_agent("bug_hunter") == before and storage.root()
    chat_engine.set_switches("bug_hunter", {"delegatable": False})
    assert chat_engine.set_switches("bug_hunter", {"baseAgent": "deepseek", "model": FLASH})["harness"] == "dsh"

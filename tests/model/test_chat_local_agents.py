"""이 PC 의 모델로 도는 에이전트의 Chat 몫 - 만들기 · 목록의 줄 · 오버레이 · 비용 문 · 지우기(실 네트워크 0)."""
from __future__ import annotations

import json

import pytest

from backend import atomic_io, chat_engine, chat_engine_apps, engine_threads, roster, skill_store, spend_chat_engine, storage, studio_tools
from backend.chat_engine import EngineError

from _chat_engine_world import custom, skill, world
from _local_servers import LABS, OLLAMA, install, labs_doc

USE = {"kind": "agent", "title": "Ticket helper", "summary": "Answers questions about tickets.", "instructions": "Answer in one line."}


@pytest.fixture
def servers(tmp_path, monkeypatch):
    world(tmp_path, monkeypatch)
    fake = install(monkeypatch)
    fake.labs = [{**labs_doc(), "use": USE}]
    return fake


def ref(fake) -> str:
    return "labs:" + fake.labs[0]["endpoint_id"]


def make(model: str = "ollama:local-writer:4b", **fields) -> dict:
    return chat_engine.create_agent({"id": "writer", "name": "Writer", "localModel": model, **fields})


def listed(aid: str = "writer") -> dict:
    return next(row for row in chat_engine.listing()["agents"] if row["agentId"] == aid)


def overlay(aid: str = "writer", **fields) -> dict:
    return chat_engine.overlay({"agentId": aid, "revision": 1, "threadId": "t-1", "instanceId": chat_engine.instance_id(aid),
                                "model": listed(aid)["model"], "runtimeMode": "approval-required", "cwd": "C:/work/repo", **fields})


def model_rows() -> dict[str, dict]:
    return {row["id"]: row for row in storage.read_model_rows()}


def leftovers(aid: str = "writer") -> list[str]:
    """만들다 멈춘 자리에 남은 것."""
    return [name for name, there in (("roster", roster.exists(aid)), ("model", aid in model_rows()), ("setting", aid in chat_engine.read_settings()),
                                     ("soul", (storage.registry_dir() / "souls" / f"{aid}.md").exists())) if there]


# ── 만들기 ───────────────────────────────────────────────────────────────────
def test_a_labs_model_becomes_an_agent_with_the_words_written_in_labs(servers):
    """모델 하나만 고르면 된다 - 이름 · 설명 · 지시문은 Labs 가 그 모델에 적은 것이다."""
    made = chat_engine.create_agent({"localModel": ref(servers)})
    assert (made["agentId"], made["name"], made["description"]) == ("ticket_helper", "Ticket helper", "Answers questions about tickets.")
    assert made["refusal"] is None and made["eligibility"]["inChat"] is True and made["enabled"] is True
    endpoint = servers.labs[0]["endpoint_id"]
    assert (made["baseDriver"], made["homePath"], made["serverUrl"]) == ("localModel", None, f"{LABS}/published/v1/endpoints")
    assert (made["model"], made["allowedModels"], made["modelLabel"]) == (endpoint, [endpoint], "Ticket helper")
    row = next(r for r in engine_threads.candidates() if r["id"] == "ticket_helper")                 # 터미널의 상대 목록도 그 모델을 이름으로 부른다
    assert (row["driver"], row["model"], row["modelLabel"], row["refusal"]) == ("localModel", endpoint, "Ticket helper", None)
    assert "Answer in one line." in overlay("ticket_helper")["instructions"]
    # 팀 실행은 같은 id 의 모델 행에서 주소를 읽는다
    doc, row = roster.get_agent("ticket_helper"), model_rows()["ticket_helper"]
    assert roster.agent_class(doc) == roster.CUSTOM and doc["runtime"] == "openai_compat" and roster.validate_agent(doc) == []
    assert row["api"] == {"format": "openai_compat", "base_url": servers.labs[0]["base_url"], "api_key_env": None, "model": servers.labs[0]["model_name"],
                          "weights_digest": servers.labs[0]["pin"]["weights_digest"], "base_model": servers.labs[0]["pin"]["base_model"]}
    assert roster.model_entry(doc)["api"]["base_url"] == servers.labs[0]["base_url"]


def test_the_face_of_a_labs_model_follows_where_the_model_came_from(servers):
    """얼굴의 작은 로고는 모델의 이름에서 고른다(D810) - Labs 의 이름은 `labs:ep_…` 라 아무것도 말하지 않으므로 온 곳을 함께 적어 둔다. 저장은 그 파생 칸을 쓰지 않는다."""
    chat_engine.create_agent({"localModel": ref(servers)})
    shown = roster.with_harness(roster.get_agent("ticket_helper"))
    assert shown["local_model"] == servers.labs[0]["pin"]["base_model"]
    roster.save_agent(shown)
    assert not {"local_model", "on_local_model"} & set(roster.get_agent("ticket_helper"))


def test_an_ollama_model_runs_under_its_own_name(servers):
    made = make(instructions="Write plainly.", effort="low")
    assert (made["model"], made["serverUrl"], made["effort"], made["refusal"]) == ("local-writer:4b", f"{OLLAMA}/v1", "low", None)
    assert model_rows()["writer"]["efforts"] and "weights_digest" not in model_rows()["writer"]["api"]


@pytest.mark.parametrize("fields,said", [
    ({"baseAgent": "claude"}, "takes no baseAgent"), ({"mcp": ["files"]}, "takes no baseAgent"), ({"studioToolIds": ["x"]}, "takes no baseAgent"),
    ({"effort": "xhigh"}, "effort is not one of"), ({"localModel": "ollama:gone"}, "no longer in Ollama"), ({"localModel": "gpt"}, "Name a local model"),
    ({"localModel": "lmstudio:local-writer"}, "LM Studio isn't running"), ({"localModel": None}, "Name a local model"),
])
def test_a_request_nabla_cannot_run_makes_nothing(servers, fields, said):
    with pytest.raises(EngineError) as refused:
        make(**fields)
    assert refused.value.status == 400 and said in refused.value.message
    assert leftovers() == []


def test_a_model_that_only_does_one_job_is_offered_as_a_tool_instead(servers):
    servers.ollama = [{"name": "nomic-embed-text"}]
    servers.shows = {"nomic-embed-text": {"capabilities": ["embedding"]}}
    with pytest.raises(EngineError, match="Use it as a tool instead"):
        make("ollama:nomic-embed-text")


def test_an_id_that_names_another_model_is_never_overwritten(servers):
    storage.save_model({"id": "writer", "name": "Someone's model", "interface": "api", "provider": "external",
                        "submodels": ["other"], "api": {"format": "openai_compat", "base_url": f"{OLLAMA}/v1", "model": "other"}})
    with pytest.raises(EngineError) as taken:
        make()
    assert taken.value.status == 409 and model_rows()["writer"]["name"] == "Someone's model"
    made = chat_engine.create_agent({"name": "Writer", "localModel": "ollama:local-writer:4b"})        # id 를 고르지 않으면 비켜 간다
    assert made["agentId"] == "writer-2"


@pytest.mark.parametrize("step", ["save_model", "save_agent"])
def test_a_create_that_fails_takes_back_everything_it_wrote(servers, monkeypatch, step):
    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(storage if step == "save_model" else roster, step, fail)
    with pytest.raises(EngineError) as failed:
        make(instructions="Write plainly.")
    assert failed.value.status == 503 and "nothing was kept" in failed.value.message
    assert leftovers() == []


def test_deleting_the_agent_takes_its_model_row_unless_another_agent_uses_it(servers):
    make()
    roster.delete_agent("writer")
    assert leftovers() == []
    make()
    custom("second", model_id="writer", runtime="openai_compat", engine={"model": "local-writer:4b"}, harness_mode=None)
    roster.delete_agent("writer")
    assert leftovers() == ["model"]


# ── 모델 바꾸기 ───────────────────────────────────────────────────────────────
def test_an_agent_moves_to_another_model_and_keeps_the_rest(servers):
    """다시 학습한 모델은 Labs 의 새 끝점이다 - 지시문 · 스킬 · 도구 · 권한을 붙인 에이전트를 처음부터 다시 만들게 하지 않는다."""
    skill("house_style", title="House style")
    made = make(instructions="Write plainly.", skills=["house_style"], effort="low", permissionCeiling="plan", delegatable=True)
    studio_tools.save("sorter", studio_tools.ToolCreate(id="sorter", name="Sorter", description="Sorts a message.", operation="model",
                                                        model="ollama:local-writer:4b", expression="One code.", target_agent_id="writer"))
    servers.labs = [{**labs_doc(thinking=False), "use": USE}]
    moved = chat_engine.set_switches("writer", {"localModel": ref(servers)})
    endpoint = servers.labs[0]["endpoint_id"]
    assert (moved["model"], moved["modelLabel"], moved["serverUrl"], moved["effort"]) == (endpoint, "Ticket helper", f"{LABS}/published/v1/endpoints", None)
    for key in ("name", "description", "permissionCeiling", "delegatable", "enabled", "refusal"):
        assert moved[key] == made[key], key
    said = overlay()
    assert "Write plainly." in said["instructions"] and "House style" in said["instructions"] and [tool["id"] for tool in said["tools"]] == ["sorter"]
    doc, row = roster.get_agent("writer"), model_rows()["writer"]
    assert (doc["engine"], row["submodels"]) == ({"model_id": "writer", "model": servers.labs[0]["model_name"]}, [servers.labs[0]["model_name"]])
    assert row["api"]["weights_digest"] == servers.labs[0]["pin"]["weights_digest"] and "efforts" not in row
    # 가중치가 바뀐 모델도 이 길로 다시 고른다. 새 모델이 받는 effort 는 남는다
    roster.save_agent({**doc, "harness": {**doc["harness"], "effort": "low"}})
    servers.labs = [labs_doc(8, weights="sha256:" + "9" * 64)]
    assert overlay()["refusal"]["code"] == "model_unavailable"
    assert chat_engine.set_switches("writer", {"localModel": ref(servers)})["effort"] == "low"
    assert overlay()["refusal"] is None


@pytest.mark.parametrize("body,said", [
    ({"localModel": "ollama:gone"}, "no longer in Ollama"), ({"localModel": None}, "Name a local model"),
    ({"localModel": "ollama:local-writer:4b", "enabled": False}, "separately"),
])
def test_a_model_change_nabla_cannot_make_leaves_the_agent_alone(servers, body, said):
    make(ref(servers))
    before = (listed(), model_rows(), roster.get_agent("writer"))
    with pytest.raises(EngineError) as refused:
        chat_engine.set_switches("writer", body)
    assert refused.value.status == 400 and said in refused.value.message
    assert (listed(), model_rows(), roster.get_agent("writer")) == before


def test_only_an_agent_on_a_model_here_changes_its_model_this_way(servers):
    custom("reviewer", model_id="claude-code")
    with pytest.raises(EngineError) as refused:
        chat_engine.set_switches("reviewer", {"localModel": ref(servers)})
    assert refused.value.status == 400 and "reviewer" not in model_rows()


def test_a_model_another_agent_shares_is_not_changed_under_it(servers):
    make()
    custom("second", model_id="writer", runtime="openai_compat", engine={"model": "local-writer:4b"}, harness_mode=None)
    before = model_rows()
    for aid in ("writer", "second"):                # second 는 제 id 의 행이 없으니 새 행을 받는다
        if aid == "writer":
            with pytest.raises(EngineError) as shared:
                chat_engine.set_switches(aid, {"localModel": ref(servers)})
            assert shared.value.status == 409 and model_rows() == before
        else:
            assert chat_engine.set_switches(aid, {"localModel": ref(servers)})["modelLabel"] == "Ticket helper"
    assert model_rows()["writer"] == before["writer"] and roster.get_agent("second")["engine"]["model_id"] == "second"


def test_a_model_change_that_fails_puts_the_old_model_back(servers, monkeypatch):
    make(instructions="Write plainly.")
    before = (model_rows(), roster.get_agent("writer"))

    def fail(*args, **kwargs):
        raise ValueError("no")

    monkeypatch.setattr(roster, "save_agent", fail)
    with pytest.raises(EngineError):
        chat_engine.set_switches("writer", {"localModel": ref(servers)})
    assert (model_rows(), roster.get_agent("writer")) == before


# ── 목록의 줄과 오버레이 ──────────────────────────────────────────────────────
def test_a_new_labs_revision_is_still_the_same_model(servers):
    make(ref(servers))
    endpoint = servers.labs[0]["endpoint_id"]
    for name in (endpoint, f"labs:{endpoint}@r7", f"labs:{endpoint}@r8"):
        assert overlay(model=name)["refusal"] is None, name
    for name in ("labs:ep_ffffffffffffffff@r7", "cad-qwen-4b@r7", "local-writer:4b"):
        refusal = overlay(model=name)["refusal"]
        assert refusal == {"code": "model_not_allowed", "message": "Writer runs only on Ticket helper."}, name
    servers.labs = [labs_doc(9)]
    assert overlay()["refusal"] is None


@pytest.mark.parametrize("labs,said", [
    ([labs_doc(8, weights="sha256:" + "9" * 64)], "This model was replaced in Labs. Choose it again."),
    ([], "This model isn't turned on in Labs. Turn it on there, or choose another one."),
    (None, "This model isn't turned on in Labs. Turn it on there, or choose another one."),
], ids=["other weights", "gone", "labs is off"])
def test_a_chat_does_not_start_on_a_model_that_is_not_the_chosen_one(servers, labs, said):
    make(ref(servers))
    servers.labs = labs
    answer = overlay()
    assert (answer["refusal"], answer["instructions"]) == ({"code": "model_unavailable", "message": said}, "")
    assert listed()["refusal"] is None          # 목록은 서버에 묻지 않는다 - 켜지면 다시 고르지 않아도 돈다


@pytest.mark.parametrize("ceiling,gone", [("plan", True), ("research", True), ("edits", False), ("full", False)])
def test_a_read_only_agent_gets_no_tool_that_writes(servers, ceiling, gone):
    made = make(permissionCeiling=ceiling)
    assert made["disallowedTools"] == (["write_file", "edit_file", "run_command"] if gone else [])
    assert overlay()["disallowedTools"] == made["disallowedTools"]


def test_skills_reach_the_instructions(servers):
    skill("house_style", title="House style")
    make(instructions="Write plainly.", skills=["house_style"])
    said = overlay()["instructions"]
    assert "Write plainly." in said and "House style" in said


def test_attached_tools_become_functions_of_their_own(servers):
    """작은 모델은 도구를 찾아 읽고 부르는 두 걸음을 잘 해내지 못한다 - 붙인 도구를 하나씩 바로 부르게 한다."""
    make()
    before = listed()["revision"]
    studio_tools.save("sorter", studio_tools.ToolCreate(id="sorter", name="Sorter", description="Sorts a message.", operation="model",
                                                        model="ollama:local-writer:4b", expression="One code.", target_agent_id="writer"))
    studio_tools.save("greeting", studio_tools.ToolCreate(id="greeting", name="Greeting", description="Greets.", operation="template",
                                                          expression="Hello {{name}} from {{city}}", target_agent_id="writer"))
    got = overlay()
    assert [(tool["id"], tool["name"], tool["description"], tool["parameters"]["required"]) for tool in got["tools"]] == [
        ("greeting", "Greeting", "Greeting: Greets.", ["name", "city"]), ("sorter", "Sorter", "Sorter: Sorts a message.", ["input"])]
    assert got["tools"][1]["parameters"] == {"type": "object", "additionalProperties": False, "required": ["input"],
                                             "properties": {"input": {"type": "string", "description": "The text to give the model."}}}
    assert "nabla_tools_call" not in got["instructions"] and listed()["revision"] != before


def model_tool(ident: str, **fields) -> None:
    studio_tools.save(ident, studio_tools.ToolCreate(id=ident, name=ident.title(), description=f"The {ident}.", operation="model",
                                                     model="ollama:local-writer:4b", expression="One code.", **fields))


def carried(aid: str = "writer") -> list[str]:
    return [tool["id"] for tool in overlay(aid).get("tools", [])]


def test_the_owner_adds_and_removes_an_agents_tools(servers):
    """보낸 목록이 그 에이전트의 도구 전부다 - 다른 에이전트의 것과 MCP 툴은 건드리지 않는다."""
    make()
    make(id="second", name="Second")
    model_tool("sorter", target_agent_id="second")
    model_tool("titler")
    atomic_io.write_json(storage.registry_dir() / "mcp.json", [{"id": "files", "transport": "stdio", "command": "node", "args": ["files.js"]}])
    studio_tools.save("notes", studio_tools.ToolCreate(id="notes", name="Notes", description="Reads notes.", operation="mcp", serverId="files", toolName="read"))
    notes = storage.root() / "config" / "studio-tools" / "notes.json"
    atomic_io.write_json(notes, {**json.loads(notes.read_text(encoding="utf-8")), "attachedAgentIds": ["writer"]})
    chat_engine.set_switches("writer", {"tools": ["titler", "sorter"]})
    before = listed()["revision"]
    assert (carried(), carried("second")) == (["sorter", "titler"], ["sorter"])
    chat_engine.set_switches("writer", {"tools": ["titler"]})
    assert (carried(), carried("second")) == (["titler"], ["sorter"]) and listed()["revision"] != before
    assert studio_tools.read("notes")["attachedAgentIds"] == ["writer"]
    chat_engine.set_switches("writer", {"tools": []})
    assert carried() == [] and studio_tools.read("sorter")["attachedAgentIds"] == ["second"]


@pytest.mark.parametrize("body", [{"tools": ["sorter", "gone"]}, {"tools": ["notes"]}, {"tools": "sorter"}, {"tools": [1]}, {"tools": ["sorter"], "enabled": True}])
def test_a_tool_list_nabla_cannot_save_changes_nothing(servers, body):
    make()
    model_tool("sorter")
    with pytest.raises(EngineError) as refused:
        chat_engine.set_switches("writer", body)
    assert refused.value.status == 400 and carried() == []


def test_a_new_agent_never_inherits_a_deleted_agents_tools(servers):
    make()
    model_tool("sorter", target_agent_id="writer")
    assert roster.delete_agent("writer") == {"deleted": True, "id": "writer"}
    assert studio_tools.read("sorter")["attachedAgentIds"] == []
    make()
    assert carried() == []


def saved_row(**api) -> None:
    """손이나 옛 화면이 만든 편과 모델 행."""
    storage.save_model({"id": "local", "name": "Local", "interface": "api", "provider": "external", "submodels": ["local-writer:4b"],
                        "api": {"format": "openai_compat", "base_url": f"{OLLAMA}/v1", "model": "local-writer:4b", **api}})


@pytest.mark.parametrize("api,fields,code,said", [
    ({}, {"harness_mode": "isolated"}, "isolated_harness", "never turns isolation off"),
    ({"api_key_env": "LOCAL_KEY"}, {}, "unsupported_base", "asks for a key"),
    ({}, {"harness": {"mcp": ["files"]}}, "unsupported_fields", "MCP servers"),
    ({}, {"studioToolIds": ["x"]}, "unsupported_fields", "MCP servers"),
    ({"base_url": f"{LABS}/published/v1/endpoints"}, {}, "model_unavailable", "Choose the model again"),
    ({"base_url": "https://api.example.com/v1"}, {"harness_mode": "inherit"}, "unsupported_base", "none of these"),
    ({}, {"enabled": False}, "disabled", "turned off in Agent Hub"),
])
def test_an_agent_that_would_lose_something_is_refused(servers, api, fields, code, said):
    saved_row(**api)
    custom("writer", model_id="local", runtime="openai_compat", **{"harness_mode": None, **fields})
    chat_engine.write_setting("writer", enabled=True)
    refusal = listed()["refusal"]
    assert refusal["code"] == code and said in refusal["message"]


def test_connected_apps_are_refused_instead_of_left_out(servers, monkeypatch):
    make()
    monkeypatch.setattr(chat_engine_apps, "live_apps", lambda *args: [["filesystem", 1]])
    assert listed()["refusal"]["code"] == "unsupported_fields" and "connected apps" in listed()["refusal"]["message"]
    assert listed()["delegatable"] is False


def test_the_apps_panel_says_why_chat_does_not_carry_apps(servers):
    make()
    reach = chat_engine_apps.chat_reach(roster.get_agent("writer"), chat_engine_apps.engine_index())
    assert (reach["reachable"], reach["reason"]) == (False, chat_engine_apps.CHAT_LOCAL)


def test_a_model_tool_built_on_mcp_is_refused_when_it_is_added(servers):
    make()
    with pytest.raises(EngineError) as refused:
        chat_engine.set_switches("writer", {"library": {"studioToolIds": ["notes"]}})
    assert refused.value.status == 400 and listed()["refusal"] is None


def test_the_board_adds_only_what_the_model_can_use(servers):
    """장착판(D769)의 붙이기도 같은 문이다 - 저장한 도구는 붙고, MCP 서버와 그 서버로 도는 툴은 까닭과 함께 막힌다. 로스터의 답은 그 에이전트가 이 PC 에서 돈다고 알린다."""
    make()
    model_tool("sorter")
    atomic_io.write_json(storage.registry_dir() / "mcp.json", [{"id": "files", "transport": "stdio", "command": "node", "args": ["files.js"], "enabled": True}])
    studio_tools.save("notes", studio_tools.ToolCreate(id="notes", name="Notes", description="Reads notes.", operation="mcp", serverId="files", toolName="read"))

    def add(kind: str, ident: str) -> None:
        studio_tools.equip(studio_tools.Equip(kind=kind, id=ident, agentId="writer", attached=True))

    add("tool", "sorter")
    for kind, ident in (("mcp", "files"), ("tool", "notes")):
        with pytest.raises(skill_store.SkillError, match="can't use MCP servers"):
            add(kind, ident)
    assert carried() == ["sorter"] and listed()["refusal"] is None
    assert studio_tools.read("notes")["attachedAgentIds"] == [] and not (roster.get_agent("writer").get("harness") or {}).get("mcp")
    shown = roster.with_harness(roster.get_agent("writer"))
    assert (shown["on_local_model"], shown["local_model"]) == (True, "local-writer:4b")


def test_a_read_only_session_runs_only_the_tools_that_change_nothing(servers):
    """답만 만드는 툴은 Plan 대화와 읽기 전용 에이전트도 쓴다. MCP 툴은 바깥에 무엇을 할지 Nabla 가 모르니 막고, 저장은 그대로 막는다."""
    make(permissionCeiling="plan")
    make(id="editor", name="Editor", permissionCeiling="edits")
    atomic_io.write_json(storage.registry_dir() / "mcp.json", [{"id": "files", "transport": "stdio", "command": "node", "args": ["files.js"]}])
    studio_tools.save("greeting", studio_tools.ToolCreate(id="greeting", name="Greeting", description="Greets.", operation="template", expression="Hello {{name}}"))
    studio_tools.save("notes", studio_tools.ToolCreate(id="notes", name="Notes", description="Reads notes.", operation="mcp", serverId="files", toolName="read"))

    def call(aid: str, ident: str, **fields) -> dict:
        body = {"id": ident, "agentId": aid, "instanceId": chat_engine.instance_id(aid), "threadId": "t-1", "arguments": {"name": "Kim"}, **fields}
        return chat_engine.tools_call(body, conn_id="chat-engine")

    assert call("writer", "greeting")["output"] == call("editor", "greeting", readOnly=True)["output"] == "Hello Kim"
    assert call("writer", "greeting")["studioTool"] == "Greeting"                          # Chat 의 줄이 무엇을 돌렸는지 말한다
    for aid, fields in (("writer", {}), ("editor", {"readOnly": True})):
        with pytest.raises(EngineError) as refused:
            call(aid, "notes", **fields)
        assert (refused.value.status, refused.value.code) == (403, "denied") and "MCP tools" in refused.value.message
    with pytest.raises(EngineError) as conflict:                    # 쓰기를 맡긴 에이전트의 보통 대화는 막지 않는다 - 다음 검사까지 간다
        call("editor", "notes")
    assert conflict.value.status == 409
    with pytest.raises(EngineError) as wrong:
        call("editor", "greeting", readOnly="yes")
    assert wrong.value.status == 400
    with pytest.raises(EngineError) as saving:
        chat_engine.tools_save({"id": "mine", "name": "Mine", "description": "Mine.", "operation": "template", "expression": "{{a}}",
                                "agentId": "writer", "instanceId": chat_engine.instance_id("writer"), "threadId": "t-1"})
    assert saving.value.status == 403


# ── 비용 문과 팀 ─────────────────────────────────────────────────────────────
def admit(**changes) -> dict:
    return spend_chat_engine.decide(spend_chat_engine.admission_request({
        "threadId": "t-1", "runId": "r-1", "attemptId": "a-1", "phase": "turn.start", "agentId": "writer", "instanceId": "nabla-writer", "driver": "localModel",
        "model": "local-writer:4b", "transport": "local", "endpoint": f"{OLLAMA}/v1", "runtimeMode": "approval-required", "interactionMode": "default",
        "envNames": [], "threadCreatedBy": "user", "messageCreatedBy": "user", "messageCreationSource": "web", "subagent": False, **changes}))


def test_the_cost_door_lets_the_agent_run_only_its_own_model_on_this_computer(servers):
    make(permissionCeiling="plan")
    allowed = admit()
    assert (allowed["decision"], allowed["billingClass"]) == ("allow", "local"), allowed
    for changes, code in (({"model": "other:7b"}, "model_not_allowed"), ({"runtimeMode": "full-access"}, "runtime_mode_above_ceiling"),
                          ({"instanceId": "nabla-other"}, "unknown_agent"), ({"messageCreatedBy": "agent", "model": "other:7b"}, "model_not_allowed")):
        got = admit(**changes)
        assert (got["decision"], (got["reason"] or {}).get("code")) == ("refuse", code), (changes, got)
    assert admit(endpoint="http://192.168.1.20:11434/v1")["decision"] == "refuse"
    assert admit(messageCreatedBy="agent")["decision"] == "allow"
    chat_engine.set_switches("writer", {"delegatable": False})
    assert admit(messageCreatedBy="agent")["decision"] == "allow"


def test_the_agent_joins_teams_but_does_not_lead_one_in_chat(servers):
    make()
    nodes = [{"id": nid, "kind": "agent", "agent_ref": agent, "role": {"title": nid.title()}, "role_prompt": "Work."}
             for nid, agent in (("lead", "writer"), ("check", "claude"))]
    atomic_io.write_json(storage.structures_dir() / "desk.json", {"meta": {"id": "desk", "name": "Desk", "description": "Answers tickets"},
                                                                  "graph": {"nodes": nodes, "edges": []}})
    team = next(row for row in chat_engine.listing()["agents"] if row.get("teamId") == "desk")
    assert team["refusal"]["code"] == "unsupported_base" and "Claude Code, Codex or Antigravity" in team["refusal"]["message"]

"""Builder Studio 에이전트의 저장소(D195 · AP1) — 명세 v2 · 판 · 바인딩 · 저장 거절(agent-profiles PRD §4 · §11 의 AP1 시험 줄).

왕복 · 이름에서 id · 판 단조(고치기 · Undo · 지우고 다시 만들기) · 낡은 `base_revision` · 정의 위생(경로 · 이메일 · 비밀 · 키 이름) ·
`engine` 덮어쓰기 · 기반 등록이 가질 칸 · 훅의 모양 · 바인딩 · 꺼진 칸 · 기반 편 바이트 무변경 · 쓰기 문 하나. 실 CLI 를 띄우지 않는다.
"""
from __future__ import annotations

import json

import pytest

from backend import agent_bindings, agent_catalog, agent_specs, harness_capabilities as caps, harness_probe, repository_edit, roster, storage

from _agent_specs import base_doc, body, make_world, measured, real_matrix, set_status, write_matrix
from backend.optional_modules import lazy
from _optional import has, needs

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_agents = lazy("backend.platform_agents")

FULL = {
    "soul_mode": "append", "effort": "high", "permission": "edits", "base_layer": "clean",
    # 고른 MCP 서버 - MCP 처리 코드가 없는 설치(공개판)에는 고를 서버가 없어 빈 목록이다(D663, 저장 검증이 거절한다)
    "tool_rules": {"deny": ["Bash(rm:*)", "WebFetch"]}, "mcp": ["calendar"] if has("backend.mcp.registry") else [],
    "harness_plugins": ["notes-helper@team-marketplace"],
    "hooks": [{"event": "session_start", "command": ["node", "hooks/notify.js"], "timeout_s": 10}],
    "subagents": [{"name": "summarizer", "description": "Summarizes long threads",
                   "prompt": "Summarize the thread in five bullets.", "tools": ["Read"]}],
    "dynamic_workflow": "off", "fanout_limits": {"max_concurrent": 2, "max_depth": 2},
}


@pytest.fixture
def world(tmp_path, monkeypatch):
    return make_world(tmp_path, monkeypatch)


def test_a_definition_round_trips_with_its_binding_and_persona(world):
    made = agent_specs.create(body(description="Answers my mail", engine={"model_id": "claude-code",
                                                                           "submodel": "claude-opus-5-5"}, harness=FULL))
    doc = made["agent"]
    assert (made["revision"], made["base_agent"], made["harness"], made["run_refusal"]) == (1, "claude", "claude", None)
    assert doc["id"] == "personal_assistant" and doc["schema"] == 2 and doc["revision"] == 1
    assert doc["engine"] == {"model_id": "claude-code", "submodel": "claude-opus-5-5"}
    assert doc["harness"] == {**FULL, "soul": "personal_assistant.md"}
    assert doc["provenance"]["origin"] == roster.STUDIO_ORIGIN and doc["provenance"]["made_as"] == roster.CUSTOM
    assert roster.agent_class(doc) == roster.CUSTOM and roster.is_custom_spec(doc)
    assert made["persona"] == "You are a careful assistant."
    assert (storage.registry_dir() / "souls" / "personal_assistant.md").read_text(encoding="utf-8") == made["persona"]
    assert agent_bindings.get("personal_assistant") == {"agent": "personal_assistant", "base_agent": "claude"}
    assert agent_specs.read("personal_assistant") == made
    # 닫힌 스키마도 같은 말을 한다 — 저장 문과 JSON Schema 가 갈리면 화면과 서버가 다른 것을 받는다
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(doc, json.loads(roster.schema_path().read_text(encoding="utf-8")))
    # 정의에는 계정 · 경로 · 명령이 없다 — 이 PC 의 것은 바인딩에만
    assert "claude" not in json.dumps({k: v for k, v in doc.items() if k != "engine"})


@pytest.mark.parametrize("name, expected", [
    ("Personal assistant", "personal_assistant"), ("DeepSeek coder", "deepseek_coder"), ("  Café  Bot!! ", "cafe_bot"),
    ("123 Reviewer", "reviewer"), ("개인 비서", "agent"), ("A" * 60, "a" * 32),
])
def test_the_id_is_made_from_the_name(name, expected):
    assert agent_specs.id_from_name(name) == expected


def test_ids_never_collide_with_agents_souls_reserved_names_or_devices(world):
    (storage.registry_dir() / "souls" / "explorer.md").write_text("A shared node soul\n", encoding="utf-8")
    assert agent_specs.create(body())["agent"]["id"] == "personal_assistant"
    assert agent_specs.create(body())["agent"]["id"] == "personal_assistant-2"
    assert agent_specs.create(body(name="Claude"))["agent"]["id"] == "claude-2"         # 기반 등록의 id
    assert agent_specs.create(body(name="Explorer"))["agent"]["id"] == "explorer-2"     # 남의 페르소나 파일을 덮지 않는다
    assert agent_specs.create(body(name="Del"))["agent"]["id"] == "del-2"               # Del 의 예약
    assert agent_specs.create(body(name="CON"))["agent"]["id"] == "con-2"               # Windows 장치 이름
    assert (storage.registry_dir() / "souls" / "explorer.md").read_text(encoding="utf-8") == "A shared node soul\n"
    with pytest.raises(agent_specs.SpecError, match="Nabla chooses the id from the name"):
        agent_specs.create({**body(name="Mine"), "id": "mine"})


def test_revisions_never_repeat_across_edits_undo_and_recreation(world):
    first = agent_specs.create(body(persona="First persona."))
    aid = first["agent"]["id"]
    second = agent_specs.update(aid, {**body(persona="Second persona.", harness={"effort": "low"}), "base_revision": 1})
    assert second["revision"] == 2 and second["persona"] == "Second persona."
    undone = agent_specs.undo(aid, 2)
    assert undone["revision"] == 3 and undone["persona"] == "First persona."       # Undo 도 새 판이다(v1 → v2 → Undo → v3)
    assert "effort" not in undone["agent"]["harness"]
    third = agent_specs.update(aid, {**body(persona="Third persona."), "base_revision": 3})
    assert third["revision"] == 4
    assert agent_specs.delete(aid, 4) == {"deleted": True, "id": aid}
    assert roster.get_agent(aid) is None and agent_bindings.get(aid) is None
    assert not (storage.registry_dir() / "souls" / f"{aid}.md").exists()
    again = agent_specs.create(body())
    assert again["agent"]["id"] == aid and again["revision"] == 5                 # 지우고 다시 만들어도 판은 이어진다
    kept = sorted(p.name for p in agent_specs.revisions_dir(aid).glob("r*.json"))
    assert kept == ["r1.json", "r2.json", "r3.json", "r4.json"]


def test_a_stale_base_revision_is_refused(world):
    aid = agent_specs.create(body())["agent"]["id"]
    agent_specs.update(aid, {**body(persona="Changed elsewhere."), "base_revision": 1})
    before = roster.agent_path(aid).read_bytes()
    for call in (lambda: agent_specs.update(aid, {**body(), "base_revision": 1}),
                 lambda: agent_specs.update(aid, {**body(), "base_revision": "2"}),
                 lambda: agent_specs.undo(aid, 1),
                 lambda: agent_specs.delete(aid, 1)):
        with pytest.raises(repository_edit.DocumentConflict):
            call()
    for call in (lambda: agent_specs.update(aid, body()), lambda: agent_specs.delete(aid, None)):
        with pytest.raises(agent_specs.SpecError, match="base_revision is required"):
            call()
    assert roster.agent_path(aid).read_bytes() == before


@pytest.mark.parametrize("field, value, needle", [
    ("persona", "Work in C:\\Users\\someone\\repo every time.", "Persona names a folder on this computer"),
    ("persona", "Line one\nSend reports to someone@nabla-people.com", "Persona has an email address"),
    ("persona", "Sign in with test@example.com, then write to someone@nabla-people.com", "Persona has an email address"),
    ("persona", "token = sk-fixturefixturefixture1234", "Persona looks like a secret"),
    ("persona", "Read OPENAI_API_KEY from the shell.", "Persona names an API key"),
    ("description", "Owned by someone@nabla-people.com", "Description has an email address"),
    ("name", "Reviewer for /home/someone/repo", "Name names a folder on this computer"),
])
def test_definitions_refuse_paths_emails_secrets_and_key_names(world, field, value, needle):
    with pytest.raises(agent_specs.SpecError) as refused:
        agent_specs.create(body(**{field: value}))
    assert needle in str(refused.value)
    assert "someone@nabla-people.com" not in str(refused.value) and "sk-fixture" not in str(refused.value)
    assert not list((storage.registry_dir() / "roster").glob("personal*.json"))


@pytest.mark.parametrize("address", ["test@example.com", "a.b@mail.example.org", "shopper@shop.test", "qa@forms.invalid", "Ada@EXAMPLE.net"])
def test_an_address_on_a_name_kept_for_examples_is_nobody_s_account(world, address):
    assert agent_specs._text_problems("Persona", f"Fill the form in with {address}, then send it.") == []
    assert agent_specs._text_problems("Persona", f"Write to {address}.someone-real.com") != []


@pytest.mark.parametrize("harness, needle", [
    ({"subagents": [{"name": "helper", "description": "Helps", "prompt": "Write to D:\\work\\notes.txt"}]},
     "Subagent 1 prompt names a folder"),
    ({"hooks": [{"event": "post_tool", "command": ["node", "C:\\hooks\\log.js"]}]}, "Hook 1 command names a folder"),
    ({"tool_rules": {"allow": ["Read(/home/someone/**)"]}}, "Allowed tool rule names a folder"),
])
def test_hygiene_reaches_every_text_of_the_definition(world, harness, needle):
    with pytest.raises(agent_specs.SpecError, match=needle):
        agent_specs.create(body(harness=harness))


@pytest.mark.parametrize("payload, needle", [
    ({"engine": {"model_id": "claude-code", "command": "claude"}}, "engine takes model_id and submodel only"),
    ({"engine": {"model_id": "claude-code", "args": ["-p"]}}, "engine takes model_id and submodel only"),
    ({"engine": {"model_id": "claude-code", "submodel": "--dangerously-skip-permissions"}}, "engine.submodel"),
    ({"account": {"vendor": "claude"}}, "Unknown fields: account"),
    ({"harness_mode": "inherit"}, "Unknown fields: harness_mode"),
    ({"transport": "pty"}, "Unknown fields: transport"),
    ({"provenance": {"source": "harness-catalog"}}, "Unknown fields: provenance"),
    ({"schema": 2, "revision": 9}, "Unknown fields: revision, schema"),
    ({"harness": {"soul": "explorer.md"}}, "Send the persona text as persona"),
    ({"harness": {"fallback_models": ["codex"]}}, "harness.fallback_models isn't part of agents built in Studio"),
    ({"harness": {"raw": True, "evals": ["x"]}}, "harness.evals, harness.raw isn't part"),
    ({"harness": {"dynamic_workflow": True}}, "dynamic_workflow must be off, default or on"),
    ({"harness": {"soul_mode": "replace"}, "persona": None}, "Replacing the harness's instructions needs a persona"),
])
def test_a_definition_holds_only_what_travels(world, payload, needle):
    with pytest.raises(agent_specs.SpecError) as refused:
        agent_specs.create(body(**payload))
    assert needle in str(refused.value)


@pytest.mark.parametrize("hooks, needle", [
    ([{"event": "pre_tool", "command": ["node", "x.js"]}], "event must be session_start|prompt_submit|post_tool|session_end"),
    ([{"event": "session_start", "command": "node x.js && rm -rf ."}], "not a shell string"),
    ([{"event": "session_start", "command": ["node"], "timeout_s": 0}], "timeout_s must be 1-600"),
    ([{"event": "session_start", "command": ["node"], "shell": True}], "takes event, matcher, command and timeout_s only"),
])
def test_hooks_take_four_events_and_argv_only(world, hooks, needle):
    with pytest.raises(agent_specs.SpecError, match=needle):
        agent_specs.create(body(harness={"hooks": hooks}))


def test_bindings_point_at_an_installed_enabled_agent_of_the_same_harness(world):
    roster.save_agent({**base_doc("claude-off", "claude-code", engine={"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(world / "claude-off-profile")}}), "enabled": False})
    roster.save_agent(base_doc("claude-wsl", "claude-code", surface="pty", harness_mode="inherit",
                               engine={"command": "claude", "wsl_distro": "Ubuntu"}))
    custom = {**base_doc("someones-del-agent", "claude-code"),
              "provenance": {"source": "form", "origin": "Del design assistant"}}
    roster.save_agent(custom)
    for base, needle in (("nope", "Account 'nope' isn't registered on this computer"),
                         ("someones-del-agent", "isn't an installed agent"),
                         ("claude-off", "Account 'claude-off' is turned off"),
                         ("codex", "Account 'codex' runs a different harness"),
                         ("claude-wsl", "WSL agents can't be used as an account here yet")):
        with pytest.raises(agent_specs.SpecError, match=needle):
            agent_specs.create(body(base_agent=base))
    work = agent_specs.create(body(name="Work assistant", base_agent="claude-work"))
    assert work["base_agent"] == "claude-work" and work["run_refusal"] is None    # 같은 하네스의 다른 계정
    unbound = agent_specs.create(body(name="Unbound", base_agent=None))
    assert unbound["base_agent"] is None and unbound["run_refusal"] == "Needs an account — choose one in Studio"
    rebound = agent_specs.update(unbound["agent"]["id"], {**body(name="Unbound"), "base_revision": 1})
    assert rebound["base_agent"] == "claude" and rebound["run_refusal"] is None


@pytest.mark.parametrize("status, result, version, reason", [
    ("L", None, None, "Fixture limit"),
    ("D", None, None, caps.NOT_VERIFIED),
    ("F", caps.FAILED, "2.1.300", caps.DID_NOT_APPLY),
    ("NB", caps.APPLIED, "1.0.0", caps.NOT_VERIFIED),
    ("P", None, None, caps.NOT_VERIFIED),
])
def test_a_switched_off_field_refuses_a_new_value(tmp_path, monkeypatch, status, result, version, reason):
    matrix = measured(set_status(real_matrix(), "claude", "subagents", status, limit="Fixture limit"), "claude")
    for cell in matrix["cells"]:
        if cell["harness"] == "claude" and cell["field"] == "subagents":
            cell["measured"] = None if result is None else {"on": "2026-10-16", "cli_version": version,
                                                            "result": result, "observed": "fixture"}
    make_world(tmp_path, monkeypatch, matrix=matrix)
    with pytest.raises(agent_specs.SpecError) as refused:
        agent_specs.create(body(harness={"subagents": FULL["subagents"]}))
    assert str(refused.value) == f"Subagents: {reason}"                          # 조용히 버리지 않는다
    assert agent_specs.create(body())["run_refusal"] is None                     # 비운 칸은 판정할 것이 없다


def test_switching_the_harness_judges_every_field_again(world, monkeypatch):
    """같은 페르소나여도 하네스가 바뀌면 그 하네스의 칸으로 처음 들어간다 — 앞 하네스에서 켜졌던 것이 근거가 되지 않는다."""
    made = agent_specs.create(body())
    monkeypatch.setattr(caps, "OVERLAY_HARNESSES", frozenset({"claude", "codex"}))
    with pytest.raises(agent_specs.SpecError) as refused:
        agent_specs.update(made["agent"]["id"], {**body(engine={"model_id": "codex"}, base_agent="codex"), "base_revision": 1})
    assert "Persona (append): Not verified on this version yet" in str(refused.value)
    assert "Account sign-in: Not verified on this version yet" in str(refused.value)


def test_creating_and_editing_agents_leaves_the_base_bytes_alone(world):
    base_file = roster.agent_path("claude")
    before = base_file.read_bytes()
    aid = agent_specs.create(body(harness=FULL))["agent"]["id"]
    agent_specs.create(body(name="Code reviewer", harness={"permission": "plan", "dynamic_workflow": "off"}))
    agent_specs.update(aid, {**body(persona="Changed."), "base_revision": 1})
    agent_specs.undo(aid, 2)
    agent_specs.delete(aid, 3)
    assert base_file.read_bytes() == before


@needs("backend.platform_agents")
def test_the_spec_store_is_the_only_door_for_v2_documents(world):
    made = agent_specs.create(body())
    aid, doc = made["agent"]["id"], made["agent"]
    with pytest.raises(ValueError, match="was built in Studio — edit it there"):
        roster.save_agent({**doc, "name": "Renamed behind the door"}, base_version=repository_edit.version_of(doc))
    with pytest.raises(ValueError, match="was built in Studio — delete it there"):
        roster.delete_agent(aid)
    with pytest.raises(ValueError, match="was built in Studio"):
        roster.save_agent({**base_doc("sneaky", "claude-code"), "schema": 2, "revision": 1})
    with pytest.raises(ValueError, match="need schema 2"):
        roster.save_agent({**base_doc("sneaky", "claude-code"), "harness": {"permission": "plan"}})
    assert platform_agents.agent_edit_problem(aid) == "was built in Studio — change it there"
    assert platform_agents.agent_edit_problem("claude") == "is an installed agent — change it in Agent Hub"
    with pytest.raises(harness_probe.ProbeError, match="probe that agent instead"):
        harness_probe.probe_agent(aid)
    with pytest.raises(agent_specs.SpecError, match="is an installed agent"):
        agent_specs.update("claude", {**body(), "base_revision": 0})
    with pytest.raises(agent_specs.SpecMissing):
        agent_specs.read("claude")


def test_an_old_custom_agent_becomes_v2_on_its_first_save(world):
    (storage.registry_dir() / "souls" / "research_reviewer_demo.md").write_text("Old persona.\n", encoding="utf-8")
    roster.save_agent({"id": "research_reviewer_demo", "name": "Research reviewer", "runtime": "cli",
                       "engine": {"model_id": "claude-code"}, "harness": {"soul": "research_reviewer_demo.md", "effort": "high"},
                       "harness_mode": "isolated", "transport": "headless", "source": "user",
                       "provenance": {"source": "form", "origin": "Del platform assistant"}})
    assert agent_specs.read("research_reviewer_demo")["revision"] == 0
    saved = agent_specs.update("research_reviewer_demo", {**body(name="Research reviewer", persona="New persona."),
                                                          "base_revision": 0})
    doc = saved["agent"]
    assert (doc["schema"], doc["revision"], saved["persona"]) == (2, 1, "New persona.")
    assert doc["provenance"]["origin"] == "Del platform assistant" and doc["provenance"]["made_as"] == roster.CUSTOM
    assert "harness_mode" not in doc and "transport" not in doc
    old = json.loads((agent_specs.revisions_dir("research_reviewer_demo") / "r0.json").read_text(encoding="utf-8"))
    assert old["persona"] == "Old persona.\n" and old["agent"]["harness_mode"] == "isolated"


def test_installed_registrations_do_not_list_or_toggle_studio_agents(world, monkeypatch):
    from backend import harness_catalog

    aid = agent_specs.create(body())["agent"]["id"]
    found = {"id": "claude", "name": "Claude", "distro": None, "binary": "claude", "path": "/fake/claude"}
    assert sorted(a["id"] for a in agent_catalog._agents_for(found)) == ["claude", "claude-work"]
    assert aid not in [a["id"] for a in agent_catalog._agents_for(found)]
    roster.delete_agent("claude")
    roster.delete_agent("claude-work")
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: f"/fake/{command}")
    row = next(r for r in harness_catalog.scan() if r["id"] == "claude")
    assert row["status"] != harness_catalog.IN_ROSTER       # 프로필의 모델 행이 하네스를 "들였다" 고 보이지 않는다


def test_spec_writes_survive_a_failed_binding_write(world, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(agent_bindings, "write", boom)
    with pytest.raises(OSError):
        agent_specs.create(body())
    assert roster.get_agent("personal_assistant") is None                 # 세 파일을 앞 바이트로 되돌린다
    assert not (storage.registry_dir() / "souls" / "personal_assistant.md").exists()

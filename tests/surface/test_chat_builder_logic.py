"""Chat 의 빌더 카드(계약 `runtime/docs/nabla/interface.md` 6절 「Builder cards」)가 짓는 문서를 진짜 앱이 받는가.

`frontend/src/features/chat/builderDocs.js` 를 node 로 불러 본문을 짓고, 카드에서 사람이 승인한 순서 그대로 그 사람의 브라우저 세션으로 `create_app()` 에 보낸다.
카드의 모양과 누름은 런타임의 브라우저 시험이 잰다.
"""
from __future__ import annotations

import json
import re
import subprocess

import pytest
from starlette.testclient import TestClient

from backend import chat_engine, roster, storage
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _builder_docs import builder_docs
from _chat_engine_world import deepseek_engine as engine, deepseek_pc, engine_connection, save_deepseek_key as save_key, skill as write_skill, world
from _m2_helpers import run
from _optional import has, needs, withheld
from _paths import REPO_ROOT

pytestmark = pytest.mark.no_api_auth

SKILL = {"name": "cad_modeling", "title": "CAD modeling", "icon": "box", "description": "Turn a brief into a parametric part.",
         "whenToUse": "When a part needs a 3D model.", "tools": "Fusion", "task": "Model the part.", "procedure": "1. Sketch.\n2. Extrude.",
         "checks": "- It is fully constrained."}
DESIGNER = {"id": "cad_designer", "name": "CAD Designer", "icon": "box", "description": "Designs parts.", "instructions": "You design parts.",
            "access": "edits", "newSkills": [SKILL], "delegatable": True}
REVIEWER = {"id": "reviewer", "name": "Reviewer", "icon": "search", "description": "Checks parts.", "instructions": "You check parts.",
            "skills": ["cad_modeling"], "delegatable": True}
EVAL = {"id": "fits_the_brief", "name": "Fits the brief", "icon": "target", "description": "The part matches what was asked.",
        "criteria": ["Every dimension matches the brief.", "Nothing extra was added."]}
TEAM = {"id": "bracket_team", "name": "Bracket Team", "goal": "Design a bracket.", "lead": "cad_designer",
         "members": [{"agent": "reviewer", "role": "Reviewer"}, {"agent": "cad_designer", "role": "Designer", "task": "Design the bracket."}]}
WORKFLOW = {"id": "bracket_flow", "name": "Bracket Flow", "description": "From brief to a checked part.", "steps": [
    {"id": "draft", "agent": "cad_designer", "name": "Draft", "task": "Draft the bracket.", "after": []},
    {"id": "strength", "agent": "reviewer", "name": "Strength", "task": "Check the strength.", "after": ["draft"]},
    {"id": "cost", "agent": "reviewer", "name": "Cost", "task": "Check the cost.", "after": ["draft"]},
    {"id": "final", "agent": "cad_designer", "name": "Final", "task": "Apply the checks.", "after": ["strength", "cost"]}]}
CHECKED = {"id": "checked_flow", "name": "Checked Flow", "description": "From brief to a printed part.", "steps": [
    {"id": "draft", "agent": "claude", "name": "Draft", "task": "Draft the bracket.", "after": []},
    {"id": "loads", "agent": "codex", "name": "Loads", "task": "Find the loads.", "after": []},
    {"id": "check", "agent": "codex", "name": "Check", "task": "Check the strength.", "after": ["draft", "loads"], "sendBack": {"to": "draft"}},
    {"id": "review", "agent": "claude", "name": "Review", "task": "Check the drawing.", "after": ["check"], "sendBack": {"to": "draft", "rounds": 1}},
    {"id": "print", "agent": "claude", "name": "Print", "task": "Print the bracket.", "after": ["review"]},
    {"id": "label", "agent": "claude", "name": "Label", "task": "Write the label.", "after": ["review"]},
    {"id": "ship", "agent": "codex", "name": "Ship", "task": "Ship it.", "after": ["print", "label"], "approval": "Ship this bracket?"}]}


@pytest.fixture
def docs(tmp_path):
    return builder_docs(tmp_path)


def browser():
    """카드를 누른 사람 - 진짜 로그인이 만든 브라우저 세션이다."""
    client = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000))
    store = client.app.state.api_auth
    _, raw = store.login(TEST_API_TOKEN, "pytest human")

    def send(method, path, body=None, *, status=(200, 201)):
        got = client.request(method, path, headers={"Cookie": f"{store.cookie_name}={raw}"}, json=body)
        assert got.status_code in status, got.text
        return got.json()
    return send


@pytest.fixture
def person(tmp_path, monkeypatch):
    world(tmp_path, monkeypatch)
    return browser()


def test_nabla_accepts_everything_the_cards_save(docs, person):
    person("POST", "/api/skills", {"fields": docs("skillFields", SKILL), "source": "builder"})
    card = person("GET", "/api/studio/skills/cad_modeling")
    assert not card["published"] and card["provenance"]["createdBy"]["source"] == "builder"
    assert chat_engine.skills_read(card["id"])["version"] == card["version"]
    for agent, base in ((DESIGNER, "claude"), (REVIEWER, "codex")):
        made = person("POST", "/api/engine/agents", docs("agentBody", agent, {"base": base, "model": None}))
        assert (made["agentId"], made["delegatable"], made["refusal"]) == (agent["id"], True, None)
        assert roster.get_agent(agent["id"])["harness"]["skills"] == ["cad_modeling.md"]
    assert [chat_engine.read_settings()[aid]["ceiling"] for aid in ("cad_designer", "reviewer")] == ["edits", "research"]

    person("POST", "/api/structures", docs("teamDocument", TEAM))
    person("POST", "/api/structures", docs("workflowDocument", WORKFLOW))
    team, flow = person("GET", "/api/structures/bracket_team"), person("GET", "/api/structures/bracket_flow")
    assert docs("savedBuild", team) == {"id": "bracket_team", "name": "Bracket Team", "lead": "cad_designer", "nodes": [
        {"id": "reviewer", "agent": "reviewer", "name": "Reviewer", "after": []},
        {"id": "cad-designer", "agent": "cad_designer", "name": "Designer", "after": []}]}
    assert docs("savedBuild", flow) == {"id": "bracket_flow", "name": "Bracket Flow", "lead": None, "nodes": [
        {key: step[key] for key in ("id", "agent", "name", "after")} for step in WORKFLOW["steps"]]}
    # 나란히 그린 단계는 러너도 함께 돌린다 - 러너는 병렬 그룹만 함께 돌린다
    assert [group["nodes"] for group in flow["graph"]["parallel_groups"]] == [["strength", "cost"]]

    # id 는 에이전트가 고른다 - 이미 있는 id 면 거절되고 있던 것이 남는다
    person("POST", "/api/structures", docs("teamDocument", {**TEAM, "name": "Another"}), status=(409,))
    assert person("GET", "/api/structures/bracket_team")["meta"]["name"] == "Bracket Team"

    person("POST", "/api/evals", {"definition": docs("evalDefinition", EVAL)})
    on_agent = {"field": "evals", "value": "fits_the_brief", "base_version": person("GET", "/api/registry/roster/cad_designer")["base_version"]}
    person("POST", "/api/registry/roster/cad_designer/repository-attachments", on_agent)
    on_flow = {"field": "evals", "value": "fits_the_brief", "node_id": flow["graph"]["final_output"], "base_version": flow["base_version"]}
    person("POST", "/api/structures/bracket_flow/repository-attachments", on_flow)


def test_a_workflow_checks_its_work_and_asks_the_person(docs, person):
    flow = docs("workflowDocument", CHECKED)
    assert person("POST", "/api/structures/validate", flow)["errors"] == []
    person("POST", "/api/structures", flow)
    saved = person("GET", "/api/structures/checked_flow")
    assert docs("holds", saved, flow)
    shown = [{key: value for key, value in step.items() if key != "task"} for step in CHECKED["steps"]]
    shown[2]["sendBack"] = {"to": "draft", "rounds": 2}
    assert docs("savedBuild", saved)["nodes"] == shown

    graph = saved["graph"]
    # 되돌림 엣지는 층에 들지 않는다. 검사를 기다리는 print · label 은 조건 엣지를 받아 묶일 수 없다
    assert [group["nodes"] for group in graph["parallel_groups"]] == [["draft", "loads"]]
    assert graph["final_outputs"] == ["ship", "review", "check"]
    assert {(edge["from"], edge["to"]): edge.get("condition") for edge in graph["edges"]} == {
        ("draft", "check"): None, ("loads", "check"): None, ("check", "draft"): "output.verdict != 'pass'", ("check", "review"): "output.verdict == 'pass'",
        ("review", "draft"): "output.verdict != 'pass'", ("review", "print"): "output.verdict == 'pass'", ("review", "label"): "output.verdict == 'pass'",
        ("print", "ship"): None, ("label", "ship"): None}
    assert [(edge["from"], edge["handoff"]) for edge in graph["edges"] if edge.get("approval")] == [("label", {"goal": "Ship this bracket?"})]


@pytest.mark.parametrize(("verdicts", "status", "ran", "answer"), [
    (["fail", "pass"], "completed", "draft check draft check ship", "shipped draft 2"),
    (["fail", "fail", "fail"], "verification_failed", "draft check draft check draft check", "draft 3")])
def test_only_checked_work_goes_on(docs, tmp_path, verdicts, status, ran, answer):
    """카드가 약속한 대로 도는가 - 검사를 통과한 글만 전문으로 다음 단계에 가고, 끝내 통과하지 못한 실행은 완료가 아니다."""
    draft, _, check, *_ = CHECKED["steps"]
    ship = {"id": "ship", "agent": "codex", "name": "Ship", "task": "Ship it.", "after": ["check"]}
    flow = docs("workflowDocument", {**CHECKED, "steps": [draft, {**check, "after": ["draft"]}, ship]})
    for node in flow["graph"]["nodes"]:
        del node["agent_ref"]
        node["model"] = {"id": "claude-code"}
    calls, long = [], "x" * 9000

    class Model(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **_):
            calls.append(node_spec["id"])
            turn = calls.count(node_spec["id"])
            if node_spec["id"] == "check":
                passed = verdicts[turn - 1] == "pass"
                assert f"draft {turn}{long}." in prompt
                return AdapterResult(text=json.dumps({"verdict": verdicts[turn - 1], "failed_items": [], "feedback": "" if passed else "Thicker.",
                                                      "answer": f"draft {turn}{long}." if passed else ""}), duration=0.0, ok=True)
            if node_spec["id"] == "draft":
                assert (turn > 1) == ("Thicker." in prompt)
                return AdapterResult(text=f"draft {turn}{long}.", duration=0.0, ok=True)
            assert f"draft 2{long}." in prompt
            return AdapterResult(text="shipped draft 2", duration=0.0, ok=True)

    out, _ = run(flow, tmp_path, factory=Model)
    assert (out["status"], " ".join(calls)) == (status, ran)
    assert answer in out["final_output"]


def test_a_retry_knows_what_it_already_saved(docs, person):
    """저장은 됐는데 답이 끊기면 Retry 는 "이미 있다"(409)를 받는다 - 있는 것이 카드의 계획 그대로면 된 것으로 친다(`chatBuilder.js` 의 `creating`)."""
    def save(path, body):
        person("POST", path, body)
        person("POST", path, body, status=(409,))

    def check(saved, planned, changed):
        assert docs("holds", saved, planned)
        assert not docs("holds", saved, {**planned, **changed})

    skill = docs("skillFields", {**SKILL, "task": "Model the part.\n"})
    save("/api/skills", {"fields": skill})
    check(person("GET", "/api/skills/cad_modeling")["fields"], skill, {"task": "Print the part."})
    original = person("GET", "/api/studio/skills/cad_modeling")

    agent = docs("agentBody", DESIGNER, {"base": "claude", "model": None})
    save("/api/engine/agents", agent)
    linked = person("GET", "/api/studio/skills/cad_modeling")
    assert linked == {**original, "attachedAgentIds": ["cad_designer"]}
    row = next(row for row in person("GET", "/api/engine/agents")["agents"] if row["agentId"] == "cad_designer")
    saved_roster = person("GET", "/api/registry/roster/cad_designer")
    text = person("GET", "/api/registry/roster/cad_designer/system-prompt")["text"]
    assert docs("sameEngineAgent", row, saved_roster, text, agent)
    assert not docs("sameEngineAgent", row, saved_roster, text, {**agent, "instructions": "You print parts."})
    assert not docs("sameEngineAgent", row, saved_roster, text, {**agent, "baseAgent": "claude-work"})
    assert not docs("sameEngineAgent", row, saved_roster, text, {**agent, "model": "claude-opus-5-5"})
    assert not docs("sameEngineAgent", row, saved_roster, text, {**agent, "skills": []})
    person("POST", "/api/engine/agents", docs("agentBody", REVIEWER, {"base": "codex", "model": None}))

    for build, plan, change in (("teamDocument", TEAM, {"goal": "Design a gear."}), ("workflowDocument", WORKFLOW, {"steps": WORKFLOW["steps"][:2]})):
        doc = docs(build, plan)
        save("/api/structures", doc)
        check(person("GET", f"/api/structures/{plan['id']}"), doc, docs(build, {**plan, **change}))

    rubric = docs("evalDefinition", EVAL)
    save("/api/evals", {"definition": rubric})
    check(person("GET", "/api/evals/fits_the_brief"), rubric, {"criteria": rubric["criteria"][:1]})


def test_a_new_agent_can_run_on_this_computers_claude_codex_and_antigravity(docs, person):
    """기반마다 기본 모델이 첫 줄이고, 로그인이 끊긴 기반은 준비되지 않았다고 적힌다."""
    rows = person("GET", "/api/registry/roster")
    next(row for row in rows if row["id"] == "claude-work")["engine"]["submodel"] = "claude-opus-5-5"
    bases = docs("builderBases", {"roster": rows, "models": person("GET", "/api/registry/models"), "engineAgents": [],
                                  "statuses": {"codex": {"logged_in": False}}})
    assert {base["id"]: (base["driver"], base["ready"]) for base in bases} == {
        "claude": ("claudeAgent", True), "claude-work": ("claudeAgent", True), "codex": ("codex", False), "agy": ("antigravity", True)}
    assert [base["models"][0]["id"] for base in bases if base["id"] == "claude-work"] == ["claude-opus-5-5"]


def test_a_card_makes_an_agent_on_antigravity(docs, person):
    """카드는 엔진의 말(모델 id · 강도 · 권한)로 고르고, Nabla 는 팀 실행이 읽는 이름으로 저장한다(D847). 다시 읽은 줄은 카드의 계획 그대로다."""
    base = docs("builderBases", {"roster": person("GET", "/api/registry/roster"), "models": person("GET", "/api/registry/models"), "engineAgents": [], "statuses": {}})[-1]
    assert (base["id"], base["driver"], base["provider"]) == ("agy", "antigravity", "antigravity")
    choice = next(model for model in base["models"] if model["efforts"])
    plan = {**REVIEWER, "skills": []}
    for aid, mode, asks in (("careful", "approval-required", True), ("quick", "auto-accept-edits", False)):
        placement = {"base": base["id"], "provider": base["provider"], "model": choice["id"], "effort": choice["efforts"][0], "runtimeMode": mode}
        body = docs("agentBody", {**plan, "id": aid, "name": aid}, placement)
        made = person("POST", "/api/engine/agents", body)
        assert (made["refusal"], made["model"], made["effort"], made["runtimeModeCeiling"]) == (None, choice["id"], choice["efforts"][0], mode)
        saved = person("GET", f"/api/registry/roster/{aid}")
        assert saved["engine"]["submodel"] != choice["id"] and saved["harness"]["effort"] == choice["efforts"][0]
        assert docs("sameEngineAgent", made, saved, REVIEWER["instructions"], body)
        other = docs("agentBody", {**plan, "id": aid, "name": aid}, {**placement, "runtimeMode": "auto-accept-edits" if asks else "approval-required"})
        assert not docs("sameEngineAgent", made, saved, REVIEWER["instructions"], other)
        assert not docs("sameEngineAgent", made, saved, REVIEWER["instructions"], {**body, "model": base["models"][-1]["id"]})


def test_a_card_makes_an_agent_on_deepseek(docs, tmp_path, monkeypatch):
    """DeepSeek 위의 에이전트도 같은 문으로 만들어지고 다시 읽은 줄이 카드의 계획 그대로다(D880). 카드는 기본 모델을 먼저 보이고, 다른 에이전트가 일을 넘길 수 없다는 것을 안다."""
    pc = deepseek_pc(tmp_path, monkeypatch)
    engine(monkeypatch, harnesses=True)
    person = browser()

    def deepseek():
        listing = person("GET", "/api/engine/agents")
        rows = person("GET", "/api/registry/roster")
        status = {row["id"]: person("GET", f"/api/registry/roster/{row['id']}/status") for row in rows if row["harness_id"] == "dsh" and row["agent_class"] == "base"}
        bases = docs("builderBases", {"roster": rows, "models": person("GET", "/api/registry/models"), "engineAgents": listing["agents"], "statuses": status,
                                      "installed": listing["installed"], "connectable": listing["connectable"]})
        [base] = [base for base in bases if base["provider"] == "dsh"]
        assert base == bases[-1]                                                                    # 맨 앞은 저절로 골라지는 자리다
        return base

    base = deepseek()
    assert (base["id"], base["name"], base["driver"], base["kind"], base["ready"], base["connect"], base["personOnly"]) == (
        "deepseek", "DeepSeek", "acpRegistry", "engine", True, "dsh", True)
    assert [(model["name"], model["efforts"]) for model in base["models"]] == [(name, ["low", "high", "max"]) for name in ("DeepSeek V4.1 Flash", "DeepSeek V4 Pro")]
    assert base["supportedRuntimeModes"] == ["approval-required", "auto-accept-edits", "full-access"]
    plan = {**REVIEWER, "skills": [], "delegatable": False}
    for number, (choice, mode, ceiling) in enumerate(((base["models"][0], "approval-required", "research"), (base["models"][1], "auto-accept-edits", "edits"))):
        agent = {**plan, "id": f"finder_{number}", "name": f"Finder {number}"}
        body = docs("agentBody", agent, {"base": base["id"], "provider": base["provider"], "model": choice["id"], "effort": "max", "runtimeMode": mode})
        made = person("POST", "/api/engine/agents", body)
        assert (made["refusal"], made["harness"], made["model"], made["modelLabel"], made["effort"], made["permissionCeiling"]) == (
            None, "dsh", choice["id"], choice["name"], "max", ceiling)
        assert docs("sameEngineAgent", made, person("GET", f"/api/registry/roster/{agent['id']}"), plan["instructions"], body)
    # 옛 카드가 요청해도 API 키 비용이 드는 하네스는 위임할 수 없다
    legacy = docs("agentBody", {**plan, "id": "helper", "delegatable": True}, {"base": base["id"], "provider": "dsh", "model": None})
    assert "delegatable" not in legacy
    person("POST", "/api/engine/agents", {**legacy, "delegatable": True}, status=(400,))
    assert person("POST", "/api/engine/agents", legacy)["delegatable"] is False

    # 키가 사라지면 준비되지 않은 자리가 되고, 아직 잇지 않은 PC 에도 그 자리가 이어 주는 길과 함께 있다
    save_key(pc, "")
    assert (deepseek()["ready"], deepseek()["connect"]) == (False, "dsh")
    for aid in ("finder_0", "finder_1", "deepseek"):
        roster.delete_agent(aid)
    base = deepseek()
    assert (base["id"], base["name"], base["ready"], base["connect"], base["personOnly"], len(base["models"])) == ("dsh", "DeepSeek", False, "dsh", True, 2)


def test_every_chat_agent_can_read_the_skills_its_builder_tools_name(tmp_path, monkeypatch):
    """빌더 도구(`nabla_build_*`)가 이름으로 가리키는 스킬은 도서관이 비어도 읽힌다. 에이전트에 붙일 수 없으니 찾기에는 없고, 사람이 같은 이름으로 만든 스킬이 이긴다."""
    world(tmp_path, monkeypatch)
    client = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000))
    key = engine_connection()
    headers = {"X-Nabla-Connection-Key": key}
    base = f"/api/connections/{chat_engine.CONNECTION_ID}/engine"
    (storage.registry_dir() / "mcp.json").write_text(json.dumps([
        {"id": "cad", "command": "cad-mcp"}, {"id": "remote", "transport": "http", "url": "https://mcp.example.invalid"}]), encoding="utf-8")

    def read(name):
        resp = client.get(f"{base}/skills/{name}", headers=headers)
        assert resp.status_code == 200, resp.text
        return resp.json()["body"]

    def search(query="build", limit=10):
        resp = client.post(f"{base}/skills/search", headers=headers, json={"query": query, "limit": limit})
        assert resp.status_code == 200, resp.text
        return resp.json()["skills"]

    own = {"build_swarm": "backend.executor.swarm_engine", "build_tools": "backend.toolsmith", "build_tests": "backend.evaluation"}
    assert all("## 작업 절차" in read(name) for name in ("build_agent", "build_team", "build_workflow", "build_capability", *(name for name, engine in own.items() if has(engine))))
    assert search() == []
    # 새 에이전트에 붙일 수 있는 MCP 서버만 적힌다
    guide = read("build_agent")
    assert "지금 붙일 수 있는 서버: `cad`." in guide and "remote" not in guide
    assert guide.index("nabla_build_ask") < guide.index("심층 조사") < guide.index("연결을 선택") < guide.index("nabla_build_agent")
    for required in ("거절", "공식 문서", "출처", "nabla_apps_list", "nabla_skills_search", "대안", "승인", "Create", "researchSummary"):
        assert required in guide
    # 설계 가이드를 읽고 조사해도 등록되지 않으며 엔진의 연결 열쇠로는 사람의 저장 경로를 쓸 수 없다.
    assert client.post("/api/engine/agents", headers=headers, json={}).status_code in (401, 403)
    assert not roster.exists("cad_designer")

    # 사람이 같은 이름으로 만든 스킬이 우선하며, 사용자 스킬 본문의 `{mcp_servers}` 는 치환하지 않는다
    write_skill("build_agent", title="Our way", description="How we build agents")
    assert [row["title"] for row in search()] == ["Our way"]
    assert "Our way" in read("build_agent")

    # 이름이 찾는 말 그대로인 스킬이 첫 줄이다 - 엔진은 첫 줄만 보고 붙일 스킬이 있는지 안다
    write_skill("diff_review", title="Diff review", description="Read a diff for bugs")
    write_skill("all_checks", title="All checks", description="Runs diff_review first")
    assert [row["name"] for row in search("diff_review", limit=1)] == ["diff_review"]


def test_the_builder_guides_name_only_tools_the_engine_has():
    """우리만의 안내서(`backend/guides/own`, D807)는 붙일 것을 `nabla_agent_kit` 에서 받고, 짧은 판은 그 도구를 말하지 않는다."""
    runtime = REPO_ROOT / "runtime"
    sources = [runtime / "packages" / "contracts" / "src" / "nabla.ts", *(runtime / "apps" / "server" / "src" / "mcp" / "toolkits" / "nabla").glob("*.ts")]
    known = set(re.findall(r'"(nabla_[a-z_]+)"', "".join(path.read_text(encoding="utf-8") for path in sources)))
    guides = REPO_ROOT / "backend" / "guides"
    short, own = ({path.stem: path for path in (guides / folder).glob("build_*.md")} for folder in ("skills", "own/skills"))
    assert set(short) == {"build_agent", "build_team", "build_workflow", "build_capability"} and "nabla_build_agent" in known
    assert set(own) == {"build_agent", "build_team", "build_swarm", "build_tools", "build_tests"} or (withheld("backend/guides/own") and not own)
    for path in (*short.values(), *own.values()):
        named = set(re.findall(r"nabla_[a-z_]+", path.read_text(encoding="utf-8")))
        assert named <= known, (path.name, named - known)
        assert ("nabla_agent_kit" in named) == (path not in (short["build_agent"], short["build_team"])), path


def test_approved_chat_design_registers_the_reviewed_agent_and_only_eligible_tools(docs, person):
    (storage.registry_dir() / "mcp.json").write_text(json.dumps([
        {"id": "cad", "command": "cad-mcp"}, {"id": "remote", "transport": "http", "url": "https://mcp.example.invalid"}]), encoding="utf-8")
    person("POST", "/api/skills", {"fields": docs("skillFields", SKILL)})
    proposal = {**REVIEWER, "id": "parts_check", "tools": ["cad"], "researchSummary": "Use the CAD tolerances.",
                "instructions": "Check CAD tolerances. Report mismatches without changing the file."}
    body = docs("agentBody", proposal, {"base": "claude", "model": None})
    assert "researchSummary" not in body
    person("POST", "/api/engine/agents", {**body, "mcp": ["remote"]}, status=(400,))
    assert not roster.exists("parts_check")
    person("POST", "/api/engine/agents", body)
    row = next(item for item in person("GET", "/api/engine/agents")["agents"] if item["agentId"] == "parts_check")
    assert row["mcpServers"] == ["cad"] and row["enabled"]
    saved = person("GET", "/api/registry/roster/parts_check")
    assert saved["harness"]["skills"] == ["cad_modeling.md"]
    prompt = person("GET", "/api/registry/roster/parts_check/system-prompt")["text"]
    assert prompt.strip() == proposal["instructions"]
    assert docs("sameEngineAgent", row, saved, prompt, body)


def test_studio_agent_profile_and_custom_tool_roundtrip(docs, person):
    tool = {"id": "post_tags", "kind": "tool", "mode": "create", "title": "Post tags",
            "description": "Make a short tag line.", "selected": True, "template": "{{topic|upper}} · {{tags|hashtags}}",
            "step": "Write the tags", "reason": "Same steps every time"}
    design = {"id": "social_editor", "name": "Instagram editor", "instructions": "Prepare draft captions.",
              "items": [tool, {**tool, "id": "skipped", "selected": False}]}
    models = person("GET", "/api/registry/models")
    roster_rows = person("GET", "/api/registry/roster")
    bases = docs("builderBases", {"models": models, "roster": roster_rows, "engineAgents": [], "statuses": {}})
    base = next(b for b in bases if b["id"] == "codex")
    choice = next(m for m in base["models"] if m["efforts"])
    placement = {"base": base["id"], "model": choice["id"], "effort": choice["efforts"][0]}
    body = docs("agentBody", design, placement)
    assert not any(tool[word] in json.dumps(body) for word in ("step", "reason"))                    # 카드에만 쓰는 말이라 저장으로 가지 않는다
    created = person("POST", "/api/engine/agents", body)
    assert created["agentId"] == design["id"] and created["instanceId"] == "nabla-social_editor"
    assert created["model"] == placement["model"] and created["effort"] == placement["effort"]
    assert (created["profileIcon"], created["profileColor"], created["profileHead"]) == ("pen", "amber", "band")      # Instagram 은 무엇을, editor 는 하는 일을 말한다(D769)
    saved = roster.get_agent(design["id"])
    assert saved["studioToolIds"] == ["post_tags"]
    library = person("GET", "/api/skills/studio_tool_post_tags")
    assert library["fields"]["procedure"] == tool["template"]
    assert library["fields"]["tags"] == "studio-tool"
    assert docs("sameEngineAgent", created, saved, design["instructions"], body)
    assert not docs("sameEngineAgent", created, saved, design["instructions"], {**body, "studioTools": []})
    assert not docs("sameEngineAgent", created, saved, design["instructions"], {**body, "effort": "other"})
    path = "/api/engine/agents/social_editor"
    for bad in ({"profileIcon": "../outside"}, {"profileColor": "url(bad)"}, {"profileIcon": []}, {"profileHead": "no-such-head"}):
        person("PUT", path, bad, status=(400,))
    for _ in range(2):
        edited = person("PUT", path, {"profileIcon": "flask", "profileColor": "violet", "profileHead": "egg"})
        assert (edited["profileIcon"], edited["profileColor"], edited["profileHead"]) == ("flask", "violet", "egg")
    assert person("GET", "/api/registry/roster/social_editor")["profileIcon"] == "flask"
    kept = person("PUT", path, {"delegatable": True})
    assert (kept["profileColor"], kept["profileHead"]) == ("violet", "egg")
    agent = chat_engine.find("social_editor")
    assert agent.summary["profileIcon"] == "flask"
    assert list(agent.mcp_servers) == ["studio_post_tags"]
    server = agent.mcp_servers["studio_post_tags"]
    messages = [{"method": "initialize"}, {"method": "tools/list"}, {"method": "tools/call", "params": {
        "name": "post_tags", "arguments": {"topic": "Design", "tags": "studio 서울 studio"}}}]
    data = "".join(json.dumps({"jsonrpc": "2.0", "id": i, **m}) + "\n" for i, m in enumerate(messages))
    result = subprocess.run([server["command"], *server["args"]], input=data, text=True, encoding="utf-8",
                            env=server["env"], check=True, capture_output=True, timeout=30)
    _, listed, called = [json.loads(line)["result"] for line in result.stdout.splitlines()]
    assert listed["tools"][0]["inputSchema"]["required"] == ["topic", "tags"]
    assert called["content"][0]["text"] == "DESIGN · #studio #서울"


def test_builder_rejects_unreviewable_tools_and_profiles(person):
    base = {"id": "bad_tool", "name": "Bad", "baseAgent": "claude"}
    tool = {"id": "tags", "title": "Tags", "description": "Tag line", "template": "{{text}}"}
    for patch in ({"studioTools": [{**tool, "command": "arbitrary"}]}, {"studioTools": [tool, tool]},
                  {"studioTools": [{**tool, "template": "{{text|shell}}"}]}, {"profileColor": "arbitrary"}, {"profileHead": "arbitrary"}):
        person("POST", "/api/engine/agents", {**base, **patch}, status=(400,))
        assert not roster.exists(base["id"])


def test_api_key_provider_agents_save_exact_model_without_silent_switch(docs, person):
    """지원하는 API 키 공급자 7종은 고른 모델을 바꾸지 않고 custom 로스터 에이전트로 저장되며 Agent Hub 에 바로 보인다."""
    # 실제 `registry/models.json` 에서 내장 API 행을 읽어 테스트 모델 목록에 싣는다(비밀 값 없음)
    real_models = json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))
    api_rows = [row for row in real_models if isinstance(row, dict) and row.get("interface") == "api"]
    existing_models = json.loads((storage.registry_dir() / "models.json").read_text(encoding="utf-8"))
    existing_ids = {row.get("id") for row in existing_models if isinstance(row, dict)}
    merged = [*existing_models, *(row for row in api_rows if row.get("id") not in existing_ids)]
    (storage.registry_dir() / "models.json").write_text(json.dumps(merged), encoding="utf-8")

    models = person("GET", "/api/registry/models")
    rows = person("GET", "/api/registry/roster")
    api_keys = [
        {"env": "DEEPSEEK_API_KEY", "provider": "deepseek", "configured": True},
        {"env": "OPENROUTER_API_KEY", "provider": "openrouter", "configured": True},
        {"env": "XAI_API_KEY", "provider": "xai", "configured": False},
    ]
    bases = docs("builderBases", {"roster": rows, "models": models, "engineAgents": [], "statuses": {}, "apiKeys": api_keys})
    by_provider = {base["provider"]: base for base in bases if base.get("kind") == "api"}
    assert set(by_provider) == {"anthropic", "openai", "google", "xai", "deepseek", "openrouter", "sakana"}
    assert (by_provider["deepseek"]["ready"], by_provider["openrouter"]["ready"], by_provider["xai"]["ready"]) == (True, True, False)
    assert "deepseek-chat" in (by_provider["deepseek"].get("discontinued") or [])
    assert "fugu-ultra-20260615" in (by_provider["sakana"].get("discontinued") or [])

    cases = [
        ("deepseek", "deepseek-api", "openai_compat", "DEEPSEEK_API_KEY", "deepseek-custom-v9"),
        ("openrouter", "openrouter-api", "openai_compat", "OPENROUTER_API_KEY", "vendor/nested-model:free"),
        ("xai", "grok-api", "openai_compat", "XAI_API_KEY", "grok-custom-9"),
        ("anthropic", "claude-api", "anthropic", "ANTHROPIC_API_KEY", "claude-custom-api"),
        ("openai", "openai-api", "openai_compat", "OPENAI_API_KEY", "openai-custom-api"),
        ("google", "gemini-api", "openai_compat", "GEMINI_API_KEY", "gemini-custom-api"),
        ("sakana", "sakana-api", "openai_compat", "SAKANA_API_KEY", "sakana-custom-api"),
    ]
    for provider, row_id, runtime, key_env, exact_model in cases:
        aid = f"{provider}_helper"
        agent = {"id": aid, "name": f"{provider.title()} Helper", "description": "Exact model agent.", "instructions": f"Use {provider} carefully."}
        doc = docs("apiAgentDoc", agent, {"base": row_id, "provider": provider, "model": exact_model}, models)
        saved = person("POST", "/api/registry/roster", doc)
        assert saved["runtime"] == runtime
        assert saved["engine"] == {"model_id": row_id, "model": exact_model, "submodel": exact_model, "submodels": [exact_model]}
        assert saved["auth"] == {"api_key_env": key_env}
        prompt = person("GET", f"/api/registry/roster/{aid}/system-prompt")
        person("PUT", f"/api/registry/roster/{aid}/system-prompt", {"text": agent["instructions"], "base_version": prompt["version"]})
        listed = next(row for row in person("GET", "/api/registry/roster") if row["id"] == aid)
        assert listed["agent_class"] == "custom"
        assert roster.node_overlay(roster.get_agent(aid))["model"] == {"id": row_id, "submodel": exact_model}
        assert person("GET", f"/api/registry/roster/{aid}/system-prompt")["text"] == agent["instructions"]


    # API 에이전트의 스킬과 지침도 등록 요청에서 함께 쓴다. 잘못된 문서로 먼저 실패시켜 복구를 확인한다.
    from backend import agent_specs, skill_store
    fields = docs("skillFields", SKILL)
    studio = {"newSkills": [fields], "instructions": "Check the part."}
    api_doc = {**doc, "id": "api_part_checker", "studio": studio}
    path = agent_specs.soul_path(api_doc["id"])
    person("POST", "/api/registry/roster", {**api_doc, "engine": {}}, status=(400,))
    assert skill_store.load(fields["name"]) is None and not path.exists()
    assert not roster.exists(api_doc["id"])
    saved = person("POST", "/api/registry/roster", api_doc)
    assert saved["harness"]["skills"] == [fields["name"] + ".md"] and "studio" not in saved
    assert skill_store.load(fields["name"]) is not None
    assert person("GET", "/api/registry/roster/api_part_checker/system-prompt")["text"] == studio["instructions"]
    person("POST", "/api/registry/roster", api_doc, status=(409,))


def test_studio_library_and_agent_links_share_one_approval(docs, person):
    fields = docs("skillFields", SKILL)
    tool = {"id": "parts", "title": "Part title", "description": "Format part numbers.", "template": "{{number|upper}}"}
    library = {"newSkills": [fields], "studioTools": [tool]}
    base = {"id": "part_builder", "name": "Part builder", "baseAgent": "claude"}
    path = "/api/engine/agents"
    person("POST", path, {**base, **library})
    roster = person("GET", "/api/registry/roster/part_builder")
    assert roster["harness"]["skills"] == [fields["name"] + ".md"]
    assert roster["studioToolIds"] == ["parts"]
    assert person("GET", "/api/skills/" + fields["name"])["fields"]["title"] == fields["title"]
    name = "studio_tool_parts"
    stored = person("GET", "/api/skills/" + name)
    assert stored["fields"]["procedure"] == tool["template"]
    assert stored["fields"]["visibility"] == "internal"
    listed = person("GET", "/api/skills")
    assert name in {row["name"] for row in listed["skills"]}
    assert name not in {row["id"] for row in person("GET", "/api/studio/skills")["skills"]}
    person("POST", path, {**base, "id": "part_reviewer", "name": "Part reviewer"})
    for _ in range(2):
        result = person("PUT", path + "/part_reviewer", {"library": {"newSkills": [fields], "studioToolIds": ["parts"]}})
        assert result["agentId"] == "part_reviewer"
    linked = person("GET", "/api/registry/roster/part_reviewer")
    assert linked["studioToolIds"] == ["parts"] and linked["harness"]["skills"] == roster["harness"]["skills"]
    person("PUT", path + "/part_reviewer", {"library": {"studioTools": [{**tool, "template": "{{other}}"}]}}, status=(400, 409))
    assert person("GET", "/api/skills/" + name)["fields"] == stored["fields"]
    from backend import skill_store, builder_library
    assert len(skill_store.references()[name + ".md"]["agents"]) == 2
    skill_store.update(name, skill_store.compose({**stored["fields"], "procedure": "{{number|slug}}"}))
    assert builder_library.resolve(["parts"])[0]["template"] == "{{number|slug}}"
    card = person("GET", "/api/studio/tools/parts")
    assert card["expression"] == "{{number|slug}}" and card["parameters"] == ["number"]
    assert set(card["attachedAgentIds"]) == {"part_builder", "part_reviewer"}
    assert card["provenance"]["createdBy"]["source"] == "builder"
    assert [row["id"] for row in chat_engine.tools_search({"query": "parts"})["tools"]] == ["parts"]
    saved = person("PUT", "/api/studio/tools/parts", {
        "name": "Short part", "description": "Shorten part numbers", "baseVersion": card["version"],
        "operation": "template", "expression": "{{number|upper}}",
    })
    assert builder_library.resolve(["parts"])[0]["template"] == "{{number|upper}}"
    assert chat_engine.tools_read("parts")["version"] == saved["version"]
    from backend import studio_tools
    assert studio_tools.call("parts", studio_tools.ToolCall(arguments={"number": "abc"}))["output"] == "ABC"
    published = person("POST", "/api/studio/tools/parts/publish", {"baseVersion": saved["version"]})
    assert published["shareUrl"] == "/api/studio/tools/parts"
    person("POST", "/api/studio/tools/parts/unpublish", {"baseVersion": saved["version"]}, status=(409,))
    person("DELETE", "/api/studio/tools/parts?baseVersion=" + published["version"], status=(409,))


def test_new_tools_and_skills_share_agent_registration_and_rollback(docs, person):
    from backend import skill_store

    tool = {"id": "part-id", "name": "Part id", "description": "Read the id", "icon": "tag",
            "operation": "json_pointer", "expression": "/id"}
    body = docs("agentBody", {**DESIGNER, "newTools": [tool]}, {"base": "claude", "model": None})
    path = "/api/engine/agents"
    for invalid in ({"target_agent_id": "other"}, {"id": "bad", "expression": "no-pointer"},
                    {"id": "bad", "operation": "mcp", "expression": "", "serverId": "unapproved", "toolName": "read"}):
        person("POST", path, {**body, "newTools": [tool, {**tool, **invalid}]}, status=(400, 409))
        assert roster.get_agent(DESIGNER["id"]) is None
        assert skill_store.load(SKILL["name"]) is None
        person("GET", "/api/studio/tools/part-id", status=(404,))
    person("POST", path, body)
    for kind, ident, icon in (("skills", SKILL["name"], SKILL["icon"]), ("tools", tool["id"], tool["icon"])):
        card = person("GET", f"/api/studio/{kind}/{ident}")
        assert card["icon"] == icon and card["visibility"] == "private"
        assert card["attachedAgentIds"] == [DESIGNER["id"]]
        assert card["provenance"]["createdBy"]["source"] == "builder"


def test_studio_library_registration_rolls_back_only_its_own_writes(docs, person):
    from backend import skill_store
    fields = docs("skillFields", SKILL)
    tool = {"id": "keep", "title": "Keep", "description": "Label.", "template": "{{label}}"}
    base = {"id": "library_owner", "name": "Owner", "baseAgent": "claude"}
    person("POST", "/api/engine/agents", {**base, "studioTools": [tool]})
    person("POST", "/api/engine/agents", {
        **base, "id": "conflicting", "newSkills": [fields],
        "studioTools": [{**tool, "template": "{{label|upper}}"}],
    }, status=(400,409))
    assert skill_store.load(fields["name"]) is None
    assert skill_store.load("studio_tool_keep") is not None
    person("GET", "/api/registry/roster/conflicting", status=(404,))


@pytest.mark.parametrize("old", [False, True])
def test_an_old_agent_card_keeps_its_receipt_but_cannot_change_other_fields(person, old):
    from backend import atomic_io, capability_suggestions as cards

    path = "/api/engine/capability-suggestions"
    agent = {"id": "proof", "name": "Proof", "description": "Proofread.", "instructions": "Check spelling."}
    plan = {"version": 1, "type": "capability_suggestion", "id": "plan", "question": "Add?", "reason": "Proofread",
            "agent": agent, "items": []}
    body = {"threadId": "thread", "messageId": "message", "action": "dismiss", "suggestion": plan}
    reviewed = cards.Decision.model_validate(body).model_dump(exclude={"item_id"})
    reviewed["suggestion"]["agent"]["delegatable"] = old
    receipt = {"id": "plan", "version": 1, "status": "dismissed", "items": []}
    key = cards._hash(["thread", "message"])
    record = storage.root() / "config" / "capability-decisions" / f"{key}.json"
    atomic_io.write_json(record, {"fingerprint": cards._hash(reviewed), "result": receipt})
    before = record.read_bytes()
    assert person("POST", path, body) == receipt
    agent["delegatable"] = old
    assert person("POST", path, body) == receipt
    agent["instructions"] = "Something else"
    person("POST", path, body, status=(409,))
    assert record.read_bytes() == before


def test_studio_library_changes_need_the_browser_even_with_policy_off(tmp_path, monkeypatch):
    from backend import approval_policy, atomic_io

    world(tmp_path, monkeypatch)
    client = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000))
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "none"})
    headers = {"Authorization": "Bearer " + TEST_API_TOKEN}
    tool = {"id": "label", "title": "Label", "description": "Format a label.", "template": "{{text}}"}
    plan = {"id": "new_builder", "name": "Builder", "baseAgent": "claude"}
    profile = [{"profileColor": "teal"}, {"profileIcon": "chart"}, {"profileHead": "egg"}]
    for field in [*profile, {"studioTools": [tool]}, {"studioToolIds": ["label"]}, {"newSkills": []}, {"newTools": []}]:
        assert client.post("/api/engine/agents", headers=headers, json={**plan, **field}).status_code == 403
    for change in [*profile, {"library": {"studioTools": [tool]}}, {"tools": ["label"]}]:
        assert client.put("/api/engine/agents/new_builder", headers=headers, json=change).status_code == 403
    assert client.post("/api/registry/roster", headers=headers, json={"studio": {}}).status_code == 403
    assert roster.get_agent("new_builder") is None


def test_inline_decisions_are_independent_and_bound_to_the_reviewed_message(person):
    path = "/api/engine/capability-suggestions"
    person("POST", "/api/engine/agents", {"id": "editor", "name": "Editor", "baseAgent": "claude"})
    draft = {field: SKILL[field] for field in ("whenToUse", "tools", "task", "procedure", "checks")}
    items = [{"status": "pending", "title": name, "description": "Review the draft.", "icon": "book",
              "kind": "skill", "mode": "create", "skill": draft, "id": name, "target_agent_id": "editor"}
             for name in ("draft", "review")]
    plan = {"version": 1, "type": "capability_suggestion", "id": "plan", "question": "Add?", "reason": "Review",
            "items": items}
    base = {"threadId": "thread", "messageId": "message", "suggestion": plan}
    dismiss = {**base, "action": "dismiss", "item_id": "draft"}
    accept = {**base, "action": "accept", "item_id": "review", "selected_ids": ["review"], "target_agent_id": "editor"}
    for _ in range(2):
        assert person("POST", path, dismiss)["items"] == [{"id": "draft", "status": "dismissed"}]
        assert person("POST", path, accept)["items"] == [{"id": "review", "status": "applied"}]
    assert roster.get_agent("editor")["harness"]["skills"] == ["review.md"]
    assert person("GET", "/api/skills/review")["fields"]["procedure"] == SKILL["procedure"]
    person("POST", path, {**accept, "item_id": "draft"}, status=(400,))
    person("POST", path, {**accept, "item_id": "draft", "selected_ids": ["draft"]}, status=(409,))
    person("POST", path, {**accept, "suggestion": {**plan, "question": "Changed?"}}, status=(409,))
    person("POST", path, {**base, "action": "dismiss"}, status=(409,))
    person("GET", "/api/skills/draft", status=(404,))


@needs("backend.mcp")
def test_fallback_tool_is_a_reusable_studio_item_and_rolls_back_on_failure(person, monkeypatch):
    from backend import builder_library, skill_store
    from backend.mcp import registry

    path = "/api/engine/capability-suggestions"
    item = {"id": "dedupe", "kind": "tool", "mode": "create", "template": "unique_lines", "title": "Unique lines",
            "description": "Keep first occurrences.", "icon": "layers", "status": "pending"}
    plan = {"version": 1, "type": "capability_suggestion", "id": "plan", "question": "Add?", "reason": "Review",
            "agent": {"id": "editor", "name": "Editor", "description": "Review drafts.", "instructions": "Read."},
            "items": [item]}
    body = {"threadId": "chat", "messageId": "one", "suggestion": plan, "action": "accept",
            "selected_ids": ["dedupe"], "baseAgent": "claude"}
    with monkeypatch.context() as patch:
        def reject(_body):
            raise ValueError("Unavailable")
        patch.setattr(chat_engine, "create_agent", reject)
        assert person("POST", path, body)["status"] == "failed"
    with pytest.raises(KeyError):
        registry.get_server("dedupe")
    assert skill_store.load("studio_tool_dedupe") is None
    person("GET", "/api/studio/tools/dedupe", status=(404,))
    result = person("POST", path, body)
    assert result["status"] == "applied"
    assert person("POST", path, body) == result
    stored = person("GET", "/api/skills/studio_tool_dedupe")
    assert stored["fields"]["procedure"] == "unique_lines"
    assert builder_library.resolve(["dedupe"])[0]["serverId"] == "dedupe"
    person("POST", "/api/engine/agents", {"id": "second", "name": "Second", "baseAgent": "claude",
                                           "studioToolIds": ["dedupe"]})
    for agent in ("editor", "second"):
        overlay = chat_engine.overlay({"agentId": agent, "threadId": "chat", "runtimeMode": "approval-required"})
        assert overlay["mcpServers"]["dedupe"]["args"][-2:] == ["dedupe", "unique_lines"]
    used = skill_store.references()["studio_tool_dedupe.md"]["agents"]
    assert {agent["id"] for agent in used} == {"editor", "second"}
    card = person("GET", "/api/studio/tools/dedupe")
    assert card["operation"] == "mcp" and card["serverId"] == "dedupe"
    assert set(card["attachedAgentIds"]) == {"editor", "second"}


def test_agent_builder_persists_all_runtime_modes_and_enforces_auto_ceiling(docs, person):
    """AgentCard 에서 고른 네 가지 RuntimeMode 가 백엔드에 정확히 저장·구분되고, auto 상한은 full-access 를 거절한다."""
    cases = [
        ("mode_supervised", "approval-required", "research", "approval-required", True),
        ("mode_edits", "auto-accept-edits", "edits", "auto-accept-edits", False),
        ("mode_auto", "auto", "full", "auto", False),
        ("mode_full", "full-access", "full", "full-access", False),
    ]
    for aid, chosen_mode, expected_ceiling, expected_runtime_mode, expected_memory_ro in cases:
        plan = {**REVIEWER, "id": aid, "name": aid, "skills": [], "runtimeMode": chosen_mode}
        body = docs("agentBody", plan, {"base": "claude", "model": None, "runtimeMode": chosen_mode})
        created = person("POST", "/api/engine/agents", body)
        assert created["permissionCeiling"] == expected_ceiling
        assert created["runtimeModeCeiling"] == expected_runtime_mode
        assert created["memoryReadOnly"] is expected_memory_ro
        saved_roster = person("GET", f"/api/registry/roster/{aid}")
        prompt = person("GET", f"/api/registry/roster/{aid}/system-prompt")["text"]
        assert docs("sameEngineAgent", created, saved_roster, prompt, body)
        if chosen_mode == "auto":
            full_body = docs("agentBody", plan, {"base": "claude", "model": None, "runtimeMode": "full-access"})
            assert not docs("sameEngineAgent", created, saved_roster, prompt, full_body)
        elif chosen_mode == "full-access":
            auto_body = docs("agentBody", plan, {"base": "claude", "model": None, "runtimeMode": "auto"})
            assert not docs("sameEngineAgent", created, saved_roster, prompt, auto_body)

    # auto 상한은 auto 를 허용하고 full-access 는 거절한다
    assert chat_engine.overlay({"agentId": "mode_auto", "threadId": "t-auto", "runtimeMode": "auto"})["refusal"] is None
    refused = chat_engine.overlay({"agentId": "mode_auto", "threadId": "t-auto", "runtimeMode": "full-access"})
    assert refused["refusal"]["code"] == "runtime_mode_above_ceiling"

    # 권한 상한보다 넓은 runtimeModeCeiling 조합은 거절된다
    person("POST", "/api/engine/agents", {
        "id": "bad_pair", "name": "Bad Pair", "baseAgent": "claude",
        "permissionCeiling": "research", "runtimeModeCeiling": "full-access",
    }, status=(400,))


def test_capability_skill_normalization_and_guide_examples(person):
    from backend import capability_suggestions

    guide = (REPO_ROOT / "backend" / "guides" / "skills" / "build_capability.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```nabla-capability\r?\n([\s\S]*?)\r?\n```", guide)
    assert blocks
    for raw in blocks:
        capability_suggestions.Suggestion.model_validate(json.loads(raw))

    path = "/api/engine/capability-suggestions"
    person("POST", "/api/engine/agents", {"id": "helper", "name": "Helper", "baseAgent": "claude"})
    draft = {
        "whenToUse": "When notes need organizing.",
        "tools": [],
        "task": "Summarize notes.",
        "procedure": ["1. Read.", "2. List tasks."],
        "checks": ["- No invented dates."],
    }
    plan = {
        "version": 1,
        "type": "capability_suggestion",
        "id": "organize_plan",
        "question": "Add skill?",
        "reason": "Keep notes structured.",
        "items": [{
            "id": "organize_notes",
            "kind": "skill",
            "mode": "create",
            "title": "Organize notes",
            "description": "Structure notes into tasks.",
            "icon": "list-checks",
            "status": "pending",
            "target_agent_id": "helper",
            "skill": draft,
        }],
    }
    accepted = person("POST", path, {
        "threadId": "thread-1",
        "messageId": "msg-1",
        "action": "accept",
        "suggestion": plan,
        "item_id": "organize_notes",
        "selected_ids": ["organize_notes"],
        "target_agent_id": "helper",
    })
    assert accepted["items"] == [{"id": "organize_notes", "status": "applied"}]
    saved = person("GET", "/api/skills/organize_notes")["fields"]
    assert saved["tools"] == "none"
    assert saved["procedure"] == "1. Read.\n2. List tasks."
    assert saved["checks"] == "- No invented dates."

    for bad_skill in (
        {**draft, "tools": [123]},
        {**draft, "tools": ["shell\nweb"]},
        {**draft, "procedure": []},
        {**draft, "checks": ["   "]},
    ):
        bad_plan = {**plan, "items": [{**plan["items"][0], "id": "bad_skill", "skill": bad_skill}]}
        person("POST", path, {
            "threadId": "thread-1",
            "messageId": "msg-2",
            "action": "accept",
            "suggestion": bad_plan,
            "item_id": "bad_skill",
            "selected_ids": ["bad_skill"],
            "target_agent_id": "helper",
        }, status=(400,))


def test_workflow_card_keeps_decision_routes_and_pinned_version(docs, person):
    spec = {"tool": "bug", "version": "a" * 64, "input": "query"}
    gate = {**CHECKED["steps"][0], "decision": spec}
    actions = [{"id": name, "name": name, "agent": "codex", "task": "Act", "after": ["draft"], "when": name}
               for name in ["yes", "no", "unsure"]]
    flow = docs("workflowDocument", {**CHECKED, "steps": [gate, *actions]})
    first = flow["graph"]["nodes"][0]
    assert first["decision"] == spec and first["output_contract"] == "structured_json"
    assert not flow["graph"]["parallel_groups"]
    assert [e["condition"] for e in flow["graph"]["edges"]] == [f"output.route == '{s['when']}'" for s in actions]
    person("POST", "/api/structures", flow)
    saved = person("GET", "/api/structures/checked_flow")
    assert docs("holds", saved, flow)
    first["decision"]["version"] = "b" * 64
    assert not docs("holds", saved, flow)
    shown = docs("savedBuild", saved)["nodes"]
    assert shown[0]["decision"] == spec and [s["when"] for s in shown[1:]] == ["yes", "no", "unsure"]

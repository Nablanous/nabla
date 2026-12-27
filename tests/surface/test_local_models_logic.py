"""Local models 화면의 순수 판정 - `frontend/src/features/agent-hub/connect/localModels.js` 를 node 로 불러 잰다(D768)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "connect" / "localModels.js"
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...args) ?? null)))
"""
LABS = "http://127.0.0.1:47600"
EP = "ep_0123456789abcdef"


@pytest.fixture
def js(tmp_path):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")

    def call(*calls):
        (tmp_path / "run.mjs").write_text(RUNNER, encoding="utf-8")
        (tmp_path / "calls.json").write_text(json.dumps([[fn, args] for fn, *args in calls]), encoding="utf-8")
        proc = subprocess.run([node, str(tmp_path / "run.mjs"), str(MODULE), str(tmp_path / "calls.json")],
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert proc.returncode == 0, proc.stderr[-2000:]
        return json.loads(proc.stdout)

    return call


def labs(**fields) -> dict:
    return {"ref": f"labs:{EP}", "id": "ticket-sorter@r3", "server_kind": "labs", "role": "utility_text", "agent_capable": False, "endpoint_id": EP,
            "base_url": f"{LABS}/serve/{EP}@r3/v1", "display_name": "Ticket sorter", "summary": "Sorts a ticket.", "instructions": "One word.", "efforts": [], **fields}


def ollama(name: str = "qwen3:8b", **fields) -> dict:
    return {"ref": f"ollama:{name}", "id": name, "server_kind": "ollama", "role": "agent", "agent_capable": True,
            "base_url": "http://127.0.0.1:11434/v1", "ollama_root": "http://127.0.0.1:11434", "efforts": [], **fields}


def found(*models, **fields) -> dict:
    return {"agent_models": [m for m in models if m["agent_capable"]], "non_agent_models": [m for m in models if not m["agent_capable"]],
            "labs_endpoints": [m for m in models if m["server_kind"] == "labs"], "servers": [], **fields}


def test_the_list_holds_only_models_that_can_be_used_here(js):
    """Labs 의 모델이 먼저 서고, 클라우드에서 도는 모델 · 쓸 곳이 없는 모델 · 이름표 없는 모델은 싣지 않는다."""
    data = found(ollama(), ollama("gpt-oss:120b-cloud", runs_elsewhere=True), ollama("bge-m3", role="embedding", agent_capable=False),
                 ollama("llava-scan", role="vision", agent_capable=False), {**ollama("odd"), "ref": None}, labs(), labs(ref="labs:ep_e", role="embedding"))
    models, nothing = js(("modelsOf", data), ("modelsOf", None))
    assert [m["ref"] for m in models] == [f"labs:{EP}", "ollama:qwen3:8b", "ollama:bge-m3"] and nothing == []


@pytest.mark.parametrize("model,name,fact,agent,tool,memory", [
    (labs(), "Ticket sorter", "Sorts a ticket.", False, True, False),
    (labs(role="agent", agent_capable=True, summary=None), "Ticket sorter", "Labs", True, True, False),
    (ollama(), "qwen3:8b", "Ollama", True, True, False),
    (labs(role="agent", agent_capable=True, use_as="agent"), "Ticket sorter", "Sorts a ticket.", True, True, False),
    (labs(role="agent", agent_capable=True, use_as="tool"), "Ticket sorter", "Sorts a ticket.", False, True, False),
    (labs(use_as="agent"), "Ticket sorter", "Sorts a ticket.", False, True, False),
    (ollama("bge-m3", role="embedding", agent_capable=False), "bge-m3", "Ollama", False, False, True),
    (labs(role="embedding"), "Ticket sorter", "Sorts a ticket.", False, False, False),
    (labs(summary="", runs_on="RunPod 4090", locality="remote"), "Ticket sorter", "RunPod 4090", False, True, False),
], ids=["labs tool", "labs agent", "ollama agent", "chosen as an agent in labs", "chosen as a tool in labs", "chosen for a use it can't do", "embedding", "labs embedding",
        "labs on another computer"])
def test_each_model_offers_only_what_it_can_do(js, model, name, fact, agent, tool, memory):
    assert js(("modelName", model), ("modelFact", model), ("canBeAgent", model), ("canBeTool", model), ("canBeMemory", model)) == [name, fact, agent, tool, memory]


def test_a_model_says_which_computer_it_runs_on(js):
    """Labs 의 모델은 사람이 더한 다른 컴퓨터에서도 돈다(D811). 고르는 칸은 서버와 컴퓨터마다 묶는다."""
    far, unnamed, here = labs(runs_on="RunPod 4090", locality="remote"), labs(runs_on=None, locality="remote"), labs(runs_on=None, locality="local")
    models = (far, unnamed, here, ollama())
    assert js(*(("computerOf", model) for model in models)) == ["RunPod 4090", "another computer", "this computer", "this computer"]
    assert js(*(("groupOf", model) for model in models)) == ["Labs · RunPod 4090", "Labs", "Labs", "Ollama"]


@pytest.mark.parametrize("model,only", [
    (ollama(capabilities=["completion", "tools"], supports_tools=True), False),
    (ollama("gemma3:4b", capabilities=["completion", "vision"], supports_tools=False), True),
    (ollama(server_kind="lmstudio", capabilities=[], supports_tools=False), False),
    (labs(role="agent", agent_capable=True, capabilities=["completion"], supports_tools=False), True),
], ids=["calls tools", "says it can't", "says nothing", "labs without tools"])
def test_a_model_that_cannot_call_tools_is_chat_only(js, model, only):
    assert js(("chatOnly", model)) == [only]


@pytest.mark.parametrize("agent,api,here", [
    ({}, {"base_url": "http://127.0.0.1:11434/v1"}, True),
    ({}, {"base_url": f"{LABS}/serve/{EP}@r3/v1"}, True),
    ({}, {"base_url": "http://localhost:1234/v1"}, True),
    ({}, {"base_url": "https://openrouter.ai/api/v1"}, False),
    ({}, {"base_url": "http://127.0.0.1:11434/v1", "api_key_env": "LOCAL_KEY"}, False),
    ({"runtime": "cli"}, {"base_url": "http://127.0.0.1:11434/v1"}, False),
    ({"source": "builtin"}, {"base_url": "http://127.0.0.1:11434/v1"}, False),
    ({}, None, False),
], ids=["ollama", "labs", "localhost", "remote", "asks for a key", "cli", "bundled", "no row"])
def test_which_agents_run_on_a_local_model(js, agent, api, here):
    assert js(("onLocalModel", {"runtime": "openai_compat", "source": "user", **agent}, {"api": api} if api else None)) == [here]


def test_a_labs_model_nabla_cannot_use_says_why(js):
    bad = labs(base_model="org/sorter, Qwen/Qwen3-4B", labs_verdict={"acceptable": False, "reasons": [{"detail": "This model isn't checked yet."}, {"detail": "It has no name."}]})
    good = labs(labs_verdict={"acceptable": True, "reasons": []})
    silent = labs(labs_verdict={"acceptable": False, "reasons": []})
    assert js(("refusedModels", found(bad, good, silent))) == [[
        {"name": "Ticket sorter", "origin": "org/sorter, Qwen/Qwen3-4B", "why": "This model isn't checked yet."},
        {"name": "Ticket sorter", "origin": labs()["id"], "why": "Nabla can't use this model"}]]


@pytest.mark.parametrize("models,why", [
    ([labs(labs_verdict={"acceptable": False, "reasons": [{"detail": "This model isn't checked yet."}]})], "This model isn't checked yet."),
    ([labs(role="ocr_parsing", labs_verdict={"acceptable": True, "reasons": []})], "Nabla can't use this kind of model in agents or tools yet."),
    ([], "Nabla can't see this model yet. Try again in a moment."),
], ids=["refused", "reads pages", "not seen"])
def test_making_something_with_a_labs_model_says_why_it_cannot(js, models, why):
    """기다리면 되는 일과 기다려도 안 되는 일을 가른다."""
    assert js(("whyUnusable", found(*models), {"ref": f"labs:{EP}", "title": "Ticket sorter"})) == [why]


def test_labs_is_named_only_while_a_model_is_on(js):
    """Labs 는 Nabla 가 필요할 때 띄운다 - 켜 둔 모델이 없는데 떠 있다는 것은 사람에게 아무 뜻이 없다."""
    ollama_server = {"kind": "ollama", "label": "Ollama", "base_url": "http://127.0.0.1:11434/v1", "reachable": True}
    servers = [{"kind": "labs", "label": "Labs", "base_url": f"{LABS}/published/v1/endpoints", "reachable": True}, ollama_server]
    off = [{**servers[0], "reachable": False}, ollama_server]
    assert js(("serverNames", found(labs(), servers=servers)), ("serverNames", found(servers=servers)), ("serverNames", found(servers=off)), ("serverNames", None)) == [
        "Labs · Ollama", "Ollama", "Ollama", ""]


def test_a_saved_model_that_is_gone_never_shows_a_raw_id(js):
    models = [labs(), ollama()]
    assert js(*(("nameOfRef", ref, models) for ref in (f"labs:{EP}", "ollama:qwen3:8b", "ollama:gone:4b", "labs:ep_ffffffffffffffff", None))) == [
        "Ticket sorter", "qwen3:8b", "gone:4b", "", ""]


def agent(aid: str, **engine) -> dict:
    return {"id": aid, "name": aid.title(), "engine": {"model_id": aid, **engine}}


def row(rid: str, url: str, model: str = "m", interface: str = "api") -> dict:
    return {"id": rid, "interface": interface, "api": {"base_url": url, "model": model}}


SERVERS = [{"kind": "ollama", "base_url": "http://127.0.0.1:11434/v1"}, {"kind": "lmstudio", "base_url": "http://127.0.0.1:1234/v1"},
           {"kind": "labs", "base_url": f"{LABS}/published/v1/endpoints"}]


def test_what_was_made_from_a_model_sits_under_it(js):
    """Labs 의 모델은 판이 올라가도 같은 모델이다. 모델을 지금 찾지 못한 것은 뒤로 모인다."""
    models = [labs(), ollama(), ollama("spare")]
    roster = [agent("writer"), agent("sorter"), agent("lost"), agent("cloud"), agent("claude"), agent("proxy"), agent("rowless")]
    rows = [row("writer", "http://localhost:11434/v1/", "qwen3:8b"), row("sorter", f"{LABS}/serve/{EP}@r1/v1", "ticket-sorter@r1"),
            row("lost", "http://localhost:1234/v1", "gone"), row("cloud", "https://api.example.com/v1", "x"), row("claude", None, interface="cli"),
            row("proxy", "http://127.0.0.1:4000/v1", "x")]
    [agents, before] = js(("localAgents", roster, rows, {"servers": SERVERS}), ("localAgents", roster, rows, None))
    assert [a["id"] for a in agents] == ["writer", "sorter", "lost"] and before == []         # 이 화면이 묻지 않는 서버의 에이전트는 다른 자리에 선다
    tools = [{"id": "sort", "model": f"labs:{EP}"}, {"id": "old", "model": "ollama:gone"}]
    [uses, unused] = js(("usesOf", models, tools, agents), ("usesOf", [ollama("spare"), ollama()], [], [agents[0]]))
    assert [(r["model"]["ref"], [t["id"] for t in r["tools"]], [a["id"] for a in r["agents"]]) for r in uses["rows"]] == [
        (f"labs:{EP}", ["sort"], ["sorter"]), ("ollama:qwen3:8b", [], ["writer"]), ("ollama:spare", [], [])]
    assert ([t["id"] for t in uses["orphans"]["tools"]], [a["id"] for a in uses["orphans"]["agents"]]) == (["old"], ["lost"])
    assert [r["model"]["ref"] for r in unused["rows"]] == ["ollama:qwen3:8b", "ollama:spare"]


@pytest.mark.parametrize("model,engine,url,name,same", [
    (ollama(), {}, "http://127.0.0.1:11434/v1/", "qwen3:8b", True), (ollama("qwen3:latest"), {}, "http://127.0.0.1:11434/v1", "qwen3", True),
    (ollama(), {"submodel": "qwen3:8b"}, "http://127.0.0.1:11434/v1", "other", True), (ollama(), {}, "http://127.0.0.1:11434/v1", "qwen3:4b", False),
    (ollama(), {}, "http://127.0.0.1:1234/v1", "qwen3:8b", False), (labs(), {}, f"{LABS}/serve/{EP}@r9/v1", "ticket-sorter@r9", True),
    (labs(), {}, f"{LABS}/serve/ep_0123456789abcdee@r3/v1", "ticket-sorter@r3", False),
], ids=["same", "no tag", "picked model", "other tag", "other server", "new revision", "other endpoint"])
def test_an_agent_is_matched_to_the_model_it_runs_on(js, model, engine, url, name, same):
    assert js(("isModelOf", model, {"agent": agent("a", **engine), "row": row("a", url, name)})) == [same]


def test_an_agent_knows_its_model_in_labs_even_when_it_is_off(js):
    """꺼진 모델은 발견 답에 없다 - 에이전트의 화면이 Labs 의 그 모델을 여는 이름은 주소에서 읽는다."""
    rows = [row("a", f"{LABS}/serve/{EP}@r3/v1"), row("a", "http://127.0.0.1:11434/v1"), row("a", f"https://labs.example.com/serve/{EP}@r3/v1"), row("a", None, interface="cli"), None]
    assert js(*(("labsEndpointOf", entry) for entry in rows)) == [EP, "", "", "", ""]


def test_memory_uses_the_server_the_model_is_on(js):
    local, studio = ollama("bge-m3"), {**ollama("nomic"), "server_kind": "lmstudio", "base_url": "http://127.0.0.1:1234/v1"}
    assert js(("memoryBody", local), ("memoryBody", studio)) == [
        {"provider": "ollama", "base_url": "http://127.0.0.1:11434", "model": "bge-m3"}, {"provider": "openai", "base_url": "http://127.0.0.1:1234/v1", "model": "nomic"}]
    assert js(("usedForMemory", {"provider": "ollama", "model": "bge-m3"}, local), ("usedForMemory", {"provider": "none", "model": "bge-m3"}, local),
              ("usedForMemory", None, local)) == [True, False, False]


# ── 도구 ─────────────────────────────────────────────────────────────────────
def test_a_tool_starts_with_the_words_written_in_labs(js):
    limits = {"name": 6, "description": 200, "instructions": 8192}
    assert js(("wordsOf", labs(), limits), ("wordsOf", ollama(), limits), ("wordsOf", None, limits)) == [
        {"name": "Ticket", "description": "Sorts a ticket.", "instructions": "One word."}, {"name": "qwen3:", "description": "", "instructions": ""},
        {"name": "", "description": "", "instructions": ""}]


def test_a_tool_needs_a_model_a_name_and_what_it_does(js):
    draft = {"model": f"labs:{EP}", "name": " Sorter ", "description": " Sorts. ", "instructions": " One word.\n"}
    assert js(("toolProblem", draft), ("toolProblem", {**draft, "model": ""}), ("toolProblem", {**draft, "name": "  "}), ("toolProblem", {**draft, "description": ""})) == [
        "", "Choose a model", "Give the tool a name", "Say what the tool does"]
    assert js(("toolBody", draft), ("toolDefinition", draft)) == [
        {"name": "Sorter", "description": "Sorts.", "operation": "model", "model": f"labs:{EP}", "expression": "One word."},
        {"operation": "model", "model": f"labs:{EP}", "expression": "One word."}]


@pytest.mark.parametrize("name,model,taken,ident", [
    ("Ticket sorter", labs(), [], "ticket_sorter"), ("Ticket sorter", labs(), ["ticket_sorter", "ticket_sorter_2"], "ticket_sorter_3"),
    ("티켓 분류", labs(), [], "ticket_sorter"), ("분류", ollama(), [], "qwen3_8b"), ("분류", None, [], "local_tool"),
    ("a" * 80, labs(), [], "a" * 48), ("--", {**ollama(), "id": "모델"}, [], "local_tool"),
])
def test_a_tool_id_comes_from_its_name(js, name, model, taken, ident):
    assert js(("toolId", name, model, taken)) == [ident]

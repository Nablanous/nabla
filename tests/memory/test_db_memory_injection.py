"""세션을 시작할 때 노드가 기억에 대해 듣는 말과 노드의 기억 다리(D175 · D796 · D799) — 실제 러너(`TeamRunner`) + mock 어댑터 + 두 백엔드.

기억의 글은 이 PC 에서 도는 모델의 노드(`here`)에만 실린다. 벤더 세션의 첫 호출에만 `## Memory` 절이 실리고 그 항목이 기록의 `received.memory` 에 남는다. 이어지는 호출(재개 열쇠가 있는
세션)은 대화가 이미 꾸러미를 들고 있어 다시 싣지 않는다. 그 판단은 실제 전송 직전, 세션 잠금 안에서 한다(교차 검토 P1-2) — JSON 재요청 · 폴백 · 세션을 나눠 쓰는 평행 노드가 같은 규칙을
지난다. MCP 를 받는 어댑터(claude · codex · Antigravity · ACP)의 노드에는 그 세션에 묶인 기억 열쇠가 든 다리가 호출의 노드 사본으로 가고, 무엇을 찾을 수 있는지만 듣는다 — 어댑터마다 따로 판정하고(P1-3)
run 이 끝나면 열쇠는 걷힌다. API 모델의 노드는 다리 대신 찾기와 읽기 둘을 받고 차례마다 그 말을 듣는다(`test_db_memory_lookup.py`). 찾을 길도 없고 이 PC 의 모델도 아닌 노드는 아무 말도 듣지 않는다.
"""
from __future__ import annotations

import asyncio
import json

import pytest
import sqlalchemy as sa

from backend import design_assistant
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.memory import database as memory_database
from backend.memory.keys import ACCESS_ENV, BRIDGE, ENV, MemoryKeys
from backend.memory.models import Caller, WriteRequest
from backend.memory.store import CANDIDATES, MemoryStore

from _m2_helpers import MODELS, edge, make_runner, node, run, team
from _optional import needs

# 서버로 도는 run 은 늘 자기 주소를 안다(`local_exec_host` → `self_address.own_base()`) - 기억 다리가 돌아올 곳이다. 없으면 다리를 붙이지 않는다
OWN = "http://127.0.0.1:8123"

V = {"verdict": "pass|fail", "feedback": "str"}
F = json.dumps({"verdict": "fail", "feedback": "no"})


HERE = next(row for row in MODELS if row["id"] == "qwen-local")


def here(nid, prompt="do the thing", **extra):
    """이 PC 의 모델 서버에서 도는 모델의 노드 — 글이 이 PC 를 떠나지 않으므로 기억의 글을 받는다."""
    return node(nid, prompt, model={"id": HERE["id"]}, **extra)


def _seed(body="The project codename is BLUE-HERON-7."):
    return MemoryStore(embedder=None, decay_every=0).write(Caller(), WriteRequest(scope="personal", body=body))["id"]


class Resumable(MockAdapter):
    """앞 호출의 대화를 잇는 실행체 — 이 PC 의 모델은 벤더 세션이 없어도 세션 층의 대화 기록(`api_memory`)으로 잇는다."""
    prompts: list[tuple[str, str, str]] = []

    def __init__(self, entry, **kw):
        super().__init__(entry, **kw)
        self.supports_session = True

    async def call(self, prompt, node_spec, ws, *, resume_token=None, **kw):
        type(self).prompts.append((node_spec["id"], resume_token, prompt))
        if node_spec["id"] == "worker":
            n = self._counts.get("worker", 0)
            self._counts["worker"] = n + 1
            return AdapterResult(text=f"attempt {n + 1}", duration=0.0, ok=True, session_token="sess-1")
        return await super().call(prompt, node_spec, ws, resume_token=resume_token, **kw)


def _loop_team():
    return team([here("worker", "implement", memory="session"),
                 here("verifier", output_contract="structured_json", output_schema=dict(V))],
                [edge("worker", "verifier"),
                 edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
                "worker")


def test_only_the_first_call_of_a_vendor_session_gets_the_pack(memdb, tmp_path):
    mid = _seed()
    Resumable.prompts = []
    out, _ = run(_loop_team(), tmp_path, query="What is the project codename?",
                 factory=lambda e: Resumable(e, scripted={"verifier": [F]}))
    worker = [(tok, p) for nid, tok, p in Resumable.prompts if nid == "worker"]
    assert [tok for tok, _ in worker] == [None, "sess-1", "sess-1"]
    assert "## Memory" in worker[0][1] and "BLUE-HERON-7" in worker[0][1]
    assert all("## Memory" not in p for _, p in worker[1:]), "the resumed vendor session got the pack again"
    records = [e for e in out["node_executions"] if e["node"] == "worker"]
    assert records[0]["received"] == {"memory": [mid]} and all("received" not in e for e in records[1:])
    # 재개 열쇠가 없는 노드(mock verifier)는 호출마다 새 대화라 매번 받는다
    verifier = [e for e in out["node_executions"] if e["node"] == "verifier"]
    assert verifier and all(e.get("received") == {"memory": [mid]} for e in verifier)


def _core_block(agent, body="Next: fix the parser."):
    from backend.memory import core

    return core.create(MemoryStore(embedder=None, decay_every=0), Caller(), {"agent_id": agent, "label": "working", "body": body, "mutability": "agent_owned"})


def test_a_core_block_reaches_the_first_prompt_and_the_record_by_default(memdb, tmp_path):
    """블록이 첫 프롬프트의 울타리 안에 실리고 그 호출의 기록(`received.core_blocks`)에 판과 함께 남는다."""

    Resumable.prompts = []
    agent = "qwen-local"
    block = _core_block(agent, "Core-note-CANARY-7.")
    wrk = {**here("worker", "implement", memory="session"), "agent_ref": agent}
    on, _ = run(team([wrk], [], "worker"), tmp_path, query="Go", factory=lambda e: Resumable(e))
    prompt = Resumable.prompts[0][2]
    assert "Core-note-CANARY-7." in prompt and "<<<NABLA-UNTRUSTED:" in prompt
    assert on["node_executions"][0]["received"]["core_blocks"] == [{"id": block["id"], "version": 1}]
    assert on["node_executions"][0]["received"]["memory"] == []


def test_a_block_changed_during_a_session_reaches_the_next_call_once(memdb, tmp_path):
    from backend.memory import core

    agent = "qwen-local"
    block = _core_block(agent, "First version of the note.")

    class Editing(Resumable):
        async def call(self, prompt, node_spec, ws, *, resume_token=None, **kw):
            result = await super().call(prompt, node_spec, ws, resume_token=resume_token, **kw)
            if node_spec["id"] == "worker" and self._counts.get("worker", 0) == 1:
                core.update(MemoryStore(embedder=None, decay_every=0), Caller(), block["id"], {"body": "Second version of the note.", "expected_version": 1})
            return result

    Resumable.prompts = []
    team_doc = team([{**here("worker", "implement", memory="session"), "agent_ref": agent},
                       here("verifier", output_contract="structured_json", output_schema=dict(V))],
                      [edge("worker", "verifier"), edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)], "worker")
    out, _ = run(team_doc, tmp_path, query="Go", factory=lambda e: Editing(e, scripted={"verifier": [F]}))
    worker = [p for nid, _tok, p in Resumable.prompts if nid == "worker"]
    assert "First version of the note." in worker[0] and "Memory update" not in worker[0]
    assert "## Memory update" in worker[1] and "Second version of the note." in worker[1] and "<<<NABLA-UNTRUSTED:" in worker[1]
    assert "Memory update" not in worker[2]                                         # 한 번만이다
    records = [e for e in out["node_executions"] if e["node_id" if "node_id" in e else "node"] == "worker"]
    assert records[1]["received"]["core_blocks"] == [{"id": block["id"], "version": 2}]


class _VendorSession:
    capabilities = {"resume": True}
    adapter = None

    def __init__(self, token):
        self.token = token


def _turn(tmp_path, token):
    """이 PC 의 모델과 나누는 대화의 한 차례 — 새 러너가 벤더 세션을 이어받아 전송 직전 단계를 지난다."""
    from backend.memory.injection import SessionPlan

    runner = make_runner(team([node("worker", "x")], [], "worker"), tmp_path)
    plan = SessionPlan(caller=Caller(kind="agent", agent_id="claude-code", session_id="chat:c1"), query="q", compose=lambda section: section + "base", base="base")
    prompt, _node, pending = asyncio.run(runner._apply_memory(plan, _VendorSession(token), {"id": "worker"}, HERE, "base", True))
    if pending:
        plan.commit(prompt, pending[1])
    return prompt


def test_a_new_runner_on_a_resumed_vendor_session_sends_only_what_changed(memdb, tmp_path):
    from backend.memory import core

    block = _core_block("claude-code", "First version of the note.")
    assert "First version of the note." in _turn(tmp_path, None)                    # 벤더 세션의 시작 — 꾸러미
    assert _turn(tmp_path, "tok") == "base"                                         # 다음 차례의 새 러너 — 다시 싣지 않는다
    core.update(MemoryStore(embedder=None, decay_every=0), Caller(), block["id"], {"body": "Second version of the note.", "expected_version": 1})
    changed = _turn(tmp_path, "tok")
    assert "## Memory update" in changed and "Second version of the note." in changed
    assert _turn(tmp_path, "tok") == "base"
    assert "Second version of the note." in _turn(tmp_path, None)                   # 새 벤더 세션은 다시 받는다


def test_a_resumed_call_of_an_install_with_core_off_does_no_memory_work(memdb, tmp_path, monkeypatch):
    from backend.executor import team_runner
    from backend.memory import settings as memory_settings

    memory_settings.save({"core": False})
    called: list = []

    async def spy(*args, **kwargs):
        called.append(args)
        return None, []

    monkeypatch.setattr(team_runner, "_memory_call", spy)
    assert _turn(tmp_path, "tok") == "base" and called == []


@needs("backend.mcp")
def test_agents_of_two_families_each_hear_what_they_can_look_up(memdb, tmp_path):
    """도구가 붙은 노드는 무엇이 몇 개 있는지와 과제의 낱말만 듣는다(D796) — 글은 스스로 찾아 열 때 그 모델의 회사로 간다."""
    _seed()
    SpyAdapter.seen = []
    struct = team([node("a", "first", transport="headless"), node("b", "second", model={"id": "codex"}, transport="headless")], [edge("a", "b")], "b")
    out, _ = run(struct, tmp_path, factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=MemoryKeys(), query="codename please")
    assert [e["model"] for e in out["node_executions"]] == ["claude-code", "codex"]
    for call in SpyAdapter.seen:
        assert "Nabla keeps memories you can look up: 1 about the user. None of their text is in this message." in call["prompt"]
        assert "Words of your task that appear in them: codename. Search for these with memory_search before you start." in call["prompt"]
        assert "BLUE-HERON-7" not in call["prompt"]
    assert all("received" not in e for e in out["node_executions"])                  # 받은 글이 없다


@pytest.mark.parametrize("model, gets", [("qwen-local", "text"), ("qwen-local@gemma3:4b", "text"), ("qwen-local@gpt-oss:120b-cloud", "lookup"), ("openrouter-api", "lookup"),
                                         ("deepseek-api", "lookup"), pytest.param("antigravity", "bridge", marks=needs("backend.mcp")), ("kimi", None), ("claude-api", None)])
def test_a_step_gets_the_text_a_way_to_look_or_nothing(memdb, tmp_path, model, gets):
    """이 PC 의 모델은 글을 받는다. 바깥 회사의 모델과 Ollama 가 자기 서버에서 돌리는 모델은 찾는 도구와 무엇이 있는지만 받고(D799), 도구를 붙일 수 없으면 기억에 대해 아무 말도 듣지 않는다."""
    mid = _seed()
    SpyAdapter.seen = []
    name, _, submodel = model.partition("@")
    struct = team([node("n", "x", model={"id": name, **({"submodel": submodel} if submodel else {})}, transport="headless")], [], "n")
    out, _ = run(struct, tmp_path, factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=MemoryKeys(), query="codename please")
    [call], [record] = SpyAdapter.seen, out["node_executions"]
    assert out["status"] == "completed" and "warnings" not in out
    assert (call["memory_mcp"] is not None, call["lookup"] is not None) == (gets == "bridge", gets == "lookup")
    assert ("BLUE-HERON-7" in call["prompt"]) is (gets == "text") and ("emor" in call["prompt"]) is (gets is not None)
    assert ("Nabla keeps memories you can look up: 1 about the user." in call["prompt"]) is (gets in ("bridge", "lookup"))
    assert ("memory_write" in call["prompt"]) is (gets == "bridge")                  # API 모델의 도구는 읽기뿐이다
    assert record.get("received") == ({"memory": [mid]} if gets == "text" else None)
    if gets == "lookup":
        assert call["lookup"]["server"] == OWN and "emor" not in call["lookup"]["plain"] and call["lookup"]["key"] not in json.dumps(out)


def test_raw_passthrough_gets_no_memory_and_a_design_turn_does(memdb, tmp_path):
    """패스스루(D28)는 프롬프트를 합성하지 않아 꾸러미가 없다. Del 의 설계 턴은 받는다(D580 — 사람마다의 판은 `test_db_memory_del.py`)."""
    seeded = _seed()
    raw = team([node("solo", "x", raw=True)], [], "solo")
    out, _ = run(raw, tmp_path)
    assert "received" not in out["node_executions"][0]
    from _m2_helpers import make_runner
    import asyncio

    r = make_runner(team([here("d", "design")], [], "d"), tmp_path / "del", permission="plan")
    r.platform_agent = "del"
    r.assistant_profile = design_assistant.turn_profile_for("del", None)     # 실행 호스트가 꼬리표로 이음매에 물어 싣는 러너 프로필
    out = asyncio.run(r.run())
    assert out["node_executions"][0]["received"]["memory"] == [seeded] and "## Memory" in out["node_executions"][0]["prompt_composed"]


class SpyAdapter(MockAdapter):
    """MCP 를 받는 어댑터 자리의 가짜 — 이름이 MockAdapter 가 아니어야 러너가 다리를 준비한다(headless 노드라 TUI 는 안 뜬다)."""
    seen: list[dict] = []

    async def call(self, prompt, node_spec, ws, **kw):
        type(self).seen.append({"id": node_spec["id"], "memory_mcp": node_spec.get("_memory_mcp"), "lookup": node_spec.get("_memory_lookup"), "prompt": prompt})
        return await super().call(prompt, node_spec, ws, **kw)


@needs("backend.mcp")
def test_a_claude_node_gets_a_bridge_with_a_key_bound_to_its_session(memdb, tmp_path):
    _seed()
    keys = MemoryKeys()
    SpyAdapter.seen = []
    struct = team([node("writer", "write", transport="headless")], [], "writer")
    out, runner = run(struct, tmp_path, factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=keys, query="save the release word")
    call = SpyAdapter.seen[0]
    bridge = call["memory_mcp"]
    assert bridge["name"] == "nabla-memory" and bridge["args"][:3] == ["-I", str(BRIDGE), "--agent-session"]
    assert "memory_write tool" in call["prompt"]                            # 도구가 붙은 노드는 쓰는 법을 한 줄 듣는다
    key = bridge["env"][ENV]
    assert keys.context(key) is None                                        # run 이 끝나면 걷혔다
    assert "1 about the user" in call["prompt"] and "BLUE-HERON-7" not in json.dumps(out)
    assert key not in json.dumps(out)                                       # 열쇠는 기록 · run.json 에 없다


def test_an_edition_without_the_tools_does_not_tell_a_step_to_look_anything_up(memdb, tmp_path, monkeypatch):
    """공개판의 단계는 기억에 대해 아무 말도 듣지 않는다 - 프롬프트가 기억이 없을 때와 같고 run 은 끝까지 돈다."""
    from backend import optional_modules

    _seed()
    found = optional_modules.present
    monkeypatch.setattr(optional_modules, "present", lambda name: False if name.startswith("backend.mcp") else found(name))
    SpyAdapter.seen = []
    out, runner = run(team([node("writer", "write", transport="headless")], [], "writer"), tmp_path,
                      factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=MemoryKeys(), query="save the release word")
    call = SpyAdapter.seen[0]
    assert out["status"] == "completed" and call["memory_mcp"] is None and call["lookup"] is None
    assert "## Memory" not in call["prompt"] and "look up" not in call["prompt"]


@needs("backend.mcp")
def test_a_server_that_does_not_know_its_own_address_attaches_no_bridge_and_issues_no_key(memdb, tmp_path):
    """자기 주소를 모르는 서버(`NABLA_API_BASE` 없음)는 다른 포트(상주 :8000)로 짐작해 다리를 붙이지 않는다 - 열쇠를 내지 않고,
    노드를 기억 없이 돌리며, 까닭을 run 경고로 남긴다(PR #570). 기억은 선택 기능이라 노드는 멈추지 않는다."""
    _seed()
    issued = []

    class Recording(MemoryKeys):
        def issue(self, **ctx):
            issued.append(ctx)
            return super().issue(**ctx)

    SpyAdapter.seen = []
    out, runner = run(team([node("writer", "write", transport="headless")], [], "writer"), tmp_path,
                      factory=lambda e: SpyAdapter(e), memory_keys=Recording(), query="save the release word")
    assert SpyAdapter.seen[0]["memory_mcp"] is None and issued == []
    assert out["status"] == "completed" and "## Memory" not in SpyAdapter.seen[0]["prompt"]
    assert [(w["kind"], "NABLA_API_BASE" in w["reason"]) for w in out["warnings"]] == [("memory_skipped", True)]


@needs("backend.mcp")
def test_the_key_names_the_agent_the_run_task_and_a_chat(memdb, tmp_path):
    _seed()
    issued = []

    class Recording(MemoryKeys):
        def issue(self, **ctx):
            issued.append(ctx)
            return super().issue(**ctx)

    from _m2_helpers import make_runner
    import asyncio

    r = make_runner(team([node("solo", "x", agent_ref="claude", transport="headless")], [], "solo"), tmp_path,
                    factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=Recording())
    r.chat_session_id = "20261012-223000-ab12"
    r.origin = {"task_id": "task_" + "c" * 32, "connection": "dot-home"}
    asyncio.run(r.run())
    assert issued[0]["agent_id"] == "claude" and issued[0]["session_id"] == "chat:20261012-223000-ab12"
    assert issued[0]["task_ids"] == sorted({f"run:{r.run_id}", "chat:20261012-223000-ab12", "task_" + "c" * 32})


def test_an_unavailable_memory_database_means_no_pack_and_no_bridge(tmp_path, monkeypatch):
    """기억 DB 를 열 수 없으면(디스크 · 권한 · 닿지 않는 Team DB) 노드는 꾸러미도 다리도 없이 그대로 돈다 — 기억은 선택 기능이다."""
    def broken():
        raise OSError("disk is not writable")

    monkeypatch.setattr(memory_database, "engine", broken)
    from backend.memory import store as store_mod

    monkeypatch.setattr(store_mod, "_store", None)
    SpyAdapter.seen = []
    out, _ = run(team([node("n", "x", transport="headless")], [], "n"), tmp_path,
                 factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=MemoryKeys())
    assert SpyAdapter.seen[0]["memory_mcp"] is None and "## Memory" not in SpyAdapter.seen[0]["prompt"]
    assert out["status"] == "completed" and "received" not in out["node_executions"][0]


class Recorder(MockAdapter):
    """호출마다 (노드, 재개 열쇠, 프롬프트)를 적는다. 이름이 MockAdapter 가 아니라 러너가 다리를 준비하려 하지만 열쇠를 내는 쪽
    (`memory_keys`)이 없으면 다리가 없다 — 이 기계의 상주 서버에 열쇠를 청하지 않는다."""
    seen: list[tuple[str, object, str]] = []
    token: object = None
    resumable = False

    def __init__(self, entry, **kw):
        super().__init__(entry, **kw)
        self.supports_session = self.resumable

    async def call(self, prompt, node_spec, ws, *, resume_token=None, **kw):
        type(self).seen.append((node_spec["id"], resume_token, prompt))
        res = await super().call(prompt, node_spec, ws, resume_token=resume_token, **kw)
        if type(self).token:
            res.session_token = resume_token or type(self).token
        return res


def _recorder(name, *, resumable, token=None):
    return type(name, (Recorder,), {"seen": [], "token": token, "resumable": resumable})


def test_a_json_rerequest_in_a_fresh_vendor_session_carries_the_pack_again(memdb, tmp_path):
    mid = _seed()
    spy = _recorder("Fresh", resumable=False)
    struct = team([here("v", output_contract="structured_json", output_schema=dict(V), memory="stateless")], [], "v")
    out, _ = run(struct, tmp_path, factory=lambda e: spy(e, scripted={"v": ["not json", F]}))
    (_, _, first), (_, _, second) = spy.seen
    assert first.count("## Memory") == 1 and second.count("## Memory") == 1   # 재요청도 새 대화다 — 꾸러미가 같이 간다
    assert second.startswith(first) and "[재요청]" in second[len(first):]
    rec = out["node_executions"][0]
    # 기록은 꾸러미를 실어 보낸 마지막 호출의 전문이다 — 재요청이면 그 꼬리까지(교차 검토 2차 P2-2)
    assert rec["received"] == {"memory": [mid]} and rec["prompt_composed"] == second and rec["status"] == "ok"


def test_a_json_rerequest_in_a_resumed_vendor_session_does_not_repeat_the_pack(memdb, tmp_path):
    _seed()
    spy = _recorder("Resumed", resumable=True, token="sess-9")
    struct = team([here("v", output_contract="structured_json", output_schema=dict(V), memory="session")], [], "v")
    run(struct, tmp_path, factory=lambda e: spy(e, scripted={"v": ["not json", F]}))
    (_, tok1, first), (_, tok2, second) = spy.seen
    assert (tok1, tok2) == (None, "sess-9")
    assert "## Memory" in first and "## Memory" not in second


@needs("backend.mcp")
def test_a_fallback_to_another_adapter_hears_its_own_note_and_gets_its_own_bridge(memdb, tmp_path):
    """주 모델(kimi — MCP 를 호출마다 받지 않는다)이 실패하고 claude 로 폴백하면, 폴백 호출은 새 대화라 기억의 말을 듣고 claude 의 다리를
    따로 받는다(교차 검토 P1-3 — 예전엔 노드의 첫 판정이 폴백에도 그대로 쓰였다)."""
    _seed()
    keys = MemoryKeys()
    SpyAdapter.seen = []
    struct = team([node("w", "write", model={"id": "kimi", "submodel": "always-fail"}, transport="headless",
                        fallback_models=[{"id": "claude-code"}])], [], "w")
    out, _ = run(struct, tmp_path, factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=keys, query="save the word")
    kimi, claude = SpyAdapter.seen
    assert kimi["memory_mcp"] is None and "## Memory" not in kimi["prompt"]
    assert claude["memory_mcp"] and claude["memory_mcp"]["name"] == "nabla-memory"
    assert "1 about the user" in claude["prompt"] and "memory_write tool" in claude["prompt"]
    rec = out["node_executions"][0]
    assert rec["model_ref"]["id"] == "claude-code" and rec["prompt_composed"] == claude["prompt"] and "BLUE-HERON-7" not in rec["prompt_composed"]
    assert keys.context(claude["memory_mcp"]["env"][ENV]) is None             # run 이 끝나면 걷혔다


def test_parallel_nodes_sharing_one_vendor_session_get_the_pack_once(memdb, tmp_path, monkeypatch):
    """같은 에이전트의 run 범위 세션을 나눠 쓰는 두 노드가 동시에 시작해도, 세션 잠금 안에서 판정하므로 꾸러미는 첫 호출에만 실린다
    (예전엔 둘 다 프롬프트를 지을 때 재개 열쇠가 없어 둘 다 실었다 — 교차 검토 P1-2). 경합을 결정적으로 만든다: 세션의 첫 호출은 다른
    노드도 프롬프트를 다 지을 때까지 답하지 않는다."""
    from backend.executor.team_runner import TeamRunner

    mid = _seed()
    composed: set[str] = set()
    original = TeamRunner._compose_node_prompt

    def spy_compose(self, node_spec, *args, **kwargs):
        composed.add(node_spec["id"])
        return original(self, node_spec, *args, **kwargs)

    monkeypatch.setattr(TeamRunner, "_compose_node_prompt", spy_compose)
    base = _recorder("Shared", resumable=True, token="shared-1")

    class Shared(base):
        async def call(self, prompt, node_spec, ws, *, resume_token=None, **kw):
            if resume_token is None and node_spec["id"] in ("a", "b"):
                for _ in range(500):
                    if {"a", "b"} <= composed:
                        break
                    await asyncio.sleep(0.01)
            return await super().call(prompt, node_spec, ws, resume_token=resume_token, **kw)

    spy = Shared
    a = here("a", agent_ref="ghost", session_scope="run")
    b = here("b", agent_ref="ghost", session_scope="run")
    struct = team([a, b, here("j", "join")], [edge("a", "j"), edge("b", "j")], "j",
                  groups=[{"id": "g", "nodes": ["a", "b"], "rounds": 1}])      # 병렬 그룹이어야 둘이 동시에 돈다
    out, _ = run(struct, tmp_path, factory=lambda e: spy(e))
    assert {"a", "b"} <= composed
    shared = [(nid, tok, p) for nid, tok, p in spy.seen if nid in ("a", "b")]
    assert sorted(tok or "" for _, tok, _ in shared) == ["", "shared-1"]
    first = next(p for _, tok, p in shared if tok is None)
    second = next(p for _, tok, p in shared if tok == "shared-1")
    assert "## Memory" in first and "## Memory" not in second
    received = [e.get("received") for e in out["node_executions"] if e["node"] in ("a", "b")]
    assert sorted(received, key=lambda r: r is None) == [{"memory": [mid]}, None]


def test_a_memory_failure_never_fails_the_node(memdb, tmp_path, monkeypatch):
    """기억은 선택 기능이다 — DB 가 끊기거나 꾸러미 · 판정 코드가 무엇을 던져도 노드는 기억 없이 돈다(교차 검토 P1-5)."""
    _seed()
    from backend.memory import injection, store as store_mod

    def gone(*args, **kwargs):
        raise sa.exc.OperationalError("SELECT 1", {}, ConnectionError("server closed the connection unexpectedly"))

    monkeypatch.setattr(store_mod.MemoryStore, "pack", gone)
    out, _ = run(team([here("n", "x")], [], "n"), tmp_path)
    assert out["status"] == "completed" and "received" not in out["node_executions"][0]

    def broken(*args, **kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(injection, "session_pack", broken)
    out, _ = run(team([here("n", "x")], [], "n"), tmp_path / "second")
    assert out["status"] == "completed" and "## Memory" not in out["node_executions"][0]["prompt_composed"]

    monkeypatch.setattr(store_mod.MemoryStore, "engine", broken)
    out, _ = run(team([here("n", "x")], [], "n"), tmp_path / "third")
    assert out["status"] == "completed" and "received" not in out["node_executions"][0]


def test_a_database_that_stops_answering_does_not_hold_the_node_or_the_process(memdb, tmp_path, monkeypatch):
    """꾸러미는 세션의 차례 잠금 안에서 짓는다 — DB 가 응답 없이 멈춰도 상한(`MEMORY_STEP_TIMEOUT`)이 지나면 기억 없이 보낸다. 멈춘 작업은
    데몬 스레드라 `nabla run` 을 감싼 `asyncio.run()` 의 종료도 막지 않는다(교차 검토 3차 P1-1 — 예전엔 기본 executor 의 스레드를 기다렸다).
    `run()` 도우미가 `asyncio.run()` 을 감싸므로 그 경과가 곧 프로세스가 끝날 수 있는 시각이다."""
    import threading
    import time

    from backend.executor import team_runner
    from backend.memory import injection

    _seed()
    monkeypatch.setattr(team_runner, "MEMORY_STEP_TIMEOUT", 0.2)
    release = threading.Event()

    def hangs(*args, **kwargs):
        release.wait(10)
        return "late section", ["mem_" + "0" * 32]

    monkeypatch.setattr(injection, "session_pack", hangs)
    started = time.monotonic()
    try:
        out, _ = run(team([here("n", "x")], [], "n"), tmp_path)
        elapsed = time.monotonic() - started
    finally:
        release.set()
    assert out["status"] == "completed" and "## Memory" not in out["node_executions"][0]["prompt_composed"]
    assert "received" not in out["node_executions"][0]
    assert elapsed < 3, f"asyncio.run() waited for the stuck memory thread ({elapsed:.1f}s)"


def test_the_record_is_exactly_a_prompt_that_was_sent(memdb, tmp_path, monkeypatch):
    """첫 호출의 꾸러미는 비었고 새 대화로 간 JSON 재요청에서 꾸러미가 생기면(그 사이 에이전트가 기억을 썼다) 기록은 그 재요청의 전문과
    같아야 한다 — 꾸러미만 든 제3의 문자열이 아니다(교차 검토 2차 P2-2)."""
    from backend.memory import injection

    mid = _seed()
    real = injection.session_pack
    calls = {"n": 0}

    def later(caller, query, **kw):
        calls["n"] += 1
        return (None, []) if calls["n"] == 1 else real(caller, query, **kw)

    monkeypatch.setattr(injection, "session_pack", later)
    spy = _recorder("Later", resumable=False)
    struct = team([here("v", output_contract="structured_json", output_schema=dict(V), memory="stateless")], [], "v")
    out, _ = run(struct, tmp_path, factory=lambda e: spy(e, scripted={"v": ["not json", F]}))
    (_, _, first), (_, _, second) = spy.seen
    assert "## Memory" not in first and "## Memory" in second and "[재요청]" in second
    rec = out["node_executions"][0]
    assert rec["prompt_composed"] == second and rec["received"] == {"memory": [mid]}


def _runner_store(monkeypatch, clock):
    """러너가 쓰는 `default_store()` 를 시험 시계의 저장소로 — 쇠퇴 기한을 시계로 잰다."""
    from backend.memory import store as store_mod

    s = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)
    monkeypatch.setattr(store_mod, "_store", s)
    return s


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
def test_korean_particle_search_injects_older_sqlite_memory(memdb, tmp_path, monkeypatch, clock):
    store = _runner_store(monkeypatch, clock)
    body = "배포는 목요일로 정했습니다."
    target = store.write(Caller(), WriteRequest(scope="personal", body=body))
    clock.advance(days=1)
    # 오래된 항목은 최근 기억 후보에 들지 않는다. 키워드 검색으로 찾아야 프롬프트에 실린다.
    for i in range(CANDIDATES):
        store.write(Caller(), WriteRequest(scope="personal", body=f"Archived inventory entry {i}."))

    out, _ = run(team([here("worker", "implement")], [], "worker"), tmp_path, query="목요일")
    record = out["node_executions"][0]
    assert out["status"] == "completed" and body in record["prompt_composed"]
    assert record["received"]["memory"][0] == target["id"]


def _last_used(mid):
    import sqlalchemy as sa

    from backend import db

    with memory_database.engine().connect() as c:
        return c.execute(sa.select(db.memory_entries.c.last_used_at).where(db.memory_entries.c.id == mid)).scalar()


def test_a_pack_the_runner_gave_up_on_is_never_marked_used(memdb, tmp_path, monkeypatch, clock):
    """시간 초과로 버린 꾸러미는 늦게 끝나도 사용 시각을 바꾸지 않는다 — 받지 않은 후보의 수명이 늘지 않는다(교차 검토 3차 P2-1)."""
    import threading
    import time

    from backend.executor import team_runner

    s = _runner_store(monkeypatch, clock)
    cand = s.write(Caller(kind="agent", agent_id="claude", session_id="w"),
                   WriteRequest(scope="personal", body="An unused candidate about the deploy window."))
    clock.advance(days=29)
    monkeypatch.setattr(team_runner, "MEMORY_STEP_TIMEOUT", 0.2)
    release, finished = threading.Event(), threading.Event()
    original = MemoryStore.pack

    def slow_pack(self, *args, **kwargs):
        try:
            return original(self, *args, **kwargs)
        finally:
            release.wait(10)
            finished.set()

    monkeypatch.setattr(MemoryStore, "pack", slow_pack)
    try:
        out, _ = run(team([here("n", "x")], [], "n"), tmp_path, query="deploy window")
    finally:
        release.set()
    assert finished.wait(10)
    time.sleep(0.2)
    assert "## Memory" not in out["node_executions"][0]["prompt_composed"]
    assert _last_used(cand["id"]) is None
    clock.advance(days=2)
    s.decay()
    assert s.read(Caller(), cand["id"])["status"] == "retired"


def test_a_pack_that_was_sent_is_marked_used(memdb, tmp_path, monkeypatch, clock):
    import time

    s = _runner_store(monkeypatch, clock)
    cand = s.write(Caller(kind="agent", agent_id="claude", session_id="w"),
                   WriteRequest(scope="personal", body="A candidate about the deploy window that gets sent."))
    clock.advance(days=29)
    out, _ = run(team([here("n", "x")], [], "n"), tmp_path, query="deploy window")
    assert out["node_executions"][0]["received"] == {"memory": [cand["id"]]}
    for _ in range(100):                                                # 사용 표시는 데몬 스레드가 전송을 늦추지 않게 따로 적는다
        if _last_used(cand["id"]) is not None:
            break
        time.sleep(0.05)
    assert _last_used(cand["id"]) is not None


@needs("backend.mcp")
async def test_nothing_is_counted_as_told_when_the_call_never_goes_out(memdb, tmp_path, monkeypatch):
    """승인 열쇠 발급이 실패해 `session.send` 를 부르지 않으면 기억의 말은 들은 것으로 적히지 않는다 — 다음 호출이 다시 듣는다. 확정은 실제 전송
    직전에 한다(교차 검토 4차 P2-1)."""
    from types import SimpleNamespace

    from _m2_helpers import make_runner
    from backend.executor.sessions import HeadlessSession
    from backend.executor.team_runner import TeamRunner
    from backend.memory.injection import SessionPlan
    from backend.memory.store import default_store

    block = _core_block("claude")
    spy = _recorder("NeverSent", resumable=False)
    n = node("n", "x")
    r = make_runner(team([n], [], "n"), tmp_path, api_base=OWN, memory_keys=MemoryKeys())       # 서버 run - 주소가 있어야 열쇠 발급까지 간다(D645)
    monkeypatch.setattr(TeamRunner, "_approval_policy", staticmethod(lambda: {"mode": "all", "timeout_sec": 5}))

    async def allowed(*args, **kwargs):
        return {"state": "allowed"}

    monkeypatch.setattr(r, "_ask_permission", allowed)
    asked = []
    r.approval_keys = SimpleNamespace(issue_key=lambda *a, **k: asked.append(a) or None, revoke_key=lambda key: None)
    plan = SessionPlan(caller=Caller(kind="agent", agent_id="claude", task_ids=frozenset({f"run:{r.run_id}"}), session_id="s"),
                       query="codename", compose=lambda section: "BASE" + (f"\n## Memory\n{section}" if section else ""),
                       base="BASE")
    r._memory_plans["n"] = plan
    session = HeadlessSession(spy({"id": "claude-code"}))
    result = await r._invoke(session, "BASE", n, tmp_path, 5)
    assert len(asked) == 1, "열쇠 발급까지 가서 실패했다(주소 가드에서 먼저 멈추지 않았다)"
    assert result.error == "permission_denied" and spy.seen == []
    assert plan.pending_core == [{"id": block["id"], "version": 1}], "the note was never built, so the test proved nothing"
    assert plan.used is False and plan.ids == [] and r._memory_marks == [] and default_store().core_seen("s") == {}


def _hold_row(mid, seconds):
    """다른 연결이 그 행을 잠그고 `seconds` 뒤에 푼다 — 사용 표시의 UPDATE 를 그동안 막는다."""
    import threading

    import sqlalchemy as sa

    from backend import db

    conn = memory_database.engine().connect()
    tx = conn.begin()
    conn.execute(sa.select(db.memory_entries.c.id).where(db.memory_entries.c.id == mid).with_for_update())

    def release():
        tx.rollback()
        conn.close()

    timer = threading.Timer(seconds, release)
    timer.start()
    return timer


def _hold_row_until_waited(mid, limit=10.0):
    """다른 연결이 그 행을 잠그고, 사용 표시의 UPDATE 가 그 잠금을 기다리는 것이 `pg_stat_activity` 에 보이면 푼다(`limit` 초가 지나도 푼다).
    돌려준 스레드의 `saw_wait` 가 실제로 기다림을 보았는지다."""
    import threading
    import time

    import sqlalchemy as sa

    from backend import db

    conn = memory_database.engine().connect()
    tx = conn.begin()
    holder_pid = conn.execute(sa.text("SELECT pg_backend_pid()")).scalar()
    conn.execute(sa.select(db.memory_entries.c.id).where(db.memory_entries.c.id == mid).with_for_update())

    def watch():
        deadline = time.monotonic() + limit
        try:
            with memory_database.engine().connect() as probe:
                while time.monotonic() < deadline:
                    # 같은 DB 에서 이 잠금(holder_pid)이 막은 대기만 센다 — 같은 서버의 다른 시험 DB 의 대기를 내 것으로 읽지 않게(Codex 8차
                    # R8-P3-6)
                    waiting = probe.execute(sa.text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                        "AND :holder = ANY(pg_blocking_pids(pid)) "
                        "AND query LIKE 'UPDATE memory_entries SET last_used_at%'"), {"holder": holder_pid}).scalar()
                    probe.rollback()
                    if waiting:
                        thread.saw_wait = True
                        return
                    time.sleep(0.02)
        finally:
            tx.rollback()
            conn.close()

    thread = threading.Thread(target=watch, daemon=True)
    thread.saw_wait = False
    thread.start()
    return thread


def test_the_run_waits_briefly_for_its_memory_use_marks(postgres, tmp_path, monkeypatch, clock):
    """보낸 꾸러미의 사용 표시는 run 이 끝날 때 잠깐 기다린다 — 짧은 CLI run 이 커밋 전에 끝나 표시를 잃던 길(교차 검토 4차 P2-2). 표시의
    UPDATE 를 1초 막아도 run 이 끝난 직후 이미 적혀 있다."""
    s = _runner_store(monkeypatch, clock)
    cand = s.write(Caller(kind="agent", agent_id="claude", session_id="w"),
                   WriteRequest(scope="personal", body="A candidate whose use mark is delayed by a lock."))
    clock.advance(days=1)
    # 잠금은 사용 표시의 UPDATE 가 실제로 그 잠금을 기다리는 것을 본 뒤에 푼다 — 고정 시간 타이머는 느린 기계에서 표시가 오기 전에 풀려
    # 시험이 공허하게 통과할 수 있었다(교차 검토 Kimi P3-8b)
    holder = _hold_row_until_waited(cand["id"])
    try:
        out, _ = run(team([here("n", "x")], [], "n"), tmp_path, query="use mark delayed")
        marked_on_return = _last_used(cand["id"]) is not None              # 잠금을 정리하기 전에 — run 이 기다렸는가(5차 P3-2)
    finally:
        holder.join(15)
    assert out["node_executions"][0]["received"] == {"memory": [cand["id"]]}
    assert holder.saw_wait, "the use mark never waited on the lock, so the test proved nothing"
    assert marked_on_return


def test_a_stuck_use_mark_does_not_hold_the_run_past_the_flush_limit(postgres, tmp_path, monkeypatch, clock, caplog):
    import logging
    import time

    from backend.executor import team_runner

    s = _runner_store(monkeypatch, clock)
    cand = s.write(Caller(kind="agent", agent_id="claude", session_id="w"),
                   WriteRequest(scope="personal", body="A candidate whose use mark stays blocked for a while."))
    clock.advance(days=1)
    monkeypatch.setattr(team_runner, "MEMORY_MARK_FLUSH", 0.3)
    caplog.set_level(logging.WARNING, logger="nabla.memory")
    timer = _hold_row(cand["id"], 2.0)
    started = time.monotonic()
    try:
        run(team([here("n", "x")], [], "n"), tmp_path, query="use mark blocked")
        elapsed = time.monotonic() - started
    finally:
        timer.join(5)
    assert elapsed < 1.8
    assert "did not finish before the run ended" in caplog.text


async def test_cancelling_the_run_while_it_waits_for_use_marks_still_writes_run_json(postgres, tmp_path, monkeypatch, clock):
    """사용 표시를 기다리는 동안 run 태스크가 바깥에서 취소돼도 종결 기록(run.json)이 남고 live.json 이 지워지며, 취소는 그 뒤 다시
    올라간다(교차 검토 5차 P0-1 — 예전엔 그 대기의 취소가 종결 처리를 통째로 건너뛰었다)."""
    import json

    from _m2_helpers import make_runner
    from backend.executor.team_runner import TeamRunner

    s = _runner_store(monkeypatch, clock)
    cand = s.write(Caller(kind="agent", agent_id="claude", session_id="w"),
                   WriteRequest(scope="personal", body="A candidate whose use mark is held while the run is cancelled."))
    clock.advance(days=1)
    entered = asyncio.Event()
    original = TeamRunner._flush_memory_marks

    async def spy_flush(self):
        entered.set()
        await original(self)

    monkeypatch.setattr(TeamRunner, "_flush_memory_marks", spy_flush)
    timer = _hold_row(cand["id"], 2.0)
    try:
        r = make_runner(team([here("n", "x")], [], "n"), tmp_path, query="cancel during the use mark wait")
        task = asyncio.create_task(r.run())
        await asyncio.wait_for(entered.wait(), 10)
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        timer.join(5)
    doc = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert not (r.run_dir / "live.json").exists()
    assert doc["node_executions"][0]["received"] == {"memory": [cand["id"]]}


def test_a_use_mark_thread_that_cannot_start_does_not_stop_the_call(memdb, tmp_path, monkeypatch, clock):
    """사용 표시는 선택 기능이다 — 그 스레드를 못 만들어도 전송은 계속된다(교차 검토 5차 P3-1)."""
    import threading

    from backend.executor import team_runner

    s = _runner_store(monkeypatch, clock)
    cand = s.write(Caller(kind="agent", agent_id="claude", session_id="w"),
                   WriteRequest(scope="personal", body="A candidate whose use mark thread cannot start."))
    clock.advance(days=1)

    class NoMarkThread(threading.Thread):
        def start(self):
            if self.name == "nabla-memory-mark":
                raise RuntimeError("can't start new thread")
            return super().start()

    monkeypatch.setattr(team_runner.threading, "Thread", NoMarkThread)
    out, _ = run(team([here("n", "x")], [], "n"), tmp_path, query="mark thread cannot start")
    rec = out["node_executions"][0]
    assert out["status"] == "completed" and rec["status"] == "ok" and rec["received"] == {"memory": [cand["id"]]}



@needs("backend.mcp")
def test_a_node_with_a_long_nested_id_still_gets_its_memory_bridge(memdb, tmp_path):
    """중첩 팀의 노드 id 는 160자를 넘을 수 있다 — 그 노드도 실제 run 에서 기억 다리를 받는다(교차 검토 Codex 8차 R8-P2-1 — 발급이 node
    길이를 묶었을 때 run 은 completed 인데 다리가 None 이었다)."""
    nested = ("aircraft_configuration_analysis_and_design_iteration."
              "subsystem_design_review_and_constraint_verification."
              "engineering_calculation_and_independent_verification_workflow")
    assert len(nested) > 160
    _seed()
    keys = MemoryKeys()
    SpyAdapter.seen = []
    out, _ = run(team([node(nested, "write", transport="headless")], [], nested), tmp_path,
                 factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=keys, query="save the release word")
    assert out["status"] == "completed"
    bridge = SpyAdapter.seen[0]["memory_mcp"]
    assert bridge and bridge["name"] == "nabla-memory"


@needs("backend.mcp")
def test_a_plan_node_gets_a_read_only_key_and_bridge(memdb, tmp_path):
    """plan(읽기 전용)으로 도는 노드는 기억도 읽기만 한다 — 열쇠가 read 로 발급되고 다리에 그 표지가 실리며 꾸러미가 쓰라고 권하지 않는다
    (2026-10-13 결정). 같은 팀을 edits 로 돌리면 쓰기다. 서버의 거절은 test_db_memory_api 가 잰다."""
    _seed()
    issued = []

    class Recording(MemoryKeys):
        def issue(self, **ctx):
            issued.append(ctx)
            return super().issue(**ctx)

    struct = team([node("planner", "plan", transport="headless")], [], "planner")
    for permission, access in (("plan", "read"), ("edits", "write")):
        issued.clear()
        SpyAdapter.seen = []
        run(struct, tmp_path / permission, factory=lambda e: SpyAdapter(e), api_base=OWN, memory_keys=Recording(),
            permission=permission, query="what is the codename")
        call = SpyAdapter.seen[0]
        assert issued[0]["access"] == access, permission
        assert (call["memory_mcp"]["env"].get(ACCESS_ENV) == "read") is (access == "read")
        assert ("memory_write" in call["prompt"]) is (access == "write")
        assert "Search for these with memory_search before you start." in call["prompt"] and "BLUE-HERON-7" not in call["prompt"]


@needs("backend.mcp")
def test_with_nothing_to_look_up_only_a_writing_session_hears_how_to_save(memdb, tmp_path):
    """찾을 것이 없으면 쓰는 세션만 한 줄 듣는다 — 읽기만 하는 세션과 다리가 없는 세션에는 절이 없다. 이 호출자가 찾지 못할 기억은 있다고도 하지 않는다."""
    struct = team([node("worker", "work", transport="headless")], [], "worker")

    def first(tag, struct=struct, **kw):
        SpyAdapter.seen = []
        run(struct, tmp_path / tag, factory=lambda e: SpyAdapter(e), **kw)
        return SpyAdapter.seen[0]

    def bridged(tag, permission, **kw):
        call = first(tag, api_base=OWN, memory_keys=MemoryKeys(), permission=permission, **kw)
        assert call["memory_mcp"] is not None
        return call["prompt"]

    empty = "There are no saved memories you can look up yet.\nTo save a lasting fact or decision for later sessions, call the memory_write tool."
    assert "## Memory" not in bridged("empty_plan", "plan", query="fresh session")
    assert empty in bridged("empty_edits", "edits", query="fresh session")
    MemoryStore(embedder=None, decay_every=0).write(Caller(), WriteRequest(scope="task", task_id="task_" + "f" * 32, body="Hidden task-scoped note."))
    assert "## Memory" not in bridged("hidden_plan", "plan", query="hidden note")
    assert empty in bridged("hidden_edits", "edits", query="hidden note")

    # 저장된 팀의 세션은 그 팀의 열쇠를 안다(D715) — 나눌 기억이 아직 없어도
    from backend import storage

    named = team([node("worker", "work", transport="headless")], [], "worker")
    named["meta"]["id"] = "release_team"
    storage.structures_dir().mkdir(parents=True, exist_ok=True)
    (storage.structures_dir() / "release_team.json").write_text("{}", encoding="utf-8")
    prompt = bridged("team", "edits", struct=named, query="other topic")
    assert "task_id team:release_team" in prompt and "memory_write tool" in prompt

    call = first("no_bridge", query="fresh session")
    assert call["memory_mcp"] is None and "## Memory" not in call["prompt"]


@needs("backend.mcp")
def test_a_session_that_can_read_its_working_notes_is_told_of_them_and_of_a_change(memdb, tmp_path):
    """작업 메모의 글도 스스로 읽을 때 간다 — 첫 호출은 수를, 바뀐 뒤의 호출은 바뀌었다는 것만 듣고, 받은 글로 적히지 않는다."""
    from backend.memory import core

    agent = "claude-code"
    block = _core_block(agent, "First version of the note.")

    class Editing(Resumable):
        async def call(self, prompt, node_spec, ws, *, resume_token=None, **kw):
            result = await super().call(prompt, node_spec, ws, resume_token=resume_token, **kw)
            if node_spec["id"] == "worker" and self._counts.get("worker", 0) == 1:
                core.update(MemoryStore(embedder=None, decay_every=0), Caller(), block["id"], {"body": "Second version of the note.", "expected_version": 1})
            return result

    Resumable.prompts = []
    struct = team([node("worker", "implement", memory="session", agent_ref=agent, transport="headless"),
                   here("verifier", output_contract="structured_json", output_schema=dict(V))],
                  [edge("worker", "verifier"), edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)], "worker")
    out, _ = run(struct, tmp_path, query="Go", factory=lambda e: Editing(e, scripted={"verifier": [F]}), api_base=OWN, memory_keys=MemoryKeys())
    first, second, third = [p for nid, _tok, p in Resumable.prompts if nid == "worker"]
    assert "You also keep 1 working note of your own. memory_read with target core reads it." in first
    assert second.endswith("\n\n## Memory update\nA saved working note of yours changed. memory_read with target core has the current text.")
    assert "Memory update" not in third
    worker = [e for e in out["node_executions"] if e["node"] == "worker"]
    assert "version of the note" not in json.dumps(worker) and all("received" not in e for e in worker)

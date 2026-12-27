"""ACP 클라이언트를 채팅 엔진(T3 Code 포크)의 기준에 맞춘 것(D711 U10) — 판 협상 · 인증 · 다시 열기의 `_meta` · v2 모양 · 녹화 재생.

녹화 재생은 엔진의 transcript 를 **제자리에서 읽는다**(`runtime/apps/server/src/orchestration-v2/testkit/fixtures/<시나리오>/
registry_transcript.ndjson`). 복사하지 않는 까닭은 그 파일이 런타임의 MIT 고지(`runtime/LICENSE`) 아래 있고, 머리 주석을 달 수 없는 자료
파일이라 밖으로 옮기면 출처 표기(D511)를 갖출 자리가 없어서다. 런타임 폴더가 없는 내보내기 · 체크아웃에서는 건너뛰고, 폴더는 있는데
파일이 없으면 실패한다(런타임이 fixture 를 옮겼다는 뜻 — 조용히 건너뛰면 이 시험이 아무것도 재지 않게 된다). 기대값(답 · 세션 id · 에이전트)은
transcript 에서 읽어 글이 바뀌어도 따라간다.

녹화의 클라이언트는 엔진이다. 그래서 프롬프트 글(엔진의 지시 블록)은 대조하지 않고, 엔진은 받는 `elicitation/create` 를 Nabla 의
노드 실행은 광고하지 않으므로 오류로 답해야 맞다 — 나머지 프레임(협상 요청 · 세션 열기 · 답 · 턴 끝)은 녹화와 같아야 한다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from backend.executor.adapters import acp_wire
from backend.executor.adapters.acp_cli import AcpCLIAdapter
from backend.executor.failure import classify_failure

from _paths import REPO_ROOT

PY = getattr(sys, "_base_executable", None) or sys.executable
AGENT = str(REPO_ROOT / "tests" / "_acp_agent.py")
PEER = str(REPO_ROOT / "tests" / "_acp_transcript_peer.py")
RUNTIME = REPO_ROOT / "runtime"
TRANSCRIPTS = RUNTIME / "apps" / "server" / "src" / "orchestration-v2" / "testkit" / "fixtures"


@pytest.fixture
def ws(tmp_path):
    folder = tmp_path / "ws"
    folder.mkdir()
    return folder


def entry(tmp_path: Path, scenario: dict, **acp) -> dict:
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps({**scenario, "log": str(tmp_path / "agent.log")}), encoding="utf-8")
    return {"id": "fake-acp", "interface": "cli", "adapter": "acp", "command": PY, "agentic": True,
            "cli_model": "agent-default", "submodels": ["agent-default"], "supports_session": True,
            "acp": {"args": [AGENT, str(path)], **acp}}


def sent(tmp_path: Path, method: str) -> list[dict]:
    log = tmp_path / "agent.log"
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if log.is_file() else []
    return [row["params"] for row in rows if row.get("method") == method]


async def call(tmp_path, ws, scenario, *, node=None, acp=None, **kw):
    kw.setdefault("timeout", 30.0)
    adapter = AcpCLIAdapter(entry(tmp_path, scenario, **(acp or {})))
    return await adapter.call("QUESTION", {"id": "n", **(node or {})}, ws, **kw)


# ── 녹화 재생 ──────────────────────────────────────────────────────────
def _recorded(transcript: Path) -> dict:
    """transcript 가 말하는 결과 — 마지막 답 글, 세션 id, 에이전트 정보."""
    frames = [json.loads(line)["frame"] for line in transcript.read_text(encoding="utf-8").splitlines()
              if line.strip() and json.loads(line).get("type") == "emit_inbound"]
    results = {f["method"]: f.get("result") or {} for f in frames if f.get("kind") == "response"}
    said = [f["params"]["update"]["content"]["text"] for f in frames if f.get("kind") == "notification"
            and f["params"]["update"].get("sessionUpdate") == "agent_message_chunk"]
    return {"answer": said[-1], "session": results["session/new"]["sessionId"],
            "agent": results["initialize"]["agentInfo"], "version": results["initialize"]["protocolVersion"]}


@pytest.mark.parametrize("scenario", ["acp_elicitation", "acp_titled_multiselect"])
async def test_the_engine_recording_replays_against_the_adapter(ws, scenario):
    if not RUNTIME.is_dir():
        pytest.skip("this checkout has no runtime/ tree")
    transcript = TRANSCRIPTS / scenario / "registry_transcript.ndjson"
    assert transcript.is_file(), f"the engine moved its recorded transcript: {transcript.relative_to(REPO_ROOT)}"
    recorded = _recorded(transcript)
    options = json.dumps({"loose": ["session.prompt"], "expect_error": ["elicitation.response"]})
    adapter = AcpCLIAdapter({"id": "replay", "interface": "cli", "adapter": "acp", "command": PY,
                             "cli_model": "agent-default", "acp": {"args": [PEER, str(transcript), options]}})
    res = await adapter.call("QUESTION", {"id": "n"}, ws, timeout=30.0)
    assert res.ok, res.error
    assert res.text == recorded["answer"] and res.session_token == recorded["session"]
    assert recorded["version"] == 1 and res.native["acp"]["protocol"] == 1, "판 2 요청에 판 1 로 답한 녹화다"
    assert res.native["acp"]["agent"] == recorded["agent"]


# ── 판 협상 ────────────────────────────────────────────────────────────
async def test_the_handshake_offers_both_generations(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [{"say": "ok"}]})
    assert res.ok and res.native["acp"]["protocol"] == 1
    (init,) = sent(tmp_path, "initialize")
    assert init["protocolVersion"] == 2
    assert init["clientInfo"] == init["info"] and init["info"]["name"] == "nabla"
    assert init["capabilities"] == {}


async def test_a_v1_shaped_answer_that_says_version_2_is_v1(tmp_path, ws):
    # Antigravity 는 v1 모양으로 답하면서 판을 2 라고 적는다 — 모양으로 가른다
    res = await call(tmp_path, ws, {"initialize": {"protocolVersion": 2}, "turn": [{"say": "ok"}]})
    assert res.ok and res.text == "ok" and res.native["acp"]["protocol"] == 1


@pytest.mark.parametrize("version", [3, 0, "1", True, None])
async def test_a_version_outside_the_offer_is_refused(tmp_path, ws, version):
    res = await call(tmp_path, ws, {"initialize": {"protocolVersion": version}, "turn": [{"say": "ok"}]})
    assert not res.ok and f"protocol version {version!r}" in res.error
    assert sent(tmp_path, "session/new") == []


# ── v2 에이전트 ────────────────────────────────────────────────────────
async def test_a_v2_agent_finishes_its_turn_on_idle(tmp_path, ws):
    seen: list[dict] = []
    res = await call(tmp_path, ws, {"v2": True, "turn": [
        {"say": "Let me look."},
        {"tool": {"toolCallId": "t1", "title": "Read", "kind": "read", "status": "pending"}},
        {"tool_update": {"toolCallId": "t1", "status": "completed"}},
        {"say": "DONE"}], "stop": {"usage": {"inputTokens": 10, "outputTokens": 2, "totalTokens": 12}}},
        on_progress=seen.append)
    assert res.ok, res.error
    assert res.text == "DONE", "v2 의 첫 tool_call_update 가 호출의 시작이라 앞의 글은 곁말이다"
    assert res.native["acp"]["protocol"] == 2 and res.native["acp"]["tool_calls"] == {"read": 1}
    assert res.native["acp"]["stop_reason"] == "end_turn" and res.tokens["total"] == 12
    assert res.native["acp"]["agent"] == {"name": "fake-agent", "version": "9.9.9"}
    assert any(e.get("kind") == "tool" for e in seen)


async def test_a_v2_permission_subject_is_decided_by_the_node_permission(tmp_path, ws):
    res = await call(tmp_path, ws, {"v2": True, "turn": [
        {"ask": {"toolCallId": "w1", "title": "Write", "kind": "edit",
                 "locations": [{"path": str(ws / "a.txt")}]},
         "allowed": [{"say": "WROTE"}], "rejected": [{"say": "REFUSED"}]}]}, permission="plan")
    assert res.ok and res.text == "REFUSED"
    assert res.native["permission_denials"] == [{"tool": "Write"}]


async def test_a_v2_session_gets_typed_mcp_servers_and_resumes_without_load(tmp_path, ws):
    res = await call(tmp_path, ws, {"v2": True, "turn": [{"say": "ok"}]}, resume_token="sess-9",
                     node={"memory": "session"})
    assert res.ok and res.session_token == "sess-9"
    assert sent(tmp_path, "session/load") == [] and len(sent(tmp_path, "session/resume")) == 1
    assert acp_wire.mcp_servers(2, [{"name": "m", "command": "x", "args": []}]) == [
        {"type": "stdio", "name": "m", "command": "x", "args": []}]
    assert acp_wire.mcp_servers(1, [{"name": "m", "command": "x"}]) == [{"name": "m", "command": "x"}]


async def test_a_v2_agent_that_dies_after_accepting_the_prompt_is_a_failure(tmp_path, ws):
    res = await call(tmp_path, ws, {"v2": True, "turn": [{"say": "half"}, {"stderr": "panic\n"}, {"exit": 7}]})
    assert not res.ok and "exited before it answered" in res.error and "panic" in res.error


async def test_v2_config_options_use_config_id(tmp_path, ws):
    option = {"configId": "mode", "category": "mode", "currentValue": "default", "type": "select",
              "options": [{"value": "default"}, {"value": "plan"}]}
    res = await call(tmp_path, ws, {"v2": True, "session": {"configOptions": [option]}, "turn": [{"say": "ok"}]},
                     permission="plan", acp={"modes": {"plan": "plan"}})
    assert res.ok, res.error
    (asked,) = sent(tmp_path, "session/set_config_option")
    assert asked == {"sessionId": "sess-1", "configId": "mode", "value": "plan", "type": "id"}


# ── 인증 ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("v2,method", [(False, "authenticate"), (True, "auth/login")])
async def test_auth_required_signs_in_once_and_reopens(tmp_path, ws, v2, method):
    res = await call(tmp_path, ws, {"v2": v2, "auth": {
        "methods": [{"id": "key", "name": "Key", "type": "env_var"}, {"id": "agent", "name": "Agent"}]
        if not v2 else [{"methodId": "agent", "name": "Agent", "type": "agent"}],
        "accept": "agent"}, "turn": [{"say": "ok"}]})
    assert res.ok, res.error
    assert sent(tmp_path, method) == [{"methodId": "agent"}]
    assert len(sent(tmp_path, "session/new")) == 2


async def test_the_entry_can_name_the_sign_in_method(tmp_path, ws):
    res = await call(tmp_path, ws, {"auth": {"methods": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
                                             "accept": "b"}, "turn": [{"say": "ok"}]}, acp={"auth_method": "b"})
    assert res.ok and sent(tmp_path, "authenticate") == [{"methodId": "b"}]


@pytest.mark.parametrize("auth,acp,needle", [
    ({"methods": [{"id": "key", "name": "Key", "type": "env_var"}], "accept": "key"}, None, None),
    ({"methods": [{"id": "agent", "name": "Agent"}], "accept": "agent"}, {"authenticate": False}, None),
    ({"methods": [{"id": "agent", "name": "Agent"}], "accept": "other"}, None, "signing in with 'agent' failed"),
    ({"methods": [{"id": "agent", "name": "Agent"}], "accept": "agent"}, {"auth_method": "missing"},
     "did not offer the sign-in method 'missing'"),
    ({"methods": [{"id": "term", "name": "T", "type": "terminal"}], "accept": "term"}, {"auth_method": "term"},
     "needs terminal sign-in"),
])
async def test_a_sign_in_that_cannot_finish_is_an_auth_failure(tmp_path, ws, auth, acp, needle):
    res = await call(tmp_path, ws, {"auth": auth, "turn": [{"say": "ok"}]}, acp=acp)
    assert not res.ok and "authentication required" in res.error
    assert (res.failure_class, res.retryable) == ("auth", False)
    assert classify_failure(res.error) == ("auth", False)
    if needle:
        assert needle in res.error
    else:
        assert sent(tmp_path, "authenticate") == [], "부를 수 없는 방법 · 끈 인증은 부르지 않는다"
    assert sent(tmp_path, "session/prompt") == []


def test_auth_method_selection_matches_the_engine():
    assert acp_wire.pick_auth_method(None, None) == (None, None)
    assert acp_wire.pick_auth_method(None, "cfg") == ("cfg", None), "광고가 없으면 정한 방법을 그대로 쓴다"
    assert acp_wire.pick_auth_method([{"id": "x", "type": "env_var"}], None) == (None, None)
    assert acp_wire.pick_auth_method([{"id": "x", "type": "env_var"}, {"id": "y", "type": "agent"}], None) == ("y", None)


# ── 다시 열기 · stderr ───────────────────────────────────────────────────
@pytest.mark.parametrize("load", [False, True])
async def test_the_session_meta_rides_on_reopen(tmp_path, ws, load):
    caps = {"agentCapabilities": {"loadSession": True, "sessionCapabilities": {}}} if load else {}
    meta = {"edits": {"yoloMode": False}}
    res = await call(tmp_path, ws, {"initialize": caps, "turn": [{"say": "ok"}]}, resume_token="sess-9",
                     node={"memory": "session"}, permission="edits", acp={"new_meta": meta})
    assert res.ok, res.error
    (reopened,) = sent(tmp_path, "session/load" if load else "session/resume")
    assert reopened["_meta"] == {"yoloMode": False} and reopened["sessionId"] == "sess-9"


async def test_the_stderr_tail_in_an_error_hides_secrets_and_paths(tmp_path, ws):
    secret = "sk-" + "a1B2" * 8
    res = await call(tmp_path, ws, {"turn": [{"stderr": f"crash in {ws / 'x.py'} with Bearer {secret}\n"},
                                             {"exit": 2}]})
    assert not res.ok and "exited before it answered" in res.error
    assert secret not in res.error and str(ws) not in res.error and "crash in" in res.error

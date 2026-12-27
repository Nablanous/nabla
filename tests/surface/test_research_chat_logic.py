"""조사 모드 · 네트워크 칸이 화면의 노드 대화 요청에 실리는지 - node 로 실제 함수를 평가한다(D406).

백엔드가 받아도 화면이 거짓(차단)을 참값 거름에 걸려 버리면 요청에 닿지 않는다. 노드가 정하지 않은 칸은 팀의 policy 를 따라야 하는데
(팀 실행이 그렇게 돈다) 그것도 화면이 실어야 닿는다. 그래서 `NodePanel.jsx` 의 `soloFields` 를 소스에서 떼어 내 node 로 돌린다.

Build 의 "Ask with this role" 은 노드 하나 run 이다(D651 3단계 - `POST /api/runs` 의 `agent`). 요청 몸(`soloRequest`)은 노드의 칸을 `agent` 에, run 의 칸(권한 ·
팀 policy 의 네트워크)을 몸에 싣는다 - 서버의 요청 모델(`RunRequest` · `AgentRunSpec`, `agent` 안의 모르는 칸은 422)로 그 몸을 그대로 재 본다.

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from backend.runs_api import RunRequest, _agent_request_problem

from _paths import REPO_ROOT

NODE_PANEL = REPO_ROOT / "frontend" / "src" / "components" / "NodePanel.jsx"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _solo_fields(calls: list[tuple]) -> list[dict]:
    """`soloFields(spec, policy)` 를 인자 쌍마다 평가해 결과 목록을 돌려준다."""
    node = _node()
    match = re.search(r"const soloFields = \(spec, policy\) => \(\{.*?\n\}\)", NODE_PANEL.read_text(encoding="utf-8"), re.S)
    assert match, "soloFields 를 못 찾았다"
    probe = match.group(0) + "\nconst calls = " + json.dumps(calls) + "\nconsole.log(JSON.stringify(calls.map(([s, p]) => soloFields(s, p))))"
    out = subprocess.run([node, "-e", probe], capture_output=True, text=True, timeout=60, check=True).stdout
    return json.loads(out)


def test_the_web_standalone_chat_request_carries_a_false_network():
    """`soloFields`(NodePanel) - 거짓(차단)이 참값 거름에 걸려 사라지던 것을 잠근다. 실제 함수를 node 로 평가한다."""
    assert _solo_fields([
        ({"role_prompt": "r", "permission": "research", "network": False}, None),
        ({"network": True}, None),
        ({"role_prompt": "r"}, None),
        ({"network": "true"}, None),                                   # 불린이 아니면 싣지 않는다
        (None, None),
    ]) == [{"role_prompt": "r", "permission": "research", "network": False}, {"network": True}, {"role_prompt": "r"}, {}, {}]


def test_the_node_editor_hands_the_teams_policy_to_the_solo_chat():
    """`soloFields` 가 policy 를 따라도 편집기가 그것을 안 넘기면 소용이 없다 - 배선을 잠근다(Build 의 "Talk to this agent" 가 실행 전 solo 호출이다)."""
    text = (REPO_ROOT / "frontend" / "src" / "components" / "inspector" / "NodeEditor.jsx").read_text(encoding="utf-8")
    calls = re.findall(r"<NodeTalk\b[^>]*\brunId=\{null\}[^>]*/>", text)
    assert len(calls) == 1 and "policy={working?.policy}" in calls[0], calls
    assert "soloFields(spec, policy)" in NODE_PANEL.read_text(encoding="utf-8")


def test_the_web_standalone_chat_follows_the_teams_policy_where_the_node_is_silent():
    """"Ask with this role" 는 노드를 팀 안에서 돌릴 때와 같은 기본을 따라야 한다 - 노드 편집기의 Network 칸이 "Default — team setting" 이라 말하고 CLI · REST 도 그렇게 돈다.
    노드가 정한 값은 늘 이기고, 모양이 틀린 policy 값은 싣지 않는다(서버가 400 으로 거절하는 값을 화면이 만들지 않는다)."""
    research = {"permission": "research", "network": False}
    assert _solo_fields([
        ({"role_prompt": "r"}, research),                                              # 노드가 조용하면 팀의 조사 기본 차단이 닿는다
        ({"role_prompt": "r", "permission": "edits", "network": True}, research),      # 노드가 정한 값이 이긴다
        ({"network": False}, {"network": True}),                                       # 노드의 차단이 팀의 허용을 이긴다
        ({}, {"network": True}),
        ({}, {"permission": "plan"}),                                                  # 좁히는 권한은 싣는다
        ({}, {"permission": "edits", "network": True}),                                # 넓히는 권한은 싣지 않는다 - 노드에도 명시로 적혀 상속 에이전트의 기본(edits)을 넘는다
        ({}, {"permission": "full"}),
        ({}, {"permission": 5, "network": "false"}),                                   # 모양이 틀린 값은 싣지 않는다
        ({}, {}),
        ({}, None),
    ]) == [{"role_prompt": "r", "permission": "research", "network": False},
           {"role_prompt": "r", "permission": "edits", "network": True},
           {"network": False}, {"network": True}, {"permission": "plan"}, {"network": True}, {}, {}, {}, {}]


def _solo_requests(calls: list[tuple]) -> list[dict]:
    """`soloRequest(query, agentRef, spec, policy)` 를 인자 묶음마다 평가한다 - `soloFields` 위에 서므로 둘을 함께 떼어 낸다."""
    node = _node()
    text = NODE_PANEL.read_text(encoding="utf-8")
    fields = re.search(r"const soloFields = \(spec, policy\) => \(\{.*?\n\}\)", text, re.S)
    request = re.search(r"^const soloRequest = \(query, agentRef, spec, policy\) => \{.*?\n\}\n", text, re.S | re.M)
    assert fields and request, "soloFields · soloRequest 를 못 찾았다"
    probe = (fields.group(0) + "\n" + request.group(0) + "\nconst calls = " + json.dumps(calls)
             + "\nconsole.log(JSON.stringify(calls.map((c) => soloRequest(...c))))")
    out = subprocess.run([node, "-e", probe], capture_output=True, text=True, timeout=60, check=True).stdout
    return json.loads(out)


def test_ask_with_this_role_starts_a_one_agent_run_the_server_accepts():
    """"Ask with this role" 의 몸 - 노드의 칸(역할 · 역할 파일 · 하네스 모드 · 모델 · 강도 · 노드의 네트워크)은 `agent` 에, run 의 칸(권한 · 팀 policy 의 네트워크)은
    몸에 선다. 팀 run 처럼 노드가 정한 네트워크는 노드의 것이고 policy 의 네트워크는 러너가 조용한 노드에 얹는 run 의 것이다. 몸마다 서버의 요청 모델이
    그대로 받고(`agent` 안의 모르는 칸은 422) 노드 하나 run 의 짝 검사(`_agent_request_problem`)도 지난다."""
    node = {"role_prompt": "Write.", "role_file": "roles/writer.md", "harness_mode": "isolated", "model": {"id": "claude-code", "submodel": "opus"},
            "effort": "high", "permission": "research", "network": False, "title": "not a run field"}
    bodies = _solo_requests([
        ("Summarize", "writer", node, None),
        ("Q", "writer", {"role_prompt": "r"}, {"permission": "research", "network": False}),     # 노드가 조용하면 팀의 조사 기본 · 차단이 run 의 칸으로
        ("Q", "writer", {"network": True}, {"network": False}),                                    # 노드의 허용이 이긴다 - run 에 policy 를 다시 싣지 않는다
        ("Q", "writer", {"permission": "edits"}, {"permission": "plan"}),                          # 노드가 정한 권한이 이긴다
        ("Q", "writer", {}, {"permission": "full", "network": "false"}),                           # 넓히는 권한 · 꼴이 틀린 값은 싣지 않는다
        ("Q", "writer", None, None),
    ])
    assert bodies == [
        {"query": "Summarize", "agent": {"id": "writer", "role_prompt": "Write.", "role_file": "roles/writer.md", "harness_mode": "isolated",
                                         "model": {"id": "claude-code", "submodel": "opus"}, "effort": "high", "network": False},
         "permission": "research"},
        {"query": "Q", "agent": {"id": "writer", "role_prompt": "r"}, "permission": "research", "network": False},
        {"query": "Q", "agent": {"id": "writer", "network": True}},
        {"query": "Q", "agent": {"id": "writer"}, "permission": "edits"},
        {"query": "Q", "agent": {"id": "writer"}},
        {"query": "Q", "agent": {"id": "writer"}},
    ]
    for body in bodies:
        assert "agent_id" not in body
        req = RunRequest.model_validate(body)
        assert req.agent is not None and req.agent.id == "writer"
        assert _agent_request_problem(req) is None


def _eval_function(name: str, calls: list) -> list:
    """`NodePanel.jsx` 의 최상위 `const <name> = (events) => { ... }` 를 떼어 인자마다 평가한다."""
    node = _node()
    match = re.search(r"const " + name + r" = \(events\) => \{.*?\n\}\n", NODE_PANEL.read_text(encoding="utf-8"), re.S)
    assert match, f"{name} 를 못 찾았다"
    probe = match.group(0) + "\nconst calls = " + json.dumps(calls) + f"\nconsole.log(JSON.stringify(calls.map((c) => {name}(c))))"
    return json.loads(subprocess.run([node, "-e", probe], capture_output=True, text=True, timeout=60, check=True).stdout)


def test_the_solo_chat_collects_the_runners_notices_as_warnings():
    """"Ask with this role" 는 `POST /api/runs` 로 노드 하나 run 을 시작하고 폴링한다 - 러너가 노드 시작 때 낸 `network_notice` · `permission_notice` 를 읽지 않으면 읽기 전용이 부분만 걸렸다는 것도
    네트워크 차단이 프롬프트의 부탁뿐이라는 것도 화면에 안 보인다(Codex 4라운드). 글은 노드 대화의 `warnings` 와 같고 같은 글은 한 번이다."""
    denied = {"event": "network_notice", "node": "a", "requested": False, "note": "network is denied only in the prompt — this agent has no switch for it"}
    allowed = {"event": "network_notice", "node": "a", "requested": True, "note": "x"}
    readonly = {"event": "permission_notice", "node": "a", "note": "read-only research is only a request in the prompt — this agent does not enforce it"}
    noise = {"event": "node_start", "node": "a"}
    assert _eval_function("soloNotices", [
        [noise, denied, readonly, noise],
        [denied, denied, allowed, readonly, readonly],                  # 폴백 뒤 다시 나는 안내는 한 번만
        [noise], [], None, [None, {"event": "network_notice", "requested": False}],
    ]) == [
        ["network denied — network is denied only in the prompt — this agent has no switch for it",
         "read-only — read-only research is only a request in the prompt — this agent does not enforce it"],
        ["network denied — network is denied only in the prompt — this agent has no switch for it", "network allowed — x",
         "read-only — read-only research is only a request in the prompt — this agent does not enforce it"],
        [], [], [], ["network denied — "],
    ]


def test_the_solo_chat_hands_the_collected_notices_to_the_item():
    """배선을 잠근다 - `send` 의 솔로 갈래는 `askSolo` 가 모은 안내를 항목의 `warnings` 로 넘긴다(그 목록을 그리는 칸은 노드 대화와 같다). 이벤트 로그를 한 쪽만 읽던 옛 호출은 없다."""
    text = NODE_PANEL.read_text(encoding="utf-8")
    assert re.search(r"await askSolo\(\s*api, soloRequest\(msg, agentRef, spec, policy\), \{ alive: \(\) => aliveRef\.current \}\)", text)
    assert re.search(r"settle\(\{ answer: final\?\.final_output \?\? null, mode: 'solo', runId: soloRunId, warnings,", text)
    assert "api.runEvents(" not in text and "client.runEvents(runId, cursor)" in text
    assert "it.warnings" in text and 'data-testid="node-talk-warnings"' in text


# 서버의 `GET /api/runs/{id}` · `/events` 와 같은 모양의 가짜 - 도는 동안은 {status: 'running', events, next}, 끝나면 run.json, 로그는 since 줄부터 최대 2000개와 읽은 끝 줄 번호(`next`).
_FAKE_SERVER = """
const net = (text, requested = false) => ({ event: 'network_notice', node: 'agent', requested, note: text })
const ro = (text) => ({ event: 'permission_notice', node: 'agent', note: text })
const filler = (n) => Array.from({ length: n }, (_, i) => ({ event: 'output', node: 'agent', i }))
const DONE = { status: 'completed', final_output: 'the answer' }
const RUNNING = (events, next) => ({ status: 'running', events, next })
const server = (spec) => {
  const seen = { polls: [], reads: [], created: [] }
  return {
    seen,
    createRun: async (body) => { seen.created.push(body); return { run_id: 'r1' } },
    run: async (_id, since) => { seen.polls.push(since); return spec.polls[Math.min(seen.polls.length - 1, spec.polls.length - 1)] },
    runEvents: async (_id, since) => {
      seen.reads.push(since)
      if (spec.failRead === seen.reads.length) throw new Error('log unreadable')
      const events = (spec.log || []).slice(since, since + 2000)
      return { run_id: 'r1', events, next: since + events.length, done: true }
    },
  }
}
const ask = async (spec, opts = {}) => {
  const client = server(spec)
  const out = await askSolo(client, { query: 'q', agent: { id: 'writer' } }, { sleep: async () => {}, ...opts })
  return { warnings: out.warnings, status: out.final && out.final.status, answer: out.final && out.final.final_output,
           runId: out.runId, polls: client.seen.polls.length, reads: client.seen.reads, created: client.seen.created }
}
"""

_DENIED = "network denied — network is denied only in the prompt — this agent has no switch for it"
_READONLY = "read-only — read-only research is only a request in the prompt — this agent does not enforce it"
_FALLBACK = "network denied — web tools are turned off, but commands the agent runs can still reach the network"


def _ask_solo(scenarios_js: str) -> dict:
    """`askSolo`(NodePanel)를 가짜 서버로 돌린다 - 폴링 · 쪽 나누기 · 로그 읽기 실패를 실제 비동기 경로로 잰다. 소스에서 상수와 세 함수를 떼어 node 로 평가한다."""
    node = _node()
    text = NODE_PANEL.read_text(encoding="utf-8")
    consts = re.findall(r"^const SOLO_[A-Z_]+ = \d+$", text, re.M)
    assert len(consts) == 3, consts
    parts = []
    for name in ("soloNotices", "soloLogNotices", "askSolo"):
        match = re.search(r"^const " + name + r" = .*?\n\}\n", text, re.S | re.M)
        assert match, f"{name} 를 못 찾았다"
        parts.append(match.group(0))
    probe = "\n".join(consts + parts) + _FAKE_SERVER + "\n(async () => {\nconst out = {}\n" + scenarios_js + "\nconsole.log(JSON.stringify(out))\n})().catch((e) => { console.error(e); process.exit(1) })\n"
    done = subprocess.run([node, "-"], input=probe, capture_output=True, text=True, timeout=120, check=True, encoding="utf-8")
    return json.loads(done.stdout)


def test_the_solo_chat_reads_the_finished_runs_event_log_to_the_end():
    """마지막 폴링 뒤에 난 안내(첫 폴링 전에 끝난 run 포함)는 로그에만 있다 - 로그는 한 번에 2,000개까지라 출력 이벤트가 쌓인 뒤 폴백으로 난 안내는 첫 쪽 밖에 있다(Codex 5라운드).
    `next` 를 따라 끝까지 읽어야 그 경고가 답 옆에 뜬다."""
    out = _ask_solo("""
    const log = [...filler(10), ro('read-only research is only a request in the prompt — this agent does not enforce it'),
                 ...filler(2589), net('web tools are turned off, but commands the agent runs can still reach the network'), ...filler(1900)]
    out.paged = await ask({ polls: [DONE], log })
    out.short = await ask({ polls: [DONE], log: [...filler(3), net('network is denied only in the prompt — this agent has no switch for it')] })
    """)
    paged = out["paged"]
    assert paged["warnings"] == [_READONLY, _FALLBACK]                       # 둘째 쪽(2,600번째 줄)의 폴백 안내가 첫 쪽의 안내 뒤에 붙는다
    assert paged["reads"] == [0, 2000, 4000, 4501]                            # 응답의 next 를 따라 끝(더 읽을 줄 없음)까지
    assert (paged["status"], paged["answer"], paged["runId"], paged["polls"]) == ("completed", "the answer", "r1", 1)
    assert paged["created"] == [{"query": "q", "agent": {"id": "writer"}}]    # 시작은 `POST /api/runs`(api.createRun) 한 번이다 - 받은 몸 그대로
    assert out["short"]["warnings"] == [_DENIED] and out["short"]["reads"] == [0, 4]


def test_the_solo_chat_keeps_the_notices_it_saw_while_polling_when_the_log_cannot_be_read():
    """도는 동안 받은 안내는 마지막 로그 읽기가 실패해도(또는 서버가 빈 목록을 돌려줘도) 버리지 않는다 - 답은 그대로 보인다(Codex 5라운드)."""
    out = _ask_solo("""
    const seenWhileRunning = RUNNING([net('network is denied only in the prompt — this agent has no switch for it')], 1)
    out.failed = await ask({ polls: [seenWhileRunning, DONE], log: [], failRead: 1 })
    const big = [...filler(5), net('network is denied only in the prompt — this agent has no switch for it'), ...filler(2494),
                 net('web tools are turned off, but commands the agent runs can still reach the network'), ...filler(100)]
    out.midway = await ask({ polls: [DONE], log: big, failRead: 2 })
    out.empty = await ask({ polls: [seenWhileRunning, DONE], log: [] })
    out.silent = await ask({ polls: [DONE], log: [], failRead: 1 })
    """)
    assert (out["failed"]["warnings"], out["failed"]["answer"], out["failed"]["status"]) == ([_DENIED], "the answer", "completed")
    assert out["midway"]["warnings"] == [_DENIED] and out["midway"]["reads"] == [0, 2000]    # 둘째 쪽에서 실패해도 첫 쪽까지 모은 안내는 남는다
    assert out["empty"]["warnings"] == [_DENIED] and out["empty"]["reads"] == [0]            # 파일을 못 열면 서버가 빈 목록을 준다
    assert out["silent"]["warnings"] is None and out["silent"]["answer"] == "the answer"     # 모은 것이 없으면 경고도 없다


def test_the_solo_chat_merges_the_polled_and_the_logged_notices_once():
    """폴링에서 본 안내와 로그의 안내는 같은 글이 한 번만 남고, 폴링에서 본 것이 앞선다. 안내가 하나도 없으면 `null` 이다(경고 칸이 안 그려진다)."""
    out = _ask_solo("""
    const a = net('network is denied only in the prompt — this agent has no switch for it')
    const p = ro('read-only research is only a request in the prompt — this agent does not enforce it')
    const late = net('web tools are turned off, but commands the agent runs can still reach the network')
    out.merged = await ask({ polls: [RUNNING([a, p], 2), RUNNING([a], 3), DONE], log: [a, p, late] })
    out.none = await ask({ polls: [RUNNING(filler(3), 3), DONE], log: filler(3) })
    """)
    assert out["merged"]["warnings"] == [_DENIED, _READONLY, _FALLBACK] and out["merged"]["polls"] == 3
    assert out["none"]["warnings"] is None


def test_the_solo_chat_stops_without_reading_the_log_when_the_run_never_finishes_or_the_panel_is_gone():
    """끝나지 않은 run(시간 초과)이나 닫힌 패널에는 로그를 읽지 않는다 - 그때까지 폴링에서 본 안내는 시간 초과 오류 옆에 남는다."""
    out = _ask_solo("""
    const a = net('network is denied only in the prompt — this agent has no switch for it')
    out.timeout = await ask({ polls: [RUNNING([a], 1)] })
    out.gone = await ask({ polls: [RUNNING([a], 1), DONE], log: [a] }, { alive: (() => { let n = 0; return () => n++ < 1 })() })
    """)
    assert out["timeout"]["status"] is None and out["timeout"]["polls"] == 300 and out["timeout"]["reads"] == []
    assert out["timeout"]["warnings"] == [_DENIED]
    assert out["gone"]["status"] is None and out["gone"]["polls"] == 1 and out["gone"]["reads"] == []

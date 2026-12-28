"""Chat 에 쓸 엔진(D672)의 화면 판정 - 순수 모듈 `frontend/src/features/agent-hub/chatEngines.js` 를 node 로 불러 잰다.

Providers 의 덧줄(`Runs in teams, not in Chat` 는 이 Chat 판의 엔진에 instance 가 없는 에이전트만), 엔진 전용 줄(엔진 전용 · 추가한 agent, D705), 기본 공급자 판정, 상태 낱말
(엔진이 도는 턴을 못 읽으면 쉼이 아니라 `Waiting` - 포크 계약 6c, 엔진 문장은 툴팁에만), `Use in Chat` 을 막는 때(켜기만 막는다), 로그인의 길을 잰다.
화면 연결은 Playwright(`frontend/tests/agent-hub-chat-engines.spec.js`)가 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "chatEngines.js"

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[2]).href)
const inst = (over = {}) => ({ installed: true, status: 'ready', auth: 'authenticated', authLabel: 'Plus', version: '1.0', running: false,
  pendingEnabled: null, signInInChat: false, message: null, ...over })
const data = {
  engine: { state: 'ready' }, runningKnown: true,
  engines: [
    { instanceId: 'codex', driver: 'codex', useInChat: true, enabled: true, engineOnly: false, instance: inst() },
    { instanceId: 'muse', driver: 'muse', useInChat: false, enabled: false, engineOnly: true, instance: inst({ installed: false }) },
    { instanceId: 'gemini_cli', driver: 'acpRegistry', useInChat: false, enabled: false, engineOnly: true, instance: inst({ signInInChat: true }) },
  ],
  agents: {
    codex: { instanceId: 'codex', driver: 'codex', live: true, refusal: null },
    kimi: { instanceId: null, driver: null, live: false, refusal: { code: 'unsupported_base', message: 'Chat has no engine for this CLI.' } },
    off: { instanceId: 'codex', driver: 'codex', live: false, refusal: null },
    isolated: { instanceId: null, driver: null, live: false, refusal: { code: 'isolated_harness', message: 'Isolated.' } },
    broken: { instanceId: null, driver: null, live: false, refusal: { code: 'account_unavailable', message: 'Folder is not usable.' } },
    cursor: { instanceId: null, driver: 'cursor', live: true, refusal: null },
  },
}
const out = {}
out.teams = [m.teamsOnlyLine(data, 'kimi'), m.teamsOnlyLine(data, 'codex'), m.teamsOnlyLine(data, 'nobody'), m.teamsOnlyLine(null, 'kimi')]
out.teamsGone = [m.teamsOnlyLine(data, 'cursor'), m.teamsOnlyLine(data, 'off')]
out.teamsByCode = [m.teamsOnlyLine(data, 'isolated')?.text ?? null, m.teamsOnlyLine(data, 'broken')]
out.teamsInTerminal = [m.teamsOnlyLine(data, 'kimi', true)?.text, m.teamsOnlyLine(data, 'codex', true)]
out.chatOnly = m.engineOnlyAgents(data).map((e) => e.instanceId)
out.of = m.chatEngineOf(data, 'codex').engine.instanceId
const codex = data.engines[0]
const word = (engine, listing) => m.engineStateWord(engine, listing).word
out.words = {
  ready: word(codex, m.enginesOf(data)),
  readyTitle: m.engineStateWord(codex, m.enginesOf(data)).title,
  notKnown: word(codex, { state: 'ready', runningKnown: false }),
  pending: m.engineStateWord({ ...codex, instance: inst({ pendingEnabled: false }) }, { state: 'ready', runningKnown: true }),
  running: word({ ...codex, instance: inst({ running: true }) }, { state: 'ready', runningKnown: true }),
  off: word({ ...codex, useInChat: false, enabled: false }, { state: 'ready', runningKnown: true }),
  unavailable: word({ ...codex, enabled: false }, { state: 'ready', runningKnown: true }),
  notInstalled: word(data.engines[1], { state: 'ready', runningKnown: true }),
  signedOut: word({ ...codex, instance: inst({ auth: 'unauthenticated' }) }, { state: 'ready', runningKnown: true }),
  error: m.engineStateWord({ ...codex, instance: inst({ status: 'error', message: 'C:\\some\\folder failed' }) }, { state: 'ready', runningKnown: true }),
  missing: word({ ...codex, instance: null }, { state: 'ready', runningKnown: true }),
  unreachable: word(codex, { state: { state: 'unreachable' } }),
}
const cold = { installed: false, status: 'warning', auth: 'unknown', authLabel: null }
out.settling = {
  notYetOn: m.engineSettling({ ...codex, instance: inst({ ...cold, enabled: false, status: 'disabled' }) }),
  notYetChecked: m.engineSettling({ ...codex, instance: inst(cold) }),
  whoseAccount: m.engineSettling({ ...codex, enabled: false, refusal: { code: 'account_unverified' }, instance: inst(cold) }),
  triedOut: m.engineSettling({ ...codex, instance: inst({ status: 'unknown', auth: 'unknown' }) }),
  ready: m.engineSettling(codex),
  missing: m.engineSettling({ ...codex, instance: inst({ installed: false, status: 'error' }) }),
  signedOut: m.engineSettling({ ...codex, enabled: false, refusal: { code: 'signed_out' }, instance: inst(cold) }),
  slowAccount: m.engineSettling({ ...codex, instance: inst({ status: 'warning', auth: 'unknown' }) }),
  afterTheTurn: m.engineSettling({ ...codex, instance: inst({ ...cold, pendingEnabled: true }) }),
  turnedOff: m.engineSettling({ ...codex, useInChat: false, enabled: false, instance: inst(cold) }),
  gone: [m.engineSettling(null), m.engineSettling({ ...codex, instance: null })],
  word: word({ ...codex, instance: inst(cold) }, { state: 'ready', runningKnown: true }),
}
const starts = (over, refusal = null, engine = {}) => m.chatStarts({ ...data, engines: [{ ...codex, name: 'Codex', ...engine, instance: over && inst(over) }], agents: { codex: { ...data.agents.codex, refusal } } }, 'codex')
out.starts = {
  ready: starts({}),
  triedOut: starts({ status: 'unknown', message: 'Checking ACP authentication ...' }),
  notYetOn: starts({ ...cold, enabled: false, status: 'disabled' }),
  failed: starts({ status: 'warning', auth: 'unknown', message: 'Codex needs a newer Node.js.' }),
  wordless: starts({ status: 'error' }),
  refused: starts({ status: 'warning', message: 'Old news.' }, { code: 'key_missing', message: 'Add your key.' }),
  switchedOff: starts({ status: 'warning', message: 'Old news.' }, null, { useInChat: false, enabled: false }),
  noEngine: [starts(null), m.chatStarts(data, 'kimi'), m.chatStarts(data, 'nobody'), m.chatStarts(null, 'codex')],
}
out.switches = {
  live: m.switchState(m.chatEngineOf(data, 'codex')),
  offAgentOffSwitch: m.switchState({ agent: { live: false, refusal: null }, engine: { useInChat: false } }),
  offAgentOnSwitch: m.switchState({ agent: { live: false, refusal: null }, engine: { useInChat: true } }),
  noEngine: m.switchState(m.chatEngineOf(data, 'kimi')),
}
out.signIn = [m.signInPath(data.engines[2]), m.signInPath(codex, { terminal: true }), m.signInPath(codex)]
out.empty = m.enginesOf('nope')
out.base = [{ agent_class: 'base' }, { agent_class: 'base', specialized: false }, { agent_class: 'base', specialized: true }, { agent_class: 'custom', specialized: true }, { id: 'unmarked' }, null, 'base'].map(m.isBaseProvider)
const mailed = inst({ authLabel: 'Signed in as owner@example.com' })
const mailMsg = 'Re-authenticate owner@example.com to continue'
out.auth = {
  tags: [m.authTag(inst()), m.authTag(mailed), m.authTag(inst({ authLabel: null })), m.authTag(null), m.authTag(inst({ authLabel: 'owner@例子.公司' }))],
  mailedTitle: m.engineStateWord({ ...codex, instance: mailed }, { state: 'ready', runningKnown: true }).title,
  mailedMessages: [
    m.engineStateWord({ ...codex, instance: inst({ installed: false, message: mailMsg }) }, { state: 'ready', runningKnown: true }).title,
    m.engineStateWord({ ...codex, instance: inst({ auth: 'unauthenticated', message: mailMsg }) }, { state: 'ready', runningKnown: true }).title,
    m.engineStateWord({ ...codex, instance: inst({ status: 'error', message: mailMsg }) }, { state: 'ready', runningKnown: true }).title,
    m.engineStateWord({ ...codex, instance: inst({ status: 'warning', message: mailMsg }) }, { state: 'ready', runningKnown: true }).title,
  ],
}
process.stdout.write(JSON.stringify(out))
"""


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    runner = tmp_path_factory.mktemp("chat-engines") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_only_an_agent_without_an_engine_says_it_runs_in_teams(result):
    first, *rest = result["teams"]
    assert first == {"text": "Runs in teams, not in Chat", "title": "Chat has no engine for this CLI.", "testId": "agent-teams-only"}
    assert rest == [None, None, None]


def test_an_agent_that_only_opens_a_terminal_says_so(result):
    """터미널에만 띄우는 에이전트(D862)는 어디서 도는지까지 말한다. 엔진이 있는 에이전트에는 여전히 이 줄이 없다."""
    assert result["teamsInTerminal"] == ["Runs in teams, in a terminal", None]


def test_an_agent_this_chat_build_has_no_engine_for_says_it_runs_in_teams(result):
    """드라이버 표에는 있지만 이 Chat 판의 엔진이 더 모르는 드라이버(D685 뒤의 Cursor)는 instance 가 없다 - 서버가 거절을 싣지 않은 줄(`refusal: null`)이어도
    덧줄을 말한다(Codex 리뷰 #1 P2 - 드라이버가 있다는 까닭으로 말하지 않았다). instance 가 있는 꺼진 에이전트는 말하지 않는다."""
    gone, off = result["teamsGone"]
    assert gone == {"text": "Runs in teams, not in Chat", "title": "Runs in teams, not in Chat", "testId": "agent-teams-only"}
    assert off is None


def test_engine_only_agents_are_the_chat_only_cards(result):
    assert result["chatOnly"] == ["muse", "gemini_cli"] and result["of"] == "codex"


def test_state_words_never_read_idle_while_the_engine_cannot_read_its_turns(result):
    w = result["words"]
    assert w["ready"] == "Ready" and w["readyTitle"] == "Plus · 1.0"
    assert w["notKnown"] == "Waiting" and w["pending"]["word"] == "Waiting" and "after the running turn ends" in w["pending"]["title"]
    assert w["running"] == "Working" and w["off"] == "Off in Chat" and w["notInstalled"] == "Off in Chat"
    assert w["unavailable"] == "Unavailable in Chat"
    assert w["signedOut"] == "Signed out" and w["error"]["word"] == "Can't connect" and w["missing"] == "Not in this Chat"
    assert w["unreachable"] == "Can't reach Chat"


def test_an_engine_that_chat_still_checks_is_not_a_problem(result):
    settling = result["settling"]
    assert settling["word"] == "Not checked yet"
    assert [name for name, value in settling.items() if value is True] == ["notYetOn", "notYetChecked", "whoseAccount", "triedOut"]
    assert settling["gone"] == [False, False]


def test_an_agent_works_in_chat_only_after_the_engine_started_it(result):
    """Nabla 는 깔렸고 키가 있다는 것까지만 안다. 엔진이 시작해 본 것이 실패했으면 그 까닭을, 아직 해 보는 중이면 아무 까닭도 말하지 않는다. 다른 거절은 제 말이 따로 있다."""
    starts, waiting = result["starts"], {"works": False, "why": ""}
    assert starts["ready"] == {"works": True, "why": ""}
    assert starts["failed"] == {"works": False, "why": "Codex needs a newer Node.js."}
    assert starts["wordless"] == {"works": False, "why": "Codex didn't start"}
    assert [starts[name] for name in ("triedOut", "notYetOn", "refused", "switchedOff")] == [waiting] * 4
    assert starts["noEngine"] == [waiting] * 4


def test_use_in_chat_locks_only_turning_on(result):
    s = result["switches"]
    assert s["live"] == {"locked": False, "why": ""}
    assert s["offAgentOffSwitch"]["locked"] is True and s["offAgentOnSwitch"]["locked"] is False
    assert s["noEngine"] == {"locked": True, "why": "Chat has no engine for this CLI."}


def test_sign_in_goes_to_the_engine_page_only_when_the_engine_can_sign_in(result):
    assert result["signIn"] == ["chat", "terminal", "own"]
    assert result["empty"]["engines"] == [] and result["empty"]["state"]["state"] == "unknown"


def test_only_a_row_the_server_marks_base_is_a_base_provider(result):
    """Agent Hub 의 Agents 묶음이 빼는 줄(D705) - 서버의 `agent_class` 가 `base` 이고 특화(Studio 의 폼이 지은 편, D769)가 아닌 것뿐이다.
    표시가 없는 줄은 묶음에 남는다(칸이 빠진 답이 에이전트를 숨기지 않게)."""
    assert result["base"] == [True, True, False, False, False, False, False]


def test_an_auth_label_that_carries_an_email_never_reaches_the_row_or_its_tooltip(result):
    """D703 - 엔진 드라이버의 계정 꼬리표와 상태 메시지는 줄 · 툴팁에 실린다(바깥 표면). 메일을 실은 꼬리표·메시지는 비우고 안전한 값만 남긴다."""
    assert result["auth"]["tags"] == ["Plus", "", "", "", ""]                       # 마지막은 국제화 도메인 메일(owner@例子.公司)
    assert result["auth"]["mailedTitle"] == "1.0"
    assert result["auth"]["mailedMessages"] == ["", "", "", ""]


def test_a_broken_account_folder_does_not_say_it_runs_in_teams(result):
    """계정 폴더가 망가진 에이전트는 팀에서도 돌지 못한다 - 그 덧줄을 달지 않는다. 격리 하네스는 팀에서 돈다."""
    assert result["teamsByCode"] == ["Runs in teams, not in Chat", None]

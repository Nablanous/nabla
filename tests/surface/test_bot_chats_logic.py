"""봇 대화 목록(D587 · D595 · D654)의 순수 판정 - `frontend/src/features/bot-chats/botChats.js` 를 node 로 불러 잰다.

이 모듈은 봇 대화의 줄(대화 요약 + 세션 상태)과 순서, 그 가운데 Inbox 의 `Chats to approve` 에 서는 줄(비서가 아닌 앱의 지시가 사람의 승인을 기다린다 -
세션 상태의 까닭 `start_approval`)과 레일의 Inbox 알약에 더하는 그 수를 짓는다. 비서는 제 대화에서 물으므로(D763) 여기서 기다리지 않는다.
화면 연결은 Playwright `frontend/tests/operated-chat.spec.js` 가 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "features" / "bot-chats" / "botChats.js"

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[2]).href)
const out = {}
const op = (id, extra = {}) => ({ kind: 'connection', id, service: 'grok', name: id, ...extra })
const summaries = [
  { id: 'human', title: 'Mine', agent: 'codex', updated_at: '2026-11-16T09:00:00Z' },
  { id: 'idle-old', title: 'Old', agent: 'codex', updated_at: '2026-11-10T09:00:00Z', operator: op('grok') },
  { id: 'idle-new', title: '  New  ', agent: 'claude', updated_at: '2026-11-15T09:00:00Z', operator: op('grok') },
  { id: 'running', title: 'Busy', agent: 'claude', updated_at: '2026-11-01T09:00:00Z', operator: op('dot') },
  { id: 'waiting', title: '', agent: '', updated_at: '2026-10-01T09:00:00Z', operator: op('dot', { caller: { id: 'pm', name: 'Nablanous PM' } }) },
  { id: 'bad-op', title: 'x', operator: { kind: 'connection' } },
  null, 'junk',
]
const sessions = {
  'chat:waiting': { state: 'Waiting', evidence: 'approval', reason: 'start_approval', unread: true },
  'chat:running': { state: 'Running' },
  'chat:idle-new': { state: 'Done', unread: false },
  'chat:human': { state: 'Waiting', reason: 'start_approval' },
}
out.rows = m.botChatRows(summaries, sessions).map((r) => [r.id, r.title, r.agent, r.state, r.unread, r.doc === summaries.find((s) => s && s.id === r.id)])
out.noStates = m.botChatRows(summaries, null).map((r) => [r.id, r.state])
out.approve = m.botChatRows([...summaries, { id: 'asks', title: 'Asks', operator: op('dot') }],
                            { ...sessions, 'chat:asks': { state: 'Waiting', reason: 'awaiting_permission' } })
  .map((r) => [r.id, r.reason, m.needsApproval(r)])
out.approveJunk = [m.needsApproval(null), m.needsApproval({}), m.needsApproval({ state: 'running', reason: 'start_approval' })]
out.junk = [m.botChatRows(null, sessions), m.botChatRows('x', 'y')]
out.state = [m.botChatState({ state: 'Waiting' }), m.botChatState({ state: 'Running' }), m.botChatState({ state: 'Done' }),
             m.botChatState(null), m.botChatState([])]
out.words = [m.botChatStateWord(m.WAITING), m.botChatStateWord(m.RUNNING), m.botChatStateWord(m.OTHER), m.botChatStateWord('x')]
out.waiting = [
  m.waitingBotChats(sessions),
  m.waitingBotChats({ 'chat:a': { state: 'Waiting', reason: 'awaiting_permission' }, 'run:r': { state: 'Waiting', reason: 'start_approval' },
                      'chat:b': { state: 'Running', reason: 'start_approval' }, 'chat:c': null }),
  m.waitingBotChats(null), m.waitingBotChats([]),
]
out.signature = [m.busySignature(sessions), m.busySignature({}), m.busySignature(null),
                 m.busySignature({ 'chat:b': { state: 'Running' }, 'chat:a': { state: 'Waiting' }, 'run:x': { state: 'Running' } })]
out.isBot = [m.isBotChatRow(summaries[2]), m.isBotChatRow(summaries[0]), m.isBotChatRow(summaries[5]), m.isBotChatRow(null)]
out.reason = m.START_APPROVAL
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = _node()
    runner = tmp_path_factory.mktemp("bot-chats") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_rows_are_bot_chats_only_waiting_first_then_running_then_newest(result):
    # 사람의 대화 · 꼴이 틀린 연 쪽 · 쓰레기 줄은 빠진다. 제목은 다듬고, 요약은 그대로 든다(봇 이름 · 얼굴은 lib/operatedChat.js 가 푼다)
    assert result["rows"] == [
        ["waiting", "", "", "waiting", True, True],
        ["running", "Busy", "claude", "running", False, True],
        ["idle-new", "New", "claude", "other", False, True],
        ["idle-old", "Old", "codex", "other", False, True],
    ]
    # 세션 상태를 모르면 모두 쉼이고 최근 것부터다
    assert result["noStates"] == [["idle-new", "other"], ["idle-old", "other"], ["running", "other"], ["waiting", "other"]]
    assert result["junk"] == [[], []]
    assert result["isBot"] == [True, False, False, False]


def test_inbox_shows_only_chats_whose_instruction_waits_for_approval(result):
    # 도는 차례의 권한 요청(`awaiting_permission`)은 Inbox 의 Agents waiting for you 에 이미 선다 - 여기 또 서지 않는다
    assert result["approve"] == [["waiting", "start_approval", True], ["asks", "awaiting_permission", False], ["running", "", False], ["idle-new", "", False],
                                 ["idle-old", "", False]]
    assert result["approveJunk"] == [False, False, False]


def test_states_and_their_words(result):
    assert result["state"] == ["waiting", "running", "other", "other", "other"]
    assert result["words"] == ["Waiting for you", "Running", "", ""]


def test_the_inbox_count_takes_only_bot_instructions_waiting_for_approval(result):
    # 권한 요청 · 사람 노드로 기다리는 대화는 Inbox 의 Agents waiting for you 가 이미 센다 - 두 번 세지 않는다. run 열쇠 · 도는 대화도 세지 않는다
    assert result["waiting"] == [2, 0, 0, 0]
    assert result["reason"] == "start_approval"


def test_the_reread_signature_names_the_busy_chats_in_a_stable_order(result):
    assert result["signature"] == ["chat:human=Waiting chat:running=Running chat:waiting=Waiting", "", "", "chat:a=Waiting chat:b=Running"]

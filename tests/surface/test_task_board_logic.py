"""Tasks 상세의 Needs you 단추(D590 · D654) - 순수 모듈 `frontend/src/lib/taskBoard.js` 의 `waitingGo` 를 node 로 불러 잰다. 실행 자리의 글(`runnerLine`, D651 3단계)도 같이 잰다.

단추의 이름과 누름은 한 판정에서 나온다. 서버의 `waiting.where`(`backend/task_board.py` 의 `_waiting_detail` - inbox · team · chat · runs)가 말한 자리를 화면이 열 길이
있으면 그 자리이고, 없으면 다음 자리(대화의 기다림은 Inbox, 그다음은 그 run)이며, 어디로도 못 가면 단추가 없다. Nabla 의 Chat 화면은 걷었으므로(D654) Tasks 탭은 대화를
여는 길을 주지 않는다 - 대화에서 난 기다림(봇 대화의 권한 요청 · 사람 노드의 물음)은 그 결정이 서는 Inbox 의 Agents waiting for you 로 간다. 옛 판은 이름(`Open chat`)과
누름(없는 `onOpenChat`)을 따로 지어 누를 수 없는 단추가 그려졌다. 화면 연결은 Playwright `tasks-tab.spec.js` 가 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "taskBoard.js"

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const t = await import(pathToFileURL(process.argv[2]).href)
const doc = (where, links = {}) => ({ waiting: { where, summary: 'An agent asks for permission to go on' }, links })
const all = { inbox: true, team: true, chat: true, run: true }
const tasksTab = { inbox: () => {}, team: () => {}, chat: null, run: () => {} }   // tabs/Tasks.jsx 가 주는 길 - 대화를 여는 길은 없다(D654)
const links = { chat_id: 'chat-bot1', run_id: 'r_botturn', team_id: 'review-crew' }
const out = {}
out.chat = {
  tasksTab: t.waitingGo(doc('chat', links), tasksTab),
  withChat: t.waitingGo(doc('chat', links), all),
  noInbox: t.waitingGo(doc('chat', links), { run: true }),
  nothing: t.waitingGo(doc('chat', links), {}),
  noChatId: t.waitingGo(doc('chat', { run_id: 'r1' }), all),
}
out.inbox = [t.waitingGo(doc('inbox', links), tasksTab), t.waitingGo(doc('inbox', { run_id: 'r1' }), { run: true }), t.waitingGo(doc('inbox'), {})]
out.team = [t.waitingGo(doc('team', links), tasksTab), t.waitingGo(doc('team', { run_id: 'r2' }), tasksTab), t.waitingGo(doc('team', {}), tasksTab)]
out.runs = [t.waitingGo(doc('runs', { run_id: 'r3' }), tasksTab), t.waitingGo(doc('runs', {}), tasksTab)]
// 엔진 스레드에서 도는 위임 Task 의 기다림(D651 3단계) - 승인은 Inbox 의 엔진 줄에서 답한다. 이을 Nabla run 이 없다
out.engine = [t.waitingGo(doc('engine', { thread_id: 'th-1' }), tasksTab), t.waitingGo(doc('engine', { thread_id: 'th-1' }), {})]
out.runner = [t.runnerLine({ kind: 'engine', reason: null }), t.runnerLine({ kind: 'nabla', reason: 'The chat engine is not set up on this computer.' }),
              t.runnerLine({ kind: 'nabla' }), t.runnerLine(null), t.runnerLine({ kind: 'cloud' })]
out.odd = [t.waitingGo(null, all), t.waitingGo({}, all), t.waitingGo(doc('elsewhere', links), all), t.waitingGo({ waiting: 'chat', links }, all),
           t.waitingGo(doc('chat', { chat_id: '  ', run_id: 7 }), { chat: true, run: true })]
const crew = { kind: 'team', id: 'review-crew', name: 'Review crew' }
const rows = [{ assignee: crew }, { assignee: crew, links: { team_id: 'review-crew' }, executor: { agents: [{ id: 'codex' }] } },
              { assignee: { kind: 'team', id: 'swarm_adhoc' }, links: { team_id: null }, executor: { agents: [{ id: 'codex' }, null, { id: 'claude' }] } },
              { assignee: { kind: 'team', id: 'swarm_adhoc' }, links: { team_id: null }, executor: null }, { assignee: { kind: 'agent', id: 'codex' }, links: { team_id: null } }]
out.faces = rows.map(t.faceInput)
out.saved = rows.map(t.bySavedTeam)
const acme = { scope: { kind: 'workspace', org: { name: 'Acme' } }, project: { name: 'shop' } }
out.where = [t.whereLine(acme), t.whereLine(acme, true), t.whereLine({ project: null }), t.whereLine({}, true)]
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
    runner = tmp_path_factory.mktemp("task-board") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def go(label: str, open_: str, *args: str) -> dict:
    return {"label": label, "open": open_, "args": list(args)}


def test_a_chat_wait_goes_to_the_inbox_when_the_tasks_tab_cannot_open_the_chat(result):
    chat = result["chat"]
    assert chat["tasksTab"] == go("Open in Inbox", "inbox")                    # Tasks 탭(D654) - 누를 수 없는 `Open chat` 이 아니다
    assert chat["withChat"] == go("Open chat", "chat", "chat-bot1")            # 대화를 여는 길이 생기면 그 대화다
    assert chat["noInbox"] == go("Open in Runs", "run", "r_botturn")
    assert chat["nothing"] is None                                              # 어디로도 못 가면 단추가 없다
    assert chat["noChatId"] == go("Open in Inbox", "inbox")


def test_the_other_places_keep_their_button_and_fall_back_to_the_run(result):
    assert result["inbox"] == [go("Open in Inbox", "inbox"), go("Open in Runs", "run", "r1"), None]
    # 팀 id 가 없으면 이름도 누름도 Runs 다(옛 판은 `Review in team` 라 적고 Runs 를 열었다)
    assert result["team"] == [go("Review in team", "team", "review-crew"), go("Open in Runs", "run", "r2"), None]
    assert result["runs"] == [go("Open in Runs", "run", "r3"), None]


def test_a_wrong_shape_draws_no_button(result):
    assert result["odd"] == [None, None, None, None, None]


def test_a_row_takes_its_face_from_the_saved_team_or_from_who_did_the_work(result):
    """스웜과 에이전트 하나짜리 Routine 은 저장한 팀이 없다(서버가 `links.team_id` 를 비운다) - 실제로 일한 에이전트들이 얼굴이다. `links` 가 없는 옛 줄은 팀으로 본다."""
    assert result["faces"] == [{"structure": "review-crew"}, {"structure": "review-crew"}, {"crew": ["codex", "claude"]}, {"crew": []}, {"agent": "codex"}]
    assert result["saved"] == [True, True, False, False, False]
    assert result["where"] == ["shop", "Acme · shop", "", "Personal"]


def test_an_engine_wait_goes_to_the_inbox_rows_of_the_chat_engine(result):
    """엔진 스레드에서 도는 위임 Task 의 기다림(D651 3단계 - 서버의 `waiting.where: engine`)은 Inbox 의 Agents waiting for you(엔진 줄)에서 답한다."""
    assert result["engine"] == [go("Open in Inbox", "inbox"), None]


def test_the_runner_line_says_where_a_task_runs_and_why(result):
    engine, refused, plain, missing, odd = result["runner"]
    assert engine == {"kind": "engine", "label": "Runs in Chat", "reason": "The chat engine runs this agent. You can watch the work and join in from Chat."}
    assert refused == {"kind": "nabla", "label": "Runs in Nabla", "reason": "The chat engine is not set up on this computer."}
    assert plain == {"kind": "nabla", "label": "Runs in Nabla", "reason": "Nabla runs this agent on its own runner."}
    assert missing is None and odd is None                                     # 팀 · 옛 응답 · 모르는 낱말은 줄이 없다


# Organization 이 빈 까닭(`organizationBlank`) - 서버의 `facets.scopes.reason` 마다 제목과 다음 행동
BLANK = r"""
import { pathToFileURL } from 'node:url'
const t = await import(pathToFileURL(process.argv[2]).href)
const blank = (scopes) => t.organizationBlank({ scopes })
process.stdout.write(JSON.stringify([
  blank({ enabled: false, reason: 'pro_required', organizations: [] }),
  blank({ enabled: true, reason: 'unreadable', organizations: [] }),
  blank({ enabled: true, reason: null, organizations: [] }),
  blank({ enabled: true, reason: null, organizations: [{ id: 'org_1', name: 'Acme' }] }),
]))
"""


def test_an_empty_organization_scope_says_what_closed_it(tmp_path):
    """Free 도 조직을 쓴다(D702) - 닫힌 것은 활성 멤버가 한 자리를 넘은 때다. 멤버 수나 조직 파일을 읽지 못한 것은 Pro 를 권하지 않고 다시 읽게 한다."""
    runner = tmp_path / "blank.mjs"
    runner.write_text(BLANK, encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout) == [
        {"title": "Organizations with more than one member need Nabla Pro", "next": "upgrade"},
        {"title": "Organizations can't be read", "next": "retry"},
        {"title": "No organization yet", "next": "workspace"},
        None,
    ]


# 맡긴 쪽 한 줄(`requesterLine`) - 줄 · 카드 · 상세의 `Requested` 가 같은 판정을 쓴다
REQUESTER = r"""
import { pathToFileURL } from 'node:url'
const t = await import(pathToFileURL(process.argv[2]).href)
const engine = { kind: 'engine', id: 'chat-engine', name: 'Claude', agent: 'basic:claudeAgent', agent_name: 'Claude', thread_title: 'Fix the login redirect' }
const rows = [
  { requester: engine },
  { requester: { ...engine, thread_title: null } },
  { requester: { ...engine, agent_name: null, name: 'claudeAgent' } },
  { requester: { kind: 'connection', id: 'chat-engine', name: 'Chat engine', service: 'other' } },
  { requester: { kind: 'you', name: 'You' } },
  { requester: { kind: 'you', name: 'CLI' } },
  { requester: { kind: 'owner', name: 'Owner' } },
  { requester: { kind: 'routine', name: 'Routine' } },
  {},
]
process.stdout.write(JSON.stringify(rows.map((row) => t.requesterLine(row))))
"""


def test_an_engine_run_request_names_the_engine_agent_and_its_thread_like_the_inbox_card(tmp_path):
    """채팅 엔진의 실행 요청(D655)은 엔진 연결이 아니라 요청한 엔진 에이전트와 그 스레드의 제목이다(D657) - Inbox 카드 · 승인 창 · TaskFacts 와 같은 글
    (`inboxCopy.engineSource`)이고 제목이 없으면 `an engine thread` 다. 다른 맡긴 쪽의 줄은 그대로다."""
    runner = tmp_path / "requester.mjs"
    runner.write_text(REQUESTER, encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout) == [
        "From Claude in Chat, in “Fix the login redirect”",
        "From Claude in Chat, in an engine thread",
        "From ClaudeAgent in Chat, in “Fix the login redirect”",
        "From Chat engine", "From you", "From the CLI", "From the owner", "Routine", "From you",
    ]

"""채팅 엔진(D648 · D651 2단계 · D654 · D685 M3)의 화면 판정 - 순수 모듈 셋을 node 로 불러 잰다.

- `frontend/src/features/engine-chat/engineChat.js` - Chat 칸의 상태 여섯(`runtimeView` - 읽는 중 · 시작 중 · 닿지 않음 · 멈춤 · 꺼짐 · 런타임. 구성되지 않은 판과
  상태 길이 없는 옛 서버는 멈춤이다 - 따로 띄우는 준비 안내는 없다), 서버의 까닭(`setupProblems`), 시작 유예(`startupView` - 처음 20초의 닿지 않음은 시작 중이고
  차례마다 다시 묻는다), 관리 모드의 칸(`managedPanel` · `managedStartView`), Chat 에 맡긴 부탁 하나(`openRequestAction` - 로스터 id · 엔진 스레드 id · 보기 둘의
  꼴, 낡은 부탁은 맡기지 않는다 - Nabla Connect 의 PC 열기만은 낡아도 맡긴다), 런타임이 청한 Nabla 자리(`readOpenMessage`)와 만든 프로젝트(`projectCreatedPayload`), Inbox · Tasks 두 줄의 표지(`viewsBadges`).
  Chat 탭은 Nabla 의 React 트리 안의 런타임이다 - 틀 · 창 사이의 글은 없다(그 판정은 걷었다).
- `frontend/src/features/agent-hub/engineAgent.js` - Agent Hub 의 Engine 구역이 읽는 엔진 목록의 줄과 거절 까닭(`refusalOf` - 막는 까닭과 막지 않는 `disabled`),
  막는 까닭이 켜기만 막는가(`switchLocked`), 상세 머리의 `Chat` 이 서는가와 그 대신의 까닭(`chatEntry`), New specialized agent 창의 기반 · 모델 후보, 막는 까닭,
  보낼 본문, 만들기 응답의 id.
- `frontend/src/features/engine-chat/readStore.js` - 엔진 읽기 저장소의 틀. 강제 다시 읽기는 도는 읽기에 올라타지 않고, 늦게 온 옛 답 · 쓰기 앞의 답이 새 값을 덮지 않는다.

화면 연결은 Playwright(`frontend/tests/engine-chat.spec.js` · `frontend/tests/agent-hub-engine.spec.js`)가 잰다. 여기서는 그 스펙이 한 번씩만 지나가는 갈래의
표를 빠짐없이 잰다 - 상태를 읽지 못한 동안 · 꼴이 틀린 답 · 서버 글이 없는 거절 같은 가장자리.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

CHAT = REPO_ROOT / "frontend" / "src" / "features" / "engine-chat" / "engineChat.js"
AGENT = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "engineAgent.js"
STORE = REPO_ROOT / "frontend" / "src" / "features" / "engine-chat" / "readStore.js"
#: 프로젝트의 이름들 - 화면(`chatProjects`)과 서버(`engine_threads.sanitize_project_title`)가 같은 글자로 다듬는지 견준다
PROJECT_NAMES = ["Shop", "  Shop  web ", "가게 홈페이지", "one\ntwo\tthree", "a\u202eb\u0007c", "x" * 90, "🥐" * 81, "y" * 79 + " z", "\u200e", "", "   "]

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const c = await import(pathToFileURL(process.argv[2]).href)
const a = await import(pathToFileURL(process.argv[3]).href)
const { readStore } = await import(pathToFileURL(process.argv[4]).href)
const out = {}

// 읽기 저장소 - 답을 손으로 푸는 가짜 읽기. 읽기마다 `{resolve, reject}` 를 `pending` 에 쌓는다
const tick = () => new Promise((resolve) => setTimeout(resolve, 0))
function fakeStore() {
  const pending = []
  const store = readStore(() => new Promise((resolve, reject) => pending.push({ resolve, reject })))
  let emits = 0
  store.subscribe(() => { emits += 1 })
  return { store, pending, emits: () => emits }
}
const data = (s) => s.store.snapshot().data
out.store = {}
{
  // 저장 뒤의 강제 다시 읽기는 도는 읽기에 올라타지 않는다 - 새 읽기를 떠나고, 늦게 온 옛 답은 새 답을 덮지 않는다
  const s = fakeStore()
  const first = s.store.refresh(true)
  const second = s.store.refresh(true)
  let firstDone = null
  first.then((state) => { firstDone = state })
  out.store.forcedReads = s.pending.length
  s.pending[1]?.resolve('after save')
  await tick()
  s.pending[0].resolve('before save')
  await tick(); await tick()
  out.store.newerWins = data(s)
  out.store.secondState = await second
  out.store.firstSettlesOnTheNewest = firstDone
}
{
  // 앞서 떠난 읽기가 먼저 오면 그 답은 버리고, 앞지른 약속은 마지막 읽기가 정착할 때까지 기다린다
  const s = fakeStore()
  const first = s.store.refresh(true)
  s.store.refresh(true)
  let firstDone = null
  first.then((state) => { firstDone = state })
  s.pending[0].resolve('old')
  await tick(); await tick()
  out.store.oldAnswerFirst = { data: data(s), phase: s.store.snapshot().phase, firstDone }
  s.pending[1].resolve('new')
  await tick(); await tick()
  out.store.afterNew = { data: data(s), firstDone }
}
{
  // 쓰기의 답(`set`)은 그 앞에 떠난 읽기의 답을 버린다
  const s = fakeStore()
  const reading = s.store.refresh(true)
  s.store.set('written')
  s.pending[0].resolve('stale')
  out.store.setWins = { promised: (await reading).data, data: data(s) }
}
{
  // 강제가 아닌 읽기는 도는 읽기에 올라타고, 한 번 읽은 뒤에는 읽지 않는다
  const s = fakeStore()
  const first = s.store.refresh(false)
  const joined = s.store.refresh(false)
  out.store.joined = { same: first === joined, reads: s.pending.length }
  s.pending[0].resolve('once')
  await first
  await s.store.refresh(false)
  out.store.joined.readsAfter = s.pending.length
  out.store.joined.emits = s.emits()
}
{
  // 가장 나중 읽기의 실패가 이긴다 - 늦게 온 옛 성공이 실패를 덮지 않는다
  const s = fakeStore()
  s.store.refresh(true)
  const latest = s.store.refresh(true)
  s.pending[1].reject(Object.assign(new Error('down'), { status: 503 }))
  await latest.catch(() => {})
  s.pending[0].resolve('old')
  await tick(); await tick()
  out.store.latestFailure = { phase: s.store.snapshot().phase, data: data(s), status: s.store.snapshot().error?.status ?? null }
}
{
  // 읽기 함수가 바로 던져도 저장소는 실패로 정착한다
  const store = readStore(() => { throw new Error('sync boom') })
  const state = await store.refresh(true)
  out.store.syncThrow = { phase: state.phase, message: state.error?.message ?? null }
}
{
  // 조용한 다시 읽기(`quiet`) - 답이 올 때까지 앞의 상태와 phase 를 그대로 두고 알리지 않는다(보는 화면이 읽는 중으로 번쩍이지 않는다). 답이 오면 한 번 알린다
  const s = fakeStore()
  const first = s.store.refresh(true)
  s.pending[0].resolve('down')
  await first
  const before = s.emits()
  const quiet = s.store.refresh(true, { quiet: true })
  out.store.quiet = { reads: s.pending.length, during: { ...s.store.snapshot() }, emitsDuring: s.emits() - before }
  s.pending[1].resolve('up')
  out.store.quiet.after = await quiet
  out.store.quiet.emitsAfter = s.emits() - before
  // 조용한 읽기 뒤에 떠난 보통의 강제 읽기가 이긴다 - 늦게 온 조용한 답이 그것을 덮지 않는다
  const late = s.store.refresh(true, { quiet: true })
  const manual = s.store.refresh(true)
  out.store.quiet.manualPhase = s.store.snapshot().phase
  s.pending[3].resolve('manual')
  s.pending[2].resolve('late quiet')
  await late; await manual
  out.store.quiet.newest = data(s)
}
const ready = (status) => ({ phase: 'ready', status, error: null })
const failed = (status) => ({ phase: 'failed', status: null, error: status ? { status } : new Error('offline') })
const loading = { phase: 'loading', status: null, error: null }

out.configured = [c.isConfigured({ configured: true }), c.isConfigured({ configured: false }), c.isConfigured([]), c.isConfigured(null),
                  c.isConfigured({ configured: 'yes' })]
out.problems = [c.setupProblems({ configured: false, problems: ['  The chat engine connection has no key. Run nabla engine setup.  ', '', 7, null] }),
                c.setupProblems({ configured: false, problems: ['a', 'b', 'c', 'd', 'e', 'f'] }), c.setupProblems({ problems: 'one' }),
                c.setupProblems(null), c.setupProblems([])]
out.projectCreated = [
  c.projectCreatedPayload(' proj_1 ', '/home/me/app'), c.projectCreatedPayload('proj_1', 'C:\\Users\\me\\app'),
  c.projectCreatedPayload('proj_1', '/home/me/app', 'project-add-1'),
  c.projectCreatedPayload('proj_1', '/home/me/app', ' bad '),
  c.projectCreatedPayload('proj_1', ''), c.projectCreatedPayload('proj_1', 'app'), c.projectCreatedPayload('proj_1', '/home/me/app\u0000'),
  c.projectCreatedPayload('proj_1', '/' + 'x'.repeat(4096)), c.projectCreatedPayload('', '/home/me/app'), c.projectCreatedPayload(7, '/home/me/app'),
  c.projectCreatedPayload('x'.repeat(257), '/home/me/app'), c.projectCreatedPayload('proj\n1', '/home/me/app'),
]
out.chatProjects = [
  c.chatProjects([
    { project_id: 'p1', name: 'web-app', clones: [{ path: 'C:\\src\\web-app' }, { path: 'web-app' }, { path: '/copies/web-app' }] },
    { project_id: 'p2', name: 'elsewhere', clones: [] }, { project_id: 'p3', name: ' \u202e ', clones: [{ path: '/src/x' }] },
    { project_id: '', name: 'no id', clones: [{ path: '/src/x' }] }, null, 7,
  ]),
  c.chatProjects([]), c.chatProjects(null), c.chatProjects({ projects: [] }),
]
out.projectNames = JSON.parse(process.argv[5]).map((name) => c.chatProjects([{ project_id: 'p', name, clones: [{ path: '/src/x' }] }])[0]?.name ?? null)
out.openWithRequestId = [
  c.readOpenMessage({ type: 'nabla:open', place: 'workspace', action: 'create-project', source: 'local', requestId: 'project-add-1' }, ['chat']),
  c.readOpenMessage({ type: 'nabla:open', place: 'workspace', action: 'create-project', source: 'local', requestId: ' bad ' }, ['chat']),
  c.readOpenMessage({ type: 'nabla:open', place: 'workspace', requestId: 'project-add-1' }, ['chat']),
  c.readOpenMessage({ type: 'nabla:open', place: 'settings', section: 'chat', requestId: 'project-add-1' }, ['chat']),
]
out.openRoutine = [{}, { routineId: 'morning-check' }, { routineId: '../x' }, { routineId: 'a'.repeat(65) }, { runId: 'morning-check' }]
  .map((fields) => c.readOpenMessage({ type: 'nabla:open', place: 'routines', ...fields }, ['chat']))
out.unreachable = [c.unreachableError({ status: 502 }), c.unreachableError({ status: 503, code: 'engine_unreachable' }),
                   c.unreachableError({ status: 504 }), c.unreachableError({ status: 502, code: 'engine_refused' }),
                   c.unreachableError({ status: 502, code: 'engine_bad_answer' }), c.unreachableError({ status: 500 }), c.unreachableError(null)]
const ok = ready({ configured: true, reachable: true })
const up = { phase: 'ready' }
out.view = {
  reading: [c.runtimeView(null, null), c.runtimeView(loading, null), c.runtimeView({ phase: 'idle' }, null)],
  statusFailed: [c.runtimeView(failed(500), null), c.runtimeView(failed(null), null)],
  notConfigured: [c.runtimeView(ready({ configured: false }), null), c.runtimeView(ready([]), null), c.runtimeView(ready(null), null),
                  c.runtimeView(ready({ configured: 'yes' }), up)],
  missingRoute: c.runtimeView(failed(404), null),
  unreachable: [c.runtimeView(ready({ configured: true, reachable: false }), up),
                c.runtimeView(ok, { phase: 'failed', error: { status: 502 } }), c.runtimeView(ok, { phase: 'failed', error: { status: 503 } }),
                c.runtimeView(ok, { phase: 'failed', error: { status: 504 } }), c.runtimeView(failed(503), null)],
  runtimeFailed: [c.runtimeView(ok, { phase: 'failed', error: { status: 500 } }), c.runtimeView(ok, { phase: 'failed', error: { status: 403 } }),
                  c.runtimeView(ok, { phase: 'failed', error: new Error('offline') }),
                  c.runtimeView(ok, { phase: 'failed', error: { status: 502, code: 'engine_refused' } })],
  runtimeLoading: [c.runtimeView(ok, null), c.runtimeView(ok, { phase: 'loading' }), c.runtimeView(ok, { phase: 'idle' })],
  ready: [c.runtimeView(ok, up), c.runtimeView(ready({ configured: true }), up)],
}

// 관리 모드(D659) - 데스크톱 앱의 백엔드가 감독하는 엔진. 상태의 `managed` 칸이 감독의 상태다(그 밖의 판은 null)
const m0 = 2_000_000
const LOG = 'C:\\Users\\someone\\AppData\\Local\\Nabla Test\\data\\logs\\engine.log'
const managed = (state, extra = {}, top = {}) => ({
  configured: state !== 'refused', webOrigin: state === 'running' ? 'http://127.0.0.1:47222' : null, serverOrigin: null,
  reachable: state === 'running', version: null, problems: [],
  managed: { state, code: null, message: null, hint: null, version: '0.1.9-nabla.test', log: LOG, ...extra }, ...top,
})
out.managed = {
  of: [c.managedOf(managed('starting'))?.state ?? null, c.managedOf({ configured: true, managed: null }), c.managedOf({ managed: 'running' }),
       c.managedOf({ managed: [] }), c.managedOf(null), c.managedOf([])],
  view: {
    starting: c.runtimeView(ready(managed('starting')), null),
    failed: c.runtimeView(ready(managed('failed', { code: 'not_ready' })), null),
    refused: c.runtimeView(ready(managed('refused', { code: 'engine_disabled' })), null),
    runningWithProblems: c.runtimeView(ready(managed('running', {}, { configured: false, problems: ['The embed secret file is missing. Run nabla engine setup.'] })), null),
    runningUnreachable: c.runtimeView(ready(managed('running', {}, { reachable: false })), null),
    runningLoading: c.runtimeView(ready(managed('running')), null),
    runningReady: c.runtimeView(ready(managed('running')), up),
    stopped: c.runtimeView(ready(managed('stopped')), null),
    unknownState: c.runtimeView(ready(managed('rebooting')), null),
    noState: c.runtimeView(ready({ configured: true, reachable: false, managed: {} }), null),
    notManagedNotConfigured: c.runtimeView(ready({ configured: false, managed: null }), null),
    readFailed: c.runtimeView(failed(500), null),
  },
  panel: {
    failedNotReady: c.managedPanel(managed('failed', { code: 'not_ready', message: 'The chat engine stopped while starting (exit code 1)', hint: `See ${LOG}` })),
    failedReinstall: c.managedPanel(managed('failed', { code: 'node_version', message: 'The chat engine needs Node 26.13.1, but node.exe is not runnable',
                                                        hint: 'Reinstall Nabla.' })),
    failedBare: c.managedPanel(managed('failed', { code: 'supervisor', message: '  ', hint: null, log: null })),
    disabled: c.managedPanel(managed('refused', { code: 'engine_disabled', message: 'The chat engine connection is turned off in Nabla',
                                                  hint: 'To turn it back on, run nabla engine setup yourself' })),
    revokedKey: c.managedPanel(managed('refused', { code: 'engine_key_revoked',
                                                    message: 'The chat engine connection has no key in Nabla. Its key was revoked or never issued',
                                                    hint: 'To issue a new key, run nabla engine setup yourself' })),
    homeInUse: c.managedPanel(managed('refused', { code: 'home_in_use',
                                                   message: "Another chat engine uses this app's chat engine folder, so Nabla did not start a second one",
                                                   hint: 'Quit the other program that uses it, then restart Nabla.' })),
    revokedConnection: c.managedPanel(managed('refused', { code: 'conflict',
                                                           message: 'The connection chat-engine was revoked, and Nabla does not reuse a revoked connection id',
                                                           hint: 'Remove inbox/connections/chat-engine.json, then run nabla engine setup again' })),
    refusedBare: c.managedPanel(managed('refused', { code: 'something_new' })),
    runningWithProblems: c.managedPanel(managed('running', {}, { configured: false, problems: [
      'The chat engine connection cannot use the chat engine routes. Run nabla engine setup.', 'The embed secret file is missing. Run nabla engine setup.'] })),
    runningProblemsAllCommands: c.managedPanel(managed('running', {}, { configured: false, problems: ['Run nabla engine setup.'] })),
    none: [c.managedPanel(managed('running')), c.managedPanel(managed('starting')), c.managedPanel({ configured: false, problems: ['x'], managed: null }),
           c.managedPanel(null)],
  },
  commands: [c.withoutCommands('The chat engine key file is missing or out of date. Run nabla engine setup.'),
             c.withoutCommands('To turn it back on, run nabla engine setup yourself'),
             c.withoutCommands('Start it with scripts/windows/serve-engine-dev.ps1. Then press Retry.'),
             c.withoutCommands('Quit the other program that uses it, then restart Nabla.'),
             c.withoutCommands('  Reinstall Nabla.  '), c.withoutCommands(''), c.withoutCommands(null), c.withoutCommands(7)],
  steps: ['Reinstall Nabla.', 'Quit the other program that uses it, then restart Nabla.', 'Rebuild the chat runtime in runtime/, then restart Nabla.',
          'Set NABLA_ENGINE_AUTOSTART=0, then restart Nabla.', null].map(c.plainStep),
  reopenCodes: c.REOPEN_CODES,
  // 시작 중 - 창이 열린 때(`since`)부터 60초 동안 0.1 · 0.15 · 0.2 · 0.25 · 0.35초 뒤, 그다음 0.5초마다 다시 읽고, 그 뒤는 닿지 않음이다
  start: {
    first: c.managedStartView('starting', { since: m0, now: m0 + 100 }),
    steps: [0, 1, 2, 3, 4, 5, 40].map((polls) => c.managedStartView('starting', { since: m0, now: m0 + 100, polls }).pollIn),
    late: c.managedStartView('starting', { since: m0, now: m0 + 59_700, polls: 31 }),
    over: c.managedStartView('starting', { since: m0, now: m0 + 60_000 }),
    others: ['ready', 'off', 'failed', 'unreachable', 'loading'].map((view) => c.managedStartView(view, { since: m0, now: m0 + 100 })),
    constants: { poll: c.MANAGED_POLL_MS, steps: c.MANAGED_POLL_STEPS_MS, window: c.MANAGED_START_MS },
  },
  // 60초 뒤의 닿지 않음은 상태가 닿지 않는다고 말하는 동안 조용히 다시 묻는다(시작 중인 엔진이 늦게 떠도 이어진다)
  recheckAfterWindow: c.quietRecheck('unreachable', ready(managed('starting'))),
}

const row = (agentId, extra = {}) => ({ agentId, name: agentId, enabled: false, delegatable: false, refusal: null, ...extra })
const list = [row('reviewer'), row('isolated', { refusal: { code: 'isolated_harness', message: 'Runs isolated here' } }), 'junk', null]
out.rowOf = [a.engineRowOf(list, 'reviewer')?.agentId ?? null, a.engineRowOf(list, 'missing'), a.engineRowOf(null, 'reviewer'), a.engineRowOf({}, 'reviewer')]
out.refusal = {
  none: a.refusalOf(row('x')),
  isolated: a.refusalOf(row('x', { refusal: { code: 'isolated_harness', message: '  Runs isolated here  ' } })),
  isolatedNoText: a.refusalOf(row('x', { refusal: { code: 'isolated_harness' } })),
  fromEligibility: a.refusalOf(row('x', { refusal: { code: 'unsupported_base' }, eligibility: [{ message: 'Base is not Claude Code' }] })),
  unknownCode: a.refusalOf(row('x', { refusal: { code: 'something_new' } })),
  disabledOff: a.refusalOf(row('x', { refusal: { code: 'disabled', message: 'Turned off' } })),
  disabledOn: a.refusalOf(row('x', { enabled: true, refusal: { code: 'disabled', message: 'Turned off' } })),
  notObject: a.refusalOf(row('x', { refusal: 'nope' })),
  // 서버의 `eligibility.eligible` 이 있으면 그것이 막음을 정한다(켜기로 풀리지 않는가) - 코드보다 먼저다
  serverIsolated: a.refusalOf(row('x', { refusal: { code: 'isolated_harness', message: 'Isolated' },
                                         eligibility: { eligible: false, inChat: false, reasons: ['Isolated'], notes: [] } })),
  serverEligible: a.refusalOf(row('x', { refusal: { code: 'model_unavailable', message: 'Model gone' }, eligibility: { eligible: true } })),
  serverNotEligible: a.refusalOf(row('x', { refusal: { code: 'disabled', message: 'Off' }, eligibility: { eligible: false } })),
}
// 시작 유예 - 칸이 선 뒤 20초 동안의 닿지 않음은 시작 중이고 1 · 2 · 3 · 5 · 8초 뒤에 다시 묻는다(남은 유예를 넘지 않는다)
const t0 = 1_000_000
out.startup = {
  first: c.startupView('unreachable', { startedAt: t0, now: t0 + 50, tries: 0 }),
  steps: [0, 1, 2, 3, 4, 5, 9].map((tries) => c.startupView('unreachable', { startedAt: t0, now: t0 + 100, tries }).retryIn),
  nearEnd: c.startupView('unreachable', { startedAt: t0, now: t0 + 19_400, tries: 4 }),
  afterGrace: c.startupView('unreachable', { startedAt: t0, now: t0 + 20_000, tries: 5 }),
  rereading: [c.startupView('loading', { startedAt: t0, now: t0 + 3000, tries: 2 }), c.startupView('loading', { startedAt: t0, now: t0 + 30_000, tries: 6 })],
  firstRead: c.startupView('loading', { startedAt: t0, now: t0 + 10, tries: 0 }),
  manual: [c.startupView('unreachable', { startedAt: t0, now: t0 + 50, tries: 0, manual: true }),
           c.startupView('loading', { startedAt: t0, now: t0 + 50, tries: 3, manual: true })],
  others: ['ready', 'off', 'failed'].map((view) => c.startupView(view, { startedAt: t0, now: t0 + 50, tries: 1 }).view),
  constants: { grace: c.STARTUP_GRACE_MS, steps: c.STARTUP_RETRY_MS, ttl: c.OPEN_AGENT_TTL_MS, recheck: c.RECHECK_MS },
}
// 유예 밖의 닿지 않음 - 상태를 읽지 못했거나 상태가 닿지 않는다고 말하는 동안만 조용히 다시 묻는다
{
  const down = { phase: 'ready', status: { configured: true, reachable: false }, error: null }
  const up = { phase: 'ready', status: { configured: true, reachable: true }, error: null }
  out.recheck = {
    statusDown: c.quietRecheck('unreachable', down),
    statusFailed: c.quietRecheck('unreachable', failed(503)),                       // 서버가 다시 뜨는 동안의 503
    embedDown: c.quietRecheck('unreachable', up),                                   // 주소 청의 503 으로 선 닿지 않음 - 상태는 닿는다고 말한다
    starting: c.quietRecheck('starting', down),                                     // 유예 안은 `startupView` 의 차례가 다시 묻는다
    others: ['loading', 'ready', 'off', 'failed'].map((view) => c.quietRecheck(view, down)),
    notRead: [c.quietRecheck('unreachable', { phase: 'loading', status: { configured: true, reachable: false } }), c.quietRecheck('unreachable', null),
              c.quietRecheck('unreachable', { phase: 'ready', status: { configured: false, reachable: false } })],
  }
}
// Agent Hub 의 Chat 이 맡긴 에이전트 - 로스터 id 꼴만, 낡은 부탁은 맡기지 않는다
out.openAgent = [
  c.openRequestAction({ agentId: 'code_reviewer', at: t0 }, t0 + 5000),
  c.openRequestAction({ agentId: 'code_reviewer', at: t0 }, t0 + c.OPEN_AGENT_TTL_MS + 1),
  c.openRequestAction({ agentId: 'Bad Id', at: t0 }, t0),
  c.openRequestAction({ agentId: 'x'.repeat(33), at: t0 }, t0),
  c.openRequestAction({ agentId: 'del' }, t0),
  c.openRequestAction({ agentId: 'del', at: t0 + c.OPEN_AGENT_TTL_MS * 2 }, t0),
  c.openRequestAction(null, t0),
  c.openRequestAction('code_reviewer', t0),
]
// 팀 상세의 Chat 이 맡긴 팀의 줄 - `squad--<토큰>` 꼴만(서버의 `TEAM_AGENT_RE`)
out.openTeam = [
  c.openRequestAction({ agentId: 'squad--Review-team', at: t0 }, t0),
  c.openRequestAction({ agentId: 'squad--' + 'x'.repeat(48), at: t0 }, t0),
  c.openRequestAction({ agentId: 'squad--' + 'x'.repeat(49), at: t0 }, t0),
  c.openRequestAction({ agentId: 'squad--a.b', at: t0 }, t0),
  c.openRequestAction({ agentId: 'Squad--team', at: t0 }, t0),
]
// 팀 상세의 Chat - 엔진이 구성된 판에만 서고, 그 팀의 줄이 Chat 에 있을 때만 열린다
{
  const ready = { phase: 'ready', status: { configured: true, reachable: true } }
  const teamRow = (extra = {}) => ({ agentId: 'squad--team', kind: 'team', teamId: 'team', enabled: true, refusal: null, ...extra })
  const listOf = (agents, phase = 'ready') => ({ phase, agents })
  out.teamChat = {
    open: c.teamChatEntry(ready, listOf([teamRow({ eligibility: { inChat: true } })]), 'team'),
    oldRow: c.teamChatEntry(ready, listOf([teamRow()]), 'team'),
    off: c.teamChatEntry(ready, listOf([teamRow({ enabled: false, refusal: { code: 'disabled', message: 'Turn on Use in chat for this team to chat with it.' },
                                                   eligibility: { inChat: false } })]), 'team'),
    refusedNoText: c.teamChatEntry(ready, listOf([teamRow({ refusal: { code: 'no_lead' }, eligibility: { inChat: false } })]), 'team'),
    otherTeam: c.teamChatEntry(ready, listOf([teamRow()]), 'other'),
    agentNotTeam: c.teamChatEntry(ready, listOf([{ agentId: 'team', teamId: 'team', enabled: true, refusal: null }]), 'team'),
    badId: c.teamChatEntry(ready, listOf([teamRow({ agentId: 'squad--a.b' })]), 'team'),
    listLoading: c.teamChatEntry(ready, listOf([], 'loading'), 'team'),
    listFailed: c.teamChatEntry(ready, listOf([], 'failed'), 'team'),
    notConfigured: c.teamChatEntry({ phase: 'ready', status: { configured: false } }, listOf([teamRow()]), 'team'),
    statusLoading: c.teamChatEntry({ phase: 'loading', status: null }, listOf([teamRow()]), 'team'),
    nothing: c.teamChatEntry(null, null, 'team'),
  }
}
// Tasks · Inbox 의 Open in Chat 이 맡긴 엔진 스레드(D651 3단계) - 엔진 스레드 id 꼴만(서버의 `_THREAD_RE`), 낡은 부탁은 맡기지 않는다
const uuid = '0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90'
out.openThread = [
  c.openRequestAction({ kind: 'thread', threadId: uuid, at: t0 }, t0 + 5000),
  c.openRequestAction({ kind: 'thread', threadId: 'thread:abc.1_2%3A', at: t0 }, t0),
  c.openRequestAction({ kind: 'thread', threadId: uuid, at: t0 }, t0 + c.OPEN_AGENT_TTL_MS + 1),
  c.openRequestAction({ kind: 'thread', threadId: uuid, at: t0 + c.OPEN_AGENT_TTL_MS * 2 }, t0),
  c.openRequestAction({ kind: 'thread', threadId: uuid }, t0),
  c.openRequestAction({ kind: 'thread', threadId: '-starts-with-a-dash', at: t0 }, t0),
  c.openRequestAction({ kind: 'thread', threadId: 'has space', at: t0 }, t0),
  c.openRequestAction({ kind: 'thread', threadId: 'a/b', at: t0 }, t0),
  c.openRequestAction({ kind: 'thread', threadId: 'x'.repeat(154), at: t0 }, t0),
  c.openRequestAction({ kind: 'thread', threadId: 7, at: t0 }, t0),
  c.openRequestAction(uuid, t0),
  c.openRequestAction(null, t0),
]
out.threadIds = [c.isThreadId(uuid), c.isThreadId('x'.repeat(153)), c.isThreadId('x'.repeat(154)), c.isThreadId(''), c.isThreadId(null), c.isThreadId(' a')]
// 걸린 부탁 하나 → 런타임에 맡길 일. 스레드 부탁은 스레드, 그 밖(옛 꼴 `{agentId}` 포함)은 에이전트다
out.openRequest = [
  c.openRequestAction({ kind: 'thread', threadId: uuid, at: t0 }, t0),
  c.openRequestAction({ kind: 'agent', agentId: 'code_reviewer', at: t0 }, t0),
  c.openRequestAction({ agentId: 'code_reviewer', at: t0 }, t0),
  c.openRequestAction({ kind: 'thread', agentId: 'code_reviewer', at: t0 }, t0),
  c.openRequestAction({ kind: 'agent', threadId: uuid, at: t0 }, t0),
  c.openRequestAction(null, t0),
]
// 다른 컴퓨터에 만든 에이전트(D886) - 그 컴퓨터를 모르면 맡기지 않는다. 같은 id 의 에이전트를 이 PC 에서 열지 않는다
out.openAgentThere = ['env_desk_002', undefined, '', ' env_desk_002', null, 7].map((environmentId) =>
  c.openRequestAction({ kind: 'agent', agentId: 'code_reviewer', environmentId, at: t0 }, t0))
// Nabla Connect 의 Open in Chat 이 맡긴 PC(D684) - 환경 id 꼴만, 낡아도 맡긴다(버리면 Chat 이 이 PC 에 남는다), 이름은 다듬은 꼴일 때만 싣는다
const nul = String.fromCharCode(0)
const tab = String.fromCharCode(9)
const env = (extra) => ({ kind: 'environment', environmentId: 'env_desk_002', at: t0, ...extra })
out.openEnvironment = [
  c.openRequestAction(env({ label: '  Home Desktop ' }), t0 + 5000),
  c.openRequestAction(env({ label: '' }), t0 + c.OPEN_AGENT_TTL_MS * 10),
  c.openRequestAction(env({ label: 'x'.repeat(201) }), t0),
  c.openRequestAction(env({ label: 'Home' + tab + 'Desktop' }), t0),
  c.openRequestAction(env({ label: 7 }), t0),
  c.openRequestAction(env({ at: undefined }), t0),
  c.openRequestAction(env({ environmentId: ' env_desk_002' }), t0),
  c.openRequestAction(env({ environmentId: 'env' + nul }), t0),
  c.openRequestAction(env({ environmentId: '' }), t0),
  c.openRequestAction(env({ environmentId: 'x'.repeat(257) }), t0),
  c.openRequestAction(env({ environmentId: 7 }), t0),
  c.openRequestAction({ kind: 'environment', agentId: 'code_reviewer', at: t0 }, t0),
]
// 그 PC 의 대화 하나(D885) - 스레드 id 꼴만 싣고, 꼴이 아니면 그 PC 만 연다. 열 PC 를 모르면 대화도 싣지 않는다
out.openThreadThere = [
  c.openRequestAction(env({ label: 'Home Desktop', threadId: uuid }), t0 + c.OPEN_AGENT_TTL_MS * 10),
  c.openRequestAction(env({ threadId: 'has space' }), t0),
  c.openRequestAction(env({ threadId: 7 }), t0),
  c.openRequestAction(env({ environmentId: '', threadId: uuid }), t0),
]
out.environmentIds = ['env_desk_002', 'x'.repeat(256), 'x'.repeat(257), '', null, ' a', 'a' + nul].map((v) => c.isEnvironmentId(v))
// Inbox · Tasks 의 런타임 보기(D660 4) - 셸이 놓는 두 줄의 표지, 보기 부탁
out.views = {
  messages: [c.viewsBadges({ inbox: 3, live: true }), c.viewsBadges({ inbox: 0, live: false }), c.viewsBadges({ inbox: 12000, live: 'yes' }),
             c.viewsBadges({ inbox: -4, live: 1 }), c.viewsBadges({ inbox: 2.7 }), c.viewsBadges({ inbox: NaN }), c.viewsBadges({ inbox: '7' }),
             c.viewsBadges(), c.viewsBadges({ inbox: 0, unread: true }), c.viewsBadges({ inbox: 2, unread: 'yes' }), c.viewsBadges({ unread: 1 })],
  counts: [9999, 10000, Infinity, -Infinity, null, undefined, '12', 0.5, 99, 100].map((n) => c.viewCount(n)),
  max: c.MAX_VIEW_COUNT,
  names: c.CHAT_VIEWS,
  isView: ['inbox', 'tasks', 'chat', 'Inbox', null, undefined].map((v) => c.isChatView(v)),
  openView: [c.openRequestAction({ kind: 'view', view: 'inbox', at: t0 }, t0 + 10), c.openRequestAction({ kind: 'view', view: 'tasks', at: t0 }, t0),
             c.openRequestAction({ kind: 'view', view: 'chat', at: t0 }, t0),
             c.openRequestAction({ kind: 'view', view: 'inbox', at: t0 }, t0 + c.OPEN_AGENT_TTL_MS + 1),
             c.openRequestAction({ kind: 'view', view: 'inbox', at: t0 + c.OPEN_AGENT_TTL_MS * 2 }, t0),
             c.openRequestAction({ kind: 'view', view: 'inbox' }, t0), c.openRequestAction(null, t0), c.openRequestAction('inbox', t0)],
  request: [c.openRequestAction({ kind: 'view', view: 'tasks', at: t0 }, t0), c.openRequestAction({ kind: 'view', view: 'nope', at: t0 }, t0),
            c.openRequestAction({ kind: 'view', agentId: 'code_reviewer', at: t0 }, t0)],
  // 구성된 엔진의 칸이 뜨는 중인가 - 그 사이의 입구는 청을 걸어 둔다
  booting: [['starting', {}], ['loading', { configured: true }], ['loading', {}], ['ready', { configured: true }], ['unreachable', { configured: true }],
            ['failed', { configured: true }], ['off', { configured: true }]]
    .map(([view, facts]) => c.bootingView(view, facts)),
}
// 에이전트 상세의 Chat - 엔진이 지금 돌리는 에이전트만 단추이고, 아니면 짧은 까닭이다
const st = (status, phase = 'ready') => ({ phase, status })
const ls = (agents, phase = 'ready') => ({ phase, agents })
const inChat = row('code_reviewer', { enabled: true, eligibility: { eligible: true, inChat: true, reasons: [], notes: [] } })
const off = row('code_reviewer', { enabled: false, refusal: { code: 'disabled', message: 'Turn on Use in chat for Code reviewer to use it in chat.' },
                                   eligibility: { eligible: true, inChat: false, reasons: ['Turn on Use in chat for Code reviewer to use it in chat.'], notes: [] } })
const isolated = row('code_reviewer', { enabled: true, refusal: { code: 'isolated_harness', message: 'Runs isolated here' },
                                        eligibility: { eligible: false, inChat: false, reasons: ['Runs isolated here'], notes: [] } })
const rosterOff = row('code_reviewer', { enabled: true, refusal: { code: 'disabled', message: 'This agent is turned off' },
                                         eligibility: { eligible: true, inChat: false, reasons: ['This agent is turned off'], notes: [] } })
const configured = st({ configured: true, reachable: true })
out.chat = {
  inChat: a.chatEntry(configured, ls([inChat]), 'code_reviewer'),
  oldRowNoRefusal: a.chatEntry(configured, ls([row('code_reviewer', { enabled: true })]), 'code_reviewer'),
  oldRowOff: a.chatEntry(configured, ls([row('code_reviewer', { enabled: false })]), 'code_reviewer'),
  useInChatOff: a.chatEntry(configured, ls([off]), 'code_reviewer'),
  isolated: a.chatEntry(configured, ls([isolated]), 'code_reviewer'),
  rosterOff: a.chatEntry(configured, ls([rosterOff]), 'code_reviewer'),
  notListed: a.chatEntry(configured, ls([inChat]), 'claude', { id: 'claude', runtime: 'cli', harness_id: 'claude' }),
  notListedCodex: a.chatEntry(configured, ls([inChat]), 'codex', { id: 'codex', runtime: 'cli', harness_id: 'codex', enabled: true }),
  notListedAntigravity: a.chatEntry(configured, ls([inChat]), 'antigravity', { id: 'antigravity', runtime: 'cli', harness_id: 'antigravity', enabled: true }),
  notListedDeepSeek: a.chatEntry(configured, ls([inChat]), 'deepseek', { id: 'deepseek', runtime: 'cli', harness_id: 'dsh', enabled: true }),
  notListedOpenCode: a.chatEntry(configured, ls([inChat]), 'opencode', { id: 'opencode', runtime: 'cli', harness_id: 'opencode', enabled: true }),
  notListedChatRow: a.chatEntry(configured, ls([inChat]), 'antigravity', { id: 'antigravity', runtime: 'cli', harness_id: 'custom', enabled: false },
                                { agent: { live: true }, engine: { instanceId: 'antigravity' } }),
  notListedStudio: a.chatEntry(configured, ls([inChat]), 'shelf', { id: 'shelf', runtime: 'cli', harness_id: 'opencode', enabled: true, agent_class: 'base', specialized: true }),
  notListedApi: a.chatEntry(configured, ls([inChat]), 'gpt_api', { id: 'gpt_api', runtime: 'api', harness_id: 'openai_compatible' }),
  notListedKimi: a.chatEntry(configured, ls([inChat]), 'kimi', { id: 'kimi', runtime: 'cli', harness_id: 'kimi' }),
  notListedOff: a.chatEntry(configured, ls([inChat]), 'claude', { id: 'claude', runtime: 'cli', harness_id: 'claude', enabled: false }),
  notListedNoRoster: a.chatEntry(configured, ls([inChat]), 'claude'),
  listLoading: a.chatEntry(configured, ls([], 'loading'), 'claude'),
  listFailed: a.chatEntry(configured, ls([], 'failed'), 'code_reviewer'),
  statusLoading: a.chatEntry(st(null, 'loading'), ls([inChat]), 'code_reviewer'),
  notConfigured: a.chatEntry(st({ configured: false }), ls([inChat]), 'code_reviewer'),
  statusFailed: a.chatEntry({ phase: 'failed', status: null, error: { status: 404 } }, ls([inChat]), 'code_reviewer'),
  nothing: a.chatEntry(null, null, 'code_reviewer'),
}
// 막는 까닭이 있어도 켜진 스위치는 끌 수 있다(서버는 끄기를 늘 받는다) - 꺼진 스위치의 켜기만 막는다
const blocking = a.refusalOf(row('x', { enabled: true, refusal: { code: 'isolated_harness', message: 'Isolated' } }))
const notBlocking = a.refusalOf(row('x', { refusal: { code: 'disabled', message: 'Off' } }))
out.locked = { blockingOn: a.switchLocked(blocking, true), blockingOff: a.switchLocked(blocking, false), notBlockingOff: a.switchLocked(notBlocking, false),
               none: a.switchLocked(null, false), oddValue: a.switchLocked(blocking, 'yes') }
out.eligibility = [a.eligibilityLines({ eligibility: 'one' }), a.eligibilityLines({ eligibility: ['a', { message: 'b' }, 3, ''] }),
                   a.eligibilityLines({ eligibility: { reasons: ['c'] } }), a.eligibilityLines({ eligibility: { message: 'd' } }), a.eligibilityLines({})]

const roster = [
  { id: 'deepseek', runtime: 'cli', harness_id: 'dsh', engine: { model_id: 'dsh-acp' } },
  { id: 'agy', runtime: 'cli', harness_id: 'antigravity', engine: { model_id: 'antigravity' } },
  { id: 'claude', runtime: 'cli', harness_id: 'claude', engine: { model_id: 'claude-code' } },
  { id: 'claude-work', runtime: 'cli', harness_id: 'claude', engine: { model_id: 'claude-code' } },
  { id: 'reviewer', runtime: 'cli', harness_id: 'claude', engine: { model_id: 'claude-code' } },
  { id: 'off', runtime: 'cli', harness_id: 'claude', enabled: false },
  { id: 'gone', runtime: 'cli', harness_id: 'claude' },
  { id: 'codex', runtime: 'cli', harness_id: 'codex', engine: { model_id: 'codex' } },
  { id: 'codex-work', runtime: 'cli', harness_id: 'codex', engine: { model_id: 'codex' } },
  { id: 'codex-off', runtime: 'cli', harness_id: 'codex', enabled: false },
  { id: 'kimi', runtime: 'cli', harness_id: 'kimi', engine: { model_id: 'kimi' } },
  { id: 'api', runtime: 'openai_compat', harness_id: 'claude' },
  { id: 'codex-api', runtime: 'openai_compat', harness_id: 'codex' },
  null,
]
out.bases = a.baseAgentChoices(roster, [row('reviewer')], { gone: { installed: false }, claude: { installed: true }, 'codex-work': { installed: false } })
  .map((b) => b.id)
out.basesNoList = a.baseAgentChoices(roster, undefined, undefined).map((b) => b.id)
const models = [{ id: 'claude-code', submodels: ['m-a', 'm-b'] }, { id: 'single', submodels: ['agent-default'] },
                { id: 'codex', submodels: ['gpt-6-luna', 'gpt-6'] }, { id: 'dsh-acp', submodels: ['agent-default', 'd-flash', 'd-pro'] }]
out.models = [a.modelChoicesFor(models, roster.find((b) => b.id === 'claude')).choices, a.modelChoicesFor(models, { engine: { model_id: 'single' } }).choices,
              a.modelChoicesFor(models, { engine: { model_id: 'nothing' } }), a.modelChoicesFor(null, null),
              a.modelChoicesFor(models, roster.find((b) => b && b.id === 'codex')).choices, a.modelChoicesFor(models, roster[0]).choices]
const listed = (facts) => [{ id: 'dsh', name: 'DeepSeek', ...facts }]
out.personOnly = [a.personOnly(listed({ worksIn: 'chat', personOnly: true }), 'dsh'), a.personOnly(listed({ worksIn: 'chat_only', personOnly: false }), 'dsh'),
                  a.personOnly(listed({ personOnly: true }), 'claude'), a.personOnly([], undefined)]
// 목록 응답은 강도를 떼어 보내므로(`submodel_variants`) 엔진의 id 도 강도를 뗀 것이다
const byId = { submodels: ['Nova 9', 'Solo', 'Planner (Nova)', 'Unknown 1'], submodel_variants: { 'Nova 9': ['Nova 9 (High)', 'Nova 9 (Low)'], Solo: ['Solo'], 'Unknown 1': ['Unknown 1 (High)'] },
               submodel_ids: { 'Nova 9 (High)': 'nova-9-high', 'Nova 9 (Low)': 'nova-9-low', Solo: 'solo', 'Planner (Nova)': 'planner-nova' } }
out.chatIds = [byId.submodels.map((name) => a.chatModelId(byId, name)), a.chatModelId(models[0], 'm-a'), a.chatModelId(null, 'm-a')]
out.unsupportedNoText = a.refusalOf(row('x', { refusal: { code: 'unsupported_base' } })).message
const bases = [{ id: 'claude', harness_id: 'claude' }, { id: 'agy', harness_id: 'antigravity' }]
const fields = { name: 'Release notes', description: '', baseAgent: 'claude', model: '', soul: 'You write.', skills: [], ceiling: 'plan', delegatable: false }
const blank = { ...fields, name: '', soul: '' }
out.problem = {
  ok: a.formProblem(fields, bases),
  noName: a.formProblem({ ...fields, name: '   ' }, bases),
  noBase: a.formProblem({ ...fields, baseAgent: 'reviewer' }, bases),
  noPrompt: a.formProblem({ ...fields, soul: ' \n ' }, bases),
  longSoul: a.formProblem({ ...fields, soul: 'x'.repeat(a.SOUL_LIMIT + 1) }, bases),
  soulAtLimit: a.formProblem({ ...fields, soul: 'x'.repeat(a.SOUL_LIMIT) }, bases),
  skills: a.formProblem({ ...fields, skills: ['a.md', 'b.md', 'c.md', 'd.md'] }, bases, 3),
  ceiling: a.formProblem({ ...fields, ceiling: 'ask' }, bases),
  readOnlyOnAntigravity: a.formProblem({ ...fields, baseAgent: 'agy' }, bases),
  asksOnAntigravity: a.formProblem({ ...fields, baseAgent: 'agy', ceiling: 'ask' }, bases),
  localUnpicked: a.formProblem({ ...fields, baseAgent: undefined, localModel: '' }, bases),
  local: a.formProblem({ ...fields, baseAgent: undefined, localModel: 'ollama:qwen3:8b' }, []),
}
out.dirty = [a.formDirty(fields), a.formDirty(blank), a.formDirty({ ...blank, ceiling: 'full' }), a.formDirty({ ...blank, skills: ['a.md'] }),
             a.formDirty({ ...blank, delegatable: true }), a.formDirty({ ...blank, model: 'm-a' }), a.formDirty({ ...blank, soul: 'x' }),
             a.formDirty({ ...blank, picture: { icon: 'star', color: 'violet' } })]
out.body = a.specializedBody({ name: '  Release notes ', description: ' Writes notes ', baseAgent: 'claude', model: '', soul: 'You write.',
                               skills: ['a.md'], ceiling: 'edits', delegatable: 1, picture: { icon: 'star', color: 'violet' } })
out.asksBody = a.specializedBody({ ...fields, baseAgent: 'agy', ceiling: 'ask' })
// 상한의 칸 - 고른 칸, 서버에 가는 칸, 서버의 줄에서 다시 읽은 칸이 같다
out.ceilings = ['claude', 'codex', 'antigravity', 'dsh', null].map((harness) => ({ first: a.firstCeiling(harness),
  names: a.ceilingsOn(harness).map(({ label }) => label),
  back: a.ceilingsOn(harness).every(({ value }) => a.ceilingOf(a.ceilingFields(value)) === value) }))
out.ceilingFacts = [{ permissionCeiling: 'edits', runtimeModeCeiling: 'approval-required' }, { permissionCeiling: 'edits', runtimeModeCeiling: 'auto-accept-edits' },
  { permissionCeiling: 'research', runtimeModeCeiling: 'approval-required' }, { permissionCeiling: 'full', runtimeModeCeiling: 'auto' }, { runtimeModeCeiling: 'full-access' },
  { runtimeModeCeiling: 'approval-required' }].map((ceiling) => a.engineFacts(row('x', { baseDriver: 'antigravity', ...ceiling })).find(({ key }) => key === 'ceiling')?.value ?? null)
out.localBody = a.specializedBody({ ...fields, baseAgent: undefined, model: undefined, mcp: undefined, localModel: 'labs:ep_0123456789abcdef', effort: 'low' })
const sorter = row('sorter', { baseDriver: 'localModel', model: 'ep_0123456789abcdef', modelLabel: 'Ticket sorter' })
out.localFacts = [a.engineFacts(sorter), a.engineFacts(sorter, 'RunPod 4090')].map((facts) => facts.find((fact) => fact.key === 'base'))
out.created = [a.createdId({ agentId: 'release_notes' }), a.createdId({ agent: { agentId: 'nested' } }), a.createdId({ id: 'plain' }),
               a.createdId({}), a.createdId(null), a.createdId({ agentId: 7 })]
out.constants = { ceilings: a.CEILINGS, defaultCeiling: a.DEFAULT_CEILING, soul: a.SOUL_LIMIT, name: a.NAME_LIMIT, description: a.DESCRIPTION_LIMIT,
                  bases: a.BASE_HARNESSES }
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
    runner = tmp_path_factory.mktemp("engine-chat") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(CHAT), str(AGENT), str(STORE), json.dumps(PROJECT_NAMES)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_only_a_configured_answer_is_configured_and_the_setup_lists_the_servers_reasons(result):
    assert result["configured"] == [True, False, False, False, False]          # 꼴이 틀린 답은 구성되지 않은 것이다
    # 서버의 까닭은 글만, 다듬어서, 다섯까지 - 꼴이 틀린 답은 빈 목록이다
    assert result["problems"] == [["The chat engine connection has no key. Run nabla engine setup."], ["a", "b", "c", "d", "e"], [], [], []]


def test_an_older_engine_read_never_overwrites_a_newer_one(result):
    store = result["store"]
    # 저장 뒤의 강제 다시 읽기는 새 읽기다(도는 읽기의 약속을 돌려주면 저장 전의 값을 받는다)
    assert store["forcedReads"] == 2
    assert store["newerWins"] == "after save"
    assert store["secondState"] == {"phase": "ready", "data": "after save", "error": None}
    assert store["firstSettlesOnTheNewest"] == {"phase": "ready", "data": "after save", "error": None}
    # 앞서 떠난 읽기의 답이 먼저 와도 놓지 않는다 - 그 약속은 마지막 읽기를 기다린다
    assert store["oldAnswerFirst"] == {"data": None, "phase": "loading", "firstDone": None}
    assert store["afterNew"] == {"data": "new", "firstDone": {"phase": "ready", "data": "new", "error": None}}
    assert store["setWins"] == {"promised": "written", "data": "written"}
    assert store["joined"] == {"same": True, "reads": 1, "readsAfter": 1, "emits": 2}
    assert store["latestFailure"] == {"phase": "failed", "data": None, "status": 503}
    assert store["syncThrow"] == {"phase": "failed", "message": "sync boom"}


def test_the_desktop_apps_engine_states_pick_their_own_views(result):
    """관리 모드(D659)의 감독 상태가 칸을 정한다 - 시작 중은 시작 중, `failed` 와 다시 켤 수 없는 거절은 까닭 · Retry 칸, 사람이 다시 켤 수 있는 거절과 준비 문제가
    있는 `running` 은 Chat 을 다시 켜는 칸('off')이다. 따로 띄우는 준비 안내는 없다. 그 밖의 감독 상태(`stopped` · 모르는 낱말)는 닿지 않음이다."""
    managed = result["managed"]
    assert managed["of"] == ["starting", None, None, None, None, None]
    assert managed["view"] == {
        "starting": "starting", "failed": "failed", "refused": "off", "runningWithProblems": "off", "runningUnreachable": "unreachable",
        "runningLoading": "loading", "runningReady": "ready", "stopped": "unreachable", "unknownState": "unreachable", "noState": "unreachable",
        "notManagedNotConfigured": "failed", "readFailed": "failed"}


def test_the_desktop_apps_engine_panel_says_why_and_offers_the_right_action(result):
    """`failed` 는 까닭 한 줄 · 할 일(기록 파일을 가리키기만 하는 것은 기록 줄과 겹쳐 뺀다) · 기록 파일 · Retry, `refused` 는 서버의 문장과 사람이 다시 열 수 있는 거절(끈 능력 ·
    거둔 열쇠)이면 다시 여는 단추, 아니면 할 일과 Retry 다. 데스크톱 앱에 없는 명령(`nabla engine setup` · `serve-engine*.ps1`)을 치라는 문장은 보이지 않는다.
    제목에 이어지는 할 일은 경로 · 설정 이름이 없는 짧은 문장뿐이다."""
    panel = result["managed"]["panel"]
    log = "C:\\Users\\someone\\AppData\\Local\\Nabla Test\\data\\logs\\engine.log"
    assert panel["failedNotReady"] == {"kind": "failed", "lines": ["The chat engine stopped while starting (exit code 1)"], "hint": None, "log": log,
                                       "action": "retry"}
    assert panel["failedReinstall"] == {"kind": "failed", "lines": ["The chat engine needs Node 26.13.1, but node.exe is not runnable"],
                                        "hint": "Reinstall Nabla.", "log": log, "action": "retry"}
    assert panel["failedBare"] == {"kind": "failed", "lines": ["The chat engine stopped before it was ready"], "hint": None, "log": None, "action": "retry"}
    assert panel["disabled"] == {"kind": "refused", "lines": ["The chat engine connection is turned off in Nabla"], "hint": None, "log": None,
                                 "action": "reopen"}
    assert panel["revokedKey"]["action"] == "reopen" and panel["revokedKey"]["hint"] is None
    assert panel["homeInUse"] == {"kind": "refused", "lines": ["Another chat engine uses this app's chat engine folder, so Nabla did not start a second one"],
                                  "hint": "Quit the other program that uses it, then restart Nabla.", "log": None, "action": "retry"}
    assert panel["revokedConnection"]["action"] == "retry" and panel["revokedConnection"]["hint"] is None
    assert panel["refusedBare"] == {"kind": "refused", "lines": ["Nabla did not start the chat engine"], "hint": None, "log": None, "action": "retry"}
    assert panel["runningWithProblems"] == {"kind": "refused", "lines": ["The chat engine connection cannot use the chat engine routes.",
                                                                         "The embed secret file is missing."], "hint": None, "log": None, "action": "reopen"}
    assert panel["runningProblemsAllCommands"]["lines"] == ["The chat engine is not set up on this computer"]
    assert panel["none"] == [None, None, None, None]
    assert result["managed"]["commands"] == ["The chat engine key file is missing or out of date.", "", "Then press Retry.",
                                             "Quit the other program that uses it, then restart Nabla.", "Reinstall Nabla.", "", "", ""]
    assert result["managed"]["steps"] == ["Reinstall Nabla.", "Quit the other program that uses it, then restart Nabla.", "", "", ""]
    assert result["managed"]["reopenCodes"] == ["engine_disabled", "engine_key_revoked"]


def test_a_starting_desktop_engine_is_read_with_a_stepped_backoff_for_a_minute(result):
    start = result["managed"]["start"]
    assert start["constants"] == {"poll": 500, "steps": [100, 150, 200, 250, 350, 500], "window": 60000}
    assert start["first"] == {"view": "starting", "pollIn": 100}
    assert start["steps"] == [100, 150, 200, 250, 350, 500, 500]
    assert start["late"] == {"view": "starting", "pollIn": 300}                   # 남은 창을 넘지 않는다
    assert start["over"] == {"view": "unreachable", "pollIn": None}
    assert start["others"] == [{"view": v, "pollIn": None} for v in ("ready", "off", "failed", "unreachable", "loading")]
    assert result["managed"]["recheckAfterWindow"] is True


def test_a_quiet_reread_keeps_the_last_answer_until_the_new_one_arrives(result):
    """닿지 않음 화면의 조용한 다시 읽기(`refresh(true, {quiet: true})`)는 답이 올 때까지 앞의 답과 phase 를 그대로 두고 알리지 않는다 - 화면이 읽는 중으로
    번쩍이지 않는다. 답이 오면 한 번 알리고, 그 뒤에 떠난 보통의 강제 읽기(Retry)가 늦게 온 조용한 답을 이긴다."""
    quiet = result["store"]["quiet"]
    assert quiet["reads"] == 2 and quiet["emitsDuring"] == 0
    assert quiet["during"] == {"phase": "ready", "data": "down", "error": None}
    assert quiet["after"] == {"phase": "ready", "data": "up", "error": None} and quiet["emitsAfter"] == 1
    assert quiet["manualPhase"] == "loading" and quiet["newest"] == "manual"


def test_a_starting_engine_gets_a_bounded_grace_with_backoff_before_it_reads_as_not_answering(result):
    s = result["startup"]
    assert s["first"] == {"view": "starting", "retryIn": 1000}
    assert s["steps"] == [1000, 2000, 3000, 5000, 8000, 8000, 8000]           # 그 뒤는 마지막 간격을 되풀이한다
    assert s["nearEnd"] == {"view": "starting", "retryIn": 600}                # 남은 유예를 넘지 않는다
    assert s["afterGrace"] == {"view": "unreachable", "retryIn": None}         # 유예가 지나면 닿지 않음과 Retry
    # 다시 묻는 중은 시작 중이다(유예 끝의 마지막 물음도 답이 올 때까지) - 처음 읽기는 읽는 중이다
    assert s["rereading"] == [{"view": "starting", "retryIn": None}, {"view": "starting", "retryIn": None}]
    assert s["firstRead"] == {"view": "loading", "retryIn": None}
    # 사람이 Retry 를 누른 뒤에는 답을 그대로 보인다
    assert s["manual"] == [{"view": "unreachable", "retryIn": None}, {"view": "loading", "retryIn": None}]
    assert s["others"] == ["ready", "off", "failed"]
    assert s["constants"] == {"grace": 20000, "steps": [1000, 2000, 3000, 5000, 8000], "ttl": 120000, "recheck": 10000}


def test_after_the_grace_an_engine_down_screen_keeps_checking_quietly(result):
    """유예가 지났거나 사람이 Retry 를 누른 뒤의 닿지 않음도 엔진이 늦게 뜨면 스스로 이어진다(M3 - 엔진이 유예 뒤에 뜨면 Retry 를 눌러야 했다). 상태를
    읽지 못했거나 상태가 닿지 않는다고 말하는 동안만 `RECHECK_MS` 마다 조용히 다시 묻는다 - 주소 청의 실패로 선 닿지 않음 · 유예 안 · 다른 상태는 묻지 않는다."""
    r = result["recheck"]
    assert r["statusDown"] is True and r["statusFailed"] is True
    assert r["embedDown"] is False and r["starting"] is False
    assert r["others"] == [False, False, False, False]
    assert r["notRead"] == [False, False, False]


def test_an_open_agent_request_carries_a_teams_row_id(result):
    assert result["openTeam"] == [{"kind": "agent", "agentId": "squad--Review-team"},
                                   {"kind": "agent", "agentId": "squad--" + "x" * 48}, None, None, None]


def test_a_teams_chat_button_stands_only_where_chat_is_set_up_and_opens_only_a_team_in_chat(result):
    got = result["teamChat"]
    assert got["open"] == {"shown": True, "open": True, "agentId": "squad--team", "reason": ""}
    assert got["oldRow"]["open"] is True                                                  # 줄에 eligibility 가 없는 옛 답은 켜짐 · 거절로 읽는다
    assert got["off"] == {"shown": True, "open": False, "agentId": "squad--team",
                          "reason": "Turn on Use in chat for this team to chat with it."}
    assert got["refusedNoText"]["reason"] == "Chat can't run this team" and got["refusedNoText"]["open"] is False
    for key in ("otherTeam", "agentNotTeam", "badId"):
        assert got[key] == {"shown": True, "open": False, "agentId": None, "reason": "Chat can't open this team yet"}, key
    assert got["listLoading"] == {"shown": True, "open": False, "agentId": None, "reason": ""}
    assert got["listFailed"]["reason"] == "Couldn't check this team in Chat" and got["listFailed"]["open"] is False
    for key in ("notConfigured", "statusLoading", "nothing"):
        assert got[key] == {"shown": False, "open": False, "agentId": None, "reason": ""}, key


def test_an_open_agent_request_carries_a_roster_id_and_never_a_stale_one(result):
    assert result["openAgent"] == [{"kind": "agent", "agentId": "code_reviewer"}, None, None, None, None, None, None, None]


def test_open_in_chat_hands_an_engine_thread_id_and_never_a_stale_request(result):
    """Tasks · Inbox 의 `Open in Chat`(D651 3단계) - 런타임 손잡이의 `openThread` 에 맡긴다(계약 6절 「Native host API」). id 는 엔진 스레드 id 꼴
    (`chat_engine._THREAD_RE` - 글자 · 숫자로 시작하고 `_ . : % -` 까지, 153자 이하)이고, 낡은(또는 2분 넘게 앞선) 부탁은 맡기지 않는다(에이전트 열기와 같은 상한)."""
    uuid = "0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90"
    assert result["openThread"] == [{"kind": "thread", "threadId": uuid},
                                    {"kind": "thread", "threadId": "thread:abc.1_2%3A"}] + [None] * 10
    assert result["threadIds"] == [True, True, False, False, False, False]


def test_one_open_request_picks_its_action(result):
    """Chat 칸에 걸린 부탁은 하나다(새 누름이 앞의 것을 갈음한다) - 스레드 부탁은 스레드, 그 밖(옛 꼴 `{agentId}` 포함)은 에이전트다. 종류와 id 가 어긋난 부탁은
    맡기지 않는다."""
    uuid = "0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90"
    agent = {"kind": "agent", "agentId": "code_reviewer"}
    assert result["openRequest"] == [{"kind": "thread", "threadId": uuid}, agent, agent, None, None, None]
    assert result["openAgentThere"] == [{**agent, "environmentId": "env_desk_002"}, agent, None, None, None, None]


def test_open_in_chat_from_computers_hands_that_computers_environment_even_when_late(result):
    """Settings › Computers 의 `Open in Chat`(D684) - 런타임 손잡이의 `openEnvironment` 에 그 PC 의 환경 id 를 맡긴다. id 는 다듬은 1 ~ 256 자의 제어 문자 없는
    글이다. 다른 부탁과 달리 낡아도 맡긴다 - 버리면 Chat 이 이 PC 의 최근 프로젝트를 보인 채 남아 첫 메시지가 이 PC 로 간다. 이름은 200 자 안의 제어 문자 없는
    글일 때만 다듬어 싣는다(아니면 런타임 목록의 이름을 쓴다). 회귀: 꼴이 아닌 id 도 버리지 않고 빈 id 로 맡겨 런타임이 「열 PC 를 알 수 없다」 화면을 보이게
    한다 - 버리면 이 PC 의 Chat 이 작성창과 함께 남는다. 시각(`at`)이 없는 부탁만은 우리가 만든 부탁이 아니므로 버린다."""
    bare = {"kind": "environment", "environmentId": "env_desk_002"}
    unknown = {"kind": "environment", "environmentId": ""}
    assert result["openEnvironment"] == [{**bare, "label": "Home Desktop"}, bare, bare, bare, bare, None] + [unknown] * 6
    assert result["environmentIds"] == [True, True, False, False, False, False, False]


def test_a_session_on_another_computer_opens_that_conversation_there(result):
    """D885 - 다른 컴퓨터에 있는 조직의 세션을 Chat 에서 열면 그 PC 의 환경 id 와 그 대화의 id 가 함께 간다. 대화 id 가 스레드 id 꼴이 아니면 그 PC 만 열고(이 PC 의
    대화를 열지 않는다), 열 PC 를 모르면 대화도 싣지 않는다."""
    uuid = "0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90"
    bare = {"kind": "environment", "environmentId": "env_desk_002"}
    assert result["openThreadThere"] == [{**bare, "label": "Home Desktop", "threadId": uuid}, bare, bare,
                                         {"kind": "environment", "environmentId": ""}]


def test_the_projects_chat_is_told_of_have_a_folder_here_and_the_name_a_session_gives_them(result):
    """D697 - 런타임은 이 PC 에 폴더가 있는 프로젝트만 듣는다(폴더는 절대 경로만). 이름은 Workspace 에서 세션을 열 때 서버가 엔진에 주는 제목과 글자까지 같다 -
    다르면 런타임이 제 프로젝트의 이름을 끝없이 다시 고친다."""
    from backend import engine_threads

    assert result["chatProjects"] == [
        [{"projectId": "p1", "name": "web-app", "folders": ["C:\\src\\web-app", "/copies/web-app"]}], [], None, None,
    ]
    assert result["projectNames"] == [engine_threads.sanitize_project_title(name) for name in PROJECT_NAMES]


def test_the_project_created_payload_matches_what_the_runtime_reads(result):
    """D697 - 만든 프로젝트는 런타임의 `readNablaProjectCreated` 가 받는 꼴로만 넘긴다 - id 는 다듬은 1 ~ 256 자의 제어 문자 없는 글(아니면 넘기지 않는다), 폴더는
    4096 자 안의 POSIX 나 Windows 드라이브 절대 경로일 때만 싣는다(아니면 폴더 없이 넘긴다). 요청 id 는 런타임이 받는 꼴일 때만 돌려 보낸다."""
    created = lambda root=None, req=None: {  # noqa: E731
        "projectId": "proj_1",
        **({"workspaceRoot": root} if root else {}),
        **({"requestId": req} if req else {}),
    }
    assert result["projectCreated"] == [
        created("/home/me/app"), created("C:\\Users\\me\\app"),
        created("/home/me/app", "project-add-1"), created("/home/me/app"),
        created(), created(), created(), created(), None, None, None, None,
    ]
    assert result["openWithRequestId"] == [
        {"place": "workspace", "action": "create-project", "source": "local", "requestId": "project-add-1"},
        None, None, None,
    ]
    assert result["openRoutine"] == [{"place": "routines"}, {"place": "routines", "routineId": "morning-check"}, None, None, None]


def test_the_badges_carry_a_clamped_inbox_count_and_strict_flags(result):
    """호스트의 `badges`(D660 4 - 계약 6절 「Native host API」): Inbox 의 수는 0 ~ 9999 의 정수로 자른다 - 런타임은 그 밖의 값을 통째로 버리므로 큰 수도 줄이 `99+` 로
    서게. 셀 수 없는 값은 0, 읽지 않은 소식의 표지(D900)와 Tasks 의 도는 호는 참일 때만 참이다."""
    views = result["views"]
    msg = lambda count, live, unread=False: {"inbox": {"count": count, "unread": unread}, "tasks": {"live": live}}  # noqa: E731
    assert views["messages"] == [msg(3, True), msg(0, False), msg(9999, False), msg(0, False), msg(2, False), msg(0, False), msg(7, False), msg(0, False),
                                 msg(0, False, True), msg(2, False), msg(0, False)]
    assert views["counts"] == [9999, 9999, 0, 0, 0, 0, 12, 0, 99, 100]
    assert views["max"] == 9999
    assert views["names"] == ["inbox", "tasks"] and views["isView"] == [True, True, False, False, False, False]


def test_an_open_view_request_names_one_of_the_two_views(result):
    """셸의 입구(Open Inbox · 팔레트 · Open in Tasks …)가 맡긴 보기는 런타임 손잡이의 `openView` 에 간다 - 다른 열기 부탁과 같은 2분 상한이고 둘 밖의 보기는 맡기지 않는다."""
    views = result["views"]
    assert views["openView"] == [{"kind": "view", "view": "inbox"}, {"kind": "view", "view": "tasks"}] + [None] * 6
    assert views["request"] == [{"kind": "view", "view": "tasks"}, None, None]


def test_only_a_configured_engine_that_is_still_coming_up_counts_as_booting(result):
    """뜨는 중(시작 중 · 구성된 판의 읽는 중 - 런타임을 읽는 동안 포함)에만 Inbox · Tasks 청을 걸어 둔다. 런타임 · 닿지 않음 · 멈춤 · 꺼짐은 곧바로 전체 화면이다."""
    assert result["views"]["booting"] == [True, True, False, False, False, False, False]


def test_the_agent_detail_offers_chat_only_for_agents_the_engine_runs_now(result):
    chat = result["chat"]
    assert chat["inChat"] == {"open": True, "reason": "", "detail": ""}
    assert chat["oldRowNoRefusal"]["open"] is True                             # `eligibility` 가 없는 옛 줄은 켜졌고 거절이 없으면 돈다
    assert chat["oldRowOff"] == {"open": False, "reason": "Turn on Use in chat to chat with it", "detail": ""}
    assert chat["useInChatOff"] == {"open": False, "reason": "Turn on Use in chat to chat with it", "detail": ""}
    assert chat["isolated"] == {"open": False, "reason": "Chat can't run this agent", "detail": "Runs isolated here"}
    assert chat["rosterOff"] == {"open": False, "reason": "Chat can't run this agent", "detail": "This agent is turned off"}
    # 목록에 없는 에이전트 가운데 엔진이 자기 모델로 돌리는 것(켜진 Claude Code · Codex · OpenCode · Antigravity CLI · DeepSeek 또는 chatRow.engine)은 모델 고르개의 길을 말한다
    picker = {"open": False, "reason": "Pick it in Chat's model picker",
              "detail": "Chat runs it as one of its own models, without the system prompt and skills set here."}
    for key in ("notListed", "notListedCodex", "notListedAntigravity", "notListedDeepSeek", "notListedOpenCode", "notListedChatRow"):
        assert chat[key] == picker, key
    # API 에이전트 · 다른 CLI · 꺼진 에이전트는 엔진에 그 길이 없다 - 있는 것처럼 말하지 않는다(서버 `chat_engine.basic_target` 의 `unsupported_base` · `disabled`)
    nowhere = {"open": False, "reason": "Chat doesn't run this agent",
               "detail": "Turn on a supported Chat engine for this agent, or use it in a team."}
    # Studio 의 폼이 지은 편은 제 명령줄로 돈다 - 같은 하네스라도 Chat 의 모델 고르개에 없다(`chat_engines.engine_driver`)
    assert chat["notListedStudio"] == {"open": False, "reason": "Works in teams and Routines",
                                       "detail": "Chat can't use the instructions and tools you set in Studio."}
    for key in ("notListedApi", "notListedKimi", "notListedOff", "notListedNoRoster"):
        assert chat[key] == nowhere, key
    assert chat["listLoading"] == {"open": False, "reason": "", "detail": ""}  # 읽는 중에는 단추도 글도 없다
    assert chat["listFailed"] == {"open": False, "reason": "Couldn't check this agent in Chat", "detail": ""}
    assert chat["statusLoading"] == {"open": False, "reason": "", "detail": ""}
    assert chat["notConfigured"] == {"open": False, "reason": "Chat isn't set up yet", "detail": ""}
    assert chat["statusFailed"] == {"open": False, "reason": "Chat isn't set up yet", "detail": ""}
    assert chat["nothing"] == {"open": False, "reason": "", "detail": ""}


def test_the_runtime_view_has_its_states(result):
    view = result["view"]
    assert view["reading"] == ["loading"] * 3
    assert view["statusFailed"] == ["failed", "failed"]
    assert view["notConfigured"] == ["failed"] * 4                             # 구성되지 않은 판은 멈춤이다 - 런타임이 서도 띄우지 않는다
    assert view["missingRoute"] == "failed"                                    # 상태 길이 없는 옛 서버도 멈춤이다
    assert view["unreachable"] == ["unreachable"] * 5                          # 상태가 닿지 않는다 하면 런타임을 띄우지 않는다
    assert view["runtimeFailed"] == ["failed"] * 4                             # 엔진이 닿았는데 자격을 거절한 502 는 멈춤이다
    assert result["unreachable"] == [True, True, True, False, False, False, False]
    assert view["runtimeLoading"] == ["loading"] * 3
    assert view["ready"] == ["ready", "ready"]                                 # `reachable` 이 없으면 닿는 것으로 본다


def test_the_engine_row_and_its_refusal(result):
    assert result["rowOf"] == ["reviewer", None, None, None]
    r = result["refusal"]
    assert r["none"] is None and r["notObject"] is None
    assert r["isolated"] == {"code": "isolated_harness", "message": "Runs isolated here", "blocking": True, "shown": True}
    assert r["isolatedNoText"] == {"code": "isolated_harness", "message": "Runs isolated, so the chat cannot use it", "blocking": True, "shown": True}
    assert r["fromEligibility"]["message"] == "Base is not Claude Code" and r["fromEligibility"]["blocking"] is True
    assert r["unknownCode"] == {"code": "something_new", "message": "The chat cannot use this agent", "blocking": True, "shown": True}
    # `disabled` 는 스위치를 막지 않는다 - 꺼진 줄에서는 스위치가 이미 말하므로 글도 보이지 않는다
    assert r["disabledOff"] == {"code": "disabled", "message": "Turned off", "blocking": False, "shown": False}
    assert r["disabledOn"] == {"code": "disabled", "message": "Turned off", "blocking": False, "shown": True}
    # 서버의 `eligible` 이 코드보다 먼저다 - 서버의 실제 꼴(`{eligible, inChat, reasons, notes}`)도 읽는다
    assert r["serverIsolated"] == {"code": "isolated_harness", "message": "Isolated", "blocking": True, "shown": True}
    assert r["serverEligible"] == {"code": "model_unavailable", "message": "Model gone", "blocking": False, "shown": False}
    assert r["serverNotEligible"] == {"code": "disabled", "message": "Off", "blocking": True, "shown": True}
    assert result["eligibility"] == [["one"], ["a", "b"], ["c"], ["d"], []]
    # 막는 까닭은 켜기만 막는다 - 켜진 스위치는 끌 수 있다
    assert result["locked"] == {"blockingOn": False, "blockingOff": True, "notBlockingOff": False, "none": False, "oddValue": True}


def test_the_form_offers_the_installed_base_agents_chat_can_run_and_their_models(result):
    # Chat 이 돌릴 수 있는 넷만 기반이다 - 특화 · 꺼짐 · 설치 안 됨 · 다른 하네스 · API 에이전트는 빠진다. 맨 앞이 저절로 골라지므로 앱도 읽기 전용도 없는
    # Antigravity(D847)와 쓴 만큼 값을 치르는 DeepSeek(D880)은 로스터의 어디에 있어도 뒤에 선다
    assert result["bases"] == ["claude", "claude-work", "codex", "agy", "deepseek"]
    assert result["basesNoList"] == ["claude", "claude-work", "reviewer", "gone", "codex", "codex-work", "agy", "deepseek"]
    # `agent-default` 는 고를 모델이 아니라 「에이전트가 스스로 고른다」 는 표지다
    assert result["models"] == [["m-a", "m-b"], [], {"entry": None, "choices": []}, {"entry": None, "choices": []}, ["gpt-6-luna", "gpt-6"], ["d-flash", "d-pro"]]
    assert result["chatIds"] == [["nova-9", "solo", "planner-nova", ""], "m-a", "m-a"]          # id 를 모르는 모델은 엔진에 말할 수 없다
    assert result["unsupportedNoText"] == "The chat runs agents built on Claude Code, Codex, Antigravity or DeepSeek"
    assert result["personOnly"] == [True, False, False, False]                                  # 누가 일을 시킬 수 있는가는 서버의 말이다 - 화면이 하네스를 세지 않는다


def test_the_form_blocks_what_the_server_would_refuse_and_sends_a_closed_body(result):
    p = result["problem"]
    assert p["ok"] == "" and p["soulAtLimit"] == "" and p["noPrompt"] == ""   # 지시문은 고를 수 있다 - 서버가 빈 지시를 받는다(D699 2)
    assert p["noName"] == "Give the agent a name"
    assert p["noBase"] == "Pick a base agent"
    assert p["longSoul"] == "Keep the instructions within 8,000 characters"
    assert p["skills"] == "At most 3 skills"
    assert p["ceiling"] == p["readOnlyOnAntigravity"] == "Pick the highest permission" and p["asksOnAntigravity"] == ""
    assert p["localUnpicked"] == "Choose a model" and p["local"] == ""   # 이 PC 의 모델로 만들 때는 바탕 앱이 없어도 된다(D768)
    assert result["dirty"] == [True, False, True, True, True, True, True, True]
    # 만들기 라우트는 모르는 칸을 거절한다 - System prompt 는 `instructions` 다
    assert result["body"] == {"name": "Release notes", "description": "Writes notes", "baseAgent": "claude", "model": None,
                              "instructions": "You write.", "skills": ["a.md"], "permissionCeiling": "edits", "delegatable": True}
    assert (result["asksBody"]["permissionCeiling"], result["asksBody"]["runtimeModeCeiling"]) == ("edits", "approval-required")
    reads = {"first": "plan", "names": ["Read-only", "Plan", "Auto-accept edits", "Full access"], "back": True}
    asks = {"first": "ask", "names": ["Supervised", "Auto-accept edits", "Full access"], "back": True}
    assert result["ceilings"] == [reads, reads, asks, reads, reads]
    assert result["ceilingFacts"] == ["Supervised", "Auto-accept edits", "Read-only", "Auto", "Full access", None]
    assert set(result["body"]) <= {"id", "name", "description", "baseAgent", "model", "effort", "instructions", "skills", "permissionCeiling", "delegatable"}
    assert {key: result["localBody"].get(key) for key in ("localModel", "effort", "permissionCeiling")} == {
        "localModel": "labs:ep_0123456789abcdef", "effort": "low", "permissionCeiling": "plan"}
    assert not {"baseAgent", "model", "mcp"} & set(result["localBody"])      # 서버가 거절하는 칸이다
    assert [(fact["label"], fact["value"]) for fact in result["localFacts"]] == [("Runs on", "Labs"), ("Runs on", "RunPod 4090")]
    assert result["created"] == ["release_notes", "nested", "plain", None, None, None]
    assert result["constants"] == {"ceilings": ["research", "plan", "edits", "full"], "defaultCeiling": "plan", "soul": 8000, "name": 80,
                                   "description": 300, "bases": ["claude", "codex", "antigravity", "dsh"]}

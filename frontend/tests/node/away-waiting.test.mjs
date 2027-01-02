// 다른 컴퓨터의 Inbox 기다림 저장소 · 줄 글 · 루틴 행 변환 · 문 오류 글(D919)
import assert from 'node:assert/strict'
import test from 'node:test'
import { awayDoorStatus, isOlderAway } from '../../src/features/chat/awayDoor.js'
import {
  AWAY_WAITING_FAST_MS,
  AWAY_WAITING_SLOW_MS,
  awayOthersSummary,
  createAwayWaitingStore,
} from '../../src/lib/awayWaitingCore.js'
import { NEEDS, needRows } from '../../src/lib/needsYou.js'
import { computerHubKey, hubFaces, normalizeRemoteHub, resolveRemoteTeam } from '../../src/lib/hubFaces.js'
import { agentRoutineRows, routineFacts, routineWhen } from '../../src/lib/routinesCopy.js'
import { routineOutcome, turnedOffBy } from '../../src/lib/routineRows.js'

function fakeClock(start = 1_000_000) {
  let current = start
  let nextId = 1
  const timers = new Map()
  let hidden = false
  const visListeners = new Set()

  const setTimeout = (fn, ms) => {
    const id = nextId++
    timers.set(id, { at: current + Math.max(0, ms), fn })
    return id
  }
  const clearTimeout = (id) => { timers.delete(id) }
  const flushMicrotasks = async () => {
    for (let i = 0; i < 8; i += 1) await Promise.resolve()
  }
  const advance = async (ms) => {
    const target = current + ms
    while (true) {
      let due = null
      for (const [id, item] of timers) {
        if (item.at <= target && (!due || item.at < due.item.at)) due = { id, item }
      }
      if (!due) break
      current = due.item.at
      timers.delete(due.id)
      due.item.fn()
      await flushMicrotasks()
    }
    current = target
    await flushMicrotasks()
  }
  const setHidden = async (value) => {
    hidden = value
    for (const fn of [...visListeners]) fn()
    await flushMicrotasks()
  }
  return {
    now: () => current,
    setTimeout,
    clearTimeout,
    isHidden: () => hidden,
    onVisibilityChange: (fn) => {
      visListeners.add(fn)
      return () => visListeners.delete(fn)
    },
    advance,
    flush: flushMicrotasks,
    setHidden,
    pendingTimers: () => timers.size,
  }
}

const host = (id, label, extra = {}) => ({
  id,
  deviceId: id,
  label,
  environmentId: `env-${id}`,
  isSelf: false,
  online: true,
  connected: true,
  reason: null,
  ...extra,
})

const CARD = {
  itemId: 'item:1',
  threadId: 'thread:1',
  tool: 'nabla_build_agent',
  threadTitle: 'Set up reviewer',
  names: ['Helper Bot'],
  count: 1,
  question: null,
  sender: { name: 'Editor', agent_id: 'editor' },
  shownAt: '2027-01-01T09:00:00Z',
}
const REQ = {
  threadId: 'thread:1',
  requestId: 'req:1',
  kind: 'command',
  title: 'Run this?',
  agent: { name: 'Claude Code', rosterAgent: 'claude' },
  createdAt: '2027-01-01T09:10:00Z',
}
const ROUTINE_REQ = {
  id: 'sur_' + 'a'.repeat(32),
  kind: 'routine',
  state: 'pending',
  change: 'create',
  turns_on: true,
  name: 'Nightly scan',
  by: 'basic:claudeAgent',
  by_name: 'Claude Code',
  created_at: '2027-01-01T09:15:00Z',
  after: { id: 'nightly-scan', name: 'Nightly scan', enabled: true, owner: { agent_id: 'claude' } },
}

test('polls every 15s while Inbox is open, every 60s in background, and never while hidden', async () => {
  const clock = fakeClock()
  const calls = []
  const store = createAwayWaitingStore({
    ...clock,
    fetchWaiting: async (id) => {
      calls.push([id, clock.now()])
      return { cards: [CARD], requests: [], routines: [], others: {} }
    },
  })

  store.syncHosts([host('dev_b', 'Laptop')])
  assert.equal(calls.length, 0)                                     // 구독자가 없으면 묻지 않는다

  // 백그라운드(레일 수): 60초 간격
  const leaveBg = store.enter({ inbox: false })
  await clock.flush()
  assert.equal(calls.length, 1)
  assert.equal(store.snapshot().count, 1)
  assert.equal(store.snapshot().newCount, 1)

  await clock.advance(AWAY_WAITING_SLOW_MS - 1)
  assert.equal(calls.length, 1)
  await clock.advance(1)
  assert.equal(calls.length, 2)
  assert.equal(store.snapshot().newCount, 0)                        // 같은 항목은 새 것이 아니다

  // Inbox 열림: 즉시 읽고 그 뒤 15초마다
  const leaveInbox = store.enter({ inbox: true })
  await clock.flush()
  assert.equal(calls.length, 3)
  await clock.advance(AWAY_WAITING_FAST_MS - 1)
  assert.equal(calls.length, 3)
  await clock.advance(1)
  assert.equal(calls.length, 4)

  // 창이 가려지면 전혀 읽지 않는다
  await clock.setHidden(true)
  await clock.advance(AWAY_WAITING_SLOW_MS * 3)
  assert.equal(calls.length, 4)

  // 다시 보이면 곧바로 읽는다
  await clock.setHidden(false)
  assert.equal(calls.length, 5)

  // Inbox 를 닫으면 60초 간격으로 돌아간다
  leaveInbox()
  await clock.advance(AWAY_WAITING_FAST_MS * 3)
  assert.equal(calls.length, 5)
  await clock.advance(AWAY_WAITING_FAST_MS)
  assert.equal(calls.length, 6)

  leaveBg()
  store.dispose()
})

test('never runs two concurrent reads for the same computer, and requeues one forced refresh', async () => {
  const clock = fakeClock()
  let active = 0
  let maxActive = 0
  let reads = 0
  const pending = []

  const store = createAwayWaitingStore({
    ...clock,
    fetchWaiting: () => new Promise((resolve) => {
      reads += 1
      active += 1
      maxActive = Math.max(maxActive, active)
      pending.push(() => {
        active -= 1
        resolve({ cards: [], requests: [], routines: [], others: {} })
      })
    }),
  })
  store.syncHosts([host('dev_b', 'Laptop')])
  const leave = store.enter({ inbox: true })
  await clock.flush()
  assert.equal(reads, 1)

  // 응답이 오기 전에 시간 경과 · 가시성 변경 · refresh 가 겹쳐도 두 번째 요청은 나가지 않는다
  await clock.advance(AWAY_WAITING_FAST_MS * 2)
  await clock.setHidden(true)
  await clock.setHidden(false)
  void store.refresh('dev_b')
  await clock.flush()
  assert.equal(reads, 1)
  assert.equal(maxActive, 1)

  // 첫 응답이 끝나면 강제 refresh 한 번만 이어서 나간다
  pending.shift()()
  await clock.flush()
  assert.equal(reads, 2)
  assert.equal(maxActive, 1)

  pending.shift()()
  await clock.flush()
  assert.equal(reads, 2)

  leave()
  store.dispose()
})

test('errors keep previous rows, do not count them as new, and show quiet status lines', async () => {
  const clock = fakeClock()
  let nextReply = async () => ({ cards: [CARD], requests: [REQ], routines: [ROUTINE_REQ], others: { cost: 2, run: 1 } })
  const store = createAwayWaitingStore({
    ...clock,
    fetchWaiting: () => nextReply(),
  })
  store.syncHosts([host('dev_b', 'Laptop')])
  const leave = store.enter({ inbox: true })
  await clock.flush()
  assert.equal(store.snapshot().count, 3)
  assert.equal(store.snapshot().newCount, 3)
  assert.equal(store.snapshot().notes.length, 1)
  assert.equal(store.snapshot().notes[0].text, '3 more on Laptop')

  // 엔진이 답하지 않아 cards 가 null 이면 앞의 카드를 유지한다
  nextReply = async () => ({ cards: null, requests: [REQ], routines: [ROUTINE_REQ], others: { cost: 2 } })
  await clock.advance(AWAY_WAITING_FAST_MS)
  assert.equal(store.snapshot().cards.length, 1)
  assert.equal(store.snapshot().count, 3)
  assert.equal(store.snapshot().notes[0].text, '2 more on Laptop')

  // 오프라인 오류: 앞의 줄은 남기되 새 것으로 세지 않고 조용한 오류 줄 하나를 붙인다
  nextReply = async () => {
    throw Object.assign(new Error('That computer is off or not connected'), { status: 503, code: 'computer_offline' })
  }
  await clock.advance(AWAY_WAITING_FAST_MS)
  const afterErr = store.snapshot()
  assert.equal(afterErr.cards.length, 1)
  assert.equal(afterErr.requests.length, 1)
  assert.equal(afterErr.routines.length, 1)
  assert.equal(afterErr.count, 3)                                   // 오류 줄은 수에 더하지 않는다
  assert.equal(afterErr.newCount, 0)                                // 묵은 줄은 새 것으로 세지 않는다
  assert.equal(afterErr.devices[0].stale, true)
  assert.equal(afterErr.notes[0].testId, 'away-status-row')
  assert.equal(afterErr.notes[0].text, 'Laptop is off or not connected')

  // 같은 줄로 회복해도 여전히 새 것으로 세지 않는다
  nextReply = async () => ({ cards: [CARD], requests: [REQ], routines: [ROUTINE_REQ], others: {} })
  await clock.advance(AWAY_WAITING_FAST_MS)
  assert.equal(store.snapshot().newCount, 0)
  assert.equal(store.snapshot().devices[0].stale, false)
  assert.equal(store.snapshot().notes.length, 0)

  // 답한 루틴 요청은 즉시 목록과 수에서 내려간다
  nextReply = async () => ({ cards: [CARD], requests: [REQ], routines: [], others: {} })
  store.dropRoutine('dev_b', ROUTINE_REQ.id)
  assert.equal(store.snapshot().count, 2)
  assert.equal(store.snapshot().routines.length, 0)

  leave()
  store.dispose()
})

test('two computers with identical thread, card, request and routine ids never collide and carry deviceId', async () => {
  const clock = fakeClock()
  const store = createAwayWaitingStore({
    ...clock,
    fetchWaiting: async () => ({ cards: [CARD], requests: [REQ], routines: [ROUTINE_REQ], others: {} }),
  })
  store.syncHosts([
    host('dev_one', 'Work Mac'),
    host('dev_two', 'Home PC'),
    host('dev_self', 'This PC', { isSelf: true }),
    host('dev_off', 'Offline PC', { connected: false }),
    host('direct_1', 'Direct PC'),
    host('dev_unlisted', 'Old PC', { reason: 'device_not_listed' }),
  ])
  const leave = store.enter({ inbox: true })
  await clock.flush()

  const snap = store.snapshot()
  assert.deepEqual(snap.devices.map((d) => d.deviceId), ['dev_one', 'dev_two'])
  assert.equal(snap.count, 6)

  const rows = needRows([
    ['awayRequest', snap.requests],
    ['awayRoutine', snap.routines],
    ['awayCard', snap.cards],
  ], NEEDS, {})
  const keys = rows.map((row) => row.key)
  assert.equal(new Set(keys).size, 6)
  assert.deepEqual(keys, [
    'awayRequest:dev_one:thread:1:req:1',
    'awayRequest:dev_two:thread:1:req:1',
    `awayRoutine:dev_one:${ROUTINE_REQ.id}`,
    `awayRoutine:dev_two:${ROUTINE_REQ.id}`,
    'awayCard:dev_one:item:1',
    'awayCard:dev_two:item:1',
  ])
  assert.deepEqual(rows.map(({ title, who, act }) => [title, who, act]), [
    ['Run this?', 'Claude Code · Work Mac', 'Open'],
    ['Run this?', 'Claude Code · Home PC', 'Open'],
    ['Turn on Nightly scan?', 'Claude Code · Work Mac', 'Review'],
    ['Turn on Nightly scan?', 'Claude Code · Home PC', 'Review'],
    ['Create Helper Bot?', 'Editor · Work Mac', 'Open'],
    ['Create Helper Bot?', 'Editor · Home PC', 'Open'],
  ])

  // 한 대가 끊기면 그 컴퓨터의 줄과 수만 사라진다
  store.syncHosts([host('dev_one', 'Work Mac')])
  assert.equal(store.snapshot().count, 3)
  assert.deepEqual(store.snapshot().devices.map((d) => d.deviceId), ['dev_one'])

  leave()
  store.dispose()
})

test('awayOthersSummary omits unknown (missing) kinds and formats Korean/English computer names', () => {
  assert.equal(awayOthersSummary({}, '작업실'), null)
  assert.equal(awayOthersSummary({ cost: 0, run: 0 }, '작업실'), null)
  assert.deepEqual(awayOthersSummary({ cost: 1, run: 2 }, '작업실'), {
    total: 3,
    text: '3 more on 작업실',
    detail: '1 cost approval, 2 team runs',
  })
  // 빠진 memory · app · hard_stop 은 글에 나타나지 않는다
  const summary = awayOthersSummary({ hard_stop: 1, question: 2 }, 'Studio')
  assert.equal(summary.text, '3 more on Studio')
  assert.equal(summary.detail, '1 hard stop, 2 questions')
  assert.ok(!summary.detail.includes('memory'))
  assert.ok(!summary.detail.includes('app'))
})

test('awayDoorStatus maps older (403 without code / update_needed), offline, and unapproved computers', () => {
  const older403 = Object.assign(new Error('Forbidden'), { status: 403 })
  assert.equal(isOlderAway(older403), true)
  assert.deepEqual(awayDoorStatus(older403, '작업실'), { kind: 'older', code: 'update_needed', line: 'Update Nabla on 작업실' })

  const olderCode = Object.assign(new Error('Update Nabla on that computer to do this from here'), { status: 409, code: 'update_needed' })
  assert.deepEqual(awayDoorStatus(olderCode, 'Laptop'), { kind: 'older', code: 'update_needed', line: 'Update Nabla on Laptop' })

  const offline = Object.assign(new Error('That computer is off or not connected'), { status: 503, code: 'computer_offline' })
  assert.deepEqual(awayDoorStatus(offline, 'Laptop'), { kind: 'offline', code: 'computer_offline', line: 'Laptop is off or not connected' })

  const unapproved = Object.assign(new Error('This device is not approved on the other computer'), { status: 403, code: 'client_not_approved' })
  assert.deepEqual(awayDoorStatus(unapproved, 'Laptop'), { kind: 'unapproved', code: 'client_not_approved', line: 'This device is not approved on Laptop' })

  const peerOnly = Object.assign(new Error('Allow Remote access for this computer there first'), { status: 403, code: 'remote_access_needed' })
  assert.deepEqual(awayDoorStatus(peerOnly, 'Laptop'), { kind: 'unapproved', code: 'remote_access_needed', line: 'Allow Remote access for this computer on Laptop first' })

  // 그 컴퓨터를 부르는 말이 없는 문장은 고치지 않는다 - `There is` 가 `on Laptop is` 로 바뀌지 않는다
  const plain = Object.assign(new Error('There is no room for one more'), { status: 409, code: 'full' })
  assert.deepEqual(awayDoorStatus(plain, 'Laptop'), { kind: 'error', code: 'full', line: 'There is no room for one more' })
  assert.equal(awayDoorStatus(offline).line, 'That computer is off or not connected')
})

test('agentRoutineRows keeps imported remote routines, pending_requests, and turned_off from away_lists', () => {
  const rows = agentRoutineRows([
    {
      id: 'team-ops',
      name: 'Ops check',
      kind: 'routine',
      runner: 'team',
      enabled: true,
      imported: false,
      pending_requests: 2,
      owner: { team_id: 'ops-team' },
      task: { template: 'Check ops.' },
      trigger: { kind: 'schedule', cron: '0 9 * * *', timezone: 'UTC' },
      notify: { when: 'changed' },
      status: { active: false, next_run: '2099-01-02T09:00:00Z', completion: { result: 'failed', reason: 'runtime_exceeded' } },
    },
    {
      id: 'hermes-0123456789abcdef01234567',
      name: 'Imported Hermes job',
      kind: 'routine',
      enabled: true,
      imported: true,
      pending_requests: 0,
      owner: { agent_id: 'claude' },
      task: { template: 'Check Hermes status.' },
      trigger: { kind: 'schedule', cron: '0 7 * * *', timezone: 'UTC' },
      notify: { when: 'changed' },
      status: { active: false, completion: { result: 'completed' } },
    },
    {
      id: 'manual-job',
      name: 'Manual review',
      kind: 'routine',
      runner: 'agent',
      enabled: false,
      imported: false,
      pending_requests: 0,
      owner: { agent_id: 'claude' },
      turned_off: { by: 'basic:codex', name: 'Codex', reason: 'Waiting on key', at: '2027-01-01T00:00:00Z' },
      task: { template: 'Review pull requests.' },
      trigger: { kind: 'schedule', cron: '0 10 * * 1-5', timezone: 'Asia/Seoul' },
      notify: { when: 'changed' },
      status: { active: false },
    },
  ])
  assert.equal(rows.length, 3)
  assert.equal(rows[0].pendingProposals, 2)
  assert.equal(rows[0].imported, false)
  assert.equal(routineOutcome(rows[0]).tone, 'err')
  assert.equal(rows[1].imported, true)
  assert.equal(routineWhen(rows[1]), 'Every day at 07:00')
  assert.equal(routineFacts(rows[1], { definition: rows[1].definition }).find((f) => f.key === 'task').value, 'Check Hermes status.')
  assert.deepEqual(turnedOffBy(rows[2]), { by: 'Codex', reason: 'Waiting on key' })
})

test('hubFaces, normalizeRemoteHub and resolveRemoteTeam match teams by id or name and drop ambiguous names', () => {
  assert.equal(computerHubKey('dev_b'), 'computer:dev_b:agent-hub')
  assert.equal(computerHubKey(''), '')
  assert.throws(() => normalizeRemoteHub({ agents: [] }), (err) => err?.code === 'update_needed')

  const normalized = normalizeRemoteHub({
    agents: [
      { id: 'lead', name: 'Lead', harness_id: 'codex', picture: { icon: 'compass', color: 'blue', head: 'helmet' }, status: { installed: true, secret: 'drop' } },
      { id: 'bad_img', name: 'Bad', picture: { image: 'https://evil.example/x.png' } },
    ],
    teams: [
      { id: 'ops', name: 'Ops Team', members: [{ agent: 'lead' }, { name: 'Claude Code', harness_id: 'claude' }] },
      { name: 'Dup Team', members: [{ agent: 'lead' }] },
      { name: 'Dup Team', members: [{ name: 'Claude Code', harness_id: 'claude' }] },
    ],
  })
  assert.deepEqual(normalized.agents[0].status, { installed: true })

  const faces = { ...hubFaces(normalized), teamNames: new Map([['ops-alias', 'Ops Team']]) }
  assert.equal(faces.pictures.has('lead'), true)
  assert.equal(faces.pictures.has('bad_img'), false)
  assert.equal(resolveRemoteTeam(faces, { teamId: 'ops' })?.length, 2)
  assert.equal(resolveRemoteTeam(faces, { teamId: 'ops-alias' })?.[0]?.id, 'lead')
  assert.equal(resolveRemoteTeam(faces, { teamName: 'Ops Team' })?.[0]?.id, 'lead')
  assert.equal(resolveRemoteTeam(faces, { teamName: 'Dup Team' }), null)
  assert.equal(resolveRemoteTeam(faces, { teamId: 'unknown', teamName: 'Unknown' }), null)
})

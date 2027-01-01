import assert from 'node:assert/strict'
import test from 'node:test'
import {
  CHECKS_STOPPED_LABEL,
  SETUP_CHECK_PROMPT,
  SETUP_CHECK_SAY,
  appCheckNote,
  assistantCheckState,
  assistantCreatorName,
  formatCheckInterval,
  hasCheckFields,
  isCheckOverdue,
} from '../../src/lib/assistantChecks.js'
import {
  LAMP,
  checkDataOf,
  lampOf,
  pcHomeCallerEntries,
  personalEntries,
  stateWord,
} from '../../src/features/agent-hub/personalServices.js'

const NOW = Date.parse('2026-10-20T12:00:00Z')
const ago = (seconds) => new Date(NOW - seconds * 1000).toISOString()
const MIN = 60
const HOUR = 3600
const DAY = 86400

test('formatCheckInterval rounds below an hour to 5 minutes and above an hour to whole hours', () => {
  assert.equal(formatCheckInterval(null), null)
  assert.equal(formatCheckInterval(undefined), null)
  assert.equal(formatCheckInterval(0), null)
  assert.equal(formatCheckInterval(-60), null)
  assert.equal(formatCheckInterval(NaN), null)
  assert.equal(formatCheckInterval('3600'), null)

  // 1시간 미만: 가까운 5분 단위로 반올림(최소 5분, 60분 반올림은 Every hour)
  assert.equal(formatCheckInterval(60), 'Every 5 minutes')
  assert.equal(formatCheckInterval(5 * MIN), 'Every 5 minutes')
  assert.equal(formatCheckInterval(7 * MIN), 'Every 5 minutes')
  assert.equal(formatCheckInterval(8 * MIN), 'Every 10 minutes')
  assert.equal(formatCheckInterval(30 * MIN), 'Every 30 minutes')
  assert.equal(formatCheckInterval(55 * MIN), 'Every 55 minutes')
  assert.equal(formatCheckInterval(58 * MIN), 'Every hour')

  // 1시간 이상: 가까운 시간 단위로 반올림
  assert.equal(formatCheckInterval(1 * HOUR), 'Every hour')
  assert.equal(formatCheckInterval(75 * MIN), 'Every hour')
  assert.equal(formatCheckInterval(90 * MIN), 'Every 2 hours')
  assert.equal(formatCheckInterval(170 * MIN), 'Every 3 hours')
  assert.equal(formatCheckInterval(3 * HOUR), 'Every 3 hours')
  assert.equal(formatCheckInterval(190 * MIN), 'Every 3 hours')
  assert.equal(formatCheckInterval(23.6 * HOUR), 'Every day')
  assert.equal(formatCheckInterval(24 * HOUR), 'Every day')
  assert.equal(formatCheckInterval(36 * HOUR), 'Every 36 hours')
  assert.equal(formatCheckInterval(48 * HOUR), 'Every 2 days')
})

test('isCheckOverdue uses 3x interval when known and 48 hours when unknown', () => {
  // 간격 3시간 → 기준 9시간 초과
  assert.equal(isCheckOverdue(ago(8 * HOUR), 3 * HOUR, NOW), false)
  assert.equal(isCheckOverdue(ago(9 * HOUR), 3 * HOUR, NOW), false)
  assert.equal(isCheckOverdue(ago(9 * HOUR + 1), 3 * HOUR, NOW), true)

  // 간격 미상 → 기준 48시간 초과
  assert.equal(isCheckOverdue(ago(47 * HOUR), null, NOW), false)
  assert.equal(isCheckOverdue(ago(48 * HOUR), null, NOW), false)
  assert.equal(isCheckOverdue(ago(48 * HOUR + 1), null, NOW), true)

  // 미래 시각 · 잘못된 값
  assert.equal(isCheckOverdue(ago(-300), 3 * HOUR, NOW), false)
  assert.equal(isCheckOverdue(null, 3 * HOUR, NOW), false)
  assert.equal(isCheckOverdue('bad-date', null, NOW), false)
})

test('assistantCheckState covers older server, no contact, never, one check, regular, and stopped', () => {
  // 옛 서버(정기 확인 칸 없음)
  const oldServer = assistantCheckState({ last_contact_at: ago(12 * MIN) }, NOW)
  assert.equal(oldServer.status, 'unsupported')
  assert.equal(oldServer.supported, false)
  assert.equal(oldServer.show, false)
  assert.equal(oldServer.stopped, false)
  assert.equal(oldServer.needsSetup, false)
  assert.equal(hasCheckFields({ last_contact_at: ago(12 * MIN) }), false)
  assert.equal(hasCheckFields({ last_check_at: null, checks_every_seconds: null }), true)

  // 한 번도 Nabla 를 부른 적이 없다
  const noContact = assistantCheckState({ last_contact_at: null, last_check_at: null, checks_every_seconds: null }, NOW)
  assert.equal(noContact.status, 'no_contact')
  assert.equal(noContact.supported, true)
  assert.equal(noContact.show, false)
  assert.equal(noContact.stopped, false)

  // Nabla 를 부른 적은 있으나 정기 확인이 없다
  const never = assistantCheckState({ last_contact_at: ago(12 * MIN), last_check_at: null, checks_every_seconds: null }, NOW)
  assert.equal(never.status, 'never')
  assert.equal(never.show, true)
  assert.equal(never.stopped, false)
  assert.equal(never.needsSetup, true)
  assert.equal(never.label, 'No regular check yet')
  assert.equal(never.sentence, SETUP_CHECK_SAY)
  assert.equal(never.prompt, SETUP_CHECK_PROMPT)

  // 정기 확인이 한 번만 왔다(간격 미상)
  const one = assistantCheckState({ last_contact_at: ago(12 * MIN), last_check_at: ago(12 * MIN), checks_every_seconds: null }, NOW)
  assert.equal(one.status, 'one')
  assert.equal(one.show, true)
  assert.equal(one.stopped, false)
  assert.equal(one.needsSetup, false)
  assert.equal(one.label, 'Last check 12m ago')
  assert.equal(one.connectLine, 'First check received')

  // 정기 확인이 주기적으로 온다
  const regular = assistantCheckState({ last_contact_at: ago(12 * MIN), last_check_at: ago(12 * MIN), checks_every_seconds: 3 * HOUR }, NOW)
  assert.equal(regular.status, 'regular')
  assert.equal(regular.show, true)
  assert.equal(regular.stopped, false)
  assert.equal(regular.needsSetup, false)
  assert.equal(regular.interval, 'Every 3 hours')
  assert.equal(regular.last, 'last 12m ago')
  assert.equal(regular.connectLine, 'Checks Nabla every 3 hours')

  const justNow = assistantCheckState({ last_contact_at: ago(20), last_check_at: ago(20), checks_every_seconds: 1 * HOUR }, NOW)
  assert.equal(justNow.status, 'regular')
  assert.equal(justNow.interval, 'Every hour')
  assert.equal(justNow.last, 'just now')
  assert.equal(justNow.connectLine, 'Checks Nabla every hour')

  // 간격을 아는 상태에서 끊겼다(3시간 간격 × 3 = 9시간 초과)
  const stoppedKnown = assistantCheckState({ last_contact_at: ago(10 * HOUR), last_check_at: ago(10 * HOUR), checks_every_seconds: 3 * HOUR }, NOW)
  assert.equal(stoppedKnown.status, 'stopped')
  assert.equal(stoppedKnown.show, true)
  assert.equal(stoppedKnown.stopped, true)
  assert.equal(stoppedKnown.needsSetup, true)
  assert.equal(stoppedKnown.tone, 'warn')
  assert.equal(stoppedKnown.label, 'Last check 10h ago')
  assert.equal(stoppedKnown.sentence, SETUP_CHECK_SAY)

  // 간격을 모르는 상태에서 끊겼다(48시간 초과)
  const stoppedUnknown = assistantCheckState({ last_contact_at: ago(3 * DAY), last_check_at: ago(3 * DAY), checks_every_seconds: null }, NOW)
  assert.equal(stoppedUnknown.status, 'stopped')
  assert.equal(stoppedUnknown.stopped, true)
  assert.equal(stoppedUnknown.needsSetup, true)
  assert.equal(stoppedUnknown.tone, 'warn')
  assert.equal(stoppedUnknown.label, 'Last check 3d ago')
})

test('appCheckNote returns one quiet fact only for apps where it matters', () => {
  assert.equal(appCheckNote('grok-bot'), "In Grok, set Nabla's tools to Always allow")
  assert.equal(appCheckNote('dot'), 'ChatGPT may not run Nabla inside a scheduled task')
  assert.equal(appCheckNote('chatgpt'), 'ChatGPT may not run Nabla inside a scheduled task')
  assert.equal(appCheckNote('gemini'), 'Gemini asks you before each change')
  for (const quiet of ['claude-duet', 'muse', 'hermes', 'other', 'constructor', null, undefined]) {
    assert.equal(appCheckNote(quiet), null, String(quiet))
  }
})

test('assistantCreatorName reads assistant creator objects and ignores human or malformed values', () => {
  assert.equal(assistantCreatorName({ connection: 'duet-seat', name: 'Claude Duet 1' }), 'Claude Duet 1')
  assert.equal(assistantCreatorName({ connection: 'grok-bot', name: '  Grok Bot  ' }), 'Grok Bot')
  assert.equal(assistantCreatorName({ person_id: 'usr_1', name: 'Alice' }), '')
  assert.equal(assistantCreatorName('lazy'), '')
  assert.equal(assistantCreatorName(null), '')
  assert.equal(assistantCreatorName({}), '')
})

test('lampOf and personalServices show Checks stopped in warn tone only when checks stopped', () => {
  assert.deepEqual(lampOf('connected', true, null, true, true), { on: true, tone: 'warn', label: CHECKS_STOPPED_LABEL })
  assert.deepEqual(lampOf('connected', true, { reconnect: true }, true, true), { on: false, tone: 'warn', label: 'Reconnect required' })
  assert.deepEqual(lampOf('connected', true, null, false, true), LAMP.waiting)
  assert.deepEqual(lampOf('not_connected', true, null, true, true), LAMP.off)

  const conn = (id) => ({ id, kind: 'personal', service: id, tenant: id, can: { report: true }, revoked_at: null })
  const live = {
    connections: { 'grok-bot': conn('grok-bot'), dot: conn('dot'), muse: conn('muse') },
    keys: {},
    contacts: { 'grok-bot': ago(12 * MIN), dot: ago(3 * DAY), muse: ago(12 * MIN) },
    checks: {
      'grok-bot': { last_check_at: ago(12 * MIN), checks_every_seconds: 3 * HOUR },
      dot: { last_check_at: ago(3 * DAY), checks_every_seconds: null },
    },
    remote: { configured: true, oauth_connections: ['grok-bot', 'dot', 'muse'] },
  }
  const rows = [
    { id: 'grok-bot', name: 'Grok Bot', service: 'grok-bot', connection: 'grok-bot', status: 'active', registered: true, last_contact_at: ago(12 * MIN), last_check_at: ago(12 * MIN), checks_every_seconds: 3 * HOUR },
    { id: 'dot', name: 'Dots', service: 'dot', connection: 'dot', status: 'active', registered: true, last_contact_at: ago(3 * DAY), last_check_at: ago(3 * DAY), checks_every_seconds: null },
    { id: 'muse', name: 'Muse', service: 'muse', connection: 'muse', status: 'active', registered: true, last_contact_at: ago(12 * MIN), last_check_at: null, checks_every_seconds: null },
  ]
  const entries = personalEntries(rows, live, { now: NOW })
  const byKey = Object.fromEntries(entries.map((entry) => [entry.key, entry]))

  // 정기 확인 정상 → Connected
  assert.equal(stateWord(byKey['grok-bot']), 'Connected')
  assert.equal(byKey['grok-bot'].card.lamp.tone, 'ok')
  // 정기 확인 끊김 → Checks stopped (warn)
  assert.equal(stateWord(byKey.dot), 'Checks stopped')
  assert.equal(byKey.dot.card.lamp.tone, 'warn')
  assert.equal(byKey.dot.card.lamp.on, true)
  // 아직 정기 확인 없음 → 카드에서는 경고가 아니다
  assert.equal(stateWord(byKey.muse), 'Connected')
  assert.equal(byKey.muse.card.lamp.tone, 'ok')
  // 카드의 칸 집합은 그대로다
  for (const entry of entries) {
    assert.deepEqual(new Set(Object.keys(entry.card)), new Set(['key', 'name', 'face', 'logo', 'state', 'lastContactAt', 'lamp']))
  }

  // PC Home 호출자도 같은 규칙을 쓴다
  const [okCaller, stoppedCaller, oldCaller] = pcHomeCallerEntries([
    { id: 'c-ok', name: 'Duet 1', service: 'claude-duet', last_seen_at: ago(10 * MIN), last_check_at: null, checks_every_seconds: null },
    { id: 'c-stop', name: 'Grok 1', service: 'grok-bot', last_seen_at: ago(10 * HOUR), last_check_at: ago(10 * HOUR), checks_every_seconds: 3 * HOUR },
    { id: 'c-old', name: 'Old 1', service: 'muse', last_seen_at: ago(3 * DAY) },
  ], [], { now: NOW })
  assert.equal(stateWord(okCaller), 'Connected')
  assert.equal(okCaller.card.lamp.tone, 'ok')
  assert.equal(stateWord(stoppedCaller), 'Checks stopped')
  assert.equal(stoppedCaller.card.lamp.tone, 'warn')
  assert.equal(stateWord(oldCaller), 'Connected')
  assert.equal(oldCaller.check.supported, false)

  // checkDataOf 는 옛 서버에서 supported: false 를 돌려준다
  const legacy = checkDataOf({
    row: { connection: 'legacy', last_contact_at: ago(12 * MIN) },
    live: { contacts: { legacy: ago(12 * MIN) }, checks: null, pcHomeCallers: [] },
  })
  assert.equal(legacy.supported, false)
})

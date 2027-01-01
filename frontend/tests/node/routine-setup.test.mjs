// 루틴 설정 요청의 Inbox 카드 규칙과 Chat 카드 문구 일치 시험(lib/routineSetup.js ↔ runtime inlineCardCopy.ts).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { chatSetup } from '../../src/lib/chatRoutine.js'
import { agentRoutineRows } from '../../src/lib/routinesCopy.js'
import { ROUTINE_SETUP_COPY, offeredChoice, partitionSetupFields, pendingChoiceFields, routineNeedTitle, setupRequesterName } from '../../src/lib/routineSetup.js'

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..')
const COPY_FILE = path.join(REPO, 'runtime/apps/web/src/nabla/inlineCard/inlineCardCopy.ts')

function readChatSetupCopy() {
  const source = readFileSync(COPY_FILE, 'utf8')
  const enBlock = source.split('\n  ko: {', 1)[0]
  const match = /\bsetup:\s*\{([\s\S]*?)\n      \},/.exec(enBlock)
  assert.ok(match, 'inlineCardCopy.ts must contain en.routine.setup')
  const body = match[1]
  const fieldsMatch = /\bfields:\s*\{([\s\S]*?)\n        \},/.exec(body)
  assert.ok(fieldsMatch, 'inlineCardCopy.ts must contain en.routine.setup.fields')
  const parseStrings = (block) => Object.fromEntries(
    [...block.matchAll(/^\s*([a-z_][a-zA-Z0-9_]*):\s*"([^"\n]+)"/gm)].map(([, key, value]) => [key, value]),
  )
  return {
    ...parseStrings(body.slice(0, fieldsMatch.index)),
    fields: parseStrings(fieldsMatch[1]),
  }
}

test('Inbox routine setup copy matches Chat inlineCardCopy en.routine.setup', () => {
  const chat = readChatSetupCopy()
  assert.ok(Object.keys(chat.fields).length >= 15, 'expected all setup field labels from inlineCardCopy.ts')
  for (const [key, value] of Object.entries(ROUTINE_SETUP_COPY)) {
    if (key === 'fields') continue
    assert.equal(value, chat[key], `setup.${key} drifted between Inbox and Chat`)
  }
  assert.deepEqual(ROUTINE_SETUP_COPY.fields, chat.fields)
})

const WEEKLY = {
  id: 'weekly', kind: 'routine', name: 'Weekly code review', enabled: true, runner: 'agent', owner: { agent_id: 'reviewer' },
  trigger: { kind: 'schedule', cron: '0 9 * * 1', timezone: 'Asia/Seoul' },
  chat: { permission: 'ask', conversation: 'new', worktree: true },
  task: { template: 'Review pull requests every Monday.' },
  limits: { runtime_seconds: 3600 }, notify: { when: 'changed' }, status: {},
}

test('update review puts raised fields first, changed fields next, and unchanged settings in All settings', () => {
  const [before, after] = agentRoutineRows([
    WEEKLY,
    { ...WEEKLY, task: { template: 'Review pull requests and check security.' }, chat: { ...WEEKLY.chat, permission: 'auto' }, limits: { runtime_seconds: 14400 } },
  ])
  const review = chatSetup(before, after, ['permission', 'time_limit'], { roster: [{ id: 'reviewer', name: 'Reviewer' }] })
  const { main, rest } = partitionSetupFields(review)
  assert.deepEqual(main.map((field) => [field.key, field.raised]), [
    ['permission', true],
    ['time_limit', true],
    ['task', false],
  ])
  assert.ok(rest.some((field) => field.key === 'owner'))
  assert.ok(rest.some((field) => field.key === 'schedule'))
  assert.ok(!rest.some((field) => field.key === 'name'))
})

test('create review keeps raised fields first, shows full task and creation fields, and folds secondary defaults', () => {
  const [after] = agentRoutineRows([{ ...WEEKLY, chat: { ...WEEKLY.chat, permission: 'auto' } }])
  const review = chatSetup(null, after, ['permission'], { roster: [{ id: 'reviewer', name: 'Reviewer' }] },
    { permission: ['plan', 'ask', 'edits', 'auto'], runtime_seconds: [1800, 3600, 7200] })
  const { main, rest } = partitionSetupFields(review)
  assert.equal(main[0].key, 'permission')
  assert.equal(main[0].raised, true)
  assert.ok(main.some((field) => field.key === 'task'))
  assert.ok(main.some((field) => field.key === 'time_limit'))
  assert.ok(!main.some((field) => field.key === 'name'))
  assert.ok(rest.some((field) => field.key === 'thread'))
  assert.ok(offeredChoice(review.choices, 'permission', 'edits'))
  assert.equal(offeredChoice(review.choices, 'permission', 'full'), false)
  assert.ok(offeredChoice(review.choices, 'runtime_seconds', 7200))
})

test('requester resolution and title rules cover basic callers, renamed agents, and turn-on vs create vs change', () => {
  const roster = [
    { id: 'claude', name: 'Claude Personal' },
    { id: 'reviewer', name: 'Senior Reviewer' },
    { id: 'work_codex', name: 'Codex Work' },
    { id: 'agy', name: 'Antigravity' },
  ]
  const by = { agent: (id) => roster.find((a) => a.id === id)?.name || id, lists: { roster } }
  assert.equal(setupRequesterName({ by: 'basic:claudeAgent' }, by), 'Claude Personal')
  assert.equal(setupRequesterName({ by: 'basic:hub-work_codex' }, by), 'Codex Work')
  assert.equal(setupRequesterName({ by: 'basic:antigravity' }, by), 'Antigravity')
  assert.equal(setupRequesterName({ by: 'reviewer' }, by), 'Senior Reviewer')
  assert.equal(setupRequesterName({ by: 'basic:unknown' }, by), '')
  // 팀 리드는 로스터에 없다 - 서버가 이름을 함께 보낸다
  assert.equal(setupRequesterName({ by: 'squad--care', by_name: 'Care team' }, by), 'Care team')
  assert.equal(routineNeedTitle({ change: 'create', before: null, after: { name: 'Daily', enabled: true } }), 'Turn on Daily?')
  assert.equal(routineNeedTitle({ change: 'create', before: null, after: { name: 'Daily', enabled: false } }), 'Create Daily?')
  assert.equal(routineNeedTitle({ change: 'update', before: { enabled: true }, after: { name: 'Daily', enabled: true } }), 'Change Daily?')
})

test('pendingChoiceFields keeps choosable fields in main before detail loads and omits them when closed or blocked', () => {
  const [before, after] = agentRoutineRows([
    WEEKLY,
    { ...WEEKLY, task: { template: 'Review pull requests and run lint.' } },
  ])
  const review = chatSetup(before, after, [], { roster: [{ id: 'reviewer', name: 'Reviewer' }] })
  const pending = pendingChoiceFields({ after: after.definition }, { loading: true })
  assert.deepEqual([...pending].sort(), ['permission', 'time_limit'])
  const { main } = partitionSetupFields(review, pending)
  assert.deepEqual(main.map((field) => field.key), ['task', 'permission', 'time_limit'])

  const nonChat = pendingChoiceFields({ after: { ...after.definition, chat: null } }, { loading: true })
  assert.deepEqual([...nonChat], ['time_limit'])
  assert.equal(pendingChoiceFields({ after: after.definition }, { loading: false }).size, 0)
  assert.equal(pendingChoiceFields({ after: after.definition }, { loading: true, closed: true }).size, 0)
  assert.equal(pendingChoiceFields({ after: after.definition }, { loading: true, problem: true }).size, 0)
})

// D923 - 다른 컴퓨터의 에이전트 상세 순수 규칙(캐시 · 판 정규화 · 모델 선택 · 변경 저장 · 충돌 감지) 시험.
import assert from 'node:assert/strict'
import test, { beforeEach } from 'node:test'
import { permissionWord } from '../../src/features/agent-hub/engineAgent.js'
import { draftReducer, initialDraft, isDirty } from '../../src/features/agent-hub/textDraft.js'
import {
  cachedDetail,
  cachedHub,
  cachedModels,
  clearDetailCache,
  forgetDeviceDetails,
  instructionsDoc,
  isOlderAgentRoute,
  modelChangeFields,
  modelOptionsFor,
  nameProblem,
  normalizeDetail,
  patchHubAgent,
  rememberDetail,
  rememberHub,
  rememberModels,
  saveOtherAgentChange,
} from '../../src/features/agent-hub/otherAgent.js'

const DETAIL = {
  agent: {
    id: 'reviewer', name: 'Reviewer', description: 'Reviews diffs', model: 'claude-sonnet-5-5', effort: 'high',
    enabled: true, inChat: true, editable: true, harness_id: 'claude',
    picture: { icon: 'compass', color: 'pink', head: 'helmet' },
    status: { installed: true, logged_in: true, readiness: { state: 'ready' } },
    busy: false, waiting: false,
  },
  version: 'ver-1',
  instructions: { text: 'Review every diff carefully.', blocked: [] },
  model: { id: 'claude-code', submodel: 'claude-sonnet-5-5', effort: 'high' },
  skills: [{ id: 'review_code', name: 'Review code', description: 'Check diffs' }],
  skill_choices: [
    { id: 'review_code', name: 'Review code', description: 'Check diffs' },
    { id: 'write_docs', name: 'Write docs', description: 'Draft guides' },
  ],
  tools: [{ id: 'part-id', name: 'Part id', description: 'Read id' }],
  apps: [{ id: 'github', name: 'GitHub' }],
  teams: [{ id: 'review_team', name: 'Review team' }],
  routines: [{ id: 'nightly', name: 'Nightly check', enabled: true }],
  permission: 'edits',
}

const MODELS = [
  {
    id: 'claude-code', interface: 'cli', provider: 'anthropic',
    submodels: ['claude-opus-5-6', 'claude-sonnet-5-5'],
    efforts: ['low', 'medium', 'high'],
    submodel_efforts: { 'claude-opus-5-6': ['low', 'medium'], 'claude-sonnet-5-5': ['low', 'medium', 'high'] },
  },
]

beforeEach(() => clearDetailCache())

test('memory cache remembers per computer and agent without touching storage', () => {
  assert.equal(cachedDetail('dev_b', 'reviewer'), null)
  rememberDetail('dev_b', 'reviewer', DETAIL)
  rememberModels('dev_b', MODELS)
  rememberHub('dev_b', { agents: [{ id: 'reviewer', name: 'Reviewer', model: 'gpt-5.4' }], teams: [] })
  patchHubAgent('dev_b', { ...DETAIL.agent, name: 'Code Reviewer' })
  assert.equal(cachedHub('dev_b').agents[0].name, 'Code Reviewer')
  assert.equal('editable' in cachedHub('dev_b').agents[0], false)
  assert.equal(cachedDetail('dev_b', 'reviewer'), DETAIL)
  assert.equal(cachedDetail('dev_c', 'reviewer'), null)
  assert.equal(cachedModels('dev_b'), MODELS)
  forgetDeviceDetails('dev_b')
  assert.equal(cachedDetail('dev_b', 'reviewer'), null)
  assert.equal(cachedHub('dev_b'), null)
  assert.equal(cachedModels('dev_b'), null)
})

test('normalizeDetail keeps only safe status fields and instructionsDoc handles blocked text', () => {
  const clean = normalizeDetail({
    ...DETAIL,
    agent: {
      ...DETAIL.agent,
      status: { installed: true, logged_in: false, duplicate_of: 'other-id', readiness: { state: 'offline', reason_code: 'bad_code' } },
    },
  })
  assert.deepEqual(clean.agent.status, { installed: true, logged_in: false, readiness: { state: 'offline' } })
  assert.equal(instructionsDoc(clean).editable, true)
  assert.equal(instructionsDoc(clean).text, 'Review every diff carefully.')

  const blocked = normalizeDetail({
    ...DETAIL,
    instructions: { text: null, blocked: ['Instructions line 2 looks like a secret'] },
  })
  const doc = instructionsDoc(blocked)
  assert.equal(doc.editable, false)
  assert.equal(doc.text, '')
  assert.deepEqual(doc.blocked, ['Instructions line 2 looks like a secret'])
  assert.throws(() => normalizeDetail(null), /Update Nabla/)
})

test('modelOptionsFor and modelChangeFields match catalog choices and clear unsupported effort', () => {
  const { entry, modelOptions, effortOptions, canPickModel } = modelOptionsFor(DETAIL, MODELS)
  assert.equal(canPickModel, true)
  assert.equal(entry.id, 'claude-code')
  assert.deepEqual(modelOptions, ['claude-opus-5-6', 'claude-sonnet-5-5'])
  assert.deepEqual(effortOptions, ['low', 'medium', 'high'])
  assert.deepEqual(modelChangeFields(entry, 'high', 'claude-opus-5-6'), { model: 'claude-opus-5-6', effort: '' })
  assert.deepEqual(modelChangeFields(entry, 'medium', 'claude-opus-5-6'), { model: 'claude-opus-5-6' })

  const readOnly = modelOptionsFor({ ...DETAIL, agent: { ...DETAIL.agent, editable: false } }, MODELS)
  assert.equal(readOnly.canPickModel, false)
})

test('saveOtherAgentChange sends preview then accept with the preview version', async () => {
  const calls = []
  const decide = async (body) => {
    calls.push(body)
    if (body.action === 'preview') {
      return { status: 'preview', rows: [{ id: 'reviewer', action: 'edit', status: 'ready', version: 'seen-99', agentVersion: 'ver-1', diff: { instructions: ['Review every diff carefully.', 'Updated text.'] } }] }
    }
    return { status: 'applied', rows: [{ id: 'reviewer', action: 'edit', status: 'saved' }] }
  }
  const res = await saveOtherAgentChange({
    agentId: 'reviewer',
    fields: { instructions: 'Updated text.' },
    loaded: DETAIL,
    decide,
    now: () => Date.parse('2027-01-01T00:00:00Z'),
    makeId: () => 'edit-1',
  })
  assert.deepEqual(res, { status: 'saved' })
  assert.equal(calls.length, 2)
  assert.equal(calls[0].type, 'agent_changes')
  assert.equal(calls[0].action, 'preview')
  assert.deepEqual(calls[0].changes, [{ id: 'reviewer', action: 'edit', instructions: 'Updated text.' }])
  assert.equal(calls[1].action, 'accept')
  assert.deepEqual(calls[1].versions, { reviewer: 'seen-99' })
  assert.equal(calls[1].messageId, 'edit-1')
})

test('saveOtherAgentChange stops before accept when B changed meanwhile', async () => {
  const calls = []
  const decide = async (body) => {
    calls.push(body)
    return { status: 'preview', rows: [{ id: 'reviewer', action: 'edit', status: 'ready', version: 'seen-2', agentVersion: 'ver-2' }] }
  }
  const res = await saveOtherAgentChange({
    agentId: 'reviewer',
    fields: { instructions: 'My new text.' },
    loaded: DETAIL,
    decide,
    makeId: () => 'edit-stale',
  })
  assert.equal(res.status, 'stale')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].action, 'preview')

  // accept 단계에서 버전이 어긋난 경우도 stale 로 돌려준다
  const acceptStale = await saveOtherAgentChange({
    agentId: 'reviewer',
    fields: { name: 'Renamed' },
    loaded: DETAIL,
    decide: async (body) => (body.action === 'preview'
      ? { status: 'preview', rows: [{ id: 'reviewer', status: 'ready', version: 'seen-1', agentVersion: 'ver-1' }] }
      : { status: 'failed', rows: [{ id: 'reviewer', status: 'stale', reason: 'Changed since this card.' }] }),
  })
  assert.equal(acceptStale.status, 'stale')
})

test('older route detection, awayDoor errors, permission words, name validation, and draft sync', async () => {
  assert.equal(isOlderAgentRoute(Object.assign(new Error('Do this on that computer'), { status: 403 })), true)
  assert.equal(isOlderAgentRoute(Object.assign(new Error('Not approved'), { status: 403, code: 'client_not_approved' })), false)

  const older = await saveOtherAgentChange({
    agentId: 'reviewer',
    fields: { name: 'New' },
    loaded: DETAIL,
    decide: async () => { throw Object.assign(new Error('Do this on that computer'), { status: 403 }) },
  })
  assert.deepEqual(older, { status: 'older' })

  await assert.rejects(
    saveOtherAgentChange({
      agentId: 'reviewer',
      fields: { name: 'New' },
      loaded: DETAIL,
      decide: async () => { throw Object.assign(new Error('That computer is off or not connected'), { status: 503, code: 'computer_offline' }) },
    }),
    (err) => err.unreached === true && err.message === 'That computer is off or not connected',
  )

  assert.equal(permissionWord('research'), 'Read-only')
  assert.equal(permissionWord('plan'), 'Plan')
  assert.equal(permissionWord('ask'), 'Supervised')
  assert.equal(permissionWord('edits'), 'Auto-accept edits')
  assert.equal(permissionWord('auto'), 'Auto')
  assert.equal(permissionWord('full'), 'Full access')
  assert.equal(permissionWord('unenforced'), 'Set by the agent itself')
  assert.equal(permissionWord('unknown'), '')

  assert.equal(nameProblem({ name: '   ' }), 'Enter an agent name')
  assert.equal(nameProblem({ name: 'a'.repeat(81) }), 'Use up to 80 characters')
  assert.equal(nameProblem({ name: 'Reviewer' }), '')

  // draftReducer 의 sync 는 사용자가 쓰던 글을 유지하면서 기준 판만 바꾼다
  let state = draftReducer(initialDraft, { type: 'loaded', doc: { text: 'Old', version: 'v1', editable: true } })
  state = draftReducer(state, { type: 'edit', text: 'My unsaved text' })
  assert.equal(isDirty(state), true)
  state = draftReducer(state, { type: 'sync', doc: { text: 'Changed on B', version: 'v2', editable: true } })
  assert.equal(state.draft, 'My unsaved text')
  assert.equal(state.doc.version, 'v2')
  assert.equal(state.doc.text, 'Changed on B')
  assert.equal(isDirty(state), true)
})

import assert from 'node:assert/strict'
import test from 'node:test'
import {
  ADD_FROM, UNTITLED, assignmentPending, cleanName, isManaged, managedRequestId, nameChanged, nameSource, retrySameKey, wantsPromptTitle,
} from '../../src/features/workspace/managedProject.js'

test('the request key is 32 lowercase hex characters from 16 random bytes', () => {
  const fixed = { getRandomValues: (bytes) => { bytes.forEach((_, i) => { bytes[i] = i * 17 }); return bytes } }
  assert.equal(managedRequestId(fixed), '00112233445566778899aabbccddeeff')
  const real = managedRequestId()
  assert.match(real, /^[0-9a-f]{32}$/)
  assert.notEqual(real, managedRequestId())
})

test('only a default-named managed project asks for a title from the first prompt', () => {
  const managed = (managedPart) => ({ project_id: 'p1', name: UNTITLED, managed: managedPart })
  assert.equal(wantsPromptTitle(managed({ name_source: 'default' })), true)
  assert.equal(wantsPromptTitle(managed({ name_source: 'prompt' })), false)
  assert.equal(wantsPromptTitle(managed({ name_source: 'manual' })), false)
  assert.equal(wantsPromptTitle({ project_id: 'p2', name: 'web' }), false)            // 관리형이 아니다
  assert.equal(wantsPromptTitle(managed({ name_source: 'other' })), false)            // 모르는 값은 닫는다
  assert.equal(nameSource(managed(['default'])), null)
  assert.equal(isManaged({ managed: null }), false)
  assert.equal(assignmentPending(managed({ name_source: 'default', assignment_pending: true })), true)
  assert.equal(assignmentPending(managed({ name_source: 'default', assignment_pending: 'yes' })), false)
})

test('only lost answers and server failures resend with the same key', () => {
  assert.equal(retrySameKey(new TypeError('Failed to fetch')), true)
  assert.equal(retrySameKey({ status: 503 }), true)
  assert.equal(retrySameKey({ status: 500 }), true)
  for (const status of [400, 403, 404, 409, 429]) assert.equal(retrySameKey({ status }), false, status)
})

test('a rename needs a non-empty trimmed name that differs from the current one', () => {
  assert.equal(cleanName('  Rocket CAD  '), 'Rocket CAD')
  assert.equal(nameChanged('  ', UNTITLED), false)
  assert.equal(nameChanged(` ${UNTITLED} `, UNTITLED), false)
  assert.equal(nameChanged('Rocket CAD', UNTITLED), true)
  assert.deepEqual(ADD_FROM.map((s) => s.id), ['new', 'local', 'url', 'github'])
})

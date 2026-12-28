import assert from 'node:assert/strict'
import test from 'node:test'

import { readOpenMessage } from '../../src/features/engine-chat/engineChat.js'
import { confirmAgentLogin, openPlace, setChatShown, setPlaceOpener } from '../../src/features/engine-chat/placeOpener.js'

test('account recovery checks only the original instance on confirmation or return to Chat', (t) => {
  const opened = []
  const checked = []
  const unbind = setPlaceOpener((place, recovering) => {
    if (recovering && place.agentId !== 'work') return false
    opened.push(place)
  })
  t.after(() => { unbind(); setChatShown(false) })
  const work = { place: 'agents', agentId: 'work' }
  const check = () => checked.push('hub-work')
  setChatShown(true)
  assert.equal(openPlace(work, check), true)
  setChatShown(false)
  confirmAgentLogin('personal')
  assert.deepEqual(checked, [])
  confirmAgentLogin('work')
  assert.deepEqual(checked, ['hub-work'])
  setChatShown(true)
  assert.deepEqual(checked, ['hub-work'])

  openPlace(work, check)
  setChatShown(false)
  setChatShown(true)
  assert.deepEqual(checked, ['hub-work', 'hub-work'])
  assert.equal(openPlace({ place: 'agents', agentId: 'removed' }, check), false)
  openPlace({ place: 'agents' })
  setChatShown(false)
  setChatShown(true)
  assert.deepEqual(checked, ['hub-work', 'hub-work'])
  assert.deepEqual(opened, [work, work, { place: 'agents' }])
})

test('an account of another computer is that one, not the one of the same name here', (t) => {
  const checked = []
  const unbind = setPlaceOpener(() => {})
  t.after(() => { unbind(); setChatShown(false) })
  const away = { place: 'agents', agentId: 'codex', signIn: true, environmentId: 'e-2' }
  openPlace(away, () => checked.push('there'))
  confirmAgentLogin('codex')
  confirmAgentLogin('codex', 'e-3')
  assert.deepEqual(checked, [])
  confirmAgentLogin('codex', 'e-2')
  assert.deepEqual(checked, ['there'])
  openPlace(away, () => checked.push('back in Chat'))
  setChatShown(true)
  assert.deepEqual(checked, ['there', 'back in Chat'])
})

test('only a sign-in may name another computer', () => {
  const read = (fields) => readOpenMessage({ type: 'nabla:open', place: 'agents', ...fields }, ['chat'])
  assert.deepEqual(read({ agentId: 'codex', signIn: true, environmentId: 'e-2' }), { place: 'agents', agentId: 'codex', signIn: true, environmentId: 'e-2' })
  for (const fields of [{ environmentId: 'e-2' }, { agentId: 'codex', environmentId: 'e-2' }, { agentId: 'codex', update: true, environmentId: 'e-2' },
    { signIn: true, environmentId: 'e-2' }, ...['', ' e-2', 'e\n2', 'e'.repeat(257), 2, null].map((environmentId) => ({ agentId: 'codex', signIn: true, environmentId }))]) {
    assert.equal(read(fields), null, JSON.stringify(fields))
  }
  assert.equal(readOpenMessage({ type: 'nabla:open', place: 'settings', section: 'chat', environmentId: 'e-2' }, ['chat']), null)
})

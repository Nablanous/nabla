import assert from 'node:assert/strict'
import test from 'node:test'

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

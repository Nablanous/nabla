// 저장하지 않은 작업의 등록부와 떠남 보호의 화면 쪽(D492) — `frontend/src/lib/dirtyState.js` 와 `unloadGuard.js` 를 node 로 잰다. 둘 다 React 도 브리지도 부르지
// 않는 순수 모듈이라 `frontend/node_modules` 없이 돈다(훅 `useDirtyGuard.js` 와 화면 연결은 Playwright 스펙 `frontend/tests/unsaved-work-guard.spec.js` 가 잰다).
// 셸 쪽 순서는 `unsaved-core.test.mjs` · `unsaved-glue.test.mjs` 가 잰다.
import assert from 'node:assert/strict'
import { beforeEach, test } from 'node:test'

import {
  discardDirty, getDirtySnapshot, removeDirtyEntry, resetDirtyForTests, saveDirty, setDirtyEntry, subscribeDirty,
} from '../../frontend/src/lib/dirtyState.js'
import { answerUnsaved, installUnloadGuard } from '../../frontend/src/lib/unloadGuard.js'

beforeEach(() => resetDirtyForTests())

const save = async () => true

test('an empty registry has nothing to lose, and the snapshot is one shared object', () => {
  const snap = getDirtySnapshot()
  assert.deepEqual(snap, { dirty: false, items: [] })
  assert.equal(getDirtySnapshot(), snap)
  assert.ok(Object.isFrozen(snap) && Object.isFrozen(snap.items))
  setDirtyEntry('a', { label: 'A', dirty: false })
  assert.equal(getDirtySnapshot(), snap)                                    // 깨끗한 항목은 목록을 바꾸지 않는다
})

test('only entries with something to lose are listed, in the order they were registered, with what the shell needs', () => {
  setDirtyEntry('studio', { label: 'Studio · Release', dirty: true, save })
  setDirtyEntry('clean', { label: 'Clean', dirty: false, save })
  setDirtyEntry('chat', { label: 'Chat message', dirty: true })
  const snap = getDirtySnapshot()
  assert.equal(snap.dirty, true)
  assert.deepEqual(snap.items, [
    { id: 'studio', label: 'Studio · Release', canSave: true },
    { id: 'chat', label: 'Chat message', canSave: false },
  ])
  assert.ok(Object.isFrozen(snap.items[0]))
})

test('subscribers hear about a change in what is listed, not about every write', () => {
  const seen = []
  const off = subscribeDirty((snap) => seen.push(snap))
  setDirtyEntry('a', { label: 'A', dirty: true, save })
  assert.equal(seen.length, 1)
  const first = seen[0]
  setDirtyEntry('a', { label: 'A', dirty: true, save })                       // 같은 내용을 다시 적는다
  setDirtyEntry('a', { label: 'A', dirty: true, save: async () => true })     // 저장 함수만 바뀐다 - 목록은 그대로
  assert.equal(seen.length, 1)
  assert.equal(getDirtySnapshot(), first)                                     // 바뀌지 않았으면 같은 객체
  setDirtyEntry('a', { label: 'A2', dirty: true, save })
  setDirtyEntry('a', { label: 'A2', dirty: true })                            // 저장할 수 없게 됐다
  setDirtyEntry('a', { label: 'A2', dirty: false })
  assert.deepEqual(seen.map((s) => s.items.map((i) => `${i.label}:${i.canSave}`)), [['A:true'], ['A2:true'], ['A2:false'], []])
  off()
  setDirtyEntry('b', { label: 'B', dirty: true })
  assert.equal(seen.length, 4)                                                // 해제한 뒤에는 듣지 않는다
})

test('removing an entry takes it off the list, and a component that never registered is a no-op', () => {
  setDirtyEntry('a', { label: 'A', dirty: true })
  const seen = []
  subscribeDirty((snap) => seen.push(snap))
  removeDirtyEntry('nobody')
  assert.equal(seen.length, 0)
  removeDirtyEntry('a')
  assert.equal(getDirtySnapshot().dirty, false)
  assert.equal(seen.length, 1)
})

test('bad ids are ignored and a missing label falls back to a plain one', () => {
  for (const id of [undefined, null, '', 7, {}]) setDirtyEntry(id, { label: 'x', dirty: true })
  assert.equal(getDirtySnapshot().dirty, false)
  setDirtyEntry('a', { dirty: true })
  setDirtyEntry('b', { label: '   ', dirty: true })
  setDirtyEntry('c', { label: 'C', dirty: 'yes' })                            // 정확히 true 만 잃을 것이 있다는 뜻이다
  assert.deepEqual(getDirtySnapshot().items.map((i) => i.label), ['Unsaved work', 'Unsaved work'])
  setDirtyEntry('a')
  assert.deepEqual(getDirtySnapshot().items.map((i) => i.id), ['b'])
})

// ── 저장 · 버리기 ────────────────────────────────────────────────────────────────────────────────

test('saving runs every dirty entry in order and reports each one that did not save, without stopping at the first', async () => {
  const order = []
  setDirtyEntry('a', { label: 'A', dirty: true, save: async () => { order.push('a'); return true } })
  setDirtyEntry('skipped', { label: 'Clean', dirty: false, save: async () => { order.push('skipped'); return true } })
  setDirtyEntry('b', { label: 'B', dirty: true, save: async () => { order.push('b'); return false } })
  setDirtyEntry('c', { label: 'C', dirty: true, save: async () => { order.push('c'); return { ok: false, error: 'HTTP 409' } } })
  setDirtyEntry('d', { label: 'D', dirty: true, save: async () => { order.push('d'); throw new Error('network down') } })
  setDirtyEntry('e', { label: 'E', dirty: true, save: () => { order.push('e') } })          // 값 없이 끝나면 저장한 것이다
  const out = await saveDirty()
  assert.deepEqual(order, ['a', 'b', 'c', 'd', 'e'])
  assert.equal(out.ok, false)
  assert.deepEqual(out.failed, [
    { id: 'b', label: 'B', error: 'Not saved.' },
    { id: 'c', label: 'C', error: 'HTTP 409' },
    { id: 'd', label: 'D', error: 'network down' },
  ])
})

test('an entry that cannot save makes the whole save fail instead of being skipped', async () => {
  setDirtyEntry('a', { label: 'A', dirty: true, save })
  setDirtyEntry('form', { label: 'New agent', dirty: true })
  const out = await saveDirty()
  assert.equal(out.ok, false)
  assert.deepEqual(out.failed.map((f) => f.id), ['form'])
  setDirtyEntry('form', { label: 'New agent', dirty: false })
  assert.deepEqual(await saveDirty(), { ok: true, failed: [] })
  resetDirtyForTests()
  assert.deepEqual(await saveDirty(), { ok: true, failed: [] })              // 저장할 것이 없으면 성공이다
})

test('discarding tells only the dirty entries that asked to be told, and a failing cleanup does not stop the rest', async () => {
  const told = []
  setDirtyEntry('a', { label: 'A', dirty: true, discard: async () => { told.push('a') } })
  setDirtyEntry('clean', { label: 'Clean', dirty: false, discard: () => { told.push('clean') } })
  setDirtyEntry('bad', { label: 'Bad', dirty: true, discard: () => { throw new Error('boom') } })
  setDirtyEntry('plain', { label: 'Plain', dirty: true })
  setDirtyEntry('b', { label: 'B', dirty: true, discard: () => { told.push('b') } })
  assert.deepEqual(await discardDirty(), { ok: true })
  assert.deepEqual(told, ['a', 'b'])
})

// ── 셸의 물음에 대한 답 ──────────────────────────────────────────────────────────────────────────

test('the shell gets plain data: a list for a query, a result for a save, and null for a question it does not know', async () => {
  setDirtyEntry('studio', { label: 'Studio · Release', dirty: true, save })
  setDirtyEntry('form', { label: 'New agent', dirty: true })
  const query = await answerUnsaved('query')
  assert.deepEqual(query, { items: [
    { id: 'studio', label: 'Studio · Release', canSave: true },
    { id: 'form', label: 'New agent', canSave: false },
  ] })
  assert.doesNotThrow(() => JSON.stringify(query))
  const saved = await answerUnsaved('save')
  assert.deepEqual(saved, { ok: false, failed: [{ label: 'New agent', error: 'This cannot be saved from here.' }] })
  assert.ok(!('id' in saved.failed[0]))                                       // 셸에는 사람이 읽을 것만 간다
  assert.deepEqual(await answerUnsaved('discard'), { ok: true })
  assert.equal(await answerUnsaved('format-the-disk'), null)
  assert.equal(await answerUnsaved(undefined), null)
})

// ── beforeunload ─────────────────────────────────────────────────────────────────────────────────

function fakeWindow({ bridge = null } = {}) {
  const listeners = new Set()
  const win = {
    listeners,
    adds: 0,
    removes: 0,
    addEventListener(type, fn) { assert.equal(type, 'beforeunload'); this.adds += 1; listeners.add(fn) },
    removeEventListener(type, fn) { assert.equal(type, 'beforeunload'); this.removes += 1; listeners.delete(fn) },
    ...(bridge ? { nabla: { desktop: { unsaved: bridge } } } : {}),
  }
  return win
}
const fire = (win) => {
  const event = { prevented: false, returnValue: undefined, preventDefault() { this.prevented = true } }
  for (const fn of [...win.listeners]) fn(event)
  return event
}

test('beforeunload is attached only while something is unsaved, once, and asks the browser to confirm', () => {
  const win = fakeWindow()
  const off = installUnloadGuard(win)
  assert.equal(win.listeners.size, 0)                                         // 깨끗하면 달지 않는다
  setDirtyEntry('a', { label: 'A', dirty: true })
  assert.equal(win.listeners.size, 1)
  setDirtyEntry('b', { label: 'B', dirty: true })
  setDirtyEntry('a', { label: 'A again', dirty: true })
  assert.equal(win.adds, 1)                                                   // 항목이 늘어도 한 번만 건다
  const event = fire(win)
  assert.equal(event.prevented, true)
  assert.equal(event.returnValue, '')
  setDirtyEntry('a', { label: 'A', dirty: false })
  assert.equal(win.listeners.size, 1)                                         // b 가 남았다
  removeDirtyEntry('b')
  assert.equal(win.listeners.size, 0)
  assert.equal(fire(win).prevented, false)
  setDirtyEntry('a', { label: 'A', dirty: true })
  assert.equal(win.listeners.size, 1)
  off()
  assert.equal(win.listeners.size, 0)                                         // 해제하면 막음도 걷는다
  setDirtyEntry('c', { label: 'C', dirty: true })
  assert.equal(win.listeners.size, 0)
})

test('work that is already unsaved when the guard starts is protected at once', () => {
  setDirtyEntry('early', { label: 'Early', dirty: true })
  const win = fakeWindow()
  installUnloadGuard(win)
  assert.equal(win.listeners.size, 1)
})

test('in the desktop shell the same guard answers the shell, and leaves with it', async () => {
  const bridge = { handlers: [], unbound: 0, respond(handler) { this.handlers.push(handler); return () => { this.unbound += 1 } } }
  const win = fakeWindow({ bridge })
  const off = installUnloadGuard(win)
  assert.equal(bridge.handlers.length, 1)
  setDirtyEntry('studio', { label: 'Studio · Release', dirty: true, save })
  assert.deepEqual(await bridge.handlers[0]('query'), { items: [{ id: 'studio', label: 'Studio · Release', canSave: true }] })
  assert.equal(win.listeners.size, 1)                                         // 셸에서도 막음은 같다 - 셸이 will-prevent-unload 로 중재한다
  assert.deepEqual(await bridge.handlers[0]('save'), { ok: true, failed: [] })
  off()
  assert.equal(bridge.unbound, 1)
})

test('a missing or broken bridge never breaks the page', () => {
  assert.doesNotThrow(() => installUnloadGuard(fakeWindow()))
  assert.doesNotThrow(() => installUnloadGuard(fakeWindow({ bridge: {} })))
  assert.doesNotThrow(() => installUnloadGuard(fakeWindow({ bridge: { respond() { throw new Error('shell gone') } } })))
  const off = installUnloadGuard(fakeWindow({ bridge: { respond() { return undefined } } }))
  assert.doesNotThrow(off)
  assert.equal(typeof installUnloadGuard(null), 'function')                   // 창이 없는 환경(서버 렌더 · 시험)
})

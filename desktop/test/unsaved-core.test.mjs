// 저장하지 않은 작업 보호의 코어(D492) — 화면에 묻고 Save / Discard / Cancel 로 되묻는 순서를 electron 없이 가짜 의존성으로 잰다.
// 창 · IPC · 네이티브 대화상자의 접착은 `unsaved-glue.test.mjs` 가, 설치 순서 안의 자리는 `updater.test.mjs` 가 잰다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const core = require('../src/unsaved-core.js')
const { NO_PAGE } = core

const item = (id, label, canSave = true) => ({ id, label, canSave })
const studio = item('studio', 'Studio · Release squad')
const chat = item('chat', 'Chat message')
const form = item('form', 'New agent', false)

// 가짜 셸 — 부른 것을 순서대로 적는다. answers 는 물음 종류별 답(함수면 호출한 결과), pick 은 대화상자에서 누를 동작의 이름.
function rig({ answers = {}, pick = 'cancel', waits = { query: 40, save: 40, discard: 40 }, chooseFails = false } = {}) {
  const calls = []
  const specs = []
  const alerts = []
  const logs = []
  const signals = {}
  const guard = core.createUnsavedGuard({
    waits,
    log: { info: (...a) => logs.push(['info', ...a]), warn: (...a) => logs.push(['warn', ...a]), error: (...a) => logs.push(['error', ...a]) },
    ask: async (kind, signal) => {
      calls.push(kind)
      signals[kind] = signal
      const answer = answers[kind]
      return typeof answer === 'function' ? answer() : answer
    },
    choose: async (spec) => {
      calls.push('choose')
      specs.push(spec)
      if (chooseFails) throw new Error('no window')
      return spec.actions.indexOf(pick)
    },
    alert: async (spec) => { calls.push('alert'); alerts.push(spec) },
  })
  return { guard, calls, specs, alerts, logs, signals }
}

const never = () => new Promise(() => {})

// ── 화면이 보낸 글은 그대로 믿지 않는다 ─────────────────────────────────────────────────────────────

test('text from the window is flattened, clipped and never empty', () => {
  assert.equal(core.cleanText('  Squad\n\tname  ', 80, 'x'), 'Squad name')
  assert.equal(core.cleanText(`a${String.fromCharCode(0x202e)}b${String.fromCharCode(0x200b)}c${String.fromCharCode(0)}d`, 80, 'x'), 'a b c d')
  assert.equal(core.cleanText('x'.repeat(200), 20, 'x').length, 20)
  assert.ok(core.cleanText('x'.repeat(200), 20, 'x').endsWith('…'))
  assert.equal(core.cleanText('', 80, 'Unsaved work'), 'Unsaved work')
  assert.equal(core.cleanText(7, 80, 'Unsaved work'), 'Unsaved work')
  assert.equal(core.cleanText(null, 80, 'fallback'), 'fallback')
})

test('a report is read back into the known shape, and garbage reads as no answer', () => {
  assert.deepEqual(core.readReport(NO_PAGE), { items: [], extra: 0 })
  assert.equal(core.readReport(null), null)
  assert.equal(core.readReport('yes'), null)
  assert.equal(core.readReport({}), null)
  assert.equal(core.readReport({ items: 'studio' }), null)
  const out = core.readReport({ items: [studio, studio, { id: '', label: 'x' }, { id: 7 }, null, 'x', { id: 'a', label: 'A', canSave: 'yes' }] })
  assert.deepEqual(out.items.map((i) => i.id), ['studio', 'a'])           // 같은 id 는 한 번 · 꼴이 틀린 줄은 버린다
  assert.equal(out.items[1].canSave, false)                              // 정확히 true 만 저장할 수 있다
  const many = core.readReport({ items: Array.from({ length: core.MAX_ITEMS + 5 }, (_, i) => item(`i${i}`, `Item ${i}`)) })
  assert.equal(many.items.length, core.MAX_ITEMS)
  assert.equal(many.extra, 5)
  assert.equal(core.readReport({ items: [{ id: 'x'.repeat(65), label: 'long id' }] }).items.length, 0)
})

test('a save answer needs an explicit boolean; anything else is not saved', () => {
  assert.deepEqual(core.readSave(NO_PAGE), { ok: true, failed: [] })
  assert.deepEqual(core.readSave({ ok: true, failed: [] }), { ok: true, failed: [] })
  assert.deepEqual(core.readSave({ ok: false, failed: [{ label: 'Studio', error: 'HTTP 409' }, null] }).failed[0], { label: 'Studio', error: 'HTTP 409' })
  for (const raw of [null, undefined, 'ok', {}, { ok: 'yes' }, { error: 'boom' }]) assert.equal(core.readSave(raw).ok, false, String(raw))
})

// ── 대화상자 ─────────────────────────────────────────────────────────────────────────────────────

test('Save, Discard and Cancel are offered only when every item can be saved; the default is always the safe button', () => {
  const all = core.dialogFor('quit', { items: [studio, chat], extra: 0 })
  assert.deepEqual(all.buttons, ['Save', 'Discard', 'Cancel'])
  assert.deepEqual(all.actions, ['save', 'discard', 'cancel'])
  assert.equal(all.defaultId, 0)
  assert.equal(all.cancelId, 2)
  assert.match(all.detail, /• Studio · Release squad\n• Chat message/)
  assert.match(all.detail, /Quitting Nabla now would lose it\./)
  assert.match(all.detail, /Save keeps it, Discard throws it away, and Cancel goes back to Nabla\./)
  const some = core.dialogFor('quit', { items: [studio, form], extra: 0 })
  assert.deepEqual(some.buttons, ['Discard', 'Cancel'])
  assert.equal(some.defaultId, 1)                                         // Enter 가 버리지 않는다
  assert.equal(some.cancelId, 1)
  assert.match(some.detail, /Some of it cannot be saved from here/)
  assert.equal(all.type, 'warning')
  assert.equal(all.noLink, true)
})

test('the dialog names what the action would lose, and an update stays ready after Cancel', () => {
  const report = { items: [studio], extra: 0 }
  assert.match(core.dialogFor('close', report).detail, /Closing Nabla now would lose it\./)
  assert.match(core.dialogFor('reload', report).detail, /Reloading now would lose it\./)
  const update = core.dialogFor('update', report)
  assert.match(update.detail, /Installing the update restarts Nabla and would lose it\./)
  assert.match(update.detail, /Cancel goes back to Nabla and the update stays ready\./)
  assert.match(core.dialogFor('nonsense', report).detail, /Quitting Nabla now would lose it\./)       // 모르는 이유는 끝내기로 읽는다
})

test('a long list shows the first lines and counts the rest', () => {
  const items = Array.from({ length: 11 }, (_, i) => item(`i${i}`, `Item ${i}`))
  const spec = core.dialogFor('quit', { items, extra: 2 })
  const lines = spec.detail.split('\n').filter((l) => l.startsWith('• '))
  assert.equal(lines.length, core.SHOWN_ITEMS + 1)
  assert.equal(lines.at(-1), '• and 5 more')                              // 11 - 8 + 2
})

// ── 순서 ─────────────────────────────────────────────────────────────────────────────────────────

test('with nothing to lose it asks the window once and shows no dialog', async () => {
  const r = rig({ answers: { query: { items: [] } } })
  const out = await r.guard.check('quit')
  assert.deepEqual([out.proceed, out.outcome], [true, 'clean'])
  assert.deepEqual(r.calls, ['query'])
  await out.finish()
  assert.deepEqual(r.calls, ['query'])                                    // 정리할 것도 없다
  const gone = rig({ answers: { query: NO_PAGE } })
  assert.equal((await gone.guard.check('update')).outcome, 'clean')       // 상태 창뿐이면 지킬 작업도 없다
})

test('Cancel leaves everything as it is', async () => {
  for (const reason of core.REASONS) {
    const r = rig({ answers: { query: { items: [studio] } }, pick: 'cancel' })
    const out = await r.guard.check(reason)
    assert.deepEqual([out.proceed, out.outcome], [false, 'cancelled'], reason)
    assert.deepEqual(r.calls, ['query', 'choose'], reason)               // 저장도 정리도 시키지 않았다
    await out.finish()
    assert.deepEqual(r.calls, ['query', 'choose'], reason)
  }
  const refused = await rig({ answers: { query: { items: [studio] } }, pick: 'cancel' }).guard.check('update')
  assert.equal(refused.reason, core.KEPT_OPEN)
})

test('Discard lets the caller go on, but nothing is thrown away until finish is called', async () => {
  const r = rig({ answers: { query: { items: [studio, chat] }, discard: { ok: true } }, pick: 'discard' })
  const out = await r.guard.check('close')
  assert.deepEqual([out.proceed, out.outcome], [true, 'discarded'])
  assert.deepEqual(r.calls, ['query', 'choose'])                          // 뒤의 확인에서 취소해도 아무것도 버려지지 않았다
  await out.finish()
  assert.deepEqual(r.calls, ['query', 'choose', 'discard'])
})

test('a discard the window never answers does not hold the caller back', async () => {
  const r = rig({ answers: { query: { items: [studio] }, discard: never }, pick: 'discard' })
  const out = await r.guard.check('quit')
  const started = Date.now()
  await out.finish()
  assert.ok(Date.now() - started < 1000)
  assert.ok(r.signals.discard.aborted, 'the pending question is withdrawn')
  assert.ok(r.logs.some((l) => l[0] === 'warn'))
})

test('Save asks the window to save, and only a clean save lets the caller go on', async () => {
  const r = rig({ answers: { query: { items: [studio, chat] }, save: { ok: true, failed: [] } }, pick: 'save' })
  const out = await r.guard.check('update')
  assert.deepEqual([out.proceed, out.outcome], [true, 'saved'])
  assert.deepEqual(r.calls, ['query', 'choose', 'save'])
  await out.finish()
  assert.deepEqual(r.calls, ['query', 'choose', 'save'])                  // 저장한 것은 정리할 것이 없다
})

test('a save that fails, times out or comes back unreadable keeps Nabla open and says so', async () => {
  const answers = [
    { ok: false, failed: [{ label: 'Studio · Release squad', error: 'HTTP 409: changed elsewhere' }] },
    never,
    () => { throw new Error('window closed') },
    'saved',
  ]
  for (const save of answers) {
    const r = rig({ answers: { query: { items: [studio] }, save }, pick: 'save' })
    const out = await r.guard.check('quit')
    assert.deepEqual([out.proceed, out.outcome, out.reason], [false, 'not-saved', core.NOT_SAVED])
    assert.deepEqual(r.calls, ['query', 'choose', 'save', 'alert'])
    assert.equal(r.alerts[0].type, 'error')
    assert.deepEqual(r.alerts[0].buttons, ['OK'])
  }
  const named = rig({ answers: { query: { items: [studio] }, save: { ok: false, failed: [{ label: 'Studio', error: 'HTTP 409' }] } }, pick: 'save' })
  await named.guard.check('quit')
  assert.match(named.alerts[0].detail, /• Studio: HTTP 409/)
})

// ── 화면이 답하지 않을 때 ─────────────────────────────────────────────────────────────────────────

test('a window that never answers cannot hold quitting or reloading, but does hold an update', async () => {
  for (const reason of ['close', 'quit', 'reload']) {
    const r = rig({ answers: { query: never } })
    const started = Date.now()
    const out = await r.guard.check(reason)
    assert.deepEqual([out.proceed, out.outcome], [true, 'unreachable'], reason)
    assert.ok(Date.now() - started < 1000, reason)
    assert.deepEqual(r.calls, ['query'], reason)                         // 대화상자도 띄우지 않는다 - 무엇을 잃는지 모른다
    assert.ok(r.signals.query.aborted, 'the pending question is withdrawn')
  }
  const update = rig({ answers: { query: never } })
  const out = await update.guard.check('update')
  assert.deepEqual([out.proceed, out.outcome, out.reason], [false, 'unreachable', core.UNREACHABLE])
})

test('an unreadable or failing answer is treated like no answer', async () => {
  for (const query of ['yes', { items: 'no' }, null, () => { throw new Error('boom') }]) {
    const quit = await rig({ answers: { query } }).guard.check('quit')
    assert.deepEqual([quit.proceed, quit.outcome], [true, 'unreachable'], String(query))
    const update = await rig({ answers: { query } }).guard.check('update')
    assert.deepEqual([update.proceed, update.outcome], [false, 'unreachable'], String(query))
  }
})

test('a dialog that cannot be shown keeps Nabla open instead of throwing the work away', async () => {
  const r = rig({ answers: { query: { items: [studio] } }, chooseFails: true })
  const out = await r.guard.check('quit')
  assert.deepEqual([out.proceed, out.outcome], [false, 'cancelled'])
})

// ── 겹치는 물음 ──────────────────────────────────────────────────────────────────────────────────

test('questions are asked one at a time, each after the previous one has been answered', async () => {
  const order = []
  let release
  const gate = new Promise((resolve) => { release = resolve })
  const guard = core.createUnsavedGuard({
    waits: { query: 500, save: 500, discard: 500 },
    ask: async (kind) => { order.push(`ask:${kind}`); return { items: [studio] } },
    choose: async (spec) => { order.push('choose:start'); await gate; order.push('choose:end'); return spec.actions.indexOf('cancel') },
    alert: async () => {},
  })
  const first = guard.check('close')
  const second = guard.check('update')
  for (let i = 0; i < 5; i++) await new Promise((resolve) => setImmediate(resolve))
  assert.deepEqual(order, ['ask:query', 'choose:start'])                  // 둘째는 첫째의 대화상자가 닫힐 때까지 묻지도 않는다
  release()
  await Promise.all([first, second])
  assert.deepEqual(order, ['ask:query', 'choose:start', 'choose:end', 'ask:query', 'choose:start', 'choose:end'])
})

test('one failing question does not block the next one', async () => {
  let n = 0
  const guard = core.createUnsavedGuard({
    waits: { query: 30, save: 30, discard: 30 },
    ask: async () => { n += 1; if (n === 1) throw new Error('boom'); return { items: [] } },
    choose: async () => 0,
    alert: async () => {},
  })
  assert.equal((await guard.check('quit')).outcome, 'unreachable')
  assert.equal((await guard.check('quit')).outcome, 'clean')
})

// ── 로그 ─────────────────────────────────────────────────────────────────────────────────────────

test('logs carry counts and the chosen action, never the labels the window sent', async () => {
  const secret = 'Quarterly plan for Acme'
  const r = rig({ answers: { query: { items: [item('s', secret)] }, save: { ok: false, failed: [{ label: secret, error: secret }] } }, pick: 'save' })
  await r.guard.check('quit')
  const logged = JSON.stringify(r.logs)
  assert.ok(!logged.includes(secret), logged)
  assert.ok(r.logs.some((l) => l[0] === 'info' && l[2] && l[2].action === 'save' && l[2].items === 1))
})

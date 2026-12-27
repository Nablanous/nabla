// 저장하지 않은 작업 보호의 접착층(D492) — 진짜 `unsaved.js` 를 가짜 electron 위에서 잰다(`Module._load` 를 가로채 `require('electron')` 이 가짜를 받는다 -
// 이 파일의 프로세스에만 걸린다). 순서와 정책은 `unsaved-core.test.mjs` 가 재고, 여기서는 접착을 잰다: IPC 한 쌍의 문 · 낸 물음의 id 로만 받는 답 · 접어 둔
// 물음의 정리 · 앱 문서가 아닐 때의 침묵 · 최소화된 창의 복원 · beforeunload 가 막았을 때의 중재(끝내기 · 업데이트면 보내고, 새로고침이면 묻고, 허락은 한 번).
import assert from 'node:assert/strict'
import Module, { createRequire } from 'node:module'
import { after, test } from 'node:test'

const require = createRequire(import.meta.url)
const GLUE = require.resolve('../src/unsaved.js')
const APP_URL = 'http://127.0.0.1:47219/'

let fakes = null
const realLoad = Module._load
Module._load = function patched(request, ...rest) {
  if (fakes && request === 'electron') return fakes
  return realLoad.call(this, request, ...rest)
}
after(() => { Module._load = realLoad })

const tick = () => new Promise((resolve) => setImmediate(resolve))
async function until(what, predicate, ms = 3000) {
  const end = Date.now() + ms
  while (Date.now() < end) {
    if (predicate()) return
    await tick()
  }
  assert.fail(`timed out waiting for ${what}`)
}

const studio = { id: 'studio', label: 'Studio · Release squad', canSave: true }
const chat = { id: 'chat', label: 'Chat message', canSave: true }

// 가짜 셸 한 벌. answer(kind, request) 는 창이 물음에 하는 답(undefined 면 답하지 않는다) - 부른 순서대로 requests 에 쌓인다.
// pick 은 대화상자에서 누를 동작의 이름이다(버튼 글자로 찾는다).
function rig({ url = APP_URL, minimized = false, answers = {}, pick = 'Cancel', leaving = false, sendError = null, waits = { query: 80, save: 80, discard: 80 } } = {}) {
  const state = { url, minimized, leaving, destroyed: false }
  const handlers = new Map()
  const requests = []
  const dialogs = []
  const events = []
  const reloads = []
  const window = {
    isDestroyed: () => state.destroyed,
    isMinimized: () => state.minimized,
    restore: () => { events.push('restore'); state.minimized = false },
    show: () => events.push('show'),
    webContents: {
      isDestroyed: () => state.destroyed,
      getURL: () => state.url,
      reload: () => reloads.push('reload'),
    },
  }
  fakes = {
    dialog: {
      showMessageBox: async (parent, options) => {
        events.push('dialog')
        dialogs.push({ parent, options })
        return { response: options.buttons.indexOf(typeof pick === 'function' ? pick(options) : pick) }
      },
    },
    ipcMain: { handle: (channel, fn) => handlers.set(channel, fn) },
  }
  delete require.cache[GLUE]
  const { createUnsaved, CHANNELS } = require(GLUE)
  let unsaved = null
  const invoke = (payload, trusted = true) => handlers.get(CHANNELS.answer)({ trusted }, payload)
  const send = (channel, payload) => {
    requests.push({ channel, payload })
    if (sendError) throw sendError
    const answer = answers[payload.kind]
    if (answer === undefined) return
    Promise.resolve().then(async () => {
      const value = typeof answer === 'function' ? await answer(payload) : answer
      if (value !== undefined) invoke({ id: payload.id, kind: payload.kind, answer: value })
    })
  }
  unsaved = createUnsaved({
    log: { info: () => {}, warn: () => {}, error: (...a) => events.push(['error', ...a]) },
    getWindow: () => window,
    isAppSender: (event) => Boolean(event && event.trusted === true),
    isAppDocument: (u) => u === APP_URL,
    send,
    isLeaving: () => state.leaving,
    waits,
  })
  return { unsaved, state, handlers, requests, dialogs, events, reloads, window, CHANNELS, invoke }
}

const kinds = (r) => r.requests.map((q) => q.payload.kind)

test('the question goes to the app document with an id and a kind, nothing else, and the answer comes back by that id', async () => {
  const r = rig({ answers: { query: { items: [studio, chat] }, discard: { ok: true } }, pick: 'Discard' })
  const verdict = await r.unsaved.check('quit')
  assert.deepEqual([verdict.proceed, verdict.outcome], [true, 'discarded'])
  assert.deepEqual(kinds(r), ['query'])                                        // Discard 는 정리를 시키지 않고 돌려준다
  assert.equal(r.requests[0].channel, 'unsaved:request')
  assert.deepEqual(Object.keys(r.requests[0].payload).sort(), ['id', 'kind'])  // 셸은 화면에 이 둘만 보낸다
  assert.match(r.requests[0].payload.id, /^[0-9a-f-]{36}$/)
  assert.equal(r.dialogs.length, 1)
  assert.equal(r.dialogs[0].parent, r.window)                                  // 대화상자는 앱 창에 붙는다
  assert.deepEqual(r.dialogs[0].options.buttons, ['Save', 'Discard', 'Cancel'])
  await verdict.finish()
  assert.deepEqual(kinds(r), ['query', 'discard'])
  assert.equal(r.unsaved.pendingCount(), 0)
})

test('Save asks the window to save and hands over only on a clean answer', async () => {
  const ok = rig({ answers: { query: { items: [studio] }, save: { ok: true, failed: [] } }, pick: 'Save' })
  assert.deepEqual((await ok.unsaved.check('close')).outcome, 'saved')
  assert.deepEqual(kinds(ok), ['query', 'save'])
  const bad = rig({ answers: { query: { items: [studio] }, save: { ok: false, failed: [{ label: 'Studio', error: 'HTTP 409' }] } }, pick: (o) => (o.buttons.includes('Save') ? 'Save' : 'OK') })
  const verdict = await bad.unsaved.check('close')
  assert.deepEqual([verdict.proceed, verdict.outcome], [false, 'not-saved'])
  assert.deepEqual(bad.dialogs.map((d) => d.options.type), ['warning', 'error'])      // 저장 실패를 알리는 두 번째 창
})

test('only the app document may answer, and only the question that was asked, once', async () => {
  const r = rig()
  const asked = r.unsaved.check('quit')
  await until('the question', () => r.requests.length === 1)
  const { id } = r.requests[0].payload
  assert.throws(() => r.invoke({ id, kind: 'query', answer: { items: [] } }, false), /not allowed/)       // 낯선 문서
  assert.equal(r.unsaved.pendingCount(), 1)                                                          // 거절된 답은 물음을 풀지 않는다
  assert.equal(await r.invoke({ id: 'made-up', kind: 'query', answer: { items: [] } }), false)       // 지어낸 id
  assert.equal(await r.invoke({ id, kind: 'save', answer: { ok: true } }), false)                    // 다른 종류의 답
  assert.equal(await r.invoke({ id, kind: 'query', answer: { items: [] } }), true)
  assert.equal(await r.invoke({ id, kind: 'query', answer: { items: [studio] } }), false)            // 같은 물음에 두 번 답하지 못한다
  assert.equal((await asked).outcome, 'clean')
  assert.equal(await r.invoke(null), false)
  assert.equal(await r.invoke({ id: 7, kind: 'query' }), false)
})

test('a window that does not answer is given up on, and the withdrawn question can no longer be answered', async () => {
  const quit = rig({ waits: { query: 30, save: 30, discard: 30 } })
  const verdict = await quit.unsaved.check('quit')
  assert.deepEqual([verdict.proceed, verdict.outcome], [true, 'unreachable'])
  assert.equal(quit.unsaved.pendingCount(), 0)
  assert.equal(await quit.invoke({ id: quit.requests[0].payload.id, kind: 'query', answer: { items: [studio] } }), false)
  assert.equal(quit.dialogs.length, 0)
  const update = rig({ waits: { query: 30, save: 30, discard: 30 } })
  assert.deepEqual((await update.unsaved.check('update')).proceed, false)                            // 업데이트는 모르는 채 재시작하지 않는다
})

test('a failed IPC send forgets the pending question immediately and rejects a late answer', async () => {
  const r = rig({ sendError: new Error('Object has been destroyed') })
  const verdict = await r.unsaved.check('update')
  assert.deepEqual([verdict.proceed, verdict.outcome], [false, 'unreachable'])
  assert.equal(r.unsaved.pendingCount(), 0)
  const { id, kind } = r.requests[0].payload
  assert.equal(r.invoke({ id, kind, answer: { items: [] } }), false)
  await r.unsaved.check('quit')
  assert.equal(r.unsaved.pendingCount(), 0)
})

test('without an app document there is nothing to ask: the status window, a missing window and a destroyed one', async () => {
  const status = rig({ url: 'data:text/html;charset=utf-8,Starting' })
  assert.equal((await status.unsaved.check('update')).outcome, 'clean')
  assert.deepEqual(status.requests, [])
  const other = rig({ url: 'https://example.com/' })
  assert.equal((await other.unsaved.check('quit')).outcome, 'clean')
  assert.deepEqual(other.requests, [])
  const gone = rig()
  gone.state.destroyed = true
  assert.equal((await gone.unsaved.check('quit')).outcome, 'clean')
  assert.deepEqual(gone.requests, [])
})

test('a minimised window is brought back before the dialog so it cannot wait unseen', async () => {
  const r = rig({ minimized: true, answers: { query: { items: [studio] } }, pick: 'Cancel' })
  await r.unsaved.check('update')
  assert.deepEqual(r.events.filter((e) => typeof e === 'string'), ['restore', 'show', 'dialog'])
})

// ── beforeunload 가 막았을 때 ─────────────────────────────────────────────────────────────────────

const unloadEvent = () => ({ prevented: 0, preventDefault() { this.prevented += 1 } })

test('an unload blocked while Nabla is already leaving is let through without a question', async () => {
  const r = rig({ leaving: true, answers: { query: { items: [studio] } } })
  const event = unloadEvent()
  r.unsaved.onPreventUnload(event)
  assert.equal(event.prevented, 1)
  await tick()
  assert.deepEqual(r.requests, [])
  assert.deepEqual(r.dialogs, [])
})

test('an unload nobody asked about is held and asked once; Cancel keeps the page, and a second block does not stack a dialog', async () => {
  const r = rig({ answers: { query: { items: [studio] } }, pick: 'Cancel' })
  const first = unloadEvent()
  const second = unloadEvent()
  r.unsaved.onPreventUnload(first)
  r.unsaved.onPreventUnload(second)                                           // 묻는 동안 또 막혔다
  await until('the dialog', () => r.dialogs.length === 1)
  await until('the question to settle', () => r.events.filter((e) => e === 'dialog').length === 1)
  for (let i = 0; i < 5; i++) await tick()
  assert.equal(first.prevented + second.prevented, 0)                         // 막힌 채로 둔다
  assert.equal(r.dialogs.length, 1)
  assert.deepEqual(r.reloads, [])
  assert.match(r.dialogs[0].options.detail, /Reloading now would lose it\./)
})

test('choosing Discard for a reload tears down what was discarded, then reloads once, and lets only that reload through', async () => {
  const r = rig({ answers: { query: { items: [studio] }, discard: { ok: true } }, pick: 'Discard' })
  const real = Date.now
  let clock = real()
  Date.now = () => clock
  try {
    r.unsaved.onPreventUnload(unloadEvent())
    await until('the reload', () => r.reloads.length === 1)
    assert.deepEqual(kinds(r), ['query', 'discard'])                          // 정리가 새로고침보다 먼저다
    const allowed = unloadEvent()
    r.unsaved.onPreventUnload(allowed)                                        // 그 새로고침이 일으킨 beforeunload
    assert.equal(allowed.prevented, 1)
    const next = unloadEvent()
    r.unsaved.onPreventUnload(next)                                           // 허락은 그 새로고침 하나의 것이다 - 바로 다음 떠남은 다시 묻는다
    await until('a new question', () => r.dialogs.length === 2)
    assert.equal(next.prevented, 0)
  } finally {
    Date.now = real
  }
})

test('choosing Save for a reload saves first; a failed save reloads nothing', async () => {
  const saved = rig({ answers: { query: { items: [studio] }, save: { ok: true, failed: [] } }, pick: 'Save' })
  saved.unsaved.onPreventUnload(unloadEvent())
  await until('the reload', () => saved.reloads.length === 1)
  assert.deepEqual(kinds(saved), ['query', 'save'])
  const failed = rig({ answers: { query: { items: [studio] }, save: { ok: false, failed: [] } }, pick: (o) => (o.buttons.includes('Save') ? 'Save' : 'OK') })
  failed.unsaved.onPreventUnload(unloadEvent())
  await until('the failure notice', () => failed.dialogs.length === 2)
  for (let i = 0; i < 5; i++) await tick()
  assert.deepEqual(failed.reloads, [])
})

test('a reload that was allowed but never raised the block does not leave the door open', async () => {
  const r = rig({ answers: { query: { items: [studio] }, discard: { ok: true } }, pick: 'Discard' })
  const real = Date.now
  let clock = real()
  Date.now = () => clock
  try {
    r.unsaved.onPreventUnload(unloadEvent())
    await until('the reload', () => r.reloads.length === 1)                  // 사람이 허락했고 새로고침을 불렀지만 페이지가 막지 않았다(제스처가 없는 페이지 등)
    clock += 6_000
    const late = unloadEvent()
    r.unsaved.onPreventUnload(late)
    await until('a new question', () => r.dialogs.length === 2)
    assert.equal(late.prevented, 0)                                           // 허락은 5초 뒤에 닫혔다
  } finally {
    Date.now = real
  }
})

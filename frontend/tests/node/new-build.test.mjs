// 새로 지은 화면으로 바꾸기(D758, src/lib/newBuild.js) - 가짜 창으로 잰다
import test from 'node:test'
import assert from 'node:assert/strict'
import { removeDirtyEntry, setDirtyEntry } from '../../src/lib/dirtyState.js'
import { installNewBuildReload } from '../../src/lib/newBuild.js'

const page = (entry) => `<!doctype html><html><head><script>theme()</script><script type="module" crossorigin src="${entry}"></script></head></html>`
const NEWER = page('/assets/index-bbbb.js')

function tab(entry = '/assets/index-aaaa.js', win = {}) {
  const state = { now: 0, served: page('/assets/index-aaaa.js'), ok: true, asked: 0, reloads: 0, visible: true, open: null, focused: null }
  const on = {}
  const listen = (name, fn) => { (on[name] ??= []).push(fn) }
  installNewBuildReload({
    document: {
      get visibilityState() { return state.visible ? 'visible' : 'hidden' },
      get activeElement() { return state.focused },
      querySelector: (selector) => (selector.startsWith('script') ? entry && { getAttribute: () => entry }
        : selector.split(', ').includes(state.open) ? {} : null),
      addEventListener: listen,
    },
    performance: { now: () => state.now },
    fetch: async (url, options) => {
      assert.deepEqual([url, options.cache], ['/', 'no-store'])
      state.asked += 1
      if (state.served === null) throw new TypeError('Failed to fetch')
      const served = state.served
      return { ok: state.ok, text: async () => { state.during?.(); return served } }
    },
    location: { reload: () => { state.reloads += 1 } },
    addEventListener: listen,
    ...win,
  })
  // 창으로 돌아오면 브라우저는 두 사건을 함께 낸다
  const back = async (after = 60_000) => {
    state.now += after
    for (const name of ['visibilitychange', 'focus']) for (const fn of on[name] ?? []) await fn()
  }
  const partGone = async () => { for (const fn of on['vite:preloadError'] ?? []) await fn() }
  return { state, back, partGone }
}

test('coming back to a tab moves it to the bundle the server now sends', async () => {
  const { state, back } = tab()
  await back()
  assert.deepEqual([state.asked, state.reloads], [1, 0], 'one question for both events, and the same bundle stays')
  state.served = NEWER
  await back(1_000)
  assert.deepEqual([state.asked, state.reloads], [1, 0], 'asked a moment ago')
  await back(5_000)
  assert.equal(state.reloads, 1)
})

test('a tab follows the server to the dev server too', async () => {
  const { state, back } = tab()
  state.served = '<html><head><script type="module">import "/@react-refresh"</script><script type="module" src="/@vite/client"></script>'
    + '<script type="module" src="/src/main.jsx?t=1"></script></head></html>'
  await back()
  assert.equal(state.reloads, 1)
})

test('a hidden tab, a restarting server and any other page leave the tab alone', async () => {
  const { state, back } = tab()
  state.visible = false
  await back()
  assert.equal(state.asked, 0)
  state.visible = true
  state.served = null
  await back()
  for (const other of ['<html><body>Sign in</body></html>', page('/other/index.js'), '<script type="module" src="/@vite/client"></script>']) {
    state.served = other
    await back()
  }
  Object.assign(state, { served: NEWER, ok: false })
  await back()
  assert.deepEqual([state.asked, state.reloads], [5, 0])
})

test('work in progress waits for the next return', async () => {
  const { state, back } = tab()
  state.served = NEWER
  const waits = async (why, start, end) => {
    start()
    await back()
    assert.equal(state.reloads, 0, why)
    end()
  }
  await waits('unsaved work', () => setDirtyEntry('editor', { label: 'Studio', dirty: true }), () => removeDirtyEntry('editor'))
  for (const open of ['[aria-modal="true"]', '[role="dialog"]', '[role="alertdialog"]', '.inline-panel']) {
    await waits(`an open ${open}`, () => { state.open = open }, () => { state.open = null })
  }
  for (const field of [{ isContentEditable: true, textContent: 'half a sentence' }, { value: 'a search' }]) {
    await waits('text in the focused field', () => { state.focused = field }, () => { state.focused = null })
  }
  await waits('a window opened while the page was read', () => { state.during = () => { state.open = '[role="dialog"]' } },
    () => { Object.assign(state, { during: null, open: null, focused: { isContentEditable: true, textContent: ' ' } }) })
  await back()
  assert.equal(state.reloads, 1)
})

test('a tab that was never left asks when a part of it is gone, even a moment after the last question', async () => {
  const { state, back, partGone } = tab()
  await back()
  await partGone()
  assert.deepEqual([state.asked, state.reloads], [2, 0], 'the same bundle: the read failed for another reason')
  Object.assign(state, { served: NEWER, open: '[role="dialog"]' })
  await partGone()
  assert.equal(state.reloads, 0, 'an open window keeps its work')
  state.open = null
  await partGone()
  assert.deepEqual([state.asked, state.reloads], [4, 1])
})

test('the dev server reloads its own tabs, and the desktop app moves as a whole', async () => {
  for (const { state, back } of [tab(null), tab(undefined, { nabla: { desktop: {} } })]) {
    state.served = NEWER
    await back()
    assert.equal(state.asked, 0)
  }
})

import test from 'node:test'
import assert from 'node:assert/strict'
import { intervalWhileVisible, pollWhileVisible } from '../../src/lib/visiblePoll.js'
import { keepClear } from '../../src/lib/toastSpot.js'

function fakeEnv(vis = 'visible') {
  const prev = { document: globalThis.document, window: globalThis.window, performance: globalThis.performance,
    setInterval: globalThis.setInterval, clearInterval: globalThis.clearInterval, setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout }
  let now = 1000, id = 1, efp = 0
  const iv = new Map(), to = new Map(), dl = new Set()
  globalThis.setInterval = (fn, ms) => { const k = id++; iv.set(k, { k, fn, ms, at: now + ms }); return k }
  globalThis.clearInterval = (k) => iv.delete(k)
  globalThis.setTimeout = (fn, ms = 0) => { const k = id++; to.set(k, { k, fn, at: now + ms }); return k }
  globalThis.clearTimeout = (k) => to.delete(k)
  globalThis.performance = { now: () => now }
  globalThis.window = { innerWidth: 1000, innerHeight: 700, addEventListener() {}, removeEventListener() {} }
  globalThis.document = {
    get visibilityState() { return vis },
    addEventListener(e, fn) { if (e === 'visibilitychange') dl.add(fn) },
    removeEventListener(e, fn) { if (e === 'visibilitychange') dl.delete(fn) },
    elementFromPoint() { efp += 1; return null },
  }
  const setVis = (v) => { vis = v; for (const fn of [...dl]) fn() }
  const advance = async (ms) => {
    const end = now + ms
    while (true) {
      for (let k = 0; k < 5; k += 1) await Promise.resolve()
      let best = null
      for (const t of to.values()) if (t.at <= end && (!best || t.at < best.at)) best = { kind: 't', t, at: t.at }
      for (const i of iv.values()) if (i.at <= end && (!best || i.at < best.at)) best = { kind: 'i', i, at: i.at }
      if (!best) { now = end; break }
      now = best.at
      if (best.kind === 't') { to.delete(best.t.k); best.t.fn() } else { best.i.at = now + best.i.ms; best.i.fn() }
    }
  }
  return { iv, to, setVis, advance, efp: () => efp, resetEfp: () => { efp = 0 }, restore: () => Object.assign(globalThis, prev) }
}

test('visiblePoll clears timers while hidden and toastSpot skips hit-testing while hidden', async () => {
  const env = fakeEnv('visible')
  try {
    let ticks = 0, loads = 0
    const stopIv = intervalWhileVisible(() => { ticks += 1 }, 1000)
    const stopPl = pollWhileVisible(() => { loads += 1 }, 1000)
    const stopToast = keepClear({ offsetWidth: 240, offsetHeight: 40, style: {}, matches: () => false })
    await env.advance(2500); assert.equal(ticks, 2); assert.equal(loads, 3); assert.ok(env.efp() > 0)
    env.setVis('hidden'); env.resetEfp(); assert.equal(env.iv.size, 0); assert.equal(env.to.size, 0)
    await env.advance(10_000); assert.equal(ticks, 2); assert.equal(loads, 3); assert.equal(env.efp(), 0)
    env.setVis('visible'); for (let k = 0; k < 5; k += 1) await Promise.resolve()
    assert.equal(ticks, 3); assert.equal(loads, 4); assert.ok(env.efp() > 0)
    stopIv(); stopPl(); stopToast(); assert.equal(env.iv.size, 0); assert.equal(env.to.size, 0)
  } finally { env.restore() }
})

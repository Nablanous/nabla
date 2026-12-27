// 셸이 보는 채팅 엔진(D659) — 감독이 쓰는 `<데이터 뿌리>\engine.json` 읽기, 엔진 층의 판, 업데이트 설치 앞의 PID 기다림 판정. `node --test desktop/test`.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const engine = require('../src/engine.js')

// 감독(`chat_engine_supervisor._ready`)이 쓰는 꼴 그대로
const STATE = { pid: 4321, port: 47221, origin: 'http://127.0.0.1:47221', version: '0.1.9-nabla.8c4509ba59b8519e2b11f764d9754a60b782085c',
  home: 'C:\\Users\\someone\\AppData\\Local\\Nabla\\engine', started: 1763370000.5 }

test('the state file gives the engine origin, pid and start time exactly in the shape the supervisor writes', () => {
  assert.deepEqual(engine.parseState(JSON.stringify(STATE)), { origin: 'http://127.0.0.1:47221', port: 47221, pid: 4321, started: 1763370000.5 })
  assert.deepEqual(engine.parseState(JSON.stringify({ ...STATE, pid: null })),
    { origin: 'http://127.0.0.1:47221', port: 47221, pid: null, started: 1763370000.5 })
  assert.deepEqual(engine.parseState(JSON.stringify({ origin: 'http://127.0.0.1:47231' })),
    { origin: 'http://127.0.0.1:47231', port: 47231, pid: null, started: null })
  // 시작 시각은 감독이 OS 에서 잰 epoch 초다 - 못 쟀거나(null) 꼴이 틀리면 모르는 것이다(그 PID 를 끝내는 쪽이 신원을 가릴 수 없다)
  for (const odd of [null, '1763370000.5', 0, -1, true, [1763370000.5]]) {
    assert.equal(engine.parseState(JSON.stringify({ ...STATE, started: odd })).started, null, JSON.stringify(odd))
  }
})

test('anything else in the state file reads as no engine', () => {
  for (const bad of [
    '', 'not json', '[]', 'null', '7', JSON.stringify({ ...STATE, origin: null }),
    JSON.stringify({ ...STATE, origin: 'http://localhost:47221' }),          // 감독은 127.0.0.1 하나에만 묶는다
    JSON.stringify({ ...STATE, origin: 'https://127.0.0.1:47221' }),
    JSON.stringify({ ...STATE, origin: 'http://127.0.0.1:47221/' }),
    JSON.stringify({ ...STATE, origin: 'http://127.0.0.1:0' }),
    JSON.stringify({ ...STATE, origin: 'http://127.0.0.1:70000' }),
    JSON.stringify({ ...STATE, origin: 'http://example.com:47221' }),
    JSON.stringify({ ...STATE, port: 47231 }),                                // 출처와 포트가 어긋난다
    'x'.repeat(70_000),
  ]) assert.equal(engine.parseState(bad), null, bad.slice(0, 80))
  assert.equal(engine.parseState(JSON.stringify({ ...STATE, pid: -1 })).pid, null)
  assert.equal(engine.parseState(JSON.stringify({ ...STATE, pid: 1.5 })).pid, null)
  assert.equal(engine.parseState(undefined), null)
})

test('the origin is cached for a moment, and a fresh read sees the file the supervisor just wrote or removed', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-state-'))
  let clock = 1000
  let reads = 0
  const realRead = (file) => { reads++; return fs.readFileSync(file, 'utf8') }
  try {
    const state = engine.createEngineState({ root, ttlMs: 500, now: () => clock, readFile: realRead })
    assert.equal(state.file, path.join(root, 'engine.json'))
    assert.equal(state.origin(), null)                                        // 엔진이 아직 준비되지 않았다(파일 없음)
    fs.writeFileSync(path.join(root, 'engine.json'), JSON.stringify(STATE))
    assert.equal(state.origin(), null)                                        // 상한 안에서는 앞서 읽은 값
    assert.equal(state.origin({ fresh: true }), STATE.origin)
    assert.equal(reads, 2)
    clock += 499
    assert.equal(state.origin(), STATE.origin)
    assert.equal(reads, 2)
    fs.rmSync(path.join(root, 'engine.json'))                                 // 감독이 멈추며 지웠다
    clock += 1
    assert.equal(state.origin(), null)
    assert.equal(reads, 3)
    fs.writeFileSync(path.join(root, 'engine.json'), JSON.stringify({ ...STATE, pid: 99 }))
    assert.equal(state.pid(), 99)                                             // PID 는 늘 새로 읽는다
    // 신원(PID 와 시작 시각)도 늘 새로 읽는다 - 한 번 읽은 파일의 두 칸이다. PID 가 없으면 신원도 없다
    assert.deepEqual(state.identity(), { pid: 99, started: STATE.started })
    fs.writeFileSync(path.join(root, 'engine.json'), JSON.stringify({ origin: STATE.origin, pid: 77 }))
    assert.deepEqual(state.identity(), { pid: 77, started: null })
    fs.writeFileSync(path.join(root, 'engine.json'), JSON.stringify({ origin: STATE.origin, started: STATE.started }))
    assert.equal(state.identity(), null)
    fs.rmSync(path.join(root, 'engine.json'))
    assert.equal(state.identity(), null)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('the shipped engine version comes from the layer manifest', () => {
  const layer = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-layer-'))
  try {
    assert.equal(engine.layerVersion(null), null)
    assert.equal(engine.layerVersion(layer), null)                            // 매니페스트가 없다
    const write = (doc) => fs.writeFileSync(path.join(layer, '.nabla-engine.json'), typeof doc === 'string' ? doc : JSON.stringify(doc))
    write({ schema: 1, version: STATE.version, files: {} })
    assert.equal(engine.layerVersion(layer), STATE.version)
    for (const bad of [{ version: '' }, { version: 7 }, { version: 'a b' }, { version: 'x'.repeat(201) }, { version: '<script>' }, '{broken', '[]']) {
      write(bad)
      assert.equal(engine.layerVersion(layer), null, JSON.stringify(bad))
    }
  } finally {
    fs.rmSync(layer, { recursive: true, force: true })
  }
})

test('an engine is gone when none of its pids is alive; a pid the shell may not query still counts as alive', () => {
  const alive = new Set([10, 11])
  const kill = (pid) => {
    if (pid === 12) throw Object.assign(new Error('access denied'), { code: 'EPERM' })
    if (!alive.has(pid)) throw Object.assign(new Error('no such process'), { code: 'ESRCH' })
    return true
  }
  assert.equal(engine.pidAlive(10, kill), true)
  assert.equal(engine.pidAlive(12, kill), true)
  assert.equal(engine.pidAlive(13, kill), false)
  for (const none of [null, undefined, 0, -4, 1.5, '10']) assert.equal(engine.pidAlive(none, kill), false, String(none))
  assert.equal(engine.pidsGone([null, 13], (pid) => engine.pidAlive(pid, kill)), true)
  assert.equal(engine.pidsGone([13, 10], (pid) => engine.pidAlive(pid, kill)), false)
  assert.equal(engine.pidsGone([]), true)
  assert.equal(engine.pidAlive(process.pid), true)                            // 진짜 신호 0 — 이 node 는 살아 있다
})

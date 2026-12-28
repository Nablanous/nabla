// Runs 이벤트 페이지 순회(UI-1) 및 재개 의도 중복 방지 가드(UI-2) 단위 시험.
import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import {
  DEFAULT_EVENTS_PAGE_LIMIT,
  EVENTS_POLL_MS,
  createResumeGuard,
  createTraceReader,
  makeResumeRequestId,
  pullEventsBatch,
  stepEventsPage,
} from '../../src/lib/runEvents.js'

describe('stepEventsPage & pullEventsBatch (UI-1)', () => {
  test('reads every page of a finished run with more than 2,000 events in order without losing any', async () => {
    const total = 5305
    const allEvents = Array.from({ length: total }, (_, seq) => ({ event: 'node_output', seq }))
    const pageLimit = DEFAULT_EVENTS_PAGE_LIMIT
    const seenCursors = []
    const fetchPage = async (since) => {
      seenCursors.push(since)
      const slice = allEvents.slice(since, since + pageLimit)
      const next = since + slice.length
      return { run_id: 'done-big', events: slice, next, has_more: next < total, done: true }
    }

    const collected = []
    const doneFlags = []
    const result = await pullEventsBatch({
      fetchPage,
      cursor: 0,
      onPage: ({ events, streamDone }) => {
        collected.push(...events.map((e) => e.seq))
        doneFlags.push(streamDone)
      },
    })

    assert.deepEqual(seenCursors, [0, 2000, 4000])
    assert.deepEqual(doneFlags, [false, false, true])
    assert.equal(collected.length, total)
    assert.equal(collected[0], 0)
    assert.equal(collected.at(-1), total - 1)
    assert.deepEqual(collected, Array.from({ length: total }, (_, i) => i))
    assert.equal(result.streamDone, true)
    assert.equal(result.hasMore, false)
    assert.equal(result.nextDelayMs, null)
    assert.equal(result.cursor, total)
  })

  test('continues past the per-tick burst limit by scheduling an immediate continuation instead of truncating', async () => {
    const pages = 5
    const pageSize = 10
    const allEvents = Array.from({ length: pages * pageSize }, (_, seq) => ({ event: 'node_output', seq }))
    const fetchPage = async (since) => {
      const slice = allEvents.slice(since, since + pageSize)
      const next = since + slice.length
      return { run_id: 'burst-run', events: slice, next, has_more: next < allEvents.length, done: true }
    }

    const collected = []
    let cursor = 0
    const firstTick = await pullEventsBatch({
      fetchPage,
      cursor,
      burstLimit: 2,
      onPage: ({ events }) => collected.push(...events.map((e) => e.seq)),
    })
    assert.equal(firstTick.hasMore, true)
    assert.equal(firstTick.streamDone, false)
    assert.equal(firstTick.nextDelayMs, 0)
    assert.equal(firstTick.cursor, 20)
    cursor = firstTick.cursor

    const secondTick = await pullEventsBatch({
      fetchPage,
      cursor,
      burstLimit: 10,
      onPage: ({ events }) => collected.push(...events.map((e) => e.seq)),
    })
    assert.equal(secondTick.hasMore, false)
    assert.equal(secondTick.streamDone, true)
    assert.equal(secondTick.nextDelayMs, null)
    assert.deepEqual(collected, Array.from({ length: pages * pageSize }, (_, i) => i))
  })

  test('pauses for normal polling when a live run reaches its current tail', async () => {
    const calls = []
    const result = await pullEventsBatch({
      cursor: 0,
      fetchPage: async (since) => {
        calls.push(since)
        return { run_id: 'live-1', events: [{ event: 'run_start' }], next: 1, has_more: false, done: false }
      },
    })
    assert.deepEqual(calls, [0])
    assert.equal(result.runDone, false)
    assert.equal(result.hasMore, false)
    assert.equal(result.streamDone, false)
    assert.equal(result.nextDelayMs, EVENTS_POLL_MS)
  })

  test('falls back safely when a legacy fixture omits has_more and guards against stalled cursors', () => {
    // 작은 테스트 스텁(done=true, has_more 없음)은 추가 호출 없이 즉시 끝난다
    const smallStub = stepEventsPage({ events: [{ event: 'run_start' }, { event: 'run_end' }], next: 2, done: true }, 0)
    assert.equal(smallStub.hasMore, false)
    assert.equal(smallStub.streamDone, true)

    // 커서가 전진하지 않는 비정상 응답은 has_more=true 여도 무한 루프를 막는다
    const stalled = stepEventsPage({ events: [], next: 2000, has_more: true, done: true }, 2000)
    assert.equal(stalled.hasMore, false)
    assert.equal(stalled.streamDone, true)
  })
})

describe('createResumeGuard & makeResumeRequestId (UI-2)', () => {
  test('blocks rapid repeated resume clicks while pending and issues distinct traceable IDs for distinct intents', () => {
    const guard = createResumeGuard()
    const first = guard.begin('run_ckpt_1')
    assert.ok(first && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(first))
    assert.equal(guard.isPending('run_ckpt_1'), true)

    // 응답이 오기 전의 연속 클릭은 동기로 막힌다
    assert.equal(guard.begin('run_ckpt_1'), null)
    assert.equal(guard.begin('run_ckpt_1'), null)

    // 다른 체크포인트는 독립적으로 시작할 수 있다
    const other = guard.begin('run_ckpt_2')
    assert.ok(other && other !== first)

    // 잘못된 requestId 로는 진행 중인 가드를 풀지 못한다
    guard.finish('run_ckpt_1', 'wrong_id')
    assert.equal(guard.isPending('run_ckpt_1'), true)

    // 완료 뒤 새로 누르면 서로 구분되는 새 재개 의도 ID 를 발급한다
    guard.finish('run_ckpt_1', first)
    assert.equal(guard.isPending('run_ckpt_1'), false)
    const second = guard.begin('run_ckpt_1')
    assert.ok(second && second !== first && second !== other)
    guard.clear()
    assert.equal(guard.isPending('run_ckpt_1'), false)
    assert.equal(guard.isPending('run_ckpt_2'), false)
  })

  test('makeResumeRequestId creates unique server-safe identifiers', () => {
    const ids = new Set(Array.from({ length: 20 }, () => makeResumeRequestId()))
    assert.equal(ids.size, 20)
    for (const id of ids) {
      assert.match(id, /^res_[A-Za-z0-9_-]{8,120}$/)
    }
  })
})


test('retains each page until a single 100,000-event update', async () => {
  const pages = Array.from({ length: 50 }, (_, index) => Array(2000).fill(index))
  const result = await pullEventsBatch({
    fetchPage: async (cursor) => ({
      events: pages[cursor / 2000], next: cursor + 2000, done: true, has_more: cursor < 98000,
    }),
  })
  assert.equal(result.chunks.length, 50)
  result.chunks.forEach((chunk, i) => assert.equal(chunk, pages[i]))
  assert.equal([].concat(...result.chunks).length, 100000)
  assert.equal(result.streamDone, true)
})

test('retries the same cursor after a transient read failure on a finished run', async () => {
  const cursors = []
  let fail = true
  const fetchPage = async (cursor) => {
    cursors.push(cursor)
    if (cursor === 2 && fail) throw new Error('503')
    return { events: [cursor], next: cursor + 1, done: true, has_more: cursor < 2 }
  }
  await assert.rejects(pullEventsBatch({ fetchPage, cursor: 1 }), /503/)
  fail = false
  const result = await pullEventsBatch({ fetchPage, cursor: 1 })
  assert.deepEqual(cursors, [1, 2, 1, 2])
  assert.deepEqual(result.chunks, [[1], [2]])
  assert.throws(() => stepEventsPage({ done: true, error: 'retry' }), /unavailable/)
})

test('a burst during a pending trace read causes one final read, unless disposed', async () => {
  for (const disposed of [false, true]) {
    let finish
    const first = new Promise((resolve) => { finish = resolve })
    const seen = []
    let live = true
    const reader = createTraceReader(async (alive) => {
      const snapshot = live
      await first
      if (alive()) seen.push(snapshot)
    })
    const pending = reader.load()
    live = false
    await reader.load()
    await reader.load()
    if (disposed) reader.dispose()
    finish()
    await pending
    assert.deepEqual(seen, disposed ? [] : [true, false])
  }
})


test('a node id that matches a prototype property has only its own state', async () => {
  const { resolveNodeSnapshot, snapshotRecordForNode } = await import('../../src/lib/liveState.js')
  for (const id of ['__proto__', 'constructor', 'toString', 'normal']) {
    const events = { [id]: { state: 'running' } }
    assert.equal(snapshotRecordForNode({}, id), null)
    assert.equal(resolveNodeSnapshot({}, events, {}, id).state, 'running')
    assert.equal(resolveNodeSnapshot({ [id]: { state: 'done' } }, events, {}, id).state, 'done')
  }
})

// 에이전트 상태 묶음 읽기·캐시·fresh 분리 규칙 시험(D927).
import test from 'node:test'
import assert from 'node:assert/strict'
import { MAX_BULK_IDS, TTL_MS, createAgentStatusClient } from '../../src/lib/agentStatusStore.js'

test('batches 20 agents into one bulk request and respects 60s TTL', async () => {
  let now = 1_000
  const bulkCalls = []
  const singleCalls = []
  const client = createAgentStatusClient({
    now: () => now,
    fetchSingle: async (id) => { singleCalls.push(id); return { id, installed: true, logged_in: true } },
    fetchBulk: async (ids, opts) => {
      bulkCalls.push({ ids, opts })
      return {
        statuses: Object.fromEntries(ids.map((id) => [id, { id, installed: true, logged_in: true }])),
        missing: [],
        failed: [],
      }
    },
  })

  const ids = Array.from({ length: 20 }, (_, i) => `agent-${i}`)
  const pairs = client.fetchMany(ids, { opened: true })
  const first = Object.fromEntries(await Promise.all(pairs.map(async ([id, p]) => [id, await p])))
  assert.equal(bulkCalls.length, 1)
  assert.equal(singleCalls.length, 0)
  assert.equal(bulkCalls[0].ids.length, 20)
  assert.equal(bulkCalls[0].opts.opened, true)
  assert.equal(first['agent-0'].logged_in, true)
  assert.equal(client.statusRead(first['agent-0'])?.fresh, false)

  // 60초 안에는 다시 부르지 않는다
  now += TTL_MS - 1
  await Promise.all(client.fetchMany(ids, { opened: true }).map(([, p]) => p))
  assert.equal(bulkCalls.length, 1)

  // 60초가 지나면 다시 한 묶음으로 읽는다
  now += 2
  await Promise.all(client.fetchMany(ids, { opened: true }).map(([, p]) => p))
  assert.equal(bulkCalls.length, 2)
})

test('chunks requests over 200 ids and isolates failed/missing agents', async () => {
  const bulkSizes = []
  const client = createAgentStatusClient({
    fetchSingle: async () => { throw new Error('should not call single') },
    fetchBulk: async (ids) => {
      bulkSizes.push(ids.length)
      const statuses = {}
      const missing = []
      const failed = []
      for (const id of ids) {
        if (id === 'a-3') missing.push(id)
        else if (id === 'a-5') failed.push(id)
        else statuses[id] = { id, installed: true, logged_in: true }
      }
      return { statuses, missing, failed }
    },
  })

  const ids = Array.from({ length: MAX_BULK_IDS + 5 }, (_, i) => `a-${i}`)
  const out = Object.fromEntries(await Promise.all(client.fetchMany(ids).map(async ([id, p]) => [id, await p])))
  assert.deepEqual(bulkSizes, [MAX_BULK_IDS, 5])
  assert.equal(out['a-0'].logged_in, true)
  assert.deepEqual(out['a-3'], { error: true, logged_in: null })
  assert.deepEqual(out['a-5'], { error: true, logged_in: null })
  assert.equal(client.statusRead(out['a-5']), null)
})

test('always routes fresh reads through the single endpoint and keeps sign-in proof marks', async () => {
  let bulkCalls = 0
  const singleCalls = []
  const client = createAgentStatusClient({
    fetchSingle: async (id, fresh) => {
      singleCalls.push({ id, fresh })
      return { id, installed: true, logged_in: true }
    },
    fetchBulk: async () => {
      bulkCalls += 1
      return { statuses: {}, missing: [], failed: [] }
    },
  })

  const mark = client.statusRequestMark()
  const pairs = client.fetchMany(['claude', 'codex'], { bypassCache: true, fresh: true })
  const results = Object.fromEntries(await Promise.all(pairs.map(async ([id, p]) => [id, await p])))
  assert.equal(bulkCalls, 0)
  assert.deepEqual(singleCalls, [{ id: 'claude', fresh: true }, { id: 'codex', fresh: true }])
  const read = client.statusRead(results.claude)
  assert.equal(read.fresh, true)
  assert.equal(read.loggedIn, true)
  assert.ok(read.seq > mark)
})

test('falls back to single route when bulk route returns 404 or invalid shape', async () => {
  const singles = []
  const client = createAgentStatusClient({
    fetchSingle: async (id) => { singles.push(id); return { id, installed: true, logged_in: false } },
    fetchBulk: async () => { throw Object.assign(new Error('Not Found'), { status: 404 }) },
  })

  const out = Object.fromEntries(await Promise.all(client.fetchMany(['a', 'b']).map(async ([id, p]) => [id, await p])))
  assert.deepEqual(singles, ['a', 'b'])
  assert.equal(out.a.logged_in, false)
  assert.equal(out.b.logged_in, false)
})

test('forget drops cached and in-flight answers, and display cache warms first paint', async () => {
  let resolveBulk
  const client = createAgentStatusClient({
    fetchSingle: async () => ({ installed: true }),
    fetchBulk: () => new Promise((resolve) => { resolveBulk = resolve }),
  })

  const first = client.fetchMany(['a'], { cachedOnly: true })
  client.forget()
  resolveBulk({ statuses: { a: { installed: true, logged_in: true } }, missing: [], failed: [] })
  await first[0][1]
  assert.deepEqual(client.recentStatuses(['a'], false), {})

  const warm = createAgentStatusClient({
    fetchSingle: async () => ({ installed: true }),
    fetchBulk: async (ids) => ({ statuses: Object.fromEntries(ids.map((id) => [id, { id, installed: true, logged_in: true }])), missing: [], failed: [] }),
  })
  await Promise.all(warm.fetchMany(['a'], { cachedOnly: true }).map(([, p]) => p))
  assert.equal(warm.recentStatuses(['a'], false).a.logged_in, true)
})

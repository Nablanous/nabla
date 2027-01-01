// 에이전트 상태 묶음 읽기·캐시 순수 저장소(D640 · D927).
// React · DOM · api 를 부르지 않아 노드 시험이 그대로 잰다.
// `fresh` 는 로그인 확인 근거라 늘 단건 라우트만 쓰고, 일반 읽기는 최대 200건씩 묶음 라우트로 보낸다.

export const TTL_MS = 60_000
export const MAX_BULK_IDS = 200

function isValidBulkResponse(res) {
  return Boolean(res && typeof res === 'object' && !Array.isArray(res) && res.statuses && typeof res.statuses === 'object' && !Array.isArray(res.statuses))
}

function isUnsupportedBulkError(err) {
  return err?.status === 404 || err?.status === 405
}

/**
 * 에이전트 상태 캐시·묶음 읽기 클라이언트를 만든다(D927).
 * `fetchSingle(id, fresh, { cachedOnly, opened })` 와 `fetchBulk(ids, { cachedOnly, opened })` 를 주입받는다.
 */
export function createAgentStatusClient({ fetchSingle, fetchBulk, now = () => Date.now() }) {
  const cache = new Map()        // id -> { at, data, seq, promise?, fresh? }
  const displayCache = new Map()
  const reads = new WeakMap()    // status obj -> { seq, fresh }
  const seqs = new WeakMap()     // status obj -> seq
  let forgotten = 0
  let requestSeq = 0

  const entriesFor = (cachedOnly) => (cachedOnly ? displayCache : cache)

  const keep = (entries, id, data, seq) => {
    if (seq <= forgotten) return
    const cur = entries.get(id)
    if (!cur || (cur.seq ?? 0) <= seq) entries.set(id, { at: now(), data, seq })
  }

  const recordOk = (entries, id, data, seq, fresh) => {
    if (data && typeof data === 'object') {
      reads.set(data, { seq, fresh: Boolean(fresh) })
      seqs.set(data, seq)
    }
    keep(entries, id, data, seq)
    return data
  }

  const recordFail = (entries, id, seq) => {
    const failed = { error: true, logged_in: null }
    seqs.set(failed, seq)
    keep(entries, id, failed, seq)
    return failed
  }

  function fetchOne(id, bypassCache = false, fresh = false, cachedOnly = false, opened = false) {
    const entries = entriesFor(cachedOnly)
    const hit = entries.get(id)
    const ts = now()
    if (hit?.promise && (!fresh || hit.fresh)) return hit.promise
    if (!bypassCache && !fresh && hit && !hit.promise && ts - hit.at < TTL_MS) {
      return Promise.resolve(hit.data)
    }
    const seq = ++requestSeq
    const promise = Promise.resolve()
      .then(() => fetchSingle(id, fresh, { cachedOnly, ...(opened && { opened }) }))
      .then((data) => recordOk(entries, id, data, seq, fresh))
      .catch(() => recordFail(entries, id, seq))
    entries.set(id, { at: ts, data: hit?.data ?? null, seq, promise, fresh: Boolean(fresh) })
    return promise
  }

  function fetchMany(ids, { bypassCache = false, fresh = false, cachedOnly = false, opened = false } = {}) {
    const list = (ids || []).filter(Boolean)
    if (!list.length) return []
    // `fresh` 는 로그인 확인 근거(D640)라 단건 라우트만 쓴다(D927)
    if (fresh || typeof fetchBulk !== 'function') {
      return list.map((id) => [id, fetchOne(id, bypassCache, fresh, cachedOnly && !fresh, opened)])
    }

    const entries = entriesFor(cachedOnly)
    const ts = now()
    const resolved = new Map()
    const toFetch = []

    for (const id of list) {
      if (resolved.has(id) || toFetch.includes(id)) continue
      const hit = entries.get(id)
      if (hit?.promise) {
        resolved.set(id, hit.promise)
        continue
      }
      if (!bypassCache && hit && !hit.promise && ts - hit.at < TTL_MS) {
        resolved.set(id, Promise.resolve(hit.data))
        continue
      }
      toFetch.push(id)
    }

    for (let offset = 0; offset < toFetch.length; offset += MAX_BULK_IDS) {
      const chunk = toFetch.slice(offset, offset + MAX_BULK_IDS)
      const seq = ++requestSeq
      const resolvers = new Map()
      for (const id of chunk) {
        let done
        const promise = new Promise((resolve) => { done = resolve })
        resolvers.set(id, done)
        const hit = entries.get(id)
        entries.set(id, { at: ts, data: hit?.data ?? null, seq, promise, fresh: false })
        resolved.set(id, promise)
      }

      const fallbackSingle = () => {
        for (const id of chunk) {
          Promise.resolve()
            .then(() => fetchSingle(id, false, { cachedOnly, ...(opened && { opened }) }))
            .then((data) => resolvers.get(id)(recordOk(entries, id, data, seq, false)))
            .catch(() => resolvers.get(id)(recordFail(entries, id, seq)))
        }
      }

      let bulkPromise
      try {
        bulkPromise = Promise.resolve(fetchBulk(chunk, { cachedOnly, opened }))
      } catch (err) {
        bulkPromise = Promise.reject(err)
      }

      bulkPromise.then(
        (res) => {
          if (!isValidBulkResponse(res)) {
            fallbackSingle()
            return
          }
          const map = res.statuses
          for (const id of chunk) {
            const item = Object.prototype.hasOwnProperty.call(map, id) ? map[id] : null
            if (item && typeof item === 'object') {
              resolvers.get(id)(recordOk(entries, id, item, seq, false))
            } else {
              resolvers.get(id)(recordFail(entries, id, seq))
            }
          }
        },
        (err) => {
          if (isUnsupportedBulkError(err)) {
            fallbackSingle()
            return
          }
          for (const id of chunk) resolvers.get(id)(recordFail(entries, id, seq))
        },
      )
    }

    return list.map((id) => [id, resolved.get(id)])
  }

  function recentStatuses(ids, cachedOnly) {
    const entries = entriesFor(cachedOnly)
    const ts = now()
    const out = {}
    for (const id of ids || []) {
      const hit = entries.get(id)
      if (hit && !hit.promise && hit.data && ts - hit.at < TTL_MS) {
        out[id] = hit.data
        continue
      }
      // 일반 보기 첫 그림에서는 미리 읽어 둔 캐시 전용 값도 보여 뼈대·깜빡임을 줄인다(D927)
      if (!cachedOnly) {
        const displayHit = displayCache.get(id)
        if (displayHit && !displayHit.promise && displayHit.data && ts - displayHit.at < TTL_MS) {
          out[id] = displayHit.data
        }
      }
    }
    return out
  }

  function clear(id, cachedOnly = false) {
    const entries = entriesFor(cachedOnly)
    if (id) entries.delete(id)
    else entries.clear()
  }

  function forget() {
    forgotten = requestSeq
    cache.clear()
    displayCache.clear()
  }

  function statusRead(status) {
    const read = status && typeof status === 'object' ? reads.get(status) : null
    return read ? {
      ...read,
      loggedIn: status.logged_in === true,
      loggedOut: status.logged_in === false,
      duplicate: Boolean(status.duplicate_of),
      unverified: status.uniqueness_verified === false,
    } : null
  }

  const seqOf = (status) => (status && typeof status === 'object' ? seqs.get(status) : undefined)
  const statusRequestMark = () => requestSeq

  return {
    fetchOne,
    fetchMany,
    recentStatuses,
    clear,
    forget,
    statusRead,
    seqOf,
    statusRequestMark,
  }
}

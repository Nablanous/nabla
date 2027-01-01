// Activity 목록을 이어 붙이는 순수 규칙(D927). React · api 를 부르지 않아 노드 시험이 그대로 잰다.
// 서버의 답은 늘 새 줄이 앞이고, `since` 와 `until` 은 그 시각의 줄을 함께 준다(backend/audit.py `read`).

/** 처음과 더 보기가 한 번에 읽는 줄 수 */
export const AUDIT_PAGE = 50
/** 서버가 한 번에 주는 가장 많은 줄 수 */
export const AUDIT_MOST = 500
/** 함께 쓰는 프로세스가 여럿이라 시각이 조금 앞선 줄이 나중에 적히기도 한다 - 새 줄은 이만큼 겹쳐 묻는다 */
const LATE_MS = 5000

export const auditRowKey = (row) => (
  row?.event_id || [row?.ts, row?.kind, row?.run_id, row?.node, row?.iteration, row?.task_id, row?.summary, row?.detail].join('\0')
)

const keysOf = (rows) => new Set(rows.map(auditRowKey))
const newestFirst = (a, b) => (a.ts < b.ts ? 1 : a.ts > b.ts ? -1 : 0)

/** 새 줄을 어느 시각부터 물을까 */
export function sinceOf(items) {
  const newest = items[0].ts
  const at = Date.parse(newest)
  return Number.isNaN(at) ? newest : new Date(at - LATE_MS).toISOString()
}

/** 한도를 채운 새 답이 아는 줄에 닿지 않았다 - 그 사이의 줄을 모른다(창이 오래 숨어 있었거나 한꺼번에 많이 생겼다) */
export function missesRows(items, fresh, asked) {
  if (!items.length || fresh.length < asked) return false
  const known = keysOf(items)
  return !fresh.some((row) => known.has(auditRowKey(row)))
}

/**
 * 새 줄을 제 시각의 자리에 잇는다 - `{ items, hasMore }`, 바뀐 것이 없으면 받은 `state` 를 그대로 돌려준다.
 * 사이가 빠진 답은 잇지 않고 새 줄로 갈아 끼운다: 빠진 줄이 있는데 이어진 목록처럼 보이면 안 된다.
 * `keep` 은 기억할 줄 수다. 넘치면 오래된 줄을 놓고 더 보기로 다시 읽는다.
 */
export function withNewRows(state, fresh, { asked, page = AUDIT_PAGE, keep = AUDIT_MOST }) {
  const { items, hasMore } = state
  if (missesRows(items, fresh, asked)) return { items: fresh.slice(0, page), hasMore: true }
  const known = keysOf(items)
  const added = fresh.filter((row) => !known.has(auditRowKey(row)))
  if (!added.length) return state
  const all = [...added, ...items].sort(newestFirst)
  return all.length > keep ? { items: all.slice(0, keep), hasMore: true } : { items: all, hasMore }
}

/** 더 오래된 줄을 뒤에 잇는다 - `{ items, hasMore, stuck }`. `stuck` 은 답이 아는 줄뿐이었다는 말이다(한 시각에 줄이 몰렸다) - 더 넓게 다시 묻는다 */
export function withOlderRows(items, older, { asked, page = AUDIT_PAGE }) {
  const known = keysOf(items)
  const found = older.filter((row) => !known.has(auditRowKey(row)))
  const full = older.length >= asked
  return {
    items: found.length ? [...items, ...found.slice(0, page)] : items,
    hasMore: found.length > page || (full && found.length > 0),
    stuck: full && !found.length,
  }
}

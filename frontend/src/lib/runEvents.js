// Runs 탭의 이벤트 로그 페이지 순회(UI-1)와 재개 의도 가드(UI-2) 순수 판정.
// React · DOM 에 기대지 않아 `node --test` 가 바로 불러 경계 조건을 검증한다.

export const DEFAULT_EVENTS_PAGE_LIMIT = 2000
export const EVENTS_PAGE_BURST = 50
export const EVENTS_POLL_MS = 1500
export const EVENTS_BACKOFF_CAP_MS = 12000

/**
 * `/api/runs/{id}/events` 한 페이지 응답을 해석해 실행 종료(`runDone`)와 페이지 소진(`hasMore`)을 분리한다.
 *
 * - 새 서버는 `has_more` 불린을 명시한다. 끝난 run(`done: true`)이라도 `has_more: true` 면 아직 안 읽은 페이지가
 *   남아 있으므로 스트림이 끝나지 않았다(`streamDone: false`).
 * - 옛 서버 · 단순 테스트 스텁처럼 `has_more` 가 빠진 응답은 커서가 전진한 경우에 한해
 *   끝난 run 은 가득 찬 페이지(`>= DEFAULT_EVENTS_PAGE_LIMIT`), 진행 중인 run 은 비어 있지 않은 페이지일 때만 이어 읽는다.
 * - `nextCursor <= prevCursor` 인 비정상 응답은 `hasMore: false` 로 끊어 무한 루프를 막는다.
 */
export function stepEventsPage(response, prevCursor = 0) {
  if (!Array.isArray(response?.events)) throw new Error('Run events are temporarily unavailable.')
  const events = response.events
  const nextCursor = Number.isInteger(response?.next) ? response.next : prevCursor + events.length
  const advanced = nextCursor > prevCursor
  const runDone = Boolean(response?.done)
  const hasMore = typeof response?.has_more === 'boolean'
    ? (response.has_more && advanced)
    : (advanced && (runDone ? events.length >= DEFAULT_EVENTS_PAGE_LIMIT : events.length > 0))
  const streamDone = runDone && !hasMore
  return { events, nextCursor, hasMore, runDone, streamDone }
}

/**
 * 한 틱 안에서 최대 `burstLimit` 페이지까지 즉시 이어 읽는다.
 *
 * - `hasMore` 가 참인 동안(끝난 run 의 2,000건 초과 로그 포함) 끊지 않고 다음 커서로 이어 읽는다.
 * - `burstLimit` 을 채우고도 `hasMore` 가 참이면 UI 스레드를 잠깐 양보(`nextDelayMs = 0`)해 다음 틱에서
 *   나머지를 끝까지 읽는다(100,000건 초과 로그도 잘리지 않는다).
 * - `hasMore` 가 거짓이고 `runDone` 도 거짓이면 진행 중인 run 의 꼬리에 닿았으므로 `EVENTS_POLL_MS` 뒤 다시 읽는다.
 * - `streamDone`(`runDone && !hasMore`)이면 더 이상 타이머를 걸지 않는다(`nextDelayMs = null`).
 */
export async function pullEventsBatch({
  fetchPage,
  cursor = 0,
  burstLimit = EVENTS_PAGE_BURST,
  onPage = null,
  isAlive = () => true,
}) {
  const chunks = []
  let current = cursor
  let last = { events: [], nextCursor: current, hasMore: false, runDone: true, streamDone: true }
  for (let guard = 0; guard < burstLimit; guard += 1) {
    if (!isAlive()) return { ...last, cursor: current, aborted: true, nextDelayMs: null }
    const response = await fetchPage(current)
    if (!isAlive()) return { ...last, cursor: current, aborted: true, nextDelayMs: null }
    const step = stepEventsPage(response, current)
    if (step.events.length) chunks.push(step.events)
    current = step.nextCursor
    last = step
    if (onPage) onPage(step)
    if (!step.hasMore) break
  }
  const nextDelayMs = last.streamDone ? null : (last.hasMore ? 0 : EVENTS_POLL_MS)
  return { ...last, chunks, cursor: current, aborted: false, nextDelayMs }
}

/**
 * 재개 의도 하나당 고유한 `request_id`(`^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$`)를 짓는다.
 */
export function makeResumeRequestId(prefix = 'res') {
  const clean = String(prefix || 'res').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 12) || 'res'
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${clean}_${crypto.randomUUID().replace(/-/g, '')}`
  }
  const rand = Math.random().toString(16).slice(2, 10)
  return `${clean}_${Date.now().toString(36)}_${rand}`
}

/**
 * 같은 체크포인트(`runId`)에 대한 응답 대기 중 중복 클릭을 동기로 막고,
 * 새로 시작하는 재개 의도마다 고유한 `request_id` 를 배정한다.
 */
export function createResumeGuard(idFactory = makeResumeRequestId) {
  const pending = new Map()
  return {
    isPending: (runId) => Boolean(runId && pending.has(runId)),
    begin: (runId) => {
      if (!runId || pending.has(runId)) return null
      const requestId = idFactory()
      pending.set(runId, requestId)
      return requestId
    },
    finish: (runId, requestId) => {
      if (pending.get(runId) === requestId) pending.delete(runId)
    },
    clear: () => pending.clear(),
  }
}



// 처리 중 도착한 여러 신호는 마지막 한 번의 재조회로 합친다.
export function createTraceReader(read) {
  let busy = false
  let pending = false
  let disposed = false
  async function load() {
    if (disposed) return
    if (busy) { pending = true; return }
    busy = true
    try {
      await read(() => !disposed)
    } finally {
      busy = false
      if (pending && !disposed) {
        pending = false
        await load()
      }
    }
  }
  return { load, dispose: () => { disposed = true } }
}

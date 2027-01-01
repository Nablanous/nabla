// 본인의 다른 컴퓨터의 Inbox 기다림 저장소 순수 코어(D919) - React · DOM · api.js 를 부르지 않는다(node 시험이 시계를 주입해 바로 잰다).
// 연결된 같은 계정의 컴퓨터마다 `GET /api/computers/<device>/api/chat-cards/waiting` 을 읽는다:
//   · Inbox 가 열린 동안 15초마다, 창이 보일 때는 60초마다, 가려진 창에서는 쉬고, 한 컴퓨터에 동시에 두 번 읽지 않는다.
//   · 오류가 나도 마지막 줄은 남기되 새 것으로 세지 않고, 엔진이 답하지 않은 `cards: null` 은 앞의 카드를 유지한다.
//   · `others` 에서 빠진 종류는 0 이 아니라 알 수 없음이므로 글에서 뺀다.
import { awayDoorStatus } from '../features/chat/awayDoor.js'
import { onThisAccount } from './ownComputer.js'

export const AWAY_WAITING_FAST_MS = 15_000
export const AWAY_WAITING_SLOW_MS = 60_000

const OTHER_KINDS = [
  ['cost', 'cost approval', 'cost approvals'],
  ['run', 'team run', 'team runs'],
  ['start', 'start approval', 'start approvals'],
  ['hard_stop', 'hard stop', 'hard stops'],
  ['question', 'question', 'questions'],
  ['app', 'app request', 'app requests'],
  ['memory', 'memory request', 'memory requests'],
]

const text = (v) => (typeof v === 'string' ? v.trim() : '')
const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)

/** 다른 컴퓨터의 항목 열쇠 - 두 컴퓨터가 같은 스레드 · 요청 id 를 가져도 기기 id 가 가른다 */
export const awayCardKey = (deviceId, itemId) => `awayCard:${deviceId}:${itemId}`
export const awayRequestKey = (deviceId, threadId, requestId) => `awayRequest:${deviceId}:${threadId}:${requestId}`
export const awayRoutineKey = (deviceId, id) => `awayRoutine:${deviceId}:${id}`

function cleanCards(raw) {
  const seen = new Set()
  const out = []
  for (const card of Array.isArray(raw) ? raw : []) {
    if (!isObj(card) || !text(card.itemId) || !text(card.threadId) || !text(card.tool)) continue
    if (seen.has(card.itemId)) continue
    seen.add(card.itemId)
    out.push(card)
  }
  return out
}

function cleanRequests(raw) {
  const seen = new Set()
  const out = []
  for (const req of Array.isArray(raw) ? raw : []) {
    if (!isObj(req) || !text(req.threadId) || !text(req.requestId)) continue
    const id = `${req.threadId}:${req.requestId}`
    if (seen.has(id)) continue
    seen.add(id)
    out.push(req)
  }
  return out
}

function cleanRoutines(raw) {
  const seen = new Set()
  const out = []
  for (const doc of Array.isArray(raw) ? raw : []) {
    if (!isObj(doc) || !text(doc.id) || doc.kind !== 'routine' || doc.state !== 'pending') continue
    if (!isObj(doc.after) || !text(doc.after.id)) continue
    if (seen.has(doc.id)) continue
    seen.add(doc.id)
    out.push(doc)
  }
  return out
}

function cleanOthers(raw) {
  if (!isObj(raw)) return {}
  const out = {}
  for (const [key] of OTHER_KINDS) {
    if (!Object.prototype.hasOwnProperty.call(raw, key)) continue
    const value = raw[key]
    if (Number.isInteger(value) && value >= 0) out[key] = value
  }
  return out
}

/** `waiting` 응답 하나를 정리한다. `cards` 가 `null` 이면 그 컴퓨터의 엔진이 답하지 않은 것이므로 앞의 카드를 유지한다. */
export function normalizeWaiting(data, previousCards = []) {
  const cards = data?.cards === null ? previousCards : cleanCards(data?.cards)
  return {
    cards,
    requests: cleanRequests(data?.requests),
    routines: cleanRoutines(data?.routines),
    others: cleanOthers(data?.others),
  }
}

/** 그 컴퓨터에서만 답하는 나머지 종류(`others`)의 조용한 한 줄 - 빠진 종류는 알 수 없음이라 0 으로 세거나 글에 넣지 않는다. */
export function awayOthersSummary(others, computer) {
  if (!isObj(others)) return null
  const name = text(computer) || 'that computer'
  let total = 0
  const parts = []
  for (const [key, one, many] of OTHER_KINDS) {
    if (!Object.prototype.hasOwnProperty.call(others, key)) continue
    const n = others[key]
    if (!Number.isInteger(n) || n <= 0) continue
    total += n
    parts.push(`${n} ${n === 1 ? one : many}`)
  }
  if (total <= 0) return null
  return { total, text: `${total} more on ${name}`, detail: parts.join(', ') }
}

function itemKeys(deviceId, { cards, requests, routines }) {
  return [
    ...cards.map((card) => awayCardKey(deviceId, card.itemId)),
    ...requests.map((req) => awayRequestKey(deviceId, req.threadId, req.requestId)),
    ...routines.map((doc) => awayRoutineKey(deviceId, doc.id)),
  ]
}

export const EMPTY_AWAY_WAITING = Object.freeze({
  devices: Object.freeze([]),
  cards: Object.freeze([]),
  requests: Object.freeze([]),
  routines: Object.freeze([]),
  notes: Object.freeze([]),
  count: 0,
  newCount: 0,
})

function buildSnapshot(entries) {
  if (entries.size === 0) return EMPTY_AWAY_WAITING
  const devices = []
  const cards = []
  const requests = []
  const routines = []
  const notes = []
  let newCount = 0

  for (const entry of entries.values()) {
    devices.push(Object.freeze({
      deviceId: entry.deviceId,
      label: entry.label,
      environmentId: entry.environmentId,
      loaded: entry.loaded,
      stale: entry.stale,
      error: entry.error,
      cards: entry.cards,
      requests: entry.requests,
      routines: entry.routines,
      others: entry.others,
      newKeys: entry.newKeys,
      newCount: entry.newCount,
    }))
    newCount += entry.newCount
    for (const card of entry.cards) {
      cards.push({ deviceId: entry.deviceId, computer: entry.label, environmentId: entry.environmentId, threadId: card.threadId, card, stale: entry.stale })
    }
    for (const request of entry.requests) {
      requests.push({ deviceId: entry.deviceId, computer: entry.label, environmentId: entry.environmentId, threadId: request.threadId, request, stale: entry.stale })
    }
    for (const doc of entry.routines) {
      routines.push({ deviceId: entry.deviceId, computer: entry.label, environmentId: entry.environmentId, doc, stale: entry.stale })
    }
    if (entry.error) {
      notes.push({
        key: `awayError:${entry.deviceId}`,
        kind: entry.error.kind,
        deviceId: entry.deviceId,
        computer: entry.label,
        text: entry.error.line.includes(entry.label) ? entry.error.line : `${entry.label}: ${entry.error.line}`,
        testId: 'away-status-row',
      })
    }
    const more = awayOthersSummary(entry.others, entry.label)
    if (more) {
      notes.push({
        key: `awayOthers:${entry.deviceId}`,
        kind: 'others',
        deviceId: entry.deviceId,
        computer: entry.label,
        text: more.text,
        detail: more.detail,
        count: more.total,
        testId: 'away-others-row',
      })
    }
  }

  return Object.freeze({
    devices: Object.freeze(devices),
    cards: Object.freeze(cards),
    requests: Object.freeze(requests),
    routines: Object.freeze(routines),
    notes: Object.freeze(notes),
    count: cards.length + requests.length + routines.length,
    newCount,
  })
}

/**
 * 다른 컴퓨터들의 기다림 저장소(시계 · 가시성 · fetch 주입 가능).
 *   fetchWaiting(deviceId)    `GET /api/computers/<device>/api/chat-cards/waiting`
 *   now()                     현재 시각(ms)
 *   setTimeout / clearTimeout 타이머
 *   isHidden()                창이 가려졌는가
 *   onVisibilityChange(fn)    창이 다시 보일 때 `fn` 호출, 구독 해제 함수 반환
 */
export function createAwayWaitingStore({
  fetchWaiting,
  now = () => Date.now(),
  setTimeout: setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimeout: clearTimer = (id) => clearTimeout(id),
  isHidden = () => false,
  onVisibilityChange = () => () => {},
}) {
  let entries = new Map()
  const listeners = new Set()
  let inboxSeats = 0
  let bgSeats = 0
  let timer = null
  let offVis = null
  let snap = EMPTY_AWAY_WAITING

  const isActive = () => inboxSeats > 0 || bgSeats > 0
  const intervalMs = () => (inboxSeats > 0 ? AWAY_WAITING_FAST_MS : AWAY_WAITING_SLOW_MS)

  function emit() {
    snap = buildSnapshot(entries)
    for (const listener of [...listeners]) listener()
  }

  function clearScheduled() {
    if (timer !== null) {
      clearTimer(timer)
      timer = null
    }
  }

  function schedule() {
    clearScheduled()
    if (!isActive() || isHidden() || entries.size === 0) return
    const currentNow = now()
    const step = intervalMs()
    let earliest = Infinity
    for (const entry of entries.values()) {
      if (entry.inFlight) continue
      const due = !entry.loaded || entry.immediate ? currentNow : entry.lastDoneAt + step
      if (due < earliest) earliest = due
    }
    if (!Number.isFinite(earliest)) return
    const wait = Math.max(0, earliest - currentNow)
    timer = setTimer(() => {
      timer = null
      tick()
    }, wait)
  }

  function readOne(deviceId, { force = false } = {}) {
    const entry = entries.get(deviceId)
    if (!entry) return Promise.resolve()
    if (entry.inFlight) {
      if (force) entry.requeue = true
      return entry.inFlight
    }
    entry.immediate = false
    entry.requeue = false
    const promise = Promise.resolve()
      .then(() => fetchWaiting(deviceId))
      .then(
        (data) => {
          if (entry.dropped || entries.get(deviceId) !== entry) return
          const normalized = normalizeWaiting(data, entry.cards)
          const keys = itemKeys(deviceId, normalized)
          const newKeys = keys.filter((key) => !entry.seenKeys.has(key))
          entry.seenKeys = new Set(keys)
          entry.cards = normalized.cards
          entry.requests = normalized.requests
          entry.routines = normalized.routines
          entry.others = normalized.others
          entry.loaded = true
          entry.stale = false
          entry.error = null
          entry.newKeys = newKeys
          entry.newCount = newKeys.length
        },
        (error) => {
          if (entry.dropped || entries.get(deviceId) !== entry) return
          entry.loaded = true
          entry.stale = true
          entry.error = awayDoorStatus(error, entry.label)
          entry.newKeys = []
          entry.newCount = 0
        },
      )
      .finally(() => {
        if (entry.inFlight === promise) entry.inFlight = null
        if (entry.dropped || entries.get(deviceId) !== entry) return
        entry.lastDoneAt = now()
        emit()
        if (entry.requeue && isActive() && !isHidden()) {
          entry.requeue = false
          void readOne(deviceId)
        } else {
          schedule()
        }
      })
    entry.inFlight = promise
    return promise
  }

  function tick() {
    clearScheduled()
    if (!isActive() || isHidden() || entries.size === 0) return
    const currentNow = now()
    const step = intervalMs()
    for (const entry of entries.values()) {
      if (entry.inFlight) continue
      const due = !entry.loaded || entry.immediate || currentNow - entry.lastDoneAt >= step
      if (due) void readOne(entry.deviceId)
    }
    schedule()
  }

  function ensureVisibilityHook() {
    if (isActive() && !offVis) {
      offVis = onVisibilityChange(() => {
        if (!isHidden()) tick()
        else clearScheduled()
      })
    } else if (!isActive() && offVis) {
      offVis()
      offVis = null
    }
  }

  function syncHosts(hosts) {
    const eligible = (Array.isArray(hosts) ? hosts : []).filter(
      (host) => host && !host.isSelf && host.connected && onThisAccount(host) && text(host.deviceId),
    )
    const next = new Map()
    let changed = eligible.length !== entries.size
    let added = false
    for (const host of eligible) {
      const id = host.deviceId
      const existing = entries.get(id)
      const label = text(host.label) || id
      const environmentId = text(host.environmentId) || null
      if (existing) {
        if (existing.label !== label || existing.environmentId !== environmentId) {
          existing.label = label
          existing.environmentId = environmentId
          changed = true
        }
        next.set(id, existing)
      } else {
        changed = true
        added = true
        next.set(id, {
          deviceId: id,
          label,
          environmentId,
          loaded: false,
          stale: false,
          error: null,
          cards: [],
          requests: [],
          routines: [],
          others: {},
          seenKeys: new Set(),
          newKeys: [],
          newCount: 0,
          inFlight: null,
          requeue: false,
          dropped: false,
          immediate: true,
          lastDoneAt: -Infinity,
        })
      }
    }
    for (const [id, old] of entries) {
      if (!next.has(id)) {
        old.dropped = true
        old.requeue = false
        changed = true
      }
    }
    entries = next
    if (changed) emit()
    if (entries.size === 0) clearScheduled()
    else if (added && isActive() && !isHidden()) tick()
    else schedule()
  }

  function enter({ inbox = false } = {}) {
    const wasActive = isActive()
    const wasInbox = inboxSeats > 0
    if (inbox) inboxSeats += 1
    else bgSeats += 1
    ensureVisibilityHook()
    if (!isHidden()) {
      if (!wasInbox && inbox) {
        // Inbox 를 열면 바로 새로 확인한다(이미 읽는 중인 컴퓨터는 겹치지 않는다)
        for (const entry of entries.values()) {
          if (!entry.inFlight) entry.immediate = true
        }
        tick()
      } else if (!wasActive) {
        tick()
      } else {
        schedule()
      }
    }
    let left = false
    return () => {
      if (left) return
      left = true
      if (inbox) inboxSeats = Math.max(0, inboxSeats - 1)
      else bgSeats = Math.max(0, bgSeats - 1)
      ensureVisibilityHook()
      if (!isActive()) clearScheduled()
      else schedule()
    }
  }

  function refresh(deviceId = null) {
    if (isHidden()) return Promise.resolve()
    if (deviceId) return readOne(deviceId, { force: true })
    return Promise.all([...entries.keys()].map((id) => readOne(id, { force: true })))
  }

  function dropRoutine(deviceId, requestId) {
    const entry = entries.get(deviceId)
    if (!entry) return
    const before = entry.routines.length
    entry.routines = entry.routines.filter((doc) => doc.id !== requestId)
    const key = awayRoutineKey(deviceId, requestId)
    entry.seenKeys.delete(key)
    entry.newKeys = entry.newKeys.filter((k) => k !== key)
    entry.newCount = entry.newKeys.length
    if (entry.routines.length !== before) emit()
    if (!isHidden()) void readOne(deviceId, { force: true })
  }

  function subscribe(listener) {
    listeners.add(listener)
    return () => { listeners.delete(listener) }
  }

  function dispose() {
    clearScheduled()
    if (offVis) {
      offVis()
      offVis = null
    }
    for (const entry of entries.values()) entry.dropped = true
    entries.clear()
    inboxSeats = 0
    bgSeats = 0
    listeners.clear()
    snap = EMPTY_AWAY_WAITING
  }

  return {
    syncHosts,
    enter,
    refresh,
    dropRoutine,
    subscribe,
    snapshot: () => snap,
    dispose,
  }
}

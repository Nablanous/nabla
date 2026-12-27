// 이 설치에 있는 선택 꾸러미(D663) - 서버가 `GET /api/settings` 의 `features` 로 알린다. 공개판(MCP 처리 코드가 없는 설치)은 `features.mcp` 가 false 이고,
// 그때 화면은 MCP · Apps · Personal agents 의 자리(Agent Hub 의 Personal Agents 구역 · Add agent 의 Personal Agents 묶음 · 에이전트 상세의 Apps 보기 ·
// Settings 의 Personal agent wake · 팔레트의 Apps 자리)를 그리지 않는다. 서버도 Apps · pa-wake 라우트를 싣지 않는다. 그 밖의 MCP 자리(Settings 의 MCP 서버 ·
// 노드 편집기의 MCP 고르기 · 꾸러미의 MCP 선언)는 아직 숨기지 않는다(D663 의 남은 것).
// 모르는 동안(아직 못 읽었다 · 읽기 실패 · `features` 칸이 없는 옛 서버)은 있는 것으로 본다 - 꾸러미가 있는 설치(dev · 공식 앱)의 화면이 깜박이지 않게 하고,
// 공개판에서는 첫 읽기가 끝나는 순간 그 자리가 물러난다. 숨기는 것은 화면뿐이다 - 문은 서버다(라우트가 없다).
import { useSyncExternalStore } from 'react'
import { api } from '../api.js'

let known = null          // { mcp: boolean, del?: boolean } | null
// 서버가 마지막으로 답한 `features` - `known` 과 달리 로그인 · 다시 받기(`refreshFeatures`)가 새 답 전에 FAIL_CLOSED 로 잠깐 닫은 값이 아니다(그동안 null)
let settled = null
let asked = false
let seq = 0
let epoch = 0
let latestAppliedSeq = 0
let lastSettings = null
let lastSettingsEpoch = -1
let stopWindowSync = null
const listeners = new Set()
const settingsListeners = new Set()
// 지정 계정 전용 기능은 서버 응답의 명시적 true 만 허용한다(초기 깜박임 · 계정 전환 경쟁 · 누락 키 우회 방지, D707)
const FAIL_CLOSED = new Set(['del'])
// 서버가 따로 알리지 않는 것은 늘 함께 빠지는 꾸러미의 표지를 따른다 - 스웜을 돌리는 엔진은 MCP 처리 코드처럼 공개판에만 없다(D807)
const FOLLOWS = { swarm: 'mcp' }
const said = (answer, name) => answer?.[FOLLOWS[name] ?? name]
const DEL_ACCESS_KEY = 'nabla:del-access'
const DEL_AUTH_KEY = 'nabla:del-auth'
const WAKE_QUIET_MS = 300

function startWindowSync() {
  if (stopWindowSync || typeof window === 'undefined' || typeof window.addEventListener !== 'function') return
  // 같은 창의 스위치 변경 · 다른 창의 토글 알림 · 독립 창의 포커스/가시성 복귀:
  // 열린 Del 상세를 언마운트하지 않고(미저장 편집 보존) 세대(epoch)만 올려 1회 읽고 구독자에 전달한다(D707).
  const onFreshRead = () => {
    epoch += 1
    seq += 1
    lastSettings = null
    lastSettingsEpoch = -1
    asked = false
    readSettingsWithFeatures(true).catch(() => {})
  }
  // 다른 창의 계정 로그인/로그아웃(`nabla:del-auth`)은 즉시 FAIL_CLOSED 닫기 + epoch 증가 + 1회 읽기,
  // 다른 창의 Use Del 스위치 토글(`nabla:del-access`)은 상세 언마운트 없이 epoch 증가 + 1회 읽기.
  const onStorage = (e) => {
    if (e?.key === DEL_AUTH_KEY) refreshFeatures()
    else if (e?.key === DEL_ACCESS_KEY) onFreshRead()
  }
  // 창으로 돌아오면 `focus` 와 `visibilitychange` 가 함께 온다 - 잇따른 깨움은 한 번만 읽는다. `storage` 와 같은 창의 스위치 알림은 늘 바로 읽는다
  let wokeAt = -Infinity
  const onWake = () => {
    const now = Date.now()
    if (now - wokeAt < WAKE_QUIET_MS) return
    wokeAt = now
    onFreshRead()
  }
  const onVisible = () => { if (typeof document !== 'undefined' && document.visibilityState === 'visible') onWake() }
  window.addEventListener('storage', onStorage)
  window.addEventListener(DEL_ACCESS_KEY, onFreshRead)
  window.addEventListener('focus', onWake)
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', onVisible)
  }
  stopWindowSync = () => {
    window.removeEventListener('storage', onStorage)
    window.removeEventListener(DEL_ACCESS_KEY, onFreshRead)
    window.removeEventListener('focus', onWake)
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('visibilitychange', onVisible)
    }
    stopWindowSync = null
  }
}

function maybeStopWindowSync() {
  if (listeners.size === 0 && settingsListeners.size === 0 && stopWindowSync) stopWindowSync()
}

function set(next) {
  const value = next && typeof next === 'object' ? next : null
  if (JSON.stringify(value) === JSON.stringify(known)) return
  known = value
  for (const fn of listeners) fn()
}

function notifySettings(settings) {
  for (const fn of [...settingsListeners]) fn(settings)
}

function callSettings(fresh) {
  try {
    return Promise.resolve(api.settings(fresh))
  } catch (err) {
    return Promise.reject(err)
  }
}

/** 현재 `features` 세대 순번(요청 시작 시점에 기록해 낡은 응답의 역전을 거른다). */
export const featureSeq = () => seq

/** `GET /api/settings` 를 시작 시점 세대(`epoch`)와 순번(`seq`)으로 묶어 읽고, 더 새 갱신이 없을 때만
 *  `features` 를 반영하고 모든 `onSettingsSync` 구독자에 같은 응답을 전달한다(D707). */
export function readSettingsWithFeatures(fresh = false) {
  if (!fresh && lastSettings !== null && lastSettingsEpoch === epoch) {
    return Promise.resolve({ settings: lastSettings, current: true })
  }
  const startedEpoch = epoch
  const current = ++seq
  asked = true
  return callSettings(fresh).then(
    (s) => {
      const applied = startedEpoch === epoch && current >= latestAppliedSeq
      if (applied) {
        latestAppliedSeq = current
        lastSettings = s
        lastSettingsEpoch = startedEpoch
        settled = s && typeof s === 'object' ? (s.features && typeof s.features === 'object' ? s.features : {}) : null
        set(settled)
        notifySettings(s)
      }
      return { settings: s, current: applied }
    },
    (err) => {
      if (startedEpoch === epoch && current === seq) asked = false
      throw err
    },
  )
}

function ask(fresh = false) {
  if (asked && !fresh) return
  readSettingsWithFeatures(fresh).catch(() => {})
}

/** 이미 읽은 설정의 `features` 를 반영한다 - 요청 시작 시점의 `expectedSeq` 가 현재 순번과 일치할 때만 받아들이며 순번은 올리지 않는다. */
export function noteFeatures(next, expectedSeq) {
  if (!next || typeof next !== 'object') return false
  if (typeof expectedSeq !== 'number' || expectedSeq !== seq) return false
  asked = true
  latestAppliedSeq = Math.max(latestAppliedSeq, expectedSeq)
  settled = next
  set(next)
  return true
}

/** 로그인 · 로그아웃 직후 닫힌 쪽 기능을 먼저 닫고 세대(`epoch`)를 올려 이전 응답을 무효화한 뒤 서버의 `features` 를 1회 새로 묻는다(D707).
 *  `broadcast: true` 면 다른 창에도 `storage` 사건을 보내 같은 갱신을 일으킨다. */
export function refreshFeatures({ broadcast = false } = {}) {
  epoch += 1
  seq += 1
  lastSettings = null
  lastSettingsEpoch = -1
  asked = false
  settled = null
  if (known) {
    const closed = { ...known }
    for (const key of FAIL_CLOSED) closed[key] = false
    set(closed)
  }
  if (broadcast && typeof localStorage !== 'undefined') {
    try { localStorage.setItem(DEL_AUTH_KEY, String(Date.now())) } catch { /* 저장소가 막힌 창 — 이 창만 안다 */ }
  }
  ask(true)
}

/** 창 간 이벤트 · 포커스 복귀 · `refreshFeatures()` 로 읽은 최신 설정 응답을 단일 경로로 받아 구독한다(이벤트당 요청 1회, D707). */
export function onSettingsSync(fn) {
  settingsListeners.add(fn)
  startWindowSync()
  return () => {
    settingsListeners.delete(fn)
    maybeStopWindowSync()
  }
}

const subscribe = (fn) => {
  listeners.add(fn)
  startWindowSync()
  ask()
  return () => {
    listeners.delete(fn)
    maybeStopWindowSync()
  }
}

/** 구독자 등록(테스트 · 비-React 호출자가 창 간 `features` 갱신을 받을 때도 사용). */
export const subscribeFeatures = subscribe

/** 서버의 `features` 답이 한 번 이상 왔는가. */
export const featuresLoaded = () => known !== null

/** 그 꾸러미가 이 설치에 있는가 - `FAIL_CLOSED` 기능은 서버가 명시적으로 `true` 라고 답했을 때만 참이고, 그 밖의 기능은 명시적으로 `false` 가 아닐 때 참이다. */
export const featureOn = (name) => (FAIL_CLOSED.has(name) ? said(known, name) === true : said(known, name) !== false)

/** 서버가 마지막으로 답한 그 꾸러미의 켜짐(`featureOn` 과 같은 규칙) - 아직 답이 없거나, 로그인 · 다시 받기가 새 답을 기다리는 동안(FAIL_CLOSED 로 잠깐
 *  닫은 때)은 null 이다. `featureOn` 은 닫힌 쪽으로 기우는 문이고, 이것은 "서버가 정말 닫았는가" 다 - 고른 Del 을 비우는 것처럼 되돌리기 어려운 일이 묻는다.
 *  값이 바뀌면 `onSettingsSync` 가 알린다(그 응답을 받은 뒤 이 값이 이미 새것이다). */
export const settledFeature = (name) => (settled === null ? null : FAIL_CLOSED.has(name) ? said(settled, name) === true : said(settled, name) !== false)

/** 화면이 구독하는 꼴 - 서버의 답이 오면 다시 그린다. */
export function useFeature(name) {
  return useSyncExternalStore(subscribe, () => featureOn(name), () => !FAIL_CLOSED.has(name))
}


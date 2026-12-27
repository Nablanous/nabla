// 알림 설정과 권한(ux12-traycer-extras) — 모듈 수준 저장소 하나를 `useSyncExternalStore` 로 나눈다(`lib/liveData.js` 와 같은 꼴).
//
// 기본은 **켜짐**이다(사용자의 답 2026-10-02). 키가 없으면 켜짐으로 읽고, 사용자가 팔레트에서 끄면 `off` 를 적는다. 소리도 기본 켜짐이고
// 알림이 실제로 나갈 때만 운다. 브라우저의 알림 **권한**은 사용자의 클릭 안에서만 요청한다(몰래 요청하면 브라우저가 막는다):
// 사이드바의 `Allow run notifications` 한 줄 단추와 팔레트 동작이 그 클릭이다. 한 번 물었으면(`nabla.notify.asked`) 다시 묻지 않는다.
import { useSyncExternalStore } from 'react'
import { readStored, writeStored } from './storage.js'
import { NOTIFY_KEYS, parseSettings } from './notifyRules.js'

export { NOTIFY_KEYS, parseSettings }

// 알림 API 는 `globalThis` 로만 만진다 — 없는 환경(노드 테스트 · 옛 브라우저)에서는 `unsupported`
const notificationApi = () => (typeof globalThis !== 'undefined' && globalThis.Notification) || null
const permissionNow = () => { const api = notificationApi(); return api ? api.permission : 'unsupported' }
const readAll = () => ({
  ...parseSettings(readStored(NOTIFY_KEYS.on), readStored(NOTIFY_KEYS.sound), readStored(NOTIFY_KEYS.asked)),
  permission: permissionNow(),
})

let snap = readAll()
const listeners = new Set()
function emit(patch) {
  const next = { ...snap, ...patch }
  if (Object.keys(next).every((k) => next[k] === snap[k])) return
  snap = next
  for (const l of listeners) l()
}

const subscribe = (l) => { listeners.add(l); return () => listeners.delete(l) }
const getSnapshot = () => snap

/** `{ on, sound, asked, permission }` — `permission` 은 `default` · `granted` · `denied` · `unsupported`(알림 API 가 없는 환경). */
export function useNotifySettings() {
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}

/** 브라우저 설정에서 권한이 바뀌었을 수 있다 — 창이 포커스를 되찾을 때 다시 읽는다. */
export function refreshPermission() { emit({ permission: permissionNow() }) }

export function setNotifySound(on) {
  writeStored(NOTIFY_KEYS.sound, on ? 'on' : 'off')
  emit({ sound: !!on })
}

/** 권한을 요청한다 — **사용자의 클릭 · 키 입력 안에서만** 부른다. 한 번 물었다고 적고(`asked`) 결과(`granted` · `denied` · `default`)로 풀린다. */
export async function requestNotifyPermission() {
  writeStored(NOTIFY_KEYS.asked, '1')
  emit({ asked: true })
  let result = permissionNow()
  try {
    const api = notificationApi()
    if (api && api.permission === 'default') {
      result = await api.requestPermission()
    }
  } catch { /* 요청이 던지는 환경 — 지금 권한을 그대로 둔다 */ }
  emit({ permission: permissionNow() === 'unsupported' ? 'unsupported' : result })
  return result
}

/** 알림을 끈다. */
export function disableNotify() {
  writeStored(NOTIFY_KEYS.on, 'off')
  emit({ on: false })
}

/** 알림을 켠다 — 권한이 아직 `default` 면 이 호출이 곧 그 요청이라 **클릭 · 키 입력 안에서만** 부른다. 권한을 못 얻으면 켜지 않고 `false`. */
export async function enableNotify() {
  if (permissionNow() === 'unsupported') return false
  if (permissionNow() === 'default') await requestNotifyPermission()
  if (permissionNow() !== 'granted') return false
  writeStored(NOTIFY_KEYS.on, 'on')
  emit({ on: true })
  return true
}

// 완료 · 실패 알림의 순수 규칙(ux12-traycer-extras) — 보낼지 · 무엇을 말할지 · 소리를 어떻게 낼지.
//
// 동작은 두 원본에서 참고했다(코드는 옮기지 않았다 — THIRD_PARTY_LICENSES.md 의 "Studied for behavior only"):
//   · Orca `attention/agent-attention-policy.ts` · `main/notifications/notification-delivery-service.ts`: 지금 보고 있으면 알림을 억제한다.
//   · Orca `shared/notification-burst-cooldown.ts`: 같은 대상은 5초 안에 다시 보내지 않고 최근 키는 50개까지 기억한다.
//   · Traycer `lib/notifications/notification-chime.ts`: 첫 사용자 동작에서 오디오를 깨우고, 알림이 실제로 나갔을 때만 울린다.
// Traycer 의 소리는 wav 에셋이다 — 여기서는 에셋 없이 Web Audio 로 두 음을 합성한다.
import { humanizeId } from './format.js'

export const NOTICE_COOLDOWN_MS = 5000
export const MAX_RECENT_KEYS = 50

const FAILED = new Set(['failed', 'timeout', 'aborted_budget', 'verification_failed', 'error'])

/** run 이 끝난 뒤의 상태 → `'finished'` · `'failed'` · `null`(사람이 멈춘 `stopped` 와 모르는 상태는 알리지 않는다). */
export function endedKind(status) {
  if (status === 'completed') return 'finished'
  if (FAILED.has(status)) return 'failed'
  return null
}

/** 알림 문구 — `{ title, body }`. `kind` 는 `finished` · `failed` · `waiting`. */
export function noticeText(kind, name, node) {
  const who = String(name || '').trim()
  if (kind === 'finished') return { title: 'Run finished', body: who }
  if (kind === 'failed') return { title: 'Run failed', body: who }
  if (kind === 'waiting') return { title: 'Needs you', body: node ? `${who} · ${humanizeId(node)}` : who }
  return { title: '', body: who }
}

/** 보낼지 정한다 — `{ send, reason, recent }`. `recent` 는 `[key, ms][]` 이고 보냈을 때만 갱신된다(최대 50개).
 *  ① 꺼짐 ② 권한 없음 ③ **창이 보이고 포커스가 있음** ④ 알릴 일이 아님 ⑤ 같은 키가 5초 안 — 순서대로 첫 사유가 이유다. */
export function decideNotice({ kind, enabled, permission, visible, focused, key, now, recent = [] }) {
  const keep = Array.isArray(recent) ? recent : []
  if (!enabled) return { send: false, reason: 'disabled', recent: keep }
  if (permission !== 'granted') return { send: false, reason: 'no-permission', recent: keep }
  if (visible && focused) return { send: false, reason: 'focused', recent: keep }
  if (!kind) return { send: false, reason: 'not-noteworthy', recent: keep }
  const last = keep.find(([k]) => k === key)
  if (last && now - last[1] < NOTICE_COOLDOWN_MS) return { send: false, reason: 'cooldown', recent: keep }
  const next = [[key, now], ...keep.filter(([k]) => k !== key)].slice(0, MAX_RECENT_KEYS)
  return { send: true, reason: 'send', recent: next }
}

/** 소리 계획 — 두 음(`at`: 시작 초, `dur`: 길이 초, `freq`: Hz, `gain`: 음량). */
export function chimePlan() {
  return [
    { freq: 880, at: 0, dur: 0.16, gain: 0.12 },
    { freq: 1174.66, at: 0.14, dur: 0.22, gain: 0.12 },
  ]
}

let ctx = null

/** 오디오 컨텍스트를 만들거나 깨운다 — 브라우저는 사용자 동작 전의 컨텍스트를 멈춰 둔다. 안 되면 `false`. */
export function warmChime(Ctor = (typeof globalThis !== 'undefined' && globalThis.AudioContext) || null) {
  try {
    if (!Ctor) return false
    if (!ctx) ctx = new Ctor()
    if (ctx.state === 'suspended' && typeof ctx.resume === 'function') ctx.resume()
    return true
  } catch { return false }
}

/** 소리를 낸다. 컨텍스트가 없거나 실패하면 조용히 `false` — 알림 자체를 막지 않는다. */
export function playChime(Ctor) {
  if (!warmChime(Ctor)) return false
  try {
    const t0 = ctx.currentTime
    for (const n of chimePlan()) {
      const osc = ctx.createOscillator()
      const gain = ctx.createGain()
      osc.type = 'sine'
      osc.frequency.value = n.freq
      gain.gain.setValueAtTime(0, t0 + n.at)
      gain.gain.linearRampToValueAtTime(n.gain, t0 + n.at + 0.02)
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + n.at + n.dur)
      osc.connect(gain)
      gain.connect(ctx.destination)
      osc.start(t0 + n.at)
      osc.stop(t0 + n.at + n.dur + 0.05)
    }
    return true
  } catch { return false }
}

/** 첫 사용자 동작(`pointerdown` · `keydown`)에서 오디오를 한 번 깨운다 — 해제 함수를 돌려준다. */
export function installChimeWarmup(target = typeof window !== 'undefined' ? window : null) {
  if (!target || typeof target.addEventListener !== 'function') return () => {}
  const wake = () => { warmChime(); off() }
  const off = () => { target.removeEventListener('pointerdown', wake, true); target.removeEventListener('keydown', wake, true) }
  target.addEventListener('pointerdown', wake, true)
  target.addEventListener('keydown', wake, true)
  return off
}

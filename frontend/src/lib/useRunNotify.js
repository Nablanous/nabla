// 완료 · 실패 알림 구독 한 자리(ux12-traycer-extras) — `App` 이 한 번 부른다. 설정이 켜져 있고 권한이 `granted` 일 때만 활동 사건
// (`onActivityEvent`)을 듣는다. 새 폴링은 없다 — 알림이 켜져 있는 동안 숨은 창에서도 활동 읽기가 쉬지 않게 `keepActivityAwake` 만 건다
// (그렇지 않으면 창이 가려진 사이에 끝난 run 은 돌아와서야 보이고 그때는 포커스가 있어 알림이 안 간다).
//
// 전송은 `sendNotice` 한 함수다 — 데스크탑 셸에 OS 알림 브리지가 생기면 이 함수만 바꾸면 된다(브리지는 (가)의 영역이라 여기서 만들지 않는다).
import { useEffect, useRef } from 'react'
import { api } from '../api.js'
import { onActivityEvent, keepActivityAwake } from './liveData.js'
import { decideNotice, endedKind, installChimeWarmup, noticeText, playChime } from './runNotify.js'
import { refreshPermission, useNotifySettings } from './notifySettings.js'

function sendNotice({ title, body, tag, runId, sound, onOpenRun }) {
  try {
    const n = new window.Notification(title, { body, tag })
    n.onclick = () => {
      try { window.focus(); n.close && n.close() } catch { /* 이미 닫힘 */ }
      if (runId && onOpenRun) onOpenRun(runId)
    }
  } catch { return false }   // 알림을 못 만드는 환경 — 소리도 내지 않는다(알림이 실제로 나갔을 때만 운다)
  if (sound) playChime()
  return true
}

export function useRunNotify({ onOpenRun } = {}) {
  const settings = useNotifySettings()
  const live = settings.on && settings.permission === 'granted'
  const cfg = useRef(settings)
  cfg.current = settings
  const openRef = useRef(onOpenRun)
  openRef.current = onOpenRun
  const recent = useRef([])

  // 브라우저 설정에서 권한이 바뀌었을 수 있다 — 포커스를 되찾을 때 다시 읽는다
  useEffect(() => {
    window.addEventListener('focus', refreshPermission)
    return () => window.removeEventListener('focus', refreshPermission)
  }, [])

  useEffect(() => {
    if (!live) return undefined
    const releaseAwake = keepActivityAwake()
    const removeWarmup = installChimeWarmup()
    const notify = (kind, key, name, node, runId) => {
      const decision = decideNotice({
        kind, enabled: cfg.current.on, permission: cfg.current.permission, key, now: Date.now(), recent: recent.current,
        visible: document.visibilityState === 'visible', focused: document.hasFocus(),
      })
      if (!decision.send) return
      const { title, body } = noticeText(kind, name, node)
      if (sendNotice({ title, body, tag: key, runId, sound: cfg.current.sound, onOpenRun: (id) => openRef.current && openRef.current(id) })) {
        recent.current = decision.recent
      }
    }
    const off = onActivityEvent((ev) => {
      if (ev.type === 'waiting') { notify('waiting', `wait:${ev.run_id}:${ev.node}`, ev.name, ev.node, ev.run_id); return }
      if (ev.type !== 'ended') return
      // 끝난 run 의 최종 상태는 한 번만 읽는다(사건당 한 번 — 폴링이 아니다). 못 읽으면 알리지 않는다.
      Promise.resolve(api.run(ev.run_id)).then((r) => {
        const kind = endedKind(r && r.status)
        notify(kind, `run:${ev.run_id}`, ev.name, null, ev.run_id)
      }).catch(() => {})
    })
    return () => { off(); releaseAwake(); removeWarmup() }
  }, [live])
}

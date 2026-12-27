// 알림 채널(D182)의 화면 데이터 — `GET /api/notifications` 한 번과 "채널 · 구독이 바뀌었다" 는 창 사건 하나. Settings(모달)에서 채널을
// 더하거나 고치거나, 다른 Alerts 칸이 구독을 저장하면 열려 있는 Alerts 칸이 다시 읽는다 — 따로 폴링하지 않는다.
import { useEffect, useState } from 'react'
import { api } from '../api.js'

export const CHANNELS_CHANGED = 'nabla:notification-channels-changed'

export function announceChannels() {
  window.dispatchEvent(new Event(CHANNELS_CHANGED))
}

/** [채널 · 구독, 갈아 끼우기]. 못 읽으면 null 이다(칸을 그리지 않는다). `active` 가 거짓이면 읽지 않고, `key` 가 바뀌면 다시 읽는다. */
export function useNotificationChannels(active = true, key = null) {
  const [data, setData] = useState(null)
  useEffect(() => {
    if (!active) return undefined
    let stale = false
    const read = () => api.notifications()
      .then((r) => { if (!stale) setData(r) })
      .catch(() => { if (!stale) setData(null) })
    read()
    window.addEventListener(CHANNELS_CHANGED, read)
    return () => { stale = true; window.removeEventListener(CHANNELS_CHANGED, read) }
  }, [active, key])
  return [data, setData]
}

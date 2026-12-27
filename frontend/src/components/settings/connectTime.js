import { useEffect, useState } from 'react'

// Settings › Computers 의 시각 - 만료 시각은 초 · 밀리초 · ISO 글 가운데 하나로 온다
export function parseEpochMs(value) {
  if (value == null || value === '') return null
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value > 1e12 ? value : value * 1000
  }
  if (typeof value === 'string') {
    const num = Number(value)
    if (Number.isFinite(num) && value.trim() !== '') return num > 1e12 ? num : num * 1000
    const parsed = Date.parse(value)
    return Number.isNaN(parsed) ? null : parsed
  }
  return null
}

export function formatCountdown(expiresAt, nowMs) {
  const target = parseEpochMs(expiresAt)
  if (target === null) return null
  const leftSec = Math.max(0, Math.ceil((target - nowMs) / 1000))
  if (leftSec <= 0) return 'Expired'
  const mins = Math.floor(leftSec / 60)
  const secs = leftSec % 60
  return `Expires in ${mins}:${String(secs).padStart(2, '0')}`
}

/** `on` 이 `ms` 동안 이어졌는가 */
export function useLasting(on, ms) {
  const [lasting, setLasting] = useState(false)
  useEffect(() => {
    if (!on) return undefined
    const timer = setTimeout(() => setLasting(true), ms)
    return () => { clearTimeout(timer); setLasting(false) }
  }, [on, ms])
  return lasting
}

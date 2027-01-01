// 뼈대(skeleton) — 목록 · 카드 · 표의 첫 그림 자리에 서는 panel2 막대 · 원(ui-overhaul §6.5). 모양과 빛은 index.css 의 `.skeleton` 이 맡고
// (첫 그림에 바로 서고 빛은 1초 뒤부터) 이 부품은 크기만 받는다. 로딩 표시는 셋뿐이고 섞지 않는다 — 글 빛 · 뼈대 · 막대.
//   · Skeleton — 내용 자리와 같은 크기를 `className`(h-4 w-32 같은 유틸) 또는 `width` · `height`(숫자는 px)로 준다. 크기가 없으면 높이 0 이다.
//     `circle` 은 원이고 한쪽만 주면 다른 쪽이 따라온다. 반경은 기본 md 이며 `rounded-*` 로 덮는다. 스크린리더에는 숨긴다(aria-hidden).
//   · SkeletonLines — 줄어드는 막대 `rows` 줄(기본 3). 호출부는 무엇을 부르는 중인지 `label` 로 말한다(`Loading agents`) — 맨 `Loading` 은 쓰지
//     않는 말이고 기본값은 빠뜨렸을 때의 안전망일 뿐이다. 글은 sr-only 이고 래퍼가 role="status" 다.
//   · useHold · soon — 여러 읽기를 모아 한 번에 그려 늦은 답이 단추를 밀지 않게 하는 기다림의 끝이다. 답 하나가 늦거나 오지 않아도 화면은 선다.
import { useEffect, useState } from 'react'

const HOLD_MS = 1200
const SOON_MS = 500

/** 다 읽었으면(`ready`) 연다. 하나가 늦으면 `ms` 뒤에 있는 것부터 보인다. 한 번 연 문은 다시 닫히지 않는다 */
export function useHold(ready, ms = HOLD_MS) {
  const [open, setOpen] = useState(Boolean(ready))
  useEffect(() => {
    if (open) return undefined
    if (ready) { setOpen(true); return undefined }
    const timer = setTimeout(() => setOpen(true), ms)
    return () => clearTimeout(timer)
  }, [open, ready, ms])
  return open || Boolean(ready)
}

/** 곁들이는 읽기를 `SOON_MS` 까지만 기다린다 - 늦거나 실패하면 null 이다 */
export const soon = (read) => Promise.race([
  Promise.resolve(read).catch(() => null),
  new Promise((done) => { setTimeout(() => done(null), SOON_MS) }),
])

export default function Skeleton({ className = '', circle = false, width, height, testId, style }) {
  const w = width ?? (circle ? height : undefined)
  const h = height ?? (circle ? width : undefined)
  return (
    <span aria-hidden="true" data-testid={testId} className={`skeleton block ${circle ? 'rounded-full shrink-0' : ''} ${className}`}
      style={{ ...(w != null ? { width: w } : {}), ...(h != null ? { height: h } : {}), ...style }} />
  )
}

export function SkeletonLines({ rows = 3, className = '', label = 'Loading', testId }) {
  const n = Math.max(0, Math.floor(rows) || 0)
  // 마지막 줄이 40% 에 닿도록 줄마다 같은 폭씩 줄인다(한 줄이면 100%)
  const step = n > 1 ? Math.min(14, 60 / (n - 1)) : 0
  return (
    <div role="status" data-testid={testId} className={`flex flex-col gap-2 ${className}`}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: n }, (_, i) => <Skeleton key={i} className="h-3" width={`${Math.round(100 - i * step)}%`} />)}
    </div>
  )
}

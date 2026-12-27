// 목록이 상세를 고르는 화면의 틀(D698) - 왼쪽 회색 사이드바(`nav`)와 오른쪽 흰 캔버스(`children`). 채팅 엔진의 사이드바와 같은 폭 · 면이다(index.css 의 `chat-first layout`).
// 좁은 창(900px 아래)은 한 칸만 보인다 - `pane` 이 'list' 면 사이드바, 'detail' 이면 캔버스이고, 캔버스에는 목록으로 돌아가는 Back 이 선다(`onBack`).
// 숨기는 것은 CSS(`.split` 의 `data-pane`)이고 숨은 칸은 마운트로 남으므로, 그 칸에 숨었다고 알린다(`lib/paneShown.js` - 드러낸 메일이 숨은 칸에 남지 않게, D703).
// 쪽 머리 아래에 서는 틀(Studio · Providers)은 `underHead` 로 목록 열을 머리와 같은 바탕에 둔다 - 머리와 열 사이에 가로 경계가 보이지 않는다(D769).
// 스펙이 `aside` · `main` 을 전역으로 찾으므로(레일 · 본문) 이 틀은 그 둘을 그리지 않는다
import { useSyncExternalStore } from 'react'
import IconButton from '../IconButton.jsx'
import { IconArrowLeft } from '../icons.jsx'
import { Shown } from '../../lib/paneShown.js'

// 두 칸이 함께 서는 폭 - index.css 의 좁은 창 규칙(`@media (max-width: 899px)`)과 같은 경계다(tests/governance/test_email_privacy.py 가 둘을 맞댄다)
const WIDE = '(min-width: 900px)'
let wideMedia = null
const wideQuery = () => {
  if (!wideMedia && typeof window !== 'undefined' && window.matchMedia) wideMedia = window.matchMedia(WIDE)
  return wideMedia
}
const subscribeWide = (change) => {
  const query = wideQuery()
  query?.addEventListener('change', change)
  return () => query?.removeEventListener('change', change)
}

/** 사이드바와 캔버스가 함께 서는 폭인가(900px 이상). 좁은 창은 한 칸씩 보인다 */
export function useWideSplit() {
  return useSyncExternalStore(subscribeWide, () => wideQuery()?.matches ?? true, () => true)
}

/** 좁은 창에서만 서는 뒤로 - 캔버스의 화면이 제 머리 띠에 세운다(DetailFrame 의 `onBack`). 넓은 창이면 null 이다 */
export function useSplitBack(setPane) {
  return useWideSplit() ? null : () => setPane('list')
}

export default function SplitView({ nav, pane = 'list', onBack = null, backLabel = 'Back', navLabel, underHead = false, testId, children }) {
  const wide = useWideSplit()
  return (
    <div className="split" data-pane={pane} data-under-head={underHead || undefined} data-testid={testId}>
      <section className="split-nav" aria-label={navLabel}><Shown when={wide || pane !== 'detail'}>{nav}</Shown></section>
      <div className="canvas">
        {onBack && pane === 'detail' && !wide && (
          <div className="flex shrink-0 items-center px-3 pt-2">
            <IconButton label={backLabel} icon={IconArrowLeft} size="md" onClick={onBack} />
          </div>
        )}
        <Shown when={wide || pane !== 'list'}>{children}</Shown>
      </div>
    </div>
  )
}

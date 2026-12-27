// `Upgrade your plan` 단추 - Pro 가 필요한 자리마다 같은 이름 · 같은 길(lib/upgradePlan.js)이다. `variant` 는 겉만 고른다:
// `primary` · `secondary`(단추 - `small` 이면 작은 단추, 창의 동작 줄에서는 다른 단추와 같은 크기로 `small={false}`), `link`(글 사이의 글자 단추).
// 셸이 브라우저를 열지 못하면 단추 아래에 그 말이 선다(`role="alert"`) - 다시 누르면 지운다. 답은 마지막 누름의 것만 쓴다:
// 빠르게 두 번 누르면 늦게 온 첫 답이 둘째 누름의 성공을 덮지 않고, 사라진 단추에는 답을 쓰지 않는다.
import { useLayoutEffect, useRef, useState } from 'react'
import { UPGRADE_LABEL, UPGRADE_OPEN_FAILED, openUpgradePage } from '../lib/upgradePlan.js'

const LOOK = { primary: 'btn-primary', secondary: 'btn-secondary', link: 'link-btn' }

export default function UpgradePlanButton({ variant = 'secondary', small = true, testId = 'upgrade-plan' }) {
  const [failed, setFailed] = useState(false)
  const seqRef = useRef(0)
  useLayoutEffect(() => () => { seqRef.current += 1 }, [])        // 정리가 DOM 에서 빠지는 그 자리에서(동기) 돈다 - 부모의 레이아웃 효과 안에서 풀린 늦은 답도 막는다
  const look = LOOK[variant] || LOOK.secondary
  const open = async () => {
    const mine = ++seqRef.current
    setFailed(false)
    const answer = await openUpgradePage()
    if (mine === seqRef.current) setFailed(!answer.ok)
  }
  return (
    <span className="inline-flex flex-col items-start gap-1">
      <button type="button" className={variant !== 'link' && small ? `${look} btn-sm` : look} onClick={open} data-testid={testId}>
        {UPGRADE_LABEL}
      </button>
      {failed && <span role="alert" className="text-xs text-err" data-testid={`${testId}-error`}>{UPGRADE_OPEN_FAILED}</span>}
    </span>
  )
}

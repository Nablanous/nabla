// 사용량 화면 두 곳(사이드바 팝오버 · Usage 탭)이 같이 쓰는 조각 — 계정 머리(벤더 로고 · 계정 이름 · 가린 메일 · 플랜)와 가는 사용률 막대.
// 한 계정이 두 화면에서 같은 모양 · 같은 말로 보이게 하는 자리다(ux08 사이드바 사용률과 Usage 탭의 계정 카드를 한 디자인으로 묶었다).
// 메일은 서버가 토큰 · 프로필에서 읽을 수 있을 때만 오고 가린 글(PrivateText, D703)로만 선다 — 모르면 그 자리가 비고 짐작해 채우지 않는다.
import HarnessLogo from './HarnessLogo.jsx'
import PrivateText, { PrivateInline } from './PrivateText.jsx'
import { displayedPercent } from '../lib/usageBar.js'

// 채움은 무채색이고 다 찬 것만 빨갛다(디자인 표준 - 파랑은 키보드 초점 · 선택 · 문서 링크에만 쓴다)
export const SEV_FILL = { normal: 'bg-mut', warning: 'bg-mut', critical: 'bg-err' }

/** 가는 사용률 막대 — 채움 폭은 보이는 숫자(`used` 면 사용률, `left` 면 남은 %)를 따르고 색은 사용량 기준이다.
 *  알약이 아니라 2px 모서리의 가는 막대다(D710 - 4 ~ 8px 높이의 막대 · 계기는 2px). 길과 채움이 같은 모서리라 채움의 끝이 길 안에서 둥글게 남지 않는다 */
export function UsageBar({ percent, mode = 'used', severity, track = 'bg-panel2', className = 'w-10', height = 'h-1.5' }) {
  const shown = displayedPercent(percent, mode)
  return (
    <span aria-hidden="true" className={`block ${height} shrink-0 overflow-hidden rounded-[2px] ${track} ${className}`}>
      <span data-testid="usage-bar-fill" className={`block h-full rounded-[2px] ${SEV_FILL[severity] || 'bg-mut'}`} style={{ width: `${shown}%` }} />
    </span>
  )
}

/** 계정 머리(D703) — 벤더 로고 · 계정 이름(`Claude` · 이름표가 있으면 `Claude (work)`) · 플랜. 아랫줄은 가린 메일(`account-email` - 모르면 없다)과, 같은 벤더의 계정이
 *  여럿일 때만(`among`) 기본 계정의 `CLI sign-in` 이다(D769 - 하나뿐이면 가를 것이 없다). 둘 다 없으면 아랫줄이 없다. 이름표에 메일을 적었으면 그 메일도 가린다. */
export function AccountHeading({ vendor, vendorLabel, email, label, plan, isDefault, among = true, logo = 20, kind = null }) {
  // `kind: quota` — 벤더 로그인이 아니라 Nabla 가 세는 몫(Del 의 월간 한도, D581)이다. 메일 · CLI 로그인 대신 몫이 걸린 모델과 "사람마다 한 달" 을 말한다
  if (kind === 'quota') {
    return (
      <div className="flex min-w-0 items-center gap-2.5">
        <span className="shrink-0"><HarnessLogo agentRef={vendor} size={logo} /></span>
        <div className="min-w-0 flex-1">
          <div data-testid="account-heading-name" className="truncate font-medium text-ink" title={label || vendorLabel}>{label || vendorLabel}</div>
          <div className="truncate text-xs text-dim">{vendorLabel} · your monthly quota</div>
        </div>
        {plan ? <span className="chip shrink-0" title={`Plan: ${plan}`}>{plan}</span> : null}
      </div>
    )
  }
  const signIn = isDefault && among
  return (
    <div className="flex min-w-0 items-center gap-2.5">
      <span className="shrink-0"><HarnessLogo agentRef={vendor} size={logo} /></span>
      <div className="min-w-0 flex-1">
        <div data-testid="account-heading-name" className="truncate font-medium text-ink">
          {vendorLabel}{label ? <> (<PrivateInline text={label} />)</> : null}
        </div>
        {email || signIn ? (
          <div className="flex min-w-0 items-center gap-3 text-xs text-dim">
            {signIn ? <span className="shrink-0">CLI sign-in</span> : null}
            {email ? <PrivateText value={email} testId="account-email" /> : null}
          </div>
        ) : null}
      </div>
      {plan ? <span className="chip shrink-0" title={`Plan: ${plan}`}>{plan}</span> : null}
    </div>
  )
}

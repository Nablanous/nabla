// 에이전트 상태 표시(M1) — Agents 의 카드와 상세가 같이 쓰는 조각.
//   · UsageLimitBadge — 사용량 한도 배지(`Usage limit reached`).
//   · UsageLine — 사용량 한 줄(막대 · 퍼센트 · 리셋까지, D198). 카드와 상세의 Status 가 같이 쓴다(D522 · D524).
//   · ProbeResult — Test(옛 Probe) 결과: 머리 한 줄(`Works · 3.2s` · `Didn't work — …`) + 접힌 `Details`(argv·스트림·재개·왕복 시간·답·경고·이유 - 옛 한 줄 그대로).
// 원천은 lib/useAgentStatus.js(캐시 공유). 여기는 그리기만 한다.
import StateWord from './StateWord.jsx'
import PrivateText, { PrivateInline } from './PrivateText.jsx'
import { hasEmail } from '../lib/privateText.js'
import Notice from './Notice.jsx'
import { UsageBar } from './UsageParts.jsx'
import { API_RUNTIMES } from '../lib/nodeFamily.js'
import { startedByNabla } from '../lib/agentCard.js'
import { probeAnswer, probeHeadline } from '../lib/agentsCopy.js'
import {
  USAGE_LIMITED_LABEL_EN,
  extractUsageLimit,
  fmtClock,
  fmtResetTime,
  relTime,
} from '../lib/format.js'

/** `Test connection` 을 돌릴 수 있는 에이전트인가 - 시험은 CLI 를 팀의 길로 한 번 부른다. API 에이전트에는 부를 CLI 가 없고, Nabla 가 사람의 키로 띄우는 하네스(DeepSeek)는
 *  비용의 상한을 구할 수 없어 서버가 늘 거절한다(D880). 그 하네스가 도는지는 엔진이 띄워 본 결과(상태 줄)가 말한다. */
export const canProbe = (agent) => !API_RUNTIMES.has(agent?.runtime) && !startedByNabla(agent?.harness_id)

// 사용량 한 줄 — `agentCard.cardUsage` 의 값(그 계정 · 모델에 걸리는 창 중 지금 쓸 수 있는 버킷)을 막대 · 퍼센트 · 리셋까지로 그린다. 값이 없으면(쿼터를 모른다)
// 카드는 높이만 지키는 빈칸이 필요하고(`placeholder`) 상세는 줄째 숨긴다
export function UsageLine({ usage, testId = undefined, placeholder = false }) {
  if (!usage) return placeholder ? <div className="h-4 shrink-0" aria-hidden="true" /> : null
  const tone = usage.severity === 'critical' ? 'text-err' : usage.severity === 'warning' ? 'text-warn' : 'text-mut'
  return (
    <div className="h-4 shrink-0 flex items-center gap-1.5 text-xs leading-4 tabular-nums min-w-0" data-testid={testId}
      title={usage.title}>
      <UsageBar percent={usage.percent} mode="used" severity={usage.severity} className="w-14" />
      <span className={`shrink-0 ${tone}`}>{usage.text}</span>
      {usage.suffix && <span className="text-dim truncate min-w-0">· {usage.suffix}</span>}
    </div>
  )
}

// 사용량 한도 배지 — Agents 카드·상세·Runs·노드 패널이 같은 조각을 쓴다. 글은 영어 한 벌이다(서버가 보낸 한국어 `label` 은 그리지 않는다, C13).
// 계정 메일은 알고 `showEmail` 일 때만 가린 글(PrivateText)로 서고, 끄면 DOM 에도 없다. 칩의 툴팁(`title`)에는 메일을 싣지 않는다(D703 - 메일이 든 서버 이유도 뺀다).
// 리셋 시각은 파싱 가능할 때만 로컬 시각으로 보이며 모르면 생략한다.
// `oneLine` - 한 줄 높이로 고정된 자리(Agent Hub 카드의 아래 줄)용이다. 배지와 리셋 시각은 줄바꿈되는 두 조각이라 그 자리에서는 둘째 줄이 잘렸다(D524).
// 그래서 칩 하나만 보이고(좁으면 글자가 말줄임으로 줄어든다) 리셋 시각은 칩의 툴팁과 스크린 리더 글로 남는다.
export function UsageLimitBadge({ usageLimit, email: fallbackEmail = null, showEmail = true, oneLine = false, compact = false, className = '' }) {
  const ul = extractUsageLimit(usageLimit?.status === 'usage_limited' ? { usage_limit: usageLimit } : usageLimit, fallbackEmail)
  if (!ul) return null
  const email = ul.email || fallbackEmail || null
  const resetText = fmtResetTime(ul.resets_at)
  const titleParts = [
    'The connected account has hit its usage limit',
    resetText ? `Resets ${resetText}` : null,
    ul.reason && !hasEmail(ul.reason) ? ul.reason : null,
  ].filter(Boolean)
  return (
    <span className={`inline-flex items-center gap-1.5 ${oneLine ? 'min-w-0 max-w-full' : 'flex-wrap'} ${className}`.trim()}
      data-testid="usage-limit-status" data-status="usage_limited">
      <StateWord tone="waiting" data-testid="usage-limit-badge" data-status="usage_limited" title={titleParts.join(' · ')}>{USAGE_LIMITED_LABEL_EN}</StateWord>
      {email && showEmail && <PrivateText value={email} testId="usage-limit-email" className="text-xs text-dim max-w-[200px]" />}
      {resetText && (
        <span className={oneLine ? 'sr-only' : 'text-xs text-dim tabular-nums whitespace-nowrap'} data-testid="usage-limit-reset" title={ul.resets_at}>
          {compact ? resetText : `Resets ${resetText}`}
        </span>
      )}
    </span>
  )
}

export function ProbeAge({ lastProbe }) {
  const at = typeof lastProbe === 'string' ? lastProbe : lastProbe?.at
  const stamp = Date.parse(at)
  const age = Date.now() - stamp
  const old = Number.isFinite(stamp) && age > 7 * 86400_000
  const ul = typeof lastProbe === 'object' ? extractUsageLimit(lastProbe) : null
  return <span className="text-xs text-dim" data-testid="probe-age">
    {lastProbe ? <>{ul ? USAGE_LIMITED_LABEL_EN : (lastProbe.ok === false ? 'Test failed' : 'Tested')}
      {Number.isFinite(stamp) ? ` · ${age >= 86400_000 ? `${Math.floor(age / 86400_000)}d ago` : relTime(at)}` : ''}
      {lastProbe.version ? ` · CLI v${lastProbe.version}` : ''}</> : 'Not tested yet'}
    {old && <span className="ml-1" title={`Last tested ${fmtClock(at)} — test again after updating the CLI`}>· Test again</span>}
  </span>
}

// Test 의 결과(S24) - 머리는 한 줄이다: 성공 `Works · 3.2s`, 실패 `Didn't work`(lib/agentsCopy.js 의 `probeHeadline`)와 다시 시험(`again`). 사용량 초과는 옛대로
// 배지(UsageLimitBadge)가 머리를 말한다. 옛 한 줄(argv · 스트림 · 재개 · 시간 · 버전 · 답 · 경고 · 원문 이유)은 지우지 않고 접힌 `Details` 안에 그대로 둔다(P2: 감사 · 디버그).
// 그 줄은 CLI 가 낸 글(명령 인자의 폴더 · 답 · 까닭 · 오류 · 경고)이라 로그인 계정의 메일이 들 수 있다 - 줄 전체를 한 문장으로 모아 글 속 주소만 가린 글로 그린다(D703).
// 접힌 Details 의 DOM 에도 가림 글뿐이고, 드러낸 주소는 가린 글이 접힘 · 탭 이동에서 스스로 거둔다
export function ProbeResult({ res, onClose = null, again = null }) {
  if (!res) return null
  const ul = extractUsageLimit(res)
  const head = probeHeadline(res)
  const argv = Array.isArray(res.headless) ? res.headless : res.headless?.args
  // ACP 의 재개는 프로토콜의 능력 선언(reopen)을 읽은 값이라 null 은 "안 됨"이다 — 같은 결과의 경고가 그렇게 말한다.
  // CLI 프로브는 한 번 호출이라 재개를 재지 않으므로 null 이 "안 쟀다" 다.
  const resume = res.transport === 'acp' ? (res.resume ? ' · resume advertised' : ' · no resume') : (res.resume ? ' · resumable' : ' · resume not checked')
  const line = [
    res.ok ? 'measured' : ul ? USAGE_LIMITED_LABEL_EN : 'probe failed',
    argv?.length ? ` · ${argv.join(' ')}` : '',
    res.stream?.format ? ` · stream ${res.stream.format}` : res.ok ? ' · streaming not checked' : '',
    res.ok ? resume : '',
    res.seconds != null ? ` · ${res.seconds}s` : '',
    res.version ? ` · CLI v${res.version}` : '',
    res.answer ? ` · "${probeAnswer(res.answer)}"` : '',
    (res.reason || res.error) && !res.ok ? ` — ${res.reason || res.error}` : '',
  ].join('')
  return (
    <Notice tone={res.ok ? 'ok' : ul ? 'warn' : 'err'} testId="probe-result" onClose={onClose} action={res.ok || ul ? null : again}
      title={<>
        {ul && <UsageLimitBadge usageLimit={ul} />}
        {!(ul && !res.ok) && <span data-testid="probe-headline"><PrivateInline text={head.text} /></span>}
      </>} detailsTestId="probe-details">
      {res.error && !ul ? (
        <div className="mt-1 text-xs font-mono text-err whitespace-pre-wrap break-all"><PrivateInline text={String(res.error)} /></div>
      ) : (
        <div className={`mt-1 text-xs font-mono whitespace-pre-wrap break-all ${res.ok ? 'text-ok' : ul ? 'text-warn' : 'text-err'}`}>
          <PrivateInline text={line} />
          {/* 성공했는데 노란 줄이 붙으면 사람은 노란 줄부터 읽는다 — 성공의 경고는 회색 한 줄이다(S7). */}
          {(res.warnings || []).length > 0 && (
            <div className={res.ok ? 'text-dim mt-0.5' : 'text-warn mt-0.5'}><PrivateInline text={res.warnings.join(' · ')} /></div>
          )}
        </div>
      )}
    </Notice>
  )
}

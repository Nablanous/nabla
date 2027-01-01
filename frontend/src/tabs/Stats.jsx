// 사용량 탭(Usage) — 한 화면에 기간 · 타일 · 구독 한도 · 갈래 · 날짜별 막대(D671, 플랫폼 설계 4).
// 구독 한도는 설정 묶음 하나(`.settings-group`)에 계정마다 한 줄이다(D701 - 옛 판은 계정마다 카드 한 장이었다): 로고 · 이름 · 메일 · 상태(점 + 낱말) · 창별 막대 · 리셋 시각.
// 기간 · 타일 · 갈래 · 날짜별 막대는 `GET /api/usage/summary`(run 원장 + 엔진의 턴 보고, features/usage/*)이고, 구독 한도는 예전 그대로 Nabla 자기의 읽기
// (`GET /api/usage`, 공용 저장소 lib/liveData.js - 사이드바와 나눠 쓴다)다. 이번 판은 한도 읽기를 바꾸지 않는다(플랫폼 결정 1.7).
// 모든 provider/필드는 누락·null 안전 — 백엔드가 없어도 에러 UI 로 폴백. 계정 칸(`accounts[]`)이 없는 옛 응답은 프로바이더마다
// 기본 계정 하나로 읽는다(lib/usageBar.js 의 `accountsOf` — 사이드바와 같은 규칙).
// 엔진 자기 Usage 페이지(디스크의 모든 transcript 스캐너)의 숫자는 이 화면에 들지 않는다 - run 과 겹쳐 센다.
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { refreshRegistry, refreshUsage, useLiveRegistry, useLiveUsage } from '../lib/liveData.js'
import { fullWhen } from '../lib/fullWhen.js'
import { agentOuterName } from '../lib/agentCard.js'
import { IDLE_HINT, PROBLEM_LABEL, PROVIDERS, accountProblem, accountsOf, failureLabel, groupByVendor, severityOf, spendText, vendorName } from '../lib/usageBar.js'
import { IconGauge } from '../components/icons.jsx'
import StateWord from '../components/StateWord.jsx'
import ActivityIndicator from '../components/ActivityIndicator.jsx'
import EmptyState from '../components/EmptyState.jsx'
import SegTabs from '../components/SegTabs.jsx'
import ErrorState from '../components/ui/ErrorState.jsx'
import FoldRow from '../components/FoldRow.jsx'
import HarnessLogo from '../components/HarnessLogo.jsx'
import { AccountHeading, SEV_FILL } from '../components/UsageParts.jsx'
import AccountFixButtons from '../features/accounts/AccountFixButtons.jsx'
import ChangeFolderForm from '../features/accounts/ChangeFolderForm.jsx'
import { accountEnvName } from '../features/accounts/accountDraft.js'
import { fixActions } from '../features/accounts/accountFix.js'
import { useAccountLogin } from '../features/accounts/useAccountLogin.jsx'
import { duplicateSignInNotice } from '../lib/signInCard.js'
import AccountResultNotice from '../components/Notice.jsx'
import UsageTiles, { UsageTilesSkeleton } from '../features/usage/UsageTiles.jsx'
import UsageBreakdown, { BreakdownSkeleton } from '../features/usage/UsageBreakdown.jsx'
import UsageByDay from '../features/usage/UsageByDay.jsx'
import useUsageSummary from '../features/usage/useUsageSummary.js'
import { PERIODS, ageText as updatedText, isEmptyPeriod } from '../features/usage/usageModel.js'

// 상대 시간 — "in 3d 22h" / "in 42m" / 과거면 null
const fmtRel = (ms) => {
  if (ms <= 0) return null
  const mins = Math.floor(ms / 60_000)
  const d = Math.floor(mins / 1440)
  const h = Math.floor((mins % 1440) / 60)
  const m = mins % 60
  if (d > 0) return `in ${d}d ${h}h`
  if (h > 0) return `in ${h}h ${m}m`
  return `in ${Math.max(1, m)}m`
}

// 리셋 줄 — "Resets in 3d 22h"(과거면 "Already reset"). 정확한 때는 툴팁이다(브라우저 로컬 tz, D769 - 같은 때를 두 번 적지 않는다)
function ResetLine({ iso, now, label = 'Resets' }) {
  if (!iso) return null
  const d = new Date(iso)
  if (isNaN(d)) return null
  const rel = fmtRel(d.getTime() - now)
  return <div className="text-xs text-dim tabular-nums" title={fullWhen(iso) || undefined}>{rel ? `${label} ${rel}` : 'Already reset'}</div>
}

// 게이지 1줄 — 라벨(지금 쓰는 창은 `Active`) / 채움 바 / 사용 %(남은 %는 툴팁) / 리셋 줄
function Gauge({ label, percent, severity = 'normal', isActive = false, resetsAt, now, extra = null }) {
  const p = typeof percent === 'number' && isFinite(percent) ? Math.max(0, percent) : null
  const width = p == null ? 0 : Math.min(100, p)
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm text-mut">
          {label}
          {isActive && <span className="text-dim"> · Active</span>}
        </span>
        {extra}
      </div>
      <div className="h-1.5 rounded-[2px] bg-panel2 overflow-hidden">
        <div className={`h-full rounded-[2px] ${SEV_FILL[severity] || 'bg-mut'}`} style={{ width: width + '%' }} />
      </div>
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs tabular-nums text-ink">
          {p == null ? <span className="text-dim">—</span> : <span title={`${+Math.max(0, 100 - p).toFixed(1)}% left`}>{+p.toFixed(1)}% used</span>}
        </span>
        <ResetLine iso={resetsAt} now={now} />
      </div>
    </div>
  )
}

// 데이터 품질 낱말 — provider 별 quality 필드. 벤더가 준 그대로의 값(measured)은 말하지 않고, 어림인 것만 흐린 글로 밝힌다(D701 → D769)
const QUALITY = {
  derived: { label: 'Derived', title: 'Computed from measured data' },
  estimated: { label: 'Estimated', title: 'Lower-bound estimate from logs' },
  unknown: { label: 'Unknown', title: 'No token or quota measurement is available' },
}
function QualityBadge({ quality }) {
  const q = QUALITY[quality]
  if (!q) return null
  return <span className="text-dim" title={q.title} data-testid="usage-quality">{q.label}</span>
}

const Notice = ({ children, err = false }) => (
  <div className={`text-sm ${err ? 'text-err' : 'text-dim'}`}>{children}</div>
)

// 계정 상태 → 상태 낱말의 tone 과 이름(StateWord). `unknown` 은 벤더가 계정 한도를 알려 주지 않는 경우다(Grok) — 0 도 무제한도 아니다.
// 막힘의 이름 셋(`Not connected` · `Login expired` · `Usage unavailable`)은 사이드바 줄 · Settings 계정 줄과 같은 낱말이다(`usageBar.PROBLEM_LABEL`).
const ACCOUNT_STATUS = { ok: ['ok', 'Connected'], error: ['err', PROBLEM_LABEL.unavailable], auth_expired: ['warn', PROBLEM_LABEL['login-expired']],
  no_auth: ['warn', PROBLEM_LABEL['not-connected']], no_data: ['unknown', 'No usage data yet'], unavailable: ['warn', PROBLEM_LABEL.unavailable],
  unknown: ['unknown', 'Quota unknown'] }
const PROBLEM_TONE = {
  'plan-inactive': 'warn',
  refused: 'warn',
  'limit-reached': 'warn',
  'login-expired': 'warn',
  'not-connected': 'warn',
  unavailable: 'err',
}
// 기본 계정(이 기계의 CLI 로그인)에만 붙는 벤더별 안내 — 더한 계정은 경로나 로그인이 틀린 것이라 일반 문구를 쓴다
const DEFAULT_HINT = {
  claude: { no_auth: 'Log in to claude in a terminal and it shows up here' },
}
// 상태 낱말의 툴팁 - 왜 값이 없는지(낱말이 이미 상태를 말하므로 줄을 하나 더 쓰지 않는다, D769)
const STATUS_TIP = { codex: { no_data: 'Codex has no session records on this computer yet' } }
// 품질 배지의 기본값 — 서버가 품질을 싣지 않은 값에서 예전 카드가 쓰던 것
const DEFAULT_QUALITY = { claude: 'measured', codex: 'estimated' }
// 로그 관측치(요청 · 토큰)를 세는 벤더 — 이 기계의 CLI 로그(또는 Nabla 실행 결과)라 기본 계정의 것이다
const OBSERVED = new Set(['kimi', 'grok', 'antigravity'])

const ageText = (s) => (typeof s === 'number' && isFinite(s) && s >= 0
  ? (s >= 3600 ? `${Math.floor(s / 3600)}h ago` : `${Math.max(1, Math.round(s / 60))}m ago`) : null)

// 창 라벨 — kimi 는 사용/한도 개수까지 준다(`Weekly 120 / 400 (280 left)`). 금액 창(Del 의 월간 한도)은 쓴 금액 대 남은 금액이다
const windowLabel = (w) => {
  const base = w.label || w.id || 'Window'
  const spend = spendText(w)
  if (spend) return `${base} · ${spend}`
  if (w.used == null && w.limit == null) return base
  return `${base} ${w.used ?? '?'} / ${w.limit ?? '?'}${w.remaining != null ? ` (${w.remaining} left)` : ''}`
}

const objects = (list) => (Array.isArray(list) ? list.filter((w) => w && typeof w === 'object') : [])

// `quiet` - 너무 자주 물어 거절당했을 뿐이고, 다시 묻는 때를 아래 줄(`usage-retry-at`)이 말한다
function AccountNotice({ a, problem, quiet }) {
  if (problem?.kind === 'plan-inactive' || problem?.kind === 'refused') return <Notice>{problem.hint}</Notice>
  if (problem?.kind === 'limit-reached') return problem.reason ? <Notice>{problem.reason}</Notice> : null
  if (a.failure_kind === 'idle-token') return <Notice>{IDLE_HINT}</Notice>
  const hint = a.default !== false ? DEFAULT_HINT[a.vendor]?.[a.status] : null
  if (hint) return <Notice>{hint}</Notice>
  if (a.status === 'no_auth') return a.default === false ? <Notice>No credentials found at this path</Notice> : null
  if (a.status === 'auth_expired') return <Notice>Sign in to this account again</Notice>
  if (a.status === 'error') return quiet ? null : <Notice err>{failureLabel(a)}</Notice>
  if (a.status === 'unknown') return <Notice>{a.note || 'This vendor does not report an account quota'}</Notice>
  return null
}

// 기본 계정의 로그 관측치 — 요청 수와 토큰. 계정 한도가 아니다: 한도는 위의 창이고, 창이 없으면 "남은 한도" 로 읽히지 않게 말한다.
// 사용자 예산(kimi 주간 · grok 하루 토큰)이 있으면 그 대비 게이지를 그린다(percent 는 서버의 파생값).
function Observed({ p, now, hasQuota }) {
  if (p.status === 'no_data' || p.status === 'error' || p.status === 'auth_expired' || p.status === 'no_auth') return null
  const tok = p.tokens_today || null
  const hasTok = tok && typeof tok.total === 'number'
  const wk = p.tokens_week || null
  const hasWk = wk && typeof wk.total === 'number'
  const pct = typeof p.percent === 'number' && isFinite(p.percent) ? p.percent : null
  const quotaWeek = p.quota?.weekly_tokens
  const quotaDay = p.quota?.daily_tokens
  const gaugeLabel = quotaWeek != null
    ? `Weekly ${(wk?.total ?? 0).toLocaleString()} / ${quotaWeek.toLocaleString()} tok`
    : quotaDay != null
      ? `Today ${(tok?.total ?? 0).toLocaleString()} / ${quotaDay.toLocaleString()} tok`
      : 'vs configured quota'
  return (
    <div data-testid="usage-observed" className="space-y-1.5 border-t border-line pt-3">
      {p.requests_today != null && <div className="text-sm text-ink tabular-nums">{p.requests_today.toLocaleString()} observed calls today</div>}
      {hasTok ? (
        <div className="text-xs tabular-nums text-mut" title={`${tok.input == null ? '?' : tok.input.toLocaleString()} in, ${tok.output == null ? '?' : tok.output.toLocaleString()} out`}>
          {tok.total.toLocaleString()} tokens today
        </div>
      ) : null}
      {hasWk && (
        <div className="text-xs tabular-nums text-mut" title={`${(wk.input ?? 0).toLocaleString()} in, ${(wk.output ?? 0).toLocaleString()} out`}>
          {(wk.total ?? 0).toLocaleString()} tokens in 7 days
        </div>
      )}
      {!hasQuota && (pct != null
        ? <Gauge label={gaugeLabel} percent={pct} severity={severityOf({ percent: pct })} resetsAt={p.resets_at} now={now} />
        : <ResetLine iso={p.resets_at} now={now} />)}
      {!hasQuota && !p.quota_known && <div className="text-xs text-dim">Account quota unavailable</div>}
    </div>
  )
}

// 막힌 계정의 조치 - Settings 계정 줄과 같은 단추 · 같은 규칙(`fixActions`). Retry 는 어느 계정이든(표시 전용 포함) 다시 읽는다.
// Login · Change folder 는 Nabla 에 등록된 계정(`fix`)만 가진다 - 표시 전용 계정(Agent Hub › Providers 의 Usage accounts)과 기본 계정(이 기계의 CLI 로그인)은
// 로그인 카드를 열거나 폴더를 바꿀 등록이 없다.
function AccountFix({ a, problem, fix }) {
  const [changing, setChanging] = useState(false)
  const st = fix?.status
  const actions = fixActions({ problem, vendor: a.vendor, loggedIn: st?.logged_in ?? null, loginAvailable: !!fix && !!st?.login_available,
    relinkable: fix?.agent.relinkable === true })
  if (!problem || !(actions.billing || actions.login || actions.changeFolder || actions.retry)) return null
  return (
    <div className="space-y-1.5" data-testid={`usage-fix-${a.id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <AccountFixButtons id={a.id} vendor={a.vendor} actions={actions} changing={changing} onLogin={fix?.onLogin}
          onToggleChange={() => setChanging(!changing)} onRetry={() => refreshUsage(true)} />
      </div>
      {fix?.loginCard}
      {changing && actions.changeFolder && (
        <ChangeFolderForm id={a.id} name={fix.agent.name} envName={fix.agent.envName}
          onCancel={() => setChanging(false)}
          onSubmit={async (body) => { await fix.onRelink(body); setChanging(false) }} />
      )}
    </div>
  )
}

// 계정 한 줄 — 왼쪽에 벤더 로고 · 계정 이름 · 가린 메일(D703 - 모르면 없다) · 플랜(UsageParts 의 계정 머리), 오른쪽에 다음 리셋(창이 여럿일 때)과 상태(점 + 낱말),
// 그 아래 창별 막대 · 리셋 카운트다운. 값이 잘 오는 계정은 막대가 곧 상태라 낱말을 두지 않는다(D769). 숫자는 계정의 것이다: 같은 벤더의 다른 계정과 합치거나 나누지 않는다.
// 막힌 계정(`Not connected` · `Login expired` · `Usage unavailable`)은 상태 아래에 고치는 단추가 붙는다.
function AccountRow({ a, among, provider, now, fix = null }) {
  const problem = accountProblem(a, { now })
  const [tone, statusName] = problem
    ? [PROBLEM_TONE[problem.kind] || 'warn', problem.label]
    : (ACCOUNT_STATUS[a.status] || ['warn', 'Status unknown'])
  const isDefault = a.default !== false
  const windows = objects(a.windows)
  const earlier = windows.length ? [] : objects(a.last_ok?.windows)
  const okAt = earlier.length ? Date.parse(a.last_ok.as_of) : NaN
  const waits = Date.parse(a.retry_at) > now
  const quiet = waits && a.failure_kind === 'rate-limited'
  const asOf = ageText(a.stale_seconds)
  const quality = a.quality || (isDefault && windows.length ? DEFAULT_QUALITY[a.vendor] : null)
  const nextReset = windows.map((w) => Date.parse(w.resets_at)).filter((t) => Number.isFinite(t) && t > now).sort((a, b) => a - b)[0]
  return (
    <div data-testid={`usage-account-${a.id}`} className="space-y-3 px-4 py-3">
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        <div className="min-w-0 flex-1">
          <AccountHeading vendor={a.vendor} vendorLabel={vendorName(a.vendor)} email={a.email} label={a.label}
            plan={a.plan || (earlier.length ? a.last_ok.plan : null)} isDefault={isDefault} among={among} logo={24} kind={a.kind || null} />
        </div>
        {nextReset && windows.length > 1 && <span data-testid="next-reset"><ResetLine label="Next reset" iso={new Date(nextReset).toISOString()} now={now} /></span>}
        <span className="status-text empty:hidden" title={isDefault ? STATUS_TIP[a.vendor]?.[a.status] : undefined}>
          {tone !== 'ok' && <StateWord tone={quiet ? 'unknown' : tone}>{statusName}</StateWord>}
          <QualityBadge quality={quality} />
        </span>
      </div>
      {a.source && <div className="min-w-0 truncate font-mono text-xs text-dim" title={a.source}>{a.source}</div>}
      <AccountNotice a={a} problem={problem} quiet={quiet} />
      <AccountFix a={a} problem={problem} fix={fix} />
      {waits && <div data-testid="usage-retry-at">
        <ResetLine label="Next check" iso={a.retry_at} now={now} />
      </div>}
      {windows.length === 0 && earlier.length === 0 && a.status === 'ok' && !a.unlimited && !problem && <Notice>No limit windows to show</Notice>}
      {a.unlimited === true && <Notice>Unlimited plan</Notice>}
      {a.on_demand && <div className="text-xs text-dim" data-testid="on-demand">
        On-demand {typeof a.on_demand.spent_usd === 'number' ? `$${a.on_demand.spent_usd.toFixed(2)} spent` : 'spend unknown'}
        {typeof a.on_demand.limit_usd === 'number' ? ` · $${a.on_demand.limit_usd.toFixed(2)} limit` : ''}
        {typeof a.on_demand.enabled === 'boolean' ? ` · ${a.on_demand.enabled ? 'On' : 'Off'}` : ''}
      </div>}
      {typeof a.billing?.balance_credits === 'number' && <div className="text-xs text-dim">Prepaid balance: {a.billing.balance_credits} credits</div>}
      {windows.length > 0 && (
        <div className="grid gap-x-6 gap-y-3 md:grid-cols-2">
          {windows.map((w, i) => (
            // 같은 id 의 창이 모델 범위마다 여럿일 수 있어(claude weekly_scoped) scope_model 까지 key 에 넣는다
            <Gauge key={`${w.id || i}:${w.scope_model || ''}`} label={windowLabel(w)} percent={w.percent}
              severity={severityOf(w)} isActive={!!w.is_active} resetsAt={w.resets_at} now={now} />
          ))}
        </div>
      )}
      {earlier.length > 0 && (
        <>
          <Notice>{Number.isFinite(okAt) ? `Showing data from ${ageText(Math.max(0, (now - okAt) / 1000))}` : 'Showing earlier data'}</Notice>
          {earlier.map((w, i) => (
            <Gauge key={`last:${w.id || i}:${w.scope_model || ''}`} label={windowLabel(w)} percent={w.percent}
              severity={severityOf(w)} resetsAt={w.resets_at} now={now} />
          ))}
        </>
      )}
      {asOf && <div className="text-xs text-dim" title={a.vendor === 'codex' ? 'Refreshes when Codex runs' : undefined}>As of {asOf}</div>}
      {isDefault && provider && OBSERVED.has(a.vendor) ? <Observed p={provider} now={now} hasQuota={windows.length > 0} /> : null}
    </div>
  )
}

// 알려진 벤더는 계정이 하나도 안 와도 한 줄(No usage data yet)을 둔다 — 순서는 언제나 같고, 할 말이 없는 줄은 화면에서 접힌다(`isIdle`).
// 다른 CLI 로 이어진 벤더(Cursor, D862)는 할 말이 있거나 그것으로 도는 에이전트가 있을 때만 둔다 - 쓴 적 없는 사람에게 이름을 내밀지 않는다
const VENDOR_RANK = Object.fromEntries(PROVIDERS.map((p, i) => [p.id, i]))
const RETIRED = new Set(PROVIDERS.filter((p) => p.retired).map((p) => p.id))
function vendorGroups(data) {
  const accounts = accountsOf(data)
  const all = [...accounts]
  for (const { id } of PROVIDERS) {
    if (!accounts.some((a) => a.vendor === id)) all.push({ id, vendor: id, default: true, email: null, label: null, plan: null, status: 'no_data', windows: [] })
  }
  const used = new Set(objects(data?.agents).map((a) => a.provider_id))
  return groupByVendor(all).filter((g) => !RETIRED.has(g.vendor) || used.has(g.vendor) || !isIdle(g))
    .sort((a, b) => (VENDOR_RANK[a.vendor] ?? 99) - (VENDOR_RANK[b.vendor] ?? 99))
}

// 할 말이 없는 벤더 - 이 컴퓨터의 CLI 계정뿐인데 로그인한 적이 없거나 아직 읽을 것이 없다. 빈 줄로 늘어놓지 않고 목록 끝의 접힌 줄 하나(`IdleVendors`)로 모은다(D769)
const isIdle = (g) => g.items.every((a) => a.default !== false && (a.status === 'no_auth' || a.status === 'no_data')
  && !a.closed && a.failure_kind !== 'idle-token' && !objects(a.windows).length && !objects(a.last_ok?.windows).length)

// 접힌 줄 하나 - 이름은 그 상태의 말이고 오른쪽에 벤더의 로고만 늘어선다. 펴면 다른 계정과 같은 줄이 벤더마다 선다
function IdleVendors({ groups, children }) {
  return (
    <div data-testid="usage-idle-vendors">
      <FoldRow title="No usage data yet" hint={groups.map((g) => g.name).join(', ')}
        note={<span aria-hidden="true" className="flex items-center justify-end gap-2.5">{groups.map((g) => <HarnessLogo key={g.vendor} agentRef={g.vendor} size={16} />)}</span>}>
        <div className="divide-y divide-line border-t border-line">{children}</div>
      </FoldRow>
    </div>
  )
}

// 벤더 하나 - 설정 묶음 안의 한 칸이다. 계정이 둘 이상일 때만 묶음 이름(`.group-label`)과 계정 수를 머리에 단다 - 하나면 계정 줄의 이름이 곧 벤더다
function VendorGroup({ group, provider, now, fixOf }) {
  const n = group.items.length
  return (
    <section data-testid={`usage-vendor-${group.vendor}`} aria-label={group.name}>
      {n > 1 && (
        <div className="flex items-baseline gap-2 px-4 pb-0.5 pt-3">
          <h3 className="group-label">{group.name}</h3>
          <span className="text-xs text-dim">{n} accounts</span>
        </div>
      )}
      <div className="divide-y divide-line">
        {group.items.map((a) => <AccountRow key={a.id} a={a} among={n > 1} provider={provider} now={now} fix={fixOf(a)} />)}
      </div>
    </section>
  )
}

// 이 계정 카드를 소유한 Nabla 등록 - Login · Change folder 가 쓸 에이전트. 더한 계정(`default: false`)이 응답의 에이전트 행(`agents[].account_id`)
// 하나에만 이어질 때만이다: 둘 이상이 한 계정을 가리키거나(어느 쪽의 로그인인지 모른다) 기본 계정이면 null.
function ownerOf(a, data, roster) {
  if (a.default !== false) return null
  const rows = (data?.agents || []).filter((r) => r.account_id === a.id)
  const doc = rows.length === 1 ? (roster || []).find((d) => d.id === rows[0].id) : null
  if (!doc) return null
  return { id: doc.id, name: agentOuterName(doc.name, doc.id), relinkable: !!doc.account,
           envName: accountEnvName(a.vendor) }
}

export default function Stats({ active = true }) {
  // 구독 한도의 읽기는 공용 저장소(lib/liveData.js)가 한 벌로 든다 — 사이드바 사용률과 나눠 쓴다(탭마다 폴링 금지). 이 탭이 활성인 동안은
  // 같은 주기로 **전체 읽기**를 한다(서버 TTL 캐시를 거친다). `lastFull` 은 마지막 전체 읽기의 값이라 사이드바의 캐시 읽기가
  // 그 사이에 값을 덮어도 `no_data` 카드가 깜빡이지 않는다. null 이면 아직 로딩이다.
  const snap = useLiveUsage({ full: true, enabled: active })
  const data = snap.full ? snap.data : snap.lastFull
  const loadErr = snap.error
  // 기간 · 타일 · 갈래 · 날짜별 막대(D671) — 기간을 바꾸면 그 기간을 다시 읽는다
  const [period, setPeriod] = useState('7d')
  const summary = useUsageSummary(period, { active })
  const [busy, setBusy] = useState(false)    // 새로고침(강제 갱신) 진행 중
  const [now, setNow] = useState(Date.now()) // 카운트다운 재계산 틱 (30초)

  const load = (refresh = false) => {
    if (refresh) setBusy(true)
    Promise.all([refreshUsage(refresh), refresh ? summary.reload() : null]).finally(() => setBusy(false))
  }

  // 새 값이 올 때마다 카운트다운을 다시 센다. active 인 동안만 30초 틱
  useEffect(() => { setNow(Date.now()) }, [data, summary.at])
  useEffect(() => {
    if (!active) return
    const tick = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(tick)
  }, [active])

  const prov = data?.providers || {}
  const [groups, idle] = useMemo(() => {
    const all = vendorGroups(data)
    return [all.filter((g) => !isIdle(g)), all.filter(isIdle)]
  }, [data])
  // 막힌 더한 계정의 소유 등록 - 로그인 카드와 폴더 바꾸기가 쓴다(등록되지 않은 계정은 Retry 만). 로그인이 끝나면 사용량을 한 번 다시 읽는다.
  const { roster } = useLiveRegistry()
  const owners = useMemo(() => new Map(accountsOf(data).filter((a) => accountProblem(a))
    .map((a) => [a.id, ownerOf(a, data, roster)]).filter(([, owner]) => owner)), [data, roster])
  const [dupNotices, setDupNotices] = useState([])
  const login = useAccountLogin([...owners.values()], { onFinished: () => refreshUsage(true),
    onDuplicate: (id, outcome) => {
      setDupNotices((cur) => [...cur.filter((n) => n.agentId !== id), { agentId: id, ...duplicateSignInNotice(outcome) }])
      refreshRegistry(true).catch(() => {})
      refreshUsage(true)
    } })
  const fixOf = (a) => {
    const agent = owners.get(a.id)
    if (!agent) return null
    return {
      agent, status: login.statuses[agent.id], onLogin: () => login.login(agent.id),
      loginCard: login.activeAgentId === agent.id ? login.pane : null,
      onRelink: async (body) => {
        await api.relinkAccount(agent.id, body)               // 거절하면 던진다 - 폼이 사유를 그 자리에 보인다
        login.refresh(agent.id, { fresh: true })
        await Promise.all([refreshRegistry(true), refreshUsage(false, { full: true, afterChange: true })])
      },
    }
  }
  // 응답 생성 시각(as_of)은 측정 시각이 아니다. 실제 창에 쓰는 값의 가장 오래된 시각을 보인다.
  const measured = accountsOf(data).flatMap((a) => {
    const current = objects(a.windows)
    const windows = current.length ? current : objects(a.last_ok?.windows)
    const fallback = current.length ? a.as_of : a.last_ok?.as_of
    return windows.map((w) => w.as_of || fallback)
  })
    .filter((at) => at && Number.isFinite(Date.parse(at))).sort((a, b) => Date.parse(a) - Date.parse(b))

  const sum = summary.data
  const empty = isEmptyPeriod(sum)
  const updated = summary.at != null ? updatedText(now - summary.at) : null

  return (
    <div className="flex flex-col h-full">
      {/* 헤더 — 제목 · 기간 · 마지막 읽기 · 새로고침 */}
      <div className="pane-header flex-wrap">
        <h1 className="pane-title">Usage</h1>
        <SegTabs label="Period" value={period} onChange={setPeriod} options={PERIODS.map((p) => ({ ...p, testId: `usage-period-${p.value}` }))}
          testId="usage-periods" />
        <div className="flex-1" />
        {updated && <span className="text-xs text-dim tabular-nums" data-testid="usage-updated">{updated}</span>}
        <button onClick={() => load(true)} disabled={busy} className="btn-secondary">
          {busy ? <ActivityIndicator label="Refreshing" /> : 'Refresh'}
        </button>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto px-5 py-6 space-y-6">
        {summary.error && <ErrorState title="Couldn't load usage" detail={summary.error} onRetry={() => summary.reload()} testId="usage-summary-error" />}
        {sum == null && !summary.error && <UsageTilesSkeleton />}
        {sum != null && <UsageTiles summary={sum} spend={summary.spend} spendFailed={summary.spendFailed} />}

        {/* 구독 한도: 설정 묶음 하나에 계정마다 한 줄, 벤더로 묶는다(숫자는 계정의 것) */}
        <div data-testid="usage-accounts">
          <div className="section-title flex-wrap gap-x-2">
            <h2>Subscription limits</h2>
            {measured.length > 0 && <span className="ml-auto text-xs font-normal text-dim tabular-nums" title={fullWhen(measured[0]) || undefined} data-testid="usage-data-age">
              Oldest data {ageText(Math.max(0, (now - Date.parse(measured[0])) / 1000))}
            </span>}
          </div>
          {dupNotices.length > 0 && <div data-testid="usage-duplicate-notice">
            {dupNotices.map((n) => <AccountResultNotice key={n.agentId} tone="warn" surface="plain" title={n.title}
              onClose={() => setDupNotices((cur) => cur.filter((item) => item.agentId !== n.agentId))}>{n.detail}</AccountResultNotice>)}
          </div>}
          {loadErr && <ErrorState className="mb-2" title="Couldn't load subscription limits" detail={loadErr} onRetry={() => load()} />}
          {!loadErr && data == null && <div className="text-sm text-dim"><ActivityIndicator label="Loading limits" live /></div>}
          {data != null && (
            <div className="settings-group" data-testid="usage-account-list">
              {groups.map((g) => <VendorGroup key={g.vendor} group={g} provider={prov[g.vendor]} now={now} fixOf={fixOf} />)}
              {idle.length > 0 && <IdleVendors groups={idle}>
                {idle.map((g) => <VendorGroup key={g.vendor} group={g} provider={prov[g.vendor]} now={now} fixOf={fixOf} />)}
              </IdleVendors>}
            </div>
          )}
        </div>

        {sum == null && !summary.error && <div className="settings-group p-4"><BreakdownSkeleton /></div>}
        {empty && <EmptyState icon={IconGauge} title="No usage in this period" testId="usage-empty" />}
        {sum != null && !empty && (
          <>
            <UsageBreakdown summary={sum} now={now} />
            <UsageByDay days={sum.days || []} />
          </>
        )}
        {sum != null && <div className="text-xs text-dim">Subscription turns show tokens only</div>}
      </div>
    </div>
  )
}

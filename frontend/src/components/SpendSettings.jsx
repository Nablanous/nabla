// 설정 › Spend(Nebula N1b-1) - 한도에 닿은 구독 다음의 구독(D849), 하루 상한 · 다시 승인 문턱 · 승인 기한 · 대화 예산 · 하루의 경계, 오늘의 합계, 에이전트별 과금 선언.
// 정책은 이 데이터 폴더의 것이다(서버의 `policy.scope` 문장). 저장은 브라우저 세션만이다 - 토큰은 `needs: "session"` 403 으로 잠금 해제 흐름이 열린다.
// 상한을 낮추면 오늘 걸린 살아 있는 승인의 남은 몫이 늦게 건 것부터 줄어든다. 그래서 저장 전에 늘 미리보기(`/spend/policy/preview` - 쓰지 않는다)를 읽고,
// 줄어드는 승인이 있으면 확인 창에서 사람이 한 번 더 누른다. 올리기 · 줄어드는 것이 없는 낮추기는 바로 저장한다.
// 과금 선언은 증거 없는 하네스를 위한 칸이다 - 종량이 증명된 에이전트(API 키 로그인 · API 모델 · 과금 표지)는 선언해도 종량이라, 쓴 뒤 서버가 말하는 것을 다시 읽어 보인다.
// 글은 사람 말이다(ui-overhaul S58) - 긴 설명은 ⓘ 로, 오류는 `errorText` 한 줄 + 접힌 Details 로 보인다. 비용 문의 판정과 호출은 글과 무관하게 그대로다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import ActivityIndicator from './ActivityIndicator.jsx'
import ErrorLine from './ErrorLine.jsx'
import InfoTip from './InfoTip.jsx'
import MeasureCap from './MeasureCap.jsx'
import Modal, { ModalHeader } from './Modal.jsx'
import Skeleton, { useHold } from './Skeleton.jsx'
import { SwitchRow } from './Switch.jsx'
import { IconCheck, IconChevronDown } from './icons.jsx'
import { humanizeId } from '../lib/format.js'
import { errorText } from '../lib/errorText.js'
import { BILLING_CLASS, billingText, usd, usdMilli } from '../lib/spend.js'
import { measurable } from '../lib/measureCap.js'
import { agentLabels } from '../lib/nodeFamily.js'
import { useDirtyGuard } from '../lib/useDirtyGuard.js'

const FIELDS = [
  { key: 'daily_cap_usd', label: 'Daily cap for this data folder (USD)', step: '0.01', test: 'spend-cap' },
  { key: 'reapprove_growth_percent', label: 'Re-approve when the estimate grows by (%)', step: '1', integer: true, test: 'spend-growth' },
  { key: 'approval_ttl_hours', label: 'Approval expires after (hours)', step: '1', integer: true, test: 'spend-ttl' },
  { key: 'nebula_session_budget_usd', label: 'Nabla session budget (USD)', step: '0.01', test: 'spend-session-budget' },
]
const BOUNDARY_LABEL = { local: 'Local time', utc: 'UTC' }
const DECLARATIONS = [['', 'Auto'], ['subscription', 'Subscription or free'], ['metered', 'Pay per use'], ['local', 'On this computer']]

const toForm = (policy) => ({
  ...Object.fromEntries(FIELDS.map((f) => [f.key, String(policy?.[f.key] ?? '')])),
  day_boundary: policy?.day_boundary || 'local',
})

// 칸의 글 → 보낼 값. 범위는 서버가 준 `limits` 를 따른다(서버도 같은 범위로 거절한다).
function parseForm(form, limits) {
  const body = {}
  const problems = {}
  for (const f of FIELDS) {
    const raw = String(form[f.key] ?? '').trim()
    const n = Number(raw)
    const [lo, hi] = Array.isArray(limits?.[f.key]) ? limits[f.key] : [0, Infinity]
    if (raw === '' || !Number.isFinite(n)) problems[f.key] = 'Enter a number.'
    else if (n < lo || n > hi) problems[f.key] = `Use a value from ${lo} to ${hi}.`
    else if (f.integer && !Number.isInteger(n)) problems[f.key] = 'Use a whole number.'
    else body[f.key] = n
  }
  body.day_boundary = form.day_boundary
  return { body, problems }
}


// 과금 목록의 줄마다 이름 · 같은 이름의 에이전트가 또 있는가 · 그 줄을 가르는 이름(`agentLabels` - 같은 이름이면 id 를 붙인다). id 가 없는 줄은 이름 그대로다.
// 이름이 없는 에이전트는 id 를 사람 말로 푼 이름(`humanizeId` - `personal_assistant` → "Personal Assistant")으로 보이고, 그 이름이 다른 줄과 같아지면 역시 id 가 붙는다
const billingLabels = (agents) => {
  const nameOf = (a) => a.name || humanizeId(a.agent_id)
  const labels = agentLabels(agents.map((a) => ({ id: a.agent_id, name: nameOf(a) })))
  return (a) => labels.get(a.agent_id) || { name: nameOf(a), clash: false, label: nameOf(a) }
}

// 과금 선언(D713) - 에이전트마다 설정 줄 하나다: 왼쪽에 이름 · 지금의 과금, 오른쪽에 선언 고르기. 이름 옆의 실행 이름(고정폭 id)은
// 사람에게 뜻이 없고 좁은 폭에서 글자 가운데서 꺾여 걷었다(D742). 다만 이름이 같은 에이전트가 둘 이상이면 그 줄들만 이름 옆에 에이전트 id 를 흐리게 두고
// 고르기의 접근성 이름에도 붙인다 - 고르는 즉시 저장되므로 같은 이름의 두 줄이 같아 보이면 엉뚱한 에이전트의 과금 분류를 바꾼다
// 목록 읽기가 실패하면 기다림 표시 대신 그 오류와 Retry 가 선다 - 예전에는 `Loading agents` 가 끝없이 남고 오류가 안 보였다(D742)
function BillingTable({ agents, busyId, error, onChange, onRetry }) {
  if (!agents && error) return <ErrorLine text={error.line} raw={error.detail} onRetry={onRetry} textTestId="spend-billing-error" />
  if (!agents) return <ActivityIndicator label="Loading agents" className="text-sm text-dim" />
  if (!agents.length) return <p className="text-xs text-dim">No agents are registered yet.</p>
  return <BillingRows agents={agents} busyId={busyId} error={error} onChange={onChange} />
}

// 접힌 목록에 서는 줄 - 사람이 고른 줄과 구독으로 세지 않는 줄은 늘, 그 밖에는 앞의 몇 줄이다. 구독으로 확인된 줄은 고칠 것이 없다
const BILLING_SHOWN = 5
const wantsLook = (a) => !!a.declared || a.billing?.class !== 'subscription'

function BillingRows({ agents, busyId, error, onChange }) {
  const [open, setOpen] = useState(false)
  // 이 화면에서 고친 줄은 `Auto` 로 되돌려도 눈앞에서 사라지지 않는다
  const [touched, setTouched] = useState(() => new Set(agents.filter(wantsLook).map((a) => a.agent_id)))
  const labelOf = billingLabels(agents)
  const brief = agents.filter((a, index) => index < BILLING_SHOWN || wantsLook(a) || touched.has(a.agent_id))
  const left = agents.length - brief.length
  const change = (id, value) => { setTouched((ids) => new Set(ids).add(id)); onChange(id, value) }
  return <>
    <div className="settings-group" data-testid="spend-billing-table">{(open ? agents : brief).map((a) => {
      const klass = a.billing?.class
      const overridden = a.declared && klass && a.declared !== klass
      const { name, clash, label: who } = labelOf(a)
      return <div key={a.agent_id} className="settings-row" data-testid="spend-billing-row" data-agent={a.agent_id}>
        <span className="settings-row-text">
          <span className="settings-row-title break-words">{name}
            {clash && <span className="ml-2 font-mono text-xs font-normal text-dim" data-testid="spend-billing-id">{a.agent_id}</span>}</span>
          <span className="settings-row-desc" data-testid="spend-billing-now">{billingText(a.billing) || '-'}
            {overridden && <span className="block text-warn" data-testid="spend-billing-override">
              Nabla knows this agent is {(BILLING_CLASS[klass] || klass).toLowerCase()}, so your choice does not apply.</span>}</span>
        </span>
        <select className="input w-auto shrink-0" aria-label={`Billing for ${who}`} data-testid="spend-billing-select" value={a.declared || ''}
          disabled={busyId === a.agent_id} onChange={(e) => change(a.agent_id, e.target.value)}>
          {DECLARATIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </div>
    })}</div>
    {left > 0 && <div className="settings-buttons">
      <button type="button" className="btn-secondary btn-sm" aria-expanded={open} aria-label={open ? 'Show fewer agents' : `${left} more agents`}
        data-testid="spend-billing-more" onClick={() => setOpen(!open)}>
        <IconChevronDown className={open ? 'rotate-180' : ''} />{open ? 'Show less' : `${left} more`}</button>
    </div>}
    {error && <ErrorLine text={error.line} raw={error.detail} textTestId="spend-billing-error" />}
  </>
}

// 서버의 범위 문장 `머리 - 꼬리` 는 머리만 보이고 꼬리는 ⓘ 에 둔다 - 서버 문장은 고치지 않고 화면이 줄인다
// 잴 모델마다 출력 상한 측정을 여는 줄(D526) - 비용 문의 처방("Run the measurement for this model in Settings")이 가리키는 자리다. 어느 모델이 서고 이미 잰 것인지는 서버의
// 말(`measure`)이다. 고를 모델이 여럿인 에이전트(DeepSeek, D880)는 모델마다 한 줄이고 그 이름이 둘째 줄에 선다. 측정 창의 누름과 저장은 사람의 것이다(MeasureCap).
function MeasureList({ agents, onMeasure }) {
  const rows = (agents || []).filter(measurable).flatMap((a) => a.measure.map((one) => ({ a, ...one })))
  if (!rows.length) return null
  const labelOf = billingLabels(agents)
  return <div className="space-y-2" data-testid="spend-measure-list">
    <h3 className="text-base font-medium text-ink">Output cap measurements</h3>
    <p className="text-xs text-dim">Teams and routines run a pay-per-use model only after one measured call proves its output cap.{' '}
      <InfoTip label="Measuring a model" text="Opens the window for that model. You start the one paid call, then save the result." /></p>
    <ul className="settings-group">{rows.map(({ a, model, name, measured }) => <li key={`${a.agent_id} ${model}`} className="settings-row" data-testid="spend-measure-row" data-agent={a.agent_id}>
      <span className="settings-row-text">
        <span className="settings-row-title break-words">{labelOf(a).name}
          {labelOf(a).clash && <span className="ml-2 font-mono text-xs font-normal text-dim">{a.agent_id}</span>}</span>
        {name && <span className="settings-row-desc">{name}</span>}
      </span>
      {measured ? <span className="shrink-0 text-sm text-mut">Measured</span>
        : <button type="button" className="btn-secondary btn-sm shrink-0" aria-label={`Measure cap of ${name || labelOf(a).label}`} data-testid="spend-measure-open"
            onClick={() => onMeasure({ agentId: a.agent_id, name: name || a.name, model })}>Measure cap</button>}
    </li>)}</ul>
  </div>
}

// Chat 의 한 차례가 요금제의 한도에 닿으면 다음 구독으로 잇는가(D849, 서버 `chat_next_plan` - 기본 켬). 종량 API 로는 옮기지 않는다
function NextPlan({ onReady = null }) {
  const [on, setOn] = useState(null)              // null 이면 읽는 중
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  const load = () => {
    setErr(null)
    api.settings()
      .then((s) => setOn(s?.chat_next_plan !== false))
      .catch((e) => setErr(errorText(e, { doing: 'load this setting' })))
      .finally(() => onReadyRef.current?.())
  }
  useEffect(() => { load() }, [])
  const save = async (next) => {
    setBusy(true); setErr(null); setOn(next)
    try { await api.saveSettings({ chat_next_plan: next }) }
    catch (e) { setOn(!next); setErr(errorText(e, { doing: 'save this setting' })) }
    finally { setBusy(false) }
  }
  return <div className="space-y-2" data-testid="spend-next-plan">
    <h3 className="text-base font-medium text-ink">Plans</h3>
    {on === null && !err && <ActivityIndicator label="Loading" className="text-sm text-dim" />}
    {on !== null && <div className="settings-group">
      <SwitchRow title="Move on to the next plan at a limit" checked={on} disabled={busy} onChange={save} testId="spend-next-plan-switch"
        tip="Chat goes on with another plan you signed in to, even another company's, which then reads that chat. It never moves to a paid API." />
    </div>}
    {err && <ErrorLine text={err.line} raw={err.detail} onRetry={on === null ? load : null} textTestId="spend-next-plan-error" />}
  </div>
}

function ScopeLine({ scope }) {
  const [head, ...rest] = String(scope).split(' - ')
  const more = rest.join(' - ')
  return <p className="text-xs text-dim" data-testid="spend-scope">{head}.
    {more && <> <InfoTip label="Spend scope" text={`${more.charAt(0).toUpperCase()}${more.slice(1)}.`} /></>}</p>
}

export default function SpendSettings() {
  const [policy, setPolicy] = useState(null)        // 서버가 말하는 정책(저장된 값) + 범위(limits) + 경계 목록 + scope 문장
  const [form, setForm] = useState(null)
  const [today, setToday] = useState(null)
  const [agents, setAgents] = useState(null)
  const [err, setErr] = useState(null)             // `errorText` 의 { line, detail }
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState('')
  const [confirm, setConfirm] = useState(null)      // 미리보기 응답 - 줄어드는 승인이 있어 사람의 확인을 기다린다
  const [billingBusy, setBillingBusy] = useState(null)
  const [billingErr, setBillingErr] = useState(null)
  const [measuring, setMeasuring] = useState(null)   // 측정 창을 연 줄 - `{ agentId, name, model }`

  const loads = useRef(0)                       // 읽기 순번 - 가장 나중에 시작한 읽기의 응답만 받는다(개발의 이중 마운트 · 다시 읽기가 겹쳐도 앞 응답이 새 값을 못 덮는다)
  const touched = useRef(false)                 // 사람이 칸을 고쳤다 - 그 뒤 도착한 읽기는 칸의 글을 덮지 않는다(서버 값만 갱신한다)
  // 오늘 Del 이 쓴 돈(D581) - 보이기만 한다. `spend_gate.daily_view` 가 싣고 그 보기를 내는 `/api/spend/approvals` 의 `daily` 로 읽는다(`/api/spend/today` 는 장부의 합계만이다)
  const [delSpent, setDelSpent] = useState(null)
  const [delReady, setDelReady] = useState(false)
  const [nextPlanReady, setNextPlanReady] = useState(false)
  const loadDel = () => api.spendApprovals({ limit: 1 })
    .then((d) => setDelSpent(Number.isFinite(d?.daily?.del_usd) ? d.daily.del_usd : null))
    .catch(() => setDelSpent(null))
    .finally(() => setDelReady(true))
  const loadToday = () => { loadDel(); return api.spendToday().then(setToday).catch(() => setToday(null)) }
  const loadAgents = () => api.spendAgents().then((d) => setAgents(Array.isArray(d?.agents) ? d.agents : []))
  const load = () => {
    const mine = ++loads.current
    setErr(null)
    loadDel()
    Promise.all([api.spendPolicy(), api.spendToday()])
      .then(([p, t]) => {
        if (mine !== loads.current) return
        setPolicy(p); setToday(t)
        if (!touched.current) setForm(toForm(p))
      })
      .catch((e) => { if (mine === loads.current) setErr(errorText(e, { doing: 'load the spend settings' })) })
    loadAgents().catch((e) => setBillingErr(errorText(e, { doing: 'load the agents' })))
  }
  useEffect(() => { load() }, [])  // eslint-disable-line

  const { body, problems } = form ? parseForm(form, policy?.limits) : { body: {}, problems: {} }
  const invalid = Object.keys(problems).length > 0
  const dirty = !!policy && !!form && (FIELDS.some((f) => body[f.key] !== policy[f.key]) || form.day_boundary !== policy.day_boundary)
  const edit = (patch) => { touched.current = true; setSaved(''); setForm((prev) => ({ ...prev, ...patch })) }
  // 저장하지 않은 한도(D492) - 낮추는 저장은 줄어드는 승인을 보이는 확인 창이 사람의 답을 받으므로 떠남 보호가 대신 저장하지 않는다(Discard / Cancel)
  useDirtyGuard({ label: 'Settings · Spend limits', dirty })

  const commit = async () => {
    const res = await api.saveSpendPolicy(body)
    const next = res.policy || policy
    touched.current = false
    setPolicy(next); setForm(toForm(next))
    const removed = Array.isArray(res.shrinks) ? res.shrinks.length : 0
    setSaved(removed > 0 ? `Saved. Removed ${usdMilli(res.shrunk_usd_milli)} from ${removed} ${removed === 1 ? 'approval' : 'approvals'} that ${removed === 1 ? 'was' : 'were'} waiting to be used.` : 'Saved.')
    loadToday()
  }
  // 늘 미리보기가 먼저다. 낮추는데 줄어드는 승인이 있으면 확인 창, 아니면 바로 저장한다.
  const save = async () => {
    if (busy || invalid || !dirty) return
    setBusy(true); setErr(null); setSaved('')
    try {
      const preview = await api.spendPolicyPreview(body)
      const lowering = Number(preview.cap_usd_milli) < Number(preview.was_usd_milli)
      if (lowering && Array.isArray(preview.shrinks) && preview.shrinks.length > 0) { setConfirm(preview); return }
      await commit()
    } catch (e) { setErr(errorText(e, { doing: 'save the spend limits' })) }
    finally { setBusy(false) }
  }
  const confirmLower = async () => {
    if (busy) return
    setBusy(true); setErr(null)
    try { await commit(); setConfirm(null) }
    catch (e) { setErr(errorText(e, { doing: 'save the spend limits' })); setConfirm(null) }
    finally { setBusy(false) }
  }

  const declare = async (agentId, value) => {
    setBillingBusy(agentId); setBillingErr(null)
    try {
      await api.declareBilling(agentId, value || null)
      await loadAgents()           // 서버가 지금 무엇으로 다루는지 다시 읽어 보인다 - 선언이 종량 증거를 낮추지 못할 수 있다
    } catch (e) { setBillingErr(errorText(e, { doing: 'save the billing choice' })) }
    finally { setBillingBusy(null) }
  }

  const shrinkCount = confirm?.shrinks?.length || 0
  // 첫 읽기가 다 끝날 때까지 아래 구역(Billing declarations 등)을 숨겨 늦게 서는 한도 양식이 아래를 밀지 않게 한다
  const initialReady = useHold(nextPlanReady && delReady && (policy !== null || err !== null) && (agents !== null || billingErr !== null))
  // 한도는 설정 줄 하나에 칸 하나다(D713 - 옛 두 칸 격자는 카드 밖에 떠 있었다). 저장 단추는 카드 아래 오른쪽(`.settings-actions`)이다
  return <section className="space-y-5" data-testid="spend-settings" aria-label="Spend">
    {!initialReady && (
      <div className="space-y-3 py-2" data-testid="settings-section-loading" aria-hidden="true">
        <Skeleton className="h-20 w-full rounded-xl" />
      </div>
    )}
    <div className="space-y-5" hidden={!initialReady}>
      <NextPlan onReady={() => setNextPlanReady(true)} />
      <div className="space-y-2">
        <h3 className="text-base font-medium text-ink">Limits and approvals</h3>
        {policy?.scope && <ScopeLine scope={policy.scope} />}
        {err && <ErrorLine text={err.line} raw={err.detail} onRetry={load} textTestId="spend-error" />}
        {!policy && !err && <ActivityIndicator label="Loading spend settings" className="text-sm text-dim" />}

        {policy && form && <>
          <div className="settings-group">
            {today && <div className="settings-row block text-sm text-mut">
              <p data-testid="spend-today">
                Today ({today.day}): {usd(today.spent_usd)} spent, {usd(today.reserved_usd)} reserved, {usd(today.remaining_usd)} left of {usd(today.cap_usd)}</p>
              {delSpent > 0 && <p className="mt-0.5 text-xs" data-testid="spend-today-del">
                Del also spent {usd(delSpent)} today, outside this cap</p>}
            </div>}
            {FIELDS.map((f) => <label key={f.key} className="settings-row">
              <span className="settings-row-text">
                <span className="settings-row-title">{f.label}</span>
                {problems[f.key] && <span className="text-xs text-err" data-testid={`${f.test}-problem`}>{problems[f.key]}</span>}
              </span>
              <input type="number" inputMode="decimal" className="inp w-28 shrink-0" step={f.step} min={policy.limits?.[f.key]?.[0]} max={policy.limits?.[f.key]?.[1]}
                value={form[f.key]} disabled={busy} data-testid={f.test} onChange={(e) => edit({ [f.key]: e.target.value })} />
            </label>)}
            <label className="settings-row">
              <span className="settings-row-title">Day boundary</span>
              <select className="input w-36 shrink-0" value={form.day_boundary} disabled={busy} data-testid="spend-boundary" onChange={(e) => edit({ day_boundary: e.target.value })}>
                {(policy.boundaries || ['local', 'utc']).map((b) => <option key={b} value={b}>{BOUNDARY_LABEL[b] || b}</option>)}
              </select>
            </label>
          </div>
          <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
            <p className="min-w-0 flex-1 text-xs text-dim leading-relaxed" data-testid="spend-measure-note">
              Paid models run only when their cost can be capped.{' '}
              <InfoTip label="Capping a paid model" text="Approval does not change this. Use Measure cap below, or Test when you add the model." />
            </p>
            <div className="settings-actions shrink-0">
              {saved && !dirty && <span className="text-xs text-ok" role="status" data-testid="spend-saved">{saved}</span>}
              <button type="button" className="btn-primary" data-testid="spend-save" disabled={busy || invalid || !dirty} onClick={save}><IconCheck />Save</button>
            </div>
          </div>
        </>}
      </div>

      <div className="space-y-2">
        <h3 className="text-base font-medium text-ink">Billing declarations</h3>
        <p className="text-xs text-dim" data-testid="spend-billing-note">
          Unknown or API-key billing counts as pay per use.{' '}
          <InfoTip label="Billing declarations" text="A declaration cannot lower billing that Nabla has proven is pay per use." />
        </p>
        <BillingTable agents={agents} busyId={billingBusy} error={billingErr} onChange={declare}
          onRetry={() => { setBillingErr(null); loadAgents().catch((e) => setBillingErr(errorText(e, { doing: 'load the agents' }))) }} />
      </div>

      <MeasureList agents={agents} onMeasure={setMeasuring} />
    </div>
    {measuring && <MeasureCap {...measuring} onClose={(saved) => { setMeasuring(null); if (saved) { loadAgents().catch(() => {}); loadToday() } }} />}

    {confirm && <Modal portal z="z-dialog" onClose={() => { if (!busy) setConfirm(null) }} label="Lower the daily cap" testId="spend-shrink-confirm"
      className="w-[460px] max-w-[92vw] p-4 space-y-3">
      <ModalHeader title="Lower the daily cap?" />
      <p className="text-sm text-ink" data-testid="spend-shrink-summary">
        Lowering the cap removes {usdMilli(confirm.shrunk_usd_milli)} from {shrinkCount} {shrinkCount === 1 ? 'approval that is' : 'approvals that are'} waiting to be used.</p>
      <p className="text-xs text-mut">An approval that loses its whole share stops working.</p>
      <div className="flex items-center gap-2 justify-end">
        <button type="button" className="btn-secondary" disabled={busy} onClick={() => setConfirm(null)}>Cancel</button>
        <button type="button" className="btn-danger" data-testid="spend-shrink-confirm-lower" disabled={busy} onClick={confirmLower}>{busy ? 'Lowering…' : 'Lower the cap'}</button>
      </div>
    </Modal>}
  </section>
}

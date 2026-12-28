// 종량 API 모델의 연결 시험(Nebula N1b-1) - 누르기 전의 비용 창. Test connection 이 종량 API 를 만나면 서버는 호출하지 않고 이 창의 자료(`cost`)를 돌려준다:
// 짝 · 고정 요청 · 견적 · **이 요청 하나의 최악 비용(예약액)** · 오늘 남은 몫. 사람이 이 창에서 `Run test` 를 누르는 것이 그 승인이다 - 누름은 오직 명시적인 단추 클릭에서만 나가고
// (브라우저 세션만 - 토큰은 403), 보낸 금액은 창이 보인 예약액과 같아야 한다(다르면 서버가 `stale` 로 되돌린다).
// 측정 모드(`cost.mode === "measure"`)는 출력 상한 증거가 없는 모델을 위한 것이다: 벤더 문서에서 옮겨 적은 문맥 창(값 · 출처 주소 · 읽은 날)이 있어야 최악 비용이 계산된다. 카탈로그가
// 아는 모델이면 서버가 그 값을 채워 보내고, 사람이 고쳐 적을 수 있다.
// 계산(`Calculate cost`)은 돈이 나가지 않는다 - `confirm` 이 없는 호출은 서버가 창의 자료만 돌려준다. 상한이 증명된 측정은 사람이 `Save` 를 눌러야 증거 표에 든다(D835, `useSaveCap`).
// 바깥 글은 사람 말이다(ui-overhaul S58) - 모델 · 강도 · 에이전트만 보이고, 날 값(비용 짝 · 상한 칸 이름 · 멈춘 단계 · 서버 원문 · 측정 증거 행)은 지우지 않고
// 접힌 `Technical details` 한 곳에 둔다(P2). 증거 행은 무엇이 저장되는지 보는 글이라 JSON 그대로 거기서만 그린다.
import { useState } from 'react'
import { api } from '../api.js'
import { useLiveRegistry } from '../lib/liveData.js'
import { agentDisplayName } from '../lib/nodeFamily.js'
import { inconclusiveText, usd, usdMilli } from '../lib/spend.js'
import { studioError } from '../lib/studioError.js'
import ErrorLine from './ErrorLine.jsx'
import InfoTip from './InfoTip.jsx'
import Modal, { ModalHeader } from './Modal.jsx'

const MAX_WINDOW_TOKENS = 100_000_000       // 서버(`clean_context_window`)와 같다
const CAP_STOPS = ['length', 'max_tokens']  // 서버(`spend_gate.CAP_STOPS`)와 같다 - 출력 상한에서 끊긴 끝 사유
// 실패한 시험이 멈춘 단계를 사람 말로 - 날 단계 이름(`result.stage`)은 Technical details 에 그대로 있다
const STAGE_TEXT = {
  call: 'the model did not answer', measure: 'the measurement request failed', cost: "nothing was sent, Nabla can't cap its cost",
  adapter: 'nabla could not start the request', validate: 'the model settings are not valid', connect: 'it could not connect',
}

// 칸의 글 → 서버가 받는 문맥 창. 서버와 같은 모양만 통과시킨다(아니면 problems 에 어느 칸인지).
export function readWindow(fields) {
  const tokens = Number(String(fields.tokens ?? '').trim())
  const url = String(fields.url ?? '').trim()
  const day = String(fields.read_on ?? '').trim()
  const problems = []
  if (!Number.isInteger(tokens) || tokens <= 0 || tokens > MAX_WINDOW_TOKENS) problems.push('Enter the context window as a whole number of tokens.')
  if (!url.startsWith('https://') || url.length > 500) problems.push('The source must be an https:// address.')
  const parsed = /^\d{4}-\d{2}-\d{2}$/.test(day) ? new Date(`${day}T00:00:00Z`) : null
  if (!parsed || Number.isNaN(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== day) problems.push('Enter the day you read it as YYYY-MM-DD.')
  return { ok: problems.length === 0, problems, value: { tokens, source_url: url, read_on: day } }
}
const sameWindow = (a, b) => !!a && !!b && a.tokens === b.tokens && a.source_url === b.source_url && a.read_on === b.read_on

const pairText = (pair) => [pair?.agent_id, pair?.harness, pair?.model, pair?.effort].filter(Boolean).join(' / ')

// 접힌 Technical details - 감사 · 디버그에 필요한 날 값을 지우지 않고 둔다. 창 안에는 이 상자가 한 번에 하나만 선다
function Technical({ children }) {
  return <details className="text-xs" data-testid="probe-technical-details">
    <summary className="cursor-pointer select-none py-1 text-mut hover:text-ink">Technical details</summary>
    <div className="mt-1 space-y-2">{children}</div>
  </details>
}
const Fact = ({ k, children }) => <div className="flex gap-3">
  <dt className="w-28 shrink-0 text-mut">{k}</dt>
  <dd className="min-w-0 flex-1 text-ink font-mono break-all whitespace-pre-wrap">{children}</dd>
</div>

// 잰 것을 저장하기(D835) - 행이 아니라 서버가 그 측정에 붙인 번호(`measurement.id`)만 보낸다. 시험 결과를 쥔 쪽(이 창 · Create agent 의 결과 카드)이 부르고 단추는 각자 그린다.
// 번호가 없으면(결과가 애매하다 · 저장을 모르는 옛 서버) 저장할 것도 없다. 저장됨은 결과에 적으므로 창에서 저장하고 닫으면 카드도 저장된 것으로 보인다.
export function useSaveCap(result, setResult) {
  const [state, setState] = useState({ id: null, busy: false, problem: null })
  const id = (!result?.measurement?.saved && result?.measurement?.id) || null
  const save = async () => {
    if (!id || state.busy) return
    setState({ id, busy: true, problem: null })
    let problem = null
    try {
      await api.saveMeasuredCap(id)
      setResult((prev) => (prev?.measurement?.id === id ? { ...prev, measurement: { ...prev.measurement, saved: true } } : prev))
    } catch (e) { problem = studioError(e, { doing: 'save the result' }) }
    setState({ id, busy: false, problem })
  }
  return { can: !!id, busy: state.busy, problem: state.id === id ? state.problem : null, save }
}

// 측정이 낸 것 - 후보가 섰는가 · 못 선 까닭 · 저장됐는가. 후보 행(읽기 전용 · 복사)은 접힌 Technical details 안에 있다. 창 안과 연결 시험 결과 카드가 같은 조각을 쓴다.
// `details` 는 호출한 쪽의 날 값 줄(<Fact>)로, 같은 Technical details 안 맨 위에 들어간다. `problem` 은 저장이 실패한 까닭이다(`useSaveCap`).
export function ProbeMeasurement({ measurement, details = null, problem = null }) {
  const [copied, setCopied] = useState('')
  if (!measurement) return null
  const row = measurement.candidate
  const text = row ? JSON.stringify(row, null, 2) : ''
  const copy = () => {
    const done = (msg) => { setCopied(msg); setTimeout(() => setCopied(''), 1500) }
    if (!navigator.clipboard) { done('Copy failed'); return }
    navigator.clipboard.writeText(text).then(() => done('Copied'), () => done('Copy failed'))
  }
  return <div className="space-y-2" data-testid="probe-measurement">
    <h4 className="text-sm font-medium text-ink">Measurement</h4>
    {row
      ? <>
        <p className="text-sm text-ink" data-testid="probe-capped">The vendor billed no more output than the cap that was sent.</p>
        {measurement.saved
          ? <p className="text-sm text-ok" role="status" data-testid="probe-saved">Saved. This model can now run in teams and routines, and you approve each cost first.</p>
          : measurement.id && <p className="text-sm text-mut" data-testid="probe-next-step">Save this result so that Nabla can cap what this model spends.</p>}
      </>
      : <p className="text-sm text-warn" data-testid="probe-inconclusive">
        The measurement was inconclusive. {measurement.inconclusive ? inconclusiveText(measurement.inconclusive) : 'No evidence row was produced.'}
        {measurement.note ? ` ${measurement.note}.` : ''}</p>}
    {problem && <ErrorLine text={problem.line} raw={problem.detail} textTestId="probe-save-problem" />}
    {(row || details) && <Technical>
      {details}
      {row && <div className="space-y-1.5" data-testid="probe-evidence">
        <div className="text-mut">Evidence row</div>
        <pre className="card p-2 text-xs font-mono overflow-x-auto max-h-56 overflow-y-auto" data-testid="probe-candidate">{text}</pre>
        <div className="flex items-center gap-2">
          <button type="button" className="btn-secondary btn-sm" data-testid="probe-candidate-copy" onClick={copy}>Copy</button>
          {copied && <span className="text-xs text-mut" role="status">{copied}</span>}
        </div>
      </div>}
    </Technical>}
  </div>
}

export default function ProbeCostWindow({ entry, first, onClose }) {
  const [cost, setCost] = useState(first.cost)
  const [fields, setFields] = useState({ tokens: first.cost?.context_window?.tokens ? String(first.cost.context_window.tokens) : '',
    url: first.cost?.context_window?.source_url || '', read_on: first.cost?.context_window?.read_on || '' })
  const [busy, setBusy] = useState(null)         // 'calc' | 'run'
  const [notice, setNotice] = useState(null)     // 비용 문이 되돌렸거나 호출이 실패했다 - { line, detail }
  const [result, setResult] = useState(null)     // 누른 시험의 응답
  const cap = useSaveCap(result, setResult)
  const roster = useLiveRegistry().roster          // 에이전트 줄은 로스터 이름이다(이미 읽어 둔 표, D742)
  const measure = cost?.mode === 'measure'
  const win = readWindow(fields)
  const fresh = !measure || sameWindow(cost?.context_window, win.value)       // 창에 보인 예약액이 지금 칸의 문맥 창으로 계산된 것인가
  const canRun = !!cost?.can_press && fresh && busy === null && !result
  const edit = (patch) => { setNotice(null); setFields((prev) => ({ ...prev, ...patch })) }

  // 창의 자료만 다시 받는다 - 돈이 나가지 않는다(`confirm` 없음)
  const calculate = async () => {
    if (busy !== null || !win.ok) return
    setBusy('calc'); setNotice(null)
    try {
      const out = await api.probeModel(entry, { context_window: win.value })
      if (out?.cost) setCost(out.cost)
      if (out?.stage === 'cost' && out.code !== 'needs_cost_approval') setNotice({ line: "Couldn't calculate the cost", detail: out.error })
    } catch (e) { setNotice(studioError(e, { doing: 'calculate the cost' })) }
    finally { setBusy(null) }
  }

  // 사람이 Run test 를 누른 한 번 - 이 호출만 `confirm: true` 를 싣는다
  const run = async () => {
    if (!canRun) return
    setBusy('run'); setNotice(null)
    try {
      const out = await api.probeModel(entry, { confirm: true, reservation_usd_milli: cost.reservation_usd_milli, ...(measure ? { context_window: win.value } : {}) })
      if (out?.stage !== 'cost' || out.code === 'cost_bound_unavailable') { setResult(out); return }
      // 시험은 돌지 않았다 - 비용 문이 되돌렸으니 창을 새 값으로 고치고 사람이 다시 누른다. 오늘 남은 몫이 모자란 것은 창의 줄(`probe-cost-no-room`)이 말한다
      const full = out.code === 'daily_cap_reached'
      setCost({ ...out.cost, can_press: out.cost.can_press && !full })
      if (!full) setNotice(out.code === 'stale' ? { line: 'The cost changed — check it and run the test again' } : { line: "Couldn't run the test", detail: out.error })
    } catch (e) { setNotice(studioError(e, { doing: 'run the test' })) }
    finally { setBusy(null) }
  }

  const close = () => { if (busy === null && !cap.busy) onClose(result) }
  const spent = result?.cost?.spent_usd_milli
  const pair = cost?.pair || {}
  const measured = !!result?.measurement
  // 측정은 출력 상한에서 끊기는 응답을 바란다 - 그 시험의 "실패" 는 측정의 실패가 아니다. 측정 결과가 있으면 머리는 중립이고 응답의 끝은 아래 줄이 말한다
  const headline = !result ? '' : measured ? 'Measurement finished'
    : result.ok ? `Connected${result.seconds != null ? ` · ${result.seconds}s` : ''}`
      : `Connection failed${STAGE_TEXT[result.stage] ? ` — ${STAGE_TEXT[result.stage]}` : ''}`
  const answer = !result ? '' : measured ? (CAP_STOPS.includes(result.measurement.finish_reason) ? 'The request stopped at the output cap.' : '')
    : result.ok ? result.text : ''
  const rawError = result && !result.ok && result.error ? String(result.error) : ''
  const facts = <dl className="space-y-1">
    <Fact k="Cost pair">{pairText(cost?.pair) || '-'}</Fact>
    <Fact k="Cap field">{cost?.request?.cap_field || '-'}</Fact>
    {result && <Fact k="Stage">{result.stage || '-'}</Fact>}
    {rawError && <Fact k="Server response">{rawError}</Fact>}
  </dl>
  // 저장하지 않은 측정은 창 밖을 눌러 닫지 않는다 - 다시 재려면 돈이 들고 문맥 창도 다시 적어야 한다
  return <Modal label={measure ? "Measure this model's output cap" : 'Run a paid connection test'} onClose={close} testId="probe-cost-backdrop" boxTestId="probe-cost-window"
    closeOnBackdrop={!cap.can} className="w-full max-w-lg max-h-[85vh] overflow-y-auto p-5 space-y-4">
    <ModalHeader title={measure ? "Measure this model's output cap" : 'Run a paid connection test'} />

    {!result && <>
      <p className="text-sm text-mut" data-testid="probe-cost-intro">
        {measure
          ? <>Nabla can't cap this model's cost yet. Nothing is sent until you press Run test. <InfoTip label="Run test" text="Sends one short request with a tiny output cap, then checks what the vendor billed." /></>
          : 'This test sends one short request to a paid API. Nothing is sent until you press Run test.'}
      </p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-mut">Model</dt><dd className="text-ink break-all" data-testid="probe-cost-pair">{entry?.submodel_labels?.[pair.model] || pair.model || '-'}</dd>
        {pair.effort ? <><dt className="text-mut">Effort</dt><dd className="text-ink break-all">{pair.effort}</dd></> : null}
        {pair.agent_id ? <><dt className="text-mut">Agent</dt><dd className="text-ink break-words">{agentDisplayName((roster || []).find((a) => a.id === pair.agent_id), pair.agent_id)}</dd></> : null}
        <dt className="text-mut">Request</dt><dd className="text-ink break-words" data-testid="probe-cost-request">"{cost?.request?.prompt}"</dd>
        <dt className="text-mut">Output cap</dt><dd className="text-ink">{cost?.request?.output_cap} tokens</dd>
        <dt className="text-mut">Estimate</dt><dd className="text-ink" data-testid="probe-cost-estimate">{cost?.estimate_usd_milli != null ? `About ${usdMilli(cost.estimate_usd_milli)}` : 'Not known'}</dd>
        <dt className="text-mut">Worst case</dt>
        <dd className="text-ink" data-testid="probe-cost-reservation">{cost?.reservation_usd_milli != null
          ? `${usdMilli(cost.reservation_usd_milli)} for this one request` : "Not known yet - enter the model's context window below"}</dd>
        <dt className="text-mut">Left today</dt>
        <dd className="text-ink" data-testid="probe-cost-remaining">{usdMilli(cost?.remaining_usd_milli)}{cost?.daily ? <span className="text-mut"> of the {usd(cost.daily.cap_usd)} daily cap</span> : ''}</dd>
      </dl>

      {measure && <fieldset className="space-y-2" data-testid="probe-context-window">
        <legend className="text-sm font-medium text-ink">Context window</legend>
        <p className="text-xs text-mut">{first.cost?.context_window ? "From the vendor's documentation." : "Copy it from the vendor's documentation."} <InfoTip label="Context window" text="The worst case counts the whole window as output, because hidden reasoning tokens count inside it." /></p>
        <label className="block space-y-1"><span className="text-xs text-mut">Context window (tokens)</span>
          <input type="number" min="1" step="1" className="input w-full" value={fields.tokens} disabled={busy !== null} data-testid="probe-window-tokens"
            onChange={(e) => edit({ tokens: e.target.value })} /></label>
        <label className="block space-y-1"><span className="text-xs text-mut">Source URL (https://)</span>
          <input type="text" className="input w-full font-mono" placeholder="https://" value={fields.url} disabled={busy !== null} data-testid="probe-window-url"
            onChange={(e) => edit({ url: e.target.value })} /></label>
        <label className="block space-y-1"><span className="text-xs text-mut">Date read (YYYY-MM-DD)</span>
          <input type="text" className="input w-full tabular-nums" placeholder="YYYY-MM-DD" value={fields.read_on} disabled={busy !== null} data-testid="probe-window-date"
            onChange={(e) => edit({ read_on: e.target.value })} /></label>
        {!win.ok && (fields.tokens || fields.url || fields.read_on) && <ul className="text-xs text-err space-y-0.5" data-testid="probe-window-problems">
          {win.problems.map((p) => <li key={p}>{p}</li>)}</ul>}
        <button type="button" className="btn-secondary btn-sm" data-testid="probe-window-calc" disabled={busy !== null || !win.ok} onClick={calculate}>
          {busy === 'calc' ? 'Calculating…' : 'Calculate cost'}</button>
        {win.ok && !fresh && <p className="text-xs text-mut" data-testid="probe-window-stale">Calculate the cost again for these values before you run the test.</p>}
      </fieldset>}

      {cost && !cost.can_press && cost.reservation_usd_milli != null && <p className="text-sm text-warn" data-testid="probe-cost-no-room">
        Raise today's cap in Settings › Spend to run this test</p>}

      <Technical>{facts}</Technical>
    </>}

    {notice && <ErrorLine text={notice.line} raw={notice.detail} textTestId="probe-cost-notice" />}

    {result && <div className="space-y-3" data-testid="probe-cost-result">
      <div role={result.ok || measured ? 'status' : 'alert'} className={`text-sm font-medium ${measured ? 'text-ink' : result.ok ? 'text-ok' : 'text-err'}`}>{headline}</div>
      {answer && <div className="text-sm text-mut whitespace-pre-wrap break-words" data-testid="probe-cost-answer">{answer}</div>}
      {spent != null && <p className="text-sm text-ink" data-testid="probe-cost-spent">Spent {usdMilli(spent)}</p>}
      {measured ? <ProbeMeasurement measurement={result.measurement} details={facts} problem={cap.problem} /> : !result.ok && <Technical>{facts}</Technical>}
    </div>}

    <div className="flex items-center gap-2 justify-end">
      {result && !cap.can ? <button type="button" className="btn-primary" data-testid="probe-cost-done" onClick={close}>Done</button> : result ? <>
        <button type="button" className="btn-secondary" data-testid="probe-cost-close" disabled={cap.busy} onClick={close}>Close</button>
        <button type="button" className="btn-primary" data-testid="probe-save" disabled={cap.busy} onClick={cap.save}>{cap.busy ? 'Saving…' : 'Save'}</button>
      </> : <>
        <button type="button" className="btn-secondary" data-testid="probe-cost-cancel" disabled={busy !== null} onClick={close}>Cancel</button>
        <button type="button" className="btn-primary" data-testid="probe-cost-run" disabled={!canRun} onClick={run}>{busy === 'run' ? 'Testing…' : 'Run test'}</button>
      </>}
    </div>
  </Modal>
}

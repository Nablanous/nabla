// 실행 기록 한 칸(노드 한 회차) — 머리는 단계 이름 · 회차 · 에이전트 · 상태이고, id · 모델 · 실행 방식은 접힌 `Technical details` 에 둔다(UI8 · S41 · P2 · C11).
// 보낸 프롬프트 · 인계는 `prompt_composer` 가 만든 글 그대로다 — 고쳐 쓰거나 다시 짜지 않고 `Show what was sent` 뒤로 접기만 한다(AGENTS.md: 실행 기록은 보낸 그대로).
// 구조화된 출력은 JSON 글이 아니라 `이름: 값` 줄이다(Chat 의 Steps 와 같은 `outputRows`). 너무 깊은 값만 접힌 `Show raw output` 안에 원문으로 남는다.
import { Fragment, useState } from 'react'
import { IconChevronDown, IconChevronRight } from './icons.jsx'
import { UsageLimitBadge } from './AgentStatus.jsx'
import { extractUsageLimit, fmtTokens, humanizeId, statusLabel } from '../lib/format.js'
import { useWholeCall } from '../lib/callTexts.js'
import { outputRows } from '../lib/chatStatus.js'
import { isTerminalState } from '../lib/liveState.js'
import { STATE_COLOR, stateColor } from '../lib/statusStyle.js'

export function Collapsible({ title, children, open: initOpen = false }) {
  const [open, setOpen] = useState(initOpen)
  return (
    <div className="border border-line rounded-md mt-2 overflow-hidden">
      <button onClick={() => setOpen(!open)} aria-expanded={open}
        className="w-full text-left px-2.5 py-1.5 text-sm text-mut flex justify-between items-center hover:bg-hover">
        <span className="font-medium">{title}</span>
        {open ? <IconChevronDown size={13} className="text-dim" /> : <IconChevronRight size={13} className="text-dim" />}
      </button>
      {open && <div className="px-2.5 py-2 border-t border-line bg-bg/40">{children}</div>}
    </div>
  )
}

// 실행 방식을 사람 말로 — 터미널에 붙어 돈 노드는 `Live terminal`, 그 밖에 알려진 것은 `Background`. 모르면 null(그 줄을 그리지 않는다)
export const runsInWord = (transport) => (transport === 'pty' ? 'Live terminal' : transport === 'headless' ? 'Background' : null)

// 접힌 Technical details — 감사 · 디버그에 필요한 id · 모델 · 실행 방식을 지우지 않고 접어 둔다(P2). rows 는 [이름, 값, 사람 말이면 true] 이고 빈 값은 건너뛴다.
export function TechnicalDetails({ rows, testId, className = '' }) {
  const shown = rows.filter(([, value]) => value !== null && value !== undefined && value !== '')
  if (!shown.length) return null
  return (
    <details className={className} data-testid={testId}>
      <summary className="cursor-pointer select-none text-xs text-dim hover:text-ink">Technical details</summary>
      <dl className="mt-1 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-xs">
        {shown.map(([label, value, plain]) => (
          <Fragment key={label}>
            <dt className="text-dim">{label}</dt>
            <dd className={`min-w-0 break-words text-mut ${plain ? '' : 'font-mono'}`}>{value}</dd>
          </Fragment>
        ))}
      </dl>
    </details>
  )
}

// 보낸 그대로의 글(프롬프트 · 인계) — 접어 두고 안의 글은 한 글자도 고치지 않는다
export function SentText({ text, testId, className = '', maxH = 'max-h-40' }) {
  return (
    <details className={className} data-testid={testId}>
      <summary className="cursor-pointer select-none text-xs text-dim hover:text-ink">Show what was sent</summary>
      <pre className={`mt-1 whitespace-pre-wrap text-xs text-mut font-mono ${maxH} overflow-y-auto`}>{text}</pre>
    </details>
  )
}

function RawFold({ text }) {
  return (
    <details data-testid="value-raw">
      <summary className="cursor-pointer select-none text-dim hover:text-ink">Show raw output</summary>
      <pre className="mt-1 max-h-40 overflow-auto font-mono text-xs text-mut whitespace-pre-wrap break-words">{text}</pre>
    </details>
  )
}

/** 구조화된 출력의 값 하나 - 글 · 목록 · 안쪽 줄 · 접힌 원문 */
export function OutputCell({ cell }) {
  if (cell.kind === 'text') return <span className="whitespace-pre-wrap break-words">{cell.text}</span>
  if (cell.kind === 'list') {
    return <ul className="list-disc pl-4 space-y-0.5">{cell.items.map((item, i) => <li key={i}><OutputCell cell={item} /></li>)}</ul>
  }
  if (cell.kind === 'rows') return <OutputList rows={cell.rows} nested />
  return <RawFold text={cell.text} />
}

function OutputList({ rows, nested = false }) {
  return (
    <dl className={`grid grid-cols-[minmax(4.5rem,8rem)_minmax(0,1fr)] gap-x-3 gap-y-1 ${nested ? 'ml-1 pl-3 border-l border-line' : ''}`}>
      {rows.map((row, i) => (
        <Fragment key={i}>
          <dt className="text-dim break-words">{row.label}</dt>
          <dd className="min-w-0 text-ink"><OutputCell cell={row.cell} /></dd>
        </Fragment>
      ))}
    </dl>
  )
}

// 출력 — 구조화된 객체면 이름 · 값 줄, 그 밖(산문 · 배열 · 빈 객체)은 기록된 원문 그대로. 스펙이 이 자리를 `node-exec-output` 으로 찾는다
function OutputBody({ ex, compact = false }) {
  const rows = ex.output_parsed ? outputRows(ex.output_parsed) : []
  if (rows.length) {
    return (
      <div className={`overflow-y-auto text-xs ${compact ? 'max-h-48' : 'max-h-64'}`} data-testid="node-exec-output">
        <OutputList rows={rows} />
      </div>
    )
  }
  return (
    <pre className={`whitespace-pre-wrap text-xs text-ink overflow-y-auto ${compact ? 'max-h-48' : 'max-h-64 font-mono'}`} data-testid="node-exec-output">
      {ex.output_raw}
    </pre>
  )
}

const SHOWN = 20
/** 한 노드의 기록들 - 마지막 것부터 스무 개만 세우고 나머지는 눌러서 더 본다. 스웜의 일꾼 하나에는 기록이 수천이다(D851). `row(record, last)` 가 하나를 그린다 */
export function ExecRecords({ execs, row }) {
  const [most, setMost] = useState(SHOWN)
  const from = Math.max(0, execs.length - most)
  return (
    <>
      {from > 0 && <button type="button" className="mt-3 text-xs text-dim hover:text-ink" onClick={() => setMost(most + 50)}>Show earlier records ({from.toLocaleString('en-US')})</button>}
      {execs.slice(from).map((ex, i) => <Fragment key={from + i}>{row(ex, from + i === execs.length - 1)}</Fragment>)}
    </>
  )
}

/** 펼친 자리에만 선다 - 앞부분만 든 기록(D851)이면 그때 전문을 읽는다 */
const Whole = ({ ex, runId, children }) => children(useWholeCall(ex, runId))

// `title` 은 이 기록의 단계 이름(역할 제목)이다 — 없으면 id 를 낱말로 푼다. `agentName` 이 없으면 기록의 에이전트 id 를 낱말로 푼다(인스펙터의 compact 는 로스터를 받지 않는다).
export default function ExecRecord({ ex, runId = null, last = false, agentEmail = null, compact = false, title = null, agentName = null }) {
  const [open, setOpen] = useState(last)
  const step = title || humanizeId(ex.node)
  const who = agentName || (ex.agent_id ? humanizeId(ex.agent_id) : '')
  const round = ex.iteration != null ? ` · Round ${ex.iteration}` : ''
  const technical = [
    ['Step ID', ex.node],
    ['Agent ID', ex.agent_id],
    ['Model', ex.model],
    ['Runs in', runsInWord(ex.transport), true],
    ['Answer confidence', ex.confidence],
  ]
  if (compact) {
    const state = ex.status === 'ok' ? 'done' : ex.status
    const tok = fmtTokens((ex.tokens?.input || 0) + (ex.tokens?.output || 0) + (!ex.tokens?.input && !ex.tokens?.output ? ex.tokens?.total || 0 : 0))
    return (
      <div className="border border-line rounded-lg mb-2 overflow-hidden" data-testid="node-exec" data-node-id={ex.node}
        data-iteration={ex.iteration ?? ''}>
        <button onClick={() => setOpen(!open)} aria-expanded={open} className="w-full text-left px-2.5 py-1.5 text-sm flex items-center gap-2 hover:bg-hover">
          <span className="font-medium text-ink">{step}{round}</span>
          {who && <span className="chip">{who}</span>}
          <span style={{ color: stateColor(state) }}>{statusLabel(state)}</span>
          <span className="text-dim ml-auto tabular-nums">{tok ? `${tok} tokens · ` : ''}{ex.seconds}s</span>
        </button>
        {open && (
          <div className="border-t border-line px-2.5 py-2 space-y-2 bg-bg/40">
            <Whole ex={ex} runId={runId}>{(whole) => (
              <>
                <SentText text={whole.prompt_composed} testId="exec-sent" />
                <div>
                  <div className="text-xs text-dim mb-0.5">Output</div>
                  <OutputBody ex={whole} compact />
                </div>
              </>
            )}</Whole>
            <TechnicalDetails rows={technical} testId="exec-technical-details" />
          </div>
        )}
      </div>
    )
  }

  const exUl = extractUsageLimit(ex, agentEmail)
  return (
    <div className="mt-3 border-t border-line pt-2.5" data-testid="node-exec" data-node-id={ex.node}
      data-iteration={ex.iteration ?? ''}>
      <div className="text-mut font-medium flex items-center gap-1.5 flex-wrap">
        <span>{step}{round}</span>
        {who && <span className="chip">{who}</span>}
        {exUl ? <UsageLimitBadge usageLimit={exUl} email={agentEmail} />
          : <span style={{ color: STATE_COLOR[ex.status === 'ok' ? 'done' : isTerminalState(ex.status) ? ex.status : 'failed'] }}>{statusLabel(ex.status)}</span>}
        <span className="text-dim tabular-nums">{ex.seconds}s</span>
        {ex.confidence && ex.confidence !== 'exact' && (
          <span className="chip" title="Copied from the terminal screen, so it may differ slightly">Approximate answer</span>
        )}
      </div>
      <Collapsible title="Show what was sent">
        <Whole ex={ex} runId={runId}>{(whole) => <pre className="whitespace-pre-wrap text-xs text-mut max-h-64 overflow-y-auto font-mono">{whole.prompt_composed}</pre>}</Whole>
      </Collapsible>
      <Collapsible title="Output" open={last}>
        <Whole ex={ex} runId={runId}>{(whole) => <OutputBody ex={whole} />}</Whole>
      </Collapsible>
      <TechnicalDetails className="mt-2" rows={technical} testId="exec-technical-details" />
    </div>
  )
}

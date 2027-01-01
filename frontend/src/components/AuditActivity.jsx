// Runs와 노드 패널은 같은 감사 저장소를 구독한다. 보이는 목록만 3초마다 읽는다 - 손으로 다시 읽는 단추가 없다(D769).
// 행의 글은 사람 말이다(UI8 S67) — 종류 · 분류 · 결정 · 행위자는 lib/auditCopy.js 가 풀고, 서버가 준 열쇠(kind · run · task · 행위자 id)와 원문은
// 접힌 Details 에 그대로 둔다. 거르기 `<select>` 의 value 는 서버에 가는 열쇠라 예전 그대로다.
import { useState } from 'react'
import { useLiveAudit, useLiveRegistry } from '../lib/liveData.js'
import { errorText } from '../lib/errorText.js'
import { fmtWhen } from '../lib/format.js'
import { fullWhen } from '../lib/fullWhen.js'
import { CATEGORY_OPTIONS, KIND_OPTIONS, actorLabel, categoryLabel, decisionLabel, kindLabel, nodeLabel, summaryLine } from '../lib/auditCopy.js'
import { IconChevronRight, IconHistory } from './icons.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import EmptyState from './EmptyState.jsx'
import ErrorNote from './inbox/ErrorNote.jsx'

// 펼친 칸에 그대로 두는 열쇠들 — 화면에서 풀어 쓴 값(종류 · 행위자 · 결정)의 원래 값과 id. 비어 있는 칸은 건너뛴다. 줄이 그리지 않은 요약(`said` 가 비었다)도 여기에 남는다
const detailFacts = (item, said) => [
  ['Kind', item.kind],
  ['Summary', said ? '' : item.summary],
  ['Run ID', item.run_id],
  ['Node', item.node],
  ['Round', item.iteration != null ? String(item.iteration) : ''],
  ['Task ID', item.task_id],
  ['Connection', item.connection],
  ['Agent', item.agent],
  ['Actor', item.actor ? `${item.actor.type || 'system'}: ${item.actor.id || 'unknown'}` : ''],
  ['Decision', item.decision],
].filter(([, v]) => v)

// 행 하나 — 한 줄은 사람 말(무엇 · 누가 · 어느 노드 · 결정 · 분류 · 언제)이고, 누르면 원래 열쇠와 id, 그 run 으로 가는 길이 펼쳐진다
function ActivityRow({ item, agentName, onOpenRun }) {
  const said = summaryLine(item)
  const facts = detailFacts(item, said)
  return (
    <li data-testid="audit-row" data-kind={item.kind}>
      <details data-testid="audit-details">
        <summary className="settings-row settings-summary">
          <span className="min-w-0 flex-1">
            <span className="flex flex-wrap items-baseline gap-x-2 text-xs text-mut">
              <span className="settings-row-title">{kindLabel(item.kind)}</span>
              <span data-testid="audit-actor">{actorLabel(item, agentName)}</span>
              {item.node && <span>{nodeLabel(item.node, item.iteration)}</span>}
              {item.decision && <span>{decisionLabel(item.decision)}</span>}
              {(item.categories || []).map((c) => <span key={c}>{categoryLabel(c)}</span>)}
            </span>
            {said && <span className="mt-0.5 block break-words text-xs text-mut">{said}</span>}
          </span>
          <time className="shrink-0 text-xs tabular-nums text-dim" dateTime={item.ts} title={fullWhen(item.ts)}>{fmtWhen(item.ts) || item.ts}</time>
          <IconChevronRight size={14} className="settings-chevron" />
        </summary>
        <div className="space-y-1 px-4 pb-3 text-xs">
          {facts.map(([k, v]) => (
            <div key={k} className="flex gap-3 items-baseline">
              <span className="w-24 shrink-0 text-dim">{k}</span>
              <span className="min-w-0 break-all font-mono text-mut">{v}</span>
            </div>
          ))}
          {item.detail && <pre className="pt-1 whitespace-pre-wrap break-words font-mono text-mut">{item.detail}</pre>}
          {item.run_id && onOpenRun && <button type="button" className="btn-secondary btn-sm -ml-2.5" onClick={() => onOpenRun(item.run_id)}>Open run</button>}
        </div>
      </details>
    </li>
  )
}

export default function AuditActivity({ active = true, runId = null, nodeId = null, onOpenRun = null }) {
  const [agent, setAgent] = useState('')
  const [kind, setKind] = useState('')
  const [run, setRun] = useState('')
  const [category, setCategory] = useState('')
  const filters = { agent, kind, run: runId || run, category, node: nodeId, limit: 50 }
  const state = useLiveAudit(filters, active)
  // 에이전트 이름은 이미 읽어 둔 로스터에서 찾는다 — 새 요청은 없다. 모르면 id 를 사람 글자로 푼다
  const roster = useLiveRegistry().roster
  const agentName = (id) => (Array.isArray(roster) ? roster.find((a) => a?.id === id)?.name : '') || ''
  // 읽기 실패는 한 줄과 접힌 원문(S74)
  const failed = state.error ? errorText(state.error, { doing: 'load the activity' }) : null
  return (
    <section className={nodeId ? 'min-w-0 space-y-3' : 'mx-auto w-full max-w-(--content-w) min-w-0 space-y-4 p-4'} aria-label={nodeId ? 'Node activity' : 'Activity'}
      data-testid={nodeId ? 'node-activity' : 'audit-activity'}>
      {!nodeId && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <input aria-label="Activity agent" placeholder="Agent" className="input" value={agent} onChange={(e) => setAgent(e.target.value)} />
          <input aria-label="Activity run" placeholder="Run" title="Paste the ID of a run" className="input" value={run} onChange={(e) => setRun(e.target.value)} />
          <select aria-label="Activity kind" className="input" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">All kinds</option>{KIND_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
          <select aria-label="Activity category" className="input" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All categories</option>{CATEGORY_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </div>
      )}
      <ErrorNote error={failed} testId="audit-error" />
      {state.loading && <ActivityIndicator label="Loading activity" />}
      {!state.loading && !state.error && !state.items.length && <EmptyState icon={IconHistory} title="No activity" />}
      {state.items.length > 0 && (
        <ol className="settings-group overflow-hidden" aria-label="Activity log">
          {state.items.map((item, i) => <ActivityRow key={item.event_id || `${item.ts}-${i}`} item={item} agentName={agentName} onOpenRun={onOpenRun} />)}
        </ol>
      )}
      {state.hasMore && (
        <div className="flex justify-center">
          <button type="button" className="btn-secondary btn-sm" disabled={state.loadingMore} onClick={state.loadMore} data-testid="audit-show-more">
            {state.loadingMore ? 'Loading…' : 'Show more'}
          </button>
        </div>
      )}
    </section>
  )
}

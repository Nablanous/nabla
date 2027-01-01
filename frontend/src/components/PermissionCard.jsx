// 도구 승인·노드 시작 승인의 공통 카드. 글은 서버가 열쇠만 가려 보낸 그대로다(`backend/approval_text.py`). 다 싣지 못한 요청은 그렇다고 말한다(`action.cut`).
// UI8 - 도구는 사람 말(`Run a command` · `Delete file`)로 보이고, 날 도구 이름 · 서버 id · 권한 값은 접힌 Technical details 에 그대로 있다.
// 사람이 허락할 내용(명령 · 경로 · 주소)은 모노 그대로 남는다. 앱의 도구는 누구에게 무엇을 보내는지, 시작 승인은 무슨 일을 맡기는지를 칸마다 보인다(`askedRows`). 상자는 중립 카드이고, 첫 줄은 허락할 행동과 청한 에이전트뿐이다(위험 분류는 Technical details).
import { useState } from 'react'
import { useNodeDecision } from '../lib/useNodeDecision.js'
import { agentNameOf } from '../lib/chatStatus.js'
import { errorText } from '../lib/errorText.js'
import { humanizeId } from '../lib/format.js'
import { actionFacts, askedFolder, askedRows, describeAction } from '../lib/inboxCopy.js'
import { useLiveRegistry } from '../lib/liveData.js'
import ClampedText from './ClampedText.jsx'
import { DecisionError } from './inbox/ErrorNote.jsx'
import ApprovalActions from './ui/ApprovalActions.jsx'

const CATEGORY = { delete: 'Delete', external_send: 'External send', payment: 'Payment', credential_use: 'Credentials',
  all: 'All actions', node_start: 'Node start' }

// 사용자가 Settings 에서 만든 규칙에 걸렸다(`rule:<id>`) - 규칙 id 는 만들 때 붙은 불투명한 값이라 `Rule` 줄에 그대로 둔다
const RULE_PREFIX = 'rule:'
const categoryLabel = (category) => CATEGORY[category] || humanizeId(category)

/** 보내는 것의 칸들. 앱에 가는 글은 끝까지 보이고, 맡길 일은 사람이 쓴 글이라 여섯 줄에서 접는다(`folds`). */
function Asked({ rows, folds }) {
  return (
    <dl className="grid grid-cols-[fit-content(8rem)_minmax(0,1fr)] gap-x-4 gap-y-1.5" data-testid="permission-arguments">
      {rows.map(([name, value], index) => (
        <div key={index} className="contents">
          <dt className="break-words text-mut">{name}</dt>
          <dd className="text-ink">{folds ? <ClampedText text={value} className="text-ink" /> : <p className="whitespace-pre-wrap break-words">{value}</p>}</dd>
        </div>
      ))}
    </dl>
  )
}

export default function PermissionCard({ approval }) {
  const { decideApproval, busy, err } = useNodeDecision(approval.run_id)
  const { roster } = useLiveRegistry()
  const [result, setResult] = useState(null)
  const action = approval.action || {}
  const state = result?.state || approval.state
  const pending = state === 'pending'
  const decide = async (kind) => { const next = await decideApproval(approval.id, kind); if (next) setResult(next) }
  const what = describeAction(action, approval.categories)
  const folder = askedFolder(action.workspace)
  const rows = askedRows(action)
  const paths = (action.paths || []).filter((path) => path !== '<workspace>')           // 작업 폴더 자체는 `in <폴더 이름>` 이 말한다
  const categories = approval.categories || []
  const kinds = [...new Set(categories.filter((c) => !c.startsWith(RULE_PREFIX)).map(categoryLabel))]
  const facts = [...actionFacts(action, what.text), ...kinds.map((kind) => ['Category', kind]),
    ...categories.filter((c) => c.startsWith(RULE_PREFIX)).map((c) => ['Rule', c.slice(RULE_PREFIX.length)])]
  const agent = approval.agent ? agentNameOf(roster, approval.agent) : 'Agent'
  const step = approval.node ? humanizeId(approval.node) : ''
  const who = step && step.toLowerCase() !== agent.toLowerCase() ? `${agent} · ${step}` : agent
  return (
    <div data-testid="permission-card" data-approval-id={approval.id} className={`card p-4 text-sm space-y-3${pending ? ' card-raised' : ''}`}>
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 min-w-0">
        <span className="min-w-0 font-medium text-ink break-words" data-testid="permission-card-action">{what.text}</span>
        <span className="ml-auto min-w-0 truncate text-xs text-dim" title={who}>{who}</span>
      </div>
      {(what.via || folder) && (
        <div className="space-y-1">
          {what.via && <div className="text-mut break-words">via {what.via}</div>}
          {folder && <div className="text-mut break-words" title={folder.title || undefined}>in {folder.name}</div>}
        </div>
      )}
      {rows.length > 0 ? <Asked rows={rows} folds={action.source === 'node'} /> : <>
        {action.command && <pre className="rounded-lg bg-panel2 px-3 py-2 font-mono whitespace-pre-wrap break-words text-xs text-ink">{action.command}</pre>}
        {paths.map((path, index) => <div key={index} className="text-mut font-mono text-xs break-words">{path}</div>)}
        {(action.urls || []).map((url, index) => <div key={index} className="text-mut break-words">{url}</div>)}
      </>}
      {action.preview && action.preview !== action.tool && <div className="text-mut whitespace-pre-wrap break-words">{action.preview}</div>}
      {action.cut && <div className="text-ink">Only the first part of this request is shown.</div>}
      {pending ? (
        <ApprovalActions approve={{ label: 'Allow', busy: busy?.kind === 'allow', onClick: () => decide('allow') }}
          reject={{ label: 'Deny', busy: busy?.kind === 'deny', onClick: () => decide('deny') }} />
      ) : <div role="status" className="text-mut">{humanizeId(state)}</div>}
      <DecisionError error={err ? errorText(err, { doing: 'send your answer' }) : null} />
      {facts.length > 0 && (
        <details className="text-xs" data-testid="permission-technical-details">
          <summary className="cursor-pointer select-none text-mut hover:text-ink">Technical details</summary>
          <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
            {facts.map(([label, value]) => <div key={`${label}:${value}`} className="contents"><dt className="text-mut">{label}</dt><dd className="font-mono text-ink break-all">{value}</dd></div>)}
          </dl>
        </details>
      )}
    </div>
  )
}

import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { SkeletonLines } from '../Skeleton.jsx'
import { ErrorState } from '../ui/index.js'
import { PanelHeader } from './fields.jsx'

// Chat 이 고정한 판과 일치할 때만 받는 회사를 보여 준다. 이 단계는 에이전트를 실행하지 않는다.
export default function DecisionInspector({ decision, onClose }) {
  const [tool, setTool] = useState(null)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let current = true
    api.studioTools.get(decision.tool).then(saved => {
      if (current) setTool(saved?.operation === 'decision' && saved.version === decision.version ? saved : false)
    }, () => { if (current) setTool(false) })
    return () => { current = false }
  }, [decision.tool, decision.version, retry])
  const facts = [
    ['Tool', tool?.name],
    ['Sends to', tool?.destination],
    ['Reads', decision.input === 'handoff' ? 'Previous step output' : 'Workflow input'],
  ]
  if (decision.equals) facts.push(['Yes when', decision.equals])
  return <div className="p-4" data-testid="decision-inspector">
    <PanelHeader title="Decision" onClose={onClose} />
    {tool === null ? <SkeletonLines rows={3} /> : !tool
      ? <ErrorState title="Saved tool unavailable" onRetry={() => { setTool(null); setRetry(retry + 1) }} />
      : <dl>{facts.map(([label, value]) => <div key={label} className="settings-row items-start">
        <dt className="settings-row-title w-24 shrink-0">{label}</dt>
        <dd className="min-w-0 flex-1 wrap-anywhere text-sm text-ink">{value}</dd>
      </div>)}</dl>}
  </div>
}

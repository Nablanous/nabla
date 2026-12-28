// 앱의 과금을 사람에게 한 번 묻는다(D863) - 벤더가 요금제라고 말해 주지 않는 앱은 사람만 안다. 답하기 전에는 종량으로 보므로(D165) 팀과 스웜이 그 앱을 부르지 않는다.
// 물음과 두 답은 스웜 카드(runtime `builder/SwarmCard.tsx`)와 같고, 답은 Settings › Spend › Billing declarations 의 것이다.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { studioError } from '../lib/studioError.js'
import AgentAvatar from './AgentAvatar.jsx'
import SegTabs from './SegTabs.jsx'
import StudioError from './studio/StudioError.jsx'
import { Button } from './ui/index.js'

const QUESTION = 'How do you pay for it?'
const ANSWERS = [{ value: 'subscription', label: 'Subscription or free' }, { value: 'metered', label: 'Pay per use' }]
const said = (error) => studioError(error, { doing: 'save it' })

/** 목록에 서는 줄 하나 - 답하면 `onAnswered(id, 답)` 이 다음 일을 한다. `ask` - `{ agent_id, name }` · `lead` - 고르는 목록에서 이 줄을 다른 줄과 맞추는 빈 체크 칸 */
export default function BillingAsk({ ask, agent = null, lead = null, onAnswered }) {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)
  const answer = async (billing) => {
    setSaving(true)
    setError(null)
    try {
      await api.declareBilling(ask.agent_id, billing)
      await onAnswered(ask.agent_id, billing)
    } catch (e) { setError(said(e)) } finally { setSaving(false) }
  }
  return (
    <div role="group" aria-label={`${ask.name}: ${QUESTION}`} className="px-3 py-2" data-testid="billing-ask" data-agent={ask.agent_id}>
      <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1.5">
        {lead}
        <AgentAvatar agent={agent} agentRef={ask.agent_id} size={24} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm text-ink">{ask.name}</span>
          <span className="block truncate text-xs text-dim">{QUESTION}</span>
        </span>
        <span className="flex shrink-0 gap-1.5">
          {ANSWERS.map(({ value, label }) => <Button key={value} size="sm" disabled={saving} onClick={() => answer(value)} data-testid={`billing-${value}`}>{label}</Button>)}
        </span>
      </div>
      <StudioError error={error} />
    </div>
  )
}

/** 앱 하나의 화면에 서는 설정 줄 - 벤더가 답한 앱에는 서지 않고, 사람이 답한 뒤에는 그 답을 바꾸는 자리다. `framed` 가 거짓이면 이미 묶음 안(계정의 줄)이라 제 틀을 두지 않는다. */
export function BillingRow({ agentId, framed = true }) {
  const [row, setRow] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    let alive = true
    setRow(null)
    setError(null)
    api.spendAgent(agentId).then((got) => { if (alive) setRow(got) }).catch(() => {})
    return () => { alive = false }
  }, [agentId])
  const { basis, class: billing } = row?.billing || {}
  if (basis !== 'unknown' && basis !== 'declared') return null
  const answer = async (value) => {
    setError(null)
    try {
      await api.declareBilling(agentId, value)
      setRow(await api.spendAgent(agentId))
    } catch (e) { setError(said(e)) }
  }
  return (
    <div className={framed ? 'settings-group' : undefined}>
      <div className="settings-row flex-wrap" data-testid="billing-row" data-agent={agentId}>
        <span className={framed ? 'settings-row-title' : 'settings-row-desc mt-0'}>{QUESTION}</span>
        <SegTabs size="sm" label={QUESTION} options={ANSWERS} onChange={answer} value={basis === 'unknown' ? null : billing === 'metered' ? 'metered' : 'subscription'} />
      </div>
      <StudioError error={error} />
    </div>
  )
}

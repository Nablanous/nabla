// Agent Hub › 에이전트 상세의 Chat 줄(D648 · D651 1단계) - 특화 에이전트를 채팅 엔진에서 쓸지를 사람이 정하는 스위치 둘과 권한의 상한.
//   · `Use in chat` - 엔진이 이 에이전트를 provider instance(`nabla-<id>`)로 등록해 composer 의 Agent 선택기에 세운다(계약 4.1 의 `enabled`).
//   · `Allow delegation` - 사람이 아닌 쪽(다른 에이전트 · 하위 에이전트)이 이 에이전트로 일을 넘길 수 있다(`delegatable`, 기본 꺼짐 - D648 · D649). Chat 에서 사람만 일을
//     시킬 수 있는 하네스(D880)의 에이전트에는 없다.
// 둘 다 `PUT /api/engine/agents/{id}`(`require_human`)로 저장하고 목록을 다시 읽어 서버의 값을 그린다. 엔진이 이 에이전트를 못 돌리면(격리 하네스 - 불변식 7,
// 지원하지 않는 기반) 서버의 까닭 한 줄을 보이고 켜기를 막는다 - 격리를 풀어 주는 길은 여기 없다. 켜져 있는 스위치는 그래도 끌 수 있다(서버는 끄기를 늘 받는다).
// 구역은 엔진이 구성된 판에서, 엔진 목록에 실린 에이전트(특화)에만 선다(`useAgentEngine` 의 `row`) - 목록을 못 읽으면 서지 않는다. 껍데기는 AgentDetail 이 그린다.
// 같은 읽기가 상세 머리의 `Chat` 을 정한다(`chat` - engineAgent.js 의 `chatEntry`): 엔진이 그 에이전트를 지금 돌릴 때만 단추이고, 아니면 짧은 까닭이다.
import { useState } from 'react'
import { api } from '../../api.js'
import SegTabs from '../../components/SegTabs.jsx'
import { SwitchRow } from '../../components/Switch.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import { agentOuterName } from '../../lib/agentCard.js'
import { errorText } from '../../lib/errorText.js'
import { isConfigured } from '../engine-chat/engineChat.js'
import { refreshEngineAgents, useEngineAgents, useEngineStatus } from '../engine-chat/engineStatus.js'
import { ceilingFields, ceilingOf, ceilingsOn, chatEntry, eligibilityNotes, engineFacts, engineRowOf, personOnly, refusalOf, switchLocked } from './engineAgent.js'

/** 그 에이전트의 엔진 칸 `{row, agents, chat, delegates}` - `row` 는 엔진 목록(`agents`)의 줄(엔진이 구성되지 않았거나 목록에 없으면 null), `chat` 은 상세 머리의 `Chat` 판정(`chatEntry`),
 *  `delegates` 는 다른 에이전트의 일을 맡을 수 있는 편인가다. 상세가 설 때마다 목록을 새로 읽는다. `roster` 는 로스터의 그 줄이다(목록에 없는 에이전트의 까닭 글을 가른다 - `chatEntry`) */
export function useAgentEngine(agentId, roster = null, chatRow = null) {
  const engine = useEngineStatus(true)
  const on = isConfigured(engine.status)
  const list = useEngineAgents(on)
  const row = on && list.phase !== 'failed' ? engineRowOf(list.agents, agentId) : null
  return { row, agents: list.agents, chat: chatEntry(engine, list, agentId, roster, chatRow), delegates: !personOnly(list.connectable, row?.harness) }
}

/** `saidAbove` 는 상세의 맨 위 안내가 같은 까닭을 이미 말한다는 뜻이다 - 여기서 되풀이하지 않는다. `delegates` 가 거짓이면 일을 맡기는 스위치가 없다 */
export default function AgentEngine({ row, saidAbove = false, delegates = true }) {
  const [pending, setPending] = useState(null)   // 저장 중인 칸 `{field, value}` - 그동안 스위치는 고른 값을 보이고 멈춘다
  const [err, setErr] = useState('')
  const refusal = refusalOf(row)
  const valueOf = (field) => (pending?.field === field ? pending.value : row[field] === true)
  const ceiling = pending?.field === 'ceiling' ? pending.value : ceilingOf(row)
  const canEditCeiling = !row.builtIn && Boolean(ceiling)
  const locked = (field) => pending !== null || switchLocked(refusal, valueOf(field))
  const save = async (field, value, body = { [field]: value }) => {
    if (pending) return
    setPending({ field, value })
    setErr('')
    try {
      await api.engine.setAgent(row.agentId, body)
      await refreshEngineAgents()
    } catch (e) {
      setErr(errorText(e, { doing: 'save this setting' }).line)
    } finally {
      setPending(null)
    }
  }
  const notes = eligibilityNotes(row)
  return (
    <>
      <SwitchRow title="Use in chat" checked={valueOf('enabled')} disabled={locked('enabled')} onChange={(next) => save('enabled', next)}
        testId="agent-engine-enabled" />
      {delegates && (
        <SwitchRow title="Allow delegation" checked={valueOf('delegatable')} disabled={locked('delegatable')}
          onChange={(next) => save('delegatable', next)} testId="agent-engine-delegatable" />
      )}
      {canEditCeiling && (
        <div className="settings-row flex-wrap gap-2" data-testid="agent-engine-ceiling">
          <span className="settings-row-title">Highest permission</span>
          <SegTabs value={ceiling} onChange={(next) => save('ceiling', next, ceilingFields(next))}
            options={ceilingsOn(row.baseDriver).map((option) => ({ ...option, testId: `agent-engine-ceiling-${option.value}` }))}
            label="Highest permission" disabled={pending !== null} testId="agent-engine-ceiling-picker" />
        </div>
      )}
      {refusal?.shown && !saidAbove && (
        <div className={`text-xs px-4 py-3 ${refusal.blocking ? 'text-warn' : 'text-mut'}`} data-testid="agent-engine-refusal" data-code={refusal.code}>
          <PrivateInline text={refusal.message} />
        </div>
      )}
      {/* 엔진 · 서버가 준 문장에는 로그인 계정의 메일이 들 수 있다 - 글 속 주소만 가린 글로(D703) */}
      {err && <div role="alert" className="text-xs text-err px-4 py-3"><PrivateInline text={err} /></div>}
      {notes.length > 0 && (
        <ul className="px-4 py-3 space-y-1" data-testid="agent-engine-notes">
          {notes.map((note) => <li key={note} className="text-xs text-mut">{note}</li>)}
        </ul>
      )}
    </>
  )
}

/** 엔진이 이 에이전트를 무엇으로 돌리는가(기반 · 모델, 고칠 수 없는 상한). `computer` - 로컬 모델이 지금 도는 컴퓨터 */
export function EngineFacts({ row, computer = '', onOpenBase = null }) {
  const editable = !row.builtIn && Boolean(ceilingOf(row))
  return engineFacts(row, computer).filter((fact) => fact.key !== 'ceiling' || !editable).map((fact) => {
    // 기반 계정의 이름은 메일일 수 있다 - 단추 글 · 툴팁 모두 메일을 걷은 바깥 이름이다(D703, 단추 안에는 눈 단추를 둘 수 없다)
    const base = fact.key === 'base' && row.baseAgentId && onOpenBase ? agentOuterName(row.baseAgentName || fact.value, row.baseAgentId) : ''
    return (
      <div key={fact.key} className="settings-row" data-testid={`agent-engine-${fact.key}`}>
        <span className="settings-row-title">{fact.label}</span>
        {base
          ? <button type="button" onClick={() => onOpenBase(row.baseAgentId)} className="link-btn min-w-0 truncate text-sm" title={base}>{base}</button>
          : <span className="min-w-0 truncate text-sm text-mut" title={fact.value}>{fact.value}</span>}
      </div>
    )
  })
}

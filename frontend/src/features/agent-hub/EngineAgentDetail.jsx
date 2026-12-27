// 엔진 전용 에이전트의 상세(D699 → D769) - 로스터에 없고 Chat 엔진만 아는 에이전트(Muse Code · fx · 레지스트리에서 더한 agent, `engineOnly`). 옛 `Chat only` 구역의
// 카드가 창(EngineSetupDialog)을 열던 것을 다른 에이전트와 같은 틀(DetailFrame)로 옮겼다: 같은 머리, 그리고 펼친 `Chat settings` 묶음(Use in Chat · 엔진이 알린 상태 · 엔진의
// 설정 화면 - 로그인 · Runtime · Environment · Models · Remove from Chat)과 접힌 Advanced 다. 지시문 · 스킬은 엔진이 쥐어 여기에는 없다.
// 끄기는 펼친 묶음의 Use in Chat 스위치 하나다 - 그와 겹치던 ⋯ 의 `Turn off in Chat`(⋯ 의 유일한 항목)과 Advanced 안의 `Technical details` 이름 줄은 걷었다.
import { useState } from 'react'
import { api } from '../../api.js'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame, { DETAIL_FACE, DetailStatus } from '../../components/DetailFrame.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import { Row } from '../../components/AgentDetail.jsx'
import { agentOuterName } from '../../lib/agentCard.js'
import { errorText } from '../../lib/errorText.js'
import { setChatEngines } from '../engine-chat/engineStatus.js'
import { EnginePage, EngineStateRow, UseInChatSwitch } from './EngineSetupDialog.jsx'
import { engineLogoRef, engineStateWord } from './chatEngines.js'
import Notice from '../../components/Notice.jsx'

export default function EngineAgentDetail({ engine, listing, onBack = null }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const word = engineStateWord(engine, listing)
  const on = engine.useInChat === true
  const name = agentOuterName(engine.name, engine.instanceId)
  const toggle = async (next) => {
    if (busy) return
    setBusy(true); setErr('')
    try { setChatEngines(await api.engine.setEngine(engine.instanceId, next)) }
    catch (e) { setErr(errorText(e, { doing: 'change Chat' }).line) }
    finally { setBusy(false) }
  }
  return (
    <DetailFrame testId="engine-agent-detail" data-instance-id={engine.instanceId} onBack={onBack} backTestId="engine-agent-back"
      face={<AgentAvatar agentRef={engineLogoRef(engine)} size={DETAIL_FACE} />} title={<PrivateInline text={engine.name} />} outerTitle={name}
      status={<DetailStatus tone={word.tone} word={word.word} title={word.title || undefined} data-testid="engine-agent-status" />}
      actions={!on && <button type="button" className="btn-secondary" disabled={busy} onClick={() => toggle(true)} data-testid="engine-agent-chat-on">Turn on in Chat</button>}
      strip={err && <Notice surface="strip" tone="err" title={<PrivateInline text={err} />} />}>
      <CollapsibleGroup title="Chat settings" defaultOpen testId="engine-agent-chat-settings">
        <UseInChatSwitch engine={engine} />
        <EngineStateRow engine={engine} listing={listing} />
        <div className="px-4 py-3"><EnginePage instanceId={engine.instanceId} title={name} className="h-[480px]" /></div>
      </CollapsibleGroup>
      <CollapsibleGroup title="Advanced" testId="engine-agent-advanced">
        <Row k="Instance ID" mono v={engine.instanceId} />
        <Row k="Driver" mono v={engine.driver} />
        <Row k="Status detail" v={engine.instance?.message ? <PrivateInline text={engine.instance.message} /> : null} />
      </CollapsibleGroup>
    </DetailFrame>
  )
}

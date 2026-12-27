// Agent Hub 의 에이전트 상세(Workspace PRD §11.1 → D699 - 명세 3.6). 옛 보기 줄(Overview · Apps · MCP & plugins · Memory)은 걷었다 - 앱은 상세 몸통의
// Apps 줄이고(AgentAppsBar), 기억은 ⋯ 의 `View memory` 가 그 에이전트로 거른 창(Memory)을 연다.
// `appsRequest` 는 옛 Apps 탭의 id `apps`(⌘K 의 Apps)에 Agents 가 이 상세로 건 청이다 - 0 이 아닌 새 값이면(청이 이 상세를 열었으면 마운트 때도) Apps 줄의 목록을
// 펴고 그 자리로 간 뒤 `onAppsHandled` 로 거둔다.
// 상세는 늘 마운트돼 있다(Probe · 로그인 · 편집 상태가 그대로 남는다). 에이전트가 바뀌면 같은 상세가 새 에이전트를 그린다.
import { useState } from 'react'
import AgentDetail from '../../components/AgentDetail.jsx'
import Modal, { ModalHeader } from '../../components/Modal.jsx'
import Memory from '../../tabs/Memory.jsx'
import { agentOuterName } from '../../lib/agentCard.js'
import { displayName } from '../../lib/format.js'
import { useChatEngine } from './AgentChat.jsx'

export default function AgentHubDetail({ appsRequest = 0, ...props }) {
  const { agent, active = true } = props
  const [memory, setMemory] = useState(null)        // 기억 창을 연 에이전트 id
  // 같은 에이전트가 Chat 에서 저장한 기억은 쓴 쪽이 `basic:<엔진 계정>` 이다 - 함께 모은다(D770)
  const chat = useChatEngine(agent.id).row?.engine?.instanceId
  const name = agentOuterName(displayName(agent.name), displayName(agent.id) || agent.id)
  return (
    <>
      <AgentDetail {...props} appsRequest={appsRequest} onOpenMemory={() => setMemory(agent.id)} />
      {memory === agent.id && (
        <Modal onClose={() => setMemory(null)} label={`Memory - ${name}`} size="lg" padded portal boxTestId="agent-memory">
          <ModalHeader title={`${name} memory`} onClose={() => setMemory(null)} />
          <div className="max-h-[70vh] overflow-y-auto"><Memory active={active} agent={chat ? `${agent.id},basic:${chat}` : agent.id} /></div>
        </Modal>
      )}
    </>
  )
}

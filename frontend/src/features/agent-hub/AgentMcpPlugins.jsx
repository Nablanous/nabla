// 에이전트 상세 › Advanced 의 `Servers and plugins` 묶음 - 하네스가 자기 설정에 든 서버 · 플러그인(AgentHarnessInventory)이다. Apps 는 AgentAppsBar 가 그린다.
// 자기 설정을 Nabla 가 읽지 못하는 하네스(API · 로컬 모델 · 표에 없는 CLI)에는 묶음이 없다. 처음부터 붙여 두고 답이 "없다" 일 때 숨긴다 -
// 답을 기다렸다가 붙이면 있는 하네스(대부분)의 묶음이 늦게 선다.
import { useState } from 'react'
import { IconChevronRight } from '../../components/icons.jsx'
import { Shown } from '../../lib/paneShown.js'
import AgentHarnessInventory from './AgentHarnessInventory.jsx'

export default function AgentMcpPlugins({ agent, active = true }) {
  const [inventory, setInventory] = useState({ id: agent.id, supported: null })
  const none = inventory.id === agent.id && inventory.supported === false
  return (
    <details className="settings-group" hidden={none} data-testid="agent-mcp">
      <summary className="settings-row settings-summary">
        <span className="settings-row-title min-w-0 flex-1 truncate">Servers and plugins</span>
        <IconChevronRight size={14} className="settings-chevron" />
      </summary>
      {/* 숨긴 칸 안의 가린 글(설정 폴더 경로의 메일)에 숨었다고 알린다(D703 · lib/paneShown.js) */}
      <div className="px-4 py-3" data-testid="agent-mcp-view">
        <Shown when={!none}>
          <AgentHarnessInventory agent={agent} active={active} onSupported={(supported) => setInventory({ id: agent.id, supported })} />
        </Shown>
      </div>
    </details>
  )
}

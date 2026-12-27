// 에이전트 상세 장착판의 Tools 묶음과 Built in 묶음(D769).
//   · Tools - 이 에이전트에 붙인 Studio 도구. 누르면 Studio 의 그 편이 열리고, 특화 에이전트면 붙이고 뗀다. MCP 서버는 앱이라 Apps 묶음에 선다(AgentAppsBar).
//   · Built in - 하네스가 처음부터 가진 도구. 누르는 것이 아니고, 권한 상한이 막은 것은 흐리다(까닭은 툴팁).
// 이 PC 의 모델로 도는 에이전트(`onLocal`, D768)는 붙인 도구만 함수로 받는다 - MCP 도구는 고를 수 없다. 도구를 부르지 못하는 모델(`chatOnly`)이면 붙이지 않고, 이미 붙은 것이 있으면
// 그 까닭을 말한다(그런 에이전트는 Chat 이 돌리지 않는다).
// 보일 것도 더할 것도 없는 묶음은 서지 않는다.
import { useState } from 'react'
import StudioError from '../../components/studio/StudioError.jsx'
import { Notice } from '../../components/ui/index.js'
import { useLiveStudioTools } from '../../lib/liveData.js'
import { AddItem, EquipmentGroup, EquipmentItem } from './Equipment.jsx'
import EquipPickerDialog from './EquipPickerDialog.jsx'
import { agentTools, builtinKit } from './equipment.js'
import { toolRows } from './toolChoices.js'
import { useEquip } from './useEquip.js'

export default function AgentTools({ agent, engineRow = null, inventory = null, active = true, editable = false, onLocal = false, chatOnly = false, onOpen = null, onChanged = null }) {
  const library = useLiveStudioTools(active)
  const equip = useEquip(agent.id, onChanged)
  const [picking, setPicking] = useState(false)
  const added = agentTools(agent, library.rows)
  const builtin = builtinKit(agent, { engineRow, harness: inventory?.harness })
  const choices = (library.rows || []).filter((tool) => !onLocal || tool.operation !== 'mcp')
  const adding = editable && !chatOnly
  return (
    <>
      {(adding || added.length > 0) && <EquipmentGroup title="Tools" onOpen={onOpen ? () => onOpen() : null} openTestId="agent-manage-tools" testId="agent-tools"
        note={(
          <>
            {chatOnly && added.length > 0 && <Notice tone="warn" surface="plain" title="This agent's model can't use tools" className="equip-note" testId="agent-tools-chat-only" />}
            <StudioError error={equip.error} className="equip-note" />
          </>
        )}>
        {added.map((item) => (
          <EquipmentItem key={item.key} item={item} title={item.title} busy={equip.busy} data-tool={item.id} onClick={onOpen ? () => onOpen(item.id) : null}
            onRemove={editable ? () => equip.change(item, false) : null} />
        ))}
        {adding && <AddItem label="Add tool" onClick={() => setPicking(true)} disabled={equip.busy} aria-haspopup="dialog" data-testid="agent-tools-add" />}
      </EquipmentGroup>}
      {builtin.length > 0 && (
        <EquipmentGroup title="Built in" testId="agent-tools-builtin">
          {builtin.map((item) => <EquipmentItem key={item.key} item={item} title={item.title} />)}
        </EquipmentGroup>
      )}
      {picking && (
        <EquipPickerDialog kind="tool" library={library} rows={toolRows(choices)} attached={new Set(added.map((item) => item.key))} onClose={() => setPicking(false)}
          onPick={(item) => { setPicking(false); equip.change(item, true) }} onMake={onOpen ? () => onOpen() : null} />
      )}
    </>
  )
}

// 새 모델을 권하는 두 자리 - Agent Hub 의 안내 한 줄과 그것이 여는 고르는 창, 그리고 에이전트 상세의 Model 칸에 서는 한 줄이다. 판정은 lib/agentModel.js 에 있다.
// 안내를 닫으면 그 에이전트와 모델의 짝을 기억해 같은 것을 다시 권하지 않는다. 상세의 줄은 옮길 때까지 남는다.
import { useMemo, useState } from 'react'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import { useAssistedCreateAvailable } from '../../components/CreateWithAgentDialog.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button, Modal, ModalActions, ModalHeader, Notice } from '../../components/ui/index.js'
import { newerModel, newerModelChange, newerModelLine, newerModels, newerModelsNotice, setAgentModel } from '../../lib/agentModel.js'
import { displayName, friendlyModelLabel } from '../../lib/format.js'
import { refreshRegistry } from '../../lib/liveData.js'
import { agentLabels } from '../../lib/nodeFamily.js'
import { useStoredString } from '../../lib/storage.js'
import { studioError } from '../../lib/studioError.js'
import { openAssistedCreateInChat } from '../chat/assistedCreateHandoff.js'
import { refreshEngineAgents } from '../engine-chat/engineStatus.js'
import { saveAgent } from './saveAgent.js'

const keyOf = ({ agent, to }) => `${agent.id}>${to}`

/** 고르는 창 - 모두 골라진 채로 열리고, 고른 에이전트의 모델만 바꾼다 */
function NewerModelsDialog({ rows, onUpdated, onClose }) {
  const [kept, setKept] = useState(() => new Set())        // 그대로 둘 에이전트
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const chosen = rows.filter(({ agent }) => !kept.has(agent.id))
  const labels = agentLabels(rows.map(({ agent }) => ({ id: agent.id, name: displayName(agent.name) || agent.id })))
  const choose = (id, on) => setKept((was) => { const next = new Set(was); if (on) next.delete(id); else next.add(id); return next })
  const update = async () => {
    setBusy(true); setProblem(null)
    let moved = 0
    let failed = null
    for (const { agent, entry, to } of chosen) {
      try {
        await saveAgent(agent.id, (doc) => setAgentModel(doc, entry, to, agent.effective_harness_mode))
        moved += 1
      } catch (error) { failed = error }
    }
    await Promise.all([refreshRegistry(true).catch(() => {}), refreshEngineAgents()])
    setBusy(false)
    if (moved) onUpdated(moved)
    if (failed) setProblem(studioError(failed, { doing: 'update an agent' }))
    else onClose()
  }
  const close = busy ? () => {} : onClose
  return (
    <Modal label="Newer models" onClose={close} size="md" padded className="flex max-h-[90vh] flex-col" boxTestId="newer-models-dialog">
      <ModalHeader title="Newer models" onClose={close} closeDisabled={busy} />
      <div className="settings-group min-h-0 overflow-y-auto">
        {rows.map((row) => (
          <label key={row.agent.id} className="settings-row cursor-pointer" data-testid="newer-model" data-agent={row.agent.id}>
            <AgentAvatar agent={row.agent} size={28} />
            <span className="settings-row-text">
              <span className="settings-row-title"><PrivateInline text={labels.get(row.agent.id).label} /></span>
              <span className="settings-row-desc">{newerModelChange(row)}</span>
            </span>
            <input type="checkbox" checked={!kept.has(row.agent.id)} disabled={busy} onChange={(event) => choose(row.agent.id, event.target.checked)} />
          </label>
        ))}
      </div>
      <StudioError error={problem} className="mt-3" />
      <ModalActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant="primary" size="lg" busy={busy} disabled={!chosen.length} onClick={update} data-testid="newer-models-update">Update</Button>
      </ModalActions>
    </Modal>
  )
}

/** Agent Hub 의 안내 한 줄. 권할 것이 없거나 사람이 이미 닫았으면 아무것도 없다 */
export default function NewerModelsNotice({ roster, models, onUpdated }) {
  const [closed, setClosed] = useStoredString('nabla.agentHub.newerModels', '')
  const [open, setOpen] = useState(false)
  const rows = useMemo(() => {
    const seen = new Set(closed.split(' '))
    return newerModels(roster, models).filter((row) => !seen.has(keyOf(row)))
  }, [roster, models, closed])
  if (!rows.length) return null
  const { title, tone } = newerModelsNotice(rows)
  return (
    <>
      <Notice tone={tone} title={title} testId="agent-hub-newer-models" onClose={() => setClosed([closed, ...rows.map(keyOf)].filter(Boolean).join(' '))}
        action={{ label: 'Review', onClick: () => setOpen(true), testId: 'agent-hub-newer-models-review' }} />
      {open && <NewerModelsDialog rows={rows} onUpdated={onUpdated} onClose={() => setOpen(false)} />}
    </>
  )
}

/** 에이전트 상세의 Model 칸에 서는 줄 - 바로 바꾸거나, 이 에이전트의 일로 두 모델을 견주는 시험을 Chat 에서 짓는다 */
export function NewerModelRow({ agent, entry, name, disabled, onUse, onRefused }) {
  const inChat = useAssistedCreateAvailable()
  const newer = newerModel(agent, entry)
  if (!newer) return null
  const test = async () => {
    const opened = await openAssistedCreateInChat('eval', '', {
      agentId: agent.id, agentName: name, from: friendlyModelLabel(entry, newer.from), to: friendlyModelLabel(entry, newer.to), model: newer.to,
    })
    onRefused(opened.ok ? '' : { line: opened.title })
  }
  return (
    <div className="settings-row" data-testid="agent-newer-model">
      <div className="settings-row-title">{newerModelLine(entry, newer)}</div>
      <div className="flex shrink-0 items-center gap-1">
        {inChat && <Button size="sm" onClick={test} disabled={disabled}>Test first</Button>}
        <Button variant="primary" size="sm" onClick={() => onUse(newer.to)} disabled={disabled}>
          {newer.left === null ? 'Use it' : `Use ${friendlyModelLabel(entry, newer.to)}`}
        </Button>
      </div>
    </div>
  )
}

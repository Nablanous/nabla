// 새 에이전트의 첫 걸음(D769) - 어느 하네스에서 돌릴지 고른다. 로고와 이름뿐이고, 이 PC 에 없는 하네스는 아래에 흐리게 모인다. 없는 것을 고르면 그 자리에서 깐다(HarnessInstall).
// DeepSeek 은 폼 대신 New agent 창이 짓는다(NewDeepSeekAgent, D880).
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import DetailFrame, { DETAIL_FACE, DetailPending, DetailStatus } from '../../components/DetailFrame.jsx'
import LogoTiles from '../../components/LogoTiles.jsx'
import { IconArrowLeft } from '../../components/icons.jsx'
import { IconButton } from '../../components/ui/index.js'
import { refreshRegistry } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import NewAgentDialog from '../agent-hub/NewAgentDialog.jsx'
import ConnectProviderWindow from '../agent-hub/connect/ConnectProviderWindow.jsx'
import InstallCard from '../agent-hub/connect/InstallCard.jsx'
import { readProvider } from '../agent-hub/connect/readProvider.jsx'
import { baseAgentChoices, readyBase } from '../agent-hub/engineAgent.js'
import { HarnessFace } from './AgentFormParts.jsx'

const Tiles = ({ harnesses, onPick }) => (
  <LogoTiles testId="harness-pick" onPick={onPick}
    items={harnesses.map((harness) => ({ id: harness.id, name: harness.name, logo: <HarnessFace id={harness.id} size={40} />, off: !harness.installed }))} />
)

/** 하네스를 바꾸러 온 폼의 글(`carry`) - 떠나면 잃으므로 묻는다 */
export const useCarried = (carry) => useDirtyGuard({ label: 'Studio · New agent', dirty: Boolean(carry && (carry.name || carry.description || carry.instructions)) })

export default function HarnessPicker({ harnesses, carry = null, onPick, onBack = null }) {
  useCarried(carry)
  const missing = harnesses.filter((harness) => !harness.installed)
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="harness-picker">
      {onBack && <div className="pane-header detail-bar"><IconButton label="Back to the list" icon={IconArrowLeft} size="md" onClick={onBack} /></div>}
      <div className="starters min-h-0 flex-1">
        <h2 className="text-lg font-medium text-ink">New agent</h2>
        <Tiles harnesses={harnesses.filter((harness) => harness.installed)} onPick={onPick} />
        {missing.length > 0 && (
          <section className="flex w-full flex-col items-center gap-2" aria-labelledby="harness-missing">
            <h3 id="harness-missing" className="text-xs font-medium text-mut">Not installed</h3>
            <Tiles harnesses={missing} onPick={onPick} />
          </section>
        )}
      </div>
    </div>
  )
}

/** 하네스를 까는 카드 - dsh 는 서버의 고정 표에 없어 터미널에 문장을 쳐 두고 Enter 는 사람이 누른다 */
export function HarnessSetup({ harness, onDone, onClose }) {
  const typed = harness.id === 'dsh' ? { command: harness.install_command, type: harness.install_command } : null
  return (
    <div className="harness-setup"><InstallCard harnessId={harness.id} name={harness.name} typed={typed} website={harness.docs_url} onDone={onDone} onClose={onClose} testId="harness-install-card" /></div>
  )
}

export function HarnessInstall({ harness, carry = null, onDone, onClose, onBack = null }) {
  useCarried(carry)
  return (
    <DetailFrame testId="harness-install" titleAs="h2" face={<HarnessFace id={harness.id} size={DETAIL_FACE} />} title={harness.name} outerTitle={harness.name}
      status={<DetailStatus tone="unknown" word="Not installed" />} onBack={onBack} backLabel="Back to the list">
      <HarnessSetup harness={harness} onDone={onDone} onClose={onClose} />
    </DetailFrame>
  )
}

/** 짓는 창으로 옮겨 가는 글 */
const wordsOf = (carry) => Object.fromEntries(['name', 'description', 'instructions'].filter((key) => carry?.[key]).map((key) => [key, carry[key]]))

/**
 * DeepSeek 을 고르면 서는 창(D880) - 새 에이전트는 다른 공급자의 것과 같은 New agent 창이 짓고 Chat 에서 돈다. 아직 잇지 않은 PC 에서는 잇는 창이 먼저다. 하네스의 옛 폼(DshAgentForm)은
 * 저장된 편을 고칠 때만 선다: 그 폼이 지은 편은 Chat 이 열지 않고(D769), 키로 쓴 만큼 치르는 값을 잴 길이 없어 팀과 루틴도 띄우지 않는다.
 * `carry` - 다른 하네스의 폼에 적던 글 · `onBack()` - 짓기 전에 닫았다(글은 남는다) · `onClose()` - 짓던 창을 닫았다 · `onCreated(id, 얼굴을 저장하지 못한 까닭)` · `children` - 창 뒤에 서는 화면
 */
export function NewDeepSeekAgent({ registry, carry, onBack, onClose, onCreated, children }) {
  const [step, setStep] = useState(null)              // { provider } 잇는 창 · { base } 짓는 창
  const [error, setError] = useState(null)
  const [statuses, setStatuses] = useState({})
  useCarried(step?.base ? null : carry)               // 짓는 창은 제 글을 스스로 지킨다

  const statusOf = async ({ id }) => {
    const status = await api.agentStatus(id).catch(() => null)
    setStatuses((now) => ({ ...now, [id]: status }))
    return status
  }
  const trying = async (open) => {
    setError(null)
    try { await open() } catch (err) { setError(studioError(err, { doing: 'open DeepSeek' })) }
  }
  const look = () => trying(async () => {
    const { agents } = await api.engine.agents()
    const bases = baseAgentChoices(registry.roster, agents)
    const deepSeek = bases.find((base) => base.harness_id === 'dsh')
    const ready = deepSeek && readyBase(await statusOf(deepSeek))
    // 여기까지 온 사람은 설치 명령을 아직 보지 않았다 - 창이 스스로 깔지 않고 보여 준 뒤 기다린다(D699 1)
    setStep(ready ? { base: deepSeek.id } : { provider: { ...await readProvider('dsh'), command: null } })
    bases.filter((base) => base !== deepSeek).forEach(statusOf)
  })
  useEffect(() => { look() }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  const connected = (agentId) => (agentId === null ? onBack() : trying(async () => { await refreshRegistry(true); setStep({ base: agentId }) }))

  if (error || !step) return <DetailPending label="Checking DeepSeek" error={error} onRetry={look} onBack={onBack} />
  // 방금 이은 것이 목록에 선 뒤에야 짓는 창을 연다 - 먼저 열면 다른 공급자가 골라진다
  const listed = registry.roster.some(({ id }) => id === step.base)
  return (
    <>
      {children}
      {listed && <NewAgentDialog roster={registry.roster} models={registry.models} statuses={statuses} initialBaseAgent={step.base} initialWords={wordsOf(carry)} onClose={onClose} onCreated={onCreated} />}
      {step.provider && <ConnectProviderWindow provider={step.provider} onDone={connected} />}
    </>
  )
}

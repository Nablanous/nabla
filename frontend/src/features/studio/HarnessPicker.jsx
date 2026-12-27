// 새 에이전트의 첫 걸음(D769) - 어느 하네스에서 돌릴지 고른다. 로고와 이름뿐이고, 이 PC 에 없는 하네스는 아래에 흐리게 모인다. 없는 것을 고르면 그 자리에서 깐다(HarnessInstall).
import DetailFrame, { DETAIL_FACE, DetailStatus } from '../../components/DetailFrame.jsx'
import LogoTiles from '../../components/LogoTiles.jsx'
import { IconArrowLeft } from '../../components/icons.jsx'
import { IconButton } from '../../components/ui/index.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import InstallCard from '../agent-hub/connect/InstallCard.jsx'
import { HarnessFace } from './AgentFormParts.jsx'

const Tiles = ({ harnesses, onPick }) => (
  <LogoTiles testId="harness-pick" onPick={onPick}
    items={harnesses.map((harness) => ({ id: harness.id, name: harness.name, logo: <HarnessFace id={harness.id} size={40} />, off: !harness.installed }))} />
)

/** 하네스를 바꾸러 온 폼의 글(`carry`) - 떠나면 잃으므로 묻는다 */
const useCarried = (carry) => useDirtyGuard({ label: 'Studio · New agent', dirty: Boolean(carry && (carry.name || carry.description || carry.instructions)) })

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

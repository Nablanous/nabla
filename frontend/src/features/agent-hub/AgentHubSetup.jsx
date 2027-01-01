// Agent Hub › Providers(D670 → D699 - 명세 3.3 → D708 → D760 → D769) - Agent Hub 의 전체 화면 보기 하나다(홈 머리의 `Providers` 단추가 열고 Back 이 홈으로 간다).
// Studio 와 같은 두 칸이다: 왼쪽에 이 PC 에 이어진 공급자(구독 · API 키 · 개인 에이전트 · 다른 공급자 · 로컬 모델)의 목록, 오른쪽에 고른 하나의 상세가 서고, 아직 잇지 않은 것은 `Add provider` 의
// 타일이다(ConnectSettings 가 짓고 ProviderPanes 가 그린다). 개인 에이전트는 MCP 꾸러미가 있는 판만이다. 왼쪽 아래의 Advanced 가 이 PC 에 설치된 도구 · 그 계정 · 사용량 카드의 다른 계정을 연다.
// 머리 오른쪽의 다시 찾기 단추가 이 PC 를 다시 훑는다. 언제 훑었는지는 그 툴팁이 말한다.
// 막힌 것(Git · Node.js · dsh 가 없다)이 있으면 머리 아래에 문제마다 띠 하나다 - 옛 Agents 머리 아래의 Setup 띠가 여기로 왔다. dsh 의 Install 은 띠 아래의 설치 카드다.
// 설계 어시스턴트의 켜기는 Del 의 상세로 옮겼다(D699 - 명세 3.7).
// 컴퓨터가 둘 이상이면(같은 계정의 Connect) 제목 옆에서 어느 컴퓨터의 것을 볼지 고른다(D883). 홈에서 고른 컴퓨터로 시작하고, 다른 컴퓨터면 그 컴퓨터의 목록(OtherComputer)이 서서 로그인을 여기서
// 끝낸다. 이 PC 의 화면은 숨긴 채 남는다 - 하던 로그인과 설치가 끊기지 않는다.
// D705 - 기본 공급자는 Agents 묶음에 서지 않고 여기서 관리한다. 상세의 `Agent page` 가 Agent Hub 캔버스에 그 상세를 연다(`onOpenAgent` · `onOpenEngine` · `onOpenPersonal`).
import { useContext, useEffect, useRef, useState } from 'react'
import { PaneShown, Shown } from '../../lib/paneShown.js'
import { useCatalog } from './connect/useCatalog.js'
import AgentCatalog from './connect/AgentCatalog.jsx'
import ConnectSettings from './connect/ConnectSettings.jsx'
import InstallCard from './connect/InstallCard.jsx'
import OtherComputer, { useOtherAccounts } from './connect/OtherComputer.jsx'
import UsageAccounts from './connect/UsageAccounts.jsx'
import Banner from '../../components/Banner.jsx'
import IconButton from '../../components/IconButton.jsx'
import HostSelector from '../../components/ui/HostSelector.jsx'
import { useConnectHosts } from '../../lib/connectHosts.js'
import { relTime } from '../../lib/format.js'
import { IconArrowLeft, IconRefresh } from '../../components/icons.jsx'
import { useFeature } from '../../lib/features.js'

/**
 * `problems` - lib/agentsCopy.js 의 `setupProblems`(막힌 것만) · `onRescan` · `rescanning` - 이 PC 를 다시 찾는다 · `onChanged()` - 설치 · 들이기 뒤 목록을 다시 읽는다 ·
 * `onImportHermes()` · `onOpenAgent(id)` · `onOpenEngine(instanceId)` · `onOpenPersonal(key)` · `onMakeAgent(모델)` - Agent Hub 의 창 · 보기를 연다 · `onOpenLabs(자리)` - Labs 화면(없는 판이면 null) · `initialPane` - 처음 고를 줄. 둘째 계정은 그 구독의 상세에서 들인다(ConnectSettings) ·
 * `computer` - 처음 볼 컴퓨터. 홈에서 고른 것은 `{ hostId }` 이고, Chat 이 다른 컴퓨터의 로그인을 청한 것은 `{ environmentId, agentId }` 다(그 대화가 도는 컴퓨터를 고르고 그 계정을 연다)
 */
export default function AgentHubSetup({ onBack = null, problems = [], onRescan = null, rescanning = false, onChanged = null, onRefreshSetup = null, onImportHermes = null,
  onOpenAgent = null, onOpenEngine = null, onOpenPersonal = null, onMakeAgent = null, onOpenLabs = null, initialPane = null, providerLogin = null, computer = null }) {
  // 개인 에이전트는 MCP 꾸러미의 몫이다 - 없는 설치(공개판, lib/features.js)에는 그 묶음이 없다
  const mcp = useFeature('mcp')
  const visible = useContext(PaneShown)
  const connect = useConnectHosts()
  const [otherId, setOtherId] = useState(computer?.hostId || null)   // 고른 다른 컴퓨터, null 이면 이 PC
  const other = connect.hosts.find((host) => host.id === otherId && !host.isSelf) || null
  const accounts = useOtherAccounts(other?.deviceId || null, visible)
  const taken = useRef(null)
  useEffect(() => {
    if (!computer?.environmentId || taken.current === computer || !connect.loaded) return
    taken.current = computer
    setOtherId(connect.hosts.find((host) => host.environmentId === computer.environmentId)?.id || null)
  }, [computer, connect.loaded, connect.hosts])
  const read = useCatalog(true, visible && !other)
  const catalogRead = rescanning ? { ...read, phase: 'checking' } : read
  const [statusPresent, setStatusPresent] = useState([])
  const [accountStatuses, setAccountStatuses] = useState(null)
  const refreshCatalog = (options) => read.load(true, options)
  const rescan = () => refreshCatalog({ beforeRead: onRescan })
  const scanBusy = rescanning || read.explicitPending
  const [dsh, setDsh] = useState(false)
  // 툴팁의 `Checked 3m ago` 는 화면이 보이는 동안 1분마다 다시 읽는다
  const [, tick] = useState(0)
  useEffect(() => {
    if (!visible) return undefined
    const timer = setInterval(() => tick((n) => n + 1), 60_000)
    return () => clearInterval(timer)
  }, [visible])
  const dshProblem = problems.find((p) => p.id === 'dsh' && p.install)
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="agent-hub-setup">
      <div className="pane-header">
        {onBack && <IconButton label="Back to Agent Hub" icon={IconArrowLeft} size="md" onClick={onBack} data-testid="agent-hub-setup-back" />}
        <h1 className="pane-title shrink-0" tabIndex={-1}>Providers</h1>
        <HostSelector heading="Computer" hideIfSingle compact className="min-w-0" testId="providers-computer" value={other?.id || connect.hosts.find((host) => host.isSelf)?.id || ''}
          onChange={(id, host) => setOtherId(host.isSelf ? null : id)} />
        {other ? (
          <div className="ml-auto flex shrink-0 items-center gap-1.5">
            <span className="text-xs text-dim">{accounts.reading ? 'Checking…' : ''}</span>
            <IconButton label={`Check ${other.label} again`} icon={IconRefresh} size="md" disabled={accounts.reading} aria-busy={accounts.reading || undefined} onClick={() => accounts.load()}
              data-testid="other-computer-refresh" />
          </div>
        ) : onRescan && (
          <div className="ml-auto flex shrink-0 items-center gap-1.5">
            <span className="text-xs text-dim" data-testid="setup-checked">{scanBusy ? 'Checking…' : ''}</span>
            <IconButton label="Rescan this computer" title={['Rescan this computer', !scanBusy && read.checkedAt && `Checked ${relTime(read.checkedAt)}`].filter(Boolean).join(' - ')} icon={IconRefresh} size="md"
              disabled={scanBusy} aria-busy={scanBusy || undefined} onClick={rescan} data-testid="setup-rescan" />
          </div>
        )}
      </div>
      {other && <OtherComputer key={other.id} host={other} read={accounts} asked={computer?.agentId && computer.environmentId === other.environmentId ? computer : null} />}
      <div className={other ? 'hidden' : 'contents'}><Shown when={!other}>
      {problems.length > 0 && (
        <div data-testid="setup-band">
          {problems.map((p) => (
            <Banner key={p.id} tone="warn" testId={`setup-${p.id}`}
              action={p.install ? { label: 'Install', onClick: () => setDsh(true), testId: 'setup-install-dsh' } : null}>
              {p.text}
              {p.link && <> <a href={p.link.href} target="_blank" rel="noreferrer" className="link-btn">{p.link.label} ↗</a></>}
            </Banner>
          ))}
        </div>
      )}
      {dsh && dshProblem && (
        <div className="provider-setup">
          <InstallCard name="dsh" typed={{ command: dshProblem.install, type: dshProblem.install }} onClose={() => setDsh(false)}
            onDone={() => { refreshCatalog({ source: 'install' }); onRefreshSetup?.() }} testId="setup-dsh-install" />
        </div>
      )}
      <ConnectSettings parts={mcp ? ['subscriptions', 'local', 'others', 'keys', 'bots'] : ['subscriptions', 'local', 'others', 'keys']} providerKeysOnly title={null}
        catalogRead={catalogRead} onStatusPresent={setStatusPresent} onAccountStatuses={setAccountStatuses}
        testId="agent-hub-connect" onImportHermes={onImportHermes} onCatalogChanged={onChanged}
        onOpenAgent={onOpenAgent} onOpenEngine={onOpenEngine} onOpenPersonal={onOpenPersonal} onMakeAgent={onMakeAgent} onOpenLabs={onOpenLabs} initialPane={initialPane} providerLogin={providerLogin}
        advanced={(
          <>
            <AgentCatalog providerLogin={providerLogin} catalogRead={catalogRead} statusPresent={statusPresent}
              accountStatuses={accountStatuses} onRefreshCatalog={refreshCatalog} />
            <UsageAccounts />
          </>
        )} />
      </Shown></div>
    </div>
  )
}

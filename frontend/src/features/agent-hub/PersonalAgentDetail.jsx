// 개인 에이전트의 상세(D634 · D813) - 일반 에이전트의 상세와 같은 틀(DetailFrame, D769)에 묶음 셋이다: 맡은 프로젝트(PersonalProjects) · 설정(PersonalSettings) · 최근에 한 일(PersonalRecent).
// 머리에는 얼굴 · 이름 · 상태 · 마지막으로 본 때와 앱 · 계정이 선다. 할 일이 있을 때만(철회 · 보고 꺼짐 · 등록 없음) 까닭 한 줄이 이름 아래에 선다.
// 이 PC 에 붙은 비서의 얼굴은 누르면 사진을 바꾼다(PersonalPicture, D873). 봇이 제 사진을 보낼 수 있는 앱이고 아직 사진이 없으면 봇에게 할 말 한 줄이 묶음의 맨 앞에 선다.
// 드물게 보는 것은 모두 ⋯ 다: 이름 · 앱 · 계정 이름표 · 연결 설정 · 연결의 사실(서비스 · 계정 · 돌리는 에이전트 · 연결 id · 붙는 주소) · 지우기. Chat · Test · Login 은 없다 - Nabla 가 이 에이전트를 실행하지 않는다.
// `Remove personal agent…` 는 확인 창을 거쳐 등록을 지우고 그 연결을 철회한다(`DELETE /api/personal-agents/{id}` - 받은 보고는 Inbox 에 남는다). 등록이 없는 연결(`connections add` 만 한 상태)은
// 그 연결만 철회한다(`POST /api/connections/{id}/revoke`). 철회한 연결 id 는 다시 쓰지 못한다. 고정 클라우드 서비스의 연결에는 Remove 가 없다(서버도 409 로 거절한다, PR #531 검토 P1).
// `Runs on` 은 그 에이전트를 돌리는 로스터 에이전트(`runtime_agent`, Jason 의 Hermes)다. 그 상세를 이 화면 대신 열지 않는 까닭: 그쪽 `⋯` 의 Remove 는 로스터 에이전트(Hermes 자체)를 지운다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import DetailFrame, { DETAIL_FACE, DetailStatus } from '../../components/DetailFrame.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import PrivateText, { PrivateInline } from '../../components/PrivateText.jsx'
import { IconInfo, IconPencil, IconPlug, IconTrash } from '../../components/icons.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { Button } from '../../components/ui/index.js'
import { agentOuterName } from '../../lib/agentCard.js'
import { sendsPictures } from '../../lib/botServices.js'
import { displayName, fmtClock, nameFromId } from '../../lib/format.js'
import { refreshPersonalAgents } from '../../lib/liveData.js'
import { FALLBACK_NAME, SERVICE_LABELS, personalCard } from '../../lib/personalAgent.js'
import RequestsFrom from '../marketplace/RequestsFrom.jsx'
import { useAppsAgents, useAppsById } from '../marketplace/useApps.js'
import CopyPathButton from '../workspace/CopyPathButton.jsx'
import { BoardRow } from './Equipment.jsx'
import PersonalChecks from './PersonalChecks.jsx'
import PersonalConnectionInfo from './PersonalConnectionInfo.jsx'
import PersonalIdentity from './PersonalIdentity.jsx'
import { PersonalFace } from './PersonalLogo.jsx'
import PersonalPicture from './PersonalPicture.jsx'
import PersonalProjects from './PersonalProjects.jsx'
import PersonalRecent from './PersonalRecent.jsx'
import PersonalSettings from './PersonalSettings.jsx'
import PersonalTools from './PersonalTools.jsx'
import { ConnectLogo, ConnectModal } from './connect/ConnectParts.jsx'
import HermesConnectCard from './connect/HermesConnectCard.jsx'
import { MCP_URL, appBehindName, contactWord, isCloudConnection, localMcpCommand, stateLine, stateWord } from './personalServices.js'
import { useSave } from './useSave.js'

/** 지우기의 확인 창 - `registered` 면 등록과 연결을, 아니면 연결만 지운다 */
function RemoveDialog({ name, connection, registered, onRemove, onClose }) {
  const { busy, error, save } = useSave()
  const close = () => { if (!busy) onClose() }
  return (
    <Modal onClose={close} label={`Remove ${agentOuterName(name, FALLBACK_NAME)}`} size="sm" padded portal boxTestId="personal-agent-remove-confirm">
      <ModalHeader title="Remove this personal agent?" onClose={close} />
      <p className="text-sm text-mut leading-relaxed">
        {registered
          ? <PrivateInline text={`${name} leaves Agent Hub and its connection ${connection} is revoked. Its reports stay in Inbox.`} />
          : `The connection ${connection} is revoked and leaves Agent Hub. Its ID can't be used again.`}
      </p>
      {error && <p role="alert" className="text-sm text-err mt-3"><PrivateInline text={error} /></p>}
      <ModalActions>
        <Button variant="secondary" onClick={close} disabled={!!busy}>Keep</Button>
        <Button variant="danger" size="lg" onClick={() => save('remove', 'remove this agent', onRemove)} disabled={!!busy} data-testid="personal-agent-remove-confirm-button">{busy ? 'Removing…' : 'Remove'}</Button>
      </ModalActions>
    </Modal>
  )
}

/**
 * entry - `personalEntries` 의 줄 하나(클라우드 서비스, 하네스 등록 에이전트, 또는 PC Home 원격 봇).
 * live - usePersonalConnections() 의 결과. roster - 로스터(돌리는 에이전트의 이름).
 * onRemoved - 지운 뒤(목록으로 돌아가 다시 읽는다). onOpenAgent(id) - `Runs on` 의 그 에이전트를 연다.
 * onOpenConnect - 클라우드 서비스의 연결 설정(PersonalConnect) 창을 연다.
 * appsRequest - Agents 가 이 상세에 건 ⌘K Apps 청 - 0 이 아닌 새 값이면(마운트 때도) 앱 요청의 자리로 간 뒤 onAppsHandled() 로 거둔다(AgentDetail 과 같다).
 */
export default function PersonalAgentDetail({ entry, live = null, roster = [], appsRequest = 0, onAppsHandled = null, active = true, onBack = null, onRemoved = null, onOpenAgent = null, onOpenConnect = null }) {
  const { row, service, pcCaller = null, bot = null } = entry                 // bot - 그 연결을 나눠 쓰는 봇 하나(D775). 허락은 연결의 것이라 봇들이 함께 쓴다
  const { lamp, state } = entry.card
  const connId = pcCaller?.id || row?.connection || service?.connection || entry.key
  const card = row ? personalCard(row) : null
  const name = card?.name || bot?.name || pcCaller?.name || entry.card?.name || service?.name || connId
  const connection = pcCaller ? null : live?.connections?.[connId] || null
  const isCloud = Boolean(pcCaller || service || isCloudConnection(connId) || connection?.tenant)
  const isHermes = !service && !pcCaller && (row?.service === 'hermes' || connection?.service === 'hermes')
  const serviceId = pcCaller?.service || row?.service || connection?.service || service?.id || 'other'
  const remote = live?.remote
  const access = !pcCaller && isCloud && connection?.tenant && remote?.configured === true && Array.isArray(remote.oauth_connections) && remote.oauth_connections.includes(connId)
    ? remote.access?.[connId] : null
  const [open, setOpen] = useState('')           // 열린 창 - identity · info · tools · hermes · remove
  const close = () => setOpen('')
  const { error: forgetError, save: forget } = useSave()

  const appsRef = useRef(null)
  const seenApps = useRef(0)
  useEffect(() => {
    if (!appsRequest || appsRequest === seenApps.current) return
    seenApps.current = appsRequest
    if (appsRef.current?.firstChild) appsRef.current.scrollIntoView({ block: 'start' })
    onAppsHandled?.()
  }, [appsRequest])  // eslint-disable-line react-hooks/exhaustive-deps
  const byApp = useAppsById()
  const agents = useAppsAgents(true)

  const reread = () => Promise.all([live?.refresh?.(), refreshPersonalAgents()])
  const remove = async () => {
    // 등록이 있으면 서버가 연결도 철회한다. 등록이 없는 연결은 지울 문서가 없어 그 연결만 철회한다
    if (card.registered) await api.removePersonalAgent(row.id)
    else await api.revokeConnection(row.connection)
    close()
    onRemoved?.()
  }

  const setUp = service ? onOpenConnect : isHermes ? () => setOpen('hermes') : null
  const connected = pcCaller || (connection && !connection.revoked_at)
  const last = [
    connected && { id: 'identity', testId: 'personal-identity-edit', icon: IconPencil, label: bot ? 'Edit account…' : 'Edit name and account…', onSelect: () => setOpen('identity') },
    setUp && lamp.on && { id: 'setup', testId: 'personal-agent-setup', icon: IconPlug, label: 'Connection setup…', onSelect: setUp },
    { id: 'info', testId: 'personal-agent-info', icon: IconInfo, label: 'Connection details…', onSelect: () => setOpen('info') },
  ].filter(Boolean)
  const gone = bot && onRemoved
    ? { id: 'forget-bot', testId: 'personal-agent-forget-bot', icon: IconTrash, label: 'Remove from Agent Hub', title: 'The bot appears again when it next says its name. Its access does not change',
      onSelect: () => forget('forget', 'remove this bot', async () => { await api.connect.updatePcHomeCaller(pcCaller.id, { forget_bot: bot.id }); onRemoved() }) }
    : row && !isCloudConnection(connId) && onRemoved
      ? { id: 'remove', testId: 'personal-agent-remove', icon: IconTrash, label: 'Remove personal agent…', danger: true, onSelect: () => setOpen('remove') } : null

  const lastContactAt = entry.card.lastContactAt
  const contactText = contactWord(lastContactAt)
  const app = appBehindName(entry)
  const account = pcCaller?.account_label || connection?.account_label || ''
  const email = pcCaller?.account_email || connection?.account_email || ''
  const line = forgetError || (pcCaller ? null : stateLine(state))
  const runtime = card?.runtimeAgent ? (roster || []).find((agent) => agent.id === card.runtimeAgent) || null : null
  const who = name === FALLBACK_NAME ? nameFromId(connId) : name
  const own = pcCaller && (bot || pcCaller)
  const ask = own && sendsPictures(serviceId) && !own.has_own_picture && !own.has_picture_override ? `Send your ${bot ? '' : 'name and '}profile picture to Nabla` : ''

  return (
    <>
      <DetailFrame testId="personal-agent-detail" data-personal-agent={connId} headerTestId="agent-detail-header" onBack={onBack} backTestId="personal-agent-back"
        face={pcCaller ? <PersonalPicture entry={entry} size={DETAIL_FACE} onSaved={live?.refresh} /> : <PersonalFace entry={entry} size={DETAIL_FACE} />} title={<PrivateInline text={name} />} outerTitle={agentOuterName(name, FALLBACK_NAME)}
        blurb={line && <span role="status" data-testid="personal-agent-status-line"><PrivateInline text={line} /></span>}
        status={(
          <>
            <DetailStatus tone={lamp.tone} word={stateWord(entry)} data-testid="personal-agent-detail-status" data-state={state} data-on={lamp.on ? 'true' : 'false'} />
            {(lastContactAt || lamp.tone === 'warn') && (
              <span title={lastContactAt ? fmtClock(lastContactAt) : undefined} data-testid="personal-agent-contact">{contactText}</span>
            )}
            {app && <span>{app}</span>}
            {account && <span className="min-w-0 wrap-anywhere" data-testid="personal-agent-account-label"><PrivateInline text={account} /></span>}
            {email && (
              <span className="inline-flex min-w-0 flex-wrap items-center gap-x-2">
                Nabla account
                <PrivateText value={email} wrap />
              </span>
            )}
          </>
        )}
        actions={(
          <>
            {setUp && !lamp.on && <Button variant="primary" className="shrink-0" onClick={setUp} data-testid={isHermes ? 'personal-agent-hermes-connect' : 'personal-agent-connect'}>Connect</Button>}
            <MoreButton items={gone ? [...last, { type: 'sep' }, gone] : last} label="More actions for this agent" testId="agent-detail-more" />
          </>
        )}>
        <PersonalChecks entry={entry} live={live} serviceId={serviceId} />
        {ask && (
          <div className="settings-group" data-testid="personal-picture-ask">
            <BoardRow title="Picture">
              <div className="equip-line"><span className="min-w-0 flex-1 truncate text-mut">{`Say “${ask}”`}</span><CopyPathButton path={ask} label="Copy" idleTitle="Copy" /></div>
            </BoardRow>
          </div>
        )}
        <PersonalProjects entry={entry} connections={live?.connections} active={active} />
        <PersonalSettings name={who} connection={connection} pcCaller={pcCaller} home={live?.pcHomeLocal || null} limits={pcCaller ? pcCaller.limits : live?.limits?.[connId]}
          isCloud={isCloud} access={access} onChanged={reread} onTools={() => setOpen('tools')} />
        <div ref={appsRef} className="empty:hidden" data-testid="personal-agent-apps-view">
          <RequestsFrom from={{ kind: 'connection', id: connId }} byApp={byApp} agentRows={agents.rows} active={active} quiet board testId="personal-agent-apps-requests" />
        </div>
        <PersonalRecent id={connId} reportsAs={row?.id} pcCaller={pcCaller} bot={bot} roster={roster} active={active} />
      </DetailFrame>

      {open === 'identity' && (
        <PersonalIdentity name={name === FALLBACK_NAME ? '' : name} service={serviceId} label={account} caller={pcCaller?.id || null} connection={pcCaller ? null : connId} bot={Boolean(bot)} onSaved={reread} onClose={close} />
      )}
      {open === 'info' && (
        <PersonalConnectionInfo id={connId} service={card?.kind || SERVICE_LABELS[serviceId] || service?.name || 'Personal agent'} account={account} email={email}
          runsOn={card?.runtimeAgent && (runtime && onOpenAgent
            ? <button type="button" className="link-btn" onClick={() => onOpenAgent(runtime.id)} data-testid="personal-agent-runtime">{displayName(runtime.name) || runtime.id}</button>
            : <span data-testid="personal-agent-runtime">{card.runtimeAgent}</span>)}
          sharedWith={bot ? pcCaller.bots.filter((other) => other.id !== bot.id).map((other) => other.name) : []}
          url={isCloud ? MCP_URL : ''} command={isCloud ? '' : localMcpCommand(connId)}
          roots={(pcCaller ? live?.pcHomeLocal?.workspace_roots : connection?.allow?.workspace_roots) || []} home={Boolean(pcCaller)} onChanged={reread} onClose={close}>
          {connection?.kind === 'personal' && <PersonalTools facts name={who} connection={connection} all={Object.values(live?.connections || {})}
            isCloud={isCloud} access={access} onChanged={reread} />}
        </PersonalConnectionInfo>
      )}
      {open === 'tools' && connection && (
        <PersonalTools name={who} connection={connection} all={Object.values(live?.connections || {})} isCloud={isCloud} access={access} onChanged={reread} onClose={close} />
      )}
      {open === 'remove' && row && <RemoveDialog name={name} connection={row.connection} registered={card.registered} onRemove={remove} onClose={close} />}
      {open === 'hermes' && (
        <ConnectModal testId="personal-hermes-connect-modal" logo={<ConnectLogo harness="hermes" />} title="Hermes" onClose={close}>
          <HermesConnectCard inline={false} onConnected={reread} onDisconnected={() => { close(); onRemoved?.() }} onClose={close} />
        </ConnectModal>
      )}
    </>
  )
}

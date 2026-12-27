// Studio › Apps › Custom MCP 의 상세(D769) - 서버 하나가 무엇을 주고 누가 쓰는가, 그리고 어떻게 닿는가. 틀은 에이전트 상세와 같고, 아는 앱의 서버는 그 앱의 아이콘으로 선다.
// 가진 툴은 서버를 한 번 띄워야 알 수 있어서 사람이 부를 때 읽는다(갓 등록한 서버는 저절로 읽어 되는지 바로 보인다). 비밀 값은 이 PC 의 키링에만 있고 화면에는 이름과 저장 여부만 선다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import DetailFrame, { DetailStatus } from '../../components/DetailFrame.jsx'
import Switch from '../../components/Switch.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { serverFace } from './serverFace.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import { IconPencil, IconRefresh, IconTrash } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import { spokenName } from '../../lib/format.js'
import { studioError } from '../../lib/studioError.js'
import { BoardRow, EquipmentItem, MoreItem } from '../agent-hub/Equipment.jsx'
import { serverBlock } from '../agent-hub/toolChoices.js'
import AgentHolders from './AgentHolders.jsx'
import Fact from './Fact.jsx'
import SecretKey from './SecretKey.jsx'
import { commandLine, serverBody, serverName, serverNotes, serverState } from './library.js'

const SHOWN = 11

/** 이 서버가 가진 툴 - `{ tools } | { error }`. 한 번 읽은 답은 창이 열려 있는 동안 남는다(설정이 바뀌면 다시 읽는다) */
const answers = new Map()
const keyOf = (server) => JSON.stringify(serverBody(server))

function Offers({ server, auto }) {
  const key = keyOf(server)
  const [answer, setAnswer] = useState(() => answers.get(key) || null)
  const [busy, setBusy] = useState(false)
  const [all, setAll] = useState(false)
  const read = async () => {
    setBusy(true); setAnswer(null)
    const next = await api.probeMcpServer(serverBody(server)).then(
      (res) => (res.ok ? { tools: res.tools } : { error: { line: "Couldn't start it", detail: res.error } }),
      (err) => ({ error: studioError(err, { doing: 'start it' }) }))
    if (next.tools) answers.set(key, next)
    setAnswer(next); setBusy(false)
  }
  const asked = useRef(false)
  useEffect(() => { if (auto && !asked.current && !answers.has(key)) { asked.current = true; read() } }, [auto, key])  // eslint-disable-line react-hooks/exhaustive-deps
  const tools = answer?.tools || []
  const shown = all || tools.length <= SHOWN + 1 ? tools : tools.slice(0, SHOWN)
  return (
    <BoardRow title="Tools" testId="server-tools">
      {busy && <ActivityIndicator label="Starting the server" className="text-sm text-dim" live />}
      {answer?.error && <StudioError error={answer.error} onRetry={read} />}
      {answer?.tools && !tools.length && <p className="text-sm text-dim">It offers no tools</p>}
      {!answer && !busy && (
        <Button icon={IconRefresh} onClick={read} disabled={server.enabled === false} title={server.enabled === false ? 'Turn it on first' : 'Starts the server and lists what it offers'}
          className="-ml-2" data-testid="server-check">Show tools</Button>
      )}
      {tools.length > 0 && (
        <div className="equip-list">
          {shown.map((tool) => (
            <EquipmentItem key={tool.name} title={`${tool.name}${tool.description ? ` - ${tool.description}` : ''}`}
              item={{ key: `offer:${tool.name}`, id: tool.name, name: spokenName(tool.name), icon: 'tool' }} />
          ))}
          {shown.length < tools.length && <MoreItem count={tools.length - shown.length} onClick={() => setAll(true)} />}
        </div>
      )}
    </BoardRow>
  )
}

/** `fresh` - 갓 등록한 서버라 가진 툴을 바로 읽어 본다 */
export default function ServerPage({ server, roster, fresh = false, onEquip, onToggle, onKeySaved, onEdit, onDelete, onOpenAgent, onOpenAgents, onBack }) {
  const { name, ...face } = serverFace(server.id, serverName(server))
  const state = serverState(server)
  const on = server.enabled !== false
  const mine = server.source === 'user'
  const holders = roster.filter((agent) => (agent.harness?.mcp || []).includes(server.id)).map((agent) => agent.id)
  const variables = Object.entries(server.env || {})
  return (
    <DetailFrame testId="studio-server" data-server={server.id} titleAs="h2" title={name} outerTitle={name} blurb={serverNotes(server)} onBack={onBack} backLabel="Back to the list"
      {...face} off={!on}
      status={<DetailStatus tone={state.tone === 'off' ? 'unknown' : state.tone} word={state.word} title={state.why || undefined} data-testid="server-state" data-state={state.tone} />}
      actions={mine && (
        <>
          <Switch checked={on} onChange={onToggle} aria-label={`${on ? 'Turn off' : 'Turn on'} ${name}`} title={on ? 'Turn off' : 'Turn on'} testId="server-toggle" />
          <Button icon={IconPencil} onClick={onEdit} data-testid="server-edit">Edit</Button>
          <MoreButton items={[{ id: 'delete', label: 'Delete', icon: IconTrash, danger: true, testId: 'server-delete', onSelect: onDelete }]} label="More server actions" testId="server-more" />
        </>
      )}>
      <div className="settings-group">
        <Offers key={keyOf(server)} server={server} auto={fresh} />
        <AgentHolders roster={roster} holders={holders} block={serverBlock(server) || ''} onChange={onEquip} onOpenAgent={onOpenAgent} onOpenAgents={onOpenAgents} />
        {(server.secrets || []).length > 0 && (
          <BoardRow title="Keys" text testId="server-keys">{server.secrets.map((secret) => <SecretKey key={secret.env} secret={secret} onSaved={onKeySaved} />)}</BoardRow>
        )}
        <BoardRow title="Connection" text testId="server-connection">
          <dl className="flex flex-col gap-2">
            {server.transport === 'http' ? <Fact name="Address"><PrivateInline text={server.url || ''} /></Fact> : <Fact name="Command"><PrivateInline text={commandLine(server)} /></Fact>}
            {server.cwd && <Fact name="Folder"><PrivateInline text={server.cwd} /></Fact>}
            {variables.map(([key, value]) => <Fact key={key} name={key}><PrivateInline text={value} /></Fact>)}
          </dl>
        </BoardRow>
      </div>
    </DetailFrame>
  )
}

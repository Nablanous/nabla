// 에이전트 상세 장착판의 Apps 묶음 - 이 에이전트가 닿는 바깥 앱이 앱 아이콘과 이름의 타일로 선다. 앱에서 이은 것이 먼저이고 MCP 서버가 뒤를 잇는다(D769 - MCP 서버도 앱이다):
//   · 앱에서 이은 것 - 누르면 앱 창(AgentApps)이 열린다
//   · Nabla 에 등록한 MCP 서버 - 누르면 Studio 의 그 서버가 열리고, 특화 에이전트면 붙이고 뗀다(Studio 의 폼이 지은 편은 그 폼에서 붙인 것이 서고, 붙이고 떼는 곳도 그 폼이다)
//   · 그 CLI 가 제 설정에서 읽는 MCP 서버 - 특화 에이전트와, 실행에 사람의 서버가 안 가는 에이전트(`inventory.isolated`)에게는 서지 않는다
// 아는 앱의 서버는 그 앱의 아이콘으로, 사람이 직접 더한 서버(Custom MCP)는 플러그 그림으로 선다(`resolver.serverApp`).
// 읽기가 실패해 보일 앱이 없으면 빨간 한 줄과 `Try again`, 앞서 읽은 앱이 있으면 타일을 남긴 채 `May be out of date` 와 `Retry` 가 선다.
// 격리 실행이 싣지 않는 자기 설정 앱이 있으면 묶음 아래의 한 줄이 어느 앱인지 말한다(전부면 `Not in isolated runs`). 서버의 이름 · 대상(명령 · 경로 · 주소)에는 메일이 들 수 있어 바깥 글로 거른다(D703).
import { forwardRef, useImperativeHandle, useRef, useState } from 'react'
import StudioError from '../../components/studio/StudioError.jsx'
import { IconApps, IconPlug } from '../../components/icons.jsx'
import { ErrorState, Notice } from '../../components/ui/index.js'
import { resolver } from '../../lib/agentLogos.js'
import { useLiveMcpServers, useLiveStudioTools } from '../../lib/liveData.js'
import { outerLabel } from '../../lib/privateText.js'
import { useContextMenu } from '../../lib/useContextMenu.js'
import AgentApps from '../marketplace/AgentApps.jsx'
import { isCustomApp } from '../marketplace/AppLogo.jsx'
import { notSupported } from '../marketplace/nativeView.js'
import { useAgentApps } from '../marketplace/useAgentApps.js'
import { refreshAgents, refreshCatalog, refreshDirectory, unread, useAppsAgents, useAppsCatalog, useAppsDirectory } from '../marketplace/useApps.js'
import { useNativeApps } from '../marketplace/useNativeApps.js'
import { AddTile, EquipmentGroup, EquipmentTile } from './Equipment.jsx'
import EquipPickerDialog from './EquipPickerDialog.jsx'
import { agentServers, serverItem } from './equipment.js'
import { serverRows } from './toolChoices.js'
import { useEquip } from './useEquip.js'

const PROBLEM = { needs_sign_in: { tone: 'warn', word: 'Sign-in needed' }, failed: { tone: 'err', word: "Can't connect" } }
const STRIPPED = { hint: 'not in isolated runs' }
const TEAMS_ONLY = { word: 'Teams only', hint: 'runs in teams only' }
const NATIVE_ADDED = new Set(['added', 'plugin', 'elsewhere'])
const CLI_PROBLEM = { failed: PROBLEM.failed, needs_auth: PROBLEM.needs_sign_in }

/** 격리 실행이 싣지 않는 앱의 한 줄 - 전부면 이름을 대지 않는다 */
const strippedLine = (rows) => {
  const out = rows.filter((app) => app.stripped).map((app) => app.name)
  if (!out.length) return ''
  if (out.length === rows.length) return 'Not in isolated runs'
  return `Isolated runs leave out ${out.slice(0, 3).join(', ')}${out.length > 3 ? ` +${out.length - 3}` : ''}`
}

/** 실패한 읽기마다 다시 읽는 함수 - 앞서 읽은 앱이 남아 있어도 실패는 실패다 */
const failedReads = (agents, catalog, directory, native, apps) => [
  agents.error && !agents.missing && (() => refreshAgents(true)),
  catalog.error && !catalog.missing && (() => refreshCatalog(true)),
  directory.error && !directory.missing && (() => refreshDirectory(true)),
  (native.error || (native.view?.supported && native.view.error)) && native.refresh,
  apps.error && apps.retry,
].filter(Boolean)

/** 앱이 닿지 않는 에이전트인가. 읽기가 실패한 동안은 아니라고 본다 - 숨기면 그 오류와 Retry 도 같이 숨는다 */
function appsOutOfReach(found, agents, native) {
  if (agents.missing) return true
  if (!agents.loaded || !native.loaded || unread(agents) || (native.error && !native.view)) return false
  return (!found && !native.view?.supported) || notSupported(native.view, found)
}

/** 그 CLI 가 제 설정에서 읽는 MCP 서버 - 꺼 둔 것은 닿지 않으므로 싣지 않는다 */
const cliServers = (inventory) => (inventory?.supported && Array.isArray(inventory.mcp?.items) ? inventory.mcp.items : [])
  .filter((server) => server.status !== 'disabled')
  .map((server) => {
    const name = outerLabel(server.name, 'MCP server')
    return { ...serverItem(`cli:${server.name}`, server.name, name, resolver.serverApp, outerLabel(server.target || server.transport || '', '') || undefined), problem: CLI_PROBLEM[server.status] }
  })

function AgentAppsBar({ agent, active = true, appsOn = true, engineRow = null, inventory = null, editable = false, onManage = null, onOpenServer = null, onChanged = null }, ref) {
  const reads = active && appsOn
  const agents = useAppsAgents(reads)
  const catalog = useAppsCatalog(reads)
  const directory = useAppsDirectory(reads)
  const native = useNativeApps(agent.id, reads)
  const found = agents.rows.find((a) => a.id === agent.id) || null
  const apps = useAgentApps(agent.id, { active: reads, agent: found, native, catalogFailed: unread(catalog) })
  const tools = useLiveStudioTools(reads)
  const library = useLiveMcpServers(reads)
  const equip = useEquip(agent.id, onChanged)
  const menu = useContextMenu()
  const [open, setOpen] = useState(false)
  const [picking, setPicking] = useState(false)
  const addRef = useRef(null)
  const show = () => setOpen(true)
  useImperativeHandle(ref, () => ({
    open() { addRef.current?.querySelector('button')?.focus(); show() },       // 창을 닫으면 초점이 `Add` 로 돌아온다
  }), [])
  if (!appsOn) return null

  const failed = failedReads(agents, catalog, directory, native, apps)
  const unreadable = failed.length > 0 && !(apps.rows?.length > 0)
  const outdated = failed.length > 0 && !unreadable
  const strips = !!native.view?.supported && native.view.isolation === 'strips'
  const isStripped = (id, state) => strips && state === 'connected'
    && NATIVE_ADDED.has(native.view.apps.get(id)?.state)
    && !found?.connections.some((c) => c.app === id && c.enabled && c.state === 'connected')
  const rows = unreadable ? [] : (apps.rows || []).map((app) => ({ ...app, stripped: isStripped(app.id, app.state) }))
  const leftOut = strippedLine(rows)
  const servers = agentServers(agent, { engineRow, tools: tools.rows, servers: library.rows, attached: inventory?.attached, serverApp: resolver.serverApp })
  const own = engineRow !== null || agent.agent_class === 'custom' || inventory?.isolated ? [] : cliServers(inventory)
  const inChat = new Set(engineRow?.mcpServers || [])
  const retry = () => failed.forEach((read) => read())
  const reach = !appsOutOfReach(found, agents, native)
  const ways = [
    reach && { id: 'apps', label: 'Browse apps', icon: IconApps, testId: 'agent-apps-browse', onSelect: show },
    editable && { id: 'mcp', label: 'Custom MCP', icon: IconPlug, testId: 'agent-apps-mcp', onSelect: () => setPicking(true) },
  ].filter(Boolean)
  const add = ways.length === 1 ? { onClick: ways[0].onSelect, 'aria-haspopup': 'dialog' } : menu.buttonProps(ways, 'add', { align: 'start' })
  const note = !reach ? null : unreadable
    ? <ErrorState short title="Couldn't load apps" onRetry={retry} className="equip-note" testId="agent-apps-unread" />
    : outdated
      ? <Notice tone="warn" surface="plain" title="May be out of date" action={{ label: 'Retry', onClick: retry }} className="equip-note" testId="agent-apps-outdated" />
      : leftOut && <p className="equip-note text-xs text-mut" data-testid="agent-apps-stripped">{leftOut}</p>
  return (
    <>
      {(ways.length > 0 || servers.length > 0 || own.length > 0) && <EquipmentGroup faces title="Apps" onOpen={onManage} openTestId="agent-manage-apps" testId="agent-apps-bar"
        note={<>{note}<StudioError error={equip.error} className="equip-note" /></>}>
        {reach && rows.map(({ id, name, state, stripped }) => (
          <EquipmentTile key={id} item={{ key: `app:${id}`, app: isCustomApp(id) ? null : id, name }} problem={PROBLEM[state] || (stripped ? STRIPPED : null)} onClick={show} aria-haspopup="dialog" data-app={id} />
        ))}
        {servers.map((item) => {
          // Chat 은 비밀 없는 로컬 서버만 싣는다 - 나머지는 팀 실행에서만 돈다
          const problem = engineRow !== null && !inChat.has(item.id) ? TEAMS_ONLY : null
          return (
            <EquipmentTile key={item.key} item={item} title={problem ? '' : item.title} problem={problem} busy={equip.busy} data-server={item.id}
              onClick={onOpenServer ? () => onOpenServer(item.id) : null} onRemove={editable ? () => equip.change(item, false) : null} />
          )
        })}
        {own.map((item) => <EquipmentTile key={item.key} item={item} title={item.problem ? '' : item.title} problem={item.problem} data-cli-server={item.id} />)}
        {ways.length > 0 && <span ref={addRef} className="contents"><AddTile label="Add app" disabled={equip.busy} {...add} data-testid="agent-apps-toggle" /></span>}
      </EquipmentGroup>}
      {menu.element}
      {open && active && <AgentApps agent={agent} native={native} apps={apps} onClose={() => setOpen(false)} />}
      {picking && (
        <EquipPickerDialog kind="mcp" library={library} rows={serverRows(library.rows || [], tools.rows || [])} attached={new Set(servers.map((item) => item.key))} onClose={() => setPicking(false)}
          onPick={(item) => { setPicking(false); equip.change(item, true) }} onMake={onOpenServer ? () => onOpenServer(null) : null} />
      )}
    </>
  )
}

export default forwardRef(AgentAppsBar)

// 에이전트의 앱 창 - 에이전트 상세의 Apps 줄(AgentAppsBar)이 연다. 이 에이전트의 앱이 목록으로 서고 넣기 · 로그인 · 빼기를 여기서 한다(몸통은 AgentAppList).
//   · `Add` 는 Connect Apps 창(lib/openConnectApps.js)을 연다. 접근 범위를 골라 넣는 자리는 ⋯ 의 `All apps` 가 이 창에 펼치는 목록이다(D727 이 에이전트 상세에 남긴 일).
//   · 닿지 않는 에이전트는 이유 한 줄과 그 에이전트가 **낸** 요청 목록(RequestsFrom)이 먼저 서고 줄에 `Connect` 가 없다. 이미 더해진 앱은 끄고 지울 수 있다.
//   · 자기 설정의 길(useNativeApps)이 있는 에이전트는 다리가 닿지 않는 동안 다리의 까닭 줄과 Custom MCP(다리의 것)를 걷는다 - 그 에이전트도 앱을 쓰는데 "닿지 않는다" 로 읽히지 않게.
import { useMemo, useRef, useState } from 'react'
import SearchField from '../../components/SearchField.jsx'
import { IconApps, IconPlus, IconSearch } from '../../components/icons.jsx'
import { Button, EmptyState, ErrorState, Modal, ModalHeader } from '../../components/ui/index.js'
import { openConnectApps } from '../../lib/openConnectApps.js'
import { ToolRowsSkeleton } from '../agent-hub/ToolGroup.jsx'
import AgentAppList from './AgentAppList.jsx'
import { agentAppSections, agentRow, appsFailure, indexById, reasonOf } from './catalogView.js'
import CustomMcpForm from './CustomMcpForm.jsx'
import { rowKind } from './nativeView.js'
import RequestsFrom from './RequestsFrom.jsx'
import { refreshAgents, refreshCatalog, refreshDirectory, unread, useAppsAgents, useAppsCatalog, useAppsDirectory } from './useApps.js'
import { useFocusHandoff } from './useFocusHandoff.js'

const Unread = (props) => <ErrorState short className="px-4 py-3" {...props} />

/** `native` - 부르는 쪽이 연 `useNativeApps(agent.id)` 의 답. `apps` - `useAgentApps` 의 답 */
export default function AgentApps({ agent, native, apps, onClose }) {
  const agents = useAppsAgents()
  const catalog = useAppsCatalog()
  const directory = useAppsDirectory()
  const [browsing, setBrowsing] = useState(false)
  const [query, setQuery] = useState('')
  const [custom, setCustom] = useState(false)
  const [running, setRunning] = useState(false)
  const [tools, setTools] = useState(null)
  const bodyRef = useRef(null)
  const searchRef = useRef(null)
  // 누른 단추가 사라지는 전환(줄째 사라지는 Remove 따위)에서 초점이 창 밖으로 떨어지지 않게 한다
  const handoff = useFocusHandoff({ fallback: () => bodyRef.current?.closest('[role="dialog"]') })
  const nv = native.view
  const supported = !!nv && nv.supported
  const found = agents.rows.find((a) => a.id === agent.id) || null
  const reachable = !!found && found.reachable
  // 카탈로그 밖의 앱은 에이전트의 자기 설정(D727)이나 읽기만 하는 다리(D861)로 들어간다 - 두 길이 다 없으면 세우지 않는다
  const offered = useMemo(() => [...catalog.rows, ...directory.rows.filter((app) => (reachable && app.available) || rowKind({ id: app.id, app }, nv) === 'native')], [catalog.rows, directory.rows, nv, reachable])
  const byId = useMemo(() => indexById(offered), [offered])
  // 다리 기록이 모르는 에이전트도 자기 설정의 앱은 있다 - 빈 다리 기록으로 같은 목록을 그린다
  const view = useMemo(() => found || (supported ? agentRow({ agent_id: agent.id, name: agent.name }) : null), [found, supported, agent.id, agent.name])
  const blocked = !!view && !view.reachable
  const failedRead = [catalog, directory].find(unread)
  const searchable = browsing && !!view && offered.length > 0
  const searching = searchable ? query : ''
  // 검색은 줄을 숨기기만 한다(`shown`) - 구역 · 줄의 수는 검색어와 상관없다
  const sections = useMemo(() => (view ? agentAppSections(offered, view, { query: searching }) : []), [offered, view, searching])

  const browse = () => {
    setBrowsing(true)
    handoff.after(() => searchRef.current)
  }
  const add = () => {
    if (openConnectApps({ agentId: agent.id })) onClose()
    else browse()
  }
  const clearSearch = () => { setQuery(''); handoff.after(() => searchRef.current) }

  let body
  if (agents.error && !agents.rows.length) {
    body = <Unread {...appsFailure(agents.error, "load this agent's apps")} onRetry={() => refreshAgents(true)} testId="agent-apps-error" />
  } else if (!view && native.error) {
    body = <Unread {...appsFailure(native.error, "load this agent's apps")} onRetry={native.refresh} testId="agent-apps-native-error" />
  } else if (!agents.loaded || !native.loaded || !catalog.loaded || !directory.loaded) {
    body = <ToolRowsSkeleton rows={4} label="Loading apps" testId="agent-apps-loading" />
  } else if (!view) {
    body = <EmptyState icon={IconApps} title="Apps aren't available for this agent" testId="agent-apps-unknown" />
  } else {
    const empty = searching.trim() ? (
      <EmptyState icon={IconSearch} title="No apps match" testId="agent-apps-none" action={<Button onClick={clearSearch} data-testid="agent-apps-clear-search">Show all apps</Button>} />
    ) : !failedRead && !native.error && !nv?.error && <EmptyState icon={IconApps} title={browsing ? 'No apps to connect yet' : 'No apps yet'} testId="agent-apps-empty" />
    body = (
      <>
        {blocked && !supported && (
          <p className="px-4 py-3 text-sm text-mut" data-testid="agent-apps-reason">{reasonOf(view)}</p>
        )}
        {blocked && found && <div className="px-4 pb-3 empty:hidden"><RequestsFrom from={{ kind: 'agent', id: agent.id }} byApp={byId} agentRows={agents.rows} /></div>}
        {failedRead && <Unread {...appsFailure(failedRead.error, 'load the apps')} onRetry={() => { refreshCatalog(true); refreshDirectory(true) }} testId="agent-apps-catalog-error" />}
        {agents.error && <Unread {...appsFailure(agents.error, "refresh this agent's apps")} onRetry={() => refreshAgents(true)} testId="agent-apps-stale" />}
        {native.error && <Unread {...appsFailure(native.error, "refresh this agent's apps")} onRetry={native.refresh} testId="agent-apps-native-error" />}
        {supported && nv.error && <Unread title={`Couldn't read ${agent.name}'s own settings`} detail={nv.error} onRetry={native.refresh} testId="agent-apps-native-unread" />}
        <AgentAppList agent={view} sections={sections} byId={byId} apps={apps.rows || []} onConnect={apps.connect} browsing={browsing} connectable={!blocked} empty={empty} native={nv ? native : null}
          searching={!!searching.trim()} onCommand={setRunning} tools={tools}
          menuItems={[
            !browsing && { id: 'all', label: 'All apps', testId: 'agent-apps-all', onSelect: browse },
            !(supported && blocked) && { id: 'custom', label: 'Custom MCP', disabled: blocked, title: blocked ? reasonOf(view) : undefined, testId: 'agent-apps-custom', onSelect: () => setCustom(true) },
          ]} />
      </>
    )
  }

  return (
    <Modal portal onClose={onClose} label="Apps" size="md" align="top" boxTestId="agent-apps-view" className="flex max-h-[calc(90vh-1rem)] flex-col overflow-hidden"
      closeOnBackdrop={!running} escapeWhen={() => !document.activeElement?.closest('.xterm')}>
      <ModalHeader title="Apps" onClose={onClose} className="px-4 pt-4">
        <span ref={setTools} className="flex items-center gap-2" />
        {browsing
          ? <Button onClick={() => { setBrowsing(false); setQuery('') }} data-testid="agent-apps-add">Done</Button>
          : <Button icon={IconPlus} onClick={add} aria-label="Add app" data-testid="agent-apps-add">Add</Button>}
      </ModalHeader>
      {searchable && (
        <SearchField inputRef={searchRef} className="mx-4 mb-4" label="Search apps" placeholder="Search apps" value={query} onChange={setQuery} data-testid="agent-apps-search" />
      )}
      <div ref={bodyRef} className="min-h-0 overflow-y-auto" onFocus={handoff.track} data-testid="agent-apps">{body}</div>
      {custom && view && <CustomMcpForm agent={view} stale={agents.error} onClose={() => setCustom(false)} onAdded={() => setCustom(false)} />}
    </Modal>
  )
}

import { useDeferredValue, useEffect, useState, useSyncExternalStore } from 'react'
import { IconApps, IconArrowLeft, IconChevronRight, IconPlug, IconPlus, IconSearch } from '../../components/icons.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import Skeleton from '../../components/Skeleton.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button, EmptyState, ErrorState, IconButton } from '../../components/ui/index.js'
import { useAgentStatuses } from '../../lib/useAgentStatus.js'
import { useAppsAgents, useAppsCatalog } from '../marketplace/useApps.js'
import { appConnections, forgetFailures, refreshApps } from './appConnections.js'
import AppPage from './AppPage.jsx'
import AppRow, { ServerRow } from './AppRow.jsx'
import AppsHead from './AppsHead.jsx'
import { addableOf, nameOf, sectionsOf, usersOf } from './appSections.js'

const { catalog, connect } = appConnections

const TABS = [['all', 'All'], ['connected', 'Connected']]
const CUSTOM = 'Custom MCP'
const AT_ONCE = 24
const GRID = '-mx-2 grid grid-cols-[repeat(auto-fill,minmax(min(100%,17rem),1fr))] gap-x-4 gap-y-2'

function whyNot(app, chosen, installed) {
  if (chosen) return app.agents[chosen.id].reason
  if (!installed.length) return 'Install an agent in Agent Hub first'
  return app.unavailable || `${app.name} needs a specialized agent`
}

function Section({ title, ruled, focused, onMore, onBack, children }) {
  return (
    <section className="space-y-3">
      {title && (
        <div className="flex items-center gap-1.5">
          {onBack && <IconButton label="Back" icon={IconArrowLeft} size="md" autoFocus onClick={onBack} className="-ml-1.5" />}
          <h3 className="text-base font-medium text-ink">
            {onMore
              ? <button type="button" autoFocus={focused} onClick={onMore} className="flex items-center gap-1 rounded-md">{title}<IconChevronRight size={14} className="text-dim" /></button>
              : title}
          </h3>
        </div>
      )}
      <ul className={ruled ? '-mx-2 space-y-2' : GRID}>{children}</ul>
    </section>
  )
}

function Loading({ rows = 10, label = 'Loading apps' }) {
  return (
    <div role="status" className={GRID}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-3 p-2">
          <Skeleton width={36} height={36} />
          <div className="space-y-2"><Skeleton width={88} height={12} /><Skeleton width={152} height={12} /></div>
        </div>
      ))}
    </div>
  )
}

/**
 * `agentId` - 앱을 이을 에이전트. 없으면 앱마다 고른다 · `appId` - 처음부터 열어 둘 앱 · `focusSearch` - 검색 칸에서 시작한다 ·
 * `custom` - 직접 더한 MCP 서버(Studio 만 준다 - `{ rows, error, onRetry, onOpen, onNew }`, features/studio/useCustomServers.jsx). 있으면 제목 자리에 탭이 서고 `Custom MCP` 탭이 는다 · `tab` - 처음 보일 탭
 */
export default function ConnectApps({ agentId = null, appId = null, focusSearch = false, custom = null, tab = 'all' }) {
  const apps = useSyncExternalStore(catalog.subscribe, catalog.current)
  const agents = useAppsAgents()
  const { statuses } = useAgentStatuses(agents.rows.map((agent) => agent.id))
  const builtIn = useAppsCatalog()
  const [view, setView] = useState({ tab, query: '', app: appId })
  const go = (next) => setView({ tab: view.tab, query: view.query, ...next })
  const query = view.query.trim()
  // 앱이 수백 개라 앞의 줄을 먼저 그리고 나머지는 이어 그린다. 글자를 칠 때마다 모든 줄을 기다리지 않는다
  const place = `${view.tab} ${view.group} ${query}`
  const atOnce = useDeferredValue(place) === place ? undefined : AT_ONCE
  useEffect(() => forgetFailures, [view.tab, view.group, view.app, view.query])

  const chosen = agents.rows.find((agent) => agent.id === agentId)
  const installed = agents.rows.filter((agent) => statuses[agent.id]?.installed !== false)
  const choices = chosen ? [chosen] : installed

  const opened = apps?.find((app) => app.id === view.app)
  if (opened) {
    const users = usersOf(opened, choices)
    return (
      <AppPage app={opened} agents={users} chosen={chosen} why={users.length ? '' : whyNot(opened, chosen, installed)}
        onBack={() => go({ group: view.group, last: opened.id })} />
    )
  }

  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const servers = (custom?.rows || []).filter((row) => (query ? words.every((word) => row.text.includes(word)) : view.tab !== 'connected' || row.state.tone === 'ok'))
  const serverRows = servers.map((row) => <ServerRow key={`server ${row.id}`} server={row} onOpen={() => custom.onOpen(row.id)} />)

  const customList = () => {
    if (!custom.rows) return custom.error ? <StudioError error={custom.error} onRetry={custom.onRetry} /> : <Loading rows={3} label="Loading servers" />
    return servers.length ? <Section>{serverRows}</Section> : (
      <EmptyState icon={IconPlug} title="No custom MCP yet" testId="custom-mcp-empty" action={<Button icon={IconPlus} onClick={custom.onNew} data-testid="custom-mcp-new">Add server</Button>} />
    )
  }
  const list = () => {
    if (view.tab === 'custom' && !query) return customList()
    if (!apps) return builtIn.error || agents.error ? <ErrorState title="Couldn't load apps" onRetry={refreshApps} /> : <Loading />
    const shown = (view.held ?? apps).filter((app) => query || usersOf(app, choices).length || builtIn.rows.some((row) => row.id === app.id))
    const sections = sectionsOf(shown, choices, { ...view, query })
    if (!sections.length && !servers.length) return query ? <EmptyState icon={IconSearch} title="No apps found" /> : <EmptyState icon={IconApps} title="No apps connected" />
    return (
      <>
        {sections.map(({ title, ruled, more, isPage, rows }) => (
          <Section key={title} title={title} ruled={ruled} focused={view.last === more}
            onMore={more && (() => go({ group: more }))} onBack={isPage && (() => go({ last: title }))}>
            {rows.slice(0, atOnce).map(({ key, app, agents: users, line }) => (
              <AppRow key={key} app={apps.find((live) => live.id === app.id)} agents={users} line={line}
                autoFocus={view.last === app.id} onOpen={() => go({ group: view.group, app: app.id })} />
            ))}
          </Section>
        ))}
        {servers.length > 0 && !view.group && <Section title={CUSTOM}>{serverRows}</Section>}
      </>
    )
  }
  const showTab = (id) => go({ tab: id, query: '' })

  const add = (app) => {
    go({ app: app.id })
    const [only, ...others] = usersOf(app, choices)
    if (!others.length) connect([{ appId: app.id, agentId: only.id }])
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-5">
      <AppsHead who={chosen ? nameOf(chosen) : (!agentId || agents.loaded) && 'your agents'} inWindow={!!agentId}
        view={view} go={go} focusSearch={focusSearch || !!view.last} addable={addableOf(apps ?? [], choices)} onAdd={add} onAddServer={custom?.onNew}
        lead={custom && <SegTabs label="Apps" value={view.tab} onChange={showTab} options={[...TABS, ['custom', CUSTOM]].map(([value, label]) => ({ value, label, testId: `apps-view-${value}` }))} testId="apps-views" />} />
      {!custom && (
        <div className="flex gap-1">
          {/* 탭은 고스트 단추의 고른 보기다(D742 5). Settings 안에서는 `settings-filter` 가 Settings 의 거르기 꼴(고른 탭의 옅은 면)을 함께 입힌다 */}
          {TABS.map(([id, label]) => (
            <button key={id} type="button" aria-current={view.tab === id ? 'true' : undefined} onClick={() => showTab(id)} className="btn-ghost settings-filter">
              {label}
            </button>
          ))}
        </div>
      )}
      {/* 줄을 누르면 그때의 자리를 지킨다. 누른 줄이 다른 묶음으로 옮겨 가지 않는다 */}
      <div key={`${view.tab} ${view.group} ${!!view.query}`} onClickCapture={() => setView((now) => ({ ...now, held: now.held ?? apps }))}
        className="-mx-2 -mt-2 min-h-0 flex-1 space-y-8 overflow-y-auto px-2 pb-8 pt-2">
        {list()}
      </div>
    </div>
  )
}

import { useState } from 'react'
import SearchField from '../../components/SearchField.jsx'
import { IconChevronDown, IconGear, IconPlug, IconRefresh } from '../../components/icons.jsx'
import { Button, IconButton, useAsk } from '../../components/ui/index.js'
import { connectAppsWindow } from '../../lib/openConnectApps.js'
import { useContextMenu } from '../../lib/useContextMenu.js'
import { TRADEMARK_NOTICES } from '../marketplace/nativeView.js'
import { refreshApps } from './appConnections.js'
import { ALL_APPS } from './appSections.js'

function goTo(section) {
  connectAppsWindow.close()
  window.location.hash = `#settings/${section}`
}

/**
 * `who` - 앱을 쓸 에이전트 · `inWindow` - 한 에이전트의 창이다(모든 에이전트의 화면으로 가는 길을 둔다) · `addable` - Add 메뉴의 앱 ·
 * `lead` - 제목 대신 설 것(Studio 의 탭 - 거기서는 Studio 의 탭이 이미 Apps 라고 말한다) · `onAddServer` - Add 메뉴의 Custom MCP
 */
export default function AppsHead({ who, inWindow, view, go, focusSearch, addable, onAdd, lead = null, onAddServer = null }) {
  const menu = useContextMenu()
  const { notify, askEl } = useAsk()
  const [reading, setReading] = useState(false)
  const refresh = async () => {
    go({ group: view.group })
    setReading(true)
    await refreshApps()
    setReading(false)
  }
  const settings = [
    { id: 'approvals', label: 'Approvals', onSelect: () => goTo('approvals') },
    inWindow && { id: 'agents', label: 'All agents', onSelect: () => goTo('connect-apps') },
    { id: 'trademarks', label: 'Trademark notices', onSelect: () => notify('Trademark notices', { hint: TRADEMARK_NOTICES.join(' ') }) },
  ]
  const add = [
    ...addable.map((app) => ({ id: app.id, label: app.name, icon: () => <app.icon size={20} />, onSelect: () => onAdd(app) })),
    { type: 'sep' },
    { id: 'all', label: ALL_APPS, onSelect: () => go({ tab: 'all', query: '', group: ALL_APPS }) },
    ...(onAddServer ? [{ id: 'custom', label: 'Custom MCP', icon: IconPlug, testId: 'apps-add-custom', onSelect: onAddServer }] : []),
  ]
  return (
    <header className="settings-apps-head flex flex-wrap items-center justify-between gap-x-6 gap-y-4">
      {lead || (
        <div>
          <h2 className="settings-apps-title text-xl leading-7 font-medium text-ink">Connect Apps</h2>
          {/* 한 에이전트의 창에서만 누구의 앱 목록인지 말한다 - Settings 에서는 제목이 같은 말을 한다(D752) */}
          {inWindow && <p className="mt-1 min-h-5 text-sm text-dim">{who && `Apps ${who} can use`}</p>}
        </div>
      )}
      <div className="flex min-w-0 flex-[1_1_18rem] items-center justify-end gap-2">
        <SearchField large className="flex-1 sm:max-w-60" label="Search apps" placeholder="Search apps" autoFocus={focusSearch} value={view.query} onChange={(query) => go({ tab: 'all', query })} />
        <IconButton label="Refresh" icon={IconRefresh} size="md" aria-busy={reading} iconProps={{ className: reading ? 'animate-spin' : '' }} onClick={refresh} />
        <IconButton label="App settings" icon={IconGear} size="md" {...menu.buttonProps(settings, 'settings')} />
        <Button variant="primary" size="lg" disabled={!addable.length && !onAddServer} {...menu.buttonProps(add, 'add')} data-testid="apps-add">Add<IconChevronDown /></Button>
      </div>
      {menu.element}
      {askEl}
    </header>
  )
}

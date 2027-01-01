import StateWord from '../../components/StateWord.jsx'
import { IconMore, IconPlus } from '../../components/icons.jsx'
import { Button, ErrorState } from '../../components/ui/index.js'
import { useContextMenu } from '../../lib/useContextMenu.js'
import AgentFace from '../marketplace/AgentFace.jsx'
import AppLogo from '../marketplace/AppLogo.jsx'
import { nameOf } from './appSections.js'
import { useConnection } from './useConnection.js'

const ORDER = ['busy', 'failed', 'connected', 'setup', 'off']
const GLYPH = { variant: 'ghost', className: '[--btn-px:0.375rem] [&>svg]:text-ink' }
const ICON = 36

/** 목록의 한 줄 - 앱 아이콘, 이름, 흐린 한 줄. 줄 어디를 눌러도 열린다(`children` 은 그 위에 서는 단추 · 상태) */
function Line({ icon, name, line, problem = '', faded = false, autoFocus = false, onOpen, children, ...rest }) {
  return (
    <li className={`relative flex items-center gap-3 rounded-lg p-2 hover:bg-ink/4 ${faded ? 'opacity-64' : ''}`} {...rest}>
      {icon}
      {problem ? <ErrorState title={problem} className="min-w-0 flex-1" /> : (
        <div className="min-w-0 flex-1">
          <button type="button" autoFocus={autoFocus} onClick={onOpen} title={name} className="block max-w-full truncate rounded-md text-left text-sm text-ink after:absolute after:inset-0">{name}</button>
          {line && <p className="line-clamp-2 text-xs text-dim" title={line}>{line}</p>}
        </div>
      )}
      {children}
    </li>
  )
}

/** 직접 더한 MCP 서버 한 줄 - 되면 말이 없고, 꺼졌거나 안 되면 그 낱말이 선다 */
export function ServerRow({ server, onOpen }) {
  const { tone, word, why } = server.state
  return (
    <Line icon={<AppLogo id={server.app} name={server.name} custom={!server.app} size={ICON} />} name={server.name} line={server.line} faded={tone === 'off'} onOpen={onOpen} data-testid="custom-mcp-row" data-server={server.id}>
      {tone !== 'ok' && <StateWord tone={tone} className="shrink-0" title={why || undefined}>{word}</StateWord>}
    </Line>
  )
}

/** 앱 한 줄. `agents` 는 이 앱을 쓸 수 있는 에이전트다. 하나면 바로 잇고, 여럿이면 메뉴에서 고른다 */
export default function AppRow({ app, agents, line = app.description, autoFocus = false, onOpen }) {
  const { box, read, add, askRemove, askEl } = useConnection(app)
  const menu = useContextMenu()
  const links = agents.map((agent) => ({ agent, ...read(agent) }))
  const [top] = ORDER.flatMap((kind) => links.filter((link) => link.kind === kind))

  const choice = (onSelect) => ({ agent }) => ({
    id: agent.id, label: nameOf(agent), icon: () => <AgentFace id={agent.id} size={18} />, onSelect: () => onSelect(agent),
  })
  const menuItems = () => {
    if (links.length === 1) return [{ id: 'disconnect', label: 'Disconnect', danger: true, onSelect: () => askRemove(top.agent) }]
    const on = links.filter((link) => link.kind === 'connected')
    const off = links.filter((link) => link.kind !== 'connected')
    return [
      ...(off.length ? [{ type: 'label', label: 'Connect to' }, ...off.map(choice(add))] : []),
      ...(on.length ? [{ type: 'label', label: 'Disconnect from' }, ...on.map(choice(askRemove))] : []),
    ]
  }

  const action = () => {
    switch (top.kind) {
      case 'busy': return <Button {...GLYPH} busy aria-label={top.label} />
      case 'failed': return <Button onClick={top.retry}>Try again</Button>
      case 'setup': return <Button onClick={() => add(top.agent)}>Finish setup</Button>
      case 'connected': return <Button {...GLYPH} icon={IconMore} aria-label={`${app.name} options`} {...menu.buttonProps(menuItems())} />
      default: {
        const press = links.length === 1 ? { onClick: () => add(top.agent) } : menu.buttonProps(menuItems())
        return <Button {...GLYPH} icon={IconPlus} aria-label={`Connect ${app.name}`} {...press} />
      }
    }
  }
  return (
    <Line icon={<app.icon size={ICON} />} name={app.name} line={line} problem={top?.problem} faded={!top} autoFocus={autoFocus} onOpen={onOpen}>
      {top && <span ref={box} className="relative shrink-0">{action()}</span>}
      {menu.element}
      {askEl}
    </Line>
  )
}

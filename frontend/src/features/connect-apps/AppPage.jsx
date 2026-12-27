import { IconArrowLeft } from '../../components/icons.jsx'
import StateWord from '../../components/StateWord.jsx'
import { AppIconTile, Button, ErrorState, IconButton } from '../../components/ui/index.js'
import AgentFace from '../marketplace/AgentFace.jsx'
import { nameOf } from './appSections.js'
import { onlyReads } from './connectionsModel.js'
import { useConnection } from './useConnection.js'

function AgentAction({ app, agent, main = false, className }) {
  const { box, read, add, askRemove, askEl } = useConnection(app)
  const { kind, problem, label, retry } = read(agent)
  const look = main ? { variant: 'primary', size: 'lg' } : {}
  const action = () => {
    switch (kind) {
      case 'busy': return <Button {...look} busy>{label}</Button>
      case 'failed': return <Button {...look} onClick={retry}>Try again</Button>
      case 'connected': return <Button size={main ? 'lg' : 'md'} onClick={() => askRemove(agent)}>Disconnect</Button>
      default: return <Button {...look} onClick={() => add(agent)}>{kind === 'setup' ? 'Finish setup' : 'Connect'}</Button>
    }
  }
  return (
    <div ref={box} className={`flex items-center gap-3 ${className}`}>
      {problem && <ErrorState title={problem} />}
      {action()}
      {askEl}
    </div>
  )
}

/** 앱 하나의 페이지. `chosen` - 이 앱을 이을 에이전트(없으면 `agents` 에서 고른다) · `why` - 아무도 못 쓰는 까닭 */
export default function AppPage({ app, agents, chosen, why, onBack }) {
  const state = chosen && !why ? app.agents[chosen.id]?.state : null
  const reads = chosen && !why && onlyReads(app, chosen)
  return (
    <div className="relative flex min-h-full flex-1 flex-col justify-center gap-8">
      <IconButton label="Back" icon={IconArrowLeft} size="md" autoFocus onClick={onBack} className="absolute -left-1.5 top-0" />
      <div className="flex flex-col items-center gap-3 text-center">
        <AppIconTile size="lg" name={app.name} icon={<app.icon size={60} />} />
        {state !== 'failed' && <h3 className="text-lg font-medium text-ink">{app.name}</h3>}
        {state === 'connected' ? <StateWord tone="ok" className="text-sm">Connected</StateWord>
          : state !== 'failed' && <p className="text-sm text-dim">{why || (reads ? app.reads : app.description)}</p>}
        {app.paid && !why && state !== 'failed' && <p className="text-xs text-dim">Uses your {app.name} credits</p>}
        {reads && state !== 'failed' && <p className="text-xs text-dim">Read-only</p>}
        {chosen && !why && <AgentAction main app={app} agent={chosen} className="flex-col" />}
      </div>
      {!chosen && !why && (
        <ul className="mx-auto w-full max-w-md space-y-2">
          {agents.map((agent) => (
            <li key={agent.id} className="flex flex-wrap items-center gap-3 p-2">
              <AgentFace id={agent.id} size={36} />
              <div className="min-w-0 flex-1">
                <p className="text-sm text-ink">{nameOf(agent)}</p>
                {onlyReads(app, agent) && <p className="text-xs text-dim">Read-only</p>}
              </div>
              <AgentAction app={app} agent={agent} className="flex-wrap justify-end" />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

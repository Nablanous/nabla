import { useRef, useState, useSyncExternalStore } from 'react'
import { useAsk } from '../../components/ui/index.js'
import { appConnections } from './appConnections.js'
import { nameOf } from './appSections.js'
import { openStep } from './openStep.js'

/**
 * 앱 하나를 에이전트에 잇고 뗀다. `read(agent)` 의 `kind` 는 off · setup · busy · connected · failed 다.
 * 누른 단추가 다른 단추로 바뀌면 초점은 `box` 안의 첫 단추로 돌아온다.
 */
export function useConnection(app) {
  const step = useSyncExternalStore(openStep.subscribe, openStep.current)
  const [leaving, setLeaving] = useState({})
  const { askConfirm, askEl } = useAsk()
  const box = useRef(null)

  const keepFocus = () => setTimeout(() => { if (document.activeElement === document.body) box.current?.querySelector('button')?.focus() })
  const add = async (agent) => {
    await appConnections.connect([{ appId: app.id, agentId: agent.id }])
    keepFocus()
  }
  const remove = async (agent) => {
    setLeaving({ id: agent.id })
    try {
      await appConnections.detach([{ appId: app.id, agentId: agent.id }])
      setLeaving({})
    } catch {
      setLeaving({ id: agent.id, failed: true })
    }
    keepFocus()
  }
  const askRemove = async (agent) => {
    if (await askConfirm(`Disconnect ${app.name} from ${nameOf(agent)}?`, { confirmLabel: 'Disconnect', danger: true })) remove(agent)
  }

  const read = (agent) => {
    if (leaving.id === agent.id) {
      return leaving.failed ? { kind: 'failed', problem: `Couldn't disconnect ${app.name}`, retry: () => remove(agent) } : { kind: 'busy', label: 'Disconnecting…' }
    }
    const status = app.agents[agent.id]
    if (status?.state === 'connected') return { kind: 'connected' }
    const asking = step?.app.id === app.id && step.agent.id === agent.id
    if (asking || status?.state === 'connecting') return { kind: 'busy', label: 'Connecting…' }
    if (status?.state === 'failed') return { kind: 'failed', problem: status.reason, retry: () => add(agent) }
    return { kind: status?.state === 'needs_sign_in' ? 'setup' : 'off' }
  }
  return { box, read, add, askRemove, askEl }
}

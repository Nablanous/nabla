// 새 권한을 고르기 전의 개인 연결을 두 곳에서 같은 한 줄로 묻는다(D929). 이미 답한 항목은 서버도 다시 바꾸지 않는다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import Button from '../../components/ui/Button.jsx'
import { useSave } from './useSave.js'

export const ACCESS_NOTICE = 'Full access lets an assistant run commands on this PC, edit files and use your agents, teams and projects without asking. Commands can read secrets or permanently delete files. If you signed in with 0.7.14, sign in again from that app to create teams or stop threads.'
export const ASK_NOTICE = 'This removes folder, agent and plan-only limits. It can read across all your agents, teams and projects without asking. It asks once in chat before starting work. After you agree, it can use available tools, edit files and run commands on this PC for that job without asking again.'
const CHANGED = 'nabla-assistant-access-changed'

export async function chooseAccess(body) {
  await api.connect.chooseAssistantAccess(body)
  window.dispatchEvent(new Event(CHANGED))
}

export function useAccessOffer(active) {
  const [pending, setPending] = useState([])
  useEffect(() => {
    if (!active) return undefined
    let sequence = 0
    const refresh = async () => {
      const id = ++sequence
      const result = await api.connect.pendingAssistantAccess().catch(() => null)
      if (sequence === id) setPending(Array.isArray(result?.pending) ? result.pending : [])
    }
    refresh()
    window.addEventListener(CHANGED, refresh)
    return () => { sequence += 1; window.removeEventListener(CHANGED, refresh) }
  }, [active])
  return pending
}

export function AccessOffer({ pending }) {
  const { busy, error, save } = useSave()
  if (!pending?.length) return null
  const choose = (access) => save(access, 'save the change', () => chooseAccess({ access, pending }))
  return (
    <div className="settings-group my-2" data-testid="assistant-access-offer">
      <div className="settings-row flex-wrap gap-3">
        <div className="min-w-0 flex-1 basis-64">
          <p className="font-medium">Give full access to {pending.length === 1 ? 'your connected assistant' : 'all ' + pending.length + ' connected assistants'}?</p>
          <p className="mt-1 text-sm text-mut">{ACCESS_NOTICE}</p>
          {error && <p role="alert" className="mt-1 text-sm text-err">{error}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={!!busy} onClick={() => choose('keep')}>Keep current access</Button>
          <Button size="sm" variant="primary" disabled={!!busy} onClick={() => choose('full')}>Give full access</Button>
        </div>
      </div>
    </div>
  )
}

export default function AssistantAccess({ active }) {
  return <AccessOffer pending={useAccessOffer(active)} />
}

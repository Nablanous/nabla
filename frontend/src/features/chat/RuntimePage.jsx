// 런타임 페이지 하나(D670 「Framed settings pages」 · D672 계약 6c) - Settings 칸의 Chat 절들과 Agent Hub 의 엔진 설정이 런타임의 `/nabla/settings/<page>` ·
// `/nabla/engines/<id>` 페이지를 Nabla 의 React 트리 안에 그린다(RuntimeView 의 `framed` - 그 페이지만의 라우터, Chat 과 같은 세션 · 연결). 런타임이 제 검증과
// 저장을 그대로 쓴다. 그 페이지가 청하는 Nabla 자리는 Chat 과 같은 호스트의 `openPlace` 로 간다(runtimeHost.js).
// Inbox 는 대화의 계획 · 질문 카드 하나를 `/nabla/card/<대화>/<항목>` 으로 그린다(D912).
// 엔진이 구성되지 않았거나 닿지 않으면 `Chat settings are available while Chat is running.`(또는 `away`)과 `Open Chat` 이다.
import { useEffect, useState } from 'react'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import { errorText } from '../../lib/errorText.js'
import { isConfigured, unreachableError } from '../engine-chat/engineChat.js'
import { useEngineStatus } from '../engine-chat/engineStatus.js'
import { loadRuntime, runtimeForAttempt } from './runtimeHost.js'

export const ENGINE_AWAY = 'Chat settings are available while Chat is running.'

function EngineAway({ away, onOpenChat, testId }) {
  return (
    <div className="settings-group" data-testid={testId}>
      <div className="settings-row">
        <p className="min-w-0 text-sm text-mut">{away}</p>
        {onOpenChat && <button type="button" className="btn-secondary btn-sm shrink-0" onClick={onOpenChat}>Open Chat</button>}
      </div>
    </div>
  )
}

const NO_PAGE = Object.freeze({ phase: 'idle', View: null, error: null, attempt: -1 })

/**
 * `path` - 런타임 페이지(`/nabla/settings/<page>` · `/nabla/engines/<id>` - 한 번 읽으니 부르는 쪽이 열쇠로 둔다), `name` - 시험 id 의 이름,
 * `className` - 페이지 칸의 크기, `onOpenChat` - 닿지 않을 때의 Open Chat, `title` - 칸의 접근 이름, `away` · `doing` - 닿지 않을 때의 한 줄과 못 연 일의 이름
 */
export default function RuntimePage({ path, name, className = 'flex-1 min-h-[240px]', onOpenChat = null, title = 'Chat settings', away = ENGINE_AWAY,
  doing = 'open these Chat settings' }) {
  const read = useEngineStatus(true)
  const reachable = read.phase === 'ready' && isConfigured(read.status) && read.status.reachable !== false
  const [attempt, setAttempt] = useState(0)
  const [page, setPage] = useState(NO_PAGE)

  useEffect(() => {
    if (!reachable) return undefined
    let live = true
    setPage((cur) => (cur.attempt === attempt ? cur : { ...NO_PAGE, phase: 'loading', attempt }))
    Promise.all([loadRuntime(), runtimeForAttempt(attempt)]).then(
      ([native]) => { if (live) setPage({ phase: 'ready', View: native.RuntimeView, error: null, attempt }) },
      (error) => { if (live) setPage({ ...NO_PAGE, phase: 'failed', error, attempt }) },
    )
    return () => { live = false }
  }, [reachable, attempt])

  if (read.phase === 'idle' || read.phase === 'loading') {
    return <div className={`flex items-center justify-center ${className}`}><ActivityIndicator label="Loading" className="text-sm text-dim" /></div>
  }
  if (!reachable || (page.phase === 'failed' && unreachableError(page.error))) {
    return <EngineAway away={away} onOpenChat={onOpenChat} testId={`settings-engine-away-${name}`} />
  }
  if (page.phase === 'failed') {
    return (
      <div role="alert" className="flex items-center gap-2 text-sm text-err" data-testid={`settings-engine-error-${name}`}>
        <span className="min-w-0">{errorText(page.error, { doing }).line}</span>
        <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => setAttempt((n) => n + 1)}>Retry</button>
      </div>
    )
  }
  const { View } = page
  return (
    <section className={`relative flex flex-col ${className}`} aria-label={title} data-testid={`settings-engine-${name}`}
      data-loaded={View ? 'true' : undefined}>
      {View ? <View kind="framed" path={path} /> : (
        <div className="absolute inset-0 flex items-center justify-center">
          <ActivityIndicator label="Loading" className="text-sm text-dim" />
        </div>
      )}
    </section>
  )
}

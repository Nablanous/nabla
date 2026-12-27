// 작은 창(D841)의 화면 - 다른 앱을 쓰다가 단축키로 부르는 데스크톱 앱의 두 번째 창이다(`desktop/src/quick-window.js`, 주소 `/?window=quick`).
// 레일도 탭도 없이 머리 한 줄과 Chat 칸(RuntimeChat) 하나만 선다. 런타임은 호스트의 `quick` 을 보고 대화 목록과 제 머리를 그리지 않는다.
// 창을 쓰는 중에 단축키를 또 누르면 말하기다(런타임 손잡이의 `talk` - 듣기 시작, 한 번 더 누르면 보내기). 말할 수 없으면 창을 숨긴다.
// Esc 는 Chat 이 쓰지 않은 것만 창을 숨긴다 - 도는 일의 멈춤(Esc 두 번)과 열린 메뉴가 먼저다. 창을 숨겨도 에이전트의 일은 이어진다.
// 로그인 · 설정 같은 Nabla 의 다른 자리는 본 창이 연다(`quick:open` - App.jsx 가 받는다).
import { useEffect, useRef, useSyncExternalStore } from 'react'
import AccessGate from '../../components/app/AccessGate.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import ErrorBoundary from '../../components/ErrorBoundary.jsx'
import IconButton from '../../components/IconButton.jsx'
import { IconChat, IconOpenOut, IconPlus, IconX } from '../../components/icons.jsx'
import { useAccessStatus } from '../../lib/access/accessStatus.js'
import { extensionSlot } from '../../lib/extensions.js'
import { syncThemeFromSettings, watchSystemTheme } from '../../lib/theme.js'
import RuntimeChat from '../chat/RuntimeChat.jsx'
import { runtimeHandleNow, setRuntimeQuick } from '../chat/runtimeHost.js'
import { useEngineViews } from '../engine-chat/chatViews.js'
import { setChatShown, setPlaceOpener } from '../engine-chat/placeOpener.js'
import { onReturn, quickShell } from './quickWindow.js'

setRuntimeQuick()

const NO_CHAT = { current: () => null, subscribe: () => () => {} }
const shell = quickShell()
const quietly = (asked) => { Promise.resolve(asked).catch(() => {}) }

/** 듣던 말은 버리고 창만 숨긴다 */
function hideWindow() {
  runtimeHandleNow()?.hush()
  if (shell) quietly(shell.hide())
}
const openInNabla = (request = {}) => quietly(shell.open(request))

// 로그인은 본 창에서 한다 - 마치고 다시 부르면 이 화면을 새로 연다
function SignInElsewhere() {
  useEffect(() => shell.onShown(() => window.location.reload()), [])
  return (
    <div className="flex w-full flex-col gap-4">
      <h1 className="text-lg font-medium tracking-tight text-ink">Sign in to Nabla</h1>
      <button type="button" className="btn-primary btn-lg btn-solo w-full" onClick={() => openInNabla()}>Open Nabla</button>
    </div>
  )
}

function QuickChat() {
  const { status: access } = useAccessStatus()
  useEffect(() => { syncThemeFromSettings() }, [])
  // 이 PC 의 동료 앱에는 Chat 이 없다
  const member = extensionSlot('people').isMemberApp(access)
  return (
    <div className="flex h-full min-h-0 flex-col">
      {member
        ? <EmptyState icon={IconChat} title="Chat is only for this computer's owner" className="flex-1" testId="quick-window-member" />
        : <ErrorBoundary label="Chat"><RuntimeChat quick /></ErrorBoundary>}
    </div>
  )
}

export default function QuickApp() {
  const { ready } = useEngineViews()
  const runtime = ready ? runtimeHandleNow() : null
  const shownChat = runtime?.shownChat ?? NO_CHAT
  const chat = useSyncExternalStore(shownChat.subscribe, shownChat.current)
  const leftRunning = useRef(false)

  useEffect(() => {
    watchSystemTheme()
    // 테두리 없는 창이라 머리 줄이 창을 끈다(index.css 의 `.desktop-drag`)
    if (shell) document.documentElement.dataset.desktopTitlebar = 'quick'
  }, [])

  // 창이 숨고 뜨는 것이 곧 Chat 이 보이는가다 - 본 창에서 로그인하고 돌아오면 그 계정을 다시 확인한다(placeOpener.js)
  useEffect(() => {
    const tell = () => {
      const shown = document.visibilityState === 'visible'
      if (!shown) leftRunning.current = runtimeHandleNow()?.shownChat.current()?.running === true
      setChatShown(shown)
    }
    tell()
    document.addEventListener('visibilitychange', tell)
    return () => {
      document.removeEventListener('visibilitychange', tell)
      setChatShown(false)
    }
  }, [])

  useEffect(() => (shell ? setPlaceOpener((place) => openInNabla({ place })) : undefined), [])

  useEffect(() => {
    if (!shell) return undefined
    const stopShown = shell.onShown(({ awayMs }) => {
      const handle = runtimeHandleNow()
      if (!handle) return
      const next = onReturn({ awayMs, chat: handle.shownChat.current(), leftRunning: leftRunning.current, unsent: handle.hasUnsent() })
      if (next === 'new') handle.newChat()
      else handle.focusComposer()
    })
    const stopKey = shell.onKey(() => { if (!runtimeHandleNow()?.talk()) hideWindow() })
    return () => { stopShown(); stopKey() }
  }, [])

  useEffect(() => {
    const onKeyDown = (event) => {
      if (event.key !== 'Escape' || event.repeat || event.isComposing) return
      // 같은 키를 받는 다른 곳이 다 본 뒤에 판단한다
      setTimeout(() => { if (!event.defaultPrevented) hideWindow() }, 0)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const title = ready ? chat?.title || 'New chat' : 'Nabla'
  return (
    <div className="flex h-screen flex-col bg-bg text-ink" data-testid="quick-window">
      <header className="desktop-drag flex min-h-11 shrink-0 items-center gap-1 border-b border-line bg-bg pl-4 pr-2">
        <h1 className="min-w-0 flex-1 truncate text-sm font-medium text-ink" title={title}>{title}</h1>
        {chat && <IconButton size="md" label="New chat" icon={IconPlus} onClick={() => runtime.newChat()} />}
        {shell && <IconButton size="md" label="Open in Nabla" icon={IconOpenOut} onClick={() => openInNabla(chat ? { threadId: chat.threadId } : {})} />}
        {shell && <IconButton size="md" label="Close" icon={IconX} onClick={hideWindow} />}
      </header>
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <AccessGate signIn={shell ? <SignInElsewhere /> : null}><QuickChat /></AccessGate>
      </div>
    </div>
  )
}

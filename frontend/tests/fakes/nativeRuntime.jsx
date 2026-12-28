// Chat 탭의 네이티브 런타임(`@nabla-engine/web/native`, D685 M3)의 가짜 - 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다). engineFixture.js 의
// `stubEngineChat` 이 진짜 모듈의 요청을 이 파일로 돌린다 - dev 서버가 이 파일을 앱과 같은 React 로 변환해 낸다.
// 진짜 런타임처럼 Nabla 의 호스트를 받고, Nabla 의 한 번 쓰는 주소(`/api/runtime/…#token=…`)로 로그인하고, 손잡이에 맡긴 일을 `window.__fakeRuntime` 에 남긴다.
// 채팅은 입력칸 하나다(칸이 다시 마운트되지 않았는가를 잰다). 보기(Inbox · Tasks)는 호스트가 준 Nabla 의 화면을 진짜 런타임의 `/nabla/*` 페이지처럼 그린다 -
// 처음 연 보기는 숨긴 채 남는다. 동료 세션(`/nabla/team/<id>`)은 호스트의 `views.team` 을 그 세션에 놓고, 떠나면 걷는다. 호스트가 놓은 조직 구역(`orgs`)은
// 바뀔 때마다 받아 적는다. `window.__FAKE_RUNTIME__ = {ready: 'fail' | 'hold'}` 를 미리 두면 로그인이 실패하거나 `release()` 까지 기다리고,
// `converse({threads, live})` 는 대화 하나를 연다 - 첫 id 가 그 대화이고 나머지는 그 에이전트가 연 스레드다(입력칸 위에 호스트의 `views.threadRequests` 가 선다, D788).
// `{ignoreViews: true}` 면 `openView` 를 받아 적기만 하고 그 보기로 가지 않는다(셸이 기다리다 전체 화면으로 물러나는 길). `{remembered: true}` 면 이 브라우저가
// 엔진이 서기 전에 그릴 만큼을 기억한다(`early` 가 참이다 - 진짜처럼 호스트에 아무것도 청하지 않는다, D783).
import { useState, useSyncExternalStore } from 'react'

const fake = { host: null, view: null, visited: [], team: null, signedIn: false, calls: [], version: 0, release: null, waiting: [], talk: null }
const listeners = new Set()
const changed = () => {
  fake.version += 1
  for (const fn of [...listeners]) fn()
}
const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }
const snapshot = () => fake.version
const record = (name, value) => { fake.calls.push([name, value]) }

// 진짜 런타임의 `readEmbedCredential` 과 같은 규칙 - Nabla 의 런타임 경로 아래이고 `#token=` 을 실었다
const SIGN_IN = /^\/api\/runtime(?:\/[^#]*)?#token=[^&]+$/

// 진짜 런타임처럼 Nabla 에는 Inbox · Tasks 만 보기로 알린다 - 동료 세션 페이지는 `null` 이다
function show(view, team = null) {
  fake.view = view
  fake.team = team
  if (view && !fake.visited.includes(view)) fake.visited = [...fake.visited, view]
  changed()
  fake.host.onView(view)
}
const go = (view) => show(view)

window.__fakeRuntime = {
  calls: (name) => fake.calls.filter(([called]) => !name || called === name).map(([, value]) => value),
  host: () => fake.host,
  view: () => fake.view,
  go,
  // 런타임의 조직 구역에서 동료 세션 한 줄을 누른 것과 같다 - 진짜 런타임은 `orgs` 가 말한 세션만 열지만, 가짜는 Nabla 의 보기를 재려고 아무 id 나 연다
  openTeam: (sessionId) => show(null, sessionId),
  release: () => fake.release?.(),
  wait: (threadIds) => { fake.waiting = threadIds; changed() },
  converse: (talk) => { fake.talk = talk; changed() },
}

let handle = null

export function startNativeRuntime(host) {
  if (handle) return handle
  fake.host = host
  record('start', null)
  host.orgs.subscribe(() => record('orgs', host.orgs.current()))
  host.onView(null)
  const signIn = async () => {
    const config = window.__FAKE_RUNTIME__ || {}
    if (config.ready === 'hold') await new Promise((resolve) => { fake.release = resolve })
    if (config.ready === 'fail') throw new Error(config.message || "Chat couldn't sign in.")
    const answer = await host.embed()
    if (typeof answer?.url !== 'string' || !SIGN_IN.test(answer.url)) throw new Error("Nabla sent a sign-in address the chat can't use.")
    record('signIn', answer.url)
    fake.signedIn = true
  }
  // 진짜 런타임처럼 한 번에 하나만 로그인한다 - Chat 칸과 Settings 의 페이지가 함께 청해도 주소 청은 하나다
  let signingIn = null
  const signInOnce = () => {
    if (!signingIn) {
      signingIn = signIn()
      signingIn.catch(() => {}).finally(() => { signingIn = null })
    }
    return signingIn
  }
  handle = {
    router: null,
    early: async () => { record('early', null); return (window.__FAKE_RUNTIME__ || {}).remembered === true },
    ready: async () => { if (!fake.signedIn) await signInOnce() },
    reconnect: async () => { fake.signedIn = false; await signInOnce() },
    openAgent: (agentId, options) => record('openAgent', options ? { agentId, ...options } : agentId),
    openBuildAgent: async (draft, options) => {
      if (options?.signal?.aborted) return { ok: false, reason: 'cancelled' }
      record('openBuildAgent', draft)
      const result = (window.__FAKE_RUNTIME__ || {}).openBuildAgentResult
      if (result && result.ok === false) return result
      go(null)
      return result || { ok: true, draftId: 'fake-draft' }
    },
    openPromptDraft: async (draft, options) => {
      if (options?.signal?.aborted) return { ok: false, reason: 'cancelled' }
      record('openPromptDraft', draft)
      const result = (window.__FAKE_RUNTIME__ || {}).openPromptDraftResult
      if (result && result.ok === false) return result
      go(null)
      return result || { ok: true, draftId: 'fake-prompt-draft' }
    },
    openThread: (threadId) => { record('openThread', threadId); go(null) },
    openEnvironment: (environmentId, options) => { record('openEnvironment', { environmentId, ...options }); go(null) },
    openView: (view) => { record('openView', view); if (!(window.__FAKE_RUNTIME__ || {}).ignoreViews) go(view) },
    projectCreated: (payload) => record('projectCreated', payload),
    openProject: (payload) => record('openProject', payload),
    connectPair: async (request) => { record('connectPair', request); return { ok: true, environmentId: request.environmentId } },
    connectUnpair: async (request) => { record('connectUnpair', request); return { ok: true, environmentId: request.environmentId } },
    hush: () => record('hush', null),
    waitingThreads: { current: () => fake.waiting, subscribe },
  }
  return handle
}

function TeamPage({ sessionId }) {
  const Team = fake.host.views.team
  if (!Team) return null
  return (
    <section data-nabla-view="team" data-testid="fake-runtime-team" className="flex flex-1 min-h-0 flex-col">
      <Team key={sessionId} sessionId={sessionId} />
    </section>
  )
}

function ThreadRequests({ threads, live = false }) {
  const Requests = fake.host.views.threadRequests
  return Requests && <Requests within={(id) => threads.includes(id)} live={live} />
}

// Settings 의 찾기가 읽는 엔진의 설정(D879) - 진짜 `nablaSettingsSearch` 와 같은 꼴의 몇 줄이다. 줄의 id 는 아래 가짜 페이지가 같은 id 로 그린다
const ENGINE_SETTINGS = [
  { section: 'chat', id: 'send-shortcut', title: 'Send shortcut', terms: ['enter ctrl message composer'] },
  { section: 'voice', id: 'speech-models', near: 'voice-transcription', title: 'Transcription models', terms: ['whisper download'] },
  { section: 'new-threads', id: 'thread-title-instructions', near: 'text-generation', folded: true, title: 'Thread title instructions', terms: ['naming'] },
  { section: 'shortcuts', id: 'keybinding-terminal.toggle', title: 'Terminal: Toggle', terms: ['terminal.toggle', 'mod+j'], secondary: true },
]
const PAGE_ROWS = { '/nabla/settings/chat': ['send-shortcut'], '/nabla/settings/voice': ['voice-transcription'], '/nabla/settings/keybindings': ['keybinding-terminal.toggle'] }
export const nablaSettingsSearch = () => ENGINE_SETTINGS

// 진짜 페이지의 접힌 "Advanced"(AdvancedSettings.tsx) - 펼치기 전에는 그 안의 줄이 없다
function FoldedGroup() {
  const [open, setOpen] = useState(false)
  return (
    <section id="text-generation">
      <h2>Text generation</h2>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>Advanced</button>
      {open && <div id="thread-title-instructions" data-slot="settings-row">thread-title-instructions</div>}
    </section>
  )
}

export function RuntimeView({ kind, path }) {
  useSyncExternalStore(subscribe, snapshot, snapshot)
  if (kind !== 'chat') {
    return (
      <div data-nabla-runtime="" data-testid="fake-runtime-page" data-path={path}>{`Engine page ${path}`}
        {(PAGE_ROWS[path] || []).map((id) => <div key={id} id={id} data-slot="settings-row">{id}</div>)}
        {path === '/nabla/settings/threads' && <FoldedGroup />}
      </div>
    )
  }
  return (
    <div data-nabla-runtime="" data-testid="fake-runtime" data-runtime-view={fake.view ?? ''} className="flex flex-1 min-h-0 flex-col">
      <main data-testid="fake-runtime-chat" hidden={fake.view !== null || fake.team !== null}>
        {fake.talk && <ThreadRequests {...fake.talk} />}
        <textarea aria-label="Engine message" rows={3} />
      </main>
      {fake.visited.map((view) => {
        const View = fake.host.views[view]
        return (
          <section key={view} data-nabla-view={view} data-testid={`fake-runtime-${view}`} hidden={fake.view !== view} className="flex flex-1 min-h-0 flex-col">
            <View shown={fake.view === view} />
          </section>
        )
      })}
      {fake.team !== null && <TeamPage sessionId={fake.team} />}
    </div>
  )
}

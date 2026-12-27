// 에이전트 한 명의 앱 목록 - 앱 창(AgentApps)의 몸통이다. 평소에는 이 에이전트의 앱만 서고, 카탈로그를 펼치면(`browsing`) 앱마다 한 줄이 분류 구역으로 묶인다
// (`catalogView.agentAppSections`). 숨은 줄은 떼지 않는다 - 줄 안의 SignInFlow 가 쥔 진행 중인 로그인이 검색 한 번에 사라지지 않게 한다.
// 줄에 보이는 글은 한 줄이다 - 이름, 도는 일(`Adding Linear…`), 실패(`Couldn't add Linear` 와 `Try again`) 가운데 하나. 나머지 말은 툴팁과 창 머리의 ⋯ 메뉴에 있다.
// 줄은 넷이다(`nativeView.rowKind`): 다리로 이은 앱, 에이전트 자기 설정으로 넣고 빼는 앱, 다리로 이을 수 있는 앱, 길이 없는 앱. 카탈로그에 없는 연결(Custom MCP)은 맨 뒤 구역에 남는다.
// 다리의 쓰기는 목록을 잠근다 - 기록의 판(`revision`)을 맞춰 쓰는 서버가 두 번째 쓰기를 낡은 판으로 거절하지 않게, 한 에이전트에서는 한 번에 하나만 쓴다.
// 잇기 창(ConnectAppDialog)의 `Connect` 도 이 잠금의 쓰기다: 보낸 뒤에는 창을 닫아도 목록이 잠긴 채 끝을 기다린다. 창은 열 때마다 새 id 를 받고 결과는 그것을 보낸 창에만
// 닿는다 - 먼저 닫힌 창의 늦은 성공은 지금 열린 다른 창을 닫지 않고, 늦은 실패는 그 앱의 줄에 선다. 자기 설정의 쓰기는 useNativeApps 의 잠금 하나를 지난다(쓰는 곳이 다르다).
// Chat 이 돌리는 특화 에이전트(`chat_delivery`, D661)는 아직 넣지 않은 앱이 `Connect` 줄이다 - Chat 의 중계가 싣는 것은 다리의 연결뿐이다.
// 초점: 누른 단추가 사라지는 일(더하기 · 빼기 · 로그인 · 로그인 끊기)이 끝나면 그 줄의 첫 단추로 옮긴다(`focusNext`).
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import Switch from '../../components/Switch.jsx'
import { IconTrash } from '../../components/icons.jsx'
import { Button, ErrorState, IconButton, useAsk } from '../../components/ui/index.js'
import AppCommand from './AppCommand.jsx'
import AppLogo from './AppLogo.jsx'
import { addBody, appsFailure, canDisconnect, canTest, connectionTitle, needsSignIn, stateView, testLine } from './catalogView.js'
import { worksIn } from './toolView.js'
import { GroupHead } from '../agent-hub/ToolGroup.jsx'
import ConnectAppDialog from './ConnectAppDialog.jsx'
import SignInFlow from './connect/SignInFlow.jsx'
import NativeAddDialog from './NativeAddDialog.jsx'
import { TRADEMARK_NOTICES, canSignIn, chatRelays, nativeStatus, rowKind, unavailableReason } from './nativeView.js'
import { addApp, disconnectApp, removeApp, restoreApps, setEnabled, testApp } from './useApps.js'

// 줄의 표지(테스트 id 가 아니다) - 초점을 줄 줄을 훑어 찾는다(앱 id 를 선택자에 끼우지 않는다). 실패한 줄의 첫 단추는 `Try again` 이다
const rowOf = (root, id) => (root ? [...root.querySelectorAll('[data-app-row]')].find((el) => el.dataset.appRow === id) || null : null)
const FIRST_CONTROL = '[role="alert"] button, [data-row-controls] button:not([disabled])'
// 에이전트의 자기 설정에 이미 있는 앱의 상태
const ADDED = ['added', 'plugin', 'elsewhere']
// 자기 설정의 일 `[실패 글의 동사, 도는 동안의 글]`
const ADD = ['add', 'Adding']
const SIGN_IN = ['sign in to', 'Signing in to']
const REMOVE = ['remove', 'Removing']

const lines = (...parts) => parts.filter(Boolean).join('\n')

/**
 * 앱 한 줄. `activity`(도는 일)와 `error`(`ErrorState` 의 속성)는 이름 자리에 선다 · `status` - `{ label, quiet, testId }`, 단추가 이미 말하는 상태는 `quiet` 이고 화면 낭독기만 읽는다 ·
 * `shown` · `divided` - 숨긴 줄이 섞여도 선이 겹치거나 끝에 남지 않게 줄마다 정한다
 */
function AppRow({ id, name, kind, shown, divided, title = name, muted = false, onOpen = null, status = null, activity = null, error = null, errorId, children = null, ...rest }) {
  return (
    <li className={`${divided ? 'border-t border-line ' : ''}flex items-start gap-2 px-4 py-2${shown ? '' : ' hidden'}`} data-app-row={id} data-kind={kind} {...rest}>
      <AppLogo id={id} name={name} size={24} className={`mr-1.5${muted ? ' opacity-50' : ''}`} />
      <div className="flex min-h-7 min-w-0 flex-1 flex-col justify-center text-sm">
        {activity || (error ? <ErrorState short {...error} testId={errorId} /> : (
          <>
            {onOpen
              ? <button type="button" className="max-w-full self-start truncate text-left text-ink hover:underline" title={title} onClick={onOpen} data-testid={`agent-app-open-${id}`}>{name}</button>
              : <span className={`truncate ${muted ? 'text-mut' : 'text-ink'}`} title={title}>{name}</span>}
            {status && <span className={status.quiet ? 'sr-only' : 'truncate text-xs text-mut'} data-testid={status.testId}>{status.label}</span>}
          </>
        ))}
      </div>
      <div className="flex min-h-7 shrink-0 items-center gap-2 empty:hidden" data-row-controls>{children}</div>
    </li>
  )
}

/**
 * agent - 이 에이전트의 Apps 기록(`agentRow`). sections - `agentAppSections` 의 구역. byId - 카탈로그 id 표(연결의 이름).
 * apps - 이 에이전트의 앱과 상태(`useAgentApps` 의 `rows`). onConnect(앱 id) - 그 앱을 잇는다(appConnections). browsing - 카탈로그를 펼쳤다(거짓이면 이 에이전트의 앱만 보인다).
 * connectable - 거짓이면(닿지 않는 에이전트) 줄에 `Connect` 가 없다. empty - 보이는 줄이 하나도 없을 때 서는 것.
 * tools - 창 머리의 ⋯ 자리(DOM 요소). menuItems - 그 메뉴에 함께 서는 항목. onCommand(running) - 공식 명령이 시작했거나 끝났다.
 * native - 에이전트 자기 설정의 앱(useNativeApps 의 반환). null 이면 다리만의 목록이다(옛 서버 · 못 읽음).
 */
export default function AgentAppList({ agent, sections, byId, apps, onConnect, browsing, connectable = true, empty = null, tools = null, menuItems = [], native = null, searching = false, onCommand }) {
  const { askConfirm, notify, askEl } = useAsk()
  const [busy, setBusy] = useState('')            // 쓰는 중인 줄의 앱 id, 목록 전체의 쓰기는 '*'
  const [errors, setErrors] = useState({})        // 앱 id 또는 '*' -> `ErrorState` 의 속성
  const [tests, setTests] = useState({})          // 앱 id -> { running } | { line }
  const [checking, setChecking] = useState(false)
  const [folded, setFolded] = useState({})        // 접은 분류 구역 id -> true
  const groupId = useId()
  const [notice, setNotice] = useState('')        // 쓰기는 됐지만 사람이 알아야 할 한 줄(제공자 쪽 철회)
  const [open, setOpen] = useState(null)          // 창이 열린 카탈로그 앱 `{ app, id }` - id 는 창을 열 때마다 새로 받는다(잇기 창인지 정보 창인지는 지금의 기록이 정한다)
  const openId = useRef(0)                        // 지금 열린 창의 id(닫혀 있으면 0) - 늦게 끝난 잇기가 아직 그 창의 것인지 잰다(끝난 뒤의 상태는 낡은 그림의 것이라 ref 로 읽는다)
  const nextId = useRef(0)
  const rootRef = useRef(null)
  const focusNext = useRef(null)                  // `{ app, kind }` - 그 줄이 그 꼴(connected · available · native)이 되고 단추가 풀린 그림에서 그 줄의 첫 단추로 초점을 준다
  const [adding, setAdding] = useState(null)      // Add 창이 열린 카탈로그 앱 `{ app, id }` - id 는 잇기 창과 같은 셈에서 받는다
  const addId = useRef(0)
  const [command, setCommand] = useState(null)    // 자기 설정의 도는 일 `{ app, label, terminal, onEnd }` - app 은 앱 id 이고 나머지는 AppCommand 의 속성이다
  const agentRef = useRef(agent)                  // 다시 하기는 누른 때의 기록(`revision`)으로 쓴다
  agentRef.current = agent
  const mounted = useRef(false)
  const locked = busy !== ''
  const testing = Object.values(tests).some((t) => t.running)
  const nv = native ? native.view : null
  // Chat 이 이 에이전트를 돌리고 그 Chat 에 다리의 앱을 싣는다(D661 - `chatRelays`: `chat_delivery` 와 Chat 에 닿는가) - 아직 넣지 않은 앱은 자기 설정의 `Add` 가 아니라 다리의 `Connect` 다(`rowKind`)
  const relay = chatRelays(agent)
  const nativeLocked = !!command || (!!native && native.busy !== '')
  const show = (app) => { nextId.current += 1; openId.current = nextId.current; setOpen({ app, id: nextId.current }) }
  const hide = () => { openId.current = 0; setOpen(null) }
  const showAdd = (app) => { nextId.current += 1; addId.current = nextId.current; setAdding({ app, id: nextId.current }) }
  const hideAdd = () => { addId.current = 0; setAdding(null) }
  const fail = (key, error) => setErrors((cur) => ({ ...cur, [key]: error }))

  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  const running = !!command
  useEffect(() => { onCommand(running) }, [running, onCommand])
  const closeSession = (id) => { api.closeTerminal(id).catch(() => {}) }
  const sessionId = command?.terminal?.id
  // 명령이 끝났거나, 사람이 멈췄거나, 앱 창이 닫혔다
  useEffect(() => (sessionId ? () => closeSession(sessionId) : undefined), [sessionId])

  useLayoutEffect(() => {
    const dialog = rootRef.current.closest('[role="dialog"]')
    // 뺀 앱의 줄이 숨었다 - 그 줄에 있던 초점은 창이 받는다
    if (dialog.contains(document.activeElement) && !document.activeElement.checkVisibility()) dialog.focus()
    const next = focusNext.current
    if (!next) return
    const row = rowOf(rootRef.current, next.app)
    // 쓰기가 도는 사이 사람이 이 목록이 연 창이나 글을 치는 칸(검색창)으로 갔으면 그 초점을 빼지 않고 이 옮기기를 버린다 - 열린 창 뒤의 단추로 초점이 빠지면 창의 Tab 가두기가 깨진다
    const at = document.activeElement === document.body ? null : document.activeElement
    const elsewhere = at && at.closest('[role="dialog"]') !== dialog
    if (at && !(row && row.contains(at)) && (elsewhere || at.matches('input, textarea, select, [contenteditable="true"]'))) {
      focusNext.current = null
      return
    }
    const control = row && row.dataset.kind === next.kind ? row.querySelector(FIRST_CONTROL) : null
    if (control) {
      focusNext.current = null
      control.focus({ preventScroll: true })
      return
    }
    // 쓰기가 끝났는데 그 자리가 없다(쓰기 실패로 줄이 그대로다 · 줄째 사라졌다 · 단추가 꺼져 있다) - 기다리지 않는다
    if (!locked && !nativeLocked && !open && !adding) focusNext.current = null
  })

  // 쓰기 하나를 돌린다: 목록을 잠그고, 실패하면 그 줄(또는 목록)에 세운다. `missing` 은 이 판에 없는 일(404)의 한 줄이다
  const run = async (key, doing, call, missing = '') => {
    setBusy(key); setNotice(''); fail(key, null)
    try {
      await call(agentRef.current)
    } catch (e) {
      fail(key, e?.status === 404 && missing ? { title: missing } : { ...appsFailure(e, doing), onRetry: () => run(key, doing, call, missing) })
    } finally {
      setBusy('')
    }
  }
  const titleOf = (conn) => connectionTitle(conn, byId)
  // 제공자의 철회가 안 닿아도 이 PC 의 로그인은 지워졌다 - 서버가 응답의 `warning` 으로 말한다(Remove · Disconnect 둘 다, `app_connections.close`)
  const warn = (title, done) => { if (typeof done?.warning === 'string' && done.warning) setNotice(`${title}: ${done.warning}`) }

  const toggle = (conn, next) => run(conn.app, `turn ${next ? 'on' : 'off'} ${titleOf(conn)}`, (now) => setEnabled(now, conn.app, next))

  const remove = async (conn) => {
    const title = titleOf(conn)
    const hint = conn.credential !== 'none' ? `Removes it from ${agent.name} and deletes its saved sign-in on this computer.` : `Removes it from ${agent.name}.`
    if (!(await askConfirm(`Remove ${title}?`, { hint, confirmLabel: 'Remove', danger: true }))) return
    // 연결을 뺀 줄은 그 앱의 다음 길이 된다 - 자기 설정으로 넣을 수 있는 앱이면 자기 설정 줄이다
    const after = rowKind({ id: conn.app, app: byId.get(conn.app) || null, connection: null }, nv, agent.reachable, relay)
    run(conn.app, `remove ${title}`, async (now) => {
      focusNext.current = { app: conn.app, kind: after === 'native' ? 'native' : 'available' }
      warn(title, await removeApp(now, conn.app))
    })
  }

  const disconnect = async (conn) => {
    const title = titleOf(conn)
    if (!(await askConfirm(`Disconnect ${title}?`, { hint: `Deletes the saved sign-in on this computer. The app stays on ${agent.name}.`, confirmLabel: 'Disconnect', danger: true }))) return
    run(conn.app, `disconnect ${title}`, async (now) => {
      focusNext.current = { app: conn.app, kind: 'connected' }
      warn(title, await disconnectApp(now, conn.app))
    }, 'Disconnect is not available on this version yet')
  }

  const signInFailed = (conn, error) => {
    if (error) focusNext.current = { app: conn.app, kind: 'connected' }
    fail(conn.app, error)
  }

  const restore = async () => {
    if (!(await askConfirm('Restore the previous apps?', { hint: `Replaces the apps on ${agent.name} with the last saved set.`, confirmLabel: 'Restore' }))) return
    run('*', 'restore the previous apps', restoreApps)
  }

  // Test 는 그 앱의 서버를 띄운다 - 사람이 누를 때만, 한 번에 하나씩 돈다(D516). 기록을 바꾸지 않으므로 목록을 잠그지 않는다
  const test = async (conn) => {
    const title = titleOf(conn)
    const result = (next) => setTests((cur) => ({ ...cur, [conn.app]: next }))
    const failed = (failure) => fail(conn.app, { ...failure, onRetry: () => test(conn) })
    fail(conn.app, null)
    result({ running: true })
    try {
      const done = await testApp(agent.id, conn.app)
      result({ line: done.ok ? testLine(done) : '' })
      if (!done.ok) failed({ title: `Couldn't connect ${title}`, detail: done.error })
    } catch (e) {
      result({ line: '' })
      failed(appsFailure(e, `test ${title}`))
    }
  }

  const testable = sections.flatMap((s) => s.rows).map((r) => r.connection).filter((conn) => conn && canTest(conn))
  const supported = !!nv && nv.supported
  const checkable = supported && nv.live.available
  const check = async () => {
    setChecking(true); fail('*', null)
    try {
      if (checkable) await native.check()
      for (const conn of testable) await test(conn)
    } catch (e) {
      fail('*', { ...appsFailure(e, 'check the connections'), onRetry: check })
    } finally {
      setChecking(false)
    }
  }

  // 검색을 시작하면 접은 구역을 모두 편다 - 맞는 줄이 접힌 구역 안에 말없이 숨지 않게(검색 중에도 다시 접을 수 있다)
  useEffect(() => { if (searching) setFolded({}) }, [searching])

  // 잇기 창의 `Connect` - 목록의 잠금을 쥐는 쓰기 하나다. 끝나면(목록은 이미 다시 읽혔다) 결과는 그것을 보낸 창(`id`)의 것이다: 그 창이 아직 열려 있으면 성공에 창을
  // 닫고 그 줄의 첫 단추(로그인 앱이면 Sign in)로 가며, 실패는 그 창이 보이도록 돌려준다. 그 창이 먼저 닫혔으면 지금 열린 다른 창 · 초점은 건드리지 않고 실패는 그 앱의
  // 줄에 세운다
  const connect = async (app, scopes, id) => {
    setBusy(app.id); setNotice(''); fail(app.id, null)
    let failure = null
    try {
      await addApp(addBody(app, [agent.id], scopes))
    } catch (e) {
      failure = appsFailure(e, `connect ${app.name}`)
    } finally {
      setBusy('')
    }
    if (openId.current === id) {
      if (failure) return failure
      focusNext.current = { app: app.id, kind: 'connected' }
      hide()
    } else if (failure) fail(app.id, { ...failure, onRetry: () => connect(app, scopes) })
    return null
  }

  // ── 에이전트 자기 설정의 앱 ──
  // 일 하나를 끝까지 돌린다. 서버가 공식 명령을 열면 그 줄에서 돈다(AppCommand). 실패는 그 줄에 서고 `Try again` 은 같은 일을 처음부터 다시 부른다.
  // `first` - Add 창이 이미 받은 첫 답
  const work = async (app, job, call, first = null) => {
    const [verb, doing] = job
    const now = { app: app.id, label: `${doing} ${app.name}…` }
    const asks = nv.family === 'hermes' && job !== SIGN_IN      // Hermes 는 앱을 넣고 뺄 때 터미널에서 되묻는다(backend/native_apps.py)
    let failure = null
    let added = null
    fail(app.id, null)
    setCommand(now)
    try {
      const { terminal, note, view } = first || await call()
      if (terminal && !mounted.current) return closeSession(terminal.id)      // 답이 오기 전에 앱 창을 닫았다
      if (terminal) {
        const end = await new Promise((onEnd) => { setCommand({ ...now, label: asks ? 'Answer in the terminal' : now.label, terminal, onEnd }) })
        if (end?.ok && job !== REMOVE) native.markSignedIn(app.id)
        if (end && !end.ok) failure = { title: `Couldn't ${verb} ${app.name}`, detail: end.output }
        await native.refresh()
      } else if (note) notify(`Sign in to ${app.name}`, { hint: note })
      added = view?.apps.get(app.id)
    } catch (e) {
      failure = appsFailure(e, `${verb} ${app.name}`)
    }
    if (failure) fail(app.id, { ...failure, onRetry: () => work(app, job, call) })
    focusNext.current = { app: app.id, kind: 'native' }
    setCommand(null)
    if (added && canSignIn(added)) signInTo(app, added)
  }

  const signInTo = (app, n) => (n.signIn.kind === 'note'
    ? notify(`Sign in to ${app.name}`, { hint: n.signIn.note })
    : work(app, SIGN_IN, () => native.signIn(app.id)))

  // Add 창의 `Add` - 그 창이 보일 실패를 돌려준다(성공이면 null 이고 창은 여기서 닫는다). 먼저 닫힌 창의 실패는 그 줄에 선다(잇기 창과 같은 셈)
  const addNative = async (app, options, id) => {
    const call = () => native.add(app.id, options)
    let result
    try {
      result = await call()
    } catch (e) {
      const failure = appsFailure(e, `add ${app.name}`)
      if (addId.current === id) return failure
      fail(app.id, { ...failure, onRetry: () => work(app, ADD, call) })
      return null
    }
    if (addId.current === id) hideAdd()
    work(app, ADD, call, result)
    return null
  }

  const removeNative = async (app) => {
    if (await askConfirm(`Remove ${app.name}?`, { confirmLabel: 'Remove', danger: true })) work(app, REMOVE, () => native.remove(app.id))
  }

  // 창은 늘 지금의 기록을 따른다 - 그 앱의 연결이 있으면 정보 창이다. 창이 열린 사이 생긴 연결도 따른다(먼저 닫은 창의 잇기가 끝났다 · 로그인이 끝났다): 다시 연 잇기 창이
  // 낡은 채 `Connect` 를 또 내밀면 같은 앱을 두 번 더하는 409 가 된다. 이 창이 보낸 `Connect` 를 기다리는 동안만 잇기 창 그대로다(창이 스스로 정한다 - 곧 목록이 닫는다)
  const openConnection = open ? agent.connections.find((c) => c.app === open.app.id && c.source !== 'custom') || null : null
  const groupError = errors['*'] || (supported && nv.live.error && { title: "Couldn't check the connections", detail: nv.live.error, onRetry: check })

  // 다리의 경고는 다리로 이은 앱의 것이다 - 이은 앱도 이을 자리도 없으면 말하지 않는다
  const bridged = agent.connections.length > 0 || (connectable && !supported)
  const about = lines(
    ...(bridged ? agent.warnings : []),
    supported && nv.isolation && `Isolated runs ${nv.isolation === 'strips' ? "don't load" : 'also load'} these apps`,
    agent.registeredMcp.length > 0 && `MCP servers: ${agent.registeredMcp.join(', ')}`,
  )
  const menu = [
    (checkable || testable.length > 0) && { id: 'check', label: 'Check connections', disabled: checking || testing || nativeLocked, testId: 'agent-apps-check', onSelect: check },
    ...menuItems,
    agent.canRestore && { id: 'restore', label: 'Restore previous', disabled: locked, testId: `installed-restore-${agent.id}`, onSelect: restore },
    about && { id: 'about', label: 'About these apps', testId: 'agent-apps-about', onSelect: () => notify('About these apps', { hint: about }) },
    // 상표 귀속 - 로고가 서는 이 창에서 공식 전문(Vercel 지침은 줄이지 말라고 한다)을 연다
    { id: 'trademarks', label: 'Trademark notices', testId: 'agent-apps-trademarks', onSelect: () => notify('Trademark notices', { hint: TRADEMARK_NOTICES.join(' ') }) },
  ].filter(Boolean)

  const listed = new Map(apps.map((app) => [app.id, app]))
  const onAgent = (r) => r.connection || listed.has(r.id) || errors[r.id] || ADDED.includes(nv?.apps.get(r.id)?.state)
  const groups = sections.map((s) => {
    const rows = s.rows.map((r) => ({ ...r, shown: command?.app === r.id || (r.shown && (browsing || onAgent(r))) }))
    return { ...s, rows, shown: rows.some((r) => r.shown) }
  })
  const firstShown = groups.findIndex((s) => s.shown)

  const connectionRow = (conn, app, place) => {
    const name = titleOf(conn)
    const key = `${agent.id}-${conn.app}`
    const works = worksIn(conn.surfaces, agent.surfaces)
    const ran = tests[conn.app]
    const state = stateView(conn)
    const said = !conn.enabled || conn.state === 'connected' || needsSignIn(conn)
    const more = [
      canTest(conn) && { id: 'test', label: 'Test', disabled: locked || testing || checking, testId: `installed-test-${key}`, onSelect: () => test(conn) },
      canDisconnect(conn) && { id: 'disconnect', label: 'Disconnect', disabled: locked, testId: `installed-disconnect-${key}`, onSelect: () => disconnect(conn) },
    ].filter(Boolean)
    return (
      <AppRow key={conn.app} {...place} id={conn.app} name={name} kind="connected" data-testid={`installed-row-${key}`} data-state={conn.state} data-enabled={String(conn.enabled)}
        title={lines(name, works?.text, ...(works?.reasons || []).map((r) => `${r.place}: ${r.text}`))} onOpen={app && (() => show(app))}
        activity={ran?.running ? <ActivityIndicator live label={`Testing ${name}…`} /> : place.activity} error={errors[conn.app] || place.error} errorId="installed-error"
        status={ran?.line ? { label: ran.line, testId: 'installed-test-result' }
          : works?.tone === 'warn' ? { label: works.text, testId: 'installed-works-in' }
            : { label: state.label, quiet: said, testId: 'installed-state' }}>
        {needsSignIn(conn) && !place.error && <SignInFlow agent={agent} conn={conn} failed={!!errors[conn.app]} onFailure={(error) => signInFailed(conn, error)} />}
        <MoreButton items={more} label={`More for ${name}`} testId={`installed-more-${key}`} />
        <Switch checked={conn.enabled} onChange={(next) => toggle(conn, next)} disabled={locked || (!agent.reachable && !conn.enabled)}
          aria-label={`${name} on ${agent.name}`} testId={`installed-switch-${key}`} />
        <IconButton label={`Remove ${name}`} icon={IconTrash} danger disabled={locked} onClick={() => remove(conn)} data-testid={`installed-remove-${key}`} />
      </AppRow>
    )
  }

  const nativeRow = (app, place) => {
    const n = nv.apps.get(app.id)
    const marked = native.signedIn(app.id)
    const signIn = canSignIn(n, marked)
    const status = nativeStatus(n, agent.name, marked)
    const now = command?.app === app.id ? command : null
    const broken = n.status === 'failed' && !marked
    const error = errors[app.id]
      || (broken && { title: `Couldn't connect ${app.name}`, detail: n.detail, onRetry: signIn ? () => signInTo(app, n) : checkable ? check : null })
      || place.error
    return (
      <AppRow key={app.id} {...place} id={app.id} name={app.name} kind="native" data-testid={`native-row-${app.id}`} data-state={n.state} title={app.description || app.name}
        activity={now ? <AppCommand {...now} /> : place.activity} error={error} errorId="native-error"
        status={status && { label: status.label, quiet: n.state === 'added' && !['disabled', 'pending'].includes(n.status), testId: 'native-status' }}>
        {!now && (
          <>
            {!listed.has(app.id) && !error && n.state === 'available' && (
              <Button size="sm" disabled={nativeLocked || !n.add} onClick={() => showAdd(app)} aria-label={`Add ${app.name}`} data-testid={`native-add-${app.id}`}>Add</Button>
            )}
            {!error && signIn && (
              <Button size="sm" disabled={nativeLocked} onClick={() => signInTo(app, n)} aria-label={`Sign in to ${app.name}`} data-testid={`native-sign-in-${app.id}`}>Sign in</Button>
            )}
            {n.state === 'added' && n.remove && (
              <IconButton label={`Remove ${app.name}`} icon={IconTrash} danger disabled={nativeLocked} onClick={() => removeNative(app)} data-testid={`native-remove-${app.id}`} />
            )}
          </>
        )}
      </AppRow>
    )
  }

  // 잇기 전의 앱 - 막힌 앱은 `Connect` 가 꺼지고 까닭이 툴팁에 있다. 다리에 붙을 수 없는 앱(`needsSetting` - D661 5 의 Supabase)은 `Connect` 대신 그 까닭 한 줄이다
  const availableRow = (app, place) => (
    <AppRow key={app.id} {...place} id={app.id} name={app.name} kind="available" data-testid={`agent-app-row-${app.id}`} title={app.description || app.name} onOpen={() => show(app)}
      error={errors[app.id] || place.error} errorId="agent-app-error" status={app.needsSetting ? { label: app.needsSetting, testId: `agent-app-needs-setting-${app.id}` } : null}>
      {connectable && !app.needsSetting && !errors[app.id] && !listed.has(app.id) && (
        <Button size="sm" disabled={locked || !app.available} onClick={() => show(app)} title={app.available ? undefined : app.unavailableReason || 'Not available yet'}
          aria-label={`Connect ${app.name}`} data-testid={`agent-app-connect-${app.id}`}>Connect</Button>
      )}
    </AppRow>
  )

  const connectAgain = ({ id, name }) => run(id, `connect ${name}`, async () => {
    await onConnect(id)
    await native?.refresh()
    focusNext.current = { app: id, kind: supported ? 'native' : 'connected' }
  })
  // Connect Apps 에서 시작한 연결도 그 앱의 줄에 보인다
  const attemptOf = (app) => {
    if (app?.state === 'connecting') return { activity: <ActivityIndicator live label={`Connecting ${app.name}…`} /> }
    if (app?.state === 'failed') return { error: { title: app.reason, onRetry: () => connectAgain(app) } }
    return null
  }

  const rowFor = (r, place) => {
    switch (rowKind(r, nv, agent.reachable, relay)) {
      case 'connection': return connectionRow(r.connection, r.app, place)
      case 'native': return nativeRow(r.app, place)
      case 'bridge': return availableRow(r.app, place)
      default: return (
        <AppRow key={r.id} {...place} id={r.id} name={r.app.name} kind="none" muted data-testid={`agent-app-unavailable-${r.id}`} title={unavailableReason(r, nv, agent)}
          status={{ label: 'Not available', quiet: true }} />
      )
    }
  }

  return (
    <div ref={rootRef} data-testid={`installed-agent-${agent.id}`} data-agent={agent.id}>
      {tools && createPortal(
        <>
          {checking && <ActivityIndicator live label="Checking…" className="text-sm text-mut" />}
          <MoreButton items={menu} testId="agent-apps-menu" />
        </>, tools)}
      {groupError && <ErrorState short {...groupError} className="border-b border-line px-4 py-2" testId="installed-group-error" />}
      {groups.map((s, i) => {
        const firstRow = s.rows.findIndex((r) => r.shown)
        const unfolded = !browsing || !folded[s.id]
        return (
          <div key={s.id} className={`${i > firstShown ? 'border-t border-line' : ''}${s.shown ? '' : ' hidden'}`} data-testid={`agent-apps-section-${s.id}`}>
            {browsing && (
              <GroupHead title={s.label} open={unfolded} controls={`${groupId}-${s.id}`} onToggle={() => setFolded((cur) => ({ ...cur, [s.id]: unfolded }))} />
            )}
            <ul id={`${groupId}-${s.id}`} className={!unfolded ? 'hidden' : browsing ? 'border-t border-line' : undefined}>
              {s.rows.map((r, j) => rowFor(r, { ...attemptOf(listed.get(r.id)), shown: r.shown, divided: r.shown && j > firstRow }))}
            </ul>
          </div>
        )
      })}
      {firstShown < 0 && empty}
      {notice && <p className="border-t border-line px-4 py-2 text-xs text-warn" role="status" data-testid="installed-notice">{notice}</p>}
      {open && (
        <ConnectAppDialog key={open.id} app={open.app.needsSetting ? { ...open.app, available: false, unavailableReason: open.app.needsSetting } : open.app}
          agent={agent} connection={openConnection} locked={locked} onClose={hide}
          onConnect={(scopes) => connect(open.app, scopes, open.id)} />
      )}
      {adding && nv && nv.apps.has(adding.app.id) && (
        <NativeAddDialog key={adding.id} app={adding.app} native={nv.apps.get(adding.app.id)} agentName={agent.name} route={nv.route} locked={nativeLocked}
          onClose={hideAdd} onAdd={(options) => addNative(adding.app, options, adding.id)} />
      )}
      {askEl}
    </div>
  )
}

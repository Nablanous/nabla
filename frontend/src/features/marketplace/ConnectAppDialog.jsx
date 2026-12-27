// 앱 하나를 이 에이전트에 잇는 창 - Agent Hub › 에이전트 상세 › Apps 목록(AgentAppList)의 `Connect` 와 아직 없는 앱의 이름이 연다. 이미 더해진 앱의 이름을 누르면
// 같은 창이 정보만 보인다(`connection` 이 있으면 잇기 칸 대신 그 연결의 상태 한 줄과 `Close`). 창은 늘 지금의 기록을 따른다: 창이 열린 사이 그 앱이 더해지면
// (먼저 닫은 창의 잇기가 끝났다) 정보 창이 되고 사라진 칸에 있던 초점은 `Close` 가 받는다. 이 창이 보낸 `Connect` 를 기다리는 동안만 잇기 창 그대로다(곧 목록이 닫는다).
// 보이는 것: 하는 일 · 공식 문서 · 확인한 날 · 전송(원격 / 이 PC 의 프로그램) · 필요한 자격 · 접근 · 로컬 앱의 공식 설치 명령(복사 단추만 - Nabla 는 아무것도 설치하지 않는다) ·
// 알아 둘 것. 잇기 전에는 이 에이전트에 붙는 경고(셸이 앱 토큰을 읽을 수 있다 따위)와, 범위(`scopes`)를 선언한 앱의 `Access`(기본 범위가 미리 골라져 있고 `Change` 로 목록을 연다)가 더 선다.
// `Connect` 는 이 에이전트 하나에 연결 기록을 만든다 - 그 쓰기는 목록(AgentAppList)이 맡는다(`onConnect`): 목록의 잠금 하나를 지나므로 다른 줄의 쓰기가 나가 있는
// 동안(`locked`)은 꺼지고, 보낸 뒤에는 이 창을 닫아도 목록이 잠긴 채 끝을 기다린다. 결과는 이 창이 아직 열려 있을 때만 이 창에 온다(성공이면 목록이 닫는다).
// 로그인은 여기서 열지 않는다: 로그인이 필요한 앱은 목록의 그 줄에 `Sign in` 이 서고 그 흐름은 connect/SignInFlow 가 맡는다. 막힌 앱(`Unavailable`)은 이유가 맨 위에 있고
// `Connect` 가 꺼진다. 닿지 않는 에이전트의 목록에서 연 창도 정보 창이다 - 왜 잇지 못하는지 한 줄이 맨 위에 서고 `Close` 뿐이다.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import IconButton from '../../components/IconButton.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import Switch from '../../components/Switch.jsx'
import { IconCheck, IconCopy } from '../../components/icons.jsx'
import { ErrorState } from '../../components/ui/index.js'
import AppLogo from './AppLogo.jsx'
import { accessChips, hostOf, reasonOf, scopeLabel, scopesOk, stateView, toggleScope } from './catalogView.js'

function Fact({ label, children, testId }) {
  return (
    <>
      <dt className="text-mut">{label}</dt>
      <dd className="min-w-0 text-ink" data-testid={testId}>{children}</dd>
    </>
  )
}

/** 범위를 선언한 앱의 `Access` - 고른 범위의 이름(넷까지)과 개수, `Change` 로 여는 목록. 적어도 하나는 남아야 `Connect` 가 켜진다(`scopesOk`). */
function AccessChooser({ app, scopes, onChange }) {
  const [open, setOpen] = useState(false)
  return (
    <section data-testid="connect-app-access">
      <div className="mb-2 flex items-center gap-2">
        <h3 className="text-xs font-medium text-mut">Access</h3>
        <span className="text-xs tabular-nums text-mut" data-testid="connect-app-access-count">{scopes.length} of {app.scopes.length}</span>
        <button type="button" className="btn-ghost btn-sm ml-auto" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {open ? 'Hide' : 'Change'}
        </button>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {scopes.slice(0, 4).map((s) => <span key={s} className="chip" title={s}>{scopeLabel(s)}</span>)}
        {scopes.length > 4 && <span className="chip">+{scopes.length - 4}</span>}
        {!scopes.length && <span className="text-xs text-err">Choose at least one</span>}
      </div>
      {open && (
        <ul className="mt-2 max-h-44 divide-y divide-line overflow-y-auto rounded-md border border-line" data-testid="connect-app-scopes">
          {app.scopes.map((s) => (
            <li key={s}>
              <label className="flex cursor-pointer items-center gap-2.5 px-3 py-1.5 text-sm text-ink hover:bg-hover" title={s}>
                <span className="flex-1 truncate">{scopeLabel(s)}</span>
                <Switch checked={scopes.includes(s)} onChange={() => onChange(toggleScope(app, scopes, s))} />
              </label>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/** 공식 설치 명령 - 글 그대로와 복사 단추. 클립보드 권한이 없으면 글을 직접 골라 복사한다. */
function InstallCommand({ command }) {
  const [copied, setCopied] = useState(false)
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(command)
      setCopied(true)
      clearTimeout(timer.current)
      timer.current = setTimeout(() => setCopied(false), 1500)
    } catch { /* 클립보드 권한이 없으면 글을 직접 골라 복사한다 */ }
  }
  return (
    <div className="mt-2 flex items-center gap-2">
      <code className="min-w-0 flex-1 overflow-x-auto whitespace-pre rounded-md border border-line bg-panel2 px-3 py-2 font-mono text-xs text-ink" data-testid="connect-app-install-command">{command}</code>
      <IconButton label={copied ? 'Copied' : 'Copy command'} icon={copied ? IconCheck : IconCopy} size="md" onClick={copy} />
    </div>
  )
}

/**
 * app - 카탈로그 앱(`appRow`). agent - 이 에이전트의 Apps 기록(`agentRow`). connection - 이 앱의 지금 연결(이 에이전트에 있으면), 아니면 null - 있으면 정보만 보인다.
 * locked - 목록의 쓰기가 나가 있다(이 창이 보낸 것이든 다른 줄의 것이든) - 그동안 `Connect` 는 꺼진다.
 * onConnect(scopes) - 목록이 쓰기를 돌리고 이 창이 보일 실패(`appsFailure`)를 돌려준다(성공이면 null - 창을 닫는 것은 목록이다). 실패하면 창이 열린 채 한 줄로 말한다.
 */
export default function ConnectAppDialog({ app, agent, connection = null, locked = false, onClose, onConnect }) {
  const [scopes, setScopes] = useState(() => app.defaultScopes.filter((s) => app.scopes.includes(s)))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  // 이 창이 보낸 `Connect` 를 기다리는 동안은 그 연결이 먼저 읽혀도 잇기 창 그대로다(성공하면 목록이 곧 닫는다). 그 밖에는 지금의 연결을 따른다
  const shown = busy ? null : connection
  // 닿지 않는 에이전트의 목록에서 연 창은 정보만 보인다 - 잇기 칸도 `Connect` 도 없고 이유 한 줄이 선다
  const blocked = !agent.reachable
  const connecting = !shown && !blocked
  const ready = app.available && agent.reachable && scopesOk(app, scopes)
  const state = shown ? stateView(shown) : null
  // 접근 칩 - 더해진 앱은 그 연결이 받은 범위, 아직 없는 앱은 기본 접근(범위를 고르는 앱은 아래 `Access` 가 대신한다)
  const chips = shown && shown.scopes.length ? shown.scopes.map(scopeLabel) : accessChips(app)
  const title = connecting ? `Connect ${app.name}` : app.name
  // 잇기 창이 정보 창으로 바뀌면 사라진 칸(`Change` · 범위 · `Connect`)에 있던 초점을 창 안의 `Close` 가 받는다 - BODY 로 떨어지면 창의 Tab 가두기가 닿지 않는다
  const closeRef = useRef(null)
  const wasConnecting = useRef(connecting)
  useLayoutEffect(() => {
    const at = document.activeElement
    if (wasConnecting.current && !connecting && (!at || at === document.body || at === document.documentElement)) closeRef.current?.focus({ preventScroll: true })
    wasConnecting.current = connecting
  })
  // 꺼진 까닭 - 막힌 앱이면 그 이유, 다른 줄의 쓰기를 기다리는 중이면 그 말(이 창이 보낸 쓰기는 `aria-busy` 가 말한다)
  const why = !app.available ? app.unavailableReason || 'Not available yet' : locked && !busy ? 'Wait until the change on this agent is saved' : undefined

  const submit = async () => {
    if (!ready || locked || busy) return
    setBusy(true); setError(null)
    let failure = null
    try {
      failure = await onConnect(scopes)
    } finally {
      // 성공이면 목록이 이 창을 닫았다. 끝나기 전에 닫힌 창이면 실패는 목록이 그 앱의 줄에 세운다
      if (alive.current) setBusy(false)
    }
    if (alive.current && failure) setError(failure)
  }

  return (
    <Modal portal onClose={onClose} label={title} size="md" padded boxTestId="connect-app" className="flex max-h-[88vh] flex-col">
      <ModalHeader title={title} onClose={onClose} />
      <div className="min-h-0 space-y-5 overflow-y-auto" data-app={app.id}>
        {!app.available && (
          <p className="text-sm text-ink" data-testid="connect-app-unavailable">{app.unavailableReason || 'This app is not available yet'}</p>
        )}
        {blocked && !shown && (
          <p className="text-sm text-ink" data-testid="connect-app-blocked">{reasonOf(agent)}</p>
        )}
        <div className="flex items-start gap-3">
          <AppLogo id={app.id} name={app.name} size={32} />
          <div className="min-w-0 flex-1">
            <p className="text-sm text-ink">{app.description}</p>
            {app.preview && <p className="mt-1"><span className="chip chip-warn">Developer preview</span></p>}
          </div>
        </div>
        {state && (
          <p className={`text-sm ${state.tone === 'err' ? 'text-err' : 'text-ink'}`} data-testid="connect-app-state">{state.label} on {agent.name}</p>
        )}
        <dl className="grid grid-cols-[130px_minmax(0,1fr)] gap-x-4 gap-y-3 text-sm">
          {app.category && <Fact label="Category" testId="connect-app-category">{app.category}</Fact>}
          {app.docsUrl && (
            <Fact label="Official docs" testId="connect-app-docs">
              <a href={app.docsUrl} target="_blank" rel="noreferrer" className="link-btn">{hostOf(app.docsUrl) || app.docsUrl}</a>
            </Fact>
          )}
          {app.verifiedAt && <Fact label="Checked" testId="connect-app-checked">{app.verifiedAt}</Fact>}
          <Fact label="Type" testId="connect-app-type">{app.local ? 'Program on this computer' : 'Remote server'}</Fact>
          <Fact label="Needs credentials" testId="connect-app-needs">{app.needs || (app.needsSignIn ? 'Sign-in' : 'None')}</Fact>
          {!(connecting && app.scopes.length) && chips.length > 0 && (
            <Fact label="Access" testId="connect-app-access-chips">
              <span className="flex flex-wrap gap-1.5">{chips.map((c) => <span key={c} className="chip">{c}</span>)}</span>
            </Fact>
          )}
        </dl>
        {app.installCommand && (
          <section data-testid="connect-app-install">
            <h3 className="text-sm font-medium text-ink">Install</h3>
            <p className="mt-1 text-xs text-mut">Run this in your terminal</p>
            <InstallCommand command={app.installCommand} />
          </section>
        )}
        {app.notes.length > 0 && (
          <section data-testid="connect-app-notes">
            <h3 className="text-sm font-medium text-ink">Good to know</h3>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-mut">
              {app.notes.map((note) => <li key={note}>{note}</li>)}
            </ul>
          </section>
        )}
        {connecting && agent.warnings.length > 0 && (
          <ul className="space-y-1" data-testid="connect-app-warnings">
            {agent.warnings.map((w) => (
              <li key={w} className="text-xs text-mut">{w}</li>
            ))}
          </ul>
        )}
        {connecting && app.scopes.length > 0 && <AccessChooser app={app} scopes={scopes} onChange={setScopes} />}
        {connecting && app.needsSignIn && <p className="text-xs text-mut" data-testid="connect-app-next">After connecting, sign in from this app's row</p>}
      </div>
      {error && <ErrorState short {...error} className="mt-3" testId="connect-app-error" />}
      <ModalActions>
        {connecting ? (
          <>
            <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
            <button type="button" className="btn-primary btn-lg" disabled={!ready || locked || busy} aria-busy={busy} onClick={submit} data-testid="connect-app-confirm"
              title={why}>{error ? 'Try again' : 'Connect'}</button>
          </>
        ) : (
          <button ref={closeRef} type="button" className="btn-secondary" onClick={onClose} data-testid="connect-app-close">Close</button>
        )}
      </ModalActions>
    </Modal>
  )
}

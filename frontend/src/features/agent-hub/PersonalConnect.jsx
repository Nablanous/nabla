// MCP 개인 에이전트 창 - 클라우드 개인 에이전트(Grok Bot · dot · Muse)를 열쇠 없이 OAuth 로 잇는다.
// 카드 · `Add agent ▾` 의 Personal Agents 묶음 · PersonalAgentDetail 의 Connect 단추가 모두 이 창을 연다.
// 원격 MCP 게이트웨이(`https://mcp.nablanous.com/mcp` 또는 이 PC 의 활성 원격 MCP 주소)에 OAuth 2.1(DCR · PKCE · Google 로그인)로
// 바로 연결하므로 새 연결 열쇠 발급 · 수동 등록 · CLI 명령 절차가 필요 없다(승인 시 서버가 개인 에이전트를 자동 등록한다).
// 예전에 발급해 둔 정적 열쇠가 남아 있는 경우에만 접힌 `Legacy connection key` 에서 회전하거나 바닥의 `Disconnect legacy key` 로 회수할 수 있다.
// 그 연결이 낸 앱 연결 요청은 있을 때만 목록이 선다(RequestsFrom).
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import { useAsk } from '../../components/AskBox.jsx'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import { IconCheck, IconCopy, IconX } from '../../components/icons.jsx'
import IconButton from '../../components/IconButton.jsx'
import Modal from '../../components/Modal.jsx'
import StateWord from '../../components/StateWord.jsx'
import McpOAuthConnect from '../../components/mcp/McpOAuthConnect.jsx'
import { isConfiguredMcpUrl, quickAppForBot, resolveMcpUrl } from '../../components/mcp/mcpApps.js'
import { assistantCheckState } from '../../lib/assistantChecks.js'
import { errorText } from '../../lib/errorText.js'
import { fmtClock, relTime } from '../../lib/format.js'
import { refreshPersonalAgents } from '../../lib/liveData.js'
import { FALLBACK_NAME, personalCard } from '../../lib/personalAgent.js'
import { intervalWhileVisible } from '../../lib/visiblePoll.js'
import RequestsFrom from '../marketplace/RequestsFrom.jsx'
import { useAppsAgents, useAppsById } from '../marketplace/useApps.js'
import PersonalLogo from './PersonalLogo.jsx'
import { ConnectCheckStep } from './PersonalChecks.jsx'
import { BOTS } from './connect/connectModel.js'
import ThisComputer from './connect/ThisComputer.jsx'
import { checkDataOf, connectPhase, connectionState, contactWord, hostedContactOf, lastContactOf, oauthReady, stateLine } from './personalServices.js'

// 호스팅 OAuth 연결을 막는 실제 로컬 오류 상태만 상단에 짧게 보인다
const BLOCKING_STATES = new Set(['revoked', 'no_tenant', 'reporting_off'])

/**
 * service - CLOUD_SERVICES 의 한 편. live - usePersonalConnections() 의 결과. row - 개인 에이전트 개요의 줄(그 연결의 것이 있으면).
 * rowKnown - 개요를 읽었는가.
 * onClose - 창 닫기.
 */
export default function PersonalConnect({ service, live, row = null, rowKnown = true, onClose }) {
  const connection = live.connections?.[service.connection] || null
  const known = Boolean(live.connections)
  const key = connection ? live.keys?.[service.connection] : null
  const revoked = Boolean(connection?.revoked_at) || row?.status === 'revoked'
  const state = connectionState(service, { row, connection, key, known, remote: live.remote, rowsKnown: rowKnown })
  const access = live.remote?.access?.[service.connection] || null
  const lastContactAt = lastContactOf({ row, service, live, matchService: true })
  const hosted = Boolean(hostedContactOf({ row, service, live, matchService: true }))
  const botOauthReady = oauthReady(live.remote, service.connection)
  const named = row ? personalCard(row).name : FALLBACK_NAME
  const name = named !== FALLBACK_NAME ? named : service.name
  const guide = BOTS.find((b) => b.id === service.id) || null
  const quickApp = useMemo(() => quickAppForBot(service.id), [service.id])
  const mcpUrl = useMemo(() => resolveMcpUrl(live.remote), [live.remote])
  const configured = useMemo(() => isConfiguredMcpUrl(live.remote), [live.remote])
  const [started, setStarted] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState(null)
  const [freshKey, setFreshKey] = useState(false)
  const [copiedKey, setCopiedKey] = useState(false)
  const [copyErr, setCopyErr] = useState('')
  const keyRef = useRef(null)
  const keyWork = useRef(false)
  const alive = useRef(true)
  const copyTimer = useRef(null)
  const pollingRef = useRef(false)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; keyRef.current = null; clearTimeout(copyTimer.current) }
  }, [])
  const close = () => { if (!keyWork.current) onClose() }

  const phase = connectPhase({ state, lastContactAt, hosted, started, revoked, reconnect: Boolean(access?.reconnect) })
  const checkState = assistantCheckState(checkDataOf({ row, service, live, matchService: true }))
  const shouldPoll = phase === 'waiting' || (phase === 'connected' && checkState.needsSetup)
  const { askConfirm, askEl } = useAsk()
  const byApp = useAppsById()
  const agents = useAppsAgents(true)
  const line = BLOCKING_STATES.has(state) ? stateLine(state) : null

  const run = async (what, doing, work) => {
    setBusy(what); setError(null)
    try { await work() } catch (e) { setError(errorText(e, { doing })) } finally { setBusy('') }
  }
  const reread = () => Promise.all([live.refresh(), refreshPersonalAgents()])
  const rereadRef = useRef(reread)
  rereadRef.current = reread
  // 연결 직후의 첫 호출과 첫 정기 확인이 올 때까지 3초마다 확인한다(창이 다시 보이면 즉시 확인)
  useEffect(() => {
    if (!shouldPoll) return undefined
    return intervalWhileVisible(() => {
      if (pollingRef.current) return
      pollingRef.current = true
      Promise.resolve(rereadRef.current()).catch(() => {}).finally(() => { pollingRef.current = false })
    }, 3000)
  }, [shouldPoll])

  const rotateLegacyKey = async () => {
    const ok = await askConfirm('Rotate this legacy key?', {
      hint: 'The current key stops working on the next request.',
      confirmLabel: 'Rotate',
      danger: true,
    })
    if (!ok) return
    keyWork.current = true
    try {
      await run('rotate', 'rotate the legacy key', async () => {
        const res = await api.rotateConnectionKey(service.connection)
        if (!alive.current) return
        keyRef.current = typeof res?.key === 'string' ? res.key : null
        setFreshKey(Boolean(keyRef.current))
        setCopiedKey(false)
        setCopyErr('')
        await reread()
      })
    } finally {
      keyWork.current = false
    }
  }
  const copyLegacyKey = async () => {
    if (!keyRef.current) return
    try {
      await navigator.clipboard.writeText(keyRef.current)
      setCopyErr('')
      setCopiedKey(true)
      clearTimeout(copyTimer.current)
      copyTimer.current = setTimeout(() => setCopiedKey(false), 1600)
    } catch {
      setCopyErr('Could not copy the key. Try Copy key again.')
    }
  }
  const hideLegacyKey = () => { keyRef.current = null; setFreshKey(false); setCopiedKey(false); setCopyErr('') }

  const disconnectLegacyKey = async () => {
    const ok = await askConfirm(`Disconnect legacy key for ${name}?`, {
      hint: botOauthReady
        ? 'The old key stops working right away. OAuth sign-in keeps working.'
        : 'The old key stops working right away. Reconnect with OAuth afterward.',
      confirmLabel: 'Disconnect key',
      danger: true,
    })
    if (!ok) return
    await run('disconnect', 'disconnect the legacy key', async () => {
      await api.revokeConnectionKey(service.connection)
      hideLegacyKey()
      await reread()
    })
  }
  const check = () => {
    if (!revoked) setStarted(true)
    return run('check', 'check the connection', reread)
  }
  const keyAt = key?.rotated_at || key?.issued_at
  const headerTone = phase === 'connected' ? 'ok' : phase === 'revoked' ? 'err' : phase === 'reconnect' ? 'warn' : 'idle'
  const headerLabel = phase === 'connected' ? 'Connected'
    : phase === 'revoked' ? 'Revoked'
      : phase === 'reconnect' ? 'Reconnect required'
        : phase === 'waiting' && !lastContactAt ? 'No contact yet'
          : 'Not connected'

  return (<>
    <Modal onClose={close} label={name} boxTestId="personal-connect" size="md" padded className="max-h-[88vh] overflow-y-auto">
      <div className="flex items-center gap-3 mb-4 min-w-0">
        <PersonalLogo id={service.id} size={32} />
        <h2 className="text-base font-medium text-ink break-words min-w-0">{name}</h2>
        <StateWord tone={headerTone} className="shrink-0" data-testid="connect-lamp" data-state={state} data-on={phase === 'connected' ? 'true' : 'false'}>
          {headerLabel}
        </StateWord>
        <div className="flex-1" />
        <IconButton label="Close" icon={IconX} size="md" onClick={close} disabled={Boolean(busy)} className="shrink-0" />
      </div>

      <div className="space-y-4">
        {line && (
          <div className="text-xs text-warn" data-testid="connect-status" role="status">
            <p data-testid="connect-status-line" data-state={state}>{line}</p>
          </div>
        )}

        {phase === 'waiting' && (
          <div className="rounded-md border border-line bg-panel2 px-3 py-2" data-testid="connect-waiting">
            <ActivityIndicator live label={`Waiting for ${name} to call Nabla`} className="text-xs text-dim" />
          </div>
        )}

        {phase === 'connected' && (
          <div className="rounded-md border border-line bg-panel2 px-3 py-2 space-y-2" data-testid="connect-verified" role="status">
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
              <StateWord tone="ok" className="text-xs">Connected</StateWord>
              <span className="text-xs text-mut" title={fmtClock(lastContactAt)}>{contactWord(lastContactAt)}</span>
            </div>
            <ConnectCheckStep check={checkState} serviceId={service.id} testIdPrefix="connect-check" />
          </div>
        )}

        {!revoked && !configured && <ThisComputer className="flex items-center gap-4 border-y border-line py-3" onLeave={onClose} />}

        {/* 이 호스트에 OAuth 가 없다는 것만 따로 말한다 - 호스팅 주소의 Google 로그인은 아래 단계가 이미 말한다 */}
        {!revoked && !botOauthReady && configured && (
          <p className="text-xs text-dim" data-testid="connect-oauth-note">OAuth is not set up for this bot on this host.</p>
        )}

        {revoked ? (
          <div className="space-y-1.5" data-testid="connect-url-field">
            <div className="group-label">MCP URL</div>
            <div className="flex items-center gap-1.5 rounded-md border border-line bg-panel2 px-2.5 min-w-0">
              <code className="flex-1 min-w-0 break-all font-mono text-xs text-ink py-1.5 select-all" data-testid="connect-url">{mcpUrl}</code>
            </div>
          </div>
        ) : (
          <McpOAuthConnect
            app={quickApp}
            mcpUrl={mcpUrl}
            configured={configured}
            appLabel={guide?.app || null}
            steps={guide?.steps || null}
            warn={guide?.warn || null}
            unverified={null}
            onStart={() => setStarted(true)}
            urlFieldTestId="connect-url-field"
            urlTestId="connect-url"
            stepsTestId="connect-steps"
            warnTestId="connect-warn"
            actionTestId="connect-primary-action"
            messageTestId="connect-message"
            verifyTestId="connect-verify-message"
          />
        )}

        {(key || freshKey) && !revoked && (
          <CollapsibleGroup title="Legacy connection key" defaultOpen={freshKey} testId="connect-legacy-key">
            <div className="space-y-2 px-4 py-3">
              {freshKey ? (
                <div className="space-y-1.5" data-testid="connect-key-reveal">
                  <div className="flex items-center gap-2 flex-wrap">
                    <button type="button" className="btn-primary btn-sm" onClick={copyLegacyKey} data-testid="connect-copy-key">
                      {copiedKey ? <IconCheck size={12} /> : <IconCopy size={12} />}
                      {copiedKey ? 'Copied' : 'Copy key'}
                    </button>
                    <button type="button" className="btn-ghost btn-sm" onClick={hideLegacyKey} data-testid="connect-hide-key">Done</button>
                  </div>
                  <p className="text-xs text-dim">Copy it now, it is shown only once</p>
                  {copyErr && <p className="text-xs text-err" role="alert" data-testid="connect-copy-error">{copyErr}</p>}
                </div>
              ) : (
                <div className="flex items-center gap-2 flex-wrap">
                  {keyAt && (
                    <span className="text-xs text-mut" title={fmtClock(keyAt)} data-testid="connect-key-status">
                      {key.rotated_at ? 'Rotated' : 'Created'} {relTime(keyAt)}
                    </span>
                  )}
                  <button type="button" className="btn-secondary btn-sm" onClick={rotateLegacyKey} disabled={Boolean(busy)}
                    aria-busy={busy === 'rotate' || undefined} data-testid="connect-rotate-key">
                    Rotate key
                  </button>
                </div>
              )}
            </div>
          </CollapsibleGroup>
        )}

        {error && <p className="text-xs text-err" role="alert" data-testid="connect-error">{error.line}</p>}

        <RequestsFrom from={{ kind: 'connection', id: service.connection }} byApp={byApp} agentRows={agents.rows} quiet testId="personal-agent-apps-requests" />
      </div>

      <div className="flex items-center gap-2 mt-5">
        <button type="button" className="btn-secondary btn-sm" onClick={check} disabled={Boolean(busy)} aria-busy={busy === 'check' || undefined} data-testid="connect-check">
          Check connection
        </button>
        <div className="flex-1" />
        {key && !revoked && (
          <button type="button" className="btn-ghost btn-sm" onClick={disconnectLegacyKey} disabled={Boolean(busy)} data-testid="connect-disconnect">
            Disconnect legacy key
          </button>
        )}
        <button type="button" className="btn-primary btn-sm" onClick={close} disabled={Boolean(busy)} data-testid="connect-done">
          Done
        </button>
      </div>
    </Modal>
    {askEl}
  </>)
}

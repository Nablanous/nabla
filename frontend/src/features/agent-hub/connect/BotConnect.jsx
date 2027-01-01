// 개인 에이전트의 연결 둘(D760).
//   · `BotOAuth` — 클라우드의 봇(Grok Bot · dot · Muse · Duet · 기타 원격 MCP 앱)을 열쇠 없이 OAuth 로 잇는 길. Providers 의 상세 칸이 그 자리에서 편다. MCP URL 은
//     이 PC 에 활성 원격 주소가 있으면 그 값, 없으면 호스팅 주소(`https://mcp.nablanous.com/mcp`)다.
//   · `BotConnect`(기본) — 정적 연결 열쇠의 창. (1) 이미 있는 사용자 지정 연결(`conn:<id>`)을 관리하거나 (2) OAuth 가 없는 앱을 위해 `Another bot` 의 열쇠를 만들거나
//     (3) 고정 클라우드 봇에 남은 예전 열쇠를 회수한다. 열쇠 원문은 ref 에만 쥐고 글로 그리지 않으며(`Copy key`), 창을 닫으면 버린다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import StateWord from '../../../components/StateWord.jsx'
import { assistantCheckState } from '../../../lib/assistantChecks.js'
import { errorText } from '../../../lib/errorText.js'
import { fmtClock, relTime } from '../../../lib/format.js'
import { lastAnswer } from '../../../lib/lastAnswers.js'
import { intervalWhileVisible } from '../../../lib/visiblePoll.js'
import { IconCheck, IconCopy } from '../../../components/icons.jsx'
import McpOAuthConnect from '../../../components/mcp/McpOAuthConnect.jsx'
import { isConfiguredMcpUrl, quickAppForBot, resolveMcpUrl } from '../../../components/mcp/mcpApps.js'
import { ConnectCheckStep } from '../PersonalChecks.jsx'
import { checkDataOf, connectPhase, contactWord } from '../personalServices.js'
import { ConnectLogo, ConnectModal, CopyField } from './ConnectParts.jsx'
import { botIdFrom, botIdProblem, connectionClash } from './connectModel.js'

// 봇의 얼굴은 중앙 로고 지도의 서비스 이름 공간(`ids.service`)이 정한다 — 줄의 id(grok-bot · muse · dot · other)가 그 열쇠이고 모르는 봇은 사람들 아이콘이다
function BotLogo({ row, size = 28 }) {
  return <ConnectLogo service={row.id} size={size} />
}

export { BotLogo }

/** 봇 하나의 OAuth 연결 - 주 단추 하나 · 그 봇에서 할 일 두세 줄 · 첫 호출과 정기 확인 · 손으로 복사하는 칸(접힘) */
export function BotOAuth({ row, remote, contactAt = null, check = null, onCheck = null }) {
  const configured = isConfiguredMcpUrl(remote)
  const custom = row.id === 'other'
  const isNamedService = !custom && !String(row.id).startsWith('conn:')
  const [started, setStarted] = useState(false)
  const pollingRef = useRef(false)
  const checkRef = useRef(onCheck)
  checkRef.current = onCheck
  useEffect(() => { setStarted(false) }, [row.id])
  const phase = connectPhase({
    state: contactAt || row.oauthReady || row.state === 'connected' ? 'connected' : 'not_connected',
    lastContactAt: contactAt,
    started,
  })
  // ConnectSettings 가 이미 읽어 둔 연결 · PC Home 호출자 답에서 정기 확인 칸을 읽는다(추가 요청 없음)
  const cached = check ? null : lastAnswer('connections')
  const cachedLive = cached ? {
    checks: cached.body?.checks && typeof cached.body.checks === 'object' ? cached.body.checks : null,
    pcHomeCallers: Array.isArray(cached.callers) ? cached.callers : [],
  } : null
  const rawCheck = check || (cachedLive ? checkDataOf({
    row: row.connection ? { connection: row.connection } : null,
    service: isNamedService ? { id: row.id, connection: row.connection } : null,
    live: cachedLive,
    matchService: isNamedService,
  }) : null)
  const checkState = assistantCheckState(rawCheck ? { ...rawCheck, lastContactAt: rawCheck.lastContactAt || contactAt } : null)
  const shouldPoll = phase === 'waiting' || (phase === 'connected' && checkState.needsSetup)
  useEffect(() => {
    if (!shouldPoll || !checkRef.current) return undefined
    return intervalWhileVisible(() => {
      if (pollingRef.current) return
      pollingRef.current = true
      Promise.resolve(checkRef.current()).catch(() => {}).finally(() => { pollingRef.current = false })
    }, 3000)
  }, [shouldPoll, row.id])
  return (
    <div className="space-y-3">
      {phase === 'waiting' && (
        <div className="rounded-md border border-line bg-panel2 px-3 py-2" data-testid="bot-waiting">
          <ActivityIndicator live label={`Waiting for ${row.name} to call Nabla`} className="text-xs text-dim" />
        </div>
      )}
      {phase === 'connected' && (
        <div className="rounded-md border border-line bg-panel2 px-3 py-2 space-y-2" data-testid="bot-verified" role="status">
          <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
            <StateWord tone="ok" className="text-xs">Connected</StateWord>
            <span className="text-xs text-mut" title={fmtClock(contactAt)}>{contactWord(contactAt)}</span>
          </div>
          <ConnectCheckStep check={checkState} serviceId={row.id} testIdPrefix="bot-check" />
        </div>
      )}
      {/* 덧말은 이 PC 가 게이트웨이일 때만이다 - 호스팅 주소의 Google 로그인은 단계가 말한다(PersonalConnect 와 같은 규칙) */}
      {!row.oauthReady && configured && (
        <p className="text-xs text-dim" data-testid="bot-oauth-note">
          {custom ? 'OAuth uses the Google account mapped on the gateway host.' : 'OAuth is not set up for this bot on this host.'}
        </p>
      )}
      <McpOAuthConnect inline app={quickAppForBot(row.id)} mcpUrl={resolveMcpUrl(remote)} configured={configured} appLabel={row.app || null} steps={row.steps}
        warn={row.warn || null} unverified={row.unverified || null} onStart={() => setStarted(true)}
        urlFieldTestId="bot-address-field" urlTestId="bot-address" stepsTestId="bot-steps"
        warnTestId="bot-warn" unverifiedTestId="bot-unverified" actionTestId="bot-primary-action" messageTestId="bot-message" verifyTestId="bot-verify-message" />
    </div>
  )
}

// 칸 하나 - 작은 이름표와 그 아래 내용
function Field({ label, testId, children }) {
  return (
    <div className="space-y-1.5" data-testid={testId}>
      <div className="group-label">{label}</div>
      {children}
    </div>
  )
}

export default function BotConnect({ row, remote, connections = [], onClose, onChanged, onOpenRow }) {
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [fresh, setFresh] = useState(false)          // 방금 만든 열쇠가 ref 에 있다(글로는 그리지 않는다)
  const [copied, setCopied] = useState(false)
  const [confirm, setConfirm] = useState(null)       // 'rotate' · 'disconnect'
  const keyRef = useRef(null)
  const timer = useRef(null)
  const alive = useRef(true)
  // 열쇠를 만들거나 가는 요청이 도는 동안은 창을 닫지 않는다 - 서버가 이미 바꾼 열쇠를 받기 전에 닫으면 옛 열쇠는 죽고 새 열쇠는 잃는다
  const keyWork = useRef(false)
  // 붙을 때 다시 참으로 둔다 - StrictMode 는 정리를 한 번 돌린 뒤 같은 창을 다시 붙인다
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; keyRef.current = null; clearTimeout(timer.current) }
  }, [])
  const close = () => { if (!keyWork.current) onClose() }

  const custom = row.id === 'other'
  const existingCustom = row.id.startsWith('conn:')
  const oauth = row.auth === 'oauth'
  const configuredMcpUrl = isConfiguredMcpUrl(remote) ? resolveMcpUrl(remote) : null
  const connId = custom ? botIdFrom(name) : row.connection
  const nameProblem = custom ? botIdProblem(connId) : null
  // 이미 있는 연결의 이름 — 새로 지은 이름은 목록과, 표의 봇은 제 id 의 문서(personal 이 아니거나 철회됐다)와 견준다. 열쇠를 이미 만든 뒤에는 따지지 않는다
  const clash = fresh ? null : custom ? (connId && !nameProblem ? connectionClash(connId, connections) : null) : row.clash
  const hasKey = Boolean(row.key?.issued_at) && !fresh
  const title = custom && name.trim() ? name.trim() : row.name

  // 내려간 창에는 받은 열쇠를 적지 않는다(닫기는 위에서 막지만, 부모가 창을 걷는 길은 남는다)
  const hold = (res) => {
    if (!alive.current) return
    keyRef.current = typeof res?.key === 'string' ? res.key : null
    setFresh(Boolean(keyRef.current)); setCopied(false)
  }
  const createKey = async () => {
    if (!configuredMcpUrl) { setErr('Set up a remote MCP address on this computer before creating a static key.'); return }
    if (custom && nameProblem) { setErr(nameProblem); return }
    if (clash) { setErr(clash.text); return }
    setBusy(true); setErr(null)
    keyWork.current = true
    try {
      if (!row.conn) {
        // 보내기 직전에 다시 읽는다 — 목록을 읽은 뒤 다른 곳(CLI · 다른 창)에서 같은 이름을 만들었으면 그 문서를 갈아 끼우지 않는다
        const existing = await api.connection(connId).catch((e) => { if (e?.status === 404) return null; throw e })
        if (existing) {
          setErr(connectionClash(connId, [{ ...existing, id: connId }]).text)
          await onChanged()
          return
        }
        // 창이 내려갔으면 만들지 않는다 - 받을 자리가 없는 열쇠다
        if (!alive.current) return
        // 만들기만 한다(`create_only`) — 원격 게이트웨이는 tenant 없는 personal 연결을 403 으로 거절하므로(D553) 생성 시 tenant 를 함께 지정한다.
        try {
          await api.putConnection(connId, { kind: 'personal', service: row.service, tenant: connId, create_only: true })
        } catch (e) {
          if (e?.status !== 409) throw e
          const now = await api.connection(connId).catch(() => null)
          setErr(now ? connectionClash(connId, [{ ...now, id: connId }]).text : errorText(e, { doing: 'create the connection' }).line)
          await onChanged()
          return
        }
      }
      if (!alive.current) return
      hold(await api.issueConnectionKey(connId))
      await onChanged()
    } catch (e) { setErr(errorText(e, { doing: 'create the key' }).line) }
    finally { keyWork.current = false; setBusy(false) }
  }
  const rotate = async () => {
    setBusy(true); setErr(null)
    keyWork.current = true
    try {
      if (!alive.current) return
      hold(await api.rotateConnectionKey(row.connection))
      setConfirm(null)
      await onChanged()
    } catch (e) { setErr(errorText(e, { doing: 'make a new key' }).line); setConfirm(null) }
    finally { keyWork.current = false; setBusy(false) }
  }
  const disconnect = async () => {
    setBusy(true); setErr(null)
    try {
      await api.revokeConnectionKey(row.connection)
      keyRef.current = null
      setConfirm(null)
      await onChanged()
      onClose()
    } catch (e) { setErr(errorText(e, { doing: 'disconnect' }).line); setConfirm(null) }
    finally { setBusy(false) }
  }
  // 열쇠는 ref 에 남아 있다 - 클립보드가 거절하면 같은 단추로 다시 시도한다
  const copyKey = async () => {
    if (!keyRef.current) return
    try {
      await navigator.clipboard.writeText(keyRef.current)
      setErr(null)
      setCopied(true)
      clearTimeout(timer.current)
      timer.current = setTimeout(() => setCopied(false), 1600)
    } catch { setErr('Could not copy the key. Try Copy key again.') }
  }

  let keySection = null
  if (fresh) {
    keySection = (
      <div className="flex items-center gap-2 flex-wrap" data-testid="bot-key-fresh">
        <button type="button" className="btn-primary btn-sm" onClick={copyKey} data-testid="bot-key-copy">
          {copied ? <IconCheck size={12} /> : <IconCopy size={12} />}{copied ? 'Copied' : 'Copy key'}
        </button>
        <span className="text-xs text-dim">Copy it now. Nabla keeps only a hash of it.</span>
      </div>
    )
  } else if (hasKey) {
    const at = row.key.rotated_at || row.key.issued_at
    keySection = confirm === 'rotate' ? (
      <div className="flex items-center gap-2 flex-wrap" data-testid="bot-rotate-confirm">
        <span className="text-xs text-mut">The old key stops working right away.</span>
        <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => setConfirm(null)}>Keep it</button>
        <button type="button" className="btn-primary btn-sm" disabled={busy} aria-busy={busy || undefined} onClick={rotate} data-testid="bot-rotate-go">Make a new key</button>
      </div>
    ) : (
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-xs text-mut" title={fmtClock(at)}>{row.key.rotated_at ? 'Replaced' : 'Created'} {relTime(at)}</span>
        <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => setConfirm('rotate')} data-testid="bot-rotate">Make a new key</button>
      </div>
    )
  } else {
    keySection = (
      <div className="space-y-1.5">
        <button type="button" className="btn-primary btn-sm" disabled={busy || !configuredMcpUrl || (custom && Boolean(nameProblem)) || Boolean(clash)} aria-busy={busy || undefined}
          onClick={createKey} data-testid="bot-key-create">Create key</button>
        {!custom && clash && <p className="text-xs text-err" data-testid="bot-name-taken">{clash.text}</p>}
      </div>
    )
  }

  const canDisconnect = Boolean(row.key?.issued_at) && confirm !== 'disconnect'
  const disconnectLabel = oauth ? 'Disconnect legacy key' : 'Disconnect'

  return (
    <ConnectModal testId="connect-bot" onClose={close} logo={<BotLogo row={row} />} title={title}
      footer={(
        <>
          <div className="flex-1" />
          {canDisconnect && (
            <button type="button" className="btn-ghost btn-sm" disabled={busy} onClick={() => setConfirm('disconnect')}
              data-testid="bot-disconnect">{disconnectLabel}</button>
          )}
          <button type="button" className="btn-primary btn-lg" disabled={busy} onClick={close}>Done</button>
        </>
      )}>
      {custom ? (
        <>
          {!configuredMcpUrl ? (
            <p className="text-xs text-warn" data-testid="bot-address-missing">
              <span className="block">Remote address not set up on this computer.</span>
              <span className="block">Static keys only work on the host that issued them.</span>
            </p>
          ) : (
            <Field label="This computer's MCP URL" testId="bot-static-address-field">
              <CopyField text={configuredMcpUrl} label="MCP URL" testId="bot-static-address" />
              <p className="text-xs text-dim" data-testid="bot-gateway-note">
                {connId && !nameProblem
                  ? `Also list --connection ${connId}:read-only (or :read-write) on the gateway host.`
                  : 'Also list this connection ID in the gateway host --connection options.'}
              </p>
            </Field>
          )}
          <Field label="Name" testId="bot-name-field">
            <input className="input" value={name} onChange={(e) => { setName(e.target.value); setErr(null) }} placeholder="my-bot"
              aria-label="Bot name" maxLength={48} disabled={busy || fresh || !configuredMcpUrl} data-testid="bot-name" />
            {name && nameProblem && <p className="text-xs text-err">{nameProblem}</p>}
            {name && !nameProblem && !clash && <p className="text-xs text-dim">Connection name <span className="font-mono text-mut">{connId}</span></p>}
            {clash && (
              <div className="flex items-center gap-2 flex-wrap" data-testid="bot-name-taken">
                <p className="text-xs text-err">{clash.text}</p>
                {clash.live && onOpenRow && (
                  <button type="button" className="btn-secondary btn-sm" disabled={busy}
                    onClick={() => { if (!keyWork.current) onOpenRow(`conn:${clash.id}`) }} data-testid="bot-open-existing">
                    Open {clash.id}
                  </button>
                )}
              </div>
            )}
          </Field>
          <Field label="Key" testId="bot-key">{keySection}</Field>
        </>
      ) : oauth ? (
        <>
          {!configuredMcpUrl && (
            <p className="text-xs text-warn" data-testid="bot-legacy-address-missing">
              Static keys only work on the gateway hosted by this computer.
            </p>
          )}
          <Field label="Key" testId="bot-key">{keySection}</Field>
        </>
      ) : (
        <>
          <Field label="MCP URL" testId="bot-address-field">
            {configuredMcpUrl
              ? (
                <>
                  <CopyField text={configuredMcpUrl} label="MCP URL" testId="bot-address" />
                  {row.conn && !row.conn.tenant ? (
                    <p className="text-xs text-warn" data-testid="bot-no-tenant-warn">
                      This connection has no tenant, so the remote gateway rejects its key.
                    </p>
                  ) : (
                    <p className="text-xs text-dim" data-testid="bot-gateway-note">
                      {`Also list --connection ${row.connection}:read-only (or :read-write) on the gateway host.`}
                    </p>
                  )}
                </>
              )
              : (
                <p className="text-xs text-warn" data-testid="bot-address-missing">
                  <span className="block">Remote address not set up on this computer.</span>
                  <span className="block">Static keys only work on the host that issued them.</span>
                </p>
              )}
          </Field>
          <Field label="Key" testId="bot-key">{keySection}</Field>
          {existingCustom && (
            <Field label="In your bot" testId="bot-steps">
              <ol className="list-decimal space-y-1 pl-4 text-sm text-ink marker:text-dim">
                <li>Add a remote MCP server with the MCP URL.</li>
                <li>Send the key as a Bearer token, or switch to OAuth.</li>
              </ol>
            </Field>
          )}
        </>
      )}

      {confirm === 'disconnect' && (
        <div className="rounded-lg border border-line bg-panel2 p-3 space-y-2" role="group" aria-label="Confirm disconnect" data-testid="bot-disconnect-confirm">
          <p className="text-sm text-ink">
            {oauth
              ? (row.oauthReady
                ? `Disconnect the legacy key for ${title}? OAuth sign-in keeps working.`
                : `Disconnect the legacy key for ${title}? Reconnect with OAuth afterward.`)
              : `Disconnect ${title}? Its key stops working right away.`}
          </p>
          <div className="flex justify-end gap-2">
            <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => setConfirm(null)}>Keep it</button>
            <button type="button" className="btn-danger btn-sm" disabled={busy} aria-busy={busy || undefined} onClick={disconnect}
              data-testid="bot-disconnect-go">{oauth ? 'Disconnect key' : 'Disconnect'}</button>
          </div>
        </div>
      )}
      {/* 이름이 겹친다는 글은 그 칸 안에 이미 있다 — 같은 글을 아래에 한 번 더 쓰지 않는다 */}
      {err && err !== clash?.text && <div role="alert" className="text-sm text-err" data-testid="bot-error">{err}</div>}
    </ConnectModal>
  )
}

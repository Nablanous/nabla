// 이 컴퓨터와 AI 앱(D870) - Settings › Computers 의 `This computer` 카드에서 스위치 둘 아래에 선다. 앱(Claude · ChatGPT · Grok)이 이 컴퓨터를 쓰는가와, 여러 대가 연결됐으면 어느 것이
// 기본인가를 말한다. 연결은 터미널 없이 `Use this computer` 한 번이고, 기본은 `Make this the main computer` 한 번이다.
//   · 이어진 것과 끊기는 이 컴퓨터의 상태(`GET /api/connect/status`)가, 어느 컴퓨터가 기본인지는 게이트웨이의 답(`GET /api/connect/pc-home`)이 정한다 - 연결된 컴퓨터의 화면은 모두 같은 줄을 읽는다.
//   · 기본 컴퓨터의 줄은 여러 대일 때만, 로그인한 앱의 줄은 게이트웨이가 목록을 줄 때만 선다.
//   · 기본 컴퓨터를 끊었으면(`left`) 새 기본은 사람이 고른다 - 앱의 일이 말없이 다른 컴퓨터로 옮겨 가지 않는다.
//   · 다른 기기에서 연 이 컴퓨터의 화면(`here` 가 거짓)에는 단추가 없다 - 서버도 그 자리의 누름을 받지 않는다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { fmtWhen } from '../../lib/format.js'
import { fullWhen } from '../../lib/fullWhen.js'
import { pollWhileVisible } from '../../lib/visiblePoll.js'
import FoldRow from '../FoldRow.jsx'
import { IconApps } from '../icons.jsx'
import { DEFAULT_MCP_URL, hostedInviteNote } from '../mcp/mcpApps.js'
import { Button, EmptyState, ErrorState, useAsk } from '../ui/index.js'

const ASK_MS = 60_000
const nameOf = (row) => row.name || 'Unnamed computer'

// 앱이 사라지거나 이 컴퓨터 앞이 아니게 되면 묻던 창도 그 단추와 함께 사라진다.
function RemoveApp({ name, waiting, removing, onRemove }) {
  const { askConfirm, askEl } = useAsk()
  const confirm = async () => {
    if (await askConfirm('Remove app?', {
      hint: <>
        <bdi className="mb-2 block max-h-[25vh] overflow-auto whitespace-normal break-all text-ink">{name}</bdi>
        This app won’t be able to use Nabla until you reconnect it.
      </>,
      confirmLabel: 'Remove',
      danger: true,
    })) onRemove()
  }
  return (
    <>
      <Button variant="danger" size="sm" className="shrink-0" disabled={waiting} busy={removing} onClick={confirm}>Remove</Button>
      {askEl}
    </>
  )
}

function SignedInApps({ apps: { rows, limit }, here, waiting, removingId, error, onRemove }) {
  return (
    <FoldRow note={`${rows.length} of ${limit}`} title={<>
      Signed-in apps
      {rows.length >= limit && <span className="settings-row-desc block whitespace-normal">Remove an app to connect another</span>}
    </>}>
      {rows.length === 0 && <EmptyState title="No apps signed in" />}
      {rows.map(({ id, name, last_contact_at: last }) => (
        <div key={id} className="settings-row" role="group" aria-label={name}>
          <IconApps className="shrink-0 text-dim" />
          <div className="settings-row-text">
            <bdi className="settings-row-title truncate focus:whitespace-normal" title={name} tabIndex={0}>{name}</bdi>
            <span className="settings-row-desc" title={fullWhen(last)}>{last ? `Last used ${fmtWhen(last)}` : 'Never used'}</span>
            {error?.appId === id && <ErrorState title={<span>{error.message}</span>} />}
          </div>
          {here && <RemoveApp name={name} waiting={waiting} removing={removingId === id} onRemove={() => onRemove(id)} />}
        </div>
      ))}
    </FoldRow>
  )
}

export default function UseThisComputer({ api, device, signedIn, busy = false, onDisconnect, onChanged, askMs = ASK_MS }) {
  const paired = Boolean(device.pc_home?.paired)
  const open = Boolean(signedIn && device.host_enabled && device.allow_remote_mcp !== false)
  const [view, setView] = useState(null)
  const [acting, setActing] = useState(null)
  const [error, setError] = useState(null)
  const asked = useRef(0)                                  // 누른 뒤에 온, 누르기 전에 떠난 읽기의 답은 버린다

  useEffect(() => {
    if (!open || !api.pcHome) { setView(null); return undefined }
    let live = true
    const stop = pollWhileVisible(async () => {
      const mine = ++asked.current
      const next = await api.pcHome().catch(() => null)
      if (live && next && mine === asked.current) setView(next)
    }, askMs)
    return () => { live = false; stop() }
  }, [api, open, paired, askMs])

  const press = useCallback(async (name, act, appId = null) => {
    asked.current += 1
    setActing({ name, appId })
    setError(null)
    try {
      const next = await act()
      asked.current += 1
      // 앱을 빼도 컴퓨터의 연결 상태는 그대로다. 새 목록은 그 답에 있다.
      if (name !== 'remove') await onChanged()
      setView(next)
    } catch (err) {
      // 이 길의 거절은 우리 서버가 코드로 고른 고정 문장이다(`pc_home_here.SAID`) - 원격에서 온 글이 섞이지 않는다
      setError({ appId, message: err?.body?.error?.message || "Couldn't do that. Try again." })
    } finally {
      setActing(null)
    }
  }, [onChanged])

  const known = view?.status === 'not_linked' || view?.status === 'linked'
  const main = !known || !view.main ? '' : view.main.left ? 'Your main computer was disconnected' : `Main computer: ${nameOf(view.main)}`
  const offered = view?.status === 'not_linked'
  const several = paired && view?.status === 'linked' && view.computers.length > 1
  const waiting = busy || Boolean(acting)

  return (
    <>
      {paired && (
        <div className="settings-row flex-wrap" data-testid="connect-pc-home-status">
          <div className="settings-row-text">
            <span className="settings-row-title">Remote MCP connected</span>
            <span className="settings-row-desc">
              {device.pc_home.issuer || 'https://mcp.nablanous.com'} ({device.pc_home.connection || 'pc-home'})
            </span>
          </div>
          <button type="button" className="btn-secondary btn-sm shrink-0" disabled={waiting} onClick={onDisconnect} data-testid="connect-pc-home-disconnect">
            Disconnect
          </button>
        </div>
      )}

      {open && paired && view?.status === 'linked' && view.apps && (
        <SignedInApps apps={view.apps} here={view.here} waiting={waiting} removingId={acting?.appId} error={error}
          onRemove={(id) => press('remove', () => api.removePcHomeApp(id), id)} />
      )}

      {several && main && (
        <div className="settings-row flex-wrap" data-testid="connect-main-computer">
          <div className="settings-row-text">
            <span className="settings-row-title">{main}</span>
            <span className="settings-row-desc">
              {view.main.this ? 'Apps work here unless you name another computer' : view.main.left ? 'Apps wait until you choose a new one' : 'Apps work there unless you name this computer'}
            </span>
          </div>
          {!view.main.this && view.here && (
            <button type="button" className="btn-secondary btn-sm shrink-0" disabled={waiting} onClick={() => press('main', () => api.makePcHomeMain())} data-testid="connect-make-main">
              {acting?.name === 'main' ? 'Saving…' : 'Make this the main computer'}
            </button>
          )}
        </div>
      )}

      {offered && (
        <div className="settings-row flex-wrap" data-testid="connect-use-this-computer">
          <div className="settings-row-text">
            <span className="settings-row-title">{view.asked_by ? `${view.asked_by} asked to use this computer` : 'Let your AI apps work on this computer'}</span>
            <span className="settings-row-desc">{view.here ? main || 'Not connected yet' : 'Open Nabla on this computer to connect it'}</span>
          </div>
          {view.here && (
            <button type="button" className="btn-primary btn-sm shrink-0" disabled={waiting} onClick={() => press('connect', () => api.usePcHome())} data-testid="connect-use-this-computer-press">
              {acting?.name === 'connect' ? 'Connecting…' : 'Use this computer'}
            </button>
          )}
        </div>
      )}

      {!paired && !offered && device.host_enabled && device.allow_remote_mcp !== false && (
        <p className="px-4 py-3 text-xs text-dim" data-testid="connect-pc-home-ready">
          Ready for Remote MCP — connect <code className="text-ink">{DEFAULT_MCP_URL}</code> in Claude, Cursor, or ChatGPT to pair this computer automatically.
          {hostedInviteNote(DEFAULT_MCP_URL) && <span className="mt-1 block" data-testid="connect-pc-home-invite">{hostedInviteNote(DEFAULT_MCP_URL)}</span>}
        </p>
      )}
      {error?.appId === null && <ErrorState title={error.message} testId="connect-pc-home-error" className="px-4 py-3" />}
    </>
  )
}

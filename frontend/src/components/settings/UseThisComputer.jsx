// 이 컴퓨터와 AI 앱(D870) - Settings › Computers 의 `This computer` 카드에서 스위치 둘 아래에 선다. 앱(Claude · ChatGPT · Grok)이 이 컴퓨터를 쓰는가와, 여러 대가 연결됐으면 어느 것이
// 기본인가를 말한다. 연결은 터미널 없이 `Use this computer` 한 번이고, 기본은 `Make this the main computer` 한 번이다.
//   · 이어진 것과 끊기는 이 컴퓨터의 상태(`GET /api/connect/status`)가, 어느 컴퓨터가 기본인지는 게이트웨이의 답(`GET /api/connect/pc-home`)이 정한다 - 연결된 컴퓨터의 화면은 모두 같은 줄을 읽는다.
//   · 게이트웨이가 옛 판이거나 닿지 않거나, 이 계정으로 로그인한 앱이 없거나, 한 대만 연결됐으면 전과 같은 줄만 선다(까닭을 오류로 그리지 않는다).
//   · 기본 컴퓨터를 끊었으면(`left`) 새 기본은 사람이 고른다 - 앱의 일이 말없이 다른 컴퓨터로 옮겨 가지 않는다.
//   · 다른 기기에서 연 이 컴퓨터의 화면(`here` 가 거짓)에는 단추가 없다 - 서버도 그 자리의 누름을 받지 않는다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { pollWhileVisible } from '../../lib/visiblePoll.js'
import { DEFAULT_MCP_URL, hostedInviteNote } from '../mcp/mcpApps.js'
import { ErrorState } from '../ui/index.js'

const ASK_MS = 60_000
const nameOf = (row) => row.name || 'Unnamed computer'

export default function UseThisComputer({ api, device, signedIn, busy = false, onDisconnect, onChanged, askMs = ASK_MS }) {
  const paired = Boolean(device.pc_home?.paired)
  const open = Boolean(signedIn && device.host_enabled && device.allow_remote_mcp !== false)
  const [view, setView] = useState(null)
  const [acting, setActing] = useState('')
  const [error, setError] = useState('')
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

  const press = useCallback(async (name, act) => {
    asked.current += 1
    setActing(name)
    setError('')
    try {
      const next = await act()
      asked.current += 1
      await onChanged()
      setView(next)
    } catch (err) {
      // 이 길의 거절은 우리 서버가 코드로 고른 고정 문장이다(`pc_home_here.SAID`) - 원격에서 온 글이 섞이지 않는다
      setError(err?.body?.error?.message || "Couldn't do that. Try again.")
    } finally {
      setActing('')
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
              {acting === 'main' ? 'Saving…' : 'Make this the main computer'}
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
              {acting === 'connect' ? 'Connecting…' : 'Use this computer'}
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
      {error && <ErrorState title={error} testId="connect-pc-home-error" className="px-4 py-3" />}
    </>
  )
}

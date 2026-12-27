// Settings › Shortcuts 의 `Open quick chat` 줄(D841) - 어느 앱에서나 작은 창을 부르는 키를 고른다. 처음은 꺼져 있다. 키는 데스크톱 셸이 걸고 기억하므로
// (`desktop/src/quick-window.js`) 브라우저로 연 웹과 이 길을 모르는 옛 셸에는 줄이 없다.
import { useEffect, useState } from 'react'
import InfoTip from '../../components/InfoTip.jsx'
import { desktopQuickWindow } from '../../lib/desktopBridge.js'
import { errorText } from '../../lib/errorText.js'
import { heldKey } from './quickWindow.js'

export default function QuickWindowRow() {
  const [state, setState] = useState(null)       // 셸의 {shortcut, choices, taken, refused?}
  const [pending, setPending] = useState(null)
  const [failure, setFailure] = useState('')
  useEffect(() => {
    let live = true
    desktopQuickWindow()?.getState().then((next) => { if (live) setState(next) }, () => {})
    return () => { live = false }
  }, [])
  if (!state) return null
  const held = heldKey(state)
  const error = failure || (held && `Another app uses ${held}`)
  const choose = async (next) => {
    setPending(next)
    setFailure('')
    try {
      setState(await desktopQuickWindow().setShortcut(next || null))
    } catch (e) {
      setFailure(errorText(e, { doing: 'save the shortcut' }).line)
    } finally {
      setPending(null)
    }
  }
  return (
    <div className="settings-row" data-testid="settings-quick-window">
      <span className="settings-row-text">
        <span className="settings-row-title">
          <label htmlFor="settings-quick-window-key">Open quick chat</label>{' '}
          <InfoTip label="Quick chat" text="A small Chat over any app while Nabla is running. Press the keys again to talk, once more to send." />
        </span>
        {error && <span role="alert" className="text-xs text-err">{error}</span>}
      </span>
      <select id="settings-quick-window-key" className="input w-auto" value={pending ?? state.shortcut ?? ''} disabled={pending !== null}
        onChange={(e) => choose(e.target.value)} data-testid="settings-quick-window-key">
        <option value="">Off</option>
        {state.choices.map((choice) => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
      </select>
    </div>
  )
}

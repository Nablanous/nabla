import { useState } from 'react'
import { IconCoffee } from '../icons.jsx'
import { SwitchRow } from '../Switch.jsx'
import { occludesWebView } from '../../features/browser/browserBridge.js'
import { setKeepAwakeEnabled, useKeepAwake } from '../../lib/keepAwake.js'
import RailItem from './RailItem.jsx'

// Settings 칸의 Power 절(D670 - 절 제목은 칸이 단다) - 켜고 끄는 설정 한 줄(Switch.jsx 의 SwitchRow, D662 3)이다. 엔진의 같은 줄은 틀 안에서 걷혔다. 줄 전체가 label 이라 이름을 눌러도 켜지고, 스위치의 이름은 줄의 이름이다
export function KeepAwakeSettings() {
  const state = useKeepAwake()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (!state?.supported) return null
  const change = async (enabled) => {
    setBusy(true); setError('')
    try { await setKeepAwakeEnabled(enabled) }
    catch { setError("Couldn't save the power setting") }
    finally { setBusy(false) }
  }
  return (
    <>
      <div className="space-y-2" data-testid="keep-awake-settings">
        <div className="settings-group">
          <SwitchRow title="Keep awake while agents work" checked={state.enabled} disabled={busy} onChange={change}
            tip="Keeps this computer awake while a run, chat or task is active or waiting. The display can still turn off." />
        </div>
        {error && <div role="alert" className="text-sm text-err">{error}</div>}
      </div>
    </>
  )
}

// 레일의 상태 항목(app-frame) - 데스크톱 + 켬 + 일하는 중일 때만 서고, 누르면 Settings 를 연다(Power 스위치가 거기 있다). 서 있는 것이 곧 말이라 표지가 없다(D769).
// 옛 `role="status"` 는 RailFooter 의 숨은 알림 한 곳으로 이사했다.
export function KeepAwakeIndicator({ onOpenSettings }) {
  const state = useKeepAwake()
  if (!state?.supported || !state.enabled || !state.active) return null
  return (
    <RailItem icon={IconCoffee} label="Keeping PC awake" testId="keep-awake-indicator"
      onClick={onOpenSettings} occludes={occludesWebView}
      status="While agents work" />
  )
}

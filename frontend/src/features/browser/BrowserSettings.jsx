// Settings › Browser(BT3, PRD §5.4 · Q4) — 웹 칸의 설정. 되살리기 설정은 데스크톱의 셸이 웹 탭 프로필에 쥐고(백엔드는
// 모른다 — PRD §5.7) 상태 밀기로 읽는다. Clear browsing data 는 확인을 받은 뒤에만 셸에 보낸다 — 웹 탭의 프로필(쿠키 · 사이트 저장소 ·
// 캐시)만 지우고, 앱 창과 Nabla 의 데이터는 건드리지 않는다. 확인 상자는 Settings 창 밖의 형제로 그려야 해서(Tab 가두기) 부르는 쪽이
// askConfirm 을 넘긴다.
import { useEffect, useState } from 'react'
import { IconTrash } from '../../components/icons.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import { SwitchRow } from '../../components/Switch.jsx'
import { browserCall, hasBrowserBridge, useBrowserStrip } from './browserBridge.js'

export default function BrowserSettings({ askConfirm, title = 'Browser' }) {
  const model = useBrowserStrip()
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState(null)   // 셸이 설정 파일을 적는 동안 보일 값 — 그 사이 스위치가 옛 값으로 튀지 않게
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const saved = model.settings ? model.settings.restoreTabs !== false : null
  // 셸이 미는 상태가 같은 값을 가져오면 낙관 값을 걷는다 — 답(invoke)이 상태 밀기보다 먼저 올 수 있어 답만 보고 걷으면 한 번 튄다
  useEffect(() => { if (pending !== null && saved === pending) setPending(null) }, [saved, pending])
  // 셸이 없는 웹(D554)의 칸은 서버의 메모리에만 있어 되살리기가 없다 — 지우기만 있다
  const desktop = hasBrowserBridge()
  const restoreTabs = pending ?? saved
  // 바로 그리고(낙관), 셸이 적지 못하면 되돌린다
  const setRestore = async (next) => {
    setBusy(true); setError(''); setStatus(''); setPending(next)
    const result = await browserCall('settings', { restoreTabs: next })
    if (result?.error) {
      setPending(null)
      setError("Couldn't save the browser setting")
    }
    setBusy(false)
  }
  const clear = async () => {
    const ok = await askConfirm('Clear browsing data?', {
      hint: 'Signs you out of sites in web tabs, deletes their cookies, site data and cache, and closes every web tab. Your Nabla data and your regular browser are not affected.',
      confirmLabel: 'Clear', danger: true,
    })
    if (!ok) return
    setBusy(true); setError(''); setStatus('')
    const result = await browserCall('clearData')
    if (result?.error) setError("Couldn't clear the browsing data")
    else setStatus('Browsing data cleared')
    setBusy(false)
  }
  // 설정 카드 하나(D713) - 켜고 끄는 칸은 스위치 줄이고(D662 3 - 옛 체크 칸), 지우기는 그 일을 말하는 줄 끝의 위험 단추다
  return (
    <div className="space-y-2" data-testid="browser-settings">
      {title && <h3 className="text-base font-medium text-ink">{title}</h3>}
      <div className="settings-group">
        {desktop && (
          <SwitchRow title="Restore web tabs on start" checked={restoreTabs === true} disabled={busy || restoreTabs === null} onChange={setRestore}
            tip="Web tabs come back unloaded after a restart. Turning this off also forgets the current list." />
        )}
        <div className="settings-row">
          <span className="settings-row-text">
            <span className="settings-row-title">
              Browsing data{' '}<InfoTip label="Browsing data" text="Sign-ins, cookies, site data and cache of web tabs." />
            </span>
            {status && <span role="status" className="text-xs text-ok">{status}</span>}
          </span>
          <button type="button" className="btn-danger btn-sm shrink-0" disabled={busy} onClick={clear}><IconTrash />Clear browsing data</button>
        </div>
      </div>
      {error && <div role="alert" className="text-sm text-err">{error}</div>}
    </div>
  )
}

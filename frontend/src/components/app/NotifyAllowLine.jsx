// 알림 권한을 묻는 레일의 상태 항목(ux12-traycer-extras · app-frame) - 알림은 기본 켜짐이지만 브라우저의 권한은 **사용자의 클릭 안에서만** 요청할 수
// 있다(몰래 요청하면 막힌다). 설정이 켜짐이고 권한이 `default` 이고 아직 안 물었을 때만 선다. 허락되면 항목이 사라지고, 거절되거나 창이
// 닫히면 한 번 알리고 다시 묻지 않는다(`nabla.notify.asked`). 알림 API 가 없는 환경에서는 그려지지 않는다.
// 팝오버 없이 누르면 바로 권한을 묻는다 - 상태 글(툴팁 둘째 줄 · 숨은 설명)은 옛 단추의 `title` 글이다.
import { IconBell } from '../icons.jsx'
import { occludesWebView } from '../../features/browser/browserBridge.js'
import { enableNotify, useNotifySettings } from '../../lib/notifySettings.js'
import RailItem from './RailItem.jsx'

export default function NotifyAllowLine({ onBlocked }) {
  const s = useNotifySettings()
  if (!s.on || s.permission !== 'default' || s.asked) return null
  const ask = async () => {
    const ok = await enableNotify()
    if (!ok && onBlocked) onBlocked({ text: 'Notifications are blocked in this browser', tone: 'err' })
  }
  return (
    <RailItem icon={IconBell} label="Allow run notifications" testId="notify-allow" onClick={ask} occludes={occludesWebView}
      status="Get a notification when a run finishes, fails or needs you while this window is in the background" />
  )
}

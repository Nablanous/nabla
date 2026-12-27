// 마이크 · 카메라 묻기(BT3, PRD §6.6 · Q5 (a)) — 도구 줄 아래 띠 하나. 셸이 보이고 포커스된 칸에서 온 요청만 여기로 보낸다. 웹 자리(뷰)
// 밖의 Nabla 화면이라 페이지가 흉내 낼 수 없다(D189 11). 허락은 그 요청 한 번이고, 60초 안에 답이 없으면 셸이 거절한다.
import { browserCall } from './browserBridge.js'

const deviceText = (devices) => (Array.isArray(devices) && devices.length ? devices.join(' and ') : 'camera or microphone')

// 요청한 프레임과 그 칸의 페이지가 다른 호스트면 둘 다 말한다 — 끼워 넣은 프레임이 묻는 경우
export function permissionText(prompt) {
  const where = prompt.page && prompt.page !== prompt.host ? ` (in a frame on ${prompt.page})` : ''
  return `${prompt.host}${where} wants to use your ${deviceText(prompt.devices)}`
}

export default function PermissionBar({ prompt }) {
  const answer = (allow) => browserCall('permission', prompt.id, allow)
  return (
    <div role="group" aria-label="Permission request" data-testid="permission-bar"
      className="shrink-0 flex items-center gap-3 px-4 py-2 bg-panel2">
      <span className="flex-1 min-w-0 text-sm text-ink truncate" title={permissionText(prompt)}>{permissionText(prompt)}</span>
      <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => answer(true)}>Allow</button>
      <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => answer(false)}>Block</button>
    </div>
  )
}

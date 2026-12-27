// Chat 탭(D648 · D654 · D685 Milestone 3) - 채팅 런타임을 Nabla 의 React 트리 안에 그린다(features/chat/RuntimeChat.jsx). 탭의 id 와 이름 `Chat` 은 그대로다.
// BrowserChat 의 pane 트리는 그대로다 - home pane 의 Nabla 칸이 런타임을 들고, 웹 칸(D188 · D554)과 앱 칸(에이전트 handoff 의 터미널)이 그 옆에 선다.
// 그 칸은 pane 을 옮겨도 다시 마운트되지 않는다.
import { memo } from 'react'
import BrowserChat from '../features/browser/BrowserChat.jsx'
import RuntimeChat from '../features/chat/RuntimeChat.jsx'

const runtimeLayer = () => <RuntimeChat />

/** `active` - Chat 보기가 보이는가(숨은 탭에서는 웹 칸의 뷰를 내린다). memo 다 - 셸이 다시 그려져도 `active` 가 같으면 런타임 트리는 그대로다 */
function Chat({ active = true }) {
  return <BrowserChat active={active}>{runtimeLayer}</BrowserChat>
}

export default memo(Chat)

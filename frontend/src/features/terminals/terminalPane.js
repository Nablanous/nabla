// 터미널 칸을 pane 트리의 앱 칸 종류(`terminal`)로 붙인다(features/browser/appTabs.js) — 몸통 · 닫기 · 탭 줄의 표지. 터미널 칸을 여는 쪽(에이전트 handoff 카드)은
// 이 모듈에서 연다 — 그래야 칸을 놓기 전에 종류가 서 있다. 붙이기는 한 번이고 다시 불러도 같다.
import { IconTerminal } from '../../components/icons.jsx'
import { registerAppTabKind } from '../browser/appTabs.js'
import TerminalTab from './TerminalTab.jsx'
import { TERMINAL_KIND, requestCloseTerminalTab } from './terminalTabs.js'

registerAppTabKind(TERMINAL_KIND, { Body: TerminalTab, close: requestCloseTerminalTab, Icon: IconTerminal })

export { openTerminalTab, terminalTabFor } from './terminalTabs.js'

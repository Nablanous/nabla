// 터미널 칸을 여는 길(D660 5) - handoff 카드의 Approve · `Show terminal` 이 이 문맥으로 연다. 기본은 이 창의 pane 트리다(terminalPane.js - 칸 종류를 붙인 뒤 연다).
// Chat 안의 Inbox 보기도 같은 트리 안이라 같은 기본값을 쓴다.
// prop 을 몇 겹 내려받지 않으려는 문맥이다(lib/runNavigation.js 와 같은 꼴).
//   open({sessionId, title, agent, agentId, handoffId, permissionMode, cwd})  그 세션에 붙는 칸을 연다
//   isOpen(sessionId)                                                       그 세션의 칸이 Chat 에 있는가(카드의 상태 줄)
import { createContext } from 'react'
import { openTerminalTab, terminalTabFor } from './terminalPane.js'

export const TerminalOpener = createContext(Object.freeze({
  open: openTerminalTab,
  isOpen: (sessionId) => Boolean(terminalTabFor(sessionId)),
}))

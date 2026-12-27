// 줄 안의 로그인 카드(D474 의 세션 · D699 1 의 카드)를 여는 한 벌 - Agent Hub 의 계정 줄과 Usage 카드가 같이 쓴다.
// 카드 상태(`useLoginPane`) · 결과를 기다리는 상태 폴링(`useAgentStatuses`) · 카드 요소를 묶는다. 폴링의 규칙은 `useLoginPane` 머리말에 있다.
//
// 세션이 만들어진 로그인은 카드가 끝나거나 닫힐 때 그 계정의 상태와 사용량을 다시 읽는다(`onFinished`). 중복 영수증은 카드를 닫아도 정산 중인 부모가 받는다.
import { useEffect, useMemo, useRef } from 'react'
import SignInCard from '../agent-hub/connect/SignInCard.jsx'
import { agentOuterName } from '../../lib/agentCard.js'
import { mergeAgentLoginStatuses, mergeAgentStatuses, useAgentStatuses } from '../../lib/useAgentStatus.js'
import { useLoginPane } from '../../lib/useLoginPane.js'

/** `agents` 는 `[{ id, name }]` - 상태를 읽고 로그인을 열 수 있는 등록들. 돌려주는 값: `statuses`(id → 상태) · `refresh` · `login(id)` · `pane`(줄 안에 그릴 카드 또는 null) · `activeAgentId`. */
export function useAccountLogin(agents, { onFinished = null, onDuplicate = null, providerLogin = null, providerId = null,
  cachedOnly = false, accountStatuses = null } = {}) {
  const local = useLoginPane()
  // 카드는 줄에 속하지만 Providers 의 감시는 Hub 에 속한다.
  const loginUi = providerLogin || local
  const { pane: opened, open, closePane } = local
  const started = useRef(null)                  // 세션이 실제로 만들어진 로그인의 에이전트 id - 끝났거나 닫힌 뒤 한 번만 다시 읽는다
  const ids = agents.map((a) => a.id)
  const statusIds = [...new Set([...ids, ...local.watchIds].filter(Boolean))]
  const { statuses: screenStatuses, refresh } = useAgentStatuses(statusIds, statusIds.length > 0, local.pollMs,
    local.watchIds, { freshPoll: local.watchIds.length > 0, cachedOnly })
  const statuses = useMemo(() => mergeAgentStatuses(screenStatuses, providerLogin?.statuses), [screenStatuses, providerLogin?.statuses])
  const displayedStatuses = useMemo(() => accountStatuses ? mergeAgentLoginStatuses(statuses, accountStatuses) : statuses, [statuses, accountStatuses])
  const seenReceipts = useRef(new WeakSet())
  const accept = (id, outcome) => {
    if (started.current === id) started.current = null
    if (opened?.agentId === id) closePane()
    onDuplicate?.(id, outcome)
  }
  // 근거는 로그인이 시작된 뒤의 fresh 조회뿐이다(D640 - 시작 전에 나간 답이 로그인을 말해도 기다림을 끝내지 않는다)
  useEffect(() => {
    if (providerLogin) return
    for (const id of local.watchIds) {
      const status = statuses[id]
      const receipt = onDuplicate && loginUi.takeDuplicate(id, status)
      if (receipt) {
        accept(id, receipt.outcome)
      } else if (loginUi.confirms(id, status)) loginUi.stopWatching(id)
    }
  }, [statuses, local.watchIds])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    for (const receipt of providerLogin?.receipts || []) {
      if (receipt.context?.surface !== 'advanced' || receipt.context.providerId !== providerId || seenReceipts.current.has(receipt)) continue
      seenReceipts.current.add(receipt)
      accept(receipt.agentId, receipt.outcome)
    }
  }, [providerLogin?.receipts, providerId])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => {
    if (providerLogin && started.current) providerLogin.settle(started.current)
  }, [providerLogin?.settle])  // eslint-disable-line react-hooks/exhaustive-deps
  // 계정의 문제가 풀려 대상 목록에서 빠지면 열린 로그인 상태도 정리한다 — 나중에 같은 계정이 다시 만료돼도 새 로그인 세션이 자동으로 열리지 않게
  const idKey = ids.join('\0')
  useEffect(() => {
    const activeId = opened?.agentId
    if (activeId && !ids.includes(activeId)) {
      if (started.current === activeId) started.current = null
      closePane()
      loginUi.settle(activeId)
    }
  }, [idKey, opened?.agentId])  // eslint-disable-line react-hooks/exhaustive-deps
  // name - 방금 등록한 계정은 목록을 다시 읽기 전일 수 있다(등록 폼이 아는 이름을 함께 준다, D640)
  const login = (id, name = null) => {
    const agent = agents.find((a) => a.id === id)
    if (opened?.agentId !== id && started.current === opened?.agentId) loginExited(started.current, false)
    open(id, agentOuterName(agent?.name || agent?.account?.label || name, id))
  }
  // 카드가 끝났거나 닫혔다 - 그 계정의 상태를 서버 fresh 로 한 번 더 읽고, 안 바뀌었으면 잠시 더 읽는다
  const loginExited = (agentId, exited = true) => {
    if (started.current === agentId) started.current = null
    if (providerLogin) providerLogin.refresh(agentId, { fresh: true })
    else refresh(agentId, { fresh: true })
    loginUi.settle(agentId, { exited })
    if (onFinished) onFinished(agentId)
  }
  const closeLogin = () => {
    const p = opened
    closePane()
    if (p && started.current === p.agentId) loginExited(p.agentId, false)      // 세션이 만들어진 로그인만 다시 읽는다
  }
  const begin = () => {
    const id = opened.agentId
    started.current = id
    loginUi.begin(id, { signedInAtStart: displayedStatuses[id]?.logged_in === true,
      context: providerLogin ? { surface: 'advanced', providerId } : null })
  }
  const pane = opened ? (
    <SignInCard key={`login:${opened.agentId}`} agentId={opened.agentId} name={opened.title}
      status={statuses[opened.agentId]} onStarted={begin}
      onDone={closeLogin} onExited={() => loginExited(opened.agentId)} />
  ) : null
  return { statuses: displayedStatuses, refresh, login, pane, stopWatching: loginUi.stopWatching, activeAgentId: opened?.agentId || null }
}

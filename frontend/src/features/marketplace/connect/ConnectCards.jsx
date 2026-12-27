// 연결 카드가 놓이는 자리(agent-apps-gallery PRD §3.3) - Inbox 다. 두 번째 자리였던 Chat 의 턴 아래는 Nabla 의 Chat 화면과 함께 걷었다(D654).
//   · Inbox: 사람이 아직 할 일이 있는 요청(결정 대기 · 로그인 중 · 로그인 실패) - 대화가 닫혔거나 개인 에이전트 · 오케스트레이터가 낸 요청은 여기가 유일한 자리다. 카드는 보인 뒤에는
//     끝나도 이 화면이 열려 있는 동안 남는다(`Connected` 를 확인할 수 있게 - useShownRows).
// 요청이 없는 자리는 아무것도 그리지 않고 카탈로그 · 로스터를 읽지도 않는다(그 읽기는 카드가 있을 때만 시작된다).
import { useEffect, useState } from 'react'
import { humanizeId } from '../../../lib/format.js'
import { useAppsById, useRosterById } from '../useApps.js'
import ConnectCard from './ConnectCard.jsx'
import { isOpenStage, originWords, requesterLine, stageOf } from './connectModel.js'
import { useConnectRequests, useShownRows } from './useAppRequests.js'
import CountTitle from '../../../components/CountTitle.jsx'

const NOW_MS = 30_000          // 남은 시간 표시를 다시 그리는 주기
const openInInbox = (row) => row.origin.kind !== 'apps_tab' && isOpenStage(stageOf(row))

function useNow(ms) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), ms)
    return () => clearInterval(timer)
  }, [ms])
  return now
}

// 줄마다 앱(카탈로그) · 에이전트 이름(로스터)을 풀어 카드를 그린다. 모르는 id 는 id 그대로 보인다
function CardList({ rows, where, connectionName }) {
  const byId = useAppsById()
  const roster = useRosterById()
  const now = useNow(NOW_MS)
  const agentName = (id) => (roster.get(id) && roster.get(id).name) || humanizeId(id)       // 로스터에 없는 id(설계 어시스턴트 `del` …)는 사람 말로
  return rows.map((row) => {
    const who = requesterLine(row, { agentName, connectionName })
    const from = where === 'inbox' ? [who.name, originWords(row.origin)].filter(Boolean).join(' ') : ''
    return <ConnectCard key={row.id} row={row} app={byId.get(row.app) || null} agentName={agentName(row.target) || 'this agent'} from={from} now={now} where={where} />
  })
}

/** Inbox 가 그릴 줄 - 보이는 Inbox 일 때만 읽는다. 비면 Inbox 는 이 구역을 그리지 않는다. */
export function useInboxConnectRows(active = true) {
  const requests = useConnectRequests(active)
  // Inbox 를 떠나면(탭이 숨는다) 끝난 카드의 기억을 비운다 - 돌아왔을 때 사람이 할 일이 남은 요청만 보인다
  const [left, setLeft] = useState(0)
  useEffect(() => { if (!active) setLeft((n) => n + 1) }, [active])
  return useShownRows(requests.rows, openInInbox, left)
}

/** Inbox 의 한 구역 - `rows` 는 `useInboxConnectRows` 의 값이고 `agents` 는 개인 에이전트 목록(연결 id 를 이름으로 풀 때 쓴다). */
export function InboxConnectCards({ rows, agents = [] }) {
  const waiting = rows.filter((row) => isOpenStage(stageOf(row))).length
  const connectionName = (id) => (agents.find((a) => a.connection === id) || {}).name || id
  return (
    <section aria-label="Apps to connect" data-testid="inbox-app-requests" className="space-y-3">
      <CountTitle count={waiting}>Apps to connect</CountTitle>
      <CardList rows={rows} where="inbox" connectionName={connectionName} />
    </section>
  )
}

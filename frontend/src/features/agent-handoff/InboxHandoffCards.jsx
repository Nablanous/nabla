// Inbox 의 handoff 구역 — 에이전트가 일을 다른 에이전트에게 넘기자고 청한 기록. run 의 오케스트레이터 · 단일 노드가 앱 다리의 `request_handoff` 로 청한 것(D568)과
// 대화가 청한 것(Del 의 `request_handoff` - Nabla 의 Chat 화면이 있던 때와 TUI)이 같은 구역에 선다. Chat 의 턴 아래 카드는 그 화면과 함께 걷었으므로(D654) 여기가 유일한 자리다.
// 터미널 칸은 Chat 탭의 pane 트리에만 서므로 Approve 와 `Show terminal` 은 칸을 놓은 뒤 Chat 으로 간다(`onOpenChat`).
// 사람이 할 일이 남은 카드(대기 · 띄우는 중 · 실패)와 도는 카드는 늘 보이고, 끝난 카드는 Inbox 가 열려 있는 동안 한 번 보인 것만 남는다(Inbox 를 떠나면 그 기억을 비운다).
// 줄은 공용 주기가 읽는다(`useLiveRunHandoffs` - 출처를 가리지 않는 `GET /api/agent-handoffs`).
import { useEffect, useMemo, useRef, useState } from 'react'
import { useLiveRunHandoffs } from '../../lib/liveData.js'
import HandoffCard from './HandoffCard.jsx'
import { handoffRows, inboxRows, isOpenStage, stageOf } from './handoffModel.js'
import CountTitle from '../../components/CountTitle.jsx'

const NOW_MS = 30_000          // 만료 표시를 다시 재는 주기

function useNow(ms) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), ms)
    return () => clearInterval(timer)
  }, [ms])
  return now
}

/** Inbox 가 그릴 카드 줄 — `active` 가 거짓이면 읽지 않고, Inbox 를 떠날 때마다 본 카드의 기억을 새로 시작한다. */
export function useInboxHandoffRows(active = true) {
  const { rows } = useLiveRunHandoffs(active)
  // 떠난 횟수가 기억의 세대다 - 메모의 의존값이라 돌아온 첫 렌더부터 끝난 카드가 빠진다(같은 응답이면 줄 배열이 그대로라 기억만 비우면 메모가 옛 결과를 낸다)
  const [left, setLeft] = useState(0)
  useEffect(() => { if (!active) setLeft((n) => n + 1) }, [active])
  const seen = useRef({ epoch: 0, ids: new Set() })
  const now = useNow(NOW_MS)
  return useMemo(() => {
    if (seen.current.epoch !== left) seen.current = { epoch: left, ids: new Set() }
    const { ids } = seen.current
    return inboxRows(handoffRows(rows)).filter((row) => {
      const stage = stageOf(row, now)
      if (isOpenStage(stage) || stage === 'running') { if (active) ids.add(row.id); return true }
      return ids.has(row.id)
    })
  }, [rows, now, left, active])
}

/** `rows` 는 `useInboxHandoffRows` 의 값이고 `onOpenRun` 은 카드의 `Open run` 이 그 run 을 여는 길, `onOpenChat` 은 터미널 칸을 보이러 Chat 으로 가는 길이다. */
export default function InboxHandoffCards({ rows, onOpenRun = null, onOpenChat = null }) {
  const now = useNow(NOW_MS)
  const waiting = rows.filter((row) => isOpenStage(stageOf(row, now))).length
  return (
    <section aria-label="Handoffs" data-testid="inbox-handoffs" className="space-y-3">
      <CountTitle count={waiting}>Handoffs</CountTitle>
      {rows.map((row) => <HandoffCard key={row.id} row={row} now={now} onOpenRun={onOpenRun} onReveal={onOpenChat} />)}
    </section>
  )
}

// 캔버스 머리의 재료(D552) — 겹친 얼굴 · 상태 글. 화면(components/canvas/CanvasHeader.jsx)은 그리기만 한다.
// 상태의 낱말과 색은 Studio 의 실행 띠(BuildProgress)와 같은 표(format.statusLabel · statusStyle.stateTone)라 두 자리가 같은 말을 한다.
import { computeLayers } from './graph.js'
import { statusLabel } from './format.js'
import { stateTone } from './statusStyle.js'

/** 에이전트 자리 — 에이전트 · 연결한 모델 · 아직 고르지 않은 자리. 사람 승인 · 함수 · 중첩 팀 · 옛 패턴 블록은 아니다 */
export const isAgentSeat = (n) => !!n && typeof n === 'object' && (!n.kind || n.kind === 'agent')

/** 머리의 얼굴 — 자리에 붙은 에이전트를 왼쪽 층부터(같은 층은 적힌 순서) 한 번씩. 로스터 문서가 있으면 그 문서(이름 · 얼굴), 없으면 agent_ref */
export function headerFaces(structure, agentBy = {}) {
  const nodes = (structure?.graph?.nodes || []).filter((n) => n && typeof n === 'object' && n.id != null)
  const { layer } = computeLayers(nodes, structure?.graph?.edges || [])
  const seats = nodes.map((n, i) => ({ n, i })).filter(({ n }) => isAgentSeat(n) && n.agent_ref)
    .sort((a, b) => layer[a.n.id] - layer[b.n.id] || a.i - b.i)
  const seen = new Set()
  const out = []
  for (const { n } of seats) {
    if (seen.has(n.agent_ref)) continue
    seen.add(n.agent_ref)
    out.push(agentBy[n.agent_ref] || n.agent_ref)
  }
  return out
}

/** 머리의 상태 글 — 팀의 지금 run. run 은 useRun 의 status(idle · running · done · failed …), waiting 은 사람을 기다리는 노드가 있는가.
 *  쉬는 팀(idle)은 상태 글이 없다(null). 점이 숨쉬는 것은 사람을 기다릴 때뿐이다(카드의 점과 같다) */
export function teamStatus({ run = 'idle', waiting = false } = {}) {
  if (!run || run === 'idle') return null
  const key = run === 'running' && waiting ? 'waiting' : run
  return { key, label: statusLabel(key), tone: stateTone(key), pulse: key === 'waiting' }
}

// 스웜 지도의 선(D765) — 길은 배치(lib/swarmLayout.js)가 이미 정했다. xyflow 의 엣지를 쓰지 않는다: 고르고 잇는 선이 아니라 읽는 선이고, 세션이 수백이면
// 선마다 svg 와 손잡이 둘이 생긴다. 여기서는 판 하나가 전부를 그린다 — 카드 아래의 판(이어진 길)과, 고른 세션의 사정을 말하는 카드 위의 판.
//
// 지금 일이 흐르는 선만 파랗고, 줄기(코디네이터 → 에이전트 → 합치기) 위로는 꼬리를 끄는 점 하나가 받는 쪽으로 간다. 세션으로 가는 가지에는 점이 없다 -
// 도는 세션이 이미 제 표시를 돌리고 있어, 가지마다 움직이면 어수선하기만 하다. 점은 선의 길이와 상관없이 같은 빠르기다.
import { memo } from 'react'

const TAIL = 40                                             // 꼬리의 길이(px)
const PACE = 140                                            // 점이 1초에 가는 거리(px)
const FRAMES = 30                                           // 1초에 그리는 수 — 몇 시간씩 도는 화면이라 줄인다
const shift = (id) => [...id].reduce((n, c) => (n * 31 + c.charCodeAt(0)) % 997, 7) / 997   // 점들이 한꺼번에 출발하지 않게 선마다 다른 자리에서 시작한다

const Wire = memo(function Wire({ id, d, len, flow, tone, trunk }) {
  const seconds = Math.round(((len + TAIL) / PACE + 0.4) * 10) / 10
  const run = { animationDuration: `${seconds}s`, animationTimingFunction: `steps(${Math.round(seconds * FRAMES)})`, animationDelay: `${(-seconds * shift(id)).toFixed(2)}s` }
  return (
    <>
      <path d={d} className="swarm-wire" data-tone={flow ? 'flow' : tone || undefined} data-testid={flow ? 'swarm-flow' : 'swarm-wire'} />
      {flow && trunk && (
        <g className="swarm-run">
          <path d={d} className="swarm-tail" style={{ '--from': TAIL, '--to': -len, strokeDasharray: `${TAIL} ${len + TAIL}`, ...run }} />
          <path d={d} className="swarm-spark" style={{ '--from': 0, '--to': -len - TAIL, strokeDasharray: `0.1 ${len + TAIL * 2}`, ...run }} />
        </g>
      )}
    </>
  )
})

/** `edges` 는 배치의 선, `kin` 은 고른 세션이 기다린 조각 · 앞뒤 시도로 가는 점선(타일 사이의 골로 다닌다). `still` 이면 끝난 스웜이라 아무것도 흐르지 않는다. */
export default function SwarmWires({ edges, kin = [], still = false }) {
  return (
    <>
      <svg className="swarm-wires" aria-hidden="true">
        {edges.map((e) => <Wire key={e.id} id={e.id} d={e.d} len={e.len} flow={e.flow && !still} tone={e.tone} trunk={e.trunk} />)}
      </svg>
      {kin.length > 0 && (
        <svg className="swarm-wires swarm-wires-over" aria-hidden="true">
          {kin.map((e) => <path key={e.id} d={e.d} className="swarm-kin" data-testid="swarm-kin" data-kind={e.kind} />)}
        </svg>
      )}
    </>
  )
}

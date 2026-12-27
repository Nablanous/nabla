// 스윔레인 타임라인 — 행 = 에이전트(agent_ref), 막대 = 노드 실행 한 번(`node_state` 전이). (M3-B, D108)
// Traycer 의 통신 그래프가 이벤트 로그를 커서로 되감듯, 여기도 events.ndjson 한 벌이 원천이다.
// 막대를 누르면 그 노드의 패널이 열린다. 살아 있는 run 은 열린 막대가 '지금'까지 자란다.
//
// 레인의 얼굴은 AgentAvatar(캔버스 타일과 같은 벤더 로고, D118)이고 `roster` 로 로스터 편을 찾는다.
// 이름 칸은 자리가 있으면 넓다(`--lane`) - 에이전트의 이름이 `Shop Wording …` 으로 잘려 서로 같아 보이지 않게.
// 막대 색은 lib/statusStyle.js 의 barStyle 한 벌이다(끝난 막대는 무채색). 에이전트 · 단계 수와 걸린 시간은 그림이 이미 말하므로 제목의 툴팁에만 둔다(D769).
import { useContext, useEffect, useMemo, useState } from 'react'
import AgentAvatar, { HarnessMark } from './AgentAvatar.jsx'
import StateWord from './StateWord.jsx'
import { buildLanes } from '../lib/timeline.js'
import { agentNameOf } from '../lib/chatStatus.js'
import { displayName, statusLine, fmtDuration as fmtSeconds } from '../lib/format.js'
import { nodeIdName } from '../lib/nodeFamily.js'
import { barStyle } from '../lib/statusStyle.js'
import { PaneShown } from '../lib/paneShown.js'

export default function RunTimeline({ events = [], structure = null, onSelectNode, selectedNode = null, live = false, roster = null }) {
  // 살아 있는 run 은 1초마다 '지금'을 갱신해 열린 막대가 자라게 한다(가려진 자리에서는 쉬고 다시 보이면 곧바로 맞춘다)
  const [now, setNow] = useState(() => Date.now())
  const shown = useContext(PaneShown)
  useEffect(() => {
    if (!live || !shown) return undefined
    setNow(Date.now())
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [live, shown])
  const data = useMemo(() => buildLanes(events, structure, { now: live ? now : Date.now() }), [events, structure, live, now])
  const span = Math.max(1, data.tEnd - data.t0)
  const ticks = [0, 0.25, 0.5, 0.75, 1]

  if (!data.bars.length) return live ? <div className="px-5 py-3 text-xs text-dim">Waiting for the first node to start</div> : null

  return (
    <div className="@container px-4 py-3 text-2xs" data-testid="run-timeline">
      <div className="flex items-center gap-3 mb-2 text-xs text-dim">
        <span className="text-mut font-medium" title={`${data.lanes.length} agent${data.lanes.length === 1 ? '' : 's'} · ${data.bars.length} step${data.bars.length === 1 ? '' : 's'} · ${fmtSeconds(span)}`}>Timeline</span>
        {live && <StateWord tone="live">Live</StateWord>}
      </div>
      <div className="space-y-1.5 [--lane:7.5rem] @2xl:[--lane:12rem]">
        {data.lanes.map((lane) => {
          const agent = displayName(agentNameOf(roster, lane.agent)), doc = (roster || []).find((a) => a.id === lane.agent) || null
          return (
          <div key={lane.agent} className="flex items-center gap-2.5">
            <div className="w-(--lane) shrink-0 flex items-center gap-1.5 min-w-0" title={agent}>
              <AgentAvatar agent={doc} agentRef={lane.agent} size={14} />
              <span className="truncate text-mut">{agent}</span>
              <HarnessMark agentRef={lane.agent} />
            </div>
            <div className="relative flex-1 h-[18px] rounded bg-bg border border-line overflow-hidden">
              {lane.bars.map((b, i) => {
                const left = ((b.start - data.t0) / span) * 100
                const width = Math.max(0.6, ((b.end - b.start) / span) * 100)
                const on = selectedNode && (b.node === selectedNode || b.node.split('#')[0] === selectedNode)
                const name = nodeIdName(b.node, doc)
                const label = `${name}${b.iteration > 1 ? ` · iteration ${b.iteration}` : ''} · ${statusLine(b.state, b.reason)} · ${fmtSeconds(b.end - b.start)}`
                return (
                  <button key={i} type="button"
                    onClick={() => onSelectNode && onSelectNode(b.node.split('#')[0])}
                    title={label} aria-label={label}
                    className={`absolute top-[2px] bottom-[2px] rounded-sm text-2xs leading-none px-1 overflow-hidden whitespace-nowrap text-left transition ${on ? 'outline outline-1 outline-ink' : ''}${b.open ? ' node-bar-live' : ''}`}
                    style={{ left: `${left}%`, width: `${width}%`, ...barStyle(b.state) }}>
                    {width > 6 ? name : ''}
                  </button>
                )
              })}
            </div>
          </div>
          )
        })}
        <div className="-mt-0.5 flex justify-between pl-[calc(var(--lane)+0.625rem)] text-dim tabular-nums">
          {ticks.map((t) => <span key={t}>{fmtSeconds(span * t)}</span>)}
        </div>
      </div>
    </div>
  )
}

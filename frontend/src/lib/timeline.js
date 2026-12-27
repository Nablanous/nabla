// 스윔레인 타임라인 데이터 — `node_state` 전이(이벤트 v2)를 에이전트별 막대로 접는다.
// 원천은 `GET /api/runs/{id}/events`(events.ndjson) 또는 라이브 WS 이벤트. 둘 다 `ts` 를 든다.
// M2 이전 실행(events.ndjson 없음)은 막대가 없다 — 그때는 화면이 그렇게 말한다.
import { isTerminalState } from './liveState.js'

const parseTs = (ev) => {
  if (ev.ts) { const t = Date.parse(ev.ts); if (!Number.isNaN(t)) return t }
  return typeof ev._t === 'number' ? ev._t : NaN
}

export function buildLanes(events = [], structure = null, { now = Date.now() } = {}) {
  const agentOf = {}
  for (const n of structure?.graph?.nodes || []) if (n.agent_ref) agentOf[n.id] = n.agent_ref
  const laneOf = (node, agentId) => agentId || agentOf[(node || '').split('#')[0].split('.')[0]] || node
  const hasV2 = events.some((e) => e.event === 'node_state')
  let t0 = null
  const open = {}
  const bars = []
  const touch = (t) => { if (!Number.isNaN(t) && (t0 === null || t < t0)) t0 = t }
  for (const ev of events) {
    const ts = parseTs(ev)
    if (ev.event === 'run_start' && !Number.isNaN(ts)) t0 = t0 === null ? ts : Math.min(t0, ts)
    if (Number.isNaN(ts)) continue
    touch(ts)
    if (hasV2) {
      if (ev.event !== 'node_state' || !ev.node) continue
      const key = `${ev.node}#${ev.iteration ?? 1}`
      const cur = open[key] || { node: ev.node, iteration: ev.iteration ?? 1, agent: laneOf(ev.node, ev.agent_id), start: ts, state: ev.state }
      if (ev.state === 'queued') { cur.queuedAt = ts; cur.state = 'queued'; open[key] = cur; continue }
      if (ev.state === 'running') { cur.start = ts; cur.state = 'running'; open[key] = cur; continue }
      if (ev.state === 'waiting') { cur.state = 'waiting'; cur.waitingAt = ts; open[key] = cur; continue }
      if (isTerminalState(ev.state)) {
        cur.end = ts; cur.state = ev.state; cur.reason = ev.reason || null
        if (!cur.start) cur.start = cur.queuedAt || ts
        bars.push(cur); delete open[key]
      }
    } else {
      // 옛 이벤트(M2 이전 라이브 스트림) — node_start/node_end 짝
      if (ev.event === 'node_start' && ev.node) {
        const key = `${ev.node}#${ev.iteration ?? 1}`
        open[key] = { node: ev.node, iteration: ev.iteration ?? 1, agent: laneOf(ev.node, ev.agent_id), start: ts, state: 'running' }
      } else if ((ev.event === 'node_end' || ev.event === 'node_skipped') && ev.node) {
        const key = `${ev.node}#${ev.iteration ?? 1}`
        const cur = open[key] || { node: ev.node, iteration: ev.iteration ?? 1, agent: laneOf(ev.node, ev.agent_id), start: ts, state: 'running' }
        cur.end = ts
        cur.state = ev.event === 'node_skipped' ? 'skipped' : (ev.status === 'ok' ? 'done' : ev.status === 'stopped' ? 'stopped' : 'failed')
        bars.push(cur); delete open[key]
      }
    }
  }
  for (const cur of Object.values(open)) {
    if (!cur.start) cur.start = cur.queuedAt || t0 || now
    cur.end = now; cur.open = true
    bars.push(cur)
  }
  const tEnd = bars.reduce((m, b) => Math.max(m, b.end || 0), t0 || 0)
  const lanes = []
  const byAgent = new Map()
  for (const b of bars.sort((a, c) => a.start - c.start)) {
    if (!byAgent.has(b.agent)) { const l = { agent: b.agent, bars: [] }; byAgent.set(b.agent, l); lanes.push(l) }
    byAgent.get(b.agent).bars.push(b)
  }
  return { t0: t0 ?? now, tEnd: Math.max(tEnd, (t0 ?? now) + 1000), lanes, bars }
}

// 걸린 시간 표기는 lib/format.js 의 fmtDuration 한 곳이다(D118 R10 — 옛 fmtSeconds)

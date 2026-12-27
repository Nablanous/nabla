import { useCallback, useEffect, useRef, useState } from 'react'
import { api, checkStreamAuth } from '../api.js'

// 동일한 폴링 스냅샷은 그대로 둔다. 출력 pane이 같은 이력을 다시 쓰거나 스크롤을 되감지 않게 한다.
export function mergeRunEvents(previous, incoming) {
  let samePrefix = true
  const next = incoming.map((event, index) => {
    const { _t, ...old } = previous[index] || {}
    if (samePrefix && previous[index] && JSON.stringify(old) === JSON.stringify(event)) return previous[index]
    samePrefix = false
    return { ...event, _t: Date.parse(event.ts) || Date.now() }
  })
  return samePrefix && next.length === previous.length ? previous : next
}

// 스트림 이벤트를 모아서 한 번에 싣는 간격(ms). 출력 조각(node_output)은 초당 수십 개가 오는데, 옛 판은 조각마다
// setEvents 로 Chat·캔버스 전체를 다시 그렸다(D118 감사 F-6). requestAnimationFrame 이 아니라 타이머인 이유:
// 백그라운드 탭에서는 rAF 가 서지 않아 이벤트가 쌓이기만 한다.
const EVENT_BATCH_MS = 50
// 한 묶음을 그리는 데 오래 걸리는 화면에서는 그 세 배를 쉬고 다음 묶음을 싣는다 — 세션이 천인 스웜은 사건이 초당 수백 개 오고 그때마다 전부를
// 다시 셈하면 누름이 먹지 않는다(D851). 가벼운 화면은 그대로 50ms 다
const SLOWEST_BATCH_MS = 1000
export const batchPace = (drawnMs) => Math.min(SLOWEST_BATCH_MS, Math.max(EVENT_BATCH_MS, Math.round(drawnMs * 3)))

// 단일 run 의 생명주기: 시작 → WS 이벤트 스트리밍 → 최종 결과.
// 모든 소켓 핸들러는 identity 가드(wsRef.current === ws)를 통과해야 한다 —
// 연속 실행/재부착 시 옛 소켓 이벤트가 새 run 상태를 오염시키지 않게. 모아 둔 이벤트도 재부착·리셋 때 버린다.
export function useRun() {
  const [runId, setRunId] = useState(null)
  const [events, setEvents] = useState([])
  const [runDetail, setRunDetail] = useState(null)
  const [warnings, setWarnings] = useState([])
  const [status, setStatus] = useState('idle') // idle | running | done | failed | aborted_budget | verification_failed | error
  const wsRef = useRef(null)
  const generation = useRef(0)
  const statusRef = useRef('idle')
  const pendingRef = useRef([])      // 아직 안 실은 이벤트(도착 순서 그대로)
  const flushTimerRef = useRef(null)
  const sentAtRef = useRef(0)        // 마지막 묶음을 실은 때 — 그 묶음이 다 그려지면 0
  const paceRef = useRef(EVENT_BATCH_MS)
  // WS 로 받은 run 이벤트 수 — 폴링 폴백의 첫 `since`. 서버의 run WS 는 붙을 때마다 메모리 핸들의 `events` 를 0번부터
  // 보내고(`result` 는 목록 밖), `GET /api/runs/{id}?since=N` 도 같은 `events[N:]` 번호를 쓴다(V2-F-11).
  const receivedRef = useRef(0)

  const flushEvents = () => {
    clearTimeout(flushTimerRef.current); flushTimerRef.current = null
    const batch = pendingRef.current
    if (!batch.length) return
    pendingRef.current = []
    sentAtRef.current = performance.now()
    setEvents((p) => p.concat(batch))
  }
  useEffect(() => {
    if (!sentAtRef.current) return
    paceRef.current = batchPace(performance.now() - sentAtRef.current)
    sentAtRef.current = 0
  }, [events])
  const dropPending = () => { clearTimeout(flushTimerRef.current); flushTimerRef.current = null; pendingRef.current = [] }

  useEffect(() => () => {
    generation.current += 1
    const ws = wsRef.current
    wsRef.current = null
    dropPending()
    try { ws?.close() } catch {}
  }, [])

  const setSt = (s) => { statusRef.current = s; setStatus(s) }

  const attach = useCallback((id) => {
    generation.current += 1
    if (wsRef.current) { try { wsRef.current.close() } catch {} wsRef.current = null }
    dropPending()
    receivedRef.current = 0
    setRunId(id)
    setEvents([])
    setRunDetail(null)
    setWarnings([])
    setSt('running')

    const ws = new WebSocket(api.streamUrl(id))
    wsRef.current = ws

    const terminal = (r) => {
      setRunDetail(r)
      setSt(r.status === 'completed' ? 'done' : (r.status || 'done'))
    }

    ws.onmessage = (m) => {
      if (wsRef.current !== ws) return
      const ev = JSON.parse(m.data)
      // 결과 앞의 이벤트를 먼저 싣는다 — 순서가 바뀌면 끝난 run 에 늦은 running 이 얹힌다. 기록이 큰 run 의 결과에는 `run` 이 없다(D851) —
      // 서버가 이어 소켓을 닫고, 아래 onclose 가 끝난 run 을 읽어 온다
      if (ev.event === 'result') { flushEvents(); if (ev.run) terminal(ev.run) }
      // _t = 도착 시각. 서버 이벤트에는 타임스탬프가 없어서, 블록별 로그의 경과 시간(+3.2s)은
      // 이 값으로만 계산된다. 재부착(attach)하면 0부터 다시 — 라이브 관전용 상대 시간이다.
      else {
        const some = ev.event === 'batch' ? ev.events : [ev]
        const _t = Date.now()
        receivedRef.current += some.length
        for (const one of some) pendingRef.current.push({ ...one, _t })
        if (!flushTimerRef.current) flushTimerRef.current = setTimeout(flushEvents, paceRef.current)
      }
    }
    ws.onerror = () => {
      // 여기서 터미널 상태를 세팅하면 onclose 의 'running' 가드에 걸려
      // 폴링 폴백이 영영 안 돈다(절전/소켓 드롭 시). 실패 판정은 onclose 폴링에 일원화.
      console.warn(`run ${id} stream socket error — falling back to onclose polling`)
    }
    ws.onclose = async () => {
      if (wsRef.current !== ws) return
      await checkStreamAuth()
      if (wsRef.current !== ws) return
      flushEvents()   // 소켓이 닫히기 전에 온 것부터 싣는다 — 아래 폴링이 서버 목록으로 접는다
      if (statusRef.current !== 'running') return
      // 결과를 못 받고 닫힘(서버 재시작 등) → terminal 상태까지 폴링 폴백. 커서로 읽는다(V2-F-11) — 옛 판은 2초마다
      // 이벤트 전량(출력 조각 전부)을 다시 받았다. 첫 `since` 는 WS 로 받은 개수(같은 번호 체계).
      //  · running 응답에 `next` 가 있고 `next - events.length === since` 면 커서 응답이다 — 이어 붙이고 since = next.
      //  · 그 밖의 running 응답(전량 — 메모리 핸들이 없거나 옛 서버)은 이어 붙이지 않고 갈아 끼운다(mergeRunEvents).
      //  · running 이 아니면 끝난 run 의 run.json 이다 — `since` 는 무시됐다 — 결과로 갈아 끼운다.
      let since = receivedRef.current
      while (wsRef.current === ws && statusRef.current === 'running') {
        try {
          const r = await api.run(id, since)
          if (wsRef.current !== ws || statusRef.current !== 'running') return
          if (r && r.status && r.status !== 'running') { terminal(r); return }
          // 소켓이 끊겨도 실행은 계속된다. 서버 이벤트와 라이브 스냅샷(node_states)을 함께 반영한다.
          let nextCursor = Number.isInteger(r?.next) ? r.next : null
          if (Array.isArray(r?.events)) {
            if (Number.isInteger(r.next) && r.next - r.events.length === since) {
              if (r.events.length) {
                const t = Date.now()
                const tail = r.events.map((ev) => ({ ...ev, _t: Date.parse(ev.ts) || t }))
                setEvents((previous) => previous.concat(tail))
              }
              since = r.next
            } else {
              setEvents((previous) => mergeRunEvents(previous, r.events))
              since = Number.isInteger(r.next) ? r.next : r.events.length
              if (nextCursor === null) nextCursor = since
            }
          }
          if (r && r.node_states && typeof r.node_states === 'object') {
            const snap = {
              run_id: r.run_id || id,
              status: 'running',
              ...(nextCursor !== null ? { next: nextCursor } : {}),
              node_states: r.node_states,
            }
            setRunDetail((previous) => (
              previous && previous.status && previous.status !== 'running' ? previous : snap
            ))
          }
        } catch (e) {
          // run 자체가 사라짐(404) → 이때만 error 확정. 일시 네트워크 오류는 계속 재시도.
          if (e && e.status === 401) return
          if (e && e.status === 404) {
            if (wsRef.current === ws && statusRef.current === 'running') setSt('error')
            return
          }
        }
        if (wsRef.current !== ws || statusRef.current !== 'running') return
        await new Promise((res) => setTimeout(res, 2000))
      }
    }
  }, [])

  const start = useCallback(async (body) => {
    // 초기화 · 화면 이탈 · 다른 실행이 앞섰으면 서버 실행은 Runs에 남기고 이 화면에는 연결하지 않는다.
    const mine = ++generation.current
    let result
    try {
      result = await api.createRun(body)
    } catch (error) {
      if (mine !== generation.current) return null
      throw error
    }
    if (mine !== generation.current) return null
    const { run_id, warnings = [] } = result
    attach(run_id)
    setWarnings(warnings)
    return run_id
  }, [attach])

  const reset = useCallback(() => {
    generation.current += 1
    if (wsRef.current) { try { wsRef.current.close() } catch {} wsRef.current = null }
    dropPending()
    receivedRef.current = 0
    setRunId(null); setEvents([]); setRunDetail(null); setWarnings([]); setSt('idle')
  }, [])

  // 실행 중지 — 서버가 다음 모델 호출 직전에 멈추고 결과(stopped)를 스트림으로 보낸다.
  // 실패는 던지지 않고 돌려준다(성공이면 null, 실패면 Error) — 결과를 안 보는 호출부(Chat 의 Esc)는 그대로 두고,
  // Build · Runs 의 Stop 단추는 받아서 오류 줄로 보인다(옛 판은 실패를 삼켜 눌러도 아무 일 없는 것처럼 보였다).
  const stop = useCallback((id) => {
    const target = id || runId
    if (!target) return Promise.resolve(null)
    return api.stopRun(target).then(() => null, (e) => e)
  }, [runId])

  return { runId, events, runDetail, warnings, status, start, attach, reset, stop }
}

// 하네스 카탈로그 스캔(`GET /api/registry/roster/scan?include_missing=true` — api.scanAgents) — Agent Hub 의 Add agent 창과 Studio 의 "Agent on this computer"(D523)가
// 같이 쓴다. 늘 표 전체를 받는다(S12 — "무엇을 깔 수 있나" 는 목록이 전체일 때만 보인다). 겹친 스캔은 마지막에 시작한 것만 받는다 — Enter 로 이어
// 들이면 들인 뒤의 다시 읽기가 둘 겹치고, 먼저 시작한 옛 목록이 늦게 와서 새 목록을 덮던 자리다(Add agent 창은 들인 행을 다음 목록이 올 때까지만
// `Added ✓` 로 겹쳐 그리므로 옛 목록이 이기면 방금 들인 행이 다시 Add 가 된다, D518).
import { useRef, useState } from 'react'
import { api } from '../api.js'

/** `{scan, scanning, doScan}` — scan 은 null(안 돌림) · [](찾은 것 없음) · 행 목록. `onError(message)` 는 실패한 스캔의 말을 받는다. */
export function useAgentScan(onError = null) {
  const [scan, setScan] = useState(null)
  const [scanning, setScanning] = useState(false)
  const seqRef = useRef(0)
  const errRef = useRef(onError)
  errRef.current = onError
  const doScan = async () => {
    const seq = ++seqRef.current
    setScanning(true)
    try {
      const rows = await api.scanAgents(true)
      if (seq === seqRef.current) setScan(rows)
    } catch (e) {
      if (seq === seqRef.current) { setScan([]); errRef.current?.(e.message) }
    } finally {
      if (seq === seqRef.current) setScanning(false)
    }
  }
  return { scan, scanning, doScan }
}

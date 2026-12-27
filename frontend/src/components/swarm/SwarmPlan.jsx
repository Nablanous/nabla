// 스웜 팀의 설계도(D765) — Studio 의 캔버스 자리. 돌기 전의 팀을 실행 지도와 같은 그림으로 그리므로, 실행하면 그 자리가 살아 있는 지도로 바뀐다.
// 자리는 저절로 선다(스웜에는 사람이 그을 선이 없다). 팀 문서에 저장된 좌표는 건드리지 않는다 — Workflow 로 되돌리면 그린 그래프가 그대로다.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import SwarmMap from './SwarmMap.jsx'
import { api } from '../../api.js'
import { planOf } from '../../lib/swarm.js'

const typing = (el) => !!el?.closest?.('input, textarea, select, [contenteditable="true"]')

/** `selected` 는 고른 노드 id 들 · `errors` 는 검증 오류가 난 노드 id 들 · `header` 는 왼쪽 위의 팀 이름 줄. 코디네이터와 합치기 카드는 팀 설정을 연다(`onSettings`). */
export default function SwarmPlan({ team, roster = [], models = [], selected = [], errors, header = null, onSelect, onClear, onSettings, onAdd, onDelete }) {
  const [survey, setSurvey] = useState(null)
  // 계정의 남은 양은 덤이다 — 못 읽으면 카드가 모델 이름을 말한다
  useEffect(() => {
    let alive = true
    api.swarmWorkers().then((got) => { if (alive) setSurvey(got) }).catch(() => {})
    return () => { alive = false }
  }, [])
  const doc = useMemo(() => planOf(team, { roster, survey, errors }), [team, roster, survey, errors])
  const pick = useMemo(() => (selected.length === 1 ? { type: 'seat', id: selected[0] } : null), [selected])
  const act = useRef(null)
  act.current = { onSelect, onClear, onSettings, onAdd }
  const onPick = useCallback((next) => {
    if (!next) act.current.onClear()
    else if (next.type === 'seat') act.current.onSelect(next.id)
    else if (next.type === 'add') act.current.onAdd()
    else act.current.onSettings()
  }, [])
  const onKeyDown = (e) => {
    if (!['Delete', 'Backspace'].includes(e.key) || !selected.length || typing(e.target)) return
    e.preventDefault()
    onDelete(selected)
  }
  return (
    <div className="h-full" data-testid="swarm-plan" onKeyDown={onKeyDown}>
      <SwarmMap doc={doc} roster={roster} models={models} pick={pick} onPick={onPick} header={header} />
    </div>
  )
}

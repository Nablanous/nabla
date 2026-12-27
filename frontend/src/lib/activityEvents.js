// 활동 목록의 변화를 사건으로 읽는 순수 규칙(ux12-traycer-extras). `lib/liveData.js` 의 3초 폴링이 한 번 끝날 때마다 앞 목록과 이번 목록을
// 비교해 "run 이 끝났다" · "노드가 기다리기 시작했다" 를 알린다. 새 요청은 없다 — 이미 읽은 두 목록을 견줄 뿐이다.
//
// 처음 읽은 목록은 **기준선**이다(`hadBaseline` 거짓): 페이지를 열었을 때 이미 도는 run 이나 이미 기다리는 노드는 사건이 아니다.
// 3초 안에 시작해 끝난 run 은 목록에 한 번도 안 나와 사건이 되지 않는다(폴링 주기를 안 바꾸는 한 닫을 수 없는 한계).

/** 사람이 읽는 run 이름 — 팀 이름, 없으면 질문 앞부분, 없으면 id. */
export function runName(run) {
  const r = run && typeof run === 'object' ? run : {}
  const name = typeof r.structure_name === 'string' && r.structure_name.trim() ? r.structure_name.trim() : ''
  if (name) return name
  const q = typeof r.query === 'string' ? r.query.trim() : ''
  return q || String(r.run_id || '')
}

const waitKey = (w) => `${w.run_id}\u0000${w.node}`

/** 앞 목록(`prevRuns` · `prevWaiting`)과 이번 목록(`nextRuns` · `nextWaiting`)의 차이 — `{type:'ended'|'waiting', run_id, name, node?}[]`.
 *  `waiting*` 는 `{run_id, node, name}` 배열이다. */
export function diffActivity({ prevRuns, prevWaiting, nextRuns, nextWaiting, hadBaseline }) {
  if (!hadBaseline) return []
  const events = []
  const nextIds = new Set((nextRuns || []).map((r) => r && r.run_id))
  for (const r of prevRuns || []) {
    if (r && r.run_id && !nextIds.has(r.run_id)) events.push({ type: 'ended', run_id: r.run_id, name: runName(r) })
  }
  const before = new Set((prevWaiting || []).map(waitKey))
  for (const w of nextWaiting || []) {
    if (!before.has(waitKey(w))) events.push({ type: 'waiting', run_id: w.run_id, node: w.node, name: w.name })
  }
  return events
}

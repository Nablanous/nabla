// 결정론 노드(`kind: "function"`, D132) — 모델을 부르지 않고 상류 출력을 코드로 합치는 노드.
// 이름과 인자는 백엔드 `backend/functions.py` 의 FUNCTIONS 와 같다(`tests/governance/test_function_catalog_parity.py`
// 가 두 표를 대조한다). 함수를 더하면 그 표·스키마 enum·이 표를 같은 커밋에서 고친다.

export const isFunctionNode = (node) => node?.kind === 'function'

// args: 그 함수가 읽는 인자(순서 = 편집 패널의 칸 순서). required: 없으면 저장이 거절되는 인자.
export const FUNCTIONS = [
  { name: 'vote', label: 'Vote', output: 'JSON',
    summary: 'Counts votes and picks a winner',
    detail: 'A value wins when it has a majority of all incoming nodes (or the quorum) and no tie. Outputs decided, winner, votes, ballots, missing, tally and cast.',
    args: ['field', 'quorum'], required: ['field'] },
  { name: 'pick', label: 'Pick', output: 'text',
    summary: 'Passes on the answer a judge chose',
    detail: 'The judge names a candidate by node name, by the letter it saw (A, B, C) or by position. The chosen output is not rewritten or cut.',
    args: ['selector', 'field'], required: ['selector', 'field'] },
  { name: 'concat', label: 'Join', output: 'text',
    summary: 'Joins the incoming answers in order',
    detail: 'Branches that did not run and outputs that are empty or failed are left out. With one branch running it passes that answer on as is.',
    args: ['separator', 'labels'], required: [] },
  { name: 'collect', label: 'Collect', output: 'JSON',
    summary: 'Gathers a list from the incoming answers',
    detail: 'Outputs items, count, sources, missing and dropped. The items list can feed a spawn edge.',
    args: ['field', 'unique', 'limit'], required: ['field'] },
  { name: 'release', label: 'Release', output: 'text',
    summary: 'Passes an answer on only when the judge approves',
    detail: 'Reads the judge field; when it equals the value, the one other incoming output goes out unchanged. Anything else holds it back.',
    args: ['selector', 'field', 'equals'], required: ['selector', 'field', 'equals'] },
]

export const functionSpec = (name) => FUNCTIONS.find((f) => f.name === name) || null

/** 캔버스 캡션·패널 머리에 쓰는 한 줄 — `Vote · answer`. */
export function functionLine(node) {
  const decl = node?.function || {}
  const spec = functionSpec(decl.name)
  if (!spec) return decl.name ? `unknown function ${decl.name}` : 'function'
  const about = decl.field || decl.selector
  return about ? `${spec.label} · ${about}` : spec.label
}

/** 새 결정론 노드의 선언 — 필수 인자는 고를 수 있는 값으로 채워 둔다(빈 채로 두면 저장이 거절된다). */
export function seedFunction(name, sources = []) {
  const decl = { name }
  if (name === 'vote') decl.field = 'answer'
  if (name === 'collect') decl.field = 'items'
  if (name === 'pick') { decl.selector = sources[sources.length - 1] || ''; decl.field = 'best' }
  if (name === 'release') { decl.selector = sources[sources.length - 1] || ''; decl.field = 'verdict'; decl.equals = 'pass' }
  return decl
}

/** 함수를 바꾼다 — 새 함수가 읽지 않는 인자는 걷고(남기면 저장이 거절된다) 빠진 필수 인자는 채운다. */
export function switchFunction(node, name, sources = []) {
  const spec = functionSpec(name)
  if (!spec) return
  const old = node.function || {}
  const next = { ...seedFunction(name, sources) }
  for (const key of spec.args) if (old[key] !== undefined && old[key] !== '') next[key] = old[key]
  node.function = next
}

/** 인자 하나를 쓴다 — 빈 값이면 키를 지운다(기본값을 저장하지 않는다). */
export function setFunctionArg(node, key, value) {
  const decl = { ...(node.function || {}) }
  if (value === undefined || value === null || value === '') delete decl[key]
  else decl[key] = value
  node.function = decl
}

/** 이 노드로 들어오는 엣지의 출발지(선언 순서, 스폰 엣지 제외) — 결정론 노드가 읽는 것. */
export const functionSources = (graph, nodeId) =>
  (graph?.edges || []).filter((e) => e.to === nodeId && !e.spawn).map((e) => e.from)
    .filter((id, i, all) => all.indexOf(id) === i)

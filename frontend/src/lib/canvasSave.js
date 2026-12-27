// Save as · Duplicate 가 서버에 쓴 사본을 캔버스로 들이는 판정 — React 없이 node 시험이 그대로 잰다(components/StructureEditor.jsx 가 쓴다).
//
// 사본을 쓰는 요청은 이름 상자 · 목록 읽기 · 저장을 차례로 기다린다. 그사이 사람은 캔버스를 계속 만진다 - 노드를 더하거나, 되돌리거나, 다른 팀을 연다.
// 옛 판은 응답이 오면 묻지 않고 캔버스를 요청을 보낼 때의 사본으로 바꾸고 되돌리기 이력을 비웠다: 요청 중의 편집이 사라졌고(이력도 비어 되찾을 수 없었다),
// 다른 팀으로 옮겼으면 그 캔버스와 그 이력이 통째로 사본에 덮였다. 일반 저장(saveWorking)이 이미 하는 것과 같은 두 가지를 여기서 정한다:
//   1. 응답이 아직 그 캔버스의 것인가(캔버스 세대와 문서 id) - 아니면 캔버스의 어떤 상태도 건드리지 않는다.
//   2. 그 캔버스에서 요청 중에 무엇이 움직였는가(편집 · 되돌리기 · 다시 실행) - 움직였으면 편집을 사본 위에 얹어 남기고, 이력의 사본들도 그 사본의 신원으로 옮긴다.
import { sameDocument } from './repositoryMerge.js'

// 사본의 meta 가 바탕이다(새 id · 이름 · 상태, 서버가 채운 칸). 그 위에 `mine` 이 요청을 보낼 때의 meta(`sent`)와 다르게 들고 있는 칸만 얹는다 -
// 사람이 요청 중에(이력의 사본이면 그 전에) 고친 칸이다. id 는 사람이 고치는 칸이 아니라서 언제나 사본의 것이다(옛 id 가 남으면 다음 저장이 원본을 덮는다).
function metaOnCopy(mine, sent, saved) {
  const meta = { ...saved }
  for (const key of new Set([...Object.keys(sent), ...Object.keys(mine)])) {
    if (key === 'id' || sameDocument(mine[key], sent[key])) continue
    if (key in mine) meta[key] = mine[key]
    else delete meta[key]
  }
  return meta
}

/** 문서 하나(캔버스의 작업본이나 되돌리기 이력의 사본)를 저장된 사본의 신원으로 옮긴다 — 내용은 `doc` 의 것, id · 기준 판과 사본이 정한 meta 칸은 `copy` 의 것.
 *  `from` 은 요청을 시작할 때의 작업본이다 - `doc` 이 그것과 다르게 든 meta 칸은 사람의 편집이라 남긴다. */
export function ontoCopy(doc, from, copy) {
  return { ...doc, base_version: copy.base_version, meta: metaOnCopy(doc.meta || {}, from.meta || {}, copy.meta || {}) }
}

/** 요청을 시작할 때의 캔버스 표 — 캔버스 세대와 되돌리기 이력(`{ past, future }` - 문서를 JSON 글로 든 목록)의 사본. 이름을 묻기 **전에** 뗀다: 상자가 떠 있는
 *  사이에도 늦은 열기가 닿을 수 있다. 이력은 목록만 베낀다 - 안의 글은 바뀌지 않고, 목록은 편집 · 되돌리기가 그 자리에서 고친다. */
export function canvasTicket(gen, history) {
  return { gen, past: [...(history?.past || [])], future: [...(history?.future || [])] }
}

// 이력이 표를 뗀 뒤로 그대로인가 - 길이만 보면 "편집 하나 뒤 되돌리기 하나" 가 "다시 실행 하나가 남아 있던 이력" 과 같아 보인다
const sameTrail = (now, ticket) => ['past', 'future'].every((side) => {
  const a = now?.[side] || []
  const b = ticket[side] || []
  return a.length === b.length && a.every((snap, i) => snap === b[i])
})

/**
 * 사본을 쓰는 요청의 응답이 왔을 때 캔버스에 무엇을 둘지.
 *   `ticket` · `from` 은 요청을 시작할 때의 캔버스 표(canvasTicket)와 작업본, `nowGen` · `current` · `history` 는 지금의 세대 · 작업본 · 이력, `copy` 는 서버가 쓴 사본이다.
 * 돌려주는 값:
 *   `null` — 그 캔버스가 아니다(다른 문서가 들어왔다 · 닫혔다). 캔버스 · 이력 · 저장 표지를 건드리지 않는다.
 *   `{ doc, history: null }` — 요청 중에 움직인 것이 없다. 사본이 그대로 캔버스의 새 문서이고 이력은 새로 시작한다(전과 같다).
 *   `{ doc, history }` — 요청 중에 캔버스가 움직였다. `doc` 은 그 편집을 사본 위에 얹은 작업본이다(저장된 사본과 달라 저장되지 않은 변경으로 남는다. 편집을 되돌려
 *      내용이 보낸 것과 같아졌으면 사본 그대로다 - 서버가 고쳐 쓴 칸이 변경으로 보이지 않게). `history` 는 버리지 않고 사본의 신원으로 옮긴 이력이다 -
 *      되돌리면 그 편집 앞의 판으로, 다시 실행하면 그 편집으로 가되 어느 쪽도 원본의 id 로 돌아가지 않는다.
 */
export function landCopy({ ticket, nowGen, from, current, copy, history = null }) {
  if (nowGen !== ticket.gen || !current || current.meta?.id !== from.meta?.id) return null
  const untouched = sameDocument(current, from)
  if (untouched && sameTrail(history, ticket)) return { doc: copy, history: null }
  const move = (snap) => JSON.stringify(ontoCopy(JSON.parse(snap), from, copy))
  return { doc: untouched ? copy : ontoCopy(current, from, copy),
    history: { past: (history?.past || []).map(move), future: (history?.future || []).map(move) } }
}

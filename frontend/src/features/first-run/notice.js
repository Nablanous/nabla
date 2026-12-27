// 첫 실행 안내의 판정과 글(UI6 - D498 이 D151 1 을 개정했다: 앱이 열릴 때 이 PC 의 에이전트를 찾아 들이고 알린다).
// 순수 모듈이다 - 가져오는 모듈이 하나도 없고 React 도 DOM 도 브라우저 전역도 부르지 않아서 노드 시험이 표로 잰다(tests/surface/test_first_run_notice_logic.py).
// 이름을 화면 모양으로 바꾸는 일(`displayName` 은 HTML 엔터티를 풀려고 DOM 을 쓴다)은 호출 쪽이 `nameOf` 로 넘긴다.
// 자동으로 도는 길이라 응답의 모양이 어긋나도 던지지 않는다 - 모든 함수가 전체 함수이고, 어긋난 입력은 "알릴 것 없음" 쪽으로 접힌다.
//
//   registeredCount(roster)      등록 에이전트 수. 배열이 아니면 null(모름).
//   addedAgents(out)             adopt-all 응답에서 이번에 들인 편만.
//   noticeFor(before, result)    { kind, added, needsSignIn, needsReview } - 알릴지, 어떤 모양으로 알릴지, 무엇이 막혔는지.
//   noticeCopy(notice, nameOf)   안내 카드의 { title, lines }.
//   toastCopy(notice, nameOf)    토스트 한 줄.
//   shortName(agent, nameOf)     줄과 얼굴 칩이 같이 쓰는 줄인 이름.

/** 얼굴 칩으로 그리는 최대 수 - 넘치면 호출 쪽이 `+n` 칩 하나로 접는다. */
export const FACES_MAX = 4
/** 줄 · 칩 · 토스트에 싣는 이름의 최대 글자 수 - 넘으면 앞 NAME_MAX - 1 글자 + `…`. */
export const NAME_MAX = 24

const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
const hasId = (agent) => agent.id !== undefined && agent.id !== null && agent.id !== ''

// 내장 설계 어시스턴트 Del - 로스터에 늘 있지만 이 PC 에서 찾아 들인 것이 아니다. 등록 수에도 들인 목록에도 세지 않는다
// (세면 "등록이 0 이던 뿌리" 가 영영 서지 않는다).
const isDel = (agent) => agent.platform_agent === true || agent.id === 'del'

/** 등록된 에이전트 수 - 첫 실행(0)의 근거다. 읽지 못했으면(배열이 아니면) null 이고, null 은 0 이 아니다. */
export function registeredCount(roster) {
  if (!Array.isArray(roster)) return null
  return roster.filter((agent) => isObject(agent) && !isDel(agent)).length
}

/** adopt-all 응답의 `added` 에서 실제로 들인 에이전트만 - 객체가 아닌 것 · Del · 같은 id 의 되풀이를 거르고 순서는 지킨다.
 *  id 가 없는 편은 되풀이인지 가릴 수 없어 그대로 둔다. */
export function addedAgents(out) {
  const list = out?.added
  if (!Array.isArray(list)) return []
  const seen = new Set()
  const result = []
  for (const agent of list) {
    if (!isObject(agent) || isDel(agent)) continue
    if (hasId(agent)) {
      if (seen.has(agent.id)) continue
      seen.add(agent.id)
    }
    result.push(agent)
  }
  return result
}

// 로그인이 막혔다고 상태가 **말한** 편인가 - 엄격한 false 만이다. 상태 응답이 없거나 null 이거나 칸이 없으면 모름이지 막힘이 아니다(D110).
// id 로 객체를 찾으므로 자기 속성만 본다(`constructor` 같은 이름의 에이전트가 상속 속성에 걸리지 않게).
function signInBlocked(statuses, agent) {
  if (!isObject(statuses) || !hasId(agent) || !Object.prototype.hasOwnProperty.call(statuses, agent.id)) return false
  const status = statuses[agent.id]
  return isObject(status) && status.logged_in === false
}

/**
 * 무엇을 어떻게 알릴지 정한다.
 *   before  들이기 전의 등록 수(`registeredCount`) - null 은 읽지 못한 것이다.
 *   result  { added, disabled_models?, statuses? } - adopt-all 응답에 들인 편의 상태 읽기(id → { logged_in } | null)를 얹은 것.
 * kind: 들인 것이 없으면 'none', 들였는데 등록이 **정확히 0** 이었으면 'notice'(첫 실행), 그 밖에는 'toast'. 등록 수를 모르는 것(null)을 첫 실행이라고
 * 단정하지 않는다 - 이미 에이전트가 있는 곳에 "찾았다" 는 카드를 띄우는 쪽이 더 나쁘다.
 * needsSignIn: 상태가 `logged_in === false` 라고 말한 편. needsReview: 서버가 꺼진 채 들인 모델 선언(`disabled_models` - 카탈로그의 실측 명령으로 새로
 * 만든 것)을 쓰는 편이고, 켜는 길은 그 에이전트 화면의 검토다. 한 편이 둘 다일 수 있고 두 목록은 `added` 의 순서를 따른다.
 */
export function noticeFor(before, result) {
  const added = addedAgents(result)
  if (!added.length) return { kind: 'none', added: [], needsSignIn: [], needsReview: [] }
  const statuses = result?.statuses
  const disabled = result?.disabled_models
  const off = new Set(Array.isArray(disabled) ? disabled.filter((model) => typeof model === 'string') : [])
  return {
    kind: before === 0 ? 'notice' : 'toast',
    added,
    needsSignIn: added.filter((agent) => signInBlocked(statuses, agent)),
    needsReview: added.filter((agent) => off.has(agent.engine?.model_id)),
  }
}

function defaultName(agent) {
  return String(agent?.name || agent?.id || '').trim()
}

const clean = (value) => {
  try { return String(value ?? '').trim() } catch { return '' }
}

// 글자 수는 코드 포인트로 센다 - UTF-16 단위로 자르면 이모지 한가운데를 쪼갠다
function clip(name) {
  const chars = Array.from(name)
  return chars.length > NAME_MAX ? `${chars.slice(0, NAME_MAX - 1).join('')}…` : name
}

// 보여 줄 이름 - nameOf 의 값, 비면 id. 둘 다 비면 ''. nameOf 가 없거나 던지거나 문자열이 아닌 것을 줘도 접힌다.
function resolveName(agent, nameOf) {
  const pick = typeof nameOf === 'function' ? nameOf : defaultName
  let name = ''
  try { name = clean(pick(agent)) } catch { name = '' }
  if (!name) name = clean(agent?.id)
  return clip(name)
}

/** 줄과 얼굴 칩이 같이 쓰는 이름 - 길면 줄이고(`NAME_MAX`), 이름도 id 도 없으면 `An agent`. */
export function shortName(agent, nameOf = defaultName) {
  return resolveName(agent, nameOf) || 'An agent'
}

const listOf = (value) => (Array.isArray(value) ? value.filter(isObject) : [])

// 같은 편인가 - 객체 그대로거나 id 가 같다. `noticeFor` 의 결과는 같은 객체를 나눠 들지만 목록을 따로 복원한 알림(노드 시험)에서도 맞게 id 로도 본다
const includes = (list, agent) => list.some((other) => other === agent || (hasId(agent) && other.id === agent.id))

/** 안내 카드의 글 - `{ title, lines }`. 알릴 편이 없으면 `{ title: '', lines: [] }`(Notice 는 제목이 비면 아무것도 안 그린다).
 *  줄은 해당할 때만, 이 순서로: 준비됨 → 로그인 필요 → 검토 필요. 준비됨 = 둘 어디에도 없는 편이라 한 편이 둘 다여도 한 번만 빠진다. */
export function noticeCopy(notice, nameOf = defaultName) {
  const added = listOf(notice?.added)
  const n = added.length
  if (!n) return { title: '', lines: [] }
  const blocked = listOf(notice?.needsSignIn)
  const review = listOf(notice?.needsReview)
  const ready = added.filter((agent) => !includes(blocked, agent) && !includes(review, agent)).length
  const lines = []
  if (ready === n) lines.push(n === 1 ? "It's ready to use." : "They're ready to use.")
  else if (ready > 0) lines.push(`${ready} ${ready === 1 ? 'is' : 'are'} ready to use.`)
  if (blocked.length === 1) lines.push(`${shortName(blocked[0], nameOf)} needs you to sign in.`)
  else if (blocked.length === 2) lines.push(`${shortName(blocked[0], nameOf)} and ${shortName(blocked[1], nameOf)} need you to sign in.`)
  else if (blocked.length > 2) lines.push(`${blocked.length} agents need you to sign in.`)
  if (review.length) lines.push(`${review.length} ${review.length === 1 ? 'needs' : 'need'} a quick review.`)
  return { title: `Found ${n} agent${n === 1 ? '' : 's'} on this computer`, lines }
}

/** 토스트 한 줄 - 하나면 `Added {이름}`(이름도 id 도 없으면 `Added 1 agent`), 여럿이면 `Added {n} agents`. 검토가 필요하면 꼬리 ` · {k} needs review` 가 붙는다.
 *  알릴 편이 없으면 ''(Toast 는 빈 글이면 아무것도 안 그린다). */
export function toastCopy(notice, nameOf = defaultName) {
  const added = listOf(notice?.added)
  const n = added.length
  if (!n) return ''
  const name = n === 1 ? resolveName(added[0], nameOf) : ''
  const head = n === 1 ? (name ? `Added ${name}` : 'Added 1 agent') : `Added ${n} agents`
  const k = listOf(notice?.needsReview).length
  return k > 0 ? `${head} · ${k} ${k === 1 ? 'needs' : 'need'} review` : head
}

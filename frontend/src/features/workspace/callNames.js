// 채널의 글에서 `@` 로 비서를 부른다(D911) - 적고 있는 이름을 찾고, 고른 이름을 글에 적고, 글이 누구를 부르는지 읽는 순수 판정(tests/node/call-names.test.mjs).
//   · 부르는 것은 글에 적힌 이름이다. 목록에서 고르든 손으로 적든 같고, 이름을 지우면 부르지 않는다.
//   · 이름 뒤에 한글이 붙어도 부른 것이다(`@Claude야`). 라틴 글자나 숫자가 이어지면 다른 이름이다. 메일 주소와 웹 주소 속의 `@` 는 아니다.
//   · 봇 대화의 `lib/mentions.js` 와 다르다 - 거기서는 이름을 적어도 닿지 않아 그 사실만 말한다.
import { linkParts } from './roomModel.js'

const QUERY_MAX = 40
const INSIDE = /[\p{Script=Latin}\p{N}_@/+-]/u      // `@` 바로 앞이 이것이면 이름을 부르는 것이 아니다
const GOES_ON = /[\p{Script=Latin}\p{N}_]/u         // 이름 바로 뒤가 이것이면 더 긴 다른 이름이다
const fold = (text) => text.toLowerCase()

/** 커서 앞에서 적고 있는 이름 `{at, query}` - `at` 은 `@` 의 자리다. 없으면 null */
export function callAt(text, caret) {
  const before = text.slice(0, caret)
  const at = before.lastIndexOf('@')
  if (at < 0 || INSIDE.test(before[at - 1] || '')) return null
  const query = before.slice(at + 1)
  return query.length > QUERY_MAX || query.includes('\n') ? null : { at, query }
}

/** 적은 글로 시작하는 이름의 비서, 그다음 이름 속의 낱말이 그렇게 시작하는 비서 - 받은 차례(최근에 연락한 것부터)를 지킨다 */
export function namesFor(assistants, query) {
  const want = fold(query)
  const first = assistants.filter((one) => fold(one.name).startsWith(want))
  return want ? [...first, ...assistants.filter((one) => !first.includes(one) && fold(one.name).split(/[\s_-]+/).some((word) => word.startsWith(want)))] : first
}

/** 적던 것을 고른 이름으로 바꾼 글과 커서의 새 자리 `{text, caret}` */
export function writeName(text, { at, query }, name) {
  const head = `${text.slice(0, at)}@${name} `
  return { text: head + text.slice(at + 1 + query.length).replace(/^ /, ''), caret: head.length }
}

/** 글을 부른 이름과 나머지로 가른다 - `[{text, name}]`(`name` 은 부른 이름일 때만). 긴 이름이 먼저다(`Claude Duet` 은 `Claude` 를 부르는 것이 아니다) */
export function callParts(text, names) {
  const longest = [...new Set(names)].filter(Boolean).sort((a, b) => b.length - a.length)
  const parts = []
  let from = 0
  for (let at = text.indexOf('@'); at >= 0 && longest.length; at = text.indexOf('@', at + 1)) {
    if (at < from || INSIDE.test(text[at - 1] || '')) continue
    const name = longest.find((one) => fold(text.slice(at + 1, at + 1 + one.length)) === fold(one) && !GOES_ON.test(text[at + 1 + one.length] || ''))
    if (!name) continue
    if (at > from) parts.push({ text: text.slice(from, at), name: '' })
    from = at + 1 + name.length
    parts.push({ text: text.slice(at, from), name })
  }
  if (from < text.length) parts.push({ text: text.slice(from), name: '' })
  return parts
}

/** 글이 부르는 비서들의 id - 적힌 차례. 이름이 같은 비서가 둘이면 목록에서 고른 것(`picked` - 이름 → id), 고르지 않았으면 앞의 것이다 */
export function calledIn(text, assistants, picked = {}) {
  const names = assistants.map((one) => one.name)
  const called = linkParts(text).filter((part) => !part.url).flatMap((part) => callParts(part.text, names)).filter((part) => part.name)
  return [...new Set(called.map(({ name }) => {
    const same = assistants.filter((one) => fold(one.name) === fold(name))
    return (same.find((one) => one.id === picked[fold(name)]) || same[0]).id
  }))]
}

/** `calledIn` 의 `picked` 에 고른 비서를 적은 것 */
export const pickedWith = (picked, one) => ({ ...picked, [fold(one.name)]: one.id })

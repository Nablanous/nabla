// 서버 · 하네스가 준 오류 글에서 사람이 한 줄로 읽을 만큼만 남긴다(UI5) - 첫 줄, 공백 정리, 상한(`…` 포함)을 넘으면 자른다.
// 원문은 호출 쪽이 접힌 `Details` 안에 그대로 둔다(P2: 지우지 않는다). 순수 모듈이다(React import 없음 - tests/surface/test_add_agent_view_logic.py).
import { emailSpans } from './privateText.js'

export const LINE_MAX = 100
const MIN_SENTENCE = 20          // 이보다 짧은 앞 문장(`No.`)에서 끊으면 말이 안 된다 - 그때는 글자 수로 자른다

/**
 * 첫 줄만, 안쪽 공백을 한 칸으로, 앞뒤를 다듬는다. `max` 자를 넘으면 한계 안에서 끝나는 마지막 온전한 문장까지만 남기고(`…` 없음),
 * 그런 문장이 없으면 글자 수로 자르고 `…` 를 붙인다. 글이 아니면 빈 글.
 * 주소 가운데서는 자르지 않는다(D703) - 잘린 주소(`owner.pr…` · `"review-owner!`)는 메일 판정을 빠져나가 가림 밖에 남는다. 주소 안의 `!` · `.` 는
 * 문장 끝이 아니고, 글자 수로 자를 자리가 주소 안이면 그 주소 끝까지 남긴다.
 */
export function oneLine(text, max = LINE_MAX) {
  if (text == null) return ''
  const first = String(text).split(/\r?\n/).map((s) => s.trim()).find(Boolean) || ''
  const flat = first.replace(/\s+/g, ' ')
  const limit = Math.max(1, max)
  if (flat.length <= limit) return flat
  const spans = emailSpans(flat)
  const within = (cut) => spans.find(([start, end]) => start < cut && cut < end)
  let end = -1
  for (const m of flat.matchAll(/[.!?](?=\s|$)/g)) {
    if (m.index + 1 > limit) break
    if (!within(m.index + 1)) end = m.index + 1
  }
  if (end >= MIN_SENTENCE) return flat.slice(0, end)
  return `${flat.slice(0, within(limit - 1)?.[1] ?? limit - 1).trimEnd()}…`
}

/** `<접두> — <첫 줄>` 실패 한 줄 - 접두까지 합쳐 상한(`max`)을 넘지 않는다. 글이 비면 접두만 낸다(`Didn't add` · `Didn't work`). */
export function failureLine(prefix, message, max = LINE_MAX) {
  const head = `${prefix} — `
  const line = oneLine(message, max - head.length)
  return line ? `${head}${line}` : prefix
}

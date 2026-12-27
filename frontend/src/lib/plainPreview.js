// 목록 한 줄의 미리보기 - 서버가 준 앞부분(대화의 `preview` · 보고의 `body_preview`)은 마크다운 원문이다. 기록 행 · Inbox 행은 그것을 표지 없는 한 줄로 그린다.
// 줄임은 CSS(`truncate`)의 몫이라 글자 수를 자르지 않는다. 순수 모듈이다(tests/surface/test_chat_history_logic.py).
const FENCE_LINE = /^[ \t]*(?:```|~~~).*$/gm
const IMAGE = /!\[([^\]]*)\]\([^)]*\)/g
const LINK = /\[([^\]]+)\]\([^)]*\)/g
const HTML_TAG = /<\/?[a-zA-Z][^>\n]*>/g
const LINE_MARK = /^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+|\d+[.)][ \t]+)+/gm
const INLINE_MARK = /\*\*|__|~~|`/g
const SINGLE_EMPHASIS = /(^|[\s(])[*_]([^\s*_](?:[^*_\n]*[^\s*_])?)[*_](?=[\s).,!?:;]|$)/gm

/** 마크다운 앞부분 -> 표지 없는 한 줄. 글이 아니면 빈 글. */
export function plainPreview(text) {
  if (typeof text !== 'string') return ''
  return text
    .replace(FENCE_LINE, ' ')
    .replace(IMAGE, '$1')
    .replace(LINK, '$1')
    .replace(HTML_TAG, ' ')
    .replace(LINE_MARK, '')
    .replace(INLINE_MARK, '')
    .replace(SINGLE_EMPHASIS, '$1$2')
    .replace(/\s+/g, ' ')
    .trim()
}

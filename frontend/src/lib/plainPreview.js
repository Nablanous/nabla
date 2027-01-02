// 목록 한 줄의 미리보기 - 서버가 준 앞부분(대화의 `preview` · 보고의 `body_preview`)은 마크다운 원문이다. 기록 행 · Inbox 행은 그것을 표지 없는 한 줄로 그린다.
// 줄임은 CSS(`truncate`)의 몫이라 글자 수를 자르지 않는다. 순수 모듈이다(tests/surface/test_chat_history_logic.py).
// 코드 안의 글은 표지가 아니다. 앞부분만 온 글이라 닫히지 않은 것도 있다: 울타리는 끝까지, 백틱은 붙어 있는 낱말까지 코드로 본다.
const FENCED_CODE = /^[ \t]*(`{3,}(?!.*`)|~{3,}).*\n?([\s\S]*?)(?:^[ \t]*\1[ \t]*$|(?![\s\S]))/gm
const INLINE_CODE = /(?<!`)(`+)(?!`)(?:([^\n]*?[^`\n])\1(?!`)|(\S*))/g
const IMAGE = /!\[([^\]]*)\]\([^)]*\)/g
const LINK = /\[([^\]]+)\]\([^)]*\)/g
// Markdown 에 섞어 쓰는 요소만 걷는다. `List<String>` 과 `Props<P>` 는 글이다.
const HTML_TAG = /<\/?(?:a|b|blockquote|br|center|code|del|details|div|em|font|h[1-6]|hr|i|img|ins|kbd|li|mark|ol|p|picture|pre|s|small|source|span|strong|sub|summary|sup|table|tbody|td|th|thead|tr|u|ul|video)(?:\s[^>\n]*)?\/?>/g
const LINE_MARK = /^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+|\d+[.)][ \t]+)+/gm
const INLINE_MARK = /\*\*|__|~~/g
const SINGLE_EMPHASIS = /(^|[\s(])[*_]([^\s*_](?:[^*_\n]*[^\s*_])?)[*_](?=[\s).,!?:;]|$)/gm

/** 마크다운 앞부분 -> 표지 없는 한 줄. 글이 아니면 빈 글. */
export function plainPreview(text) {
  if (typeof text !== 'string') return ''
  const code = []
  const keep = (_, marker, closed, open) => `\0${code.push(closed ?? open) - 1}\0`
  return text
    .replace(FENCED_CODE, keep)
    .replace(INLINE_CODE, keep)
    .replace(IMAGE, '$1')
    .replace(LINK, '$1')
    .replace(HTML_TAG, ' ')
    .replace(LINE_MARK, '')
    .replace(INLINE_MARK, '')
    .replace(SINGLE_EMPHASIS, '$1$2')
    .replace(/\0(\d+)\0/g, (match, index) => code[index] ?? match)
    .replace(/\s+/g, ' ')
    .trim()
}

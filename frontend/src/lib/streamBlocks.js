// 구조화 출력의 토큰 조각과 누적 단면을 같은 블록에 접는다. 옛 id 없는 출력은 부르는 쪽의 기존 규칙을 따른다.
const KINDS = new Set(['text', 'say', 'think', 'tool_output'])
const MODES = new Set(['append', 'replace'])

export function streamKey(event) {
  const kind = event?.kind || 'text'
  const id = kind === 'tool_output' ? event?.call_id : event?.block_id
  // 서버의 원래 id 상한 뒤에 호출 범위가 붙는다. UTF-16 의 대리 쌍과 그 접두도 담는다.
  if (!KINDS.has(kind) || !MODES.has(event?.text_mode) || typeof id !== 'string' || !id.trim() || id.length > 256) return null
  return JSON.stringify([typeof event.node === 'string' ? event.node : '', event.iteration || 1, kind === 'say' ? 'text' : kind, id])
}

/** blocks 는 이 소비자의 Map 이다. delta 는 터미널에 새로 쓸 접미사, replaced 는 앞 단면과 달라졌다는 표지다. */
export function advanceStream(blocks, event) {
  const key = streamKey(event)
  if (key === null) return null
  const previous = blocks.get(key)
  if (previous?.done && event.block_done !== true) {
    return { key, text: previous.text, delta: '', replaced: false, first: false, justDone: false }
  }
  const incoming = typeof event.text === 'string' ? event.text : ''
  const text = event.text_mode === 'replace' ? incoming
    : previous?.done ? previous.text : (previous?.text || '') + incoming
  const done = previous?.done === true || event.block_done === true
  const replaced = !!previous && event.text_mode === 'replace' && !text.startsWith(previous.text)
  const delta = replaced ? text : previous ? text.slice(previous.text.length) : text
  const next = { text, done }
  blocks.set(key, next)
  return { key, text, delta, replaced, first: !previous, justDone: done && !previous?.done }
}

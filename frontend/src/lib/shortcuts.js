// 단축키 표기는 그 판의 것으로 - 맥은 ⌘ · ⇧ · ↵, 그 밖은 Ctrl+ · Shift+ · Enter (ui-overhaul C14, B14).
// 화면에 쓰는 표기만 다룬다. 키를 받는 쪽(StructureEditor 의 keydown)은 metaKey || ctrlKey 로 두 판을 모두 받으므로 여기서 판정을 하지 않는다.
// 순수 모듈이다(React import 없음) - 판 문자열을 인자로 받아 노드 시험이 맥 · 윈도우를 모두 잰다(tests/surface/test_shortcuts_logic.py).

/** 지금 브라우저의 판 문자열 - 비어 있으면 맥이 아닌 판으로 읽는다. */
export function detectPlatform() {
  if (typeof navigator === 'undefined') return ''
  return String(navigator.userAgentData?.platform || navigator.platform || navigator.userAgent || '')
}

export const isMacPlatform = (platform = detectPlatform()) => /mac|iphone|ipad|ipod/i.test(String(platform || ''))

// 이름 있는 키 - 판마다 글자가 다른 것만 적는다. 나머지 한 글자는 대문자로 쓴다.
const MAC_KEYS = { mod: '⌘', shift: '⇧', alt: '⌥', enter: '↵', delete: 'Delete', esc: 'Esc', space: 'Space' }
const PC_KEYS = { mod: 'Ctrl', shift: 'Shift', alt: 'Alt', enter: 'Enter', delete: 'Delete', esc: 'Esc', space: 'Space' }
const MAC_ORDER = ['alt', 'shift', 'mod']   // 맥은 ⌥⇧⌘ 순서로 한 덩어리에 붙여 쓴다

/**
 * 조합 문자열 -> 화면 표기. 조합은 소문자 `+` 구분이다: `mod+s` · `mod+shift+z` · `mod+enter` · `delete` · `space`.
 *   맥: `⌘S` · `⇧⌘Z` · `⌘↵`   그 밖: `Ctrl+S` · `Ctrl+Shift+Z` · `Ctrl+Enter`
 * 알 수 없는 이름은 그대로 대문자 첫 글자로 돌려준다(오타가 빈 글이 되지 않게).
 */
export function shortcutLabel(combo, platform = detectPlatform()) {
  const parts = String(combo || '').toLowerCase().split('+').map((p) => p.trim()).filter(Boolean)
  if (!parts.length) return ''
  const mac = isMacPlatform(platform)
  const names = mac ? MAC_KEYS : PC_KEYS
  const key = parts[parts.length - 1]
  const mods = parts.slice(0, -1)
  const shown = names[key] || (key.length === 1 ? key.toUpperCase() : key.charAt(0).toUpperCase() + key.slice(1))
  if (mac) {
    const glyphs = MAC_ORDER.filter((m) => mods.includes(m)).map((m) => names[m]).join('')
    return glyphs + shown
  }
  const order = ['mod', 'alt', 'shift']
  return [...order.filter((m) => mods.includes(m)).map((m) => names[m]), shown].join('+')
}

/** 툴팁 끝에 붙이는 괄호 표기 - `Undo (Ctrl+Z)`. 조합이 비면 이름만. */
export const withShortcut = (name, combo, platform = detectPlatform()) => {
  const label = shortcutLabel(combo, platform)
  return label ? `${name} (${label})` : name
}

/** 글자를 조합하는 중의 키인가(한글 · 일본어 IME) — 그 키는 IME 의 것이다(Enter 로 보내지 않고, 목록도 화살표 · Tab · Esc 를 가로채지 않는다).
 *  React 의 합성 이벤트와 날 이벤트 모두 받는다 - 일부 브라우저는 조합을 확정하는 Enter 에 `isComposing` 대신 `keyCode` 229 를 싣는다. */
export function isComposingKey(event) {
  const native = event?.nativeEvent
  return Boolean(event && (event.isComposing || native?.isComposing || event.keyCode === 229 || native?.keyCode === 229))
}

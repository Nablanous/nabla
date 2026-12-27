import { detectPlatform, isMacPlatform, withShortcut } from './shortcuts.js'

// `selection` - 지금 xterm 에 고른 글이 있는가. Windows · Linux 의 Ctrl+C(와 Ctrl+Shift+C)는 고른 글이 있을 때만 복사이고(D640), 없으면 지금처럼
// CLI 의 ^C 다 - 로그인 창의 긴 승인 주소를 복사하려다 로그인을 끊던 자리다. 맥은 ⌘C 가 복사라 Ctrl+C 를 늘 CLI 에 둔다.
export function terminalKeyIntent(e, platform = detectPlatform(), { selection = false } = {}) {
  if (e.type !== 'keydown' || e.altKey) return null
  // 맥의 찾기는 ⌘F 다(다른 맥 앱과 같다)
  if (e.metaKey && !e.ctrlKey && !e.shiftKey && isMacPlatform(platform) && String(e.key).toLowerCase() === 'f') return 'find'
  if (!e.ctrlKey || e.metaKey) return null
  if (e.shiftKey && String(e.key).toLowerCase() === 'f') return 'find'
  // 맥의 붙여넣기 ⌘V 는 xterm 이 막지 않으므로 맥의 Ctrl+V 는 ^V 로 둔다.
  // V 는 keyCode 로 가린다 — xterm 이 ^V 를 keyCode 로 만들어 자판의 `key` 가 다른 글자여도 같은 키다.
  if (e.keyCode === 86 && !isMacPlatform(platform)) return 'paste'
  // C 도 keyCode 로 가린다(V 와 같은 까닭)
  if (e.keyCode === 67 && selection === true && !isMacPlatform(platform)) return 'copy'
  return null
}

/** 찾기 단추의 툴팁 - 맥은 ⌘F, 그 밖은 Ctrl+Shift+F(Ctrl+F 는 CLI 의 키다). */
export const findInTerminalLabel = (platform = detectPlatform()) => withShortcut('Find in terminal', isMacPlatform(platform) ? 'mod+f' : 'mod+shift+f', platform)

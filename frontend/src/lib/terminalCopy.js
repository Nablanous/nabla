// 터미널의 복사. 사람이 고른 글(Ctrl+C)과, 터미널 속 프로그램이 스스로 복사하는 글(OSC 52)이다. tmux, Vim 과 여러 에이전트는 SSH 나 WSL 안에서
// 제 클립보드가 없어 이 열을 찍는다.

// `52;<자리>;<base64>` 의 뒤에서 글을 꺼낸다. 자리는 X11 의 셋(c, p, s)인데 브라우저에는 하나뿐이다. 클립보드를 묻는 `?` 는 글이 아니다 - 답하면
// 프로그램이 사람의 클립보드를 읽는다.
export function programCopy(data) {
  const [where = '', encoded = ''] = String(data).split(';', 2)
  // 자리의 글자는 한 번씩만 읽는다 - 한 식으로 적으면 길이의 제곱이 걸려, 긴 글자 줄 하나가 창을 멈춘다
  if (/[^cpqs0-7]/.test(where) || (where && !/[cpqs]/.test(where))) return null
  if (!encoded || encoded === '?') return null
  try {
    const bytes = Uint8Array.from(atob(encoded), (byte) => byte.charCodeAt(0))
    return new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes) || null
  } catch { return null /* base64 나 UTF-8 이 아니다 */ }
}

// 사람이 이 창에서 방금 무엇을 눌렀는가. 브라우저가 페이지에 복사를 허락하는 잣대와 같다 - 저절로 나온 글은 클립보드를 바꾸지 않는다.
export const justPressed = () => document.hasFocus() && navigator.userActivation?.isActive !== false

// `navigator.clipboard` 는 https 와 이 컴퓨터의 주소에만 있다. 같은 망의 http 주소로 연 창에서는 옛 길로 넣는다. 넣지 못하면 던진다.
export async function copyText(text) {
  if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return }
  const before = document.activeElement
  const field = document.createElement('textarea')
  field.value = text
  field.className = 'fixed top-0 left-0 opacity-0'
  document.body.append(field)
  field.select()
  const copied = document.execCommand('copy')
  field.remove()
  before?.focus?.({ preventScroll: true })
  if (!copied) throw new Error('The browser did not copy')
}

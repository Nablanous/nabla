// 칸 그림 위의 입력을 엔진이 받는 꼴로 바꾼다(D554) — 순수 함수만 둔다. 값의 이름은 CDP `Input.*` 의 것이다.
const MOUSE_BUTTONS = ['left', 'middle', 'right', 'back', 'forward']

// Alt 1 · Ctrl 2 · Meta 4 · Shift 8
export function modifiersOf(event) {
  return (event.altKey ? 1 : 0) | (event.ctrlKey ? 2 : 0) | (event.metaKey ? 4 : 0) | (event.shiftKey ? 8 : 0)
}

export const mouseButton = (button) => MOUSE_BUTTONS[button] || 'none'

// 화면 좌표 → 페이지 좌표. 그림과 칸의 크기가 잠깐 어긋나도(칸을 끄는 중) 프레임의 크기로 맞춘다
export function pagePoint(event, rect, frame) {
  const scaleX = frame?.w && rect.width ? frame.w / rect.width : 1
  const scaleY = frame?.h && rect.height ? frame.h / rect.height : 1
  return { x: (event.clientX - rect.left) * scaleX, y: (event.clientY - rect.top) * scaleY }
}

// 연속 누름의 수 — 포인터 사건의 `detail` 은 늘 0 이라 직접 센다. 같은 단추를 곧바로 같은 자리에서 누르면 더블 · 트리플 클릭이다
const DOUBLE_MS = 500
const DOUBLE_PX = 5

export function nextClick(last, point, button, now) {
  const near = last && last.button === button && now - last.at <= DOUBLE_MS
    && Math.abs(point.x - last.x) <= DOUBLE_PX && Math.abs(point.y - last.y) <= DOUBLE_PX
  return { button, at: now, x: point.x, y: point.y, count: near ? Math.min(last.count + 1, 3) : 1 }
}

export function keyEvent(event, kind) {
  const printable = event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey
  const text = event.key === 'Enter' ? '\r' : printable ? event.key : ''
  const down = kind === 'down'
  return {
    kind: 'key', type: down ? (text ? 'keyDown' : 'rawKeyDown') : 'keyUp', key: event.key, code: event.code,
    windowsVirtualKeyCode: event.keyCode, modifiers: modifiersOf(event), location: event.location, autoRepeat: event.repeat,
    ...(down && text ? { text } : {}),
  }
}

// 이 키를 페이지로 보내지 않고 앱이 쓰는가 — 주소 칸 · 뒤로 · 앞으로 · 새로고침. 값은 할 일의 이름이다(셸의 `pageKeyAction` 과 같은 뜻)
export function appKeyAction(event) {
  const ctrl = event.ctrlKey || event.metaKey
  if (ctrl && !event.shiftKey && !event.altKey && event.key.toLowerCase() === 'l') return 'focus-address'
  if ((ctrl && !event.altKey && event.key.toLowerCase() === 'r') || event.key === 'F5') return 'reload'
  if (event.altKey && !ctrl && event.key === 'ArrowLeft') return 'back'
  if (event.altKey && !ctrl && event.key === 'ArrowRight') return 'forward'
  return null
}

// 붙여넣기 · 복사 · 잘라내기 — 페이지의 클립보드는 헤드리스 브라우저의 것이라 사람의 클립보드와 잇는다
export function clipboardKey(event) {
  if (!(event.ctrlKey || event.metaKey) || event.altKey) return null
  const key = event.key.toLowerCase()
  return key === 'v' || key === 'c' || key === 'x' ? key : null
}

// 인스펙터 칸의 폭 규칙 - 360px 로 시작해 왼쪽 가장자리를 끌어 320 ~ 560px 사이에서 고른다(ui-overhaul §8.6, OQ-U7).
// 폭은 보는 사람의 편의 값이라 서버에 가지 않고 이 브라우저의 localStorage 에만 남는다 - 읽을 때 범위로 눌러 담는다(옛 값 · 손으로 고친 값이 칸을 깨지 않게).
// 순수 모듈이다(React 없음, 저장소 접근 없음) - 읽고 쓰는 쪽(lib/storage.js 의 readStored · writeStored)은 부르는 쪽이 맡고,
// 끌기 · 방향키 계산은 tests/surface/test_inspector_width_logic.py 가 node 로 잰다.

export const INSPECTOR_WIDTH = Object.freeze({ min: 320, max: 560, initial: 360, step: 16 })
export const INSPECTOR_WIDTH_KEY = 'nabla.build.inspectorWidth'

/** 범위 안의 정수 px 로 - 값이 없거나 비었거나 숫자가 아니면 처음 폭이다(저장소에서 읽은 글을 그대로 넘겨도 된다). */
export function clampInspectorWidth(value) {
  if (value == null || (typeof value === 'string' && value.trim() === '')) return INSPECTOR_WIDTH.initial
  const n = Number(value)
  if (!Number.isFinite(n)) return INSPECTOR_WIDTH.initial
  return Math.min(INSPECTOR_WIDTH.max, Math.max(INSPECTOR_WIDTH.min, Math.round(n)))
}

/** 왼쪽 가장자리를 끄는 중의 폭 - 왼쪽으로 끌수록(x 가 작아질수록) 넓어진다. startX 는 끌기를 시작한 x, x 는 지금의 x. */
export const widthAfterDrag = (startWidth, startX, x) => clampInspectorWidth(Number(startWidth) + (Number(startX) - Number(x)))

/** 손잡이에 포커스가 있을 때의 키 - ← 는 넓히고 → 는 좁히며(가장자리가 왼쪽에 있다) Home · End 는 끝으로, 그 밖의 키는 null. */
export function widthAfterKey(width, key) {
  const w = clampInspectorWidth(width)
  if (key === 'ArrowLeft') return clampInspectorWidth(w + INSPECTOR_WIDTH.step)
  if (key === 'ArrowRight') return clampInspectorWidth(w - INSPECTOR_WIDTH.step)
  if (key === 'Home') return INSPECTOR_WIDTH.min
  if (key === 'End') return INSPECTOR_WIDTH.max
  return null
}

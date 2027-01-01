// D927: 독립 화면과 Chat 안의 Inbox · Tasks 포털의 순수 슬롯 선택 · DOM 이동 도우미.

/** 현재 마운트된 슬롯 가운데 보기를 맡을 하나를 고른다(활성 슬롯 우선, 없으면 마지막 활성 슬롯) */
export function pickActiveSlot(slots) {
  if (!slots || slots.length === 0) return null
  let best = null
  for (const slot of slots) {
    if (!best) { best = slot; continue }
    if (slot.active !== best.active) {
      if (slot.active) best = slot
      continue
    }
    if (slot.seq !== best.seq) {
      if (slot.seq > best.seq) best = slot
      continue
    }
    if (slot.embedded && !best.embedded) best = slot
  }
  return best
}

/** 독립 화면에서 Chat 안의 보기로 넘기는 짧은 틈 동안 `active` 를 유지해 입력과 선택이 초기화되지 않게 한다 */
export function resolvePortalActive(state, handingOver) {
  if (!state) return false
  return Boolean(state.active || (handingOver && state.everMounted))
}

/** 호스트 DOM 노드를 새 슬롯으로 옮기면서 포커스 · 글 선택 · 스크롤 위치를 지킨다 */
export function moveViewHost(host, target, doc = typeof document === 'undefined' ? null : document) {
  if (!host || !target || host.parentNode === target) return false

  const activeEl = doc && typeof host.contains === 'function' && host.contains(doc.activeElement)
    ? doc.activeElement
    : null
  let selection = null
  if (activeEl && typeof activeEl.selectionStart === 'number') {
    try {
      selection = {
        start: activeEl.selectionStart,
        end: activeEl.selectionEnd,
        direction: activeEl.selectionDirection || undefined,
      }
    } catch { /* 선택 범위를 못 읽는 input 종류 */ }
  }

  const scrolls = []
  if (typeof host.querySelectorAll === 'function') {
    for (const node of host.querySelectorAll('*')) {
      if (node.scrollTop || node.scrollLeft) {
        scrolls.push([node, node.scrollTop, node.scrollLeft])
      }
    }
  }

  let moved = false
  if (
    typeof target.moveBefore === 'function' &&
    host.isConnected &&
    typeof host.getRootNode === 'function' &&
    typeof target.getRootNode === 'function' &&
    host.getRootNode() === target.getRootNode()
  ) {
    try {
      target.moveBefore(host, null)
      moved = true
    } catch { /* 지원하지 않거나 다른 문서이면 appendChild 로 물러난다 */ }
  }
  if (!moved) target.appendChild(host)

  for (const [node, top, left] of scrolls) {
    if (node.scrollTop !== top) node.scrollTop = top
    if (node.scrollLeft !== left) node.scrollLeft = left
  }

  if (activeEl && activeEl.isConnected && doc && doc.activeElement !== activeEl) {
    try { activeEl.focus({ preventScroll: true }) } catch { /* 무시 */ }
    if (selection && typeof activeEl.setSelectionRange === 'function') {
      try {
        activeEl.setSelectionRange(selection.start, selection.end, selection.direction)
      } catch { /* 무시 */ }
    }
  }
  return true
}

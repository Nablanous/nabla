// 고르는 카드 줄(role="radiogroup")의 키보드 판정(UI5) - 방향키는 포커스와 선택을 함께 옮기고, 탭 자리(roving tabIndex)는 고른 카드 하나다.
// React import 없음 - 노드 시험이 부른다(tests/surface/test_choice_nav_logic.py).

/** 키가 가리키는 다음 값. 줄 끝에서는 반대쪽으로 돈다. `columns` 는 여러 줄로 접힌 판의 한 줄 수이고 위아래 키가 그만큼 건너뛴다. 이 키가 아니거나 고를 것이 없으면 null. */
export function nextChoice(values, current, key, columns = 1) {
  const list = Array.isArray(values) ? values : []
  if (!list.length) return null
  const at = list.indexOf(current)
  if (key === 'Home') return list[0]
  if (key === 'End') return list[list.length - 1]
  const step = { ArrowRight: 1, ArrowDown: columns, ArrowLeft: -1, ArrowUp: -columns }[key]
  if (!step) return null
  if (at < 0) return list[step > 0 ? 0 : list.length - 1]
  return list[(at + step + list.length) % list.length]
}

/** Tab 이 들어오는 카드 - 고른 것, 아무것도 안 골랐으면 첫 카드. */
export function tabStop(values, current) {
  const list = Array.isArray(values) ? values : []
  return list.includes(current) ? current : (list.length ? list[0] : null)
}

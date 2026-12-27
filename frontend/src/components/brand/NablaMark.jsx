// 공식 ∇ 마크(D197) — `docs/brand/nabla-mark.png` 를 `scripts/brand/build_mark.py` 가 한 번 따라 그려 만든
// `assets/brand/nabla-mark.json`(채운 윤곽 셋)을 그대로 그린다. 여기서는 그리기만 하고 모양은 만들지 않는다.
//
// 색은 `currentColor` 하나다 — 밝은 판에서는 검정, 어두운 판에서는 흰색이다(`text-head` 가 판마다 그 색을 준다). 틀도 바탕도
// 없다: 마크 자체가 얼굴이다. 얼굴의 칸이 필요한 자리(설계 어시스턴트 Del)는 `BrandMark` 가 이 마크를 칸의 가운데에 세운다.
//
// 이름 — 장식이 아니면 `role="img"` + `aria-label` 이다. `<title>` 은 넣지 않는다(마우스를 올리면 브라우저 툴팁이 떠서 마크가 글자처럼
// 군다). 옆에 이름이 이미 있는 자리는 `decorative` 로 화면 읽기 프로그램에서 뺀다.
import MARK from '../../assets/brand/nabla-mark.json'

const [, , W, H] = MARK.viewBox
// 가로 ÷ 세로 — 마크는 세로를 기준으로 크기를 말한다(`size` 가 높이다)
export const MARK_ASPECT = W / H

/**
 * @param {{ size?: number, title?: string, decorative?: boolean, className?: string }} props
 *   size — CSS 픽셀 **높이**. 너비는 높이 × 가로세로 비(소수 둘째 자리까지)로 정해진다.
 */
export default function NablaMark({ size = 20, title = 'Nabla', decorative = false, className = '', ...rest }) {
  const width = Math.round(size * MARK_ASPECT * 100) / 100
  const name = decorative ? { 'aria-hidden': 'true' } : { role: 'img', 'aria-label': title }
  return (
    <svg viewBox={MARK.viewBox.join(' ')} width={width} height={size} fill="currentColor" focusable="false"
      className={`nabla-mark shrink-0 ${className}`} {...name} {...rest}>
      <path d={MARK.d} />
    </svg>
  )
}

// 아이콘만 든 버튼 — 이름(label)을 **반드시** 받는다(D118 감사 F-9). 옛 화면에는 이름이 아예 없는 아이콘 버튼
// (모달 닫기 X 셋, 첨부 제거 둘)과 title 에만 기대는 것이 서른 개 넘게 있었다. label 은 aria-label 과 툴팁(title)
// 둘 다가 된다 — 툴팁을 따로 주고 싶으면 `title` 로 덮는다.
//   · size — 정사각 칸은 둘뿐이다(ui-overhaul §6.2): 'sm'(기본, 24px 칸 · 아이콘 14) · 'md'(28px 칸 · 아이콘 16, `data-size="md"`).
//     옛 호출부가 넘기는 숫자(10~17)는 15 이상이면 md, 아니면 sm 으로 읽는다 — 숫자는 이제 아이콘 픽셀 크기를 정하지 않는다.
//     칸의 크기는 `.icon-btn` 이 정한다. 호출부가 `p-*` · `w-*` · `h-*` 로 칸을 다시 짓지 않는다.
//   · bare — 기본 모양(.icon-btn: 칸·dim 색·hover 면)을 빼고 이름 규약만 적용한다. 모양이 따로 정해진 아이콘 버튼
//     (툴바의 btn-secondary 되돌리기, 채운 보내기·멈춤, 별점, 캔버스 모서리)이 쓴다 — .icon-btn 과 btn-* 는 같은
//     컴포넌트 층이라 섞으면 원문 순서로 여백·색이 바뀐다(2차 감사: 날 아이콘 버튼을 여기로 모았다). bare 도 아이콘은 14/16 이다.
//   · iconProps — 아이콘에 넘길 속성(strokeWidth·className 등). 아이콘 크기도 여기서 덮을 수 있다(`{ size: 10 }`) — 모서리 배지처럼
//     14px 가 안 들어가는 작은 bare 칸의 예외용이고, 보통 칸에서는 쓰지 않는다.
// React 19 라 `ref` 도 나머지 속성으로 넘어간다(팝오버 트리거가 쓴다).
const boxOf = (size) => {
  if (size === 'md' || size === 'sm') return size
  return Number(size) >= 15 ? 'md' : 'sm'
}

export default function IconButton({ label, icon: Icon, size = 'sm', onClick, title, danger = false, bare = false,
                                     className = '', disabled = false, iconProps = null, ...rest }) {
  const base = bare ? '' : `icon-btn ${danger ? 'danger' : ''}`
  const box = boxOf(size)
  return (
    <button type="button" onClick={onClick} disabled={disabled} aria-label={label} title={title ?? label}
      data-size={box === 'md' ? 'md' : undefined} className={`${base} ${className}`} {...rest}>
      <Icon size={box === 'md' ? 16 : 14} {...(iconProps || {})} />
    </button>
  )
}

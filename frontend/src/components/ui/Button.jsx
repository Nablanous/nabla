// 단추(D723 · D742) - 모양 넷(primary · secondary · ghost · danger)과 크기 셋(sm 28px · md · lg 32px). 넷 다 쉴 때 면이 없고 포인터에 옅은 덧칠이 선다.
// 겉모양은 index.css 의 `.btn-*` 이고 호출부는 여백 · 색 · 글 크기를 덮어쓰지 않는다.
// `busy` 면 앞에 원이 돌고 눌리지 않는다. `solo` 는 단추 줄 밖에 홀로 선 주 · 보조 동작이다(`.btn-solo`, D742 2) - 쉴 때 면은 없고,
// 주 동작은 앞 아이콘(`icon`)을 들며 보조 동작은 흐린 글자 400 굵기로 물러선다.
const SIZES = { sm: ' btn-sm', md: '', lg: ' btn-lg' }

export default function Button({ variant = 'secondary', size = 'md', icon: Icon = null, busy = false, disabled = false, solo = false, className = '', children, ...rest }) {
  return (
    <button type="button" disabled={disabled || busy} aria-busy={busy || undefined} className={`btn-${variant}${SIZES[size]}${solo ? ' btn-solo' : ''} ${className}`} {...rest}>
      {Icon && <Icon />}
      {children}
    </button>
  )
}

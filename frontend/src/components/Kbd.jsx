// 키 하나의 표기(D698) - 팔레트의 단축키 · 바닥 띠의 키 안내 · 메뉴 줄 끝의 단축키. 모양은 `.kbd`(둥근 네모) 하나이고 알약 `.chip` 을 쓰지 않는다
export default function Kbd({ children, className = '', ...rest }) {
  return <kbd className={className ? `kbd ${className}` : 'kbd'} {...rest}>{children}</kbd>
}

// 앱 아이콘 타일(D723) - 앱 하나를 아이콘으로 보인다. 이름은 늘 있다: 타일 아래 한 줄(`showName`)이거나 툴팁과 읽기 이름이다.
//   · icon - 로고 노드(예 `<AppLogo id name size={26} />`), 판 없이 칸의 가운데에 선다(D769). size - md 40px · lg 60px
//   · word - 고칠 것이 있으면 이름 아래에 서는 낱말이고 `tone` 이 그 색이다(오류만 붉다). 아이콘에는 점을 얹지 않는다(D769). hint - 툴팁과 읽기 이름이 낱말 대신 말하는 더 긴 글
//   · onClick 이 있으면 누르는 칸이다
import StateWord from '../StateWord.jsx'

export default function AppIconTile({ name, icon, size = 'md', showName = false, tone = null, word = '', hint = '', onClick = null, className = '', ...rest }) {
  const Tag = onClick ? 'button' : 'span'
  const label = [name, hint || word].filter(Boolean).join(', ')
  return (
    <Tag type={onClick ? 'button' : undefined} onClick={onClick || undefined} title={label} aria-label={label} role={onClick ? undefined : 'img'}
      data-size={size} className={`app-tile ${className}`} {...rest}>
      <span className="app-tile-face" aria-hidden="true">{icon}</span>
      {showName && <span className="app-tile-name" aria-hidden="true">{name}</span>}
      {word && <StateWord tone={tone} className="app-tile-word" aria-hidden="true">{word}</StateWord>}
    </Tag>
  )
}

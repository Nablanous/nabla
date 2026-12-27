// 목록의 찾기 칸 한 벌(D769) - 돋보기가 앞에 선 입력칸이다. 어느 목록에서나 같은 크기 · 같은 자리에 선다. 화면 읽기의 이름은 `label`, 보이는 글은 `placeholder` 다.
// 나머지 값(`data-testid`, `autoFocus`, `onKeyDown` …)은 입력칸에 그대로 간다.
import { IconSearch } from './icons.jsx'

/** `onChange(글)` · `inputRef` - 입력칸 · `large` - 화면 머리의 큰 칸(36px) · `className` - 바깥 상자의 자리 */
export default function SearchField({ value, onChange, label, placeholder = 'Search', inputRef = null, large = false, className = '', ...rest }) {
  return (
    <div className={`search-field ${className}`.trim()}>
      <IconSearch size={large ? 16 : 14} />
      <input ref={inputRef} type="search" className={`input${large ? ' input-lg' : ''}`} placeholder={placeholder} aria-label={label} autoComplete="off" spellCheck={false}
        value={value} onChange={(event) => onChange(event.target.value)} {...rest} />
    </div>
  )
}

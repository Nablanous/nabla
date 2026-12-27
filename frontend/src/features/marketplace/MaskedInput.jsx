// 가린 값 칸 - Custom MCP 의 설정 값(명령 · 인자 하나 · env 값 · URL · 머리 값) 하나를 받는다(agent-apps-gallery PRD §3.1 · §6.1 의 1).
// 늘 비제어 `type="password"` 다: `value` · `defaultValue` 를 받지 않으므로 값이 React 상태에 오르지 않고 `value` 속성으로 직렬화되지도 않는다
// (제어 입력은 React 가 값을 `value` 속성에도 맞춰 써서 `outerHTML` 에 보인다 - PR #217 리뷰가 재현했다). 값을 읽는 길은 `inputRef` 하나다.
// 자동 완성 · 맞춤법 검사 · 비밀번호 관리자(1Password · LastPass)가 값을 채우거나 가져가지 않게 하는 속성도 여기 한 곳에 둔다.
export default function MaskedInput({ id, inputRef, label, placeholder, className = '', invalid = false, describedBy, onInput }) {
  return (
    <input id={id} ref={inputRef} type="password" className={`input min-w-0 ${className}`} aria-label={label} placeholder={placeholder}
      autoComplete="new-password" spellCheck={false} autoCapitalize="off" autoCorrect="off" data-1p-ignore data-lpignore="true"
      aria-invalid={invalid || undefined} aria-describedby={describedBy} onInput={onInput} />
  )
}

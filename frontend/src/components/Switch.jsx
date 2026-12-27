// 스위치 — 설정의 참 · 거짓 칸 하나(ui-overhaul §6.4). `role="switch"` + `aria-checked` 단추이고 모양은 index.css 의 `.switch` 가 맡는다.
// 숨은 체크박스를 쓰지 않는다 — Space · Enter 토글은 `<button>` 이 공짜로 준다.
//   · checked / onChange(next) — 값은 부모가 쥔다. onChange 는 새 불리언을 받는다. 호출부 onClick 은 먼저 불리고 preventDefault 하면 토글을 막는다.
//   · label — 주면 줄 전체(<label>)가 눌리고 라벨 글이 접근 이름이 된다(왼쪽 글 · 오른쪽 스위치). 안 주면 호출부가 `aria-label` 을 단다.
//   · className — label 이 있으면 줄(<label>)에, 없으면 단추에 붙는다. `id` · `aria-*` · `ref` 같은 나머지 속성은 모두 단추로 간다.
//   · testId — 단추의 data-testid(스펙이 aria-checked 를 읽는 자리). 나머지 속성으로 `data-testid` 를 직접 줘도 된다.
// 설정 묶음(`.settings-group`) 안의 켜고 끄는 줄은 아래 `SwitchRow` 이고, 폼 안의 스위치는 `submitOnEnter` 로 옛 체크 칸처럼 Enter 에 폼을 보낸다(D662 3).
import { useId } from 'react'
import InfoTip from './InfoTip.jsx'

export default function Switch({ checked, onChange, label = null, disabled = false, className = '', testId, onClick, ...rest }) {
  const toggle = (event) => {
    if (onClick) onClick(event)
    if (!event.defaultPrevented && onChange) onChange(!checked)
  }
  const control = (
    <button data-testid={testId} {...rest} type="button" role="switch" aria-checked={!!checked} disabled={disabled} onClick={toggle}
      className={label ? 'switch' : `switch ${className}`} />
  )
  if (!label) return control
  return (
    <label className={`flex items-center justify-between gap-3 select-none ${disabled ? 'cursor-default' : 'cursor-pointer'} ${className}`}>
      <span className={`text-sm text-ink ${disabled ? 'opacity-60' : ''}`}>{label}</span>
      {control}
    </label>
  )
}

// 켜고 끄는 설정 한 줄(D662 3 - 공용 설정 줄 `.settings-row`). 왼쪽에 이름(`title`)과 흐린 설명(children), 오른쪽에 스위치다. 줄 전체가 label 이라 이름을 눌러도
// 켜지고, 스위치의 접근 이름은 줄의 이름(aria-labelledby) · 설명은 aria-describedby 다. `status` 는 설명 아래의 줄(잠긴 까닭 같은 것)이다.
// `tip` 은 이름 옆 ⓘ 의 글이다(D752 - 설정 설명은 늘 보이지 않고 비용 · 보안 · 개인정보 · 되돌리기 어려운 일만 ⓘ 에 남긴다). label 은 `htmlFor` 로 스위치에 묶여
// 그 ⓘ 단추가 줄의 컨트롤을 빼앗지 않는다. 설명과 `status` 는 글만 둔다 - 거기 단추 · 입력칸이 서면 누른 것이 그것으로 간다
export function SwitchRow({ title, checked, disabled = false, onChange, testId, status = null, tip = null, children = null }) {
  const id = useId()
  return (
    <label htmlFor={`${id}-switch`} className={`settings-row ${disabled ? 'cursor-default' : 'cursor-pointer'}`}>
      <span className="settings-row-text">
        <span className="settings-row-title"><span id={`${id}-name`}>{title}</span>{tip && <> <InfoTip label={title} text={tip} /></>}</span>
        {children && <span id={`${id}-about`} className="settings-row-desc">{children}</span>}
        {status}
      </span>
      <Switch id={`${id}-switch`} checked={checked} disabled={disabled} onChange={onChange} testId={testId}
        aria-labelledby={`${id}-name`} aria-describedby={children ? `${id}-about` : undefined} />
    </label>
  )
}

// 폼 안의 스위치(옛 체크 칸)에서 누른 Enter 는 폼을 보낸다 - 원래 체크 칸이 하던 암묵 제출 그대로다. 스위치는 단추라 그냥 두면 Enter 가 칸을 다시 뒤집는다.
// Space 는 그대로 칸을 바꾼다. 쓰는 곳은 `<Switch … onKeyDown={submitOnEnter} />` 다
export function submitOnEnter(event) {
  if (event.key !== 'Enter') return
  event.preventDefault()
  event.currentTarget.form?.requestSubmit()
}

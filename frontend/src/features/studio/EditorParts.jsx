// Studio 의 편집기들(에이전트 · 도구 · MCP 서버 · 스킬 · 평가 · 번들)이 같이 쓰는 칸들(D769) - 상세와 같은 틀 위에서 이름 자리가 입력칸이 되고, 화면 아래에 저장 줄이 남는다.
// 고칠 일이 드문 값(id · 꼬리표 …)은 접힌 Advanced 의 줄(`FieldRow`)로 내린다.
import { cloneElement, useId } from 'react'
import { Button } from '../../components/ui/index.js'

/** 칸 하나와 그 아래의 문제 한 줄 */
export function Checked({ problem = '', children }) {
  const id = useId()
  return (
    <div className="min-w-0">
      {cloneElement(children, { 'aria-invalid': problem ? true : undefined, 'aria-describedby': problem ? id : undefined })}
      {problem && <p id={id} role="alert" className="mt-1 text-xs text-err">{problem}</p>}
    </div>
  )
}

/** 머리의 이름 · 설명 칸 */
export function HeadFields({ name, about, onName, onAbout, problems = {}, aboutPlaceholder, aboutMax, multiline = false, aboutLabel = 'Description', nameLabel, nameMax = 64, autoFocus = false }) {
  const About = multiline ? 'textarea' : 'input'
  return (
    <div className="flex flex-col gap-2">
      <Checked problem={problems.name}>
        <input className="input input-lg detail-name-input" placeholder="Name" aria-label={nameLabel} maxLength={nameMax} autoComplete="off" autoFocus={autoFocus}
          value={name} onChange={(event) => onName(event.target.value)} />
      </Checked>
      <Checked problem={problems.description}>
        <About className="input input-lg" placeholder={aboutPlaceholder} aria-label={aboutLabel} maxLength={aboutMax} autoComplete="off"
          value={about} onChange={(event) => onAbout(event.target.value)} />
      </Checked>
    </div>
  )
}

/** 설정 한 줄 - 왼쪽에 이름, 오른쪽에 입력칸 하나 */
export function FieldRow({ title, children }) {
  return (
    <label className="settings-row">
      <span className="settings-row-text"><span className="settings-row-title">{title}</span></span>
      <span className="w-72 min-w-0 shrink">{children}</span>
    </label>
  )
}

/** `children` 은 단추 왼쪽의 글(저장하면 어떻게 되는지). `inline` 은 화면 아래에 붙지 않고 칸 바로 아래에 선다 */
export function SaveRow({ busy, disabled = false, label = 'Save', onCancel, onSave, testId, children = null, inline = false }) {
  return (
    <div className={`settings-actions ${inline ? 'pt-2' : 'save-bar'}`}>
      {children}
      <Button size="lg" onClick={onCancel} disabled={busy}>Cancel</Button>
      <Button variant="primary" size="lg" onClick={onSave} busy={busy} disabled={disabled} data-testid={testId}>{label}</Button>
    </div>
  )
}

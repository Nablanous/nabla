// 가린 글(D703) - 계정 메일처럼 화면 공유 · 그림에 남으면 안 되는 값. 처음에는 같은 모양의 가림 글(`maskLike`)을 흐림으로 보이고 실제 값은 DOM 에 없다 -
// 복사 · 확장 프로그램 · 스펙 스냅숏으로도 새지 않는다. 눈 단추(`aria-pressed`)나 가림 글을 누르면 실제 값이 선다.
// 드러냄은 이 부품의 상태이고 그 값에 묶인다 - 값이 바뀌면(다른 에이전트를 골랐다) 다시 가려지고, 화면을 떠나면 사라진다(저장하지 않는다). 화면은 하위 화면을 숨긴 채
// 마운트로 남기므로 "떠남" 은 언마운트가 아니라 감싼 자리(탭 · Settings 절 · 좁은 창의 칸 · Studio 보기)가 숨거나 Settings 칸이 덮는 순간(`lib/paneShown.js`)과
// 조상 `<details>` 가 접히는 순간이다 - 그때 바로 거둬 숨은 DOM 에도 남지 않는다.
// 눈 단추의 접근 이름은 상태와 상관없이 `Show email` 이고 상태는 `aria-pressed` 가 말한다(토글 단추의 이름은 바뀌지 않는다). 가린 동안 화면 읽기 프로그램은
// `Hidden email` 을 듣고, 가림 글을 누르는 것은 포인터의 지름길일 뿐이라 키보드의 길은 눈 단추 하나다. 마우스 툴팁만 `Show email` · `Hide email` 을 오간다.
// 흐림은 어깨 너머 · 화면 공유 · 그림을 막는 장치이지 보안 경계가 아니다 - API 응답에는 값이 그대로 있다.
// 메일을 그리는 안쪽 표면은 이 부품을 지나야 한다(tests/governance/test_email_privacy.py). 바깥 표면(목록 줄 · 레일 · 툴팁 · title)은 메일을 받지 않는다.
// 채팅 엔진의 설정 화면이 계정을 가리는 동작만 참고했다 - 코드는 새로 썼다(THIRD_PARTY_LICENSES.md 의 t3code `Studied for behavior only` 줄).
import { useCallback, useContext, useRef, useState } from 'react'
import IconButton from './IconButton.jsx'
import { IconEye, IconEyeOff, IconPencil } from './icons.jsx'
import { hasEmail, maskLike, splitEmails } from '../lib/privateText.js'
import { PaneShown, useCloseOnFold } from '../lib/paneShown.js'

/** `wrap` - 한 줄에서 자르지 않고 감는다(계정 메뉴의 머리처럼 메일 전체가 어느 계정인지를 말하는 자리). 기본은 한 줄 말줄임이다 */
export default function PrivateText({ value, what = 'email', className = '', testId = undefined, wrap = false }) {
  const text = typeof value === 'string' ? value.trim() : ''
  const paneShown = useContext(PaneShown)
  const root = useRef(null)
  const [state, setState] = useState({ text, shown: false })
  if (state.text !== text || (state.shown && !paneShown)) {
    setState({ text, shown: false })
  }
  const shown = state.text === text && state.shown
  const hide = useCallback(() => setState({ text, shown: false }), [text])
  // 접는 묶음(`<details>` - CollapsibleGroup · Advanced)은 닫혀도 안을 DOM 에 남긴다 - 드러낸 동안 조상 묶음이 접히면 그 자리에서 거둔다
  useCloseOnFold(root, shown, hide)
  if (!text) return null
  return (
    <span ref={root} className={`private-text ${className}`} data-shown={shown ? 'true' : 'false'} data-wrap={wrap ? 'true' : undefined} data-testid={testId}>
      {shown
        ? <span className="private-text-value">{text}</span>
        : <span className="private-text-value" aria-hidden="true" onClick={() => setState({ text, shown: true })}>{maskLike(text)}</span>}
      {shown ? null : <span className="sr-only">{`Hidden ${what}`}</span>}
      <IconButton label={`Show ${what}`} title={shown ? `Hide ${what}` : `Show ${what}`} icon={shown ? IconEyeOff : IconEye}
        aria-pressed={shown} onClick={() => setState({ text, shown: !shown })} className="private-text-toggle"
        data-testid={testId ? `${testId}-toggle` : undefined} />
    </span>
  )
}

/** 서버 문장 속의 메일만 가린다(`Signed in as a@b.com` → `Signed in as ` + PrivateText). 메일이 없는 문장은 그대로다 */
export function PrivateInline({ text, what = 'email', className = '' }) {
  const parts = splitEmails(text)
  if (!parts.length) return null
  return (
    <span className={className}>
      {parts.map((part, i) => (part.email ? <PrivateText key={i} value={part.email} what={what} /> : <span key={i}>{part.text}</span>))}
    </span>
  )
}

/** 메일이 들 수 있는 입력칸 - 계정 이름표 · 폴더처럼 저장된 값이나 사람이 친 초안에 메일이 들 수 있는 칸. 칸(그 value)은 드러냄과 같아서, 사람이 고치는 동안(칸에
 *  쳤거나 `editLabel` 단추를 눌렀다)만 원래 글을 든 칸이 선다. 자리가 숨거나(PaneShown) 조상 `<details>` 가 접히면 닫히고, 값에 메일이 있으면 가린 글과 다시 여는
 *  단추로 선다 - 안 그러면 접힌 묶음 · 숨은 탭의 칸에 메일이 남는다. 값은 부른 쪽 상태라 초안은 그대로 남는다. `ref` 는 칸에만 단다 */
export function PrivateInput({ value, onChange, editLabel, testId = undefined, mono = false, disabled = false, autoFocus = false, ref = null, ...input }) {
  const paneShown = useContext(PaneShown)
  const root = useRef(null)
  const [editing, setEditing] = useState(false)
  if (editing && !paneShown) setEditing(false)
  const close = useCallback(() => setEditing(false), [])
  useCloseOnFold(root, editing, close)
  const attach = useCallback((el) => {
    root.current = el
    if (typeof ref === 'function') ref(el)
    else if (ref) ref.current = el
  }, [ref])
  if (!editing && hasEmail(value)) {
    return (
      <span ref={root} className="flex min-w-0 flex-1 items-center gap-2">
        <span className={`min-w-0 flex-1 text-ink ${mono ? 'font-mono text-xs break-all' : 'text-sm'}`} data-testid={testId}><PrivateInline text={value} /></span>
        <IconButton label={editLabel} icon={IconPencil} size={14} disabled={disabled} onClick={() => setEditing(true)} />
      </span>
    )
  }
  return (
    <input ref={attach} value={value} disabled={disabled} autoFocus={autoFocus || editing} {...input}
      onChange={(e) => { setEditing(true); onChange(e) }} />
  )
}

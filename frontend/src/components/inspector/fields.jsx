// 인스펙터 공용 소형 입력(칸·접이식·패널 머리·MD 불러오기) — D118 R2 에서 Inspector.jsx 에서 옮겼다.
// 설명은 칸 옆의 ⓘ 하나다(ui-overhaul §8.6): 칸 컴포넌트는 문안이 아니라 키(`info: 'node.run_mode'`)를 받고 글은 lib/inspectorTips.js 한 표에서 찾는다.
import { useId, useRef, useState } from 'react'
import { IconTrash, IconUpload, IconX, IconChevronDown, IconChevronRight } from '../icons.jsx'
import IconButton from '../IconButton.jsx'
import InfoTip from '../InfoTip.jsx'
import Switch from '../Switch.jsx'
import { tip } from '../../lib/inspectorTips.js'

// ⓘ — 표에 없는 키는 아무것도 그리지 않는다(앱이 죽지 않는다. 빠진 키는 tests/governance/test_inspector_tips.py 가 잡는다).
// 접근 이름은 사람이 읽는 라벨(`About Permission`)이라 라벨이 글이 아닌 칸은 infoLabel 로 따로 받는다.
function Info({ info, label, className = 'ml-1' }) {
  const text = tip(info)
  return text ? <InfoTip label={label} text={text} className={className} /> : null
}
const labelText = (label, fallback) => (typeof label === 'string' ? label : fallback)

/* ── 공용 소형 입력 ─────────────────────────────────────────────── */
// hint 는 **상태를 말하는** 짧은 글(미측정 · 강도를 받지 않음)만 쓴다 — 칸 아래 한 줄이다. 개념 설명은 info(ⓘ)로 간다.
export function Field({ label, info, infoLabel, hint, children }) {
  // <label> 대신 <div>: 라벨 안에 업로드 버튼이 있을 때 라벨 텍스트 클릭이
  // 첫 labelable 요소(버튼)로 포워딩되어 파일 다이얼로그가 오발되는 것 방지.
  return (
    <div className="block mb-2.5">
      <div className="text-xs text-mut mb-1">{label}{info && <Info info={info} label={infoLabel || labelText(label, info)} />}</div>
      {children}
      {hint && <div className="mt-1 text-xs text-dim">{hint}</div>}
    </div>
  )
}
export const Text = ({ value, onChange, ...p }) => <input className="input" value={value ?? ''} onChange={(e) => onChange(e.target.value)} {...p} />
export const Num = ({ value, onChange, ...p }) => <input type="number" className="input" value={value ?? ''} onChange={(e) => onChange(e.target.value === '' ? undefined : Number(e.target.value))} {...p} />
// 긴 글 칸은 세로 드래그로 늘릴 수 있게 한다(resize-y) — 인스펙터 폭은 고정이라 rows 를
// 아무리 키워도 사람마다 필요한 높이가 다르다. 기본 높이는 넉넉히, 나머지는 사용자 손에.
// 나머지 속성(aria-label · placeholder 등)은 Text·Num 처럼 그대로 넘긴다 — Field 의 라벨이 <div> 라 칸의 접근 이름은
// 호출부가 aria-label 로 준다.
export const Area = ({ value, onChange, rows = 4, mono, ...p }) => <textarea rows={rows} className={`input resize-y min-h-[4.5rem] ${mono ? 'font-mono text-xs' : ''}`} value={value ?? ''} onChange={(e) => onChange(e.target.value)} {...p} />
export const Sel = ({ value, onChange, options, ...p }) => (
  <select className="input" value={value ?? ''} onChange={(e) => onChange(e.target.value)} {...p}>
    {options.map((o) => (typeof o === 'string'
      ? <option key={o} value={o}>{o}</option>
      : o.group
        ? <optgroup key={o.group} label={o.group}>
            {o.options.map((x) => <option key={x.value} value={x.value} disabled={x.disabled} title={x.title}>{x.label}</option>)}
          </optgroup>
        : <option key={o.value} value={o.value} disabled={o.disabled} title={o.title}>{o.label}</option>))}
  </select>
)

// 모델 엔트리 → 선택기 옵션 라벨.
// 픽커는 connectedModels 로 이미 걸러진 목록을 받는다(lib/models.js) — 여기 남는 미가용 항목은
// "지금 선택돼 있어서 유지된" 하나뿐이므로, 그 하나만 비활성 + 사유로 표시된다.
export const modelOption = (m) => ({
  value: 'id:' + m.id,
  label: `${m.id} · ${m.interface === 'api' ? 'API' : 'CLI'}${m.available === false ? ` — ${m.availability_reason || 'unavailable'}` : ''}`,
  disabled: m.available === false,
  title: m.availability_reason || '',
})
// 토글은 Switch 한 줄이다 - 글은 왼쪽, 스위치는 오른쪽(ui-overhaul §6.4). <label> 안에 버튼(ⓘ)을 넣지 않는다: ⓘ 는 라벨 바깥, 글 바로 뒤에 선다.
// 줄 전체가 눌리는 것은 라벨의 after 가 줄을 덮기 때문이고, ⓘ 와 스위치는 그 위에 있다.
// ⓘ 의 이름(`About …`)이 토글의 라벨을 통째로 품으면 `getByLabel('라벨')` 이 스위치와 ⓘ 둘을 잡는다 - 그런 토글은 infoLabel 로 다른 낱말을 준다.
export function Toggle({ value, onChange, label, info, infoLabel }) {
  const id = useId()
  return (
    <div className="relative flex items-center justify-between gap-3 mb-1">
      <span className="min-w-0">
        <label htmlFor={id} className="text-sm text-mut cursor-pointer select-none after:absolute after:inset-0">{label}</label>
        {info && <span className="relative"><Info info={info} label={infoLabel || labelText(label, info)} /></span>}
      </span>
      <Switch id={id} checked={!!value} onChange={onChange} />
    </div>
  )
}

// 접이식 'Advanced' 섹션 — 자주 안 쓰는 옵션을 기본으로 감춘다. count 는 기본값이 아닌 칸 수(`Advanced · 2 set`).
// 머리 줄 전체가 눌리고(단추는 머리의 글 하나, 키보드 · aria-expanded 가 거기 선다) ⓘ 는 그 줄 안에 있으되 단추 바깥이다.
export function Details({ title = 'Advanced', info, count = 0, children, defaultOpen = false, testId }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="border border-line rounded-lg mt-3 mb-2.5 overflow-hidden" data-testid={testId}>
      <div onClick={() => setOpen(!open)} className="flex items-center gap-0.5 pl-3 pr-3 py-2 text-sm cursor-pointer hover:bg-hover">
        <button type="button" aria-expanded={open} className="text-left min-w-0 truncate font-medium text-mut">
          {title}{count > 0 && <span className="text-dim font-normal"> · {count} set</span>}
        </button>
        {info && <span onClick={(e) => e.stopPropagation()}><Info info={info} label={labelText(title, info)} /></span>}
        <span className="flex-1" />
        {open ? <IconChevronDown size={14} className="text-dim" /> : <IconChevronRight size={14} className="text-dim" />}
      </div>
      {open && <div className="px-3 pt-2.5 pb-1 border-t border-line bg-bg/40">{children}</div>}
    </div>
  )
}

// Advanced 안의 접이식 묶음(Output · Execution · Model) — 테두리 없이 머리 줄 하나다. 열린 채로 시작한다(Advanced 를 연 사람은 그 안을 보러 왔다).
// 묶음 머리에는 수를 달지 않는다 - 바꾼 칸의 수는 접힌 Advanced 머리 하나가 센다(열린 묶음은 칸이 바로 보인다).
export function Group({ title, children, defaultOpen = true, testId }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="mb-2" data-testid={testId}>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="group-label w-full flex items-center gap-1 py-1 hover:text-ink">
        {open ? <IconChevronDown size={12} /> : <IconChevronRight size={12} />}
        <span>{title}</span>
      </button>
      {open && <div className="pt-1">{children}</div>}
    </div>
  )
}

export const SubHead = ({ children, info }) => (
  <div className="group-label mb-1.5 mt-1">
    {children}{info && <span className="font-normal"><Info info={info} label={labelText(children, info)} /></span>}
  </div>
)

export function PanelHeader({ title, sub, info, onClose, onDelete, deleteTitle }) {
  return (
    <div className="flex items-start justify-between mb-3">
      <div>
        <h2 className="text-base font-medium text-ink">{title}</h2>
        {sub && <div className="text-xs text-dim mt-0.5">{sub}</div>}
      </div>
      <div className="flex items-center gap-1">
        {info && <Info info={info} label={labelText(title, info)} className="" />}
        {onDelete && <IconButton label={deleteTitle || 'Delete'} icon={IconTrash} size={14} danger onClick={onDelete} />}
        {onClose && <IconButton label="Close" icon={IconX} size={15} onClick={onClose} />}
      </div>
    </div>
  )
}

// 노드 패널의 머리 — 얼굴 · 역할 제목(그 자리에서 고친다) · 지우기 · 닫기. 보이는 이름은 `Role title` 하나다(노드 id 는 Advanced › Node ID).
// 제목을 비우면 캔버스 카드와 같은 사람 말(placeholder = nodeIdName)로 돌아간다. caption 은 에이전트가 아닌 종류(Function node · Nested team node)의 이름이다.
// fixedTitle 이 있으면 고칠 수 없는 제목이다 — 중첩 팀 노드의 이름은 가리키는 팀의 것이라 여기서 고치지 않는다.
export function NodeHeader({ face, title, placeholder, onTitle, fixedTitle, caption, info, onClose, onDelete, deleteTitle }) {
  return (
    <div className="mb-3">
      <div className="flex items-center gap-2">
        {face}
        {fixedTitle !== undefined
          ? <h2 className="flex-1 min-w-0 truncate text-base font-medium text-ink">{fixedTitle}</h2>
          : <input className="input text-base font-medium flex-1 min-w-0 border-transparent bg-transparent hover:border-line2 focus:border-blue focus:bg-field" aria-label="Role title"
              value={title || ''} placeholder={placeholder} spellCheck={false} onChange={(e) => onTitle(e.target.value)} />}
        <div className="flex items-center gap-1 shrink-0">
          {onDelete && <IconButton label={deleteTitle || 'Delete'} icon={IconTrash} size={14} danger onClick={onDelete} />}
          {onClose && <IconButton label="Close" icon={IconX} size={15} onClick={onClose} />}
        </div>
      </div>
      {caption && <div className="text-xs text-dim mt-0.5">{caption}{info && <Info info={info} label={labelText(caption, info)} />}</div>}
    </div>
  )
}

/* ── MD 파일 버튼 ─────────────────────────────────────────────── */
// md 파일 내용을 읽어 텍스트 필드에 주입(로컬 파일 → 역할 프롬프트). 칸은 공용 .icon-btn 그대로다(크기를 다시 짓지 않는다) -
// 라벨 줄 안에 서므로 바깥 여백만 줄여(-my-1) 줄 높이를 늘리지 않는다
export function MdAttachButton({ onText }) {
  const ref = useRef(null)
  return (
    <>
      <IconButton label="Load MD file contents" icon={IconUpload} onClick={() => ref.current?.click()} className="shrink-0 -my-1" />
      <input ref={ref} type="file" accept=".md,.markdown,.txt,text/plain" hidden
        onChange={async (e) => {
          const f = e.target.files?.[0]; e.target.value = ''
          if (f) onText(await f.text())
        }} />
    </>
  )
}

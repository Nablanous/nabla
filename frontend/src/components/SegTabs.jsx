// 세그먼트 탭 — 브레인 패널(파일/위키/그래프)·채팅 모드·라이브러리 뷰 공용. 고르는 칸이 서로 배타이므로 라디오 그룹으로 읽힌다
// (ui-overhaul §6.4): 틀은 role="radiogroup", 칸은 role="radio" + aria-checked(옛 aria-pressed 단추가 아니다).
//   · 키보드 — 로빙 tabindex(고른 칸만 Tab 으로 닿는다, 고른 것이 없으면 첫 켜진 칸). ←/↑ 앞 칸 · →/↓ 뒤 칸 · Home/End 처음/끝 칸으로 옮기며
//     그 칸을 고른다(맨 끝에서 돌아 나온다). disabled 칸은 건너뛴다.
//   · size — 'md'(기본, 28px) · 'sm'(24px). 높이는 컨트롤 토큰(--control-*)이 정한다.
//   · label — 그룹의 aria-label. testId — 틀의 data-testid.
//   · stackNarrow — 768px 보다 좁은 창에서 칸을 세로로 쌓는다(긴 이름 셋이 좁은 칸에서 잘리지 않게 - Settings › Approvals 의 방식 고르기).
//   · options[] — { value, label, title, disabled, ariaLabel, describedBy, testId }. disabled 옵션 = 자리만 예약(Δ Delta 등) — 클릭 무시, title 툴팁으로 사유 안내.
//     ariaLabel 을 주면 그것이 칸의 이름이다(아이콘만의 보기 전환에 쓴다). describedBy 는 칸의 aria-describedby(숫자 표지의 뜻처럼
//     이름에 섞지 않는 글), testId 는 칸의 data-testid 다.
// 고른 칸의 `bg-panel text-head shadow-card` 조각은 tests/governance/test_contrast_tokens.py 가 소스에서 찾는다 — 바꾸면 그 표를 같이 고친다.
// 겉(D710) — 채팅 엔진의 고르기 묶음처럼 테두리 없는 옅은 틀(`.seg-tabs` - line2 40% 면 · 8px 모서리) 안에서 고른 칸만 panel 면에 옅은 그림자로 뜬다(`.seg-tab`,
// 칸의 모서리는 6px). 두 클래스는 index.css 의 `D710 shared parts` 묶음이고, 그 규칙이 칸의 `shadow-card` 를 이겨 그림자를 단다.
import { useRef } from 'react'

const TRACK = { sm: 'h-[var(--control-sm)]', md: 'h-[var(--control-md)]' }
// 좁은 창에서 세로로 쌓을 때의 틀 - 넓은 창에서만 높이를 고정한다(Tailwind 가 찾도록 글자 그대로 쓴다).
// 세로 쌓기는 `max-md:` 에만 건다 - 맨 `flex-col` 을 `md:flex-row` 로 되돌리는 꼴이면 Chat 이 엔진 CSS(native.css, 같은 utilities 층이 뒤에 실린다)를
// 한 번 실은 뒤 엔진의 `.flex-col` 이 넓은 창에서도 이겨 세 칸이 28px 틀 밖으로 쏟아진다(D710 검증에서 origin/dev 에도 있던 결함으로 확인)
const TRACK_STACK = { sm: 'max-md:flex-col max-md:w-full md:h-[var(--control-sm)]', md: 'max-md:flex-col max-md:w-full md:h-[var(--control-md)]' }
const OPTION = { sm: 'px-2.5 text-xs', md: 'px-3 text-sm' }

export default function SegTabs({ value, onChange, options, size = 'md', label, testId, stackNarrow = false }) {
  const refs = useRef([])
  const dim = size === 'sm' ? 'sm' : 'md'
  // 켜진 칸의 자리들 — 화살표가 건너뛰고, Tab 이 닿는 한 칸(고른 칸, 없으면 첫 켜진 칸)도 여기서 정한다
  const enabled = options.map((o, i) => (o.disabled ? -1 : i)).filter((i) => i >= 0)
  const picked = options.findIndex((o) => o.value === value && !o.disabled)
  const tabStop = picked >= 0 ? picked : (enabled[0] ?? -1)

  const choose = (o) => { if (!o.disabled && onChange) onChange(o.value) }
  const onKeyDown = (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return
    const at = refs.current.indexOf(e.target)
    const pos = enabled.indexOf(at)
    if (pos < 0) return
    let next
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = enabled[(pos + 1) % enabled.length]
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = enabled[(pos - 1 + enabled.length) % enabled.length]
    else if (e.key === 'Home') next = enabled[0]
    else if (e.key === 'End') next = enabled[enabled.length - 1]
    else return
    e.preventDefault()
    refs.current[next]?.focus()
    if (options[next].value !== value) choose(options[next])
  }

  return (
    <div role="radiogroup" aria-label={label} data-testid={testId} onKeyDown={onKeyDown}
      className={`seg-tabs flex w-fit items-stretch ${stackNarrow ? TRACK_STACK[dim] : TRACK[dim]}`}>
      {options.map((o, i) => (
        <button key={o.value} ref={(el) => { refs.current[i] = el }} type="button" role="radio" data-testid={o.testId}
          aria-checked={value === o.value} aria-label={o.ariaLabel} aria-describedby={o.describedBy} tabIndex={i === tabStop ? 0 : -1}
          onClick={() => choose(o)} disabled={o.disabled} title={o.title}
          className={`seg-tab inline-flex items-center justify-center whitespace-nowrap font-medium transition-colors ${OPTION[dim]} ${stackNarrow ? 'max-md:h-[var(--control-md)] max-md:justify-start' : ''} ${
            o.disabled ? 'text-dim opacity-50 cursor-not-allowed'
              : value === o.value ? 'bg-panel text-head shadow-card' : 'text-mut hover:text-ink'
          }`}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

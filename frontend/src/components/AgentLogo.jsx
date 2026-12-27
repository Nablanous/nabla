// 에이전트 로고를 그리는 **하나의 부품**(중앙 지도 `lib/agentLogoMap.js` + 자산 `assets/agent-logos/`, D503). Agents 카드 · 팀 캔버스 노드 · 픽커 · 모델 배지 · 개인 에이전트가
// 전부 이것을 지난다 — `AgentAvatar` · `HarnessLogo` · `ModelLogo` · `PersonalLogo` 는 같은 규칙으로 얇게 감싼 입구일 뿐이다.
//
// 그리는 법은 매니페스트의 `tone` 이 정한다(tests/governance/test_agent_logos.py 가 파일과 맞대 본다):
//   mono · tint  한 색 SVG 를 인라인으로 — mono 는 판의 제목색(밝은 판 검정 · 어두운 판 흰색), tint 는 브랜드 색. path 만 읽는다(`parseMarkup`).
//   pair         공식 키트가 판마다 따로 낸 두 파일 — 둘 다 `<img>` 로 두고 CSS(`.logo-light` · `.logo-dark`)가 지금 판의 것 하나만 보인다. 칸은 다른 마크와 같은 블록이다(글줄 위에 놓이면 줄이 6px 높아진다).
//   color · png  자기 색을 가진 그림 하나 — `<img>`. 한 판에서 사라지는 그림은 배경을 깔지 않고 매니페스트의 `flip`(그 판의 이름)이 그 판에서만 명암을 뒤집는다(`data-logo-flip`, index.css). 파일은 그대로다.
//                `fill` 인 png(소유자가 고른 개인 에이전트의 캐릭터 사진 — Grok Bot · dot · Muse)는 틀을 가득 채운다. 바탕이 투명한 그림이라 원으로 자르지 않는다(D746 -
//                D549 의 원 자르기를 걷었다). `data-logo-photo` 표지로 어두운 판의 윤곽 빛(index.css)이 이 그림만 고른다.
// 크기: `size` 는 칸이고, 눈에 보이는 크기는 어느 로고나 칸의 0.92 로 같다(D813). 파일마다 여백과 생김새가 달라 같은 칸에서도 크기가 달라 보이므로 매니페스트의 `scale` 을 곱해 그린다 -
//   파일은 자르지 않고, 넘치는 것은 투명한 여백이라 줄의 자리(레이아웃)는 칸 그대로다. 봇 얼굴 · 캐릭터와도 같은 크기라 부르는 쪽은 얼굴의 칸을 그대로 넘긴다.
// 그림(`<img>`)을 불러오지 못하면 그 키만 중립 얼굴로 바꾼다(D549) — 깨진 그림 표시가 얼굴 자리에 남지 않는다.
//   glyph        공식 마크가 없는 것의 자리표시 획 — 상표를 옮겨 그리지 않는다. 중립 아이콘과 같은 굵기 · 색이다(이 PC 의 모델 `local-models`, D768).
//   generic      모르는 에이전트의 중립 아이콘.
// 접근성: 얼굴은 기본이 장식이다(aria-hidden) — 이름은 옆의 글자가 말한다. 홀로 서는 곳은 `label`(에이전트 이름)을 넘기면 `role="img"` + `aria-label` 이 된다.
// `title` 은 마우스 툴팁일 뿐 접근 이름을 바꾸지 않는다(목록 단추의 접근 이름이 로고 때문에 달라지면 안 된다).
import { useState } from 'react'
import { logoAsset, resolver } from '../lib/agentLogos.js'

const cx = (...parts) => parts.filter(Boolean).join(' ')

/** 장식이면 숨기고, 이름이 있으면 그림으로 읽힌다 */
const a11yOf = (label) => (label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': 'true' })

/** 마크만 — 틀이 없다. `logo` 는 매니페스트의 로고 키(모르면 중립 로고). `inherit` 는 한 색 마크를 둘레의 글자색으로 칠한다(앱 아이콘의 바탕 위, features/marketplace/AppLogo.jsx). */
export function LogoMark({ logo, size = 24, title, label = null, inherit = false, className = '' }) {
  // 못 불러온 키를 쥔다. 같은 자리가 다른 키를 받으면 그 기록을 지운다(렌더 중의 상태 맞춤) - 나중에 그 키로 돌아와도(A → B → A) 다시 그림을 시도한다
  const [lost, setLost] = useState(null)
  if (lost !== null && lost !== logo) setLost(null)
  const broken = lost !== null && lost === logo
  const a = logoAsset(broken ? resolver.fallback : logo)
  const onError = () => setLost(logo)
  const a11y = a11yOf(label)
  // 한 줄(flex)에 긴 글과 나란히 서도 눌리지 않고, `scale` 을 곱한 크기로 그려도 바깥 여백이 그 차이를 메워 칸은 `size` 그대로다. 크기를 style 로 주는 까닭 — Tailwind preflight 의
  // `img { height: auto }` 가 height 속성을 이겨 가로로 긴 그림의 칸이 납작해진다
  const drawn = size * (a.scale || 1)
  const box = { flexShrink: 0, width: drawn, height: drawn, maxWidth: 'none', margin: (size - drawn) / 2, objectFit: 'contain' }
  const mark = { display: 'block', ...box }

  if (a.tone === 'mono' || a.tone === 'tint') {
    return (
      <svg viewBox={a.inline.viewBox} fill={a.tone === 'tint' && !inherit ? a.color : 'currentColor'} data-logo={a.key}
        className={className} style={{ ...mark, color: inherit ? undefined : 'var(--color-head)' }} {...a11y}>
        {title ? <title>{title}</title> : null}
        {a.inline.paths.map((p, i) => <path key={i} d={p.d} fillRule={p.fillRule} />)}
      </svg>
    )
  }

  if (a.tone === 'pair') {
    return (
      <span className={cx('flex shrink-0', className)} data-logo={a.key} style={{ width: size, height: size }} {...a11y}>
        {/* display 는 CSS(`.logo-light` · `.logo-dark`, 지금 판의 것 하나만 block)가 정한다 — 인라인 display 를 주면 그 규칙을 덮어 두 판의 그림이 함께 보인다 */}
        <img src={a.urls.light} alt="" title={title} draggable={false} className="logo-light" style={box} onError={onError} />
        <img src={a.urls.dark} alt="" title={title} draggable={false} className="logo-dark" style={box} onError={onError} />
      </span>
    )
  }

  if (a.tone === 'color' || a.tone === 'png') {
    // 그림은 모두 바탕이 투명해 자르지 않는다(D746) - 파일이 통째로 앱 아이콘인 것(`tile`)만 모서리를 둥글린다
    const round = a.tile ? { borderRadius: Math.round(size * 0.22) } : null
    return (
      <img src={a.url} alt={label || ''} title={title} draggable={false} data-logo={a.key} data-logo-photo={a.fill ? '' : undefined}
        data-logo-flip={a.flip || undefined} onError={onError} className={className} style={{ ...mark, ...round }} {...(label ? {} : { 'aria-hidden': 'true' })} />
    )
  }

  if (a.tone === 'glyph') {
    return (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"
        data-logo={a.key} className={className} style={{ ...mark, color: 'var(--color-mut)' }} {...a11y}>
        {title ? <title>{title}</title> : null}
        <path d={a.glyph} />
      </svg>
    )
  }

  // generic — 사람 아닌 실행체의 칩. 어느 에이전트의 것도 아니라 글자도 상표도 없다. 그림을 못 불러와 대신 선 것이면 `data-logo-lost` 가 그 키다
  return (
    <svg viewBox="0 0 24 24" data-logo={a.key} data-logo-lost={broken ? logo : undefined} className={className}
      style={{ ...mark, color: 'var(--color-dim)' }} {...a11y}>
      {title ? <title>{title}</title> : null}
      <g fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <rect x="5" y="7" width="14" height="11" rx="3" />
        <path d="M12 7V4.5M9.5 12h.01M14.5 12h.01M9.5 15h5" />
      </g>
    </svg>
  )
}

/** 무엇으로든 로고를 푼다 — 서비스 id(클라우드 개인 에이전트) > 제공자 > 모델 id > 이 PC 의 모델의 이름(`localModel`, D810) > 에이전트 문서(또는 agentRef). 모르면 중립 로고. */
export default function AgentLogo({ agent = null, agentRef = null, provider = null, modelId = null, submodel = null, service = null, localModel = null, size = 24, title, label = null, className = '' }) {
  let key
  if (service) key = resolver.serviceKey(service)
  else if (provider) key = resolver.providerKey(provider)
  else if (modelId || submodel) key = resolver.modelKey(modelId, submodel)
  else if (localModel !== null) key = resolver.localModelKey(localModel)
  else key = resolver.agentKey(agent, agentRef)
  return <LogoMark logo={key} size={size} title={title} label={label} className={className} />
}

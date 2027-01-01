// 상세 화면의 틀(D769) - 위의 얇은 띠(Back · 동작), 머리(이름 · 설명 · 상태 줄), 그 아래 한 열의 묶음들. 에이전트 · Chat 만의 에이전트 · 개인 에이전트 · Del · 팀은 큰 얼굴(`face`)이,
// Studio 의 도구 · 스킬 · 서버 · 평가 · 번들은 작은 단색 아이콘(`mark`)이 이름 앞에 선다. 화면 전체가 구르고 띠만 위에 남는다. 이름이 띠 뒤로 넘어가면 띠에 같은 이름이 작게 선다 - 그 글은 CSS(`data-title`)라 문서에는 이름이 늘 하나다.
import ActivityIndicator from './ActivityIndicator.jsx'
import IconButton from './IconButton.jsx'
import StateWord from './StateWord.jsx'
import ToolIcon from './ToolIcon.jsx'
import StudioError from './studio/StudioError.jsx'
import { IconArrowLeft } from './icons.jsx'

/** 머리의 얼굴 한 변(px) */
export const DETAIL_FACE = 64

/** 상태 한 낱말 */
export function DetailStatus({ tone, word, ...rest }) {
  return <StateWord tone={tone} className="shrink-0" {...rest}>{word}</StateWord>
}

/** 상세가 서기 전의 칸 - 읽는 중이거나 읽지 못했다. 좁은 창에서는 돌아갈 띠가 함께 선다(`onBack`) */
export function DetailPending({ label, error = null, errorEl = null, onRetry = null, onBack = null, backLabel = 'Back to the list', backTestId = undefined }) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      {onBack && <div className="pane-header detail-bar"><IconButton label={backLabel} icon={IconArrowLeft} size="md" onClick={onBack} data-testid={backTestId} /></div>}
      <div className="flex min-h-0 flex-1 items-center justify-center">
        {errorEl || (error ? <StudioError error={error} onRetry={onRetry} page /> : <ActivityIndicator label={label} className="text-sm text-dim" live />)}
      </div>
    </div>
  )
}

/** `face` - 64px 얼굴 · `mark` - 얼굴이 없는 것의 아이콘 이름(components/ToolIcon.jsx) · `off` - 꺼진 것이라 아이콘이 흐리다 · `title` - 이름(고치는 화면은 `fields` 로 이름 · 설명의 입력칸을 준다) · `outerTitle` - 띠에 설 바깥 이름(메일을 걷은 글) · `status` - 상태 줄의 조각들 ·
 *  `blurb` - 설명 · `strip` - 띠 바로 아래의 알림 · `titleAs` - 제목의 단(팀 · Studio 는 h2) */
export default function DetailFrame({ testId, headerTestId, face = null, mark = '', off = false, title, outerTitle = '', titleAs: Title = 'h1', titleRef = null, status = null, blurb = '', fields = null,
  onBack = null, backLabel = 'Back to Agent Hub', backTestId, actions = null, strip = null, wide = false, children, ...rest }) {
  return (
    <div className="detail" data-wide={wide || undefined} data-testid={testId} {...rest}>
      <header className="contents" data-testid={headerTestId}>
        <div className="pane-header detail-bar">
          {onBack && <IconButton label={backLabel} icon={IconArrowLeft} size="md" onClick={onBack} data-testid={backTestId} />}
          <span className="detail-bar-title" data-title={outerTitle} aria-hidden="true" />
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </div>
        <div className="detail-hero" data-mark={mark || undefined}>
          {face}
          {mark && <span className={`detail-mark${off ? ' opacity-40' : ''}`}><ToolIcon name={mark} size={24} /></span>}
          <div className="min-w-0 flex-1">
            {fields || (
              <>
                <Title ref={titleRef} className="pane-title detail-title" tabIndex={-1}>{title}</Title>
                {blurb && <p className="detail-blurb" title={typeof blurb === 'string' ? blurb : undefined}>{blurb}</p>}
                {status && <div className="detail-status">{status}</div>}
              </>
            )}
          </div>
        </div>
      </header>
      {strip}
      <div className="canvas-column">{children}</div>
    </div>
  )
}

// Providers · Settings › API keys 의 작은 부품 — 로고 칸 · 공급자 줄 · 창 껍데기 · 복사 칸. 공용 부품(Modal · IconButton)을 감쌀 뿐
// 새 버튼 크기 · 카드를 짓지 않는다(ui-overhaul §6). 오른쪽 단추는 `btn-* btn-sm` 그대로다.
import { useEffect, useRef, useState } from 'react'
import Modal from '../../../components/Modal.jsx'
import IconButton from '../../../components/IconButton.jsx'
import AgentLogo from '../../../components/AgentLogo.jsx'
import { PrivateInline } from '../../../components/PrivateText.jsx'
import StateWord from '../../../components/StateWord.jsx'
import Switch from '../../../components/Switch.jsx'
import { resolver } from '../../../lib/agentLogos.js'
import { hasEmail } from '../../../lib/privateText.js'
import { useContextMenu } from '../../../lib/useContextMenu.js'
import { IconCheck, IconCopy, IconMore, IconUsers, IconX } from '../../../components/icons.jsx'

/** 줄의 얼굴 — 하네스(구독) · 제공자(API 키) · 서비스(개인 에이전트) · 이 PC 의 모델(`localModel` - 그 이름) 마크, 없으면 `icon`(기본은 사람들 아이콘 - 글자 모노그램은 쓰지 않는다, D198).
 *  마크는 중앙 로고 지도(assets/agent-logos/MANIFEST.json)가 정하고 판 없이 같은 크기로 바로 선다(D769 · D813). 서비스는 중립이 아닌 자기 로고가 있을 때만 그린다. `size` 는 칸의 한 변이다. */
export function ConnectLogo({ harness = null, provider = null, service = null, localModel = null, icon: Icon = IconUsers, size = 28 }) {
  const own = service && resolver.serviceKey(service) !== resolver.fallback
  // 이 PC 의 CLI 가 이은 연결은 서비스 칸에 그 하네스의 id 를 싣는다
  const cli = harness || (!own && service && resolver.harnessKey(service) !== resolver.fallback ? service : null)
  return (
    <span className="inline-flex shrink-0 items-center justify-center text-mut" style={{ width: size, height: size }} aria-hidden="true">
      {cli ? <AgentLogo agentRef={cli} size={size} />
        : provider ? <AgentLogo provider={provider} size={size} />
          : own ? <AgentLogo service={service} size={size} />
            : localModel !== null ? <AgentLogo localModel={localModel} size={size} />
              : <Icon size={Math.round(size * 0.7)} />}
    </span>
  )
}

/** 공급자 · 계정의 켜기 스위치. `flip` - `{ on, set(다음), busy, label, testId }`. 저장하는 동안은 끄지 않고 누름만 받지 않는다(키보드 초점이 남는다) */
export function ProviderSwitch({ flip }) {
  return (
    <Switch checked={flip.on} onChange={flip.set} onClick={(event) => { if (flip.busy) event.preventDefault() }} aria-busy={flip.busy || undefined} aria-label={flip.label} testId={flip.testId} />
  )
}

/** 상세 머리의 상태 줄 - 짧은 사실들. `tone` 은 첫 사실(상태 낱말)의 것이다. 메일은 가린 글이다(D703) */
export function ProviderFacts({ tone = null, lines, testId }) {
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-3.5 gap-y-1" data-testid={testId}>
      {lines.map((line, at) => (
        <StateWord key={line} tone={(at === 0 && tone) || undefined}><PrivateInline text={line} /></StateWord>
      ))}
    </div>
  )
}

/** 공급자 줄 하나(D699 - 명세 3.3) - 얼굴 · 이름 · 흐린 한 줄, 오른쪽에 동작 · 켜기 스위치 · ⋯(오른쪽 누름도 같은 메뉴다). 줄 아래의 칸(로그인 · 설치 · 키)은 `children` 이다 -
 *  묶음의 나눔선이 줄과 칸 사이에 서지 않게 둘을 한 덩어리로 감싼다. `title` 은 줄에 보이는 이름이 읽기 이름(`name`)과 다를 때다. `indent` 는 구독 줄 아래의 계정 줄이다(얼굴 칸만큼 들여 그 구독에 딸린 것으로 읽힌다) */
export function ProviderRow({ logo = null, name, title = name, meta, metaPrefix = null, flip = null, action = null, menu = null, testId, agentId = null, indent = false, children = null }) {
  const ctx = useContextMenu()
  const items = Array.isArray(menu) && menu.length ? menu : null
  return (
    <div data-testid={testId} data-agent-id={agentId || undefined}>
      <div className={indent ? 'settings-row pl-[3.75rem]' : 'settings-row'} {...(items ? ctx.rowProps(items) : {})}>
        <div className="flex min-w-0 flex-1 items-center gap-3">
          {logo}
          <div className="settings-row-text">
            <div className="settings-row-title truncate">{hasEmail(title) ? <PrivateInline text={title} /> : title}</div>
            {/* 연결된 줄의 둘째 글은 `Signed in as a@b.com` 이다 - 메일은 가린 글이고 툴팁에 싣지 않는다(D703) */}
            {metaPrefix ? (
              <div className="settings-row-desc flex min-w-0 flex-wrap items-center gap-x-1" data-testid={testId ? `${testId}-meta` : undefined}>
                <span className="shrink-0 font-medium text-warn" title={metaPrefix.title || undefined} data-testid={testId ? `${testId}-block` : undefined}>{metaPrefix.text}</span>
                {meta && (
                  <>
                    <span aria-hidden="true" className="max-sm:hidden">·</span>
                    {hasEmail(meta) ? <PrivateInline text={meta} className="private-line" /> : <span className="truncate" title={meta}>{meta}</span>}
                  </>
                )}
              </div>
            ) : meta && (hasEmail(meta)
              ? <div className="settings-row-desc" data-testid={testId ? `${testId}-meta` : undefined}><PrivateInline text={meta} className="private-line" /></div>
              : <div className="settings-row-desc truncate" title={meta} data-testid={testId ? `${testId}-meta` : undefined}>{meta}</div>)}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {action}
          {flip && <ProviderSwitch flip={flip} />}
          {items && <IconButton label={`More actions for ${name}`} icon={IconMore} size="md" {...ctx.buttonProps(items, 'row')} />}
        </div>
      </div>
      {children}
      {ctx.element}
    </div>
  )
}

/** 창 껍데기 — 얼굴 칸 · 제목 · 한 줄 부제 · 닫기, 아래에 몸통과 단추 줄. Settings 창 위에 뜨므로 body 에 붙인다. */
export function ConnectModal({ logo, title, subtitle, onClose, children, footer = null, testId }) {
  return (
    <Modal onClose={onClose} label={title} size="sm" portal className="p-5" boxTestId={testId}>
      <div className="flex items-start gap-3">
        {logo}
        <div className="min-w-0 flex-1">
          <h2 className="text-base font-medium text-ink truncate">{title}</h2>
          {subtitle && <p className="text-xs text-dim mt-0.5">{subtitle}</p>}
        </div>
        <IconButton label="Close" icon={IconX} size="md" onClick={onClose} className="shrink-0 -mr-1 -mt-1" />
      </div>
      <div className="mt-5 space-y-4">{children}</div>
      {footer && <div className="mt-5 flex items-center gap-2">{footer}</div>}
    </Modal>
  )
}

/** 고정 글 한 칸 + Copy — 명령 · 주소. 복사는 클립보드에만 쓴다(값을 저장하지 않는다). 폴더 이름 같은 곳에 든 메일은 가린 글이고, Copy 는 온전한 글을 담는다(D703). */
export function CopyField({ text, label, testId }) {
  const [copied, setCopied] = useState(false)
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      clearTimeout(timer.current)
      timer.current = setTimeout(() => setCopied(false), 1600)
    } catch { /* 클립보드를 못 쓰면 글을 직접 고르면 된다 — 칸은 고를 수 있다 */ }
  }
  return (
    <div className="flex items-center gap-2 rounded-lg border border-line bg-field pl-3 pr-1.5 py-1.5 min-w-0" data-testid={testId}>
      {/* 주소 · 명령은 끝까지 보여야 한다 — 자르지 않고 줄을 바꾼다 */}
      <code className="font-mono text-sm text-ink break-all select-all min-w-0 flex-1"><PrivateInline text={text} /></code>
      <button type="button" className="btn-secondary btn-sm shrink-0" onClick={copy} aria-label={`Copy ${label}`}>
        {copied ? <IconCheck size={12} /> : <IconCopy size={12} />}{copied ? 'Copied' : 'Copy'}
      </button>
    </div>
  )
}

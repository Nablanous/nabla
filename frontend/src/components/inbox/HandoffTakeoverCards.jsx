// Inbox 이어받기 카드(Persistent Agent v2 Phase 4 · Cross-Assistant Handoff) —
// 침묵 감지 경보(SilenceTakeoverCard)와 대기 중인 구조화 인수인계 제안(StructuredHandoffCard)을 그린다.
// 카드 머리는 에이전트의 얼굴과 사람이 읽는 이름이다 - 침묵 카드는 조용해진 에이전트 하나, 제안 카드는 넘기는 쪽 → 받는 쪽. 얼굴은 Inbox 의 다른 카드와 같은 부품이다
// (개인 에이전트는 보낸 이 얼굴 `SenderFace` - 캐릭터 사진 · 하네스 마크 · 머리글자, 로스터 에이전트는 `AgentAvatar`). 연결 id · 에이전트 id · 체크포인트 단계 slug ·
// 건수 줄 · 인계 종류 꼬리표는 카드 글에 그리지 않고(종류는 제목이 없을 때의 제목과 접근 이름에만), 목표 · 남은 일 · 막힌 일 · 질문은 접힌 `Details` 에 사람의 말로만 둔다.
// Take over 로 받은 재개 패키지(다른 에이전트가 읽는 원문 - 단계 slug · 시각이 실린다)는 클립보드로 복사하고 화면에는 접힌 `Resume pack` 에만 둔다(복사가 안 되면 펼쳐 둔다).
// 디자인 규칙: 최소 문구, 공용 Button(variant 색상 덮어쓰기 금지, 보조 버튼 테두리 없음, 파란색/아웃라인 버튼 금지, pill/badge 금지),
// Paseo 본보기(할 일 우선, 고정 레이아웃, 좁은 오류 ErrorNote).
import { useId, useMemo, useState } from 'react'
import { api } from '../../api.js'
import Avatar from '../../features/profile/Avatar.jsx'
import { errorText } from '../../lib/errorText.js'
import {
  UNKNOWN_ASSISTANT, cleanTaskTitle, copyPackText, proposalDetails, proposalFrom, proposalLabel, proposalTitle, proposalTo,
  proposalEffect, silenceDetails, silenceMetaLine, silenceWho, silentFor, staleTransfer,
} from '../../lib/handoffTakeover.js'
import { refreshHandoffTakeovers, useLiveRegistry } from '../../lib/liveData.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import AgentAvatar, { HarnessMark } from '../AgentAvatar.jsx'
import { Button } from '../ui/index.js'
import ErrorNote from './ErrorNote.jsx'
import SenderFace from './SenderFace.jsx'
import CountTitle from '../CountTitle.jsx'

const FACE = 24
const UNKNOWN = { kind: '', id: '', name: UNKNOWN_ASSISTANT, personal: null, agent: null }

/** 얼굴 하나 - 이 PC 주인은 사람 얼굴, 개인 에이전트는 보낸 이 얼굴, 로스터 에이전트는 제 얼굴, 팀은 팀 얼굴, 모르는 쪽은 중립 얼굴. 장식이다(이름은 옆의 글). */
function WhoFace({ who }) {
  if (who.kind === 'owner') return <Avatar profile={null} size={FACE} />
  if (who.personal || who.kind === 'personal_agent') return <SenderFace agent={who.personal} name={who.name} size={FACE} />
  if (who.kind === 'agent') return <AgentAvatar agent={who.agent} agentRef={who.id || null} size={FACE} />
  if (who.kind === 'team') return <SenderFace assignee={{ team_id: who.id }} size={FACE} />
  return <AgentAvatar agentRef={null} size={FACE} />
}

/** 얼굴 + 이름 한 덩이 - 긴 이름은 자른다 */
function Who({ who, testId }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5" data-testid={testId} data-who={who.kind || 'unknown'}>
      <WhoFace who={who} />
      <span className="truncate font-medium text-ink">{who.name}</span>
      {who.kind === 'agent' && <HarnessMark agent={who.agent} agentRef={who.id || null} />}
    </span>
  )
}

/** 접힌 `Details` - 사람 말 줄(`[{label, text}]`)만. 줄이 없으면 그리지 않는다 */
function Details({ rows, testId }) {
  if (!rows.length) return null
  return (
    <details className="text-xs" data-testid={testId}>
      <summary className="cursor-pointer select-none text-mut hover:text-ink">Details</summary>
      <dl className="mt-1.5 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 rounded-lg bg-panel2 px-3 py-2">
        {rows.map((row) => [
          <dt key={`${row.label}-t`} className="text-mut">{row.label}</dt>,
          <dd key={`${row.label}-d`} className="text-ink break-words">{row.text}</dd>,
        ])}
      </dl>
    </details>
  )
}

function SilenceTakeoverCard({ alert, lists }) {
  const [busy, setBusy] = useState('')
  const [pack, setPack] = useState(null)
  const [copied, setCopied] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const [err, setErr] = useState(null)

  const takeOver = async () => {
    if (busy) return
    setBusy('takeover')
    setErr(null)
    try {
      const res = await api.structuredHandoffs.pack({ ref: alert.ref })
      setPack(res)
      const text = copyPackText(res, alert.resume_summary)
      if (text && navigator?.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(text)
          setCopied(true)
        } catch {
          setCopied(false)
        }
      }
    } catch (e) {
      setErr(e)
    } finally {
      setBusy('')
    }
  }

  const dismiss = async () => {
    if (busy) return
    setBusy('dismiss')
    setErr(null)
    try {
      await api.structuredHandoffs.dismissSilence(alert.ref)
      setDismissed(true)
      refreshHandoffTakeovers(true)
    } catch (e) {
      setErr(e)
    } finally {
      setBusy('')
    }
  }

  const who = silenceWho(alert, lists) || UNKNOWN
  const displayTitle = cleanTaskTitle(alert.title)
  const packText = pack ? copyPackText(pack, alert.resume_summary) : ''
  const locked = Boolean(busy) || dismissed

  return (
    <article data-testid="silence-takeover-card" data-ref={alert.ref} aria-label={silenceMetaLine(alert, lists)}
      className="card card-raised p-4 text-sm space-y-3">
      <div className="flex items-center gap-2 min-w-0">
        <Who who={who} testId="silence-takeover-agent" />
        <span className="ml-auto shrink-0 text-xs text-dim" data-testid="silence-takeover-meta">{silentFor(alert)}</span>
      </div>
      <p className="text-ink break-words line-clamp-2" data-testid="silence-takeover-title" title={displayTitle}>{displayTitle}</p>
      {packText ? (
        // 재개 패키지는 다른 에이전트가 읽는 원문(단계 · 시각)이라 접힌 칸에 둔다 - 복사가 안 됐으면 손으로 복사하게 펼쳐 둔다
        <details className="text-xs" data-testid="silence-takeover-pack-details" open={!copied}>
          <summary className="cursor-pointer select-none text-mut hover:text-ink">Resume pack</summary>
          <pre data-testid="silence-takeover-pack" className="mt-1.5 max-h-40 overflow-auto rounded-lg bg-panel2 px-3 py-2 font-mono text-xs whitespace-pre-wrap break-words text-ink">
            {packText}
          </pre>
        </details>
      ) : <Details rows={silenceDetails(alert)} testId="silence-takeover-details" />}
      {dismissed ? (
        <p role="status" data-testid="silence-takeover-done" className="text-xs text-mut">Dismissed until new activity.</p>
      ) : (
        <div className="flex flex-wrap items-center gap-2" data-testid="silence-takeover-actions">
          <Button variant="primary" size="sm" data-testid="silence-takeover-resume" busy={busy === 'takeover'} disabled={locked} onClick={takeOver}>
            {copied ? 'Pack copied' : 'Take over'}
          </Button>
          <Button variant="secondary" size="sm" data-testid="silence-takeover-dismiss" busy={busy === 'dismiss'} disabled={locked} onClick={dismiss}>
            Dismiss
          </Button>
          {alert.ref && (
            <Button variant="ghost" size="sm" data-testid="silence-takeover-open" disabled={Boolean(busy)} onClick={() => openTaskDetail(alert.ref)}>
              Open in Tasks
            </Button>
          )}
        </div>
      )}
      <ErrorNote error={err ? errorText(err, { doing: 'prepare the handoff pack' }) : null} testId="silence-takeover-error" />
    </article>
  )
}

function StructuredHandoffCard({ handoff, lists }) {
  const effectId = useId()
  const [busy, setBusy] = useState('')
  const [done, setDone] = useState('')
  const [err, setErr] = useState(null)

  const decide = async (decision) => {
    if (busy || done || (decision === 'accept' && staleTransfer(handoff))) return
    setBusy(decision)
    setErr(null)
    try {
      const payload = { decision }
      if (decision === 'accept' && handoff.expected_manager_revision) {
        payload.base_manager_revision = handoff.expected_manager_revision
      }
      await api.structuredHandoffs.decide(handoff.handoff_id, payload)
      setDone(decision === 'accept' ? 'Accepted.' : 'Declined.')
      refreshHandoffTakeovers(true)
    } catch (e) {
      setErr(e)
      // 409 는 이미 처리됐거나 관리자가 바뀐 제안일 수 있다. 목록만 다시 읽는다.
      if (e.status === 409 || e.status === 404) await refreshHandoffTakeovers(true)
    } finally {
      setBusy('')
    }
  }

  const from = proposalFrom(handoff, lists) || UNKNOWN
  const to = proposalTo(handoff, lists)
  const title = proposalTitle(handoff)
  const effect = !done && proposalEffect(handoff, lists)
  const locked = Boolean(busy) || Boolean(done)

  return (
    <article data-testid="structured-handoff-card" data-handoff-id={handoff.handoff_id} data-type={handoff.handoff_type}
      aria-label={proposalLabel(handoff, lists)} className="card card-raised p-4 text-sm space-y-3">
      <div className="flex items-center gap-2 min-w-0" data-testid="structured-handoff-route">
        <Who who={from} testId="structured-handoff-from" />
        {to && (
          <>
            <span aria-hidden="true" className="shrink-0 text-dim">→</span>
            <span className="sr-only">to</span>
            <Who who={to} testId="structured-handoff-to" />
          </>
        )}
      </div>
      <div className="space-y-1">
        <p className="text-ink break-words line-clamp-2" data-testid="structured-handoff-title" title={title}>{title}</p>
        {effect && <p id={effectId} className="text-sm text-mut break-words" data-testid="structured-handoff-effect">{effect}</p>}
      </div>
      <Details rows={proposalDetails(handoff)} testId="structured-handoff-details" />
      {done ? (
        <p role="status" data-testid="structured-handoff-done" className="text-xs text-mut">{done}</p>
      ) : (
        <div className="flex flex-wrap items-center gap-2" data-testid="structured-handoff-actions">
          <Button variant="ghost" size="sm" data-testid="structured-handoff-accept" aria-describedby={effect ? effectId : undefined}
            busy={busy === 'accept'} disabled={locked || staleTransfer(handoff)} onClick={() => decide('accept')}>
            Accept
          </Button>
          <Button variant="ghost" size="sm" data-testid="structured-handoff-decline" busy={busy === 'decline'} disabled={locked} onClick={() => decide('decline')}>
            Decline
          </Button>
          {handoff.ref?.startsWith('task_') && (
            <Button variant="ghost" size="sm" data-testid="structured-handoff-open" disabled={Boolean(busy)} onClick={() => openTaskDetail(handoff.ref)}>
              Open in Tasks
            </Button>
          )}
        </div>
      )}
      <ErrorNote error={err ? errorText(err, { doing: 'update this handoff' }) : null} testId="structured-handoff-error" />
    </article>
  )
}

/** `agents` 는 Inbox 가 읽은 개인 에이전트 문서(`useLiveInbox().agents`) - 얼굴 · 이름을 고른다. 로스터는 공용 저장소에서 읽는다. */
export default function HandoffTakeoverCards({ alerts = [], proposals = [], agents = [], error = null }) {
  const { roster } = useLiveRegistry()
  const lists = useMemo(() => ({
    personalAgents: Array.isArray(agents) ? agents : [],
    roster: Array.isArray(roster) ? roster : [],
  }), [agents, roster])
  const openProposals = proposals.filter((p) => p?.status === 'proposed')
  const total = alerts.length + openProposals.length
  if (!total && !error) return null
  return (
    <section aria-label="Handoff takeover" data-testid="inbox-handoff-takeovers" className="space-y-2">
      <CountTitle count={total}>Handoff takeover</CountTitle>
      <ErrorNote error={error ? errorText(error, { doing: 'load handoff takeovers' }) : null} testId="handoff-takeovers-error" />
      <div className="space-y-3">
        {alerts.map((alert) => <SilenceTakeoverCard key={alert.alert_id || alert.ref} alert={alert} lists={lists} />)}
        {openProposals.map((handoff) => <StructuredHandoffCard key={handoff.handoff_id} handoff={handoff} lists={lists} />)}
      </div>
    </section>
  )
}

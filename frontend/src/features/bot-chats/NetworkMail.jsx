// Nabla network(D592)의 메일 표지 - 받는 대화의 대화록 그 시각 자리에 서는 가운데 작은 한 줄(D614 - `Message from <얼굴> Nablanous PM` · `2 messages from …`, 가는 선 없음). 누르면
// 본문이 펼쳐진다. 본문은 글자 그대로 그린다(마크다운 · HTML 해석 없음 - 다른 에이전트가 쓴 글이다). 펼친 패널의 끝 줄이 이 글이 동료의 말이지 주인의 말이 아니라고 말한다.
// 봇 대화 보기(./BotChat.jsx)가 쓴다. 판정 · 글은 lib/networkMail.js 가 짓는다. 주인의 대화를 network 에 열고 닫던 home 띠의 단추(`NetworkStripButton`)와 그 읽기는
// Nabla 의 Chat 화면과 함께 걷었다(D654).
// 봇 대화의 묶음은 펼친 패널에서 보낸 이와 그 대화의 운영 연결 사이 대화(두 방향, D628)를 연다 - `NetworkThreadDialog`.
import { useEffect, useId, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import Modal, { ModalHeader } from '../../components/Modal.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { formatChatTimestamp } from '../../lib/chatTimestamps.js'
import { fromLabel, peerNote, senderFace, stateWord, threadOpenLabel, threadTitle, threadView } from '../../lib/networkMail.js'

// 사람이 펼친 묶음(첫 메일의 id) - 차례가 서면 묶음이 대화록의 다른 자리로 옮겨 가 다시 그려지는데, 그때 접히지 않게 이 탭이 열려 있는 동안 기억한다
const OPENED = new Set()

/** 묶음 하나 - `group` 은 `placeMail` 의 묶음, `agentName` 은 그 대화의 에이전트 이름(상태 낱말 · 끝 줄에 쓴다).
 *  `onOpenThread` 가 있으면(봇 대화 - `threadAvailable`) 펼친 패널에 두 에이전트 사이 대화를 여는 단추가 선다 */
export function NetworkDivider({ group, agentName = '', now, onOpenThread }) {
  const [open, setOpen] = useState(() => OPENED.has(group.key))
  const toggle = () => {
    const next = !open
    if (next) OPENED.add(group.key)
    else OPENED.delete(group.key)
    setOpen(next)
  }
  const panelId = useId()
  const face = senderFace(group)
  const at = now ?? Date.now()
  const when = formatChatTimestamp(group.at, at)
  return (
    <div className="space-y-2" data-testid="network-divider" data-from={group.from} data-count={group.items.length}>
      {when && <time className="block text-center text-xs text-dim" dateTime={group.at} data-testid="network-divider-time">{when}</time>}
      <div className="flex justify-center">
        <button type="button" aria-expanded={open} aria-controls={panelId} onClick={toggle}
          title={open ? 'Hide these messages' : 'Show these messages'} data-testid="network-divider-toggle"
          className="btn-ghost btn-sm max-w-full">
          <span className="shrink-0" data-testid="network-divider-count">{fromLabel(group.items.length)}</span>
          <span aria-hidden="true" data-testid="network-sender-face"
            className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-line text-[9px] font-semibold leading-none text-ink">{face.initial}</span>
          <span className="truncate font-medium text-mut" data-testid="network-sender-name">{face.name}</span>
        </button>
      </div>
      {open && (
        <ol id={panelId} aria-label={`Messages from ${face.name}`} data-testid="network-messages"
          className="mx-auto max-w-xl space-y-3 rounded-lg border border-line bg-panel2 px-4 py-3">
          {group.items.map((m) => (
            <li key={m.id} className="space-y-1" data-testid="network-message" data-state={m.state}>
              <div className="flex min-w-0 items-baseline gap-2 text-xs">
                <span className="truncate font-medium text-ink">{m.name}</span>
                {m.at && <time className="shrink-0 text-dim" dateTime={m.at}>{formatChatTimestamp(m.at, at)}</time>}
                <span className="ml-auto shrink-0 text-dim" data-testid="network-message-state">{stateWord(m.state, agentName)}</span>
              </div>
              <p className="whitespace-pre-wrap break-words text-sm text-ink">{m.text}</p>
              {m.stripped > 0 && <p className="text-xs text-dim" data-testid="network-message-stripped">Hidden characters removed</p>}
            </li>
          ))}
          <li className="text-xs text-dim" data-testid="network-note">{peerNote(agentName)}</li>
          {onOpenThread && (
            <li>
              <button type="button" onClick={onOpenThread} data-testid="network-thread-open" className="link-btn text-xs">
                {threadOpenLabel(group)}
              </button>
            </li>
          )}
        </ol>
      )}
    </div>
  )
}

/** 두 에이전트 사이 대화(D628) - 열 때 한 번 읽는다(창 안의 Refresh 로 다시). 본문은 글자 그대로다. 메일마다 보낸 이 · 시각 · 어디로(대화 · 메일함) · 상태 */
export function NetworkThreadDialog({ sid, withAddress, onClose, now }) {
  const [state, setState] = useState({ status: 'loading', view: null, error: '' })
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let live = true
    setState((s) => ({ ...s, status: 'loading', error: '' }))
    api.chatNetworkThread(sid, withAddress)
      .then((answer) => { if (live) setState({ status: 'ready', view: threadView(answer), error: '' }) })
      .catch((e) => { if (live) setState({ status: 'error', view: null, error: (e && e.message) || 'request failed' }) })
    return () => { live = false }
  }, [sid, withAddress, tick])
  const view = state.view
  const at = now ?? Date.now()
  return (
    <Modal onClose={onClose} label="Conversation between two agents" boxTestId="network-thread" size="md" padded
      className="max-h-[85vh] flex flex-col overflow-hidden">
      <ModalHeader title={view ? threadTitle(view) : 'Conversation'} onClose={onClose} />
      <div className="min-h-0 flex-1 overflow-y-auto">
        {state.status === 'loading' && !view && <div className="py-6 text-center text-sm text-dim"><ActivityIndicator label="Loading conversation" live /></div>}
        {state.status === 'error' && (
          <ErrorState className="py-4" title="Couldn't load this conversation" detail={state.error} onRetry={() => setTick((n) => n + 1)} />
        )}
        {view && view.messages.length === 0 && <p className="py-4 text-sm text-dim" data-testid="network-thread-empty">These two agents have not messaged each other yet.</p>}
        {view && view.messages.length > 0 && (
          <ol aria-label="Messages between the two agents" className="space-y-3" data-testid="network-thread-messages">
            {view.older > 0 && <li className="text-xs text-dim" data-testid="network-thread-older">{view.older} older {view.older === 1 ? 'message is' : 'messages are'} not shown.</li>}
            {view.messages.map((m) => (
              <li key={m.id} className="space-y-1 rounded-lg border border-line bg-panel2 px-3 py-2" data-testid="network-thread-message" data-from={m.from} data-to={m.to}>
                <div className="flex min-w-0 items-baseline gap-2 text-xs">
                  <span className="truncate font-medium text-ink" data-testid="network-thread-sender">{m.name}</span>
                  <span className="truncate text-dim" data-testid="network-thread-where">{m.where}</span>
                  {m.at && <time className="shrink-0 text-dim" dateTime={m.at}>{formatChatTimestamp(m.at, at)}</time>}
                  <span className="ml-auto shrink-0 text-dim" data-testid="network-thread-state">{m.state}</span>
                </div>
                <p className="whitespace-pre-wrap break-words text-sm text-ink">{m.text}</p>
                {m.stripped > 0 && <p className="text-xs text-dim">Hidden characters removed</p>}
              </li>
            ))}
          </ol>
        )}
      </div>
      <div className="mt-3 flex items-center gap-2 text-xs text-dim">
        <span className="min-w-0 flex-1">Every message these two agents sent each other on Nabla network, oldest first.</span>
        <button type="button" onClick={() => setTick((n) => n + 1)} className="btn-secondary btn-sm shrink-0" data-testid="network-thread-refresh">Refresh</button>
      </div>
    </Modal>
  )
}

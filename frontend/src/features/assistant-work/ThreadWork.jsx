// Chat 과 Inbox, 조직에서 같은 글과 같은 전달 단추를 쓴다(D925).
import { useState } from 'react'
import { IconChevronDown, IconChevronRight, IconCopy } from '../../components/icons.jsx'
import { Button, ErrorState } from '../../components/ui/index.js'
import { isSafeAppLink, isSafeOpenLink, MCP_QUICK_APPS } from '../../components/mcp/mcpApps.js'
import { api } from '../../api.js'
import { refreshAssistantWork, useAssistantWork } from '../../lib/liveData.js'
import { canWithdraw, needsPaste, workFact, workGroups } from '../../lib/assistantWork.js'
import { AssistantPicture } from '../agent-hub/PersonalLogo.jsx'

// 앱에 넘길 글은 준비된 그대로다. 웹 주소에는 글을 싣지 않는다.
const sites = new Map([
  ['grok-bot', 'https://grok.com/'], ['chatgpt', 'https://chatgpt.com/'], ['dot', 'https://chatgpt.com/'],
  ['muse', 'https://muse.ai/'], ['claude-duet', 'https://claude.ai/'], ['claude', 'https://claude.ai/'],
  ['gemini', 'https://gemini.google.com/'], ['spark', 'https://gemini.google.com/'],
  ['claude-scheduled', 'https://claude.ai/'], ['cursor', 'https://cursor.com/'],
])
function openLink(item) {
  const app = MCP_QUICK_APPS.find((one) => one.id === item.service)
  const link = app?.handoff.appLink?.(item.paste_text)
  return isSafeAppLink(link) ? link : sites.get(item.service)
}

export function WorkItem({ item, assistant, fact = true }) {
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const paste = item.state === 'waiting' && item.paste_text && (needsPaste(item) || item.forwarded_at)
  const link = paste && openLink(item)
  async function act(action) {
    if (busy) return
    setBusy(action)
    setError('')
    let copying = action === 'copy'
    try {
      if (action === 'copy') {
        await navigator.clipboard.writeText(item.paste_text)
        copying = false
        setCopied(true)
      }
      if (action === 'withdraw') await api.withdrawAssistantWork(item.id)
      else if (!item.forwarded_at) await api.forwardAssistantWork(item.id)
      await refreshAssistantWork()
    } catch (err) {
      setError(copying ? 'Couldn’t copy' : 'Couldn’t update this request')
      if (err.status) await refreshAssistantWork()
    } finally {
      setBusy('')
    }
  }
  return (
    <div className="min-w-0 space-y-1.5 text-xs [overflow-wrap:anywhere]" data-testid="assistant-work-item">
      {fact && <div className="text-dim">{workFact(item, assistant, Date.now())}</div>}
      <div className="whitespace-pre-wrap max-h-36 overflow-y-auto select-text">{paste ? item.paste_text : item.message}</div>
      {item.answer && <div className="whitespace-pre-wrap select-text text-mut">{item.answer}</div>}
      {canWithdraw(item) && (
        <div className="flex flex-wrap items-center gap-1">
          {paste && <>
            <Button size="sm" variant="primary" icon={IconCopy} disabled={Boolean(busy)} onClick={() => act('copy')}>{copied ? 'Copied' : 'Copy'}</Button>
            {link && <a className="btn-secondary btn-sm" href={link} target={isSafeOpenLink(link) ? '_blank' : undefined}
              rel="noopener noreferrer" aria-disabled={Boolean(busy)} onClick={(e) => { if (busy) e.preventDefault(); else void act('open') }}>Open</a>}
          </>}
          <Button size="sm" variant="ghost" disabled={Boolean(busy)} onClick={() => act('withdraw')}>Withdraw</Button>
        </div>
      )}
      {error && <ErrorState short title={error} />}
    </div>
  )
}

function Group({ items, assistant }) {
  const first = items[0]
  const [open, setExpanded] = useState(() => needsPaste(first))
  const Chevron = open ? IconChevronDown : IconChevronRight
  return (
    <div className="min-w-0 py-1">
      <button type="button" className="flex w-full items-center gap-2 rounded-lg px-1 py-1 text-left hover:bg-panel2"
        aria-expanded={open} onClick={() => setExpanded(!open)}>
        <AssistantPicture assistant={first} size={28} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium" title={first.name}>{first.name}</span>
          <span className="block text-xs text-mut">{workFact(first, assistant, Date.now())}</span>
          {!open && <span className="block truncate text-xs text-dim" title={first.message}>{first.message}</span>}
        </span>
        {items.length > 1 && <span className="text-xs text-dim">{items.length}</span>}
        <Chevron size={14} />
      </button>
      {open && <div className="space-y-3 px-1 py-1">
        {items.map((item, i) => <WorkItem key={item.id} item={item} assistant={assistant} fact={i > 0} />)}
      </div>}
    </div>
  )
}

export default function ThreadWork({ threadId, inline }) {
  const { items, assistants, error } = useAssistantWork(false)
  const groups = workGroups(inline ? items.filter(needsPaste) : items, threadId)
  if (!groups.length) return null
  return (
    <section aria-label={inline ? 'Assistants' : undefined} data-testid="thread-assistants"
      className={inline ? 'mx-auto w-full max-w-3xl max-h-[38dvh] overflow-y-auto px-3 pb-2' : 'min-w-0 px-1'}>
      {inline && <h3 className="text-xs font-medium text-mut">Assistants</h3>}
      {groups.map((rows) => <Group key={rows[0].id} items={rows} assistant={assistants.find((a) => a.address === rows[0].assistant)} />)}
      {error && <ErrorState short title="Couldn’t refresh assistants" detail={error} onRetry={refreshAssistantWork} />}
    </section>
  )
}

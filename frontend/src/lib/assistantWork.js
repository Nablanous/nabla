// 한 대화에서 같은 봇에 맡긴 일은 한 줄로 묶는다. 붙여 넣을 일이 끝난 일 밑에 묻히지 않게 한다.
import { formatCheckInterval } from './assistantChecks.js'
import { serviceName } from './inboxCopy.js'

export const needsPaste = (item) => item.state === 'waiting' && item.needs_paste === true && Boolean(item.paste_text)
export const canWithdraw = (item) => item.state === 'waiting' || item.state === 'read'

export function openAssistantThreads(items) {
  return [...new Set(items.filter(canWithdraw).map((item) => item.thread_id))]
}

export function workGroups(items, threadId) {
  const groups = new Map()
  for (const item of items) {
    if (item.thread_id !== threadId || item.state === 'withdrawn') continue
    if (!groups.has(item.assistant)) groups.set(item.assistant, [])
    groups.get(item.assistant).push(item)
  }
  const priority = (item) => needsPaste(item) ? 0 : canWithdraw(item) ? 1 : 2
  return [...groups.values()].map((rows) => rows.sort((a, b) => priority(a) - priority(b)))
}

export function workFact(item, assistant, now) {
  if (item.state === 'answered') return 'Answered'
  if (item.state === 'withdrawn') return 'Withdrawn'
  if (item.state === 'read') return 'Read'
  if (needsPaste(item)) return 'Paste in ' + (item.service === 'chatgpt' ? 'Dots' : serviceName(item.service) || item.name)
  const due = Date.parse(assistant?.next_check_at)
  if (due > now) return 'Takes it at ' + new Date(due).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  return item.forwarded_at ? 'Forwarded' : 'Waiting'
}

export function contactFact(assistant) {
  const interval = formatCheckInterval(assistant.checks_every_seconds)
  if (interval) return interval
  const last = Date.parse(assistant.last_contact_at)
  return Number.isFinite(last) ? 'Last here ' + new Date(last).toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) : ''
}

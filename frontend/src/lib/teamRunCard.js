// Team run card copy & sanitization — keeps step titles, failure reasons, and live
// status lines human-readable and free of technical jargon, exit codes, or raw IDs.
// Pure ESM (no React/DOM) so unit tests run directly in node.
import { humanizeId } from './format.js'
import { nodeIdName } from './nodeFamily.js'
import { writtenTitle } from './orchestration.js'

const MAX_DETAIL = 90

const REASON_MAP = {
  timeout: 'Timed out',
  parse_error: 'Invalid response',
  aborted_budget: 'Budget limit reached',
  verification_failed: "Checks didn't pass",
  rejected: 'Rejected',
}

// Redundant or internal state/control tokens that add no user-facing meaning beyond the status label.
const SILENT_REASONS = new Set([
  'usage_limited', 'interrupted', 'cancelled', 'canceled', 'stopped', 'branch',
  'awaiting_input', 'awaiting_approval', 'awaiting_permission',
  'ok', 'done', 'completed', 'failed', 'skipped', 'idle', 'queued', 'running', 'waiting',
])

// Status words that would merely echo the right-aligned step status.
const STATUS_ECHO = new Set([
  'not started', 'queued', 'working', 'running', 'needs review', 'needs you',
  'done', 'completed', 'failed', 'stopped', 'skipped', 'usage limit reached', 'ok',
])

const HARD = /[{}[\]`<\u0000-\u001f\u007f]|undefined|null|\bnan\b/i

const TECHNICAL = [
  /\b(?:exited with(?: code| status)?|exit(?:ed)?(?: with)?\s+(?:code|status)\s*-?\d+|return(?:ed)?\s+code\s*-?\d+|non-zero exit)\b/i,
  /\b(?:signal\s+\w+|sig(?:term|kill|int|segv|abrt|pipe))\b/i,
  /\b(?:claude|codex|kimi|grok|gemini|hermes|node|python|bash|sh|pwsh|powershell|cmd)(?:\.exe|\.cmd)?\s+(?:exited|failed|returned|crashed)\b/i,
  /\b(?:run|task|node|sess|thread|ws|org|ask|req)_[a-z0-9_-]+\b/i,
  /\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b/,
  /\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/,
  /\b[a-z]+[A-Z]\w*/,
  /\b[a-z][a-z0-9]*\.[a-z_][\w.]*/,
  /\b[A-Za-z]+(?:Error|Exception)\b/,
  /\b(?:traceback|exception|stack ?trace|errno|econnrefused|enoent|etimedout|epipe)\b/i,
  /:\d+:\d+|\bline \d+\b|\bat\s+[\w$.]+\s*\(/i,
  /\bHTTP\s*\d{3}\b|\bstatus(?: code)?:?\s*\d{3}\b/i,
  /\b[DS]\d{1,4}\b|#\d+/,
  /\bE[A-Z]{4,}\b/,
  /\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[a-z][\w-]*:\d{2,5}\b/i,
  /\b(?:harness|headless|roster|argv|ACP|pty|stderr|stdout|subprocess)\b/i,
  /!|\p{Extended_Pictographic}/u,
]

const squash = (s) => String(s ?? '').replace(/\s+/g, ' ').trim()
const clip = (s, n = MAX_DETAIL) => (s.length > n ? `${s.slice(0, n - 1).trimEnd()}…` : s)
const hasPath = (s) => /[\\/]/.test(s.replace(/\d+\/\d+/g, ''))

// True when `text` reads like a short, plain human sentence/phrase rather than raw logs, IDs, or CLI errors.
function isPlainText(text) {
  const s = squash(text)
  if (!s || s.length > 160) return false
  if (!/[A-Za-z]{2}/.test(s) || !/\S\s\S/.test(s)) return false
  if (STATUS_ECHO.has(s.toLowerCase())) return false
  if (HARD.test(s) || hasPath(s)) return false
  if (TECHNICAL.some((re) => re.test(s))) return false
  return true
}

function cleanLine(text) {
  const s = squash(text)
  return isPlainText(s) ? clip(s) : ''
}

// Human-readable title for a team step row or input reference.
// Never shows raw snake_case IDs (`draft_plan`) or spawned suffixes (`Research · block.worker#0`).
// `agent` is the roster doc of the node: an ID made from its name reads as that name (`Qwen3 0.6B`).
export function stepTitle(node, baseNode = null, agent = null) {
  const id = String(node?.id || '')
  const hashIdx = id.indexOf('#')
  const rawTitle = squash(writtenTitle(node) || '')
  const baseTitle = squash(writtenTitle(baseNode) || '')

  if (hashIdx !== -1) {
    const baseId = id.slice(0, hashIdx)
    const suffix = id.slice(hashIdx + 1)
    const cleanBase = baseTitle
      || (rawTitle && !rawTitle.includes('#') && !rawTitle.includes(id) ? rawTitle : '')
      || nodeIdName(baseId, agent)
    if (/^\d+$/.test(suffix)) return `${cleanBase} ${Number(suffix) + 1}`
    return suffix ? `${cleanBase} ${humanizeId(suffix)}` : cleanBase
  }

  if (rawTitle && rawTitle !== id) return rawTitle
  if (rawTitle && !/[_#.]/.test(rawTitle) && !/^[a-z0-9-]+$/.test(rawTitle)) return rawTitle
  return nodeIdName(id, agent) || 'Step'
}

// Converts a runner/node reason into plain user-facing text, or '' if technical/redundant.
export function plainRunReason(reason, state = '') {
  const s = squash(reason)
  if (!s) return ''
  const key = s.toLowerCase()
  if (SILENT_REASONS.has(key)) return ''
  if (REASON_MAP[key]) return REASON_MAP[key]
  if (state && key === String(state).toLowerCase()) return ''
  return cleanLine(s)
}

// Cleans live or recorded `info.tail` for display as an optional one-line step summary.
// Strips internal tool/write prefixes and drops technical lines, exit codes, paths, and raw JSON.
export function plainOutputLine(tail) {
  let s = squash(tail)
  if (!s) return ''
  if (s.startsWith('⚙') || s.startsWith('✎') || s === '… thinking') return ''
  if (s.startsWith('↳')) s = squash(s.slice(1))
  if (!s) return ''
  return cleanLine(s)
}

// Optional secondary line for a step row in BuildProgress.
// Returns '' whenever nothing genuinely meaningful needs to be shown so rows stay minimal.
export function stepDetail(info, { effState = info?.state || 'idle', live = false } = {}) {
  if (!info) return ''
  if (info.handoffNeeded) return 'Needs follow-up'
  if (effState === 'waiting') return cleanLine(info.prompt)
  if (effState === 'running') {
    if (live && info.awaitingOutput) return 'Waiting for first output'
    return plainOutputLine(info.tail)
  }
  if (effState === 'failed') return plainRunReason(info.reason, effState) || plainOutputLine(info.tail)
  if (effState === 'done') return plainOutputLine(info.tail)
  if (effState === 'stopped') return plainRunReason(info.reason, effState)
  return ''
}

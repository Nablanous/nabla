// 팀 루틴(D704)의 경로 범위(`allowed_paths`) · 후속 수정 한도(`max_followups`) · 열린 PR 목록 판정.
// import 가 없는 순수 모듈이라 화면과 node 시험이 같은 규칙을 그대로 쓴다.

export const MAX_ALLOWED_PATHS = 32
export const ALLOWED_PATH_MAX_LEN = 200
export const DEFAULT_MAX_FOLLOWUPS = 2
export const MAX_FOLLOWUPS_LIMIT = 5
export const MAX_VISIBLE_OPEN_PRS = 5

const ALLOWED_PATH_RE = /^[A-Za-z0-9._@+\-/*?]+$/
const HTTP_URL_RE = /^https?:\/\//i

const CHECKS_LABELS = {
  passing: 'Checks passing',
  failing: 'Checks failing',
  pending: 'Checks pending',
}

/** 저장된 `guards.allowed_paths` 배열을 편집기 여러 줄 입력 문자열로 바꾼다. */
export function formatAllowedPaths(paths) {
  return Array.isArray(paths) ? paths.filter((item) => typeof item === 'string').join('\n') : ''
}

/** 편집기의 여러 줄 경로 입력을 정규화(trim · 빈 줄 제거 · 중복 제거 · 순서 유지)하고 저장 전 검사한다. */
export function parseAllowedPaths(raw) {
  const text = typeof raw === 'string' ? raw : Array.isArray(raw) ? raw.map((item) => (typeof item === 'string' ? item : '')).join('\n') : ''
  const patterns = []
  const seen = new Set()
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim()
    if (!trimmed || seen.has(trimmed)) continue
    seen.add(trimmed)
    patterns.push(trimmed)
  }
  if (patterns.length > MAX_ALLOWED_PATHS) {
    throw new Error('Use at most 32 allowed path patterns.')
  }
  for (const pattern of patterns) {
    if (pattern.length > ALLOWED_PATH_MAX_LEN) {
      throw new Error('Each allowed path pattern must be 200 characters or fewer.')
    }
    if (!ALLOWED_PATH_RE.test(pattern)) {
      throw new Error('Allowed path patterns can only use letters, digits, and ._@+-/*?.')
    }
    const parts = pattern.split('/')
    if (pattern.startsWith('/') || parts.some((part) => part === '' || part === '.' || part === '..')) {
      throw new Error('Allowed path patterns must be relative without empty, . or .. segments.')
    }
    if (parts.some((part) => part.includes('**') && part !== '**')) {
      throw new Error('Use ** only as a whole path segment in allowed paths.')
    }
  }
  return patterns
}

/** `guards.max_followups` 값을 0~5 정수로 자르고 비었거나 숫자가 아니면 기본값(2)을 돌려준다. */
export function clampMaxFollowups(value) {
  if (value === null || value === undefined || typeof value === 'boolean') return DEFAULT_MAX_FOLLOWUPS
  // 공백만 있는 글은 빈 칸이다. `Number('  ')` 는 0 이라 그대로 두면 후속 수정이 꺼진다
  if (typeof value === 'string' && value.trim() === '') return DEFAULT_MAX_FOLLOWUPS
  const num = Number(value)
  if (!Number.isFinite(num)) return DEFAULT_MAX_FOLLOWUPS
  return Math.max(0, Math.min(MAX_FOLLOWUPS_LIMIT, Math.trunc(num)))
}

/**
 * 쓰기 모드(`maintain` · `build`)에서만 경로 범위와 후속 수정 한도를 보낸다. `research` 는 두 칸을 아예 보내지 않는다 -
 * 입력이 숨은 채로 기본값을 보내면 사용자가 보지도 않은 경계가 "제한 없음" 으로 풀린다. 서버는 빠진 칸을 저장본 그대로 둔다.
 */
export function teamWriteGuards(mode, allowedPaths, maxFollowups) {
  if (mode !== 'maintain' && mode !== 'build') return {}
  return {
    allowed_paths: parseAllowedPaths(allowedPaths),
    max_followups: clampMaxFollowups(maxFollowups),
  }
}

/** 가드레일 요약 줄에 덧붙일 경로 범위 문장. 제한이 없으면 빈 문자열이다. */
export function scopeSummary(allowedPaths) {
  const count = Array.isArray(allowedPaths) ? allowedPaths.filter((item) => typeof item === 'string' && item.trim()).length : 0
  if (count === 0) return ''
  return count === 1 ? 'Scoped to 1 path' : `Scoped to ${count} paths`
}

function prTimestamp(item) {
  const raw = typeof item?.updated_at === 'string' ? item.updated_at : typeof item?.created_at === 'string' ? item.created_at : ''
  if (!raw) return NaN
  return Date.parse(raw)
}

function prLinkLabel(url, branch) {
  const match = /\/pull\/(\d+)(?:[/?#]|$)/.exec(url)
  if (match) return `PR #${match[1]}`
  return branch || 'Open pull request'
}

/** `status.open_prs` 에서 열린(`status` 가 `open` 이거나 생략) 항목을 최신 먼저 최대 5개 뽑아 표시용 줄로 바꾼다. */
export function openPrRows(openPrs, limit = MAX_VISIBLE_OPEN_PRS) {
  if (!Array.isArray(openPrs) || openPrs.length === 0) return []
  const open = []
  for (let idx = 0; idx < openPrs.length; idx += 1) {
    const item = openPrs[idx]
    if (!item || typeof item !== 'object') continue
    if (item.status && item.status !== 'open') continue
    open.push({ item, idx, ts: prTimestamp(item) })
  }
  // 시각이 있는 항목이 없는 항목보다 앞이고, 같은 무리 안에서는 최신(없으면 뒤에 적힌 것)이 앞이다. 섞어 견주면 순서가 추이적이지 않다
  open.sort((a, b) => {
    const dated = Number(Number.isFinite(b.ts)) - Number(Number.isFinite(a.ts))
    if (dated) return dated
    if (Number.isFinite(a.ts) && a.ts !== b.ts) return b.ts - a.ts
    return b.idx - a.idx
  })
  return open.slice(0, limit).map(({ item }) => {
    const branch = typeof item.branch === 'string' ? item.branch.trim() : ''
    const rawUrl = typeof item.pr_url === 'string' ? item.pr_url.trim() : ''
    const url = HTTP_URL_RE.test(rawUrl) ? rawUrl : ''
    const checks = typeof item.checks === 'string' ? item.checks : ''
    const checksLabel = Object.prototype.hasOwnProperty.call(CHECKS_LABELS, checks) ? CHECKS_LABELS[checks] : ''
    const failing = Array.isArray(item.failing)
      ? item.failing.filter((name) => typeof name === 'string' && name.trim()).map((name) => name.trim())
      : []
    return {
      branch,
      url,
      label: url ? prLinkLabel(url, branch) : '',
      // 올렸지만 PR 이 아직 없는 가지만 "PR 대기" 다. 원격 게시를 청하지 않은 로컬 가지(옛 항목 포함)는 PR 을 기다리지 않는다
      prPending: !url && item.pushed === true,
      checks,
      checksLabel,
      failingTitle: checks === 'failing' ? failing.join(', ') : '',
      changesRequested: item.review === 'changes_requested',
      headMoved: item.head_moved === true,
    }
  })
}

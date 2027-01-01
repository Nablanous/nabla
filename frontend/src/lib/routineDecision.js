// D921. 본문 값은 남기지 않고, 서버가 글 하나를 꺼낼 수 있는 자리만 고른다.
export function bodyFields(request) {
  if (!request?.body) return []
  const paths = ['body']
  const visit = (value, path, depth) => {
    if (paths.length >= 200 || depth > 16) return
    if (depth > 0 && typeof value === 'string') paths.push(path)
    else if (value && typeof value === 'object') {
      for (const [key, child] of Object.entries(value)) {
        if (key && !/[.{}\x00-\x1f]/.test(key) && !key.endsWith('[]')) visit(child, path + '.' + key, depth + 1)
      }
    }
  }
  try {
    const form = request.headers?.['content-type']?.toLowerCase().includes('application/x-www-form-urlencoded')
    visit(form ? Object.fromEntries(new URLSearchParams(request.body)) : JSON.parse(request.body), 'body', 0)
  } catch { /* 일반 글은 본문 전체를 고를 수 있다. */ }
  return paths
}

export const canDecide = (tool) => tool?.operation === 'decision' && tool.version && tool.destination
  && ['predicate', 'choice'].includes(tool.decision?.type)

export function conditionProblem(condition, schedule, events) {
  if (!condition) return ''
  if (events || schedule === 'on_event') return 'Remove event triggers or the decision'
  if (condition.path != null) {
    if (schedule !== 'webhook') return 'Remove the webhook decision'
    if (!/^body(?:\.[^{}.\x00-\x1f]+)*$/.test(condition.path)) return 'Choose a body field'
  }
  return condition.equals === '' ? 'Choose an answer' : ''
}

const failures = {
  key_required: 'API key required',
  decision_limit_required: 'Daily limit required',
  decision_daily_limit_reached: 'Daily limit reached',
  daily_cap_reached: 'Spend limit reached',
  timeout: 'Request timed out',
  decision_interrupted: 'Decision interrupted',
  decision_unavailable: 'Tool unavailable',
  invalid_input: 'Invalid input',
  denied: 'Access denied',
  decision_denied: 'Access denied',
  cost_bound_unavailable: 'Cost unavailable',
  provider_error: 'Provider error',
  refusal: 'Provider declined',
  cost_bound_exceeded: 'Cost limit exceeded',
}

export function decisionResult(definition, canReview) {
  if (!definition?.condition) return null
  const { decision, completion } = definition.status || {}
  const state = decision || (completion?.reason === 'decision_denied' ? { status: 'failed', reason: completion.reason } : null)
  switch (state?.status) {
    case 'yes': return { label: state.human ? 'Run approved' : 'Yes', tone: 'ok' }
    case 'no': return { label: state.human ? 'Skipped by you' : 'No · Skipped', tone: 'mut' }
    case 'waiting': return { label: canReview ? 'Unsure · Inbox' : 'Unsure', tone: 'warn', onHost: !canReview }
    case 'evaluating': return { label: 'Deciding…', tone: 'live' }
    case 'failed': return {
      label: Object.hasOwn(failures, state.reason) ? failures[state.reason] : 'Decision failed',
      settings: ['key_required', 'decision_limit_required', 'decision_daily_limit_reached'].includes(state.reason),
      tone: 'err',
    }
    default: return null
  }
}

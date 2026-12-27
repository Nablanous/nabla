// Pure state helpers for Account Dependency Inspector & Rebinding.
// Never selects or applies a replacement account the person didn't name.
import { effortName } from '../../lib/chatStatus.js'
import { friendlyModelLabel } from '../../lib/format.js'

export const UNBOUND = '__unbound__'
export const SKIP = '__skip__'

export const DEPENDENCY_GROUPS = Object.freeze([
  { key: 'studio_agents', label: 'Agents' },
  { key: 'teams', label: 'Teams' },
  { key: 'routines', label: 'Routines' },
  { key: 'chat_defaults', label: 'Chat defaults' },
])

export function normalizeReport(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return {
      account: null,
      dependencies: [],
      indirectDependencies: [],
      replacementAccounts: [],
      total: 0,
      indirectTotal: 0,
      counts: { studio_agents: 0, teams: 0, routines: 0, chat_defaults: 0 },
    }
  }
  const dependencies = Array.isArray(raw.dependencies) ? raw.dependencies : []
  const indirectDependencies = Array.isArray(raw.indirect_dependencies) ? raw.indirect_dependencies : []
  const replacementAccounts = Array.isArray(raw.replacement_accounts) ? raw.replacement_accounts : []
  const counts = {
    studio_agents: 0,
    teams: 0,
    routines: 0,
    chat_defaults: 0,
    ...(raw.counts && typeof raw.counts === 'object' ? raw.counts : {}),
  }
  return {
    account: raw.account && typeof raw.account === 'object' ? raw.account : null,
    dependencies,
    indirectDependencies,
    replacementAccounts,
    total: typeof raw.total === 'number' ? raw.total : dependencies.length,
    indirectTotal: typeof raw.indirect_total === 'number' ? raw.indirect_total : indirectDependencies.length,
    counts,
  }
}

export function groupDependencies(dependencies) {
  const byGroup = new Map()
  for (const item of dependencies) {
    const key = item.group || 'studio_agents'
    if (!byGroup.has(key)) byGroup.set(key, [])
    byGroup.get(key).push(item)
  }
  return DEPENDENCY_GROUPS
    .filter((group) => (byGroup.get(group.key)?.length || 0) > 0)
    .map((group) => ({ ...group, items: byGroup.get(group.key) }))
}

// Every item starts explicitly undecided so Nabla never switches accounts by default. Items start on `targetId` only when the person already named that account
// (Move to Grok Build), and items that don't fit it stay undecided.
export function initialChoices(dependencies = [], targetId = null) {
  return targetId ? applyChoiceToAll(dependencies, {}, targetId) : {}
}

export function compatibleCountFor(dependencies, accountId) {
  if (!accountId) return 0
  return dependencies.filter((item) => Array.isArray(item.compatible_account_ids) && item.compatible_account_ids.includes(accountId)).length
}

export function applyChoiceToAll(dependencies, currentChoices, choice) {
  if (!choice) return currentChoices
  const next = { ...currentChoices }
  if (choice === UNBOUND) {
    for (const item of dependencies) {
      if (item.can_unbind) next[item.ref_id] = UNBOUND
    }
    return next
  }
  if (choice === SKIP) {
    for (const item of dependencies) {
      next[item.ref_id] = item.can_unbind ? UNBOUND : SKIP
    }
    return next
  }
  for (const item of dependencies) {
    if (Array.isArray(item.compatible_account_ids) && item.compatible_account_ids.includes(choice)) {
      next[item.ref_id] = choice
    }
  }
  return next
}

export function summarizeChoices(dependencies, choices) {
  let rebindCount = 0
  let unboundCount = 0
  let skipCount = 0
  let undecidedCount = 0
  for (const item of dependencies) {
    const value = choices[item.ref_id] || ''
    if (!value) undecidedCount += 1
    else if (value === SKIP) skipCount += 1
    else if (value === UNBOUND) unboundCount += 1
    else rebindCount += 1
  }
  const actionCount = rebindCount + unboundCount
  return {
    rebindCount,
    unboundCount,
    skipCount,
    actionCount,
    decidedCount: actionCount + skipCount,
    undecidedCount,
  }
}

// The model an agent would run after a move to an account of another company, as the report names it.
export function movedModel(item, accountId) {
  const move = item.moves?.[accountId]
  if (!move?.model) return ''
  return [move.label || friendlyModelLabel(null, move.model), move.effort && effortName(move.effort)].filter(Boolean).join(' · ')
}

export function buildDecisions(dependencies, choices) {
  const decisions = []
  for (const item of dependencies) {
    const value = choices[item.ref_id] || ''
    if (!value || value === SKIP) continue
    const expected = {
      expected_account_id: item.current_account_id ?? null,
      ...(item.status ? { expected_status: item.status } : {}),
    }
    if (value === UNBOUND) {
      if (!item.can_unbind) continue
      decisions.push({ ref_id: item.ref_id, action: 'leave_unbound', ...expected })
    } else {
      const { model, effort } = item.moves?.[value] || {}
      decisions.push({ ref_id: item.ref_id, action: 'rebind', target_account_id: value, ...(model ? { model, ...(effort ? { effort } : {}) } : {}), ...expected })
    }
  }
  return decisions
}

export function collectSkippedRefs(dependencies, choices) {
  return dependencies
    .filter((item) => choices[item.ref_id] === SKIP)
    .map((item) => item.ref_id)
}

export function orphanNoticeTitle(counts, total, scope = 'all') {
  if (scope === 'routines') {
    const n = counts?.routines || 0
    return n === 1 ? '1 routine needs an account' : `${n} routines need an account`
  }
  return total === 1 ? '1 item needs an account' : `${total} items need an account`
}

// Account Dependency Inspector & Rebinding dialog (prop-2026-12-08-3).
// Modes:
//   - 'remove': inspect dependencies before removing an account, rebind or leave unbound/skip, then remove
//   - 'replace': inspect dependencies of an account and move chosen items to another account
//   - 'move': the same for one `target` the person already picked ("Move to Grok Build", D862); every item that fits starts on it and nothing moves until Move is pressed
//   - 'orphans': discover and rebind items already orphaned by an earlier account removal
//
// Design rules: shared Button/Modal/Notice/ErrorState/EmptyState only, borderless buttons,
// no badges or pills, no technical text, minimal copy, never picks a replacement account the person didn't name.
import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { refreshAgentRoutines, refreshRegistry, refreshTeams } from '../../lib/liveData.js'
import { Button, EmptyState, ErrorState, Modal, ModalActions, ModalHeader, Notice } from '../../components/ui/index.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import {
  SKIP,
  UNBOUND,
  applyChoiceToAll,
  buildDecisions,
  collectSkippedRefs,
  compatibleCountFor,
  groupDependencies,
  initialChoices,
  movedModel,
  normalizeReport,
  summarizeChoices,
} from './accountDependencyModel.js'
import { refreshEngineAgents } from '../engine-chat/engineStatus.js'
import { refreshAccountOrphans } from './useAccountOrphans.js'

export default function AccountDependencyDialog({
  mode = 'remove',
  accountId = null,
  accountName = 'this account',
  target = null,
  onClose,
  onConfirmRemove = null,
  onCompleted = null,
  emptyBoxTestId = 'ask-box',
  confirmButtonTestId = 'account-dependency-confirm',
  portal = true,
}) {
  const [report, setReport] = useState(null)
  const [loading, setLoading] = useState(true)
  const [loadErr, setLoadErr] = useState('')
  const [choices, setChoices] = useState(() => initialChoices())
  const [bulkChoice, setBulkChoice] = useState('')
  const [saving, setSaving] = useState(false)
  const [submitErr, setSubmitErr] = useState('')

  const load = useCallback(async ({ preserveError = '' } = {}) => {
    setLoading(true)
    setLoadErr('')
    setSubmitErr(preserveError)
    try {
      const raw = mode === 'orphans'
        ? await api.orphanedAccountDependencies()
        : await api.accountDependencies(accountId)
      const normalized = normalizeReport(raw)
      setReport(normalized)
      setChoices(initialChoices(normalized.dependencies, target?.id))
      setBulkChoice('')
    } catch (err) {
      setLoadErr(errorText(err, { doing: 'check account dependencies' }).line)
    } finally {
      setLoading(false)
    }
  }, [accountId, mode, target?.id])

  useEffect(() => {
    load()
  }, [load])

  const dependencies = report?.dependencies || []
  const indirectDependencies = report?.indirectDependencies || []
  const replacements = report?.replacementAccounts || []
  const replacementById = useMemo(
    () => new Map(replacements.map((acct) => [acct.id, acct])),
    [replacements],
  )
  const groups = useMemo(() => groupDependencies(dependencies), [dependencies])
  const summary = useMemo(() => summarizeChoices(dependencies, choices), [dependencies, choices])

  const bulkOptions = useMemo(() => {
    const out = []
    const unbindableCount = dependencies.filter((item) => item.can_unbind).length
    const nonUnbindableCount = dependencies.length - unbindableCount

    if (mode === 'remove') {
      if (unbindableCount > 0 && nonUnbindableCount === 0) {
        out.push({ value: UNBOUND, label: 'Leave all unbound' })
      } else if (unbindableCount > 0 && nonUnbindableCount > 0) {
        out.push({ value: UNBOUND, label: 'Leave unbound where supported' })
        out.push({ value: SKIP, label: 'Leave unbound or skip all' })
      } else if (nonUnbindableCount > 0) {
        out.push({ value: SKIP, label: 'Skip all for now' })
      }
    } else if (unbindableCount > 0) {
      out.push({
        value: UNBOUND,
        label: nonUnbindableCount === 0 ? 'Leave all unbound' : 'Leave unbound where supported',
      })
    }

    for (const acct of replacements) {
      const count = compatibleCountFor(dependencies, acct.id)
      if (count === 0) continue
      const suffix = count < dependencies.length ? ` (${count} of ${dependencies.length})` : ''
      out.push({ value: acct.id, label: `${acct.name}${suffix}` })
    }
    return out
  }, [dependencies, mode, replacements])

  const refreshAll = async () => {
    await Promise.allSettled([
      refreshRegistry(true),
      refreshTeams(true),
      refreshAgentRoutines(true),
      refreshEngineAgents(),
      refreshAccountOrphans(true),
    ])
  }

  const handleApplyBulk = () => {
    if (!bulkChoice) return
    setChoices((cur) => applyChoiceToAll(dependencies, cur, bulkChoice))
    setSubmitErr('')
  }

  const handleItemChange = (refId, value) => {
    setChoices((cur) => ({ ...cur, [refId]: value }))
    setSubmitErr('')
  }

  const handleRemoveOnly = async () => {
    if (saving || !onConfirmRemove) return
    setSaving(true)
    setSubmitErr('')
    try {
      await onConfirmRemove({ checkDependents: true, skipRefs: [] })
      await refreshAccountOrphans(true)
      onCompleted?.({ rebound: 0, leftUnbound: 0, removed: true })
      onClose()
    } catch (err) {
      const msg = errorText(err, { doing: `remove ${accountName}` }).line
      if (err?.status === 409) {
        await load({ preserveError: msg })
      } else {
        setSubmitErr(msg)
      }
    } finally {
      setSaving(false)
    }
  }

  const handleRebindAndRemove = async () => {
    if (saving || summary.undecidedCount > 0 || !onConfirmRemove) return
    setSaving(true)
    setSubmitErr('')
    try {
      const decisions = buildDecisions(dependencies, choices)
      const skipRefs = collectSkippedRefs(dependencies, choices)
      let res = { rebound_count: 0, left_unbound_count: 0 }
      if (decisions.length > 0) {
        res = await api.rebindAccountDependencies({
          source_account_id: accountId,
          decisions,
        })
      }
      await onConfirmRemove({ checkDependents: true, skipRefs })
      await refreshAll()
      onCompleted?.({
        rebound: res.rebound_count || 0,
        leftUnbound: res.left_unbound_count || 0,
        removed: true,
      })
      onClose()
    } catch (err) {
      const msg = errorText(err, { doing: 'update items and remove this account' }).line
      if (err?.status === 409) {
        await load({ preserveError: msg })
      } else {
        setSubmitErr(msg)
      }
    } finally {
      setSaving(false)
    }
  }

  const handleApplyOnly = async () => {
    if (saving || summary.actionCount === 0) return
    setSaving(true)
    setSubmitErr('')
    try {
      const decisions = buildDecisions(dependencies, choices)
      if (decisions.length === 0) return
      const res = await api.rebindAccountDependencies({
        ...(mode !== 'orphans' && accountId ? { source_account_id: accountId } : {}),
        decisions,
      })
      await refreshAll()
      onCompleted?.({
        rebound: res.rebound_count || 0,
        leftUnbound: res.left_unbound_count || 0,
        removed: false,
      })
      onClose()
    } catch (err) {
      const msg = errorText(err, { doing: 'update account assignments' }).line
      if (err?.status === 409) {
        await load({ preserveError: msg })
      } else {
        setSubmitErr(msg)
      }
    } finally {
      setSaving(false)
    }
  }

  const title = {
    remove: `Remove ${accountName}?`,
    replace: `Replace ${accountName}`,
    move: `Move to ${target?.name}`,
    orphans: 'Items needing an account',
  }[mode]
  const moving = mode === 'move'
  const uses = `${dependencies.length} ${dependencies.length === 1 ? 'item uses' : 'items use'} ${moving ? accountName : 'this account'}.`
  const undecided = { move: `Keep on ${accountName}`, orphans: 'Choose an account…' }[mode] || 'Choose an option…'

  const hasDependencies = dependencies.length > 0
  const modalSize = hasDependencies ? 'md' : 'sm'
  const boxTestId = mode === 'remove' && !loading && !loadErr && !hasDependencies
    ? emptyBoxTestId
    : 'account-dependency-dialog'

  const safeClose = () => {
    if (!saving) onClose()
  }

  return (
    <Modal
      onClose={safeClose}
      label={title}
      size={modalSize}
      padded
      portal={portal}
      boxTestId={boxTestId}
    >
      <ModalHeader title={title} onClose={safeClose} closeDisabled={saving} />

      {loading && (
        <div className="py-4" data-testid="account-dependency-loading">
          <ActivityIndicator label="Checking dependencies" className="text-sm text-dim" />
        </div>
      )}

      {!loading && loadErr && (
        <div className="space-y-4">
          <ErrorState title="Could not load account dependencies" detail={loadErr} onRetry={() => load()} />
          <ModalActions>
            <Button variant="secondary" onClick={safeClose}>Cancel</Button>
          </ModalActions>
        </div>
      )}

      {!loading && !loadErr && !hasDependencies && mode === 'remove' && (
        <div>
          <p className="text-sm text-mut leading-relaxed">
            Your sign-in files stay on this computer.
          </p>
          {submitErr && (
            <div className="mt-3">
              <Notice tone="err" surface="plain" title={submitErr} testId="account-dependency-error" />
            </div>
          )}
          <ModalActions>
            <Button variant="secondary" onClick={safeClose} disabled={saving}>Cancel</Button>
            <Button
              variant="danger"
              size="lg"
              busy={saving}
              onClick={handleRemoveOnly}
              data-testid={confirmButtonTestId}
            >
              Remove
            </Button>
          </ModalActions>
        </div>
      )}

      {!loading && !loadErr && !hasDependencies && mode !== 'remove' && (
        <div>
          <EmptyState
            title={{ replace: 'Nothing uses this account', move: `Nothing runs on ${accountName}` }[mode] || 'All items have an account'}
            className="py-6"
          />
          <ModalActions>
            <Button variant="secondary" onClick={safeClose}>Close</Button>
          </ModalActions>
        </div>
      )}

      {!loading && !loadErr && hasDependencies && (
        <div className="space-y-3">
          <p className="text-sm text-mut leading-relaxed" data-testid="account-dependency-summary">
            {{
              remove: `${uses} Pick a replacement or skip before removing.`,
              replace: `${uses} Pick a replacement for items to move.`,
              move: `${uses} Pick what moves.`,
              orphans: 'Choose an account for items that lost theirs after a removal.',
            }[mode]}
          </p>

          {bulkOptions.length > 0 && !moving && (
            <div className="flex items-center gap-2 rounded-lg bg-panel2 px-3 py-2" data-testid="account-dependency-bulk">
              <select
                className="input min-w-0 flex-1"
                aria-label="Apply one choice to all items"
                value={bulkChoice}
                disabled={saving}
                onChange={(e) => setBulkChoice(e.target.value)}
                data-testid="dependency-bulk-select"
              >
                <option value="">Apply one choice to all…</option>
                {bulkOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
              <Button
                variant="secondary"
                size="sm"
                disabled={!bulkChoice || saving}
                onClick={handleApplyBulk}
                data-testid="dependency-bulk-apply"
              >
                Apply
              </Button>
            </div>
          )}

          <div className="max-h-[65vh] space-y-2.5 overflow-y-auto pr-0.5" data-testid="account-dependency-groups">
            {groups.map((group) => (
              <div key={group.key} data-testid={`dependency-group-${group.key}`}>
                <div className="group-label mb-1.5">{group.label}</div>
                <div className="settings-group">
                  {group.items.map((item) => {
                    const compatible = (item.compatible_account_ids || [])
                      .map((id) => replacementById.get(id))
                      .filter(Boolean)
                    const currentVal = choices[item.ref_id] || ''
                    const desc = compatible.length === 0
                      ? `${item.context} · No compatible account`
                      : movedModel(item, currentVal) || item.context
                    return (
                      <div key={item.ref_id} className="settings-row gap-3" data-testid={`dependency-row-${item.ref_id}`}>
                        <div className="settings-row-text">
                          <div className="settings-row-title truncate">
                            <PrivateInline text={item.name} />
                          </div>
                          <div className="settings-row-desc truncate">{desc}</div>
                        </div>
                        <select
                          className="input w-48 shrink-0"
                          aria-label={`Account for ${item.name}`}
                          value={currentVal}
                          disabled={saving}
                          onChange={(e) => handleItemChange(item.ref_id, e.target.value)}
                          data-testid={`dependency-select-${item.ref_id}`}
                        >
                          <option value="">{undecided}</option>
                          {item.can_unbind && !moving && (
                            <option value={UNBOUND}>Leave unbound</option>
                          )}
                          {!item.can_unbind && mode === 'remove' && (
                            <option value={SKIP}>Skip for now</option>
                          )}
                          {compatible.map((acct) => (
                            <option key={acct.id} value={acct.id}>{acct.name}</option>
                          ))}
                        </select>
                      </div>
                    )
                  })}
                </div>
              </div>
            ))}

            {indirectDependencies.length > 0 && (
              <div className="pt-1" data-testid="dependency-group-indirect">
                <div className="group-label mb-0.5">Also affected</div>
                <p className="mb-1.5 text-xs text-dim">
                  Rely on the items above and update automatically when those are rebound.
                </p>
                <div className="settings-group">
                  {indirectDependencies.map((item) => (
                    <div key={item.ref_id} className="settings-row gap-3" data-testid={`indirect-row-${item.ref_id}`}>
                      <div className="settings-row-text">
                        <div className="settings-row-title truncate">
                          <PrivateInline text={item.name} />
                        </div>
                        <div className="settings-row-desc truncate">{item.context}</div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {mode === 'remove' && (
            <p className="text-xs text-dim">Your sign-in files stay on this computer.</p>
          )}

          {submitErr && (
            <Notice tone="err" surface="plain" title={submitErr} testId="account-dependency-error" />
          )}

          <ModalActions>
            {mode === 'remove' && summary.undecidedCount > 0 && (
              <span className="mr-auto text-xs text-dim" data-testid="account-dependency-remaining">
                {summary.undecidedCount} left to choose
              </span>
            )}
            <Button variant="secondary" onClick={safeClose} disabled={saving}>
              {mode === 'orphans' ? 'Close' : 'Cancel'}
            </Button>
            {mode === 'remove' ? (
              <Button
                variant="danger"
                size="lg"
                busy={saving}
                disabled={summary.undecidedCount > 0}
                onClick={handleRebindAndRemove}
                data-testid={confirmButtonTestId}
              >
                {summary.rebindCount > 0 ? 'Rebind and remove' : 'Remove'}
              </Button>
            ) : (
              <Button
                variant="primary"
                size="lg"
                busy={saving}
                disabled={summary.actionCount === 0}
                onClick={handleApplyOnly}
                data-testid="dependency-apply-button"
              >
                {{ orphans: 'Rebind selected', move: 'Move' }[mode] || 'Apply changes'}
              </Button>
            )}
          </ModalActions>
        </div>
      )}
    </Modal>
  )
}

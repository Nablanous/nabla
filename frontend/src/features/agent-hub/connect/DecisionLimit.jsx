import { useEffect, useState } from 'react'
import { api } from '../../../api.js'
import { SkeletonLines } from '../../../components/Skeleton.jsx'
import { Button, ErrorState } from '../../../components/ui/index.js'
import { announceApiKeysChanged } from '../../../lib/liveData.js'
import { useDirtyGuard } from '../../../lib/useDirtyGuard.js'

const money = (amount) => '$' + amount.toFixed(3).replace(/0$/, '')

function Limit({ budget, local }) {
  const [limit, setLimit] = useState(budget.limit_usd ?? 0)
  const [value, setValue] = useState(String(limit))
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const dirty = value === '' || Number(value) !== limit
  const invalid = !/^\d+(\.\d{1,3})?$/.test(value) || Number(value) > 1000
  useDirtyGuard({ label: 'Decision APIs · Daily limit', dirty })

  const save = async (event) => {
    event.preventDefault()
    if (!local || busy || invalid || !dirty) return
    setBusy(true)
    setFailed(false)
    try {
      const result = await api.saveSpendPolicy({ decision_daily_cap_usd: Number(value) })
      if (result.policy?.decision_daily_cap_usd !== Number(value)) throw new Error()
      setLimit(Number(value))
      announceApiKeysChanged()
    } catch { setFailed(true) }
    finally { setBusy(false) }
  }
  return (
    <div>
      <form className="settings-row flex-wrap" onSubmit={save}>
        <div className="settings-row-text">
          <div className="settings-row-title">Daily limit{!limit && <span className="ml-2 text-mut">Off</span>}</div>
          {!local && <div className="settings-row-desc">Only editable on this computer</div>}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-mut">
          <span>{money(budget.spent_usd)} used today</span>
          {budget.reserved_usd > 0 && <span>{money(budget.reserved_usd)} pending</span>}
          {local ? (
            <label className="flex items-center gap-1">$
              <input type="number" className="input w-24" aria-label="Daily limit in dollars" min="0" max="1000" step="0.001"
                disabled={busy} value={value} aria-invalid={invalid}
                onChange={(event) => { setValue(event.target.value); setFailed(false) }} />
            </label>
          ) : <span>{money(limit)}</span>}
          {local && dirty && <Button type="submit" size="sm" variant="primary" busy={busy} disabled={invalid}>Save</Button>}
        </div>
      </form>
      {invalid && <p role="alert" className="text-xs text-err">$0 to $1,000 in $0.001 steps</p>}
      {failed && <ErrorState title="Couldn't save the daily limit" />}
    </div>
  )
}

export default function DecisionLimit({ local }) {
  const [read, setRead] = useState(null)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    api.spendToday().then(
      ({ decisions }) => { if (current) setRead({ decisions }) },
      () => { if (current) setRead({ failed: true }) },
    )
    return () => { current = false }
  }, [attempt])
  if (!read) return <SkeletonLines rows={1} />
  if (read.failed) return <ErrorState title="Couldn't load the daily limit" onRetry={() => { setRead(null); setAttempt(attempt + 1) }} />
  if (!read.decisions) return <div className="settings-row text-sm text-mut">Unavailable on this server</div>
  return <Limit budget={read.decisions} local={local} />
}

import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { canReview, reportCards, statusWord } from '../../features/chat/reportCards.js'
import { readStore } from '../../features/engine-chat/readStore.js'
import { useAccessStatus } from '../../lib/access/accessStatus.js'
import SegTabs from '../SegTabs.jsx'
import Skeleton from '../Skeleton.jsx'
import { Button, EmptyState, ErrorState, useAsk } from '../ui/index.js'
import ReportDialog from './ReportDialog.jsx'

const modes = [
  { value: 'ask', label: 'Ask first' },
  { value: 'auto', label: 'Send automatically' },
  { value: 'off', label: 'Off' },
]

async function readReports() {
  const [share, rows] = await Promise.all([api.share(), api.reports()])
  return { share, waiting: rows.filter((r) => r.status === 'waiting'), history: rows.filter((r) => r.status === 'sent' || r.status === 'queued') }
}

export default function PrivacySection({ active }) {
  const { status: access } = useAccessStatus()
  const writable = canReview(access)
  const store = useMemo(() => readStore(readReports), [])
  const { data, phase } = useSyncExternalStore(store.subscribe, store.snapshot)
  const [opened, setOpened] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const { askConfirm, askEl } = useAsk()
  useEffect(() => {
    if (active) void store.refresh(true)
  }, [active, store])
  useEffect(() => {
    if (!active || !data?.history.some((row) => row.status === 'queued')) return
    const timer = setTimeout(() => store.refresh(true, { quiet: true }), 5000)
    return () => clearTimeout(timer)
  }, [active, store, data])

  async function change(mode) {
    if (!writable || busy || mode === data.share.reports) return
    if (!mode && !await askConfirm('Delete all problem reports?', { confirmLabel: 'Delete all', danger: true })) return
    setError('')
    setBusy(true)
    try {
      if (mode) await api.setReportMode(mode)
      else await api.deleteReports()
      reportCards.refresh()
      await store.refresh(true, { quiet: true })
    } catch {
      setError(mode ? "Couldn't save settings" : "Couldn't delete reports")
    } finally {
      setBusy(false)
    }
  }

  if (phase === 'failed') return <ErrorState title="Couldn't load reports" onRetry={() => store.refresh(true)} />
  if (!data) return <Skeleton testId="loading-reports" className="h-20 w-full rounded-lg" />
  const { share, waiting, history } = data
  const options = modes.filter((m) => m.value !== 'auto' || share.usage?.offered === true)
  return (
    <div className="space-y-5">
      <div className="settings-group">
        <div className="settings-row flex-wrap">
          <span className="settings-row-title">Problem reports</span>
          {writable ? (
            <SegTabs label="Problem reports" value={share.reports} options={options} stackNarrow={options.length > 2}
              onChange={(mode) => void change(mode)} />
          ) : <span className="text-sm text-mut">{options.find((m) => m.value === share.reports)?.label}</span>}
        </div>
      </div>
      {error && <ErrorState title={error} />}
      {waiting.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-base font-medium text-ink">Waiting for review</h3>
          <div className="settings-group">
            {waiting.map((row) => (
              <div key={row.id} className="settings-row">
                <bdi className="min-w-0 text-sm wrap-anywhere">{row.title}</bdi>
                <Button size="sm" disabled={busy} onClick={() => setOpened(row.id)}>Review</Button>
              </div>
            ))}
          </div>
        </div>
      )}
      {history.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-base font-medium text-ink">Sent</h3>
          <div className="settings-group">
            {history.map((row) => (
              <div key={row.id} className="settings-row">
                <bdi className="min-w-0 text-sm wrap-anywhere">{row.title}</bdi>
                <bdi className="max-w-1/2 text-right text-xs text-mut wrap-anywhere">{statusWord(row)}</bdi>
              </div>
            ))}
          </div>
        </div>
      )}
      {!waiting.length && !history.length && <EmptyState title="No reports" />}
      <div className="flex flex-wrap items-center justify-between gap-2">
        {writable && (
          <div className="settings-row-title">
            <Button variant="danger" disabled={busy} onClick={() => void change(null)}>Delete all</Button>
          </div>
        )}
        <a className="link-btn text-sm" href="https://nablanous.com/privacy.html" target="_blank" rel="noreferrer"><span className="settings-row-title">Privacy policy</span> ↗</a>
      </div>
      {opened && active && <ReportDialog id={opened} onClose={() => {
        setOpened(null)
        void store.refresh(true, { quiet: true })
      }} />}
      {askEl}
    </div>
  )
}

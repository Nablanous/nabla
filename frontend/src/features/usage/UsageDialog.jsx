// 사용량 창(D724) - 레일의 사용률 고리가 여는 큰 창이다. 한도는 레일이 이미 읽은 값이고, 모델과 에이전트가 쓴 만큼은 창이 열려 있는 동안 기간마다 한 번 읽는다.
import { useLayoutEffect, useRef, useState } from 'react'
import { Button, IconButton, Modal, ModalHeader } from '../../components/ui/index.js'
import { IconRefresh } from '../../components/icons.jsx'
import { refreshUsage } from '../../lib/liveData.js'
import UsageAgents from './UsageAgents.jsx'
import UsageLimits from './UsageLimits.jsx'
import UsageModels from './UsageModels.jsx'
import useUsageSummary from './useUsageSummary.js'

export default function UsageDialog({ id, rows, snap, now, onClose, onOpenUsage }) {
  const [period, setPeriod] = useState('7d')
  const summary = useUsageSummary(period, { once: true })
  const [busy, setBusy] = useState(false)
  const bodyRef = useRef(null)
  // 다시 읽기에 성공하면 눌린 `Retry` 가 사라진다 - 초점이 창 뒤로 새지 않게 굴러가는 칸이 받는다
  useLayoutEffect(() => { if (document.activeElement === document.body) bodyRef.current?.focus({ preventScroll: true }) })
  const refresh = () => {
    if (busy) return
    setBusy(true)
    Promise.all([refreshUsage(true), summary.reload()]).finally(() => setBusy(false))
  }
  return (
    <Modal portal label="Usage" onClose={onClose} boxId={id} boxTestId="usage-popover" className="flex h-[min(85vh,860px)] w-[min(880px,100%)] flex-col overflow-hidden">
      <ModalHeader title="Usage" onClose={onClose} flush className="shrink-0">
        <IconButton label="Refresh usage" icon={IconRefresh} size="md" data-testid="usage-refresh" onClick={refresh} aria-disabled={busy} aria-busy={busy} />
        <Button size="sm" data-testid="usage-details" onClick={onOpenUsage}>Usage details</Button>
      </ModalHeader>
      <div ref={bodyRef} role="region" aria-label="Usage by account, model and agent" tabIndex={0} data-testid="usage-popover-list"
        className="min-h-0 flex-1 space-y-7 overflow-y-auto overscroll-contain py-4 pl-5 pr-2.5 text-sm [scrollbar-gutter:stable] focus-visible:outline-offset-[-2px]!">
        <UsageLimits rows={rows} snap={snap} now={now} onRetry={refresh} />
        <UsageModels summary={summary} now={now} period={period} onPeriod={setPeriod} />
        {snap.data ? <UsageAgents snap={snap} now={now} summary={summary} period={period} /> : null}
      </div>
    </Modal>
  )
}

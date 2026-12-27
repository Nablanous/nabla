// webhook Routine 의 조건 칸(D824) - 거르기, 서명, 되풀이, 묶기. 모두 고르지 않아도 되는 것이라 접혀 있고, 틀린 값은 서버의 문장이 말한다
// (접힌 칸의 `required` 는 저장을 소리 없이 막는다).
import { useState } from 'react'
import { FILTER_OPS, FILTERS_MAX, NEW_FILTER, webhookRules } from '../../lib/routineWebhook.js'
import { IconPlus, IconX } from '../icons.jsx'
import { Button, IconButton } from '../ui/index.js'

export default function RoutineWebhookFields({ value, saved, onChange }) {
  const [startOpen] = useState(() => webhookRules(saved).length > 0)
  const put = (patch) => onChange({ ...value, ...patch })
  const putFilter = (index, patch) => put({ filters: value.filters.map((rule, at) => (at === index ? { ...rule, ...patch } : rule)) })
  return <details className="text-sm text-mut" open={startOpen} data-testid="routine-webhook-options">
    <summary className="cursor-pointer">Webhook options</summary>
    <div className="mt-2 space-y-3">
      <div className="space-y-1.5" role="group" aria-label="Filters">
        <div className="flex items-center justify-between">
          <span className="text-sm text-ink">Filters</span>
          <Button size="sm" icon={IconPlus} disabled={value.filters.length >= FILTERS_MAX}
            onClick={() => put({ filters: [...value.filters, NEW_FILTER] })}>Add filter</Button>
        </div>
        {value.filters.map((rule, index) => <div key={index} className="flex flex-wrap items-center gap-2" data-testid="routine-webhook-filter">
          <input className="input min-w-0 flex-1 basis-36" aria-label={`Filter ${index + 1} path`} placeholder="body.action" value={rule.path}
            onChange={(e) => putFilter(index, { path: e.target.value })} />
          <select className="input w-36 flex-none" aria-label={`Filter ${index + 1} test`} value={rule.op} onChange={(e) => putFilter(index, { op: e.target.value })}>
            {Object.entries(FILTER_OPS).map(([op, label]) => <option key={op} value={op}>{label}</option>)}
          </select>
          {rule.op !== 'exists' && <input className="input min-w-0 flex-1 basis-28" aria-label={`Filter ${index + 1} value`}
            placeholder={rule.op === 'in' ? 'opened, reopened' : 'opened'} value={rule.value} onChange={(e) => putFilter(index, { value: e.target.value })} />}
          <IconButton label={`Remove filter ${index + 1}`} icon={IconX} onClick={() => put({ filters: value.filters.filter((_, at) => at !== index) })} />
        </div>)}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm text-ink">
          Signature header
          <input className="input mt-1 block w-full" placeholder="x-hub-signature-256" value={value.header} onChange={(e) => put({ header: e.target.value })} />
        </label>
        {value.header.trim() && <>
          <label className="block text-sm text-ink">
            Signing secret
            <input type="password" autoComplete="new-password" className="input mt-1 block w-full" placeholder={saved?.signature ? 'Saved' : ''} value={value.secret}
              onChange={(e) => put({ secret: e.target.value })} />
          </label>
          <label className="block text-sm text-ink">
            Encoding
            <select className="input mt-1 block w-full" value={value.encoding} onChange={(e) => put({ encoding: e.target.value })}>
              <option value="hex">Hex</option>
              <option value="base64">Base64</option>
            </select>
          </label>
          <label className="block text-sm text-ink">
            Prefix
            <input className="input mt-1 block w-full" value={value.prefix} onChange={(e) => put({ prefix: e.target.value })} />
          </label>
        </>}
      </div>
      <label className="block text-sm text-ink">
        Skip repeats of
        <input className="input mt-1 block w-full" placeholder="{{headers.x-github-delivery}}" value={value.dedupeKey} onChange={(e) => put({ dedupeKey: e.target.value })} />
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm text-ink">
          Combine requests with the same
          <input className="input mt-1 block w-full" placeholder="{{body.pull_request.number}}" value={value.combineKey} onChange={(e) => put({ combineKey: e.target.value })} />
        </label>
        {value.combineKey.trim() && <label className="block text-sm text-ink">
          Seconds to wait
          <input type="number" min={10} max={3600} className="input mt-1 block w-full" value={value.combineSeconds}
            onChange={(e) => put({ combineSeconds: e.target.value === '' ? '' : Number(e.target.value) })} />
        </label>}
      </div>
    </div>
  </details>
}

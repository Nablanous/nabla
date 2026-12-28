// 모델 카탈로그가 한 (행, 서브모델) 조합에 대해 아는 것 — 과금 · 단가 · 컨텍스트. 행에 카탈로그 칸이 없으면(사용자 행) 아무것도 안 그린다.
// 모르는 값은 비워 두지 않고 말한다("Price unknown"). 숫자는 서버의 `GET /api/registry/models` 행(`catalog`)에서 오고 여기서 계산하지 않는다.
// Artificial Analysis 의 참고 가격 · 어긋남(`referencePriceFacts`)은 공식 단가 줄과 따로 그리고 언제나 출처 링크를 단다.
import { catalogFacts, referencePriceFacts } from '../lib/models.js'

export default function CatalogFacts({ entry, submodel, onYourKey = false, Row }) {
  const f = catalogFacts(entry, submodel, { onYourKey })
  if (!f) return null
  const billing = f.billing && (
    <span className="inline-flex items-center gap-1.5 flex-wrap" data-testid="catalog-billing">
      <span className={`chip ${f.metered ? 'chip-warn' : ''}`}
        title={f.metered ? 'Billed per token by the endpoint. Never picked automatically unless the route policy allows metered seats' : undefined}>
        {f.billing}
      </span>
    </span>
  )
  const endpoint = f.endpoint && (
    <span title="The harness is pointed at this address. Nabla sends the key held in the named environment variable, and only to this address.">
      {f.endpoint.label} · {f.endpoint.base_url}{f.endpoint.key ? ` · key: ${f.endpoint.key}` : ''}
    </span>
  )
  const ref = referencePriceFacts(entry, submodel)
  const source = ref && (
    <a href={ref.url} target="_blank" rel="noreferrer" className="link-btn" data-testid="catalog-price-source"
      title={ref.model ? `Matched to ${ref.model} on artificialanalysis.ai` : 'Data from artificialanalysis.ai'}>
      {ref.label}
    </a>
  )
  const reference = ref?.kind === 'reference' ? (
    <span data-testid="catalog-reference-price"
      title="Not an official price. Nabla's cost figures use official prices only, so this model's cost stays Unknown">
      {ref.text} · {source}{ref.asOf ? ` · ${ref.asOf}` : ''}
    </span>
  ) : null
  const check = ref?.kind === 'mismatch' ? (
    <span data-testid="catalog-price-check" title="The official catalog price is still the one Nabla uses for costs">
      {source} lists {ref.text}{ref.gap ? `, ${ref.gap} off the catalog price` : ''}{ref.asOf ? ` · ${ref.asOf}` : ''}
    </span>
  ) : null
  return (
    <>
      <Row k="Billing" v={billing} />
      <Row k="Provider endpoint" mono v={endpoint} />
      <Row k="Price" v={f.price} warn={f.metered && !f.price.includes('per 1M')} />
      <Row k="Reference price" v={reference} />
      <Row k="Price check" v={check} warn />
      <Row k="Context" v={f.context} />
      <Row k="Lifecycle" v={f.status} warn />
      <Row k="Not verified" v={f.unverified.length ? `${f.unverified.join(', ')} — carried over, not confirmed from an official source` : ''} />
    </>
  )
}

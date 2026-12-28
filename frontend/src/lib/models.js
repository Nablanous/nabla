// 모델 픽커 노출 정책 — **연결된 모델만 보여준다**.
//
// 종전 원칙은 "모든 모델×인터페이스를 항상 노출하고 가용성은 비활성으로만 표현"이었다
// (backend/availability.py 독스트링 참조). 그 결과 픽커가 클릭도 안 되는 이름들로 채워져
// "지금 실제로 쓸 수 있는 게 뭔지"가 읽히지 않았다 — 키를 안 넣은 API 엔트리 5개가
// 목록의 절반을 차지하는 식이다. 그래서 픽커에서는 미가용 모델을 아예 뺀다.
// 카탈로그 전체는 사이드바 'Active models'와 레지스트리에 그대로 있으므로 정보는 안 사라진다.
//
// 예외 하나 — **지금 선택돼 있는 값은 미가용이어도 남긴다.**
// 안 그러면 그 항목이 목록에서 사라지면서 <select> 의 value 가 어떤 option 과도 안 맞고,
// 사용자가 모르는 사이 노드/세션의 모델이 바뀐 것처럼 보인다(그리고 다음 편집에서 진짜로 바뀐다).
// grok 인증 만료처럼 **선택 후에** 미가용이 되는 경우가 실제로 있다.

export const isConnected = (m) => m?.available !== false

/** 픽커에 노출할 모델 목록. keepId 가 주어지면 그 엔트리는 미가용이어도 유지(레지스트리 순서 보존). */
export const connectedModels = (models, keepId = null) =>
  (models || []).filter((m) => isConnected(m) || (keepId && m.id === keepId))

// ── 동적 워크플로 — 모델 자체의 다중 에이전트 오케스트레이션 모드 ──
// 벤더마다 이름이 다르다(claude=ultracode · kimi=swarm · codex=ultra · grok=best-of-n).
// 백엔드(availability.enrich_models)가 이 값을 엔트리의 effort 목록(`efforts` · `submodel_efforts`) **안에** 넣어 보내므로
// 픽커는 목록을 하나만 그리면 되고, 여기서는 "그중 어느 값이 그것인가"만 알면 된다.
// 목록에 실제로 들어 있는지까지는 보지 않는다 — 지원 여부 판정은 백엔드 한 곳이다.

/** 이 모델의 동적 워크플로 이름(선언이 없으면 null). */
export const dynamicWorkflowEffort = (entry) => entry?.dynamic_workflow?.effort || null

/** 강도와 **독립된 on/off** 축인가 — kimi swarm · grok best-of-n.
 *  true 면 effort 목록에 실리지 않고 별도 토글로 노출된다(강도와 동시에 켤 수 있다).
 *  false(=강도 축)면 claude ultracode · codex ultra 처럼 effort 값 하나로 고른다. */
export const dynamicWorkflowIsToggle = (entry) => entry?.dynamic_workflow?.axis === 'toggle'

/** 픽커 툴팁용 설명. */
export const dynamicWorkflowLabel = (entry) => entry?.dynamic_workflow?.label || ''

/** effort 값 하나의 표시 라벨 — 동적 워크플로만 ⚡ 로 구분한다(강도가 아니라 실행 방식). */
export const effortOptionLabel = (entry, effort) =>
  effort === dynamicWorkflowEffort(entry) ? `⚡ ${effort}` : `effort ${effort}`

// ── 강도 별칭 — 벤더가 받아 주지만 다른 단계로 접는 이름(DeepSeek: minimal→low · medium·xhigh→high) ──
// 카탈로그의 `effort_aliases`·`effort_vendor_default` 가 원천이다. 목록(`efforts`)은 줄이지 않는다 — 옛 노드가 적은 값이
// 계속 받아들여져야 한다. 대신 Chat 의 픽커가 별칭을 숨기고 지금 값일 때만 보인다(lib/chatModel.js).
// 옛 서버(칸이 없는 응답)면 둘 다 비어 있고 픽커는 목록을 그대로 보인다.

/** 별칭 이름 → 실제로 도는 단계. 없거나 모양이 깨졌으면 빈 객체. */
export const effortAliases = (entry) => {
  const raw = entry?.effort_aliases
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {}
  return Object.fromEntries(Object.entries(raw).filter(([k, v]) => k && typeof v === 'string' && v))
}

/** 과금 표시 — 카탈로그 `billing_notes` 에 그 서브모델이 있으면 고정 영어 한 마디(그 문장은 모델이 읽는 한국어라 화면에 옮기지 않는다).
 *  Fable 처럼 구독 쿼터가 아니라 usage credits 로 과금될 수 있는 모델을 고르는 자리(Chat 메뉴 · 인스펙터 · 에이전트 상세)가 단다. */
export const billingMark = (entry, submodel) => {
  const notes = entry?.billing_notes
  if (notes && typeof notes === 'object' && typeof notes[submodel] === 'string' && notes[submodel]) return 'may bill usage credits'
  // CLI 하네스를 다른 벤더의 API 키 끝점에 향하게 한 행(예: Claude Code → DeepSeek) — 구독이 아니라 토큰당 과금이다
  return entry?.endpoint && entry?.catalog?.metered === true ? 'pay per token' : ''
}

const usd = (n) => (n < 0.1 ? `$${n.toFixed(3)}` : `$${n.toFixed(2)}`)

/** 모델 카탈로그가 이 (행, 서브모델) 조합에 대해 아는 것을 화면 문구로 — 모르는 값은 `null` 이 아니라 "unknown" 이라고 말한다.
 *  종량 행은 단가를 낸다. 행에 카탈로그 칸이 없으면(사용자 행) null.
 *  단가는 토큰당 돈이 나가는 행(`catalog.metered === true`)에만 보인다 — 구독 · 에이전트가 고르는 모델 · 로컬 행은 단가 줄을 아예 그리지 않는다
 *  (0 원 · unknown · 자리 표시 없이, 확인 못 한 칸 목록의 `price` 도 뺀다). 서버도 그 행의 조합 보기에서 단가 칸을 뺀다(`model_catalog.public_view`).
 *  `Local` 은 로그인도 과금도 없다고 확인한 끝점에만 쓴다 - 에이전트의 설정이 모델을 정하는 행(`agent-managed`)은 어떻게 과금되는지 카탈로그가 모르므로 말하지 않는다.
 *  `onYourKey` - Nabla 가 사람의 API 키로 띄우는 하네스(DeepSeek)다. 행의 끝점은 `agent-managed` 지만 과금은 안다. */
export function catalogFacts(entry, submodel, { onYourKey = false } = {}) {
  const cat = entry?.catalog
  if (!cat || typeof cat !== 'object') return null
  const name = submodel || entry.cli_model || entry.api?.model
  const combo = cat.combos?.[name] || null
  const metered = cat.metered === true
  const price = metered ? combo?.price : null
  const hasPrice = price && typeof price.input === 'number' && typeof price.output === 'number'
  const billing = metered || onYourKey ? 'Pay per token' : cat.auth_type === 'subscription' ? 'Subscription'
    : cat.auth_type === 'none' && !(cat.endpoint_unverified || []).includes('auth_type') ? 'Local' : ''
  const unverified = (combo?.unverified || []).filter((field) => metered || field !== 'price')
  const priceChecked = !unverified.includes('price')
  return {
    billing,
    metered,
    price: hasPrice
      ? `${usd(price.input)} in${typeof price.cached_input === 'number' ? ` · ${usd(price.cached_input)} cached` : ''} · ${usd(price.output)} out per 1M tokens${priceChecked ? '' : ' (not re-checked)'}`
      : (metered ? 'Price unknown — cost shows as Unknown' : ''),
    context: typeof combo?.context === 'number' ? `${combo.context.toLocaleString('en-US')} tokens` : '',
    status: combo?.status && combo.status !== 'active'
      ? `${combo.status}${combo.retires_on ? ` · ends ${combo.retires_on}` : ''}` : '',
    unverified,
    endpoint: entry.endpoint ? { label: entry.endpoint.label || entry.endpoint.id, base_url: entry.endpoint.base_url, key: entry.endpoint.api_key_env } : null,
    source: (combo?.sources || [])[0] || '',
    verified: combo?.verified || '',
  }
}


// ── Artificial Analysis 참고 가격(`backend/aa_prices.py`) ──
// 서버가 종량 조합의 보기에 얹는 두 칸이다 — `reference_price`(공식 단가가 없을 때 AA 가 낸 단가) · `price_check`(공식 단가와 AA 단가가 문턱보다
// 어긋났다). 공식 단가(`price`)와 비용(공식 단가로만 센다)은 그대로라 위 `catalogFacts` 의 단가 줄도 그대로다. 이 줄은 따로 그리고 언제나 출처 링크를 단다.
// 종량이 아닌 행(구독 · 에이전트가 고르는 모델 · 로컬)은 서버가 칸을 싣지 않지만 화면도 스스로 그리지 않는다.
const AA_SOURCE = 'artificialanalysis'
const AA_URL = 'https://artificialanalysis.ai/'

/** 이 (행, 서브모델) 조합의 AA 참고 가격 · 어긋남 — 그릴 것이 없으면 null. `kind` 는 `reference` | `mismatch`, `url` 은 출처 링크다. */
export function referencePriceFacts(entry, submodel) {
  const cat = entry?.catalog
  if (!cat || typeof cat !== 'object' || cat.metered !== true) return null
  const name = submodel || entry.cli_model || entry.api?.model
  const combo = cat.combos?.[name] || null
  const priced = (x) => x && x.source === AA_SOURCE && typeof x.input === 'number' && typeof x.output === 'number'
  const from = (x) => ({
    label: typeof x.source_label === 'string' && x.source_label ? x.source_label : 'Artificial Analysis',
    url: typeof x.source_url === 'string' && /^https:\/\//.test(x.source_url) ? x.source_url : AA_URL,
    asOf: typeof x.fetched_at === 'string' ? x.fetched_at.slice(0, 10) : '',
    model: typeof x.aa_model === 'string' ? x.aa_model : '',
    text: `${usd(x.input)} in · ${usd(x.output)} out per 1M tokens`,
  })
  if (priced(combo?.reference_price)) return { kind: 'reference', ...from(combo.reference_price) }
  const check = combo?.price_check
  if (priced(check) && check.mismatch === true) {
    const gaps = Object.values(check.diff_pct || {})
    const gap = gaps.some((g) => g === null) ? null : Math.max(...gaps.filter((g) => typeof g === 'number'))
    return { kind: 'mismatch', ...from(check), gap: Number.isFinite(gap) ? `${Math.round(gap)}%` : '' }
  }
  return null
}

/** 강도를 안 보냈을 때 벤더가 쓰는 단계 — 카탈로그가 적었을 때만(없으면 null). */
export const effortVendorDefault = (entry) =>
  typeof entry?.effort_vendor_default === 'string' && entry.effort_vendor_default ? entry.effort_vendor_default : null

// ── 네이티브 팬아웃의 세 단(D130) — 벤더 CLI 가 자기 안에서 띄우는 자식 에이전트 ──
// 노드 필드 `dynamic_workflow` 하나가 세 단을 든다: "off" = 벤더 스위치로 끈다 · 없음(false·"default") = 아무것도 안 보낸다
// (벤더 기본 — grok·claude 는 기본이 켜짐이다) · true("on") = 켠다. 켜는 값은 강도와 독립인 모델만 읽는다 — 강도 축의
// 모델(claude ultracode · codex ultra)은 위 effort 가 스위치다. 무엇을 걸 수 있는지는 백엔드가 `fanout_controls` 로 알려 준다.

/** 어댑터가 네이티브 팬아웃에 걸 수 있는 것 — 'off' · 'max_concurrent' · 'max_depth' 가운데. */
export const fanoutControls = (entry) => entry?.fanout_controls || []

/** 노드의 값 → 'off' | 'default' | 'on'(옛 불린도 읽는다). */
export const fanoutMode = (node) => {
  const v = node?.dynamic_workflow
  if (v === 'off') return 'off'
  return v === true || v === 'on' ? 'on' : 'default'
}

/** 세 단 픽커의 선택지 — 끄기는 어댑터가 걸 수 있을 때만, 켜기는 강도와 독립인 모델만. */
export const fanoutOptions = (entry) => [
  ...(fanoutControls(entry).includes('off') ? [{ value: 'off', label: 'Off — the agent cannot spawn sub-agents' }] : []),
  { value: 'default', label: 'Vendor default' },
  ...(dynamicWorkflowIsToggle(entry)
    ? [{ value: 'on', label: `On — ${dynamicWorkflowEffort(entry)}`, title: dynamicWorkflowLabel(entry) }] : []),
]

/** 픽커의 값을 노드에 쓴다 — 기본은 키를 지운다(저장된 팀에 빈 값을 남기지 않는다). */
export function setFanoutMode(node, mode) {
  if (mode === 'off') node.dynamic_workflow = 'off'
  else if (mode === 'on') node.dynamic_workflow = true
  else delete node.dynamic_workflow
  if (mode === 'off') delete node.fanout_limits
}

/** 상한 하나를 노드에 쓴다 — 빈 칸이면 키를 지우고, 남은 상한이 없으면 묶음도 지운다. */
export function setFanoutLimit(node, key, raw) {
  const n = Number.parseInt(raw, 10)
  const next = { ...(node.fanout_limits || {}) }
  if (Number.isInteger(n) && n >= 1) next[key] = n
  else delete next[key]
  if (Object.keys(next).length) node.fanout_limits = next
  else delete node.fanout_limits
}

// ── 번들로 들어와 꺼진 모델(2차 감사 V2-S-5) ─────────────────────────────
// 서버는 확인 없이 가져온 번들의 새 모델을 `available: false` 와 이 사유로 들인다(`backend/bundle.py` DISABLED_REASON).
// 켜는 길은 사람이 선언(명령·인자·URL)을 보고 다시 저장하는 것이다 — `save_model` 이 두 표지를 걷는다.
export const BUNDLE_DISABLED_PREFIX = 'Imported from a bundle'
export const isBundleDisabled = (m) =>
  m?.available === false && String(m?.unavailable_reason || '').startsWith(BUNDLE_DISABLED_PREFIX)

// ── 하네스 카탈로그로 들어와 꺼진 모델(로스터 가져오기의 신뢰 검토, 2026-09-27) ──
// Add agent › Found on this machine 의 Add·자동 등록이 카탈로그의 실측 argv 로 새 모델을 만들 때, 확인이 없으면 서버가 이 사유로
// 꺼 둔다(`backend/harness_catalog.py` DISABLED_REASON). 켜는 길은 번들과 같다 — 선언을 보고 다시 저장한다.
export const CATALOG_DISABLED_PREFIX = 'Added from the harness catalog'
export const isCatalogDisabled = (m) =>
  m?.available === false && String(m?.unavailable_reason || '').startsWith(CATALOG_DISABLED_PREFIX)
// 사람이 검토하기 전이라 꺼진 모델 — 어디서 왔든 켜는 창(ModelReviewDialog)은 하나다
export const isReviewDisabled = (m) => isBundleDisabled(m) || isCatalogDisabled(m)

// 목록 응답(`GET /api/registry/models`)의 한 행 → 저장할 선언. 목록은 계산 칸(가용성·강도·은퇴 예정)을 덧붙이는데, 그대로
// 저장하면 models.json 에 계산값이 굳는다 — 저장이 스스로 걷는 둘(available·unavailable_reason) 밖의 것도 여기서 뺀다.
const COMPUTED_MODEL_FIELDS = ['available', 'availability_reason', 'unavailable_reason', 'efforts', 'retiring', 'newer',
  'submodel_variants', 'source', 'fanout_controls', 'recommended', 'catalog', 'endpoint']
export function modelEntryForSave(m) {
  const out = { ...(m || {}) }
  for (const k of COMPUTED_MODEL_FIELDS) delete out[k]
  return out
}

/** 서버 `agent_profiles.recommendations` 가 낸 `recommended` 목록에서 서브모델 표지를 찾는다.
 *  과금 표시(`billingMark`)가 붙은 모델에는 Recommended 를 달지 않는다. 제한 모델(Fable · 별칭)을 빼는 규칙은 서버의 공통 술어
 *  하나다(`agent_profiles.is_eligible_for_recommendation`) — 여기서 모델 이름으로 다시 거르지 않는다(D194, 이름 리터럴 0). */
export function recommendedBadge(agentOrProfile, submodel, domain = 'frontier_model', entry = null) {
  if (!submodel || (entry && billingMark(entry, submodel))) return null
  const list = Array.isArray(agentOrProfile?.recommended) ? agentOrProfile.recommended : []
  if (!list.length) return null
  const key = (r) => r?.for || r?.domain
  const matchesSub = (r) => r && (!r.submodel || r.submodel === submodel)
  const target = domain || 'frontier_model'
  const hit = list.find((r) => matchesSub(r) && (key(r) === target || (target === 'frontier_model' && key(r) === 'general')))
    || (target !== 'frontier_model' ? list.find((r) => matchesSub(r) && (key(r) === 'frontier_model' || key(r) === 'general')) : null)
    || list.find((r) => r && r.submodel === submodel)
  if (!hit) return null
  const badge = typeof hit.badge === 'string' && hit.badge ? hit.badge : 'Recommended'
  const tooltip = typeof hit.tooltip === 'string' && hit.tooltip
    ? hit.tooltip
    : [hit.metric && `Top on ${hit.metric}`, hit.source, hit.as_of && String(hit.as_of).slice(0, 10)].filter(Boolean).join(' · ')
  return { badge, tooltip: tooltip || badge, effort: hit.effort || null, source: hit.source || null, domain: key(hit) || target }
}


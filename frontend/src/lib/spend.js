// 종량 API 비용 문(Nebula N1b-1)의 화면 쪽 공용 조각 - 문구 · 금액 표기 · 오류 판정.
// 판정의 정본은 서버(`backend/spend_gate.py` · `spend_api.py`)다. 여기는 보이기만 한다 - 입력 검증은 보조이고 서버도 같은 판정으로 거절한다.

// 서버가 종량 시작을 승인 없이 열지 않을 때 시작 호출자(Chat · Team · Runs · 노드 대화)가 보는 문장 - `api.js` 의 J 가 202 `needs_cost_approval` 에 붙인다.
// 화면은 이 문장으로 "Inbox 를 열라" 단추를 붙일 자리를 알아본다(`isCostApprovalText`).
export const COST_APPROVAL_MESSAGE = 'This uses a paid API. Approve its cost in Inbox > Cost approvals, then send it again.'

export const isCostApprovalText = (text) => typeof text === 'string' && text.includes(COST_APPROVAL_MESSAGE)

// 비용 승인을 기다리는 Task - 서버가 Task 에 얹는 `cost.state`(`needs_cost_approval` | `approved` | `denied` | `withdrawn` | `settled`)
export const isCostWaiting = (task) => task?.cost?.state === 'needs_cost_approval'

// 밀리달러가 아닌 달러 수를 사람이 읽는 글로 - 센트 단위(`$0.65`), 밀리달러가 남으면 세 자리(`$0.125`), 0 이하는 `$0.00`
export function usd(value) {
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return '$0.00'
  const milli = Math.round(n * 1000)
  return '$' + (milli % 10 === 0 ? (milli / 1000).toFixed(2) : (milli / 1000).toFixed(3))
}
export const usdMilli = (milli) => usd(Number(milli) / 1000)

export const SCOPE_LABEL = {
  task: 'Task', run: 'Team run', chat_session: 'Chat', node_chat: 'Node chat', nebula_session: 'Nabla session', diagnostic: 'Connection test',
}
export const scopeLabel = (scope) => SCOPE_LABEL[scope] || String(scope || 'Request')
export const ROLE_LABEL = { start: 'Start', pool: 'Pool', fallback: 'Fallback' }

// Task 의 출처(`task.source` - 서버의 `source_of` 가 내는 `chat` · `report` · `run_request`) - 실행 요청만 결과 공유를 고를 수 있다
const SOURCE_LABEL = { chat: 'Connection', report: 'Report suggestion', run_request: 'Team run request' }
export const sourceLabel = (kind) => SOURCE_LABEL[kind] || (kind ? String(kind) : 'Connection')

export const BILLING_CLASS = { subscription: 'Subscription', metered: 'Pay per use', local: 'On this computer' }
// 과금 분류의 근거(`billing.basis`) - 종량이 "증명" 된 근거(`api_row` · `catalog` · `official_status` · `billing_note` · `on_demand`)는 선언으로 낮출 수 없다(서버가 정한다 - 화면은 읽은 분류를 그대로 보인다)
const BILLING_BASIS = {
  api_row: 'an API model',
  catalog: 'a pay-per-use endpoint in the model catalog',
  official_status: 'how the agent signs in',
  billing_note: 'a billing note on the model',
  on_demand: 'on-demand usage',
  declared: 'your declaration',
  unknown: 'nothing shows a subscription',
}
export function billingText(billing) {
  if (!billing) return ''
  const klass = BILLING_CLASS[billing.class] || String(billing.class || '')
  const basis = BILLING_BASIS[billing.basis]
  return basis ? `${klass} - ${basis}` : klass
}

// 비용 문의 거절 코드(노드 대화의 기록 · 응답에 `error` 로만 남은 것)를 읽을 글로 - 모르는 코드는 ''.
const CODE_TEXT = {
  needs_cost_approval: COST_APPROVAL_MESSAGE,
  cost_bound_unavailable: "Nabla cannot cap what this would spend, so it won't send. Use a subscription login or a model with a measured output cap (Settings › Spend).",
  daily_cap_reached: "Today's spend cap does not have room for this.",
  estimate_grew: 'The estimate grew since this was approved. Approve the new estimate in Inbox > Cost approvals.',
}
export const costCodeText = (code) => CODE_TEXT[code] || ''

// 측정이 후보를 못 냈을 때(`measurement.inconclusive`)의 까닭 - 서버의 닫힌 어휘를 읽는 글로
const INCONCLUSIVE = {
  nothing_sent: 'No request was sent, so nothing was measured.',
  no_settlement: 'The request did not settle, so its usage was not recorded.',
  failed_or_unreadable: 'The request failed or its usage could not be read, so nothing was proven.',
  stopped_before_the_cap: 'The model stopped before it reached the output cap, so the cap was not proven.',
  no_billed_output_field: 'The response did not report billed output tokens.',
  over_the_cap: 'The vendor billed more output than the cap that was sent. This model is not bounded.',
  no_context_window: 'No context window was given.',
  row_invalid: 'The measurement did not produce a valid evidence row.',
}
export const inconclusiveText = (reason) => INCONCLUSIVE[reason] || String(reason || '')

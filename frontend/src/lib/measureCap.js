// 이미 등록된 종량 에이전트(API 모델 · Nabla 가 요청을 대신 보내는 DeepSeek, D880)를 출력 상한 측정 창에 올릴 실행 선언(D526) — React import 없음, 노드 시험이 부른다(tests/surface/test_agent_health_view_logic.py).
// 측정 창(ProbeCostWindow)은 연결 시험과 같은 길(`POST /api/registry/models/probe`)이라 본문이 등록 폼의 행 모양이어야 한다. 목록(`GET /api/registry/models`)의 행은
// 카탈로그가 채운 계산 칸(`catalog` · `endpoint` — 서버 `model_catalog.COMPUTED_KEYS`)을 들고 있어 그대로 보내면 검증이 거절하므로 그 둘을 뺀다.
// 비용 짝의 모델은 채팅과 같아야 측정 행이 그 채팅에 맞는다 — 에이전트가 고른 서브모델이 행의 목록에 있으면 `api.model`(프로그램의 행이면 `cli_model`)을 그것으로 둔다
// (`spend_gate.effective_model`).

const COMPUTED_KEYS = ['catalog', 'endpoint']

/** 에이전트(`/registry/roster/{id}`)와 모델 목록 → 측정에 보낼 행. API 행도 ACP 로 도는 프로그램의 행도 아니면 null(잴 출력 상한이 없다).
 *  `preferred` 는 거절된 채팅 턴의 비용 짝 모델이다(서버가 그 행으로 계산한 이름이라 행의 목록에 없어도 그대로 잰다) — 없으면 에이전트가 고른 서브모델. */
export function measureEntry(agent, models, preferred = null) {
  const engine = agent && agent.engine && typeof agent.engine === 'object' ? agent.engine : {}
  const list = Array.isArray(models) ? models : (models && Array.isArray(models.models) ? models.models : [])
  const row = list.find((m) => m && typeof m === 'object' && m.id === engine.model_id)
  const api = row?.interface === 'api' && row.api && typeof row.api === 'object' ? row.api : null
  if (!api && !(row?.interface === 'cli' && row.acp)) return null
  const entry = Object.fromEntries(Object.entries(row).filter(([k]) => !COMPUTED_KEYS.includes(k)))
  const want = typeof preferred === 'string' && preferred.trim() ? preferred.trim() : null
  const sub = want || (typeof engine.submodel === 'string' && engine.submodel ? engine.submodel : engine.model)
  const subs = Array.isArray(row.submodels) ? row.submodels : []
  if (typeof sub !== 'string' || !sub || !(want || subs.includes(sub))) return entry
  if (!api) entry.cli_model = sub
  else if (sub !== api.model) entry.api = { ...api, model: sub }
  return entry
}

export const NOT_API = "This agent doesn't run on a paid API model, so there is no output cap to measure."
export const ALREADY = "This model's output cap is already measured. Nothing to do here."
export const NO_WINDOW = "Nabla couldn't open the measurement for this model"

/**
 * 측정 창을 여는 흐름 — `{phase: 'window', entry, first}` · `{phase: 'note', text}` · `{phase: 'error', err}`, 창이 그 사이에 닫혔으면 null.
 * 읽기 셋(과금 행 · 에이전트 · 모델 목록) 뒤와 POST 직전에 `alive()` 를 다시 본다 — 정리된 창(StrictMode 의 첫 effect, 닫힌 창)은 시험 요청을 보내지 않는다
 * (PR #294 리뷰 P2: 예전에는 상태 갱신만 막아 상주 dev 서버에서 첫 POST 가 두 번 나갔다). 서버가 잴 것이 없다고 한 에이전트면 POST 하지 않는다(`measurable`).
 */
export async function openMeasurement({ api, agentId, model = null, alive = () => true }) {
  const [agents, agent, models] = await Promise.all([api.spendAgents(), api.rosterAgent(agentId), api.models()])
  if (!alive()) return null
  const row = (Array.isArray(agents?.agents) ? agents.agents : []).find((a) => a?.agent_id === agentId) || null
  const entry = measurable(row) ? measureEntry(agent, models, model) : null
  if (!entry) return { phase: 'note', text: NOT_API }
  const first = await api.probeModel(entry)
  if (!alive()) return null
  if (first?.cost?.mode === 'measure') return { phase: 'window', entry, first }
  if (first?.cost) return { phase: 'note', text: ALREADY }
  return { phase: 'error', err: { line: String(first?.error || NO_WINDOW), detail: '' } }
}

/** 측정 창을 열어도 되는가 - 서버가 그 에이전트의 줄(`/spend/agents`)에 잴 모델(`measure`)을 실었을 때만이다. 구독 · 로컬 행에 누름 없는 시험을 보내면 서버가 곧바로
 *  모델을 부른다. */
export const measurable = (row) => Array.isArray(row?.measure) && row.measure.length > 0

// 역할 프리셋(M3A) — 노드에 붙는 배역의 출발점. 인스펙터의 'Role presets' 드롭다운과
// Build 의 'Add Node → Role presets' 가 같은 목록을 쓴다.
//
// 제목 · 지시문 · JSON 칸 힌트 모두 영어이고 문구는 최소한이다 — System prompt 칸에 그대로 보이고 사용자가 고치는 기본값이라 표시면
// 규칙을 따른다(2026-10-11 제품 결정). 실행기가 노드마다 붙이는 틀(상류 입력을 다루는 법 · 출력 형식)은 되풀이하지 않는다.
// Reviewer 만 JSON 출력이 기본이다 — 루프 조건(`output.verdict != 'pass'`)이 JSON 에서만 평가된다. 판정 칸은 열거 힌트(`pass|fail`)라
// 파서가 그 밖의 값을 거절하고 대소문자를 고친다(backend/executor/output_parser.enum_values). 답 칸(final_answer 등)을 두지 않아야
// 판정자로 읽힌다(lib/graphEdit.verdictOnly).
// `role.scope` 는 S1 node-edge-diet(2026-09-04)에서 걷어냈다 — 읽는 코드가 없었고 캡션·핸드오프는 title 만 쓴다.
import { clone } from './clone.js'

// 새 노드의 지시문 — 스키마가 agent 노드의 role_prompt 를 비울 수 없게 해서(minLength 1) 빈 값 대신 중립 지시 한 문장을 넣는다.
// 옛 기본값 '역할을 기술하라' 는 지시가 아니라 자리표시였는데 그대로 모델에 갔다(2026-10-11). 화면의 System prompt 칸에서 바로 고친다.
export const DEFAULT_ROLE_PROMPT = 'Complete the task.'

export const ROLE_PRESETS = [
  { key: 'researcher', label: 'Researcher', desc: 'Find facts and prior art', contract: 'prose',
    prompt: 'Research the task and cite sources.' },
  { key: 'implementer', label: 'Implementer', desc: 'Build the deliverable', contract: 'prose',
    prompt: 'Produce the deliverable.' },
  { key: 'engineer', label: 'Engineer', desc: 'Design the structure', contract: 'prose',
    prompt: 'Design the solution: structure, interfaces and trade-offs.' },
  { key: 'debugger', label: 'Debugger', desc: 'Reproduce and fix a bug', contract: 'prose',
    prompt: 'Find and fix what is broken, then verify the fix.' },
  { key: 'reviewer', label: 'Reviewer', desc: 'Verdict (JSON) — pass or fail', contract: 'structured_json',
    schema: { verdict: 'pass|fail', issues: 'list' },
    prompt: 'Review the input against the task and give a verdict.' },
]

/** 프리셋을 노드에 적용 — 역할 제목·지시문·출력 형식을 한 번에. 옛 노드의 role.scope 는 그대로 둔다(스키마가 아직 받는다). */
export function applyRolePreset(node, preset) {
  node.role = { ...(node.role || {}), title: preset.label }
  node.role_prompt = preset.prompt
  node.output_contract = preset.contract || 'prose'
  if (preset.schema) node.output_schema = clone(preset.schema)
  else delete node.output_schema
}

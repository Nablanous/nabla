// 하네스 로고 — 캔버스 노드 타일 · Agents 카드의 '얼굴'(S1 node-edge-diet, 2026-09-04). 노드 하나는 로스터의 에이전트 하나이고, 그 에이전트가 **어떤 하네스**(Claude · Codex ·
// Hermes …)로 도는가가 캔버스에서 먼저 읽혀야 한다 — 이종 하네스 조합이 이 제품의 차별점이라서다(docs/PRD.md).
//
// 규칙과 자산은 중앙에 있다 — id → 로고 키의 표와 로고마다의 출처 · 조건은 `assets/agent-logos/MANIFEST.json`, 에이전트 문서를 읽는 순서는 `lib/agentLogoMap.js`,
// 그리는 일은 `AgentLogo.jsx`. 이 부품은 에이전트 문서(또는 id 하나)를 그 입구에 넘길 뿐이다. 읽는 순서(D198): 서버가 조인한 하네스 → 명령 이름 → Hermes 표지 →
// dsh 런타임(DeepSeek) → 엔진 모델의 제공자 → 중립 아이콘. 글자 모노그램은 쓰지 않는다 — 글자는 로고처럼 읽혀 서로 다른 에이전트가 같은 글자로 겹친다.
// 새 하네스를 카탈로그에 더하면 매니페스트의 `ids.harness` 에 한 줄을 더한다(tests/governance/test_agent_logos.py 가 빠뜨림을 잡는다).
import AgentLogo from './AgentLogo.jsx'

export default function HarnessLogo({ agent = null, agentRef = null, size = 44, title, label = null }) {
  return <AgentLogo agent={agent} agentRef={agentRef} size={size} title={title} label={label} />
}

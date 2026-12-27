// 모델 제공자 마크 — 캔버스 블록 타일 · 모델 배지 · 제공자 카드의 '얼굴'. 제공자(anthropic · openai · moonshot · xai · google · deepseek · ollama · sakana · openrouter)나
// 모델 id 로 풀고, 모르면 중립 아이콘이다.
//
// 마크는 외부 이미지 · CDN 없이 앱 번들의 파일에서 그린다(오프라인 동작 · CSP 안전 · 어두운 판 정합). 어느 제공자가 어느 파일인가, 그 파일의 출처와 조건은
// `assets/agent-logos/MANIFEST.json` 한 곳에 있고(제공자 → 로고 키는 `ids.provider`), 모델 id → 제공자 판정은 `lib/agentLogoMap.js` 의 `providerOf` 다.
// 그리는 일은 `AgentLogo.jsx` 가 한다. 마크의 path 를 손으로 고치지 말 것 — 파일을 통째로 바꾸고 매니페스트의 해시를 같이 고친다.
import AgentLogo from './AgentLogo.jsx'

export default function ModelLogo({ modelId, submodel = null, provider, size = 46, title, label = null }) {
  return <AgentLogo modelId={modelId} submodel={submodel} provider={provider} size={size} title={title} label={label} />
}

// 앱의 얼굴 - 폰의 홈 화면에 서는 앱 아이콘이다(D769). 모서리가 둥근 정사각을 그 회사의 브랜드 색으로 칠하고 공식 마크를 얹는다. 테두리도 그림자도 없다. 도구와 스킬은
// 작은 단색 선 아이콘(components/ToolIcon.jsx)이라 색이 든 둥근 사각은 앱뿐이다. MCP 서버도 아는 앱의 것이면 그 앱의 얼굴이고, 사람이 직접 더한 것(`custom`)만 플러그 그림이다.
// 마크와 색은 에이전트 로고와 같은 중앙 지도(assets/agent-logos/MANIFEST.json 의 `ids.app` 과 그 로고의 `app`)가 정한다. 마크 파일은 바이트 그대로 그린다(D503) - 공식 브랜드 키트나 그 회사
// 저장소의 파일(판마다 두 장인 `pair`, 제 색을 가진 `color` · `png`)이나 Simple Icons(CC0)의 한 색 마크다. 바깥 주소를 부르지 않는다.
//   `app.ground` 바탕색 · `app.ink` 한 색 마크의 색(없으면 흰색) · `app.flip` 바탕이 거의 검어 어두운 판에 묻히는 아이콘 - 그 판에서 두 색을 맞바꾼다 · `app.fit` 마크가 차지하는 몫
//   `app` 이 없는 로고는 제 색을 가진 그림이라 색 없는 바탕에 서고, `tile` 인 로고는 파일이 이미 앱 아이콘이라 가득 채운다
// 지도에 없는 앱은 이름의 글자 표지다(`catalogView.monogram`). 마크는 앱을 알아보게 할 뿐 제휴 · 보증을 뜻하지 않는다(출처 · 약관은 MANIFEST.md 와 THIRD_PARTY_LICENSES.md).
// 장식이라 aria-hidden 이다 - 이름은 옆의 글자가 말한다. 칸의 `data-logo` 는 `mark` | `custom` | `letters` 이고 안쪽 마크의 `data-logo` 는 로고 키다. 에이전트 얼굴이 아니라 `agent-face` 클래스는 붙이지 않는다.
import { LogoMark } from '../../components/AgentLogo.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { addMarks, addPictures, logoAsset, resolver } from '../../lib/agentLogos.js'
import { monogram } from './catalogView.js'

addMarks(import.meta.glob('../../assets/agent-logos/mark/apps/*.svg', { eager: true, query: '?raw', import: 'default' }))
addPictures(import.meta.glob('../../assets/agent-logos/image/apps/*.{svg,png}', { eager: true, query: '?url', import: 'default' }))

const FIT = 0.62

/** 다리의 Custom MCP 연결은 id 가 이 말로 시작한다(`catalogView.customId`) */
export const isCustomApp = (id) => String(id || '').startsWith('custom-')

export default function AppLogo({ id = '', name, size = 24, custom = isCustomApp(id), className = '' }) {
  const key = custom ? null : resolver.appKey(id)
  const asset = key ? logoAsset(key) : null
  const app = asset?.app
  const fit = asset?.tile ? 1 : app?.fit || FIT
  return (
    <span className={`app-icon ${className}`} aria-hidden="true" data-logo={key ? 'mark' : custom ? 'custom' : 'letters'} data-ground={app ? 'brand' : asset?.tile ? 'own' : 'plain'} data-flip={app?.flip ? '' : undefined}
      style={{ width: size, height: size, borderRadius: size * 0.225, ...(app && { '--app-ground': app.ground, '--app-ink': app.ink }) }}>
      {key
        ? <LogoMark logo={key} size={Math.round(size * fit)} inherit={Boolean(app)} />
        : custom ? <ToolIcon name="mcp" size={Math.round(size * 0.5)} />
          : <span className="leading-none font-medium" style={{ fontSize: Math.max(9, Math.round(size * 0.44)) }}>{monogram(name)}</span>}
    </span>
  )
}

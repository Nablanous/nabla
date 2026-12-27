// 빌더 카드에 선 MCP 서버의 얼굴(D769) - Nabla 가 아는 앱의 서버면 그 앱의 이름과 아이콘이고, 사람이 직접 더한 서버면 null 이다(카드가 플러그를 그린다).
import { resolver } from '../../lib/agentLogos.js'
import { lazyComponent } from '../../lib/lazyComponent.jsx'

// 앱 로고와 도구의 마크는 카드가 처음 그릴 때 내려받아 Chat 의 첫 묶음에 싣지 않는다. 못 받으면 자리만 비운다 - 이름은 옆의 글자가 말한다
const AppLogo = lazyComponent(() => import('../marketplace/AppLogo.jsx').catch(() => ({ default: () => null })))
const ToolMark = lazyComponent(() => import('./ToolMark.jsx').catch(() => ({ default: () => null })))
const icons = new Map()
const toolIcons = new Map()

export function knownApp(id, title) {
  const { app, name } = resolver.serverApp(id, title)
  if (!app) return null
  if (!icons.has(app)) icons.set(app, ({ size }) => <AppLogo id={app} name={name} size={size} />)
  return { name, icon: icons.get(app) }
}

/** 전문 도구를 쓰는 법을 담은 스킬의 얼굴(D843) - `use_blender` 는 카드에 「Using Blender」 가 아니라 Blender 의 이름과 마크로 선다. 마크가 없는 도구의 `icon` 은 null 이고, 다른 스킬이면
 *  답이 null 이다. 남의 마크를 빌린 도구(`openai-images` 는 OpenAI 의 마크다)의 이름은 제목이 말한다 */
export function knownTool(id, title) {
  if (!id.startsWith('use_')) return null
  const tool = id.slice(4).replaceAll('_', '-')
  const logo = resolver.toolKey(tool)
  if (logo && !toolIcons.has(logo)) toolIcons.set(logo, ({ size }) => <ToolMark logo={logo} size={size} />)
  return { name: logo === tool ? resolver.nameOf(logo) : title.replace(/^Using | 사용법$/, ''), icon: toolIcons.get(logo) ?? null }
}

// 전문 도구의 마크(D843) - 그 도구의 색으로 판 없이 선다. 색이 든 둥근 사각은 앱뿐이다(D769). 마크가 앱의 폴더에 있는 도구(Suno · Wolfram)도 있어 두 폴더를 함께 들여온다
import { LogoMark } from '../../components/AgentLogo.jsx'
import { addMarks } from '../../lib/agentLogos.js'

addMarks(import.meta.glob('../../assets/agent-logos/mark/{apps,tools}/*.svg', { eager: true, query: '?raw', import: 'default' }))

export default function ToolMark({ logo, size }) {
  return <LogoMark logo={logo} size={size} />
}

// 도구 · 스킬 · MCP 서버의 그림(D769) - 작은 단색 선 아이콘이고 종류마다 하나다. 도구는 끝없이 늘어나므로 하나하나에 그림을 두지 않는다. 무엇인지는 옆의 이름이 말한다.
// 색이 든 둥근 사각은 앱(features/marketplace/AppLogo.jsx)이고 입체 얼굴은 에이전트(AgentPicture.jsx)다 - 셋은 서로 섞이지 않는다.
// 이름이 정해져 있어 늘지 않는 것 - 하네스의 내장 도구와 팀의 에이전트 아닌 단계 - 만 하는 일로 갈린다.
import {
  IconBlocks, IconBook, IconBrowser, IconChat, IconClipboardCheck, IconClock, IconCode, IconDatabase, IconFolder, IconFork, IconGlobe, IconHistory, IconImage, IconMic, IconPackage, IconPencil,
  IconPlug, IconScreen, IconSearch, IconServer, IconTasks, IconTerminal, IconUser, IconUsers, IconWorkflow, IconWrench,
} from './icons.jsx'

const ICONS = {
  // 종류
  skill: IconBook, tool: IconWrench, mcp: IconPlug, plugin: IconBlocks, eval: IconClipboardCheck, bundle: IconPackage, server: IconServer,
  // 내장 도구(features/agent-hub/equipment.js 의 무리 · features/studio/agentForm.js 의 표)
  read: IconFolder, edit: IconPencil, shell: IconTerminal, search: IconSearch, web: IconGlobe, browser: IconBrowser, agents: IconFork, workflow: IconWorkflow, memory: IconDatabase,
  code: IconCode, check: IconClipboardCheck, screen: IconScreen, image: IconImage, voice: IconMic, todo: IconTasks, chat: IconChat, history: IconHistory, clock: IconClock,
  // 팀의 단계
  person: IconUser, team: IconUsers, function: IconCode, method: IconBlocks,
}

export default function ToolIcon({ name, size = 16, className = '' }) {
  const Icon = Object.hasOwn(ICONS, name) ? ICONS[name] : IconWrench
  return <Icon size={size} className={`shrink-0 ${className}`} />
}

/** 에이전트 얼굴과 나란히 서는 자리의 그림 - 옅은 동그라미 안의 아이콘이다(팀의 사람 · 중첩 팀 · 함수 단계) */
export function StepFace({ name, size, className = '' }) {
  return <span className={`step-face ${className}`} style={{ width: size, height: size }} aria-hidden="true"><ToolIcon name={name} size={Math.round(size * 0.46)} /></span>
}

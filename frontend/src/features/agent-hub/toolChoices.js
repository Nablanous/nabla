// 특화 에이전트에 붙일 수 있는 Studio 도구와 Custom MCP 의 목록(D769) - 고르기 창과 Studio 가 같이 쓴다. 순수 함수다(tests/surface/test_equipment_logic.py).
// 붙는 서버는 켜진 로컬 stdio 이고 비밀도 제 변수도 없는 것뿐이다(`chat_engine._overlay_mcp_entry` 와 같은 뜻 - 시험이 맞댄다) - 나머지는 까닭 한 줄과 함께 눌리지 않게 둔다.
import { outerLabel } from '../../lib/privateText.js'
import { engineOwnsServerId } from '../../lib/serverId.js'

// 엔진이 로컬 서버에 넘기는 변수(`chat_engine._OVERLAY_MCP_ENV`) - 다른 변수를 쓰는 서버는 Chat 에서 뜨지 않는다
const ENGINE_ENV = { NABLA_ROOT: /^(?:[A-Za-z]:[\\/]|[\\/])[^\0\r\n]*$/, PYTHONUTF8: /^[01]$/, PYTHONIOENCODING: /^[A-Za-z0-9_.:-]{1,64}$/ }

/** 이 서버를 붙일 수 없는 까닭 - 붙일 수 있으면 null */
export function serverBlock(server) {
  if (server.transport !== 'stdio') return 'Remote server. Works in teams'
  if (server.enabled === false) return 'Turned off'
  if ((server.secret_env || []).length) return 'Needs a secret. Works in teams'
  if (Object.entries(server.env || {}).some(([name, value]) => !ENGINE_ENV[name]?.test(value))) return 'Uses variables. Works in teams'
  if (engineOwnsServerId(server.id)) return /^nabla-/i.test(server.id) ? 'Reserved ID' : 'Reserved ID. Works in teams'
  return null
}

const byName = (a, b) => a.name.localeCompare(b.name)
const row = (kind, id, name, description, block) => ({ key: `${kind}:${id}`, kind, id, name, description, block, text: `${id} ${name} ${description}`.toLowerCase() })

export const toolRows = (tools) => tools.map((tool) => row('tool', tool.id, tool.name, tool.description || '', null)).sort(byName)

/** 프리셋 도구(제 서버를 데리고 다니는 것)의 서버는 도구로 이미 선다 */
export function serverRows(servers, tools) {
  const presets = new Set(tools.filter((tool) => tool.operation === 'mcp').map((tool) => tool.id))
  return servers.filter((server) => !presets.has(server.id))
    .map((server) => row('mcp', server.id, outerLabel(server.name || server.id, server.id), outerLabel(server.notes || '', ''), serverBlock(server))).sort(byName)
}

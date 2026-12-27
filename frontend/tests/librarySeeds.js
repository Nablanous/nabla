// 격리 mock 인스턴스의 실제 서버에 도서관의 표본(특화 에이전트 · 스킬 · Studio 도구 · MCP 서버)을 심고 끝에서 거두는 손잡이 — 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다).
// agent-equipment.spec.js 와 studio-library.spec.js 가 같이 쓴다. 여러 스펙이 한 서버를 나눠 쓰므로 id 마다 `uid()` 를 붙인다.
import { expect } from '@playwright/test'
import { removeAgent, removeSkill } from './cleanup.js'

export const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
export const MOCK = process.env.NABLA_MOCK_E2E === '1'
export const uid = () => Math.random().toString(36).slice(2, 8)

/**
 * `test.describe` 안에서 한 번 부른다 - 시험마다 빈 장부로 시작하고, 끝에서 장부에 적힌 것을 지운다. 화면에서 만드는 것은 만들기 전에 `keep(종류, id)` 로 적어 둔다.
 * 붙은 것이 남은 스킬은 지워지지 않으므로 에이전트를 먼저 거둔다.
 */
export function librarySeeds(test) {
  let request = null
  let made = null
  const ok = async (response) => { expect(response.ok(), await response.text()).toBeTruthy(); return response.json() }
  const get = async (path) => ok(await request.get(`${API}${path}`))
  const post = async (path, data) => ok(await request.post(`${API}${path}`, { data }))
  const keep = (kind, id) => made[kind].push(id)

  test.beforeEach(({ request: api }) => { request = api; made = { agents: [], skills: [], tools: [], servers: [] } })
  test.afterEach(async () => {
    for (const id of made.agents) await removeAgent(request, id)
    for (const name of made.skills) await removeSkill(request, name)
    for (const id of made.tools) {
      const row = await request.get(`${API}/api/studio/tools/${id}`)
      if (row.ok()) await request.delete(`${API}/api/studio/tools/${id}?baseVersion=${(await row.json()).version}`)
    }
    for (const id of made.servers) await request.delete(`${API}/api/mcp/servers/${id}`)
  })

  return {
    get, post, keep,
    /** Claude Code 로 도는 특화 에이전트 하나 */
    async agent(id, name) {
      const claude = await get('/api/registry/roster/claude')
      keep('agents', id)
      await post('/api/registry/roster', { id, name, runtime: 'cli', engine: claude.engine, harness: {} })
    },
    /** 초안이 아닌(붙일 수 있는) 스킬 하나 */
    async skill(name, title, fields = {}) {
      keep('skills', name)
      await post('/api/skills', { fields: { name, title, description: 'Checks a change', when_to_use: 'Before a merge', tools: 'None', tags: 'e2e', task: 'Check it.', procedure: '1. Read it.', checks: 'It was read.', ...fields } })
    },
    async tool(id, name, extra = {}) {
      keep('tools', id)
      await post('/api/studio/tools', { id, name, description: 'Turns a value into a line', operation: 'template', expression: 'Value: {{value}}', ...extra })
    },
    /** 등록만 하는 서버 - 명령은 지어낸 것이라 아무것도 뜨지 않는다 */
    async server(id, name, extra = {}) {
      keep('servers', id)
      await post('/api/mcp/servers?create=1', { id, name, transport: 'stdio', command: 'e2e-no-such-program', args: ['--stdio'], ...extra })
    },
    /** 붙이거나 뗀다 - `kind` 는 tool | mcp */
    equip: (kind, id, agentId, attached = true) => post('/api/studio/attachments', { kind, id, agentId, attached }),
  }
}

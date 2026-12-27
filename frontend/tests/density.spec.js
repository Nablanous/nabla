import { openStudioTeam, openTeamSettings } from './studio.js'
// 밀도(ux12-traycer-extras)는 D750 로 `Compact` 하나로 고정됐다 - 설명은 ⓘ 호버로만 보이고, 옛 판이 남긴 `nabla.density` 저장값은
// 읽지 않으며 지우지도 않는다(하위 호환). 밀도를 바꾸던 팔레트 동작이 없다는 것은 command-palette.spec.js 가 잰다.
//
// 자리는 Build › 팀 설정의 `How it runs` 옆 ⓘ 다(info-tip.spec.js 와 같다). 팀은 API 로 만들고 `removeTeam` 으로 지운다 —
// 격리 인스턴스(NABLA_API_URL)에서 돌린다.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { removeTeam } from './cleanup.js'
import { openAgentTeams } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const TIP_TEXT = 'Workflow runs the graph you drew. In Dynamic a conductor picks agents each round. Swarm splits the work and gives every agent a share.'

async function withTeamSettings(page, request, fn, { stored = null } = {}) {
  const id = 'dens_' + Math.random().toString(36).slice(2, 8)
  const name = `Density ${id}`
  const team = {
    meta: { id, name, version: 1, status: 'draft' },
    graph: {
      nodes: [{ id: 'a', agent_ref: 'claude', role_prompt: 'first' }, { id: 'b', agent_ref: 'claude', role_prompt: 'second' }],
      edges: [{ from: 'a', to: 'b', transfer: { mode: 'relay', payload: 'full' } }],
      parallel_groups: [],
      final_output: 'b',
    },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
  const mk = await request.post(`${API}/api/structures`, { data: team })
  expect(mk.ok()).toBeTruthy()
  try {
    if (stored !== null) await page.addInitScript((value) => localStorage.setItem('nabla.density', value), stored)
    await page.goto('/')
    await openAgentTeams(page)
    await openStudioTeam(page, { label: name })
    await openTeamSettings(page)
    await expect(page.locator(INSPECTOR).getByText('Team settings')).toBeVisible()
    await fn()
  } finally {
    await removeTeam(request, id)
  }
}

// 팀 설정에는 ⓘ 가 여럿이다 - 이 스펙이 보는 것은 How it runs 의 것 하나다
const tip = (page) => page.locator(INSPECTOR).getByRole('button', { name: 'About How it runs', exact: true })

test.describe('Density', () => {
  // 옛 판의 두 값 모두 - `detailed` 는 설명을 제자리에 펴던 값이고 `compact` 는 그 판의 기본값이었다
  for (const stored of ['detailed', 'compact']) {
    test(`a stored ${stored} density is ignored and left in place: the tip shows on hover only`, async ({ page, request }) => {
      const errors = []
      page.on('pageerror', (e) => errors.push(e.message))
      await withTeamSettings(page, request, async () => {
        await expect(tip(page)).toBeVisible()
        await expect(page.locator(INSPECTOR).getByText(TIP_TEXT)).toHaveCount(0)      // 호버 전에는 글이 없다
        await tip(page).hover()
        await expect(page.getByTestId('info-tip-card')).toHaveText(TIP_TEXT)
        expect(await page.evaluate(() => localStorage.getItem('nabla.density'))).toBe(stored)   // 저장값은 지우지 않는다
      }, { stored })
      expect(errors).toEqual([])
    })
  }
})

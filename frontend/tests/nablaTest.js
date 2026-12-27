// 에이전트 상세를 열 수 있는 스펙(Agent Hub 로 가거나 에이전트 카드를 다루는 스펙)의 `test` - `@playwright/test` 를 그대로 다시 내보내고 `test` 만 넓힌다
// (tests/governance/test_playwright_shared_test.py 가 잰다. 다른 스펙도 써도 된다).
// 브라우저 맥락마다 지시 파일(D692)과 CLI 설정 요약(D695)에 빈 응답을 돌려 서버의 실제 사용자 홈에 접근하지 않게 한다.
// 해당 줄을 재는 스펙은 page.route 로 자기 답을 건다. 페이지의 경로가 맥락의 경로보다 먼저다.
import { test as base } from '@playwright/test'

export * from '@playwright/test'

export const INSTRUCTIONS_ROUTE = '**/api/registry/roster/*/instructions'
export const SETTINGS_ROUTE = '**/api/registry/roster/*/settings'

export const noInstructions = (agentId) => ({ agent_id: agentId, name: null, family: null, files: [], notShown: [], isolation: null,
  note: 'This test does not read instruction files.' })

export const noSettings = (agentId) => ({ agent_id: agentId, name: null, family: null, supported: false, source: null,
  exists: null, items: [], note: 'This test does not read CLI settings.', error: null })

const agentIdOf = (route) => decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-2))

export const test = base.extend({
  context: async ({ context }, use) => {
    await context.route(INSTRUCTIONS_ROUTE, (route) =>
      route.fulfill({ json: noInstructions(agentIdOf(route)) }))
    await context.route(SETTINGS_ROUTE, (route) =>
      route.fulfill({ json: noSettings(agentIdOf(route)) }))
    await use(context)
  },
})

// 어시스턴트 없는 서버(계획 14절 「Del 없는 공개판의 동작」, C1-30) - `/api/platform-agents` 라우트가 없으면(404) 화면은 그것을 오류가 아니라 "어시스턴트 없음" 으로 읽는다
// (lib/assistant.js 의 `useAssistant`). Agent Hub 는 Del 카드 없이 등록된 에이전트만 보이고 오류 배너를 띄우지 않는다.
// Chat 의 상대 고르기(꺼진 Del 과 같은 갈래 · New chat 의 기본 에이전트 · 오류 배너)를 재던 시험은 Nabla 의 Chat 화면과 함께 걷었다(D654).
// 서버는 가짜다(chatFixture) - 그 위에 `/api/platform-agents*` 를 따로 막는다(뒤에 건 route 가 먼저 받는다). 모델은 부르지 않는다.
import { test, expect } from './nablaTest.js'
import { AGENT, DS_AGENT, fixture } from './chatFixture.js'

const banner = (page) => page.getByText("Couldn't load agents")

// 어시스턴트 목록과 그 아래 경로를 모두 한 답으로 막는다. 돌려주는 배열은 막은 요청의 경로다 - 화면이 실제로 그 길을 물었는지 본다
async function assistantRoute(page, answer) {
  const asked = []
  await page.route('**/api/platform-agents**', (route) => {
    asked.push(new URL(route.request().url()).pathname)
    return route.fulfill(answer)
  })
  return asked
}

// 두 프레임 - 받은 답이 저장소에 실리고 다시 그려진 뒤
const twoFrames = (page) => page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))))

test('with no assistant route Agent Hub shows only the registered agents and no error', async ({ page }) => {
  await fixture(page, { roster: [AGENT, DS_AGENT], settings: { features: { del: true } } })     // 서버가 Del 이 있다고 할 때만 화면이 그 길을 묻는다(D707)
  const asked = await assistantRoute(page, { status: 404, json: { detail: 'Not Found' } })
  // Agent Hub 는 들어올 때 목록을 다시 읽는다 - 그 읽기까지 모든 목록 읽기의 답(404)이 다 오고 앱이 그것을 그린 뒤에 카드가 없는지 본다(늦게 서는 카드도 잡는다).
  // 요청 수는 route 손잡이에 들어올 때 세고(`asked`), 답은 본문까지 받은 때(`requestfinished`) 센다. 둘이 같아진 뒤 두 프레임을 기다려 저장소 반영과 다시 그리기를 지난다
  const LIST = '/api/platform-agents'
  let answered = 0
  page.on('requestfinished', (request) => { if (new URL(request.url()).pathname === LIST) answered += 1 })
  const listReads = () => asked.filter((path) => path === LIST).length
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toBeVisible()           // 앱이 섰다 - 시작 화면이 목록을 읽었는지는 묻지 않는다
  const allAnswered = () => answered === listReads()            // 두 수를 같은 때에 다시 잰다(도중에 읽기가 늘어도 기대값이 굳지 않게)
  await expect.poll(allAnswered).toBe(true)
  const before = listReads()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(page.getByTestId('agent-grid')).toBeVisible()
  await expect.poll(listReads).toBeGreaterThan(before)
  await expect.poll(allAnswered).toBe(true)
  await twoFrames(page)
  await expect.poll(allAnswered).toBe(true)
  await expect(page.getByTestId('agent-grid').locator(`[data-agent-id="${AGENT.id}"]`).first()).toBeVisible()
  await expect(page.getByTestId('del-card')).toHaveCount(0)
  await expect(banner(page)).toHaveCount(0)
})

// Agent Hub 사이드바 머리의 ⋯ 메뉴(`agents-more`)를 거쳐 Add another account 창 · Advanced agent setup 표면으로 가는 손잡이(UI5 → D699).
// `agents-add` 는 이제 메뉴가 아니라 New agent 단추다. 옛 Find on this PC 창(`agents-add-pc`)은 D699 가 걷었다 - 이 PC 의 CLI 는 Providers 와
// ⋯ › Rescan this computer 가 들인다. 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다). 메뉴 항목의 testid 는 features/agent-hub/AgentHub.jsx 가 정한다.
// Agent Hub 가 열려 있어야 한다(`openAgents` · `agentHubTab` 으로 먼저 간다).
import { expect } from '@playwright/test'

async function chooseFromAddMenu(page, itemTestId) {
  await page.getByTestId('agents-more').click()
  await page.getByTestId(itemTestId).click()
}

/** ⋯ › Add another account…(`which` = 'account') - 열린 창을 돌려준다. 옛 기본값 `pc`(Find on this PC) 창은 없으므로 `which` 를 꼭 받는다 */
export async function openAddAgent(page, which) {
  if (which !== 'account') throw new Error(`openAddAgent(${JSON.stringify(which)}): the Find on this PC window was removed (D699) - use Providers or ⋯ › Rescan this computer`)
  await chooseFromAddMenu(page, 'agents-add-account')
  const dialog = page.getByRole('dialog', { name: 'Add another account', exact: true })
  await expect(dialog).toBeVisible()
  return dialog
}

/** ⋯ › Advanced agent setup… - Create an agent 표면(길 고르기 단계)을 돌려준다 */
export async function openCreateAgent(page) {
  await chooseFromAddMenu(page, 'agents-create')
  const surface = page.getByTestId('create-agent')
  await expect(surface).toBeVisible()
  return surface
}

/** 만드는 길 하나를 고른다(D532 - 길 카드는 누르면 곧 그 길로 간다). command · http · endpoint 는 다음 단계의 폼이 서고, pc 는 Providers 로 dsh 는 Studio › Agents 의 폼으로 간다(간 자리는 부른 쪽이 잰다) */
export async function chooseWay(surface, way) {
  await surface.getByTestId(`create-way-${way}`).click()
  if (way === 'pc' || way === 'dsh') return
  await expect(surface).toHaveAttribute('data-step', 'form')
  await expect(surface.getByTestId('create-way-title')).toBeVisible()
}

/** 접힌 `Advanced`(`form-advanced`)를 연다 - 이미 열려 있으면 그대로 */
export async function openAdvanced(scope, testId = 'form-advanced') {
  const box = scope.getByTestId(testId)
  if (!(await box.evaluate((el) => el.open))) await scope.getByTestId(`${testId}-toggle`).click()
  await expect(box).toHaveJSProperty('open', true)
}

// Agent Hub 머리의 ⋯ 메뉴(`agents-more`)를 거쳐 Advanced agent setup 표면으로 가는 손잡이(UI5 → D699). `agents-add` 는 이제 메뉴가 아니라 New agent 단추다.
// 이 PC 의 CLI 와 그 계정은 Providers 가 들인다(D884 - `frame.js` 의 `openAccountForm`). 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다). 메뉴 항목의 testid 는 features/agent-hub/AgentHub.jsx 가 정한다.
// Agent Hub 가 열려 있어야 한다(`openAgents` · `agentHubTab` 으로 먼저 간다).
import { expect } from '@playwright/test'

async function chooseFromAddMenu(page, itemTestId) {
  await page.getByTestId('agents-more').click()
  await page.getByTestId(itemTestId).click()
}

/** ⋯ › Advanced agent setup… - Create an agent 표면(길 고르기 단계)을 돌려준다 */
export async function openCreateAgent(page) {
  await chooseFromAddMenu(page, 'agents-create')
  const surface = page.getByTestId('create-agent')
  await expect(surface).toBeVisible()
  return surface
}

/** 만드는 길 하나를 고른다(D532 - 길 카드는 누르면 곧 그 길로 간다). command · http · endpoint 는 다음 단계의 폼이 서고, pc 는 Providers 로 dsh 는 Studio › Agents 의 새 에이전트로 간다(간 자리는 부른 쪽이 잰다) */
export async function chooseWay(surface, way) {
  await surface.getByTestId(`create-way-${way}`).click()
  if (way === 'pc' || way === 'dsh') return
  await expect(surface).toHaveAttribute('data-step', 'form')
  await expect(surface.getByTestId('create-way-title')).toBeVisible()
}

/** 접힌 `Advanced`(`form-advanced`)를 연다 - 이미 열려 있으면 그대로. 고른 길에 따라 폼이 스스로 펴기도 해서, 그때와 겹친 누름은 도로 접는다 - 펴진 것을 볼 때까지 다시 본다 */
export async function openAdvanced(scope, testId = 'form-advanced') {
  const box = scope.getByTestId(testId)
  await expect(async () => {
    if (!(await box.evaluate((el) => el.open))) await scope.getByTestId(`${testId}-toggle`).click()
    await expect(box).toHaveJSProperty('open', true, { timeout: 500 })
  }).toPass({ timeout: 20000 })
}

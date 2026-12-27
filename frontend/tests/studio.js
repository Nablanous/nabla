// 저장된 팀을 목록의 Edit 경로로 열어 편집 회귀망이 Team의 읽기 전용 그림과 섞이지 않게 한다. Studio 툴바의 손잡이도 여기 모은다 -
// 팀 고르기(`team-switcher`) · `⋯` 메뉴 · 팀 설정. 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다).
import { expect } from '@playwright/test'
import { backToHub, selectTeam, openAgentTeams, chooseNewWorkflow, showHubCard } from './agentHub.js'

export const studioRoot = (page) => page.getByTestId('builder-studio')
/** 툴바의 팀 고르기 단추 - 열린 팀의 id 는 data-team-id 에 있다. 글은 `Teams` 이고 이름은 툴팁에 있다(D552) */
export const teamSwitcher = (page) => studioRoot(page).getByTestId('team-switcher')
/** 열린 팀의 이름 - Studio 에서는 캔버스 머리에만 있다(D552) */
export const teamName = (page) => studioRoot(page).getByTestId('canvas-header-name')
/** 이름 없이 연 새 팀의 이름(D532) - 열 때는 묻지 않고, 이 이름 그대로인 새 팀을 처음 Save 할 때 묻는다 */
export const UNTITLED_TEAM = 'Untitled team'

/** Agent Hub › Open Studio › New workflow - 이름을 묻지 않고 빈 캔버스가 열린다. `name` 을 주면 Team settings 의 이름 칸으로 짓는다 */
export async function newStudioTeam(page, name = null) {
  await openAgentTeams(page)
  await chooseNewWorkflow(page)
  await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
  if (name) await nameStudioTeam(page, name)
}

/** 캔버스의 팀 이름을 `⋯ › Team settings…` 의 Team name 칸으로 바꾸고 패널을 닫는다 - 그 뒤의 첫 Save 는 이름을 묻지 않는다 */
export async function nameStudioTeam(page, name) {
  await openTeamSettings(page)
  await studioRoot(page).getByLabel('Team name', { exact: true }).fill(name)
  await openTeamSettings(page)
  await expect(teamName(page)).toHaveText(name)
}

/** 첫 Save 의 이름 상자(`Name this team`)에 답한다 - `Untitled team` 그대로인 새 팀을 저장하면 뜬다 */
export async function answerTeamName(page, name) {
  const ask = page.getByTestId('ask-box')
  await ask.getByRole('textbox', { name: 'Name this team', exact: true }).fill(name)
  await ask.getByRole('button', { name: 'Save', exact: true }).click()
}

/** Studio 에 열린 팀의 id (옛 `Open team` 셀렉트의 값) */
export const studioTeamId = (page) => teamSwitcher(page).getAttribute('data-team-id')
export const expectStudioTeamId = (page, id, options) => expect(teamSwitcher(page)).toHaveAttribute('data-team-id', id, options)

/** 팀 고르기를 열고 팀 하나를 고른다 - 목록이 길어 찾기 칸이 서 있어도 그 항목은 DOM 에 있다. `{ label }` 이면 이름으로 고른다 */
export async function pickStudioTeam(page, idOrLabel) {
  await teamSwitcher(page).click()
  const studio = studioRoot(page)
  await (typeof idOrLabel === 'string' ? studio.locator(`[role="option"][data-team-id="${idOrLabel}"]`)
    : studio.getByRole('option').filter({ hasText: idOrLabel.label })).click()
}

/** 저장 상태 글(`Saved` · `Unsaved changes`) - data-dirty 로 읽는다. 바뀐 것이 없으면 Save 단추는 없다 */
export const saveState = (page) => studioRoot(page).getByTestId('save-state')
export const expectStudioSaved = (page, options) => expect(saveState(page)).toHaveAttribute('data-dirty', 'false', options)

/** 툴바의 `⋯` 메뉴를 열고 메뉴를 돌려준다 */
export async function openMoreMenu(page) {
  await studioRoot(page).getByTestId('studio-more').click()
  const menu = page.getByRole('menu', { name: 'More actions' })
  await expect(menu).toBeVisible()
  return menu
}

/** `⋯ › Team settings…` - 팀 설정 패널(옛 Configure)을 연다. 이미 열려 있으면 닫힌다(토글) */
export async function openTeamSettings(page) {
  const menu = await openMoreMenu(page)
  await menu.getByRole('menuitem', { name: 'Team settings…' }).click()
}

/** `⋯ › Run history` - 이 팀의 지난 run 을 캔버스 위에 편다(옛 툴바 단추) */
export async function openRunHistory(page) {
  const menu = await openMoreMenu(page)
  await menu.getByRole('menuitem', { name: 'Run history' }).click()
}

/**
 * 팀을 Studio 에 연다. `option` 은 팀 id(문자열) · `{ label }`(이름) · `'__new__'`(이름 없는 새 팀) · `'__home__'`(Studio 를 닫고 허브 홈)이다.
 * Studio 가 닫혀 있으면 허브 홈의 팀 타일 → 상세의 `Customize workflow in Studio →` 로 간다. `{ label }` 은 옛 `selectOption({ label })` 과 같은 뜻이라
 * 여는 단추의 이름이 그 글과 똑같은 첫 타일이다 - id 로 찾는 `selectTeam` 에 객체를 넘기면 `data-team-id="[object Object]"` 를 찾아 헛돈다.
 */
export async function openStudioTeam(page, option) {
  const studio = studioRoot(page)
  if (await studio.isVisible()) {
    if (option === '__new__') {
      await teamSwitcher(page).click()
      await studio.getByTestId('team-switcher-new').click()
    } else if (option === '__home__') await studio.getByTestId('studio-close').click()
    else await pickStudioTeam(page, option)
    return
  }
  if (option === '__new__') {
    await newStudioTeam(page)
    return
  }
  await openAgentTeams(page)
  if (option === '__home__') {
    await selectTeam(page, '__home__')
    return
  }
  if (typeof option === 'string') await selectTeam(page, option)
  else {
    await backToHub(page)
    const card = page.getByTestId('team-row').getByRole('button', { name: option.label, exact: true }).first()
    await showHubCard(page, 'team-list', card)
    await card.click()
  }
  await page.getByTestId('team-detail').getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()
  await expect(studio).toBeVisible()
}

// Agent Hub 로 가는 손잡이(WP02 · D224) — 옛 Team 탭은 Agent Hub 의 Agent Teams 구역(`agent-teams`), 옛 Memory 탭은 Settings › Memory 다.
// 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다). 사이드바 탭은 aside 안에서만 찾는다 — 사이드바 아래의 접히는 `Agents` 목록과
// 상세 화면의 뒤로 단추(`← Agents`)는 이름이 다르거나 aside 밖이다.
import { expect } from '@playwright/test'
import { openAccountActions, railItem } from './frame.js'

/** 사이드바의 Agent Hub 탭(id `agents`) — 옛 Team 탭의 run 점 · 개수도 여기 붙는다 */
export const agentHubTab = (page) => page.locator('aside').getByRole('button', { name: 'Agent Hub', exact: true })

/** 사이드바의 Routines 탭(id `automations`, 옛 Automations) */
export const routinesTab = (page) => page.locator('aside').getByRole('button', { name: 'Routines', exact: true })

export async function openAgentHub(page) {
  await agentHubTab(page).click()
}

/** Agent Hub › Agent Teams — Agent Hub 가 그려질 때까지 기다린다. 홈이면 팀 카드 격자까지 기다리고, 열려 있던 보기(팀 상세 따위)는 그대로 둔다 -
 *  카드를 누르는 도우미(`selectTeam` · `teamAction`)가 필요할 때 홈으로 간다 */
export async function openAgentTeams(page) {
  await openAgentHub(page)
  if (await waitForHub(page)) await expect(page.getByTestId('team-list')).toBeVisible({ timeout: 15000 })
}

/**
 * Agent Hub 의 홈(카드 격자, D708)으로 간다 - 연 보기가 있으면 그 머리의 Back(`Back to Agent Hub`)을 누른다. 이미 홈이면 그대로다.
 * Agent Hub 가 열려 있어야 한다(`openAgentHub` · 레일의 Agent Hub 를 먼저)
 */
export async function backToHub(page) {
  if (await waitForHub(page)) return
  await page.getByTestId('agent-hub').getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
}

/** Agent Hub 가 홈이나 연 보기(그 Back 단추)를 그릴 때까지 기다리고 홈인지를 돌려준다. 처음 여는 탭은 화면 묶음을 늦게 읽으므로 넉넉히 기다린다 */
async function waitForHub(page) {
  const home = page.getByTestId('agent-hub-overview')
  const back = page.getByTestId('agent-hub').getByRole('button', { name: 'Back to Agent Hub', exact: true })
  await expect(home.or(back).first()).toBeVisible({ timeout: 30000 })
  return home.isVisible()
}

/** 홈의 카드 하나를 보이게 한다 - 두 줄이 넘는 묶음은 접혀 있어(D769) 뒤의 카드는 아래 화살표를 눌러야 선다. `list` 는 `agent-list` 나 `team-list` 다 */
export async function showHubCard(page, list, card) {
  const more = page.locator(`[data-testid="${list}-more"][aria-expanded="false"]`)
  await expect(card.or(more).first()).toBeVisible({ timeout: 15_000 })
  if (!(await card.isVisible())) await more.click()
}

/** 홈의 그 에이전트 카드를 연다(D708) - 다른 보기가 열려 있으면 홈으로 먼저 돌아간다. 기본 에이전트는 홈에 카드가 없다(D769) - `openBaseAgent` 가 연다 */
export async function openAgentCard(page, id) {
  await backToHub(page)
  const card = page.getByTestId(`agent-open-${id}`)
  await showHubCard(page, 'agent-list', card)
  await card.click()
}

/**
 * 기본 에이전트(로스터의 `agent_class: 'base'` - Claude Code · Codex 따위 하네스의 기본 등록)의 상세를 연다(D769) - 홈에 카드가 없고 Providers 가
 * 유일한 길이다. 왼쪽 줄은 저마다 대표하는 에이전트의 id 를 들고 있어(`data-agent-id`) 구독의 줄(`sub-<구독>`)이든 구독이 없는 등록의 줄(`other-agent-<id>`)이든
 * id 하나로 찾는다. 구독이면 그 계정의 ⋯(D884), 그 밖은 상세 끝의 `Agent page` 다. 제 줄이 없는 등록 - 같은 CLI 의 둘째 계정과 제 키 안에 서는 API 에이전트 - 은
 * 그 화면의 스펙이 연다.
 */
export async function openBaseAgent(page, id) {
  await backToHub(page)
  await page.getByTestId('agent-hub-connect-open').click()
  const setup = page.getByTestId('agent-hub-setup')
  const row = setup.getByTestId('connect-list').locator(`[data-agent-id="${id}"] [data-list-row-trigger]`)
  await expect(row).toBeVisible({ timeout: 15_000 })               // 목록은 설치 표와 등록의 상태를 읽은 만큼 위에서부터 선다
  await row.click()
  const account = setup.getByTestId('connect-detail').getByTestId(`connect-account-${id}`)
  const link = setup.getByTestId('connect-detail').getByRole('button', { name: /^Open agent page for / })
  await expect(account.or(link).first()).toBeVisible()
  if (await account.count()) await (await openAccountActions(setup, id)).getByRole('menuitem', { name: 'Open agent page' }).click()
  else await link.click()
  await expect(page.getByTestId('agent-detail')).toBeVisible()
}

/** 에이전트의 상세를 연다 - 기본 에이전트는 Providers 로(D769), 그 밖은 홈의 그 카드로(D708). `agent` 는 로스터 응답의 줄 하나다 */
export async function openAgentPage(page, agent) {
  if (agent.agent_class === 'base' && agent.specialized !== true) { await openBaseAgent(page, agent.id); return }
  await openAgentCard(page, agent.id)
  await expect(page.getByTestId('agent-detail')).toBeVisible()
}

export const teamRow = (page, id) => page.locator(`[data-testid="team-row"][data-team-id="${id}"]`)

export async function selectTeam(page, id) {
  await backToHub(page)
  if (id === '__home__') return
  const row = teamRow(page, id)
  await showHubCard(page, 'team-list', row)
  await row.locator('[data-list-row-trigger]').click()
}

// 목록 줄의 메뉴 항목. 도우미를 부르는 기존 시험의 동작 이름도 받는다.
const MORE_ITEMS = {
  Edit: 'Customize workflow in Studio',
  Run: 'Run with team…',
  Rename: 'Rename…', 'Rename…': 'Rename…',
  Duplicate: 'Duplicate', 'Duplicate…': 'Duplicate', 'Duplicate as a new agent team': 'Duplicate',
  'Move to group': 'Move to group…', 'Move to group…': 'Move to group…', 'Move to group (folder)': 'Move to group…',
  'Export agent team': 'Export team',
  Delete: 'Delete team', 'Delete…': 'Delete team',
}

/** 팀 줄을 열거나 줄 메뉴의 동작을 호출한다. */
export async function teamAction(page, name, label) {
  await backToHub(page)
  const row = page.getByTestId('team-row').filter({ hasText: name }).first()
  const button = row.locator('[data-list-row-trigger]')
  await showHubCard(page, 'team-list', button)
  await expect(button).toBeVisible({ timeout: 10000 })
  if (label === 'Open') { await button.click(); return }
  if (label === 'Run') {
    await button.click()
    await page.getByTestId('team-detail').getByRole('button', { name: 'Run with team', exact: true }).click()
    return
  }
  const item = MORE_ITEMS[label]
  if (!item) throw new Error(`teamAction: no team action named ${label}`)
  await button.scrollIntoViewIfNeeded()
  await button.click({ button: 'right' })
  await page.getByTestId('context-menu').getByRole('menuitem', { name: item, exact: true }).click()
}

/** Settings › Memory — 옛 Memory 탭. Settings 창 안의 그 절을 돌려준다. 칸은 레일의 톱니로 연다 - 계정 메뉴는 누가 로그인했을 때만 있다(D710) */
export async function openSettingsMemory(page) {
  await railItem(page, 'Settings').click()
  // D670 - Settings 는 절마다 따로 보인다. Memory 절을 고른다
  await page.getByTestId('settings-nav-memory').click()
  const section = page.getByRole('dialog', { name: 'Settings' }).getByTestId('settings-memory')
  await expect(section).toBeVisible()
  return section
}

/** Settings › Memory 에서 Search memories 또는 Knowledge graph 단추로 기억 브라우저 모달을 연다 */
export async function openSettingsMemoryBrowser(page, mode = 'search') {
  const section = await openSettingsMemory(page)
  const trigger = mode === 'graph' ? 'memory-open-graph' : 'memory-open-search'
  await section.getByTestId(trigger).click()
  const modal = page.getByTestId('memory-browser-modal')
  await expect(modal).toBeVisible()
  return modal
}

/** Agent Hub 머리의 Studio 단추로 Studio 를 연다(D769 - ⋯ 메뉴의 항목이 아니라 늘 보이는 단추다). Agent Hub 의 홈에 있어야 한다. Studio 를 돌려준다 */
export async function openStudio(page) {
  await page.getByTestId('agent-hub-studio').click()
  const studio = page.getByTestId('builder-studio')
  await expect(studio).toBeVisible()
  return studio
}

/** Studio 를 열고 빈 워크플로를 만든다 */
export async function chooseNewWorkflow(page) {
  const studio = await openStudio(page)
  await studio.getByTestId('workflow-new').click()
}

/** Agent Hub 머리 ⋯ 메뉴에서 `Import team…` 를 고른다 - 파일 고르기를 연다(`filechooser` 사건) */
export async function chooseImportAgentTeam(page) {
  await page.getByTestId('agents-more').click()
  await page.getByTestId('agents-team-import').click()
}

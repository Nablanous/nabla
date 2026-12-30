// D888 - 여기 화면부터 Chat이 받는 자리까지. 실제 두 앱과 릴레이는 test_away_agents.py가 잰다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { openAgents } from './agentsTab.js'
import { FANOUT_TEAM, stubPictures, stubTeams } from './agentHubFixtures.js'
import { engineViewsReady, runtimeCalls, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { LAPTOP, twoComputers } from './otherComputerFixture.js'
import { drawn } from './pictures.js'

const agent = { id: 'reviewer', name: 'Reviewer', description: 'Reviews changes', model: 'gpt-5.4', effort: 'high', enabled: true, inChat: true,
  harness_id: 'codex', picture: { icon: 'compass', color: 'pink', head: 'helmet' } }
const hub = {
  agents: [agent, { ...agent, id: 'writer', name: 'Writer', enabled: false, inChat: false, picture: { icon: 'pen', color: 'blue' } }],
  teams: [{ name: 'Review team', members: [{ agent: 'reviewer' }, { agent: 'writer' }] }],
}
const signedOut = { installed: true, logged_in: false, readiness: { state: 'offline' } }
const withStatus = {
  ...hub,
  agents: [
    { ...agent, status: signedOut },
    { ...hub.agents[1], status: signedOut, busy: true },
    { ...agent, id: 'researcher', name: 'Researcher', picture: { icon: 'research', color: 'teal', head: 'antenna' },
      status: { key: 'missing', readiness: { state: 'offline' } } },
    { ...agent, id: 'translator', name: 'Translator', picture: { icon: 'globe', color: 'amber', head: 'cat' }, status: signedOut, busy: true },
  ],
}
const card = (page, id) => page.getByTestId(`agent-row-${id}`)
const trigger = (page) => page.getByTestId('agent-hub-host-selector-trigger')
async function pick(page, id = LAPTOP.device_id) {
  await trigger(page).click()
  await page.getByTestId(`agent-hub-host-selector-option-${id}`).getByRole('option').click()
}
async function start(page, { answer = () => ({ json: hub }), devices, theme } = {}) {
  await twoComputers(page, { devices })
  await stubEngineChat(page)
  await stubEngineAgents(page)
  await stubTeams(page, [FANOUT_TEAM])
  if (theme) await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    return route.fulfill({ response, json: { ...await response.json(), theme } })
  })
  await page.route('**/api/computers/*/api/agent-hub', async (route) => {
    expect(route.request().method()).toBe('GET')
    await route.fulfill(await answer(route.request().url()))
  })
  await openAgents(page)
}
async function shot(page, name) {
  const pictures = process.env.NABLA_HUB_SHOTS
  if (pictures) await page.screenshot({ path: join(pictures, name + '.png'), animations: 'disabled' })
}

test('picking a computer changes both lists and Chat opens that agent there', async ({ page }) => {
  await stubPictures(page, { reviewer: { icon: 'review', color: 'blue', head: 'twin' } })
  await start(page)
  await expect(page.getByTestId('team-list')).toContainText('Daily digest')
  await trigger(page).press('Enter')
  await page.getByTestId('agent-hub-host-selector-option-dev_laptop').getByRole('option').press('Enter')
  await expect(trigger(page)).toBeFocused()
  await expect(trigger(page)).toHaveText('Laptop')
  await expect(page.getByTestId('agent-row-reviewer').locator('.bot-face')).toHaveAttribute('data-face', agent.picture.icon + ' ' + agent.picture.color)
  await expect(page.getByTestId('agent-list')).toContainText('Reviewer')
  // 0.7.8 응답에는 상태가 없다.
  await expect(card(page, 'reviewer').getByTestId('hub-card-subtitle')).toHaveText('GPT-5.4')
  await expect(card(page, 'reviewer').getByTestId('hub-card-state')).toHaveCount(0)
  await expect(card(page, 'writer')).toContainText('Off')
  await expect(page.getByTestId('team-list')).toHaveText('Review team')
  for (const id of ['agents-add', 'agents-more', 'teams-group-add', 'personal-agents', 'ready-teams']) await expect(page.getByTestId(id)).toHaveCount(0)
  await page.getByTestId('team-open').click()
  const detail = page.getByRole('dialog')
  await expect(detail).toContainText('Reviewer')
  await expect(detail).toContainText('Writer')
  await page.keyboard.press('Escape')
  await page.getByTestId('agent-open-writer').click()
  await expect(detail).toContainText('Change it on Laptop')
  await expect(detail.getByRole('button', { name: 'Chat' })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.getByTestId('agent-open-reviewer').press('Enter')
  await expect(detail).toContainText('Reviews changes')
  await expect(detail).toContainText('Change it on Laptop')
  await detail.getByRole('button', { name: 'Chat' }).press('Enter')
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openAgent')).toEqual([{ agentId: 'reviewer', environmentId: 'env-laptop' }])
})

test('two agents with one name are told apart by their id', async ({ page }) => {
  await start(page, { answer: () => ({ json: { ...hub, agents: [...hub.agents, { ...agent, id: 'reviewer_two' }] } }) })
  await pick(page)
  const detail = page.getByRole('dialog')
  for (const id of ['reviewer', 'reviewer_two']) {
    await page.getByTestId(`agent-open-${id}`).click()
    await expect(detail.getByText(id, { exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
  }
  await page.getByTestId('agent-open-writer').click()
  await expect(detail).toContainText('Writer')
  await expect(detail.getByText('writer', { exact: true })).toHaveCount(0)
})

test('invalid status fields leave the rest of the Hub usable', async ({ page }) => {
  const agents = [
    { ...agent, status: { ...signedOut, duplicate_of: 'false', readiness: { state: 'offline', reason_code: { toString: 1 } } } },
    { ...agent, id: 'writer', name: 'Writer', status: { installed: 'false', logged_in: 'false', readiness: { state: ['offline'] } } },
    { ...agent, id: 'editor', name: 'Editor', status: { ...signedOut, duplicate_of: true } },
  ]
  await start(page, { answer: () => ({ json: { ...hub, agents } }) })
  await pick(page)
  await expect(card(page, 'reviewer').getByTestId('hub-card-state')).toHaveText('Signed out')
  await expect(card(page, 'writer').getByTestId('hub-card-subtitle')).toHaveText('GPT-5.4')
  await expect(card(page, 'editor').getByTestId('hub-card-state')).toHaveText('Already connected')
  await page.getByTestId('agent-open-reviewer').press('Enter')
  await expect(page.getByRole('dialog').getByText('Signed out')).toBeVisible()
})

test('card and open details follow approval and work on the next read', async ({ page }) => {
  let row = { ...agent, status: signedOut, busy: true, waiting: true }
  await start(page, { answer: () => ({ json: { agents: [row], teams: [] } }) })
  await pick(page)
  const reviewer = card(page, 'reviewer')
  const detail = page.getByRole('dialog')
  const refresh = async (changes) => {
    row = { ...row, ...changes }
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  }
  await expect(reviewer.getByTestId('hub-card-state')).toHaveText('Needs approval')
  await page.getByTestId('agent-open-reviewer').press('Enter')
  await expect(detail.getByText('Needs approval')).toBeVisible()
  await refresh({ waiting: false })
  await expect(detail.getByText('Working')).toBeVisible()
  await expect(reviewer.getByTestId('hub-card-state')).toHaveText('Working')
  await refresh({ busy: false })
  await expect(detail.getByText('Signed out')).toBeVisible()
  await expect(reviewer.getByTestId('hub-card-state')).toHaveText('Signed out')
  await refresh({ status: { ...signedOut, snapshot: { auth: { source: 'endpoint_key' } } } })
  await expect(detail.getByText('Key missing')).toBeVisible()
  await expect(reviewer.getByTestId('hub-card-state')).toHaveText('Key missing')
  await refresh({ status: {} })
  await expect(detail.getByText('Key missing')).toHaveCount(0)
  await expect(reviewer.getByTestId('hub-card-subtitle')).toHaveText('GPT-5.4')
  await expect(reviewer.getByTestId('hub-card-state')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('agent-open-reviewer')).toBeFocused()
})

for (const theme of ['light', 'dark']) {
  test(`the hub starts here whatever computer Chat runs on, then shows the picked one in ${theme}`, async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('nabla.connect.selectedHostId', 'dev_laptop'))
    await start(page, { theme, answer: () => ({ json: withStatus }) })
    await expect(trigger(page)).toHaveText('Office PC')
    await expect(page.getByTestId('agents-add')).toBeVisible()
    await expect(page.getByTestId('team-list')).toContainText('Daily digest')
    await pick(page)
    await expect(trigger(page)).toHaveText('Laptop')
    expect(await page.evaluate(() => localStorage.getItem('nabla.connect.selectedHostId'))).toBe('dev_laptop')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.getByTestId('team-list')).toHaveText('Review team')
    for (const [id, word] of Object.entries({ reviewer: 'Signed out', writer: 'Off', researcher: 'Key missing', translator: 'Working' })) {
      await expect(card(page, id).getByTestId('hub-card-state')).toHaveText(word)
      await expect(card(page, id).getByTestId('hub-card-subtitle')).toHaveCount(0)
    }
    for (const width of [1360, 390]) {
      await page.setViewportSize({ width, height: 844 })
      await drawn(page)
      await page.mouse.move(0, 0)
      await shot(page, `hub-${width}-${theme}`)
      await expect(page.getByTestId('agent-open-reviewer')).toBeInViewport()
      await page.getByTestId('agent-open-researcher').press('Enter')
      await expect(page.getByRole('dialog').getByText('Key missing')).toBeVisible()
      await drawn(page)
      await shot(page, `detail-${width}-${theme}`)
      await page.keyboard.press('Escape')
    }
    await pick(page, 'dev_self')
    await expect(trigger(page)).toHaveText('Office PC')
    await expect(page.getByTestId('team-list')).toContainText('Daily digest')
  })
}

test('a slow reply cannot replace a later choice, and local tabs always name this computer', async ({ page }) => {
  let release
  const slow = new Promise((resolve) => { release = resolve })
  const desktop = { ...LAPTOP, name: 'Desktop', device_id: 'dev_desktop', engine_environment_id: 'env-desktop' }
  await start(page, { devices: [LAPTOP, desktop], answer: (url) => url.includes('dev_laptop') ? slow : { json: { agents: [], teams: [] } } })
  const pending = page.waitForResponse('**/api/computers/dev_laptop/api/agent-hub')
  await pick(page)
  await expect(page.getByTestId('agents-loading')).toBeVisible()
  await expect(page.getByTestId('team-list')).toHaveCount(0)
  await shot(page, 'loading')
  await pick(page, desktop.device_id)
  await expect(page.getByText('No teams yet', { exact: true })).toBeVisible()
  release({ json: hub })
  await pending
  await expect(trigger(page)).toHaveText('Desktop')
  await expect(page.getByTestId('agent-row-reviewer')).toHaveCount(0)
  await shot(page, 'empty')
  for (const name of ['Routines', 'Workspace']) {
    await page.locator('aside').getByRole('button', { name, exact: true }).click()
    await expect(page.getByTestId(name.toLowerCase() + '-host-selector-trigger')).toHaveText('Office PC')
  }
})

test('offline, older versions and a revoked approval clear both lists and retry there', async ({ page }) => {
  let response = { status: 503, json: { code: 'computer_offline', detail: 'That computer is off or not connected' } }
  await start(page, { answer: () => response })
  await pick(page)
  const error = page.getByTestId('other-hub-error')
  await expect(error).toContainText('That computer is off or not connected')
  await expect(page.getByTestId('team-list')).toHaveCount(0)
  await shot(page, 'offline')
  response = { status: 409, json: { code: 'update_needed', detail: 'Update Nabla on that computer to do this from here' } }
  await error.getByRole('button', { name: 'Retry' }).click()
  await expect(error).toContainText('Update Nabla')
  await page.setViewportSize({ width: 390, height: 844 })
  await shot(page, 'older')
  const longName = '배포 전 마지막 검토와 보고를 담당하는 에이전트'.repeat(4)
  response = { json: { ...hub, agents: [{ ...agent, name: longName, description: longName, status: signedOut }] } }
  await error.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByTestId('agent-open-reviewer')).toHaveAccessibleName(longName)
  await page.getByTestId('agent-hub-search').click()
  await page.getByTestId('agent-hub-search-input').fill('배포')
  await expect(page.getByTestId('team-list')).toHaveCount(0)
  await page.getByTestId('agent-open-reviewer').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('button', { name: 'Chat' })).toBeInViewport()
  await drawn(page)
  await shot(page, 'long')
  response = { status: 403, json: { code: 'client_not_approved', detail: 'This device is not approved on the other computer' } }
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(error.getByRole('button', { name: 'Connect' })).toBeVisible()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByTestId('agent-list')).toHaveCount(0)
  await expect(page.getByTestId('team-list')).toHaveCount(0)
})

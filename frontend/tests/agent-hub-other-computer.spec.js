// D888 · D923 - 다른 컴퓨터의 Agent Hub 목록과 에이전트 상세 카드. 실제 두 앱과 릴레이는 test_away_agents.py 가 잰다.
import { mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test, expect } from './nablaTest.js'
import { openAgents } from './agentsTab.js'
import { FANOUT_TEAM, stubPictures, stubTeams } from './agentHubFixtures.js'
import { engineViewsReady, runtimeCalls, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { LAPTOP, twoComputers } from './otherComputerFixture.js'
import { drawn } from './pictures.js'

const SHOTS = join(dirname(fileURLToPath(import.meta.url)), '..', 'test-results')
const D923_SHOTS = join(SHOTS, 'd923')
const PROVIDERS_SHOTS = join(SHOTS, 'other-providers')

const agent = {
  id: 'reviewer', name: 'Reviewer', description: 'Reviews changes', model: 'gpt-5.4', effort: 'high',
  enabled: true, inChat: true, harness_id: 'codex', picture: { icon: 'compass', color: 'pink', head: 'helmet' },
}
const hub = {
  agents: [agent, { ...agent, id: 'writer', name: 'Writer', enabled: false, inChat: false, picture: { icon: 'pen', color: 'blue' } }],
  teams: [{ name: 'Review team', members: [{ agent: 'reviewer' }, { agent: 'writer' }] }],
}
const remoteModels = [
  {
    id: 'codex', interface: 'cli', provider: 'openai',
    submodels: ['gpt-5.4', 'gpt-5.5'],
    submodel_labels: { 'gpt-5.4': 'GPT-5.4', 'gpt-5.5': 'GPT-5.5' },
    efforts: ['low', 'medium', 'high'],
  },
]
const detailFor = (row, extra = {}) => ({
  agent: { ...row, editable: extra.editable ?? true },
  version: extra.version ?? 'ver-1',
  instructions: extra.instructions ?? { text: 'Review every diff carefully.\nCall out risky changes first.', blocked: [] },
  model: extra.model ?? { id: 'codex', submodel: row.model || 'gpt-5.4', effort: row.effort || 'high' },
  skills: extra.skills ?? [{ id: 'review_code', name: 'Review code', description: 'Check diffs carefully' }],
  skill_choices: extra.skill_choices ?? [
    { id: 'review_code', name: 'Review code', description: 'Check diffs carefully' },
    { id: 'write_docs', name: 'Write docs', description: 'Draft clear guides' },
  ],
  tools: extra.tools ?? [{ id: 'part-id', name: 'Part id', description: 'Read the part id' }],
  apps: extra.apps ?? [{ id: 'github', name: 'GitHub' }],
  teams: extra.teams ?? [{ id: 'review_team', name: 'Review team' }],
  routines: extra.routines ?? [{ id: 'nightly', name: 'Nightly check', enabled: true }],
  permission: extra.permission !== undefined ? extra.permission : 'edits',
})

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

async function start(page, { answer = () => ({ json: hub }), detailAnswer = null, modelsAnswer = () => ({ json: { models: remoteModels } }), capabilityAnswer = null, devices, theme } = {}) {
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
  await page.route('**/api/computers/*/api/agent-hub/agents/*', async (route) => {
    expect(route.request().method()).toBe('GET')
    const id = route.request().url().split('/').pop()
    if (detailAnswer) {
      await route.fulfill(await detailAnswer(id, route.request().url()))
      return
    }
    const list = await answer(route.request().url())
    const row = (list.json?.agents || []).find((one) => one.id === id)
    if (!row) {
      await route.fulfill({ status: 404, json: { detail: 'Agent not found' } })
      return
    }
    await route.fulfill({ json: detailFor(row) })
  })
  await page.route('**/api/computers/*/api/chat-cards/models', async (route) => {
    expect(route.request().method()).toBe('GET')
    await route.fulfill(await modelsAnswer(route.request().url()))
  })
  if (capabilityAnswer) {
    await page.route('**/api/computers/*/api/chat-cards/capability', async (route) => {
      expect(route.request().method()).toBe('POST')
      await route.fulfill(await capabilityAnswer(route.request().postDataJSON()))
    })
  }
  await openAgents(page)
}

async function shot(page, name, dir = process.env.NABLA_HUB_SHOTS) {
  if (!dir) return
  mkdirSync(dir, { recursive: true })
  await page.screenshot({ path: join(dir, name + '.png'), animations: 'disabled' })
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
  await expect(card(page, 'reviewer').getByTestId('hub-card-subtitle')).toHaveText('GPT-5.4')
  await expect(card(page, 'reviewer').getByTestId('hub-card-state')).toHaveCount(0)
  await expect(card(page, 'writer')).toContainText('Off')
  await expect(page.getByTestId('team-list')).toHaveText('Review team')
  for (const id of ['agents-add', 'agents-more', 'teams-group-add', 'personal-agents', 'ready-teams']) await expect(page.getByTestId(id)).toHaveCount(0)

  // 팀은 여전히 작은 창으로 열린다.
  await page.getByTestId('team-open').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('Reviewer')
  await expect(dialog).toContainText('Writer')
  await page.keyboard.press('Escape')

  // 꺼진 에이전트 카드는 상세 화면으로 열리고 Chat 단추가 없으며 Back 으로 B 의 목록에 돌아온다.
  await page.getByTestId('agent-open-writer').click()
  const detail = page.getByTestId('agent-detail')
  await expect(detail).toContainText('Writer')
  await expect(detail.getByTestId('agent-detail-chat')).toHaveCount(0)
  await page.getByTestId('agent-detail-back').click()
  await expect(trigger(page)).toHaveText('Laptop')

  // 켜진 에이전트 카드는 상세 화면에서 Chat 으로 그 컴퓨터에 대화를 연다.
  await page.getByTestId('agent-open-reviewer').press('Enter')
  await expect(detail).toContainText('Reviews changes')
  await detail.getByTestId('agent-detail-chat').press('Enter')
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openAgent')).toEqual([{ agentId: 'reviewer', environmentId: 'env-laptop' }])
})

for (const theme of ['light', 'dark']) {
  test(`Providers opens on the computer the hub shows, and Back returns to its hub in ${theme}`, async ({ page }) => {
    await start(page, { theme })
    await expect(page.getByTestId('agent-hub-connect-open')).toBeVisible()
    await pick(page)
    await expect(card(page, 'reviewer')).toBeVisible()
    for (const id of ['agent-hub-studio', 'agents-add', 'agents-more']) await expect(page.getByTestId(id)).toHaveCount(0)
    await shot(page, `hub-${theme}`, PROVIDERS_SHOTS)
    await page.getByTestId('agent-hub-connect-open').press('Enter')

    // 그 컴퓨터의 계정이 곧바로 서고, 이 PC 의 목록은 보이지 않는다.
    const providers = page.getByTestId('agent-hub-setup')
    await expect(providers.getByTestId('providers-computer-trigger')).toHaveText('Laptop')
    await expect(providers.getByTestId('other-computer').locator('.provider-pick')).toHaveText([/Claude/, /ChatGPT.*Account signed out/, /Kimi Code.*Off/, /OpenCode.*Signed out/])
    await expect(page.getByTestId('agent-hub-connect')).toBeHidden()
    await shot(page, `providers-${theme}`, PROVIDERS_SHOTS)

    await page.getByTestId('agent-hub-setup-back').press('Enter')
    await expect(trigger(page)).toHaveText('Laptop')
    await expect(card(page, 'reviewer')).toBeVisible()
    await expect(page.getByTestId('agent-hub-connect-open')).toBeFocused()

    // 이 PC 로 돌아오면 이 PC 의 것이 열린다.
    await pick(page, 'dev_self')
    await page.getByTestId('agent-hub-connect-open').click()
    await expect(providers.getByTestId('providers-computer-trigger')).toHaveText('Office PC')
    await expect(page.getByTestId('agent-hub-connect')).toBeVisible()
    await expect(page.getByTestId('other-computer')).toHaveCount(0)
  })
}

test('on a narrow window the other computer starts at its list, not inside one provider', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await start(page)
  await pick(page)
  await expect(card(page, 'reviewer')).toBeVisible()
  await shot(page, 'hub-390', PROVIDERS_SHOTS)
  await page.getByTestId('agent-hub-connect-open').click()
  await expect(page.getByTestId('connect-pick-codex')).toBeVisible()
  await expect(page.getByTestId('other-provider')).toBeHidden()
  await shot(page, 'providers-390', PROVIDERS_SHOTS)
})

test('agent card shows instructions, skills, tools, apps, teams, routines, permission and saves via preview then apply', async ({ page }) => {
  let current = detailFor(agent)
  const sent = []
  let detailReads = 0
  await start(page, {
    detailAnswer: () => {
      detailReads += 1
      return { json: current }
    },
    capabilityAnswer: (body) => {
      sent.push(body)
      const change = body.changes[0]
      if (body.action === 'preview') {
        return { json: { status: 'preview', rows: [{ id: change.id, action: 'edit', status: 'ready', version: `seen-${sent.length}`, agentVersion: current.version }] } }
      }
      if (change.instructions !== undefined) current = { ...current, version: `ver-${sent.length}`, instructions: { text: change.instructions, blocked: [] } }
      if (change.name !== undefined || change.description !== undefined) {
        current = {
          ...current,
          version: `ver-${sent.length}`,
          agent: { ...current.agent, ...(change.name !== undefined ? { name: change.name } : {}), ...(change.description !== undefined ? { description: change.description } : {}) },
        }
      }
      if (change.model !== undefined) {
        current = { ...current, version: `ver-${sent.length}`, agent: { ...current.agent, model: change.model }, model: { ...current.model, submodel: change.model } }
      }
      if (change.skills !== undefined) {
        const byId = Object.fromEntries(current.skill_choices.map((s) => [s.id, s]))
        current = { ...current, version: `ver-${sent.length}`, skills: change.skills.map((id) => byId[id] || { id, name: id, description: '' }) }
      }
      return { json: { status: 'applied', agentId: change.id, rows: [{ id: change.id, action: 'edit', status: 'saved' }] } }
    },
  })
  await pick(page)
  await page.getByTestId('agent-open-reviewer').click()

  const detail = page.getByTestId('agent-detail')
  await expect(detail.getByTestId('other-agent-host')).toHaveText('On Laptop')
  await expect(detail.getByTestId('agent-apps-bar')).toContainText('GitHub')
  await expect(detail.getByTestId('agent-skills')).toContainText('Review code')
  await expect(detail.getByTestId('agent-tools')).toContainText('Part id')
  await expect(detail.getByTestId('agent-default-model')).toHaveValue('gpt-5.4')
  await expect(detail.getByTestId('agent-default-effort')).toHaveValue('high')
  await expect(detail.getByTestId('agent-system-prompt-input')).toHaveValue('Review every diff carefully.\nCall out risky changes first.')
  await expect(detail.getByTestId('agent-permission')).toContainText('Auto-accept edits')
  await expect(detail.getByTestId('agent-teams')).toContainText('Review team')
  await expect(detail.getByTestId('agent-routines')).toContainText('Nightly check')

  // 지시문을 고치면 Saves on Laptop 이 서고, 저장하지 않고 Back 을 누르면 확인 창이 막는다.
  await detail.getByTestId('agent-system-prompt-input').fill('Check every edge case.')
  await expect(detail.getByTestId('agent-system-prompt-save-note')).toHaveText('Saves on Laptop')
  await page.getByTestId('agent-detail-back').click()
  await expect(page.getByRole('dialog')).toContainText('Discard unsaved changes?')
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
  await expect(detail.getByTestId('agent-system-prompt-input')).toHaveValue('Check every edge case.')

  // Save 를 누르면 preview 뒤 그 version 으로 accept 가 간다.
  await detail.getByTestId('agent-system-prompt-save').click()
  await expect(detail.getByTestId('agent-system-prompt-status')).toHaveText('Saved')
  expect(sent.slice(0, 2).map((b) => [b.type, b.action, b.changes[0].instructions])).toEqual([
    ['agent_changes', 'preview', 'Check every edge case.'],
    ['agent_changes', 'accept', 'Check every edge case.'],
  ])
  expect(sent[1].versions).toEqual({ reviewer: 'seen-1' })

  // 이름 · 설명과 모델 · 스킬도 같은 길로 저장한다.
  await detail.getByTestId('edit-agent-name').click()
  await expect(detail.getByTestId('other-agent-saves-on')).toHaveText('Saves on Laptop')
  await detail.getByLabel('Agent name').fill('Code Reviewer')
  await detail.getByTestId('save-agent-name').click()
  await expect(detail.getByTestId('edit-agent-name')).toContainText('Code Reviewer')

  await detail.getByTestId('agent-default-model').selectOption('gpt-5.5')
  await expect(detail.getByTestId('agent-default-model')).toHaveValue('gpt-5.5')

  await detail.getByRole('button', { name: 'Add skill' }).click()
  await page.getByTestId('pick-skill-write_docs').click()
  await expect(detail.getByTestId('agent-skills')).toContainText('Write docs')

  // 다른 컴퓨터의 글은 localStorage · sessionStorage 에 적지 않는다.
  const leaked = await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]).includes('Check every edge case'))
  expect(leaked).toBe(false)

  // 돌아갔다 다시 열면 메모리 캐시로 곧바로 서고 뒤에서 다시 읽는다.
  const beforeReopen = detailReads
  await page.getByTestId('agent-detail-back').click()
  await page.getByTestId('agent-open-reviewer').click()
  await expect(detail.getByTestId('agent-system-prompt-input')).toHaveValue('Check every edge case.')
  await expect.poll(() => detailReads).toBeGreaterThan(beforeReopen)
})

test('a changed version on the other computer says so, reloads, and keeps what the person typed', async ({ page }) => {
  let version = 'ver-1'
  let serverInstructions = 'Original instructions.'
  const actions = []
  await start(page, {
    detailAnswer: () => ({
      json: detailFor(agent, { version, instructions: { text: serverInstructions, blocked: [] } }),
    }),
    capabilityAnswer: (body) => {
      actions.push(body.action)
      if (body.action === 'preview') {
        // 첫 저장 때 B 에서 이미 ver-2 로 바뀐 상태다.
        if (version === 'ver-1') {
          version = 'ver-2'
          serverInstructions = 'Edited on Laptop.'
        }
        return {
          json: {
            status: 'preview',
            rows: [{ id: 'reviewer', action: 'edit', status: 'ready', version: `seen-${version}`, agentVersion: version }],
          },
        }
      }
      serverInstructions = body.changes[0].instructions
      version = 'ver-3'
      return { json: { status: 'applied', agentId: 'reviewer', rows: [{ id: 'reviewer', action: 'edit', status: 'saved' }] } }
    },
  })
  await pick(page)
  await page.getByTestId('agent-open-reviewer').click()
  const input = page.getByTestId('agent-system-prompt-input')
  await expect(input).toHaveValue('Original instructions.')

  await input.fill('My typed draft that must stay.')
  await page.getByTestId('agent-system-prompt-save').click()
  await expect(page.getByTestId('other-agent-conflict')).toContainText('Changed on Laptop')
  await expect(input).toHaveValue('My typed draft that must stay.')
  expect(actions).toEqual(['preview'])

  // 새 판을 다시 읽었으므로 한 번 더 Save 하면 적용된다.
  await page.getByTestId('agent-system-prompt-save').click()
  await expect(page.getByTestId('agent-system-prompt-status')).toHaveText('Saved')
  expect(actions).toEqual(['preview', 'preview', 'accept'])
})

test('built-in or assistant agents are read-only and empty groups are left out', async ({ page }) => {
  const helper = { id: 'del', name: 'Del', description: 'Designs teams', model: 'claude-opus-5-6', effort: '', enabled: true, inChat: true, harness_id: '' }
  await start(page, {
    answer: () => ({ json: { agents: [helper], teams: [] } }),
    detailAnswer: () => ({
      json: detailFor(helper, {
        editable: false,
        version: '',
        instructions: { text: 'Help design teams.', blocked: [] },
        model: { id: '', submodel: 'claude-opus-5-6', effort: '' },
        skills: [],
        skill_choices: [],
        tools: [],
        apps: [],
        teams: [],
        routines: [],
        permission: 'plan',
      }),
    }),
  })
  await pick(page)
  await page.getByTestId('agent-open-del').click()
  const detail = page.getByTestId('agent-detail')
  await expect(detail).toContainText('Del')
  await expect(detail.getByTestId('edit-agent-name')).toHaveCount(0)
  await expect(detail.getByTestId('agent-equipment')).toHaveCount(0)
  await expect(detail.getByTestId('agent-default-model')).toHaveCount(0)
  await expect(detail.getByTestId('agent-system-prompt-input')).toHaveCount(0)
  await expect(detail.getByTestId('agent-system-prompt-text')).toHaveText('Help design teams.')
  await expect(detail.getByTestId('agent-permission')).toContainText('Plan')
  await expect(detail.getByTestId('agent-teams')).toHaveCount(0)
  await expect(detail.getByTestId('agent-routines')).toHaveCount(0)
})

test('an older Nabla on the other computer keeps the small window and says Update Nabla on <B>', async ({ page }) => {
  await start(page, {
    detailAnswer: () => ({ status: 403, json: { detail: 'Do this on that computer' } }),
  })
  await pick(page)
  await page.getByTestId('agent-open-reviewer').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('Reviewer')
  await expect(dialog).toContainText('Reviews changes')
  await expect(dialog).toContainText('Update Nabla on Laptop')
  await expect(dialog.getByRole('button', { name: 'Chat' })).toBeVisible()
  await page.keyboard.press('Escape')
})

test('two agents with one name are told apart by their id', async ({ page }) => {
  await start(page, { answer: () => ({ json: { ...hub, agents: [...hub.agents, { ...agent, id: 'reviewer_two' }] } }) })
  await pick(page)
  for (const id of ['reviewer', 'reviewer_two']) {
    await page.getByTestId(`agent-open-${id}`).click()
    await expect(page.getByTestId('other-agent-id')).toHaveText(id)
    await page.getByTestId('agent-detail-back').click()
  }
  await page.getByTestId('agent-open-writer').click()
  await expect(page.getByTestId('agent-detail')).toContainText('Writer')
  await expect(page.getByTestId('other-agent-id')).toHaveCount(0)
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
  await expect(page.getByTestId('agent-detail').getByText('Signed out')).toBeVisible()
})

test('card and open details follow approval and work on the next read', async ({ page }) => {
  let row = { ...agent, status: signedOut, busy: true, waiting: true }
  await start(page, { answer: () => ({ json: { agents: [row], teams: [] } }) })
  await pick(page)
  const reviewer = card(page, 'reviewer')
  const detail = page.getByTestId('agent-detail')
  const refresh = async (changes) => {
    row = { ...row, ...changes }
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  }
  await expect(reviewer.getByTestId('hub-card-state')).toHaveText('Needs approval')
  await page.getByTestId('agent-open-reviewer').press('Enter')
  await expect(detail.getByText('Needs approval')).toBeVisible()
  await refresh({ waiting: false })
  await expect(detail.getByText('Working')).toBeVisible()
  await refresh({ busy: false })
  await expect(detail.getByText('Signed out')).toBeVisible()
  await refresh({ status: { ...signedOut, snapshot: { auth: { source: 'endpoint_key' } } } })
  await expect(detail.getByText('Key missing')).toBeVisible()
  await refresh({ status: {} })
  await expect(detail.getByText('Key missing')).toHaveCount(0)
  await page.getByTestId('agent-detail-back').click()
  await expect(reviewer.getByTestId('hub-card-subtitle')).toHaveText('GPT-5.4')
  await expect(reviewer.getByTestId('hub-card-state')).toHaveCount(0)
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
    await page.getByTestId('agent-open-reviewer').click()
    await expect(page.getByTestId('agent-detail')).toContainText('Review every diff carefully.')
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 844 })
      await drawn(page)
      await page.mouse.move(0, 0)
      await shot(page, `other-agent-${width}-${theme}`, D923_SHOTS)
    }
    if (theme === 'light') {
      await page.setViewportSize({ width: 1280, height: 844 })
      await page.getByTestId('agent-detail').evaluate((el) => { el.scrollTop = el.scrollHeight })
      await drawn(page)
      await shot(page, 'other-agent-1280-light-bottom', D923_SHOTS)
    }
    await page.setViewportSize({ width: 1280, height: 844 })
    await page.getByTestId('agent-detail-back').click()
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
  await pick(page, desktop.device_id)
  await expect(page.getByText('No teams yet', { exact: true })).toBeVisible()
  release({ json: hub })
  await pending
  await expect(trigger(page)).toHaveText('Desktop')
  await expect(page.getByTestId('agent-row-reviewer')).toHaveCount(0)
  for (const name of ['Routines', 'Workspace']) {
    await page.locator('aside').getByRole('button', { name, exact: true }).click()
    await expect(page.getByTestId(name.toLowerCase() + '-host-selector-trigger')).toHaveText('Office PC')
  }
})

test('offline, older versions and a revoked approval clear lists and show awayDoor words on detail too', async ({ page }) => {
  let response = { status: 503, json: { code: 'computer_offline', detail: 'That computer is off or not connected' } }
  let detailResponse = { status: 503, json: { code: 'computer_offline', detail: 'That computer is off or not connected' } }
  await start(page, { answer: () => response, detailAnswer: () => detailResponse })
  await pick(page)
  const error = page.getByTestId('other-hub-error')
  await expect(error).toContainText('That computer is off or not connected')
  await expect(page.getByTestId('team-list')).toHaveCount(0)
  response = { status: 409, json: { code: 'update_needed', detail: 'Update Nabla on that computer to do this from here' } }
  await error.getByRole('button', { name: 'Retry' }).click()
  await expect(error).toContainText('Update Nabla')

  response = { json: hub }
  await error.getByRole('button', { name: 'Retry' }).click()
  await page.getByTestId('agent-open-reviewer').click()
  const detailErr = page.getByTestId('other-agent-error')
  await expect(detailErr).toContainText('That computer is off or not connected')
  detailResponse = { status: 403, json: { code: 'client_not_approved', detail: 'This device is not approved on the other computer' } }
  await detailErr.getByRole('button', { name: 'Retry' }).click()
  await expect(detailErr.getByRole('button', { name: 'Connect' })).toBeVisible()
})

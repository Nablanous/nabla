// 지은 앱의 대화에 실제 도구 답의 꼴을 넣는다. 엔진과 설정 요청 서버만 가짜다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { provider, stubChatEngine, thread } from './chatEngineFixture.js'
import { expectWaiting, needRows, openInbox, pickTab } from './frame.js'
import { HOME, WEB, serve, world } from './roomFixture.js'

const folder = process.env.NABLA_CHAT_SCREENSHOTS
const model = { instanceId: 'codex', model: 'gpt-6.3-astra' }
const id = 'sur_' + 'a'.repeat(32)
const weekly = {
  id: 'weekly', project_id: WEB, kind: 'routine', name: 'Weekly code review', enabled: true, runner: 'agent', owner: { agent_id: 'reviewer' },
  trigger: { kind: 'schedule', cron: '0 9 * * 1', timezone: 'Asia/Seoul' }, chat: { permission: 'ask', conversation: 'new', worktree: true },
  task: { template: "Review this week's pull requests and flag changes that need a second look." },
  limits: { runtime_seconds: 3600 }, notify: { when: 'changed' }, status: {},
}
const proposed = { ...weekly, chat: { ...weekly.chat, permission: 'auto' }, limits: { runtime_seconds: 14400 } }

const all = { permission: ['plan', 'ask', 'edits', 'auto'], runtime_seconds: [900, 1800, 3600, 7200, 14400, 28800] }

// GET 은 저장하지 않는다. 승인은 같은 선택으로 다시 지은 지문만 받는다.
async function serveSetup(page, review, { press, apply, conflict, choices = all, refuse, failOnce }) {
  const path = '/api/setup-requests/' + review.id
  const preview = (set = {}) => {
    const { permission, runtime_seconds } = set
    const { after, mark } = review
    if (Object.keys(set).some((key) => !choices[key]?.includes(set[key]))) return null
    return {
      ...review, choices: review.problem ? null : choices, asked_mark: mark,
      mark: [mark, permission, runtime_seconds].filter(Boolean).join('-') || null,
      after: { ...after,
        ...(permission && { chat: { ...after.chat, permission } }),
        ...(runtime_seconds && { limits: { ...after.limits, runtime_seconds } }),
      },
      raises: [
        ...((permission ? permission === 'auto' : review.raises.includes('permission')) ? ['permission'] : []),
        ...((runtime_seconds ? runtime_seconds > 3600 : review.raises.includes('time_limit')) ? ['time_limit'] : []),
      ],
    }
  }
  await page.route((url) => url.pathname.startsWith(path), async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET') {
      const set = Object.fromEntries(url.searchParams)
      if (set.runtime_seconds) set.runtime_seconds = Number(set.runtime_seconds)
      const next = preview(set)
      const reason = await refuse?.(set)
      if (!next || reason) return route.fulfill({ status: 422, json: { detail: reason || 'Choose another value.' } })
      return route.fulfill({ json: next })
    }
    const action = url.pathname.slice(path.length + 1)
    const body = req.postDataJSON()
    press(action, body)
    if (failOnce?.()) return route.fulfill({ status: 503, json: { detail: 'Try again' } })
    if (action === 'approve') {
      conflict?.()
      const next = preview(body.set)
      if (!next || next.mark !== body.seen) {
        return route.fulfill({ status: 409, json: { detail: 'The settings changed. Review the request again.' } })
      }
      review.after = next.after
      apply?.(next.after)
    }
    review.state = action === 'approve' ? 'applied' : 'declined'
    return route.fulfill({ json: review })
  })
}

test.use({ viewport: { width: 1360, height: 900 }, reducedMotion: 'reduce' })

async function openRequest(page, { update = false, theme = 'light', problem = null, enable = false, task, warnings, missing, projectPath } = {}) {
  const state = world({ theme, access: { authenticated: true, via: 'session' }, roster: [{ id: 'reviewer', name: 'Reviewer', harness_id: 'codex' }] })
  if (projectPath) state.projects[0].clones[0].path = projectPath
  await serve(page, state)
  const presses = []
  const change = update ? 'update' : 'create'
  const review = { id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', change, mark: problem ? null : 'shown',
    before: update ? { ...weekly, enabled: !enable } : null, after: task ? { ...proposed, task: { template: task } } : proposed,
    raises: ['permission', 'time_limit'], problem, warnings, turns_on: true }
  await serveSetup(page, review, {
    press: (action, body) => presses.push([action, body]),
    conflict: () => {
      if (update && presses.length === 1) {
        review.mark = 'refreshed'
        review.after = { ...proposed, trigger: { ...weekly.trigger, cron: '0 17 * * 5' } }
      }
    },
  })
  await page.route((url) => url.pathname === '/api/automations/routines', (route) => route.fulfill({
    json: { routines: [{ ...review.after, status: { next_run: '2027-01-04T00:00:00Z' } }] },
  }))
  const request = { id, routineId: weekly.id, kind: 'routine', change, state: 'pending', turnsOn: true }
  const step = { type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_routine_' + change, input: {}, output: { request, warnings: [] } }
  const steps = update ? [{ ...step, output: { routine: { id: weekly.id } } }, step] : [step]
  if (missing) {
    const other = 'sur_' + 'b'.repeat(32)
    steps.push({ ...step, output: { request: { ...request, id: other } } })
    await page.route((url) => url.pathname === '/api/setup-requests/' + other, async (route) => {
      await missing
      await route.fulfill({ status: 404, json: { detail: 'No such request' } })
    })
  }
  const ask = enable ? 'Turn the weekly review back on.' : update ? 'Give the weekly review Auto permission and four hours per run.' : 'Set up a code review every Monday morning and turn it on.'
  const { card, shot } = await openCard(page, { ask, steps, theme })
  if (!missing) await expect(card).toHaveAttribute('data-status', 'pending')
  return { card, presses, shot }
}

/** 한 답이 `asked` 를 켜 달라고 청하고 `saved` 를 저장했다. 승인한 것만 목록에 선다. */
async function openAnswer(page, { asked, saved, theme, options = {}, before = {}, failOnce, answer }) {
  await serve(page, world({ theme, access: { authenticated: true, via: 'session' }, roster: [{ id: 'reviewer', name: 'Reviewer', harness_id: 'codex' }] }))
  const presses = []
  const on = [...saved]
  const steps = []
  const step = (output) => steps.push({ type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_routine_' + (output.request?.change ?? 'create'), input: {}, output: { ...output, warnings: [] } })
  for (const [i, routine] of asked.entries()) {
    const request = 'sur_' + String(i + 1).repeat(32)
    const previous = options[routine.id]?.before ?? before[routine.id] ?? null
    const change = previous ? 'update' : 'create'
    const review = { id: request, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', change, mark: `${routine.id}-shown`,
      before: previous, after: routine, raises: previous ? ['permission'] : [], problem: null, turns_on: !previous?.enabled && routine.enabled }
    await serveSetup(page, review, {
      press: (action, body) => presses.push([routine.id, action, body]),
      apply: (after) => on.push(after),
      failOnce: () => routine.id === failOnce && presses.length === 1,
      ...options[routine.id],
    })
    step({ request: { id: request, routineId: routine.id, kind: 'routine', change, state: 'pending', turnsOn: review.turns_on } })
  }
  for (const routine of saved) step({ routine: { id: routine.id } })
  await page.route((url) => url.pathname === '/api/automations/routines', (route) => route.fulfill({ json: { routines: on } }))
  return { ...await openCard(page, { ask: 'Set up the weekly review and the release notes, and look at the flaky test report.', steps, theme, answer }), presses }
}

/** `answer` 는 카드 뒤에 이어지는 글이다. 있으면 옮겨 갈 대화도 하나 둔다. */
async function openCard(page, { ask, steps, theme, answer }) {
  const chat = thread('weekly-chat', 'Review schedule', { model, turns: [{ ask, steps, answer }] })
  const others = answer ? [thread('other-chat', 'Another chat', { model, turns: [{ ask: 'Hello', answer: 'Hi there.' }] })] : []
  const engine = await stubChatEngine(page, { threads: [chat, ...others], providers: [provider('codex', 'codex', 'Codex', [[model.model, 'GPT-6.3 Astra']])] })
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready')
  await page.getByText('Review schedule', { exact: true }).first().click()
  const card = page.locator('[data-nabla-routine-card="weekly"]')
  await expect(card).toHaveCount(1)
  const shot = async (name, target = card) => {
    if (!folder) return
    await page.evaluate(() => document.fonts.ready)
    await target.screenshot({ path: join(folder, `chat-${name}-${theme}.png`), animations: 'disabled' })
  }
  return { card, shot, engine, chat }
}

test('a setup answer becomes a card and sends exactly the settings the person saw', async ({ page }) => {
  const { card, presses, shot } = await openRequest(page)
  const approve = card.getByRole('button', { name: /^Approve and turn on/ })
  await expect(approve).toBeVisible()
  await shot('create')
  if (folder) {
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(approve).toBeInViewport()
    await shot('create-390')
    await page.setViewportSize({ width: 1360, height: 900 })
  }
  expect(presses).toEqual([])
  await approve.click()
  await expect(card).toHaveAttribute('data-status', 'on')
  await expect(card).toContainText('Next run')
  expect(presses).toEqual([['approve', { seen: 'shown' }]])
  await shot('applied')
})

test('the latest request replaces the saved card and a conflict requires a fresh press', async ({ page }) => {
  const { card, presses, shot } = await openRequest(page, { update: true, theme: 'dark' })
  await expect(card).toContainText('Supervised')
  await expect(card.locator('strong').first()).toHaveText('Auto')
  await shot('update')
  const approve = card.getByRole('button', { name: /^Approve:/ })
  await approve.click()
  await expect(card.getByRole('alert')).toBeVisible()
  await expect(card).toContainText('Every Friday at 17:00')
  expect(presses).toEqual([['approve', { seen: 'shown' }]])
  await expect(approve).toBeDisabled()
  await expect(card.getByRole('button', { name: /^Decline:/ })).toBeEnabled()
  await shot('conflict')
  await approve.click()
  await expect(card).toHaveAttribute('data-status', 'on')
  expect(presses).toEqual([['approve', { seen: 'shown' }], ['approve', { seen: 'refreshed' }]])
})

for (const update of [false, true]) {
  const change = update ? 'update' : 'create'
  test(`declining a ${change} request sends only the decline`, async ({ page }) => {
    const { card, presses, shot } = await openRequest(page, { update, theme: update ? 'light' : 'dark' })
    await shot(change)
    await card.getByRole('button', { name: /^Decline:/ }).click()
    await expect(page.getByText('Declined', { exact: true })).toBeVisible()
    expect(presses).toEqual([['decline', null]])
  })
}

test('turning back on shows earlier increases and the unchanged project before approval', async ({ page }) => {
  const warnings = ['Runs will be skipped while the project is paused.']
  const { card, shot, presses } = await openRequest(page, { update: true, enable: true, warnings })
  await expect(card.getByRole('button', { name: /^Approve and turn on/ })).toBeEnabled()
  await expect(card.locator('strong')).toHaveText(['Auto', '4 hours'])
  await expect(card).toContainText(`${HOME}\\web-app`)
  await expect(card).toContainText('New worktree')
  await expect(card).toContainText('Every Monday at 09:00 · Asia/Seoul')
  await expect(card.getByRole('listitem')).toHaveText(warnings)
  await shot('enable')
  expect(presses).toEqual([])
})

test('a hidden task can be declined but cannot be approved', async ({ page }) => {
  const task = ['Review the changes.', 'Password:', 'omitted line', 'Summarize the results.'].join('\n')
  const { card, shot, presses } = await openRequest(page, { task, theme: 'dark' })
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(card).not.toContainText('omitted line')
  await expect(card).toContainText('Content hidden')
  await expect(card.getByRole('alert')).toBeVisible()
  await expect(card.getByRole('button', { name: /^Approve/ })).toBeDisabled()
  const decline = card.getByRole('button', { name: /^Decline:/ })
  await expect(decline).toBeEnabled()
  await shot('hidden-390')
  await decline.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByText('Declined', { exact: true })).toBeVisible()
  expect(presses).toEqual([['decline', null]])
})

test('a missing request leaves the other one of the answer and its decision in place', async ({ page }) => {
  let release
  const missing = new Promise((resolve) => { release = resolve })
  const projectPath = HOME + '\\고객 서비스\\모바일 화면 검토\\작업 폴더\\web-app'
  const task = '이번 주 변경 사항을 검토하고 결과를 알려 주세요. '.repeat(60)
  const { card, shot, presses } = await openRequest(page, { missing, projectPath, task, theme: 'dark' })
  try {
    // 처음에는 두 줄이 모두 불러오는 중이다. 먼저 온 줄이 서고 하나만 남을 때까지 기다린다.
    await expect(card.locator('[data-slot="skeleton"]')).toHaveCount(1)
    await expect(card).toContainText(weekly.name)
    await shot('loading')
  } finally {
    release()
  }
  const error = card.locator('[data-nabla-error-state]').filter({ hasText: "Couldn't load this request" })
  await expect(error).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(card).toContainText(projectPath)
  await shot('missing-390')
  await card.getByRole('button', { name: 'Turn on 1 routine' }).click()
  await expect(card.getByRole('status')).toHaveText('On')
  await expect(error).toBeVisible()
  expect(presses).toEqual([['approve', { seen: 'shown' }]])
})

const stopped = { ...weekly, enabled: false, turned_off: { by: 'basic:claudeAgent', reason: 'Waiting for the release' } }
const revised = { ...stopped, chat: proposed.chat, turned_off: { ...stopped.turned_off, changed: true } }

for (const [change, asked] of [['later edit', null], ['same answer request', 'weekly'], ['the excluded routine is requested', 'notes']]) {
  const later = !asked
  test(`a changed card keeps exclusions and pauses approval (${change})`, async ({ page }) => {
    const now = Date.UTC(2026, 11, 30, 9)
    await page.clock.install({ time: now })
    const notes = { ...weekly, id: 'notes', name: 'Release notes', enabled: false }
    const audit = { ...weekly, id: 'audit', name: 'Audit', enabled: false }
    const { card, engine, chat } = await openAnswer(page, { asked: [], saved: [{ ...weekly, enabled: false }, notes, audit], theme: 'light' })
    await expect(card.getByRole('button', { name: 'Turn on 3 routines' })).toBeEnabled()
    await card.getByRole('checkbox', { name: notes.name }).click()
    const target = asked === notes.id ? notes : { ...weekly, enabled: false }
    const request = { id, routineId: target.id, kind: 'routine', change: 'update', state: 'pending', turnsOn: true }
    await page.route((url) => url.pathname === '/api/setup-requests/' + id, (route) => route.fulfill({ json: {
      ...request, thread_id: 'weekly-chat', mark: 'shown', before: target, after: { ...proposed, id: target.id, name: target.name }, raises: ['permission'],
    } }))
    const step = { type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_routine_update', input: {},
      output: later ? { routine: { id: weekly.id } } : { request } }
    const next = thread('weekly-chat', 'Review schedule', { model, turns: [{ ask: chat.items[0].text, steps: chat.items.slice(1) },
      ...(later ? [{ ask: 'Update the review', steps: [step] }] : [])], extra: later ? [] : [{ ...step, runId: chat.runs[0].id }] })
    await page.clock.pauseAt(now + 60_000)
    engine.refreshThread(next)
    // 첫 줄의 루틴이 바뀌면 카드의 표지도 바뀐다. 뺀 루틴을 다시 청한 것은 줄에 Auto 가 섰을 때 안다.
    const updated = page.locator(`[data-nabla-routine-card="${asked === notes.id ? weekly.id : notes.id}"]`)
    const button = updated.locator('[data-nabla-decides]')
    if (asked) await expect(updated).toContainText('Auto')
    await expect(button).toBeVisible()
    expect(await button.isDisabled()).toBe(true)
    await expect(updated.getByRole('checkbox', { name: notes.name })).not.toBeChecked()
    await expect(button).toHaveText(later ? 'Turn on 1 routine' : 'Turn on 2 routines')
    await page.clock.runFor(1999)
    expect(await button.isDisabled()).toBe(true)
    await page.clock.runFor(1)
    await expect(button).toBeEnabled()
  })
}

test('a card keeps its place and what was left out while another chat is open', async ({ page }) => {
  const notes = { ...weekly, id: 'notes', name: 'Release notes', enabled: false }
  const answer = Array.from({ length: 40 }, (_, i) => `Finding ${i + 1}: the review went through this change and left a note for its author.`).join('\n\n')
  const { card } = await openAnswer(page, { asked: [], saved: [{ ...weekly, enabled: false }, notes], theme: 'light', answer })
  const list = page.locator('.messages-timeline-scroll')
  // 두 번 이어서 같은 자리면 멈춘 것이다. 되돌아가는 가운데의 자리를 답으로 읽지 않는다.
  const settled = async () => {
    let last = null
    await expect.poll(async () => {
      const top = await list.evaluate((el) => Math.round(el.scrollTop))
      const still = top === last
      last = top
      return still
    }, { intervals: [250] }).toBe(true)
    return last
  }
  await list.hover()
  await page.mouse.wheel(0, -20_000)
  expect(await settled()).toBe(0)
  const left = card.getByRole('checkbox', { name: notes.name })
  await left.click()
  await expect(left).not.toBeChecked()
  const above = await card.evaluate((el) => el.getBoundingClientRect().top - el.closest('.messages-timeline-scroll').getBoundingClientRect().top)
  await page.mouse.wheel(0, Math.round(above) + 40)
  const before = await settled()
  expect(before).toBeGreaterThan(0)
  await page.getByText('Another chat', { exact: true }).first().click()
  await expect(page.getByText('Hi there.')).toBeVisible()
  await page.getByText('Review schedule', { exact: true }).first().click()
  await expect(card).toBeVisible()
  expect(Math.abs(await settled() - before)).toBeLessThanOrEqual(2)
  await expect(left).not.toBeChecked()
  await expect(card.locator('[data-nabla-decides]')).toHaveText('Turn on 1 routine')
})

test('retry shows that it turns on the failed routine', async ({ page }) => {
  const notes = { ...proposed, id: 'notes', name: 'Release notes' }
  const { card, presses } = await openAnswer(page, { asked: [weekly, notes], saved: [], theme: 'light',
    before: { notes: { ...weekly, id: notes.id, name: notes.name } }, failOnce: weekly.id })
  await card.getByRole('button', { name: 'Approve 2 routines' }).click()
  const row = card.locator('li').filter({ hasText: weekly.name })
  await expect(row.getByRole('button', { name: 'Retry' })).toBeEnabled()
  expect(await row.innerText()).toContain('Turns on')
  await row.getByRole('button', { name: 'Retry' }).click()
  await expect(row.getByRole('status')).toHaveText('On')
  expect(presses.map(([id]) => id)).toEqual(['weekly', 'notes', 'weekly'])
})

for (const theme of ['light', 'dark']) {
  for (const routine of [stopped, revised]) {
    const state = routine === revised ? 'changed' : 'off'
    test(`a stopped card shows current settings after edits (${state}, ${theme})`, async ({ page }) => {
      const { card, shot } = await openAnswer(page, { asked: [], saved: [routine], theme })
      await expect(card).toContainText('Turned off by Claude: Waiting for the release')
      await expect(card.getByRole('button', { name: /Open/ })).toBeVisible()
      await expect(card.getByRole('button', { name: /Run now|Turn on/ })).toHaveCount(0)
      if (routine === revised) {
        expect(await card.innerText()).toContain('Settings changed')
        await expect(card).toContainText(weekly.task.template)
        await expect(card).toContainText('Auto')
      } else {
        await expect(card).not.toContainText('Settings changed')
        await expect(card).not.toContainText(weekly.task.template)
      }
      await shot(state)
      await page.setViewportSize({ width: 390, height: 844 })
      await shot(state + '-390')
    })
  }

  test(`five rows show the tasks under review (${theme})`, async ({ page }) => {
    const notes = { ...weekly, id: 'notes', name: 'Release notes', task: { template: 'Summarize the changes in every release, grouping related fixes and listing the affected projects. Include links to the relevant documentation and the migration instructions.' } }
    const digest = { ...weekly, id: 'digest', name: '팀 소식', enabled: false, task: { template: '이번 주에 진행한 일과 다음 주에 살펴볼 일을 팀별로 정리해 주세요.' } }
    const paused = { ...revised, id: 'paused', name: 'Build report', task: { template: 'Review the build results.' } }
    const audit = { ...weekly, id: 'audit', name: 'Monthly audit', enabled: false, task: { template: 'List overdue reviews.' } }
    const { card, shot } = await openAnswer(page, { asked: [proposed, notes], before: { weekly }, saved: [digest, paused, audit], theme })
    await expect(card.getByRole('button', { name: 'Approve 4 routines' })).toBeEnabled()
    const rows = card.locator(':scope > ul > li')
    await expect(rows).toHaveCount(5)
    for (const [i, routine] of [proposed, notes, digest, paused, audit].entries()) {
      expect(await rows.nth(i).innerText()).toContain(routine.task.template)
    }
    await expect(rows.nth(3)).toContainText('Settings changed')
    await expect(rows.nth(3).getByRole('checkbox')).toBeDisabled()
    for (const width of [1360, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 1500 : 1100 })
      await page.mouse.move(0, 0)
      await expect(card).toBeInViewport({ ratio: 1 })
      const task = rows.nth(1).getByText(notes.task.template, { exact: true })
      await expect.poll(() => task.evaluate((el) => el.clientHeight / parseFloat(getComputedStyle(el).lineHeight))).toBeLessThanOrEqual(2)
      expect(await card.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
      await shot('five-' + width)
    }
  })

  test(`the routines of one answer share a card, and one press turns on the checked ones (${theme})`, async ({ page }) => {
    const notes = { ...weekly, id: 'notes', name: 'Release notes', trigger: { ...weekly.trigger, cron: '0 17 * * 5' } }
    const flaky = { ...weekly, id: 'flaky', name: 'Flaky test report', enabled: false,
      turned_off: { by: 'basic:claudeAgent', reason: 'Runs stop at the first command', at: '2026-12-30T00:00:00Z' } }
    const { card, presses, shot } = await openAnswer(page, { asked: [weekly, notes], saved: [flaky], theme })
    await expect(card).toContainText('Turned off by Claude: Runs stop at the first command')
    await expect(card.getByRole('checkbox', { name: 'Flaky test report' })).toBeDisabled()
    const turnOn = card.getByRole('button', { name: 'Turn on 2 routines' })
    await expect(turnOn).toBeEnabled()
    await shot('several')
    for (const width of [390, 360]) {
      await page.setViewportSize({ width, height: 844 })
      // 단추의 오른쪽 끝은 글의 끝과 같은 자리다. 카드 밖으로 나가지 않는다.
      await expect.poll(async () => {
        const [button, box] = await Promise.all([turnOn.boundingBox(), card.boundingBox()])
        return Math.round(box.x + box.width - button.x - button.width)
      }).toBeGreaterThanOrEqual(20)
      // 입력창보다 큰 카드도 아래로 내려 두 단추 모두 누를 수 있어야 한다.
      await turnOn.click({ trial: true })
      await card.getByRole('button', { name: 'Decline all' }).click({ trial: true })
      if (folder) {
        // 전체 카드 사진에서만 입력창이 답을 가리지 않게 높이를 확보한다.
        await page.setViewportSize({ width, height: 1000 })
        await shot(`several-${width}`)
      }
    }
    await page.setViewportSize({ width: 1360, height: 900 })

    await card.getByRole('checkbox', { name: 'Release notes' }).click()
    await card.getByRole('button', { name: 'Turn on 1 routine' }).click()
    await expect(card.getByRole('status')).toHaveText('On')
    expect(presses).toEqual([['weekly', 'approve', { seen: 'weekly-shown' }]])
    await expect(card.getByRole('button', { name: 'Turn on 0 routines' })).toBeDisabled()

    await card.getByRole('checkbox', { name: 'Release notes' }).click()
    await card.getByRole('button', { name: 'Turn on 1 routine' }).click()
    await expect(card.getByRole('status')).toHaveText(['On', 'On'])
    expect(presses.slice(1)).toEqual([['notes', 'approve', { seen: 'notes-shown' }]])
    await shot('several-on')
  })
}

const button = (card, name) => card.getByRole('button', { name })
const option = (page, name) => page.getByRole('menuitemradio', { name, exact: true })

test('losing the first row preserves choices and exclusions and holds both decisions for two seconds', async ({ page }) => {
  const now = Date.UTC(2026, 11, 30, 9)
  await page.clock.install({ time: now })
  const notes = { ...weekly, id: 'notes', name: 'Release notes' }
  const audit = { ...weekly, id: 'audit', name: 'Audit' }
  const { card, chat, engine, presses } = await openAnswer(page, { asked: [weekly, notes, audit], saved: [], theme: 'light' })
  await expect(button(card, 'Turn on 3 routines')).toBeEnabled()
  await card.getByRole('checkbox', { name: audit.name }).click()
  await button(card, /^Release notes Permission/).click()
  await option(page, 'Auto-accept edits').click()
  await expect(button(card, /^Release notes Permission/)).toHaveText('Auto-accept edits')
  await button(card, /^Release notes Time limit/).click()
  await option(page, '30 minutes').click()
  await expect(button(card, /^Release notes Time limit/)).toHaveText('30 minutes')
  await expect(button(card, 'Turn on 2 routines')).toBeEnabled()

  await page.clock.pauseAt(now + 60_000)
  engine.refreshThread({ ...chat, items: chat.items.filter((item) => item.output?.request?.routineId !== weekly.id) })
  const updated = page.locator('[data-nabla-routine-card="notes"]')
  const approve = button(updated, 'Turn on 1 routine')
  const decline = button(updated, 'Decline all')
  await expect(approve).toBeDisabled()
  await expect(decline).toBeDisabled()
  await expect(updated.getByRole('checkbox', { name: audit.name })).not.toBeChecked()
  await expect(button(updated, /^Release notes Permission/)).toHaveText('Auto-accept edits')
  await expect(button(updated, /^Release notes Time limit/)).toHaveText('30 minutes')
  await page.clock.runFor(1999)
  expect(await approve.isDisabled()).toBe(true)
  expect(await decline.isDisabled()).toBe(true)
  await page.clock.runFor(1)
  await expect(approve).toBeEnabled()
  await expect(decline).toBeEnabled()
  await page.clock.resume()
  await approve.click()
  await expect(updated.getByRole('status')).toHaveText('On')
  expect(presses).toEqual([['notes', 'approve', { seen: 'notes-shown-edits-1800', set: { permission: 'edits', runtime_seconds: 1800 } }]])
})

async function widths(page, card, shot, name, showMenu) {
  for (const width of folder ? [1360, 390, 360] : [360]) {
    await page.setViewportSize({ width, height: width === 1360 ? 900 : 844 })
    await card.scrollIntoViewIfNeeded()
    const overflow = await card.evaluate((el) => {
      const box = el.getBoundingClientRect()
      return [...el.querySelectorAll('button')].filter((b) => {
        const { left, right, width } = b.getBoundingClientRect()
        return width && (left < box.left || right > box.right || b.scrollWidth > b.clientWidth + 1)
      }).map((b) => b.getAttribute('aria-label') || b.textContent)
    })
    expect(overflow).toEqual([])
    if (folder && width !== 1360) await page.setViewportSize({ width, height: 1000 })
    await page.mouse.move(0, 0)
    await shot(`choices-${name}-${width}`)
    if (showMenu) {
      await showMenu.click()
      await expect(option(page, 'Auto-accept edits')).toBeVisible()
      await shot(`choices-menu-${width}`, page)
      await page.keyboard.press('Escape')
      await expect(page.getByRole('menu')).toHaveCount(0)
    }
  }
}

for (const theme of ['light', 'dark']) {
  test(`five editable rows show each task beside its choices (${theme})`, async ({ page }) => {
    const asked = [
      weekly,
      { ...weekly, id: 'notes', name: 'Release notes', task: { template: 'Summarize the changes in every release, grouping related fixes and listing the affected projects. Include links to the relevant documentation and the migration instructions.' } },
      { ...weekly, id: 'digest', name: '팀 소식', task: { template: '이번 주에 진행한 일과 다음 주에 살펴볼 일을 팀별로 정리해 주세요. 아직 담당자가 정해지지 않았거나 검토가 필요한 항목은 따로 모아서 알려 주세요.' } },
      { ...weekly, id: 'build', name: 'Build report', task: { template: 'Review the build results.' } },
      { ...weekly, id: 'audit', name: 'Monthly audit', task: { template: 'List overdue reviews.' } },
    ]
    const { card, shot } = await openAnswer(page, { asked, saved: [], theme })
    await expect(button(card, 'Turn on 5 routines')).toBeEnabled()
    const rows = card.locator(':scope > ul > li')
    await expect(rows).toHaveCount(5)
    for (const width of [1360, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 1500 : 1100 })
      await page.mouse.move(0, 0)
      await expect(card).toBeInViewport({ ratio: 1 })
      await page.evaluate(() => document.fonts.ready)
      for (const [i, routine] of asked.entries()) {
        const row = rows.nth(i)
        await expect(row.getByText(routine.name, { exact: true })).toBeVisible()
        await expect(row.getByText('Every Monday at 09:00 · Asia/Seoul')).toBeVisible()
        await expect(button(row, /Permission:/)).toHaveText('Supervised')
        await expect(button(row, /Time limit:/)).toHaveText('1 hour')
        const task = row.getByText(routine.task.template, { exact: true })
        await expect(task).toBeVisible()
        const lines = await task.evaluate((el) => el.clientHeight / parseFloat(getComputedStyle(el).lineHeight))
        expect(lines).toBeLessThanOrEqual(2)
        if (routine.id === 'notes' || routine.id === 'digest') expect(lines).toBe(2)
      }
      expect(await card.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
      await shot('choices-five-' + width)
    }
  })

  test(`one approval sends each row's own choices after Set for all and a refusal (${theme})`, async ({ page }) => {
    const notes = { ...weekly, id: 'notes', name: 'Release notes', trigger: { ...weekly.trigger, cron: '0 17 * * 5' } }
    const reason = 'Choose a shorter time limit'
    const gate = Promise.withResolvers()
    const { card, presses, shot } = await openAnswer(page, {
      asked: [weekly, notes], saved: [], theme,
      options: {
        weekly: { refuse: async (set) => { if (set.permission === 'edits') await gate.promise } },
        notes: { choices: { ...all, permission: ['plan', 'ask', 'edits'] },
          refuse: (set) => set.runtime_seconds === 14400 ? reason : null },
      },
    })
    const approve = button(card, 'Turn on 2 routines')
    const bulk = card.getByRole('group', { name: 'Set for all' })
    const weeklyPermission = button(card, /^Weekly code review Permission/)
    const notesPermission = button(card, /^Release notes Permission/)
    await expect(approve).toBeEnabled()
    await expect(weeklyPermission).toHaveText('Supervised')
    await widths(page, card, shot, 'before', weeklyPermission)
    const check = card.getByRole('checkbox', { name: weekly.name })
    await check.focus()
    await page.keyboard.press('Tab')
    await expect(button(card, /Weekly code review · Details/)).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(weeklyPermission).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(button(card, /^Weekly code review Time limit/)).toBeFocused()
    await button(bulk, /Permission/).click()
    await option(page, 'Auto-accept edits').click()
    try {
      await expect(notesPermission).toHaveText('Auto-accept edits')
      await expect(approve).toBeDisabled()
      expect(presses).toEqual([])
    } finally {
      gate.resolve()
    }
    await expect(weeklyPermission).toHaveText('Auto-accept edits')
    await expect(card.getByRole('alert')).toHaveCount(0)
    await expect(approve).toBeEnabled()
    await widths(page, card, shot, 'all')
    await button(bulk, /Time limit/).click()
    await option(page, '4 hours').click()
    await expect(button(card, /^Weekly code review Time limit/)).toHaveText('4 hours')
    await expect(button(card, /^Release notes Time limit/)).toHaveText('1 hour')
    await expect(card.getByRole('listitem').filter({ hasText: notes.name }).getByRole('alert')).toHaveText(reason)
    await widths(page, card, shot, 'refused')
    await button(bulk, /Permission/).click()
    await option(page, 'Auto').click()
    await expect(weeklyPermission).toHaveText('Auto')
    await expect(notesPermission).toHaveText('Auto-accept edits')
    await button(card, /^Release notes Time limit/).click()
    await option(page, '30 minutes').click()
    await expect(button(card, /^Release notes Time limit/)).toHaveText('30 minutes')
    await expect(card.getByRole('alert')).toHaveCount(0)
    await approve.click()
    await expect(card.getByRole('status')).toHaveText(['On', 'On'])
    await expect(bulk).toHaveCount(0)
    expect(presses).toEqual([
      ['weekly', 'approve', { seen: 'weekly-shown-auto-14400', set: { permission: 'auto', runtime_seconds: 14400 } }],
      ['notes', 'approve', { seen: 'notes-shown-edits-1800', set: { permission: 'edits', runtime_seconds: 1800 } }],
    ])
  })

  test(`the single request previews both choices in its fields (${theme})`, async ({ page }) => {
    const { card, presses, shot } = await openRequest(page, { theme })
    await expect(card.getByText('Set for all')).toHaveCount(0)
    await button(card, /^Permission:/).click()
    await option(page, 'Auto-accept edits').click()
    await expect(button(card, /^Permission:/)).toHaveText('Auto-accept edits')
    await button(card, /^Time limit:/).click()
    await option(page, '1 hour').click()
    await expect(button(card, /^Time limit:/)).toHaveText('1 hour')
    await expect(card.locator('strong')).toHaveCount(0)
    await expect(card.getByRole('alert')).toHaveCount(0)
    await widths(page, card, shot, 'single')
    await button(card, /^Approve and turn on/).click()
    await expect(card).toHaveAttribute('data-status', 'on')
    expect(presses).toEqual([['approve', { seen: 'shown-edits-3600', set: { permission: 'edits', runtime_seconds: 3600 } }]])
  })
}

test('a narrow mixed card keeps both menus and the status beside a long Korean name usable', async ({ page }) => {
  const name = '모바일 서비스의 한 주간 변경 사항을 검토하고 다음 주에 다시 살펴볼 작업 목록 정리하기'
  const notes = { ...weekly, id: 'notes', name: 'Release notes' }
  const { card, shot, presses } = await openAnswer(page, {
    asked: [{ ...weekly, name }, notes], saved: [], theme: 'dark',
    options: { notes: { before: { ...notes, limits: { runtime_seconds: 1800 } } } },
  })
  await page.setViewportSize({ width: 360, height: 844 })
  const row = card.getByRole('listitem').filter({ hasText: name })
  await expect(row.getByRole('status')).toHaveText('Turns on')
  await button(row, /Permission:/).click()
  await option(page, 'Auto-accept edits').click()
  const permission = button(row, /Permission:/)
  await expect(permission).toHaveText('Auto-accept edits')
  await permission.focus()
  await page.keyboard.press('Tab')
  await expect(button(row, /Time limit:/)).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(option(page, '30 minutes')).toBeVisible()
  await page.keyboard.press('Home')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await expect(button(row, /Time limit:/)).toHaveText('30 minutes')
  if (folder) {
    await page.setViewportSize({ width: 360, height: 1100 })
    await shot('mixed-360')
  }
  await button(card, 'Approve 2 routines').click()
  await expect(card.getByRole('status')).toHaveText(['On', 'On'])
  expect(presses).toEqual([
    ['weekly', 'approve', { seen: 'weekly-shown-edits-1800', set: { permission: 'edits', runtime_seconds: 1800 } }],
    ['notes', 'approve', { seen: 'notes-shown' }],
  ])
})

test('a blocked update leaves only decline available', async ({ page }) => {
  const problem = 'The agent is no longer available'
  const { card, presses, shot } = await openRequest(page, { update: true, problem })
  await expect(card.getByRole('alert')).toHaveText(problem)
  await expect(card.getByRole('button', { name: /^Approve:/ })).toBeDisabled()
  await expect(card.getByRole('button', { name: /^Decline:/ })).toBeEnabled()
  await shot('blocked')
  expect(presses).toEqual([])
})

/* ── Inbox 의 루틴 설정 요청(D894 · D900) ─────────────────────────── */

async function openInboxSetup(page, {
  reviews = [], theme = 'light', listResponse = null, withChat = false, options = {},
} = {}) {
  const state = world({
    theme,
    access: { authenticated: true, via: 'session' },
    roster: [
      { id: 'reviewer', name: 'Code Reviewer', harness_id: 'codex' },
      { id: 'claude', name: 'Claude', harness_id: 'claude' },
    ],
  })
  await serve(page, state)
  const presses = []
  const saved = []
  // 무엇을 몇 번 물었나 - `quick` 은 보이는 Inbox 의 3초 주기, `slow` 는 앱의 30초 읽기가 함께 읽는 것이다.
  const asked = { list: 0, detail: 0, quick: 0, slow: 0 }
  page.on('request', (req) => {
    const path = new URL(req.url()).pathname
    if (req.method() !== 'GET') return
    if (path === '/api/setup-requests') asked.list += 1
    else if (path.startsWith('/api/setup-requests/')) asked.detail += 1
    else if (path === '/api/spend/approvals') asked.quick += 1
    else if (path === '/api/pa-wake') asked.slow += 1
  })

  for (const review of reviews) {
    await serveSetup(page, review, {
      press: (action, body) => presses.push([review.id, action, body]),
      apply: (after) => saved.push(after),
      ...options[review.id],
    })
  }
  await page.route((url) => url.pathname === '/api/setup-requests', async (route) => {
    if (listResponse) return route.fulfill(typeof listResponse === 'function' ? listResponse() : listResponse)
    const pending = reviews
      .filter((item) => item.state === 'pending')
      .map(({ choices: _choices, asked_mark: _asked, ...item }) => item)
    return route.fulfill({ json: { requests: pending } })
  })
  await page.route((url) => url.pathname === '/api/automations/routines', (route) => route.fulfill({
    json: { routines: saved.map((routine) => ({ ...routine, status: { next_run: '2027-01-04T00:00:00Z' } })) },
  }))

  let engine = null
  if (withChat) {
    const first = reviews[0]
    const request = { id: first.id, routineId: first.after.id, kind: 'routine', change: first.change, state: 'pending', turnsOn: first.turns_on }
    const step = { type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_routine_' + first.change, input: {}, output: { request, warnings: [] } }
    const chat = thread(first.thread_id, 'Review schedule', { model, turns: [{ ask: 'Update the weekly review.', steps: [step] }] })
    engine = await stubChatEngine(page, { threads: [chat], providers: [provider('codex', 'codex', 'Codex', [[model.model, 'GPT-6.3 Astra']])] })
  }

  await page.goto('/')
  if (withChat) {
    await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready')
    await pickTab(page, 'Inbox')
    await expect(page.getByTestId('inbox-tab')).toBeVisible({ timeout: 15_000 })
  } else {
    await openInbox(page)
  }

  const shot = async (name) => {
    if (!folder) return
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: join(folder, `inbox-routine-${name}-${theme}.png`), animations: 'disabled' })
  }
  return { presses, saved, engine, shot, asked }
}

const LONG_TASK = [
  'Line 1: Inspect every pull request opened since Monday morning.',
  'Line 2: Highlight changes touching authentication or permissions.',
  'Line 3: Verify tests and lint checks are green on the head commit.',
  'Line 4: Check for unintended binary or screenshot commits.',
  'Line 5: Summarize unresolved review comments per author.',
  'Line 6: Flag any migration that modifies an existing table.',
  'Line 7: Include <script>alert("plain")</script> literally as text.',
  'Line 8: Finish with a concise action list for the release owner.',
].join('\n')

for (const theme of ['light', 'dark']) {
  test(`Inbox reviews a routine update, lets choices change before approval, and clears row and count (${theme})`, async ({ page }) => {
    const review = {
      id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: 'shown',
      before: { ...weekly, enabled: false },
      after: { ...proposed, task: { template: LONG_TASK } },
      raises: ['permission', 'time_limit'], problem: null, warnings: [], turns_on: true,
    }
    const { presses, saved, shot } = await openInboxSetup(page, { reviews: [review], theme })

    await expectWaiting(page, 1)
    await expect(needRows(page, 'routine')).toHaveCount(1)
    await expect(needRows(page, 'routine').first()).toContainText('Turn on Weekly code review?')
    await expect(needRows(page, 'routine').first()).toContainText('Code Reviewer')
    await expect(needRows(page, 'routine').first()).toContainText('Review')

    const card = page.getByTestId('routine-request-card')
    await expect(card).toBeVisible()
    await expect(card.getByTestId('routine-request-name')).toHaveText('Weekly code review')
    await expect(card.getByTestId('routine-request-by')).toHaveText('Requested by Code Reviewer')
    await expect(card.getByTestId('routine-request-when')).toHaveText('Every Monday at 09:00')

    // 권한·한도가 넓어지는 칸이 맨 앞에 서고 Increased access 문구를 보인다.
    const fields = card.getByTestId('routine-request-field')
    await expect(fields.nth(0)).toHaveAttribute('data-field', 'permission')
    await expect(fields.nth(0)).toHaveAttribute('data-raised', 'true')
    await expect(fields.nth(0).getByTestId('routine-field-raised')).toHaveText('Increased access')
    await expect(fields.nth(1)).toHaveAttribute('data-field', 'time_limit')
    await expect(fields.nth(1)).toHaveAttribute('data-raised', 'true')
    await expect(fields.nth(2)).toHaveAttribute('data-field', 'task')

    // 긴 과제는 6줄쯤에서 접히고 Show all 로 전부 편다. HTML 은 글로만 그린다.
    const toggle = card.getByTestId('routine-task-toggle')
    await expect(toggle).toHaveText('Show all')
    await toggle.click()
    await expect(toggle).toHaveText('Show less')
    await expect(card.getByTestId('routine-field-task')).toContainText('<script>alert("plain")</script>')
    expect(await card.locator('script').count()).toBe(0)
    await toggle.click()
    await expect(toggle).toHaveText('Show all')

    // 바뀌지 않은 칸은 접힌 All settings 안에 있다.
    const allSettings = card.getByTestId('routine-all-settings')
    await expect(allSettings).not.toHaveAttribute('open', '')
    await allSettings.locator('summary').click()
    await expect(allSettings.getByTestId('routine-setting-owner')).toHaveText('Code Reviewer')
    await allSettings.locator('summary').click()

    await shot('wide')

    // 폭 390px 에서도 카드와 단추가 넘치지 않는다.
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(card.getByTestId('routine-request-approve')).toBeVisible()
    expect(await card.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
    await shot('390')
    await page.setViewportSize({ width: 1360, height: 900 })

    // 선택칸을 바꾸면 GET /api/setup-requests/{id}?… 로 다시 읽은 값과 mark 가 선다.
    await card.getByTestId('routine-choice-permission').selectOption('edits')
    await expect(card.getByTestId('routine-choice-permission')).toHaveValue('edits')
    await expect(fields.nth(0)).toHaveAttribute('data-field', 'time_limit')
    await card.getByTestId('routine-choice-time_limit').selectOption('3600')
    await expect(card.getByTestId('routine-choice-time_limit')).toHaveValue('3600')
    await expect(card.getByTestId('routine-field-raised')).toHaveCount(0)

    // 접힌 과제 상태로도 승인된다.
    const approve = card.getByTestId('routine-request-approve')
    await expect(approve).toHaveText('Approve and turn on')
    await approve.click()

    await expect(needRows(page, 'routine')).toHaveCount(0)
    await expectWaiting(page, 0)
    expect(saved).toHaveLength(1)
    expect(saved[0].chat.permission).toBe('edits')
    expect(saved[0].limits.runtime_seconds).toBe(3600)
    expect(presses).toEqual([[id, 'approve', { seen: 'shown-edits-3600', set: { permission: 'edits', runtime_seconds: 3600 } }]])
  })
}

test('Inbox declines a routine request and clears row and count without saving', async ({ page }) => {
  const review = {
    id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'basic:claudeAgent', change: 'create', mark: 'create-mark',
    before: null, after: { ...weekly, enabled: false }, raises: [], problem: null, warnings: [], turns_on: false,
  }
  const { presses, saved } = await openInboxSetup(page, { reviews: [review] })

  await expectWaiting(page, 1)
  await expect(needRows(page, 'routine').first()).toContainText('Create Weekly code review?')
  await expect(needRows(page, 'routine').first()).toContainText('Claude')
  const card = page.getByTestId('routine-request-card')
  await expect(card.getByTestId('routine-request-approve')).toHaveText('Approve')
  await card.getByTestId('routine-request-decline').click()

  await expect(needRows(page, 'routine')).toHaveCount(0)
  await expectWaiting(page, 0)
  expect(saved).toEqual([])
  expect(presses).toEqual([[id, 'decline', null]])
})

test('Inbox handles 409 when another window answered first and keeps the card with the reason', async ({ page }) => {
  const review = {
    id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: 'shown',
    before: weekly, after: proposed, raises: ['permission', 'time_limit'], problem: null, warnings: [], turns_on: true,
  }
  const { presses } = await openInboxSetup(page, {
    reviews: [review],
    options: {
      [id]: {
        conflict: () => {
          review.state = 'applied'
          review.mark = null
        },
      },
    },
  })
  // 먼저 409 "no longer pending" 응답을 돌려준다.
  await page.route((url) => url.pathname === `/api/setup-requests/${id}/approve`, async (route) => {
    presses.push([id, 'approve', route.request().postDataJSON()])
    review.state = 'applied'
    return route.fulfill({ status: 409, json: { detail: 'This setup request is no longer pending' } })
  })

  const card = page.getByTestId('routine-request-card')
  await expect(needRows(page, 'routine')).toHaveCount(1)
  await expect(needRows(page, 'routine').first()).toContainText('Change Weekly code review?')
  await card.getByTestId('routine-request-approve').click()

  await expect(needRows(page, 'routine')).toHaveCount(0)
  await expectWaiting(page, 0)
  await expect(card).toBeVisible()
  await expect(card.getByTestId('routine-request-error-text')).toHaveText('This setup request is no longer pending')
  await expect(card.getByTestId('routine-request-approve')).toBeDisabled()
  await expect(card.getByTestId('routine-request-decline')).toBeDisabled()
  expect(presses).toEqual([[id, 'approve', { seen: 'shown' }]])
})

test('Inbox handles 409 when settings changed, refreshes the card, and approves with the new mark', async ({ page }) => {
  const review = {
    id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: 'shown',
    before: weekly, after: proposed, raises: ['permission', 'time_limit'], problem: null, warnings: [], turns_on: true,
  }
  let attempts = 0
  const { presses } = await openInboxSetup(page, {
    reviews: [review],
    options: {
      [id]: {
        conflict: () => {
          attempts += 1
          if (attempts === 1) {
            review.mark = 'refreshed'
            review.after = { ...proposed, trigger: { ...weekly.trigger, cron: '0 17 * * 5' } }
          }
        },
      },
    },
  })

  const card = page.getByTestId('routine-request-card')
  await card.getByTestId('routine-request-approve').click()
  await expect(card.getByTestId('routine-request-error-text')).toHaveText('The settings changed. Review the request again')
  await expect(card).toContainText('Every Friday at 17:00')

  await card.getByTestId('routine-request-approve').click()
  await expect(needRows(page, 'routine')).toHaveCount(0)
  expect(presses).toEqual([[id, 'approve', { seen: 'shown' }], [id, 'approve', { seen: 'refreshed' }]])
})

test('Inbox shows a problem, disables Approve, and keeps Decline and Open in Chat working', async ({ page }) => {
  const problem = 'The agent is no longer available'
  const review = {
    id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: null,
    before: weekly, after: proposed, raises: ['permission'], problem, warnings: [], turns_on: true,
  }
  const { presses, shot } = await openInboxSetup(page, { reviews: [review], theme: 'dark', withChat: true })

  const card = page.getByTestId('routine-request-card')
  await expect(card.getByTestId('routine-request-problem-text')).toHaveText(problem)
  await expect(card.getByTestId('routine-request-approve')).toBeDisabled()
  await expect(card.getByTestId('routine-request-decline')).toBeEnabled()
  await expect(card.getByTestId('routine-request-open-chat')).toBeEnabled()
  await shot('blocked')

  // Open in Chat 으로 원래 대화로 이동한다.
  await card.getByTestId('routine-request-open-chat').click()
  await expect(page.locator('[data-nabla-routine-card="weekly"]')).toBeVisible()

  // 다시 Inbox 로 돌아와 거절한다.
  await pickTab(page, 'Inbox')
  await expect(card).toBeVisible()
  await card.getByTestId('routine-request-decline').click()
  await expect(needRows(page, 'routine')).toHaveCount(0)
  expect(presses).toEqual([[id, 'decline', null]])
})

test('a member or closed route (403) sees no routine rows and Inbox stops asking', async ({ page }) => {
  const { asked } = await openInboxSetup(page, {
    listResponse: { status: 403, json: { detail: 'Review this request in Nabla on this computer.' } },
  })
  await expect.poll(() => asked.list).toBe(1)
  const slow = asked.slow
  // 느린 읽기를 한 번 더 돌린다. 도는 읽기는 그동안 온 깨움을 삼키므로 새 읽기가 뜰 때까지 깨운다.
  await expect.poll(async () => {
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    return asked.slow
  }).toBeGreaterThan(slow)
  expect(asked.list).toBe(1)
  await expect(needRows(page, 'routine')).toHaveCount(0)
  await expect(page.getByTestId('inbox-routine-requests')).toHaveCount(0)
  await expect(page.getByTestId('routine-requests-error')).toHaveCount(0)
  await expectWaiting(page, 0)
})

test('an open Inbox does not read routine requests with every poll, and reads one again only when the list says it changed', async ({ page }) => {
  const review = {
    id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: 'shown',
    before: weekly, after: proposed, raises: ['permission', 'time_limit'], problem: null, warnings: [], turns_on: true,
  }
  let listed = 'older'      // 목록의 답이 상세보다 늦다
  const { asked } = await openInboxSetup(page, {
    reviews: [review], listResponse: () => ({ json: { requests: [{ ...review, mark: listed }] } }),
  })
  await expect(page.getByTestId('routine-choice-permission')).toBeVisible()
  const { list, quick } = asked
  await expect.poll(() => asked.quick, { timeout: 15_000 }).toBeGreaterThanOrEqual(quick + 2)
  expect(asked.list).toBe(list)
  expect(asked.detail).toBe(1)

  listed = 'shown'
  await page.getByRole('button', { name: 'Refresh inbox' }).click()
  await expect.poll(() => asked.detail).toBe(2)
})

test('a choice made while the list brings newer settings is kept, and the card can still be answered', async ({ page }) => {
  let answer
  const held = new Promise((resolve) => { answer = resolve })
  const review = {
    id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: 'shown',
    before: weekly, after: proposed, raises: ['permission', 'time_limit'], problem: null, warnings: [], turns_on: true,
  }
  const { presses } = await openInboxSetup(page, {
    reviews: [review], options: { [id]: { refuse: async (set) => { if (set.permission) await held } } },
  })
  const card = page.getByTestId('routine-request-card')
  const approve = card.getByTestId('routine-request-approve')
  await card.getByTestId('routine-choice-permission').selectOption('edits')
  await expect(approve).toBeDisabled()

  review.mark = 'newer'
  review.after = { ...review.after, name: 'Weekly security review' }
  await page.getByRole('button', { name: 'Refresh inbox' }).click()
  await expect(needRows(page, 'routine').first()).toContainText('Weekly security review')
  answer()

  await expect(card.getByTestId('routine-request-name')).toHaveText('Weekly security review')
  await expect(card.getByTestId('routine-choice-permission')).toHaveValue('edits')
  await approve.click()
  await expect(needRows(page, 'routine')).toHaveCount(0)
  expect(presses).toEqual([[id, 'approve', { seen: 'newer-edits', set: { permission: 'edits' } }]])
})

test('an unreadable setup request list shows an error instead of Nothing needs you', async ({ page }) => {
  await openInboxSetup(page, {
    listResponse: { status: 503, json: { detail: 'Could not read or save this setup request. Try again.' } },
  })
  await expect(page.getByTestId('routine-requests-error')).toContainText("Couldn't read routine requests")
  await expect(page.getByTestId('inbox-empty-detail')).toHaveCount(0)
})

test('Inbox routine request keeps Approve button stationary while detail choices load', async ({ page }) => {
  for (const viewport of [{ width: 1360, height: 900 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(viewport)
    const gate = Promise.withResolvers()
    const review = {
      id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: 'shown',
      before: { ...weekly, enabled: false },
      after: proposed,
      raises: ['permission', 'time_limit'], problem: null, warnings: [], turns_on: true,
    }
    const { shot } = await openInboxSetup(page, {
      reviews: [review],
      options: {
        [id]: {
          refuse: async () => { await gate.promise; return null },
        },
      },
    })
    const card = page.getByTestId('routine-request-card')
    const approve = card.getByTestId('routine-request-approve')
    await expect(approve).toBeVisible()
    const permSelect = card.getByTestId('routine-choice-permission')
    const limitSelect = card.getByTestId('routine-choice-time_limit')
    await expect(permSelect).toBeVisible()
    await expect(permSelect).toBeDisabled()
    await expect(limitSelect).toBeVisible()
    await expect(limitSelect).toBeDisabled()
    const beforeBox = await approve.boundingBox()
    await shot(`loading-${viewport.width}`)

    gate.resolve()
    await expect(permSelect).toBeEnabled()
    await expect(limitSelect).toBeEnabled()
    const afterBox = await approve.boundingBox()
    await shot(`loaded-${viewport.width}`)
    expect(Math.abs(afterBox.y - beforeBox.y)).toBeLessThanOrEqual(0.5)
  }
})

test('Inbox routine request keeps Approve button stationary when detail has no choices or unchanged fields', async ({ page }) => {
  // 권한·한도가 바뀌지 않은 update 에서도 상세 뒤 Approve 위치가 움직이지 않는다.
  const unchangedGate = Promise.withResolvers()
  const unchangedReview = {
    id, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: 'shown',
    before: weekly,
    after: { ...weekly, task: { template: 'Review open pull requests and check lint.' } },
    raises: [], problem: null, warnings: [], turns_on: false,
  }
  await openInboxSetup(page, {
    reviews: [unchangedReview],
    options: { [id]: { refuse: async () => { await unchangedGate.promise; return null } } },
  })
  const card = page.getByTestId('routine-request-card')
  const approve = card.getByTestId('routine-request-approve')
  await expect(approve).toBeVisible()
  await expect(card.getByTestId('routine-choice-permission')).toBeDisabled()
  const beforeUnchangedY = (await approve.boundingBox()).y
  unchangedGate.resolve()
  await expect(card.getByTestId('routine-choice-permission')).toBeEnabled()
  expect(Math.abs((await approve.boundingBox()).y - beforeUnchangedY)).toBeLessThanOrEqual(0.5)

  // 상세에 choices 가 없는 요청은 최종적으로 글로 서며 Approve 위치도 움직이지 않는다.
  const noChoicesId = 'sur_' + 'c'.repeat(32)
  const noChoicesGate = Promise.withResolvers()
  const noChoicesReview = {
    id: noChoicesId, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'create', mark: 'shown',
    before: null, after: proposed, raises: ['permission', 'time_limit'], problem: null, warnings: [], turns_on: true,
  }
  await openInboxSetup(page, {
    reviews: [noChoicesReview],
    options: {
      [noChoicesId]: {
        choices: {},
        refuse: async () => { await noChoicesGate.promise; return null },
      },
    },
  })
  await expect(approve).toBeVisible()
  const beforeNoChoicesY = (await approve.boundingBox()).y
  noChoicesGate.resolve()
  await expect(card.getByTestId('routine-choice-permission')).toHaveCount(0)
  await expect(card.getByTestId('routine-choice-time_limit')).toHaveCount(0)
  expect(Math.abs((await approve.boundingBox()).y - beforeNoChoicesY)).toBeLessThanOrEqual(0.5)

  // 문제가 있는 요청은 처음부터 고르개 없이 글로 선다.
  const problemId = 'sur_' + 'd'.repeat(32)
  const problemGate = Promise.withResolvers()
  const problemReview = {
    id: problemId, kind: 'routine', state: 'pending', thread_id: 'weekly-chat', by: 'reviewer', change: 'update', mark: null,
    before: weekly, after: proposed, raises: ['permission'], problem: 'The agent is no longer available', warnings: [], turns_on: true,
  }
  await openInboxSetup(page, {
    reviews: [problemReview],
    options: { [problemId]: { refuse: async () => { await problemGate.promise; return null } } },
  })
  await expect(card.getByTestId('routine-request-problem-text')).toBeVisible()
  await expect(card.getByTestId('routine-choice-permission')).toHaveCount(0)
  const beforeProblemY = (await approve.boundingBox()).y
  problemGate.resolve()
  await expect(card.getByTestId('routine-choice-permission')).toHaveCount(0)
  expect(Math.abs((await approve.boundingBox()).y - beforeProblemY)).toBeLessThanOrEqual(0.5)
})

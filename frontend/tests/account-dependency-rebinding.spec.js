// Account Dependency Inspector & Rebinding E2E tests (prop-2026-12-08-3).
// Verifies dependency discovery (direct + indirect), per-item & bulk rebinding,
// leave-unbound only where supported, skip-for-now on non-unbindable items,
// optimistic concurrency fields, delete-time 409 recheck, orphan recovery & refresh,
// and the strict no-auto-switch guarantee across light and dark themes.
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from './nablaTest.js'
import { CATALOG, ROSTER, STATUSES, stubConnect } from './settingsConnectFixtures.js'
import { openConnectAgents, railItem } from './frame.js'
import { ONBOARDING_DONE, ownerStatus } from './people.js'

function makeSampleDependencies(sourceId = 'claude-work') {
  return {
    account: {
      id: sourceId,
      name: 'Claude Code · Work',
      provider: 'Claude Code',
      exists: true,
      enabled: true,
    },
    dependencies: [
      {
        ref_id: 'studio_agent:code-reviewer',
        kind: 'studio_agent',
        group: 'studio_agents',
        name: 'Code Reviewer',
        context: 'Studio agent',
        status: 'bound',
        current_account_id: sourceId,
        can_unbind: true,
        compatible_account_ids: ['claude'],
      },
      {
        ref_id: 'team_node:release-team:lead',
        kind: 'team_node',
        group: 'teams',
        name: 'Release Team',
        context: 'Release lead',
        status: 'bound',
        current_account_id: sourceId,
        can_unbind: false,
        compatible_account_ids: ['claude', 'codex'],
      },
      {
        ref_id: 'routine:daily-triage',
        kind: 'routine',
        group: 'routines',
        name: 'Daily Triage',
        context: 'Scheduled routine',
        status: 'bound',
        current_account_id: sourceId,
        can_unbind: false,
        compatible_account_ids: ['claude'],
      },
      {
        ref_id: 'chat_default:agent',
        kind: 'chat_default',
        group: 'chat_defaults',
        name: 'Chat default',
        context: 'Default account for new chats',
        status: 'bound',
        current_account_id: sourceId,
        can_unbind: true,
        compatible_account_ids: ['claude', 'codex'],
      },
    ],
    indirect_dependencies: [
      {
        ref_id: 'indirect:routine:nightly-review',
        kind: 'routine',
        name: 'Nightly Review',
        via_name: 'Code Reviewer',
        via_ref_id: 'studio_agent:code-reviewer',
        context: 'Scheduled routine · via Code Reviewer',
      },
    ],
    replacement_accounts: [
      { id: 'claude', name: 'Claude Code · Personal', provider: 'Claude Code', label: 'Personal', enabled: true, same_provider: true },
      { id: 'codex', name: 'Codex', provider: 'Codex', label: 'Default', enabled: true, same_provider: false },
    ],
    total: 4,
    indirect_total: 1,
    counts: { studio_agents: 1, teams: 1, routines: 1, chat_defaults: 1 },
  }
}

function makeOrphanReport() {
  return {
    dependencies: [
      {
        ref_id: 'studio_agent:code-reviewer',
        kind: 'studio_agent',
        group: 'studio_agents',
        name: 'Code Reviewer',
        context: 'Account removed',
        status: 'missing_account',
        current_account_id: 'claude-deleted',
        can_unbind: true,
        compatible_account_ids: ['claude'],
      },
      {
        ref_id: 'team_node:release-team:lead',
        kind: 'team_node',
        group: 'teams',
        name: 'Release Team',
        context: 'Release lead · Account removed',
        status: 'missing_account',
        current_account_id: 'claude-deleted',
        can_unbind: false,
        compatible_account_ids: ['claude', 'codex'],
      },
      {
        ref_id: 'routine:daily-triage',
        kind: 'routine',
        group: 'routines',
        name: 'Daily Triage',
        context: 'Account removed',
        status: 'missing_account',
        current_account_id: 'claude-deleted',
        can_unbind: false,
        compatible_account_ids: ['claude'],
      },
      {
        ref_id: 'chat_default:agent',
        kind: 'chat_default',
        group: 'chat_defaults',
        name: 'Chat default',
        context: 'No default account selected',
        status: 'unbound',
        current_account_id: null,
        can_unbind: false,
        compatible_account_ids: ['claude', 'codex'],
      },
    ],
    indirect_dependencies: [
      {
        ref_id: 'indirect:routine:nightly-review',
        kind: 'routine',
        name: 'Nightly Review',
        via_name: 'Code Reviewer',
        via_ref_id: 'studio_agent:code-reviewer',
        context: 'Scheduled routine · via Code Reviewer',
      },
    ],
    replacement_accounts: [
      { id: 'claude', name: 'Claude Code · Personal', provider: 'Claude Code', label: 'Personal', enabled: true, same_provider: true },
      { id: 'codex', name: 'Codex', provider: 'Codex', label: 'Default', enabled: true, same_provider: false },
    ],
    total: 4,
    indirect_total: 1,
    counts: { studio_agents: 1, teams: 1, routines: 1, chat_defaults: 1 },
  }
}

async function setupWorld(page, { theme = 'light', initialOrphans = null, failFirstDeleteWithConflict = false } = {}) {
  const workAccount = {
    id: 'claude-work',
    name: 'Claude Code · Work',
    harness_id: 'claude',
    runtime: 'cli',
    enabled: true,
    account: { label: 'Work' },
  }
  const roster = [...ROSTER, workAccount]
  const catalog = structuredClone(CATALOG)
  catalog.installed[0].accounts_supported = true
  catalog.installed[0].agents = [
    { id: 'claude', name: 'Claude Code', enabled: true, default: false, removable: true, account_explicit: false, account: null, relinkable: false },
    { id: 'claude-work', name: 'Claude Code · Work', enabled: true, default: true, removable: true, account_explicit: true, account: { label: 'Work' }, relinkable: false },
  ]
  let depReport = makeSampleDependencies('claude-work')
  let orphanReport = initialOrphans ? structuredClone(initialOrphans) : {
    dependencies: [],
    indirect_dependencies: [],
    replacement_accounts: depReport.replacement_accounts,
    total: 0,
    indirect_total: 0,
    counts: { studio_agents: 0, teams: 0, routines: 0, chat_defaults: 0 },
  }
  let deleteConflictPending = failFirstDeleteWithConflict
  const deleteUrls = []

  const { writes } = await stubConnect(page, {
    theme,
    roster,
    catalog,
    statuses: {
      ...STATUSES,
      'claude-work': { id: 'claude-work', installed: true, logged_in: true, email: 'work@example.test', login_available: true },
    },
    onWrite: ({ method, path, body }) => {
      if (method === 'POST' && path === '/api/account-dependencies/rebind') {
        const decisions = Array.isArray(body?.decisions) ? body.decisions : []
        const reboundIds = new Set(decisions.filter((d) => d.action === 'rebind').map((d) => d.ref_id))
        const unboundIds = new Set(decisions.filter((d) => d.action === 'leave_unbound').map((d) => d.ref_id))
        depReport = {
          ...depReport,
          dependencies: depReport.dependencies.filter((d) => !reboundIds.has(d.ref_id) && !unboundIds.has(d.ref_id)),
        }
        depReport.total = depReport.dependencies.length
        orphanReport = {
          ...orphanReport,
          dependencies: orphanReport.dependencies.filter((d) => !reboundIds.has(d.ref_id) && !unboundIds.has(d.ref_id)),
        }
        orphanReport.total = orphanReport.dependencies.length
        orphanReport.counts = {
          studio_agents: orphanReport.dependencies.filter((d) => d.group === 'studio_agents').length,
          teams: orphanReport.dependencies.filter((d) => d.group === 'teams').length,
          routines: orphanReport.dependencies.filter((d) => d.group === 'routines').length,
          chat_defaults: orphanReport.dependencies.filter((d) => d.group === 'chat_defaults').length,
        }
        return {
          json: {
            updated: decisions.filter((d) => d.action === 'rebind'),
            left_unbound: decisions.filter((d) => d.action === 'leave_unbound'),
            rebound_count: reboundIds.size,
            left_unbound_count: unboundIds.size,
          },
        }
      }
      if (method === 'DELETE' && path === '/api/registry/roster/claude-work') {
        if (deleteConflictPending) {
          deleteConflictPending = false
          depReport = {
            ...depReport,
            dependencies: [
              {
                ref_id: 'studio_agent:late-agent',
                kind: 'studio_agent',
                group: 'studio_agents',
                name: 'Late Agent',
                context: 'Studio agent',
                status: 'bound',
                current_account_id: 'claude-work',
                can_unbind: true,
                compatible_account_ids: ['claude'],
              },
            ],
            indirect_dependencies: [],
            total: 1,
            indirect_total: 0,
            counts: { studio_agents: 1, teams: 0, routines: 0, chat_defaults: 0 },
          }
          return {
            status: 409,
            json: { detail: 'New items now use this account. Review them before removing.' },
          }
        }
        const idx = roster.findIndex((a) => a.id === 'claude-work')
        if (idx >= 0) roster.splice(idx, 1)
        catalog.installed[0].agents = catalog.installed[0].agents.filter((a) => a.id !== 'claude-work')
        return { json: { deleted: true, id: 'claude-work' } }
      }
      return null
    },
  })

  // Record exact DELETE query params (check_dependents & skip_ref) without intercepting fulfillment.
  page.on('request', (req) => {
    if (req.method() === 'DELETE' && req.url().includes('/api/registry/roster/claude-work')) {
      deleteUrls.push(req.url())
    }
  })

  await page.route('**/api/account-dependencies/orphans', (route) => route.fulfill({ json: orphanReport }))
  await page.route('**/api/account-dependencies/claude-work', (route) => route.fulfill({ json: depReport }))
  await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
  await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  await page.route('**/api/structures', (route) => route.fulfill({ json: [] }))
  await page.route('**/api/routines', (route) => route.fulfill({ json: { routines: [] } }))
  await page.route('**/api/hermes-import/routines', (route) => route.fulfill({ json: { routines: [] } }))

  await page.setViewportSize({ width: 1280, height: 820 })
  return { writes, deleteUrls }
}

test('shows direct and indirect dependencies before removal, enforces explicit choices, and captures light & dark chosen states', async ({ page }) => {
  const shotDir = process.env.NABLA_ACCOUNT_DEP_SCREENSHOTS
  if (shotDir) mkdirSync(shotDir, { recursive: true })

  for (const theme of ['light', 'dark']) {
    const { writes, deleteUrls } = await setupWorld(page, { theme })

    await page.goto('/')
    await openConnectAgents(page)
    const row = page.getByTestId('connect-account-claude-work')
    await expect(row).toBeVisible()

    await row.getByRole('button', { name: /More actions for/ }).click()
    await page.getByRole('menuitem', { name: 'Remove account', exact: true }).click()

    const dialog = page.getByTestId('account-dependency-dialog')
    await expect(dialog).toBeVisible()

    // Direct dependencies and separated indirect dependents are visible with human-friendly copy only
    await expect(dialog.getByTestId('dependency-group-studio_agents')).toContainText('Code Reviewer')
    await expect(dialog.getByTestId('dependency-group-teams')).toContainText('Release Team')
    await expect(dialog.getByTestId('dependency-group-routines')).toContainText('Daily Triage')
    await expect(dialog.getByTestId('dependency-group-chat_defaults')).toContainText('Chat default')
    await expect(dialog.getByTestId('dependency-group-indirect')).toContainText('Nightly Review')
    await expect(dialog.getByTestId('dependency-group-indirect')).toContainText('via Code Reviewer')
    await expect(dialog).not.toContainText('studio_agent:')
    await expect(dialog).not.toContainText('claude-work')

    // No-auto-switch guarantee: every selector starts empty and Remove is disabled until explicit choices are made
    const studioSel = dialog.getByTestId('dependency-select-studio_agent:code-reviewer')
    const teamSel = dialog.getByTestId('dependency-select-team_node:release-team:lead')
    const routineSel = dialog.getByTestId('dependency-select-routine:daily-triage')
    const chatSel = dialog.getByTestId('dependency-select-chat_default:agent')
    await expect(studioSel).toHaveValue('')
    await expect(teamSel).toHaveValue('')
    await expect(routineSel).toHaveValue('')
    await expect(chatSel).toHaveValue('')

    // P2-6: Leave unbound is offered ONLY where can_unbind=true; teams/routines offer Skip for now instead
    await expect(studioSel.locator('option[value="__unbound__"]')).toHaveCount(1)
    await expect(chatSel.locator('option[value="__unbound__"]')).toHaveCount(1)
    await expect(teamSel.locator('option[value="__unbound__"]')).toHaveCount(0)
    await expect(teamSel.locator('option[value="__skip__"]')).toHaveCount(1)
    await expect(routineSel.locator('option[value="__unbound__"]')).toHaveCount(0)
    await expect(routineSel.locator('option[value="__skip__"]')).toHaveCount(1)

    const confirmBtn = dialog.getByTestId('account-dependency-confirm')
    await expect(confirmBtn).toBeDisabled()
    await expect(dialog.getByTestId('account-dependency-remaining')).toHaveText('4 left to choose')

    if (shotDir) {
      await page.screenshot({ path: join(shotDir, `inspector-remove-${theme}.png`), animations: 'disabled' })
    }

    // Apply one choice to all, then override one item to Codex and Chat default to Leave unbound
    await dialog.getByTestId('dependency-bulk-select').selectOption('claude')
    await dialog.getByTestId('dependency-bulk-apply').click()
    await expect(studioSel).toHaveValue('claude')
    await expect(teamSel).toHaveValue('claude')
    await expect(routineSel).toHaveValue('claude')
    await expect(chatSel).toHaveValue('claude')

    await teamSel.selectOption('codex')
    await chatSel.selectOption('__unbound__')
    await expect(confirmBtn).toBeEnabled()
    await expect(confirmBtn).toHaveText('Rebind and remove')

    if (shotDir) {
      await page.screenshot({ path: join(shotDir, `rebinding-chosen-${theme}.png`), animations: 'disabled' })
    }

    await confirmBtn.click()
    await expect(dialog).toHaveCount(0)
    await expect(page.getByTestId('connect-account-claude-work')).toHaveCount(0)

    const rebindWrite = writes.find((w) => w.method === 'POST' && w.path === '/api/account-dependencies/rebind')
    expect(rebindWrite?.body).toEqual({
      source_account_id: 'claude-work',
      decisions: [
        { ref_id: 'studio_agent:code-reviewer', action: 'rebind', target_account_id: 'claude', expected_account_id: 'claude-work', expected_status: 'bound' },
        { ref_id: 'team_node:release-team:lead', action: 'rebind', target_account_id: 'codex', expected_account_id: 'claude-work', expected_status: 'bound' },
        { ref_id: 'routine:daily-triage', action: 'rebind', target_account_id: 'claude', expected_account_id: 'claude-work', expected_status: 'bound' },
        { ref_id: 'chat_default:agent', action: 'leave_unbound', expected_account_id: 'claude-work', expected_status: 'bound' },
      ],
    })
    expect(deleteUrls.some((u) => u.includes('check_dependents=true'))).toBe(true)
  }
})

test('leaves unbindable items unbound and skips non-unbindable items cleanly across light and dark themes', async ({ page }) => {
  const shotDir = process.env.NABLA_ACCOUNT_DEP_SCREENSHOTS
  if (shotDir) mkdirSync(shotDir, { recursive: true })

  for (const theme of ['light', 'dark']) {
    const { writes, deleteUrls } = await setupWorld(page, { theme })

    await page.goto('/')
    await openConnectAgents(page)
    const row = page.getByTestId('connect-account-claude-work')
    await row.getByRole('button', { name: /More actions for/ }).click()
    await page.getByRole('menuitem', { name: 'Remove account', exact: true }).click()

    const dialog = page.getByTestId('account-dependency-dialog')
    await expect(dialog).toBeVisible()

    // Bulk option sets Leave unbound where supported and Skip for now on teams/routines
    await dialog.getByTestId('dependency-bulk-select').selectOption('__skip__')
    await dialog.getByTestId('dependency-bulk-apply').click()

    await expect(dialog.getByTestId('dependency-select-studio_agent:code-reviewer')).toHaveValue('__unbound__')
    await expect(dialog.getByTestId('dependency-select-chat_default:agent')).toHaveValue('__unbound__')
    await expect(dialog.getByTestId('dependency-select-team_node:release-team:lead')).toHaveValue('__skip__')
    await expect(dialog.getByTestId('dependency-select-routine:daily-triage')).toHaveValue('__skip__')

    const confirmBtn = dialog.getByTestId('account-dependency-confirm')
    await expect(confirmBtn).toBeEnabled()
    await expect(confirmBtn).toHaveText('Remove')

    if (shotDir) {
      await page.screenshot({ path: join(shotDir, `rebinding-unbound-${theme}.png`), animations: 'disabled' })
    }

    await confirmBtn.click()
    await expect(dialog).toHaveCount(0)

    // Only genuinely unbindable items are sent to /rebind (team & routine are skipped, not fake-unbound)
    const rebindWrite = writes.find((w) => w.method === 'POST' && w.path === '/api/account-dependencies/rebind')
    expect(rebindWrite?.body).toEqual({
      source_account_id: 'claude-work',
      decisions: [
        { ref_id: 'studio_agent:code-reviewer', action: 'leave_unbound', expected_account_id: 'claude-work', expected_status: 'bound' },
        { ref_id: 'chat_default:agent', action: 'leave_unbound', expected_account_id: 'claude-work', expected_status: 'bound' },
      ],
    })
    // DELETE carries check_dependents=true plus explicit skip_ref entries for skipped team/routine
    const delUrl = deleteUrls[deleteUrls.length - 1] || ''
    expect(delUrl).toContain('check_dependents=true')
    expect(delUrl).toContain('skip_ref=team_node%3Arelease-team%3Alead')
    expect(delUrl).toContain('skip_ref=routine%3Adaily-triage')
  }
})

test('reloads inspector on 409 conflict when a new dependent appears before removal', async ({ page }) => {
  await setupWorld(page, { theme: 'light', failFirstDeleteWithConflict: true })

  await page.goto('/')
  await openConnectAgents(page)
  const row = page.getByTestId('connect-account-claude-work')
  await row.getByRole('button', { name: /More actions for/ }).click()
  await page.getByRole('menuitem', { name: 'Remove account', exact: true }).click()

  const dialog = page.getByTestId('account-dependency-dialog')
  await expect(dialog).toBeVisible()
  await dialog.getByTestId('dependency-bulk-select').selectOption('claude')
  await dialog.getByTestId('dependency-bulk-apply').click()
  await dialog.getByTestId('account-dependency-confirm').click()

  // Delete returned 409 -> dialog stays open, shows error notice, and surfaces the newly appeared item
  await expect(dialog).toBeVisible()
  await expect(dialog.getByTestId('account-dependency-error')).toContainText(/new items now use this account/i)
  await expect(dialog.getByTestId('dependency-row-studio_agent:late-agent')).toContainText('Late Agent')
})

test('an agent can move to another company, and the window names the model it would run on', async ({ page }) => {
  const { writes } = await setupWorld(page)
  const report = makeSampleDependencies('claude-work')
  report.dependencies = [{ ref_id: 'chat_agent:shop-helper', kind: 'chat_agent', group: 'studio_agents', name: 'Shop Helper', context: 'Specialized agent', status: 'bound',
    current_account_id: 'claude-work', can_unbind: true, compatible_account_ids: ['claude', 'codex'], moves: { codex: { model: 'model-x', label: 'Model X', effort: 'high' } } }]
  await page.route('**/api/account-dependencies/claude-work', (route) => route.fulfill({ json: report }))
  await page.goto('/')
  await openConnectAgents(page)
  await page.getByTestId('connect-account-claude-work').getByRole('button', { name: /More actions for/ }).click()
  await page.getByRole('menuitem', { name: 'Replace account…', exact: true }).click()
  const row = page.getByTestId('dependency-row-chat_agent:shop-helper')
  const target = page.getByTestId('dependency-select-chat_agent:shop-helper')
  await target.selectOption('claude')
  await expect(row).toContainText('Specialized agent')
  await target.selectOption('codex')
  await expect(row).toContainText('Model X · High')
  await page.getByTestId('dependency-apply-button').click()
  await expect(page.getByTestId('account-dependency-dialog')).toHaveCount(0)
  expect(writes.find((w) => w.path === '/api/account-dependencies/rebind')?.body).toEqual({ source_account_id: 'claude-work', decisions: [
    { ref_id: 'chat_agent:shop-helper', action: 'rebind', target_account_id: 'codex', model: 'model-x', effort: 'high', expected_account_id: 'claude-work', expected_status: 'bound' }] })
})

test('surfaces already-orphaned items on Agent Hub and lets users recover them explicitly', async ({ page }) => {
  const shotDir = process.env.NABLA_ACCOUNT_DEP_SCREENSHOTS
  if (shotDir) mkdirSync(shotDir, { recursive: true })

  for (const theme of ['light', 'dark']) {
    const { writes } = await setupWorld(page, { theme, initialOrphans: makeOrphanReport() })
    await page.goto('/')
    await railItem(page, 'Agent Hub').click()

    const notice = page.getByTestId('agent-hub-orphan-notice')
    await expect(notice).toBeVisible()
    await expect(notice).toContainText('4 items need an account')

    await page.getByTestId('agent-hub-orphan-review').click()
    const dialog = page.getByTestId('account-dependency-dialog')
    await expect(dialog).toBeVisible()
    await expect(dialog.getByTestId('dependency-apply-button')).toBeDisabled()

    // Already-unbound chat_default does NOT offer Leave unbound again
    await expect(dialog.getByTestId('dependency-select-chat_default:agent').locator('option[value="__unbound__"]')).toHaveCount(0)

    if (shotDir) {
      await page.screenshot({ path: join(shotDir, `orphans-recovery-${theme}.png`), animations: 'disabled' })
    }

    await dialog.getByTestId('dependency-bulk-select').selectOption('claude')
    await dialog.getByTestId('dependency-bulk-apply').click()
    await expect(dialog.getByTestId('dependency-apply-button')).toBeEnabled()
    await dialog.getByTestId('dependency-apply-button').click()

    await expect(dialog).toHaveCount(0)
    await expect(notice).toHaveCount(0)
    const rebindWrite = writes.find((w) => w.method === 'POST' && w.path === '/api/account-dependencies/rebind')
    expect(rebindWrite?.body?.decisions).toHaveLength(4)
  }
})

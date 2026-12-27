// Providers key-save next step — checks key validity, lists agent-capable
// provider models (or handles providers with no model list / not runnable yet),
// lets the user pick a model via ModelCombobox, and hands off
// { provider, providerLabel, model } through the isolated Studio entry point
// without ever exposing or passing the key value itself.
import { test, expect } from './nablaTest.js'
import { pickProvider } from './frame.js'
import { KEYS, openSettings, stubConnect } from './settingsConnectFixtures.js'

const SYNTHETIC_KEY = 'sk-synthetic-connect-test-0001'
const SYNTHETIC_OTHER_KEY = 'sk-synthetic-connect-in-progress-0002'
const HANDOFF_MODULE = '/src/features/agent-hub/connect/studioAgentHandoff.js'

const ALL_PROVIDER_KEYS = {
  ...KEYS,
  keys: [
    ...KEYS.keys.map((k) => (k.env === 'DEEPSEEK_API_KEY' ? { ...k, configured: false, source: null, masked: null } : k)),
    {
      env: 'OPENROUTER_API_KEY',
      label: 'OpenRouter',
      provider: 'openrouter',
      purpose: null,
      docs_url: 'https://openrouter.ai/settings/keys',
      models: ['openrouter-api'],
      configured: false,
      masked: null,
      source: null,
      shadowed: false,
    },
    {
      env: 'SAKANA_API_KEY',
      label: 'Sakana AI',
      provider: 'sakana',
      purpose: null,
      docs_url: 'https://console.sakana.ai/',
      models: ['sakana-api'],
      configured: false,
      masked: null,
      source: null,
      shadowed: false,
    },
    {
      env: 'MOONSHOT_API_KEY',
      label: 'Moonshot',
      provider: 'moonshot',
      purpose: null,
      docs_url: null,
      models: [],
      configured: false,
      masked: null,
      source: null,
      shadowed: false,
    },
  ],
}

async function noSecretAnywhere(page, secret) {
  expect(await page.content()).not.toContain(secret)
  const stores = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }))
  expect(stores).not.toContain(secret)
}

async function setStudioOpener(page, mode) {
  await page.evaluate(async ({ modPath, openerMode }) => {
    const mod = await import(modPath)
    if (window.__connectTestUnregisterStudio) {
      window.__connectTestUnregisterStudio()
      window.__connectTestUnregisterStudio = null
    }
    window.__connectHandoffDrafts = []
    if (openerMode === 'none') {
      mod.registerStudioAgentBuilder(null)
      return
    }
    if (openerMode === 'accept') {
      window.__connectTestUnregisterStudio = mod.registerStudioAgentBuilder(async (draft) => {
        window.__connectHandoffDrafts.push(draft)
        return { ok: true, draft: { provider: draft.provider, providerLabel: draft.providerLabel, model: draft.model } }
      })
      return
    }
    if (openerMode === 'unsupported-raw-error') {
      window.__connectTestUnregisterStudio = mod.registerStudioAgentBuilder(async (draft) => {
        window.__connectHandoffDrafts.push(draft)
        return {
          ok: false,
          reason: 'unsupported_model',
          title: 'RAW_STUDIO_ERROR_TITLE_422',
          detail: 'RAW_STUDIO_STACKTRACE',
          message: 'RAW_STUDIO_MSG',
        }
      })
    }
  }, { modPath: HANDOFF_MODULE, openerMode: mode })
}

async function setupConnectWithProviderModels(page, { theme = 'light', providerModelsHandler, registryModels = [], onApiKeyPut } = {}) {
  const modelCalls = []
  const { writes, state } = await stubConnect(page, {
    theme,
    keys: ALL_PROVIDER_KEYS,
    onWrite: async ({ method, path, body, state: s }) => {
      if (method !== 'PUT' || path !== '/api/settings/api-keys') return null
      if (onApiKeyPut) await onApiKeyPut({ body, state: s })
      const [[name, value]] = Object.entries(body.keys)
      s.keys.keys = s.keys.keys.map((k) => (k.env === name ? { ...k, configured: Boolean(value), source: value ? 'keyring' : null } : k))
      return { json: { ok: true, changed: [name], keys: s.keys.keys, secure_storage: s.keys.secure_storage } }
    },
  })
  // Override /api/registry/models and /api/registry/providers/:id/models (most recently registered route runs first).
  await page.route('**/api/registry/models', (route) => route.fulfill({ json: registryModels }))
  await page.route('**/api/registry/providers/*/models*', async (route) => {
    const url = new URL(route.request().url())
    const match = url.pathname.match(/\/api\/registry\/providers\/([^/]+)\/models$/)
    const providerId = match ? decodeURIComponent(match[1]) : ''
    const verifyKey = url.searchParams.get('verify_key')
    const role = url.searchParams.get('role')
    modelCalls.push({ providerId, verifyKey, role })
    const answer = providerModelsHandler ? await providerModelsHandler({ providerId, verifyKey, role, callCount: modelCalls.length }) : null
    if (answer) return route.fulfill(answer)
    return route.fulfill({ json: { ok: true, models: ['model-alpha', 'model-beta'], error: null } })
  })
  return { writes, state, modelCalls }
}

// The key field of a provider opens as soon as its key is picked in Providers (D760). Settings › API keys opens it from the row's button.
async function saveProviderKey(setup, env) {
  await pickProvider(setup, `key-${env}`)
  await saveKey(setup, env)
}

async function saveKey(container, env) {
  const input = container.getByTestId(`connect-key-${env}`).getByTestId('key-input')
  await expect(input).toBeFocused()
  await input.fill(SYNTHETIC_KEY)
  await container.getByTestId(`connect-key-${env}`).getByTestId('key-save').click()
}

test('registered Studio opener receives provider and model only — never the key — and closes the panel', async ({ page }) => {
  const { writes, modelCalls } = await setupConnectWithProviderModels(page, {
    registryModels: [
      { id: 'openai-api', provider: 'openai', interface: 'api', api: { api_key_env: 'OPENAI_API_KEY', model: 'model-beta' } },
    ],
    providerModelsHandler: () => ({ json: { ok: true, models: ['model-alpha', 'model-beta'], error: null } }),
  })
  const setup = await openSettings(page, 'connect')
  await setStudioOpener(page, 'accept')

  await saveProviderKey(setup, 'OPENAI_API_KEY')

  const next = setup.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('connect-api-key-next')
  await expect(next).toHaveAttribute('data-status', 'ready')
  await expect(next).toHaveAttribute('data-key-verified', 'true')
  await expect(next.getByTestId('key-saved-status')).toContainText('Key verified')
  await expect(next.getByTestId('key-model-input')).toHaveValue('model-beta')
  expect(modelCalls.length).toBeGreaterThanOrEqual(1)
  for (const call of modelCalls) {
    expect(call).toEqual({ providerId: 'openai', verifyKey: '1', role: 'agent' })
  }
  expect(writes.find((w) => w.path === '/api/settings/api-keys')?.body).toEqual({
    keys: { OPENAI_API_KEY: SYNTHETIC_KEY },
    store: 'keyring',
  })

  // Open shared ModelCombobox dropdown and switch model.
  await next.getByTestId('key-model-input').click()
  const list = next.getByTestId('key-model-input-list')
  await expect(list).toBeVisible()
  await list.getByRole('option', { name: 'model-alpha' }).click()
  await expect(next.getByTestId('key-model-input')).toHaveValue('model-alpha')

  // Hand off to the registered Studio opener.
  await next.getByTestId('key-make-agent').click()
  await expect(next).toHaveCount(0)

  const drafts = await page.evaluate(() => window.__connectHandoffDrafts)
  expect(drafts).toEqual([{ provider: 'openai', providerLabel: 'OpenAI', model: 'model-alpha' }])
  expect(JSON.stringify(drafts)).not.toContain(SYNTHETIC_KEY)
  await noSecretAnywhere(page, SYNTHETIC_KEY)
})

test('when Studio opener is not registered yet, shows an honest unavailable notice instead of a dead Make agent button', async ({ page }) => {
  await setupConnectWithProviderModels(page, {
    providerModelsHandler: () => ({ json: { ok: true, models: ['model-alpha', 'model-beta'], error: null } }),
  })
  const setup = await openSettings(page, 'connect')
  await setStudioOpener(page, 'none')

  await saveProviderKey(setup, 'OPENAI_API_KEY')

  const next = setup.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('connect-api-key-next')
  await expect(next).toHaveAttribute('data-status', 'ready')
  await expect(next).toHaveAttribute('data-key-verified', 'true')
  await expect(next.getByTestId('key-model-input')).toHaveValue('model-alpha')
  await expect(next.getByTestId('key-make-agent')).toHaveCount(0)
  await expect(next.getByTestId('key-handoff-notice')).toContainText("Agent setup isn't available yet")
  await noSecretAnywhere(page, SYNTHETIC_KEY)
})

test('Studio refusal shows plain-language message and never exposes raw Studio error text', async ({ page }) => {
  await setupConnectWithProviderModels(page, {
    providerModelsHandler: () => ({ json: { ok: true, models: ['model-alpha'], error: null } }),
  })
  const setup = await openSettings(page, 'connect')
  await setStudioOpener(page, 'unsupported-raw-error')

  await saveProviderKey(setup, 'OPENAI_API_KEY')
  const next = setup.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('connect-api-key-next')
  await expect(next).toHaveAttribute('data-status', 'ready')

  await next.getByTestId('key-make-agent').click()
  const notice = next.getByTestId('key-handoff-notice')
  await expect(notice).toContainText("Studio can't use this model yet")
  await expect(notice).toContainText('No agent was created with a different model')
  const body = await next.innerText()
  expect(body).not.toContain('RAW_STUDIO')
  expect(body).not.toContain('422')
})

test('a late key-save response does not overwrite a newer panel opened in the meantime', async ({ page }) => {
  let releaseXaiSave = null
  const xaiSaved = new Promise((resolve) => { releaseXaiSave = resolve })
  await setupConnectWithProviderModels(page, {
    onApiKeyPut: async ({ body }) => {
      if (body.keys.XAI_API_KEY) await xaiSaved
    },
  })
  const setup = await openSettings(page, 'connect')

  // Start saving xAI, then immediately open OpenAI and start typing before xAI finishes.
  await saveProviderKey(setup, 'XAI_API_KEY')
  await expect(setup.getByTestId('connect-pick-key-XAI_API_KEY')).toHaveCount(0)
  await pickProvider(setup, 'key-OPENAI_API_KEY')
  const openaiInput = setup.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('key-input')
  await expect(openaiInput).toBeVisible()
  await openaiInput.fill(SYNTHETIC_OTHER_KEY)

  // Now complete the stale xAI save: its row joins the list, and OpenAI's input is untouched.
  releaseXaiSave()
  await expect(setup.getByTestId('connect-pick-key-XAI_API_KEY')).toBeVisible()
  await expect(openaiInput).toBeVisible()
  await expect(openaiInput).toHaveValue(SYNTHETIC_OTHER_KEY)
  await expect(setup.getByTestId('connect-api-key-next')).toHaveCount(0)
})

test('invalid key shows a clear message with Replace key returning to the input', async ({ page }) => {
  await setupConnectWithProviderModels(page, {
    providerModelsHandler: () => ({ json: { ok: false, models: [], error: 'api 401' } }),
  })
  const setup = await openSettings(page, 'connect')
  await saveProviderKey(setup, 'OPENAI_API_KEY')

  const row = setup.getByTestId('connect-key-OPENAI_API_KEY')
  const next = row.getByTestId('connect-api-key-next')
  await expect(next).toHaveAttribute('data-status', 'invalid-key')
  await expect(next).toHaveAttribute('data-key-verified', 'false')
  await expect(next.getByTestId('key-check-status')).toContainText("That key wasn't accepted")
  expect(await next.innerText()).not.toContain('401')

  await next.getByTestId('key-replace-again').click()
  await expect(row.getByTestId('key-input')).toBeFocused()
  await noSecretAnywhere(page, SYNTHETIC_KEY)
})

test('network failure shows Retry and recovers when the provider becomes reachable', async ({ page }) => {
  let shouldFail = true
  await setupConnectWithProviderModels(page, {
    providerModelsHandler: () => {
      if (shouldFail) return { json: { ok: false, models: [], error: 'api connection failed' } }
      return { json: { ok: true, models: ['vendor/model-one', 'vendor/model-two'], error: null } }
    },
  })
  const setup = await openSettings(page, 'connect')
  await saveProviderKey(setup, 'OPENROUTER_API_KEY')

  const next = setup.getByTestId('connect-key-OPENROUTER_API_KEY').getByTestId('connect-api-key-next')
  await expect(next).toHaveAttribute('data-status', 'network-error')
  await expect(next).toHaveAttribute('data-key-verified', 'false')
  await expect(next.getByTestId('key-check-status')).toContainText("Couldn't reach OpenRouter")

  shouldFail = false
  await next.getByTestId('key-check-retry').click()
  await expect(next).toHaveAttribute('data-status', 'ready')
  await expect(next).toHaveAttribute('data-key-verified', 'true')
  await expect(next.getByTestId('key-model-input')).toHaveValue('vendor/model-one')
})

test('empty model list, unverified 404 no-list provider, and not-runnable provider show clear states', async ({ page }) => {
  await setupConnectWithProviderModels(page, {
    providerModelsHandler: ({ providerId }) => {
      if (providerId === 'xai') return { json: { ok: false, models: [], error: 'api: empty model list' } }
      if (providerId === 'sakana') return { json: { ok: false, models: [], error: 'api 404' } }
      return { json: { ok: true, models: ['model-a'], error: null } }
    },
  })
  const setup = await openSettings(page, 'connect')
  await setStudioOpener(page, 'accept')

  // Empty model list (xAI)
  await saveProviderKey(setup, 'XAI_API_KEY')
  const xaiNext = setup.getByTestId('connect-key-XAI_API_KEY').getByTestId('connect-api-key-next')
  await expect(xaiNext).toHaveAttribute('data-status', 'no-models')
  await expect(xaiNext).toHaveAttribute('data-key-verified', 'true')
  await expect(xaiNext.getByTestId('key-check-status')).toContainText('No models available for this key')
  await xaiNext.getByTestId('key-done').click()

  // Provider returning 404 (Sakana) — NEVER marked as verified!
  await saveProviderKey(setup, 'SAKANA_API_KEY')
  const sakanaNext = setup.getByTestId('connect-key-SAKANA_API_KEY').getByTestId('connect-api-key-next')
  await expect(sakanaNext).toHaveAttribute('data-status', 'no-list')
  await expect(sakanaNext).toHaveAttribute('data-key-verified', 'false')
  await expect(sakanaNext.getByTestId('key-check-status')).toHaveAttribute('data-tone', 'warn')
  await expect(sakanaNext.getByTestId('key-check-status')).toContainText("Key saved, but couldn't be checked")
  await expect(sakanaNext.getByTestId('key-make-agent')).toBeDisabled()
  await sakanaNext.getByTestId('key-model-input').fill('custom-model')
  await expect(sakanaNext.getByTestId('key-make-agent')).toBeEnabled()
  await sakanaNext.getByTestId('key-done').click()

  // Provider not runnable yet (Moonshot)
  await saveProviderKey(setup, 'MOONSHOT_API_KEY')
  const moonshotNext = setup.getByTestId('connect-key-MOONSHOT_API_KEY').getByTestId('connect-api-key-next')
  await expect(moonshotNext).toHaveAttribute('data-status', 'not-runnable')
  await expect(moonshotNext).toHaveAttribute('data-key-verified', 'false')
  await expect(moonshotNext.getByTestId('key-check-status')).toContainText("Moonshot agents aren't ready to run yet")
  await expect(moonshotNext.getByTestId('key-make-agent')).toHaveCount(0)
})

test('opening Make agent from an existing configured key omits just-saved copy', async ({ page }) => {
  await setupConnectWithProviderModels(page, {
    providerModelsHandler: () => ({ json: { ok: true, models: ['model-alpha'], error: null } }),
  })
  const setup = await openSettings(page, 'connect')
  await setStudioOpener(page, 'none')

  // No agent uses this key yet, so making one is the button of the pane, not a menu item.
  await pickProvider(setup, 'key-ANTHROPIC_API_KEY')
  await setup.getByTestId('connect-key-ANTHROPIC_API_KEY-make-agent').click()

  const next = setup.getByTestId('connect-key-ANTHROPIC_API_KEY').getByTestId('connect-api-key-next')
  await expect(next).toHaveAttribute('data-status', 'ready')
  const text = await next.innerText()
  expect(text).toContain('Key verified')
  expect(text).toContain("Agent setup isn't available yet")
  expect(text).not.toContain('Key saved')
  expect(text).not.toContain('Your key is saved')
})

test('non-provider utility key in Settings › API keys keeps the simple close and toast flow', async ({ page }) => {
  await setupConnectWithProviderModels(page)
  const pane = await openSettings(page, 'keys')
  await pane.getByTestId('connect-key-AA_API_KEY-pill').click()
  await saveKey(pane, 'AA_API_KEY')
  await expect(pane.getByTestId('connect-api-key-next')).toHaveCount(0)
  await expect(page.getByText('Saved the Artificial Analysis key')).toBeVisible()
})

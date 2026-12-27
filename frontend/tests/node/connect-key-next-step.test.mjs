import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import {
  buildStudioAgentDraft,
  handOffToStudioAgentBuilder,
  isStudioAgentBuilderAvailable,
  registerStudioAgentBuilder,
  subscribeStudioAgentBuilder,
} from '../../src/features/agent-hub/connect/studioAgentHandoff.js'
import {
  canSubmitModel,
  catalogModelsForRow,
  classifyCheckResult,
  fallbackNoListState,
  hasLiveModelEndpoint,
  isProviderNotRunnable,
  notRunnableState,
  pickDefaultModel,
  providerIdForHandoff,
  supportsAgentNextStep,
} from '../../src/features/agent-hub/connect/keyNextStepModel.js'

const SYNTHETIC_KEY = 'sk-synthetic-test-only-0000'

describe('studioAgentHandoff', () => {
  test('allowlists only provider, providerLabel, and model — never passes key material', () => {
    const draft = buildStudioAgentDraft({
      provider: ' deepseek ',
      providerLabel: ' DeepSeek ',
      model: ' model-a ',
      apiKey: SYNTHETIC_KEY,
      key: SYNTHETIC_KEY,
      token: SYNTHETIC_KEY,
      secret: SYNTHETIC_KEY,
      env: 'DEEPSEEK_API_KEY',
      value: SYNTHETIC_KEY,
    })
    assert.deepEqual(draft, { provider: 'deepseek', providerLabel: 'DeepSeek', model: 'model-a' })
    assert.equal(JSON.stringify(draft).includes(SYNTHETIC_KEY), false)
    assert.equal(Object.keys(draft).sort().join(','), 'model,provider,providerLabel')
  })

  test('returns null draft when provider or model is missing', () => {
    assert.equal(buildStudioAgentDraft({ provider: 'deepseek', model: '' }), null)
    assert.equal(buildStudioAgentDraft({ provider: '', model: 'model-a' }), null)
    assert.equal(buildStudioAgentDraft({}), null)
  })

  test('reports unavailable clearly when Studio builder is not registered yet', async () => {
    assert.equal(isStudioAgentBuilderAvailable(), false)
    const out = await handOffToStudioAgentBuilder({
      provider: 'deepseek',
      providerLabel: 'DeepSeek',
      model: 'model-a',
      apiKey: SYNTHETIC_KEY,
    })
    assert.equal(out.ok, false)
    assert.equal(out.reason, 'unavailable')
    assert.match(out.title, /isn't available yet/i)
    assert.equal(JSON.stringify(out).includes(SYNTHETIC_KEY), false)
  })

  test('plugs in Studio builder opener, notifies subscribers, forwards clean draft, and cleans up on unregister', async () => {
    const seen = []
    let changes = 0
    const unsub = subscribeStudioAgentBuilder(() => { changes += 1 })
    const unregister = registerStudioAgentBuilder(async (draft) => {
      seen.push(draft)
      return { ok: true }
    })
    try {
      assert.equal(changes, 1)
      assert.equal(isStudioAgentBuilderAvailable(), true)
      const out = await handOffToStudioAgentBuilder({
        provider: 'openrouter',
        providerLabel: 'OpenRouter',
        model: 'vendor/model-x',
        apiKey: SYNTHETIC_KEY,
      })
      assert.equal(out.ok, true)
      assert.deepEqual(seen, [{ provider: 'openrouter', providerLabel: 'OpenRouter', model: 'vendor/model-x' }])
      assert.equal(JSON.stringify(seen).includes(SYNTHETIC_KEY), false)
    } finally {
      unregister()
      unsub()
    }
    assert.equal(changes, 2)
    assert.equal(isStudioAgentBuilderAvailable(), false)
  })

  test('never surfaces raw Studio error strings and blocks silent model substitution', async () => {
    const missing = await handOffToStudioAgentBuilder({ provider: 'openai', model: '   ' })
    assert.equal(missing.ok, false)
    assert.equal(missing.reason, 'missing_selection')

    // Raw text on refusal must be ignored in favour of closed plain-language copy.
    const unregUnsupported = registerStudioAgentBuilder(async () => ({
      ok: false,
      reason: 'unsupported_model',
      title: 'RAW_HTTP_422_STACKTRACE',
      detail: 'RAW_INTERNAL_DETAIL',
      message: 'RAW_MESSAGE',
    }))
    try {
      const out = await handOffToStudioAgentBuilder({ provider: 'deepseek', providerLabel: 'DeepSeek', model: 'model-a' })
      assert.equal(out.ok, false)
      assert.equal(out.reason, 'unsupported_model')
      assert.match(out.title, /Studio can't use this model yet/i)
      assert.equal(JSON.stringify(out).includes('RAW_'), false)
    } finally {
      unregUnsupported()
    }

    // Unknown refusal reason falls back to generic plain-language copy.
    const unregUnknown = registerStudioAgentBuilder(async () => ({
      ok: false,
      reason: 'E_RPC_TIMEOUT_503',
      title: 'RAW_503',
      detail: 'RAW_503_DETAIL',
    }))
    try {
      const out = await handOffToStudioAgentBuilder({ provider: 'openai', providerLabel: 'OpenAI', model: 'model-a' })
      assert.equal(out.ok, false)
      assert.equal(out.title, "Couldn't open agent setup")
      assert.equal(JSON.stringify(out).includes('RAW_'), false)
    } finally {
      unregUnknown()
    }

    // Nested result.draft returned by Studio (PR #908 shape) is accepted for same provider/alias + model.
    const unregNestedOk = registerStudioAgentBuilder(async (draft) => ({
      ok: true,
      draft: { provider: 'xai', providerLabel: 'xAI', model: draft.model, extraSecret: SYNTHETIC_KEY },
    }))
    try {
      const out = await handOffToStudioAgentBuilder({ provider: 'grok', providerLabel: 'Grok', model: 'model-a' })
      assert.equal(out.ok, true)
      assert.deepEqual(out.draft, { provider: 'xai', providerLabel: 'xAI', model: 'model-a' })
      assert.equal(JSON.stringify(out).includes(SYNTHETIC_KEY), false)
    } finally {
      unregNestedOk()
    }

    // Defensive check against silent model/provider substitution in BOTH top-level and nested result.draft.
    const unregSwapTop = registerStudioAgentBuilder(async () => ({
      ok: true,
      provider: 'anthropic',
      model: 'substituted-other-model',
    }))
    try {
      const out = await handOffToStudioAgentBuilder({ provider: 'deepseek', providerLabel: 'DeepSeek', model: 'model-a' })
      assert.equal(out.ok, false)
      assert.equal(out.reason, 'model_mismatch')
      assert.match(out.detail, /No agent was created with a different model/i)
    } finally {
      unregSwapTop()
    }

    const unregSwapNested = registerStudioAgentBuilder(async () => ({
      ok: true,
      draft: { provider: 'deepseek', providerLabel: 'DeepSeek', model: 'silently-swapped-model' },
    }))
    try {
      const out = await handOffToStudioAgentBuilder({ provider: 'deepseek', providerLabel: 'DeepSeek', model: 'model-a' })
      assert.equal(out.ok, false)
      assert.equal(out.reason, 'model_mismatch')
      assert.match(out.detail, /No agent was created with a different model/i)
    } finally {
      unregSwapNested()
    }

    // PR #908 refusal reason codes map to plain language and respect justSaved: false copy.
    for (const [reason, expectedTitle] of [
      ['chat_unavailable', /Chat isn't ready yet/i],
      ['provider_not_runnable', /This provider isn't ready yet/i],
      ['custom_provider_needs_setup', /Custom providers need extra setup/i],
    ]) {
      const unregReason = registerStudioAgentBuilder(async () => ({ ok: false, reason, detail: 'RAW_908_TEXT' }))
      try {
        const savedOut = await handOffToStudioAgentBuilder({ provider: 'deepseek', providerLabel: 'DeepSeek', model: 'model-a' })
        assert.equal(savedOut.ok, false)
        assert.equal(savedOut.reason, reason)
        assert.match(savedOut.title, expectedTitle)
        assert.match(savedOut.detail, /^Your key is saved\. /)
        assert.equal(JSON.stringify(savedOut).includes('RAW_'), false)

        const existingOut = await handOffToStudioAgentBuilder(
          { provider: 'deepseek', providerLabel: 'DeepSeek', model: 'model-a' },
          { justSaved: false },
        )
        assert.equal(existingOut.ok, false)
        assert.equal(existingOut.reason, reason)
        assert.equal(existingOut.detail.includes('Your key is saved'), false)
      } finally {
        unregReason()
      }
    }

    // Thrown errors never leak stack/status codes.
    const unregThrow = registerStudioAgentBuilder(async () => {
      throw new Error('internal boom 500')
    })
    try {
      const failed = await handOffToStudioAgentBuilder({ provider: 'openai', providerLabel: 'OpenAI', model: 'model-a' })
      assert.equal(failed.ok, false)
      assert.equal(failed.reason, 'failed')
      assert.equal(failed.detail.includes('500'), false)
    } finally {
      unregThrow()
    }
  })
})

describe('keyNextStepModel', () => {
  const deepseekRow = { env: 'DEEPSEEK_API_KEY', label: 'DeepSeek', provider: 'deepseek', models: ['deepseek-api'], mcpOnly: false }
  const openrouterRow = { env: 'OPENROUTER_API_KEY', label: 'OpenRouter', provider: 'openrouter', models: ['openrouter-api'], mcpOnly: false }
  const googleRow = { env: 'GEMINI_API_KEY', label: 'Google', provider: 'google', models: ['gemini-api'], mcpOnly: false }
  const sakanaRow = { env: 'SAKANA_API_KEY', label: 'Sakana AI', provider: 'sakana', models: ['sakana-api'], mcpOnly: false }
  const moonshotRow = { env: 'MOONSHOT_API_KEY', label: 'Moonshot', provider: 'moonshot', models: [], mcpOnly: false }
  const aaRow = { env: 'AA_API_KEY', label: 'Artificial Analysis', provider: null, models: [], mcpOnly: false }
  const mcpRow = { env: 'TRACKER_TOKEN', label: 'MCP · tracker', provider: null, models: [], mcpOnly: true }
  const customRow = { env: 'MY_VENDOR_KEY', label: 'My Vendor', provider: null, models: ['my-agent'], mcpOnly: false }

  const registryModels = [
    { id: 'deepseek-api', provider: 'deepseek', interface: 'api', api: { api_key_env: 'DEEPSEEK_API_KEY', model: 'model-pref' }, submodels: ['model-pref', 'model-alt'] },
    { id: 'sakana-api', provider: 'sakana', interface: 'api', api: { api_key_env: 'SAKANA_API_KEY', model: 'model-sakana' } },
  ]

  test('supportsAgentNextStep targets provider/model keys and skips utility and MCP-only tokens', () => {
    for (const row of [deepseekRow, openrouterRow, googleRow, sakanaRow, moonshotRow, customRow]) {
      assert.equal(supportsAgentNextStep(row), true, row.env)
    }
    assert.equal(supportsAgentNextStep(aaRow), false)
    assert.equal(supportsAgentNextStep(mcpRow), false)
  })

  test('identifies live model endpoints vs non-runnable providers', () => {
    for (const row of [deepseekRow, openrouterRow, googleRow, sakanaRow]) {
      assert.equal(hasLiveModelEndpoint(row), true, row.provider)
      assert.equal(isProviderNotRunnable(row, registryModels), false, row.provider)
    }
    assert.equal(hasLiveModelEndpoint(moonshotRow), false)
    assert.equal(isProviderNotRunnable(moonshotRow, registryModels), true)
    assert.equal(hasLiveModelEndpoint(customRow), false)
    assert.equal(isProviderNotRunnable(customRow, registryModels), false)
  })

  test('classifies ready state as verified and prefers catalog default model when present', () => {
    const state = classifyCheckResult(deepseekRow, { ok: true, models: ['model-a', 'model-pref', 'model-z'] }, registryModels)
    assert.equal(state.status, 'ready')
    assert.equal(state.keyVerified, true)
    assert.equal(state.title, 'Key verified')
    assert.equal(state.defaultModel, 'model-pref')
    assert.equal(canSubmitModel(state, 'model-pref'), true)
    assert.equal(canSubmitModel(state, 'partial-query'), false)
    assert.equal(pickDefaultModel(['model-x', 'model-y'], openrouterRow, registryModels), 'model-x')
  })

  test('classifies invalid key, no models, network error, unverified 404 no-list, and not-runnable in plain language', () => {
    const invalid = classifyCheckResult(deepseekRow, { ok: false, error: 'api 401' }, registryModels)
    assert.equal(invalid.status, 'invalid-key')
    assert.equal(invalid.keyVerified, false)
    assert.equal(invalid.title.includes('401'), false)
    assert.equal(canSubmitModel(invalid, 'model-a'), false)

    const forbidden = classifyCheckResult(deepseekRow, { ok: false, error: 'api 403' }, registryModels)
    assert.equal(forbidden.status, 'invalid-key')
    assert.equal(forbidden.keyVerified, false)

    const empty = classifyCheckResult(deepseekRow, { ok: false, error: 'api: empty model list' }, registryModels)
    assert.equal(empty.status, 'no-models')
    assert.equal(empty.keyVerified, true)

    const noAgentModels = classifyCheckResult(deepseekRow, { ok: false, error: 'api: no agent-capable models found' }, registryModels)
    assert.equal(noAgentModels.status, 'no-models')
    assert.equal(noAgentModels.keyVerified, true)
    assert.match(noAgentModels.detail, /agents can use/i)

    const emptyOk = classifyCheckResult(deepseekRow, { ok: true, models: [] }, registryModels)
    assert.equal(emptyOk.status, 'no-models')
    assert.equal(emptyOk.keyVerified, true)

    const timeout = classifyCheckResult(deepseekRow, { ok: false, error: 'timeout' }, registryModels)
    assert.equal(timeout.status, 'network-error')
    assert.equal(timeout.keyVerified, false)
    assert.match(timeout.title, /in time/)

    const netErr = classifyCheckResult(deepseekRow, { ok: false, error: 'api connection failed' }, registryModels)
    assert.equal(netErr.status, 'network-error')
    assert.equal(netErr.keyVerified, false)
    assert.equal(netErr.title.includes('api'), false)

    const parseErr = classifyCheckResult(deepseekRow, { ok: false, error: 'api response parse failed' }, registryModels)
    assert.equal(parseErr.status, 'network-error')
    assert.equal(parseErr.keyVerified, false)
    assert.match(parseErr.title, /Couldn't read models from DeepSeek/)

    // A 404 must NEVER be treated as a verified key.
    const noListWithCatalog = classifyCheckResult(sakanaRow, { ok: false, error: 'api 404' }, registryModels)
    assert.equal(noListWithCatalog.status, 'no-list')
    assert.equal(noListWithCatalog.keyVerified, false)
    assert.match(noListWithCatalog.title, /couldn't be checked/i)
    assert.deepEqual(noListWithCatalog.models, ['model-sakana'])
    assert.equal(noListWithCatalog.defaultModel, 'model-sakana')
    assert.equal(canSubmitModel(noListWithCatalog, 'typed-custom-model'), true)

    const noListFromMenu = classifyCheckResult(sakanaRow, { ok: false, error: 'api 404' }, registryModels, { justSaved: false })
    assert.equal(noListFromMenu.status, 'no-list')
    assert.equal(noListFromMenu.keyVerified, false)
    assert.equal(noListFromMenu.title, "Key couldn't be checked")

    const noListBare = fallbackNoListState(customRow, registryModels)
    assert.equal(noListBare.status, 'no-list')
    assert.equal(noListBare.keyVerified, false)
    assert.deepEqual(noListBare.models, [])
    assert.equal(canSubmitModel(noListBare, 'my-model'), true)
    assert.equal(canSubmitModel(noListBare, '   '), false)

    const notRunnable = notRunnableState(moonshotRow)
    assert.equal(notRunnable.status, 'not-runnable')
    assert.equal(notRunnable.keyVerified, false)
    assert.match(notRunnable.title, /Moonshot/)
    assert.match(notRunnable.detail, /Your key is saved/)
    assert.equal(canSubmitModel(notRunnable, 'anything'), false)

    // Existing-key (justSaved: false) states must never falsely claim the key was just saved.
    for (const existingState of [
      notRunnableState(moonshotRow, { justSaved: false }),
      classifyCheckResult(deepseekRow, { ok: false, error: 'api 401' }, registryModels, { justSaved: false }),
      classifyCheckResult(deepseekRow, { ok: false, error: 'api: empty model list' }, registryModels, { justSaved: false }),
      classifyCheckResult(deepseekRow, { ok: false, error: 'api: no agent-capable models found' }, registryModels, { justSaved: false }),
      classifyCheckResult(deepseekRow, { ok: false, error: 'api response parse failed' }, registryModels, { justSaved: false }),
      classifyCheckResult(deepseekRow, { ok: false, error: 'timeout' }, registryModels, { justSaved: false }),
      classifyCheckResult(deepseekRow, { ok: false, error: 'api connection failed' }, registryModels, { justSaved: false }),
      classifyCheckResult(sakanaRow, { ok: false, error: 'api 404' }, registryModels, { justSaved: false }),
    ]) {
      assert.equal(existingState.title.includes('Key saved'), false, existingState.status)
      assert.equal(existingState.detail.includes('Your key is saved'), false, existingState.status)
    }
  })

  test('catalogModelsForRow and providerIdForHandoff behave cleanly', () => {
    assert.deepEqual(catalogModelsForRow(deepseekRow, registryModels), ['model-pref', 'model-alt'])
    assert.equal(providerIdForHandoff(deepseekRow), 'deepseek')
    assert.equal(providerIdForHandoff(customRow), 'custom')
  })
})

test('models that already ended are never suggested after a key is saved', () => {
  const row = { env: 'OPENAI_API_KEY', provider: 'openai', models: ['openai-api'] }
  const ended = { id: 'openai-deep-research', interface: 'api', provider: 'openai', api: { api_key_env: 'OPENAI_API_KEY', model: 'o4-mini-deep-research' },
    submodels: [], retiring: { 'o4-mini-deep-research': -157, 'o3-deep-research': -157 } }
  const live = { id: 'openai-api', interface: 'api', provider: 'openai', api: { api_key_env: 'OPENAI_API_KEY', model: 'gpt-live' },
    submodels: ['gpt-live', 'gpt-soon'], retiring: { 'gpt-soon': 0 } }
  assert.deepEqual(catalogModelsForRow(row, [ended, live]), ['gpt-live', 'gpt-soon'])
  assert.deepEqual(catalogModelsForRow(row, [{ ...ended, submodels: ['o4-mini-deep-research', 'o3-deep-research'] }]), [])
})

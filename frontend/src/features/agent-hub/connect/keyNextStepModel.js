// Pure state and copy helpers for Connect's post-key-save next step.
// Keeps React and DOM out so Node tests can cover every provider state.

export const LIVE_MODEL_PROVIDERS = Object.freeze([
  'anthropic',
  'openai',
  'google',
  'xai',
  'deepseek',
  'sakana',
  'openrouter',
])

// Providers that appear in Nabla's provider list but have no API runner yet.
export const NOT_RUNNABLE_API_PROVIDERS = Object.freeze(['moonshot'])

const providerName = (row) => (typeof row?.label === 'string' && row.label.trim() ? row.label.trim() : 'this provider')

/** True when saving this key should show the post-save "Make agent" next step. */
export function supportsAgentNextStep(row) {
  if (!row || row.mcpOnly === true) return false
  if (typeof row.provider === 'string' && row.provider.trim()) return true
  return Array.isArray(row.models) && row.models.length > 0
}

/** Deduplicated catalog model IDs for API entries matching this key row. Models that have already ended are left out. */
export function catalogModelsForRow(row, registryModels = []) {
  if (!row || !Array.isArray(registryModels)) return []
  const rowModels = new Set(Array.isArray(row.models) ? row.models : [])
  const out = []
  const seen = new Set()
  const add = (entry, value) => {
    const text = typeof value === 'string' ? value.trim() : ''
    if (!text || seen.has(text) || entry.retiring?.[text] < 0) return
    seen.add(text)
    out.push(text)
  }
  for (const entry of registryModels) {
    if (!entry || entry.interface !== 'api') continue
    const sameProvider = Boolean(row.provider && entry.provider === row.provider)
    const sameEnv = Boolean(row.env && entry.api?.api_key_env === row.env)
    const sameEntry = Boolean(entry.id && rowModels.has(entry.id))
    if (!sameProvider && !sameEnv && !sameEntry) continue
    add(entry, entry.api?.model)
    add(entry, entry.default_submodel)
    if (Array.isArray(entry.submodels)) {
      for (const sub of entry.submodels) add(entry, sub)
    }
  }
  return out
}

/** True when the provider has a fixed-host model-list endpoint on the backend. */
export function hasLiveModelEndpoint(row) {
  return Boolean(row?.provider && LIVE_MODEL_PROVIDERS.includes(row.provider))
}

/** True when Nabla does not have an API agent runner for this provider yet. */
export function isProviderNotRunnable(row, registryModels = []) {
  if (!row?.provider) return false
  if (!NOT_RUNNABLE_API_PROVIDERS.includes(row.provider)) return false
  return catalogModelsForRow(row, registryModels).length === 0
}

/** Picks the catalog default if present in the live list, otherwise the first live model. */
export function pickDefaultModel(liveModels, row, registryModels = []) {
  const list = Array.isArray(liveModels) ? liveModels.filter((m) => typeof m === 'string' && m.trim()) : []
  if (!list.length) return ''
  const preferred = catalogModelsForRow(row, registryModels)
  const match = preferred.find((m) => list.includes(m))
  return match || list[0]
}

const savedPrefix = (justSaved, sentence) => (justSaved ? `Your key is saved. ${sentence}` : sentence)

export function notRunnableState(row, { justSaved = true } = {}) {
  const label = providerName(row)
  return {
    status: 'not-runnable',
    keyVerified: false,
    models: [],
    defaultModel: '',
    allowCustomModel: false,
    title: `${label} agents aren't ready to run yet`,
    detail: savedPrefix(justSaved, `You can make an agent once ${label} API support is ready.`),
  }
}

/**
 * Fallback when a provider has no live model-list endpoint (or returns 404/405/501).
 * Never treats the key as verified (`keyVerified: false`).
 */
export function fallbackNoListState(row, registryModels = [], { justSaved = true } = {}) {
  const label = providerName(row)
  const title = justSaved ? "Key saved, but couldn't be checked" : "Key couldn't be checked"
  const fallbackModels = catalogModelsForRow(row, registryModels)
  if (fallbackModels.length > 0) {
    return {
      status: 'no-list',
      keyVerified: false,
      models: fallbackModels,
      defaultModel: fallbackModels[0],
      allowCustomModel: true,
      title,
      detail: `${label} doesn't provide a live model list here. Choose a model or enter one to continue.`,
    }
  }
  return {
    status: 'no-list',
    keyVerified: false,
    models: [],
    defaultModel: '',
    allowCustomModel: true,
    title,
    detail: `${label} doesn't provide a model list here. Enter a model name to continue.`,
  }
}

/**
 * Classifies a backend response (or thrown error) from
 * `GET /api/registry/providers/{provider}/models?role=agent&verify_key=1` into a
 * plain-language UI state. Never surfaces raw server text, HTTP codes, or env
 * variable names, and never treats a 404 response as a verified key.
 */
export function classifyCheckResult(row, result, registryModels = [], { justSaved = true } = {}) {
  const label = providerName(row)
  if (result && result.ok === true) {
    const models = Array.isArray(result.models)
      ? result.models.map((m) => (typeof m === 'string' ? m.trim() : '')).filter(Boolean)
      : []
    if (models.length > 0) {
      return {
        status: 'ready',
        keyVerified: true,
        models,
        defaultModel: pickDefaultModel(models, row, registryModels),
        allowCustomModel: false,
        title: 'Key verified',
        detail: `Choose a model to make a ${label} agent.`,
      }
    }
    return {
      status: 'no-models',
      keyVerified: true,
      models: [],
      defaultModel: '',
      allowCustomModel: false,
      title: 'No models available for this key',
      detail: justSaved
        ? `Your key is saved, but ${label} didn't return any models.`
        : `${label} didn't return any models for this key.`,
    }
  }

  const err = typeof result?.error === 'string' ? result.error.trim().toLowerCase() : ''
  const httpStatus = Number(result?.status) || 0

  if (err === 'api 401' || err === 'api 403' || httpStatus === 401 || httpStatus === 403) {
    return {
      status: 'invalid-key',
      keyVerified: false,
      models: [],
      defaultModel: '',
      allowCustomModel: false,
      title: "That key wasn't accepted",
      detail: justSaved ? 'Check the key and save it again.' : 'Replace the key and try again.',
    }
  }

  if (err === 'provider_not_runnable' || err === 'not_runnable') {
    return notRunnableState(row, { justSaved })
  }

  if (err === 'api 404' || err === 'api 405' || err === 'api 501' || httpStatus === 404) {
    return fallbackNoListState(row, registryModels, { justSaved })
  }

  if (err === 'api: no agent-capable models found') {
    return {
      status: 'no-models',
      keyVerified: true,
      models: [],
      defaultModel: '',
      allowCustomModel: false,
      title: 'No models available for this key',
      detail: justSaved
        ? `Your key is saved, but ${label} didn't return any models that agents can use.`
        : `${label} didn't return any models that agents can use.`,
    }
  }

  if (err === 'api: empty model list') {
    return {
      status: 'no-models',
      keyVerified: true,
      models: [],
      defaultModel: '',
      allowCustomModel: false,
      title: 'No models available for this key',
      detail: justSaved
        ? `Your key is saved, but ${label} didn't return any models.`
        : `${label} didn't return any models for this key.`,
    }
  }

  if (err === 'api response parse failed') {
    return {
      status: 'network-error',
      keyVerified: false,
      models: [],
      defaultModel: '',
      allowCustomModel: false,
      title: `Couldn't read models from ${label}`,
      detail: savedPrefix(justSaved, 'Try checking again in a moment.'),
    }
  }

  if (err === 'timeout') {
    return {
      status: 'network-error',
      keyVerified: false,
      models: [],
      defaultModel: '',
      allowCustomModel: false,
      title: `Couldn't reach ${label} in time`,
      detail: savedPrefix(justSaved, 'Check your connection and try again.'),
    }
  }

  return {
    status: 'network-error',
    keyVerified: false,
    models: [],
    defaultModel: '',
    allowCustomModel: false,
    title: `Couldn't reach ${label}`,
    detail: savedPrefix(justSaved, 'Check your connection and try again.'),
  }
}

export function canSubmitModel(state, modelText) {
  const trimmed = typeof modelText === 'string' ? modelText.trim() : ''
  if (!trimmed || !state) return false
  if (state.status === 'ready') return Array.isArray(state.models) && state.models.includes(trimmed)
  if (state.status === 'no-list') return true
  return false
}

export function providerIdForHandoff(row) {
  return (typeof row?.provider === 'string' && row.provider.trim()) ? row.provider.trim() : 'custom'
}

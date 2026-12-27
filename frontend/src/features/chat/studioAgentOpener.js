// Connect API-key save -> Studio chat-agent creation handoff policy and opener wiring.
// Pure module (no React, DOM, or api.js); never reads, stores, forwards, or logs any key/secret.
export const MAX_PROVIDER_LENGTH = 32
export const MAX_PROVIDER_LABEL_LENGTH = 64
export const MAX_MODEL_LENGTH = 128

const PROVIDER_SLUG = /^[a-z][a-z0-9_-]{0,31}$/
const CONTROL_CHARS = /[\u0000-\u001f\u007f]/u // eslint-disable-line no-control-regex
const KIMI_MODEL_PREFIX = /^(?:kimi|moonshot)(?:[-_/:\s]|$)/u
const FIXED_MODEL_PREFIXES = [
  ['deepseek', /^deepseek/u], ['xai', /^grok/u], ['google', /^gemini/u],
  ['sakana', /^(?:sakana|fugu)/u], ['anthropic', /^claude/u], ['openai', /^gpt-/u],
]

export const SUPPORTED_API_PROVIDERS = Object.freeze({
  anthropic: Object.freeze({ id: 'anthropic', label: 'Anthropic', modelRowId: 'claude-api', format: 'anthropic', apiKeyEnv: 'ANTHROPIC_API_KEY', driver: 'anthropic' }),
  openai: Object.freeze({ id: 'openai', label: 'OpenAI', modelRowId: 'openai-api', format: 'openai_compat', apiKeyEnv: 'OPENAI_API_KEY', driver: 'openai' }),
  google: Object.freeze({ id: 'google', label: 'Google', modelRowId: 'gemini-api', format: 'openai_compat', apiKeyEnv: 'GEMINI_API_KEY', driver: null }),
  xai: Object.freeze({ id: 'xai', label: 'xAI', modelRowId: 'grok-api', format: 'openai_compat', apiKeyEnv: 'XAI_API_KEY', driver: null }),
  deepseek: Object.freeze({ id: 'deepseek', label: 'DeepSeek', modelRowId: 'deepseek-api', format: 'openai_compat', apiKeyEnv: 'DEEPSEEK_API_KEY', driver: null }),
  openrouter: Object.freeze({ id: 'openrouter', label: 'OpenRouter', modelRowId: 'openrouter-api', format: 'openai_compat', apiKeyEnv: 'OPENROUTER_API_KEY', driver: 'openrouter' }),
  sakana: Object.freeze({ id: 'sakana', label: 'Sakana AI', modelRowId: 'sakana-api', format: 'openai_compat', apiKeyEnv: 'SAKANA_API_KEY', driver: null }),
})

export const SUPPORTED_ENGINE_PROVIDERS = Object.freeze({
  claude: Object.freeze({ id: 'claude', label: 'Claude Code', driver: 'claudeAgent' }),
  codex: Object.freeze({ id: 'codex', label: 'Codex', driver: 'codex' }),
})

export const PROVIDER_ALIASES = Object.freeze({
  grok: 'xai', gemini: 'google', kimi: 'moonshot', claudeagent: 'claude', 'claude-code': 'claude',
})

const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : null)
const cleanLine = (value, maxLength) => {
  if (typeof value !== 'string') return ''
  const trimmed = value.trim()
  return trimmed && trimmed.length <= maxLength && !CONTROL_CHARS.test(trimmed) ? trimmed : ''
}

export function canonicalProviderId(raw) {
  const cleaned = cleanLine(raw, MAX_PROVIDER_LENGTH).toLowerCase()
  if (!cleaned) return ''
  const mapped = own(PROVIDER_ALIASES, cleaned) || cleaned
  return PROVIDER_SLUG.test(mapped) ? mapped : ''
}

export const apiProviderSpec = (raw) => own(SUPPORTED_API_PROVIDERS, canonicalProviderId(raw))
export const apiProviderByRowId = (rowId) => (typeof rowId === 'string' && rowId ? Object.values(SUPPORTED_API_PROVIDERS).find((s) => s.modelRowId === rowId) || null : null)

export function blockedProviderNotice(rawProvider, rawLabel = '') {
  const provider = canonicalProviderId(rawProvider)
  const label = cleanLine(rawLabel, MAX_PROVIDER_LABEL_LENGTH)
  if (provider === 'moonshot') {
    const name = label || 'Kimi'
    return { ok: false, reason: 'provider_not_runnable', title: `${name} agents aren't ready yet`, detail: `Your key is saved. You can make a ${name} agent once support is ready.` }
  }
  if (provider === 'custom') return { ok: false, reason: 'custom_provider_needs_setup', title: 'Custom providers need extra setup', detail: 'Your key is saved. Add a custom agent from Agent Hub instead.' }
  const name = label || 'This provider'
  return { ok: false, reason: 'unsupported_provider', title: `${name} agents aren't supported yet`, detail: 'Your key is saved, and this provider cannot be used for new agents here yet.' }
}

const hasOwnKey = (obj, target) => Boolean(obj && typeof obj === 'object' && !Array.isArray(obj) && Object.keys(obj).some((k) => k.toLowerCase() === target.toLowerCase()))
const hasSubmodel = (row, target) => Array.isArray(row?.submodels) && row.submodels.some((item) => typeof item === 'string' && item.trim().toLowerCase() === target.toLowerCase())
const findProviderRow = (models, provider, apiSpec) => {
  const list = Array.isArray(models) ? models : []
  if (apiSpec) return list.find((m) => m && m.id === apiSpec.modelRowId && m.interface === 'api') || list.find((m) => m && m.interface === 'api' && m.provider === apiSpec.id) || null
  const expectedId = provider === 'claude' ? 'claude-code' : provider
  return list.find((m) => m && m.interface === 'cli' && m.id === expectedId) || null
}

const unsupportedModelNotice = (reason = 'unsupported_model') => ({ ok: false, reason, title: "Studio can't use this model yet", detail: 'Your key is saved. No agent was created with a different model.' })

export function isUnsupportedStudioModel(provider, model, models) {
  const low = model.toLowerCase()
  if (provider !== 'openrouter' && KIMI_MODEL_PREFIX.test(low)) return 'provider_not_runnable'
  const apiSpec = own(SUPPORTED_API_PROVIDERS, provider)
  const list = Array.isArray(models) ? models : []
  const row = list.length ? findProviderRow(list, provider, apiSpec) : null
  const inRowCatalog = row ? hasSubmodel(row, model) : false
  if ((/\s/u.test(model) && !inRowCatalog) || row?.model_disabled === true || (row && hasOwnKey(row.retire_after, model))) return 'unsupported_model'
  if (!apiSpec) return row && Array.isArray(row.submodels) && row.submodels.length > 0 && !inRowCatalog ? 'unsupported_model' : null
  if (provider !== 'openrouter' && !inRowCatalog) {
    const prefixed = FIXED_MODEL_PREFIXES.find(([, re]) => re.test(low))?.[0] || null
    const belongsElsewhere = list.some((other) => {
      if (!other || other === row) return false
      const otherProvider = canonicalProviderId(other.provider)
      return Boolean(otherProvider && otherProvider !== provider && otherProvider !== 'openrouter' && (hasSubmodel(other, model) || hasOwnKey(other.retire_after, model)))
    })
    if (model.includes('/') || (prefixed && prefixed !== provider) || belongsElsewhere) return 'unsupported_model'
  }
  return null
}

export function validateStudioAgentDraft(input = {}, { models } = {}) {
  const rawProvider = cleanLine(input?.provider, MAX_PROVIDER_LENGTH)
  const model = cleanLine(input?.model, MAX_MODEL_LENGTH)
  if (!rawProvider || !model) return { ok: false, reason: 'missing_selection', title: 'Choose a model first', detail: 'Pick a model before continuing.' }
  const provider = canonicalProviderId(rawProvider)
  const rawLabel = cleanLine(input?.providerLabel, MAX_PROVIDER_LABEL_LENGTH)
  if (!provider) return blockedProviderNotice(rawProvider, rawLabel)
  const spec = own(SUPPORTED_API_PROVIDERS, provider) || own(SUPPORTED_ENGINE_PROVIDERS, provider)
  if (!spec) return blockedProviderNotice(provider, rawLabel)
  const modelProblem = isUnsupportedStudioModel(spec.id, model, models)
  if (modelProblem) return unsupportedModelNotice(modelProblem)
  return { ok: true, draft: Object.freeze({ provider: spec.id, providerLabel: rawLabel || spec.label, model }) }
}

export function createStudioAgentBuilderOpener({ isMember = () => false, isChatUnavailable = () => false, getModels, openBuildFlow }) {
  return async function openStudioAgentBuilder(rawDraft) {
    if (isMember()) return { ok: false, reason: 'unavailable', title: "Only this computer's owner can make agents", detail: 'Ask the owner to set up this agent.' }
    const checked = validateStudioAgentDraft(rawDraft, { models: typeof getModels === 'function' ? getModels() : undefined })
    if (!checked.ok) return checked
    if (isChatUnavailable()) return { ok: false, reason: 'chat_unavailable', title: "Chat isn't ready yet", detail: 'Your key is saved. Open Chat to finish setup, then try again.' }
    if (typeof openBuildFlow !== 'function') return { ok: false, reason: 'unavailable', title: "Agent setup isn't available yet", detail: 'Your key is saved. Studio agent setup will open here once it is ready.' }
    const opened = await openBuildFlow(checked.draft)
    if (opened === false) return { ok: false, reason: 'cancelled', title: 'Stayed in Settings', detail: 'Save or discard your changes before continuing.' }
    if (opened === true || (opened && typeof opened === 'object' && opened.ok === true)) return { ok: true, draft: checked.draft }
    const reason = opened && typeof opened === 'object' && typeof opened.reason === 'string' && opened.reason.trim() ? opened.reason.trim() : 'failed'
    return { ok: false, reason }
  }
}

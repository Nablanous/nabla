// Single isolated hand-off entry point from Connect's API-key save step into
// Nabla Studio's chat-agent creation flow (PR #908 / PR #906 shared contract).
// Never passes any API key, token, or secret, never allows silent substitution,
// and never surfaces raw Studio error strings on screen.

let studioOpener = null
const listeners = new Set()
const emit = () => { for (const fn of [...listeners]) fn() }
const cleanText = (value) => (typeof value === 'string' ? value.trim() : '')

const PROVIDER_ALIASES = Object.freeze({
  grok: 'xai', gemini: 'google', kimi: 'moonshot', claudeagent: 'claude', 'claude-code': 'claude',
})

function canonicalProvider(value) {
  const low = cleanText(value).toLowerCase()
  if (!low) return ''
  return Object.prototype.hasOwnProperty.call(PROVIDER_ALIASES, low) ? PROVIDER_ALIASES[low] : low
}

const PLAIN_FAILURE_COPY = Object.freeze({
  unavailable: Object.freeze({ title: "Agent setup isn't available yet", detail: 'Studio agent setup will open here once it is ready.' }),
  chat_unavailable: Object.freeze({ title: "Chat isn't ready yet", detail: 'Open Chat to finish setup, then try again.' }),
  no_project: Object.freeze({ title: 'Add a project first', detail: 'Open Workspace to add a project, then try again.' }),
  draft_busy: Object.freeze({ title: 'Finish your current draft first', detail: 'Send or clear your current Chat draft, then try again.' }),
  provider_not_runnable: Object.freeze({ title: "This provider isn't ready yet", detail: 'You can make an agent once support for this provider is ready.' }),
  custom_provider_needs_setup: Object.freeze({ title: 'Custom providers need extra setup', detail: 'Add a custom agent from Agent Hub instead.' }),
  unsupported: Object.freeze({ title: "Studio can't use this model yet", detail: 'No agent was created with a different model.' }),
  unsupported_provider: Object.freeze({ title: "Studio can't use this provider yet", detail: 'No agent was created with a different provider.' }),
  unsupported_model: Object.freeze({ title: "Studio can't use this model yet", detail: 'No agent was created with a different model.' }),
  unsupported_provider_or_model: Object.freeze({ title: "Studio can't use this model yet", detail: 'No agent was created with a different model.' }),
  model_mismatch: Object.freeze({ title: "Studio can't use this model yet", detail: 'No agent was created with a different model.' }),
  cancelled: Object.freeze({ title: 'Agent setup was cancelled', detail: 'You can try again whenever you are ready.' }),
})

const GENERIC_FAILURE_COPY = Object.freeze({ title: "Couldn't open agent setup", detail: 'Try again in a moment.' })

function plainFailure(reason, { justSaved = true } = {}) {
  const code = cleanText(reason).toLowerCase()
  const copy = Object.prototype.hasOwnProperty.call(PLAIN_FAILURE_COPY, code) ? PLAIN_FAILURE_COPY[code] : GENERIC_FAILURE_COPY
  return { ok: false, reason: code || 'blocked', title: copy.title, detail: justSaved ? `Your key is saved. ${copy.detail}` : copy.detail }
}

export function buildStudioAgentDraft(input = {}) {
  const provider = cleanText(input?.provider)
  const providerLabel = cleanText(input?.providerLabel) || provider
  const model = cleanText(input?.model)
  if (!provider || !model) return null
  return Object.freeze({ provider, providerLabel, model })
}

export function registerStudioAgentBuilder(opener) {
  const next = typeof opener === 'function' ? opener : null
  if (studioOpener !== next) {
    studioOpener = next
    emit()
  }
  return () => {
    if (studioOpener === next && next !== null) {
      studioOpener = null
      emit()
    }
  }
}

export function isStudioAgentBuilderAvailable() {
  return typeof studioOpener === 'function'
}

export function subscribeStudioAgentBuilder(listener) {
  if (typeof listener !== 'function') return () => {}
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export async function handOffToStudioAgentBuilder(input, { justSaved = true } = {}) {
  const draft = buildStudioAgentDraft(input)
  if (!draft) {
    return { ok: false, reason: 'missing_selection', title: 'Choose a model first', detail: 'Pick a model before continuing.' }
  }
  const opener = studioOpener
  if (typeof opener !== 'function') return plainFailure('unavailable', { justSaved })
  try {
    const result = await opener(draft)
    if (result === false) return plainFailure('cancelled', { justSaved })
    if (result && result.ok === false) return plainFailure(result.reason, { justSaved })
    if (result && typeof result === 'object') {
      const returnedDraft = result.draft && typeof result.draft === 'object' ? result.draft : null
      const expectedProvider = canonicalProvider(draft.provider)
      const returnedProviders = [cleanText(result.provider), cleanText(returnedDraft?.provider)].filter(Boolean)
      const returnedModels = [cleanText(result.model), cleanText(returnedDraft?.model)].filter(Boolean)
      if (returnedProviders.some((p) => canonicalProvider(p) !== expectedProvider)
          || returnedModels.some((m) => m !== draft.model)) {
        return plainFailure('model_mismatch', { justSaved })
      }
      const cleanReturnedDraft = returnedDraft ? buildStudioAgentDraft(returnedDraft) : null
      return { ok: true, draft: cleanReturnedDraft || draft }
    }
    return { ok: true, draft }
  } catch {
    return {
      ok: false,
      reason: 'failed',
      title: GENERIC_FAILURE_COPY.title,
      detail: justSaved ? `Your key is saved. ${GENERIC_FAILURE_COPY.detail}` : GENERIC_FAILURE_COPY.detail,
    }
  }
}

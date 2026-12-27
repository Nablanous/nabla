// Pure hand-off registry and prompt builder for Chat-assisted creation of Routines,
// Agents, Agent Teams, Skills, Evals, and Projects.
// Mirrors `studioAgentHandoff.js` (no React, DOM, or api.js imports so Node unit tests
// can exercise every branch directly). Never auto-sends: prefills a fresh Chat draft so
// the user picks any model and effort level before pressing Enter.

export const ASSISTED_CREATE_KINDS = Object.freeze(['routine', 'agent', 'team', 'skill', 'eval', 'project'])

const MAX_IDEA_LENGTH = 800
const CONTROL_CHARS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/gu   // eslint-disable-line no-control-regex

const cleanIdea = (value) => {
  if (typeof value !== 'string') return ''
  return value.replace(/\r\n?/g, '\n').replace(CONTROL_CHARS, '').trim().slice(0, MAX_IDEA_LENGTH)
}

const cleanLine = (value, max = 120) => {
  if (typeof value !== 'string') return ''
  return value.replace(/[\r\n]+/g, ' ').replace(CONTROL_CHARS, '').trim().slice(0, max)
}

export const ASSISTED_CREATE_SPEC = Object.freeze({
  routine: Object.freeze({
    title: 'New routine',
    ask: 'What should run, and when?',
    examples: Object.freeze([
      'Every weekday at 9am, summarize open PRs and failing checks',
      'Every Monday morning, review dependency and security updates',
      'Every evening, draft a short changelog from merged commits',
    ]),
    manualLabel: 'Set up manually',
  }),
  agent: Object.freeze({
    title: 'New agent',
    ask: 'What should this agent do?',
    examples: Object.freeze([
      'Code reviewer focused on security and edge cases',
      'Release notes writer from merged pull requests',
      'Research analyst who checks docs and summarizes tradeoffs',
    ]),
    manualLabel: 'Set up manually',
  }),
  team: Object.freeze({
    title: 'New agent team',
    ask: 'What should this team get done?',
    examples: Object.freeze([
      'PR review & QA team that checks correctness and tests',
      'Research & writing team that investigates a topic and drafts reports',
      'Feature build team with planner, implementer, and reviewer',
    ]),
    manualLabel: 'Set up manually',
  }),
  skill: Object.freeze({
    title: 'New skill',
    ask: 'What should agents do the same way every time?',
    examples: Object.freeze([
      'Pre-PR verification checklist for tests, lint, and types',
      'Incident triage procedure for reading logs and isolating causes',
      'Weekly release notes format grouped by user impact',
    ]),
    manualLabel: 'Set up manually',
  }),
  eval: Object.freeze({
    title: 'New eval',
    ask: 'What does an agent have to get right?',
    examples: Object.freeze([
      'Math word problems with checked answers for my tutor agent',
      'Support emails with the right category for each one',
      'Pieces of code with a known bug to find',
    ]),
    manualLabel: 'Set up manually',
  }),
  project: Object.freeze({
    title: 'New project',
    ask: 'What do you want to work on?',
    examples: Object.freeze([
      'Start a new empty Git repository in my workspace',
      'Clone a GitHub repository and register it in Nabla',
      'Add an existing local folder as a Nabla project',
    ]),
    manualLabel: 'Set up manually',
  }),
})

export function isAssistedCreateKind(kind) {
  return typeof kind === 'string' && Object.prototype.hasOwnProperty.call(ASSISTED_CREATE_SPEC, kind)
}

export function buildAssistedCreatePrompt(kind, rawIdea = '', context = {}) {
  if (!isAssistedCreateKind(kind)) return ''
  const idea = cleanIdea(rawIdea)
  const notes = []

  if (kind === 'routine') {
    const ownerName = cleanLine(context?.ownerName, 64)
    const ownerId = cleanLine(context?.ownerId, 64)
    if (context?.runner === 'team') notes.push('Make this an Agent Team routine.')
    else if (ownerName && ownerId) notes.push(`Use ${ownerName} (${ownerId}) as the routine owner unless I choose another.`)
    else if (ownerName) notes.push(`Use ${ownerName} as the routine owner unless I choose another.`)
    const base = idea
      ? `Help me create a new Nabla Routine for this:\n${idea}\n\nCheck existing routines if needed, ask briefly about any missing details (schedule, timezone, agent or team, and whether it only reports or changes files in a project), then create it with nabla_routine_create.`
      : 'Help me create a new Nabla Routine. Ask me briefly what task should run, on what schedule, which agent or team should run it, and whether it only reports or changes files in a project, then create it with nabla_routine_create.'
    return notes.length ? `${base}\n${notes.join(' ')}` : base
  }

  if (kind === 'agent') {
    const baseAgentName = cleanLine(context?.baseAgentName, 64)
    if (baseAgentName) notes.push(`Use ${baseAgentName} as the base provider unless I pick another.`)
    const base = idea
      ? `Help me create a new specialized Nabla Agent for this:\n${idea}\n\nFollow the build_agent skill: ask briefly about research and which tools, skills, or apps to connect, then propose it with nabla_build_agent.`
      : 'Help me create a new specialized Nabla Agent. Follow the build_agent skill: ask what I want this agent to specialize in, check research and tool/skill/app choices, then propose it with nabla_build_agent.'
    return notes.length ? `${base}\n${notes.join(' ')}` : base
  }

  if (kind === 'team') {
    return idea
      ? `Help me create a new Nabla Agent Team for this goal:\n${idea}\n\nFollow the build_team skill: show the interactive member picker in Chat (nabla_build_ask with agentPicker: true and multiple: true) so I can select which agents to include and choose a lead, create any missing specialized agents if needed, then propose the team with nabla_build_team.`
      : 'Help me create a new Nabla Agent Team. Follow the build_team skill: ask the team goal if needed, show the interactive member picker in Chat (nabla_build_ask with agentPicker: true and multiple: true) so I can select which agents to include and choose a lead, create any missing specialized agents if needed, then propose the team with nabla_build_team.'
  }

  if (kind === 'skill') {
    return idea
      ? `Help me create a reusable Nabla Skill for this:\n${idea}\n\nSearch existing skills first with nabla_skills_search, ask briefly about any missing details, then draft the skill with clear checks and propose or save it.`
      : 'Help me create a reusable Nabla Skill. Search existing skills first with nabla_skills_search, ask me briefly what repeatable procedure I want to save, then draft the skill with clear checks and propose or save it.'
  }

  // An edition that can't run evals has no `build_tests` skill, and its agents still write them.
  if (kind === 'eval') {
    const evalId = cleanLine(context?.evalId, 64)
    if (evalId) {
      return `Help me test an agent with my saved Nabla Eval ${cleanLine(context?.evalName) || evalId} (${evalId}).\n\nFollow the build_tests skill: read the eval with nabla_evals_read, ask me which agent to test, then propose the test with nabla_build_test.`
    }
    // 새 모델이 나왔을 때 에이전트의 상세가 부른다 - 옮기기 전에 이 에이전트의 일로 두 모델을 견준다
    const agentId = cleanLine(context?.agentId, 64)
    if (agentId) {
      return `Help me test my agent ${cleanLine(context?.agentName) || agentId} (${agentId}) on ${cleanLine(context?.to)} before I move it from ${cleanLine(context?.from)}.\n\nFollow the build_tests skill: find out which work it has to get right, then propose the test with nabla_build_test and compare it with the model ${cleanLine(context?.model)}.`
    }
    const how = 'Search existing evals first with nabla_evals_search. Then follow the build_tests skill and propose the test with nabla_build_test. If there is no such skill, propose the eval with nabla_build_evals.'
    return idea
      ? `Help me create a Nabla Eval for this:\n${idea}\n\n${how}`
      : `Help me create a Nabla Eval. Ask me which work an agent has to get right.\n\n${how}`
  }

  // project
  return idea
    ? `Help me create or add a new Nabla Project for this:\n${idea}\n\nAsk briefly about any missing details (folder path, repository URL, or project name), then set it up using Nabla project tools (engine_project_create or engine_project_clone).`
    : 'Help me create or add a new Nabla Project. Ask me whether to start a new project folder, register an existing local folder, or clone a Git/GitHub repository, then set it up using Nabla project tools (engine_project_create or engine_project_clone).'
}

const FAILURE_COPY = Object.freeze({
  unavailable: Object.freeze({ title: "Chat isn't ready yet", detail: 'You can open Chat to finish setup, or set this up manually below.' }),
  chat_unavailable: Object.freeze({ title: "Chat isn't responding", detail: 'Open Chat to check its status, or set this up manually below.' }),
  no_project: Object.freeze({ title: 'Add a project first', detail: 'Chat drafts need at least one project. Add one in Workspace or set this up manually below.' }),
  draft_busy: Object.freeze({ title: 'Finish your current Chat draft first', detail: 'Send or clear your current draft in Chat, then try again.' }),
  cancelled: Object.freeze({ title: 'Stayed on this screen', detail: 'You can try again or set this up manually below.' }),
})

const GENERIC_FAILURE = Object.freeze({ title: "Couldn't open a Chat draft", detail: 'Try again in a moment, or set this up manually below.' })

function failureFor(reason) {
  const code = typeof reason === 'string' ? reason.trim().toLowerCase() : ''
  const copy = Object.prototype.hasOwnProperty.call(FAILURE_COPY, code) ? FAILURE_COPY[code] : GENERIC_FAILURE
  return { ok: false, reason: code || 'failed', title: copy.title, detail: copy.detail }
}

let activeOpener = null
const listeners = new Set()
const emit = () => { for (const fn of [...listeners]) fn() }

export function registerAssistedCreateOpener(opener) {
  const next = typeof opener === 'function' ? opener : null
  if (activeOpener !== next) {
    activeOpener = next
    emit()
  }
  return () => {
    if (activeOpener === next && next !== null) {
      activeOpener = null
      emit()
    }
  }
}

export function isAssistedCreateAvailable() {
  return typeof activeOpener === 'function'
}

export function subscribeAssistedCreate(listener) {
  if (typeof listener !== 'function') return () => {}
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export async function openAssistedCreateInChat(kind, idea = '', context = {}) {
  const prompt = buildAssistedCreatePrompt(kind, idea, context)
  if (!prompt) return failureFor('failed')
  const opener = activeOpener
  if (typeof opener !== 'function') return failureFor('unavailable')
  try {
    const result = await opener({ kind, prompt })
    if (result === false) return failureFor('cancelled')
    if (result && result.ok === false) return failureFor(result.reason)
    return { ok: true, kind, prompt, ...(result && typeof result === 'object' && result.draftId ? { draftId: result.draftId } : {}) }
  } catch {
    return failureFor('failed')
  }
}

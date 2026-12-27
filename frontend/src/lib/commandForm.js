// Create agent › Command-line agent 폼의 순수 판정(UI5) - 프리셋 선언, "How to send the prompt" 세 갈래, 인자 칸의 글 <-> 배열, 오류가 가리키는 칸.
// React import 없음 - 노드 시험이 부른다(tests/surface/test_command_form_logic.py). 저장되는 선언의 모양은 백엔드(`storage.validate_model_entry`)가 정한다 -
// 여기 함수는 그 모양을 바꾸지 않고 같은 선언을 다른 칸으로 고치는 길일 뿐이다.
import { clone } from './clone.js'

// 이미 검증된 선언 - 처음 쓰는 사람이 인자 문법을 몰라도 붙일 수 있게 한다.
// 모델은 그 에이전트의 자기 프로필이 정한다 - `model_args` 를 두지 않으므로 `{model}` 은
// 쓰이지 않고, 이름은 표시용으로만 남는다(레지스트리 불변식: cli_model ∈ submodels).
export const CLI_PRESETS = {
  hermes: {
    label: 'Hermes',
    entry: {
      id: 'hermes', interface: 'cli', adapter: 'external', command: 'hermes',
      provider: 'external', tier: 'mid', agentic: true, supports_session: true,
      cli_model: 'profile-default', submodels: ['profile-default'],
      cli: { args: ['-z', '{prompt}'], session_args: ['--resume', '{session}'], output: 'text' },
      notes: 'hermes-agent — one turn per call (-z). Its own profile decides the model, memory and tools.',
    },
  },
  openclaw: {
    label: 'OpenClaw',
    entry: {
      id: 'openclaw', interface: 'cli', adapter: 'external', command: 'openclaw',
      provider: 'external', tier: 'mid', agentic: true, supports_session: false,
      cli_model: 'agent-default', submodels: ['agent-default'],
      cli: {
        args: ['agent', '--agent', 'main', '--json', '--message', '{prompt}'],
        effort_args: ['--thinking', '{effort}'],
        output: 'json', text_path: 'text', usage_path: 'usage',
      },
      notes: 'Single agent turn through the openclaw gateway. Authenticate a provider first with `openclaw agents add`.',
    },
  },
  custom: {
    label: 'Other command',
    entry: {
      id: '', interface: 'cli', adapter: 'external', command: '',
      provider: 'external', tier: 'mid', agentic: true, supports_session: false,
      cli_model: 'default', submodels: ['default'],
      cli: { args: ['{prompt}'], output: 'text' },
      notes: '',
    },
  },
  // ACP(D135) — 프롬프트를 인자로 넘기지 않고 에이전트를 ACP 서버로 띄워 세션을 연다. 모델은 에이전트가 고른다(agent-default).
  acp: {
    label: 'ACP agent',
    entry: {
      id: '', interface: 'cli', adapter: 'acp', command: '',
      provider: 'external', tier: 'mid', agentic: true, supports_session: true,
      cli_model: 'agent-default', submodels: ['agent-default'],
      acp: { args: ['acp'] },
      notes: '',
    },
  },
}

// 인자 배열은 **한 줄에 하나**로 편집한다. 한 줄짜리 문자열을 받아 쪼개면 그 순간
// 따옴표·공백 규칙이 셸과 같아져야 하고, 그게 곧 인젝션 표면이다(배열이면 그 문제가 없다).
export const argsText = (a) => (a || []).join('\n')
export const parseArgs = (t) => String(t == null ? '' : t).split('\n').map((x) => x.trim()).filter(Boolean)

// ── How to send the prompt - As the last argument / After a flag… / ACP ──────────────────────────────────
// 칸 하나가 아니라 인자 배열의 모양이다: 프롬프트(`{prompt}`)가 마지막 인자이거나, 플래그 바로 뒤의 마지막 인자이거나, 인자로 가지 않고 ACP 세션으로 간다.
// 저장되는 선언은 지금 폼이 만들던 것과 같다 - 프리셋을 그대로 읽으면 같은 모양으로 돌아온다(시험이 프리셋마다 잰다).
const PROMPT = '{prompt}'
const DEFAULT_MODEL = 'default'
const ACP_MODEL = 'agent-default'
const isFlagArg = (a) => typeof a === 'string' && a.length > 1 && a.startsWith('-') && !a.includes('{')

/** 선언이 프롬프트를 보내는 방식 - `'last' | 'flag' | 'acp' | 'custom'`(어느 쪽도 아니면 `custom`). 플래그처럼 생긴 낱말이 마지막 앞에 있으면 `flag` 로 읽는다. */
export function promptMode(entry) {
  if (!entry || typeof entry !== 'object') return 'custom'
  if (entry.adapter === 'acp') return 'acp'
  const args = entry.cli && Array.isArray(entry.cli.args) ? entry.cli.args : null
  if (!args || !args.length) return 'custom'
  const holders = args.filter((a) => typeof a === 'string' && a.includes(PROMPT)).length
  if (holders !== 1 || args[args.length - 1] !== PROMPT) return 'custom'
  return isFlagArg(args[args.length - 2]) ? 'flag' : 'last'
}

/** `flag` 방식일 때 프롬프트 앞의 플래그. 아니면 빈 글. */
export function flagOf(entry) {
  const args = entry && entry.cli && Array.isArray(entry.cli.args) ? entry.cli.args : []
  return args.length > 1 && args[args.length - 1] === PROMPT && isFlagArg(args[args.length - 2]) ? args[args.length - 2] : ''
}

/** 사람이 친 플래그를 인자 하나로 - 비면 `-p`, 한 글자는 `-x`, 더 길면 `--word`. 공백 뒤 · 중괄호는 버린다. */
export function normalizeFlag(flag) {
  const f = String(flag == null ? '' : flag).trim().split(/\s+/)[0].replace(/[{}]/g, '')
  if (!f || f === '-' || f === '--') return '-p'
  if (f.startsWith('-')) return f
  return f.length === 1 ? `-${f}` : `--${f}`
}

// {prompt} 를 싣던 인자를 걷는다. `flag` 방식에서 왔을 때만 그 앞의 플래그도 같이 걷는다 - `last` 방식의 앞 낱말은 그냥 인자다(`--json {prompt}` 의 `--json`).
function stripPrompt(args, current) {
  const out = []
  for (const a of args) {
    if (typeof a === 'string' && a.includes(PROMPT)) {
      if (current === 'flag' && a === PROMPT && out.length && isFlagArg(out[out.length - 1])) out.pop()
      continue
    }
    out.push(a)
  }
  return out
}

/**
 * 프롬프트를 보내는 방식을 바꾼 새 선언. `current` 는 사람이 지금 고른 방식이다(기본은 선언에서 읽은 값) -
 * `--json {prompt}` 처럼 두 방식이 같은 모양이 될 수 있어서, 선언만 보고는 앞의 플래그를 걷어도 되는지 모른다.
 * `acp` 는 ACP 프리셋의 모양으로 가고(인자는 `acp`), `last` · `flag` 는 `cli.args` 를 고친다. 이름 · 명령 · 메모 · id 는 그대로다.
 */
export function applyPromptMode(entry, mode, flag = '', current = promptMode(entry)) {
  const e = clone(entry)
  if (mode === 'acp') {
    if (e.adapter !== 'acp') {
      delete e.cli
      e.adapter = 'acp'
      e.acp = { args: ['acp'] }
      e.supports_session = true
      if (!e.cli_model || e.cli_model === DEFAULT_MODEL) { e.cli_model = ACP_MODEL; e.submodels = [ACP_MODEL] }
    }
    return e
  }
  if (mode !== 'last' && mode !== 'flag') return e
  if (e.adapter === 'acp') {
    delete e.acp
    e.adapter = 'external'
    e.cli = { args: [], output: 'text' }
    e.supports_session = false
    if (!e.cli_model || e.cli_model === ACP_MODEL) { e.cli_model = DEFAULT_MODEL; e.submodels = [DEFAULT_MODEL] }
  }
  const cli = { ...(e.cli || {}) }
  const rest = stripPrompt(Array.isArray(cli.args) ? cli.args.map(String) : [], current)
  cli.args = mode === 'flag' ? [...rest, normalizeFlag(flag), PROMPT] : [...rest, PROMPT]
  e.cli = cli
  return e
}

// ── 오류가 가리키는 칸 - 접힌 Advanced 안의 칸이면 폼이 Advanced 를 연다 ───────────────────────────────────
// 서버(`storage.validate_model_entry`)와 폼이 낸 글의 모양으로 칸을 짐작한다. 모르면 빈 글(아무것도 열지 않는다).
export const ADVANCED_FIELDS = new Set(['id', 'args', 'model-flag', 'resume-flag', 'answer-field', 'acp-args', 'default-model',
  'hermes-profile', 'notes', 'base-url', 'key-name', 'price'])

/** 오류 글 한 토막이 가리키는 칸의 이름. `kind` 는 `cli` | `http`(기본 모델 오류가 어느 칸인지 가른다). */
export function errorField(message, kind = 'cli') {
  const m = String(message == null ? '' : message).toLowerCase()
  if (!m.trim()) return ''
  if (/\bid (is empty|')/.test(m)) return 'id'
  if (m.includes('hermes')) return 'hermes-profile'
  if (m.includes('acp.args')) return 'acp-args'
  if (m.includes('cli.args') || m.includes('{prompt}')) return 'args'
  if (m.includes('base_url') || m.includes('server address')) return 'base-url'
  if (m.includes('api_key_env') || m.includes('key name')) return 'key-name'
  if (m.includes('pricing') || m.includes('price')) return 'price'
  if (m.includes('command is empty')) return 'command'
  if (m.includes('default model') || m.includes('cli_model')) return kind === 'http' ? 'model' : 'default-model'
  return ''
}

/** 오류 글(`;` 로 이은 여럿일 수 있다) 중 하나라도 접힌 칸을 가리키는가 */
export function errorInAdvanced(message, kind = 'cli') {
  return String(message == null ? '' : message).split(';').some((part) => ADVANCED_FIELDS.has(errorField(part, kind)))
}

// Hermes 이름 규칙 - 사람이 직접 지은 이름은 지키고, 비었거나 자동으로 지어진 이름(`Hermes` · `Hermes · <profile>`)만 프로필을 따라 바꾼다.
export const isAutoName = (name) => !String(name || '').trim() || /^Hermes( · .+)?$/.test(String(name).trim())

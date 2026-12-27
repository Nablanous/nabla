// 에이전트 로고의 중앙 지도(순수 JS, D503) — DOM 도 Vite 기능도 없어 node 시험이 그대로 불러 쓴다.
//
// 로고에 관한 사실은 `assets/agent-logos/MANIFEST.json` 한 곳에 있다: 어느 id 가 어느 로고인가(`ids`), 로고마다의 파일 · 칠하는 법 · 출처 · 조건(`logos`).
// 이 파일은 그 표를 읽는 규칙만 갖는다.
//   · id → 로고 키: 하네스(카탈로그 id · 감지 명령) · 제공자(provider) · 모델의 갈래(model) · 서비스(클라우드 개인 에이전트) · 앱(Apps 카탈로그) · 전문 도구(tool)의 여섯 이름 공간.
//   · 에이전트 문서 → 로고 키: 서버가 조인한 `harness_id` → 명령 이름 → Hermes 표지 → dsh 런타임 → 이 PC 의 모델 → 엔진 모델의 제공자 → 중립 로고(`fallback`).
//   · 모델 id → 제공자: 등록 모델 id 표와 이름 짐작.
//   · 이 PC 에서 도는 모델의 이름 → 그 모델의 갈래(`modelFamily`) → 로고 키(`ids.model`, D810).
//   · 채팅 엔진의 드라이버 id(엔진 전용 에이전트의 `driver`) → 로고 키: 카탈로그 id 가 아닌 드라이버만 이 파일의 표(`ENGINE_DRIVERS`)가 잇는다(D710).
//   · SVG 글 → 안쪽 그림(`parseMarkup`): 한 색으로 칠하는 마크(`mono` · `tint`)는 path 만 읽어 인라인으로 그린다.
// 모르는 id 는 절대 던지지 않고 중립 로고(`fallback`)가 된다 — 새 에이전트가 들어와도 화면은 깨지지 않고, 표에 한 줄 더하면 자기 로고를 얻는다.
// 그리는 쪽은 `components/AgentLogo.jsx`, 자산 주소를 쥐는 쪽(Vite)은 `lib/agentLogos.js` 다.

// 소유 속성만 본다 — `constructor` · `__proto__` 같은 이름이 객체의 상속 속성으로 읽히지 않게(서비스 이름은 서버가 정한 글이라 무엇이든 올 수 있다)
const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)

// ── 모델 → 제공자 ─────────────────────────────────────────────────────
// registry/models.json 의 id 를 그대로 미러링한다. 사용자가 모델을 추가해도 이름 짐작이 받아내므로 registry 를 들고 다니지 않는다.
const PROVIDER_BY_ID = {
  'claude-code': 'anthropic',
  'claude-api': 'anthropic',
  codex: 'openai',
  'openai-api': 'openai',
  kimi: 'moonshot',
  'grok-cli': 'xai',
  'grok-api': 'xai',
  antigravity: 'google',
  'gemini-api': 'google',
  'deepseek-api': 'deepseek',
  'qwen-local': 'ollama',
  'sakana-api': 'sakana',
}

const GUESS = [
  [/claude|anthropic/, 'anthropic'],
  [/gpt|openai|codex|o[34]-/, 'openai'],
  [/kimi|moonshot/, 'moonshot'],
  [/grok|xai/, 'xai'],
  [/gemini|google|antigravity|bard/, 'google'],
  [/deepseek/, 'deepseek'],
  [/ollama|qwen|llama|local/, 'ollama'],
  [/sakana|fugu/, 'sakana'],
  [/openrouter/, 'openrouter'],
  [/mistral|mixtral|codestral/, 'mistral'],       // 가장 낮은 순위 — `mistral-…-local` 같은 이름은 위의 ollama 가 먼저 받는다
]

const guess = (s) => {
  const t = String(s).toLowerCase()
  for (const [re, p] of GUESS) if (re.test(t)) return p
  return null
}

/** 모델 id(+선택 submodel)로 제공자 판정. submodel 을 **먼저** 본다 — antigravity 처럼 한 엔트리가 여러 벤더 모델을 중계하는 게이트웨이가 있어서다
 *  (Gemini · Claude · GPT-OSS 가 전부 antigravity 아래 있다). id 만 보면 Claude 를 고른 블록에도 Gemini 로고가 붙는다. 모르면 null. */
export function providerOf(modelId, submodel = null) {
  if (submodel) {
    const p = guess(submodel)
    if (p) return p
  }
  if (!modelId) return null
  const id = String(modelId).toLowerCase()
  return own(PROVIDER_BY_ID, id) || guess(id)
}

/** 등록 모델 id 표에 있는 제공자만 — 이름 짐작 없이(명령 런타임 에이전트의 얼굴 폴백). 모르면 null. */
export const registeredProviderOf = (modelId) => (modelId ? own(PROVIDER_BY_ID, String(modelId).toLowerCase()) || null : null)

// ── 모델의 이름 → 갈래 ────────────────────────────────────────────────
// 이 PC 의 모델은 어디서 받았든 이름이 갈래를 말한다(`bartowski/Qwen3-8B-GGUF` · `llama3.2:3b` · `gemma-3-4b-it-Q4_K_M.gguf`). 이름에 갈래가 둘이면 먼저 나온 쪽이고
// (`DeepSeek-R1-Distill-Qwen-7B` 는 DeepSeek 이다), 같은 자리에서 시작하면 표의 위쪽이다(`Llama-3.1-Nemotron` 은 NVIDIA 의 것이다). 갈래의 로고는 매니페스트의 `ids.model` 이다.
const MODEL_FAMILIES = {
  nemotron: /(llama-[\d._]+-)?nemotron|(mistral-nemo-)?minitron/,
  deepseek: /deepseek/,
  smollm: /smol(lm|vlm)/,
  mistral: /(mi|mini|magi|dev|code)stral|(mix|pix|vox)tral/,
  gemma: /gemma/,
  'gpt-oss': /gpt[-_ ]?oss/,
  kimi: /kimi|moonlight/,
  glm: /(?<![a-z])(chat)?glm/,
  minimax: /minimax/,
  hunyuan: /hunyuan|(?<![a-z])hy(-?\d|-mt)/,
  ernie: /(?<![a-z])ernie/,
  seed: /seed-(oss|coder)|bytedance-seed/,
  mimo: /(?<![a-z])mimo/,
  hyperclova: /hyperclova/,
  kanana: /kanana/,
  solar: /solar-?(pro|open|mini|\d)/,
  lfm: /(?<![a-z])lfm/,
  command: /command-?[ra](?![a-z])|c4ai|cohere|(?<![a-z])aya(?![a-z])/,
  minicpm: /minicpm/,
  grok: /grok/,
  qwen: /qwen|qwq|qvq/,
  llama: /(?<!tiny|o)llama(?!\.?cpp)/,
}

/** 모델의 이름에서 읽은 갈래. 파일의 경로면 폴더의 이름은 보지 않는다. 모르는 이름이면 null */
export function modelFamily(name) {
  const text = String(name || '').toLowerCase().replace(/^(?:[a-z]:)?[\\/].*[\\/]/, '')
  let found = null
  for (const [family, pattern] of Object.entries(MODEL_FAMILIES)) {
    const at = text.search(pattern)
    if (at >= 0 && (!found || at < found.at)) found = { family, at }
  }
  return found?.family ?? null
}

// ── 채팅 엔진의 드라이버 → 로고 ──────────────────────────────────────────
// 엔진 전용 에이전트(Agent Hub 의 Default 묶음)는 로스터 문서 없이 엔진의 드라이버 id 로 얼굴을 찾는다(`agentKey(null, driver)`). 카탈로그 id 와 같은 드라이버
// (`codex` · `cursor` · `grok` · `opencode` · `pi` · `antigravity` · `kiro`)는 하네스 표가 풀고, 이 표는 카탈로그에 없는 드라이버만 잇는다 - 엔진이 그 인스턴스에
// 그리는 마크와 같다(채팅 엔진의 ProviderInstanceIcon: claudeAgent 는 Claude, localModel 은 여러 서버가 내주는 이 PC 의 모델이라 어느 회사의 마크도 아닌 서버 그림이다 - D768). 하네스 표(`ids.harness`)는 카탈로그 이름만 받으므로(시험이 잠근다)
// 드라이버 이름을 거기 적지 않는다. `muse`(Muse Code) · `fx` · `acpRegistry` 는 매니페스트에 그것의 마크가 없어 중립이다 - Muse 의 그림은 개인 에이전트 Muse 의
// 소유자 사진(basis owner)이라 벤더 마크가 아니고, ACP 레지스트리의 아이콘은 바깥 주소에서 오며 이 앱은 바깥을 부르지 않는다.
// 값은 [이름 공간, 그 안의 id] - 매니페스트를 거쳐 푸니 로고 키를 이 파일에 적지 않는다.
const ENGINE_DRIVERS = {
  localModel: ['provider', 'local'],
  claudeAgent: ['harness', 'claude'],
}

// ── 에이전트 문서 판독 ────────────────────────────────────────────────
// 명령의 파일 이름 — 경로 · 확장자를 뗀 소문자(서버 `roster.is_hermes_command` 와 같은 정규화)
const commandName = (v) => (typeof v === 'string' ? v.trim().split(/[\\/]/).pop().replace(/\.(exe|cmd|bat|ps1)$/i, '').toLowerCase() : '')

/** 서버 `roster.hermes_profile_of_agent` 의 Hermes 표지와 같다 — 명령 · 출처가 hermes 바이너리, id · 모델 id 가 `hermes`/`hermes-…`, 스트림이 `hermes-text`,
 *  인자에 hermes 명령이나 `HERMES_HOME=` 이 있다(WSL 의 `wsl … hermes` · 프로필 가져오기). */
export function isHermesAgent(agent) {
  const engine = agent?.engine || {}
  const ids = [agent?.id, engine.model_id].filter(Boolean).map((v) => String(v).trim().toLowerCase())
  const args = [...(Array.isArray(engine.args) ? engine.args : []), ...(Array.isArray(engine.headless?.args) ? engine.headless.args : [])]
  return commandName(engine.command) === 'hermes' || commandName(agent?.provenance?.origin) === 'hermes'
    || ids.some((v) => v === 'hermes' || v.startsWith('hermes-'))
    || engine.stream?.format === 'hermes-text'
    || args.some((a) => commandName(a) === 'hermes' || (typeof a === 'string' && a.startsWith('HERMES_HOME=')))
}

// ── MCP 서버 → 앱 ─────────────────────────────────────────────────────
// 대부분의 MCP 서버는 앱이다(D769). 이름에서 붙이는 말(`claude.ai Notion` · `plugin:<플러그인>:linear` · `mcp-server-github` · `notion-mcp`)을 떼면 앱의 id 가 남는다
const SERVER_NOISE = new Set(['mcp', 'server', 'claude', 'ai', 'api', 'official', 'remote'])
const SERVER_ALIAS = { jira: 'atlassian', confluence: 'atlassian', gdrive: 'googledrive' }
const squeezed = (id) => id.replaceAll('-', '')

// ── SVG 글 → 안쪽 그림 ────────────────────────────────────────────────
/** 한 색으로 칠하는 마크의 SVG 글에서 `viewBox` 와 path 들을 읽는다 — `{ viewBox, paths: [{ d, fillRule }] }`, 읽을 수 없으면 null.
 *  path 의 `d` · `fill-rule` 만 쓴다(칠은 호출부가 정한다). 이 꼴을 지키는지는 tests/governance/test_agent_logos.py 가 파일마다 잰다. */
export function parseMarkup(text) {
  if (typeof text !== 'string') return null
  const root = /<svg\b[^>]*>/i.exec(text)
  const vb = root ? /\bviewBox\s*=\s*["']([^"']+)["']/i.exec(root[0]) : null
  const box = vb ? vb[1].trim().split(/[\s,]+/).map(Number) : null
  if (!box || box.length !== 4 || box.some((n) => !Number.isFinite(n)) || box[2] <= 0 || box[3] <= 0) return null
  const paths = []
  const re = /<path\b([^>]*?)\/?>/gi
  for (let m = re.exec(text); m; m = re.exec(text)) {
    const d = /\bd\s*=\s*(?:"([^"]*)"|'([^']*)')/.exec(m[1])
    if (!d) return null
    const rule = /\bfill-rule\s*=\s*["']([^"']+)["']/i.exec(m[1])
    paths.push({ d: d[1] ?? d[2], fillRule: rule ? rule[1] : undefined })
  }
  return paths.length ? { viewBox: box.join(' '), paths } : null
}

// ── 해소기 ────────────────────────────────────────────────────────────
/** 매니페스트로 해소기를 만든다. `apiRuntimes` 는 키로 만든 API 에이전트의 런타임 집합(`lib/nodeFamily.js` 의 `API_RUNTIMES`) — 순수 모듈이 그 파일을 끌어오지
 *  않게 호출부가 넘긴다. 반환의 `*Key` 는 전부 **로고 키를 돌려준다**(모르면 `fallback`) — 던지지도 null 도 내지 않는다. */
export function createLogoResolver(manifest, { apiRuntimes = new Set() } = {}) {
  const logos = manifest?.logos && typeof manifest.logos === 'object' ? manifest.logos : {}
  const ids = manifest?.ids && typeof manifest.ids === 'object' ? manifest.ids : {}
  const fallback = typeof manifest?.fallback === 'string' && own(logos, manifest.fallback) ? manifest.fallback : 'generic'

  const entry = (key) => own(logos, key) || null
  const lookup = (space, id) => {
    const key = own(own(ids, space) || {}, id)
    return typeof key === 'string' && entry(key) ? key : null
  }
  // 중립 로고로 가는 줄(예: aider)은 "아는 id" 가 아니다 — 아래 폴백(dsh · 제공자)으로 내려가게 둔다
  const known = (space, id) => {
    const key = lookup(space, id)
    return key && key !== fallback ? key : null
  }

  const familyKey = (name) => lookup('model', modelFamily(name))
  const localModelKey = (name) => familyKey(name) || known('provider', 'local') || fallback

  // 앱 id 의 띄어쓰기(`hugging-face` · `huggingface`)는 가리지 않는다
  const appIds = new Map(Object.keys(own(ids, 'app') || {}).map((id) => [squeezed(id), id]))
  const bare = (words) => words.filter((word) => word && !SERVER_NOISE.has(word)).join('')
  // 붙이는 말이 제 이름에 든 앱(`read-ai`)은 떼고 나면 남의 이름과 같아진다 - 제 낱말이 나란히 있을 때만 그 앱이다
  const wordy = Object.keys(own(ids, 'app') || {}).filter((id) => bare(id.split('-')) !== squeezed(id))
  const appOf = (name) => {
    const words = String(name || '').toLowerCase().split(':').pop().split(/[^a-z0-9]+/)
    const id = bare(words)
    return appIds.get(own(SERVER_ALIAS, id) || id)
      || wordy.find((app) => bare(app.split('-')) === id && ` ${words.join(' ')} `.includes(` ${app.replaceAll('-', ' ')} `)) || null
  }
  // 앱의 마크가 남의 것을 빌린 앱(`filesystem` 은 MCP 마크다)은 제 id 가 이름이다
  const appName = (id) => (lookup('app', id) === id ? entry(id).name : id[0].toUpperCase() + id.slice(1).replaceAll('-', ' '))

  function inferredHarness(agent) {
    const cmd = commandName(agent?.engine?.command)
    if (known('harness', cmd)) return cmd
    return isHermesAgent(agent) ? 'hermes' : null
  }

  /** 어느 카탈로그 id 로 그릴 것인가. 로스터 문서가 있으면 서버가 조인해 준 harness_id 가 정본이고, 없으면(로스터를 안 넘기는 Runs · Chat 캔버스)
   *  agent_ref 를 카탈로그 id 로 시도한다 — 백엔드 `harness_row_for` 의 첫 단계와 같은 규칙이다. */
  function harnessIdOf(agent, agentRef = null) {
    if (agent) return agent.harness_id || inferredHarness(agent)
    return agentRef || null
  }

  /** 하네스를 모를 때의 제공자 — API 런타임은 엔진 모델 이름의 짐작까지(편의 `engine.model` 이 먼저), 명령 런타임은 등록 모델 id 표와 서브모델만 본다
   *  (아무 명령 이름이나 짐작하면 `local-…` 같은 이름이 남의 마크를 얻는다). 모르면 null. */
  function fallbackProvider(agent) {
    const engine = agent?.engine || {}
    const p = apiRuntimes.has(agent?.runtime)
      ? providerOf(engine.model || engine.model_id, engine.submodel)
      : registeredProviderOf(engine.model_id) || (engine.submodel ? providerOf(null, engine.submodel) : null)
    return p && p !== 'external' ? p : null
  }

  /** 엔진 드라이버 id 의 로고 키 — 표(`ENGINE_DRIVERS`)에 있고 매니페스트가 그 id 를 알 때만, 아니면 null */
  function driverKey(driver) {
    const route = own(ENGINE_DRIVERS, driver)
    return route ? known(route[0], route[1]) : null
  }

  return {
    fallback,
    entry,
    /** 접근 이름에 쓰는 브랜드 이름 */
    nameOf: (key) => entry(key)?.name || entry(fallback)?.name || 'Agent',
    harnessIdOf,
    harnessKey: (id) => known('harness', id) || fallback,
    providerKey: (id) => known('provider', id) || fallback,
    serviceKey: (id) => lookup('service', id) || fallback,
    /** Apps 카탈로그 앱 id(`github` · `notion` …)의 마크 — 없으면 null(부르는 쪽이 글자 표지를 그린다. 앱은 에이전트가 아니라 중립 로고를 쓰지 않는다). */
    appKey: (id) => lookup('app', id),
    /** 전문 도구 id(`blender` · `godot` …)의 마크(D843) — 없으면 null(부르는 쪽이 도구의 선 그림을 그린다). */
    toolKey: (id) => lookup('tool', id),
    /** MCP 서버를 앱으로 읽은 답 `{ app, name }`. 아는 앱이면 그 앱의 id 와 이름이고(사람이 따로 지은 이름은 그대로 둔다), 아니면 `app` 이 null 이다 - 직접 더한 서버(Custom MCP)다 */
    serverApp(id, name = id) {
      const named = appOf(name)
      return { app: named || appOf(id), name: named ? appName(named) : name || id }
    },
    modelKey(modelId, submodel = null) {
      const p = providerOf(modelId, submodel)
      return (p && known('provider', p)) || fallback
    },
    /** 이 PC 에서 도는 모델의 이름(저장소 · 파일 · 서버의 모델 id)이 말하는 로고. 갈래를 모르면 null 이다 - 부르는 쪽이 로고 없이 그린다 */
    familyKey,
    /** 이 PC 의 모델 하나가 줄로 서는 자리의 로고. 갈래를 모르면 이 PC 의 모델 그림(서버)이다 */
    localModelKey,
    /** 에이전트 문서(또는 id 하나)의 얼굴. 순서: 하네스 → (문서가 없으면) 엔진 드라이버 → dsh 런타임 → 이 PC 의 모델(서버의 `on_local_model`) → 엔진 모델의 제공자 → 중립.
     *  이 PC 의 모델은 그 모델의 로고이고(서버의 `local_model`, D810) 갈래를 모르면 이 PC 의 모델 그림이다(D768). */
    agentKey(agent = null, agentRef = null) {
      const hid = harnessIdOf(agent, agentRef)
      const byHarness = hid ? known('harness', hid) : null
      if (byHarness) return byHarness
      if (!agent) return driverKey(agentRef) || fallback
      if (agent.runtime === 'dsh') return known('provider', 'deepseek') || fallback
      if (agent.on_local_model === true) return localModelKey(agent.local_model)
      const p = fallbackProvider(agent)
      return (p && known('provider', p)) || fallback
    },
  }
}

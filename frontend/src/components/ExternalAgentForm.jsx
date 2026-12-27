// 명령·API 로 에이전트 제작(D62·M1·D187) — Studio › Create an agent 의 다음 단계에 **인라인**으로 들어가는 폼. 저장하면 곧 등록되고 켜진다(CreateAgent 가 끝맺는다).
//
// 두 종류만 받는다:
//   · cli  — Command-line agent. 늘 보이는 칸은 넷이다: Name · Command · How to send the prompt · Output. 나머지(Arguments · Model flag · Resume flag · Answer field ·
//            ACP 시동 인자 · 기본 모델 · Hermes 프로필 · Agent ID · Notes)는 접힌 `Advanced` 안에 남는다(P7). "How to send the prompt" 는 저장되는 선언을 바꾸지 않는다 -
//            인자 배열의 모양(마지막 인자 / 플래그 뒤 / ACP 세션)을 읽고 고칠 뿐이다(순수 함수는 lib/commandForm.js, 프리셋마다 시험이 잰다).
//            프리셋 `ACP agent` 는 같은 자리에서 ACP 를 말하는 에이전트를 받는다(D135, acp 어댑터) — 인자는 에이전트를 ACP 서버로 띄우는 것이고 `{prompt}` 가 없다.
//   · http — API 모델(S13): 제공자 카드 일곱(OpenAI · Anthropic · DeepSeek · xAI · OpenRouter · Local/Ollama · Custom). Anthropic 은
//            Messages API(anthropic 어댑터), 그 밖은 OpenAI 호환 `{base_url}/chat/completions`(openai_compat). 모델 목록은 서버 프록시로
//            받는다 — 키는 서버 env 로 가고 응답에 없다. D115: 키를 넣고 칸을 떠나면(또는 이미 키가 있으면) 목록을 **저절로** 받아
//            검색 픽커(`ModelCombobox`)에 채우고, id 를 안 적었으면 고른 모델 이름에서 제안한다 — 제공자 고르기 → 키 → 모델 고르기 → Create agent.
//            Server address(base_url) · Key name(API 키 변수 이름) · 단가는 `Advanced` 에 남는다 - 비용 문(Nebula N1b-1)이 단가를 읽으므로 지우지 않는다.
// 저장 전에 **Test** 로 실제로 한 번 불러 볼 수 있다 — 저장하고 나서 실행이 깨지면 원인이 선언인지 인증인지 구조인지 갈리지 않기 때문이다.
// 결과는 한 줄(`Works · 3.2s` / `Didn't work — …`)이고 원문 · 실행한 명령 · 고치는 길은 접힌 `Details` 안에 그대로 있다(P2).
// 접힌 `Advanced` 는 제공자가 안쪽 칸을 채우라고 할 때(Custom 의 Server address) 또는 안쪽 칸을 가리키는 오류가 났을 때 저절로 열린다 -
// 프로필을 비운 Hermes 명령에서 Create 를 누르면 오류가 그 칸을 가리켜 열리고 포커스가 간다(처음부터 열어 두지는 않는다).
// HTTP 의 키 **값**은 등록 자리에서 받아 런타임이 읽는 파일로 보낸다(D105). manifest 에는 이름만.
// ⚠️ 제공자 마크(`providerMark`)는 부르는 쪽이 쥐여 준다 - 로고 모듈은 `import.meta.glob` 을 써서 이 파일이 직접 불러오면 esbuild 로 폼을 묶는 시험이 깨진다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import ModelCombobox from './ModelCombobox.jsx'
import ProbeCostWindow, { ProbeMeasurement, useSaveCap } from './ProbeCostWindow.jsx'
import SegTabs from './SegTabs.jsx'
import InfoTip from './InfoTip.jsx'
import ChoiceCards from './studio/ChoiceCards.jsx'
import StudioError from './studio/StudioError.jsx'
import { clone } from '../lib/clone.js'
import { useDirtyGuard } from '../lib/useDirtyGuard.js'
import { usdMilli } from '../lib/spend.js'
import { studioError, testFailure } from '../lib/studioError.js'
import { CLI_PRESETS, applyPromptMode, argsText, errorInAdvanced, flagOf, isAutoName, parseArgs, promptMode } from '../lib/commandForm.js'

// 이미 검증된 선언 — 처음 쓰는 사람이 인자 문법을 몰라도 붙일 수 있게 한다. 명령 프리셋 넷은 lib/commandForm.js 에 있다(시험이 그 모양을 잰다).
// API 프리셋(S13) — `provider` 는 ModelLogo 의 마크·색을 고른다, `api.format` 이 어댑터를 고른다(anthropic 만 Messages API)
const PRESETS = {
  ...CLI_PRESETS,
  openai: apiPreset('OpenAI', 'openai', 'https://api.openai.com/v1', 'OPENAI_API_KEY', 'openai_compat'),
  anthropic: apiPreset('Anthropic', 'anthropic', 'https://api.anthropic.com/v1', 'ANTHROPIC_API_KEY', 'anthropic'),
  deepseek: apiPreset('DeepSeek', 'deepseek', 'https://api.deepseek.com/v1', 'DEEPSEEK_API_KEY', 'openai_compat'),
  xai: apiPreset('xAI', 'xai', 'https://api.x.ai/v1', 'XAI_API_KEY', 'openai_compat'),
  openrouter: apiPreset('OpenRouter', 'openrouter', 'https://openrouter.ai/api/v1', 'OPENROUTER_API_KEY', 'openai_compat'),   // 한 키로 수백 모델(D115)
  local: apiPreset('Local / Ollama', 'external', 'http://127.0.0.1:11434/v1', null, 'openai_compat', { input_per_mtok: 0, output_per_mtok: 0, currency: 'USD' }),
  lmstudio: apiPreset('LM Studio', 'external', 'http://127.0.0.1:1234/v1', null, 'openai_compat', { input_per_mtok: 0, output_per_mtok: 0, currency: 'USD' }),
  llamacpp: apiPreset('llama.cpp', 'external', 'http://127.0.0.1:8080/v1', null, 'openai_compat', { input_per_mtok: 0, output_per_mtok: 0, currency: 'USD' }),
  vllm: apiPreset('vLLM', 'external', 'http://127.0.0.1:8000/v1', null, 'openai_compat', { input_per_mtok: 0, output_per_mtok: 0, currency: 'USD' }),
  custom_api: apiPreset('Custom', 'external', '', null, 'openai_compat'),   // 기본 URL 없음 — :8000 은 Nabla 자신이라 Load models 가 자기를 찔렀다; 빈 값이면 버튼이 잠긴다
}
// 프리셋 키 → 서버 프록시의 provider id(`GET /api/registry/providers/{id}/models`)
const PROVIDER_ID = { openai: 'openai', anthropic: 'anthropic', deepseek: 'deepseek', xai: 'xai', openrouter: 'openrouter', local: 'local', lmstudio: 'lmstudio', llamacpp: 'llamacpp', vllm: 'vllm', custom_api: 'custom' }
const LOCAL_PRESETS = new Set(['local', 'lmstudio', 'llamacpp', 'vllm'])
// 모델 이름 → 에이전트 id 제안(D115): 마지막 경로 조각을 스키마 규칙(소문자·숫자·-·_, 글자로 시작, 32자)에 맞춘다
export const idFromModel = (m) => String(m || '').split('/').pop().toLowerCase().replace(/[^a-z0-9_-]+/g, '-')
  .replace(/^[^a-z]+/, '').replace(/-+$/, '').slice(0, 32)
// 늦게 도착한 모델 목록 응답이 현재 폼 상태(프리셋 · 요청 순번 · 서버 주소)와 어긋나는지 잰다(D720)
export function isLoadResponseStale({
  askedPreset,
  currentPreset,
  startedSeq,
  currentSeq,
  requestedBaseUrl = '',
  currentBaseUrl = '',
}) {
  if (currentPreset !== askedPreset || currentSeq !== startedSeq) return true
  return String(requestedBaseUrl || '').trim() !== String(currentBaseUrl || '').trim()
}
// 비동기 자격 확인 뒤 자동 목록 조회를 시작해도 되는지 잰다 - 프리셋 전환 · 재요청 · 이펙트 정리 뒤에는 막는다
export function canTriggerAutoLoad({ cancelled = false, askedPreset, currentPreset, startedSeq, currentSeq }) {
  return !cancelled && currentPreset === askedPreset && currentSeq === startedSeq
}
// 고른 모델을 엔트리에 싣는다 — 기본 모델은 submodels 안에 있어야 한다(레지스트리 불변식)
export function applyModelSelection(c, m, list, details = [], { idTouched = false } = {}) {
  const info = Array.isArray(details) ? details.find((d) => d.id === m) || null : null
  c.api = { ...(c.api || {}), model: m }
  const pool = (list || []).slice(0, 50)
  c.submodels = m ? (pool.includes(m) ? pool : [m, ...pool.slice(0, 49)]) : []
  for (const key of info ? ['capabilities', 'efforts'] : []) {
    if (Array.isArray(info[key]) && info[key].length) c[key] = info[key]
    else delete c[key]
  }
  if (!idTouched && m) c.id = idFromModel(m)
}
export const isHermesCommand = (cmd) =>
  /^(?:.*[\\/])?hermes(?:\.(?:exe|cmd|bat|ps1))?$/i.test(String(cmd || '').trim())
export const hermesDisplayName = (profile) => {
  const p = String(profile || '').trim().toLowerCase()
  return p && p !== 'default' ? `Hermes · ${p}` : 'Hermes'
}
export const hermesProfileFromArgs = (args) => {
  if (!Array.isArray(args)) return ''
  for (let i = 0; i < args.length; i++) {
    const a = String(args[i] ?? '')
    if (a === '--') break
    if (a === '--profile' || a === '-p') {
      const nxt = String(args[i + 1] ?? '').trim().toLowerCase()
      return nxt && nxt !== 'default' && !nxt.startsWith('-') && !nxt.includes('{') ? nxt : ''
    }
    if (a.startsWith('--profile=') || a.startsWith('-p=')) {
      const val = a.slice(a.indexOf('=') + 1).trim().toLowerCase()
      return val && val !== 'default' && !val.includes('{') ? val : ''
    }
  }
  return ''
}
export const withHermesProfileArgs = (args, profile) => {
  const src = Array.isArray(args) ? args : []
  const rest = []
  for (let i = 0; i < src.length; i++) {
    const a = String(src[i] ?? '')
    if (a === '--profile' || a === '-p') {
      const nxt = String(src[i + 1] ?? '').trim()
      if (nxt && !nxt.startsWith('-')) i += 1
      continue
    }
    if (a.startsWith('--profile=') || a.startsWith('-p=')) continue
    rest.push(src[i])
  }
  const p = String(profile || '').trim().toLowerCase()
  return p && p !== 'default' ? ['--profile', p, ...rest] : rest
}
const runtimeOf = (entry) => (entry.api?.format === 'anthropic' ? 'anthropic' : 'openai_compat')

// `pricing` 은 선택이다(USD / 100만 토큰). 로컬 끝점만 `0 / 0` 으로 미리 채운다 - 비용 문(Nebula N1b-1)은 단가를 모르는 API 를 종량으로 보고 보내지 않는다:
// 루프백 주소 + 입력 · 출력 단가가 **명시적으로 0** 일 때만 공짜(로컬)로 읽는다.
function apiPreset(label, provider, base_url, api_key_env, format, pricing = null) {
  return {
    label,
    entry: {
      id: '', interface: 'api', provider, tier: 'mid', agentic: false, supports_session: false,
      api: { format, base_url, api_key_env, model: '' }, submodels: [], notes: '',
      ...(pricing ? { pricing } : {}),
    },
  }
}

// 가격 칸(문자열) ↔ 엔트리의 `pricing`. 둘 다 0 이상의 수일 때만 싣는다 - 하나만 있으면 단가를 모르는 것과 같아(서버가 상한을 못 구한다) 아예 뺀다.
const priceOf = (entry) => ({
  input: entry?.pricing?.input_per_mtok != null ? String(entry.pricing.input_per_mtok) : '',
  output: entry?.pricing?.output_per_mtok != null ? String(entry.pricing.output_per_mtok) : '',
})
const priceNumber = (text) => (String(text).trim() === '' ? NaN : Number(text))
function withPricing(entry, price) {
  if (entry.interface !== 'api') return entry
  const { pricing: _old, ...rest } = entry
  const input = priceNumber(price.input)
  const output = priceNumber(price.output)
  return Number.isFinite(input) && Number.isFinite(output) && input >= 0 && output >= 0
    ? { ...rest, pricing: { input_per_mtok: input, output_per_mtok: output, currency: 'USD' } } : rest
}
// 이름 칸은 앞뒤 공백을 걷어 보낸다 - 비면 칸 자체를 뺀다(표시 이름은 id 로 내려간다)
function withName(entry) {
  const n = String(entry.name == null ? '' : entry.name).trim()
  if (n === entry.name) return entry
  const { name: _old, ...rest } = entry
  return n ? { ...rest, name: n } : rest
}

// 제공자가 접힌 Advanced 안의 칸을 직접 채우라고 하는가 - Custom 은 기본 주소가 없어 Server address 가 필수다(열어 둔다).
// Hermes 의 프로필도 필수지만 처음부터 열어 두지는 않는다 - Create 를 누르면 오류가 그 칸을 가리켜 Advanced 가 열린다(save).
function needsAdvanced(entry, preset) {
  return entry.interface === 'api' && preset === 'custom_api' && !entry.api?.base_url
}

// 연결 시험 결과 한 줄 - 성공 `Works · 3.2s`, 측정이 끝나면 `Measurement finished`, 아니면 `Didn't work`
function probeLine(p) {
  if (p.ok) return p.seconds != null ? `Works · ${p.seconds}s` : 'Works'
  if (p.measurement) return 'Measurement finished'
  return testFailure(p.error).line
}
// 옛 머리글 - 접힌 Details 안에 그대로 둔다(어느 단계에서 막혔는지 감사 · 디버그에 필요하다)
function probeHeading(p) {
  if (p.ok) return `Connected · ${p.seconds}s`
  if (p.measurement) return 'Measurement finished'
  return p.stage === 'cost' ? 'Test not sent - Nabla cannot cap its cost' : `Connection failed (${p.stage})`
}

// 칸 한 줄 - 이름표 뒤에 풀이 글을 늘어놓지 않는다. 풀이가 있으면 ⓘ 툴팁(`tip`)이다
const Row = ({ label, tip, children }) => (
  <div className="mb-2.5">
    <div className="text-xs text-mut mb-1">{label}{tip ? <> <InfoTip label={label} text={tip} /></> : null}</div>
    {children}
  </div>
)

// 인자 칸 - 한 줄에 하나. 끝에서 Enter 를 쳐도 새 줄이 사라지지 않도록 친 글을 따로 쥐고, 배열은 그 글을 쪼갠 것으로 알린다.
// 바깥(프리셋 고르기 · 방식 바꾸기)이 배열을 바꾸면 글도 따라간다.
function ArgsField({ value, onChange, rows = 3, ...rest }) {
  const [text, setText] = useState(() => argsText(value))
  useEffect(() => { if (argsText(parseArgs(text)) !== argsText(value)) setText(argsText(value)) }, [value])  // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <textarea rows={rows} className="input font-mono text-xs" value={text} {...rest}
      onChange={(e) => { setText(e.target.value); onChange(parseArgs(e.target.value)) }} />
  )
}

const PROMPT_WAYS = [
  { value: 'last', label: 'As the last argument', title: 'The prompt goes at the end of the command' },
  { value: 'flag', label: 'After a flag…', title: 'The prompt follows a flag such as -p' },
  { value: 'acp', label: 'ACP', title: 'The agent talks over a session instead of taking the prompt as an argument' },
]
const OUTPUT_WAYS = [
  { value: 'text', label: 'Text', title: "The program's output is the answer" },
  { value: 'json', label: 'JSON', title: 'The answer is pulled from a field of the JSON output' },
]

export default function ExternalAgentForm({ kind = 'cli', onSaved, providerMark = null, onDirtyChange = null }) {
  const isHttp = kind === 'http'
  const [preset, setPreset] = useState(isHttp ? 'openai' : 'hermes')
  const [entry, setEntry] = useState(() => clone(PRESETS[isHttp ? 'openai' : 'hermes'].entry))
  const [price, setPrice] = useState(() => priceOf(PRESETS[isHttp ? 'openai' : 'hermes'].entry))   // 입력 · 출력 단가 칸(문자열) - 보낼 때 엔트리의 `pricing` 이 된다
  const [keyValue, setKeyValue] = useState('')       // HTTP 키 값 — 이 요청에만 살고 화면에 안 남긴다
  const [models, setModels] = useState(null)         // 모델 목록(S13) — null 이면 아직 안 받았다
  const [modelDetails, setModelDetails] = useState([])   // 로컬 모델 능력·역할 상세
  const [excludedNonAgent, setExcludedNonAgent] = useState([])   // 에이전트 픽커에서 제외된 비-에이전트 모델 목록
  const [probe, setProbe] = useState(null)           // {ok, error, text, seconds, command}
  const cap = useSaveCap(probe, setProbe)            // 창을 저장하지 않고 닫은 측정 - 결과 카드에서도 저장한다(D835)
  const [costWin, setCostWin] = useState(null)       // 종량 API 의 연결 시험이 돌려준 비용 창 자료(`stage: "cost"`) - 있으면 누르기 전의 창이 열린다(Nebula N1b-1)
  const [busy, setBusy] = useState(false)
  const [testing, setTesting] = useState(false)
  const [loadingModels, setLoadingModels] = useState(false)
  const [err, setErr] = useState('')
  // 사람이 칸을 고쳤다 - 떠남 보호(D492)가 "잃을 것이 있다" 고 읽는 근거다. 프리셋을 고르면 비우고, 자동으로 받은 모델 목록(quiet)은 세지 않는다
  const [touched, setTouched] = useState(false)
  const [mode, setMode] = useState(() => promptMode(PRESETS[isHttp ? 'openai' : 'hermes'].entry))   // How to send the prompt - 사람이 고른 방식(선언만으로는 갈리지 않는 모양이 있다)
  const [flagText, setFlagText] = useState(null)     // 플래그 칸을 치는 동안의 글 - 인자에는 다듬은 낱말이 실린다
  const [advOpen, setAdvOpen] = useState(() => needsAdvanced(PRESETS[isHttp ? 'openai' : 'hermes'].entry, isHttp ? 'openai' : 'hermes'))
  const idTouched = useRef(false)                    // 사용자가 id 를 직접 쳤으면 모델에서 제안하지 않는다(D115)
  const autoLoaded = useRef('')                      // 프리셋별 자동 목록은 한 번만
  const loadSeq = useRef(0)                          // 늦게 돌아온 모델 목록 응답이 최신 reload · 프리셋 전환을 덮지 않게 한다
  const hermesRef = useRef(null)                     // 프로필이 비었다는 오류가 나면 그 칸으로 포커스를 준다

  // 지금 고른 프리셋 · 조회 대상 서버 주소 · 엔트리 — 재조회 중 모델을 바꿔도 최신 Reload 응답을 버리지 않으며, 프리셋 · 서버 주소 전환 시에만 옛 응답을 버린다(D720)
  const presetRef = useRef(preset)
  presetRef.current = preset
  const queryAddressRef = useRef(entry.api?.base_url || '')
  const entryRef = useRef(entry)
  entryRef.current = entry
  const pick = (k) => {
    const nextEntry = clone(PRESETS[k].entry)
    loadSeq.current += 1
    idTouched.current = false
    presetRef.current = k
    queryAddressRef.current = nextEntry.api?.base_url || ''
    entryRef.current = nextEntry
    setPreset(k); setEntry(nextEntry); setPrice(priceOf(nextEntry))
    setProbe(null); setErr(''); setModels(null); setModelDetails([]); setExcludedNonAgent([]); setLoadingModels(false); setTouched(false); setMode(promptMode(nextEntry)); setFlagText(null)
    if (!nextEntry.api?.api_key_env) setKeyValue('')
  }
  // 함수형 갱신 — 모델 목록처럼 await 뒤에 부르는 자리가 있어서다. 렌더 때의 entry 를 복제하면 그 사이 사용자가 친
  // 칸(id 등)이 되돌아갔다(D118 감사 F-15). fn 은 복제본만 고치는 순수 함수여야 한다(StrictMode 가 두 번 부른다).
  const set = (fn, { auto = false } = {}) => { setEntry((prev) => { const c = clone(prev); fn(c); return c }); setProbe(null); if (!auto) setTouched(true) }
  // 선언을 통째로 새로 지어 바꾼다(프롬프트 보내는 방식) - fn 은 받은 선언을 건드리지 않고 새 선언을 돌려준다
  const swap = (fn) => { setEntry((prev) => fn(prev)); setProbe(null); setTouched(true) }
  const isCli = entry.interface === 'cli'
  const outgoing = withName(withPricing(entry, price))         // 시험 · 저장이 서버로 보내는 엔트리 - 단가 칸이 채워졌으면 `pricing` 이 든다
  const isHermes = isCli && isHermesCommand(entry.command)
  const hermesProfile = isHermes ? hermesProfileFromArgs(entry.adapter === 'acp' ? entry.acp?.args : entry.cli?.args) : ''
  const needsAdv = needsAdvanced(entry, preset)
  // 만들던 에이전트 - 저장하지 않은 채 창을 닫거나 업데이트를 설치하면 사라진다(D492). 반쯤 채운 선언을 대신 등록할 수는 없으므로 Save 는 내지 않는다(Discard / Cancel).
  const dirty = touched || keyValue.trim() !== ''
  useDirtyGuard({ label: `Studio · New ${isHttp ? 'API' : 'command'} agent`, dirty })
  // 앱 안에서 떠날 때(Back · Studio · Close) 먼저 묻도록 부른 쪽에 알린다(CreateAgent)
  useEffect(() => { onDirtyChange?.(dirty) }, [dirty])  // eslint-disable-line react-hooks/exhaustive-deps

  // 접힌 칸에 입력이 필요해지면 연다(사람이 닫은 뒤에는 상태가 바뀌기 전까지 다시 열지 않는다). 안쪽 칸을 가리키는 오류가 나도 연다.
  useEffect(() => { if (needsAdv) setAdvOpen(true) }, [needsAdv])
  useEffect(() => {
    const message = err?.detail || (probe && !probe.ok && (probe.stage === 'validate' || probe.stage === 'cost') ? `${probe.error || ''}; ${probe.fix || ''}` : '')
    if (message && errorInAdvanced(message, isHttp ? 'http' : 'cli')) setAdvOpen(true)
  }, [err, probe])  // eslint-disable-line react-hooks/exhaustive-deps

  const setCli = (patch) => set((c) => {
    c.cli = { ...(c.cli || {}), ...patch }
    if (isHermesCommand(c.command) && isAutoName(c.name)) {   // 사람이 지은 이름은 지킨다 - 비었거나 자동으로 지어진 이름만 프로필을 따라간다
      const p = hermesProfileFromArgs(c.cli.args)
      if (p) c.name = hermesDisplayName(p)
      else delete c.name
    }
  })
  const setHermesProfile = (raw) => set((c) => {
    const p = String(raw || '').trim().toLowerCase()
    if (c.adapter === 'acp') {
      c.acp = { ...(c.acp || {}), args: withHermesProfileArgs(c.acp?.args || ['acp'], p) }
    } else {
      c.cli = { ...(c.cli || {}), args: withHermesProfileArgs(c.cli?.args || ['-z', '{prompt}'], p) }
    }
    if (p && p !== 'default') {
      if (isAutoName(c.name)) c.name = hermesDisplayName(p)
      if (!idTouched.current) c.id = idFromModel('hermes-' + p) || 'hermes'
    } else {
      if (isAutoName(c.name)) delete c.name
      if (!idTouched.current) c.id = 'hermes'
    }
  })
  // 이름 -> id 제안(Name 이 비면 프리셋의 id 로 돌아간다). id 를 직접 쳤으면 건드리지 않는다
  const setName = (raw) => set((c) => {
    if (raw.trim()) c.name = raw; else delete c.name
    if (!idTouched.current) c.id = raw.trim() ? idFromModel(raw) : PRESETS[preset].entry.id
  })
  // 인자를 직접 고쳤다 - 읽을 수 있으면 방식도 거기 맞춘다(사람이 칸에서 손으로 바꾼 것을 방식 고르기가 따라간다)
  const setArgs = (args) => { setCli({ args }); setMode(promptMode({ adapter: entry.adapter, cli: { args } })); setFlagText(null) }
  const choosePrompt = (next) => {
    if (next === mode) return
    swap((prev) => applyPromptMode(prev, next, next === 'flag' ? '-p' : '', mode))
    setMode(next); setFlagText(null)
  }
  const typeFlag = (value) => { setFlagText(value); swap((prev) => applyPromptMode(prev, 'flag', value, 'flag')) }

  const runProbe = async () => {
    setBusy(true); setTesting(true); setErr(''); setProbe(null)
    try {
      const out = await api.probeModel(outgoing)
      // 종량 API 는 서버가 호출하지 않고 비용 창의 자료를 돌려준다 - 창을 열고, 보내는 것은 거기서 사람이 누른 한 번뿐이다
      if (out?.stage === 'cost' && out.code === 'needs_cost_approval' && out.cost) setCostWin(out)
      else setProbe(out)
    }
    catch (e) { setErr(testFailure(e)) }
    finally { setBusy(false); setTesting(false) }
  }
  const save = async () => {
    if (isHermes && entry.adapter !== 'acp' && !hermesProfile) {
      setErr({ line: 'Enter a Hermes profile' })
      setAdvOpen(true)                                             // 그 칸은 접힌 Advanced 안에 있다 - 열고 포커스를 준다
      setTimeout(() => hermesRef.current?.focus(), 0)
      return
    }
    setBusy(true); setErr('')
    try {
      // 키 값이 있으면 먼저 그 런타임의 파일로 보낸다 — 실패하면 등록도 안 한다(반쪽 등록 방지)
      const keyName = entry.api?.api_key_env
      if (!isCli && keyName && keyValue) await api.saveCredential(runtimeOf(entry), keyName, keyValue)
      const saved = await api.saveModel(outgoing)
      setKeyValue('')
      setTouched(false)
      // 끝맺음(목록 새로 읽기 + Studio 닫기)이 끝날 때까지 busy 를 쥔다 - 그 사이 Create agent 를 또 누르지 못한다
      if (onSaved) await onSaved(saved)
    } catch (e) { setErr(studioError(e, { doing: 'create the agent' })) }
    finally { setBusy(false) }
  }

  // 모델 목록(S13) — 키 값이 있으면 먼저 서버 env 로 보내고(응답엔 안 온다), 프록시가 `GET {base_url}/models` 를 대신 부른다. 과금 0.
  // `quiet` 는 자동 호출(D115) — 실패해도 빨간 줄 대신 목록만 비워 두고 사용자는 이름을 직접 칠 수 있다.
  const loadModels = async ({ quiet = false, expectedPreset = null, targetBaseUrl = null } = {}) => {
    const asked = expectedPreset || presetRef.current
    if (presetRef.current !== asked) return
    const requestedBase = String(targetBaseUrl !== null ? targetBaseUrl : queryAddressRef.current || '').trim()
    if (requestedBase !== String(queryAddressRef.current || '').trim()) return
    const seq = ++loadSeq.current
    const isStale = () => isLoadResponseStale({
      askedPreset: asked,
      currentPreset: presetRef.current,
      startedSeq: seq,
      currentSeq: loadSeq.current,
      requestedBaseUrl: requestedBase,
      currentBaseUrl: queryAddressRef.current,
    })
    setLoadingModels(true); if (!quiet) { setErr(''); setProbe(null) }
    try {
      const currentEntry = entryRef.current
      const keyName = currentEntry.api?.api_key_env
      if (keyName && keyValue) {
        await api.saveCredential(runtimeOf(currentEntry), keyName, keyValue)
        if (isStale()) return
      }
      // base_url 은 로컬 프리셋·custom 만 보낸다 — 고정 호스트 프리셋은 서버가 프리셋 호스트로만 부른다(키가 그 호스트를 떠나지 않게)
      const pid = PROVIDER_ID[asked] || 'custom'
      const isLocalPreset = LOCAL_PRESETS.has(asked)
      const query = {}
      if (isLocalPreset || pid === 'custom') query.base_url = requestedBase
      if (isLocalPreset) query.role = 'agent'
      const out = await api.providerModels(pid, query)
      if (isStale()) return   // 그 사이 프리셋 · 서버 주소를 바꾸거나 다시 불렀다 — 옛 목록을 새 칸에 얹지 않는다
      const details = Array.isArray(out.model_details) ? out.model_details : []
      setModelDetails(details)
      setExcludedNonAgent(Array.isArray(out.excluded_non_agent) ? out.excluded_non_agent : [])
      if (!out.ok) throw new Error(out.error || 'no models returned')
      setModels(out.models)
      set((c) => applyModelSelection(
        c,
        c.api?.model && out.models.includes(c.api.model) ? c.api.model : out.models[0],
        out.models,
        details,
        { idTouched: idTouched.current },
      ), { auto: quiet })
    } catch (e) {
      if (isStale()) return
      if (!quiet) setErr(studioError(e, { doing: 'load the models' }))
    } finally {
      if (loadSeq.current === seq) setLoadingModels(false)
    }
  }
  // 자동 목록(D115): 키가 이미 서버에 있는 프리셋(또는 키가 필요 없는 로컬 프리셋)은 고르는 순간 목록을 받는다. 프리셋당 한 번.
  useEffect(() => {
    if (!isHttp || autoLoaded.current === preset) return
    const asked = preset
    const presetEntry = PRESETS[asked]?.entry
    const keyName = presetEntry?.api?.api_key_env
    const pid = PROVIDER_ID[asked]
    if (pid === 'custom' || (!keyName && !LOCAL_PRESETS.has(asked))) return
    autoLoaded.current = asked
    const seqAtStart = loadSeq.current
    const baseAtStart = presetEntry?.api?.base_url || ''
    let cancelled = false
    let pendingCredential = false
    const go = () => {
      if (!canTriggerAutoLoad({
        cancelled,
        askedPreset: asked,
        currentPreset: presetRef.current,
        startedSeq: seqAtStart,
        currentSeq: loadSeq.current,
      })) return
      loadModels({ quiet: true, expectedPreset: asked, targetBaseUrl: baseAtStart })
    }
    if (!keyName) {
      go()
      return () => { cancelled = true }
    }
    pendingCredential = true
    api.credential(runtimeOf(presetEntry), keyName)
      .then((st) => {
        pendingCredential = false
        if (st?.configured) go()
      })
      .catch(() => { pendingCredential = false })
    return () => {
      cancelled = true
      if (pendingCredential && autoLoaded.current === asked) autoLoaded.current = ''
    }
  }, [preset])  // eslint-disable-line
  const presets = Object.entries(PRESETS).filter(([k, v]) => (v.entry.interface === 'api') === isHttp)
  const acp = isCli && entry.adapter === 'acp'

  return (
    <div>
      {isHttp ? (
        <Row label="Provider">
          <ChoiceCards label="Provider" value={preset} onChange={pick} testIdPrefix="provider"
            className="grid grid-cols-2 sm:grid-cols-4 gap-1 -mx-2.5"
            options={presets.map(([k, v]) => ({ value: k, title: v.label, icon: providerMark ? providerMark(k) : null }))} />
        </Row>
      ) : presets.length > 1 && (
        <Row label="Start from">
          <div className="flex gap-1.5 flex-wrap">
            {presets.map(([k, v]) => (
              <button key={k} type="button" onClick={() => pick(k)} aria-pressed={preset === k}
                className="btn-secondary btn-sm">
                {v.label}
              </button>
            ))}
          </div>
        </Row>
      )}

      {isCli && (
        <>
          <Row label="Name">
            <input className="input" value={entry.name || ''} data-testid="agent-name" placeholder="Reviewer"
              onChange={(e) => setName(e.target.value)} />
          </Row>
          <Row label="Command" tip="The program to run; it must be on your PATH and runs directly, never through a shell.">
            <input className="input font-mono" value={entry.command || ''} data-testid={acp ? 'acp-command' : 'agent-command'}
              onChange={(e) => set((c) => { c.command = e.target.value.trim() })} />
          </Row>
          <Row label="How to send the prompt">
            <div className="flex items-center gap-2 flex-wrap" data-testid="prompt-mode">
              <SegTabs value={mode === 'custom' ? null : mode} onChange={choosePrompt} options={PROMPT_WAYS} />
              {mode === 'flag' && (
                <input className="input font-mono w-28" value={flagText ?? flagOf(entry)} data-testid="prompt-flag" aria-label="Flag"
                  onChange={(e) => typeFlag(e.target.value)} onBlur={() => setFlagText(null)} />
              )}
              {mode === 'custom' && <span className="text-xs text-dim" data-testid="prompt-custom" title="Set in Advanced › Arguments">Custom</span>}
            </div>
          </Row>
          {!acp && (
            <Row label="Output">
              <div data-testid="output-mode" className="inline-block">
                <SegTabs value={entry.cli?.output || 'text'} onChange={(v) => setCli({ output: v })} options={OUTPUT_WAYS} />
              </div>
            </Row>
          )}
        </>
      )}

      {!isCli && (
        <>
          <Row label="API key" tip="Stored on this computer and never shown again.">
            <input className="input font-mono" type="password" value={keyValue} data-testid="api-key-value" autoComplete="off" spellCheck={false}
              disabled={!entry.api?.api_key_env} placeholder={entry.api?.api_key_env ? '' : 'No key needed'}
              onChange={(e) => setKeyValue(e.target.value)}
              onBlur={() => { if (keyValue.trim() && entry.api?.base_url) loadModels({ quiet: true }) }}
              onKeyDown={(e) => { if (e.key === 'Enter' && keyValue.trim()) { e.preventDefault(); loadModels() } }} />
          </Row>
          {/* 받는 중인지는 Load models 단추와 픽커의 … 가 말한다 - 줄 머리에 상태 · 개수를 따로 싣지 않는다 */}
          <Row label="Model"
            tip={models ? 'Type to search the list, or enter any model name.' : 'Type a model name, or add a key to load the list.'}>
            <div className="flex gap-1.5 items-start">
              {/* 검색 픽커(D115) — 목록에서 고르든 직접 치든 같은 칸. 값은 그대로 api.model 이 된다 */}
              <ModelCombobox value={entry.api?.model || ''} options={models || []} loading={loadingModels} testId="api-model-select"
                onChange={(m) => set((c) => applyModelSelection(c, m.trim(), models || [], modelDetails, { idTouched: idTouched.current }))} />
              <button type="button" onClick={() => loadModels()} disabled={busy || loadingModels || !entry.api?.base_url} className="btn-secondary btn-sm whitespace-nowrap"
                data-testid="load-models" title="Asks the provider for its model list; no model is called.">
                {loadingModels ? '…' : models ? 'Reload' : 'Load models'}
              </button>
            </div>
            {/* 숨긴 비-에이전트 모델은 한 줄이고 역할 · 임베딩을 두는 자리는 ⓘ 다(title 과 달리 키보드로도 열린다) */}
            {excludedNonAgent.length > 0 && (
              <div className="text-xs text-dim mt-1" data-testid="excluded-non-agent-note">
                {excludedNonAgent.length} specialized {excludedNonAgent.length === 1 ? 'model' : 'models'} hidden{' '}
                <InfoTip label="Hidden models" text={`Non-agent: ${[...new Set(excludedNonAgent.map((m) => m.role))].join(', ')}. Embedding models work in Settings › Memory.`} />
              </div>
            )}
          </Row>
        </>
      )}

      <details className="mb-2.5" data-testid="form-advanced" open={advOpen} onToggle={(e) => setAdvOpen(e.currentTarget.open)}>
        <summary className="cursor-pointer select-none text-xs text-mut hover:text-ink" data-testid="form-advanced-toggle">Advanced</summary>
        <div className="mt-3">
          {isCli && isHermes && (
            <Row label="Hermes profile" tip={acp ? 'Sets --profile <name> and the display name Hermes · <profile>.'
              : 'Required, with no silent default. Sets --profile <name> and the display name Hermes · <profile>.'}>
              <input ref={hermesRef} className="input font-mono" value={hermesProfile} data-testid="hermes-profile"
                onChange={(e) => setHermesProfile(e.target.value)}
                placeholder="personal" />
            </Row>
          )}
          {isCli && !acp && (
            <>
              <Row label="Arguments" tip="One per line. {prompt} is replaced with the prompt.">
                <ArgsField rows={4} value={entry.cli?.args} data-testid="agent-args" onChange={setArgs} />
              </Row>
              <div className="grid grid-cols-2 gap-2">
                <Row label="Model flag" tip="{model} is replaced with the model name.">
                  <ArgsField rows={2} value={entry.cli?.model_args} data-testid="model-flag"
                    onChange={(a) => set((c) => { c.cli = { ...(c.cli || {}) }; a.length ? (c.cli.model_args = a) : delete c.cli.model_args })} />
                </Row>
                <Row label="Resume flag" tip="{session} is replaced with the session to resume.">
                  <ArgsField rows={2} value={entry.cli?.session_args} data-testid="resume-flag"
                    onChange={(a) => set((c) => { c.cli = { ...(c.cli || {}) }; a.length ? (c.cli.session_args = a) : delete c.cli.session_args; c.supports_session = a.length > 0 })} />
                </Row>
              </div>
              {entry.cli?.output === 'json' && (
                <Row label="Answer field">
                  <input className="input font-mono" value={entry.cli?.text_path || ''} data-testid="answer-field" placeholder="reply.text"
                    onChange={(e) => setCli({ text_path: e.target.value.trim() })} />
                </Row>
              )}
            </>
          )}
          {acp && (
            <>
              {/* 시동 인자 풀이는 툴팁이다(글은 그대로 - 화면 글 기준선의 한 항목이다). 세션이 무엇을 나르는지는 ACP 방식의 툴팁이 말한다.
                  `{prompt}` 가 없다는 것과 승인을 기다리는지가 에이전트마다 다르다는 것은 안전에 닿아 흐린 한 줄(acp-note)로 남긴다 */}
              <Row label="Startup arguments" tip="one per line · what starts the agent as an ACP server: acp, --acp, agent stdio …">
                <ArgsField rows={3} value={entry.acp?.args} data-testid="acp-args"
                  onChange={(a) => set((c) => { c.acp = { ...(c.acp || {}), args: a } })} />
              </Row>
              <div className="text-xs text-dim mb-2.5" data-testid="acp-note">
                Leave out {'{prompt}'}; the agent decides when to ask for approval
              </div>
            </>
          )}
          {isCli && (
            <Row label="Default model" tip={acp ? 'agent-default lets the agent choose. Otherwise a model id the agent offers.'
              : 'Used when no submodel is set. Fills {model}.'}>
              <input className="input font-mono" value={entry.cli_model || ''} data-testid="default-model"
                onChange={(e) => set((c) => {
                  const m = e.target.value.trim()
                  c.cli_model = m
                  c.submodels = m ? [m] : []   // 불변식: 기본 모델은 submodels 안에 있어야 한다
                })} />
            </Row>
          )}
          <Row label="Agent ID" tip={isHttp ? 'How teams refer to it. Suggested from the model until you type one.' : 'How teams refer to it. Letters, digits and dashes.'}>
            <input className="input font-mono" value={entry.id} data-testid="agent-id"
              onChange={(e) => { idTouched.current = e.target.value.trim().length > 0; set((c) => { c.id = e.target.value.trim() }) }}
              placeholder={isHttp ? 'local-llm' : 'hermes'} />
          </Row>
          {!isCli && (
            <>
              <Row label="Server address">
                <input className="input font-mono" value={entry.api?.base_url || ''} data-testid="api-base-url"
                  onChange={(e) => {
                    const nextUrl = e.target.value.trim()
                    loadSeq.current += 1
                    queryAddressRef.current = nextUrl
                    setLoadingModels(false)
                    set((c) => { c.api = { ...(c.api || {}), base_url: nextUrl } })
                  }} />
              </Row>
              <Row label="Key name" tip="Leave empty for a local endpoint with no key.">
                <input className="input font-mono" value={entry.api?.api_key_env || ''} data-testid="api-key-name" placeholder="MY_ENDPOINT_API_KEY"
                  onChange={(e) => set((c) => { c.api = { ...(c.api || {}), api_key_env: e.target.value.trim() || null } })} />
              </Row>
              {/* 단가(USD / 100만 토큰) - 비용 문(Nebula N1b-1)은 단가를 모르는 API 를 종량으로 보고 상한을 못 구해 보내지 않는다. 로컬 끝점은 0 · 0 이 공짜의 표지다 */}
              <Row label="Price per 1M tokens (USD)" tip="Input and output. Both 0 marks a free local endpoint. Left empty, Nabla cannot cap the cost and will not send.">
                <div className="grid grid-cols-2 gap-2">
                  <input className="input tabular-nums" type="number" min="0" step="any" placeholder="input" aria-label="Input price per 1M tokens" data-testid="price-in"
                    value={price.input} onChange={(e) => { setPrice((p) => ({ ...p, input: e.target.value })); setProbe(null); setTouched(true) }} />
                  <input className="input tabular-nums" type="number" min="0" step="any" placeholder="output" aria-label="Output price per 1M tokens" data-testid="price-out"
                    value={price.output} onChange={(e) => { setPrice((p) => ({ ...p, output: e.target.value })); setProbe(null); setTouched(true) }} />
                </div>
              </Row>
            </>
          )}
          <Row label="Notes">
            <input className="input" value={entry.notes || ''} data-testid="agent-notes"
              onChange={(e) => set((c) => { c.notes = e.target.value })} />
          </Row>
        </div>
      </details>

      {probe && (
        <div className="mt-2 text-xs">
          <div role={probe.ok || probe.measurement ? 'status' : 'alert'} data-testid="probe-result"
            className={`font-medium ${probe.ok ? 'text-ok' : probe.measurement ? 'text-ink' : 'text-err'}`}>
            {probeLine(probe)}
          </div>
          {probe.cost?.spent_usd_milli != null && <div className="text-mut mt-1">Spent {usdMilli(probe.cost.spent_usd_milli)}</div>}
          <details className="mt-1" data-testid="probe-details">
            <summary className="cursor-pointer text-mut">Details</summary>
            <div className="mt-1">
              <div className={`font-medium ${probe.ok ? 'text-ok' : probe.measurement ? 'text-ink' : 'text-err'}`}>{probeHeading(probe)}</div>
              {probe.command && (
                <div className="text-dim font-mono mt-1 break-all">Ran: {probe.command}</div>
              )}
              <div className="text-mut mt-1 whitespace-pre-wrap break-all">
                {probe.ok ? probe.text : probe.error}
              </div>
              {/* 비용 문이 막은 시험은 고치는 길을 같이 말한다(문장이 이미 싣고 있으면 되풀이하지 않는다) */}
              {!probe.ok && probe.fix && !String(probe.error || '').includes(probe.fix) && (
                <div className="text-mut mt-1 whitespace-pre-wrap break-words" data-testid="probe-fix">{probe.fix}</div>
              )}
            </div>
          </details>
          <ProbeMeasurement measurement={probe.measurement} problem={cap.problem} />
          {cap.can && <button type="button" className="btn-secondary btn-sm mt-2" data-testid="probe-save" disabled={cap.busy} onClick={cap.save}>
            {cap.busy ? 'Saving…' : 'Save result'}</button>}
        </div>
      )}
      {costWin && <ProbeCostWindow entry={outgoing} first={costWin} onClose={(res) => { setCostWin(null); if (res) setProbe(res) }} />}
      <StudioError error={err} className="mt-2" />

      <div className="pt-3 mt-2 border-t border-line flex items-center gap-2">
        <button type="button" onClick={runProbe} disabled={busy || !entry.id} className="btn-secondary" data-testid="agent-test"
          title={isHermes
            ? 'Checks the Hermes install and profile without a paid model call'
            : 'Sends one short message to check it works before you save'}>
          {testing ? 'Testing…' : 'Test'}
        </button>
        <div className="flex-1" />
        <button type="button" onClick={save} disabled={busy || !entry.id || (isCli && !entry.command)} className="btn-primary" data-testid="agent-create">Create agent</button>
      </div>
    </div>
  )
}

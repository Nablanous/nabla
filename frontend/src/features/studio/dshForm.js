// Studio › Agents 의 DeepSeek harness 폼이 읽는 셈(D769) - 순수 모듈이다(tests/surface/test_studio_agent_form.py). 문은 backend/harness.py 다. 고를 것(프리셋 · 모델 · 플러그인 · 권한)은
// 이 PC 의 dsh 가 말한 것(`options` - `api.harnessCatalog()`)뿐이라 여기 적지 않는다. 플러그인은 기본값과 다르게 둔 것만 싣는다 - 모두 적으면 dsh 의 판이 올라도 옛 값이 굳는다.
import { humanizeId, spokenName } from '../../lib/format.js'
import { commonProblems, inToolOrder, onlyProblems, toolFace } from './agentForm.js'

const KEY_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/
const PERMISSIONS = new Map([['read-only', 'Read-only'], ['workspace-write', 'Edit files'], ['danger-full-access', 'Full access']])

/** 그 제공자의 키가 드는 환경 변수의 이름 - 키가 필요 없는 제공자면 빈 글 */
export const keyNameFor = (options, provider) => options.model_presets.find((one) => one.provider === provider)?.api_key_env || options.provider_keys?.[provider] || ''

/** 저장된 설정(새 에이전트면 없다) → 폼의 값. `keyName` 은 사람이 정한 이름이고(null 이면 제공자를 따른다) `key` 는 이번 저장에만 실리는 값이다 */
export function dshSettings(saved, options) {
  const [first] = options.model_presets
  const { api_key_env: named, ...rest } = saved || {}
  const now = { preset: '', provider: first?.provider || '', model: first?.model || '', permission: 'workspace-write', plugins: {}, mcp: [], ...rest, key: '' }
  return { ...now, keyName: named == null || named === keyNameFor(options, now.provider) ? null : named }
}
export const keyNameOf = (settings, options) => settings.keyName ?? keyNameFor(options, settings.provider.trim())

/** 폼의 값 → 서버가 받는 칸들 */
export function dshBody(settings, options) {
  const { key, keyName: _, ...rest } = settings
  const name = keyNameOf(settings, options)
  return { ...rest, provider: rest.provider.trim(), model: rest.model.trim(), ...(name ? { api_key: { name, value: key } } : {}) }
}

export const permissionChoices = (options) => options.permissions.map((value) => ({ value, label: PERMISSIONS.get(value) || humanizeId(value) }))
const cannotStart = (preset) => Boolean(preset.broken) || preset.headless?.status === 'fails'
/** 시작점 - 이 PC 에서 뜨지 않는 프리셋은 이름만 보이고 고를 수 없다 */
export const presetChoices = (options) => [{ value: '', label: 'Default' },
  ...options.presets.map((one) => ({ value: one.id, label: one.name || humanizeId(one.id), disabled: cannotStart(one), title: one.description || undefined }))]

/** 플러그인의 스위치 - 이 PC 의 운영체제가 정하는 것(`conditional`)은 끄는 것만 뜻이 있다 */
function pluginSwitch(plugin, settings) {
  const normal = plugin.conditional || !plugin.disabled
  const { [plugin.id]: own, ...others } = settings.plugins
  return { key: plugin.id, title: plugin.name || plugin.id, on: own ?? normal, turn: (on) => ({ plugins: on === normal ? others : { ...others, [plugin.id]: on } }) }
}

/** 도구는 다른 하네스와 같은 이름 · 그림 · 차례로 Tools 에 서고, 나머지 플러그인은 묶음째 접혀 이름만 선다 `[{ key, title, hint, rows }]` */
export function pluginGroups(settings, options) {
  const rowsOf = (group, face) => options.plugins.filter((plugin) => plugin.group === group).map((plugin) => ({ ...pluginSwitch(plugin, settings), ...face(plugin.id) }))
  const rest = options.groups.filter(({ key }) => key !== 'tools').map(({ key, hint }) => ({ key, title: humanizeId(key), hint, rows: rowsOf(key, (id) => ({ name: spokenName(id) })) }))
  return { tools: inToolOrder(rowsOf('tools', (id) => toolFace(id.replace(/^tool-/, '')))), groups: rest.filter((group) => group.rows.length) }
}

export function dshProblems(draft, taken = [], options) {
  const s = draft.settings
  const name = keyNameOf(s, options)
  return onlyProblems({
    ...commonProblems(draft, taken),
    ...(!s.model.trim() && { model: 'Choose a model' }),
    ...(!s.provider.trim() && { provider: 'Name the provider' }),
    keyName: name && !KEY_NAME.test(name) ? 'Letters, digits and _ only' : '',
  })
}

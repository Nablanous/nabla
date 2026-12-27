// Studio › Create agent › Provider endpoint — 하네스(지금은 Claude Code)를 다른 벤더의 API 끝점에 향하게 하는 등록.
//
// 코드 없이 끝점 하나와 그 모델들을 등록한다. **이 폼은 키 값을 받지 않는다** — 저장하는 것은 주소와 키 변수의 *이름*뿐이고, 값은 사용자가 자기 `.env` 에
// 쓴다. 이름 칸에 값처럼 보이는 글자를 넣으면 서버에 가기 전에 여기서 막는다(`endpointForm.keyNameProblem`). 등록한 끝점은 종량이다(루프백 주소에 키 이름이
// 없을 때만 로컬) — 추천 · 풀 배정이 기본으로 거르고(허용하기 전까지), 단가를 안 적은 모델의 비용은 Unknown 으로 남는다.
import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../../api.js'
import IconButton from '../../components/IconButton.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import StateWord from '../../components/StateWord.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { IconPlus, IconX } from '../../components/icons.jsx'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { emptyForm, emptyModel, formProblems, formTouched, isLoopback, keyNameProblem, suggestId, toRequest } from './endpointForm.js'
import Notice from '../../components/Notice.jsx'

// 칸 이름은 한 낱말이고 설명은 ⓘ 툴팁이다(D579) - 칸 옆에 늘어지던 `· 힌트` 꼬리와 폼 머리의 세 줄 설명을 걷었다
const Row = ({ label, tip, children }) => (
  <div className="mb-3">
    <div className="text-xs text-mut mb-1">{label}{tip ? <> <InfoTip label={label} text={tip} /></> : null}</div>
    {children}
  </div>
)

// 등록해도 Studio 가 에이전트 상세로 넘어가지 않는다 - 키가 아직 없을 때 결과 카드가 하는 "키를 `.env` 에 두라" 는 안내가 사라지면 안 된다. 상세는 `Open agent` 로 연다.
// `onChanged` 는 목록이 바뀐 뒤(등록 · 삭제) 레지스트리를 다시 읽게 하고, `onOpen(agentId)` 가 그 에이전트의 상세를 연다.
// `onDirtyChange(bool)` 는 칸에 적은 것이 있는지를 알린다 - Studio 가 떠나기 전에 묻는다(CreateAgent). 창 닫기 · 업데이트 설치 앞은 같은 판정의 떠남 보호(D492)가 묻는다.
export default function EndpointPanel({ onChanged = null, onOpen = null, onDirtyChange = null }) {
  const [view, setView] = useState(null)          // GET /api/registry/model-catalog
  const [loadErr, setLoadErr] = useState(null)
  const [form, setForm] = useState(() => emptyForm())
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [done, setDone] = useState(null)          // {id, name, agent}
  const [askDelete, setAskDelete] = useState(null)

  const load = useCallback(async () => {
    try {
      const v = await api.modelCatalog()
      setView(v); setLoadErr(null)
      setForm((f) => (f.harness ? f : { ...f, harness: (v.harnesses.find((h) => h.custom_endpoints) || {}).id || '' }))
    } catch (e) { setLoadErr(studioError(e, { doing: 'load the endpoints' })) }
  }, [])
  useEffect(() => { load() }, [load])

  const harnesses = useMemo(() => (view?.harnesses || []).filter((h) => h.custom_endpoints), [view])
  const harness = harnesses.find((h) => h.id === form.harness) || null
  // 이 하네스를 가리키는 비-네이티브 끝점: 내장(예: DeepSeek) + 사용자가 등록한 것
  const endpoints = useMemo(() => {
    if (!view || !harness) return []
    const used = new Set(Object.values(harness.rows))
    return view.endpoints.filter((e) => used.has(e.id) && e.protocol !== 'native')
  }, [view, harness])
  // 바꿀 수 없는 id 는 내장 끝점뿐이다 - 내 끝점의 id 로 다시 등록하면 서버가 교체한다(단가를 고치려고 지우고 다시 만들 일이 없다)
  const takenIds = useMemo(() => (view?.endpoints || []).filter((e) => e.origin !== 'user').map((e) => e.id), [view])
  const ownIds = useMemo(() => (view?.endpoints || []).filter((e) => e.origin === 'user').map((e) => e.id), [view])
  const modelCount = (id) => (view?.combos || []).filter((c) => c.endpoint === id && c.harness === form.harness).length

  const set = (patch) => { setForm((f) => ({ ...f, ...patch })); setErr(null); setDone(null) }
  const setModel = (i, patch) => set({ models: form.models.map((m, j) => (j === i ? { ...m, ...patch } : m)) })
  const rules = view?.key_name_rules || null                 // 서버가 주는 키 변수 이름 규칙 · 알려진 제공자의 키가 갈 수 있는 호스트(값은 없다)
  const keyHosts = view?.key_hosts || null
  const problems = formProblems(form, { takenIds, rules, keyHosts })
  const keyIssue = keyNameProblem(form.api_key_env, rules)
  const replacing = form.id && ownIds.includes(form.id)
  const remote = form.base_url.trim() !== '' && !isLoopback(form.base_url)
  const touched = formTouched(form)
  useEffect(() => { onDirtyChange?.(touched) }, [touched])  // eslint-disable-line react-hooks/exhaustive-deps
  // Save 는 없다 - 반쯤 채운 끝점을 사람 대신 등록하지 않는다(ExternalAgentForm 과 같다)
  useDirtyGuard({ label: 'Studio · New provider endpoint', dirty: touched })

  const submit = async () => {
    if (problems.length) { setErr({ line: problems[0] }); return }
    setBusy(true); setErr(null)
    try {
      const out = await api.registerEndpoint(toRequest(form))
      setForm(emptyForm(form.harness))
      await load()                                  // 키가 이미 있는지는 다시 읽은 목록이 안다
      setDone({ id: out.endpoint.id, name: form.label.trim() || out.row, agent: out.agent })
      onChanged && onChanged()
    } catch (e) { setErr(studioError(e, { doing: 'add the endpoint' })) }
    finally { setBusy(false) }
  }

  const remove = async (id) => {
    setBusy(true); setErr(null)
    try { await api.deleteEndpoint(id); setAskDelete(null); await load(); onChanged && onChanged() }
    catch (e) { setErr(studioError(e, { doing: 'remove the endpoint' })) }
    finally { setBusy(false) }
  }

  if (loadErr) return <StudioError error={loadErr} onRetry={load} />
  if (!view) return <div className="text-xs text-dim">Loading the model catalog…</div>
  if (!harnesses.length) return <div className="text-xs text-dim">No harness takes a custom endpoint on this version.</div>
  const keyless = done && view.endpoints.find((e) => e.id === done.id && e.key_set === false)
  return (
    <div data-testid="endpoint-panel">
      {/* 줄에는 이름 · 주소와 손볼 것(키가 없음)만 서고, 누가 만들었는지 · 모델 수 · 값 매김은 줄의 툴팁이 말한다(D769) */}
      <div className="mb-6" data-testid="endpoint-list">
        {endpoints.length === 0 && <div className="text-xs text-dim py-2">No endpoints yet</div>}
        {endpoints.map((e) => (
          <div key={e.id} className="flex min-h-11 items-center gap-3 py-1.5" data-testid={`endpoint-row-${e.id}`}
            title={[e.origin === 'user' ? 'Yours' : 'Built in', `${modelCount(e.id)} model${modelCount(e.id) === 1 ? '' : 's'}`, e.metered ? 'Pay per token' : 'Local'].join(' · ')}>
            <div className="min-w-0 flex-1">
              <div className="text-sm text-ink">{e.label}</div>
              <div className="text-xs text-dim font-mono break-all">{e.base_url}</div>
            </div>
            {e.api_key_env && !e.key_set && (
              <StateWord data-testid={`endpoint-key-${e.id}`} title="Add it to your .env, then restart Nabla">{e.api_key_env} is not set</StateWord>
            )}
            {e.origin === 'user' && (
              askDelete === e.id
                ? <span className="flex gap-1.5 items-center">
                    <button onClick={() => remove(e.id)} disabled={busy} className="btn-danger btn-sm" data-testid={`endpoint-delete-yes-${e.id}`}>Delete</button>
                    <button onClick={() => setAskDelete(null)} className="btn-secondary btn-sm">Keep</button>
                  </span>
                : <button onClick={() => setAskDelete(e.id)} className="btn-secondary btn-sm" data-testid={`endpoint-delete-${e.id}`}>Remove</button>
            )}
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between gap-2 mb-2 flex-wrap">
        <h3 className="text-sm font-medium text-ink">Add an endpoint</h3>
        <div className="flex items-center gap-1 flex-wrap" data-testid="ep-local-presets">
          <span className="text-xs text-dim">Local presets</span>
          {[
            { id: 'ollama-local', label: 'Ollama', base_url: 'http://127.0.0.1:11434' },
            { id: 'lmstudio-local', label: 'LM Studio', base_url: 'http://127.0.0.1:1234' },
            // Nabla Labs 는 여기 없다 - Labs 모델은 Agent Hub › Local models 의 판정을 지나 들어온다(D720)
          ].map((preset) => (
            <button key={preset.id} type="button" className="btn-secondary btn-sm"
              data-testid={`ep-preset-${preset.id}`}
              onClick={() => set({
                label: preset.label,
                id: preset.id,
                idTouched: false,
                base_url: preset.base_url,
                api_key_env: '',
                models: form.models.map((m, idx) => (idx === 0 ? { ...m, input: m.input || '0', output: m.output || '0' } : m)),
              })}>
              {preset.label}
            </button>
          ))}
        </div>
      </div>
      <Row label="Harness">
        <select className="input" value={form.harness} data-testid="ep-harness" aria-label="Harness" onChange={(e) => set({ harness: e.target.value })}>
          {harnesses.map((h) => <option key={h.id} value={h.id}>{h.label}</option>)}
        </select>
      </Row>
      <div className="grid grid-cols-2 gap-2">
        <Row label="Name">
          <input className="input" value={form.label} data-testid="ep-label" placeholder="My gateway" aria-label="Endpoint name"
            onChange={(e) => { const label = e.target.value; set({ label, ...(form.idTouched ? {} : { id: suggestId(label) }) }) }} />
        </Row>
        <Row label="ID">
          <input className="input font-mono" value={form.id} data-testid="ep-id" placeholder="my-gateway" aria-label="Endpoint id"
            onChange={(e) => set({ id: e.target.value.trim().toLowerCase(), idTouched: true })} />
        </Row>
      </div>
      {/* 설명은 Anthropic 호환 주소의 예 하나다 - 그 밖의 판에서 `The provider's address.` 는 라벨과 같은 말이라 걷었다(D750) */}
      <Row label="Base URL" tip={harness?.protocols?.includes('anthropic') ? 'An Anthropic-compatible address, for example https://api.deepseek.com/anthropic.' : ''}>
        <input className="input font-mono" value={form.base_url} data-testid="ep-base-url" placeholder="https://" aria-label="Base URL"
          onChange={(e) => set({ base_url: e.target.value })} />
      </Row>
      <Row label="API key variable" tip="The name of the variable that holds your key, never the key itself. Leave it empty for an address on this computer.">
        <input className="input font-mono" value={form.api_key_env} data-testid="ep-key-name" placeholder="MY_GATEWAY_KEY" autoComplete="off" spellCheck={false}
          aria-label="API key variable name"
          onChange={(e) => set({ api_key_env: e.target.value.trim() })} />
        {keyIssue && <div role="alert" className="text-xs text-err mt-1" data-testid="ep-key-warning">{keyIssue}</div>}
        {!keyIssue && form.api_key_env.trim() && (
          <div className="text-xs text-dim mt-1">Add <span className="font-mono">{form.api_key_env.trim()}=…</span> to your <span className="font-mono">.env</span>, then restart Nabla.</div>
        )}
      </Row>

      <Row label="Models" tip="Prices are USD per 1M tokens. Leave a price empty if you don't know it; the cost then shows as Unknown.">
        {form.models.map((m, i) => (
          <div key={i} className="grid grid-cols-[1.6fr_1fr_0.7fr_0.7fr_0.7fr_auto] gap-1.5 mb-1.5 items-center">
            <input className="input font-mono" value={m.model} placeholder="model id" aria-label={`Model ${i + 1} id`} data-testid={`ep-model-${i}`}
              onChange={(e) => setModel(i, { model: e.target.value.trim() })} />
            <input className="input" value={m.context} placeholder="context" aria-label={`Model ${i + 1} context tokens`} inputMode="numeric" data-testid={`ep-context-${i}`}
              onChange={(e) => setModel(i, { context: e.target.value })} />
            <input className="input" value={m.input} placeholder="in $" aria-label={`Model ${i + 1} input price`} inputMode="decimal" data-testid={`ep-in-${i}`}
              onChange={(e) => setModel(i, { input: e.target.value })} />
            <input className="input" value={m.cached_input} placeholder="cached $" aria-label={`Model ${i + 1} cached input price`} inputMode="decimal" data-testid={`ep-cached-${i}`}
              onChange={(e) => setModel(i, { cached_input: e.target.value })} />
            <input className="input" value={m.output} placeholder="out $" aria-label={`Model ${i + 1} output price`} inputMode="decimal" data-testid={`ep-out-${i}`}
              onChange={(e) => setModel(i, { output: e.target.value })} />
            <IconButton label={`Remove model ${i + 1}`} icon={IconX} disabled={form.models.length === 1}
              onClick={() => set({ models: form.models.filter((_, j) => j !== i) })} />
          </div>
        ))}
        <button type="button" className="btn-secondary btn-sm -ml-2" data-testid="ep-add-model" onClick={() => set({ models: [...form.models, emptyModel()] })}><IconPlus size={14} />Add model</button>
      </Row>

      {replacing && (
        <div className="text-xs text-dim mb-2" data-testid="ep-replace-note">
          This id is one of your endpoints: registering again replaces its address, key name and models (the agent it created is kept).
        </div>
      )}
      {remote && (
        <div className="text-xs text-dim mb-2" data-testid="ep-metered-note">
          Off this computer (LAN and Tailnet too): pay-per-token, picked only if you allow metered seats.
        </div>
      )}
      <StudioError error={err} className="mb-2" testId="ep-error" />
      {done && (
        <Notice tone="ok" className="mb-2" testId="ep-result" title={`Added ${done.name}`}
          action={done.agent && onOpen && { label: 'Open agent', onClick: () => onOpen(done.agent), testId: 'ep-open-agent' }}>
            {keyless && <>Add <span className="font-mono">{keyless.api_key_env}=…</span> to your <span className="font-mono">.env</span>, then restart Nabla.</>}
        </Notice>
      )}
      <div className="pt-3 mt-2 border-t border-line flex items-center gap-2">
        <div className="text-xs text-dim flex-1" data-testid="ep-problems">{problems.length && form.id ? problems[0] : ''}</div>
        <button onClick={submit} disabled={busy || problems.length > 0} className="btn-primary" data-testid="ep-submit">Register endpoint</button>
      </div>
    </div>
  )
}

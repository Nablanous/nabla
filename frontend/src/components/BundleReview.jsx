// 가져오기의 신뢰 검토 — 번들(.nabla.zip, 2차 감사 V2-S-5)의 화면 몫.
//
// 서버는 확인 없이 가져온 번들의 실행 선언을 **꺼진 채** 들인다 — 새 모델은 `available: false`(검토 전 사유)로, 노드의 권한 상향
// 다이얼(full 권한·개인 하네스·pty·raw)은 뺀 채로. 예전엔 가져온 뒤 모델 목록을 한 번 읽기만 해도 번들이 적은 `auth_probe`
// 명령이 이 기계에서 돌았다. 그래서 화면은 세 자리에서 사람이 **읽고 고르게** 한다:
//   · 겉은 창의 규칙이다(D701) - 폭 lg(720px), 위험은 설정 묶음의 줄, 명령은 고정폭 글, 아래 단추 줄은 보조 → 주(`btn-lg`).
//   · BundleRiskDialog  — 가져오기 전(dry_run 의 `risks`). 선택지: 그대로 믿고 들이기 / 꺼진 채 들이기(기본) / 중단.
//   · ImportResultDialog — 가져온 뒤. 꺼진 모델·빠진 다이얼·경고를 콘솔이 아니라 화면에(옛 판은 console.warn 이었다).
//   · ModelReviewDialog — 꺼진 모델을 켜는 길. 명령·인자·URL 을 보여 주고 Enable 이 그대로 다시 저장한다(`save_model` 이 표지를
//     걷는다 — 검토하고 저장한 것이 곧 승인이다). 가져온 뒤의 결과 창과, 그 모델을 쓰는 노드의 인스펙터·에이전트 화면이 연다.
// 자동 등록이 하네스 카탈로그에서 들인 새 모델도 같은 규칙으로 꺼진 채이고(서버의 `needs_review`), 켜는 길은 같은 ModelReviewDialog 다. 사람이 창에서 하나씩
// 들이던 길의 두 창(AgentRiskDialog · AgentImportResultDialog)은 그 창과 함께 걷었다(D699).
import { useMemo, useState } from 'react'
import { api } from '../api.js'
import Modal, { ModalActions, ModalHeader } from './Modal.jsx'
import { refreshRegistry, useLiveRegistry } from '../lib/liveData.js'
import { isReviewDisabled, modelEntryForSave } from '../lib/models.js'
import { displayName, humanizeId, nameFromId } from '../lib/format.js'
import { studioError } from '../lib/studioError.js'
import StudioError from './studio/StudioError.jsx'
import { Button } from './ui/index.js'
import RepositoryMcpDeclaration from './RepositoryMcpDeclaration.jsx'

// 노드 다이얼 → 사람이 읽는 말(backend/bundle.py 의 _dial_label 과 같은 말)
const DIAL_LABEL = { permission: 'full permission', harness_mode: 'the personal harness (inherit)',
  transport: 'an interactive terminal (pty)', raw: 'raw passthrough', network: 'web access (network)' }
export const dialText = (dials) => Object.keys(dials || {}).map((k) => DIAL_LABEL[k] || k).join(', ')

// 선언 값 한 칸을 한 줄 글자로 — 인자 목록은 공백으로 잇고(공백 든 인자는 따옴표), 객체는 JSON
function fmt(v) {
  if (Array.isArray(v) && v.every((x) => typeof x === 'string')) return v.map((x) => (/\s/.test(x) ? JSON.stringify(x) : x)).join(' ')
  if (v && typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

// ACP 의 인자(D135) — 묶음(배열 안의 배열)은 값이 없으면 통째로 빠지는 선택 인자라 대괄호로 보인다
const quoted = (x) => (/\s/.test(x) ? JSON.stringify(x) : x)
const fmtAcpArgs = (args) => (Array.isArray(args) ? args : [])
  .map((a) => (Array.isArray(a) ? `[${a.map((x) => quoted(String(x))).join(' ')}]` : quoted(String(a)))).join(' ')

// 모델 선언에서 이 기계에서 무엇이 도는가 — 명령·인자·URL 을 먼저, 나머지 칸은 원문 이름 그대로
export function declarationRows(m) {
  const rows = []
  if (m.adapter) rows.push(['Adapter', m.adapter])
  if (m.command) rows.push(['Command', m.command])
  const cli = m.cli && typeof m.cli === 'object' ? m.cli : null
  if (cli?.args) rows.push(['Arguments', fmt(cli.args)])
  for (const [k, v] of Object.entries(cli || {})) if (k !== 'args') rows.push([`cli.${k}`, fmt(v)])
  const acp = m.acp && typeof m.acp === 'object' ? m.acp : null
  if (acp?.args) rows.push(['Arguments', fmtAcpArgs(acp.args)])
  for (const [k, v] of Object.entries(acp || {})) if (k !== 'args') rows.push([`acp.${k}`, fmt(v)])
  const apiDecl = m.api && typeof m.api === 'object' ? m.api : null
  if (apiDecl?.base_url) rows.push(['URL', apiDecl.base_url])
  for (const [k, v] of Object.entries(apiDecl || {})) if (k !== 'base_url') rows.push([`api.${k}`, fmt(v)])
  if (m.auth_probe) rows.push(['Login check — runs without a team', fmt(m.auth_probe)])
  if (m.models_command) rows.push(['Model list command — runs without a team', fmt(m.models_command)])
  return rows
}

export function DeclarationTable({ model, className = '' }) {
  const rows = declarationRows(model)
  if (!rows.length) return <div className={`text-xs text-mut ${className}`}>No command or address is declared.</div>
  return (
    <dl className={`grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs ${className}`} data-testid="model-declaration">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-mut whitespace-nowrap">{k}</dt>
          <dd className="min-w-0"><code className="font-mono text-ink break-all">{v}</code></dd>
        </div>
      ))}
    </dl>
  )
}

// 모델의 정확한 id 는 펼쳐야 보인다
function ModelId({ id, label, className = 'text-ink' }) {
  return (
    <details className={`min-w-0 ${className}`}>
      <summary className="cursor-pointer select-none">{label}</summary>
      <code className="font-mono text-xs text-mut break-all">{id}</code>
    </details>
  )
}

// ── 가져오기 전 검토 창의 뼈대 — 들이려는 실행 선언을 보이고 셋 중 하나를 고른다. onDone('trust' | 'off' | null) ──
// `z` 는 다른 창 위에 뜨는 자리(Add agent 패널 위의 로스터 검토)만 준다. body 에 그린다 - Agent Hub 홈의 가져오기는 숨은 팀 화면이 연다.
function ReviewDialog({ label, testId, title, closeLabel, intro, models, modelsTitle, modelsTestId, children = null,
  offNote, trustLabel, offLabel, onDone, z = 'z-modal' }) {
  return (
    <Modal onClose={() => onDone(null)} label={label} testId={testId} z={z} portal
      closeOnBackdrop={false} size="lg" className="max-w-[94vw] max-h-[88vh] flex flex-col overflow-hidden">
      <ModalHeader flush title={title} onClose={() => onDone(null)} closeLabel={closeLabel} />
      <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4 text-sm">
        <p className="text-mut leading-relaxed">{intro}</p>
        {models.length > 0 && (
          <section data-testid={modelsTestId}>
            <h3 className="font-medium text-ink mb-2">{modelsTitle}</h3>
            <div className="settings-group">
              {models.map((m) => (
                <div key={m.id} className="px-4 py-3 space-y-1.5">
                  <ModelId id={m.id} label={nameFromId(m.id, models.map((x) => x.id))} />
                  <DeclarationTable model={m} />
                </div>
              ))}
            </div>
          </section>
        )}
        {children}
        <p className="text-mut leading-relaxed">{offNote}</p>
      </div>
      <ModalActions className="mt-0 px-5 pb-4 pt-3">
        <button type="button" onClick={() => onDone(null)} className="btn-secondary">Cancel</button>
        <button type="button" onClick={() => onDone('trust')} className={offLabel ? 'btn-danger' : 'btn-danger btn-lg'}>{trustLabel}</button>
        {/* 기본 선택 — 열리면 포커스가 여기로 온다(autoFocus) */}
        {offLabel && <button type="button" onClick={() => onDone('off')} className="btn-primary btn-lg" autoFocus>{offLabel}</button>}
      </ModalActions>
    </Modal>
  )
}

// ── 번들 가져오기 전 ──
const formatAgentDefaults = (d = {}) => {
  const items = [...(d.skills || []), ...(d.evals || []), ...(d.repository_bundles || [])]
  return items.map((x) => humanizeId(x.replace(/\.(md|json)$/, ''))).join(', ') || 'None'
}

export function BundleRiskDialog({ probe, onDone }) {
  const models = probe?.risks?.models || []
  const nodes = probe?.risks?.nodes || []
  const agents = probe?.risks?.agents || []
  const [replaceAgentDefaults, setReplaceAgentDefaults] = useState(false)
  const canReplace = agents.every(agent => agent.can_replace !== false)
  const name = displayName(probe?.meta?.name) || 'this bundle'
  return (
    <ReviewDialog label="Review this bundle before importing" testId="bundle-review"
      title={`Review '${name}' before importing`} closeLabel="Cancel import"
      intro={'This bundle declares commands and settings that would run on this machine. Imported as-is, any team that uses '
        + 'them runs these commands with your accounts.'}
      models={models} modelsTitle={`New models (${models.length})`} modelsTestId="bundle-risk-models"
      offNote={agents.length
        ? <>Your Agent defaults stay unless you replace them.</>
        : <><b className="text-ink">Import with these turned off</b> keeps new models off until reviewed and resets node permissions.</>}
      trustLabel={agents.length && !models.length && !nodes.length && !probe?.risks?.repository_bundles?.length
        ? (replaceAgentDefaults ? 'Import and replace Agent defaults' : 'Import and keep local defaults') : 'Trust and import as-is'}
      offLabel={probe?.risks?.repository_bundles?.length || replaceAgentDefaults ? null : 'Import with these turned off'}
      onDone={choice => onDone(choice, !!choice && replaceAgentDefaults)}>
      {!!probe?.risks?.repository_bundles?.length && (
        <section>
          <h3 className="font-medium text-ink mb-2">Repository Bundle MCP</h3>
          <div className="settings-group">
            {probe.risks.repository_bundles.map((b) => (
              <div key={b.name} className="px-4 py-3 text-xs space-y-1">
                <div className="font-medium text-ink">{b.manifest?.displayName || b.name}</div>
                <RepositoryMcpDeclaration servers={b.manifest?.mcpServers} />
              </div>
            ))}
          </div>
        </section>
      )}
      {!!agents.length && (
        <section>
          <h3 className="font-medium text-ink mb-2">Incoming Agent Repository defaults</h3>
          <label className="flex gap-2 items-start mb-2"><input type="checkbox" checked={replaceAgentDefaults} disabled={!canReplace}
            onChange={event => setReplaceAgentDefaults(event.target.checked)} />Replace local Agent Repository defaults with incoming</label>
          {!canReplace && <p className="text-mut mb-2">Built-in Agent defaults cannot be replaced. Import keeps local defaults.</p>}
          <div className="settings-group">
            {agents.map((agent) => (
              <div key={agent.id} className="px-4 py-3 text-xs space-y-1">
                <div className="text-ink">{humanizeId(agent.id)}</div>
                <div className="text-mut">Current: <span className="text-ink">{formatAgentDefaults(agent.current)}</span></div>
                <div className="text-mut">Incoming: <span className="text-ink">{formatAgentDefaults(agent.incoming)}</span></div>
              </div>
            ))}
          </div>
        </section>
      )}
      {nodes.length > 0 && (
        <section data-testid="bundle-risk-nodes">
          <h3 className="font-medium text-ink mb-2">Nodes that raise their own permissions</h3>
          <ul className="settings-group">
            {nodes.map((n) => (
              <li key={`${n.structure}/${n.node}`} className="px-4 py-2.5 text-mut">
                <span className="text-ink">{nameFromId(n.structure, nodes.map((x) => x.structure))} › {humanizeId(n.node)}</span> — {dialText(n.dials)}
              </li>
            ))}
          </ul>
        </section>
      )}
    </ReviewDialog>
  )
}

// ── 꺼진 모델 하나를 검토하고 켠다 ──
export function ModelReviewDialog({ model, onClose, onEnabled = null }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const name = nameFromId(model.id)
  const enable = async () => {
    setBusy(true); setErr(null)
    try {
      const saved = await api.saveModel(modelEntryForSave(model))
      // 저장이 곧 켜기다 — 창은 바로 닫고 목록은 뒤에서 다시 읽는다. 목록 읽기는 모델마다 가용성을 재서 수 초가 걸릴 수 있다
      // (그동안 창이 "Enabling…" 에 멈춰 있으면 저장이 안 된 것처럼 보인다). 부르는 쪽은 onEnabled 로 곧바로 표시를 바꾼다.
      refreshRegistry(true).catch(() => {})
      onEnabled && onEnabled(saved || model)
      onClose()
    } catch (e) { setErr(studioError(e, { doing: 'enable it' })); setBusy(false) }
  }
  return (
    <Modal onClose={onClose} label={`Review ${name}`} portal z="z-dialog" boxTestId="model-review"
      size="lg" className="max-w-[94vw] max-h-[85vh] flex flex-col overflow-hidden">
      <ModalHeader flush title={`Review ${name}`} onClose={onClose} closeLabel="Close review" />
      <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-3 text-sm">
        <p className="text-mut leading-relaxed">Once enabled, this can run on your computer.</p>
        <DeclarationTable model={model} />
        <ModelId id={model.id} label="Details" className="text-mut" />
        <StudioError error={err} />
      </div>
      <ModalActions className="mt-0 px-5 pb-4 pt-3">
        <button type="button" onClick={onClose} className="btn-secondary">Keep it off</button>
        <button type="button" onClick={enable} disabled={busy} className="btn-primary btn-lg">{busy ? 'Enabling…' : 'Enable'}</button>
      </ModalActions>
    </Modal>
  )
}

// ── 가져온 뒤 결과 창의 조각 둘 — 번들·로스터 공용 ──
// 꺼진 모델 목록. 이 창에서 방금 켠 것(enabledHere)은 목록을 다시 읽기 전에도 enabled 로 보인다.
function DisabledModels({ ids, byId, enabledHere, onReview, title, testId }) {
  if (!ids.length) return null
  return (
    <section data-testid={testId}>
      <h3 className="font-medium text-ink mb-1.5">{title}</h3>
      <ul className="space-y-1.5">
        {ids.map((id) => {
          const m = byId.get(id)
          const off = !enabledHere.has(id) && (m ? isReviewDisabled(m) : true)
          return (
            <li key={id} className="flex items-center gap-2">
              <ModelId id={id} label={nameFromId(id, ids)} />
              <span className={off ? 'text-warn text-xs' : 'text-ok text-xs'}>{off ? 'off' : 'enabled'}</span>
              {off && <Button size="sm" onClick={() => onReview(m)} disabled={!m} className="ml-auto">Review</Button>}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function Warnings({ warnings, testId }) {
  if (!warnings.length) return null
  return (
    <details data-testid={testId} className="text-mut">
      <summary className="cursor-pointer select-none">Details</summary>
      <ul className="mt-1.5 space-y-0.5 list-disc pl-5">{warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
    </details>
  )
}

// 결과 창이 여는 모델 검토의 상태 — 목록 조회(byId)·이 창에서 켠 것·지금 검토 중인 것
function useModelReview() {
  const live = useLiveRegistry()
  const [reviewing, setReviewing] = useState(null)
  const [enabledHere, setEnabledHere] = useState(() => new Set())
  const byId = useMemo(() => new Map((live.models || []).map((m) => [m.id, m])), [live.models])
  const markEnabled = (m) => setEnabledHere((s) => new Set([...s, m.id]))
  return { byId, reviewing, setReviewing, enabledHere, markEnabled }
}

// ── 번들을 가져온 뒤 — 무엇이 꺼졌고 빠졌는지, 경고는 무엇인지 ──
export function ImportResultDialog({ res, onClose }) {
  const { byId, reviewing, setReviewing, enabledHere, markEnabled } = useModelReview()
  const s = res?.structure
  const neutralized = res?.neutralized_nodes || []
  const trusted = res?.confirmed && ((res?.risks?.models || []).length + (res?.risks?.nodes || []).length) > 0
  return (
    <>
      <Modal onClose={onClose} label="Import result" testId="import-result"
        size="lg" className="max-w-[94vw] max-h-[85vh] flex flex-col overflow-hidden">
        <ModalHeader flush title={`Imported '${displayName(s?.meta?.name) || nameFromId(s?.meta?.id)}'`} onClose={onClose} closeLabel="Close import result" />
        <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4 text-sm">
          <ul className="text-mut space-y-0.5">
            {res?.id_remapped && <li>Saved as a copy</li>}
            {(res?.added_assets || []).length > 0 && <li>{res.added_assets.length} asset{res.added_assets.length === 1 ? '' : 's'} added</li>}
            {(res?.added_models || []).length > 0 && <li>{res.added_models.length} model{res.added_models.length === 1 ? '' : 's'} registered</li>}
            {res?.hidden_removed > 0 && <li className="text-warn">{res.hidden_removed} hidden character{res.hidden_removed === 1 ? '' : 's'} removed, readable only by an AI</li>}
            {trusted && <li className="text-warn">Imported as-is — the bundle's commands and node settings are active.</li>}
          </ul>
          <DisabledModels ids={res?.disabled_models || []} byId={byId} enabledHere={enabledHere} onReview={setReviewing}
            title="Turned off until you review them" testId="import-disabled-models" />
          {neutralized.length > 0 && (
            <section data-testid="import-neutralized-nodes">
              <h3 className="font-medium text-ink mb-1.5">Node settings removed</h3>
              <ul className="space-y-0.5 text-mut">
                {neutralized.map((n) => (
                  <li key={`${n.structure}/${n.node}`}><span className="text-ink">{nameFromId(n.structure, neutralized.map((x) => x.structure))} › {humanizeId(n.node)}</span> — {dialText(n.dials)}</li>
                ))}
              </ul>
            </section>
          )}
          <Warnings warnings={res?.warnings || []} testId="import-warnings" />
        </div>
        <ModalActions className="mt-0 px-5 pb-4 pt-3">
          <button type="button" onClick={onClose} className="btn-primary btn-lg">Done</button>
        </ModalActions>
      </Modal>
      {reviewing && <ModelReviewDialog model={reviewing} onClose={() => setReviewing(null)} onEnabled={markEnabled} />}
    </>
  )
}

// Build 툴바의 Add 메뉴 - 로스터 에이전트 · 역할 프리셋 · 팀 통째 · 함수 · 빈 노드(D118 R1 - StructureEditor 에서 옮겼다).
// 검색 칸이 든 팝오버라 menu 가 아니라 비모달 dialog 다(menu 안에는 입력칸을 둘 수 없다). Esc 로 닫고 연 버튼으로
// 포커스를 돌려준다 - 옛 판은 Esc 가 팝오버 대신 캔버스 선택만 풀었다(V2-F-12). 항목은 버튼 그대로(스펙이 이름으로 누른다).
// 오케스트레이션 패턴 절은 출하 프리셋 · 패턴 빌더와 함께 걷었다(2026-10-11).
import { useEffect, useRef, useState } from 'react'
import { ROLE_PRESETS } from '../../lib/roles.js'
import { FUNCTIONS } from '../../lib/functions.js'
import { shownModel } from '../../lib/chatModel.js'
import { displayName } from '../../lib/format.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { IconPlus, IconLayers, IconSigma } from '../icons.jsx'
import AgentAvatar, { HarnessMark } from '../AgentAvatar.jsx'
import { usePopover } from './ToolbarMenus.jsx'
import { pickBadge } from '../../lib/agentPick.js'

// 묶음 이름 · 줄 · 나눔은 공용 메뉴 부품이다(D662 3 - `.menu-label` · `.menu-item` · `.menu-sep`). 검색 칸이 든 판이라 의미는 dialog 그대로다
const Separator = () => <div className="menu-sep" />
// 중첩 팀 목록이 처음에 보이는 수 - 넘으면 말없이 자르지 않고 `Show all` 이 선다
const ORG_ROWS = 12

// 에이전트 한 줄의 모델 - 노드 카드의 부제와 같은 짧은 이름(제공자 접두와 Labs 의 판은 뗀다). 모르면 빈 글
const modelOf = (a, models) => shownModel(models, a, a.engine?.submodel || a.engine?.model).replace(/@r\d+$/, '')

// 노드 추가 - **에이전트가 맨 위다**(D102). 이 캔버스에서 노드 하나는 에이전트 하나이고,
// 협업 구조는 그 노드들을 엣지로 이어서 만든다. 그래서 "무엇을 놓을 것인가"의 첫 답이
// 로스터여야 한다 - 빈 노드를 놓고 인스펙터에서 찾아 붙이는 것은 축을 한 단계 숨긴다.
// 그 아래는 재사용 계층이다: 역할만 정한 노드 · 다른 팀 통째(D26) · 결정론 함수 · 빈 노드.
//   · openNonce - 빈 출력 핸들의 `+`(S10)와 빈 캔버스의 Add node 가 메뉴를 여는 신호. **마운트 뒤에 바뀐 값만** 연다:
//     메뉴는 홈 · Run history 동안 언마운트되는데, 옛 판은 다시 마운트될 때 남아 있던 nonce 로 저절로 열렸다.
//   · onClose - 고르지 않고 닫혔다(Esc · 바깥 · 버튼 다시 누르기). 부모가 `+` 의 출발 노드 표식을 비운다 - 안 비우면 다음에
//     툴바로 더한 노드가 그 옛 노드에 이어졌다.
//   · onOpenAgents - 로스터가 비었을 때(설치 직후) 'No agents yet' 아래의 주 동작. Agents 탭이 이 기계의 CLI 를 찾아 들인다.
//   · compact - 좁은 툴바는 Add 단추를 `⋯` 메뉴의 `Add node…` 로 접는다. 단추는 그리지 않고 메뉴만 신호(openNonce)로 열리며, 닫으면 returnTo(`⋯`)로 포커스를 돌려준다.
export function AddBlockMenu({ onAdd, onAddAgent, onAddOrg, onAddFunction, onClose = null, onOpenAgents = null,
                               agents = [], orgOptions = [], openNonce = 0, compact = false, returnTo = null }) {
  const { open, setOpen, triggerRef, panelRef } = usePopover(undefined, { returnTo })
  const { models } = useLiveRegistry()
  const seenNonce = useRef(openNonce)
  useEffect(() => {
    if (openNonce === seenNonce.current) return
    seenNonce.current = openNonce
    if (openNonce) setOpen(true)
  }, [openNonce])  // eslint-disable-line react-hooks/exhaustive-deps
  // 열림 → 닫힘을 부모에 알린다(항목을 고른 닫힘도 지나가지만 그때는 부모가 이미 표식을 비웠다)
  const wasOpen = useRef(open)
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  useEffect(() => {
    if (wasOpen.current && !open) closeRef.current?.()
    wasOpen.current = open
  }, [open])
  const [orgQ, setOrgQ] = useState('')
  const [agentQ, setAgentQ] = useState('')
  const [allOrgs, setAllOrgs] = useState(false)
  useEffect(() => { if (!open) setAllOrgs(false) }, [open])
  const needle = orgQ.trim().toLowerCase()
  const orgs = needle
    ? orgOptions.filter((s) => [displayName(s.meta.name), s.meta.id].some((t) => (t || '').toLowerCase().includes(needle)))
    : orgOptions
  const aNeedle = agentQ.trim().toLowerCase()
  const agentList = aNeedle
    ? agents.filter((a) => [a.name, a.id, a.engine?.model_id].some((t) => (t || '').toLowerCase().includes(aNeedle)))
    : agents
  const shownOrgs = allOrgs ? orgs : orgs.slice(0, ORG_ROWS)
  return (
    <div className={compact ? 'relative w-0 -mr-2' : 'relative'}>
      {!compact && (
        <button ref={triggerRef} onClick={() => setOpen(!open)} className="btn-secondary" title="Add a node to the canvas"
          data-testid="studio-add" aria-haspopup="dialog" aria-expanded={open}>
          <IconPlus size={14} /> Add
        </button>
      )}
      {open && (
        <>
          <div className="fixed inset-0 z-sticky" onClick={() => setOpen(false)} />
          <div ref={panelRef} role="dialog" aria-label="Add node"
            className="menu absolute right-0 top-full mt-1 z-dropdown w-72 max-h-[70vh] overflow-y-auto">
            <div className="menu-label">Agents</div>
            {agents.length === 0 && (
              <div className="px-2 py-1.5" data-testid="node-menu-no-agents">
                <div className="text-xs text-dim">No agents yet</div>
                {onOpenAgents && (
                  <button onClick={() => { setOpen(false); onOpenAgents() }} className="btn-primary btn-sm mt-1.5">
                    Open Agent Hub
                  </button>
                )}
              </div>
            )}
            {agents.length > 8 && (
              <input value={agentQ} onChange={(e) => setAgentQ(e.target.value)} aria-label="Search agents"
                placeholder="Search agents" className="input mx-1 mb-1 w-[calc(100%-8px)]" />
            )}
            {agentList.map((a) => {
              const model = modelOf(a, models)
              const badge = pickBadge(a)            // 자리를 모르는 메뉴 - 일반 표지만(D194, 서버가 계산한 행)
              return (
                <button key={a.id} onClick={() => { onAddAgent(a); setOpen(false) }}
                  title={[a.name, model, a.capabilities?.permission === 'unenforced' && 'Permission limits do not reach this agent'].filter(Boolean).join(' · ') || undefined} data-agent-id={a.id}
                  className="menu-item">
                  <AgentAvatar agent={a} size={20} />
                  <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink">{a.name || a.id}</span>
                  <HarnessMark agent={a} />
                  {model && <span className="max-w-[7rem] shrink-0 truncate text-xs text-dim">{model}</span>}
                  {badge && <span className="shrink-0 text-xs text-dim" title={badge.tooltip} data-testid="recommended-badge">{badge.badge}</span>}
                </button>
              )
            })}
            <Separator />
            <div className="menu-label">Role presets</div>
            {ROLE_PRESETS.map((p) => (
              <button key={p.key} onClick={() => { onAdd(p); setOpen(false) }} title={p.desc}
                className="menu-item">
                <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink">{p.label}</span>
              </button>
            ))}
            {onAddOrg && orgOptions.length > 0 && (
              <>
                <Separator />
                <div className="menu-label">Team (nested)</div>
                {orgOptions.length > 8 && (
                  <input value={orgQ} onChange={(e) => setOrgQ(e.target.value)} aria-label="Search teams"
                    placeholder="Search teams" className="input mx-1 mb-1 w-[calc(100%-8px)]" />
                )}
                {shownOrgs.map((s) => {
                  const n = (s.graph?.nodes || []).length
                  return (
                    <button key={s.meta.id} onClick={() => { onAddOrg(s); setOpen(false) }} data-org-id={s.meta.id}
                      title={`${displayName(s.meta.name)} · ${n} node${n === 1 ? '' : 's'}`} className="menu-item">
                      <IconLayers size={14} className="text-dim shrink-0" />
                      <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink">{displayName(s.meta.name)}</span>
                    </button>
                  )
                })}
                {!allOrgs && orgs.length > ORG_ROWS && (
                  <button type="button" onClick={() => setAllOrgs(true)} className="menu-item text-mut">
                    Show all {orgs.length} teams
                  </button>
                )}
              </>
            )}
            {onAddFunction && (
              <>
                <Separator />
                <div className="menu-label">Functions</div>
                {FUNCTIONS.map((f) => (
                  // 줄은 이름 하나이고 한 문장 요약은 역할 프리셋처럼 줄의 툴팁이다(D749). 긴 설명은 넣은 뒤 인스펙터의 Function 칸 ⓘ 에 있다 - 여기 따로 두지 않는다(D750)
                  <button key={f.name} type="button" onClick={() => { onAddFunction(f.name); setOpen(false) }} title={f.summary}
                    className="menu-item">
                    <IconSigma size={14} className="text-dim shrink-0" />
                    <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink">{f.label}</span>
                  </button>
                ))}
              </>
            )}
            <Separator />
            <button onClick={() => { onAdd(null); setOpen(false) }}
              className="menu-item text-mut">Empty node</button>
          </div>
        </>
      )}
    </div>
  )
}

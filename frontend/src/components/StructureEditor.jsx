// Studio의 작업본 캔버스·인스펙터·Test run. Team은 저장본을 별도로 읽는다.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, apiFetch, detailText } from '../api.js'
import { refreshTeams, useLiveTeams } from '../lib/liveData.js'
import { NEW_DOCUMENT_VERSION, conflictPlaces, sameDocument } from '../lib/repositoryMerge.js'
import { RepositoryPicker } from '../features/repository/RepositoryAttach.jsx'
import RepositoryWarnings from '../features/repository/RepositoryWarnings.jsx'
import { SkillPickerDialog } from '../features/repository/SkillAttach.jsx'
import ExecutionView, { EMPTY_ROSTER } from './ExecutionView.jsx'
import { NodeEditor, EdgeEditor, StructurePanel, assignFinalOutput } from './Inspector.jsx'
import RatingBar from './RatingBar.jsx'
import Markdown from './Markdown.jsx'
import { useRun } from '../lib/useRun.js'
import { defaultModelName, displayName } from '../lib/format.js'
import { roleTitle } from '../lib/chatStatus.js'
import { nodeTitles } from '../lib/nodeTitles.js'
import { adoptLayout, isNodeLinked, layerPositions, reloadExternal, settleNewNodes, shownPositions, spotForNew, isUnassigned, PASTE_OFFSET } from '../lib/graph.js'
import { hasPtyNode, rosterById } from '../lib/nodeFamily.js'
import { isHiddenGroup } from '../lib/groups.js'
import { setClip, getClip } from '../lib/clipboard.js'
import { WORKSPACE_KEYS, readStored, useStoredString, writeStored } from '../lib/storage.js'
import { INSPECTOR_WIDTH_KEY, clampInspectorWidth } from '../lib/inspectorWidth.js'
import { applyRolePreset, DEFAULT_ROLE_PROMPT } from '../lib/roles.js'
import { functionSpec, seedFunction } from '../lib/functions.js'
import { runStructure, waitingNodes } from '../lib/liveState.js'
import { useDirtyGuard } from '../lib/useDirtyGuard.js'
import { useAsk } from './AskBox.jsx'
import OrgDrilldown from './OrgDrilldown.jsx'
import RunSessions from './session/RunSessions.jsx'
import BuildProgress, { RunViews } from './BuildProgress.jsx'
import CanvasHeader from './canvas/CanvasHeader.jsx'
import SwarmPlan from './swarm/SwarmPlan.jsx'
import SwarmView from './swarm/SwarmView.jsx'
import Runs from '../tabs/Runs.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import Toast from './Toast.jsx'
import { clone } from '../lib/clone.js'
import { autoFinalAfter, deleteEdgeAt, finalNeedsPick, nodeIdsOf, removeNodes, uniqueNodeId } from '../lib/graphEdit.js'
import { forgetMembers, isPool, isSwarm } from '../lib/orchestration.js'
import { hasSwarm } from '../lib/swarm.js'
import { blankTeam, teamSlug, uniqueTeamId, UNTITLED_TEAM } from '../lib/teamDoc.js'
import { canvasTicket, landCopy } from '../lib/canvasSave.js'
import BuilderToolbar from './build/BuilderToolbar.jsx'
import { InspectorResize } from './build/InspectorResize.jsx'
import DecisionInspector from './inspector/DecisionInspector.jsx'
import { ShortcutsDialog } from './build/ToolbarMenus.jsx'
import { MultiSelectPanel } from './build/MultiSelectPanel.jsx'
import { RunSheet } from './build/RunSheet.jsx'
import { RunSummary, ApprovalsBar } from './build/RunPanels.jsx'
import { teamStatus } from '../lib/canvasHeader.js'
import { hasEmail } from '../lib/privateText.js'
import { studioError } from '../lib/studioError.js'
import StudioError from './studio/StudioError.jsx'
import Notice from './Notice.jsx'
import { Button } from './ui/index.js'
import { soon } from './Skeleton.jsx'
import { IconChevronRight } from './icons.jsx'
import { PrivateInline } from './PrivateText.jsx'

// 팀 id 는 파일명이 된다(structures/<id>.json) — 영문 소문자·숫자·_ 만. 이름이 전부 한글이면 'team'.
// 역할 프리셋은 lib/roles.js 한 곳이다 — 인스펙터의 'Role presets' 드롭다운과 같은 목록(M3A).
// 조건 줄에 못 짓는 초안이 있는 동안 Save · Run 이 말하는 까닭(툴바 단추 툴팁 · Run 시트 · 오류 줄이 같은 한 문장을 쓴다)
const CONDITION_BLOCK = 'Fix the condition in the inspector first'

export default function StructureEditor({
  initialStructureId,
  active = true,
  registry,             // {models, roster} | null — 부모 소유(useRegistry)
  refreshRegistry,
  registryErr = null,
  withRun = false,      // Studio의 Test run/Stop·Run 시트·실행 오버레이·별점
  onOpenRuns = null,    // (runId) => void — 실행 띠(BuildProgress)의 'Open in Runs'(M3-B)
  onOpenAgent = null,   // (agentId) => void — 인스펙터 Agent 줄의 `Edit agent`: Agent Hub 의 그 에이전트. Studio 는 숨기만 해서 작업본이 남는다
  onOpenAgents = null,  // () => void — 로스터가 빈 첫 실행에서 Node 메뉴의 'Open Agent Hub'(Agent Hub 로)
  onClose,
  registerClose,
  onSaved,
  onCurrentTeam,
}) {
  const [structures, setStructures] = useState([])
  const [working, setWorking] = useState(null) // null = 홈(팀 목록). 팀을 열면 그 구조.
  const workingRef = useRef(working)
  workingRef.current = working
  const liveTeams = useLiveTeams(active)
  const [pickingRepository, setPickingRepository] = useState(null)
  useEffect(() => { if (liveTeams.rows) setStructures(liveTeams.rows) }, [liveTeams.rows])
  const [selectedIds, setSelectedIds] = useState([]) // 선택된 블록 id 목록(다중 선택)
  const [selEdge, setSelEdge] = useState(null)        // 선택된 엣지 index (엣지는 단일 선택)
  const [query, setQuery] = useState('')              // Run 시트의 과제 — 시트를 닫아도 남는다
  const [valid, setValid] = useState(null)
  const [configOpen, setConfigOpen] = useState(false) // 팀 설정 패널(`⋯ › Team settings…`) — 선택이 없을 때만 보인다(S1 node-edge-diet)
  const [shortcutsOpen, setShortcutsOpen] = useState(false) // 단축키 창(`⋯ › Keyboard shortcuts` · `?`)
  const [sheetOpen, setSheetOpen] = useState(false)   // Run 시트(툴바 Run) — 과제·작업 폴더·권한을 받아 runSingle 로(S2)
  // 시트가 지금 열려 있나 — 실행 시작 요청이 도는 사이에 시트를 닫으면 실패를 시트가 아니라 툴바 오류 줄로 보인다(runSingle)
  const sheetOpenRef = useRef(false)
  useEffect(() => { sheetOpenRef.current = sheetOpen }, [sheetOpen])
  // 실행 띄우기의 진행 · 실패 — 시트 안에 보인다. starting 은 화면용이고, 두 번 누르기를 실제로 막는 것은 startingRef 다
  // (같은 틱에 두 번 눌리면 state 는 아직 옛 값이다)
  const [starting, setStarting] = useState(false)
  const startingRef = useRef(null)
  const savingRef = useRef(false)
  const [saving, setSaving] = useState(false)
  // 인스펙터의 조건 줄에 못 짓는 초안이 있으면 그 까닭 - 작업본의 조건은 그대로이고(편집기가 올리지 않는다) 고쳐질 때까지 Save · Run 이 기다린다. 편집기가 사라지면 ''로 돌아온다.
  const [conditionProblem, setConditionProblem] = useState('')
  const conditionBlockRef = useRef('')
  conditionBlockRef.current = conditionProblem ? CONDITION_BLOCK : ''
  const [runErr, setRunErr] = useState('')
  // 실행 띠에서 고른 보기 — canvas · map(스웜 지도, D765) · sessions(에이전트 하나씩의 대화, D790). null 이면 저절로다: 스웜 팀의 실행은 지도, 그 밖은 캔버스
  const [runView, setRunView] = useState(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  // 인스펙터 폭 - 보는 사람의 편의 값이라 이 브라우저에만 남는다(lib/inspectorWidth.js). 끄는 중에는 저장하지 않고 놓을 때 한 번 쓴다
  const [inspectorWidth, setInspectorWidth] = useState(() => clampInspectorWidth(readStored(INSPECTOR_WIDTH_KEY)))
  const [progressNode, setProgressNode] = useState(null)
  // 빈 출력 핸들의 `+`(S10) — 누른 노드 id 와 메뉴를 여는 nonce. 고른 노드는 그 오른쪽에 relay 로 붙는다.
  // 표식(addFrom)은 메뉴가 열려 있는 동안만 산다 — 고르지 않고 닫거나(AddBlockMenu 의 onClose) 팀을 떠나면 비운다.
  // 옛 판은 노드를 더할 때만 비워, 다음에 툴바로 더한 노드가 그 옛 노드에 조용히 이어졌다.
  const [addFrom, setAddFrom] = useState(null)
  const [addMenuNonce, setAddMenuNonce] = useState(0)
  const onAddFrom = useCallback((nid) => { setAddFrom(nid); setAddMenuNonce((n) => n + 1) }, [])
  // 빈 캔버스의 Add node — 출발 노드 없이 Node 메뉴를 연다
  const openAddMenu = useCallback(() => { setAddFrom(null); setAddMenuNonce((n) => n + 1) }, [])
  const agentBy = useMemo(() => rosterById(registry?.roster || []), [registry])
  // 알림 하나 — {text, tone, seq}. ok 는 공용 Toast(6초, 닫기 · Esc)가 보이고, err 는 닫거나 다음 알림이 올 때까지 툴바 아래 오류 줄에 남는다(role=alert, 전문).
  // seq 는 Toast 의 key 다 - 같은 글을 연달아 알려도(Undone · Undone) 타이머가 처음부터 다시 돈다.
  const [msg, setMsg] = useState(null)
  const msgSeq = useRef(0)
  // 사람이 이번 세션에 최종 노드를 직접 골랐는가 — 고른 뒤에는 최종 노드가 저절로 옮겨 가지 않는다(followFinal).
  // 저장하지 않는 화면 상태다(스키마에 새 키를 만들지 않는다). 다른 팀을 열면 비운다.
  const finalPicked = useRef(false)
  // 지금 캔버스가 아직 한 번도 저장하지 않은 새 팀인가 — 첫 저장이 서버 목록을 다시 읽어 같은 id 의 팀을 덮지 않게(saveWorking)
  const isNewTeam = useRef(false)
  // 첫 Save 의 이름 상자(D532) - 떠 있는 동안(naming)은 셸의 Save 가 상자를 닫고 기다리며, 저장이 실패해도 친 이름(typedName)은 다음 상자의 처음 값이다
  const naming = useRef(false)
  const confirmingWorkflow = useRef(false)
  const typedName = useRef('')
  const [drill, setDrill] = useState(null) // {blockId, orgRef} — 조직 블록 드릴다운 모달(D26)
  const [layoutNonce, setLayoutNonce] = useState(0) // 'Tidy up' 트리거 — ExecutionView 재배치용
  const [posNonce, setPosNonce] = useState(0)       // 좌표만 되돌림(되돌리기·정렬) — 리마운트 없이
  // Run 시트의 작업 폴더는 Build 만의 키다(V2-F-4) — Chat 에서 옛 세션을 열거나 폴더를 골라도 여기는 바뀌지 않는다.
  // 옛 공유 키(`nabla.workspace`)는 이 키가 없을 때 한 번 씨앗으로만 읽는다.
  const [workspace, setWorkspace] = useStoredString(WORKSPACE_KEYS.run, '', null, { seedFrom: WORKSPACE_KEYS.legacy })
  // run 권한(D80 한 축 full|edits|plan, 조사 모드 research 는 D400). 노드가 `permission` 을 갖고 있으면 그 노드는 그것을 따른다(D108).
  // 기본은 서버 기본과 같은 full — 팀이 스크래치 폴더에서 돌므로 명령 실행이 막히면 디버거 노드가 일을 못 한다.
  // 저장소에 옛 값(어휘 밖)이 남아 있으면 full 로 읽는다 — 셀렉트가 없는 값을 가리키면 화면과 전송값이 갈린다.
  const [permission, setPermission] = useStoredString('nabla.run.permission', 'full', ['full', 'edits', 'plan', 'research'])
  const [wsWarn, setWsWarn] = useState(false)
  const validSeq = useRef(0)
  const loadedSnap = useRef(null) // 로드/저장 시점의 working 스냅샷(JSON) — 미저장 변경 감지용

  const runA = useRun()
  useEffect(() => { setProgressNode(null) }, [runA.runId])
  // 확인·이름 입력 상자 — 브라우저 confirm/prompt 대신(수정 루프 2). askEl 을 루트에 한 번 그린다.
  const { askConfirm, askText, askEl, dismiss } = useAsk()
  // 번들 신뢰 검토(V2-S-5) — askConfirm 과 같은 약속 모양으로 고른 것을 돌려준다: 'trust' | 'off' | null(중단)
  const confirmDiscard = (what) => askConfirm('You have unsaved changes.', {
    hint: `Discard them and ${what}?`, confirmLabel: 'Discard', danger: true })
  // 실행 중에 캔버스를 떠나면(홈·팀 전환·새 팀) 화면만 초기화되고 **서버 run 은 계속 돈다**(S2 QA D1). 그래서
  // 먼저 묻는다. 돌아오면 아래 재부착 effect 가 `/api/runs/active` 로 그 run 을 찾아 다시 붙는다(S3).
  const confirmLeaveRun = () => (!startingRef.current && runA.status !== 'running') || askConfirm('A run is still in progress.', {
    hint: 'The run will continue.',
    confirmLabel: 'Leave anyway', danger: true })
  // 고른 보기는 run 과 수명이 같다 — reset(홈·팀 전환) 으로 idle 이 되면 잊는다
  const runIdle = runA.status === 'idle'
  const resetRun = useCallback(() => {
    startingRef.current = null
    setStarting(false)
    setSheetOpen(false)
    setRunErr('')
    runA.reset()
  }, [runA.reset])
  useEffect(() => {
    if (!active && startingRef.current) resetRun()
  }, [active, resetRun])
  useEffect(() => { if (runIdle) setRunView(null) }, [runIdle])
  const swarmTeam = isSwarm(working)
  const swarmRun = useMemo(() => withRun && !runIdle && (swarmTeam || hasSwarm(runStructure(working, runA.events, runA.runDetail), runA.runDetail, runA.events)),
    [withRun, runIdle, swarmTeam, working, runA.events, runA.runDetail])
  // 재부착(S2 carry #3, S3): 이 팀의 run 이 서버에서 아직 돌고 있으면 그 스트림에 다시 붙는다. 캔버스를 떠났다
  // 돌아올 때(팀 로드 뒤)와 탭에 다시 들어올 때만 본다 — 실행 중·끝난 직후(idle 아님)에는 안 묻는다.
  // 기준은 `attachId` — **로드가 끝난** 팀의 id 다(D118 감사 F-3). workingId 로 보면 팀을 바꾸는 사이(reset 뒤,
  // 새 구조 fetch 전) 옛 id 로 한 번 돌아, 방금 떠난 팀의 run 이 새 팀 캔버스에 붙었다.
  const workingId = working?.meta?.id || null
  useEffect(() => { if (workingId) onCurrentTeam?.(workingId) }, [workingId])
  const [attachId, setAttachId] = useState(null)
  useEffect(() => { setHistoryOpen(false) }, [workingId])
  const attachRunning = (list, teamId) => {
    const mine = !startingRef.current && (list || []).find((r) => r.structure_id === teamId && r.run_id)
    if (mine) { runA.attach(mine.run_id); flash('Reattached to the run in progress') }
  }
  useEffect(() => {
    if (!active || !attachId || attachId !== workingId || !runIdle) return undefined
    let stale = false
    api.activeRuns()
      .then((list) => {
        if (!stale) attachRunning(list, attachId)
      })
      .catch(() => {})
    return () => { stale = true }
  }, [active, attachId, workingId, runIdle])  // eslint-disable-line react-hooks/exhaustive-deps

  // ── 되돌리기 이력 ──────────────────────────────────────────────────
  // working 을 바꾸는 자리가 20곳 가까이 되고(인스펙터의 onChange 포함) 대부분이 이 파일 밖에
  // 있으므로, setWorking 을 감싸는 대신 **working 변화를 effect 로 관찰**해 기록한다.
  // 호출부를 하나도 안 건드리고, StrictMode 이중 실행에도 안전하다(스냅샷 비교라 두 번째는 no-op).
  const hist = useRef({ past: [], future: [], snap: null, applying: false, at: 0, sig: null })
  // 캔버스 세대 - 다른 문서가 캔버스에 실제로 들어올 때(resetHist: 열기 성공 · 빈 캔버스 · 다시 읽기, adoptCopy: Save as · Duplicate)만 오른다. 열기를 요청만 하고
  // 실패하면 그대로다(loadSeq 는 요청마다 오른다). 늦은 저장 응답이 아직 그 캔버스의 것인지를 이것으로 잰다(saveWorking · adoptCopy)
  const canvasGen = useRef(0)
  const [histTick, setHistTick] = useState(0)
  // 툴바 버튼 활성/비활성 — 이력은 ref 라 histTick 이 바뀔 때만 다시 읽는다
  const { canUndo, canRedo } = useMemo(
    () => ({ canUndo: hist.current.past.length > 0, canRedo: hist.current.future.length > 0 }),
    [histTick],
  )

  // 그래프 '모양' 서명 — 같은 모양에서 연속으로 일어나는 변경(프롬프트 타이핑 등)은
  // 한 덩어리로 합쳐 기록한다. 블록/연결/**위치**가 바뀌면 무조건 새 기록:
  // 위치를 서명에 넣어야 빠르게 이어서 옮긴 두 블록이 한 번의 ⌘Z 로 뭉개지지 않는다.
  const graphSig = (w) => {
    const g = w.graph || {}
    return (g.nodes || []).map((n) => `${n.id}@${n.position?.x ?? ''},${n.position?.y ?? ''}`).join(',')
      + '|' + (g.edges || []).map((e) => `${e.from}>${e.to}`).join(',')
  }
  const COALESCE_MS = 700

  // 새 문서가 캔버스에 들어오면 캔버스(ExecutionView)가 쥔 끌기 자리 기억(posRef)도 버린다(posNonce) — 같은 팀의 Reload · 다시 열기는 팀 id 가 같아
  // 그 기억이 남아, 버린 끌기 자리가 새 판의 좌표를 이기고 새 판에서 그 자리를 받은 카드와 겹쳐 섰다(D641 교차 검토 3차 P1, dev 에도 있던 누락)
  const resetHist = (s) => {
    canvasGen.current += 1
    hist.current = { past: [], future: [], snap: JSON.stringify(s), applying: false, at: 0, sig: null }
    setHistTick((t) => t + 1)
    setPosNonce((n) => n + 1)
  }
  // 첫 저장이 id 를 지었다(D532 - 열 때의 id 는 자리표다). 이력을 버리지 않고 그 안의 사본을 새 id · 기준 판으로 옮긴다 - 옛 사본으로 되돌린 뒤 저장하면
  // 자리표 id 로 팀이 하나 더 생기거나 서버가 낡은 판이라고 거절한다. `rename` 이 있으면 저장 전 이름(`from`) 그대로인 사본만 이름 상자가 정한 이름(`to`)이 된다.
  const rebaseHist = (s, rename = null) => {
    const move = (snap) => {
      const d = JSON.parse(snap)
      d.meta = { ...d.meta, id: s.meta.id, ...(rename && d.meta.name === rename.from ? { name: rename.to } : {}) }
      d.base_version = s.base_version
      return JSON.stringify(d)
    }
    const h = hist.current
    hist.current = { ...h, past: h.past.map(move), future: h.future.map(move), snap: JSON.stringify(s), at: 0, sig: null }
    setHistTick((t) => t + 1)
  }
  // Save as · Duplicate 가 서버에 쓴 사본(`copy`)을 캔버스로 들인다. `from` · `ticket` 은 그 요청을 시작할 때의 작업본과 캔버스 표다(판정은 lib/canvasSave.js landCopy).
  // 기다리는 사이 캔버스가 다른 문서로 바뀌었으면(다른 팀 · 빈 캔버스 · 다시 읽기) 아무것도 건드리지 않고 false 다 - 옛 판은 늦은 응답이 그 캔버스와 그 되돌리기
  // 이력을 사본으로 덮고 새 팀 표지까지 껐다. 그 캔버스 그대로인데 요청 중에 움직인 것이 있으면(편집 · 되돌리기) 편집을 사본 위에 얹어 남기고(저장되지 않은 변경으로
  // 보인다) 이력도 버리지 않고 사본의 id · 기준 판으로 옮긴다 - 옛 id 로 되돌린 뒤 저장하면 원본을 덮는다. 옛 판은 요청을 보낼 때의 사본으로 캔버스를 바꾸고 이력을 비워
  // 그 편집을 되찾을 길이 없었다. 움직인 것이 없으면 전과 같이 사본이 새 문서로 들어오고 이력은 새로 시작한다(resetHist). 어느 쪽이든 다른 문서가 들어온 것이라 세대가 오른다.
  const adoptCopy = (copy, from, ticket) => {
    const landed = landCopy({ ticket, nowGen: canvasGen.current, from, current: workingRef.current, copy, history: hist.current })
    if (!landed) return false
    isNewTeam.current = false
    loadedSnap.current = JSON.stringify(copy)
    if (landed.history) {
      canvasGen.current += 1
      hist.current = { ...hist.current, ...landed.history, snap: JSON.stringify(landed.doc), at: 0, sig: null }
      setHistTick((t) => t + 1)
    } else resetHist(copy)
    setWorking(landed.doc); setAttachId(copy.meta.id)
    return true
  }

  useEffect(() => {
    if (!working) return
    const h = hist.current
    const cur = JSON.stringify(working)
    // 되돌리기/다시실행이 심은 상태는 기록 대상이 아니다(그 자체가 이력 이동)
    if (h.applying) { h.applying = false; h.snap = cur; h.at = 0; h.sig = null; return }
    if (h.snap == null) { h.snap = cur; return }   // 첫 로드
    if (cur === h.snap) return
    const now = Date.now()
    const sig = graphSig(working)
    if (!(h.past.length && now - h.at < COALESCE_MS && sig === h.sig)) {
      h.past.push(h.snap)
      if (h.past.length > 120) h.past.shift()      // 이력 상한 — 메모리 방어
    }
    h.at = now
    h.sig = sig
    h.future = []                                   // 새 편집은 redo 갈래를 버린다
    h.snap = cur
    setHistTick((t) => t + 1)
  }, [working])  // eslint-disable-line react-hooks/exhaustive-deps

  // 이력 이동 — 좌표도 함께 되돌려야 하므로 posNonce 를 올려 ExecutionView 의 드래그 좌표 캐시를 비운다
  const step = (from, to) => {
    const h = hist.current
    if (!h[from].length) return
    h[to].push(JSON.stringify(working))
    const s = h[from].pop()
    h.applying = true
    setWorking(JSON.parse(s))
    clearSel()
    setPosNonce((n) => n + 1)
    setHistTick((t) => t + 1)
    flash(from === 'past' ? 'Undone' : 'Redone')
  }
  const undo = () => step('past', 'future')
  const redo = () => step('future', 'past')


  // 로드 시점 스냅샷과 다르면 미저장 변경이 있는 상태
  const isDirty = () => working != null && loadedSnap.current != null && !sameDocument(working, JSON.parse(loadedSnap.current))

  const loadList = () => refreshTeams(true).then(setStructures)
  // 탭 진입 시마다 구조 목록 갱신(keep-alive 대응) — registry 는 부모 훅이 갱신. 목록 읽기의 실패는 조용히 버린다(이 캔버스에는
  // 목록 오류를 보일 자리가 없다). `.catch` 를 걷으면 실패한 읽기가 처리되지 않은 거절(pageerror)이 된다
  useEffect(() => {
    if (active) loadList().catch(() => {})
  }, [active])  // eslint-disable-line
  // 로드 순번 — 마지막 요청만 화면에 닿는다. StrictMode 가 mount 효과를 두 번 돌려 `api.structure` 가
  // 두 번 나가는데, 그 사이에 편집이 첫 응답 위에 노드를 얹으면 둘째 응답이 그것을
  // 덮어썼다(M3-B 에서 Playwright 로 재현). 늦게 온 옛 응답은 버린다.
  const loadSeq = useRef(0)
  // Studio 안의 팀 전환은 도는 run과 미저장 작업본을 먼저 확인한다(D118 감사 F-3).
  // 다른 팀으로 갈 때는 도는 run 을 먼저 묻고(떠나면 화면만 초기화 — 서버 run 은 계속), 미저장 편집을 묻는다. 옛 코드는
  // 셀렉트 경로만 이렇게 했고 ⌘K·Chat 경로는 run 을 그대로 둬, 새 팀 캔버스에 떠난 팀의 run(Stop·진행판·결과)이 붙었다.
  // 같은 팀을 다시 여는 것(같은 id)은 run 을 건드리지 않고 구조만 다시 읽는다.
  // 돌려주는 값은 이번 로드의 순번 — 늦게 온 옛 응답은 버린다. null 이면 사용자가 취소했다.
  // 화면 비우기(run · 선택 · 검증)는 여기서 하지 않고 새 구조가 **도착한 뒤**(settleSwitch) 한다 — 열기가 실패하면(지운 팀 ·
  // 서버 재시작) 지금 캔버스와 그 run 이 그대로 남아야 한다. 옛 판은 먼저 비워서, 실패하면 옛 팀이 run 없이 덩그러니 남았다.
  const beginSwitch = async (nextId, what = 'switch') => {
    const same = !!nextId && nextId === workingId
    if (!same && !(await confirmLeaveRun())) return null
    if (isDirty() && !(await confirmDiscard(what))) return null
    return ++loadSeq.current
  }
  // 전환이 확정됐다 — 라이브 정보와 선택을 비운다. same 이면(같은 팀 다시 열기) run 은 그대로 둔다.
  const settleSwitch = (same) => {
    if (!same) { resetRun(); setAttachId(null) }
    clearSel(); setValid(null); setConfigOpen(false); setAddFrom(null)
    finalPicked.current = false
    isNewTeam.current = false
    clearError()   // 앞 팀의 저장 · 열기 실패 줄은 홈과 새 캔버스의 일이 아니다
  }
  // 팀 열기의 실패는 오류 줄(flashError)로 보인다. 목록 읽기(loadList)와는 따로라 목록 다시 읽기가 성공해도 지워지지 않는다.
  // 404 는 다시 해도 소용이 없다 — 그렇게 말한다. 그 밖에는 줄에 id 를 두어 Retry 가 누른 순간의 작업본으로 다시 연다(미저장 편집을 묻는다).
  const openFailed = (e, id) => (e?.status === 404 ? flashError('This team was deleted or never saved') : flashFailure(e, 'open the team', id))
  // 열 때 한 번 그릴 좌표를 저장 좌표 자리에 담는다(lib/graph.js adoptLayout — 112px 타일 시절의 저장 좌표는 자동 배치로, 좌표 없는 노드는 그려질 자리로, D641).
  // 메모리 안의 일이고 불러온 판도 같은 좌표라 미저장 변경이 아니다. 새 좌표는 Save 나 Tidy up 을 누를 때만 저장된다
  // 도는 실행을 팀과 함께 읽는다 - 툴바의 Run 이 뒤늦게 Stop 으로 바뀌며 옆 단추를 밀지 않게. 목록이 늦으면 팀을 먼저 그리고 재부착 효과가 따로 묻는다
  const fetchTeam = (id, my, same = false) => Promise.all([api.structure(id), active && !same ? soon(api.activeRuns()) : null])
    .then(([fetched, runs]) => {
      if (loadSeq.current !== my) return
      const s = adoptLayout(fetched)
      settleSwitch(same)
      loadedSnap.current = JSON.stringify(s); resetHist(s); setWorking(clone(s)); setAttachId(s.meta.id)
      attachRunning(runs, s.meta.id)
      clearError()   // 앞서 실패한 열기 · 저장의 오류 줄은 이 팀의 일이 아니다
    })
    .catch((e) => { if (loadSeq.current === my) openFailed(e, id) })
  // id 를 받았으면 그 팀을 열고, 없으면 이름 없는 빈 팀다(D532 - 열자마자 이름을 묻지 않는다). 옛 '마지막 팀 자동 열기'
  // (`localStorage['nabla.team']`)와 `pipeline` 폴백은 걷어냈다. 사라진 id 는 오류 줄로 남는다.
  const loadInitial = async () => {
    const id = initialStructureId
    if (!id) { openBlank(); return }
    // Studio가 현재 id를 반영하면 작업본의 되돌리기 이력과 진행 중인 편집을 이어간다.
    if (id === workingRef.current?.meta.id) return
    const my = await beginSwitch(id)
    if (my != null) fetchTeam(id, my)
  }
  useEffect(() => {
    loadInitial()
  }, [initialStructureId])  // eslint-disable-line

  const loadStructure = async (id) => {
    const same = !!id && id === workingId
    const my = await beginSwitch(id)
    if (my != null) fetchTeam(id, my, same)
  }

  // 홈으로 — 캔버스를 닫고 팀 목록으로 돌아간다. 미저장 변경은 먼저 묻는다.
  const canClose = async () => {
    if (!(await confirmLeaveRun())) return false
    if (isDirty() && !(await confirmDiscard('close Studio'))) return false
    return true
  }
  useEffect(() => { registerClose?.(canClose); return () => registerClose?.(null) })
  const goHome = () => onClose?.()

  // 빈 팀을 연다 — 서버에는 첫 Save 때 생긴다. 미저장이라 팀 고르기에 `Unsaved` 임시 항목으로만 보인다.
  // id 는 자리표다(blankTeam) - 첫 저장이 그때의 이름에서 id 를 다시 짓는다(saveWorking).
  const openBlank = (name = UNTITLED_TEAM) => {
    typedName.current = ''
    const s = blankTeam(name)
    loadSeq.current += 1  // 아직 안 온 로드 응답이 이 빈 팀을 덮지 않게
    settleSwitch(false)
    isNewTeam.current = true
    loadedSnap.current = JSON.stringify(s)  // 빈 스냅샷 — 노드를 하나라도 넣으면 '미저장 변경' 이 된다
    resetHist(s); setWorking(clone(s))
    return s
  }
  // 새 팀 — 팀 고르기의 `New team`. 도는 run 과 미저장 편집만 묻고 이름은 묻지 않는다(D532).
  const startNewTeam = async () => {
    if (!(await confirmLeaveRun())) return
    if (isDirty() && !(await confirmDiscard('switch'))) return
    openBlank()
  }

  // 편집 반영 창구 — opts.revalidate:false 면 이번 변경만 자동 검증을 건너뛴다.
  // 고립 블록 삭제처럼 **남는 그래프가 안 바뀌는** 편집에서 검증 결과를 굳이 다시
  // 받아오지 않기 위한 것(직전 결과가 그대로 유효하다). 기본은 종전대로 검증한다.
  // 알려진 사소한 틈: 다른 편집의 디바운스(500ms)가 아직 안 터진 사이에 고립 블록을
  // 지우면 그 대기 중이던 검증도 함께 취소돼 배지가 잠깐 낡은 값을 보인다 — 다음 편집에서
  // 저절로 맞춰지고, 저장은 어차피 서버가 다시 검증한다(잘못된 구조면 400).
  const skipValidate = useRef(false)
  const applyChange = (c, opts) => {
    if (opts?.revalidate === false) skipValidate.current = true
    setWorking(c)
  }

  // 편집할 때마다 자동 검증(디바운스) — 별도 검증 버튼 없이 항상 최신 상태 표시.
  // 노드가 하나도 없는 팀(막 만든 빈 팀)은 묻지 않는다 — 스키마가 노드 하나와 최종 노드를 요구해 늘 빨간 '2 errors' 였다.
  // 그동안 툴바는 중립 안내(Add a node to start)를 보인다.
  useEffect(() => {
    if (!working) return
    if (skipValidate.current) { skipValidate.current = false; return }
    const seq = ++validSeq.current
    if (!(working.graph?.nodes || []).length) { setValid(null); return }
    const t = setTimeout(() => {
      api.validate(working)
        .then((v) => { if (validSeq.current === seq) setValid(v) })
        .catch(() => { if (validSeq.current === seq) setValid(null) }) // stale 결과 표시 방지
    }, 500)
    return () => clearTimeout(t)
  }, [working])

  // 알림 — 성공·안내(flash)는 Toast 가 6초(B21 - 옛 2.5초 카드는 읽기 전에 사라졌다), 실패(flashError)는 오류 줄로 닫을 때까지(또는 다음 알림까지).
  // 새 알림은 앞 알림을 대신한다 - Toast 는 key(seq)가 바뀌면 새로 서서 타이머가 처음부터 돈다.
  const flash = (t) => setMsg({ text: t, tone: 'ok', seq: ++msgSeq.current })
  const flashError = (t, detail = '', openId = null) => setMsg({ text: t, detail, openId, tone: 'err', seq: ++msgSeq.current })
  const flashFailure = (e, doing, openId) => { const { line, detail } = studioError(e, { doing }); flashError(line, detail, openId) }
  const dismissMsg = () => setMsg(null)
  const clearError = () => setMsg((m) => (m?.tone === 'err' ? null : m))

  // ── 선택 (다중 노드 + 단일 엣지) — 노드/엣지 선택은 상호 배타 ──
  // 노드·엣지를 고르면 팀 설정 패널은 닫힌다 — 인스펙터 자리는 하나다
  const selectNode = (id) => { setConfigOpen(false); setSelEdge(null); setSelectedIds([id]) }
  const toggleNode = (id) => { setConfigOpen(false); setSelEdge(null); setSelectedIds((ids) => ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]) }
  const selectEdge = (index) => { setConfigOpen(false); setSelectedIds([]); setSelEdge(index) }
  const clearSel = () => { setSelectedIds([]); setSelEdge(null) }
  // 노드 인스펙터(NodeEditor)를 새로 그릴 key — 다른 노드를 고르면 바뀌고, 지금 노드의 이름만 바꾸면 그대로다. 예전엔 key 가 노드 id
  // 라서, Name 칸이 포커스를 잃으며 이름이 바뀌면 인스펙터가 통째로 다시 그려졌다 — 막 누른 System prompt 칸의 포커스가 사라지고,
  // 그 사이의 입력은 옛 id 를 찾다 버려졌다(UI 시험에서 드러났다). 렌더 중에 정하는 값이라 ref 에 둔다(상태 하나의 순수 함수다).
  const nodeEditorKey = useRef({ id: null, n: 0 })
  const renameSelected = (nid) => { nodeEditorKey.current = { ...nodeEditorKey.current, id: nid }; selectNode(nid) }
  if (selectedIds.length === 1 && selectedIds[0] !== nodeEditorKey.current.id) {
    nodeEditorKey.current = { id: selectedIds[0], n: nodeEditorKey.current.n + 1 }
  }

  // ── 블록 삭제(다중) — 연결·그룹·inputs·최종답변 정리 (Inspector.deleteNode 와 동일 규칙) ──
  const deleteNodes = async (ids) => {
    if (!working) return
    const set = new Set(ids)
    const present = (working.graph.nodes || []).filter((n) => set.has(n.id)).map((n) => n.id)
    if (!present.length) return
    // 줄기에 붙은 블록이 하나라도 있을 때만 되묻는다 — 고립 블록만 골랐다면 지워도
    // 남는 구조가 그대로라 확인창이 방해일 뿐이다(lib/graph.isNodeLinked).
    const linked = present.filter((id) => isNodeLinked(working.graph, id))
    if (linked.length && !(await askConfirm(linked.length > 1
      ? `Delete ${linked.length} connected nodes?` : `Delete node '${linked[0]}'?`,
      { hint: (linked.length > 1 ? linked.join(', ') + ' — ' : '') + 'Their edges go too.', confirmLabel: 'Delete', danger: true }))) return
    const c = clone(working)
    removeNodes(c.graph, set)   // 연결·그룹·inputs·최종답변 정리 — 인스펙터의 한 노드 삭제와 같은 한 벌(lib/graphEdit.js)
    forgetMembers(c, present)
    applyChange(c, { revalidate: linked.length > 0 })
    clearSel()
    flash(present.length > 1 ? `${present.length} deleted` : 'Deleted')
  }

  // ── 엣지 삭제 — 캔버스에서 고른 엣지를 Delete·Backspace 로. 인스펙터의 휴지통과 같은 한 벌(lib/graphEdit.deleteEdgeAt)이고
  // 되돌리기 이력에 그대로 남는다(working 변화를 이력 effect 가 기록한다).
  const deleteEdge = (index) => {
    if (!working || !(working.graph.edges || [])[index]) return
    const c = clone(working)
    deleteEdgeAt(c.graph, index)
    applyChange(c)
    clearSel()
    flash('Edge deleted')
  }

  // ── 그래프 조각 뜨기 — 선택 블록 + 그 블록들 사이의 내부 엣지/그룹만 ──
  const clipFrom = (ids) => {
    if (!working) return null
    const set = new Set(ids)
    const nodes = (working.graph.nodes || []).filter((n) => set.has(n.id))
    if (!nodes.length) return null
    const edges = (working.graph.edges || []).filter((e) => set.has(e.from) && set.has(e.to))
    const parallel_groups = (working.graph.parallel_groups || [])
      .map((g) => ({ ...g, nodes: (g.nodes || []).filter((x) => set.has(x)) }))
      .filter((g) => g.nodes.length >= 2)
    return clone({ nodes, edges, parallel_groups })
  }

  // ── 복사 — 앱 전용 클립보드로 ──
  const copyNodes = (ids) => {
    const clip = clipFrom(ids)
    if (!clip) return
    setClip(clip)
    flash(clip.nodes.length > 1 ? `${clip.nodes.length} copied` : 'Copied')
  }

  // ── 복제(⌘D) — 클립보드를 거치지 않고 그 자리에서 바로 붙여넣는다.
  // 복사를 겸하면 사용자가 방금 담아둔 클립보드가 조용히 덮여 쓰인다.
  const duplicateNodes = (ids) => {
    const clip = clipFrom(ids)
    if (clip) pasteClip(clip)
  }

  // ── 붙여넣기 — 조각을 새 id 로 재배치. 내부 엣지/그룹/inputs 만 재매핑 ──
  const pasteClip = (payload) => {
    const clip = payload || getClip()
    if (!clip || !clip.nodes?.length || !working) return
    const c = clone(working)
    // 자기 구조를 가리키는 조직 블록은 붙여넣으면 순환 참조가 되므로 제외
    const srcNodes = clip.nodes.filter((n) => !(n.kind === 'org' && n.org_ref === c.meta.id))
    const skipped = clip.nodes.length - srcNodes.length
    if (!srcNodes.length) { flash('Paste cancelled — self-referencing organization node'); return }
    const nodeIds = nodeIdsOf(c.graph) // 유일화 + 유효 참조 판정용(원본∪신규)
    const map = {} // oldId → newId ('<old>_copy' 기반, 중복 시 숫자 접미)
    for (const n of srcNodes) map[n.id] = uniqueNodeId(`${n.id}_copy`, nodeIds)
    // 복사된 서브그래프 안에서 spawn 대상이 되는 원본 id — 이 경우에만 is_template 유지
    const spawnTargets = new Set((clip.edges || [])
      .filter((e) => e.spawn && map[e.from] && map[e.to]).map((e) => e.to))
    const newIds = []
    for (const n of srcNodes) {
      const nn = clone(n)
      nn.id = map[n.id]
      nn.position = { x: (n.position?.x || 0) + PASTE_OFFSET.x, y: (n.position?.y || 0) + PASTE_OFFSET.y }
      // inputs: 복사분은 새 id 로, 안 복사됐어도 대상 그래프에 남아있는 노드면 그대로 두고, 없으면 제거
      if (nn.inputs) nn.inputs = nn.inputs.map((x) => map[x] || x).filter((x) => nodeIds.has(x))
      // 스폰 리더 없이 홀로 붙인 템플릿은 실행기가 스케줄하지 않는 죽은 노드 → 플래그 제거
      if (nn.is_template && !spawnTargets.has(n.id)) delete nn.is_template
      c.graph.nodes.push(nn)
      newIds.push(nn.id)
    }
    c.graph.edges = c.graph.edges || []
    for (const e of clip.edges || []) {
      if (!map[e.from] || !map[e.to]) continue // 내부 엣지(양끝 모두 복사분)만
      const ne = clone(e)
      ne.from = map[e.from]; ne.to = map[e.to]
      c.graph.edges.push(ne)
    }
    // parallel_group id 도 노드처럼 유일화 — 중복 id 는 검증(§5)에서 저장·실행이 막힌다
    const groupIds = new Set((c.graph.parallel_groups || []).map((g) => g.id).filter(Boolean))
    for (const g of clip.parallel_groups || []) {
      const members = (g.nodes || []).map((x) => map[x]).filter(Boolean)
      if (members.length < 2) continue
      c.graph.parallel_groups = c.graph.parallel_groups || []
      const ng = { ...g, nodes: members }
      if (g.id) ng.id = uniqueNodeId(`${g.id}_copy`, groupIds)
      c.graph.parallel_groups.push(ng)
    }
    // 최종 노드 보정 — 노드를 넣는 다섯째 길(붙여넣기·복제)도 wireFrom 과 같은 규칙이다(V2-F-8). 빈 새 팀에 ⌘V 로
    // 붙이면 final_output 없이 남아 Save 가 400 이었다. 이미 정한 최종은 건드리지 않고, 없거나 사라졌을 때만 붙인 조각의
    // 끝(조각 안에서 나가는 엣지가 없는 노드, 여럿이면 마지막)을 최종으로 둔다.
    if (!c.graph.final_output || !c.graph.nodes.some((n) => n.id === c.graph.final_output)) {
      const pasted = new Set(newIds)
      const sinks = newIds.filter((id) => !c.graph.edges.some((e) => e.from === id && pasted.has(e.to)))
      const ends = sinks.length ? sinks : newIds
      assignFinalOutput(c, ends[ends.length - 1])
    }
    // 붙인 조각은 원본에서 PASTE_OFFSET 만큼 비켜 서되, 그 자리가 다른 카드와 붙으면 조각째 아래로 내린다(lib/graph.js settleNewNodes, D641)
    setWorking(settleNewNodes(c, newIds, { together: true }))
    setSelEdge(null); setSelectedIds(newIds)
    flash((newIds.length > 1 ? `${newIds.length} pasted` : 'Pasted')
      + (skipped ? ` (${skipped} self-referencing org nodes skipped)` : ''))
  }

  // ── 선택 도우미 ────────────────────────────────────────────────────
  const selectAll = () => {
    setSelEdge(null)
    setSelectedIds((working?.graph?.nodes || []).map((n) => n.id))
  }
  // 캔버스 박스 드래그 선택을 받는다. 내용이 같으면 이전 배열 identity 를 그대로 돌려줘
  // 리렌더를 끊는다 — ExecutionView 가 selectedIds 를 effect deps 로 쓰기 때문(identity 규약).
  const applyBoxSelection = useCallback((ids) => {
    setConfigOpen(false)
    setSelEdge(null)
    setSelectedIds((prev) => {
      if (prev.length === ids.length) {
        const a = [...prev].sort()
        const b = [...ids].sort()
        if (a.every((x, i) => x === b[i])) return prev
      }
      return ids
    })
  }, [])

  // ── 정렬 · 균등 배치 ───────────────────────────────────────────────
  // 좌표가 없는 블록도 화면에 보이는 위치를 기준으로 다뤄야 한다 — 캔버스와 같은 규칙(shownPositions, 편집 캔버스라 fitLegacy 끔)을 쓴다.
  // 좌표가 다 있으면 자동 배치를 계산하지 않는다(D641 교차 검토 1차 — 노드 하나 더할 때마다 긴 팀의 배치를 통째로 다시 하던 것을 걷었다)
  const drawnSpots = (graph) => shownPositions(graph.nodes, graph.edges || [], { fitLegacy: false }).pos
  const withPositions = () => {
    const c = clone(working)
    const auto = drawnSpots(c.graph)
    const posOf = (n) => (n.position && typeof n.position.x === 'number' && typeof n.position.y === 'number')
      ? n.position : (auto[n.id] || { x: 0, y: 0 })
    const sel = c.graph.nodes.filter((n) => selectedIds.includes(n.id))
    return { c, posOf, sel }
  }
  const alignNodes = (mode) => {
    if (!working || selectedIds.length < 2) return
    const { c, posOf, sel } = withPositions()
    if (sel.length < 2) return
    const xs = sel.map((n) => posOf(n).x)
    const ys = sel.map((n) => posOf(n).y)
    const avg = (a) => Math.round(a.reduce((s, v) => s + v, 0) / a.length)
    // 블록이 전부 같은 크기라 '변 맞춤'은 좌표 하나를 같은 값으로 만드는 일이다 —
    // 왼쪽/가운데/오른쪽의 차이는 그 값을 최소/평균/최대 중 무엇으로 잡느냐뿐.
    const target = {
      left: ['x', Math.min(...xs)], cx: ['x', avg(xs)], right: ['x', Math.max(...xs)],
      top: ['y', Math.min(...ys)], cy: ['y', avg(ys)], bottom: ['y', Math.max(...ys)],
    }[mode]
    if (!target) return
    const [axis, v] = target
    sel.forEach((n) => { const p = posOf(n); n.position = { x: p.x, y: p.y, [axis]: v } })
    setWorking(c)
    setPosNonce((n) => n + 1)
    flash('Aligned')
  }
  const distributeNodes = (axis) => {
    if (!working || selectedIds.length < 3) return
    const { c, posOf, sel } = withPositions()
    if (sel.length < 3) return
    const sorted = [...sel].sort((a, b) => posOf(a)[axis] - posOf(b)[axis])
    const lo = posOf(sorted[0])[axis]
    const hi = posOf(sorted[sorted.length - 1])[axis]
    const gap = (hi - lo) / (sorted.length - 1)
    sorted.forEach((n, i) => {
      const p = posOf(n)
      n.position = { x: p.x, y: p.y, [axis]: Math.round(lo + gap * i) }
    })
    setWorking(c)
    setPosNonce((n) => n + 1)
    flash('Spread evenly')
  }

  // 목록 다시 읽기 — 저장은 됐는데 목록만 못 읽었을 때 'Save failed' 로 보이지 않게 따로 받는다(목록은 다음 진입 때 다시 읽힌다)
  const refreshList = () => loadList().catch(() => {})

  const confirmWorkflow = async (doc, interactive = true) => {
    const saved = loadedSnap.current && JSON.parse(loadedSnap.current)
    if (!isPool(saved) || isPool(doc)) return true
    if (!interactive) {
      flash('Confirm the custom workflow in Studio before saving')
      return false
    }
    confirmingWorkflow.current = true
    try {
      return await askConfirm('Use a custom workflow?', {
        hint: `The team follows your workflow instead of ${isSwarm(saved) ? 'splitting the work' : 'letting the lead decide'}.`,
        confirmLabel: 'Use workflow',
      })
    } finally { confirmingWorkflow.current = false }
  }

  // 새 이름으로 저장 — 지금 팀은 그대로 두고 사본을 새 팀으로. 사본이 캔버스로 들어왔으면 true 다. 이름 상자 · 목록 읽기 · 저장을 기다리는 사이 캔버스를
  // 떠났으면 사본은 서버에 쓰였다고만 알리고 지금 캔버스는 그대로 둔다(adoptCopy - 캔버스 표는 이름을 묻기 전에 뗀다: 상자가 떠 있는 사이 늦은 열기가 닿을 수 있다).
  const saveAs = async () => {
    if (!(working?.graph?.nodes || []).length) { flash('Add at least one node first'); return false }
    const ticket = canvasTicket(canvasGen.current, hist.current)
    const name = await askText('Save as new team', { initial: displayName(working.meta.name), confirmLabel: 'Save' })
    if (!name || !(await confirmWorkflow(working))) return false
    // 새 id 는 서버의 지금 목록으로 비켜 간다 — 화면의 목록이 낡았으면(다른 탭 · CLI 가 그사이 저장) 같은 id 의 팀을 덮는다
    let list
    try { list = await api.structures() } catch (e) { flashFailure(e, 'save the team'); return false }
    setStructures(list)
    const taken = new Set(list.map((s) => s.meta.id))
    const c = clone(working)
    c.meta.id = uniqueTeamId(teamSlug(name), taken)
    c.meta.name = name
    c.meta.status = 'draft'
    try {
      c.base_version = NEW_DOCUMENT_VERSION
      Object.assign(c, await api.saveStructure(c))
    } catch (e) { flashFailure(e, 'save the team'); return false }
    const here = adoptCopy(c, working, ticket)
    flash(`Saved as "${name}"`); refreshList()
    return here
  }
  // 저장본 내려받기(`⋯ › Export team…`) - 팀 카드의 Export 와 같은 호출이다(tabs/Team.jsx exportTeam). 캔버스의 작업본이 아니라 **저장된 판**이 내려가므로,
  // 바뀐 것이 있으면 그렇다고 알린다. 한 번도 저장하지 않은 팀은 내려받을 저장본이 없어 메뉴 항목이 꺼진다(exportWhyNot).
  const exportTeam = async () => {
    const id = working.meta.id
    try {
      const response = await apiFetch(api.exportStructureUrl(id))
      if (!response.ok) throw new Error(detailText((await response.json().catch(() => ({}))).detail) || response.statusText)
      const url = URL.createObjectURL(await response.blob())
      const a = document.createElement('a')
      a.href = url; a.download = `${id}.nabla.zip`; a.click(); URL.revokeObjectURL(url)
      flash(isDirty() ? 'Exported the saved version' : 'Exported')
    } catch (e) { flashFailure(e, 'export the team') }
  }
  // 저장 한 벌 — 지금 캔버스(working, 첫 저장이면 이름 상자가 정한 이름을 얹은 사본 `named`)를 서버에 쓰고 실제로 쓴 문서를 돌려준다. 한 번도 저장하지 않은
  // 새 팀이면 id 를 그때의 이름에서 짓고(D532 - 열 때의 id 는 자리표다) 먼저 서버 목록을 다시 읽는다: POST /api/structures 는 같은 id 를 묻지 않고
  // 덮어쓰는데, 화면이 들고 있던 목록은 낡았을 수 있다(첫 목록이 오기 전에 만든 팀 · 다른 탭이나 CLI 가 그사이 저장한 팀). 겹치면 접미를 붙인 새 id 로 쓴다.
  // 목록을 못 읽으면 쓰지 않는다. id 가 바뀌었으면 캔버스와 되돌리기 이력의 사본도 새 id 로 옮긴다(rebaseHist - 옛 id 로 되돌린 뒤 저장하면 팀이 하나 더 생긴다).
  // `here` 는 응답이 왔을 때 편집기가 아직 이 저장의 캔버스인가다(캔버스 세대와 id) - 기다리는 사이 다른 팀 · 새 캔버스로 옮겼으면 지금 캔버스의 상태(새 팀
  // 표지 · 기준 판 · 이력)를 건드리지 않는다. 늦은 응답이 새 캔버스의 새 팀 표지를 끄면 그 캔버스는 이름을 묻지 않고 자리표 id 로 저장된다. 옮기려다 열기가
  // 실패해 캔버스가 그대로면 이 저장의 응답을 그대로 받는다 - 버리면 이 캔버스가 자리표 id 로 남아 다음 Save 가 팀을 하나 더 만든다.
  const saveWorking = async (named = working) => {
    const gen = canvasGen.current
    let doc = named
    if (isNewTeam.current) {
      const fresh = await api.structures()
      setStructures(fresh)
      const taken = new Set(fresh.map((s) => s.meta.id))
      doc = { ...clone(doc), base_version: NEW_DOCUMENT_VERSION }
      doc.meta.id = uniqueTeamId(teamSlug(doc.meta.name), taken)
    }
    const saved = await api.saveStructure(doc)
    const current = workingRef.current
    const here = canvasGen.current === gen && !!current && current.meta.id === working.meta.id
    if (!here) return { saved, here }
    isNewTeam.current = false
    // 요청 중에 더한 로컬 편집은 유지하고, 이 저장 응답의 기준 판만 다음 쓰기에 사용한다. 이름 상자가 정한 이름은 그 편집 위에도 얹되, 기다리는 사이 사람이
    // 이름을 바꿨으면(Team settings) 그 이름이 이긴다 - 저장되지 않은 편집으로 남아 다음 Save 가 쓴다.
    const renamed = named.meta.name !== working.meta.name
    const theirs = current.meta.name !== working.meta.name
    const next = sameDocument(current, working) ? clone(saved)
      : { ...current, base_version: saved.base_version, meta: { ...current.meta, id: saved.meta.id, ...(renamed && !theirs ? { name: saved.meta.name } : {}) } }
    if (saved.meta.id !== working.meta.id) rebaseHist(next, renamed ? { from: working.meta.name, to: saved.meta.name } : null)
    setWorking(next)
    setAttachId(saved.meta.id)
    return { saved, here }
  }
  // 저장 — 노드가 하나도 없는 팀은 보내지 않는다(스키마가 노드 하나를 요구한다 — 서버의 400 대신 버튼이 먼저 말한다). 저장이 됐으면 true - 떠남 보호(useDirtyGuard)의
  // Save 가 이 값을 쓴다. 저장이 이미 돌고 있으면 그 저장을 같이 기다린다(두 번 쓰지 않고, 방금 누른 저장의 결과를 받는다).
  // 이름 없이 연 새 팀의 첫 저장은 이름을 한 번 묻는다(D532). `ask: false` 는 떠남 보호의 Save 다 - 셸이 창을 닫으며 부르므로 묻지 않고 지금 이름으로 쓴다.
  // 그때 이름 상자가 떠 있으면 그 상자를 취소로 닫고 그 저장이 끝나기를 기다린 뒤 쓴다 - 셸은 앱 안 상자에 사람이 답하기를 기다리지 못한다.
  const savePromise = useRef(null)
  const doSave = async (opts = {}) => {
    if (opts.ask === false && (naming.current || confirmingWorkflow.current)) { dismiss(); await savePromise.current }
    if (!savePromise.current) savePromise.current = saveOnce(opts).finally(() => { savePromise.current = null })
    return savePromise.current
  }
  const saveOnce = async ({ ask = true } = {}) => {
    if (!(working?.graph?.nodes || []).length) { flash('Add at least one node first'); return false }
    // 조건 줄에 못 짓는 초안이 있으면 쓰지 않는다 - 작업본은 마지막으로 지은 조건을 그대로 들고 있어 저장하면 화면과 다른 조건이 남는다(Ctrl+S · 떠남 보호의 Save 도 여기를 지난다)
    if (conditionBlockRef.current) { flashError(conditionBlockRef.current); return false }
    let named = working
    if (ask && isNewTeam.current && working.meta.name === UNTITLED_TEAM) {
      naming.current = true
      let name
      try { name = await askText('Name this team', { initial: typedName.current || UNTITLED_TEAM, confirmLabel: 'Save' }) }
      finally { naming.current = false }
      if (!name) return false
      typedName.current = name
      named = { ...working, meta: { ...working.meta, name } }
    }
    if (!(await confirmWorkflow(named, ask))) return false
    savingRef.current = true
    setSaving(true)
    // 다른 팀이 이미 그 id 를 쓰고 있으면 접미를 붙여 저장한다 - 바랐던 id 와 견준다(첫 저장은 이름에서 지은 id)
    const wanted = isNewTeam.current ? teamSlug(named.meta.name) : working.meta.id
    try {
      const { saved: doc, here } = await saveWorking(named)
      // 기다리는 사이 이 캔버스를 떠났다 - 서버에 쓴 것만 알리고 지금 캔버스의 저장 표지는 그대로 둔다
      if (!here) { flash(`Saved "${displayName(doc.meta.name)}"`); await refreshList(); return false }
      loadedSnap.current = JSON.stringify(doc)
      // id 는 사람 글이 아니라서 겹친 것은 문장으로만 알린다(B21)
      flash(doc.meta.id === wanted ? 'Saved' : 'Saved. A team with this name already existed, so this one was saved separately.')
      await refreshList()
      onSaved?.(doc.meta.id)
      // 저장을 기다리는 동안 더한 편집은 saveWorking 이 보존한다. 그 편집까지 저장한 것으로 답하면 셸이 닫히며 잃는다.
      return sameDocument(workingRef.current, doc)
    } catch (e) { flashFailure(e, 'save the team'); return false }
    finally { savingRef.current = false; setSaving(false) }
  }
  // 복제(`⋯ › Duplicate`, 옛 Fork) - 부모 id 를 남기고 새 id 로 저장한 뒤 그 사본으로 옮겨 간다. 기다리는 사이 캔버스를 떠났으면 옮겨 가지 않는다(adoptCopy - Save as 와 같다)
  const duplicateTeam = async () => {
    if (!(working?.graph?.nodes || []).length) { flash('Add at least one node first'); return }
    const ticket = canvasTicket(canvasGen.current, hist.current)
    const name = await askText('Duplicate team', { initial: displayName(working.meta.name) + ' (copy)', confirmLabel: 'Duplicate' })
    if (!name || !(await confirmWorkflow(working))) return
    const c = clone(working)
    c.meta.parent_id = c.meta.id
    c.meta.id = c.meta.id + '-' + Math.random().toString(36).slice(2, 6)
    c.meta.name = name
    c.meta.status = 'draft'
    c.meta.version = (c.meta.version || 1) + 1
    try {
      c.base_version = NEW_DOCUMENT_VERSION
      Object.assign(c, await api.saveStructure(c))
    } catch (e) { flashFailure(e, 'duplicate the team'); return }
    adoptCopy(c, working, ticket); flash('Duplicated'); refreshList()
  }

  // ── 키보드 단축키 ──────────────────────────────────────────────────
  // 핸들러/선택은 ref 로 최신값을 읽는다 — working 마다 재구독(churn)·stale 클로저 없이
  // 리스너는 active/drill 변화에만 붙였다 뗀다.
  const kbdRef = useRef(null)
  kbdRef.current = { working, selectedIds, selEdge, copyNodes, pasteClip, duplicateNodes, deleteNodes, deleteEdge, selectAll, clearSel, undo, redo, doSave,
    openShortcuts: () => setShortcutsOpen(true), asking: !!askEl }
  useEffect(() => {
    if (!active || drill || historyOpen || shortcutsOpen) return
    const onKey = (e) => {
      const ops = kbdRef.current
      if (!ops.working) return   // 홈에는 캔버스가 없다 — 저장·삭제·선택 단축키가 만질 것이 없다
      // 질문 상자(이름 · 확인)가 떠 있는 동안은 상자 뒤의 캔버스를 만지지 않는다 - 상자 밖에서 친 Backspace 가 노드를 지우고, 그 확인 창이 떠 있던 상자를 밀어냈다.
      // 브라우저의 '페이지 저장' 창만 막는다
      if (ops.asking) { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') e.preventDefault(); return }
      const el = document.activeElement
      // 텍스트를 편집 중이면 그 입력의 기본 동작(네이티브 되돌리기·전체선택 등)에 양보. 스위치도 입력칸으로 친다 - 스위치를 누른 뒤 친 Backspace 가 고른 노드를 지우면 안 된다
      const typing = !!el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable || el.getAttribute('role') === 'switch')
      const mod = e.metaKey || e.ctrlKey

      if (!mod) {
        if (typing || e.altKey) return
        if (e.key === 'Escape') { ops.clearSel(); return }
        if (e.key === '?') { e.preventDefault(); ops.openShortcuts(); return }
        // 지우기 — 고른 노드들, 아니면 고른 엣지 하나(노드와 엣지는 함께 골리지 않는다). ReactFlow 의 지우기 키는 꺼 두었다
        if (e.key === 'Delete' || e.key === 'Backspace') {
          if (ops.selectedIds.length) { e.preventDefault(); ops.deleteNodes(ops.selectedIds) }
          else if (ops.selEdge != null) { e.preventDefault(); ops.deleteEdge(ops.selEdge) }
        }
        return
      }
      if (e.altKey) return
      const k = e.key.toLowerCase()
      // 저장은 입력 편집 중에도 받는다(브라우저 '페이지 저장' 대화상자를 막는 쪽이 항상 옳다)
      if (k === 's') { e.preventDefault(); if (!e.repeat) ops.doSave(); return }
      if (typing) return

      if (k === 'z') { e.preventDefault(); e.shiftKey ? ops.redo() : ops.undo() }
      else if (k === 'y') { e.preventDefault(); ops.redo() }
      else if (k === 'a') { e.preventDefault(); ops.selectAll() }
      else if (k === 'd') {
        if (ops.selectedIds.length) { e.preventDefault(); ops.duplicateNodes(ops.selectedIds) }
      } else if (k === 'c') {
        // 텍스트를 드래그 선택 중이면 브라우저 텍스트 복사에 양보
        if (ops.selectedIds.length && !String(window.getSelection?.() || '').trim()) { e.preventDefault(); ops.copyNodes(ops.selectedIds) }
      } else if (k === 'v') {
        if (getClip()?.nodes?.length) { e.preventDefault(); ops.pasteClip() }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active, drill, historyOpen, shortcutsOpen])

  // 조직 블록 추가(D26) — 저장된 조직을 살아있는 참조로 배치. 자기 자신·1단계 역참조는
  // 후보에서 제외(깊은 순환은 백엔드 validator 가 "Node '<id>'" 포맷으로 잡아 하이라이트됨).
  const orgOptions = useMemo(() => (structures || []).filter((s) =>
    s.meta.id !== working?.meta?.id &&
    !(s.graph?.nodes || []).some((n) => n.kind === 'org' && n.org_ref === working?.meta?.id)
  ), [structures, working?.meta?.id])

  // 조직 블록 정보(이름·블록 수) — OrgNode 표시용. 참조 소실은 missing 으로 표시.
  const orgInfo = useMemo(() => {
    const map = {}
    const byId = Object.fromEntries((structures || []).map((s) => [s.meta.id, s]))
    for (const n of working?.graph?.nodes || []) {
      if (n.kind !== 'org' || !n.org_ref) continue
      const s = byId[n.org_ref]
      map[n.org_ref] = s
        ? { name: s.meta.name, blocks: (s.graph?.nodes || []).length, missing: false }
        : { missing: true }
    }
    return map
  }, [structures, working])

  // 최종 노드가 팀의 모양을 따라간다(lib/graphEdit.autoFinalAfter) — 엣지 편집 하나 뒤에: 최종에서 나가는 새 정방향 엣지면 사슬의
  // 끝으로, 최종(검증자)에서 앞으로 되돌아가는 새 루프 엣지면 루프 몸체 안의 그 앞 작업 노드로, 최종이 스폰의 워커 템플릿이 됐으면
  // 그 리더로 옮긴다. 옛 판은 처음 놓은 노드가 끝까지 최종이라 Claude → Codex → Kimi 사슬이 Claude 의 답을 팀의 답으로 돌려줬고,
  // 사슬만 따라가게 한 첫 고침은 검증 루프에서 검증자의 판정을 · 스폰에서 워커들의 원문 묶음을 팀의 답으로 만들었다(검토 지적).
  // 사람이 이번 세션에 최종을 직접 골랐으면(finalPicked) 건드리지 않고, 분기 팀(final_outputs)도 그대로 둔다. 옮겼으면 알림으로
  // 알리고 옮긴 id 를 돌려준다(위치를 바꾸는 쪽이 알림을 맡는다 — 같은 편집에 알림이 둘 뜨지 않게).
  const followFinal = (before, graph) => {
    if (finalPicked.current) return null
    const next = autoFinalAfter(before, graph)
    if (!next) return null
    assignFinalOutput({ graph }, next)
    return next
  }
  // 알림은 노드 id 가 아니라 역할 제목으로 말한다(B21) - 캔버스 카드의 제목과 같은 글이다
  const finalMovedText = (graph, id) => `Final output moved to ${roleTitle(graph.nodes.find((n) => n.id === id) || { id }, registry?.roster)}`
  // 최종에서 앞으로 되돌아가는 루프가 생겼는데 누가 답을 쓰는지 모양으로 정할 수 없을 때(텍스트 표지 · 조건 없는 반복) — 옮기지 않고 알린다
  const checkFinalText = 'Loop added — check which node is the final output in Team settings'
  const finalNotice = (before, graph, moved) => {
    if (moved) flash(finalMovedText(graph, moved))
    else if (!finalPicked.current && finalNeedsPick(before, graph)) flash(checkFinalText)
  }

  // 엣지 편집기(인스펙터)의 바꾸기 — Loop(되돌림 엣지를 만든다) · Spawn(대상을 워커 템플릿으로) 전환 뒤에도 최종 노드를 보정한다
  const applyEdgeChange = (c) => {
    const before = working?.graph
    const moved = followFinal(before, c.graph)
    setWorking(c)
    finalNotice(before, c.graph, moved)
  }

  // 새 노드를 `+` 의 노드 뒤에 relay 로 잇는다 — 위상 계산은 새로 없다(기존 graph_util·graph.js 만).
  // 노드를 넣는 길(에이전트·역할 프리셋·빈 노드·함수·중첩 팀)이 전부 여기를 지나므로 최종 노드 보정도 여기서 한다:
  // 새 팀은 final_output 없이 시작하는데 스키마는 그것을 요구해, 노드를 넣고도 저장이 400 이었다(D118 감사 F-11).
  // 최종이 없거나 사라졌으면 방금 넣은 노드가 최종이고, `+` 로 최종 노드 뒤에 붙였으면 최종이 새 노드로 옮겨 간다(followFinal).
  const wireFrom = (graph, id) => {
    if (!graph.final_output || !graph.nodes.some((n) => n.id === graph.final_output)) assignFinalOutput({ graph }, id)
    if (!addFrom || !graph.nodes.some((n) => n.id === addFrom)) return
    graph.edges = graph.edges || []
    const before = { nodes: graph.nodes, edges: [...graph.edges] }
    graph.edges.push({ from: addFrom, to: id, transfer: { mode: 'relay', payload: 'full' } })
    const moved = followFinal(before, graph)
    if (moved) flash(finalMovedText(graph, moved))
  }
  // 새 노드의 자리 — `+` 로 누른 노드의 오른쪽, 아니면 모든 카드의 오른쪽 새 열(S10). 어떤 카드(저장 안 한 끌기까지)와도 겹치지 않는다(lib/graph.js spotForNew, D641)
  const placeNew = (graph) => spotForNew(graph, addFrom)

  const addOrgBlock = (s) => {
    const c = clone(working)
    const id = uniqueNodeId(s.meta.id.replace(/[^A-Za-z0-9가-힣_\-]/g, '_'), nodeIdsOf(c.graph)) // '.'·'#' 는 전개 구분자 예약
    c.graph.nodes.push({ id, kind: 'org', org_ref: s.meta.id, position: placeNew(c.graph) })
    wireFrom(c.graph, id)
    setAddFrom(null)
    setWorking(c)
    selectNode(id)
  }

  // stable 콜백 — ExecutionView 병합 effect deps 에 들어가므로 identity 고정(무한 갱신 이력)
  const openDrill = useCallback((blockId, orgRef) => setDrill({ blockId, orgRef }), [])

  // 고유 노드 id — 같은 접두사가 이미 있으면 뒤에 숫자를 붙인다(lib/graphEdit.js 의 한 규칙).
  const freeId = (graph, prefix) => uniqueNodeId(prefix, nodeIdsOf(graph))

  // 노드가 실행 가능한 최소 하네스 — 에이전트가 있으면 agent_ref 한 줄이고(D95 평탄화가
  // 모델·성향·강도를 채운다), 없으면 옛 raw 경로로 떨어진다.
  // 둘 다 없는 노드는 **저장이 반려된다** — 스키마의 조건부 required 가 그 자리다
  // (`agent_ref` 가 없을 때만 `model` 필수, D95). 그래도 여기서 채워 넣는 이유는
  // 반려 메시지를 사용자가 보게 하지 않기 위해서다: 새 노드는 처음부터 돌 수 있어야 한다.
  // 새 노드의 전송로 — 로스터 기본이 pty 인 데스크톱 에이전트라도 한 번 묻기(headless) argv 가 측정돼 있으면 headless 로 놓는다.
  // pty 는 처음 보는 작업 폴더에서 벤더의 신뢰 대화상자에 멈춘다 — 2026-10-11 실측: 빈 설치에서 Node 메뉴로 놓은 그대로의
  // Claude → Codex → Kimi 팀이 Plan · Full 두 권한 모두 첫 노드에서 `pty: waiting on a dialog` 로 실패했다(클로드는 스크래치 폴더의
  // 신뢰를 사람이 한 번 해 두는 것이 전제다 — backend/terminal/hooks.py). headless 는 그 대화상자가 없고 답이 정확하다(D116) —
  // Del 이 짓는 팀도 headless 다. 살아 있는 터미널로 돌리려면 인스펙터의 Advanced › Transport 에서 PTY 를 고른다.
  // 측정 전(headless argv 가 없는) 에이전트는 키를 남기지 않는다 — 로스터 기본(pty)이 그 에이전트의 유일한 길이다.
  const seedTransport = (agentId) => {
    const doc = agentBy[agentId]
    return doc && doc.effective_transport === 'pty' && doc.engine?.headless ? { transport: 'headless' } : {}
  }
  const harnessSeed = (agentId) => {
    if (agentId) return { agent_ref: agentId, ...seedTransport(agentId) }
    const defSub = defaultModelName(registry?.models?.find((m) => m.id === 'claude-code'))
    return { model: { id: 'claude-code', ...(defSub ? { submodel: defSub } : {}) } }
  }

  // 에이전트 노드 추가 — 이 캔버스의 기본 동작(D102). 노드 id 는 에이전트 id 에서 딴다:
  // 캔버스만 보고도 '누가 이 자리에 있나'가 읽혀야 배선이 협업 구조로 읽힌다.
  // 지시문은 중립 기본값(lib/roles.js DEFAULT_ROLE_PROMPT)이다 — 스키마가 빈 값을 받지 않고, 자리표시를 모델에 보내지 않는다.
  const addAgentNode = (a) => {
    const c = clone(working)
    const id = freeId(c.graph, (a.id || 'agent').replace(/[^A-Za-z0-9가-힣_\-]/g, '_'))
    c.graph.nodes.push({
      id, agent_ref: a.id, ...seedTransport(a.id),
      role_prompt: DEFAULT_ROLE_PROMPT,
      output_contract: 'prose',
      memory: 'stateless',
      position: placeNew(c.graph),
    })
    wireFrom(c.graph, id)
    setAddFrom(null)
    setWorking(c)
    selectNode(id)
  }

  // 결정론 노드 추가(D132) — 모델이 없는 노드라 하네스 씨앗을 얹지 않는다. `+` 로 더하면 그 노드가 첫 입력이고,
  // `pick` 이면 그 노드를 판정자로 둔다(나머지 후보는 엣지를 그어 잇는다).
  const addFunctionNode = (name) => {
    const spec = functionSpec(name)
    if (!spec) return
    const c = clone(working)
    const id = freeId(c.graph, name === 'concat' ? 'join' : name)
    const from = addFrom && c.graph.nodes.some((n) => n.id === addFrom) ? [addFrom] : []
    c.graph.nodes.push({
      id, kind: 'function', role: { title: spec.label },
      function: seedFunction(name, from),
      position: placeNew(c.graph),
    })
    wireFrom(c.graph, id)
    setAddFrom(null)
    setWorking(c)
    selectNode(id)
  }

  // 블록 추가 — preset=null 이면 빈 블록, 아니면 역할 프리셋(프롬프트·출력형식 채움).
  // 역할 프리셋도 **에이전트를 붙여서** 나온다: 로스터의 첫 에이전트를 기본으로 얹고,
  // 다르게 하고 싶으면 인스펙터에서 바꾼다. 로스터가 비었을 때만 raw 모델로 떨어진다.
  const addBlock = (preset) => {
    const c = clone(working)
    const id = freeId(c.graph, (preset?.key || 'block') + '1')
    const node = {
      id, ...harnessSeed((registry?.roster || [])[0]?.id || null),
      role_prompt: DEFAULT_ROLE_PROMPT,
      output_contract: 'prose',
      memory: 'stateless',
      position: placeNew(c.graph),
    }
    if (preset) applyRolePreset(node, preset)   // 제목·범위·지시문·출력 형식을 한 번에
    c.graph.nodes.push(node)
    wireFrom(c.graph, id)
    setAddFrom(null)
    setWorking(c)
    selectNode(id)
  }

  // 자동 정렬(`⋯ › Tidy up`) — 저장된 배치를 버리고 레이어 레이아웃으로 재배치(겹침/난잡 해소)
  const tidyUp = () => {
    const pos = layerPositions(working.graph.nodes, working.graph.edges || [])
    const c = clone(working)
    c.graph.nodes.forEach((nd) => { if (pos[nd.id]) nd.position = pos[nd.id] })
    setWorking(c)
    setLayoutNonce((x) => x + 1)
  }

  // 검증 결과에서 문제 노드 id 추출 — 캔버스에서 어느 블록이 문제인지 하이라이트.
  // 메시지 포맷: "Node '<id>'", "Loop <from>-><to>:" (validator.py 와 짝).
  const issueNodes = useMemo(() => {
    const errs = new Set(), warns = new Set()
    const scan = (arr, set) => (arr || []).forEach((m) => {
      // 정본은 영어("Node '<id>'")지만, 백엔드가 아직 한글을 내보내도 하이라이트가 죽지 않게 둘 다 받는다.
      for (const mt of m.matchAll(/(?:노드|[Nn]ode) '([^']+)'/g)) set.add(mt[1])
      // 루프 쌍은 보통 `Loop a->b:` 로 오지만, D33 분기 경고는 문장 안에 괄호로 끼워 넣는다
      // (`… aimed at a node inside the retry loop (a->b) body …`, validator.py:257).
      // 여는 괄호를 안 벗기면 from 이 `(a` 로 잡혀 존재하지 않는 id 가 되고, 그 경고에서만
      // 하이라이트가 조용히 빈다 — 에러가 아니라 무음이라 알아채기 어렵다.
      const lp = m.match(/(?:루프|[Ll]oop) \(?(\S+?)->(\S+?)[:\s)]/)
      if (lp) { set.add(lp[1]); set.add(lp[2]) }
    })
    if (valid) { scan(valid.errors, errs); scan(valid.warnings, warns) }
    return { errs, warns }
  }, [valid])

  // 캔버스 연결점(노드) 드래그 → 연결 생성. 최종 노드에서 끌어 이었으면 최종이 옮겨 간다(followFinal — 사슬 끝 · 루프의 작업 노드).
  const handleConnect = (from, to) => {
    if (from === to) return
    const c = clone(working)
    c.graph.edges = c.graph.edges || []
    if (c.graph.edges.some((e) => e.from === from && e.to === to)) return
    c.graph.edges.push({ from, to, transfer: { mode: 'relay', payload: 'full' } })
    const moved = followFinal(working.graph, c.graph)
    setWorking(c)
    selectEdge(c.graph.edges.length - 1)
    finalNotice(working.graph, c.graph, moved)
  }

  // 블록 끌기 · 화살표 키 이동을 판에 적는다(구조 JSON 의 position — 저장 시 함께 보존). moves 는 캔버스가 낸 [노드 id, 자리] 목록이다 — 여럿을 고른 채 끌면
  // 옮긴 카드 전부가 한 번에 온다(되돌리기 한 걸음). 옛 판은 잡은 카드 하나만 받아, 나머지 카드의 이동은 판에 없었다(lib/graph.js splitNodeChanges, D641)
  const handleMove = (moves) => {
    const to = new Map(moves)
    setWorking((w) => {
      const c = clone(w)
      for (const n of c.graph.nodes) {
        const pos = to.get(n.id)
        if (pos) n.position = { x: Math.round(pos.x), y: Math.round(pos.y) }
      }
      return c
    })
  }

  // 실행 — Run 시트가 부른다. required 인데 작업 폴더가 비어 있으면 전송 전 차단(시트 안 한 줄).
  // 성공하면 시트가 닫히고 캔버스가 실황판이 된다(ExecutionView 가 runA.events 를 그린다). 실패하면 시트가 열린 채 그 안에
  // 까닭을 보인다(검증 400 · 작업 폴더 409 · 실행 수 429 — 서버 문구 그대로). 요청이 도는 동안은 다시 보내지 않는다.
  const runSingle = async () => {
    if (startingRef.current) return
    if (conditionBlockRef.current) { setRunErr(conditionBlockRef.current); return }       // 단추 · 시트가 이미 막는다 - 어느 길로 와도 못 짓는 조건으로는 돌지 않는다
    const wsp = (working.policy || {}).workspace || 'none'
    if (wsp === 'required' && !workspace.trim()) { setWsWarn(true); return }
    const request = {}
    startingRef.current = request
    setStarting(true); setRunErr('')
    clearSel()
    try {
      const id = await runA.start({
        query, structure: working, mode: 'manual', permission,
        ...(wsp !== 'none' && workspace.trim() ? { workspace: workspace.trim() } : {}),
      })
      if (!id || startingRef.current !== request) return
      setSheetOpen(false)
      // 대화 보기를 스스로 연다(S10 → D790) — 유효 전송로가 pty 인 노드가 있을 때만(사람이 그 터미널에 답할 일이 있다). 재부착은 안 연다
      setRunView(!swarmTeam && hasPtyNode(working.graph.nodes, agentBy) ? 'sessions' : null)
    } catch (e) {
      // 시트가 열려 있으면 시트 안에(Run 을 고쳐 다시 누를 자리), 도는 사이 닫았으면 툴바 오류 줄에 — 그냥 버리면 아무 일도 없었던 것처럼 보인다
      if (sheetOpenRef.current) setRunErr(e)
      else flashFailure(e, 'start the run')
    } finally {
      if (startingRef.current === request) {
        startingRef.current = null
        setStarting(false)
      }
    }
  }
  // 멈춤 — 실패(서버가 못 받음)는 오류 줄로. 성공은 스트림의 결과(stopped)가 말한다
  const stopRun = async () => {
    const err = await runA.stop()
    if (err) flashFailure(err, 'stop the run')
  }
  const closeSheet = () => { setSheetOpen(false); setRunErr('') }
  // 툴바 Run - 시트를 연다. 이력을 보던 중이면 캔버스로 돌아온다(시트가 가리키는 것은 캔버스의 작업본이다)
  const openRunSheet = () => { setHistoryOpen(false); setWsWarn(false); setRunErr(''); setSheetOpen(true) }
  // `⋯ › Team settings…` - 팀 설정 패널을 여닫는다. 노드 · 엣지 선택이 있으면 그 선택을 풀고 패널을 연다(인스펙터 자리는 하나다)
  const toggleTeamSettings = () => { setHistoryOpen(false); clearSel(); setConfigOpen((o) => !o) }
  const openTeamSettings = () => { clearSel(); setConfigOpen(true) }

  // 미저장 변경 — Save 는 이때만 강조한다(F-23). 렌더마다 한 번 직렬화한다(팀 문서는 수 KB 라 싸다).
  const dirty = isDirty()
  // 미저장 변경이 있으면 새로 고침 · 탭 닫기 전에 브라우저가 묻고, 데스크톱 셸은 창 닫기 · 끝내기 · 새로고침 · 업데이트 설치 전에 Save / Discard / Cancel 로 묻는다
  // (앱 안의 이동은 confirmDiscard 가 묻는다). 막음을 거는 곳은 등록부 한 곳이다(lib/unloadGuard.js, D492) - 여기서는 잃을 것이 있다고 적기만 한다.
  // 노드가 없는 팀은 저장할 수 없으므로(스키마가 노드 하나를 요구한다) Save 를 내지 않는다 - 셸은 Discard / Cancel 만 묻는다. 이 훅은 아래의
  // 이른 return(레지스트리를 기다리는 동안) 앞이어야 한다.
  useDirtyGuard({
    label: working ? `Studio · ${displayName(working.meta.name)}` : 'Studio',
    dirty,
    save: (working?.graph?.nodes || []).length > 0 ? () => doSave({ ask: false }) : undefined,
  })

  if (!registry) {
    return (
      <div className="p-8 text-sm">
        {registryErr ? (
          <StudioError error={studioError(registryErr, { doing: 'load agents' })}
            onRetry={() => { refreshRegistry && refreshRegistry().catch(() => {}); loadList().catch(() => {}) }} />
        ) : (
          <ActivityIndicator label="Loading" className="text-dim" live />
        )}
      </div>
    )
  }

  const running = runA.status === 'running'
  // 사람을 기다리는 노드(kind: human) — 실행 중일 때만 뜻이 있다(M3-B)
  const pendingApprovals = running ? waitingNodes(runA.events) : []
  // 이 팀의 지금 run 상태(D552) — 쉬는 팀에는 없다. 상태 글은 보이는 자리 한 곳에만 선다(같은 `run-status` 표지): 캔버스 보기는 머리의
  // 상태 표지, 대화 보기 · 스웜 지도는 머리까지 덮으므로 실행 띠다(스웜 팀의 지도는 제 띠가 말한다)
  const view = runView || (swarmTeam ? 'map' : 'canvas')
  const mapShown = swarmRun && view === 'map'
  const sessionsShown = withRun && view === 'sessions' && runA.status !== 'idle'
  const views = ['canvas', ...(swarmRun ? ['map'] : []), 'sessions']
  const pickView = (v) => { setHistoryOpen(false); setRunView(v) }
  const runStatus = teamStatus({ run: withRun ? runA.status : 'idle', waiting: pendingApprovals.length > 0 })
  const canvasHeader = { status: sessionsShown || mapShown ? null : runStatus }
  // 빈 슬롯이 하나라도 있으면 못 돈다(M3A) — 검증 오류로도 잡히지만 버튼이 이유를 먼저 말한다
  const nodeCount = working ? (working.graph.nodes || []).length : 0
  const unassignedCount = working ? (working.graph.nodes || []).filter(isUnassigned).length : 0
  const runWhyNot = !nodeCount ? 'Add at least one node first'
    : unassignedCount ? 'Assign an agent to every node first'
      : conditionProblem ? CONDITION_BLOCK : ''
  // 인스펙터는 선택이 있거나 Team settings 를 열었을 때만 그린다(S1) — 아니면 캔버스가 전폭을 쓴다
  const panelOpen = !!working && (selEdge != null || selectedIds.length > 0 || configOpen)
  const decision = selEdge == null && selectedIds.length === 1
    ? working?.graph.nodes.find(node => node.id === selectedIds[0])?.decision : null
  // 팀 고르기에는 저장한 팀만. 숨김 규칙은 Team 홈과 **같은 하나**(isHiddenGroup — 내부 그룹)다. 옛 셀렉트는 내부만 빼서
  // 홈 4개 · 셀렉트 6개로 갈렸다(D118 감사 F-23). 목록에 없는 working(아직 저장 안 한 새 팀 — 서버 목록이 빼는 내부 그룹
  // 팀도 같다)은 목록에 한 줄 더 보이고, 저장한 적이 없으면 `Unsaved` 가 붙는다.
  const teamOptions = structures.filter((s) => !isHiddenGroup(s.meta.group))
  const workingListed = working ? structures.find((s) => s.meta.id === working.meta.id) : null
  const errMsg = msg?.tone === 'err' ? msg.text : ''
  // Export 는 서버의 저장본을 내려받는다 - 한 번도 저장하지 않은 팀은 저장본이 없다
  const exportWhyNot = isNewTeam.current || !workingListed ? 'Save the team first to export it' : ''

  const externalVersion = liveTeams.rows?.find((s) => s.meta.id === working?.meta.id)?.base_version
  const externallyChanged = !saving && !!working?.base_version && !isNewTeam.current && !!externalVersion && externalVersion !== working.base_version
  const reconcileExternal = async (merge) => {
    try {
      // 아는 노드는 불러온 판의 자리 그대로, 좌표 없이 온 새 노드의 자리는 합친 뒤의 판에서 정한다(lib/graph.js reloadExternal, D641) — 저장 안 한 끌기와 겹치지
      // 않는다. 바깥 판이 저장한 좌표는 그쪽 사람이 놓은 자리라 그대로 둔다. 캔버스의 끌기 자리 기억은 resetHist 가 버린다(Reload 가 버린 끌기가 남지 않게)
      const fetched = await api.structure(working.meta.id)
      const { loaded, document: next, conflicts } = reloadExternal(JSON.parse(loadedSnap.current), fetched, merge ? working : null)
      if (conflicts.length) {
        const titles = new Map([loaded, working].flatMap((doc) => [...nodeTitles(doc.graph.nodes, registry?.roster)]))
        flashError("Couldn't merge — both versions changed the same part", conflictPlaces(conflicts, titles).join('\n'))
        return
      }
      if (!merge && isDirty() && !(await confirmDiscard('reload'))) return
      loadedSnap.current = JSON.stringify(loaded); resetHist(next); setWorking(next)
      refreshTeams(true).catch(() => {})
    } catch (e) { flashFailure(e, 'reload the team') }
  }
  const pickedRepository = (value) => {
    const target = pickingRepository
    setPickingRepository(null)
    setWorking((w) => {
      if (!w) return w
      const next = clone(w), node = next.graph.nodes.find((n) => n.id === target.id)
      if (node && (node.kind || 'agent') === 'agent') {
        const field = target.kind === 'skill' ? 'skills' : 'evals'
        node[field] = [...new Set([...(node[field] || []), value])]
      }
      return next
    })
  }
  const pickerNode = pickingRepository && working?.graph.nodes.find((n) => n.id === pickingRepository.id)
  return (
    <div className="flex flex-col h-full">
      {externallyChanged && (
        <Notice surface="strip" tone="warn" testId="build-external-change" title="This team changed outside Studio."
          action={[{ label: 'Reload', onClick: () => reconcileExternal(false) }, { label: 'Merge', onClick: () => reconcileExternal(true) }]} />
      )}
      {/* ── 상단 툴바 — 한 줄이다(build/BuilderToolbar.jsx). 홈(working 없음)에서도 그리고, 그때는 왼쪽만이다 ──
          팝오버(팀 고르기 · `⋯` · Add · 검증 표시)는 툴바 아래 본문으로 펼쳐지는데 본문에는 Run history · 대화 보기처럼 z-overlay 로 덮는 층이 있다.
          툴바 줄이 쌓임 맥락을 갖지 않으면 그 층이 팝오버를 가린다(이력을 보는 동안 팀 고르기가 안 눌렸다) - 줄 전체를 덮개 위(모달 아래)에 둔다. */}
      <div className="bg-bg relative z-popover">
        <BuilderToolbar
          team={working ? { id: working.meta.id, name: working.meta.name, unsaved: !workingListed } : null}
          teams={teamOptions}
          state={{ dirty, nodeCount, saving, historyOpen, canUndo, canRedo, withRun, running, runWhyNot, exportWhyNot, saveWhyNot: conditionProblem ? CONDITION_BLOCK : '' }}
          issues={valid && nodeCount > 0 && (valid.errors.length + valid.warnings.length) > 0 ? { errors: valid.errors, warnings: valid.warnings } : null}
          addMenu={{ onAdd: addBlock, onAddAgent: addAgentNode, onAddOrg: swarmTeam ? null : addOrgBlock, onAddFunction: swarmTeam ? null : addFunctionNode, openNonce: addMenuNonce,
            onClose: () => setAddFrom(null), onOpenAgents, agents: registry?.roster || [], orgOptions }}
          actions={{ done: goHome, pickTeam: loadStructure, newTeam: startNewTeam, save: () => doSave(), undo, redo, run: openRunSheet, stop: stopRun,
            addNode: openAddMenu, teamSettings: toggleTeamSettings, runHistory: () => setHistoryOpen((o) => !o), tidy: swarmTeam ? null : tidyUp, duplicate: duplicateTeam,
            saveAs: () => saveAs(), exportTeam, shortcuts: () => setShortcutsOpen(true) }} />
      </div>
      {/* 실패 알림 — 저장 · 멈춤 · 열기 · 가져오기 · 내보내기. 닫거나 다음 알림이 올 때까지 남는다. 성공 · 안내는 아래의 Toast 다 */}
      {errMsg && (
        <Notice surface="strip" tone="err" testId="build-error"
                title={hasEmail(errMsg) ? <PrivateInline text={errMsg} /> : errMsg}
                detail={msg.detail && msg.detail !== errMsg ? (hasEmail(msg.detail) ? <PrivateInline text={msg.detail} /> : msg.detail) : ''}
                onClose={dismissMsg}
                action={msg.openId && { label: 'Retry', onClick: () => loadStructure(msg.openId) }} />
      )}

      {/* ── 본문: 홈 | 캔버스 + 인스펙터 ── */}
      <div className="flex-1 min-h-0 flex relative">
        {/* 이력을 보는 동안 숨은 캔버스는 포커스를 받지 않으며 좌표·라이브 구독은 유지한다. */}
        <div className={`flex-1 min-w-0 min-h-0 flex ${historyOpen ? 'invisible' : ''}`}>
        {working && (<>
        <div className="flex-1 min-w-0 flex flex-col">
          {withRun && runA.status !== 'idle' && <RepositoryWarnings warnings={runA.warnings} structure={runA.runDetail?.structure || runA.events.find((e) => e.event === 'run_start')?.structure} />}
          {/* 스웜 팀의 지도는 제 띠를 가진다 — 같은 셈을 두 줄로 말하지 않는다 */}
          {withRun && runA.status !== 'idle' && !(swarmTeam && mapShown) && (
            <BuildProgress key={runA.runId} structure={working} events={runA.events} runDetail={runA.runDetail}
              runId={runA.runId} live={running} roster={registry?.roster || EMPTY_ROSTER}
              selectedNode={progressNode} onSelect={setProgressNode} onOpenRuns={onOpenRuns}
              status={sessionsShown || mapShown ? runStatus?.key || '' : ''} view={view} views={views} onView={pickView} />
          )}
          <div className="flex-1 min-h-0 relative">
            {swarmTeam && nodeCount > 0 ? !mapShown && (
              <SwarmPlan team={working} roster={registry?.roster || EMPTY_ROSTER} models={registry?.models} selected={selectedIds} errors={issueNodes.errs}
                header={<CanvasHeader structure={working} roster={registry?.roster || EMPTY_ROSTER} status={canvasHeader.status} />} onSelect={selectNode} onClear={clearSel} onSettings={openTeamSettings} onAdd={openAddMenu} onDelete={deleteNodes} />
            ) : <ExecutionView
              structure={working}
              fitOnResize
              roster={registry?.roster || EMPTY_ROSTER}
              onAddFrom={onAddFrom}
              onAddRepository={(id, kind) => setPickingRepository({ id, kind })}
              events={runA.events}
              runDetail={runA.runDetail}
              selectedIds={selectedIds}
              selectedEdge={selEdge != null ? 'e' + selEdge : null}
              onSelectNode={selectNode}
              onToggleNode={toggleNode}
              onSelectEdge={(eid) => selectEdge(parseInt(eid.slice(1), 10))}
              onPaneClick={clearSel}
              onDeleteNodes={deleteNodes}
              onCopyNodes={copyNodes}
              onDuplicateNodes={duplicateNodes}
              onBoxSelect={applyBoxSelection}
              onConnect={handleConnect}
              onMove={handleMove}
              layoutNonce={layoutNonce}
              posNonce={posNonce}
              issues={issueNodes}
              orgInfo={orgInfo}
              onDrill={openDrill}
              onAddNode={openAddMenu}
              header={canvasHeader}
              legend
            />}
            {mapShown && (
              <div className="absolute inset-0 z-overlay bg-bg">
                <SwarmView runId={runA.runId} events={runA.events} runDetail={runA.runDetail} live={running} roster={registry?.roster || EMPTY_ROSTER} models={registry?.models}
                  paused={!active} header={swarmTeam && <CanvasHeader structure={working} roster={registry?.roster || EMPTY_ROSTER} />} actions={swarmTeam && <>
                    <RunViews value={view} onChange={pickView} offered={views} />
                    {onOpenRuns && <Button variant="ghost" size="sm" onClick={() => onOpenRuns(runA.runId)}>Open in Runs <IconChevronRight size={14} /></Button>}
                  </>} />
              </div>
            )}
            {/* 대화는 캔버스 **위**에 얹는다 — ReactFlow 를 언마운트하지 않아 드래그 좌표·뷰포트가 그대로다(S3) */}
            {sessionsShown && (
              <div className="absolute inset-0 z-overlay bg-bg">
                <RunSessions structure={working} events={runA.events} runDetail={runA.runDetail} runId={runA.runId} live={running} roster={registry?.roster || EMPTY_ROSTER} />
              </div>
            )}
          </div>
          {/* 대화 보기에서는 승인도 마지막 답도 그 에이전트의 대화 안에 있다 */}
          {withRun && running && !sessionsShown && pendingApprovals.length > 0 && (
            <ApprovalsBar runId={runA.runId} items={pendingApprovals} onReview={setProgressNode}
              structure={runStructure(working, runA.events, runA.runDetail)} roster={registry?.roster || EMPTY_ROSTER} />
          )}
          {withRun && runA.runDetail && runA.runDetail.status !== 'running' && (
            // 결과가 없는 실행(멈춤 · 실패)은 빈 상자와 별점을 그리지 않는다(D769) - 요약도 할 말이 없으면 칸이 통째로 사라진다. 대화 보기에서는 요약만 선다
            <div className="border-t border-line p-4 max-h-[38%] overflow-y-auto bg-panel empty:hidden">
              <RunSummary run={runA.runDetail} />
              {!sessionsShown && runA.runDetail.final_output?.trim() && <>
                <div className="card p-3 bg-bg" data-testid="run-final-output"><Markdown>{runA.runDetail.final_output}</Markdown></div>
                {/* key=runId — 실행 전환 시 리마운트로 이전 실행의 별점/코멘트 오귀속 방지 */}
                <div className="mt-3"><RatingBar key={runA.runId} runId={runA.runId}
                  initial={runA.runDetail.rating} initialComment={runA.runDetail.rating_comment} /></div>
              </>}
            </div>
          )}
        </div>
        {/* 인스펙터 폭 - 360 에서 시작해 왼쪽 가장자리를 끌어 320 ~ 560(lib/inspectorWidth.js). 옛 고정 440 은 작은 창에서 캔버스를 눌렀고 긴 지시문에는 좁았다.
            고른 폭은 이 브라우저에만 남는다 - 끄는 동안은 화면 값만 바꾸고 놓을 때 한 번 쓴다. */}
        {/* ∇ Design 패널은 걷어냈다(D102) — ∇ 에게 구조를 대신 설계시키는 자리였다.
            Build 의 축이 "내 에이전트를 노드에 걸고 엣지로 잇는다"인 이상, 구조를 만드는
            주체가 사람이 아니게 되는 경로는 그 축을 무너뜨린다. 남은 것은 인스펙터 하나라
            세그먼트 탭도 같이 없앴다(선택지가 하나면 탭은 잡음이다). */}
        {panelOpen && (
        <div data-testid="inspector" style={{ width: inspectorWidth, maxWidth: decision ? '100%' : undefined }} className="relative shrink-0 border-l border-line bg-panel flex flex-col">
          <InspectorResize width={inspectorWidth} onChange={setInspectorWidth} onCommit={(w) => writeStored(INSPECTOR_WIDTH_KEY, String(w))} />
          <div className="flex-1 min-h-0 overflow-y-auto">
          {selEdge != null ? (
            <EdgeEditor key={'e' + selEdge} working={working} onChange={applyEdgeChange}
              edgeIndex={selEdge} onDeselect={clearSel} roster={registry?.roster || EMPTY_ROSTER}
              onSelectEdge={(i) => selectEdge(i)} onConditionProblem={setConditionProblem} />
          ) : decision ? (
            <DecisionInspector key={decision.tool + decision.version} decision={decision} onClose={clearSel} />
          ) : selectedIds.length === 1 ? (
            <NodeEditor key={'node-' + nodeEditorKey.current.n} working={working} onChange={applyChange} nodeId={selectedIds[0]}
              registry={registry} refreshRegistry={refreshRegistry} runDetail={runA.runDetail}
              runEvents={runA.events} runId={runA.runId} runLive={running}
              structures={structures} onOpenOrg={loadStructure}
              onDeselect={clearSel} onPickFinal={() => { finalPicked.current = true }}
              onRename={renameSelected} onEditAgent={onOpenAgent} />
          ) : selectedIds.length > 1 ? (
            <MultiSelectPanel ids={selectedIds} nodes={working.graph.nodes.filter((n) => selectedIds.includes(n.id))}
              roster={registry?.roster || EMPTY_ROSTER} onCopy={() => copyNodes(selectedIds)}
              onDelete={() => deleteNodes(selectedIds)} onClear={clearSel}
              onAlign={alignNodes} onDistribute={distributeNodes} />
          ) : (
            <StructurePanel working={working} onChange={setWorking} onClose={() => setConfigOpen(false)}
              roster={registry?.roster || EMPTY_ROSTER} onPickFinal={() => { finalPicked.current = true }} />
          )}
          </div>
        </div>
        )}
        </>)}
        </div>
        {withRun && working && historyOpen && (
          <div id="build-run-history" data-testid="build-run-history" role="region" aria-label="Team run history"
            className="absolute inset-0 z-overlay bg-bg flex flex-col">
            <div className="px-5 py-2 flex items-center gap-2 text-sm">
              <span className="text-dim">Run history</span>
              <button onClick={() => setHistoryOpen(false)} className="btn-ghost ml-auto shrink-0">Back to canvas</button>
            </div>
            <div className="flex-1 min-h-0">
              <Runs key={workingId} active={active} teamId={workingId} teamName={displayName(working.meta.name)} />
            </div>
          </div>
        )}
      </div>
      {drill && (
        <OrgDrilldown blockId={drill.blockId} orgRef={drill.orgRef}
          roster={registry?.roster || EMPTY_ROSTER}
          events={runA.events} runDetail={runA.runDetail} onClose={() => setDrill(null)} />
      )}
      {sheetOpen && working && (
        <RunSheet working={working} agentBy={agentBy} query={query} setQuery={setQuery}
          workspace={workspace} setWorkspace={(p) => { setWorkspace(p); setWsWarn(false) }} wsWarn={wsWarn}
          permission={permission} setPermission={setPermission}
          runWhyNot={runWhyNot} onRun={runSingle} onClose={closeSheet}
          starting={starting} error={runErr} />
      )}
      {shortcutsOpen && <ShortcutsDialog onClose={() => setShortcutsOpen(false)} />}
      {/* 성공 · 안내 알림 - 공용 Toast(아래 가운데, 6초). key 가 바뀌면 새로 서서 타이머가 처음부터 돈다. 오류는 툴바 아래 줄이다 */}
      {msg?.tone === 'ok' && <Toast key={msg.seq} message={msg.text} onClose={() => setMsg((m) => (m?.seq === msg.seq ? null : m))} />}
      {askEl}
      {pickerNode && pickingRepository.kind === 'skill' && <SkillPickerDialog title="Add skill" attached={pickerNode.skills || []} max={3} onClose={() => setPickingRepository(null)} onPick={pickedRepository} />}
      {pickerNode && pickingRepository.kind === 'eval' && <RepositoryPicker kind="eval" attached={pickerNode.evals || []} onClose={() => setPickingRepository(null)} onPick={pickedRepository} />}
    </div>
  )
}

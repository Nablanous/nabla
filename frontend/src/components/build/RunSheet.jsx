// Run 시트 — 과제 · 작업 폴더 · 권한을 받아 팀을 돌린다(D118 R1 — StructureEditor 에서 옮겼다).
import { useEffect, useRef, useState } from 'react'
import FolderPicker, { folderName } from '../FolderPicker.jsx'
import { IconPlay, IconFolder } from '../icons.jsx'
import InfoTip from '../InfoTip.jsx'
import Modal, { ModalHeader } from '../Modal.jsx'
import ActivityIndicator from '../ActivityIndicator.jsx'
import BillingAsk from '../BillingAsk.jsx'
import ErrorLine from '../ErrorLine.jsx'
import OpenInboxLink from '../inbox/OpenInboxLink.jsx'
import { displayName } from '../../lib/format.js'
import { tip } from '../../lib/inspectorTips.js'
import { editsOnlyLine } from '../../lib/nodeFamily.js'
import { withShortcut } from '../../lib/shortcuts.js'
import { isCostApprovalText } from '../../lib/spend.js'
import { studioError } from '../../lib/studioError.js'

// ── Run 시트(S2) — 툴바 Run 이 연다. 과제 · 작업 폴더(FolderPicker, Chat 과 같은 컴포넌트) · 권한을 받아
// runSingle 을 부른다. 옛 `Test` 행이 늘 차지하던 자리를 필요할 때만 여는 창으로 바꾼 것.
// z-popover — 안에서 여는 FolderPicker(z-modal)·AskBox(z-dialog) 가 위에 온다. 껍데기는 공용 Modal 이고, Esc 는
// useEscape 스택이 맨 위 것만 닫는다(안에서 연 FolderPicker 가 스택 위에 서므로 그쪽 Esc 가 먼저 먹는다).
// 스펙이 배경을 `run-sheet`, 대화상자를 `Run team` 으로 찾는다.
// starting — 실행 요청이 서버에서 돌아오기 전. 그동안 Run 은 눌리지 않는다(두 번 누르면 run 이 둘 생겼다 — 실제 에이전트면 비용도 두 배).
// error — 실행을 못 띄운 오류(Error 나 글). 시트 안에 남는다 — 옛 판은 시트 뒤 툴바에 2.5초 떴다 사라졌다.
//   보이는 것은 한 줄(`Couldn't start the run`)이고 서버 원문은 `Details` 안에 있다(C6). 비용 승인을 기다리는 시작(Nebula N1b-1)은 실패가 아니라 멈춤이라
//   서버 문장을 그대로 보이고 Inbox 로 가는 단추가 붙는다 - 아무것도 시작하지 않았고, 승인한 뒤 Run 을 다시 누른다.
//   과금을 몰라 멈춘 시작(D863)은 그 앱마다 묻는 줄이 오류 대신 서고, 다 답하면 그대로 시작한다.
// 팀의 작업 폴더가 정해져 있지 않으면(none) 임시 폴더에서 돈다 - 폴더를 고르는 길은 Team settings 의 Working folder 이고 ⓘ 가 그렇게 말한다.
// 단추 줄에는 키 안내 글이 없다 - 실행 키(⌘↵ · Ctrl+Enter)는 Run 의 툴팁이 말하고, Esc 는 Cancel 과 같다.

/** `Full` 을 골라도 파일만 고치는 에이전트가 있으면 그렇다고 말한다(D111) - 말하지 않으면 시험을 돌리지 못한 답을 받고서야 안다. ⓘ 는 마지막 낱말에 붙어 혼자 다음 줄로
 *  떨어지지 않는다 */
function EditsOnly({ line }) {
  const last = line.lastIndexOf(' ') + 1
  return line && <p className="text-xs text-dim" data-testid="run-edits-only">
    {line.slice(0, last)}<span className="whitespace-nowrap">{line.slice(last)}<InfoTip label="Own settings" className="ml-1" text={tip('run.own_settings')} /></span>
  </p>
}

export function RunSheet({ working, agentBy, query, setQuery, workspace, setWorkspace, wsWarn, permission, setPermission, runWhyNot, onRun, onClose,
                           starting = false, error = '', savedVersion = false }) {
  const [pickerOpen, setPickerOpen] = useState(false)
  const areaRef = useRef(null)
  useEffect(() => { areaRef.current?.focus() }, [])
  const wsPolicy = (working.policy || {}).workspace || 'none'
  const canRun = !runWhyNot && !!query.trim() && !starting
  const why = runWhyNot || (query.trim() ? (starting ? 'Starting the run' : '') : 'Describe the task first')
  const message = error?.message ?? error
  const failure = error && !isCostApprovalText(message) ? studioError(error, { doing: 'start the run' }) : null
  const [answered, setAnswered] = useState([])
  const asks = (error?.body?.ask || []).filter((ask) => !answered.includes(ask.agent_id))
  const billed = (id) => {
    if (asks.length === 1) { setAnswered([]); onRun() } else setAnswered((ids) => [...ids, id])
  }
  return (
    <>
    <Modal onClose={onClose} label="Run team" z="z-popover" testId="run-sheet" size="md" padded className="max-w-[92vw] space-y-3">
      <ModalHeader title={`Run ${displayName(working.meta.name)}`} onClose={onClose} className="mb-0" />
      {savedVersion && <p className="text-xs text-mut">Runs the saved version</p>}
      <textarea ref={areaRef} value={query} onChange={(e) => setQuery(e.target.value)}
        placeholder="Describe the task for this team" aria-label="Task" rows={4}
        className="input w-full resize-y leading-relaxed"
        onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && canRun) { e.preventDefault(); onRun() } }} />
      {/* 작업 폴더 — policy.workspace 가 none 이면 서버가 임시 폴더를 쓰므로 고를 것이 없다. 칩은 폴더 이름만 보이고 전체 경로는 툴팁이다 */}
      {wsPolicy !== 'none' ? (
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-xs text-mut">Working folder</span>
          {wsPolicy === 'required' && <span className="text-xs text-dim">required</span>}
          <button onClick={() => setPickerOpen(true)}
            className={`chip-button gap-1.5 max-w-[280px] ${workspace ? 'text-ink' : ''}`}
            title={workspace ? `${workspace} — click to change` : 'No folder yet — click to choose a Git folder'}>
            <IconFolder size={12} className="shrink-0" />
            <span className="truncate">{workspace ? folderName(workspace) : 'Choose folder'}</span>
          </button>
          {wsWarn && <span className="text-xs text-err" role="alert">This team requires a working folder</span>}
        </div>
      ) : (
        <div className="text-xs text-dim">Runs in a temporary folder<InfoTip label="Temporary folder" className="ml-1" text={tip('run.temp_folder')} /></div>
      )}
      {/* run 권한 — 노드의 Permission 이 비어 있으면 이것을 따른다 */}
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-xs text-mut">Permission<InfoTip label="Permission" className="ml-1" text={tip('run.permission')} /></span>
        <select value={permission} onChange={(e) => setPermission(e.target.value)}
          className="input w-56" aria-label="Permission">
          <option value="full">Full — run commands</option>
          <option value="edits">Edits — files only</option>
          <option value="plan">Plan — read only</option>
          <option value="research">Research — read only, delivers findings</option>
        </select>
      </div>
      {permission === 'full' && <EditsOnly line={editsOnlyLine(working.graph?.nodes, agentBy)} />}
      {asks.length > 0 && <div className="card divide-y divide-line">{asks.map((ask) => <BillingAsk key={ask.agent_id} ask={ask} onAnswered={billed} />)}</div>}
      {error && !asks.length && (failure
        ? <ErrorLine testId="run-error" textTestId="run-error-text" text={failure.line} raw={failure.detail} />
        : <ErrorLine testId="run-error" textTestId="run-error-text" text={message} extra={<OpenInboxLink className="ml-2" />} />)}
      <div className="flex items-center gap-2 justify-end pt-1">
        {starting && <ActivityIndicator label="Starting" className="text-xs text-dim" live />}
        <button onClick={onClose} className="btn-secondary">Cancel</button>
        <button onClick={onRun} disabled={!canRun} aria-busy={starting} className="btn-primary"
          title={why || withShortcut('Run', 'mod+enter')}>
          <IconPlay size={12} /> Run
        </button>
      </div>
    </Modal>
    {pickerOpen && (
      <FolderPicker value={workspace}
        onSelect={(p) => { setWorkspace(p); setPickerOpen(false) }}
        onClose={() => setPickerOpen(false)} />
    )}
    </>
  )
}

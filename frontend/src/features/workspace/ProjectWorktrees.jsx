// 프로젝트의 Worktrees 칸(D766 - 방의 ⋯ 이 옆 칸에 연다) - 이 프로젝트의 체크아웃(lib/projects.js 의 projectCheckouts): 등록된 클론(`Main checkout`)과 그 레포의 git worktree.
// worktree 는 Nabla 가 만든 것(WP09)과 git 이 아는 바깥 것(orca 같은 도구가 만든 것)을 함께 보인다 - 바깥 것은 이 화면이 만들거나 지우지 않는다.
// 줄은 가지의 이름으로 선다 - 폴더의 이름은 가지가 말하지 않은 것일 때만 곁에 서고(`folderBeside`), 온 이름은 툴팁이 든다.
// 줄마다 `Copy path` 가 경로를 클립보드로 낸다 - 경로는 화면에 그리지 않는다. 그 폴더로 Nabla 의 새 대화를 열던 `New chat` 은 Nabla 의 채팅 화면과 함께 걷었다(D654 -
// 채팅 엔진에 폴더를 넘기는 길이 없다).
// 상태 낱말은 그 폴더에서 연 대화들(Chats 와 같은 귀속 - `chatStates`)과, Nabla 가 만든 worktree 면 세션 상태(WP22)의 롤업 가운데 가장 급한 것이다. 바깥 worktree 는
// 세션 상태가 모르는 id(`external_…`)라 롤업을 쓰지 않는다. 규칙은 Chats 와 같다(sessionRowDot, D530 - 볼 일이 있는 상태에만 선다). 점 없이 낱말로 선다(D786).
// 지우기(WP21): Nabla 가 만든 worktree 줄에만 휴지통 단추가 선다(등록된 클론 · 바깥 worktree 에는 없다). 확인 창이 지울 폴더 이름과 브랜치를 보이고
// `DELETE /api/worktrees/{id}` 를 보낸다. 잃을 것이 있어 서버가 거절하면(커밋 안 한 변경 · 원격에 없는 커밋 · 쓰는 중 · 폴더 링크) 그 문장을 창 안에 그대로 둔다.
// 큰 무시 폴더를 지우느라 오래 걸리면 창을 닫아도 요청은 끝까지 가고, 그 끝은 목록 위의 한 줄이 알린다. 지운 뒤에는 목록을 다시 읽는다(`onRetry`).
import { useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import IconButton from '../../components/IconButton.jsx'
import StateWord from '../../components/StateWord.jsx'
import { IconTrash } from '../../components/icons.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { folderBeside } from '../../lib/projectSessions.js'
import { mostUrgentState, sessionRowDot, worktreeOf } from '../session-state/index.js'
import CopyPathButton from './CopyPathButton.jsx'

const NO_STATES = []
const NO_IDS = []

const rowName = (checkout) => (checkout.main ? checkout.name : checkout.branch || checkout.name)
// Nabla 가 만든 worktree 만 지운다 - 서버도 클론과 `external_` 줄은 거절한다
const removable = (checkout) => !checkout.main && checkout.managed && !!checkout.worktreeId && !checkout.worktreeId.startsWith('external_')

// 창의 안내 한 줄 - 폴더가 이미 없으면 기록과 브랜치만 걷히고, 브랜치가 없는 worktree(detached)는 브랜치를 지우지 않는다
function removeHint(checkout) {
  if (checkout.missing) {
    return checkout.branch ? 'The folder is already gone. Deletes the local branch; the remote branch stays.' : 'The folder is already gone.'
  }
  return checkout.branch ? 'Deletes the folder with its ignored files and the local branch. The remote branch stays.'
    : 'Deletes the folder with its ignored files.'
}

function RemoveDialog({ checkout, busy, error, onConfirm, onClose }) {
  const action = checkout.branch ? 'Remove worktree and branch' : 'Remove worktree'
  return (
    <Modal onClose={onClose} label="Remove worktree" size="sm" padded boxTestId="worktree-remove-dialog">
      <ModalHeader title="Remove worktree" onClose={onClose} />
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
        <dt className="text-mut">Folder</dt>
        <dd className="truncate text-ink" title={checkout.name} data-testid="worktree-remove-folder">{checkout.name}</dd>
        <dt className="text-mut">Branch</dt>
        <dd className="truncate text-ink" title={checkout.branch || undefined} data-testid="worktree-remove-branch">{checkout.branch || 'None (detached)'}</dd>
      </dl>
      <p className="mt-3 text-xs text-dim">{removeHint(checkout)}</p>
      {error && <p role="alert" className="mt-3 text-sm text-err" data-testid="worktree-remove-error">{error}</p>}
      <ModalActions>
        <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
        <button type="button" className="btn-danger btn-lg" onClick={onConfirm} disabled={busy} aria-busy={busy || undefined}
          data-testid="worktree-remove-confirm">
          {busy ? 'Removing…' : action}
        </button>
      </ModalActions>
    </Modal>
  )
}

// 사람이 볼 일이 있는 상태(기다림 · 실패 · 멈춤)만 `{tone, label}` 로 나온다
function stateOf(checkout, states, snapshot) {
  const rolled = checkout.managed && checkout.worktreeId ? worktreeOf(snapshot, checkout.worktreeId) : null
  const state = mostUrgentState([...states, rolled ? rolled.state : null])
  return sessionRowDot(state ? { state } : null)
}

// `state` 는 사람이 볼 일이 있는 상태일 때만 있다 - 이름 뒤에 낱말로 선다
function CheckoutRow({ checkout, state, slot, busy, onRemove }) {
  const name = rowName(checkout)
  const folder = folderBeside(checkout.name, checkout.branch)
  return (
    <li data-testid="project-worktree-row" data-main={checkout.main ? 'true' : 'false'} className="px-4 py-2.5 flex items-center gap-3 min-w-0">
      <span className="min-w-0 flex-1 flex items-center gap-2">
        <span className="truncate text-sm text-ink font-medium" title={checkout.branch && checkout.branch !== checkout.name ? `${name} in ${checkout.name}` : name}>{name}</span>
        {checkout.main && <span className="chip shrink-0">Main checkout</span>}
        {folder && <span className="truncate text-xs text-dim" title={checkout.name}>{folder}</span>}
        {state && <StateWord tone={state.tone} className="shrink-0" data-testid="project-worktree-state">{state.label}</StateWord>}
        {checkout.missing && <span className="chip chip-warn shrink-0" title="The folder is gone">Missing</span>}
        {checkout.state === 'setup_failed' && <span className="chip chip-err shrink-0" title="Its setup commands did not finish">Setup failed</span>}
      </span>
      <CopyPathButton path={checkout.path} testId="project-worktree-copy" label={`Copy path of ${name}`} />
      {/* 지울 수 없는 줄도 같은 폭을 비워 둔다 - 그래야 줄마다 Copy path 가 한 세로줄에 선다 */}
      {removable(checkout) ? (
        <IconButton label={`Remove ${name}`} title={busy ? 'Removing…' : checkout.branch ? 'Remove worktree and branch' : 'Remove worktree'}
          icon={IconTrash} size={15} danger disabled={busy} aria-busy={busy || undefined} onClick={() => onRemove(checkout)}
          data-testid="project-worktree-remove" />
      ) : slot && <span className="w-7 shrink-0" aria-hidden="true" />}
    </li>
  )
}

export default function ProjectWorktrees({ checkouts, chatStates = null, loading = false, error = '', onRetry, snapshot }) {
  const [asking, setAsking] = useState(null)       // 확인 창 { checkout, error }
  const [removing, setRemoving] = useState(NO_IDS) // 보내 놓고 답을 기다리는 지우기의 worktree id
  const [notice, setNotice] = useState(null)       // 끝난 지우기의 한 줄 { failed, text }
  const shown = useRef('')                         // 지금 확인 창에 선 worktree id - 답이 왔을 때 창에 둘지 목록 위에 둘지 가른다
  const slot = checkouts.some(removable)

  const ask = (checkout) => { shown.current = checkout.worktreeId; setNotice(null); setAsking({ checkout, error: '' }) }
  const close = () => { shown.current = ''; setAsking(null) }
  const remove = async (checkout) => {
    const id = checkout.worktreeId
    const name = rowName(checkout)
    setRemoving((ids) => [...ids, id])
    setAsking((a) => (a && a.checkout.worktreeId === id ? { ...a, error: '' } : a))
    try {
      const out = await api.removeWorktree(id)
      const warnings = (Array.isArray(out && out.warnings) ? out.warnings : []).filter((w) => typeof w === 'string' && w.trim())
      if (shown.current === id) close()
      setNotice({ failed: false, text: warnings.length ? `Removed ${name} — ${warnings.join('; ')}` : `Removed ${name}` })
      if (onRetry) onRetry()
    } catch (e) {
      // 서버의 거절 문장 그대로 - 창이 떠 있으면 창 안에, 닫았으면 목록 위에. 이미 없는 worktree(404)면 목록을 다시 읽는다
      const reason = (e && e.message) || String(e)
      if (shown.current === id) setAsking((a) => (a && a.checkout.worktreeId === id ? { ...a, error: reason } : a))
      else setNotice({ failed: true, text: `Could not remove ${name} — ${reason}` })
      if (e && e.status === 404 && onRetry) onRetry()
    } finally {
      setRemoving((ids) => ids.filter((x) => x !== id))
    }
  }

  return (
    <div className="space-y-3">
      {error && <ErrorState title="Couldn't load worktrees" detail={error} onRetry={onRetry} testId="project-worktrees-error" />}
      {notice && (
        <div role={notice.failed ? 'alert' : 'status'} className={`text-sm ${notice.failed ? 'text-err' : 'text-mut'}`} data-testid="project-worktrees-notice">
          {notice.text}
        </div>
      )}
      <ul aria-label="Checkouts of this project" data-testid="project-worktrees" className="card divide-y divide-line overflow-hidden">
        {checkouts.map((c) => (
          <CheckoutRow key={c.key} checkout={c} state={stateOf(c, (chatStates && chatStates.get(c.key)) || NO_STATES, snapshot)}
            slot={slot} busy={removing.includes(c.worktreeId)} onRemove={ask} />
        ))}
      </ul>
      {loading && <ActivityIndicator label="Looking for worktrees" className="text-sm text-dim" live />}
      {asking && (
        <RemoveDialog checkout={asking.checkout} busy={removing.includes(asking.checkout.worktreeId)} error={asking.error}
          onConfirm={() => remove(asking.checkout)} onClose={close} />
      )}
    </div>
  )
}

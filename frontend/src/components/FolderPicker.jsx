// 작업 폴더 고르기 — Chat 의 폴더 버튼이 여는 모달(2026-09-04).
//
// 브라우저 앱은 로컬 경로를 손에 넣을 길이 없다(File System Access API 는 핸들만 준다).
// 그래서 서버가 목록을 준다(`/api/folders`, backend/folders.py). 왼쪽은 지름길(최근 run 의 폴더 ·
// 등록한 프로젝트), 오른쪽은 브라우저(경로줄 · 하위 폴더 · 새 폴더). 고르는 단위는 **지금
// 열린 폴더**다 — 항목을 누르면 들어가고, 아래 'Use this folder' 가 그것을 고른다.
//
// git 이 아니면 못 고른다 — 실행 쪽(`workspace.validate_workspace_path`)이 거부하므로 여기서 먼저
// 'Initialize git here' 를 내민다. 새 폴더는 만들면서 git init 까지 하고 바로 고른다. 이 PC 에 Git 이 없으면 그 단추 대신 받는 곳이 서고, 돌아오면 다시 읽는다.
//
// Add project 창(WP11)이 같은 창을 다른 말로 다시 쓴다 — 제목 · 안내 글(`title` · `hint`)을 바꾸고, 클론을 받을 자리의 부모 폴더처럼 git 이
// 아니어도 되는 고르기는 `requireGit={false}`(어느 폴더든 고르고 홈도 된다 · git init 없음), 스크래치가 뜻이 없는 고르기는 `allowScratch={false}` 다.
// 기본값은 위 동작 그대로다(Chat 의 작업 폴더 고르기).
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { IconFolder, IconPlus, IconRefresh, IconChevronRight, IconArrowUp } from './icons.jsx'
import Modal, { ModalHeader } from './Modal.jsx'
import IconButton from './IconButton.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import { GetGit, useReturn } from './GitMissing.jsx'
import Notice from './Notice.jsx'

/** 경로의 마지막 조각 — 버튼 라벨용. 구분자는 양쪽 다 받는다(Windows · POSIX · UNC). */
export const folderName = (p) => {
  const s = String(p || '').replace(/[\\/]+$/, '')
  const i = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\'))
  return (i >= 0 ? s.slice(i + 1) : s) || s
}

// 경로 → 빵부스러기. 'C:\Users\x' → [C:\, Users, x] · '/home/x' → [/, home, x] ·
// '\\wsl.localhost\U\home' → [\\wsl.localhost\U, home]
function crumbs(path) {
  const s = String(path || '')
  if (s.startsWith('\\\\')) {                       // UNC — 서버\공유 가 뿌리
    const parts = s.slice(2).split('\\').filter(Boolean)
    const root = '\\\\' + parts.slice(0, 2).join('\\')
    const out = [{ label: root, path: root }]
    let acc = root
    for (const seg of parts.slice(2)) { acc += '\\' + seg; out.push({ label: seg, path: acc }) }
    return out
  }
  const sep = s.includes('\\') ? '\\' : '/'
  const out = []
  let acc = ''
  s.split(sep).forEach((seg, i) => {
    if (i === 0) {
      acc = seg === '' ? sep : seg + sep           // '' = POSIX 루트, 'C:' = 드라이브
      out.push({ label: seg === '' ? '/' : seg + sep, path: acc })
    } else if (seg) {
      acc = acc.endsWith(sep) ? acc + seg : acc + sep + seg
      out.push({ label: seg, path: acc })
    }
  })
  return out
}

export default function FolderPicker({ value = '', onSelect, onClose, title = 'Choose a working folder',
  hint = 'The agent reads and edits files here. It has to be a git repository.', requireGit = true, allowScratch = true }) {
  const [dir, setDir] = useState(null)          // /api/folders 응답 — 지금 열린 폴더
  const [pathDraft, setPathDraft] = useState('')
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(false)
  const [showHidden, setShowHidden] = useState(false)
  const [recent, setRecent] = useState(null)    // null = 로딩
  const [projects, setProjects] = useState(null)
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [busy, setBusy] = useState(false)
  const nameRef = useRef(null)
  const hiddenRef = useRef(showHidden)
  const seqRef = useRef(0)                       // 마지막으로 보낸 목록 요청의 번호
  const dirtyRef = useRef(false)                 // 입력을 시작하려는 순간부터 늦은 응답이 경로줄을 덮지 않게
  // 새 폴더 이름을 치는 중의 Esc 는 그 행만 닫는다 — 창까지 닫으면 입력이 날아간다(Modal 의 onEscape)

  // 목록 요청은 겹친다 — 창이 뜨자마자 홈을 읽는 사이에 사람이 경로를 쳐 넣으면 홈 응답이
  // 나중에 도착해 그것을 덮어썼다(Playwright 실측). 마지막 요청의 응답만 받는다.
  // 경로줄도 같은 이유로 지킨다 — 클릭으로 옮기면 따라가고, 치는 중이면 그대로 둔다.
  const go = async (p, { typed = false } = {}) => {
    if (!typed) dirtyRef.current = false
    const my = ++seqRef.current
    setLoading(true); setErr('')
    try {
      const d = await api.folders(p, hiddenRef.current)
      if (my !== seqRef.current) return
      setDir(d); setCreating(false)
      if (typed || !dirtyRef.current) { setPathDraft(d.path); dirtyRef.current = false }
    } catch (e) {
      if (my === seqRef.current) setErr(e.message)
    } finally { if (my === seqRef.current) setLoading(false) }
  }
  useEffect(() => { go(value || '') }, [])  // eslint-disable-line — 처음엔 지금 값(없으면 홈)
  useEffect(() => {
    api.recentFolders().then(setRecent).catch(() => setRecent([]))
    api.knownProjects().then(setProjects).catch(() => setProjects([]))
  }, [])
  useEffect(() => { if (creating) nameRef.current?.focus() }, [creating])

  const toggleHidden = () => {
    hiddenRef.current = !showHidden
    setShowHidden(!showHidden)
    if (dir) go(dir.path)
  }

  const create = async () => {
    const n = newName.trim()
    if (!n || !dir) return
    setBusy(true); setErr('')
    try {
      // git 을 요구하지 않는 고르기는 git init 없이 만들고 바로 고른다(받을 자리의 부모 폴더)
      const res = await api.createFolder(dir.path, n, requireGit)
      if (requireGit && (res.warning || !res.is_git)) {
        // 폴더는 생겼는데 git init 이 안 됐다 — 고르지 않고 들어가서 사유를 보여 준다
        await go(res.path)
        setErr(res.warning || 'The folder was created without Git')
        return
      }
      onSelect(res.path)
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  const initGit = async () => {
    if (!dir) return
    setBusy(true); setErr('')
    try { await api.gitInitFolder(dir.path); await go(dir.path) }
    catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  const gitMissing = requireGit && dir?.git_ready === false
  useReturn(gitMissing, () => go(dir.path))
  const canUse = requireGit ? !!dir && dir.is_git && dir.selectable && !gitMissing : !!dir
  const whyNot = !requireGit || !dir ? '' : gitMissing ? "Git isn't installed" : !dir.selectable ? 'Pick a project folder, not the home or root directory'
    : !dir.is_git ? 'Not a git repository yet' : ''
  const isLast = (i, arr) => i === arr.length - 1

  return (
    // 껍데기는 공용 Modal(Esc·포커스·Tab 가두기). 스펙이 대화상자를 `folder-picker` 로 찾는다 — testid 는 상자에 둔다.
    <Modal onClose={onClose} onEscape={() => (creating ? setCreating(false) : onClose())} label={title}
      boxTestId="folder-picker" className="w-[860px] max-w-[94vw] h-[min(600px,88vh)] overflow-hidden flex flex-col">
      <ModalHeader flush title={title} onClose={onClose}>
        {hint && <span className="min-w-0 max-w-[60%] truncate text-xs text-dim" title={hint}>{hint}</span>}
      </ModalHeader>

      <div className="flex-1 min-h-0 flex">
        {/* 왼쪽 — 지름길 */}
        <div className="w-[250px] shrink-0 border-r border-line overflow-y-auto p-3">
          <Shortcuts title="Recent" rows={recent} empty="No runs with a folder yet" onPick={go} current={dir?.path} />
          <Shortcuts title="Projects" rows={projects} empty="No projects registered yet"
            onPick={go} current={dir?.path} />
        </div>

        {/* 오른쪽 — 브라우저 */}
        <div className="flex-1 min-w-0 flex flex-col">
          <div className="px-3 pt-3 pb-2 flex items-center gap-1.5">
            <button onClick={() => dir?.parent && go(dir.parent)} disabled={!dir?.parent || loading}
              className="btn-secondary btn-sm whitespace-nowrap" title="Parent folder"><IconArrowUp size={11} /> Up</button>
            <input value={pathDraft} onChange={(e) => { setPathDraft(e.target.value); dirtyRef.current = true }}
              onFocus={() => { dirtyRef.current = true }}
              onKeyDown={(e) => { if (e.key === 'Enter') go(pathDraft, { typed: true }) }}
              className="input flex-1 py-1 text-sm font-mono" placeholder="Type or paste a path and press Enter"
              aria-label="Folder path" />
            <IconButton bare onClick={() => dir && go(dir.path)} disabled={loading} className="btn-secondary btn-sm"
              label="Refresh" icon={IconRefresh} size={12} />
            <button onClick={toggleHidden} aria-pressed={showHidden} className="chip-button"
              title="Show hidden folders">
              Show hidden
            </button>
          </div>
          {dir && (
            <nav aria-label="Breadcrumb" className="px-3 pb-1.5 flex items-center gap-1 flex-wrap text-xs font-mono">
              {dir.parent === null && (dir.roots || []).length > 1 && (
                <select value={dir.path} onChange={(e) => go(e.target.value)}
                  className="input py-0 px-1 w-auto text-xs" aria-label="Drive">
                  {dir.roots.map((r) => <option key={r} value={r}>{r}</option>)}
                </select>
              )}
              {/* 지금 폴더(마지막 조각)는 버튼이 아니라 현재 위치 표시다 — 옛 판의 비활성 버튼은 같은 이름의 하위 폴더
                  항목과 접근 이름이 겹쳤다(worktree 폴더 이름이 `frontend` 일 때 스펙이 둘을 잡았다). */}
              {crumbs(dir.path).map((c, i, arr) => (
                <span key={c.path} className="flex items-center gap-1">
                  {i > 0 && <IconChevronRight size={11} className="text-dim" />}
                  {isLast(i, arr)
                    ? <span className="text-ink font-medium" aria-current="location">{c.label}</span>
                    : <button onClick={() => go(c.path)} className="text-mut hover:text-ink">{c.label}</button>}
                </span>
              ))}
            </nav>
          )}
          {err && <Notice surface="strip" tone="err" title={err} />}

          <div className="flex-1 min-h-0 overflow-y-auto">
            {creating && dir && (
              <div className="px-3 py-2 flex items-center gap-2 bg-panel2">
                <IconFolder size={13} className="text-mut shrink-0" />
                <input ref={nameRef} value={newName} onChange={(e) => setNewName(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') create() }}
                  className="input flex-1 py-1 text-sm" placeholder="New folder name" aria-label="New folder name" />
                <button onClick={create} disabled={busy || !newName.trim()} className="btn-primary btn-sm whitespace-nowrap"
                  title={requireGit ? 'Create the folder, run git init, and use it' : 'Create the folder and use it'}>Create & use</button>
                <button onClick={() => setCreating(false)} className="btn-secondary btn-sm">Cancel</button>
              </div>
            )}
            {loading && !dir && <div className="p-4 text-dim text-sm"><ActivityIndicator label="Loading" live /></div>}
            {dir && dir.entries.length === 0 && !creating && (
              <div className="p-4 text-dim text-xs">No subfolders here.</div>
            )}
            {dir && dir.entries.map((e) => (
              <button key={e.path} onClick={() => go(e.path)} disabled={loading}
                className="w-full text-left px-3 py-1.5 flex items-center gap-2 hover:bg-hover text-xs">
                <IconFolder size={13} className={e.is_git ? 'text-ink shrink-0' : 'text-dim shrink-0'} />
                <span className="truncate text-ink font-mono" title={e.name}>{e.name}</span>
                {e.is_git && <span className="chip">git</span>}
              </button>
            ))}
          </div>

          <div className="px-3 py-2.5 border-t border-line bg-panel flex items-center gap-2 flex-wrap">
            <button onClick={() => setCreating(true)} disabled={!dir || creating}
              className="btn-secondary btn-sm flex items-center gap-1 whitespace-nowrap">
              <IconPlus size={11} /> New folder
            </button>
            {allowScratch && (
              <button onClick={() => onSelect('')} className="text-xs text-dim hover:text-ink whitespace-nowrap"
                title="No folder — the agent runs in a temporary scratch folder">
                Use scratch instead
              </button>
            )}
            <div className="flex-1" />
            {gitMissing && <GetGit className="btn-secondary btn-sm whitespace-nowrap" />}
            {requireGit && !gitMissing && dir && !dir.is_git && dir.selectable && (
              <button onClick={initGit} disabled={busy} className="btn-secondary btn-sm whitespace-nowrap"
                title="Run git init here so this folder can be used">
                Initialize git here
              </button>
            )}
            {whyNot && <span className="text-xs text-mut">{whyNot}</span>}
            <button onClick={() => canUse && onSelect(dir.path)} disabled={!canUse}
              className="btn-secondary btn-sm whitespace-nowrap">
              Use this folder
            </button>
          </div>
        </div>
      </div>
    </Modal>
  )
}

// 지름길 목록 한 묶음 — 최근 run 의 폴더 · 등록한 프로젝트. 없어진 폴더와 WSL 경로는 죽은 항목으로 두고 이유를 툴팁에.
function Shortcuts({ title, rows, empty, onPick, current }) {
  return (
    <div className="mb-3">
      <div className="group-label mb-1">{title}</div>
      {rows === null && <ActivityIndicator label="Loading" className="text-xs text-dim" />}
      {rows && rows.length === 0 && <div className="text-xs text-dim">{empty}</div>}
      {rows && rows.map((r) => {
        const off = r.exists === false || !!r.wsl
        const why = r.wsl ? 'WSL path — this runner cannot work inside WSL paths yet'
          : r.exists === false ? 'Folder no longer exists' : r.path
        const tip = r.name && !String(why).includes(r.name) ? `${r.name} · ${why}` : why
        return (
          <button key={r.path} onClick={() => !off && onPick(r.path)} disabled={off} title={tip}
            className={`w-full text-left px-2 py-1 rounded flex items-center gap-1.5 text-xs ${
              off ? 'text-dim opacity-50 cursor-not-allowed' : current === r.path ? 'bg-hover text-head' : 'text-mut hover:bg-hover hover:text-ink'}`}>
            <IconFolder size={12} className="shrink-0" />
            <span className="truncate font-mono" title={tip}>{r.name}</span>
            {r.wsl && <span className="chip ml-auto">wsl</span>}
          </button>
        )
      })}
    </div>
  )
}

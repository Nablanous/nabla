// Repository 의 왼쪽 목록(D611, owner t2064u) - 번들은 폴더, 스킬 · 평가는 파일이다. Skills 와 Evals 가 같은 부품을 쓴다.
// 줄은 Studio 의 다른 도서관과 같은 두 줄 목록 줄(`.list-row`)이고 종류의 아이콘을 든다(D769) - 읽기 전용 묶음은 그 제공자의 얼굴이다.
//
// 차례: 번들 폴더(이름순) → Del 폴더(스킬만, 읽기 전용) → 라이브러리 파일(번들은 자기 사본을 담으므로 사본을 넣은 뒤에도 라이브러리 파일은 그대로 남는다).
// 폴더는 처음에 접혀 있고 펼친 것은 이 브라우저가 기억한다
// (종류마다 따로) - 길게 늘어선 목록을 줄이려는 것이다("스크롤 너무 많아"). 찾기 · 꼬리표가 있으면 맞는 폴더를 펼쳐 보인다(기억은 바꾸지 않는다).
//
// 파일을 폴더에 놓는다: 라이브러리 파일 → 번들은 **사본을 더한다**(번들은 사본을 담는다 - D179, 라이브러리 파일은 그대로다), 번들의 파일 → 다른 번들은
// **옮긴다**(대상에 더한 뒤 원래 번들에서 뺀다). 판정은 `lib/bundleFolders.js` 의 `dropPlan`, 저장 · 되돌림은 부르는 쪽(`onPlace`)이다. 끌기의 대체 길은
// 행의 폴더 단추(터치 · 키보드)로 여는 고르기 창이다. Del 의 파일 · 폴더는 끌 수도 놓을 수도 없다(D557 - 정본 id · 내용 · 차례 그대로, 보이는 묶음일 뿐이다).
import { useEffect, useId, useRef, useState } from 'react'
import { api } from '../../api.js'
import { Shown } from '../../lib/paneShown.js'
import { readStored, writeStored } from '../../lib/storage.js'
import { dropPlan, memberTitle, openFolders } from '../../lib/bundleFolders.js'
import { draggedItem, endItemDrag, isItemDrag, startItemDrag, useItemDrag } from './repositoryDrag.js'
import IconButton from '../../components/IconButton.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import { PickRow } from '../../components/PickDialog.jsx'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { moveListFocus } from '../../components/layout/ListRow.jsx'
import { IconChevronDown, IconChevronRight, IconFolder } from '../../components/icons.jsx'

const NOUN = { skills: ['skill', 'skills'], evals: ['eval', 'evals'] }
const countText = (n, kind) => `${n} ${NOUN[kind][n === 1 ? 0 : 1]}`

// 펼친 폴더의 구성원 제목 - 목록 응답은 구성원 본문을 싣지 않으므로(`repository_bundle_store.library` 가 members 를 뗀다) 펼친 폴더의 상세를 판마다 한 번 읽는다.
// 읽기 전이나 읽지 못하면 파일 id 로 선다. 같은 판은 다시 읽지 않는다 - 이 창이 열려 있는 동안 기억한다
const titleCache = new Map()   // `${id}@${version}` → { [경로]: 제목 } · 읽는 중이면 null
function useMemberTitles(folders) {
  const [, setSeen] = useState(0)
  const mounted = useRef(true)
  // StrictMode 의 두 번 돌기(마운트 → 정리 → 마운트)에서도 살아 있다고 다시 세운다 - 안 그러면 읽은 제목을 그리지 않는다
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  const keys = folders.filter((f) => f.readable && f.members.length).map((f) => `${f.id}@${f.version}`)
  useEffect(() => {
    for (const key of keys) {
      if (titleCache.has(key)) continue
      titleCache.set(key, null)
      const id = key.slice(0, key.lastIndexOf('@'))
      api.repositoryBundle(id)
        .then((row) => titleCache.set(key, Object.fromEntries(Object.entries(row?.members || {}).map(([path, body]) => [path, memberTitle(path, body)]))))
        .catch(() => titleCache.delete(key))
        .finally(() => { if (mounted.current) setSeen((n) => n + 1) })
    }
  }, [keys.join('|')])  // eslint-disable-line react-hooks/exhaustive-deps
  return (folder, path) => titleCache.get(`${folder.id}@${folder.version}`)?.[path] || ''
}

const ICON = { skills: 'skill', evals: 'eval' }
const OPEN = 'flex min-w-0 flex-1 items-center gap-2.5 self-stretch rounded-[inherit] text-left'

// 파일 한 줄 - 아이콘 · 제목 · 설명(폴더 안에서는 제목만). 폴더 단추는 포인터나 포커스가 올 때 줄 끝에 선다
function FileRow({ file, kind, nested = false, selected, onChoose, source, onPick, testId }) {
  const canDrag = !!source
  return (
    <li className="list-row" data-nested={nested || undefined} aria-current={selected ? 'true' : undefined}>
      <button type="button" onClick={onChoose} aria-current={selected ? 'true' : undefined} title={file.tooltip || file.label} data-list-row-trigger
        draggable={canDrag || undefined} onDragStart={canDrag ? (e) => startItemDrag(e, file.key, source) : undefined}
        onDragEnd={canDrag ? endItemDrag : undefined} data-testid={testId} data-draggable={canDrag ? 'true' : undefined} className={OPEN}>
        <span className="list-row-face"><ToolIcon name={ICON[kind]} /></span>
        <span className="list-row-text">
          <span className="list-row-title">{file.label}</span>
          {!nested && file.meta && <span className="list-row-meta">{file.meta}</span>}
        </span>
        {file.badges && <span className="list-row-trail">{file.badges}</span>}
      </button>
      {onPick && (
        // testid 는 앞에 붙인다 - 줄의 testid 로 시작하는 것을 세는 스펙(`[data-testid^="skill-row-"]`)이 단추까지 세지 않게
        <div className="list-row-actions">
          <IconButton icon={IconFolder} label={onPick.label} title={onPick.title} onClick={onPick.open} data-testid={`place-${testId}`} />
        </div>
      )}
    </li>
  )
}

// 폴더 한 줄과 그 안의 파일. 이름 단추는 그 번들을 오른쪽에 열고, 접고 펴는 것은 줄 끝의 꺾쇠다(읽기 전용 묶음은 열 상세가 없어 이름도 접고 편다).
// 그림은 파일의 그림과 한 열에 선다. 놓을 자리는 폴더 전체(줄과 펼친 파일들)다 - 받을 수 있는 끌기 위에서만 면이 서고, 받을 수 없으면 목록 끝의 안내 줄이 까닭을 말한다
function Folder({ id, name, face, count, kind, open, onToggle, onChoose, selected, accent, children, testId, drop, pending, note }) {
  const listId = useId()
  return (
    <li className="tree-folder" data-testid={testId} data-open={open ? 'true' : 'false'} data-drop={accent || undefined} {...drop}>
      <div className="list-row" aria-current={selected ? 'true' : undefined}>
        <button type="button" onClick={onChoose || onToggle} aria-current={selected ? 'true' : undefined} title={note || name} data-list-row-trigger
          data-testid={`${testId}-name`} className={OPEN}>
          <span className="list-row-face">{face}</span>
          <span className="list-row-text"><span className="list-row-title">{name}</span></span>
          <span className="list-row-trail" data-testid={`${testId}-count`} aria-label={countText(count, kind)}>{count}</span>
        </button>
        <IconButton icon={open ? IconChevronDown : IconChevronRight} size={14} label={`${open ? 'Collapse' : 'Expand'} ${name}`} title={open ? 'Collapse' : 'Expand'}
          onClick={onToggle} aria-expanded={open} aria-controls={listId} data-testid={`${testId}-toggle`} />
      </div>
      {pending && (
        <div className="py-1 pl-12 text-xs text-dim" data-testid={`${testId}-pending`}>
          <ActivityIndicator label={pending} className="text-xs text-dim" live />
        </div>
      )}
      <ul id={listId} hidden={!open} className="flex flex-col gap-0.5"><Shown when={open}>{open && children}</Shown></ul>
    </li>
  )
}

const BUNDLE_FACE = <ToolIcon name="bundle" />

function PlacePicker({ item, folders, kind, onPlace, onClose }) {
  const copy = item.source.from !== 'bundle'
  const title = copy ? `Add a copy of ${item.label}` : `Move ${item.label}`
  return (
    <Modal portal onClose={onClose} label={title} testId="bundle-place-picker" size="sm" padded className="max-w-[94vw] max-h-[80vh] overflow-y-auto">
      <ModalHeader title={title} />
      <ul className="-mx-3 flex flex-col">
        {folders.map((folder) => {
          const plan = dropPlan(item.source, folder, folders, kind)
          return (
            <li key={folder.id}>
              <PickRow face={BUNDLE_FACE} name={folder.name} about={plan.same ? 'It is here now' : countText(folder.members.length, kind)} held={plan.same} block={plan.ok ? '' : plan.why}
                onClick={() => { onClose(); onPlace(item.source, folder) }} testId={`bundle-place-${folder.id}`} />
            </li>
          )
        })}
      </ul>
      <ModalActions><button type="button" className="btn-secondary btn-lg" onClick={onClose}>Cancel</button></ModalActions>
    </Modal>
  )
}

/**
 * props
 *  kind - 'skills' | 'evals'
 *  files - 라이브러리 파일 `{ key, name, label, picture, meta?, tooltip?, badges? }`(부르는 쪽이 찾기 · 꼬리표로 거른 것)
 *  folders - `bundleFolders` → `filterFolders` 의 폴더(번들을 볼 수 없는 세션이면 빈 목록) · everyFolder - 거르기 전의 폴더(판정용, 없으면 folders)
 *  group - 읽기 전용 묶음 `{ id, name, face(그 얼굴), files }`(스킬만 - 없으면 null)
 *  filterKey - 지금의 찾기 · 꼬리표(없으면 '') - 있으면 맞는 폴더를 펼쳐 보인다. 그 사이 사람이 접은 폴더는 같은 찾기 동안 접힌 채다
 *  selected - `{ type: 'file', name }` · `{ type: 'bundle', id }` · `{ type: 'member', bundle, path }` · null
 *  onChooseFile(name) · onChooseBundle(id, path?) · canPlace(번들 쓰기의 길이 열렸는가) · onPlace(source, folder) · pending(`{ folder, text }`)
 *  fileTestId(file) - 라이브러리 · Del 파일 줄의 data-testid(기존 `skill-row-<이름>` · `eval-row-<id>` 그대로)
 */
export default function RepositoryTree({ kind, files, folders, everyFolder = null, group = null, filterKey = '', selected = null, onChooseFile, onChooseBundle,
  canPlace = false, onPlace, pending = null, fileTestId }) {
  const storeKey = `nabla.repository.folders.${kind}`
  const [opened, setOpened] = useState(() => new Set(openFolders(readStored(storeKey))))
  const [shut, setShut] = useState({ key: '', ids: new Set() })   // 찾기가 펼친 폴더 가운데 사람이 접은 것 - 그 찾기 동안만
  const [over, setOver] = useState(null)         // 끄는 파일이 지금 올라선 폴더 - `{ id, plan }`
  const [picking, setPicking] = useState(null)   // 고르기 창의 파일 - `{ label, source }`
  const dragging = useItemDrag()
  const busy = !!pending
  const setOpen = (id, open) => setOpened((previous) => {
    if (previous.has(id) === open) return previous
    const next = new Set(previous)
    if (open) next.add(id)
    else next.delete(id)
    writeStored(storeKey, JSON.stringify([...next]))
    return next
  })
  const shutNow = shut.key === filterKey ? shut.ids : new Set()
  const forced = (id, matched) => !!filterKey && matched && !shutNow.has(id)
  const isOpen = (id, matched) => opened.has(id) || forced(id, matched)
  const titleOf = useMemberTitles(folders.filter((f) => isOpen(f.id, f.matched)))
  const toggle = (id, matched) => {
    if (!isOpen(id, matched)) { setOpen(id, true); return }
    setOpen(id, false)
    if (forced(id, matched)) setShut({ key: filterKey, ids: new Set([...shutNow, id]) })
  }
  // 판정은 거르기 전의 폴더로 한다 - 찾기가 가린 같은 이름의 구성원 · 원래 번들의 남은 수를 놓치지 않게
  const every = everyFolder || folders
  const whole = (folder) => every.find((f) => f.id === folder.id) || folder
  const groupKey = group ? `group:${group.id}` : ''
  // 고른 파일이 든 폴더는 한 번 펼친다(기억한 선택을 다시 열 때 · 묶음이 늦게 올 때도) - 그 뒤 접는 것은 사람의 몫이다
  const selectedInGroup = !!group && selected?.type === 'file' && group.files.some((f) => f.name === selected.name)
  useEffect(() => {
    if (selected?.type === 'member') setOpen(selected.bundle, true)
    else if (selectedInGroup) setOpen(groupKey, true)
  }, [selected?.type, selected?.bundle, selected?.path, selectedInGroup, groupKey])  // eslint-disable-line react-hooks/exhaustive-deps

  // 놓을 자리 - 폴더 줄 전체. 받을 수 있는 끌기만 기본 동작을 막아(=놓기 허락) 놓을 수 있다
  const dropProps = (folder) => {
    if (!canPlace || busy) return {}
    const planFor = () => {
      const item = draggedItem()
      return item ? dropPlan(item.source, whole(folder), every, kind) : null
    }
    return {
      onDragOver: (e) => {
        if (!isItemDrag(e)) return
        const plan = planFor()
        if (!plan) return
        if (plan.ok) { e.preventDefault(); e.dataTransfer.dropEffect = plan.action === 'move' ? 'move' : 'copy' }
        if (over?.id !== folder.id || over?.plan?.ok !== plan.ok) setOver({ id: folder.id, plan })
      },
      onDragLeave: (e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOver((o) => (o?.id === folder.id ? null : o)) },
      onDrop: (e) => {
        if (!isItemDrag(e)) return
        e.preventDefault()
        const item = draggedItem()
        const plan = planFor()
        setOver(null)
        if (item && plan?.ok) { setOpen(folder.id, true); onPlace(item.source, whole(folder)) }
      },
    }
  }
  const hint = !dragging ? '' : over && !over.plan.ok && over.plan.why ? over.plan.why
    : dragging.source.from === 'bundle' ? 'Drop on another bundle to move it' : 'Drop on a bundle to add a copy'
  const picker = (label, source) => (canPlace ? {
    label: source.from === 'bundle' ? `Move ${label} to another bundle` : `Add a copy of ${label} to a bundle`,
    title: source.from === 'bundle' ? 'Move to bundle' : 'Add to bundle',
    open: () => setPicking({ label, source }),
  } : null)

  const groupMatched = group ? group.files.length > 0 : false
  return (
    <div data-testid="repository-tree" data-kind={kind} onKeyDown={moveListFocus}>
      <ul className="flex flex-col gap-0.5">
        {folders.map((folder) => {
          const open = isOpen(folder.id, folder.matched)
          const accent = over?.id === folder.id && dragging ? (over.plan.ok ? 'ok' : 'no') : ''
          const pend = pending?.folder === folder.id ? pending.text : ''
          return (
            <Folder key={folder.id} id={folder.id} name={folder.name} face={BUNDLE_FACE} kind={kind} count={folder.members.length} open={open}
              onToggle={() => toggle(folder.id, folder.matched)} onChoose={() => { if (!open) setOpen(folder.id, true); onChooseBundle(folder.id) }}
              selected={selected?.type === 'bundle' && selected.id === folder.id} accent={accent} pending={pend}
              note={folder.readable ? folder.description || folder.name : `${folder.name} - couldn't be read`}
              testId={`bundle-folder-${folder.id}`} drop={dropProps(folder)}>
              {folder.members.length === 0 && (
                <li className="py-1.5 pl-12 text-xs text-dim" data-testid={`bundle-folder-${folder.id}-empty`}>
                  {folder.readable ? `No ${NOUN[kind][1]} in this bundle` : "This bundle couldn't be read"}
                </li>
              )}
              {folder.members.map((m) => {
                const label = titleOf(folder, m.path) || m.stem
                const source = { from: 'bundle', bundle: folder.id, path: m.path, stem: m.stem, label }
                return (
                  <FileRow key={m.path} nested kind={kind} file={{ key: `${folder.id}/${m.path}`, label }}
                    selected={selected?.type === 'member' && selected.bundle === folder.id && selected.path === m.path}
                    onChoose={() => onChooseBundle(folder.id, m.path)} source={canPlace && !busy ? source : null}
                    onPick={busy ? null : picker(label, source)} testId={`bundle-member-${folder.id}-${m.stem}`} />
                )
              })}
            </Folder>
          )
        })}
        {group && (groupMatched || !filterKey) && (
          <Folder id={groupKey} name={group.name} face={group.face || <ToolIcon name={ICON[kind]} />} kind={kind} count={group.files.length}
            open={isOpen(groupKey, groupMatched)} onToggle={() => toggle(groupKey, groupMatched)}
            note={`${group.name}'s own skills - read only`} testId={`skill-group-${group.id}`}>
            {group.files.map((file) => (
              <FileRow key={file.key} nested kind={kind} file={file} selected={selected?.type === 'file' && selected.name === file.name}
                onChoose={() => onChooseFile(file.name)} testId={fileTestId(file)} />
            ))}
          </Folder>
        )}
        {files.map((file) => {
          const source = { from: 'library', name: file.name, label: file.label }
          return (
            <FileRow key={file.key} kind={kind} file={file} selected={selected?.type === 'file' && selected.name === file.name}
              onChoose={() => onChooseFile(file.name)} source={canPlace && !busy && folders.length ? source : null}
              onPick={!busy && folders.length ? picker(file.label, source) : null} testId={fileTestId(file)} />
          )
        })}
      </ul>
      {/* 끄는 동안의 안내 - 목록 끝의 붙박이 줄이라 위 행들이 밀리지 않는다(놓을 폴더가 포인터 밑에서 움직이지 않게) */}
      {dragging && (
        <div role="status" data-testid="repository-drop-hint"
          className="sticky bottom-0 mt-1 rounded-md border border-dashed border-line2 bg-panel px-2 py-1.5 text-xs text-mut">{hint}</div>
      )}
      {picking && <PlacePicker item={picking} folders={every} kind={kind} onClose={() => setPicking(null)}
        onPlace={(source, folder) => { setOpen(folder.id, true); onPlace(source, folder) }} />}
    </div>
  )
}

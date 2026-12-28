// 특화 에이전트의 얼굴을 고르는 단추와 판(D737 · D769 · D856) - 머리 열둘, 색 열, 얼굴 예순넷을 따로 고르고, 섞거나 내 사진을 올린다. 고르면 바로 저장되고 판은 열린 채라
// 이어서 바꾼다. 칸마다 고르면 될 모습 그대로다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import AgentAvatar, { PicturedFace } from '../../components/AgentAvatar.jsx'
import AgentPicture from '../../components/AgentPicture.jsx'
import { usePopover } from '../../components/build/ToolbarMenus.jsx'
import { IconShuffle, IconUpload } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import { isSpecialized } from '../../lib/agentCard.js'
import { FACES, FACE_COLORS, FACE_HEADS, freeBody, roleOf } from '../../lib/agentFaces.js'
import { otherFaces, showAgentPicture, useAgentPicture } from '../../lib/agentPictures.js'
import { nextChoice, tabStop } from '../../lib/choiceNav.js'
import { errorText } from '../../lib/errorText.js'
import { humanizeId } from '../../lib/format.js'
import { refreshRegistry } from '../../lib/liveData.js'
import { photoOf } from '../../lib/photo.js'

const FACE = 36
const CHOICE = 32
const HEAD_COLUMNS = 6
const LOOK_COLUMNS = 8
const PLAIN = { color: 'white', head: 'classic' }
const COLORS = [...FACE_COLORS.keys()]
const HEADS = [...FACE_HEADS.keys()]
const LOOKS = [...FACES.keys()]
const anyOf = (ids) => ids[Math.floor(Math.random() * ids.length)]

export async function saveAgentPicture(id, picture) {
  await api.saveAgentPicture(id, picture)
  showAgentPicture(id, picture)
  refreshRegistry(true).catch(() => {})
}

/** 아직 만들지 않은 에이전트의 얼굴 - 얼굴은 적는 이름과 설명(`words`)을 따라가고 머리와 색은 처음 그대로다. 사람이 고르면 바꾼 것만 고른 대로 굳는다. `chosen` 은 고른 것이고 없으면 null 이다.
 *  `there` 는 본인의 다른 컴퓨터에 만들 때(D886) 그 컴퓨터의 이름과 거기 있는 얼굴들 `{ id, faces }` 이다 - 머리와 색은 그것들과 갈리고, 올린 사진은 이 PC 의 길로만 저장되므로 그린 얼굴로 선다 */
export function useNewFace(words, there = null) {
  const place = there?.id ?? null
  const [drawn, setDrawn] = useState(() => ({ place, body: freeBody(there?.faces ?? otherFaces()) }))
  if (drawn.place !== place) setDrawn({ place, body: freeBody(there?.faces ?? otherFaces()) })
  const [chosen, setChosen] = useState(null)
  const face = chosen?.image && !there ? chosen : { icon: roleOf(words), ...drawn.body, ...(chosen?.image ? null : chosen) }
  const pick = (next) => {
    const changed = Object.entries(next).filter(([part, value]) => value !== face[part])
    if (changed.length) setChosen(next.image ? next : { ...(chosen?.image ? null : chosen), ...Object.fromEntries(changed) })
  }
  return { face, chosen, pick }
}

/** 한 가지를 고르는 묶음. Tab 은 묶음마다 한 번만 서고(고른 것), 방향키가 자리를 옮긴다 */
function Choices({ label, ids, nameOf, value, columns, size = 'face', className, onPick, children }) {
  const [at, setAt] = useState(null)
  const stop = tabStop(ids, at ?? value)
  const onKeyDown = (e) => {
    const next = nextChoice(ids, stop, e.key, columns)
    if (next == null) return
    e.preventDefault()
    e.currentTarget.children[ids.indexOf(next)].focus()
  }
  return (
    <div role="group" aria-label={label} className={className} onKeyDown={onKeyDown} onBlur={() => setAt(null)}>
      {ids.map((id) => (
        <button key={id} type="button" className="icon-btn" data-size={size} aria-label={nameOf(id)} title={nameOf(id)} aria-pressed={id === value}
          tabIndex={id === stop ? 0 : -1} onFocus={() => setAt(id)} onClick={() => onPick(id)}>
          {children(id)}
        </button>
      ))}
    </div>
  )
}

/** `agent` - 얼굴 옆 하네스 로고의 에이전트 문서 · `picture` - 지금 얼굴 · `photos` - 사진도 올릴 수 있는가 · `onPick(얼굴)` */
export default function AgentPicturePicker({ agent, picture, size = FACE, photos = true, onPick }) {
  const { open, setOpen, close, triggerRef, panelRef } = usePopover('[aria-pressed="true"]')
  const [problem, setProblem] = useState('')
  const [picked, setPicked] = useState(null)                 // 고른 얼굴 - 저장을 기다리지 않고 바로 선다. 사진 위에서 고른 머리와 색은 얼굴을 고를 때까지 여기서 기다린다
  const wanted = useRef(null)
  const saving = useRef(false)
  const looksRef = useRef(null)
  const fileRef = useRef(null)
  const face = { ...(picture.icon ? picture : PLAIN), ...picked }

  // 고른 얼굴이 판을 열 때 보이게 굴려 둔다
  useEffect(() => {
    const box = open && looksRef.current
    const chosen = box && box.querySelector('[aria-pressed="true"]')
    if (chosen) box.scrollTop = chosen.offsetTop - (box.clientHeight - chosen.offsetHeight) / 2
  }, [open])

  // 저장은 한 번에 하나다. 저장하는 동안 고른 것은 마지막 것만 이어 저장한다
  const save = async (next) => {
    setPicked(next)
    wanted.current = next
    if (saving.current) return
    saving.current = true
    try {
      while (wanted.current) {
        const now = wanted.current
        wanted.current = null
        await onPick(now)
      }
      setProblem('')
    } catch (e) {
      wanted.current = null
      setProblem(errorText(e, { doing: 'save the picture' }).line)
      setOpen(true)
    }
    saving.current = false
    setPicked(null)
  }
  const change = (part) => {
    const next = { ...face, ...part }
    if (next.icon) save(next)
    else setPicked(next)
  }
  const upload = async (e) => {
    const [file] = e.target.files
    e.target.value = ''
    if (!file) return
    try {
      const image = await photoOf(file)
      close()
      save({ image })
    } catch { setProblem("Can't read that picture. Try a PNG or JPEG.") }
  }

  return (
    <div className="relative flex shrink-0">
      <button ref={triggerRef} type="button" aria-label="Change face" title="Change face" aria-haspopup="dialog" aria-expanded={open}
        className="face-button" onClick={() => setOpen(!open)} data-testid="agent-picture">
        <PicturedFace picture={picked?.icon || picked?.image ? picked : picture} agent={agent} size={size} />
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-sticky" onClick={() => close()} />
          <div ref={panelRef} role="dialog" aria-label="Face" className="menu absolute left-0 top-full z-dropdown mt-1.5 w-max p-2.5" data-testid="agent-picture-panel">
            <Choices label="Head" ids={HEADS} nameOf={(id) => FACE_HEADS.get(id)} value={face.head} columns={HEAD_COLUMNS} className="grid w-80 grid-cols-6 justify-items-center" onPick={(head) => change({ head })}>
              {(head) => <AgentPicture picture={{ icon: 'bot', ...face, head }} size={CHOICE} className="" />}
            </Choices>
            <Choices label="Color" ids={COLORS} nameOf={humanizeId} value={face.color} columns={COLORS.length} size="md" className="mt-1 grid grid-cols-10 justify-items-center" onPick={(color) => change({ color })}>
              {(color) => <span className="size-4 rounded-full ring-1 ring-inset ring-line2" style={{ background: FACE_COLORS.get(color) }} />}
            </Choices>
            <div className="menu-sep" />
            <div ref={looksRef} className="relative -mr-2.5 max-h-45 overflow-y-auto">
              <Choices label="Face" ids={LOOKS} nameOf={(id) => FACES.get(id).name} value={face.icon} columns={LOOK_COLUMNS} className="grid w-80 grid-cols-8" onPick={(icon) => change({ icon })}>
                {(icon) => <AgentPicture picture={{ ...face, icon }} size={CHOICE} className="" />}
              </Choices>
            </div>
            <div className="menu-sep" />
            <div className="grid grid-cols-2 gap-1">
              <Button variant="ghost" size="sm" icon={IconShuffle} onClick={() => save({ icon: anyOf(LOOKS), color: anyOf(COLORS), head: anyOf(HEADS) })}>Shuffle</Button>
              {photos && <Button variant="ghost" size="sm" icon={IconUpload} onClick={() => fileRef.current.click()}>Upload photo</Button>}
            </div>
            <input ref={fileRef} type="file" accept="image/*" hidden onChange={upload} data-testid="agent-picture-file" />
            {problem && <p role="alert" className="px-2 py-1 text-xs text-err contain-inline-size">{problem}</p>}
          </div>
        </>
      )}
    </div>
  )
}

/** 상세 머리의 얼굴 - 특화 에이전트면 눌러 바꾼다 */
export function AgentDetailFace({ agent, size = FACE }) {
  const picture = useAgentPicture(agent.id)
  if (!isSpecialized(agent) || !picture) return <AgentAvatar agent={agent} size={size} />
  return <AgentPicturePicker agent={agent} picture={picture} size={size} onPick={(next) => saveAgentPicture(agent.id, next)} />
}

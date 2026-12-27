// 붙은 비서의 상세 머리에 서는 얼굴(D873) - 누르면 주인이 사진을 고르거나 붙여 넣는다. 고르면 바로 저장된다. 주인의 사진은 봇이 보낸 것을 이기고, 되돌리면 봇의 것이 다시 선다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { usePopover } from '../../components/build/ToolbarMenus.jsx'
import { IconTrash, IconUndo, IconUpload } from '../../components/icons.jsx'
import { photoOf } from '../../lib/photo.js'
import { PersonalFace } from './PersonalLogo.jsx'
import { useSave } from './useSave.js'

function Choice({ icon: Icon, children, ...rest }) {
  return <button type="button" className="menu-item" {...rest}><Icon size={16} className="text-dim" /><span className="min-w-0 flex-1">{children}</span></button>
}

/** `entry` - 이 PC 에 붙은 비서의 줄(`pcCaller`, 봇이면 `bot` 도). `onSaved` 는 저장한 뒤 다시 읽는다 */
export default function PersonalPicture({ entry, size, onSaved }) {
  const { pcCaller, bot } = entry
  const { has_own_picture: sent, has_picture_override: chosen } = bot || pcCaller
  const { open, setOpen, close, triggerRef, panelRef } = usePopover()
  const { busy, error, save } = useSave(onSaved)
  const [unreadable, setUnreadable] = useState(false)
  const fileRef = useRef(null)
  const put = async (picture) => {
    if (await save('picture', 'save the picture', () => api.connect.updatePcHomeCaller(pcCaller.id, { picture, ...(bot && { bot: bot.id }) }))) close()
  }
  const take = async (file) => {
    if (!file) return
    setUnreadable(false)
    let image
    try { image = await photoOf(file, { whole: true }) } catch { setUnreadable(true); return }
    await put(image)
  }
  const latest = useRef(take)
  useEffect(() => { latest.current = take })
  useEffect(() => {
    if (!open) return undefined
    const onPaste = (event) => { event.preventDefault(); latest.current(event.clipboardData?.files[0]) }
    document.addEventListener('paste', onPaste)
    return () => document.removeEventListener('paste', onPaste)
  }, [open])
  const problem = unreadable ? "Can't read that picture. Try a PNG or JPEG." : error

  return (
    <div className="relative flex shrink-0">
      <button ref={triggerRef} type="button" aria-label="Change picture" title="Change picture" aria-haspopup="dialog" aria-expanded={open} className="face-button"
        onClick={() => { setUnreadable(false); setOpen(!open) }} data-testid="personal-picture">
        <PersonalFace entry={entry} size={size} />
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-sticky" onClick={() => close()} />
          <div ref={panelRef} role="dialog" aria-label="Picture" aria-busy={Boolean(busy)} className="menu absolute left-0 top-full z-dropdown mt-1.5 w-60" data-testid="personal-picture-panel">
            <Choice icon={IconUpload} disabled={Boolean(busy)} onClick={() => fileRef.current.click()} data-testid="personal-picture-choose">Choose picture</Choice>
            {chosen && sent && <Choice icon={IconUndo} disabled={Boolean(busy)} onClick={() => put(null)} data-testid="personal-picture-own">Use the bot&apos;s own picture</Choice>}
            {entry.card.picture && <Choice icon={IconTrash} disabled={Boolean(busy)} onClick={() => put(sent ? 'none' : null)} data-testid="personal-picture-remove">Remove picture</Choice>}
            <p className="px-2 pb-1 pt-1.5 text-xs text-dim">Or paste a picture here</p>
            {problem && <p role="alert" className="px-2 pb-1 text-xs text-err contain-inline-size">{problem}</p>}
            <input ref={fileRef} type="file" accept="image/*" hidden onChange={(event) => { const [file] = event.target.files; event.target.value = ''; take(file) }} data-testid="personal-picture-file" />
          </div>
        </>
      )}
    </div>
  )
}

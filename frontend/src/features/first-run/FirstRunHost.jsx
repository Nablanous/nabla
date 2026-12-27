import { useEffect } from 'react'
import { lazyComponent } from '../../lib/lazyComponent.jsx'
import { CHECKED_BEFORE, dismissAutoRegisterNotice, useAutoRegisterState } from './useAutoRegister.js'
import { firstRunWindow, useFirstRunWindow } from './useFirstRunWindow.js'

const FirstRunWindow = lazyComponent(() => import('./FirstRunWindow.jsx'))

/** `onStart({computer, project})` - 창을 닫은 뒤 이은 컴퓨터나 고른 프로젝트로 Chat 을 연다 */
export default function FirstRunHost({ enabled = false, onStart }) {
  const { firstRoot, looking, adopted } = useAutoRegisterState()
  const { open } = useFirstRunWindow()
  useEffect(() => { if (enabled) firstRunWindow.autoOpen({ firstRoot: firstRoot ?? (CHECKED_BEFORE ? false : null) }) }, [enabled, firstRoot])
  useEffect(() => { if (open) dismissAutoRegisterNotice() }, [open])
  if (!open) return null
  return <FirstRunWindow looking={looking && !adopted} onDone={(picked) => { firstRunWindow.done(); onStart(picked) }} onSkip={(picked) => { firstRunWindow.skip(); onStart(picked) }} />
}

// 저장 한 번에 하나 - 개인 에이전트의 상세가 연결의 칸을 하나씩 고칠 때 쓴다. 저장하는 동안 그 묶음의 컨트롤이 잠기고, 끝나면 연결을 다시 읽는다(`onSaved`). 실패는 한 줄이다.
import { useState } from 'react'
import { errorText } from '../../lib/errorText.js'

/** `{busy, error, save(what, doing, work)}` - `busy` 는 저장 중인 `what`(없으면 ''), `save` 는 저장했으면 참을 준다 */
export function useSave(onSaved) {
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const save = async (what, doing, work) => {
    if (busy) return false
    setBusy(what); setError('')
    try {
      await work()
      await onSaved?.()
      return true
    } catch (e) {
      setError(errorText(e, { doing }).line)
      return false
    } finally {
      setBusy('')
    }
  }
  return { busy, error, save }
}

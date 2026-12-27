// AI 앱이 쓰는 컴퓨터의 알림(D870) - 오른쪽 아래의 한 줄이다. 띄울지는 이 컴퓨터의 서버가 정한다(`GET /api/connect/pc-home?notice=1` · `pc_home_here`): 한 대만 쓰는 사람, 앱을 쓰지 않는 사람,
// 다른 기기에서 연 화면에는 뜨지 않는다.
//   · 연결되지 않은 컴퓨터: 앱이 이 컴퓨터를 쓰겠다고 청했거나(`asked`), 앱들이 이 사람의 다른 컴퓨터에서 일하고 있다(`connect`). 그 자리에서 연결한다.
//   · 연결된 컴퓨터: 다른 컴퓨터가 새로 연결됐거나(`joined`) 앱들의 일이 다른 컴퓨터로 옮겨 갔다(`moved`). 이 컴퓨터에서 누른 일이 아니므로 모르는 일이면 Settings 에서 되돌리게 한다.
//   · 한 번 닫으면 이 컴퓨터에서 다시 뜨지 않는다. 권하는 말(`connect`)은 뜬 것만으로 다 말한 것이라 새로고침에도 되살아나지 않는다. Settings › Computers 의 줄은 그대로 있다.
//   · 그 화면이 보이는 동안(`covered`)에는 뜨지 않는다 - 같은 말과 단추가 거기 있다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import Toast from '../../components/Toast.jsx'
import { pollWhileVisible } from '../../lib/visiblePoll.js'
import { firstRunWindow } from './useFirstRunWindow.js'

const ASK_MS = 120_000
const NEWS = ['joined', 'moved']
const close = (kind) => api.connect.closePcHomeNotice(kind).catch(() => {})

function line(view) {
  if (view.notice === 'asked') return `${view.asked_by} asked to use this computer`
  if (view.notice === 'joined') return `Your AI apps can use ${view.computer || 'another computer'} now. If you did not do this, remove it in Settings.`
  if (view.notice === 'moved') return `Your AI apps now work on ${view.computer || 'another computer'}. If you did not do this, change it in Settings.`
  return `Your AI apps work on ${view.main?.name || 'another computer'}. Let them use this computer too?`
}

export default function UseThisComputerNotice({ enabled = false, covered = false, onOpenSettings }) {
  const [told, setTold] = useState(null)                   // { kind, text } - 끝난 뒤에는 { text, done } 이다
  const [busy, setBusy] = useState(false)
  const quiet = !enabled || covered

  useEffect(() => {
    if (quiet) { setTold(null); return undefined }
    let live = true
    let stop = () => {}
    const ask = async () => {
      if (firstRunWindow.getState().open) return           // 첫 실행 안내가 먼저다
      const view = await api.connect.pcHome({ notice: true }).catch(() => null)
      if (!live || !view?.notice) return
      setTold((now) => ((now?.kind === view.notice && !NEWS.includes(now.kind)) || now?.done ? now : { kind: view.notice, text: line(view) }))
      if (view.notice === 'connect') close('connect')
    }
    firstRunWindow.decided().then(() => { if (live) stop = pollWhileVisible(ask, ASK_MS) })
    return () => { live = false; stop() }
  }, [quiet])

  if (quiet || !told) return null

  const dismiss = () => {
    setTold(null)
    if (told.kind) close(told.kind)
  }
  const use = async () => {
    setBusy(true)
    try {
      await api.connect.usePcHome()
      close(told.kind)
      setTold({ text: 'Your AI apps can use this computer now', done: true })
    } catch (err) {
      setTold({ ...told, text: { text: err?.body?.error?.message || "Couldn't connect this computer", tone: 'err' } })
    } finally {
      setBusy(false)
    }
  }
  const review = () => {
    dismiss()
    onOpenSettings?.()
  }
  const action = told.done ? null : NEWS.includes(told.kind) ? { label: 'Open Settings', onClick: review }
    : { label: busy ? 'Connecting…' : 'Use this computer', kind: 'primary', disabled: busy, onClick: use, testId: 'use-this-computer-notice' }
  return <Toast message={told.text} ms={told.done ? undefined : 0} onClose={dismiss} action={action} />
}

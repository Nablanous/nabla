// 셸의 업데이트 상태를 화면의 말로 옮기는 순수 함수들(D148 · D489) - React 도 브리지도 부르지 않는다. 그래서 node 시험이 그대로 불러
// 잰다(`desktop/test/update-banner.test.mjs`). 상태는 셸이 미는 스냅숏 {status, current, offered, progress, error, checkedAt, failedAt,
// disabled, restart, held} 이고(lib/desktopBridge.js), 여기는 그것을 계정 항목의 점 · 계정 메뉴의 Update 줄 · Settings 의 한 줄 · 사이드바 카드로 바꾼다(D576).
// `desktopBridge.js` 가 이 이름들을 다시 내보내므로 화면은 늘 거기서 가져온다.
import { fmtClock } from './format.js'
import { plainErrorLine } from './plainText.js'

// 확인이 도는 동안에도 앞에서 본 판은 아직 유효하다 - 4시간마다 · 포커스마다 도는 확인에 표시가 깜박이지 않게(확인 전 상태의 판 `offered` 가 남아 있다)
const offerKnown = (s) => Boolean(s.offered && (s.status === 'error' || s.status === 'checking'))

// 계정 메뉴의 Update 줄과 사이드바 카드를 보일 상태인가 — 받을 판이 있거나 받는 중 · 받아 둠 · 받기 실패
export function updateShown(s) {
  return Boolean(s && !s.disabled && (['available', 'downloading', 'downloaded'].includes(s.status) || offerKnown(s)))
}

// 계정 항목의 점 — 사람이 할 일이 있을 때만(받을 판이 있다 · 설치할 판이 있다 · 받기가 실패해 다시 받아야 한다)
export function updateDot(s) {
  return Boolean(s && !s.disabled && (s.status === 'available' || s.status === 'downloaded' || offerKnown(s)))
}

// Update 항목 줄 끝의 짧은 표지
export function updateTag(s) {
  if (!s) return ''
  if (s.status === 'available' || s.status === 'checking') return s.offered || ''
  if (s.status === 'downloading') return `${s.progress || 0}%`
  if (s.status === 'downloaded') return 'ready'
  if (s.status === 'error') return 'failed'
  return ''
}

// 셸의 OFFLINE 과 같은 문장(desktop/src/updater.js) — 자동 확인이 조용히 실패했을 때 Settings 가 말한다
export const UNREACHABLE = 'Could not reach the update server. Nabla will try again later.'

// 마지막 확인이 실패했는가 — 사람이 누른 확인의 사유(error)가 먼저, 그다음 성공한 확인보다 뒤의 조용한 실패
function failedLast(s) {
  if (s.error) return plainErrorLine(s.error)
  if (s.failedAt && (!s.checkedAt || s.failedAt > s.checkedAt)) return UNREACHABLE
  return null
}

// 도는 대화가 걸음을 마치기를 기다리는 수(D903 결정 4) — 옛 셸(resting 없음)이나 0 은 0 이다
export function restingCount(s) {
  if (!s || s.status !== 'downloaded' || !s.resting || typeof s.resting !== 'object') return 0
  const n = Number(s.resting.waiting)
  return Number.isInteger(n) && n >= 1 ? n : 0
}

// 기다리는 동안 카드와 창이 함께 쓰는 글 — 남은 초를 세어 보이지 않는다
export function restingText(waiting) {
  const n = Number.isInteger(waiting) && waiting >= 1 ? waiting : 0
  if (!n) return ''
  return `${n === 1 ? '1 chat is' : `${n} chats are`} finishing a step. Nabla restarts after that, in 90 seconds at most.`
}

// Settings 의 상태 한 줄
export function updateLine(s) {
  if (!s) return 'Update status unknown'
  if (s.disabled) return 'Updates are off in development builds'
  switch (s.status) {
    case 'checking': return 'Checking for updates…'
    case 'available': return failedLast(s) ? `Nabla ${s.offered} is available · ${failedLast(s)}` : `Nabla ${s.offered} is available`
    case 'not-available': return failedLast(s) || (s.checkedAt ? `Up to date · checked ${fmtClock(s.checkedAt)}` : 'Up to date')
    case 'downloading': return `Downloading Nabla ${s.offered} · ${s.progress || 0}%${s.restart ? ' · restarts when it finishes' : ''}`
    case 'downloaded': return restingCount(s) > 0 ? 'Finishing up'
      : s.restart ? `Restarting Nabla to install ${s.offered}` : `Nabla ${s.offered} is ready to install`
    case 'error': return failedLast(s) || 'The update failed'
    default: return failedLast(s) || 'Not checked yet'
  }
}

// 셸이 보류한 설치가 무엇 때문인지 한 문장 - 센 개수만 안다(목록은 업데이트 창이 읽는다)
function heldSentence(held) {
  const parts = [['runs', 'run', 'runs', 'in progress'], ['terminals', 'terminal', 'terminals', 'open'], ['engine', 'chat reply', 'chat replies', 'in progress']]
    .map(([key, one, many, state]) => ({ n: Number(held && held[key]) || 0, one, many, state }))
    .filter((part) => part.n > 0)
  if (!parts.length) return 'Something is still running.'
  if (parts.length === 1) {
    const [{ n, one, many, state }] = parts
    return `${n} ${n === 1 ? one : many} ${n === 1 ? 'is' : 'are'} ${state}.`
  }
  const words = parts.map(({ n, one, many, state }) => `${n} ${n === 1 ? one : many} ${state}`)
  return `${words.slice(0, -1).join(', ')} and ${words.at(-1)}.`
}

// 사이드바 카드(D489)가 그리는 것 - 상태 하나를 {tone, title, detail, progress, restarting, action} 로 옮긴다. 보일 때가 아니면 null.
// 눌러 할 일은 둘뿐이다: `update`(Update and restart 요청을 셸에 보낸다) · `review`(업데이트 창을 열어 멈출 목록을 보고 확인한다 - 보류된 설치).
// 단추 이름은 상태가 아니라 할 일을 말한다: 받을 판이 있든 받아 뒀든 같은 `Update and restart` 이고, 보류되면 `Review and restart` 로 바뀐다.
// 스스로 설치하지 않는 앱(`page` - 서명 전의 맥 앱, D832)은 `Download` 이고 셸이 내려받는 쪽을 연다.
export function updateBanner(s) {
  if (!updateShown(s)) return null
  const version = `Nabla ${s.offered}`
  const update = { label: 'Update and restart', kind: 'update' }
  const review = { label: 'Review and restart', kind: 'review' }
  switch (s.status) {
    case 'downloading':
      return {
        tone: 'info',
        title: `Downloading ${version}`,
        detail: s.restart ? 'Nabla restarts when the download finishes.' : 'You can keep working.',
        progress: s.progress || 0,
        restarting: false,
        action: s.restart ? null : update,
      }
    case 'downloaded': {
      const waiting = restingCount(s)
      if (waiting > 0) {
        return {
          tone: 'info',
          title: 'Finishing up',
          detail: restingText(waiting),
          progress: null,
          restarting: true,
          resting: { waiting },
          action: { label: 'Restart now', kind: 'restart-now' },
          secondaryAction: { label: 'Cancel', kind: 'cancel-restart' },
        }
      }
      if (s.restart) return { tone: 'info', title: 'Restarting Nabla', detail: `Closing to install ${version}…`, progress: null, restarting: true, action: null }
      if (s.held) {
        return { tone: 'warn', title: 'Update ready', detail: `${heldSentence(s.held)} Review what will stop before restarting.`,
          progress: null, restarting: false, action: review }
      }
      if (s.error) return { tone: 'warn', title: 'Update ready', detail: s.error, progress: null, restarting: false, action: review }
      return { tone: 'info', title: 'Update ready', detail: `${version} is downloaded.`, progress: null, restarting: false, action: update }
    }
    case 'error':
      return { tone: 'err', title: 'Update failed', detail: s.error || 'The update failed.', progress: null, restarting: false,
        action: { label: 'Try again', kind: 'update' } }
    default:        // available · checking(앞에서 본 판이 아직 유효하다)
      return { tone: 'info', title: 'Update available', detail: `${version} · you have ${s.current}.`, progress: null, restarting: false,
        action: s.page ? { ...update, label: 'Download' } : update }
  }
}

// 새 판의 변경 사항 평문 목록 — limit 을 주면 앞쪽만 자른다(팝오버 미리보기).
export function updateNotes(s, limit = Infinity) {
  if (!s || !Array.isArray(s.releaseNotes)) return []
  const items = s.releaseNotes.map((line) => (typeof line === 'string' ? line.trim() : '')).filter(Boolean)
  return Number.isFinite(limit) && limit >= 0 ? items.slice(0, limit) : items
}

// 방금 설치된 업데이트의 한 번짜리 안내 정보 — {from, to, notes} | null.
export function justUpdatedInfo(s) {
  if (!s || s.disabled || !s.justUpdated || typeof s.justUpdated !== 'object') return null
  const to = typeof s.justUpdated.to === 'string' ? s.justUpdated.to.trim() : ''
  if (!to) return null
  const from = typeof s.justUpdated.from === 'string' ? s.justUpdated.from.trim() : ''
  const notes = Array.isArray(s.justUpdated.notes)
    ? s.justUpdated.notes.map((line) => (typeof line === 'string' ? line.trim() : '')).filter(Boolean)
    : []
  return { from, to, notes }
}

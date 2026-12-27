// Agent Teams 상세와 팀 가져오기 알림의 글을 정하는 순수 판정(UI8 S54 · S73) - 최근 run 한 줄 · 붙은 Bundle 한 줄 · 가져온 뒤 토스트 한 줄.
// React 도 document 도 부르지 않는다 - 노드 시험이 표로 잰다(tests/surface/test_team_copy_logic.py).
// run id · Bundle id 는 사람 말이 아니라서 여기서 만든 글에는 싣지 않는다(C12 · P2). 호출 쪽이 접힌 Technical details 에 둔다.
import { fmtWhen, humanizeId, nameFromId, statusLabel } from './format.js'

/** run 상태 낱말(C5) - 끝난 run 은 `Done`, 나머지는 화면의 다른 자리와 같은 `statusLabel`. 표에 없는 날 열거 값은 읽기 좋게 푼다(`weird_status` -> `Weird Status`). */
export function runStatusWord(status) {
  if (status === 'completed' || status === 'done') return 'Done'
  const label = statusLabel(status)
  return label === status ? humanizeId(status) : label
}

/** 최근 run 단추의 글 - `Today 14:02 · Done · Rated 4/5`. 시각 · 상태 · 별점 중 모르는 조각은 빠지고, 셋 다 모르면 `Run`. run id 는 싣지 않는다.
 *  now 는 시험이 고정한다. */
export function recentRunLabel(row, now = Date.now()) {
  const rating = row?.rating
  const parts = [
    fmtWhen(row?.timestamp, now),
    runStatusWord(row?.status),
    Number.isFinite(rating) && rating > 0 ? `Rated ${rating}/5` : '',
  ].filter(Boolean)
  return parts.join(' · ') || 'Run'
}

/** 팀에 붙은 Bundle 한 줄 - `{ text, ids }`. 이름(`display_name`)을 다 알면 `Bundles: A, B`, 붙은 것이 없으면 `Bundles: None`.
 *  이름을 다 못 알면 수만 말한다(`2 bundles`) - library 는 `useLiveBundles` 의 `{ rows, error }` 다. 목록을 읽는 중이면 `ids` 는 비워(곧 이름으로 바뀐다)
 *  접힌 Technical details 가 깜빡이지 않게 하고, 목록을 못 읽었거나 붙은 Bundle 이 목록에 없을 때만 `ids` 를 돌려준다. */
export function bundleSummary(ids, library) {
  const attached = (Array.isArray(ids) ? ids : []).filter((id) => typeof id === 'string' && id)
  if (!attached.length) return { text: 'Bundles: None', ids: [] }
  const rows = Array.isArray(library?.rows) ? library.rows : null
  const count = `${attached.length} ${attached.length === 1 ? 'bundle' : 'bundles'}`
  if (!rows) return { text: count, ids: library?.error ? attached : [] }
  const names = attached.map((id) => rows.find((row) => row && row.id === id)?.display_name)
  if (names.some((name) => typeof name !== 'string' || !name.trim())) return { text: count, ids: attached }
  return { text: `Bundles: ${names.join(', ')}`, ids: [] }
}

const MISSING_SHOWN = 8
/** 팀 파일이 쓰는 에이전트가 이 PC 에 없을 때의 알림(D866) - `{ title, hint }`. 파일은 에이전트의 id 만 옮기므로 이름은 id 에서 읽고, 우리가 아는 CLI 는 서버가 준
 *  이름(`known[id].name`)이다. 다른 CLI 로 이어진 것(`now` - Cursor 는 Grok Build)은 새로 들일 수 없으니 만든 사람에게 옮겨 달라고 말한다(D862). */
export function missingAgentsNote(ids, known = {}) {
  const nameOf = (id) => known[id]?.name || nameFromId(id, ids)
  const title = `This team needs ${ids.length === 1 ? 'an agent' : 'agents'} you don't have`
  const moved = ids.find((id) => known[id]?.now)
  if (moved) return { title, hint: `${nameOf(moved)} is now ${known[moved].now}. Ask who made the team to move it.` }
  const names = ids.slice(0, MISSING_SHOWN).map(nameOf)
  const more = ids.length > names.length ? ` and ${ids.length - names.length} more` : ''
  return { title, hint: `Add ${names.join(', ')}${more} in Agent Hub, then import the team again.` }
}

/** 팀을 가져온 뒤 토스트 한 줄 - `Imported {이름}` + (복사본이면 ` as a copy`) + (읽어 볼 것이 있으면 ` · 2 items need review`).
 *  읽어 볼 것은 결과 창이 목록으로 보이는 꺼진 모델 · 설정을 걷은 노드 · 경고의 합이다. 들인 자산 · 등록한 모델의 수는 말하지 않는다(결과 창이 가진다).
 *  review 는 그 합이다 - 호출 쪽은 이 수가 아니라 자기의 결과 창 판정으로 `View` 를 건다. */
export function importedLine(res, name) {
  const count = (list) => (Array.isArray(list) ? list.length : 0)
  const review = count(res?.disabled_models) + count(res?.neutralized_nodes) + count(res?.warnings)
  const shown = String(name ?? '').trim()
  const head = `Imported ${shown || 'the agent team'}${res?.id_remapped ? ' as a copy' : ''}`
  return { text: review ? `${head} · ${review} ${review === 1 ? 'item needs' : 'items need'} review` : head, review }
}

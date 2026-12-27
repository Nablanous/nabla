// 개인 에이전트가 쓸 수 있는 것(D813)의 순수 판정과 저장. 이 PC 의 에이전트 · 팀 · 프로젝트는 고르지 않아도 모두 쓰므로 남는 것은 둘이다.
//   · 파일을 고쳐도 되는가 - 연결마다 하나, 원격 앱은 앱마다 하나다. 처음에는 읽기만 한다.
//   · 예전에 사람이 좁혀 둔 범위 - 그대로 지킨다. 얼마나 좁은지 말하고 한 번에 푼다.
// `who` 는 `{caller}`(PC Home 으로 온 원격 앱의 id) 또는 `{connection}`(이 PC 의 연결 id)이다. 저장하는 길이 서로 다르다. React · api.js 를 부르지 않는다 - 부르는 쪽이 `api` 를 준다.

/** 파일을 고쳐도 되는가 - 원격 앱에 제 값이 없으면 그 앱들이 함께 지나는 연결(`home`)의 값이다 */
export const canEditFiles = ({ caller = null, connection = null, home = null }) => (caller ? caller.max_permission || home?.max_permission : connection?.allow?.max_permission) === 'edits'

// 서버의 `PUT` 은 문서 전체를 갈아 끼운다 - 방금 읽은 문서에서 그 칸만 고친다
async function change(api, id, allow) {
  const doc = await api.connection(id)
  return api.putConnection(id, { ...doc, allow: { ...(doc.allow || {}), ...allow } })
}

export function saveCanEdit(api, { caller, connection }, on) {
  const allow = { max_permission: on ? 'edits' : 'plan' }
  return caller ? api.connect.updatePcHomeCaller(caller, allow) : change(api, connection, allow)
}

/** 좁혀 둔 범위를 걷는다 - 이제부터 새로 생기는 에이전트 · 팀 · 프로젝트도 쓴다 */
export const allowAll = (api, { caller, connection }) => (caller ? api.connect.updatePcHomeCaller(caller, { allow_all: true }) : change(api, connection, { all: true }))

const KINDS = ['projects', 'agents', 'teams']
/** 좁혀 둔 범위의 글 - `3 of 5 projects · 2 of 9 agents`. `limits` 는 서버가 좁은 것만 싣는 `{projects: [쓸 수 있는 수, 전체], …}` 이다. 모두 쓰면 '' */
export const limitsText = (limits) => KINDS.filter((kind) => limits?.[kind]).map((kind) => `${limits[kind][0]} of ${limits[kind][1]} ${limits[kind][1] === 1 ? kind.slice(0, -1) : kind}`).join(' · ')

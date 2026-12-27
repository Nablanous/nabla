// 기억이 나온 일 - 서버가 찍은 기억의 출처를 Tasks 의 ref(D590)로 옮긴다. 기억 카드의 `Open in Tasks` 가 쓴다(Multiplayer A · D - 사람이 에이전트의 후보를
// 확정하기 전에 그 기억이 쓰인 일을 본다). 이 파일은 Tasks 계약의 소비자다 - ref 의 문법은 `backend/task_board.py` 의 `_REF` 를 따르고, 계약을 고치지 않는다.
// 쓰기의 과제는 저장소의 `Caller.primary_task` 차례대로 Inbox Task(`task_…`) → Chat 대화(`chat:<id>`) → run(`run:<id>`)이고 Tasks 의 ref 는 `task_…` · `chat-<id>` ·
// `run-<id>` 다. 목록의 출처(`provenance`)는 과제 범위 기억의 과제와 첫 쓰기의 세션 · run 뿐이다 - 개인 범위로 Inbox Task 의 run 에서 쓴 기억은 목록만으로는 run 으로
// 보이지만 Tasks 의 일은 그 Task 다. 그래서 누를 때 그 기억 하나를 읽어(`GET /api/memory/{id}` 의 `sources` - 쓴 차례) 첫 쓰기의 과제로 정한다.
// Del 의 설계 대화와 run 은 Tasks 에 서지 않으므로(D590) 고리를 내지 않는다. 재개된 run(사슬의 뿌리가 아닌 run)은 지금의 계약이 풀지 못해 상세가 "찾지 못함" 을
// 보인다
import { apiFetch, seg } from '../api.js'

const TASK = /^task_[0-9a-f]{32}$/
const CHAT = /^chat:([A-Za-z0-9][A-Za-z0-9_.-]{0,127})$/
const RUN = /^run:([A-Za-z0-9][A-Za-z0-9_-]{0,63})$/
const RUN_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/
const PLATFORM = new Set(['del', 'nabla'])

export const SOURCE_TITLE = 'Open the work this memory was saved in'

function fromKey(key) {
  if (typeof key !== 'string') return null
  if (TASK.test(key)) return { ref: key, kind: 'task' }
  const chat = CHAT.exec(key)
  if (chat) return { ref: `chat-${chat[1]}`, kind: 'chat' }
  const run = RUN.exec(key)
  return run ? { ref: `run-${run[1]}`, kind: 'run' } : null
}

function fromWrite(write) {
  const w = write && typeof write === 'object' ? write : {}
  if (PLATFORM.has(String(w.agent || ''))) return null
  const session = typeof w.session_id === 'string' ? w.session_id.split('/')[0] : null
  for (const key of [w.task_id, session]) {
    const found = fromKey(key)
    if (found) return found
  }
  return typeof w.run_id === 'string' && RUN_ID.test(w.run_id) ? { ref: `run-${w.run_id}`, kind: 'run' } : null
}

/** 에이전트(또는 연결)가 쓴 기억인가 - 사람이 쓴 기억(`origin: human`)은 과제 범위여도 고리를 내지 않는다(사람은 Settings 에서 쓴다, 일 안에서가 아니다) */
function byAgent(prov) {
  if (prov.origin === 'human') return false
  return Boolean(prov.agent || prov.connection) && !PLATFORM.has(String(prov.agent || ''))
}

/** 목록만으로 아는 쓰인 일 - 단추를 세울지 이것으로 정한다. `{ ref, kind }`, 또는 연결이 쓴 기억처럼 목록에는 일이 없지만 첫 쓰기에 있을 수 있으면
 * `{ ref: null, kind: 'unknown' }`(연결의 세션은 `connection:<id>` 이고 run 이 없다 - Task 하나에 묶인 연결이면 첫 쓰기의 과제가 그 Task 다, 교차 검토 2회차 P2),
 * 아니면 null(사람이 쓴 기억 · Del 이 쓴 기억 · 출처가 없는 기억) */
export function memorySource(memory) {
  const prov = memory && typeof memory.provenance === 'object' && memory.provenance ? memory.provenance : {}
  if (!byAgent(prov)) return null
  return fromKey(memory?.task_id) || fromWrite(prov) || (prov.connection ? { ref: null, kind: 'unknown' } : null)
}

/** 기억 하나의 온전한 글과 출처 */
export async function readMemory(id) {
  const response = await apiFetch('/api/memory/' + seg(id))
  if (!response.ok) throw new Error(`memory ${response.status}`)
  return response.json()
}

/** 누를 때의 쓰인 일 - 과제 범위의 Inbox Task 면 그대로, 아니면 그 기억의 첫 쓰기(`sources[0]`)의 과제로 정한다. 쓰기 원장이 비면(옛 기억) 목록의 것이고,
 * 목록에도 첫 쓰기에도 일이 없으면 null 이다(어느 일에서도 쓰이지 않았다).
 * 읽기가 실패하면 던진다 - 목록의 run 으로 대신 가면 Inbox Task 의 run 이 "찾지 못함" 이 된다(Tasks 는 Task 에 든 run 을 따로 세우지 않는다) */
export async function resolveMemorySource(memory, { read = readMemory } = {}) {
  const listed = memorySource(memory)
  if (!listed || listed.kind === 'task' || !memory?.id) return listed
  const doc = await read(memory.id)
  const first = Array.isArray(doc?.sources) && doc.sources.length ? fromWrite(doc.sources[0]) : null
  return first || (listed.ref ? listed : null)
}

// 본인의 다른 컴퓨터에서 도는 대화에 선 Routine 카드의 길(D886 · D918) - 그 컴퓨터의 것을 읽고 거기서 켜고 돌리고 설정 요청을 승인한다. 이 컴퓨터에는 아무것도 생기지 않는다.
// 규칙은 이 컴퓨터의 카드와 같은 routineCards.js 이고 문은 그 컴퓨터의 `backend/away_cards.py` 다. 고치기와 끄기는 그 컴퓨터의 Routines 에서 한다.
import { computerApi } from '../../api.js'
import { agentRoutineRows } from '../../lib/routinesCopy.js'
import { reading, sending } from './awayDoor.js'
import { routinesOf, setupsOf, valueOf } from './routineCards.js'

const PACE = { look: 20_000, running: 5_000 }
const listed = (one) => (one ? [one] : [])

const routines = new Map()
/** 그 컴퓨터(Connect 의 `device_id`)의 Routine 카드 - 컴퓨터마다 늘 같은 객체다 */
export function awayRoutines(deviceId) {
  if (!routines.has(deviceId)) {
    const { cards } = computerApi(deviceId)
    routines.set(deviceId, Object.freeze({
      ...routinesOf({
        read: async (id) => {
          const found = await cards.routine(id).catch(reading).catch((error) => { if (error.status !== 404) throw error })
          const [row] = found ? agentRoutineRows([found.routine]) : []
          return row ? valueOf(row, { roster: listed(found.agent), models: found.models, teams: listed(found.team), projects: listed(found.project) }) : null
        },
        on: (id, seen) => cards.turnRoutineOn(id, seen).catch(sending),
        start: (id, seen) => cards.runRoutine(id, seen).catch(sending),
        pace: PACE,
      }),
      setup: setupsOf({
        read: async (id, set) => {
          const found = await cards.setupRequest(id, set).catch(reading)
          return {
            view: found?.request,
            names: { roster: found?.agents ?? [], models: found?.models, teams: found?.teams ?? [], projects: found?.projects ?? [] },
          }
        },
        approve: (id, seen, set) => cards.approveSetup(id, seen, set).catch(sending),
        decline: (id) => cards.declineSetup(id).catch(sending),
        pace: PACE,
      }),
    }))
  }
  return routines.get(deviceId)
}

// 방이 말하는 곳(D780 · D885) - 이 PC 의 `api`, 내가 들어간 남의 팀(`joinedApi`), 또는 본인의 다른 컴퓨터(`computerApi`)다. 방 안의 칸들(입력칸 · 세션 · 공유 세션 · Tasks · 맡은 일)은
// 어느 쪽인지 묻지 않고 이것을 부른다.
import { createContext, useContext } from 'react'
import { api } from '../../api.js'

export const HostApi = createContext(api)
export const useHostApi = () => useContext(HostApi)

/** 이 방이 사는 본인의 다른 컴퓨터(`place.own` - `{deviceId, computer, environmentId, organization_id, off}`). 이 PC 의 방과 남의 팀의 방에서는 null 이다 */
export const HomeComputer = createContext(null)
export const useHomeComputer = () => useContext(HomeComputer)

/** 이 창의 기억(쓰던 글 · 방의 마지막 모습 · 고른 에이전트)의 열쇠. 같은 저장소의 프로젝트는 두 컴퓨터에서 id 가 같으므로 본인의 다른 컴퓨터의 것에는 그 컴퓨터를 단다 */
export const hostKey = (host, key) => (host?.at ? `${key}.${host.at}` : key)

const OUT_OF_REACH = new Set(['computer_offline', 'unreachable', 'connection_lost', 'computer_slow', 'not_connected'])
/** 본인의 다른 컴퓨터에 지금 닿지 못한다는 답인가(backend/connect_own.py) - 꺼졌거나 길이 끊겼다. 마지막 모습을 두고 다시 묻는다 */
export const outOfReach = (code) => OUT_OF_REACH.has(code)
/** 그 까닭 한 줄 - 꺼졌다고 확인된 때만 꺼졌다고 말한다 */
export const unreachedText = (home) => (home.off ? `${home.computer} is offline` : `Can't reach ${home.computer}`)

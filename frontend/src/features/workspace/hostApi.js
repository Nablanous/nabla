// 방이 말하는 곳(D780) - 이 PC 의 `api`, 또는 내가 들어간 남의 팀(`joinedApi`)이다. 방 안의 칸들(입력칸 · 공유 세션 · Tasks · 맡은 일)은 어느 쪽인지 묻지 않고 이것을 부른다.
import { createContext, useContext } from 'react'
import { api } from '../../api.js'

export const HostApi = createContext(api)
export const useHostApi = () => useContext(HostApi)

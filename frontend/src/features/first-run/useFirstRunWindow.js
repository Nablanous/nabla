import { useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { createFirstRunWindow } from './firstRunWindow.js'

export const firstRunWindow = createFirstRunWindow({
  readRecord: () => api.onboarding(),
  saveRecord: (state) => api.saveOnboarding(state),
})

export function useFirstRunWindow() {
  return useSyncExternalStore(firstRunWindow.subscribe, firstRunWindow.getState, firstRunWindow.getState)
}

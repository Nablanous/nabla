// Tasks 한 목록(D900). 프로젝트를 고른 뒤에도 다른 프로젝트로 바꾸는 길은 남긴다.
import { fmtWhen } from './format.js'
import { NO_PROJECT, statusWord } from './taskBoard.js'

const activity = item => Date.parse(item.updated_at || item.started_at) || 0
const newest = (a, b) => activity(b) - activity(a)
export const projectKey = item => (item.home ? item.home.id + '/' : '') + (item.project?.id || NO_PROJECT)
export const taskKey = item => projectKey(item) + '/' + item.ref

export function taskList(items, filter, now) {
  const midnight = new Date(now).setHours(0, 0, 0, 0)
  const projects = new Map()
  const working = [], done = [], earlier = []
  const seen = new Set()
  for (const item of items) {
    const live = ['working', 'running', 'waiting'].includes(item.status)
    if ((item.source === 'chat' || item.source === 'session') && !live) continue
    const id = projectKey(item)
    // 다시 배정된 일이 두 읽기에 잠시 걸쳐도 한 번만 보인다. 다른 컴퓨터의 같은 ref 는 다른 일이다.
    const unique = (item.home?.deviceId || '') + '/' + item.ref
    if (seen.has(unique)) continue
    seen.add(unique)
    if (!projects.has(id)) projects.set(id, { id, name: item.project?.name || 'No project', at: 0, todo: [] })
    const project = projects.get(id)
    project.at = Math.max(project.at, activity(item))
    if (live) working.push(item)
    else if (item.status === 'not_started') project.todo.push(item)
    else if (activity(item) >= midnight) done.push(item)
    else earlier.push(item)
  }
  const ordered = [...projects.values()].sort((a, b) => b.at - a.at)
  const selected = projects.has(filter) ? filter : ''
  const visible = item => !selected || projectKey(item) === selected
  const waiting = item => Number(item.status === 'waiting')
  return {
    projects: ordered, selected,
    working: working.filter(visible).sort((a, b) => waiting(b) - waiting(a) || newest(a, b)),
    todo: ordered.flatMap(p => p.todo).filter(visible),
    done: done.filter(visible).sort(newest), earlier: earlier.filter(visible).sort(newest),
  }
}

export function taskTime(item, now, member) {
  if (item.status === 'waiting') return item.waiting || (member ? 'Waiting for the owner' : 'Waiting for you')
  if (item.status === 'running' || item.status === 'working') {
    const seconds = Math.max(0, Math.floor((now - Date.parse(item.started_at || item.updated_at)) / 1000))
    if (!Number.isFinite(seconds)) return ''
    if (seconds < 60) return seconds + 's'
    if (seconds < 3600) return Math.floor(seconds / 60) + 'm'
    return Math.floor(seconds / 3600) + 'h'
  }
  if (item.status === 'not_started') return item.ended || ''
  if (item.status !== 'done') return statusWord(item)
  return fmtWhen(item.updated_at || item.started_at, now).replace(/^Today /, '')
}

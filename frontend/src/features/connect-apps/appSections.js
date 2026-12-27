import { agentOuterName } from '../../lib/agentCard.js'
import { groupByCategory, searchApps } from '../marketplace/catalogView.js'
import { onlyReads } from './connectionsModel.js'

export const ALL_APPS = 'All apps'

const POPULAR = 10
const PREVIEW = 6

export const nameOf = (agent) => agentOuterName(agent.name, agent.id)

export const usersOf = (app, agents) => agents.filter((agent) => app.agents[agent.id]?.code !== 'agent_unsupported')

const isAt = (state, app, agent) => app.agents[agent.id]?.state === state

const isAdded = (app, agent) => isAt('connected', app, agent) || isAt('needs_sign_in', app, agent)

/** 아직 어느 에이전트에도 없는 앱의 앞 몇 개 */
export const addableOf = (apps, agents) => apps.filter((app) => usersOf(app, agents).length && !agents.some((agent) => isAdded(app, agent))).slice(0, PREVIEW)

// 앱의 설명은 앱이 할 수 있는 일 전부라, 그 줄의 에이전트가 읽기만 하면 읽는 일만 적는다
const row = (key, app, agents) => ({
  key, app, agents, line: agents.length && agents.every((agent) => onlyReads(app, agent)) ? `Read-only · ${app.reads}` : undefined,
})

// 아무도 못 쓰는 앱은 묶음의 끝에 선다
function rowsOf(apps, agents) {
  const rows = apps.map((app) => row(app.id, app, usersOf(app, agents)))
  return [...rows.filter(({ agents: users }) => users.length), ...rows.filter(({ agents: users }) => !users.length)]
}

const rowsAt = (state, apps, agents) => apps.flatMap((app) => (
  agents.filter((agent) => isAt(state, app, agent)).map((agent) => row(`${app.id} ${agent.id}`, app, [agent]))
))

// `All apps` 도 앞의 몇 개 다음에는 묶음의 차례다
function groupsOf(apps) {
  const popular = apps.slice(0, POPULAR)
  const groups = groupByCategory(apps).map(({ label, apps: all }) => ({ title: label, more: label, all, others: all.filter((app) => !popular.includes(app)) }))
  return [
    { title: 'Popular', more: ALL_APPS, some: popular, all: [...popular, ...groups.flatMap(({ others }) => others)] },
    ...groups.map(({ others, ...group }) => ({ ...group, some: others.slice(0, PREVIEW) })),
  ]
}

function firstPage(apps, agents, groups) {
  const waiting = rowsAt('needs_sign_in', apps, agents)
  const onlyWaiting = (app) => waiting.some((row) => row.app === app) && !agents.some((agent) => isAt('connected', app, agent))
  return [
    { title: 'Almost ready', ruled: true, rows: agents.length > 1 ? waiting.map((row) => ({ ...row, line: nameOf(row.agents[0]) })) : waiting },
    ...groups.map(({ title, more, some }) => ({ title, more, rows: rowsOf(some.filter((app) => !onlyWaiting(app)), agents) })),
  ]
}

function pick(apps, agents, { tab, query, group }) {
  if (query) return [{ title: '', rows: rowsOf(searchApps(apps, query), agents) }]
  if (tab === 'connected') {
    return agents.map((agent) => ({ title: agents.length > 1 ? nameOf(agent) : '', rows: rowsAt('connected', apps, [agent]) }))
  }
  const groups = groupsOf(apps)
  const page = groups.find(({ more }) => more === group)
  return page ? [{ title: page.more, isPage: true, rows: rowsOf(page.all, agents) }] : firstPage(apps, agents, groups)
}

/** 지금 보기(`tab` · `query` · `group`)의 묶음. 줄의 `agents` 는 그 줄에서 앱을 이을 에이전트이고, `line` 이 없으면 앱의 설명을 적는다 */
export const sectionsOf = (apps, agents, view) => pick(apps, agents, view).filter(({ rows }) => rows.length)

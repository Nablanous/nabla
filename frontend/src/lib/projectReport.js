// 프로젝트를 맡은 개인 에이전트의 보고(D813)의 순수 판정 - Nabla 가 붙인 사실(`source.facts`)을 묶음으로 세운다. 방의 보고 칸과 Inbox 의 보고가 함께 쓴다.
// React · api.js · 브라우저 전역을 쓰지 않는다(node 가 그대로 불러 잰다 - tests/node/project-manager.test.mjs).

// 사람이 먼저 알아야 하는 차례다 - 서버의 `facts.KINDS` 와 같다
const GROUPS = [['needs_you', 'Needs you'], ['failed', 'Failed'], ['done', 'Done'], ['in_progress', 'Running']]

/** 프로젝트 보고의 출처 `{project_id, project, sender, next, facts}` - 다른 보고면 null */
export const projectSource = (report) => (report?.source?.kind === 'project' ? report.source : null)

/** 사실의 묶음 `[{id, label, count, rows}]` - 빈 묶음은 없다. 이름을 적은 스레드(`rows`)는 앞의 몇 개뿐이라 수가 더 클 수 있다 */
export const factGroups = (facts) => GROUPS.map(([id, label]) => ({ id, label, count: facts?.counts?.[id] || 0, rows: facts?.[id] || [] })).filter(({ count }) => count > 0)

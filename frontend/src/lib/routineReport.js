// Routine 의 소식(D868)의 순수 판정 - 결과가 있는 소식인지, 결과를 내지 못했으면 무엇이라 말할지, 읽은 사람이 무엇을 들고 Chat 으로 갈지. Inbox 의 줄과 상세가 함께 쓴다.
// React · api.js · 브라우저 전역을 쓰지 않는다(node 가 그대로 불러 잰다 - tests/node/routine-report.test.mjs).
import { MAX_PROMPT_DRAFT_LENGTH } from '../features/engine-chat/engineChat.js'
import { whyWords } from './routineRows.js'

const ENDED = { hard_stop_blocked: 'Its change needs your review', parse_error: "Its report couldn't be read", verification_failed: "Its work didn't pass the check",
  aborted_budget: 'It reached its call limit', skipped: "It couldn't start" }
const CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g  // eslint-disable-line no-control-regex

/** 소식의 출처 `{routine_id, routine, sender, agent_id | team_id, thread_id | run_id, folder?, result?, reason?, detail?}` - 다른 보고면 null */
export const routineSource = (report) => (report?.source?.kind === 'routine' ? report.source : null)

/** 실행의 화면이 말할 물음과 답 - Routine 의 실행이면 사람이 쓴 과제와, 보고의 꼴(JSON)에서 꺼낸 제목과 본문이다. 다른 실행은 적힌 그대로다 */
export const askedIn = (run) => run?.origin?.task || run?.query || ''
export function answerIn(run) {
  const said = run?.final_output || ''
  if (!run?.origin?.automation_id) return said
  try {
    const { report } = JSON.parse(said.trim().replace(/^```(?:json)?\s*\n([\s\S]*)\n```$/, '$1'))
    if (typeof report?.title === 'string' && typeof report?.body === 'string') return `**${report.title}**\n\n${report.body}`
  } catch { /* 글로 온 답이다 */ }
  return said
}

/** 결과를 내지 못한 까닭 한 줄 - 결과가 있는 소식이면 '' */
export const troubleWords = (source) => (source?.result ? whyWords(source) || ENDED[source.result] || "It didn't finish" : '')

const cut = (text, room) => (text.length > room ? `${text.slice(0, room - 1).trimEnd()}…` : text)

/** 대화가 없는 실행의 보고를 들고 Chat 으로 갈 때 입력창에 채울 글 - 보고를 인용하고, 사람이 쓸 말은 마지막 줄에 바로 이어진다 */
export function askAbout(report) {
  const quoted = [`**${report.title}**`, '', ...String(report.body || '').trim().split(/\r\n?|\n/)].map((line) => `> ${line}`.trimEnd()).join('\n')
  const start = `Report from ${report.source.routine}:\n\n`
  const end = '\n\nAbout this report:'
  return `${start}${cut(quoted, MAX_PROMPT_DRAFT_LENGTH - start.length - end.length)}${end}`.replace(CONTROL, '')
}

/** 짓는 Routine 이 없는 제안을 Chat 에서 시작할 때 입력창에 채울 글 - 명세 그대로다. 고치고 보내는 것은 사람이다 */
export function startProposal(item, routine) {
  const spec = item.approved_spec || item.spec
  const parts = [`Do this proposal from ${routine}:`, `**${item.title}**`, item.summary, spec === item.summary ? '' : spec]
  return cut(parts.filter(Boolean).join('\n\n').replace(/\r\n?/g, '\n').replace(CONTROL, ''), MAX_PROMPT_DRAFT_LENGTH)
}

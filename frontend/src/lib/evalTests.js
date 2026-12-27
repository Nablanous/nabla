// 평가로 치른 시험의 말(D806) - Evals 화면의 Results 가 쓴다. 셈과 고름은 서버의 것이고(`GET /api/evals/{id}/runs` · `GET /api/eval-runs/{id}`) 여기는 한 줄로 옮길 뿐이다. 순수 모듈.
import { effortName } from './chatStatus.js'
import { firstLine } from './evalRules.js'
import { relTime } from './format.js'
import { said } from './swarm.js'
import { modelName } from './swarmLabels.js'

const MISSED = { wrong: 'Wrong', unsure: 'Not graded', lost: 'No answer' }
const share = ({ right, graded }) => (graded ? `${right} of ${graded} right` : 'Nothing graded')

/** 접힌 줄의 사실 - 그 에이전트의 원래 설정(첫 설정)이 맞힌 수와 언제였나. 끝나지 않았으면 도는가 멈췄는가다 */
export const testNote = ({ done, running, setups, created_at: at }) => `${done ? share(setups[0]) : running ? 'Working' : 'Not finished'} · ${relTime(at)}`

/** 그 설정의 모델과 강도 - 어느 하네스인지는 이름(`On Codex`)이 말한다 */
const runsOn = ({ harness, entry, model, effort }, models) => [model ? modelName(`${entry}:${model}`, models) : harness, effortName(effort)].filter(Boolean).join(' · ')

/** 견준 설정들. 우연일 수 있는 차이로 남긴 것에는 권하는 표지를 달지 않는다 */
export function testLines({ setups, result }, models) {
  const scores = new Map(result.setups.map((line) => [line.key, line]))
  const best = result.pick && result.pick.because !== 'chance' ? result.pick.key : null
  return setups.map((setup) => ({ key: setup.key, title: setup.title, runsOn: runsOn(setup, models), share: share(scores.get(setup.key)), best: setup.key === best }))
}

/** 숫자만 보면 놓치는 것들. 까닭의 첫 글은 줄에 이미 선 맞힌 수다 */
export const testWords = ({ result }) => [...(result.pick?.why.slice(1) ?? []), ...result.notes.map(({ text }) => text)]

/** 맞히지 못한 답 - 문제마다 */
export function missedAnswers({ tasks, setups, rows }) {
  const titles = new Map(setups.map(({ key, title }) => [key, title]))
  return tasks.flatMap(({ id, task }) => {
    const lines = rows.filter((row) => row.case === id && MISSED[row.state]).map((row) => ({
      key: row.piece, setup: titles.get(row.setup), word: MISSED[row.state], notes: [row.got && `Answered ${row.got}`, said(row.reason)].filter(Boolean),
    }))
    return lines.length ? [{ id, task: firstLine(task), lines }] : []
  })
}

const setupOf = ({ setups }, key) => setups.find((row) => row.key === key)

/** 바꾸자고 한 설정을 옮기는 단추 - 같은 하네스면 그 에이전트를 바꾸고, 다르면 새로 만든다. 옮길 수 없으면 null */
export const applyLabel = (test) => (!test.use ? null : test.use.how === 'change' ? 'Use this setup' : `New agent on ${setupOf(test, test.use.setup).harness}`)

/** 옮긴 뒤의 한 줄 */
export function appliedLine(test, models) {
  const { used } = test
  if (!used) return null
  if (used.how === 'change') return `Changed to ${runsOn(setupOf(test, used.setup), models)}`
  return `Created ${used.name}${used.left_out.length ? ` without ${used.left_out.join(', ')}` : ''}`
}

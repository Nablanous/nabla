// Agents 화면(Agent Hub 위 구역)의 글을 정하는 순수 판정(UI5) - 토스트 한 줄 · Setup 띠의 문제 줄 · Test 결과 한 줄.
// 내장 Del 상세의 모델 줄은 엔진 목록의 Del 줄이 말한다(D673 - 고르는 칸과 그 판정 파일은 걷었다).
// React 도 document 도 부르지 않는다 - 노드 시험이 표로 잰다(tests/surface/test_agents_copy_logic.py). 이름을 화면 모양으로 바꾸는 일(`displayName` 은
// document 를 쓴다)은 호출 쪽이 `nameOf` 로 넘긴다.
// 서버 문장은 고치지 않는다(백엔드 변경 0) - 사람이 읽을 까닭만 한 줄에 싣고(studioError.js), 원문은 호출 쪽이 접힌 `Details` · `Technical details` 안에 그대로 둔다.
// 토스트와 시험 결과의 머리 줄은 서버 문장 속 주소를 `…` 로 뺀 뒤 싣는다(D703 - 글과 그 title 에 메일이 없다).
import { clipOutsideEmails, redactEmails, stripLeadOutsideEmails } from './privateText.js'
import { studioError, testFailure } from './studioError.js'

export const PROBE_ANSWER_MAX = 60

// 행마다 되풀이되는 예상된 오류 - 실측 argv 도 launch 도 없는 행(카탈로그에서는 dsh)은 adopt-all 마다 같은 말을 한다(harness_catalog._pty_manifest).
// Rescan 의 토스트에 띄우지 않는다. 그 행은 Add agent 창에서 재고 들인다.
export const EXPECTED_ADOPT_ERROR = 'has neither a measured argv nor a launch command'

const plainName = (agent) => agent?.name || agent?.id

/** 자동 등록의 결과 한 줄(D110) - 들인 것이 없으면 null. 진입의 자동 등록과 Rescan 이 같은 문장을 쓴다.
 *  하나면 `Added {이름}`, 여럿이면 `Added {n} agents`. 카탈로그의 실측 argv 로 새로 만든 모델은 서버가 꺼 둔다(`disabled_models`) -
 *  그 수를 ` · {k} needs review` 로 말하고, 켜는 길은 그 에이전트 화면의 Review and enable 이다. */
export function adoptedLine(out, nameOf = plainName) {
  const added = Array.isArray(out?.added) ? out.added : []
  const n = added.length
  if (!n) return null
  const off = Array.isArray(out?.disabled_models) ? out.disabled_models.length : 0
  const name = n === 1 ? String(nameOf(added[0]) ?? '').trim() : ''
  const head = n === 1 ? (name ? `Added ${name}` : 'Added 1 agent') : `Added ${n} agents`
  return off ? `${head} · ${off} ${off === 1 ? 'needs' : 'need'} review` : head
}

/** Rescan 이 실패했다 */
export const failedLine = (reason) => studioError(redactEmails(reason), { doing: 'rescan' }).line

/** Agent Hub 줄의 ⋯ 에서 Chat 에 켜고 끄기가 실패했다 */
export const chatChangeFailedLine = (reason) => studioError(redactEmails(reason), { doing: 'change Chat' }).line

/** Rescan(S19)의 한 줄 - 들인 것이 있으면 `adoptedLine` 의 문장, 없으면 새것 없음. 예상된 오류를 뺀 행 오류가 남고 들인 것이 없으면 실패로 말한다
 *  (첫 오류의 까닭). 실패는 오류 토스트(`{ text, tone }`)다. */
export function rescanLine(out, nameOf = plainName) {
  const added = adoptedLine(out, nameOf)
  if (added) return added
  const errors = (Array.isArray(out?.errors) ? out.errors : []).filter((e) => !String(e?.error || '').includes(EXPECTED_ADOPT_ERROR))
  if (errors.length) return { text: failedLine(errors[0]?.error), tone: 'err' }
  return 'Nothing new on this computer'
}

/** 셸 터미널(Install · Sign in · Set key)이 끝난 뒤의 한 줄 - 표와 띠를 다시 읽었다는 말과 다음 단계. 다음 단계가 없으면 null. */
export function afterShellLine(next) {
  if (next === 'sign-in') return 'Rescanned — sign in next'
  if (next === 'probe') return 'Rescanned — add it, then run Test'
  return null
}

/** Git 을 받는 공식 페이지 - 띠와 프로젝트 창이 같은 곳으로 보낸다. 페이지가 보는 사람의 운영체제에 맞는 것을 먼저 보인다 */
export const GET_GIT = Object.freeze({ label: 'Get Git', href: 'https://git-scm.com/downloads' })

/** Setup 띠(S15)가 그릴 줄 - 막힌 것만이다. 서버가 못 답했거나(null) 막힌 것이 없으면 빈 목록이고 띠는 아무것도 그리지 않는다.
 *  서버가 `ok: false` 라고 **말한** 것만 센다(키가 없는 옛 응답은 모름이지 막힘이 아니다). dsh 는 dsh 에이전트가 있을 때만 막힘이다.
 *  줄: `{ id, text, link: { label, href } | null, install: 설치 명령 | null }` - 설치 명령은 셸에 타이핑만 하는 길이라 줄에는 명령 글을 싣지 않는다(버튼이 연다). */
export function setupProblems(setup, roster) {
  if (!setup || typeof setup !== 'object') return []
  const out = []
  if (setup.git && setup.git.ok === false) {
    out.push({ id: 'git', text: "Git isn't installed. Agents that work in a folder need it.",
      link: { ...GET_GIT }, install: null })
  }
  if (setup.node && setup.node.ok === false) {
    out.push({ id: 'node', text: "Node.js isn't installed. Some agents need it.",
      link: { label: 'Get Node.js', href: 'https://nodejs.org' }, install: null })
  }
  const list = Array.isArray(roster) ? roster : []
  if (setup.dsh && setup.dsh.ok === false && list.some((a) => a && a.runtime === 'dsh')) {
    out.push({ id: 'dsh', text: "dsh isn't installed. Agents built on it need it.", link: null,
      install: typeof setup.dsh.install === 'string' && setup.dsh.install ? setup.dsh.install : null })
  }
  return out
}

/** Test 결과의 머리 한 줄(S24) - `{ text, tone }`. 성공은 `Works · 3.2s`(시간을 모르면 `Works`), 실패는 `Didn't work` 와 사람이 읽을 까닭이다.
 *  원문은 호출 쪽이 접힌 `Details` 에 그대로 둔다. 사용량 초과는 호출 쪽이 배지로 말한다(여기서 가르지 않는다). */
export function probeHeadline(res) {
  if (!res) return null
  if (res.ok) return { text: res.seconds != null ? `Works · ${res.seconds}s` : 'Works', tone: 'ok' }
  return { text: testFailure(redactEmails(res.reason || res.error)).line, tone: 'err' }
}

// 답 표시용 - 스트림 조각이 불릿 · 마크다운을 달고 오면(kimi `• NABLA_PROBE_OK`) 앞머리를 떼고 60자로 자른다. 주소에 든 장식 글자(`#@example.test` 의 `#`)는
// 남기고 주소 가운데서는 자르지 않는다 - 둘 다 주소를 판정 밖으로 내보낸다(D703)
const ANSWER_LEAD = /^[\s•·\-*>#`]+/

/** Test 가 받은 답의 한 줄(접힌 Details 의 `· "…"`) */
export function probeAnswer(answer) {
  return clipOutsideEmails(stripLeadOutsideEmails(String(answer || ''), ANSWER_LEAD).trim(), PROBE_ANSWER_MAX)
}

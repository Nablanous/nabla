// Studio 화면(Agent Hub · Workflows · Skills)의 실패 한 줄 - 공용 `errorText` 의 줄에서 알려 주는 것이 없는 까닭(공용 표가 대신 적는 고정 문장 · 못 했다고 되풀이하는 말)과
// 기계 말(종료 코드 · 신호 · 표준 출력 · 칸 경로 · 검증기의 문장 · JSON · 따옴표 친 id)을 떼고 `Couldn't <doing>` 만 남긴다. 원문은 `detail` 그대로라 접힌 `Details` 에 선다(components/studio/StudioError.jsx).
// 순수 함수다. 시험: tests/surface/test_studio_error_logic.py
import { errorText } from './errorText.js'

const MACHINE = /\bexited\b|\bexit (?:code|status)\b|\bnon-?zero\b|\brc=-?\d|\bstd(?:in|out|err)\b|\(code\b|\bfield (?:\(|required\b)|\b(?:input|string|list) should\b|\bextra inputs\b|\bJSON\b/i
const SIGNAL = /\bSIG[A-Z]{3,}\b/
const ID = /\bid '|'[a-z0-9]+([-_.:/][a-z0-9]+)+'/
const REPEATS = / — (?:could not|couldn't|failed to|unable to)\b/i
const UNSAID = [null, { status: 409 }, { status: 500 }]     // 서버가 까닭을 말하지 않은 실패

/** `{ line, detail, kind }` - 받는 값은 `errorText` 와 같고 `doing`('save the team')은 늘 넘긴다 */
export function studioError(e, options) {
  const problem = errorText(e, options)
  const unsaid = UNSAID.map((x) => errorText(x, options).line)
  const tellsWhy = !unsaid.includes(problem.line) && ![MACHINE, SIGNAL, ID, REPEATS].some((re) => re.test(problem.line))
  return tellsWhy ? problem : { ...problem, line: unsaid[0].split(' — ')[0] }
}

/** 연결 시험의 실패 - 성공의 `Works` 와 짝인 `Didn't work` 로 시작한다 */
export function testFailure(e) {
  const problem = studioError(e, { doing: 'test' })
  return { ...problem, line: problem.line.replace("Couldn't test", "Didn't work") }
}

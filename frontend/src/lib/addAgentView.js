// Add another account 창의 순수 판정 - 두 번째 계정을 들일 수 있는 카탈로그 행과, 들인 뒤의 한 줄이다. 이 PC 의 CLI 를 들이던 창(Install · Add · Sign in)의 판정은
// 그 창과 함께 걷었다(D699). 서버 어휘(`status`)는 그대로 읽는다. React import 없음 - 노드 시험이 부른다(tests/surface/test_add_agent_view_logic.py).

/** 이 PC 에 깔렸거나 이미 들인 상태 - 이때만 두 번째 계정을 들일 수 있다 */
const ON_THIS_PC = new Set(['installed_measured', 'installed', 'in_roster'])

/** 두 번째 계정을 들일 수 있는 행 - 계정 설정이 있고 깔렸거나 들인 것이다. 서버 순서를 지킨다. */
export const accountRows = (rows) => (Array.isArray(rows) ? rows : []).filter((row) => Boolean(row?.account_setup) && ON_THIS_PC.has(row.status))

/** 계정을 들였다는 줄 - 이름만 말한다(id 는 말하지 않는다). */
export const accountAdded = (name) => `Added ${String(name || '').trim() || 'the account'}.`

// 막힌 계정에 보일 조치(D483) - Settings 계정 줄과 Usage 카드가 **같은 규칙**을 쓴다. 순수 함수라 node 시험이 표로 잰다
// (tests/surface/test_account_draft_logic.py). 막힘의 종류와 풀 수 있는 길은 `usageBar.accountProblem` 이 말하고, 여기서는 화면이
// 실제로 가진 것(결제 주소 · 로그인 창을 열 수 있는가 · 폴더를 바꿀 수 있는 등록인가)과 맞춰 단추를 정한다.
//
// · billing      - 막힘이 결제 확인을 권하고(`plan-inactive` · `refused`), 그 회사의 결제 주소가 표(`usageBar.BILLING_URL`)에 있을 때.
// · login        - `plan-inactive` 가 아니고(다시 로그인해도 안 풀린다) 로그인 창을 열 수 있으며 아직 로그인 전이거나(`loggedIn !== true`) 막힘이 로그인을 권할 때.
// · changeFolder - 폴더를 바꿀 수 있는 등록(`relinkable`)이고 막힘이 폴더 바꾸기를 권하거나 로그아웃으로 확인됐을 때.
// · retry        - 다시 읽으면 풀릴 수 있을 때(등록 여부와 무관 - 표시 전용 계정도 다시 읽을 수 있다).
import { billingUrl } from '../../lib/usageBar.js'

export function fixActions({ problem = null, vendor = null, loggedIn = null, loginAvailable = false, relinkable = false } = {}) {
  const fixes = problem && Array.isArray(problem.fixes) ? problem.fixes : []
  const billingHref = fixes.includes('billing') ? billingUrl(vendor) : null
  const noLogin = problem && problem.kind === 'plan-inactive'
  return {
    billing: !!billingHref,
    billingUrl: billingHref,
    login: !noLogin && !!loginAvailable && (loggedIn !== true || fixes.includes('login')),
    loginLabel: problem && (problem.kind === 'login-expired' || (problem.kind === 'refused' && loggedIn === true)) ? 'Sign in again' : 'Sign in',
    changeFolder: !!relinkable && (fixes.includes('change-folder') || loggedIn === false),
    retry: fixes.includes('retry'),
  }
}

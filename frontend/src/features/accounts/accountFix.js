// 막힌 계정에 보일 조치(D483) - Settings 계정 줄과 Usage 카드가 **같은 규칙**을 쓴다. 순수 함수라 node 시험이 표로 잰다
// (tests/surface/test_account_draft_logic.py). 막힘의 종류와 풀 수 있는 길은 `usageBar.accountProblem` 이 말하고, 여기서는 화면이
// 실제로 가진 것(로그인 창을 열 수 있는가 · 폴더를 바꿀 수 있는 등록인가)과 맞춰 단추를 정한다.
//
// · login        - 로그인 창을 열 수 있고 아직 로그인 전이거나(`loggedIn !== true`, 옛 규칙 그대로) 막힘이 로그인을 권할 때.
//                  자격이 있어 공식 상태가 로그인(true)이어도 사용량 조회가 401 · 403 이면 로그인이 만료된 것이다 - 그때도 보인다(옛 규칙은 고칠 단추가 없었다).
// · changeFolder - 폴더를 바꿀 수 있는 등록(`relinkable`)이고 막힘이 폴더 바꾸기를 권하거나 로그아웃으로 확인됐을 때.
// · retry        - 조회 실패라 다시 읽으면 풀릴 수 있을 때(등록 여부와 무관 - 표시 전용 계정도 다시 읽을 수 있다).
export function fixActions({ problem = null, loggedIn = null, loginAvailable = false, relinkable = false } = {}) {
  const fixes = problem && Array.isArray(problem.fixes) ? problem.fixes : []
  return {
    login: !!loginAvailable && (loggedIn !== true || fixes.includes('login')),
    loginLabel: problem && problem.kind === 'login-expired' ? 'Sign in again' : 'Sign in',
    changeFolder: !!relinkable && (fixes.includes('change-folder') || loggedIn === false),
    retry: fixes.includes('retry'),
  }
}

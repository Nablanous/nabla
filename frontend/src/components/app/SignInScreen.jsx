// 첫 로그인 화면의 틀(D512 6 을 D636 이 고쳤고 D698 이 줄였다) - 입구(AccessGate)가 상태마다 고른 내용(`children`)을 창 가운데 한 열에 세운다. 이 파일은 그리기만 한다:
// 상태 판정 · 토큰 · 세션은 AccessGate 와 사람 여럿 기능 폴더의 판정 모듈이 쥐고 여기서는 하나도 부르지 않는다. 인증 전이라 데이터를 읽지 않는다 - 그림은 ∇ 마크 하나이고
// 바깥 그림 · 글꼴 · 요청이 없다. 이 틀은 공개판에도 그대로 들어간다(한 사람 모드에서도 자동 로그인이 거절되거나 링크 토큰이 만료되면 이 화면이 선다).
// 옛 소개 면(표어 · 팀 그림 · 사실 목록)과 두 단추 사이의 `or` 줄은 걷었다(D698) - 첫 화면에는 마크 · 제목 · 한 줄 · 단추만 선다.
import NablaMark from '../brand/NablaMark.jsx'
import { useDesktopTitlebar } from '../../lib/desktopTitlebar.js'

/** 첫 읽기 동안의 화면(D512 7) - 대부분의 열기는 로그인 화면 없이 앱으로 끝나므로 로그인 화면을 잠깐 비추지 않고 판의 바탕 가운데 ∇ 하나를 세운다.
 *  자리와 크기(높이 44px)는 `index.html` 의 첫 그리기와 Chat 의 로딩이 같아 문서에서 앱으로 넘어갈 때 아무것도 움직이지 않는다. 창은 끌 수 있고 누를 것도 제목도 없다.
 *  무엇을 기다리는지는 화면 읽기 프로그램이 숨은 상태 한 줄로 듣는다. */
export function AppLoading() {
  return (
    <div className="fixed inset-0 flex items-center justify-center bg-bg desktop-drag" data-testid="app-loading">
      <NablaMark size={44} decorative className="text-head nabla-splash-mark" />
      <p role="status" className="sr-only">Connecting to Nabla…</p>
    </div>
  )
}

/** 로그인 화면(D636 · D698) - 창 전체가 판의 바탕이고 320px 한 열이 가운데보다 조금 위(`pb-[12vh]`)에 선다. 테두리 있는 카드가 없다.
 *  마크 아래의 제목 · 안내 · 단추 · 경보는 입구가 상태마다 준다(스펙이 이름으로 찾는다). 밝은 판 · 어두운 판의 틀이 같다 */
export function SignInScreen({ children }) {
  const titlebar = useDesktopTitlebar()
  return (
    <main className="signin-stage flex min-h-screen items-center justify-center px-6 pb-[12vh] text-ink" data-testid="sign-in-screen">
      {titlebar.mode && <div className="desktop-drag fixed inset-x-0 top-0" style={{ height: titlebar.height }} aria-hidden="true" />}
      <div className="flex w-full max-w-[320px] flex-col items-center gap-5 text-center" data-testid="sign-in-card">
        <NablaMark size={28} title="Nabla" className="block text-head" />
        {children}
      </div>
    </main>
  )
}

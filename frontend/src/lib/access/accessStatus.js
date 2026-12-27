// 입구(AccessGate)가 읽은 `GET /api/auth/status` 를 앱 안쪽에 나눠 준다(LP2 · D482). 사람 여럿 모드의 사이드바 표시와 Settings › Members 가 이것으로 선다.
// 상태는 입구가 한 번 읽고(잠금 · 로그인 · 공유 끝내기 뒤에 다시 읽는다) 안쪽은 읽기만 한다 - 안쪽이 따로 상태를 부르지 않는다.
// 사람 여럿 모드(`team`)가 없는 서버의 상태는 `{authenticated, via}` 에, 계정 로그인 설정을 둔 설치의 이 PC 요청이면 `sign_in`(+ 닫혔으면 `sign_in_reason`)이 붙는다(D507).
// 그 요청이 이 PC 앞의 owner 세션(토큰 · Google 로 들어온 owner 세션)이면 `person`(owner)도 붙는다 - Members 를 여는 표지다(D508).
import { createContext, useContext } from 'react'

export const AccessStatusContext = createContext({ status: null, refresh: async () => {} })

/** `{status, refresh}` - 입구 밖에서 마운트되면(시험 · 단독 마운트) status 가 null 이고 refresh 는 아무것도 안 한다. */
export const useAccessStatus = () => useContext(AccessStatusContext)

/** 화면이 로그인으로 쳐 주는 상태인가. 사람 여럿 모드에서 tailnet 신원(`via: "tailnet"` — `Tailscale-User-Login` 머리에서 온 것)은 자격이 아니다: 그 머리는 보조
 *  신호(match · differs · absent)일 뿐이고 이 PC 의 다른 프로세스도 지어 보낼 수 있다(D482 §9). 서버가 사람 여럿 모드에서 그런 답을 줄 일은 없지만, 준다 해도 화면이 앱을
 *  열어 주지 않는다 - 한 사람 모드의 tailnet 신뢰(D180)는 그대로다. */
export const isSignedIn = (status) => !!status?.authenticated && !(status.team && status.via === 'tailnet')

/** 로그인한 세션이 계정 세션인가(초대한 사람 · 다른 기기) - 앱의 라우트는 그 역할의 능력만큼만 열린다(밖은 403). 이 PC 에서 Google 로 들어온 owner 는
 *  계정 세션이 아니라 owner 브라우저 세션(`via: "session"`)이라 여기 들지 않는다(D507). */
export const isAccountSession = (status) => isSignedIn(status) && status.via === 'account'

/** 공유 로비를 보는 세션인가 - **다른 기기**의 계정 세션뿐이다. 이 PC 에서 들어온 계정 세션은 공유 모드든 아니든 로비가 아니라 앱을 본다(D508, 역할 밖의 라우트는 서버가 그대로 403). */
export const isLobbySession = (status) => isAccountSession(status) && !!status.remote

/** 사람 여럿 모드에서 이 PC 의 owner 세션인가(토큰 세션 · Google 로 들어온 owner 브라우저 세션). */
export const isOwnerSession = (status) => !!status?.team && isSignedIn(status) && status.via !== 'account'

/** 사람 여럿 모드에서 로그인한 세션인가 - owner 세션과 계정 세션(초대한 사람이 이 PC 에서 연 앱) 둘 다. 접속 표시(`GET /api/presence`)를 읽고 올리는 세션이다:
 *  서버가 이 둘을 받고(`PRESENCE` 는 역할과 상관없이 읽기), 읽는 사람이 곧 "지금 있음" 이라 읽지 않으면 Who's here 에 오르지 못한다. 한 사람 모드(`team` 이 없는 상태)는 서버가 404 라 들지 않는다. */
export const isSharedSession = (status) => !!status?.team && isSignedIn(status)

/** Settings › Members 를 여는 세션인가 - 사람 여럿 모드의 owner 세션, 또는 한 사람 모드에서 서버가 owner(`person.access_role`)라고 말한 세션(D508 - 토큰 세션 · Google 로 들어온 owner 세션.
 *  자동 로그인 세션에는 서버가 `person` 을 싣지 않는다). 서버의 관리 문(`require_local_owner`)이 같은 판정을 한 번 더 한다. */
export const canManagePeople = (status) => isOwnerSession(status)
  || (isSignedIn(status) && status.via !== 'account' && status.person?.access_role === 'owner')

/** 화면 안 상태(연 방 · 쓰던 글 · 고른 일)의 주인 - 이 PC 의 주인이면 '' 이고 그 밖의 사람이면 그 id 다. 주인의 사람 기록은 첫 팀을 만들 때 생기므로(D780), 기록이
 *  생기기 전과 뒤를 다른 사람으로 보면 팀을 만드는 순간 화면이 처음으로 돌아간다. */
export const guestId = (status) => (status?.person && status.person.access_role !== 'owner' ? status.person.id : '')

/** 이 요청이 링크의 토큰(`#nabla-token=` - 데스크톱 창 · `nabla token --url`)을 세션으로 바꿔도 되는가 - 다른 기기(원격)는 안 된다. 토큰을 붙여 넣는 입구는 없다(D507). */
export const canUseLinkToken = (status) => !status?.remote && status?.team?.token !== false

/** Google 로그인이 열려 있는가 - 서버가 로그인 방식에 google 을 말한다(사람 여럿 모드는 `team.sign_in`, 한 사람 모드의 이 PC 는 `sign_in`). */
export const googleOpen = (status) => [status?.team?.sign_in, status?.sign_in].some((list) => Array.isArray(list) && list.includes('google'))

/** Google 로그인이 닫혀 있다면 서버가 말한 까닭(이 PC 앞에서만 설정 이름이 든다) - 없으면 빈 글. 믿지 않는 글이라 그리는 쪽이 `displayName` 을 지난다. */
export const signInReason = (status) => {
  const reason = status?.team ? status.team.reason : status?.sign_in_reason
  return typeof reason === 'string' ? reason : ''
}

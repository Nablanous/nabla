'use strict'
// 서명 전의 맥 앱이 새 판을 알리는 길(D832). macOS 의 업데이터(Squirrel.Mac)는 개발자 인증서로 서명한 앱만 갈아 끼운다. 그 전에는 새 판이 있는지만 읽고, 받기와 설치 대신
// 내려받는 쪽을 시스템 브라우저로 연다. 어느 길인지는 짓는 때 정한다(`desktop/mac.json` 의 `updates` 가 패키지의 `nablaDesktop.updates` 로 실린다): `install` 이라고 적힌 앱만
// Windows 판과 같은 길(받기, 보류, 설치)을 쓰고, 그 밖에는 모두 이 길이다.
// 여는 주소는 아래 하나다 - 화면도 피드도 주소를 고르지 못한다. electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/mac.test.mjs`)이 잰다.
const RELEASE_PAGE = 'https://github.com/Nablanous/nabla-releases/releases/latest'

/** 새 판을 받으려는 사람에게 페이지를 여는 함수, 스스로 설치하는 앱이면 null */
function releasePage(identity, openExternal) {
  return identity.updates === 'install' ? null : () => openExternal(RELEASE_PAGE)
}

module.exports = { RELEASE_PAGE, releasePage }

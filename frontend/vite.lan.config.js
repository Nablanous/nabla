import appConfig from './vite.config.js'
import { APP_TYPE, lanGuardPlugin, lanPreview } from './lan/previewGuard.js'
import { readLanSettings } from './lan/settings.js'

// 사무실 LAN 리스너(LAN 파일럿 LP1) 전용 설정. 앱의 설정(`vite.config.js`)과 루프백 dev 서버(`serve-frontend.ps1`)는 그대로이고, 이쪽은 손으로 띄운다(`scripts/windows/serve-lan.ps1`).
//
//   vite build                                 → dist/ (앱의 빌드 - 데스크톱 앱이 싣는 것과 같은 묶음)
//   vite preview --config vite.lan.config.js   → LAN 주소 하나의 5173 에서 HTTPS 로 dist/ 를 내고 `/api` 만 루프백 8000 으로 넘긴다
//
// 리스너만의 빌드는 없다(D510): 다른 기기의 owner 가 보는 화면은 이 PC 의 앱과 같은 묶음이어야 해서, 이 설정의 build 는 앱의 설정 그대로이고 preview 는 앱의 빌드 출력(`APP_DIST`)을 낸다.
// dev 서버를 LAN 에 세우지 않는다 - HMR · `/@fs/` · 소스 맵 · `server.fs` 우회류 취약점은 망에 연 dev 서버에서만 실제 위험이 된다. `preview` 는 dist/ 만 낸다.
// 켜는 법 · 설정 여섯 줄 · 방화벽은 `docs/guide/development.md` 의 「Office LAN pilot」에 있다. 포트 · 바인드 · HTTPS 는 설정으로 바꿀 수 없다(명령줄이 덮으면 시작을 거절한다).
// 인증서가 없거나 바인드가 0.0.0.0 이면 설정을 읽는 순간 던진다(`lan/settings.js`) - 그 상태로는 서버가 뜨지 않는다. 설정은 preview 에서만 읽으므로 build 는 환경 없이도 된다.
//
// tailnet 모드(LP2, D482 - `NABLA_LAN_MODE=tailnet`)는 같은 설정 파일이 같은 빌드를 `127.0.0.1:5443` 에서 평문으로 내고(TLS 는 `tailscale serve` 가 443 에서 끝낸다) tailscaled 의 모양인
// 요청만 받는다. 설정은 `NABLA_PUBLIC_ORIGIN` 하나이고 LAN 모드의 설정이 섞이면 던진다.
export const APP_DIST = 'dist'      // 앱의 `vite build` 가 내는 곳(Vite 의 기본 outDir) - 데스크톱 셸도 `frontend/dist` 를 싣는다(`desktop/src/layout.js`)

export default ({ isPreview }) => {
  if (!isPreview) return appConfig
  const settings = readLanSettings(process.env)
  return { appType: APP_TYPE, build: { outDir: APP_DIST }, plugins: [lanGuardPlugin(settings)], preview: lanPreview(settings) }
}

// 상류 고지 — Traycer (https://github.com/traycerai/traycer), MIT License, Copyright (c) 2026 Traycer AI.
// 가져온 상류 파일 · 커밋 · 라이선스 전문은 THIRD_PARTY_LICENSES.md 의 Traycer 절에 있고, 이 파일은 NOTICE 에도 적혀 있다.
//
// 터미널 연결 오버레이 — 스트림이 끊긴 pane 을 살아 있는 것처럼 보이게 두지 않는다 (2026-09-04).
//
// Traycer(MIT) `clients/gui-app/src/components/epic-canvas/renderers/terminal-connection-overlay.tsx` 의 이식이다
// (출처·커밋은 THIRD_PARTY_LICENSES.md). 끊긴 세션은 마지막 화면이 그대로 남고 xterm 커서가 계속 깜빡여
// 사람이 죽은 PTY 에 타이핑하게 된다 — 덮개가 입력을 가로채고 상태를 이름으로 말한다.
//   · lost  — 스트림이 끊겼고 자동으로 다시 붙지 않는다. 프로세스는 살아 있을 수 있다 — Reconnect 가 같은
//             세션에 다시 붙는다(V2-F-3: 옛 문구 "could not be restarted" 는 Reconnect 가 실제로 하는 일과 달랐다)
//   · ended — 서버가 프로세스가 끝났다고 알렸다(exit)
// 상류에서 남은 것은 lost 상태의 뼈대, `role` · `aria-live` 짝, 덮개의 클래스 뼈대다. lost 의 문구(V2-F-3)는 다시 썼고 ended 는 Nabla 가 더했다.
// 저절로 다시 붙는 일이 없어 상류의 진행 상태(reconnecting · recovering)는 두지 않는다. Traycer 의 "문제 보고" 동작은 가져오지 않았다.
import Notice from '../Notice.jsx'

const TEXT = { lost: 'Lost the connection', ended: 'The terminal closed' }

export default function ConnectionOverlay({ state, onReconnect, testId }) {
  return (
    <div data-testid={testId} data-state={state} role="alert" aria-live="assertive"
      className="absolute inset-0 z-sticky flex flex-col items-center justify-center gap-3 bg-bg/85 px-6 text-center text-sm text-mut">
      <Notice surface="plain" role={null} tone={state === 'lost' ? 'err' : 'info'} title={TEXT[state]} action={{ label: 'Reconnect', onClick: onReconnect }} />
    </div>
  )
}

// 포커스 자리를 잠깐 쥐는 그릇 - Inbox 의 보고 목록(components/inbox/InboxReportList.jsx)이 판과 본문 사이를 옮겨 갈 때, 받을 목록이 늦게 서면(첫 Inbox 방문에
// 본문 모듈을 아직 읽는 중) 그 목록이 설 때까지 쥔다(#400 · #402). React · DOM 을 부르지 않는 순수 모듈이라 node 시험이 사건과 시계를 직접 준다.
// hold(spot) - 자리를 쥔다. 사람이 다음 키를 누르거나 화면을 누르면(새로 고른 포커스다) 또는 ms 가 지나면 버린다. 꾹 누른 키의 자동 반복(`repeat`)은 새 동작이
//   아니라 버리지 않는다 - Chat 의 Ctrl/⌘ B 처리기도 반복을 무시한다. 듣는 것은 대상(window)의 capture 단계라, 자리를 적게 한 그 키 사건은 이미 지나간 뒤다.
// claim() - 쥔 자리를 넘겨받고 듣기 · 시계를 걷는다. 쥔 것이 없으면 null.
export function createFocusHold({ target = globalThis.window, setTimer = globalThis.setTimeout, clearTimer = globalThis.clearTimeout, ms = 10000 } = {}) {
  const opts = { capture: true }
  let spot = null
  let release = null
  return {
    hold(next) {
      if (release) release()
      let timer = null
      const done = () => {
        clearTimer(timer)
        target.removeEventListener('keydown', drop, opts)
        target.removeEventListener('pointerdown', drop, opts)
        if (release === done) release = null
      }
      function drop(event) {
        if (event && event.repeat) return
        if (spot === next) spot = null
        done()
      }
      timer = setTimer(drop, ms)
      target.addEventListener('keydown', drop, opts)
      target.addEventListener('pointerdown', drop, opts)
      spot = next
      release = done
    },
    claim() {
      const taken = spot
      spot = null
      if (release) release()
      return taken
    },
  }
}

// 터미널 호스트 — xterm + 양방향 WS + 크기 맞춤. **껍데기가 없다.** (D107, M3A 에서 분리)
//
// 에이전트를 여는 창(TerminalPane), 줄 안의 카드(로그인 · 설치 · 앱 연결), Chat 옆 터미널 칸, run 의 노드 패널(pty 노드)과 실행의 대화 보기
// (session/SessionTerminal, D790)가 쓴다. 그래서 세션을 여는 것과 붙는 것을 가른다:
//   · open={{harnessId, agentId}}                — 여기서 세션을 만든다. 언마운트 때 **회수**한다.
//     open={{loginAgentId}} 는 그 에이전트의 공식 로그인 명령을 연다(D474) — 서버가 로컬 UI 에게만 보이는 로그인 세션으로 띄운다.
//   · sessionId="…"                              — 이미 있는 세션에 붙는다. 회수는 주인(run) 몫이다.
//
// ⚠️ 렌더링을 우리가 하지 않는다. TUI 는 절대 커서 위치로 셀 하나씩 칠하므로(실측:
//    `\x1b[31;4H…`) 텍스트로 흉내 내면 화면이 어긋난다. xterm.js 가 진짜 터미널이다.
// ⚠️ WebSocket 이 **양방향**이다 — 나가는 것은 키 입력, 들어오는 것은 화면 조각.
//
// 상태(onState): starting · live · reconnecting · exited · disconnected · error (V2-F-3).
//   · exited — 서버가 `exit` 이벤트로 프로세스가 끝났다고 **알린 뒤에만**. 스트림이 닫힌 것만으로는 종료가 아니다.
//   · disconnected — 스트림이 닫혔다(서버 재시작·네트워크). 프로세스는 살아 있을 수 있다 — 부모가 `reconnectSignal` 을 올리면
//     같은 세션에 다시 붙는다(자기가 연 세션을 회수하지 않고). 출력을 못 따라가는 뷰어는 끊기지 않는다 — 서버(`backend/terminal/api.py`,
//     D451)가 연결을 유지하고 `snapshot` 으로 최신 화면을 보낸다.
//   · reconnecting — 그 신호로 다시 붙는 중. backlog 로 되감으면 live 다.
import { useEffect, useRef } from 'react'
import { api, checkStreamAuth } from '../api.js'
import { copyText, justPressed, programCopy } from '../lib/terminalCopy.js'
import { terminalKeyIntent } from '../lib/terminalKeys.js'

// 터미널 팔레트(ANSI 16색은 xterm 이 리터럴로 받는다 — 노랑·파랑은 ANSI 의 뜻이라 플랫폼 색이 아니다). 바탕(--color-term)과
// 억양색(--color-term-acc)은 마운트 시점에 CSS 토큰에서 읽는다. 터미널은 라이트 판에서도 어둡다 — 그래서 억양도 화면의
// --color-acc(라이트 판은 진한 파랑)가 아니라 어두운 바탕용 토큰이다.
const PALETTE = {
  background: '#0b0b0d', foreground: '#d9dde5',
  cursorAccent: '#0b0b0d', selectionBackground: '#2b3a4d',
  black: '#484f58', red: '#ff7b72', green: '#4fae7d', yellow: '#e3b341',
  magenta: '#bc8cff', cyan: '#39c5cf', white: '#b1bac4',
  brightBlack: '#6e7681', brightRed: '#ffa198', brightGreen: '#56d364',
  brightYellow: '#e3b341', brightBlue: '#79c0ff', brightMagenta: '#d2a8ff',
  brightCyan: '#56d4dd', brightWhite: '#f0f6fc',
}
const themeNow = () => {
  let acc = ''
  let bg = ''
  try {
    const css = getComputedStyle(document.documentElement)
    acc = css.getPropertyValue('--color-term-acc').trim() || css.getPropertyValue('--color-acc').trim()
    bg = css.getPropertyValue('--color-term').trim()
  } catch { /* SSR·테스트 */ }
  const accent = acc || PALETTE.brightBlue
  const surface = bg || PALETTE.background
  return { ...PALETTE, background: surface, cursorAccent: surface, cursor: accent, blue: accent }
}

/**
 * xterm 하나를 `host` 에 띄운다. 무거운 모듈은 여기서만 받아 온다(번들 첫 로드에 얹지 않는다).
 * 돌려주는 `{ term, fit }` 의 dispose 는 부르는 쪽 몫이다.
 */
export async function bootXterm(host, { convertEol = false, cursorBlink = true, cancelled = null } = {}) {
  const [{ Terminal }, { FitAddon }] = await Promise.all([
    import('@xterm/xterm'),
    import('@xterm/addon-fit'),
  ])
  await import('@xterm/xterm/css/xterm.css')
  // 취소된 부팅은 **열지 않는다**(S10 실측) — StrictMode 의 첫 마운트나 그 사이 언마운트로 취소된 부팅이 열었다가 dispose 되면
  // 아래 setTimeout 한 틱 동안 같은 host 에 xterm 이 둘이라, pane 의 xterm 을 세는 스펙이 간헐로 흔들렸다.
  if (cancelled?.()) return null
  const term = new Terminal({
    theme: themeNow(), fontFamily: 'JetBrains Mono, ui-monospace, monospace',
    fontSize: 12.5, lineHeight: 1.2, cursorBlink, scrollback: 5000,
    convertEol, allowProposedApi: true,
  })
  const fit = new FitAddon()
  term.loadAddon(fit)
  term.open(host)
  // ⚠️ **바로 fit() 하면 안 된다.** flex 크기 계산이 끝나기 전이라 105×5 같은 값이 나온다.
  // ⚠️⚠️ **`requestAnimationFrame` 도 안 된다.** 백그라운드 탭에서는 발화하지 않아 여기서
  //    영원히 멈춘다(2026-08-26 실측). `setTimeout` 은 느려질 뿐 멈추지 않는다.
  await new Promise((r) => setTimeout(r, 0))
  if (cancelled?.()) { try { term.dispose() } catch { /* 이미 정리됨 */ } return null }
  try { fit.fit() } catch { /* 언마운트 경합 */ }
  return { term, fit }
}

/** 요소 자체를 본다 — 모달·pane 이 처음 자리를 잡을 때는 창 크기가 안 바뀐다. 해제 함수를 돌려준다. */
function observeFit(host, fitRef) {
  const ro = new ResizeObserver(() => {
    try { fitRef.current?.fit() } catch { /* 언마운트 경합 */ }
  })
  if (host) ro.observe(host)
  return () => ro.disconnect()
}

/** 접었다 펴는 터미널의 자리 - 접힌 동안은 화면 밖에 제 크기로 둔다(숨긴 채 연 xterm 은 글자 크기를 0 으로 재고 다시 맞추지 못한다). 접힌 동안은 손이 닿지 않는다 */
export function FoldedTerminal({ open, children, ...rest }) {
  return (
    <div className={open ? 'h-[220px] flex flex-col overflow-hidden rounded-lg bg-term' : 'fixed -left-[10000px] top-0 w-[780px] h-[360px] flex flex-col'}
      inert={!open} aria-hidden={open ? undefined : true} data-open={String(open)} {...rest}>
      {children}
    </div>
  )
}

// syncSize — 붙을 때마다(재접속 포함) 이 xterm 의 크기를 세션에 한 번 보낸다. 이미 있는 세션에 붙으면 xterm 이 처음 맞춘 크기가 PTY 에 가지 않아(그 뒤의 바뀜만 간다)
// 격자가 어긋난다 — 그 세션의 주인이 이 창일 때만 켠다(Chat 옆 터미널 칸). run 의 PTY 처럼 남이 쥔 세션은 끈 채로 둔다
export default function TerminalView({ sessionId = null, open = null, reconnectSignal = 0, syncSize = false,
                                       onState, onInfo, onError, onTerm, onFindKey, onAuthPrompt, className = '' }) {
  const hostRef = useRef(null)
  const termRef = useRef(null)
  const wsRef = useRef(null)
  const fitRef = useRef(null)
  const reconnectRef = useRef(null)
  // 콜백은 ref 로 — 부모가 매 렌더 새 함수를 넘겨도 세션을 다시 열지 않는다
  const cbRef = useRef({})
  // onTerm(term | null) · onFindKey() — 터미널 안 찾기(ux12-traycer-extras), 안 주면 지금과 같다. onAuthPrompt({url, code, paste, rejected}) — 로그인 카드(D640)
  cbRef.current = { onState, onInfo, onError, onTerm, onFindKey, onAuthPrompt }
  const syncRef = useRef(syncSize)
  syncRef.current = syncSize
  // shell·type 도 열쇠다(S12) — 없으면 Install 창 둘이 한 세션으로 합쳐진다. `attempt` 는 로그인 카드의 Try again(D640) — 같은 에이전트의 새 세션을 연다
  const openKey = open ? JSON.stringify([open.harnessId, open.agentId, !!open.shell, open.type ?? null, open.loginAgentId ?? null, open.attempt ?? 0]) : ''

  useEffect(() => {
    let killed = false
    let session = null
    let owned = false
    let exited = false     // 서버가 exit 를 알렸다 — 이 뒤의 닫힘은 끊김이 아니다
    let failed = false     // 서버가 error 를 알렸다(세션 없음) — 다시 붙어도 소용없다
    let replaying = 0      // 되감는 중인 조각의 수 - 지난 출력 속의 복사(OSC 52)는 다시 하지 않는다
    let unhold = () => {}
    const emit = (k, v) => { try { cbRef.current[k]?.(v) } catch { /* 부모 오류가 세션을 죽이면 안 된다 */ } }

    const connect = () => {
      const term = termRef.current
      if (killed || !session || !term) return
      const ws = new WebSocket(api.terminalStreamUrl(session.id))
      wsRef.current = ws
      if (syncRef.current) {
        ws.onopen = () => {
          if (wsRef.current === ws && termRef.current) ws.send(JSON.stringify({ event: 'resize', cols: termRef.current.cols, rows: termRef.current.rows }))
        }
      }
      ws.onmessage = (ev) => {
        if (wsRef.current !== ws) return
        let msg
        try { msg = JSON.parse(ev.data) } catch { return }
        if (msg.event === 'backlog' || msg.event === 'snapshot') {
          // 되감기 — 붙는 순간부터만 보여 주면 "아까 뭐라고 했지"를 못 본다. 다시 붙은 경우 화면을 먼저 비운다:
          // 이어 쓰면 backlog 가 이미 그린 화면 위에 한 번 더 겹친다. `snapshot` 은 이 뷰어가 출력을 못 따라가
          // 서버가 밀린 조각을 버리고 최신 링버퍼를 보낸 것이다 — 같은 식으로 화면을 바꾼다.
          // 비우기도 쓰기 큐에 넣는다(RIS `\x1bc`). 동기 `term.reset()` 은 큐에 밀려 있던 옛 write 보다 먼저 실행돼, 그 옛 화면이
          // 스냅샷 뒤에 되살아났다 — 밀렸다는 것이 바로 스냅샷이 오는 까닭이다.
          replaying += 1
          term.write('\x1bc' + (msg.data || ''), () => { replaying -= 1 })
          if (msg.info) emit('onInfo', msg.info)
          emit('onState', 'live')
        } else if (msg.event === 'data') {
          term.write(msg.data)
        } else if (msg.event === 'exit') {
          exited = true
          if (msg.info) emit('onInfo', msg.info)
          emit('onState', 'exited')
        } else if (msg.event === 'error') {
          failed = true
          emit('onError', msg.message); emit('onState', 'error')
        } else if (msg.event === 'auth_prompt') {
          // 로그인 카드(D640) - 서버가 화면에서 찾은 승인 페이지 · 장치 코드 · 붙여넣기 물음. 이 세션의 이 소켓에서 온 것만 넘긴다(위의 wsRef 검사)
          emit('onAuthPrompt', { url: msg.url ?? null, code: msg.code ?? null, paste: msg.paste === true, rejected: msg.rejected === true })
        }
      }
      ws.onclose = (ev) => {
        if (killed || wsRef.current !== ws || exited || failed) return
        checkStreamAuth()
        console.info('[nabla] terminal stream closed', ev.code, ev.reason)
        emit('onError', 'Lost the connection')
        emit('onState', 'disconnected')
      }
    }
    // 부모의 Reconnect — 같은 세션에 다시 붙는다. 여기서 세션을 새로 열거나 회수하지 않는다.
    reconnectRef.current = () => {
      if (killed || exited || failed || !session) return
      const old = wsRef.current
      wsRef.current = null
      try { old?.close() } catch { /* 이미 닫힘 */ }
      emit('onError', '')
      emit('onState', 'reconnecting')
      connect()
    }

    const boot = async () => {
      if (!hostRef.current) return
      const { term, fit } = await bootXterm(hostRef.current)
      if (killed || !hostRef.current) { term.dispose(); return }
      termRef.current = term
      fitRef.current = fit
      // `Ctrl+Shift+F` 만 찾기 막대의 열쇠다 — PTY 로 넘기지 않는다. `Ctrl F` 는 readline · vim 의 키라 TUI 의 것으로 둔다.
      // 붙여넣기 키는 기본 동작을 막지 않고 xterm 만 건너뛴다 — xterm 은 Ctrl+V 를 ^V 로 보내며 keydown 을 취소해 브라우저의 paste 사건을 없앤다.
      // 그 사건은 xterm 의 paste 처리기가 받아 보낸다.
      // Ctrl+C 는 고른 글이 있을 때만 복사다(D640) - 고른 글이 없으면 지금처럼 CLI 의 ^C 로 간다(xterm 이 보낸다). 모든 터미널 표면(이 창 · 노드 패널 ·
      // 대화 보기 · Chat 옆 칸)이 이 처리기를 같이 쓴다.
      term.attachCustomKeyEventHandler((e) => {
        const intent = terminalKeyIntent(e, undefined, { selection: term.hasSelection() })
        if (intent === 'find' && cbRef.current.onFindKey) {
          e.preventDefault()
          cbRef.current.onFindKey()
          return false
        }
        if (intent === 'copy') {
          e.preventDefault()
          copyText(term.getSelection()).then(() => term.clearSelection(), () => { /* 넣지 못했다 - 고른 글을 그대로 둔다 */ })
          return false
        }
        return intent !== 'paste'
      })
      term.parser.registerOscHandler(52, (data) => {
        const here = term.element?.contains(document.activeElement)
        const text = here && !replaying && justPressed() ? programCopy(data) : null
        if (text) copyText(text).catch(() => { /* 브라우저가 막았다 */ })
        return true
      })
      emit('onTerm', term)

      if (open) {
        try {
          // 로그인(D474)은 같은 자리에서 세션을 만든다 — 크기는 맞춰 둔 xterm 의 것이고, 언마운트 때 회수하는 규약도 그대로다.
          // `start` 는 부르는 쪽이 세션을 여는 길이다(Apps 의 에이전트 자기 설정 명령 · 설치 카드) — 회수 규약은 같다
          if (open.start) session = await open.start({ cols: term.cols, rows: term.rows })
          else if (open.loginAgentId) session = await api.loginAgent(open.loginAgentId, { cols: term.cols, rows: term.rows })
          else session = await api.openTerminal({
            harness_id: open.harnessId, agent_id: open.agentId ?? null,
            yolo: false,             // 늘 적는다 - 서버는 이 칸이 없으면 승인 우회로 띄운다
            // 셸 모드(S12) — 카탈로그 행 대신 사용자의 셸을 띄우고 `type` 을 타이핑만 한다(Enter 는 사용자)
            shell: !!open.shell, type: open.type ?? null, label: open.label ?? null,
              installer_id: open.installerId ?? null, wsl_distro: open.wslDistro ?? null,
            cols: term.cols, rows: term.rows,
          })
          owned = true
        } catch (e) {
          // 409 = 이 런타임에는 터미널 런처가 없다(dsh·HTTP 엔드포인트). 원문 대신 사람 말로.
          const msg = e.status === 409 ? 'This agent does not open in a terminal.' : e.message
          if (!killed) { emit('onError', msg); emit('onState', 'error') }
          return
        }
      } else {
        try { session = await api.terminal(sessionId) }
        catch (e) { if (!killed) { emit('onError', e.message); emit('onState', 'error') } ; return }
      }
      if (killed) { if (owned) api.closeTerminal(session.id).catch(() => {}); return }
      emit('onInfo', session)

      // 키 입력을 그대로 넘긴다 — 해석하지 않는다. TUI 의 키 바인딩은 TUI 것이다. 소켓은 재접속 때마다 바뀌므로
      // 지금 소켓(wsRef)으로 보낸다.
      // IME 의 onData 는 사건이 끝난 뒤 나올 수 있다. capture 에서 먼저 보내 같은 WS 순서로 유예 닫기를 막는다.
      const hold = () => {
        const ws = wsRef.current
        if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ event: 'hold' }))
      }
      const personEvents = ['keydown', 'compositionstart', 'compositionend', 'paste', 'mousedown', 'wheel']
      const inputRoot = term.element
      personEvents.forEach((name) => inputRoot.addEventListener(name, hold, { capture: true, passive: true }))
      unhold = () => personEvents.forEach((name) => inputRoot.removeEventListener(name, hold, true))
      term.onData((d) => {
        const ws = wsRef.current
        if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ event: 'data', data: d }))
      })
      term.onResize(({ cols, rows }) => {
        const ws = wsRef.current
        if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ event: 'resize', cols, rows }))
      })
      connect()
    }

    emit('onState', 'starting')
    boot()
    const unobserve = observeFit(hostRef.current, fitRef)

    return () => {
      killed = true
      reconnectRef.current = null
      unobserve()
      unhold()
      emit('onTerm', null)
      try { wsRef.current?.close() } catch { /* 이미 닫힘 */ }
      try { termRef.current?.dispose() } catch { /* 이미 정리됨 */ }
      termRef.current = null; fitRef.current = null; wsRef.current = null
      // ⚠️ **내가 연 세션은 반드시 회수한다.** 창만 닫고 두면 프로세스가 고아로 남아
      //    모델을 계속 부를 수 있다 — 이 층에서 가장 비싼 사고다(D107).
      //    남이 연 세션(sessionId 로 붙은 것)은 주인이 회수한다 — 여기서 닫으면 run 이 죽는다.
      if (owned && session?.id) api.closeTerminal(session.id).catch(() => {})
    }
  }, [openKey, sessionId])  // eslint-disable-line react-hooks/exhaustive-deps

  // 부모가 Reconnect 를 누를 때마다 올리는 번호 — 0(처음)은 붙기 전이라 부르지 않는다
  useEffect(() => { if (reconnectSignal) reconnectRef.current?.() }, [reconnectSignal])

  return <div ref={hostRef} className={`min-h-0 p-2 bg-term ${className}`} />
}

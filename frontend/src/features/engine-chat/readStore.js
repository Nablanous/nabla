// 엔진 읽기 저장소의 틀(engineStatus.js 의 세 벌이 쓴다) - 순수 모듈이다(React · DOM · api.js 를 부르지 않는다). node 시험: tests/surface/test_engine_chat_logic.py
//
// 상태는 `{phase, data, error}`(phase: idle · loading · ready · failed)이고 다시 읽는 동안에도 앞의 `data` 를 든다.
// 읽기마다 차례 번호를 받고 **가장 나중에 떠난 읽기의 답만** 놓는다 - 늦게 도착한 옛 답이 새 답을 덮지 않는다.
//   · `refresh(true)`(강제)는 늘 새 읽기를 떠난다 - 도는 읽기에 올라타지 않는다. 저장 뒤의 다시 읽기가 저장 전에 떠난 읽기의 답(저장 전의 값)을 받지 않게.
//   · `refresh(false)` 는 도는 읽기가 있으면 그 약속이고, 한 번 읽었으면 지금 상태다.
//   · `set(data)` 는 쓰기의 답(읽기와 같은 꼴)을 그대로 놓는다 - 그 앞에 떠난 읽기의 답은 버린다.
//   · `refresh(true, {quiet: true})` 는 답이 올 때까지 지금 상태(phase 포함)를 그대로 두고 알리지 않는다 - 엔진 칸의 닿지 않음 화면이 몰래 다시 물을 때
//     그 화면과 같은 저장소를 보는 다른 화면(Agent Hub · Settings)이 읽는 중으로 번쩍이지 않게. 답이 오면 보통 읽기와 같이 놓고 알린다.
// 앞지른 읽기의 약속은 버려지지 않는다 - 더 나중의 읽기가 정착한 뒤의 상태로 풀린다(Retry 가 기다리는 약속이 중간 답으로 풀리지 않게).

export function readStore(read) {
  const s = { state: { phase: 'idle', data: null, error: null }, listeners: new Set(), inflight: null, seq: 0 }
  const emit = () => { for (const fn of [...s.listeners]) fn() }
  s.refresh = (force = false, { quiet = false } = {}) => {
    if (s.inflight && !force) return s.inflight
    if (!force && s.state.phase !== 'idle') return Promise.resolve(s.state)
    const seq = ++s.seq
    if (!quiet) {
      s.state = { ...s.state, phase: 'loading' }
      emit()
    }
    let started
    try { started = Promise.resolve(read()) } catch (error) { started = Promise.reject(error) }
    const run = started.then(
      (data) => { if (seq === s.seq) s.state = { phase: 'ready', data, error: null } },
      (error) => { if (seq === s.seq) s.state = { phase: 'failed', data: null, error } },
    ).then(() => {
      if (seq !== s.seq) return s.inflight || s.state       // 더 나중의 읽기 · 쓰기가 있다 - 그 답을 기다린다
      s.inflight = null
      emit()
      return s.state
    })
    s.inflight = run
    return run
  }
  s.set = (data) => {
    s.seq += 1
    s.inflight = null
    s.state = { phase: 'ready', data, error: null }
    emit()
  }
  s.subscribe = (fn) => { s.listeners.add(fn); return () => s.listeners.delete(fn) }
  s.snapshot = () => s.state
  return s
}

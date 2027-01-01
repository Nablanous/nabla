// 한가한 시간 읽어두기(D927)의 차례와 때를 정하는 순수 규칙.
// React · DOM · api 를 부르지 않아 노드 시험이 차례 · 한 번에 하나 · 사람의 손에 물러남 · 숨은 창 · 다시 도는 때를 그대로 잰다.

/** 끝까지 돈 뒤 이만큼은 다시 돌지 않는다 */
export const DEFAULT_COOLDOWN_MS = 5 * 60_000
/** 첫 화면이 선 뒤 이만큼 기다렸다 시작한다 */
export const DEFAULT_INITIAL_DELAY_MS = 2_500
/** 사람의 손이 이만큼 멎으면 쉬던 자리에서 잇는다 */
export const DEFAULT_QUIET_MS = 4_000

/**
 * 한가한 시간 읽어두기 단계를 정해진 차례로 모은다(D927):
 *   1. 다른 탭의 코드(하나씩)
 *   2. 이 컴퓨터의 첫 답(하나씩)
 *   3. 이미 이어진 본인 다른 컴퓨터의 첫 답(조직 목록 -> 마지막 방 -> Agent Hub -> Routines, 하나씩)
 * 이어지지 않은 컴퓨터는 건너뛰고 절대 연결을 시작하지 않는다.
 */
export function buildReadAheadSteps({ codeSteps = [], localSteps = [], remoteHosts = [], remoteStepsForHost = null } = {}) {
  const steps = []
  for (const step of codeSteps) {
    if (step && typeof step.run === 'function') steps.push({ phase: 'code', name: step.name || 'code', run: step.run })
  }
  for (const step of localSteps) {
    if (step && typeof step.run === 'function') steps.push({ phase: 'local', name: step.name || 'local', run: step.run })
  }
  if (typeof remoteStepsForHost === 'function') {
    for (const host of remoteHosts || []) {
      if (!host || host.isSelf || host.connected !== true || !host.deviceId) continue
      const hostSteps = remoteStepsForHost(host) || []
      for (const step of hostSteps) {
        if (step && typeof step.run === 'function') {
          steps.push({ phase: 'remote', deviceId: host.deviceId, name: step.name || `remote:${host.deviceId}`, run: step.run })
        }
      }
    }
  }
  return steps
}

/**
 * 쉬는 틈에 한 번에 한 단계씩 도는 읽어두기(D927).
 * - 사람이 누르거나 쓰거나 굴리는 동안은 다음 단계를 시작하지 않고, 손이 `quietMs` 동안 멎으면 쉬던 자리에서 잇는다.
 * - 창이 숨어 있으면 돌지 않고 보일 때 잇는다.
 * - `stop()` 은 자리를 지킨 채 멈추고 `start()` 가 잇는다. 끝까지 돌았으면 `cooldownMs` 안에 다시 돌지 않는다. `reset()` 은 모두 잊는다(로그아웃).
 */
export function createReadAheadController({
  resolveSteps,
  scheduleIdle,
  cancelIdle = () => {},
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = (id) => clearTimeout(id),
  isHidden = () => false,
  isAllowed = () => true,
  onVisibilityChange = null,
  onUserAction = null,
  now = () => Date.now(),
  cooldownMs = DEFAULT_COOLDOWN_MS,
  initialDelayMs = DEFAULT_INITIAL_DELAY_MS,
  quietMs = DEFAULT_QUIET_MS,
} = {}) {
  let active = false
  let running = false        // 한 단계가 도는 중
  let queue = null           // null 이면 아직 모으지 않았다
  let cursor = 0
  let round = 0              // 잊을 때마다 는다 - 그 전에 돌던 단계가 준 뒤 단계를 받지 않는다
  let finishedAt = 0         // 끝까지 돈 때, 0 이면 아직이다
  let waitId = null          // 첫 기다림이나 손이 멎기를 기다리는 타이머
  let idleId = null
  let listeners = []

  function dropIdle() {
    if (idleId !== null) { cancelIdle(idleId); idleId = null }
  }

  function wait(ms) {
    dropIdle()
    if (waitId !== null) clearTimer(waitId)
    waitId = setTimer(() => { waitId = null; advance() }, ms)
  }

  function forgetQueue() {
    round += 1
    queue = null
    cursor = 0
    finishedAt = 0
  }

  function stop() {
    active = false
    dropIdle()
    if (waitId !== null) { clearTimer(waitId); waitId = null }
    for (const off of listeners) off()
    listeners = []
  }

  function reset() {
    stop()
    forgetQueue()
  }

  /** 다음 단계를 쉬는 틈에 잡는다. 아직 잡을 때가 아니면 그대로 돌아가고, 막던 것이 풀리는 자리에서 다시 온다 */
  function advance() {
    if (!active || running || waitId !== null || idleId !== null || isHidden()) return
    if (!isAllowed()) { stop(); return }
    if (!queue) queue = resolveSteps?.() || []
    if (cursor >= queue.length) { finishedAt = now(); stop(); return }
    idleId = scheduleIdle(() => { idleId = null; void runNext() })
  }

  async function runNext() {
    if (!active || running || isHidden()) return
    if (!isAllowed()) { stop(); return }
    const mine = round
    const step = queue[cursor]
    cursor += 1
    running = true
    try {
      const more = await step.run()
      // 단계가 뒤 단계를 더 주면(예: 이어진 컴퓨터를 알아낸 뒤) 지금 자리에 잇는다
      if (mine === round && Array.isArray(more)) queue.splice(cursor, 0, ...more.filter((one) => typeof one?.run === 'function'))
    } catch {
      // 한 단계의 실패는 삼키고 다음 단계로 간다 - 그 화면을 열면 화면이 말한다
    } finally {
      running = false
    }
    advance()
  }

  function start() {
    if (active) return stop
    if (!isAllowed()) return () => {}
    if (finishedAt) {
      if (now() - finishedAt < cooldownMs) return () => {}
      forgetQueue()
    }
    active = true
    listeners = [
      onUserAction?.(() => wait(quietMs)),
      onVisibilityChange?.(() => (isHidden() ? dropIdle() : advance())),
    ].filter(Boolean)
    if (initialDelayMs > 0) wait(initialDelayMs)
    else advance()
    return stop
  }

  return { start, stop, reset, isActive: () => active }
}

// 스펙이 만든 서버 데이터(팀)를 지우는 손잡이 — 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다).
//
// 왜 따로 두나(D118): 픽스처 팀이 상주 데이터 루트에 남아 Build 홈에 보였다(`d115_list_s278hz`). 끝에서만 지우는
// 스펙은 중간에 실패하면 지우기를 건너뛰고, `finally` 로 지워도 응답을 안 보면 실패가 조용히 묻힌다 — Windows 에서는
// 다른 요청이 같은 파일을 읽는 순간의 삭제가 PermissionError(500)로 떨어지는 것을 mock 인스턴스에서 실측했다.
// 그래서 여기서는 몇 번 다시 시도하고, 끝내 못 지우면 **이름을 대고** 경고한다(테스트 결과는 바꾸지 않는다 —
// 정리 실패로 본 검사를 빨갛게 만들면 원인이 가려진다).
import { authHeaders } from './auth.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

export async function removeTeam(request, id, { tries = 3 } = {}) {
  if (!id) return true
  for (let i = 0; i < tries; i++) {
    const res = await request.delete(`${API}/api/structures/${encodeURIComponent(id)}`, { headers: authHeaders() }).catch(() => null)
    if (res && (res.ok() || res.status() === 404)) return true
    await new Promise((resolve) => setTimeout(resolve, 300 * (i + 1)))
  }
  console.warn(`[cleanup] could not delete the fixture team '${id}' — remove structures/${id}.json from the data root by hand`)
  return false
}

// 스펙이 들인 모델(번들 가져오기 — V2-S-5)을 지운다. 모델을 켜는(다시 저장하는) 길은 로스터 에이전트도 만들므로 둘 다 —
// 로스터 먼저(에이전트가 모델을 가리킨다), 404 는 이미 없는 것이라 괜찮다.
export async function removeModel(request, id, { tries = 3 } = {}) {
  if (!id) return true
  let ok = true
  for (const url of [`${API}/api/registry/roster/${encodeURIComponent(id)}`, `${API}/api/registry/models/${encodeURIComponent(id)}`]) {
    let done = false
    for (let i = 0; i < tries && !done; i++) {
      const res = await request.delete(url, { headers: authHeaders() }).catch(() => null)
      if (res && (res.ok() || res.status() === 404)) done = true
      else await new Promise((resolve) => setTimeout(resolve, 300 * (i + 1)))
    }
    if (!done) { ok = false; console.warn(`[cleanup] could not delete ${url} — remove the '${id}' entry from the data root by hand`) }
  }
  return ok
}

// 화면에서 만든 팀(id 를 서버가 짓는 경우) — 이름으로 찾아 지운다. 목록에는 사용자가 저장한 팀만 있다(출하 프리셋은 2026-10-11 에 걷혔다).
export async function removeTeamsNamed(request, name) {
  const res = await request.get(`${API}/api/structures`, { headers: authHeaders() }).catch(() => null)
  if (!res || !res.ok()) return
  const rows = await res.json()
  for (const r of rows) {
    if (r?.meta?.name === name) await removeTeam(request, r.meta.id)
  }
}

// 스펙이 띄운 run 을 멈춘다 — 실제 에이전트를 부르는 판(NABLA_E2E_REAL)에서 시간 초과로 끝난 시험이 뒤에서 계속 쿼터를 쓰지 않게.
// 서버가 다음 모델 호출 직전에 멈추고 도는 호출도 취소한다. 이미 끝났거나 모르는 run(404)은 그대로 둔다.
export async function stopRun(request, id) {
  if (!id) return true
  const res = await request.post(`${API}/api/runs/${encodeURIComponent(id)}/stop`, { data: {} }).catch(() => null)
  if (res && (res.ok() || res.status() === 404)) return true
  console.warn(`[cleanup] could not stop the run '${id}' — stop it in Runs`)
  return false
}

// 스펙이 띄운 run 의 기록을 지운다. 도는 중이면 먼저 멈추고, 서버가 도는 run 을 거절하는 동안(409) 조금씩 더 기다린다.
export async function removeRun(request, id, { tries = 6 } = {}) {
  if (!id) return true
  await stopRun(request, id)
  for (let i = 0; i < tries; i++) {
    const res = await request.delete(`${API}/api/runs/${encodeURIComponent(id)}`).catch(() => null)
    if (res && (res.ok() || res.status() === 404)) return true
    await new Promise((resolve) => setTimeout(resolve, 500 * (i + 1)))
  }
  console.warn(`[cleanup] could not delete the run '${id}' — delete it in Runs`)
  return false
}

// 스펙이 만든 로스터 에이전트를 지운다(모델 행은 건드리지 않는다 — 복사본 에이전트는 기존 모델을 가리킨다).
export async function removeAgent(request, id, { tries = 3 } = {}) {
  if (!id) return true
  for (let i = 0; i < tries; i++) {
    const res = await request.delete(`${API}/api/registry/roster/${encodeURIComponent(id)}`, { headers: authHeaders() }).catch(() => null)
    if (res && (res.ok() || res.status() === 404)) return true
    await new Promise((resolve) => setTimeout(resolve, 300 * (i + 1)))
  }
  console.warn(`[cleanup] could not delete the fixture agent '${id}' — remove registry/roster/${id}.json from the data root by hand`)
  return false
}

// 스펙이 만든 스킬(D157)을 지운다. 붙인 곳이 남아 있으면 서버가 409 로 거절하므로 붙인 팀 · 에이전트를 먼저 지운다.
export async function removeSkill(request, name, { tries = 3 } = {}) {
  if (!name) return true
  for (let i = 0; i < tries; i++) {
    const res = await request.delete(`${API}/api/skills/${encodeURIComponent(name)}`, { headers: authHeaders() }).catch(() => null)
    if (res && (res.ok() || res.status() === 404)) return true
    await new Promise((resolve) => setTimeout(resolve, 300 * (i + 1)))
  }
  console.warn(`[cleanup] could not delete the fixture skill '${name}' — detach it, then remove registry/skills/${name}.md from the data root by hand`)
  return false
}

// 스펙이 만든 채팅 세션을 지운다 — 보관함(runs/chat/sessions)에 픽스처가 남지 않게. 404 는 이미 없는 것이다.
export async function removeChatSession(request, id, { tries = 3 } = {}) {
  if (!id) return true
  for (let i = 0; i < tries; i++) {
    const res = await request.delete(`${API}/api/chat/sessions/${encodeURIComponent(id)}`, { headers: authHeaders() }).catch(() => null)
    if (res && (res.ok() || res.status() === 404)) return true
    await new Promise((resolve) => setTimeout(resolve, 300 * (i + 1)))
  }
  console.warn(`[cleanup] could not delete the fixture chat session '${id}' — remove runs/chat/sessions/${id}.json from the data root by hand`)
  return false
}

// 에이전트 상세 `MCP & plugins` 보기의 순수 모델 — 서버의 하네스 인벤토리(`GET /api/registry/roster/{id}/inventory`)를 그릴 줄로 바꾼다.
//
// 서버는 두 층을 따로 낸다. `mcp` 는 서버를 띄우지 않고 읽은 설정이고, `live` 는 사람이 누른 마지막 연결 확인이다. 화면은 둘을 이름으로
// 합친다. 연결 확인을 거친 줄은 그 상태를 쓰고(실제로 붙어 본 것이 설정보다 정확하다), 설정에 없는데 확인에서만 나온 줄(claude.ai 커넥터
// 따위)은 뒤에 붙인다. 상태 어휘는 서버의 닫힌 집합이고, 모르는 값은 `unknown` 으로 그린다 — 짐작해서 초록으로 칠하지 않는다.
// 줄의 스위치(D693)는 설정 층의 켜짐(`on`)을 쓴다 - 연결 확인의 "이 폴더에서 꺼짐" 이 그 CLI 의 전역 설정을 꺼진 것으로 보이게 하지 않는다.
// 줄은 이름 · 짧은 전송/대상 · 스위치뿐이고 고칠 것이 있는 줄만 상태 낱말이 붙는다. 바꿀 수 없는 줄의 까닭 · 어디서 들여온 서버인가 · 읽은 방법은 줄의 툴팁(`rowTip`)에만 둔다.

export const STATUS = {
  connected: { tone: 'ok', label: 'Connected' },
  needs_auth: { tone: 'warn', label: 'Needs sign-in' },
  failed: { tone: 'err', label: 'Failed to connect' },
  pending: { tone: 'warn', label: 'Waiting for approval' },
  disabled: { tone: 'idle', label: 'Disabled' },
  configured: { tone: 'info', label: 'Configured, not checked' },
  unknown: { tone: 'unknown', label: 'Status unknown' },
}

export const statusOf = (status) => STATUS[status] || STATUS.unknown

// 사람이 고칠 것이 있는 줄 - 상태 낱말을 줄에 적고 까닭은 접어 둔다. 나머지 상태는 줄의 툴팁에만 둔다
export const needsFix = (row) => row.status === 'failed' || row.status === 'needs_auth'

// 연결 확인에서만 나온 줄 - Nabla 가 읽은 설정에 없어 바꿀 칸이 없다
export const LIVE_ONLY = 'Only the connection check found this server, so it has no switch here'

export function serverRows(mcp, live) {
  const checked = new Map((live?.items || []).map((item) => [item.name, item]))
  const rows = (mcp?.items || []).map((server) => {
    const seen = checked.get(server.name)
    checked.delete(server.name)
    const on = server.status !== 'disabled'
    if (!seen) return { ...server, on, checked: false }
    return { ...server, on, status: seen.status, detail: seen.detail ?? server.detail, tools: seen.tools ?? server.tools, checked: true }
  })
  const extra = [...checked.values()].sort((a, b) => a.name.localeCompare(b.name))
    .map((item) => ({ ...item, on: item.status !== 'disabled', toggle: { available: false, reason: LIVE_ONLY }, checked: true }))
  return [...rows, ...extra]
}

// 스위치의 접근 이름 - 누르면 일어날 일이다
export const switchLabel = (name, on) => `${on ? 'Turn off' : 'Turn on'} ${name}`

// 스위치를 그릴 줄인가 - 서버가 바꿀 길이 있다고 말한 줄만이다. 길이 없는 줄은 꺼진 스위치 대신 스위치가 없고, 까닭은 툴팁이다
export const canSwitch = (item) => item?.toggle?.available === true

/** 서버 줄의 사실 하나 - 도구 수, 모르면 닿는 곳(D764). 닿는 곳은 툴팁에도 있다 */
export function serverLine(row) {
  return Number.isInteger(row.tools) ? `${row.tools} tool${row.tools === 1 ? '' : 's'}` : row.target || ''
}

// 줄의 툴팁 - 상태 · 서버가 준 자세한 말 · 바꿀 수 없는 까닭의 차례다(보이는 줄에서 걷은 글이 여기로 온다). 메일은 부르는 쪽이 `outerLabel` 로 걷는다
export function rowTip(label, detail, item) {
  return [label, detail || '', canSwitch(item) ? '' : item?.toggle?.reason || ''].filter(Boolean).join(' · ')
}

// 플러그인 줄의 둘째 글 - 판과 그 플러그인이 내는 MCP 서버. 어느 마켓에서 · 어느 CLI 에서 들여왔는가(`source`)는 싣지 않는다
export function pluginLine(plugin) {
  return [plugin.version ? `v${plugin.version}` : '', plugin.mcp?.length ? `MCP: ${plugin.mcp.join(', ')}` : ''].filter(Boolean).join(' · ')
}

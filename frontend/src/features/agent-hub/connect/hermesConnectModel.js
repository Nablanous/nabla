// Hermes 개인 에이전트 연결 상태와 안내의 순수 판정 — React · DOM 을 부르지 않는다.
// `SignInCard.jsx` · `InstallCard.jsx` · `connectModel.js` 와 같은 흐름을 따른다:
//   checking → ready / connected / not-installed / unknown / failed.
// 설치 상태 판정은 #911 의 안정적 존재/확인 중/알 수 없음 규칙에 맞춘다:
//   `installed === true` 만 설치됨, `installed === false` 만 미설치, 그 밖(`null`/`undefined`)은 설치 알 수 없음.

const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)
const str = (v) => (typeof v === 'string' ? v.trim() : '')

const ERROR_DEFAULTS = Object.freeze({
  connect: {
    title: "Couldn't connect Hermes",
    guidance: 'Check that Hermes is ready on this computer, then try again.',
  },
  disconnect: {
    title: "Couldn't disconnect Hermes",
    guidance: 'Hermes may still be connected. Check that Hermes is ready on this computer, then try again.',
  },
  status: {
    title: "Couldn't check Hermes",
    guidance: 'Check that Nabla is running, then try again.',
  },
})

/** 반환된 status 가 `selected_profile` 을 명시하면 그대로 보존하고, 사용자가 고른 유효 프로필이 있으면 유지한다. */
export function selectedProfileOf(status, currentProfile = '', { preferStatus = false } = {}) {
  const profiles = Array.isArray(status?.profiles) ? status.profiles : []
  const names = profiles.map((p) => str(p?.name)).filter(Boolean)
  const explicit = str(status?.selected_profile)
  const current = str(currentProfile)
  if (preferStatus && explicit) return explicit
  if (current && (names.length === 0 || names.includes(current))) return current
  if (explicit) return explicit
  const active = profiles.find((p) => p?.active && str(p?.name))
  return active ? str(active.name) : names[0] || ''
}

/**
 * Coding agents · Personal agents · Hermes 연결 패널이 공통으로 쓰는 설치 근거 판정(#911 정렬).
 *   - `installed`             : 양성 근거가 있고 충돌이나 만료가 없다.
 *   - `installed-unavailable` : 카탈로그(로컬·WSL)·등록 상태 등에 양성 근거가 있으나 상태가 충돌하거나 확인할 수 없다.
 *   - `checking`              : 양성 근거 없이 카탈로그나 Hermes 상태 조회가 진행 중이다.
 *   - `absent`                : 카탈로그·Hermes 상태가 모두 `ready` 이고 불완전 스캔 없이 명시적으로 미설치(`false`)가 확인됐다.
 *   - `unknown`               : 그 밖의 미확정 상태(조회 실패·오래된 카탈로그·불완전 스캔·`null`) — 미설치나 Install CTA 로 보이지 않는다.
 */
export function hermesInstallEvidence({
  hermesStatus = null,
  hermesStatusPhase = 'ready',
  subRow = null,
  subStatus = null,
  catalogPhase = 'ready',
} = {}) {
  const catalogInstalled = Boolean(subRow && (subRow.installed === true || (Array.isArray(subRow.wsl) && subRow.wsl.length > 0)))
  const scanIncomplete = Boolean(subRow?.scanIncomplete)
  const subStatusInstalled = subStatus?.installed === true
  const hermesInstalled = hermesStatus?.installed === true
  const positive = catalogInstalled || subStatusInstalled || hermesInstalled
  const freshPositive = (catalogInstalled && catalogPhase === 'ready')
    || subStatusInstalled
    || (hermesInstalled && hermesStatusPhase === 'ready')
  const negativeConflict = (hermesStatusPhase === 'ready' && hermesStatus?.installed === false)
    || subStatus?.installed === false

  if (positive) {
    if (hermesStatusPhase === 'ready' && hermesInstalled) {
      return { kind: 'installed', label: 'Installed' }
    }
    if (negativeConflict || hermesStatusPhase === 'unknown' || !freshPositive) {
      return { kind: 'installed-unavailable', label: 'Installed · Status unavailable' }
    }
    return { kind: 'installed', label: 'Installed' }
  }

  if (catalogPhase === 'checking' || hermesStatusPhase === 'checking') {
    return { kind: 'checking', label: 'Checking installation' }
  }
  const catalogUnknown = catalogPhase === 'unknown' || scanIncomplete
  const statusUnknown = hermesStatusPhase === 'unknown' || (hermesStatus !== null && hermesStatus.installed == null)
  const explicitAbsent = (subRow?.installed === false && catalogPhase === 'ready' && !scanIncomplete)
    || (hermesStatusPhase === 'ready' && hermesStatus?.installed === false)
  if (!catalogUnknown && !statusUnknown && explicitAbsent) {
    return { kind: 'absent', label: 'Not installed on this computer' }
  }
  return { kind: 'unknown', label: 'Installation unknown' }
}

/** 서버 오류 응답에서 짧은 사람 말 제목 · 안내 · 복구 동작 · 접힌 상세를 뽑는다. */
export function hermesErrorView(error, fallbackTitle = ERROR_DEFAULTS.connect.title, fallbackGuidance = ERROR_DEFAULTS.connect.guidance) {
  const payload = isObj(error?.error) ? error.error : isObj(error?.body?.error) ? error.body.error : null
  const title = str(payload?.title) || fallbackTitle
  const guidance = str(payload?.guidance) || fallbackGuidance
  const action = str(payload?.action) || 'retry'
  const detail = str(payload?.detail) || (str(error?.message) && str(error?.message) !== title ? str(error?.message) : '')
  return { title, guidance, action, detail }
}

/** 연결 상태 응답 → 화면 단계 `{ stage, title, detail, rawDetail, action, retryOp, primaryLabel, canDisconnect }`. */
export function hermesConnectView(
  status,
  { busy = false, disconnecting = false, error = null, errorOp = 'connect', installEvidence = null } = {},
) {
  const evidenceKind = installEvidence?.kind || null
  if (error) {
    const op = errorOp === 'disconnect' || errorOp === 'status' ? errorOp : 'connect'
    const fallback = ERROR_DEFAULTS[op]
    const err = hermesErrorView(error, fallback.title, fallback.guidance)
    const allowInstall = !evidenceKind || evidenceKind === 'absent'
    const suppressedInstall = op !== 'disconnect' && err.action === 'install' && !allowInstall
    const action = op === 'disconnect' ? 'retry' : (suppressedInstall ? 'retry' : err.action)
    const retryOp = op === 'disconnect' ? 'disconnect'
      : (op === 'status' || err.action === 'install') ? 'status' : 'connect'
    let title = err.title
    let detail = err.guidance
    if (suppressedInstall) {
      if (evidenceKind === 'checking') {
        title = 'Checking installation'
        detail = 'Checking whether Hermes is installed on this computer. Check again once it finishes.'
      } else if (evidenceKind === 'installed-unavailable' || evidenceKind === 'installed') {
        title = 'Installed · Status unavailable'
        detail = "Hermes is installed on this computer, but Nabla couldn't read its connection status right now. Check again in a moment."
      } else {
        title = 'Installation unknown'
        detail = "Couldn't confirm whether Hermes is installed on this computer. Check again in a moment."
      }
    }
    return {
      stage: 'failed',
      title,
      detail,
      rawDetail: err.detail,
      action,
      retryOp,
      primaryLabel: retryOp === 'disconnect' ? 'Retry disconnect' : retryOp === 'status' ? 'Check again' : 'Try again',
      canDisconnect: false,
    }
  }
  if (!status) {
    return {
      stage: 'checking',
      title: 'Checking Hermes on this computer…',
      detail: '',
      rawDetail: '',
      action: null,
      retryOp: null,
      primaryLabel: '',
      canDisconnect: false,
    }
  }
  if (disconnecting) {
    return {
      stage: 'disconnecting',
      title: 'Disconnecting Hermes…',
      detail: 'Removing the Nabla connection from Hermes.',
      rawDetail: '',
      action: null,
      retryOp: null,
      primaryLabel: 'Disconnecting…',
      canDisconnect: false,
    }
  }
  if (busy) {
    return {
      stage: 'connecting',
      title: 'Connecting Hermes…',
      detail: 'Setting up the connection and checking that Hermes responds.',
      rawDetail: '',
      action: null,
      retryOp: null,
      primaryLabel: 'Connecting…',
      canDisconnect: false,
    }
  }
  if (status.installed !== true) {
    if (evidenceKind === 'checking') {
      return {
        stage: 'checking',
        title: 'Checking installation',
        detail: 'Checking whether Hermes is installed on this computer.',
        rawDetail: '',
        action: null,
        retryOp: null,
        primaryLabel: '',
        canDisconnect: false,
      }
    }
    if (evidenceKind === 'installed-unavailable' || evidenceKind === 'installed') {
      return {
        stage: 'unknown',
        title: 'Installed · Status unavailable',
        detail: "Hermes is installed on this computer, but Nabla couldn't read its connection status right now.",
        rawDetail: '',
        action: 'recheck',
        retryOp: null,
        primaryLabel: 'Check again',
        canDisconnect: Boolean(status.connection_id),
      }
    }
    if (status.installed === false && (!evidenceKind || evidenceKind === 'absent')) {
      return {
        stage: 'not-installed',
        title: "Hermes isn't installed yet",
        detail: 'Install Hermes on this computer, then return here to connect it.',
        rawDetail: '',
        action: 'install',
        retryOp: null,
        primaryLabel: 'Check again',
        canDisconnect: false,
      }
    }
    return {
      stage: 'unknown',
      title: 'Installation unknown',
      detail: "Couldn't confirm whether Hermes is installed on this computer.",
      rawDetail: '',
      action: 'recheck',
      retryOp: null,
      primaryLabel: 'Check again',
      canDisconnect: Boolean(status.connection_id),
    }
  }
  const profiles = Array.isArray(status.profiles) ? status.profiles : []
  if (profiles.length === 0) {
    return {
      stage: 'setup-needed',
      title: 'Finish Hermes setup first',
      detail: 'Open Hermes once so it creates a profile, then check again.',
      rawDetail: '',
      action: 'recheck',
      retryOp: null,
      primaryLabel: 'Check again',
      canDisconnect: false,
    }
  }
  const selectedProfile = str(status.selected_profile)
  if (status.connected === true) {
    const count = Array.isArray(status.allowed_agents) ? status.allowed_agents.length : 0
    const detail = [
      selectedProfile ? `Profile: ${selectedProfile}` : '',
      count > 0 ? `Can hand work to ${count} ${count === 1 ? 'agent' : 'agents'}` : '',
    ].filter(Boolean).join(' · ')
    return {
      stage: 'connected',
      title: 'Hermes is connected',
      detail: detail || 'Ready to report to Inbox and hand work to your coding agents.',
      rawDetail: '',
      action: null,
      retryOp: null,
      primaryLabel: 'Reconnect',
      canDisconnect: true,
    }
  }
  return {
    stage: 'ready',
    title: 'Connect Hermes as a personal agent',
    detail: selectedProfile && profiles.length <= 1
      ? `Profile: ${selectedProfile} · Links Hermes to Nabla so it can report to Inbox and hand work to coding agents.`
      : 'Links Hermes to Nabla so it can report to Inbox and hand work to coding agents.',
    rawDetail: '',
    action: 'connect',
    retryOp: null,
    primaryLabel: 'Connect Hermes',
    canDisconnect: Boolean(status.connection_id),
  }
}

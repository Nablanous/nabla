// 개인 비서의 정기 확인(D926) 화면 블록 둘:
//   · 기본 내보내기 `PersonalChecks` — PersonalAgentDetail 머리 바로 아래의 `Checks Nabla` 묶음(Picture 와 같은 틀)
//   · `ConnectCheckStep` — PersonalConnect · BotOAuth 가 `Connected` 로 바뀐 뒤 바로 보이는 다음 걸음
import { appCheckNote, assistantCheckState } from '../../lib/assistantChecks.js'
import { fmtClock } from '../../lib/format.js'
import CopyPathButton from '../workspace/CopyPathButton.jsx'
import { BoardRow } from './Equipment.jsx'
import { checkDataOf } from './personalServices.js'

/** 비서 상세의 `Checks Nabla` 묶음. 아직 Nabla 를 부른 적이 없거나 옛 서버면 그리지 않는다. */
export default function PersonalChecks({ entry, live = null, serviceId = '' }) {
  if (entry?.card?.state !== 'connected') return null
  const raw = entry.check || checkDataOf({ row: entry.row, service: entry.service, live, pcCaller: entry.pcCaller, bot: entry.bot })
  const check = assistantCheckState(raw)
  if (!check.show) return null
  const note = check.needsSetup ? appCheckNote(serviceId) : null

  return (
    <div className="settings-group" data-testid="personal-agent-checks" data-check-state={check.status}>
      <BoardRow title="Checks Nabla">
        <div className="equip-line h-auto min-h-8 flex-wrap py-1">
          {check.status === 'regular' ? (
            <>
              <span className="text-ink" data-testid="personal-checks-summary">{check.interval}</span>
              <span className="text-xs text-dim" title={fmtClock(check.lastCheckAt)} data-testid="personal-checks-last">{check.last}</span>
            </>
          ) : (
            <span
              className={check.tone === 'warn' ? 'text-warn font-medium' : check.status === 'never' ? 'text-mut' : 'text-ink'}
              title={check.lastCheckAt ? fmtClock(check.lastCheckAt) : undefined}
              data-tone={check.tone}
              data-testid="personal-checks-summary"
            >
              {check.label}
            </span>
          )}
        </div>
        {check.needsSetup && (
          <div className="equip-line h-auto min-h-8 py-1">
            <span className="min-w-0 flex-1 break-words text-mut" data-testid="personal-checks-say">{check.sentence}</span>
            <CopyPathButton path={check.prompt} label="Copy" idleTitle="Copy" testId="personal-checks-copy" />
          </div>
        )}
        {note && (
          <p className="px-1.5 mt-0.5 pb-1 text-xs text-dim break-words" data-testid="personal-checks-note">{note}</p>
        )}
      </BoardRow>
    </div>
  )
}

/** 연결 창이 `Connected` 로 바뀐 뒤 바로 서는 정기 확인 안내(첫 확인이 오면 결과 한 줄로 바뀐다). */
export function ConnectCheckStep({ check, serviceId = '', testIdPrefix = 'connect-check' }) {
  if (!check?.supported) return null
  if (check.needsSetup) {
    const note = appCheckNote(serviceId)
    return (
      <div className="border-t border-line pt-2 space-y-1 min-w-0" data-testid={testIdPrefix} data-check-state={check.status}>
        <div className="flex items-center gap-2 min-w-0">
          <span className="min-w-0 flex-1 break-words text-xs text-ink" data-testid={`${testIdPrefix}-say`}>{check.sentence}</span>
          <CopyPathButton path={check.prompt} label="Copy" idleTitle="Copy" testId={`${testIdPrefix}-copy`} />
        </div>
        {note && <p className="text-xs text-dim break-words" data-testid={`${testIdPrefix}-note`}>{note}</p>}
      </div>
    )
  }
  if (!check.connectLine) return null
  return (
    <div className="border-t border-line pt-2 min-w-0" data-testid={testIdPrefix} data-check-state={check.status}>
      <span className="block break-words text-xs text-mut" title={check.lastCheckAt ? fmtClock(check.lastCheckAt) : undefined} data-testid={`${testIdPrefix}-done`}>
        {check.connectLine}
      </span>
    </div>
  )
}

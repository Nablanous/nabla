// 에이전트 발견 알림(UI6 - D498 이 D151 1 을 개정했다, D698 D11 이 첫 실행 카드를 걷었다) - 앱이 열릴 때 이 PC 에서 에이전트를 찾아 들였으면 그 사실을 한 줄로 말한다. 그리기만 한다:
// 판정과 글은 `notice.js`, 상태 기계는 `autoRegister.js` 가 한다. App 의 `AppContent` 가 늘 마운트하고(`AccessGate` 를 지난 뒤에만), 그 마운트가 앱 수명당
// 한 번의 자동 등록을 시작시킨다(`useAutoRegister` - 맨 위에서 조건 없이 부른다).
//   · 이미 에이전트가 있는 뿌리에 새것이 들어왔다 → `Toast` 한 줄 + `View`. 6초 뒤 Toast 가 스스로 닫는다(Toast 의 기본 ms) - 닫히면 같은 알림이 되살아나지 않게 닫음도 기록한다.
//   · 등록이 0 이던 뿌리에 처음 들어온 것(`notice`)은 그리지 않는다 - 들인 에이전트는 Agent Hub 와 Chat 에 그대로 보인다(D698 D11). 등록은 그대로 돈다.
//   · 들인 것이 없으면 아무것도 그리지 않는다.
// 이름은 여기서 `displayName`(HTML 엔터티를 풀어 DOM 을 쓴다)으로 만들어 순수 모듈에 넘긴다.
import { useAutoRegister, dismissAutoRegisterNotice } from './useAutoRegister.js'
import Toast from '../../components/Toast.jsx'
import { displayName } from '../../lib/format.js'
import { toastCopy } from './notice.js'

const nameOf = (agent) => String(displayName(agent?.name) || agent?.id || '').trim()

export default function AgentsFoundNotice({ enabled = false, onOpenAgents }) {
  const { notice, dismissed } = useAutoRegister(enabled)
  if (!enabled || !notice || notice.kind !== 'toast' || dismissed) return null

  // 보러 가는 것도 알림을 읽은 것이다 - 닫고 Agent Hub 를 연다
  const view = () => {
    dismissAutoRegisterNotice()
    if (onOpenAgents) onOpenAgents()
  }
  return <Toast message={toastCopy(notice, nameOf)} action={{ label: 'View', onClick: view }} onClose={dismissAutoRegisterNotice} />
}

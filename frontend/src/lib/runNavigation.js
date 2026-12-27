// 다른 화면에서 Runs 의 run 하나를 여는 길(D639) — App 이 값을 준다: `(runId, { trace }) => void`, 멤버 앱은 null(Runs 가 없다).
// Workspace 의 옛 대화 줄이 이 길로 그 대화의 마지막 run 을 연다(D654 - 이 길을 쓰던 Chat 의 답 꼬리 `Open in Runs` 는 그 화면과 함께 걷었다). prop 을 몇 겹
// 내려받지 않으려는 문맥이다. 값은 App 이 한 번 만든 안정된 함수여야 한다.
import { createContext } from 'react'

export const RunNavigation = createContext(null)

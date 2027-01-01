// 화면이 마지막으로 받은 답 - 그 화면이 닫힌 뒤에도 쥐고 있다가, 다시 열면 그 답으로 곧바로 그린다. 새 답은 늘 다시 묻고 오는 대로 갈아 끼운다.
// 보이기에만 쓴다: 쓰는 화면은 새 답이 올 때까지 `checking` 을 지켜, 설치 · 연결 단추가 옛 답으로 열리지 않게 한다.
// 메모리에만 두고 저장하지 않는다. 세션이 바뀌면(로그아웃 · 접근 잃음) 비우고 그 전에 물은 답은 받지 않는다 - 다음 사람이 앞 사람의 목록을 보지 않게.
import { forgetAllLastSeen } from './lastSeen.js'

const answers = new Map()                              // 이름 → { value, asked }
let clock = 0
let floor = 0                                          // 이 차례까지 물은 답은 받지 않는다

/** 묻는 차례 하나를 끊는다 - 요청을 보낼 때 받아 두었다가 답과 함께 `keepAnswer` 에 넘긴다. */
export const askAnswer = () => ++clock

/** 답을 둔다. 더 늦게 물은 답이 이미 있으면 그대로 둔다. `null` 은 그 이름을 비운다. */
export function keepAnswer(name, value, asked) {
  if (asked <= floor || asked < (answers.get(name)?.asked ?? 0)) return
  answers.set(name, { value, asked })
}

/** 마지막 답. 없으면 null. */
export const lastAnswer = (name) => answers.get(name)?.value ?? null

export function forgetAnswers() {
  floor = clock
  answers.clear()
  // 사용자 전환·로그아웃 때 화면 기억 저장소도 한 자리에서 함께 비운다(D927)
  forgetAllLastSeen()
}

if (typeof window !== 'undefined') window.addEventListener('nabla:auth-required', forgetAnswers)

// 저장의 문 — 저장을 한 번에 하나만 돌리고, 도는 동안을 알려 준다. React 없이 node 시험이 그대로 잰다(features/repository/SkillEditor.jsx 가 쓴다).
//
// 화면의 `saving` 상태만으로는 두 가지를 못 막는다: 같은 틱에 Save 가 두 번 눌리면(단추와 떠남 보호의 Save · 빠른 두 번 누르기) 상태는 아직 옛 값이라 둘 다
// 지나가고, 저장 뒤의 일(목록 다시 읽기)을 기다리지 않고 상태를 풀면 그사이가 통째로 열린다. 문은 상태가 아니라 약속 하나를 쥔다 - 그 약속이 끝날 때까지가 저장이다.
export function saveGate() {
  let running = null
  return {
    /** 저장이 도는 중인가. */
    busy: () => running !== null,
    /** 편집을 받는 setter 를 문 뒤에 둔다 — 저장이 도는 동안의 호출은 버린다(그 편집은 보낸 본문에 없고, 저장이 끝나면 편집기와 함께 사라진다).
     *  저장이 스스로 상태를 바꿀 때는 문 뒤가 아닌 원래 setter 를 쓴다. */
    guard: (apply) => (next) => { if (running === null) apply(next) },
    /** `task` 를 돌린다 — 그것이 끝날 때까지(성공이든 실패든) 문이 닫혀 있다. 이미 도는 저장이 있으면 새로 돌리지 않고 그 저장의 결과를 같이 기다린다.
     *  task 는 다음 마이크로태스크에 시작한다: 시작과 동시에 문이 닫혀 있어야, task 가 도는 길에 다시 눌린 Save 가 둘째 저장이 되지 않는다. */
    run(task) {
      if (!running) running = Promise.resolve().then(task).finally(() => { running = null })
      return running
    },
  }
}

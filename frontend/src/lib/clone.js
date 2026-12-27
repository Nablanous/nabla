// 깊은 복사 — 구조·노드·manifest 편집용(JSON 으로 표현되는 값만 다룬다). 화면 다섯 곳이 같은 한 줄을 따로 적던 것(D118 R8).
export const clone = (o) => JSON.parse(JSON.stringify(o))

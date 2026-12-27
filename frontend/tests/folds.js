// 접힌 설정 줄(D769 - components/FoldRow.jsx)을 한 번에 편다. 줄 안의 스위치 · 단추를 재는 스펙이 쓴다 - 사람이 줄을 눌러 펴는 것은 settings-connection-row.spec.js 가 잰다.
export const openFolds = (scope) => scope.evaluate((el) => el.querySelectorAll('details').forEach((fold) => { fold.open = true }))

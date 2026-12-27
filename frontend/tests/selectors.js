// 스펙이 같이 쓰는 셀렉터 — 폭이나 레이아웃 클래스가 아니라 data-testid 로 찾는다(폭 · 구조가 바뀌어도 스펙이 같이 깨지지 않게).
// 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다) — cleanup.js 와 같은 자리.
//   · INSPECTOR — Build 의 인스펙터 칸(노드 · 엣지 · 다중 선택 · 팀 설정 중 하나가 든다). components/StructureEditor.jsx
//   · SIDEBAR_FOOTER — 레일 아래 블록(상태 항목 · 사용률 · 계정 항목이 든다). components/app/RailFooter.jsx
// Chat 입력창의 아래 줄(COMPOSER_TOOLBAR)은 Nabla 의 Chat 화면과 함께 걷었다(D654).
export const INSPECTOR = '[data-testid="inspector"]'
export const SIDEBAR_FOOTER = '[data-testid="sidebar-footer"]'

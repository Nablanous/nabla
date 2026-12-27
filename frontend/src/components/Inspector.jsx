// Build 우측 인스펙터 — 캔버스 선택에 따라 블록/연결/구조 편집 패널을 보여준다.
// 원칙: 꼭 필요한 설정만 바로 노출, 나머지는 'Advanced' 접이식 안으로 (2026-07-05 개편).
//
// D118 R2 — 1,350줄 한 파일을 inspector/ 아래 넷으로 나눴다(동작 불변): fields(공용 소형 입력) · NodeEditor(노드) ·
// EdgeEditor(연결 — 조건 문법 TEXT_COND_RE 가 여기) · StructurePanel(팀 설정). 여기는 모아서 내보내기만 한다.
export { NodeEditor } from './inspector/NodeEditor.jsx'
export { EdgeEditor } from './inspector/EdgeEditor.jsx'
export { StructurePanel } from './inspector/StructurePanel.jsx'
export { assignFinalOutput } from './inspector/finalOutput.js'

/*
 * 조직(Structure)의 meta.group 취급 — 표시값이자 저장값인 유일한 필드다.
 *
 * group 은 Build 홈의 팀 카드에서 사용자가 자유 텍스트로 편집한다(StructureEditor.jsx 의
 * 'Move to group' — an inline AskBox asking for a group name (empty to ungroup)).
 * 즉 이 값은 화면에 그대로 찍히는 라벨인 동시에 structure JSON 에 그대로 저장되는 데이터다.
 * 표기 정본은 영어로 옮겼지만, 예전에 한글 값으로 저장된 구조가 사용자 NABLA_ROOT 아래
 * 남아 있을 수 있다 — 그래서 판정은 항상 '영어 정본 + 레거시 한글' 양쪽을 인정한다.
 * 새로 쓰는 값만 영어이고, 읽기는 관대하다.
 *
 * 같은 규칙의 백엔드 짝은 backend/storage.py 의 _INTERNAL_GROUPS 다(CLI 의 Build 홈인 backend/tui/model.py 의
 * build_home_teams 도 그 집합을 읽는다). 한쪽만 고치면 카탈로그에서 숨긴 구조가 다른 표면에서 다시 보인다.
 *
 * 옛 '도메인 특화'(Domain) 숨김은 걷었다(2026-10-11) — 그것을 숨길 이유였던 CAD 팀이 출하 프리셋과 함께 나갔다.
 * 그 그룹 이름의 팀은 이제 여느 팀처럼 보인다.
 */

// 내부 실행체 — 에이전트가 내부적으로만 호출하는 구조. 공개 카탈로그에서 숨긴다.
export const INTERNAL_GROUPS = new Set(['Internal', '내부 구조'])

export const isInternalGroup = (g) => INTERNAL_GROUPS.has(g)

// 라이브러리('내가 만든 조직')에서 통째로 빼는 그룹 — 지금은 내부 그룹 하나다(Build 홈 · 팀 셀렉트가 같은 판정을 쓴다)
export const isHiddenGroup = (g) => INTERNAL_GROUPS.has(g)

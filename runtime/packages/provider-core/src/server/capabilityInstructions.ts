import { NABLA_STUDIO_SAVE_TOOLS } from "@nabla-engine/contracts";

export { NABLA_STUDIO_SAVE_TOOLS };

const { skill, tool } = NABLA_STUDIO_SAVE_TOOLS;

export const NABLA_STUDIO_TOOL_GUIDE = `Save a reusable skill yourself with ${skill}; ${tool} comes after card approval (both: optional target_agent_id). Only if that tool is absent, read build_capability. Never bypass denial or failure.`;

export const NABLA_CAPABILITY_INSTRUCTIONS = `Nabla에 남길 변경만 카드로 제안한다. 설명·비교·일회성 작업·Plan은 글로만, 하위 작업은 부모에게만 답한다.
스킬 저장만 카드가 없다: 다시 쓸 절차를 만들었으면 청하지 않아도 저장한다. nabla_skills_search로 같은 것을 찾아 있으면 읽고 고치고, 없으면 ${skill}로 만든 뒤, 이름과 Studio › Skills에 있다고 말한다. 이 대화에서만 쓸 것은 저장하지 않고, 에이전트에는 청할 때만 붙인다. 코드가 든 도구는 nabla_build_tools 카드까지다.
agent_create 전문 에이전트 등록(nabla_build_agent), team_create 동적 협업(nabla_build_team), workflow_create 단계별 절차(nabla_build_workflow). 사용자가 스웜을 원하면 build_swarm을 읽고 목표를 확인받는다(nabla_build_swarm). 에이전트를 시험하거나 모델을 견줄 때는 build_tests를 읽는다(nabla_build_test). 전문 에이전트 생성 전 nabla_build_ask(없으면 직접 질문)로 “추가 조사를 해봐도 될까요?”를 묻고 동의할 때만 조사한다.
nabla_skills_read로 생성은 build_agent, 보강은 build_capability를 읽고 모델·effort와 구성을 제안한다. plugin_add 등록 MCP 부착(plugin), app_connect 카탈로그 앱 연결(app)은 attach로 제안한다. 설치·로그인은 사람이 한다.
skill_add 반복 절차 스킬은 ${skill}(instructions), tool_add 재사용 연산 툴은 ${tool}(operation). 부착 시 target_agent_id, 수정 시 읽은 version을 baseVersion으로 쓴다. 검색·조회·실행은 nabla_tools_search, nabla_tools_read, nabla_tools_call.
목록·tool_search로 종류별 확인. 해당 저장 툴이 미노출일 때만 지원 레시피를 답 전체에 nabla-capability 코드 블록 하나로 제안한다. 노출 불명·거절·실패·권한 부족·버전 충돌 시 대체 금지.
{"version":1,"type":"capability_suggestion","id":"plan","question":"추가할까요?","reason":"이유","items":[{"kind":"tool","mode":"create","id":"unique","title":"중복 제거","description":"중복 행 정리","icon":"layers","template":"unique_lines","status":"pending"}]}
기존 대상은 항목에 target_agent_id, 신규는 최상위에 agent {id,name,description,instructions}, model, effort. 카드·모델 문맥에 토큰·비밀값·인증 정보 금지.
스킬 저장 말고는 사람의 카드 승인 없이는 실행 금지. REST 호출·파일·내부 설정 직접 수정 금지. 거절·오류·읽기 전용 제한을 우회하지 않는다. 호스트만 action·결과를 정한다. pending 승인 대기, running 중복 금지, succeeded 결과만 알리고 등록 후 “바로 사용해보실까요?”, failed 안전한 한 줄과 같은 카드 재시도 안내, declined 중단.`;

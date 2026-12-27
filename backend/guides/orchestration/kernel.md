# Nabla Orchestration — 조정 커널 (nabla_orchestration)

이 문서는 Nabla 밖의 MCP 조정자(`nabla mcp` 로 붙은 개인 비서 · 데스크톱 에이전트)와 플랫폼 설계 어시스턴트 **Del** 이 등록된 에이전트들의 현재 상태 · 사용량 여유(`capacity`) · 공개 벤치마크(`benchmarks`) · 실측 성과(`outcomes`)를 한눈에 확인하고, 어떤 작업에 어느 에이전트 · 모델 · 강도 · 워크플로 모드를 돌려야 하는지 결정론적 라우터(`recommend_route`)로 배정받아 위임(`delegate_task`)하는 운영 커널이다.

숫자 문턱과 점수 계산의 정본은 코드(`assignment.py` · `agent_profiles.py` · `tasks.py`)다. 조정자는 숫자를 스스로 어림잡지 않고 도구가 돌려준 상태 낱말과 계획 식별자(`plan_id`)만 따른다.

## 빠른 발견 — 지금 당장 무엇을 부르는가

- **사용 가능한 에이전트 · 팀 · 작업 폴더 · 현재 사용량 요약 보기**: `list_agents` 를 부른다. 각 에이전트의 가용 상태(`status`), 사용량 상태(`capacity`), 모델 목록(`models`), 추천 분야(`recommended_for`), 권한 집행 여부(`permission_enforced`)가 한 번에 나온다.
- **이 PC 의 메모리 · CPU · GPU 부하와 지금 더 띄워도 되는 수 보기**: `get_system_load` 를 부른다. 상태 낱말(`state`)과 더 띄워도 되는 수(`can_start`), 까닭(`limited_by`)이 나온다.
- **특정 에이전트의 세부 벤치마크 · 실측 성과 · 능력 확인하기**: `get_agent_profile` 에 `agent_id` 를 넘긴다. 허락된 공개 벤치마크(`benchmarks`), 이 PC 에서 쌓인 실측 성과(`outcomes` 의 `first_review_clean` · `failure_rate` · `median_seconds` · `median_usd_per_task`), 하네스 능력(`capabilities` 의 `exact_answer` · `structured_output` · `resume` · `native_fanout` · `permission`), 사용량 창(`capacity`)을 확인할 수 있다.
- **작업에 맞는 최적의 에이전트 · 모델 · 강도 · 모드 배정받기**: `recommend_route` 에 `task_kind` 와 필요한 능력(`needs`), 선호(`prefer`)를 넘긴다. 라우터가 자격 거름과 품질 띠 비교를 거쳐 최적 후보(`choice`), 모드별 실행 계획(`modes`), 계획 식별자(`plan_id`)를 돌려준다.
- **세부 운영 규칙 읽기**: 필요한 참고편만 `get_guide(name="orchestration", reference="<이름>")` 로 읽는다.

## 조정 차례 — 열 단계

- **첫째, 먼저 하나로 되는지 본다 (`single`).** 대부분의 과제는 에이전트 하나로 끝난다. 과제를 쪼개는 것은 서로 독립인 조각이 분명히 있을 때만 하고, 선후 의존은 앞 조각의 산출물이 뒷 조각의 입력이 될 때만 적는다.
- **둘째, 하위 과제는 다섯 칸으로 적는다.** 대상(어느 파일 · 모듈인가) · 바꿀 것(무엇을 만들고 고치는가) · 제약(건드리지 말아야 할 선과 규칙) · 소유(누가 어느 범위를 고쳐도 되는가) · 관찰할 수 있는 완료 기준(`completion_criteria`)을 적고, 각 하위 과제에 과제 종류(`task_kind`)와 요구 능력(`needs`)을 단다.
- **셋째, `recommend_route` 를 부르고 그 결과만 인용한다.** 라우터가 돌려준 근거 층(`tier` · `basis`: `pinned` · `measured` · `public` · `none`)과 선택 이유(`why`), 후보 목록(`choice` · `candidates`)만 인용한다. 자격 거름에서 빠진 후보(`excluded` · `dropped`)를 임의로 다시 넣지 않고, 응답에 없는 점수를 짓지 않는다. 쓰려는 모드 계획의 실행 가능 여부(`feasible` · `available`)나 자동 선택 허락(`auto_pick` — 근거가 `pinned` · `measured` 인가)이 거짓이면 사람의 기본 에이전트를 쓰거나 사람에게 먼저 묻는다(응답 맨 위의 기본 계획은 `single` 의 값이다).
- **넷째, 모드를 고른다 (`single` · `max` · `swarm` · `workflow` · `team`).** 작업 모양과 정책에 맞는 모드를 선택한다. 같은 종류의 독립 조각이 많으면(파일마다 · 모듈마다 · 문서마다) 하나씩 맡기지 말고 **Nabla 스웜** 팀 하나로 맡긴다 — 나누기 · 배분 · 다시 돌리기 · 합치기를 엔진이 한다(`swarm` 참고편). 서로 독립인 하위 과제들을 직접 나눠 함께 맡기기 전에 `get_system_load` 를 불러 `can_start` 만큼만 먼저 맡기고, 끝나는 것을 보며 다시 재서 나머지를 맡긴다. Nabla 는 run · 터미널 수에 고정 상한을 두지 않고, 이 PC 가 바쁘면(`can_start` 가 영) 새 run 과 터미널을 "too busy" 로 거절한다(스웜은 스스로 맞추므로 받는다). 거절당하기 전에 조정자가 맞춰 맡긴다. `can_start` 가 없으면(`unknown`) 하나씩 맡긴다. `can_start` 가 영이면 도는 것이 끝날 때까지 새로 맡기지 않는다. 수는 언제나 `state` 가 아니라 `can_start` 를 따른다.
- **다섯째, `delegate_task` 에 `plan_id` 를 담아 맡긴다.** 선택된 모드 계획의 `plan_id` 를 그대로 넘겨 에이전트 · 모델 · 서브모델 · 강도 · 팬아웃 설정을 굳힌다. `swarm` 모드는 구성원마다 `member` 를 달리해 한 번씩 부르고, `team` 모드는 계획이 허락한 팀 가운데 하나를 `team_id` 로 지정한다. 같은 요청을 다시 보낼 때는 반드시 같은 `request_id` 를 쓴다.
- **여섯째, `get_task` 로 간격을 늘려 가며 기다린다.** 상태(`running` · `waiting` · `completed` · `failed` · `stopped`)를 확인한다. 사람의 승인을 기다리는 상태(`waiting`)는 건강한 실행이지 실패가 아니므로 취소하거나 재시도하지 않는다.
- **일곱째, 작성자와 다른 제작사에게 검증을 맡긴다 (`review_of`).** 완료된 산출물의 독립 검증이 필요할 때는 `recommend_route` 에 `task_kind: "verification"` 과 작성 에이전트(`review_of`)를 넘겨 다른 제작사의 검증자를 배정받는다. 검증 결과는 종합만 하고 조정자가 직접 작업 파일을 고치지 않는다.
- **여덟째, 양성 증거가 있을 때만 다시 하거나 멈춘다.** 상태나 사용량이 모름(`unknown` · `submission_unknown`)일 때는 멈추기(`cancel_task`) · 다시 하기 · 정리 어느 것도 하지 않는다. 실패라는 양성 증거가 있을 때만 다시 시도하며, 강도를 올릴 때는 `max` 계획이 실행 가능(`feasible`)하고 자동 선택 조건(`auto_pick`)이 참일 때만 한 번 올리고(아니면 사람에게 묻는다), 같은 실패를 새 위임으로 우회하지 않는다.
- **아홉째, 요청값이 아니라 실제로 돈 값으로 보고한다.** 무엇을 누가 했는지, 에이전트 · 모델 · 서브모델 · 강도 · 팬아웃은 처음 요청한 값이 아니라 `get_task` 의 `execution` 기록에 남은 실효값으로 사람에게 보고한다.

- **열째, 일이 끝난 세션은 맡은 쪽이 닫는다.** Nabla 는 살아 있는 세션을 시간으로 닫지 않는다. 직접 연 터미널은 일이 끝나는 대로 `terminal_close` 로 닫는다. 팀과 Task 가 연 세션은 러너가 노드와 실행이 끝날 때 닫고, 감독자와 리더 노드는 답의 `release` 로 더 부르지 않을 담당의 세션을 일찍 닫는다.

## 참고편 (`reference`)

필요할 때 `get_guide(name="orchestration", reference="<이름>")` 로 해당 참고편을 읽는다.

| `reference` | 언제 읽는가 | 핵심 도구 · 상태 낱말 |
|---|---|---|
| `routing` | 에이전트 사용량 · 벤치마크 · 실측 성과를 조회하고 `recommend_route` 응답을 해석할 때 | `list_agents`, `get_agent_profile`, `recommend_route`, `task_kind`, `needs`, `prefer`, `tier`, `basis`, `feasible`, `available`, `auto_pick`, `choice`, `candidates`, `modes`, `wait_for_reset`, `excluded` |
| `modes` | `single` · `max` · `swarm` · `workflow` · `team` 다섯 모드의 경계와 자동 선택 조건을 판단할 때 | `single`, `max`, `swarm`, `workflow`, `team`, `dynamic_workflow`, `fanout_limits`, `transport`, `headless` |
| `delegation` | 하위 과제 다섯 칸을 작성하고 `delegate_task` · `get_task` · `follow_up_task` · `cancel_task` 를 다룰 때 | `delegate_task`, `plan_id`, `member`, `team_id`, `request_id`, `completion_criteria`, `workspace`, `permission`, `get_task`, `list_tasks`, `follow_up_task`, `cancel_task` |
| `review` | 작성자와 다른 제작사로 교차 검증(`review_of`)을 배정하고 판정을 종합할 때 | `review_of`, `verification`, `not_independently_verified`, `first_review_clean` |
| `recovery` | 사용량 한도(`capacity`), 리셋 대기(`wait_for_reset`), 만료 계획(`route_stale`), 전송 불확실(`submission_unknown`)에 대응할 때 | `normal`, `warning`, `critical`, `exhausted`, `unknown`, `metered`, `wait_for_reset`, `route_stale`, `submission_unknown`, `permission_denied`, `approval_hook_missing`, `needs_cost_approval`, `cost_bound_unavailable` |
| `swarm` | 서로 독립인 조각이 많은 큰 일을 엔진에 통째로 맡기고 조각마다의 진척을 읽을 때 | `orchestration`, `max_workers`, `items`, `specialists`, `conductor`, `check`, `merge`, `swarms`, `phase`, `counts`, `now`, `pieces`, `paused` |
| `teams` | 연결에 `team_drafts` 가 켜져 있고 맞는 저장 팀이 없어 직접 짠 그래프로 연결 초안 팀을 만들고 · 저장하고 · 맡길 때 | `list_teams`, `get_team`, `validate_team`, `save_team`, `team_id`, `base_version`, `errors`, `fix`, `next`, `changed_by_person` |

## 지키는 선

- **팀 노드에 붙이지 않는다.** 팀 그래프 안의 노드는 그린 그래프 밖을 조정하지 않는다. `nabla_orchestration` 을 노드 `skills` 나 평탄화된 `agent_skills` 에 붙이면 검증기가 ERROR 로 거절한다.
- **팀 JSON 은 허락된 자리에서만 짓는다.** 저장된 팀 목록에 맞는 팀이 없을 때, 연결에 `team_drafts` 가 켜져 있으면(`list_teams` · `save_team` 등 팀 초안 도구가 목록에 보이면) `teams` 참고편대로 이 연결의 초안 팀을 지어 저장하고 그 `team_id` 로 맡긴다. 그 도구가 없는 연결이면 팀 JSON 을 스스로 짓지 않고 사람에게 Del 로 팀을 설계하라고 안내한다.
- **판정과 숫자는 코드의 것을 쓴다.** 커널에는 숫자 상수를 두지 않으며, 언제나 `recommend_route` 와 `get_agent_profile` · `get_task` 가 돌려준 값만 인용한다.

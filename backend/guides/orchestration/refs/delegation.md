# 참고편: `delegation` — 과제 명세 다섯 칸 · 위임 · 기다리기

## 1. 하위 과제 명세 다섯 칸

`delegate_task` 의 `task` · `context` · `completion_criteria` 를 적을 때는 워커가 추측하지 않도록 다섯 칸을 빠짐없이 채운다.

1. **대상 (Target)**: 작업할 정확한 파일, 모듈, 함수, 또는 문서 범위.
2. **바꿀 것 (Change)**: 새로 만들거나 고칠 동작과 입출력 계약.
3. **제약 (Constraints)**: 건드리면 안 되는 파일, 유지해야 할 불변식, 성능·보안·형식 규칙.
4. **소유 (Ownership)**: 병렬 작업에서 이 워커가 고쳐도 되는 파일 범위와 다른 워커가 맡은 범위의 경계.
5. **관찰할 수 있는 완료 기준 (`completion_criteria`)**: 통과해야 할 테스트 명령, 검증 기준, 산출물 조건을 문자열 목록으로 명시한다.

## 2. `delegate_task` 로 맡기기

- **계획 고정 (`plan_id`)**: `recommend_route` 가 돌려준 `modes.<모드>.plan_id`(또는 `choice.plan_id`)를 `plan_id` 인자에 그대로 넘긴다. 서버는 이 계획에 적힌 에이전트 · 모델 · 서브모델 · 강도 · 전송로(`transport`) · 팬아웃(`dynamic_workflow` · `fanout_limits`)을 Task 기록에 굳혀 실행기에 전달한다.
- **모드별 추가 인자**:
  - `single` · `max` · `workflow`: `plan_id` 만 넘기면 된다.
  - `swarm`: 같은 `modes.swarm.plan_id` 에 구성원마다 `member` 인자(계획의 `members` 안에 든 `agent_id`)와 고유한 `request_id` 를 주어 각각 한 번씩 호출한다.
  - `team`: `modes.team.plan_id` 와 함께 계획이 허락한 `team_id` 를 넘긴다.
  - 연결 초안 팀(`save_team` 로 저장한 것): `plan_id` 없이 `team_id` 만 넘긴다(`teams` 참고편). 도는 방식이 스웜인 팀도 같고, 한 번만 부른다(`swarm` 참고편).
- **권한 (`permission`)**: 읽기·분석·설계·검증 과제는 기본값 `"plan"`(읽기 전용)으로 맡기고, 실제 파일 수정이 필요한 과제만 `"edits"` 를 요청한다. 어떤 연결도 `"full"` 권한은 쓸 수 없다.
- **작업 폴더 (`workspace`)**: `list_agents` 의 `workspaces` 에 나온 루트 별칭(`name` 또는 `name/subfolder`)으로 지정한다. 이 PC 의 절대 경로를 넣지 않는다.
- **멱등 열쇠 (`request_id`)**: 새 과제나 새 구성원 위임마다 새 `request_id` 를 만든다. 응답이 끊기거나 `submission_unknown` 이 나왔을 때만 **같은 `request_id` 와 같은 인자**로 재전송한다.

- **동시에 맡길 수 (`get_system_load`)**: 여러 개를 함께 맡기기 전에 부른다. 돌려준 `can_start` 를 넘겨 맡기지 않고, 맡긴 것이 끝날 때마다 다시 재서 나머지를 맡긴다. 수는 `state` 가 아니라 `can_start` 로 정한다 — GPU 만 높을 때는 `state` 가 `warning` · `critical` 이어도 벤더 CLI 를 띄울 자리가 남을 수 있다. `limited_by` 는 지금 무엇이 막는지(`memory` · `cpu` · `gpu` · `runs`)를 말한다. `can_start` 가 영인 동안 Nabla 는 새 run · 터미널을 HTTP 429("This computer is too busy …")로 거절한다 — 그 거절은 실패가 아니라 기다리라는 뜻이니, 같은 `request_id` 로 나중에 다시 맡긴다. 스웜 팀은 거절하지 않는다. 들어가는 만큼으로 시작하고, 메모리가 없으면 기다렸다가 스스로 시작한다. 값이 `null` 인 칸은 못 잰 것이지 여유가 있다는 뜻이 아니다.

## 3. `get_task` · `list_tasks` 로 기다리기와 `follow_up_task` · `cancel_task`

- **간격을 늘려 가며 폴링**: `delegate_task` 가 시작된 직후부터 `get_task(task_id)` 로 상태를 읽되, 짧은 간격에서 시작해 점차 간격을 늘려 가며 기다린다.
- **상태(`status`) 해석**:
  - `running`: 실행 중이다. 계속 기다린다. 스웜 팀이면 `swarms` 가 조각마다의 진척을 싣는다(`swarm` 참고편).
  - `waiting`: 실행 중 사람 승인 게이트(Needs you)에서 사람의 결정을 기다리는 상태다. **기다리는 워커는 건강한 상태다** — 고장이나 멈춤으로 오해해 `cancel_task` 를 부르지 말고 사람에게 승인 대기 중임을 알린다.
  - `completed`: 실행이 끝났다. `result` 와 `execution`(실제로 돈 에이전트 · 모델 · 서브모델 · 강도 · 팬아웃)을 읽는다.
  - `failed` · `stopped`: 실행이 실패했거나 멈췄다 (`recovery` 참고편).
- **세션 이어가기 (`follow_up_task`)**: 끝난 Task 에 후속 지시를 보낼 때는 `follow_up_task(task_id, request_id, message)` 를 쓴다. 부모 Task 가 계획으로 팬아웃을 굳혔다면 같은 팬아웃 갈래의 세션을 안전하게 이어 간다.
- **멈추기 (`cancel_task`)**: 사람이 취소를 요청했거나 명백한 오류 증거가 있을 때만 부른다.

## 4. 끝난 세션 닫기

Nabla 는 살아 있는 세션을 시간으로 닫지 않고 세션 수에 고정 상한도 두지 않는다. 일이 끝난 세션은 그 일을 맡은 쪽이 닫는다.

- **직접 연 터미널**: `terminal_open` 으로 연 것은 일이 끝나는 대로 `terminal_close` 로 닫는다. 닫지 않으면 사람이 닫을 때까지 남아 이 PC 의 메모리를 쓴다.
- **Task 와 팀**: 러너가 노드가 끝날 때와 실행이 끝날 때 닫는다. 팀이 청한 handoff 의 터미널도 그 실행이 끝날 때 닫힌다(보는 사람이 있거나 받은 에이전트가 아직 일하면 둔다). 조정자가 따로 닫을 것이 없다.

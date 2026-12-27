# 참고편: `routing` — 에이전트 조회와 배정 결과 읽기

조정자는 어림짐작으로 에이전트나 모델을 고르지 않는다. 언제나 `list_agents` · `get_agent_profile` 로 현재 상태와 지표를 확인하고, `recommend_route` 로 결정론적 배정 계획을 받아 그 결과만 인용한다.

## 1. 에이전트 · 사용량 · 벤치마크 · 실측 성과 찾는 법

1. **`list_agents` — 연결 범위와 현재 상태 한눈에 보기**
   - 연결이 허락한 에이전트(`agents`), 저장된 팀(`teams`), 작업 폴더 별칭(`workspaces`), 최대 권한(`max_permission`)을 돌려준다.
   - 각 에이전트 행에는 가용 여부(`status`), 사용량 상태(`capacity` 의 `state` · `pool_group`), 지원 모델(`models`), 추천 과제(`recommended_for`), 권한 집행 여부(`permission_enforced`), 프로필 판(`profile_rev`)이 실린다.
2. **`get_agent_profile` — 특정 에이전트의 벤치마크와 실측 성과 자세히 보기**
   - 인자: `agent_id`(필수), 선택 `sections`(`status`, `capacity`, `models`, `outcomes`, `benchmarks`, `capabilities`, `recommended` 등 필요한 묶음만 지정 가능).
   - `capacity`: 현재 사용량 상태(`normal` · `warning` · `critical` · `exhausted` · `unknown` · `metered`), 남은 여유나 사용 비율, 리셋 시각(`resets_at`), 같은 과금 풀 묶음(`pool_group`).
   - `benchmarks`: 재배포 · 파생 출력 · 선택 안내 허락이 모두 확인된 공개 출처(`epoch` · `arena` · `registry`)의 지표와 출처 표기.
   - `outcomes`: 이 PC 에서 쌓인 진짜 실행의 실측 성과 — 첫 리뷰 통과율(`first_review_clean`), 실패율(`failure_rate`), 걸린 시간 중앙값(`median_seconds`), 과제당 비용 중앙값(`median_usd_per_task`) 및 Wilson 구간과 표본 수.
   - `capabilities`: 정확한 답 출처(`exact_answer`), 구조화 출력(`structured_output`), 세션 이어가기(`resume`), 네이티브 팬아웃 제어(`native_fanout`), 권한 집행(`permission`).

## 2. `recommend_route` 부르기

하위 과제의 종류와 요구 조건을 넘겨 실행 계획을 받는다.

- `task_kind` (필수): 과제 종류.
  - `coding` · `agentic` · `research` · `verification` · `writing` · `triage` · `planning` · `math` · `reasoning` · `long_context` · `general`. 옛 별칭도 받는다: `debugging` → `coding`, `refactoring` → `coding`, `review` → `verification`, `architecture` → `planning`. 이 밖의 이름은 스키마가 거절한다(`Invalid tool arguments`).
- `needs` (선택): 하위 과제가 요구하는 하네스 능력과 권한.
  - `files`: 파일 읽기·쓰기가 필요한가
  - `mcp`: MCP 도구가 필요한가
  - `structured_output`: 스키마 강제 구조화 출력이 필요한가
  - `resume`: 세션 이어가기가 필요한가
  - `exact_answer`: 화면 스크랩이 아닌 정확한 답 출처가 필요한가
  - `long_running`: 긴 실행 시간이 필요한가
  - `permission`: `"plan"`(읽기 전용) 또는 `"edits"`(파일 수정)
- `prefer` (선택): 최상위 품질 띠(`top_band_threshold`) 안에서 후보 순서를 고르는 기준.
  - `"quality"`(기본, 품질 점수 우선) · `"usage_headroom"`(사용량 여유 우선) · `"cost"`(비용 절감 우선) · `"speed"`(속도 우선)
  - 사람이 무엇을 먼저 볼지 말했을 때만 넘긴다. 비우면 `stakes` 가 정한다.
- `fields` (선택, 최대 셋): `task_kind` 만으로 일이 드러나지 않을 때 일이 걸친 분야. 예를 들어 한국어 계약서 검토는 `["legal", "korean"]`, 구조 해석 코드는 `["engineering", "coding"]` 이다. 고를 수 있는 이름은 도구의 스키마에 있고, 스키마에 이 인자가 없는 설치에서는 넘기지 않는다.
- `stakes` (선택): 틀리면 얼마나 곤란한가.
  - `"critical"`: 이끄는 일 · 검토 · 되돌리기 어려운 일 — 가장 센 것
  - `"balanced"`: 보통의 일 — 충분히 잘하는 것 가운데 일 하나의 값이 적은 것
  - `"economy"`: 잘게 나눈 많은 일 — 충분히 잘하는 것 가운데 사용량이 많이 남은 것
  - 비우면 `task_kind` 가 정한다. 한 일 안에서도 조각마다 다르게 넘긴다.
- `agent_id` (선택): 사람이 특정 에이전트를 이름으로 지정했을 때만 넘긴다. 지정한 에이전트가 자격 거름에서 빠지면 다른 에이전트로 몰래 바꾸지 않고 거절 사유를 돌려준다.
- `review_of` (선택): 검증 과제에서 작성자 에이전트 ID 를 넘기면 같은 제작사(vendor family)를 후보에서 뺀다(`review` 참고편).

## 3. `recommend_route` 응답 읽는 법

- `route_id`: 이번 배정 계산의 결정론적 식별자(`rte_...`).
- `tier` / `basis`: 선택 근거의 층. 네 층은 섞이지 않는다. 후보(`candidates` · `choice`)마다 `tier` 가 그 층이고, `basis` 는 순위를 낸 근거(`public` · `measured`)다. `measured` 층은 그 후보가 돌 바로 그 구성(에이전트 · 모델 · 서브모델 · 강도)에서 이 과제 종류로 잰 결과가 있을 때만 서고, 같은 에이전트의 다른 모델이나 강도에서 잰 값으로는 서지 않는다.
  - `pinned`: 사람이 정책이나 요청(`agent_id`)으로 직접 지정한 구성
  - `measured`: 정책이 켠 상태에서 이 PC 에 충분한 표본이 쌓인 실측 성과로 고른 구성
  - `public`: 공개 벤치마크 순서로만 고른 구성 — 자동으로 강제 선택하지 않고 사람의 기본값을 쓰거나 확인받는다
  - `none`: 점수도 지정도 없는 구성
- `feasible` / `available` / `auto_pick`: 각 모드 계획(`modes.<모드>`)이 현재 정책과 하네스 능력으로 실행 가능한지(`feasible: true` · `available: true`)와 자동 선택 허락 여부(`auto_pick`)를 나타낸다. 응답 맨 위의 `auto_pick` 은 기본 계획(`plan`)의 값이다. `auto_pick` 은 그 계획이 실제로 돌릴 구성이 모두 `pinned` · `measured` 일 때만 참이다(`swarm` 은 구성원 전원, `max` 는 그 계획의 강도로 도는 구성). 종량제로 과금되는 구성과 과금 방식을 말하지 않은 구성은 층과 상관없이 거짓이다. `workflow` 는 정책이 그 에이전트와 과제 종류에 `workflow` 를 지정했을 때만 참이고, `team` 는 정책이 팀을 지정할 길이 아직 없어 늘 거짓이다. 기다림을 권하는 응답(`wait_for_reset`)과 적격 후보가 없는 응답도 거짓이다. 다른 모드를 쓸 때는 반드시 `modes.<모드>` 의 값을 따로 확인한다.
- `choice` / `pick` / `candidates`: 1순위 선택(`choice` · `pick`)과 적격 후보 목록(`candidates`). 각 후보에는 `agent_id`, `model`, `submodel`, `effort`, `basis`, `metric`, `score`, `source`, `why` 가 들어 있다. 목록은 앞선 20개까지이고(에이전트가 더 많으면 그 수만큼) 에이전트마다 가장 앞선 후보는 늘 들어 있다. 전체 수는 `candidates_total` 이다. 후보의 실측 성과 · 능력 · 값은 `get_agent_profile` 에서 본다.
- `setup` / `standard`: 후보마다 고른 강도와 그 근거(`setup` — 점수, 1등보다 뒤진 정도 `gap`, 오차 `error`, 치른 시험 수 `tests`, 어림인지 `estimated`), 응답 맨 위에 이 일에 쓴 무게와 분야, 자료의 날(`as_of`), 분야마다의 믿음 등급(`trust`)이 실린다. `estimated` 가 참이거나 등급이 `weak` 면 그 사실을 함께 말한다. `stronger_elsewhere` 가 있으면 이 PC 에 연결하지 않은 더 센 모델이니 사람에게 연결할지 묻는다.
- `modes`: 다섯 모드(`single` · `max` · `swarm` · `workflow` · `team`) 각각의 실행 계획과 `plan_id` · `feasible` · `available` (`modes` 참고편).
- `wait_for_reset`: 최상위 후보가 사용량 한도에 닿았지만 곧 리셋되고 다른 작업이 막히지 않을 때(`action: "wait_for_reset"`), 낮은 모델로 내리는 대신 리셋 시각(`resets_at`)까지 기다리라고 알려 주는 안내(`recovery` 참고편).
- `excluded` / `dropped`: 자격 거름에서 빠진 후보와 그 이유(`disabled`, `not_installed`, `not_logged_in`, `fable_locked`, `superseded_build`, `retiring_soon`, `metered_unapproved`, `cloud_route`, `capability_missing`, `permission_ceiling`, `quota_exhausted`, `quota_critical`, `not_in_connection_allow`, `transport_unfit`). 걸러진 후보는 다시 집어 넣지 않는다.

# 참고편: `recovery` — 사용량 상태별 행동 · 리셋 대기 · 실패 복구

## 1. 사용량 상태(`capacity.state`)별 행동

라우터(`recommend_route`)와 프로필(`get_agent_profile` · `list_agents`)은 각 에이전트의 사용량 상태를 여섯 낱말로 알린다.

| 상태 (`capacity.state`) | 뜻 | 라우터와 조정자의 행동 |
|---|---|---|
| `normal` | 여유가 충분함 | 모든 모드(`single` · `max` · `swarm` · `workflow` · `team`)의 적격 후보가 된다. |
| `warning` | 사용량이 차오르는 중 | `single` · `max` 는 가능하나, 사용량을 크게 쓰는 `swarm` · `workflow` 자동 선택에서는 제외된다. |
| `critical` | 한도에 매우 가까움 (`quota_critical`) | 자동 배정 후보에서 제외되고 다음 적격 후보로 넘어간다. |
| `exhausted` | 한도 소진 (`quota_exhausted`) | 후보에서 제외된다. 단, 곧 리셋되고 다른 일이 막히지 않으면 `wait_for_reset` 을 제안한다. |
| `unknown` | 사용량을 측정하지 못함 | **양성 증거 원칙**에 따라 후보에서 거르지도 않고 순서를 내리지도 않는다. |
| `metered` | 종량 과금 자리 | 정책(`allow_metered`)에서 넘침 동의가 켜진 때만 후보가 되며, 동의가 없으면 `metered_unapproved` 로 제외된다. |

## 2. 리셋 대기 (`wait_for_reset`)

최상위 후보가 `exhausted` 이지만 리셋 시각(`resets_at`)이 정책의 대기 문턱 안에 있고 다른 급한 작업이 막히지 않을 때(`other_work_blocked: false`), `recommend_route` 는 `action: "wait_for_reset"` 과 `wait_for_reset` 묶음(`agent_id`, `resets_at`, `wait_seconds`, `fallback_choice`)을 돌려준다.
- 기다릴 수 있는 작업이면 낮은 품질의 모델로 바로 내리지 않고 사람에게 리셋 시각(`resets_at`)까지 기다릴지, 아니면 `fallback_choice` 로 바로 실행할지 안내한다.
- 지금 당장 다른 작업이 막혀 기다릴 수 없다면 `recommend_route` 에 `other_work_blocked: true` 를 넘겨 즉시 실행 가능한 차선 후보의 `plan_id` 를 받는다.

## 3. 도구 오류와 실패 복구 규칙

- **`submission_unknown` (전송 결과 불확실)**: 요청이 타임아웃됐거나 연결이 끊겨 서버가 작업을 시작했는지 모를 때는 **절대로 새 `request_id` 를 만들지 않는다.** 반드시 같은 `request_id` 와 같은 인자로 `delegate_task`(또는 `follow_up_task`)를 다시 부른다. 서버는 이미 만들어진 Task 가 있으면 그대로 돌려주고 중복 실행을 막는다.
- **`route_stale` (만료되었거나 정책·자격이 바뀐 계획)**: `plan_id` 가 만료되었거나 그 사이 사용량·정책·연결 범위가 바뀌어 `delegate_task` 가 `route_stale` 로 거절하면, 기존 `plan_id` 를 재시도하지 말고 `recommend_route` 를 새로 불러 새 `plan_id` 를 받은 뒤 새 `request_id` 로 맡긴다.
- **`permission_denied` · `approval_hook_missing` (권한 또는 승인 훅 거절)**: 어떤 대체 모델이나 새 위임으로도 우회하지 않는다. 즉시 멈추고 사람에게 원인을 보고한다.
- **`needs_cost_approval` · `cost_bound_unavailable` · `api: spend limit reached` (비용 문의 거절)**: 대상이 종량(돈이 나가는) 모델이다. `delegate_task` 가 `needs_cost_approval` 접수증을 주면 작업은 만들어졌지만 사람이 nabla 의 Inbox 에서 비용을 승인하기 전에는 시작하지 않는다 — 새 `request_id` 로 다시 맡기지 말고 사람에게 승인을 청한 뒤 `get_task` 로 본다. `cost_bound_unavailable` 은 승인으로도 열리지 않는다(지출 상한을 증명할 수 없다) — 같은 대상을 다시 맡기지 말고 구독이나 로컬 대상을 고르거나 사람에게 보고한다. `api: spend limit reached` 는 승인한 예산이 끝났다는 뜻이다 — 다른 모델(구독 모델 포함)로 우회해 다시 보내지 말고 멈춰서 사람에게 보고한다.
- **실패 뒤 재시도와 `max` 승격**:
  - 상태가 `unknown` 이거나 `waiting` 일 때는 실패가 아니므로 취소하거나 다시 맡기지 않는다(양성 증거 원칙).
  - `get_task` 가 `failed` 를 확인했을 때만 복구를 판단한다.
  - 추론 강도를 올려 다시 시도할 때는 `recommend_route` 의 `modes.max.auto_pick` 이 참일 때만 `max` 계획(`modes.max.plan_id`)으로 **한 번만** 올려 맡긴다. `modes.max.auto_pick` 이 거짓이거나 `max` 도 실패하면 같은 실패를 새 위임으로 우회하지 말고 사람에게 보고한다.

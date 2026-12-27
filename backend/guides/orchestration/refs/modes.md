# 참고편: `modes` — 다섯 실행 모드와 선택 기준

`recommend_route` 의 `modes` 묶음은 다섯 가지 실행 모양(`single` · `max` · `swarm` · `workflow` · `team`)마다 자격 여부, `auto_pick`, 실행 설정, 고유한 `plan_id` 를 돌려준다.

## 1. 모드 다섯의 뜻과 경계

| 모드 | 누가 펼치나 | 무엇을 하는가 | 언제 고르는가 |
|---|---|---|---|
| `single` | 펼치지 않음 (단일 실행) | 에이전트 하나를 라우터가 고른 모델 · 서브모델 · 일반 강도로 돌린다. 벤더 내부 팬아웃은 끈다(`transport: "headless"`, `dynamic_workflow: "off"`). | **기본 모드.** 하나의 작업 단위로 끝나는 모든 일반 과제. |
| `max` | 펼치지 않음 (단일 실행) | 에이전트 하나를 그 자리가 지원하는 가장 높은 일반 강도(예: `xhigh` · `max`)로 돌린다. 벤더 내부 팬아웃은 `single` 과 같이 끈다. | 정책이 해당 에이전트의 `max` 를 켰고, `modes.max.auto_pick` 이 참이며, 사용량이 `normal` · `warning` 이고, 앞선 `single` 실행이 실패했거나 사람이 고난도 과제로 지정했을 때. |
| `swarm` | **Nabla 가 펼침** (`delegate_task` 여러 번) | 서로 다른 제작사(vendor family)의 적격 구성원 여럿에게 같은 과제를 독립 검토하게 하거나 독립 하위 과제를 나란히 맡긴다. 각 구성원은 벤더 내부 팬아웃을 끈다. | 제작사가 다른 적격 후보가 여럿이고 `modes.swarm.auto_pick` 이 참이며 사용량이 `normal` 일 때. 독립 하위 과제 몇을 동시에 돌리거나 서로 보지 않는 교차 검토가 필요할 때. 조각이 많으면 이 계획 대신 Nabla 스웜 팀이다(`swarm` 참고편). |
| `workflow` | **벤더가 내부에서 펼침** | 에이전트 하나가 벤더 자체의 다중 에이전트 기능(`dynamic_workflow: "on"` 또는 하위 에이전트를 켜는 강도 `ultra` · `ultracode`)과 `fanout_limits` 를 켜고 `transport: "headless"` 로 돈다. | 정책이 그 에이전트와 과제 종류에 `workflow` 를 지정(`pinned`)했고, 능력 표의 `native_fanout` 이 지원되며, 사용량이 `normal` 일 때만. |
| `team` | **Nabla 팀 러너가 펼침** | 저장된 Nabla 팀 그래프(`team_id`) 하나를 통째로 실행한다. | 연결이 허락한 팀 가운데 과제 종류에 맞는 팀이 계획 목록에 있을 때. 자동 선택은 정책이 그 팀을 `pinned` 했을 때만 하며, 아니면 사람에게 묻는다. |

## 2. 중요한 경계 네 가지

- **`swarm` 과 `workflow` 를 섞지 않는다.** 기준은 **"누가 하위 작업을 펼치나"** 다. Nabla 밖의 조정자가 `delegate_task` 를 구성원마다 불러 펼치면 `swarm` 이고, 에이전트 하나가 자기 벤더 런타임 안에서 자식 에이전트를 띄우면(예: Kimi 의 Agent Swarm, Grok 의 workflow, Claude 의 `ultracode`, Codex 의 `ultra`) 이름에 상관없이 `workflow` 다.
- **라우터의 `swarm` 계획과 Nabla 스웜 팀을 섞지 않는다.** `swarm` 계획은 조정자가 구성원마다 `delegate_task` 를 불러 직접 펼치고 직접 합친다. Nabla 스웜은 도는 방식(`policy.orchestration.mode`)이 `swarm` 인 **팀**이라 `delegate_task` 한 번에 `team_id` 로 맡기고, 나누기 · 사용량을 본 배분 · 다시 돌리기 · 합치기를 엔진이 한다. 조각이 구성원 수보다 많으면 뒤의 것을 쓴다(`swarm` 참고편).
- **독립 조각은 기다리기 전에 전부 맡긴다.** 과제가 서로 의존하지 않는 여러 하위 과제로 나뉠 때는 첫 번째 하위 과제의 `get_task` 완료를 기다리지 말고, 독립 조각들의 `delegate_task` 를 먼저 나란히 모두 호출한 뒤 함께 폴링한다.
- **맞는 저장 팀이 없으면 팀을 지어내지 않는다.** `team` 모드가 적합해 보여도 `modes.team` 에 알맞은 `team_id` 가 없으면, 연결에 `team_drafts` 가 켜져 있지 않은 한 조정자가 직접 팀 JSON 을 만들지 말고 사람에게 **Del** 로 팀을 설계하라고 안내한다. `team_drafts` 가 켜진 연결이면 `teams` 참고편의 규칙 안에서 이 연결의 초안 팀을 짓고, 맡길 때는 저장이 돌려준 `team_id` 를 준다.

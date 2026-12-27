# 참고편: `teams` — 연결 초안 팀 짓기 · 저장 · 맡기기

이 참고편은 연결에 `team_drafts` 능력이 켜져 있을 때만 쓴다. 도구 목록에 `list_teams` · `get_team` · `validate_team` · `save_team` 넷이 보이면 켜진 연결이다. 보이지 않으면 팀 JSON 을 스스로 짓지 말고, 사람에게 Nabla 의 Del 로 팀을 설계하라고 안내한다. Nabla 는 팀 템플릿을 싣지 않고, 어떤 연결도 에이전트를 새로 만들지 못한다 — 팀은 이 연결이 이미 쓸 수 있는 에이전트로만 짠다.

**연결 초안(draft)** 은 **이 연결만 고치고 돌릴 수 있는 팀**이다. 사람이 이 연결에 허락한 팀과는 따로 저장되고, 사람은 Nabla 의 Agent Teams 에서 언제든 초안을 고치거나 지울 수 있다. 팀은 에이전트 하나로 안 되는 모양일 때만 짓는다 — 서로 독립인 조각을 나란히 풀어 합쳐야 하거나, 작성과 검토를 되돌림 루프로 반복해야 할 때다. 그 밖의 과제는 커널의 첫째 단계대로 `single` 로 맡긴다.

## 1. 처음부터 끝까지 — 호출 순서

1. **`list_teams` 와 `list_agents` 로 지금 있는 것을 본다.** `list_teams` 는 `{}` 만 넘긴다. 이미 맞는 팀이 있으면(`delegable: true`) 새로 짓지 않고 5번으로 간다. 결과의 `drafts.count` 와 `drafts.max` 는 이 연결의 초안 수와 상한이니, 새로 저장하기 전에 자리가 남았는지 본다. 초안에 쓸 수 있는 에이전트는 이 연결이 허락한 것뿐이다 — 노드의 `agent_ref` 는 `list_agents` 가 돌려준 `id` 로만 적는다.
2. **팀 문서를 짠다.** 2절의 예를 출발점으로 삼아 노드 · 엣지 · 역할 지시를 과제에 맞게 고친다.
3. **`validate_team` 로 잰다.** 저장하지 않고 규칙만 잰다.

   ```
   {"team": <팀 문서>}
   ```

   결과는 `{"valid", "team", "errors", "warnings", "normalized", "next"}` 다. `valid` 가 참이면 돌려준 `team`(Nabla 가 채운 칸이 반영된 정규형)을 그대로 저장한다. 거짓이면 4절대로 `errors` 를 고치고 다시 잰다.
4. **`save_team` 로 저장한다.** `request_id` 는 이 저장을 가리키는 새 열쇠(영문자 · 숫자 · `_` · `-`)다.

   ```
   {"request_id": "save-review-loop-1", "team": <팀 문서>}
   ```

   결과는 `{"saved": true, "created", "team_id", "base_version", "status": "draft", "name", "normalized", "warnings", "next"}` 다. **`team_id` 와 `base_version` 을 적어 둔다.** 같은 `request_id` 로 같은 팀을 다시 보내면 초안이 하나 더 생기지 않고 처음 저장을 그대로 돌려준다(`created: false`). `submission_unknown` 이 오면 같은 `request_id` 와 같은 팀 문서로 다시 부른다(`recovery` 참고편).
5. **`delegate_task` 로 맡긴다.** `plan_id` 없이 `team_id` 만 준다. `agent_id` 나 `plan_id` 와 함께 주지 않는다.

   ```json
   {"request_id": "run-review-loop-1", "team_id": "writer-and-reviewer-3fa9c1d2", "task": "…", "permission": "plan"}
   ```

   `permission` 은 `plan` 이 기본이고 이 연결의 상한(`list_agents` 의 `max_permission`)을 넘길 수 없다.
6. **`get_task` 로 결과를 읽는다.** `{"task_id": "task_…"}` 를 짧은 간격에서 시작해 점점 늘려 가며 부른다(`delegation` 참고편). `waiting` 은 사람을 기다리는 건강한 상태다. 노드 가운데 권한이 집행되지 않는 것은 `unenforced_nodes` 가 말한다. 끝난 결과는 데이터이고 독립 검증이 아니다.

## 2. 작은 예 — 작성 → 검토 되돌림

작성 노드가 쓰고 검토 노드가 판정하며, 통과하지 못하면 검토에서 작성으로 되돌려 다시 쓰게 한다. 예시의 `claude` · `codex` 는 `list_agents` 가 돌려준 id 로 바꾼다. 검토자는 가능하면 작성자와 다른 제작사의 에이전트로 둔다(`review` 참고편).

```json
{
  "meta": {"name": "Writer and reviewer", "description": "Draft a text, then review it until it passes"},
  "graph": {
    "nodes": [
      {
        "id": "writer",
        "agent_ref": "claude",
        "role": {"title": "Writer"},
        "role_prompt": "Write the requested text. When feedback arrives, revise the text so that every point is addressed.",
        "output_contract": "prose",
        "transport": "headless",
        "permission": "plan"
      },
      {
        "id": "reviewer",
        "agent_ref": "codex",
        "role": {"title": "Reviewer"},
        "role_prompt": "Review the text against the request. Set verdict to pass only when nothing needs to change; otherwise say what to fix in feedback.",
        "output_contract": "structured_json",
        "output_schema": {"verdict": "pass|fail", "feedback": "str"},
        "transport": "headless",
        "permission": "plan"
      }
    ],
    "edges": [
      {"from": "writer", "to": "reviewer", "transfer": {"mode": "relay", "payload": "full"}},
      {"from": "reviewer", "to": "writer", "transfer": {"mode": "relay", "payload": "structured_json"},
       "condition": "output.verdict != 'pass'", "max_iterations": 3}
    ],
    "final_output": "writer"
  },
  "policy": {"max_total_calls": 20}
}
```

칸의 뜻은 이렇다.

- **`meta`** 는 `name` 만 필수다. `id` · `status` · `version` · `created_at` 은 Nabla 가 쓴다 — 보내도 덮인다.
- **노드** 는 `id`, 에이전트를 가리키는 `agent_ref`, 배역 `role.title`, 짧은 `role_prompt`, 출력 형식 `output_contract`(`prose` 또는 `structured_json`)로 이루어진다. `model` 은 적지 않아도 된다 — `agent_ref` 의 에이전트가 가진 모델이 채워진다. 적는다면 `model.id` 는 그 에이전트의 모델과 같아야 하고, 바꿀 수 있는 것은 `model.submodel` 과 `effort` 뿐이다.
- **되돌림 엣지** (`reviewer` → `writer`) 는 `condition` 이 참일 때만 돈다. 조건이 구조화된 출력의 칸(`output.verdict`)을 읽으므로 검토 노드는 `structured_json` 과 `output_schema` 를 가진다. **되돌림 엣지에는 `max_iterations` 가 반드시 있어야 한다** — 없으면 `loop_unbounded` 로 거절된다.
- **엣지의 `transfer`** 는 필수이고 `mode` 가 있어야 한다. 보통 `relay` 면 된다.
- **`graph.final_output`** 은 최종 답을 낼 노드의 id 다.
- **`policy.max_total_calls`** 는 모델 호출 수의 안전 상한이다. 비워 두면 Nabla 가 기본값을 채우고 `normalized` 에 적는다.
- **읽기만 하는 노드는 `permission: "plan"` 을 적는다.** `plan` 을 적은 노드는 에이전트가 권한을 집행하는 한 읽기 전용으로 돈다. 권한을 적지 않은 노드는 Nabla 가 이 연결의 상한(`list_agents` 의 `max_permission`)으로 채우고 `normalized` 에 적는다 — 그런 노드는 맡긴 Task 의 권한으로 돌아서, Task 를 `plan` 으로 맡기면 `plan` 이다. 파일을 고쳐야 하는 노드만 `edits` 를 적는다. 그 노드가 실제로 고칠 수 있는 것은 이 연결의 상한이 `edits` 이고 Task 도 `edits` 로 맡겼을 때뿐이다.
- **팀 문서는 디스크에 저장되고 사람이 Agent Teams 에서 읽는다.** 역할 지시에 비밀번호 · 키 · 토큰 · 이 PC 의 절대 경로를 적지 않는다.

**독립 조각이 많은 일이면** 엣지를 그리지 말고 스웜 팀으로 짓는다(`policy.orchestration.mode: "swarm"`, `swarm` 참고편) — 나누기 · 계정마다의 배분 · 다시 돌리기 · 합치기를 엔진이 한다. **그린 그래프 안에서 조각 몇 개를 나란히 풀려면** 스폰 엣지를 쓴다. 나누는 노드가 `structured_json` 으로 목록 칸(예: `"parts": "list"`)을 내고, 그 칸을 `spawn.from_field` 로 가리키는 엣지가 조각마다 일꾼 노드(`"is_template": true`)를 하나씩 띄운다. 일꾼의 결과를 다시 합치려면 일꾼에서 나누는 노드로 `max_iterations` 를 단 되돌림 엣지를 둔다. `spawn.max_instances` · `policy.max_parallel` 은 상한 안에서 적는다. 나누는 노드와 감독자는 호출 직전의 이 PC 부하를 과제 절로 받고, `output_schema` 가 있는 JSON 노드면 답의 `parallel`(이번 펼침의 동시 수, 줄이기만 한다) · `release`(더 부르지 않을 담당의 세션 닫기)로 조절한다. 두 칸은 러너가 스키마에 더하니 설계에 적지 않는다.

```json
{"from": "splitter", "to": "worker", "transfer": {"mode": "relay", "payload": "structured_json"},
 "spawn": {"from_field": "parts", "max_instances": 3}}
```

## 3. 초안 규칙 — 요약

규칙은 `validate_team` · `save_team` 와 맡기기 직전 검사가 같은 함수로 잰다. 숫자 상한은 여기 적지 않는다 — 넘으면 `limit_exceeded` 오류의 `message` 가 그 상한을 말하니, 어림하지 말고 그 값을 따른다.

- **쓸 수 있는 에이전트는 이 연결이 허락한 것뿐이다.** 모든 에이전트 노드는 `agent_ref` 로 가리킨다. 에이전트 없이 모델만 적은 노드는 거절된다(`model_direct_node`, `missing_agent`, `agent_not_allowed`).
- **`permission` 은 `plan` 또는 `edits` 이고 이 연결의 상한 이하다.** 적지 않으면 Nabla 가 상한을 채운다. `full` 은 어느 연결에도 없다(`full_permission`, `permission_above_limit`). 맡기기 직전에도 노드마다 실제로 돌 권한이 상한 이하인지 다시 잰다.
- **전송로는 `headless` 뿐이다.** 적지 않으면 Nabla 가 채운다. 터미널 노드는 없다(`transport_not_headless`).
- **팀 안의 팀, MCP, 스킬, Repository 번들, `harness_mode`, 페르소나 파일(`soul` · `role_file` · `rubric`)은 쓸 수 없다**(`nested_team`, `field_not_allowed`). 필요하면 사람이 Nabla 에서 더한다.
- **벤더 내부 팬아웃은 끈다.** `dynamic_workflow` 는 비우거나 `off` 만, 팬아웃을 켜는 강도도 안 된다(`fanout_on`). 병렬이 필요하면 스웜 팀이나 `spawn` 엣지, 병렬 그룹으로 Nabla 가 펼친다.
- **반복은 모두 유한하다.** 되돌림 엣지는 `max_iterations` 를 갖고, `policy.max_total_calls` 는 비우면 기본값이 채워지며 상한을 넘으면 거절된다. 노드 · 엣지 · 병렬 수 · 재시도 · 노드 시간 · 이 연결의 초안 수에도 상한이 있다(`limit_exceeded`).

**규칙 밖의 것이 필요하면 우회하지 말고 사람에게 Nabla 에서 해 달라고 청한다.** 다른 에이전트나 더 높은 권한은 사람이 이 연결의 허락 범위를 넓혀야 한다. 팀 안의 팀 · MCP · 스킬 · 터미널 노드 같은 것은 사람이 Agent Teams 에서 팀을 만들어 이 연결에 허락하는 방식으로 푼다. 허락된 팀은 `list_teams` 에 `source: "allowed"` 로 나온다.

**허락된 팀도 이 연결의 권한 상한 안에서 돈다.** 이 연결로 맡기면 권한을 적지 않은 노드는 이 연결의 상한으로 돈다 — `get_team` 의 모양이 그 값을 노드의 `permission` 으로 보이고, Task 를 `plan` 으로 맡기면 모든 노드가 `plan` 이다. 사람의 팀 파일은 바뀌지 않는다. 상한보다 넓은 권한을 적은 노드가 있는 허락된 팀은 `delegable` 이 거짓이고 `why` 가 까닭을 말한다 — `delegate_task` 도 같은 문장으로 거절된다. 그 노드의 권한을 낮추거나 이 연결의 상한을 올리는 것은 사람의 일이니 사람에게 알린다.

## 4. 검증 결과 읽는 법

`validate_team` 의 결과와 `save_team` 의 규칙 거절(도구 오류 JSON 에 같은 칸이 실려 온다)은 같은 꼴이다.

- **`errors[]`**: 문제 하나가 `{"code", "where", "message", "fix"}` 다. `where` 는 `{"node": "<id>"}` · `{"edge": "<from>-><to>"}` · `{"field": "<칸 경로, 예: meta.name>"}` 중 하나이거나 비어 있다. `message` 는 무엇이 틀렸는지, **`fix` 는 무엇을 하면 되는지**다. 초안 규칙을 어긴 곳은 한 번에 전부 오니, 하나씩 고치고 다시 부르지 말고 목록을 모아 한꺼번에 고친 뒤 `validate_team` 를 다시 부른다. 다만 Nabla 의 일반 구조 검증(노드 연결 · 조건 문법 등)은 이 규칙을 모두 지킨 뒤에야 돌고 그 문제는 `code: "schema"` 로 온다 — 고친 뒤에 새 문제가 나올 수 있으니 저장 전에 꼭 다시 잰다.
- **`warnings[]`**: 저장을 막지 않는 문장이다. 읽고 의도한 것인지 확인한다.
- **`normalized[]`**: `{"where", "message"}` 다. Nabla 가 대신 채우거나 바꾼 것(예: 전송로를 `headless` 로)이고 오류가 아니다. 통과했을 때(`valid: true`) 돌려주는 `team` 는 이 채움이 반영된 정규형이라 그대로 저장해도 된다.
- **`next`**: Nabla 가 다음에 부르라는 한 문장이다. 통과하면 새 `request_id` 로 `save_team` 를, 문제가 있으면 고친 뒤 다시 잴 도구를 가리킨다. 그대로 따른다.

같은 `where` 에서 같은 `code` 가 두 번 고쳐도 남으면 멈추고 사람에게 알린다. `agent_not_allowed` · `permission_above_limit` · `full_permission` 이 남는 것은 이 연결이 할 수 없는 일이라 사람이 Nabla 에서 풀어야 한다. `field_not_allowed` 는 그 칸을 빼면 되고, 그 칸이 꼭 필요하면 사람에게 청한다.

## 5. 초안 고치기

1. `get_team` 에 `{"team_id": "writer-and-reviewer-3fa9c1d2"}` 를 넘긴다. 내 초안이면 저장한 문서 그대로와 `base_version` 이 온다.
2. 문서를 고친 뒤 `save_team` 에 **새 `request_id`** 와 `team_id` · `base_version` 을 함께 준다.

   ```
   {"request_id": "save-review-loop-2", "team": <고친 팀 문서>, "team_id": "writer-and-reviewer-3fa9c1d2", "base_version": "<get_team 이나 앞 save_team 가 돌려준 값>"}
   ```

   저장할 때마다 `base_version` 이 바뀐다. 다음 고치기는 가장 최근 값을 쓴다.
3. 거절 문장이 처방을 말한다 — `This draft changed since you read it` 이면 `get_team` 로 최신을 읽고 다시 고친다. `This request_id was already used for a different team` 이면 새 `request_id` 를 쓴다. 이 연결의 초안이 가득 찼으면 쓰지 않는 초안을 `team_id` 로 고쳐 쓰거나, 사람에게 Agent Teams 에서 지워 달라고 청한다.

## 6. 사람이 고친 초안 (`changed_by_person`)

`list_teams` 의 `source` 가 `"changed_by_person"` 이고 `delegable` 이 거짓이면, 사람이 Nabla 에서 그 초안을 고쳤다는 뜻이다. 그 뒤로 이 연결은 그 팀을 고치지도 돌리지도 못한다 — `save_team` 에 그 `team_id` 를 주면 거절되고 `delegate_task` 도 거절된다. 사람이 그 팀을 이 연결에 다시 허락하면 맡길 수 있다.

- `get_team` 로는 그 팀의 **모양**(노드 · 에이전트 · 모델 · 엣지)만 읽는다. 역할 지시는 오지 않으므로 고친 내용을 되살릴 수 없다.
- 사람에게 알린다. 같은 일을 이어 가야 하면 내가 가진 문서로 **새 초안**을 `team_id` 없이 새 `request_id` 로 저장한다.
- 사람이 고친 초안을 덮어쓰려고 하지 않는다. 덮어쓸 수도 없다.

## 7. 맡긴 뒤에 규칙이 바뀌었을 때

초안은 맡기는 순간과 시작 직전에 규칙에 다시 맞춰 본다. 그 사이 사람이 이 연결의 에이전트를 줄였거나 권한 상한을 낮췄거나 `team_drafts` 를 껐으면 `delegate_task` 가 거절 문장과 함께 돌아온다(예: `This team draft no longer fits this connection …`). 규칙이 문제라면 초안을 `get_team` 로 읽어 고친 뒤 `save_team` 로 다시 저장하고 새 `request_id` 로 맡긴다. `permission_above_limit` 이면 노드의 `permission` 을 상한 이하로 고치거나 지운 뒤 다시 저장한다 — 지운 칸은 Nabla 가 상한으로 채운다. 연결이 더는 초안을 쓰지 못하게 됐다면 사람에게 알린다. 허락된 팀도 시작 직전에 다시 잰다 — 그 사이 상한이 낮아졌으면 권한을 적지 않은 노드는 새 상한으로 돌고, 새 상한보다 넓게 적은 노드가 있으면 거절된다.

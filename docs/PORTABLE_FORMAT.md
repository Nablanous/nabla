# Nabla 아키텍처 이동 포맷 — `.nabla.zip` (format_version 1·2·5, 옛 3·4 는 읽고 거절)

조직(협업 구조)을 다른 Nabla 인스턴스로 옮기거나, 제3자 플랫폼이 같은 협업 구조를
재구현할 수 있게 하는 공개 규격. 생성/해석 구현: `backend/bundle.py`.
machine-readable 스키마: `backend/schema/structure.schema.json`
(`$id: https://orchestra.local/structure.schema.json`).

## 1. zip 레이아웃

```
<id>.nabla.zip
├── manifest.json          # envelope — 아래 §2
├── structure.json         # 순수 Structure JSON(meta/graph/policy) — §3
├── repository_assets.json # 새 Eval/혼합 Bundle 참조가 있을 때만 동봉, format_version=5
├── models_required.json   # 필요 모델의 raw 정의 목록(models.json 항목 그대로)
├── structures/            # 조직 블록(kind=org) 참조 폐포 — 포함 시 format_version=2
│   └── <sid>.json         #   메인 구조가 (재귀적으로) 참조하는 하위 조직들
├── registry/
│   ├── skills/<name>.md   # 폐포 전체가 참조하는 파일만(전체 덤프 아님)
│   ├── souls/<name>.md
│   └── rubrics/<name>.md
└── (brain/ 은 없다 — 두뇌 동봉은 D108 에서 걷어냈다. 옛 번들의 brain/ 멤버는 경고 후 무시된다)
```

`structure.json` 은 오염 없는 순수 구조라서, 압축을 풀면 그대로
`nabla run structure.json "질문"` 으로 실행할 수 있다(참조 자산이 로컬 registry 에
있다는 전제 — 없으면 import 를 거쳐라).

## 2. manifest.json

```json
{
  "kind": "architecture",
  "format_version": 1,
  "nabla_version": "0.1.0",
  "schema": "https://orchestra.local/structure.schema.json",
  "exported_at": "2026-07-12T10:00:00+00:00",
  "source_id": "research-brief",
  "includes": {
    "registry": {"skills": ["critic.md"], "souls": [], "rubrics": []},
    "models": ["claude-code", "gemini-api"],
    "brain": false
  }
}
```

- `format_version` — 리더는 자기 버전 **이하만** 읽는다(상위 버전 거부). 라이터는 조건부:
  하위 조직(`structures/` 멤버) 미포함 = **1**(구버전 호환), 포함 = **2** — fv1 리더가
  하위 조직을 '알 수 없는 멤버'로 버려 반쪽 import 되는 사고를 게이트로 차단.
  **3 · 4 는 옛 패턴 블록의 판이다.** 4 는 `kind=method`(기법 블록, D66)가 든 번들에, 3 은 개명 전 `kind=component`(D59)가 든 번들에
  썼다. 패턴 블록은 D168 로 없어져 라이터는 새 Repository 참조가 없으면 1 · 2, 있으면 5를 쓰고, 그런 블록이 든 팀은 내보내지 않는다. 리더는 5까지 받되, 패턴 블록이
  든 번들은 미리보기에서도 어떤 쓰기보다 먼저 거절한다 — "판을 모른다" 대신 어느 팀의 어느 노드가 패턴 블록인지 말한다. 그 번들을
  옮기려면 원래 인스턴스에서 그 노드를 에이전트 노드로 바꿔 저장한 뒤 다시 내보낸다.
- `includes.nested_structures` — 동봉된 하위 조직 id 목록. `includes.brain` 은 항상 false 다
  (옛 리더 호환용 키. 두뇌 동봉·`brain_project` 는 D108 로 사라졌다).
- `models_required.json` — 각 항목은 registry/models.json 의 raw 정의 그대로.
  비밀은 없다: API 키는 **환경변수 이름**(`api_key_env`)으로만 참조된다.
  가용성 계산 필드(`available`/`availability_reason`)는 포함하지 않는다.

## 3. Structure JSON 의미론 (제3자 실행기 구현 계약)

구조는 4층: `meta`(신원) / `graph`(토폴로지) / 노드 스펙(inline) / `policy`(실행 정책).
전체 필드는 JSON Schema 가 권위. 실행 의미론 요약:

- **node (kind=agent, 기본)** — 한 번의 에이전트 세션 호출 단위. `agent_ref` 가 로스터
  에이전트 id 를 가리키거나(`registry/roster/`, 대상 인스턴스에 같은 id 의 에이전트가 먼저 있어야
  한다 - §4 의 1-2) `model.id|tier` 로 모델을 직접 참조한다. `role_prompt` 가 배역 본문,
  `role {title, scope}` 가 그 제목·범위, `skills/soul/rubric` 은 md 파일을 프롬프트에 주입,
  `output_contract` 가 `structured_json` 이면 출력을 JSON 파싱. D108 이 더한 선택 필드:
  `transport`(headless|pty) · `session_scope`(node|run) · `workspace.mode`(shared|worktree) ·
  `permission`(full|edits|plan, 이 노드만 — plan 실행에서는 무엇을 적었든 plan 이다, D119). 제3자 실행기는 모르는 필드를 무시해도
  의미가 깨지지 않는다.
- **node (kind=human)** — 모델을 부르지 않는 승인 노드(D108). `prompt` 를 사람에게 보이고 답을
  이 노드의 출력으로 삼는다. `model`·`agent_ref` 가 있으면 검증 오류. 출력은 결정이 먼저다(`approved: …`·`rejected: …`, 파싱값
  `{"decision","comment"}`). 거절은 결정이지 실패가 아니다 — 나가는 엣지의 조건이 그 결정을 받아 가면 실행이 계속되고, 받아 가는
  조건이 없으면 실행을 멈춘다(D121).
- **node (kind=org)** — 조직 블록: `org_ref` 가 가리키는 다른 조직 전체를 이 블록 하나로.
  실행 의미론 = **실행 전 인라인 전개**: 하위 노드는 `<블록id>.<내부id>` 로 개명되어
  합쳐지고, 블록으로 들어오는 엣지는 하위 entry(정방향 in-degree 0) 노드들로 복제,
  나가는 엣지는 하위 `final_output` 노드에서 출발, 자기루프는 exit→entry 로 재배선.
  `role_prompt` 는 선택 브리핑(하위 entry 의 role_prompt 앞에 접두). 순환 참조 금지,
  중첩은 전개가 연쇄(`a.b.c`). 조직 블록이 있는 구조에서 노드 id 의 `.`·`#` 은 예약.
- **node (kind=method) — 없어졌다(D168).** 옛 판의 기법 블록은 `method_id` + `params`(참가자 목록 · 정수 다이얼)를
  빌더에 넘겨 하위 그래프를 생성했다. 빌더와 함께 스키마에서도 지웠다 — 그런 노드(와 그 전 이름 `kind=component`)가 든
  구조는 노드마다 검증 오류 `Node '<id>': pattern blocks were removed — replace this node with agent nodes` 를 받고, 그런
  번들은 §2 대로 거절된다. 제3자 실행기는 이 kind 를 구현할 필요가 없다.
- **node 플래그 `orchestrator` (레거시)** — 실행 중 하위 구조를 설계·주입하던 기능(D68)은
  D102·D108 로 걷어냈다. 스키마에 남은 것은 옛 저장본·실행 스냅샷을 읽기 위해서이고, 새 팀은
  이 플래그를 만들지 않는다. 제3자 실행기는 무시하면 된다(`subgraph_of`·`subgraph_exit` 도 같다).
- **edge** — `from` 출력이 `to` 입력으로 흐른다. `transfer.payload: handoff` 와
  `handoff {goal, done_criteria, inputs, expects_reply}` 가 있으면 실행기가 구조화된 인계 블록
  (`[nabla:handoff] from <role> (node <id>)` + Goal · Done when · Inputs · Artifacts)으로 렌더링한다(D108).
  `approval: true` 면 실행기가 `to` 를 부르기 전에 사람의 승인을 받고, 승인은 그때 본 인계에 붙어 루프가 인계를 바꾸면 다시
  묻는다(D109·D120).
  토폴로지 순서상 **역방향 엣지 = 루프**:
  `condition`(예: `output.verdict == 'fail'`)이 참인 동안, 또는 `max_iterations` 까지 반복.
  정방향 엣지의 condition 도 평가한다(D33) — 거짓이거나 판정을 못 읽으면 그 엣지는 비활성이고, 들어오는 정방향 엣지가 전부
  비활성인 노드는 모델 호출 없이 건너뛴다(branch-skip). 조건 없는 엣지는 늘 활성이다.
- **spawn 엣지** — source 출력의 `from_field`(리스트) 원소당 대상 템플릿 노드
  (`is_template: true`)를 최대 `max_instances` 개 인스턴스화(fan-out).
- **parallel_groups** — 명시된 노드들을 `rounds` 회 동시 실행(라운드 간 상호 출력 공유,
  `cross_visibility` 로 익명화 제어).
- **aggregate** — 에이전트 노드의 집계 선언(`criteria` 필수, `mode` · `pass_score` · `min_candidates` · `candidates`).
  판정 모델이 후보를 기준별로 매기고 코드가 중복 제거 · 순위 · 통과를 계산해 구조화 요약 하나를 낸다.
- **transfer.visibility** — `reasoning: false` 면 사고 과정 키 제거,
  `source_identity: false` 면 출처 노드 익명화.
- **final_output** — 이 노드의 출력이 사용자에게 주는 답.
- **policy** — `max_total_calls`(총 호출 안전 상한), `max_parallel`(동시성; workspace
  모드에선 1로 강제), `on_node_failure`, `retry_per_node`, `workspace`(git 작업 폴더
  요구 수준 — 경로 자체는 실행 요청이 제공).

## 4. import 규칙 (Nabla 구현 기준 — 다른 구현도 따르기를 권장)

1. **zip 안전**: `extractall` 금지. 멤버별 arcname 화이트리스트 검사(경로 탈출 거부),
   멤버 수·해제 크기 상한(zip bomb 거부). macOS 정크(`__MACOSX/`, `._*`, `.DS_Store`)는
   조용히 스킵, 그 외 알 수 없는 멤버는 경고 후 무시.
1-1. **보이지 않는 글자**(D866): 구조 · 하위 조직 · 자산 · 모델 선언 · Repository 의존의 모든 글에서 사람에게는 안 보이고 모델만 읽는
   글자(제어 글자, 방향 바꾸기, 너비 없는 글자, 꼬리표 글자, 겹친 변이 선택자)를 걷고 읽는다. 그림 글자를 잇는 U+200D 와 낱말 안의 U+200C 는 양옆이
   ASCII 밖의 글자일 때 하나만 남긴다. 걷은 수가 `hidden_removed` 이고 `dry_run` 도 같은 값을 낸다. 같은 하위 조직인지는 걷은 뒤의 내용으로 견준다.
1-2. **없는 에이전트**(D866): 새로 쓸 구조가 가리키는 `agent_ref` 나 `pool` 의 에이전트가 대상 인스턴스에 없으면 `dry_run` 은 그 id 를 `missing_agents` 로
   답하고 거기서 멈춘다(위험과 충돌은 재지 않는다). 가져오기는 그 id 를 들어 거절한다. 번들은 id 만 옮기기 때문이다(§5). 그 가운데 우리가 아는 CLI 는
   `known_agents` 가 이름(`name`)과, 다른 CLI 로 이어졌으면 그 이름(`now`)을 준다. Cursor 처럼 이제 새로 들일 수 없는 것은 만든 사람이 옮겨야 한다(D862).
2. **자산 = write-if-absent**: 로컬에 같은 이름이 없을 때만 기록. 있고 내용이 다르면
   **로컬 유지 + 경고**(가져온 번들이 로컬 레지스트리를 절대 덮어쓰지 않음).
3. **모델 = append-if-absent**: 카탈로그에 없는 id 만 추가, 기존 항목 불변.
   **실행 선언은 확인 없이 켜지지 않는다**(2026-09-25 2차 감사 V2-S-5). `dry_run` 이 위험 선언을 돌려준다 — `risks.models[]`
   (`{id, interface, adapter?, command?, cli?, api?, auth_probe?, models_command?}` — 모양은 `storage.model_declaration` 한 벌이고 로스터
   가져오기 `POST /api/registry/roster/import` 의 `risks.models` 도 같은 모양이다, D117 잔여)와 `risks.nodes[]`(`{structure, node, dials}`),
   `needs_review`. `confirm=true` 없이 가져오면 새 모델은 `available: false`·`unavailable_reason` 을 달고 `auth_probe`·
   `models_command` 없이 들어온다(목록 조회·실행 전 검사·폴백 후보에서 빠진다). 켜려면 사용자가 명령을 검토하고 모델 저장
   (`POST /api/registry/models`)으로 다시 저장한다 — 화면은 가져오기 전 위험 검토 창(Trust / 꺼진 채(기본) / 중단)과 가져온 뒤 결과 창·그 모델을 쓰는 노드의 인스펙터(**Review and enable**)에서 이것을 한다. 예전엔 가져온 뒤 모델 목록을 한 번 읽기만 해도 번들이 적은 `auth_probe.command`
   가 실행됐다. 응답에는 `risks`·`confirmed`·`disabled_models`·`neutralized_nodes` 가 붙는다.
3-1. **노드의 넓히는 다이얼**(`permission: full`·`harness_mode: inherit`·`transport: pty`·`raw: true`)은 확인 없이 가져오면 뺀다 —
   빈자리는 대상 인스턴스의 기본(run 권한·로스터의 하네스 모드·전송로)이 채우므로 권한이 넓어지는 값은 없다. 노드 `mcp` 는 빼지
   않는다(D117 잔여에서 정했다 — 빼면 빈자리를 로스터 편의 `harness.mcp` 가 채워 오히려 넓어질 수 있다). 번들은 MCP 서버 정의를
   싣지 않으므로 노드 `mcp` 는 대상 인스턴스에 등록된 서버 이름 중에서만 풀리고 없는 이름은 건너뛴다.
4. **id 충돌**: 기본 `fork`(새 id `<id>-import-<4hex>` + `parent_id` + draft) —
   비파괴가 기본값. `overwrite` 는 명시 요청 시만.
5. **재검증**: 구조는 저장 전 항상 스키마+의미 검증을 다시 통과해야 한다.
6. **brain/** 멤버는 D108 이후 읽지 않는다 — 경고 후 무시.

## 5. 무엇이 보장되고 무엇이 아닌가

- ✅ Nabla ↔ Nabla 무손실 이동(구조 + 참조 자산 + 모델 요구). `agent_ref` 는 id 만 이동한다 — 에이전트 manifest 자체는 대상 인스턴스에서 등록한다.
  그 등록(Agents › Add agent 의 스캔 들이기)도 §4-3 과 같은 검토를 지난다 — 하네스 카탈로그의 실측 argv 로 새로 생기는 실행 선언은
  확인 없이 꺼진 채 들어온다(D117 잔여).
- ✅ 제3자가 §3 의미론 + JSON Schema 로 자체 실행기를 구현할 수 있는 완전 서술.
- ❌ 번들 자체가 다른 프레임워크에서 "그냥 실행"되는 것(트랜스파일러는 별도 과제).
- ❌ 모델 자격증명 이동 — 대상 인스턴스가 각자 키/CLI 인증을 갖춰야 한다.
- ❌ 실행 기록(`runs/`)·산출물·에이전트 실행 manifest — 실행 명령·인증·개인 하네스는 옮기지 않는다. 판 5의 Repository 기본값만 아래 규격으로 옮긴다.


## 8. Repository 의존성 (판 5)

팀 뿌리·노드·중첩 팀·참조 Agent 또는 pool 기본값에 단일 Eval이나 혼합 Bundle 참조가 있으면 판 5로 쓴다. 새 참조가 없으면 기존 판 1/2를 유지한다. 판 1/2는 agent_ref의 id만 옮기며 에이전트 하네스의 자산·모델을 새로 동봉하지 않는다. 판 5도 실행 manifest는 옮기지 않으며 Repository 기본값과 그 공개 자산만 싣는다. `includes.repository`는 동봉한 evals·bundles·agents의 id 목록이다. `.nabla-bundle.zip`의 독립 manifest는 이 팀 envelope와 다르며 서로의 리더가 쓰기 전에 거절한다.

`repository_assets.json`은 닫힌 객체 `{schema_version: 1, evals: {id: definition}, bundles: {name: {manifest, members}}, agents: {id: defaults}}`다. Agent 기본값은 `{id, harness: {skills: [], evals: [], repository_bundles: []}}`만 허용한다. 팀 폐포가 실제 쓰는 agent_ref/pool 전량의 기본값과 그 공개 자산을 함께 싣는다. 실행 명령·모델·soul·설명·provenance·인증 경로·Probe 기록 등 다른 로스터 칸은 포장하지 않는다. Bundle 멤버는 그 패키지의 독립 사본이며 전역 Eval과 같은 내용이어도 별개다. 설치 바인딩·설정·자격증명·고정 실행 스냅샷도 포장하지 않는다. 내부/unknown 전역 정의나 한 멤버라도 내부/unknown인 패키지는 전체 export를 거절한다. 내부 멤버를 빼고 깨진 참조를 출하하지 않는다.

미리보기는 파일·모델·MCP·설치 기록을 쓰지 않으며 기준 판 `base_versions`와 MCP 원문 위험 목록을 돌려준다. 키는 `team:<id>`·`agent:<id>`의 서버 문서 SHA-256과 `eval:<id>`·`bundle:<name>`의 정수 판이다. 신규 팀 문서 해시는 JSON null의 SHA-256, 신규 정의 판은 0이다. 참조 Agent는 대상 기기에 같은 ID로 먼저 등록돼 있어야 한다. 표시 이름으로 매칭하거나 누락 ID를 대체하지 않는다. 기기별 설명이나 Probe 차이는 충돌이 아니다. Repository 기본값이 다르면 현재·들어오는 목록을 보이지만 로컬 세 배열을 유지하는 것이 기본이다(D183). 선택적 교체는 `replace_agent_defaults=true`와 `confirm=true`가 함께 있어야 세 배열만 패치하며 로컬 실행 설정·계정·인증·다른 하네스 칸·Probe를 보존한다. 출하 Agent의 기본값 교체는 거절하되 로컬 유지로 가져올 수 있다. 실제 가져오기는 전체 로컬 문서의 기준 해시도 다시 대조하므로 미리보기 뒤 Probe나 편집이 생기면 재확인이 필요하다. 동일 id의 다른 전역 Eval은 자동 덮기나 자동 fork 없이 거절하므로 원래 인스턴스에서 id를 바꾸어 내보내야 한다. Bundle은 기존 독립 패키지의 SemVer 불변식과 명시적 업데이트 기준 판을 따른다.

MCP가 있으면 전체 선언을 확인해야 가져오며, 확인 없이 MCP만 떼어 참조를 반쪽으로 저장하지 않는다. 순수 Skill/Eval 패키지는 별도 도구 신뢰 문이 없다. Repository 기본값 변경 확인도 도구 신뢰와 구분해 표시한다. 기존 승인 정책 Off의 로컬 토큰 허용을 유지한다. 기존 설치의 설정과 On/Off는 단독 패키지·팀 의존성 가져오기와 업데이트에서도 보존하며 다시 켜기는 사용자가 명시적으로 선택한다. Agent 실행체의 등록·신뢰·실행 모드는 대상 기기에서 별도로 관리한다. 원자 쓰기는 전역 Repository 잠금 다음 개별 저장 잠금 순서다. 가져오기 도중 실패하면 이 작업이 건드린 Registry·모델·팀·정의·설치 바인딩만 복원한다. 단조 판의 결번과 배포 내용 예약은 되돌리지 않는다. 실행 기록은 고치지 않는다.

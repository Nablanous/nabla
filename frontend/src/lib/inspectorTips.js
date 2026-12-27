// 인스펙터 ⓘ 의 문안 - 한 표, 한 줄씩(ui-overhaul §8.6 · ux07 의 「장치」). 칸은 `Field({ info: 'node.run_mode' })` 처럼 키만 들고 글은 여기서 찾는다.
// 화면에 늘 걸어 두던 설명 문단이 이 표로 모였다 - 모를 만한 개념만 ⓘ 이고, 상태를 말하는 글(미측정 에이전트 · 강도를 받지 않음 · 경고)은
// 숨기지 않으므로 여기 없다. 라벨 · 자리표시가 이미 하는 말이나 다른 ⓘ 와 겹치는 말도 두지 않는다(D750 에서 그런 열 줄을 걷었다).
//
// 규칙(tests/governance/test_inspector_tips.py 가 잰다): 문안은 영어 한 줄 · 140자 이하 · 쉬운 낱말이고, 경로 · 환경 변수 이름 · 결정 번호 ·
// 구현 낱말이 없다. 키는 `<범위>.<칸>` 이고 인스펙터 소스가 쓰는 키와 이 표의 키가 정확히 같아야 한다(안 쓰는 문안도, 문안 없는 키도 빨강).
// 순수 모듈이다(React 없음) - node 로 불러 시험한다.
export const TIPS = Object.freeze({
  // ── 노드: 지시 · 역할 ──
  'role.file': "Adds a saved instruction file to this node's call. It applies to this node only.",
  'role.preset': 'Fills in the title, instructions and output format in one step. You can still edit them afterwards.',
  'node.talk': "Sends one new call with this node's role and instructions so you can try it before a run. It uses one model call.",
  'node.function_kind': 'Code, not a model, so it spends no model call. It reads every incoming output in full.',

  // ── 노드: 출력 ──
  'node.output_format': 'Prose is free text. JSON gives the answer named fields that later steps and conditions can read.',
  'node.output_fields': 'Name each field the node must return and describe it. A description like pass|fail limits the allowed values.',
  'node.display_field': "The field shown as this node's answer. Automatic uses a field named answer if there is one, else every field.",

  // ── 노드: 실행 ──
  'node.memory': "Remember across calls keeps earlier turns in this node's conversation. Start fresh sends only the new input.",
  'node.run_mode': 'Terminal runs the agent in a live session and reads its answer there. Background makes one call and keeps the exact text.',
  'node.session': 'Per node gives each node its own conversation across loop rounds. Shared lets all nodes continue one conversation.',
  'node.folder': 'Gives this node its own copy of the working folder so parallel nodes do not overwrite each other. Needs a Git folder.',
  'node.permission': "Empty follows the run's setting. Full runs commands; Edits changes files only and blocks commands on Windows. Plan is read-only.",
  'node.network': 'Lets this node search the web and read pages. Separate from Permission; a Research run blocks it unless allowed here.',
  'node.template': 'Marks this node as the pattern copied once for each item when work is split across workers.',

  // ── 노드: 모델 ──
  'node.effort': 'How much thinking the model does before it answers. More effort is slower and can cost more.',
  'node.subagents': "Whether the agent's own program may start helper agents. Separate from the nodes in your team.",

  // ── 노드: 오케스트레이션 ──
  'node.dispatch': 'After each worker returns, this node picks who runs next. Each return edge sets how many rounds it may repeat.',
  'node.pool': "Agents the leader may pick from for each part of the split work. Empty means every worker uses this node's agent.",

  // ── 노드: API 에이전트 ──
  'node.api_memory': 'Default remembers recent turns. The window sets how many turns are attached, from 1 to 50.',
  'node.tools': 'Tool servers this node may call. Bundles can bring their own; you can also add a server here.',

  // ── 연결 ──
  'edge.payload': 'Full output sends raw text. JSON fields only and handoffs use parsed objects or lists, falling back to raw text if unavailable.',
  'edge.reasoning': 'Turn off to omit reasoning, thinking and rationale fields at every level of parsed JSON. Raw text stays unchanged.',
  'edge.sender': 'Turn off to hide the sender label. Names in the output or file paths may still identify the sender.',
  'edge.handoff': 'A short brief for the receiving node: what it must achieve and how it knows it is done.',
  'edge.approval': 'Pauses the run before the next node starts. Approve to continue with your note, or reject to loop back or stop.',
  'edge.branch_condition': 'The branch runs only when this holds. Leave the value empty to always run it. For text, ask the node to end with the marker alone.',
  'edge.loop_condition': 'Repeats while this holds. Leave the value empty to repeat a fixed number of times. For text, ask the node to end with the marker alone.',
  'edge.escalation': 'Pauses after repeated failed checks and asks in Inbox to resume, change direction, or stop.',
  'edge.task_field': "The list in the sender's JSON output. Each item becomes the task of one worker.",

  // ── 팀 설정 ──
  'team.orchestration': 'Workflow runs the graph you drew. In Dynamic a conductor picks agents each round. Swarm splits the work and gives every agent a share.',
  'team.working_folder': 'Where the team works. None uses a fresh temporary folder each run, Optional lets you pick a Git folder, Required insists on one.',
  'team.parallel_groups': "Nodes in a group run at the same time. With more rounds, each node also sees the others' previous answers.",

  // ── Run 창 ──
  'run.permission': 'Nodes with their own permission keep it. A Plan or Research run keeps every node read-only.',
  'run.own_settings': 'These agents also have your apps and hooks. To let one run commands, set its Permission to Full in Studio, or use Chat.',
  'run.temp_folder': 'To work in a Git repository instead, set Working folder under Team settings.',
})

/** 키의 문안 - 표에 없는 키는 빈 글이다(화면은 ⓘ 를 그리지 않는다. 빠진 키는 시험이 잡는다). */
export const tip = (key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(TIPS, key) ? TIPS[key] : '')

---
name: build_team
description: Build a Nabla Agent Team with the person, card by card, in the chat.
when_to_use: The person wants several agents to work on one goal together.
tools: nabla_tools_read, nabla_agents_list, nabla_teams_list, nabla_build_ask, nabla_build_agent, nabla_change_agents, nabla_build_team, nabla_build_workflow, nabla_build_evals, nabla_build_summary
---
# Skill: Build a team

## 수행할 업무

한 목표를 나눠 맡는 에이전트들과 그들을 이끄는 리드를 팀으로 묶는다. 도구는 카드를 띄울 뿐이고, 저장은 사람이 카드를 누를 때 일어난다.

- 카드는 한 번에 하나다. 띄우면 턴을 끝내고 답을 기다린다. 카드를 띄우기 전에는 턴을 끝내지 않는다. 접힌 도구는 `ToolSearch` · `tool_search` · `ALL_TOOLS` 에서 이름으로 찾는다.
- 카드의 글과 답은 사람이 쓰는 언어로 쓴다. 카드와 함께 쓰는 글은 짧은 한 문장까지다.

저장한 에이전트를 고치거나 지울 때는 `nabla_change_agents` 한 장에 20명까지 제안한다. 이름, 설명, 지침, 모델, effort, 스킬만 고칠 수 있고 사람이 눌러야 적용된다.

새 에이전트가 필요하면 먼저 `nabla_build_agent` 로 만든다. 팀 하나는 `nabla_build_team` 으로 제안한다. 팀이 둘 이상이거나 에이전트를 함께 고치거나 지울 때는 `nabla_change_agents` 한 장의 `teams` 에 새 팀을 여덟까지 담는다. 팀만 만들 때는 `changes: []` 를 보낸다. `teams` 에는 `workflow` 칸이 없으니 워크플로도 함께 만들 팀은 `nabla_build_team` 으로 따로 띄운다.

정해 둔 판정으로 갈라지는 일은 `nabla_build_team` 의 `workflow.steps` 에 둔다. 동적 팀과 워크플로는 따로 승인한다. 이미 팀이 있으면 `nabla_build_workflow` 를 쓴다. `build_workflow` 의 `decision` 과 다음 단계의 `when` 을 따르고, 팀원 설명만으로 갈림을 약속하지 않는다.

## 작업 절차

1. **목표를 안다.** 무엇을 맡기고 마지막에 무엇을 받는지 모르면 `nabla_build_ask` 로 한 가지만 묻는다. 이미 들었으면 묻지 않는다.
    - 개발 일에는 Nabla 가 준비해 둔 팀이 있다: Development, Bug Fix, Frontend, Code Review, Research, Planning, Release, Maintenance. 목표가 그중 하나와 같으면 새로 만들지 말고 Agent Hub 의 Agent Teams 에서 그 팀을 더하라고 한 번 권한다. 사람이 제 팀을 원하면 그대로 이어 간다.
2. **멤버를 고르게 한다.** 사람이 자리마다 누가 무엇을 할지 말했으면 고르라고 다시 묻지 않는다. 멤버도 자리도 말하지 않았으면 `nabla_build_ask` 에 `agentPicker: true`, `multiple: true` 를 넣어 에이전트를 고르는 카드를 띄운다. `choices` 에는 새 특화 에이전트도 만들고 싶을 때 고를 선택지 하나를 둔다. 사람이 고른 멤버와 리드를 그대로 따른다(상한 여덟). 맡길 수 있는 에이전트만 고른다.
3. **모자란 에이전트를 먼저 만든다.** `nabla_agents_list` 로 있는 에이전트를 보고, 없으면 `build_agent` 를 읽고 그 차례대로 한다. 조사는 팀 전체에 한 번만 묻고, 모두 `nabla_build_agent` 카드 하나에 담는다. 평가는 여기서 묻지 않는다.
4. **역할을 나눈다.** `role` 은 하는 일이 읽히는 이름이고, `task` 는 그 멤버가 무엇을 받아 무엇을 돌려주는지다(1,200자까지). 두 멤버의 일이 겹치지 않게 적는다. 리드는 사람이 정한 멤버다. 없으면 일을 나누고 답을 모으기에 알맞은 멤버로 둔다. Chat 에서 팀을 이끄는 것은 Claude Code, Codex, Antigravity 위의 에이전트다. 이 대화의 내가 이끌면 내 id 는 `claude`, `codex`, `antigravity` 가운데 하나다.
5. **카드를 띄운다.** `nabla_build_team` 의 `goal` 은 팀이 내놓는 결과를 한 문장으로 쓴다. 늘 같은 차례로 하는 일이 있으면 `build_workflow` 를 읽고 `workflow` 에 그 차례를 함께 싣는다. 팀이 이미 `nabla_teams_list` 에 있으면 `nabla_build_workflow` 로 워크플로만 띄운다.
6. **답을 따른다.** `Cancelled` 이면 저장하지 말고 멈춘다. 까닭 없이 ✕ 만 붙은 것은 사람이 뺀 것이니 다시 띄우지 않는다. ✕ 로 온 까닭은 고쳐서 카드를 다시 띄운다.
7. **맺는다.** ✓ 를 받으면 준비됐다고 한 문장으로 맺는다. 카드의 `Try it` 이 새 대화를 팀과 열고, 팀은 채팅의 에이전트 선택기에도 있다. 부탁받지 않은 카드는 더 띄우지 않는다. 잘하는지 재 보자고 하면 `nabla_build_evals` 로 평가를 권하고 워크플로가 있으면 워크플로에, 없으면 리드에 붙인다. 만든 것을 다시 보자고 하면 `nabla_build_summary` 를 띄운다.

## 검증 기준

- 두 멤버가 같은 일을 맡지 않는다.
- 사람이 승인하기 전에 만들었다고 말하지 않았다.

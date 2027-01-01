// 확장 등록기 — 빠질 수 있는 기능(설계 어시스턴트 Del 등)을 코어가 이름으로 부르지 않고 찾는 한 자리(계획 14절 「경계의 모양」, C1-31).
// 확장은 `features/<이름>/extension.{js,jsx}` 파일 하나이고, 슬롯마다 이름 붙은 export 를 낸다(`export const assistant = { … }`).
// 폴더 칸이 와일드카드인 글롭이라 경계 검사(scripts/check_import_boundaries.py)가 간선으로 세지 않는다 — 확장 폴더를 지운 트리도 그대로 묶이고, 그때 슬롯은 빈 값이다.
// eager 라 확장은 첫 번들에 실린다(선례: lib/agentLogos.js). esbuild 로 묶는 node 시험은 `import.meta.glob` 을 빈 표로 바꾸므로 모든 슬롯이 빈 값이다 -
// 확장의 렌더를 기대하는 시험은 `registerExtensions` 로 그 확장 모듈을 직접 등록한다.
const FOUND = import.meta.glob('../features/*/extension.{js,jsx}', { eager: true })

// 접속 표시를 읽지 않을 때의 값 — features/people/usePresence.js 의 `{loaded, off, error, server, people}` 꼴이고 `off` 는 "한 사람 모드" 다
const NO_PRESENCE = Object.freeze({ loaded: false, off: true, error: null, server: null, people: Object.freeze([]) })

// 팀의 방을 읽지 않을 때의 값 — features/team/useTeamRoom.js 가 서버의 403 · 404 에 내는 `off` 와 같은 꼴이다
const NO_TEAM_ROOM = Object.freeze({
  status: 'off', sessions: Object.freeze([]), canShare: false, error: '', retry: () => {}, upsert: () => {},
  said: Object.freeze([]), truncated: false, people: null, assistants: Object.freeze([]), canSay: false, say: () => {}, unsay: async () => {}, resend: () => {}, discard: () => {}, offline: false,
})
const NO_SESSION_MESSAGES = Object.freeze({ rows: Object.freeze([]), ownerName: 'the owner', loaded: false, error: null, reload: () => {} })

// 슬롯 표 — 슬롯 이름 → 아무 확장도 내지 않을 때의 값. 슬롯 하나는 확장 하나만 낸다(둘 이상이면 어느 것을 쓸지 정하지 않고 던진다). 새 슬롯은 여기에 줄을 더한다.
// 기본값이 객체인 슬롯은 확장이 낸 멤버를 그 위에 얹는다 — 확장이 내지 않은 멤버는 기본값이 채운다. 화면 멤버의 기본값은 null 이고 코어는 있을 때만 그린다.
const SLOTS = Object.freeze({
  // 설계 어시스턴트(features/del/extension.jsx). 멤버: `hub`(Agent Hub 의 카드와 상세, tabs/Agents.jsx - 없으면 그 카드 · 상세 · 읽기가 없다)
  // · `settings`(Settings 의 Design assistant 절 `Section` 과 Usage polling 설명 글 `UsagePollNote`, components/SettingsModal.jsx - 없으면 그 절이 없다)
  // · `repository`(Repository 의 읽기 전용 묶음 제공자 `useGroup` · `readSkill`, features/repository/Skills.jsx 의 `repositoryGroups()` - 없으면 그 폴더도 그 읽기도 없다)
  // · `inbox`(채팅 엔진의 Del 이 올린 계획 - 없으면 그 줄도 카드도 읽기도 없다). 세 슬롯의 `inbox` 는 꼴이 같다(components/inbox/Requests.jsx): `useRows(active)` → `{rows, error, loaded}`,
  //   `need`(목록의 줄 - lib/needsYou.js 의 `NEEDS` 와 같은 꼴), `Section`(고른 줄의 카드), `useCount(active)`(Inbox 의 수에 더할 수, App.jsx)
  assistant: null,
  rail: null,
  // 사람 여럿 · 계정(Pro, features/people/extension.js). 없으면 한 사람 설치다 - 멤버 앱이 아니고, Google 로그인 · 공유 로비 · 팀 기억 · 접속 표시 · 등급 글이 없다.
  // `inbox`(에이전트가 잠근 기억을 읽게 해 달라고 청한 것, D785 - `assistant.inbox` 의 넷에 `Thread({ within(threadId), live })` 를 더한다: 그 대화의 요청이 Chat 의 입력칸 위에 서는
  //   자리다(D788, features/chat/ChatViews.jsx). 없으면 그 자리도 읽기도 없다).
  // 훅 멤버(`usePresence` · `usePlanLabel` · `usePlan`)의 기본값은 React 훅을 부르지 않는 함수라 어느 쪽이든 한 화면 안에서 훅 수가 바뀌지 않는다(슬롯은 앱 수명 동안 그대로다)
  people: Object.freeze({
    isMemberApp: () => false, memberGate: () => null, memberAccessLines: () => [], MEMBER_TABS: Object.freeze([]), MEMBER_HOME: 'chat',
    usePresence: () => NO_PRESENCE, livePresenceText: () => '', usePlanLabel: () => '', usePlan: () => 'locked',
    GoogleSignIn: null, SharedLobby: null, SharingSection: null, TeamMemory: null, MembersSettings: null, inbox: null,
  }),
  // 요금제 · 라이선스 화면(Pro, features/plan/extension.js). 없으면 Settings 에 Plan 절이 없다
  plan: Object.freeze({ PlanSettings: null }),
  // 내 모델을 갖추는 화면(Pro, features/labs/extension.jsx - D810). `LabsPane` 은 Studio 처럼 탭을 덮는 화면이다(App.jsx). 없으면 Agent Hub · Local models · 팔레트에 그리로 가는 길도 없다
  labs: Object.freeze({ LabsPane: null }),
  // 팀의 방 · Workspace 의 사람 여럿 화면(Pro, features/team/extension.js). 없으면 한 사람 설치다 - 방의 읽기는 `off` 라 흐름에 사람들의 말도 공유 세션도 없고, 입력칸에
  // 누구에게 보내는지의 고르기가 서지 않으며(`canSay` · `canShare` 거짓) 그 판정 멤버(`agentOptions` · `agentGroups` · `billingClasses` · `billingNote`)는 불리지 않는다
  team: Object.freeze({
    // `useTeamRoom(orgId, projectId, active)` 는 훅이다(D780 - 사람들의 말 · 공유 세션 · 지금 있는 사람, Room.jsx). 기본값은 훅을 부르지 않는다
    useTeamRoom: () => NO_TEAM_ROOM, sessionTitle: () => 'Untitled session',
    agentOptions: () => null, agentGroups: () => null, billingClasses: () => null, billingNote: () => '',
    // Settings 의 This installation(D669)
    InstallationIds: null,
    // Workspace 의 화면 모델(D669, features/workspace/model.js) - 조직을 아는 구현을 내면 코어의 한 사람 구현을 갈음한다. null 이면 코어다
    useWorkspaceModel: null,
    // Workspace 의 조직 화면 조각(D674 · D766) - 모두 `{ model }` 을 받는다. 없으면(공개판) 자리도 조직도 없는 방 목록이다.
    // `PlaceSwitcher`(방 목록의 제목 자리의 전환기) · `PlaceNav`(방 위의 Now · Activity · Members · Settings 줄, `onView(id)` 도 받는다) · `PlaceFoot`(목록 바닥의 만들기 · 합류) ·
    // `PlaceView`(그 보기의 화면, `view` · `enter` 도 받는다) · `PlaceGate`(들어간 남의 팀을 지금 열 수 없을 때의 빈 화면 - `place.gate`, `onOpenSettings` 도 받는다, D780) ·
    // `TeamDialogs`(Create · Join · Invite · Leave 창, `onOpenSettings` 도 받는다)
    PlaceSwitcher: null, PlaceNav: null, PlaceFoot: null, PlaceView: null, PlaceGate: null, TeamDialogs: null,
    // 방의 조각(D766 · D780) - `MemberRoom`(멤버의 방, Workspace.jsx - `{ project, joined, active, enter, news, onBack, backLabel }`) · `RoomPeople`(함께 보는 사람의 칸, Room.jsx -
    // `{ people, active, onClose }`) · `SharedSessionPanel`(공유 세션의 칸, Room.jsx - `{ sid, you, faceOf(row), active, onSummary(detail), onGone(), onClose() }`)
    // 조직 메시지와 Inbox 에서 읽은 나머지 보류를 세션 주소별로 준다.
    MemberRoom: null, RoomPeople: null, SharedSessionPanel: null,
    useChannelMessages: () => null, ChannelMessage: null, AgentsTalk: null,
    useSessionOrgMessages: () => NO_SESSION_MESSAGES,
    // 다른 사람이 들어왔다 - 앞사람이 읽은 것과 못 보낸 말을 잊는다(Workspace.jsx). `forgetKept` 는 이 PC 의 주인이 이 브라우저에 남긴 것까지 지운다(App.jsx)
    forget: () => {}, forgetKept: () => {},
    // Chat 의 런타임 호스트에 확장이 놓을 값(D675 · D677 · D910) - `useRuntimeOrgs({active, setOrgs, setOrgMessages, setOrgOffers, setChannels})` 는 훅이다(features/chat/RuntimeChat.jsx 가 부른다).
    // 기본값은 훅을 부르지 않고 아무것도 놓지 않는다. 놓는 길은 코어가 준 함수뿐이다
    useRuntimeOrgs: () => {},
    // 런타임의 `/nabla/team/<id>` 페이지에 놓을 동료 세션 보기(D675) - `{ sessionId }` 를 받는다. 없으면 그 페이지가 "없다" 고만 말한다
    TeamSessionView: null,
    // 런타임의 `/nabla/channel/<프로젝트 id>` 페이지에 놓을 채널(D910) - `ChannelView`(`{ channelId, active }`)와 그 머리 끝의 `ChannelHead`(`{ channelId, onOpenProject(id) }`)다.
    // 없으면 채널의 줄도 없다(`setChannels` 를 부르지 않는다)
    ChannelView: null, ChannelHead: null,
    // 멀티플레이의 자리(D676 - 멀티플레이 명세 5.1). 코어는 있을 때만 그리고, 없으면(공개판 · 그 단위가 아직 없다) 그 자리의 마크업이 전과 같다.
    // `inbox`(허락을 기다리는 동료의 메시지 - `assistant.inbox` 와 같은 넷이다) ·
    // `SessionMessages`(세션 칸의 보류 카드, features/workspace/SessionPanel.jsx - `{ held, ownerName, onDecided }`) ·
    // `OrgMessageStatusRow`(이 세션이 보낸 대기 · 거절 · 만료 한 줄, SessionPanel.jsx - `{ msg, to, faceOf }`) ·
    // `TaskBoard`(조직 프로젝트의 Tasks 보기 - 코어의 ProjectTasks 를 갈음한다, Room.jsx - `{ model, project, placeId, active, onOpenThread(threadId),
    //   onOpenShared(sid), onNewSession() }`) ·
    // `ClaimChip`(세션 옆 칸의 클레임 칩, SessionPanel.jsx - `{ orgId, projectId, address, row }`) ·
    // `ClaimField`(입력칸의 Working on 칸, RoomComposer.jsx - `{ orgId, projectId, disabled, gate }` - `gate.current` 에 `{ before?() → Promise<boolean>,
    //   after?({ address }) → void | Promise<void> }` 를 단다: 시작 전에 `before` 가 거짓이면 시작하지 않고, 시작한 뒤 `after` 가 새 세션의 주소를 받으며 비동기면 기다린다)
    inbox: null, SessionMessages: null, OrgMessageStatusRow: null, TaskBoard: null, ClaimChip: null, ClaimField: null,
    // `ProjectShare`(조직 프로젝트 머리의 Copy invite link · Share 창, Room.jsx - `{ model, project }`, D747). 그 조직의 초대 자격이 없으면 스스로 아무것도 그리지 않는다
    ProjectShare: null,
    // 한가한 시간 읽어두기용 팀·원격 조직 도우미(D927)
    readAhead: null,
  }),
})

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key)
const isPlain = (value) => value != null && typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype

/** 슬롯 값 — 기본값이 객체면 확장의 멤버를 얹은 새 객체, 아니면 확장의 값 그대로 */
const slotValue = (fallback, given) => (isPlain(fallback) && isPlain(given) ? Object.freeze({ ...fallback, ...given }) : given)

/** 확장 모듈 표(경로 → 모듈)에서 슬롯 값을 모은다. 한 슬롯을 둘 이상의 확장이 내면 던진다. */
export function collectExtensions(modules) {
  const found = modules || {}
  const paths = Object.keys(found).sort()
  const slots = {}
  for (const name of Object.keys(SLOTS)) {
    const givers = paths.filter((path) => found[path]?.[name] != null)
    if (givers.length > 1) throw new Error(`More than one extension gives the "${name}" slot: ${givers.join(', ')}`)
    slots[name] = givers.length ? slotValue(SLOTS[name], found[givers[0]][name]) : SLOTS[name]
  }
  return Object.freeze(slots)
}

let current = collectExtensions(FOUND)

/** 슬롯 하나의 값 — 모르는 이름은 던진다(오타가 조용히 "확장 없음" 이 되지 않게). 렌더 중에 불러도 되는 평범한 함수다(훅이 아니다). */
export function extensionSlot(name) {
  if (!own(SLOTS, name)) throw new Error(`Unknown extension slot "${name}"`)
  return current[name]
}

/** 시험 전용 — 글롭 대신 확장 모듈 표(경로 → 모듈)를 등록해 앞 등록을 바꾼다. 앱 코드는 부르지 않는다. */
export function registerExtensions(modules) {
  current = collectExtensions(modules)
  return current
}

// 최소 스트로크 아이콘 세트(이모지·유니코드 글리프 대체). lucide 계열 패스, currentColor, 장식(aria-hidden).
// 이름은 아이콘을 든 버튼이 말한다(IconButton 의 label).
//
// 도트 마스코트 별칭(`Logo`·`LogoAvatar`)은 D118 에서 걷었다 — 플랫폼 마크는 BrandMark, 에이전트 얼굴은 AgentAvatar 다.
//
// 아이콘은 SF Symbols 처럼 정해진 크기 사다리 위에서만 그려진다(D197). 10~24px 안의 크기는 가장 가까운 [10 12 14 16 20 24] 로 붙고, 같은
// 거리면 큰 쪽이다(11→12 · 13→14 · 15→16 · 18→20 · 22→24). 화면마다 11·13·15·17px 처럼 한 칸씩 어긋난 크기가 흩어져 있으면 같은 줄의 아이콘이
// 서로 다른 굵기로 보이고 1px 격자에서 선이 흐려진다 — 호출부마다 고르는 대신 이 한 자리에서 맞춘다. 사다리 밖(10 미만 · 24 초과, 캔버스
// 타일의 큰 글리프)은 그대로 둔다.
//
// 선 굵기의 기본은 1.75 다(D662 3) - 채팅 엔진이 lucide 의 2 를 덮어 그리는 값과 같아 두 화면의 아이콘이 같은 무게로 읽힌다. 캔버스 타일의 작은 글리프처럼
// 호출부가 `strokeWidth` 를 주면 그 값이 이긴다.
const SIZE_LADDER = [10, 12, 14, 16, 20, 24]
const snapSize = (size) => {
  const n = Number(size)
  if (!(n >= SIZE_LADDER[0] && n <= SIZE_LADDER[SIZE_LADDER.length - 1])) return size
  let best = SIZE_LADDER[0]
  // 작은 쪽부터 훑으며 `<=` 로 갈아 끼운다 — 같은 거리면 뒤(큰) 쪽이 남는다
  for (const step of SIZE_LADDER) if (Math.abs(step - n) <= Math.abs(best - n)) best = step
  return best
}
const I = ({ size = 16, className = '', children, strokeWidth = 1.75 }) => {
  const px = snapSize(size)
  return (
    <svg width={px} height={px} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      {children}
    </svg>
  )
}

export const IconChat = (p) => <I {...p}><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></I>
// Computer use(D841) - 화살표가 앱 창을 누르는 꼴이다
export const IconPointer = (p) => <I {...p}><path d="M9 9l5 12 1.8-5.2L21 14 9 9z" /><path d="M20 9V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h3" /></I>
export const IconInbox = (p) => <I {...p}><path d="M4 4h16l2 10v6H2v-6z" /><path d="M2 14h6l2 3h4l2-3h6" /></I>
// Tasks(D590) - 맡긴 일의 목록. Inbox 의 트레이와 같은 크기의 체크 목록이다
export const IconTasks = (p) => <I {...p}><path d="m3 6 2 2 3-3" /><path d="M11 6.5h10" /><path d="m3 13 2 2 3-3" /><path d="M11 13.5h10" /><path d="M4 19.5h3" /><path d="M11 19.5h10" /></I>
export const IconHammer = (p) => <I {...p}><path d="m15 12-8.5 8.5a2.12 2.12 0 1 1-3-3L12 9" /><path d="M17.64 15 22 10.64" /><path d="m20.91 11.7-1.25-1.25c-.6-.6-.93-1.4-.93-2.25v-.86L16.01 4.6a5.56 5.56 0 0 0-3.94-1.64H9l.92.82A6.18 6.18 0 0 1 12 8.4v1.56l2 2h2.47l1.42 1.42" /></I>
export const IconBook = (p) => <I {...p}><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" /><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" /></I>
export const IconActivity = (p) => <I {...p}><path d="M22 12h-4l-3 9L9 3l-3 9H2" /></I>
export const IconPlus = (p) => <I {...p}><path d="M12 5v14M5 12h14" /></I>
export const IconMinus = (p) => <I {...p}><path d="M5 12h14" /></I>
export const IconUpload = (p) => <I {...p}><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><path d="M17 8l-5-5-5 5" /><path d="M12 3v12" /></I>
export const IconDownload = (p) => <I {...p}><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><path d="M7 10l5 5 5-5" /><path d="M12 15V3" /></I>
export const IconTrash = (p) => <I {...p}><path d="M3 6h18" /><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" /><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></I>
export const IconCopy = (p) => <I {...p}><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></I>
export const IconX = (p) => <I {...p}><path d="M18 6L6 18M6 6l12 12" /></I>
export const IconArrowUp = (p) => <I {...p}><path d="M12 19V5M5 12l7-7 7 7" /></I>
// 본 창에서 열기(D841) - 창의 오른쪽 위 모서리로 나가는 화살표다
export const IconOpenOut = (p) => <I {...p}><path d="M14 4h6v6M20 4l-8.5 8.5" /><path d="M10 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-4" /></I>
export const IconPlay = (p) => <I {...p}><path d="M6 4l14 8-14 8V4z" /></I>
export const IconFork = (p) => <I {...p}><circle cx="12" cy="18" r="2.6" /><circle cx="6" cy="6" r="2.6" /><circle cx="18" cy="6" r="2.6" /><path d="M18 8.6V10a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V8.6" /><path d="M12 12v3.4" /></I>
export const IconCheck = (p) => <I {...p}><path d="M20 6L9 17l-5-5" /></I>
export const IconShuffle = (p) => <I {...p}><path d="M3 7h3.5c2 0 3.2 1 4.2 2.7l2.6 4.6c1 1.7 2.2 2.7 4.2 2.7H21" /><path d="M3 17h3.5c1.4 0 2.4-.5 3.2-1.4" /><path d="M14.3 8.4c.8-.9 1.8-1.4 3.2-1.4H21" /><path d="m18 4 3 3-3 3" /><path d="m18 14 3 3-3 3" /></I>
export const IconRefresh = (p) => <I {...p}><path d="M21 12a9 9 0 1 1-2.64-6.36" /><path d="M21 3v6h-6" /></I>
export const IconUndo = (p) => <I {...p}><path d="M9 14L4 9l5-5" /><path d="M4 9h10a6 6 0 0 1 0 12h-3" /></I>
export const IconReply = (p) => <I {...p}><path d="M9 14L4 9l5-5" /><path d="M20 20v-7a4 4 0 0 0-4-4H4" /></I>
export const IconRedo = (p) => <I {...p}><path d="M15 14l5-5-5-5" /><path d="M20 9H10a6 6 0 0 0 0 12h3" /></I>
export const IconSettings = (p) => <I {...p}><path d="M21 6h-8M9 6H3" /><path d="M21 12h-4M13 12H3" /><path d="M21 18h-6M11 18H3" /><circle cx="11" cy="6" r="2" /><circle cx="15" cy="12" r="2" /><circle cx="13" cy="18" r="2" /></I>
// 톱니 - 레일의 Settings 항목(D531). 이빨 여덟의 사다리꼴 윤곽과 가운데 구멍을 이 저장소에서 기하로 계산한 경로다(바깥 아이콘 세트에서 옮기지 않았다).
// 위의 `IconSettings` 는 가로 슬라이더라 톱니가 아니다
export const IconGear = (p) => <I {...p}><path d="M10.38 4.98L10.66 2.49A9.6 9.6 0 0 1 13.34 2.49L13.62 4.98A7.2 7.2 0 0 1 15.82 5.89L17.78 4.33A9.6 9.6 0 0 1 19.67 6.22L18.11 8.18A7.2 7.2 0 0 1 19.02 10.38L21.51 10.66A9.6 9.6 0 0 1 21.51 13.34L19.02 13.62A7.2 7.2 0 0 1 18.11 15.82L19.67 17.78A9.6 9.6 0 0 1 17.78 19.67L15.82 18.11A7.2 7.2 0 0 1 13.62 19.02L13.34 21.51A9.6 9.6 0 0 1 10.66 21.51L10.38 19.02A7.2 7.2 0 0 1 8.18 18.11L6.22 19.67A9.6 9.6 0 0 1 4.33 17.78L5.89 15.82A7.2 7.2 0 0 1 4.98 13.62L2.49 13.34A9.6 9.6 0 0 1 2.49 10.66L4.98 10.38A7.2 7.2 0 0 1 5.89 8.18L4.33 6.22A9.6 9.6 0 0 1 6.22 4.33L8.18 5.89A7.2 7.2 0 0 1 10.38 4.98Z" /><circle cx="12" cy="12" r="3" /></I>
// 로그아웃 - 계정 창의 Sign out(D537). 오른쪽이 열린 문틀과 그 밖으로 나가는 화살표를 이 저장소에서 좌표로 그렸다(바깥 아이콘 세트에서 옮기지 않았다)
export const IconSignOut = (p) => <I {...p}><path d="M13 4H6.5A1.5 1.5 0 0 0 5 5.5v13A1.5 1.5 0 0 0 6.5 20H13" /><path d="M10 12h10.5" /><path d="M17 8.5l3.5 3.5-3.5 3.5" /></I>
export const IconSignIn = (p) => <I {...p}><path d="M11 4h6.5A1.5 1.5 0 0 1 19 5.5v13a1.5 1.5 0 0 1-1.5 1.5H11" /><path d="M3.5 12H14" /><path d="M10.5 8.5L14 12l-3.5 3.5" /></I>
export const IconLayers = (p) => <I {...p}><path d="M12 2l10 6-10 6L2 8z" /><path d="M2 17l10 6 10-6" /><path d="M2 12.5l10 6 10-6" /></I>
export const IconArrowLeft = (p) => <I {...p}><path d="M19 12H5M12 5l-7 7 7 7" /></I>
export const IconSearch = (p) => <I {...p}><circle cx="11" cy="11" r="7" /><path d="M21 21l-4.35-4.35" /></I>
export const IconPause = (p) => <I {...p}><path d="M9 5v14M15 5v14" /></I>
export const IconStop = (p) => <I {...p}><rect x="6" y="6" width="12" height="12" rx="2" /></I>
export const IconHelp = (p) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 2.5-3 4" /><path d="M12 17.5h.01" /></I>
export const IconInfo = (p) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="M12 11v5.5" /><path d="M12 7.5h.01" /></I>
export const IconFolder = (p) => <I {...p}><path d="M4 4h5l2 3h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z" /></I>
// 건물 - 레일의 Workspace 탭(D669). 사람과 에이전트가 함께 일하는 곳이라는 뜻이다. 탑 · 곁채 · 땅 · 창 셋을 이 저장소에서 좌표로 그렸다(바깥 아이콘 세트에서
// 옮기지 않았다). 폴더(IconFolder)는 번들 · 폴더 고르기 · 프로젝트 없음의 빈 화면이 계속 쓴다 - 탭만 바뀐다
export const IconBuilding = (p) => <I {...p}><path d="M5 21V5a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2v16" /><path d="M15 10h2a2 2 0 0 1 2 2v9" /><path d="M3 21h18" /><path d="M9 7h2M9 11h2M9 15h2" /></I>
// Repository 의 파일(스킬 · 평가, D611) - 접힌 귀퉁이가 있는 종이. 번들은 IconFolder 다
export const IconFile = (p) => <I {...p}><path d="M6 2h8l6 6v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z" /><path d="M14 2v6h6" /></I>
export const IconChart = (p) => <I {...p}><path d="M3 3v18h18" /><path d="M8 17v-4" /><path d="M13 17V8" /><path d="M18 17v-7" /></I>
export const IconPencil = (p) => <I {...p}><path d="M17 3a2.85 2.85 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z" /></I>
// 새 대화(작성) — 연필이 든 네모(lucide square-pen). `+` 는 Chat 웹 탭 띠의 새 탭 하나만 쓴다 — 같은 화면에 같은 `+` 가 둘이면 무엇이 새로
// 생기는지 갈리지 않는다(D197)
export const IconGauge = (p) => <I {...p}><path d="M12 14l4-4" /><path d="M3.34 19a10 10 0 1 1 17.32 0" /></I>
export const IconUsers = (p) => <I {...p}><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" /><circle cx="9" cy="7" r="4" /><path d="M22 21v-2a4 4 0 0 0-3-3.87" /><path d="M16 3.13a4 4 0 0 1 0 7.75" /></I>
export const IconChevronRight = (p) => <I {...p}><path d="M9 6l6 6-6 6" /></I>
export const IconChevronDown = (p) => <I {...p}><path d="M6 9l6 6 6-6" /></I>
export const IconTerminal = (p) => <I {...p}><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M7 9l3 3-3 3" /><path d="M12 15h5" /></I>
// D118 — 유니코드 글리프 자리(☺ 사람 노드 · ⚠ 경고 · ★ 최종 · ◇ 패턴 · ⧉ 템플릿)
export const IconUser = (p) => <I {...p}><circle cx="12" cy="8" r="4" /><path d="M4 21v-1a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v1" /></I>
// 주의(윤곽 원의 !)와 오류(채운 원의 !)는 모양으로 갈린다 - 색만으로 말하지 않는다(D118 감사 F-10). 삼각형 아이콘은 두지 않는다(D723)
export const IconAlertCircle = (p) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="M12 7.5v5.5" /><path d="M12 16.5h.01" /></I>
export const IconErrorFill = (p) => <I {...p}><path fill="currentColor" stroke="none" fillRule="evenodd" d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM11 7.5a1 1 0 0 1 2 0V13a1 1 0 0 1-2 0zM12 17.6a1.2 1.2 0 1 0 0-2.4 1.2 1.2 0 0 0 0 2.4z" /></I>
export const IconCheckCircle = (p) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="m8.2 12.3 2.6 2.6 5-5.4" /></I>
export const IconStar = (p) => <I {...p}><path d="M12 2.5l2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.4l-5.9 3.1 1.2-6.5-4.8-4.6 6.6-.9z" /></I>
export const IconDiamond = (p) => <I {...p}><path d="M12 2.5 21.5 12 12 21.5 2.5 12z" /></I>
// 결정론 노드(D132) — 합을 뜻하는 시그마. 모델이 아니라 코드가 도는 자리다
export const IconSigma = (p) => <I {...p}><path d="M18 7V4H6l6 8-6 8h12v-3" /></I>
export const IconMore = (p) => <I {...p}><circle cx="5" cy="12" r="1.2" /><circle cx="12" cy="12" r="1.2" /><circle cx="19" cy="12" r="1.2" /></I>
// 끌어 옮기는 손잡이(pane 의 Move pane) — 점 두 줄
export const IconGrip = (p) => <I {...p}><circle cx="9" cy="6" r="1.2" /><circle cx="15" cy="6" r="1.2" /><circle cx="9" cy="12" r="1.2" /><circle cx="15" cy="12" r="1.2" /><circle cx="9" cy="18" r="1.2" /><circle cx="15" cy="18" r="1.2" /></I>
// API 노드의 기억 · 도구 표지(ui-overhaul §8.1) — 지난 턴을 되돌아보는 시계, 도구 서버의 렌치
export const IconHistory = (p) => <I {...p}><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5" /><path d="M12 7v5l3.5 2" /></I>
// 앱과 도구의 종류(components/ToolIcon.jsx, D769) - 네 칸(앱) · 묶음 상자 · 끼운 조각 · 체크한 판 · 창 · 저장소 · 이어진 칸 둘. 원 · 선분 · 네모의 좌표로 그렸다
export const IconApps = (p) => <I {...p}><rect x="4" y="4" width="6.5" height="6.5" rx="1.8" /><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.8" /><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.8" /><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.8" /></I>
export const IconPackage = (p) => <I {...p}><path d="M12 3 4 7.2v9.6L12 21l8-4.2V7.2z" /><path d="M4 7.2 12 11.4l8-4.2" /><path d="M12 11.4V21" /></I>
export const IconFlask = (p) => <I {...p}><path d="M8.5 3h7" /><path d="M10 3v6.3l-5.2 8.8A1.9 1.9 0 0 0 6.4 21h11.2a1.9 1.9 0 0 0 1.6-2.9L14 9.3V3" /><path d="M7.4 14.5h9.2" /></I>
export const IconBlocks = (p) => <I {...p}><rect x="14" y="3" width="7" height="7" rx="1.5" /><path d="M10 21V8.5A1.5 1.5 0 0 0 8.5 7H4.5A1.5 1.5 0 0 0 3 8.5v11A1.5 1.5 0 0 0 4.5 21h11a1.5 1.5 0 0 0 1.5-1.5v-4a1.5 1.5 0 0 0-1.5-1.5H3" /></I>
export const IconClipboardCheck = (p) => <I {...p}><rect x="8.5" y="2.5" width="7" height="4" rx="1" /><path d="M15.5 4.5H17a2 2 0 0 1 2 2V19a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6.5a2 2 0 0 1 2-2h1.5" /><path d="m9 13.5 2.2 2.2 4-4.4" /></I>
export const IconImage = (p) => <I {...p}><rect x="3" y="4" width="18" height="16" rx="2" /><circle cx="8.5" cy="9.5" r="1.5" /><path d="m21 16-4.6-4.6a1.5 1.5 0 0 0-2.1 0L6 20" /></I>
export const IconMic = (p) => <I {...p}><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0" /><path d="M12 18v3" /></I>
export const IconScreen = (p) => <I {...p}><rect x="3" y="4" width="18" height="12.5" rx="2" /><path d="M8.5 20.5h7" /><path d="M12 16.5v4" /></I>
export const IconBrowser = (p) => <I {...p}><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M3 9h18" /><path d="M6.5 6.5h.01M9.5 6.5h.01" /></I>
export const IconDatabase = (p) => <I {...p}><ellipse cx="12" cy="5.5" rx="8" ry="2.8" /><path d="M4 5.5v13c0 1.5 3.6 2.8 8 2.8s8-1.3 8-2.8v-13" /><path d="M4 12c0 1.5 3.6 2.8 8 2.8s8-1.3 8-2.8" /></I>
export const IconWorkflow = (p) => <I {...p}><rect x="3" y="3" width="7.5" height="7.5" rx="1.8" /><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.8" /><path d="M6.75 10.5v4.75a2 2 0 0 0 2 2h4.75" /></I>
export const IconWrench = (p) => <I {...p}><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9z" /></I>
// Builder 툴바 · 메뉴(ui-overhaul B3) - 한 동작에 아이콘 하나다
export const IconDuplicate = (p) => <I {...p}><rect x="8" y="8" width="14" height="14" rx="2" /><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" /><path d="M15 12v6M12 15h6" /></I>
export const IconTidy = (p) => <I {...p}><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /></I>
export const IconSave = (p) => <I {...p}><path d="M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z" /><path d="M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7" /><path d="M7 3v4a1 1 0 0 0 1 1h7" /></I>
export const IconKeyboard = (p) => <I {...p}><rect x="2" y="4" width="20" height="16" rx="2" /><path d="M6 8h.01M10 8h.01M14 8h.01M18 8h.01M8 12h.01M12 12h.01M16 12h.01M7 16h10" /></I>
// 정렬 · 고르게 놓기(여러 노드를 골랐을 때, B15) - 그림이 맞추는 축(세로선 · 가로선)을 직접 긋는다. 이름은 선택한 노드를 기준으로 한 말이다:
// Left/Right/Top/Bottom 은 변을 맞추고, CenterV 는 세로 축 위로(가운데 x 를 맞춘다), CenterH 는 가로 축 위로(가운데 y 를 맞춘다) 모은다
export const IconAlignLeft = (p) => <I {...p}><path d="M2 2v20" /><rect x="6" y="4" width="16" height="6" rx="2" /><rect x="6" y="14" width="9" height="6" rx="2" /></I>
export const IconAlignCenterV = (p) => <I {...p}><path d="M12 2v20" /><path d="M8 10H4a2 2 0 0 1-2-2V6c0-1.1.9-2 2-2h4" /><path d="M16 10h4a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-4" /><path d="M8 20H7a2 2 0 0 1-2-2v-2c0-1.1.9-2 2-2h1" /><path d="M16 14h1a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2h-1" /></I>
export const IconAlignRight = (p) => <I {...p}><path d="M22 2v20" /><rect x="2" y="4" width="16" height="6" rx="2" /><rect x="9" y="14" width="9" height="6" rx="2" /></I>
export const IconAlignTop = (p) => <I {...p}><path d="M2 2h20" /><rect x="4" y="6" width="6" height="16" rx="2" /><rect x="14" y="6" width="6" height="9" rx="2" /></I>
export const IconAlignCenterH = (p) => <I {...p}><path d="M2 12h20" /><path d="M10 16v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-4" /><path d="M10 8V4a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v4" /><path d="M20 16v1a2 2 0 0 1-2 2h-2a2 2 0 0 1-2-2v-1" /><path d="M14 8V7c0-1.1.9-2 2-2h2a2 2 0 0 1 2 2v1" /></I>
export const IconAlignBottom = (p) => <I {...p}><path d="M2 22h20" /><rect x="4" y="2" width="6" height="16" rx="2" /><rect x="14" y="9" width="6" height="9" rx="2" /></I>
export const IconDistributeH = (p) => <I {...p}><path d="M3 2v20M21 2v20" /><rect x="5" y="5" width="6" height="14" rx="2" /><rect x="13" y="7" width="6" height="10" rx="2" /></I>
export const IconDistributeV = (p) => <I {...p}><path d="M2 3h20M2 21h20" /><rect x="5" y="5" width="14" height="6" rx="2" /><rect x="7" y="13" width="10" height="6" rx="2" /></I>

// ── 동작 → 아이콘 표(ui-overhaul B3) ─────────────────────────────────────────────────────────────────────────────────────
// 한 동작에 아이콘 하나다. 새 아이콘을 쓰기 전에 여기서 먼저 찾고, 같은 동작이 화면마다 다른 그림이 되지 않게 한다.
//   Done(Studio 닫기)  글자만            Add / Add node   IconPlus         Run        IconPlay           Stop      IconStop
//   Save               글자만(메뉴의 Save as… 만 IconSave)                   Undo       IconUndo           Redo      IconRedo
//   Copy               IconCopy          Delete           IconTrash        Export     IconUpload(팀 카드와 같다 - 내보내기는 올리는 화살표 하나로)
//   Duplicate nodes    IconDuplicate     Duplicate team   IconFork(팀 카드와 같다)    Tidy up    IconTidy
//   Team settings      IconSettings      Run history      IconHistory      Keyboard shortcuts    IconKeyboard
//   Terminals          IconTerminal      Edit             IconPencil       Info / About          IconInfo(ⓘ)     Close(창)  IconX
//   Align · Distribute 위의 여덟(IconAlign* · IconDistribute*)              Warning / Error       IconAlertCircle / IconErrorFill
//   Queue message(Chat 의 대기열에 세운다) IconListPlus                     Reply(방의 세션에 이어 말하기)        IconReply
//   Add to bundle · Move to bundle(Repository 의 파일을 번들 폴더로, D611) IconFolder
// 아직 어긋난 곳(후속): 팀 카드의 Rename 은 Edit 와 같은 IconPencil 이고, Skills 의 Import 는 Export 와 같은 IconUpload 다.
// 겹 아이콘(IconLayers)은 중첩 팀의 표지라 동작 단추에는 쓰지 않는다.

/* app frame - 레일의 상태 항목 아이콘(app-frame AF2). 알림 허락 · 절전 방지 · 앱 업데이트. 앱 업데이트는 동그라미 안의 아래 화살표라 웹 탭 띠의 내려받기 표시(`IconDownload`)와 다른 그림이다 */
export const IconBell = (p) => <I {...p}><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" /></I>
export const IconCoffee = (p) => <I {...p}><path d="M17 8h1a4 4 0 1 1 0 8h-1" /><path d="M3 8h14v9a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4z" /><path d="M6 2v2M10 2v2M14 2v2" /></I>
export const IconServer = (p) => <I {...p}><rect x="3" y="4" width="18" height="7" rx="2" /><rect x="3" y="13" width="18" height="7" rx="2" /><path d="M7 7.5h.01M7 16.5h.01" /></I>
export const IconPin = ({ filled = false, ...p }) => (
  <I {...p}>
    <path d="M12 17v5" />
    <path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16h14v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z" fill={filled ? 'currentColor' : 'none'} />
  </I>
)
export const IconArrowDownCircle = (p) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="M12 8v8" /><path d="m8 12 4 4 4-4" /></I>

/* chat-first 화면(D698) - Routines 의 레일 항목(시계) · 공급자 연결(플러그) · 열쇠 · 프로젝트 더하기(폴더 + 더하기) · 주소 연결(고리) · Git 가지.
   여섯 모두 이 저장소에서 원 · 선분 · 호의 좌표로 그렸다(바깥 아이콘 세트에서 옮기지 않았다) */
export const IconClock = (p) => <I {...p}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></I>
export const IconPlug = (p) => <I {...p}><path d="M9 3v5" /><path d="M15 3v5" /><path d="M6 8h12v3a6 6 0 0 1-12 0z" /><path d="M12 17v4" /></I>
export const IconKey = (p) => <I {...p}><circle cx="8" cy="15" r="4" /><path d="M10.8 12.2 20 3" /><path d="m16.5 6.5 3 3" /><path d="m14 9 2 2" /></I>
export const IconFolderPlus = (p) => <I {...p}><path d="M4 4h5l2 3h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z" /><path d="M12 10.5v6" /><path d="M9 13.5h6" /></I>
export const IconLink = (p) => <I {...p}><path d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1" /><path d="M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1" /></I>
export const IconGitBranch = (p) => <I {...p}><circle cx="6" cy="5" r="2" /><circle cx="6" cy="19" r="2" /><circle cx="18" cy="7" r="2" /><path d="M6 7v10" /><path d="M18 9a6 6 0 0 1-6 6H8" /></I>

/* 스웜의 합치기(D765) - 갈라진 두 줄이 오른쪽으로 하나가 된다 */
export const IconMerge = (p) => <I {...p}><path d="M21 12h-9.3a4 4 0 0 1-2.83-1.17L3 5" /><path d="m3 19 4.8-4.8" /><path d="m17 8 4 4-4 4" /></I>

/* Chat 의 대기열(D533) - 도는 동안 보낸 메시지를 줄 끝에 세우는 단추. 목록에 한 줄을 더하는 그림이라 보내기(IconArrowUp)와 다르다 */
export const IconListPlus = (p) => <I {...p}><path d="M11 12H3" /><path d="M16 6H3" /><path d="M16 18H3" /><path d="M18 9v6" /><path d="M21 12h-6" /></I>

/* 가린 글의 눈 단추(D703) - 보이기(눈) · 가리기(빗금 친 눈). 둘 다 이 저장소에서 호와 원의 좌표로 그렸다(바깥 아이콘 세트에서 옮기지 않았다) */
export const IconEye = (p) => <I {...p}><path d="M2.5 12c2.3-4.2 5.5-6.3 9.5-6.3s7.2 2.1 9.5 6.3c-2.3 4.2-5.5 6.3-9.5 6.3S4.8 16.2 2.5 12z" /><circle cx="12" cy="12" r="2.75" /></I>
export const IconEyeOff = (p) => <I {...p}><path d="M2.5 12c2.3-4.2 5.5-6.3 9.5-6.3s7.2 2.1 9.5 6.3c-2.3 4.2-5.5 6.3-9.5 6.3S4.8 16.2 2.5 12z" /><path d="M4 4l16 16" /></I>

// Agent Hub에서 채팅 프로필과 같은 범주를 그린다.
export const IconMegaphone = (p) => <I {...p}><path d="M3 9h5l12-5v15L8 14H3zM8 9v5m-3 0 2 6h3l-2-6" /></I>
export const IconCompass = (p) => <I {...p}><circle cx="12" cy="12" r="9.5" /><path d="m7 17 3-7 7-3-3 7z" /></I>
export const IconPalette = (p) => <I {...p}><path d="M12 3a9 9 0 1 0 0 18q2 0 1-3t3-3q5 0 5-4a9 9 0 0 0-9-8Z" /><path d="M7 12h.1M10 8h.1m4 0h.1m2.9 3h.1" strokeWidth="3" /></I>
export const IconCalendar = (p) => <I {...p}><rect x="3" y="5" width="18" height="16" rx="3" /><path d="M8 3v4m8-4v4M3 10h18M8 15h3" /></I>
export const IconGlobe = (p) => <I {...p}><circle cx="12" cy="12" r="9.5" /><ellipse cx="12" cy="12" rx="4" ry="9.5" /><path d="M3 12h18" /></I>
export const IconBot = (p) => <I {...p}><rect x="4" y="7" width="16" height="13" rx="4" /><path d="M12 7V3H9M2 13h2m16 0h2M9 12v3m6-3v3" /></I>
export const IconCode = (p) => <I {...p}><path d="m8 7-5 5 5 5m8-10 5 5-5 5m-2-13-4 16" /></I>

// 특화 에이전트의 봇 얼굴(D769 · D856) - 머리의 모양과 색과 얼굴(눈)을 따로 고른다. 머리는 그림이고(assets/agent-heads/<모양>-<색>.webp) 얼굴은 그 유리에 얹는 벡터다(100 단위
// 정사각, 가운데 50 · 50). 얼굴 열여섯은 역할을 말하고 나머지는 사람이 고른다. 모양 · 색 · 역할 · 낱말은 backend/agent_faces.py 와 같은 표다 - 만들기 전에 보인 얼굴이 만든 뒤에도
// 그 얼굴이게(tests/surface/test_agent_faces.py 가 맞대 본다).
import { HEAD_SEATS } from './agentHeads.js'
import { MORE_FACES } from './agentMoreFaces.js'

// 색 이름 → 몸의 색(고르는 창의 색 점)
export const FACE_COLORS = new Map([
  ['white', '#e9e4da'],
  ['gray', '#34373e'],
  ['blue', '#6c8cb9'],
  ['teal', '#4f8784'],
  ['green', '#87a285'],
  ['amber', '#cfa971'],
  ['rose', '#c87b62'],
  ['pink', '#cf95a2'],
  ['magenta', '#95698f'],
  ['violet', '#857bb6'],
])

// 머리의 모양 → 고르는 창의 이름. 이 열둘뿐이다(D856) - 다르게 하고 싶은 것은 얼굴로 다르게 한다. 처음부터 있던 머리가 앞이다
export const FACE_HEADS = new Map([
  ['classic', 'Classic'],
  ['cat', 'Cat'],
  ['antenna', 'Antenna'],
  ['twin', 'Two antennas'],
  ['phones', 'Headphones'],
  ['helmet', 'Helmet'],
  ['cube', 'Cube'],
  ['console', 'Console'],
  ['egg', 'Egg'],
  ['band', 'Wide'],
  ['port', 'Round'],
  ['hexa', 'Hexagon'],
])

// 역할마다 처음 색 · 처음 머리 · 눈(획의 굵기와 줄, 채운 모양) · 영어 낱말의 머리 · 우리말 낱말
export const FACE_ROLES = new Map([
  ['bot', {
    name: 'General', color: 'white', head: 'classic', eyes: { weight: 6.6, line: 'M40 45v10M60 45v10' },
  }],
  ['code', {
    name: 'Developer', color: 'gray', head: 'console', eyes: { weight: 5.4, line: 'M35.5 43l8 7-8 7M52.5 57h12.5' },
    en: 'cod(?:e|er|ing)(?![a-z])|software(?: engineer)?|(?:web|front.?end|back.?end|full.?stack|platform|app|ai|ml)(?: engineer)?(?![a-z])|develop[a-z]*|program[a-z]*',
    ko: '개발자?|코딩|코드|프로그래밍|프로그래머|소프트웨어|프런트엔드|프론트엔드|백엔드',
  }],
  ['review', {
    name: 'Reviewer', color: 'blue', head: 'twin', eyes: { weight: 4.8, line: 'M39.4 50a10.6 10.6 0 1 0 21.2 0a10.6 10.6 0 1 0-21.2 0', fill: 'M46.2 50a3.8 3.8 0 1 0 7.6 0a3.8 3.8 0 1 0-7.6 0' },
    en: 'review[a-z]*|audit[a-z]*|verif[a-z]*|inspect[a-z]*|critic[a-z]*|quality|qa(?![a-z])|test[a-z]*|check[a-z]*',
    ko: '검토자?|리뷰어?|검수|검증|점검|테스트|테스터',
  }],
  ['research', {
    name: 'Researcher', color: 'teal', head: 'antenna', eyes: { weight: 6.6, line: 'M36 50h28' },
    en: 'research[a-z]*|search[a-z]*|investigat[a-z]*|scout[a-z]*|explor[a-z]*|literature|papers?(?![a-z])',
    ko: '조사|리서치|리서처|연구원?|검색|탐색|논문|자료 수집',
  }],
  ['chart', {
    name: 'Analyst', color: 'green', head: 'hexa', eyes: { weight: 6, line: 'M38.5 55.5v1M50 49.5v7M61.5 43.5v13' },
    en: 'analy[a-z]*|data(?: scien[a-z]*)?(?![a-z])|statistic[a-z]*|metrics?(?![a-z])|dashboards?|insights?|forecast[a-z]*|excel(?![a-z])|spreadsheets?',
    ko: '분석가?|데이터|통계|지표|엑셀|차트|시각화',
  }],
  ['pen', {
    name: 'Writer', color: 'amber', head: 'band', eyes: { weight: 6, line: 'M37 56.5l5.4-13M57.6 56.5l5.4-13' },
    en: 'writ[a-z]*|edit[a-z]*|copy[a-z]*|blog[a-z]*|content|draft[a-z]*|document[a-z]*|summar[a-z]*|report[a-z]*|proofread[a-z]*|newsletters?',
    ko: '글쓰기|글을|작가|작성|편집자?|에디터|원고|카피라이터|카피|블로그|문서|요약|보고서|뉴스레터|교정',
  }],
  ['palette', {
    name: 'Designer', color: 'rose', head: 'cat', eyes: { fill: 'M33.8 50a6.4 6.4 0 1 0 12.8 0a6.4 6.4 0 1 0-12.8 0M60 41.9q.9 0 1.6.7l5.8 5.8q1.5 1.6 0 3.2l-5.8 5.8q-1.6 1.4-3.2 0l-5.8-5.8q-1.5-1.6 0-3.2l5.8-5.8q.7-.7 1.6-.7Z' },
    en: 'design[a-z]*|illustrat[a-z]*|images?(?![a-z])|photo[a-z]*|video[a-z]*|art(?:ists?|work)?(?![a-z])|visual[a-z]*|ui(?![a-z])|ux(?![a-z])|logos?(?![a-z])|thumbnails?',
    ko: '디자인|디자이너|이미지|그림|영상|사진|일러스트|로고|썸네일',
  }],
  ['compass', {
    name: 'Engineer', color: 'pink', head: 'helmet', eyes: { fill: 'M36.8 43.9h6.4q2.9 0 2.9 2.9v6.4q0 2.9-2.9 2.9h-6.4q-2.9 0-2.9-2.9v-6.4q0-2.9 2.9-2.9ZM56.8 43.9h6.4q2.9 0 2.9 2.9v6.4q0 2.9-2.9 2.9h-6.4q-2.9 0-2.9-2.9v-6.4q0-2.9 2.9-2.9Z' },
    en: 'cad(?![a-z])|freecad|mechanic[a-z]*|engineer[a-z]*|hardware|3d(?![a-z])|electronic[a-z]*|circuits?|manufactur[a-z]*|architect[a-z]*',
    ko: '캐드|기계|설계자?|공학|엔지니어|도면|제조|회로|하드웨어|건축',
  }],
  ['book', {
    name: 'Teacher', color: 'magenta', head: 'egg', eyes: { weight: 4.2, line: 'M32 50a6.9 6.9 0 1 0 13.8 0a6.9 6.9 0 1 0-13.8 0M54.2 50a6.9 6.9 0 1 0 13.8 0a6.9 6.9 0 1 0-13.8 0M45.8 50h8.4' },
    en: 'teach[a-z]*|tutor[a-z]*|study[a-z]*|learn[a-z]*|educat[a-z]*|coach[a-z]*|courses?(?![a-z])|lessons?|quiz[a-z]*|exams?(?![a-z])',
    ko: '교육|학습|과외|강의|선생님?|튜터|공부|코치|수업|시험',
  }],
  ['chat', {
    name: 'Support', color: 'violet', head: 'phones', eyes: { weight: 5.6, line: 'M34.5 53.5c1.3-6.6 9.2-6.6 10.5 0M55 53.5c1.3-6.6 9.2-6.6 10.5 0' },
    en: 'support(?!s|ed|ing)|customers?(?: service| support)?|help.?desk|reception[a-z]*|concierge|communit[a-z]*|faq|chatbot|onboard[a-z]*|moderat[a-z]*',
    ko: '고객 지원|고객|상담사?|응대|문의|민원|커뮤니티',
  }],
  ['megaphone', {
    name: 'Marketer', color: 'rose', head: 'phones', eyes: { fill: 'M39.5 40.8q1.6 7.6 9.2 9.2q-7.6 1.6-9.2 9.2q-1.6-7.6-9.2-9.2q7.6-1.6 9.2-9.2ZM60.5 40.8q1.6 7.6 9.2 9.2q-7.6 1.6-9.2 9.2q-1.6-7.6-9.2-9.2q7.6-1.6 9.2-9.2Z' },
    en: 'market(?:er|ers|ing)(?![a-z])|promot[a-z]*|advert[a-z]*|campaigns?|brand[a-z]*|social|instagram|sns(?![a-z])|seo(?![a-z])|growth|influencer|tiktok|youtube',
    ko: '마케팅|마케터|홍보|광고|브랜드|브랜딩|인스타그램|인스타|캠페인|유튜브|소셜',
  }],
  ['calendar', {
    name: 'Planner', color: 'white', head: 'cube', eyes: { weight: 6, line: 'M38.5 44.7h.01M50 44.7h.01M61.5 44.7h.01M38.5 55.3h.01M50 55.3h.01M61.5 55.3h.01' },
    en: 'plan(?:s|ner|ners|ning)?(?![a-z])|schedul[a-z]*|calendars?|coordinat[a-z]*|organi[sz][a-z]*|roadmaps?|(?:project|product) manage[a-z]*|meetings?|events?(?![a-z])|travel|trips?(?![a-z])|secretary',
    ko: '일정|계획|기획자?|스케줄|비서|로드맵|여행|회의|행사|매니저',
  }],
  ['briefcase', {
    name: 'Finance', color: 'gray', head: 'classic', eyes: { fill: 'M38.4 44q1.6-2.5 3.2 0l5.2 9.2q1.3 2.6-1.7 2.8h-10.2q-3-.2-1.7-2.8ZM58.4 56q1.6 2.5 3.2 0l5.2-9.2q1.3-2.6-1.7-2.8h-10.2q-3 .2-1.7 2.8Z' },
    en: 'financ[a-z]*|account(?:ant|ants|ing)(?![a-z])|budget[a-z]*|invoic[a-z]*|tax(?:es)?(?![a-z])|invest(?:or|ors|ment|ments|ing)?(?![a-z])|stocks?(?![a-z])|legal|lawyers?|contracts?|sales|business|recruit[a-z]*|payroll|bookkeep[a-z]*',
    ko: '재무|회계사?|세무사?|투자|예산|정산|주식|계약|법률|변호사|영업|사업|채용|경영|경리|가계부',
  }],
  ['server', {
    name: 'Operations', color: 'blue', head: 'cube', eyes: { weight: 5.4, line: 'M36.5 44.8h16M63.5 44.8h.01M36.5 55.2h16M63.5 55.2h.01' },
    en: '(?:devops|infra[a-z]*|cloud|security|releases?|reliability)(?: engineer)?(?![a-z])|deploy[a-z]*|servers?|incidents?|ops(?![a-z])|operat(?:ions|or|ors)(?![a-z])|sre(?![a-z])|monitor[a-z]*|kubernetes|docker|sysadmin',
    ko: '운영|배포|서버|인프라|모니터링|보안|장애|클라우드',
  }],
  ['flask', {
    name: 'Scientist', color: 'teal', head: 'port', eyes: { weight: 5.2, line: 'M32 50c3-10 9-10 12 0s9 10 12 0 9-10 12 0' },
    en: 'scien[a-z]*|physic[a-z]*|chemi[a-z]*|biolog[a-z]*|math[a-z]*|experiment[a-z]*|simulat[a-z]*|labs?(?![a-z])|theor[a-z]*',
    ko: '과학자?|물리|화학|생물|수학|실험|시뮬레이션',
  }],
  ['globe', {
    name: 'Translator', color: 'amber', head: 'antenna', eyes: { weight: 4.8, line: 'M36 45.2h27.5M58.5 40.4l5 4.8M64 54.8h-27.5M41.5 59.6l-5-4.8' },
    en: 'translat[a-z]*|locali[sz][a-z]*|interpret[a-z]*|multilingual|i18n',
    ko: '번역가?|통역사?|현지화|다국어',
  }],
])

/** 고를 수 있는 얼굴 모두 - 역할의 얼굴이 앞이다 */
export const FACES = new Map([...FACE_ROLES, ...MORE_FACES])

const WORDS = [...FACE_ROLES].filter(([, role]) => role.en).map(([id, role]) => [id, new RegExp(`(?<![a-z])(?:${role.en})|${role.ko}`, 'gi')])

const found = (text) => WORDS.flatMap(([id, words]) => [...String(text || '').matchAll(words)].map((hit) => ({ id, start: hit.index, end: hit.index + hit[0].length })))
const last = (hits) => hits.reduce((best, hit) => (!best || hit.end > best.end || (hit.end === best.end && hit.start < best.start) ? hit : best), null)
const first = (hits) => hits.reduce((best, hit) => (!best || hit.start < best.start || (hit.start === best.start && hit.end > best.end) ? hit : best), null)

/** 하는 일의 낱말로 고른 역할. 이름은 끝의 낱말이 하는 일이고(Code reviewer 는 검토), 설명은 앞의 낱말이 하는 일이다 */
export const roleOf = ({ name = '', id = '', description = '' }) =>
  (last(found(name)) || last(found(String(id || '').replaceAll('_', ' '))) || first(found(description)))?.id || 'bot'

const from = (names, first) => { const all = [...names]; return [...all.splice(all.indexOf(first)), ...all] }
const leastWorn = (names, key, others) => {
  const worn = (name) => others.filter((one) => one?.[key] === name).length
  return names.reduce((best, name) => (worn(name) < worn(best) ? name : best))
}
const roleLook = (icon) => FACE_ROLES.get(icon) || FACE_ROLES.get('bot')

/** 이름들을 지금 그리는 얼굴로 읽는다 - 모르는 이름은 기본 얼굴 · 그 역할의 색 · 처음 머리다 */
export function shownFace({ icon, color, head }) {
  const face = FACES.has(icon) ? icon : 'bot'
  return { icon: face, color: FACE_COLORS.has(color) ? color : roleLook(face).color, head: FACE_HEADS.has(head) ? head : 'classic' }
}

/** 새 에이전트의 얼굴. 비운 칸만 고른다. 같은 얼굴이 이미 그 색이면(`others`) 다음 색이고, 머리는 다른 에이전트가 가장 적게 쓴 것이라 나란히 서도 갈린다 */
export function newFace(agent, others = []) {
  const icon = FACES.has(agent.profileIcon) ? agent.profileIcon : roleOf(agent)
  const look = roleLook(icon)
  const taken = new Set(others.filter((one) => one?.icon === icon).map((one) => one.color))
  const color = FACE_COLORS.has(agent.profileColor) ? agent.profileColor : from(FACE_COLORS.keys(), look.color).find((one) => !taken.has(one)) || look.color
  const head = FACE_HEADS.has(agent.profileHead) ? agent.profileHead : leastWorn(from(FACE_HEADS.keys(), look.head), 'head', others)
  return { icon, color, head }
}

/** 다른 얼굴이 가장 적게 쓴 색과 머리 - 이름을 적는 동안 얼굴만 바뀌고 몸은 그대로인 New agent 창이 쓴다 */
export const freeBody = (others = []) => ({ color: leastWorn([...FACE_COLORS.keys()], 'color', others), head: leastWorn([...FACE_HEADS.keys()], 'head', others) })

/** 눈의 굵기와 크기 - 작은 얼굴일수록 굵고 크게 그려 역할이 뭉개지지 않는다 */
export const eyeFit = (size) => (size >= 48 ? [1, 1.08] : size >= 30 ? [1.1, 1.14] : size >= 22 ? [1.18, 1.22] : [1.28, 1.32])

/** 그 머리의 유리에서 얼굴이 서는 자리와 배율. 유리가 좁은 머리에서는 넓은 얼굴만 유리에 들어갈 만큼 준다 */
export function eyeSeat({ icon, head }, zoom) {
  const { at, size, tight } = HEAD_SEATS[head]
  return { at, zoom: Math.min(zoom * size, tight[icon] ?? Infinity) }
}

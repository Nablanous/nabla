import { restAfter } from "../nameFit.ts";

/** How people in Korea say the names of apps that Windows lists in English, without spaces. */
const SPOKEN: Readonly<Record<string, string>> = {
  계산기: "calculator",
  곰플레이어: "gom player",
  구글크롬: "chrome",
  그림판: "paint",
  노션: "notion",
  디스코드: "discord",
  라이트룸: "lightroom",
  라인: "line",
  메모장: "notepad",
  반디집: "bandizip",
  블렌더: "blender",
  스케치업: "sketchup",
  스팀: "steam",
  스포티파이: "spotify",
  슬랙: "slack",
  아웃룩: "outlook",
  알집: "alzip",
  애프터이펙트: "after effects",
  엑셀: "excel",
  엣지: "edge",
  에버노트: "evernote",
  오토캐드: "autocad",
  옵시디언: "obsidian",
  워드: "word",
  원노트: "onenote",
  웨일: "whale",
  인디자인: "indesign",
  일러스트레이터: "illustrator",
  줌: "zoom",
  카카오톡: "kakaotalk",
  카톡: "kakaotalk",
  캡컷: "capcut",
  크롬: "chrome",
  탐색기: "explorer",
  텔레그램: "telegram",
  팀즈: "teams",
  파워포인트: "powerpoint",
  파이어폭스: "firefox",
  파일탐색기: "file explorer",
  팟플레이어: "potplayer",
  포토샵: "photoshop",
  프리미어: "premiere",
  피그마: "figma",
  한글: "hwp",
  한셀: "hcell",
  한쇼: "hshow",
};

/** The name an app is listed by, for one that a person says in Korean. */
export const listedName = (spoken: string): string | undefined =>
  SPOKEN[spoken.replace(/\s+/gu, "")];

/** These are also plain words, so a message has to say that it means a program. */
const ORDINARY: ReadonlySet<string> = new Set(
  [
    "bash chatgpt claude code codex cursor docker git github go java julia node node.js perl php",
    "python ruby rust sqlite terminal",
    "calendar camera clock files games help home line mail maps messages music news notes paint",
    "people phone photos search settings store teams tips videos weather word zoom",
    "게임 날씨 뉴스 달력 도움말 라인 메모 메일 비디오 사람 사진 설정 스토어 시계 워드 음악 일정 줌 지도",
    "카메라 파일 한글",
  ]
    .join(" ")
    .split(" "),
);

const VENDOR = /^(?:adobe|google|microsoft|windows)\s+/u;
const VERSION = /\s+(?:v?\d[\d.]*|\(.*\))$/u;
/** `Adobe Photoshop 2026` is `photoshop` to most, and `포토샵`. */
const saidAs = (name: string): ReadonlyArray<string> => {
  const plain = name.toLowerCase().replace(/\s+/gu, " ").trim();
  const short = plain.replace(VENDOR, "").replace(VERSION, "").trim();
  const spoken = Object.keys(SPOKEN).filter((word) => `${short} `.startsWith(`${SPOKEN[word]} `));
  return [plain, short, ...spoken, listedName(short) ?? short];
};

const IS_WORD = /[\p{L}\p{N}]/u;
const PROGRAM_AFTER = /^\s*(?:앱|어플|애플리케이션|프로그램|(?:app|application|program)\b)/u;
const OPEN_AFTER = /^(?:을|를)?\s*(?:열어|열고|켜|띄워|실행(?:해|하|시))/u;
const OPEN_BEFORE = /(?:^|[^\p{L}])(?:open|launch|start)\s+(?:up\s+)?(?:the\s+)?$/u;
const WINDOW_AFTER = /^\s*(?:창(?!\p{L})|창(?:에|을|이|으로)|window\b)/u;
const PLACE_AFTER = /^(?:에서|에다가|에다|에)(?![\p{L}\p{N}])/u;
const PLACE_BEFORE = /(?:^|[^\p{L}])(?:in|into|on|use)\s+(?:the\s+)?$/u;

/** Later on, a message is about what the app should do, or holds what someone pasted. */
const OPENING_CHARS = 1_000;
const openingOf = (message: string) =>
  message
    .slice(0, OPENING_CHARS)
    .replace(/["'`“”‘’「」『』]/gu, "")
    .replace(/\s+/gu, " ");

/** What the computer calls its programs. */
export interface ProgramNames {
  readonly installed: ReadonlyArray<string>;
  /** Any words can be the title of a window, so a message has to say that it means a program. */
  readonly open: ReadonlyArray<string>;
}

const NAMES_A_PROGRAM =
  /앱|어플|프로그램|창(?:에|을|이|으로|\s|$)|\b(?:app|application|program|window)\b/iu;
/** Whether a message may mean a window that is open, which takes a moment to find out. */
export const maySpeakOfWindow = (message: string) => NAMES_A_PROGRAM.test(openingOf(message));

const HANGUL = /\p{Script=Hangul}/u;
interface Place {
  readonly at: number;
  readonly end: number;
}
/** Where a name stands next in a text. Korean may be spaced in another way there. */
const placeOf = (text: string, name: string, from: number): Place | undefined => {
  const start = HANGUL.test(name) ? name[0]! : name;
  for (let at = text.indexOf(start, from); at >= 0; at = text.indexOf(start, at + 1)) {
    if (start === name) return { at, end: at + name.length };
    const rest = restAfter(text.slice(at), name);
    if (rest !== undefined) return { at, end: text.length - rest.length };
  }
  return undefined;
};

const isProgram = (text: string, { at, end }: Place, name: string, isTitle: boolean) => {
  const [before, after] = [text.slice(0, at), text.slice(end)];
  if (IS_WORD.test(before.at(-1) ?? "")) return false;
  const ends = !IS_WORD.test(after[0] ?? "");
  if (PROGRAM_AFTER.test(after) || OPEN_AFTER.test(after)) return true;
  if (ends && OPEN_BEFORE.test(before)) return true;
  if (ORDINARY.has(name)) return false;
  if (WINDOW_AFTER.test(after)) return true;
  return !isTitle && (PLACE_AFTER.test(after) || (ends && PLACE_BEFORE.test(before)));
};

/**
 * The apps a message speaks of as programs, as in `엑셀에서`, `주문 관리 앱` or `open Excel`, by
 * the words it uses for them.
 */
export const appsSpokenOf = (message: string, names: ProgramNames): ReadonlyArray<string> => {
  const opening = openingOf(message);
  const text = opening.toLowerCase();
  const installed = new Set(names.installed.flatMap(saidAs));
  const said = new Set([...installed, ...names.open.flatMap(saidAs)]);
  const found = new Map<number, string>();
  for (const name of said) {
    // One syllable is a word in Korean, one or two letters are none in English.
    if (name.length < (HANGUL.test(name) ? 1 : 3)) continue;
    let place = placeOf(text, name, 0);
    while (place !== undefined && !isProgram(text, place, name, !installed.has(name))) {
      place = placeOf(text, name, place.at + 1);
    }
    if (place === undefined) continue;
    const words = opening.slice(place.at, place.end);
    if (words.length > (found.get(place.at)?.length ?? 0)) found.set(place.at, words);
  }
  const inOrder = [...found].toSorted(([left], [right]) => left - right);
  return [...new Set(inOrder.map(([, words]) => words))];
};

/** What an agent is told of them. Otherwise it may look for a program among files first. */
export const spokenAppsNote = (names: ReadonlyArray<string>): string => {
  const [name, ...others] = names;
  if (name === undefined) return "";
  return others.length === 0
    ? `Note: "${name}" is a program on this computer. \`computer_use\` with \`app: "${name}"\` works in it.`
    : `Note: ${names.map((each) => `"${each}"`).join(", ")} are programs on this computer. \`computer_use\` with one of these names as \`app\` works in it.`;
};

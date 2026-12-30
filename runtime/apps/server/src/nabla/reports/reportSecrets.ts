import { amount, keptShape, knownWord, product, shouted } from "./reportWords.ts";

interface Label {
  readonly start: number;
  readonly end: number;
  readonly password: boolean;
  /** Its value can be several plain words. */
  readonly phrase: boolean;
  /** `pass` is also a verb, `key` a part of the keyboard, and the known words are English. */
  readonly loose: boolean;
  /** The identifier goes on after the label, as in `PasswordDialog`. */
  readonly tail: boolean;
  /** `log in with`, `로 로그인`: what stands there names a password or a user. */
  readonly signIn: boolean;
}

type Emit = (start: number, end: number, direct?: boolean) => void;

interface Range {
  readonly start: number;
  readonly end: number;
  /** `:`, `=` or a quote points at it. */
  readonly direct: boolean;
}

const label = new RegExp(
  [
    // Typos of `password` count too: `passwrod: hunter2` names its value as well.
    String.raw`(?<long>(?<head>pass[_-]?(?:word|wd|phrase|code|key)|p(?:as{1,2}|ss)(?:w(?:r?o?r?|ar)d|owrd|ord)|passw(?:0rd)?(?![a-z])|psw(?![a-z])|pswd|pword|pwrd|(?<![\w/.])p[/.]w(?![\w/])|psk(?=["']?[ \t]*[:=])|requirepass|credential|creds(?![a-z])|(?:seed|recovery|backup)[ _-](?:phrase|code)|(?:verification|confirmation|security|login|sign-?in|one-time|2fa|mfa|sms|pin|access|unlock|activation|pairing|invit(?:e|ation))[ _-]code|pin[ _-]number|securestring|identified by)(?!less)(?:[\w.-]*\w)?)`,
    String.raw`(?<account>(?:log-?in|account)[ \t]*(?:details?|info(?:rmation)?|data)|(?<=\b(?:my|the|our|admin|test|demo)[ \t])(?:log-?in|account)(?=[ \t]*(?:[:=]|is[ \t]))|(?<![\w-])log-?in(?=[ \t]*[:=])|(?:로그인|계정|접속)[ \t]*정보|(?:로그인|계정)(?=[ \t]*[:=]))`,
    String.raw`(?<signIn>(?:log|sign)(?:ged|ging|ed|ing)?[ -]?in[ \t]+(?:with|using)(?![a-z])|로그인(?=이|하|을|도|시|안|[ \t]*$))`,
    String.raw`(?<foreign>passwort|kennwort|contrase[ñn]a|(?<![a-z])clave(?![a-z])|mot de passe|(?<![a-z])mdp(?![a-z])|senha(?![a-z])|wachtwoord|parola|hasło|şifre|lösenord|парол[а-я]{0,3})`,
    String.raw`(?<short>pass|pwd?|keys?|auth|pin|otp)(?![a-z\d])`,
    String.raw`(?<korean>비[밀빌][ \t]*번[호오]|비번|암호(?![화문학])|암구호|패스(?:워드|코드)|(?:인증|보안|복구|핀)[ \t]*(?:번호|코드)|(?:확인|페어링|초대)[ \t]*코드|(?:패스|핀)(?=[ \t]*[:=])|密码|密碼|パスワード)`,
    String.raw`(?:api|access|secret|private|signing|encryption)[ _-]?keys?(?![a-z])|(?<!unexpected[ \t])token|secret|bearer`,
    String.raw`토큰|시크릿(?:[ \t]*키)?|열쇠|(?:(?:API|인증|비밀|액세스|접근|서명)[ \t]*)?키(?:(?![가-힣])|(?=[는은가를도]))`,
  ].join("|"),
  "giu",
);
const otherPass = /(?:by|com|en|im|over|sur|tres|under)$/iu;
/** `my pin is 4829`, `changed the pin to 4829`, not `pin 12 chats`. */
const pinSays =
  /^["'*]*[ \t]*([:=]|(?:is|was)(?![a-z]))?[ \t]*(?:(?:to|as|now|still)[ \t]+)?["'*(]*\d{4}/iu;
const pinOwn = /(?:^|[^a-z])(?:my|your|our|his|her|the|new|old|wrong|correct|login|card)[ \t]+$/iu;
const tokenAmount =
  /^s?[ \t]*(?:usage|use|count|limit|budget|meter|cost|per|수|개수|사용|한도|제한|비용)/iu;

function labelsIn(line: string): Label[] {
  const found: Label[] = [];
  for (const match of line.matchAll(label)) {
    const { long, head, foreign, short, korean, account, signIn } = match.groups!;
    const start = match.index;
    const end = start + match[0].length;
    if (/^(?:token|토큰)$/iu.test(match[0]) && tokenAmount.test(line.slice(end, end + 12)))
      continue;
    if (short) {
      // `pin` is also a verb, and what holds a chat at the top.
      if (/^(?:pin|otp)$/iu.test(short) && short !== short.toUpperCase()) {
        const says = pinSays.exec(line.slice(end, end + 24));
        if (!says || !(says[1] || pinOwn.test(line.slice(Math.max(0, start - 10), start))))
          continue;
      }
      const before = line[start - 1] ?? "";
      const hump = /[a-z]/u.test(before) && /[A-Z]/u.test(short[0]!);
      const inWord = /[a-z\d]/iu.test(before) && !hump;
      // `dbpass=` is a label, `compass` and `monkey` are not.
      if (
        inWord &&
        (!/^pass$/iu.test(short) ||
          !/^["']?[ \t]{0,4}[:=]/u.test(line.slice(end, end + 6)) ||
          otherPass.test(line.slice(Math.max(0, start - 5), start)))
      )
        continue;
    }
    found.push({
      start,
      end,
      password: Boolean(long || foreign || korean || account || (short && /^[po]/iu.test(short))),
      phrase: /phrase/iu.test(match[0]),
      loose:
        foreign !== undefined ||
        (/^(?:pass|keys?|키)$/iu.test(match[0]) && !/[\w/-]/u.test(line[start - 1] ?? "")),
      tail: long !== undefined && !/^s?$/iu.test(long.slice(head!.length)),
      signIn: signIn !== undefined,
    });
  }
  return found;
}

const piece = String.raw`(?:<[a-z]+>|[^\s"'\x60|,;()[\]{}<>\u2018-\u201f])+`;
const pieces = new RegExp(piece, "gu");
// Punctuation with more of the word right behind it belongs to the value: `x7!Kq(2m,Z`.
const wholeWord = new RegExp(
  piece +
    String.raw`(?:(?:(?<![\uac00-\ud7a3])[,;()[\]{}]+(?=[\p{L}\p{N}!@#$%&*])|['\u2019](?=\p{L}))` +
    piece +
    ")*",
  "uy",
);
// Brackets inside one word, where a comma may still separate a table's cells.
const bracketed = new RegExp(
  piece + String.raw`(?:(?<![\uac00-\ud7a3])[()[\]{}]+(?=[\p{L}\p{N}!@#$%&*])` + piece + ")*",
  "gu",
);
const gap = /(?:(?!<[a-z]+>)[\s"'\x60|,;:=()[\]{}<>*\\/~\u2018-\u201f\u2013\u2014\u2192-])*/uy;
// `482916일 때` is "when it is 482916", so before a particle only small and round numbers count.
const counted =
  /^(?:(?:\d{1,3}|[1-9]\d?0{3,})(?:월|일|시|분|번|대|차|주|살|점|위|단계)|\d+(?:년|초|원|명|개|건|회|자|줄(?!알|모르|몰)|배|장|칸|행|열|글자|토큰))/u;

/** Drops the punctuation of the sentence, not the `!` that a password ends with. */
function valueEnd(raw: string) {
  const word = raw.replace(/[.,:;?)\]}\u2026]+$/u, "");
  // A particle stays after a plain word or a number, where it is clear that it is one.
  if (/^[\uac00-\ud7a3]/u.test(word) || (/[a-z]/iu.test(word) && /\d/u.test(word)))
    return word.length;
  return word.replace(/[\uac00-\ud7a3]+$/u, "").replace(/[.,:;?]+$/u, "").length;
}

function bare(raw: string) {
  const word = raw.replace(/^[^\p{L}\p{N}<]+/u, "").replace(/[^\p{L}\p{N}%°>]+$/u, "");
  return /^[\uac00-\ud7a3]/u.test(word)
    ? word
    : word.replace(/[\uac00-\ud7a3]+$/u, "").replace(/[^\p{L}\p{N}%°>]+$/u, "");
}

type Kind = "marker" | "kept" | "known" | "other" | "value";

/** Below a password label, on its line, pointed at by it, or right where the value itself goes. */
type Place = "near" | "beside" | "pointed" | "exact";

// The words of one text repeat, and many labels look at the same ones. Emptied after each text.
const judged = new Map<string, Kind>();

/** `value` is any word that is neither known nor built like a version, a size or a time. */
function judge(raw: string, place: Place = "near"): Kind {
  const key = place === "near" || !/\d/u.test(raw) ? raw : place + " " + raw;
  const kind = judged.get(key) ?? judgeWord(raw, place);
  judged.set(key, kind);
  return kind;
}

function judgeWord(raw: string, place: Place): Kind {
  const parts = /[,;()[\]{}]/u.test(raw) ? (raw.match(pieces) ?? []) : [];
  if (parts.length > 1 && parts.every((part) => judge(part, place) !== "value")) return "kept";
  if (/^(?:<[a-z]+>)+[^\p{L}\p{N}]*[\uac00-\ud7a3]*[^\p{L}\p{N}]*$/u.test(raw)) return "marker";
  const word = bare(raw);
  if (place === "exact" && /^[\uac00-\ud7a3]{2,}(?:\d{3}|\d{2,}[!@#$^&])/u.test(raw))
    return "value";
  if (!/[a-z\d]/iu.test(word) || /^[\uac00-\ud7a3]/u.test(word)) return "other";
  if (/^[a-z]+$/iu.test(word) && knownWord(word)) return "known";
  if (counted.test(raw)) return "kept";
  if (place !== "near" && pickedWord(raw, word, place)) return "value";
  if (keptShape(word)) return "kept";
  return knownWord(word) ? "known" : "value";
}

/** `postgres123`, `IT2024!`, `test-123`: people pick what looks like a product, a code or a step. */
function pickedWord(raw: string, word: string, place: Place) {
  if (word.length < 4 || !/\d/u.test(word)) return false;
  // Nobody writes `#` or `!` behind a size. Further away from the label a `!` ends the sentence.
  if (place === "exact" && /[!@#$^&][\uac00-\ud7a3.,:;?)\]}*]*$/u.test(raw)) return true;
  if (amount(word) || (place !== "exact" && (product(word) || dated.test(word)))) return false;
  return place !== "beside" || !(besideOnly.test(word) && (keptShape(word) || knownWord(word)));
}

/** `step-2` and `26.12.30`, which a sentence about a password can hold as well. */
const besideOnly = /^(?:[a-z]+[-/]\d{1,2}|[\d./-]+)$/iu;

/** `changed my password on 12/30`, `비밀번호를 12/30에 바꿨어요` */
const dated = /^\d{1,2}\/\d{1,2}(?:\/\d{2,4})?(?:$|에|부터|까지|쯤|경)/u;

const plainWord = (raw: string) => /^[\p{L}'\u2019-]+$/u.test(bare(raw));

/**
 * `tkfkdgo!!`, `dragon#`, `moon&sun`, not `works!!` or `copy&paste`. One `!` ends a sentence.
 * Where a label points (`aimed`), known words with symbols are a password too: `hello!!`, `login#`.
 */
function symbolWord(raw: string, aimed = false) {
  const word = raw
    .replace(/^[^\p{L}\p{N}]+/u, "")
    .replace(/[\uac00-\ud7a3]+$/u, "")
    .replace(/[.,:;?)\]}*]+$/u, "");
  if (
    word.length < 5 ||
    !/[a-z]/iu.test(word) ||
    !/[@#$%^&]|!!|[!*](?=[\p{L}\p{N}])/u.test(word) ||
    /^[^\p{L}\p{N}]*<[a-z]+>/u.test(raw)
  )
    return false;
  if (aimed) return !shouted(word.replace(/!{2,}$/u, ""));
  return (
    judge(raw) === "value" &&
    word.split(/[@#$%^&*!]+/u).some((part) => part !== "" && judge(part) === "value")
  );
}

/** Letters with digits or symbols: nobody writes those next to a password label by accident. */
function mixedWord(raw: string, place: Place) {
  const word = bare(raw);
  const digits = word.length > 3 && /\d/u.test(word) && /[a-z>]/iu.test(word);
  return digits ? judge(raw, place) === "value" : symbolWord(raw);
}

/** `KqvTmXpLzQwRt`, not `accessToken` or `OpenAI`. */
function jumpyWord(raw: string) {
  const word = bare(raw);
  const jumps = word.match(/[a-z][A-Z]/gu)?.length ?? 0;
  return /^[a-z]+$/iu.test(word) && jumps > 2 && word.length < jumps * 4;
}

/** What a token, key or secret looks like. */
function tokenWord(raw: string) {
  const word = bare(raw);
  if (/\d/u.test(word)) return !/^\d{1,5}$/u.test(word);
  return /^[A-Z]{8,}$/u.test(word) || jumpyWord(raw);
}

const list = (words: string) => new Set(words.trim().split(/\s+/u));
const pointing = list("is was are were be been as equals equal means isnt wasnt");
const changing = list(
  "change changed changing set reset resetting update updated switch switched rotated",
);
const passing = list(`
  a an the this that which my our your his her their its it i we you he she they now still also not no
  just only even already currently actually really probably maybe again back always never ever so
  very too exactly simply new old same current default temporary actual real first last next previous
  should must will would can could may might has have had having do does did need needs needed used
  use uses using seems supposed want wants wanted typed type entered enter picked chose chosen made
  tried gave got get sent here both either works working called named like such eg example`);
const thing = list(`
  field value dialog prompt box input text string entry screen page window form manager hash hint rule
  policy label name setting settings option column row cell key code phrase word words number pair user
  username login account file line part section test check length limit tab menu id db database server
  host email mail`);
const within = list("for of on in at from by with via inside under into");
/** `private_key header: X`: they only say where the value travels. */
const carrying = list("header cookie variable env parameter param argument arg");

/** The next word with everything that belongs to it, past the punctuation before it. */
function wordAt(line: string, from: number) {
  gap.lastIndex = from;
  const space = gap.exec(line)![0];
  wholeWord.lastIndex = gap.lastIndex;
  const raw = wholeWord.exec(line)?.[0];
  return raw === undefined ? undefined : { space, raw, start: from + space.length };
}

const errorNumber = /^[A-Z]{1,4}\d{1,5}$/u;
const errorCode = /^(?:[A-Z]{1,6}-?\d{1,5}|\d{2}[A-Z]\d{2}|\d{3,5})$/u;
const errorBefore =
  /(?:(?:errors?|오류|에러|sqlstate|exit|status)[ \t]*(?:codes?|number|코드|번호)?|\((?:code|코드))[은는이가]?[ \t]*[:#(]?[ \t]*$/iu;
const errorAfter = /^[ \t]*(?:errors?|오류|에러)/iu;
const commitBefore = /(?:commit|커밋|revision|revert(?:ed)?|checkout|cherry-pick|sha)[ \t]+$/iu;
const numberedBefore =
  /(?:^|[^\p{L}])(?:ports?|issues?|lines?|pages?|steps?|rows?|columns?|PR|ticket|pid|포트|이슈|티켓|줄|쪽)[ \t]+#?$/iu;
const countedAfter =
  /^[ \t]+(?:(?:char(?:acter)?|byte|bit|digit|letter|word|time(?!s?[ \t]+out)|item|row|user|request|token|line|file|tab|pixel|second|minute|hour|day)s?|ms|px|[KMG]i?B)(?![a-z])|^[ \t]*(?:글자|자리(?!에)|바이트|비트|번째|토큰|(?:개|자|회|초|줄(?![ \t]*(?:알|모르|몰))|행|명)(?:[은는이가을를로씩만도나째]|까지|이상|이하|정도|마다)?(?![가-힣]))/iu;

/** `E1023`, `AUTH-4031`, `HTTP500`, `401`, not `KS1234` or `SQL2024`, which people type as well. */
const errorsOwn = /^(?:(?:E|ERR)-?\d|(?:AUTH|HTTP|SQL|ORA)(?:-\d|\d{3}$)|\d{3}$)/u;

/** `8`, `100`, `2048`, `600000`: how many. Not `482913`. */
const sizeOwn = /^(?:\d{1,3}|[1-9]\d?0{2,}|1024|2048|4096|8192|16384|32768|65536|86400|604800)$/u;

/** `2023년에`, not `1987년생`. */
const yearOwn =
  /^(?:19|20)\d{2}년(?:[도형말초]|도?(?:에|엔|에는|에도|부터|까지)|쯤|경)?(?![가-힣])/u;

/**
 * The number alone where nothing glued to it counts: `482913줄 알았는데`. Right behind a password
 * label (`aimed`) only a size is counted, so there also in `482913초기 비번` and `4829ms`.
 */
function ownNumber(line: string, raw: string, start: number, aimed: boolean) {
  const digits = /^\d{4,}(?=[a-z\uac00-\ud7a3])/iu.exec(raw)?.[0];
  if (digits === undefined) return raw;
  const behind = start + digits.length;
  if (/^줄[ \t]*(?:알|모르|몰)/u.test(line.slice(behind, behind + 8))) return digits;
  return aimed && !sizeOwn.test(digits) && !yearOwn.test(raw) ? digits : raw;
}

/**
 * `error AUTH-4031`, `commit 7f3c2a9`, `1024 characters`: the word before or behind says it.
 * `aimed`: a password label points right at the word. Then the word itself has to look like it too.
 */
function saidOtherwise(line: string, raw: string, start: number, aimed = false) {
  const word = bare(raw);
  const end = start + raw.length;
  const counted = !aimed || sizeOwn.test(raw.replace(/번$/u, ""));
  if (counted && /^\d+$/u.test(raw) && countedAfter.test(line.slice(end, end + 14))) return true;
  const times = counted && /^\d{1,7}번$/u.test(raw) && line.slice(end, end + 6);
  if (
    times &&
    (raw.length < 7 ? /^[ \t]+(?:해시|반복|포트|이슈|줄)/u : /^[ \t]+(?:해시|반복)/u).test(times)
  )
    return true;
  if (/^\d{1,5}(?:번[\uac00-\ud7a3]{0,3})?$/u.test(raw)) {
    if (numberedBefore.test(line.slice(Math.max(0, start - 12), start))) return true;
  }
  if (/[\uac00-\ud7a3]$/u.test(raw) && dated.test(raw)) return true;
  const code = errorCode.test(word);
  if (!code && !/^[\da-f]{7,12}$/u.test(word)) return false;
  const before = line.slice(Math.max(0, start - 20), start);
  if (!code) return commitBefore.test(before);
  return (
    errorBefore.test(before) ||
    ((!aimed || errorsOwn.test(word)) && errorAfter.test(line.slice(end, end + 8)))
  );
}

/** `Windows11에서`, `Chrome131 업데이트`: where or when it happened. */
const happenedThere =
  /^(?:에서|에선|에는|에도|부터|까지|용|버전|판)|^[ \t]+(?:에서|에선|부터|버전|업데이트|이상|이하|환경|기기)/u;

/** `IT2024! and`, `IT2024!,`, `IT2024!.`: such a `!` ends no sentence, so it is part of the word. */
const ownSymbol = (raw: string, after: string) =>
  /[!@#$^&](?:[.:]+)?$/u.test(raw) &&
  !happenedThere.test(after) &&
  (/[.:]$/u.test(raw) || /^(?:[ \t]+(?:[\p{Ll}\p{Lo}]|-)|[,;])/u.test(after));

function placeOf(line: string, raw: string, start: number, exact: boolean): Place {
  const end = start + raw.length;
  const after = line.slice(end, end + 12);
  if (ownSymbol(raw, after)) return "exact";
  const particle = /(?<![\uac00-\ud7a3])[\uac00-\ud7a3]*$/u.exec(raw)![0];
  return exact && !happenedThere.test(particle + after) ? "exact" : "pointed";
}

/** Follows a label to the word it names, however it is put: `for staging:`, `was set to`, `(운영):`. */
function walk(line: string, from: Label, emit: Emit, steps: number) {
  const korean = /[\uac00-\ud7a3]/u.test(line.slice(from.start, from.start + 400));
  let at = from.end;
  let pointed: boolean | "comma" = !from.tail;
  let exact = !from.tail;
  let seen = false;
  let colon = false;
  let phrase = 0;
  let changed = /\b(?:chang|set|reset|updat|switch|rotat)\w*\b/iu.test(
    line.slice(Math.max(0, from.start - 60), from.start),
  );
  // `password's`, `비밀번호는`, and `Password?` with its answer right behind.
  const ending =
    /^(?:['\u2019]s\b|[은는이가을를도의란에로]{1,2}(?![가-힣])|["'*]*[ \t]?\?+(?=[ \t]))/u.exec(
      line.slice(at, at + 6),
    );
  if (ending) at += ending[0].length;
  // `client_secret(prod): `
  at +=
    /^[ \t]*\([^()]{1,40}\)(?=[ \t]*(?:[:=]|->))/u.exec(line.slice(at, at + 50))?.[0].length ?? 0;
  for (let step = 0; step < steps; step++) {
    const next = wordAt(line, at);
    if (!next) return;
    const { space, raw, start } = next;
    // `-X` after a value is the next option of a command.
    if (step && /\s--?$/u.test(space)) return;
    const direct = colon || /[:="'\x60\u2018-\u201f]/u.test(space);
    if (direct || /[|(/\\[{<>\u2013\u2014\u2192]|(?:^|\s)-+\s/u.test(space)) {
      pointed = true;
      phrase = 0;
    } else if (/[,;]/u.test(space)) pointed = "comma";
    if (direct) exact = true;
    at = start + raw.length;
    colon = /[:=]$/u.test(raw);
    // `, hunter2,` stands between commas, `, hunter goes on` does not.
    const aimed =
      pointed === "comma"
        ? /^(?:[,.;]|$)/u.test(line.slice(at, at + 1)) || /[.,;]$/u.test(raw)
        : pointed;
    let kind = judge(raw);
    if (/\d/u.test(raw)) {
      const beside = from.password && Boolean(aimed) && exact;
      if (saidOtherwise(line, raw, start, beside)) kind = "kept";
      else if (aimed && (from.password || !from.loose) && (exact || (from.password && !from.loose)))
        kind = judge(ownNumber(line, raw, start, beside), placeOf(line, raw, start, exact));
    } else if (kind === "known" && aimed && exact && from.password && symbolWord(raw, true)) {
      kind = "value";
    }
    const pointedAt = exact;
    if (kind !== "known" && kind !== "other") exact = false;
    if (kind === "marker") {
      seen = true;
      pointed = false;
    } else if (kind === "value") {
      if (tokenWord(raw) || (from.signIn && symbolWord(raw))) pointed = true;
      // `pass on my machine; run 18234`
      else if (from.loose && !aimed && /^\d+$/u.test(bare(raw))) continue;
      else if (!from.password) {
        if (from.loose || !(direct && pointed)) return;
      } else if (plainWord(raw) && !symbolWord(raw, pointedAt) && !korean && !seen) {
        if (phrase > 0) {
          phrase -= 1;
          continue;
        }
        if (!aimed || (from.loose && !direct)) return;
      }
      emit(start, start + valueEnd(raw), direct);
      seen = true;
      pointed = false;
    } else if (kind === "known") {
      const word = bare(raw)
        .toLowerCase()
        .replace(/['\u2019.]/gu, "");
      const points =
        pointing.has(word) ||
        (word === "to" && changed) ||
        (word === "or" && seen) ||
        (word === "eg" && !seen);
      exact = points || (exact && passing.has(word));
      if (points) {
        pointed = true;
        phrase = 0;
      } else if (word === "to") pointed = false;
      else if (changing.has(word)) {
        changed = true;
        pointed = false;
      } else if (within.has(word)) phrase = 5;
      else if (carrying.has(word)) continue;
      else if (thing.has(word)) pointed = false;
      else if (phrase > 0) phrase -= 1;
      else if (!passing.has(word) && !korean && !from.phrase) return;
    } else if (kind === "other") {
      pointed = pointed || korean;
      exact = exact && !/[\uac00-\ud7a3]/u.test(raw);
    } else pointed = false;
    if (/(?<!^\W*(?:e\.g|i\.e))[.!?]$/iu.test(raw) && /^\s/u.test(line.slice(at, at + 1))) return;
  }
}

// `E1023 is the error the password dialog shows` has more words in between than `is my old password`.
const ownWords =
  /(?:is|was|as|isn['\u2019]?t|wasn['\u2019]?t)[ \t]+(?:not[ \t]+)?(?:my|the|our|your|his|her|their|a|an)(?:[ \t]+(?:old|new|current|previous|temporary|default|initial|first|last|same|right|correct|real|actual|admin|root|user|login|account|db|database|wifi|server|staging|production|test))*[ \t]+["'\x60*]*$/iu;

const turnedInto =
  /^(?:으?로(?![가-힣])|(?:를|을)?[ \t]*(?:바꾸|바꿨|바꿔|변경|설정|재설정|정했|맞췄|등록))/u;

const ofThing = /^s?[ \t]*(?:manager|dialog|field|prompt|box|관리|매니저|창|칸|필드|앱)/iu;

/** `X is my password`, `X as the password`, `admin/X (password)`, `X가 비밀번호예요`, `X를 비밀번호로`. */
function lookBack(line: string, from: Label, emit: Emit) {
  const offset = Math.max(0, from.start - 120);
  const before = line.slice(offset, from.start);
  const after = line.slice(from.end, from.end + 12);
  let place: Place = "exact";
  let match =
    /(?<!\S)(\S+)[ \t]+(?:is|was|as|isn['\u2019]?t|wasn['\u2019]?t)[ \t]+(?:not[ \t]+)?(?:my|the|our|your|his|her|their|a|an)(?:[ \t]+[\w-]+){0,3}[ \t]+["'\x60*]*$/iu.exec(
      before,
    );
  if (match && !ownWords.test(before)) place = "near";
  if (!ofThing.test(after)) {
    match ??=
      /(?<!\S)(\S+)[ \t]+as[ \t]+["'\x60*]*$/iu.exec(before) ??
      /(?<!\S)(\S+?)[ \t]*(?:이?라는|이란|같은)[ \t]+["'\x60*]*$/u.exec(before);
  }
  match ??=
    /(?<!\S)(\S+)[ \t]+(?:이거|이게|이건|그거|그게|그건|저게)[ \t]+(?:[가-힣]+[ \t]+)?$/u.exec(
      before,
    ) ??
    (/^s?[ \t]*\)/u.test(after) ? /(?<!\S)(\S+)[ \t]*\([ \t]*$/u.exec(before) : null) ??
    (/^(?:이?(?:에요|예요|야|다|었|였|라고|거든|인데)|입니다|임|인데)/u.test(after)
      ? /(?<!\S)(\S+)[ \t]+(?:[가-힣]+[ \t]+){0,2}$/u.exec(before)
      : null);
  if (!match && /[을를로고][ \t]+(?:\S{1,4}[ \t]+)?["'\x60(]*$/u.test(before)) {
    // `Windows11 로 비번 바꿨는데`, `Windows11 을 비밀번호로`
    place = turnedInto.test(after) ? "exact" : "pointed";
    match =
      /(?<!\S)(\S+)(?:[ \t]+(?:을|를|이?라고|으?로))?[ \t]+(?:(?:새|기존|예전|임시|계정|로그인|관리자|제|내|우리|초기|기본|서버|DB)[ \t]+)?["'\x60(]*$/u.exec(
        before,
      );
  }
  if (!match) return;
  const start = offset + match.index;
  for (const word of match[1]!.matchAll(bracketed)) {
    const own = ownNumber(line, word[0], start + word.index, place === "exact");
    if (judge(own, place) === "value" || (place === "exact" && symbolWord(word[0], true)))
      emit(start + word.index, start + word.index + valueEnd(word[0]));
  }
}

/** `hunter2 로 로그인하면`. A user name goes with it. */
function signedInWith(line: string, from: Label, emit: Emit) {
  const offset = Math.max(0, from.start - 80);
  const match = /(?<!\S)(\S+?)[ \t]*(?:으?로|을|를)[ \t]+$/u.exec(line.slice(offset, from.start));
  if (!match || judge(match[1]!, "pointed") !== "value") return;
  const start = offset + match.index;
  if (tokenWord(match[1]!) || symbolWord(match[1]!)) emit(start, start + valueEnd(match[1]!));
}

const userBefore =
  /(?:user(?:[ _-]?name)?s?|id|login|e?-?mail|account|아이디|계정)["'*]*[ \t]*(?:and|&|\/|,|or|랑|하고)?[ \t]*(?:(?:the|my|our)[ \t]+)?$/iu;
const firstOfTwo =
  /^s?["'*]*[ \t]*(?:(?:is|are|was|were|=|:|-)[ \t]*){1,2}[^\s:/&,]{1,64}[ \t]*(?:and|&|\/|,|:)[ \t]*(?=\S)/iu;

/** `The username and password are admin and 4829`. */
function pairedValue(line: string, from: Label, emit: Emit) {
  if (!userBefore.test(line.slice(Math.max(0, from.start - 30), from.start))) return;
  const first = firstOfTwo.exec(line.slice(from.end, from.end + 90));
  const second = first && wordAt(line, from.end + first[0].length);
  if (second && judge(second.raw, "exact") === "value")
    emit(second.start, second.start + valueEnd(second.raw));
}

/** `id=hunter2` names its value, `Kq7=vT2` and `maple:candle` are one, `localhost:3000` holds none. */
function withoutKey(raw: string, start: number) {
  const key = /^[\p{L}_-]+[:=]+(?=.)/u.exec(raw)?.[0];
  if (!key || judge(raw, "pointed") !== "value" || (!key.includes("_") && judge(key) === "value"))
    return { raw, start };
  return { raw: raw.slice(key.length), start: start + key.length };
}

const copula = /^(?:이에요|예요|입니다|이요|이야|임|요|이다)[.!]?$/u;

/** The only word of a line, without its list mark: `- hunter2`, `> hunter2`, `hunter2 이에요`. */
function loneWord(line: string) {
  if (line.length > 400) return undefined;
  const parts = [...line.matchAll(/\S+/gu)];
  while (parts.length > 1 && /^(?:[>*+•│|#-]+|\d{1,2}[.)])$/u.test(parts[0]![0])) parts.shift();
  while (parts.length > 1 && (/^[│|,;]+$/u.test(parts.at(-1)![0]) || copula.test(parts.at(-1)![0])))
    parts.pop();
  if (parts.length !== 1) return undefined;
  const word = wordAt(line, parts[0]!.index);
  // `signature=` is a name whose value comes later.
  if (/[:=]$/u.test(parts[0]![0])) return undefined;
  const end = parts[0]!.index + parts[0]![0].length;
  if (!word || !/^[^\p{L}\p{N}]*$/u.test(line.slice(word.start + word.raw.length, end)))
    return undefined;
  return withoutKey(word.raw, word.start);
}

const valueKey =
  /(?<![\p{L}\p{N}_])(?:(?:values?|val|값)["'\x60]?[ \t]*[:=]|values?[ \t]+(?:is|was)[ \t]|값[은이][ \t])/giu;
const nameKey = /(?<![\p{L}\p{N}_])(?:name|key|이름)["'\x60]?[ \t]*[:=]/iu;

/** What `value:` names on a line. */
const keyedValues = (line: string) =>
  [...line.matchAll(valueKey)].flatMap(
    (match) => wordAt(line, match.index + match[0].length) ?? [],
  );

const putBefore =
  /(?:^|[^\p{L}\p{N}])(?:typ(?:ed?|es|ing)|enter(?:ed|ing|s)?|put(?:ting)?|past(?:ed?|es|ing)|input|(?<used>tr(?:y|ied|ies|ying)|us(?:ed?|es|ing))|(?<shown>puts|fill(?:s|ed)?|show(?:s|ed|ing)?|display(?:s|ed)?|print(?:s|ed)?|echo(?:es|ed)?|stored as|saved as|reject(?:s|ed|ing)?|accept(?:s|ed)?|refus(?:es|ed)))[ \t]+["'\x60*(]*$/iu;
const putAfter =
  /^["'\x60*)]*[ \t]*(?:(?:을|를|이?라고|으?로)[ \t]+)?(?:넣|입력|쳤|치(?:면|고|니)|적(?:었|으면|고)|타이핑|붙여)/u;

const refused =
  /^["'\x60*)]*(?:[ \t]+(?:is|was|gets|got|isn['\u2019]?t|wasn['\u2019]?t)[ \t]+(?:not[ \t]+|still[ \t]+)?(?:refused|rejected|accepted|denied|wrong|invalid|incorrect)|[ \t]*[은는이가도][ \t]+(?:틀리|틀렸|틀려|틀린|맞는데|맞다|거부))/iu;

/** `typed AB1234`, `test-123 을 넣었더니`. What was used or tried can also be a product. */
function typedAt(line: string, start: number, end: number, named: boolean): Place | undefined {
  const verb = putBefore.exec(line.slice(Math.max(0, start - 24), start))?.groups;
  if (verb?.shown) return named ? "pointed" : undefined;
  if (verb) return verb.used ? "pointed" : "exact";
  if (refused.test(line.slice(end, end + 30))) return "pointed";
  return putAfter.test(line.slice(end, end + 16)) ? "exact" : undefined;
}

/** `I typed AB1234 into`, `'IT2024!')`: a value that only its place gives away. */
function enteredWord(line: string, raw: string, start: number, named: boolean) {
  const end = start + raw.length;
  const after = line.slice(end, end + 16);
  const quoted = /["'\x60]/u.test(line[start - 1] ?? "") && /^["'\x60]/u.test(after);
  // On the line of the label a long bare number is a PIN or a birthday.
  const own = ownNumber(line, raw, start, false);
  if (/^\d{6,}$/u.test(bare(raw)) && (named || quoted) && judge(own) === "value") return true;
  // `works again on iPhone15!`: behind the last word one `!` can also end the sentence.
  const ends = !after && !quoted && /^[^!]+!$/u.test(raw);
  const symbol = ownSymbol(raw, after) || (/[!@#$^&]$/u.test(raw) && (quoted || !after));
  if (symbol && (after || line.trim().length < 40)) {
    if (judge(ends ? raw.slice(0, -1) : raw, ends ? "pointed" : "exact") === "value") return true;
  }
  const place = typedAt(line, start, end, named);
  if (place) return judge(raw, place) === "value";
  // `the same as for the router: 4829`
  const last = named && !after && /[:=][ \t]*$/u.test(line.slice(Math.max(0, start - 4), start));
  return (quoted || last) && judge(raw, "pointed") === "value";
}

/** `typed maplecandle`, not `type 'LoginForm'`. */
const typedLetters = (line: string, raw: string, start: number) =>
  !/[a-z][A-Z]/u.test(raw) &&
  (judge(raw) === "value" || symbolWord(raw, true)) &&
  typedAt(line, start, start + raw.length, false) === "exact";

/** `password `, `비밀번호를 `, `비밀번호 칸에 `, `password (staging) `, `password for staging `. */
const besideLabel =
  /(?:password|passwd|pwd?|pin|비밀번호|비번|암호|패스워드)(?:[ \t]*(?:\([^()]{1,16}\)|(?:(?:입력|확인)[ \t]?)?[칸란]|번호)|[ \t]+for[ \t]+(?:(?:the|my|our)[ \t]+)?(?!(?:the|my|our|an?)\b)\w{1,16})?(?:으로|에다|[은는이가을를에로의])?[ \t]*$/iu;

/** `named`: the label is on this very line. `awaited`: it ends the line above. */
function maskLine(line: string, named: boolean, awaited: boolean, emit: Emit) {
  for (const word of line.matchAll(bracketed)) {
    const { raw: value, start } = withoutKey(word[0], word.index);
    const aimed = named && besideLabel.test(line.slice(Math.max(0, start - 40), start));
    if (/\d/u.test(value) && saidOtherwise(line, value, start, aimed)) continue;
    if (
      mixedWord(value, named ? "beside" : "near") ||
      jumpyWord(value) ||
      (/\d/u.test(value)
        ? enteredWord(line, value, start, named) ||
          (aimed &&
            judge(ownNumber(line, value, start, true), placeOf(line, value, start, true)) ===
              "value")
        : typedLetters(line, value, start))
    )
      emit(start, start + valueEnd(value), start > word.index);
  }
  for (const word of keyedValues(line)) {
    const own = ownNumber(line, word.raw, word.start, named || awaited);
    if (judge(own, named || awaited ? "exact" : "pointed") === "value")
      emit(word.start, word.start + valueEnd(word.raw), true);
  }
}

// Model names, shortcuts, versions, spans and error numbers are built from plain parts:
// `claude-opus-5-6`, `Ctrl+Shift+F12`, `v0.7.9-beta2`, `5-hour`, `E1023`.
const plainPart =
  /^(?:(?:[a-z]+|[A-Z]+|[A-Z][a-z]+)\d{0,2}|\d{1,3}[a-zA-Z%]{0,2}|20\d{6}|0x[\da-fA-F]{1,8})$/u;

// `items[0`, `onKeyDown(13`, `limit(200k`
const callOrIndex = /^[a-z_$][a-z_$.]*[([][\d.]{1,6}[a-z]{0,2}$/iu;

function randomWord(raw: string) {
  // A path filter can have taken the end of a value.
  if (/[a-z\d][@#$%^&*!]<path>/iu.test(raw)) return true;
  // The final pass drops a marked continuation. Keep a single placeholder for the value.
  if (/^\u00ad[\w.+/=-]*$/u.test(raw)) return false;
  const word = raw.replace(/[\uac00-\ud7a3.:!?]+$/u, "");
  if (!/\d/u.test(word) || !/[a-z]/iu.test(word) || errorNumber.test(word)) return false;
  if (keptShape(word) || product(word) || callOrIndex.test(word)) return false;
  return !word.split(/[-+._/:]/u).every((part) => part === "" || plainPart.test(part));
}

interface Table {
  readonly mark: string | undefined;
  readonly width: number;
  readonly columns: readonly { readonly index: number; readonly password: boolean }[];
  /** The same for every row, when dashes under the header show where each column starts. */
  readonly cells: readonly Cell[];
}

interface Cell {
  readonly start: number;
  readonly end: number;
}

/** The line of dashes under a table's header. */
export const ruleLine = /^[\s|+:=\u00ad\u2500-\u257f-]+$/u;

function cells(line: string, mark: string) {
  let start = 0;
  return line.split(mark).map((text) => {
    const cell = { start, end: start + text.length };
    start = cell.end + mark.length;
    return cell;
  });
}

/** `user      password` over `admin     hunter2`, held together by spaces alone. */
const alignedUnder = (line: string, next: string, found: readonly Label[]) =>
  /^\S+(?: \S+)?(?: {2,}\S+(?: \S+)?)+[ \t]*$/u.test(line) &&
  found.some(
    ({ start }) =>
      /\S/u.test(next[start] ?? "") && (!start || next.slice(start - 2, start) === "  "),
  );

/** Cells and labels both come in order, so one pass finds which label stands in which cell. */
function tableUnder(line: string, next: string | undefined, found: readonly Label[]) {
  if (!next?.trim() || !found.length) return undefined;
  const dashes = /^[ \t]*-{2,}(?:[ \t]+-{2,})+[ \t]*$/u.test(next);
  if (dashes || alignedUnder(line, next, found)) {
    const cell = dashes ? next.matchAll(/-+/gu) : line.matchAll(/\S+(?: \S+)*/gu);
    const starts = [...cell].map(({ index }) => index);
    const row = starts.map((start, i) => ({ start, end: starts[i + 1] ?? Infinity }));
    let index = 0;
    let taken = -1;
    const columns = found.flatMap(({ start, password }) => {
      while (row[index]!.end <= start) index += 1;
      if (index === taken || row[index]!.start > start) return [];
      taken = index;
      return [{ index, password }];
    });
    return { mark: undefined, width: row.length, columns, cells: row } satisfies Table;
  }
  for (const mark of ["|", "\u2502", "\t", ",", ";"]) {
    if (!line.includes(mark)) continue;
    const head = cells(line, mark);
    if (mark === "," || mark === ";") {
      if (head.length !== cells(next, mark).length) continue;
      if (head.some(({ start, end }) => line.slice(start, end).trim().split(/\s+/u).length > 2))
        continue;
    } else if (!next.includes(mark) && !ruleLine.test(next)) continue;
    let nth = 0;
    const columns = head.flatMap(({ start, end }, index) => {
      while (nth < found.length && found[nth]!.start < start) nth += 1;
      const one = found[nth];
      return one && one.end <= end && end - start < 60 ? [{ index, password: one.password }] : [];
    });
    if (columns.length) return { mark, width: head.length, columns, cells: [] } satisfies Table;
  }
  return undefined;
}

function maskRow(line: string, table: Table, emit: Emit) {
  const row = table.mark ? cells(line, table.mark) : table.cells;
  // An unquoted comma or two in the value, or a cell too many, make the row longer than its header.
  const extra = table.mark ? Math.min(3, Math.max(0, row.length - table.width)) : 0;
  for (const { index, password } of table.columns) {
    const cell = row[index];
    const last = row[index + extra];
    // The other columns stand further right still.
    if (!cell || !last || cell.start >= line.length) return;
    const text = line.slice(cell.start, last.end);
    const words = /^\s*[^\s"']+\s*$/u.test(text)
      ? text.matchAll(/\S+/gu)
      : text.matchAll(bracketed);
    for (const word of words) {
      if (judge(word[0], password ? "exact" : "near") !== "value") continue;
      if (!password && !tokenWord(word[0])) continue;
      const start = cell.start + word.index;
      emit(start, start + valueEnd(word[0]));
    }
  }
}

/** On the line above its label: `hunter2` alone, `value: hunter2`, `I typed hunter2 and pressed Enter.` */
function wordsAbove(line: string, below: string) {
  if (line.length > 400) return [];
  const lone = loneWord(line);
  if (lone) return judge(lone.raw, "pointed") === "value" ? [lone] : [];
  const keyed = nameKey.test(below)
    ? keyedValues(line).filter(({ raw }) => judge(raw, "exact") === "value")
    : [];
  const typed = [...line.matchAll(bracketed)]
    .map(({ 0: raw, index: start }) => ({ raw, start }))
    .filter(({ raw, start }) => {
      const place = typedAt(line, start, start + raw.length, false);
      return place !== undefined && judge(raw, place) === "value";
    });
  return [...keyed, ...typed];
}

/** Stands for a line that another rule removed, so that a table goes on past it. */
export const dropped = "\u00ad";
const followingLines = 5;
const answerLines = 12;

/** `value`: a short reply is the secret itself. `token`: one was only mentioned before. */
export type Asked = "value" | "token" | undefined;

/**
 * What the end of a line says about the next one. `line`: `client_secret:`, so every word of it can
 * be the value. `word`: `Password`, `The password is`. `mixed`: `sid=`, `session token`.
 */
type Awaited = "line" | "word" | "mixed" | undefined;

function awaits(line: string, found: readonly Label[], before: Awaited): Awaited {
  const last = found.at(-1);
  const rest = last && line.slice(last.end, last.end + 16);
  // `Basic` alone only says how to read the value that follows, and `(for staging)` which one it is.
  if (before && /(?:^|[^a-z])(?:basic|digest|bearer)["'\s]*$|^\s*\([^()]*\)\s*$/iu.test(line))
    return before;
  // `Password for the staging box:`
  if (last?.password && ownValue.test(line.slice(last.end, last.end + 48))) return "line";
  if (/[:=]["'*\s\\]*$/u.test(line)) {
    const named = rest !== undefined && /^s?["'*)\s]*[:=]["'*\s\\]*$/u.test(rest);
    return named || before || sessionName.test(line) ? "line" : "mixed";
  }
  if (last?.password && /^["'*\s]*(?:(?:is|was|[은는이가])["'*\s]*)?$/u.test(rest!)) return "word";
  return rest !== undefined && /^s?["'*\s]*$/u.test(rest) ? "mixed" : undefined;
}

const ownValue = /^[ \t]+(?:for|of|to|on|at|in)[ \t][^.!?:]{1,40}:[ \t]*$/iu;

const sessionName =
  /(?:auth[a-z]*|cookie|session[ _-]?(?:id)?|sid|signature|csrf\w*)["']?[ \t]*[:=]\s*$/iu;

function secretRanges(text: string, asked: Asked) {
  const ranges: Range[] = [];
  const lines = text.split("\n");
  let offset = 0;
  let password = asked === "value" ? answerLines : 0;
  let token = asked ? followingLines : 0;
  let answer = asked !== undefined;
  let awaited: Awaited = asked === "value" ? "word" : undefined;
  let table: Table | undefined;
  let above: { readonly line: string; readonly base: number } | undefined;
  for (const [i, line] of lines.entries()) {
    const base = offset;
    offset += line.length + 1;
    if (line === dropped) continue;
    if (!line.trim()) {
      table = undefined;
      continue;
    }
    const emit: Emit = (start, end, direct = false) =>
      ranges.push({ start: base + start, end: base + end, direct });
    const found = labelsIn(line);
    const named = found.some((one) => one.password);
    if (table && (table.mark === undefined || line.includes(table.mark) || ruleLine.test(line)))
      maskRow(line, table, emit);
    else table = tableUnder(line, lines[i + 1], found);
    let reached = 0;
    for (const [n, one] of found.entries()) {
      const next = found[n + 1];
      // Many labels a few words apart are a line that repeats itself. There a value stands right
      // behind its label, and looking further from each would read the same words again and again.
      const crowded = n >= 8 && (n + 1) * 40 > one.start;
      // A label inside a value that is gone already has nothing more to say, nor has a repeated one.
      const repeated = one.password && next?.password && !line.slice(one.end, next.start).trim();
      if (one.start >= reached && !repeated)
        walk(
          line,
          one,
          (start, end, direct) => {
            reached = end;
            emit(start, end, direct);
          },
          crowded ? 4 : 16,
        );
      if (one.signIn) signedInWith(line, one, emit);
      if (!one.password || crowded) continue;
      lookBack(line, one, emit);
      pairedValue(line, one, emit);
    }
    const lone = found.length || table ? undefined : loneWord(line);
    const isValue = (place: Place) => lone !== undefined && judge(lone.raw, place) === "value";
    if (named && above) {
      for (const { raw, start } of wordsAbove(above.line, line)) {
        const from = above.base + start;
        ranges.push({ start: from, end: from + valueEnd(raw), direct: false });
      }
    }
    above = found.length || table ? undefined : { line, base };
    if (named || password > 0) {
      // A number in the answer is as good as one beside the label.
      const exact = awaited === "line" || awaited === "word";
      maskLine(line, named || asked === "value", exact, emit);
      if (lone && (isValue(exact ? "exact" : "pointed") || (exact && symbolWord(lone.raw, true))))
        emit(lone.start, lone.start + valueEnd(lone.raw), exact);
    }
    // `토큰 값은x7Kq…` and a pairing code on one line: read as a token's line as well.
    if (named || password > 0 ? found.some((one) => !one.password) : found.length || token > 0) {
      for (const word of line.matchAll(bracketed)) {
        if (word[0].length < 6 || !randomWord(word[0])) continue;
        if (saidOtherwise(line, word[0], word.index)) continue;
        // `Auth:2mz6(vpfpjqff` goes on behind its bracket.
        const { raw, start } = withoutKey(wordAt(line, word.index)!.raw, word.index);
        emit(start, start + valueEnd(raw));
      }
      if (lone && isValue("near") && tokenWord(lone.raw))
        emit(lone.start, lone.start + valueEnd(lone.raw));
    }
    const follows = awaited && awaited !== "word" && (password > 0 || token > 0);
    if (
      (answer || follows) &&
      line.length <= 400 &&
      line.trim().split(/\s+/u, 10).length <= (awaited === "line" ? 9 : 6)
    ) {
      const every = awaited === "line" || (answer && asked === "value");
      for (const word of line.matchAll(bracketed)) {
        const { raw, start } = withoutKey(word[0], word.index);
        // The first word of an answer stands where the password was asked for.
        const first = answer && asked === "value" && !line.slice(0, start).trim();
        const value =
          judge(ownNumber(line, raw, start, first), "pointed") === "value" ||
          (asked === "value" && symbolWord(raw, true));
        if (!value || saidOtherwise(line, raw, start, first)) continue;
        if (every || tokenWord(raw)) emit(start, start + valueEnd(raw), Boolean(follows));
      }
    }
    awaited = awaits(line, found, awaited);
    answer = false;
    password = Math.max(named ? followingLines : 0, password - 1);
    token = found.length ? followingLines : Math.max(0, token - 1);
  }
  judged.clear();
  return ranges;
}

export function maskSecrets(text: string, asked: Asked) {
  const ranges = secretRanges(text, asked).sort((a, b) => a.start - b.start || b.end - a.end);
  let from = 0;
  let masked = "";
  for (const { start, end } of ranges) {
    if (start >= from) masked += text.slice(from, start) + "<secret>";
    from = Math.max(from, end);
  }
  return masked + text.slice(from);
}

const asking =
  /[?？]|\b(?:send|give|tell|share|paste|enter|provide|need)\b|알려|보내|입력|주세요|필요/iu;

/** `around` are the texts that can say what this one holds. */
export function asksForSecret(text: string, around: readonly string[]): Asked {
  if (onlyValue(text)) return "value";
  let asked: Asked;
  for (const one of around) {
    const lines = one.split("\n").filter((line) => line.trim());
    for (const [i, line] of lines.entries()) {
      if (i < lines.length - followingLines && !/[?？]/u.test(line)) continue;
      const found = labelsIn(line);
      if (found.some((is) => is.password || (!is.loose && !is.signIn && asking.test(line))))
        return "value";
      if (found.length) asked = "token";
    }
  }
  return asked;
}

/** `Kq7vT2mX` as a whole message: it answers something, whether or not that said password. */
function onlyValue(text: string) {
  const line = text.trim();
  const word = line.length <= 128 && !/[\s\u00ad]/u.test(line) ? loneWord(line)?.raw : undefined;
  if (word === undefined || /^#\d/u.test(word)) return false;
  const odd = /\d{4}|\d[^\d]*[a-z]|[a-z][^\d]*\d/iu.test(word) || symbolWord(word);
  return odd && judge(word, "pointed") === "value";
}

/** Values seen beside a label, by the letters and digits they start with. */
export type KnownSecrets = Map<string, { readonly values: Set<string>; lengths: number[] }>;

export function learnSecrets(known: KnownSecrets, text: string, asked: Asked) {
  for (const { start, end, direct } of secretRanges(text, asked)) {
    const value = text
      .slice(start, end)
      .replace(/^[^a-z\d]+|[^a-z\d]+$/giu, "")
      .toLowerCase();
    if (value.length < 6 || (!direct && /^\p{L}+$/u.test(value))) continue;
    const first = /^[a-z\d]+/u.exec(value)![0];
    const group = known.get(first) ?? { values: new Set<string>(), lengths: [] };
    known.set(first, group);
    group.values.add(value);
    if (!group.lengths.includes(value.length)) {
      group.lengths.push(value.length);
      group.lengths.sort((a, b) => b - a);
    }
  }
}

export function maskKnown(text: string, ...sets: readonly KnownSecrets[]) {
  if (sets.every((known) => known.size === 0)) return text;
  const runs = /[a-z\d]+/giu;
  let from = 0;
  let masked = "";
  for (let run = runs.exec(text); run; run = runs.exec(text)) {
    // The rest of a wrapped key, which goes without a placeholder of its own.
    if (text[run.index - 1] === "\u00ad") continue;
    const first = run[0].toLowerCase();
    for (const known of sets) {
      const group = known.get(first);
      const length = group?.lengths.find((size) => {
        const end = run.index + size;
        return (
          group.values.has(text.slice(run.index, end).toLowerCase()) &&
          !/[a-z\d]/iu.test(text[end] ?? "")
        );
      });
      if (length === undefined) continue;
      masked += text.slice(from, run.index) + "<secret>";
      from = run.index + length;
      const value = text.slice(run.index, from);
      while (/[!@#$%^&*]/u.test(text[from] ?? "")) from += 1;
      if (/[a-z]/iu.test(value) && /\d/u.test(value))
        while (/[\uac00-\ud7a3]/u.test(text[from] ?? "")) from += 1;
      runs.lastIndex = from;
      break;
    }
  }
  return masked + text.slice(from);
}

/** For each bracket, the line that closes it. One pass, so many brackets cost no more than few. */
export function closingLines(text: string) {
  const closing = new Map<number, number>();
  const open: { readonly close: string; readonly at: number }[] = [];
  const waiting = new Map<string, number>();
  const pairs: Record<string, string> = { "(": ")", "[": "]", "{": "}" };
  let line = 0;
  let quoted = false;
  for (let at = 0; at < text.length; at++) {
    const mark = text[at]!;
    if (mark === "\n") {
      line += 1;
      quoted = false;
    } else if (mark === '"' && text[at - 1] !== "\\") quoted = !quoted;
    else if (quoted) continue;
    else if (pairs[mark]) {
      open.push({ close: pairs[mark], at });
      waiting.set(pairs[mark], (waiting.get(pairs[mark]) ?? 0) + 1);
    } else if (waiting.get(mark)) {
      for (let top = open.pop(); top; top = open.pop()) {
        waiting.set(top.close, waiting.get(top.close)! - 1);
        if (top.close !== mark) continue;
        closing.set(top.at, line);
        break;
      }
    }
  }
  return closing;
}

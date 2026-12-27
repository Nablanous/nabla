/**
 * Turns text written for logs (exit codes, signals, HTTP statuses, exception names, stacks, ids)
 * into a sentence for people. `frontend/src/lib/plainText.js` is its twin for the Nabla shell;
 * `tests/surface/test_plain_text_logic.py` runs both on the same samples.
 */

export const PLAIN_FALLBACK = "Something went wrong.";
const STOPPED = "It stopped before it finished.";
/** Logs can be megabytes; what went wrong is at the top. */
const READ_CHARS = 2_000;
const LINE_CHARS = 100;

const ID = "[\\da-f]{8}-(?:[\\da-f]{4}-){3}[\\da-f]{12}|[\\da-f]{32,}";

/** The time, level and module a program writes before each line it logs. */
const LOG_HEAD = /^\d{4}-\d\d-\d\d[T ]\S+\s+(?:ERROR|FATAL|INFO|WARN(?:ING)?)\s+(?:[\w:.-]+:\s+)?/;
/** The part of the engine that wrote the line, or the status it got: "pty: ", "api error: ", "HTTP 400: ". */
const TAG =
  /^(?:(?:acp|adapter|antigravity|api|claude|codex|[Ee]rror|external_cli|fatal|grok|kimi|mcp|pty)(?: error)?:|(?:api|HTTP) [1-5]\d{2}(?::| ·))\s+/;

const TECHNICAL: ReadonlyArray<RegExp> = [
  LOG_HEAD,
  TAG,
  // Exit codes, signals, streams and process ids.
  /\bexit(?:ed|s)?\s+(?:with\s+)?(?:(?:code|status)\b|-?\d)/i,
  /\bexited\s*\(/i,
  /\b(?:error|return|status)\s+code\b|\(code:?\s*-?\d+\)|\bcode=-?\d|\bnon-?zero status\b/i,
  /\bSIG(?:ABRT|BUS|FPE|HUP|ILL|INT|KILL|PIPE|QUIT|SEGV|TERM|TRAP|USR[12])\b/,
  /\b(?:by|with|on)\s+signal\b|\bsignal\s*[:=]/i,
  /\bstd(?:err|out|in)\b/i,
  /\bpid\W{0,2}\d/i,
  // HTTP statuses and what browsers say when a request never arrived.
  /\bHTTP(?:\/[\d.]+)?\W{0,2}(?:status\W{0,2})?[1-5]\d{2}\b/i,
  /\bstatus\W{1,3}[1-5]\d{2}\b/i,
  /\b(?:internal server error|bad gateway|gateway time-?out|unprocessable (?:entity|content))\b/i,
  /^(?:failed to fetch|load failed|fetch failed|network request failed|the network connection was lost)\.?$/i,
  /\bsocket (?:closed|hang ?up|is not connected)\b/i,
  /^(?:bad request|unauthorized|authentication required|forbidden|not found|gone|conflict|method not allowed|request timeout|(?:payload|request entity) too large|too many requests|not implemented|service unavailable)\.?$/i,
  // Exception names, stacks and system error names.
  /\b[A-Z]\w*(?:Error|Exception|Defect)\b/,
  /\btraceback\b|\bstack ?trace\b|\berrno\b|\bos error \d|\bWinError\b/i,
  /\bat\s+\S.{0,300}:\d+:\d+|\bline \d+, in\b/,
  /\bE(?:ACCES|ADDRINUSE|AI_AGAIN|BUSY|CONNABORTED|CONNREFUSED|CONNRESET|EXIST|HOSTUNREACH|ISDIR|MFILE|NETUNREACH|NOENT|NOMEM|NOSPC|NOTDIR|NOTEMPTY|NOTFOUND|PERM|PIPE|ROFS|TIMEDOUT|TIMEOUT)\b/,
  // What the engine calls things.
  /\b(?:api connection|parse) failed\b|^empty response$|\bstream ended without\b|\bno final message\b/i,
  /\berror event\b|\bstop reason\b|\bmax_tokens\b|\bfibers interrupted\b|\(\w+=[^()\s]*\)/i,
  /^(?:timeout|[a-z]+(?:_[a-z]+)+)(?::\s*[a-z_]+)?$/,
  // Values and code that leaked into a sentence.
  /\b(?:undefined|null|NaN)\b|\[object \w+\]/,
  /\bdynamically imported module\b|\bimporting a module script failed\b/i,
  /\bis not (?:a function|iterable|a constructor|callable|subscriptable)\b|\bhas no attribute\b/i,
  /\bunexpected (?:token|end of (?:json )?input)\b|\bJSON at position \d/i,
  /^\s*[[{]\s*["{[]|\{\s*"[^"]*"\s*:/,
  /\bfailed in [A-Za-z][\w.$-]*\s*[(:]/,
  new RegExp(`\\b(?:${ID})\\b`, "i"),
];

/** What a known failure means. The first match wins. */
const CAUSES: ReadonlyArray<{ readonly when: RegExp; readonly say: string }> = [
  { when: /\bexited(?: with)?(?: (?:code|status))?\W{1,2}0\b/i, say: "It finished." },
  {
    when: /\bENOSPC\b|\bno space left\b/i,
    say: "This disk is full.",
  },
  {
    when: /\b(?:EACCES|EPERM|EROFS)\b|\bpermission denied\b|\baccess is denied\b/i,
    say: "Nabla is not allowed to use that file or folder.",
  },
  {
    when: /\bENOENT\b|\bno such file\b|\bcommand not found\b|\bis not recognized as\b/i,
    say: "A file or program it needs is missing.",
  },
  {
    when: /\bEADDRINUSE\b|\baddress already in use\b/i,
    say: "Another program is already using that address.",
  },
  {
    when: /\bimported module\b|\bmodule script\b/i,
    say: "Part of Nabla could not be loaded.",
  },
  {
    when: /\bETIME(?:D)?OUT\b|\btimed? ?out\b|\b(?:HTTP|status)\W{0,3}(?:408|504)\b/i,
    say: "This took too long.",
  },
  { when: /\b(?:incorrect|invalid) (?:x-)?api.?key\b/i, say: "Check the API key." },
  {
    when: /\b(?:HTTP|status(?: code)?)\W{0,3}401\b|\bunauthori[sz]ed\b|\bunauthenticated\b|\bauthentication[ _](?:failed|required)\b/i,
    say: "Sign in again.",
  },
  {
    when: /\b(?:HTTP|status(?: code)?)\W{0,3}403\b|\bforbidden\b/i,
    say: "You do not have access.",
  },
  {
    when: /\b(?:HTTP|status(?: code)?)\W{0,3}(?:404|410)\b|\bnot found\b|^gone\b/i,
    say: "Not found.",
  },
  { when: /^needs_cost_approval\b/, say: "It needs a cost approval." },
  { when: /^cost_bound_unavailable\b/, say: "Nabla cannot cap what this would cost." },
  { when: /\bquota\b/i, say: "The usage limit is reached." },
  {
    when: /\b(?:HTTP|status(?: code)?)\W{0,3}429\b|\btoo many requests\b|\brate.?limit/i,
    say: "Too many requests.",
  },
  {
    when: /\bE(?:AI_AGAIN|CONN\w+|HOSTUNREACH|NETUNREACH|NOTFOUND|PIPE)\b|\bfetch\b|\bnetwork|socket|\bcould not resolve host\b|\bconnection (?:closed|failed|lost|refused|reset)\b/i,
    say: "Could not connect.",
  },
  {
    when: /\b(?:HTTP|status(?: code)?)\W{0,3}5\d{2}\b|\binternal server error\b|\bbad gateway\b|\bservice unavailable\b|\boverloaded\b/i,
    say: "The service had a problem.",
  },
  { when: /\bmax_tokens\b/, say: "The answer was cut off." },
  {
    when: /\bempty (?:response|screen)\b|\bstream ended\b|\bno final message\b/i,
    say: "No answer came back.",
  },
  {
    when: /\bexit|\bSIG[A-Z]|\bsignal\b|\bkilled\b|\binterrupted\b|\bstop reason\b/i,
    say: STOPPED,
  },
  {
    when: /\bJSON\b|\bparse failed\b|\bunexpected (?:token|end)\b/i,
    say: "The answer could not be read.",
  },
];

/** Upstream's Settings pages, under the names of the places that hold them in Nabla. */
const PLACES: Readonly<Record<string, string>> = {
  environments: "Settings › Computers",
  providers: "Agent Hub",
  "sharing & access": "Settings › Computers",
  "source control": "Settings › Projects & Git",
  worktrees: "Settings › Projects & Git",
};
const PLACE =
  /\bSettings (?:→|>|›) (environments|providers|sharing & access|source control|worktrees)\b/gi;

const PREFIX =
  /^(?:(?:uncaught|unhandled)\s+)?(?:\w*(?:Error|Exception)|fatal|remote|[A-Z]+\d+)(?:\s*\[\w+\])?:\s+/i;
const WRAPPER = /^[A-Z][\w ]{2,40}? failed in [\w.$-]+(?:\s*\([^)]*\))?:\s*/;
const GROUP = /\s*(?:\([^()]*\)|\[[^[\]]*\]|"[^"]*"|`[^`]*`|(?<=^|\s)'[^']*'(?=$|[\s.,:;]))/g;
/** A path or a status in brackets. */
const NOISE_GROUP = /^\s*[([](?:.*[\\/]|[1-5]\d{2}\)$)/;
const BARE_ID = new RegExp(`\\s*\\b(?:${ID})\\b`, "gi");
const CODE_NOUN =
  /\s*\(?\b(?:with\s+|and\s+)?(?:an?\s+)?(?:exit|return|status|error)\s+(?:code|status)\s*[:=]?\s*-?\d+\)?/gi;
/** "Claude Code process exited with code 1" is about Claude Code. */
const CODE_VERB =
  /(?:(?<=\S\s)(?<!\b(?:an?|the|this)\s)(?:app server(?: process)?|process)\s+)?\bexited(?:\s+with)?(?:\s+(?:code|status))?\s*[:=]?\s*\(?(-?\d+)\)?/gi;

export function isTechnicalText(text: string): boolean {
  const head = text.slice(0, READ_CHARS);
  return TECHNICAL.some((pattern) => pattern.test(head));
}

const reads = (text: string) =>
  text.split(/\s+/).filter((word) => /[A-Za-z]{2}/.test(word)).length > 2 && !isTechnicalText(text);

function withoutMarks(text: string): string {
  let line = (text.slice(0, READ_CHARS).split(/\r?\n/, 1)[0] ?? "")
    .replace(LOG_HEAD, "")
    .replace(TAG, "");
  while (PREFIX.test(line) || WRAPPER.test(line)) {
    line = line.replace(PREFIX, "").replace(WRAPPER, "");
  }
  return line
    .replace(CODE_NOUN, "")
    .replace(CODE_VERB, (_, code: string) => (Number(code) === 0 ? "finished" : "stopped"))
    .replace(GROUP, (group) => (isTechnicalText(group) || NOISE_GROUP.test(group) ? "" : group))
    .replace(BARE_ID, "")
    .replace(/[\s:]+(?:error|fatal):.*$/i, "")
    .replace(/\s+/g, " ")
    .replace(/\s+([.,:;])(?=\s|$)/g, "$1")
    .replace(/^[\s.,:;-]+|[\s,:;-]+$/g, "");
}

/** Providers answer with JSON that holds the sentence they wrote for people. */
function nestedMessage(text: string): string {
  const start = text.indexOf("{");
  if (start < 0) return "";
  try {
    const value: unknown = JSON.parse(text.slice(start));
    const inner =
      typeof value === "object" && value !== null && "error" in value ? value.error : value;
    return typeof inner === "object" &&
      inner !== null &&
      "message" in inner &&
      typeof inner.message === "string"
      ? inner.message
      : "";
  } catch {
    return "";
  }
}

/** A sentence that sends people to one of upstream's Settings pages names Nabla's place instead. */
export function withNablaPlaces(text: string): string {
  return text.replace(PLACE, (place, page: string) => PLACES[page.toLowerCase()] ?? place);
}

export function plainErrorText(text: string, fallback?: string): string {
  return withNablaPlaces(sentenceOf(text, fallback));
}

function sentenceOf(text: string, fallback?: string): string {
  const trimmed = text.trim().replace(/^api (?=[1-5]\d{2}:)/, "HTTP ");
  if (!isTechnicalText(trimmed)) return text;
  const inner = nestedMessage(trimmed);
  if (/\S\s+\S/.test(inner) && !isTechnicalText(inner)) return inner;
  const line = withoutMarks(inner || trimmed);
  const part = reads(line) ? line : (line.split(/:\s+|;\s+|\s[-—]\s+|\.\s+/, 1)[0] ?? "");
  const cause = CAUSES.find(({ when }) => when.test(trimmed.slice(0, READ_CHARS)))?.say;
  if (!reads(part))
    return cause === STOPPED ? (fallback ?? cause) : (cause ?? fallback ?? PLAIN_FALLBACK);
  const start = part.replace(/^[a-z](?=[a-z]*[\s,])/, (letter) => letter.toUpperCase());
  const said = /[.!?]$/.test(part) ? start : `${start}.`;
  return cause === undefined || cause === STOPPED || part === line ? said : `${said} ${cause}`;
}

/** All a failure shows until someone opens its details: the message when short, or its first sentence. */
export function plainErrorLine(text: string, fallback?: string): string {
  const said = plainErrorText(text, fallback).replace(/\s+/g, " ").trim();
  if (said.length <= LINE_CHARS) return said;
  return /^.+?[.!?](?=\s+[A-Z])/.exec(said)?.[0] ?? said;
}

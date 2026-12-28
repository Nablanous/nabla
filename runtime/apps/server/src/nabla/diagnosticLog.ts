import { redactProviderFailureText } from "@nabla-engine/provider-core/server/failure";
import * as Cause from "effect/Cause";

const PEM_BEGIN_PATTERN = /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----/u;
const PEM_END_PATTERN = /-----END [A-Z0-9 ]*PRIVATE KEY-----/u;
const PEM_PRIVATE_KEY_PATTERN =
  /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)/gu;

const EXTRA_TOKEN_PATTERN =
  /\b(?:gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|nck_[A-Za-z0-9_-]{12,}|niv_[A-Za-z0-9_-]{12,}|(?:nsec|ncryptsec)1[02-9ac-hj-np-z]{20,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b/gu;

const AUTH_SCHEME_PATTERN = /\b(Bearer|Basic|Digest|Token)\s+[A-Za-z0-9._~+/=-]+/giu;
const URL_CRED_OR_SECRET_PARAM_PATTERN =
  /\bhttps?:\/\/(?:[^\s/@][^\s/@:]*:[^\s/@]+@|[^\s<>"']*[?&](?:x-(?:amz|goog)-(?:signature|security-token|credential|token)|(?:access|refresh|auth|id|session)[_-]?token|api[_-]?key|client[_-]?secret|signature|sig|token|secret|password|passwd|auth|key|session(?:[_-]?id)?|sid)=)/iu;
// The part of a name before its sensitive word is read from the first character of the name only.
// Read again from each dot, a long row of dots (a progress bar) took time by the square of its
// length and held up the whole server. A name without such a part also starts after a dot (`req.sid`).
const KEY_HEAD = String.raw`(?<![\w.-])[\w.-]*`;
const KEY_START = String.raw`(?<![\w-])`;
const SENSITIVE_KEY_CORE = String.raw`(?:${KEY_HEAD}(?:set-)?cookies?|${KEY_HEAD}session(?:[_-]?ids?|[_-]?tokens?)?|(?:${KEY_HEAD}[_-]|${KEY_START})sid|${KEY_START}csrf[_-]?tokens?|${KEY_START}authorization|(?:${KEY_HEAD}[_-]|${KEY_START})auth|${KEY_HEAD}(?:tokens?|secrets?|passwords?|passwd|(?:api|private|signing|access|secret)[_-]?keys?|credentials?|signatures?)(?:[_-]?\d+)?)`;
const SENSITIVE_JSON_CONTAINER_START = new RegExp(
  String.raw`(?:\\?["']${SENSITIVE_KEY_CORE}\\?["']|(?<![\w-])${SENSITIVE_KEY_CORE})\s*[:=]\s*[\[{]`,
  "giu",
);
const SENSITIVE_ESCAPED_JSON_SCALAR_START = new RegExp(
  String.raw`\\?["']${SENSITIVE_KEY_CORE}\\?["']\s*[:=]\s*\\["']`,
  "giu",
);
const SENSITIVE_JSON_DOUBLE_PATTERN = new RegExp(
  String.raw`(\\?["']${SENSITIVE_KEY_CORE}\\?["']\s*[:=]\s*")((?:\\[\s\S]|[^"\\])*\\?)("|$)`,
  "giu",
);
const SENSITIVE_JSON_SINGLE_PATTERN = new RegExp(
  String.raw`(\\?["']${SENSITIVE_KEY_CORE}\\?["']\s*[:=]\s*')((?:\\[\s\S]|[^'\\])*\\?)('|$)`,
  "giu",
);
const SENSITIVE_JSON_UNQUOTED_SCALAR_PATTERN = new RegExp(
  String.raw`(\\?["']${SENSITIVE_KEY_CORE}\\?["']\s*[:=]\s*)(?!\\["']|["'\[{])(?!\[REDACTED\]|<redacted>)[^\s;,}\]\r\n]+`,
  "giu",
);
const SENSITIVE_PENDING_VALUE_END_PATTERN = new RegExp(
  String.raw`(?:\\?["']${SENSITIVE_KEY_CORE}\\?["']|(?<![\w-])${SENSITIVE_KEY_CORE})\s*[:=]\s*$`,
  "iu",
);
const COOKIE_HEADER_QUOTED_PATTERN =
  /((?:^|[\r\n]|(?<![\w"']))\b(?:set-)?cookies?\s*:\s*)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"[^\r\n]*|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'[^\r\n]*|$))/giu;
const COOKIE_HEADER_PATTERN =
  /((?:^|[\r\n]|(?<![\w"']))\b(?:set-)?cookies?\s*:\s*)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"[^\r\n]*|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'[^\r\n]*|$)|[^\r\n]+)/giu;
const AUTH_HEADER_QUOTED_PATTERN =
  /((?:^|[\r\n]|(?<![\w"']))\bauthorization\s*:\s*(?:(?:Bearer|Basic|Digest|Token)\s+)?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"[^\r\n]*|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'[^\r\n]*|$))/giu;
const AUTH_HEADER_PATTERN =
  /((?:^|[\r\n]|(?<![\w"']))\bauthorization\s*:\s*(?:(?:Bearer|Basic|Digest|Token)\s+)?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"[^\r\n]*|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'[^\r\n]*|$)|[^\r\n]+)/giu;
const SESSION_KEY = String.raw`(?:${KEY_HEAD}(?:session(?:[_-]?ids?|[_-]?tokens?)?|cookies?|csrf[_-]?tokens?)|${KEY_START}sid)\s*[:=]\s*`;
const SESSION_KV_QUOTED_PATTERN = new RegExp(
  String.raw`(${SESSION_KEY})(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'|$))`,
  "giu",
);
const SESSION_KV_PATTERN = new RegExp(
  String.raw`(${SESSION_KEY})(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'|$)|[^\s;,\r\n]+)`,
  "giu",
);
const GENERIC_SECRET_KV_QUOTED_PATTERN = new RegExp(
  String.raw`((?<![\w-])["']?${SENSITIVE_KEY_CORE}["']?\s*[:=]\s*)(?!["']?(?:\[REDACTED\]|<redacted>)["']?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'|$))`,
  "giu",
);
const GENERIC_SECRET_KV_PATTERN = new RegExp(
  String.raw`((?<![\w-])["']?${SENSITIVE_KEY_CORE}["']?\s*[:=]\s*)(?!["']?(?:\[REDACTED\]|<redacted>)["']?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'|$)|[^\s;,\r\n]+)`,
  "giu",
);
const CLI_SECRET_QUOTED_PATTERN =
  /((?:^|[\s([])(?:--?|\/)(?:passwords?|passwd|api[_-]?keys?|access[_-]?tokens?|refresh[_-]?tokens?|tokens?|secrets?|credentials?|cookies?|signatures?)\s+)(?!["']?\[REDACTED\]["']?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'|$))/giu;
const CLI_SECRET_PATTERN =
  /((?:^|[\s([])(?:--?|\/)(?:passwords?|passwd|api[_-]?keys?|access[_-]?tokens?|refresh[_-]?tokens?|tokens?|secrets?|credentials?|cookies?|signatures?)\s+)(?!["']?\[REDACTED\]["']?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|$)|'(?:\\[\s\S]|[^'\\])*\\?(?:'|$)|\S+)/giu;
const SK_TOKEN_PATTERN = /\bsk-[A-Za-z0-9_-]{16,}\b/u;
const HAS_ANSI_OR_C1_PATTERN = /[\x1b\x80-\x9f]/u;
const ANSI_ESCAPE_PATTERN =
  /(?:\x1b(?:\[[0-9:;<=>?]*[ -/]*[@-~]|[\]PX^_][^\x07\x1b\x9b\x9c]*(?:\x07|\x1b\\|\x9c|(?=\x1b)|(?=\x9b)|$)|[ -/]+[0-~]|[@A-OQ-WY\\])|\x9b[0-9:;<=>?]*[ -/]*[@-~]|[\x90\x98\x9d\x9e\x9f][^\x07\x1b\x9b\x9c]*(?:\x07|\x1b\\|\x9c|(?=\x1b)|(?=\x9b)|$)|[\x80-\x8f\x91-\x97\x99\x9a\x9c])/gu;
const INCOMPLETE_ANSI_SUFFIX_PATTERN =
  /(?:\x1b(?:\[[0-9:;<=>?]*[ -/]*|[\]PX^_][^\x07\x1b\x9b\x9c]*(?:\x1b)?|[ -/]+)?|\x9b[0-9:;<=>?]*[ -/]*|[\x90\x98\x9d\x9e\x9f][^\x07\x1b\x9b\x9c]*(?:\x1b)?)$/u;
const ASCII_KEY_ESCAPE_PATTERN =
  /\\{1,2}(?:u00([0-9a-fA-F]{2})|u\{0*([0-9a-fA-F]{1,2})\}|x([0-9a-fA-F]{2}))/gu;
const PRINTABLE_ASCII_ESCAPE_PATTERN =
  /\\{1,4}(?:u00([0-9a-fA-F]{2})|u\{0*([0-9a-fA-F]{1,2})\}|x([0-9a-fA-F]{2}))/gu;
const STRUCTURAL_ASCII_ESCAPE_PATTERN =
  /\\{1,4}(?:u00(?:22|27|3[ad]|5[bd]|7[bd])|u\{0*(?:22|27|3[ad]|5[bd]|7[bd])\}|x(?:22|27|3[ad]|5[bd]|7[bd]))/iu;
const INCOMPLETE_STRUCTURAL_ESCAPE_SUFFIX =
  /\\{1,4}(?:u(?:0(?:0[0-9a-fA-F]?)?|\{0*[0-9a-fA-F]{0,2})?|x[0-9a-fA-F]?)?$/u;
const POST_QUOTE_BOUNDARY_PATTERN =
  /(?:$|[\s,}\]):;]|\\{1,4}(?:u00(?:20|2c|3a|5d|7d)|u\{0*(?:20|2c|3a|5d|7d)\}|x(?:20|2c|3a|5d|7d)))/iuy;
const POST_MULTILINE_QUOTE_BOUNDARY_PATTERN =
  /\s*(?:$|[\r\n,}\]):;]|\\{1,4}(?:u00(?:2c|3a|5d|7d)|u\{0*(?:2c|3a|5d|7d)\}|x(?:2c|3a|5d|7d)))/iuy;
const MAX_EMBEDDED_JSON_DEPTH = 6;

function matchesStickyAt(pattern: RegExp, value: string, index: number): boolean {
  pattern.lastIndex = index;
  return pattern.test(value);
}

function isAsciiKeyCode(code: number): boolean {
  return (
    code === 0x2d ||
    code === 0x2e ||
    (code >= 0x30 && code <= 0x39) ||
    (code >= 0x41 && code <= 0x5a) ||
    code === 0x5f ||
    (code >= 0x61 && code <= 0x7a)
  );
}

function decodeAsciiKeyEscapes(value: string): string {
  if (!value.includes("\\u") && !value.includes("\\x")) return value;
  return value.replace(
    ASCII_KEY_ESCAPE_PATTERN,
    (full, u4: string | undefined, uBrace: string | undefined, x2: string | undefined) => {
      const hex = u4 ?? uBrace ?? x2;
      if (!hex) return full;
      const code = Number.parseInt(hex, 16);
      return isAsciiKeyCode(code) ? String.fromCharCode(code) : full;
    },
  );
}

function decodePrintableAsciiEscapes(value: string): string {
  if (!value.includes("\\u") && !value.includes("\\x")) return value;
  return value.replace(
    PRINTABLE_ASCII_ESCAPE_PATTERN,
    (full, u4: string | undefined, uBrace: string | undefined, x2: string | undefined) => {
      const hex = u4 ?? uBrace ?? x2;
      if (!hex) return full;
      const code = Number.parseInt(hex, 16);
      return code >= 0x20 && code <= 0x7e ? String.fromCharCode(code) : full;
    },
  );
}

export function hasIncompleteAnsiSuffix(value: string): boolean {
  if (!HAS_ANSI_OR_C1_PATTERN.test(value)) return false;
  return INCOMPLETE_ANSI_SUFFIX_PATTERN.test(value);
}

export function stripAnsiEscapes(value: string): string {
  if (!HAS_ANSI_OR_C1_PATTERN.test(value)) return value;
  // Strip truncated trailing control sequences before and after complete escapes so C1 bodies never leak.
  return value
    .replace(INCOMPLETE_ANSI_SUFFIX_PATTERN, "")
    .replace(ANSI_ESCAPE_PATTERN, "")
    .replace(INCOMPLETE_ANSI_SUFFIX_PATTERN, "");
}

const ESCAPED_STRING_CHAR_MAP: Record<string, string> = {
  '"': '"',
  "\\": "\\",
  "/": "/",
  b: "\b",
  f: "\f",
  n: "\n",
  r: "\r",
  t: "\t",
};

function decodeEscapedStringBody(body: string): string {
  // Unescape JSON string backslash sequences without eagerly decoding \uXXXX/\xXX so inner
  // quoted values keep \u0022/\u0027 intact for stage-1/stage-2 redaction.
  return body.replace(/\\(["\\/bfnrt])/gu, (_full, ch: string) => ESCAPED_STRING_CHAR_MAP[ch]!);
}

function matchStructuralEscapeAt(
  text: string,
  index: number,
): { readonly ch: string; readonly len: number } | null {
  if (text[index] !== "\\") return null;
  let i = index;
  let slashes = 0;
  while (i < text.length && text[i] === "\\" && slashes < 4) {
    slashes += 1;
    i += 1;
  }
  if (i >= text.length) return null;
  const kind = text[i]!;
  if (kind === "x") {
    if (i + 2 >= text.length) return null;
    const hex = text.slice(i + 1, i + 3);
    if (!/^[0-9a-fA-F]{2}$/.test(hex)) return null;
    const code = Number.parseInt(hex, 16);
    if (code < 0x20 || code > 0x7e) return null;
    return { ch: String.fromCharCode(code), len: i + 3 - index };
  }
  if (kind !== "u" || i + 1 >= text.length) return null;
  if (text[i + 1] === "{") {
    let j = i + 2;
    while (j < text.length && text[j] === "0") {
      j += 1;
    }
    const hexStart = j;
    while (j < text.length && /[0-9a-fA-F]/.test(text[j]!) && j - hexStart < 2) {
      j += 1;
    }
    if (j >= text.length || text[j] !== "}" || (j === hexStart && j === i + 2)) {
      return null;
    }
    const hex = j === hexStart ? "0" : text.slice(hexStart, j);
    const code = Number.parseInt(hex, 16);
    if (code < 0x20 || code > 0x7e) return null;
    return { ch: String.fromCharCode(code), len: j + 1 - index };
  }
  if (i + 4 >= text.length || text[i + 1] !== "0" || text[i + 2] !== "0") return null;
  const hex = text.slice(i + 3, i + 5);
  if (!/^[0-9a-fA-F]{2}$/.test(hex)) return null;
  const code = Number.parseInt(hex, 16);
  if (code < 0x20 || code > 0x7e) return null;
  return { ch: String.fromCharCode(code), len: i + 5 - index };
}

function compressStructuralEscapeTail(tail: string): string {
  return tail.replace(/^(\\{1,4}u\{)0+/u, "$10");
}

function scanLiteralQuote(
  value: string,
  start: number,
  quoteChar: '"' | "'",
  allowTruncatedToEof: boolean,
): { readonly end: number; readonly closed: boolean; readonly hasEmbeddedEscape: boolean } {
  let i = start + 1;
  let hasEmbeddedEscape = false;
  let eolIdx = -1;
  let multilineStart = -1;
  while (i < value.length) {
    const ch = value[i]!;
    if (ch === "\n" || ch === "\r") {
      eolIdx = i;
      multilineStart = i + 1;
      break;
    }
    if (ch === "\\") {
      if (i + 1 < value.length && (value[i + 1] === "\n" || value[i + 1] === "\r")) {
        eolIdx = i + 1;
        multilineStart = i + 2;
        break;
      }
      if (
        i + 1 < value.length &&
        (value[i + 1] === quoteChar || value[i + 1] === "u" || value[i + 1] === "x")
      ) {
        hasEmbeddedEscape = true;
      }
      i = Math.min(i + 2, value.length);
      continue;
    }
    if (ch === quoteChar) {
      return { end: i + 1, closed: true, hasEmbeddedEscape };
    }
    i += 1;
  }
  if (eolIdx < 0) {
    return { end: i, closed: false, hasEmbeddedEscape };
  }
  let j = multilineStart;
  let multiHasEmbeddedEscape = hasEmbeddedEscape;
  while (j < value.length) {
    const ch = value[j]!;
    if (ch === "\\") {
      if (
        j + 1 < value.length &&
        (value[j + 1] === quoteChar || value[j + 1] === "u" || value[j + 1] === "x")
      ) {
        multiHasEmbeddedEscape = true;
      }
      j = Math.min(j + 2, value.length);
      continue;
    }
    if (ch === quoteChar) {
      if (matchesStickyAt(POST_MULTILINE_QUOTE_BOUNDARY_PATTERN, value, j + 1)) {
        return { end: j + 1, closed: true, hasEmbeddedEscape: multiHasEmbeddedEscape };
      }
      return { end: eolIdx, closed: false, hasEmbeddedEscape };
    }
    j += 1;
  }
  if (allowTruncatedToEof) {
    return { end: value.length, closed: false, hasEmbeddedEscape: multiHasEmbeddedEscape };
  }
  return { end: eolIdx, closed: false, hasEmbeddedEscape };
}

function decodeUnquotedStructuralEscapesWithMap(value: string): {
  readonly decoded: string;
  readonly changed: boolean;
  readonly rawStarts: ReadonlyArray<number>;
  readonly rawEnds: ReadonlyArray<number>;
} {
  let out = "";
  const rawStarts: Array<number> = [];
  const rawEnds: Array<number> = [];
  const containerStack: Array<{ readonly close: "]" | "}"; readonly isStructural: boolean }> = [];
  let changed = false;

  const appendVerbatim = (start: number, end: number): void => {
    out += value.slice(start, end);
    for (let k = start; k < end; k += 1) {
      rawStarts.push(k);
      rawEnds.push(k + 1);
    }
  };

  const appendGapDecoded = (start: number, end: number): void => {
    if (start >= end) return;
    const gap = value.slice(start, end);
    const hasStructural = STRUCTURAL_ASCII_ESCAPE_PATTERN.test(gap);
    if (!hasStructural && !/[[\]{}]/.test(gap)) {
      appendVerbatim(start, end);
      return;
    }
    let inStructuralQuote: '"' | "'" | null = null;
    let k = start;
    while (k < end) {
      const ch = value[k]!;
      if (hasStructural && ch === "\\") {
        const m = matchStructuralEscapeAt(value, k);
        if (m !== null && k + m.len <= end) {
          if (m.ch === "]" || m.ch === "}") {
            if (inStructuralQuote !== null) {
              appendVerbatim(k, k + m.len);
              k += m.len;
              continue;
            }
            const top = containerStack[containerStack.length - 1];
            if (top !== undefined && !(top.isStructural && top.close === m.ch)) {
              // Never decode \u005d/\u007d into a literal ]/} inside a literal container.
              appendVerbatim(k, k + m.len);
              k += m.len;
              continue;
            }
            if (top !== undefined) {
              containerStack.pop();
            }
          } else if (m.ch === "[") {
            if (inStructuralQuote === null) {
              containerStack.push({ close: "]", isStructural: true });
            }
          } else if (m.ch === "{") {
            if (inStructuralQuote === null) {
              containerStack.push({ close: "}", isStructural: true });
            }
          } else if (m.ch === '"' || m.ch === "'") {
            if (inStructuralQuote === m.ch) {
              inStructuralQuote = null;
            } else if (inStructuralQuote === null && containerStack.length > 0) {
              inStructuralQuote = m.ch;
            }
          }
          out += m.ch;
          rawStarts.push(k);
          rawEnds.push(k + m.len);
          changed = true;
          k += m.len;
          continue;
        }
      }
      if (inStructuralQuote === null) {
        if (ch === "[") {
          containerStack.push({ close: "]", isStructural: false });
        } else if (ch === "{") {
          containerStack.push({ close: "}", isStructural: false });
        } else if (ch === "]" || ch === "}") {
          const top = containerStack[containerStack.length - 1];
          if (top !== undefined && top.close === ch) {
            containerStack.pop();
          }
        }
      }
      out += ch;
      rawStarts.push(k);
      rawEnds.push(k + 1);
      k += 1;
    }
  };

  let cursor = 0;
  let i = 0;
  while (i < value.length) {
    if (value[i] === "\\" && i + 1 < value.length && value[i + 1] === '"') {
      const start = i;
      i += 2;
      while (i < value.length) {
        const ch = value[i]!;
        if (ch === "\n" || ch === "\r") break;
        if (ch === "\\") {
          let slashes = 1;
          while (i + slashes < value.length && value[i + slashes] === "\\") {
            slashes += 1;
          }
          if (i + slashes < value.length && value[i + slashes] === '"') {
            i += slashes + 1;
            if (slashes % 4 === 1) break;
            continue;
          }
          i += slashes;
          continue;
        }
        i += 1;
      }
      appendGapDecoded(cursor, start);
      appendVerbatim(start, i);
      cursor = i;
      continue;
    }
    if (value[i] === '"') {
      const start = i;
      appendGapDecoded(cursor, start);
      cursor = start;
      const allowTruncated = SENSITIVE_PENDING_VALUE_END_PATTERN.test(out.slice(-256));
      const scanned = scanLiteralQuote(value, start, '"', allowTruncated);
      if (!scanned.closed || matchesStickyAt(POST_QUOTE_BOUNDARY_PATTERN, value, scanned.end)) {
        appendVerbatim(start, scanned.end);
        cursor = scanned.end;
        i = scanned.end;
        continue;
      }
      appendVerbatim(start, start + 1);
      cursor = start + 1;
      i = start + 1;
      continue;
    }
    if (value[i] === "'") {
      const start = i;
      appendGapDecoded(cursor, start);
      cursor = start;
      const lastCh = out.length > 0 ? out[out.length - 1]! : "";
      if (out.length === 0 || /[\s=:,([{]/.test(lastCh)) {
        const allowTruncated = SENSITIVE_PENDING_VALUE_END_PATTERN.test(out.slice(-256));
        const scanned = scanLiteralQuote(value, start, "'", allowTruncated);
        const validClose =
          !scanned.closed || matchesStickyAt(POST_QUOTE_BOUNDARY_PATTERN, value, scanned.end);
        const hasPendingKeyInBody =
          scanned.closed &&
          !allowTruncated &&
          scanned.hasEmbeddedEscape &&
          SENSITIVE_PENDING_VALUE_END_PATTERN.test(
            decodePrintableAsciiEscapes(value.slice(start + 1, scanned.end - 1)).slice(-256),
          );
        if (validClose && (allowTruncated || containerStack.length > 0) && !hasPendingKeyInBody) {
          appendVerbatim(start, scanned.end);
          cursor = scanned.end;
          i = scanned.end;
          continue;
        }
      }
      appendVerbatim(start, start + 1);
      cursor = start + 1;
      i = start + 1;
      continue;
    }
    i += 1;
  }
  appendGapDecoded(cursor, value.length);
  return { decoded: changed ? out : value, changed, rawStarts, rawEnds };
}

function decodeUnquotedStructuralEscapes(value: string): string {
  if (!STRUCTURAL_ASCII_ESCAPE_PATTERN.test(value)) {
    return value;
  }
  return decodeUnquotedStructuralEscapesWithMap(value).decoded;
}

function redactEmbeddedJsonStrings(value: string, depth: number): string {
  if (
    depth >= MAX_EMBEDDED_JSON_DEPTH ||
    (!value.includes('\\"') && !value.includes("\\u") && !value.includes("\\x"))
  ) {
    return value;
  }
  let out = "";
  let cursor = 0;
  let i = 0;
  while (i < value.length) {
    if (value[i] === "\\" && i + 1 < value.length && value[i + 1] === '"') {
      // Bare escaped JSON string \"...\" outside an outer double-quoted string.
      const start = i;
      i += 2;
      let hasEmbeddedEscape = false;
      let closed = false;
      let closeStart = value.length;
      while (i < value.length) {
        const ch = value[i]!;
        if (ch === "\n" || ch === "\r") break;
        if (ch === "\\") {
          let slashes = 1;
          while (i + slashes < value.length && value[i + slashes] === "\\") {
            slashes += 1;
          }
          if (i + slashes < value.length && value[i + slashes] === '"') {
            if (slashes % 4 === 1) {
              closed = true;
              closeStart = i;
              i += slashes + 1;
              break;
            }
            hasEmbeddedEscape = true;
            i += slashes + 1;
            continue;
          }
          if (
            i + slashes < value.length &&
            (value[i + slashes] === "u" || value[i + slashes] === "x")
          ) {
            hasEmbeddedEscape = true;
          }
          i += slashes;
          continue;
        }
        i += 1;
      }
      if (!hasEmbeddedEscape) continue;
      const body = value.slice(start + 2, closed ? closeStart : i);
      const decoded = decodeEscapedStringBody(body);
      const redactedInner = redactDiagnosticTextInternal(
        decoded,
        Number.MAX_SAFE_INTEGER,
        depth + 1,
      );
      if (redactedInner === decoded) continue;
      const encoded = JSON.stringify(JSON.stringify(redactedInner)).slice(1, -1);
      out += value.slice(cursor, start) + (closed ? encoded : encoded.slice(0, -2));
      cursor = i;
      continue;
    }
    if (value[i] === "'") {
      const start = i;
      const prevRaw = start > 0 ? value[start - 1]! : "";
      if (start === 0 || /[\s=:,([{]/.test(prevRaw)) {
        const scanned = scanLiteralQuote(value, start, "'", false);
        i = scanned.end;
        if (!scanned.hasEmbeddedEscape) continue;
        const body = value.slice(start + 1, scanned.closed ? i - 1 : i);
        const decodedSingle = body.replace(/\\(['\\])/gu, "$1");
        const redactedInner = redactDiagnosticTextInternal(
          decodedSingle,
          Number.MAX_SAFE_INTEGER,
          depth + 1,
        );
        if (redactedInner === decodedSingle) continue;
        const encoded = `'${redactedInner.replace(/[\\']/gu, "\\$&")}'`;
        out += value.slice(cursor, start) + (scanned.closed ? encoded : encoded.slice(0, -1));
        cursor = i;
        continue;
      }
      i += 1;
      continue;
    }
    if (value[i] !== '"') {
      i += 1;
      continue;
    }
    const start = i;
    const scanned = scanLiteralQuote(value, start, '"', false);
    i = scanned.end;
    if (!scanned.hasEmbeddedEscape) continue;
    const body = value.slice(start + 1, scanned.closed ? i - 1 : i);
    const decoded = decodeEscapedStringBody(body);
    const redactedInner = redactDiagnosticTextInternal(decoded, Number.MAX_SAFE_INTEGER, depth + 1);
    if (redactedInner === decoded) continue;
    const encoded = JSON.stringify(redactedInner);
    out += value.slice(cursor, start) + (scanned.closed ? encoded : encoded.slice(0, -1));
    cursor = i;
  }
  return cursor === 0 ? value : out + value.slice(cursor);
}

function redactSensitiveJsonContainers(value: string): string {
  SENSITIVE_JSON_CONTAINER_START.lastIndex = 0;
  let out = "";
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = SENSITIVE_JSON_CONTAINER_START.exec(value)) !== null) {
    if (match.index < cursor) continue;
    const openIdx = match.index + match[0].length - 1;
    const openChar = value[openIdx]!;
    const stack: Array<{ readonly close: "]" | "}"; readonly isStructural: boolean }> = [
      { close: openChar === "[" ? "]" : "}", isStructural: false },
    ];
    let i = openIdx + 1;
    let quote: '"' | "'" | '\\"' | "\\'" | null = null;
    let quoteIsStructural = false;
    while (i < value.length && stack.length > 0) {
      const ch = value[i]!;
      if (quote === '"' || quote === "'") {
        if (quoteIsStructural && ch === "\\") {
          const m = matchStructuralEscapeAt(value, i);
          if (m !== null) {
            if (m.ch === quote) {
              quote = null;
              quoteIsStructural = false;
            }
            i += m.len;
            continue;
          }
        }
        if (ch === "\\") {
          i = Math.min(i + 2, value.length);
          continue;
        }
        if (ch === quote) {
          quote = null;
          quoteIsStructural = false;
        }
        i += 1;
        continue;
      }
      if (quote === '\\"' || quote === "\\'") {
        if (ch === "\\") {
          let slashes = 1;
          while (i + slashes < value.length && value[i + slashes] === "\\") {
            slashes += 1;
          }
          if (i + slashes < value.length && value[i + slashes] === quote[1]) {
            if (slashes % 4 === 1) {
              quote = null;
              quoteIsStructural = false;
            }
            i += slashes + 1;
            continue;
          }
          i += slashes;
          continue;
        }
        i += 1;
        continue;
      }
      if (ch === "\\") {
        const m = matchStructuralEscapeAt(value, i);
        if (m !== null) {
          if (m.ch === '"' || m.ch === "'") {
            quote = m.ch;
            quoteIsStructural = true;
          } else if (m.ch === "[") {
            stack.push({ close: "]", isStructural: true });
          } else if (m.ch === "{") {
            stack.push({ close: "}", isStructural: true });
          } else if (m.ch === "]" || m.ch === "}") {
            const top = stack[stack.length - 1];
            if (top !== undefined && top.isStructural && top.close === m.ch) {
              stack.pop();
            }
          }
          i += m.len;
          continue;
        }
        if (i + 1 < value.length && (value[i + 1] === '"' || value[i + 1] === "'")) {
          quote = value[i + 1] === '"' ? '\\"' : "\\'";
          quoteIsStructural = false;
          i += 2;
          continue;
        }
      }
      if (ch === '"' || ch === "'") {
        quote = ch;
        quoteIsStructural = false;
      } else if (ch === "[") {
        stack.push({ close: "]", isStructural: false });
      } else if (ch === "{") {
        stack.push({ close: "}", isStructural: false });
      } else if (ch === "]" || ch === "}") {
        const top = stack[stack.length - 1];
        if (top !== undefined && top.close === ch) {
          stack.pop();
        }
      }
      i += 1;
    }
    const closed = stack.length === 0;
    if (openChar === "[") {
      out += value.slice(cursor, openIdx + 1) + '"[REDACTED]"' + (closed ? "]" : "");
    } else {
      out += value.slice(cursor, openIdx) + '"[REDACTED]"';
    }
    cursor = i;
    SENSITIVE_JSON_CONTAINER_START.lastIndex = cursor;
  }
  return cursor === 0 ? value : out + value.slice(cursor);
}

function redactEscapedJsonScalars(value: string): string {
  if (!value.includes('\\"') && !value.includes("\\'")) {
    return value;
  }
  SENSITIVE_ESCAPED_JSON_SCALAR_START.lastIndex = 0;
  let out = "";
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = SENSITIVE_ESCAPED_JSON_SCALAR_START.exec(value)) !== null) {
    if (match.index < cursor) continue;
    const valueStart = match.index + match[0].length;
    const qChar = value[valueStart - 1]!;
    let i = valueStart;
    let closed = false;
    while (i < value.length) {
      const ch = value[i]!;
      if (ch === "\\") {
        let slashes = 1;
        while (i + slashes < value.length && value[i + slashes] === "\\") {
          slashes += 1;
        }
        if (i + slashes < value.length && value[i + slashes] === qChar) {
          if (slashes % 4 === 1) {
            closed = true;
            i += slashes + 1;
            break;
          }
          i += slashes + 1;
          continue;
        }
        i += slashes;
        continue;
      }
      i += 1;
    }
    out += value.slice(cursor, valueStart) + "[REDACTED]" + (closed ? `\\${qChar}` : "");
    cursor = i;
    SENSITIVE_ESCAPED_JSON_SCALAR_START.lastIndex = cursor;
  }
  return cursor === 0 ? value : out + value.slice(cursor);
}

function testPattern(pattern: RegExp, value: string): boolean {
  pattern.lastIndex = 0;
  return pattern.test(value);
}

function truncateDiagnostic(value: string, maxLength: number): string {
  if (value.length <= maxLength) return value;
  return `${value.slice(0, Math.max(0, maxLength - 1)).trimEnd()}…`;
}

function redactDiagnosticTextInternal(value: string, maxLength: number, depth: number): string {
  const normalized = decodeAsciiKeyEscapes(stripAnsiEscapes(value));
  const withoutEmbedded = redactEmbeddedJsonStrings(normalized, depth);
  const withoutPem = withoutEmbedded.replace(PEM_PRIVATE_KEY_PATTERN, "[REDACTED_KEY]");
  // Stage 1: redact delimited/quoted/container secrets before expanding unquoted structural escapes
  // so multiline literal strings containing \u0022 are never truncated early by escape expansion.
  const delimitedRedacted = redactEscapedJsonScalars(redactSensitiveJsonContainers(withoutPem))
    .replace(SENSITIVE_JSON_DOUBLE_PATTERN, "$1[REDACTED]$3")
    .replace(SENSITIVE_JSON_SINGLE_PATTERN, "$1[REDACTED]$3")
    .replace(COOKIE_HEADER_QUOTED_PATTERN, "$1[REDACTED]")
    .replace(AUTH_HEADER_QUOTED_PATTERN, "$1[REDACTED]")
    .replace(SESSION_KV_QUOTED_PATTERN, "$1[REDACTED]")
    .replace(GENERIC_SECRET_KV_QUOTED_PATTERN, "$1[REDACTED]")
    .replace(CLI_SECRET_QUOTED_PATTERN, "$1[REDACTED]");
  // Stage 2: expand remaining unquoted structural escapes (e.g. \u007b / \u0022) before unquoted
  // scalar regexes can overwrite an escape-opened container or string value.
  if (depth < MAX_EMBEDDED_JSON_DEPTH && STRUCTURAL_ASCII_ESCAPE_PATTERN.test(delimitedRedacted)) {
    const expanded = decodeUnquotedStructuralEscapes(delimitedRedacted);
    if (expanded !== delimitedRedacted) {
      const redactedExpanded = redactDiagnosticTextInternal(
        expanded,
        Number.MAX_SAFE_INTEGER,
        depth + 1,
      );
      if (redactedExpanded !== expanded) {
        return truncateDiagnostic(redactedExpanded, maxLength);
      }
    }
  }
  // Stage 3: redact unquoted scalars, headers, schemes, and standalone tokens.
  const structuredRedacted = delimitedRedacted
    .replace(SENSITIVE_JSON_UNQUOTED_SCALAR_PATTERN, "$1[REDACTED]")
    .replace(COOKIE_HEADER_PATTERN, "$1[REDACTED]")
    .replace(AUTH_HEADER_PATTERN, "$1[REDACTED]")
    .replace(AUTH_SCHEME_PATTERN, "$1 [REDACTED]")
    .replace(SESSION_KV_PATTERN, "$1[REDACTED]")
    .replace(GENERIC_SECRET_KV_PATTERN, "$1[REDACTED]")
    .replace(CLI_SECRET_PATTERN, "$1[REDACTED]")
    .replace(EXTRA_TOKEN_PATTERN, "[REDACTED]");
  const redacted = redactProviderFailureText(structuredRedacted);
  return truncateDiagnostic(redacted, maxLength);
}

export function redactDiagnosticText(value: string, maxLength = 500): string {
  return redactDiagnosticTextInternal(value, maxLength, 0);
}

const SENSITIVE_OBJECT_KEY_PATTERN =
  /(?:(?:set-)?cookies?|session(?:[_-]?id|[_-]?token)?|(?:^|[^a-z0-9])(?:sid|auth)(?:$|[^a-z0-9])|csrf[_-]?token|authorization|access[_-]?token|refresh[_-]?token|(?:api|private|signing|access|secret)[_-]?key|client[_-]?secret|passwords?|passwd|secrets?|tokens?|credentials?|signature)/iu;

function redactDiagnosticJsonValue(value: unknown, seen = new WeakSet<object>()): unknown {
  if (typeof value === "string") {
    return redactDiagnosticText(value, Number.MAX_SAFE_INTEGER);
  }
  if (value instanceof Error) {
    return redactDiagnosticText(value.message, Number.MAX_SAFE_INTEGER);
  }
  if (value === null || typeof value !== "object") {
    return value;
  }
  if (seen.has(value)) {
    return "[Circular]";
  }
  seen.add(value);
  if (typeof (value as { readonly toJSON?: unknown }).toJSON === "function") {
    return redactDiagnosticJsonValue((value as { readonly toJSON: () => unknown }).toJSON(), seen);
  }
  if (Array.isArray(value)) {
    return value.map((item) => redactDiagnosticJsonValue(item, seen));
  }
  const out: Record<string, unknown> = {};
  for (const [key, entry] of Object.entries(value as Record<string, unknown>)) {
    out[key] = SENSITIVE_OBJECT_KEY_PATTERN.test(decodeAsciiKeyEscapes(key))
      ? "[REDACTED]"
      : redactDiagnosticJsonValue(entry, seen);
  }
  return out;
}

export function redactDiagnosticValue(value: unknown, maxLength = 500): string {
  if (typeof value === "string") return redactDiagnosticText(value, maxLength);
  try {
    const sanitized = redactDiagnosticJsonValue(value);
    return redactDiagnosticText(JSON.stringify(sanitized) ?? String(sanitized), maxLength);
  } catch {
    return redactDiagnosticText(String(value), maxLength);
  }
}

export function containsSensitiveDiagnosticText(value: string): boolean {
  const normalized = decodeAsciiKeyEscapes(stripAnsiEscapes(value));
  return (
    PEM_BEGIN_PATTERN.test(normalized) ||
    testPattern(PEM_PRIVATE_KEY_PATTERN, normalized) ||
    URL_CRED_OR_SECRET_PARAM_PATTERN.test(normalized) ||
    testPattern(SENSITIVE_JSON_CONTAINER_START, normalized) ||
    testPattern(SENSITIVE_ESCAPED_JSON_SCALAR_START, normalized) ||
    testPattern(SENSITIVE_JSON_DOUBLE_PATTERN, normalized) ||
    testPattern(SENSITIVE_JSON_SINGLE_PATTERN, normalized) ||
    testPattern(SENSITIVE_JSON_UNQUOTED_SCALAR_PATTERN, normalized) ||
    testPattern(COOKIE_HEADER_PATTERN, normalized) ||
    testPattern(AUTH_HEADER_PATTERN, normalized) ||
    testPattern(AUTH_SCHEME_PATTERN, normalized) ||
    testPattern(SESSION_KV_PATTERN, normalized) ||
    testPattern(GENERIC_SECRET_KV_PATTERN, normalized) ||
    testPattern(CLI_SECRET_PATTERN, normalized) ||
    testPattern(EXTRA_TOKEN_PATTERN, normalized) ||
    SK_TOKEN_PATTERN.test(normalized) ||
    ((normalized.includes('\\"') || normalized.includes("\\u") || normalized.includes("\\x")) &&
      redactDiagnosticTextInternal(normalized, Number.MAX_SAFE_INTEGER, 0) !== normalized)
  );
}

const STREAM_SUPPRESSED_TAIL_MAX = 256;
const STREAM_KEY_BUF_MAX = 128;
const STREAM_PEM_END_TAIL_MAX = 64;

interface QuoteScanResult {
  readonly quote: '"' | "'" | '\\"' | "\\'" | null;
  readonly quoteIsStructural: boolean;
  readonly escapePending: boolean;
  readonly slashes: number;
  readonly structuralTail: string;
  readonly openText: string;
  readonly trailingAfterClose: string;
}

function scanUnclosedQuotes(line: string, allowStructural = false): QuoteScanResult {
  let open: '"' | "'" | '\\"' | "\\'" | null = null;
  let openIsStructural = false;
  let escapePending = false;
  let slashes = 0;
  let structuralTail = "";
  let structuralTailStart = line.length;
  let openStart = -1;
  let lastClosedStart = -1;
  let lastCloseEnd = 0;
  let prevLogical = "";
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i]!;
    if (open === '"' || open === "'") {
      if (!escapePending && openIsStructural && ch === "\\") {
        const m = matchStructuralEscapeAt(line, i);
        if (m !== null) {
          if (m.ch === open) {
            lastClosedStart = openStart;
            open = null;
            openIsStructural = false;
            openStart = -1;
            lastCloseEnd = i + m.len;
            prevLogical = m.ch;
          }
          i += m.len - 1;
          continue;
        }
        if (INCOMPLETE_STRUCTURAL_ESCAPE_SUFFIX.test(line.slice(i))) {
          structuralTail = compressStructuralEscapeTail(line.slice(i));
          structuralTailStart = i;
          break;
        }
      }
      if (escapePending) {
        escapePending = false;
        continue;
      }
      if (ch === "\\") {
        escapePending = true;
        continue;
      }
      if (ch === open) {
        lastClosedStart = openStart;
        open = null;
        openIsStructural = false;
        openStart = -1;
        lastCloseEnd = i + 1;
        prevLogical = ch;
      }
    } else if (open === '\\"' || open === "\\'") {
      if (ch === "\\") {
        slashes += 1;
        continue;
      }
      if (slashes > 0 && ch === open[1]) {
        if (slashes % 4 === 1) {
          lastClosedStart = openStart;
          open = null;
          openIsStructural = false;
          openStart = -1;
          lastCloseEnd = i + 1;
          prevLogical = ch;
        }
        slashes = 0;
        continue;
      }
      slashes = 0;
    } else if (
      ch === "\\" &&
      i + 1 < line.length &&
      (line[i + 1] === '"' || line[i + 1] === "'") &&
      (i === 0 || /[\s=:,([{]/.test(prevLogical))
    ) {
      open = line[i + 1] === '"' ? '\\"' : "\\'";
      openIsStructural = false;
      openStart = i;
      slashes = 0;
      i += 1;
    } else if ((ch === '"' || ch === "'") && (i === 0 || /[\s=:,([{]/.test(prevLogical))) {
      open = ch;
      openIsStructural = false;
      openStart = i;
      escapePending = false;
    } else if (allowStructural && ch === "\\") {
      const m = matchStructuralEscapeAt(line, i);
      if (m !== null) {
        if ((m.ch === '"' || m.ch === "'") && (i === 0 || /[\s=:,([{]/.test(prevLogical))) {
          open = m.ch;
          openIsStructural = true;
          openStart = i;
          escapePending = false;
        } else {
          prevLogical = m.ch;
        }
        i += m.len - 1;
        continue;
      }
      prevLogical = ch;
    } else {
      prevLogical = ch;
    }
  }
  const lastClosedLen = lastClosedStart >= 0 ? lastCloseEnd - lastClosedStart : 0;
  const trailingFrom =
    lastClosedStart >= 0 && lastClosedLen <= STREAM_KEY_BUF_MAX ? lastClosedStart : lastCloseEnd;
  return {
    quote: open,
    quoteIsStructural: open !== null && openIsStructural,
    escapePending: (open === '"' || open === "'") && escapePending,
    slashes: open === '\\"' || open === "\\'" ? slashes : 0,
    structuralTail: open !== null && openIsStructural ? structuralTail : "",
    openText: open !== null && openStart >= 0 ? line.slice(openStart, structuralTailStart) : "",
    trailingAfterClose: open === null ? line.slice(trailingFrom) : "",
  };
}

export interface Utf8C1Normalizer {
  readonly push: (chunk: Uint8Array) => Uint8Array;
  readonly flush: () => Uint8Array;
}

function utf8ExpectedLength(lead: number): number {
  if (lead >= 0xc2 && lead <= 0xdf) return 2;
  if (lead >= 0xe0 && lead <= 0xef) return 3;
  if (lead >= 0xf0 && lead <= 0xf4) return 4;
  return 0;
}

function isValidUtf8Continuation(pending: ReadonlyArray<number>, byte: number): boolean {
  if (pending.length === 1) {
    const lead = pending[0]!;
    if (lead === 0xe0) return byte >= 0xa0 && byte <= 0xbf;
    if (lead === 0xed) return byte >= 0x80 && byte <= 0x9f;
    if (lead === 0xf0) return byte >= 0x90 && byte <= 0xbf;
    if (lead === 0xf4) return byte >= 0x80 && byte <= 0x8f;
  }
  return byte >= 0x80 && byte <= 0xbf;
}

/**
 * Upgrades lone 8-bit C1 control bytes (0x80-0x9F outside valid multibyte UTF-8 sequences)
 * into their valid UTF-8 form (0xC2 <byte>, U+0080-U+009F) so UTF-8 decoding preserves
 * 8-bit CSI/OSC/DCS/ST control sequences for downstream ANSI stripping.
 */
export function createUtf8C1Normalizer(): Utf8C1Normalizer {
  const pending: Array<number> = [];
  let expectedLen = 0;

  const emitBrokenPending = (out: Array<number>): void => {
    for (let j = 0; j < pending.length; j += 1) {
      const p = pending[j]!;
      if (j > 0 && p >= 0x80 && p <= 0x9f) {
        out.push(0xc2, p);
      } else {
        out.push(p);
      }
    }
    pending.length = 0;
    expectedLen = 0;
  };

  return {
    push(chunk: Uint8Array): Uint8Array {
      if (pending.length === 0) {
        let hasHighByte = false;
        for (let i = 0; i < chunk.byteLength; i += 1) {
          if (chunk[i]! >= 0x80) {
            hasHighByte = true;
            break;
          }
        }
        if (!hasHighByte) return chunk;
      }

      const out: Array<number> = [];
      let i = 0;
      while (i < chunk.byteLength) {
        const b = chunk[i]!;
        if (pending.length > 0) {
          if (isValidUtf8Continuation(pending, b)) {
            pending.push(b);
            if (pending.length === expectedLen) {
              for (const p of pending) out.push(p);
              pending.length = 0;
              expectedLen = 0;
            }
            i += 1;
            continue;
          }
          emitBrokenPending(out);
          continue;
        }
        if (b < 0x80) {
          out.push(b);
          i += 1;
        } else if (b <= 0x9f) {
          out.push(0xc2, b);
          i += 1;
        } else {
          const len = utf8ExpectedLength(b);
          if (len > 0) {
            pending.push(b);
            expectedLen = len;
          } else {
            out.push(b);
          }
          i += 1;
        }
      }
      return Uint8Array.from(out);
    },

    flush(): Uint8Array {
      if (pending.length === 0) return new Uint8Array(0);
      const out: Array<number> = [];
      emitBrokenPending(out);
      return Uint8Array.from(out);
    },
  };
}

export interface DiagnosticStreamTracker {
  readonly processChunk: (decoded: string) => {
    readonly safeCompleted: ReadonlyArray<string>;
    readonly safePartial: string | null;
  };
  readonly noteDroppedPrefix: (dropped: string) => void;
  readonly sanitizeCompleteLine: (line: string, maxLength: number) => string;
}

type AnsiStreamState =
  | "normal"
  | "esc"
  | "esc_inter"
  | "csi_param"
  | "csi_inter"
  | "osc"
  | "osc_esc";

/**
 * Tracks multiline secrets (quoted values, PEM blocks, nested JSON containers, split key/value
 * lines, and chunk-boundary split keys/ANSI escapes) across streaming diagnostic output.
 */
export function createDiagnosticStreamTracker(options: {
  readonly maxPartialLength: number;
}): DiagnosticStreamTracker {
  let ansiState: AnsiStreamState = "normal";
  let ansiCsiBuf = "";
  let partialLine = "";
  let suppressCurrentLine = false;
  let suppressedTail = "";
  let suppressUntilQuote: '"' | "'" | '\\"' | "\\'" | null = null;
  let suppressEscapePending = false;
  let suppressQuoteSlashes = 0;
  let suppressQuoteKeyBuf: string | null = null;
  let suppressQuoteIsStructural = false;
  let suppressStructuralEscapeTail = "";
  let suppressUntilPemEnd = false;
  let pemEndTail = "";
  let pendingSensitiveKeyPrefix: string | null = null;
  let pendingKeyPrefixTail = "";
  const suppressContainerStack: Array<{
    readonly close: "]" | "}";
    readonly isStructural: boolean;
  }> = [];
  let suppressContainerQuote: '"' | "'" | '\\"' | "\\'" | null = null;
  let suppressContainerQuoteIsStructural = false;
  let suppressContainerEscape = false;
  let suppressContainerSlashes = 0;

  const consumeAnsiChunk = (input: string, convertCursorReturn: boolean): string => {
    if (ansiState === "normal" && !HAS_ANSI_OR_C1_PATTERN.test(input)) {
      return input;
    }
    let out = "";
    for (let i = 0; i < input.length; i += 1) {
      const ch = input[i]!;
      const code = ch.charCodeAt(0);
      switch (ansiState) {
        case "normal": {
          if (ch === "\x1b") {
            ansiState = "esc";
            ansiCsiBuf = "";
          } else if (code === 0x9b) {
            ansiState = "csi_param";
            ansiCsiBuf = "";
          } else if (
            code === 0x9d ||
            code === 0x90 ||
            code === 0x98 ||
            code === 0x9e ||
            code === 0x9f
          ) {
            ansiState = "osc";
          } else if (code >= 0x80 && code <= 0x9f) {
            // Drop standalone C1 control code (e.g. ST U+009C).
          } else {
            out += ch;
          }
          break;
        }
        case "esc": {
          if (ch === "[") {
            ansiState = "csi_param";
            ansiCsiBuf = "";
          } else if (ch === "]" || ch === "P" || ch === "X" || ch === "^" || ch === "_") {
            ansiState = "osc";
          } else if (code >= 0x20 && code <= 0x2f) {
            ansiState = "esc_inter";
          } else if (ch === "\x1b") {
            // Keep esc state on consecutive ESC bytes.
          } else if ((code >= 0x40 && code <= 0x5a) || ch === "\\") {
            ansiState = "normal";
          } else {
            ansiState = "normal";
            if (!(code >= 0x80 && code <= 0x9f)) {
              out += ch;
            }
          }
          break;
        }
        case "esc_inter": {
          if (code >= 0x20 && code <= 0x2f) {
            // Consume intermediate bytes [ -/].
          } else if (code >= 0x30 && code <= 0x7e) {
            ansiState = "normal";
          } else if (ch === "\x1b") {
            ansiState = "esc";
          } else if (code === 0x9b) {
            ansiState = "csi_param";
            ansiCsiBuf = "";
          } else if (code === 0x9d) {
            ansiState = "osc";
          } else {
            ansiState = "normal";
            if (!(code >= 0x80 && code <= 0x9f)) {
              out += ch;
            }
          }
          break;
        }
        case "csi_param": {
          if (code >= 0x30 && code <= 0x3f) {
            // Parameter byte [0-9:;<=>?]: O(1) memory even for arbitrarily long CSI sequences.
            if (ansiCsiBuf.length < 16) {
              ansiCsiBuf += ch;
            } else {
              ansiCsiBuf = "!";
            }
          } else if (code >= 0x20 && code <= 0x2f) {
            ansiState = "csi_inter";
            ansiCsiBuf = "";
          } else if (code >= 0x40 && code <= 0x7e) {
            if (convertCursorReturn && /^(?:0*1?G|999D)$/.test(ansiCsiBuf + ch)) {
              out += "\r";
            }
            ansiState = "normal";
            ansiCsiBuf = "";
          } else if (ch === "\x1b") {
            ansiState = "esc";
            ansiCsiBuf = "";
          } else if (code === 0x9b) {
            ansiState = "csi_param";
            ansiCsiBuf = "";
          } else if (
            code === 0x9d ||
            code === 0x90 ||
            code === 0x98 ||
            code === 0x9e ||
            code === 0x9f
          ) {
            ansiState = "osc";
            ansiCsiBuf = "";
          } else {
            ansiState = "normal";
            ansiCsiBuf = "";
            if (!(code >= 0x80 && code <= 0x9f)) {
              out += ch;
            }
          }
          break;
        }
        case "csi_inter": {
          if (code >= 0x20 && code <= 0x2f) {
            // Consume intermediate bytes [ -/].
          } else if (code >= 0x40 && code <= 0x7e) {
            ansiState = "normal";
          } else if (ch === "\x1b") {
            ansiState = "esc";
          } else if (code === 0x9b) {
            ansiState = "csi_param";
            ansiCsiBuf = "";
          } else if (
            code === 0x9d ||
            code === 0x90 ||
            code === 0x98 ||
            code === 0x9e ||
            code === 0x9f
          ) {
            ansiState = "osc";
          } else {
            ansiState = "normal";
            if (!(code >= 0x80 && code <= 0x9f)) {
              out += ch;
            }
          }
          break;
        }
        case "osc": {
          if (ch === "\x07" || code === 0x9c) {
            ansiState = "normal";
          } else if (ch === "\x1b") {
            ansiState = "osc_esc";
          } else if (code === 0x9b) {
            ansiState = "csi_param";
            ansiCsiBuf = "";
          }
          break;
        }
        case "osc_esc": {
          if (ch === "\\") {
            ansiState = "normal";
          } else if (ch === "[") {
            ansiState = "csi_param";
            ansiCsiBuf = "";
          } else if (ch === "]" || ch === "P" || ch === "X" || ch === "^" || ch === "_") {
            ansiState = "osc";
          } else if (ch === "\x1b") {
            // Keep osc_esc state on consecutive ESC bytes.
          } else {
            ansiState = "normal";
          }
          break;
        }
      }
    }
    return out;
  };

  const isMultilineSuppressed = (): boolean =>
    suppressUntilPemEnd ||
    suppressContainerStack.length > 0 ||
    suppressUntilQuote !== null ||
    pendingSensitiveKeyPrefix !== null;

  const advanceContainer = (text: string, startIdx: number): number => {
    let i = startIdx;
    while (i < text.length && suppressContainerStack.length > 0) {
      const ch = text[i]!;
      if (suppressContainerQuote === '"' || suppressContainerQuote === "'") {
        if (!suppressContainerEscape && suppressContainerQuoteIsStructural && ch === "\\") {
          const m = matchStructuralEscapeAt(text, i);
          if (m !== null) {
            if (m.ch === suppressContainerQuote) {
              suppressContainerQuote = null;
              suppressContainerQuoteIsStructural = false;
            }
            i += m.len;
            continue;
          }
          if (INCOMPLETE_STRUCTURAL_ESCAPE_SUFFIX.test(text.slice(i))) {
            suppressStructuralEscapeTail = compressStructuralEscapeTail(text.slice(i));
            return text.length;
          }
        }
        if (suppressContainerEscape) {
          suppressContainerEscape = false;
          i += 1;
          continue;
        }
        if (ch === "\\") {
          suppressContainerEscape = true;
          i += 1;
          continue;
        }
        if (ch === suppressContainerQuote) {
          suppressContainerQuote = null;
          suppressContainerQuoteIsStructural = false;
        }
        i += 1;
        continue;
      }
      if (suppressContainerQuote === '\\"' || suppressContainerQuote === "\\'") {
        if (ch === "\\") {
          suppressContainerSlashes += 1;
          i += 1;
          continue;
        }
        if (suppressContainerSlashes > 0 && ch === suppressContainerQuote[1]) {
          if (suppressContainerSlashes % 4 === 1) {
            suppressContainerQuote = null;
            suppressContainerQuoteIsStructural = false;
          }
          suppressContainerSlashes = 0;
          i += 1;
          continue;
        }
        suppressContainerSlashes = 0;
        i += 1;
        continue;
      }
      if (ch === "\\") {
        const m = matchStructuralEscapeAt(text, i);
        if (m !== null) {
          if (m.ch === '"' || m.ch === "'") {
            suppressContainerQuote = m.ch;
            suppressContainerQuoteIsStructural = true;
          } else if (m.ch === "[") {
            suppressContainerStack.push({ close: "]", isStructural: true });
          } else if (m.ch === "{") {
            suppressContainerStack.push({ close: "}", isStructural: true });
          } else if (m.ch === "]" || m.ch === "}") {
            const top = suppressContainerStack[suppressContainerStack.length - 1];
            if (top !== undefined && top.isStructural && top.close === m.ch) {
              suppressContainerStack.pop();
            }
          }
          i += m.len;
          continue;
        }
        if (INCOMPLETE_STRUCTURAL_ESCAPE_SUFFIX.test(text.slice(i))) {
          suppressStructuralEscapeTail = compressStructuralEscapeTail(text.slice(i));
          return text.length;
        }
        if (i + 1 < text.length && (text[i + 1] === '"' || text[i + 1] === "'")) {
          suppressContainerQuote = text[i + 1] === '"' ? '\\"' : "\\'";
          suppressContainerQuoteIsStructural = false;
          suppressContainerSlashes = 0;
          i += 2;
          continue;
        }
      }
      if (ch === '"' || ch === "'") {
        suppressContainerQuote = ch;
        suppressContainerQuoteIsStructural = false;
      } else if (ch === "[") {
        suppressContainerStack.push({ close: "]", isStructural: false });
      } else if (ch === "{") {
        suppressContainerStack.push({ close: "}", isStructural: false });
      } else if (ch === "]" || ch === "}") {
        const top = suppressContainerStack[suppressContainerStack.length - 1];
        if (top !== undefined && top.close === ch) {
          suppressContainerStack.pop();
        }
      }
      i += 1;
    }
    return i;
  };

  const tryActivateNormalized = (
    normalized: string,
    fromStructural: boolean,
    rawSource?: {
      readonly text: string;
      readonly rawStarts: ReadonlyArray<number>;
      readonly rawEnds: ReadonlyArray<number>;
    },
  ): boolean => {
    if (!normalized) return false;
    const pemMatch = PEM_BEGIN_PATTERN.exec(normalized);
    SENSITIVE_JSON_CONTAINER_START.lastIndex = 0;
    const containerMatch = SENSITIVE_JSON_CONTAINER_START.exec(normalized);
    const useContainerFirst =
      containerMatch !== null && (pemMatch === null || containerMatch.index <= pemMatch.index);

    if (useContainerFirst && containerMatch !== null) {
      const openIdx = containerMatch.index + containerMatch[0].length - 1;
      const openIsStructural = rawSource
        ? rawSource.rawEnds[openIdx]! - rawSource.rawStarts[openIdx]! > 1
        : fromStructural;
      suppressContainerStack.push({
        close: normalized[openIdx] === "[" ? "]" : "}",
        isStructural: openIsStructural,
      });
      suppressContainerQuote = null;
      suppressContainerQuoteIsStructural = false;
      suppressContainerEscape = false;
      suppressContainerSlashes = 0;
      suppressStructuralEscapeTail = "";
      const scanText = rawSource ? rawSource.text : normalized;
      const scanStart = rawSource ? rawSource.rawEnds[openIdx]! : openIdx + 1;
      const afterClose = advanceContainer(scanText, scanStart);
      if (suppressContainerStack.length > 0) {
        suppressedTail = "";
        return true;
      }
      const afterContainer = scanText.slice(afterClose);
      if (!activateFromText(afterContainer)) {
        suppressedTail = afterContainer.slice(-STREAM_SUPPRESSED_TAIL_MAX);
      }
      return true;
    }
    if (pemMatch !== null) {
      const afterBegin = normalized.slice(pemMatch.index + pemMatch[0].length);
      const endMatch = PEM_END_PATTERN.exec(afterBegin);
      if (!endMatch) {
        suppressUntilPemEnd = true;
        pemEndTail = afterBegin.slice(-STREAM_PEM_END_TAIL_MAX);
        suppressedTail = "";
        return true;
      }
      const afterEnd = afterBegin.slice(endMatch.index + endMatch[0].length);
      if (!activateFromText(afterEnd)) {
        suppressedTail = afterEnd.slice(-STREAM_SUPPRESSED_TAIL_MAX);
      }
      return true;
    }
    if (containsSensitiveDiagnosticText(normalized)) {
      if (!fromStructural && STRUCTURAL_ASCII_ESCAPE_PATTERN.test(normalized)) {
        const mapped = decodeUnquotedStructuralEscapesWithMap(normalized);
        if (
          mapped.changed &&
          tryActivateNormalized(mapped.decoded, true, {
            text: normalized,
            rawStarts: mapped.rawStarts,
            rawEnds: mapped.rawEnds,
          })
        ) {
          return true;
        }
      }
      const quoteScanInput = rawSource ? rawSource.text : normalized;
      const quoteState = scanUnclosedQuotes(quoteScanInput, fromStructural);
      suppressUntilQuote = quoteState.quote;
      suppressEscapePending = quoteState.escapePending;
      suppressQuoteSlashes = quoteState.slashes;
      suppressQuoteIsStructural =
        quoteState.quote !== null && (rawSource ? quoteState.quoteIsStructural : fromStructural);
      suppressStructuralEscapeTail = suppressQuoteIsStructural ? quoteState.structuralTail : "";
      suppressQuoteKeyBuf =
        quoteState.quote !== null && quoteState.openText.length <= STREAM_KEY_BUF_MAX
          ? quoteState.openText
          : null;
      if (quoteState.quote === null) {
        const pendingMatch = SENSITIVE_PENDING_VALUE_END_PATTERN.exec(normalized);
        if (pendingMatch) {
          pendingSensitiveKeyPrefix = pendingMatch[0].trim();
          pendingKeyPrefixTail = "";
          suppressedTail = "";
        } else {
          suppressedTail = quoteState.trailingAfterClose.slice(-STREAM_SUPPRESSED_TAIL_MAX);
        }
      } else {
        suppressedTail = "";
      }
      return true;
    }
    const pendingMatch = SENSITIVE_PENDING_VALUE_END_PATTERN.exec(normalized);
    if (pendingMatch) {
      pendingSensitiveKeyPrefix = pendingMatch[0].trim();
      pendingKeyPrefixTail = "";
      suppressedTail = "";
      return true;
    }
    return false;
  };

  const activateFromText = (text: string): boolean => {
    const keyNormalized = decodeAsciiKeyEscapes(text);
    if (!keyNormalized) return false;
    if (tryActivateNormalized(keyNormalized, false)) {
      return true;
    }
    if (STRUCTURAL_ASCII_ESCAPE_PATTERN.test(keyNormalized)) {
      const mapped = decodeUnquotedStructuralEscapesWithMap(keyNormalized);
      if (mapped.changed) {
        if (
          tryActivateNormalized(mapped.decoded, true, {
            text: keyNormalized,
            rawStarts: mapped.rawStarts,
            rawEnds: mapped.rawEnds,
          })
        ) {
          return true;
        }
      } else {
        const incomplete = INCOMPLETE_STRUCTURAL_ESCAPE_SUFFIX.exec(keyNormalized);
        const pendingTail = incomplete ? compressStructuralEscapeTail(incomplete[0]) : "";
        const readyText = incomplete ? keyNormalized.slice(0, incomplete.index) : keyNormalized;
        const allDecoded = decodePrintableAsciiEscapes(readyText);
        if (allDecoded !== readyText && tryActivateNormalized(allDecoded, true)) {
          const containerAcceptsStructural =
            suppressContainerStack.length > 0 &&
            (suppressContainerQuote === null || suppressContainerQuoteIsStructural);
          if ((suppressQuoteIsStructural || containerAcceptsStructural) && pendingTail) {
            suppressStructuralEscapeTail = pendingTail;
          }
          return true;
        }
      }
    }
    return false;
  };

  const advanceOpenSuppression = (segment: string): void => {
    let cursor = segment;
    while (cursor.length > 0) {
      if (suppressUntilPemEnd) {
        const candidate = pemEndTail + cursor;
        const endMatch = PEM_END_PATTERN.exec(candidate);
        if (!endMatch) {
          pemEndTail = candidate.slice(-STREAM_PEM_END_TAIL_MAX);
          return;
        }
        suppressUntilPemEnd = false;
        pemEndTail = "";
        cursor = candidate.slice(endMatch.index + endMatch[0].length);
        if (activateFromText(cursor)) return;
        suppressedTail = cursor.slice(-STREAM_SUPPRESSED_TAIL_MAX);
        return;
      }
      if (suppressContainerStack.length > 0) {
        const containerCursor = suppressStructuralEscapeTail
          ? suppressStructuralEscapeTail + cursor
          : cursor;
        suppressStructuralEscapeTail = "";
        const afterClose = advanceContainer(containerCursor, 0);
        if (suppressContainerStack.length > 0) return;
        suppressContainerQuoteIsStructural = false;
        const leftover = containerCursor.slice(afterClose);
        cursor = leftover;
        if (activateFromText(cursor)) return;
        suppressedTail = cursor.slice(-STREAM_SUPPRESSED_TAIL_MAX);
        return;
      }
      if (suppressUntilQuote !== null) {
        const quoteCursor = suppressStructuralEscapeTail
          ? suppressStructuralEscapeTail + cursor
          : cursor;
        suppressStructuralEscapeTail = "";
        let closedEnd = -1;
        let consumedLen = quoteCursor.length;
        if (suppressUntilQuote === '"' || suppressUntilQuote === "'") {
          for (let i = 0; i < quoteCursor.length; i += 1) {
            const ch = quoteCursor[i]!;
            if (!suppressEscapePending && suppressQuoteIsStructural && ch === "\\") {
              const m = matchStructuralEscapeAt(quoteCursor, i);
              if (m !== null) {
                if (m.ch === suppressUntilQuote) {
                  suppressUntilQuote = null;
                  closedEnd = i + m.len;
                  break;
                }
                i += m.len - 1;
                continue;
              }
              if (INCOMPLETE_STRUCTURAL_ESCAPE_SUFFIX.test(quoteCursor.slice(i))) {
                suppressStructuralEscapeTail = compressStructuralEscapeTail(quoteCursor.slice(i));
                consumedLen = i;
                break;
              }
            }
            if (suppressEscapePending) {
              suppressEscapePending = false;
              continue;
            }
            if (ch === "\\") {
              suppressEscapePending = true;
              continue;
            }
            if (ch === suppressUntilQuote) {
              suppressUntilQuote = null;
              closedEnd = i + 1;
              break;
            }
          }
        } else {
          const qChar = suppressUntilQuote[1]!;
          for (let i = 0; i < quoteCursor.length; i += 1) {
            const ch = quoteCursor[i]!;
            if (ch === "\\") {
              suppressQuoteSlashes += 1;
              continue;
            }
            if (suppressQuoteSlashes > 0 && ch === qChar) {
              if (suppressQuoteSlashes % 4 === 1) {
                suppressUntilQuote = null;
                suppressQuoteSlashes = 0;
                closedEnd = i + 1;
                break;
              }
              suppressQuoteSlashes = 0;
              continue;
            }
            suppressQuoteSlashes = 0;
          }
        }
        if (closedEnd < 0) {
          if (suppressQuoteKeyBuf !== null) {
            const consumed = quoteCursor.slice(0, consumedLen);
            suppressQuoteKeyBuf =
              suppressQuoteKeyBuf.length + consumed.length <= STREAM_KEY_BUF_MAX
                ? suppressQuoteKeyBuf + consumed
                : null;
          }
          return;
        }
        suppressQuoteIsStructural = false;
        const closedPart = quoteCursor.slice(0, closedEnd);
        const rest = quoteCursor.slice(closedEnd);
        const keyCandidate =
          suppressQuoteKeyBuf !== null &&
          suppressQuoteKeyBuf.length + closedPart.length <= STREAM_KEY_BUF_MAX
            ? suppressQuoteKeyBuf + closedPart
            : "";
        suppressQuoteKeyBuf = null;
        const reconstructed = keyCandidate + rest;
        if (activateFromText(reconstructed)) return;
        suppressedTail = reconstructed.slice(-STREAM_SUPPRESSED_TAIL_MAX);
        return;
      }
      if (pendingSensitiveKeyPrefix !== null) {
        const rawCandidate = pendingKeyPrefixTail
          ? `${pendingKeyPrefixTail}${cursor}`
          : cursor.trimStart();
        const trimmed = rawCandidate.trim();
        if (trimmed.length === 0) {
          return;
        }
        const completeTail = INCOMPLETE_STRUCTURAL_ESCAPE_SUFFIX.exec(trimmed);
        if (completeTail !== null && completeTail.index === 0) {
          pendingKeyPrefixTail = compressStructuralEscapeTail(trimmed);
          return;
        }
        const prefix = pendingSensitiveKeyPrefix;
        pendingSensitiveKeyPrefix = null;
        pendingKeyPrefixTail = "";
        const mapped = decodeUnquotedStructuralEscapesWithMap(trimmed);
        if (/^[}\],]/.test(mapped.decoded)) {
          if (activateFromText(cursor)) return;
          suppressedTail = cursor.slice(-STREAM_SUPPRESSED_TAIL_MAX);
          return;
        }
        if (mapped.changed) {
          const combinedRaw = `${prefix} ${trimmed}`;
          const offset = prefix.length + 1;
          const combinedStarts: Array<number> = [];
          const combinedEnds: Array<number> = [];
          for (let k = 0; k < offset; k += 1) {
            combinedStarts.push(k);
            combinedEnds.push(k + 1);
          }
          for (let k = 0; k < mapped.rawStarts.length; k += 1) {
            combinedStarts.push(mapped.rawStarts[k]! + offset);
            combinedEnds.push(mapped.rawEnds[k]! + offset);
          }
          if (
            tryActivateNormalized(`${prefix} ${mapped.decoded}`, true, {
              text: combinedRaw,
              rawStarts: combinedStarts,
              rawEnds: combinedEnds,
            })
          ) {
            return;
          }
        }
        if (activateFromText(`${prefix} ${trimmed}`)) return;
        suppressedTail = cursor.slice(-STREAM_SUPPRESSED_TAIL_MAX);
        return;
      }
      return;
    }
  };

  const onNewlineBoundary = (): void => {
    suppressEscapePending = false;
    suppressQuoteSlashes = 0;
    suppressQuoteKeyBuf = null;
    suppressStructuralEscapeTail = "";
    suppressContainerEscape = false;
    suppressContainerSlashes = 0;
    pendingKeyPrefixTail = "";
    pemEndTail = "";
    if (!isMultilineSuppressed()) {
      suppressedTail = "";
    }
  };

  return {
    processChunk(decoded: string) {
      // Strip ECMA-48 ANSI escapes with O(1) streaming state before multiline secret tracking.
      const normalizedChunk = consumeAnsiChunk(decoded, true);
      const normalized = partialLine + normalizedChunk;
      const parts = normalized.split(/\r\n|\r|\n/);
      const completed = parts.slice(0, -1);
      const rawPartial = parts[parts.length - 1] ?? "";
      const wasSuppressed = suppressCurrentLine;

      if (completed.length > 0) {
        suppressCurrentLine = false;
        if (wasSuppressed) {
          if (isMultilineSuppressed()) {
            advanceOpenSuppression(completed[0]!);
          } else {
            activateFromText(suppressedTail + completed[0]!);
          }
          onNewlineBoundary();
        }
      }

      const candidateCompleted = wasSuppressed ? completed.slice(1) : completed;
      const safeCompleted: Array<string> = [];
      for (const completedLine of candidateCompleted) {
        if (isMultilineSuppressed()) {
          advanceOpenSuppression(completedLine);
          onNewlineBoundary();
          continue;
        }
        if (activateFromText(completedLine)) {
          onNewlineBoundary();
          continue;
        }
        safeCompleted.push(completedLine);
      }

      if (isMultilineSuppressed()) {
        advanceOpenSuppression(rawPartial);
        suppressCurrentLine = true;
        partialLine = "";
        return { safeCompleted, safePartial: null };
      }

      if (suppressCurrentLine) {
        const combinedSuppressed = suppressedTail + rawPartial;
        if (!activateFromText(combinedSuppressed)) {
          suppressedTail = combinedSuppressed.slice(-STREAM_SUPPRESSED_TAIL_MAX);
        }
        partialLine = "";
        return { safeCompleted, safePartial: null };
      }

      const overflowed = rawPartial.length > options.maxPartialLength;
      if (overflowed || activateFromText(rawPartial)) {
        suppressCurrentLine = true;
        if (overflowed && !isMultilineSuppressed()) {
          activateFromText(rawPartial);
          if (!isMultilineSuppressed() && suppressedTail.length === 0) {
            suppressedTail = rawPartial.slice(-STREAM_SUPPRESSED_TAIL_MAX);
          }
        }
        partialLine = "";
        return { safeCompleted, safePartial: null };
      }

      partialLine = rawPartial;
      return { safeCompleted, safePartial: partialLine };
    },

    noteDroppedPrefix(dropped: string) {
      const cleaned = consumeAnsiChunk(dropped, false);
      if (isMultilineSuppressed()) {
        advanceOpenSuppression(cleaned);
        suppressCurrentLine = true;
        return;
      }
      const combined = suppressedTail + cleaned;
      if (activateFromText(combined)) {
        suppressCurrentLine = true;
        return;
      }
      suppressCurrentLine = true;
      suppressedTail = combined.slice(-STREAM_SUPPRESSED_TAIL_MAX);
    },

    sanitizeCompleteLine(line: string, maxLength: number): string {
      const cleaned = consumeAnsiChunk(line, false);
      if (isMultilineSuppressed()) {
        advanceOpenSuppression(cleaned);
        onNewlineBoundary();
        suppressCurrentLine = false;
        return "[REDACTED]";
      }
      if (suppressCurrentLine) {
        activateFromText(suppressedTail + cleaned);
        onNewlineBoundary();
        suppressCurrentLine = false;
        return "[REDACTED]";
      }
      if (activateFromText(cleaned)) {
        onNewlineBoundary();
        return redactDiagnosticText(cleaned, maxLength);
      }
      return cleaned.length <= maxLength ? cleaned : cleaned.slice(0, maxLength);
    },
  };
}

export interface RedactedErrorDiagnostic {
  readonly errorTag?: string;
  readonly exitCode?: number;
  readonly detail?: string;
  readonly causeDetail?: string;
}

function readRawMessage(value: unknown): string | undefined {
  if (typeof value === "string") return value;
  if (typeof value === "object" && value !== null) {
    const record = value as Record<string, unknown>;
    if (typeof record.detail === "string" && record.detail.trim().length > 0) {
      return record.detail;
    }
    if (typeof record.message === "string" && record.message.trim().length > 0) {
      return record.message;
    }
  }
  if (value instanceof Error) return value.message;
  return undefined;
}

export function redactDiagnosticError(input: unknown): RedactedErrorDiagnostic {
  const value = Cause.isCause(input) ? Cause.squash(input) : input;
  const record =
    typeof value === "object" && value !== null ? (value as Record<string, unknown>) : undefined;
  const errorTag =
    record && typeof record._tag === "string"
      ? record._tag
      : value instanceof Error
        ? value.name
        : undefined;
  const exitCode =
    record && typeof record.exitCode === "number"
      ? record.exitCode
      : record && typeof record.code === "number"
        ? record.code
        : undefined;
  const rawDetail = readRawMessage(value);
  const rawCause = record && "cause" in record ? readRawMessage(record.cause) : undefined;
  const detail =
    rawDetail && rawDetail.trim().length > 0 ? redactDiagnosticText(rawDetail) : undefined;
  const causeDetail =
    rawCause && rawCause.trim().length > 0 && rawCause !== rawDetail
      ? redactDiagnosticText(rawCause)
      : undefined;
  return {
    ...(errorTag ? { errorTag } : {}),
    ...(exitCode !== undefined ? { exitCode } : {}),
    ...(detail ? { detail } : {}),
    ...(causeDetail ? { causeDetail } : {}),
  };
}

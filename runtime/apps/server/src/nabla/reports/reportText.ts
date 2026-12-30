import {
  NABLA_REPORT_AREAS,
  NABLA_REPORT_LIMITS,
  type NablaMcpReportProblemInput,
} from "@nabla-engine/contracts";
import {
  NABLAENGINE_MCP_TOOL_NAMES,
  resolveEngineMcpToolId,
} from "@nabla-engine/shared/engineMcpToolPresentation";
import { redactDiagnosticText, stripAnsiEscapes } from "../diagnosticLog.ts";
import {
  asksForSecret,
  closingLines,
  dropped,
  type KnownSecrets,
  learnSecrets,
  maskKnown,
  maskSecrets,
  ruleLine,
} from "./reportSecrets.ts";
import { keptShape, knownWord } from "./reportWords.ts";

export interface ReportNames {
  readonly remotes?: readonly string[];
  readonly user: readonly string[];
  readonly computer: readonly string[];
  readonly project: readonly string[];
  readonly agent: readonly string[];
}

const productWords = new Set([
  "nabla",
  "app",
  "agent",
  ...NABLA_REPORT_AREAS,
  ...NABLAENGINE_MCP_TOOL_NAMES,
]);
const marker = /<(?:path|user|computer|project|agent|url|email|secret|code)>/gu;
const url = /(?:(?<![\w+.-])(?!file:)[a-z][\w+.-]{1,31}:\/\/|git@)[^\s<>"`]+/giu;
const email = /(?<![\p{L}\p{N}_.+%'-])(?:[\p{L}\p{N}_.+%'-]+|"[^"\r\n]+")@\s*[\p{L}\p{N}_.-]+/gu;
const markdownLink = /\[[^[\]\r\n]*\]\((mailto:)?[^()\r\n]*\)/giu;

function removeLinks(text: string) {
  return text
    .replace(markdownLink, (_, mail: string | undefined) => (mail ? "<email>" : "<url>"))
    .replace(url, "<url>");
}

const spelledEmail = /(?<![\w.+-])[\w.+-]+\s*\[at\]\s*[\w.-]+(?:\s*\[dot\]\s*[\w-]+)+/giu;
const mention = /(?<![\w@])@[\p{L}\p{N}_.-]+/gu;
// The app cuts the whole word around an `@` (`_EMAIL`). Part of a password may not outlive that cut.
const atWord =
  /(?<![^\s@<>"',;])(?:"[^"\r\n]+"|[^\s@<>"',;]+(?:'[^\s@<>"',;]+)*)(?:@+[^\s@<>"',;]*)+/gu;
const mailbox =
  /^(?:mailto:)?(?:"[^"]+"|[\p{L}\p{N}_.+%'-]+)@[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)*$/u;

function removeAtWords(text: string) {
  return text.replace(atWord, (match, at: number) => {
    const lead = /^[([{*~_]*/u.exec(match)![0];
    const word = match.slice(lead.length).replace(/[)\]}*~.:!?]+$/u, "");
    if (word.startsWith("@")) return match;
    if (mailbox.test(word)) return lead + "<email>" + match.slice(lead.length + word.length);
    // An address wrapped after its `@` is left for the next rule.
    if (match.endsWith("@") && /^\s+[\w-]+\.\p{L}/u.test(text.slice(at + match.length, at + 80)))
      return match;
    return lead + "<secret>";
  });
}
// A space is legal even in the last path component. Prefer dropping trailing prose to leaking a name.
const absolute =
  /(?:file:\/+|(?<![\w+./-])\/\/(?=[\p{L}\p{N}_])|\\\\(?:\?\\)?|[a-z]:[\\/]|(?:~[\w.-]*|%\w+%|\$(?:env:)?\w+|\$\{(?:env:)?\w+\})[\\/]|(?<![\p{L}\p{N}_+./-])\/(?!api(?:\/|\b))(?=[\p{L}\p{N}_.-]))[^\r\n"`|]*(?:(?:(?<=[\\/])\r?\n|\r?\n[ \t]*[\w.-]+\\)[^\r\n"`|]*)?/giu;
// Consume each candidate once. Retrying at every slash on a long line would be quadratic.
const relative = /(?<![\p{L}\p{N}_.\\/-])(?!and\/or\b)[\p{L}\p{N}_.-]+[\\/][^\r\n"`<>|,;]*/giu;
const remotePath = /(?<![\w.-])[\w.-]+:[\w.-]+\/\S+/gu;
const userInfo = /(?<!\S)[^\s:@/"'<>]+:[^\s@"'<>]{3,}@[^\s"'<>]+/gu;
const issueReference = /(?<![\w./-])[\w.-]+\/[\w.-]+#\d+/gu;
const throughExtension = /^.*\.\p{L}[\p{L}\p{N}]*(?=$|[\s.'!?:)])/u;
// Four octets, five or more hex groups or `::`: a version, a clock time and `std::vector` stay.
const ipv4 =
  /(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d?\d)(?::\d+)?(?![\p{Ll}\p{Lu}\p{N}_]|\.\d)/gu;
const networkLabel = /\b(?:(?:\d{1,3}\.){4}\d{1,3}|ip(?:-\d{1,3}){4}|(?:\d{1,3}\.){3}x)\b/giu;
const ipv6 =
  /(?<![\p{L}\p{N}_.:])(?:[\da-f]{1,4}(?::[\da-f]{1,4}){4,7}|(?:[\da-f]{1,4}(?::[\da-f]{1,4}){0,6})?::(?:[\da-f]{1,4}(?::[\da-f]{1,4}){0,6})?)(?![\p{Ll}\p{Lu}\p{N}_:]|\.\d)/giu;
// A label can introduce a quoted value, an entire table cell or a passphrase with spaces.
// Keep the label for diagnosis but do not try to infer where its value ends on that line.
const english =
  /(?:api|secret|access|private|encryption|signing)[ _-]?key|access token|password|passwd|passphrase|passcode|pwd?|secret|(?<!unexpected[ \t])token|bearer/u;
const environment =
  /[\w.-]+[_-](?:pass(?:word|wd|phrase|code)?|pwd?|token|secret|key(?:[_-]?(?:id|base))?|pat|pin|otp|jwt|auth)/u;
const korean = /(?:비밀번호|비번|암호|패스워드|토큰|(?:API|인증|비밀|시크릿)[ \t]*키)[은는]?/u;
const labels = "(?<![\\w.-])(?:" + english.source + "|" + korean.source + ")";
const plural =
  /(?:passwords|secrets|tokens|credentials?|(?:seed|recovery)[ _-]phrase|(?:recovery|backup)[ _-]codes?|복구[ \t]*코드)/u;
const assignment = new RegExp(
  "(?:" +
    labels +
    "|(?<![\\w.-])" +
    plural.source +
    "|(?<![\\w.-])" +
    environment.source +
    String.raw`)["'*]*(?:[ \t]+\[None\])?[ \t]*(?:[:=|]|->)`,
  "iu",
);
const shortAssignment = /(?<![\w.-])(?:pass|pin|pat|otp|jwt|auth)[ \t]*=/u;
const argument = /(?<!\S)(?:-[pu]|--(?:key|password|token|passphrase)[ \t]|--user[ \t](?=\S+:\S))/u;
const element = /<(?:password|passwd|token|api[_-]?key)>/u;
const labelled = new RegExp(
  "((?:" +
    [assignment, shortAssignment, argument, element].map((rule) => rule.source).join("|") +
    String.raw`)[ \t]*)(?![ \t]|<secret>(?:\s|$))(.*)$`,
  "iu",
);
const openValue = /^(?:\[[^\]]*$|\{[^}]*$|\([^)]*$|"[^"]*$|'[^']*$|\x60[^\x60]*$)/u;
const labelAtEnd = new RegExp(
  "(?:" +
    labels +
    "|" +
    plural.source +
    "|(?<![\\w.-])" +
    environment.source +
    String.raw`)["'*]*[ \t]*([:=]?)[ \t]*$`,
  "iu",
);

/** `Confirm password`, `client secret=`: one more label where the value could stand. */
function onlyLabel(line: string) {
  const match = line.length < 200 ? labelAtEnd.exec(line) : null;
  if (!match) return false;
  const before = line.slice(0, match.index).trim();
  return (
    match[1] !== "" || before.split(/\s+/u).every((word) => !/\d/u.test(word) && plainPhrase(word))
  );
}
const plainPhrase = (word: string) => !/[a-z]/iu.test(word) || knownWord(word);

/** `password | note |` behind `api key |` names more columns. The rows below hold the values. */
const headerCells = (cells: string) =>
  anyLabel.test(cells) &&
  cells.split(/[|\s]+/u).every((word) => !/\d/u.test(word) && plainPhrase(word));
const anyLabel = new RegExp(labels + "(?![\\w-])", "iu");

const proseValue = /"[^"]*"?|'[^']*'?|\x60[^\x60]*\x60?|\([^)]*\)?|\[[^\]]*\]?|\{[^}]*\}?|\S+/u;
const prose = new RegExp(
  "(" + labels + String.raw`[ \t]+(?:(is|was)[ \t]+)?)(` + proseValue.source + ")",
  "giu",
);
const statusWord =
  /^(?:empty|wrong|blank|missing|required|optional|invalid|hidden|correct|expired|valid|visible|incorrect|reset|lost|saved|unset|unknown|unchanged|broken|weak|gone|disabled|enabled|accepted|rejected|refused|ignored|stored|encrypted|masked|changed|updated|attached|above|below|here)$/iu;

function redactProse(line: string) {
  let open: string | undefined;
  const text = line.replace(
    prose,
    (match, label: string, verb: string | undefined, token: string, index: number) => {
      if (/^(?:[<:=|]|[&+]$)/u.test(token)) return match;
      if (openValue.test(token)) {
        open = token;
        return label + "<secret>";
      }
      const word = token.replace(/[.,;:?]+$/u, "");
      // The value comes after the scheme, and the last filter knows its shape.
      if (/^(?:bearer|basic)$/iu.test(word)) return match;
      const plain = word.replace(/["'\x60!]+$/u, "");
      if (statusWord.test(plain)) return match;
      const koreanLabel = /[가-힣]/u.test(label);
      if (koreanLabel && (!/^["'`]?[a-z\d]/iu.test(word) || /^\d+[가-힣]/u.test(word)))
        return match;
      const tail = line.slice(index + match.length).trim();
      const terminal = verb ? !tail : koreanLabel && (!tail || tail === "이야");
      // What ends "my password is" is a value, unless it is one of the states above.
      if (!terminal && (keptShape(word) || knownWord(plain))) return match;
      const value =
        /[^a-zA-Z가-힣]/u.test(word) ||
        (/[a-z]/u.test(word) && /[A-Z]/u.test(word)) ||
        (terminal && /^[a-z]+$/u.test(word));
      return value ? label + "<secret>" : match;
    },
  );
  return { text, open };
}

const keyPrefix =
  /(?:\bsk-|gh[pousr]_|github_pat_|glpat-|xox[baprs]-|AKIA|ASIA|AIza|nck_|niv_|(?:nsec|ncryptsec)1|eyJ|AGE-SECRET-KEY-1)/u;

function secretWord(word: string) {
  return (
    word.length >= 32 ||
    (word.length >= 16 && /[a-z]/u.test(word) && /[A-Z]/u.test(word) && /\d/u.test(word)) ||
    keyPrefix.test(word)
  );
}

// Let name, address and path filters see whole continuations before dropping remaining fragments.
// Input cannot contain U+00AD after visible(), and diagnostic redaction preserves it.
const continuation = /\u00ad(?:[\w.+/=-]+(?:[:;,@#][\w.+/=-]+)*)?/gu;

function redactLabelled(source: string) {
  const closing = closingLines(source);
  let through = -1;
  let offset = 0;
  let labelIndent = 0;
  let several = false;
  let wrapped = false;
  let paragraph = false;
  let valueIndent: "pending" | number | undefined;
  const lines = source.split("\n");
  return lines
    .map((line, index) => {
      const start = offset;
      offset += line.length + 1;
      if (index <= through) return dropped;
      // A bracket that never closes holds its value up to the next blank line.
      const open = (value: string, at: number) => {
        const close = /^[[({]/u.test(value) ? closing.get(start + at) : undefined;
        if (close === undefined) return /^[[({]/u.test(value) || openValue.test(value);
        through = close > index ? close : through;
        return false;
      };
      if (!line.trim()) {
        paragraph = false;
        wrapped = false;
        if (valueIndent !== "pending") valueIndent = undefined;
        return line;
      }
      if (paragraph) return dropped;
      const indent = line.length - line.trimStart().length;
      if (valueIndent !== undefined && !(valueIndent === "pending" && onlyLabel(line))) {
        if (valueIndent === "pending") {
          paragraph = open(line.trimStart(), indent);
          // Everything under `secrets:` or `password:` with its own keys is one, not only the first line.
          if (several || /^["']?[\w-]+["']?[ \t]*:/u.test(line.trimStart()))
            valueIndent = Math.min(indent, labelIndent);
          else valueIndent = indent;
          if (paragraph) valueIndent = undefined;
          return dropped;
        }
        if (indent > valueIndent) return dropped;
        valueIndent = undefined;
      }
      if (line.includes(",") && /\bsecret[ _-]*access[ _-]*key\b/iu.test(line)) {
        paragraph = true;
        return "<secret>";
      }
      let splitValue = false;
      const assigned = line.replace(labelled, (all, label: string, value: string, at: number) => {
        // A header names its columns, also when the label stands in the last one.
        const header = value ? headerCells(value) : ruleLine.test(lines[index + 1]?.trim() ?? "");
        if (header && /\|[ \t]*$/u.test(label)) return all;
        if (!value || /^[|>][-+]? *$/u.test(value)) {
          valueIndent = "pending";
          labelIndent = indent;
          several = /phrase/iu.test(label) || plural.test(label.toLowerCase());
        } else if (open(value, at + label.length)) paragraph = true;
        else splitValue = /^[\w.+/=-]+[ \t\\]*$/u.test(value);
        return label + "<secret>";
      });
      const masked = assigned
        .replace(
          /(\b(?:PIN|OTP)[ \t]*:[ \t]*|인증[ \t]*번호[은는이가을를]?[ \t:]{1,9})\d{4,8}(?!\d)/giu,
          "$1<secret>",
        )
        .replace(/\d{8,12}:[\w-]{24,}/gu, "<secret>")
        .replace(/[\w.+/-]+={0,2}/gu, (word) => (secretWord(word) ? "<secret>" : word));
      const { text: redacted, open: opened } = redactProse(masked);
      if (opened !== undefined && open(opened, line.indexOf(opened))) paragraph = true;
      const next = wrapped && /^[ \t>│]*[\w+/=-]/u.test(redacted);
      wrapped =
        !paragraph &&
        valueIndent === undefined &&
        (splitValue ||
          (assigned === line && /(?:<secret>|\bBearer[ \t]+[\w.+/=-]+)[ \t\\]*$/iu.test(masked)) ||
          (next && /^[ \t>│]*[\w.+/=-]+[ \t\\]*$/u.test(redacted)));
      return next ? redacted.replace(/^[ \t>│]*/u, "$&\u00ad") : redacted;
    })
    .join("\n");
}

const hostname =
  /(?<![\p{L}\p{N}_./\\-])[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)*\.(?:com|net|org|edu|gov|kr|jp|cn|uk|de|fr|eu|io|dev|ai|app|co|me|cloud|site|xyz|test|local|lan|internal|corp|intra|home|svc)(?![\p{Ll}\p{Lu}\p{N}_-]|\.[\p{L}\p{N}])/giu;
const hostPort = /(?<![\w.:/-])(?!localhost:)[a-z_][\w.-]*:\d{1,5}(?![\w.:])(?:\/\S*)?/giu;
const macAddress = /\b(?:[\da-f]{2}-){5}[\da-f]{2}\b/giu;
const personalNumber =
  /(?<!\d)(?:(?:\+82[ .-]?|0)(?:1[016789]|2|[3-6]\d|70)[ .-]?\d{3,4}[ .-]?\d{4}|\d{6}[- ]?[1-8]\d{6}|\d{4}(?:[ -]\d{4}){3})(?!\d)/gu;
const filename =
  /(?<![\p{L}\p{N}_./\\-])[\p{L}\p{N}_.-]+\.(?:[cm]?[jt]sx?|py|rs|go|java|cpp|cs|html?|css|sh|ps1|json|ya?ml|toml|md|txt|csv|log|pdf|doc[xm]?|xls[xm]?|ppt[xm]?|hwpx?|od[stp]|rtf|pages|numbers|kt|swift|sql|ipynb|db|env|pem|png|jpe?g|zip)\b/giu;

function normalize(value: string) {
  let text = visible(value);
  // Decode byte runs separately. Bound nested escapes and withhold any still-encoded input.
  for (let i = 0; i < 4; i++) {
    if (!/%[\da-f]{2}/iu.test(text)) return text;
    text = visible(
      text.replace(/(?:%[\da-f]{2})+/giu, (bytes) =>
        Buffer.from(bytes.replaceAll("%", ""), "hex").toString("utf8"),
      ),
    );
  }
  return /%[\da-f]{2}/iu.test(text) ? "<secret>" : text;
}

function visible(value: string) {
  return (
    stripAnsiEscapes(value)
      .replace(/[₩¥∖]/gu, "\\")
      .replace(/⁄/gu, "/")
      .replace(/<wbr\s*\/?>/giu, "")
      .replace(/&#(x[\da-f]{1,6}|\d{1,7});/giu, (_, code: string) =>
        String.fromCodePoint(Math.min(0x10ffff, Number(code.replace(/^x/iu, "0x")))),
      )
      .replace(/[\u{1d400}-\u{1d7ff}]/gu, (symbol) => symbol.normalize("NFKC"))
      .replace(/[\p{Default_Ignorable_Code_Point}\p{Cf}\p{Cs}]/gu, "")
      .replace(/[\p{Zl}\p{Zp}]/gu, "\n")
      .replace(/(?![\r\n\t])\p{Cc}/gu, "")
      .replace(/[\uff01-\uff5e]/gu, (wide) => String.fromCharCode(wide.charCodeAt(0) - 0xfee0))
      // Bound work in NFC, nested diagnostic strings and the app's second pass. Never split a key.
      .replace(/(?<!\S)(?=\S{129})(?:\S*[\\/][^\r\n]*|\S+)/gu, "<secret>")
      .normalize("NFC")
  );
}

function escapeLiteral(name: string) {
  return name.replace(/[.*+?^${}()|[\]\\]/gu, "\\$&");
}

function nameFilter(names: ReportNames) {
  const replacements = new Map<string, string>();
  for (const key of ["user", "computer", "project", "agent"] as const) {
    for (const raw of names[key]) {
      const name = normalize(raw).trim();
      if (!name || productWords.has(name.toLowerCase())) continue;
      const words = name.split(/[\s_-]+|(?<=\p{Ll})(?=\p{Lu})/u);
      const aliases = [name, ...[" ", "-", "_", ""].map((joiner) => words.join(joiner))];
      if (/^\p{Script=Hangul}+$/u.test(name)) aliases.push([...name].join(" "));
      for (const alias of aliases) {
        const lower = alias.toLowerCase();
        if (lower && !productWords.has(lower)) replacements.set(lower, "<" + key + ">");
      }
    }
  }
  const alternatives = [...replacements.keys()]
    .sort((a, b) => b.length - a.length)
    .map((name) => {
      const literal = escapeLiteral(name).replace(/ +/gu, "\\s+");
      // Letters without case, such as Hangul, run on: a particle after a name is not part of it.
      return /\p{Lo}/u.test(name)
        ? literal
        : "(?<![\\p{Ll}\\p{Lu}])" + literal + "(?=s?(?![\\p{Ll}\\p{Lu}]))";
    });
  if (!alternatives.length) return (text: string) => text;
  const pattern = new RegExp(marker.source + "|" + alternatives.join("|"), "giu");
  return (text: string) =>
    text.replace(
      pattern,
      (word) => replacements.get(word.toLowerCase().replace(/\s+/gu, " ")) ?? word,
    );
}

const authHeading = /(?<![\w.-])auth(?=[ \t]*:[ \t]+([a-z-]+)[ \t]+[a-z][^\d\r\n{}[\]"'=:]*$)/gimu;
// Match the label in any case without folding uppercase values into ordinary words.
const tokenDescription =
  /(?<![\w.-])[Tt][Oo][Kk][Ee][Nn](?=[ \t]+([a-z]{1,14}|Bearer|Basic)(?:[ \t:;,]|[.!?]?$))/gmu;
const plainMention = /(?<![\w.-])bearer(?=[ \t]+header\b)|(?<=\bunexpected[ \t])token\b/giu;

const keepKnown = (match: string, word: string) => (knownWord(word) ? match + "\u2060" : match);

/** A text and those around it that can say what it holds, such as the question it answers. */
export interface ReportSource {
  readonly text: string;
  readonly around?: readonly string[];
}

// A question stands near the end. Long replies are not read whole for it.
const asked = (text: string, around?: readonly string[]) =>
  around &&
  asksForSecret(
    text,
    around.map((one) => normalize(one.slice(-4096))),
  );
const plainLines = (text: string) => normalize(text).replace(/\r\n?/gu, "\n");

/** `sources` are the texts of the whole report: a secret labelled in one is removed from all. */
export function reportText(names: ReportNames, sources: readonly ReportSource[] = []) {
  const shared: KnownSecrets = new Map();
  for (const source of sources) {
    const text = plainLines(source.text);
    learnSecrets(shared, text, asked(text, source.around));
  }
  const removeNames = nameFilter(names);
  const remotes = names.remotes
    ?.filter(Boolean)
    .map((remote) => new RegExp(escapeLiteral(normalize(remote)), "giu"));
  return (
    raw: string,
    field?: keyof typeof NABLA_REPORT_LIMITS,
    around?: readonly string[],
  ): string => {
    const lines = plainLines(raw);
    const answers = asked(lines, around);
    const own: KnownSecrets = new Map();
    learnSecrets(own, lines, answers);
    let source = plainLines(removeLinks(raw));
    // Dense escaped strings can expand recursively even when the runs are short.
    if ((source.match(/\\(?:u[\da-f{]|x[\da-f])/giu)?.length ?? 0) > 64) return "<secret>";
    for (const remote of remotes ?? []) source = source.replace(remote, "<url>");
    // Replace whole paths and addresses before an opaque component can split them.
    const addresses = removeLinks(source)
      .replace(userInfo, "<url>")
      .replace(absolute, "<path>")
      .replace(remotePath, "<path>");
    const withoutAddresses = removeAtWords(addresses)
      .replace(issueReference, "<project>")
      .replace(spelledEmail, "<email>")
      .replace(email, "<email>")
      .replace(mention, "<user>")
      .replace(/(\bgit user:[ \t]*)[^\r\n]+/giu, "$1<user>");
    const text = redactLabelled(withoutAddresses)
      .replace(relative, (candidate) => {
        const clipped = candidate.replace(throughExtension, "<path>");
        if (clipped !== candidate) return clipped;
        return candidate.replace(/\S+/gu, (word) => {
          if (/^(?:\d{4}\/\d{1,2}\/\d{1,2}|\d{1,2}\/\d{1,2}\/\d{4})[.!?]?$/u.test(word))
            return word;
          return /^(?:(?:\.{1,2}|src|lib|docs|tests|feat|fix)[\\/]|[^\\/]+[\\/][^\\/]+[\\/]|[^\\/]+\\)/iu.test(
            word,
          )
            ? "<path>"
            : word;
        });
      })
      .replace(filename, "<path>")
      .replace(personalNumber, "<secret>")
      .replace(/\b(?:org|thread|run)[_-][\da-f]{12,}\b/giu, "<secret>")
      .replace(ipv4, "<computer>")
      .replace(networkLabel, "<computer>")
      .replace(ipv6, "<computer>")
      .replace(macAddress, "<computer>")
      .replace(hostPort, "<url>")
      .replace(hostname, "<url>");
    // Diagnostic logs also treat headings and ordinary descriptions of tokens as credentials.
    // visible() removes U+2060 from input.
    // A rule for values must not split a path or a name before its own filter has seen all of it.
    const diagnostic = maskSecrets(removeNames(maskKnown(text, own, shared)), answers)
      .replace(authHeading, keepKnown)
      .replace(tokenDescription, keepKnown)
      .replace(plainMention, "$&\u2060");
    const clean = redactDiagnosticText(diagnostic, Number.MAX_SAFE_INTEGER)
      .replaceAll("\u2060", "")
      .replace(/\[REDACTED(?:_KEY)?\]|<redacted>/giu, "<secret>")
      .replace(continuation, "");
    if (field === undefined) return clean;
    const line = field === "title" ? clean.replace(/\s+/gu, " ") : clean;
    const limit = NABLA_REPORT_LIMITS[field];
    if (line.length <= limit) return line;
    const clipped = Array.from(line).slice(0, limit).join("");
    return clipped.replace(/<[a-z]*$/u, "").trimEnd();
  };
}

const stepSources = ({ steps }: NablaMcpReportProblemInput) =>
  steps?.map((text, i) => ({ text, around: steps.slice(Math.max(0, i - 5), i) }));

export function fieldSources(input: NablaMcpReportProblemInput): ReportSource[] {
  const { title, happened, expected = "", workaround = "", steps = [] } = input;
  const fields = [title, happened, expected, workaround];
  return [
    ...fields.map((text) => ({ text })),
    ...(stepSources(input) ?? []),
    // The title can name what the next field holds, so they are read as one text as well.
    { text: [...fields, ...steps].join("\n") },
  ];
}

export function cleanReport(
  input: NablaMcpReportProblemInput,
  names: ReportNames,
  clean = reportText(names, fieldSources(input)),
): NablaMcpReportProblemInput & { readonly expected: string } {
  const workaround = clean(input.workaround ?? "", "workaround");
  const steps = stepSources(input)
    ?.map(({ text, around }) => clean(text, "step", around))
    .filter(Boolean);
  const tool = resolveEngineMcpToolId(input.tool);
  const code =
    input.code && /^[a-z][a-z0-9_]{0,63}$/u.test(input.code) && clean(input.code) === input.code
      ? input.code
      : undefined;
  return {
    kind: input.kind,
    area: input.area,
    severity: input.severity,
    title: clean(input.title, "title"),
    happened: clean(input.happened, "happened"),
    // Nabla refuses a report without this field; an empty one passes.
    expected: clean(input.expected ?? "", "expected"),
    ...(workaround && { workaround }),
    ...(steps?.length && { steps }),
    ...(tool && { tool }),
    ...(code && { code }),
  };
}

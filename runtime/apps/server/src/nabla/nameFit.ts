/**
 * How the words on a thing fit what an agent calls it. `whole` is the same text, and `said` differs
 * only in what a screen adds. `begins` goes on with more words, which may make it another thing:
 * `Delete all` is not `Delete`. `near` is good for a suggestion and no more.
 */
export type NameFit = "whole" | "said" | "begins" | "near";

/** Longer than what is written on a button: a headline, or all the words of a card. */
export const LABEL_CHARS = 40;

/** Either side may lack these: `저장(S)`, `저장하기`, `Copy Ctrl+C`, `Cart (3)`. */
const ADDED =
  /^(?:하기)?(?:\s*(?:\((?:[a-z]|\d+)\)|\(?(?:(?:alt|cmd|ctrl|shift)\s*\+\s*|[⌘⌥⇧⌃]\s*)+[^\s()]{1,9}\)?|…|\.{3}|[:：*]))*$/u;
/** Signs and figures beside a name: `Cart 3개`, `Next →`. `Zoom +` and `Zoom -` are not `Zoom`. */
const BESIDE = /^[\s([](?:[^\p{L}+&/−-]|(?<=\d)\p{L}{1,2}(?!\p{L}))*$/u;

const fold = (text: string) =>
  text
    .replace(/&(?=[\p{L}\p{N}])/gu, "")
    .replace(/\s+/gu, " ")
    .trim()
    .toLowerCase();
const unmarked = (text: string) => text.replace(/(?:\s|…|\.{3}|[:：*])+$/u, "");
const lettersOf = (text: string) => text.replace(/\P{L}+/gu, "");

/** What follows a name in a text, whatever the spaces in both. */
export const restAfter = (text: string, name: string) => {
  let at = 0;
  for (const char of name) {
    if (char === " ") continue;
    if (text[at] === " ") at += 1;
    if (!text.startsWith(char, at)) return undefined;
    at += char.length;
  }
  return text.slice(at);
};

export const nameFitter = (name: string) => {
  const said = fold(name);
  const words = unmarked(said);
  const letters = lettersOf(said);
  const endsInNumber = /\d$/u.test(words);

  const fitOf = (label: string): NameFit | undefined => {
    const more = restAfter(label, words);
    if (more === undefined) {
      const less = restAfter(words, label);
      return less !== undefined && ADDED.test(less) ? "said" : undefined;
    }
    if (ADDED.test(more)) return "said";
    if (BESIDE.test(more) && !(endsInNumber && /\d/u.test(more))) return "said";
    const goesOn = /^[\p{L}\p{N}+#]/u.test(more) || (endsInNumber && /^[.,:/-]\d/u.test(more));
    // A number says nothing of what it begins, as 12 does in 12:30.
    return goesOn || letters === "" ? undefined : "begins";
  };

  return (text: string): NameFit | undefined => {
    const shown = fold(text);
    if (shown === "" || said === "") return undefined;
    if (restAfter(shown, said) === "") return "whole";
    const label = unmarked(shown);
    const fit = words === "" || label === "" ? undefined : fitOf(label);
    if (fit !== undefined) return fit;
    const other = lettersOf(shown);
    const isNear =
      letters.length > 1 &&
      other.length > 1 &&
      (letters.includes(other) || other.includes(letters));
    return isNear ? "near" : undefined;
  };
};

const PICKED = { command: ["whole", "said"], option: ["whole", "said", "begins"] } as const;

/** The one a name means: what is called that, or else the only option that begins with it. */
export const pickByName = <Entry>(
  entries: ReadonlyArray<Entry>,
  name: string,
  textOf: (entry: Entry) => string,
  kind: keyof typeof PICKED = "option",
): Entry | undefined => {
  const fit = nameFitter(name);
  for (const wanted of PICKED[kind]) {
    const found = entries.filter((entry) => fit(textOf(entry)) === wanted);
    if (found.length === 0) continue;
    return found.every((entry) => textOf(entry) === textOf(found[0]!)) ? found[0] : undefined;
  }
  return undefined;
};

const plain = (text: string) => fold(text).replace(/["“”]/gu, "");

/**
 * The entries an agent calls by all that stands in a list, with or without their number:
 * `Button Save`, `Button "Save"`, `[4 CheckBox Paid (checked)]`.
 */
export const copiedFrom = <Entry>(
  entries: ReadonlyArray<Entry>,
  text: string,
  listed: (entry: Entry) => {
    readonly number: number | undefined;
    readonly texts: ReadonlyArray<string>;
  },
): ReadonlyArray<Entry> => {
  const [, number, copy] = /^\[?(?:(\d+) )?(.+?)\]?$/u.exec(plain(text)) ?? [];
  const found = entries.filter((entry) =>
    listed(entry).texts.some((shown) => plain(shown) === copy),
  );
  const numbered = found.filter((entry) => String(listed(entry).number) === number);
  return numbered.length > 0 ? numbered : found;
};

/** What comes close to a name, for an agent to choose from. The closest is first. */
export const closeTo = <Entry>(
  entries: ReadonlyArray<Entry>,
  name: string,
  textsOf: (entry: Entry) => ReadonlyArray<string>,
): ReadonlyArray<Entry> => {
  const fit = nameFitter(name);
  return entries
    .flatMap((entry) => {
      const lengths = textsOf(entry)
        .filter((text) => fit(text) !== undefined)
        .map((text) => Math.abs(text.length - name.length));
      return lengths.length === 0 ? [] : [{ entry, apart: Math.min(...lengths) }];
    })
    .sort((left, right) => left.apart - right.apart)
    .map(({ entry }) => entry);
};

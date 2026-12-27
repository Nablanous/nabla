// A typed straight apostrophe finds a curly one: iOS keyboards type "’".
const foldCharacters = (text: string) => text.replace(/ς/g, "σ").replace(/[‘’]/g, "'");

function foldThreadSearchCase(text: string): string {
  const lowered = foldCharacters(text.toLowerCase());
  if (lowered.length === text.length) return lowered;

  let folded = "";
  for (const character of text) {
    const loweredCharacter = foldCharacters(character.toLowerCase());
    folded += loweredCharacter.length === character.length ? loweredCharacter : character;
  }
  return folded;
}

function scanThreadSearchOccurrences(
  text: string,
  query: string,
  offsets?: number[],
  caseSensitive = false,
): number {
  if (text.length === 0 || query.length === 0) return 0;

  const haystack = caseSensitive ? text : foldThreadSearchCase(text);
  const needle = caseSensitive ? query : foldThreadSearchCase(query);
  let count = 0;
  let cursor = 0;

  while (cursor <= haystack.length - needle.length) {
    const offset = haystack.indexOf(needle, cursor);
    if (offset === -1) break;
    offsets?.push(offset);
    count += 1;
    cursor = offset + needle.length;
  }
  return count;
}

export function countThreadSearchOccurrences(
  text: string,
  query: string,
  caseSensitive = false,
): number {
  return scanThreadSearchOccurrences(text, query, undefined, caseSensitive);
}

export function findThreadSearchOccurrences(
  text: string,
  query: string,
  caseSensitive = false,
): number[] {
  const offsets: number[] = [];
  scanThreadSearchOccurrences(text, query, offsets, caseSensitive);
  return offsets;
}

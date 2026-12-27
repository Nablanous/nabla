import { plainErrorText, withNablaPlaces } from "./plainText.ts";

const REMEMBERED = 50;
const originals = new Map<string, string>();

/** The sentence people read. `originalErrorText` finds the text behind it for collapsed details. */
export function presentErrorText(text: string, fallback?: string): string {
  const sentence = plainErrorText(text, fallback);
  // A renamed place leaves nothing out, so there is no original to show.
  if (sentence === withNablaPlaces(text)) return sentence;
  originals.delete(sentence);
  originals.set(sentence, text);
  const [oldest] = originals.keys();
  if (originals.size > REMEMBERED && oldest !== undefined) originals.delete(oldest);
  return sentence;
}

export function originalErrorText(sentence: string): string | undefined {
  return originals.get(sentence);
}

/** What to say about an error the UI caught. */
export function describeError(error: unknown, fallback: string): string {
  const message = error instanceof Error ? error.message.trim() : "";
  return message ? presentErrorText(message, fallback) : fallback;
}

/** The same error (tag, fields and class included) with a message people can read. */
export function presentError(error: unknown): unknown {
  // DOMException reads its fields through getters that reject a derived object.
  if (!(error instanceof Error) || error instanceof DOMException) return error;
  const message = presentErrorText(error.message);
  return message === error.message ? error : Object.create(error, { message: { value: message } });
}

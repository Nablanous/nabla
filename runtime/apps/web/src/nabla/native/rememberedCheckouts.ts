import { isNativeRuntime } from "./mode";

/**
 * The folders this browser last saw without a Git repository, by the key `ChatView.logic` gives
 * them (D783). Nabla draws the chat before its engine can report Git status, and without this the
 * composer would show the checkout and branch controls for a moment and take them away again.
 */
const STORAGE_KEY = "nabla-engine:nabla-plain-checkouts:v1";
const MAX_CHECKOUTS = 100;

export function readPlainCheckouts(): ReadonlyArray<string> {
  if (!isNativeRuntime()) return [];
  try {
    const stored: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(stored)
      ? stored.filter((key): key is string => typeof key === "string")
      : [];
  } catch {
    return [];
  }
}

/** Keeps a folder that has no repository, and forgets one that has it by now. */
export function keepCheckoutKind(key: string, isRepo: boolean): void {
  if (!isNativeRuntime()) return;
  const kept = readPlainCheckouts();
  if (kept.includes(key) !== isRepo) return;
  const next = isRepo ? kept.filter((one) => one !== key) : [...kept, key].slice(-MAX_CHECKOUTS);
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // The controls then show until the engine answers, as they do for a folder never seen.
  }
}

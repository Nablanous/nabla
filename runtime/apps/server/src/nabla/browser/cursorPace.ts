// @effect-diagnostics globalDate:off - Playwright calls run outside the Effect runtime.
import type { Page } from "playwright-core";

/** One movement follows another when it starts this soon after it. */
const FOLLOWING_MS = 1_000;
const FOLLOWING_PACE = 0.4;

const movedAt = new WeakMap<Page, number>();

/**
 * How much of its time the agent's cursor takes. The person sees where the first movement of a
 * call goes; the ones right after it only keep the page waiting.
 */
export const cursorPace = (page: Page): number => {
  const now = Date.now();
  const follows = now - (movedAt.get(page) ?? 0) < FOLLOWING_MS;
  movedAt.set(page, now);
  return follows ? FOLLOWING_PACE : 1;
};

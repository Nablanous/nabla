// @effect-diagnostics globalDate:off - Playwright calls run outside the Effect runtime.
import type { Page } from "playwright-core";

import {
  type PointerReporter,
  targetLocator,
  targetPoint,
} from "../../preview/ServerBrowserPage.ts";

type Spot = {
  readonly locator?: string | undefined;
  readonly x?: number | undefined;
  readonly y?: number | undefined;
};

/** A drag with a point at an end of it: along a slider, or over a map or a drawing. */
export interface PointDrag {
  readonly from: Spot;
  readonly to: Spot;
  readonly timeoutMs: number;
}

export const isPointDrag = (input: unknown): input is PointDrag =>
  typeof input === "object" && input !== null && "from" in input && "to" in input;

/** Playwright itself only drags from one element to another. */
export const dragBetweenPoints = async (
  page: Page,
  { from, timeoutMs, to }: PointDrag,
  pointer: PointerReporter,
) => {
  const deadline = Date.now() + timeoutMs;
  const pointOf = (spot: Spot) =>
    targetPoint(page, targetLocator(page, spot), spot, () => Math.max(1, deadline - Date.now()));
  const start = await pointOf(from);
  const end = await pointOf(to);
  await pointer(start, "move");
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  try {
    await pointer(end, "move");
    await page.mouse.move(end.x, end.y, { steps: 10 });
  } finally {
    await page.mouse.up();
  }
};

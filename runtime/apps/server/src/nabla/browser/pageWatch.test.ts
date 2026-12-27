// @effect-diagnostics globalTimers:off - The watcher runs outside the Effect runtime.
import * as NodeEvents from "node:events";

import type { CDPSession, Page } from "playwright-core";
import { afterEach, beforeEach, expect, it, vi } from "vite-plus/test";

import { cursorPace } from "./cursorPace.ts";
import { awaitPage, type PageLook, watchDownload, watchPage } from "./pageWatch.ts";

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

const now = () => vi.getMockedSystemTime()!.getTime();
const later = (ms: number, run: () => void) => void setTimeout(run, ms);

/** A page of which a test says when it changes and what it asks its server for. */
const makePage = () => {
  const events = new NodeEvents.EventEmitter();
  const state = { id: "first", changes: 0, gone: 0, changedAt: now() - 10_000, parsed: true };
  const page = {
    on: (name: string, listener: (...args: Array<unknown>) => void) => events.on(name, listener),
    mainFrame: () => "main",
  } as unknown as Page;
  const cdp = {
    send: async (method: string) => {
      if (method === "Page.getFrameTree") return { frameTree: { frame: { id: "main" } } };
      if (method === "Page.createIsolatedWorld") return { executionContextId: 1 };
      const { changedAt, changes, gone, id, parsed } = state;
      return { result: { value: [id, changes, gone, now() - changedAt, parsed] } };
    },
  } as unknown as CDPSession;
  watchPage(page);
  const change = (more: Partial<typeof state> = {}) => {
    Object.assign(state, { changes: state.changes + 1, changedAt: now(), ...more });
  };
  /** Asks for something in so many milliseconds. Without an end it is never answered. */
  const ask = (type: string, from: number, to?: number) => {
    const request = {
      isNavigationRequest: () => type === "document",
      frame: () => "main",
      resourceType: () => type,
    };
    later(from, () => events.emit("request", request));
    if (to !== undefined) later(to, () => events.emit("requestfinished", request));
  };
  /** The look, and after how many milliseconds the page was taken for ready. */
  const look = async (asked: PageLook, ended: () => boolean = () => false) => {
    const startedAt = now();
    let waited = 0;
    const answer = awaitPage(page, cdp, asked, ended).finally(() => {
      waited = now() - startedAt;
    });
    await vi.advanceTimersByTimeAsync(20_000);
    return { ...(await answer), waited };
  };
  return { page, change, ask, look };
};

const reacted = { rest: "reacted", since: "first:0:0" } as const;

it("gives what does nothing a moment, and what does something the time it takes", async () => {
  expect(await makePage().look(reacted)).toMatchObject({
    look: "first:0:0",
    unanswered: false,
    waited: 400,
  });

  const quick = makePage();
  later(30, quick.change);
  expect(await quick.look(reacted)).toMatchObject({ look: "first:1:0", waited: 200 });

  const asking = makePage();
  asking.ask("fetch", 10, 700);
  later(705, asking.change);
  expect(await asking.look(reacted)).toMatchObject({ look: "first:1:0", waited: 875 });

  // Pictures and the like come when they come.
  const pictures = makePage();
  pictures.ask("image", 10);
  expect(await pictures.look(reacted)).toMatchObject({ unanswered: false, waited: 400 });
});

it("goes on without an answer that does not come, and says so", async () => {
  const page = makePage();
  page.ask("xhr", 10);
  expect(await page.look(reacted)).toMatchObject({ unanswered: true, waited: 2_525 });
  // By now it is known to be one that is never answered.
  later(50, page.change);
  expect(await page.look(reacted)).toMatchObject({ unanswered: false, waited: 200 });
});

it("reads a page that never rests, and one that stops for a dialog", async () => {
  const restless = makePage();
  setInterval(restless.change, 50);
  expect(await restless.look(reacted)).toMatchObject({ waited: 1_000 });

  const asked = makePage();
  let dialog = false;
  asked.ask("fetch", 0);
  later(100, () => (dialog = true));
  expect(await asked.look(reacted, () => dialog)).toMatchObject({ waited: 100 });
});

it("waits for the next page and for what it loads", async () => {
  const page = makePage();
  page.ask("document", 20, 1_500);
  later(1_500, () => page.change({ id: "second", parsed: false }));
  later(1_600, () => page.change({ parsed: true }));
  page.ask("script", 1_610, 1_800);
  later(1_820, page.change);
  expect(await page.look(reacted)).toMatchObject({ look: "second:3:0", waited: 1_975 });
});

it("waits for a file until it is saved, or tells that it is still coming", async () => {
  const { look, page } = makePage();
  const saved = Promise.withResolvers<void>();
  later(100, () => watchDownload(page, "teas.csv", saved.promise));
  later(900, saved.resolve);
  expect(await look(reacted)).toMatchObject({ saving: [], waited: 1_000 });

  const never = new Promise<void>(() => {});
  later(100, () => watchDownload(page, "all.zip", never));
  expect(await look(reacted)).toMatchObject({ saving: ["all.zip"], waited: 2_600 });
  expect(await look({ rest: "now" })).toMatchObject({ saving: ["all.zip"], waited: 0 });
});

it("knows a look that still holds", async () => {
  const { change, look } = makePage();
  const now = { rest: "now", since: "first:0:0" } as const;
  expect(await look(now)).toMatchObject({ same: true, waited: 0 });
  change();
  expect(await look(now)).toMatchObject({ same: false, look: "first:1:0" });
  // Only something new, so what was there before still is.
  expect(await look({ ...now, untilGone: true })).toMatchObject({ same: true });
  change({ gone: 1 });
  expect(await look({ ...now, untilGone: true })).toMatchObject({ same: false });
  change({ id: "second", changes: 0, gone: 0 });
  expect(await look(now)).toMatchObject({ same: false, look: "second:0:0" });
});

it("moves the agent's cursor faster when one movement follows another", () => {
  const page = {} as Page;
  expect(cursorPace(page)).toBe(1);
  vi.advanceTimersByTime(300);
  expect(cursorPace(page)).toBe(0.4);
  vi.advanceTimersByTime(2_000);
  expect(cursorPace(page)).toBe(1);
  expect(cursorPace({} as Page)).toBe(1);
});

import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { appAtomRegistry } from "../rpc/atomRegistry";
import {
  __resetIdlePrefetchForTests,
  chatStoodAtom,
  markChatStood,
  markChatStoodAfterPaint,
  runAfterChatStands,
  runIdlePrefetchQueue,
} from "./idlePrefetch";

afterEach(() => {
  vi.unstubAllGlobals();
  __resetIdlePrefetchForTests(true);
});

describe("idlePrefetch", () => {
  it("defers secondary runners until markChatStood runs, then invokes late callers immediately", () => {
    __resetIdlePrefetchForTests(false);
    expect(appAtomRegistry.get(chatStoodAtom)).toBe(false);

    const early = vi.fn();
    runAfterChatStands(early);
    expect(early).not.toHaveBeenCalled();

    markChatStood(() => {});
    expect(appAtomRegistry.get(chatStoodAtom)).toBe(true);
    expect(early).toHaveBeenCalledTimes(1);

    const late = vi.fn();
    runAfterChatStands(late);
    expect(late).toHaveBeenCalledTimes(1);
  });

  it("waits for the first paint, but not in a hidden window, which gets no frames", () => {
    const frames: Array<() => void> = [];
    const page = { visibilityState: "visible" };
    vi.stubGlobal("window", { requestAnimationFrame: (run: () => void) => frames.push(run) });
    vi.stubGlobal("document", page);

    __resetIdlePrefetchForTests(false);
    markChatStoodAfterPaint();
    expect(appAtomRegistry.get(chatStoodAtom)).toBe(false);
    frames.shift()!();
    expect(appAtomRegistry.get(chatStoodAtom)).toBe(true);

    __resetIdlePrefetchForTests(false);
    page.visibilityState = "hidden";
    markChatStoodAfterPaint();
    expect(appAtomRegistry.get(chatStoodAtom)).toBe(true);
  });

  it("loads idle prefetch entries one at a time and continues past failures", async () => {
    const order: string[] = [];
    const scheduled: Array<() => void> = [];
    const loaders = [
      async () => {
        order.push("first");
      },
      async () => {
        order.push("second-fail");
        throw new Error("chunk load failed");
      },
      async () => {
        order.push("third");
      },
    ];

    runIdlePrefetchQueue(loaders, (cb) => {
      scheduled.push(cb);
    });

    expect(scheduled).toHaveLength(1);
    expect(order).toEqual([]);

    for (let step = 1; step <= 3; step += 1) {
      scheduled.shift()!();
      await vi.waitFor(() => expect(scheduled).toHaveLength(step < 3 ? 1 : 0));
      expect(order).toHaveLength(step);
    }

    expect(order).toEqual(["first", "second-fail", "third"]);
  });
});

import { describe, expect, it, vi } from "vite-plus/test";

import { makeChatRequestOrder } from "./chatRequestOrder";
import { makeNablaOpener, waitForEnvironment } from "./openThread.logic";

describe("Nabla thread opener", () => {
  it("opens the thread in the engine's own environment once it is known", async () => {
    const navigated: Array<readonly [string, string]> = [];
    let resolveEnvironment: (environmentId: string | null) => void = () => undefined;
    const takeRequest = makeChatRequestOrder();
    const open = makeNablaOpener<string>({
      waitForEnvironment: () =>
        new Promise((resolve) => {
          resolveEnvironment = resolve;
        }),
      navigate: (environmentId, threadId) => navigated.push([environmentId, threadId]),
      takeRequest,
    });

    const first = open("thread-old");
    const firstEnvironment = resolveEnvironment;
    // A newer request replaces one still waiting.
    const second = open("thread-new");
    firstEnvironment("environment-1");
    resolveEnvironment("environment-1");
    await Promise.all([first, second]);
    expect(navigated).toEqual([["environment-1", "thread-new"]]);

    // Without an environment, nothing changes.
    const third = open("thread-lost");
    resolveEnvironment(null);
    await third;
    expect(navigated).toHaveLength(1);

    // Nor with a newer request from another opener meanwhile, such as a computer Connect opens.
    const fourth = open("thread-late");
    takeRequest();
    resolveEnvironment("environment-1");
    await fourth;
    expect(navigated).toHaveLength(1);
  });

  it("waits for the environment, at most the load time when given one", async () => {
    vi.useFakeTimers();
    try {
      const listeners: Array<(environmentId: string | null) => void> = [];
      const unsubscribed = vi.fn();
      const subscribe = (listener: (environmentId: string | null) => void) => {
        listeners.push(listener);
        return unsubscribed;
      };

      const known = waitForEnvironment({ subscribe, timeoutMs: 15_000 });
      listeners[0]?.(null);
      listeners[0]?.("environment-1");
      await expect(known).resolves.toBe("environment-1");
      expect(unsubscribed).toHaveBeenCalledTimes(1);

      const never = waitForEnvironment({ subscribe, timeoutMs: 15_000 });
      await vi.advanceTimersByTimeAsync(15_000);
      await expect(never).resolves.toBeNull();
      expect(unsubscribed).toHaveBeenCalledTimes(2);

      // An answer on subscribe settles before `subscribe` returns its disposer.
      const immediate = waitForEnvironment({
        subscribe: (listener) => {
          listener("environment-2");
          return unsubscribed;
        },
        timeoutMs: 15_000,
      });
      await expect(immediate).resolves.toBe("environment-2");
      expect(unsubscribed).toHaveBeenCalledTimes(3);

      // Without a deadline it outlasts the load time and settles only on an answer.
      const settled = vi.fn();
      const patient = waitForEnvironment({ subscribe });
      void patient.then(settled);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(settled).not.toHaveBeenCalled();
      listeners.at(-1)?.("environment-3");
      await expect(patient).resolves.toBe("environment-3");
      expect(unsubscribed).toHaveBeenCalledTimes(4);
    } finally {
      vi.useRealTimers();
    }
  });
});

import type { AnyRouter } from "@tanstack/react-router";
import { describe, expect, it, vi } from "vite-plus/test";

import { createNablaViewOpener } from "./openView";

// Only the wait for the engine's environment is faked; the opener's rules are the app's.
const environment = vi.hoisted(() => ({
  waits: [] as Array<{
    readonly promise: Promise<string | null>;
    readonly answer: (environmentId: string | null) => void;
  }>,
}));
vi.mock("./openThread", () => ({
  waitForEngineEnvironment: () => {
    let answer: (environmentId: string | null) => void = () => undefined;
    const promise = new Promise<string | null>((resolve) => {
      answer = resolve;
    });
    environment.waits.push({ promise, answer });
    return promise;
  },
}));

/** Answers a wait of the opener, the latest by default, once the opener has acted on it. */
async function answerWait(environmentId: string | null, wait = environment.waits.at(-1)!) {
  wait.answer(environmentId);
  // The opener awaited this promise before the test did, so it has acted when this returns.
  await wait.promise;
}

describe("Nabla view opener", () => {
  it("shows the page Nabla names once the engine's environment is known", async () => {
    const navigate = vi.fn(() => Promise.resolve());
    const open = createNablaViewOpener({ navigate } as unknown as AnyRouter);

    open("tasks");
    // The bridge starts before sign-in, so nothing moves until the environment is known.
    expect(environment.waits).toHaveLength(1);
    expect(navigate).not.toHaveBeenCalled();
    await answerWait("environment-1");
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledWith({ to: "/nabla/tasks" });

    // A newer request replaces one still waiting.
    open("tasks");
    const older = environment.waits.at(-1)!;
    open("inbox");
    await answerWait("environment-1", older);
    await answerWait("environment-1");
    expect(navigate).toHaveBeenCalledTimes(2);
    expect(navigate).toHaveBeenLastCalledWith({ to: "/nabla/inbox" });

    // With no environment in time, nothing changes.
    open("tasks");
    await answerWait(null);
    expect(navigate).toHaveBeenCalledTimes(2);
  });
});

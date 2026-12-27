import {
  type ComputerUseRequest,
  type OrchestrationV2ThreadShell,
  RuntimeRequestId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import { describe, expect, it } from "vite-plus/test";

import {
  computerUseAnswer,
  computerUseApproval,
  makeComputerUseThreadMarker,
} from "./nablaComputerUse.ts";
import {
  v2Now,
  v2ShellSnapshot,
  v2ThreadId,
  v2ThreadShell,
} from "./orchestrationV2TestFixtures.ts";

const request: ComputerUseRequest = {
  id: "computer-use-1",
  threadId: v2ThreadId,
  app: { id: "mspaint.exe", name: "Paint" },
  createdAt: "2026-06-20T00:00:05.000Z",
};

const idle: OrchestrationV2ThreadShell = { ...v2ThreadShell, pendingRuntimeRequest: null };
const snapshotOf = (threads: ReadonlyArray<OrchestrationV2ThreadShell>) => ({
  ...v2ShellSnapshot,
  threads,
});

describe("computer use requests", () => {
  it("asks for the app by name, with its program beside it and three answers", () => {
    expect(computerUseApproval(request)).toMatchObject({
      requestId: "computer-use-1",
      requestKind: "permission",
      createdAt: "2026-06-20T00:00:05.000Z",
      appName: "Paint",
      detail: "mspaint.exe",
      responseCapability: "live",
      options: [
        { decision: "accept", label: "Allow in this chat" },
        { decision: "acceptForSession", label: "Always allow" },
        { decision: "decline", label: "Deny" },
      ],
    });
  });

  it.each([
    ["accept", "allow"],
    ["acceptForSession", "always"],
    ["acceptAlways", "always"],
    ["decline", "deny"],
    ["cancel", "deny"],
  ] as const)("answers %s with %s", (decision, answer) => {
    expect(computerUseAnswer(decision)).toBe(answer);
  });

  it("marks only the waiting thread, and copies it once", () => {
    const mark = makeComputerUseThreadMarker();
    const other = { ...idle, id: ThreadId.make("thread-other") };
    const snapshot = snapshotOf([idle, other]);

    const marked = mark(snapshot, [request]);
    expect(marked.threads[0]?.pendingRuntimeRequest).toEqual({
      id: RuntimeRequestId.make("computer-use-1"),
      kind: "permission",
      createdAt: DateTime.makeUnsafe("2026-06-20T00:00:05.000Z"),
      blocking: true,
    });
    expect(marked.threads[1]).toBe(other);
    // Another thread's update keeps this one's identity.
    expect(mark(snapshotOf([idle, { ...other }]), [request]).threads[0]).toBe(marked.threads[0]);
    // The next request is another wait.
    expect(mark(snapshot, [{ ...request, id: "computer-use-2" }]).threads[0]).not.toBe(
      marked.threads[0],
    );
  });

  it("leaves a thread its own request, and a quiet list as it is", () => {
    const mark = makeComputerUseThreadMarker();
    const waiting: OrchestrationV2ThreadShell = {
      ...idle,
      pendingRuntimeRequest: {
        id: RuntimeRequestId.make("own-request"),
        kind: "command",
        createdAt: v2Now,
        blocking: true,
      },
    };
    expect(mark(snapshotOf([waiting]), [request]).threads[0]).toBe(waiting);
    const quiet = snapshotOf([idle]);
    expect(mark(quiet, [])).toBe(quiet);
  });
});

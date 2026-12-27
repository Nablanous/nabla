import { expect, it } from "@effect/vitest";
import { EnvironmentId, NABLA_LINEAGE_ANCESTORS_MAX, ThreadId } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import { describe } from "vite-plus/test";

import {
  type NablaLineageThread,
  type NablaThreadShellReader,
  resolveLineage,
  selectionEffort,
} from "./nablaAdmissionLineage.ts";
import type * as NablaThreadLaunches from "./NablaThreadLaunches.ts";

const id = ThreadId.make;
const task = id("0d6c2a8e-1b2c-4d3e-8f4a-5b6c7d8e9f01");

const threadOf = (
  threadId: string,
  overrides: {
    readonly createdBy?: NablaLineageThread["createdBy"];
    readonly parent?: string;
    readonly relationship?: "fork" | "subagent";
    readonly sideChat?: boolean;
    readonly delegatedFrom?: NablaLineageThread["delegatedFrom"];
  } = {},
): NablaLineageThread => ({
  id: id(threadId),
  createdBy: overrides.createdBy ?? "user",
  lineage: {
    parentThreadId: overrides.parent === undefined ? null : id(overrides.parent),
    relationshipToParent: overrides.relationship ?? null,
    // The orchestrator's own root, which the walk does not trust for launched threads.
    rootThreadId: id(overrides.parent ?? threadId),
    ...(overrides.sideChat === undefined ? {} : { sideChat: overrides.sideChat }),
  },
  ...(overrides.delegatedFrom === undefined ? {} : { delegatedFrom: overrides.delegatedFrom }),
});

/** A projection store over `threads` and the launch records `launched` (thread, launcher). */
const world = (
  threads: ReadonlyArray<NablaLineageThread>,
  launched: ReadonlyArray<readonly [string, string]> = [],
  unreadable: ReadonlyArray<string> = [],
) => {
  const reads: Array<string> = [];
  const reader: NablaThreadShellReader = {
    getThreadShell: (threadId) =>
      Effect.sync(() => {
        reads.push(threadId);
        return threads.find((thread) => thread.id === threadId) ?? null;
      }),
  };
  const launches: NablaThreadLaunches.NablaThreadLaunches["Service"] = {
    record: () => Effect.void,
    lookup: (threadId) =>
      Effect.succeed(
        unreadable.includes(threadId)
          ? { _tag: "unreadable" as const }
          : ((launch) =>
              launch === undefined
                ? { _tag: "none" as const }
                : { _tag: "launched" as const, launchedByThreadId: id(launch[1]) })(
              launched.find(([thread]) => thread === threadId),
            ),
      ),
  };
  return { reader, launches, reads };
};

// Nabla's delegated Task thread, a person's thread like any other the engine sees.
const taskThread = threadOf(task, { createdBy: "system" });

describe("the cost door's lineage (interface 4.3)", () => {
  it.effect("reads a person's own thread as its own root, delegated by nobody", () => {
    const { reader, launches } = world([threadOf("thread-person")]);
    return Effect.gen(function* () {
      expect(yield* resolveLineage(threadOf("thread-person"), reader, launches)).toEqual({
        lineage: {
          rootThreadId: "thread-person",
          ancestors: [],
          truncated: false,
          launchedByThreadId: null,
        },
        delegatedFromThreadId: null,
      });
    });
  });

  it.effect("walks a subagent child up to the Task thread that made it", () => {
    const child = threadOf("thread:delegated-task:review", {
      createdBy: "agent",
      parent: task,
      relationship: "subagent",
    });
    const grandchild = threadOf("thread:delegated-task:lint", {
      createdBy: "agent",
      parent: child.id,
      relationship: "subagent",
    });
    const { reader, launches } = world([taskThread, child, grandchild]);
    return Effect.gen(function* () {
      expect(yield* resolveLineage(grandchild, reader, launches)).toEqual({
        lineage: {
          rootThreadId: task,
          ancestors: [child.id, task],
          truncated: false,
          launchedByThreadId: null,
        },
        delegatedFromThreadId: child.id,
      });
    });
  });

  it.effect("ties a thread an MCP tool launched from a Task thread to that thread", () => {
    // engine_thread_launch and create_threads make the new thread a root of its own.
    const launched = threadOf("mcp:launch:feed", { createdBy: "agent" });
    const forkOfLaunched = threadOf("thread-fork", {
      createdBy: "agent",
      parent: launched.id,
      relationship: "fork",
    });
    const { reader, launches } = world(
      [taskThread, launched, forkOfLaunched],
      [[launched.id, task]],
    );
    return Effect.gen(function* () {
      expect(yield* resolveLineage(launched, reader, launches)).toEqual({
        lineage: {
          rootThreadId: task,
          ancestors: [task],
          truncated: false,
          launchedByThreadId: task,
        },
        delegatedFromThreadId: task,
      });
      // Below it the walk goes through the launch record too.
      expect((yield* resolveLineage(forkOfLaunched, reader, launches)).lineage).toEqual({
        rootThreadId: task,
        ancestors: [launched.id, task],
        truncated: false,
        launchedByThreadId: null,
      });
    });
  });

  it.effect(
    "names a fork's source as an ancestor, and as delegator only of an agent's fork",
    () => {
      const personFork = threadOf("thread-person-fork", { parent: task, relationship: "fork" });
      const sideChat = threadOf("thread-side-chat", {
        parent: task,
        relationship: "fork",
        sideChat: true,
      });
      const agentFork = threadOf("thread-agent-fork", {
        createdBy: "agent",
        parent: task,
        relationship: "fork",
      });
      const { reader, launches } = world([taskThread, personFork, sideChat, agentFork]);
      return Effect.gen(function* () {
        for (const thread of [personFork, sideChat]) {
          expect(yield* resolveLineage(thread, reader, launches)).toEqual({
            lineage: {
              rootThreadId: task,
              ancestors: [task],
              truncated: false,
              launchedByThreadId: null,
            },
            delegatedFromThreadId: null,
          });
        }
        expect((yield* resolveLineage(agentFork, reader, launches)).delegatedFromThreadId).toBe(
          task,
        );
      });
    },
  );

  it.effect("cannot see past a task a linked environment handed over", () => {
    const handedOver = threadOf("thread-handed-over", {
      createdBy: "agent",
      delegatedFrom: {
        environmentId: EnvironmentId.make("environment-other"),
        threadId: id("thread-there"),
        title: "Elsewhere",
      },
    });
    const { reader, launches } = world([handedOver]);
    return Effect.gen(function* () {
      expect(yield* resolveLineage(handedOver, reader, launches)).toEqual({
        lineage: { rootThreadId: null, ancestors: [], truncated: true, launchedByThreadId: null },
        delegatedFromThreadId: null,
      });
    });
  });

  it.effect("reads an agent's root thread without a launch record as unknown, never a root", () => {
    // A thread launched before the records existed, or by an agent-made scheduled task.
    const unrecorded = threadOf("mcp:launch:old", { createdBy: "agent" });
    const unreadable = threadOf("mcp:launch:broken", { createdBy: "agent" });
    const { reader, launches } = world([unrecorded, unreadable], [], [unreadable.id]);
    return Effect.gen(function* () {
      for (const thread of [unrecorded, unreadable]) {
        expect((yield* resolveLineage(thread, reader, launches)).lineage).toEqual({
          rootThreadId: null,
          ancestors: [],
          truncated: true,
          launchedByThreadId: null,
        });
      }
      // A person's thread is a root only while the records can be asked.
      expect(
        (yield* resolveLineage(threadOf("thread-person"), reader, undefined)).lineage,
      ).toMatchObject({
        rootThreadId: null,
        truncated: true,
      });
    });
  });

  it.effect("stops without a root at an ancestor it cannot read, a cycle or the cap", () => {
    const orphan = threadOf("thread-orphan", { parent: "thread-deleted", relationship: "fork" });
    const loopA = threadOf("thread-loop-a", { parent: "thread-loop-b", relationship: "fork" });
    const loopB = threadOf("thread-loop-b", { parent: "thread-loop-a", relationship: "fork" });
    const chain = Array.from({ length: NABLA_LINEAGE_ANCESTORS_MAX + 8 }, (_, index) =>
      threadOf(
        `thread-${index}`,
        index === 0 ? {} : { parent: `thread-${index - 1}`, relationship: "fork" },
      ),
    );
    const { reader, launches, reads } = world([orphan, loopA, loopB, ...chain]);
    return Effect.gen(function* () {
      expect((yield* resolveLineage(orphan, reader, launches)).lineage).toEqual({
        rootThreadId: null,
        ancestors: ["thread-deleted"],
        truncated: true,
        launchedByThreadId: null,
      });
      expect((yield* resolveLineage(loopA, reader, launches)).lineage).toMatchObject({
        ancestors: ["thread-loop-b"],
        truncated: true,
        rootThreadId: null,
      });
      reads.length = 0;
      const deep = (yield* resolveLineage(chain.at(-1)!, reader, launches)).lineage;
      expect(deep.ancestors).toHaveLength(NABLA_LINEAGE_ANCESTORS_MAX);
      expect(deep.ancestors[0]).toBe(`thread-${chain.length - 2}`);
      expect(deep).toMatchObject({ truncated: true, rootThreadId: null });
      expect(reads).toHaveLength(NABLA_LINEAGE_ANCESTORS_MAX);
      // Without a reader the walk names the parent and stops there.
      expect((yield* resolveLineage(chain[3]!, undefined, launches)).lineage).toEqual({
        rootThreadId: null,
        ancestors: ["thread-2"],
        truncated: true,
        launchedByThreadId: null,
      });
    });
  });

  it("reads the effort a selection carries, as Claude and Codex name it", () => {
    expect(selectionEffort({ options: [{ id: "effort", value: "xhigh" }] })).toBe("xhigh");
    expect(selectionEffort({ options: [{ id: "reasoningEffort", value: "low" }] })).toBe("low");
    expect(
      selectionEffort({
        options: [
          { id: "fastMode", value: true },
          { id: "thinking", value: true },
        ],
      }),
    ).toBeNull();
    expect(selectionEffort({})).toBeNull();
  });
});

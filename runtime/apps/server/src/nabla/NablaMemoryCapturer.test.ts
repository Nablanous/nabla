import { expect, it } from "@effect/vitest";
import {
  EventId,
  MessageId,
  type NablaMemoryCaptureRequest,
  NodeId,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ThreadProjection,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  ProviderTurnId,
  RunId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as ThreadManagement from "../orchestration-v2/ThreadManagementService.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaMemoryCapturer from "./NablaMemoryCapturer.ts";
import {
  NABLA_MEMORY_CHECKPOINT_SIGNAL,
  NABLA_MEMORY_CHECKPOINT_TITLE,
} from "./NablaMemoryLifecycle.ts";
import * as NablaOrgDirectory from "./NablaOrgDirectory.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";

const threadId = ThreadId.make("thread-chat-1");
const runId = RunId.make("run-chat-1");
const providerTurnId = ProviderTurnId.make("pturn-1");
const instanceId = ProviderInstanceId.make("antigravity");
const now = DateTime.makeUnsafe("2026-12-15T06:00:00.000Z");

const checkpointEvent = (
  overrides: Partial<{
    readonly threadId: ThreadId;
    readonly runId: RunId | null;
    readonly status: "running" | "completed" | "failed";
    readonly title: string | null;
    readonly type: string;
  }> = {},
): OrchestrationV2DomainEvent =>
  ({
    id: EventId.make("event-cp-1"),
    type: "turn-item.updated",
    threadId: overrides.threadId ?? threadId,
    runId: overrides.runId === undefined ? runId : overrides.runId,
    driver: ProviderDriverKind.make("antigravity"),
    providerInstanceId: instanceId,
    occurredAt: now,
    payload: {
      id: TurnItemId.make(`signal:${runId}:${NABLA_MEMORY_CHECKPOINT_SIGNAL}`),
      threadId: overrides.threadId ?? threadId,
      runId: overrides.runId === undefined ? runId : overrides.runId,
      nodeId: NodeId.make("node-1"),
      providerThreadId: ProviderThreadId.make("pthr-1"),
      providerTurnId,
      nativeItemRef: null,
      parentItemId: null,
      ordinal: 5,
      status: overrides.status ?? "completed",
      title: overrides.title === undefined ? NABLA_MEMORY_CHECKPOINT_TITLE : overrides.title,
      startedAt: now,
      completedAt: now,
      updatedAt: now,
      type: overrides.type ?? "system_notice",
      level: "info",
      message: "Nabla memory checkpoint",
    },
  }) as unknown as OrchestrationV2DomainEvent;

const makeProjection = (
  overrides: Partial<{
    readonly title: string;
    readonly worktreePath: string | null;
    readonly relationshipToParent: string | null;
    readonly delegatedFrom: unknown;
    readonly finalText: string;
  }> = {},
): OrchestrationV2ThreadProjection =>
  ({
    thread: {
      id: threadId,
      projectId: "proj-1",
      title: overrides.title ?? "Migrate memory storage to sqlite",
      providerInstanceId: instanceId,
      worktreePath: overrides.worktreePath === undefined ? null : overrides.worktreePath,
      lineage: {
        rootThreadId: threadId,
        parentThreadId: null,
        relationshipToParent: overrides.relationshipToParent ?? null,
      },
      delegatedFrom: overrides.delegatedFrom ?? null,
    },
    messages: [
      {
        id: MessageId.make("msg-u1"),
        threadId,
        runId,
        nodeId: null,
        role: "user",
        text: "Switch memory.db to memory.sqlite with safe WAL backup",
        attachments: [],
        streaming: false,
        createdAt: now,
        updatedAt: now,
      },
      {
        id: MessageId.make("msg-a1"),
        threadId,
        runId,
        nodeId: null,
        role: "assistant",
        text:
          overrides.finalText ??
          "## Summary\nMigrated memory.db to memory.sqlite using SQLite online backup API.\n\nDecision: retire legacy memory.db to memory.db.migrated.",
        attachments: [],
        streaming: false,
        createdAt: now,
        updatedAt: now,
      },
    ],
    turnItems: [
      {
        id: TurnItemId.make("item-u1"),
        threadId,
        runId,
        providerTurnId,
        type: "user_message",
        messageId: MessageId.make("msg-u1"),
        text: "",
        textOmitted: true,
        status: "completed",
      },
      {
        id: TurnItemId.make("item-fc1"),
        threadId,
        runId,
        providerTurnId,
        type: "file_change",
        fileName: "backend/memory/database.py",
        status: "completed",
      },
      {
        id: TurnItemId.make("item-fc2"),
        threadId,
        runId,
        providerTurnId,
        type: "file_change",
        fileName: "backend/memory/database.py",
        status: "completed",
      },
      {
        id: TurnItemId.make("item-a0"),
        threadId,
        runId,
        providerTurnId,
        type: "assistant_message",
        phase: "commentary",
        messageId: MessageId.make("msg-a0"),
        text: "Checking the database module first...",
        status: "completed",
      },
      {
        id: TurnItemId.make("item-a1"),
        threadId,
        runId,
        providerTurnId,
        type: "assistant_message",
        phase: "final_answer",
        messageId: MessageId.make("msg-a1"),
        text: "",
        textOmitted: true,
        status: "completed",
      },
    ],
    subagents: [],
  }) as unknown as OrchestrationV2ThreadProjection;

const teamFacts = (over: {
  readonly notice?: Partial<OrchestrationV2ThreadProjection["messages"][number]>;
  readonly between?: ReadonlyArray<Partial<OrchestrationV2ThreadProjection["messages"][number]>>;
  readonly task?: {
    readonly status: string;
    readonly id?: NodeId;
    readonly runId?: RunId;
    readonly origin?: string;
    readonly completionDelivery?: { readonly state: string };
  };
}): NablaMemoryCapturer.CaptureThreadFacts => {
  const base = makeProjection();
  const [request, answer] = base.messages;
  const earlier = RunId.make("run-chat-0");
  return {
    projection: {
      ...base,
      messages:
        over.notice === undefined
          ? base.messages
          : [
              {
                ...request!,
                id: MessageId.make("msg-u0"),
                runId: earlier,
                text: "Check every price",
              },
              ...(over.between ?? []).map((message, index) => ({
                ...request!,
                id: MessageId.make(`msg-between-${index}`),
                ...message,
              })),
              { ...request!, text: "Delegated task node:1 (Prices)", ...over.notice },
              answer!,
            ],
      subagents:
        over.task === undefined
          ? []
          : ([
              { origin: "app_owned", runId: earlier, ...over.task },
            ] as unknown as OrchestrationV2ThreadProjection["subagents"]),
    },
    projectRoot: "/repo/nabla",
    agentId: null,
    isOrgThread: false,
    isTaskThread: false,
  };
};

const delegatedCompletion = {
  parentRunId: runId,
  generation: 1,
  taskIds: [NodeId.make("node-t1")],
};
const notification = (outcome: "completed" | "updated") => ({
  source: {
    kind: "delegated_task" as const,
    taskIds: [NodeId.make("node-t1")],
    childThreadId: threadId,
  },
  outcome,
  summary: "Prices",
});
const noticeEvent = (outcome: "completed" | "updated"): OrchestrationV2DomainEvent => {
  const event = checkpointEvent();
  return {
    ...event,
    payload: { ...event.payload, type: "notification", ...notification(outcome) },
  } as unknown as OrchestrationV2DomainEvent;
};
const endedRunEvent = {
  ...checkpointEvent(),
  type: "run.updated",
  payload: { id: runId, threadId, status: "completed", providerInstanceId: instanceId },
} as unknown as OrchestrationV2DomainEvent;

describe("NablaMemoryCapturer", () => {
  it("extracts a capture signal only from completed memory checkpoint notices", () => {
    const signal = NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent());
    expect(signal).toEqual({
      threadId,
      runId,
      providerTurnId,
      instanceId,
    });
    expect(
      NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent({ title: "Other notice" })),
    ).toBeUndefined();
    expect(
      NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent({ status: "running" })),
    ).toBeUndefined();
    expect(
      NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent({ runId: null })),
    ).toBeUndefined();
  });

  it("builds a bounded capture request from thread projection and skips restricted threads", () => {
    const signal = NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent())!;
    const req = NablaMemoryCapturer.captureRequestOf(signal, {
      projection: makeProjection(),
      projectRoot: "/repo/nabla",
      agentId: null,
      isOrgThread: false,
      isTaskThread: false,
    });
    expect(req).toEqual({
      threadId,
      turnId: providerTurnId,
      agentId: "basic:antigravity",
      title: "Migrate memory storage to sqlite",
      prompt: "Switch memory.db to memory.sqlite with safe WAL backup",
      finalOutput:
        "## Summary\nMigrated memory.db to memory.sqlite using SQLite online backup API.\n\nDecision: retire legacy memory.db to memory.db.migrated.",
      changedFiles: ["backend/memory/database.py"],
      workspacePath: "/repo/nabla",
    });

    // Every chat reads the memory, so a chat that has read a problem report adds nothing to it.
    const projection = makeProjection();
    const reportRead = {
      ...projection.turnItems[0],
      runId: RunId.make("run-earlier"),
      type: "dynamic_tool",
      toolName: "mcp__nabla-engine__nabla_report_read",
      input: { id: "rep_1" },
      output: { report: { id: "rep_1" } },
    } as unknown as OrchestrationV2ThreadProjection["turnItems"][number];
    expect(
      NablaMemoryCapturer.captureRequestOf(signal, {
        projection: { ...projection, turnItems: [reportRead, ...projection.turnItems] },
        projectRoot: "/repo/nabla",
        agentId: null,
        isOrgThread: false,
        isTaskThread: false,
      }),
    ).toBeUndefined();

    // Org threads, task threads, and subagent child threads are never auto-captured.
    expect(
      NablaMemoryCapturer.captureRequestOf(signal, {
        projection: makeProjection(),
        projectRoot: "/repo/nabla",
        agentId: null,
        isOrgThread: true,
        isTaskThread: false,
      }),
    ).toBeUndefined();
    expect(
      NablaMemoryCapturer.captureRequestOf(signal, {
        projection: makeProjection(),
        projectRoot: "/repo/nabla",
        agentId: null,
        isOrgThread: false,
        isTaskThread: true,
      }),
    ).toBeUndefined();
    expect(
      NablaMemoryCapturer.captureRequestOf(signal, {
        projection: makeProjection({ relationshipToParent: "subagent" }),
        projectRoot: "/repo/nabla",
        agentId: null,
        isOrgThread: false,
        isTaskThread: false,
      }),
    ).toBeUndefined();
  });

  it("keeps what the person asked when a member's answer opened the turn", () => {
    const signal = NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent())!;
    for (const notice of [{ delegatedCompletion }, { notification: notification("completed") }]) {
      const request = NablaMemoryCapturer.captureRequestOf(signal, teamFacts({ notice }));
      expect(request?.prompt).toBe("Check every price");
    }
  });

  it("follows a member's answer back to the request that handed the work out", () => {
    const signal = NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent())!;
    const [first, second, aside] = ["run-chat-0", "run-chat-0b", "run-chat-0c"].map((id) =>
      RunId.make(id),
    );
    const request = NablaMemoryCapturer.captureRequestOf(
      signal,
      teamFacts({
        between: [
          // The first member's answer made the lead hand out more work, and the person asked something else meanwhile.
          {
            runId: second!,
            text: "Delegated task node:0 (List)",
            delegatedCompletion: { ...delegatedCompletion, parentRunId: first! },
          },
          { runId: aside!, text: "How far are you?" },
        ],
        notice: { delegatedCompletion: { ...delegatedCompletion, parentRunId: second! } },
      }),
    );
    expect(request?.prompt).toBe("Check every price");
  });

  it("waits for the turn that ends the delegated work", () => {
    const signal = NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent())!;
    const saved = (over: Parameters<typeof teamFacts>[0]) =>
      NablaMemoryCapturer.captureRequestOf(signal, teamFacts(over)) !== undefined;

    // The turn that handed the work out, one that was woken while another member still works, one that relays an ask.
    expect(saved({ task: { status: "running", runId } })).toBe(false);
    expect(saved({ notice: { delegatedCompletion }, task: { status: "waiting" } })).toBe(false);
    expect(saved({ notice: { notification: notification("updated") } })).toBe(false);

    expect(saved({ task: { status: "completed", runId } })).toBe(true);
    expect(saved({ notice: { delegatedCompletion }, task: { status: "completed" } })).toBe(true);
    // Another member's answer is on its way and opens the next turn; the one this turn brought is not.
    const waiting = { status: "completed", completionDelivery: { state: "claimed" } };
    expect(saved({ notice: { delegatedCompletion }, task: waiting })).toBe(false);
    expect(
      saved({ notice: { delegatedCompletion }, task: { ...waiting, id: NodeId.make("node-t1") } }),
    ).toBe(true);
    // A question the person asks meanwhile is its own work, and so is a helper of the provider.
    expect(saved({ task: { status: "running" } })).toBe(true);
    expect(saved({ task: { status: "running", runId, origin: "provider_native" } })).toBe(true);
  });

  it("does not hold a finished request back for the work of another one", () => {
    const signal = NablaMemoryCapturer.capturedTurnFromEvent(checkpointEvent())!;
    const [first, second] = ["run-chat-0", "run-chat-0b"].map((id) => RunId.make(id));
    const request = (openTaskOf: RunId) =>
      NablaMemoryCapturer.captureRequestOf(
        signal,
        teamFacts({
          between: [{ runId: second!, text: "And the sizes, please" }],
          notice: { delegatedCompletion: { ...delegatedCompletion, parentRunId: second! } },
          task: { status: "running", runId: openTaskOf },
        }),
      );
    expect(request(first!)?.prompt).toBe("And the sizes, please");
    expect(request(second!)).toBeUndefined();
  });

  it("keeps the memory rules of a turn that ends without a checkpoint", () => {
    const signal = { threadId, runId, providerTurnId: null, instanceId };
    const facts = teamFacts({ notice: { delegatedCompletion } });
    const projection = facts.projection!;
    const captured = (over: Partial<OrchestrationV2ThreadProjection> = {}) =>
      NablaMemoryCapturer.captureRequestOf(signal, {
        ...facts,
        projection: { ...projection, ...over },
      });
    const ownMemory = {
      ...projection.turnItems[0],
      type: "dynamic_tool",
      toolName: "mcp__nabla-engine__nabla_memory_write",
      output: { content: '{"entry":{"id":"mem_1"}}' },
    } as unknown as OrchestrationV2ThreadProjection["turnItems"][number];

    // The same id a checkpoint gives, so Nabla never keeps one turn twice.
    expect(captured()?.turnId).toBe(providerTurnId);
    expect(captured({ turnItems: [...projection.turnItems, ownMemory] })).toBeUndefined();
    expect(captured({ thread: { ...projection.thread, interactionMode: "plan" } })).toBeUndefined();
  });

  it.effect("sees the end of a turn that a member's answer opened, once", () =>
    Effect.gen(function* () {
      const signalsOf = Effect.fn("signalsOf")(function* (
        ...events: ReadonlyArray<OrchestrationV2DomainEvent>
      ) {
        const capturer = yield* NablaMemoryCapturer.makeMemoryCapturer({
          facts: () => Effect.die("not read"),
          send: () => Effect.die("not sent"),
        });
        yield* Effect.forEach(events, capturer.observe);
        return yield* Queue.clear(capturer.queue);
      });
      const answer = noticeEvent("completed");
      const signal = { threadId, runId, providerTurnId: null, instanceId };
      expect(yield* signalsOf(answer, endedRunEvent, endedRunEvent)).toEqual([signal]);
      expect(yield* signalsOf(answer, checkpointEvent(), endedRunEvent)).toEqual([
        { ...signal, providerTurnId },
      ]);
      // A turn the person or a member's question opened needs the checkpoint.
      expect(yield* signalsOf(endedRunEvent)).toEqual([]);
      expect(yield* signalsOf(noticeEvent("updated"), endedRunEvent)).toEqual([]);
    }),
  );

  it.effect("deduplicates repeated signals and retries transient control-plane failures", () =>
    Effect.gen(function* () {
      const sent: Array<NablaMemoryCaptureRequest> = [];
      let attempts = 0;
      const done = yield* Deferred.make<void>();
      const capturer = yield* NablaMemoryCapturer.makeMemoryCapturer({
        retryDelays: [Duration.millis(10)],
        facts: () =>
          Effect.succeed({
            projection: makeProjection(),
            projectRoot: "/repo/nabla",
            agentId: null,
            isOrgThread: false,
            isTaskThread: false,
          }),
        send: (request) => {
          attempts += 1;
          if (attempts === 1) {
            return Effect.fail(
              new NablaControlPlane.NablaControlPlaneHttpError({
                operation: "memoryCapture",
                status: 503,
                code: "unavailable",
                message: "store busy",
              }),
            );
          }
          sent.push(request);
          return Deferred.succeed(done, undefined).pipe(Effect.as({ status: "saved" }));
        },
      });
      const worker = yield* Effect.forkChild(capturer.deliver);
      const event = checkpointEvent();
      yield* capturer.observe(event);
      yield* capturer.observe(event); // duplicate ignored
      yield* TestClock.adjust(Duration.millis(20));
      yield* Deferred.await(done);
      yield* Fiber.interrupt(worker);
      expect(attempts).toBe(2);
      expect(sent).toHaveLength(1);
      expect(sent[0]?.turnId).toBe(providerTurnId);
    }),
  );

  it.effect("layer subscribes when configured and delivers a captured chat episode", () =>
    Effect.gen(function* () {
      const events = yield* Queue.unbounded<OrchestrationV2DomainEvent>();
      const sent = yield* Queue.unbounded<NablaMemoryCaptureRequest>();
      const env = Layer.mergeAll(
        Layer.succeed(NablaConfig.NablaConfig, {
          configured: true,
          controlPlaneUrl: "http://127.0.0.1:8000",
          connectionId: "chat-engine",
          connectionKeyFile: "/tmp/key",
          agentPollInterval: Duration.seconds(10),
          embedSecretFile: undefined,
          frameAncestors: [],
          engineInstance: undefined,
        }),
        Layer.succeed(NablaControlPlane.NablaControlPlane, {
          memoryCapture: (req: NablaMemoryCaptureRequest) =>
            Queue.offer(sent, req).pipe(Effect.as({ status: "saved", id: "mem_1" })),
        } as unknown as NablaControlPlane.NablaControlPlane["Service"]),
        Layer.succeed(ThreadManagement.ThreadManagementService, {
          streamDomainEvents: Stream.fromQueue(events),
          getThreadSnapshot: () => Effect.succeed({ projection: makeProjection() }),
        } as unknown as ThreadManagement.ThreadManagementService["Service"]),
        Layer.succeed(ProjectService.ProjectService, {
          getById: () => Effect.succeedSome({ workspaceRoot: "/repo/nabla" }),
        } as unknown as ProjectService.ProjectService["Service"]),
        Layer.succeed(NablaAgentDirectory.NablaAgentDirectory, {
          lookup: () => Effect.succeedNone,
        } as unknown as NablaAgentDirectory.NablaAgentDirectory["Service"]),
        Layer.succeed(NablaOrgDirectory.NablaOrgDirectory, {
          has: () => Effect.succeed(false),
        } as unknown as NablaOrgDirectory.NablaOrgDirectory["Service"]),
        Layer.succeed(NablaTaskThreads.NablaTaskThreads, {
          isTaskThread: () => Effect.succeed(false),
        } as unknown as NablaTaskThreads.NablaTaskThreads["Service"]),
      );

      yield* Layer.build(NablaMemoryCapturer.layer.pipe(Layer.provide(env)));
      yield* Queue.offer(events, checkpointEvent());
      const delivered = yield* Queue.take(sent);
      expect(delivered.threadId).toBe(threadId);
      expect(delivered.changedFiles).toEqual(["backend/memory/database.py"]);
    }),
  );
});

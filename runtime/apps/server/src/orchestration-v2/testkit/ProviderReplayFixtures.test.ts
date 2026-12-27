import { describe, expect, it } from "@effect/vitest";
import type { OrchestrationV2DomainEvent } from "@nabla-engine/contracts";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";

import { assertReplayParagraphStreamingTrace } from "./ProviderReplayFixtures.ts";
import type { ReplayStreamingTraceEntry } from "./ProviderReplayHarness.ts";

let nextEventId = 0;

interface TraceTargetOptions {
  readonly threadId?: string;
  readonly runId?: string | null;
  readonly outerRunId?: string;
  readonly nodeId?: string | null;
  readonly outerNodeId?: string | null;
  readonly providerTurnId?: string;
  readonly writeBatchId?: number;
}

const providerMessage = (
  atMs: number,
  id: string,
  text: string,
  streaming: boolean,
  target: Pick<TraceTargetOptions, "threadId" | "runId" | "nodeId"> = {},
): ReplayStreamingTraceEntry => ({
  kind: "provider",
  atMs,
  event: {
    type: "message.updated",
    message: {
      id,
      threadId: target.threadId ?? "thread:test",
      runId: target.runId === undefined ? "run:test" : target.runId,
      nodeId: target.nodeId === undefined ? "node:test" : target.nodeId,
      role: "assistant",
      text,
      streaming,
    },
  } as unknown as ProviderAdapter.ProviderAdapterV2Event,
});

const providerTurnItem = (
  atMs: number,
  id: string,
  text: string,
  streaming: boolean,
  type: "assistant_message" | "reasoning" = "assistant_message",
  target: Pick<TraceTargetOptions, "threadId" | "runId" | "nodeId" | "providerTurnId"> = {},
): ReplayStreamingTraceEntry => ({
  kind: "provider",
  atMs,
  event: {
    type: "turn_item.updated",
    turnItem: {
      id,
      threadId: target.threadId ?? "thread:test",
      runId: target.runId === undefined ? "run:test" : target.runId,
      nodeId: target.nodeId === undefined ? "node:test" : target.nodeId,
      providerTurnId: target.providerTurnId ?? "pturn:test",
      type,
      text,
      streaming,
      status: streaming ? "running" : "completed",
    },
  } as unknown as ProviderAdapter.ProviderAdapterV2Event,
});

/** runId를 명시한 자식 출력. traceReplayObserver처럼 그것을 받은 run도 기록에 붙인다. */
const childItemOnRun = (
  atMs: number,
  id: string,
  text: string,
  streaming: boolean,
  runId: string,
): ReplayStreamingTraceEntry => {
  const entry = providerTurnItem(atMs, id, text, streaming, "assistant_message", {
    threadId: "thread:child",
    runId,
  });
  return entry.kind === "provider" ? { ...entry, runId } : entry;
};

const persistedMessageEvent = (
  id: string,
  text: string,
  streaming: boolean,
  runId = "run:test",
  threadId = "thread:test",
  nodeId: string | null = "node:test",
  outerNodeId: string | null | undefined = undefined,
): OrchestrationV2DomainEvent => {
  const envelopeNodeId = outerNodeId === undefined ? nodeId : outerNodeId;
  return {
    id: `event:${++nextEventId}`,
    threadId,
    runId,
    ...(envelopeNodeId === null ? {} : { nodeId: envelopeNodeId }),
    type: "message.updated",
    payload: { id, threadId, runId, nodeId, role: "assistant", text, streaming },
  } as unknown as OrchestrationV2DomainEvent;
};

type PersistedTraceEntry = Extract<ReplayStreamingTraceEntry, { readonly kind: "persisted" }>;

const persistedMessage = (
  atMs: number,
  id: string,
  text: string,
  streaming: boolean,
  runId = "run:test",
  target: Pick<TraceTargetOptions, "threadId" | "nodeId" | "outerNodeId" | "writeBatchId"> = {},
): PersistedTraceEntry => ({
  kind: "persisted",
  atMs,
  ...(target.writeBatchId === undefined ? {} : { writeBatchId: target.writeBatchId }),
  event: persistedMessageEvent(
    id,
    text,
    streaming,
    runId,
    target.threadId ?? "thread:test",
    target.nodeId === undefined ? "node:test" : target.nodeId,
    target.outerNodeId,
  ),
});

const persistedTurnItemEvent = (
  id: string,
  text: string,
  streaming: boolean,
  type: "assistant_message" | "reasoning" = "assistant_message",
  status: "running" | "completed" | "interrupted" | "failed" | "cancelled" = streaming
    ? "running"
    : "completed",
  target: Pick<
    TraceTargetOptions,
    "threadId" | "runId" | "outerRunId" | "nodeId" | "outerNodeId" | "providerTurnId"
  > = {},
): OrchestrationV2DomainEvent => {
  const threadId = target.threadId ?? "thread:test";
  const payloadRunId = target.runId === undefined ? "run:test" : target.runId;
  const nodeId = target.nodeId === undefined ? "node:test" : target.nodeId;
  const envelopeNodeId = target.outerNodeId === undefined ? nodeId : target.outerNodeId;
  return {
    id: `event:${++nextEventId}`,
    threadId,
    runId: target.outerRunId ?? payloadRunId ?? "run:test",
    ...(envelopeNodeId === null ? {} : { nodeId: envelopeNodeId }),
    type: "turn-item.updated",
    payload: {
      id,
      threadId,
      runId: payloadRunId,
      nodeId,
      providerTurnId: target.providerTurnId ?? "pturn:test",
      type,
      text,
      streaming,
      status,
    },
  } as unknown as OrchestrationV2DomainEvent;
};

const persistedTurnItem = (
  atMs: number,
  id: string,
  text: string,
  streaming: boolean,
  type: "assistant_message" | "reasoning" = "assistant_message",
  status: "running" | "completed" | "interrupted" | "failed" | "cancelled" = streaming
    ? "running"
    : "completed",
  target: TraceTargetOptions = {},
): PersistedTraceEntry => ({
  kind: "persisted",
  atMs,
  ...(target.writeBatchId === undefined ? {} : { writeBatchId: target.writeBatchId }),
  event: persistedTurnItemEvent(id, text, streaming, type, status, target),
});

const persistedThreadCreated = (
  atMs: number,
  threadId = "thread:root",
  worktreePath: string | null = "/repo",
  writeBatchId?: number,
): PersistedTraceEntry => ({
  kind: "persisted",
  atMs,
  ...(writeBatchId === undefined ? {} : { writeBatchId }),
  event: {
    id: `event:${++nextEventId}`,
    threadId,
    type: "thread.created",
    payload: { id: threadId, worktreePath },
  } as unknown as OrchestrationV2DomainEvent,
});

const persistedThreadMetadataUpdated = (
  atMs: number,
  threadId = "thread:root",
  worktreePath: string | null = "/repo-worktree",
  writeBatchId?: number,
): PersistedTraceEntry => ({
  kind: "persisted",
  atMs,
  ...(writeBatchId === undefined ? {} : { writeBatchId }),
  event: {
    id: `event:${++nextEventId}`,
    threadId,
    type: "thread.metadata-updated",
    payload: { id: threadId, worktreePath },
  } as unknown as OrchestrationV2DomainEvent,
});

const persistedRunCreated = (
  atMs: number,
  target: TraceTargetOptions = {},
): PersistedTraceEntry => {
  const runId = target.runId ?? "run:test";
  const threadId = target.threadId ?? "thread:root";
  return {
    kind: "persisted",
    atMs,
    ...(target.writeBatchId === undefined ? {} : { writeBatchId: target.writeBatchId }),
    event: {
      id: `event:${++nextEventId}`,
      threadId,
      runId,
      type: "run.created",
      payload: { id: runId, threadId, status: "queued" },
    } as unknown as OrchestrationV2DomainEvent,
  };
};

const persistedRunUpdate = (
  atMs: number,
  status: "starting" | "running" | "interrupted" | "failed" | "cancelled" | "completed" | "waiting",
  target: TraceTargetOptions = {},
): PersistedTraceEntry => {
  const runId = target.runId ?? "run:test";
  const threadId = target.threadId ?? "thread:test";
  const nodeId = target.outerNodeId ?? target.nodeId;
  return {
    kind: "persisted",
    atMs,
    ...(target.writeBatchId === undefined ? {} : { writeBatchId: target.writeBatchId }),
    event: {
      id: `event:${++nextEventId}`,
      threadId,
      runId,
      ...(nodeId === undefined || nodeId === null ? {} : { nodeId }),
      type: "run.updated",
      payload: { id: runId, threadId, status },
    } as unknown as OrchestrationV2DomainEvent,
  };
};

const persistedRunAttemptUpdate = (
  atMs: number,
  status: "completed" | "interrupted" | "failed" | "cancelled",
  target: TraceTargetOptions = {},
): PersistedTraceEntry => {
  const runId = target.runId ?? "run:test";
  const threadId = target.threadId ?? "thread:test";
  return {
    kind: "persisted",
    atMs,
    ...(target.writeBatchId === undefined ? {} : { writeBatchId: target.writeBatchId }),
    event: {
      id: `event:${++nextEventId}`,
      threadId,
      runId,
      type: "run-attempt.updated",
      payload: { id: `attempt:${nextEventId}`, runId, status },
    } as unknown as OrchestrationV2DomainEvent,
  };
};

const persistedSubagentUpdate = (
  atMs: number,
  status: "running" | "interrupted" | "failed" | "cancelled" | "completed",
  childThreadId: string | null,
  target: TraceTargetOptions & { readonly origin?: "provider_native" | "app_owned" } = {},
): PersistedTraceEntry => {
  const payloadRunId = target.runId === undefined ? "run:test" : target.runId;
  const outerRunId = target.outerRunId ?? payloadRunId ?? "run:test";
  const threadId = target.threadId ?? "thread:test";
  return {
    kind: "persisted",
    atMs,
    ...(target.writeBatchId === undefined ? {} : { writeBatchId: target.writeBatchId }),
    event: {
      id: `event:${++nextEventId}`,
      threadId,
      runId: outerRunId,
      type: "subagent.updated",
      payload: {
        id: `subagent:${nextEventId}`,
        threadId,
        runId: payloadRunId,
        childThreadId,
        status,
        ...(target.origin === undefined ? {} : { origin: target.origin }),
      },
    } as unknown as OrchestrationV2DomainEvent,
  };
};

const persistedSubagentTurnItem = (
  atMs: number,
  status: "running" | "interrupted" | "failed" | "cancelled" | "completed",
  childThreadId: string | null,
  target: TraceTargetOptions = {},
): PersistedTraceEntry => {
  const runId = target.runId === undefined ? "run:test" : target.runId;
  const threadId = target.threadId ?? "thread:root";
  return {
    kind: "persisted",
    atMs,
    ...(target.writeBatchId === undefined ? {} : { writeBatchId: target.writeBatchId }),
    event: {
      id: `event:${++nextEventId}`,
      threadId,
      runId: target.outerRunId ?? runId ?? "run:test",
      type: "turn-item.updated",
      payload: {
        id: `subagent-item:${nextEventId}`,
        subagentId: `subagent:${nextEventId}`,
        threadId,
        runId,
        childThreadId,
        type: "subagent",
        status,
      },
    } as unknown as OrchestrationV2DomainEvent,
  };
};

const persistedAssistantNode = (
  atMs: number,
  status: "running" | "completed",
): ReplayStreamingTraceEntry => ({
  kind: "persisted",
  atMs,
  event: {
    id: `event:${++nextEventId}`,
    type: "node.updated",
    payload: { kind: "assistant_message", status },
  } as unknown as OrchestrationV2DomainEvent,
});

const persistedCheckpointCaptured = (atMs: number, runId: string): PersistedTraceEntry => ({
  kind: "persisted",
  atMs,
  event: {
    id: `event:${++nextEventId}`,
    threadId: "thread:root",
    runId,
    type: "checkpoint.captured",
    payload: {},
  } as unknown as OrchestrationV2DomainEvent,
});

describe("assertReplayParagraphStreamingTrace", () => {
  it("accepts valid paragraph-boundary streaming and 800ms idle flushes", () => {
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "First paragraph.\n\nTail", true),
        persistedMessage(0, "m1", "First paragraph.\n\n", true),
        providerTurnItem(0, "t1", "First paragraph.\n\nTail", true),
        persistedTurnItem(0, "t1", "First paragraph.\n\n", true),
        providerMessage(0, "m1", "First paragraph.\n\nTail.", false),
        persistedMessage(0, "m1", "First paragraph.\n\nTail.", false),
        providerTurnItem(0, "t1", "First paragraph.\n\nTail.", false),
        persistedTurnItem(0, "t1", "First paragraph.\n\nTail.", false),

        providerTurnItem(0, "r1", "Step 1.\n\nStep 2", true, "reasoning"),
        persistedTurnItem(0, "r1", "Step 1.\n\n", true, "reasoning"),
        providerTurnItem(0, "r1", "Step 1.\n\nStep 2.", false, "reasoning"),
        persistedTurnItem(0, "r1", "Step 1.\n\nStep 2.", false, "reasoning"),

        providerMessage(0, "m2", "```ts\nx()\n```\nAfter", true),
        persistedMessage(0, "m2", "```ts\nx()\n```\n", true),
        providerMessage(0, "m2", "```ts\nx()\n```\nAfter", false),
        persistedMessage(0, "m2", "```ts\nx()\n```\nAfter", false),

        providerMessage(0, "m3", "Steps:\n\n- one\n", true),
        persistedMessage(0, "m3", "Steps:\n\n", true),
        providerMessage(400, "m3", "Steps:\n\n- one\n- two", true),
        persistedMessage(400, "m3", "Steps:\n\n- one\n", true),
        providerMessage(400, "m3", "Steps:\n\n- one\n- two", false),
        persistedMessage(400, "m3", "Steps:\n\n- one\n- two", false),

        providerMessage(0, "m4", "Intro\n", true),
        providerMessage(0, "m4", "Intro\n## Next\nBody", true),
        persistedMessage(0, "m4", "Intro\n", true),
        providerMessage(0, "m4", "Intro\n## Next\nBody", false),
        persistedMessage(0, "m4", "Intro\n## Next\nBody", false),

        // Legitimate 800ms idle flush of held partial text.
        providerMessage(10, "m5", "fixture simple ", true),
        providerTurnItem(10, "t5", "fixture simple ", true),
        { kind: "idle_flush", atMs: 810 },
        persistedMessage(810, "m5", "fixture simple ", true),
        persistedTurnItem(810, "t5", "fixture simple ", true),
        providerMessage(810, "m5", "fixture simple ok", false),
        persistedMessage(810, "m5", "fixture simple ok", false),
        providerTurnItem(810, "t5", "fixture simple ok", false),
        persistedTurnItem(810, "t5", "fixture simple ok", false),

        persistedAssistantNode(810, "completed"),
      ]),
    ).not.toThrow();
  });

  it("rejects premature partial output before 800ms idle flush even with no running node", () => {
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "fixture simple ", true),
        persistedMessage(0, "m1", "fixture simple ", true),
        providerMessage(0, "m1", "fixture simple ok", false),
        persistedMessage(0, "m1", "fixture simple ok", false),
      ]),
    ).toThrow(/premature or unexpected streaming artifact message\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "fixture simple ", true),
        persistedMessage(799, "m1", "fixture simple ", true),
      ]),
    ).toThrow(/premature or unexpected streaming artifact message\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "t1", "fixture simple ", true),
        persistedTurnItem(0, "t1", "fixture simple ", true),
        providerTurnItem(0, "t1", "fixture simple ok", false),
        persistedTurnItem(0, "t1", "fixture simple ok", false),
      ]),
    ).toThrow(/premature or unexpected streaming artifact turn-item\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "r1", "I should ", true, "reasoning"),
        persistedTurnItem(0, "r1", "I should ", true, "reasoning"),
        providerTurnItem(0, "r1", "I should answer exactly.", false, "reasoning"),
        persistedTurnItem(0, "r1", "I should answer exactly.", false, "reasoning"),
      ]),
    ).toThrow(/premature or unexpected streaming artifact turn-item\.updated/);
  });

  it("rejects retrospective lookahead before a heading arrives and fabricated input text", () => {
    // Heading has not arrived yet when "Intro\n" is persisted.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "Intro\n", true),
        persistedMessage(0, "m1", "Intro\n", true),
        providerMessage(0, "m1", "Intro\n## Heading\nBody", true),
        providerMessage(0, "m1", "Intro\n## Heading\nBody", false),
        persistedMessage(0, "m1", "Intro\n## Heading\nBody", false),
      ]),
    ).toThrow(/premature or unexpected streaming artifact message\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "t1", "Intro\n", true),
        persistedTurnItem(0, "t1", "Intro\n", true),
        providerTurnItem(0, "t1", "Intro\n## Heading\nBody", true),
        providerTurnItem(0, "t1", "Intro\n## Heading\nBody", false),
        persistedTurnItem(0, "t1", "Intro\n## Heading\nBody", false),
      ]),
    ).toThrow(/premature or unexpected streaming artifact turn-item\.updated/);

    // Fabricated paragraph break not present in provider input.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "t1", "√391 ≈ 19.8,", true),
        persistedTurnItem(0, "t1", "√391 ≈ 19.8,\n\n", true),
      ]),
    ).toThrow(/premature or unexpected streaming artifact turn-item\.updated/);

    // Persisted streaming snapshot with no prior provider streaming input.
    expect(() =>
      assertReplayParagraphStreamingTrace([persistedMessage(0, "m1", "Fabricated\n\n", true)]),
    ).toThrow(/without prior provider streaming input/);
  });

  it("rejects running nodes, throttle breaches, duplicates, reopens, and untracked domain events", () => {
    expect(() =>
      assertReplayParagraphStreamingTrace([persistedAssistantNode(0, "running")]),
    ).toThrow(/running assistant message nodes/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "A\n\nB", true),
        persistedMessage(0, "m1", "A\n\n", true),
        providerMessage(100, "m1", "A\n\nB\n\nC", true),
        persistedMessage(100, "m1", "A\n\nB\n\n", true),
      ]),
    ).toThrow(/premature or unexpected streaming artifact/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "First.\n\nTail", true),
        persistedMessage(0, "m1", "First.\n\n", true),
        persistedMessage(500, "m1", "First.\n\n", true),
      ]),
    ).toThrow(/duplicate streaming artifact/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "First.\n\nSecond.", false),
        persistedMessage(0, "m1", "First.\n\nSecond.", false),
        providerMessage(10, "m1", "First.\n\nSecond.", true),
        persistedMessage(10, "m1", "First.\n\n", true),
      ]),
    ).toThrow(/reopen finalized artifact/);

    const untracked = persistedMessageEvent("m9", "First.\n\n", true);
    expect(() => assertReplayParagraphStreamingTrace([], [untracked])).toThrow(
      /must match the verified replay streaming trace/,
    );
  });

  it("allows 400ms boundary delivery even when the first persisted event occurredAt lags by 1ms", () => {
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "Para 1.\n\nTail 1", true),
        persistedMessage(1, "m1", "Para 1.\n\n", true),
        providerMessage(400, "m1", "Para 1.\n\nPara 2.\n\nTail 2", true),
        persistedMessage(400, "m1", "Para 1.\n\nPara 2.\n\n", true),
        providerMessage(400, "m1", "Para 1.\n\nPara 2.\n\nTail 2.", false),
        persistedMessage(400, "m1", "Para 1.\n\nPara 2.\n\nTail 2.", false),
      ]),
    ).not.toThrow();

    // Same 1ms persistence lag after an 800ms idle flush still allows a 400ms boundary delivery.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m2", "Lead", true),
        { kind: "idle_flush", atMs: 800 },
        persistedMessage(801, "m2", "Lead", true),
        providerMessage(1200, "m2", "Lead\n\nNext", true),
        persistedMessage(1200, "m2", "Lead\n\n", true),
        providerMessage(1200, "m2", "Lead\n\nNext.", false),
        persistedMessage(1200, "m2", "Lead\n\nNext.", false),
      ]),
    ).not.toThrow();

    // Still rejects when the filter itself fired at 399ms even if persistence occurred at 400ms.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "Para 1.\n\nTail 1", true),
        persistedMessage(0, "m1", "Para 1.\n\n", true),
        providerMessage(399, "m1", "Para 1.\n\nPara 2.\n\nTail 2", true),
        persistedMessage(400, "m1", "Para 1.\n\nPara 2.\n\n", true),
      ]),
    ).toThrow(/premature or unexpected streaming artifact message\.updated/);
  });

  it("rejects premature partial output persisted as streaming:false while allowing valid finals and interrupt settlement", () => {
    // Premature partial streaming:false before provider sends final text.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "fixture simple ", true),
        persistedMessage(0, "m1", "fixture simple ", false),
        providerMessage(0, "m1", "fixture simple ok", false),
        persistedMessage(0, "m1", "fixture simple ok", false),
      ]),
    ).toThrow(/premature or unconfirmed final artifact message\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "t1", "fixture simple ", true),
        persistedTurnItem(0, "t1", "fixture simple ", false),
        providerTurnItem(0, "t1", "fixture simple ok", false),
        persistedTurnItem(0, "t1", "fixture simple ok", false),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Legitimate interrupt settlement of an already idle-flushed streaming artifact passes,
    // including when run.updated follows message.updated in the same atomic write batch.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m2", "partial output", true),
        providerTurnItem(0, "t2", "partial output", true),
        { kind: "idle_flush", atMs: 800 },
        persistedMessage(800, "m2", "partial output", true),
        persistedTurnItem(800, "t2", "partial output", true),
        persistedMessage(805, "m2", "partial output", false, "run:test", { writeBatchId: 10 }),
        persistedTurnItem(805, "t2", "partial output", false, "assistant_message", "interrupted", {
          writeBatchId: 10,
        }),
        persistedRunUpdate(805, "interrupted", { writeBatchId: 10 }),
      ]),
    ).not.toThrow();

    // An earlier interrupted run on the same thread must not excuse a premature final in a later run.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedRunUpdate(100, "interrupted", { runId: "run:first", writeBatchId: 1 }),
        providerMessage(200, "m3", "Para 1.\n\nTail", true, { runId: "run:second" }),
        persistedMessage(200, "m3", "Para 1.\n\n", true, "run:second", { writeBatchId: 2 }),
        persistedMessage(205, "m3", "Para 1.\n\n", false, "run:second", { writeBatchId: 3 }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact message\.updated/);
  });

  it("allows child turn-item settlement with provider snapshot text on root interrupt or failure", () => {
    for (const status of ["interrupted", "failed"] as const) {
      expect(() =>
        assertReplayParagraphStreamingTrace([
          providerTurnItem(0, "child-item", "First.\n\nTail", true, "assistant_message", {
            threadId: "thread:child",
            runId: null,
          }),
          persistedTurnItem(0, "child-item", "First.\n\n", true, "assistant_message", "running", {
            threadId: "thread:child",
            runId: null,
            writeBatchId: 1,
          }),
          persistedTurnItem(
            10,
            "child-item",
            "First.\n\nTail",
            false,
            "assistant_message",
            status,
            {
              threadId: "thread:child",
              runId: null,
              writeBatchId: 2,
            },
          ),
          persistedRunUpdate(10, status, {
            threadId: "thread:root",
            runId: "run:test",
            writeBatchId: 2,
          }),
        ]),
      ).not.toThrow();
    }

    // Rejects fabricated text or non-terminal/completed status even during root failure.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "child-item", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "child-item", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          writeBatchId: 1,
        }),
        persistedTurnItem(
          10,
          "child-item",
          "First.\n\nTail!",
          false,
          "assistant_message",
          "failed",
          {
            threadId: "thread:child",
            runId: null,
            writeBatchId: 2,
          },
        ),
        persistedRunUpdate(10, "failed", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 2,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);
  });

  it("rejects premature finals excused only by sibling subagent failure or same-timestamp writes", () => {
    // Sibling subagent failure before a premature root streaming:false must not excuse it.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "First.\n\nTail", true),
        persistedMessage(0, "m1", "First.\n\n", true, "run:test", { writeBatchId: 1 }),
        persistedSubagentUpdate(5, "failed", "thread:other-child", { writeBatchId: 2 }),
        persistedMessage(6, "m1", "First.\n\n", false, "run:test", { writeBatchId: 3 }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact message\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "t1", "First.\n\nTail", true),
        persistedTurnItem(0, "t1", "First.\n\n", true, "assistant_message", "running", {
          writeBatchId: 1,
        }),
        persistedSubagentUpdate(5, "failed", "thread:other-child", { writeBatchId: 2 }),
        persistedTurnItem(6, "t1", "First.\n\n", false, "assistant_message", "completed", {
          writeBatchId: 3,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Same timestamp alone (different writeBatchId) must not treat a trailing failure as same commit.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "First.\n\nTail", true),
        persistedMessage(0, "m1", "First.\n\n", true, "run:test", { writeBatchId: 1 }),
        persistedMessage(10, "m1", "First.\n\n", false, "run:test", { writeBatchId: 2 }),
        persistedRunUpdate(10, "failed", { writeBatchId: 3 }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact message\.updated/);

    // Legitimate subagent lost-work settlement of that exact child thread in the same batch passes.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "c1", "Child.\n\nTail", true, "assistant_message", {
          threadId: "thread:child-a",
          runId: null,
        }),
        persistedTurnItem(0, "c1", "Child.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child-a",
          runId: null,
          writeBatchId: 1,
        }),
        persistedSubagentUpdate(10, "failed", "thread:child-a", { writeBatchId: 2 }),
        persistedTurnItem(10, "c1", "Child.\n\n", false, "assistant_message", "failed", {
          threadId: "thread:child-a",
          runId: null,
          writeBatchId: 2,
        }),
      ]),
    ).not.toThrow();
  });

  it("rejects dropped accepted provider finals, dropped intermediate streaming, and early/missing idle_flush timers", () => {
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m1", "fixture simple ", true),
        { kind: "idle_flush", atMs: 800 },
        persistedMessage(800, "m1", "fixture simple ", true),
        providerMessage(900, "m1", "fixture simple ok", false),
      ]),
    ).toThrow(/dropped accepted provider final artifact message:m1/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "t1", "fixture simple ", true),
        { kind: "idle_flush", atMs: 800 },
        persistedTurnItem(800, "t1", "fixture simple ", true),
        providerTurnItem(900, "t1", "fixture simple ok", false),
      ]),
    ).toThrow(/dropped accepted provider final artifact turn_item:assistant_message:t1/);

    // Dropping an expected intermediate paragraph-boundary delivery must fail.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m3", "Para 1.\n\nTail", true),
        providerMessage(10, "m3", "Para 1.\n\nTail.", false),
        persistedMessage(10, "m3", "Para 1.\n\nTail.", false),
      ]),
    ).toThrow(/dropped expected paragraph_boundary streaming artifact message\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "item-3", "Para 1.\n\nTail", true),
        providerTurnItem(10, "item-3", "Para 1.\n\nTail.", false),
        persistedTurnItem(10, "item-3", "Para 1.\n\nTail.", false),
      ]),
    ).toThrow(/dropped expected paragraph_boundary streaming artifact turn-item\.updated/);

    // Dropping an expected 800ms idle_flush delivery must fail.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m4", "fixture simple ", true),
        { kind: "idle_flush", atMs: 800 },
        providerMessage(900, "m4", "fixture simple ok", false),
        persistedMessage(900, "m4", "fixture simple ok", false),
      ]),
    ).toThrow(/dropped expected idle_flush streaming artifact message\.updated/);

    // Idle flush timer firing at 799ms must fail even if EventSink stamped occurredAt at 800ms.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m2", "fixture simple ", true),
        { kind: "idle_flush", atMs: 799 },
        persistedMessage(800, "m2", "fixture simple ", true),
      ]),
    ).toThrow(/premature or unexpected streaming artifact message\.updated/);

    // Missing idle_flush timer entry altogether must fail at 800ms.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m5", "fixture simple ", true),
        persistedMessage(800, "m5", "fixture simple ", true),
      ]),
    ).toThrow(/premature or unexpected streaming artifact message\.updated/);
  });

  it("allows workspace-handoff child settlement while rejecting normal completion, cross-run subagent excuses, and missing settlement evidence", () => {
    const threadCreated = persistedThreadCreated(0, "thread:root", "/repo", 0);
    const runCreated = persistedRunCreated(0, {
      threadId: "thread:root",
      runId: "run:test",
      writeBatchId: 0,
    });
    const childStream = persistedTurnItem(
      0,
      "child-handoff",
      "First.\n\n",
      true,
      "assistant_message",
      "running",
      { threadId: "thread:child", runId: null, writeBatchId: 1 },
    );
    const subagentCompleted = persistedSubagentUpdate(5, "completed", "thread:child", {
      threadId: "thread:root",
      runId: "run:test",
      writeBatchId: 2,
    });
    const workspaceMoved = persistedThreadMetadataUpdated(8, "thread:root", "/repo-worktree", 2);
    const childSettled = persistedTurnItem(
      10,
      "child-handoff",
      "First.\n\nTail",
      false,
      "assistant_message",
      "interrupted",
      { threadId: "thread:child", runId: null, writeBatchId: 3 },
    );
    const attemptCompleted = persistedRunAttemptUpdate(10, "completed", {
      threadId: "thread:root",
      runId: "run:test",
      writeBatchId: 3,
    });
    const runWaiting = persistedRunUpdate(10, "waiting", {
      threadId: "thread:root",
      runId: "run:test",
      writeBatchId: 3,
    });
    const handoffTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      threadCreated,
      runCreated,
      providerTurnItem(0, "child-handoff", "First.\n\nTail", true, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      childStream,
      subagentCompleted,
      workspaceMoved,
      childSettled,
      attemptCompleted,
      runWaiting,
    ];
    const handoffDomainEvents = [
      threadCreated,
      runCreated,
      childStream,
      subagentCompleted,
      workspaceMoved,
      childSettled,
      attemptCompleted,
      runWaiting,
    ].map((entry) => entry.event);
    expect(() =>
      assertReplayParagraphStreamingTrace(handoffTrace, handoffDomainEvents),
    ).not.toThrow();

    // Workspace materialized from null worktreePath also proves workspace handoff.
    const nullWorktreeCreated = persistedThreadCreated(0, "thread:root", null, 0);
    const nullToWorktreeTrace = [nullWorktreeCreated, ...handoffTrace.slice(1)];
    const nullToWorktreeDomainEvents = [nullWorktreeCreated.event, ...handoffDomainEvents.slice(1)];
    expect(() =>
      assertReplayParagraphStreamingTrace(nullToWorktreeTrace, nullToWorktreeDomainEvents),
    ).not.toThrow();

    // Removing run.updated or thread.metadata-updated settlement evidence from domainEvents must fail.
    expect(() =>
      assertReplayParagraphStreamingTrace(
        handoffTrace,
        handoffDomainEvents.filter((event) => event.type !== "run.updated"),
      ),
    ).toThrow(/terminal settlement evidence event run\.updated.*missing from domainEvents/);
    expect(() =>
      assertReplayParagraphStreamingTrace(
        handoffTrace,
        handoffDomainEvents.filter((event) => event.type !== "thread.metadata-updated"),
      ),
    ).toThrow(
      /terminal settlement evidence event thread\.metadata-updated.*missing from domainEvents/,
    );

    // Normal root completion (`waiting` + completed attempt) without a workspace move must reject
    // an injected child interrupted settlement (Item 3).
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "child-normal", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "child-normal", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          writeBatchId: 1,
        }),
        persistedSubagentUpdate(5, "completed", "thread:child", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 2,
        }),
        persistedTurnItem(
          10,
          "child-normal",
          "First.\n\nTail",
          false,
          "assistant_message",
          "interrupted",
          { threadId: "thread:child", runId: null, writeBatchId: 3 },
        ),
        persistedRunAttemptUpdate(10, "completed", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 3,
        }),
        persistedRunUpdate(10, "waiting", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 3,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Metadata updates that keep the same worktreePath do not prove workspace handoff.
    const unchangedMetadata = persistedThreadMetadataUpdated(8, "thread:root", "/repo", 2);
    expect(() =>
      assertReplayParagraphStreamingTrace(
        handoffTrace.map((entry) => (entry === workspaceMoved ? unchangedMetadata : entry)),
      ),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // A later continuation run completing normally after an earlier run's workspace handoff
    // must not reuse that earlier workspace move to excuse an injected child interruption.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        ...handoffTrace,
        persistedRunCreated(11, { threadId: "thread:root", runId: "run:next", writeBatchId: 4 }),
        persistedRunUpdate(11, "running", {
          threadId: "thread:root",
          runId: "run:next",
          writeBatchId: 4,
        }),
        persistedSubagentUpdate(12, "running", "thread:child-2", {
          threadId: "thread:root",
          runId: "run:next",
          writeBatchId: 5,
        }),
        providerTurnItem(12, "child-next", "Next.\n\nTail", true, "assistant_message", {
          threadId: "thread:child-2",
          runId: null,
        }),
        persistedTurnItem(12, "child-next", "Next.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child-2",
          runId: null,
          outerRunId: "run:next",
          writeBatchId: 6,
        }),
        persistedTurnItem(
          15,
          "child-next",
          "Next.\n\nTail",
          false,
          "assistant_message",
          "interrupted",
          {
            threadId: "thread:child-2",
            runId: null,
            outerRunId: "run:next",
            writeBatchId: 7,
          },
        ),
        persistedRunAttemptUpdate(15, "completed", {
          threadId: "thread:root",
          runId: "run:next",
          writeBatchId: 7,
        }),
        persistedRunUpdate(15, "waiting", {
          threadId: "thread:root",
          runId: "run:next",
          writeBatchId: 7,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Same childThreadId but different runId on subagent.updated(failed) in the same batch must fail.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child-a", {
          runId: "run:one",
          writeBatchId: 0,
        }),
        providerTurnItem(0, "c-cross", "Child.\n\nTail", true, "assistant_message", {
          threadId: "thread:child-a",
          runId: null,
        }),
        persistedTurnItem(0, "c-cross", "Child.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child-a",
          runId: null,
          outerRunId: "run:one",
          writeBatchId: 1,
        }),
        persistedSubagentUpdate(10, "failed", "thread:child-a", {
          runId: "run:other",
          writeBatchId: 2,
        }),
        persistedTurnItem(10, "c-cross", "Child.\n\n", false, "assistant_message", "failed", {
          threadId: "thread:child-a",
          runId: null,
          outerRunId: "run:one",
          writeBatchId: 2,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);
  });

  it("rejects providerTurnId/nodeId tampering, child outer runId swaps, and status mismatches even across both trace and domainEvents", () => {
    // Swapping payload.providerTurnId in both trace and domainEvents must fail for streaming and final.
    const badStreamingTurnId = persistedTurnItemEvent(
      "t1",
      "Para 1.\n\n",
      true,
      "assistant_message",
      "running",
      { providerTurnId: "pturn:tampered" },
    );
    expect(() =>
      assertReplayParagraphStreamingTrace(
        [
          providerTurnItem(0, "t1", "Para 1.\n\nTail", true),
          { kind: "persisted", atMs: 0, event: badStreamingTurnId },
        ],
        [badStreamingTurnId],
      ),
    ).toThrow(/mismatched target identity/);

    const badFinalNodeId = persistedTurnItemEvent(
      "t2",
      "Done.",
      false,
      "assistant_message",
      "completed",
      { nodeId: "node:tampered" },
    );
    expect(() =>
      assertReplayParagraphStreamingTrace(
        [
          providerTurnItem(0, "t2", "Done.", false),
          { kind: "persisted", atMs: 0, event: badFinalNodeId },
        ],
        [badFinalNodeId],
      ),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Swapping outer runId on a child with provider runId: null must fail when known runIds disagree.
    const runEvent = persistedRunUpdate(0, "waiting", {
      threadId: "thread:root",
      runId: "run:actual",
      writeBatchId: 1,
    });
    const subagentEvent = persistedSubagentUpdate(0, "completed", "thread:child", {
      threadId: "thread:root",
      runId: "run:actual",
      writeBatchId: 1,
    });
    const tamperedChildOuterRun = persistedTurnItemEvent(
      "c1",
      "Child done.",
      false,
      "assistant_message",
      "completed",
      { threadId: "thread:child", runId: null, outerRunId: "run:tampered" },
    );
    expect(() =>
      assertReplayParagraphStreamingTrace(
        [
          runEvent,
          subagentEvent,
          providerTurnItem(0, "c1", "Child done.", false, "assistant_message", {
            threadId: "thread:child",
            runId: null,
          }),
          { kind: "persisted", atMs: 0, event: tamperedChildOuterRun },
        ],
        [runEvent.event, subagentEvent.event, tamperedChildOuterRun],
      ),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Tampering final streaming:false status to running or streaming:true status to failed must fail.
    const badFinalStatus = persistedTurnItemEvent(
      "item-status-1",
      "Done.",
      false,
      "assistant_message",
      "running",
    );
    expect(() =>
      assertReplayParagraphStreamingTrace(
        [
          providerTurnItem(0, "item-status-1", "Done.", false),
          { kind: "persisted", atMs: 0, event: badFinalStatus },
        ],
        [badFinalStatus],
      ),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    const badStreamingStatus = persistedTurnItemEvent(
      "t4",
      "Para 1.\n\n",
      true,
      "assistant_message",
      "failed",
    );
    expect(() =>
      assertReplayParagraphStreamingTrace(
        [
          providerTurnItem(0, "t4", "Para 1.\n\nTail", true),
          { kind: "persisted", atMs: 0, event: badStreamingStatus },
        ],
        [badStreamingStatus],
      ),
    ).toThrow(/invalid status "failed"/);
  });

  it("rejects domainEvents whose content, internal identifiers, or order diverge from trace, and rejects target identity swaps", () => {
    const streamed = persistedMessageEvent("m1", "First.\n\n", true);
    const final = persistedMessageEvent("m1", "First.\n\nSecond.", false);
    const finalItem = persistedTurnItemEvent("t1", "First.\n\nSecond.", false);
    const validTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerMessage(0, "m1", "First.\n\nSecond", true),
      { kind: "persisted", atMs: 0, event: streamed },
      providerMessage(0, "m1", "First.\n\nSecond.", false),
      { kind: "persisted", atMs: 0, event: final },
      providerTurnItem(0, "t1", "First.\n\nSecond.", false),
      { kind: "persisted", atMs: 0, event: finalItem },
    ];

    expect(() =>
      assertReplayParagraphStreamingTrace(validTrace, [streamed, final, finalItem]),
    ).not.toThrow();

    // Same event ID, mutated body to premature partial text.
    const mutatedBody = {
      ...streamed,
      payload:
        streamed.type === "message.updated"
          ? { ...streamed.payload, text: "First." }
          : streamed.payload,
    } as OrchestrationV2DomainEvent;
    expect(() =>
      assertReplayParagraphStreamingTrace(validTrace, [mutatedBody, final, finalItem]),
    ).toThrow(/must match the verified replay streaming trace/);

    // Same envelope ID/text/order, mutated payload-internal identifier in domainEvents.
    const mutatedInternalId = {
      ...finalItem,
      payload:
        finalItem.type === "turn-item.updated"
          ? { ...finalItem.payload, providerTurnId: "pturn:tampered" }
          : finalItem.payload,
    } as OrchestrationV2DomainEvent;
    expect(() =>
      assertReplayParagraphStreamingTrace(validTrace, [streamed, final, mutatedInternalId]),
    ).toThrow(/must match the verified replay streaming trace/);

    // Same IDs and bodies, reversed persistence order.
    expect(() =>
      assertReplayParagraphStreamingTrace(validTrace, [final, streamed, finalItem]),
    ).toThrow(/must match the verified replay streaming trace/);

    // Swapping persisted threadId/runId to another target even when trace and domainEvents match.
    const swappedTargetFinal = persistedMessageEvent(
      "m1",
      "First.\n\nSecond.",
      false,
      "run:other",
      "thread:other",
    );
    const swappedTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerMessage(0, "m1", "First.\n\nSecond.", false),
      { kind: "persisted", atMs: 0, event: swappedTargetFinal },
    ];
    expect(() => assertReplayParagraphStreamingTrace(swappedTrace, [swappedTargetFinal])).toThrow(
      /premature or unconfirmed final artifact message\.updated/,
    );
  });

  it("allows a child handed off to another run to drop held text on the prior run's idle_flush while enforcing post-handoff and root flushes", () => {
    // Item 1: run:one holds child text (including before and after subagent.updated, plus a held tail),
    // then run:two takes over the child before run:one's 800ms idle_flush fires.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "c-before", "held before subagent", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 1,
        }),
        providerMessage(0, "c-msg", "held child message", true, {
          threadId: "thread:child",
          runId: null,
        }),
        providerTurnItem(0, "c-para", "First.\n\nHeld tail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "c-para", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:one",
          writeBatchId: 2,
        }),
        providerMessage(0, "m-root", "Root partial", true, {
          threadId: "thread:root",
          runId: "run:one",
        }),
        persistedSubagentUpdate(100, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 3,
        }),
        { kind: "idle_flush", atMs: 800 },
        // Root still flushes; handed-off child text is intentionally dropped by run:one.
        persistedMessage(800, "m-root", "Root partial", true, "run:one", {
          threadId: "thread:root",
          writeBatchId: 4,
        }),
        // Even if run:one later interrupts, it detached the child and does not settle c-para.
        persistedMessage(850, "m-root", "Root partial", false, "run:one", {
          threadId: "thread:root",
          writeBatchId: 5,
        }),
        persistedRunUpdate(850, "interrupted", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 5,
        }),
      ]),
    ).not.toThrow();

    // If run:one still persists the dropped child text after handoff, verification must fail.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 1,
        }),
        providerTurnItem(0, "c-stale", "held child", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedSubagentUpdate(100, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 2,
        }),
        { kind: "idle_flush", atMs: 800 },
        persistedTurnItem(800, "c-stale", "held child", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:one",
          writeBatchId: 3,
        }),
      ]),
    ).toThrow(/without prior provider streaming input/);

    // New child streaming accepted after handoff to run:two must still idle-flush under run:two.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 1,
        }),
        providerTurnItem(0, "c-old", "old held", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedSubagentUpdate(100, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 2,
        }),
        providerTurnItem(200, "c-new", "new held", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        { kind: "idle_flush", atMs: 1000 },
      ]),
    ).toThrow(/dropped expected idle_flush streaming artifact turn_item:assistant_message:c-new/);
  });

  it("allows an 800ms idle_flush whose persisted timestamp skews to 799ms while preserving the 800ms throttle anchor", () => {
    // Item 2: RunExecutionService clamps idle_flush to Math.max(now, wokeAt) = 800ms, while
    // EventSink's DateTime.now can still read 799ms.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m-skew", "fixture simple ", true),
        providerTurnItem(0, "t-skew", "fixture simple ", true),
        { kind: "idle_flush", atMs: 800 },
        persistedMessage(799, "m-skew", "fixture simple ", true),
        persistedTurnItem(799, "t-skew", "fixture simple ", true),
        providerMessage(1200, "m-skew", "fixture simple \n\nNext", true),
        persistedMessage(1200, "m-skew", "fixture simple \n\n", true),
        providerMessage(1200, "m-skew", "fixture simple \n\nNext.", false),
        persistedMessage(1200, "m-skew", "fixture simple \n\nNext.", false),
        providerTurnItem(1200, "t-skew", "fixture simple ok", false),
        persistedTurnItem(1200, "t-skew", "fixture simple ok", false),
      ]),
    ).not.toThrow();

    // The throttle anchor stays at the 800ms filter decision clock, not 799ms: 1199ms is only 399ms.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m-skew-throttle", "fixture simple ", true),
        { kind: "idle_flush", atMs: 800 },
        persistedMessage(799, "m-skew-throttle", "fixture simple ", true),
        providerMessage(1199, "m-skew-throttle", "fixture simple \n\nNext", true),
        persistedMessage(1199, "m-skew-throttle", "fixture simple \n\n", true),
      ]),
    ).toThrow(/premature or unexpected streaming artifact message\.updated/);

    // Persisting at 799ms before the 800ms idle_flush tick must still fail.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerMessage(0, "m-before-tick", "fixture simple ", true),
        persistedMessage(799, "m-before-tick", "fixture simple ", true),
        { kind: "idle_flush", atMs: 800 },
      ]),
    ).toThrow(/premature or unexpected streaming artifact message\.updated/);
  });

  it("rejects deleted child settlements and shrunk child settlement text across root interrupt, root failure, and workspace handoff", () => {
    // Item 4: deleting the child's final settlement event or shrinking "First.\n\nTail" to
    // "First.\n\n" must fail for root interrupt, root failure, and workspace handoff.
    const buildChildSettlementScenario = (
      mode:
        | "interrupted"
        | "interrupted_with_subagent_turn_item"
        | "failed"
        | "failed_with_subagent"
        | "workspace_handoff",
      settledText: string | null,
    ): ReadonlyArray<ReplayStreamingTraceEntry> => {
      const prefix: Array<ReplayStreamingTraceEntry> = [];
      if (mode === "workspace_handoff") {
        prefix.push(
          persistedThreadCreated(0, "thread:root", "/repo", 0),
          persistedRunCreated(0, { threadId: "thread:root", runId: "run:test", writeBatchId: 0 }),
        );
      } else if (mode === "interrupted_with_subagent_turn_item") {
        prefix.push(
          persistedSubagentTurnItem(0, "running", "thread:child", {
            threadId: "thread:root",
            runId: "run:test",
            writeBatchId: 0,
          }),
        );
      } else if (mode === "interrupted" || mode === "failed") {
        prefix.push(
          persistedSubagentUpdate(0, "running", "thread:child", {
            threadId: "thread:root",
            runId: "run:test",
            writeBatchId: 0,
          }),
        );
      }
      prefix.push(
        providerTurnItem(0, "child-item", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "child-item", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          writeBatchId: 1,
        }),
      );
      if (mode === "workspace_handoff") {
        prefix.push(
          persistedSubagentUpdate(5, "completed", "thread:child", {
            threadId: "thread:root",
            runId: "run:test",
            writeBatchId: 2,
          }),
          persistedThreadMetadataUpdated(8, "thread:root", "/repo-worktree", 2),
        );
      }
      const settledStatus =
        mode === "failed" || mode === "failed_with_subagent" ? "failed" : "interrupted";
      const batch: Array<ReplayStreamingTraceEntry> = [];
      if (mode === "failed_with_subagent") {
        batch.push(
          persistedSubagentUpdate(10, "failed", "thread:child", {
            threadId: "thread:root",
            runId: "run:test",
            writeBatchId: 3,
          }),
        );
      }
      if (settledText !== null) {
        batch.push(
          persistedTurnItem(
            10,
            "child-item",
            settledText,
            false,
            "assistant_message",
            settledStatus,
            { threadId: "thread:child", runId: null, writeBatchId: 3 },
          ),
        );
      }
      if (mode === "workspace_handoff") {
        batch.push(
          persistedRunAttemptUpdate(10, "completed", {
            threadId: "thread:root",
            runId: "run:test",
            writeBatchId: 3,
          }),
          persistedRunUpdate(10, "waiting", {
            threadId: "thread:root",
            runId: "run:test",
            writeBatchId: 3,
          }),
        );
      } else {
        batch.push(
          persistedRunUpdate(10, settledStatus, {
            threadId: "thread:root",
            runId: "run:test",
            writeBatchId: 3,
          }),
        );
      }
      return [...prefix, ...batch];
    };

    for (const mode of [
      "interrupted",
      "interrupted_with_subagent_turn_item",
      "failed",
      "failed_with_subagent",
      "workspace_handoff",
    ] as const) {
      const valid = buildChildSettlementScenario(mode, "First.\n\nTail");
      const validDomainEvents = valid
        .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
        .map((entry) => entry.event);
      expect(() => assertReplayParagraphStreamingTrace(valid, validDomainEvents)).not.toThrow();

      // Deleting the child's final settlement event must fail.
      const deleted = buildChildSettlementScenario(mode, null);
      const deletedDomainEvents = deleted
        .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
        .map((entry) => entry.event);
      expect(() => assertReplayParagraphStreamingTrace(deleted, deletedDomainEvents)).toThrow(
        /dropped terminal settlement for child turn-item turn_item:assistant_message:child-item/,
      );

      // Shrinking "First.\n\nTail" to "First.\n\n" must fail.
      const shrunk = buildChildSettlementScenario(mode, "First.\n\n");
      const shrunkDomainEvents = shrunk
        .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
        .map((entry) => entry.event);
      expect(() => assertReplayParagraphStreamingTrace(shrunk, shrunkDomainEvents)).toThrow(
        /premature or unconfirmed final artifact turn-item\.updated/,
      );
    }

    // Positive control: failed root with continuing child that later completes normally still passes.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "child-cont", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "child-cont", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          writeBatchId: 1,
        }),
        persistedRunUpdate(10, "failed", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 2,
        }),
        providerTurnItem(20, "child-cont", "First.\n\nTail done.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(
          20,
          "child-cont",
          "First.\n\nTail done.",
          false,
          "assistant_message",
          "completed",
          { threadId: "thread:child", runId: null, writeBatchId: 3 },
        ),
      ]),
    ).not.toThrow();
  });

  it("rejects tampered providerTurnId, nodeId, or terminal status on settlement paths", () => {
    // Item 5: settlement paths must preserve delivered identity and match the exact terminal status.
    const rootInterruptCases: ReadonlyArray<{
      readonly status: "interrupted" | "failed" | "cancelled";
      readonly providerTurnId?: string;
      readonly nodeId?: string;
    }> = [
      { status: "interrupted", providerTurnId: "pturn:tampered" },
      { status: "interrupted", nodeId: "node:tampered" },
      { status: "failed" },
      { status: "cancelled" },
    ];
    for (const testCase of rootInterruptCases) {
      const trace: ReadonlyArray<ReplayStreamingTraceEntry> = [
        providerTurnItem(0, "child-id", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "child-id", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          writeBatchId: 1,
        }),
        persistedTurnItem(
          10,
          "child-id",
          "First.\n\nTail",
          false,
          "assistant_message",
          testCase.status,
          {
            threadId: "thread:child",
            runId: null,
            ...(testCase.providerTurnId === undefined
              ? {}
              : { providerTurnId: testCase.providerTurnId }),
            ...(testCase.nodeId === undefined ? {} : { nodeId: testCase.nodeId }),
            writeBatchId: 2,
          },
        ),
        persistedRunUpdate(10, "interrupted", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 2,
        }),
      ];
      const domainEvents = trace
        .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
        .map((entry) => entry.event);
      expect(() => assertReplayParagraphStreamingTrace(trace, domainEvents)).toThrow(
        /premature or unconfirmed final artifact turn-item\.updated/,
      );
    }

    // Root message settlement with tampered nodeId must also fail.
    const tamperedRootMsgTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerMessage(0, "m-settle", "First.\n\nTail", true),
      persistedMessage(0, "m-settle", "First.\n\n", true, "run:test", { writeBatchId: 1 }),
      persistedMessage(10, "m-settle", "First.\n\n", false, "run:test", {
        nodeId: "node:tampered",
        writeBatchId: 2,
      }),
      persistedRunUpdate(10, "interrupted", { writeBatchId: 2 }),
    ];
    expect(() =>
      assertReplayParagraphStreamingTrace(
        tamperedRootMsgTrace,
        tamperedRootMsgTrace
          .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
          .map((entry) => entry.event),
      ),
    ).toThrow(/premature or unconfirmed final artifact message\.updated/);

    // Workspace-handoff settlement with tampered providerTurnId/nodeId or non-interrupted status must fail.
    for (const override of [
      { providerTurnId: "pturn:tampered", status: "interrupted" as const },
      { nodeId: "node:tampered", status: "interrupted" as const },
      { status: "failed" as const },
    ]) {
      const trace: ReadonlyArray<ReplayStreamingTraceEntry> = [
        persistedThreadCreated(0, "thread:root", "/repo", 0),
        persistedRunCreated(0, { threadId: "thread:root", runId: "run:test", writeBatchId: 0 }),
        providerTurnItem(0, "child-ho", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "child-ho", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          writeBatchId: 1,
        }),
        persistedThreadMetadataUpdated(5, "thread:root", "/repo-worktree", 2),
        persistedTurnItem(
          10,
          "child-ho",
          "First.\n\nTail",
          false,
          "assistant_message",
          override.status,
          {
            threadId: "thread:child",
            runId: null,
            ...("providerTurnId" in override && override.providerTurnId !== undefined
              ? { providerTurnId: override.providerTurnId }
              : {}),
            ...("nodeId" in override && override.nodeId !== undefined
              ? { nodeId: override.nodeId }
              : {}),
            writeBatchId: 3,
          },
        ),
        persistedRunAttemptUpdate(10, "completed", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 3,
        }),
        persistedRunUpdate(10, "waiting", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 3,
        }),
      ];
      expect(() => assertReplayParagraphStreamingTrace(trace)).toThrow(
        /premature or unconfirmed final artifact turn-item\.updated/,
      );
    }

    // Post-root subagent settlement with mismatched status or tampered identity must fail.
    for (const override of [
      { status: "interrupted" as const },
      { status: "failed" as const, providerTurnId: "pturn:tampered" },
      { status: "failed" as const, nodeId: "node:tampered" },
    ]) {
      expect(() =>
        assertReplayParagraphStreamingTrace([
          providerTurnItem(0, "c-sub", "Child.\n\nTail", true, "assistant_message", {
            threadId: "thread:child-a",
            runId: null,
          }),
          persistedTurnItem(0, "c-sub", "Child.\n\n", true, "assistant_message", "running", {
            threadId: "thread:child-a",
            runId: null,
            writeBatchId: 1,
          }),
          persistedSubagentUpdate(10, "failed", "thread:child-a", { writeBatchId: 2 }),
          persistedTurnItem(
            10,
            "c-sub",
            "Child.\n\n",
            false,
            "assistant_message",
            override.status,
            {
              threadId: "thread:child-a",
              runId: null,
              ...("providerTurnId" in override && override.providerTurnId !== undefined
                ? { providerTurnId: override.providerTurnId }
                : {}),
              ...("nodeId" in override && override.nodeId !== undefined
                ? { nodeId: override.nodeId }
                : {}),
              writeBatchId: 2,
            },
          ),
        ]),
      ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);
    }
  });

  it("enforces causal child runId ownership instead of letting a later handoff justify an earlier wrong runId", () => {
    // Item 6: run:two taking over thread:child later must not excuse outerRunId: "run:two" earlier.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 1,
        }),
        providerTurnItem(10, "c-early", "Para.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(10, "c-early", "Para.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:two",
          writeBatchId: 2,
        }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 3,
        }),
      ]),
    ).toThrow(/mismatched target identity/);

    // Same for final writes before the later handoff.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 1,
        }),
        providerTurnItem(10, "c-early-final", "Done.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(10, "c-early-final", "Done.", false, "assistant_message", "completed", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:two",
          writeBatchId: 2,
        }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 3,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Even when run:one only appeared via run.created, a future subagent handoff to run:two
    // must not excuse an earlier outerRunId: "run:two".
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedRunCreated(0, { threadId: "thread:root", runId: "run:one", writeBatchId: 1 }),
        providerTurnItem(10, "c-no-prior-sub", "Done.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(10, "c-no-prior-sub", "Done.", false, "assistant_message", "completed", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:two",
          writeBatchId: 2,
        }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 3,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Even in a truncated trace with no prior run events before the child write, a later
    // handoff to run:two after run:one must not excuse outerRunId: "run:two" at t=0.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "c-truncated", "Done.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "c-truncated", "Done.", false, "assistant_message", "completed", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:two",
          writeBatchId: 1,
        }),
        persistedRunUpdate(10, "waiting", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 2,
        }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 3,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // After handoff to run:two, stale outerRunId: "run:one" must fail, while "run:two" passes.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 1,
        }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 2,
        }),
        providerTurnItem(30, "c-after", "Done.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(30, "c-after", "Done.", false, "assistant_message", "completed", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:one",
          writeBatchId: 3,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:one",
          writeBatchId: 1,
        }),
        providerTurnItem(10, "c-1", "First done.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(10, "c-1", "First done.", false, "assistant_message", "completed", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:one",
          writeBatchId: 2,
        }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:two",
          writeBatchId: 3,
        }),
        providerTurnItem(30, "c-2", "Second done.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(30, "c-2", "Second done.", false, "assistant_message", "completed", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:two",
          writeBatchId: 4,
        }),
      ]),
    ).not.toThrow();
  });

  it.each([undefined, { requireIdleFlushBeforeOverdue: true }])(
    "rejects deleting idle_flush together with its intermediate writes (%j)",
    (options) => {
      // 기본 모드에서는 기한과 같은 시각에 받은 입력이 tick보다 먼저 처리될 수 있다.
      const finalAtMsList = options === undefined ? [801] : [800, 801];
      for (const finalAtMs of finalAtMsList) {
        expect(() =>
          assertReplayParagraphStreamingTrace(
            [
              providerMessage(0, "m-drop-idle", "fixture simple ", true),
              providerMessage(finalAtMs, "m-drop-idle", "fixture simple ok", false),
              persistedMessage(finalAtMs, "m-drop-idle", "fixture simple ok", false),
            ],
            undefined,
            options,
          ),
        ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);

        // Held tail after a paragraph-boundary delivery also requires an idle flush by 800ms.
        expect(() =>
          assertReplayParagraphStreamingTrace(
            [
              providerMessage(0, "m-drop-tail", "First.\n\nTail", true),
              persistedMessage(0, "m-drop-tail", "First.\n\n", true),
              providerMessage(finalAtMs, "m-drop-tail", "First.\n\nTail.", false),
              persistedMessage(finalAtMs, "m-drop-tail", "First.\n\nTail.", false),
            ],
            undefined,
            options,
          ),
        ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);
      }

      expect(() =>
        assertReplayParagraphStreamingTrace(
          [
            providerTurnItem(0, "t-drop-idle", "fixture simple ", true),
            providerTurnItem(900, "t-drop-idle", "fixture simple ok", false),
            persistedTurnItem(900, "t-drop-idle", "fixture simple ok", false),
          ],
          undefined,
          options,
        ),
      ).toThrow(/missed expected idle_flush streaming artifact turn-item\.updated/);

      // Also caught when no further provider event arrives on that track before run settlement at >=800ms.
      expect(() =>
        assertReplayParagraphStreamingTrace(
          [
            providerMessage(0, "m-drop-end", "fixture simple ", true),
            persistedRunUpdate(850, "waiting"),
          ],
          undefined,
          options,
        ),
      ).toThrow(/missed expected idle_flush streaming artifact message:m-drop-end/);

      // Positive controls: final at 799ms (before 800ms deadline) and settled root before 800ms still pass.
      expect(() =>
        assertReplayParagraphStreamingTrace(
          [
            providerMessage(0, "m-799", "fixture simple ", true),
            providerMessage(799, "m-799", "fixture simple ok", false),
            persistedMessage(799, "m-799", "fixture simple ok", false),
          ],
          undefined,
          options,
        ),
      ).not.toThrow();

      expect(() =>
        assertReplayParagraphStreamingTrace(
          [
            persistedSubagentUpdate(0, "running", "thread:child", {
              threadId: "thread:root",
              runId: "run:test",
              writeBatchId: 1,
            }),
            providerMessage(0, "m-root-settled", "Root.\n\nhalf", true, {
              threadId: "thread:root",
              runId: "run:test",
            }),
            persistedMessage(0, "m-root-settled", "Root.\n\n", true, "run:test", {
              threadId: "thread:root",
              writeBatchId: 2,
            }),
            providerTurnItem(0, "c-cont", "Child held", true, "assistant_message", {
              threadId: "thread:child",
              runId: null,
            }),
            persistedRunUpdate(100, "waiting", {
              threadId: "thread:root",
              runId: "run:test",
              writeBatchId: 3,
            }),
            { kind: "idle_flush", atMs: 800 },
            persistedTurnItem(800, "c-cont", "Child held", true, "assistant_message", "running", {
              threadId: "thread:child",
              runId: null,
              outerRunId: "run:test",
              writeBatchId: 4,
            }),
          ],
          undefined,
          options,
        ),
      ).not.toThrow();
    },
  );

  it("allows provider completion or streaming at the exact 800ms idle deadline and delayed-write completions without idle_flush", () => {
    const strict = { requireIdleFlushBeforeOverdue: true } as const;
    // Matches assistantStreaming.test.ts "completion at the idle deadline" — 0ms "A\n\nB"
    // delivers "A\n\n", then at exact 800ms final "A\n\nB." arrives before the 800ms idle_flush tick.
    const messageRaceTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerMessage(0, "m-deadline", "A\n\nB", true),
      persistedMessage(0, "m-deadline", "A\n\n", true),
      providerMessage(800, "m-deadline", "A\n\nB.", false),
      persistedMessage(800, "m-deadline", "A\n\nB.", false),
      { kind: "idle_flush", atMs: 800 },
    ];
    const messageRaceDomainEvents = messageRaceTrace
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() =>
      assertReplayParagraphStreamingTrace(messageRaceTrace, messageRaceDomainEvents),
    ).not.toThrow();
    expect(() =>
      assertReplayParagraphStreamingTrace(messageRaceTrace, messageRaceDomainEvents, strict),
    ).not.toThrow();

    const itemRaceTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerTurnItem(0, "t-deadline", "A\n\nB", true),
      persistedTurnItem(0, "t-deadline", "A\n\n", true),
      providerTurnItem(800, "t-deadline", "A\n\nB.", false),
      persistedTurnItem(800, "t-deadline", "A\n\nB.", false),
      { kind: "idle_flush", atMs: 800 },
    ];
    expect(() => assertReplayParagraphStreamingTrace(itemRaceTrace)).not.toThrow();
    expect(() =>
      assertReplayParagraphStreamingTrace(itemRaceTrace, undefined, strict),
    ).not.toThrow();

    // A streaming chunk arriving at exact 800ms right before the 800ms idle_flush tick also passes.
    const streamRaceTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerMessage(0, "m-stream-deadline", "A\n\nB", true),
      persistedMessage(0, "m-stream-deadline", "A\n\n", true),
      providerMessage(800, "m-stream-deadline", "A\n\nB\n\nC", true),
      persistedMessage(800, "m-stream-deadline", "A\n\nB\n\n", true),
      { kind: "idle_flush", atMs: 800 },
      providerMessage(900, "m-stream-deadline", "A\n\nB\n\nC.", false),
      persistedMessage(900, "m-stream-deadline", "A\n\nB\n\nC.", false),
    ];
    expect(() => assertReplayParagraphStreamingTrace(streamRaceTrace)).not.toThrow();
    expect(() =>
      assertReplayParagraphStreamingTrace(streamRaceTrace, undefined, strict),
    ).not.toThrow();

    // 기한과 같은 시각에 받은 최종 입력과 종료가 tick보다 먼저 처리되면 tick은 소비되지 않는다.
    const tieTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerMessage(0, "m-tie", "fixture simple ", true),
      providerMessage(800, "m-tie", "fixture simple ok", false),
      persistedMessage(800, "m-tie", "fixture simple ok", false),
      persistedRunUpdate(800, "waiting"),
    ];
    expect(() => assertReplayParagraphStreamingTrace(tieTrace)).not.toThrow();
    expect(() => assertReplayParagraphStreamingTrace(tieTrace, undefined, strict)).toThrow(
      /missed expected idle_flush streaming artifact message\.updated/,
    );

    // 기한 전에 받은 입력은 처리가 늦어져도 그 기한의 tick보다 앞에 줄 선다.
    const receivedTrace = (receivedAtMs: number): ReadonlyArray<ReplayStreamingTraceEntry> => {
      const final = providerMessage(1900, "m-received", "fixture simple ok", false);
      return [
        providerMessage(0, "m-received", "fixture simple ", true),
        final.kind === "provider" ? { ...final, receivedAtMs } : final,
        { ...persistedMessage(1900, "m-received", "fixture simple ok", false), receivedAtMs },
      ];
    };
    expect(() => assertReplayParagraphStreamingTrace(receivedTrace(700))).not.toThrow();
    expect(() =>
      assertReplayParagraphStreamingTrace(receivedTrace(700), undefined, strict),
    ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);
    expect(() => assertReplayParagraphStreamingTrace(receivedTrace(801))).toThrow(
      /missed expected idle_flush streaming artifact message\.updated/,
    );

    // 같은 실행의 처리가 기한을 넘기는 동안에는 유휴 타이머가 다시 걸리지 않는다.
    for (const resumeAtMs of [801, 1900] as const) {
      const delayedWriteTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
        providerMessage(0, `m-delayed-${resumeAtMs}`, "First.\n\nTail", true),
        persistedMessage(0, `m-delayed-${resumeAtMs}`, "First.\n\n", true),
        { kind: "ingestion", runId: "run:test", startedAtMs: 0, atMs: resumeAtMs },
        providerMessage(resumeAtMs, `m-delayed-${resumeAtMs}`, "First.\n\nTail.", false),
        persistedMessage(resumeAtMs, `m-delayed-${resumeAtMs}`, "First.\n\nTail.", false),
        persistedRunUpdate(resumeAtMs, "waiting"),
      ];
      const delayedDomainEvents = delayedWriteTrace
        .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
        .map((entry) => entry.event);
      expect(() =>
        assertReplayParagraphStreamingTrace(delayedWriteTrace, delayedDomainEvents),
      ).not.toThrow();
      expect(() =>
        assertReplayParagraphStreamingTrace(delayedWriteTrace, delayedDomainEvents, strict),
      ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);
      for (const unrelated of [
        { runId: "run:other", startedAtMs: 0, atMs: resumeAtMs },
        { runId: "run:test", startedAtMs: 0, atMs: 799 },
      ]) {
        expect(() =>
          assertReplayParagraphStreamingTrace(
            delayedWriteTrace.map((entry) =>
              entry.kind === "ingestion" ? { ...entry, ...unrelated } : entry,
            ),
            delayedDomainEvents,
          ),
        ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);
      }
    }

    // 기한에 도착한 입력의 저장이 막히면 그 기한의 tick은 저장이 끝난 시각에 처리된다.
    const blockedAtDeadlineTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerMessage(0, "m-blocked-deadline", "A\n\nB", true),
      persistedMessage(0, "m-blocked-deadline", "A\n\n", true),
      providerMessage(800, "m-blocked-deadline", "A\n\nB\n\nC", true),
      persistedMessage(800, "m-blocked-deadline", "A\n\nB\n\n", true),
      { kind: "ingestion", runId: "run:test", startedAtMs: 800, atMs: 900 },
      { kind: "idle_flush", atMs: 900 },
      providerMessage(950, "m-blocked-deadline", "A\n\nB\n\nC.", false),
      persistedMessage(950, "m-blocked-deadline", "A\n\nB\n\nC.", false),
    ];
    expect(() => assertReplayParagraphStreamingTrace(blockedAtDeadlineTrace)).not.toThrow();
    expect(() =>
      assertReplayParagraphStreamingTrace(blockedAtDeadlineTrace, undefined, strict),
    ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);

    // Under strict deterministic idle-flush checking, removing the 800ms tick or delaying it to
    // 801ms still fails.
    expect(() =>
      assertReplayParagraphStreamingTrace(
        messageRaceTrace.filter((entry) => entry.kind !== "idle_flush"),
        undefined,
        strict,
      ),
    ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace(
        [
          providerMessage(0, "m-late-tick", "A\n\nB", true),
          persistedMessage(0, "m-late-tick", "A\n\n", true),
          providerMessage(800, "m-late-tick", "A\n\nB.", false),
          persistedMessage(800, "m-late-tick", "A\n\nB.", false),
          { kind: "idle_flush", atMs: 801 },
        ],
        undefined,
        strict,
      ),
    ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);

    expect(() =>
      assertReplayParagraphStreamingTrace(
        [
          providerMessage(0, "m-801", "A\n\nB", true),
          persistedMessage(0, "m-801", "A\n\n", true),
          providerMessage(801, "m-801", "A\n\nB.", false),
          persistedMessage(801, "m-801", "A\n\nB.", false),
          { kind: "idle_flush", atMs: 801 },
        ],
        undefined,
        strict,
      ),
    ).toThrow(/missed expected idle_flush streaming artifact message\.updated/);
  });

  it("allows unlinked child threads to remain running on root interrupt while still requiring linked children to settle", () => {
    // P2 #2: a child thread created without a run-owned subagent link is not cascaded by
    // RunExecutionService.cascadeTerminalizeRunOwnedSubagents and legitimately stays running.
    const unlinkedTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      persistedThreadCreated(0, "thread:root", "/repo", 0),
      persistedRunCreated(0, { threadId: "thread:root", runId: "run:test", writeBatchId: 0 }),
      persistedThreadCreated(0, "thread:child", "/repo", 1),
      providerTurnItem(0, "child-unlinked", "First.\n\nTail", true, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      persistedTurnItem(0, "child-unlinked", "First.\n\n", true, "assistant_message", "running", {
        threadId: "thread:child",
        runId: null,
        outerRunId: "run:test",
        writeBatchId: 2,
      }),
      persistedRunUpdate(10, "interrupted", {
        threadId: "thread:root",
        runId: "run:test",
        writeBatchId: 3,
      }),
    ];
    const unlinkedDomainEvents = unlinkedTrace
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() =>
      assertReplayParagraphStreamingTrace(unlinkedTrace, unlinkedDomainEvents),
    ).not.toThrow();

    // Linking that same child thread via subagent.updated or turn-item.updated(type: "subagent")
    // makes root interrupt require child settlement.
    const linkedBySubagent: ReadonlyArray<ReplayStreamingTraceEntry> = [
      ...unlinkedTrace.slice(0, 3),
      persistedSubagentUpdate(0, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:test",
        writeBatchId: 1,
      }),
      ...unlinkedTrace.slice(3),
    ];
    expect(() => assertReplayParagraphStreamingTrace(linkedBySubagent)).toThrow(
      /dropped terminal settlement for child turn-item turn_item:assistant_message:child-unlinked/,
    );

    const linkedByTurnItem: ReadonlyArray<ReplayStreamingTraceEntry> = [
      ...unlinkedTrace.slice(0, 3),
      persistedSubagentTurnItem(0, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:test",
        writeBatchId: 1,
      }),
      ...unlinkedTrace.slice(3),
    ];
    expect(() => assertReplayParagraphStreamingTrace(linkedByTurnItem)).toThrow(
      /dropped terminal settlement for child turn-item turn_item:assistant_message:child-unlinked/,
    );
  });

  it("rejects injected child settlement by the prior run after the child was handed off to another run", () => {
    // P2 #3: run:one delivers paragraph 1 of "First.\n\nTail", hands off thread:child to run:two at
    // 100ms, drops remaining child text on 800ms idle_flush, and must NOT be allowed to inject an
    // interrupted settlement for that detached child in run:one's 850ms interrupt batch.
    const injectedAfterHandoff: ReadonlyArray<ReplayStreamingTraceEntry> = [
      persistedSubagentUpdate(0, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:one",
        writeBatchId: 1,
      }),
      providerTurnItem(0, "c-para", "First.\n\nTail", true, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      persistedTurnItem(0, "c-para", "First.\n\n", true, "assistant_message", "running", {
        threadId: "thread:child",
        runId: null,
        outerRunId: "run:one",
        writeBatchId: 2,
      }),
      providerMessage(0, "m-root", "Root partial", true, {
        threadId: "thread:root",
        runId: "run:one",
      }),
      persistedSubagentUpdate(100, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:two",
        writeBatchId: 3,
      }),
      { kind: "idle_flush", atMs: 800 },
      persistedMessage(800, "m-root", "Root partial", true, "run:one", {
        threadId: "thread:root",
        writeBatchId: 4,
      }),
      persistedTurnItem(
        850,
        "c-para",
        "First.\n\nTail",
        false,
        "assistant_message",
        "interrupted",
        {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:one",
          writeBatchId: 5,
        },
      ),
      persistedMessage(850, "m-root", "Root partial", false, "run:one", {
        threadId: "thread:root",
        writeBatchId: 5,
      }),
      persistedRunUpdate(850, "interrupted", {
        threadId: "thread:root",
        runId: "run:one",
        writeBatchId: 5,
      }),
    ];
    const injectedDomainEvents = injectedAfterHandoff
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() =>
      assertReplayParagraphStreamingTrace(injectedAfterHandoff, injectedDomainEvents),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);
    expect(() => assertReplayParagraphStreamingTrace(injectedAfterHandoff)).toThrow(
      /premature or unconfirmed final artifact turn-item\.updated/,
    );
  });

  it("rejects trace-only handoff or root-settlement control events that are missing or mutated in domainEvents", () => {
    // P3 #1: leaving the child handoff subagent.updated only in streamingTrace (missing or mutated
    // in domainEvents) must not excuse dropping the prior run's held child text on idle_flush.
    const subagentRunOne = persistedSubagentUpdate(0, "running", "thread:child", {
      threadId: "thread:root",
      runId: "run:one",
      writeBatchId: 1,
    });
    const subagentHandoffRunTwo = persistedSubagentUpdate(100, "running", "thread:child", {
      threadId: "thread:root",
      runId: "run:two",
      writeBatchId: 2,
    });
    const rootFlushed = persistedMessage(800, "m-root", "Root partial", true, "run:one", {
      threadId: "thread:root",
      writeBatchId: 3,
    });
    const handoffTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      subagentRunOne,
      providerTurnItem(0, "c-held", "Held child text", true, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      providerMessage(0, "m-root", "Root partial", true, {
        threadId: "thread:root",
        runId: "run:one",
      }),
      subagentHandoffRunTwo,
      { kind: "idle_flush", atMs: 800 },
      rootFlushed,
    ];
    const fullDomainEvents = [subagentRunOne.event, subagentHandoffRunTwo.event, rootFlushed.event];
    expect(() => assertReplayParagraphStreamingTrace(handoffTrace, fullDomainEvents)).not.toThrow();

    // Omitting the handoff event from domainEvents while keeping it in streamingTrace must fail.
    expect(() =>
      assertReplayParagraphStreamingTrace(
        handoffTrace,
        fullDomainEvents.filter((event) => event.id !== subagentHandoffRunTwo.event.id),
      ),
    ).toThrow(/causal trace evidence event subagent\.updated.*missing from domainEvents/);

    // Mutating the handoff event in domainEvents must also fail.
    const mutatedDomainEvents = fullDomainEvents.map((event) =>
      event.id === subagentHandoffRunTwo.event.id && event.type === "subagent.updated"
        ? ({
            ...event,
            runId: "run:one",
            payload: { ...event.payload, runId: "run:one" },
          } as OrchestrationV2DomainEvent)
        : event,
    );
    expect(() => assertReplayParagraphStreamingTrace(handoffTrace, mutatedDomainEvents)).toThrow(
      /causal trace evidence event subagent\.updated.*must match streamingTrace/,
    );

    // A trace-only run.updated closing a held root idle flush must also fail when missing from domainEvents.
    const rootStreamed = persistedMessage(0, "m-close", "Root.\n\n", true, "run:one", {
      threadId: "thread:root",
      writeBatchId: 1,
    });
    const rootWaiting = persistedRunUpdate(100, "waiting", {
      threadId: "thread:root",
      runId: "run:one",
      writeBatchId: 2,
    });
    const closeTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerMessage(0, "m-close", "Root.\n\nhalf", true, {
        threadId: "thread:root",
        runId: "run:one",
      }),
      rootStreamed,
      rootWaiting,
      { kind: "idle_flush", atMs: 800 },
    ];
    expect(() =>
      assertReplayParagraphStreamingTrace(closeTrace, [rootStreamed.event, rootWaiting.event]),
    ).not.toThrow();
    expect(() => assertReplayParagraphStreamingTrace(closeTrace, [rootStreamed.event])).toThrow(
      /causal trace evidence event run\.updated.*missing from domainEvents/,
    );
  });

  it("rejects tampering outer event.nodeId on settlements whose payload.nodeId is null while allowing valid production shapes", () => {
    // P3 #2: when payload.nodeId is null, setting outer event.nodeId to "node:bogus" on settlement
    // must fail for both turn-item.updated and message.updated.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 0,
        }),
        providerTurnItem(0, "c-null-node", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
          nodeId: null,
        }),
        persistedTurnItem(0, "c-null-node", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          nodeId: null,
          outerNodeId: null,
          writeBatchId: 1,
        }),
        persistedTurnItem(
          10,
          "c-null-node",
          "First.\n\nTail",
          false,
          "assistant_message",
          "interrupted",
          {
            threadId: "thread:child",
            runId: null,
            nodeId: null,
            outerNodeId: "node:bogus",
            writeBatchId: 2,
          },
        ),
        persistedRunUpdate(10, "interrupted", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 2,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Also rejects "node:bogus" when initial ProviderEventIngestor stamped outerNodeId: "node:root",
    // while accepting cascadeTerminalizeRunOwnedSubagents omitting outerNodeId (null).
    const buildIngestedNullNodeChild = (settledOuterNodeId: string | null) =>
      [
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 0,
        }),
        providerTurnItem(0, "c-ingested-null", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
          nodeId: null,
        }),
        persistedTurnItem(
          0,
          "c-ingested-null",
          "First.\n\n",
          true,
          "assistant_message",
          "running",
          {
            threadId: "thread:child",
            runId: null,
            nodeId: null,
            outerNodeId: "node:root",
            writeBatchId: 1,
          },
        ),
        persistedTurnItem(
          10,
          "c-ingested-null",
          "First.\n\nTail",
          false,
          "assistant_message",
          "interrupted",
          {
            threadId: "thread:child",
            runId: null,
            nodeId: null,
            outerNodeId: settledOuterNodeId,
            writeBatchId: 2,
          },
        ),
        persistedRunUpdate(10, "interrupted", {
          threadId: "thread:root",
          runId: "run:test",
          outerNodeId: "node:root",
          writeBatchId: 2,
        }),
      ] satisfies ReadonlyArray<ReplayStreamingTraceEntry>;
    expect(() =>
      assertReplayParagraphStreamingTrace(buildIngestedNullNodeChild(null)),
    ).not.toThrow();
    expect(() =>
      assertReplayParagraphStreamingTrace(buildIngestedNullNodeChild("node:bogus")),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Root message settlement with payload.nodeId === null accepts matching root nodeId and
    // rejects outer event.nodeId tampered to "node:bogus".
    const buildNullNodeRootMsg = (settledOuterNodeId: string | null) =>
      [
        providerMessage(0, "m-null-node", "First.\n\nTail", true, {
          threadId: "thread:root",
          runId: "run:test",
          nodeId: null,
        }),
        persistedMessage(0, "m-null-node", "First.\n\n", true, "run:test", {
          threadId: "thread:root",
          nodeId: null,
          outerNodeId: "node:root",
          writeBatchId: 1,
        }),
        persistedMessage(10, "m-null-node", "First.\n\n", false, "run:test", {
          threadId: "thread:root",
          nodeId: null,
          outerNodeId: settledOuterNodeId,
          writeBatchId: 2,
        }),
        persistedRunUpdate(10, "interrupted", {
          threadId: "thread:root",
          runId: "run:test",
          outerNodeId: "node:root",
          writeBatchId: 2,
        }),
      ] satisfies ReadonlyArray<ReplayStreamingTraceEntry>;
    expect(() =>
      assertReplayParagraphStreamingTrace(buildNullNodeRootMsg("node:root")),
    ).not.toThrow();
    expect(() => assertReplayParagraphStreamingTrace(buildNullNodeRootMsg("node:bogus"))).toThrow(
      /premature or unconfirmed final artifact message\.updated/,
    );
  });

  it("allows an earlier child final owned by run A even when run B later introduces the first subagent.updated handoff", () => {
    // P3 #3: run:A persists a valid child final before any subagent.updated exists, then run:B is
    // created later and emits the trace's first subagent.updated adopting thread:child.
    const validLaterHandoff: ReadonlyArray<ReplayStreamingTraceEntry> = [
      persistedRunCreated(0, { threadId: "thread:root", runId: "run:A", writeBatchId: 1 }),
      providerTurnItem(10, "c-a", "Done under A.", false, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      persistedTurnItem(10, "c-a", "Done under A.", false, "assistant_message", "completed", {
        threadId: "thread:child",
        runId: null,
        outerRunId: "run:A",
        writeBatchId: 2,
      }),
      persistedRunCreated(20, { threadId: "thread:root", runId: "run:B", writeBatchId: 3 }),
      persistedSubagentUpdate(20, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:B",
        writeBatchId: 3,
      }),
    ];
    const validDomainEvents = validLaterHandoff
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() =>
      assertReplayParagraphStreamingTrace(validLaterHandoff, validDomainEvents),
    ).not.toThrow();

    // Truncated prefix where run:A is the first known run before run:B's first subagent.updated.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "c-trunc-a", "Done under A.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(
          0,
          "c-trunc-a",
          "Done under A.",
          false,
          "assistant_message",
          "completed",
          {
            threadId: "thread:child",
            runId: null,
            outerRunId: "run:A",
            writeBatchId: 1,
          },
        ),
        persistedRunUpdate(10, "waiting", {
          threadId: "thread:root",
          runId: "run:A",
          writeBatchId: 2,
        }),
        persistedRunCreated(20, { threadId: "thread:root", runId: "run:B", writeBatchId: 3 }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:B",
          writeBatchId: 3,
        }),
      ]),
    ).not.toThrow();
  });

  it("resets the 400ms streaming throttle across runs when a child item is handed off from run A to run B", () => {
    // P3 #4: run:A delivers paragraph 1 at 0ms, run:B takes over thread:child at 50ms with its own
    // independent streaming filter, and delivers paragraph 2 of the same item at 120ms.
    const crossRunParagraphTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      persistedSubagentUpdate(0, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:A",
        writeBatchId: 1,
      }),
      providerTurnItem(0, "c-shared", "Para 1.\n\nTail 1", true, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      persistedTurnItem(0, "c-shared", "Para 1.\n\n", true, "assistant_message", "running", {
        threadId: "thread:child",
        runId: null,
        outerRunId: "run:A",
        writeBatchId: 2,
      }),
      persistedSubagentUpdate(50, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:B",
        writeBatchId: 3,
      }),
      providerTurnItem(120, "c-shared", "Para 1.\n\nPara 2.\n\nTail 2", true, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      persistedTurnItem(
        120,
        "c-shared",
        "Para 1.\n\nPara 2.\n\n",
        true,
        "assistant_message",
        "running",
        {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:B",
          writeBatchId: 4,
        },
      ),
      providerTurnItem(
        520,
        "c-shared",
        "Para 1.\n\nPara 2.\n\nPara 3.\n\nTail 3",
        true,
        "assistant_message",
        { threadId: "thread:child", runId: null },
      ),
      persistedTurnItem(
        520,
        "c-shared",
        "Para 1.\n\nPara 2.\n\nPara 3.\n\n",
        true,
        "assistant_message",
        "running",
        {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:B",
          writeBatchId: 5,
        },
      ),
      providerTurnItem(
        600,
        "c-shared",
        "Para 1.\n\nPara 2.\n\nPara 3.\n\nTail 3.",
        false,
        "assistant_message",
        { threadId: "thread:child", runId: null },
      ),
      persistedTurnItem(
        600,
        "c-shared",
        "Para 1.\n\nPara 2.\n\nPara 3.\n\nTail 3.",
        false,
        "assistant_message",
        "completed",
        {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:B",
          writeBatchId: 6,
        },
      ),
    ];
    const crossRunDomainEvents = crossRunParagraphTrace
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() =>
      assertReplayParagraphStreamingTrace(crossRunParagraphTrace, crossRunDomainEvents),
    ).not.toThrow();

    // run:B's own 400ms throttle still applies after its 120ms delivery (300ms is only 180ms).
    expect(() =>
      assertReplayParagraphStreamingTrace([
        ...crossRunParagraphTrace.slice(0, 6),
        providerTurnItem(
          300,
          "c-shared",
          "Para 1.\n\nPara 2.\n\nPara 3.\n\nTail 3",
          true,
          "assistant_message",
          { threadId: "thread:child", runId: null },
        ),
        persistedTurnItem(
          300,
          "c-shared",
          "Para 1.\n\nPara 2.\n\nPara 3.\n\n",
          true,
          "assistant_message",
          "running",
          {
            threadId: "thread:child",
            runId: null,
            outerRunId: "run:B",
            writeBatchId: 5,
          },
        ),
      ]),
    ).toThrow(/premature or unexpected streaming artifact turn-item\.updated/);
  });

  it("rejects injected child settlement by prior run A after handoff even when child payload.runId is non-null", () => {
    // Re-review P2 #2: changing the child turn-item's payload.runId from null to "run:one" must
    // still be detached on handoff to "run:two" and rejected if injected in run:one's interrupt batch.
    const injectedNonNullRunId: ReadonlyArray<ReplayStreamingTraceEntry> = [
      persistedSubagentUpdate(0, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:one",
        writeBatchId: 1,
      }),
      providerTurnItem(0, "c-nonnull", "First.\n\nTail", true, "assistant_message", {
        threadId: "thread:child",
        runId: "run:one",
      }),
      persistedTurnItem(0, "c-nonnull", "First.\n\n", true, "assistant_message", "running", {
        threadId: "thread:child",
        runId: "run:one",
        outerRunId: "run:one",
        writeBatchId: 2,
      }),
      providerMessage(0, "m-root", "Root partial", true, {
        threadId: "thread:root",
        runId: "run:one",
      }),
      persistedSubagentUpdate(100, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:two",
        writeBatchId: 3,
      }),
      { kind: "idle_flush", atMs: 800 },
      persistedMessage(800, "m-root", "Root partial", true, "run:one", {
        threadId: "thread:root",
        writeBatchId: 4,
      }),
      persistedTurnItem(
        850,
        "c-nonnull",
        "First.\n\nTail",
        false,
        "assistant_message",
        "interrupted",
        {
          threadId: "thread:child",
          runId: "run:one",
          outerRunId: "run:one",
          writeBatchId: 5,
        },
      ),
      persistedMessage(850, "m-root", "Root partial", false, "run:one", {
        threadId: "thread:root",
        writeBatchId: 5,
      }),
      persistedRunUpdate(850, "interrupted", {
        threadId: "thread:root",
        runId: "run:one",
        writeBatchId: 5,
      }),
    ];
    const domainEvents = injectedNonNullRunId
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() => assertReplayParagraphStreamingTrace(injectedNonNullRunId, domainEvents)).toThrow(
      /premature or unconfirmed final artifact turn-item\.updated/,
    );
    expect(() => assertReplayParagraphStreamingTrace(injectedNonNullRunId)).toThrow(
      /premature or unconfirmed final artifact turn-item\.updated/,
    );
  });

  it("requires child settlement on root interrupt for root-owned app_owned subagents", () => {
    // Re-review P2 #3: RunExecutionService.ts:1465-1473 links childThreadId for any subagent
    // with payload.runId === run.id (including origin: "app_owned"), so omitting its child
    // settlement on root interrupt must fail.
    const buildAppOwnedTrace = (includeSettlement: boolean, settledText = "First.\n\nTail") => {
      const entries: Array<ReplayStreamingTraceEntry> = [
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:test",
          origin: "app_owned",
          writeBatchId: 1,
        }),
        providerTurnItem(0, "c-app", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "c-app", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:test",
          writeBatchId: 2,
        }),
      ];
      if (includeSettlement) {
        entries.push(
          persistedTurnItem(10, "c-app", settledText, false, "assistant_message", "interrupted", {
            threadId: "thread:child",
            runId: null,
            outerRunId: "run:test",
            writeBatchId: 3,
          }),
        );
      }
      entries.push(
        persistedRunUpdate(10, "interrupted", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 3,
        }),
      );
      return entries;
    };

    const valid = buildAppOwnedTrace(true);
    const validDomainEvents = valid
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() => assertReplayParagraphStreamingTrace(valid, validDomainEvents)).not.toThrow();

    const dropped = buildAppOwnedTrace(false);
    const droppedDomainEvents = dropped
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() => assertReplayParagraphStreamingTrace(dropped, droppedDomainEvents)).toThrow(
      /dropped terminal settlement for child turn-item turn_item:assistant_message:c-app/,
    );

    const shrunk = buildAppOwnedTrace(true, "First.\n\n");
    const shrunkDomainEvents = shrunk
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() => assertReplayParagraphStreamingTrace(shrunk, shrunkDomainEvents)).toThrow(
      /premature or unconfirmed final artifact turn-item\.updated/,
    );

    // Runless app_owned subagent does not link under RunExecutionService.ts:1467-1469.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        persistedSubagentUpdate(0, "running", "thread:child-runless", {
          threadId: "thread:child-parent",
          runId: null,
          outerRunId: "run:test",
          origin: "app_owned",
          writeBatchId: 1,
        }),
        providerTurnItem(0, "c-app-runless", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child-runless",
          runId: null,
        }),
        persistedTurnItem(0, "c-app-runless", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child-runless",
          runId: null,
          outerRunId: "run:test",
          writeBatchId: 2,
        }),
        persistedRunUpdate(10, "interrupted", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 3,
        }),
      ]),
    ).not.toThrow();
  });

  it("allows dropping held child text when run A linked the child via subagent turn-item before run B handed it off", () => {
    // Re-review P2 #4: run:A links thread:child only via turn-item.updated(type: "subagent"),
    // child holds non-boundary partial text, then the first subagent.updated is run:B's handoff,
    // and at 800ms only run:A's root message flushes.
    const trace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      persistedSubagentTurnItem(0, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:A",
        writeBatchId: 1,
      }),
      providerTurnItem(
        0,
        "c-held-ti",
        "child partial without boundary",
        true,
        "assistant_message",
        {
          threadId: "thread:child",
          runId: null,
        },
      ),
      providerMessage(0, "m-root-a", "Root partial", true, {
        threadId: "thread:root",
        runId: "run:A",
      }),
      persistedSubagentUpdate(100, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:B",
        writeBatchId: 2,
      }),
      { kind: "idle_flush", atMs: 800 },
      persistedMessage(800, "m-root-a", "Root partial", true, "run:A", {
        threadId: "thread:root",
        writeBatchId: 3,
      }),
    ];
    const domainEvents = trace
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() => assertReplayParagraphStreamingTrace(trace, domainEvents)).not.toThrow();

    // Also passes when the child provider snapshot arrived right before run:A's subagent turn-item.
    const providerFirstTrace: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerTurnItem(0, "c-held-ti-2", "child partial", true, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      persistedSubagentTurnItem(0, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:A",
        writeBatchId: 1,
      }),
      providerMessage(0, "m-root-a2", "Root partial", true, {
        threadId: "thread:root",
        runId: "run:A",
      }),
      persistedSubagentUpdate(100, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:B",
        writeBatchId: 2,
      }),
      { kind: "idle_flush", atMs: 800 },
      persistedMessage(800, "m-root-a2", "Root partial", true, "run:A", {
        threadId: "thread:root",
        writeBatchId: 3,
      }),
    ];
    expect(() => assertReplayParagraphStreamingTrace(providerFirstTrace)).not.toThrow();
  });

  it("rejects removing child linkage events from streamingTrace while keeping them in domainEvents", () => {
    // Re-review P3 #1: dropping subagent.updated (provider_native or app_owned) or
    // turn-item.updated(type: "subagent") from streamingTrace only while omitting the child's
    // final settlement from both must fail verification.
    const linkFactories: ReadonlyArray<() => PersistedTraceEntry> = [
      () =>
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 0,
        }),
      () =>
        persistedSubagentUpdate(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:test",
          origin: "app_owned",
          writeBatchId: 0,
        }),
      () =>
        persistedSubagentTurnItem(0, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:test",
          writeBatchId: 0,
        }),
    ];
    for (const makeLink of linkFactories) {
      const linkEntry = makeLink();
      const childStream = persistedTurnItem(
        0,
        "c-hidden-link",
        "First.\n\n",
        true,
        "assistant_message",
        "running",
        { threadId: "thread:child", runId: null, outerRunId: "run:test", writeBatchId: 1 },
      );
      const rootInterrupted = persistedRunUpdate(10, "interrupted", {
        threadId: "thread:root",
        runId: "run:test",
        writeBatchId: 2,
      });
      const traceWithoutLink: ReadonlyArray<ReplayStreamingTraceEntry> = [
        providerTurnItem(0, "c-hidden-link", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        childStream,
        rootInterrupted,
      ];
      const domainEventsWithLink: ReadonlyArray<OrchestrationV2DomainEvent> = [
        linkEntry.event,
        childStream.event,
        rootInterrupted.event,
      ];
      expect(() =>
        assertReplayParagraphStreamingTrace(traceWithoutLink, domainEventsWithLink),
      ).toThrow(/child linkage event .* in domainEvents is missing from streamingTrace/);
    }
  });

  it("rejects swapping a new child's outer runId to an earlier interrupted run after run B links it via subagent turn-item", () => {
    // Re-review P3 #2: run:A interrupts, run:B is created and links thread:child-b via
    // turn-item.updated(type: "subagent"). Swapping outerRunId to "run:A" must fail for both
    // intermediate streaming and final writes.
    const prefix: ReadonlyArray<ReplayStreamingTraceEntry> = [
      persistedRunCreated(0, { threadId: "thread:root", runId: "run:A", writeBatchId: 1 }),
      persistedRunUpdate(10, "interrupted", {
        threadId: "thread:root",
        runId: "run:A",
        writeBatchId: 2,
      }),
      persistedRunCreated(20, { threadId: "thread:root", runId: "run:B", writeBatchId: 3 }),
      persistedSubagentTurnItem(20, "running", "thread:child-b", {
        threadId: "thread:root",
        runId: "run:B",
        writeBatchId: 3,
      }),
    ];

    // Intermediate streaming write with swapped outerRunId: "run:A" must fail.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        ...prefix,
        providerTurnItem(30, "cb-stream", "Para.\n\nTail", true, "assistant_message", {
          threadId: "thread:child-b",
          runId: null,
        }),
        persistedTurnItem(30, "cb-stream", "Para.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child-b",
          runId: null,
          outerRunId: "run:A",
          writeBatchId: 4,
        }),
      ]),
    ).toThrow(/mismatched target identity/);

    // Final write with swapped outerRunId: "run:A" must also fail.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        ...prefix,
        providerTurnItem(30, "cb-final", "Done.", false, "assistant_message", {
          threadId: "thread:child-b",
          runId: null,
        }),
        persistedTurnItem(30, "cb-final", "Done.", false, "assistant_message", "completed", {
          threadId: "thread:child-b",
          runId: null,
          outerRunId: "run:A",
          writeBatchId: 4,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);

    // Positive control: outerRunId: "run:B" passes for both streaming and final writes.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        ...prefix,
        providerTurnItem(30, "cb-ok", "Para.\n\nTail", true, "assistant_message", {
          threadId: "thread:child-b",
          runId: null,
        }),
        persistedTurnItem(30, "cb-ok", "Para.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child-b",
          runId: null,
          outerRunId: "run:B",
          writeBatchId: 4,
        }),
        providerTurnItem(40, "cb-ok", "Para.\n\nTail.", false, "assistant_message", {
          threadId: "thread:child-b",
          runId: null,
        }),
        persistedTurnItem(40, "cb-ok", "Para.\n\nTail.", false, "assistant_message", "completed", {
          threadId: "thread:child-b",
          runId: null,
          outerRunId: "run:B",
          writeBatchId: 5,
        }),
      ]),
    ).not.toThrow();
  });

  it("allows an earlier run A child write in a truncated trace even when only later run B creation and handoff appear", () => {
    // Re-review P3 #3: when the prefix run.created(run:A) is omitted, adding later run.created(run:B)
    // and subagent.updated(run:B) must not reject run:A's valid earlier child persistence.
    const truncatedFinal: ReadonlyArray<ReplayStreamingTraceEntry> = [
      providerTurnItem(0, "c-trunc-only-b", "Done under A.", false, "assistant_message", {
        threadId: "thread:child",
        runId: null,
      }),
      persistedTurnItem(
        0,
        "c-trunc-only-b",
        "Done under A.",
        false,
        "assistant_message",
        "completed",
        {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:A",
          writeBatchId: 1,
        },
      ),
      persistedRunCreated(20, { threadId: "thread:root", runId: "run:B", writeBatchId: 2 }),
      persistedSubagentUpdate(20, "running", "thread:child", {
        threadId: "thread:root",
        runId: "run:B",
        writeBatchId: 2,
      }),
    ];
    const domainEvents = truncatedFinal
      .filter((entry): entry is PersistedTraceEntry => entry.kind === "persisted")
      .map((entry) => entry.event);
    expect(() => assertReplayParagraphStreamingTrace(truncatedFinal, domainEvents)).not.toThrow();

    // Streaming child write under run:A followed by run:B creation + handoff also passes.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "c-trunc-stream", "First.\n\nTail", true, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "c-trunc-stream", "First.\n\n", true, "assistant_message", "running", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:A",
          writeBatchId: 1,
        }),
        persistedRunCreated(20, { threadId: "thread:root", runId: "run:B", writeBatchId: 2 }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:B",
          writeBatchId: 2,
        }),
        { kind: "idle_flush", atMs: 800 },
      ]),
    ).not.toThrow();

    // Still rejects claiming outerRunId: "run:B" BEFORE run.created(run:B) exists.
    expect(() =>
      assertReplayParagraphStreamingTrace([
        providerTurnItem(0, "c-before-b", "Done.", false, "assistant_message", {
          threadId: "thread:child",
          runId: null,
        }),
        persistedTurnItem(0, "c-before-b", "Done.", false, "assistant_message", "completed", {
          threadId: "thread:child",
          runId: null,
          outerRunId: "run:B",
          writeBatchId: 1,
        }),
        persistedRunCreated(20, { threadId: "thread:root", runId: "run:B", writeBatchId: 2 }),
        persistedSubagentUpdate(20, "running", "thread:child", {
          threadId: "thread:root",
          runId: "run:B",
          writeBatchId: 2,
        }),
      ]),
    ).toThrow(/premature or unconfirmed final artifact turn-item\.updated/);
  });

  it.each([undefined, { requireIdleFlushBeforeOverdue: true }])(
    "checks run A's held child text up to run A's last write when run B takes the item over (%j)",
    (options) => {
      const takeoverTrace = (
        runAIdleFlush: ReadonlyArray<ReplayStreamingTraceEntry>,
      ): ReadonlyArray<ReplayStreamingTraceEntry> => [
        childItemOnRun(0, "c-takeover", "Held by A", true, "run:A"),
        ...runAIdleFlush,
        persistedRunUpdate(1900, "waiting", { threadId: "thread:root", runId: "run:A" }),
        childItemOnRun(2000, "c-takeover", "Done by B.", false, "run:B"),
        persistedTurnItem(
          2000,
          "c-takeover",
          "Done by B.",
          false,
          "assistant_message",
          "completed",
          {
            threadId: "thread:child",
            runId: "run:B",
          },
        ),
      ];
      expect(() =>
        assertReplayParagraphStreamingTrace(
          takeoverTrace([
            { kind: "idle_flush", atMs: 800, runId: "run:A" },
            persistedTurnItem(
              800,
              "c-takeover",
              "Held by A",
              true,
              "assistant_message",
              "running",
              {
                threadId: "thread:child",
                runId: "run:A",
              },
            ),
          ]),
          undefined,
          options,
        ),
      ).not.toThrow();
      expect(() =>
        assertReplayParagraphStreamingTrace(takeoverTrace([]), undefined, options),
      ).toThrow(
        /missed expected idle_flush streaming artifact turn-item\.updated\(assistant_message:c-takeover\): "Held by A"/,
      );
    },
  );

  it("leaves run A's exact-deadline idle tick with run A when run B takes the item over", () => {
    const strict = { requireIdleFlushBeforeOverdue: true };
    const runBFinal = (atMs: number) => ({
      provider: childItemOnRun(atMs, "c-deadline", "Done by B.", false, "run:B"),
      persisted: persistedTurnItem(
        atMs,
        "c-deadline",
        "Done by B.",
        false,
        "assistant_message",
        "completed",
        { threadId: "thread:child", runId: "run:B" },
      ),
    });
    const atDeadline = runBFinal(800);
    // A의 800ms 입력이 같은 시각 tick보다 먼저 처리되었고, 그 tick은 B가 항목을 넘겨받은 뒤에 왔다.
    const tickAfterTakeover: ReadonlyArray<ReplayStreamingTraceEntry> = [
      childItemOnRun(0, "c-deadline", "Held", true, "run:A"),
      childItemOnRun(800, "c-deadline", "Held longer", true, "run:A"),
      atDeadline.provider,
      { kind: "idle_flush", atMs: 800, runId: "run:A" },
      atDeadline.persisted,
    ];
    for (const options of [undefined, strict]) {
      expect(() =>
        assertReplayParagraphStreamingTrace(tickAfterTakeover, undefined, options),
      ).not.toThrow();
    }

    // A가 그 tick 없이 기한을 넘겨 움직였으면 B가 넘겨받는 시점에 거부한다.
    const afterDeadline = runBFinal(1000);
    expect(() =>
      assertReplayParagraphStreamingTrace(
        [
          childItemOnRun(0, "c-deadline", "Held", true, "run:A"),
          childItemOnRun(800, "c-deadline", "Held longer", true, "run:A"),
          persistedRunUpdate(900, "waiting", { threadId: "thread:root", runId: "run:A" }),
          afterDeadline.provider,
          afterDeadline.persisted,
        ],
        undefined,
        strict,
      ),
    ).toThrow(
      /missed expected idle_flush streaming artifact turn-item\.updated\(assistant_message:c-deadline\): "Held"/,
    );
  });

  it.each([undefined, { requireIdleFlushBeforeOverdue: true }])(
    "closes only the exiting run's idle flush when its consumer exits (%j)",
    (options) => {
      const held = childItemOnRun(0, "c-exit", "Held at exit", true, "run:A");
      const consumerClosed = (runId: string, atMs: number): ReplayStreamingTraceEntry => ({
        kind: "consumer_closed",
        runId,
        atMs,
      });
      const missedIdleFlush =
        /missed expected idle_flush streaming artifact turn_item:assistant_message:c-exit: "Held at exit"/;
      expect(() =>
        assertReplayParagraphStreamingTrace(
          [held, consumerClosed("run:A", 100), persistedCheckpointCaptured(1900, "run:A")],
          undefined,
          options,
        ),
      ).not.toThrow();
      // 소비가 기한을 넘겨 열려 있었으면 그동안 tick이 왔어야 했다.
      expect(() =>
        assertReplayParagraphStreamingTrace(
          [held, consumerClosed("run:A", 900)],
          undefined,
          options,
        ),
      ).toThrow(missedIdleFlush);
      expect(() =>
        assertReplayParagraphStreamingTrace(
          [held, consumerClosed("run:B", 100), persistedCheckpointCaptured(1900, "run:A")],
          undefined,
          options,
        ),
      ).toThrow(missedIdleFlush);
    },
  );
});

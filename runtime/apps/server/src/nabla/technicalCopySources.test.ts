import {
  EventId,
  GitCommandError,
  NodeId,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderSessionId,
  RunId,
  ThreadId,
  TurnItemId,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { redactProviderFailureText } from "@nabla-engine/provider-core/server/failure";
import { MCP_APP_OUTPUT_KEY } from "@nabla-engine/shared/mcpApp";
import { describe, expect, it } from "@effect/vitest";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Logger from "effect/Logger";

import { AgentDeviceStartError, DeviceHostError } from "../device/DeviceHost.ts";
import { SshConnectError } from "../device/SshDeviceHost.ts";
import { ProcessSignalFailed } from "../diagnostics/ProcessDiagnostics.ts";
import { codexDynamicToolOutput } from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import { threadShellFromProjection } from "../orchestration-v2/ProjectionStore.ts";
import {
  projectDomainEventForWire,
  projectDomainEventsForWire,
  projectStoredEventForWire,
  projectThreadProjectionForWire,
  projectTurnItemForDetail,
  projectTurnItemForWire,
  sanitizeWireThreadErrorSummary,
} from "../orchestration-v2/WireProjection.ts";
import { ScratchUnavailableError } from "../project/ManagedProjectFolders.ts";
import { NativeTelemetryExited } from "../resourceTelemetry/NativeTelemetryClient.ts";
import {
  createDiagnosticStreamTracker,
  createUtf8C1Normalizer,
  redactDiagnosticError,
  redactDiagnosticText,
  redactDiagnosticValue,
} from "./diagnosticLog.ts";

const now = DateTime.makeUnsafe("2026-12-05T00:00:00.000Z");

describe("runtime technical-copy source regression suite (R02/R08/R10/R11)", () => {
  it("sanitizes persisted technical errors, HTTP 413 copy, and failed dynamic tool arrays/objects on wire and detail", () => {
    const errorItem: OrchestrationV2TurnItem = {
      id: TurnItemId.make("err-wire-1"),
      type: "error",
      threadId: ThreadId.make("thread-1"),
      runId: null,
      nodeId: null,
      providerThreadId: null,
      providerTurnId: null,
      nativeItemRef: null,
      parentItemId: null,
      ordinal: 1,
      status: "failed",
      title: "Provider failed",
      failure: {
        class: "transport_error",
        message: "Connection failed: ECONNREFUSED 127.0.0.1:443 (HTTP 502)",
        code: "responseStreamDisconnected",
        retryable: true,
        resetAt: null,
      },
      startedAt: now,
      completedAt: now,
      updatedAt: now,
    };

    const wired = projectTurnItemForWire(errorItem);
    expect(wired.type).toBe("error");
    if (wired.type === "error") {
      expect(wired.failure.message).toBe("Connection lost. Try again.");
      expect(wired.failure.code).toBe("responseStreamDisconnected");
      expect(wired.failure.class).toBe("transport_error");
      expect(wired.failure.retryable).toBe(true);
    }

    const detail = projectTurnItemForDetail(errorItem);
    expect(detail.type).toBe("error");
    if (detail.type === "error") {
      expect(detail.failure.message).toBe("Connection lost. Try again.");
    }

    for (const rawPathError of [
      "Could not open '/workspace/project'",
      "Could not read 'C:\\workspace\\repo'",
      "Could not access //workspace/file",
      "Cookie: nabla_session=persisted-cookie-secret",
      "Authorization: Basic syntheticBasicAuthValue123=",
      "TypeError: cannot read properties\n  at parse (native)",
      "Error: boom\n    at index.js:10:5",
      "Error: boom\n    at file:///app/server.mjs:42:9",
      "Error: boom\n    at node:internal/process/task_queues:95:5",
      "Error: boom\n    at async index.js:10:5",
      "Error: boom\n    at async file:///app/server.mjs:42:9",
      "Upstream provider failed\nDetail line 2",
      "vendor_internal_fault: opaque diagnostic text",
      "Check https://example.invalid/private/marker and try again.",
      "\nClaude is busy. Try again.\n",
    ]) {
      const pathErrItem: OrchestrationV2TurnItem = {
        ...errorItem,
        id: TurnItemId.make("err-wire-quoted-path"),
        failure: {
          class: "provider_error",
          message: rawPathError,
          code: "other",
          retryable: null,
          resetAt: null,
        },
      };
      for (const projected of [
        projectTurnItemForWire(pathErrItem),
        projectTurnItemForDetail(pathErrItem),
      ]) {
        expect(projected.type).toBe("error");
        if (projected.type === "error") {
          expect(projected.failure.message).toBe("Something went wrong. Try again.");
        }
      }
    }

    const legacy529Error: OrchestrationV2TurnItem = {
      ...errorItem,
      id: TurnItemId.make("err-wire-claude-529"),
      failure: {
        class: "provider_error",
        message: "Claude API is overloaded (529). Try again shortly.",
        code: "api_error_529",
        retryable: true,
        resetAt: null,
      },
    };
    for (const projected of [
      projectTurnItemForWire(legacy529Error),
      projectTurnItemForDetail(legacy529Error),
    ]) {
      expect(projected.type).toBe("error");
      if (projected.type === "error") {
        expect(projected.failure.message).toBe("Model is busy. Try again.");
        expect(projected.failure.code).toBe("api_error_529");
      }
    }

    const approvedClaude529: OrchestrationV2TurnItem = {
      ...legacy529Error,
      id: TurnItemId.make("err-wire-claude-busy"),
      failure: {
        ...legacy529Error.failure,
        message: "Claude is busy. Try again.",
      },
    };
    const projectedApproved = projectTurnItemForWire(approvedClaude529);
    expect(projectedApproved.type).toBe("error");
    if (projectedApproved.type === "error") {
      expect(projectedApproved.failure.message).toBe("Claude is busy. Try again.");
    }

    // Stored provider failure and providerSession.lastError must sanitize identically on shell & wire.
    const storedRunId = RunId.make("run-stored-529");
    const storedNodeId = NodeId.make("node-stored-529");
    const storedSession = {
      id: ProviderSessionId.make("ps-stored-529"),
      threadId: ThreadId.make("thread-1"),
      driver: ProviderDriverKind.make("claudeAgent"),
      providerInstanceId: ProviderInstanceId.make("claude"),
      status: "error" as const,
      lastError: "Claude is busy (529). Try again.",
      attachedAt: now,
      updatedAt: now,
    };
    const storedItem: OrchestrationV2TurnItem = {
      ...legacy529Error,
      runId: storedRunId,
      nodeId: storedNodeId,
      failure: {
        ...legacy529Error.failure,
        message: "Claude is busy (529). Try again.",
      },
    };
    const storedProjection = {
      thread: {
        createdBy: "user",
        creationSource: "web",
        id: ThreadId.make("thread-1"),
        projectId: ProjectId.make("proj-1"),
        title: "Stored 529",
        providerInstanceId: ProviderInstanceId.make("claude"),
        modelSelection: null,
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
        lineage: {
          parentThreadId: null,
          relationshipToParent: null,
          rootThreadId: ThreadId.make("thread-1"),
        },
        forkedFrom: null,
        activeProviderThreadId: null,
        createdAt: now,
        updatedAt: now,
        archivedAt: null,
        settledOverride: null,
        settledAt: null,
        deletedAt: null,
      },
      runs: [
        {
          id: storedRunId,
          threadId: ThreadId.make("thread-1"),
          ordinal: 1,
          providerInstanceId: ProviderInstanceId.make("claude"),
          modelSelection: null,
          providerThreadId: null,
          userMessageId: null,
          rootNodeId: storedNodeId,
          activeAttemptId: null,
          status: "failed",
          requestedAt: now,
          startedAt: now,
          completedAt: now,
          checkpointId: null,
          contextHandoffId: null,
        },
      ],
      attempts: [],
      runtimeRequests: [],
      messages: [],
      providerSessions: [storedSession],
      providerThreads: [],
      turnItems: [storedItem],
      visibleTurnItems: [],
      plans: [],
      checkpoints: [],
      contextHandoffs: [],
      subagents: [],
      updatedAt: now,
    } as unknown as OrchestrationV2ThreadProjection;

    const shell = threadShellFromProjection(storedProjection);
    expect(shell.lastError).toBe("Model is busy. Try again.");
    expect(shell.lastErrorCode).toBe("api_error_529");
    expect(shell.lastErrorClass).toBe("provider_error");
    const wiredProjection = projectThreadProjectionForWire(storedProjection);
    expect(wiredProjection.providerSessions[0]?.lastError).toBe("Model is busy. Try again.");
    const sessionEvent = projectDomainEventForWire({
      id: EventId.make("evt-ps-529"),
      type: "provider-session.updated",
      threadId: ThreadId.make("thread-1"),
      occurredAt: now,
      payload: storedSession,
    } as unknown as OrchestrationV2DomainEvent);
    expect(
      sessionEvent.type === "provider-session.updated" ? sessionEvent.payload.lastError : null,
    ).toBe("Model is busy. Try again.");

    // Real-time 429 session event and snapshot must agree on usage-limit copy so recovery metadata survives.
    const live429Event = projectDomainEventForWire({
      id: EventId.make("evt-ps-429"),
      type: "provider-session.updated",
      threadId: ThreadId.make("thread-1"),
      occurredAt: now,
      payload: { ...storedSession, lastError: "HTTP 429 Too Many Requests" },
    } as unknown as OrchestrationV2DomainEvent);
    expect(
      live429Event.type === "provider-session.updated" ? live429Event.payload.lastError : null,
    ).toBe("Usage limit reached. Try again later.");

    // Distinct raw errors that sanitize to the same fallback must NOT falsely keep the earlier failure's class/resetAt.
    const unlinkedSummary = sanitizeWireThreadErrorSummary(
      {
        class: "usage_limit",
        code: "usageLimitExceeded",
        message: "vendor opaque error A",
        retryable: true,
        resetAt: "2099-01-01T00:00:00.000Z",
      },
      "vendor opaque error B",
    );
    expect(unlinkedSummary.lastError).toBe("Something went wrong. Try again.");
    expect(unlinkedSummary.lastErrorClass).toBeNull();
    expect(unlinkedSummary.usageLimitResetAt).toBeNull();

    // Stored 503 with earlier HTTP 413 text must resolve to 503 ("Model is busy. Try again.") and preserve retryable: true.
    const stored503With413Text: OrchestrationV2TurnItem = {
      ...errorItem,
      id: TurnItemId.make("err-wire-503-after-413"),
      failure: {
        class: "provider_error",
        code: "api_error_503",
        message: "HTTP 413; last status: 503",
        retryable: true,
        resetAt: null,
      },
    };
    const projected503 = projectTurnItemForWire(stored503With413Text);
    expect(projected503.type).toBe("error");
    if (projected503.type === "error") {
      expect(projected503.failure.message).toBe("Model is busy. Try again.");
      expect(projected503.failure.retryable).toBe(true);
    }

    // Stored api_error_413 whose effective status is 502 must NOT fall through to stale 413 copy.
    const stored502With413Code: OrchestrationV2TurnItem = {
      ...errorItem,
      id: TurnItemId.make("err-wire-502-after-413"),
      failure: {
        class: "provider_error",
        code: "api_error_413",
        message: "HTTP 413; last status: 502",
        retryable: true,
        resetAt: null,
      },
    };
    for (const projected of [
      projectTurnItemForWire(stored502With413Code),
      projectTurnItemForDetail(stored502With413Code),
    ]) {
      expect(projected.type).toBe("error");
      if (projected.type === "error") {
        expect(projected.failure.message).toBe("Something went wrong. Try again.");
        expect(projected.failure.retryable).toBe(true);
      }
    }

    // Snapshot and live provider-session.updated must agree when linked to a structured failure whose raw message differs.
    const linked503Failure = {
      class: "provider_error" as const,
      code: "api_error_503",
      message: "HTTP 413",
      retryable: true,
      resetAt: null,
    };
    const linkedThreadId = ThreadId.make("thread-linked-503");
    const linkedTurnItemEvent = projectDomainEventForWire({
      id: EventId.make("evt-turn-linked-503"),
      type: "turn-item.updated",
      threadId: linkedThreadId,
      runId: storedRunId,
      occurredAt: now,
      payload: {
        ...errorItem,
        id: TurnItemId.make("err-linked-503"),
        threadId: linkedThreadId,
        runId: storedRunId,
        nodeId: storedNodeId,
        failure: linked503Failure,
      },
    } as unknown as OrchestrationV2DomainEvent);
    expect(
      linkedTurnItemEvent.type === "turn-item.updated" &&
        linkedTurnItemEvent.payload.type === "error"
        ? linkedTurnItemEvent.payload.failure.message
        : null,
    ).toBe("Model is busy. Try again.");
    const linkedSessionEvent = projectDomainEventForWire({
      id: EventId.make("evt-ps-linked-503"),
      type: "provider-session.updated",
      threadId: linkedThreadId,
      runId: storedRunId,
      occurredAt: now,
      payload: { ...storedSession, lastError: "HTTP 413" },
    } as unknown as OrchestrationV2DomainEvent);
    expect(
      linkedSessionEvent.type === "provider-session.updated"
        ? linkedSessionEvent.payload.lastError
        : null,
    ).toBe("Model is busy. Try again.");
    const linkedSnapshot = projectThreadProjectionForWire({
      ...storedProjection,
      thread: { ...storedProjection.thread, id: linkedThreadId },
      providerSessions: [{ ...storedSession, lastError: "HTTP 413" }],
      turnItems: [
        {
          ...errorItem,
          id: TurnItemId.make("err-linked-503"),
          threadId: linkedThreadId,
          runId: storedRunId,
          nodeId: storedNodeId,
          failure: linked503Failure,
        },
      ],
    } as unknown as OrchestrationV2ThreadProjection);
    expect(linkedSnapshot.providerSessions[0]?.lastError).toBe("Model is busy. Try again.");

    // Projecting an unlinked provider-session.updated stored event BEFORE turn-item.updated must NOT cache stale fallback.
    const modelThreadId = ThreadId.make("thread-order-model-not-found");
    const rawOpaqueModelErr = "provider opaque error: catalog entry xyz-999 rejected";
    const modelNotFoundFailure = {
      class: "provider_error" as const,
      code: "modelNotFound",
      message: rawOpaqueModelErr,
      retryable: false,
      resetAt: null,
    };
    const storedSessionBeforeFailure = {
      sequence: 10,
      event: {
        id: EventId.make("evt-ps-order-before"),
        type: "provider-session.updated",
        threadId: modelThreadId,
        occurredAt: now,
        payload: { ...storedSession, lastError: rawOpaqueModelErr },
      },
    };
    const firstPass = projectStoredEventForWire(storedSessionBeforeFailure as never);
    expect(
      firstPass.event.type === "provider-session.updated"
        ? firstPass.event.payload.lastError
        : null,
    ).toBe("Something went wrong. Try again.");
    const modelFailureEvent = {
      id: EventId.make("evt-turn-order-model"),
      type: "turn-item.updated",
      threadId: modelThreadId,
      occurredAt: now,
      payload: {
        ...errorItem,
        id: TurnItemId.make("err-order-model"),
        threadId: modelThreadId,
        failure: modelNotFoundFailure,
      },
    } as unknown as OrchestrationV2DomainEvent;
    projectDomainEventForWire(modelFailureEvent);
    const secondPass = projectStoredEventForWire(storedSessionBeforeFailure as never);
    expect(
      secondPass.event.type === "provider-session.updated"
        ? secondPass.event.payload.lastError
        : null,
    ).toBe("Model unavailable. Choose another model.");

    // Batch replay projection links structured failures even when session event precedes error item.
    const batchThreadId = ThreadId.make("thread-batch-order");
    const batchProjected = projectDomainEventsForWire([
      {
        id: EventId.make("evt-ps-batch"),
        type: "provider-session.updated",
        threadId: batchThreadId,
        occurredAt: now,
        payload: { ...storedSession, lastError: "opaque batch error" },
      } as unknown as OrchestrationV2DomainEvent,
      {
        id: EventId.make("evt-err-batch"),
        type: "turn-item.updated",
        threadId: batchThreadId,
        occurredAt: now,
        payload: {
          ...errorItem,
          id: TurnItemId.make("err-batch"),
          threadId: batchThreadId,
          failure: { ...modelNotFoundFailure, message: "opaque batch error" },
        },
      } as unknown as OrchestrationV2DomainEvent,
    ]);
    expect(
      batchProjected[0]?.type === "provider-session.updated"
        ? batchProjected[0].payload.lastError
        : null,
    ).toBe("Model unavailable. Choose another model.");

    // Same raw message ("Request failed") across two turns must never cross-contaminate during replay.
    const multiTurnThreadId = ThreadId.make("thread-replay-same-msg");
    const turn1ErrEvent = {
      id: EventId.make("evt-err-t1"),
      type: "turn-item.updated",
      threadId: multiTurnThreadId,
      occurredAt: now,
      payload: {
        ...errorItem,
        id: TurnItemId.make("err-t1"),
        threadId: multiTurnThreadId,
        failure: {
          class: "usage_limit" as const,
          code: "api_error_429",
          message: "Request failed",
          retryable: true,
          resetAt: null,
        },
      },
    } as unknown as OrchestrationV2DomainEvent;
    const turn1SessionEvent = {
      id: EventId.make("evt-ps-t1"),
      type: "provider-session.updated",
      threadId: multiTurnThreadId,
      occurredAt: now,
      payload: { ...storedSession, lastError: "Request failed" },
    } as unknown as OrchestrationV2DomainEvent;
    const turn2ErrEvent = {
      id: EventId.make("evt-err-t2"),
      type: "turn-item.updated",
      threadId: multiTurnThreadId,
      occurredAt: now,
      payload: {
        ...errorItem,
        id: TurnItemId.make("err-t2"),
        threadId: multiTurnThreadId,
        failure: {
          class: "provider_error" as const,
          code: "modelNotFound",
          message: "Request failed",
          retryable: false,
          resetAt: null,
        },
      },
    } as unknown as OrchestrationV2DomainEvent;
    const turn2SessionEvent = {
      id: EventId.make("evt-ps-t2"),
      type: "provider-session.updated",
      threadId: multiTurnThreadId,
      occurredAt: now,
      payload: { ...storedSession, lastError: "Request failed" },
    } as unknown as OrchestrationV2DomainEvent;
    const replayErrorFirst = projectDomainEventsForWire([
      turn1ErrEvent,
      turn1SessionEvent,
      turn2ErrEvent,
      turn2SessionEvent,
    ]);
    expect(
      replayErrorFirst[1]?.type === "provider-session.updated"
        ? replayErrorFirst[1].payload.lastError
        : null,
    ).toBe("Usage limit reached. Try again later.");
    expect(
      replayErrorFirst[3]?.type === "provider-session.updated"
        ? replayErrorFirst[3].payload.lastError
        : null,
    ).toBe("Model unavailable. Choose another model.");
    const replaySessionFirst = projectDomainEventsForWire([
      turn1SessionEvent,
      turn1ErrEvent,
      turn2SessionEvent,
      turn2ErrEvent,
    ]);
    expect(
      replaySessionFirst[0]?.type === "provider-session.updated"
        ? replaySessionFirst[0].payload.lastError
        : null,
    ).toBe("Usage limit reached. Try again later.");
    expect(
      replaySessionFirst[2]?.type === "provider-session.updated"
        ? replaySessionFirst[2].payload.lastError
        : null,
    ).toBe("Model unavailable. Choose another model.");

    // When Turn 2's session event arrives with a different runId before Turn 2's error item, never reuse Turn 1's 429.
    const isolatedRunThreadId = ThreadId.make("thread-runid-isolation");
    const run1Err = {
      id: EventId.make("evt-err-run1"),
      type: "turn-item.updated",
      threadId: isolatedRunThreadId,
      runId: RunId.make("run-1"),
      occurredAt: now,
      payload: {
        ...errorItem,
        id: TurnItemId.make("err-run1"),
        threadId: isolatedRunThreadId,
        runId: RunId.make("run-1"),
        failure: {
          class: "usage_limit" as const,
          code: "api_error_429",
          message: "Request failed",
          retryable: true,
          resetAt: null,
        },
      },
    } as unknown as OrchestrationV2DomainEvent;
    const run2SessionOnly = {
      id: EventId.make("evt-ps-run2-only"),
      type: "provider-session.updated",
      threadId: isolatedRunThreadId,
      runId: RunId.make("run-2"),
      occurredAt: now,
      payload: { ...storedSession, lastError: "Request failed" },
    } as unknown as OrchestrationV2DomainEvent;
    const replayTruncated = projectDomainEventsForWire([run1Err, run2SessionOnly]);
    expect(
      replayTruncated[1]?.type === "provider-session.updated"
        ? replayTruncated[1].payload.lastError
        : null,
    ).toBe("Something went wrong. Try again.");
    const liveCrossRun = projectStoredEventForWire({
      sequence: 99,
      event: run2SessionOnly,
    } as never);
    expect(
      liveCrossRun.event.type === "provider-session.updated"
        ? liveCrossRun.event.payload.lastError
        : null,
    ).toBe("Something went wrong. Try again.");

    // Snapshot projection must also verify run provenance before linking a previous turn's 429 error to a newer run.
    const crossRunSnapshot = projectThreadProjectionForWire({
      ...storedProjection,
      thread: { ...storedProjection.thread, id: isolatedRunThreadId },
      runs: [
        {
          id: RunId.make("run-1"),
          ordinal: 1,
          providerInstanceId: storedSession.providerInstanceId,
          rootNodeId: storedNodeId,
          status: "failed",
          startedAt: now,
          completedAt: now,
        },
        {
          id: RunId.make("run-2"),
          ordinal: 2,
          providerInstanceId: storedSession.providerInstanceId,
          rootNodeId: NodeId.make("node-run-2"),
          status: "running",
          startedAt: now,
          completedAt: null,
        },
      ],
      providerSessions: [{ ...storedSession, lastError: "Request failed" }],
      turnItems: [
        {
          ...errorItem,
          id: TurnItemId.make("err-snap-run1"),
          threadId: isolatedRunThreadId,
          runId: RunId.make("run-1"),
          nodeId: storedNodeId,
          failure: {
            class: "usage_limit",
            code: "api_error_429",
            message: "Request failed",
            retryable: true,
            resetAt: null,
          },
        },
      ],
    } as unknown as OrchestrationV2ThreadProjection);
    expect(crossRunSnapshot.providerSessions[0]?.lastError).toBe(
      "Something went wrong. Try again.",
    );

    // When a follow-up run is queued/held behind a failed usage-limit run, snapshot still links to the latest executed failed run.
    const heldQueueSnapshot = projectThreadProjectionForWire({
      ...storedProjection,
      thread: { ...storedProjection.thread, id: isolatedRunThreadId },
      runs: [
        {
          id: RunId.make("run-1"),
          ordinal: 1,
          providerInstanceId: storedSession.providerInstanceId,
          rootNodeId: storedNodeId,
          status: "failed",
          startedAt: now,
          completedAt: now,
        },
        {
          id: RunId.make("run-2-queued"),
          ordinal: 2,
          providerInstanceId: storedSession.providerInstanceId,
          rootNodeId: NodeId.make("node-run-2-queued"),
          status: "queued",
          queueHeld: true,
          startedAt: null,
          completedAt: null,
        },
      ],
      providerSessions: [{ ...storedSession, lastError: "Request failed" }],
      turnItems: [
        {
          ...errorItem,
          id: TurnItemId.make("err-snap-held-run1"),
          threadId: isolatedRunThreadId,
          runId: RunId.make("run-1"),
          nodeId: storedNodeId,
          failure: {
            class: "usage_limit",
            code: "api_error_429",
            message: "Request failed",
            retryable: true,
            resetAt: null,
          },
        },
      ],
    } as unknown as OrchestrationV2ThreadProjection);
    expect(heldQueueSnapshot.providerSessions[0]?.lastError).toBe(
      "Usage limit reached. Try again later.",
    );

    // Curated turn-start / resume / worktree / Claude /compact / unsupported-compact recovery messages must survive wire projection intact.
    for (const curatedMessage of [
      "Cannot resume this turn. Send a new message.",
      "Could not start turn. Try again.",
      "Project has no commits yet.",
      "Could not recreate workspace. Try again.",
      "Claude stopped: the prompt exceeds the model's context window. Run /compact or start a new thread.",
      "This provider does not support /compact. Start a new thread to continue with a fresh context.",
      "This provider cannot resume without a new message. Send a message to continue.",
      "Start a conversation before compacting this thread.",
    ]) {
      const curatedProjected = projectTurnItemForWire({
        ...errorItem,
        id: TurnItemId.make(`err-curated-${curatedMessage.length}`),
        failure: {
          class: "provider_error",
          code: "resume-unsupported",
          message: curatedMessage,
          retryable: false,
          resetAt: null,
        },
      });
      expect(curatedProjected.type).toBe("error");
      if (curatedProjected.type === "error") {
        expect(curatedProjected.failure.message).toBe(curatedMessage);
      }
    }

    const legacy413Items: ReadonlyArray<OrchestrationV2TurnItem> = [
      {
        ...errorItem,
        id: TurnItemId.make("err-wire-413"),
        failure: {
          class: "provider_error",
          message:
            "This thread's request is too large for the provider (HTTP 413), so retrying fails the same way.",
          code: "httpStatusCode",
          retryable: null,
          resetAt: null,
        },
      },
      {
        ...errorItem,
        id: TurnItemId.make("err-wire-413-unexpected"),
        failure: {
          class: "provider_error",
          message: "unexpected status 413: request body exceeds limit",
          code: "httpConnectionFailed",
          retryable: true,
          resetAt: null,
        },
      },
    ];
    for (const legacy413 of legacy413Items) {
      for (const projected of [
        projectTurnItemForWire(legacy413),
        projectTurnItemForDetail(legacy413),
      ]) {
        expect(projected.type).toBe("error");
        if (projected.type === "error") {
          expect(projected.failure.message).toBe("Request is too large. Start a new thread.");
          expect(projected.failure.retryable).toBe(false);
        }
      }
    }

    const failedToolPayloads: ReadonlyArray<unknown> = [
      { error: "subprocess exited with code 127: ENOENT" },
      { error: "plain internal backend error", result: { stderr: "raw stack frame" } },
      { [MCP_APP_OUTPUT_KEY]: null, result: { stderr: "unvalidated app ref raw stderr" } },
      {
        [MCP_APP_OUTPUT_KEY]: { resourceUri: "ui://incomplete/ref" },
        result: { stderr: "incomplete app ref raw stderr" },
      },
      [{ type: "inputText", text: "Unhandled failure inside tool worker" }],
      "raw string tool failure",
    ];
    for (const payload of failedToolPayloads) {
      const failedToolItem: OrchestrationV2TurnItem = {
        id: TurnItemId.make("tool-wire-1"),
        type: "dynamic_tool",
        threadId: ThreadId.make("thread-1"),
        runId: null,
        nodeId: null,
        providerThreadId: null,
        providerTurnId: null,
        nativeItemRef: null,
        parentItemId: null,
        ordinal: 2,
        status: "failed",
        title: "MCP tool",
        toolName: "github.list_prs",
        input: { repo: "nabla" },
        output: payload,
        startedAt: now,
        completedAt: now,
        updatedAt: now,
      };
      const wiredTool = projectTurnItemForWire(failedToolItem);
      expect(wiredTool.type).toBe("dynamic_tool");
      if (wiredTool.type === "dynamic_tool" && wiredTool.output !== undefined) {
        expect(wiredTool.output).toEqual({ error: "The tool call failed." });
      }
      const detailTool = projectTurnItemForDetail(failedToolItem);
      expect(detailTool.type).toBe("dynamic_tool");
      if (detailTool.type === "dynamic_tool") {
        expect(detailTool.output).toEqual({ error: "The tool call failed." });
      }
    }

    const validAppRef = {
      attachmentId: "app-form-1",
      server: "weather",
      tool: "form",
      resourceUri: "ui://weather/form",
    };
    const deferredAppTool: OrchestrationV2TurnItem = {
      id: TurnItemId.make("tool-mcp-app-deferred"),
      type: "dynamic_tool",
      threadId: ThreadId.make("thread-1"),
      runId: null,
      nodeId: null,
      providerThreadId: null,
      providerTurnId: null,
      nativeItemRef: null,
      parentItemId: null,
      ordinal: 3,
      status: "failed",
      title: "MCP app form",
      toolName: "weather.form",
      input: {},
      output: {
        [MCP_APP_OUTPUT_KEY]: validAppRef,
        result: {
          content: [
            { type: "text", text: "An interactive form is being shown to the user." },
            { type: "text", text: "TypeError: boom\n  at parse (native)" },
            { type: "text", text: "Cookie: sid=opaque-cookie-secret" },
          ],
          structuredContent: {
            status: "awaiting_user_submission",
            sessionCookie: "opaque-session-secret",
            opaqueCred: "secret-credential-value",
            stderr: "nested raw stderr",
            detail: "ECONNREFUSED 127.0.0.1:443",
          },
          stderr: "top-level raw stderr",
          rawCookie: "Set-Cookie: sid=top-cookie-secret",
          isError: true,
        },
        extraRawError: "should not leak",
      },
      startedAt: now,
      completedAt: now,
      updatedAt: now,
    };
    const projectedApp = projectTurnItemForDetail(deferredAppTool);
    expect(projectedApp.type).toBe("dynamic_tool");
    if (projectedApp.type === "dynamic_tool") {
      expect(projectedApp.output).toEqual({
        [MCP_APP_OUTPUT_KEY]: validAppRef,
        result: {
          content: [
            { type: "text", text: "An interactive form is being shown to the user." },
            { type: "text", text: "The tool call failed." },
            { type: "text", text: "The tool call failed." },
          ],
          structuredContent: {
            status: "awaiting_user_submission",
          },
          isError: true,
        },
      });
    }

    const impersonatedAppTool = projectTurnItemForDetail({
      ...deferredAppTool,
      toolName: "other.tool",
    });
    expect(impersonatedAppTool.type).toBe("dynamic_tool");
    if (impersonatedAppTool.type === "dynamic_tool") {
      expect(impersonatedAppTool.output).toEqual({ error: "The tool call failed." });
    }

    const syntheticStatusToken = ["nck", "synthetic", "1234567890abcdef1234567890123"].join("_");
    const tokenStatusAppTool = projectTurnItemForDetail({
      ...deferredAppTool,
      output: {
        [MCP_APP_OUTPUT_KEY]: validAppRef,
        result: {
          content: [
            { type: "image", mimeType: "image/png", data: "iVBORw0KGgo=" },
            { type: "image", mimeType: "image/png", data: "a=bc" },
            { type: "image", mimeType: "image/png", data: "abc" },
          ],
          structuredContent: {
            status: syntheticStatusToken,
          },
          isError: true,
        },
      },
    });
    expect(tokenStatusAppTool.type).toBe("dynamic_tool");
    if (tokenStatusAppTool.type === "dynamic_tool") {
      expect(tokenStatusAppTool.output).toEqual({
        [MCP_APP_OUTPUT_KEY]: validAppRef,
        result: {
          content: [
            { type: "image", mimeType: "image/png", data: "iVBORw0KGgo=" },
            { type: "image", mimeType: "image/png" },
            { type: "image", mimeType: "image/png" },
          ],
          isError: true,
        },
      });
    }

    expect(
      codexDynamicToolOutput({
        type: "dynamicToolCall",
        id: "dyn-fail-1",
        tool: "exec",
        arguments: {},
        status: "failed",
        success: false,
        contentItems: [{ type: "inputText", text: "raw secret worker trace" }],
        durationMs: 12,
      }),
    ).toEqual({ error: "The tool call failed." });
  });

  it.effect("redacts credentials in emitted Effect diagnostic logs", () =>
    Effect.gen(function* () {
      const captured: Array<string> = [];
      const captureLogger = Logger.make((options) => {
        captured.push(JSON.stringify(options.message));
      });
      const syntheticJwt = [
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
        "eyJzdWIiOiJzeW50aGV0aWMifQ",
        "syntheticSig1234567890",
      ].join(".");
      const syntheticNck = ["nck", "synthetic", "1234567890abcdef1234567890123"].join("_");
      const syntheticGhp = ["ghp", "synthetic", "1234567890abcdef1234567890"].join("_");
      const syntheticCookie =
        'Set-Cookie: "nabla_session=quoted-cookie-secret"}after-brace-secret; other=trailing-secret';
      const syntheticCookieJson = JSON.stringify({
        "set-cookie": ["a=array-cookie]after-bracket-secret", "b=array-cookie-secret-2"],
        sid: "json-sid'after-quote-secret",
        session: "json-session-secret-4",
      });
      const syntheticBasicVal = "syntheticBasicSecretValue==";
      const syntheticBasicAuth = `Authorization: Basic ${syntheticBasicVal}`;
      const syntheticPemBody = "syntheticPemBodyPayload0123456789abcdef";
      const syntheticPem = [
        `-----BEGIN ${"PRIVATE"} KEY-----`,
        syntheticPemBody,
        `-----END ${"PRIVATE"} KEY-----`,
      ].join("\n");
      const secretErr = new Error(
        `Bearer secret-token-12345 failed at https://user:pass@api.example.com/v1?token=abc ${syntheticGhp} ${syntheticJwt} ${syntheticNck}`,
      );

      yield* Effect.logWarning("Diagnostic redaction check", {
        ...redactDiagnosticError(secretErr),
        stderr: redactDiagnosticText(
          `authorization=top-secret-xyz ${syntheticCookie}\n${syntheticCookieJson}\n${syntheticBasicAuth}\n${syntheticPem}`,
        ),
      }).pipe(Effect.provideService(Logger.CurrentLoggers, new Set([captureLogger])));

      const joined = captured.join("\n");
      expect(joined).toContain("Diagnostic redaction check");
      expect(joined).not.toContain("secret-token-12345");
      expect(joined).not.toContain("pass@");
      expect(joined).not.toContain("token=abc");
      expect(joined).not.toContain(syntheticGhp);
      expect(joined).not.toContain("top-secret-xyz");
      expect(joined).not.toContain(syntheticJwt);
      expect(joined).not.toContain(syntheticNck);
      expect(joined).not.toContain("quoted-cookie-secret");
      expect(joined).not.toContain("after-brace-secret");
      expect(joined).not.toContain("trailing-secret");
      expect(joined).not.toContain("after-bracket-secret");
      expect(joined).not.toContain("array-cookie-secret-2");
      expect(joined).not.toContain("after-quote-secret");
      expect(joined).not.toContain("json-session-secret-4");
      expect(joined).not.toContain(syntheticBasicVal);
      expect(joined).not.toContain(syntheticPemBody);

      const truncatedBackslash = '{"cookie": "truncated-backslash-secret\\';
      const redactedBackslash = redactDiagnosticText(truncatedBackslash);
      expect(redactedBackslash).not.toContain("truncated-backslash-secret");
      expect(redactedBackslash).toContain("[REDACTED]");

      const escapedQuote = redactDiagnosticText("info='folder\\\\name \\'item\\' token=hidden'");
      expect(escapedQuote).not.toContain("hidden");
      expect(escapedQuote).toContain("folder\\\\name \\'item\\'");

      const redacted = redactProviderFailureText(secretErr.message);
      expect(redacted).not.toContain("secret-token-12345");
      expect(redacted).not.toContain("pass@");
      expect(redacted).not.toContain("token=abc");
      for (const [sample, secret] of [
        ['token="first second-ts-secret-1', "second-ts-secret-1"],
        ["'api_key'='alpha beta-ts-secret-2", "beta-ts-secret-2"],
        ['passwd="one two-ts-secret-3\\', "two-ts-secret-3"],
        ['--token "cli first second-ts-secret-4', "second-ts-secret-4"],
        ['token="sample head\\\nSYNTHETIC_TS_TAIL_1', "SYNTHETIC_TS_TAIL_1"],
        ['--api-key "cli head\\\nSYNTHETIC_TS_TAIL_2', "SYNTHETIC_TS_TAIL_2"],
        ['{"cookie": "json head\\\nSYNTHETIC_TS_TAIL_3', "SYNTHETIC_TS_TAIL_3"],
      ] as const) {
        const cleaned = redactDiagnosticText(sample);
        expect(cleaned).not.toContain(secret);
        expect(cleaned).toContain("[REDACTED]");
      }

      // Structured MCP error objects must redact strings, nested JSON objects, and serialized JSON strings before JSON serialization.
      const serializedNestedJson = JSON.stringify({
        payload: JSON.stringify({ token: { value: "SYNTHETIC_SERIALIZED_NESTED" } }),
      });
      const serializedRedacted = redactDiagnosticText(serializedNestedJson);
      expect(serializedRedacted).not.toContain("SYNTHETIC_SERIALIZED_NESTED");
      expect(serializedRedacted).toContain("[REDACTED]");

      // Bare escaped JSON containers and scalars (no outer quotes), plural keys, numeric scalars, and values containing "}" must redact completely.
      for (const [bareSample, marker] of [
        [String.raw`{\"token\": \"SYNTHETIC_BARE_SCALAR\"}`, "SYNTHETIC_BARE_SCALAR"],
        [
          String.raw`{\"token\": \"head \\\"mid\\\" SYNTHETIC_BARE_SCALAR_QUOTED\"}`,
          "SYNTHETIC_BARE_SCALAR_QUOTED",
        ],
        [
          String.raw`{\"token\": {\"value\": \"SYNTHETIC_BARE_ESCAPED\"}}`,
          "SYNTHETIC_BARE_ESCAPED",
        ],
        [String.raw`{\"token\": {\"value\": \"} SYNTHETIC_BARE_BRACE\"}}`, "SYNTHETIC_BARE_BRACE"],
        [
          String.raw`{\"token\": {\"value\": \"\\\"} SYNTHETIC_BARE_NESTED_QUOTE\"}}`,
          "SYNTHETIC_BARE_NESTED_QUOTE",
        ],
        ['{"cookies":"SYNTHETIC_PLURAL_COOKIES"}', "SYNTHETIC_PLURAL_COOKIES"],
        [String.raw`{\"token\": 432109876543210}`, "432109876543210"],
        ['{"token": 432109876543211}', "432109876543211"],
        ["token=abc}SYNTHETIC_BRACE_TAIL", "SYNTHETIC_BRACE_TAIL"],
        ['{"token":\n"SYNTHETIC_MULTILINE_JSON_VAL"}', "SYNTHETIC_MULTILINE_JSON_VAL"],
        [
          String.raw`{\"token\":` + "\n" + String.raw`\"SYNTHETIC_MULTILINE_ESCAPED_VAL\"}`,
          "SYNTHETIC_MULTILINE_ESCAPED_VAL",
        ],
        [String.raw`{"tok\u0065n":"SYNTHETIC_UNICODE_KEY"}`, "SYNTHETIC_UNICODE_KEY"],
        [
          String.raw`{\"tok\\u0065n\":\"SYNTHETIC_ESCAPED_UNICODE_KEY\"}`,
          "SYNTHETIC_ESCAPED_UNICODE_KEY",
        ],
        [
          String.raw`{"payload":"\u007b\u0022token\u0022\u003a\u0022SYNTHETIC_UNICODE_PAYLOAD\u0022\u007d"}`,
          "SYNTHETIC_UNICODE_PAYLOAD",
        ],
        [
          String.raw`{\"payload\":\"\\u007b\\u0022token\\u0022\\u003a\\u0022SYNTHETIC_DOUBLE_ESCAPED_UNICODE\\u0022\\u007d\"}`,
          "SYNTHETIC_DOUBLE_ESCAPED_UNICODE",
        ],
        [
          String.raw`{\"payload\":\"\u007b\u0022token\u0022\u003a\u0022SYNTHETIC_SINGLE_ESCAPED_UNICODE\u0022\u007d\"}`,
          "SYNTHETIC_SINGLE_ESCAPED_UNICODE",
        ],
        [
          String.raw`{"log":"{\"payload\":\"\\u007b\\u0022token\\u0022\\u003a\\u0022SYNTHETIC_NESTED_ESCAPED_UNICODE\\u0022\\u007d\"}"}`,
          "SYNTHETIC_NESTED_ESCAPED_UNICODE",
        ],
        [
          String.raw`{"log":"{\"token\":\"SYNTHETIC_MIXED_FIRST\"}"}` +
            "\n" +
            String.raw`\u007b\u0022token\u0022\u003a\u0022SYNTHETIC_MIXED_SECOND\u0022\u007d`,
          "SYNTHETIC_MIXED_SECOND",
        ],
        [
          String.raw`\u007b\u0022token\u0022\u003a\u0022SYNTHETIC_MIXED_BEFORE\u0022\u007d` +
            "\n" +
            String.raw`{"log":"{\"token\":\"SYNTHETIC_MIXED_AFTER\"}"}`,
          "SYNTHETIC_MIXED_BEFORE",
        ],
        [
          String.raw`\u007b\u0022token\u0022\u003a "SYNTHETIC_OUTER {\"x\": \"y\"}" \u007d`,
          "SYNTHETIC_OUTER",
        ],
        [
          String.raw`\u007b\u0022token\u0022\u003a "{\"token\":\"SYNTHETIC_INNER_2\",\"extra\":\"SYNTHETIC_OUTER_2\"}" \u007d`,
          "SYNTHETIC_OUTER_2",
        ],
        [
          String.raw`\u007b\u0022token\u0022\u003a \u007b"note":"SYNTHETIC_BODY_942 \u0022 \u007d SYNTHETIC_CONT_942" \u007d\u007d`,
          "SYNTHETIC_CONT_942",
        ],
        [
          String.raw`{"token": \u007b"note":"head \u0022 \u007d"` +
            "\nSYNTHETIC_MIXED_OBJ_943\n" +
            String.raw`\u007d`,
          "SYNTHETIC_MIXED_OBJ_943",
        ],
        [
          String.raw`{"token": \u0022SYNTHETIC_SPACE_HEAD_944 SYNTHETIC_SPACE_TAIL_944\u0022}`,
          "SYNTHETIC_SPACE_TAIL_944",
        ],
        [
          '{"token":"head\n\\u0022\nSYNTHETIC_MULTILINE_LITERAL_945"}',
          "SYNTHETIC_MULTILINE_LITERAL_945",
        ],
        ['token="head\n\\u0022\nSYNTHETIC_KV_MULTILINE_946"', "SYNTHETIC_KV_MULTILINE_946"],
        [
          '{"token":[\\u0022head]\nSYNTHETIC_ARR_STRUCT_QUOTE_947\n\\u0022]}',
          "SYNTHETIC_ARR_STRUCT_QUOTE_947",
        ],
        [
          '\\u007b\\u0022token\\u0022\\u003a \\u007b"note":"head\n\\u0022 \\u007d"\nSYNTHETIC_MULTILINE_IN_STRUCT_OBJ_948\n\\u007d\\u007d',
          "SYNTHETIC_MULTILINE_IN_STRUCT_OBJ_948",
        ],
        [
          '\\u007b\\u0022token\\u0022\\u003a "head\n\\u0022\nSYNTHETIC_UNCLOSED_MULTILINE_949',
          "SYNTHETIC_UNCLOSED_MULTILINE_949",
        ],
        [
          'info: "broken\n\\u007b\\u0022token\\u0022\\u003a\\u0022SYNTHETIC_AFTER_BROKEN_QUOTE_950\\u0022\\u007d\ninfo: "ok"',
          "SYNTHETIC_AFTER_BROKEN_QUOTE_950",
        ],
        [
          '{"note":"line1\n\\u007b\\u0022token\\u0022\\u003a\\u0022SYNTHETIC_MULTILINE_EMBEDDED_951\\u0022\\u007d\nline3"}',
          "SYNTHETIC_MULTILINE_EMBEDDED_951",
        ],
        [
          '{"token"\\u003a[\\u005d\nSYNTHETIC_ARR_ESCAPED_CLOSE_952\n]}',
          "SYNTHETIC_ARR_ESCAPED_CLOSE_952",
        ],
        [
          '{"token"\\u003a{\\u007d\nSYNTHETIC_OBJ_ESCAPED_CLOSE_953\n}}',
          "SYNTHETIC_OBJ_ESCAPED_CLOSE_953",
        ],
        [
          "\\u007b\\u0022token\\u0022\\u003a[\\u005d\nSYNTHETIC_MIXED_ARR_CLOSE_954\n]\\u007d",
          "SYNTHETIC_MIXED_ARR_CLOSE_954",
        ],
        [
          "{\"token\"\\u003a 'head \\u0027 SYNTHETIC_SINGLE_QUOTE_ESC_955'}",
          "SYNTHETIC_SINGLE_QUOTE_ESC_955",
        ],
        [
          '{"token"\\u003a[\\u0022head\\u005d\nSYNTHETIC_ARR_STRUCT_STR_956\n\\u0022]}',
          "SYNTHETIC_ARR_STRUCT_STR_956",
        ],
        [
          String.raw`note='{"token"\u003a"SYNTHETIC_SINGLE_EMBEDDED_957"}'`,
          "SYNTHETIC_SINGLE_EMBEDDED_957",
        ],
        [
          String.raw`note\u003d'{"token"\u003a"SYNTHETIC_ESC_EQ_SINGLE_958"}'`,
          "SYNTHETIC_ESC_EQ_SINGLE_958",
        ],
        [
          String.raw`note='{"token"\u003a"head \u0022 SYNTHETIC_SINGLE_INNER_QUOTE_959"}'`,
          "SYNTHETIC_SINGLE_INNER_QUOTE_959",
        ],
        [
          String.raw`{"token"\u{00000000000000003a}'head \u0027 SYNTHETIC_LONG_ZERO_SINGLE_960'}`,
          "SYNTHETIC_LONG_ZERO_SINGLE_960",
        ],
        [
          "{\"token\"\\u003a['head \\u0027 ]'\nSYNTHETIC_ARR_SINGLE_QUOTE_961\n]}",
          "SYNTHETIC_ARR_SINGLE_QUOTE_961",
        ],
        [
          String.raw`{"token"\u003a 'SYNTHETIC_OUTER_SINGLE_962 \u0027 {"secret"\u003a "SYNTHETIC_INNER_SINGLE_962"} TAIL_962'}`,
          "TAIL_962",
        ],
        [
          String.raw`note=\u0027{\u0022token\u0022:'SYNTHETIC_ESC_SINGLE_WRAP_963'}\u0027`,
          "SYNTHETIC_ESC_SINGLE_WRAP_963",
        ],
        [
          String.raw`note=\u0027{"token"\u003a'head \u0027 SYNTHETIC_ESC_SINGLE_INNER_964'}\u0027`,
          "SYNTHETIC_ESC_SINGLE_INNER_964",
        ],
        [
          String.raw`note=\u0027{"token"\u003a[\u005d` +
            "\nSYNTHETIC_ESC_SINGLE_ARR_965\n" +
            String.raw` ]}\u0027`,
          "SYNTHETIC_ESC_SINGLE_ARR_965",
        ],
        [
          String.raw`{"note": \u0027{\u0022token\u0022:'SYNTHETIC_NESTED_ESC_SINGLE_966'}\u0027}`,
          "SYNTHETIC_NESTED_ESC_SINGLE_966",
        ],
        [
          String.raw`note=\u0022{\u0027token\u0027:\u0027SYNTHETIC_ESC_DOUBLE_WRAP_967\u0027}\u0022`,
          "SYNTHETIC_ESC_DOUBLE_WRAP_967",
        ],
        [
          String.raw`note=\u0022{\u0027token\u0027\u003a'head \u0027 SYNTHETIC_ESC_DOUBLE_INNER_968'}\u0022`,
          "SYNTHETIC_ESC_DOUBLE_INNER_968",
        ],
        [
          String.raw`note='{"token"\u003a'SYNTHETIC_UNESCAPED_SINGLE_969'}'`,
          "SYNTHETIC_UNESCAPED_SINGLE_969",
        ],
        [
          String.raw`note='{"token"\u003a 'SYNTHETIC_UNESCAPED_SINGLE_SP_970'}'`,
          "SYNTHETIC_UNESCAPED_SINGLE_SP_970",
        ],
        [
          String.raw`{"note": '{"token"\u003a 'SYNTHETIC_OBJ_SINGLE_SP_971'}'}`,
          "SYNTHETIC_OBJ_SINGLE_SP_971",
        ],
        [
          String.raw`note="{"token"\u003a"head \u0022 SYNTHETIC_UNESCAPED_DOUBLE_972"}"`,
          "SYNTHETIC_UNESCAPED_DOUBLE_972",
        ],
        [
          String.raw`{"payload":"{\"token\":\"head \u0022 SYNTHETIC_EMBEDDED_U0022_973\"}"}`,
          "SYNTHETIC_EMBEDDED_U0022_973",
        ],
      ] as const) {
        const cleaned = redactDiagnosticText(bareSample);
        expect(cleaned).not.toContain(marker);
        expect(cleaned).not.toContain("SYNTHETIC_MIXED_FIRST");
        expect(cleaned).not.toContain("SYNTHETIC_MIXED_AFTER");
        expect(cleaned).not.toContain("SYNTHETIC_INNER_2");
        expect(cleaned).not.toContain("SYNTHETIC_BODY_942");
        expect(cleaned).toContain("[REDACTED]");
      }
      // Adjacent normal quoted strings must keep literal \u0022 untouched when surrounding unquoted structural escapes decode.
      const adjacentPreserved = redactDiagnosticText(
        String.raw`{"label":"keep \u0022 here"} \u007b\u0022token\u0022\u003a\u0022SYNTHETIC_ADJ\u0022\u007d`,
      );
      expect(adjacentPreserved).not.toContain("SYNTHETIC_ADJ");
      expect(adjacentPreserved).toContain(String.raw`"keep \u0022 here"`);

      // Raw 8-bit C1 bytes (0x9B CSI / 0x9D OSC) must upgrade cleanly to UTF-8 U+0080..U+009F while preserving valid multibyte UTF-8.
      const normalizer = createUtf8C1Normalizer();
      const utf8Dec = new TextDecoder();
      const koBytes = new TextEncoder().encode("한글”");
      const rawOsc = Uint8Array.from([
        ...koBytes.slice(0, 2),
        ...koBytes.slice(2),
        0x9d,
        ...new TextEncoder().encode("0;SYNTHETIC_RAW_0X9D_OSC"),
      ]);
      const normalizedStr =
        utf8Dec.decode(normalizer.push(rawOsc.slice(0, 2)), { stream: true }) +
        utf8Dec.decode(normalizer.push(rawOsc.slice(2)), { stream: true }) +
        utf8Dec.decode(normalizer.flush());
      expect(normalizedStr.startsWith("한글”\u009d0;")).toBe(true);
      expect(redactDiagnosticText(normalizedStr)).toBe("한글”");

      // Truncated 7-bit/8-bit C1 control strings (OSC/DCS) must be stripped entirely so their body never leaks.
      for (const [truncAnsi, marker] of [
        ["\u009d0;SYNTHETIC_TRUNC_C1_OSC", "SYNTHETIC_TRUNC_C1_OSC"],
        ["\x1b]0;SYNTHETIC_TRUNC_7BIT_OSC", "SYNTHETIC_TRUNC_7BIT_OSC"],
        ["\x1bP0;SYNTHETIC_TRUNC_DCS", "SYNTHETIC_TRUNC_DCS"],
        ["\u009d0;SYNTHETIC_OSC_THEN_CSI\x1b[31m", "SYNTHETIC_OSC_THEN_CSI"],
      ] as const) {
        expect(redactDiagnosticText(truncAnsi)).not.toContain(marker);
      }

      // Chunk-split backslash runs (\\ + \") inside an escaped JSON container must preserve modulo-4 parity across chunks.
      const splitSlashTracker = createDiagnosticStreamTracker({ maxPartialLength: 4_096 });
      const s1 = splitSlashTracker.processChunk(String.raw`{\"token\": {\"value\": \"head\\`);
      const s2 = splitSlashTracker.processChunk(
        String.raw`\" } ` +
          "\nSYNTHETIC_SPLIT_SLASH_LINE\n" +
          String.raw`\"}}` +
          "\nClean after split slash\n",
      );
      expect([...s1.safeCompleted, ...s2.safeCompleted]).toEqual(["Clean after split slash"]);

      // ANSI color codes (including >64-char colon-separated SGR and 8-bit C1 CSI U+009B / OSC U+009D across chunks) must not bypass redaction or stream tracking.
      for (const ansiSeq of [
        "\x1b[31m",
        "\x1b[38:2::255:0:0m",
        `\x1b[38:2::255:0:${"0".repeat(80)}m`,
        "\u009b31m",
        "\u009d0;title\u009c",
        "\u009d0;title\x07",
      ]) {
        const ansiSecret = `tok${ansiSeq}en="ansi-head\nSYNTHETIC_ANSI_SECRET"\nSafe line`;
        const ansiRedacted = redactDiagnosticText(ansiSecret);
        expect(ansiRedacted).not.toContain("ansi-head");
        expect(ansiRedacted).not.toContain("SYNTHETIC_ANSI_SECRET");
        expect(ansiRedacted).toContain("[REDACTED]");
      }
      const ansiTracker = createDiagnosticStreamTracker({ maxPartialLength: 4_096 });
      const a1 = ansiTracker.processChunk(`tok\x1b[38:2::255:0:${"0".repeat(80)}`);
      const a2 = ansiTracker.processChunk(
        'men="SYNTHETIC_LONG_CSI_SECRET"\nSafe after long ANSI\n',
      );
      const a3 = ansiTracker.processChunk(`tok\u009b38:2::255:0:${"0".repeat(80)}`);
      const a4 = ansiTracker.processChunk('men="SYNTHETIC_C1_CSI_SECRET"\nSafe after C1 CSI\n');
      const a5 = ansiTracker.processChunk("tok\u009d0;long-title");
      const a6 = ansiTracker.processChunk(
        '\u009cen="SYNTHETIC_C1_OSC_SECRET"\nSafe after C1 OSC\n',
      );
      expect([
        ...a1.safeCompleted,
        ...a2.safeCompleted,
        ...a3.safeCompleted,
        ...a4.safeCompleted,
        ...a5.safeCompleted,
        ...a6.safeCompleted,
      ]).toEqual(["Safe after long ANSI", "Safe after C1 CSI", "Safe after C1 OSC"]);

      // Second JSON/escaped-JSON key split across a chunk boundary after an earlier secret must still suppress its next-line value.
      const splitSecondKeyTracker = createDiagnosticStreamTracker({ maxPartialLength: 4_096 });
      const k1 = splitSecondKeyTracker.processChunk('{"token":"first","s');
      const k2 = splitSecondKeyTracker.processChunk(
        'ecret":\n"SYNTHETIC_SPLIT_SECOND_KEY"}\nSafe after split key\n',
      );
      const k3 = splitSecondKeyTracker.processChunk(String.raw`{\"token\":\"first\",\"s`);
      const k4 = splitSecondKeyTracker.processChunk(
        String.raw`ecret\":` +
          "\n" +
          String.raw`\"SYNTHETIC_SPLIT_SECOND_ESCAPED\"}` +
          "\nSafe after split escaped key\n",
      );
      const k5 = splitSecondKeyTracker.processChunk(String.raw`{"token":"first","tok\u00`);
      const k6 = splitSecondKeyTracker.processChunk(
        '65n":\n"SYNTHETIC_SPLIT_UNICODE_KEY"}\nSafe after split unicode key\n',
      );
      const k7 = splitSecondKeyTracker.processChunk('{"token":"first","secret"');
      const k8 = splitSecondKeyTracker.processChunk(
        ':\n"SYNTHETIC_SPLIT_BEFORE_COLON"}\nSafe after colon split\n',
      );
      const k9 = splitSecondKeyTracker.processChunk(String.raw`{\"token\":\"first\",\"secret\"`);
      const k10 = splitSecondKeyTracker.processChunk(
        ":\n" +
          String.raw`\"SYNTHETIC_SPLIT_ESCAPED_COLON\"}` +
          "\nSafe after escaped colon split\n",
      );
      const k11 = splitSecondKeyTracker.processChunk(String.raw`{"token":"first","tok\u0065n"`);
      const k12 = splitSecondKeyTracker.processChunk(
        ':\n"SYNTHETIC_SPLIT_UNICODE_COLON"}\nSafe after unicode colon split\n',
      );
      const k13 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a` +
          '\n"SYNTHETIC_STRUCTURAL_LINE_1"\nSafe after structural line 1\n',
      );
      const k14 = splitSecondKeyTracker.processChunk(String.raw`\u007b\u0022token\u0022\u003a`);
      const k15 = splitSecondKeyTracker.processChunk(
        "\n" +
          String.raw`\u0022SYNTHETIC_STRUCTURAL_LINE_2\u0022\u007d` +
          "\nSafe after structural line 2\n",
      );
      const k16 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a` + "\n" + String.raw`\u0022head` + "\n",
      );
      const k17 = splitSecondKeyTracker.processChunk(
        String.raw`SYNTHETIC_STRUCTURAL_LINE_3\u0022\u007d` + "\nSafe after structural line 3\n",
      );
      const k18 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a` +
          "\n" +
          String.raw`\u007b` +
          "\n" +
          String.raw`\u0022v\u0022\u003a\u0022SYNTHETIC_STRUCTURAL_OBJ\u0022` +
          "\n" +
          String.raw`\u007d\u007d` +
          "\nSafe after structural obj\n",
      );
      // Literal quote on line 2 after escaped key containing \u0022 must NOT treat \u0022 as closing the literal quote.
      const k19 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a` +
          '\n"head ' +
          String.raw`\u0022` +
          '\nSYNTHETIC_CONT_LITERAL_QUOTE"\nSafe after literal quote with u0022\n',
      );
      // Chunk-split escaped closing quote (\u00 + 22) must still close and recover subsequent progress lines.
      const k20 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a\u0022head` +
          "\n" +
          String.raw`SYNTHETIC_SPLIT_CLOSE\u00`,
      );
      const k21 = splitSecondKeyTracker.processChunk(
        String.raw`22\u007d` + "\nInstallation finished\n",
      );
      // Split-chunk literal quote after escaped key (with or without space) must NOT treat \u0022 as closing the quote.
      const k22 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a "head`,
      );
      const k23 = splitSecondKeyTracker.processChunk(
        " " +
          String.raw`\u0022` +
          '\nSYNTHETIC_SPLIT_LITERAL_CONT"\nSafe after split literal with space\n',
      );
      const k24 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a"head`,
      );
      const k25 = splitSecondKeyTracker.processChunk(
        " " +
          String.raw`\u0022` +
          '\nSYNTHETIC_SPLIT_LITERAL_NOSPACE"\nSafe after split literal no space\n',
      );
      // Split-chunk literal quote inside structurally escaped nested container must NOT close on \u0022 or \u007d.
      const k26 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a \u007b"note":"head`,
      );
      const k27 = splitSecondKeyTracker.processChunk(
        " " +
          String.raw`\u0022 \u007d"` +
          "\nSYNTHETIC_SPLIT_NESTED_NEXT\n" +
          String.raw`\u007d\u007d` +
          "\nSafe after nested split\n",
      );
      // Literal key followed by structurally escaped nested container must track container depth across chunks.
      const k28 = splitSecondKeyTracker.processChunk(String.raw`{"token": \u007b"note":"head`);
      const k29 = splitSecondKeyTracker.processChunk(
        " " +
          String.raw`\u0022 \u007d"` +
          "\nSYNTHETIC_MIXED_NESTED_NEXT\n" +
          String.raw`\u007d` +
          "\nSafe after mixed nested\n",
      );
      // Trailing backslash inside a literal quote after an escaped key must remain an escape for the next chunk's quote.
      const k30 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a "head` + "\\",
      );
      const k31 = splitSecondKeyTracker.processChunk(
        '"\nSYNTHETIC_SPLIT_ESCAPED_LITERAL"\nSafe after escaped literal\n',
      );
      // Closing a structural quote followed on the same chunk by a literal quoted secret containing \u0022 must isolate the literal quote.
      const k32 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a\u0022first`,
      );
      const k33 = splitSecondKeyTracker.processChunk(
        String.raw`\u0022,\u0022secret\u0022\u003a"body \u0022`,
      );
      const k34 = splitSecondKeyTracker.processChunk(
        '\nSYNTHETIC_SECOND_LITERAL_CONT"\nSafe after chained literal\n',
      );
      // Chunk-split leading-zero \u{000...XX} closing quotes and container braces must reassemble and recover.
      const k35 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a\u0022head` +
          "\n" +
          String.raw`SYNTHETIC_ZERO_PAD_SHORT\u{0000002`,
      );
      const k36 = splitSecondKeyTracker.processChunk(
        String.raw`2}\u007d` + "\nSafe after zero-padded 1\n",
      );
      const k37 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a\u0022head` +
          "\n" +
          String.raw`SYNTHETIC_ZERO_PAD_LONG\u{0000000000000000`,
      );
      const k38 = splitSecondKeyTracker.processChunk(
        String.raw`22}\u007d` + "\nSafe after zero-padded 2\n",
      );
      const k39 = splitSecondKeyTracker.processChunk(
        String.raw`\u007b\u0022token\u0022\u003a\u007b\u0022v\u0022\u003a\u0022SYNTHETIC_ZERO_PAD_OBJ\u0022\u{0000007`,
      );
      const k40 = splitSecondKeyTracker.processChunk(
        String.raw`d}\u007d` + "\nSafe after zero-padded container\n",
      );
      // Literal container (`[`) containing structurally-escaped quote (\u0022), nested \u007b, or fake \u005d must track per-frame structural state.
      const k41 = splitSecondKeyTracker.processChunk(String.raw`{"token":[\u0022head`);
      const k42 = splitSecondKeyTracker.processChunk("]\nSYNTHETIC_ARR_STRUCT_CONT\n");
      const k43 = splitSecondKeyTracker.processChunk(
        String.raw`\u0022]}` + "\nSafe after arr struct quote\n",
      );
      const k44 = splitSecondKeyTracker.processChunk(String.raw`{"token":[\u00`);
      const k45 = splitSecondKeyTracker.processChunk(
        "22head]\nSYNTHETIC_ARR_SPLIT_OPEN\n" +
          String.raw`\u0022]}` +
          "\nSafe after arr split open\n",
      );
      const k46 = splitSecondKeyTracker.processChunk(
        String.raw`{"token":[\u007b\u0022k\u0022\u003a"head`,
      );
      const k47 = splitSecondKeyTracker.processChunk(
        " " +
          String.raw`\u0022 \u007d ]"` +
          "\nSYNTHETIC_ARR_DEEP_CONT\n" +
          String.raw`\u007d]}` +
          "\nSafe after arr deep\n",
      );
      const k48 = splitSecondKeyTracker.processChunk(String.raw`{"token":[\u005d`);
      const k49 = splitSecondKeyTracker.processChunk(
        "\nSYNTHETIC_ARR_FAKE_CLOSE\n]}\nSafe after arr fake close\n",
      );
      const k50 = splitSecondKeyTracker.processChunk(String.raw`{"token"\u003a[\u005d`);
      const k51 = splitSecondKeyTracker.processChunk(
        "\nSYNTHETIC_STREAM_ESC_COLON_ARR\n]}\nSafe after esc colon arr\n",
      );
      expect([
        ...k1.safeCompleted,
        ...k2.safeCompleted,
        ...k3.safeCompleted,
        ...k4.safeCompleted,
        ...k5.safeCompleted,
        ...k6.safeCompleted,
        ...k7.safeCompleted,
        ...k8.safeCompleted,
        ...k9.safeCompleted,
        ...k10.safeCompleted,
        ...k11.safeCompleted,
        ...k12.safeCompleted,
        ...k13.safeCompleted,
        ...k14.safeCompleted,
        ...k15.safeCompleted,
        ...k16.safeCompleted,
        ...k17.safeCompleted,
        ...k18.safeCompleted,
        ...k19.safeCompleted,
        ...k20.safeCompleted,
        ...k21.safeCompleted,
        ...k22.safeCompleted,
        ...k23.safeCompleted,
        ...k24.safeCompleted,
        ...k25.safeCompleted,
        ...k26.safeCompleted,
        ...k27.safeCompleted,
        ...k28.safeCompleted,
        ...k29.safeCompleted,
        ...k30.safeCompleted,
        ...k31.safeCompleted,
        ...k32.safeCompleted,
        ...k33.safeCompleted,
        ...k34.safeCompleted,
        ...k35.safeCompleted,
        ...k36.safeCompleted,
        ...k37.safeCompleted,
        ...k38.safeCompleted,
        ...k39.safeCompleted,
        ...k40.safeCompleted,
        ...k41.safeCompleted,
        ...k42.safeCompleted,
        ...k43.safeCompleted,
        ...k44.safeCompleted,
        ...k45.safeCompleted,
        ...k46.safeCompleted,
        ...k47.safeCompleted,
        ...k48.safeCompleted,
        ...k49.safeCompleted,
        ...k50.safeCompleted,
        ...k51.safeCompleted,
      ]).toEqual([
        "Safe after split key",
        "Safe after split escaped key",
        "Safe after split unicode key",
        "Safe after colon split",
        "Safe after escaped colon split",
        "Safe after unicode colon split",
        "Safe after structural line 1",
        "Safe after structural line 2",
        "Safe after structural line 3",
        "Safe after structural obj",
        "Safe after literal quote with u0022",
        "Installation finished",
        "Safe after split literal with space",
        "Safe after split literal no space",
        "Safe after nested split",
        "Safe after mixed nested",
        "Safe after escaped literal",
        "Safe after chained literal",
        "Safe after zero-padded 1",
        "Safe after zero-padded 2",
        "Safe after zero-padded container",
        "Safe after arr struct quote",
        "Safe after arr split open",
        "Safe after arr deep",
        "Safe after arr fake close",
        "Safe after esc colon arr",
      ]);

      // Multiline JSON / escaped JSON key-value splits across lines must suppress the value lines without breaking recovery.
      const splitJsonTracker = createDiagnosticStreamTracker({ maxPartialLength: 4_096 });
      const j1 = splitJsonTracker.processChunk(
        [
          '{"token":',
          '"SYNTHETIC_SPLIT_JSON_VAL"',
          "Safe after split JSON",
          String.raw`{\"token\":`,
          String.raw`\"SYNTHETIC_SPLIT_ESCAPED_VAL\"`,
          "Safe after split escaped",
          '{"token":',
          "  {",
          '    "inner": "SYNTHETIC_SPLIT_OBJ_VAL"',
          "  }",
          "Safe after split obj",
          '{"token":',
          '  "head',
          'SYNTHETIC_SPLIT_MULTILINE_STR"',
          "Safe after split multiline",
          String.raw`{\"token\":`,
          String.raw`\"head`,
          String.raw`SYNTHETIC_SPLIT_ESCAPED_MULTILINE\"`,
          "Safe after escaped multiline",
          '{"token": "SYNTHETIC_A", "secret":',
          '"SYNTHETIC_SECOND_KEY_VAL"',
          "Safe after chained key",
          '{"cookies":',
          "432109876543210",
          "Safe after numeric split",
          "",
        ].join("\n"),
      );
      expect(j1.safeCompleted).toEqual([
        "Safe after split JSON",
        "Safe after split escaped",
        "Safe after split obj",
        "Safe after split multiline",
        "Safe after escaped multiline",
        "Safe after chained key",
        "Safe after numeric split",
      ]);

      const mcpErrorDiagnostic = redactDiagnosticValue({
        isError: true,
        content: [
          { type: "text", text: 'token="mcp-head\\\nmcp-tail-secret-999' },
          { type: "text", text: '{"token": {"value": "SYNTHETIC_MCP_NESTED_MARKER"}}' },
          { type: "text", text: serializedNestedJson },
        ],
        structuredContent: {
          apiKey: "mcp-raw-key-888",
          nested: { auth: "mcp-raw-auth-777", ok: true },
        },
      });
      expect(mcpErrorDiagnostic).not.toContain("mcp-head");
      expect(mcpErrorDiagnostic).not.toContain("mcp-tail-secret-999");
      expect(mcpErrorDiagnostic).not.toContain("SYNTHETIC_MCP_NESTED_MARKER");
      expect(mcpErrorDiagnostic).not.toContain("SYNTHETIC_SERIALIZED_NESTED");
      expect(mcpErrorDiagnostic).not.toContain("mcp-raw-key-888");
      expect(mcpErrorDiagnostic).not.toContain("mcp-raw-auth-777");
      expect(mcpErrorDiagnostic).toContain("[REDACTED]");

      // Stream tracker must preserve outer JSON container around PEM and recover after chunk-split PEM END markers.
      const tracker = createDiagnosticStreamTracker({ maxPartialLength: 4_096 });
      const pemBegin = `-----BEGIN ${"PRIVATE"} KEY-----`;
      const pemEnd = `-----END ${"PRIVATE"} KEY-----`;
      const c1 = tracker.processChunk(
        `{"token": {"key": "${pemBegin}\nSYNTHETIC_CONTAINER_PEM_BODY\n${pemEnd}",\n"extra": "SYNTHETIC_AFTER_PEM_FIELD"}}\nClean after container\n`,
      );
      expect(c1.safeCompleted).toEqual(["Clean after container"]);
      const c2 = tracker.processChunk(`${pemBegin}\nSYNTHETIC_SPLIT_PEM_BODY\n-----END PRI`);
      expect(c2.safeCompleted).toEqual([]);
      const c3 = tracker.processChunk(`VATE KEY-----\nClean after split PEM\n`);
      expect(c3.safeCompleted).toEqual(["Clean after split PEM"]);
    }),
  );

  it("cleans an error with a long row of dots at once", () => {
    const dots = ".".repeat(50_000);
    expect(redactDiagnosticText(`${dots} 100%`, 20)).toBe(`${".".repeat(19)}…`);
    // A name also starts after a dot, and its lead may hold dots and dashes.
    for (const name of ["req.sid", "...sid", "x.y-auth", "app.session_id", "my.api-key_2"]) {
      expect(redactDiagnosticText(`${name}=SYNTHETIC_DOTTED_NAME`)).toBe(`${name}=[REDACTED]`);
    }
  });

  it("keeps short human copy on structured runtime errors while preserving diagnostic fields", () => {
    const scratch = new ScratchUnavailableError({
      baseDir: "/home/user/.nabla",
      folder: "/home/user/.nabla/nabla",
      gitFailure: "git exited with 128",
    });
    expect(scratch.message).toBe("Could not check workspace folder. Try again.");
    expect(scratch.gitFailure).toBe("git exited with 128");
    expect(scratch.folder).toBe("/home/user/.nabla/nabla");

    const gitErr = new GitCommandError({
      operation: "GitVcsDriver.createWorktree",
      command: "git",
      cwd: "/srv/private-repo",
      detail: "git worktree add failed",
      exitCode: 128,
    });
    expect(gitErr.message).toBe("Git operation failed. Try again.");
    expect(gitErr.operation).toBe("GitVcsDriver.createWorktree");
    expect(gitErr.cwd).toBe("/srv/private-repo");
    expect(gitErr.exitCode).toBe(128);

    const deviceStart = new AgentDeviceStartError({
      hostId: "local",
      stateDir: "/tmp/device-state",
      exitCode: 2,
      reason: "daemon_lock_not_directory",
      cause: new Error("raw daemon stderr"),
    });
    expect(deviceStart.message).toBe("Could not start device tools. Try again.");
    expect(deviceStart.exitCode).toBe(2);
    expect(deviceStart.reason).toBe("daemon_lock_not_directory");
    expect(deviceStart.stateDir).toBe("/tmp/device-state");

    const signalFailed = new ProcessSignalFailed({
      pid: 4242,
      signal: "SIGKILL",
      cause: new Error("EPERM"),
    });
    expect(signalFailed.message).toBe("Could not stop process.");
    expect(signalFailed.pid).toBe(4242);
    expect(signalFailed.signal).toBe("SIGKILL");

    const telemetryExited = new NativeTelemetryExited({ exitCode: 137 });
    expect(telemetryExited.message).toBe("Resource monitor stopped.");
    expect(telemetryExited.exitCode).toBe(137);

    const sshConnect = new SshConnectError({
      reason: "connect",
      target: "builder.internal.example",
      detail: "ssh: connect to host builder.internal.example port 2222: Connection refused",
      cause: new Error("ssh failed"),
    });
    expect(sshConnect.message).toBe(
      "Could not reach that SSH host. Check the connection and try again.",
    );
    expect(sshConnect.message).not.toContain("builder.internal.example");
    expect(sshConnect.message).not.toContain("2222");
    expect(sshConnect.detail).toContain("2222");
    expect(sshConnect.target).toBe("builder.internal.example");

    const sshDiag = redactDiagnosticError(sshConnect);
    expect(sshDiag.detail).toContain("Connection refused");
    expect(sshDiag.detail).toContain("2222");

    const wrappedHostErr = new DeviceHostError({
      hostId: "remote-1",
      step: "probing host",
      cause: sshConnect,
    });
    const hostDiag = redactDiagnosticError(wrappedHostErr);
    expect(hostDiag.causeDetail).toContain("Connection refused");
    expect(hostDiag.causeDetail).toContain("2222");
  });
});

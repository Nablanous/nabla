import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import type { OrchestrationV2DomainEvent, ProviderReplayTranscript } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";

import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import type * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import { readProviderReplayTranscript } from "@nabla-engine/provider-testing/replayTranscript";
import type * as ServerSettings from "../../serverSettings.ts";
import { splitBufferedAssistantText } from "../assistantStreaming.ts";
import { provideDeterministicTestRuntime } from "./DeterministicRuntime.ts";
import { ORCHESTRATOR_REPLAY_FIXTURES } from "./fixtures/index.ts";
import {
  assertProviderNativeSubagentRootTurns,
  materializeFixtureInput,
  type OrchestratorFixtureInput,
  type ProviderOrchestratorReplayVariant,
} from "./fixtures/shared.ts";
import {
  runOrchestratorV2ProviderReplayScenario,
  type OrchestratorV2ProviderReplayHarness,
  type ReplayStreamingTraceEntry,
} from "./ProviderReplayHarness.ts";
import { materializeReplayTranscriptRuntimeInstructions } from "./ReplayRuntimeInstructions.ts";

// Each driver's fixtures run from its own <Provider>ReplayFixtures.integration.test.ts,
// so a focused run loads one adapter. A fixture for a driver missing here would
// silently never run, so loading this module fails instead.
const DRIVERS_WITH_REPLAY_FIXTURE_FILES = new Set([
  "acpRegistry",
  "claudeAgent",
  "codex",
  "cursor",
  "fx",
  "grok",
  "kiro",
  "muse",
  "opencode",
  "pi",
]);
for (const fixture of ORCHESTRATOR_REPLAY_FIXTURES) {
  for (const provider of fixture.providers) {
    if (!DRIVERS_WITH_REPLAY_FIXTURE_FILES.has(provider.driver)) {
      throw new Error(
        `${fixture.name}/${provider.driver} has no ReplayFixtures test file to run it.`,
      );
    }
  }
}

export const readReplayFixtureTranscript = Effect.fn("readOrchestratorReplayTranscript")(function* (
  file: URL,
) {
  return yield* readProviderReplayTranscript(file);
}, Effect.provide(NodeServices.layer));

function normalizeTestError(cause: unknown): Error {
  return cause instanceof Error ? cause : new Error(String(cause));
}

function transcriptEntriesThroughLabel(
  transcript: ProviderReplayTranscript,
  label: string | undefined,
): ProviderReplayTranscript {
  if (label === undefined) {
    return transcript;
  }
  const entryIndex = transcript.entries.findIndex(
    (entry) => entry.type === "emit_inbound" && entry.label === label,
  );
  if (entryIndex === -1) {
    throw new Error(`${transcript.scenario} is missing inbound transcript label ${label}.`);
  }
  return {
    ...transcript,
    entries: transcript.entries.slice(0, entryIndex + 1),
  };
}

const PARAGRAPH_STREAMING_THROTTLE_MS = 400;
const PARAGRAPH_STREAMING_IDLE_FLUSH_MS = 800;

interface StreamedReplayArtifact {
  readonly kind: "message" | "turn_item";
  readonly key: string;
  readonly label: string;
  readonly threadId: string | undefined;
  readonly payloadThreadId: string | undefined;
  readonly runId: string | null | undefined;
  readonly payloadRunId: string | null | undefined;
  readonly envelopeNodeId: string | null | undefined;
  readonly payloadNodeId: string | null | undefined;
  readonly providerThreadId: string | null | undefined;
  readonly providerTurnId: string | null | undefined;
  readonly messageId: string | undefined;
  readonly text: string;
  readonly streaming: boolean;
  readonly status: string | null;
}

interface ProviderArtifactIdentity {
  readonly threadId: string | undefined;
  readonly runId: string | null | undefined;
  readonly payloadNodeId: string | null | undefined;
  readonly providerThreadId: string | null | undefined;
  readonly providerTurnId: string | null | undefined;
  readonly messageId: string | undefined;
  readonly status: string | null;
}

interface DeliveredArtifactIdentity {
  readonly threadId: string | undefined;
  readonly runId: string | null | undefined;
  readonly payloadRunId: string | null | undefined;
  readonly payloadNodeId: string | null | undefined;
  readonly envelopeNodeId: string | null | undefined;
  readonly providerThreadId: string | null | undefined;
  readonly providerTurnId: string | null | undefined;
  readonly messageId: string | undefined;
}

interface PendingProviderFinal extends ProviderArtifactIdentity {
  readonly text: string;
}

interface ExpectedStreamingDelivery {
  readonly text: string;
  readonly reason: "paragraph_boundary" | "idle_flush";
}

interface WorktreeState {
  readonly worktreePath: string | null;
  readonly event: OrchestrationV2DomainEvent;
}

interface SettledRunChildSettlementRequirement {
  readonly rootThreadId: string;
  readonly reason: string;
  readonly writeBatchId: number | undefined;
  readonly immediateBatchOnly: boolean;
}

interface EarlyChildWrite {
  readonly runId: string;
  readonly threadId: string;
  readonly label: string;
  readonly streaming: boolean;
  confirmedByRunEvent: boolean;
  seenOtherRunBeforeOwn: boolean;
}

export interface ReplayParagraphStreamingTraceOptions {
  /** 받은 시각과 처리 구간을 무시하고, 800ms 기한에 맞춰 온 입력에도 유휴 tick을 요구한다. */
  readonly requireIdleFlushBeforeOverdue?: boolean;
}

interface ReplayStreamingTrack {
  readonly kind: "message" | "turn_item";
  /** 이 항목을 지금 필터에 들고 있는 run. 기록에 runId 태그가 없으면 비어 있다. */
  filterRunId: string | undefined;
  latestProviderStreamingText: string | null;
  latestProviderStreamingAtMs: number;
  latestProviderStreamingIdentity: ProviderArtifactIdentity | null;
  latestProviderStreamingOwnerRunId: string | null;
  idleFlushAtMsSinceLatestProvider: number | null;
  pendingDeadlineIdleFlushAtMs: number | null;
  pendingDeadlineIdleFlushText: string | null;
  pendingDeadlineIdleFlushLabel: string | null;
  idleFlushClosed: boolean;
  expectedStreamingDelivery: ExpectedStreamingDelivery | null;
  pendingProviderFinal: PendingProviderFinal | null;
  deliveredText: string;
  deliveredAtMs: number;
  deliveredThreadId: string | undefined;
  deliveredRunId: string | null | undefined;
  deliveredIdentity: DeliveredArtifactIdentity | null;
  lastDeliveredProviderText: string | null;
  hasOpenStreamingDelivery: boolean;
  finalized: boolean;
}

function isRunningAssistantMessageNode(
  event: OrchestrationV2DomainEvent,
): event is Extract<OrchestrationV2DomainEvent, { readonly type: "node.updated" }> {
  return (
    event.type === "node.updated" &&
    event.payload.kind === "assistant_message" &&
    event.payload.status === "running"
  );
}

function isNonCompletedTerminalStatus(status: string | null | undefined): boolean {
  return status === "interrupted" || status === "failed" || status === "cancelled";
}

function isSettledRunStatus(status: string | null | undefined): boolean {
  return (
    status === "waiting" ||
    status === "completed" ||
    status === "interrupted" ||
    status === "failed" ||
    status === "cancelled"
  );
}

function isSettledTurnItemStatus(status: string | null | undefined): boolean {
  return (
    status === "completed" ||
    status === "interrupted" ||
    status === "failed" ||
    status === "cancelled"
  );
}

function providerStreamedArtifact(
  event: ProviderAdapter.ProviderAdapterV2Event,
): StreamedReplayArtifact | null {
  switch (event.type) {
    case "message.updated":
      if (event.message.role !== "assistant") return null;
      return {
        kind: "message",
        key: `message:${event.message.id}`,
        label: `message.updated(${event.message.id})`,
        threadId: event.message.threadId,
        payloadThreadId: event.message.threadId,
        runId: event.message.runId,
        payloadRunId: event.message.runId,
        envelopeNodeId: event.message.nodeId,
        payloadNodeId: event.message.nodeId,
        providerThreadId: undefined,
        providerTurnId: undefined,
        messageId: undefined,
        text: event.message.text,
        streaming: event.message.streaming,
        status: null,
      };
    case "turn_item.updated":
      if (event.turnItem.type !== "assistant_message" && event.turnItem.type !== "reasoning") {
        return null;
      }
      return {
        kind: "turn_item",
        key: `turn_item:${event.turnItem.type}:${event.turnItem.id}`,
        label: `turn-item.updated(${event.turnItem.type}:${event.turnItem.id})`,
        threadId: event.turnItem.threadId,
        payloadThreadId: event.turnItem.threadId,
        runId: event.turnItem.runId,
        payloadRunId: event.turnItem.runId,
        envelopeNodeId: event.turnItem.nodeId,
        payloadNodeId: event.turnItem.nodeId,
        providerThreadId: event.turnItem.providerThreadId,
        providerTurnId: event.turnItem.providerTurnId,
        messageId:
          event.turnItem.type === "assistant_message" ? event.turnItem.messageId : undefined,
        text: event.turnItem.text,
        streaming: event.turnItem.streaming,
        status: event.turnItem.status ?? null,
      };
    default:
      return null;
  }
}

function persistedStreamedArtifact(
  event: OrchestrationV2DomainEvent,
): StreamedReplayArtifact | null {
  switch (event.type) {
    case "message.updated":
      if (event.payload.role !== "assistant") return null;
      return {
        kind: "message",
        key: `message:${event.payload.id}`,
        label: `message.updated(${event.payload.id})`,
        threadId: event.threadId,
        payloadThreadId: event.payload.threadId,
        runId: event.runId ?? null,
        payloadRunId: event.payload.runId,
        envelopeNodeId: event.nodeId ?? null,
        payloadNodeId: event.payload.nodeId,
        providerThreadId: undefined,
        providerTurnId: undefined,
        messageId: undefined,
        text: event.payload.text,
        streaming: event.payload.streaming,
        status: null,
      };
    case "turn-item.updated":
      if (event.payload.type !== "assistant_message" && event.payload.type !== "reasoning") {
        return null;
      }
      return {
        kind: "turn_item",
        key: `turn_item:${event.payload.type}:${event.payload.id}`,
        label: `turn-item.updated(${event.payload.type}:${event.payload.id})`,
        threadId: event.threadId,
        payloadThreadId: event.payload.threadId,
        runId: event.runId ?? null,
        payloadRunId: event.payload.runId,
        envelopeNodeId: event.nodeId ?? null,
        payloadNodeId: event.payload.nodeId,
        providerThreadId: event.payload.providerThreadId,
        providerTurnId: event.payload.providerTurnId,
        messageId: event.payload.type === "assistant_message" ? event.payload.messageId : undefined,
        text: event.payload.text,
        streaming: event.payload.streaming,
        status: event.payload.status ?? null,
      };
    default:
      return null;
  }
}

function hasConsistentPersistedEnvelope(persisted: StreamedReplayArtifact): boolean {
  if (
    persisted.payloadThreadId !== undefined &&
    persisted.threadId !== undefined &&
    persisted.payloadThreadId !== persisted.threadId
  ) {
    return false;
  }
  if (
    persisted.payloadRunId !== undefined &&
    persisted.payloadRunId !== null &&
    persisted.runId !== persisted.payloadRunId
  ) {
    return false;
  }
  if (
    persisted.payloadNodeId !== undefined &&
    persisted.payloadNodeId !== null &&
    persisted.envelopeNodeId !== undefined &&
    persisted.envelopeNodeId !== null &&
    persisted.envelopeNodeId !== persisted.payloadNodeId
  ) {
    return false;
  }
  return true;
}

function matchesProviderIdentity(
  expected: ProviderArtifactIdentity,
  persisted: StreamedReplayArtifact,
  track: ReplayStreamingTrack,
  seenRunIdsSoFar: ReadonlySet<string>,
  currentChildThreadOwner: ReadonlyMap<string, string>,
  earlyChildOwnerByThread: ReadonlyMap<string, string>,
): boolean {
  if (!hasConsistentPersistedEnvelope(persisted)) return false;
  if (expected.threadId !== undefined && persisted.threadId !== expected.threadId) {
    return false;
  }
  if (expected.runId !== undefined) {
    if (expected.runId === null) {
      if (persisted.payloadRunId !== undefined && persisted.payloadRunId !== null) {
        return false;
      }
      if (persisted.runId === null || persisted.runId === undefined) {
        return false;
      }
      const currentOwner =
        persisted.threadId === undefined
          ? undefined
          : currentChildThreadOwner.get(persisted.threadId);
      if (currentOwner !== undefined) {
        if (persisted.runId !== currentOwner) return false;
      } else {
        if (
          track.deliveredRunId !== undefined &&
          track.deliveredRunId !== null &&
          persisted.runId !== track.deliveredRunId
        ) {
          return false;
        }
        if (seenRunIdsSoFar.size > 0) {
          if (!seenRunIdsSoFar.has(persisted.runId)) return false;
        } else if (persisted.threadId !== undefined) {
          const earlyOwner = earlyChildOwnerByThread.get(persisted.threadId);
          if (earlyOwner !== undefined && persisted.runId !== earlyOwner) {
            return false;
          }
        }
      }
    } else if (
      persisted.runId !== expected.runId ||
      (persisted.payloadRunId !== undefined && persisted.payloadRunId !== expected.runId)
    ) {
      return false;
    }
  }
  if (expected.payloadNodeId !== undefined && persisted.payloadNodeId !== expected.payloadNodeId) {
    return false;
  }
  if (
    expected.providerThreadId !== undefined &&
    persisted.providerThreadId !== expected.providerThreadId
  ) {
    return false;
  }
  if (
    expected.providerTurnId !== undefined &&
    persisted.providerTurnId !== expected.providerTurnId
  ) {
    return false;
  }
  if (expected.messageId !== undefined && persisted.messageId !== expected.messageId) {
    return false;
  }
  return true;
}

function matchesDeliveredIdentity(
  delivered: DeliveredArtifactIdentity | null,
  persisted: StreamedReplayArtifact,
  settlementRootNodeId: string | null = null,
): boolean {
  if (delivered === null) return false;
  if (persisted.threadId !== delivered.threadId) return false;
  if (persisted.runId !== delivered.runId) return false;
  if (persisted.payloadRunId !== delivered.payloadRunId) return false;
  if (persisted.payloadNodeId !== delivered.payloadNodeId) return false;
  const allowedEnvelopeNodeId =
    persisted.envelopeNodeId === delivered.envelopeNodeId ||
    ((delivered.payloadNodeId === null || delivered.payloadNodeId === undefined) &&
      ((persisted.kind === "turn_item" && persisted.envelopeNodeId === null) ||
        (persisted.kind === "message" &&
          settlementRootNodeId !== null &&
          persisted.envelopeNodeId === settlementRootNodeId)));
  if (!allowedEnvelopeNodeId) {
    return false;
  }
  if (persisted.providerThreadId !== delivered.providerThreadId) return false;
  if (persisted.providerTurnId !== delivered.providerTurnId) return false;
  if (persisted.messageId !== delivered.messageId) return false;
  return true;
}

function matchesTurnItemStatus(
  expectedStatus: string | null,
  persisted: StreamedReplayArtifact,
  streaming: boolean,
): boolean {
  if (persisted.kind !== "turn_item") return true;
  if (streaming) {
    if (persisted.status !== "running") return false;
  } else if (!isSettledTurnItemStatus(persisted.status)) {
    return false;
  }
  if (expectedStatus !== null && persisted.status !== expectedStatus) {
    return false;
  }
  return true;
}

function isStreamingRelevantPersistedEvent(event: OrchestrationV2DomainEvent): boolean {
  return isRunningAssistantMessageNode(event) || persistedStreamedArtifact(event) !== null;
}

function isChildLinkPersistedEvent(event: OrchestrationV2DomainEvent): boolean {
  if (event.type === "subagent.updated") {
    const ownerRunId = event.runId ?? event.payload.runId;
    if (ownerRunId === null || ownerRunId === undefined || event.payload.childThreadId === null) {
      return false;
    }
    return event.payload.runId === ownerRunId || event.payload.origin !== "app_owned";
  }
  if (event.type === "turn-item.updated" && event.payload.type === "subagent") {
    return event.payload.runId !== null && event.payload.childThreadId !== null;
  }
  return false;
}

function findWorkspaceHandoffEvidence(
  runId: string,
  rootThreadId: string,
  runStartWorktree: ReadonlyMap<string, WorktreeState>,
  currentThreadWorktree: ReadonlyMap<string, WorktreeState>,
): ReadonlyArray<OrchestrationV2DomainEvent> | null {
  const start = runStartWorktree.get(runId);
  const current = currentThreadWorktree.get(rootThreadId);
  if (start === undefined || current === undefined) return null;
  if (start.worktreePath === current.worktreePath) return null;
  return start.event.id === current.event.id ? [current.event] : [start.event, current.event];
}

function assertNoPendingDeadlineIdleFlush(
  track: ReplayStreamingTrack,
  nowMs: number,
  label: string,
  strict: boolean,
): void {
  if (track.pendingDeadlineIdleFlushAtMs === null) {
    return;
  }
  if (strict || nowMs > track.pendingDeadlineIdleFlushAtMs) {
    assert.fail(
      `paragraph delivery missed expected idle_flush streaming artifact ${track.pendingDeadlineIdleFlushLabel ?? label}: ${JSON.stringify(track.pendingDeadlineIdleFlushText)}`,
    );
  }
}

function streamingRunId(track: ReplayStreamingTrack) {
  return (
    track.latestProviderStreamingIdentity?.runId ??
    track.latestProviderStreamingOwnerRunId ??
    track.deliveredRunId
  );
}

function assertNoOverdueIdleFlush(
  track: ReplayStreamingTrack,
  nowMs: number,
  label: string,
  strict: boolean,
  allowExactDeadlineRace = false,
): void {
  assertNoPendingDeadlineIdleFlush(track, nowMs, label, false);
  if (
    track.finalized ||
    track.idleFlushClosed ||
    track.latestProviderStreamingText === null ||
    track.latestProviderStreamingText === track.deliveredText
  ) {
    return;
  }
  const idleDeadlineMs = track.latestProviderStreamingAtMs + PARAGRAPH_STREAMING_IDLE_FLUSH_MS;
  const message = `paragraph delivery missed expected idle_flush streaming artifact ${label}: ${JSON.stringify(track.latestProviderStreamingText)}`;
  // 기한과 같은 시각에 받은 입력은 같은 시각의 tick보다 먼저 처리될 수 있다.
  if (!strict) {
    assert.isAtMost(nowMs, idleDeadlineMs, message);
    return;
  }
  if (allowExactDeadlineRace && nowMs === idleDeadlineMs) {
    // Production streaming allows a provider event (or handoff) at the exact 800ms deadline
    // before the 800ms idle_flush tick runs, as long as that 800ms idle_flush tick still arrives.
    track.pendingDeadlineIdleFlushAtMs = idleDeadlineMs;
    track.pendingDeadlineIdleFlushText = track.latestProviderStreamingText;
    track.pendingDeadlineIdleFlushLabel = label;
    return;
  }
  assert.isBelow(nowMs, idleDeadlineMs, message);
}

function findTerminalSettlementEvidence(
  entry: Extract<ReplayStreamingTraceEntry, { readonly kind: "persisted" }>,
  artifact: StreamedReplayArtifact,
  track: ReplayStreamingTrack,
  batches: ReadonlyMap<
    number,
    ReadonlyArray<Extract<ReplayStreamingTraceEntry, { readonly kind: "persisted" }>>
  >,
  runStartWorktree: ReadonlyMap<string, WorktreeState>,
  currentThreadWorktree: ReadonlyMap<string, WorktreeState>,
  currentChildThreadOwner: ReadonlyMap<string, string>,
): ReadonlyArray<OrchestrationV2DomainEvent> | null {
  if (!track.hasOpenStreamingDelivery || entry.writeBatchId === undefined) return null;
  if (!hasConsistentPersistedEnvelope(artifact)) return null;
  if (artifact.threadId !== undefined) {
    const currentOwner = currentChildThreadOwner.get(artifact.threadId);
    if (currentOwner !== undefined && currentOwner !== artifact.runId) {
      return null;
    }
  }

  const batch = batches.get(entry.writeBatchId);
  if (batch === undefined) return null;

  const matchingRunUpdate =
    entry.event.runId === undefined
      ? undefined
      : batch.find(
          (candidate) =>
            candidate.event.type === "run.updated" &&
            candidate.event.payload.id === entry.event.runId,
        );
  const settlementRootNodeId =
    matchingRunUpdate !== undefined && matchingRunUpdate.event.type === "run.updated"
      ? (matchingRunUpdate.event.nodeId ?? null)
      : null;
  if (!matchesDeliveredIdentity(track.deliveredIdentity, artifact, settlementRootNodeId)) {
    return null;
  }

  if (matchingRunUpdate !== undefined && matchingRunUpdate.event.type === "run.updated") {
    const runStatus = matchingRunUpdate.event.payload.status;
    const isChildThreadTurnItem =
      artifact.kind === "turn_item" && entry.event.threadId !== matchingRunUpdate.event.threadId;

    if (isNonCompletedTerminalStatus(runStatus)) {
      if (artifact.kind === "message") {
        return entry.event.threadId === matchingRunUpdate.event.threadId &&
          artifact.text === track.deliveredText
          ? [matchingRunUpdate.event]
          : null;
      }
      if (artifact.status !== runStatus) return null;
      if (isChildThreadTurnItem) {
        return track.lastDeliveredProviderText !== null &&
          artifact.text === track.lastDeliveredProviderText
          ? [matchingRunUpdate.event]
          : null;
      }
      return artifact.text === track.deliveredText ? [matchingRunUpdate.event] : null;
    }

    // Workspace handoff completes the root run (`waiting` + completed attempt) while still
    // settling open run-owned child turn-items as `interrupted` with their latest snapshot.
    // Normal root completion also emits `waiting` + completed attempt, so require proof that
    // the root thread's worktreePath moved during this run.
    if (runStatus === "waiting" && isChildThreadTurnItem && artifact.status === "interrupted") {
      const matchingCompletedAttempt = batch.find(
        (candidate) =>
          candidate.event.type === "run-attempt.updated" &&
          candidate.event.runId === entry.event.runId &&
          candidate.event.payload.status === "completed",
      );
      const workspaceHandoffEvidence =
        entry.event.runId === undefined
          ? null
          : findWorkspaceHandoffEvidence(
              entry.event.runId,
              matchingRunUpdate.event.threadId,
              runStartWorktree,
              currentThreadWorktree,
            );
      if (
        matchingCompletedAttempt !== undefined &&
        workspaceHandoffEvidence !== null &&
        track.lastDeliveredProviderText !== null &&
        artifact.text === track.lastDeliveredProviderText
      ) {
        return [
          matchingRunUpdate.event,
          matchingCompletedAttempt.event,
          ...workspaceHandoffEvidence,
        ];
      }
    }

    return null;
  }

  if (
    artifact.kind !== "turn_item" ||
    !isNonCompletedTerminalStatus(artifact.status) ||
    entry.event.runId === undefined
  ) {
    return null;
  }
  const matchingSubagentSettlement = batch.find(
    (candidate) =>
      candidate.event.type === "subagent.updated" &&
      candidate.event.payload.status === artifact.status &&
      candidate.event.runId === entry.event.runId &&
      (candidate.event.payload.runId === null ||
        candidate.event.payload.runId === entry.event.runId) &&
      candidate.event.payload.childThreadId !== null &&
      candidate.event.payload.childThreadId === entry.event.threadId,
  );
  if (matchingSubagentSettlement === undefined) return null;
  return artifact.text === track.deliveredText ? [matchingSubagentSettlement.event] : null;
}

/**
 * Verifies replay streaming against the causal provider-to-storage timeline: rejects running
 * nodes, premature or dropped streaming/final writes, status/identity drift, and trace drift.
 */
export function assertReplayParagraphStreamingTrace(
  trace: ReadonlyArray<ReplayStreamingTraceEntry>,
  domainEvents?: ReadonlyArray<OrchestrationV2DomainEvent>,
  options?: ReplayParagraphStreamingTraceOptions,
) {
  const tracks = new Map<string, ReplayStreamingTrack>();
  const strict = options?.requireIdleFlushBeforeOverdue === true;
  const childTurnsContinue = new Map<string, boolean>();
  const busyByRun = new Map<
    string,
    Array<Extract<ReplayStreamingTraceEntry, { kind: "ingestion" }>>
  >();
  // 입력은 받은 순서대로 tick과 줄을 선다. 처리 중에는 타이머가 다시 걸리지 않는다.
  const logicalAtMs = (entry: ReplayStreamingTraceEntry) =>
    strict || entry.kind === "ingestion" || entry.kind === "consumer_closed"
      ? entry.atMs
      : (entry.receivedAtMs ?? entry.atMs);
  const busyThrough = (track: ReplayStreamingTrack, deadlineMs: number, nowMs: number) => {
    const runId = track.filterRunId ?? streamingRunId(track);
    const intervals = runId == null ? undefined : busyByRun.get(runId);
    return (intervals ?? []).some((busy) => busy.startedAtMs <= deadlineMs && nowMs <= busy.atMs);
  };
  const checkIdleDeadline = (
    track: ReplayStreamingTrack,
    nowMs: number,
    label: string,
    allowExactDeadlineRace = false,
  ) => {
    const deadlineMs = track.latestProviderStreamingAtMs + PARAGRAPH_STREAMING_IDLE_FLUSH_MS;
    if (!strict && busyThrough(track, deadlineMs, nowMs)) return;
    assertNoOverdueIdleFlush(track, nowMs, label, strict, allowExactDeadlineRace);
  };
  const batches = new Map<
    number,
    Array<Extract<ReplayStreamingTraceEntry, { readonly kind: "persisted" }>>
  >();
  for (const entry of trace) {
    if (entry.kind !== "persisted") continue;
    if (entry.writeBatchId !== undefined) {
      let batch = batches.get(entry.writeBatchId);
      if (batch === undefined) {
        batch = [];
        batches.set(entry.writeBatchId, batch);
      }
      batch.push(entry);
    }
  }
  const seenRunIdsSoFar = new Set<string>();
  const earlyChildOwnerByThread = new Map<string, string>();
  const earlyChildWrites: Array<EarlyChildWrite> = [];
  const failEarlyChildWrite = (write: EarlyChildWrite, reason: string): never => {
    if (write.streaming) {
      assert.fail(
        `paragraph delivery persisted streaming artifact ${write.label} with mismatched target identity: threadId=${JSON.stringify(write.threadId)} runId=${JSON.stringify(write.runId)} (${reason})`,
      );
    }
    assert.fail(
      `paragraph delivery must not persist premature or unconfirmed final artifact ${write.label}: child runId ${JSON.stringify(write.runId)} ${reason}`,
    );
  };
  const observeRunEventForEarlyChildWrites = (
    eventKind: "run.created" | "other_run" | "subagent_handoff",
    runId: string,
    childThreadId?: string,
  ) => {
    for (const write of earlyChildWrites) {
      if (eventKind === "run.created" && write.runId === runId) {
        failEarlyChildWrite(write, "appeared before run.created");
      }
      if (
        eventKind === "subagent_handoff" &&
        write.runId === runId &&
        write.threadId === childThreadId &&
        write.seenOtherRunBeforeOwn
      ) {
        failEarlyChildWrite(write, "was only adopted after another run");
      }
      if (write.runId === runId && !write.seenOtherRunBeforeOwn) {
        write.confirmedByRunEvent = true;
      } else if (write.runId !== runId && !write.confirmedByRunEvent) {
        write.seenOtherRunBeforeOwn = true;
      }
    }
  };
  const currentChildThreadOwner = new Map<string, string>();
  const currentChildThreadOwnerEvent = new Map<string, OrchestrationV2DomainEvent>();
  const linkedChildThreadsByRun = new Map<string, Set<string>>();
  const linkChildThreadToRun = (runId: string, childThreadId: string) => {
    let linked = linkedChildThreadsByRun.get(runId);
    if (linked === undefined) {
      linked = new Set<string>();
      linkedChildThreadsByRun.set(runId, linked);
    }
    linked.add(childThreadId);
  };
  const currentThreadWorktree = new Map<string, WorktreeState>();
  const runStartWorktree = new Map<string, WorktreeState>();
  const settledRootRunThreads = new Map<string, string>();
  const settledRootRunEvents = new Map<string, OrchestrationV2DomainEvent>();
  const settledRunsRequiringChildSettlement = new Map<
    string,
    SettledRunChildSettlementRequirement
  >();
  const pendingImmediateBatchSettlements = new Map<string, SettledRunChildSettlementRequirement>();
  let activeImmediateSettlementBatchId: number | undefined;
  const requiredSettlementEvidence = new Map<string, OrchestrationV2DomainEvent>();
  const requiredControlEvidence = new Map<string, OrchestrationV2DomainEvent>();
  const childThreadRoutes = new Map<string, OrchestrationV2DomainEvent>();
  const childLinkEventsInTraceById = new Map<string, OrchestrationV2DomainEvent>();
  const persistedInTrace: Array<OrchestrationV2DomainEvent> = [];
  let maxTraceAtMs = Number.NEGATIVE_INFINITY;
  const maxAtMsByRun = new Map<string, number>();
  const recordRunTime = (runId: string | null | undefined, atMs: number) => {
    if (runId === null || runId === undefined) return;
    const previous = maxAtMsByRun.get(runId);
    if (previous === undefined || atMs > previous) {
      maxAtMsByRun.set(runId, atMs);
    }
  };
  const trackFor = (key: string, kind: "message" | "turn_item"): ReplayStreamingTrack => {
    let track = tracks.get(key);
    if (track === undefined) {
      track = {
        kind,
        filterRunId: undefined,
        latestProviderStreamingText: null,
        latestProviderStreamingAtMs: Number.NEGATIVE_INFINITY,
        latestProviderStreamingIdentity: null,
        latestProviderStreamingOwnerRunId: null,
        idleFlushAtMsSinceLatestProvider: null,
        pendingDeadlineIdleFlushAtMs: null,
        pendingDeadlineIdleFlushText: null,
        pendingDeadlineIdleFlushLabel: null,
        idleFlushClosed: false,
        expectedStreamingDelivery: null,
        pendingProviderFinal: null,
        deliveredText: "",
        deliveredAtMs: Number.NEGATIVE_INFINITY,
        deliveredThreadId: undefined,
        deliveredRunId: undefined,
        deliveredIdentity: null,
        lastDeliveredProviderText: null,
        hasOpenStreamingDelivery: false,
        finalized: false,
      };
      tracks.set(key, track);
    }
    return track;
  };
  const assertRequiredChildSettlements = (
    requirements: ReadonlyMap<string, SettledRunChildSettlementRequirement>,
  ) => {
    for (const [key, track] of tracks) {
      if (track.kind !== "turn_item" || !track.hasOpenStreamingDelivery || track.finalized) {
        continue;
      }
      const ownerRunId = track.deliveredRunId;
      if (ownerRunId === null || ownerRunId === undefined) continue;
      const requirement = requirements.get(ownerRunId);
      if (requirement === undefined) continue;
      if (
        track.deliveredThreadId === undefined ||
        track.deliveredThreadId === requirement.rootThreadId
      ) {
        continue;
      }
      // RunExecutionService.cascadeTerminalizeRunOwnedSubagents settles only child threads
      // linked to a run-owned subagent; unlinked child threads legitimately remain running.
      if (!linkedChildThreadsByRun.get(ownerRunId)?.has(track.deliveredThreadId)) continue;
      const currentOwner = currentChildThreadOwner.get(track.deliveredThreadId);
      if (currentOwner !== undefined && currentOwner !== ownerRunId) continue;
      assert.fail(
        `paragraph delivery dropped terminal settlement for child turn-item ${key} on ${requirement.reason} run ${ownerRunId}`,
      );
    }
  };

  for (const entry of trace) {
    const currentBatchId = entry.kind === "persisted" ? entry.writeBatchId : undefined;
    if (
      pendingImmediateBatchSettlements.size > 0 &&
      (currentBatchId === undefined || currentBatchId !== activeImmediateSettlementBatchId)
    ) {
      assertRequiredChildSettlements(pendingImmediateBatchSettlements);
      pendingImmediateBatchSettlements.clear();
      activeImmediateSettlementBatchId = undefined;
    }
    const atMs = logicalAtMs(entry);
    maxTraceAtMs = Math.max(maxTraceAtMs, atMs);

    if (entry.kind === "ingestion") {
      if (entry.childTurnsContinue !== undefined) {
        childTurnsContinue.set(entry.runId, entry.childTurnsContinue);
      }
      if (entry.atMs > entry.startedAtMs) {
        let busy = busyByRun.get(entry.runId);
        if (busy === undefined) {
          busy = [];
          busyByRun.set(entry.runId, busy);
        }
        busy.push(entry);
      }
      continue;
    }
    if (entry.kind === "consumer_closed") {
      // 소비가 끝난 run의 필터에는 tick이 다시 오지 않는다. 그 뒤 같은 run id로 남는 기록
      // (CheckpointCaptureService 등)은 기한을 다시 열지 않으므로, 닫힌 시각까지만 따진다.
      // tick의 쓰기는 소비 안에서 끝나므로, 닫힐 때 남은 전달은 버려진 것이다.
      for (const [key, track] of tracks) {
        if ((track.filterRunId ?? streamingRunId(track)) !== entry.runId) continue;
        assert.isNull(
          track.expectedStreamingDelivery,
          `paragraph delivery dropped expected ${track.expectedStreamingDelivery?.reason} streaming artifact ${key}: ${JSON.stringify(track.expectedStreamingDelivery?.text)}`,
        );
        checkIdleDeadline(track, atMs, key);
        track.idleFlushClosed = true;
      }
      continue;
    }
    if (entry.kind === "idle_flush") {
      for (const [key, track] of tracks) {
        // run마다 필터와 타이머가 따로 있다.
        if (
          entry.runId !== undefined &&
          track.filterRunId !== undefined &&
          track.filterRunId !== entry.runId
        ) {
          continue;
        }
        assert.isNull(
          track.expectedStreamingDelivery,
          `paragraph delivery dropped expected ${track.expectedStreamingDelivery?.reason} streaming artifact ${key}: ${JSON.stringify(track.expectedStreamingDelivery?.text)}`,
        );
        if (track.pendingDeadlineIdleFlushAtMs !== null) {
          if (entry.atMs === track.pendingDeadlineIdleFlushAtMs) {
            track.pendingDeadlineIdleFlushAtMs = null;
            track.pendingDeadlineIdleFlushText = null;
            track.pendingDeadlineIdleFlushLabel = null;
          } else if (entry.atMs > track.pendingDeadlineIdleFlushAtMs) {
            assert.fail(
              `paragraph delivery missed expected idle_flush streaming artifact ${track.pendingDeadlineIdleFlushLabel ?? key}: ${JSON.stringify(track.pendingDeadlineIdleFlushText)}`,
            );
          }
        }
        if (
          track.latestProviderStreamingText === null ||
          track.finalized ||
          track.idleFlushClosed
        ) {
          continue;
        }
        const providerIdentity = track.latestProviderStreamingIdentity;
        const isSettledRootThread =
          providerIdentity?.runId != null &&
          settledRootRunThreads.get(providerIdentity.runId) === providerIdentity.threadId;
        // runId를 명시한 출력은 스레드 인계와 무관하게 그 실행으로 라우팅된다.
        const routedThreadId =
          providerIdentity?.runId == null ? providerIdentity?.threadId : undefined;
        const currentChildOwner =
          routedThreadId === undefined ? undefined : currentChildThreadOwner.get(routedThreadId);
        const bufferedOwner = streamingRunId(track);
        const isHandedOffChildThread =
          currentChildOwner !== undefined &&
          bufferedOwner != null &&
          currentChildOwner !== bufferedOwner;
        if (isSettledRootThread) {
          const settledEvent = settledRootRunEvents.get(providerIdentity.runId!);
          if (settledEvent !== undefined) {
            requiredControlEvidence.set(settledEvent.id, settledEvent);
          }
          continue;
        }
        if (isHandedOffChildThread && routedThreadId !== undefined) {
          const handoffEvent = currentChildThreadOwnerEvent.get(routedThreadId);
          if (handoffEvent !== undefined) {
            requiredControlEvidence.set(handoffEvent.id, handoffEvent);
          }
          continue;
        }
        track.idleFlushAtMsSinceLatestProvider = entry.atMs;
        const idleDeadlineMs =
          track.latestProviderStreamingAtMs + PARAGRAPH_STREAMING_IDLE_FLUSH_MS;
        if (
          entry.atMs >= idleDeadlineMs &&
          track.latestProviderStreamingText !== track.deliveredText
        ) {
          track.expectedStreamingDelivery = {
            text: track.latestProviderStreamingText,
            reason: "idle_flush",
          };
        }
      }
      continue;
    }
    if (entry.kind === "provider") {
      const artifact = providerStreamedArtifact(entry.event);
      if (artifact === null) continue;
      const track = trackFor(artifact.key, artifact.kind);
      assert.isNull(
        track.expectedStreamingDelivery,
        `paragraph delivery dropped expected ${track.expectedStreamingDelivery?.reason} streaming artifact ${artifact.label}: ${JSON.stringify(track.expectedStreamingDelivery?.text)}`,
      );
      assert.isNull(
        track.pendingProviderFinal,
        `paragraph delivery dropped accepted provider final artifact ${artifact.label} before subsequent provider event: ${JSON.stringify(track.pendingProviderFinal?.text)}`,
      );
      if (
        entry.runId !== undefined &&
        track.filterRunId !== undefined &&
        track.filterRunId !== entry.runId
      ) {
        // 넘겨준 run의 필터도 그 run이 마지막으로 움직인 시각까지는 유휴 tick을 지켰어야 한다.
        checkIdleDeadline(track, maxAtMsByRun.get(track.filterRunId)!, artifact.label);
        // 항목을 넘겨받은 run의 필터는 이전 run의 전달 이력 없이 시작한다.
        track.latestProviderStreamingText = null;
        track.latestProviderStreamingAtMs = Number.NEGATIVE_INFINITY;
        track.latestProviderStreamingIdentity = null;
        track.latestProviderStreamingOwnerRunId = null;
        track.idleFlushAtMsSinceLatestProvider = null;
        track.pendingDeadlineIdleFlushAtMs = null;
        track.pendingDeadlineIdleFlushText = null;
        track.pendingDeadlineIdleFlushLabel = null;
        track.hasOpenStreamingDelivery = false;
        track.deliveredIdentity = null;
        track.lastDeliveredProviderText = null;
        track.deliveredThreadId = undefined;
        track.deliveredRunId = undefined;
        track.deliveredAtMs = Number.NEGATIVE_INFINITY;
        track.deliveredText = "";
      } else {
        checkIdleDeadline(track, atMs, artifact.label, true);
      }
      if (entry.runId !== undefined) track.filterRunId = entry.runId;
      const providerOwnerRunId =
        artifact.runId !== null && artifact.runId !== undefined
          ? artifact.runId
          : ((artifact.threadId === undefined
              ? undefined
              : currentChildThreadOwner.get(artifact.threadId)) ??
            track.deliveredRunId ??
            (artifact.threadId === undefined
              ? undefined
              : childThreadRoutes.get(artifact.threadId)?.runId) ??
            entry.runId ??
            null);
      recordRunTime(entry.runId ?? providerOwnerRunId, atMs);
      const identity: ProviderArtifactIdentity = {
        threadId: artifact.threadId,
        runId: artifact.runId,
        payloadNodeId: artifact.payloadNodeId,
        providerThreadId: artifact.providerThreadId,
        providerTurnId: artifact.providerTurnId,
        messageId: artifact.messageId,
        status: artifact.status,
      };
      if (!artifact.streaming) {
        track.pendingProviderFinal = { ...identity, text: artifact.text };
        track.latestProviderStreamingText = null;
        track.latestProviderStreamingIdentity = null;
        track.latestProviderStreamingOwnerRunId = null;
        track.idleFlushAtMsSinceLatestProvider = null;
        continue;
      }
      track.latestProviderStreamingText = artifact.text;
      track.latestProviderStreamingAtMs = entry.atMs;
      track.latestProviderStreamingIdentity = identity;
      track.latestProviderStreamingOwnerRunId = providerOwnerRunId;
      track.idleFlushAtMsSinceLatestProvider = null;
      if (
        !(artifact.runId != null && settledRootRunThreads.get(artifact.runId) === artifact.threadId)
      ) {
        track.idleFlushClosed = false;
      }
      const throttleElapsed =
        track.deliveredAtMs === Number.NEGATIVE_INFINITY ||
        entry.atMs - track.deliveredAtMs >= PARAGRAPH_STREAMING_THROTTLE_MS;
      const readyAtBoundary = splitBufferedAssistantText(artifact.text).ready;
      if (
        throttleElapsed &&
        readyAtBoundary.length > 0 &&
        !track.deliveredText.startsWith(readyAtBoundary)
      ) {
        track.expectedStreamingDelivery = {
          text: readyAtBoundary,
          reason: "paragraph_boundary",
        };
      }
      continue;
    }

    recordRunTime(
      entry.event.runId ??
        (entry.event.type === "run.created" || entry.event.type === "run.updated"
          ? entry.event.payload.id
          : entry.event.type === "subagent.updated"
            ? entry.event.payload.runId
            : undefined),
      atMs,
    );

    if (isChildLinkPersistedEvent(entry.event)) {
      childLinkEventsInTraceById.set(entry.event.id, entry.event);
    }

    // app_thread.created를 저장한 실행이 자식 출력을 받는다. 라우팅일 뿐 정산 소유권은 아니다.
    if (
      entry.event.type === "thread.created" &&
      entry.event.runId !== undefined &&
      entry.event.payload.lineage.relationshipToParent === "subagent"
    ) {
      childThreadRoutes.set(entry.event.threadId, entry.event);
      requiredControlEvidence.set(entry.event.id, entry.event);
    }

    if (
      (entry.event.type === "thread.created" || entry.event.type === "thread.metadata-updated") &&
      "worktreePath" in entry.event.payload &&
      entry.event.payload.worktreePath !== undefined
    ) {
      currentThreadWorktree.set(entry.event.threadId, {
        worktreePath: entry.event.payload.worktreePath,
        event: entry.event,
      });
    } else if (entry.event.type === "run.created") {
      seenRunIdsSoFar.add(entry.event.payload.id);
      observeRunEventForEarlyChildWrites("run.created", entry.event.payload.id);
      const threadWorktree = currentThreadWorktree.get(entry.event.threadId);
      if (threadWorktree !== undefined && !runStartWorktree.has(entry.event.payload.id)) {
        runStartWorktree.set(entry.event.payload.id, threadWorktree);
      }
    } else if (entry.event.type === "run-attempt.created") {
      const attemptRunId = entry.event.runId ?? entry.event.payload.runId;
      if (attemptRunId !== undefined) {
        seenRunIdsSoFar.add(attemptRunId);
        observeRunEventForEarlyChildWrites("other_run", attemptRunId);
        const threadWorktree = currentThreadWorktree.get(entry.event.threadId);
        if (threadWorktree !== undefined) {
          runStartWorktree.set(attemptRunId, threadWorktree);
        }
      }
    } else if (entry.event.type === "run-attempt.updated") {
      const attemptRunId = entry.event.runId ?? entry.event.payload.runId;
      if (attemptRunId !== undefined) {
        seenRunIdsSoFar.add(attemptRunId);
        observeRunEventForEarlyChildWrites("other_run", attemptRunId);
        if (entry.event.payload.status === "running") {
          const threadWorktree = currentThreadWorktree.get(entry.event.threadId);
          if (threadWorktree !== undefined) {
            runStartWorktree.set(attemptRunId, threadWorktree);
          }
        }
      }
    } else if (entry.event.type === "subagent.updated") {
      const ownerRunId = entry.event.runId ?? entry.event.payload.runId;
      if (ownerRunId !== null && ownerRunId !== undefined) {
        seenRunIdsSoFar.add(ownerRunId);
        const threadWorktree = currentThreadWorktree.get(entry.event.threadId);
        if (threadWorktree !== undefined && !runStartWorktree.has(ownerRunId)) {
          runStartWorktree.set(ownerRunId, threadWorktree);
        }
        const childThreadId = entry.event.payload.childThreadId;
        const isAppOwned = entry.event.payload.origin === "app_owned";
        if (!isAppOwned && childThreadId !== null) {
          observeRunEventForEarlyChildWrites("subagent_handoff", ownerRunId, childThreadId);
          const previousOwner = currentChildThreadOwner.get(childThreadId);
          const previousOwnerEvent = currentChildThreadOwnerEvent.get(childThreadId);
          let detachedByHandoff = false;
          for (const [key, track] of tracks) {
            if (track.finalized) continue;
            const identity = track.latestProviderStreamingIdentity;
            const trackThreadId = identity?.threadId ?? track.deliveredThreadId;
            if (trackThreadId !== childThreadId) {
              continue;
            }
            const trackOwner = track.filterRunId ?? streamingRunId(track) ?? previousOwner;
            if (trackOwner !== undefined && trackOwner !== null && trackOwner !== ownerRunId) {
              // The child moved to another run; the prior run detaches its open streaming state,
              // drops held text on its next idle_flush, and loses settlement eligibility, while the
              // new run starts with its own independent streaming filter clock.
              assert.isNull(
                track.expectedStreamingDelivery,
                `paragraph delivery dropped expected ${track.expectedStreamingDelivery?.reason} streaming artifact ${key}: ${JSON.stringify(track.expectedStreamingDelivery?.text)}`,
              );
              assert.isNull(
                track.pendingProviderFinal,
                `paragraph delivery dropped accepted provider final artifact ${key} before child handoff: ${JSON.stringify(track.pendingProviderFinal?.text)}`,
              );
              // 명시한 runId로는 인계 뒤에도 이전 실행이 스트리밍할 수 있다. 정산은 현재 소유자만 한다.
              if (identity?.runId != null) continue;
              checkIdleDeadline(track, atMs, key, true);
              track.latestProviderStreamingText = null;
              track.latestProviderStreamingAtMs = Number.NEGATIVE_INFINITY;
              track.latestProviderStreamingIdentity = null;
              track.latestProviderStreamingOwnerRunId = null;
              track.idleFlushAtMsSinceLatestProvider = null;
              track.hasOpenStreamingDelivery = false;
              track.deliveredIdentity = null;
              track.lastDeliveredProviderText = null;
              track.deliveredRunId = undefined;
              track.deliveredAtMs = Number.NEGATIVE_INFINITY;
              track.deliveredText = "";
              detachedByHandoff = true;
            } else if (identity !== null && track.latestProviderStreamingOwnerRunId === null) {
              track.latestProviderStreamingOwnerRunId = ownerRunId;
            }
          }
          requiredControlEvidence.set(entry.event.id, entry.event);
          if (detachedByHandoff || (previousOwner !== undefined && previousOwner !== ownerRunId)) {
            if (previousOwnerEvent !== undefined) {
              requiredControlEvidence.set(previousOwnerEvent.id, previousOwnerEvent);
            }
            for (const [linkedRunId, linkedChildren] of linkedChildThreadsByRun) {
              if (linkedRunId !== ownerRunId) {
                linkedChildren.delete(childThreadId);
              }
            }
          }
          linkChildThreadToRun(ownerRunId, childThreadId);
          currentChildThreadOwner.set(childThreadId, ownerRunId);
          currentChildThreadOwnerEvent.set(childThreadId, entry.event);
        } else {
          observeRunEventForEarlyChildWrites("other_run", ownerRunId);
          // Matches RunExecutionService.ts:1465-1473: root-run-owned app_owned subagents
          // still link their childThreadId for terminal settlement on root interruption.
          if (childThreadId !== null && entry.event.payload.runId === ownerRunId) {
            requiredControlEvidence.set(entry.event.id, entry.event);
            linkChildThreadToRun(ownerRunId, childThreadId);
          }
        }
      }
    } else if (
      entry.event.type === "turn-item.updated" &&
      entry.event.payload.type === "subagent"
    ) {
      const ownerRunId = entry.event.payload.runId;
      if (ownerRunId !== null) {
        seenRunIdsSoFar.add(ownerRunId);
        observeRunEventForEarlyChildWrites("other_run", ownerRunId);
        const childThreadId = entry.event.payload.childThreadId;
        if (childThreadId !== null) {
          linkChildThreadToRun(ownerRunId, childThreadId);
          if (currentChildThreadOwner.get(childThreadId) === undefined) {
            currentChildThreadOwner.set(childThreadId, ownerRunId);
            currentChildThreadOwnerEvent.set(childThreadId, entry.event);
            requiredControlEvidence.set(entry.event.id, entry.event);
          }
          for (const track of tracks.values()) {
            if (
              !track.finalized &&
              track.latestProviderStreamingIdentity?.threadId === childThreadId &&
              track.latestProviderStreamingOwnerRunId === null
            ) {
              track.latestProviderStreamingOwnerRunId = ownerRunId;
            }
          }
        }
      }
    } else if (entry.event.type === "run.updated") {
      const runId = entry.event.payload.id;
      const runStatus = entry.event.payload.status;
      const rootThreadId = entry.event.threadId;
      seenRunIdsSoFar.add(runId);
      observeRunEventForEarlyChildWrites("other_run", runId);
      if (runStatus === "starting" || runStatus === "running") {
        const threadWorktree = currentThreadWorktree.get(rootThreadId);
        if (threadWorktree !== undefined) {
          runStartWorktree.set(runId, threadWorktree);
        }
      } else if (isSettledRunStatus(runStatus)) {
        const matchingCompletedAttempt =
          runStatus === "waiting" && entry.writeBatchId !== undefined
            ? batches
                .get(entry.writeBatchId)
                ?.find(
                  (candidate) =>
                    candidate.event.type === "run-attempt.updated" &&
                    candidate.event.runId === runId &&
                    candidate.event.payload.status === "completed",
                )
            : undefined;
        const workspaceHandoffEvidence =
          matchingCompletedAttempt === undefined
            ? null
            : findWorkspaceHandoffEvidence(
                runId,
                rootThreadId,
                runStartWorktree,
                currentThreadWorktree,
              );
        const isWorkspaceHandoff = workspaceHandoffEvidence !== null;
        const closesRunIdleFlush =
          isWorkspaceHandoff ||
          runStatus === "interrupted" ||
          runStatus === "cancelled" ||
          // 루트 턴 없이 끝난 실패(스트림 오류·EOF)도 자식 계속 실행을 알리지 않았다.
          (runStatus === "failed" && childTurnsContinue.get(runId) !== true);
        let closedHeldIdleFlush = false;
        for (const [key, track] of tracks) {
          if (track.finalized) continue;
          const identity = track.latestProviderStreamingIdentity;
          const trackThreadId = identity?.threadId ?? track.deliveredThreadId;
          const trackRunId = track.filterRunId ?? streamingRunId(track);
          const isThisRootTrack = trackRunId === runId && trackThreadId === rootThreadId;
          const currentChildOwner =
            trackThreadId === undefined ? undefined : currentChildThreadOwner.get(trackThreadId);
          // 인계된 자식이라도 runId를 명시한 출력은 이 run의 필터에 남아 있다.
          const heldByThisRun =
            track.filterRunId !== undefined
              ? track.filterRunId === runId
              : trackRunId === runId &&
                (currentChildOwner === undefined ||
                  currentChildOwner === runId ||
                  identity?.runId === runId);
          const isOwnedChildOfThisRun =
            trackThreadId !== undefined && trackThreadId !== rootThreadId && heldByThisRun;
          if (isThisRootTrack || (closesRunIdleFlush && isOwnedChildOfThisRun)) {
            assert.isNull(
              track.expectedStreamingDelivery,
              `paragraph delivery dropped expected ${track.expectedStreamingDelivery?.reason} streaming artifact ${key}: ${JSON.stringify(track.expectedStreamingDelivery?.text)}`,
            );
            checkIdleDeadline(track, atMs, key);
            if (
              track.latestProviderStreamingText !== null &&
              track.latestProviderStreamingText !== track.deliveredText
            ) {
              closedHeldIdleFlush = true;
            }
            track.idleFlushClosed = true;
          }
        }
        if (closedHeldIdleFlush) {
          requiredControlEvidence.set(entry.event.id, entry.event);
          if (isWorkspaceHandoff && matchingCompletedAttempt !== undefined) {
            requiredControlEvidence.set(
              matchingCompletedAttempt.event.id,
              matchingCompletedAttempt.event,
            );
            for (const evidence of workspaceHandoffEvidence) {
              requiredControlEvidence.set(evidence.id, evidence);
            }
          }
        }
        settledRootRunThreads.set(runId, rootThreadId);
        settledRootRunEvents.set(runId, entry.event);
        const continues = runStatus === "failed" && childTurnsContinue.get(runId) === true;
        if ((isNonCompletedTerminalStatus(runStatus) && !continues) || isWorkspaceHandoff) {
          const requirement: SettledRunChildSettlementRequirement = {
            rootThreadId,
            reason: isWorkspaceHandoff ? "workspace_handoff" : runStatus,
            writeBatchId: entry.writeBatchId,
            immediateBatchOnly: isWorkspaceHandoff || runStatus !== "failed",
          };
          settledRunsRequiringChildSettlement.set(runId, requirement);
          if (requirement.immediateBatchOnly && entry.writeBatchId !== undefined) {
            pendingImmediateBatchSettlements.set(runId, requirement);
            activeImmediateSettlementBatchId = entry.writeBatchId;
          }
        }
      }
    }

    if (isStreamingRelevantPersistedEvent(entry.event)) {
      persistedInTrace.push(entry.event);
    }
    assert.isFalse(
      isRunningAssistantMessageNode(entry.event),
      "paragraph delivery must not persist running assistant message nodes",
    );
    const artifact = persistedStreamedArtifact(entry.event);
    if (artifact === null) continue;
    if (
      entry.event.runId !== undefined &&
      currentThreadWorktree.has(entry.event.threadId) &&
      !runStartWorktree.has(entry.event.runId)
    ) {
      runStartWorktree.set(entry.event.runId, currentThreadWorktree.get(entry.event.threadId)!);
    }
    const track = trackFor(artifact.key, artifact.kind);
    if (!artifact.streaming) {
      const allowedByProviderFinal =
        track.pendingProviderFinal !== null &&
        artifact.text === track.pendingProviderFinal.text &&
        matchesProviderIdentity(
          track.pendingProviderFinal,
          artifact,
          track,
          seenRunIdsSoFar,
          currentChildThreadOwner,
          earlyChildOwnerByThread,
        ) &&
        matchesTurnItemStatus(track.pendingProviderFinal.status, artifact, false);
      const settlementEvidence = allowedByProviderFinal
        ? null
        : findTerminalSettlementEvidence(
            entry,
            artifact,
            track,
            batches,
            runStartWorktree,
            currentThreadWorktree,
            currentChildThreadOwner,
          );
      const allowedByTerminalSettlement = settlementEvidence !== null;
      assert.isTrue(
        allowedByProviderFinal || allowedByTerminalSettlement,
        `paragraph delivery must not persist premature or unconfirmed final artifact ${artifact.label}: persisted=${JSON.stringify(artifact.text)} providerFinal=${JSON.stringify(track.pendingProviderFinal?.text ?? null)}`,
      );
      if (allowedByProviderFinal) {
        if (
          track.pendingProviderFinal?.runId === null &&
          seenRunIdsSoFar.size === 0 &&
          artifact.threadId !== undefined &&
          currentChildThreadOwner.get(artifact.threadId) === undefined &&
          artifact.runId !== null &&
          artifact.runId !== undefined
        ) {
          earlyChildOwnerByThread.set(artifact.threadId, artifact.runId);
          earlyChildWrites.push({
            runId: artifact.runId,
            threadId: artifact.threadId,
            label: artifact.label,
            streaming: false,
            confirmedByRunEvent: false,
            seenOtherRunBeforeOwn: false,
          });
        }
        track.pendingProviderFinal = null;
      } else if (settlementEvidence !== null) {
        assert.isNull(
          track.expectedStreamingDelivery,
          `paragraph delivery dropped expected ${track.expectedStreamingDelivery?.reason} streaming artifact ${artifact.label} before terminal settlement: ${JSON.stringify(track.expectedStreamingDelivery?.text)}`,
        );
        checkIdleDeadline(track, atMs, artifact.label);
        for (const evidence of settlementEvidence) {
          requiredSettlementEvidence.set(evidence.id, evidence);
        }
      }
      track.finalized = true;
      track.hasOpenStreamingDelivery = false;
      track.expectedStreamingDelivery = null;
      track.latestProviderStreamingText = null;
      track.latestProviderStreamingIdentity = null;
      track.latestProviderStreamingOwnerRunId = null;
      track.idleFlushAtMsSinceLatestProvider = null;
      track.lastDeliveredProviderText = null;
      track.deliveredText = artifact.text;
      track.deliveredAtMs = entry.atMs;
      track.deliveredThreadId = artifact.threadId;
      track.deliveredRunId = artifact.runId;
      track.deliveredIdentity = {
        threadId: artifact.threadId,
        runId: artifact.runId,
        payloadRunId: artifact.payloadRunId,
        payloadNodeId: artifact.payloadNodeId,
        envelopeNodeId: artifact.envelopeNodeId,
        providerThreadId: artifact.providerThreadId,
        providerTurnId: artifact.providerTurnId,
        messageId: artifact.messageId,
      };
      continue;
    }

    assert.isFalse(
      track.finalized,
      `paragraph delivery must not reopen finalized artifact ${artifact.label} with streaming text ${JSON.stringify(artifact.text)}`,
    );
    assert.isNotNull(
      track.latestProviderStreamingText,
      `paragraph delivery persisted streaming artifact ${artifact.label} without prior provider streaming input: ${JSON.stringify(artifact.text)}`,
    );
    assert.isNotNull(track.latestProviderStreamingIdentity);
    assert.isTrue(
      matchesProviderIdentity(
        track.latestProviderStreamingIdentity,
        artifact,
        track,
        seenRunIdsSoFar,
        currentChildThreadOwner,
        earlyChildOwnerByThread,
      ),
      `paragraph delivery persisted streaming artifact ${artifact.label} with mismatched target identity: threadId=${JSON.stringify(artifact.threadId)} runId=${JSON.stringify(artifact.runId)}`,
    );
    assert.isTrue(
      matchesTurnItemStatus(track.latestProviderStreamingIdentity.status, artifact, true),
      `paragraph delivery persisted streaming artifact ${artifact.label} with invalid status ${JSON.stringify(artifact.status)}`,
    );
    assert.notEqual(
      artifact.text,
      track.deliveredText,
      `paragraph delivery must not persist duplicate streaming artifact ${artifact.label}: ${JSON.stringify(artifact.text)}`,
    );

    const latestProviderText = track.latestProviderStreamingText;
    const readyAtBoundary = splitBufferedAssistantText(latestProviderText).ready;
    // Measure the 400ms throttle and 800ms idle flush against the filter decision clock
    // (provider ingestion or idle_flush tick), not EventSink's persisted occurredAt, so
    // persistence lag or wall-clock skew (RunExecutionService clamping Math.max(now, wokeAt))
    // cannot cause false failures.
    const throttleElapsed =
      track.deliveredAtMs === Number.NEGATIVE_INFINITY ||
      track.latestProviderStreamingAtMs - track.deliveredAtMs >= PARAGRAPH_STREAMING_THROTTLE_MS;
    const allowedAtBoundary =
      throttleElapsed &&
      readyAtBoundary.length > 0 &&
      !track.deliveredText.startsWith(readyAtBoundary) &&
      artifact.text === readyAtBoundary;
    const idleDeadlineMs = track.latestProviderStreamingAtMs + PARAGRAPH_STREAMING_IDLE_FLUSH_MS;
    const idleTimerSatisfied =
      track.idleFlushAtMsSinceLatestProvider !== null &&
      track.idleFlushAtMsSinceLatestProvider >= idleDeadlineMs;
    const allowedByIdleFlush =
      idleTimerSatisfied &&
      artifact.text === latestProviderText &&
      latestProviderText !== track.deliveredText;

    assert.isTrue(
      allowedAtBoundary || allowedByIdleFlush,
      `paragraph delivery must not persist premature or unexpected streaming artifact ${artifact.label}: persisted=${JSON.stringify(artifact.text)} provider=${JSON.stringify(latestProviderText)} elapsedMs=${entry.atMs - track.latestProviderStreamingAtMs}`,
    );
    if (
      track.latestProviderStreamingIdentity.runId === null &&
      seenRunIdsSoFar.size === 0 &&
      artifact.threadId !== undefined &&
      currentChildThreadOwner.get(artifact.threadId) === undefined &&
      artifact.runId !== null &&
      artifact.runId !== undefined
    ) {
      earlyChildOwnerByThread.set(artifact.threadId, artifact.runId);
      earlyChildWrites.push({
        runId: artifact.runId,
        threadId: artifact.threadId,
        label: artifact.label,
        streaming: true,
        confirmedByRunEvent: false,
        seenOtherRunBeforeOwn: false,
      });
    }
    track.deliveredText = artifact.text;
    track.deliveredAtMs = allowedAtBoundary
      ? track.latestProviderStreamingAtMs
      : track.idleFlushAtMsSinceLatestProvider!;
    track.deliveredThreadId = artifact.threadId;
    track.deliveredRunId = artifact.runId;
    track.deliveredIdentity = {
      threadId: artifact.threadId,
      runId: artifact.runId,
      payloadRunId: artifact.payloadRunId,
      payloadNodeId: artifact.payloadNodeId,
      envelopeNodeId: artifact.envelopeNodeId,
      providerThreadId: artifact.providerThreadId,
      providerTurnId: artifact.providerTurnId,
      messageId: artifact.messageId,
    };
    if (track.latestProviderStreamingOwnerRunId === null && artifact.runId != null) {
      track.latestProviderStreamingOwnerRunId = artifact.runId;
    }
    track.lastDeliveredProviderText = latestProviderText;
    track.expectedStreamingDelivery = null;
    track.hasOpenStreamingDelivery = true;
  }

  if (pendingImmediateBatchSettlements.size > 0) {
    assertRequiredChildSettlements(pendingImmediateBatchSettlements);
    pendingImmediateBatchSettlements.clear();
  }

  for (const [key, track] of tracks) {
    assert.isNull(
      track.expectedStreamingDelivery,
      `paragraph delivery dropped expected ${track.expectedStreamingDelivery?.reason} streaming artifact ${key}: ${JSON.stringify(track.expectedStreamingDelivery?.text)}`,
    );
    assert.isNull(
      track.pendingProviderFinal,
      `paragraph delivery dropped accepted provider final artifact ${key}: ${JSON.stringify(track.pendingProviderFinal?.text)}`,
    );
    const trackRunId = track.filterRunId ?? streamingRunId(track);
    const effectiveEndAtMs =
      trackRunId !== null && trackRunId !== undefined
        ? (maxAtMsByRun.get(trackRunId) ?? maxTraceAtMs)
        : maxTraceAtMs;
    assertNoPendingDeadlineIdleFlush(track, effectiveEndAtMs, key, true);
    checkIdleDeadline(track, effectiveEndAtMs, key);
  }
  assertRequiredChildSettlements(settledRunsRequiringChildSettlement);

  if (domainEvents !== undefined) {
    const persistedInDomainEvents: Array<OrchestrationV2DomainEvent> = [];
    const childLinkEventsInDomainEvents: Array<OrchestrationV2DomainEvent> = [];
    const domainEventById = new Map<string, OrchestrationV2DomainEvent>();
    for (const event of domainEvents) {
      domainEventById.set(event.id, event);
      assert.isFalse(
        isRunningAssistantMessageNode(event),
        "paragraph delivery must not persist running assistant message nodes",
      );
      if (isStreamingRelevantPersistedEvent(event)) {
        persistedInDomainEvents.push(event);
      }
      if (isChildLinkPersistedEvent(event)) {
        childLinkEventsInDomainEvents.push(event);
      }
    }
    assert.deepEqual(
      persistedInDomainEvents,
      persistedInTrace,
      "persisted streaming domain events must match the verified replay streaming trace in content and order",
    );
    for (const evidence of requiredSettlementEvidence.values()) {
      const storedEvidence = domainEventById.get(evidence.id);
      assert.isDefined(
        storedEvidence,
        `terminal settlement evidence event ${evidence.type}(${evidence.id}) is missing from domainEvents`,
      );
      assert.deepEqual(
        storedEvidence,
        evidence,
        `terminal settlement evidence event ${evidence.type}(${evidence.id}) in domainEvents must match streamingTrace`,
      );
    }
    for (const evidence of requiredControlEvidence.values()) {
      const storedEvidence = domainEventById.get(evidence.id);
      assert.isDefined(
        storedEvidence,
        `causal trace evidence event ${evidence.type}(${evidence.id}) is missing from domainEvents`,
      );
      assert.deepEqual(
        storedEvidence,
        evidence,
        `causal trace evidence event ${evidence.type}(${evidence.id}) in domainEvents must match streamingTrace`,
      );
    }
    for (const event of childLinkEventsInDomainEvents) {
      const traceLinkEvent = childLinkEventsInTraceById.get(event.id);
      assert.isDefined(
        traceLinkEvent,
        `child linkage event ${event.type}(${event.id}) in domainEvents is missing from streamingTrace`,
      );
      assert.deepEqual(
        event,
        traceLinkEvent,
        `child linkage event ${event.type}(${event.id}) in domainEvents must match streamingTrace`,
      );
    }
  }
}

export interface ReplayFixtureCase {
  readonly fixtureName: string;
  readonly buildInput: () => OrchestratorFixtureInput;
  readonly driver: ProviderOrchestratorReplayVariant;
  readonly transformTranscript?: (transcript: ProviderReplayTranscript) => ProviderReplayTranscript;
  readonly serverSettings?: Parameters<typeof ServerSettings.layerTest>[0];
}

export interface ReplayFixtureRun<
  Transcript extends ProviderReplayTranscript,
  Error,
  WorkspaceError = never,
> extends ReplayFixtureCase {
  readonly harness: OrchestratorV2ProviderReplayHarness<Transcript, Error>;
  /** Rewrites recorded workspace paths to the replay workspace, for drivers that record them. */
  readonly materializeWorkspace?: (
    transcript: ProviderReplayTranscript,
    workspace: string,
  ) => Effect.Effect<ProviderReplayTranscript, WorkspaceError>;
}

const runFixtureProvider = Effect.fn("runOrchestratorReplayFixture")(function* <
  Transcript extends ProviderReplayTranscript,
  Error,
  WorkspaceError,
>(input: ReplayFixtureRun<Transcript, Error, WorkspaceError>) {
  const recordedTranscript = yield* readReplayFixtureTranscript(input.driver.transcriptFile);
  const rawTranscript = input.transformTranscript?.(recordedTranscript) ?? recordedTranscript;
  const replayTranscript = materializeReplayTranscriptRuntimeInstructions(
    transcriptEntriesThroughLabel(rawTranscript, input.driver.transcriptEntriesThroughLabel),
    { driver: input.driver.driver, model: input.driver.modelSelection.model },
  );
  const fixtureInput = input.buildInput();
  const workspace = yield* checkpointWorkspace(input.fixtureName, fixtureInput.workspaceFiles);
  const transcript = yield* input.harness.decodeTranscript(
    input.materializeWorkspace === undefined
      ? replayTranscript
      : yield* input.materializeWorkspace(replayTranscript, workspace),
  );
  const materialized = yield* materializeFixtureInput({
    scenario: input.fixtureName,
    fixtureInput,
    driver: input.driver.driver,
    modelSelection: input.driver.modelSelection,
  }).pipe(Effect.provide(IdAllocator.layer), provideDeterministicTestRuntime);
  const scenario = {
    name: `${input.fixtureName}/${input.driver.driver}`,
    transcript,
    commands: materialized.commands,
    steps: materialized.steps,
    projectionThreadIds: materialized.projectionThreadIds,
    runtimePolicyOverride: {
      ...input.driver.runtimePolicyOverride,
      cwd: workspace,
    },
  };

  const result = yield* runOrchestratorV2ProviderReplayScenario(scenario, input.harness, {
    ...(input.driver.runContinuationWorker === true ? { runContinuationWorker: true } : {}),
    ...(input.serverSettings === undefined ? {} : { serverSettings: input.serverSettings }),
  }).pipe(provideDeterministicTestRuntime);
  input.driver.assertOutput(result, transcript);
  assertProviderNativeSubagentRootTurns(result);
  const expectedAbsentWorkspacePaths = input.driver.expectedAbsentWorkspacePaths;
  if (expectedAbsentWorkspacePaths !== undefined) {
    yield* Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      for (const relativePath of expectedAbsentWorkspacePaths) {
        assert.isFalse(
          yield* fs.exists(path.join(workspace, relativePath)),
          `${input.fixtureName}/${input.driver.driver} must not create ${relativePath} in the replay workspace`,
        );
      }
    }).pipe(Effect.provide(NodeServices.layer));
  }
  assertReplayParagraphStreamingTrace(result.streamingTrace, result.domainEvents);
  const projectionThreadId = materialized.projectionThreadIds[0];
  assert.isDefined(projectionThreadId);
  const projection = result.projections.get(projectionThreadId);
  assert.isDefined(projection);
  const latestRun = projection.runs.at(-1);
  // A `set_model` step moves later runs to another model of the same instance.
  const finalModel = fixtureInput.steps.findLast((step) => step.type === "set_model");
  assert.deepEqual(
    latestRun?.modelSelection,
    finalModel?.type === "set_model"
      ? { ...input.driver.modelSelection, model: finalModel.model }
      : input.driver.modelSelection,
  );
  if (projection.runs.some((run) => run.status === "completed")) {
    const threadStartCheckpoint = projection.checkpoints.find(
      (checkpoint) => checkpoint.ordinalWithinScope === 0 && checkpoint.appRunOrdinal === null,
    );
    assert.isDefined(
      threadStartCheckpoint,
      "completed threads must retain an addressable thread-start checkpoint",
    );
    assert.equal(threadStartCheckpoint.status, "ready");
  }
  return result;
});

/** Replays one fixture variant through OrchestratorV2 and runs the shared output checks. */
export function runReplayFixture<
  Transcript extends ProviderReplayTranscript,
  Error,
  WorkspaceError = never,
>(input: ReplayFixtureRun<Transcript, Error, WorkspaceError>) {
  return runFixtureProvider(input).pipe(Effect.mapError(normalizeTestError), Effect.scoped);
}

export function findReplayFixture(name: string) {
  return ORCHESTRATOR_REPLAY_FIXTURES.find((fixture) => fixture.name === name);
}

/**
 * Registers one test per recorded fixture variant of `driver`. Call it inside the
 * provider file's `describe`. `run` picks the harness for each variant.
 */
export function itRunsReplayFixtures<E>(
  driver: string,
  run: (input: ReplayFixtureCase) => Effect.Effect<unknown, E>,
) {
  it.effect.each(
    ORCHESTRATOR_REPLAY_FIXTURES.flatMap((fixture) =>
      fixture.providers
        .filter((provider) => provider.driver === driver)
        .map((provider) => [fixture.name, provider.driver, fixture, provider] as const),
    ),
  )("runs %s/%s through OrchestratorV2 using deterministic replay", ([, , fixture, provider]) =>
    run({ fixtureName: fixture.name, buildInput: fixture.buildInput, driver: provider }),
  );
}

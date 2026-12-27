import { assert, describe, it } from "@effect/vitest";
import {
  EventId,
  MessageId,
  ORCHESTRATION_V2_WS_METHODS,
  ProjectId,
  ProviderInstanceId,
  RunId,
  ThreadId,
  TurnItemId,
  WsRpcGroup,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2SearchThreadInput,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";

import * as EventStore from "../orchestration-v2/EventStore.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProjectStore from "../orchestration-v2/ProjectStore.ts";
import {
  buildBoundedThreadProjection,
  THREAD_HISTORY_PAGE_POLICY,
  THREAD_HISTORY_SNAPSHOT_ROW_LIMIT,
} from "../orchestration-v2/threadHistoryPaging.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";

const layerTest = Layer.mergeAll(EventStore.layer, ProjectionStore.layer, ProjectStore.layer).pipe(
  Layer.provideMerge(SqlitePersistence.layerMemory),
);

const providerInstanceId = ProviderInstanceId.make("codex");
const projectId = ProjectId.make("project:nabla-find");
const threadId = ThreadId.make("thread:nabla-find");
const runId = RunId.make("run:nabla-find");
const at = (minute: number) => DateTime.makeUnsafe(Date.UTC(2026, 10, 20, 0, minute));

type CaseSensitiveSearchInput = OrchestrationV2SearchThreadInput & {
  readonly caseSensitive?: boolean;
};

const searchThreadRpc = WsRpcGroup.requests.get(ORCHESTRATION_V2_WS_METHODS.searchThread)!;
const searchThreadStreamRpc = WsRpcGroup.requests.get(
  ORCHESTRATION_V2_WS_METHODS.searchThreadStream,
)!;
const decodeSearchThreadPayload = Schema.decodeUnknownSync(searchThreadRpc.payloadSchema);
const decodeSearchThreadStreamPayload = Schema.decodeUnknownSync(
  searchThreadStreamRpc.payloadSchema,
);

function makeTurnItem(
  id: string,
  ordinal: number,
  text: string,
  kind: "user_message" | "assistant_message",
): OrchestrationV2TurnItem {
  const base = {
    id: TurnItemId.make(id),
    threadId,
    runId,
    nodeId: null,
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal,
    status: "completed" as const,
    title: null,
    startedAt: at(ordinal),
    completedAt: at(ordinal),
    updatedAt: at(ordinal),
  };
  if (kind === "user_message") {
    return {
      ...base,
      type: kind,
      messageId: MessageId.make(id),
      text,
      inputIntent: "turn_start",
      attachments: [],
      createdBy: "user",
      creationSource: "web",
    };
  }
  return { ...base, type: kind, messageId: MessageId.make(id), text, streaming: false };
}

describe("Nabla case-sensitive server Thread Find", () => {
  it("accepts optional caseSensitive in the WS RPC schemas", () => {
    const decoded = decodeSearchThreadPayload({
      threadId,
      query: "AlphaToken",
      caseSensitive: true,
    });
    assert.deepEqual(decoded, {
      threadId,
      query: "AlphaToken",
      caseSensitive: true,
    });
    const decodedStream = decodeSearchThreadStreamPayload({
      threadId,
      query: "AlphaToken",
      caseSensitive: true,
    });
    assert.deepEqual(decodedStream, {
      threadId,
      query: "AlphaToken",
      caseSensitive: true,
    });
  });

  it.effect(
    "finds exact-case matches in unloaded older turns beyond the 10-turn window without cache collision",
    () =>
      Effect.gen(function* () {
        const projects = yield* ProjectStore.ProjectStoreV2;
        const eventStore = yield* EventStore.EventStoreV2;
        const projection = yield* ProjectionStore.ProjectionStoreV2;

        yield* projects.apply({
          sequence: 0,
          eventId: EventId.make(`created:${projectId}`),
          aggregateKind: "project",
          aggregateId: projectId,
          occurredAt: DateTime.formatIso(at(0)),
          commandId: null,
          causationEventId: null,
          correlationId: null,
          metadata: {},
          type: "project.created",
          payload: {
            projectId,
            title: "Nabla Find",
            workspaceRoot: "/work/nabla-find",
            defaultModelSelection: null,
            scripts: [],
            createdAt: DateTime.formatIso(at(0)),
            updatedAt: DateTime.formatIso(at(0)),
          },
        });

        const seedEvents: OrchestrationV2DomainEvent[] = [
          {
            id: EventId.make(`created:${threadId}`),
            type: "thread.created",
            threadId,
            providerInstanceId,
            occurredAt: at(0),
            payload: {
              createdBy: "user",
              creationSource: "web",
              id: threadId,
              projectId,
              title: "Long thread",
              providerInstanceId,
              modelSelection: { instanceId: providerInstanceId, model: "gpt-5" },
              runtimeMode: "full-access",
              interactionMode: "default",
              branch: null,
              worktreePath: null,
              activeProviderThreadId: null,
              lineage: {
                parentThreadId: null,
                relationshipToParent: null,
                rootThreadId: threadId,
              },
              forkedFrom: null,
              createdAt: at(0),
              updatedAt: at(0),
              archivedAt: null,
              settledOverride: null,
              settledAt: null,
              lastVisitedAt: null,
              deletedAt: null,
            },
          },
          {
            id: EventId.make(`run:${runId}`),
            type: "run.created",
            threadId,
            occurredAt: at(1),
            payload: {
              id: runId,
              threadId,
              ordinal: 1,
              providerInstanceId,
              modelSelection: { instanceId: providerInstanceId, model: "gpt-5" },
              providerThreadId: null,
              userMessageId: MessageId.make("user:0"),
              rootNodeId: null,
              activeAttemptId: null,
              status: "completed",
              requestedAt: at(1),
              startedAt: at(1),
              completedAt: at(2),
              checkpointId: null,
              contextHandoffId: null,
            },
          },
        ];

        // 15 user turns: only turn 0 (beyond the default 10-turn bounded window) has exact-case "AlphaToken",
        // while turns 10..14 contain lowercase "alphatoken".
        const totalTurns = THREAD_HISTORY_PAGE_POLICY.maxUserTurns + 5;
        for (let turn = 0; turn < totalTurns; turn++) {
          const userItem = makeTurnItem(`user:${turn}`, turn * 2, `Turn ${turn}`, "user_message");
          const answerText =
            turn === 0
              ? "Older exact match AlphaToken lives outside the initial window."
              : turn >= 10
                ? `Recent lowercase alphatoken in turn ${turn}.`
                : `Intermediate filler turn ${turn}.`;
          const answerItem = makeTurnItem(
            `answer:${turn}`,
            turn * 2 + 1,
            answerText,
            "assistant_message",
          );
          seedEvents.push(
            {
              id: EventId.make(`item:user:${turn}`),
              type: "turn-item.updated",
              threadId,
              occurredAt: at(turn + 2),
              payload: userItem,
            },
            {
              id: EventId.make(`item:answer:${turn}`),
              type: "turn-item.updated",
              threadId,
              occurredAt: at(turn + 2),
              payload: answerItem,
            },
          );
        }

        yield* eventStore.append({ events: seedEvents });
        yield* Effect.forEach(seedEvents, projection.apply, { discard: true });

        // Confirm the bounded initial snapshot window excludes turn 0.
        const windowSnapshot = yield* projection.getThreadSnapshotWindow(threadId, {
          rowLimit: THREAD_HISTORY_SNAPSHOT_ROW_LIMIT,
          userTurnLimit: THREAD_HISTORY_PAGE_POLICY.maxUserTurns,
        });
        const bounded = buildBoundedThreadProjection({
          projection: windowSnapshot.projection,
          snapshotSequence: windowSnapshot.snapshotSequence,
        });
        assert.isTrue(bounded.hasMoreHistory);
        assert.isNotNull(bounded.historyCursor);
        assert.isFalse(
          bounded.projection.visibleTurnItems.some(
            ({ item }) => item.type === "assistant_message" && item.messageId === "answer:0",
          ),
        );

        // Case-insensitive search finds all 6 matches (turn 0 + turns 10..14).
        const insensitive = yield* projection.searchThread({
          threadId,
          query: "AlphaToken",
        });
        assert.equal(insensitive.totalMatches, 6);

        // Case-sensitive search finds ONLY turn 0 (unloaded older turn) and never collides with the cached scan.
        const sensitiveInput: CaseSensitiveSearchInput = {
          threadId,
          query: "AlphaToken",
          caseSensitive: true,
        };
        const sensitive = yield* projection.searchThread(sensitiveInput);
        assert.equal(sensitive.totalMatches, 1);
        assert.equal(sensitive.activeIndex, 0);
        assert.equal(sensitive.match?.entryId, "answer:0");
        assert.equal(sensitive.match?.occurrence, 0);

        // Streaming search respects caseSensitive too.
        const streamFrames = yield* projection
          .searchThreadStream(sensitiveInput)
          .pipe(Stream.runCollect);
        const lastFrame = streamFrames[streamFrames.length - 1];
        assert.equal(lastFrame?.totalMatches, 1);
        assert.equal(lastFrame?.match?.entryId, "answer:0");

        // Re-running case-insensitive still returns all 6 matches (cache isolation in both directions).
        const insensitiveAgain = yield* projection.searchThread({
          threadId,
          query: "AlphaToken",
        });
        assert.equal(insensitiveAgain.totalMatches, 6);

        // Existing older-page navigation loads through the matched older entry cleanly.
        const page = yield* projection.getThreadHistoryPage(
          threadId,
          bounded.historyCursor!,
          sensitive.match!.entryId,
        );
        assert.isTrue(
          page.items.some(
            ({ item }) => item.type === "assistant_message" && item.messageId === "answer:0",
          ),
        );
      }).pipe(Effect.provide(layerTest)),
  );
});

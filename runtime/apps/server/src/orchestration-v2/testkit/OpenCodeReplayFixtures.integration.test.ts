import { assert, describe, it } from "@effect/vitest";
import {
  EventId,
  NodeId,
  ProviderTurnId,
  ThreadId,
  type OrchestrationV2DomainEvent,
  type ProviderReplayEntry,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";

import { OpenCodeOrchestratorReplayHarness } from "../Adapters/OpenCodeAdapterV2.testkit.ts";
import {
  OPENCODE2_HTTP_PROTOCOL,
  OpenCode2OrchestratorReplayHarness,
} from "../Adapters/OpenCode2AdapterV2.testkit.ts";
import {
  assertReplayParagraphStreamingTrace,
  findReplayFixture,
  itRunsReplayFixtures,
  readReplayFixtureTranscript,
  runReplayFixture,
  type ReplayFixtureCase,
} from "./ProviderReplayFixtures.ts";
import type { ReplayStreamingTraceEntry } from "./ProviderReplayHarness.ts";

// OpenCode fixtures are recorded against either the v1 or the v2 HTTP protocol.
function runOpenCodeReplayFixture(input: ReplayFixtureCase) {
  return readReplayFixtureTranscript(input.driver.transcriptFile).pipe(
    Effect.flatMap((transcript) =>
      transcript.protocol === OPENCODE2_HTTP_PROTOCOL
        ? runReplayFixture({ ...input, harness: OpenCode2OrchestratorReplayHarness })
        : runReplayFixture({ ...input, harness: OpenCodeOrchestratorReplayHarness }),
    ),
  );
}

describe("OpenCode replay fixtures", () => {
  itRunsReplayFixtures("opencode", runOpenCodeReplayFixture);

  it.effect.each(
    (
      [
        ["opencode2_subagent", "session.execution.started.2"],
        ["opencode2_background", "session.execution.started.3"],
      ] as const
    ).flatMap(([fixtureName, label]) => {
      const fixture = findReplayFixture(fixtureName);
      const provider = fixture?.providers[0];
      return fixture === undefined || provider === undefined
        ? []
        : [[fixtureName, label, fixture, provider] as const];
    }),
  )(
    "runs %s when %s is an execution start this build cannot decode",
    ([fixtureName, label, fixture, provider]) =>
      runOpenCodeReplayFixture({
        fixtureName,
        buildInput: fixture.buildInput,
        driver: provider,
        transformTranscript: (transcript) => ({
          ...transcript,
          entries: transcript.entries.map((entry) =>
            entry.type === "emit_inbound" && entry.label === label
              ? undecodableEvent(entry)
              : entry,
          ),
        }),
      }),
  );
  it.effect(
    "persists paragraph-bounded streaming snapshots in real storage even when responseStreamingMode is turn",
    () =>
      Effect.gen(function* () {
        const fixture = findReplayFixture("opencode2_simple");
        const provider = fixture?.providers[0];
        assert.isDefined(fixture);
        assert.isDefined(provider);

        const result = yield* runOpenCodeReplayFixture({
          fixtureName: fixture.name,
          buildInput: fixture.buildInput,
          driver: provider,
          serverSettings: { responseStreamingMode: "turn" },
        });

        const streamingMessages = result.domainEvents.filter(
          (event) =>
            event.type === "message.updated" &&
            event.payload.role === "assistant" &&
            event.payload.streaming,
        );
        const streamingTurnItems = result.domainEvents.filter(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.type === "assistant_message" &&
            event.payload.streaming,
        );
        assert.isNotEmpty(streamingMessages);
        assert.isNotEmpty(streamingTurnItems);

        const firstProviderMessageIndex = result.streamingTrace.findIndex(
          (entry) =>
            entry.kind === "provider" &&
            entry.event.type === "message.updated" &&
            entry.event.message.role === "assistant" &&
            entry.event.message.streaming,
        );
        const firstProviderTurnItemIndex = result.streamingTrace.findIndex(
          (entry) =>
            entry.kind === "provider" &&
            entry.event.type === "turn_item.updated" &&
            entry.event.turnItem.type === "assistant_message" &&
            entry.event.turnItem.streaming,
        );
        assert.isAtLeast(firstProviderMessageIndex, 0);
        assert.isAtLeast(firstProviderTurnItemIndex, 0);

        const firstStreamingMessage = streamingMessages[0]!;
        const firstStreamingTurnItem = streamingTurnItems[0]!;
        assert.equal(firstStreamingMessage.type, "message.updated");
        assert.equal(firstStreamingTurnItem.type, "turn-item.updated");
        if (
          firstStreamingMessage.type !== "message.updated" ||
          firstStreamingTurnItem.type !== "turn-item.updated" ||
          firstStreamingTurnItem.payload.type !== "assistant_message"
        ) {
          return;
        }
        assert.isTrue(firstStreamingMessage.payload.text.endsWith("stops there.\n\n"));

        // Premature partial text before any paragraph boundary must be rejected.
        const prematureMessage: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: result.streamingTrace[firstProviderMessageIndex]!.atMs,
          event: {
            ...firstStreamingMessage,
            payload: { ...firstStreamingMessage.payload, text: "√391 ≈ 19.8," },
          },
        };
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, firstProviderMessageIndex + 1),
              prematureMessage,
              ...result.streamingTrace.slice(firstProviderMessageIndex + 1),
            ]),
          /premature or unexpected streaming artifact message\.updated/,
        );

        // Fabricated text with a synthetic paragraph break not present in provider input must be rejected.
        const fabricatedTurnItem: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: result.streamingTrace[firstProviderTurnItemIndex]!.atMs,
          event: {
            ...firstStreamingTurnItem,
            payload: { ...firstStreamingTurnItem.payload, text: "√391 ≈ 19.8,\n\n" },
          },
        };
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, firstProviderTurnItemIndex + 1),
              fabricatedTurnItem,
              ...result.streamingTrace.slice(firstProviderTurnItemIndex + 1),
            ]),
          /premature or unexpected streaming artifact turn-item\.updated/,
        );

        // Injecting a sibling subagent failure before or at the same timestamp after a premature
        // streaming:false write on the root thread must not excuse the premature final.
        const firstPersistedMsgIdx = result.streamingTrace.findIndex(
          (entry) => entry.kind === "persisted" && entry.event.id === firstStreamingMessage.id,
        );
        const firstPersistedItemIdx = result.streamingTrace.findIndex(
          (entry) => entry.kind === "persisted" && entry.event.id === firstStreamingTurnItem.id,
        );
        assert.isAtLeast(firstPersistedMsgIdx, 0);
        assert.isAtLeast(firstPersistedItemIdx, 0);
        const firstPersistedMsgEntry = result.streamingTrace[firstPersistedMsgIdx]!;
        const firstPersistedItemEntry = result.streamingTrace[firstPersistedItemIdx]!;
        const siblingSubagentFailure = (atMs: number): ReplayStreamingTraceEntry => ({
          kind: "persisted",
          atMs,
          writeBatchId: 9999,
          event: {
            id: EventId.make("event:injected-sibling-subagent-failure"),
            threadId: firstStreamingMessage.threadId,
            runId: firstStreamingMessage.runId,
            nodeId: NodeId.make("node:sibling-subagent"),
            providerInstanceId: firstStreamingMessage.providerInstanceId,
            occurredAt: firstStreamingMessage.occurredAt,
            type: "subagent.updated",
            payload: {
              id: NodeId.make("node:sibling-subagent"),
              threadId: firstStreamingMessage.threadId,
              runId: firstStreamingMessage.runId ?? null,
              childThreadId: ThreadId.make("thread:other-child"),
              status: "failed",
            },
          } as unknown as OrchestrationV2DomainEvent,
        });
        const prematureFinalMsg: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: firstPersistedMsgEntry.atMs,
          writeBatchId: 9998,
          event: {
            ...firstStreamingMessage,
            id: EventId.make("event:injected-premature-final-message"),
            payload: { ...firstStreamingMessage.payload, streaming: false },
          },
        };
        const prematureFinalItem: ReplayStreamingTraceEntry = {
          kind: "persisted",
          atMs: firstPersistedItemEntry.atMs,
          writeBatchId: 9998,
          event: {
            ...firstStreamingTurnItem,
            id: EventId.make("event:injected-premature-final-item"),
            payload: { ...firstStreamingTurnItem.payload, streaming: false, status: "completed" },
          },
        };
        for (const inserted of [
          [siblingSubagentFailure(firstPersistedMsgEntry.atMs), prematureFinalMsg],
          [prematureFinalMsg, siblingSubagentFailure(firstPersistedMsgEntry.atMs)],
        ]) {
          assert.throws(
            () =>
              assertReplayParagraphStreamingTrace([
                ...result.streamingTrace.slice(0, firstPersistedMsgIdx + 1),
                ...inserted,
                ...result.streamingTrace.slice(firstPersistedMsgIdx + 1),
              ]),
            /premature or unconfirmed final artifact message\.updated/,
          );
        }
        for (const inserted of [
          [siblingSubagentFailure(firstPersistedItemEntry.atMs), prematureFinalItem],
          [prematureFinalItem, siblingSubagentFailure(firstPersistedItemEntry.atMs)],
        ]) {
          assert.throws(
            () =>
              assertReplayParagraphStreamingTrace([
                ...result.streamingTrace.slice(0, firstPersistedItemIdx + 1),
                ...inserted,
                ...result.streamingTrace.slice(firstPersistedItemIdx + 1),
              ]),
            /premature or unconfirmed final artifact turn-item\.updated/,
          );
        }

        // Dropping final persisted message or turn-item from both trace and domainEvents must fail.
        const finalMessage = result.domainEvents.find(
          (event) =>
            event.type === "message.updated" &&
            event.payload.role === "assistant" &&
            !event.payload.streaming,
        );
        const finalTurnItem = result.domainEvents.find(
          (event) =>
            event.type === "turn-item.updated" &&
            event.payload.type === "assistant_message" &&
            !event.payload.streaming,
        );
        assert.isDefined(finalMessage);
        assert.isDefined(finalTurnItem);
        for (const droppedIds of [new Set([finalMessage.id]), new Set([finalTurnItem.id])]) {
          assert.throws(
            () =>
              assertReplayParagraphStreamingTrace(
                result.streamingTrace.filter(
                  (entry) => entry.kind !== "persisted" || !droppedIds.has(entry.event.id),
                ),
                result.domainEvents.filter((event) => !droppedIds.has(event.id)),
              ),
            /dropped accepted provider final artifact/,
          );
        }

        // Dropping intermediate paragraph streaming events (both or turn-item only) while keeping
        // provider input and final writes must fail verification.
        const streamingMsgIds = new Set(streamingMessages.map((event) => event.id));
        const streamingItemIds = new Set(streamingTurnItems.map((event) => event.id));
        for (const droppedIds of [
          streamingItemIds,
          new Set([...streamingMsgIds, ...streamingItemIds]),
        ]) {
          assert.throws(
            () =>
              assertReplayParagraphStreamingTrace(
                result.streamingTrace.filter(
                  (entry) => entry.kind !== "persisted" || !droppedIds.has(entry.event.id),
                ),
                result.domainEvents.filter((event) => !droppedIds.has(event.id)),
              ),
            /dropped expected paragraph_boundary streaming artifact/,
          );
        }

        // Mutating a payload-internal identifier in domainEvents while keeping envelope fields must fail.
        const mutatedPayloadDomainEvents = result.domainEvents.map((event) =>
          event.id === finalTurnItem.id && event.type === "turn-item.updated"
            ? {
                ...event,
                payload: {
                  ...event.payload,
                  providerTurnId: ProviderTurnId.make("pturn:tampered"),
                },
              }
            : event,
        );
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace(result.streamingTrace, mutatedPayloadDomainEvents),
          /must match the verified replay streaming trace/,
        );

        // Mutating payload.providerTurnId or payload.nodeId in BOTH trace and domainEvents must fail.
        const tamperTurnItem = (
          event: OrchestrationV2DomainEvent,
          targetId: OrchestrationV2DomainEvent["id"],
          patch: Record<string, unknown>,
        ): OrchestrationV2DomainEvent =>
          event.id === targetId && event.type === "turn-item.updated"
            ? ({ ...event, payload: { ...event.payload, ...patch } } as OrchestrationV2DomainEvent)
            : event;
        for (const [targetId, patch, pattern] of [
          [
            firstStreamingTurnItem.id,
            { providerTurnId: ProviderTurnId.make("pturn:tampered") },
            /mismatched target identity/,
          ],
          [
            finalTurnItem.id,
            { nodeId: NodeId.make("node:tampered") },
            /premature or unconfirmed final artifact turn-item\.updated/,
          ],
          [firstStreamingTurnItem.id, { status: "failed" }, /invalid status "failed"/],
          [
            finalTurnItem.id,
            { status: "running" },
            /premature or unconfirmed final artifact turn-item\.updated/,
          ],
        ] as const) {
          assert.throws(
            () =>
              assertReplayParagraphStreamingTrace(
                result.streamingTrace.map((entry) =>
                  entry.kind === "persisted"
                    ? { ...entry, event: tamperTurnItem(entry.event, targetId, patch) }
                    : entry,
                ),
                result.domainEvents.map((event) => tamperTurnItem(event, targetId, patch)),
              ),
            pattern,
          );
        }
      }),
  );

  it.effect(
    "rejects Intro\\n persisted before a later heading chunk arrives in an OpenCode replay",
    () =>
      Effect.gen(function* () {
        const fixture = findReplayFixture("opencode2_simple");
        const provider = fixture?.providers[0];
        assert.isDefined(fixture);
        assert.isDefined(provider);

        const headingFinalText = "Intro\n## Heading\n391 is not prime: it's the product 17 × 23.";
        const result = yield* runOpenCodeReplayFixture({
          fixtureName: fixture.name,
          buildInput: fixture.buildInput,
          driver: provider,
          transformTranscript: (transcript) => ({
            ...transcript,
            entries: transcript.entries.flatMap((entry): ReadonlyArray<ProviderReplayEntry> => {
              if (entry.type !== "emit_inbound") return [entry];
              const frame = entry.frame as {
                readonly type?: string;
                readonly event?: {
                  readonly type?: string;
                  readonly data?: Record<string, unknown>;
                };
              };
              if (frame.type !== "sdk.event") return [entry];
              if (frame.event?.type === "session.text.delta") {
                if (entry.label === "session.text.delta") {
                  return [
                    {
                      ...entry,
                      frame: {
                        ...frame,
                        event: {
                          ...frame.event,
                          data: { ...frame.event.data, delta: "Intro\n" },
                        },
                      },
                    },
                  ];
                }
                if (entry.label === "session.text.delta.2") {
                  return [
                    {
                      ...entry,
                      frame: {
                        ...frame,
                        event: {
                          ...frame.event,
                          data: {
                            ...frame.event.data,
                            delta: "## Heading\n391 is not prime: it's the product 17 × 23.",
                          },
                        },
                      },
                    },
                  ];
                }
                return [];
              }
              if (frame.event?.type === "session.text.ended") {
                return [
                  {
                    ...entry,
                    frame: {
                      ...frame,
                      event: {
                        ...frame.event,
                        data: { ...frame.event.data, text: headingFinalText },
                      },
                    },
                  },
                ];
              }
              return [entry];
            }),
          }),
        });

        const introProviderMessageIndex = result.streamingTrace.findIndex(
          (entry) =>
            entry.kind === "provider" &&
            entry.event.type === "message.updated" &&
            entry.event.message.role === "assistant" &&
            entry.event.message.streaming &&
            entry.event.message.text === "Intro\n",
        );
        const introProviderTurnItemIndex = result.streamingTrace.findIndex(
          (entry) =>
            entry.kind === "provider" &&
            entry.event.type === "turn_item.updated" &&
            entry.event.turnItem.type === "assistant_message" &&
            entry.event.turnItem.streaming &&
            entry.event.turnItem.text === "Intro\n",
        );
        const persistedIntroMessage = result.streamingTrace.find(
          (entry) =>
            entry.kind === "persisted" &&
            entry.event.type === "message.updated" &&
            entry.event.payload.role === "assistant" &&
            entry.event.payload.streaming &&
            entry.event.payload.text === "Intro\n",
        );
        const persistedIntroTurnItem = result.streamingTrace.find(
          (entry) =>
            entry.kind === "persisted" &&
            entry.event.type === "turn-item.updated" &&
            entry.event.payload.type === "assistant_message" &&
            entry.event.payload.streaming &&
            entry.event.payload.text === "Intro\n",
        );
        assert.isAtLeast(introProviderMessageIndex, 0);
        assert.isAtLeast(introProviderTurnItemIndex, 0);
        assert.isDefined(persistedIntroMessage);
        assert.isDefined(persistedIntroTurnItem);

        // Injecting Intro\n right after the first chunk (before "## Heading\n" arrives) must fail on both paths.
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, introProviderMessageIndex + 1),
              persistedIntroMessage!,
              ...result.streamingTrace.slice(introProviderMessageIndex + 1),
            ]),
          /premature or unexpected streaming artifact message\.updated/,
        );
        assert.throws(
          () =>
            assertReplayParagraphStreamingTrace([
              ...result.streamingTrace.slice(0, introProviderTurnItemIndex + 1),
              persistedIntroTurnItem!,
              ...result.streamingTrace.slice(introProviderTurnItemIndex + 1),
            ]),
          /premature or unexpected streaming artifact turn-item\.updated/,
        );
      }),
  );
});

function undecodableEvent(entry: ProviderReplayEntry): ProviderReplayEntry {
  if (entry.type !== "emit_inbound") return entry;
  const frame = entry.frame as { readonly event: Record<string, unknown> };
  return { ...entry, frame: { ...frame, event: { ...frame.event, durable: "not-an-envelope" } } };
}

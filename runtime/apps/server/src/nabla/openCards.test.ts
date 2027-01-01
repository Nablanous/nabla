import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { describe, expect, it } from "@effect/vitest";
import {
  EventId,
  MessageId,
  type NablaOpenCardsResponse,
  type OrchestrationV2DomainEvent,
  type OrchestrationV2TurnItem,
  ProviderDriverKind,
  ProviderInstanceId,
  RunId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import { ASK_PREFIX, AWAY_PREFIX, replyPrefix } from "@nabla-engine/shared/nablaBuildCards";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Redacted from "effect/Redacted";
import * as SqlClient from "effect/sql/SqlClient";
import * as TestClock from "effect/testing/TestClock";
import { HttpClient, HttpClientRequest, HttpRouter } from "effect/http";

import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import { NABLA_OPEN_CARDS_DISMISS_ROUTE, NABLA_OPEN_CARDS_ROUTE } from "./corsFreeRoutes.ts";
import * as OpenCards from "./openCards.ts";

const START_TIME = DateTime.toEpochMillis(DateTime.makeUnsafe("2026-12-31T10:00:00.000Z"));
const THREAD_1 = ThreadId.make("thread-1");
const THREAD_2 = ThreadId.make("thread-2");
const INSTANCE_1 = ProviderInstanceId.make("nabla-del");
const SECRET = "right-secret";

const insertThread = Effect.fn("openCardsTest.insertThread")(function* (
  sql: SqlClient.SqlClient,
  options: {
    readonly threadId: ThreadId;
    readonly title?: string;
    readonly instanceId?: ProviderInstanceId;
    readonly archivedAt?: string | null;
    readonly deletedAt?: string | null;
    readonly delegatedFrom?: Record<string, unknown> | null;
  },
) {
  const nowIso = DateTime.formatIso(yield* DateTime.now);
  const instanceId = options.instanceId ?? INSTANCE_1;
  const payload = {
    id: options.threadId,
    title: options.title ?? "Design an agent",
    providerInstanceId: instanceId,
    ...(options.delegatedFrom ? { delegatedFrom: options.delegatedFrom } : {}),
    lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: options.threadId },
  };
  yield* sql`
    INSERT INTO orchestration_v2_projection_threads (
      thread_id,
      project_id,
      title,
      default_provider,
      runtime_mode,
      interaction_mode,
      created_at,
      updated_at,
      archived_at,
      deleted_at,
      payload_json
    )
    VALUES (
      ${options.threadId},
      'project-1',
      ${options.title ?? "Design an agent"},
      'claudeAgent',
      'approval-required',
      'default',
      ${nowIso},
      ${nowIso},
      ${options.archivedAt ?? null},
      ${options.deletedAt ?? null},
      ${JSON.stringify(payload)}
    )
  `;
});

const insertUserMessage = Effect.fn("openCardsTest.insertUserMessage")(function* (
  sql: SqlClient.SqlClient,
  options: {
    readonly threadId: ThreadId;
    readonly itemId: string;
    readonly ordinal: number;
    readonly messageId: string;
    readonly createdBy?: "user" | "agent" | "system";
    readonly creationSource?: "web" | "mobile" | "mcp" | "provider" | "server";
    readonly idleCompaction?: "onReturn" | "beforeCacheExpires";
    readonly text?: string;
  },
) {
  const nowIso = DateTime.formatIso(yield* DateTime.now);
  const payload = {
    id: options.itemId,
    threadId: options.threadId,
    ordinal: options.ordinal,
    type: "user_message",
    status: "completed",
    messageId: options.messageId,
    createdBy: options.createdBy ?? "user",
    creationSource: options.creationSource ?? "web",
    ...(options.idleCompaction !== undefined ? { idleCompaction: options.idleCompaction } : {}),
    text: options.text ?? options.messageId,
    startedAt: nowIso,
    completedAt: nowIso,
    updatedAt: nowIso,
  };
  yield* sql`
    INSERT INTO orchestration_v2_projection_turn_items (
      turn_item_id,
      thread_id,
      run_id,
      ordinal,
      type,
      status,
      updated_at,
      payload_json
    )
    VALUES (
      ${options.itemId},
      ${options.threadId},
      'run-1',
      ${options.ordinal},
      'user_message',
      'completed',
      ${nowIso},
      ${JSON.stringify(payload)}
    )
  `;
});

const setQueuedRun = Effect.fn("openCardsTest.setQueuedRun")(function* (
  sql: SqlClient.SqlClient,
  options: {
    readonly threadId: ThreadId;
    readonly ordinal: number;
    readonly messageId: string;
    readonly status: "queued" | "running" | "cancelled";
  },
) {
  const nowIso = DateTime.formatIso(yield* DateTime.now);
  const runId = `run-${options.threadId}-${options.ordinal}`;
  yield* sql`
    INSERT OR REPLACE INTO orchestration_v2_projection_runs (
      run_id,
      thread_id,
      ordinal,
      provider,
      status,
      requested_at,
      payload_json
    )
    VALUES (
      ${runId},
      ${options.threadId},
      ${options.ordinal},
      'claudeAgent',
      ${options.status},
      ${nowIso},
      ${JSON.stringify({ id: runId, userMessageId: options.messageId, status: options.status })}
    )
  `;
});

const buildCardEvent = (options: {
  readonly itemId: string;
  readonly threadId?: ThreadId;
  readonly ordinal?: number;
  readonly toolName: string;
  readonly input: unknown;
  readonly output?: unknown;
  readonly status?: OrchestrationV2TurnItem["status"];
  readonly instanceId?: ProviderInstanceId;
}): OrchestrationV2DomainEvent => {
  const threadId = options.threadId ?? THREAD_1;
  const now = DateTime.makeUnsafe(START_TIME);
  return {
    id: EventId.make(`event:${options.itemId}`),
    type: "turn-item.updated",
    threadId,
    runId: RunId.make("run-1"),
    driver: ProviderDriverKind.make("claudeAgent"),
    providerInstanceId: options.instanceId ?? INSTANCE_1,
    occurredAt: now,
    payload: {
      id: TurnItemId.make(options.itemId),
      threadId,
      runId: RunId.make("run-1"),
      nodeId: null,
      providerThreadId: null,
      providerTurnId: null,
      nativeItemRef: null,
      parentItemId: null,
      ordinal: options.ordinal ?? 10,
      status: options.status ?? "completed",
      title: null,
      startedAt: now,
      completedAt: now,
      updatedAt: now,
      type: "dynamic_tool",
      toolName: options.toolName,
      input: options.input,
      output: options.output ?? { shown: true, next: "wait" },
    },
  } as OrchestrationV2DomainEvent;
};

const agentInput = (agents: ReadonlyArray<{ readonly id: string; readonly name: string }>) => ({
  agents: agents.map(({ id, name }) => ({
    id,
    name,
    description: "Helps with CAD.",
    instructions: "Secret prompt instructions that must never appear in open-cards.",
  })),
});

const askInput = (question: string) => ({
  question,
  choices: [{ label: "Yes", icon: "check" }],
});

describe("OpenCards service", () => {
  it.effect("waits 5 minutes before listing a card and omits summary and errored calls", () =>
    Effect.gen(function* () {
      yield* TestClock.setTime(START_TIME);
      const sql = yield* SqlClient.SqlClient;
      const service = yield* OpenCards.makeOpenCards(sql);
      yield* insertThread(sql, { threadId: THREAD_1, title: "Build helper" });

      yield* service.observe(
        buildCardEvent({
          itemId: "card-agent",
          ordinal: 5,
          toolName: "mcp__nabla-engine__nabla_build_agent",
          input: agentInput([{ id: "cad_helper", name: "CAD Helper" }]),
        }),
      );
      yield* service.observe(
        buildCardEvent({
          itemId: "card-summary",
          ordinal: 6,
          toolName: "mcp__nabla-engine__nabla_build_summary",
          input: { team: "alpha" },
        }),
      );
      yield* service.observe(
        buildCardEvent({
          itemId: "card-errored",
          ordinal: 7,
          toolName: "mcp__nabla-engine__nabla_build_agent",
          input: agentInput([{ id: "broken", name: "Broken" }]),
          output: { isError: true, content: [{ type: "text", text: "bad" }] },
        }),
      );
      yield* service.observe(
        buildCardEvent({
          itemId: "card-running",
          ordinal: 8,
          toolName: "mcp__nabla-engine__nabla_build_agent",
          input: agentInput([{ id: "still_running", name: "Still Running" }]),
          status: "running",
        }),
      );

      yield* TestClock.adjust(Duration.millis(OpenCards.OPEN_CARD_WAIT_MS - 1));
      expect((yield* service.list).cards).toEqual([]);

      yield* TestClock.adjust(Duration.millis(1));
      const listed = yield* service.list;
      expect(listed.cards).toEqual([
        {
          itemId: TurnItemId.make("card-agent"),
          threadId: THREAD_1,
          threadTitle: "Build helper",
          instanceId: INSTANCE_1,
          tool: "nabla_build_agent",
          names: ["CAD Helper"],
          count: 1,
          shownAt: DateTime.formatIso(DateTime.makeUnsafe(START_TIME)),
          wroteAfter: false,
        },
      ]);
      expect(JSON.stringify(listed)).not.toContain("Secret prompt instructions");
    }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );

  it.effect(
    "closes plans on messages within 5 minutes, marks later ones wroteAfter, and closes on own reply",
    () =>
      Effect.gen(function* () {
        yield* TestClock.setTime(START_TIME);
        const sql = yield* SqlClient.SqlClient;
        const service = yield* OpenCards.makeOpenCards(sql);
        yield* insertThread(sql, { threadId: THREAD_1 });
        yield* insertThread(sql, { threadId: THREAD_2 });

        yield* service.observe(
          buildCardEvent({
            itemId: "card-closed-early",
            threadId: THREAD_1,
            ordinal: 10,
            toolName: "mcp__nabla-engine__nabla_build_agent",
            input: agentInput([{ id: "early_agent", name: "Early" }]),
          }),
        );
        yield* service.observe(
          buildCardEvent({
            itemId: "card-wrote-after",
            threadId: THREAD_2,
            ordinal: 10,
            toolName: "mcp__nabla-engine__nabla_build_agent",
            input: agentInput([{ id: "late_agent", name: "Late" }]),
          }),
        );

        // Message within 5 minutes closes card-closed-early.
        yield* TestClock.adjust(Duration.minutes(2));
        yield* insertUserMessage(sql, {
          threadId: THREAD_1,
          itemId: "msg-early",
          ordinal: 12,
          messageId: "typed-early",
        });

        // Message at 6 minutes marks card-wrote-after as wroteAfter without closing it.
        yield* TestClock.adjust(Duration.minutes(4));
        yield* insertUserMessage(sql, {
          threadId: THREAD_2,
          itemId: "msg-late",
          ordinal: 12,
          messageId: "typed-late",
        });

        const first = yield* service.list;
        expect(first.cards.map((card) => [card.itemId, card.wroteAfter])).toEqual([
          ["card-wrote-after", true],
        ]);

        // Closed card is persisted so subsequent reads skip it.
        const closedRows = yield* sql<{ readonly closed_reason: string | null }>`
          SELECT closed_reason FROM nabla_open_cards WHERE item_id = 'card-closed-early'
        `;
        expect(closedRows[0]?.closed_reason).toBe("later_message");

        // Own reply closes even after wroteAfter.
        yield* insertUserMessage(sql, {
          threadId: THREAD_2,
          itemId: "msg-reply",
          ordinal: 14,
          messageId: `${replyPrefix("card-wrote-after")}1`,
        });
        expect((yield* service.list).cards).toEqual([]);
      }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );

  it.effect(
    "leaves out a card whose reply waits in line, and brings it back when the reply is withdrawn",
    () =>
      Effect.gen(function* () {
        yield* TestClock.setTime(START_TIME);
        const sql = yield* SqlClient.SqlClient;
        const service = yield* OpenCards.makeOpenCards(sql);
        yield* insertThread(sql, { threadId: THREAD_1 });
        for (const [itemId, id] of [
          ["card-replied", "one"],
          ["card-beside", "two"],
        ] as const) {
          yield* service.observe(
            buildCardEvent({
              itemId,
              ordinal: 10,
              toolName: "mcp__nabla-engine__nabla_build_agent",
              input: agentInput([{ id, name: id }]),
            }),
          );
        }
        yield* TestClock.adjust(Duration.minutes(6));
        const listed = Effect.map(service.list, ({ cards }) =>
          cards.map(({ itemId }) => itemId).toSorted(),
        );
        expect(yield* listed).toEqual(["card-beside", "card-replied"]);

        const messageId = `${replyPrefix("card-replied")}1`;
        const reply = { threadId: THREAD_1, ordinal: 2, messageId } as const;
        yield* setQueuedRun(sql, { ...reply, status: "queued" });
        // Other words in line are no answer to either card yet.
        yield* setQueuedRun(sql, {
          threadId: THREAD_1,
          ordinal: 3,
          messageId: "typed-while-busy",
          status: "queued",
        });
        expect(yield* listed).toEqual(["card-beside"]);

        yield* setQueuedRun(sql, { ...reply, status: "cancelled" });
        expect(yield* listed).toEqual(["card-beside", "card-replied"]);

        yield* setQueuedRun(sql, { ...reply, status: "running" });
        yield* insertUserMessage(sql, {
          threadId: THREAD_1,
          itemId: "msg-reply",
          ordinal: 200,
          messageId,
        });
        expect(yield* listed).toEqual(["card-beside"]);
        const closed = yield* sql<{ readonly item_id: string; readonly closed_reason: string }>`
          SELECT item_id, closed_reason FROM nabla_open_cards WHERE closed_at IS NOT NULL
        `;
        expect(closed).toEqual([{ item_id: "card-replied", closed_reason: "answered" }]);
      }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );

  it.effect(
    "ignores nabla-ask, compaction and away messages for plans, and server messages for questions",
    () =>
      Effect.gen(function* () {
        yield* TestClock.setTime(START_TIME);
        const sql = yield* SqlClient.SqlClient;
        const service = yield* OpenCards.makeOpenCards(sql);
        yield* insertThread(sql, { threadId: THREAD_1 });
        yield* insertThread(sql, { threadId: THREAD_2 });

        yield* service.observe(
          buildCardEvent({
            itemId: "card-plan",
            threadId: THREAD_1,
            ordinal: 10,
            toolName: "mcp__nabla-engine__nabla_build_agent",
            input: agentInput([{ id: "a1", name: "Agent One" }]),
          }),
        );
        yield* service.observe(
          buildCardEvent({
            itemId: "card-question",
            threadId: THREAD_2,
            ordinal: 10,
            toolName: "mcp__nabla-engine__nabla_build_ask",
            input: askInput("Which database?"),
          }),
        );

        yield* TestClock.adjust(Duration.minutes(1));
        yield* insertUserMessage(sql, {
          threadId: THREAD_1,
          itemId: "m-ask",
          ordinal: 11,
          messageId: `${ASK_PREFIX}card-plan:tool:1`,
        });
        yield* insertUserMessage(sql, {
          threadId: THREAD_1,
          itemId: "m-compact",
          ordinal: 12,
          messageId: "compact-1",
          idleCompaction: "onReturn",
        });
        yield* insertUserMessage(sql, {
          threadId: THREAD_1,
          itemId: "m-away",
          ordinal: 13,
          messageId: `${AWAY_PREFIX}1`,
        });
        yield* insertUserMessage(sql, {
          threadId: THREAD_1,
          itemId: "m-mobile",
          ordinal: 14,
          messageId: "mobile-1",
          creationSource: "mobile",
        });
        yield* insertUserMessage(sql, {
          threadId: THREAD_2,
          itemId: "m-server",
          ordinal: 11,
          messageId: "routine-round-1",
          creationSource: "server",
        });
        yield* insertUserMessage(sql, {
          threadId: THREAD_2,
          itemId: "m-q-compact",
          ordinal: 12,
          messageId: "q-compact",
          idleCompaction: "beforeCacheExpires",
        });

        yield* TestClock.adjust(Duration.minutes(5));
        const open = yield* service.list;
        expect(open.cards.map((card) => [card.itemId, card.wroteAfter, card.question])).toEqual([
          ["card-question", false, "Which database?"],
          ["card-plan", false, undefined],
        ]);

        // Any person message (even after 5 minutes or from away/mobile) answers a question card.
        yield* TestClock.adjust(Duration.minutes(2));
        yield* insertUserMessage(sql, {
          threadId: THREAD_2,
          itemId: "m-human-answer",
          ordinal: 15,
          messageId: `${AWAY_PREFIX}answer`,
          creationSource: "web",
        });
        expect((yield* service.list).cards.map((card) => card.itemId)).toEqual(["card-plan"]);
      }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );

  it.effect("supersedes overlapping cards and keeps non-overlapping cards open", () =>
    Effect.gen(function* () {
      yield* TestClock.setTime(START_TIME);
      const sql = yield* SqlClient.SqlClient;
      const service = yield* OpenCards.makeOpenCards(sql);
      yield* insertThread(sql, { threadId: THREAD_1 });

      // Agent cards: overlapping id supersedes, disjoint id stays.
      yield* service.observe(
        buildCardEvent({
          itemId: "agent-old",
          ordinal: 10,
          toolName: "mcp__nabla-engine__nabla_build_agent",
          input: agentInput([{ id: "cad", name: "CAD" }]),
        }),
      );
      yield* service.observe(
        buildCardEvent({
          itemId: "agent-other",
          ordinal: 11,
          toolName: "mcp__nabla-engine__nabla_build_agent",
          input: agentInput([{ id: "writer", name: "Writer" }]),
        }),
      );
      yield* service.observe(
        buildCardEvent({
          itemId: "agent-new",
          ordinal: 12,
          toolName: "mcp__nabla-engine__nabla_build_agent",
          input: agentInput([{ id: "cad", name: "CAD v2" }]),
        }),
      );

      // Swarm always supersedes earlier swarm in same thread.
      yield* service.observe(
        buildCardEvent({
          itemId: "swarm-1",
          ordinal: 13,
          toolName: "mcp__nabla-engine__nabla_build_swarm",
          input: { question: "Go?", title: "First swarm", goal: "g", doneWhen: ["tests pass"] },
        }),
      );
      yield* service.observe(
        buildCardEvent({
          itemId: "swarm-2",
          ordinal: 14,
          toolName: "mcp__nabla-engine__nabla_build_swarm",
          input: { question: "Go?", title: "Second swarm", goal: "g2", doneWhen: ["tests pass"] },
        }),
      );

      // Question supersedes only when question text matches.
      yield* service.observe(
        buildCardEvent({
          itemId: "ask-1",
          ordinal: 15,
          toolName: "mcp__nabla-engine__nabla_build_ask",
          input: askInput("Use SQLite?"),
        }),
      );
      yield* service.observe(
        buildCardEvent({
          itemId: "ask-diff",
          ordinal: 16,
          toolName: "mcp__nabla-engine__nabla_build_ask",
          input: askInput("Use Postgres?"),
        }),
      );
      yield* service.observe(
        buildCardEvent({
          itemId: "ask-same",
          ordinal: 17,
          toolName: "mcp__nabla-engine__nabla_build_ask",
          input: askInput("Use SQLite?"),
        }),
      );

      yield* TestClock.adjust(Duration.minutes(6));
      const ids = (yield* service.list).cards.map((card) => card.itemId).toSorted();
      expect(ids).toEqual(["agent-new", "agent-other", "ask-diff", "ask-same", "swarm-2"]);
    }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );

  it.effect(
    "supports dismiss, 7-day TTL, 8-day prune, archive/delete handling, and survives restart",
    () =>
      Effect.gen(function* () {
        yield* TestClock.setTime(START_TIME);
        const sql = yield* SqlClient.SqlClient;
        const firstService = yield* OpenCards.makeOpenCards(sql);
        yield* insertThread(sql, { threadId: THREAD_1, title: "Active" });
        yield* insertThread(sql, { threadId: THREAD_2, title: "To archive" });
        const deletedThread = ThreadId.make("thread-deleted");
        yield* insertThread(sql, { threadId: deletedThread, title: "To delete" });

        yield* firstService.observe(
          buildCardEvent({
            itemId: "card-keep",
            threadId: THREAD_1,
            ordinal: 5,
            toolName: "mcp__nabla-engine__nabla_build_provider",
            input: { provider: "DeepSeek" },
          }),
        );
        yield* firstService.observe(
          buildCardEvent({
            itemId: "card-dismiss",
            threadId: THREAD_1,
            ordinal: 6,
            toolName: "mcp__nabla-engine__nabla_build_provider",
            input: { provider: "Grok Build" },
          }),
        );
        yield* firstService.observe(
          buildCardEvent({
            itemId: "card-archived",
            threadId: THREAD_2,
            ordinal: 5,
            toolName: "mcp__nabla-engine__nabla_build_provider",
            input: { provider: "OpenRouter" },
          }),
        );
        yield* firstService.observe(
          buildCardEvent({
            itemId: "card-deleted",
            threadId: deletedThread,
            ordinal: 5,
            toolName: "mcp__nabla-engine__nabla_build_provider",
            input: { provider: "xAI" },
          }),
        );

        // Fresh service instance over the same SQLite database simulates an engine restart.
        const restarted = yield* OpenCards.makeOpenCards(sql);
        yield* TestClock.adjust(Duration.minutes(6));

        const dismissed = yield* restarted.dismiss(TurnItemId.make("card-dismiss"));
        expect(dismissed).toEqual({ itemId: TurnItemId.make("card-dismiss"), dismissed: true });
        expect(yield* restarted.dismiss(TurnItemId.make("card-dismiss"))).toEqual({
          itemId: TurnItemId.make("card-dismiss"),
          dismissed: false,
        });

        // Archive THREAD_2, delete deletedThread.
        const nowIso = DateTime.formatIso(yield* DateTime.now);
        yield* sql`
          UPDATE orchestration_v2_projection_threads SET archived_at = ${nowIso}
          WHERE thread_id = ${THREAD_2}
        `;
        yield* sql`
          UPDATE orchestration_v2_projection_threads SET deleted_at = ${nowIso}
          WHERE thread_id = ${deletedThread}
        `;

        expect((yield* restarted.list).cards.map((card) => card.itemId)).toEqual(["card-keep"]);

        // Deleted thread's card row is deleted; archived thread's row remains for unarchive.
        const remainingIds = (yield* sql<{
          readonly item_id: string;
        }>`SELECT item_id FROM nabla_open_cards`)
          .map((row) => row.item_id)
          .toSorted();
        expect(remainingIds).toEqual(["card-archived", "card-dismiss", "card-keep"]);

        // Unarchiving THREAD_2 restores its card.
        yield* sql`
          UPDATE orchestration_v2_projection_threads SET archived_at = NULL
          WHERE thread_id = ${THREAD_2}
        `;
        expect((yield* restarted.list).cards.map((card) => card.itemId).toSorted()).toEqual([
          "card-archived",
          "card-keep",
        ]);

        // Past 7 days: excluded from list.
        yield* TestClock.adjust(Duration.days(7));
        expect((yield* restarted.list).cards).toEqual([]);

        // Past 8 days: writing a new card prunes rows older than 8 days.
        yield* TestClock.adjust(Duration.days(2));
        yield* restarted.observe(
          buildCardEvent({
            itemId: "card-fresh",
            threadId: THREAD_1,
            ordinal: 20,
            toolName: "mcp__nabla-engine__nabla_build_provider",
            input: { provider: "Sakana" },
          }),
        );
        const afterPrune = (yield* sql<{
          readonly item_id: string;
        }>`SELECT item_id FROM nabla_open_cards`).map((row) => row.item_id);
        expect(afterPrune).toEqual(["card-fresh"]);
      }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );

  it.effect("strips control characters and newlines and clamps long names and counts", () =>
    Effect.gen(function* () {
      yield* TestClock.setTime(START_TIME);
      const sql = yield* SqlClient.SqlClient;
      const service = yield* OpenCards.makeOpenCards(sql);
      yield* insertThread(sql, {
        threadId: THREAD_1,
        title: `Line one\nLine two\u0007\t${"x".repeat(250)}`,
      });

      const changes = Array.from({ length: 12 }, (_, index) => ({
        id: `agent_${index}`,
        action: "edit" as const,
        name: `Name ${index} ${"z".repeat(60)}`,
      }));
      yield* service.observe(
        buildCardEvent({
          itemId: "card-many",
          ordinal: 5,
          toolName: "mcp__nabla-engine__nabla_change_agents",
          input: { changes },
        }),
      );
      // Direct row with raw control characters and oversized fields must also sanitize on read.
      yield* sql`
        INSERT INTO nabla_open_cards (
          item_id, thread_id, instance_id, tool, names_json, match_keys_json,
          item_count, question, ordinal, checked_ordinal, wrote_after, shown_at
        )
        VALUES (
          'card-raw',
          ${THREAD_1},
          ${INSTANCE_1},
          'nabla_build_ask',
          ${JSON.stringify([`Bad\r\n\u0007name ${"a".repeat(120)}`])},
          '[]',
          1,
          ${`Ask\nwith\u0000ctrl ${"q".repeat(240)}`},
          6,
          6,
          0,
          ${START_TIME}
        )
      `;
      expect(OpenCards.sanitizeCardText("Hello\r\n\u0000\u001fworld", 20)).toBe("Hello world");
      expect(OpenCards.sanitizeCardText("a".repeat(250), 200).length).toBe(200);

      yield* TestClock.adjust(Duration.minutes(6));
      const listed = (yield* service.list).cards;
      const many = listed.find((entry) => entry.itemId === "card-many");
      const raw = listed.find((entry) => entry.itemId === "card-raw");
      expect(many).toBeDefined();
      expect(many!.count).toBe(12);
      expect(many!.names).toHaveLength(8);
      for (const name of many!.names) {
        expect(name.length).toBeLessThanOrEqual(80);
      }
      expect(many!.threadTitle.length).toBeLessThanOrEqual(200);
      expect(many!.threadTitle).not.toMatch(/[\u0000-\u001f\u007f]/u);
      expect(raw).toBeDefined();
      expect(raw!.names[0]!.length).toBeLessThanOrEqual(80);
      expect(raw!.names[0]!).not.toMatch(/[\u0000-\u001f\u007f]/u);
      expect(raw!.question!.length).toBeLessThanOrEqual(200);
      expect(raw!.question!).not.toMatch(/[\u0000-\u001f\u007f]/u);
    }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );

  it.effect("ignores non-card events without querying or creating tables", () =>
    Effect.gen(function* () {
      yield* TestClock.setTime(START_TIME);
      const sql = yield* SqlClient.SqlClient;
      const service = yield* OpenCards.makeOpenCards(sql);
      const streamingAssistant = {
        id: EventId.make("event:stream-1"),
        type: "turn-item.updated",
        threadId: THREAD_1,
        occurredAt: DateTime.makeUnsafe(START_TIME),
        payload: {
          id: TurnItemId.make("msg-1"),
          threadId: THREAD_1,
          ordinal: 1,
          type: "assistant_message",
          status: "running",
          messageId: MessageId.make("m1"),
          text: "streaming chunk",
          streaming: true,
          updatedAt: DateTime.makeUnsafe(START_TIME),
        },
      } as unknown as OrchestrationV2DomainEvent;

      yield* service.observe(streamingAssistant);
      const tables = yield* sql<{ readonly name: string }>`
        SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'nabla_open_cards'
      `;
      expect(tables).toEqual([]);
    }).pipe(Effect.provide(SqlitePersistence.layerMemory)),
  );
});

describe("OpenCards HTTP routes", () => {
  const emptyList: NablaOpenCardsResponse = { cards: [] };

  const serve = Effect.gen(function* () {
    const called: Array<string> = [];
    const services = yield* Layer.build(
      HttpRouter.serve(
        OpenCards.layerRoutes.pipe(
          HttpRouter.provideRequest(
            Layer.mergeAll(
              Layer.mock(EmbedTicket.EmbedTicket)({
                verifySecret: (presented) =>
                  presented !== undefined && Redacted.value(presented) === SECRET
                    ? Effect.void
                    : Effect.fail(
                        new EmbedTicket.NablaEmbedSecretRejectedError({ reason: "mismatch" }),
                      ),
              }),
              Layer.mock(OpenCards.OpenCards)({
                list: Effect.sync(() => {
                  called.push("list");
                  return emptyList;
                }),
                dismiss: (itemId) =>
                  Effect.sync(() => {
                    called.push(`dismiss:${itemId}`);
                    return { itemId, dismissed: true };
                  }),
                observe: () => Effect.void,
              }),
            ),
          ),
        ),
        { disableListenLog: true, disableLogger: true },
      ).pipe(Layer.provideMerge(NodeHttpServer.layerTest), Layer.provide(NodeServices.layer)),
    );
    return { called, client: Context.get(services, HttpClient.HttpClient) };
  });

  const withSecret = HttpClientRequest.setHeaders({ "x-nabla-embed-secret": SECRET });

  it.effect("lists and dismisses for Nabla's server and rejects bad bodies", () =>
    Effect.gen(function* () {
      const { called, client } = yield* serve;
      const listed = yield* client.execute(
        HttpClientRequest.get(NABLA_OPEN_CARDS_ROUTE).pipe(withSecret),
      );
      expect(listed.status).toBe(200);
      expect(listed.headers["cache-control"]).toBe("no-store");
      expect(yield* listed.json).toEqual(emptyList);

      const dismissed = yield* client.execute(
        HttpClientRequest.post(NABLA_OPEN_CARDS_DISMISS_ROUTE).pipe(
          withSecret,
          HttpClientRequest.bodyJsonUnsafe({ itemId: "item-1" }),
        ),
      );
      expect(dismissed.status).toBe(200);
      expect(dismissed.headers["cache-control"]).toBe("no-store");
      expect(yield* dismissed.json).toEqual({ itemId: "item-1", dismissed: true });

      for (const badBody of [{}, { itemId: "" }, { itemId: "ok", extra: true }]) {
        const refused = yield* client.execute(
          HttpClientRequest.post(NABLA_OPEN_CARDS_DISMISS_ROUTE).pipe(
            withSecret,
            HttpClientRequest.bodyJsonUnsafe(badBody),
          ),
        );
        expect(refused.status, JSON.stringify(badBody)).toBe(400);
      }
      expect(called).toEqual(["list", "dismiss:item-1"]);
    }),
  );

  it.effect("refuses missing secret, browser sessions, connection keys and proxied requests", () =>
    Effect.gen(function* () {
      const { called, client } = yield* serve;
      const cases = [
        [{}, 401],
        [{ "x-nabla-embed-secret": "synthetic-wrong-secret" }, 401],
        [{ "x-nabla-embed-secret": SECRET, cookie: "nabla_engine_session=synthetic-session" }, 401],
        [{ "x-nabla-embed-secret": SECRET, "x-nabla-connection-key": "synthetic-key" }, 401],
        [{ "x-nabla-embed-secret": SECRET, "x-forwarded-for": "203.0.113.9" }, 403],
        [{ "x-nabla-embed-secret": SECRET, "x-nabla-runtime-remote": "1" }, 403],
      ] as const;
      const requests = [
        HttpClientRequest.get(NABLA_OPEN_CARDS_ROUTE),
        HttpClientRequest.post(NABLA_OPEN_CARDS_DISMISS_ROUTE).pipe(
          HttpClientRequest.bodyJsonUnsafe({ itemId: "item-1" }),
        ),
      ];
      for (const request of requests) {
        for (const [headers, status] of cases) {
          const response = yield* client.execute(
            request.pipe(HttpClientRequest.setHeaders(headers)),
          );
          expect(response.status, `${request.method} ${JSON.stringify(headers)}`).toBe(status);
        }
      }
      expect(called).toEqual([]);
    }),
  );
});

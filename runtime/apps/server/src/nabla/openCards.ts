import {
  isNablaOpenCardTool,
  NABLA_OPEN_CARD_MAX_NAMES,
  NABLA_OPEN_CARD_NAME_MAX_CHARS,
  NABLA_OPEN_CARD_QUESTION_MAX_CHARS,
  NABLA_OPEN_CARD_TITLE_MAX_CHARS,
  NablaOpenCardDismissRequest,
  type NablaOpenCard,
  type NablaOpenCardDismissResponse,
  type NablaOpenCardsResponse,
  type NablaOpenCardTool,
  type OrchestrationV2DomainEvent,
  ProviderInstanceId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import {
  buildCallOf,
  buildToolOf,
  classifyCardMessage,
  type NablaBuildCall,
  replyPrefix,
} from "@nabla-engine/shared/nablaBuildCards";
import * as NodeSqliteClient from "@nabla-engine/shared/nodeSqliteClient";
import * as Clock from "effect/Clock";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import * as SqlClient from "effect/sql/SqlClient";
import type { SqlError } from "effect/sql/SqlError";
import * as Stream from "effect/Stream";
import { HttpRouter, HttpServerRequest } from "effect/http";

import * as ThreadManagement from "../orchestration-v2/ThreadManagementService.ts";
import { forkParked } from "../serverActivation.ts";
import { NABLA_OPEN_CARDS_DISMISS_ROUTE, NABLA_OPEN_CARDS_ROUTE } from "./corsFreeRoutes.ts";
import * as NablaHttp from "./http.ts";

export const OPEN_CARD_WAIT_MS = 5 * 60 * 1_000;
export const OPEN_CARD_TTL_MS = 7 * 24 * 60 * 60 * 1_000;
export const OPEN_CARD_PRUNE_MS = 8 * 24 * 60 * 60 * 1_000;

const CONTROL_AND_NEWLINE = /[\u0000-\u001f\u007f-\u009f\r\n]+/gu;
const WILDCARD_MATCH_KEY = "*";

/** Strips control characters and newlines from agent-written card labels and clamps their length. */
export function sanitizeCardText(raw: string, maxChars: number): string {
  const cleaned = raw.replace(CONTROL_AND_NEWLINE, " ").replace(/\s+/gu, " ").trim();
  if (cleaned.length <= maxChars) return cleaned;
  return cleaned
    .slice(0, maxChars)
    .replace(/[\uD800-\uDBFF]$/u, "")
    .trimEnd();
}

const cleanNames = (values: ReadonlyArray<string>): ReadonlyArray<string> => {
  const result: Array<string> = [];
  for (const raw of values) {
    if (result.length >= NABLA_OPEN_CARD_MAX_NAMES) break;
    const cleaned = sanitizeCardText(raw, NABLA_OPEN_CARD_NAME_MAX_CHARS);
    if (cleaned.length > 0) result.push(cleaned);
  }
  return result;
};

const nonEmptyLower = (values: ReadonlyArray<string>): ReadonlyArray<string> => {
  const seen = new Set<string>();
  for (const raw of values) {
    const cleaned = sanitizeCardText(raw, NABLA_OPEN_CARD_QUESTION_MAX_CHARS).toLowerCase();
    if (cleaned.length > 0) seen.add(cleaned);
  }
  return [...seen];
};

export interface ExtractedOpenCard {
  readonly itemId: TurnItemId;
  readonly threadId: ThreadId;
  readonly instanceId: ProviderInstanceId | null;
  readonly tool: NablaOpenCardTool;
  readonly names: ReadonlyArray<string>;
  readonly matchKeys: ReadonlyArray<string>;
  readonly count: number;
  readonly question: string | null;
  readonly ordinal: number;
}

type OpenCardBuildCall = Exclude<NablaBuildCall, { readonly tool: "nabla_build_summary" }>;

function summarizeBuildCall(call: OpenCardBuildCall): {
  readonly names: ReadonlyArray<string>;
  readonly matchKeys: ReadonlyArray<string>;
  readonly count: number;
  readonly question: string | null;
} {
  switch (call.tool) {
    case "nabla_build_ask": {
      const question = sanitizeCardText(call.input.question, NABLA_OPEN_CARD_QUESTION_MAX_CHARS);
      return {
        names: [],
        matchKeys: question.length > 0 ? [question.toLowerCase()] : [],
        count: 1,
        question,
      };
    }
    case "nabla_build_agent":
      return {
        names: cleanNames(call.input.agents.map((agent) => agent.name || agent.id)),
        matchKeys: nonEmptyLower(call.input.agents.map((agent) => agent.id)),
        count: call.input.agents.length,
        question: null,
      };
    case "nabla_change_agents": {
      const teams = call.input.teams ?? [];
      return {
        names: cleanNames([
          ...call.input.changes.map((change) => change.name || change.id),
          ...teams.map((team) => team.name || team.id),
        ]),
        matchKeys: nonEmptyLower([
          ...call.input.changes.map((change) => `agent:${change.id}`),
          ...teams.map((team) => `team:${team.id}`),
        ]),
        count: call.input.changes.length + teams.length,
        question: null,
      };
    }
    case "nabla_build_team":
      return {
        names: cleanNames([call.input.name || call.input.id]),
        matchKeys: nonEmptyLower([
          call.input.id,
          ...(call.input.workflow ? [call.input.workflow.id] : []),
        ]),
        count: 1,
        question: null,
      };
    case "nabla_build_workflow":
      return {
        names: cleanNames([call.input.name || call.input.id]),
        matchKeys: nonEmptyLower([call.input.id]),
        count: 1,
        question: null,
      };
    case "nabla_build_tools":
      return {
        names: cleanNames(call.input.tools.map((tool) => tool.name || tool.id)),
        matchKeys: nonEmptyLower(call.input.tools.map((tool) => tool.id)),
        count: call.input.tools.length,
        question: null,
      };
    case "nabla_build_evals":
      return {
        names: cleanNames(call.input.evals.map((entry) => entry.name || entry.id)),
        matchKeys: nonEmptyLower(call.input.evals.map((entry) => entry.id)),
        count: call.input.evals.length,
        question: null,
      };
    case "nabla_build_swarm":
      return {
        names: cleanNames([call.input.title]),
        matchKeys: [WILDCARD_MATCH_KEY],
        count: 1,
        question: null,
      };
    case "nabla_build_test":
      return {
        names: cleanNames([call.input.name || call.input.agent]),
        matchKeys: [WILDCARD_MATCH_KEY],
        count: 1,
        question: null,
      };
    case "nabla_build_provider":
      return {
        names: cleanNames([call.input.provider]),
        matchKeys: nonEmptyLower([call.input.provider]),
        count: 1,
        question: null,
      };
  }
}

/** Fast event filter: rejects streaming and non-card events without touching SQLite. */
export function extractOpenCardFromEvent(
  event: OrchestrationV2DomainEvent,
): ExtractedOpenCard | undefined {
  if (event.type !== "turn-item.updated") return undefined;
  const item = event.payload;
  if (item.type !== "dynamic_tool" || item.status !== "completed") return undefined;
  if (item.threadId !== event.threadId) return undefined;
  const tool = buildToolOf(item);
  if (tool === undefined || !isNablaOpenCardTool(tool)) return undefined;
  const parsed = buildCallOf(item);
  if (parsed === null || parsed.tool === "nabla_build_summary") return undefined;
  const summary = summarizeBuildCall(parsed);
  return {
    itemId: item.id,
    threadId: event.threadId,
    instanceId: event.providerInstanceId ?? null,
    tool: parsed.tool,
    names: summary.names,
    matchKeys: summary.matchKeys,
    count: summary.count,
    question: summary.question,
    ordinal: item.ordinal,
  };
}

export function matchKeysOverlap(
  left: ReadonlyArray<string>,
  right: ReadonlyArray<string>,
): boolean {
  if (left.includes(WILDCARD_MATCH_KEY) || right.includes(WILDCARD_MATCH_KEY)) return true;
  if (left.length === 0 || right.length === 0) return false;
  const set = new Set(left);
  return right.some((key) => set.has(key));
}

const StringArrayJson = Schema.fromJsonString(Schema.Array(Schema.String));
const encodeStringArray = Schema.encodeSync(StringArrayJson);
const decodeStringArray = Schema.decodeUnknownOption(StringArrayJson);

function parseStringArray(raw: string): ReadonlyArray<string> {
  return Option.getOrElse(decodeStringArray(raw), () => []);
}

interface OpenCardCandidateRow {
  readonly item_id: string;
  readonly thread_id: string;
  readonly instance_id: string | null;
  readonly tool: string;
  readonly names_json: string;
  readonly item_count: number;
  readonly question: string | null;
  readonly ordinal: number;
  readonly checked_ordinal: number;
  readonly wrote_after: number;
  readonly shown_at: number;
  readonly existing_thread_id: string | null;
  readonly thread_title: string | null;
  readonly thread_archived_at: string | null;
  readonly thread_deleted_at: string | null;
  readonly thread_instance_id: string | null;
  readonly thread_delegated_from: string | null;
  readonly thread_link_origin: string | null;
  readonly thread_relationship: string | null;
}

interface UserMessageRow {
  readonly ordinal: number;
  readonly updated_at: string;
  readonly started_at: string | null;
  readonly message_id: string | null;
  readonly created_by: string | null;
  readonly creation_source: string | null;
  readonly idle_compaction: string | null;
}

export class OpenCards extends Context.Service<
  OpenCards,
  {
    readonly observe: (event: OrchestrationV2DomainEvent) => Effect.Effect<void>;
    readonly list: Effect.Effect<NablaOpenCardsResponse, SqlError>;
    readonly dismiss: (itemId: TurnItemId) => Effect.Effect<NablaOpenCardDismissResponse, SqlError>;
  }
>()("@nabla-engine/server/nabla/openCards") {}

/**
 * Tracks unanswered builder plan and question cards in `nabla_open_cards` without touching
 * upstream migrations or projection stores (D912).
 */
export const makeOpenCards = Effect.fn("OpenCards.make")(function* (sql: SqlClient.SqlClient) {
  const initLock = yield* Semaphore.make(1);
  let tablesReady = false;

  const ensureTables: Effect.Effect<void, SqlError> = Effect.suspend(() =>
    tablesReady
      ? Effect.void
      : initLock.withPermits(1)(
          Effect.suspend(() =>
            tablesReady
              ? Effect.void
              : Effect.gen(function* () {
                  yield* sql`
                    CREATE TABLE IF NOT EXISTS nabla_open_cards (
                      item_id TEXT PRIMARY KEY,
                      thread_id TEXT NOT NULL,
                      instance_id TEXT,
                      tool TEXT NOT NULL,
                      names_json TEXT NOT NULL,
                      match_keys_json TEXT NOT NULL,
                      item_count INTEGER NOT NULL,
                      question TEXT,
                      ordinal INTEGER NOT NULL,
                      checked_ordinal INTEGER NOT NULL,
                      wrote_after INTEGER NOT NULL DEFAULT 0,
                      shown_at INTEGER NOT NULL,
                      closed_at INTEGER,
                      closed_reason TEXT
                    )
                  `;
                  yield* sql`
                    CREATE INDEX IF NOT EXISTS idx_nabla_open_cards_open
                    ON nabla_open_cards (shown_at DESC)
                    WHERE closed_at IS NULL
                  `;
                  yield* sql`
                    CREATE INDEX IF NOT EXISTS idx_nabla_open_cards_thread_tool_open
                    ON nabla_open_cards (thread_id, tool)
                    WHERE closed_at IS NULL
                  `;
                  tablesReady = true;
                }),
          ),
        ),
  );

  const recordCard = Effect.fn("OpenCards.recordCard")(function* (card: ExtractedOpenCard) {
    yield* ensureTables;
    const now = yield* Clock.currentTimeMillis;
    const pruneBefore = now - OPEN_CARD_PRUNE_MS;
    yield* sql`
      DELETE FROM nabla_open_cards
      WHERE shown_at < ${pruneBefore}
    `;
    yield* sql`
      INSERT OR IGNORE INTO nabla_open_cards (
        item_id,
        thread_id,
        instance_id,
        tool,
        names_json,
        match_keys_json,
        item_count,
        question,
        ordinal,
        checked_ordinal,
        wrote_after,
        shown_at
      )
      VALUES (
        ${card.itemId},
        ${card.threadId},
        ${card.instanceId},
        ${card.tool},
        ${encodeStringArray(card.names)},
        ${encodeStringArray(card.matchKeys)},
        ${card.count},
        ${card.question},
        ${card.ordinal},
        ${card.ordinal},
        0,
        ${now}
      )
    `;
    const earlier = yield* sql<{ readonly item_id: string; readonly match_keys_json: string }>`
      SELECT item_id, match_keys_json
      FROM nabla_open_cards
      WHERE thread_id = ${card.threadId}
        AND tool = ${card.tool}
        AND closed_at IS NULL
        AND item_id != ${card.itemId}
        AND ordinal <= ${card.ordinal}
    `.pipe(NodeSqliteClient.readOnly);
    for (const row of earlier) {
      if (!matchKeysOverlap(parseStringArray(row.match_keys_json), card.matchKeys)) continue;
      yield* sql`
        UPDATE nabla_open_cards
        SET closed_at = ${now}, closed_reason = 'superseded'
        WHERE item_id = ${row.item_id}
          AND closed_at IS NULL
      `;
    }
  });

  // Untraced because it runs on every domain event on the hot stream path.
  const observe = Effect.fnUntraced(function* (event: OrchestrationV2DomainEvent) {
    const card = extractOpenCardFromEvent(event);
    if (card === undefined) return;
    yield* recordCard(card).pipe(
      Effect.catch((error) =>
        Effect.logWarning("Could not record open builder card", {
          itemId: card.itemId,
          threadId: card.threadId,
          error: error.message,
        }),
      ),
    );
  });

  const list = Effect.gen(function* () {
    yield* ensureTables;
    const now = yield* Clock.currentTimeMillis;
    const maxShownAt = now - OPEN_CARD_WAIT_MS;
    const minShownAt = now - OPEN_CARD_TTL_MS;

    const rows = yield* sql<OpenCardCandidateRow>`
      SELECT
        card.item_id,
        card.thread_id,
        card.instance_id,
        card.tool,
        card.names_json,
        card.item_count,
        card.question,
        card.ordinal,
        card.checked_ordinal,
        card.wrote_after,
        card.shown_at,
        thread.thread_id AS existing_thread_id,
        thread.title AS thread_title,
        thread.archived_at AS thread_archived_at,
        thread.deleted_at AS thread_deleted_at,
        CASE WHEN json_valid(thread.payload_json)
          THEN json_extract(thread.payload_json, '$.providerInstanceId') END AS thread_instance_id,
        CASE WHEN json_valid(thread.payload_json)
          THEN json_extract(thread.payload_json, '$.delegatedFrom') END AS thread_delegated_from,
        CASE WHEN json_valid(thread.payload_json)
          THEN json_extract(thread.payload_json, '$.linkOrigin') END AS thread_link_origin,
        CASE WHEN json_valid(thread.payload_json)
          THEN json_extract(thread.payload_json, '$.lineage.relationshipToParent') END AS thread_relationship
      FROM nabla_open_cards AS card
      LEFT JOIN orchestration_v2_projection_threads AS thread
        ON thread.thread_id = card.thread_id
      WHERE card.closed_at IS NULL
        AND card.shown_at <= ${maxShownAt}
        AND card.shown_at > ${minShownAt}
      ORDER BY card.shown_at DESC, card.item_id DESC
    `.pipe(NodeSqliteClient.readOnly);

    const toDelete: Array<string> = [];
    const toClose: Array<{ readonly itemId: string; readonly reason: string }> = [];
    const toAdvance: Array<{
      readonly itemId: string;
      readonly checkedOrdinal: number;
      readonly wroteAfter: boolean;
    }> = [];
    const activeRows: Array<OpenCardCandidateRow & { readonly tool: NablaOpenCardTool }> = [];
    const minOrdinalByThread = new Map<string, number>();

    for (const row of rows) {
      if (row.existing_thread_id === null || row.thread_deleted_at !== null) {
        toDelete.push(row.item_id);
        continue;
      }
      if (row.thread_archived_at !== null) continue;
      if (
        row.thread_delegated_from !== null ||
        row.thread_link_origin !== null ||
        row.thread_relationship === "subagent"
      ) {
        toClose.push({ itemId: row.item_id, reason: "not_interactive" });
        continue;
      }
      if (!isNablaOpenCardTool(row.tool)) {
        toClose.push({ itemId: row.item_id, reason: "invalid_tool" });
        continue;
      }
      activeRows.push({ ...row, tool: row.tool });
      const prev = minOrdinalByThread.get(row.thread_id);
      if (prev === undefined || row.checked_ordinal < prev) {
        minOrdinalByThread.set(row.thread_id, row.checked_ordinal);
      }
    }

    const messagesByThread = new Map<string, ReadonlyArray<UserMessageRow>>();
    // Until its turn starts, a message that waits in line is only a run, not an item of the chat.
    const waitingByThread = new Map<string, ReadonlyArray<string>>();
    for (const [threadId, minOrdinal] of minOrdinalByThread) {
      const messages = yield* sql<UserMessageRow>`
        SELECT
          ordinal,
          updated_at,
          json_extract(payload_json, '$.startedAt') AS started_at,
          json_extract(payload_json, '$.messageId') AS message_id,
          json_extract(payload_json, '$.createdBy') AS created_by,
          json_extract(payload_json, '$.creationSource') AS creation_source,
          json_extract(payload_json, '$.idleCompaction') AS idle_compaction
        FROM orchestration_v2_projection_turn_items
          INDEXED BY orchestration_v2_projection_turn_items_user_message_idx
        WHERE thread_id = ${threadId}
          AND type = 'user_message'
          AND ordinal > ${minOrdinal}
          AND json_valid(payload_json)
        ORDER BY ordinal ASC, turn_item_id ASC
      `.pipe(NodeSqliteClient.readOnly);
      messagesByThread.set(threadId, messages);
      const waiting = yield* sql<{ readonly message_id: string | null }>`
        SELECT json_extract(payload_json, '$.userMessageId') AS message_id
        FROM orchestration_v2_projection_runs
        WHERE thread_id = ${threadId}
          AND status = 'queued'
          AND json_valid(payload_json)
      `.pipe(NodeSqliteClient.readOnly);
      waitingByThread.set(
        threadId,
        waiting.flatMap(({ message_id }) => (message_id === null ? [] : [message_id])),
      );
    }

    const cards: Array<NablaOpenCard> = [];
    for (const row of activeRows) {
      const messages = messagesByThread.get(row.thread_id) ?? [];
      let closedReason: string | null = null;
      let wroteAfter = row.wrote_after !== 0;
      let maxCheckedOrdinal = row.checked_ordinal;
      const cardRef = { itemId: row.item_id, tool: row.tool };
      for (const message of messages) {
        if (message.ordinal <= row.checked_ordinal) continue;
        if (message.ordinal > maxCheckedOrdinal) maxCheckedOrdinal = message.ordinal;
        if (
          message.message_id === null ||
          message.created_by === null ||
          message.creation_source === null
        ) {
          continue;
        }
        const relation = classifyCardMessage(cardRef, {
          messageId: message.message_id,
          createdBy: message.created_by,
          creationSource: message.creation_source,
          idleCompaction: message.idle_compaction,
        });
        if (relation === "ignore") continue;
        if (relation === "reply") {
          closedReason = "answered";
          break;
        }
        if (row.tool === "nabla_build_ask") {
          closedReason = "answered";
          break;
        }
        const messageMs = Date.parse(message.started_at ?? message.updated_at);
        if (Number.isFinite(messageMs) && messageMs - row.shown_at < OPEN_CARD_WAIT_MS) {
          closedReason = "later_message";
          break;
        }
        wroteAfter = true;
      }
      if (closedReason !== null) {
        toClose.push({ itemId: row.item_id, reason: closedReason });
        continue;
      }
      if (maxCheckedOrdinal > row.checked_ordinal || (wroteAfter && row.wrote_after === 0)) {
        toAdvance.push({
          itemId: row.item_id,
          checkedOrdinal: maxCheckedOrdinal,
          wroteAfter,
        });
      }
      // Answered, but the agent still works. Left out and not closed: withdrawing the reply opens
      // the card again.
      const own = replyPrefix(row.item_id);
      if (waitingByThread.get(row.thread_id)?.some((messageId) => messageId.startsWith(own))) {
        continue;
      }
      const instanceId = row.instance_id ?? row.thread_instance_id;
      const names = cleanNames(parseStringArray(row.names_json));
      const question =
        row.tool === "nabla_build_ask"
          ? sanitizeCardText(row.question ?? "", NABLA_OPEN_CARD_QUESTION_MAX_CHARS)
          : undefined;
      cards.push({
        itemId: TurnItemId.make(row.item_id),
        threadId: ThreadId.make(row.thread_id),
        threadTitle: sanitizeCardText(row.thread_title ?? "", NABLA_OPEN_CARD_TITLE_MAX_CHARS),
        instanceId: instanceId === null ? null : ProviderInstanceId.make(instanceId),
        tool: row.tool,
        names,
        count: Math.max(0, row.item_count),
        ...(question !== undefined ? { question } : {}),
        shownAt: DateTime.formatIso(DateTime.makeUnsafe(row.shown_at)),
        wroteAfter,
      });
    }

    if (toDelete.length > 0 || toClose.length > 0 || toAdvance.length > 0) {
      yield* sql.withTransaction(
        Effect.gen(function* () {
          for (const itemId of toDelete) {
            yield* sql`
              DELETE FROM nabla_open_cards
              WHERE item_id = ${itemId}
            `;
          }
          for (const entry of toClose) {
            yield* sql`
              UPDATE nabla_open_cards
              SET closed_at = ${now}, closed_reason = ${entry.reason}
              WHERE item_id = ${entry.itemId}
                AND closed_at IS NULL
            `;
          }
          for (const entry of toAdvance) {
            yield* sql`
              UPDATE nabla_open_cards
              SET checked_ordinal = ${entry.checkedOrdinal}, wrote_after = ${entry.wroteAfter ? 1 : 0}
              WHERE item_id = ${entry.itemId}
                AND closed_at IS NULL
            `;
          }
        }),
      );
    }

    return { cards } satisfies NablaOpenCardsResponse;
  }).pipe(Effect.withSpan("OpenCards.list"));

  const dismiss = Effect.fn("OpenCards.dismiss")(function* (itemId: TurnItemId) {
    yield* ensureTables;
    const now = yield* Clock.currentTimeMillis;
    const updated = yield* sql<{ readonly item_id: string }>`
      UPDATE nabla_open_cards
      SET closed_at = ${now}, closed_reason = 'dismissed'
      WHERE item_id = ${itemId}
        AND closed_at IS NULL
      RETURNING item_id
    `;
    return {
      itemId,
      dismissed: updated.length > 0,
    } satisfies NablaOpenCardDismissResponse;
  });

  return OpenCards.of({ observe, list, dismiss });
});

export const layer = Layer.effect(
  OpenCards,
  Effect.flatMap(SqlClient.SqlClient, (sql) => makeOpenCards(sql)),
);

export const layerWatcher = Layer.effectDiscard(
  Effect.gen(function* () {
    const threads = yield* ThreadManagement.ThreadManagementService;
    const openCards = yield* OpenCards;
    yield* forkParked(
      Stream.runForEach(threads.streamDomainEvents, openCards.observe).pipe(
        Effect.ignoreCause({ log: true }),
        Effect.andThen(Effect.sleep(Duration.seconds(5))),
        Effect.forever,
      ),
    );
  }),
);

/** Interface 6a: Nabla's server lists and dismisses unanswered Chat cards. */
export const layerRoutes = Layer.mergeAll(
  HttpRouter.add(
    "GET",
    NABLA_OPEN_CARDS_ROUTE,
    Effect.gen(function* () {
      const request = yield* HttpServerRequest.HttpServerRequest;
      const refused = yield* NablaHttp.embedSecretOnlyRefusal(request);
      if (refused !== undefined) return refused;
      const outcome = yield* OpenCards.use((cards) => cards.list).pipe(Effect.result);
      if (outcome._tag === "Success") return NablaHttp.jsonResponse(outcome.success);
      yield* Effect.logWarning("Could not list open builder cards", {
        error: outcome.failure.message,
      });
      return NablaHttp.errorResponse(500, "open_cards_failed", "Could not list open cards.");
    }),
  ),
  HttpRouter.add(
    "POST",
    NABLA_OPEN_CARDS_DISMISS_ROUTE,
    Effect.gen(function* () {
      const request = yield* HttpServerRequest.HttpServerRequest;
      const refused = yield* NablaHttp.embedSecretOnlyRefusal(request);
      if (refused !== undefined) return refused;
      const body = yield* NablaHttp.decodeJsonBody(NablaOpenCardDismissRequest, request).pipe(
        Effect.result,
      );
      if (body._tag === "Failure") return body.failure;
      const outcome = yield* OpenCards.use((cards) => cards.dismiss(body.success.itemId)).pipe(
        Effect.result,
      );
      if (outcome._tag === "Success") return NablaHttp.jsonResponse(outcome.success);
      yield* Effect.logWarning("Could not dismiss open builder card", {
        itemId: body.success.itemId,
        error: outcome.failure.message,
      });
      return NablaHttp.errorResponse(500, "open_cards_failed", "Could not dismiss open card.");
    }),
  ),
);

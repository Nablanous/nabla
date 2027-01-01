import * as NodeSqlite from "node:sqlite";

import { assert, it } from "@effect/vitest";
import {
  EventId,
  MessageId,
  NodeId,
  type OrchestrationV2DomainEvent,
  ProjectId,
  ProviderInstanceId,
  ProviderSessionId,
  RunId,
  RuntimeRequestId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as SqlClient from "effect/sql/SqlClient";
import * as Statement from "effect/sql/Statement";

import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";

// What the app asks about chats all day long: every two seconds for their status, and for the
// sidebar's rows whenever one of them moves. A long chat must not make any of it slower.
const LEAD = ThreadId.make("thread:status-reads:lead");
const MEMBER = ThreadId.make("thread:status-reads:member");
const RESTING = ThreadId.make("thread:status-reads:resting");
const REQUEST = RuntimeRequestId.make("request:status-reads");
const SETTLED_ITEMS = 2_000;
const providerInstanceId = ProviderInstanceId.make("codex");
const modelSelection = { instanceId: providerInstanceId, model: "gpt-6" };
const runOf = (threadId: ThreadId) => RunId.make(`run:${threadId}`);
const nodeOf = (threadId: ThreadId) => NodeId.make(`node:${threadId}`);

// A lead at work whose member, also at work, waits for a person's answer, and a chat at rest.
const events = (now: DateTime.Utc): ReadonlyArray<OrchestrationV2DomainEvent> => {
  const at = (threadId: ThreadId) => ({ threadId, occurredAt: now });
  const item = (threadId: ThreadId, name: string, ordinal: number) => ({
    id: TurnItemId.make(`item:${threadId}:${name}`),
    threadId,
    runId: runOf(threadId),
    nodeId: nodeOf(threadId),
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal,
    title: null,
    startedAt: now,
    completedAt: null,
    updatedAt: now,
  });
  return [
    ...[LEAD, MEMBER, RESTING].map((threadId): OrchestrationV2DomainEvent => ({
      ...at(threadId),
      id: EventId.make(`event:${threadId}:thread`),
      type: "thread.created",
      payload: {
        id: threadId,
        projectId: ProjectId.make("project:status-reads"),
        title: "Status reads",
        providerInstanceId,
        modelSelection,
        createdBy: "user",
        creationSource: "web",
        runtimeMode: "full-access",
        interactionMode: "default",
        branch: null,
        worktreePath: null,
        activeProviderThreadId: null,
        lineage: {
          parentThreadId: threadId === MEMBER ? LEAD : null,
          relationshipToParent: threadId === MEMBER ? "subagent" : null,
          rootThreadId: threadId === MEMBER ? LEAD : threadId,
        },
        forkedFrom: null,
        createdAt: now,
        updatedAt: now,
        archivedAt: null,
        settledOverride: null,
        settledAt: null,
        lastVisitedAt: null,
        deletedAt: null,
      },
    })),
    ...[LEAD, MEMBER].flatMap((threadId): ReadonlyArray<OrchestrationV2DomainEvent> => [
      {
        ...at(threadId),
        id: EventId.make(`event:${threadId}:run`),
        type: "run.created",
        payload: {
          id: runOf(threadId),
          threadId,
          ordinal: 1,
          providerInstanceId,
          modelSelection,
          providerThreadId: null,
          userMessageId: MessageId.make(`message:${threadId}`),
          rootNodeId: nodeOf(threadId),
          activeAttemptId: null,
          status: "running",
          requestedAt: now,
          startedAt: now,
          completedAt: null,
          checkpointId: null,
          contextHandoffId: null,
        },
      },
      {
        ...at(threadId),
        id: EventId.make(`event:${threadId}:edit`),
        type: "turn-item.updated",
        payload: {
          ...item(threadId, "edit", 1),
          type: "file_change",
          status: "running",
          fileName: "example.ts",
        },
      },
    ]),
    {
      ...at(MEMBER),
      id: EventId.make("event:status-reads:card"),
      type: "turn-item.updated",
      payload: {
        // The newest item: whoever looks for it in order passes the whole chat.
        ...item(MEMBER, "card", SETTLED_ITEMS + 10),
        type: "approval_request",
        status: "waiting",
        requestId: REQUEST,
        requestKind: "command",
        prompt: "npm test",
      },
    },
    {
      ...at(MEMBER),
      id: EventId.make("event:status-reads:request"),
      type: "runtime-request.updated",
      payload: {
        id: REQUEST,
        nodeId: nodeOf(MEMBER),
        providerTurnId: null,
        nativeRequestRef: null,
        kind: "command",
        status: "pending",
        responseCapability: {
          type: "live",
          providerSessionId: ProviderSessionId.make("session:status-reads"),
        },
        createdAt: now,
        resolvedAt: null,
      },
    },
  ];
};

it.effect("reads the status of a long chat without walking its history", () =>
  Effect.gen(function* () {
    const store = yield* ProjectionStore.ProjectionStoreV2;
    const sql = yield* SqlClient.SqlClient;
    yield* Effect.forEach(events(yield* DateTime.now), (event) => store.apply(event), {
      discard: true,
    });
    // Finished work. Nothing decodes it, so the payload stays empty.
    for (const threadId of [LEAD, MEMBER, RESTING]) {
      yield* sql`
        WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ${SETTLED_ITEMS})
        INSERT INTO orchestration_v2_projection_turn_items
          (turn_item_id, thread_id, run_id, ordinal, type, status, updated_at, payload_json)
        SELECT 'settled:' || ${threadId} || i, ${threadId}, ${threadId === RESTING ? null : runOf(threadId)}, i + 1,
          CASE i % 3 WHEN 0 THEN 'command_execution' WHEN 1 THEN 'file_change' ELSE 'reasoning' END,
          'completed', '', '{}'
        FROM n
      `;
    }

    const sent: Record<string, Array<ReturnType<Statement.Statement<unknown>["compile"]>>> = {};
    const record = <A, E, R>(name: string, read: Effect.Effect<A, E, R>) => {
      const statements: (typeof sent)[string] = (sent[name] = []);
      return read.pipe(
        Effect.provideService(Statement.CurrentTransformer, (statement) => {
          statements.push(statement.compile());
          return Effect.succeed(statement);
        }),
      );
    };
    const statuses = yield* record(
      "the status",
      store.getThreadStatuses({ threadIds: [LEAD, MEMBER], runLimit: 5 }),
    );
    const delegated = yield* record(
      "what a member waits for",
      store.getDelegatedRequests({ threadIds: [LEAD] }),
    );
    yield* record("the sidebar", store.getShellSnapshot({ location: "active" }));
    yield* record("one row of it", store.getThreadShell(MEMBER));
    const index = yield* record("the list a window starts from", store.listActiveShellIndex());

    // They still find what waits and what runs.
    const card = TurnItemId.make(`item:${MEMBER}:card`);
    assert.deepEqual(
      [LEAD, MEMBER].map((threadId) => statuses.get(threadId)?.requestItems.map((item) => item.id)),
      [[], [card]],
    );
    assert.deepEqual(
      delegated.map((row) => [row.ownerThreadId, row.threadId, row.item?.id]),
      [[LEAD, MEMBER, card]],
    );
    assert.deepEqual(
      index.map((row) => [row.id, row.mayBeLive]),
      [
        [LEAD, true],
        [MEMBER, true],
        [RESTING, false],
      ],
    );

    // The same statements on the same chats with and without the finished work.
    const path = "file:/chat-status-reads?vfs=memdb";
    using copy = new NodeSqlite.DatabaseSync(path);
    yield* sql`VACUUM INTO ${path}`;
    const steps = (name: string) =>
      sent[name]!.reduce((total, [query, params]) => {
        const statement = copy.prepare(query);
        statement.all(...(params as ReadonlyArray<NodeSqlite.SQLInputValue>));
        return total + Number(statement.stat("vmStep"));
      }, 0);
    const long = Object.keys(sent).map((name) => [name, steps(name)] as const);
    copy.exec(
      "DELETE FROM orchestration_v2_projection_turn_items WHERE turn_item_id GLOB 'settled:*'",
    );
    for (const [name, cost] of long) {
      const short = steps(name);
      assert.isAbove(short, 0, name);
      assert.isAtMost(cost, short + 100, `${name} walks the finished work of the chat`);
    }
  }).pipe(
    Effect.provide(ProjectionStore.layer.pipe(Layer.provideMerge(SqlitePersistence.layerMemory))),
  ),
);

import { assert, describe, it } from "@effect/vitest";
import {
  ContextTransferId,
  GuestMessageId,
  MessageId,
  nablaRoutineTaskId,
  type OrchestrationV2ContextTransfer,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2TurnItem,
  ProviderThreadId,
  ProviderTurnId,
  RunId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";

import { idleThreadProjection, liveThreadShell } from "../mcp/McpToolAccess.testkit.ts";
import { hasUnreadWordsOfOthers } from "./wordsOfOthers.ts";

const threadId = ThreadId.make("thread-words");
const shell = liveThreadShell(threadId);
const at = (minute: number) => DateTime.makeUnsafe(minute * 60_000);
const session = (name: string) => ProviderThreadId.make(`session:${name}`);

interface Said {
  readonly by?: Partial<OrchestrationV2ConversationMessage>;
  readonly text?: string;
  /** Joins the turn this many minutes after it began. */
  readonly joins?: number;
  /** Was in the queue all the time, so the conversation has no line of it. */
  readonly waited?: boolean;
  readonly line?: Partial<Extract<OrchestrationV2TurnItem, { type: "user_message" }>>;
}
interface Turn {
  readonly status: OrchestrationV2Run["status"];
  readonly says?: ReadonlyArray<Said>;
  /** Minutes after the turn began at which the model did something. */
  readonly works?: ReadonlyArray<number>;
  /** The provider answered in words alone, as it does at a limit. */
  readonly answers?: boolean;
  /** The engine wrote a line of its own, as it does while it prepares the folder. */
  readonly prepared?: boolean;
  readonly run?: Partial<OrchestrationV2Run>;
}
interface Chat {
  readonly turns: ReadonlyArray<Turn>;
  readonly transfers?: ReadonlyArray<OrchestrationV2ContextTransfer>;
  readonly sideChat?: boolean;
}

const other = { createdBy: "user", creationSource: "server" } as const;
const line = (id: string, chat: ThreadId, runId: RunId, startedAt: DateTime.Utc) => ({
  id: TurnItemId.make(id),
  threadId: chat,
  runId,
  nodeId: null,
  providerThreadId: null,
  providerTurnId: null,
  nativeItemRef: null,
  parentItemId: null,
  ordinal: DateTime.toEpochMillis(startedAt) / 60_000,
  status: "completed" as const,
  title: null,
  startedAt,
  completedAt: startedAt,
  updatedAt: startedAt,
});

/** Every turn begins ten minutes after the one before it and ends within five. */
const recordsOf = (id: ThreadId, { turns, transfers = [], sideChat = false }: Chat) => {
  const runs: Array<OrchestrationV2Run> = [];
  const messages: Array<OrchestrationV2ConversationMessage> = [];
  const turnItems: Array<OrchestrationV2TurnItem> = [];
  turns.forEach(({ status, says = [{}], works = [], answers, prepared, run }, index) => {
    const began = index * 10;
    const runId = RunId.make(`${id}:${index}`);
    const providerTurnId = ProviderTurnId.make(`turn:${runId}`);
    const ended = status !== "running" && status !== "queued";
    runs.push({
      id: runId,
      threadId: id,
      ordinal: index + 1,
      providerInstanceId: shell.providerInstanceId,
      modelSelection: shell.modelSelection,
      providerThreadId: session("own"),
      userMessageId: MessageId.make(`${runId}:0`),
      rootNodeId: null,
      activeAttemptId: null,
      status,
      requestedAt: at(began),
      startedAt: at(began),
      completedAt: ended ? at(began + 5) : null,
      checkpointId: null,
      contextHandoffId: null,
      ...run,
    });
    says.forEach(({ by, text = "Open Paint", joins = 0, waited, line: extra }, position) => {
      const messageId = MessageId.make(`${runId}:${position}`);
      const createdAt = at(began + joins);
      const written = { createdBy: "user", creationSource: "web", ...by } as const;
      messages.push({
        id: messageId,
        threadId: id,
        runId,
        nodeId: null,
        role: "user",
        text,
        attachments: [],
        streaming: false,
        createdAt,
        updatedAt: createdAt,
        ...written,
      });
      if (waited === true) return;
      turnItems.push({
        ...line(`line:${messageId}`, id, runId, createdAt),
        type: "user_message",
        messageId,
        inputIntent: position === 0 ? "turn_start" : "steer",
        text,
        attachments: [],
        createdBy: written.createdBy,
        creationSource: written.creationSource,
        ...extra,
      });
    });
    if (prepared === true) {
      turnItems.push({
        ...line(`prepare:${runId}`, id, runId, at(began)),
        type: "command_execution",
        input: "Preparing workspace",
      });
    }
    for (const minute of works) {
      turnItems.push({
        ...line(`work:${runId}:${minute}`, id, runId, at(began + minute)),
        providerTurnId,
        type: "reasoning",
        text: "Looking",
        streaming: false,
      });
    }
    if (answers === true) {
      turnItems.push({
        ...line(`answer:${runId}`, id, runId, at(began + 4)),
        providerTurnId,
        type: "assistant_message",
        messageId: MessageId.make(`answer:${runId}`),
        text: "You've hit your limit",
        streaming: false,
      });
    }
  });
  const { thread } = idleThreadProjection(shell);
  return {
    thread: { ...thread, lineage: { ...thread.lineage, sideChat } },
    runs,
    messages,
    turnItems,
    contextTransfers: transfers,
  };
};

/** Asks for the last turn of the chat, which runs now, with the filters the engine applies. */
const asks = (chat: Chat, sources: Readonly<Record<string, Chat>> = {}) => {
  const chats = new Map(
    [[threadId, chat] as const, ...Object.entries(sources)].map(([id, given]) => {
      const key = ThreadId.make(id);
      return [key, recordsOf(key, given)] as const;
    }),
  );
  const all = chat.turns;
  return hasUnreadWordsOfOthers(
    {
      getThreadRecords: (id, _fields, filter = {}) =>
        Effect.sync(() => {
          const kept = chats.get(id)!;
          const has = <A>(values: ReadonlyArray<A> | undefined, value: A) =>
            values === undefined || values.includes(value);
          return {
            ...idleThreadProjection(shell),
            thread: kept.thread,
            contextTransfers: kept.contextTransfers,
            runs: kept.runs.filter((run) => has(filter.runStatuses, run.status)),
            messages: kept.messages.filter(({ runId }) => has(filter.messageRunIds, runId!)),
            turnItems: kept.turnItems.filter(
              (item) =>
                has(filter.turnItemRunIds, item.runId) && has(filter.turnItemTypes, item.type),
            ),
          };
        }),
    },
    threadId,
    RunId.make(`${threadId}:${all.length - 1}`),
  );
};

const mine: Turn = { status: "running" };
const done: Turn = { status: "completed", works: [1] };
const theirs = (turn: Omit<Turn, "says">): Turn => ({ says: [{ by: other }], ...turn });
/** The same turn in another session of the chat, as a Routine's round and another provider have. */
const inside = (name: string, turn: Turn): Turn => ({
  ...turn,
  run: { ...turn.run, providerThreadId: session(name) },
});
const transfer = (
  type: OrchestrationV2ContextTransfer["type"],
  minute: number,
  sourceThreadId: ThreadId,
  targetRunId: RunId | null = null,
): OrchestrationV2ContextTransfer => ({
  id: ContextTransferId.make(`transfer:${type}:${minute}`),
  type,
  sourceThreadId,
  targetThreadId: threadId,
  sourcePoint: { threadId: sourceThreadId },
  basePoint: null,
  sourceProviderInstanceId: null,
  targetProviderInstanceId: null,
  targetRunId,
  status: "pending",
  resolution: null,
  createdBy: "user",
  error: null,
  createdAt: at(minute),
  updatedAt: at(minute),
  consumedAt: null,
});
const source = ThreadId.make("thread-source");
/** Made at that minute from one of the turns of a chat, by its place in it. */
const taken = (
  type: "fork" | "merge_back",
  minute: number,
  turn: number,
  from = source,
  to = threadId,
): OrchestrationV2ContextTransfer => ({
  ...transfer(type, minute, from),
  targetThreadId: to,
  sourcePoint: { threadId: from, runId: RunId.make(`${from}:${turn}`) },
});
/** The chat's earlier turns were handed to this one, for a new provider or in place of a lost session. */
const handedTo = (index: number) =>
  transfer("provider_handoff", index * 10, threadId, RunId.make(`${threadId}:${index}`));

describe("words of others that no model has read", () => {
  it.effect("wait after a turn that ended before a model worked on them", () =>
    Effect.gen(function* () {
      for (const status of ["failed", "interrupted", "cancelled"] as const) {
        assert.isTrue(yield* asks({ turns: [done, theirs({ status }), mine] }), status);
      }
      // The engine prepared the folder for them, and no model had begun.
      assert.isTrue(yield* asks({ turns: [theirs({ status: "failed", prepared: true }), mine] }));
      // At its limit a provider takes the message and says so in an answer of its own.
      assert.isTrue(yield* asks({ turns: [theirs({ status: "failed", answers: true }), mine] }));
      // A turn of the person that also failed has not read them either.
      assert.isTrue(
        yield* asks({ turns: [theirs({ status: "failed" }), { status: "failed" }, mine] }),
      );
      for (const by of [
        { createdBy: "agent" },
        { scheduledTaskId: nablaRoutineTaskId("nightly") },
        {
          context: {
            version: 1,
            records: [],
            guest: { guestMessageId: GuestMessageId.make("guest"), name: "Sam", text: "Open it" },
          },
        },
        { context: { version: 1, records: [], editedByAgent: true } },
      ] as const) {
        assert.isTrue(yield* asks({ turns: [{ status: "failed", says: [{ by }] }, mine] }));
      }
    }),
  );

  it.effect("are history once a model has worked after them", () =>
    Effect.gen(function* () {
      assert.isFalse(yield* asks({ turns: [theirs({ status: "completed" }), mine] }));
      assert.isFalse(yield* asks({ turns: [theirs({ status: "failed", works: [1] }), mine] }));
      assert.isFalse(yield* asks({ turns: [theirs({ status: "failed" }), done, mine] }));
      assert.isFalse(
        yield* asks({
          turns: [theirs({ status: "failed" }), { status: "interrupted", works: [2] }, mine],
        }),
      );
      // The person's own turns never wait, however they ended.
      assert.isFalse(yield* asks({ turns: [{ status: "failed" }, { status: "cancelled" }, mine] }));
      assert.isFalse(yield* asks({ turns: [mine] }));
    }),
  );

  it.effect("still wait after a turn that leaves them to the next one", () =>
    Effect.gen(function* () {
      for (const text of ["/compact", "/goal Clean up"]) {
        const command: Turn = { status: "completed", says: [{ text }], works: [1] };
        assert.isTrue(yield* asks({ turns: [theirs({ status: "failed" }), command, mine] }), text);
        assert.isFalse(yield* asks({ turns: [done, command, mine] }), text);
      }
      // A provider answers some of its own commands without a model, and works on others.
      const command = (works: ReadonlyArray<number>): Turn => ({
        status: "completed",
        says: [{ text: "/context" }],
        works,
      });
      assert.isTrue(yield* asks({ turns: [theirs({ status: "failed" }), command([]), mine] }));
      assert.isFalse(yield* asks({ turns: [theirs({ status: "failed" }), command([1]), mine] }));
      // Signing out is done by the engine, with a line of its own.
      const signOut: Turn = { ...command([]), says: [{ text: "/logout" }], prepared: true };
      assert.isTrue(yield* asks({ turns: [theirs({ status: "failed" }), signOut, mine] }));
      const path: Turn = { status: "completed", says: [{ text: "/src/a.ts is wrong" }] };
      assert.isFalse(yield* asks({ turns: [theirs({ status: "failed" }), path, mine] }));
    }),
  );

  it.effect("wait when they joined a turn that did not get to its end", () =>
    Effect.gen(function* () {
      const joined = (status: Turn["status"]): Turn => ({
        status,
        says: [{}, { by: other, joins: 2 }],
        // What began after they came was asked for before the model saw them.
        works: [1, 3],
      });
      for (const status of ["failed", "interrupted"] as const) {
        assert.isTrue(yield* asks({ turns: [joined(status), mine] }), status);
        assert.isFalse(yield* asks({ turns: [joined(status), done, mine] }), status);
      }
      assert.isFalse(yield* asks({ turns: [joined("completed"), mine] }));
    }),
  );

  it.effect("wait for an answer in the session that holds them, or in the one that goes on", () =>
    Effect.gen(function* () {
      const failed = theirs({ status: "failed" });
      const round = (turn: Turn) => inside("round", turn);
      // A Routine's round answered in between. The person's own session has yet to read them.
      assert.isTrue(yield* asks({ turns: [failed, round(done), mine] }));
      assert.isFalse(yield* asks({ turns: [failed, done, round(done), mine] }));
      // What a round left unread is history once the person's session has gone on.
      assert.isTrue(yield* asks({ turns: [done, round(failed), mine] }));
      assert.isFalse(yield* asks({ turns: [done, round(failed), done, mine] }));

      // Another provider got the chat so far with its first turn.
      const other = (turn: Turn) => inside("other", turn);
      const switched = { turns: [failed, other(done), other(mine)], transfers: [handedTo(1)] };
      assert.isFalse(yield* asks(switched));
      assert.isTrue(yield* asks({ turns: [failed, other(mine)], transfers: [handedTo(1)] }));
      assert.isTrue(
        yield* asks({ turns: [failed, other(done), mine], transfers: [handedTo(1), handedTo(2)] }),
      );
      // Words that no session holds wait for the one that goes on.
      const unheld: Turn = { ...failed, run: { providerThreadId: null } };
      assert.isTrue(yield* asks({ turns: [unheld, round(done), mine] }));
      assert.isFalse(yield* asks({ turns: [unheld, done, mine] }));
      const nowhere: Turn = { ...mine, run: { providerThreadId: null } };
      assert.isTrue(
        yield* asks({ turns: [unheld, { ...done, run: { providerThreadId: null } }, nowhere] }),
      );
    }),
  );

  it.effect("come along when a lost session starts again with the whole chat", () =>
    Effect.gen(function* () {
      const failedRound = inside("round", theirs({ status: "failed" }));
      const lost = (...turns: ReadonlyArray<Turn>): Chat => ({
        turns: [failedRound, done, ...turns, mine],
        transfers: [handedTo(2)],
      });
      assert.isTrue(yield* asks(lost()));
      // The turn that was to read them failed as well, so the next one does.
      assert.isTrue(yield* asks(lost({ status: "failed" })));
      assert.isFalse(yield* asks(lost(done)));
      // What the session itself has read stays read.
      assert.isFalse(
        yield* asks({
          turns: [theirs({ status: "failed" }), done, mine],
          transfers: [handedTo(2)],
        }),
      );
    }),
  );

  it.effect("follow the order in which turns ended, not the one they were asked in", () =>
    Effect.gen(function* () {
      const late = theirs({
        status: "failed",
        run: { startedAt: null, completedAt: at(30) },
      });
      assert.isTrue(yield* asks({ turns: [late, done, mine] }));
    }),
  );

  it.effect("do not wait when the person took them out of the queue", () =>
    Effect.gen(function* () {
      const cancelled = (said: Said, run?: Partial<OrchestrationV2Run>): Turn => ({
        status: "cancelled",
        says: [{ by: other, ...said }],
        run: { startedAt: null, ...run },
      });
      const queued = { line: { inputIntent: "queued_turn" } } as const;
      assert.isFalse(yield* asks({ turns: [done, cancelled({ waited: true }), mine] }));
      assert.isFalse(yield* asks({ turns: [done, cancelled(queued), mine] }));
      // It had left the queue, or was never in it: its folder was still being prepared.
      assert.isTrue(yield* asks({ turns: [done, cancelled(queued, { startedAt: at(10) }), mine] }));
      assert.isTrue(yield* asks({ turns: [done, { ...cancelled({}), prepared: true }, mine] }));
      assert.isFalse(yield* asks({ turns: [done, theirs({ status: "queued" }), mine] }));
      assert.isFalse(yield* asks({ turns: [done, theirs({ status: "rolled_back" }), mine] }));
    }),
  );

  it.effect("are not what Nabla writes to go on by itself", () =>
    Effect.gen(function* () {
      const goesOn = (first: Turn): Chat => ({
        turns: [
          first,
          {
            status: "failed",
            says: [{ by: { createdBy: "agent", creationSource: "server" }, text: "Continue" }],
            run: { usageLimitContinuationOfRunId: RunId.make(`${threadId}:0`) },
          },
          mine,
        ],
      });
      assert.isFalse(yield* asks(goesOn({ status: "failed" })));
      assert.isTrue(yield* asks(goesOn(theirs({ status: "failed" }))));
      const compacting: Turn = {
        status: "failed",
        says: [{ by: { createdBy: "system", creationSource: "server" }, text: "/compact" }],
      };
      assert.isFalse(yield* asks({ turns: [done, compacting, mine] }));
    }),
  );

  it.effect("come along into a fork from a turn after them", () =>
    Effect.gen(function* () {
      const failed = theirs({ status: "failed" });
      const fork = (turn: number, turns: ReadonlyArray<Turn>, own = [mine]) =>
        asks({ turns: own, transfers: [taken("fork", 40, turn)] }, { [source]: { turns } });
      assert.isTrue(yield* fork(1, [done, failed]));
      assert.isFalse(yield* fork(1, [failed, done]));
      // What the source does after that turn is not in the fork.
      assert.isTrue(yield* fork(1, [done, failed, done]));
      assert.isFalse(yield* fork(0, [done, failed]));
      // Nothing tells what came along.
      assert.isTrue(yield* fork(7, [done]));
      // The first turn of the fork has read them.
      const first: Turn = { ...done, run: { startedAt: at(41) } };
      assert.isFalse(yield* fork(1, [done, failed], [first, mine]));
      // A Routine's round in the fork has a session of its own.
      assert.isTrue(yield* fork(1, [done, failed], [inside("round", first), mine]));
      // In the chat it came from, a round that answered since leaves them unread too.
      assert.isTrue(yield* fork(1, [failed, inside("round", done)]));
      // A fork of a fork, and neither has read them.
      const origin = ThreadId.make("thread-origin");
      assert.isTrue(
        yield* asks(
          { turns: [mine], transfers: [taken("fork", 60, 0)] },
          {
            [source]: {
              turns: [{ status: "failed" }],
              transfers: [taken("fork", 40, 1, origin, source)],
            },
            [origin]: { turns: [done, failed, done] },
          },
        ),
      );
    }),
  );

  it.effect("come along into a side chat as its parent was when it opened", () =>
    Effect.gen(function* () {
      const failed = theirs({ status: "failed" });
      const sideChat = (minute: number, turns: ReadonlyArray<Turn>) =>
        asks(
          { turns: [mine], sideChat: true, transfers: [taken("fork", minute, 0)] },
          { [source]: { turns } },
        );
      assert.isTrue(yield* sideChat(16, [done, failed]));
      assert.isTrue(yield* sideChat(16, [done, failed, done]));
      assert.isTrue(yield* sideChat(22, [done, failed, done]));
      assert.isFalse(yield* sideChat(26, [done, failed, done]));
      // The parent's turn with them went on while the side chat opened.
      assert.isTrue(yield* sideChat(12, [done, theirs({ status: "running" })]));
      assert.isTrue(yield* sideChat(12, [done, theirs({ status: "running", works: [3] })]));
      assert.isFalse(yield* sideChat(12, [done, theirs({ status: "running", works: [1] })]));
      assert.isTrue(yield* sideChat(12, [done, theirs({ status: "completed" })]));
      assert.isFalse(yield* sideChat(16, [done, theirs({ status: "completed" })]));
    }),
  );

  it.effect("come back with a fork that did not read them", () =>
    Effect.gen(function* () {
      const failed = theirs({ status: "failed" });
      const compact: Turn = { status: "completed", says: [{ text: "/compact" }], works: [1] };
      const merge = (turn: number, turns: ReadonlyArray<Turn>, own: Partial<Chat> = {}) =>
        asks(
          { turns: [done, mine], transfers: [taken("merge_back", 8, turn)], ...own },
          { [source]: { turns, transfers: [taken("fork", 6, 0, threadId, source)] } },
        );
      assert.isTrue(yield* merge(1, [failed, compact]));
      assert.isTrue(yield* merge(1, [failed, compact, done]));
      assert.isFalse(yield* merge(1, [failed, compact], { turns: [done, done, mine] }));
      assert.isFalse(yield* merge(1, [failed, done]));
      assert.isFalse(yield* merge(0, [done, failed]));
      assert.isFalse(yield* merge(0, [done, failed], { sideChat: true }));
      // It is looked at each time it is merged back.
      const twice = (first: number, second: number) => ({
        turns: [done, done, mine],
        transfers: [taken("merge_back", 8, first), taken("merge_back", 18, second)],
      });
      assert.isTrue(yield* merge(1, [failed, compact], twice(1, 1)));
      assert.isTrue(yield* merge(2, [done, failed, compact], twice(0, 2)));
      // What a helper of the chat brings back is its own.
      assert.isFalse(
        yield* asks(
          { turns: [mine], transfers: [transfer("subagent_result", 0, source)] },
          { [source]: { turns: [done, failed] } },
        ),
      );
    }),
  );
});

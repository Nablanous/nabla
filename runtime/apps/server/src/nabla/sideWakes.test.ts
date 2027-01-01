import { assert, describe, it } from "@effect/vitest";
import {
  MessageId,
  type OrchestrationV2ProviderSession,
  type OrchestrationV2ProviderThread,
  type OrchestrationV2Run,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2TurnItem,
  ProviderDriverKind,
  ProviderSessionId,
  ProviderThreadId,
  RunId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";

import {
  backgroundWorkHolders,
  backgroundWorkScope,
  handoffItems,
  handoffRuns,
  sameNativeConversation,
  withoutEndedSideWakes,
  withoutSideWakes,
} from "./sideWakes.ts";

const minute = (value: number) => DateTime.makeUnsafe(value * 60_000);

const session = (name: string, lastRunOrdinal: number, nativeId: string | null = name) =>
  ({
    id: ProviderThreadId.make(name),
    providerSessionId: ProviderSessionId.make(`${name}-process`),
    lastRunOrdinal,
    ownerNodeId: null,
    handoffIds: [] as OrchestrationV2ProviderThread["handoffIds"],
    nativeThreadRef: { driver: ProviderDriverKind.make("codex"), nativeId, strength: "strong" },
  }) as OrchestrationV2ProviderThread;

const process = (name: string, updatedAt: number) =>
  ({
    id: ProviderSessionId.make(`${name}-process`),
    updatedAt: minute(updatedAt),
  }) as OrchestrationV2ProviderSession;

const run = (ordinal: number, name: string, besideConversation?: true) =>
  ({
    id: RunId.make(`run-${ordinal}`),
    ordinal,
    providerThreadId: ProviderThreadId.make(name),
    userMessageId: MessageId.make(`message-${ordinal}`),
    status: "completed",
    startedAt: minute(ordinal),
    completedAt: minute(ordinal),
    ...(besideConversation && { besideConversation }),
  }) as OrchestrationV2Run;

describe("withoutSideWakes", () => {
  it("hands back the very same thread when no turn ran beside the conversation", () => {
    const thread = {
      runs: [run(1, "person"), run(2, "round"), run(3, "person")],
      providerThreads: [session("person", 3), session("round", 2)],
      providerSessions: [process("person", 3), process("round", 2)],
    };
    assert.strictEqual(withoutSideWakes(thread), thread);
    const turnItems: ReadonlyArray<OrchestrationV2TurnItem> = [];
    assert.strictEqual(handoffRuns({ ...thread, turnItems }), thread.runs);
    assert.strictEqual(handoffItems(thread.runs, turnItems), turnItems);
    assert.strictEqual(withoutEndedSideWakes(thread.runs), thread.runs);
  });

  it("tells the thread as if its side turns never ran", () => {
    const [first, round, second] = [run(1, "person"), run(2, "round"), run(3, "person")];
    const person = session("person", 3);
    const seen = withoutSideWakes({
      runs: [first, round, second, run(4, "round", true), run(5, "round", true)],
      providerThreads: [person, session("round", 5)],
      providerSessions: [process("round", 6), process("person", 3)],
    });
    assert.deepEqual(seen.runs, [first, round, second]);
    assert.deepEqual(seen.providerThreads, [person, session("round", 2)]);
    assert.deepEqual(seen.providerSessions, [process("round", 2), process("person", 3)]);
  });

  it("keeps the later turn that the conversation ran in a woken session", () => {
    const thread = {
      runs: [run(1, "person"), run(2, "round"), run(3, "person", true), run(4, "person")],
      providerThreads: [session("person", 4), session("round", 2)],
      providerSessions: [process("person", 4), process("round", 2)],
    };
    const seen = withoutSideWakes(thread);
    assert.deepEqual(seen.providerThreads, thread.providerThreads);
    assert.deepEqual(seen.providerSessions, thread.providerSessions);
  });
});

describe("backgroundWorkHolders", () => {
  const busy = (name: string, ownerNodeId: string | null = null) =>
    ({
      ...session(name, 1),
      ownerNodeId,
      pendingBackgroundTasks: [{ taskId: name, kind: "command" }],
    }) as OrchestrationV2ProviderThread;
  const providerThreads = [busy("person"), session("idle", 2), busy("round"), busy("child", "n")];
  const thread = { activeProviderThreadId: ProviderThreadId.make("idle") } as Parameters<
    typeof backgroundWorkScope
  >[0]["thread"];

  const message = (wake: object) => wake as OrchestrationV2ThreadProjection["messages"][number];
  const notification = { source: { kind: "background-work" } };

  it("leaves Stop to the active session until one has woken", () => {
    const messages = [message({}), message({ notification })];
    const projection = { thread, providerThreads, messages };
    assert.deepEqual(backgroundWorkHolders(projection), []);
    const scope = backgroundWorkScope(projection);
    assert.strictEqual(scope.providerThreads, providerThreads);
    assert.equal(scope.activeProviderThreadId, thread.activeProviderThreadId);
  });

  it("then names every session of the conversation with work left", () => {
    const wakeProviderThreadId = ProviderThreadId.make("round");
    const messages = [message({}), message({ notification, wakeProviderThreadId })];
    const projection = { thread, providerThreads, messages };
    const names = (sessions: ReadonlyArray<OrchestrationV2ProviderThread>) =>
      sessions.map(({ id }) => String(id));
    assert.deepEqual(names(backgroundWorkHolders(projection)), ["person", "round"]);
    const scope = backgroundWorkScope(projection);
    assert.deepEqual(names(scope.providerThreads), ["person", "idle", "round"]);
    assert.isNull(scope.activeProviderThreadId);
  });
});

describe("handoffRuns", () => {
  it.each([
    ["only the wake", "user_message", "message-2", false],
    ["a notification", "notification", "message-3", false],
    ["what someone said to it", "user_message", "message-3", true],
  ] as const)("tells of a side turn that holds %s: %s %s", (_case, type, messageId, told) => {
    const [said, wake] = [run(1, "person"), run(2, "round", true)];
    const runs = [said, wake];
    const turnItems = [
      { type, runId: null, messageId: MessageId.make("imported") } as OrchestrationV2TurnItem,
      { type, runId: said.id, messageId: said.userMessageId } as OrchestrationV2TurnItem,
      { type, runId: wake.id, messageId: MessageId.make(messageId) } as OrchestrationV2TurnItem,
    ];
    assert.deepEqual(handoffRuns({ runs, turnItems }), told ? runs : [said]);
    assert.deepEqual(handoffItems(runs, turnItems), told ? turnItems : turnItems.slice(0, 2));
    assert.deepEqual(handoffItems(runs, turnItems, wake), turnItems);
  });
});

describe("sameNativeConversation", () => {
  it.each([
    ["one row", session("a", 1, null), session("a", 2, null), true],
    ["two rows of one native conversation", session("a", 1, "n"), session("b", 1, "n"), true],
    [
      "same id under different drivers",
      session("a", 1, "n"),
      {
        ...session("b", 1, "n"),
        nativeThreadRef: {
          driver: ProviderDriverKind.make("claudeAgent"),
          nativeId: "n",
          strength: "strong" as const,
        },
      },
      false,
    ],
    ["two native conversations", session("a", 1, "n"), session("b", 1, "m"), false],
    ["two rows that have none yet", session("a", 1, null), session("b", 1, null), false],
  ])("%s", (_case, left, right, same) => {
    assert.strictEqual(sameNativeConversation(left, right), same);
  });
});

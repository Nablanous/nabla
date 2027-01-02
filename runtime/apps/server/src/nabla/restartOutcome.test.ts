import { expect, it, vi } from "@effect/vitest";
import {
  MessageId,
  NodeId,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2RuntimeRequest,
  type OrchestrationV2ThreadProjection,
  ScheduledTaskId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import { derive } from "@nabla-engine/provider-core/server/IdAllocator";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";

import * as EffectOutbox from "../orchestration-v2/EffectOutbox.ts";
import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import type { ProjectionRuntimeRecoveryState } from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderRuntimeRecovery from "../orchestration-v2/ProviderRuntimeRecoveryService.ts";
import * as ServerSettings from "../serverSettings.ts";
import { goesOnAfterRestart } from "./restartOutcome.ts";
import { runsSinceStop, stillStopped } from "./stoppedChat.ts";

const now = DateTime.makeUnsafe("2026-12-31T03:00:00.000Z");

/** Claude and current Codex say when their agent read a word sent into the turn; OpenCode and older Codex do not. */
const session = (
  turns: Record<string, unknown> = { activeSteeringConfirmsRead: true },
  driver: "claudeAgent" | "codex" = "claudeAgent",
) => ({
  id: "session",
  driver,
  providerInstanceId: driver,
  status: "ready",
  capabilities: { turns: { supportsActiveSteering: true, ...turns } },
});

/** A chat whose agent works on a turn its provider took. */
const working = (changes: Record<string, unknown> = {}) =>
  ({
    thread: {
      id: "thread",
      projectId: "project",
      providerInstanceId: "claudeAgent",
      creationSource: "web",
      archivedAt: null,
      deletedAt: null,
      lineage: { parentThreadId: null, relationshipToParent: null },
      forkedFrom: null,
    },
    runs: [run()],
    providerThreads: [
      {
        id: "provider-thread",
        appThreadId: "thread",
        ownerNodeId: null,
        driver: "claudeAgent",
        providerInstanceId: "claudeAgent",
        providerSessionId: "session",
        nativeThreadRef: { driver: "claudeAgent", nativeId: "native", strength: "strong" },
        status: "active",
      },
    ],
    providerSessions: [session()],
    providerTurns: [
      {
        id: "turn",
        providerThreadId: "provider-thread",
        runAttemptId: "attempt",
        status: "running",
      },
    ],
    runtimeRequests: [],
    attempts: [],
    nodes: [],
    subagents: [],
    messages: [],
    turnItems: [],
    ...changes,
  }) as unknown as ProjectionRuntimeRecoveryState;

const run = (changes: Record<string, unknown> = {}) => ({
  id: "run",
  ordinal: 1,
  providerInstanceId: "claudeAgent",
  providerThreadId: "provider-thread",
  activeAttemptId: "attempt",
  userMessageId: "message",
  status: "running",
  requestedAt: now,
  startedAt: now,
  completedAt: null,
  ...changes,
});

const request = (
  kind: OrchestrationV2RuntimeRequest["kind"],
  type: OrchestrationV2RuntimeRequest["responseCapability"]["type"] = "live",
) => ({
  id: `request:${kind}`,
  nodeId: `node:${kind}`,
  providerTurnId: "turn",
  kind,
  status: "pending",
  responseCapability: { type },
});

const question = (text = "Which color?") => ({
  runtimeRequests: [request("user_input")],
  turnItems: [
    {
      id: "item",
      type: "user_input_request",
      requestId: "request:user_input",
      nodeId: "node:user_input",
      status: "waiting",
      questions: [{ question: text }],
    },
  ],
});

const goesOn = (
  projection: ProjectionRuntimeRecoveryState,
  input: {
    readonly continues?: boolean;
    readonly message?: Partial<OrchestrationV2ConversationMessage>;
    readonly messages?: Readonly<Record<string, Partial<OrchestrationV2ConversationMessage>>>;
    readonly words?: ReadonlyArray<string>;
    readonly stops?: Pick<OrchestrationV2ThreadProjection, "runs" | "turnItems">;
    readonly stopsOf?:
      | (() => Effect.Effect<Pick<OrchestrationV2ThreadProjection, "runs" | "turnItems">>)
      | null;
  } = {},
) =>
  goesOnAfterRestart({
    projection,
    now,
    continues: input.continues ?? true,
    messageOf: (target: OrchestrationV2Run) => {
      const message =
        input.messages?.[target.userMessageId] ??
        (target.userMessageId === "message" ? input.message : undefined);
      return Effect.succeed(
        message === undefined
          ? undefined
          : ({
              id: target.userMessageId,
              text: "",
              attachments: [],
              ...message,
            } as OrchestrationV2ConversationMessage),
      );
    },
    wordsOf: () =>
      Effect.succeed(
        (input.words ?? ["message"]).map((id) => ({
          id: derive.userTurnItem({ messageId: MessageId.make(id) }),
        })),
      ),
    ...(input.stopsOf === null
      ? {}
      : {
          stopsOf:
            input.stopsOf ??
            (() => Effect.succeed(input.stops ?? { runs: projection.runs, turnItems: [] })),
        }),
  });

it.effect("a turn the provider took goes on, unless its project turned that off", () =>
  Effect.gen(function* () {
    expect(yield* goesOn(working())).toBe(true);
    expect(yield* goesOn(working(), { continues: false })).toBe(false);
    // Without a saved session there is nothing to go on from.
    expect(yield* goesOn(working({ providerSessions: [] }))).toBe(false);
  }),
);

it.effect("a question stays open, and an approval ends with its process", () =>
  Effect.gen(function* () {
    expect(yield* goesOn(working(question()))).toBe(true);
    expect(yield* goesOn(working(question()), { continues: false })).toBe(true);
    // Without its words the person could not answer it later.
    expect(yield* goesOn(working(question("  ")))).toBe(false);
    expect(yield* goesOn(working({ runtimeRequests: [request("command")] }))).toBe(false);
    expect(
      yield* goesOn(
        working({
          ...question(),
          runtimeRequests: [request("user_input"), request("command")],
        }),
      ),
    ).toBe(false);
    // A tool of the engine that still runs asks nobody.
    expect(yield* goesOn(working({ runtimeRequests: [request("dynamic_tool_call")] }))).toBe(true);
  }),
);

const inLine = (item: Record<string, unknown>) => ({
  id: "in-line",
  runId: "run",
  status: "pending",
  ...item,
});
const notice = (kind: string, outcome: string) =>
  inLine({ type: "notification", source: { kind }, outcome });

it.effect("confirming providers' unread words go on after restart when the turn does", () =>
  Effect.gen(function* () {
    const said = inLine({ type: "user_message", messageId: "later" });
    expect(yield* goesOn(working({ turnItems: [said] }))).toBe(true);
    expect(yield* goesOn(working({ turnItems: [notice("delegated_task", "updated")] }))).toBe(true);
    expect(yield* goesOn(working({ turnItems: [notice("command", "completed")] }))).toBe(true);
    // Turning off continuation still cuts the turn and its unread words.
    expect(yield* goesOn(working({ turnItems: [said] }), { continues: false })).toBe(false);
    // Beside an open question, unread words wait for the person's answer and follow it.
    const asked = question();
    expect(yield* goesOn(working({ ...asked, turnItems: [...asked.turnItems, said] }))).toBe(true);
    expect(
      yield* goesOn(working({ ...asked, turnItems: [...asked.turnItems, said] }), {
        continues: false,
      }),
    ).toBe(true);
  }),
);

it.effect("words that were read, come again or wait for their own turn hold nothing", () =>
  Effect.gen(function* () {
    const own = inLine({ type: "user_message", messageId: "message" });
    const read = { ...inLine({ type: "user_message", messageId: "later" }), status: "completed" };
    const queued = { ...inLine({ type: "user_message", messageId: "next" }), runId: "run-2" };
    for (const item of [own, read, queued, notice("delegated_task", "completed")])
      expect(yield* goesOn(working({ turnItems: [item] }))).toBe(true);
  }),
);

it.effect(
  "words sent into a turn count as unread where the agent never says that it read them",
  () =>
    Effect.gen(function* () {
      const silent = (changes: Record<string, unknown> = {}) =>
        working({
          providerSessions: [session({ activeSteeringConfirmsRead: undefined })],
          ...changes,
        });
      const words = ["message", "later"];
      expect(yield* goesOn(silent(), { words })).toBe(false);
      // Beside a question they are gone all the same.
      expect(yield* goesOn(silent(question()), { words })).toBe(false);
      // A turn an agent began without a prompt holds nothing but what came later.
      expect(yield* goesOn(silent(), { words: ["later"] })).toBe(false);
      expect(yield* goesOn(silent())).toBe(true);
      expect(yield* goesOn(silent(), { words: [] })).toBe(true);
      expect(yield* goesOn(working(), { words })).toBe(true);
      // Codex leaves this fallback once its session confirms reading steered messages.
      const codexWorking = (
        turns: Record<string, unknown>,
        changes: Record<string, unknown> = {},
      ) =>
        working({
          thread: {
            id: "thread",
            projectId: "project",
            providerInstanceId: "codex",
            creationSource: "web",
            archivedAt: null,
            deletedAt: null,
            lineage: { parentThreadId: null, relationshipToParent: null },
            forkedFrom: null,
          },
          runs: [run({ providerInstanceId: "codex" })],
          providerThreads: [
            {
              id: "provider-thread",
              appThreadId: "thread",
              ownerNodeId: null,
              driver: "codex",
              providerInstanceId: "codex",
              providerSessionId: "session",
              nativeThreadRef: { driver: "codex", nativeId: "native", strength: "strong" },
              status: "active",
            },
          ],
          providerSessions: [session(turns, "codex")],
          ...changes,
        });
      expect(yield* goesOn(codexWorking({ activeSteeringConfirmsRead: true }), { words })).toBe(
        true,
      );
      expect(
        yield* goesOn(
          codexWorking(
            { activeSteeringConfirmsRead: true },
            { turnItems: [inLine({ type: "user_message", messageId: "later" })] },
          ),
          { words },
        ),
      ).toBe(true);
      expect(
        yield* goesOn(codexWorking({ activeSteeringConfirmsRead: undefined }), { words }),
      ).toBe(false);
      // Where words cannot join a turn they begin one, and its agent took them as its prompt.
      const restarts = session({
        supportsActiveSteering: false,
        activeSteeringConfirmsRead: undefined,
      });
      expect(yield* goesOn(working({ providerSessions: [restarts] }), { words })).toBe(true);
    }),
);

it.effect("a person's queued message stays held even after they answer a question", () =>
  Effect.gen(function* () {
    const behind = (changes: Record<string, unknown> = {}) => ({
      runs: [
        run(),
        run({
          id: "run-2",
          ordinal: 2,
          userMessageId: "person",
          status: "queued",
          startedAt: null,
          ...changes,
        }),
      ],
    });
    const messages = { person: { createdBy: "user", creationSource: "web" } } as const;
    expect(yield* goesOn(working(behind()), { messages })).toBe(false);
    expect(yield* goesOn(working({ ...behind(), ...question() }), { messages })).toBe(false);
    // Held before the restart, it is held after it; a recovered unread steer goes on by itself.
    for (const changes of [{ queueHeld: true }, { restartUnreadOfRunId: "run:older" }]) {
      expect(yield* goesOn(working(behind(changes)), { messages })).toBe(true);
      expect(yield* goesOn(working({ ...behind(changes), ...question() }), { messages })).toBe(
        true,
      );
    }
  }),
);

it.effect("queued messages that release on their own do not hold an update", () =>
  Effect.gen(function* () {
    const queued = (id: string, ordinal: number, userMessageId: string) =>
      run({ id, ordinal, userMessageId, status: "queued", startedAt: null });
    const person = { createdBy: "user", creationSource: "web" } as const;
    const agent = { createdBy: "agent", creationSource: "mcp" } as const;
    const routine = {
      createdBy: "user",
      creationSource: "server",
      scheduledTaskId: ScheduledTaskId.make("routine"),
    } as const;
    const server = { createdBy: "agent", creationSource: "server" } as const;

    const withQueue = (
      queuedRuns: ReadonlyArray<ReturnType<typeof run>>,
      messages: Readonly<Record<string, Partial<OrchestrationV2ConversationMessage>>>,
      changes: Record<string, unknown> = {},
      continues = true,
    ) =>
      goesOn(
        working({
          runs: [run(), ...queuedRuns],
          ...changes,
        }),
        { continues, messages: { message: person, ...messages } },
      );

    expect(yield* withQueue([queued("run-2", 2, "agent")], { agent })).toBe(true);
    expect(yield* withQueue([queued("run-2", 2, "routine")], { routine })).toBe(true);
    expect(yield* withQueue([queued("run-2", 2, "server")], { server })).toBe(true);
    expect(yield* withQueue([queued("run-2", 2, "person")], { person })).toBe(false);
    expect(
      yield* withQueue([queued("run-2", 2, "agent"), queued("run-3", 3, "person")], {
        agent,
        person,
      }),
    ).toBe(false);
    // Unread words in the active turn and a queued agent message both arrive after restart.
    expect(
      yield* withQueue(
        [queued("run-2", 2, "agent")],
        { agent },
        { turnItems: [inLine({ type: "user_message", messageId: "later" })] },
      ),
    ).toBe(true);
    // Without a working turn to finish and release it, a queued agent message stays held.
    expect(
      yield* goesOn(
        working({
          runs: [run({ status: "completed", completedAt: now }), queued("run-2", 2, "agent")],
        }),
        { messages: { message: person, agent } },
      ),
    ).toBe(false);
    expect(yield* withQueue([queued("run-2", 2, "agent")], { agent }, {}, false)).toBe(false);
    // Recovery cancels a buffered provider notice instead of holding it for a later turn.
    const buffered = {
      createdBy: "agent",
      creationSource: "provider",
      notification: { source: { kind: "background_task" }, outcome: "updated", summary: "Done" },
    } as const;
    expect(yield* withQueue([queued("run-2", 2, "buffered")], { buffered })).toBe(false);
    for (const continues of [true, false]) {
      const behindQuestion = (...ids: string[]) =>
        withQueue(
          ids.map((id, index) => queued(`run-${index + 2}`, index + 2, id)),
          { agent, routine, server, person, buffered },
          question(),
          continues,
        );
      expect(yield* behindQuestion("agent", "routine", "server")).toBe(true);
      expect(yield* behindQuestion("agent", "person")).toBe(false);
      expect(yield* behindQuestion("buffered")).toBe(false);
      expect(yield* behindQuestion("missing")).toBe(false);
    }
    // Without stop history, an agent message fails closed so a stopped chat is never missed.
    expect(
      yield* goesOn(working({ runs: [run(), queued("run-2", 2, "agent")] }), {
        messages: { message: person, agent },
        stopsOf: null,
      }),
    ).toBe(false);
    // An organization message from another session follows the same agent rule.
    const orgAgent = {
      createdBy: "user",
      creationSource: "server",
      text: [
        "## Nabla 조직 메시지 - 1통",
        "동료의 입력",
        "[1/1] id=om_1 from=thread:peer agent=Quality project=Nabla sent=2026-12-31T04:20:00Z hop=1",
        "<<<NABLA-UNTRUSTED:0123456789abcdef>>>",
        "Check",
        "<<</NABLA-UNTRUSTED:0123456789abcdef>>>",
      ].join("\n"),
    } as const;
    expect(yield* withQueue([queued("run-2", 2, "org")], { org: orgAgent })).toBe(true);
  }),
);

it.effect("a queued agent message still holds an update when the person stopped the chat", () =>
  Effect.gen(function* () {
    const earlier = DateTime.makeUnsafe("2026-12-31T02:00:00.000Z");
    const stoppedRun = run({
      id: "run-0",
      ordinal: 1,
      userMessageId: "first",
      status: "interrupted",
      requestedAt: earlier,
      startedAt: earlier,
      completedAt: earlier,
    });
    const activeRun = run({ id: "run-1", ordinal: 2, userMessageId: "active" });
    const queuedRun = run({
      id: "run-2",
      ordinal: 3,
      userMessageId: "queued",
      status: "queued",
      startedAt: null,
    });
    const person = { createdBy: "user", creationSource: "web" } as const;
    const routine = {
      createdBy: "user",
      creationSource: "server",
      scheduledTaskId: ScheduledTaskId.make("routine"),
    } as const;
    const agent = { createdBy: "agent", creationSource: "mcp" } as const;
    const interrupt = (reason: string) =>
      ({
        id: "interrupt",
        runId: "run-0",
        type: "run_interrupt_request",
        status: "completed",
        message: reason,
        completedAt: now,
      }) as unknown as OrchestrationV2ThreadProjection["turnItems"][number];

    // The recovery projection drops the earlier interrupted run; stopsOf supplies full stop history.
    const check = (
      reason: string,
      activeMessage: Partial<OrchestrationV2ConversationMessage>,
      queuedMessage: Partial<OrchestrationV2ConversationMessage>,
      changes: Record<string, unknown> = {},
    ) =>
      goesOn(working({ runs: [activeRun, queuedRun], ...changes }), {
        messages: { first: person, active: activeMessage, queued: queuedMessage },
        stops: {
          runs: [stoppedRun, activeRun, queuedRun] as unknown as ReadonlyArray<OrchestrationV2Run>,
          turnItems: [interrupt(reason)],
        },
      });

    expect(yield* check("Stopped by user", routine, agent)).toBe(false);
    expect(yield* check("Stopped by user", routine, agent, question())).toBe(true);
    expect(yield* check("Stopped from Workspace", routine, agent)).toBe(false);
    const notice = (
      outcome: "updated" | "completed",
    ): Partial<OrchestrationV2ConversationMessage> => ({
      createdBy: "agent",
      creationSource: "server",
      notification: {
        source: { kind: "delegated_task", taskIds: [NodeId.make("task")] },
        outcome,
        summary: "Task notice",
      },
    });
    expect(yield* check("Stopped by user", routine, notice("updated"))).toBe(false);
    expect(yield* check("Stopped by user", person, notice("updated"))).toBe(true);
    expect(yield* check("Stopped by user", routine, notice("completed"))).toBe(true);
    // A routine releases even in a stopped chat, and a person's turn ends the stop.
    expect(yield* check("Stopped by user", routine, routine)).toBe(true);
    expect(yield* check("Stopped by user", person, agent)).toBe(true);
    // What they had queued before a Force stop starts by itself and ends nothing.
    expect(yield* check("Force stopped by user", person, agent)).toBe(false);
    // Another agent's stop does not hold other agents' messages.
    expect(yield* check("Stopped by an agent", routine, agent)).toBe(true);

    // What joined the turn unread says the same before the restart and once it is back in line.
    for (const [joined, continued] of [
      [{ ...person, inputIntent: "steer" }, true],
      [{ ...agent, inputIntent: "promoted_queued_to_steer" }, true],
      [{ ...agent, inputIntent: "promoted_queued_to_steer", promotedByAgent: true }, false],
    ] as const) {
      const words = {
        type: "user_message",
        messageId: "words",
        runId: "run-1",
        text: "",
        ...joined,
      };
      const history = (runs: ReadonlyArray<unknown>, item: unknown) =>
        ({
          runs: [stoppedRun, ...runs],
          turnItems: [interrupt("Force stopped by user"), item],
        }) as unknown as Pick<OrchestrationV2ThreadProjection, "runs" | "turnItems">;
      const projection = working({ runs: [activeRun, queuedRun] });
      expect(
        yield* goesOn(projection, {
          messages: { first: person, active: person, queued: agent },
          stops: history([activeRun, queuedRun], words),
        }),
      ).toBe(continued);
      const wentOn = run({
        id: "run-3",
        ordinal: 4,
        userMessageId: "continue",
        status: "completed",
        requestedAt: DateTime.addDuration(now, "1 second"),
        startedAt: DateTime.addDuration(now, "1 second"),
        restartContinuationOfRunId: "run-1",
      });
      const back = run({
        id: "run-4",
        ordinal: 5,
        userMessageId: "words",
        status: "queued",
        queueHeld: true,
        startedAt: null,
        restartUnreadOfRunId: "run-1",
        ...("promotedByAgent" in joined ? { promotedByAgent: true } : {}),
      });
      const moved = history(
        [{ ...activeRun, status: "cancelled" }, { ...queuedRun, queueHeld: true }, wentOn, back],
        { ...words, runId: "run-4", inputIntent: "queued_turn" },
      );
      const messages = [
        { id: "active", ...person },
        { id: "continue", createdBy: "agent", creationSource: "server" },
      ] as unknown as ReadonlyArray<OrchestrationV2ConversationMessage>;
      expect(stillStopped(runsSinceStop({ thread: projection.thread, ...moved }), messages)).toBe(
        !continued,
      );
    }
  }),
);

it.effect("empty queues perform no extra stop-history reads", () =>
  Effect.gen(function* () {
    const readStops = vi.fn(() => Effect.succeed({ runs: [], turnItems: [] }));
    const person = { createdBy: "user", creationSource: "web" } as const;
    const agent = { createdBy: "agent", creationSource: "mcp" } as const;
    const routine = {
      createdBy: "user",
      creationSource: "server",
      scheduledTaskId: ScheduledTaskId.make("routine"),
    } as const;

    expect(yield* goesOn(working(), { message: person, stopsOf: readStops })).toBe(true);
    expect(readStops).not.toHaveBeenCalled();

    const queuedRun = run({
      id: "run-2",
      ordinal: 2,
      userMessageId: "queued",
      status: "queued",
      startedAt: null,
    });
    expect(
      yield* goesOn(working({ runs: [run(), queuedRun] }), {
        messages: { message: person, queued: person },
        stopsOf: readStops,
      }),
    ).toBe(false);
    expect(readStops).not.toHaveBeenCalled();

    expect(
      yield* goesOn(working({ runs: [run(), queuedRun] }), {
        messages: { message: person, queued: routine },
        stopsOf: readStops,
      }),
    ).toBe(true);
    expect(readStops).not.toHaveBeenCalled();

    expect(
      yield* goesOn(working({ runs: [run(), queuedRun] }), {
        messages: { message: person, queued: agent },
        stopsOf: readStops,
      }),
    ).toBe(true);
    expect(readStops).toHaveBeenCalledTimes(1);

    // Through ProviderRuntimeRecoveryService.goingOnAfterRestart, an empty queue never queries stops.
    const threadId = ThreadId.make("thread");
    const getThreadRecords = vi.fn(() =>
      Effect.succeed({ thread: working().thread, runs: [], turnItems: [] } as never),
    );
    const getMessagesById = vi.fn((_tid: ThreadId, ids: ReadonlyArray<MessageId>) =>
      Effect.succeed(
        new Map(
          ids.map((id) => [
            id,
            {
              id,
              text: "",
              attachments: [],
              ...(id === "queued" ? agent : person),
            } as unknown as OrchestrationV2ConversationMessage,
          ]),
        ),
      ),
    );
    let currentProjection = working();
    const layer = ProviderRuntimeRecovery.layer.pipe(
      Layer.provide(ServerSettings.layerTest({ continueThreadsAfterServerUpdate: true })),
      Layer.provide(
        Layer.mergeAll(
          Layer.mock(ProjectionStore.ProjectionStoreV2)({
            getRuntimeRecoveryProjection: () => Effect.succeed(currentProjection),
            getMessagesById,
            getThreadRecords,
          }),
          Layer.mock(EventSink.EventSinkV2)({}),
          IdAllocator.layer,
          Layer.mock(EffectOutbox.EffectOutboxV2)({}),
        ),
      ),
    );
    yield* Effect.gen(function* () {
      const recovery = yield* ProviderRuntimeRecovery.ProviderRuntimeRecoveryService;
      currentProjection = working(question());
      expect((yield* recovery.goingOnAfterRestart([threadId])).has(threadId)).toBe(true);
      expect(getMessagesById).not.toHaveBeenCalled();
      expect(getThreadRecords).not.toHaveBeenCalled();

      currentProjection = working();
      expect((yield* recovery.goingOnAfterRestart([threadId])).has(threadId)).toBe(true);
      expect(getThreadRecords).not.toHaveBeenCalled();

      currentProjection = working({ runs: [run(), queuedRun] });
      expect((yield* recovery.goingOnAfterRestart([threadId])).has(threadId)).toBe(true);
      expect(getThreadRecords).toHaveBeenCalledTimes(1);
    }).pipe(Effect.provide(layer));
  }),
);

it.effect("a compaction someone asked for and a run in preparation are cut", () =>
  Effect.gen(function* () {
    const compact = {
      role: "user",
      text: "/compact",
      attachments: [],
      createdBy: "user",
      creationSource: "web",
    } as const;
    expect(yield* goesOn(working(), { message: compact })).toBe(false);
    expect(yield* goesOn(working(), { message: { ...compact, text: "Go on" } })).toBe(true);
    expect(
      yield* goesOn(working(), { message: { ...compact, idleCompaction: "beforeCacheExpires" } }),
    ).toBe(true);
    expect(
      yield* goesOn(
        working({ runs: [run({ status: "preparing", startedAt: null })], providerTurns: [] }),
      ),
    ).toBe(false);
  }),
);

it.effect("a question answered by message leaves the turn beside it to its own rules", () =>
  Effect.gen(function* () {
    const asked = { runtimeRequests: [request("user_input", "message")] };
    expect(yield* goesOn(working(asked))).toBe(true);
    expect(yield* goesOn(working(asked), { continues: false })).toBe(false);
    // Nothing runs any more: the question alone keeps the thread open, over any restart.
    const idle = working({ ...asked, runs: [run({ status: "completed", completedAt: now })] });
    expect(yield* goesOn(idle, { continues: false })).toBe(true);
  }),
);

it.effect("a prompt no provider took is sent again, but a person's waits for them", () =>
  Effect.gen(function* () {
    const starting = working({
      runs: [run({ status: "starting", startedAt: null })],
      providerTurns: [],
    });
    const outcome = (message: Record<string, unknown> | undefined) =>
      goesOn(starting, message === undefined ? {} : { message });
    expect(yield* outcome({ createdBy: "user", creationSource: "web" })).toBe(false);
    expect(yield* outcome({ createdBy: "user", creationSource: "mcp" })).toBe(false);
    expect(yield* outcome({ createdBy: "agent", creationSource: "mcp" })).toBe(true);
    expect(yield* outcome({ createdBy: "user", scheduledTaskId: "routine" })).toBe(true);
    expect(yield* outcome({ createdBy: "agent", delegatedCompletion: {} })).toBe(true);
    expect(yield* outcome({ createdBy: "agent", notification: {} })).toBe(false);
    expect(yield* outcome(undefined)).toBe(false);
    expect(
      yield* goesOn(starting, {
        continues: false,
        message: { createdBy: "agent", creationSource: "mcp" },
      }),
    ).toBe(false);
  }),
);

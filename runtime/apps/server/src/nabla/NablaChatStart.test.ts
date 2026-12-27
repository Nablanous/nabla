import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  EventId,
  GuestShareId,
  MessageId,
  type NablaEngineAgent,
  NablaInstanceId,
  type NablaMemoryStartRequest,
  type NablaMemoryStartResponse,
  type OrchestrationV2AppThread,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2TurnItem,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  ProviderThreadId,
  RunId,
  ScheduledTaskId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as ConfigProvider from "effect/ConfigProvider";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import { TestClock } from "effect/testing";
import { HttpClient, HttpClientResponse } from "effect/http";
import { describe } from "vite-plus/test";

import * as ServerConfig from "../config.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as SqlitePersistence from "../persistence/Sqlite.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaChatStart from "./NablaChatStart.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import * as NablaRuntime from "./runtime.ts";

const project = ProjectId.make("project-app");
const task = ThreadId.make("thread-task");
const claude = ProviderInstanceId.make("claudeAgent");
const claudeDriver = ProviderDriverKind.make("claudeAgent");
const codexDriver = ProviderDriverKind.make("codex");
const localDriver = ProviderDriverKind.make("localModel");
const reviewer = NablaInstanceId.make("nabla-code_reviewer");
const note = "## Memory\nNabla keeps memories you can look up: 2 about this project.";
const at = (minute: number) => DateTime.makeUnsafe(Date.UTC(2026, 10, 16, 12, minute));

const chat = (
  id: string,
  changes: Partial<OrchestrationV2AppThread> = {},
): OrchestrationV2AppThread => ({
  id: ThreadId.make(id),
  projectId: project,
  title: "Release notes",
  providerInstanceId: reviewer,
  modelSelection: { instanceId: reviewer, model: "claude-sonnet-5-5" },
  runtimeMode: "full-access",
  interactionMode: "default",
  branch: null,
  worktreePath: null,
  activeProviderThreadId: null,
  lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: ThreadId.make(id) },
  forkedFrom: null,
  createdBy: "user",
  creationSource: "web",
  createdAt: at(0),
  updatedAt: at(0),
  archivedAt: null,
  settledOverride: null,
  settledAt: null,
  lastVisitedAt: null,
  deletedAt: null,
  ...changes,
});

interface Turn {
  readonly asked: string;
  readonly answered: string;
  /** Minutes past noon at which it ended. */
  readonly ended: number;
  readonly driver?: ProviderDriverKind;
  readonly model?: string;
  readonly instanceId?: ProviderInstanceId;
  readonly status?: OrchestrationV2Run["status"];
  readonly freshContext?: true;
  readonly message?: Partial<
    Pick<OrchestrationV2ConversationMessage, "createdBy" | "scheduledTaskId">
  >;
}

/** Stores a chat the way the engine does, one event at a time. */
const store = Effect.fn("store")(function* (
  thread: OrchestrationV2AppThread,
  turns: ReadonlyArray<Turn>,
) {
  const { apply } = yield* ProjectionStore.ProjectionStoreV2;
  const threadId = thread.id;
  yield* apply({
    id: EventId.make(`${threadId}:created`),
    type: "thread.created",
    threadId,
    occurredAt: thread.createdAt,
    payload: thread,
  });
  for (const [index, turn] of turns.entries()) {
    const key = `${threadId}:${index + 1}`;
    const instanceId = turn.instanceId ?? reviewer;
    const now = at(turn.ended);
    const base = { threadId, occurredAt: now };
    const runId = RunId.make(`run:${key}`);
    const providerThreadId = ProviderThreadId.make(`provider:${key}`);
    const messageId = MessageId.make(`message:${key}`);
    const created = { createdBy: "user", creationSource: "web", ...turn.message } as const;
    yield* apply({
      ...base,
      id: EventId.make(`${key}:provider`),
      type: "provider-thread.updated",
      payload: {
        id: providerThreadId,
        driver: turn.driver ?? claudeDriver,
        providerInstanceId: instanceId,
        providerSessionId: null,
        appThreadId: threadId,
        ownerNodeId: null,
        nativeThreadRef: null,
        nativeConversationHeadRef: null,
        status: "idle",
        firstRunOrdinal: index + 1,
        lastRunOrdinal: index + 1,
        handoffIds: [],
        forkedFrom: null,
        pendingBackgroundTasks: [],
        contextUsage: null,
        nativeMetadata: null,
        goal: null,
        createdAt: now,
        updatedAt: now,
      },
    });
    yield* apply({
      ...base,
      id: EventId.make(`${key}:run`),
      type: "run.updated",
      runId,
      payload: {
        id: runId,
        threadId,
        ordinal: index + 1,
        providerInstanceId: instanceId,
        modelSelection: { instanceId, model: turn.model ?? "claude-opus-5-6" },
        providerThreadId,
        userMessageId: messageId,
        rootNodeId: null,
        activeAttemptId: null,
        status: turn.status ?? "completed",
        requestedAt: now,
        startedAt: now,
        completedAt: (turn.status ?? "completed") === "completed" ? now : null,
        checkpointId: null,
        contextHandoffId: null,
        ...(turn.freshContext === undefined ? {} : { freshContext: turn.freshContext }),
      },
    });
    yield* apply({
      ...base,
      id: EventId.make(`${key}:message`),
      type: "message.updated",
      runId,
      payload: {
        ...created,
        id: messageId,
        threadId,
        runId,
        nodeId: null,
        role: "user",
        text: turn.asked,
        attachments: [],
        streaming: false,
        createdAt: now,
        updatedAt: now,
      },
    });
    const item = {
      threadId,
      runId,
      nodeId: null,
      providerThreadId,
      providerTurnId: null,
      nativeItemRef: null,
      parentItemId: null,
      status: "completed" as const,
      title: null,
      startedAt: now,
      completedAt: now,
      updatedAt: now,
    };
    const items: ReadonlyArray<OrchestrationV2TurnItem> = [
      {
        ...item,
        ...created,
        id: TurnItemId.make(`${key}:asked`),
        ordinal: index * 10,
        type: "user_message",
        messageId,
        inputIntent: "turn_start",
        text: turn.asked,
        attachments: [],
      },
      {
        ...item,
        id: TurnItemId.make(`${key}:thinking-aloud`),
        ordinal: index * 10 + 1,
        type: "assistant_message",
        messageId: MessageId.make(`${key}:thinking-aloud`),
        text: "Let me look at the files first.",
        streaming: false,
      },
      {
        ...item,
        id: TurnItemId.make(`${key}:answered`),
        ordinal: index * 10 + 2,
        type: "assistant_message",
        messageId: MessageId.make(`${key}:answered`),
        text: turn.answered,
        streaming: false,
      },
    ];
    for (const payload of items) {
      yield* apply({
        ...base,
        id: EventId.make(String(payload.id)),
        type: "turn-item.updated",
        runId,
        payload,
      });
    }
  }
});

const harness = (
  input: {
    readonly configured?: boolean;
    readonly answer?: Effect.Effect<
      NablaMemoryStartResponse,
      NablaControlPlane.NablaControlPlaneError
    >;
  } = {},
) => {
  const requests: Array<NablaMemoryStartRequest> = [];
  const layer = NablaChatStart.layer.pipe(
    Layer.provideMerge(
      Layer.effectDiscard(
        Effect.gen(function* () {
          yield* (yield* NablaAgentDirectory.NablaAgentDirectory).replace({
            revision: "1",
            agents: [{ agentId: "code_reviewer", instanceId: reviewer } as NablaEngineAgent],
            installed: [],
          });
        }),
      ),
    ),
    Layer.provideMerge(NablaAgentDirectory.layer),
    Layer.provide(
      Layer.mergeAll(
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          memoryStart: (request) =>
            Effect.suspend(() => {
              requests.push(request);
              return (
                input.answer ??
                Effect.succeed({
                  text: note,
                  ...(request.previousThreadId === undefined ? {} : { previousChat: "open" }),
                })
              );
            }),
        }),
        Layer.succeed(NablaConfig.NablaConfig, {
          configured: input.configured ?? true,
        } as NablaConfig.NablaConfig["Service"]),
        Layer.mock(NablaTaskThreads.NablaTaskThreads)({
          isTaskThread: (threadId) => Effect.succeed(threadId === task),
        }),
      ),
    ),
    Layer.provideMerge(ProjectionStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory))),
  );
  return { layer, requests };
};

/** The first message of a new chat with the reviewer, unless `changes` says otherwise. */
const begin = Effect.fn("begin")(function* (
  changes: Partial<NablaChatStart.NablaChatStartInput> = {},
) {
  const chats = yield* ProjectionStore.ProjectionStoreV2;
  return yield* (yield* NablaChatStart.NablaChatStart).begin({
    thread: chat("thread-new"),
    message: { createdBy: "user" },
    query: "Fix the build",
    instanceId: reviewer,
    driver: claudeDriver,
    model: "claude-sonnet-5-5",
    isNewChat: true,
    canLookUp: Effect.succeed(true),
    runsHere: Effect.succeed(false),
    chats,
    ...changes,
  });
});

const turn = (asked: string, answered: string, ended: number, changes: Partial<Turn> = {}) => ({
  asked,
  answered,
  ended,
  ...changes,
});

describe("what a new chat is told", () => {
  it.effect("asks as the thread's agent, the way the agent's own memory tools do", () => {
    const { layer, requests } = harness();
    return Effect.gen(function* () {
      expect(yield* begin({ instanceId: claude })).toEqual({ text: note });
      expect(yield* begin({ query: "x".repeat(9_000) })).toEqual({ text: note });
      expect(requests).toEqual([
        { threadId: "thread-new", agentId: "basic:claudeAgent", query: "Fix the build" },
        { threadId: "thread-new", agentId: "code_reviewer", query: "x".repeat(2_000) },
      ]);
    }).pipe(Effect.provide(layer));
  });

  it.effect("leaves alone a delegated task, whose first message already has its memories", () => {
    const { layer, requests } = harness();
    return Effect.gen(function* () {
      expect(yield* begin({ thread: chat(task) })).toBeUndefined();
      // An agent this engine does not list has no name to ask with.
      const unlisted = NablaInstanceId.make("nabla-unlisted");
      expect(yield* begin({ instanceId: unlisted })).toBeUndefined();
      expect(requests).toEqual([]);
    }).pipe(Effect.provide(layer));
  });

  it.effect("never calls a Nabla that is not linked", () => {
    const { layer, requests } = harness({ configured: false });
    return Effect.gen(function* () {
      expect(yield* begin()).toBeUndefined();
      expect(requests).toEqual([]);
    }).pipe(Effect.provide(layer));
  });

  it.effect("starts without a word when there is nothing to tell, or when Nabla fails", () =>
    Effect.gen(function* () {
      const failure = new NablaControlPlane.NablaControlPlaneUnreachableError({
        operation: "memoryStart",
        reason: "transport",
      });
      for (const answer of [Effect.succeed({ text: "" }), Effect.fail(failure)]) {
        expect(yield* begin().pipe(Effect.provide(harness({ answer }).layer))).toBeUndefined();
      }
    }),
  );

  it.effect("says nothing of memories to a model that can't call tools", () => {
    const { layer, requests } = harness();
    return Effect.gen(function* () {
      const talker = {
        driver: localDriver,
        model: "ep_0123456789abcdef",
        canLookUp: Effect.succeed(false),
        runsHere: Effect.succeed(true),
      };
      expect(yield* begin(talker)).toBeUndefined();
      expect(requests).toEqual([]);
      yield* store(chat("thread-last"), [turn("Which port?", "8443.", 1)]);
      const told = yield* begin(talker);
      expect(told?.text).toMatch(/^## Your last chat in this project\n[^]*You: 8443\.$/u);
      expect(requests).toHaveLength(1);
    }).pipe(Effect.provide(layer));
  });

  it.effect("waits four seconds at most", () => {
    const { layer } = harness({ answer: Effect.never });
    return Effect.gen(function* () {
      const started = yield* Effect.forkChild(begin());
      yield* TestClock.adjust("4 seconds");
      expect(yield* Fiber.join(started)).toBeUndefined();
    }).pipe(Effect.provide(layer));
  });

  // The turn start reads it as an optional reference, so an engine that lost the layer would only
  // ever show as chats that are told nothing.
  it.effect("comes with the Nabla services the server runs below its runtime", () => {
    const calls: Array<{ readonly url: string; readonly body: unknown }> = [];
    const services = (keyFile: string) =>
      NablaRuntime.layerServices.pipe(
        Layer.provide(
          Layer.mergeAll(
            ConfigProvider.layer(
              ConfigProvider.fromEnv({
                env: {
                  NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
                  NABLA_CONNECTION_KEY_FILE: keyFile,
                },
              }),
            ),
            Layer.succeed(
              HttpClient.HttpClient,
              HttpClient.make((request) =>
                Effect.sync(() => {
                  const body =
                    request.body._tag === "Uint8Array"
                      ? JSON.parse(new TextDecoder().decode(request.body.body))
                      : undefined;
                  if (request.method === "POST") calls.push({ url: request.url, body });
                  return HttpClientResponse.fromWeb(request, Response.json({ text: note }));
                }),
              ),
            ),
            ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-chat-start-" }).pipe(
              Layer.provideMerge(NodeServices.layer),
            ),
            NodeCrypto.layer,
          ),
        ),
      );
    return Effect.gen(function* () {
      const fileSystem = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const folder = yield* fileSystem.makeTempDirectoryScoped({ prefix: "nabla-start-key-" });
      const keyFile = path.join(folder, "engine.key");
      yield* fileSystem.writeFileString(keyFile, "test-key");
      const started = yield* begin({ instanceId: claude }).pipe(
        Effect.provide(
          Layer.merge(
            services(keyFile),
            ProjectionStore.layer.pipe(Layer.provide(SqlitePersistence.layerMemory)),
          ),
        ),
      );
      expect(started).toEqual({ text: note });
      expect(calls).toEqual([
        {
          url: "http://127.0.0.1:8100/api/connections/chat-engine/engine/memory/start",
          body: { threadId: "thread-new", agentId: "basic:claudeAgent", query: "Fix the build" },
        },
      ]);
    }).pipe(Effect.scoped, Effect.provide(NodeServices.layer));
  });
});

describe("a specialized agent's last chat", () => {
  it.effect("goes on from how it ended, with the person's words and the final answers", () => {
    const { layer, requests } = harness();
    return Effect.gen(function* () {
      yield* store(chat("thread-older"), [turn("Older question", "Older answer", 5)]);
      yield* store(chat("thread-last", { archivedAt: at(20) }), [
        turn("Which branch do we ship?", "`release/2`.", 10),
        turn("Write the notes", "Done, in NOTES.md.", 12),
      ]);

      expect(yield* begin()).toEqual({
        continuedFrom: "thread-last",
        text: [
          "## Your last chat in this project\nThis is how it ended at 2026-11-16 12:12 UTC. It is background: the message below decides what to do now.",
          "User: Which branch do we ship?",
          "You: `release/2`.",
          "User: Write the notes",
          "You: Done, in NOTES.md.",
          'engine_thread_read({threadId:"thread-last"}) opens the whole chat.',
          note,
        ].join("\n\n"),
      });
      expect(requests[0]?.previousThreadId).toBe("thread-last");
    }).pipe(Effect.provide(layer));
  });

  it.effect("is a person's own chat with this agent in this project", () => {
    const { layer, requests } = harness();
    const parent = ThreadId.make("thread-parent");
    const under = (relationshipToParent: "fork" | "subagent", sideChat?: true) => ({
      lineage: {
        parentThreadId: parent,
        relationshipToParent,
        rootThreadId: parent,
        ...(sideChat === undefined ? {} : { sideChat }),
      },
    });
    return Effect.gen(function* () {
      yield* store(chat("thread-mine"), [turn("Mine", "Yours", 1)]);
      const others: ReadonlyArray<readonly [string, Partial<OrchestrationV2AppThread>, Turn]> = [
        ["other-project", { projectId: ProjectId.make("project-other") }, turn("q", "a", 30)],
        ["other-agent", { providerInstanceId: claude }, turn("q", "a", 31, { instanceId: claude })],
        ["agent-made", { createdBy: "agent" }, turn("q", "a", 32)],
        ["subagent", under("subagent"), turn("q", "a", 33)],
        ["side-chat", under("fork", true), turn("q", "a", 34)],
        ["deleted", { deletedAt: at(40) }, turn("q", "a", 35)],
        ["unfinished", {}, turn("q", "a", 36, { status: "running" })],
        ["from-an-agent", {}, turn("q", "a", 37, { message: { createdBy: "agent" } })],
        [
          "scheduled",
          {},
          turn("q", "a", 38, { message: { scheduledTaskId: ScheduledTaskId.make("daily") } }),
        ],
        [
          "outside-app",
          { linkOrigin: { sessionId: "session-1", label: "Phone bot" } },
          turn("q", "a", 39),
        ],
      ];
      for (const [id, changes, last] of others) yield* store(chat(id, changes), [last]);
      // The new chat itself has a turn that failed before a provider took it.
      yield* store(chat("thread-new"), [turn("q", "a", 50, { status: "failed" })]);

      expect((yield* begin())?.continuedFrom).toBe("thread-mine");
      expect(requests[0]?.previousThreadId).toBe("thread-mine");
    }).pipe(Effect.provide(layer));
  });

  it.effect("only goes along in a person's own new chat with a specialized agent", () => {
    const { layer, requests } = harness();
    const source = ThreadId.make("thread-last");
    const lineage = {
      parentThreadId: source,
      relationshipToParent: "fork" as const,
      rootThreadId: source,
    };
    const guestShare = {
      id: GuestShareId.make("share-1"),
      host: "share.example",
      createdAt: "2026-11-16T12:00:00.000Z",
      expiresAt: "2026-11-17T12:00:00.000Z",
      guestName: null,
      messages: [],
    };
    const linkOrigin = { sessionId: "session-1", label: "Phone bot" };
    return Effect.gen(function* () {
      yield* store(chat("thread-last"), [
        turn("Ship it", "Shipped.", 10),
        turn("Thanks", "Any time.", 11, { instanceId: claude }),
      ]);
      const starts: ReadonlyArray<Partial<NablaChatStart.NablaChatStartInput>> = [
        { instanceId: claude },
        { isNewChat: false },
        { message: { createdBy: "agent" } },
        { message: { createdBy: "user", scheduledTaskId: ScheduledTaskId.make("daily") } },
        { thread: chat("thread-new", { createdBy: "agent" }) },
        { thread: chat("thread-new", { lineage }) },
        { thread: chat("thread-new", { guestShare }) },
        { thread: chat("thread-new", { linkOrigin }) },
        { thread: chat("thread-new", { historyOrigin: "v1_import" }) },
      ];
      for (const start of starts) expect(yield* begin(start)).toEqual({ text: note });
      expect(requests.map((request) => request.previousThreadId)).toEqual(
        starts.map(() => undefined),
      );
    }).pipe(Effect.provide(layer));
  });

  it.effect("stays with the company that read it", () => {
    const { layer } = harness();
    const secret = "The launch is on Friday.";
    return Effect.gen(function* () {
      yield* store(chat("thread-last"), [
        turn("When is the launch?", secret, 10, { driver: codexDriver, model: "gpt-6-codex" }),
        turn("Write the notes", "Done.", 12),
      ]);

      // Claude wrote the last turn, OpenAI the one before it.
      const sameCompany = yield* begin();
      expect(sameCompany?.continuedFrom).toBe("thread-last");
      expect(sameCompany?.text).toContain("You: Done.");
      expect(sameCompany?.text).not.toContain(secret);
      expect(sameCompany?.text).not.toContain("When is the launch?");

      const openai = yield* begin({ driver: codexDriver, model: "gpt-6" });
      expect(openai).toEqual({
        text: `## Your last chat in this project\nIt ended at 2026-11-16 12:12 UTC. Another provider's model answered in it, so none of its text is in this message. If the message below depends on it, read it with engine_thread_read({threadId:"thread-last"}).\n\n${note}`,
      });

      // Nothing leaves this computer, except through a model that Ollama runs in its cloud.
      const runsHere = Effect.succeed(true);
      const local = yield* begin({ driver: localDriver, model: "qwen4:32b", runsHere });
      expect(local?.text).toContain(secret);
      expect(local?.text).not.toContain("engine_thread_read");
      expect(yield* begin({ driver: localDriver, model: "gpt-oss:120b-cloud" })).toEqual({
        text: note,
      });
    }).pipe(Effect.provide(layer));
  });

  it.effect("leaves this computer with no model of Labs, also not one that read it here", () => {
    const { layer } = harness();
    const labs = { driver: localDriver, model: "ep_0123456789abcdef" };
    return Effect.gen(function* () {
      yield* store(chat("thread-last"), [turn("When is the launch?", "On Friday.", 10, labs)]);
      const here = yield* begin({ ...labs, runsHere: Effect.succeed(true) });
      expect(here?.text).toContain("On Friday.");
      // Someone moved the model to another computer since. A run does not tell where it ran.
      expect(yield* begin(labs)).toEqual({ text: note });
    }).pipe(Effect.provide(layer));
  });

  it.effect("takes a model whose company it does not know for itself alone", () => {
    const { layer } = harness();
    return Effect.gen(function* () {
      yield* store(chat("thread-last"), [turn("Ship it", "Shipped.", 10, { model: "glm-5" })]);
      expect((yield* begin({ model: "glm-5" }))?.continuedFrom).toBe("thread-last");
      expect((yield* begin({ model: "claude-opus-5-6" }))?.continuedFrom).toBeUndefined();
      expect((yield* begin({ model: "kimi-k3" }))?.continuedFrom).toBeUndefined();
    }).pipe(Effect.provide(layer));
  });

  it.effect("is not mentioned when Nabla keeps it closed, or cannot tell", () =>
    Effect.gen(function* () {
      for (const answer of [{ text: note, previousChat: "closed" as const }, { text: note }]) {
        const { layer } = harness({ answer: Effect.succeed(answer) });
        yield* Effect.gen(function* () {
          yield* store(chat("thread-last"), [turn("Open my notes", "They say: Friday.", 10)]);
          expect(yield* begin()).toEqual({ text: note });
        }).pipe(Effect.provide(layer));
      }
    }),
  );

  it.effect("starts where the person started over", () => {
    const { layer } = harness();
    return Effect.gen(function* () {
      yield* store(chat("thread-last"), [
        turn("Before", "Left behind.", 10),
        turn("After", "Carried on.", 12, { freshContext: true }),
        turn("/compact", "", 14),
      ]);
      const text = (yield* begin())?.text;
      expect(text).toContain("User: After\n\nYou: Carried on.");
      expect(text).not.toContain("Before");
      expect(text).not.toContain("compact");
    }).pipe(Effect.provide(layer));
  });

  it.effect("takes the newest turns that fit, and of a long message its start and its end", () => {
    const { layer } = harness();
    const long = (name: string) => `${name} starts. ${"말 ".repeat(2_000)}${name} ends.`;
    const carried = (text: string | undefined) => text!.slice(0, text!.indexOf(note));
    return Effect.gen(function* () {
      yield* store(
        chat("thread-last"),
        ["First", "Second", "Third"].map((name, index) => turn(`${name}?`, long(name), 10 + index)),
      );
      const text = carried((yield* begin())?.text);
      expect(text).toContain("Third starts.");
      expect(text).toContain("[…]");
      expect(text).toContain("Third ends.");
      expect(text).toContain("Second ends.");
      expect(text).not.toContain("First");
      expect(text.length).toBeLessThan(3_300);

      const model = { driver: localDriver, model: "qwen4:32b", runsHere: Effect.succeed(true) };
      const local = carried((yield* begin(model))?.text);
      expect(local).toContain("Third ends.");
      expect(local.length).toBeLessThan(1_400);
    }).pipe(Effect.provide(layer));
  });
});

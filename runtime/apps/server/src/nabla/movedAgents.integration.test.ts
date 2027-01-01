/**
 * Chats of an agent that Nabla moved to another account or company under the same instance id,
 * also when it moved because a plan reached its limit (interface 4.14).
 */
import { assert, describe, it } from "@effect/vitest";
import {
  CommandId,
  MessageId,
  type ModelSelection,
  type NablaEngineAgent,
  type NablaNextPlanRequest,
  type OrchestrationV2ProviderThread,
  ProjectId,
  ProviderDriverKind,
  ProviderInstanceId,
  type ProviderSessionId,
  ProviderThreadId,
  ProviderTurnId,
  ThreadId,
  TurnItemId,
} from "@nabla-engine/contracts";
import type { ProviderInstance } from "@nabla-engine/provider-core/server/driver";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import { makeProviderFailure } from "@nabla-engine/provider-core/server/failure";
import { checkpointWorkspace } from "@nabla-engine/provider-testing/replayWorkspace";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import { HttpRouter, HttpServerRequest } from "effect/http";
import * as PubSub from "effect/PubSub";
import * as Ref from "effect/Ref";
import * as Stream from "effect/Stream";

import { ClaudeProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/ClaudeAdapterV2.ts";
import { CodexProviderCapabilitiesV2 } from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import * as EffectWorker from "../orchestration-v2/EffectWorker.ts";
import * as Orchestrator from "../orchestration-v2/Orchestrator.ts";
import * as ProviderAdapterRegistry from "../orchestration-v2/ProviderAdapterRegistry.ts";
import * as ProviderReplayHarness from "../orchestration-v2/testkit/ProviderReplayHarness.ts";
import * as ProviderSessionManager from "../orchestration-v2/ProviderSessionManager.ts";
import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import * as ProviderInstanceRegistryMutator from "../provider/ProviderInstanceRegistryMutator.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import { NablaAccountRoom } from "./NablaAccountRoom.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentRegistry from "./NablaAgentRegistry.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaEngineApi from "./NablaEngineApi.ts";
import * as NablaEngineRegistry from "./NablaEngineRegistry.ts";
import * as NablaNextPlan from "./NablaNextPlan.ts";

const AGENT = ProviderInstanceId.make("nabla-bug_fixer");
const CODEX = ProviderDriverKind.make("codex");
const CLAUDE = ProviderDriverKind.make("claudeAgent");
const ON_CODEX: ModelSelection = { instanceId: AGENT, model: "gpt-test" };
const ON_CLAUDE: ModelSelection = { instanceId: AGENT, model: "claude-test" };
const threadId = ThreadId.make("thread:moved-agent");
const otherThreadId = ThreadId.make("thread:other");
const BUSY_ACCOUNT =
  "Another chat of this agent is still working on the previous account. Stop it there, or try again when it ends.";
const MODELS = {
  codex: "gpt-test",
  codexSecond: "gpt-test",
  claude: "claude-test",
  claudeSecond: "claude-test",
} as const;

/** Each account has its own conversations. */
const ACCOUNTS = {
  codex: { driver: CODEX, capabilities: CodexProviderCapabilitiesV2 },
  codexSecond: { driver: CODEX, capabilities: CodexProviderCapabilitiesV2 },
  claude: { driver: CLAUDE, capabilities: ClaudeProviderCapabilitiesV2 },
  claudeSecond: { driver: CLAUDE, capabilities: ClaudeProviderCapabilitiesV2 },
} as const;
type Account = keyof typeof ACCOUNTS;
/** The person's own instances, one for each account folder that the agent moves between. */
const PERSONAL = (Object.keys(ACCOUNTS) as Array<Account>).map(
  (account) => [ProviderInstanceId.make(account), account] as const,
);
/** A second instance of the person's on the first Claude folder, which may sign in another way. */
const TWIN = ProviderInstanceId.make("claudeTwin");

/** Something that has begun and goes on once the test lets it. */
interface Hold {
  readonly started: Deferred.Deferred<void>;
  readonly release: Deferred.Deferred<void>;
}
const makeHold = Effect.all({ started: Deferred.make<void>(), release: Deferred.make<void>() });

/** Nabla as a turn at its plan's limit meets it. */
interface NextPlan {
  /** The account that takes the agent over; null when no plan has room. */
  readonly to: Account | null;
  readonly second?: Account;
  readonly requests?: Array<NablaNextPlanRequest>;
  /** Holds Nabla's answer back. */
  readonly held?: Hold;
}

interface Turn {
  readonly account: Account;
  /** Counts how often the instance had been built anew when this turn's session was opened. */
  readonly build: number;
  readonly providerThreadId: ProviderThreadId;
  readonly providerSessionId: ProviderSessionId;
  readonly text: string;
}

interface AdapterInput {
  readonly account: Account;
  readonly build: number;
  readonly turns: Ref.Ref<ReadonlyArray<Turn>>;
  /** Runs of the chat held open until released, by ordinal. */
  readonly held?: ReadonlyMap<number, Hold>;
  readonly limitedRunOrdinal?: number;
  /** The provider turns the account away where it would otherwise be at its limit. */
  readonly refused?: boolean;
  readonly background?: boolean;
  readonly codexCommands?: ReadonlySet<ThreadId>;
  readonly otherLimit?: number;
  readonly closed: Ref.Ref<ReadonlyArray<Account>>;
  readonly secondLimit?: boolean;
  /** The first run of a task that the chat delegates ends at the limit. */
  readonly limitedTask?: boolean;
}

/** A CLI that answers each turn, and resumes only what its account holds, as real ones do. */
const makeAdapter = (input: AdapterInput): ProviderAdapter.ProviderAdapterV2["Service"] => {
  const { account } = input;
  const { driver, capabilities } = ACCOUNTS[account];
  const unused = (detail: string) =>
    Effect.fail(new ProviderAdapter.ProviderAdapterProtocolError({ driver, detail }));
  return {
    instanceId: AGENT,
    driver,
    getCapabilities: () => Effect.succeed(capabilities),
    planSelectionTransition: () => Effect.succeed({ type: "apply_on_next_turn" }),
    openSession: ({ providerSessionId, runtimePolicy, modelSelection }) =>
      Effect.gen(function* () {
        yield* Effect.addFinalizer(() =>
          Ref.update(input.closed, (closed) => [...closed, account]),
        );
        const background = input.background === true && driver === CLAUDE;
        const commands = account === "codex" ? input.codexCommands : undefined;
        const events = yield* PubSub.unbounded<ProviderAdapter.ProviderAdapterV2Event>();
        const now = yield* DateTime.now;
        const runtime: ProviderAdapter.ProviderAdapterV2SessionRuntime = {
          instanceId: AGENT,
          driver,
          providerSessionId,
          providerSession: {
            id: providerSessionId,
            driver,
            providerInstanceId: AGENT,
            status: "ready",
            cwd: runtimePolicy.cwd ?? process.cwd(),
            model: modelSelection.model,
            capabilities,
            createdAt: now,
            updatedAt: now,
            lastError: null,
          },
          events: Stream.fromPubSub(events),
          ...(background ? { backgroundTasksEndWithProcess: true as const } : {}),
          hasPendingBackgroundWork: Effect.sync(() => background || (commands?.size ?? 0) > 0),
          ...(driver === CODEX
            ? {
                hasPendingBackgroundWorkForThread: (thread) =>
                  Effect.sync(
                    () => thread.appThreadId !== null && commands?.has(thread.appThreadId) === true,
                  ),
              }
            : {}),
          ensureThread: ({ threadId: appThreadId }) =>
            Effect.gen(function* () {
              const createdAt = yield* DateTime.now;
              const nativeId = `${account}:${appThreadId}`;
              return {
                id: ProviderThreadId.make(`provider-thread:${nativeId}`),
                driver,
                providerInstanceId: AGENT,
                providerSessionId,
                appThreadId,
                ownerNodeId: null,
                nativeThreadRef: { driver, nativeId, strength: "strong" },
                nativeConversationHeadRef: null,
                status: "idle",
                firstRunOrdinal: null,
                lastRunOrdinal: null,
                handoffIds: [],
                contextUsage: null,
                forkedFrom: null,
                createdAt,
                updatedAt: createdAt,
              } satisfies OrchestrationV2ProviderThread;
            }),
          resumeThread: ({ providerThread }) =>
            providerThread.nativeThreadRef?.nativeId?.startsWith(`${account}:`)
              ? Effect.succeed(providerThread)
              : unused("this account has no such conversation"),
          compactThread: (turn) => runtime.startTurn(turn),
          startTurn: (turn) =>
            Effect.gen(function* () {
              yield* Effect.yieldNow;
              yield* Ref.update(input.turns, (turns) => [
                ...turns,
                {
                  account,
                  build: input.build,
                  providerThreadId: turn.providerThread.id,
                  providerSessionId,
                  text: turn.message.text,
                },
              ]);
              const inChat = turn.threadId === threadId;
              const hold = inChat ? input.held?.get(turn.runOrdinal) : undefined;
              const providerTurnId = ProviderTurnId.make(
                `provider-turn:${driver}:${turn.runOrdinal}:${turn.attemptId}`,
              );
              const startedAt = yield* DateTime.now;
              const turnUpdate = (status: "running" | "completed" | "failed") => ({
                type: "provider_turn.updated" as const,
                driver,
                providerTurn: {
                  id: providerTurnId,
                  providerThreadId: turn.providerThread.id,
                  nodeId: turn.rootNodeId,
                  runAttemptId: turn.attemptId,
                  nativeTurnRef: {
                    driver,
                    nativeId: `native-turn:${turn.runOrdinal}`,
                    strength: "strong" as const,
                  },
                  ordinal: turn.runOrdinal,
                  status,
                  startedAt,
                  completedAt: status === "running" ? null : startedAt,
                },
              });
              yield* PubSub.publish(events, turnUpdate("running"));
              const limited = inChat
                ? turn.runOrdinal === input.limitedRunOrdinal ||
                  (input.secondLimit && turn.runOrdinal === 2)
                : turn.runOrdinal === input.otherLimit ||
                  (input.limitedTask === true && turn.runOrdinal === 1);
              const item = {
                threadId: turn.threadId,
                runId: turn.runId,
                nodeId: turn.rootNodeId,
                providerThreadId: turn.providerThread.id,
                providerTurnId,
                nativeItemRef: null,
                parentItemId: null,
                title: null,
                startedAt,
                updatedAt: startedAt,
              };
              // Only the interrupted command needs an item for the restart note. The other
              // chat's work is visible through the adapter alone.
              if (limited && commands?.has(turn.threadId)) {
                yield* PubSub.publish(events, {
                  type: "turn_item.updated",
                  driver,
                  turnItem: {
                    id: TurnItemId.make(`command:${turn.threadId}:${turn.runOrdinal}`),
                    ...item,
                    ordinal: turn.runOrdinal * 100,
                    status: "running",
                    completedAt: null,
                    type: "command_execution",
                    input: "build",
                  },
                });
              }
              if (background) {
                yield* PubSub.publish(events, {
                  type: "provider_thread.updated",
                  driver,
                  providerThread: {
                    ...turn.providerThread,
                    pendingBackgroundTasks: [
                      { kind: "command", taskId: "build", description: "Build the app" },
                      { kind: "monitor", taskId: "watch", description: "Watch the build" },
                      { kind: "subagent", taskId: "review", description: "Review the app" },
                    ],
                  },
                });
              }
              const answer = Effect.gen(function* () {
                yield* PubSub.publish(events, turnUpdate(limited ? "failed" : "completed"));
                yield* PubSub.publish(events, {
                  type: "turn_item.updated",
                  driver,
                  turnItem: {
                    id: TurnItemId.make(`turn-item:${turn.threadId}:${driver}:${turn.runOrdinal}`),
                    ...item,
                    ordinal: turn.runOrdinal * 100 + 1,
                    status: "completed",
                    completedAt: startedAt,
                    type: "assistant_message",
                    messageId: MessageId.make(
                      `message:${turn.threadId}:${driver}:${turn.runOrdinal}`,
                    ),
                    text: `${account} answer ${turn.runOrdinal}`,
                    streaming: false,
                  },
                });
                yield* PubSub.publish(events, {
                  type: "turn.terminal",
                  driver,
                  providerThreadId: turn.providerThread.id,
                  providerTurnId,
                  runOrdinal: turn.runOrdinal,
                  ...(limited
                    ? {
                        status: "failed" as const,
                        failureItemOrdinal: turn.runOrdinal * 100 + 2,
                        failure: makeProviderFailure(
                          input.refused
                            ? { message: "This plan has ended.", code: "api_error_403" }
                            : {
                                message: "You have hit your limit.",
                                code: "usage_limit",
                                class: "usage_limit",
                              },
                        ),
                      }
                    : { status: "completed" as const, failure: null }),
                  threadDisposition: "reusable",
                });
              });
              if (hold === undefined) return yield* answer;
              // Like a real CLI, a long turn runs on after its start.
              yield* Effect.forkDetach(Effect.andThen(Deferred.await(hold.release), answer));
              yield* Deferred.succeed(hold.started, undefined);
            }),
          steerTurn: () => unused("a moved agent takes no message into an old turn"),
          interruptTurn: () => Effect.void,
          respondToRuntimeRequest: () => Effect.void,
          readThreadSnapshot: () => unused("no snapshots here"),
          rollbackThread: () => unused("no rewind here"),
          forkThread: () => unused("no fork here"),
        };
        return runtime;
      }),
  };
};

/** Asks a Nabla that answers with `plan`, and then runs the agent there. */
const layerNextPlan = (
  { held, requests }: NextPlan,
  agent: {
    readonly account: Effect.Effect<Account>;
    readonly target: Effect.Effect<Account | null>;
    readonly move: Effect.Effect<void>;
  },
) =>
  NablaNextPlan.layer(() => ({})).pipe(
    Layer.provide(
      Layer.mergeAll(
        Layer.succeed(NablaConfig.NablaConfig, {
          configured: true,
        } as NablaConfig.NablaConfig["Service"]),
        Layer.mock(NablaControlPlane.NablaControlPlane)({
          nextPlan: (request) =>
            Effect.gen(function* () {
              requests?.push(request);
              if (held !== undefined) {
                yield* Deferred.succeed(held.started, undefined);
                yield* Deferred.await(held.release);
              }
              const to = yield* agent.target;
              return to === null
                ? { next: null, why: "no_room", from: "Codex", to: null }
                : {
                    next: { instanceId: AGENT, model: MODELS[to], effort: null },
                    why: null,
                    from: "Codex",
                    to: "Claude Code",
                  };
            }),
        }),
        Layer.mock(NablaAgentRegistry.NablaAgentRegistry)({ sync: Effect.void }),
        Layer.mock(ProviderInstanceRegistryMutator.ProviderInstanceRegistryMutator)({
          reconcile: () => agent.move,
        }),
        Layer.mock(ProviderInstanceRegistry.ProviderInstanceRegistry)({
          getInstance: () =>
            Effect.map(
              agent.account,
              (account) =>
                ({
                  driverKind: ACCOUNTS[account].driver,
                  enabled: true,
                  snapshot: {
                    getSnapshot: Effect.succeed({ models: [{ slug: MODELS[account] }] }),
                  },
                }) as unknown as ProviderInstance,
            ),
        }),
        ServerSettings.layerTest({
          providerInstances: { [AGENT]: { driver: CODEX, enabled: true } },
        }),
      ),
    ),
    Layer.provideMerge(
      Layer.mock(NablaAgentDirectory.NablaAgentDirectory)({
        lookup: () =>
          Effect.flatMap(agent.account, (account) =>
            Effect.succeedSome({
              agentId: "bug_fixer",
              instanceId: AGENT,
              accountVersion: `version-${account}`,
            } as NablaEngineAgent),
          ),
      }),
    ),
  );

interface Chat {
  readonly send: (
    ordinal: number,
    selection: ModelSelection | undefined,
    mode?: "queue_after_active" | "steer",
  ) => Effect.Effect<void>;
  readonly ended: (ordinal: number) => Effect.Effect<void>;
}

/** Chats whose agent `move` puts on another account, as Nabla's registry does. */
const withAgentChat = <A, E>(
  name: string,
  options: Pick<
    AdapterInput,
    | "held"
    | "limitedRunOrdinal"
    | "limitedTask"
    | "refused"
    | "background"
    | "codexCommands"
    | "otherLimit"
  > & {
    readonly nextPlan?: NextPlan;
    readonly twin?: boolean;
  },
  test: (
    chat: Chat & {
      readonly orchestrator: Orchestrator.OrchestratorV2["Service"];
      readonly sessions: ProviderSessionManager.ProviderSessionManagerV2["Service"];
      readonly turns: Effect.Effect<ReadonlyArray<Turn>>;
      readonly closed: Effect.Effect<ReadonlyArray<Account>>;
      readonly move: (account: Account) => Effect.Effect<void>;
      /** Saves the agent anew on its account, such as under another name. */
      readonly change: Effect.Effect<void>;
      readonly otherChat: Effect.Effect<Chat>;
    },
  ) => Effect.Effect<A, E>,
) =>
  Effect.gen(function* () {
    const { nextPlan, twin, ...adapterOptions } = options;
    const personal = new Map<ProviderInstanceId, Account>(PERSONAL);
    if (twin === true) personal.set(TWIN, "claude");
    const cwd = yield* checkpointWorkspace(name);
    const turns = yield* Ref.make<ReadonlyArray<Turn>>([]);
    const closed = yield* Ref.make<ReadonlyArray<Account>>([]);
    const built = (account: Account, build: number) => ({
      account,
      build,
      adapter: makeAdapter({
        account,
        build,
        turns,
        closed,
        secondLimit: nextPlan?.second !== undefined,
        ...adapterOptions,
      }),
    });
    const current = yield* Ref.make(built("codex", 0));
    const rebuild = (account?: Account) =>
      Ref.update(current, (last) => built(account ?? last.account, last.build + 1));
    const target = Ref.get(current).pipe(
      Effect.map(({ account }) =>
        account === nextPlan?.to ? (nextPlan.second ?? account) : (nextPlan?.to ?? null),
      ),
    );
    const layerRegistry = Layer.succeed(
      ProviderAdapterRegistry.ProviderAdapterRegistryV2,
      ProviderAdapterRegistry.ProviderAdapterRegistryV2.of({
        get: (instanceId) =>
          instanceId === AGENT
            ? Ref.get(current).pipe(Effect.map(({ adapter }) => adapter))
            : Effect.fail(
                new ProviderAdapterRegistry.ProviderAdapterRegistryLookupError({ instanceId }),
              ),
        list: () => Effect.succeed([AGENT, ...personal.keys()]),
        getMetadata: (instanceId) =>
          Ref.get(current).pipe(
            Effect.map((agent) => {
              const account = personal.get(instanceId) ?? agent.account;
              return {
                ...ACCOUNTS[account],
                continuationKey: account,
                enabled: true,
                adapter: agent.adapter,
              };
            }),
          ),
      }),
    );
    return yield* Effect.gen(function* () {
      const orchestrator = yield* Orchestrator.OrchestratorV2;
      const worker = yield* EffectWorker.OrchestrationEffectWorkerV2;
      const chat = (id: ThreadId): Chat => ({
        send: (ordinal, selection, mode) =>
          orchestrator
            .dispatch({
              type: "message.dispatch",
              createdBy: "user",
              creationSource: "web",
              commandId: CommandId.make(`command:${name}:${id}:${ordinal}`),
              threadId: id,
              messageId: MessageId.make(`message:${name}:${id}:${ordinal}`),
              text: `Prompt ${ordinal}`,
              attachments: [],
              ...(selection === undefined ? {} : { modelSelection: selection }),
              ...(mode === "steer"
                ? { deliveryIntent: mode, dispatchMode: { type: "start_immediately" } }
                : { dispatchMode: { type: mode ?? "start_immediately" } }),
            })
            .pipe(Effect.asVoid, Effect.orDie),
        ended: (ordinal) =>
          orchestrator.streamStoredEvents.pipe(
            Stream.filter(
              ({ event }) =>
                event.type === "run.updated" &&
                event.threadId === id &&
                event.payload.ordinal === ordinal &&
                (event.payload.status === "completed" || event.payload.status === "failed"),
            ),
            Stream.runHead,
            Effect.andThen(worker.drain()),
            Effect.asVoid,
            Effect.orDie,
          ),
      });
      const create = (id: ThreadId) =>
        orchestrator
          .dispatch({
            type: "thread.create",
            createdBy: "user",
            creationSource: "web",
            commandId: CommandId.make(`command:${name}:${id}:create`),
            threadId: id,
            projectId: ProjectId.make(`project:${name}`),
            title: "Bug fixer",
            modelSelection: ON_CODEX,
            runtimeMode: "full-access",
            interactionMode: "default",
            branch: null,
            worktreePath: cwd,
          })
          .pipe(Effect.as(chat(id)), Effect.orDie);
      return yield* test({
        orchestrator,
        sessions: yield* ProviderSessionManager.ProviderSessionManagerV2,
        turns: Ref.get(turns),
        closed: Ref.get(closed),
        move: rebuild,
        change: rebuild(),
        ...(yield* create(threadId)),
        otherChat: create(otherThreadId),
      });
    }).pipe(
      Effect.provide(
        ProviderReplayHarness.layerWithRegistry(
          {
            name,
            runtimePolicyOverride: {
              cwd,
              approvalPolicy: "never",
              sandboxPolicy: {
                type: "readOnly",
                access: { type: "fullAccess" },
                networkAccess: false,
              },
            },
          },
          layerRegistry,
        ).pipe(
          Layer.provide(
            nextPlan === undefined
              ? Layer.empty
              : layerNextPlan(nextPlan, {
                  account: Effect.map(Ref.get(current), ({ account }) => account),
                  target,
                  move: Effect.flatMap(target, (to) => (to === null ? Effect.void : rebuild(to))),
                }),
          ),
        ),
      ),
    );
  });

describe("a chat whose agent moved", () => {
  it.live("uses the restored account for a turn immediately after lists/read answers", () =>
    withAgentChat("stand-in-ends", {}, ({ turns, move, send, ended }) =>
      Effect.gen(function* () {
        yield* send(1, ON_CODEX);
        yield* ended(1);

        // The settings watcher has not run yet. Only reconciliation can replace the adapter.
        const listed = yield* Ref.make<Account>("codex");
        const routes = NablaEngineApi.layerRoutes.pipe(
          HttpRouter.provideRequest(
            Layer.mergeAll(
              Layer.mock(EmbedTicket.EmbedTicket)({ verifySecret: () => Effect.void }),
              layerNextPlan(
                { to: "claude" },
                {
                  account: Effect.succeed("codex"),
                  target: Effect.succeed("claude"),
                  move: Effect.flatMap(Ref.get(listed), move),
                },
              ),
              ServerSettings.layerTest({}),
              Layer.mock(ProviderRegistry.ProviderRegistry)({ getProviders: Effect.succeed([]) }),
              Layer.mock(NablaAgentRegistry.NablaAgentRegistry)({
                sync: Ref.set(listed, "claude"),
              }),
              Layer.mock(NablaEngineRegistry.NablaEngineRegistry)({ sync: Effect.void }),
              Layer.mock(NablaEngineRegistry.NablaRunningInstances)({}),
            ),
          ),
        );
        const handler = yield* HttpRouter.toHttpEffect(routes);
        const request = HttpServerRequest.fromWeb(
          new Request("http://127.0.0.1/api/nabla/lists/read", { method: "POST" }),
        ).modify({ remoteAddress: Option.some("127.0.0.1") });
        const response = yield* handler.pipe(
          Effect.provideService(HttpServerRequest.HttpServerRequest, request),
        );
        assert.equal(response.status, 200);
        yield* send(2, ON_CLAUDE);
        yield* ended(2);
        assert.deepEqual(
          (yield* turns).map((turn) => turn.account),
          ["codex", "claude"],
        );
      }).pipe(Effect.scoped),
    ),
  );

  it.live("goes on in a new conversation with its history, and finds the old one again", () =>
    withAgentChat("moved-agent", {}, ({ orchestrator, turns, move, send, ended }) =>
      Effect.gen(function* () {
        yield* send(1, ON_CODEX);
        yield* ended(1);
        yield* move("claude");
        yield* send(2, ON_CLAUDE);
        yield* ended(2);
        yield* send(3, ON_CLAUDE);
        yield* ended(3);
        yield* move("codex");
        yield* send(4, ON_CODEX);
        yield* ended(4);

        const [first, second, third, fourth] = yield* turns;
        assert.deepEqual(
          [first, second, third, fourth].map((turn) => turn?.account),
          ["codex", "claude", "claude", "codex"],
        );
        assert.notEqual(second?.providerThreadId, first?.providerThreadId);
        assert.notEqual(second?.providerSessionId, first?.providerSessionId);
        assert.include(second?.text ?? "", "codex answer 1");
        // The next message is just that message, in the same conversation.
        assert.equal(third?.providerThreadId, second?.providerThreadId);
        assert.equal(third?.text, "Prompt 3");
        // Back on the first CLI, its own conversation goes on with what it missed.
        assert.equal(fourth?.providerThreadId, first?.providerThreadId);
        assert.include(fourth?.text ?? "", "claude answer 2");
        assert.notInclude(fourth?.text ?? "", "codex answer 1");

        const projection = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(
          projection.runs.map((run) => run.status),
          ["completed", "completed", "completed", "completed"],
        );
        assert.lengthOf(projection.contextHandoffs, 2);
      }),
    ),
  );

  it.live("goes on with its history on another account of the same company", () =>
    withAgentChat("moved-agent-account", {}, ({ orchestrator, turns, move, send, ended }) =>
      Effect.gen(function* () {
        yield* move("claude");
        yield* send(1, ON_CLAUDE);
        yield* ended(1);
        // The former account's session is still open and idle here.
        yield* move("claudeSecond");
        yield* send(2, ON_CLAUDE);
        yield* ended(2);
        yield* send(3, ON_CLAUDE);
        yield* ended(3);

        const [first, second, third] = yield* turns;
        assert.deepEqual(
          [first, second, third].map((turn) => turn?.account),
          ["claude", "claudeSecond", "claudeSecond"],
        );
        assert.include(second?.text ?? "", "claude answer 1");
        assert.equal(third?.text, "Prompt 3");
        const projection = yield* orchestrator.getThreadProjection(threadId);
        assert.deepEqual(
          projection.runs.map((run) => run.status),
          ["completed", "completed", "completed"],
        );
      }),
    ),
  );

  it.live("takes a changed agent's settings from its next turn on, in the same conversation", () =>
    Effect.gen(function* () {
      const started = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      yield* withAgentChat(
        "changed-agent",
        { held: new Map([[1, { started, release }]]) },
        ({ orchestrator, turns, move, change, send, ended }) =>
          Effect.gen(function* () {
            yield* move("claude");
            yield* Effect.forkChild(send(1, ON_CLAUDE));
            yield* Deferred.await(started);
            // The turn in progress ends on the instance it began on.
            yield* change;
            yield* Deferred.succeed(release, undefined);
            yield* ended(1);
            yield* send(2, ON_CLAUDE);
            yield* ended(2);
            yield* send(3, ON_CLAUDE);
            yield* ended(3);

            const [first, second, third] = yield* turns;
            assert.deepEqual(
              [first, second, third].map((turn) => [turn?.build, turn?.text]),
              [
                [1, "Prompt 1"],
                [2, "Prompt 2"],
                [2, "Prompt 3"],
              ],
            );
            assert.equal(second?.providerThreadId, first?.providerThreadId);
            const projection = yield* orchestrator.getThreadProjection(threadId);
            assert.deepEqual(
              projection.runs.map((run) => run.status),
              ["completed", "completed", "completed"],
            );
            assert.lengthOf(projection.contextHandoffs, 0);
          }),
      );
    }),
  );

  it.live("starts a message queued before the move on the new CLI", () =>
    Effect.gen(function* () {
      const started = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      yield* withAgentChat(
        "moved-agent-queue",
        { held: new Map([[1, { started, release }]]) },
        ({ orchestrator, turns, move, send, ended }) =>
          Effect.gen(function* () {
            yield* Effect.forkChild(send(1, ON_CODEX));
            yield* Deferred.await(started);
            yield* send(2, undefined, "queue_after_active");
            yield* move("claude");
            yield* Deferred.succeed(release, undefined);
            yield* ended(2);

            const [, second] = yield* turns;
            assert.equal(second?.account, "claude");
            assert.include(second?.text ?? "", "codex answer 1");
            const projection = yield* orchestrator.getThreadProjection(threadId);
            assert.deepEqual(
              projection.runs.map((run) => run.status),
              ["completed", "completed"],
            );
          }),
      );
    }),
  );

  it.live("answers on the new CLI what it was asked while a turn ran on the former one", () =>
    Effect.gen(function* () {
      const started = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      yield* withAgentChat(
        "moved-agent-steer",
        { held: new Map([[1, { started, release }]]) },
        ({ orchestrator, turns, move, send, ended }) =>
          Effect.gen(function* () {
            yield* move("claude");
            yield* Effect.forkChild(send(1, ON_CLAUDE));
            yield* orchestrator.streamStoredEvents.pipe(
              Stream.filter(({ event }) => event.type === "provider-turn.updated"),
              Stream.runHead,
              Effect.orDie,
            );
            yield* move("codex");
            yield* send(2, ON_CODEX, "steer");
            yield* Deferred.succeed(release, undefined);
            yield* ended(2);

            const [, second] = yield* turns;
            assert.equal(second?.account, "codex");
            assert.include(second?.text ?? "", "claude answer 1");
            assert.include(second?.text ?? "", "Prompt 2");
            const projection = yield* orchestrator.getThreadProjection(threadId);
            assert.deepEqual(
              projection.runs.map((run) => [run.status, run.modelSelection.model]),
              [
                ["completed", ON_CLAUDE.model],
                ["completed", ON_CODEX.model],
              ],
            );
          }),
      );
    }),
  );

  it.live("refuses to rewind a conversation the agent left behind", () =>
    withAgentChat("moved-agent-rewind", {}, ({ orchestrator, move, send, ended }) =>
      Effect.gen(function* () {
        yield* send(1, ON_CODEX);
        yield* ended(1);
        const { checkpoints } = yield* orchestrator.getThreadProjection(threadId);
        const checkpoint = checkpoints[0]!;
        yield* move("claude");
        const refused = yield* orchestrator
          .dispatch({
            type: "checkpoint.rollback",
            commandId: CommandId.make("command:moved-agent-rewind:back"),
            threadId,
            checkpointId: checkpoint.id,
            scopeId: checkpoint.scopeId,
          })
          .pipe(Effect.flip);
        assert.include(String((refused as { cause?: unknown }).cause), "another provider now");
      }),
    ),
  );

  it.live("starts the queue of an agent that moved off a provider at its limit", () =>
    withAgentChat(
      "moved-agent-limit",
      { limitedRunOrdinal: 1 },
      ({ orchestrator, turns, move, send, ended }) =>
        Effect.gen(function* () {
          yield* send(1, ON_CODEX);
          yield* ended(1);
          yield* move("claude");
          yield* send(2, ON_CLAUDE);
          yield* ended(2);
          const [, second] = yield* turns;
          assert.equal(second?.account, "claude");
          const projection = yield* orchestrator.getThreadProjection(threadId);
          assert.deepEqual(
            projection.runs.map((run) => run.status),
            ["failed", "completed"],
          );
        }),
    ),
  );
});

it.effect("Force stop counts Codex commands that outlive another chat's turn", () => {
  const codexCommands = new Set([otherThreadId]);
  return withAgentChat(
    "codex-force-stop",
    { codexCommands },
    ({ sessions, turns, send, ended, otherChat }) =>
      Effect.gen(function* () {
        const other = yield* otherChat;
        yield* other.send(1, ON_CODEX);
        yield* other.ended(1);
        yield* send(1, ON_CODEX);
        yield* ended(1);
        const providerSessionId = (yield* turns).at(-1)!.providerSessionId;
        const others = sessions.otherWorkingThreads({ providerSessionId, threadId });
        assert.deepEqual(yield* others, [otherThreadId]);
        codexCommands.delete(otherThreadId);
        assert.deepEqual(yield* others, []);
      }),
  );
});

describe("a chat whose plan reached its limit", () => {
  it.live("keeps another Codex chat's command until it ends, then switches accounts", () => {
    const codexCommands = new Set([otherThreadId]);
    return withAgentChat(
      "codex-shared-command",
      { codexCommands, limitedRunOrdinal: 1, nextPlan: { to: "codexSecond" } },
      ({ orchestrator, turns, closed, send, ended, otherChat }) =>
        Effect.gen(function* () {
          const other = yield* otherChat;
          yield* other.send(1, ON_CODEX);
          yield* other.ended(1);
          yield* send(1, ON_CODEX);
          yield* ended(2);
          assert.deepEqual(yield* closed, []);
          const history = yield* turns;
          assert.lengthOf(history, 2);
          assert.equal(history[0]!.providerSessionId, history[1]!.providerSessionId);
          const { runs, turnItems } = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(runs[1]?.status, "failed");
          const error = turnItems.findLast((item) => item.type === "error");
          assert.equal(error?.failure.message, BUSY_ACCOUNT);
          assert.isTrue(error?.failure.fromNabla);

          codexCommands.delete(otherThreadId);
          yield* send(2, ON_CODEX);
          yield* ended(3);
          assert.deepEqual(yield* closed, ["codex"]);
          assert.equal((yield* turns).at(-1)?.account, "codexSecond");
          const resumed = yield* orchestrator.getThreadProjection(threadId);
          assert.equal(resumed.runs.at(-1)?.status, "completed");
        }),
    );
  });

  it.live("explains a blocked Codex switch while another chat is mid-turn", () =>
    Effect.gen(function* () {
      const hold = yield* makeHold;
      yield* withAgentChat(
        "codex-shared-turn",
        { held: new Map([[1, hold]]), otherLimit: 1, nextPlan: { to: "codexSecond" } },
        ({ orchestrator, closed, send, ended, otherChat }) =>
          Effect.gen(function* () {
            yield* Effect.forkChild(send(1, ON_CODEX));
            yield* Deferred.await(hold.started);
            const other = yield* otherChat;
            yield* other.send(1, ON_CODEX);
            yield* other.ended(2);
            const { turnItems } = yield* orchestrator.getThreadProjection(otherThreadId);
            yield* Deferred.succeed(hold.release, undefined);
            yield* ended(1);
            assert.deepEqual(yield* closed, []);
            assert.equal(
              turnItems.findLast((item) => item.type === "error")?.failure.message,
              BUSY_ACCOUNT,
            );
          }),
      );
    }),
  );

  it.live("switches Codex accounts past its own command and reports it once", () =>
    withAgentChat(
      "codex-own-command",
      { codexCommands: new Set([threadId]), limitedRunOrdinal: 1, nextPlan: { to: "codexSecond" } },
      ({ turns, closed, send, ended, otherChat }) =>
        Effect.gen(function* () {
          const other = yield* otherChat;
          yield* other.send(1, ON_CODEX);
          yield* other.ended(1);
          yield* send(1, ON_CODEX);
          yield* ended(2);
          assert.deepEqual(yield* closed, ["codex"]);
          const next = (yield* turns).at(-1)!;
          assert.equal(next.account, "codexSecond");
          assert.lengthOf(next.text.match(/- shell: build/g) ?? [], 1);
          yield* send(2, ON_CODEX);
          yield* ended(3);
          assert.notInclude((yield* turns).at(-1)!.text, "- shell: build");
        }),
    ),
  );

  it.live("attributes answers on a busy session to the account that opened it", () => {
    const answers: Array<ProviderInstanceId | undefined> = [];
    return withAgentChat("answer-after-move", { background: true }, ({ move, send, ended }) =>
      Effect.gen(function* () {
        yield* move("claude");
        yield* send(1, ON_CLAUDE);
        yield* ended(1);
        yield* move("claudeSecond");
        yield* send(2, ON_CLAUDE);
        yield* ended(2);
        const opened = ProviderInstanceId.make("claude");
        assert.deepEqual(answers, [opened, opened]);
      }),
    ).pipe(
      Effect.provideService(NablaAccountRoom, {
        turnEnded: ({ event }) =>
          Effect.sync(() => {
            if (event.status === "completed") answers.push(event.accountInstanceId);
          }),
        closedFor: Effect.succeed(() => undefined),
      }),
    );
  });

  it.live("reports the account of the session that opened before a manual move", () => {
    const requests: Array<NablaNextPlanRequest> = [];
    return withAgentChat(
      "limit-after-manual-move",
      { background: true, limitedRunOrdinal: 2, nextPlan: { to: "codex", requests } },
      ({ turns, move, send, ended }) =>
        Effect.gen(function* () {
          yield* move("claude");
          yield* send(1, ON_CLAUDE);
          yield* ended(1);
          yield* move("claudeSecond");
          yield* send(2, ON_CLAUDE);
          yield* ended(3);
          assert.equal((yield* turns)[1]?.account, "claude");
          assert.deepEqual(
            requests.map((request) => request.accountVersion),
            ["version-claude"],
          );
        }),
    );
  });

  it.live(
    "reports the busy chat's original account and resumes with history and one notice",
    () => {
      const requests: Array<NablaNextPlanRequest> = [];
      return withAgentChat(
        "other-chat-limit",
        {
          background: true,
          limitedRunOrdinal: 1,
          otherLimit: 2,
          nextPlan: { to: "claudeSecond", requests },
        },
        ({ turns, move, send, ended, otherChat }) =>
          Effect.gen(function* () {
            yield* move("claude");
            const other = yield* otherChat;
            yield* other.send(1, ON_CLAUDE);
            yield* other.ended(1);
            yield* send(1, ON_CLAUDE);
            yield* ended(2);
            yield* other.send(2, ON_CLAUDE);
            yield* other.ended(3);

            const history = yield* turns;
            assert.deepEqual(
              history.map((turn) => turn.account),
              ["claude", "claude", "claudeSecond", "claude", "claudeSecond"],
            );
            assert.equal(history[3]?.providerSessionId, history[0]?.providerSessionId);
            assert.equal(requests[1]?.threadId, "thread:other");
            assert.equal(requests[1]?.accountVersion, "version-claude");
            const resumed = history[4]!.text;
            assert.include(resumed, "claude answer 1");
            assert.include(resumed, "Prompt 2");
            assert.lengthOf(resumed.match(/- shell: Build the app/g) ?? [], 1);
            assert.lengthOf(resumed.match(/- monitor: Watch the build/g) ?? [], 1);
            assert.lengthOf(resumed.match(/- subagent: Review the app/g) ?? [], 1);

            yield* other.send(3, ON_CLAUDE);
            yield* other.ended(4);
            const latest = (yield* turns).at(-1);
            assert.equal(latest?.account, "claudeSecond");
            assert.equal(latest?.text, "Prompt 3");
          }),
      );
    },
  );

  it.live.each([
    {
      name: "names the account a failed turn ran on, also after another chat moved the agent",
      twin: false,
      accounts: ["claude", "claude"],
    },
    {
      name: "names no account on a failure when two instances share its folder",
      twin: true,
      accounts: [undefined, undefined],
    },
  ])("$name", ({ twin, accounts }) =>
    withAgentChat(
      `failed-account-${twin}`,
      {
        background: true,
        limitedRunOrdinal: 1,
        otherLimit: 2,
        twin,
        nextPlan: { to: "claudeSecond" },
      },
      ({ orchestrator, turns, move, send, ended, otherChat }) =>
        Effect.gen(function* () {
          yield* move("claude");
          const other = yield* otherChat;
          yield* other.send(1, ON_CLAUDE);
          yield* other.ended(1);
          yield* send(1, ON_CLAUDE);
          yield* ended(2);
          // The agent is on the second account now, and this chat still on the first.
          yield* other.send(2, ON_CLAUDE);
          yield* other.ended(3);

          assert.equal((yield* turns)[3]?.account, "claude");
          const failures = yield* Effect.forEach([threadId, otherThreadId], (id) =>
            Effect.map(orchestrator.getThreadProjection(id), ({ turnItems }) =>
              turnItems.flatMap((item) => (item.type === "error" ? [item.failure] : [])),
            ),
          );
          assert.deepEqual(
            failures.flat().map((failure) => failure.accountInstanceId as string | undefined),
            accounts,
          );
        }),
    ),
  );

  it.effect("keeps a provider wake on the busy session after another chat moves", () =>
    withAgentChat(
      "other-chat-wake",
      {
        background: true,
        limitedRunOrdinal: 1,
        nextPlan: { to: "claudeSecond" },
      },
      ({ orchestrator, turns, move, send, ended, otherChat }) =>
        Effect.gen(function* () {
          yield* move("claude");
          const other = yield* otherChat;
          yield* other.send(1, ON_CLAUDE);
          yield* other.ended(1);
          yield* send(1, ON_CLAUDE);
          yield* ended(2);
          assert.equal((yield* turns).at(-1)?.account, "claudeSecond");
          yield* orchestrator.dispatch({
            type: "message.dispatch",
            createdBy: "agent",
            creationSource: "provider",
            commandId: CommandId.make("command:wake"),
            threadId: ThreadId.make("thread:other"),
            messageId: MessageId.make("message:wake"),
            text: "Background task completed",
            attachments: [],
            dispatchMode: { type: "queue_after_active" },
          });
          yield* other.ended(2);
          const history = yield* turns;
          assert.equal(history.at(-1)?.account, "claude");
          assert.equal(history.at(-1)?.providerSessionId, history[0]?.providerSessionId);
        }),
    ),
  );

  it.live("continues past two limits with background work, across accounts then companies", () =>
    withAgentChat(
      "next-plan-twice",
      { background: true, limitedRunOrdinal: 1, nextPlan: { to: "claudeSecond", second: "codex" } },
      ({ orchestrator, turns, closed, move, send, ended }) =>
        Effect.gen(function* () {
          yield* move("claude");
          yield* send(1, ON_CLAUDE);
          yield* ended(3);
          const history = yield* turns;
          assert.deepEqual(
            history.map((turn) => turn.account),
            ["claude", "claudeSecond", "codex"],
          );
          assert.deepEqual(yield* closed, ["claude", "claudeSecond"]);
          assert.include(history[2]!.text, "Prompt 1");
          assert.include(history[2]!.text, "- monitor: Watch the build");
          const { runs } = yield* orchestrator.getThreadProjection(threadId);
          assert.deepEqual(
            runs.map((run) => run.status),
            ["failed", "failed", "completed"],
          );
        }),
    ),
  );

  it.live("reopens on the next account and reports the background work it cut off", () =>
    withAgentChat(
      "next-plan-background",
      { background: true, limitedRunOrdinal: 1, nextPlan: { to: "claudeSecond" } },
      ({ turns, closed, move, send, ended }) =>
        Effect.gen(function* () {
          yield* move("claude");
          yield* send(1, ON_CLAUDE);
          yield* ended(2);
          const [, next] = yield* turns;
          assert.equal(next?.account, "claudeSecond");
          assert.deepEqual(yield* closed, ["claude"]);
          assert.include(next!.text, "- shell: Build the app");
          assert.include(next!.text, "- monitor: Watch the build");
          assert.include(next!.text, "- subagent: Review the app");
        }),
    ),
  );

  it.live("keeps the busy session when the person moved the agent", () =>
    withAgentChat(
      "manual-background",
      { background: true },
      ({ turns, closed, move, send, ended }) =>
        Effect.gen(function* () {
          yield* move("claude");
          yield* send(1, ON_CLAUDE);
          yield* ended(1);
          yield* move("claudeSecond");
          yield* send(2, ON_CLAUDE);
          yield* ended(2);
          const [, next] = yield* turns;
          assert.equal(next?.account, "claude");
          assert.deepEqual(yield* closed, []);
          assert.equal(next?.text, "Prompt 2");
        }),
    ),
  );

  it.live("goes on with the next plan, which gets the request and the history", () =>
    withAgentChat(
      "next-plan",
      { limitedRunOrdinal: 2, nextPlan: { to: "claude" } },
      ({ orchestrator, turns, send, ended }) =>
        Effect.gen(function* () {
          yield* send(1, ON_CODEX);
          yield* ended(1);
          yield* send(2, ON_CODEX);
          yield* ended(3);

          const [, limited, next] = yield* turns;
          assert.deepEqual([limited?.account, next?.account], ["codex", "claude"]);
          assert.include(next?.text ?? "", "Continue where you left off.");
          assert.include(next?.text ?? "", "Prompt 2");
          assert.include(next?.text ?? "", "codex answer 1");

          const projection = yield* orchestrator.getThreadProjection(threadId);
          assert.deepEqual(
            projection.runs.map((run) => run.status),
            ["completed", "failed", "completed"],
          );
          assert.equal(projection.runs[2]?.usageLimitContinuationOfRunId, projection.runs[1]?.id);
          // The chat shows and keeps what it runs on now.
          assert.equal(projection.thread.modelSelection.model, ON_CLAUDE.model);
          const line = projection.messages.find(({ runId }) => runId === projection.runs[2]?.id);
          assert.equal(
            line?.notification?.summary,
            "Codex is at its limit. Claude Code goes on with claude-test until the limit resets.",
          );
        }),
    ),
  );

  it.live("goes on before what waits in the queue, and takes the queue along", () =>
    Effect.gen(function* () {
      const first = yield* makeHold;
      yield* withAgentChat(
        "next-plan-queue",
        { limitedRunOrdinal: 1, held: new Map([[1, first]]), nextPlan: { to: "claude" } },
        ({ orchestrator, turns, send, ended }) =>
          Effect.gen(function* () {
            yield* Effect.forkChild(send(1, ON_CODEX));
            yield* Deferred.await(first.started);
            yield* send(2, undefined, "queue_after_active");
            yield* Deferred.succeed(first.release, undefined);
            // A queued run that others overtook takes the next number.
            yield* ended(4);

            const [, next, queued] = yield* turns;
            assert.deepEqual([next?.account, queued?.account], ["claude", "claude"]);
            assert.include(next?.text ?? "", "Prompt 1");
            assert.equal(queued?.text, "Prompt 2");
            const projection = yield* orchestrator.getThreadProjection(threadId);
            assert.deepEqual(
              projection.runs.map((run) => [run.ordinal, run.status]),
              [
                [1, "failed"],
                [3, "completed"],
                [4, "completed"],
              ],
            );
          }),
      );
    }),
  );

  it.live("goes on the same way when the provider turned the account away", () =>
    Effect.gen(function* () {
      const first = yield* makeHold;
      yield* withAgentChat(
        "next-plan-refused",
        {
          limitedRunOrdinal: 1,
          refused: true,
          held: new Map([[1, first]]),
          nextPlan: { to: "claude" },
        },
        ({ orchestrator, turns, send, ended }) =>
          Effect.gen(function* () {
            yield* Effect.forkChild(send(1, ON_CODEX));
            yield* Deferred.await(first.started);
            yield* send(2, undefined, "queue_after_active");
            yield* Deferred.succeed(first.release, undefined);
            yield* ended(4);

            const [, next, queued] = yield* turns;
            assert.deepEqual([next?.account, queued?.account], ["claude", "claude"]);
            assert.include(next?.text ?? "", "the provider turned the account away");
            assert.include(next?.text ?? "", "Prompt 1");
            assert.equal(queued?.text, "Prompt 2");
            const projection = yield* orchestrator.getThreadProjection(threadId);
            assert.deepEqual(
              projection.runs.map((run) => [run.ordinal, run.status]),
              [
                [1, "failed"],
                [3, "completed"],
                [4, "completed"],
              ],
            );
            const line = projection.messages.find(({ runId }) => runId === projection.runs[1]?.id);
            assert.equal(
              line?.notification?.summary,
              "Codex turned this account away. Claude Code goes on with claude-test for now.",
            );
          }),
      );
    }),
  );

  it.live("stays when no plan has room, or when the person sent or stopped it meanwhile", () =>
    Effect.gen(function* () {
      for (const meanwhile of ["full", "sent", "stopped"] as const) {
        const held = yield* makeHold;
        const to = meanwhile === "full" ? null : "claude";
        yield* withAgentChat(
          `next-plan-${meanwhile}`,
          { limitedRunOrdinal: 1, nextPlan: { to, held } },
          ({ orchestrator, turns, send, ended }) =>
            Effect.gen(function* () {
              yield* send(1, ON_CODEX);
              yield* Deferred.await(held.started);
              const [limited] = (yield* orchestrator.getThreadProjection(threadId)).runs;
              assert.isTrue(yield* orchestrator.restartContinuationPending(limited!));
              if (meanwhile === "sent") {
                yield* send(2, ON_CODEX);
                yield* ended(2);
              }
              if (meanwhile === "stopped") {
                yield* orchestrator.dispatch({
                  type: "thread.stop",
                  commandId: CommandId.make("command:next-plan-stopped:stop"),
                  threadId,
                });
                assert.isFalse(yield* orchestrator.restartContinuationPending(limited!));
              }
              yield* Deferred.succeed(held.release, undefined);
              yield* orchestrator.awaitRestartContinuation(limited!);
              assert.isFalse(yield* orchestrator.restartContinuationPending(limited!));

              const projection = yield* orchestrator.getThreadProjection(threadId);
              assert.deepEqual(
                projection.runs.map((run) => run.status),
                meanwhile === "sent" ? ["failed", "completed"] : ["failed"],
              );
              assert.lengthOf(yield* turns, projection.runs.length);
            }),
        );
      }
    }),
  );

  it.live("keeps a delegated task open until the next plan has its result", () =>
    Effect.gen(function* () {
      const parentTurn = yield* makeHold;
      const answer = yield* makeHold;
      yield* withAgentChat(
        "next-plan-task",
        {
          limitedTask: true,
          held: new Map([[1, parentTurn]]),
          nextPlan: { to: "claude", held: answer },
        },
        ({ orchestrator, send }) =>
          Effect.gen(function* () {
            yield* Effect.forkChild(send(1, ON_CODEX));
            yield* Deferred.await(parentTurn.started);
            const [parentRun] = (yield* orchestrator.getThreadProjection(threadId)).runs;
            yield* orchestrator.dispatch({
              type: "delegated_task.request",
              createdBy: "agent",
              creationSource: "mcp",
              commandId: CommandId.make("command:next-plan-task:delegate"),
              parentThreadId: threadId,
              parentRunId: parentRun!.id,
              parentNodeId: parentRun!.rootNodeId!,
              task: "Review the change",
              modelSelection: ON_CODEX,
              runtimeMode: "full-access",
              interactionMode: "default",
              completionWake: "always",
            });
            const task = orchestrator
              .getThreadProjection(threadId)
              .pipe(Effect.map(({ subagents }) => subagents[0]!));
            const { id: taskId, childThreadId } = yield* task;
            yield* Deferred.await(answer.started);
            assert.isTrue(yield* orchestrator.delegatedTaskResultPending(childThreadId!, taskId));
            assert.equal((yield* task).status, "running");

            const settled = yield* orchestrator.streamStoredEvents.pipe(
              Stream.filter(
                ({ event }) =>
                  event.type === "subagent.updated" &&
                  event.payload.id === taskId &&
                  event.payload.status !== "pending" &&
                  event.payload.status !== "running",
              ),
              Stream.runHead,
              Effect.forkChild,
            );
            yield* Deferred.succeed(answer.release, undefined);
            yield* Fiber.join(settled);

            // The parent never hears of the limit: the first outcome it gets is the finished work.
            const { status, result } = yield* task;
            assert.deepEqual([status, result], ["completed", "claude answer 2"]);
            const child = yield* orchestrator.getThreadProjection(childThreadId!);
            assert.deepEqual(
              child.runs.map((run) => run.status),
              ["failed", "completed"],
            );
            yield* Deferred.succeed(parentTurn.release, undefined);
          }),
      );
    }),
  );
});

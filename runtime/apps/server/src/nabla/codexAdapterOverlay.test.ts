import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  CodexSettings,
  MessageId,
  type NablaEngineAgent,
  NablaInstanceId,
  type NablaOverlay,
  NodeId,
  type OrchestrationV2ProviderThread,
  ProjectId,
  ProviderSessionId,
  RunAttemptId,
  RunId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as IdAllocator from "@nabla-engine/provider-core/server/IdAllocator";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import * as ProviderAdapter from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as CodexClient from "@nabla-engine/effect-codex-app-server/client";
import * as CodexReplay from "@nabla-engine/effect-codex-app-server/replay";
import * as Cause from "effect/Cause";
import * as Digest from "effect/crypto/Digest";
import * as DateTime from "effect/DateTime";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Queue from "effect/Queue";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as Stream from "effect/Stream";
import * as TestClock from "effect/testing/TestClock";
import { describe } from "vite-plus/test";

import * as CodexAdapterV2 from "../orchestration-v2/Adapters/CodexAdapterV2.ts";
import { codexAgentIsolationConfig } from "./codexAgentOverlay.ts";
import { NABLA_CAPABILITY_INSTRUCTIONS } from "@nabla-engine/provider-core/server/orchestrationInstructions";
import * as ProviderReplayHarness from "../orchestration-v2/testkit/ProviderReplayHarness.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";

const DEFAULT_CODEX_SETTINGS = Schema.decodeSync(CodexSettings)({});
const builder = NablaInstanceId.make("nabla-builder");
const threadId = ThreadId.make("thread-codex-overlay");
const nativeThreadId = "native-codex-overlay";
const modelSelection = { instanceId: builder, model: "gpt-5.4" };
const basePolicy = ProviderAdapter.ProviderAdapterV2RuntimePolicy.make({
  runtimeMode: "auto-accept-edits",
  interactionMode: "default",
  cwd: "/workspace",
});
const agent = (revision: number): NablaEngineAgent => ({
  agentId: "builder",
  instanceId: builder,
  name: "Builder",
  description: "Builds features",
  accentColor: null,
  baseDriver: "codex",
  homePath: null,
  model: "gpt-5.4",
  allowedModels: ["gpt-5.4"],
  effort: null,
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision,
  refusal: null,
});
/** Each revision has its own instructions and server, so a stale load shows. */
const overlayFor = (revision: number): NablaOverlay => ({
  agentId: "builder",
  revision,
  instructions: `Revision ${revision}: build in small steps.`,
  mcpServers: {
    [`nabla-tools-${revision}`]: {
      type: "stdio",
      command: "C:/nabla/python.exe",
      args: ["-I", "C:/nabla/backend/mcp/engine_launch.py", "--revision", String(revision)],
      env: { PYTHONUTF8: "1" },
    },
  },
  allowedTools: [],
  disallowedTools: [],
  additionalDirectories: [],
  model: null,
  effort: null,
  runtimeModeCeiling: null,
  refusal: null,
});

const codexThread = (id: string) => ({
  thread: {
    id,
    sessionId: id,
    projectId: null,
    forkedFromId: null,
    preview: "",
    ephemeral: false,
    modelProvider: "openai",
    createdAt: 1782622440,
    updatedAt: 1782622440,
    status: { type: "idle" },
    path: `/tmp/${id}.jsonl`,
    cwd: "/workspace",
    cliVersion: "0.169.0",
    source: "vscode",
    threadSource: null,
    agentNickname: null,
    agentRole: null,
    gitInfo: null,
    name: null,
    turns: [],
  },
  model: "gpt-5.4",
  modelProvider: "openai",
  serviceTier: null,
  cwd: "/workspace",
  instructionSources: [],
  approvalPolicy: "on-request",
  approvalsReviewer: "user",
  sandbox: { type: "workspaceWrite", writableRoots: [], networkAccess: false },
  reasoningEffort: "medium",
});
const codexTurn = (id: string, status: "inProgress" | "completed") => ({
  id,
  items: [],
  itemsView: "notLoaded",
  status,
  error: null,
  startedAt: 1782622440,
  completedAt: status === "completed" ? 1782622450 : null,
  durationMs: null,
});

type Entry = CodexReplay.CodexAppServerReplayEntry;
const out = (id: number | undefined, method: string, params?: unknown): Entry => ({
  type: "expect_outbound",
  label: method,
  frame: { ...(id === undefined ? {} : { id }), method, ...(params ? { params } : {}) },
});
const reply = (id: number, result: unknown): Entry => ({
  type: "emit_inbound",
  frame: { id, result },
});
const notify = (method: string, params: unknown): Entry => ({
  type: "emit_inbound",
  frame: { method, params },
});

const AGENT_THREAD_CONFIG = {
  ...CodexAdapterV2.CODEX_THREAD_CONFIG,
  ...codexAgentIsolationConfig(overlayFor(3)),
};

const openThreadWith = (config: Record<string, unknown>): ReadonlyArray<Entry> => [
  out(1, "initialize", {
    clientInfo: { name: "Nabla", title: "Nabla", version: "ignored" },
    capabilities: {
      experimentalApi: true,
      optOutNotificationMethods: ["turn/diff/updated"],
      extensions: {
        "io.modelcontextprotocol/ui": { mimeTypes: ["text/html;profile=mcp-app"] },
      },
    },
  }),
  reply(1, {
    userAgent: "Codex/0.169.0",
    codexHome: "/tmp/codex-home",
    platformFamily: "unix",
    platformOs: "macos",
  }),
  out(undefined, "initialized"),
  out(2, "thread/start", { config }),
  reply(2, codexThread(nativeThreadId)),
];

const openThread: ReadonlyArray<Entry> = openThreadWith(AGENT_THREAD_CONFIG);

/** One turn: config/read, then turn/start with the instructions, then its completion. */
const turn = (id: number, nativeTurnId: string, text: string, instructions: string) => [
  out(id, "config/read", { cwd: "/workspace", includeLayers: false }),
  reply(id, { config: {}, origins: {} }),
  out(id + 1, "turn/start", {
    threadId: nativeThreadId,
    input: [{ type: "text", text }],
    cwd: "/workspace",
    model: "gpt-5.4",
    approvalPolicy: "on-request",
    approvalsReviewer: "user",
    sandboxPolicy: { type: "workspaceWrite" },
    summary: "auto",
    // An agent's turn always names the standard tier, so a Fast config default never applies.
    serviceTier: "default",
    collaborationMode: { mode: "default", settings: { model: "gpt-5.4" } },
    additionalContext: {
      nabla_engine_capabilities: { kind: "application", value: NABLA_CAPABILITY_INSTRUCTIONS },
      nabla_agent_01: { kind: "application", value: instructions },
    },
  }),
  reply(id + 1, { turn: codexTurn(nativeTurnId, "inProgress") }),
  notify("turn/started", { threadId: nativeThreadId, turn: codexTurn(nativeTurnId, "inProgress") }),
  notify("turn/completed", {
    threadId: nativeThreadId,
    turn: codexTurn(nativeTurnId, "completed"),
  }),
];

const turnInput = (input: {
  readonly ordinal: number;
  readonly providerThread: OrchestrationV2ProviderThread;
  readonly runtimePolicy: ProviderAdapter.ProviderAdapterV2RuntimePolicy;
  readonly text: string;
  readonly now: DateTime.Utc;
}): ProviderAdapter.ProviderAdapterV2TurnInput => ({
  appThread: {
    createdBy: "user",
    creationSource: "web",
    id: threadId,
    projectId: ProjectId.make("project-codex-overlay"),
    title: "Overlay",
    providerInstanceId: builder,
    modelSelection,
    runtimeMode: input.runtimePolicy.runtimeMode,
    interactionMode: "default",
    branch: null,
    worktreePath: null,
    activeProviderThreadId: input.providerThread.id,
    lineage: { parentThreadId: null, relationshipToParent: null, rootThreadId: threadId },
    forkedFrom: null,
    createdAt: input.now,
    updatedAt: input.now,
    archivedAt: null,
    settledOverride: null,
    settledAt: null,
    lastVisitedAt: null,
    deletedAt: null,
  },
  threadId,
  runId: RunId.make(`run-codex-overlay-${input.ordinal}`),
  runOrdinal: input.ordinal,
  providerTurnOrdinal: input.ordinal,
  attemptId: RunAttemptId.make(`attempt-codex-overlay-${input.ordinal}`),
  rootNodeId: NodeId.make(`node-codex-overlay-${input.ordinal}`),
  providerThread: input.providerThread,
  message: {
    createdBy: "user",
    creationSource: "web",
    messageId: MessageId.make(`message-codex-overlay-${input.ordinal}`),
    text: input.text,
    attachments: [],
  },
  modelSelection,
  runtimePolicy: input.runtimePolicy,
});

/** A Codex adapter for the agent's instance on a replayed app-server that records its requests. */
const openAgentSession = (
  entries: ReadonlyArray<Entry>,
  replayOptions?: Parameters<typeof CodexReplay.makeReplayDriver>[1],
) =>
  Effect.gen(function* () {
    const transcript = {
      provider: "codex" as const,
      protocol: "codex.app-server" as const,
      version: "0.169.0",
      scenario: "nabla-codex-overlay",
      entries,
    };
    const driver = yield* CodexReplay.makeReplayDriver(transcript, replayOptions);
    const requests: Array<{ readonly method: string; readonly params: unknown }> = [];
    const record = (method: string, params: unknown) =>
      Effect.sync(() => requests.push({ method, params }));
    const clientFactory: CodexAdapterV2.CodexAppServerClientFactoryShape = {
      open: (openInput) =>
        Layer.build(CodexReplay.layerReplayWithDriver(driver)).pipe(
          Effect.mapError(
            (cause) =>
              new ProviderAdapter.ProviderAdapterOpenSessionError({
                driver: CodexAdapterV2.CODEX_DRIVER_KIND,
                providerSessionId: openInput.providerSessionId,
                cause,
              }),
          ),
          Effect.flatMap((context) =>
            Effect.service(CodexClient.CodexAppServerClient).pipe(Effect.provide(context)),
          ),
          Effect.map(
            (client) =>
              ({
                ...client,
                request: (method, params) =>
                  record(method, params).pipe(Effect.andThen(client.request(method, params))),
                raw: {
                  ...client.raw,
                  request: (method, params) =>
                    record(method, params).pipe(Effect.andThen(client.raw.request(method, params))),
                },
              }) satisfies CodexClient.CodexAppServerClient["Service"],
          ),
        ),
    };
    const adapter = yield* CodexAdapterV2.makeCodexAdapterV2({
      instanceId: builder,
      settings: DEFAULT_CODEX_SETTINGS,
      environment: {},
      clientFactory,
      digest: yield* Digest.Digest,
      fileSystem: yield* FileSystem.FileSystem,
      idAllocator: yield* IdAllocator.IdAllocatorV2,
      serverConfig: yield* ProviderReplayHarness.makeReplayServerConfig(transcript.scenario).pipe(
        Effect.orDie,
      ),
    });
    const runtime = yield* adapter.openSession({
      threadId,
      providerSessionId: ProviderSessionId.make("provider-session-codex-overlay"),
      modelSelection,
      runtimePolicy: basePolicy,
    });
    const terminals = yield* Queue.unbounded<void>();
    yield* runtime.events.pipe(
      Stream.runForEach((event) =>
        event.type === "turn.terminal" ? Queue.offer(terminals, undefined) : Effect.void,
      ),
      Effect.forkScoped,
    );
    const replayFinished = Ref.get(driver.state).pipe(
      Effect.map((state) => ({
        failure: state.failure,
        remaining: transcript.entries.length - state.cursor,
      })),
    );
    return { runtime, requests, terminals, replayFinished };
  });

/** Marks a policy with the agent's revision, as an admitted turn start does. */
const admit = (revision: number) =>
  Effect.gen(function* () {
    const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
    yield* directory.replace({
      revision: `agents-${revision}`,
      agents: [agent(revision)],
      installed: [],
    });
    const resolver = yield* NablaAgentOverlayResolver.NablaAgentOverlayResolver;
    return yield* resolver.resolve({
      threadId,
      instanceId: builder,
      model: modelSelection.model,
      runtimeMode: basePolicy.runtimeMode,
      runtimePolicy: basePolicy,
    });
  });

const configOf = (params: unknown) =>
  typeof params === "object" && params !== null && "config" in params
    ? (params.config as Record<string, unknown>)
    : {};

const layer = NablaAgentOverlayResolver.layer.pipe(
  Layer.provideMerge(
    Layer.mergeAll(
      Layer.mock(NablaControlPlane.NablaControlPlane)({
        // Each test lists the revision it wants, so a turn finds nothing newer.
        listAgents: () => Effect.succeed({ revision: "", agents: [], installed: [] }),
        overlay: (request) => Effect.succeed(overlayFor(request.revision)),
      }),
      NablaAgentDirectory.layer,
    ),
  ),
  Layer.merge(
    Layer.mergeAll(
      IdAllocator.layer,
      McpProviderSessions.layer,
      NodeServices.layer,
      NodeCrypto.layer,
    ),
  ),
);

describe("Codex adapter with a Nabla agent", () => {
  it.effect(
    "loads the thread with the agent's servers, starts turns with its instructions, and reloads on a new revision",
    () =>
      Effect.gen(function* () {
        const resume = (id: number) =>
          out(id, "thread/resume", {
            threadId: nativeThreadId,
            excludeTurns: true,
            config: AGENT_THREAD_CONFIG,
          });
        const session = yield* openAgentSession([
          ...openThread,
          ...turn(3, "turn-1", "Build it", "Revision 3: build in small steps."),
          // The session manager's resume for the new revision: Codex rejoins the loaded thread.
          resume(5),
          reply(5, codexThread(nativeThreadId)),
          out(6, "thread/unsubscribe", { threadId: nativeThreadId }),
          reply(6, { status: "unsubscribed" }),
          notify("thread/closed", { threadId: nativeThreadId }),
          resume(7),
          reply(7, codexThread(nativeThreadId)),
          ...turn(8, "turn-2", "Build more", "Revision 4: build in small steps."),
        ]);
        const revision3 = yield* admit(3);
        const providerThread = yield* session.runtime.ensureThread({
          threadId,
          modelSelection,
          runtimePolicy: revision3,
        });
        const now = yield* DateTime.now;
        yield* session.runtime.startTurn(
          turnInput({
            ordinal: 1,
            providerThread,
            runtimePolicy: revision3,
            text: "Build it",
            now,
          }),
        );
        yield* Queue.take(session.terminals);

        // Nabla changed the agent: the next turn's thread must hold the new servers.
        const revision4 = yield* admit(4);
        yield* session.runtime.resumeThread({
          providerThread,
          threadId,
          modelSelection,
          runtimePolicy: revision4,
        });
        yield* session.runtime.startTurn(
          turnInput({
            ordinal: 2,
            providerThread,
            runtimePolicy: revision4,
            text: "Build more",
            now,
          }),
        );
        yield* Queue.take(session.terminals);

        expect(yield* session.replayFinished).toEqual({ failure: null, remaining: 0 });
        const loads = session.requests.filter(
          ({ method }) => method === "thread/start" || method === "thread/resume",
        );
        expect(loads.map(({ method }) => method)).toEqual([
          "thread/start",
          "thread/resume",
          "thread/resume",
        ]);
        const servers = loads.map(({ params }) =>
          Object.keys(configOf(params)).filter((key) => key.startsWith("mcp_servers.")),
        );
        expect(servers).toEqual([
          ["mcp_servers.nabla-tools-3"],
          ["mcp_servers.nabla-tools-4"],
          ["mcp_servers.nabla-tools-4"],
        ]);
        expect(configOf(loads[2]?.params)["mcp_servers.nabla-tools-4"]).toEqual({
          command: "C:/nabla/python.exe",
          args: ["-I", "C:/nabla/backend/mcp/engine_launch.py", "--revision", "4"],
          env: { PYTHONUTF8: "1" },
          default_tools_approval_mode: "prompt",
        });
        expect(configOf(loads[0]?.params)).toMatchObject({
          "features.apps": false,
          "features.plugins": false,
          "features.remote_plugin": false,
          "features.plugin_sharing": false,
          "features.hooks": false,
          "features.skip_host_skill_discovery": true,
          "features.skill_mcp_dependency_install": false,
        });
      }).pipe(Effect.provide(layer)),
  );

  it.effect("retries a reload whose resume failed at the agent's next turn", () =>
    Effect.gen(function* () {
      const resume = (id: number) =>
        out(id, "thread/resume", {
          threadId: nativeThreadId,
          excludeTurns: true,
          config: AGENT_THREAD_CONFIG,
        });
      const session = yield* openAgentSession([
        ...openThread,
        ...turn(3, "turn-1", "Build it", "Revision 3: build in small steps."),
        out(5, "thread/unsubscribe", { threadId: nativeThreadId }),
        reply(5, { status: "unsubscribed" }),
        notify("thread/closed", { threadId: nativeThreadId }),
        resume(6),
        {
          type: "emit_inbound",
          frame: { id: 6, error: { code: -32603, message: "Rollout is unavailable." } },
        },
        out(7, "thread/unsubscribe", { threadId: nativeThreadId }),
        reply(7, { status: "notLoaded" }),
        resume(8),
        reply(8, codexThread(nativeThreadId)),
        ...turn(9, "turn-3", "Build more", "Revision 4: build in small steps."),
      ]);
      const revision3 = yield* admit(3);
      const providerThread = yield* session.runtime.ensureThread({
        threadId,
        modelSelection,
        runtimePolicy: revision3,
      });
      const now = yield* DateTime.now;
      const start = (ordinal: number, runtimePolicy: typeof revision3, text: string) =>
        session.runtime.startTurn(turnInput({ ordinal, providerThread, runtimePolicy, text, now }));
      yield* start(1, revision3, "Build it");
      yield* Queue.take(session.terminals);

      const revision4 = yield* admit(4);
      // The thread is unloaded and its resume failed: this turn fails without reaching Codex.
      expect(Exit.isFailure(yield* Effect.exit(start(2, revision4, "Build more")))).toBe(true);
      yield* start(3, revision4, "Build more");
      yield* Queue.take(session.terminals);

      expect(yield* session.replayFinished).toEqual({ failure: null, remaining: 0 });
    }).pipe(Effect.provide(layer)),
  );

  // A turn waits at most two minutes for Codex, also while its thread reloads for the agent.
  it.effect("fails the agent's next turn when Codex never answers the reload", () =>
    Effect.gen(function* () {
      // This notification only says that the reload reached Codex, which then stays silent.
      const reloading = yield* Deferred.make<void>();
      const session = yield* openAgentSession(
        [
          ...openThread,
          ...turn(3, "turn-1", "Build it", "Revision 3: build in small steps."),
          out(5, "thread/unsubscribe", { threadId: nativeThreadId }),
          {
            type: "emit_inbound",
            label: "request-written",
            frame: { method: "nabla-engine/test/requestWritten", params: {} },
          },
        ],
        {
          beforeEmitInbound: ({ label }) =>
            label === "request-written" ? Deferred.succeed(reloading, undefined) : Effect.void,
        },
      );
      const revision3 = yield* admit(3);
      const providerThread = yield* session.runtime.ensureThread({
        threadId,
        modelSelection,
        runtimePolicy: revision3,
      });
      const now = yield* DateTime.now;
      const start = (ordinal: number, runtimePolicy: typeof revision3, text: string) =>
        session.runtime.startTurn(turnInput({ ordinal, providerThread, runtimePolicy, text, now }));
      yield* start(1, revision3, "Build it");
      yield* Queue.take(session.terminals);

      const starting = yield* start(2, yield* admit(4), "Build more").pipe(
        Effect.exit,
        Effect.forkChild({ startImmediately: true }),
      );
      yield* Deferred.await(reloading);
      yield* TestClock.adjust("3 minutes");
      const started = yield* Fiber.join(starting);
      expect(Exit.isFailure(started) ? Cause.pretty(started.cause) : "").toContain(
        "Codex app-server did not answer",
      );
    }).pipe(Effect.provide(layer)),
  );

  it.effect(
    "refuses a turn marked with an agent whose overlay is not loaded, before Codex starts it",
    () =>
      Effect.gen(function* () {
        const session = yield* openAgentSession(openThreadWith(CodexAdapterV2.CODEX_THREAD_CONFIG));
        const marked = { ...basePolicy, agentProfile: { id: "builder", revision: 3 } };
        const providerThread = yield* session.runtime.ensureThread({
          threadId,
          modelSelection,
          runtimePolicy: marked,
        });
        const started = yield* Effect.exit(
          session.runtime.startTurn(
            turnInput({
              ordinal: 1,
              providerThread,
              runtimePolicy: marked,
              text: "Build it",
              now: yield* DateTime.now,
            }),
          ),
        );

        expect(Exit.isFailure(started) ? Cause.pretty(started.cause) : "").toContain(
          "NablaAgentOverlayMissingError",
        );
        expect(session.requests.map(({ method }) => method)).toEqual([
          "initialize",
          "thread/start",
        ]);
        // Without its overlay the thread loaded with no agent servers.
        expect(
          Object.keys(configOf(session.requests[1]?.params)).filter((key) =>
            key.startsWith("mcp_servers."),
          ),
        ).toEqual([]);
        expect(yield* session.replayFinished).toEqual({ failure: null, remaining: 0 });
      }).pipe(Effect.provide(layer)),
  );
});
